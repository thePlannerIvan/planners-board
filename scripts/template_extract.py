"""Lightweight visual & factual extraction from PPTX, PDF, or image directories."""
from collections import Counter
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from board_store import StoreError, atomic, encoded  # noqa: E402

RASTER_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
TARGET_CANVAS_W = 1920.0
EMU_PER_PT = 12700.0


def _natural_key(path):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", path.name)]


def _rgb_to_hex(rgb):
    r, g, b = (max(0, min(255, int(round(c)))) for c in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def _rgb_sat_luma(rgb):
    r, g, b = (c / 255.0 for c in rgb)
    hi, lo = max(r, g, b), min(r, g, b)
    luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
    sat = 0.0 if hi == 0 else (hi - lo) / hi
    return sat, luma


def _quantize_rgb(rgb, step=8):
    return tuple(min(255, (c // step) * step + step // 2) for c in rgb)


def _sample_visual_palette(page_paths):
    """Sample dominant light surfaces, dark ink/surfaces, and saturated accents from rendered PNGs."""
    from PIL import Image

    light_counts = Counter()
    dark_counts = Counter()
    accent_counts = Counter()

    for path in page_paths[:24]:
        with Image.open(path) as img:
            thumb = img.convert("RGB").resize((160, 90))
            for r, g, b in thumb.getdata():
                sat, luma = _rgb_sat_luma((r, g, b))
                hx = _rgb_to_hex((r, g, b)) if sat > 0.35 else _rgb_to_hex(_quantize_rgb((r, g, b), 6))
                if sat >= 0.28 and 0.08 <= luma <= 0.90:
                    accent_counts[hx] += 1
                elif luma >= 0.78 and sat < 0.25:
                    light_counts[hx] += 1
                elif luma <= 0.32 and sat < 0.35:
                    dark_counts[hx] += 1

    def _top(counter, limit=6):
        total = sum(counter.values()) or 1
        return [
            {"hex": hx, "pixel_weight": round(cnt / total, 4)}
            for hx, cnt in counter.most_common(limit)
        ]

    return {
        "dominant_light_surfaces": _top(light_counts),
        "dominant_dark_ink_or_surfaces": _top(dark_counts),
        "dominant_saturated_accents": _top(accent_counts),
    }


def _build_contact_sheet(page_paths, out_path):
    """Build a crisp grid overview contact_sheet.png from page PNGs."""
    from PIL import Image, ImageDraw

    if not page_paths:
        return None
    cols = min(4, len(page_paths))
    rows = (len(page_paths) + cols - 1) // cols
    cell_w, cell_h = 384, 216
    pad = 16
    sheet_w = cols * cell_w + (cols + 1) * pad
    sheet_h = rows * cell_h + (rows + 1) * pad
    sheet = Image.new("RGB", (sheet_w, sheet_h), (24, 26, 32))
    draw = ImageDraw.Draw(sheet)

    for idx, page_path in enumerate(page_paths):
        r, c = divmod(idx, cols)
        x = pad + c * (cell_w + pad)
        y = pad + r * (cell_h + pad)
        with Image.open(page_path) as img:
            rgb = img.convert("RGB")
            rgb.thumbnail((cell_w, cell_h))
            ox = x + (cell_w - rgb.width) // 2
            oy = y + (cell_h - rgb.height) // 2
            sheet.paste(rgb, (ox, oy))
        draw.rectangle([x, y, x + cell_w - 1, y + cell_h - 1], outline=(72, 80, 98), width=1)
        draw.rectangle([x + 6, y + 6, x + 42, y + 26], fill=(12, 13, 17))
        draw.text((x + 12, y + 10), f"{idx + 1:02d}", fill=(242, 244, 248))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="PNG", optimize=True)
    return out_path


def _extract_images(source_dir, pages_dir, max_pages=0):
    from PIL import Image

    files = sorted(
        (p for p in source_dir.rglob("*") if p.is_file() and p.suffix.lower() in RASTER_SUFFIXES and not p.name.startswith(".")),
        key=_natural_key,
    )
    if max_pages > 0:
        files = files[:max_pages]
    if not files:
        raise StoreError("empty_source", f"No supported image files found in {source_dir}")

    pages = []
    for idx, src in enumerate(files, start=1):
        out = pages_dir / f"page_{idx:03d}.png"
        with Image.open(src) as img:
            img.convert("RGB").save(out, format="PNG", optimize=True)
        pages.append(out)
    return pages, {"font_families": [], "font_sizes_px": []}, {}


def _render_pdf(pdf_path, pages_dir, dpi=144, max_pages=0):
    pages = []
    font_counter = Counter()
    size_counter = Counter()

    try:
        import fitz  # PyMuPDF
    except ImportError:
        fitz = None

    if fitz is not None:
        doc = fitz.open(str(pdf_path))
        total = len(doc) if max_pages <= 0 else min(len(doc), max_pages)
        zoom = dpi / 72.0
        mat = fitz.Matrix(zoom, zoom)
        for idx in range(total):
            page = doc[idx]
            pix = page.get_pixmap(matrix=mat, alpha=False)
            out = pages_dir / f"page_{idx + 1:03d}.png"
            pix.save(str(out))
            pages.append(out)
            scale = TARGET_CANVAS_W / float(page.rect.width or 960.0)
            for block in page.get_text("dict").get("blocks", []):
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        txt = (span.get("text") or "").strip()
                        if not txt:
                            continue
                        fname = str(span.get("font") or "").split("+")[-1].strip()
                        if fname:
                            font_counter[fname] += len(txt)
                        sz = round(float(span.get("size") or 12.0) * scale)
                        size_counter[sz] += len(txt)
        doc.close()
    else:
        pdftoppm = shutil.which("pdftoppm")
        if not pdftoppm:
            raise StoreError("missing_renderer", "Neither PyMuPDF (fitz) nor pdftoppm is available to render PDF")
        prefix = pages_dir / "_pdf_page"
        cmd = [pdftoppm, "-png", "-r", str(dpi)]
        if max_pages > 0:
            cmd.extend(["-f", "1", "-l", str(max_pages)])
        cmd.extend([str(pdf_path), str(prefix)])
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise StoreError("pdf_render_failed", (res.stderr or res.stdout).strip())
        for idx, raw in enumerate(sorted(pages_dir.glob("_pdf_page-*.png"), key=_natural_key), start=1):
            out = pages_dir / f"page_{idx:03d}.png"
            raw.replace(out)
            pages.append(out)

    typo = {
        "font_families": [{"font_family": k, "char_count": v} for k, v in font_counter.most_common(8)],
        "font_sizes_px": [{"size_px": k, "char_count": v} for k, v in size_counter.most_common(10)],
    }
    return pages, typo, {}


def _extract_pptx(pptx_path, pages_dir, dpi=144, max_pages=0):
    from PIL import Image, ImageDraw
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    prs = Presentation(str(pptx_path))
    slides = list(prs.slides)
    if max_pages > 0:
        slides = slides[:max_pages]
    if not slides:
        raise StoreError("empty_source", f"PPTX has no slides: {pptx_path}")

    slide_w = float(prs.slide_width or 12192000)
    slide_h = float(prs.slide_height or 6858000)
    scale_to_1920 = TARGET_CANVAS_W / (slide_w / EMU_PER_PT)

    font_counter = Counter()
    size_counter = Counter()
    color_counter = Counter()
    layout_names = Counter()

    def _collect_shape_stats(shape):
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            for child in shape.shapes:
                _collect_shape_stats(child)
            return
        try:
            if hasattr(shape, "fill") and shape.fill.type is not None:
                rgb = getattr(getattr(shape.fill, "fore_color", None), "rgb", None)
                if rgb is not None:
                    color_counter[f"#{str(rgb).upper()}"] += 1
        except Exception:
            pass
        if getattr(shape, "has_text_frame", False):
            for para in shape.text_frame.paragraphs:
                for run in para.runs:
                    txt = (run.text or "").strip()
                    if not txt:
                        continue
                    fname = run.font.name or ""
                    if fname:
                        font_counter[fname] += len(txt)
                    if run.font.size:
                        pt = float(run.font.size) / EMU_PER_PT
                        size_counter[round(pt * scale_to_1920)] += len(txt)
                    try:
                        rgb = getattr(getattr(run.font, "color", None), "rgb", None)
                        if rgb is not None:
                            color_counter[f"#{str(rgb).upper()}"] += len(txt)
                    except Exception:
                        pass

    for slide in slides:
        layout_names[getattr(slide.slide_layout, "name", "unknown") or "unknown"] += 1
        for shape in slide.shapes:
            _collect_shape_stats(shape)

    pages = []
    soffice = shutil.which("soffice")
    if soffice:
        with tempfile.TemporaryDirectory() as tmp:
            res = subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir", tmp, str(pptx_path)],
                capture_output=True,
                text=True,
            )
            pdf_out = Path(tmp) / (pptx_path.stem + ".pdf")
            if res.returncode == 0 and pdf_out.is_file():
                pages, _, _ = _render_pdf(pdf_out, pages_dir, dpi=dpi, max_pages=max_pages)

    if not pages:
        # Pure-Python schematic fallback when LibreOffice is unavailable or skipped
        pw, ph = 960, max(320, int(round(960 * (slide_h / slide_w))))
        for idx, slide in enumerate(slides, start=1):
            img = Image.new("RGB", (pw, ph), (247, 247, 245))
            draw = ImageDraw.Draw(img)
            for shape in slide.shapes:
                sx = int(round((shape.left or 0) / slide_w * pw))
                sy = int(round((shape.top or 0) / slide_h * ph))
                sw = max(8, int(round((shape.width or 0) / slide_w * pw)))
                sh = max(8, int(round((shape.height or 0) / slide_h * ph)))
                fill_rgb = None
                try:
                    if hasattr(shape, "fill") and shape.fill.type is not None:
                        rgb = getattr(getattr(shape.fill, "fore_color", None), "rgb", None)
                        if rgb is not None:
                            fill_rgb = (rgb[0], rgb[1], rgb[2])
                except Exception:
                    fill_rgb = None
                if fill_rgb is not None:
                    draw.rectangle([sx, sy, sx + sw, sy + sh], fill=fill_rgb)
                elif getattr(shape, "has_text_frame", False):
                    draw.rectangle([sx, sy, sx + sw, sy + sh], outline=(180, 184, 194), width=1)
            out = pages_dir / f"page_{idx:03d}.png"
            img.save(out, format="PNG", optimize=True)
            pages.append(out)

    typo = {
        "font_families": [{"font_family": k, "char_count": v} for k, v in font_counter.most_common(8)],
        "font_sizes_px": [{"size_px": k, "char_count": v} for k, v in size_counter.most_common(10)],
    }
    structural = {
        "layout_names": dict(layout_names),
        "visible_colors": [{"hex": k, "weight": v} for k, v in color_counter.most_common(12)],
    }
    return pages, typo, structural


def extract_template_visuals(source, project_dir, *, dpi=144, max_pages=0):
    """Extract contact_sheet.png and extraction_facts.json from image dir, PDF, or PPTX."""
    from PIL import Image

    src = Path(source).expanduser().resolve()
    if not src.exists():
        raise StoreError("missing_source", f"Extract source not found: {src}")
    project = Path(project_dir).resolve()
    visuals_dir = project / "_internal" / "template_visuals"
    pages_dir = visuals_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    for stale in pages_dir.glob("page_*.png"):
        stale.unlink()

    if src.is_dir():
        source_kind = "images"
        pages, typo, structural = _extract_images(src, pages_dir, max_pages=max_pages)
    elif src.suffix.lower() == ".pdf":
        source_kind = "pdf"
        pages, typo, structural = _render_pdf(src, pages_dir, dpi=dpi, max_pages=max_pages)
    elif src.suffix.lower() == ".pptx":
        source_kind = "pptx"
        pages, typo, structural = _extract_pptx(src, pages_dir, dpi=dpi, max_pages=max_pages)
    else:
        raise StoreError("unsupported_source", f"Unsupported extract source: {src.suffix or src}")

    contact_sheet = _build_contact_sheet(pages, visuals_dir / "contact_sheet.png")
    palette = _sample_visual_palette(pages)
    page_records = []
    for p in pages:
        with Image.open(p) as im:
            w, h = im.size
        page_records.append({"path": p.relative_to(visuals_dir).as_posix(), "width": w, "height": h})

    facts = {
        "contract": "template-extraction/1",
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "source": str(src),
        "source_kind": source_kind,
        "slide_count": len(pages),
        "contact_sheet": "contact_sheet.png" if contact_sheet else "",
        "pages": page_records,
        "visual_palette_sampling": palette,
        "visible_typography_stats": typo,
        **({"pptx_structural_facts": structural} if structural else {}),
    }
    facts_path = visuals_dir / "extraction_facts.json"
    atomic(facts_path, encoded(facts))
    return {
        "ok": True,
        "source_kind": source_kind,
        "slide_count": len(pages),
        "visuals_dir": str(visuals_dir),
        "contact_sheet": str(contact_sheet) if contact_sheet else "",
        "facts_path": str(facts_path),
    }
