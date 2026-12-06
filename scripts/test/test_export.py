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
                '  <text id="title" data-workbench-id="title" x="100" y="140" font-size="44" font-family="PingFang SC" fill="#111827">🎯 Invalid Emoji</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            exp_res = _run_cli("export", str(proj), "--format", "pptx")
            self.assertNotEqual(exp_res.returncode, 0)
            out = json.loads(exp_res.stdout)
            self.assertFalse(out["ok"])
            self.assertFalse((proj / "final_deck.pptx").exists())

    def test_pdf_export_valid_vector_bytes_page_count_and_zero_font_substitution(self):
        import fitz

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            md = root / "deck.md"
            md.write_text(
                "# Vector Deck\n\n## Slide One\n\nFirst page\n\n## Slide Two\n\nSecond page\n",
                encoding="utf-8",
            )
            proj = root / "pdf-proj"
            init_res = _run_cli("init", str(proj), "--source", str(md), "--width", "1200", "--height", "900")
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
            md = root / "deck.md"
            md.write_text(
                "# Mixed Deck\n\n## Slide One\n\nBody one\n\n## Slide Two\n\nBody two\n",
                encoding="utf-8",
            )
            proj = root / "both-proj"
            init_res = _run_cli("init", str(proj), "--source", str(md))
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

            apply_res = _run_cli("template", "apply", str(proj), "--template-id", "soft-bento")
            self.assertEqual(apply_res.returncode, 0, apply_res.stdout + apply_res.stderr)

            diag_spec = root / "diag.json"
            diag_spec.write_text(
                json.dumps({
                    "slot_id": "arch_01",
                    "engine": "diagram",
                    "mode": "anchored",
                    "nodes": [
                        {"id": "a", "role": "apex", "shape": "pill", "cx": 400, "cy": 380, "w": 280, "h": 96, "label": "Input"},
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



