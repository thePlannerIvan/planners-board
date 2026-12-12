"""Unified N >= 1 intake for planners-board (Markdown, by-page.md, image folder, or --title)."""
import copy
from html import escape
import json
import mimetypes
import os
from pathlib import Path
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import zipfile
from xml.etree import ElementTree as ET

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from board_store import (
    CONTENT_REL,
    MANIFEST_REL,
    SOURCE_ASSETS_REL,
    StoreError,
    VIEW,
    _refresh_head_copy_confirmed,
    _require_project_root,
    atomic,
    create_revision,
    digest as store_digest,
    encoded,
    ensure as ensure_store,
    initialize as initialize_store,
    load as load_json,
    locked,
    now as store_now,
    view_bytes,
)
from lib.canvas_frame import Canvas, project_frame
from lib.common import assert_written_artifact, image_dimensions, node_binary, sha256_bytes, sha256_file
from lib.doc_assets import (
    default_manifest_path,
    is_relative_asset_path,
    mask_markdown_non_prose,
    real_path_inside,
    resolve_inside,
    validate_doc_assets_manifest,
)
from lib.planners_modules import module_script, resolve_module

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PR_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
IMAGE_RE = re.compile(r"!\[([^\]]*)\]\((<[^>]+>|[^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
IMAGE_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".svg", ".avif", ".heic", ".heif",
}
_DOC_ANCHOR_RE = re.compile(r"\n?<!--\s*b:[A-Za-z0-9_.-]+\s*-->[ \t]*")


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
        if not candidate.is_file():
            raise ValueError(f"Markdown image is missing: {ref}")
        if not real_path_inside(source, candidate):
            raise ValueError(f"Markdown image path escapes source directory: {ref}")
        asset = writer.add(candidate.read_bytes(), candidate.suffix, ref, alt, "markdown")
        normalized = Path(asset["normalized_path"])
        rel = os.path.relpath(writer.project_root / normalized, writer.output_root).replace(os.sep, "/")
        return f"![{alt}]({rel})"

    return _replace_markdown_images(text, replace, mask_frontmatter=True)


def _resolve_docx_package_member(target, target_mode=""):
    if not target or str(target_mode or "").strip().lower() == "external":
        return None
    clean = str(target).replace("\\", "/").strip()
    if not clean:
        return None
    if clean.startswith("/"):
        member = posixpath.normpath(clean.lstrip("/"))
    else:
        member = posixpath.normpath(posixpath.join("word", clean))
    if member in ("", ".", "..") or member.startswith("../"):
        return None
    return member


def _find_docx_blip_alt(paragraph, blip_node, parent_map):
    cur = parent_map.get(blip_node)
    while cur is not None:
        doc_pr = cur.find(f"./{{{WP_NS}}}docPr")
        if doc_pr is None and cur.tag != f"{{{W_NS}}}p":
            doc_pr = cur.find(f".//{{{WP_NS}}}docPr")
        if doc_pr is not None:
            return doc_pr.attrib.get("descr") or doc_pr.attrib.get("name") or ""
        if cur is paragraph:
            break
        cur = parent_map.get(cur)
    fallback = paragraph.find(f".//{{{WP_NS}}}docPr")
    return (fallback.attrib.get("descr") or fallback.attrib.get("name") or "") if fallback is not None else ""


def _normalize_docx(source, writer):
    lines = []
    with zipfile.ZipFile(source) as archive:
        archive_names = set(archive.namelist())
        rels_root = ET.fromstring(archive.read("word/_rels/document.xml.rels"))
        rels = {
            rel.attrib.get("Id"): (rel.attrib.get("Target", ""), rel.attrib.get("TargetMode", ""))
            for rel in rels_root.findall(f"{{{PR_NS}}}Relationship")
        }
        document = ET.fromstring(archive.read("word/document.xml"))
        body = document.find(f"{{{W_NS}}}body")
        if body is None:
            raise ValueError("DOCX has no document body")
        for paragraph in body.iterfind(f".//{{{W_NS}}}p"):
            style = paragraph.find(f"./{{{W_NS}}}pPr/{{{W_NS}}}pStyle")
            style_name = style.attrib.get(f"{{{W_NS}}}val", "") if style is not None else ""
            parent_map = {child: parent for parent in paragraph.iter() for child in parent}
            pieces = []
            for node in paragraph.iter():
                if node.tag == f"{{{W_NS}}}t" and node.text:
                    pieces.append(node.text)
                elif node.tag == f"{{{A_NS}}}blip":
                    rid = node.attrib.get(f"{{{R_NS}}}embed")
                    target, target_mode = rels.get(rid, ("", ""))
                    member = _resolve_docx_package_member(target, target_mode)
                    if not member or member not in archive_names:
                        continue
                    data = archive.read(member)
                    alt = _find_docx_blip_alt(paragraph, node, parent_map)
                    asset = writer.add(data, Path(member).suffix, target, alt, "docx")
                    normalized = Path(asset["normalized_path"])
                    rel = os.path.relpath(writer.project_root / normalized, writer.output_root).replace(os.sep, "/")
                    pieces.append(f"\n\n![{alt}]({rel})\n\n")
            content = "".join(pieces).strip()
            if not content:
                continue
            heading = re.match(r"Heading\s*([1-6])", style_name, re.I)
            if heading:
                content = f"{'#' * int(heading.group(1))} {content}"
            elif style_name.lower() == "title":
                content = f"# {content}"
            lines.append(content)
    return "\n\n".join(lines).strip() + "\n"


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
    text = raw_text.replace("\r\n", "\n")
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


