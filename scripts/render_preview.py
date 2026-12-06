"""Cached Playwright Chromium SVG->PNG rendering and PIL 3-column overview stitching."""
import math
import os
from pathlib import Path
import struct
import tempfile


def png_dimensions(path):
    """Read (width, height) from a PNG IHDR header without loading pixel data."""
    p = Path(path)
    try:
        with p.open("rb") as stream:
            header = stream.read(24)
        if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        return struct.unpack(">II", header[16:24])
    except OSError:
        return None


def render_svgs_to_png(jobs):
    """Render a batch of (svg_path, png_path, width, height) jobs via Playwright Chromium."""
    if not jobs:
        return []
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is required for PNG rendering (install playwright + chromium)."
        ) from exc

    written = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            for svg_path, png_path, width, height in jobs:
                out_file = Path(png_path)
                out_file.parent.mkdir(parents=True, exist_ok=True)
                page.set_viewport_size({"width": int(width), "height": int(height)})
                page.goto(Path(svg_path).resolve().as_uri(), wait_until="load")
                page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
                page.wait_for_timeout(120)
                fd, tmp_name = tempfile.mkstemp(dir=out_file.parent, prefix="." + out_file.name, suffix=".png")
                os.close(fd)
                try:
                    page.screenshot(path=tmp_name, omit_background=False)
                    os.replace(tmp_name, out_file)
                finally:
                    if os.path.exists(tmp_name):
                        os.unlink(tmp_name)
                written.append(out_file)
        finally:
            browser.close()
    return written


_CJK_FONT_CANDIDATES = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)


def _load_overview_font(size=15):
    """Load a TrueType CJK font for PIL overview labels, falling back safely."""
    from PIL import ImageFont

    for font_path in _CJK_FONT_CANDIDATES:
        if os.path.isfile(font_path):
            try:
                return ImageFont.truetype(font_path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def build_overview_png(page_entries, out_path, canvas):
    """Stitch rendered page PNGs into a high-res 3-column overview.png via PIL."""
    if not page_entries:
        return None
    from PIL import Image, ImageDraw

    label_font = _load_overview_font(size=15)
    cols = 3
    rows = math.ceil(len(page_entries) / cols)
    cell_w = 640
    cell_h = max(180, int(round(cell_w * canvas.height / canvas.width)))
    label_h = 34
    pad = 24

    sheet_w = cols * cell_w + (cols + 1) * pad
    sheet_h = rows * (cell_h + label_h) + (rows + 1) * pad
    sheet = Image.new("RGB", (sheet_w, sheet_h), (20, 22, 28))
    draw = ImageDraw.Draw(sheet)

    for idx, (page_key, title, png_path) in enumerate(page_entries):
        row, col = divmod(idx, cols)
        x = pad + col * (cell_w + pad)
        y = pad + row * (cell_h + label_h + pad)
        draw.rectangle([x, y, x + cell_w - 1, y + label_h - 1], fill=(30, 34, 44))
        label_txt = f"{idx + 1:02d}  {page_key}  {str(title or '')[:32]}"
        draw.text((x + 10, y + 7), label_txt, fill=(236, 240, 248), font=label_font)

        img_y = y + label_h
        with Image.open(png_path) as raw_img:
            rgb = raw_img.convert("RGB")
            rgb.thumbnail((cell_w, cell_h), Image.Resampling.LANCZOS)
            ox = x + (cell_w - rgb.width) // 2
            oy = img_y + (cell_h - rgb.height) // 2
            sheet.paste(rgb, (ox, oy))
        draw.rectangle([x, y, x + cell_w - 1, y + label_h + cell_h - 1], outline=(68, 76, 92), width=1)

    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=out_file.parent, prefix="." + out_file.name, suffix=".png")
    os.close(fd)
    try:
        sheet.save(tmp_name, format="PNG", optimize=True)
        os.replace(tmp_name, out_file)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return out_file
