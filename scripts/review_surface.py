"""Review surface contract, Workbench HTML generator, and dual-host launcher for planners-board."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import shlex
import sys
import uuid

from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from board_store import (  # noqa: E402
    CONTENT_REL,
    MANIFEST_REL,
    PNG as PREVIEW_PAGES_REL,
    SOURCE_ASSETS_REL,
    STORE,
    VIEW,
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
from lib.workbench_html_builder import build_workbench_html, builder_fingerprint  # noqa: E402
from template_ops import DEFAULT_LIBRARY_DIR, PACK_CONTRACT  # noqa: E402

sys.path.insert(0, str(resolve_module("planners-review-core") / "scripts" / "lib"))
import review_host  # noqa: E402

REVIEW_DIR_REL = "_internal/05_review"
SURFACE_REL = f"{REVIEW_DIR_REL}/review-surface.json"
ENTRY_REL = "02_visual_review.html"
SNAPSHOT_REL = f"{REVIEW_DIR_REL}/snapshot.json"
FEEDBACK_REL = f"{REVIEW_DIR_REL}/feedback.json"
DRAFT_REL = f"{REVIEW_DIR_REL}/draft.json"
GALLERY_REL = f"{REVIEW_DIR_REL}/template_gallery"
HOST_STATE_REL = f"{REVIEW_DIR_REL}/{review_host.HOST_STATE_NAME}"
WAKE_LOG_REL = f"{REVIEW_DIR_REL}/{review_host.WAKE_LOG_NAME}"

SURFACE_ID = "planners-board/visual"
COMMAND_BACKEND = "planners-board/1"
WAKE_TEXT = "{unit} 有新的画布工作台修改任务；读取持久任务及其页面版本，只修改任务范围。"


def _safe_name(value):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(value)).strip(".-") or "item"


def surface_path(root):
    """Return the review-surface.json path for a planners-board project."""
    return Path(root) / SURFACE_REL


def feedback_path(root):
    """Return the feedback.json path relative to the surface file."""
    return surface_path(root).parent / "feedback.json"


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
        "feedback": "feedback.json",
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


def _applied_template(root):
    pack = Path(root) / "_internal" / "template_pack"
    if pack.is_dir():
        manifest = load(pack / "manifest.json", {}) or {}
        return manifest, pack
    return {}, None


def _thumb(root, template_key, key, src, cache):
    src = Path(src)
    if not src.is_file():
        return ""
    relative = f"{GALLERY_REL}/{_safe_name(template_key)}/{_safe_name(key)}.jpg"
    destination = Path(root) / relative
    stamp = f"{src.stat().st_mtime_ns}:{src.stat().st_size}"
    cache_key = f"{template_key}|{key}"
    cached = cache.get(cache_key)
    if isinstance(cached, dict) and cached.get("stamp") == stamp and destination.is_file():
        return relative
    try:
        with Image.open(src) as raw_img:
            image = raw_img.convert("RGB")
            image.thumbnail((640, 360))
            destination.parent.mkdir(parents=True, exist_ok=True)
            image.save(destination, "JPEG", quality=84)
    except (OSError, ValueError):
        return ""
    cache[cache_key] = {"stamp": stamp, "src": str(src)}
    return relative


def _template_entry(root, template_id, manifest, pack_root, cache, *, applied=False):
    pack = Path(pack_root).resolve()
    layouts_doc = load(pack / "layouts.json", {}) or {}
    layouts = []
    for item in layouts_doc.get("layouts", []):
        if not isinstance(item, dict) or not item.get("layout_id"):
            continue
        lid = str(item["layout_id"])
        preview_rel = str(item.get("preview") or "")
        thumb = _thumb(root, template_id, lid, pack / preview_rel, cache) if preview_rel else ""
        if not thumb and item.get("svg"):
            svg_src = (pack / str(item["svg"])).resolve()
            if pack in svg_src.parents and svg_src.suffix.lower() == ".svg" and svg_src.is_file():
                thumb = "data:image/svg+xml;base64," + base64.b64encode(svg_src.read_bytes()).decode("ascii")
        layouts.append(
            {
                "layout_id": lid,
                "name": str(item.get("name") or item.get("family") or lid),
                "number": str(item.get("family") or ""),
                "description": str(item.get("use_for") or ""),
                "preview": thumb,
            }
        )
    cover = layouts[0].get("preview", "") if layouts else ""
    return {
        "template_id": template_id,
        "name": str(manifest.get("label") or manifest.get("name") or template_id),
        "description": str(manifest.get("surface_mode") or manifest.get("description") or ""),
        "schema": str(manifest.get("contract") or PACK_CONTRACT),
        "applied": applied,
        "selectable": True,
        "cover": cover,
        "layouts": layouts,
    }


def build_gallery(root, library_root=None):
    """Build Surface Grammar template & golden-layout gallery payload for Workbench."""
    root = Path(root)
    cache_path = root / GALLERY_REL / "cache.json"
    cache = load(cache_path, {})
    if not isinstance(cache, dict):
        cache = {}
    manifest, pack_root = _applied_template(root)
    applied_id = str(manifest.get("template_id") or "") if manifest else ""
    templates = []
    if pack_root:
        templates.append(
            _template_entry(root, applied_id or "project-template", manifest, pack_root, cache, applied=True)
        )
    if library_root != "":
        library = Path(library_root) if library_root else DEFAULT_LIBRARY_DIR
        if library.is_dir():
            for manifest_path in sorted(library.glob("*/manifest.json")):
                data = load(manifest_path, {}) or {}
                if data.get("contract") != PACK_CONTRACT:
                    continue
                tid = str(data.get("template_id") or manifest_path.parent.name)
                if tid == applied_id:
                    continue
                templates.append(_template_entry(root, tid, data, manifest_path.parent, cache, applied=False))
    atomic(cache_path, encoded(cache))
    return {"applied_template_id": applied_id, "templates": templates}


def gallery_fingerprint(root, library_root=None):
    """Compute fingerprint for the applied pack and available Surface Grammar library."""
    root = Path(root)
    entries = []
    manifest, pack_root = _applied_template(root)
    if pack_root:
        entries.append(["applied", str(manifest.get("template_id") or ""), str(manifest.get("pack_sha256") or "")])
    if library_root != "":
        library = Path(library_root) if library_root else DEFAULT_LIBRARY_DIR
        if library.is_dir():
            for manifest_path in sorted(library.glob("*/manifest.json")):
                data = load(manifest_path, {}) or {}
                if data.get("contract") != PACK_CONTRACT:
                    continue
                entries.append(
                    ["library", str(data.get("template_id") or manifest_path.parent.name), str(data.get("pack_sha256") or "")]
                )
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


def _previous_page_feedback(root, revisions):
    old = (load(Path(root) / FEEDBACK_REL, {}) or {}).get("pages", {})
    if not isinstance(old, dict):
        return {}
    carried = {}
    for key, rev in revisions.items():
        item = old.get(key)
        if not isinstance(item, dict) or item.get("revision") == rev:
            continue
        carried[key] = {
            "previousFeedback": str(item.get("feedback") or ""),
            "previousAnnotations": item.get("annotations") or [],
            "previousAssets": item.get("assets") or [],
        }
    return carried


def generate(root, template_path=None, library_root=None):
    """Build 02_visual_review.html, _internal/05_review/snapshot.json, and review-surface.json."""
    root = Path(root).resolve()
    head = store_ensure(root)
    content = load(root / CONTENT_REL, {}) or {}
    revisions, png_hashes = _page_snapshot_summary(root, head)
    carried = _previous_page_feedback(root, revisions)

    snap = {
        "review_id": uuid.uuid4().hex,
        "order": list(head["order"]),
        "revisions": revisions,
        "png_hashes": png_hashes,
        "template_sha256": template_fingerprint(),
        "gallery_sha256": gallery_fingerprint(root, library_root),
        "source_sha256": _source_digest(root),
    }

    board_cli = Path(__file__).resolve().with_name("board.py")
    data = {
        "project": content.get("project") or (load(root / MANIFEST_REL, {}) or {}).get("project") or root.name,
        "review_id": snap["review_id"],
        "snapshot": SNAPSHOT_REL,
        "draft": DRAFT_REL,
        "order": list(head["order"]),
        "workbench_root": str(root),
        "canvas": head.get("canvas") or {"width": 1920, "height": 1080},
        "export_command_base": f"python3 {shlex.quote(str(board_cli))} export --root {shlex.quote(str(root))}",
        "local_fallback_command": f"python3 {shlex.quote(str(Path(__file__).resolve()))} {shlex.quote(str(root))}",
        "gallery": build_gallery(root, library_root),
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
                "svg": f"{VIEW}/{key}.svg",
                "svgMarkup": stored.get("inline_svg") or "",
                "revision": stored.get("revision"),
                "layout_id": stored.get("layout_id", ""),
                "svg_path": stored.get("svg_path", ""),
                "notes": stored.get("notes", ""),
                "human_text_ledger": stored.get("human_text_ledger", {"edits": {}, "deleted": {}}),
                "human_asset_ledger": stored.get("human_asset_ledger", {}),
                "history": stored.get("history", []),
                "parent": stored.get("parent"),
                "preview_pending": not (root / PREVIEW_PAGES_REL / f"{key}.png").is_file(),
                "version": stored.get("revision") or "",
                "png_sha256": png_hashes.get(key, ""),
                "assets": stored.get("assets", []),
                **carried.get(key, {}),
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


def _is_snapshot_current(root, library_root=None):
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
    if snap.get("gallery_sha256") != gallery_fingerprint(root, library_root):
        return False
    if snap.get("source_sha256") != _source_digest(root):
        return False
    return True


def open_review(project_dir, *, surface_only=False, port=0, open_browser=True, library_root=None):
    """Prepare Workbench HTML + review-surface.json and optionally launch local host."""
    if not project_dir:
        raise StoreError("missing_project", "Project root is required")
    root = Path(project_dir).expanduser().resolve()
    if not ((root / STORE / "head.json").is_file() or (root / MANIFEST_REL).is_file()):
        raise StoreError("missing_project", f"Not an initialized planners-board project: {root}")

    if not _is_snapshot_current(root, library_root=library_root):
        generate(root, library_root=library_root)
    else:
        write_surface(root)
        validate_surface(root)

    surface = surface_path(root).resolve()
    entry = (root / ENTRY_REL).resolve()
    fb = feedback_path(root).resolve()

    if surface_only:
        takeover_dsh(root)
        return {
            "ok": True,
            "status": "surface_ready",
            "surface": str(surface),
            "entry": str(entry),
            "feedback_path": str(fb),
            "command_backend": COMMAND_BACKEND,
            "host_started": False,
        }

    info = review_host.open_review(surface, port=port, open_browser=open_browser)
    return {
        "ok": True,
        "status": "awaiting_user",
        **info,
        "entry": str(entry),
        "feedback_path": str(fb),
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
