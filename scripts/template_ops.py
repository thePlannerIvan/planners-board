"""Decoupled Surface Grammar theme and shared Golden Layout operations: verify, list, apply, pack, and audit-done."""
from contextlib import contextmanager
import copy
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
DEFAULT_THEMES_DIR = SKILL_ROOT / "assets" / "themes"
DEFAULT_LAYOUTS_DIR = SKILL_ROOT / "assets" / "layouts"

PROJECT_THEME_REL = "_internal/theme"
LEGACY_PROJECT_PACK_REL = "_internal/template_pack"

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
from lib.css_color import color_contrast_ratio  # noqa: E402
from lib.svg_style_inline import SVG_NS, css_declarations, upsert_root_theme_style  # noqa: E402

ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")

THEME_CONTRACT = "surface-grammar-theme/2"
LEGACY_PACK_CONTRACT = "surface-grammar-pack/1"
LAYOUTS_CONTRACT = "golden-layouts/2"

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
OPTIONAL_LENGTH_TOKENS = ("bar-radius", "node-radius", "node-stroke-width")
OPTIONAL_UNIT_FLOAT_TOKENS = ("grid-opacity", "quadrant-tint-opacity")
SIZE_TOKENS = ("size-h1", "size-h2", "size-body", "size-caption")
FONT_TOKENS = ("font-sans", "font-num")
REQUIRED_TOKENS = ("surface-mode",) + LENGTH_TOKENS + COLOR_TOKENS + FONT_TOKENS + SIZE_TOKENS

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})$")
_HEX_LITERAL_RE = re.compile(r"#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b")
_CSS_LENGTH_RE = re.compile(r"^(?:0|(?:[0-9]+(?:\.[0-9]+)?)(?:px|rem|em|pt|%))$")
_UNIT_FLOAT_RE = re.compile(r"^(?:0(?:\.[0-9]+)?|1(?:\.0+)?|\.[0-9]+)$")
_RANGE_VALUE_RE = re.compile(r"\d+\s*(?:px|pt|em|rem|%)?\s*[-–]\s*\d+")
_VAR_REF_RE = re.compile(r"var\(\s*--([A-Za-z0-9_-]+)")
_ROOT_BLOCK_RE = re.compile(r":root\s*\{([^}]*)\}", re.S)
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_THEME_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
_STATIC_PREVIEW_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp"})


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


def contrast_ratio(color_a, color_b):
    """Compute WCAG 2.1 relative luminance contrast ratio between two CSS colors."""
    return color_contrast_ratio(color_a, color_b)


def resolve_project_theme_dir(project_dir):
    """Return (theme_dir, is_legacy) for a project, preferring `_internal/theme/` with read-only `_internal/template_pack/` fallback."""
    if not project_dir:
        return None, False
    root = Path(project_dir).resolve()
    v2_dir = root / PROJECT_THEME_REL
    if v2_dir.is_dir() and ((v2_dir / "tokens.css").is_file() or (v2_dir / "manifest.json").is_file()):
        return v2_dir, False
    legacy_dir = root / LEGACY_PROJECT_PACK_REL
    if legacy_dir.is_dir() and ((legacy_dir / "tokens.css").is_file() or (legacy_dir / "manifest.json").is_file()):
        return legacy_dir, True
    return None, False


def resolve_project_tokens_path(project_dir):
    """Return active project `tokens.css` path (`_internal/theme/` or legacy `_internal/template_pack/`), or None."""
    theme_dir, _ = resolve_project_theme_dir(project_dir)
    if theme_dir is None:
        return None
    tokens = theme_dir / "tokens.css"
    return tokens if tokens.is_file() else None


def resolve_layouts_dir(library_dir=None, layouts_dir=None):
    if layouts_dir:
        return Path(layouts_dir).resolve()
    if library_dir:
        sibling = Path(library_dir).resolve().parent / "layouts"
        if (sibling / "layouts.json").is_file():
            return sibling
    return DEFAULT_LAYOUTS_DIR.resolve()


def _first_font_family(font_stack):
    return str(font_stack or "").split(",", 1)[0].strip().strip("\"'").strip()


def _length_px(value):
    match = re.match(r"^([0-9]+(?:\.[0-9]+)?)px$", str(value or "").strip())
    return float(match.group(1)) if match else None


def _theme_files(theme_dir):
    root = Path(theme_dir)
    return sorted(
        p for p in root.rglob("*")
        if p.is_file() and p.name != "manifest.json" and not any(part.startswith(".") for part in p.relative_to(root).parts)
    )


