"""Lean immutable revision store for planners-board with direct slides/<page_key>.svg views."""
import argparse
import copy
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import math
import mimetypes
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from lib.canvas_frame import project_frame
from lib.common import (
    ALLOWED_IMAGE_EXTENSIONS,
    atomic_bytes as atomic,
    encode_json as encoded,
    image_dimensions,
    sha256_bytes as digest,
)
from lib.guards import (
    ID_ATTR,
    XLINK,
    analyze_baseline_copy,
    diff_svg_text_runs,
    evaluate_text_guard,
    join_text_element,
    norm_compact,
    verify_asset_guard,
)
from lib.session_lease import public_lease_view
from lib.svg_inline_view import prepare_inline_svg
from lib.svg_style_inline import css_declarations, extract_custom_props, resolve_var_string

STORE = "_internal/store"
VIEW = "slides"
PNG = "_internal/preview/pages"
CONTENT_REL = "_internal/content/page_content.json"
MANIFEST_REL = "_internal/manifest.json"
SOURCE_ASSETS_REL = "_internal/source/source_assets.json"
IMAGE_ASSET_DIRS = ("_internal/uploads", "_internal/source")
MAX_HEAD_OPERATIONS = 128

ALLOWED_PRESERVE_ASPECT_RATIOS = ("xMidYMid slice", "xMidYMid meet")
KEY = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
LAYOUT_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
MODEL_ONLY_OPS = frozenset({"commit_working", "add_page", "delete_page", "resolve", "update_copy", "add_asset"})

ET.register_namespace("", "http://www.w3.org/2000/svg")
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")


class StoreError(ValueError):
    """Domain error with machine-readable code and optional diagnostic details."""

    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details


def now():
    return datetime.now(timezone.utc).isoformat()


def load(path, default=None):
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else default


def inside(root, value):
    root = Path(root).resolve()
    result = (root / value).resolve()
    if result == root or root not in result.parents:
        raise StoreError("outside_project", "Path is outside project", path=str(value))
    return result


@contextmanager
def locked(root):
    base = Path(root) / STORE
    base.mkdir(parents=True, exist_ok=True)
    with (base / ".lock").open("a+b") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield base


def parse_svg(svg):
    if re.search(r"<!DOCTYPE|<!ENTITY", svg, re.I):
        raise StoreError("unsafe_svg", "SVG declarations are not supported")
    try:
        tree = ET.fromstring(svg)
    except ET.ParseError as error:
        raise StoreError("invalid_svg", str(error)) from error
    if tree.tag.split("}")[-1] != "svg":
        raise StoreError("invalid_svg", "Expected SVG root")
    seen = set()
    for element in tree.iter():
        tag = element.tag.split("}")[-1]
        if tag in ("script", "foreignObject"):
            raise StoreError("unsafe_svg", "Executable SVG elements are not supported")
        if any(key.lower().startswith("on") for key in element.attrib):
            raise StoreError("unsafe_svg", "SVG event handlers are not supported")
        for attribute, value in element.attrib.items():
            if attribute.split("}")[-1] == "href" and tag != "image" and not value.startswith("#"):
                raise StoreError("unsafe_svg", "Non-image SVG references must target local element IDs")
        styles = [element.get("style", "")]
        if tag == "style":
            styles.append(element.text or "")
        for style in styles:
            if re.search(r"@import|expression\s*\(", style, re.I):
                raise StoreError("unsafe_svg", "External or executable CSS is not supported")
            for resource in re.findall(r"url\(\s*[\"']?([^)\"']+)", style, re.I):
                if not resource.strip().startswith("#"):
                    raise StoreError("unsafe_svg", "CSS resources must target local SVG element IDs")
        identity = element.get(ID_ATTR) or element.get("id") or ("wb_" + uuid.uuid4().hex)
        if identity in seen:
            raise StoreError("duplicate_element", "Duplicate stable element identity", element_id=identity)
        seen.add(identity)
        element.set(ID_ATTR, identity)
    return tree


def xml(tree):
    return ET.tostring(tree, encoding="unicode")


def elements(tree):
    return {node.get(ID_ATTR): node for node in tree.iter()}


def freeze_assets(root, tree, source_dir, destination, visiting=None):
    """Pin image byte dependencies into destination/assets/ and rewrite hrefs."""
    assets = []
    visiting = set() if visiting is None else visiting
    for node in tree.iter():
        if node.tag.split("}")[-1] != "image":
            continue
        attribute = "href" if "href" in node.attrib else XLINK
        href = node.get(attribute, "")
        if not href or href.startswith(("http:", "https:", "javascript:", "file:", "#")):
            raise StoreError("invalid_asset", "Images must use project-local files or data URIs")
        if href.startswith("data:"):
            assets.append({"element_id": node.get(ID_ATTR), "sha256": digest(href.encode("utf-8")), "embedded": True})
            continue
        original = inside(root, str((Path(source_dir) / href).resolve()))
        if not original.is_file():
            raise StoreError("missing_asset", "Image file not found", path=str(original))
        data = original.read_bytes()
        source_hash = digest(data)
        suffix = original.suffix.lower()
        if suffix not in ALLOWED_IMAGE_EXTENSIONS:
            raise StoreError("invalid_asset", "Unsupported image extension", path=str(original))
        dependencies = []
        if suffix == ".svg":
            if original in visiting:
                raise StoreError("cyclic_asset", "SVG image dependency cycle", path=str(original))
            nested = parse_svg(data.decode("utf-8"))
            dependencies = freeze_assets(root, nested, original.parent, destination, visiting | {original})
            for child in nested.iter():
                for nested_attribute in ("href", XLINK):
                    ref = child.get(nested_attribute, "")
                    if child.tag.split("}")[-1] == "image" and ref.startswith("assets/"):
                        child.set(nested_attribute, ref[len("assets/"):])
            data = xml(nested).encode("utf-8")
        fingerprint = digest(data)
        relative = "assets/" + fingerprint + suffix
        target = destination / relative
        if not target.exists():
            atomic(target, data)
        node.set(attribute, relative)
        assets.append(
            {
                "element_id": node.get(ID_ATTR),
                "path": relative,
                "sha256": fingerprint,
                "source_path": str(original),
                "source_sha256": source_hash,
                "dependencies": dependencies,
            }
        )
    return assets


def revision_dir(root, revision):
    if not KEY.fullmatch(str(revision)):
        raise StoreError("invalid_revision", "Invalid revision identity")
    return Path(root) / STORE / "revisions" / revision


def revision_record(root, revision):
    directory = revision_dir(root, revision)
    record = load(directory / "revision.json")
    if not record or digest((directory / "page.svg").read_bytes()) != record["svg_sha256"]:
        raise StoreError("damaged_revision", "Revision SVG is missing or changed", revision=revision)

    def check_assets(items):
        for asset in items:
            if not asset.get("embedded") and digest((directory / asset["path"]).read_bytes()) != asset["sha256"]:
                raise StoreError("damaged_revision", "Revision asset is missing or changed", revision=revision)
            check_assets(asset.get("dependencies", []))

    check_assets(record["assets"])
    return record


def create_revision(
    root,
    key,
    svg,
    source_dir,
    notes,
    human_text_ledger,
    human_asset_ledger,
    author,
    parent=None,
    origin=None,
):
    tree = parse_svg(svg)
    revision = "r_" + uuid.uuid4().hex
    directory = revision_dir(root, revision)
    directory.mkdir(parents=True)
    assets = freeze_assets(root, tree, source_dir, directory)
    data = xml(tree).encode("utf-8")
    atomic(directory / "page.svg", data)
    record = {
        "page_key": key,
        "revision": revision,
        "parent": parent,
        "created_at": now(),
        "author": author,
        "origin": origin,
        "notes": notes,
        "human_text_ledger": copy.deepcopy(human_text_ledger or {"edits": {}, "deleted": {}}),
        "human_asset_ledger": copy.deepcopy(human_asset_ledger or {}),
        "svg_sha256": digest(data),
        "assets": assets,
    }
    atomic(directory / "revision.json", encoded(record))
    return record


def view_bytes(root, revision):
    directory = revision_dir(root, revision)
    tree = ET.fromstring((directory / "page.svg").read_text(encoding="utf-8"))
    view_dir = Path(root) / VIEW
    for node in tree.iter():
        for attribute in ("href", XLINK):
            href = node.get(attribute, "")
            if node.tag.split("}")[-1] == "image" and href and not href.startswith("data:"):
                node.set(attribute, os.path.relpath(directory / href, view_dir))
    return xml(tree).encode("utf-8")


def _sync_manifest_pages(root, head):
    """Synchronize _internal/manifest.json page list with head['order'] when present."""
    manifest_path = Path(root) / MANIFEST_REL
    if not manifest_path.is_file():
        return
    manifest = load(manifest_path, {}) or {}
    desired_pages = list(head["order"])
    if manifest.get("pages") == desired_pages:
        return
    manifest["pages"] = desired_pages
    atomic(manifest_path, encoded(manifest))


def _sync_project_metadata(root, head):
    """Keep page_content.json, manifest.json, and deleted page artifacts aligned with head."""
    head.pop("collection_managed", None)
    update_content_collection(root, head)
    _sync_manifest_pages(root, head)
    for key in head.get("deleted_pages", {}):
        for directory, suffix in ((VIEW, ".svg"), (PNG, ".png")):
            path = Path(root) / directory / (key + suffix)
            if path.is_file():
                path.unlink()


def _sync_working_views(root, head, force_keys=()):
    """Synchronize working slides/<page_key>.svg without clobbering uncommitted model edits."""
    force_set = set(force_keys or ())
    for key in head["order"]:
        page_meta = head["pages"].get(key, {})
        revision = page_meta.get("revision")
        if not revision:
            continue
        revision_record(root, revision)
        path = Path(root) / VIEW / (key + ".svg")
        expected = view_bytes(root, revision)
        prev_hash = page_meta.get("previous_view_sha256")
        if not path.exists():
            atomic(path, expected)
            page_meta["previous_view_sha256"] = digest(expected)
        elif key in force_set or (prev_hash and digest(path.read_bytes()) == prev_hash):
            if path.read_bytes() != expected:
                atomic(path, expected)
            page_meta["previous_view_sha256"] = digest(expected)


def _refresh_head_copy_confirmed(head):
    order = head.get("order") or []
    pages = head.get("pages") or {}
    head["copy_confirmed"] = bool(order) and all(
        bool(((pages.get(k) or {}).get("input") or {}).get("copy_confirmed"))
        for k in order
    )
    return head["copy_confirmed"]


def initialize(root):
    base = Path(root) / STORE
    head_path = base / "head.json"
    head = load(head_path)
    if head:
        return head
    content = load(Path(root) / CONTENT_REL, {})
    manifest = load(Path(root) / MANIFEST_REL, {})
    pages = content.get("pages", [])
    head = {
        "version": "planners-board/1",
        "order": [],
        "pages": {},
        "tasks": {},
        "operations": {},
        "canvas": manifest.get("canvas") or project_frame(root).as_dict(),
        "upstream": copy.deepcopy(manifest.get("upstream") or {}),
        "input_kind": manifest.get("input_kind", "standalone"),
        "created_at": now(),
    }
    for page in pages:
        key = page.get("page_key", "")
        if not KEY.fullmatch(key) or key in head["pages"]:
            raise StoreError("invalid_page", "Each page needs a unique stable page_key")
        head["order"].append(key)
        source = Path(root) / VIEW / (key + ".svg")
        head["pages"][key] = {
            "revision": None,
            "title": page.get("title", key),
            "input": page,
            "baseline_copy": {
                "title": str(page.get("title") or ""),
                "content": str(page.get("content") or ""),
            },
            "baseline_notes": str(page.get("notes") or ""),
            "baseline_assets": list(page.get("source_assets") or []),
        }
        if source.is_file():
            record = create_revision(
                root,
                key,
                source.read_text(encoding="utf-8"),
                source.parent,
                page.get("notes", ""),
                {"edits": {}, "deleted": {}},
                {},
                "import",
                origin=str(source),
            )
            head["pages"][key]["revision"] = record["revision"]
            head["pages"][key]["baseline_revision"] = record["revision"]
            expected = view_bytes(root, record["revision"])
            atomic(source, expected)
            head["pages"][key]["previous_view_sha256"] = digest(expected)
    _refresh_head_copy_confirmed(head)
    atomic(head_path, encoded(head))
    return head


