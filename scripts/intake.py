"""Unified strict declarative N >= 1 intake for planners-board (by-page.md, pages.json, image folder, or --title)."""
import copy
from html import escape
import json
import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from board_store import (
    CONTENT_REL,
    MANIFEST_REL,
    PNG,
    SOURCE_ASSETS_REL,
    StoreError,
    VIEW,
    _refresh_head_copy_confirmed,
    _require_project_root,
    atomic,
    create_revision,
    encoded,
    ensure as ensure_store,
    initialize as initialize_store,
    load as load_json,
    locked,
    now as store_now,
    view_bytes,
)
from lib.canvas_frame import Canvas, project_frame
from lib.common import (
    ALLOWED_IMAGE_EXTENSIONS,
    assert_written_artifact,
    image_dimensions,
    node_binary,
    sha256_bytes,
    sha256_file,
)
from lib.doc_assets import (
    IMAGE_REF_RE,
    is_relative_asset_path,
    mask_markdown_non_prose,
    real_path_inside,
    resolve_inside,
)
from lib.guards import manuscript_text
from lib.planners_modules import module_script

IMAGE_RE = IMAGE_REF_RE
IMAGE_SUFFIXES = frozenset(ALLOWED_IMAGE_EXTENSIONS)
_DOC_ANCHOR_RE = re.compile(r"\n?<!--\s*b:[A-Za-z0-9_.-]+\s*-->[ \t]*")
_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*))?[ \t]*$")
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_QUOTE_RE = re.compile(r"^[ \t]*>")
_CALLOUT_RE = re.compile(r"^\[![A-Za-z0-9_-]+\]")
_SUPPORTED_INPUTS = (
    "by-page.md (contract: planners-doc/2, doc: by-page)",
    "pages.json",
    "image-folder",
    "--title",
)


def _image_name_key(name):
    return unicodedata.normalize("NFC", str(name)).casefold()


def _index_file_names(names):
    index = {}
    for name in names:
        key = _image_name_key(name)
        if key in index:
            raise ValueError(
                f"Ambiguous file names in folder: {index[key]} and {name} map to the same name"
            )
        index[key] = name
    return index


def _folder_files(folder):
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise ValueError(f"Image folder not found: {folder}")
    entries = sorted(folder.iterdir(), key=lambda item: item.name)
    subdirs = [entry.name for entry in entries if entry.is_dir()]
    if subdirs:
        raise ValueError("Image folder must be flat; found subdirectories: " + ", ".join(subdirs))
    files = [entry for entry in entries if entry.is_file()]
    _index_file_names([entry.name for entry in files])
    return {entry.name: entry for entry in files}


class AssetWriter:
    """Register and deduplicate source images under _internal/source/assets/."""

    def __init__(self, project_root, output_root, seed_assets=None):
        self.project_root = Path(project_root)
        self.output_root = Path(output_root)
        self.asset_dir = self.output_root / "assets"
        self.asset_dir.mkdir(parents=True, exist_ok=True)
        self.assets = []
        self.by_sha = {}
        self.used_ids = set()
        for existing in seed_assets or []:
            if not isinstance(existing, dict) or not existing.get("asset_id"):
                continue
            item = copy.deepcopy(existing)
            self.assets.append(item)
            self.used_ids.add(item["asset_id"])
            if item.get("sha256"):
                self.by_sha[item["sha256"]] = item

    def _next_asset_id(self):
        seq = len(self.assets) + 1
        asset_id = f"asset_{seq:03d}"
        while asset_id in self.used_ids:
            seq += 1
            asset_id = f"asset_{seq:03d}"
        self.used_ids.add(asset_id)
        return asset_id

    def add(self, data, suffix, original_ref, alt="", source_kind="markdown", external=False):
        digest = sha256_bytes(data)
        if digest in self.by_sha:
            asset = self.by_sha[digest]
            asset.setdefault("occurrences", []).append({"original_ref": original_ref, "alt": alt})
            return asset
        suffix = suffix.lower() if suffix else ".bin"
        if suffix == ".jpeg":
            suffix = ".jpg"
        asset_id = self._next_asset_id()
        output = self.asset_dir / f"{asset_id}{suffix}"
        output.write_bytes(data)
        width, height = image_dimensions(data, suffix)
        rel = output.relative_to(self.project_root).as_posix()
        asset = {
            "asset_id": asset_id,
            "source_kind": source_kind,
            "original_ref": original_ref,
            "normalized_path": rel,
            "mime_type": mimetypes.guess_type(output.name)[0] or "application/octet-stream",
            "sha256": digest,
            "width_px": width,
            "height_px": height,
            "aspect_ratio": round(width / height, 6) if width and height else None,
            "alt": alt,
            "external": external,
            "occurrences": [{"original_ref": original_ref, "alt": alt}],
        }
        self.assets.append(asset)
        self.by_sha[digest] = asset
        return asset

    def add_external(self, url, alt=""):
        asset_id = self._next_asset_id()
        asset = {
            "asset_id": asset_id,
            "source_kind": "markdown_external",
            "original_ref": url,
            "normalized_path": "",
            "mime_type": "",
            "sha256": "",
            "width_px": None,
            "height_px": None,
            "aspect_ratio": None,
            "alt": alt,
            "external": True,
            "occurrences": [{"original_ref": url, "alt": alt}],
        }
        self.assets.append(asset)
        return asset