def compute_pack_hashes(theme_dir):
    root = Path(theme_dir)
    files = {p.relative_to(root).as_posix(): sha256_file(p) for p in _theme_files(root)}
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

    density = str(tokens.get("density-default") or "").strip().strip("'\"")
    if density and density not in ("读", "讲"):
        issues.append(f"tokens.css: --density-default must be '读' or '讲', got {density!r}")

    for name in LENGTH_TOKENS + SIZE_TOKENS + OPTIONAL_LENGTH_TOKENS:
        val = tokens.get(name, "")
        if val and not _CSS_LENGTH_RE.fullmatch(val):
            issues.append(f"tokens.css: --{name} must be a valid CSS length, got {val!r}")

    for name in OPTIONAL_UNIT_FLOAT_TOKENS:
        val = tokens.get(name, "")
        if val and not _UNIT_FLOAT_RE.fullmatch(val):
            issues.append(f"tokens.css: --{name} must be a unitless float in [0, 1], got {val!r}")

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


def _validate_layout_svg(svg_path, token_sets, base_dir):
    issues = []
    rel = svg_path.relative_to(base_dir).as_posix()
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
        if tag == "rect":
            for dim_attr in ("width", "height"):
                raw_dim = node.get(dim_attr)
                if raw_dim is not None:
                    try:
                        val = float(str(raw_dim).strip().rstrip("px"))
                    except ValueError:
                        val = None
                    if val is not None and val <= 12.0:
                        issues.append(
                            f"{rel}: thin decorative accent strip <rect {dim_attr}={raw_dim!r}> (must be > 12px)"
                        )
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
    for theme_label, tokens in token_sets:
        undefined = sorted(ref for ref in var_refs if ref not in tokens)
        if undefined:
            issues.append(f"{rel}: references tokens undefined in {theme_label}: {undefined}")
    return issues