def ensure(root):
    root = Path(root).resolve()
    with locked(root):
        return copy.deepcopy(initialize(root))


def state(root):
    return commit(root, {"op": "state"})


def _require_project_root(root):
    resolved = Path(root).expanduser().resolve()
    if not ((resolved / STORE / "head.json").is_file() or (resolved / MANIFEST_REL).is_file()):
        raise StoreError("missing_project", f"Not an initialized planners-board project: {resolved}")
    return resolved


def read_wait_snapshot(root, *, enrich_human_changes=False):
    """Return lightweight store wakeup state (zero XML/asset hashing unless enrich_human_changes=True)."""
    root = _require_project_root(root)
    head = ensure(root) if not (root / STORE / "head.json").is_file() else (load(root / STORE / "head.json", {}) or {})
    tasks = (
        _projected_tasks(root, head, pending_only=False)
        if enrich_human_changes
        else copy.deepcopy(head.get("tasks") or {})
    )
    pages_summary = {
        k: {"revision": (v or {}).get("revision")}
        for k, v in (head.get("pages") or {}).items()
        if isinstance(v, dict)
    }
    return {
        "tasks": tasks,
        "pages": pages_summary,
        "latest_export_request": copy.deepcopy(head.get("latest_export_request")),
        "theme_visual_audit": copy.deepcopy(head.get("theme_visual_audit") or {"pending": False}),
    }


def enrich_wait_task(root, head, task):
    """Lazily compute net human_changes for a single task at wakeup time."""
    return _enrich_task_human_changes(root, head, task)


def page_value(root, head, key):
    if key not in head["pages"]:
        raise StoreError("unknown_page", "Unknown page", page_key=key)
    revision = head["pages"][key]["revision"]
    layout_id = head["pages"][key].get("layout_id", "")
    if not revision:
        return {
            "page_key": key,
            "revision": None,
            "svg": "",
            "layout_id": layout_id,
            "notes": head["pages"][key]["input"].get("notes", ""),
            "human_text_ledger": {"edits": {}, "deleted": {}},
            "human_asset_ledger": {},
        }
    record = revision_record(root, revision)
    return {
        **record,
        "svg": (revision_dir(root, revision) / "page.svg").read_text(encoding="utf-8"),
        "layout_id": layout_id,
        "svg_path": str(revision_dir(root, revision) / "page.svg"),
    }


def get_page(root, key):
    root = Path(root).resolve()
    with locked(root):
        return page_value(root, initialize(root), key)


def _dirty_working_pages(root, head):
    dirty = []
    for key in head.get("order", []):
        meta = head["pages"].get(key, {})
        path = Path(root) / VIEW / (key + ".svg")
        if not path.is_file():
            continue
        prev = meta.get("previous_view_sha256")
        if prev is None or digest(path.read_bytes()) != prev:
            dirty.append(key)
    return dirty


STYLE_DIFF_ATTRS = ("font-size", "font-weight", "fill")
IMAGE_GEOMETRY_DIFF_ATTRS = ("x", "y", "width", "height", "preserveAspectRatio")
_INLINE_STYLE_STRIPPABLE_ATTRS = frozenset({"fill", "font-size", "font-weight", "font-family", "opacity"})


def _parse_float_prefix(raw):
    if raw is None:
        return None
    match = re.match(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))", str(raw))
    if not match:
        return None
    try:
        val = float(match.group(1))
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def _parse_font_size(node, tspans, custom_props=None):
    props = custom_props or {}
    for target in (node, *tspans):
        style_decls = css_declarations(target.get("style"))
        raw_style = style_decls.get("font-size")
        if raw_style and props and "var(" in raw_style:
            raw_style = resolve_var_string(raw_style, props)
        val = _parse_float_prefix(raw_style)
        if val is not None and val > 0:
            return val
        raw_attr = target.get("font-size")
        if raw_attr and props and "var(" in raw_attr:
            raw_attr = resolve_var_string(raw_attr, props)
        val = _parse_float_prefix(raw_attr)
        if val is not None and val > 0:
            return val
    return 18.0


def _resolve_dy_step(node, tspans, custom_props=None):
    for span in reversed(tspans):
        raw = (span.get("dy") or "").strip()
        val = _parse_float_prefix(raw)
        if raw and val is not None and val > 0:
            return raw
    if len(tspans) >= 2:
        y1 = _parse_float_prefix(tspans[-2].get("y"))
        y2 = _parse_float_prefix(tspans[-1].get("y"))
        if y1 is not None and y2 is not None and y2 > y1:
            return f"{round(y2 - y1, 2):g}"
    return f"{round(_parse_font_size(node, tspans, custom_props=custom_props) * 1.35, 2):g}"


def _strip_conflicting_inline_style(node, patched_attrs):
    """Strip inline style='' properties overridden by patched presentation attributes."""
    raw_style = node.get("style")
    if not raw_style:
        return
    strip_keys = {k.lower() for k in patched_attrs if k.lower() in _INLINE_STYLE_STRIPPABLE_ATTRS}
    if not strip_keys:
        return
    kept = []
    for piece in str(raw_style).split(";"):
        part = piece.strip()
        if not part:
            continue
        if ":" in part:
            prop = part.split(":", 1)[0].strip()
            key = prop if prop.startswith("--") else prop.lower()
            if key in strip_keys:
                continue
        kept.append(part)
    if kept:
        node.set("style", "; ".join(kept))
    else:
        node.attrib.pop("style", None)


def _apply_text_lines(node, lines, text_edits_ledger, custom_props=None):
    if (
        node.tag.split("}")[-1] != "text"
        or not isinstance(lines, list)
        or not lines
        or any(not isinstance(item, str) for item in lines)
    ):
        raise StoreError("invalid_edit", "Multi-line text edits require a text element and non-empty string lines")
    tspans = [child for child in list(node) if child.tag.split("}")[-1] == "tspan"]
    if not tspans and len(lines) == 1:
        for descendant in list(node.iter())[1:]:
            text_edits_ledger.pop(descendant.get(ID_ATTR), None)
        for child in list(node):
            node.remove(child)
        node.text = lines[0]
        return []
    step_dy = _resolve_dy_step(node, tspans, custom_props=custom_props)
    node.text = None
    if not tspans:
        tspan_tag = "{http://www.w3.org/2000/svg}tspan" if "}" in node.tag else "tspan"
        updated = []
        for idx, line_text in enumerate(lines):
            span = ET.SubElement(node, tspan_tag)
            span.set(ID_ATTR, "wb_" + uuid.uuid4().hex)
            if node.get("x") is not None:
                span.set("x", node.get("x"))
            span.set("dy", "0" if idx == 0 else step_dy)
            span.text = line_text
            updated.append(span)
        return updated
    updated = []
    for idx in range(min(len(lines), len(tspans))):
        span = tspans[idx]
        for descendant in list(span.iter())[1:]:
            text_edits_ledger.pop(descendant.get(ID_ATTR), None)
        for child in list(span):
            span.remove(child)
        span.text = lines[idx]
        span.tail = None
        updated.append(span)
    if len(lines) < len(tspans):
        for extra in tspans[len(lines):]:
            for descendant in extra.iter():
                text_edits_ledger.pop(descendant.get(ID_ATTR), None)
            node.remove(extra)
    else:
        template = tspans[-1]
        for line_text in lines[len(tspans):]:
            cloned = ET.Element(template.tag, dict(template.attrib))
            cloned.attrib.pop("id", None)
            cloned.attrib.pop("y", None)
            cloned.set(ID_ATTR, "wb_" + uuid.uuid4().hex)
            if "x" not in cloned.attrib and node.get("x") is not None:
                cloned.set("x", node.get("x"))
            cloned.set("dy", step_dy)
            cloned.text = line_text
            cloned.tail = None
            node.append(cloned)
            updated.append(cloned)
    return updated


def _apply_image_edit(node, edit, asset_ledger, root, source_dir):
    if node.tag.split("}")[-1] != "image":
        raise StoreError("invalid_edit", "Image edits require an image element")
    identity = node.get(ID_ATTR)
    asset_rel = edit.get("asset_rel")
    preserve = edit.get("preserve_aspect_ratio")
    if asset_rel is None and preserve is None:
        raise StoreError("invalid_edit", "Image edits require asset_rel or preserve_aspect_ratio")
    entry = asset_ledger.setdefault(identity, {})
    if preserve is not None:
        if preserve not in ALLOWED_PRESERVE_ASPECT_RATIOS:
            raise StoreError("invalid_edit", "preserve_aspect_ratio must be xMidYMid slice or xMidYMid meet")
        node.set("preserveAspectRatio", preserve)
        entry["preserve_aspect_ratio"] = preserve
    if asset_rel is not None:
        if not isinstance(asset_rel, str) or not asset_rel.strip() or root is None:
            raise StoreError("invalid_edit", "Image edits require a valid project-relative asset_rel")
        if Path(asset_rel).is_absolute():
            raise StoreError("outside_project", "Image asset_rel must be relative to project root", path=str(asset_rel))
        resolved = inside(root, asset_rel)
        allowed = False
        for rel_dir in IMAGE_ASSET_DIRS:
            base_dir = Path(root).resolve() / rel_dir
            try:
                inside(base_dir, resolved)
                allowed = True
                break
            except StoreError:
                continue
        if not allowed:
            raise StoreError(
                "outside_project",
                "Image asset_rel must be inside uploads or source directory",
                path=str(asset_rel),
            )
        if resolved.suffix.lower() not in ALLOWED_IMAGE_EXTENSIONS:
            raise StoreError("invalid_asset", "Unsupported image extension", path=str(asset_rel))
        if not resolved.is_file():
            raise StoreError("missing_asset", "Image file not found", path=str(asset_rel))
        base_source = Path(source_dir).resolve() if source_dir is not None else Path(root).resolve() / VIEW
        node.set("href", os.path.relpath(resolved, base_source))
        node.attrib.pop(XLINK, None)
        src_hash = digest(resolved.read_bytes())
        entry["sha256"] = src_hash
        entry["source_sha256"] = src_hash
        entry["updated_at"] = now()


def _ancestor_text_node(tree, target):
    parents = {child: parent for parent in tree.iter() for child in parent}
    cur = target
    while cur is not None:
        if cur.tag.split("}")[-1] == "text":
            return cur
        cur = parents.get(cur)
    return None


def _record_human_text_edit(owner, owner_id, text_edits, authorized_rewrites, before_text, orig_existed_elsewhere):
    """Record a browser text edit while preserving the earliest replaced original text."""
    existing = text_edits.get(owner_id)
    prev_rw = authorized_rewrites.pop(owner_id, None) if isinstance(authorized_rewrites, dict) else None
    entry = {
        "text": join_text_element(owner),
        "updated_at": now(),
    }
    if isinstance(existing, dict) and "original_text" in existing:
        entry["original_text"] = existing["original_text"]
        entry["original_existed_elsewhere"] = bool(existing.get("original_existed_elsewhere"))
        if existing.get("original_texts"):
            entry["original_texts"] = list(existing["original_texts"])
    else:
        entry["original_text"] = before_text
        entry["original_existed_elsewhere"] = bool(orig_existed_elsewhere)
    if isinstance(prev_rw, dict) and prev_rw.get("original_texts"):
        merged = list(entry.get("original_texts") or [])
        for raw in prev_rw["original_texts"]:
            if raw and raw not in merged:
                merged.append(raw)
        if merged:
            entry["original_texts"] = merged
    text_edits[owner_id] = entry


def _other_svg_text_compact(tree, exclude_node):
    return norm_compact(
        "".join(
            join_text_element(n)
            for n in tree.iter()
            if n.tag.split("}")[-1] == "text" and n is not exclude_node
        )
    )


