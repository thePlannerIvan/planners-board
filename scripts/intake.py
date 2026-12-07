"""Unified N >= 1 intake for planners-board (Markdown, by-page.md, image folder, or --title)."""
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
import zipfile
from xml.etree import ElementTree as ET

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from board_store import CONTENT_REL, MANIFEST_REL, SOURCE_ASSETS_REL, VIEW, ensure as ensure_store
from lib.canvas_frame import Canvas
from lib.common import image_dimensions, node_binary, sha256_bytes, sha256_file
from lib.doc_assets import default_manifest_path, validate_doc_assets_manifest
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

    def __init__(self, project_root, output_root):
        self.project_root = Path(project_root)
        self.output_root = Path(output_root)
        self.asset_dir = self.output_root / "assets"
        self.asset_dir.mkdir(parents=True, exist_ok=True)
        self.assets = []
        self.by_sha = {}

    def add(self, data, suffix, original_ref, alt="", source_kind="markdown", external=False):
        digest = sha256_bytes(data)
        if digest in self.by_sha:
            asset = self.by_sha[digest]
            asset.setdefault("occurrences", []).append({"original_ref": original_ref, "alt": alt})
            return asset
        suffix = suffix.lower() if suffix else ".bin"
        if suffix == ".jpeg":
            suffix = ".jpg"
        asset_id = f"asset_{len(self.assets) + 1:03d}"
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
        asset_id = f"asset_{len(self.assets) + 1:03d}"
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


def _normalize_markdown(source, writer):
    text = source.read_text(encoding="utf-8")

    def replace(match):
        alt = match.group(1).strip()
        raw_ref = match.group(2).strip()
        ref = raw_ref[1:-1] if raw_ref.startswith("<") and raw_ref.endswith(">") else raw_ref
        if re.match(r"^(?:https?:)?//", ref):
            writer.add_external(ref, alt)
            return match.group(0)
        candidate = Path(ref).expanduser()
        if not candidate.is_absolute():
            candidate = (source.parent / candidate).resolve()
        if not candidate.is_file():
            raise ValueError(f"Markdown image is missing: {ref}")
        asset = writer.add(candidate.read_bytes(), candidate.suffix, ref, alt, "markdown")
        normalized = Path(asset["normalized_path"])
        rel = os.path.relpath(writer.project_root / normalized, writer.output_root).replace(os.sep, "/")
        return f"![{alt}]({rel})"

    return IMAGE_RE.sub(replace, text)


def _normalize_docx(source, writer):
    lines = []
    with zipfile.ZipFile(source) as archive:
        rels_root = ET.fromstring(archive.read("word/_rels/document.xml.rels"))
        rels = {
            rel.attrib.get("Id"): rel.attrib.get("Target")
            for rel in rels_root.findall(f"{{{PR_NS}}}Relationship")
        }
        document = ET.fromstring(archive.read("word/document.xml"))
        body = document.find(f"{{{W_NS}}}body")
        if body is None:
            raise ValueError("DOCX has no document body")
        for paragraph in body.iterfind(f".//{{{W_NS}}}p"):
            style = paragraph.find(f"./{{{W_NS}}}pPr/{{{W_NS}}}pStyle")
            style_name = style.attrib.get(f"{{{W_NS}}}val", "") if style is not None else ""
            pieces = []
            for node in paragraph.iter():
                if node.tag == f"{{{W_NS}}}t" and node.text:
                    pieces.append(node.text)
                elif node.tag == f"{{{A_NS}}}blip":
                    rid = node.attrib.get(f"{{{R_NS}}}embed")
                    target = rels.get(rid, "")
                    member = f"word/{target}".replace("word/../", "")
                    if not target or member not in archive.namelist():
                        continue
                    data = archive.read(member)
                    doc_pr = paragraph.find(f".//{{{WP_NS}}}docPr")
                    alt = (doc_pr.attrib.get("descr") or doc_pr.attrib.get("name") or "") if doc_pr is not None else ""
                    asset = writer.add(data, Path(target).suffix, target, alt, "docx")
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
        for match in IMAGE_RE.finditer(seg):
            raw_ref = match.group(2).strip()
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
    raw_content = re.sub(r"!\[[^\]]*\]\([^\n]*?\)", "", page.get("content") or "").strip()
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
