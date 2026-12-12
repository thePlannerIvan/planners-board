"""Seam 3 tests: Surface Grammar templates, verification gates, list/apply, extract, and pack."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
BOARD_CLI = SKILL_ROOT / "scripts" / "board.py"
TEMPLATES_DIR = SKILL_ROOT / "assets" / "templates"
BUILTIN_IDS = ("editorial-wireframe", "soft-bento", "dark-cockpit")


def _run_cli(*args):
    return subprocess.run(
        [sys.executable, str(BOARD_CLI), *args],
        capture_output=True,
        text=True,
    )


def _parse_json(res):
    try:
        return json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"Expected JSON stdout, got rc={res.returncode}\nstdout={res.stdout!r}\nstderr={res.stderr!r}"
        ) from exc


class TemplateVerifyTests(unittest.TestCase):
    def test_builtin_packs_verify_passes_and_size_is_lean(self):
        res = _run_cli("template", "verify")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        data = _parse_json(res)
        self.assertTrue(data["ok"])
        self.assertEqual(sorted(data["verified"]), sorted(BUILTIN_IDS))

        total_bytes = sum(p.stat().st_size for p in TEMPLATES_DIR.rglob("*") if p.is_file())
        self.assertLess(total_bytes, 2 * 1024 * 1024, f"assets/templates too large: {total_bytes} bytes")
        self.assertEqual(list(TEMPLATES_DIR.rglob(".history")), [])

        for tid in BUILTIN_IDS:
            pack_dir = TEMPLATES_DIR / tid
            spec_lines = (pack_dir / "SPEC.md").read_text(encoding="utf-8").splitlines()
            self.assertGreater(len(spec_lines), 0)
            self.assertLessEqual(len(spec_lines), 40, f"{tid}/SPEC.md exceeds 40 lines")
            layouts_doc = json.loads((pack_dir / "layouts.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(layouts_doc.get("layouts", [])), 6)

    def test_all_builtin_template_layouts_pass_wcag_check_svg_gate_with_zero_false_positives(self):
        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from check_svg import validate_file
        from template_ops import parse_tokens_css

        for tid in BUILTIN_IDS:
            pack_dir = TEMPLATES_DIR / tid
            tokens = parse_tokens_css((pack_dir / "tokens.css").read_text(encoding="utf-8"))
            page_mode = tokens.get("density-default") if tokens.get("density-default") in ("读", "讲") else "读"
            for svg_path in sorted((pack_dir / "layouts").glob("*.svg")):
                rep = validate_file(svg_path, page_mode=page_mode)
                blocking_or_warn = [i for i in rep["issues"] if i["severity"] in ("error", "warning")]
                self.assertEqual(
                    blocking_or_warn,
                    [],
                    f"{tid}/{svg_path.name} failed check_svg gate: {blocking_or_warn}",
                )
                self.assertEqual(rep["status"], "pass", f"{tid}/{svg_path.name}: {rep}")

    def test_verify_rejects_surface_grammar_and_layout_violations(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            src = TEMPLATES_DIR / "editorial-wireframe"
            self.assertTrue(src.is_dir(), f"Missing built-in pack {src}")

            def _make_mutated(name, mutate_fn):
                dst = base / name
                shutil.copytree(src, dst)
                mutate_fn(dst)
                # Re-sign manifest unless testing manifest tampering
                if name != "tampered_manifest":
                    res = _run_cli("template", "verify", str(dst), "--no-manifest")
                else:
                    res = _run_cli("template", "verify", str(dst))
                self.assertNotEqual(res.returncode, 0, f"{name} unexpectedly passed: {res.stdout}")
                payload = _parse_json(res)
                self.assertFalse(payload["ok"])
                return payload

            def _drop_surface_mode(p):
                css = (p / "tokens.css").read_text(encoding="utf-8")
                (p / "tokens.css").write_text(
                    "\n".join(line for line in css.splitlines() if "--surface-mode:" not in line),
                    encoding="utf-8",
                )

            def _drop_accent_ink(p):
                css = (p / "tokens.css").read_text(encoding="utf-8")
                (p / "tokens.css").write_text(
                    "\n".join(line for line in css.splitlines() if "--accent-ink:" not in line),
                    encoding="utf-8",
                )

            def _generic_font_first(p):
                css = (p / "tokens.css").read_text(encoding="utf-8")
                (p / "tokens.css").write_text(
                    css.replace("'Noto Sans SC', 'Source Han Sans SC', 'PingFang SC', sans-serif", "sans-serif"),
                    encoding="utf-8",
                )

            def _undefined_var_in_svg(p):
                svg_path = next((p / "layouts").glob("*.svg"))
                svg = svg_path.read_text(encoding="utf-8")
                svg_path.write_text(svg.replace("var(--accent)", "var(--not-declared-token)"), encoding="utf-8")

            def _duplicate_layout_id(p):
                lp = p / "layouts.json"
                doc = json.loads(lp.read_text(encoding="utf-8"))
                doc["layouts"][1]["layout_id"] = doc["layouts"][0]["layout_id"]
                lp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

            def _spec_too_long(p):
                (p / "SPEC.md").write_text("\n".join(f"- rule {i}" for i in range(41)), encoding="utf-8")

            def _tamper_file(p):
                (p / "SPEC.md").write_text("# Tampered\n\nChanged without updating manifest.\n", encoding="utf-8")

            _make_mutated("missing_surface_mode", _drop_surface_mode)
            _make_mutated("missing_accent_ink", _drop_accent_ink)
            _make_mutated("generic_font_first", _generic_font_first)
            _make_mutated("undefined_var", _undefined_var_in_svg)
            _make_mutated("duplicate_layout_id", _duplicate_layout_id)
            _make_mutated("spec_too_long", _spec_too_long)
            _make_mutated("tampered_manifest", _tamper_file)


class TemplateListAndApplyTests(unittest.TestCase):
    def test_template_list_and_apply_to_initialized_project(self):
        res_list = _run_cli("template", "list")
        self.assertEqual(res_list.returncode, 0, res_list.stdout + res_list.stderr)
        listed = _parse_json(res_list)
        self.assertTrue(listed["ok"])
        self.assertEqual(listed["count"], 3)
        ids = {t["template_id"]: t for t in listed["templates"]}
        self.assertEqual(set(ids), set(BUILTIN_IDS))
        self.assertEqual(ids["soft-bento"]["surface_mode"], "bento")
        self.assertEqual(ids["dark-cockpit"]["surface_mode"], "dark-cockpit")
        self.assertEqual(ids["editorial-wireframe"]["surface_mode"], "wireframe")

        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "board-proj"
            init_res = _run_cli("init", str(proj), "--title", "主题套用测试")
            self.assertEqual(init_res.returncode, 0, init_res.stderr)
            before_svg = (proj / "slides" / "p01.svg").read_text(encoding="utf-8")

            apply_res = _run_cli("template", "apply", str(proj), "--template-id", "soft-bento")
            self.assertEqual(apply_res.returncode, 0, apply_res.stdout + apply_res.stderr)
            applied = _parse_json(apply_res)
            self.assertTrue(applied["ok"])
            self.assertEqual(applied["template_id"], "soft-bento")
            self.assertEqual(applied["surface_mode"], "bento")

            pack_dst = proj / "_internal" / "template_pack"
            self.assertTrue((pack_dst / "tokens.css").is_file())
            self.assertTrue((pack_dst / "SPEC.md").is_file())
            self.assertTrue((pack_dst / "layouts.json").is_file())
            self.assertTrue((pack_dst / "manifest.json").is_file())

            manifest = json.loads((proj / "_internal" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["template"]["template_id"], "soft-bento")
            self.assertEqual(manifest["template"]["surface_mode"], "bento")

            head = json.loads((proj / "_internal" / "store" / "head.json").read_text(encoding="utf-8"))
            self.assertEqual(head["template"]["template_id"], "soft-bento")
            # Applying a theme pack syncs :root tokens without clobbering existing text/elements
            after_svg = (proj / "slides" / "p01.svg").read_text(encoding="utf-8")
            self.assertIn("主题套用测试", after_svg)
            self.assertIn("--surface-mode: bento", after_svg)

            # Applying an unknown template fails cleanly and preserves existing soft-bento pack
            bad_res = _run_cli("template", "apply", str(proj), "--template-id", "no-such-theme")
            self.assertNotEqual(bad_res.returncode, 0)
            bad_data = _parse_json(bad_res)
            self.assertFalse(bad_data["ok"])
            still_manifest = json.loads((proj / "_internal" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(still_manifest["template"]["template_id"], "soft-bento")
            self.assertIn("--surface-mode: bento", (pack_dst / "tokens.css").read_text(encoding="utf-8"))

    def test_template_apply_reskins_existing_slides_root_tokens_nondestructively(self):
        import xml.etree.ElementTree as ET

        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from board_store import commit as store_commit, get_page
        from slot_ops import compute_slot_inner_hash

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            proj = base / "reskin-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Original Title").returncode, 0)
            self.assertEqual(_run_cli("template", "apply", str(proj), "--template-id", "editorial-wireframe").returncode, 0)

            # Add an uploaded image + slot into p01.svg
            upload_img = proj / "_internal" / "uploads" / "photo.png"
            upload_img.parent.mkdir(parents=True, exist_ok=True)
            from PIL import Image
            Image.new("RGB", (40, 20), (0x12, 0x34, 0x56)).save(upload_img)

            p1 = proj / "slides" / "p01.svg"
            p1.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="var(--bg)"/>\n'
                '  <text id="title" data-workbench-id="title" x="96" y="120" font-size="44" fill="var(--ink)">Original Title</text>\n'
                '  <image id="hero" data-workbench-id="hero" x="96" y="180" width="320" height="160" href="../_internal/uploads/photo.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            self.assertEqual(_run_cli("commit", "--root", str(proj), "--page", "p01").returncode, 0)

            # Compile a diagram slot into p01 (injects <defs><style> editorial-wireframe :root + slot <g>)
            diag_spec = base / "diag.json"
            diag_spec.write_text(
                json.dumps(
                    {
                        "slot_id": "arch_01",
                        "engine": "diagram",
                        "mode": "anchored",
                        "nodes": [
                            {"id": "a", "role": "apex", "cx": 480, "cy": 500, "w": 260, "h": 90, "label": "Node Alpha"},
                            {"id": "b", "role": "node", "cx": 980, "cy": 500, "w": 260, "h": 90, "label": "Node Beta"},
                        ],
                        "edges": [{"from": "a", "to": "b", "label": "Flow"}],
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                _run_cli("slot", "diagram", "--project", str(proj), "--spec", str(diag_spec), "--page", "p01").returncode,
                0,
            )
            self.assertEqual(_run_cli("commit", "--root", str(proj), "--page", "p01").returncode, 0)

            # Record human text & asset ledgers via browser edits
            rev1 = get_page(proj, "p01")["revision"]
            store_commit(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_human_1",
                    "page_key": "p01",
                    "base_revision": rev1,
                    "author": "human",
                    "edits": [
                        {"element_id": "title", "kind": "text", "value": "Human Locked Title"},
                        {"element_id": "hero", "kind": "image", "asset_rel": "_internal/uploads/photo.png"},
                    ],
                },
                browser=True,
            )

            before_page = get_page(proj, "p01")
            before_tree = ET.fromstring(p1.read_text(encoding="utf-8"))
            before_slot = next(n for n in before_tree.iter() if n.get("data-slot-id") == "arch_01")
            before_slot_hash = before_slot.get("data-slot-hash")
            before_title_xy = next((n.get("x"), n.get("y")) for n in before_tree.iter() if n.get("id") == "title")

            # Now apply dark-cockpit theme
            res = _run_cli("template", "apply", str(proj), "--template-id", "dark-cockpit")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            receipt = _parse_json(res)
            self.assertTrue(receipt["ok"])
            self.assertIn("p01", receipt.get("reskinned_slides", []))

            # Working slide :root tokens updated to dark-cockpit; text, coordinates, slot markup untouched
            after_text = p1.read_text(encoding="utf-8")
            self.assertIn("--surface-mode: dark-cockpit", after_text)
            self.assertNotIn("--surface-mode: wireframe", after_text)
            after_tree = ET.fromstring(after_text)
            after_title = next(n for n in after_tree.iter() if n.get("id") == "title")
            self.assertEqual("".join(after_title.itertext()), "Human Locked Title")
            self.assertEqual((after_title.get("x"), after_title.get("y")), before_title_xy)
            after_slot = next(n for n in after_tree.iter() if n.get("data-slot-id") == "arch_01")
            self.assertEqual(after_slot.get("data-theme"), "dark-cockpit")
            self.assertEqual(compute_slot_inner_hash(after_slot), after_slot.get("data-slot-hash"))
            self.assertNotEqual(after_slot.get("data-slot-hash"), before_slot_hash)

            # Store head, ledgers, and inline_svg are synced
            st = store_commit(proj, {"op": "state"})
            self.assertEqual(st["dirty_working_pages"], [])
            self.assertTrue((st.get("theme_visual_audit") or {}).get("pending"))
            after_page = get_page(proj, "p01")
            self.assertEqual(after_page["human_text_ledger"], before_page["human_text_ledger"])
            self.assertEqual(after_page["human_asset_ledger"], before_page["human_asset_ledger"])
            self.assertEqual(store_commit(proj, {"op": "get", "page_key": "p01"})["inline_svg"].count("var(--"), 0)

            # Re-compiling the same slot still passes dirty-slot guard without --force
            res_slot2 = _run_cli("slot", "diagram", "--project", str(proj), "--spec", str(diag_spec), "--page", "p01")
            self.assertEqual(res_slot2.returncode, 0, res_slot2.stdout + res_slot2.stderr)


class TemplateExtractTests(unittest.TestCase):
    def test_template_extract_from_image_dir_pptx_and_pdf(self):
        from PIL import Image, ImageDraw
        import fitz
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.util import Inches, Pt

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)

            # 1. Synthetic image directory
            img_dir = root / "ref_imgs"
            img_dir.mkdir()
            for idx, accent in enumerate(((0xB8, 0x29, 0x2F), (0x25, 0x63, 0xEB), (0x14, 0x14, 0x14)), start=1):
                canvas = Image.new("RGB", (320, 180), (0xF7, 0xF7, 0xF5))
                draw = ImageDraw.Draw(canvas)
                draw.rectangle([20, 20, 180, 100], fill=accent)
                draw.rectangle([20, 120, 280, 150], fill=(0x14, 0x14, 0x14))
                canvas.save(img_dir / f"slide_{idx:02d}.png")

            proj_img = root / "proj_img"
            res_img = _run_cli("template", "extract", str(img_dir), "--project", str(proj_img))
            self.assertEqual(res_img.returncode, 0, res_img.stdout + res_img.stderr)
            out_img = _parse_json(res_img)
            self.assertTrue(out_img["ok"])
            self.assertEqual(out_img["slide_count"], 3)
            vis_img = proj_img / "_internal" / "template_visuals"
            self.assertTrue((vis_img / "contact_sheet.png").is_file())
            self.assertTrue((vis_img / "extraction_facts.json").is_file())
            self.assertEqual(list(proj_img.rglob("*.html")), [])
            facts_img = json.loads((vis_img / "extraction_facts.json").read_text(encoding="utf-8"))
            self.assertEqual(facts_img["slide_count"], 3)
            self.assertEqual(facts_img["source_kind"], "images")
            self.assertTrue(facts_img["visual_palette_sampling"]["dominant_light_surfaces"])
            self.assertTrue(facts_img["visual_palette_sampling"]["dominant_saturated_accents"])

            # 2. Synthetic PPTX
            pptx_path = root / "deck.pptx"
            prs = Presentation()
            prs.slide_width = Inches(13.333)
            prs.slide_height = Inches(7.5)
            blank = prs.slide_layouts[6]
            for idx in range(2):
                slide = prs.slides.add_slide(blank)
                box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(8), Inches(1.5))
                run = box.text_frame.paragraphs[0].add_run()
                run.text = f"战略主旨 {idx + 1}"
                run.font.name = "Noto Sans SC"
                run.font.size = Pt(28)
                run.font.color.rgb = RGBColor(0x11, 0x18, 0x27)
                badge = slide.shapes.add_shape(1, Inches(1), Inches(3), Inches(3), Inches(1))
                badge.fill.solid()
                badge.fill.fore_color.rgb = RGBColor(0x25, 0x63, 0xEB)
            prs.save(pptx_path)

            proj_pptx = root / "proj_pptx"
            res_pptx = _run_cli("template", "extract", str(pptx_path), "--project", str(proj_pptx))
            self.assertEqual(res_pptx.returncode, 0, res_pptx.stdout + res_pptx.stderr)
            out_pptx = _parse_json(res_pptx)
            self.assertTrue(out_pptx["ok"])
            self.assertEqual(out_pptx["slide_count"], 2)
            vis_pptx = proj_pptx / "_internal" / "template_visuals"
            self.assertTrue((vis_pptx / "contact_sheet.png").is_file())
            facts_pptx = json.loads((vis_pptx / "extraction_facts.json").read_text(encoding="utf-8"))
            self.assertEqual(facts_pptx["source_kind"], "pptx")
            self.assertEqual(facts_pptx["slide_count"], 2)
            font_names = [f["font_family"] for f in facts_pptx["visible_typography_stats"]["font_families"]]
            self.assertIn("Noto Sans SC", font_names)
            self.assertEqual(list(proj_pptx.rglob("*.html")), [])

            # 3. Synthetic PDF
            pdf_path = root / "sample.pdf"
            doc = fitz.open()
            for idx in range(2):
                page = doc.new_page(width=960, height=540)
                page.draw_rect(fitz.Rect(40, 40, 260, 140), color=(0.72, 0.16, 0.18), fill=(0.72, 0.16, 0.18))
                page.insert_text((48, 220), f"Quarterly Summary {idx + 1}", fontsize=24, color=(0.08, 0.08, 0.08))
            doc.save(str(pdf_path))
            doc.close()

            proj_pdf = root / "proj_pdf"
            res_pdf = _run_cli("template", "extract", str(pdf_path), "--project", str(proj_pdf))
            self.assertEqual(res_pdf.returncode, 0, res_pdf.stdout + res_pdf.stderr)
            out_pdf = _parse_json(res_pdf)
            self.assertTrue(out_pdf["ok"])
            self.assertEqual(out_pdf["slide_count"], 2)
            vis_pdf = proj_pdf / "_internal" / "template_visuals"
            self.assertTrue((vis_pdf / "contact_sheet.png").is_file())
            facts_pdf = json.loads((vis_pdf / "extraction_facts.json").read_text(encoding="utf-8"))
            self.assertEqual(facts_pdf["source_kind"], "pdf")
            self.assertEqual(facts_pdf["slide_count"], 2)


class TemplatePackTests(unittest.TestCase):
    def test_template_pack_roundtrip_without_category_cap_and_rejects_invalid(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            lib_dir = root / "lib"
            lib_dir.mkdir()
            src_pack = root / "authored-pack"
            shutil.copytree(TEMPLATES_DIR / "editorial-wireframe", src_pack)
            # Remove manifest.json & previews/ to verify pack generates both and signs hashes
            (src_pack / "manifest.json").unlink()
            shutil.rmtree(src_pack / "previews")
            # Add a 7th orthogonal layout to confirm no fixed layout category cap
            extra_svg = (src_pack / "layouts" / "spotlight-manifesto.svg").read_text(encoding="utf-8")
            (src_pack / "layouts" / "roadmap-timeline.svg").write_text(extra_svg, encoding="utf-8")
            layouts_doc = json.loads((src_pack / "layouts.json").read_text(encoding="utf-8"))
            layouts_doc["layouts"].append(
                {
                    "layout_id": "roadmap-timeline",
                    "family": "chronological-milestone",
                    "use_for": "阶段里程碑与演进路线",
                    "svg": "layouts/roadmap-timeline.svg",
                    "preview": "previews/roadmap-timeline.jpg",
                }
            )
            (src_pack / "layouts.json").write_text(json.dumps(layouts_doc, ensure_ascii=False, indent=2), encoding="utf-8")

            res_pack = _run_cli(
                "template", "pack", str(src_pack),
                "--template-id", "custom-seven",
                "--library-dir", str(lib_dir),
            )
            self.assertEqual(res_pack.returncode, 0, res_pack.stdout + res_pack.stderr)
            packed = _parse_json(res_pack)
            self.assertTrue(packed["ok"])
            self.assertEqual(packed["template_id"], "custom-seven")
            self.assertEqual(packed["layout_count"], 7)

            res_verify = _run_cli("template", "verify", "--library-dir", str(lib_dir))
            self.assertEqual(res_verify.returncode, 0, res_verify.stdout + res_verify.stderr)

            # Without --replace, re-packing existing ID must be rejected
            res_dup = _run_cli(
                "template", "pack", str(src_pack),
                "--template-id", "custom-seven",
                "--library-dir", str(lib_dir),
            )
            self.assertNotEqual(res_dup.returncode, 0)
            self.assertFalse(_parse_json(res_dup)["ok"])

            # With --replace, re-packing succeeds
            res_rep = _run_cli(
                "template", "pack", str(src_pack),
                "--template-id", "custom-seven",
                "--replace",
                "--library-dir", str(lib_dir),
            )
            self.assertEqual(res_rep.returncode, 0, res_rep.stdout + res_rep.stderr)

            # Reject packing a folder containing .history/
            bad_pack = root / "bad-pack"
            shutil.copytree(src_pack, bad_pack)
            (bad_pack / ".history").mkdir()
            (bad_pack / ".history" / "old.svg").write_text("<svg/>", encoding="utf-8")
            res_bad = _run_cli(
                "template", "pack", str(bad_pack),
                "--template-id", "should-fail",
                "--library-dir", str(lib_dir),
            )
            self.assertNotEqual(res_bad.returncode, 0)
            self.assertFalse(_parse_json(res_bad)["ok"])
            self.assertFalse((lib_dir / "should-fail").exists())

    def test_builtin_templates_ban_thin_decorative_accent_strips(self):
        import xml.etree.ElementTree as ET

        for tid in BUILTIN_IDS:
            for svg_path in sorted((TEMPLATES_DIR / tid / "layouts").glob("*.svg")):
                tree = ET.parse(svg_path)
                for node in tree.iter():
                    if node.tag.split("}")[-1] == "rect":
                        w = float(node.get("width", "999"))
                        h = float(node.get("height", "999"))
                        self.assertGreater(w, 12.0, f"{svg_path} has thin decorative rect width={w}")
                        self.assertGreater(h, 12.0, f"{svg_path} has thin decorative rect height={h}")

    def test_instant_reskin_recompiles_clean_slots_protects_dirty_slots_and_sets_audit(self):
        import xml.etree.ElementTree as ET

        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from board_store import commit as store_commit, get_page
        from slot_ops import compute_slot_inner_hash

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            proj = base / "instant-reskin-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Reskin Check").returncode, 0)
            self.assertEqual(_run_cli("template", "apply", str(proj), "--template-id", "editorial-wireframe").returncode, 0)

            p1 = proj / "slides" / "p01.svg"
            p1.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="var(--bg)"/>\n'
                '  <text x="96" y="120" font-size="40" fill="var(--ink)">Reskin Check</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            self.assertEqual(_run_cli("commit", "--root", str(proj), "--page", "p01").returncode, 0)

            clean_spec = base / "clean_diag.json"
            clean_spec.write_text(
                json.dumps(
                    {
                        "slot_id": "clean_diag",
                        "engine": "diagram",
                        "mode": "anchored",
                        "nodes": [
                            {"id": "apex", "role": "apex", "shape": "ellipse", "cx": 500, "cy": 360, "w": 360, "h": 100, "label": "Hub"},
                            {"id": "leaf", "role": "node", "shape": "rect", "cx": 500, "cy": 640, "w": 320, "h": 96, "label": "Leaf"},
                        ],
                        "edges": [{"from": "apex", "to": "leaf", "label": "Go"}],
                    }
                ),
                encoding="utf-8",
            )
            dirty_spec = base / "dirty_diag.json"
            dirty_spec.write_text(
                json.dumps(
                    {
                        "slot_id": "dirty_diag",
                        "engine": "diagram",
                        "mode": "anchored",
                        "nodes": [
                            {"id": "d1", "role": "apex", "shape": "ellipse", "cx": 1280, "cy": 360, "w": 360, "h": 100, "label": "Original Dirty Label"},
                            {"id": "d2", "role": "node", "shape": "rect", "cx": 1280, "cy": 640, "w": 320, "h": 96, "label": "Target"},
                        ],
                        "edges": [{"from": "d1", "to": "d2"}],
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(_run_cli("slot", "diagram", "--project", str(proj), "--spec", str(clean_spec), "--page", "p01").returncode, 0)
            self.assertEqual(_run_cli("slot", "diagram", "--project", str(proj), "--spec", str(dirty_spec), "--page", "p01").returncode, 0)
            self.assertEqual(_run_cli("commit", "--root", str(proj), "--page", "p01").returncode, 0)

            # Verify mirrored slot specs exist
            self.assertTrue((proj / "_internal" / "slots" / "p01" / "clean_diag.json").is_file())
            self.assertTrue((proj / "_internal" / "slots" / "p01" / "dirty_diag.json").is_file())

            # In editorial-wireframe, clean_diag apex is <ellipse>
            tree0 = ET.fromstring(p1.read_text(encoding="utf-8"))
            clean_g0 = next(n for n in tree0.iter() if n.get("data-slot-id") == "clean_diag")
            self.assertTrue(any(n.tag.split("}")[-1] == "ellipse" for n in clean_g0.iter()))

            # Mark dirty_diag dirty via human text edit without changing data-slot-hash
            dirty_g0 = next(n for n in tree0.iter() if n.get("data-slot-id") == "dirty_diag")
            dirty_text = next(n for n in dirty_g0.iter() if n.tag.split("}")[-1] == "text")
            dirty_text.text = "Human Tweaked Slot Label"
            p1.write_text(ET.tostring(tree0, encoding="utf-8").decode("utf-8"), encoding="utf-8")
            self.assertEqual(_run_cli("commit", "--root", str(proj), "--page", "p01").returncode, 0)

            # Browser apply_theme -> soft-bento: clean_diag becomes pill (<rect>), dirty_diag protected!
            res = store_commit(proj, {"op": "apply_theme", "operation_id": "op_browser_theme_1", "template_id": "soft-bento"}, browser=True)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res.get("llm_calls"), 0)
            self.assertIn("p01/clean_diag", res.get("recompiled_slots", []))
            self.assertIn("p01/dirty_diag", res.get("dirty_slots_protected", []))
            self.assertTrue((res.get("theme_visual_audit") or {}).get("pending"))

            tree1 = ET.fromstring(get_page(proj, "p01")["svg"])
            clean_g1 = next(n for n in tree1.iter() if n.get("data-slot-id") == "clean_diag")
            self.assertEqual(clean_g1.get("data-theme"), "soft-bento")
            self.assertFalse(any(n.tag.split("}")[-1] == "ellipse" for n in clean_g1.iter()))
            self.assertEqual(compute_slot_inner_hash(clean_g1), clean_g1.get("data-slot-hash"))

            dirty_g1 = next(n for n in tree1.iter() if n.get("data-slot-id") == "dirty_diag")
            self.assertIn("Human Tweaked Slot Label", "".join(dirty_g1.itertext()))

            # Explicit force_recompile_slot updates dirty_diag to soft-bento and refreshes hash
            forced = store_commit(
                proj,
                {"op": "force_recompile_slot", "operation_id": "op_force_1", "page_key": "p01", "slot_id": "dirty_diag"},
                browser=True,
            )
            self.assertTrue(forced["ok"], forced)
            tree2 = ET.fromstring(get_page(proj, "p01")["svg"])
            dirty_g2 = next(n for n in tree2.iter() if n.get("data-slot-id") == "dirty_diag")
            self.assertEqual(dirty_g2.get("data-theme"), "soft-bento")
            self.assertEqual(compute_slot_inner_hash(dirty_g2), dirty_g2.get("data-slot-hash"))


if __name__ == "__main__":
    unittest.main()