def _split_trailing_sources(page_lines):
    end = len(page_lines)
    while end > 0 and not page_lines[end - 1].strip():
        end -= 1
    first_quote = end
    idx = end - 1
    saw_quote = False
    while idx >= 0:
        line = page_lines[idx]
        if line.lstrip().startswith(">"):
            saw_quote = True
            first_quote = idx
            idx -= 1
        elif not line.strip() and saw_quote:
            idx -= 1
        else:
            break
    if not saw_quote:
        return page_lines, ""
    sources = "\n".join(line.strip() for line in page_lines[first_quote:end] if line.strip())
    return page_lines[:first_quote], sources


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
    for line in clean_body.splitlines():
        if line.startswith("# ") and not line.startswith("##"):
            current_chapter = line[2:].strip()
        elif line.startswith("## ") and not line.startswith("###"):
            if current_page is not None:
                raw_pages.append(current_page)
            current_page = {"chapter": current_chapter, "title": line[3:].strip(), "lines": []}
        elif current_page is not None:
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
        for line in body_lines:
            if line.startswith("### "):
                name = line[4:].strip()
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
                "mode": "读",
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


def _parse_plain_markdown(normalized_text, source_manifest, normalized_source_path, fallback_title):
    """Parse plain single-page or multi-section Markdown into N >= 1 pages."""
    _meta, body = _parse_frontmatter(normalized_text)
    asset_by_name = {
        Path(a["normalized_path"]).name: a["asset_id"]
        for a in source_manifest.get("assets", [])
        if not a.get("external") and a.get("normalized_path")
    }

    sections = []
    doc_title = ""
    current = None
    preamble = []
    for line in body.splitlines():
        if line.startswith("# ") and not line.startswith("##"):
            if not doc_title:
                doc_title = line[2:].strip()
        elif line.startswith("## ") and not line.startswith("###"):
            if current is not None:
                sections.append(current)
            current = {"title": line[3:].strip(), "lines": []}
        else:
            if current is not None:
                current["lines"].append(line)
            else:
                preamble.append(line)
    if current is not None:
        sections.append(current)

    if len(sections) >= 2:
        pages = []
        for idx, sec in enumerate(sections, start=1):
            content_text = "\n".join(sec["lines"]).strip()
            pages.append(
                {
                    "page_key": f"p{idx:02d}",
                    "mode": "读",
                    "chapter": doc_title,
                    "title": sec["title"],
                    "content": content_text,
                    "copy_confirmed": False,
                    "notes": "",
                    "source_assets": _collect_page_assets((content_text,), asset_by_name),
                }
            )
    else:
        title = (sections[0]["title"] if sections else doc_title) or fallback_title
        all_lines = (sections[0]["lines"] if sections else preamble)
        content_text = "\n".join(all_lines).strip()
        pages = [
            {
                "page_key": "p01",
                "mode": "读",
                "chapter": doc_title,
                "title": title,
                "content": content_text,
                "copy_confirmed": False,
                "notes": "",
                "source_assets": _collect_page_assets((content_text,), asset_by_name),
            }
        ]

    return {
        "project": doc_title or fallback_title,
        "source_path": normalized_source_path,
        "source_assets_path": SOURCE_ASSETS_REL,
        "pages": pages,
    }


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
    """Verify sibling fact-audit.json (fact-audit/1.1.0) via planners-fact-check gate."""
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
    if audit.get("contract_version") != "fact-audit/1.1.0":
        raise ValueError(
            f"Sibling fact-audit.json must use contract_version 'fact-audit/1.1.0' "
            f"(got {audit.get('contract_version')!r})"
        )
    expected_sha = sha256_bytes(source_bytes)
    if (audit.get("artifact") or {}).get("sha256") != expected_sha:
        raise ValueError(
            f"Sibling fact-audit.json does not bind current {source_path.name} (raw-byte sha256 mismatch); "
            "re-run planners-fact-check before initializing planners-board"
        )
    blocking = [
        f"{s.get('id', '?')}:{s.get('verdict')}"
        for s in (audit.get("suspects") or [])
        if s.get("verdict") in ("confirmed", "no_source", "pending")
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
        "suspect_count": len(audit.get("suspects") or []),
    }


