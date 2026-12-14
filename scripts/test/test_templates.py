"""Seam 3 tests: decoupled Surface Grammar themes, shared Golden Layouts, `board theme` CLI, legacy fallback, and audit-done."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
BOARD_CLI = SKILL_ROOT / "scripts" / "board.py"
THEMES_DIR = SKILL_ROOT / "assets" / "themes"
LAYOUTS_DIR = SKILL_ROOT / "assets" / "layouts"
LEGACY_TEMPLATES_DIR = SKILL_ROOT / "assets" / "templates"
BUILTIN_IDS = ("editorial-wireframe", "soft-bento", "dark-cockpit")
EXPECTED_GEOMETRY_TOKENS = (
    "bar-radius",
    "grid-opacity",
    "node-radius",
    "node-stroke-width",
    "quadrant-tint-opacity",
)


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


class ThemeAndLayoutVerifyTests(unittest.TestCase):
    def test_builtin_themes_and_shared_layouts_are_physically_decoupled_with_zero_jpegs(self):
        self.assertFalse(LEGACY_TEMPLATES_DIR.exists(), "Legacy assets/templates/ must be deleted")
        self.assertTrue(THEMES_DIR.is_dir(), "Missing assets/themes/")
        self.assertTrue(LAYOUTS_DIR.is_dir(), "Missing assets/layouts/")

        res = _run_cli("theme", "verify")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        data = _parse_json(res)
        self.assertTrue(data["ok"])
        self.assertEqual(sorted(data["verified"]), sorted(BUILTIN_IDS))
        self.assertTrue(data["layouts"]["ok"])
        self.assertEqual(data["layouts"]["layout_count"], 6)

        # Zero static JPEG previews and zero .history directories anywhere under themes or layouts
        for root_dir in (THEMES_DIR, LAYOUTS_DIR):
            self.assertEqual(list(root_dir.rglob("*.jpg")), [])
            self.assertEqual(list(root_dir.rglob("*.jpeg")), [])
            self.assertEqual(list(root_dir.rglob(".history")), [])

        total_bytes = sum(
            p.stat().st_size for d in (THEMES_DIR, LAYOUTS_DIR) for p in d.rglob("*") if p.is_file()
        )
        self.assertLess(total_bytes, 200 * 1024, f"Decoupled themes+layouts too large: {total_bytes} bytes")

        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from template_ops import parse_tokens_css

        for tid in BUILTIN_IDS:
            theme_dir = THEMES_DIR / tid
            self.assertEqual(
                sorted(p.name for p in theme_dir.iterdir()),
                ["SPEC.md", "manifest.json", "tokens.css"],
                f"{tid} must contain only pure visual-identity files",
            )
            spec_lines = (theme_dir / "SPEC.md").read_text(encoding="utf-8").splitlines()
            self.assertGreater(len(spec_lines), 0)
            self.assertLessEqual(len(spec_lines), 40, f"{tid}/SPEC.md exceeds 40 lines")

            manifest = json.loads((theme_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["contract"], "surface-grammar-theme/2")
            self.assertEqual(sorted(manifest["files"].keys()), ["SPEC.md", "tokens.css"])

            tokens = parse_tokens_css((theme_dir / "tokens.css").read_text(encoding="utf-8"))
            for tok in EXPECTED_GEOMETRY_TOKENS:
                self.assertIn(tok, tokens, f"{tid}/tokens.css missing --{tok}")

        layouts_doc = json.loads((LAYOUTS_DIR / "layouts.json").read_text(encoding="utf-8"))
        self.assertEqual(layouts_doc["contract"], "golden-layouts/2")
        self.assertNotIn("theme_id", layouts_doc)
        self.assertEqual(len(layouts_doc["layouts"]), 6)
        for item in layouts_doc["layouts"]:
            self.assertNotIn("preview", item)
            self.assertTrue((LAYOUTS_DIR / item["svg"]).is_file())

    def test_all_shared_layouts_pass_check_svg_gate_across_every_builtin_theme(self):
        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from check_svg import validate_file
        from template_ops import parse_tokens_css

        svg_files = sorted(LAYOUTS_DIR.glob("*.svg"))
        self.assertEqual(len(svg_files), 6)

        for tid in BUILTIN_IDS:
            css_text = (THEMES_DIR / tid / "tokens.css").read_text(encoding="utf-8")
            tokens = parse_tokens_css(css_text)
            page_mode = tokens.get("density-default") if tokens.get("density-default") in ("读", "讲") else "读"
            for svg_path in svg_files:
                rep = validate_file(svg_path, page_mode=page_mode, tokens_css=css_text)
                blocking_or_warn = [i for i in rep["issues"] if i["severity"] in ("error", "warning")]
                self.assertEqual(
                    blocking_or_warn,
                    [],
                    f"{tid}/{svg_path.name} failed check_svg gate: {blocking_or_warn}",
                )
                self.assertEqual(rep["status"], "pass", f"{tid}/{svg_path.name}: {rep}")

        # Direct check_svg without explicit tokens_css also resolves default theme tokens for assets/layouts/*.svg
        direct_rep = validate_file(svg_files[0])
        self.assertEqual(direct_rep["status"], "pass", direct_rep)

    def test_verify_rejects_theme_and_shared_layout_violations(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            src_theme = THEMES_DIR / "editorial-wireframe"
            self.assertTrue(src_theme.is_dir(), f"Missing built-in theme {src_theme}")

            def _make_mutated_theme(name, mutate_fn, *, check_manifest=False):
                dst = base / name
                shutil.copytree(src_theme, dst)
                mutate_fn(dst)
                args = ["theme", "verify", str(dst)]
                if not check_manifest:
                    args.append("--no-manifest")
                res = _run_cli(*args)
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

            def _bad_grid_opacity(p):
                css = (p / "tokens.css").read_text(encoding="utf-8")
                (p / "tokens.css").write_text(
                    css.replace("--grid-opacity: 0.6;", "--grid-opacity: 1.5;"),
                    encoding="utf-8",
                )

            def _spec_too_long(p):
                (p / "SPEC.md").write_text("\n".join(f"- rule {i}" for i in range(41)), encoding="utf-8")

            def _tamper_file(p):
                (p / "SPEC.md").write_text("# Tampered\n\nChanged without updating manifest.\n", encoding="utf-8")

            def _stray_jpg_in_theme(p):
                (p / "preview.jpg").write_bytes(b"fake-jpg")

            _make_mutated_theme("missing_surface_mode", _drop_surface_mode)
            _make_mutated_theme("missing_accent_ink", _drop_accent_ink)
            _make_mutated_theme("generic_font_first", _generic_font_first)
            _make_mutated_theme("bad_grid_opacity", _bad_grid_opacity)
            _make_mutated_theme("spec_too_long", _spec_too_long)
            _make_mutated_theme("stray_jpg", _stray_jpg_in_theme)
            _make_mutated_theme("tampered_manifest", _tamper_file, check_manifest=True)

            # Shared layout catalog violation checks via --layouts-dir
            def _make_mutated_layouts(name, mutate_fn):
                dst_layouts = base / f"layouts_{name}"
                shutil.copytree(LAYOUTS_DIR, dst_layouts)
                mutate_fn(dst_layouts)
                res = _run_cli("theme", "verify", "--layouts-dir", str(dst_layouts))
                self.assertNotEqual(res.returncode, 0, f"layouts/{name} unexpectedly passed: {res.stdout}")
                payload = _parse_json(res)
                self.assertFalse(payload["ok"])
                return payload

            def _undefined_var(ldir):
                svg_path = next(ldir.glob("*.svg"))
                svg_path.write_text(
                    svg_path.read_text(encoding="utf-8").replace("var(--accent)", "var(--not-declared-token)"),
                    encoding="utf-8",
                )

            def _duplicate_layout_id(ldir):
                lp = ldir / "layouts.json"
                doc = json.loads(lp.read_text(encoding="utf-8"))
                doc["layouts"][1]["layout_id"] = doc["layouts"][0]["layout_id"]
                lp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

            def _thin_accent_strip(ldir):
                svg_path = ldir / "spotlight-manifesto.svg"
                txt = svg_path.read_text(encoding="utf-8")
                svg_path.write_text(
                    txt.replace("</svg>", '  <rect x="96" y="180" width="6" height="240" fill="var(--accent)"/>\n</svg>'),
                    encoding="utf-8",
                )

            def _forbidden_preview_field(ldir):
                lp = ldir / "layouts.json"
                doc = json.loads(lp.read_text(encoding="utf-8"))
                doc["layouts"][0]["preview"] = "previews/spotlight-manifesto.jpg"
                lp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

            _make_mutated_layouts("undefined_var", _undefined_var)
            _make_mutated_layouts("duplicate_layout_id", _duplicate_layout_id)
            _make_mutated_layouts("thin_strip", _thin_accent_strip)
            _make_mutated_layouts("preview_field", _forbidden_preview_field)


class ThemeListApplyAndLegacyFallbackTests(unittest.TestCase):
    def test_theme_list_and_apply_to_initialized_project_and_no_layout_cli(self):
        # Old `template` subcommand and unwanted `layout` subcommand do not exist
        self.assertNotEqual(_run_cli("template", "--help").returncode, 0)
        self.assertNotEqual(_run_cli("layout", "--help").returncode, 0)

        res_list = _run_cli("theme", "list")
        self.assertEqual(res_list.returncode, 0, res_list.stdout + res_list.stderr)
        listed = _parse_json(res_list)
        self.assertTrue(listed["ok"])
        self.assertEqual(listed["count"], 3)
        self.assertEqual(listed["layout_count"], 6)
        ids = {t["theme_id"]: t for t in listed["themes"]}
        self.assertEqual(set(ids), set(BUILTIN_IDS))
        self.assertEqual(ids["soft-bento"]["surface_mode"], "bento")
        self.assertEqual(ids["dark-cockpit"]["surface_mode"], "dark-cockpit")
        self.assertEqual(ids["editorial-wireframe"]["surface_mode"], "wireframe")

        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "board-proj"
            init_res = _run_cli("init", str(proj), "--title", "主题套用测试")
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            apply_res = _run_cli("theme", "apply", str(proj), "--theme-id", "soft-bento")
            self.assertEqual(apply_res.returncode, 0, apply_res.stdout + apply_res.stderr)
            applied = _parse_json(apply_res)
            self.assertTrue(applied["ok"])
            self.assertEqual(applied["theme_id"], "soft-bento")
            self.assertEqual(applied["surface_mode"], "bento")

            theme_dst = proj / "_internal" / "theme"
            self.assertTrue((theme_dst / "tokens.css").is_file())
            self.assertTrue((theme_dst / "SPEC.md").is_file())
            self.assertTrue((theme_dst / "manifest.json").is_file())
            self.assertFalse((theme_dst / "layouts.json").exists())
            self.assertFalse((theme_dst / "previews").exists())

            manifest = json.loads((proj / "_internal" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["theme"]["theme_id"], "soft-bento")
            self.assertEqual(manifest["theme"]["tokens_path"], "_internal/theme/tokens.css")

            head = json.loads((proj / "_internal" / "store" / "head.json").read_text(encoding="utf-8"))
            self.assertEqual(head["theme"]["theme_id"], "soft-bento")
            after_svg = (proj / "slides" / "p01.svg").read_text(encoding="utf-8")
            self.assertIn("主题套用测试", after_svg)
            self.assertIn("--surface-mode: bento", after_svg)

            # Applying an unknown theme fails cleanly and preserves existing soft-bento theme
            bad_res = _run_cli("theme", "apply", str(proj), "--theme-id", "no-such-theme")
            self.assertNotEqual(bad_res.returncode, 0)
            self.assertFalse(_parse_json(bad_res)["ok"])
            still_manifest = json.loads((proj / "_internal" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(still_manifest["theme"]["theme_id"], "soft-bento")
            self.assertIn("--surface-mode: bento", (theme_dst / "tokens.css").read_text(encoding="utf-8"))

    def test_dead_template_shims_feedback_staging_and_dual_writes_are_retired(self):
        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        import board_store
        import template_ops

        # Dead module-level legacy aliases must be absent from template_ops
        for dead_alias in (
            "verify_pack",
            "list_templates",
            "apply_template_locked",
            "apply_template",
            "pack_template",
            "DEFAULT_LIBRARY_DIR",
            "PACK_CONTRACT",
        ):
            self.assertFalse(hasattr(template_ops, dead_alias), f"Dead legacy alias must be deleted: {dead_alias}")

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            proj = base / "no-legacy-shims"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Canonical Theme Only").returncode, 0)

            # Dead --template-id CLI aliases on theme apply / theme pack are rejected
            self.assertNotEqual(_run_cli("theme", "apply", str(proj), "--template-id", "soft-bento").returncode, 0)
            self.assertNotEqual(_run_cli("theme", "pack", str(THEMES_DIR / "soft-bento"), "--template-id", "dup-theme").returncode, 0)

            # Canonical theme apply writes ONLY manifest["theme"] and head["theme"] (no dual-write "template")
            res = _run_cli("theme", "apply", str(proj), "--theme-id", "soft-bento")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            manifest = json.loads((proj / "_internal" / "manifest.json").read_text(encoding="utf-8"))
            head = json.loads((proj / "_internal" / "store" / "head.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["theme"]["theme_id"], "soft-bento")
            self.assertNotIn("template", manifest)
            self.assertEqual(head["theme"]["theme_id"], "soft-bento")
            self.assertNotIn("template", head)

            # feedback() rejects dead template_id staging and never writes template_id onto tasks
            rev1 = head["pages"]["p01"]["revision"]
            bad_fb = board_store.commit(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_dead_tpl_fb",
                    "scope": "deck",
                    "template_id": "dark-cockpit",
                    "pages": {"p01": {"revision": rev1, "feedback": ""}},
                },
                browser=True,
            )
            self.assertFalse(bad_fb["ok"], bad_fb)
            self.assertEqual(bad_fb["code"], "invalid_feedback", bad_fb)

            ok_fb = board_store.commit(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_clean_fb",
                    "scope": "page",
                    "pages": {"p01": {"revision": rev1, "feedback": "Tighten spacing"}},
                },
                browser=True,
            )
            st = board_store.commit(proj, {"op": "state"})
            self.assertNotIn("template_id", st["tasks"][ok_fb["task_id"]])

            # Silent read-only reading of legacy manifest["template"] still populates from_theme on upgrade
            leg_proj = base / "legacy-manifest-key"
            self.assertEqual(_run_cli("init", str(leg_proj), "--title", "Legacy Manifest").returncode, 0)
            mpath = leg_proj / "_internal" / "manifest.json"
            mdata = json.loads(mpath.read_text(encoding="utf-8"))
            mdata["template"] = {"template_id": "dark-cockpit"}
            mpath.write_text(json.dumps(mdata, ensure_ascii=False, indent=2), encoding="utf-8")
            up = _run_cli("theme", "apply", str(leg_proj), "--theme-id", "soft-bento")
            self.assertEqual(up.returncode, 0, up.stdout + up.stderr)
            up_out = _parse_json(up)
            self.assertEqual(up_out["theme_visual_audit"]["from_theme"], "dark-cockpit")
            self.assertEqual(up_out["theme_visual_audit"]["to_theme"], "soft-bento")

    def test_theme_apply_reskins_existing_slides_root_tokens_nondestructively(self):
        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from board_store import commit as store_commit, get_page
        from slot_ops import compute_slot_inner_hash

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            proj = base / "reskin-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Original Title").returncode, 0)
            self.assertEqual(_run_cli("theme", "apply", str(proj), "--theme-id", "editorial-wireframe").returncode, 0)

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

            diag_spec = base / "diag.json"
            diag_spec.write_text(
                json.dumps(
                    {
                        "slot_id": "arch_01",
                        "engine": "diagram",
                        "mode": "anchored",
                        "nodes": [
                            {"id": "a", "role": "hub", "cx": 480, "cy": 500, "w": 260, "h": 90, "label": "Node Alpha"},
                            {"id": "b", "role": "node", "cx": 980, "cy": 500, "w": 260, "h": 90, "label": "Node Beta"},
                        ],
                        "edges": [{"from": "a", "to": "b", "label": "Flow"}],
                    }
                ),
                encoding="utf-8",
            )
            slot_res = _run_cli("slot", "diagram", "--project", str(proj), "--spec", str(diag_spec), "--page", "p01")
            self.assertEqual(slot_res.returncode, 0, slot_res.stdout + slot_res.stderr)
            self.assertEqual(_run_cli("commit", "--root", str(proj), "--page", "p01").returncode, 0)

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

            res = _run_cli("theme", "apply", str(proj), "--theme-id", "dark-cockpit")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            receipt = _parse_json(res)
            self.assertTrue(receipt["ok"])
            self.assertIn("p01", receipt.get("reskinned_slides", []))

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

            st = store_commit(proj, {"op": "state"})
            self.assertEqual(st["dirty_working_pages"], [])
            self.assertTrue((st.get("theme_visual_audit") or {}).get("pending"))
            after_page = get_page(proj, "p01")
            self.assertEqual(after_page["human_text_ledger"], before_page["human_text_ledger"])
            self.assertEqual(after_page["human_asset_ledger"], before_page["human_asset_ledger"])
            self.assertEqual(store_commit(proj, {"op": "get", "page_key": "p01"})["inline_svg"].count("var(--"), 0)

            res_slot2 = _run_cli("slot", "diagram", "--project", str(proj), "--spec", str(diag_spec), "--page", "p01")
            self.assertEqual(res_slot2.returncode, 0, res_slot2.stdout + res_slot2.stderr)

    def test_legacy_template_pack_readonly_fallback_across_slot_store_and_upgrade(self):
        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from slot_ops import resolve_theme_path
        from template_ops import resolve_project_theme_dir

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            proj = base / "legacy-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Legacy Pack Project").returncode, 0)

            # Simulate a v1 project that only has _internal/template_pack/ (no _internal/theme/)
            legacy_pack = proj / "_internal" / "template_pack"
            legacy_pack.mkdir(parents=True, exist_ok=True)
            shutil.copy2(THEMES_DIR / "dark-cockpit" / "tokens.css", legacy_pack / "tokens.css")
            shutil.copy2(THEMES_DIR / "dark-cockpit" / "SPEC.md", legacy_pack / "SPEC.md")
            (legacy_pack / "manifest.json").write_text(
                json.dumps(
                    {
                        "contract": "surface-grammar-pack/1",
                        "template_id": "dark-cockpit",
                        "label": "暗色座舱",
                        "surface_mode": "dark-cockpit",
                        "pack_sha256": "legacy1234",
                        "files": {},
                    }
                ),
                encoding="utf-8",
            )
            self.assertFalse((proj / "_internal" / "theme").exists())

            resolved_dir, is_legacy = resolve_project_theme_dir(proj)
            self.assertEqual(resolved_dir, legacy_pack.resolve())
            self.assertTrue(is_legacy)
            self.assertEqual(resolve_theme_path(proj), (legacy_pack / "tokens.css").resolve())

            # Slot compilation silently picks up legacy _internal/template_pack/tokens.css
            diag_spec = base / "legacy_diag.json"
            diag_spec.write_text(
                json.dumps(
                    {
                        "slot_id": "leg_diag",
                        "engine": "diagram",
                        "mode": "anchored",
                        "nodes": [
                            {"id": "a", "role": "hub", "cx": 480, "cy": 500, "w": 260, "h": 90, "label": "Alpha"},
                            {"id": "b", "role": "node", "cx": 960, "cy": 500, "w": 260, "h": 90, "label": "Beta"},
                        ],
                        "edges": [{"from": "a", "to": "b"}],
                    }
                ),
                encoding="utf-8",
            )
            slot_res = _run_cli("slot", "diagram", "--project", str(proj), "--spec", str(diag_spec), "--page", "p01")
            self.assertEqual(slot_res.returncode, 0, slot_res.stdout + slot_res.stderr)
            self.assertEqual(_parse_json(slot_res)["theme"], "dark-cockpit")

            # Applying a v2 theme installs _internal/theme/ which takes precedence over legacy pack
            up_res = _run_cli("theme", "apply", str(proj), "--theme-id", "soft-bento")
            self.assertEqual(up_res.returncode, 0, up_res.stdout + up_res.stderr)
            resolved_dir2, is_legacy2 = resolve_project_theme_dir(proj)
            self.assertEqual(resolved_dir2, (proj / "_internal" / "theme").resolve())
            self.assertFalse(is_legacy2)
            self.assertEqual(resolve_theme_path(proj), (proj / "_internal" / "theme" / "tokens.css").resolve())


class ThemeExtractTests(unittest.TestCase):
    def test_theme_extract_from_image_dir_pptx_and_pdf(self):
        from PIL import Image, ImageDraw
        import fitz
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.util import Inches, Pt

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)

            img_dir = root / "ref_imgs"
            img_dir.mkdir()
            for idx, accent in enumerate(((0xB8, 0x29, 0x2F), (0x25, 0x63, 0xEB), (0x14, 0x14, 0x14)), start=1):
                canvas = Image.new("RGB", (320, 180), (0xF7, 0xF7, 0xF5))
                draw = ImageDraw.Draw(canvas)
                draw.rectangle([20, 20, 180, 100], fill=accent)
                draw.rectangle([20, 120, 280, 150], fill=(0x14, 0x14, 0x14))
                canvas.save(img_dir / f"slide_{idx:02d}.png")

            proj_img = root / "proj_img"
            res_img = _run_cli("theme", "extract", str(img_dir), "--project", str(proj_img))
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
            res_pptx = _run_cli("theme", "extract", str(pptx_path), "--project", str(proj_pptx))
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

            pdf_path = root / "sample.pdf"
            doc = fitz.open()
            for idx in range(2):
                page = doc.new_page(width=960, height=540)
                page.draw_rect(fitz.Rect(40, 40, 260, 140), color=(0.72, 0.16, 0.18), fill=(0.72, 0.16, 0.18))
                page.insert_text((48, 220), f"Quarterly Summary {idx + 1}", fontsize=24, color=(0.08, 0.08, 0.08))
            doc.save(str(pdf_path))
            doc.close()

            proj_pdf = root / "proj_pdf"
            res_pdf = _run_cli("theme", "extract", str(pdf_path), "--project", str(proj_pdf))
            self.assertEqual(res_pdf.returncode, 0, res_pdf.stdout + res_pdf.stderr)
            out_pdf = _parse_json(res_pdf)
            self.assertTrue(out_pdf["ok"])
            self.assertEqual(out_pdf["slide_count"], 2)
            vis_pdf = proj_pdf / "_internal" / "template_visuals"
            self.assertTrue((vis_pdf / "contact_sheet.png").is_file())
            facts_pdf = json.loads((vis_pdf / "extraction_facts.json").read_text(encoding="utf-8"))
            self.assertEqual(facts_pdf["source_kind"], "pdf")
            self.assertEqual(facts_pdf["slide_count"], 2)


class ThemePackReskinAndAuditDoneTests(unittest.TestCase):
    def test_theme_pack_pure_two_file_roundtrip_zero_playwright_and_rejects_invalid(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            lib_dir = root / "themes_lib"
            lib_dir.mkdir()
            src_theme = root / "authored-theme"
            src_theme.mkdir()
            shutil.copy2(THEMES_DIR / "editorial-wireframe" / "tokens.css", src_theme / "tokens.css")
            shutil.copy2(THEMES_DIR / "editorial-wireframe" / "SPEC.md", src_theme / "SPEC.md")

            # Pack a pure 2-file theme (tokens.css + SPEC.md only; zero layouts/, zero previews/, zero Playwright)
            res_pack = _run_cli(
                "theme", "pack", str(src_theme),
                "--theme-id", "custom-pure-theme",
                "--library-dir", str(lib_dir),
            )
            self.assertEqual(res_pack.returncode, 0, res_pack.stdout + res_pack.stderr)
            packed = _parse_json(res_pack)
            self.assertTrue(packed["ok"])
            self.assertEqual(packed["theme_id"], "custom-pure-theme")
            packed_dir = lib_dir / "custom-pure-theme"
            self.assertEqual(
                sorted(p.name for p in packed_dir.iterdir()),
                ["SPEC.md", "manifest.json", "tokens.css"],
            )
            manifest = json.loads((packed_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["contract"], "surface-grammar-theme/2")

            res_verify = _run_cli("theme", "verify", "--library-dir", str(lib_dir))
            self.assertEqual(res_verify.returncode, 0, res_verify.stdout + res_verify.stderr)

            # Without --replace, re-packing existing ID must be rejected
            res_dup = _run_cli(
                "theme", "pack", str(src_theme),
                "--theme-id", "custom-pure-theme",
                "--library-dir", str(lib_dir),
            )
            self.assertNotEqual(res_dup.returncode, 0)
            self.assertFalse(_parse_json(res_dup)["ok"])

            # With --replace, re-packing succeeds
            res_rep = _run_cli(
                "theme", "pack", str(src_theme),
                "--theme-id", "custom-pure-theme",
                "--replace",
                "--library-dir", str(lib_dir),
            )
            self.assertEqual(res_rep.returncode, 0, res_rep.stdout + res_rep.stderr)

            # Reject packing a folder containing .history/ or legacy previews/
            for bad_name, setup_fn in (
                ("has_history", lambda d: ((d / ".history").mkdir(), (d / ".history" / "old.svg").write_text("<svg/>", encoding="utf-8"))),
                ("has_previews", lambda d: ((d / "previews").mkdir(), (d / "previews" / "a.jpg").write_bytes(b"jpg"))),
            ):
                bad_pack = root / f"bad-{bad_name}"
                shutil.copytree(src_theme, bad_pack)
                setup_fn(bad_pack)
                res_bad = _run_cli(
                    "theme", "pack", str(bad_pack),
                    "--theme-id", f"should-fail-{bad_name.replace('_', '-')}",
                    "--library-dir", str(lib_dir),
                )
                self.assertNotEqual(res_bad.returncode, 0, f"{bad_name} unexpectedly packed")
                self.assertFalse(_parse_json(res_bad)["ok"])

    def test_shared_layouts_ban_thin_decorative_accent_strips(self):
        svg_files = sorted(LAYOUTS_DIR.glob("*.svg"))
        self.assertEqual(len(svg_files), 6)
        for svg_path in svg_files:
            tree = ET.parse(svg_path)
            for node in tree.iter():
                if node.tag.split("}")[-1] == "rect":
                    w = float(node.get("width", "999"))
                    h = float(node.get("height", "999"))
                    self.assertGreater(w, 12.0, f"{svg_path} has thin decorative rect width={w}")
                    self.assertGreater(h, 12.0, f"{svg_path} has thin decorative rect height={h}")

    def test_instant_reskin_recompiles_clean_slots_via_tokens_protects_dirty_slots_and_requires_explicit_audit_done(self):
        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        from board_store import commit as store_commit, get_page
        from slot_ops import compute_slot_inner_hash

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            proj = base / "instant-reskin-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Reskin Check").returncode, 0)
            self.assertEqual(_run_cli("theme", "apply", str(proj), "--theme-id", "editorial-wireframe").returncode, 0)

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
                            {"id": "hub_n", "role": "hub", "shape": "ellipse", "cx": 500, "cy": 360, "w": 360, "h": 100, "label": "Hub"},
                            {"id": "leaf", "role": "node", "shape": "rect", "cx": 500, "cy": 640, "w": 320, "h": 96, "label": "Leaf"},
                        ],
                        "edges": [{"from": "hub_n", "to": "leaf", "label": "Go"}],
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
                            {"id": "d1", "role": "hub", "shape": "ellipse", "cx": 1280, "cy": 360, "w": 360, "h": 100, "label": "Original Dirty Label"},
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

            # In editorial-wireframe, leaf rect has rx=0 and stroke-width=1.5; hub_n is <ellipse>
            tree0 = ET.fromstring(p1.read_text(encoding="utf-8"))
            clean_g0 = next(n for n in tree0.iter() if n.get("data-slot-id") == "clean_diag")
            self.assertTrue(any(n.tag.split("}")[-1] == "ellipse" for n in clean_g0.iter()))
            leaf_rect0 = next(n for n in clean_g0.iter() if n.tag.split("}")[-1] == "rect")
            self.assertAlmostEqual(float(leaf_rect0.get("rx")), 0.0)
            self.assertAlmostEqual(float(leaf_rect0.get("stroke-width")), 1.5)

            # Mark dirty_diag dirty via human text edit without changing data-slot-hash
            dirty_g0 = next(n for n in tree0.iter() if n.get("data-slot-id") == "dirty_diag")
            dirty_text = next(n for n in dirty_g0.iter() if n.tag.split("}")[-1] == "text")
            dirty_text.text = "Human Tweaked Slot Label"
            p1.write_text(ET.tostring(tree0, encoding="utf-8").decode("utf-8"), encoding="utf-8")
            self.assertEqual(_run_cli("commit", "--root", str(proj), "--page", "p01").returncode, 0)

            # Browser apply_theme -> soft-bento:
            # clean_diag keeps declared <ellipse> (no silent mutation!) while leaf rect picks up soft-bento tokens (rx=18, borderless stroke=none)
            res = store_commit(proj, {"op": "apply_theme", "operation_id": "op_browser_theme_1", "theme_id": "soft-bento"}, browser=True)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res.get("llm_calls"), 0)
            self.assertIn("p01/clean_diag", res.get("recompiled_slots", []))
            self.assertIn("p01/dirty_diag", res.get("dirty_slots_protected", []))
            self.assertTrue((res.get("theme_visual_audit") or {}).get("pending"))

            tree1 = ET.fromstring(get_page(proj, "p01")["svg"])
            clean_g1 = next(n for n in tree1.iter() if n.get("data-slot-id") == "clean_diag")
            self.assertEqual(clean_g1.get("data-theme"), "soft-bento")
            self.assertTrue(any(n.tag.split("}")[-1] == "ellipse" for n in clean_g1.iter()))
            leaf_rect1 = next(n for n in clean_g1.iter() if n.tag.split("}")[-1] == "rect")
            self.assertAlmostEqual(float(leaf_rect1.get("rx")), 18.0)
            self.assertEqual(leaf_rect1.get("stroke"), "none")
            self.assertEqual(compute_slot_inner_hash(clean_g1), clean_g1.get("data-slot-hash"))

            dirty_g1 = next(n for n in tree1.iter() if n.get("data-slot-id") == "dirty_diag")
            self.assertIn("Human Tweaked Slot Label", "".join(dirty_g1.itertext()))

            # Unrelated single-page resolve WITHOUT --audit-done MUST NOT clear theme_visual_audit.pending
            rev1 = get_page(proj, "p01")["revision"]
            fb = store_commit(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_fb_unrelated",
                    "scope": "page",
                    "pages": {"p01": {"revision": rev1, "feedback": "Tweak spacing", "annotations": [], "rewrite_elements": []}},
                },
                browser=True,
            )
            self.assertTrue(fb["ok"], fb)
            res_no_audit = _run_cli("resolve", str(proj), "--task-id", fb["task_id"], "--note", "Fixed spacing only")
            self.assertEqual(res_no_audit.returncode, 0, res_no_audit.stdout + res_no_audit.stderr)
            st_still_pending = store_commit(proj, {"op": "state"})
            self.assertTrue(
                st_still_pending["theme_visual_audit"]["pending"],
                "Generic single-page resolve must NOT clear pending Deferred Visual Audit",
            )

            # Standalone `board.py theme audit-done` explicitly clears pending audit
            res_done = _run_cli("theme", "audit-done", str(proj), "--note", "Inspected overview PNG after soft-bento reskin")
            self.assertEqual(res_done.returncode, 0, res_done.stdout + res_done.stderr)
            done_payload = _parse_json(res_done)
            self.assertTrue(done_payload["ok"])
            self.assertTrue(done_payload["cleared"])
            self.assertFalse(done_payload["theme_visual_audit"]["pending"])
            st_cleared = store_commit(proj, {"op": "state"})
            self.assertFalse(st_cleared["theme_visual_audit"]["pending"])

            # Idempotent second call succeeds with cleared=False
            res_done2 = _run_cli("theme", "audit-done", str(proj))
            self.assertEqual(res_done2.returncode, 0, res_done2.stdout + res_done2.stderr)
            self.assertFalse(_parse_json(res_done2)["cleared"])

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


class ReviewSurfaceLiveVectorGalleryTests(unittest.TestCase):
    def test_build_gallery_and_generate_ship_live_vector_previews_with_zero_pil_cache_or_previous_feedback(self):
        import base64

        sys.path.insert(0, str(SKILL_ROOT / "scripts"))
        import review_surface

        rs_source = (SKILL_ROOT / "scripts" / "review_surface.py").read_text(encoding="utf-8")
        self.assertNotIn("from PIL", rs_source)
        self.assertNotIn("def _thumb", rs_source)
        self.assertNotIn("previousFeedback", rs_source)

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            proj = base / "gallery-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Gallery Vector Test").returncode, 0)
            self.assertEqual(_run_cli("theme", "apply", str(proj), "--theme-id", "soft-bento").returncode, 0)

            # Plant a stale feedback.json to confirm dead previousFeedback plumbing is gone
            fb_file = proj / "_internal" / "05_review" / "feedback.json"
            fb_file.parent.mkdir(parents=True, exist_ok=True)
            fb_file.write_text(
                json.dumps({"pages": {"p01": {"revision": "old_rev", "feedback": "Stale note", "annotations": [{"id": "a"}]}}}),
                encoding="utf-8",
            )

            gallery = review_surface.build_gallery(proj)
            self.assertEqual(gallery["applied_template_id"], "soft-bento")
            self.assertEqual(gallery["applied_theme_id"], "soft-bento")
            self.assertFalse((proj / "_internal" / "05_review" / "template_gallery").exists())
            self.assertEqual(list((proj / "_internal" / "05_review").rglob("*.jpg")), [])
            self.assertEqual(list((proj / "_internal" / "05_review").rglob("cache.json")), [])

            # Shared layouts shipped once with inline var(--token) SVG markup
            self.assertEqual(len(gallery.get("layouts") or []), 6)
            for item in gallery["layouts"]:
                self.assertIn("var(--bg)", item.get("svg") or "")
                self.assertTrue(item.get("layout_id"))

            # Themes carry tokens_css + live theme-applied vector data URI covers & layout previews
            by_id = {t["template_id"]: t for t in gallery["templates"]}
            self.assertEqual(set(by_id), set(BUILTIN_IDS))
            self.assertTrue(by_id["soft-bento"]["applied"])
            for tid, expected_bg, expected_accent in (
                ("soft-bento", "#F2F4F8", "#2158DF"),
                ("dark-cockpit", "#0C0D11", "#E2F827"),
                ("editorial-wireframe", "#F7F7F5", "#B8292F"),
            ):
                entry = by_id[tid]
                self.assertIn(":root", entry.get("tokens_css") or "")
                self.assertTrue(entry["cover"].startswith("data:image/svg+xml;base64,"))
                decoded_cover = base64.b64decode(entry["cover"].split(",", 1)[1]).decode("utf-8")
                self.assertIn(expected_bg, decoded_cover)
                self.assertIn(expected_accent, decoded_cover)
                self.assertNotIn("var(--", decoded_cover)
                self.assertEqual(len(entry["layouts"]), 6)
                for litem in entry["layouts"]:
                    self.assertTrue(litem["preview"].startswith("data:image/svg+xml;base64,"))

            # Generate Workbench HTML: zero previousFeedback in embedded payload, zero template_gallery dir
            review_surface.generate(proj)
            html = (proj / "02_visual_review.html").read_text(encoding="utf-8")
            self.assertNotIn("previousFeedback", html)
            self.assertNotIn("Stale note", html)
            self.assertFalse((proj / "_internal" / "05_review" / "template_gallery").exists())

            # Legacy _internal/template_pack/ project loads silently in build_gallery too
            leg_proj = base / "legacy-gallery-proj"
            self.assertEqual(_run_cli("init", str(leg_proj), "--title", "Legacy Gallery").returncode, 0)
            legacy_pack = leg_proj / "_internal" / "template_pack"
            legacy_pack.mkdir(parents=True, exist_ok=True)
            shutil.copy2(THEMES_DIR / "dark-cockpit" / "tokens.css", legacy_pack / "tokens.css")
            (legacy_pack / "manifest.json").write_text(
                json.dumps(
                    {
                        "contract": "surface-grammar-pack/1",
                        "template_id": "dark-cockpit",
                        "label": "暗色座舱",
                        "surface_mode": "dark-cockpit",
                        "pack_sha256": "legacy999",
                        "files": {},
                    }
                ),
                encoding="utf-8",
            )
            leg_gallery = review_surface.build_gallery(leg_proj)
            self.assertEqual(leg_gallery["applied_template_id"], "dark-cockpit")
            self.assertEqual(len(leg_gallery["layouts"]), 6)
            self.assertTrue(leg_gallery["templates"][0]["applied"])
            self.assertIn("#0C0D11", base64.b64decode(leg_gallery["templates"][0]["cover"].split(",", 1)[1]).decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
