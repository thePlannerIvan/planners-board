"""Lean Surface Grammar template operations: verify, list, apply, extract, and pack."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
import uuid
import xml.etree.ElementTree as ET

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPTS_DIR.parent
DEFAULT_LIBRARY_DIR = SKILL_ROOT / "assets" / "templates"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from board_store import (  # noqa: E402
    MANIFEST_REL,
    STORE,
    VIEW,
    StoreError,
    _commit_single_working,
    _sync_working_views,
    atomic,
    encoded,
    initialize as init_store_head,
    inside,
    load,
    locked,
)
from lib.common import sha256_bytes, sha256_file  # noqa: E402
from lib.svg_style_inline import SVG_NS, css_declarations, upsert_root_theme_style  # noqa: E402

ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")

PACK_CONTRACT = "surface-grammar-pack/1"
ALLOWED_SURFACE_MODES = frozenset({"wireframe", "editorial-flat", "bento", "dark-cockpit"})
GENERIC_FONT_FAMILIES = frozenset({
    "sans-serif",
    "serif",
    "monospace",
    "cursive",
    "fantasy",
    "system-ui",
    "-apple-system",
    "blinkmacsystemfont",
    "ui-sans-serif",
    "ui-serif",
    "ui-monospace",
    "ui-rounded",
    "emoji",
    "math",
    "fangsong",
})

COLOR_TOKENS = (
    "bg",
    "surface",
    "surface-muted",
    "ink",
    "ink-2",
    "ink-3",
    "line",
    "line-soft",
    "accent",
    "accent-ink",
    "hub-bg",
    "hub-ink",
    "hub-sub",
)
LENGTH_TOKENS = ("radius", "stroke-width")
SIZE_TOKENS = ("size-h1", "size-h2", "size-body", "size-caption")
FONT_TOKENS = ("font-sans", "font-num")
REQUIRED_TOKENS = ("surface-mode",) + LENGTH_TOKENS + COLOR_TOKENS + FONT_TOKENS + SIZE_TOKENS

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})$")
_HEX_LITERAL_RE = re.compile(r"#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b")
_CSS_LENGTH_RE = re.compile(r"^(?:0|(?:[0-9]+(?:\.[0-9]+)?)(?:px|rem|em|pt|%))$")
_RANGE_VALUE_RE = re.compile(r"\d+\s*(?:px|pt|em|rem|%)?\s*[-–]\s*\d+")
_VAR_REF_RE = re.compile(r"var\(\s*--([A-Za-z0-9_-]+)")
_ROOT_BLOCK_RE = re.compile(r":root\s*\{([^}]*)\}", re.S)
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_TEMPLATE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


def parse_tokens_css(css_text):
    """Extract custom properties declared inside `:root { ... }` from tokens.css."""
    cleaned = _CSS_COMMENT_RE.sub("", css_text or "")
    matches = _ROOT_BLOCK_RE.findall(cleaned)
    if not matches:
        return {}
    decls = {}
    for block in matches:
        for key, value in css_declarations(block).items():
            if key.startswith("--"):
                decls[key[2:]] = value
    return decls


def _hex_to_rgb(hex_color):
    raw = hex_color.strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    return tuple(int(raw[i : i + 2], 16) for i in (0, 2, 4))


def _relative_luminance(rgb):
    def _lin(channel):
        c = channel / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast_ratio(hex_a, hex_b):
    """Compute WCAG 2.x relative luminance contrast ratio between two hex colors."""
    la = _relative_luminance(_hex_to_rgb(hex_a))
    lb = _relative_luminance(_hex_to_rgb(hex_b))
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _first_font_family(font_stack):
    first = str(font_stack or "").split(",", 1)[0].strip().strip("\"'").strip()
    return first


def _length_px(value):
    match = re.match(r"^([0-9]+(?:\.[0-9]+)?)px$", str(value or "").strip())
    return float(match.group(1)) if match else None


def _pack_files(pack_dir):
    root = Path(pack_dir)
    return sorted(
        p for p in root.rglob("*")
        if p.is_file() and p.name != "manifest.json" and not any(part.startswith(".") for part in p.relative_to(root).parts)
    )


def compute_pack_hashes(pack_dir):
    root = Path(pack_dir)
    files = {p.relative_to(root).as_posix(): sha256_file(p) for p in _pack_files(root)}
    pack_sha = sha256_bytes(json.dumps(files, sort_keys=True).encode("utf-8"))
    return files, pack_sha


def _validate_tokens_css(tokens_path):
    issues = []
    if not tokens_path.is_file():
        return {}, ["Missing required file: tokens.css"]
    raw = tokens_path.read_text(encoding="utf-8")
    if ":root" not in raw:
        issues.append("tokens.css must declare :root { ... }")
    tokens = parse_tokens_css(raw)
    if not tokens:
        issues.append("tokens.css contains no CSS custom properties inside :root")
        return tokens, issues

    for name in REQUIRED_TOKENS:
        if not tokens.get(name):
            issues.append(f"tokens.css missing required Surface Grammar token: --{name}")

    for name, value in tokens.items():
        if _RANGE_VALUE_RE.search(value):
            issues.append(f"tokens.css: --{name} looks like a range ({value!r}); single values only")

    mode = tokens.get("surface-mode", "")
    if mode and mode not in ALLOWED_SURFACE_MODES:
        issues.append(
            f"tokens.css: --surface-mode must be one of {sorted(ALLOWED_SURFACE_MODES)}, got {mode!r}"
        )

    for name in LENGTH_TOKENS + SIZE_TOKENS:
        val = tokens.get(name, "")
        if val and not _CSS_LENGTH_RE.fullmatch(val):
            issues.append(f"tokens.css: --{name} must be a valid CSS length, got {val!r}")

    body_px = _length_px(tokens.get("size-body"))
    if body_px is not None and body_px < 14:
        issues.append(f"tokens.css: --size-body ({body_px}px) must be >= 14px for readability")
    caption_px = _length_px(tokens.get("size-caption"))
    if caption_px is not None and caption_px < 12:
        issues.append(f"tokens.css: --size-caption ({caption_px}px) must be >= 12px for readability")

    for name in COLOR_TOKENS:
        val = tokens.get(name, "")
        if val and not _HEX_COLOR_RE.fullmatch(val):
            issues.append(f"tokens.css: --{name} must be a hex color (#RRGGBB), got {val!r}")

    for fg, bg in (("accent-ink", "accent"), ("hub-ink", "hub-bg"), ("ink", "bg")):
        if _HEX_COLOR_RE.fullmatch(tokens.get(fg, "")) and _HEX_COLOR_RE.fullmatch(tokens.get(bg, "")):
            ratio = contrast_ratio(tokens[fg], tokens[bg])
            if ratio < 4.5:
                issues.append(
                    f"tokens.css contrast pair --{fg} ({tokens[fg]}) on --{bg} ({tokens[bg]}) is {ratio:.2f}:1 (< 4.5:1)"
                )

    for name in FONT_TOKENS:
        val = tokens.get(name, "")
        if not val:
            continue
        first = _first_font_family(val)
        if not first or first.lower() in GENERIC_FONT_FAMILIES:
            issues.append(
                f"tokens.css: --{name} must place a concrete font first (not generic {first!r})"
            )

    return tokens, issues


def _validate_spec_md(spec_path):
    issues = []
    if not spec_path.is_file():
        return ["Missing required file: SPEC.md"]
    text = spec_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not text.strip():
        issues.append("SPEC.md must not be empty")
    if len(lines) > 40:
        issues.append(f"SPEC.md exceeds 40 lines ({len(lines)} lines)")
    if re.search(r"\|\s*\|\s*\|", text):
        issues.append("SPEC.md contains empty table cells")
    hexes = _HEX_LITERAL_RE.findall(text)
    if hexes:
        issues.append(f"SPEC.md must not duplicate hex colors from tokens.css: {sorted(set(hexes))}")
    return issues


def _validate_layout_svg(svg_path, tokens, pack_dir):
    issues = []
    rel = svg_path.relative_to(pack_dir).as_posix()
    raw = svg_path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ET.fromstring(raw)
    except ET.ParseError as exc:
        return [f"{rel}: invalid XML/SVG ({exc})"]
    if tree.tag.split("}")[-1] != "svg":
        issues.append(f"{rel}: root element must be <svg>")
    if not tree.get("viewBox"):
        issues.append(f"{rel}: missing viewBox")

    var_refs = set()
    for node in tree.iter():
        tag = node.tag.split("}")[-1]
        if tag in ("marker", "filter", "script", "foreignObject"):
            issues.append(f"{rel}: forbidden element <{tag}>")
        for attr, val in node.attrib.items():
            text = str(val or "")
            for ref in _VAR_REF_RE.findall(text):
                var_refs.add(ref)
            if attr in ("fill", "stroke") and _HEX_LITERAL_RE.search(text):
                issues.append(f"{rel}: hardcoded hex color in {attr}={text!r}; use var(--...) tokens")
            if attr == "font-family" and "var(" not in text:
                first = _first_font_family(text)
                if not first or first.lower() in GENERIC_FONT_FAMILIES:
                    issues.append(f"{rel}: font-family must use var(--font-*) or concrete font first")
        if tag == "style":
            for ref in _VAR_REF_RE.findall("".join(node.itertext())):
                var_refs.add(ref)

    if not var_refs:
        issues.append(f"{rel}: layout SVG must reference Surface Grammar var(--...) tokens")
    undefined = sorted(ref for ref in var_refs if ref not in tokens)
    if undefined:
        issues.append(f"{rel}: references undefined tokens not in tokens.css: {undefined}")
    return issues


def _validate_layouts(pack_dir, tokens):
    issues = []
    layouts_path = pack_dir / "layouts.json"
    layouts_dir = pack_dir / "layouts"
    previews_dir = pack_dir / "previews"
    if not layouts_path.is_file():
        return [], ["Missing required file: layouts.json"]
    if not layouts_dir.is_dir():
        return [], ["Missing required directory: layouts/"]
    if not previews_dir.is_dir():
        return [], ["Missing required directory: previews/"]

    try:
        doc = json.loads(layouts_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [], [f"layouts.json is invalid JSON: {exc}"]

    items = doc.get("layouts") if isinstance(doc, dict) else None
    if not isinstance(items, list) or not items:
        return [], ["layouts.json must define a non-empty 'layouts' array"]

    seen_ids = set()
    seen_families = set()
    referenced_svgs = set()
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            issues.append(f"layouts.json[{idx}] must be an object")
            continue
        lid = str(item.get("layout_id") or "").strip()
        family = str(item.get("family") or "").strip()
        use_for = str(item.get("use_for") or "").strip()
        svg_rel = str(item.get("svg") or "").strip()
        preview_rel = str(item.get("preview") or "").strip()
        if not lid:
            issues.append(f"layouts.json[{idx}] missing layout_id")
            continue
        if lid in seen_ids:
            issues.append(f"layouts.json duplicate layout_id: {lid}")
        seen_ids.add(lid)
        if not family:
            issues.append(f"layout {lid}: missing orthogonal 'family'")
        elif family in seen_families:
            issues.append(f"layout {lid}: duplicate family {family!r} violates orthogonality")
        else:
            seen_families.add(family)
        if not use_for:
            issues.append(f"layout {lid}: missing 'use_for'")

        if not svg_rel:
            issues.append(f"layout {lid}: missing 'svg' path")
        else:
            try:
                svg_path = inside(pack_dir, svg_rel)
            except StoreError:
                issues.append(f"layout {lid}: svg path escapes pack dir: {svg_rel}")
                svg_path = None
            if svg_path is not None:
                if not svg_path.is_file():
                    issues.append(f"layout {lid}: missing svg file: {svg_rel}")
                else:
                    referenced_svgs.add(svg_path.resolve())
                    issues.extend(_validate_layout_svg(svg_path, tokens, pack_dir))

        if not preview_rel:
            issues.append(f"layout {lid}: missing 'preview' path")
        else:
            try:
                preview_path = inside(pack_dir, preview_rel)
            except StoreError:
                issues.append(f"layout {lid}: preview path escapes pack dir: {preview_rel}")
                preview_path = None
            if preview_path is not None:
                if not preview_path.is_file() or preview_path.stat().st_size == 0:
                    issues.append(f"layout {lid}: missing or empty preview file: {preview_rel}")
                elif preview_path.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
                    issues.append(f"layout {lid}: unsupported preview format: {preview_rel}")

    for disk_svg in sorted(layouts_dir.glob("*.svg")):
        if disk_svg.resolve() not in referenced_svgs:
            issues.append(f"Orphan layout SVG not declared in layouts.json: layouts/{disk_svg.name}")

    return items, issues


def verify_pack(pack_dir, *, require_manifest=True):
    """Strictly verify a Surface Grammar template pack directory."""
    pack_dir = Path(pack_dir).resolve()
    issues = []
    if not pack_dir.is_dir():
        return {"ok": False, "code": "missing_pack", "path": str(pack_dir), "issues": [f"Directory not found: {pack_dir}"]}

    if list(pack_dir.rglob(".history")):
        issues.append("Forbidden .history/ directory found in template pack")

    tokens, token_issues = _validate_tokens_css(pack_dir / "tokens.css")
    issues.extend(token_issues)
    issues.extend(_validate_spec_md(pack_dir / "SPEC.md"))
    layouts, layout_issues = _validate_layouts(pack_dir, tokens)
    issues.extend(layout_issues)

    manifest_path = pack_dir / "manifest.json"
    computed_files, computed_sha = compute_pack_hashes(pack_dir)
    manifest = None
    if require_manifest:
        if not manifest_path.is_file():
            issues.append("Missing required file: manifest.json")
        else:
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                issues.append(f"manifest.json is invalid JSON: {exc}")
            if isinstance(manifest, dict):
                if manifest.get("contract") != PACK_CONTRACT:
                    issues.append(f"manifest.json contract must be {PACK_CONTRACT!r}")
                recorded = manifest.get("files")
                if not isinstance(recorded, dict):
                    issues.append("manifest.json missing 'files' hash map")
                else:
                    if recorded != computed_files:
                        missing = sorted(set(recorded) - set(computed_files))
                        extra = sorted(set(computed_files) - set(recorded))
                        changed = sorted(k for k in set(recorded) & set(computed_files) if recorded[k] != computed_files[k])
                        if missing:
                            issues.append(f"manifest.json missing files on disk: {missing}")
                        if extra:
                            issues.append(f"Untracked files not in manifest.json: {extra}")
                        if changed:
                            issues.append(f"manifest.json SHA-256 mismatch for: {changed}")
                if manifest.get("pack_sha256") != computed_sha:
                    issues.append("manifest.json pack_sha256 does not match disk contents")

    return {
        "ok": not issues,
        "template_id": tokens.get("theme-name") or pack_dir.name,
        "label": tokens.get("theme-label") or tokens.get("theme-name") or pack_dir.name,
        "surface_mode": tokens.get("surface-mode", ""),
        "density_default": tokens.get("density-default", "读"),
        "layout_count": len(layouts),
        "pack_sha256": computed_sha,
        "path": str(pack_dir),
        "issues": issues,
    }


def render_svg_previews(pack_dir, *, width=960, height=540, quality=84):
    """Render each layout SVG in pack_dir with tokens.css applied to compressed JPEG previews."""
    from io import BytesIO
    from PIL import Image
    from playwright.sync_api import sync_playwright

    pack_dir = Path(pack_dir).resolve()
    tokens_css = (pack_dir / "tokens.css").read_text(encoding="utf-8")
    layouts_doc = json.loads((pack_dir / "layouts.json").read_text(encoding="utf-8"))
    previews_dir = pack_dir / "previews"
    previews_dir.mkdir(parents=True, exist_ok=True)

    written = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
        for item in layouts_doc.get("layouts", []):
            svg_text = (pack_dir / item["svg"]).read_text(encoding="utf-8")
            html = (
                "<!doctype html><html><head><meta charset='utf-8'>"
                f"<style>{tokens_css}\n"
                "html,body{margin:0;padding:0;width:100%;height:100%;overflow:hidden;background:var(--bg);}"
                "svg{display:block;width:100%;height:100%;}</style></head>"
                f"<body>{svg_text}</body></html>"
            )
            page.set_content(html, wait_until="load")
            png_bytes = page.screenshot(type="png")
            out_path = pack_dir / item["preview"]
            out_path.parent.mkdir(parents=True, exist_ok=True)
            img = Image.open(BytesIO(png_bytes)).convert("RGB")
            if out_path.suffix.lower() in (".jpg", ".jpeg"):
                img.save(out_path, format="JPEG", quality=quality, optimize=True)
            else:
                img.save(out_path, format="PNG", optimize=True)
            written.append(str(out_path))
        browser.close()
    return written


def write_manifest(pack_dir, template_id=None):
    """Write deterministic manifest.json with SHA-256 hashes for all pack files."""
    pack_dir = Path(pack_dir).resolve()
    tokens = parse_tokens_css((pack_dir / "tokens.css").read_text(encoding="utf-8"))
    tid = template_id or tokens.get("theme-name") or pack_dir.name
    files, pack_sha = compute_pack_hashes(pack_dir)
    manifest = {
        "contract": PACK_CONTRACT,
        "template_id": tid,
        "label": tokens.get("theme-label") or tid,
        "surface_mode": tokens.get("surface-mode", ""),
        "pack_sha256": pack_sha,
        "files": files,
    }
    atomic(pack_dir / "manifest.json", encoded(manifest))
    return manifest


def verify_command(target=None, *, library_dir=None, require_manifest=True):
    """Verify either a specific pack directory/ID or all packs in the template library."""
    lib_dir = Path(library_dir).resolve() if library_dir else DEFAULT_LIBRARY_DIR.resolve()
    if target:
        candidate = Path(target)
        if not candidate.exists() and (lib_dir / target).is_dir():
            candidate = lib_dir / target
        res = verify_pack(candidate, require_manifest=require_manifest)
        if not res["ok"]:
            return {
                "ok": False,
                "code": "invalid_template_pack",
                "error": "; ".join(res["issues"]),
                "details": res,
            }
        return {"ok": True, "verified": [res["template_id"]], "results": [res]}

    if not lib_dir.is_dir():
        return {"ok": False, "code": "missing_library", "error": f"Library directory not found: {lib_dir}"}
    pack_dirs = sorted(p for p in lib_dir.iterdir() if p.is_dir() and not p.name.startswith("."))
    if not pack_dirs:
        return {"ok": False, "code": "empty_library", "error": f"No template packs found in {lib_dir}"}

    results = []
    failed = []
    for pack_dir in pack_dirs:
        res = verify_pack(pack_dir, require_manifest=require_manifest)
        results.append(res)
        if not res["ok"]:
            failed.append(f"{pack_dir.name}: {'; '.join(res['issues'])}")

    if failed:
        return {
            "ok": False,
            "code": "invalid_template_pack",
            "error": " | ".join(failed),
            "results": results,
        }
    return {
        "ok": True,
        "library_dir": str(lib_dir),
        "verified": [r["template_id"] for r in results],
        "results": results,
    }


def list_templates(*, library_dir=None):
    """List verified built-in or library template packs with Surface Grammar summaries."""
    lib_dir = Path(library_dir).resolve() if library_dir else DEFAULT_LIBRARY_DIR.resolve()
    if not lib_dir.is_dir():
        return {"ok": False, "code": "missing_library", "error": f"Library directory not found: {lib_dir}"}

    templates = []
    for pack_dir in sorted(p for p in lib_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
        summary = verify_pack(pack_dir, require_manifest=True)
        layouts_doc = load(pack_dir / "layouts.json", {}) or {}
        templates.append(
            {
                "template_id": summary["template_id"],
                "label": summary["label"],
                "surface_mode": summary["surface_mode"],
                "density_default": summary["density_default"],
                "valid": summary["ok"],
                "layout_count": summary["layout_count"],
                "layouts": [
                    {
                        "layout_id": item.get("layout_id"),
                        "family": item.get("family"),
                        "use_for": item.get("use_for"),
                    }
                    for item in layouts_doc.get("layouts", [])
                    if isinstance(item, dict)
                ],
                "pack_sha256": summary["pack_sha256"],
                "path": str(pack_dir),
            }
        )
    return {
        "ok": True,
        "library_dir": str(lib_dir),
        "count": len(templates),
        "templates": templates,
    }


@contextmanager
def _atomic_dir_transaction(target_dir, tag):
    """Stage directory replacement with automatic backup, rollback on error, and cleanup."""
    target = Path(target_dir)
    parent = target.parent
    uid = uuid.uuid4().hex[:8]
    staging_dir = parent / f".{tag}_staging_{uid}"
    backup_dir = parent / f".{tag}_backup_{uid}"
    state = {"swapped": False}

    def commit_swap():
        if target.exists():
            os.replace(target, backup_dir)
        os.replace(staging_dir, target)
        state["swapped"] = True

    try:
        yield staging_dir, commit_swap
    except Exception:
        if state["swapped"]:
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            if backup_dir.exists():
                os.replace(backup_dir, target)
        raise
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        if backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)


def _reskin_project_slides(project, tokens_css_text, head=None, *, theme_arg=None):
    """Non-destructively update `:root` CSS tokens and recompile clean slots in slides/*.svg."""
    from slot_ops import recompile_slide_slots

    slides_dir = Path(project) / VIEW
    if not slides_dir.is_dir():
        return [], [], [], [], []

    clean_keys = set()
    if isinstance(head, dict):
        for key in head.get("order", []):
            meta = head.get("pages", {}).get(key, {})
            prev_hash = meta.get("previous_view_sha256")
            slide_file = slides_dir / f"{key}.svg"
            if prev_hash and slide_file.is_file() and sha256_bytes(slide_file.read_bytes()) == prev_hash:
                clean_keys.add(key)

    reskinned = []
    dirty_skipped = []
    recompiled_slots = []
    dirty_slots_protected = []
    for slide_path in sorted(slides_dir.glob("*.svg")):
        raw = slide_path.read_text(encoding="utf-8")
        try:
            slide_root = ET.fromstring(raw)
        except ET.ParseError:
            continue
        key = slide_path.stem
        upsert_root_theme_style(slide_root, tokens_css_text)
        page_recompiled, page_dirty = recompile_slide_slots(
            project,
            key,
            slide_root,
            theme_arg=theme_arg,
        )
        recompiled_slots.extend(page_recompiled)
        dirty_slots_protected.extend(page_dirty)

        serialized = ET.tostring(slide_root, encoding="unicode")
        if not serialized.endswith("\n"):
            serialized += "\n"
        atomic(slide_path, serialized.encode("utf-8"))
        reskinned.append(key)
        if isinstance(head, dict) and key in head.get("pages", {}) and key not in clean_keys:
            dirty_skipped.append(key)

    committed = []
    if isinstance(head, dict) and clean_keys:
        op_id = f"tpl_apply_{uuid.uuid4().hex[:12]}"
        for key in head.get("order", []):
            if key in clean_keys and key in reskinned:
                res = _commit_single_working(project, head, key, {}, op_id)
                if res.get("committed"):
                    committed.append(key)
        if committed:
            _sync_working_views(project, head, force_keys=tuple(committed))

    return reskinned, committed, dirty_skipped, recompiled_slots, dirty_slots_protected


def apply_template_locked(project, head, template_id, *, library_dir=None, operation_id=None):
    """Apply template pack under caller-held store lock: swaps pack, updates `:root`, recompiles clean slots."""
    t0 = time.perf_counter()
    project = Path(project).resolve()
    lib_dir = Path(library_dir).resolve() if library_dir else DEFAULT_LIBRARY_DIR.resolve()
    source_dir = lib_dir / str(template_id or "").strip()
    if not source_dir.is_dir():
        raise StoreError("unknown_template", f"Template pack not found: {template_id}", template_id=template_id)

    verified = verify_pack(source_dir, require_manifest=True)
    if not verified["ok"]:
        raise StoreError(
            "invalid_template_pack",
            "; ".join(verified["issues"]),
            template_id=template_id,
        )

    manifest_path = project / MANIFEST_REL
    prev_manifest = load(manifest_path, {}) or {}
    prev_theme = ""
    if isinstance(head, dict) and isinstance(head.get("template"), dict):
        prev_theme = str(head["template"].get("template_id") or "")
    elif isinstance(prev_manifest.get("template"), dict):
        prev_theme = str(prev_manifest["template"].get("template_id") or "")

    internal_dir = project / "_internal"
    internal_dir.mkdir(parents=True, exist_ok=True)
    target_dir = internal_dir / "template_pack"

    with _atomic_dir_transaction(target_dir, "template_pack") as (staging_dir, commit_swap):
        shutil.copytree(source_dir, staging_dir)
        staged_check = verify_pack(staging_dir, require_manifest=True)
        if not staged_check["ok"]:
            raise StoreError("invalid_template_pack", "; ".join(staged_check["issues"]))
        commit_swap()

        tokens_path = target_dir / "tokens.css"
        tokens_css_text = tokens_path.read_text(encoding="utf-8")
        applied_at = datetime.now(timezone.utc).isoformat()
        template_ref = {
            "template_id": verified["template_id"],
            "label": verified["label"],
            "surface_mode": verified["surface_mode"],
            "density_default": verified["density_default"],
            "pack_sha256": verified["pack_sha256"],
            "tokens_path": "_internal/template_pack/tokens.css",
            "spec_path": "_internal/template_pack/SPEC.md",
            "layouts_path": "_internal/template_pack/layouts.json",
            "applied_at": applied_at,
        }

        manifest = load(manifest_path, {})
        if not isinstance(manifest, dict):
            manifest = {}
        manifest["template"] = template_ref
        atomic(manifest_path, encoded(manifest))

        reskinned, committed, dirty_skipped, recompiled_slots, dirty_slots_protected = _reskin_project_slides(
            project,
            tokens_css_text,
            head=head,
            theme_arg=str(tokens_path),
        )
        audit = {
            "pending": True,
            "from_theme": prev_theme,
            "to_theme": verified["template_id"],
            "reskinned_at": applied_at,
            "dirty_slots_protected": list(dirty_slots_protected),
        }
        if isinstance(head, dict):
            head["template"] = template_ref
            head["theme_visual_audit"] = audit
            head["updated_at"] = applied_at

    elapsed_ms = round((time.perf_counter() - t0) * 1000)
    return {
        "ok": True,
        "project": str(project),
        "target_dir": str(target_dir),
        "manifest_updated": True,
        "llm_calls": 0,
        "elapsed_ms": elapsed_ms,
        "reskinned_slides": reskinned,
        "committed_pages": committed,
        "dirty_skipped_commit": dirty_skipped,
        "recompiled_slots": recompiled_slots,
        "dirty_slots_protected": dirty_slots_protected,
        "theme_visual_audit": audit,
        **({"operation_id": operation_id} if operation_id else {}),
        **template_ref,
    }


def apply_template(project_dir, template_id, *, library_dir=None):
    """Validate, atomically install a template pack, reskin `:root`, and recompile clean slots."""
    if not project_dir:
        raise StoreError("invalid_project", "Project directory is required")
    project = Path(project_dir).resolve()
    if not project.is_dir():
        raise StoreError("missing_project", f"Project directory not found: {project}")

    head_path = project / STORE / "head.json"
    if head_path.is_file():
        with locked(project):
            head = init_store_head(project)
            result = apply_template_locked(project, head, template_id, library_dir=library_dir)
            _sync_working_views(project, head, force_keys=tuple(result.get("committed_pages") or ()))
            atomic(head_path, encoded(head))
            return result
    return apply_template_locked(project, None, template_id, library_dir=library_dir)


def _set_theme_name_in_css(css_path, template_id):
    raw = css_path.read_text(encoding="utf-8")
    if re.search(r"--theme-name\s*:", raw):
        updated = re.sub(r"(--theme-name\s*:\s*)[^;]+(;)", rf"\g<1>{template_id}\2", raw, count=1)
    else:
        updated = raw.replace(":root {", f":root {{\n  --theme-name: {template_id};", 1)
    css_path.write_text(updated, encoding="utf-8")


def _missing_declared_previews(pack_dir):
    layouts_doc = load(pack_dir / "layouts.json", {})
    if not isinstance(layouts_doc, dict):
        return False
    for item in layouts_doc.get("layouts", []):
        if isinstance(item, dict):
            rel = str(item.get("preview") or "").strip()
            if rel and not (pack_dir / rel).is_file():
                return True
    return not (pack_dir / "previews").is_dir()


def pack_template(source_dir, *, template_id=None, replace=False, library_dir=None):
    """Validate and atomically pack an authored template directory into the template library."""
    src = Path(source_dir).resolve()
    if not src.is_dir():
        raise StoreError("missing_pack", f"Source template directory not found: {src}")
    if list(src.rglob(".history")):
        raise StoreError("invalid_template_pack", "Forbidden .history/ directory found in template pack")

    tokens, token_issues = _validate_tokens_css(src / "tokens.css")
    if token_issues:
        raise StoreError("invalid_template_pack", "; ".join(token_issues))

    tid = str(template_id or tokens.get("theme-name") or src.name).strip()
    if not _TEMPLATE_ID_RE.fullmatch(tid):
        raise StoreError("invalid_template_id", f"template_id must match ^[a-z0-9][a-z0-9-]{{1,62}}$, got {tid!r}")

    lib_dir = Path(library_dir).resolve() if library_dir else DEFAULT_LIBRARY_DIR.resolve()
    lib_dir.mkdir(parents=True, exist_ok=True)
    dest_dir = lib_dir / tid
    if dest_dir.exists() and not replace:
        raise StoreError("template_exists", f"Template '{tid}' already exists; pass --replace to overwrite", template_id=tid)

    with _atomic_dir_transaction(dest_dir, f"pack_{tid}") as (staging_dir, commit_swap):
        shutil.copytree(src, staging_dir, ignore=shutil.ignore_patterns("manifest.json", ".DS_Store"))
        if template_id:
            _set_theme_name_in_css(staging_dir / "tokens.css", tid)
        if _missing_declared_previews(staging_dir):
            # Validate layouts/tokens first before launching Playwright render
            pre_tokens, pre_token_issues = _validate_tokens_css(staging_dir / "tokens.css")
            if pre_token_issues:
                raise StoreError("invalid_template_pack", "; ".join(pre_token_issues))
            if not (staging_dir / "layouts.json").is_file():
                raise StoreError("invalid_template_pack", "Missing required file: layouts.json")
            render_svg_previews(staging_dir)

        manifest = write_manifest(staging_dir, template_id=tid)
        verified = verify_pack(staging_dir, require_manifest=True)
        if not verified["ok"]:
            raise StoreError("invalid_template_pack", "; ".join(verified["issues"]))

        commit_swap()

    return {
        "ok": True,
        "template_id": tid,
        "label": verified["label"],
        "surface_mode": verified["surface_mode"],
        "layout_count": verified["layout_count"],
        "pack_sha256": manifest["pack_sha256"],
        "path": str(dest_dir),
    }