def validate_sibling_assets_manifest(source_path, *, required=False):
    """Verify sibling <doc>.assets.json (doc-assets/1) alongside by-page.md."""
    manifest_path = default_manifest_path(source_path)
    if not manifest_path.is_file():
        if required:
            raise ValueError(
                f"Missing required sibling {manifest_path.name} alongside {source_path.name}"
            )
        return {"present": False}

    try:
        resolve_module("planners-note")
        has_note = True
    except ValueError:
        has_note = False

    label = f"doc-assets/1 ({manifest_path.name})"
    if has_note:
        assets_cli = module_script("planners-note", "scripts/planners-note.mjs")
        _run_node_validator(
            assets_cli,
            ["validate-assets", str(source_path), "--manifest", str(manifest_path)],
            label,
        )
    else:
        receipt = validate_doc_assets_manifest(source_path, manifest_path)
        if not receipt.get("valid"):
            summary = _format_validator_errors(receipt.get("errors"))
            raise ValueError(f"{label} rejected input: {summary}")
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    return {
        "present": True,
        "path": str(manifest_path),
        "sha256": sha256_file(manifest_path),
        "asset_count": len(manifest_data.get("assets") or []),
    }


def _starter_svg(canvas, page, total_pages, page_index):
    """Build a valid starter working SVG for slides/<page_key>.svg."""
    w, h = canvas.width, canvas.height
    title = escape(page.get("title") or page["page_key"])
    body_lines = []
    raw_content = _replace_markdown_images(page.get("content") or "", lambda _m: "", mask_frontmatter=False).strip()
    if raw_content:
        for line in raw_content.splitlines():
            clean = line.strip()
            if clean:
                body_lines.append(clean)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        f'  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="{w}" height="{h}" fill="#FFFFFF"/>',
        f'  <text id="title" data-workbench-id="title" x="80" y="110" font-size="44" font-weight="700" fill="#111827">{title}</text>',
    ]
    if body_lines:
        y0 = 190
        parts.append('  <text id="body" data-workbench-id="body" x="80" y="190" font-size="24" fill="#374151">')
        for idx, line in enumerate(body_lines):
            dy = "0" if idx == 0 else "36"
            parts.append(f'    <tspan x="80" dy="{dy}">{escape(line)}</tspan>')
        parts.append("  </text>")
    parts.append(
        f'  <text id="page_num" data-workbench-id="page_num" data-role="chrome" x="{w - 80}" y="{h - 40}" '
        f'text-anchor="end" font-size="16" fill="#9CA3AF">{page_index:02d} / {total_pages:02d}</text>'
    )
    parts.append("</svg>\n")
    return "\n".join(parts)