def apply_edits(tree, edits, human_text_ledger, human_asset_ledger, root=None, source_dir=None):
    """Apply browser patches. Text & image swaps update ledgers; geometry never locks."""
    text_edits = human_text_ledger.setdefault("edits", {})
    text_deleted = human_text_ledger.setdefault("deleted", {})
    authorized_rewrites = human_text_ledger.get("authorized_rewrites")

    for edit in edits:
        identity = edit.get("element_id")
        node = elements(tree).get(identity)
        if node is None:
            raise StoreError("missing_element", "Edited element no longer exists", element_id=identity)
        kind = edit.get("kind")

        if kind == "text_lines" or (kind == "text" and edit.get("lines") is not None):
            before_text = join_text_element(node) if node.tag.split("}")[-1] == "text" else ""
            before_compact = norm_compact(before_text)
            orig_elsewhere = bool(before_compact and before_compact in _other_svg_text_compact(tree, node))
            _apply_text_lines(node, edit.get("lines"), text_edits, custom_props=extract_custom_props(tree))
            _record_human_text_edit(node, identity, text_edits, authorized_rewrites, before_text, orig_elsewhere)
        elif kind == "text":
            value = edit.get("value")
            tag = node.tag.split("}")[-1]
            if not isinstance(value, str) or tag not in ("text", "tspan"):
                raise StoreError("invalid_edit", "Text edits require a text element and string")
            owner = _ancestor_text_node(tree, node) or node
            owner_id = owner.get(ID_ATTR)
            before_text = join_text_element(owner)
            before_compact = norm_compact(before_text)
            orig_elsewhere = bool(before_compact and before_compact in _other_svg_text_compact(tree, owner))
            for descendant in list(node.iter())[1:]:
                text_edits.pop(descendant.get(ID_ATTR), None)
            for child in list(node):
                node.remove(child)
            node.text = value
            _record_human_text_edit(owner, owner_id, text_edits, authorized_rewrites, before_text, orig_elsewhere)
        elif kind == "text_nodes":
            node_edits = edit.get("nodes")
            if node.tag.split("}")[-1] != "text" or not isinstance(node_edits, list) or not node_edits:
                raise StoreError("invalid_edit", "Text-node edits require a text element and nodes")
            before_text = join_text_element(node)
            before_compact = norm_compact(before_text)
            orig_elsewhere = bool(before_compact and before_compact in _other_svg_text_compact(tree, node))
            descendants = {
                child.get(ID_ATTR): child
                for child in node.iter()
                if child.tag.split("}")[-1] in ("text", "tspan")
            }
            for item in node_edits:
                if not isinstance(item, dict):
                    raise StoreError("invalid_edit", "Text-node edits must be objects")
                target = descendants.get(item.get("element_id"))
                slot, value = item.get("slot"), item.get("value")
                if (
                    target is None
                    or slot not in ("text", "tail")
                    or not isinstance(value, str)
                    or (target is node and slot == "tail")
                ):
                    raise StoreError("invalid_edit", "Text-node edits must stay inside the target text")
                setattr(target, slot, value)
            _record_human_text_edit(node, identity, text_edits, authorized_rewrites, before_text, orig_elsewhere)
        elif kind == "attributes":
            attributes = edit.get("attributes", {})
            allowed = {
                "x", "y", "dx", "dy", "transform", "font-size", "font-weight",
                "font-family", "fill", "opacity", "width", "height", "preserveAspectRatio",
            }
            if not isinstance(attributes, dict) or not set(attributes).issubset(allowed):
                raise StoreError("invalid_edit", "Unsupported edit attributes")
            for attribute, value in attributes.items():
                if value is None:
                    node.attrib.pop(attribute, None)
                else:
                    node.set(attribute, str(value))
            _strip_conflicting_inline_style(node, attributes)
            # Geometry & style attributes are intentionally NOT written to any coordinate lock.
        elif kind == "image":
            _apply_image_edit(node, edit, human_asset_ledger, root, source_dir)
        elif kind == "delete":
            parent = next((p for p in tree.iter() if node in list(p)), None)
            if parent is None:
                raise StoreError("invalid_edit", "Cannot delete SVG root")
            deleted_ids = [desc.get(ID_ATTR) for desc in node.iter()]
            deleted_texts = {
                desc.get(ID_ATTR): join_text_element(desc)
                for desc in node.iter()
                if desc.tag.split("}")[-1] == "text"
            }
            parent.remove(node)
            remaining_text = norm_compact("".join(
                join_text_element(n)
                for n in tree.iter()
                if n.tag.split("}")[-1] == "text"
            ))
            for did in deleted_ids:
                prev_edit = text_edits.pop(did, None)
                prev_rw = authorized_rewrites.pop(did, None) if isinstance(authorized_rewrites, dict) else None
                human_asset_ledger.pop(did, None)
                dtext = deleted_texts.get(did, "")
                dcompact = norm_compact(dtext)
                prev_orig = []
                if isinstance(prev_edit, dict):
                    if prev_edit.get("original_text") and not prev_edit.get("original_existed_elsewhere"):
                        prev_orig.append(prev_edit["original_text"])
                    for raw in prev_edit.get("original_texts") or ():
                        if raw and raw not in prev_orig:
                            prev_orig.append(raw)
                if isinstance(prev_rw, dict):
                    for raw in prev_rw.get("original_texts") or ():
                        if raw and raw not in prev_orig:
                            prev_orig.append(raw)
                del_entry = {
                    "deleted": True,
                    "text": dtext,
                    "existed_elsewhere": bool(dcompact and dcompact in remaining_text),
                    "deleted_at": now(),
                }
                if prev_orig:
                    del_entry["original_texts"] = prev_orig
                text_deleted[did] = del_entry
        else:
            raise StoreError("invalid_edit", "Unknown edit kind")

    lookup = elements(tree)
    for eid, entry in list(text_edits.items()):
        node = lookup.get(eid)
        if node is not None and node.tag.split("}")[-1] == "text":
            entry["text"] = join_text_element(node)
    return tree


def _replace_line_first(text, old, new):
    """Replace exact full lines before falling back to substring replacement."""
    source = str(text or "")
    lines = source.splitlines()

    old_norm = " ".join(str(old or "").split())
    if old_norm:
        for idx, line in enumerate(lines):
            if " ".join(line.split()) == old_norm:
                updated = lines[:idx] + str(new).splitlines() + lines[idx + 1 :]
                return "\n".join(updated), True

    if old and old in source:
        return source.replace(old, new, 1), True
    return source, False


def _read_page_baseline_text(root, head, key):
    content_path = Path(root) / CONTENT_REL
    content_doc = load(content_path, {}) if content_path.is_file() else {}
    entry = next((p for p in content_doc.get("pages", []) if isinstance(p, dict) and p.get("page_key") == key), None)
    page = head["pages"][key]
    title_src = entry["title"] if (entry is not None and "title" in entry) else (page["title"] if "title" in page else key)
    content_src = (
        entry["content"]
        if (entry is not None and "content" in entry)
        else (page.get("input", {}).get("content") or "")
    )
    return str(title_src or ""), str(content_src or "")


def _sync_page_content_ledger(root, head, keys, *, sync_copy=False, sync_assets=False):
    """Persist head metadata updates back to page_content.json when that ledger exists."""
    content_path = Path(root) / CONTENT_REL
    if not content_path.is_file():
        return
    content_doc = load(content_path, {})
    by_key = {
        p.get("page_key"): p
        for p in content_doc.get("pages", [])
        if isinstance(p, dict) and p.get("page_key")
    }
    touched = False
    for key in keys:
        entry = by_key.get(key)
        page = head["pages"].get(key)
        if entry is None or page is None:
            continue
        if sync_copy:
            entry["title"] = page.get("title", "")
            entry["content"] = (page.get("input") or {}).get("content", "")
            entry["copy_confirmed"] = bool((page.get("input") or {}).get("copy_confirmed"))
            touched = True
        if sync_assets:
            entry["source_assets"] = list((page.get("input") or {}).get("source_assets") or [])
            touched = True
    if touched:
        atomic(content_path, encoded(content_doc))


def revision_changes(before, after, after_svg):
    def values(svg, assets):
        if not svg:
            return {}, {}
        tree = ET.fromstring(svg)
        images = {a["element_id"]: a.get("sha256") for a in assets}
        nodes = {}
        texts = {}
        text_nodes = {n for text in tree.iter() if text.tag.split("}")[-1] == "text" for n in text.iter()}
        parents = {child: parent for parent in tree.iter() for child in parent}
        for node in tree.iter():
            identity = node.get(ID_ATTR)
            attrs = dict(node.attrib)
            if node.tag.split("}")[-1] == "image":
                attrs.pop("href", None)
                attrs.pop(XLINK, None)
                attrs["image_content_sha256"] = images.get(identity)
            text = node.text if node in text_nodes or (node.text and node.text.strip()) else None
            tail = node.tail if parents.get(node) in text_nodes or (node.tail and node.tail.strip()) else None
            nodes[identity] = (node.tag, attrs, text, tail, [child.get(ID_ATTR) for child in node])
            if node.tag.split("}")[-1] == "text":
                texts[identity] = join_text_element(node)
        return nodes, texts

    old, old_text = values(before.get("svg", ""), before.get("assets", []))
    new, new_text = values(after_svg, after.get("assets", []))
    added, removed = sorted(new.keys() - old.keys()), sorted(old.keys() - new.keys())
    modified = sorted(k for k in old.keys() & new.keys() if old[k] != new[k])
    old_images = {a["element_id"]: a.get("sha256") for a in before.get("assets", [])}
    new_images = {a["element_id"]: a.get("sha256") for a in after.get("assets", [])}
    image_ids = sorted(k for k in old_images.keys() | new_images.keys() if old_images.get(k) != new_images.get(k))
    text_ids = sorted(k for k in old_text.keys() | new_text.keys() if old_text.get(k) != new_text.get(k))
    notes_changed = before.get("notes", "") != after["notes"]
    return {
        "elements": {
            "added": added,
            "removed": removed,
            "modified": modified,
            "counts": {"added": len(added), "removed": len(removed), "modified": len(modified)},
        },
        "image_elements": image_ids,
        "text_elements": text_ids,
        "svg_changed": bool(added or removed or modified),
        "notes_changed": notes_changed,
        "byte_delta": len(after_svg.encode("utf-8")) - len(before.get("svg", "").encode("utf-8")),
        "no_change": not (added or removed or modified or notes_changed),
    }


def _find_model_anchor_revision(root, target_revision):
    """Walk parent links back from target_revision to the latest non-human ('model') revision."""
    if not target_revision:
        return None
    cursor = target_revision
    oldest = target_revision
    seen = set()
    while cursor and cursor not in seen:
        seen.add(cursor)
        oldest = cursor
        record = revision_record(root, cursor)
        if record.get("author") != "human":
            return cursor
        cursor = record.get("parent")
    return oldest


def _snapshot_elements_for_diff(root, revision):
    record = revision_record(root, revision)
    svg_path = revision_dir(root, revision) / "page.svg"
    svg_text = svg_path.read_text(encoding="utf-8") if svg_path.is_file() else ""
    texts = {}
    transforms = {}
    styles = {}
    image_geometries = {}
    if svg_text:
        tree = ET.fromstring(svg_text)
        for node in tree.iter():
            tag = node.tag.split("}")[-1]
            eid = node.get(ID_ATTR) or node.get("id")
            if not eid:
                continue
            transforms[eid] = (tag, node.get("transform") or "")
            inline_decls = css_declarations(node.get("style"))
            styles[eid] = (
                tag,
                {
                    prop: (inline_decls[prop] if prop in inline_decls else (node.get(prop) or "").strip())
                    for prop in STYLE_DIFF_ATTRS
                },
            )
            if tag == "text":
                texts[eid] = join_text_element(node)
            elif tag == "image":
                image_geometries[eid] = {
                    attr: (node.get(attr) or "").strip()
                    for attr in IMAGE_GEOMETRY_DIFF_ATTRS
                }
    images = {}
    for eid, entry in (record.get("human_asset_ledger") or {}).items():
        if isinstance(entry, dict) and entry.get("sha256"):
            images[eid] = entry["sha256"]
    for asset in record.get("assets") or []:
        if isinstance(asset, dict) and asset.get("element_id") and asset.get("sha256"):
            images[asset["element_id"]] = asset["sha256"]
    return {
        "texts": texts,
        "transforms": transforms,
        "images": images,
        "styles": styles,
        "image_geometries": image_geometries,
    }