def _replace_markdown_images(raw_text, replacer, *, mask_frontmatter=True):
    text = str(raw_text or "")
    masked = mask_markdown_non_prose(text, mask_frontmatter=mask_frontmatter)
    pieces = []
    cursor = 0
    for match in IMAGE_RE.finditer(masked):
        start, end = match.span()
        orig_match = IMAGE_RE.fullmatch(text[start:end])
        if orig_match is None:
            continue
        pieces.append(text[cursor:start])
        pieces.append(replacer(orig_match))
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


def _normalize_markdown(source, writer):
    text = source.read_text(encoding="utf-8")

    def replace(match):
        alt = match.group(1).strip()
        raw_ref = match.group(2).strip()
        ref = raw_ref[1:-1] if raw_ref.startswith("<") and raw_ref.endswith(">") else raw_ref
        if re.match(r"^(?:https?:)?//", ref):
            writer.add_external(ref, alt)
            return match.group(0)
        if not is_relative_asset_path(ref):
            raise ValueError(f"Markdown image path escapes source directory: {ref}")
        candidate = resolve_inside(source, ref)
        if candidate is None:
            raise ValueError(f"Markdown image path escapes source directory: {ref}")
        if (candidate.exists() or candidate.is_symlink()) and not real_path_inside(source, candidate):
            raise ValueError(f"Markdown image path escapes source directory: {ref}")
        if not candidate.exists():
            raise ValueError(f"Markdown image is missing: {ref}")
        if not candidate.is_file():
            raise ValueError(f"Markdown image is not a regular file: {ref}")
        if not real_path_inside(source, candidate):
            raise ValueError(f"Markdown image path escapes source directory: {ref}")
        if candidate.stat().st_size <= 0:
            raise ValueError(f"Markdown image is empty (0 bytes): {ref}")
        raw_bytes = candidate.read_bytes()
        if not raw_bytes:
            raise ValueError(f"Markdown image is empty (0 bytes): {ref}")
        asset = writer.add(raw_bytes, candidate.suffix, ref, alt, "markdown")
        normalized = Path(asset["normalized_path"])
        rel = os.path.relpath(writer.project_root / normalized, writer.output_root).replace(os.sep, "/")
        return f"![{alt}]({rel})"

    return _replace_markdown_images(text, replace, mask_frontmatter=True)


