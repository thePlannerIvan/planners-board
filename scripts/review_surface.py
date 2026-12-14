"""Review surface contract, Workbench HTML generator, and dual-host launcher for planners-board."""
import argparse
import base64
import json
import os
from pathlib import Path
import shlex
import sys
import uuid
import xml.etree.ElementTree as ET

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from board_store import (  # noqa: E402
    CONTENT_REL,
    MANIFEST_REL,
    PNG as PREVIEW_PAGES_REL,
    SOURCE_ASSETS_REL,
    STORE,
    StoreError,
    atomic,
    commit as store_commit,
    encoded,
    ensure as store_ensure,
    load,
)
from lib.common import sha256_bytes, sha256_file  # noqa: E402
from lib.planners_modules import resolve_module  # noqa: E402
from lib.session_lease import takeover_dsh  # noqa: E402
from lib.svg_style_inline import (  # noqa: E402
    SVG_NS,
    inline_svg_styles_and_vars,
    strip_style_elements,
    upsert_root_theme_style,
)
from lib.workbench_html_builder import build_workbench_html, builder_fingerprint  # noqa: E402
from template_ops import (  # noqa: E402
    DEFAULT_THEMES_DIR,
    LEGACY_PACK_CONTRACT,
    THEME_CONTRACT,
    resolve_layouts_dir,
    resolve_project_theme_dir,
)

sys.path.insert(0, str(resolve_module("planners-review-core") / "scripts" / "lib"))
import review_host  # noqa: E402

ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")

REVIEW_DIR_REL = "_internal/05_review"
SURFACE_REL = f"{REVIEW_DIR_REL}/review-surface.json"
ENTRY_REL = "02_visual_review.html"
SNAPSHOT_REL = f"{REVIEW_DIR_REL}/snapshot.json"
DRAFT_REL = f"{REVIEW_DIR_REL}/draft.json"

SURFACE_ID = "planners-board/visual"
COMMAND_BACKEND = "planners-board/1"
WAKE_TEXT = "planners-board event=task unit={unit}"


def surface_path(root):
    """Return the review-surface.json path for a planners-board project."""
    return Path(root) / SURFACE_REL


def host_state_path(root):
    """Return the local review host state file path."""
    return surface_path(root).parent / review_host.HOST_STATE_NAME


def surface_document(root):
    """Build the review-surface/2.0.0 contract pointing at planners-board/1."""
    base = surface_path(root).parent.resolve()
    up = os.path.relpath(Path(root).resolve(), base)
    return {
        "contract_version": review_host.CONTRACT_VERSION,
        "id": SURFACE_ID,
        "title": "Planner's Board · 商业视觉画布",
        "description": "持续编辑 SVG 画布与视觉插槽，保存当前版本并提交修改任务。",
        "project_root": up,
        "dir": up,
        "entry": ENTRY_REL,
        "draft": "draft.json",
        "wake": {"mode": "steer", "text": WAKE_TEXT},
        "capabilities": ["asset-upload", "draft", "command"],
        "command_backend": COMMAND_BACKEND,
        "watch": ["snapshot.json", "../store/head.json", "../store/session_lease.json"],
    }


def write_surface(root):
    """Write review-surface.json idempotently via planners-review-core."""
    path = surface_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    return review_host.write_surface(path, surface_document(root))


def validate_surface(root):
    """Validate review-surface.json via planners-review-core validator."""
    return review_host.validate_surface(surface_path(root))


def _applied_theme(root):
    theme_dir, _ = resolve_project_theme_dir(root)
    if theme_dir is not None:
        manifest = load(theme_dir / "manifest.json", {}) or {}
        return manifest, theme_dir
    return {}, None