def _parse_page_content_json(src_path, fallback_title):
    """Parse an existing page_content.json manuscript into normalized planners-board pages."""
    raw = json.loads(src_path.read_text(encoding="utf-8"))
    pages_raw = raw.get("pages") if isinstance(raw, dict) else None
    if not isinstance(pages_raw, list) or not pages_raw:
        raise ValueError(f"JSON source must contain a non-empty 'pages' array: {src_path}")

    pages = []
    for idx, entry in enumerate(pages_raw, start=1):
        if not isinstance(entry, dict) or not str(entry.get("title") or "").strip():
            raise ValueError(f"Page entry #{idx} in {src_path} requires a non-empty 'title'")
        page_mode = "讲" if entry.get("mode") == "讲" else "读"
        lines = str(entry.get("content") or "").splitlines()
        if lines and re.fullmatch(r"0?\d+\s*/\s*0?\d+", lines[-1].strip()):
            lines = lines[:-1]
        clean_content = "\n".join(lines).strip()
        pages.append(
            {
                "page_key": f"p{idx:02d}",
                "mode": page_mode,
                "chapter": str(entry.get("chapter") or ""),
                "title": str(entry["title"]).strip(),
                "content": clean_content,
                "copy_confirmed": bool(entry.get("copy_confirmed", False)),
                "notes": str(entry.get("notes") or ""),
                "source_assets": [],
            }
        )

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
        raise ValueError("Provide --source (Markdown, by-page.md, page_content.json, DOCX, or image folder) or --title")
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
                            "mode": "读",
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
                else:
                    if suffix in {".md", ".markdown"}:
                        normalized = _normalize_markdown(src_path, writer)
                        source_type = "markdown"
                    elif suffix == ".docx":
                        normalized = _normalize_docx(src_path, writer)
                        source_type = "docx"
                    else:
                        raise ValueError("Source must be Markdown (.md/.markdown), page_content.json (.json), DOCX (.docx), or an image folder.")
                    normalized_path = source_root / "source.md"
                    normalized_path.write_text(normalized, encoding="utf-8")
                    source_manifest = _write_asset_manifest(
                        source_root,
                        writer,
                        source_type=source_type,
                        original_source=str(src_path),
                        normalized_source=normalized_path.relative_to(staging).as_posix(),
                    )
                    parsed_bypage = parse_bypage_doc(normalized, source_manifest, source_manifest["normalized_source"])
                    if parsed_bypage is not None:
                        source_bytes = src_path.read_bytes()
                        audit_info = validate_sibling_fact_audit(src_path, source_bytes, required=True)
                        assets_info = validate_sibling_assets_manifest(src_path, required=True)
                        page_content = parsed_bypage
                        input_kind = "bypage-doc"
                        upstream_binding = {
                            "contract": "planners-doc/2",
                            "doc": "by-page",
                            "source_path": str(src_path),
                            "source_sha256": sha256_bytes(source_bytes),
                            "fact_audit": audit_info,
                            "assets_manifest": assets_info,
                        }
                    else:
                        page_content = _parse_plain_markdown(
                            normalized,
                            source_manifest,
                            source_manifest["normalized_source"],
                            title or src_path.stem,
                        )
                        input_kind = "markdown"
            else:
                raise ValueError(f"--source not found: {src_path}")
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
                        "mode": "读",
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

        total = len(page_content["pages"])
        for idx, page in enumerate(page_content["pages"], start=1):
            svg_file = staging / VIEW / f"{page['page_key']}.svg"
            svg_file.write_text(_starter_svg(canvas, page, total, idx), encoding="utf-8")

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
    """Re-validate revised upstream by-page.md (+ sibling fact-audit & assets manifest) and rebind baseline."""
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
        audit_info = validate_sibling_fact_audit(src_path, source_bytes, required=True)
        assets_info = validate_sibling_assets_manifest(src_path, required=True)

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
            "assets_manifest": assets_info,
        }

        canvas = project_frame(root)
        total = len(parsed_bypage["pages"])
        merged_pages = []
        for idx, page in enumerate(parsed_bypage["pages"], start=1):
            key = page["page_key"]
            if key in head["pages"]:
                existing_input = head["pages"][key].get("input") or {}
                page_mode = existing_input.get("mode") if existing_input.get("mode") in ("讲", "读") else page["mode"]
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
                    atomic(svg_file, _starter_svg(canvas, page, total, idx).encode("utf-8"))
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
                    "previous_view_sha256": store_digest(expected),
                    "title": page["title"],
                    "input": copy.deepcopy(page),
                    "baseline_copy": {"title": page["title"], "content": page["content"]},
                    "baseline_notes": page["notes"],
                    "baseline_assets": list(page["source_assets"]),
                }
                if key not in head["order"]:
                    head["order"].append(key)
                merged_pages.append(copy.deepcopy(page))

        content_doc = load_json(root / CONTENT_REL, {}) or {}
        by_merged = {p["page_key"]: p for p in merged_pages}
        final_content_pages = []
        for k in head["order"]:
            if k in by_merged:
                final_content_pages.append(by_merged[k])
            elif k in head["pages"]:
                final_content_pages.append(copy.deepcopy(head["pages"][k].get("input") or {"page_key": k}))
        content_doc.update(
            {
                "project": parsed_bypage.get("project") or content_doc.get("project") or "",
                "source_path": normalized_rel,
                "source_assets_path": SOURCE_ASSETS_REL,
                "pages": final_content_pages,
            }
        )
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
            "synced_pages": [p["page_key"] for p in parsed_bypage["pages"]],
            "upstream": upstream_binding,
        }