def _diff_attr_dict(before_attrs, after_attrs, keys):
    before_diff = {}
    after_diff = {}
    for attr in keys:
        before_val = before_attrs.get(attr, "")
        after_val = after_attrs.get(attr, "")
        if before_val != after_val:
            before_diff[attr] = before_val
            after_diff[attr] = after_val
    return before_diff, after_diff


def _empty_human_changes(base_revision=None, target_revision=None):
    return {
        "base_revision": base_revision,
        "target_revision": target_revision,
        "has_changes": False,
        "text_edits": [],
        "deleted_text": [],
        "transform_changes": [],
        "asset_swaps": [],
        "style_changes": [],
        "image_geometry_changes": [],
    }


def summarize_human_changes(root, target_revision):
    """Compute net text, transform, asset, style, and image-geometry changes since latest model revision."""
    base_revision = _find_model_anchor_revision(root, target_revision)
    if not target_revision or not base_revision or base_revision == target_revision:
        return _empty_human_changes(base_revision, target_revision)

    before = _snapshot_elements_for_diff(root, base_revision)
    after = _snapshot_elements_for_diff(root, target_revision)

    text_edits = []
    for eid, after_txt in after["texts"].items():
        if eid in before["texts"]:
            before_txt = before["texts"][eid]
            if before_txt != after_txt:
                text_edits.append({"element_id": eid, "before": before_txt, "after": after_txt})
        elif after_txt.strip():
            text_edits.append({"element_id": eid, "before": "", "after": after_txt})

    deleted_text = [
        {"element_id": eid, "before": before_txt}
        for eid, before_txt in before["texts"].items()
        if eid not in after["texts"] and before_txt.strip()
    ]

    transform_changes = []
    for eid, (tag, after_tr) in after["transforms"].items():
        before_tr = before["transforms"][eid][1] if eid in before["transforms"] else ""
        if before_tr != after_tr:
            transform_changes.append(
                {
                    "element_id": eid,
                    "tag": tag,
                    "before_transform": before_tr,
                    "after_transform": after_tr,
                }
            )

    asset_swaps = []
    for eid, after_sha in after["images"].items():
        before_sha = before["images"].get(eid)
        if before_sha is not None and before_sha != after_sha:
            asset_swaps.append(
                {
                    "element_id": eid,
                    "before_sha256": before_sha,
                    "after_sha256": after_sha,
                }
            )

    style_changes = []
    for eid, (tag, after_style) in after["styles"].items():
        if eid not in before["styles"]:
            continue
        before_diff, after_diff = _diff_attr_dict(before["styles"][eid][1], after_style, STYLE_DIFF_ATTRS)
        if before_diff:
            style_changes.append(
                {
                    "element_id": eid,
                    "tag": tag,
                    "before": before_diff,
                    "after": after_diff,
                }
            )

    image_geometry_changes = []
    for eid, after_geom in after["image_geometries"].items():
        if eid not in before["image_geometries"]:
            continue
        before_diff, after_diff = _diff_attr_dict(before["image_geometries"][eid], after_geom, IMAGE_GEOMETRY_DIFF_ATTRS)
        if before_diff:
            image_geometry_changes.append(
                {
                    "element_id": eid,
                    "before": before_diff,
                    "after": after_diff,
                }
            )

    has_changes = bool(
        text_edits
        or deleted_text
        or transform_changes
        or asset_swaps
        or style_changes
        or image_geometry_changes
    )
    return {
        "base_revision": base_revision,
        "target_revision": target_revision,
        "has_changes": has_changes,
        "text_edits": text_edits,
        "deleted_text": deleted_text,
        "transform_changes": transform_changes,
        "asset_swaps": asset_swaps,
        "style_changes": style_changes,
        "image_geometry_changes": image_geometry_changes,
    }


def _enrich_task_human_changes(root, head, task):
    out = copy.deepcopy(task)
    pages = out.get("pages")
    if isinstance(pages, dict):
        for page_key, entry in pages.items():
            if not isinstance(entry, dict):
                continue
            target_rev = entry.get("revision") or ((head.get("pages") or {}).get(page_key) or {}).get("revision")
            try:
                entry["human_changes"] = summarize_human_changes(root, target_rev)
            except FileNotFoundError:
                entry["human_changes"] = _empty_human_changes(target_revision=target_rev)
            except StoreError as exc:
                if exc.code not in ("damaged_revision", "invalid_revision", "missing_revision"):
                    raise
                entry["human_changes"] = _empty_human_changes(target_revision=target_rev)
    return out


def _projected_tasks(root, head, *, pending_only=False):
    projected = {}
    for tid, task in (head.get("tasks") or {}).items():
        if not isinstance(task, dict):
            continue
        is_pending = task.get("status") == "pending"
        if pending_only and not is_pending:
            continue
        projected[tid] = _enrich_task_human_changes(root, head, task) if is_pending else copy.deepcopy(task)
    return projected


def _validate_layout_id(layout_id, code="invalid_layout"):
    if layout_id is not None and (not isinstance(layout_id, str) or (layout_id and not LAYOUT_KEY.fullmatch(layout_id))):
        raise StoreError(code, "layout_id must be a template layout key")


def _element_fingerprints(root, revision, target_ids):
    """Extract canonical fingerprints for specific elements in a revision for stale_task conflict checks."""
    rec = revision_record(root, revision)
    svg_text = (revision_dir(root, revision) / "page.svg").read_text(encoding="utf-8")
    tree = ET.fromstring(svg_text)
    images = {a["element_id"]: a.get("sha256") for a in (rec.get("assets") or []) if a.get("element_id")}
    targets = set(target_ids)
    fps = {}
    for node in tree.iter():
        eid = node.get(ID_ATTR) or node.get("id")
        if eid not in targets or eid in fps:
            continue
        tag = node.tag.split("}")[-1]
        attrs = dict(node.attrib)
        if tag == "image":
            attrs.pop("href", None)
            attrs.pop(XLINK, None)
            attrs["image_content_sha256"] = images.get(eid)
        text_val = join_text_element(node) if tag == "text" else (node.text or "")
        fps[eid] = (tag, tuple(sorted(attrs.items())), text_val)
    return fps


def _conflicting_rewrite_elements(root, task_rev, current_revision, rewrite_elements):
    """Return authorized rewrite_elements concurrently altered/deleted by human edits since task_rev."""
    if not task_rev or task_rev == current_revision or not rewrite_elements:
        return []
    chain = []
    cursor = current_revision
    seen = set()
    found_task_rev = False
    while cursor and cursor not in seen:
        seen.add(cursor)
        if cursor == task_rev:
            found_task_rev = True
            chain.append((cursor, None))
            break
        rec = revision_record(root, cursor)
        chain.append((cursor, rec.get("author")))
        cursor = rec.get("parent")
    if not found_task_rev:
        return list(rewrite_elements)

    chain.reverse()  # [(task_rev, None), (rev_a, author_a), ..., (current_revision, author_curr)]
    conflicting = set()
    idx = 1
    while idx < len(chain):
        if chain[idx][1] != "human":
            idx += 1
            continue
        before_rev = chain[idx - 1][0]
        end = idx
        while end + 1 < len(chain) and chain[end + 1][1] == "human":
            end += 1
        after_rev = chain[end][0]
        before_fp = _element_fingerprints(root, before_rev, rewrite_elements)
        after_fp = _element_fingerprints(root, after_rev, rewrite_elements)
        for eid in rewrite_elements:
            if before_fp.get(eid) != after_fp.get(eid):
                conflicting.add(eid)
        idx = end + 1
    return sorted(conflicting)


def _authorized_elements(root, head, key, current_revision, task_id):
    """Validate task binding and return (authorized rewrite_elements, explicit freeze_text bool)."""
    if not task_id:
        return [], False
    task = (head.get("tasks") or {}).get(task_id)
    if not isinstance(task, dict) or task.get("status") != "pending":
        raise StoreError("stale_task", "Feedback task is not pending", task_id=task_id)
    if key in (task.get("removed_pages") or {}) or key not in head.get("pages", {}):
        raise StoreError("stale_task", "Task page was deleted", task_id=task_id, page_key=key)
    page_task = (task.get("pages") or {}).get(key)
    if page_task is None:
        if task.get("scope") == "deck":
            page_task = {}
        else:
            raise StoreError("stale_task", "Feedback task does not target this page", task_id=task_id, page_key=key)

    freeze_text = (task.get("freeze_text") is True) or (page_task.get("freeze_text") is True)
    rewrite_elements = list(page_task.get("rewrite_elements") or [])
    task_rev = page_task.get("revision")
    if task_rev and task_rev != current_revision and rewrite_elements:
        conflicting = _conflicting_rewrite_elements(root, task_rev, current_revision, rewrite_elements)
        if conflicting:
            raise StoreError(
                "stale_task",
                f"Authorized rewrite elements changed concurrently: {', '.join(conflicting)}",
                task_id=task_id,
                page_key=key,
                conflicting_elements=conflicting,
            )
    return rewrite_elements, freeze_text


def _apply_task_authorizations(text_ledger, asset_ledger, authorized, *, prev_tree=None, new_tree=None, task_id=None):
    prev_lookup = elements(prev_tree) if prev_tree is not None else {}
    new_lookup = elements(new_tree) if new_tree is not None else {}
    edits_map = text_ledger.setdefault("edits", {})
    deleted_map = text_ledger.setdefault("deleted", {})
    rewrites_map = text_ledger.setdefault("authorized_rewrites", {})
    for eid in authorized:
        prev_edit = edits_map.pop(eid, None)
        prev_del = deleted_map.pop(eid, None)
        prev_rw = rewrites_map.pop(eid, None)
        asset_ledger.pop(eid, None)

        orig_texts = []
        if isinstance(prev_edit, dict):
            if prev_edit.get("original_text") and not prev_edit.get("original_existed_elsewhere"):
                orig_texts.append(prev_edit["original_text"])
            for raw in prev_edit.get("original_texts") or ():
                if raw and raw not in orig_texts:
                    orig_texts.append(raw)
        if isinstance(prev_del, dict):
            if prev_del.get("text") and not prev_del.get("existed_elsewhere"):
                if prev_del["text"] not in orig_texts:
                    orig_texts.append(prev_del["text"])
            for raw in prev_del.get("original_texts") or ():
                if raw and raw not in orig_texts:
                    orig_texts.append(raw)
        if isinstance(prev_rw, dict):
            for raw in prev_rw.get("original_texts") or ():
                if raw and raw not in orig_texts:
                    orig_texts.append(raw)

        prev_node = prev_lookup.get(eid)
        if prev_node is not None and prev_node.tag.split("}")[-1] == "text":
            prev_txt = join_text_element(prev_node)
            if prev_txt and prev_txt not in orig_texts:
                orig_texts.append(prev_txt)

        new_node = new_lookup.get(eid)
        new_txt = join_text_element(new_node) if (new_node is not None and new_node.tag.split("}")[-1] == "text") else ""
        if orig_texts or new_txt:
            rewrites_map[eid] = {
                "text": new_txt,
                "original_texts": orig_texts,
                "task_id": task_id,
                "updated_at": now(),
            }