def _load_shared_layouts(library_root=None, layouts_root=None, fallback_pack=None):
    candidates = []
    if library_root != "" or layouts_root:
        candidates.append(resolve_layouts_dir(library_dir=library_root, layouts_dir=layouts_root))
    if fallback_pack is not None:
        candidates.append(Path(fallback_pack).resolve())

    for base_dir in candidates:
        layouts_json = base_dir / "layouts.json"
        if not layouts_json.is_file():
            continue
        doc = load(layouts_json, {}) or {}
        items = []
        for item in doc.get("layouts", []):
            if not isinstance(item, dict) or not item.get("layout_id"):
                continue
            lid = str(item["layout_id"])
            svg_rel = str(item.get("svg") or "")
            svg_markup = ""
            if svg_rel:
                svg_src = (base_dir / svg_rel).resolve()
                if base_dir in svg_src.parents and svg_src.suffix.lower() == ".svg" and svg_src.is_file():
                    svg_markup = svg_src.read_text(encoding="utf-8")
            items.append(
                {
                    "layout_id": lid,
                    "name": str(item.get("name") or item.get("family") or lid),
                    "number": str(item.get("family") or ""),
                    "description": str(item.get("use_for") or ""),
                    "svg": svg_markup,
                }
            )
        if items:
            return items, base_dir
    return [], None


def _render_themed_svg_data_uri(svg_markup, tokens_css):
    """Apply theme CSS tokens directly to a shared layout SVG and encode as crisp vector data URI."""
    if not svg_markup:
        return ""
    try:
        svg_root = ET.fromstring(svg_markup)
        if tokens_css:
            upsert_root_theme_style(svg_root, tokens_css)
            inline_svg_styles_and_vars(svg_root)
            strip_style_elements(svg_root)
        rendered = ET.tostring(svg_root, encoding="utf-8")
    except (ET.ParseError, ValueError):
        rendered = svg_markup.encode("utf-8")
    return "data:image/svg+xml;base64," + base64.b64encode(rendered).decode("ascii")


def _theme_entry(theme_id, manifest, theme_root, shared_layouts, *, applied=False):
    theme_dir = Path(theme_root).resolve()
    tokens_path = theme_dir / "tokens.css"
    tokens_css = tokens_path.read_text(encoding="utf-8") if tokens_path.is_file() else ""
    layouts = []
    for item in shared_layouts:
        preview = _render_themed_svg_data_uri(item.get("svg") or "", tokens_css)
        layouts.append(
            {
                "layout_id": item["layout_id"],
                "name": item["name"],
                "number": item.get("number", ""),
                "description": item["description"],
                "preview": preview,
            }
        )
    cover = layouts[0].get("preview", "") if layouts else ""
    surface_mode = str(manifest.get("surface_mode") or "")
    return {
        "template_id": theme_id,
        "theme_id": theme_id,
        "name": str(manifest.get("label") or manifest.get("name") or theme_id),
        "description": str(surface_mode or manifest.get("description") or ""),
        "surface_mode": surface_mode,
        "schema": str(manifest.get("contract") or THEME_CONTRACT),
        "applied": applied,
        "selectable": True,
        "tokens_css": tokens_css,
        "cover": cover,
        "layouts": layouts,
    }


def build_gallery(root, library_root=None, layouts_root=None):
    """Build live vector Theme & shared Golden Layout gallery payload for Workbench (zero PIL/JPEG)."""
    root = Path(root)
    manifest, theme_root = _applied_theme(root)
    applied_id = str(manifest.get("theme_id") or manifest.get("template_id") or "") if manifest else ""
    shared_layouts, _ = _load_shared_layouts(
        library_root=library_root,
        layouts_root=layouts_root,
        fallback_pack=theme_root,
    )

    templates = []
    if theme_root is not None:
        templates.append(
            _theme_entry(
                applied_id or "project-theme",
                manifest,
                theme_root,
                shared_layouts,
                applied=True,
            )
        )
    if library_root != "":
        library = Path(library_root) if library_root else DEFAULT_THEMES_DIR
        if library.is_dir():
            for manifest_path in sorted(library.glob("*/manifest.json")):
                data = load(manifest_path, {}) or {}
                if data.get("contract") not in (THEME_CONTRACT, LEGACY_PACK_CONTRACT):
                    continue
                tid = str(data.get("theme_id") or data.get("template_id") or manifest_path.parent.name)
                if tid == applied_id:
                    continue
                templates.append(_theme_entry(tid, data, manifest_path.parent, shared_layouts, applied=False))

    return {
        "applied_template_id": applied_id,
        "applied_theme_id": applied_id,
        "layouts": shared_layouts,
        "templates": templates,
    }


