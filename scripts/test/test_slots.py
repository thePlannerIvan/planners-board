"""Seam 1 tests: zero-dependency diagram & chart slot bundles, Surface Grammar tokens, dirty-slot guard, and readability floor."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

BOARD_CLI = SCRIPTS_DIR / "board.py"
LIB_DIR = SCRIPTS_DIR / "lib"
THEMES_DIR = SKILL_ROOT / "assets" / "themes"
DIAGRAM_BUNDLE = LIB_DIR / "slot_diagram.mjs"
CHART_BUNDLE = LIB_DIR / "slot_chart.mjs"
THEMES = ("editorial-wireframe", "soft-bento", "dark-cockpit")
REQUIRED_VAR_TOKENS = (
    "var(--surface)",
    "var(--ink)",
    "var(--ink-2)",
    "var(--line)",
    "var(--accent)",
    "var(--hub-bg)",
    "var(--hub-ink)",
    "var(--font-sans)",
)


def _find_node():
    found = shutil.which("node")
    if found:
        return found
    nvm_dir = Path.home() / ".nvm" / "versions" / "node"
    if nvm_dir.is_dir():
        for candidate in sorted(nvm_dir.glob("*/bin/node"), reverse=True):
            if os.access(candidate, os.X_OK):
                return str(candidate)
    raise RuntimeError("node binary not found")


NODE_BIN = _find_node()


def _anchored_spec():
    return {
        "slot_id": "arch_anchored",
        "engine": "diagram",
        "mode": "anchored",
        "nodes": [
            {
                "id": "top",
                "role": "node",
                "shape": "ellipse",
                "cx": 960,
                "cy": 260,
                "w": 520,
                "h": 110,
                "label": "Governance Layer",
                "sublabel": "Rules & incentives",
                "accent": True,
            },
            {
                "id": "hub",
                "role": "hub",
                "shape": "ellipse",
                "cx": 960,
                "cy": 480,
                "w": 460,
                "h": 120,
                "label": "Protocol Hub",
                "sublabel": "Dispatch & verify",
            },
            {
                "id": "leaf",
                "role": "node",
                "shape": "pill",
                "cx": 960,
                "cy": 720,
                "w": 480,
                "h": 100,
                "label": "Execution Base",
                "sublabel": "Persistent SVG IR",
            },
            {
                "id": "callout_accent",
                "role": "accent",
                "shape": "rect",
                "cx": 1520,
                "cy": 480,
                "w": 220,
                "h": 90,
                "label": "Highlight",
                "sublabel": "Accent ink",
            },
        ],
        "edges": [
            {"from": "top", "to": "hub", "accent": True, "label": "Policy"},
            {"from": "hub", "to": "leaf", "bidirectional": True, "label": "Sync"},
        ],
        "annotations": [
            {"text": "Halo Callout", "x": 400, "y": 480, "halo": True},
        ],
    }


def _readable_elk_spec():
    return {
        "slot_id": "arch_elk_3layer",
        "engine": "diagram",
        "mode": "elk",
        "direction": "RIGHT",
        "edgeRouting": "ORTHOGONAL",
        "nodeSpacing": 60,
        "layerSpacing": 100,
        "box": {"x": 96, "y": 240, "width": 1728, "height": 700},
        "nodes": [
            {"id": "intake", "role": "node", "label": "Intake", "sublabel": "Markdown / Brief", "w": 260, "h": 110},
            {"id": "hub", "role": "hub", "label": "Canvas IR", "sublabel": "SVG Source of Truth", "w": 280, "h": 120},
            {"id": "export", "role": "accent", "label": "Delivery", "sublabel": "Workbench / PPTX", "w": 260, "h": 110},
        ],
        "edges": [
            {"from": "intake", "to": "hub", "label": "Normalize"},
            {"from": "hub", "to": "export", "label": "Verify", "accent": True},
        ],
    }


class DiagramBundleIsolationTests(unittest.TestCase):
    def test_diagram_bundle_runs_isolated_across_all_three_themes_with_tokens_and_hash(self):
        self.assertTrue(DIAGRAM_BUNDLE.is_file(), f"Missing standalone bundle: {DIAGRAM_BUNDLE}")
        self.assertEqual(list(SKILL_ROOT.rglob("node_modules")), [], "node_modules must not exist in skill")

        with tempfile.TemporaryDirectory() as raw:
            iso = Path(raw)
            iso_bundle = iso / "slot_diagram.mjs"
            shutil.copy2(DIAGRAM_BUNDLE, iso_bundle)

            for spec_name, spec_obj in (("anchored", _anchored_spec()), ("elk", _readable_elk_spec())):
                spec_path = iso / f"{spec_name}.json"
                spec_path.write_text(json.dumps(spec_obj, ensure_ascii=False), encoding="utf-8")

                for theme_id in THEMES:
                    theme_src = THEMES_DIR / theme_id / "tokens.css"
                    theme_dst = iso / f"{theme_id}.tokens.css"
                    shutil.copy2(theme_src, theme_dst)
                    out_svg = iso / f"{spec_name}_{theme_id}.svg"

                    proc = subprocess.run(
                        [
                            NODE_BIN,
                            str(iso_bundle),
                            "--spec",
                            str(spec_path),
                            "--theme",
                            str(theme_dst),
                            "--out",
                            str(out_svg),
                        ],
                        cwd=str(iso),
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(proc.returncode, 0, f"{spec_name}x{theme_id} failed: {proc.stderr}")
                    fragment = out_svg.read_text(encoding="utf-8")

                    root = ET.fromstring(fragment)
                    self.assertEqual(root.tag, "g")
                    self.assertEqual(root.get("data-slot-id"), spec_obj["slot_id"])
                    self.assertEqual(root.get("data-slot-engine"), "diagram")
                    slot_hash = root.get("data-slot-hash") or ""
                    self.assertRegex(slot_hash, r"^[0-9a-f]{16}$")

                    for token in REQUIRED_VAR_TOKENS:
                        self.assertIn(token, fragment, f"{spec_name}x{theme_id} missing {token}")

                    self.assertNotRegex(fragment, r"<marker\b", "PPTX-unsafe <marker> emitted")
                    self.assertNotRegex(fragment, r"<filter\b", "PPTX-unsafe <filter> emitted")
                    for node in root.iter():
                        for attr in ("fill", "stroke"):
                            val = node.get(attr) or ""
                            self.assertNotRegex(val, r"#[0-9A-Fa-f]{3,6}", f"Hardcoded hex in {attr}={val!r}")

    def test_bento_diagram_nodes_honor_zero_stroke_token_and_muted_role(self):
        with tempfile.TemporaryDirectory() as raw:
            iso = Path(raw)
            spec = {
                "slot_id": "bento_borderless",
                "engine": "diagram",
                "mode": "anchored",
                "nodes": [
                    {"id": "plain", "role": "node", "shape": "rect", "cx": 420, "cy": 420, "w": 260, "h": 110, "label": "标准白卡"},
                    {"id": "muted", "role": "muted", "shape": "rect", "cx": 820, "cy": 420, "w": 260, "h": 110, "label": "浅灰承托"},
                ],
                "edges": [{"from": "plain", "to": "muted"}],
            }
            spec_path = iso / "bento_diag.json"
            spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            theme_css = THEMES_DIR / "soft-bento" / "tokens.css"
            out_svg = iso / "bento_diag.svg"
            proc = subprocess.run(
                [NODE_BIN, str(DIAGRAM_BUNDLE), "--spec", str(spec_path), "--theme", str(theme_css), "--out", str(out_svg)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            root = ET.fromstring(out_svg.read_text(encoding="utf-8"))
            rects = [el for el in root.iter() if el.tag.split("}")[-1] == "rect"]
            self.assertEqual(len(rects), 2)
            self.assertEqual(rects[0].get("fill"), "var(--surface)")
            self.assertEqual(rects[0].get("stroke"), "none")
            self.assertIsNone(rects[0].get("stroke-width"))
            self.assertEqual(float(rects[0].get("rx")), 18.0)
            self.assertEqual(rects[1].get("fill"), "var(--surface-muted)")
            self.assertEqual(rects[1].get("stroke"), "none")

    def test_diagram_readability_floor_blocks_wide_elk_graph_and_presentation_mode(self):
        with tempfile.TemporaryDirectory() as raw:
            iso = Path(raw)
            iso_bundle = iso / "slot_diagram.mjs"
            shutil.copy2(DIAGRAM_BUNDLE, iso_bundle)
            theme_dst = iso / "tokens.css"
            shutil.copy2(THEMES_DIR / "editorial-wireframe" / "tokens.css", theme_dst)

            wide_5_layer = {
                "slot_id": "wide_5_layer",
                "engine": "diagram",
                "mode": "elk",
                "direction": "RIGHT",
                "nodeSpacing": 60,
                "layerSpacing": 120,
                "box": {"x": 96, "y": 245, "width": 1728, "height": 710},
                "nodes": [
                    {"id": "n1", "label": "Stage One Input", "sublabel": "Multi-source brief", "w": 260, "h": 110},
                    {"id": "n2", "label": "Stage Two Plan", "sublabel": "Deck blueprint", "w": 260, "h": 110},
                    {"id": "n3", "label": "Stage Three Hub", "sublabel": "Unified SVG IR", "w": 260, "h": 120},
                    {"id": "n4", "label": "Stage Four Slots", "sublabel": "ELK and Vega-Lite", "w": 260, "h": 110},
                    {"id": "n5", "label": "Stage Five Gate", "sublabel": "Guards and export", "w": 260, "h": 110},
                ],
                "edges": [
                    {"from": "n1", "to": "n2", "label": "Step 1"},
                    {"from": "n2", "to": "n3", "label": "Step 2"},
                    {"from": "n3", "to": "n4", "label": "Step 3"},
                    {"from": "n4", "to": "n5", "label": "Step 4"},
                ],
            }
            wide_spec = iso / "wide.json"
            wide_spec.write_text(json.dumps(wide_5_layer), encoding="utf-8")

            proc_wide = subprocess.run(
                [NODE_BIN, str(iso_bundle), "--spec", str(wide_spec), "--theme", str(theme_dst)],
                cwd=str(iso),
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc_wide.returncode, 0, "Wide 5-layer ELK graph should fail readability floor")
            diag = json.loads(proc_wide.stderr.strip().splitlines()[-1])
            self.assertEqual(diag["code"], "LAYOUT_ASPECT_MISMATCH")
            self.assertEqual(diag["floor"], 12)
            self.assertLess(diag["scale"], 1.0)
            self.assertLess(diag["min_effective_font"], 12.0)

            # 3-layer graph with narrower box: readable at 读 (floor 12), blocked at 讲 (floor 14)
            mid_spec_obj = _readable_elk_spec()
            mid_spec_obj["box"] = {"x": 96, "y": 240, "width": 1250, "height": 600}
            mid_spec = iso / "mid.json"
            mid_spec.write_text(json.dumps(mid_spec_obj), encoding="utf-8")

            proc_read = subprocess.run(
                [NODE_BIN, str(iso_bundle), "--spec", str(mid_spec), "--theme", str(theme_dst), "--density", "读"],
                cwd=str(iso),
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_read.returncode, 0, f"Expected 读 mode to pass: {proc_read.stderr}")

            proc_talk = subprocess.run(
                [NODE_BIN, str(iso_bundle), "--spec", str(mid_spec), "--theme", str(theme_dst), "--density", "讲"],
                cwd=str(iso),
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc_talk.returncode, 0, "Expected 讲 mode (floor 14) to block scaled 15px label")
            diag_talk = json.loads(proc_talk.stderr.strip().splitlines()[-1])
            self.assertEqual(diag_talk["code"], "LAYOUT_ASPECT_MISMATCH")
            self.assertEqual(diag_talk["floor"], 14)
            self.assertLess(diag_talk["min_effective_font"], 14.0)


def _ranked_bar_spec():
    return {
        "slot_id": "leverage_chart",
        "engine": "chart",
        "kind": "ranked-bar",
        "box": {"x": 96, "y": 270, "width": 1120, "height": 640},
        "unit": "%",
        "xTitle": "Effort Share (%)",
        "xMax": 100,
        "highlight": "Slot Compile + Visual QA",
        "data": [
            {"label": "Manual Ellipse Geometry", "value": 82},
            {"label": "Five-Step Store Ceremony", "value": 64},
            {"label": "Manual Legend & Ticks", "value": 51},
            {"label": "Slot Compile + Visual QA", "value": 26, "highlight": True},
        ],
    }


class ChartBundleIsolationTests(unittest.TestCase):
    def test_chart_bundle_runs_isolated_strips_ghost_paths_and_tags_axis_ticks(self):
        self.assertTrue(CHART_BUNDLE.is_file(), f"Missing standalone bundle: {CHART_BUNDLE}")

        with tempfile.TemporaryDirectory() as raw:
            iso = Path(raw)
            iso_bundle = iso / "slot_chart.mjs"
            shutil.copy2(CHART_BUNDLE, iso_bundle)

            spec_obj = _ranked_bar_spec()
            spec_path = iso / "chart.json"
            spec_path.write_text(json.dumps(spec_obj, ensure_ascii=False), encoding="utf-8")

            for theme_id in THEMES:
                theme_dst = iso / f"{theme_id}.tokens.css"
                shutil.copy2(THEMES_DIR / theme_id / "tokens.css", theme_dst)
                out_svg = iso / f"chart_{theme_id}.svg"

                proc = subprocess.run(
                    [NODE_BIN, str(iso_bundle), "--spec", str(spec_path), "--theme", str(theme_dst), "--out", str(out_svg)],
                    cwd=str(iso),
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc.returncode, 0, f"chart x {theme_id} failed: {proc.stderr}")
                fragment = out_svg.read_text(encoding="utf-8")

                root = ET.fromstring(fragment)
                self.assertEqual(root.tag, "g")
                self.assertEqual(root.get("data-slot-id"), "leverage_chart")
                self.assertEqual(root.get("data-slot-engine"), "chart")
                self.assertEqual(root.get("data-slot-export"), "native")
                self.assertRegex(root.get("data-slot-hash") or "", r"^[0-9a-f]{16}$")

                for token in (
                    "var(--ink)",
                    "var(--ink-2)",
                    "var(--ink-3)",
                    "var(--line-soft)",
                    "var(--accent)",
                    "var(--font-sans)",
                    "var(--font-num)",
                ):
                    self.assertIn(token, fragment, f"chart x {theme_id} missing {token}")

                self.assertNotRegex(fragment, r"<marker\b")
                self.assertNotRegex(fragment, r"<filter\b")
                self.assertNotIn('display="none"', fragment)

                for node in root.iter():
                    tag = node.tag.split("}")[-1]
                    if tag == "path":
                        d = (node.get("d") or "").strip()
                        self.assertTrue(d, "Empty d='' path leaked from Vega")
                        self.assertNotRegex(d, r"^M[-+]?[\d.]+,[-+]?[\d.]+[hHvV]0([hHvV]0)*[zZ]?$")
                    for attr in ("fill", "stroke"):
                        val = node.get(attr) or ""
                        self.assertNotRegex(val, r"#[0-9A-Fa-f]{3,6}", f"Hardcoded hex in {attr}={val!r}")

                tick_texts = []
                non_tick_texts = []
                for node in root.iter():
                    if node.tag.split("}")[-1] == "text":
                        txt = "".join(node.itertext()).strip()
                        if node.get("data-role") == "axis-tick":
                            tick_texts.append(txt)
                        else:
                            non_tick_texts.append(txt)

                self.assertIn("0", tick_texts)
                self.assertIn("100", tick_texts)
                self.assertIn("Effort Share (%)", non_tick_texts)
                self.assertIn("82%", non_tick_texts)
                self.assertIn("26%", non_tick_texts)
                self.assertIn("Manual Ellipse Geometry", non_tick_texts)
                self.assertNotIn("82%", tick_texts)
                self.assertNotIn("Effort Share (%)", tick_texts)

                from lib.guards import extract_svg_text_runs

                runs = extract_svg_text_runs(root)
                exempt_texts = {r["raw"] for r in runs if r["exempt"]}
                protected_texts = {r["raw"] for r in runs if not r["exempt"]}
                self.assertIn("0", exempt_texts)
                self.assertIn("82%", protected_texts)
                self.assertIn("Effort Share (%)", protected_texts)

            # Readability floor enforcement on chart
            tiny_spec = _ranked_bar_spec()
            tiny_spec["labelFontSize"] = 10
            tiny_path = iso / "tiny_chart.json"
            tiny_path.write_text(json.dumps(tiny_spec), encoding="utf-8")
            proc_tiny = subprocess.run(
                [NODE_BIN, str(iso_bundle), "--spec", str(tiny_path), "--theme", str(iso / "editorial-wireframe.tokens.css")],
                cwd=str(iso),
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc_tiny.returncode, 0)
            diag = json.loads(proc_tiny.stderr.strip().splitlines()[-1])
            self.assertEqual(diag["code"], "LAYOUT_ASPECT_MISMATCH")
            self.assertEqual(diag["floor"], 12)

    def test_chart_line_kind_direct_endpoint_labels_focus_series_and_axis_ticks(self):
        with tempfile.TemporaryDirectory() as raw:
            iso = Path(raw)
            iso_bundle = iso / "slot_chart.mjs"
            shutil.copy2(CHART_BUNDLE, iso_bundle)
            theme_dst = iso / "soft-bento.tokens.css"
            shutil.copy2(THEMES_DIR / "soft-bento" / "tokens.css", theme_dst)

            line_spec = {
                "slot_id": "trend_line_01",
                "engine": "chart",
                "kind": "line",
                "box": {"x": 96, "y": 270, "width": 1120, "height": 620},
                "unit": "%",
                "xTitle": "Year",
                "yTitle": "Adoption (%)",
                "seriesHighlight": "Planner's Board",
                "data": [
                    {"x": 2022, "series": "Legacy Slide", "value": 42},
                    {"x": 2023, "series": "Legacy Slide", "value": 46},
                    {"x": 2024, "series": "Legacy Slide", "value": 44},
                    {"x": 2025, "series": "Legacy Slide", "value": 38},
                    {"x": 2022, "series": "Planner's Board", "value": 18},
                    {"x": 2023, "series": "Planner's Board", "value": 39},
                    {"x": 2024, "series": "Planner's Board", "value": 64},
                    {"x": 2025, "series": "Planner's Board", "value": 86},
                ],
            }
            spec_path = iso / "line_chart.json"
            spec_path.write_text(json.dumps(line_spec, ensure_ascii=False), encoding="utf-8")
            out_svg = iso / "line_chart.svg"

            proc = subprocess.run(
                [NODE_BIN, str(iso_bundle), "--spec", str(spec_path), "--theme", str(theme_dst), "--out", str(out_svg)],
                cwd=str(iso),
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            fragment = out_svg.read_text(encoding="utf-8")
            root = ET.fromstring(fragment)
            self.assertEqual(root.get("data-chart-kind"), "line")
            self.assertIn("var(--accent)", fragment)
            self.assertNotIn("role-legend", fragment)

            tick_texts = []
            non_tick_texts = []
            for node in root.iter():
                tag = node.tag.split("}")[-1]
                for attr in ("fill", "stroke"):
                    val = node.get(attr) or ""
                    self.assertNotRegex(val, r"#[0-9A-Fa-f]{3,6}", f"Hardcoded hex in {attr}={val!r}")
                if tag == "text":
                    txt = "".join(node.itertext()).strip()
                    if node.get("data-role") == "axis-tick":
                        tick_texts.append(txt)
                    else:
                        non_tick_texts.append(txt)

            # Both X numeric/time ticks and Y numeric ticks are marked axis-tick
            self.assertTrue(any("2022" in t or "2,022" in t for t in tick_texts), f"Expected X numeric ticks, got {tick_texts}")
            self.assertTrue(any("80" in t or "60" in t or "40" in t for t in tick_texts), f"Expected Y numeric ticks, got {tick_texts}")
            # Direct end-point value/series labels are present and NOT exempted as axis-tick
            self.assertTrue(any("Planner's Board" in t and "86%" in t for t in non_tick_texts), f"Missing focal direct label in {non_tick_texts}")
            self.assertTrue(any("Legacy Slide" in t and "38%" in t for t in non_tick_texts), f"Missing muted direct label in {non_tick_texts}")
            self.assertFalse(any("86%" in t for t in tick_texts))

            # Single-series line chart with temporal X also works and marks X/Y ticks
            single_spec = {
                "slot_id": "trend_single",
                "engine": "chart",
                "kind": "line",
                "box": {"x": 96, "y": 270, "width": 960, "height": 540},
                "unit": "%",
                "data": [
                    {"x": "2025-01-01", "value": 24},
                    {"x": "2025-04-01", "value": 41},
                    {"x": "2025-07-01", "value": 58},
                ],
            }
            single_path = iso / "single_line.json"
            single_path.write_text(json.dumps(single_spec), encoding="utf-8")
            proc_single = subprocess.run(
                [NODE_BIN, str(iso_bundle), "--spec", str(single_path), "--theme", str(theme_dst)],
                cwd=str(iso),
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_single.returncode, 0, proc_single.stderr)
            self.assertIn("58%", proc_single.stdout)
            self.assertIn("var(--accent)", proc_single.stdout)
            self.assertIn('data-role="axis-tick"', proc_single.stdout)

    def test_chart_default_box_uses_dynamic_canvas_dimensions(self):
        with tempfile.TemporaryDirectory() as raw:
            iso = Path(raw)
            spec_obj = _ranked_bar_spec()
            spec_obj.pop("box")
            spec_obj["canvas"] = {"width": 1080, "height": 1920}
            spec_path = iso / "portrait_chart.json"
            spec_path.write_text(json.dumps(spec_obj, ensure_ascii=False), encoding="utf-8")
            theme_dst = iso / "tokens.css"
            shutil.copy2(THEMES_DIR / "soft-bento" / "tokens.css", theme_dst)

            # 1) Direct bundle call with spec.canvas.width = 1080
            proc = subprocess.run(
                [NODE_BIN, str(CHART_BUNDLE), "--spec", str(spec_path), "--theme", str(theme_dst)],
                cwd=str(iso),
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            root = ET.fromstring(proc.stdout)
            vg = next(n for n in root.iter() if n.get("data-vega-size"))
            tx_m = re.match(r"translate\(([-+\d.]+),\s*([-+\d.]+)\)", vg.get("transform") or "")
            self.assertIsNotNone(tx_m)
            tx = float(tx_m.group(1))
            vw, _ = [float(v) for v in vg.get("data-vega-size").split("x")]
            self.assertEqual(tx, 54.0)
            self.assertLessEqual(tx + vw, 1080.0)
            self.assertNotIn("data-chart-rail", proc.stdout)

            # 2) Via board.py slot chart on a 1080x1920 project WITHOUT spec.canvas in JSON
            spec_no_canvas = dict(spec_obj)
            spec_no_canvas.pop("canvas")
            spec_no_canvas_path = iso / "portrait_no_canvas.json"
            spec_no_canvas_path.write_text(json.dumps(spec_no_canvas, ensure_ascii=False), encoding="utf-8")
            proj = iso / "portrait-proj"
            self.assertEqual(_run_board("init", str(proj), "--title", "Portrait", "--width", "1080", "--height", "1920").returncode, 0)
            frag = iso / "proj_frag.svg"
            res = _run_board("slot", "chart", "--project", str(proj), "--spec", str(spec_no_canvas_path), "--out", str(frag))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            proj_root = ET.fromstring(frag.read_text(encoding="utf-8"))
            proj_vg = next(n for n in proj_root.iter() if n.get("data-vega-size"))
            proj_tx_m = re.match(r"translate\(([-+\d.]+),\s*([-+\d.]+)\)", proj_vg.get("transform") or "")
            self.assertIsNotNone(proj_tx_m)
            proj_tx = float(proj_tx_m.group(1))
            proj_vw, _ = [float(v) for v in proj_vg.get("data-vega-size").split("x")]
            self.assertEqual(proj_tx, 54.0)
            self.assertLessEqual(proj_tx + proj_vw, 1080.0)


def _run_board(*args):
    return subprocess.run(
        [sys.executable, str(BOARD_CLI), *args],
        capture_output=True,
        text=True,
    )


class BoardSlotCliAndDirtyGuardTests(unittest.TestCase):
    def test_board_slot_injects_into_slide_with_theme_tokens_and_passes_inline_expansion(self):
        from lib.svg_style_inline import expand_for_inline

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            proj = base / "slot-proj"
            init_res = _run_board("init", str(proj), "--title", "Slot Integration Board")
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            apply_res = _run_board("theme", "apply", str(proj), "--theme-id", "soft-bento")
            self.assertEqual(apply_res.returncode, 0, apply_res.stderr)

            diag_spec = base / "diag.json"
            diag_spec.write_text(json.dumps(_readable_elk_spec(), ensure_ascii=False), encoding="utf-8")
            frag_out = base / "diag_fragment.svg"

            slot_diag = _run_board(
                "slot",
                "diagram",
                "--project",
                str(proj),
                "--spec",
                str(diag_spec),
                "--page",
                "p01",
                "--out",
                str(frag_out),
            )
            self.assertEqual(slot_diag.returncode, 0, slot_diag.stdout + slot_diag.stderr)
            payload = json.loads(slot_diag.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["slot_id"], "arch_elk_3layer")
            self.assertEqual(payload["theme"], "soft-bento")
            self.assertRegex(payload["slot_hash"], r"^[0-9a-f]{16}$")
            self.assertTrue(frag_out.is_file())

            chart_spec = base / "chart.json"
            chart_spec.write_text(json.dumps(_ranked_bar_spec(), ensure_ascii=False), encoding="utf-8")
            slot_chart = _run_board(
                "slot",
                "chart",
                "--project",
                str(proj),
                "--spec",
                str(chart_spec),
                "--page",
                "p01",
            )
            self.assertEqual(slot_chart.returncode, 0, slot_chart.stdout + slot_chart.stderr)

            slide_path = proj / "slides" / "p01.svg"
            slide_text = slide_path.read_text(encoding="utf-8")
            self.assertNotIn('xmlns=""', slide_text)
            self.assertIn('data-slot-id="arch_elk_3layer"', slide_text)
            self.assertIn('data-slot-id="leverage_chart"', slide_text)

            # Verify <defs><style> :root tokens resolve every var(--token) with zero UNDEFINED_CSS_VAR
            slide_root = ET.fromstring(slide_text)
            expand_for_inline(slide_root, raw_svg_text=slide_text)

            # Verify board.py commit & get inline_svg work cleanly
            commit_res = _run_board("commit", "--root", str(proj), "--page", "p01")
            self.assertEqual(commit_res.returncode, 0, commit_res.stdout + commit_res.stderr)
            get_res = _run_board("get", "--root", str(proj), "--page", "p01")
            self.assertEqual(get_res.returncode, 0, get_res.stdout + get_res.stderr)
            get_payload = json.loads(get_res.stdout)
            self.assertNotIn("var(--", get_payload["inline_svg"])

    def test_dirty_slot_guard_blocks_local_edit_and_allows_force_override(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            proj = base / "dirty-guard-proj"
            self.assertEqual(_run_board("init", str(proj), "--title", "Dirty Guard").returncode, 0)

            spec_obj = _anchored_spec()
            spec_path = base / "anchored.json"
            spec_path.write_text(json.dumps(spec_obj, ensure_ascii=False), encoding="utf-8")

            first = _run_board("slot", "diagram", "--project", str(proj), "--spec", str(spec_path), "--page", "p01")
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)

            # Committing working SVG (adds data-workbench-id) must NOT falsely trigger dirty-slot guard
            self.assertEqual(_run_board("commit", "--root", str(proj), "--page", "p01").returncode, 0)

            spec_obj["edges"][0]["label"] = "Updated Policy"
            spec_path.write_text(json.dumps(spec_obj, ensure_ascii=False), encoding="utf-8")
            clean_recheck = _run_board("slot", "diagram", "--project", str(proj), "--spec", str(spec_path), "--page", "p01")
            self.assertEqual(clean_recheck.returncode, 0, clean_recheck.stdout + clean_recheck.stderr)
            updated_hash = json.loads(clean_recheck.stdout)["slot_hash"]

            # Simulate human / Visual QA manual edit inside the slot in slides/p01.svg
            slide_path = proj / "slides" / "p01.svg"
            edited_svg = slide_path.read_text(encoding="utf-8").replace("Execution Base", "Manually Tuned Base")
            slide_path.write_text(edited_svg, encoding="utf-8")

            spec_obj["edges"][0]["label"] = "Overwrite Attempt"
            spec_path.write_text(json.dumps(spec_obj, ensure_ascii=False), encoding="utf-8")
            blocked = _run_board("slot", "diagram", "--project", str(proj), "--spec", str(spec_path), "--page", "p01")
            self.assertNotEqual(blocked.returncode, 0, "Expected SLOT_MODIFIED_LOCALLY to block overwrite")
            blocked_payload = json.loads(blocked.stdout)
            self.assertEqual(blocked_payload["code"], "SLOT_MODIFIED_LOCALLY")
            self.assertIn("Manually Tuned Base", slide_path.read_text(encoding="utf-8"))

            forced = _run_board(
                "slot",
                "diagram",
                "--project",
                str(proj),
                "--spec",
                str(spec_path),
                "--page",
                "p01",
                "--force",
            )
            self.assertEqual(forced.returncode, 0, forced.stdout + forced.stderr)
            forced_payload = json.loads(forced.stdout)
            self.assertNotEqual(forced_payload["slot_hash"], updated_hash)
            final_svg = slide_path.read_text(encoding="utf-8")
            self.assertIn("Overwrite Attempt", final_svg)
            self.assertNotIn("Manually Tuned Base", final_svg)

    def test_board_slot_propagates_readability_floor_and_zero_node_modules(self):
        self.assertEqual(list(SKILL_ROOT.rglob("node_modules")), [])
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            proj = base / "floor-proj"
            self.assertEqual(_run_board("init", str(proj), "--title", "Floor Test").returncode, 0)

            wide_5_layer = {
                "slot_id": "wide_5_layer",
                "engine": "diagram",
                "mode": "elk",
                "direction": "RIGHT",
                "layerSpacing": 120,
                "box": {"x": 96, "y": 245, "width": 1728, "height": 710},
                "nodes": [
                    {"id": "n1", "label": "Stage 1", "sublabel": "Brief", "w": 260, "h": 110},
                    {"id": "n2", "label": "Stage 2", "sublabel": "Blueprint", "w": 260, "h": 110},
                    {"id": "n3", "label": "Stage 3", "sublabel": "SVG IR", "w": 260, "h": 110},
                    {"id": "n4", "label": "Stage 4", "sublabel": "Adapters", "w": 260, "h": 110},
                    {"id": "n5", "label": "Stage 5", "sublabel": "Export", "w": 260, "h": 110},
                ],
                "edges": [
                    {"from": "n1", "to": "n2", "label": "Step 1"},
                    {"from": "n2", "to": "n3", "label": "Step 2"},
                    {"from": "n3", "to": "n4", "label": "Step 3"},
                    {"from": "n4", "to": "n5", "label": "Step 4"},
                ],
            }
            spec_path = base / "wide.json"
            spec_path.write_text(json.dumps(wide_5_layer), encoding="utf-8")

            res = _run_board(
                "slot",
                "diagram",
                "--project",
                str(proj),
                "--spec",
                str(spec_path),
                "--page",
                "p01",
                "--mode",
                "读",
            )
            self.assertNotEqual(res.returncode, 0)
            payload = json.loads(res.stdout)
            self.assertEqual(payload["code"], "LAYOUT_ASPECT_MISMATCH")

    def test_diagram_elk_without_explicit_box_adapts_to_portrait_and_square_canvases(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            portrait_3layer_spec = {
                "slot_id": "topo_portrait_auto",
                "engine": "diagram",
                "mode": "elk",
                "edgeRouting": "ORTHOGONAL",
                "nodes": [
                    {"id": "intake", "role": "node", "label": "Intake", "sublabel": "Brief", "w": 240, "h": 110},
                    {"id": "hub", "role": "hub", "label": "Canvas IR", "sublabel": "SVG Source", "w": 260, "h": 120},
                    {"id": "export", "role": "accent", "label": "Delivery", "sublabel": "Workbench", "w": 240, "h": 110},
                ],
                "edges": [
                    {"from": "intake", "to": "hub", "label": "Normalize"},
                    {"from": "hub", "to": "export", "label": "Verify", "accent": True},
                ],
            }
            horiz_2layer_spec = {
                "slot_id": "topo_horiz_auto",
                "engine": "diagram",
                "mode": "elk",
                "direction": "RIGHT",
                "edgeRouting": "ORTHOGONAL",
                "nodes": [
                    {"id": "in", "role": "node", "label": "Input", "sublabel": "Source", "w": 240, "h": 110},
                    {"id": "out", "role": "accent", "label": "Output", "sublabel": "Canvas", "w": 240, "h": 110},
                ],
                "edges": [
                    {"from": "in", "to": "out", "label": "Compile", "accent": True},
                ],
            }

            cases = [
                ("portrait_3layer", 1080, 1920, portrait_3layer_spec),
                ("portrait_horiz", 1080, 1920, horiz_2layer_spec),
                ("square_horiz", 1080, 1080, horiz_2layer_spec),
            ]
            for label, cw, ch, spec_obj in cases:
                spec_path = base / f"{label}.json"
                spec_path.write_text(json.dumps(spec_obj, ensure_ascii=False), encoding="utf-8")
                proj = base / f"{label}-proj"
                self.assertEqual(
                    _run_board("init", str(proj), "--title", f"{label} Deck", "--width", str(cw), "--height", str(ch)).returncode,
                    0,
                )
                frag_out = base / f"{label}_frag.svg"
                slot_res = _run_board(
                    "slot",
                    "diagram",
                    "--project",
                    str(proj),
                    "--spec",
                    str(spec_path),
                    "--page",
                    "p01",
                    "--out",
                    str(frag_out),
                )
                self.assertEqual(slot_res.returncode, 0, f"{label}: {slot_res.stdout}{slot_res.stderr}")

                frag_root = ET.fromstring(frag_out.read_text(encoding="utf-8"))
                rects = [el for el in frag_root.iter() if el.tag.split("}")[-1] == "rect"]
                self.assertGreaterEqual(len(rects), 2)
                max_right = max(float(r.get("x", "0")) + float(r.get("width", "0")) for r in rects)
                min_left = min(float(r.get("x", "0")) for r in rects)
                max_bottom = max(float(r.get("y", "0")) + float(r.get("height", "0")) for r in rects)
                self.assertGreaterEqual(min_left, 0.0, f"{label} diagram overflowed left edge")
                self.assertLessEqual(max_right, cw, f"{label} diagram overflowed right edge ({max_right} > {cw})")
                self.assertLessEqual(max_bottom, ch, f"{label} diagram overflowed bottom edge ({max_bottom} > {ch})")

                lint_res = _run_board("check", str(proj), "--pages", "p01", "--lint-only")
                self.assertEqual(lint_res.returncode, 0, lint_res.stdout + lint_res.stderr)
                lint_out = json.loads(lint_res.stdout)
                self.assertTrue(lint_out["ok"], lint_out)
                issue_codes = set(lint_out["pages"][0]["issue_codes"])
                self.assertNotIn("OUT_OF_BOUNDS", issue_codes)
                self.assertNotIn("TEXT_OUT_OF_BOUNDS", issue_codes)

    def test_ranked_bar_cjk_labels_stay_within_box_and_reject_narrow_box(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            theme_css = THEMES_DIR / "editorial-wireframe" / "tokens.css"

            wide_spec = {
                "slot_id": "cjk_ranked",
                "engine": "chart",
                "kind": "ranked-bar",
                "box": {"x": 96, "y": 260, "width": 1080, "height": 560},
                "unit": " 条",
                "data": [
                    {"label": "第三方达人横向测评与开箱", "value": 253, "highlight": True},
                    {"label": "品牌官方账号主动触达发布", "value": 2},
                ],
            }
            wide_json = base / "wide_chart.json"
            wide_json.write_text(json.dumps(wide_spec, ensure_ascii=False), encoding="utf-8")
            wide_out = base / "wide_chart.svg"
            ok_proc = subprocess.run(
                [NODE_BIN, str(CHART_BUNDLE), "--spec", str(wide_json), "--theme", str(theme_css), "--out", str(wide_out)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stdout + ok_proc.stderr)

            root = ET.fromstring(wide_out.read_text(encoding="utf-8"))
            self.assertEqual(root.get("data-slot-export"), "native")
            vega_group = next((el for el in root if el.get("data-vega-size")), None)
            self.assertIsNotNone(vega_group)
            vw, _ = [float(v) for v in vega_group.get("data-vega-size").split("x")]
            tx_m = re.match(r"translate\(([-+\d.]+),\s*([-+\d.]+)\)", vega_group.get("transform") or "")
            self.assertIsNotNone(tx_m)
            tx = float(tx_m.group(1))
            self.assertEqual(tx, 96.0)
            self.assertLessEqual(tx + vw, 96.0 + 1080.0 + 40.0)
            self.assertNotIn("data-chart-rail", wide_out.read_text(encoding="utf-8"))

            narrow_spec = dict(wide_spec, slot_id="narrow_chart", box={"x": 96, "y": 260, "width": 220, "height": 560})
            narrow_json = base / "narrow_chart.json"
            narrow_json.write_text(json.dumps(narrow_spec, ensure_ascii=False), encoding="utf-8")
            bad_proc = subprocess.run(
                [NODE_BIN, str(CHART_BUNDLE), "--spec", str(narrow_json), "--theme", str(theme_css), "--out", str(base / "bad.svg")],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad_proc.returncode, 0)
            bad_payload = json.loads(bad_proc.stdout or bad_proc.stderr)
            self.assertEqual(bad_payload["code"], "LAYOUT_ASPECT_MISMATCH")

    def test_curated_stacked_grouped_and_quadrant_charts_across_themes_and_check(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            proj = base / "charts-proj"
            self.assertEqual(_run_board("init", str(proj), "--title", "Curated Charts").returncode, 0)

            specs = [
                (
                    "stacked_abs",
                    {
                        "slot_id": "stacked_abs",
                        "engine": "chart",
                        "kind": "stacked-bar",
                        "box": {"x": 96, "y": 240, "width": 1120, "height": 640},
                        "unit": "M",
                        "yTitle": "投入预算 (M)",
                        "highlight": "直客渠道",
                        "data": [
                            {"category": "Q1", "series": "传统代理", "value": 42},
                            {"category": "Q1", "series": "直客渠道", "value": 28},
                            {"category": "Q2", "series": "传统代理", "value": 36},
                            {"category": "Q2", "series": "直客渠道", "value": 48},
                            {"category": "Q3", "series": "传统代理", "value": 26},
                            {"category": "Q3", "series": "直客渠道", "value": 66},
                        ],
                    },
                ),
                (
                    "stacked_norm",
                    {
                        "slot_id": "stacked_norm",
                        "engine": "chart",
                        "kind": "stacked-bar",
                        "normalized": True,
                        "box": {"x": 96, "y": 240, "width": 1120, "height": 640},
                        "highlight": "自营",
                        "data": [
                            {"category": "2024", "series": "外包", "value": 70},
                            {"category": "2024", "series": "自营", "value": 30},
                            {"category": "2025", "series": "外包", "value": 45},
                            {"category": "2025", "series": "自营", "value": 55},
                        ],
                    },
                ),
                (
                    "grouped_cmp",
                    {
                        "slot_id": "grouped_cmp",
                        "engine": "chart",
                        "kind": "grouped-bar",
                        "box": {"x": 96, "y": 240, "width": 1120, "height": 640},
                        "unit": "%",
                        "yTitle": "留存率 (%)",
                        "highlight": "新工作台",
                        "data": [
                            {"category": "30天", "series": "旧流程", "value": 41},
                            {"category": "30天", "series": "新工作台", "value": 68},
                            {"category": "90天", "series": "旧流程", "value": 24},
                            {"category": "90天", "series": "新工作台", "value": 52},
                        ],
                    },
                ),
                (
                    "quad_pos",
                    {
                        "slot_id": "quad_pos",
                        "engine": "chart",
                        "kind": "quadrant",
                        "box": {"x": 96, "y": 240, "width": 1120, "height": 640},
                        "xTitle": "执行复杂度",
                        "yTitle": "战略价值",
                        "xMid": 50,
                        "yMid": 50,
                        "quadrantLabels": ["优先攻坚", "速赢杠杆", "低优观察", "长尾维护"],
                        "data": [
                            {"label": "即时换肤", "x": 78, "y": 86, "size": 32, "highlight": True},
                            {"label": "插槽预设", "x": 68, "y": 74, "size": 26, "highlight": True},
                            {"label": "静态导出", "x": 32, "y": 64, "size": 20},
                            {"label": "手工微调", "x": 28, "y": 30, "size": 16},
                        ],
                    },
                ),
            ]

            for theme_id in ("editorial-wireframe", "soft-bento", "dark-cockpit"):
                theme_css = THEMES_DIR / theme_id / "tokens.css"
                for idx, (sid, spec) in enumerate(specs):
                    spec_path = base / f"{sid}.json"
                    spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
                    out_svg = base / f"{sid}_{theme_id}.svg"
                    proc = subprocess.run(
                        [NODE_BIN, str(CHART_BUNDLE), "--spec", str(spec_path), "--theme", str(theme_css), "--out", str(out_svg)],
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(proc.returncode, 0, f"{sid} ({theme_id}) failed: {proc.stdout}\n{proc.stderr}")
                    frag_text = out_svg.read_text(encoding="utf-8")
                    self.assertIn(f'data-chart-kind="{spec["kind"]}"', frag_text)
                    self.assertIn("var(--accent)", frag_text)
                    self.assertIn('data-role="axis-tick"', frag_text)
                    self.assertNotIn("<marker", frag_text)
                    self.assertNotIn("<filter", frag_text)
                    self.assertNotIn('display="none"', frag_text)

                    # Readability floor gate on tiny box
                    tiny_spec = dict(spec, slot_id=f"{sid}_tiny", box={"x": 96, "y": 240, "width": 160, "height": 120})
                    tiny_path = base / f"{sid}_tiny.json"
                    tiny_path.write_text(json.dumps(tiny_spec, ensure_ascii=False), encoding="utf-8")
                    bad_proc = subprocess.run(
                        [NODE_BIN, str(CHART_BUNDLE), "--spec", str(tiny_path), "--theme", str(theme_css), "--out", str(base / "tiny.svg")],
                        capture_output=True,
                        text=True,
                    )
                    self.assertNotEqual(bad_proc.returncode, 0)
                    self.assertEqual(json.loads(bad_proc.stdout or bad_proc.stderr)["code"], "LAYOUT_ASPECT_MISMATCH")

            # Inject quadrant + stacked_abs + grouped_cmp into slide and verify board.py check passes cleanly
            for sid, spec in (specs[0], specs[2], specs[3]):
                spec_path = base / f"{sid}.json"
                self.assertEqual(_run_board("theme", "apply", str(proj), "--theme-id", "editorial-wireframe").returncode, 0)
                p1 = proj / "slides" / "p01.svg"
                p1.write_text(
                    '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                    '  <rect x="0" y="0" width="1920" height="1080" fill="var(--bg)"/>\n'
                    '  <text x="96" y="120" font-family="var(--font-sans)" font-size="40" fill="var(--ink)">Curated Charts</text>\n'
                    '</svg>\n',
                    encoding="utf-8",
                )
                self.assertEqual(_run_board("commit", "--root", str(proj), "--page", "p01").returncode, 0)
                slot_res = _run_board("slot", "chart", "--project", str(proj), "--spec", str(spec_path), "--page", "p01")
                self.assertEqual(slot_res.returncode, 0, slot_res.stdout + slot_res.stderr)
                chk = _run_board("check", str(proj), "--summary")
                self.assertEqual(chk.returncode, 0, f"{sid} check failed: {chk.stdout}\n{chk.stderr}")

            # Verify quadrant auto-crosshair uses true data median (not bounding-box midpoint)
            skew_spec = {
                "slot_id": "quad_median",
                "engine": "chart",
                "kind": "quadrant",
                "box": {"x": 96, "y": 240, "width": 1120, "height": 640},
                "xMin": 0,
                "xMax": 100,
                "yMin": 0,
                "yMax": 100,
                "data": [
                    {"label": "A", "x": 10, "y": 10},
                    {"label": "B", "x": 12, "y": 12},
                    {"label": "C", "x": 15, "y": 15},
                    {"label": "D", "x": 100, "y": 100, "highlight": True},
                ],
            }
            skew_path = base / "quad_median.json"
            skew_out = base / "quad_median.svg"
            skew_path.write_text(json.dumps(skew_spec, ensure_ascii=False), encoding="utf-8")
            skew_proc = subprocess.run(
                [NODE_BIN, str(CHART_BUNDLE), "--spec", str(skew_path), "--theme", str(THEMES_DIR / "editorial-wireframe" / "tokens.css"), "--out", str(skew_out)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(skew_proc.returncode, 0, skew_proc.stdout + skew_proc.stderr)
            import re

            skew_root = ET.fromstring(skew_out.read_text(encoding="utf-8"))
            tr_paths = [
                el for el in skew_root.iter()
                if el.tag.split("}")[-1] == "path" and el.get("fill") == "var(--surface-muted)"
            ]
            self.assertEqual(len(tr_paths), 1)
            # Median x=13.5 gives TR rect start ~133.9 (13.5% of 992) and width ~858, well above 650 (50% midpoint ~496)
            m_tr = re.search(r"M([0-9.]+),0h([0-9.]+)", tr_paths[0].get("d") or "")
            self.assertIsNotNone(m_tr)
            tr_x = float(m_tr.group(1))
            tr_w = float(m_tr.group(2))
            self.assertLess(tr_x, 200.0)
            self.assertGreater(tr_w, 750.0, f"Expected median-based TR quadrant rect width > 750, got {tr_w}")


class CjkBalancedWrappingAndBareTextProtectionTests(unittest.TestCase):
    def test_diagram_and_chart_slots_wrap_cjk_semantically_while_leaving_bare_slide_text_untouched(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            proj = base / "cjk-board"
            self.assertEqual(_run_board("init", str(proj), "--title", "CJK Slot Wrapping").returncode, 0)
            self.assertEqual(_run_board("theme", "apply", str(proj), "--theme-id", "editorial-wireframe").returncode, 0)

            manual_text_str = "处理罗永浩危机的三个步骤：创作者手工排布并受保护的裸文本节点保持单行原样"
            p1 = proj / "slides" / "p01.svg"
            p1.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="var(--bg)"/>\n'
                f'  <text id="creator_bare_heading" data-workbench-id="wb_creator_01" x="96" y="128" font-family="var(--font-sans)" font-size="34" font-weight="700" fill="var(--ink)">{manual_text_str}</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            self.assertEqual(_run_board("commit", "--root", str(proj), "--page", "p01").returncode, 0)

            # 1) Diagram slot (anchored) with narrow node w=230 and long Chinese label + sublabel
            diag_spec = {
                "slot_id": "cjk_diag_01",
                "engine": "diagram",
                "mode": "anchored",
                "nodes": [
                    {
                        "id": "n1",
                        "role": "hub",
                        "shape": "rect",
                        "cx": 300,
                        "cy": 430,
                        "w": 230,
                        "h": 150,
                        "label": "处理罗永浩危机的三个步骤",
                        "sublabel": "高声量低转化渠道的预算重分配策略（2026Q1）",
                    },
                    {
                        "id": "n2",
                        "role": "node",
                        "shape": "rect",
                        "cx": 660,
                        "cy": 430,
                        "w": 230,
                        "h": 150,
                        "label": "核心渠道转化率显著高于对照组",
                        "sublabel": "摩擦暴露率下降 +33.2%",
                    },
                ],
                "edges": [
                    {"from": "n1", "to": "n2", "accent": True, "label": "危机响应与渠道校准闭环"},
                ],
            }
            diag_path = base / "cjk_diag.json"
            diag_path.write_text(json.dumps(diag_spec, ensure_ascii=False), encoding="utf-8")
            diag_res = _run_board("slot", "diagram", "--project", str(proj), "--spec", str(diag_path), "--page", "p01")
            self.assertEqual(diag_res.returncode, 0, diag_res.stdout + diag_res.stderr)

            # 2) Chart slot (grouped-bar) with long Chinese category labels
            chart_spec = {
                "slot_id": "cjk_chart_01",
                "engine": "chart",
                "kind": "grouped-bar",
                "box": {"x": 860, "y": 250, "width": 620, "height": 640},
                "unit": "%",
                "highlight": "垂类直播间",
                "data": [
                    {"category": "处理罗永浩危机的三个步骤", "series": "官方旗舰店", "value": 22},
                    {"category": "处理罗永浩危机的三个步骤", "series": "垂类直播间", "value": 41},
                    {"category": "高声量低转化渠道的预算重分配", "series": "官方旗舰店", "value": 18},
                    {"category": "高声量低转化渠道的预算重分配", "series": "垂类直播间", "value": 29},
                ],
            }
            chart_path = base / "cjk_chart.json"
            chart_path.write_text(json.dumps(chart_spec, ensure_ascii=False), encoding="utf-8")
            chart_res = _run_board("slot", "chart", "--project", str(proj), "--spec", str(chart_path), "--page", "p01")
            self.assertEqual(chart_res.returncode, 0, chart_res.stdout + chart_res.stderr)

            # Reskin across theme to ensure slot recompile also preserves bare <text> untouched
            self.assertEqual(_run_board("theme", "apply", str(proj), "--theme-id", "soft-bento").returncode, 0)

            slide_xml = p1.read_text(encoding="utf-8")
            slide_root = ET.fromstring(slide_xml)

            # Bare creator <text> node outside slots MUST remain single-line verbatim (zero injected <tspan>, exact coords)
            bare_el = next(el for el in slide_root.iter() if el.get("id") == "creator_bare_heading")
            self.assertEqual(list(bare_el), [], "Creator bare <text> node must NEVER be wrapped into <tspan> children")
            self.assertEqual(bare_el.text, manual_text_str)
            self.assertEqual(bare_el.get("x"), "96")
            self.assertEqual(bare_el.get("y"), "128")

            # Inside diagram slot: node label "处理罗永浩危机的三个步骤" MUST wrap into >=2 balanced <tspan> lines without splitting "危机" or starting line 2 with "的"
            diag_g = next(el for el in slide_root.iter() if el.get("data-slot-id") == "cjk_diag_01")
            diag_texts = [el for el in diag_g.iter() if el.tag.split("}")[-1] == "text"]
            n1_title_el = next(
                el for el in diag_texts
                if "".join(el.itertext()) == "处理罗永浩危机的三个步骤"
            )
            n1_tspans = [c.text or "" for c in n1_title_el if c.tag.split("}")[-1] == "tspan"]
            self.assertGreaterEqual(len(n1_tspans), 2, f"Expected diagram node title to wrap into <tspan>, got {ET.tostring(n1_title_el, encoding='unicode')}")
            self.assertTrue(any("危机" in ln for ln in n1_tspans), f"Must not split '危机': {n1_tspans}")
            for ln in n1_tspans[1:]:
                self.assertNotRegex(ln, r"^[的了与及，。、；：！？）》】」”%]")

            # Inside chart slot: x-axis category label MUST wrap into >=2 balanced <tspan> lines obeying Kinsoku
            chart_g = next(el for el in slide_root.iter() if el.get("data-slot-id") == "cjk_chart_01")
            chart_texts = [el for el in chart_g.iter() if el.tag.split("}")[-1] == "text"]

            cat_axis_el = next(
                el for el in chart_texts
                if "".join(el.itertext()) == "处理罗永浩危机的三个步骤"
            )
            cat_tspans = [c.text or "" for c in cat_axis_el if c.tag.split("}")[-1] == "tspan"]
            self.assertGreaterEqual(len(cat_tspans), 2, "Expected long grouped-bar x-axis category label to wrap into balanced <tspan> lines")
            self.assertTrue(any("危机" in ln for ln in cat_tspans), f"Chart category axis must not split '危机': {cat_tspans}")
            for ln in cat_tspans[1:]:
                self.assertNotRegex(ln, r"^[的了与及，。、；：！？）》】」”%]")


class TokenDrivenSlotsAndContractTests(unittest.TestCase):
    def test_declarative_tokens_drive_custom_theme_soft_bento_borderless_and_density_default(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            custom_css = base / "editorial-flat.tokens.css"
            custom_css.write_text(
                ":root {\n"
                "  --theme-name: editorial-flat;\n"
                "  --theme-label: 扁平编辑;\n"
                "  --surface-mode: editorial-flat;\n"
                "  --density-default: 讲;\n"
                "  --radius: 4px;\n"
                "  --stroke-width: 1px;\n"
                "  --bar-radius: 9px;\n"
                "  --grid-opacity: 0.25;\n"
                "  --node-radius: 22px;\n"
                "  --node-stroke-width: 2.5px;\n"
                "  --quadrant-tint-opacity: 0.35;\n"
                "  --bg: #FAF9F6;\n"
                "  --surface: #FFFFFF;\n"
                "  --surface-muted: #EFECE6;\n"
                "  --ink: #1A1A1A;\n"
                "  --ink-2: #4E4E4E;\n"
                "  --ink-3: #767676;\n"
                "  --line: #2F2F2F;\n"
                "  --line-soft: #D0CEC7;\n"
                "  --accent: #0F766E;\n"
                "  --accent-ink: #FFFFFF;\n"
                "  --hub-bg: #1A1A1A;\n"
                "  --hub-ink: #FFFFFF;\n"
                "  --hub-sub: #D4D4D4;\n"
                "  --font-sans: 'Noto Sans SC', 'PingFang SC', sans-serif;\n"
                "  --font-num: 'Inter', 'Helvetica Neue', sans-serif;\n"
                "  --size-h1: 42px;\n"
                "  --size-h2: 24px;\n"
                "  --size-body: 16px;\n"
                "  --size-caption: 14px;\n"
                "}\n",
                encoding="utf-8",
            )

            # 1) Diagram honors --node-radius and --node-stroke-width from custom tokens.css
            diag_spec = {
                "slot_id": "custom_diag",
                "engine": "diagram",
                "mode": "anchored",
                "nodes": [
                    {"id": "n1", "role": "node", "shape": "rect", "cx": 420, "cy": 420, "w": 260, "h": 110, "label": "Node A"},
                    {"id": "n2", "role": "hub", "shape": "rect", "cx": 820, "cy": 420, "w": 260, "h": 110, "label": "Hub B"},
                ],
                "edges": [{"from": "n1", "to": "n2"}],
            }
            diag_path = base / "custom_diag.json"
            diag_path.write_text(json.dumps(diag_spec, ensure_ascii=False), encoding="utf-8")
            diag_out = base / "custom_diag.svg"
            proc = subprocess.run(
                [NODE_BIN, str(DIAGRAM_BUNDLE), "--spec", str(diag_path), "--theme", str(custom_css), "--out", str(diag_out)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            diag_root = ET.fromstring(diag_out.read_text(encoding="utf-8"))
            rects = [el for el in diag_root.iter() if el.tag.split("}")[-1] == "rect"]
            self.assertEqual(float(rects[0].get("rx")), 22.0)
            self.assertEqual(float(rects[0].get("stroke-width")), 2.5)
            self.assertEqual(float(rects[1].get("rx")), 22.0)

            # 2) soft-bento (--stroke-width: 0px) renders standard node genuinely borderless (stroke="none")
            bento_out = base / "bento_borderless.svg"
            proc_bento = subprocess.run(
                [
                    NODE_BIN,
                    str(DIAGRAM_BUNDLE),
                    "--spec",
                    str(diag_path),
                    "--theme",
                    str(THEMES_DIR / "soft-bento" / "tokens.css"),
                    "--out",
                    str(bento_out),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_bento.returncode, 0, proc_bento.stdout + proc_bento.stderr)
            bento_root = ET.fromstring(bento_out.read_text(encoding="utf-8"))
            bento_rects = [el for el in bento_root.iter() if el.tag.split("}")[-1] == "rect"]
            self.assertEqual(bento_rects[0].get("stroke"), "none")
            self.assertIsNone(bento_rects[0].get("stroke-width"))
            self.assertEqual(float(bento_rects[0].get("rx")), 18.0)

            # 3) Chart honors --grid-opacity and --quadrant-tint-opacity from custom tokens.css
            quad_spec = {
                "slot_id": "custom_quad",
                "engine": "chart",
                "kind": "quadrant",
                "box": {"x": 96, "y": 240, "width": 1000, "height": 600},
                "data": [
                    {"label": "Alpha", "x": 20, "y": 30},
                    {"label": "Beta", "x": 80, "y": 85, "highlight": True},
                ],
            }
            quad_path = base / "custom_quad.json"
            quad_path.write_text(json.dumps(quad_spec, ensure_ascii=False), encoding="utf-8")
            quad_out = base / "custom_quad.svg"
            proc_q = subprocess.run(
                [NODE_BIN, str(CHART_BUNDLE), "--spec", str(quad_path), "--theme", str(custom_css), "--out", str(quad_out)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_q.returncode, 0, proc_q.stdout + proc_q.stderr)
            q_root = ET.fromstring(quad_out.read_text(encoding="utf-8"))
            tint_els = [el for el in q_root.iter() if el.get("fill") == "var(--surface-muted)"]
            self.assertEqual(len(tint_els), 1)
            self.assertAlmostEqual(float(tint_els[0].get("opacity", "1")), 0.35, places=2)
            grid_lines = [
                el for el in q_root.iter()
                if el.tag.split("}")[-1] == "line" and el.get("stroke") == "var(--line-soft)" and el.get("stroke-opacity")
            ]
            self.assertTrue(grid_lines, "Expected grid lines with stroke-opacity from --grid-opacity")
            self.assertTrue(all(abs(float(el.get("stroke-opacity")) - 0.25) < 0.01 for el in grid_lines))

            # 4) --bar-radius=9px produces rounded bar corner curves (radius 9) vs --bar-radius=0px square bars
            bar_spec = {
                "slot_id": "custom_bar",
                "engine": "chart",
                "kind": "ranked-bar",
                "box": {"x": 96, "y": 240, "width": 1000, "height": 520},
                "data": [
                    {"label": "Item A", "value": 80, "highlight": True},
                    {"label": "Item B", "value": 45},
                ],
            }
            bar_path = base / "custom_bar.json"
            bar_path.write_text(json.dumps(bar_spec, ensure_ascii=False), encoding="utf-8")
            bar_round_out = base / "bar_round.svg"
            proc_br = subprocess.run(
                [NODE_BIN, str(CHART_BUNDLE), "--spec", str(bar_path), "--theme", str(custom_css), "--out", str(bar_round_out)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_br.returncode, 0, proc_br.stdout + proc_br.stderr)
            bar_round_txt = bar_round_out.read_text(encoding="utf-8")
            # Vega encodes cornerRadiusEnd=9 via cubic Bezier corner from (x-9, 0) to (x, 9)
            self.assertRegex(bar_round_txt, r"L599,0C[^L]+,608,9L")

            zero_bar_css = base / "zero-bar.tokens.css"
            zero_bar_css.write_text(
                custom_css.read_text(encoding="utf-8").replace("--bar-radius: 9px;", "--bar-radius: 0px;"),
                encoding="utf-8",
            )
            bar_sq_out = base / "bar_square.svg"
            proc_bsq = subprocess.run(
                [NODE_BIN, str(CHART_BUNDLE), "--spec", str(bar_path), "--theme", str(zero_bar_css), "--out", str(bar_sq_out)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_bsq.returncode, 0, proc_bsq.stdout + proc_bsq.stderr)
            self.assertNotIn("<clipPath", bar_sq_out.read_text(encoding="utf-8"))

            # 5) --density-default: 讲 enforces 14px readability floor automatically via BOTH direct bundle AND board.py slot CLI
            floor13_bar = dict(bar_spec, slot_id="floor13_bar", tickFontSize=13)
            floor13_path = base / "floor13_bar.json"
            floor13_path.write_text(json.dumps(floor13_bar, ensure_ascii=False), encoding="utf-8")

            # Passes under editorial-wireframe (--density-default: 读 -> floor 12)
            proc_read = subprocess.run(
                [NODE_BIN, str(CHART_BUNDLE), "--spec", str(floor13_path), "--theme", str(THEMES_DIR / "editorial-wireframe" / "tokens.css")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_read.returncode, 0, proc_read.stderr)

            # Fails under dark-cockpit (--density-default: 讲 -> floor 14) WITHOUT --density flag!
            proc_dark = subprocess.run(
                [NODE_BIN, str(CHART_BUNDLE), "--spec", str(floor13_path), "--theme", str(THEMES_DIR / "dark-cockpit" / "tokens.css")],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc_dark.returncode, 0, "dark-cockpit --density-default: 讲 must enforce floor 14")
            self.assertEqual(json.loads(proc_dark.stderr.strip().splitlines()[-1])["floor"], 14)

            # Also enforced through board.py slot chart --theme dark-cockpit (when --mode is omitted)
            cli_dark = _run_board("slot", "chart", "--spec", str(floor13_path), "--theme", "dark-cockpit")
            self.assertNotEqual(cli_dark.returncode, 0, "board.py slot must honor theme --density-default: 讲")
            self.assertEqual(json.loads(cli_dark.stdout)["floor"], 14)

    def test_verdict_rail_is_hard_retired_and_charts_declare_native_export_within_box(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            theme_css = THEMES_DIR / "soft-bento" / "tokens.css"

            # 1) verdictRail fails loudly via both direct bundle and board.py slot chart
            retired_spec = {
                "slot_id": "retired_rail",
                "engine": "chart",
                "kind": "ranked-bar",
                "box": {"x": 96, "y": 260, "width": 1080, "height": 560},
                "data": [{"label": "A", "value": 80, "highlight": True}, {"label": "B", "value": 40}],
                "verdictRail": {"kicker": "VERDICT", "heroMetric": "+50%", "heroLabel": "Removed"},
            }
            retired_path = base / "retired.json"
            retired_path.write_text(json.dumps(retired_spec, ensure_ascii=False), encoding="utf-8")

            proc_bad = subprocess.run(
                [NODE_BIN, str(CHART_BUNDLE), "--spec", str(retired_path), "--theme", str(theme_css)],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc_bad.returncode, 0, "verdictRail must fail loudly")
            err_diag = json.loads(proc_bad.stderr.strip().splitlines()[-1])
            self.assertEqual(err_diag["code"], "INVALID_SLOT_SPEC")
            self.assertIn("verdictRail", err_diag["error"])
            self.assertIn("SVG", err_diag["error"])

            cli_bad = _run_board("slot", "chart", "--spec", str(retired_path), "--theme", "soft-bento")
            self.assertNotEqual(cli_bad.returncode, 0, "board.py slot chart must reject verdictRail")
            cli_diag = json.loads(cli_bad.stdout)
            self.assertEqual(cli_diag["code"], "INVALID_SLOT_SPEC")
            self.assertIn("verdictRail", cli_diag["error"])

            # 2) Valid chart emits data-slot-export="native" and has no data-chart-rail outside box
            clean_spec = dict(retired_spec, slot_id="clean_native_chart")
            clean_spec.pop("verdictRail")
            clean_path = base / "clean.json"
            clean_path.write_text(json.dumps(clean_spec, ensure_ascii=False), encoding="utf-8")
            proc_ok = subprocess.run(
                [NODE_BIN, str(CHART_BUNDLE), "--spec", str(clean_path), "--theme", str(theme_css)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
            root = ET.fromstring(proc_ok.stdout)
            self.assertEqual(root.get("data-slot-export"), "native")
            self.assertNotIn("data-chart-rail", proc_ok.stdout)

    def test_chart_canvas_scaled_default_box_cjk_line_rightpad_highlight_quadrant_order_and_strict_keys(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            theme_css = THEMES_DIR / "soft-bento" / "tokens.css"

            # 1) Omitting spec.box scales cleanly to portrait (1080x1920) canvas without overflowing right edge
            portrait_bar = {
                "slot_id": "portrait_default_box",
                "engine": "chart",
                "kind": "ranked-bar",
                "unit": "%",
                "data": [
                    {"label": "线上渠道", "value": 74, "highlight": True},
                    {"label": "线下渠道", "value": 42},
                ],
            }
            pbar_path = base / "pbar.json"
            pbar_path.write_text(json.dumps(portrait_bar, ensure_ascii=False), encoding="utf-8")
            proj = base / "portrait-chart-proj"
            self.assertEqual(_run_board("init", str(proj), "--title", "Portrait Chart", "--width", "1080", "--height", "1920").returncode, 0)
            pbar_out = base / "pbar_out.svg"
            res_pbar = _run_board("slot", "chart", "--project", str(proj), "--spec", str(pbar_path), "--out", str(pbar_out))
            self.assertEqual(res_pbar.returncode, 0, res_pbar.stdout + res_pbar.stderr)
            pbar_root = ET.fromstring(pbar_out.read_text(encoding="utf-8"))
            vg = next(el for el in pbar_root if el.get("data-vega-size"))
            tx_m = re.match(r"translate\(([-+\d.]+),\s*([-+\d.]+)\)", vg.get("transform") or "")
            self.assertIsNotNone(tx_m)
            tx = float(tx_m.group(1))
            vw, _ = [float(v) for v in vg.get("data-vega-size").split("x")]
            self.assertEqual(tx, 54.0, "Portrait default box x should be 5% of 1080 (54px)")
            self.assertLessEqual(tx + vw, 1080.0, f"Chart overflowed portrait 1080 canvas: {tx} + {vw}")

            # 2) Line chart with long Chinese series names reserves estimateTextPx-based rightPad and fits inside box.width
            cjk_line = {
                "slot_id": "cjk_line_pad",
                "engine": "chart",
                "kind": "line",
                "box": {"x": 96, "y": 260, "width": 900, "height": 540},
                "unit": "%",
                "data": [
                    {"x": 2023, "series": "传统线下经销商", "value": 42},
                    {"x": 2024, "series": "传统线下经销商", "value": 38},
                    {"x": 2023, "series": "品牌垂类直播间", "value": 18, "highlight": True},
                    {"x": 2024, "series": "品牌垂类直播间", "value": 86},
                ],
            }
            cline_path = base / "cjk_line.json"
            cline_path.write_text(json.dumps(cjk_line, ensure_ascii=False), encoding="utf-8")
            proc_cl = subprocess.run(
                [NODE_BIN, str(CHART_BUNDLE), "--spec", str(cline_path), "--theme", str(theme_css)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_cl.returncode, 0, proc_cl.stderr)
            cl_root = ET.fromstring(proc_cl.stdout)
            cl_vg = next(el for el in cl_root if el.get("data-vega-size"))
            cl_vw, _ = [float(v) for v in cl_vg.get("data-vega-size").split("x")]
            self.assertLessEqual(cl_vw, 900.0, f"Line chart SVG width {cl_vw} exceeded box.width 900")
            # Row-level highlight on first point of "品牌垂类直播间" focuses that entire series with var(--accent)
            end_lbl = next(
                el for el in cl_root.iter()
                if el.tag.split("}")[-1] == "text" and "品牌垂类直播间" in "".join(el.itertext())
            )
            self.assertEqual(end_lbl.get("fill"), "var(--accent)")

            # 3) Row-level highlight works consistently on stacked-bar and grouped-bar too (without top-level spec.highlight)
            for kind in ("stacked-bar", "grouped-bar"):
                row_hl_spec = {
                    "slot_id": f"row_hl_{kind}",
                    "engine": "chart",
                    "kind": kind,
                    "box": {"x": 96, "y": 240, "width": 1000, "height": 580},
                    "data": [
                        {"category": "Q1", "series": "核心直营", "value": 45, "highlight": True},
                        {"category": "Q1", "series": "传统渠道", "value": 55},
                        {"category": "Q2", "series": "核心直营", "value": 60},
                        {"category": "Q2", "series": "传统渠道", "value": 40},
                    ],
                }
                rp = base / f"{kind}_hl.json"
                rp.write_text(json.dumps(row_hl_spec, ensure_ascii=False), encoding="utf-8")
                proc_hl = subprocess.run(
                    [NODE_BIN, str(CHART_BUNDLE), "--spec", str(rp), "--theme", str(theme_css)],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc_hl.returncode, 0, proc_hl.stderr)
                hl_root = ET.fromstring(proc_hl.stdout)
                legend_g = next(el for el in hl_root if el.get("data-chart-legend") == "true")
                legend_rects = [el for el in legend_g if el.tag.split("}")[-1] == "rect"]
                # First series ("核心直营") had row-level highlight: True -> must get var(--accent) (not default last series)
                self.assertEqual(legend_rects[0].get("fill"), "var(--accent)", f"{kind} ignored row-level highlight")
                self.assertNotEqual(legend_rects[1].get("fill"), "var(--accent)")

            # 4) quadrantLabels supports BOTH [tl, tr, bl, br] array AND {tl, tr, bl, br} object in visual reading order
            def _quad_positions(q_labels):
                qspec = {
                    "slot_id": "quad_order",
                    "engine": "chart",
                    "kind": "quadrant",
                    "box": {"x": 96, "y": 240, "width": 1000, "height": 600},
                    "xMin": 0,
                    "xMax": 100,
                    "yMin": 0,
                    "yMax": 100,
                    "xMid": 50,
                    "yMid": 50,
                    "quadrantLabels": q_labels,
                    "data": [{"label": "P1", "x": 70, "y": 75, "highlight": True}],
                }
                qp = base / "q_ord.json"
                qp.write_text(json.dumps(qspec, ensure_ascii=False), encoding="utf-8")
                proc_q = subprocess.run(
                    [NODE_BIN, str(CHART_BUNDLE), "--spec", str(qp), "--theme", str(theme_css)],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc_q.returncode, 0, proc_q.stderr)
                qr = ET.fromstring(proc_q.stdout)
                coords = {}
                for el in qr.iter():
                    if el.tag.split("}")[-1] == "text":
                        txt = "".join(el.itertext()).strip()
                        if txt in ("TL_LABEL", "TR_LABEL", "BL_LABEL", "BR_LABEL"):
                            m = re.search(r"translate\(([-+\d.]+),([-+\d.]+)\)", el.get("transform") or "")
                            self.assertIsNotNone(m, ET.tostring(el, encoding="unicode"))
                            coords[txt] = (float(m.group(1)), float(m.group(2)))
                return coords

            for label_input in (
                ["TL_LABEL", "TR_LABEL", "BL_LABEL", "BR_LABEL"],
                {"tl": "TL_LABEL", "tr": "TR_LABEL", "bl": "BL_LABEL", "br": "BR_LABEL"},
            ):
                pos = _quad_positions(label_input)
                self.assertEqual(set(pos.keys()), {"TL_LABEL", "TR_LABEL", "BL_LABEL", "BR_LABEL"})
                self.assertLess(pos["TL_LABEL"][0], pos["TR_LABEL"][0], f"TL must be left of TR for {label_input}")
                self.assertLess(pos["BL_LABEL"][0], pos["BR_LABEL"][0], f"BL must be left of BR for {label_input}")
                self.assertLess(pos["TL_LABEL"][1], pos["BL_LABEL"][1], f"TL must be above BL for {label_input}")
                self.assertLess(pos["TR_LABEL"][1], pos["BR_LABEL"][1], f"TR must be above BR for {label_input}")

            # 5) Unknown or kind-unsupported keys fail loudly with INVALID_SLOT_SPEC and allowed key list
            bad_chart_cases = [
                # Unknown top-level key
                {"kind": "ranked-bar", "bogusKey": 123, "data": [{"label": "A", "value": 10}]},
                # Kind-unsupported key (quadrantLabels on ranked-bar)
                {"kind": "ranked-bar", "quadrantLabels": ["a", "b", "c", "d"], "data": [{"label": "A", "value": 10}]},
                # Kind-unsupported key (normalized on grouped-bar)
                {"kind": "grouped-bar", "normalized": True, "data": [{"category": "Q1", "series": "S1", "value": 10}]},
                # Unknown row key
                {"kind": "ranked-bar", "data": [{"label": "A", "val": 10}]},
                # Unknown quadrantLabels object key
                {"kind": "quadrant", "quadrantLabels": {"topLeft": "X"}, "data": [{"label": "A", "x": 10, "y": 20}]},
            ]
            for idx, bad_spec in enumerate(bad_chart_cases):
                bp = base / f"bad_chart_{idx}.json"
                bp.write_text(json.dumps(bad_spec, ensure_ascii=False), encoding="utf-8")
                proc_b = subprocess.run(
                    [NODE_BIN, str(CHART_BUNDLE), "--spec", str(bp), "--theme", str(theme_css)],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(proc_b.returncode, 0, f"Expected bad chart case #{idx} to fail loudly")
                bdiag = json.loads(proc_b.stderr.strip().splitlines()[-1])
                self.assertEqual(bdiag["code"], "INVALID_SLOT_SPEC", bdiag)
                self.assertTrue(bdiag.get("allowed_keys"), f"Expected allowed_keys diagnostic in {bdiag}")

    def test_diagram_two_axis_contract_no_bento_ellipse_mutation_unified_fonts_and_strict_keys(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            bento_css = THEMES_DIR / "soft-bento" / "tokens.css"

            # 1) All 4 roles x 4 shapes compile cleanly in soft-bento AND ellipse stays <ellipse> (zero silent mutation!)
            two_axis_spec = {
                "slot_id": "two_axis_demo",
                "engine": "diagram",
                "mode": "anchored",
                "nodes": [
                    {"id": "n_node", "role": "node", "shape": "ellipse", "cx": 300, "cy": 360, "w": 260, "h": 100, "label": "Standard"},
                    {"id": "n_hub", "role": "hub", "shape": "circle", "cx": 660, "cy": 360, "w": 150, "h": 150, "label": "Hub"},
                    {"id": "n_accent", "role": "accent", "shape": "pill", "cx": 1020, "cy": 360, "w": 240, "h": 96, "label": "Accent"},
                    {"id": "n_muted", "role": "muted", "shape": "rect", "cx": 1380, "cy": 360, "w": 240, "h": 96, "label": "Muted"},
                ],
                "edges": [
                    {"from": "n_node", "to": "n_hub", "label": "Feed"},
                    {"from": "n_hub", "to": "n_accent", "label": "Focus", "accent": True},
                    {"from": "n_accent", "to": "n_muted", "label": "Archive"},
                ],
            }
            spec_p = base / "two_axis.json"
            spec_p.write_text(json.dumps(two_axis_spec, ensure_ascii=False), encoding="utf-8")
            proc = subprocess.run(
                [NODE_BIN, str(DIAGRAM_BUNDLE), "--spec", str(spec_p), "--theme", str(bento_css)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            root = ET.fromstring(proc.stdout)
            tags = [el.tag.split("}")[-1] for el in root.iter()]
            self.assertIn("ellipse", tags, "soft-bento must NOT silently mutate ellipse to pill")
            self.assertIn("circle", tags)
            fills = {el.get("fill") for el in root.iter() if el.tag.split("}")[-1] in ("ellipse", "circle", "rect")}
            self.assertTrue({"var(--surface)", "var(--hub-bg)", "var(--accent)", "var(--surface-muted)"}.issubset(fills))

            # 2) Anchored and ELK (when scale >= 1, textScale === 1) emit identical default font sizes
            anchored_font_spec = {
                "slot_id": "font_anchored",
                "mode": "anchored",
                "nodes": [
                    {"id": "a", "role": "hub", "cx": 360, "cy": 420, "w": 260, "h": 110, "label": "Hub Title", "sublabel": "Hub Sub"},
                    {"id": "b", "role": "node", "cx": 860, "cy": 420, "w": 260, "h": 110, "label": "Node Title", "sublabel": "Node Sub"},
                ],
                "edges": [{"from": "a", "to": "b", "label": "Edge Label"}],
            }
            elk_font_spec = {
                "slot_id": "font_elk",
                "mode": "elk",
                "box": {"x": 96, "y": 240, "width": 1728, "height": 700},
                "nodes": [
                    {"id": "a", "role": "hub", "w": 260, "h": 110, "label": "Hub Title", "sublabel": "Hub Sub"},
                    {"id": "b", "role": "node", "w": 260, "h": 110, "label": "Node Title", "sublabel": "Node Sub"},
                ],
                "edges": [{"from": "a", "to": "b", "label": "Edge Label"}],
            }
            def _font_map(spec_obj, name):
                p = base / f"{name}.json"
                p.write_text(json.dumps(spec_obj, ensure_ascii=False), encoding="utf-8")
                pr = subprocess.run(
                    [NODE_BIN, str(DIAGRAM_BUNDLE), "--spec", str(p), "--theme", str(bento_css)],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(pr.returncode, 0, pr.stderr)
                r = ET.fromstring(pr.stdout)
                return {
                    "".join(el.itertext()).strip(): int(float(el.get("font-size")))
                    for el in r.iter()
                    if el.tag.split("}")[-1] == "text"
                }

            self.assertEqual(
                _font_map(anchored_font_spec, "f_anc"),
                _font_map(elk_font_spec, "f_elk"),
                "anchored and elk base font defaults must be unified",
            )

            # 3) Unknown, retired, and mode-unsupported diagram keys fail loudly with INVALID_SLOT_SPEC
            bad_diagram_cases = [
                # Retired roles: apex, callout, pill, base
                {"mode": "anchored", "nodes": [{"id": "a", "role": "apex", "cx": 400, "cy": 400, "w": 200, "h": 90, "label": "X"}]},
                {"mode": "anchored", "nodes": [{"id": "a", "role": "callout", "cx": 400, "cy": 400, "w": 200, "h": 90, "label": "X"}]},
                {"mode": "anchored", "nodes": [{"id": "a", "role": "pill", "cx": 400, "cy": 400, "w": 200, "h": 90, "label": "X"}]},
                # Retired ad-hoc style keys: tone, surface, border, allowBentoCard, fill
                {"mode": "anchored", "nodes": [{"id": "a", "tone": "accent-solid", "cx": 400, "cy": 400, "w": 200, "h": 90, "label": "X"}]},
                {"mode": "anchored", "nodes": [{"id": "a", "surface": "muted", "cx": 400, "cy": 400, "w": 200, "h": 90, "label": "X"}]},
                {"mode": "anchored", "nodes": [{"id": "a", "allowBentoCard": False, "cx": 400, "cy": 400, "w": 200, "h": 90, "label": "X"}]},
                {"mode": "anchored", "nodes": [{"id": "a", "border": False, "cx": 400, "cy": 400, "w": 200, "h": 90, "label": "X"}]},
                # Unknown shape
                {"mode": "anchored", "nodes": [{"id": "a", "shape": "hexagon", "cx": 400, "cy": 400, "w": 200, "h": 90, "label": "X"}]},
                # Mode-unsupported in anchored: direction, box, maxTextWidth
                {"mode": "anchored", "direction": "RIGHT", "nodes": [{"id": "a", "cx": 400, "cy": 400, "w": 200, "h": 90, "label": "X"}]},
                {"mode": "anchored", "box": {"x": 0, "y": 0, "width": 500, "height": 500}, "nodes": [{"id": "a", "cx": 400, "cy": 400, "w": 200, "h": 90, "label": "X"}]},
                # Mode-unsupported in elk: annotations, cx/cy on node, curve/bidirectional on edge
                {"mode": "elk", "annotations": [{"text": "Hi", "x": 100, "y": 100}], "nodes": [{"id": "a", "label": "X"}]},
                {"mode": "elk", "nodes": [{"id": "a", "cx": 400, "cy": 400, "label": "X"}]},
                {
                    "mode": "elk",
                    "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
                    "edges": [{"from": "a", "to": "b", "curve": {"offsetX": 40}}],
                },
                # Unknown top-level key
                {"mode": "elk", "mysteryFlag": True, "nodes": [{"id": "a", "label": "A"}]},
            ]
            for idx, bad_spec in enumerate(bad_diagram_cases):
                bp = base / f"bad_diag_{idx}.json"
                bp.write_text(json.dumps(bad_spec, ensure_ascii=False), encoding="utf-8")
                proc_b = subprocess.run(
                    [NODE_BIN, str(DIAGRAM_BUNDLE), "--spec", str(bp), "--theme", str(bento_css)],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(proc_b.returncode, 0, f"Expected bad diagram case #{idx} to fail loudly: {bad_spec}")
                bdiag = json.loads(proc_b.stderr.strip().splitlines()[-1])
                self.assertEqual(bdiag["code"], "INVALID_SLOT_SPEC", bdiag)

    def test_project_slides_inherit_theme_density_default_and_adopt_on_instant_reskin(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)

            sub13_spec = base / "diag_sub13.json"
            sub13_spec.write_text(
                json.dumps(
                    {
                        "slot_id": "dens_diag",
                        "engine": "diagram",
                        "mode": "anchored",
                        "nodes": [
                            {"id": "a", "role": "hub", "cx": 480, "cy": 500, "w": 260, "h": 96, "label": "Core", "sublabel": "Sub", "subSize": 13},
                            {"id": "b", "role": "node", "cx": 980, "cy": 500, "w": 260, "h": 96, "label": "Leaf"},
                        ],
                        "edges": [{"from": "a", "to": "b"}],
                    }
                ),
                encoding="utf-8",
            )
            sub15_spec = base / "diag_sub15.json"
            sub15_spec.write_text(
                json.dumps(
                    {
                        "slot_id": "dens_diag",
                        "engine": "diagram",
                        "mode": "anchored",
                        "nodes": [
                            {"id": "a", "role": "hub", "cx": 480, "cy": 500, "w": 260, "h": 96, "label": "Core", "sublabel": "Sub", "subSize": 15},
                            {"id": "b", "role": "node", "cx": 980, "cy": 500, "w": 260, "h": 96, "label": "Leaf"},
                        ],
                        "edges": [{"from": "a", "to": "b"}],
                    }
                ),
                encoding="utf-8",
            )

            # 1) init --title WITHOUT --mode -> theme apply dark-cockpit -> slot diagram uses 讲 (14px floor) automatically
            proj = base / "proj-inherit"
            self.assertEqual(_run_board("init", str(proj), "--title", "Density Inherit").returncode, 0)
            self.assertEqual(_run_board("theme", "apply", str(proj), "--theme-id", "dark-cockpit").returncode, 0)

            res_13_dark = _run_board("slot", "diagram", "--project", str(proj), "--page", "p01", "--spec", str(sub13_spec))
            self.assertNotEqual(res_13_dark.returncode, 0, f"Expected 13px subSize blocked by dark-cockpit 讲 floor: {res_13_dark.stdout}")
            err_13 = json.loads(res_13_dark.stdout)
            self.assertEqual(err_13["code"], "LAYOUT_ASPECT_MISMATCH", err_13)
            self.assertEqual(err_13.get("floor"), 14, err_13)

            res_15_dark = _run_board("slot", "diagram", "--project", str(proj), "--page", "p01", "--spec", str(sub15_spec))
            self.assertEqual(res_15_dark.returncode, 0, res_15_dark.stdout + res_15_dark.stderr)
            out_15_dark = json.loads(res_15_dark.stdout)
            self.assertEqual(out_15_dark["mode"], "讲", out_15_dark)
            mirror_p1 = json.loads((proj / "_internal" / "slots" / "p01" / "dens_diag.json").read_text(encoding="utf-8"))
            self.assertIsNone(mirror_p1["mode"], "Slot mirror must not freeze inherited mode")

            # add-page without --mode inherits dark-cockpit's 讲; add-page --mode 读 overrides it
            p2_svg = proj / "slides" / "p02.svg"
            p2_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">'
                '<rect x="0" y="0" width="1920" height="1080" fill="#0C0D11"/></svg>\n',
                encoding="utf-8",
            )
            self.assertEqual(_run_board("add-page", str(proj), "--page", "p02", "--title", "Page 2").returncode, 0)
            res_p2_13 = _run_board("slot", "diagram", "--project", str(proj), "--page", "p02", "--spec", str(sub13_spec))
            self.assertNotEqual(res_p2_13.returncode, 0, "add-page without --mode must inherit dark-cockpit 讲 floor")

            p3_svg = proj / "slides" / "p03.svg"
            p3_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">'
                '<rect x="0" y="0" width="1920" height="1080" fill="#0C0D11"/></svg>\n',
                encoding="utf-8",
            )
            self.assertEqual(_run_board("add-page", str(proj), "--page", "p03", "--title", "Page 3", "--mode", "读").returncode, 0)
            res_p3_13 = _run_board("slot", "diagram", "--project", str(proj), "--page", "p03", "--spec", str(sub13_spec))
            self.assertEqual(res_p3_13.returncode, 0, res_p3_13.stdout + res_p3_13.stderr)
            self.assertEqual(json.loads(res_p3_13.stdout)["mode"], "读")

            # 2) Switching theme back to editorial-wireframe updates slot density default to 读 cleanly
            self.assertEqual(_run_board("theme", "apply", str(proj), "--theme-id", "editorial-wireframe").returncode, 0)
            res_p1_after_wire = _run_board("slot", "diagram", "--project", str(proj), "--page", "p01", "--spec", str(sub13_spec))
            self.assertEqual(res_p1_after_wire.returncode, 0, res_p1_after_wire.stdout + res_p1_after_wire.stderr)
            self.assertEqual(json.loads(res_p1_after_wire.stdout)["mode"], "读")

            # 3) Instant Reskin from editorial-wireframe (读) -> dark-cockpit (讲) dynamically adopts 讲 on mirrored slot
            res_reskin_fail = _run_board("theme", "apply", str(proj), "--theme-id", "dark-cockpit")
            self.assertNotEqual(
                res_reskin_fail.returncode,
                0,
                "Instant Reskin to dark-cockpit must adopt --density-default: 讲 for mirrored slot (rejecting 13px subSize)",
            )
            self.assertEqual(json.loads(res_reskin_fail.stdout)["code"], "LAYOUT_ASPECT_MISMATCH")

            # Passing explicit --mode 读 pins that slot's mirror to 读 so Instant Reskin to dark-cockpit succeeds
            res_p1_explicit = _run_board("slot", "diagram", "--project", str(proj), "--page", "p01", "--mode", "读", "--spec", str(sub13_spec))
            self.assertEqual(res_p1_explicit.returncode, 0, res_p1_explicit.stdout + res_p1_explicit.stderr)
            mirror_explicit = json.loads((proj / "_internal" / "slots" / "p01" / "dens_diag.json").read_text(encoding="utf-8"))
            self.assertEqual(mirror_explicit["mode"], "读")
            res_reskin_ok = _run_board("theme", "apply", str(proj), "--theme-id", "dark-cockpit")
            self.assertEqual(res_reskin_ok.returncode, 0, res_reskin_ok.stdout + res_reskin_ok.stderr)


if __name__ == "__main__":
    unittest.main()