def save_human_edits(root, head, command, browser):
    key = command.get("page_key")
    current = page_value(root, head, key)
    if command.get("base_revision") != current["revision"]:
        raise StoreError(
            "conflict",
            "Page changed since this edit started",
            page_key=key,
            current_revision=current["revision"],
            base_revision=command.get("base_revision"),
        )
    author = command.get("author", "human" if browser else "human")
    if author != "human":
        raise StoreError("invalid_author", "Browser or patch save only supports human author")
    if command.get("candidate"):
        raise StoreError("invalid_candidate", "Use commit_working for model edits on slides/<page_key>.svg")
    if not current["svg"]:
        raise StoreError("missing_svg", "Page has no SVG to patch")

    text_ledger = copy.deepcopy(current.get("human_text_ledger") or {"edits": {}, "deleted": {}})
    asset_ledger = copy.deepcopy(current.get("human_asset_ledger") or {})
    source_dir = revision_dir(root, current["revision"]) if current["revision"] else Path(root) / VIEW
    tree = parse_svg(current["svg"])
    tree = apply_edits(tree, command.get("edits", []), text_ledger, asset_ledger, root=root, source_dir=source_dir)
    notes = command.get("notes", current["notes"])
    if not isinstance(notes, str):
        raise StoreError("invalid_notes", "Speaker notes must be a string")

    record = create_revision(
        root,
        key,
        xml(tree),
        source_dir,
        notes,
        text_ledger,
        asset_ledger,
        "human",
        parent=current["revision"],
        origin=command.get("operation_id"),
    )
    frozen_by_id = {a["element_id"]: a["sha256"] for a in record["assets"] if "sha256" in a}
    updated_ledger = False
    for eid, entry in asset_ledger.items():
        if eid in frozen_by_id and entry.get("sha256") != frozen_by_id[eid]:
            entry["sha256"] = frozen_by_id[eid]
            updated_ledger = True
    if updated_ledger:
        record["human_asset_ledger"] = asset_ledger
        atomic(revision_dir(root, record["revision"]) / "revision.json", encoded(record))

    head["pages"][key]["revision"] = record["revision"]
    head["pages"][key].setdefault("baseline_revision", record["revision"])
    changes = revision_changes(current, record, (revision_dir(root, record["revision"]) / "page.svg").read_text(encoding="utf-8"))
    return {
        "ok": True,
        "page_key": key,
        "revision": record["revision"],
        "saved": True,
        "changes": changes,
        "warnings": ["no_change"] if changes["no_change"] else [],
    }


def _verify_working_svg_guards(root, head, key, current, working_path, working_bytes, task_id=None):
    """Run Text Guard and Asset Guard on working SVG bytes without mutating store state."""
    authorized, freeze_prev = _authorized_elements(root, head, key, current["revision"], task_id)
    tree = parse_svg(working_bytes.decode("utf-8"))

    with tempfile.TemporaryDirectory(prefix=".pb-freeze-") as tmp:
        frozen_assets = freeze_assets(root, copy.deepcopy(tree), working_path.parent, Path(tmp))

    text_ledger = copy.deepcopy(current.get("human_text_ledger") or {"edits": {}, "deleted": {}})
    asset_ledger = copy.deepcopy(current.get("human_asset_ledger") or {})
    page_input = (head["pages"].get(key) or {}).get("input") or {}

    prev_tree = ET.fromstring(current["svg"]) if current.get("svg") else None
    text_eval = evaluate_text_guard(
        tree,
        text_ledger,
        page_input,
        authorized=authorized,
        prev_tree=prev_tree,
        freeze_prev_text=freeze_prev,
    )
    if text_eval["violations"]:
        raise StoreError(
            "text_guard_violation",
            "Working SVG violates Text Guard (human text edits, explicit deletions, or confirmed baseline copy)",
            page_key=key,
            violations=text_eval["violations"],
            human_text_ledger=text_ledger,
        )

    asset_violations = verify_asset_guard(tree, asset_ledger, frozen_assets, authorized=authorized)
    if asset_violations:
        raise StoreError(
            "asset_guard_violation",
            "Working SVG drops or alters browser-frozen human image assets (Asset Guard)",
            page_key=key,
            violations=asset_violations,
            human_asset_ledger=asset_ledger,
        )
    return authorized, tree, prev_tree, text_ledger, asset_ledger, text_eval["added_text"]


def lint_working_guard(root, head, key, task_id=None):
    """Read-only guard check on slides/<key>.svg for check --lint-only."""
    current = page_value(root, head, key)
    working_path = Path(root) / VIEW / f"{key}.svg"
    svg_path_str = current.get("svg_path")
    target_path = working_path if working_path.is_file() else (Path(svg_path_str) if svg_path_str else working_path)
    if not target_path.is_file():
        raise StoreError("missing_working_svg", f"Working SVG not found: {working_path}", page_key=key)
    _verify_working_svg_guards(root, head, key, current, target_path, target_path.read_bytes(), task_id=task_id)
    return target_path


def _commit_single_working(root, head, key, command, operation_id):
    current = page_value(root, head, key)
    working_path = Path(root) / VIEW / f"{key}.svg"
    if not working_path.is_file():
        raise StoreError("missing_working_svg", f"Working SVG not found: {working_path}", page_key=key)

    page_meta = head["pages"][key]
    working_bytes = working_path.read_bytes()
    if (
        page_meta.get("previous_view_sha256")
        and digest(working_bytes) == page_meta["previous_view_sha256"]
        and command.get("notes") is None
        and command.get("layout_id") is None
    ):
        return {
            "ok": True,
            "page_key": key,
            "revision": current["revision"],
            "committed": False,
            "no_change": True,
        }

    layout_id = command.get("layout_id")
    if layout_id is not None:
        _validate_layout_id(layout_id, code="invalid_layout")

    authorized, tree, prev_tree, text_ledger, asset_ledger, added_text = _verify_working_svg_guards(
        root,
        head,
        key,
        current,
        working_path,
        working_bytes,
        task_id=command.get("task_id"),
    )

    _apply_task_authorizations(
        text_ledger,
        asset_ledger,
        authorized,
        prev_tree=prev_tree,
        new_tree=tree,
        task_id=command.get("task_id"),
    )
    notes = command.get("notes", current["notes"])
    if not isinstance(notes, str):
        raise StoreError("invalid_notes", "Speaker notes must be a string")

    record = create_revision(
        root,
        key,
        xml(tree),
        working_path.parent,
        notes,
        text_ledger,
        asset_ledger,
        "model",
        parent=current["revision"],
        origin=operation_id,
    )
    page_meta["revision"] = record["revision"]
    page_meta.setdefault("baseline_revision", record["revision"])
    if layout_id is not None:
        page_meta["layout_id"] = layout_id
    changes = revision_changes(current, record, (revision_dir(root, record["revision"]) / "page.svg").read_text(encoding="utf-8"))
    return {
        "ok": True,
        "page_key": key,
        "revision": record["revision"],
        "committed": True,
        "no_change": False,
        "changes": changes,
        "added_text": added_text,
    }


def commit_working(root, head, command, operation_id):
    """Commit direct working SVG changes on slides/<page_key>.svg after Text/Asset Guard checks."""
    key = command.get("page_key")
    if key:
        if key not in head["pages"]:
            raise StoreError("unknown_page", "Unknown page", page_key=key)
        res = _commit_single_working(root, head, key, command, operation_id)
        return {**res, "committed_pages": [key] if res.get("committed") else []}

    dirty = _dirty_working_pages(root, head)
    targets = dirty if dirty else list(head["order"])
    results = {}
    committed_pages = []
    for page_key in targets:
        res = _commit_single_working(root, head, page_key, command, operation_id)
        results[page_key] = res
        if res.get("committed"):
            committed_pages.append(page_key)
    return {
        "ok": True,
        "committed": bool(committed_pages),
        "committed_pages": committed_pages,
        "pages": results,
    }


def feedback(head, command):
    pages = command.get("pages", {})
    scope = command.get("scope")
    freeze_text = command.get("freeze_text", False)
    if not isinstance(freeze_text, bool):
        raise StoreError("invalid_feedback", "freeze_text must be a boolean")
    if command.get("template_id") is not None:
        raise StoreError("invalid_feedback", "Themes switch via op='apply_theme'; feedback does not accept template_id")
    if not isinstance(pages, dict) or scope not in ("page", "deck") or (scope == "page" and len(pages) != 1) or not pages:
        raise StoreError("invalid_feedback", "Feedback needs page or deck scope and targets")
    for key, item in pages.items():
        if key not in head["pages"] or item.get("revision") != head["pages"][key]["revision"]:
            raise StoreError(
                "conflict",
                "Feedback baseline changed",
                page_key=key,
                current_revision=head["pages"].get(key, {}).get("revision"),
            )
        if not isinstance(item.get("rewrite_elements", []), list):
            raise StoreError("invalid_feedback", "Rewrite scope must be an element list")
        if "freeze_text" in item and not isinstance(item.get("freeze_text"), bool):
            raise StoreError("invalid_feedback", "Page freeze_text must be a boolean")
        _validate_layout_id(item.get("layout_id"), code="invalid_feedback")
    identity = "task_" + uuid.uuid4().hex
    head["tasks"][identity] = {
        "task_id": identity,
        "scope": scope,
        "pages": copy.deepcopy(pages),
        "overall_feedback": str(command.get("overall_feedback") or ""),
        "freeze_text": freeze_text,
        "status": "pending",
        "created_at": now(),
    }
    return {"ok": True, "task_id": identity, "saved": True}


def _semantic_page_content_delta(root, head, key, page, tree):
    page_meta = head["pages"][key]
    baseline = page_meta.get("baseline_revision")
    baseline_record = revision_record(root, baseline) if baseline else page
    baseline_tree = (
        ET.fromstring((revision_dir(root, baseline) / "page.svg").read_text(encoding="utf-8"))
        if baseline
        else tree
    )

    delta = []
    baseline_copy = page_meta.get("baseline_copy")
    has_baseline_copy = isinstance(baseline_copy, dict)
    base_title = str((baseline_copy or {}).get("title") or "") if has_baseline_copy else ""
    base_content = str((baseline_copy or {}).get("content") or "") if has_baseline_copy else ""

    if has_baseline_copy and (base_title.strip() or base_content.strip()):
        analysis = analyze_baseline_copy(tree, base_title, base_content, apply_ledger=False)
        for item in analysis["missing_text"]:
            delta.append(
                {
                    "kind": "text",
                    "change": "missing",
                    "source": item["source"],
                    "before": item["text"],
                    "after": None,
                }
            )
        for item in analysis["added_text"]:
            delta.append(
                {
                    "kind": "text",
                    "change": "added",
                    "element_id": item["element_id"],
                    "before": None,
                    "after": item["text"],
                }
            )
    else:
        diff = diff_svg_text_runs(baseline_tree, tree)
        for item in diff["missing_text"]:
            delta.append(
                {
                    "kind": "text",
                    "change": "missing",
                    "element_id": item["element_id"],
                    "before": item["text"],
                    "after": None,
                }
            )
        for item in diff["added_text"]:
            delta.append(
                {
                    "kind": "text",
                    "change": "added",
                    "element_id": item["element_id"],
                    "before": None,
                    "after": item["text"],
                }
            )

    base_notes = page_meta["baseline_notes"] if "baseline_notes" in page_meta else baseline_record.get("notes", "")
    if base_notes != page["notes"]:
        delta.append({"kind": "notes", "before": base_notes, "after": page["notes"]})

    approved_shas = set()
    for asset in baseline_record.get("assets") or []:
        for k in ("sha256", "source_sha256"):
            if asset.get(k):
                approved_shas.add(asset[k])
    source_manifest = load(Path(root) / SOURCE_ASSETS_REL, {}) or {}
    if "baseline_assets" in page_meta:
        base_asset_ids = set(page_meta.get("baseline_assets") or [])
    else:
        base_asset_ids = {
            a.get("asset_id")
            for a in (source_manifest.get("assets") or [])
            if isinstance(a, dict) and a.get("source_kind") != "cli_asset_add" and a.get("asset_id")
        }
    for asset in source_manifest.get("assets") or []:
        if isinstance(asset, dict) and asset.get("asset_id") in base_asset_ids and asset.get("sha256"):
            approved_shas.add(asset["sha256"])

    for asset in page.get("assets") or []:
        sha = asset.get("sha256")
        src_sha = asset.get("source_sha256")
        if not ((sha and sha in approved_shas) or (src_sha and src_sha in approved_shas)):
            delta.append({"kind": "asset", "element_id": asset.get("element_id"), "before": None, "after": sha or src_sha})

    after_all_shas = {
        val
        for asset in (page.get("assets") or [])
        for val in (asset.get("sha256"), asset.get("source_sha256"))
        if val
    }
    for asset in baseline_record.get("assets") or []:
        b_shas = {val for val in (asset.get("sha256"), asset.get("source_sha256")) if val}
        if b_shas and not (b_shas & after_all_shas):
            delta.append({"kind": "asset", "element_id": asset.get("element_id"), "before": asset.get("sha256"), "after": None})

    return delta