def _write_asset_manifest(output_root, writer, *, source_type, original_source, normalized_source):
    manifest = {
        "schema": "planners-board.source-assets.v1",
        "source_type": source_type,
        "original_source": original_source,
        "normalized_source": normalized_source,
        "has_images": bool(writer.assets),
        "image_count": len(writer.assets),
        "assets": writer.assets,
    }
    (Path(output_root) / "source_assets.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def _parse_frontmatter(raw_text):
    text = raw_text.lstrip("\ufeff").replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return None, text
    meta = {}
    for line in text[4:end].splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        meta[k.strip()] = v.strip().strip("\"'")
    return meta, text[end + 5:]


def _is_callout_block(block_lines):
    for line in block_lines:
        body = _QUOTE_RE.sub("", line, count=1).strip()
        if body:
            return _CALLOUT_RE.match(body) is not None
    return False


def _split_trailing_sources(page_lines):
    """Extract contiguous trailing non-Callout blockquote blocks outside code fences (matches planners-bypage check)."""
    blocks = []
    open_block = None
    open_fence = None  # (char, length, start_idx)

    def flush():
        nonlocal open_block
        if open_block is not None:
            blocks.append(open_block)
            open_block = None

    for idx, line in enumerate(page_lines):
        if open_fence is not None:
            close_m = _FENCE_CLOSE_RE.match(line)
            if close_m and close_m.group(1)[0] == open_fence[0] and len(close_m.group(1)) >= open_fence[1]:
                blocks.append(
                    {"type": "code", "start": open_fence[2], "lines": page_lines[open_fence[2] : idx + 1]}
                )
                open_fence = None
            continue
        if not line.strip():
            flush()
            continue
        fence_m = _FENCE_OPEN_RE.match(line)
        if fence_m and not (fence_m.group(1)[0] == "`" and "`" in fence_m.group(2)):
            flush()
            open_fence = (fence_m.group(1)[0], len(fence_m.group(1)), idx)
            continue
        if _HEADING_RE.match(line):
            flush()
            blocks.append({"type": "heading", "start": idx, "lines": [line]})
            continue
        if open_block is None:
            open_block = {
                "type": "quote" if _QUOTE_RE.match(line) else "text",
                "start": idx,
                "lines": [line],
            }
        else:
            open_block["lines"].append(line)
            if not _QUOTE_RE.match(line):
                open_block["type"] = "text"

    if open_fence is not None:
        blocks.append({"type": "code", "start": open_fence[2], "lines": page_lines[open_fence[2] :]})
    flush()

    first_source_block = len(blocks)
    for b_idx in range(len(blocks) - 1, -1, -1):
        blk = blocks[b_idx]
        if blk["type"] == "quote" and not _is_callout_block(blk["lines"]):
            first_source_block = b_idx
        else:
            break

    if first_source_block == len(blocks):
        return page_lines, ""

    cut_line = blocks[first_source_block]["start"]
    source_lines = [
        line.strip()
        for blk in blocks[first_source_block:]
        for line in blk["lines"]
        if line.strip()
    ]
    return page_lines[:cut_line], "\n".join(source_lines)


def _collect_page_assets(raw_segments, asset_by_name):
    found = []
    for seg in raw_segments:
        text = str(seg or "")
        masked = mask_markdown_non_prose(text, mask_frontmatter=False)
        for match in IMAGE_RE.finditer(masked):
            orig = IMAGE_RE.fullmatch(text[match.start() : match.end()])
            target = orig if orig is not None else match
            raw_ref = target.group(2).strip()
            ref = raw_ref[1:-1] if raw_ref.startswith("<") and raw_ref.endswith(">") else raw_ref
            if re.match(r"^(?:https?:)?//", ref):
                continue
            aid = asset_by_name.get(Path(ref).name)
            if aid and aid not in found:
                found.append(aid)
    return found


def parse_bypage_doc(normalized_text, source_manifest, normalized_source_path):
    """Parse normalized by-page Markdown (doc: by-page) into page_content dict, or None."""
    meta, body = _parse_frontmatter(normalized_text)
    if not meta or meta.get("contract") != "planners-doc/2" or meta.get("doc") != "by-page":
        return None

    clean_body = _DOC_ANCHOR_RE.sub("", body)
    asset_by_name = {
        Path(a["normalized_path"]).name: a["asset_id"]
        for a in source_manifest.get("assets", [])
        if not a.get("external") and a.get("normalized_path")
    }

    raw_pages = []
    current_chapter = ""
    current_page = None
    open_fence = None  # (char, length)
    for line in clean_body.splitlines():
        if open_fence is not None:
            if current_page is not None:
                current_page["lines"].append(line)
            close_m = _FENCE_CLOSE_RE.match(line)
            if close_m and close_m.group(1)[0] == open_fence[0] and len(close_m.group(1)) >= open_fence[1]:
                open_fence = None
            continue
        fence_m = _FENCE_OPEN_RE.match(line)
        if fence_m and not (fence_m.group(1)[0] == "`" and "`" in fence_m.group(2)):
            open_fence = (fence_m.group(1)[0], len(fence_m.group(1)))
            if current_page is not None:
                current_page["lines"].append(line)
            continue
        hm = _HEADING_RE.match(line)
        if hm:
            level = len(hm.group(1))
            title = re.sub(r"[ \t]+#+[ \t]*$", "", (hm.group(2) or "")).strip()
            if level == 1:
                if current_page is not None:
                    raw_pages.append(current_page)
                    current_page = None
                current_chapter = title
                continue
            if level == 2:
                if current_page is not None:
                    raw_pages.append(current_page)
                current_page = {"chapter": current_chapter, "title": title, "lines": []}
                continue
        if current_page is not None:
            current_page["lines"].append(line)
    if current_page is not None:
        raw_pages.append(current_page)

    if not raw_pages:
        raise ValueError("by-page.md contains zero `##` pages")

    pages = []
    for idx, entry in enumerate(raw_pages, start=1):
        body_lines, sources_text = _split_trailing_sources(entry["lines"])
        sections = {"正文": [], "口播": [], "制作": []}
        active_sec = None
        sec_fence = None  # (char, length)
        for line in body_lines:
            if sec_fence is not None:
                if active_sec:
                    sections[active_sec].append(line)
                close_m = _FENCE_CLOSE_RE.match(line)
                if close_m and close_m.group(1)[0] == sec_fence[0] and len(close_m.group(1)) >= sec_fence[1]:
                    sec_fence = None
                continue
            fence_m = _FENCE_OPEN_RE.match(line)
            if fence_m and not (fence_m.group(1)[0] == "`" and "`" in fence_m.group(2)):
                sec_fence = (fence_m.group(1)[0], len(fence_m.group(1)))
                if active_sec:
                    sections[active_sec].append(line)
                continue
            hm = _HEADING_RE.match(line)
            if hm and len(hm.group(1)) == 3:
                name = re.sub(r"[ \t]+#+[ \t]*$", "", (hm.group(2) or "")).strip()
                active_sec = name if name in sections else None
            elif active_sec:
                sections[active_sec].append(line)

        content_text = "\n".join(sections["正文"]).strip()
        spoken_text = "\n".join(sections["口播"]).strip()
        prod_text = "\n".join(sections["制作"]).strip()
        source_assets = _collect_page_assets((content_text, prod_text), asset_by_name)
        if not content_text and not source_assets:
            raise ValueError(f"Page {idx} ({entry['title']}) has empty ### 正文 and no image assets")

        pages.append(
            {
                "page_key": f"p{idx:02d}",
                "mode": None,
                "chapter": entry["chapter"],
                "title": entry["title"],
                "content": content_text,
                "copy_confirmed": True,
                "notes": spoken_text,
                "production_notes": prod_text,
                "sources": sources_text,
                "source_assets": source_assets,
            }
        )

    return {
        "project": meta.get("project") or "",
        "source_path": normalized_source_path,
        "source_assets_path": SOURCE_ASSETS_REL,
        "pages": pages,
    }


def _is_governed_bypage_markdown(raw_text):
    meta, _body = _parse_frontmatter(raw_text)
    return bool(meta and meta.get("contract") == "planners-doc/2" and meta.get("doc") == "by-page")


def _format_validator_errors(errors, fallback=""):
    summary = "; ".join(
        f"[{e.get('code', 'error')}] {e.get('message', '')}".strip()
        for e in (errors or [])
    )
    return summary or fallback


def _run_node_validator(cli_path, args, label):
    proc = subprocess.run([node_binary(), str(cli_path), *args], capture_output=True, text=True)
    raw = (proc.stdout or "").strip()
    if proc.returncode not in (0, 1):
        detail = (proc.stderr or raw or f"exit {proc.returncode}").strip()
        raise ValueError(f"{label} failed to run: {detail}")
    try:
        receipt = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"{label} returned non-JSON output: {raw[:400]}") from exc
    if proc.returncode != 0 or not receipt.get("valid"):
        summary = _format_validator_errors(receipt.get("errors"), fallback=(proc.stderr or raw))
        raise ValueError(f"{label} rejected input: {summary}")
    return receipt


