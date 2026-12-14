#!/usr/bin/env python3
"""On-demand frozen-snapshot PPTX & Chromium vector PDF exporter for planners-board."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile
import uuid

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from board_store import (  # noqa: E402
    StoreError,
    atomic,
    commit as store_commit,
    encoded,
    ensure as store_ensure,
    snapshot as board_snapshot,
)
from check_svg import DEFAULT_MODE, validate_file  # noqa: E402
from lib.canvas_frame import frame_from_manifest  # noqa: E402
from lib.common import assert_written_artifact, atomic_copy, fingerprint_files, sha256_bytes, sha256_file  # noqa: E402
from lib.svg_inline_view import inline_svg_document  # noqa: E402
from lib.svg_to_ppt import convert_svgs_to_pptx  # noqa: E402

OUTPUT_REL = "_internal/06_board_output"
_PPTX_CONVERTER_FILES = (
    "lib/svg_to_ppt.py",
    "lib/css_color.py",
    "lib/svg_geometry.py",
    "lib/svg_style_inline.py",
    "lib/svg_inline_view.py",
    "lib/canvas_frame.py",
    "lib/common.py",
)


def pptx_converter_fingerprint(scripts_dir=SCRIPTS_DIR):
    """Hash PPTX converter and its shared libraries for export cache invalidation."""
    return fingerprint_files(scripts_dir, _PPTX_CONVERTER_FILES)


def _converter_tag(scripts_dir=SCRIPTS_DIR):
    return "lib/svg_to_ppt.py:sha256:" + pptx_converter_fingerprint(scripts_dir)


@contextmanager
def _export_lock(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".export.lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _copy_atomic_alias(source_path, dest_path, suffix):
    atomic_copy(source_path, dest_path, prefix=".final_deck-", suffix=suffix)


def load_snapshot(root, snapshot_path):
    """Load and cryptographically verify an immutable board snapshot without falling back to live slides."""
    raw = Path(snapshot_path).expanduser()
    if not raw.is_absolute():
        candidate = (Path.cwd() / raw).resolve()
        if not candidate.exists():
            candidate = (Path(root) / raw).resolve()
    else:
        candidate = raw.resolve()

    snap_file = (candidate / "snapshot.json") if candidate.is_dir() else candidate
    if not snap_file.is_file():
        raise StoreError("invalid_snapshot", f"Snapshot not found: {snapshot_path}", path=str(snapshot_path))

    snap_dir = snap_file.parent
    sha_file = snap_dir / "snapshot.sha256"
    try:
        raw_bytes = snap_file.read_bytes()
        snap = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StoreError("invalid_snapshot", f"Unreadable snapshot JSON: {snap_file}") from exc

    if not isinstance(snap, dict) or snap.get("version") != "planners-board-snapshot/1":
        raise StoreError("invalid_snapshot", f"Unsupported snapshot format: {snap_file}")
    if not sha_file.is_file() or sha_file.read_text(encoding="utf-8").strip() != sha256_bytes(raw_bytes):
        raise StoreError("invalid_snapshot", f"Snapshot integrity check failed: {snap_file}")

    order = snap.get("order")
    pages = snap.get("pages")
    if not isinstance(order, list) or not order or not isinstance(pages, list):
        raise StoreError("invalid_snapshot", f"Snapshot has no pages: {snap_file}")

    page_map = {p.get("page_key"): p for p in pages if isinstance(p, dict) and p.get("page_key")}
    for key in order:
        entry = page_map.get(key)
        if not entry or not entry.get("svg"):
            raise StoreError("invalid_snapshot", f"Snapshot missing page '{key}'", page_key=key)
        svg_file = (snap_dir / entry["svg"]).resolve()
        if snap_dir.resolve() not in svg_file.parents or not svg_file.is_file():
            raise StoreError("invalid_snapshot", f"Snapshot SVG missing for '{key}'", page_key=key)
        if entry.get("svg_sha256") and sha256_file(svg_file) != entry["svg_sha256"]:
            raise StoreError("invalid_snapshot", f"Snapshot SVG checksum mismatch for '{key}'", page_key=key)

    return {**snap, "root": str(snap_dir), "path": str(snap_file), "ok": True}


def _validate_snapshot_svgs(frozen):
    canvas = frame_from_manifest({"canvas": frozen.get("canvas")})
    frozen_pages = {p["page_key"]: p for p in frozen["pages"]}
    blocked = []
    for key in frozen["order"]:
        entry = frozen_pages[key]
        svg_path = Path(frozen["root"]) / entry["svg"]
        page_mode = (entry.get("input") or {}).get("mode") or DEFAULT_MODE
        report = validate_file(svg_path, page_mode=page_mode, frame=canvas)
        if report["summary"]["errors"] > 0:
            blocked.append({
                "page_key": key,
                "errors": [i for i in report["issues"] if i["severity"] == "error"],
            })
    if blocked:
        raise StoreError(
            "validation_failed",
            "Export blocked by SVG layout gate errors",
            pages=blocked,
        )
    return canvas


def build_pdf_html(frozen, canvas):
    """Build exact-pixel-dimension HTML document with expanded inline SVGs for Chromium PDF printing."""
    w, h = canvas.width, canvas.height
    frozen_pages = {p["page_key"]: p for p in frozen["pages"]}
    sections = []
    for idx, key in enumerate(frozen["order"], 1):
        svg_path = Path(frozen["root"]) / frozen_pages[key]["svg"]
        raw_svg = svg_path.read_text(encoding="utf-8-sig")
        inlined = inline_svg_document(
            raw_svg,
            svg_path,
            frozen["root"],
            id_prefix=f"pdfsvg_{idx}_",
            image_mode="file_uri",
            fallback_size=(w, h),
            set_review_attrs=False,
            set_explicit_size=True,
        )
        sections.append(f'<section class="slide">{inlined}</section>')
    return (
        "<!doctype html><html><head><meta charset='utf-8'><style>"
        f"@page {{ size: {w}px {h}px; margin: 0; }}"
        "* { box-sizing: border-box; }"
        "html, body { margin: 0; padding: 0; background: transparent; }"
        f".slide {{ width: {w}px; height: {h}px; margin: 0; padding: 0; overflow: hidden; "
        "break-after: page; page-break-after: always; }"
        ".slide:last-child { break-after: auto; page-break-after: auto; }"
        f".slide svg {{ display: block; width: {w}px; height: {h}px; }}"
        "</style></head><body>" + "".join(sections) + "</body></html>"
    )


def _export_pdf_file(frozen, canvas, draft_pdf, expected_pages):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is required for Chromium PDF export (install playwright + chromium)."
        ) from exc

    html = build_pdf_html(frozen, canvas)
    with tempfile.TemporaryDirectory(prefix="pb-pdf-") as tmpdir:
        html_path = Path(tmpdir) / "deck.html"
        html_path.write_text(html, encoding="utf-8")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(html_path.resolve().as_uri(), wait_until="load")
                page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
                page.wait_for_timeout(150)
                page.pdf(
                    path=str(draft_pdf),
                    print_background=True,
                    prefer_css_page_size=True,
                    margin={"top": "0", "right": "0", "bottom": "0", "left": "0"},
                )
            finally:
                browser.close()

    assert_written_artifact(draft_pdf, "pdf")

    try:
        import fitz
    except ImportError:
        fitz = None
    if fitz is not None:
        with fitz.open(draft_pdf) as doc:
            if doc.page_count != expected_pages:
                raise ValueError(f"PDF page count {doc.page_count} != expected {expected_pages}")


def _validate_existing_export(job, rec, frozen):
    if rec.get("snapshot_sha256") != sha256_file(frozen["path"]):
        raise StoreError("damaged_export", "Recorded export snapshot hash mismatch; preserve and create a new snapshot")
    has_pptx = bool(rec.get("output_path") or rec.get("pptx_sha256"))
    has_pdf = bool(rec.get("pdf_output_path") or rec.get("pdf_sha256"))
    if not has_pptx and not has_pdf:
        raise StoreError("damaged_export", "Recorded export has no outputs")
    if has_pptx:
        pptx_target = job / "final_deck.pptx"
        if not pptx_target.is_file() or rec.get("pptx_sha256") != sha256_file(pptx_target):
            raise StoreError("damaged_export", "Recorded PPTX artifact checksum mismatch")
        try:
            assert_written_artifact(pptx_target, "pptx")
        except ValueError as exc:
            raise StoreError("damaged_export", f"Recorded PPTX artifact is unreadable: {exc}") from exc
        for fname, hkey in (("speaker_notes.json", "notes_sha256"), ("conversion.json", "conversion_report_sha256")):
            artifact = job / fname
            if not artifact.is_file() or rec.get(hkey) != sha256_file(artifact):
                raise StoreError("damaged_export", f"Recorded export artifact damaged: {fname}")
            try:
                assert_written_artifact(artifact, "json")
            except ValueError as exc:
                raise StoreError("damaged_export", f"Recorded export artifact damaged ({fname}): {exc}") from exc
    if has_pdf:
        pdf_target = job / "final_deck.pdf"
        if not pdf_target.is_file() or rec.get("pdf_sha256") != sha256_file(pdf_target):
            raise StoreError("damaged_export", "Recorded PDF artifact checksum mismatch")
        try:
            assert_written_artifact(pdf_target, "pdf")
        except ValueError as exc:
            raise StoreError("damaged_export", f"Recorded PDF artifact is unreadable: {exc}") from exc
    return has_pptx, has_pdf


def _publish_latest_export(root, rec):
    with _export_lock(root / OUTPUT_REL):
        if rec.get("output_path") and Path(rec["output_path"]).is_file():
            _copy_atomic_alias(rec["output_path"], root / "final_deck.pptx", ".pptx")
            assert_written_artifact(root / "final_deck.pptx", "pptx")
        if rec.get("pdf_output_path") and Path(rec["pdf_output_path"]).is_file():
            _copy_atomic_alias(rec["pdf_output_path"], root / "final_deck.pdf", ".pdf")
            assert_written_artifact(root / "final_deck.pdf", "pdf")
        export_json_path = root / OUTPUT_REL / "export.json"
        atomic(export_json_path, encoded(rec))
        assert_written_artifact(export_json_path, "json")


def export_deck(project_dir, *, snapshot_path=None, fmt="pptx"):
    """Export a frozen board snapshot (or freeze current store) to PPTX, Chromium PDF, or both."""
    if not project_dir:
        raise StoreError("missing_project", "Project root is required")
    if fmt not in ("pptx", "pdf", "both"):
        raise StoreError("invalid_format", f"Unsupported export format: {fmt}")

    root = Path(project_dir).expanduser().resolve()
    store_ensure(root)

    if snapshot_path is not None:
        frozen = load_snapshot(root, snapshot_path)
    else:
        st = store_commit(root, {"op": "state"})
        if st.get("dirty_working_pages"):
            commit_res = store_commit(root, {"op": "commit_working", "operation_id": f"exp_{uuid.uuid4().hex}"})
            if not commit_res.get("ok"):
                return commit_res
        frozen = board_snapshot(root, purpose="slides")

    canvas = _validate_snapshot_svgs(frozen)
    frozen_pages = {p["page_key"]: p for p in frozen["pages"]}
    versions = {p["page_key"]: p["revision"] for p in frozen["pages"]}

    want_pptx = fmt in ("pptx", "both")
    want_pdf = fmt in ("pdf", "both")
    job = root / OUTPUT_REL / frozen["snapshot_id"]

    with _export_lock(job):
        record_path = job / "export.json"
        pptx_target = job / "final_deck.pptx"
        pdf_target = job / "final_deck.pdf"
        current_converter = _converter_tag()
        rec = json.loads(record_path.read_text(encoding="utf-8")) if record_path.is_file() else {}
        has_pptx = has_pdf = False
        if rec:
            has_pptx, has_pdf = _validate_existing_export(job, rec, frozen)

        pptx_fresh = has_pptx and rec.get("converter") == current_converter
        need_pptx = want_pptx and not pptx_fresh
        need_pdf = want_pdf and not has_pdf
        if rec and not need_pptx and not need_pdf:
            _publish_latest_export(root, rec)
            return {**rec, "ok": True}

        if not rec:
            rec = {
                "ok": True,
                "snapshot_id": frozen["snapshot_id"],
                "snapshot_path": frozen["path"],
                "snapshot_sha256": sha256_file(frozen["path"]),
                "versions": versions,
                "order": list(frozen["order"]),
                "canvas": canvas.as_dict(),
                "page_count": len(frozen["order"]),
            }

        if need_pptx:
            notes_path = job / "speaker_notes.json"
            report_path = job / "conversion.json"
            notes = {frozen_pages[k]["page_key"] + ".svg": frozen_pages[k].get("notes", "") for k in frozen["order"]}
            atomic(notes_path, encoded(notes))
            draft_pptx = job / ".final_deck.pptx"
            svg_files = [Path(frozen["root"]) / frozen_pages[k]["svg"] for k in frozen["order"]]
            convert_svgs_to_pptx(
                svg_files,
                draft_pptx,
                canvas=canvas,
                root_dir=frozen["root"],
                notes_map=notes,
                report_path=report_path,
                strict_missing_images=True,
            )
            from pptx import Presentation
            prs = Presentation(draft_pptx)
            if len(prs.slides) != len(frozen["order"]):
                raise StoreError("export_mismatch", "Exported PPTX slide count differs from snapshot order")
            assert_written_artifact(draft_pptx, "pptx")
            assert_written_artifact(notes_path, "json")
            assert_written_artifact(report_path, "json")
            os.replace(draft_pptx, pptx_target)
            assert_written_artifact(pptx_target, "pptx")
            rec.update({
                "output_path": str(pptx_target),
                "pptx_sha256": sha256_file(pptx_target),
                "notes_path": str(notes_path),
                "notes_sha256": sha256_file(notes_path),
                "conversion_report": str(report_path),
                "conversion_report_sha256": sha256_file(report_path),
                "converter": current_converter,
            })
            has_pptx = True

        if need_pdf:
            draft_pdf = job / ".final_deck.pdf"
            _export_pdf_file(frozen, canvas, draft_pdf, len(frozen["order"]))
            os.replace(draft_pdf, pdf_target)
            assert_written_artifact(pdf_target, "pdf")
            rec.update({
                "pdf_output_path": str(pdf_target),
                "pdf_sha256": sha256_file(pdf_target),
                "pdf_renderer": "playwright_chromium",
            })
            has_pdf = True

        rec["format"] = "both" if (has_pptx and has_pdf) else ("pdf" if has_pdf else "pptx")
        rec["ok"] = True
        atomic(record_path, encoded(rec))
        assert_written_artifact(record_path, "json")
        _publish_latest_export(root, rec)
        return rec