def make_snapshot(root, head, purpose, operation_id=None):
    if any(not head["pages"][k]["revision"] for k in head["order"]):
        raise StoreError("missing_page", "Every snapshot page needs a saved SVG")
    identity = "snap_" + uuid.uuid4().hex
    directory = Path(root) / STORE / "snapshots" / identity
    directory.mkdir(parents=True)
    try:
        records = []
        for key in head["order"]:
            page = page_value(root, head, key)
            source = revision_dir(root, page["revision"])
            tree = parse_svg(page["svg"])
            scene_dir = directory / "scenes"
            assets = freeze_assets(root, tree, source, scene_dir)
            path = scene_dir / (key + ".svg")
            atomic(path, xml(tree).encode("utf-8"))
            delta = _semantic_page_content_delta(root, head, key, page, tree)

            def snapshot_assets(items):
                return [
                    {
                        **asset,
                        **({"path": "scenes/" + asset["path"]} if not asset.get("embedded") else {}),
                        "dependencies": snapshot_assets(asset.get("dependencies", [])),
                    }
                    for asset in items
                ]

            records.append(
                {
                    "page_key": key,
                    "revision": page["revision"],
                    "svg": "scenes/" + path.name,
                    "svg_sha256": digest(path.read_bytes()),
                    "notes": page["notes"],
                    "assets": snapshot_assets(assets),
                    "input": head["pages"][key].get("input", {}),
                    "human_text_ledger": page["human_text_ledger"],
                    "human_asset_ledger": page["human_asset_ledger"],
                    "content_delta": delta,
                    "fact_audit_coverage": "upstream_baseline_only" if delta else "upstream_binding",
                }
            )

        manifest = load(Path(root) / MANIFEST_REL, {})
        upstream = copy.deepcopy(manifest.get("upstream") or head.get("upstream") or {})
        standalone = head.get("input_kind") == "standalone"

        def _freeze_upstream_file(source_path, expected_sha):
            source = Path(source_path)
            if not source.is_file():
                raise StoreError("upstream_missing", f"Bound upstream file is missing: {source}", path=str(source))
            source_bytes = source.read_bytes()
            if expected_sha and digest(source_bytes) != expected_sha:
                raise StoreError(
                    "upstream_changed",
                    "Bound production input changed; re-run planners-fact-check and run 'board.py sync-upstream' to rebind",
                    path=str(source),
                )
            destination = directory / "upstream" / (digest(source_bytes) + "-" + source.name)
            atomic(destination, source_bytes)
            return str(destination.relative_to(directory)), digest(destination.read_bytes())

        for name, value in list(upstream.items()):
            if isinstance(value, str) and value.strip() and name.endswith(("path", "file")):
                expected = upstream.get(name[:-len("_path")] + "_sha256") if name.endswith("_path") else None
                frozen = _freeze_upstream_file(value, expected)
                if frozen:
                    upstream[name + "_snapshot"], upstream[name + "_sha256"] = frozen
            elif isinstance(value, dict) and value.get("present") and isinstance(value.get("path"), str):
                frozen = _freeze_upstream_file(value["path"], value.get("sha256"))
                if frozen:
                    value["path_snapshot"], value["path_sha256"] = frozen

        snap = {
            "version": "planners-board-snapshot/1",
            "snapshot_id": identity,
            "created_at": now(),
            "purpose": purpose,
            "order": list(head["order"]),
            "pages": records,
            "upstream": upstream,
            "operation_id": operation_id,
            "canvas": project_frame(root).as_dict(),
            "input_kind": "standalone" if standalone else "production",
        }
        snap["content_binding"] = "changed_needs_check" if any(p["content_delta"] for p in records) else "baseline"
        atomic(directory / "snapshot.json", encoded(snap))
        atomic(directory / "snapshot.sha256", digest(encoded(snap)).encode("utf-8"))
        return {**snap, "root": str(directory), "path": str(directory / "snapshot.json"), "ok": True}
    except Exception:
        if directory.exists():
            shutil.rmtree(directory)
        raise


def update_page_copy(root, head, command, operation_id):
    """Apply user-confirmed updates to page baseline copy while preserving untouched human edits."""
    if command.get("confirmed_by_user") is not True:
        raise StoreError("confirmation_required", "update-copy requires explicit --confirmed-by-user")
    key = command.get("page_key")
    if key not in head["pages"]:
        raise StoreError("unknown_page", "Unknown page", page_key=key)

    page = head["pages"][key]
    was_confirmed = bool((page.get("input") or {}).get("copy_confirmed"))
    new_title = command.get("title")
    new_content = command.get("content")
    replacements = list(command.get("replacements") or [])
    clear_ids = [str(eid).strip() for eid in (command.get("clear_human_edits") or []) if str(eid).strip()]
    if new_title is None and new_content is None and not replacements and not clear_ids and was_confirmed:
        raise StoreError("invalid_command", "update-copy requires --title, --content, --replace, or --clear-human-edit")

    title, content = _read_page_baseline_text(root, head, key)
    cleared_orig_lookup = {}
    if clear_ids:
        current_for_lookup = page_value(root, head, key)
        ledger_edits = (current_for_lookup.get("human_text_ledger") or {}).get("edits") or {}
        for eid in clear_ids:
            entry = ledger_edits.get(eid)
            if isinstance(entry, dict) and entry.get("text") and entry.get("original_text"):
                cleared_orig_lookup[entry["text"]] = entry["original_text"]
    if new_title is not None:
        title = str(new_title)
    if new_content is not None:
        content = str(new_content)
    for item in replacements:
        if isinstance(item, dict):
            old_val = str(item.get("old") or "")
            new_val = str(item.get("new") or "")
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            old_val, new_val = str(item[0]), str(item[1])
        else:
            raise StoreError("invalid_command", "Each replacement must provide old and new strings")
        if not old_val:
            raise StoreError("invalid_command", "Replacement source string cannot be empty")
        title_matched = False
        if new_title is None:
            title, title_matched = _replace_line_first(title, old_val, new_val)
        content, content_matched = _replace_line_first(content, old_val, new_val)
        if not title_matched and not content_matched and old_val in cleared_orig_lookup:
            orig_old = cleared_orig_lookup[old_val]
            if new_title is None:
                title, _ = _replace_line_first(title, orig_old, new_val)
            content, _ = _replace_line_first(content, orig_old, new_val)

    page["title"] = title
    page.setdefault("input", {})
    page["input"]["title"] = title
    page["input"]["content"] = content
    page["input"]["copy_confirmed"] = True
    if not (head.get("upstream") or {}):
        page["baseline_copy"] = {"title": title, "content": content}
    deck_confirmed = _refresh_head_copy_confirmed(head)
    _sync_page_content_ledger(root, head, [key], sync_copy=True)

    cleared = []
    if clear_ids:
        current = page_value(root, head, key)
        if current.get("revision"):
            text_ledger = copy.deepcopy(current.get("human_text_ledger") or {"edits": {}, "deleted": {}})
            for eid in clear_ids:
                if (text_ledger.get("edits") or {}).pop(eid, None) is not None:
                    cleared.append(eid)
                if (text_ledger.get("deleted") or {}).pop(eid, None) is not None and eid not in cleared:
                    cleared.append(eid)
                if (text_ledger.get("authorized_rewrites") or {}).pop(eid, None) is not None and eid not in cleared:
                    cleared.append(eid)
            if cleared:
                record = create_revision(
                    root,
                    key,
                    current["svg"],
                    revision_dir(root, current["revision"]),
                    current.get("notes", ""),
                    text_ledger,
                    current.get("human_asset_ledger") or {},
                    "model",
                    parent=current["revision"],
                    origin=operation_id,
                )
                page["revision"] = record["revision"]

    return {
        "ok": True,
        "page_key": key,
        "title": title,
        "content": content,
        "copy_confirmed": True,
        "deck_copy_confirmed": deck_confirmed,
        "cleared_human_edits": cleared,
        "revision": page.get("revision"),
    }


def _asset_aspect_metrics(width=None, height=None, *, aspect_ratio=None):
    """Return aspect ratio plus compliant slice/meet container ratio ranges."""
    ratio = None
    if width and height and width > 0 and height > 0:
        ratio = float(width) / float(height)
    elif aspect_ratio and aspect_ratio > 0:
        ratio = float(aspect_ratio)
    if ratio is None:
        return None, None, None
    return (
        round(ratio, 6),
        [round(ratio / 1.5, 3), round(ratio * 1.5, 3)],
        [round(ratio * 0.6, 3), round(ratio / 0.6, 3)],
    )


def _derive_asset_id(file_path, existing_ids):
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", file_path.stem).strip("_-")
    if not stem or not stem[0].isalpha():
        stem = "asset_" + (stem or "image")
    stem = stem[:56]
    candidate = stem
    suffix_idx = 2
    while candidate in existing_ids:
        candidate = f"{stem}_{suffix_idx}"
        suffix_idx += 1
    return candidate


def _asset_page_references(root, head):
    refs = {}
    order = list(head.get("order") or [])
    content_doc = load(Path(root) / CONTENT_REL, {})
    by_content = {
        p.get("page_key"): list(p.get("source_assets") or [])
        for p in content_doc.get("pages", [])
        if isinstance(p, dict) and p.get("page_key")
    }
    seen_keys = list(order)
    for k in list((head.get("pages") or {}).keys()) + list(by_content.keys()):
        if k not in seen_keys:
            seen_keys.append(k)
    for key in seen_keys:
        head_assets = list(((head.get("pages") or {}).get(key) or {}).get("input", {}).get("source_assets") or [])
        combined = []
        for aid in by_content.get(key, []) + head_assets:
            if isinstance(aid, str) and aid and aid not in combined:
                combined.append(aid)
        for aid in combined:
            refs.setdefault(aid, []).append(key)
    return refs


def _resolve_local_asset_file(root, raw_file):
    if not isinstance(raw_file, str) or not raw_file.strip():
        raise StoreError("invalid_asset", "Asset file path is required")
    trimmed = raw_file.strip()
    if re.match(r"^(?:https?:|data:|file:|javascript:)", trimmed, re.IGNORECASE):
        raise StoreError("invalid_asset", f"Asset file must be a local path, not URI: {trimmed}")
    src = Path(trimmed).expanduser()
    src = (Path(root) / src).resolve() if not src.is_absolute() else src.resolve()
    if not src.is_file():
        raise StoreError("invalid_asset", f"Asset file not found: {trimmed}")
    suffix = src.suffix.lower()
    if suffix not in ALLOWED_IMAGE_EXTENSIONS:
        raise StoreError(
            "invalid_asset",
            f"Unsupported image extension '{suffix}'; expected one of {', '.join(ALLOWED_IMAGE_EXTENSIONS)}",
        )
    return src, (".jpg" if suffix == ".jpeg" else suffix)


def _store_asset_bytes(root, asset_id, suffix, raw_bytes, old_entry):
    assets_dir = Path(root) / "_internal" / "source" / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    dest = assets_dir / f"{asset_id}{suffix}"
    if old_entry and old_entry.get("normalized_path"):
        try:
            old_path = inside(root, str(old_entry["normalized_path"]))
            if old_path != dest and old_path.is_file() and assets_dir in old_path.parents:
                old_path.unlink()
        except StoreError:
            pass
    atomic(dest, raw_bytes)
    return dest, dest.relative_to(Path(root).resolve()).as_posix()