def validate_sibling_fact_audit(source_path, source_bytes, *, required=False):
    """Verify sibling fact-audit.json (fact-audit/2.0.0) via planners-fact-check gate."""
    audit_path = source_path.parent / "fact-audit.json"
    if not audit_path.is_file():
        if required:
            raise ValueError(
                f"Missing required sibling fact-audit.json alongside {source_path.name}; "
                "run planners-fact-check before initializing planners-board"
            )
        return {"present": False}

    gate_cli = module_script("planners-fact-check", "scripts/fact-check.mjs")
    gate_args = ["gate", str(audit_path)]
    try:
        pre_audit = json.loads(audit_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pre_audit = None
    if isinstance(pre_audit, dict):
        surf = pre_audit.get("surface")
        has_surf_path = isinstance(surf, dict) and bool(str(surf.get("path") or "").strip())
        sibling_surface = audit_path.parent / "surface.json"
        if not has_surf_path and sibling_surface.is_file():
            gate_args.extend(["--surface", str(sibling_surface)])
    _run_node_validator(gate_cli, gate_args, f"planners-fact-check ({audit_path.name})")

    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    if audit.get("contract_version") != "fact-audit/2.0.0":
        raise ValueError(
            f"Sibling fact-audit.json must use contract_version 'fact-audit/2.0.0' "
            f"(got {audit.get('contract_version')!r})"
        )
    expected_sha = sha256_bytes(source_bytes)
    if (audit.get("artifact") or {}).get("sha256") != expected_sha:
        raise ValueError(
            f"Sibling fact-audit.json does not bind current {source_path.name} (raw-byte sha256 mismatch); "
            "re-run planners-fact-check before initializing planners-board"
        )
    findings = audit.get("findings")
    orphan_notes = audit.get("orphan_notes")
    if not isinstance(findings, list) or not isinstance(orphan_notes, list):
        raise ValueError(
            "Sibling fact-audit.json must define array fields 'findings' and 'orphan_notes'"
        )
    blocking = [
        f"{f.get('id', '?')}:{f.get('verdict')}"
        for f in findings
        if isinstance(f, dict) and f.get("verdict") in ("confirmed", "no_source", "pending")
    ]
    if blocking:
        raise ValueError(
            f"Sibling fact-audit.json has blocking/unresolved verdicts ({', '.join(blocking)})"
        )
    return {
        "present": True,
        "path": str(audit_path),
        "sha256": sha256_file(audit_path),
        "checker": audit.get("checker"),
        "finding_count": len(findings),
        "orphan_note_count": len(orphan_notes),
    }


DEFAULT_STARTER_FONT = "'PingFang SC', 'Noto Sans SC', 'Helvetica Neue', sans-serif"


def _starter_svg(canvas, page):
    """Build a clean minimal starter working SVG for slides/<page_key>.svg without placeholder chrome."""
    w, h = canvas.width, canvas.height
    pad_x = min(80, max(24, w // 12))
    title = escape(page.get("title") or page["page_key"])
    body_lines = []
    raw_content = manuscript_text(page.get("content") or "").strip()
    if raw_content:
        for line in raw_content.splitlines():
            clean = line.strip()
            if clean:
                body_lines.append(clean)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        f'  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="{w}" height="{h}" fill="#FFFFFF"/>',
        f'  <text id="title" data-workbench-id="title" x="{pad_x}" y="110" font-family="{DEFAULT_STARTER_FONT}" font-size="44" font-weight="700" fill="#111827">{title}</text>',
    ]
    if body_lines:
        parts.append(
            f'  <text id="body" data-workbench-id="body" x="{pad_x}" y="190" font-family="{DEFAULT_STARTER_FONT}" font-size="24" fill="#374151">'
        )
        for idx, line in enumerate(body_lines):
            dy = "0" if idx == 0 else "36"
            parts.append(f'    <tspan x="{pad_x}" dy="{dy}">{escape(line)}</tspan>')
        parts.append("  </text>")
    parts.append("</svg>\n")
    return "\n".join(parts)


def _parse_page_content_json(src_path, fallback_title):
    """Parse a declarative pages.json / page_content.json manuscript verbatim."""
    try:
        raw = json.loads(src_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StoreError("invalid_source", f"Invalid JSON source {src_path}: {exc}", source=str(src_path)) from exc
    pages_raw = raw.get("pages") if isinstance(raw, dict) else None
    if not isinstance(pages_raw, list) or not pages_raw:
        raise StoreError(
            "invalid_source",
            f"JSON source must contain a non-empty 'pages' array: {src_path}",
            source=str(src_path),
        )

    pages = []
    for idx, entry in enumerate(pages_raw, start=1):
        if not isinstance(entry, dict) or not str(entry.get("title") or "").strip():
            raise StoreError(
                "invalid_source",
                f"Page entry #{idx} in {src_path} requires a non-empty 'title'",
                source=str(src_path),
                page_index=idx,
            )
        raw_assets = entry.get("source_assets")
        if raw_assets is None:
            source_assets = []
        elif not isinstance(raw_assets, list) or any(not isinstance(item, str) for item in raw_assets):
            raise StoreError(
                "invalid_source",
                f"Page entry #{idx} in {src_path} requires 'source_assets' to be an array of strings",
                source=str(src_path),
                page_index=idx,
            )
        else:
            source_assets = []
            for item in raw_assets:
                cleaned = item.strip()
                if cleaned and cleaned not in source_assets:
                    source_assets.append(cleaned)
        raw_mode = entry.get("mode")
        if raw_mode in (None, ""):
            page_mode = None
        elif raw_mode in ("讲", "读"):
            page_mode = raw_mode
        else:
            raise StoreError(
                "invalid_source",
                f"Page entry #{idx} in {src_path} has invalid 'mode': {raw_mode!r} (expected '讲' or '读')",
                source=str(src_path),
                page_index=idx,
            )
        page_obj = {
            "page_key": f"p{idx:02d}",
            "mode": page_mode,
            "chapter": str(entry.get("chapter") or ""),
            "title": str(entry["title"]).strip(),
            "content": str(entry.get("content") or ""),
            "copy_confirmed": bool(entry.get("copy_confirmed", False)),
            "notes": str(entry.get("notes") or ""),
            "source_assets": source_assets,
        }
        if entry.get("production_notes"):
            page_obj["production_notes"] = str(entry["production_notes"])
        if entry.get("sources"):
            page_obj["sources"] = str(entry["sources"])
        pages.append(page_obj)

    return {
        "project": str(raw.get("project") or fallback_title),
        "source_path": "_internal/source/source.json",
        "source_assets_path": SOURCE_ASSETS_REL,
        "pages": pages,
    }


def init_project(project_dir, *, source=None, title=None, width=1920, height=1080, copy_confirmed=False, mode=None):
    """Initialize a planners-board project from --source or --title with N >= 1 pages."""
    canvas = Canvas(width, height)
    if not source and not title:
        raise StoreError(
            "invalid_source",
            "Provide --source (governed by-page.md, declarative pages.json, or flat image folder) or --title",
            supported_inputs=list(_SUPPORTED_INPUTS),
        )
    if mode is not None and mode not in ("讲", "读"):
        raise ValueError("--mode must be '讲' or '读'")

    root = Path(project_dir).expanduser().resolve()
    if root.exists() and any(root.iterdir()):
        raise ValueError(f"Project directory is not empty; resume it instead of re-initializing: {root}")

    root.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{root.name}.init-", dir=str(root.parent)))
    try:
        for rel_dir in (
            VIEW,
            "_internal/source/assets",
            "_internal/uploads",
            "_internal/content",
            "_internal/store",
            "_internal/preview/pages",
        ):
            (staging / rel_dir).mkdir(parents=True, exist_ok=True)

        source_root = staging / "_internal" / "source"
        upstream_binding = None

        if source is not None:
            src_path = Path(source).expanduser().resolve()
            if src_path.is_dir():
                files = _folder_files(src_path)
                images = [p for p in files.values() if p.suffix.lower() in IMAGE_SUFFIXES]
                if not images:
                    raise ValueError(f"No supported image files found in folder: {src_path}")
                writer = AssetWriter(staging, source_root)
                for entry in images:
                    writer.add(entry.read_bytes(), entry.suffix, entry.name, "", "image_folder")
                manifest = _write_asset_manifest(
                    source_root,
                    writer,
                    source_type="image_folder",
                    original_source=str(src_path),
                    normalized_source="",
                )
                page_title = title or src_path.name
                page_content = {
                    "project": page_title,
                    "source_path": "",
                    "source_assets_path": SOURCE_ASSETS_REL,
                    "pages": [
                        {
                            "page_key": "p01",
                            "mode": None,
                            "chapter": "",
                            "title": page_title,
                            "content": "",
                            "copy_confirmed": False,
                            "notes": "",
                            "source_assets": [a["asset_id"] for a in manifest["assets"]],
                        }
                    ],
                }
                input_kind = "image-folder"
            elif src_path.is_file():
                writer = AssetWriter(staging, source_root)
                suffix = src_path.suffix.lower()
                if suffix == ".json":
                    page_content = _parse_page_content_json(src_path, title or src_path.stem)
                    raw_json_path = source_root / "source.json"
                    raw_json_path.write_text(src_path.read_text(encoding="utf-8"), encoding="utf-8")
                    _write_asset_manifest(
                        source_root,
                        writer,
                        source_type="page_content_json",
                        original_source=str(src_path),
                        normalized_source=raw_json_path.relative_to(staging).as_posix(),
                    )
                    input_kind = "page-content-json"
                elif suffix in {".md", ".markdown"}:
                    source_bytes = src_path.read_bytes()
                    raw_text = source_bytes.decode("utf-8")
                    if not _is_governed_bypage_markdown(raw_text):
                        raise StoreError(
                            "unsupported_source",
                            "Unstructured Markdown intake is retired (ADR-0010): only upstream governed by-page.md "
                            "(YAML frontmatter `contract: planners-doc/2` and `doc: by-page`) is accepted as Markdown. "
                            "Structure loose notes or briefs into a declarative pages.json and pass `--source <pages.json>`.",
                            source=str(src_path),
                            source_ext=suffix,
                            supported_inputs=list(_SUPPORTED_INPUTS),
                        )
                    audit_info = validate_sibling_fact_audit(src_path, source_bytes, required=True)
                    normalized = _normalize_markdown(src_path, writer)
                    normalized_path = source_root / "source.md"
                    normalized_path.write_text(normalized, encoding="utf-8")
                    source_manifest = _write_asset_manifest(
                        source_root,
                        writer,
                        source_type="markdown",
                        original_source=str(src_path),
                        normalized_source=normalized_path.relative_to(staging).as_posix(),
                    )
                    parsed_bypage = parse_bypage_doc(normalized, source_manifest, source_manifest["normalized_source"])
                    if parsed_bypage is None:
                        raise StoreError(
                            "invalid_upstream",
                            f"Upstream source must be a contract: planners-doc/2 by-page document: {src_path}",
                            source=str(src_path),
                        )
                    page_content = parsed_bypage
                    input_kind = "bypage-doc"
                    upstream_binding = {
                        "contract": "planners-doc/2",
                        "doc": "by-page",
                        "source_path": str(src_path),
                        "source_sha256": sha256_bytes(source_bytes),
                        "fact_audit": audit_info,
                    }
                elif suffix == ".docx":
                    raise StoreError(
                        "unsupported_source",
                        "Built-in .docx parsing is retired (ADR-0010). Invoke the /docx skill to unpack the Word "
                        "document and embedded media, then structure a declarative pages.json and pass "
                        "`--source <pages.json>`.",
                        source=str(src_path),
                        source_ext=suffix,
                        supported_inputs=list(_SUPPORTED_INPUTS),
                    )
                else:
                    raise StoreError(
                        "unsupported_source",
                        f"Unsupported source file '{src_path.name}'. Accepted inputs: governed upstream by-page.md "
                        "(contract: planners-doc/2), declarative pages.json, a flat image folder, or `--title` "
                        "(for Word documents, unpack via /docx first and structure pages.json).",
                        source=str(src_path),
                        source_ext=suffix,
                        supported_inputs=list(_SUPPORTED_INPUTS),
                    )
            else:
                raise StoreError("source_not_found", f"--source not found: {src_path}", source=str(src_path))
        else:
            writer = AssetWriter(staging, source_root)
            _write_asset_manifest(
                source_root,
                writer,
                source_type="quick_title",
                original_source="",
                normalized_source="",
            )
            page_content = {
                "project": title,
                "source_path": "",
                "source_assets_path": SOURCE_ASSETS_REL,
                "pages": [
                    {
                        "page_key": "p01",
                        "mode": None,
                        "chapter": "",
                        "title": title,
                        "content": "",
                        "copy_confirmed": False,
                        "notes": "",
                        "source_assets": [],
                    }
                ],
            }
            input_kind = "standalone"

        for page in page_content["pages"]:
            if copy_confirmed:
                page["copy_confirmed"] = True
            if mode is not None:
                page["mode"] = mode

        (staging / CONTENT_REL).write_text(
            json.dumps(page_content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        manifest_payload = {
            "version": "planners-board/1",
            "project": page_content.get("project") or "",
            "canvas": canvas.as_dict(),
            "input_kind": input_kind,
            "upstream": upstream_binding,
            "pages": [p["page_key"] for p in page_content["pages"]],
        }
        (staging / MANIFEST_REL).write_text(
            json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        for page in page_content["pages"]:
            svg_file = staging / VIEW / f"{page['page_key']}.svg"
            svg_file.write_text(_starter_svg(canvas, page), encoding="utf-8")

        if root.exists():
            root.rmdir()
        os.replace(staging, root)
        head = ensure_store(root)
        assert_written_artifact(root / MANIFEST_REL, "json")
        assert_written_artifact(root / CONTENT_REL, "json")
        assert_written_artifact(root / SOURCE_ASSETS_REL, "json")
        assert_written_artifact(root / "_internal" / "store" / "head.json", "json")
        for key in head["order"]:
            assert_written_artifact(root / VIEW / f"{key}.svg", "svg")
        return {
            "ok": True,
            "project": str(root),
            "canvas": canvas.as_dict(),
            "input_kind": input_kind,
            "order": head["order"],
            "pages": {k: v["revision"] for k, v in head["pages"].items()},
            "upstream": upstream_binding,
        }
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def sync_upstream(project_dir, *, source=None):
    """Re-validate revised upstream by-page.md (+ sibling fact-audit) and rebind baseline."""
    root = _require_project_root(project_dir)
    with locked(root) as base:
        head = initialize_store(root)
        manifest_path = root / MANIFEST_REL
        manifest = load_json(manifest_path, {}) or {}
        existing_upstream = manifest.get("upstream") or head.get("upstream") or {}
        raw_source = source or existing_upstream.get("source_path")
        if not raw_source:
            raise StoreError("missing_upstream", "Project has no bound upstream by-page.md; pass --source <by-page.md>")
        src_path = Path(raw_source).expanduser().resolve()
        if not src_path.is_file():
            raise StoreError("upstream_missing", f"Bound upstream file is missing: {src_path}", path=str(src_path))

        source_bytes = src_path.read_bytes()
        if not _is_governed_bypage_markdown(source_bytes.decode("utf-8", errors="replace")):
            raise StoreError(
                "invalid_upstream",
                f"Upstream source must be a contract: planners-doc/2 by-page document: {src_path}",
                path=str(src_path),
            )
        audit_info = validate_sibling_fact_audit(src_path, source_bytes, required=True)

        source_root = root / "_internal" / "source"
        source_root.mkdir(parents=True, exist_ok=True)
        existing_assets_doc = load_json(root / SOURCE_ASSETS_REL, {}) or {}
        writer = AssetWriter(root, source_root, seed_assets=existing_assets_doc.get("assets"))
        normalized = _normalize_markdown(src_path, writer)
        normalized_path = source_root / "source.md"
        normalized_rel = normalized_path.relative_to(root).as_posix()

        temp_manifest = {
            "schema": "planners-board.source-assets.v1",
            "source_type": "markdown",
            "original_source": str(src_path),
            "normalized_source": normalized_rel,
            "has_images": bool(writer.assets),
            "image_count": len(writer.assets),
            "assets": writer.assets,
        }
        parsed_bypage = parse_bypage_doc(normalized, temp_manifest, normalized_rel)
        if parsed_bypage is None:
            raise StoreError(
                "invalid_upstream",
                f"Upstream source must be a contract: planners-doc/2 by-page document: {src_path}",
            )

        atomic(normalized_path, normalized.encode("utf-8"))
        atomic(root / SOURCE_ASSETS_REL, encoded(temp_manifest))

        upstream_binding = {
            "contract": "planners-doc/2",
            "doc": "by-page",
            "source_path": str(src_path),
            "source_sha256": sha256_bytes(source_bytes),
            "fact_audit": audit_info,
        }

        canvas = project_frame(root)
        upstream_keys = [p["page_key"] for p in parsed_bypage["pages"]]
        upstream_key_set = set(upstream_keys)
        deleted_pages_map = head.get("deleted_pages")
        merged_pages = []
        for page in parsed_bypage["pages"]:
            key = page["page_key"]
            if isinstance(deleted_pages_map, dict):
                deleted_pages_map.pop(key, None)
            if key in head["pages"]:
                existing_input = head["pages"][key].get("input") or {}
                page_mode = existing_input.get("mode") if existing_input.get("mode") in ("讲", "读") else page.get("mode")
                extra_assets = [
                    aid
                    for aid in (existing_input.get("source_assets") or [])
                    if aid not in page["source_assets"]
                ]
                merged_input = {
                    **page,
                    "mode": page_mode,
                    "source_assets": list(page["source_assets"]) + extra_assets,
                }
                head["pages"][key]["title"] = page["title"]
                head["pages"][key]["input"] = merged_input
                head["pages"][key]["baseline_copy"] = {
                    "title": page["title"],
                    "content": page["content"],
                }
                head["pages"][key]["baseline_notes"] = page["notes"]
                head["pages"][key]["baseline_assets"] = list(page["source_assets"])
                merged_pages.append(merged_input)
            else:
                svg_file = root / VIEW / f"{key}.svg"
                if not svg_file.is_file():
                    atomic(svg_file, _starter_svg(canvas, page).encode("utf-8"))
                record = create_revision(
                    root,
                    key,
                    svg_file.read_text(encoding="utf-8"),
                    svg_file.parent,
                    page.get("notes", ""),
                    {"edits": {}, "deleted": {}},
                    {},
                    "import",
                    origin=str(svg_file),
                )
                expected = view_bytes(root, record["revision"])
                atomic(svg_file, expected)
                head["pages"][key] = {
                    "revision": record["revision"],
                    "baseline_revision": record["revision"],
                    "previous_view_sha256": sha256_bytes(expected),
                    "title": page["title"],
                    "input": copy.deepcopy(page),
                    "baseline_copy": {"title": page["title"], "content": page["content"]},
                    "baseline_notes": page["notes"],
                    "baseline_assets": list(page["source_assets"]),
                }
                if key not in head["order"]:
                    head["order"].append(key)
                merged_pages.append(copy.deepcopy(page))

        removed_pages = [k for k in head["order"] if k not in upstream_key_set]
        for k in list(head["pages"].keys()):
            if k not in upstream_key_set and k not in removed_pages:
                removed_pages.append(k)
        for key in removed_pages:
            removed_entry = head["pages"].pop(key, None)
            if removed_entry is not None:
                head.setdefault("deleted_pages", {})[key] = {
                    **copy.deepcopy(removed_entry),
                    "deleted_at": store_now(),
                    "deleted_by": "sync_upstream",
                }
            if key in head["order"]:
                head["order"].remove(key)
            for task in (head.get("tasks") or {}).values():
                if isinstance(task, dict) and task.get("status") == "pending" and key in (task.get("pages") or {}):
                    task.setdefault("removed_pages", {})[key] = task["pages"].pop(key)
                    if not task["pages"]:
                        task["status"] = "cancelled"
            for rel_dir, suffix in ((VIEW, ".svg"), (PNG, ".png")):
                stale_file = root / rel_dir / f"{key}{suffix}"
                if stale_file.is_file():
                    stale_file.unlink()

        content_doc = load_json(root / CONTENT_REL, {}) or {}
        by_merged = {p["page_key"]: p for p in merged_pages}
        final_content_pages = [by_merged[k] for k in head["order"] if k in by_merged]
        available_ids = {a.get("asset_id") for a in writer.assets if isinstance(a, dict) and a.get("asset_id")}
        used_ids = {aid for p in final_content_pages for aid in (p.get("source_assets") or [])}
        unused = dict(content_doc.get("unused_assets") or {})
        for aid in sorted(used_ids):
            unused.pop(aid, None)
        for aid in sorted(available_ids - used_ids):
            unused.setdefault(aid, "Page removed during sync-upstream; source asset retained.")
        content_doc.update(
            {
                "project": parsed_bypage.get("project") or content_doc.get("project") or "",
                "source_path": normalized_rel,
                "source_assets_path": SOURCE_ASSETS_REL,
                "pages": final_content_pages,
            }
        )
        if unused:
            content_doc["unused_assets"] = unused
        else:
            content_doc.pop("unused_assets", None)
        atomic(root / CONTENT_REL, encoded(content_doc))

        head["upstream"] = copy.deepcopy(upstream_binding)
        head["input_kind"] = "bypage-doc"
        _refresh_head_copy_confirmed(head)
        head["updated_at"] = store_now()
        atomic(base / "head.json", encoded(head))

        manifest["upstream"] = copy.deepcopy(upstream_binding)
        manifest["input_kind"] = "bypage-doc"
        manifest["project"] = parsed_bypage.get("project") or manifest.get("project") or ""
        manifest["pages"] = list(head["order"])
        manifest.setdefault("version", "planners-board/1")
        manifest.setdefault("canvas", canvas.as_dict())
        atomic(manifest_path, encoded(manifest))

        return {
            "ok": True,
            "project": str(root),
            "synced_pages": upstream_keys,
            "removed_pages": removed_pages,
            "order": list(head["order"]),
            "upstream": upstream_binding,
        }
