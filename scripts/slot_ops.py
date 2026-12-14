"""Zero-dependency diagram & chart visual slot compilation and slide injection."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPTS_DIR.parent
LIB_DIR = SCRIPTS_DIR / "lib"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from board_store import CONTENT_REL, StoreError, VIEW, atomic, load  # noqa: E402
from lib.canvas_frame import project_frame  # noqa: E402
from lib.common import assert_written_artifact, node_binary, sha256_bytes  # noqa: E402
from lib.svg_style_inline import upsert_root_theme_style  # noqa: E402
from template_ops import DEFAULT_THEMES_DIR, parse_tokens_css, resolve_project_tokens_path  # noqa: E402

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

SLOT_BUNDLES = {
    "diagram": LIB_DIR / "slot_diagram.mjs",
    "chart": LIB_DIR / "slot_chart.mjs",
}
SLOT_SPECS_REL = "_internal/slots"
_STRIP_HASH_ATTRS = frozenset({"xmlns", "data-workbench-id", "data-review-id", "data-orig-id"})


def _esc_attr(value):
    return (
        str(value or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _esc_text(value):
    return str(value or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _local_tag(tag):
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _canon_attr_name(name):
    if name == f"{{{XLINK_NS}}}href":
        return "xlink:href"
    if "}" in name:
        return name.split("}", 1)[-1]
    return name


def _serialize_canonical_node(node):
    tag = _local_tag(node.tag)
    is_text = tag in ("text", "tspan")
    children = list(node)
    has_child_el = bool(children)

    parts = []
    if node.text:
        if is_text:
            parts.append(_esc_text(node.text))
        elif not has_child_el and node.text.strip():
            parts.append(_esc_text(node.text.strip()))
    for child in children:
        parts.append(_serialize_canonical_node(child))
        if child.tail:
            if is_text:
                parts.append(_esc_text(child.tail))
            elif not has_child_el and child.tail.strip():
                parts.append(_esc_text(child.tail.strip()))

    inner = "".join(parts)
    attrs = []
    for k, v in node.attrib.items():
        ck = _canon_attr_name(k)
        if ck in _STRIP_HASH_ATTRS or ck.startswith("xmlns:"):
            continue
        attrs.append((ck, v))
    attrs.sort(key=lambda item: item[0])
    attr_str = "".join(f' {k}="{_esc_attr(v)}"' for k, v in attrs)
    if inner:
        return f"<{tag}{attr_str}>{inner}</{tag}>"
    return f"<{tag}{attr_str}/>"


def compute_slot_inner_hash(g_elem):
    """Compute canonical SHA-256 16-char hex digest of a <g data-slot-id='...'> inner markup."""
    canonical_inner = "".join(_serialize_canonical_node(child) for child in list(g_elem))
    return sha256_bytes(canonical_inner.encode("utf-8"))[:16]


def resolve_theme_path(project_dir=None, theme_arg=None):
    """Resolve active tokens.css path from --theme, project theme (with legacy fallback), or built-in default."""
    if theme_arg:
        candidate = Path(theme_arg).expanduser()
        if candidate.is_file():
            return candidate.resolve()
        builtin = DEFAULT_THEMES_DIR / str(theme_arg).strip() / "tokens.css"
        if builtin.is_file():
            return builtin.resolve()
        raise StoreError("missing_theme", f"Theme tokens.css not found: {theme_arg}", theme=str(theme_arg))

    if project_dir:
        project_tokens = resolve_project_tokens_path(project_dir)
        if project_tokens is not None:
            return project_tokens

    fallback = DEFAULT_THEMES_DIR / "editorial-wireframe" / "tokens.css"
    if not fallback.is_file():
        raise StoreError("missing_theme", f"Fallback theme not found: {fallback}")
    return fallback.resolve()


def _resolve_density_mode(project_dir, page_key, explicit_mode, *, spec_obj=None, theme_tokens=None):
    if explicit_mode in ("读", "讲"):
        return explicit_mode
    spec_density = (spec_obj or {}).get("density")
    if spec_density in ("读", "讲"):
        return spec_density
    if project_dir and page_key:
        content = load(Path(project_dir) / CONTENT_REL, {}) or {}
        for page in content.get("pages", []):
            if isinstance(page, dict) and page.get("page_key") == page_key:
                if page.get("mode") in ("读", "讲"):
                    return page["mode"]
    theme_density = str((theme_tokens or {}).get("density-default") or "").strip().strip("'\"")
    if theme_density in ("读", "讲"):
        return theme_density
    return "读"


def _find_slot_parent_and_index(root, slot_id):
    for parent in root.iter():
        for idx, child in enumerate(list(parent)):
            if child.get("data-slot-id") == slot_id:
                return parent, idx, child
    return None, -1, None


def _qualify_svg_namespace(elem):
    tag = _local_tag(elem.tag)
    elem.tag = f"{{{SVG_NS}}}{tag}"
    for child in elem:
        _qualify_svg_namespace(child)


def compile_slot(
    engine,
    spec_path,
    *,
    project_dir=None,
    theme=None,
    page_key=None,
    mode=None,
    force=False,
    out_path=None,
):
    """Compile a diagram/chart Slot Spec into an SVG fragment and optionally inject into slides/<page>.svg."""
    if engine not in SLOT_BUNDLES:
        raise StoreError("unknown_slot_engine", f"Unsupported slot engine: {engine}")
    bundle = SLOT_BUNDLES[engine]
    if not bundle.is_file():
        raise StoreError("missing_slot_bundle", f"Slot bundle not found: {bundle}")

    spec_file = Path(spec_path).expanduser().resolve()
    if not spec_file.is_file():
        raise StoreError("missing_spec", f"Slot spec file not found: {spec_file}")
    spec_obj = json.loads(spec_file.read_text(encoding="utf-8"))
    default_slot_id = "diagram_01" if engine == "diagram" else "chart_01"
    slot_id = str(spec_obj.get("slot_id") or default_slot_id)

    project = Path(project_dir).expanduser().resolve() if project_dir else None
    if page_key and not project:
        raise StoreError("missing_project", "--project/--root is required when --page is specified")

    slide_path = None
    slide_root = None
    existing_parent = None
    existing_idx = -1
    if page_key:
        slide_path = project / VIEW / f"{page_key}.svg"
        if not slide_path.is_file():
            raise StoreError("missing_page_svg", f"Slide SVG not found: {slide_path}", page_key=page_key)
        slide_root = ET.fromstring(slide_path.read_text(encoding="utf-8"))
        existing_parent, existing_idx, existing_el = _find_slot_parent_and_index(slide_root, slot_id)
        if existing_el is not None:
            recorded_hash = existing_el.get("data-slot-hash") or ""
            actual_hash = compute_slot_inner_hash(existing_el)
            if not force and (not recorded_hash or actual_hash != recorded_hash):
                raise StoreError(
                    "SLOT_MODIFIED_LOCALLY",
                    f"Slot '{slot_id}' on page '{page_key}' was modified locally; pass --force to overwrite",
                    slot_id=slot_id,
                    page_key=page_key,
                    recorded_hash=recorded_hash,
                    actual_hash=actual_hash,
                )

    theme_path = resolve_theme_path(project, theme)
    tokens_css_text = theme_path.read_text(encoding="utf-8")
    theme_tokens = parse_tokens_css(tokens_css_text)
    theme_name = theme_tokens.get("theme-name") or theme_path.parent.name
    density_mode = _resolve_density_mode(project, page_key, mode, spec_obj=spec_obj, theme_tokens=theme_tokens)

    try:
        node_bin = node_binary()
    except FileNotFoundError as exc:
        raise StoreError("missing_node", str(exc)) from exc
    with tempfile.NamedTemporaryFile(suffix=".svg", delete=False) as tmp:
        tmp_out = Path(tmp.name)

    cmd_args = [
        node_bin,
        str(bundle),
        "--spec",
        str(spec_file),
        "--theme",
        str(theme_path),
        "--density",
        density_mode,
        "--out",
        str(tmp_out),
    ]
    if project:
        canvas = project_frame(project).as_dict()
        cmd_args.extend(["--canvas-width", str(canvas["width"]), "--canvas-height", str(canvas["height"])])

    try:
        proc = subprocess.run(cmd_args, capture_output=True, text=True)
        if proc.returncode != 0:
            err_lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
            diag = None
            for line in reversed(err_lines):
                if line.startswith("{"):
                    try:
                        diag = json.loads(line)
                        break
                    except json.JSONDecodeError:
                        pass
            if isinstance(diag, dict) and diag.get("code"):
                code = diag.pop("code")
                diag.pop("ok", None)
                msg = diag.get("hint") or diag.get("error") or f"Slot compile failed ({code})"
                raise StoreError(code, msg, **diag)
            raise StoreError(
                "slot_compile_failed",
                (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip(),
                engine=engine,
            )

        assert_written_artifact(tmp_out, "svg_fragment")
        fragment_svg = tmp_out.read_text(encoding="utf-8")
    finally:
        if tmp_out.exists():
            tmp_out.unlink()

    frag_el = ET.fromstring(fragment_svg)
    slot_hash = frag_el.get("data-slot-hash") or compute_slot_inner_hash(frag_el)

    written_out = None
    if out_path:
        out_file = Path(out_path).expanduser().resolve()
        atomic(out_file, fragment_svg.encode("utf-8"))
        assert_written_artifact(out_file, "svg_fragment")
        written_out = str(out_file)

    replaced = False
    if slide_root is not None and slide_path is not None:
        upsert_root_theme_style(slide_root, tokens_css_text)
        frag_for_slide = ET.fromstring(fragment_svg)
        if slide_root.tag.startswith(f"{{{SVG_NS}}}"):
            _qualify_svg_namespace(frag_for_slide)
        if existing_parent is not None and existing_idx >= 0:
            existing_parent.remove(list(existing_parent)[existing_idx])
            existing_parent.insert(existing_idx, frag_for_slide)
            replaced = True
        else:
            slide_root.append(frag_for_slide)
        serialized = ET.tostring(slide_root, encoding="unicode")
        if not serialized.endswith("\n"):
            serialized += "\n"
        atomic(slide_path, serialized.encode("utf-8"))
        assert_written_artifact(slide_path, "svg")

    if project is not None and page_key:
        _mirror_slot_spec(project, page_key, slot_id, engine, mode, spec_obj)

    return {
        "ok": True,
        "engine": engine,
        "slot_id": slot_id,
        "slot_hash": slot_hash,
        "theme": theme_name,
        "theme_path": str(theme_path),
        "mode": density_mode,
        "page_key": page_key,
        "slide_path": str(slide_path) if slide_path else None,
        "out": written_out,
        "replaced": replaced,
    }


def _slot_mirror_path(project_dir, page_key, slot_id):
    safe_slot = re.sub(r"[^A-Za-z0-9._-]+", "_", str(slot_id or "slot")).strip("._") or "slot"
    return Path(project_dir).resolve() / SLOT_SPECS_REL / str(page_key) / f"{safe_slot}.json"


def _mirror_slot_spec(project_dir, page_key, slot_id, engine, explicit_mode, spec_obj):
    mirror_path = _slot_mirror_path(project_dir, page_key, slot_id)
    payload = {
        "slot_id": str(slot_id),
        "engine": str(engine),
        "mode": explicit_mode if explicit_mode in ("读", "讲") else None,
        "spec": spec_obj,
    }
    atomic(mirror_path, (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    assert_written_artifact(mirror_path, "json")


def _mirrored_slot_record(project_dir, page_key, slot_id):
    mirror_path = _slot_mirror_path(project_dir, page_key, slot_id)
    if not mirror_path.is_file():
        return None
    data = load(mirror_path, None)
    return data if isinstance(data, dict) and isinstance(data.get("spec"), dict) else None


def recompile_slide_slots(project_dir, page_key, slide_root, theme_arg=None, *, force_slot_id=None):
    """Recompile clean mirrored Visual Slots in `slide_root`; protect dirty locally edited slots."""
    project = Path(project_dir).resolve()
    recompiled = []
    dirty_protected = []
    use_ns = slide_root.tag.startswith(f"{{{SVG_NS}}}")

    targets = []
    for parent in slide_root.iter():
        for idx, child in enumerate(list(parent)):
            sid = child.get("data-slot-id")
            if not sid:
                continue
            if force_slot_id is not None and sid != force_slot_id:
                continue
            targets.append((parent, idx, child, sid))

    theme_tokens = None
    if targets:
        resolved_theme_path = resolve_theme_path(project, theme_arg)
        theme_tokens = parse_tokens_css(resolved_theme_path.read_text(encoding="utf-8"))

    for parent, idx, elem, sid in targets:
        record = _mirrored_slot_record(project, page_key, sid)
        if not record:
            continue
        recorded_hash = elem.get("data-slot-hash") or ""
        actual_hash = compute_slot_inner_hash(elem)
        is_dirty = (not recorded_hash) or (actual_hash != recorded_hash)
        if is_dirty and force_slot_id != sid:
            dirty_protected.append(f"{page_key}/{sid}")
            continue

        engine = record.get("engine") or elem.get("data-slot-engine") or "diagram"
        explicit_mode = record.get("mode") if record.get("mode") in ("读", "讲") else None
        mode = _resolve_density_mode(
            project,
            page_key,
            explicit_mode,
            spec_obj=record["spec"],
            theme_tokens=theme_tokens,
        )
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp_spec, tempfile.NamedTemporaryFile(
            suffix=".svg", delete=False
        ) as tmp_frag:
            spec_tmp_path = Path(tmp_spec.name)
            frag_tmp_path = Path(tmp_frag.name)
        try:
            spec_tmp_path.write_text(json.dumps(record["spec"], ensure_ascii=False), encoding="utf-8")
            compile_slot(
                engine,
                str(spec_tmp_path),
                project_dir=project,
                theme=theme_arg,
                page_key=None,
                mode=mode,
                force=True,
                out_path=str(frag_tmp_path),
            )
            frag_svg = frag_tmp_path.read_text(encoding="utf-8")
        finally:
            if spec_tmp_path.exists():
                spec_tmp_path.unlink()
            if frag_tmp_path.exists():
                frag_tmp_path.unlink()

        frag_el = ET.fromstring(frag_svg)
        if use_ns:
            _qualify_svg_namespace(frag_el)
        current_children = list(parent)
        replace_idx = current_children.index(elem)
        parent.remove(elem)
        parent.insert(replace_idx, frag_el)
        recompiled.append(f"{page_key}/{sid}")

    return recompiled, dirty_protected