def gallery_fingerprint(root, library_root=None, layouts_root=None):
    """Compute fingerprint for the applied theme, available themes library, and shared layouts catalog."""
    root = Path(root)
    entries = []
    manifest, theme_root = _applied_theme(root)
    if theme_root is not None:
        tid = str(manifest.get("theme_id") or manifest.get("template_id") or "")
        entries.append(
            [
                "applied",
                tid,
                str(manifest.get("pack_sha256") or ""),
                sha256_file(theme_root / "tokens.css", missing_ok=True),
            ]
        )
    if library_root != "":
        library = Path(library_root) if library_root else DEFAULT_THEMES_DIR
        if library.is_dir():
            for manifest_path in sorted(library.glob("*/manifest.json")):
                data = load(manifest_path, {}) or {}
                if data.get("contract") not in (THEME_CONTRACT, LEGACY_PACK_CONTRACT):
                    continue
                tid = str(data.get("theme_id") or data.get("template_id") or manifest_path.parent.name)
                entries.append(["library", tid, str(data.get("pack_sha256") or "")])
        ldir = resolve_layouts_dir(library_dir=library_root, layouts_dir=layouts_root)
        if ldir.is_dir():
            entries.append(["layouts_json", sha256_file(ldir / "layouts.json", missing_ok=True)])
            for svg_file in sorted(ldir.glob("*.svg")):
                entries.append(["layout_svg", svg_file.name, sha256_file(svg_file, missing_ok=True)])
    return sha256_bytes(json.dumps(entries, ensure_ascii=False, sort_keys=True).encode("utf-8"))[:16]


def template_fingerprint():
    """Return fingerprint of all Workbench HTML/JS/CSS/token sources."""
    return ":".join([builder_fingerprint(), sha256_file(Path(__file__).resolve(), missing_ok=True)])


def _source_digest(root):
    root = Path(root)
    parts = [
        sha256_file(root / CONTENT_REL, missing_ok=True),
        sha256_file(root / SOURCE_ASSETS_REL, missing_ok=True),
        sha256_file(root / MANIFEST_REL, missing_ok=True),
    ]
    return sha256_bytes("|".join(parts).encode("utf-8"))[:16]


def _page_snapshot_summary(root, head):
    order = head.get("order", [])
    revisions = {k: head["pages"][k].get("revision") for k in order}
    png_hashes = {
        k: sha256_file(Path(root) / PREVIEW_PAGES_REL / f"{k}.png", missing_ok=True)
        for k in order
    }
    return revisions, png_hashes


def generate(root, template_path=None, library_root=None, layouts_root=None):
    """Build 02_visual_review.html, _internal/05_review/snapshot.json, and review-surface.json."""
    root = Path(root).resolve()
    head = store_ensure(root)
    content = load(root / CONTENT_REL, {}) or {}
    revisions, png_hashes = _page_snapshot_summary(root, head)

    snap = {
        "review_id": uuid.uuid4().hex,
        "order": list(head["order"]),
        "revisions": revisions,
        "png_hashes": png_hashes,
        "template_sha256": template_fingerprint(),
        "gallery_sha256": gallery_fingerprint(root, library_root, layouts_root=layouts_root),
        "source_sha256": _source_digest(root),
    }

    board_cli = Path(__file__).resolve().with_name("board.py")
    data = {
        "project": content.get("project") or (load(root / MANIFEST_REL, {}) or {}).get("project") or root.name,
        "review_id": snap["review_id"],
        "draft": DRAFT_REL,
        "order": list(head["order"]),
        "export_command_base": f"python3 {shlex.quote(str(board_cli))} export --root {shlex.quote(str(root))}",
        "local_fallback_command": f"python3 {shlex.quote(str(Path(__file__).resolve()))} {shlex.quote(str(root))}",
        "gallery": build_gallery(root, library_root, layouts_root=layouts_root),
        "pages": [],
    }

    by_key = {p.get("page_key"): p for p in content.get("pages", []) if isinstance(p, dict)}
    for key in head["order"]:
        meta = head["pages"][key]
        p_input = by_key.get(key) or meta.get("input") or {}
        stored = store_commit(root, {"op": "get", "page_key": key})
        data["pages"].append(
            {
                "key": key,
                "title": p_input.get("title") or meta.get("title") or key,
                "png": f"{PREVIEW_PAGES_REL}/{key}.png",
                "svgMarkup": stored.get("inline_svg") or "",
                "revision": stored.get("revision"),
                "layout_id": stored.get("layout_id", ""),
                "notes": stored.get("notes", ""),
                "history": stored.get("history", []),
                "parent": stored.get("parent"),
                "version": stored.get("revision") or "",
            }
        )

    html = build_workbench_html(data, template_path=template_path)
    entry_path = root / ENTRY_REL
    atomic(entry_path, html.encode("utf-8"))
    snap["html_sha256"] = sha256_file(entry_path, missing_ok=True)
    atomic(root / SNAPSHOT_REL, encoded(snap))
    write_surface(root)
    validate_surface(root)
    return snap