def verify_layouts(layouts_dir=None, *, theme_token_sets=None):
    """Verify the shared declarative Golden Layout catalog (`assets/layouts/`)."""
    ldir = Path(layouts_dir).resolve() if layouts_dir else DEFAULT_LAYOUTS_DIR.resolve()
    issues = []
    if not ldir.is_dir():
        return {
            "ok": False,
            "path": str(ldir),
            "layout_count": 0,
            "layouts": [],
            "issues": [f"Shared layouts directory not found: {ldir}"],
        }

    if list(ldir.rglob(".history")):
        issues.append("Forbidden .history/ directory found in shared layouts directory")
    if (ldir / "previews").exists():
        issues.append("Forbidden previews/ directory found in shared layouts directory")
    for p in sorted(ldir.rglob("*")):
        if p.is_file() and p.suffix.lower() in _STATIC_PREVIEW_SUFFIXES:
            issues.append(f"Static raster preview not allowed in shared layouts: {p.relative_to(ldir).as_posix()}")

    layouts_path = ldir / "layouts.json"
    if not layouts_path.is_file():
        issues.append("Missing required file: layouts.json")
        return {"ok": False, "path": str(ldir), "layout_count": 0, "layouts": [], "issues": issues}

    try:
        doc = json.loads(layouts_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        issues.append(f"layouts.json is invalid JSON: {exc}")
        return {"ok": False, "path": str(ldir), "layout_count": 0, "layouts": [], "issues": issues}

    if not isinstance(doc, dict):
        issues.append("layouts.json root must be a JSON object")
        return {"ok": False, "path": str(ldir), "layout_count": 0, "layouts": [], "issues": issues}

    if doc.get("contract") != LAYOUTS_CONTRACT:
        issues.append(f"layouts.json contract must be {LAYOUTS_CONTRACT!r}")
    if "theme_id" in doc:
        issues.append("layouts.json must be theme-agnostic (remove 'theme_id')")

    items = doc.get("layouts")
    if not isinstance(items, list) or not items:
        issues.append("layouts.json must define a non-empty 'layouts' array")
        return {"ok": False, "path": str(ldir), "layout_count": 0, "layouts": [], "issues": issues}

    token_sets = list(theme_token_sets) if theme_token_sets else [("Surface Grammar required tokens", set(REQUIRED_TOKENS))]

    seen_ids = set()
    referenced_svgs = set()
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            issues.append(f"layouts.json[{idx}] must be an object")
            continue
        lid = str(item.get("layout_id") or "").strip()
        use_for = str(item.get("use_for") or "").strip()
        svg_rel = str(item.get("svg") or "").strip()
        if not lid:
            issues.append(f"layouts.json[{idx}] missing layout_id")
            continue
        if lid in seen_ids:
            issues.append(f"layouts.json duplicate layout_id: {lid}")
        seen_ids.add(lid)
        if not use_for:
            issues.append(f"layout {lid}: missing 'use_for'")
        if "preview" in item:
            issues.append(f"layout {lid}: static 'preview' path is retired in {LAYOUTS_CONTRACT}")
        if not svg_rel:
            issues.append(f"layout {lid}: missing 'svg' path")
        else:
            try:
                svg_path = inside(ldir, svg_rel)
            except StoreError:
                issues.append(f"layout {lid}: svg path escapes layouts dir: {svg_rel}")
                svg_path = None
            if svg_path is not None:
                if not svg_path.is_file():
                    issues.append(f"layout {lid}: missing svg file: {svg_rel}")
                else:
                    referenced_svgs.add(svg_path.resolve())
                    issues.extend(_validate_layout_svg(svg_path, token_sets, ldir))

    for disk_svg in sorted(ldir.glob("*.svg")):
        if disk_svg.resolve() not in referenced_svgs:
            issues.append(f"Orphan layout SVG not declared in layouts.json: {disk_svg.name}")

    return {
        "ok": not issues,
        "path": str(ldir),
        "layout_count": len(items),
        "layouts": [
            {
                "layout_id": item.get("layout_id"),
                "name": item.get("name") or item.get("layout_id"),
                "use_for": item.get("use_for"),
                "svg": item.get("svg"),
            }
            for item in items
            if isinstance(item, dict) and item.get("layout_id")
        ],
        "issues": issues,
    }


def verify_theme(theme_dir, *, require_manifest=True):
    """Strictly verify a pure Surface Grammar Theme directory (`surface-grammar-theme/2`)."""
    theme_dir = Path(theme_dir).resolve()
    issues = []
    if not theme_dir.is_dir():
        return {"ok": False, "code": "missing_theme", "path": str(theme_dir), "issues": [f"Directory not found: {theme_dir}"]}

    if list(theme_dir.rglob(".history")):
        issues.append("Forbidden .history/ directory found in theme directory")
    for forbidden_name in ("layouts", "previews", "layouts.json"):
        if (theme_dir / forbidden_name).exists():
            issues.append(f"Forbidden legacy entry '{forbidden_name}' inside pure theme directory (layouts live in assets/layouts/)")
    for p in sorted(theme_dir.rglob("*")):
        if p.is_file() and p.suffix.lower() in _STATIC_PREVIEW_SUFFIXES:
            issues.append(f"Static raster preview not allowed inside pure theme directory: {p.relative_to(theme_dir).as_posix()}")

    tokens, token_issues = _validate_tokens_css(theme_dir / "tokens.css")
    issues.extend(token_issues)
    issues.extend(_validate_spec_md(theme_dir / "SPEC.md"))

    manifest_path = theme_dir / "manifest.json"
    computed_files, computed_sha = compute_pack_hashes(theme_dir)
    if require_manifest:
        if not manifest_path.is_file():
            issues.append("Missing required file: manifest.json")
        else:
            manifest = None
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                issues.append(f"manifest.json is invalid JSON: {exc}")
            if isinstance(manifest, dict):
                if manifest.get("contract") != THEME_CONTRACT:
                    issues.append(f"manifest.json contract must be {THEME_CONTRACT!r}")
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

    tid = tokens.get("theme-name") or theme_dir.name
    return {
        "ok": not issues,
        "theme_id": tid,
        "template_id": tid,
        "label": tokens.get("theme-label") or tid,
        "surface_mode": tokens.get("surface-mode", ""),
        "density_default": str(tokens.get("density-default") or "读").strip().strip("'\""),
        "pack_sha256": computed_sha,
        "path": str(theme_dir),
        "issues": issues,
    }


def write_manifest(theme_dir, theme_id=None, template_id=None):
    """Write deterministic manifest.json (`surface-grammar-theme/2`) with SHA-256 hashes for all theme files."""
    theme_dir = Path(theme_dir).resolve()
    tokens = parse_tokens_css((theme_dir / "tokens.css").read_text(encoding="utf-8"))
    tid = theme_id or template_id or tokens.get("theme-name") or theme_dir.name
    files, pack_sha = compute_pack_hashes(theme_dir)
    manifest = {
        "contract": THEME_CONTRACT,
        "theme_id": tid,
        "label": tokens.get("theme-label") or tid,
        "surface_mode": tokens.get("surface-mode", ""),
        "pack_sha256": pack_sha,
        "files": files,
    }
    atomic(theme_dir / "manifest.json", encoded(manifest))
    return manifest


def verify_command(target=None, *, library_dir=None, layouts_dir=None, require_manifest=True):
    """Verify a specific theme directory/ID, or all library themes plus the shared Golden Layout catalog."""
    lib_dir = Path(library_dir).resolve() if library_dir else DEFAULT_THEMES_DIR.resolve()
    if target:
        candidate = Path(target)
        if not candidate.exists() and (lib_dir / target).is_dir():
            candidate = lib_dir / target
        res = verify_theme(candidate, require_manifest=require_manifest)
        if not res["ok"]:
            return {
                "ok": False,
                "code": "invalid_theme",
                "error": "; ".join(res["issues"]),
                "details": res,
            }
        out = {"ok": True, "verified": [res["theme_id"]], "results": [res]}
        if layouts_dir:
            tokens = parse_tokens_css((Path(res["path"]) / "tokens.css").read_text(encoding="utf-8"))
            lres = verify_layouts(layouts_dir, theme_token_sets=[(res["theme_id"], set(tokens))])
            out["layouts"] = lres
            if not lres["ok"]:
                return {
                    "ok": False,
                    "code": "invalid_layouts",
                    "error": "; ".join(lres["issues"]),
                    "results": [res],
                    "layouts": lres,
                }
        return out

    if not lib_dir.is_dir():
        return {"ok": False, "code": "missing_library", "error": f"Themes directory not found: {lib_dir}"}
    theme_dirs = sorted(p for p in lib_dir.iterdir() if p.is_dir() and not p.name.startswith("."))
    if not theme_dirs:
        return {"ok": False, "code": "empty_library", "error": f"No themes found in {lib_dir}"}

    results = []
    failed = []
    token_sets = []
    for theme_dir in theme_dirs:
        res = verify_theme(theme_dir, require_manifest=require_manifest)
        results.append(res)
        if not res["ok"]:
            failed.append(f"{theme_dir.name}: {'; '.join(res['issues'])}")
        tokens_file = theme_dir / "tokens.css"
        if tokens_file.is_file():
            toks = parse_tokens_css(tokens_file.read_text(encoding="utf-8"))
            if toks:
                token_sets.append((theme_dir.name, set(toks)))

    resolved_layouts_dir = resolve_layouts_dir(library_dir=library_dir, layouts_dir=layouts_dir)
    layouts_res = verify_layouts(resolved_layouts_dir, theme_token_sets=token_sets or None)
    if not layouts_res["ok"]:
        failed.append(f"layouts: {'; '.join(layouts_res['issues'])}")

    if failed:
        return {
            "ok": False,
            "code": "invalid_theme" if any(not r["ok"] for r in results) else "invalid_layouts",
            "error": " | ".join(failed),
            "results": results,
            "layouts": layouts_res,
        }
    return {
        "ok": True,
        "library_dir": str(lib_dir),
        "layouts_dir": str(resolved_layouts_dir),
        "verified": [r["theme_id"] for r in results],
        "results": results,
        "layouts": layouts_res,
    }


def list_themes(*, library_dir=None, layouts_dir=None):
    """List verified built-in or library Surface Grammar themes and the shared Golden Layout catalog."""
    lib_dir = Path(library_dir).resolve() if library_dir else DEFAULT_THEMES_DIR.resolve()
    if not lib_dir.is_dir():
        return {"ok": False, "code": "missing_library", "error": f"Themes directory not found: {lib_dir}"}

    themes = []
    for theme_dir in sorted(p for p in lib_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
        summary = verify_theme(theme_dir, require_manifest=True)
        themes.append(
            {
                "theme_id": summary["theme_id"],
                "template_id": summary["theme_id"],
                "label": summary["label"],
                "surface_mode": summary["surface_mode"],
                "density_default": summary["density_default"],
                "valid": summary["ok"],
                "pack_sha256": summary["pack_sha256"],
                "path": str(theme_dir),
            }
        )

    resolved_layouts_dir = resolve_layouts_dir(library_dir=library_dir, layouts_dir=layouts_dir)
    layouts_doc = load(resolved_layouts_dir / "layouts.json", {}) or {}
    shared_layouts = [
        {
            "layout_id": item.get("layout_id"),
            "name": item.get("name") or item.get("layout_id"),
            "use_for": item.get("use_for"),
            "svg": item.get("svg"),
        }
        for item in layouts_doc.get("layouts", [])
        if isinstance(item, dict) and item.get("layout_id")
    ]
    return {
        "ok": True,
        "library_dir": str(lib_dir),
        "layouts_dir": str(resolved_layouts_dir),
        "count": len(themes),
        "themes": themes,
        "templates": themes,
        "layout_count": len(shared_layouts),
        "layouts": shared_layouts,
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
        op_id = f"theme_apply_{uuid.uuid4().hex[:12]}"
        for key in head.get("order", []):
            if key in clean_keys and key in reskinned:
                res = _commit_single_working(project, head, key, {}, op_id)
                if res.get("committed"):
                    committed.append(key)
        if committed:
            _sync_working_views(project, head, force_keys=tuple(committed))

    return reskinned, committed, dirty_skipped, recompiled_slots, dirty_slots_protected


def _read_prev_theme_id(head, manifest):
    for container in (head, manifest):
        if not isinstance(container, dict):
            continue
        for key in ("theme", "template"):
            ref = container.get(key)
            if isinstance(ref, dict):
                tid = str(ref.get("theme_id") or ref.get("template_id") or "").strip()
                if tid:
                    return tid
    return ""


def apply_theme_locked(project, head, theme_id, *, library_dir=None, operation_id=None):
    """Apply a pure Surface Grammar Theme under caller-held store lock: swaps `_internal/theme/`, updates `:root`, recompiles clean slots."""
    t0 = time.perf_counter()
    project = Path(project).resolve()
    lib_dir = Path(library_dir).resolve() if library_dir else DEFAULT_THEMES_DIR.resolve()
    source_dir = lib_dir / str(theme_id or "").strip()
    if not source_dir.is_dir():
        raise StoreError("unknown_theme", f"Theme not found: {theme_id}", theme_id=theme_id)

    verified = verify_theme(source_dir, require_manifest=True)
    if not verified["ok"]:
        raise StoreError(
            "invalid_theme",
            "; ".join(verified["issues"]),
            theme_id=theme_id,
        )

    manifest_path = project / MANIFEST_REL
    prev_manifest = load(manifest_path, {}) or {}
    prev_theme = _read_prev_theme_id(head, prev_manifest)

    internal_dir = project / "_internal"
    internal_dir.mkdir(parents=True, exist_ok=True)
    target_dir = internal_dir / "theme"

    with _atomic_dir_transaction(target_dir, "theme") as (staging_dir, commit_swap):
        shutil.copytree(source_dir, staging_dir)
        staged_check = verify_theme(staging_dir, require_manifest=True)
        if not staged_check["ok"]:
            raise StoreError("invalid_theme", "; ".join(staged_check["issues"]))
        commit_swap()

        tokens_path = target_dir / "tokens.css"
        tokens_css_text = tokens_path.read_text(encoding="utf-8")
        applied_at = datetime.now(timezone.utc).isoformat()
        theme_ref = {
            "theme_id": verified["theme_id"],
            "template_id": verified["theme_id"],
            "label": verified["label"],
            "surface_mode": verified["surface_mode"],
            "density_default": verified["density_default"],
            "pack_sha256": verified["pack_sha256"],
            "tokens_path": f"{PROJECT_THEME_REL}/tokens.css",
            "spec_path": f"{PROJECT_THEME_REL}/SPEC.md",
            "applied_at": applied_at,
        }

        manifest = load(manifest_path, {})
        if not isinstance(manifest, dict):
            manifest = {}
        manifest["theme"] = theme_ref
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
            "to_theme": verified["theme_id"],
            "reskinned_at": applied_at,
            "dirty_slots_protected": list(dirty_slots_protected),
        }
        if isinstance(head, dict):
            head["theme"] = theme_ref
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
        **theme_ref,
    }


def apply_theme(project_dir, theme_id, *, library_dir=None):
    """Validate, atomically install a Theme into `_internal/theme/`, reskin `:root`, and recompile clean slots."""
    if not project_dir:
        raise StoreError("invalid_project", "Project directory is required")
    project = Path(project_dir).resolve()
    if not project.is_dir():
        raise StoreError("missing_project", f"Project directory not found: {project}")

    head_path = project / STORE / "head.json"
    if head_path.is_file():
        with locked(project):
            head = init_store_head(project)
            result = apply_theme_locked(project, head, theme_id, library_dir=library_dir)
            _sync_working_views(project, head, force_keys=tuple(result.get("committed_pages") or ()))
            atomic(head_path, encoded(head))
            return result
    return apply_theme_locked(project, None, theme_id, library_dir=library_dir)


def audit_done_locked(head, *, note=None, task_id=None, resolved_at=None):
    """Explicitly clear `theme_visual_audit.pending` inside caller-held store lock."""
    audit = head.get("theme_visual_audit")
    if not isinstance(audit, dict):
        audit = {"pending": False}
        head["theme_visual_audit"] = audit
    was_pending = audit.get("pending") is True
    ts = resolved_at or datetime.now(timezone.utc).isoformat()
    audit["pending"] = False
    if was_pending:
        audit["resolved_at"] = ts
        if task_id:
            audit["resolved_by_task"] = task_id
        else:
            audit["resolved_by"] = "theme_audit_done"
        if note:
            audit["audit_note"] = str(note)
        head["updated_at"] = ts
    return was_pending, copy.deepcopy(audit)


def audit_done(project_dir, *, note=None):
    """Standalone `board.py theme audit-done <project>` command to clear Deferred Visual Audit explicitly."""
    if not project_dir:
        raise StoreError("invalid_project", "Project directory is required")
    project = Path(project_dir).resolve()
    if not project.is_dir():
        raise StoreError("missing_project", f"Project directory not found: {project}")
    head_path = project / STORE / "head.json"
    if not head_path.is_file():
        raise StoreError("missing_store", f"Board store not initialized: {project}")
    with locked(project):
        head = init_store_head(project)
        was_pending, audit = audit_done_locked(head, note=note)
        if was_pending:
            atomic(head_path, encoded(head))
    return {
        "ok": True,
        "project": str(project),
        "was_pending": was_pending,
        "cleared": was_pending,
        "theme_visual_audit": audit,
    }


def _set_theme_name_in_css(css_path, theme_id):
    raw = css_path.read_text(encoding="utf-8")
    if re.search(r"--theme-name\s*:", raw):
        updated = re.sub(r"(--theme-name\s*:\s*)[^;]+(;)", rf"\g<1>{theme_id}\2", raw, count=1)
    else:
        updated = raw.replace(":root {", f":root {{\n  --theme-name: {theme_id};", 1)
    css_path.write_text(updated, encoding="utf-8")


def pack_theme(source_dir, *, theme_id=None, template_id=None, replace=False, library_dir=None):
    """Validate and atomically pack a pure 2-file Theme (`tokens.css` + `SPEC.md`) into `assets/themes/`."""
    src = Path(source_dir).resolve()
    if not src.is_dir():
        raise StoreError("missing_theme", f"Source theme directory not found: {src}")
    if list(src.rglob(".history")):
        raise StoreError("invalid_theme", "Forbidden .history/ directory found in theme directory")

    tokens, token_issues = _validate_tokens_css(src / "tokens.css")
    if token_issues:
        raise StoreError("invalid_theme", "; ".join(token_issues))

    explicit_id = theme_id or template_id
    tid = str(explicit_id or tokens.get("theme-name") or src.name).strip()
    if not _THEME_ID_RE.fullmatch(tid):
        raise StoreError("invalid_theme_id", f"theme_id must match ^[a-z0-9][a-z0-9-]{{1,62}}$, got {tid!r}")

    lib_dir = Path(library_dir).resolve() if library_dir else DEFAULT_THEMES_DIR.resolve()
    lib_dir.mkdir(parents=True, exist_ok=True)
    dest_dir = lib_dir / tid
    if dest_dir.exists() and not replace:
        raise StoreError("theme_exists", f"Theme '{tid}' already exists; pass --replace to overwrite", theme_id=tid)

    with _atomic_dir_transaction(dest_dir, f"pack_{tid}") as (staging_dir, commit_swap):
        shutil.copytree(src, staging_dir, ignore=shutil.ignore_patterns("manifest.json", ".DS_Store"))
        if explicit_id:
            _set_theme_name_in_css(staging_dir / "tokens.css", tid)

        manifest = write_manifest(staging_dir, theme_id=tid)
        verified = verify_theme(staging_dir, require_manifest=True)
        if not verified["ok"]:
            raise StoreError("invalid_theme", "; ".join(verified["issues"]))

        commit_swap()

    return {
        "ok": True,
        "theme_id": tid,
        "template_id": tid,
        "label": verified["label"],
        "surface_mode": verified["surface_mode"],
        "pack_sha256": manifest["pack_sha256"],
        "path": str(dest_dir),
    }
