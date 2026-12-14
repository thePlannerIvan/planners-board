"""Seam 2 tests: Workbench HTML builder, review_surface contract, dual-host parity, and Playwright Chromium UI."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from PIL import Image

SKILL_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

BOARD_CLI = SCRIPTS_DIR / "board.py"
REPO_ROOT = SKILL_ROOT.parents[1]
REVIEW_CORE_DIR = REPO_ROOT / "00-system" / "planners-review-core"


def _run_cli(*args, cwd=None):
    return subprocess.run(
        [sys.executable, str(BOARD_CLI), *args],
        capture_output=True,
        text=True,
        cwd=cwd,
    )


def _create_two_page_project(root):
    proj = Path(root) / "board-proj"
    pages_json = Path(root) / "pages.json"
    pages_json.write_text(
        json.dumps(
            {
                "project": "Commercial Board",
                "pages": [
                    {"title": "Alpha Slide", "content": "Alpha core claim."},
                    {"title": "Omega Slide", "content": "Omega core claim."},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    res = _run_cli("init", str(proj), "--source", str(pages_json))
    assert res.returncode == 0, res.stdout + res.stderr

    # Apply built-in Surface Grammar template pack so template/layout gallery has real packs
    res_tpl = _run_cli("theme", "apply", str(proj), "--theme-id", "editorial-wireframe")
    assert res_tpl.returncode == 0, res_tpl.stdout + res_tpl.stderr

    # Add rich SVG elements (card rect, heading, multiline tspan, image) to p01 and p02
    img_path = proj / "_internal" / "source" / "assets" / "hero.png"
    img_path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 20), (0x20, 0x80, 0x40)).save(img_path)

    for key, label in (("p01", "Alpha Headline"), ("p02", "Omega Headline")):
        (proj / "slides" / f"{key}.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">'
            '<rect id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
            '<rect id="card" x="700" y="100" width="320" height="160" fill="#E2E8F0"/>'
            f'<text id="heading" x="120" y="180" font-size="48" font-family="PingFang SC" fill="#0F172A">{label}</text>'
            '<text id="multi" x="120" y="300" font-size="32" font-family="PingFang SC" fill="#334155">'
            '<tspan x="120" dy="0">Line one</tspan><tspan x="120" dy="40">Line two</tspan>'
            "</text>"
            '<image id="hero-img" href="../_internal/source/assets/hero.png" x="120" y="420" width="400" height="200" preserveAspectRatio="xMidYMid meet"/>'
            '<text id="page_num" data-role="chrome" x="1840" y="1040" text-anchor="end" font-size="16" font-family="PingFang SC" fill="#9CA3AF">01 / 02</text>'
            "</svg>\n",
            encoding="utf-8",
        )
    res_commit = _run_cli("commit", "--root", str(proj))
    assert res_commit.returncode == 0, res_commit.stdout + res_commit.stderr
    return proj


class ReviewSurfaceContractTests(unittest.TestCase):
    def test_board_review_surface_only_contract_and_bridge_hygiene(self):
        import review_surface
        from lib.planners_modules import resolve_module

        sys.path.insert(0, str(resolve_module("planners-review-core") / "scripts" / "lib"))
        import review_host

        with tempfile.TemporaryDirectory() as raw:
            proj = _create_two_page_project(raw)

            res = _run_cli("review", str(proj), "--surface-only")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertTrue(out["ok"])
            self.assertEqual(out["status"], "surface_ready")
            self.assertFalse(out["host_started"])
            self.assertEqual(out["command_backend"], "planners-board/1")
            self.assertNotIn("feedback_path", out)

            surface_path = Path(out["surface"])
            self.assertTrue(surface_path.is_file())
            self.assertIsNone(review_host.host_alive(surface_path))
            self.assertFalse((proj / "_internal" / "05_review" / review_host.HOST_STATE_NAME).exists())

            doc = json.loads(surface_path.read_text(encoding="utf-8"))
            self.assertEqual(doc["contract_version"], "review-surface/2.0.0")
            self.assertEqual(doc["id"], "planners-board/visual")
            self.assertEqual(doc["command_backend"], "planners-board/1")
            self.assertEqual(set(doc["capabilities"]), {"asset-upload", "draft", "command"})
            self.assertEqual(doc["entry"], "02_visual_review.html")
            self.assertNotIn("feedback", doc)
            self.assertEqual(doc["draft"], "draft.json")
            self.assertEqual(doc["watch"], ["snapshot.json", "../store/head.json", "../store/session_lease.json"])
            wake_text = doc["wake"]["text"]
            self.assertIn("planners-board", wake_text)
            self.assertIn("{unit}", wake_text)
            for directive in ("读取持久任务", "只修改任务范围", "必须", "不得", "版式按参考处理"):
                self.assertNotIn(directive, wake_text)
            self.assertTrue((surface_path.parent / "../store/head.json").resolve().is_file())
            self.assertTrue(review_surface.validate_surface(proj))

            html_path = proj / "02_visual_review.html"
            html = html_path.read_text(encoding="utf-8")
            self.assertEqual(html.count("{{REVIEW_BRIDGE}}"), 1)
            self.assertRegex(html, r"(?m)^\s*\{\{REVIEW_BRIDGE\}\}\s*$")
            for dead_token in (
                "template-select",
                "templateDecisionSection",
                "svg-workbench/1",
                "stagedTemplate",
                "staged_template",
                "resetTemplateChoice",
                "previousFeedback",
                "feedback.json",
                "decision: 'pass'",
                "selected: p.selected",
            ):
                self.assertNotIn(dead_token, html, f"Dead token leaked into Workbench HTML: {dead_token}")
            self.assertIn("Planner's Board", html)

            # Embedded initial payload is lean: zero unused ledger/asset/path clutter
            data_match = re.search(r"const data=(\{.*?\});\nlet pageOrder=", html, re.S)
            self.assertIsNotNone(data_match, "Expected embedded const data={...} payload in HTML")
            embedded = json.loads(data_match.group(1))
            for dead_root_key in ("snapshot", "workbench_root", "canvas"):
                self.assertNotIn(dead_root_key, embedded, f"Unused root key in initial payload: {dead_root_key}")
            self.assertTrue(embedded["pages"])
            for page_item in embedded["pages"]:
                for dead_page_key in (
                    "human_text_ledger",
                    "human_asset_ledger",
                    "assets",
                    "svg_path",
                    "png_sha256",
                    "preview_pending",
                    "svg",
                ):
                    self.assertNotIn(dead_page_key, page_item, f"Unused page key in initial payload: {dead_page_key}")

            # Bridge is enhancement, not oxygen: render() runs before first await; no bare localStorage
            boot = html[html.index("(async function boot(){"):]
            self.assertLess(boot.index("render()"), boot.index("await"))
            for storage in ("localStorage", "sessionStorage"):
                stripped = re.sub(r"window\." + storage, "", html)
                self.assertIsNone(re.search(r"(^|[^.\w])" + storage + r"\s*[.\[]", stripped))

            # Validate using planners-review-core validate-surface.mjs directly
            validator = REVIEW_CORE_DIR / "scripts" / "validate-surface.mjs"
            val_proc = subprocess.run(
                [review_host.node_binary(), str(validator), str(surface_path), "--json"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(val_proc.returncode, 0, val_proc.stdout + val_proc.stderr)
            val_json = json.loads(val_proc.stdout)
            self.assertTrue(val_json["valid"], val_json)

    def test_no_template_factory_js_and_zero_collision_with_ppt_hell(self):
        assets_dir = SKILL_ROOT / "assets" / "workbench"
        self.assertFalse((assets_dir / "js" / "template").exists())
        review_cmd = REVIEW_CORE_DIR / "scripts" / "lib" / "review-command.mjs"
        with tempfile.TemporaryDirectory() as raw:
            proj = _create_two_page_project(raw)
            res = _run_cli("review", str(proj), "--surface-only")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            surface_file = Path(json.loads(res.stdout)["surface"])
            probe = """
            import { resolveBackendManifest, runBrowserCommand } from %s;
            const pb = resolveBackendManifest('planners-board/1');
            const note = resolveBackendManifest('planners-note/1');
            const retired = resolveBackendManifest('svg-workbench/1');
            if (!pb || !note || pb.backend_id === note.backend_id || retired !== null) process.exit(2);
            const st = await runBrowserCommand({
              dir: %s, projectRoot: %s, file: %s,
              data: JSON.parse(await (await import('node:fs/promises')).readFile(%s, 'utf8'))
            }, { op: 'state' });
            console.log(JSON.stringify({ pb: pb.backend_id, note: note.backend_id, retired, ok: st.ok, order: st.order }));
            """ % (
                json.dumps(review_cmd.as_uri()),
                json.dumps(str(proj.resolve())),
                json.dumps(str(proj.resolve())),
                json.dumps(str(surface_file.resolve())),
                json.dumps(str(surface_file.resolve())),
            )
            env = dict(os.environ)
            env["PLANNERS_REVIEW_SKILL_ROOTS"] = os.pathsep.join([
                str((REPO_ROOT / "03-design-delivery").resolve()),
                str((REPO_ROOT / "00-system").resolve()),
            ])
            proc = subprocess.run(["node", "--input-type=module", "-e", probe], capture_output=True, text=True, env=env)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["pb"], "planners-board/1")
            self.assertEqual(data["note"], "planners-note/1")
            self.assertIsNone(data["retired"])
            self.assertTrue(data["ok"])
            self.assertEqual(data["order"], ["p01", "p02"])

    def test_snapshot_freshness_invalidates_when_source_content_changes(self):
        with tempfile.TemporaryDirectory() as raw:
            proj = _create_two_page_project(raw)
            res = _run_cli("review", str(proj), "--surface-only")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            snap_path = proj / "_internal" / "05_review" / "snapshot.json"
            snap1 = json.loads(snap_path.read_text(encoding="utf-8"))

            # Re-running without changes reuses the existing snapshot
            res_cached = _run_cli("review", str(proj), "--surface-only")
            self.assertEqual(res_cached.returncode, 0, res_cached.stdout + res_cached.stderr)
            snap_cached = json.loads(snap_path.read_text(encoding="utf-8"))
            self.assertEqual(snap_cached["review_id"], snap1["review_id"])

            # Update project title in page_content.json without touching slide revisions/PNGs
            content_path = proj / "_internal" / "content" / "page_content.json"
            content = json.loads(content_path.read_text(encoding="utf-8"))
            content["project"] = "Updated Board Title"
            content_path.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            res2 = _run_cli("review", str(proj), "--surface-only")
            self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
            snap2 = json.loads(snap_path.read_text(encoding="utf-8"))
            self.assertNotEqual(snap2["review_id"], snap1["review_id"])
            self.assertNotEqual(snap2["source_sha256"], snap1["source_sha256"])
            self.assertIn("Updated Board Title", (proj / "02_visual_review.html").read_text(encoding="utf-8"))


def _browser_tests_enabled():
    return os.environ.get("BOARD_BROWSER_TESTS") == "1" or os.environ.get("PPT_BROWSER_TESTS") == "1"


@unittest.skipUnless(
    _browser_tests_enabled(),
    "set BOARD_BROWSER_TESTS=1 (or PPT_BROWSER_TESTS=1) to run Playwright Chromium Workbench tests",
)
class WorkbenchChromiumParityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = _create_two_page_project(self.tmp.name)
        from board_store import commit, get_page
        import review_surface
        from lib.planners_modules import resolve_module

        sys.path.insert(0, str(resolve_module("planners-review-core") / "scripts" / "lib"))
        import review_host

        self.commit = commit
        self.get_page = get_page
        self.review_surface = review_surface
        self.review_host = review_host

        from playwright.sync_api import sync_playwright
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch(headless=True)
        self.hosts = []
        self.errors = []

    def tearDown(self):
        for host in self.hosts:
            try:
                self.review_host.stop_host(host)
            except Exception:
                pass
        try:
            self.browser.close()
        finally:
            self.playwright.stop()
        for _ in range(30):
            try:
                self.tmp.cleanup()
                return
            except OSError:
                time.sleep(0.1)
        self.tmp.cleanup()

    def _open_dsh_mock_page(self):
        self.calls = []
        self.wakes = []
        self.asset_reads = []
        self.server_draft = None
        context = self.browser.new_context(viewport={"width": 1440, "height": 950})

        def backend(_source, body):
            self.calls.append(body)
            return self.commit(self.proj, body, browser=True)

        def handle_upload(_source, payload):
            rel = payload["rel"]
            raw = bytes(payload["bytes"])
            dest = (self.proj / rel).resolve()
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
            sha = hashlib.sha256(raw).hexdigest()
            return {"ok": True, "path": rel, "sha256": sha}

        def read_file_bytes(_source, rel):
            self.asset_reads.append(rel)
            path = (self.proj / rel).resolve()
            return list(path.read_bytes()) if path.is_file() else []

        def save_draft(_source, body):
            self.server_draft = body
            return {"ok": True}

        context.expose_binding("__storeCommand", backend)
        context.expose_binding("__wake", lambda _src, body: self.wakes.append(body) or {"verified": {"state": "queued"}})
        context.expose_binding("__draft", save_draft)
        context.expose_binding("__readDraft", lambda _src: json.dumps(self.server_draft or {}))
        context.expose_binding("__upload", handle_upload)
        context.expose_binding("__readFileBytes", read_file_bytes)
        context.add_init_script("""
          window.__changedCallbacks = [];
          window.ReviewBridge = { connect: async () => ({
            transport: 'postMessage',
            capabilities: ['command', 'draft', 'asset-upload'],
            command: body => window.__storeCommand(body),
            upload: async (file, rel) => {
              const buf = new Uint8Array(await file.arrayBuffer());
              return await window.__upload({ rel, bytes: Array.from(buf) });
            },
            read: async rel => ({ bytes: await window.__readFileBytes(rel) }),
            asset: async rel => {
              const bytes = await window.__readFileBytes(rel);
              if (!bytes || !bytes.length) {
                return 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="192" height="108"><rect width="192" height="108" fill="white"/></svg>');
              }
              const mime = /\\.jpe?g$/i.test(rel) ? 'image/jpeg' : /\\.webp$/i.test(rel) ? 'image/webp' : 'image/png';
              return URL.createObjectURL(new Blob([new Uint8Array(bytes)], { type: mime }));
            },
            draft: body => window.__draft(body),
            readText: async () => window.__readDraft(),
            wake: async body => { const res = await window.__wake(body); return res; },
            on: (event, fn) => window.__changedCallbacks.push(fn)
          }) };
        """)
        self.review_surface.generate(self.proj)
        page = context.new_page()
        page.set_default_timeout(7000)
        page.on("pageerror", lambda err: self.errors.append(str(err)))
        page.goto((self.proj / "02_visual_review.html").as_uri())
        page.wait_for_function("typeof canCommand!=='undefined'&&canCommand&&recoveryReady&&workbenchReady")
        page.wait_for_function("document.querySelector('#svgStageWrap svg')!==null")
        return context, page

    def test_real_local_host_direct_manipulation_guards_and_unlocked_relayout(self):
        # Generate workbench + surface and start real planners-review-core local HTTP host
        res = _run_cli("review", str(self.proj), "--surface-only")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        surface_file = Path(json.loads(res.stdout)["surface"])

        old_py = os.environ.get("PLANNERS_REVIEW_PYTHON")
        old_roots = os.environ.get("PLANNERS_REVIEW_SKILL_ROOTS")
        os.environ["PLANNERS_REVIEW_PYTHON"] = sys.executable
        os.environ["PLANNERS_REVIEW_SKILL_ROOTS"] = str((REPO_ROOT / "03-design-delivery").resolve())
        try:
            host = self.review_host.start_host(surface_file)
            self.hosts.append(host)
        finally:
            if old_py is None:
                os.environ.pop("PLANNERS_REVIEW_PYTHON", None)
            else:
                os.environ["PLANNERS_REVIEW_PYTHON"] = old_py
            if old_roots is None:
                os.environ.pop("PLANNERS_REVIEW_SKILL_ROOTS", None)
            else:
                os.environ["PLANNERS_REVIEW_SKILL_ROOTS"] = old_roots

        context = self.browser.new_context(viewport={"width": 1440, "height": 950})
        page = context.new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda err: self.errors.append(str(err)))
        try:
            page.goto(host["url"])
            page.wait_for_function("typeof canCommand!=='undefined'&&canCommand&&recoveryReady&&workbenchReady")
            page.wait_for_function("document.querySelector('#svgStageWrap svg')!==null")

            # 1) Marquee multi-select + Shift+Click + Drag with snap + Alt bypass + Arrow nudge + Undo/Redo
            svg_box = page.locator("#svgStageWrap svg").bounding_box()
            t_heading = page.locator('#svgStageWrap text[data-orig-id="heading"]').bounding_box()
            t_multi = page.locator('#svgStageWrap text[data-orig-id="multi"]').bounding_box()
            page.mouse.move(svg_box["x"] + 8, t_heading["y"] - 12)
            page.mouse.down()
            page.mouse.move(max(t_heading["x"] + t_heading["width"], t_multi["x"] + t_multi["width"]) + 20, t_multi["y"] + t_multi["height"] + 12, steps=5)
            self.assertTrue(page.locator("#marqueeBox").is_visible())
            page.mouse.up()
            selected_ids = page.evaluate("() => selectedReviewIds")
            self.assertEqual(set(selected_ids), {"heading", "multi"})
            self.assertTrue(page.locator("#microEditBar.contextual-active").is_visible())
            self.assertEqual(page.locator("#multiSelectBadge").inner_text(), "已选 2 项")

            # Drag card rect to snap to center guide then Alt bypass
            card = page.locator('#svgStageWrap rect[data-orig-id="card"]')
            cbox = card.bounding_box()
            cx = svg_box["x"] + svg_box["width"] / 2
            page.mouse.click(cbox["x"] + cbox["width"] / 2, cbox["y"] + cbox["height"] / 2)
            cbox = card.bounding_box()
            x0, y0 = cbox["x"] + cbox["width"] / 2, cbox["y"] + cbox["height"] / 2
            page.mouse.move(x0, y0)
            page.mouse.down()
            page.mouse.move(cx + 2, y0, steps=4)
            self.assertTrue(page.locator("#snapX").is_visible())
            page.keyboard.down("Alt")
            page.mouse.move(cx + 4, y0)
            self.assertFalse(page.locator("#snapX").is_visible())
            page.mouse.up()
            page.keyboard.up("Alt")

            # Arrow nudge + single undo
            dx_before = page.evaluate("() => state.p01.svg_edits.find(r => r.review_id === 'card').dx")
            page.keyboard.press("ArrowRight")
            page.keyboard.press("ArrowRight")
            self.assertEqual(page.evaluate("() => state.p01.svg_edits.find(r => r.review_id === 'card').dx"), dx_before + 2)
            mod = "Meta" if sys.platform == "darwin" else "Control"
            page.keyboard.press(f"{mod}+z")
            self.assertEqual(page.evaluate("() => state.p01.svg_edits.find(r => r.review_id === 'card').dx"), dx_before)
            page.keyboard.press(f"{mod}+Shift+z")
            self.assertEqual(page.evaluate("() => state.p01.svg_edits.find(r => r.review_id === 'card').dx"), dx_before + 2)
            self.assertTrue(page.evaluate("() => flushWorkbench()"))

            # 2) Double-click inline text edit auto-save -> updates human_text_ledger
            page.locator('#svgStageWrap text[data-orig-id="heading"]').dblclick()
            page.locator("#inlineCanvasEditor").fill("Confirmed Browser Title")
            page.locator("#inlineCanvasEditor").press("Enter")
            page.wait_for_function("() => state.p01.saved_edits.some(e => e.text === 'Confirmed Browser Title')")
            p01 = self.get_page(self.proj, "p01")
            self.assertEqual(p01["human_text_ledger"]["edits"]["heading"]["text"], "Confirmed Browser Title")

            # Multiline tspan edit
            page.locator('#svgStageWrap text[data-orig-id="multi"] tspan').first.dblclick()
            ed = page.locator("#inlineCanvasEditor")
            ed.fill("Line A\nLine B\nLine C")
            ed.press("Enter")
            self.assertTrue(page.evaluate("() => flushWorkbench()"))
            saved_tree = ET.fromstring(self.get_page(self.proj, "p01")["svg"])
            multi_el = next(n for n in saved_tree.iter() if n.get("id") == "multi")
            self.assertEqual([c.text for c in multi_el if c.tag.endswith("tspan")], ["Line A", "Line B", "Line C"])

            # 3) Corner image resize + meet/slice toggle + swap local image -> Asset Guard ledger updated
            img_loc = page.locator('#svgStageWrap image[data-orig-id="hero-img"]')
            img_loc.click()
            self.assertEqual(page.locator("#elHighlightBox .el-resize-handle:visible").count(), 4)
            page.locator("#imgFitToggleBtn").click()
            self.assertEqual(img_loc.get_attribute("preserveAspectRatio"), "xMidYMid slice")

            se_box = page.locator('#elHighlightBox .el-resize-handle[data-corner="se"]').bounding_box()
            page.mouse.move(se_box["x"] + se_box["width"] / 2, se_box["y"] + se_box["height"] / 2)
            page.mouse.down()
            page.mouse.move(se_box["x"] + se_box["width"] / 2 + 60, se_box["y"] + se_box["height"] / 2 + 10, steps=4)
            page.mouse.up()
            new_w = float(img_loc.get_attribute("width"))
            new_h = float(img_loc.get_attribute("height"))
            self.assertGreater(new_w, 400)
            self.assertAlmostEqual(new_w / new_h, 2.0, delta=0.05)

            swap_png = Path(self.tmp.name) / "swapped.png"
            Image.new("RGB", (60, 30), (0x10, 0x20, 0xE0)).save(swap_png)
            swap_sha = hashlib.sha256(swap_png.read_bytes()).hexdigest()
            page.locator("#canvasImageFile").set_input_files(str(swap_png))
            page.wait_for_function("() => state.p01.svg_edits.some(e => e.review_id === 'hero-img' && e.asset_rel)")
            self.assertTrue(page.evaluate("() => flushWorkbench()"))

            p01_after_img = self.get_page(self.proj, "p01")
            self.assertEqual(p01_after_img["human_asset_ledger"]["hero-img"]["source_sha256"], swap_sha)

            # 4) Find & replace across page (and undo replace batch)
            page.locator("#findToggle").click()
            page.locator("#findQuery").fill("Confirmed Browser Title")
            page.locator("#replaceValue").fill("Verified Board Title")
            page.locator("#replaceOne").click()
            page.wait_for_function("() => !replaceBusy && state.p01.save_status === 'clean' && document.querySelector('#svgStageWrap text[data-orig-id=\"heading\"]').textContent === 'Verified Board Title'")
            self.assertEqual(self.get_page(self.proj, "p01")["human_text_ledger"]["edits"]["heading"]["text"], "Verified Board Title")

            # Undo replace batch, then re-apply replace
            page.locator("#undoReplace").click()
            page.wait_for_function("() => !replaceBusy && state.p01.save_status === 'clean' && document.querySelector('#svgStageWrap text[data-orig-id=\"heading\"]').textContent === 'Confirmed Browser Title'")
            self.assertEqual(self.get_page(self.proj, "p01")["human_text_ledger"]["edits"]["heading"]["text"], "Confirmed Browser Title")
            page.locator("#replaceOne").click()
            page.wait_for_function("() => !replaceBusy && state.p01.save_status === 'clean' && document.querySelector('#svgStageWrap text[data-orig-id=\"heading\"]').textContent === 'Verified Board Title'")
            self.assertEqual(self.get_page(self.proj, "p01")["human_text_ledger"]["edits"]["heading"]["text"], "Verified Board Title")

            # 5) Pure drag/geometry edits NEVER lock coordinates against model relayout!
            # Model relayouts slides/p01.svg moving card, heading, multi, and hero-img to new coordinates,
            # while keeping human-edited text & swapped image -> commit_working SUCCEEDS!
            working_p01 = self.proj / "slides" / "p01.svg"
            working_text = working_p01.read_text(encoding="utf-8")
            relayout_text = (
                working_text
                .replace('x="700" y="100"', 'x="920" y="240"')
                .replace('x="120" y="180"', 'x="200" y="140"')
                .replace('x="120" y="420"', 'x="200" y="500"')
            )
            working_p01.write_text(relayout_text, encoding="utf-8")
            relayout_res = _run_cli("commit", "--root", str(self.proj), "--page", "p01")
            self.assertEqual(relayout_res.returncode, 0, relayout_res.stdout + relayout_res.stderr)

            # Model silently altering human-edited text -> BLOCKED by Text Guard!
            working_p01.write_text(relayout_text.replace("Verified Board Title", "Tampered Title"), encoding="utf-8")
            tamper_res = _run_cli("commit", "--root", str(self.proj), "--page", "p01")
            self.assertNotEqual(tamper_res.returncode, 0)
            self.assertEqual(json.loads(tamper_res.stdout)["code"], "text_guard_violation")

            # Model overwriting browser-swapped image -> BLOCKED by Asset Guard!
            tamper_img = re.sub(r'(<image[^>]*id="hero-img"[^>]*href=")[^"]+(")', r'\1../_internal/source/assets/hero.png\2', relayout_text)
            working_p01.write_text(tamper_img, encoding="utf-8")
            asset_tamper_res = _run_cli("commit", "--root", str(self.proj), "--page", "p01")
            self.assertNotEqual(asset_tamper_res.returncode, 0)
            self.assertEqual(json.loads(asset_tamper_res.stdout)["code"], "asset_guard_violation")

            # CLI `board.py review <proj> --no-open` reuses the already-running local host
            reuse_res = _run_cli("review", str(self.proj), "--no-open")
            self.assertEqual(reuse_res.returncode, 0, reuse_res.stdout + reuse_res.stderr)
            reuse_out = json.loads(reuse_res.stdout)
            self.assertTrue(reuse_out["ok"])
            self.assertTrue(reuse_out["reused"])
            self.assertEqual(reuse_out["url"], host["url"])

            self.assertEqual(self.errors, [])
        finally:
            context.close()

    def test_dsh_bridge_annotations_history_restore_conflict_rebase_and_rail_reorder(self):
        context, page = self._open_dsh_mock_page()
        try:
            # Verify inline SVG brand mark & that explicit light mode overrides OS dark preference
            page.emulate_media(color_scheme="dark")
            page.evaluate("() => { document.body.removeAttribute('data-ds-dark-theme'); document.body.setAttribute('data-ds-light-theme', ''); }")
            self.assertEqual(page.locator("header svg.review-brand-mark").count(), 1)
            self.assertFalse(page.evaluate("() => document.body.hasAttribute('data-ds-dark-theme')"))
            self.assertEqual(page.evaluate("() => getComputedStyle(document.body).backgroundColor"), "rgb(246, 246, 247)")
            page.evaluate("() => { document.body.removeAttribute('data-ds-light-theme'); document.body.setAttribute('data-ds-dark-theme', ''); }")
            self.assertTrue(page.evaluate("() => document.body.hasAttribute('data-ds-dark-theme')"))
            page.evaluate("() => { document.body.removeAttribute('data-ds-dark-theme'); }")
            page.emulate_media(color_scheme="light")

            # 1) Sticky Annotation mode (M / Esc), pin editing, allow_rewrite, and feedback task dispatch
            page.keyboard.press("m")
            self.assertTrue(page.evaluate("() => marking"))
            svg_box = page.locator("#svgStageWrap svg").bounding_box()
            h_box = page.locator('#svgStageWrap text[data-orig-id="heading"]').bounding_box()
            page.mouse.move(h_box["x"] - 8, h_box["y"] - 8)
            page.mouse.down()
            page.mouse.move(h_box["x"] + h_box["width"] + 8, h_box["y"] + h_box["height"] + 8, steps=4)
            page.mouse.up()
            page.wait_for_selector("#regionDialog:not([hidden])")
            self.assertEqual(page.locator("#regionHitInfo .region-hit-chip").count(), 0)
            self.assertIn("Alpha Head", page.locator("#regionHitInfo .region-hit-summary").inner_text())
            self.assertFalse(page.locator("#regionHitInfo .region-hit-details").is_visible())
            page.locator("#regionHitInfo .region-hit-toggle").click()
            self.assertTrue(page.locator("#regionHitInfo .region-hit-details").is_visible())
            self.assertEqual(page.locator("#regionRewriteText").inner_text(), "允许模型改写上述 1 处文字")
            self.assertTrue(page.locator("#regionRewriteLabel").is_visible())
            page.locator("#regionNote").fill("Shorten heading")
            page.locator("#allowRewrite").check()
            page.locator("#regionSaveBtn").click()
            self.assertTrue(page.evaluate("() => marking"))  # sticky mode stays active until Esc/V
            page.keyboard.press("Escape")
            self.assertFalse(page.evaluate("() => marking"))

            # Edit existing numbered pin badge, and test deleting a second pin via #regionDeleteBtn
            page.locator("#regionOverlay .canvas-region-badge").first.click()
            page.wait_for_selector("#regionDialog:not([hidden])")
            page.locator("#regionNote").fill("Shorten heading cleanly")
            page.locator("#regionSaveBtn").click()
            self.assertIn("Shorten heading cleanly", page.locator("#regions").inner_text())

            page.keyboard.press("m")
            c_box = page.locator('#svgStageWrap rect[data-orig-id="card"]').bounding_box()
            page.mouse.move(c_box["x"] + 5, c_box["y"] + 5)
            page.mouse.down()
            page.mouse.move(c_box["x"] + 80, c_box["y"] + 60, steps=4)
            page.mouse.up()
            page.wait_for_selector("#regionDialog:not([hidden])")
            page.locator("#regionNote").fill("Temporary pin to delete")
            page.locator("#regionSaveBtn").click()
            self.assertEqual(page.locator("#regionOverlay .canvas-region-badge").count(), 2)
            page.locator("#regionOverlay .canvas-region-badge").nth(1).click()
            page.wait_for_selector("#regionDeleteBtn:not([hidden])")
            page.locator("#regionDeleteBtn").click()
            self.assertEqual(page.locator("#regionOverlay .canvas-region-badge").count(), 1)
            page.keyboard.press("Escape")

            # Also verify element-selection comment (#commentElBtn) emits unified element_id
            page.locator('#svgStageWrap rect[data-orig-id="card"]').click()
            page.wait_for_selector("#microEditBar.contextual-active")
            page.locator("#commentElBtn").click()
            page.wait_for_selector("#regionDialog:not([hidden])")
            page.locator("#regionNote").fill("Adjust card contrast")
            page.locator("#regionSaveBtn").click()

            # Submit page feedback task -> durable task + clean structured wake
            page.locator("#pageDispatch").click()
            page.wait_for_function("() => !dispatchBusy && state.p01.task !== null && Object.keys(feedbackTasks).length > 0")
            fb_call = [c for c in self.calls if c.get("op") == "feedback"][-1]
            self.assertIs(fb_call.get("freeze_text"), False)
            self.assertIs(fb_call["pages"]["p01"].get("freeze_text"), False)
            self.assertEqual(fb_call["pages"]["p01"]["rewrite_elements"], ["heading"])
            self.assertEqual(fb_call["pages"]["p01"]["annotations"][0]["targets"][0]["element_id"], "heading")
            self.assertNotIn("review_id", fb_call["pages"]["p01"]["annotations"][0]["targets"][0])
            self.assertEqual(fb_call["pages"]["p01"]["annotations"][1]["targets"][0]["element_id"], "card")
            self.assertNotIn("review_id", fb_call["pages"]["p01"]["annotations"][1]["targets"][0])
            self.assertTrue(self.wakes)
            task_wake = self.wakes[-1]
            self.assertEqual(task_wake["event"], "task")
            self.assertEqual(task_wake["unit"], "p01")
            self.assertEqual(task_wake["scope"], "page")
            self.assertEqual(task_wake["pages"], ["p01"])
            self.assertTrue(str(task_wake["task_id"]).startswith("task_"))
            for directive in ("读取持久任务", "只修改任务范围", "版式按参考处理", "必须", "不得"):
                self.assertNotIn(directive, task_wake["text"])

            # 2) Theme + Golden Layout live vector galleries & layout staging under DSH postMessage bridge
            page.locator("#deckTemplateBtn").click()
            page.wait_for_selector("#templateGalleryDialog[open]")
            self.assertEqual(page.locator("#templateGalleryGrid .gallery-card .thumb svg.gallery-live-svg").count(), 3)
            page.locator("#templateGalleryDialog .gallery-head .review-icon-button").click()
            page.locator("#pageLayoutBtn").click()
            page.wait_for_selector("#layoutGalleryPanel:not([hidden])")
            self.assertEqual(page.locator("#layoutGalleryGrid .gallery-card .thumb svg.gallery-live-svg").count(), 6)
            page.locator("#layoutGalleryGrid .gallery-card").first.click()
            self.assertTrue(page.evaluate("() => Boolean(state.p01.layout_staged)"))
            page.locator("#layoutGalleryPanel .gallery-head .review-icon-button").click()
            self.assertEqual([r for r in self.asset_reads if re.search(r"\.jpe?g$|template_gallery", str(r), re.I)], [])

            # Pure Golden Layout change (empty feedback, zero annotations, zero rewrite_elements) emits explicit freeze_text=true
            fb_before_layout = len([c for c in self.calls if c.get("op") == "feedback"])
            page.locator("#pageDispatch").click()
            page.wait_for_function("() => !dispatchBusy && state.p01.layout_staged === null && Boolean(state.p01.layout_requested)")
            fb_after_layout = [c for c in self.calls if c.get("op") == "feedback"]
            self.assertEqual(len(fb_after_layout), fb_before_layout + 1)
            layout_fb_call = fb_after_layout[-1]
            self.assertIs(layout_fb_call.get("freeze_text"), True, layout_fb_call)
            self.assertIs(layout_fb_call["pages"]["p01"].get("freeze_text"), True, layout_fb_call)
            self.assertTrue(layout_fb_call["pages"]["p01"].get("layout_id"), layout_fb_call)

            # Mixed deck task: p01 pure layout-only (freeze_text=true) + p02 text feedback (freeze_text=false)
            page.locator("#pageLayoutBtn").click()
            page.wait_for_selector("#layoutGalleryPanel:not([hidden])")
            page.locator("#layoutGalleryGrid .gallery-card").nth(1).click()
            page.locator("#layoutGalleryPanel .gallery-head .review-icon-button").click()
            page.locator('#rail button[data-key="p02"]').click()
            page.locator("#feedback").fill("Rewrite p02 bullets")
            page.locator("#deckDispatch").click()
            page.wait_for_selector("#submitDialog[open]")
            fb_before_deck = len([c for c in self.calls if c.get("op") == "feedback"])
            page.locator("#submitBatchBtn").click()
            page.wait_for_function("() => !dispatchBusy && !document.querySelector('#submitDialog').open")
            fb_after_deck = [c for c in self.calls if c.get("op") == "feedback"]
            self.assertEqual(len(fb_after_deck), fb_before_deck + 1)
            deck_fb_call = fb_after_deck[-1]
            self.assertIs(deck_fb_call.get("freeze_text"), False, deck_fb_call)
            self.assertIs(deck_fb_call["pages"]["p01"].get("freeze_text"), True, deck_fb_call)
            self.assertIs(deck_fb_call["pages"]["p02"].get("freeze_text"), False, deck_fb_call)
            page.locator('#rail button[data-key="p01"]').click()

            # 3) Version history readable labels, readonly preview, and restore
            rev1 = self.get_page(self.proj, "p01")["revision"]
            page.locator('#svgStageWrap text[data-orig-id="heading"]').dblclick()
            page.locator("#inlineCanvasEditor").fill("Temporary Edit")
            page.locator("#inlineCanvasEditor").press("Enter")
            self.assertTrue(page.evaluate("() => flushWorkbench()"))
            rev2 = self.get_page(self.proj, "p01")["revision"]
            self.assertNotEqual(rev1, rev2)

            page.locator("#versionMenu summary").click()
            opts = page.locator("#historyRevision option").all_inner_texts()
            self.assertEqual(opts[0], "当前版本")
            self.assertRegex(opts[1], r"^\d{2}/\d{2} \d{2}:\d{2} · ")
            page.locator("#historyRevision").select_option(rev1)
            page.wait_for_selector("#historyReadonlyBanner:not([hidden])")
            page.locator("#restoreRevision").click()
            page.locator("#restoreDialog").get_by_text("恢复", exact=True).click()
            page.wait_for_function("() => document.querySelector('#message').textContent.includes('已恢复历史版本')")
            self.assertEqual(
                next(n.text for n in ET.fromstring(self.get_page(self.proj, "p01")["svg"]).iter() if n.get("id") == "heading"),
                "Alpha Headline",
            )

            # 4) Conflict rebase preserves unsent browser text edit
            page.locator('#svgStageWrap text[data-orig-id="heading"]').dblclick()
            page.locator("#inlineCanvasEditor").fill("Unsent Conflict Text")
            page.evaluate("() => clearTimeout(saveTimer)")
            cur_rev = self.get_page(self.proj, "p01")["revision"]
            self.commit(
                self.proj,
                {
                    "op": "save",
                    "operation_id": "op_concurrent_tab",
                    "page_key": "p01",
                    "base_revision": cur_rev,
                    "author": "human",
                    "edits": [{"element_id": "multi", "kind": "text", "value": "Concurrent Peer Edit"}],
                },
                browser=True,
            )
            self.assertFalse(page.evaluate("() => flushWorkbench()"))
            self.assertEqual(page.evaluate("() => state.p01.save_status"), "conflict")
            page.locator("#retrySave").click()
            page.wait_for_function("() => state.p01.save_status === 'clean'")
            rebased_tree = ET.fromstring(self.get_page(self.proj, "p01")["svg"])
            self.assertEqual(next(n.text for n in rebased_tree.iter() if n.get("id") == "heading"), "Unsent Conflict Text")
            self.assertEqual(next(n.text for n in rebased_tree.iter() if n.get("id") == "multi"), "Concurrent Peer Edit")

            # 5) Page rail drag reorder persists to store
            p1_btn = page.locator('#rail button[data-key="p01"]').bounding_box()
            p2_btn = page.locator('#rail button[data-key="p02"]').bounding_box()
            page.mouse.move(p1_btn["x"] + p1_btn["width"] / 2, p1_btn["y"] + p1_btn["height"] / 2)
            page.mouse.down()
            page.mouse.move(p2_btn["x"] + p2_btn["width"] / 2, p2_btn["y"] + p2_btn["height"] * 0.85, steps=5)
            page.mouse.up()
            self.assertTrue(page.evaluate("() => flushWorkbench()"))
            self.assertEqual(self.commit(self.proj, {"op": "state"})["order"], ["p02", "p01"])

            # 6) Export snapshot emits clean structured wake payload free of imperative directives
            wakes_before_export = len(self.wakes)
            page.locator("#exportOutput").click()
            page.wait_for_selector("#exportDialog[open]")
            self.assertGreater(len(self.wakes), wakes_before_export)
            export_wake = self.wakes[-1]
            self.assertEqual(export_wake["event"], "export")
            self.assertEqual(export_wake["unit"], "export")
            self.assertTrue(str(export_wake["snapshot_id"]).startswith("snap_"))
            self.assertTrue(Path(export_wake["snapshot_path"]).is_file())
            self.assertEqual(export_wake["pages"], ["p02", "p01"])
            for directive in ("必须核验", "不得新建", "无需页面批准", "执行 "):
                self.assertNotIn(directive, export_wake["text"])
            page.locator("#exportDialog").get_by_text("返回", exact=True).click()
            self.assertEqual(self.errors, [])
        finally:
            context.close()

    def _start_local_host_for(self, proj):
        res = _run_cli("review", str(proj), "--surface-only")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        surface_file = Path(json.loads(res.stdout)["surface"])
        old_py = os.environ.get("PLANNERS_REVIEW_PYTHON")
        old_roots = os.environ.get("PLANNERS_REVIEW_SKILL_ROOTS")
        os.environ["PLANNERS_REVIEW_PYTHON"] = sys.executable
        os.environ["PLANNERS_REVIEW_SKILL_ROOTS"] = str((REPO_ROOT / "03-design-delivery").resolve())
        try:
            host = self.review_host.start_host(surface_file)
            self.hosts.append(host)
            return host
        finally:
            if old_py is None:
                os.environ.pop("PLANNERS_REVIEW_PYTHON", None)
            else:
                os.environ["PLANNERS_REVIEW_PYTHON"] = old_py
            if old_roots is None:
                os.environ.pop("PLANNERS_REVIEW_SKILL_ROOTS", None)
            else:
                os.environ["PLANNERS_REVIEW_SKILL_ROOTS"] = old_roots

    def test_instant_reskin_zero_llm_dirty_slot_protection_and_antigravity_wait_wakeup(self):
        # Add a real anchored diagram slot with hub ellipse + leaf rect into p01 (2-axis contract)
        spec_file = Path(self.tmp.name) / "slot_arch.json"
        spec_file.write_text(
            json.dumps(
                {
                    "slot_id": "browser_arch",
                    "engine": "diagram",
                    "mode": "anchored",
                    "nodes": [
                        {"id": "hub_core", "role": "hub", "shape": "ellipse", "cx": 960, "cy": 540, "w": 420, "h": 110, "label": "Hub Core"},
                        {"id": "leaf", "role": "node", "shape": "rect", "cx": 960, "cy": 820, "w": 360, "h": 96, "label": "Leaf Node"},
                    ],
                    "edges": [{"from": "hub_core", "to": "leaf", "label": "Link"}],
                }
            ),
            encoding="utf-8",
        )
        slot_res = _run_cli("slot", "diagram", "--project", str(self.proj), "--spec", str(spec_file), "--page", "p01")
        self.assertEqual(slot_res.returncode, 0, slot_res.stdout + slot_res.stderr)
        self.assertEqual(_run_cli("commit", "--root", str(self.proj), "--page", "p01").returncode, 0)

        host = self._start_local_host_for(self.proj)
        context = self.browser.new_context(viewport={"width": 1440, "height": 950})
        page = context.new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda err: self.errors.append(str(err)))
        requested_urls = []
        page.on("request", lambda req: requested_urls.append(req.url))
        wait_proc = None
        try:
            page.goto(host["url"])
            page.wait_for_function("typeof canCommand!=='undefined'&&canCommand&&recoveryReady&&workbenchReady")
            page.wait_for_function("document.querySelector('#svgStageWrap svg')!==null")

            # Initially offline in local HTTP host
            self.assertIn("离线", page.locator("#leaseState").inner_text())

            # Mount background board.py wait and verify #leaseState updates passively via watch/poll
            wait_proc = subprocess.Popen(
                [sys.executable, str(BOARD_CLI), "wait", str(self.proj), "--session", "sess_browser_1234", "--timeout", "12000", "--poll", "40"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            page.wait_for_function("() => document.querySelector('#leaseState').textContent.includes('sess_bro')")

            # Open Golden Layout gallery -> renders 6 crisp live vector SVGs matching active editorial-wireframe tokens
            page.locator("#pageLayoutBtn").click()
            page.wait_for_selector("#layoutGalleryPanel:not([hidden])")
            layout_svgs_before = page.evaluate(
                """() => [...document.querySelectorAll('#layoutGalleryGrid .gallery-card .thumb svg.gallery-live-svg')].map(svg => ({
                    theme: svg.dataset.themeId || '',
                    layout: svg.dataset.layoutId || '',
                    bg: svg.querySelector('rect')?.getAttribute('fill') || '',
                    hasVar: svg.outerHTML.includes('var(--')
                }))"""
            )
            self.assertEqual(len(layout_svgs_before), 6)
            self.assertTrue(all(x["theme"] == "editorial-wireframe" for x in layout_svgs_before), layout_svgs_before)
            self.assertTrue(all(x["bg"].upper() == "#F7F7F5" for x in layout_svgs_before), layout_svgs_before)
            self.assertTrue(all(not x["hasVar"] for x in layout_svgs_before), layout_svgs_before)

            # Click Theme button -> zero dedicated audit button/banner; every Theme card renders crisp live vector SVG
            page.locator("#deckTemplateBtn").click()
            page.wait_for_selector("#templateGalleryDialog[open]")
            body_text = page.locator("body").inner_text()
            self.assertNotIn("换肤视觉兜底", body_text)
            theme_svgs = page.evaluate(
                """() => [...document.querySelectorAll('#templateGalleryGrid .gallery-card .thumb svg.gallery-live-svg')].map(svg => ({
                    theme: svg.dataset.themeId || '',
                    bg: (svg.querySelector('rect')?.getAttribute('fill') || '').toUpperCase(),
                    hasVar: svg.outerHTML.includes('var(--')
                }))"""
            )
            self.assertEqual(
                {x["theme"]: x["bg"] for x in theme_svgs},
                {"editorial-wireframe": "#F7F7F5", "soft-bento": "#F2F4F8", "dark-cockpit": "#0C0D11"},
            )
            self.assertTrue(all(not x["hasVar"] for x in theme_svgs))

            # Clicking soft-bento runs Instant Reskin -> updates Theme active state AND live Golden Layout gallery styling
            page.locator('#templateGalleryGrid .gallery-card', has_text="柔润 Bento").click()
            page.wait_for_function("() => !document.querySelector('#templateGalleryDialog').open")
            page.wait_for_function(
                "() => document.querySelector('#svgStageWrap g[data-slot-id=\"browser_arch\"]')?.getAttribute('data-theme') === 'soft-bento'"
            )
            # Clean slot preserves declared <ellipse> (no silent mutation!) and leaf <rect> picks up soft-bento tokens
            self.assertEqual(page.locator('#svgStageWrap g[data-slot-id="browser_arch"] ellipse').count(), 1)
            leaf_attrs = page.evaluate(
                """() => {
                    const rect = document.querySelector('#svgStageWrap g[data-slot-id="browser_arch"] rect');
                    return rect ? { rx: rect.getAttribute('rx'), stroke: rect.getAttribute('stroke') } : null;
                }"""
            )
            self.assertIsNotNone(leaf_attrs)
            self.assertAlmostEqual(float(leaf_attrs["rx"]), 18.0)
            self.assertEqual(leaf_attrs["stroke"], "none")
            # Open Golden Layout gallery already synced live to soft-bento tokens!
            layout_svgs_bento = page.evaluate(
                """() => [...document.querySelectorAll('#layoutGalleryGrid .gallery-card .thumb svg.gallery-live-svg')].map(svg => ({
                    theme: svg.dataset.themeId || '',
                    bg: (svg.querySelector('rect')?.getAttribute('fill') || '').toUpperCase()
                }))"""
            )
            self.assertEqual(len(layout_svgs_bento), 6)
            self.assertTrue(all(x["theme"] == "soft-bento" and x["bg"] == "#F2F4F8" for x in layout_svgs_bento), layout_svgs_bento)
            page.locator("#layoutGalleryPanel .gallery-head .review-icon-button").click()

            st_after = self.commit(self.proj, {"op": "state"})
            self.assertEqual(st_after["tasks"], {})
            self.assertTrue(st_after["theme_visual_audit"]["pending"])
            self.assertEqual(st_after["theme_visual_audit"]["to_theme"], "soft-bento")

            # Mark slot dirty locally in slides/p01.svg and commit, then switch to dark-cockpit -> slot protected!
            p1_file = self.proj / "slides" / "p01.svg"
            p1_tree = ET.fromstring(p1_file.read_text(encoding="utf-8"))
            slot_g = next(n for n in p1_tree.iter() if n.get("data-slot-id") == "browser_arch")
            slot_txt = next(n for n in slot_g.iter() if n.tag.split("}")[-1] == "text")
            slot_txt.text = "Manual Locked Hub"
            p1_file.write_text(ET.tostring(p1_tree, encoding="utf-8").decode("utf-8"), encoding="utf-8")
            self.assertEqual(_run_cli("commit", "--root", str(self.proj), "--page", "p01").returncode, 0)
            page.evaluate("() => syncFromHost(true)")
            page.wait_for_function("() => document.querySelector('#svgStageWrap').textContent.includes('Manual Locked Hub')")

            page.locator("#deckTemplateBtn").click()
            page.wait_for_selector("#templateGalleryDialog[open]")
            self.assertTrue(
                page.locator('#templateGalleryGrid .gallery-card.selected', has_text="柔润 Bento").is_visible()
            )
            page.locator('#templateGalleryGrid .gallery-card', has_text="暗色座舱").click()
            page.wait_for_function("() => !document.querySelector('#templateGalleryDialog').open")
            page.wait_for_function("() => document.querySelector('#message').textContent.includes('已保护 1 个手改插槽')")
            self.assertIn("Manual Locked Hub", page.locator('#svgStageWrap g[data-slot-id="browser_arch"]').text_content())

            # Verify dark-cockpit live layout gallery preview & dark UI mode with zero page errors
            page.evaluate("() => document.body.setAttribute('data-ds-dark-theme', '')")
            page.locator("#pageLayoutBtn").click()
            page.wait_for_selector("#layoutGalleryPanel:not([hidden])")
            layout_svgs_dark = page.evaluate(
                """() => [...document.querySelectorAll('#layoutGalleryGrid .gallery-card .thumb svg.gallery-live-svg')].map(svg => ({
                    theme: svg.dataset.themeId || '',
                    bg: (svg.querySelector('rect')?.getAttribute('fill') || '').toUpperCase()
                }))"""
            )
            self.assertEqual(len(layout_svgs_dark), 6)
            self.assertTrue(all(x["theme"] == "dark-cockpit" and x["bg"] == "#0C0D11" for x in layout_svgs_dark), layout_svgs_dark)
            page.locator("#layoutGalleryPanel .gallery-head .review-icon-button").click()
            page.evaluate("() => document.body.removeAttribute('data-ds-dark-theme')")

            # Zero requests for static .jpg / .jpeg layout previews across entire session!
            jpg_requests = [u for u in requested_urls if re.search(r"\.jpe?g(?:$|[?#])|template_gallery", u, re.I)]
            self.assertEqual(jpg_requests, [], f"Unexpected static JPEG gallery requests: {jpg_requests}")

            # Reload page -> dirty protected slots state persists and opt-in force recompile works after reload
            page.reload()
            page.wait_for_function("typeof canCommand!=='undefined'&&canCommand&&recoveryReady&&workbenchReady")
            page.wait_for_function("document.querySelector('#svgStageWrap svg')!==null")
            page.locator("#deckTemplateBtn").click()
            page.wait_for_selector("#forceRecompileSlotsBtn:not([hidden])")
            page.locator("#forceRecompileSlotsBtn").click()
            page.wait_for_function(
                "() => document.querySelector('#svgStageWrap g[data-slot-id=\"browser_arch\"]')?.getAttribute('data-theme') === 'dark-cockpit'"
            )

            # Submitting normal single-page feedback wakes live board.py wait subprocess!
            page.locator("#feedback").fill("Polish dark contrast on p01")
            page.locator("#pageDispatch").click()
            out_wait, err_wait = wait_proc.communicate(timeout=6)
            self.assertEqual(wait_proc.returncode, 0, err_wait)
            evt = json.loads(out_wait)
            self.assertEqual(evt["event"], "task")
            self.assertTrue(evt["theme_visual_audit"]["pending"])
            self.assertEqual(self.errors, [])
        finally:
            if wait_proc is not None:
                if wait_proc.poll() is None:
                    wait_proc.kill()
                    wait_proc.wait(timeout=3)
                if wait_proc.stdout:
                    wait_proc.stdout.close()
                if wait_proc.stderr:
                    wait_proc.stderr.close()
            context.close()

    def test_unreplayable_conflict_background_add_delete_and_multiline_tspan_roundtrip(self):
        context, page = self._open_dsh_mock_page()
        try:
            # 1) Regression 6: Multiline <tspan> Shift+Enter add/remove line round-trip + check + PPTX export
            page.locator('#svgStageWrap text[data-orig-id="multi"]').dblclick()
            editor = page.locator("#inlineCanvasEditor")
            page.wait_for_selector("#inlineCanvasEditor:not([hidden])")
            editor.press("End")
            editor.press("Shift+Enter")
            editor.type("Line Three")
            editor.press("Enter")
            self.assertTrue(page.evaluate("() => flushWorkbench()"))

            stored_svg = self.get_page(self.proj, "p01")["svg"]
            stored_tree = ET.fromstring(stored_svg)
            multi_el = next(n for n in stored_tree.iter() if n.get("id") == "multi")
            tspans = [c for c in list(multi_el) if c.tag.split("}")[-1] == "tspan"]
            self.assertEqual(len(tspans), 3)
            self.assertEqual("".join(multi_el.itertext()), "Line oneLine twoLine Three")

            chk = _run_cli("check", str(self.proj), "--pages", "p01", "--summary")
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            exp = _run_cli("export", str(self.proj), "--format", "pptx")
            self.assertEqual(exp.returncode, 0, exp.stdout + exp.stderr)
            from pptx import Presentation
            prs = Presentation(json.loads(exp.stdout)["output_path"])
            pptx_text = "\n".join(s.text_frame.text for s in prs.slides[0].shapes if s.has_text_frame)
            self.assertIn("Line Three", pptx_text)

            # Remove the added third line and verify round-trip back to 2 tspans + check + export
            page.locator('#svgStageWrap text[data-orig-id="multi"]').dblclick()
            editor = page.locator("#inlineCanvasEditor")
            page.wait_for_selector("#inlineCanvasEditor:not([hidden])")
            editor.fill("Line one\nLine two")
            editor.press("Enter")
            self.assertTrue(page.evaluate("() => flushWorkbench()"))

            stored_tree2 = ET.fromstring(self.get_page(self.proj, "p01")["svg"])
            multi_el2 = next(n for n in stored_tree2.iter() if n.get("id") == "multi")
            tspans2 = [c for c in list(multi_el2) if c.tag.split("}")[-1] == "tspan"]
            self.assertEqual(len(tspans2), 2)
            self.assertEqual("".join(multi_el2.itertext()), "Line oneLine two")
            self.assertEqual(_run_cli("check", str(self.proj), "--pages", "p01", "--summary").returncode, 0)
            exp2 = _run_cli("export", str(self.proj), "--format", "pptx")
            self.assertEqual(exp2.returncode, 0, exp2.stdout + exp2.stderr)
            prs2 = Presentation(json.loads(exp2.stdout)["output_path"])
            pptx_text2 = "\n".join(s.text_frame.text for s in prs2.slides[0].shapes if s.has_text_frame)
            self.assertNotIn("Line Three", pptx_text2)

            # 2) Regression 4: Unreplayable conflict (peer deletes #heading while user has unsent edit) preserves draft!
            svg_box = page.locator("#svgStageWrap svg").bounding_box()
            page.mouse.click(svg_box["x"] + 20, svg_box["y"] + svg_box["height"] - 20)
            page.wait_for_function("() => !document.querySelector('#microEditBar').classList.contains('contextual-active')")
            page.locator('#svgStageWrap text[data-orig-id="heading"]').dblclick()
            page.locator("#inlineCanvasEditor").fill("Unsent Precious Copy")
            page.locator("#inlineCanvasEditor").press("Enter")
            page.evaluate("() => clearTimeout(saveTimer)")

            p1_file = self.proj / "slides" / "p01.svg"
            p1_tree = ET.fromstring(p1_file.read_text(encoding="utf-8"))
            for parent in p1_tree.iter():
                for child in list(parent):
                    if child.get("id") == "heading":
                        parent.remove(child)
            p1_file.write_text(ET.tostring(p1_tree, encoding="utf-8").decode("utf-8"), encoding="utf-8")
            self.assertEqual(_run_cli("commit", "--root", str(self.proj), "--page", "p01").returncode, 0)

            self.assertFalse(page.evaluate("() => flushWorkbench()"))
            self.assertEqual(page.evaluate("() => state.p01.save_status"), "conflict")
            page.locator("#retrySave").click()
            page.wait_for_function("() => document.querySelector('#message').textContent.includes('没有丢')")
            self.assertIn("Unsent Precious Copy", json.dumps(self.server_draft, ensure_ascii=False))

            # 3) Regression 5: Background add-page (p03) & delete-page (p02) triggers clean reload without JS error
            p3_svg = self.proj / "slides" / "p03.svg"
            p3_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">'
                '<rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
                '<text x="120" y="180" font-size="48" font-family="PingFang SC" fill="#0F172A">Gamma Slide</text>'
                '</svg>',
                encoding="utf-8",
            )
            add_res = _run_cli("add-page", str(self.proj), "--page", "p03", "--title", "Gamma Slide")
            self.assertEqual(add_res.returncode, 0, add_res.stdout + add_res.stderr)
            del_res = _run_cli("delete-page", str(self.proj), "--page", "p02")
            self.assertEqual(del_res.returncode, 0, del_res.stdout + del_res.stderr)

            page.evaluate("() => window.__changedCallbacks.forEach(fn => fn())")
            page.wait_for_function("() => document.querySelectorAll('#rail button').length === 2 && !!document.querySelector('#rail button[data-key=\"p03\"]')")
            self.assertEqual(page.locator('#rail button[data-key="p02"]').count(), 0)
            self.assertEqual(self.errors, [])
        finally:
            context.close()

    def test_multiline_tspan_spacing_parity_and_inline_style_edit_persistence(self):
        # Craft p01 with inline style="", y-positioned tspans, var(--size-h2), and fractional font-size
        (self.proj / "slides" / "p01.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">'
            '<defs><style data-surface-grammar="true">:root { --ink: #141414; --size-h2: 28px; }</style></defs>'
            '<rect id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>'
            '<text id="styled_copy" x="120" y="180" font-family="PingFang SC" '
            'style="fill: #111111; font-size: 36px; font-weight: 400; letter-spacing: 0.04em;">Styled Copy</text>'
            '<text id="y_multi" x="120" y="340" font-size="24" font-family="PingFang SC" fill="#334155">'
            '<tspan x="120" y="340">Row A</tspan><tspan x="120" y="386">Row B</tspan>'
            '</text>'
            '<text id="var_fs" x="760" y="180" font-family="PingFang SC" font-size="var(--size-h2)" fill="var(--ink)">Token Size</text>'
            '<text id="frac_fs" x="760" y="340" font-family="PingFang SC" font-size="22.5" fill="#141414">Fractional Font</text>'
            '<text id="page_num" data-role="chrome" x="1840" y="1040" text-anchor="end" font-size="16" font-family="PingFang SC" fill="#9CA3AF">01 / 02</text>'
            "</svg>\n",
            encoding="utf-8",
        )
        res_commit = _run_cli("commit", "--root", str(self.proj), "--page", "p01")
        self.assertEqual(res_commit.returncode, 0, res_commit.stdout + res_commit.stderr)

        host = self._start_local_host_for(self.proj)
        context = self.browser.new_context(viewport={"width": 1440, "height": 950})
        page = context.new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda err: self.errors.append(str(err)))
        try:
            page.goto(host["url"])
            page.wait_for_function("typeof canCommand!=='undefined'&&canCommand&&recoveryReady&&workbenchReady")
            page.wait_for_function("document.querySelector('#svgStageWrap svg')!==null")

            def _live_dys(orig_id):
                return page.evaluate(
                    """id => [...document.querySelectorAll(`#svgStageWrap text[data-orig-id="${id}"] > tspan`)]
                        .map(t => t.getAttribute('dy'))""",
                    orig_id,
                )

            def _saved_dys(orig_id):
                tree = ET.fromstring(self.get_page(self.proj, "p01")["svg"])
                el = next(n for n in tree.iter() if n.get("id") == orig_id)
                return [c.get("dy") for c in list(el) if c.tag.split("}")[-1] == "tspan"]

            # 1) Inline style font-size: 36px -> Shift+Enter yields dy ["0", "48.6"]
            page.locator('#svgStageWrap text[data-orig-id="styled_copy"]').dblclick()
            ed = page.locator("#inlineCanvasEditor")
            page.wait_for_selector("#inlineCanvasEditor:not([hidden])")
            ed.press("End")
            ed.press("Shift+Enter")
            ed.type("Line 2")
            ed.press("Enter")
            live_styled = _live_dys("styled_copy")

            # 2) y-positioned tspans (386 - 340 = 46) -> Shift+Enter yields 3rd tspan dy="46"
            page.locator('#svgStageWrap text[data-orig-id="y_multi"] tspan').first.dblclick()
            page.wait_for_selector("#inlineCanvasEditor:not([hidden])")
            ed.press("End")
            ed.press("Shift+Enter")
            ed.type("Row C")
            ed.press("Enter")
            live_y = _live_dys("y_multi")

            # 3) CSS token font-size="var(--size-h2)" (28px * 1.35 = 37.8) -> dy ["0", "37.8"]
            page.locator('#svgStageWrap text[data-orig-id="var_fs"]').dblclick()
            page.wait_for_selector("#inlineCanvasEditor:not([hidden])")
            ed.press("End")
            ed.press("Shift+Enter")
            ed.type("Token Line 2")
            ed.press("Enter")
            live_var = _live_dys("var_fs")

            # 4) Fractional font-size="22.5" (22.5 * 1.35 = 30.38) -> dy ["0", "30.38"]
            page.locator('#svgStageWrap text[data-orig-id="frac_fs"]').dblclick()
            page.wait_for_selector("#inlineCanvasEditor:not([hidden])")
            ed.press("End")
            ed.press("Shift+Enter")
            ed.type("Frac Line 2")
            ed.press("Enter")
            live_frac = _live_dys("frac_fs")

            self.assertEqual(live_styled, ["0", "48.6"])
            self.assertEqual(live_y[-1], "46")
            self.assertEqual(live_var, ["0", "37.8"])
            self.assertEqual(live_frac, ["0", "30.38"])

            self.assertTrue(page.evaluate("() => flushWorkbench()"))

            self.assertEqual(_saved_dys("styled_copy"), live_styled)
            self.assertEqual(_saved_dys("y_multi"), live_y)
            self.assertEqual(_saved_dys("var_fs"), live_var)
            self.assertEqual(_saved_dys("frac_fs"), live_frac)

            # Reload page and verify live DOM spacing matches identically after persistence roundtrip
            page.reload()
            page.wait_for_function("typeof canCommand!=='undefined'&&canCommand&&recoveryReady&&workbenchReady")
            page.wait_for_function("document.querySelector('#svgStageWrap svg')!==null")
            self.assertEqual(_live_dys("styled_copy"), live_styled)
            self.assertEqual(_live_dys("y_multi"), live_y)
            self.assertEqual(_live_dys("var_fs"), live_var)
            self.assertEqual(_live_dys("frac_fs"), live_frac)

            # 5) Edit fill, font-size, and font-weight on element carrying inline style="..."
            page.locator('#svgStageWrap text[data-orig-id="styled_copy"] tspan').first.click()
            page.wait_for_selector("#microEditBar.contextual-active")
            page.locator("#fontSizeLabel").fill("44")
            page.locator("#fontSizeLabel").press("Enter")
            page.locator("#fontBoldBtn").click()
            page.locator("#textColorBtn").click()
            page.wait_for_selector("#colorPalettePopover:not([hidden])")
            page.locator('#colorPalettePopover button[title="#B8292F"]').click()

            live_style_state = page.evaluate(
                """() => {
                    const el = document.querySelector('#svgStageWrap text[data-orig-id="styled_copy"]');
                    const cs = getComputedStyle(el);
                    return {
                        fill: el.getAttribute('fill'),
                        fontSize: el.getAttribute('font-size'),
                        fontWeight: el.getAttribute('font-weight'),
                        style: el.getAttribute('style') || '',
                        computedFill: cs.fill,
                        computedFontSize: cs.fontSize,
                        computedFontWeight: cs.fontWeight,
                    };
                }"""
            )
            self.assertEqual(live_style_state["fill"], "#B8292F")
            self.assertEqual(live_style_state["fontSize"], "44")
            self.assertEqual(live_style_state["fontWeight"], "700")
            self.assertNotIn("fill", live_style_state["style"].lower())
            self.assertNotIn("font-size", live_style_state["style"].lower())
            self.assertNotIn("font-weight", live_style_state["style"].lower())
            self.assertIn("letter-spacing", live_style_state["style"].lower())
            self.assertEqual(live_style_state["computedFill"], "rgb(184, 41, 47)")
            self.assertEqual(live_style_state["computedFontSize"], "44px")
            self.assertEqual(live_style_state["computedFontWeight"], "700")

            self.assertTrue(page.evaluate("() => flushWorkbench()"))

            # Verify saved SVG stripped conflicting inline style keys while keeping letter-spacing
            saved_tree = ET.fromstring(self.get_page(self.proj, "p01")["svg"])
            saved_styled = next(n for n in saved_tree.iter() if n.get("id") == "styled_copy")
            self.assertEqual(saved_styled.get("fill"), "#B8292F")
            self.assertEqual(saved_styled.get("font-size"), "44")
            self.assertEqual(saved_styled.get("font-weight"), "700")
            saved_inline_style = (saved_styled.get("style") or "").lower()
            self.assertNotIn("fill", saved_inline_style)
            self.assertNotIn("font-size", saved_inline_style)
            self.assertNotIn("font-weight", saved_inline_style)
            self.assertIn("letter-spacing", saved_inline_style)

            # Reload page and confirm color/font-size/font-weight persist visually without reverting
            page.reload()
            page.wait_for_function("typeof canCommand!=='undefined'&&canCommand&&recoveryReady&&workbenchReady")
            page.wait_for_function("document.querySelector('#svgStageWrap svg')!==null")
            reloaded_style_state = page.evaluate(
                """() => {
                    const el = document.querySelector('#svgStageWrap text[data-orig-id="styled_copy"]');
                    const cs = getComputedStyle(el);
                    return {
                        fill: el.getAttribute('fill'),
                        fontSize: el.getAttribute('font-size'),
                        fontWeight: el.getAttribute('font-weight'),
                        computedFill: cs.fill,
                        computedFontSize: cs.fontSize,
                        computedFontWeight: cs.fontWeight,
                    };
                }"""
            )
            self.assertEqual(reloaded_style_state["fill"], "#B8292F")
            self.assertEqual(reloaded_style_state["fontSize"], "44")
            self.assertEqual(reloaded_style_state["fontWeight"], "700")
            self.assertEqual(reloaded_style_state["computedFill"], "rgb(184, 41, 47)")
            self.assertEqual(reloaded_style_state["computedFontSize"], "44px")
            self.assertEqual(reloaded_style_state["computedFontWeight"], "700")

            # Verify check + PPTX + PDF export carry the persisted style edits cleanly
            chk = _run_cli("check", str(self.proj), "--pages", "p01", "--summary")
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            exp_pptx = _run_cli("export", str(self.proj), "--format", "pptx")
            self.assertEqual(exp_pptx.returncode, 0, exp_pptx.stdout + exp_pptx.stderr)
            from pptx import Presentation
            prs = Presentation(json.loads(exp_pptx.stdout)["output_path"])
            matched_run = None
            for shape in prs.slides[0].shapes:
                if not shape.has_text_frame:
                    continue
                for para in shape.text_frame.paragraphs:
                    for run in para.runs:
                        if "Styled Copy" in run.text:
                            matched_run = run
            self.assertIsNotNone(matched_run, "Expected Styled Copy run in exported PPTX")
            self.assertTrue(matched_run.font.bold)
            self.assertEqual(str(matched_run.font.color.rgb), "B8292F")

            exp_pdf = _run_cli("export", str(self.proj), "--format", "pdf")
            self.assertEqual(exp_pdf.returncode, 0, exp_pdf.stdout + exp_pdf.stderr)
            pdf_out = Path(json.loads(exp_pdf.stdout)["pdf_output_path"])
            self.assertTrue(pdf_out.is_file() and pdf_out.stat().st_size > 1000)
            import fitz
            with fitz.open(str(pdf_out)) as pdf_doc:
                styled_spans = []
                for blk in pdf_doc[0].get_text("dict").get("blocks", []):
                    for ln in blk.get("lines", []):
                        line_text = "".join(sp.get("text", "") for sp in ln.get("spans", []))
                        if "Styled" in line_text:
                            styled_spans.extend(ln.get("spans", []))
            self.assertTrue(styled_spans, "Expected Styled Copy text in exported PDF")
            self.assertTrue(any(sp.get("color") == 0xB8292F for sp in styled_spans), styled_spans)
            self.assertEqual(self.errors, [])
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main()