def add_asset(root, head, command):
    """Register or replace a local image asset under _internal/source/assets/ and bind optional pages."""
    root = _require_project_root(root)
    src, suffix = _resolve_local_asset_file(root, command.get("file"))

    manifest_path = Path(root) / SOURCE_ASSETS_REL
    manifest = load(manifest_path, {"schema": "planners-board.source-assets.v1", "assets": []})
    if not isinstance(manifest.get("assets"), list):
        manifest["assets"] = []
    existing_by_id = {
        a.get("asset_id"): a for a in manifest["assets"] if isinstance(a, dict) and a.get("asset_id")
    }

    requested_id = command.get("asset_id")
    if requested_id is not None:
        asset_id = str(requested_id).strip()
        if not KEY.fullmatch(asset_id):
            raise StoreError("invalid_asset", f"Invalid asset_id '{asset_id}'; match [A-Za-z][A-Za-z0-9_-]*")
    else:
        asset_id = _derive_asset_id(src, set(existing_by_id))

    target_pages = [str(k).strip() for k in (command.get("pages") or []) if str(k).strip()]
    for page_key in target_pages:
        if page_key not in head["pages"]:
            raise StoreError("unknown_page", "Unknown page", page_key=page_key)

    raw_bytes = src.read_bytes()
    file_sha = digest(raw_bytes)
    width_px, height_px = image_dimensions(raw_bytes, suffix)
    aspect_ratio, safe_slice, safe_meet = _asset_aspect_metrics(width_px, height_px)

    old_entry = existing_by_id.get(asset_id)
    dest, rel_path = _store_asset_bytes(root, asset_id, suffix, raw_bytes, old_entry)

    alt_val = command.get("alt")
    alt_text = str(old_entry.get("alt") or "") if (alt_val is None and old_entry is not None) else str(alt_val or "")

    record = {
        "asset_id": asset_id,
        "source_kind": "cli_asset_add",
        "original_ref": str(src),
        "normalized_path": rel_path,
        "mime_type": mimetypes.guess_type(dest.name)[0] or "application/octet-stream",
        "sha256": file_sha,
        "width_px": width_px,
        "height_px": height_px,
        "aspect_ratio": aspect_ratio,
        "alt": alt_text,
        "external": False,
        "occurrences": [{"original_ref": str(src), "alt": alt_text}],
    }
    if old_entry is not None:
        idx = next(i for i, a in enumerate(manifest["assets"]) if isinstance(a, dict) and a.get("asset_id") == asset_id)
        manifest["assets"][idx] = record
    else:
        manifest["assets"].append(record)
    manifest.setdefault("schema", "planners-board.source-assets.v1")
    manifest["has_images"] = bool(manifest["assets"])
    manifest["image_count"] = len(manifest["assets"])
    atomic(manifest_path, encoded(manifest))

    if target_pages:
        for page_key in target_pages:
            page_input = head["pages"][page_key].setdefault("input", {})
            bound = list(page_input.get("source_assets") or [])
            if asset_id not in bound:
                bound.append(asset_id)
            page_input["source_assets"] = bound
        _sync_page_content_ledger(root, head, target_pages, sync_assets=True)
        update_content_collection(root, head)

    refs = _asset_page_references(root, head)
    return {
        "ok": True,
        "asset_id": asset_id,
        "normalized_path": rel_path,
        "mime_type": record["mime_type"],
        "sha256": file_sha,
        "width_px": width_px,
        "height_px": height_px,
        "aspect_ratio": aspect_ratio,
        "safe_slice_aspect_range": safe_slice,
        "safe_meet_aspect_range": safe_meet,
        "pages": refs.get(asset_id, []),
    }


def list_assets(root, head=None):
    """List registered source assets with pixel dimensions, aspect bounds, and referencing pages."""
    root = _require_project_root(root)
    if head is None:
        head = load(root / STORE / "head.json", {}) or {}
    manifest = load(root / SOURCE_ASSETS_REL, {"assets": []}) or {"assets": []}
    refs = _asset_page_references(root, head)
    items = []
    for asset in manifest.get("assets", []):
        if not isinstance(asset, dict):
            continue
        aid = asset.get("asset_id") or ""
        w = asset.get("width_px")
        h = asset.get("height_px")
        rel = str(asset.get("normalized_path") or "")
        if (not w or not h) and rel:
            try:
                candidate = inside(root, rel)
                if candidate.is_file():
                    w, h = image_dimensions(candidate.read_bytes(), candidate.suffix)
            except StoreError:
                pass
        aspect_ratio, safe_slice, safe_meet = _asset_aspect_metrics(
            w,
            h,
            aspect_ratio=asset.get("aspect_ratio"),
        )
        items.append(
            {
                "asset_id": aid,
                "normalized_path": rel,
                "mime_type": asset.get("mime_type") or "",
                "sha256": asset.get("sha256") or "",
                "width_px": w,
                "height_px": h,
                "aspect_ratio": aspect_ratio,
                "safe_slice_aspect_range": safe_slice,
                "safe_meet_aspect_range": safe_meet,
                "alt": asset.get("alt") or "",
                "external": bool(asset.get("external")),
                "pages": refs.get(aid, []),
            }
        )
    return {"ok": True, "count": len(items), "assets": items}


def _page_input(command):
    value = command.get("page") if isinstance(command.get("page"), dict) else command
    key = value.get("page_key") or command.get("page_key")
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise StoreError("invalid_page", "A new page needs a stable page_key")
    assets = value.get("source_assets", [])
    if not isinstance(assets, list) or any(not isinstance(item, str) for item in assets):
        raise StoreError("invalid_page", "source_assets must be an array of asset IDs")
    raw_mode = value.get("mode")
    if raw_mode in (None, ""):
        page_mode = None
    elif raw_mode in ("讲", "读"):
        page_mode = raw_mode
    else:
        raise StoreError("invalid_page", "mode must be 讲 or 读")
    return key, {
        "page_key": key,
        "title": str(value.get("title") or key),
        "content": str(value.get("content") or ""),
        "notes": str(value.get("notes") or ""),
        "mode": page_mode,
        "source_assets": list(value.get("source_assets") or []),
        "copy_confirmed": value.get("copy_confirmed") is True,
    }


def update_content_collection(root, head):
    path = Path(root) / CONTENT_REL
    data = load(path, {})
    previous = {page.get("page_key"): page for page in data.get("pages", [])}
    pages = [previous.get(key) or copy.deepcopy(head["pages"][key]["input"]) for key in head["order"]]
    data["pages"] = pages
    available = {
        asset.get("asset_id")
        for asset in load(Path(root) / SOURCE_ASSETS_REL, {}).get("assets", [])
    }
    used = {asset for page in pages for asset in page.get("source_assets", [])}
    unused = dict(data.get("unused_assets") or {})
    for asset in sorted(used):
        unused.pop(asset, None)
    for asset in sorted(available - used):
        unused.setdefault(asset, "Page removed from the workbench; source asset retained.")
    data["unused_assets"] = unused
    desired = encoded(data)
    if not path.is_file() or path.read_bytes() != desired:
        atomic(path, desired)


def add_page(root, head, command, operation_id):
    key, page_input = _page_input(command)
    if key in head["pages"] or key in head.get("deleted_pages", {}):
        raise StoreError("duplicate_page", "Page key already exists", page_key=key)
    if command.get("base_order") is not None and command.get("base_order") != head["order"]:
        raise StoreError("conflict", "Page order changed")
    available = {
        asset["asset_id"]
        for asset in load(Path(root) / SOURCE_ASSETS_REL, {}).get("assets", [])
    }
    if set(page_input["source_assets"]) - available:
        raise StoreError("invalid_page", "Unknown source asset IDs")
    candidate = command.get("candidate")
    if candidate:
        svg_path = inside(root, candidate)
    else:
        svg_path = Path(root) / VIEW / f"{key}.svg"
    if not svg_path.is_file():
        raise StoreError("missing_candidate", "Adding a page needs an SVG file or candidate")
    before = command.get("before_page_key")
    if before is not None and before not in head["order"]:
        raise StoreError("unknown_page", "before_page_key is not in the current order")
    layout_id = command.get("layout_id")
    _validate_layout_id(layout_id, code="invalid_layout")
    tree = parse_svg(svg_path.read_text(encoding="utf-8"))
    added_text = []
    if page_input["copy_confirmed"]:
        text_eval = evaluate_text_guard(tree, {"edits": {}, "deleted": {}}, page_input)
        if text_eval["violations"]:
            raise StoreError("text_guard_violation", "New page SVG violates confirmed baseline copy", violations=text_eval["violations"])
        added_text = text_eval["added_text"]
    record = create_revision(
        root,
        key,
        xml(tree),
        svg_path.parent,
        page_input["notes"],
        {"edits": {}, "deleted": {}},
        {},
        "model",
        None,
        operation_id,
    )
    head["pages"][key] = {
        "revision": record["revision"],
        "baseline_revision": record["revision"],
        "title": page_input["title"],
        "input": page_input,
        "baseline_copy": {
            "title": str(page_input.get("title") or ""),
            "content": str(page_input.get("content") or ""),
        },
        "baseline_notes": str(page_input.get("notes") or ""),
        "baseline_assets": list(page_input.get("source_assets") or []),
    }
    if layout_id is not None:
        head["pages"][key]["layout_id"] = layout_id
    order = list(head["order"])
    if before is None:
        order.append(key)
    else:
        order.insert(order.index(before), key)
    head["order"] = order
    _refresh_head_copy_confirmed(head)
    return {"ok": True, "page_key": key, "revision": record["revision"], "order": order, "added": True, "added_text": added_text}


def delete_page(root, head, command):
    key = command.get("page_key")
    if key not in head["pages"]:
        raise StoreError("unknown_page", "Unknown page", page_key=key)
    if len(head["order"]) <= 1:
        raise StoreError("last_page", "Cannot delete the only page")
    if command.get("base_order") is not None and command.get("base_order") != head["order"]:
        raise StoreError("conflict", "Page order changed")
    current = head["pages"][key]
    if command.get("base_revision") is not None and command.get("base_revision") != current["revision"]:
        raise StoreError("conflict", "Page changed before deletion", current_revision=current["revision"])
    head.setdefault("deleted_pages", {})[key] = {**copy.deepcopy(current), "deleted_at": now()}
    head["order"].remove(key)
    head["pages"].pop(key)
    _refresh_head_copy_confirmed(head)
    for task in head["tasks"].values():
        if task.get("status") == "pending" and key in task.get("pages", {}):
            task.setdefault("removed_pages", {})[key] = task["pages"].pop(key)
            if not task["pages"]:
                task["status"] = "cancelled"
    return {"ok": True, "page_key": key, "order": list(head["order"]), "deleted": True}