def _is_snapshot_current(root, library_root=None, layouts_root=None):
    root = Path(root)
    snap = load(root / SNAPSHOT_REL)
    entry = root / ENTRY_REL
    if not isinstance(snap, dict) or not entry.is_file() or not surface_path(root).is_file():
        return False
    if sha256_file(entry, missing_ok=True) != snap.get("html_sha256"):
        return False
    head = store_ensure(root)
    if snap.get("order") != head.get("order"):
        return False
    revisions, png_hashes = _page_snapshot_summary(root, head)
    if snap.get("revisions") != revisions:
        return False
    if snap.get("png_hashes") != png_hashes:
        return False
    if snap.get("template_sha256") != template_fingerprint():
        return False
    if snap.get("gallery_sha256") != gallery_fingerprint(root, library_root, layouts_root=layouts_root):
        return False
    if snap.get("source_sha256") != _source_digest(root):
        return False
    return True


def open_review(project_dir, *, surface_only=False, port=0, open_browser=True, library_root=None, layouts_root=None):
    """Prepare Workbench HTML + review-surface.json and optionally launch local host."""
    if not project_dir:
        raise StoreError("missing_project", "Project root is required")
    root = Path(project_dir).expanduser().resolve()
    if not ((root / STORE / "head.json").is_file() or (root / MANIFEST_REL).is_file()):
        raise StoreError("missing_project", f"Not an initialized planners-board project: {root}")

    if not _is_snapshot_current(root, library_root=library_root, layouts_root=layouts_root):
        generate(root, library_root=library_root, layouts_root=layouts_root)
    else:
        write_surface(root)
        validate_surface(root)

    surface = surface_path(root).resolve()
    entry = (root / ENTRY_REL).resolve()

    if surface_only:
        takeover_dsh(root)
        return {
            "ok": True,
            "status": "surface_ready",
            "surface": str(surface),
            "entry": str(entry),
            "command_backend": COMMAND_BACKEND,
            "host_started": False,
        }

    info = review_host.open_review(surface, port=port, open_browser=open_browser)
    return {
        "ok": True,
        "status": "awaiting_user",
        **info,
        "entry": str(entry),
        "command_backend": COMMAND_BACKEND,
        "host_state": str(host_state_path(root).resolve()),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build and open planners-board Workbench review surface.")
    parser.add_argument("project", help="Project directory")
    parser.add_argument("--surface-only", action="store_true", help="Generate HTML/surface without starting local host")
    parser.add_argument("--port", type=int, default=0, help="Local host port (default: 0 = auto)")
    parser.add_argument("--no-open", action="store_true", help="Do not automatically open browser")
    args = parser.parse_args(argv)
    try:
        result = open_review(
            args.project,
            surface_only=args.surface_only,
            port=args.port,
            open_browser=not args.no_open,
        )
    except (StoreError, ValueError, OSError) as error:
        print(json.dumps({"ok": False, "code": getattr(error, "code", "error"), "error": str(error)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
