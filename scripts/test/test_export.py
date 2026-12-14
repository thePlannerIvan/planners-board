"""Seam 1 tests: frozen snapshot immutability, validation blocking, Chromium vector PDF, and PPTX with slot PNG fallback."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

BOARD_CLI = SCRIPTS_DIR / "board.py"
STORE_CLI = SCRIPTS_DIR / "board_store.py"


def _run_cli(*args):
    return subprocess.run(
        [sys.executable, str(BOARD_CLI), *args],
        capture_output=True,
        text=True,
    )


def _run_store(root, payload, *, browser=False):
    args = [sys.executable, str(STORE_CLI), "--root", str(root), "--command-json"]
    if browser:
        args.append("--browser")
    res = subprocess.run(
        args,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
    )
    return res, json.loads(res.stdout)


class FrozenSnapshotExportTests(unittest.TestCase):
    def test_snapshot_immutability_and_invalid_snapshot_rejection(self):
        from pptx import Presentation

        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "snap-proj"
            init_res = _run_cli("init", str(proj), "--title", "Frozen Title V1")
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            working = proj / "slides" / "p01.svg"
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="100" y="140" font-size="44" font-family="PingFang SC" fill="#111827">Frozen Title V1</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            chk_res = _run_cli("check", str(proj), "--summary")
            self.assertEqual(chk_res.returncode, 0, chk_res.stdout + chk_res.stderr)

            snap_res, snap_data = _run_store(proj, {"op": "snapshot", "operation_id": "op_snap_1", "purpose": "slides"})
            self.assertEqual(snap_res.returncode, 0, snap_res.stderr)
            snap_path = Path(snap_data["path"])
            self.assertTrue(snap_path.is_file())

            # Mutate live slides/p01.svg and commit AFTER snapshot was frozen
            live_svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="100" y="140" font-size="44" font-family="PingFang SC" fill="#111827">Live Mutated Title V2</text>\n'
                '</svg>\n'
            )
            working.write_text(live_svg, encoding="utf-8")
            commit_res = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertEqual(commit_res.returncode, 0, commit_res.stdout + commit_res.stderr)

            # Export the frozen snapshot — must NOT leak Live Mutated Title V2
            exp_res = _run_cli("export", str(proj), "--snapshot", str(snap_path), "--format", "pptx")
            self.assertEqual(exp_res.returncode, 0, exp_res.stdout + exp_res.stderr)
            exp_data = json.loads(exp_res.stdout)
            self.assertTrue(exp_data["ok"])
            self.assertEqual(exp_data["snapshot_id"], snap_data["snapshot_id"])

            pptx_path = Path(exp_data["output_path"])
            self.assertTrue(pptx_path.is_file())
            self.assertTrue((proj / "final_deck.pptx").is_file())

            prs = Presentation(pptx_path)
            self.assertEqual(len(prs.slides), 1)
            slide_texts = "\n".join(
                shape.text_frame.text
                for shape in prs.slides[0].shapes
                if shape.has_text_frame
            )
            self.assertIn("Frozen Title V1", slide_texts)
            self.assertNotIn("Live Mutated Title V2", slide_texts)

            # Export never modifies live slides/*.svg or locks workbench
            self.assertIn("Live Mutated Title V2", working.read_text(encoding="utf-8"))
            _, st_after = _run_store(proj, {"op": "state"}, browser=True)
            self.assertTrue(st_after["ok"])
            self.assertFalse(st_after.get("locked", False))

            # Invalid snapshot path must fail cleanly and never fall back to live slides
            bad_snap = _run_cli("export", str(proj), "--snapshot", str(proj / "nonexistent.json"), "--format", "pptx")
            self.assertNotEqual(bad_snap.returncode, 0)
            self.assertFalse(json.loads(bad_snap.stdout)["ok"])

    def test_hard_svg_validation_errors_block_export(self):
        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "blocked-proj"
            init_res = _run_cli("init", str(proj), "--title", "Blocked Export")
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            working = proj / "slides" / "p01.svg"
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="100" y="140" font-size="44" font-family="sans-serif" fill="#111827">Generic Font Blocked</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            exp_res = _run_cli("export", str(proj), "--format", "pptx")
            self.assertNotEqual(exp_res.returncode, 0)
            out = json.loads(exp_res.stdout)
            self.assertFalse(out["ok"])
            self.assertEqual(out["code"], "validation_failed")
            err_codes = {e["code"] for p in out["pages"] for e in p["errors"]}
            self.assertIn("GENERIC_FONT_FAMILY", err_codes)
            self.assertFalse((proj / "final_deck.pptx").exists())

            # Photo-overlaid white text emits a non-blocking warning and MUST NOT block export
            from PIL import Image

            photo = proj / "_internal" / "uploads" / "hero.png"
            photo.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (400, 200), (0x10, 0x12, 0x18)).save(photo, format="PNG")
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <image id="hero" data-workbench-id="hero" x="80" y="80" width="1200" height="600" preserveAspectRatio="xMidYMid slice" href="../_internal/uploads/hero.png"/>\n'
                '  <text id="title" data-workbench-id="title" x="140" y="260" font-size="44" font-family="PingFang SC" fill="#FFFFFF">White Over Photo</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            ok_exp = _run_cli("export", str(proj), "--format", "pptx")
            self.assertEqual(ok_exp.returncode, 0, ok_exp.stdout + ok_exp.stderr)
            self.assertTrue(json.loads(ok_exp.stdout)["ok"])
            self.assertTrue((proj / "final_deck.pptx").is_file())

    def test_pdf_export_valid_vector_bytes_page_count_and_zero_font_substitution(self):
        import fitz

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            pages_json = root / "pages.json"
            pages_json.write_text(
                json.dumps(
                    {
                        "project": "Vector Deck",
                        "pages": [
                            {"title": "Slide One", "content": "First page"},
                            {"title": "Slide Two", "content": "Second page"},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proj = root / "pdf-proj"
            init_res = _run_cli("init", str(proj), "--source", str(pages_json), "--width", "1200", "--height", "900")
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            (proj / "slides" / "p01.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="900" viewBox="0 0 1200 900">\n'
                '  <defs><style>:root { --bg: #F8FAFC; --ink: #0F172A; --font: "Helvetica Neue", "PingFang SC"; }</style></defs>\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1200" height="900" fill="var(--bg)"/>\n'
                '  <text id="t1" data-workbench-id="t1" x="80" y="140" font-size="40" font-family="var(--font)" fill="var(--ink)">Vector Title One</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            (proj / "slides" / "p02.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="900" viewBox="0 0 1200 900">\n'
                '  <rect id="bg2" data-workbench-id="bg2" x="0" y="0" width="1200" height="900" fill="#FFFFFF"/>\n'
                '  <text id="t2" data-workbench-id="t2" x="80" y="140" font-size="40" font-family="Helvetica Neue" fill="#111827">Vector Title Two</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            chk_res = _run_cli("check", str(proj), "--summary")
            self.assertEqual(chk_res.returncode, 0, chk_res.stdout + chk_res.stderr)

            exp_res = _run_cli("export", str(proj), "--format", "pdf")
            self.assertEqual(exp_res.returncode, 0, exp_res.stdout + exp_res.stderr)
            out = json.loads(exp_res.stdout)
            self.assertTrue(out["ok"])
            self.assertEqual(out["format"], "pdf")
            self.assertEqual(out["pdf_renderer"], "playwright_chromium")

            job_pdf = Path(out["pdf_output_path"])
            root_pdf = proj / "final_deck.pdf"
            self.assertTrue(job_pdf.is_file())
            self.assertTrue(root_pdf.is_file())
            self.assertEqual(job_pdf.read_bytes()[:5], b"%PDF-")
            self.assertEqual(job_pdf.read_bytes(), root_pdf.read_bytes())

            with fitz.open(job_pdf) as doc:
                self.assertEqual(doc.page_count, 2)
                # 1200x900 CSS px -> 900x675 PDF pt (72/96 scale), zero margin
                self.assertAlmostEqual(doc[0].rect.width, 1200 * 72 / 96, delta=1.0)
                self.assertAlmostEqual(doc[0].rect.height, 900 * 72 / 96, delta=1.0)
                self.assertIn("Vector Title One", doc[0].get_text())
                self.assertIn("Vector Title Two", doc[1].get_text())
                self.assertEqual(doc[0].get_images(), [])
                self.assertEqual(doc[1].get_images(), [])
                font_names = {f[3] for f in doc[0].get_fonts() + doc[1].get_fonts()}
                self.assertTrue(any("HelveticaNeue" in name for name in font_names), font_names)
                for forbidden_sub in ("DejaVu", "Liberation", "Times", "Courier"):
                    self.assertFalse(any(forbidden_sub in name for name in font_names), font_names)

    def test_both_export_preserves_editable_text_filters_ghosts_and_falls_back_complex_slots_to_png(self):
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            pages_json = root / "pages.json"
            pages_json.write_text(
                json.dumps(
                    {
                        "project": "Mixed Deck",
                        "pages": [
                            {"title": "Slide One", "content": "Body one"},
                            {"title": "Slide Two", "content": "Body two"},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proj = root / "both-proj"
            init_res = _run_cli("init", str(proj), "--source", str(pages_json))
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            (proj / "slides" / "p01.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <defs>\n'
                '    <style>:root { --bg: #FFFFFF; --ink: #111827; --accent: #4F46E5; }</style>\n'
                '    <clipPath id="circleClip"><circle cx="1450" cy="420" r="140"/></clipPath>\n'
                '  </defs>\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="var(--bg)"/>\n'
                '  <text id="title" data-workbench-id="title" x="100" y="130" font-size="44" font-family="PingFang SC" fill="var(--ink)">Native Editable Title</text>\n'
                '  <path id="ghost_empty" d="" fill="#FF0000"/>\n'
                '  <path id="ghost_zero" d="M0,0h0v0h0Z" fill="#00FF00"/>\n'
                '  <g id="hidden_grp" display="none">\n'
                '    <text id="hidden_txt" x="100" y="900" font-size="24" font-family="PingFang SC" fill="#111111">Hidden Ghost Text</text>\n'
                '  </g>\n'
                '  <g data-slot-id="complex_01" data-slot-engine="diagram" data-slot-export="image">\n'
                '    <rect x="120" y="240" width="600" height="360" rx="16" fill="#EEF2FF" stroke="var(--accent)" stroke-width="3"/>\n'
                '    <path d="M 180 340 C 280 280, 420 400, 620 340" fill="none" stroke="var(--accent)" stroke-width="4"/>\n'
                '    <text x="420" y="460" text-anchor="middle" font-size="24" font-family="PingFang SC" fill="#1E1B4B">Complex Slot Label</text>\n'
                '  </g>\n'
                '  <g data-slot-id="clip_02" data-slot-engine="diagram">\n'
                '    <rect x="1250" y="240" width="400" height="360" fill="#DBEAFE" clip-path="url(#circleClip)"/>\n'
                '    <text x="1450" y="428" text-anchor="middle" font-size="22" font-family="PingFang SC" fill="#1E3A8A">Clipped Slot Label</text>\n'
                '  </g>\n'
                '  <text id="summary" data-workbench-id="summary" x="100" y="960" font-size="24" font-family="PingFang SC" fill="#374151">Native Editable Summary</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            (proj / "slides" / "p02.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg2" data-workbench-id="bg2" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="t2" data-workbench-id="t2" x="100" y="140" font-size="40" font-family="PingFang SC" fill="#111827">Page Two Native</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            commit_res = _run_cli("commit", "--root", str(proj), "--page", "p01", "--notes", "Key speaker note for P01")
            self.assertEqual(commit_res.returncode, 0, commit_res.stdout + commit_res.stderr)
            chk_res = _run_cli("check", str(proj), "--summary")
            self.assertEqual(chk_res.returncode, 0, chk_res.stdout + chk_res.stderr)

            exp_res = _run_cli("export", str(proj), "--format", "both")
            self.assertEqual(exp_res.returncode, 0, exp_res.stdout + exp_res.stderr)
            out = json.loads(exp_res.stdout)
            self.assertTrue(out["ok"])
            self.assertEqual(out["format"], "both")

            job_dir = proj / "_internal" / "06_board_output" / out["snapshot_id"]
            self.assertTrue((job_dir / "final_deck.pptx").is_file())
            self.assertTrue((job_dir / "final_deck.pdf").is_file())
            self.assertTrue((job_dir / "speaker_notes.json").is_file())
            self.assertTrue((job_dir / "conversion.json").is_file())
            self.assertTrue((job_dir / "export.json").is_file())
            self.assertTrue((proj / "final_deck.pptx").is_file())
            self.assertTrue((proj / "final_deck.pdf").is_file())

            conv = json.loads((job_dir / "conversion.json").read_text(encoding="utf-8"))
            self.assertEqual(conv["status"], "ok")
            fallback_ids = {s["slot_id"] for s in conv["pages"][0]["image_fallback_slots"]}
            self.assertEqual(fallback_ids, {"complex_01", "clip_02"})

            prs = Presentation(job_dir / "final_deck.pptx")
            self.assertEqual(len(prs.slides), 2)
            slide1 = prs.slides[0]
            text_shapes = [s for s in slide1.shapes if s.has_text_frame]
            all_text = "\n".join(s.text_frame.text for s in text_shapes)
            self.assertIn("Native Editable Title", all_text)
            self.assertIn("Native Editable Summary", all_text)
            self.assertNotIn("Hidden Ghost Text", all_text)
            self.assertNotIn("Complex Slot Label", all_text)
            self.assertNotIn("Clipped Slot Label", all_text)

            pics = [s for s in slide1.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE]
            self.assertEqual(len(pics), 2)
            for pic in pics:
                self.assertEqual(pic.image.blob[:8], b"\x89PNG\r\n\x1a\n")
                self.assertGreater(pic.width, 0)
                self.assertGreater(pic.height, 0)

            self.assertEqual(slide1.notes_slide.notes_text_frame.text, "Key speaker note for P01")

    def test_compiled_slots_export_end_to_end_and_incremental_snapshot_formats(self):
        from pptx import Presentation

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "slot-export-proj"
            init_res = _run_cli("init", str(proj), "--title", "Slot Export Deck")
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            apply_res = _run_cli("theme", "apply", str(proj), "--theme-id", "soft-bento")
            self.assertEqual(apply_res.returncode, 0, apply_res.stdout + apply_res.stderr)

            diag_spec = root / "diag.json"
            diag_spec.write_text(
                json.dumps({
                    "slot_id": "arch_01",
                    "engine": "diagram",
                    "mode": "anchored",
                    "nodes": [
                        {"id": "a", "role": "accent", "shape": "pill", "cx": 400, "cy": 380, "w": 280, "h": 96, "label": "Input"},
                        {"id": "b", "role": "hub", "shape": "pill", "cx": 400, "cy": 640, "w": 280, "h": 96, "label": "Engine"},
                    ],
                    "edges": [{"from": "a", "to": "b", "label": "Flow", "labelDx": 36, "labelAnchor": "start"}],
                }),
                encoding="utf-8",
            )
            chart_spec = root / "chart.json"
            chart_spec.write_text(
                json.dumps({
                    "slot_id": "chart_01",
                    "engine": "chart",
                    "kind": "ranked-bar",
                    "box": {"x": 800, "y": 280, "width": 960, "height": 560},
                    "unit": "%",
                    "data": [
                        {"label": "Channel A", "value": 82, "highlight": True},
                        {"label": "Channel B", "value": 45},
                    ],
                }),
                encoding="utf-8",
            )
            self.assertEqual(_run_cli("slot", "diagram", "--project", str(proj), "--page", "p01", "--spec", str(diag_spec)).returncode, 0)
            self.assertEqual(_run_cli("slot", "chart", "--project", str(proj), "--page", "p01", "--spec", str(chart_spec)).returncode, 0)

            chk_res = _run_cli("check", str(proj), "--summary")
            self.assertEqual(chk_res.returncode, 0, chk_res.stdout + chk_res.stderr)

            # 1) Export pptx first (freezes snapshot)
            exp_pptx = _run_cli("export", str(proj), "--format", "pptx")
            self.assertEqual(exp_pptx.returncode, 0, exp_pptx.stdout + exp_pptx.stderr)
            out1 = json.loads(exp_pptx.stdout)
            self.assertEqual(out1["format"], "pptx")
            snap_path = out1["snapshot_path"]

            # 2) Export pdf on the same snapshot incrementally -> upgrades format to "both"
            exp_pdf = _run_cli("export", str(proj), "--snapshot", snap_path, "--format", "pdf")
            self.assertEqual(exp_pdf.returncode, 0, exp_pdf.stdout + exp_pdf.stderr)
            out2 = json.loads(exp_pdf.stdout)
            self.assertEqual(out2["format"], "both")
            self.assertEqual(out2["snapshot_id"], out1["snapshot_id"])
            self.assertTrue(Path(out2["pdf_output_path"]).is_file())
            self.assertTrue((proj / "final_deck.pdf").is_file())

            prs = Presentation(out2["output_path"])
            self.assertEqual(len(prs.slides), 1)
            all_text = "\n".join(s.text_frame.text for s in prs.slides[0].shapes if s.has_text_frame)
            self.assertIn("Input", all_text)
            self.assertIn("Engine", all_text)
            self.assertIn("Channel A", all_text)
            self.assertIn("82%", all_text)

    def test_pptx_arc_nested_transform_image_meet_slice_one_px_stroke_and_generic_font_rejection(self):
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE
        from pptx.util import Inches, Pt
        from PIL import Image

        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from lib.svg_to_ppt import convert_svgs_to_pptx

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "geom-export-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Geom Export").returncode, 0)

            img_path = proj / "_internal" / "source" / "assets" / "wide.png"
            img_path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (200, 100), (0x33, 0x77, 0xAA)).save(img_path)

            p1 = proj / "slides" / "p01.svg"
            p1.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text x="96" y="110" font-family="PingFang SC" font-size="36" fill="#141414">Geom Export</text>\n'
                '  <path d="M 100 220 A 50 50 0 0 1 200 220" fill="none" stroke="#141414" stroke-width="2"/>\n'
                '  <g transform="translate(5 5)"><g transform="scale(2) translate(10 10)">\n'
                '    <rect x="7" y="3" width="10" height="10" fill="#2563EB" stroke="none"/>\n'
                '  </g></g>\n'
                '  <rect x="400" y="400" width="220" height="100" fill="#F8FAFC" stroke="#141414" stroke-width="1"/>\n'
                '  <image x="700" y="300" width="200" height="200" preserveAspectRatio="xMidYMid meet" href="../_internal/source/assets/wide.png"/>\n'
                '  <image x="1000" y="300" width="200" height="200" preserveAspectRatio="xMidYMid slice" href="../_internal/source/assets/wide.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            self.assertEqual(_run_cli("commit", "--root", str(proj), "--page", "p01").returncode, 0)
            exp_res = _run_cli("export", str(proj), "--format", "pptx")
            self.assertEqual(exp_res.returncode, 0, exp_res.stdout + exp_res.stderr)
            out = json.loads(exp_res.stdout)
            conv = json.loads((Path(out["output_path"]).parent / "conversion.json").read_text(encoding="utf-8"))
            self.assertFalse(any("stroke-width" in w for w in conv["pages"][0].get("warnings", [])))

            prs = Presentation(out["output_path"])
            slide = prs.slides[0]
            # 1) Nested transform rect at (39, 31, 20, 20) SVG px -> 144 px/in
            nested_rects = [
                s for s in slide.shapes
                if abs(s.left - Inches(39 / 144)) < 3000 and abs(s.top - Inches(31 / 144)) < 3000
            ]
            self.assertEqual(len(nested_rects), 1, f"Missing nested transform rect; shapes={[ (s.left, s.top, s.width, s.height) for s in slide.shapes ]}")
            self.assertAlmostEqual(nested_rects[0].width / Inches(20 / 144), 1.0, places=2)

            # 2) 1px stroke rect has Pt(0.5) width without extra 0.6x scaling
            hairline_rects = [
                s for s in slide.shapes
                if abs(s.left - Inches(400 / 144)) < 3000 and abs(s.top - Inches(400 / 144)) < 3000
            ]
            self.assertEqual(len(hairline_rects), 1)
            self.assertAlmostEqual(int(hairline_rects[0].line.width), int(Pt(0.5)), delta=5)

            # 3) Elliptical arc path converts into multi-segment geometry (not single chord)
            arc_shapes = [
                s for s in slide.shapes
                if s.shape_type == MSO_SHAPE_TYPE.FREEFORM
            ]
            self.assertTrue(arc_shapes, "Expected FREEFORM shape for elliptical arc path")
            ln_count = sum(len(el.findall(".//{http://schemas.openxmlformats.org/drawingml/2006/main}lnTo")) for el in (s._element for s in arc_shapes))
            self.assertGreater(ln_count, 15)

            # 4) Image meet vs slice ratio & crop
            pics = sorted([s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE], key=lambda s: s.left)
            self.assertEqual(len(pics), 2)
            meet_pic, slice_pic = pics[0], pics[1]
            self.assertAlmostEqual(meet_pic.width / meet_pic.height, 2.0, places=2)
            self.assertAlmostEqual(slice_pic.width / slice_pic.height, 1.0, places=2)
            self.assertGreater(slice_pic.crop_left, 0)
            self.assertGreater(slice_pic.crop_right, 0)

            # 5) Generic font family rejected at export & converter boundary without writing broken PPTX
            bad_proj = root / "bad-font-proj"
            self.assertEqual(_run_cli("init", str(bad_proj), "--title", "Bad Font").returncode, 0)
            bad_svg = bad_proj / "slides" / "p01.svg"
            bad_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text x="96" y="140" font-family="sans-serif" font-size="36" fill="#141414">Generic Font</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            self.assertEqual(_run_cli("commit", "--root", str(bad_proj), "--page", "p01").returncode, 0)
            bad_exp = _run_cli("export", str(bad_proj), "--format", "pptx")
            self.assertNotEqual(bad_exp.returncode, 0)
            self.assertFalse((bad_proj / "final_deck.pptx").exists())

            bad_out = root / "direct_fail.pptx"
            with self.assertRaises(ValueError) as ctx:
                convert_svgs_to_pptx([bad_svg], bad_out)
            self.assertIn("Generic font-family", str(ctx.exception))
            self.assertFalse(bad_out.exists())

    def test_semantic_snapshot_binding_upstream_missing_block_and_sync_upstream_recovery(self):
        from pptx import Presentation
        from test.test_board_core import _sha256_bytes, _write_valid_bypage_bundle
        from lib.common import node_binary
        from lib.planners_modules import module_script

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bundle = _write_valid_bypage_bundle(root / ".planners")
            proj = root / "bypage-snap-proj"
            init_res = _run_cli("init", str(proj), "--source", str(bundle["by_page"]))
            self.assertEqual(init_res.returncode, 0, init_res.stdout + init_res.stderr)

            # 1) Replace starter placeholder SVG with formal multi-card designed SVG keeping verbatim confirmed copy & registered asset
            working = proj / "slides" / "p01.svg"
            formal_svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="canvas_bg" data-workbench-id="canvas_bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="chrome_kicker" data-workbench-id="chrome_kicker" data-role="chrome" x="96" y="76" font-family="PingFang SC" font-size="16" fill="#6B7280">CHAPTER 01</text>\n'
                '  <text id="hero_headline" data-workbench-id="hero_headline" x="96" y="140" font-family="PingFang SC" font-size="44" font-weight="700" fill="#111827">\n'
                '    <tspan x="96" dy="0">复购率达到</tspan>\n'
                '    <tspan x="96" dy="54">65%</tspan>\n'
                '  </text>\n'
                '  <text id="hero_metric" data-workbench-id="hero_metric" x="96" y="340" font-family="PingFang SC" font-size="96" font-weight="800" fill="#E24B2B">65%</text>\n'
                '  <text id="card_line_1" data-workbench-id="card_line_1" x="96" y="460" font-family="PingFang SC" font-size="24" fill="#1F2937">调研样本 120 人中 78 人愿意复购，</text>\n'
                '  <text id="card_line_2" data-workbench-id="card_line_2" x="96" y="510" font-family="PingFang SC" font-size="24" fill="#1F2937">占比 65%。</text>\n'
                '  <g data-slot-id="c_01" data-slot-engine="chart">\n'
                '    <text id="ax_0" data-workbench-id="ax_0" data-role="axis-tick" x="96" y="820" font-family="PingFang SC" font-size="14" fill="#6B7280">0%</text>\n'
                '    <text id="ax_100" data-workbench-id="ax_100" data-role="axis-tick" x="520" y="820" font-family="PingFang SC" font-size="14" fill="#6B7280">100%</text>\n'
                '  </g>\n'
                '  <image id="ev_card" data-workbench-id="ev_card" x="1100" y="260" width="640" height="360" preserveAspectRatio="xMidYMid meet" href="../_internal/source/assets/asset_001.png"/>\n'
                '  <text id="chrome_page" data-workbench-id="chrome_page" data-role="chrome" x="1824" y="1032" text-anchor="end" font-family="PingFang SC" font-size="16" fill="#9CA3AF">01 / 01</text>\n'
                '</svg>\n'
            )
            working.write_text(formal_svg, encoding="utf-8")
            c_res = _run_cli("commit", str(proj), "--page", "p01")
            self.assertEqual(c_res.returncode, 0, c_res.stdout + c_res.stderr)
            formal_rev = json.loads(c_res.stdout)["revision"]

            snap_res, snap_data = _run_store(proj, {"op": "snapshot", "operation_id": "op_sem_snap_1", "purpose": "slides"})
            self.assertEqual(snap_res.returncode, 0, snap_res.stdout + snap_res.stderr)
            self.assertTrue(snap_data["ok"], snap_data)
            self.assertEqual(snap_data["content_binding"], "baseline", snap_data["pages"][0]["content_delta"])
            self.assertEqual(snap_data["pages"][0]["content_delta"], [])
            self.assertEqual(snap_data["pages"][0]["fact_audit_coverage"], "upstream_binding")

            # 2) Actual semantic text edit in Workbench still flags changed_needs_check
            ed_res, ed_data = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_sem_human_edit",
                    "page_key": "p01",
                    "base_revision": formal_rev,
                    "author": "human",
                    "edits": [{"element_id": "hero_metric", "kind": "text", "value": "72%"}],
                },
                browser=True,
            )
            self.assertEqual(ed_res.returncode, 0, ed_res.stdout + ed_res.stderr)
            snap_div_res, snap_div = _run_store(proj, {"op": "snapshot", "operation_id": "op_sem_snap_div", "purpose": "slides"})
            self.assertEqual(snap_div_res.returncode, 0)
            self.assertEqual(snap_div["content_binding"], "changed_needs_check")
            self.assertTrue(snap_div["pages"][0]["content_delta"])
            self.assertEqual(snap_div["pages"][0]["fact_audit_coverage"], "upstream_baseline_only")

            # Restore back to clean formal_rev
            rest_res, _ = _run_store(
                proj,
                {
                    "op": "restore",
                    "operation_id": "op_sem_restore",
                    "page_key": "p01",
                    "base_revision": ed_data["revision"],
                    "revision": formal_rev,
                },
                browser=True,
            )
            self.assertEqual(rest_res.returncode, 0)

            # 3) Deleting upstream by-page.md or fact-audit.json MUST NOT silently bypass binding check
            by_page_backup = bundle["by_page"].read_bytes()
            bundle["by_page"].unlink()
            miss_snap_res, miss_snap = _run_store(proj, {"op": "snapshot", "operation_id": "op_miss_bypage", "purpose": "slides"})
            self.assertNotEqual(miss_snap_res.returncode, 0)
            self.assertFalse(miss_snap["ok"])
            self.assertEqual(miss_snap["code"], "upstream_missing")

            miss_exp = _run_cli("export", str(proj), "--format", "pptx")
            self.assertNotEqual(miss_exp.returncode, 0)
            self.assertEqual(json.loads(miss_exp.stdout)["code"], "upstream_missing")

            bundle["by_page"].write_bytes(by_page_backup)
            audit_backup = bundle["audit_path"].read_bytes()
            bundle["audit_path"].unlink()
            miss_aud_res, miss_aud = _run_store(proj, {"op": "snapshot", "operation_id": "op_miss_audit", "purpose": "slides"})
            self.assertNotEqual(miss_aud_res.returncode, 0)
            self.assertEqual(miss_aud["code"], "upstream_missing")
            bundle["audit_path"].write_bytes(audit_backup)

            # 4) Legitimate upstream revision -> blocked until audited + sync-upstream -> unlocks snapshot & export
            revised_bypage = (
                bundle["by_page_text"]
                .replace("复购率达到 65%", "复购率达到 70%")
                .replace("78 人愿意复购，占比 65%", "84 人愿意复购，占比 70%")
            )
            bundle["by_page"].write_text(revised_bypage, encoding="utf-8")

            chg_snap_res, chg_snap = _run_store(proj, {"op": "snapshot", "operation_id": "op_chg_bypage", "purpose": "slides"})
            self.assertNotEqual(chg_snap_res.returncode, 0)
            self.assertEqual(chg_snap["code"], "upstream_changed")

            # sync-upstream before re-running fact-check must fail gate
            premature_sync = _run_cli("sync-upstream", str(proj))
            self.assertNotEqual(premature_sync.returncode, 0)

            # Update source + surface + fact-audit legitimately
            node = node_binary()
            fact_check_cli = module_script("planners-fact-check", "scripts/fact-check.mjs")
            (root / ".planners" / "sources" / "survey.md").write_text(
                "调研样本 120 人中 84 人愿意复购，占比 70%。\n消费者调研报告 P12（2026-11）。\n",
                encoding="utf-8",
            )
            self.assertEqual(
                subprocess.run(
                    [
                        node, str(fact_check_cli), "ledger", "register", str(bundle["source_index_path"]),
                        "--id", "src-survey", "--path", "survey.md", "--kind", "document",
                        "--role", "消费者调研原始报告", "--provenance", "source", "--stamp",
                    ],
                    capture_output=True,
                    text=True,
                ).returncode,
                0,
            )
            self.assertEqual(
                subprocess.run(
                    [
                        node, str(fact_check_cli), "surface", str(bundle["by_page"]),
                        "--source-index", str(bundle["source_index_path"]), "--out", str(bundle["surface_path"]),
                    ],
                    capture_output=True,
                    text=True,
                ).returncode,
                0,
            )
            new_source_index = json.loads(bundle["source_index_path"].read_text(encoding="utf-8"))
            new_surface = json.loads(bundle["surface_path"].read_text(encoding="utf-8"))
            new_suspects = [
                {
                    "id": "s1",
                    "surface": "占比 70%",
                    "kind": "miscalc",
                    "class": "derived",
                    "check": {
                        "op": "pct",
                        "numerator": 84,
                        "denominator": 120,
                        "reported": "70%",
                        "recomputed": "70%",
                        "agrees": True,
                    },
                    "evidence": {"source_id": "src-survey", "anchor": {"kind": "line", "value": "1"}},
                    "verdict": "correct",
                    "decided_by": "agent",
                    "location": {"page": 1, "line": 10},
                    "finding": "84/120=70%",
                }
            ]
            for u in new_surface.get("unmatched_in_sources") or []:
                new_suspects.append(
                    {
                        "id": u["id"],
                        "surface_id": u["id"],
                        "surface": str(u["surface"]),
                        "kind": "unsourced",
                        "class": "non_factual",
                        "verdict": "correct",
                        "decided_by": "agent",
                        "note": "结构/版式编号",
                    }
                )
            new_audit = {
                **bundle["audit_payload"],
                "artifact": {"path": "by-page.md", "sha256": _sha256_bytes(revised_bypage.encode("utf-8"))},
                "surface": {
                    "path": "surface.json",
                    "sha256": new_surface["surface_sha256"],
                    "unmatched_count": len(new_surface.get("unmatched_in_sources") or []),
                },
                "source_index": {
                    "path": "source-index.json",
                    "index_sha256": new_source_index["index_sha256"],
                    "read_at": "2026-12-11",
                },
                "suspects": new_suspects,
            }
            bundle["audit_path"].write_text(json.dumps(new_audit, ensure_ascii=False, indent=2), encoding="utf-8")

            sync_res = _run_cli("sync-upstream", str(proj))
            self.assertEqual(sync_res.returncode, 0, sync_res.stdout + sync_res.stderr)
            sync_out = json.loads(sync_res.stdout)
            self.assertTrue(sync_out["ok"])
            self.assertEqual(sync_out["synced_pages"], ["p01"])

            # Update slide SVG to match revised 70% / 84 人 copy, commit, snapshot, and export
            working.write_text(
                formal_svg.replace("65%", "70%").replace("78 人", "84 人"),
                encoding="utf-8",
            )
            self.assertEqual(_run_cli("commit", str(proj), "--page", "p01").returncode, 0)

            snap2_res, snap2 = _run_store(proj, {"op": "snapshot", "operation_id": "op_sem_snap_2", "purpose": "slides"})
            self.assertEqual(snap2_res.returncode, 0, snap2_res.stdout + snap2_res.stderr)
            self.assertEqual(snap2["content_binding"], "baseline", snap2["pages"][0]["content_delta"])
            self.assertEqual(snap2["pages"][0]["content_delta"], [])

            exp_ok = _run_cli("export", str(proj), "--format", "pptx")
            self.assertEqual(exp_ok.returncode, 0, exp_ok.stdout + exp_ok.stderr)
            prs = Presentation(json.loads(exp_ok.stdout)["output_path"])
            exported_text = "\n".join(s.text_frame.text for s in prs.slides[0].shapes if s.has_text_frame)
            self.assertIn("70%", exported_text)
            self.assertIn("84 人", exported_text)

    def test_assert_written_artifact_and_export_magic_header_guards(self):
        import hashlib

        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from lib.common import assert_written_artifact

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)

            # 1) assert_written_artifact enforces existence, size > 0, and format magic/root structure
            empty_pdf = root / "empty.pdf"
            empty_pdf.write_bytes(b"")
            with self.assertRaises(ValueError):
                assert_written_artifact(empty_pdf, "pdf")

            fake_pdf = root / "fake.pdf"
            fake_pdf.write_bytes(b"%PDF-1.4\ntruncated-without-eof")
            with self.assertRaises(ValueError):
                assert_written_artifact(fake_pdf, "pdf")

            fake_pptx = root / "fake.pptx"
            fake_pptx.write_bytes(b"not-a-zip")
            with self.assertRaises(ValueError):
                assert_written_artifact(fake_pptx, "pptx")

            bad_svg = root / "bad.svg"
            bad_svg.write_text("<div>not svg</div>", encoding="utf-8")
            with self.assertRaises(ValueError):
                assert_written_artifact(bad_svg, "svg")

            bad_json = root / "bad.json"
            bad_json.write_text("\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                assert_written_artifact(bad_json, "json")

            # 2) Cached export record pointing to a corrupted 5-byte "%PDF-" shell without %%EOF is rejected on re-export
            proj = root / "corrupt-pdf-cache-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Artifact Guard Deck").returncode, 0)
            exp1 = _run_cli("export", str(proj), "--format", "pptx")
            self.assertEqual(exp1.returncode, 0, exp1.stdout + exp1.stderr)
            rec1 = json.loads(exp1.stdout)
            assert_written_artifact(proj / "final_deck.pptx", "pptx")

            # Simulate a damaged recorded PDF entry whose sha256 matches a 6-byte stub "%PDF-\n" (missing %%EOF)
            job_dir = Path(rec1["output_path"]).parent
            corrupt_pdf = job_dir / "final_deck.pdf"
            stub_bytes = b"%PDF-\n"
            corrupt_pdf.write_bytes(stub_bytes)
            rec_json_path = job_dir / "export.json"
            rec_doc = json.loads(rec_json_path.read_text(encoding="utf-8"))
            rec_doc["pdf_output_path"] = str(corrupt_pdf)
            rec_doc["pdf_sha256"] = hashlib.sha256(stub_bytes).hexdigest()
            rec_doc["format"] = "both"
            rec_json_path.write_text(json.dumps(rec_doc, ensure_ascii=False, indent=2), encoding="utf-8")

            re_exp = _run_cli("export", str(proj), "--snapshot", rec1["snapshot_path"], "--format", "pdf")
            self.assertNotEqual(re_exp.returncode, 0, f"Expected damaged stub PDF to fail validation: {re_exp.stdout}")

    def test_pptx_exports_standard_css_red_named_colors_css4_rgb_hsl_hex_alpha_and_transparent(self):
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.enum.shapes import MSO_SHAPE_TYPE
        from pptx.oxml.ns import qn

        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from lib.svg_to_ppt import convert_svgs_to_pptx

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            svg = root / "colors.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <rect x="100" y="100" width="120" height="80" fill="red"/>\n'
                '  <rect x="260" y="100" width="120" height="80" fill="rebeccapurple"/>\n'
                '  <rect x="420" y="100" width="120" height="80" fill="hsl(240, 100%, 50%)"/>\n'
                '  <rect x="580" y="100" width="120" height="80" fill="rgb(10 20 30 / 50%)"/>\n'
                '  <rect x="740" y="100" width="120" height="80" fill="#0f08"/>\n'
                '  <rect x="900" y="100" width="120" height="80" fill="transparent" stroke="transparent" stroke-width="2"/>\n'
                '  <text x="100" y="300" font-family="PingFang SC" font-size="32" fill="red">Standard Red</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            out_pptx = root / "colors.pptx"
            convert_svgs_to_pptx([svg], out_pptx)

            prs = Presentation(out_pptx)
            slide = prs.slides[0]
            rects = sorted(
                [s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE],
                key=lambda s: s.left,
            )
            self.assertEqual(len(rects), 6)

            # 1) CSS red -> standard #FF0000 (255, 0, 0), NOT crimson (230, 0, 18)
            self.assertEqual(rects[0].fill.fore_color.rgb, RGBColor(255, 0, 0))
            # 2) Standard CSS Color 4 named color rebeccapurple -> #663399 (102, 51, 153)
            self.assertEqual(rects[1].fill.fore_color.rgb, RGBColor(102, 51, 153))
            # 3) hsl(240, 100%, 50%) -> #0000FF (0, 0, 255)
            self.assertEqual(rects[2].fill.fore_color.rgb, RGBColor(0, 0, 255))
            # 4) CSS4 rgb(10 20 30 / 50%) -> (10, 20, 30) with alpha 50000
            self.assertEqual(rects[3].fill.fore_color.rgb, RGBColor(10, 20, 30))
            alpha3 = rects[3]._element.find(".//" + qn("a:solidFill") + "/" + qn("a:srgbClr") + "/" + qn("a:alpha"))
            self.assertIsNotNone(alpha3)
            self.assertEqual(int(alpha3.get("val")), 50000)
            # 5) 4-digit hex #0f08 -> #00FF00 with alpha 0x88/255 (~53333)
            self.assertEqual(rects[4].fill.fore_color.rgb, RGBColor(0, 255, 0))
            alpha4 = rects[4]._element.find(".//" + qn("a:solidFill") + "/" + qn("a:srgbClr") + "/" + qn("a:alpha"))
            self.assertIsNotNone(alpha4)
            self.assertAlmostEqual(int(alpha4.get("val")), round((0x88 / 255.0) * 100000), delta=2)
            # 6) transparent fill & stroke -> noFill on both spPr and a:ln
            spPr5 = rects[5]._element.find(qn("p:spPr"))
            self.assertIsNotNone(spPr5.find(qn("a:noFill")))
            ln5 = spPr5.find(qn("a:ln"))
            self.assertIsNotNone(ln5)
            self.assertIsNotNone(ln5.find(qn("a:noFill")))

            # 7) Text with fill="red" also renders as #FF0000
            text_shapes = [s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.TEXT_BOX]
            self.assertEqual(len(text_shapes), 1)
            self.assertEqual(text_shapes[0].text_frame.paragraphs[0].runs[0].font.color.rgb, RGBColor(255, 0, 0))

    def test_pptx_embeds_data_uri_images_cleanly_without_temp_file_leaks(self):
        import base64
        import io
        from PIL import Image
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE

        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from lib.svg_to_ppt import convert_svgs_to_pptx

        def _data_uri(fmt, mime, size, rgb):
            buf = io.BytesIO()
            Image.new("RGB", size, rgb).save(buf, format=fmt)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:{mime};base64,{b64}"

        png_uri = _data_uri("PNG", "image/png", (80, 40), (0x1D, 0x4E, 0xD8))
        jpg_uri = _data_uri("JPEG", "image/jpeg", (60, 60), (0x16, 0xA3, 0x4A))
        webp_uri = _data_uri("WEBP", "image/webp", (90, 45), (0xEA, 0x58, 0x0C))

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "data-uri-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Data URI Deck").returncode, 0)

            working = proj / "slides" / "p01.svg"
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="96" y="120" font-family="PingFang SC" font-size="36" fill="#111827">Data URI Deck</text>\n'
                f'  <image id="img_png" data-workbench-id="img_png" x="100" y="240" width="240" height="120" preserveAspectRatio="xMidYMid meet" href="{png_uri}"/>\n'
                f'  <image id="img_jpg" data-workbench-id="img_jpg" x="420" y="240" width="180" height="180" preserveAspectRatio="xMidYMid slice" href="{jpg_uri}"/>\n'
                f'  <image id="img_webp" data-workbench-id="img_webp" x="700" y="240" width="240" height="120" preserveAspectRatio="xMidYMid meet" href="{webp_uri}"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            chk = _run_cli("check", str(proj), "--summary")
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

            before_leaks = set(Path(tempfile.gettempdir()).glob("pb-data-img-*"))
            exp = _run_cli("export", str(proj), "--format", "pptx")
            self.assertEqual(exp.returncode, 0, exp.stdout + exp.stderr)
            out = json.loads(exp.stdout)
            self.assertTrue(out["ok"])

            after_leaks = set(Path(tempfile.gettempdir()).glob("pb-data-img-*"))
            self.assertEqual(after_leaks - before_leaks, set())

            prs = Presentation(out["output_path"])
            pics = sorted(
                [s for s in prs.slides[0].shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE],
                key=lambda s: s.left,
            )
            self.assertEqual(len(pics), 3)
            self.assertAlmostEqual(pics[0].width / pics[0].height, 2.0, places=2)
            self.assertAlmostEqual(pics[1].width / pics[1].height, 1.0, places=2)
            self.assertAlmostEqual(pics[2].width / pics[2].height, 2.0, places=2)

            # Malformed data URI fails cleanly without writing a broken PPTX
            bad_svg = root / "bad_data_uri.svg"
            bad_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <image x="100" y="200" width="200" height="200" preserveAspectRatio="xMidYMid meet" href="data:image/png;base64,!!!invalid!!!"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            bad_pptx = root / "bad_data_uri.pptx"
            with self.assertRaises(ValueError):
                convert_svgs_to_pptx([bad_svg], bad_pptx)
            self.assertFalse(bad_pptx.exists())

    def test_pptx_export_cache_invalidates_when_converter_fingerprint_changes(self):
        import os
        import shutil
        import time

        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        import export_deck

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "cache-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Converter Cache Deck").returncode, 0)

            exp1 = _run_cli("export", str(proj), "--format", "pptx")
            self.assertEqual(exp1.returncode, 0, exp1.stdout + exp1.stderr)
            rec1 = json.loads(exp1.stdout)
            snap_path = rec1["snapshot_path"]
            job_pptx = Path(rec1["output_path"])
            job_rec = job_pptx.parent / "export.json"
            self.assertTrue(rec1.get("converter", "").startswith("lib/svg_to_ppt.py:sha256:"))

            # Stamp deterministic older mtime so cache hit vs regeneration is unambiguously observable
            old_ts = time.time() - 60.0
            os.utime(job_pptx, (old_ts, old_ts))
            mtime_before = job_pptx.stat().st_mtime_ns

            # 1) Unchanged converter -> reuses cached PPTX without regenerating
            exp2 = _run_cli("export", str(proj), "--snapshot", snap_path, "--format", "pptx")
            self.assertEqual(exp2.returncode, 0, exp2.stdout + exp2.stderr)
            self.assertEqual(job_pptx.stat().st_mtime_ns, mtime_before)

            # 2) Simulate stale cached export created by an older converter fingerprint
            stale_doc = json.loads(job_rec.read_text(encoding="utf-8"))
            stale_doc["converter"] = "lib/svg_to_ppt.py:sha256:" + ("0" * 64)
            job_rec.write_text(json.dumps(stale_doc, ensure_ascii=False, indent=2), encoding="utf-8")

            exp3 = _run_cli("export", str(proj), "--snapshot", snap_path, "--format", "pptx")
            self.assertEqual(exp3.returncode, 0, exp3.stdout + exp3.stderr)
            rec3 = json.loads(exp3.stdout)
            self.assertTrue(rec3["ok"])
            self.assertEqual(rec3["converter"], rec1["converter"])
            self.assertGreater(job_pptx.stat().st_mtime_ns, mtime_before)

            # 3) Fingerprint tracks both svg_to_ppt.py and shared color helper lib/css_color.py
            fake_scripts = root / "scripts"
            shutil.copytree(SCRIPTS_DIR / "lib", fake_scripts / "lib")
            fp_base = export_deck.pptx_converter_fingerprint(fake_scripts)
            (fake_scripts / "lib" / "svg_to_ppt.py").write_text(
                (fake_scripts / "lib" / "svg_to_ppt.py").read_text(encoding="utf-8") + "\n# edit\n",
                encoding="utf-8",
            )
            fp_after_ppt = export_deck.pptx_converter_fingerprint(fake_scripts)
            self.assertNotEqual(fp_base, fp_after_ppt)
            (fake_scripts / "lib" / "css_color.py").write_text(
                (fake_scripts / "lib" / "css_color.py").read_text(encoding="utf-8") + "\n# edit\n",
                encoding="utf-8",
            )
            fp_after_color = export_deck.pptx_converter_fingerprint(fake_scripts)
            self.assertNotEqual(fp_after_ppt, fp_after_color)

    def test_svg_id_isolation_rewrites_unquoted_and_quoted_url_refs_for_workbench_pdf_and_check(self):
        import xml.etree.ElementTree as ET

        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from check_svg import validate_file
        from export_deck import build_pdf_html
        from lib.canvas_frame import Canvas, FRAME_H_INT, FRAME_W_INT
        from lib.svg_inline_view import inline_svg_document

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "url-quote-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Quoted URL Isolation").returncode, 0)

            svg_content = (
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <defs>\n'
                '    <linearGradient id="darkGrad" x1="0%" y1="0%" x2="100%" y2="0%">\n'
                '      <stop offset="0%" stop-color="#0F172A"/>\n'
                '      <stop offset="100%" stop-color="#1E293B"/>\n'
                '    </linearGradient>\n'
                '    <clipPath id="cardClip"><rect x="100" y="200" width="500" height="240" rx="16"/></clipPath>\n'
                '  </defs>\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <rect id="r_unquoted" x="100" y="200" width="500" height="240" fill="url(#darkGrad)" clip-path="url(#cardClip)"/>\n'
                '  <rect id="r_single" x="660" y="200" width="500" height="240" fill="url(\'#darkGrad\')" clip-path="url(\'#cardClip\')"/>\n'
                '  <rect id="r_double" x="1220" y="200" width="500" height="240" fill=\'url("#darkGrad")\' clip-path=\'url("#cardClip")\'/>\n'
                '  <rect id="r_style" x="100" y="500" width="500" height="180" style="fill: url( \'#darkGrad\' ); clip-path: url( &quot;#cardClip&quot; );"/>\n'
                '  <text id="on_single_grad" x="720" y="330" font-family="PingFang SC" font-size="28" fill="#FFFFFF">White On Quoted Gradient</text>\n'
                '</svg>\n'
            )
            working = proj / "slides" / "p01.svg"
            working.write_text(svg_content, encoding="utf-8")
            self.assertEqual(_run_cli("commit", "--root", str(proj), "--page", "p01").returncode, 0)

            # 1) check_svg recognizes quoted url('#darkGrad') so white text over it passes WCAG contrast
            rep = validate_file(working)
            low_contrast = [i for i in rep["issues"] if i["code"] == "LOW_CONTRAST_TEXT"]
            self.assertEqual(low_contrast, [], rep["issues"])

            # 2) Workbench inline_svg via store get rewrites ALL unquoted + quoted + style url() refs
            get_res, page_data = _run_store(proj, {"op": "get", "page_key": "p01"}, browser=True)
            self.assertEqual(get_res.returncode, 0, get_res.stderr)
            inline_svg = page_data["inline_svg"]
            self.assertIn('id="rvsvg_p01_darkGrad"', inline_svg)
            self.assertIn('id="rvsvg_p01_cardClip"', inline_svg)
            self.assertNotIn("#darkGrad", inline_svg)
            self.assertNotIn("#cardClip", inline_svg)
            parsed_inline = ET.fromstring(inline_svg)
            by_orig = {n.get("data-orig-id"): n for n in parsed_inline.iter() if n.get("data-orig-id")}
            for rid in ("r_unquoted", "r_single", "r_double", "r_style"):
                self.assertIn("url(#rvsvg_p01_darkGrad)", by_orig[rid].get("fill", ""), rid)
                self.assertIn("url(#rvsvg_p01_cardClip)", by_orig[rid].get("clip-path", ""), rid)
            self.assertIn("url(#rvsvg_p01_darkGrad)", by_orig["r_style"].get("style", ""))
            self.assertIn("url(#rvsvg_p01_cardClip)", by_orig["r_style"].get("style", ""))

            # 3) PDF HTML isolation also rewrites ALL quoted url() refs without dangling original IDs
            snap_res, snap_data = _run_store(proj, {"op": "snapshot", "operation_id": "op_url_snap", "purpose": "slides"})
            self.assertEqual(snap_res.returncode, 0, snap_res.stderr)
            pdf_html = build_pdf_html(snap_data, Canvas())
            self.assertIn('id="pdfsvg_1_darkGrad"', pdf_html)
            self.assertIn('id="pdfsvg_1_cardClip"', pdf_html)
            self.assertNotIn("#darkGrad", pdf_html)
            self.assertNotIn("#cardClip", pdf_html)

            # 4) Default fallback viewBox matches canvas_frame constants
            bare_inlined = inline_svg_document(
                '<svg xmlns="http://www.w3.org/2000/svg"><rect x="0" y="0" width="10" height="10"/></svg>',
                working,
                proj,
                id_prefix="t_",
            )
            self.assertIn(f'viewBox="0 0 {FRAME_W_INT} {FRAME_H_INT}"', bare_inlined)

    def test_image_export_slot_with_filter_marker_mask_and_rotate_passes_check_and_exports_pptx_fallback(self):
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE

        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "fx-slot-proj"
            init_res = _run_cli("init", str(proj), "--title", "Escape Hatch Deck")
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            (proj / "slides" / "p01.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <defs>\n'
                '    <filter id="cardShadow"><feDropShadow dx="0" dy="8" stdDeviation="6" flood-color="#0F172A" flood-opacity="0.25"/></filter>\n'
                '    <marker id="fxArrow" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto">'
                '<path d="M0,0 L10,5 L0,10 z" fill="#4F46E5"/></marker>\n'
                '    <mask id="fxMask"><rect x="120" y="240" width="760" height="440" rx="24" fill="#FFFFFF"/></mask>\n'
                '  </defs>\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="outer_title" data-workbench-id="outer_title" x="96" y="130" font-size="44" font-weight="700" font-family="PingFang SC" fill="#111827">Editable Outer Headline</text>\n'
                '  <g data-slot-id="hero_fx" data-slot-export="image">\n'
                '    <rect x="160" y="280" width="460" height="240" rx="20" fill="#EEF2FF" stroke="#4F46E5" stroke-width="3" filter="url(#cardShadow)" transform="rotate(-6 390 400)"/>\n'
                '    <line x1="200" y1="580" x2="620" y2="580" stroke="#4F46E5" stroke-width="4" marker-end="url(#fxArrow)"/>\n'
                '    <rect x="640" y="280" width="220" height="240" fill="#DBEAFE" mask="url(#fxMask)"/>\n'
                '    <text x="390" y="408" text-anchor="middle" font-size="24" font-weight="550" font-family="PingFang SC" fill="#1E1B4B" textLength="180">Rasterized Slot Label</text>\n'
                '  </g>\n'
                '  <text id="outer_caption" data-workbench-id="outer_caption" x="96" y="960" font-size="24" font-family="PingFang SC" fill="#374151">Editable Outer Caption</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )

            chk = _run_cli("check", str(proj), "--summary")
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            chk_out = json.loads(chk.stdout)
            self.assertTrue(chk_out["ok"], chk_out)
            self.assertEqual(chk_out["pages"][0]["status"], "pass", chk_out)

            exp = _run_cli("export", str(proj), "--format", "pptx")
            self.assertEqual(exp.returncode, 0, exp.stdout + exp.stderr)
            exp_out = json.loads(exp.stdout)
            self.assertTrue(exp_out["ok"], exp_out)

            job_dir = proj / "_internal" / "06_board_output" / exp_out["snapshot_id"]
            conv = json.loads((job_dir / "conversion.json").read_text(encoding="utf-8"))
            self.assertEqual(conv["status"], "ok", conv)
            fallback_ids = {s["slot_id"] for s in conv["pages"][0]["image_fallback_slots"]}
            self.assertEqual(fallback_ids, {"hero_fx"}, conv)

            prs = Presentation(job_dir / "final_deck.pptx")
            slide = prs.slides[0]
            text_runs = "\n".join(s.text_frame.text for s in slide.shapes if s.has_text_frame)
            self.assertIn("Editable Outer Headline", text_runs)
            self.assertIn("Editable Outer Caption", text_runs)
            self.assertNotIn("Rasterized Slot Label", text_runs)

            pics = [s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE]
            self.assertEqual(len(pics), 1)
            self.assertEqual(pics[0].image.blob[:8], b"\x89PNG\r\n\x1a\n")
            self.assertGreater(pics[0].width, 0)
            self.assertGreater(pics[0].height, 0)

    def test_pptx_export_honors_declarative_native_slot_without_chart_engine_special_case(self):
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE

        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from lib.svg_to_ppt import convert_svgs_to_pptx

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            svg_path = root / "p01.svg"
            svg_path.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <defs>\n'
                '    <clipPath id="curvedBarClip"><path d="M0,0L200,0C205,0,210,5,210,10L210,60Z"/></clipPath>\n'
                '  </defs>\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <g data-slot-id="chart_native" data-slot-engine="chart" data-slot-export="native">\n'
                '    <rect x="120" y="240" width="210" height="60" fill="#2158DF" clip-path="url(#curvedBarClip)"/>\n'
                '    <text x="350" y="278" font-family="PingFang SC" font-size="22" fill="#111827">Native Declared Chart</text>\n'
                '  </g>\n'
                '  <g data-slot-id="chart_unmarked" data-slot-engine="chart">\n'
                '    <rect x="120" y="420" width="210" height="60" fill="#2158DF" clip-path="url(#curvedBarClip)"/>\n'
                '    <text x="350" y="458" font-family="PingFang SC" font-size="22" fill="#111827">Unmarked Complex Clip</text>\n'
                '  </g>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            out_pptx = root / "out.pptx"
            report = convert_svgs_to_pptx([svg_path], out_pptx)
            fallback_ids = {s["slot_id"] for s in report["pages"][0]["image_fallback_slots"]}
            # Explicit data-slot-export="native" stays native; unmarked chart with complex clipPath is NOT exempted by engine name
            self.assertNotIn("chart_native", fallback_ids)
            self.assertIn("chart_unmarked", fallback_ids)

            prs = Presentation(out_pptx)
            slide = prs.slides[0]
            all_text = "\n".join(s.text_frame.text for s in slide.shapes if s.has_text_frame)
            self.assertIn("Native Declared Chart", all_text)
            self.assertNotIn("Unmarked Complex Clip", all_text)
            pics = [s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE]
            self.assertEqual(len(pics), 1)


if __name__ == "__main__":
    unittest.main()