def commit(root, command, browser=False):
    root = Path(root).resolve()
    if not isinstance(command, dict):
        raise StoreError("invalid_command", "Expected command object")
    if command.get("op") in ("add_asset", "list_assets"):
        _require_project_root(root)
    with locked(root) as base:
        head = initialize(root)
        op = command.get("op")
        if browser and op in MODEL_ONLY_OPS:
            raise StoreError("invalid_command", f"Operation '{op}' is restricted to model CLI")

        if op == "state":
            public = {key: value for key, value in head.items() if key != "operations"}
            public["copy_confirmed"] = _refresh_head_copy_confirmed(head)
            public["tasks"] = _projected_tasks(root, head, pending_only=not browser)
            public["dirty_working_pages"] = _dirty_working_pages(root, head)
            public["theme_visual_audit"] = copy.deepcopy(head.get("theme_visual_audit") or {"pending": False})
            public["session_lease"] = public_lease_view(root)
            return {**public, "ok": True}

        if op == "lease":
            return {"ok": True, "session_lease": public_lease_view(root)}

        if op == "list_assets":
            return list_assets(root, head=head)

        if op == "task":
            task = head["tasks"].get(command.get("task_id"))
            if not task or task.get("status") != "pending":
                raise StoreError("inactive_task", "Only a pending task is an active modification instruction")
            return {"ok": True, "task": _enrich_task_human_changes(root, head, task)}

        if op == "get":
            key = command.get("page_key")
            value = page_value(root, head, key)
            requested = command.get("revision")
            if requested:
                record = revision_record(root, requested)
                if record["page_key"] != key:
                    raise StoreError("invalid_revision", "Revision belongs to another page")
                directory = revision_dir(root, requested)
                value = {
                    **record,
                    "svg": (directory / "page.svg").read_text(encoding="utf-8"),
                    "svg_path": str(directory / "page.svg"),
                }
            history = []
            revision = value["revision"]
            while revision:
                record = revision_record(root, revision)
                history.append({k: record[k] for k in ("revision", "parent", "author", "created_at")})
                revision = record["parent"]
            inline_svg = prepare_inline_svg(root, key, value)
            return {**value, "inline_svg": inline_svg, "history": history, "ok": True}

        identity = command.get("operation_id")
        if not isinstance(identity, str) or not KEY.fullmatch(identity):
            raise StoreError("invalid_operation", "Writes need a stable operation_id")
        request_hash = digest(encoded(command))
        receipt_path = base / "receipts" / (identity + ".json")
        previous = (head.get("operations") or {}).get(identity)
        if previous:
            if previous.get("request_hash") != request_hash:
                raise StoreError("operation_reused", "Operation ID used with a different command")
            if "receipt" in previous:
                return previous["receipt"]
            stored = load(receipt_path)
            if isinstance(stored, dict) and "receipt" in stored:
                return stored["receipt"]
        stored_receipt = load(receipt_path)
        if isinstance(stored_receipt, dict) and "receipt" in stored_receipt:
            if stored_receipt.get("request_hash") != request_hash:
                raise StoreError("operation_reused", "Operation ID used with a different command")
            return stored_receipt["receipt"]
        request_path = base / "commands" / (identity + ".json")
        pending = load(request_path)
        if pending and pending != command:
            raise StoreError("operation_reused", "Operation ID used with a different command")

        force_sync_keys = ()
        sync_metadata = False
        try:
            atomic(request_path, encoded(command))
            if op in ("save", "apply_edits"):
                if browser and command.get("author", "human") != "human":
                    raise StoreError("invalid_author", "Browser cannot submit model edits")
                result = save_human_edits(root, head, command, browser)
            elif op == "commit_working":
                result = commit_working(root, head, command, identity)
                force_sync_keys = tuple(result.get("committed_pages") or ())
            elif op == "add_page":
                result = add_page(root, head, command, identity)
                force_sync_keys = (result["page_key"],)
                sync_metadata = True
            elif op == "delete_page":
                result = delete_page(root, head, command)
                sync_metadata = True
            elif op == "update_copy":
                result = update_page_copy(root, head, command, identity)
            elif op == "add_asset":
                result = add_asset(root, head, command)
            elif op == "feedback":
                if not browser:
                    raise StoreError("human_action_required", "Feedback authorization is submitted by the workbench")
                result = feedback(head, command)
            elif op == "snapshot":
                result = make_snapshot(root, head, command.get("purpose", "board"), identity)
                if browser and result.get("ok"):
                    head["latest_export_request"] = {
                        "snapshot_id": result["snapshot_id"],
                        "path": result["path"],
                        "purpose": result["purpose"],
                        "format": str(command.get("format") or "pptx"),
                        "created_at": result["created_at"],
                    }
            elif op in ("order", "reorder"):
                order = command.get("order")
                if (
                    not isinstance(order, list)
                    or len(order) != len(set(order))
                    or set(order) != set(head["pages"])
                ):
                    raise StoreError("invalid_order", "Order must contain every page once")
                if command.get("base_order") != head["order"]:
                    raise StoreError("conflict", "Page order changed")
                head["order"] = order
                sync_metadata = True
                result = {"ok": True, "order": order}
            elif op == "apply_theme":
                theme_id = command.get("theme_id") or command.get("template_id")
                if not isinstance(theme_id, str) or not LAYOUT_KEY.fullmatch(theme_id.strip()):
                    raise StoreError("invalid_theme_id", "apply_theme requires a valid theme_id")
                if browser and command.get("library_dir") is not None:
                    raise StoreError("invalid_command", "Browser cannot override theme library_dir")
                from template_ops import apply_theme_locked

                result = apply_theme_locked(
                    root,
                    head,
                    theme_id.strip(),
                    library_dir=(None if browser else command.get("library_dir")),
                    operation_id=identity,
                )
                force_sync_keys = tuple(result.get("committed_pages") or ())
            elif op == "force_recompile_slot":
                key = command.get("page_key")
                slot_id = command.get("slot_id")
                if not isinstance(slot_id, str) or not slot_id.strip():
                    raise StoreError("invalid_slot", "force_recompile_slot requires slot_id")
                slot_id = slot_id.strip()
                current = page_value(root, head, key)
                tree = parse_svg(current["svg"])
                from slot_ops import recompile_slide_slots
                from template_ops import resolve_project_tokens_path

                active_tokens = resolve_project_tokens_path(root)
                theme_arg = str(active_tokens) if active_tokens else None
                recompiled, _ = recompile_slide_slots(
                    root,
                    key,
                    tree,
                    theme_arg=theme_arg,
                    force_slot_id=slot_id,
                )
                if f"{key}/{slot_id}" not in recompiled:
                    raise StoreError(
                        "missing_slot",
                        f"Slot '{slot_id}' or its mirrored spec was not found on page '{key}'",
                        page_key=key,
                        slot_id=slot_id,
                    )
                record = create_revision(
                    root,
                    key,
                    xml(tree),
                    revision_dir(root, current["revision"]),
                    current["notes"],
                    current.get("human_text_ledger") or {"edits": {}, "deleted": {}},
                    current.get("human_asset_ledger") or {},
                    "human" if browser else "model",
                    current["revision"],
                    identity,
                )
                head["pages"][key]["revision"] = record["revision"]
                audit = head.get("theme_visual_audit")
                if isinstance(audit, dict) and isinstance(audit.get("dirty_slots_protected"), list):
                    target_ref = f"{key}/{slot_id}"
                    audit["dirty_slots_protected"] = [x for x in audit["dirty_slots_protected"] if x != target_ref]
                force_sync_keys = (key,)
                result = {
                    "ok": True,
                    "page_key": key,
                    "slot_id": slot_id,
                    "revision": record["revision"],
                    "recompiled": True,
                }
            elif op == "restore":
                if not browser:
                    raise StoreError("human_action_required", "Restore is a human workbench action")
                key = command.get("page_key")
                old = revision_record(root, command.get("revision"))
                current = page_value(root, head, key)
                if old["page_key"] != key or command.get("base_revision") != current["revision"]:
                    raise StoreError("conflict", "Restore baseline or page identity changed")
                source = revision_dir(root, old["revision"])
                record = create_revision(
                    root,
                    key,
                    (source / "page.svg").read_text(encoding="utf-8"),
                    source,
                    old["notes"],
                    old.get("human_text_ledger") or {"edits": {}, "deleted": {}},
                    old.get("human_asset_ledger") or {},
                    "human",
                    current["revision"],
                    identity,
                )
                head["pages"][key]["revision"] = record["revision"]
                force_sync_keys = (key,)
                result = {"ok": True, "page_key": key, "revision": record["revision"], "saved": True}
            elif op == "resolve":
                task = head["tasks"].get(command.get("task_id"))
                if not task:
                    raise StoreError("unknown_task", "Task not found")
                if not command.get("note"):
                    raise StoreError("invalid_result", "Task result needs a note")
                raw_results = command.get("results")
                if raw_results is None:
                    raw_results = {}
                if not isinstance(raw_results, dict):
                    raise StoreError("invalid_result", "Results must be an object mapping page_key to revision")
                results = dict(raw_results)
                task_pages = set(task.get("pages") or {})
                missing_pages = []
                for page_key in sorted(task_pages):
                    if page_key not in results or not results[page_key]:
                        head_rev = (head["pages"].get(page_key) or {}).get("revision")
                        if head_rev:
                            results[page_key] = head_rev
                        else:
                            missing_pages.append(page_key)
                if missing_pages:
                    raise StoreError(
                        "invalid_result",
                        f"Results missing required task pages: {', '.join(missing_pages)}",
                        missing_pages=missing_pages,
                    )
                result_pages = set(results)
                unknown_pages = sorted(result_pages - set(head["pages"]))
                if unknown_pages:
                    raise StoreError(
                        "invalid_result",
                        f"Results reference unknown pages: {', '.join(unknown_pages)}",
                        unknown_pages=unknown_pages,
                    )
                audit = head.get("theme_visual_audit")
                audit_pending = isinstance(audit, dict) and audit.get("pending") is True
                audit_done_requested = bool(command.get("audit_done"))
                if task.get("scope") != "deck" and not (audit_pending and audit_done_requested):
                    extra_pages = sorted(result_pages - task_pages)
                    if extra_pages:
                        raise StoreError(
                            "invalid_result",
                            f"Results include pages outside task scope: {', '.join(extra_pages)}",
                            extra_pages=extra_pages,
                        )
                for key, rev in results.items():
                    if revision_record(root, rev)["page_key"] != key:
                        raise StoreError("invalid_result", "Result revision belongs to another page")
                resolved_ts = now()
                task.update(status="resolved", results=results, note=command["note"], resolved_at=resolved_ts)
                audit_cleared = False
                if audit_done_requested:
                    from template_ops import audit_done_locked

                    audit_cleared, _ = audit_done_locked(
                        head,
                        note=command["note"],
                        task_id=task["task_id"],
                        resolved_at=resolved_ts,
                    )
                result = {
                    "ok": True,
                    "task_id": task["task_id"],
                    "status": "resolved",
                    "results": results,
                    "audit_cleared": audit_cleared,
                }
            else:
                raise StoreError("invalid_command", f"Unknown workbench operation: {op}")
        except StoreError as error:
            if not request_path.exists():
                atomic(request_path, encoded(command))
            result = {
                "ok": False,
                "code": error.code,
                "error": str(error),
                **error.details,
                "recovery": str(request_path),
            }

        result["operation_id"] = identity
        recorded_at = now()
        atomic(
            receipt_path,
            encoded({"request_hash": request_hash, "op": op, "recorded_at": recorded_at, "receipt": result}),
        )
        ops_map = head.setdefault("operations", {})
        ops_map[identity] = {
            "request_hash": request_hash,
            "op": op,
            "ok": bool(result.get("ok")),
            "recorded_at": recorded_at,
        }
        if len(ops_map) > MAX_HEAD_OPERATIONS:
            ordered_ids = sorted(
                ops_map.keys(),
                key=lambda oid: (str((ops_map.get(oid) or {}).get("recorded_at") or ""), oid),
            )
            for old_oid in ordered_ids[: len(ops_map) - MAX_HEAD_OPERATIONS]:
                ops_map.pop(old_oid, None)
        head.pop("collection_managed", None)
        head["updated_at"] = recorded_at
        if result.get("ok"):
            if sync_metadata:
                _sync_project_metadata(root, head)
            _sync_working_views(root, head, force_keys=force_sync_keys)
        atomic(base / "head.json", encoded(head))
        return result


def snapshot(root, purpose="slides", operation_id=None):
    """Freeze the current committed store state into an immutable snapshot."""
    op_id = operation_id or ("op_" + uuid.uuid4().hex)
    result = commit(root, {"op": "snapshot", "purpose": purpose, "operation_id": op_id})
    if not result.get("ok"):
        raise StoreError(result.get("code", "snapshot_failed"), result.get("error", "Snapshot failed"))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="planners-board revision store & browser command backend")
    parser.add_argument("--root", required=True, help="Project root directory")
    parser.add_argument("--command-json", action="store_true", help="Read JSON command from stdin")
    parser.add_argument("--browser", action="store_true", help="Restricted human browser transport mode")
    args = parser.parse_args(argv)
    try:
        command = json.load(sys.stdin) if args.command_json else {"op": "state"}
        result = commit(args.root, command, browser=args.browser)
    except (StoreError, OSError, ValueError, json.JSONDecodeError) as error:
        result = {
            "ok": False,
            "code": getattr(error, "code", "io_error"),
            "error": str(error),
            **getattr(error, "details", {}),
        }
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
