"""Seam 1 tests: planners-board CLI, N>=1 intake, lean store, Text Guard, Asset Guard, and unlocked geometry."""
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = SKILL_ROOT / "scripts"
BOARD_CLI = SCRIPTS_DIR / "board.py"
STORE_CLI = SCRIPTS_DIR / "board_store.py"
MANIFEST_PATH = SKILL_ROOT / "review-backend.json"
SKILL_MD_PATH = SKILL_ROOT / "SKILL.md"


def _png_bytes(width=32, height=18, rgb=(0x22, 0x66, 0xAA)):
    row = b"\x00" + bytes(rgb) * width
    raw = row * height

    def chunk(kind, payload):
        crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _run_cli(*args, cwd=None):
    return subprocess.run(
        [sys.executable, str(BOARD_CLI), *args],
        capture_output=True,
        text=True,
        cwd=cwd,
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


class CoreSkeletonAndIntakeTests(unittest.TestCase):
    def test_skill_stub_and_review_backend_manifest_and_cli_help(self):
        self.assertTrue(SKILL_MD_PATH.is_file(), f"Missing {SKILL_MD_PATH}")
        skill_text = SKILL_MD_PATH.read_text(encoding="utf-8")
        self.assertIn("name: planners-board", skill_text)
        self.assertNotIn("disable-model-invocation", skill_text)

        self.assertTrue(MANIFEST_PATH.is_file(), f"Missing {MANIFEST_PATH}")
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("contract"), "review-backend/1")
        self.assertEqual(manifest.get("backend_id"), "planners-board/1")
        self.assertEqual(manifest.get("runner"), "python3")
        self.assertEqual(manifest.get("entry"), "scripts/board_store.py")
        self.assertEqual(manifest.get("args"), ["--command-json", "--browser"])
        self.assertEqual(
            manifest.get("model_only_routes"),
            ["commit_working", "add_page", "delete_page", "resolve", "update_copy", "add_asset"],
        )
        self.assertEqual(
            manifest.get("read_only_commands"),
            {
                "keys": ["route", "action", "op"],
                "values": ["state", "lease", "list_assets", "task", "get"],
            },
        )
        self.assertEqual(manifest.get("max_input_bytes"), 16777216)
        entry_path = (SKILL_ROOT / manifest["entry"]).resolve()
        self.assertTrue(entry_path.is_file())
        self.assertIn(SKILL_ROOT.resolve(), entry_path.parents)

        top_help = _run_cli("--help")
        self.assertEqual(top_help.returncode, 0, top_help.stderr)
        for sub in ("init", "state", "get", "add-page", "delete-page", "update-copy", "sync-upstream", "asset", "commit", "resolve", "slot", "check", "review", "export", "theme", "wait"):
            sub_help = _run_cli(sub, "--help")
            self.assertEqual(sub_help.returncode, 0, f"{sub} --help failed: {sub_help.stderr}")
        self.assertNotEqual(_run_cli("template", "--help").returncode, 0)
        self.assertNotEqual(_run_cli("layout", "--help").returncode, 0)

    def test_single_page_title_quick_init_and_browser_state_get(self):
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import check_svg

        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "arch-board"
            res = _run_cli("init", str(proj), "--title", "Agent Architecture", "--width", "1200", "--height", "900")
            self.assertEqual(res.returncode, 0, res.stderr)

            working_svg = proj / "slides" / "p01.svg"
            self.assertTrue(working_svg.is_file())
            svg_text = working_svg.read_text(encoding="utf-8")
            self.assertIn("Agent Architecture", svg_text)
            self.assertNotIn('id="page_num"', svg_text, "Minimal starter SVG must not inject hardcoded page_num chrome")
            self.assertNotIn('data-role="chrome"', svg_text, "Minimal starter SVG must not inject placeholder chrome")
            check_rep = check_svg.validate_file(working_svg)
            self.assertEqual(check_rep["status"], "pass", check_rep["issues"])
            self.assertEqual(check_rep["issues"], [], f"Starter SVG should have zero check warnings/errors: {check_rep['issues']}")
            self.assertTrue((proj / "_internal" / "store" / "head.json").is_file())
            self.assertTrue((proj / "_internal" / "store" / "revisions").is_dir())

            # Browser command transport: state & get
            res_state, state_data = _run_store(proj, {"op": "state"}, browser=True)
            self.assertEqual(res_state.returncode, 0, res_state.stderr)
            self.assertTrue(state_data["ok"])
            self.assertEqual(state_data["order"], ["p01"])
            self.assertEqual(state_data["canvas"], {"width": 1200, "height": 900})
            rev = state_data["pages"]["p01"]["revision"]
            self.assertTrue(rev)

            res_get, get_data = _run_store(proj, {"op": "get", "page_key": "p01"}, browser=True)
            self.assertEqual(res_get.returncode, 0, res_get.stderr)
            self.assertTrue(get_data["ok"])
            self.assertEqual(get_data["revision"], rev)
            self.assertIn("data-review-page=\"p01\"", get_data["inline_svg"])
            self.assertIn("Agent Architecture", get_data["inline_svg"])

    def test_declarative_pages_json_and_image_folder_intake(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            pages_json = root / "pages.json"
            pages_json.write_text(
                json.dumps(
                    {
                        "project": "季度复盘",
                        "pages": [
                            {
                                "title": "核心结论",
                                "content": "增长 42%。\n01 / 02",
                                "source_assets": ["asset_001", "chart_hero"],
                            },
                            {
                                "title": "下一步行动",
                                "content": "聚焦高复购渠道。",
                                "source_assets": [],
                            },
                        ],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            proj_json = root / "proj-json"
            res = _run_cli("init", str(proj_json), "--source", str(pages_json))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data["input_kind"], "page-content-json")
            self.assertEqual(data["order"], ["p01", "p02"])
            self.assertTrue((proj_json / "slides" / "p01.svg").is_file())
            self.assertTrue((proj_json / "slides" / "p02.svg").is_file())
            pc_doc = json.loads((proj_json / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))
            self.assertEqual(pc_doc["pages"][0]["content"], "增长 42%。\n01 / 02")
            self.assertEqual(pc_doc["pages"][0]["source_assets"], ["asset_001", "chart_hero"])
            st_json = json.loads(_run_cli("state", str(proj_json)).stdout)
            self.assertEqual(st_json["pages"]["p01"]["input"]["source_assets"], ["asset_001", "chart_hero"])
            self.assertEqual(st_json["pages"]["p01"]["baseline_assets"], ["asset_001", "chart_hero"])

            bad_assets_json = root / "bad_assets.json"
            bad_assets_json.write_text(
                json.dumps({"project": "Bad", "pages": [{"title": "P1", "source_assets": "asset_001"}]}),
                encoding="utf-8",
            )
            res_bad_assets = _run_cli("init", str(root / "proj-bad-assets"), "--source", str(bad_assets_json))
            self.assertNotEqual(res_bad_assets.returncode, 0)
            self.assertEqual(json.loads(res_bad_assets.stdout)["code"], "invalid_source")

            img_dir = root / "imgs"
            img_dir.mkdir()
            (img_dir / "01_cover.png").write_bytes(_png_bytes(40, 20, (0x10, 0x20, 0x30)))
            (img_dir / "02_chart.png").write_bytes(_png_bytes(40, 20, (0x40, 0x50, 0x60)))
            proj_img = root / "proj-img"
            res_img = _run_cli("init", str(proj_img), "--source", str(img_dir))
            self.assertEqual(res_img.returncode, 0, res_img.stderr)
            img_data = json.loads(res_img.stdout)
            self.assertEqual(img_data["order"], ["p01"])
            sa = json.loads((proj_img / "_internal" / "source" / "source_assets.json").read_text(encoding="utf-8"))
            self.assertEqual(sa["image_count"], 2)

    def test_strict_intake_rejects_unstructured_markdown_and_docx_and_enforces_bypage_containment(self):
        import zipfile

        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import intake

        # 1) Heuristic Markdown splitters and built-in DOCX OOXML parsers are completely removed
        for retired_attr in (
            "_parse_plain_markdown",
            "_normalize_docx",
            "_resolve_docx_package_member",
            "_find_docx_blip_alt",
            "W_NS",
            "A_NS",
            "R_NS",
            "PR_NS",
            "WP_NS",
        ):
            self.assertFalse(hasattr(intake, retired_attr), f"Retired intake helper still present: {retired_attr}")

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)

            # 2) Unstructured Markdown (plain headings or non-by-page frontmatter) fails with structured StoreError
            plain_md = root / "notes.md"
            plain_md.write_text("# 会议纪要\n\n## 议题一\n\n自由文本。\n\n## 议题二\n\n更多文本。\n", encoding="utf-8")
            proj_plain = root / "proj-plain-md"
            res_plain = _run_cli("init", str(proj_plain), "--source", str(plain_md))
            self.assertNotEqual(res_plain.returncode, 0, "Plain unstructured Markdown must be rejected")
            plain_out = json.loads(res_plain.stdout)
            self.assertFalse(plain_out["ok"])
            self.assertEqual(plain_out["code"], "unsupported_source")
            self.assertIn("pages.json", plain_out["error"])
            self.assertIn("planners-doc/2", plain_out["error"])
            self.assertFalse(proj_plain.exists())

            wrong_doc_md = root / "storyline.md"
            wrong_doc_md.write_text(
                "---\ncontract: planners-doc/2\ndoc: storyline\nproject: Demo\n---\n\n## P1\n\nBody\n",
                encoding="utf-8",
            )
            proj_wrong_doc = root / "proj-wrong-doc"
            res_wrong_doc = _run_cli("init", str(proj_wrong_doc), "--source", str(wrong_doc_md))
            self.assertNotEqual(res_wrong_doc.returncode, 0)
            wrong_out = json.loads(res_wrong_doc.stdout)
            self.assertEqual(wrong_out["code"], "unsupported_source")
            self.assertIn("pages.json", wrong_out["error"])
            self.assertFalse(proj_wrong_doc.exists())

            # 3) .docx fails loudly guiding caller to /docx + pages.json
            docx_path = root / "brief.docx"
            with zipfile.ZipFile(docx_path, "w") as zf:
                zf.writestr("word/document.xml", "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'><w:body/></w:document>")
            proj_docx = root / "proj-docx"
            res_docx = _run_cli("init", str(proj_docx), "--source", str(docx_path))
            self.assertNotEqual(res_docx.returncode, 0, "DOCX must be rejected by strict intake")
            docx_out = json.loads(res_docx.stdout)
            self.assertFalse(docx_out["ok"])
            self.assertEqual(docx_out["code"], "unsupported_source")
            self.assertIn("/docx", docx_out["error"])
            self.assertIn("pages.json", docx_out["error"])
            self.assertFalse(proj_docx.exists())

            # 4) Governed by-page.md preserves code-block/inline-code masking and enforces image path containment
            outside_png = root / "outside_secret.png"
            outside_png.write_bytes(_png_bytes(48, 48, (0xEE, 0x11, 0x22)))

            doc_dir = root / "docs"
            assets_dir = doc_dir / "assets"
            assets_dir.mkdir(parents=True)
            real_png = assets_dir / "valid chart.png"
            real_png_bytes = _png_bytes(64, 36, (0x11, 0x88, 0xCC))
            real_png.write_bytes(real_png_bytes)

            bypage_code = doc_dir / "by-page.md"
            bypage_code.write_text(
                "---\n"
                "contract: planners-doc/2\n"
                "doc: by-page\n"
                "project: CodeMasking\n"
                'example: "![fm_ghost](missing_fm.png)"\n'
                "---\n\n"
                "# 一、规范\n\n"
                "## Markdown 导入规范\n\n"
                "### 正文\n\n"
                "行内代码示例 `![alt](demo.png)` 以及双反引号 ``![alt2](../outside_secret.png)`` 均原样保留。\n\n"
                "```markdown\n"
                "![fenced_demo](demo_in_fence.png)\n"
                "```\n\n"
                "~~~\n"
                "![tilde_demo](/nonexistent/tilde.png)\n"
                "~~~\n\n"
                "![真实图表](<assets/valid chart.png>)\n",
                encoding="utf-8",
            )
            staging_root = root / "norm-stage"
            source_root = staging_root / "_internal" / "source"
            source_root.mkdir(parents=True)
            writer = intake.AssetWriter(staging_root, source_root)
            normalized = intake._normalize_markdown(bypage_code, writer)
            self.assertEqual(len(writer.assets), 1)
            self.assertEqual(writer.assets[0]["sha256"], _sha256_bytes(real_png_bytes))
            self.assertIn("`![alt](demo.png)`", normalized)
            self.assertIn("![fenced_demo](demo_in_fence.png)", normalized)

            # Escaping image paths in governed markdown normalization are hard-rejected
            escape_cases = [
                ("rel_parent", "![escape](../outside_secret.png)"),
                ("abs_path", f"![abs]({outside_png})"),
                ("file_uri", f"![uri]({outside_png.as_uri()})"),
            ]
            symlink_path = assets_dir / "link_outside.png"
            try:
                symlink_path.symlink_to(outside_png)
                escape_cases.append(("symlink_escape", "![sym](assets/link_outside.png)"))
            except OSError:
                pass
            for label, img_tag in escape_cases:
                bad_md = doc_dir / f"bad_{label}.md"
                bad_md.write_text(
                    f"---\ncontract: planners-doc/2\ndoc: by-page\nproject: Esc\n---\n\n## Esc\n\n### 正文\n\n{img_tag}\n",
                    encoding="utf-8",
                )
                with self.assertRaises(ValueError, msg=f"{label} should be rejected"):
                    intake._normalize_markdown(bad_md, intake.AssetWriter(staging_root, source_root))


def _write_valid_bypage_bundle(planners_dir, *, survey_text=None, orphan_classifier=None, by_page_text=None):
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    from lib.common import node_binary
    from lib.planners_modules import module_script

    fact_check_cli = module_script("planners-fact-check", "scripts/fact-check.mjs")
    node = node_binary()

    assets_dir = planners_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    sources_dir = planners_dir / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    img_bytes = _png_bytes()
    img_path = assets_dir / "evidence.png"
    img_path.write_bytes(img_bytes)

    survey_path = sources_dir / "survey.md"
    survey_path.write_text(
        survey_text
        if survey_text is not None
        else "调研样本 120 人中 78 人愿意复购，占比 65%。\n消费者调研报告 P12（2026-11）。\n",
        encoding="utf-8",
    )

    by_page = planners_dir / "by-page.md"
    if by_page_text is None:
        by_page_text = (
            "---\ncontract: planners-doc/2\ndoc: by-page\nproject: GateTest\n---\n\n"
            "# 一、结论\n\n"
            "## 复购率达到 65%\n\n"
            "### 正文\n\n"
            "调研样本 120 人中 78 人愿意复购，占比 65%。\n\n"
            "![证据图](assets/evidence.png)\n\n"
            "### 口播\n\n"
            "重点看复购意图。\n\n"
            "### 制作\n\n"
            "- 图与核心数据居中并列。\n\n"
            "> 消费者调研报告 P12（2026-11）。\n"
        )
    by_page.write_text(by_page_text, encoding="utf-8")

    source_index_path = planners_dir / "source-index.json"
    for cmd in (
        [node, str(fact_check_cli), "ledger", "init", str(source_index_path), "--source-root", "sources"],
        [
            node, str(fact_check_cli), "ledger", "register", str(source_index_path),
            "--id", "src-survey", "--path", "survey.md", "--provenance", "source", "--stamp",
        ],
    ):
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise AssertionError(f"{cmd} failed:\n{proc.stdout}\n{proc.stderr}")
    source_index = json.loads(source_index_path.read_text(encoding="utf-8"))

    surface_path = planners_dir / "surface.json"
    surf_proc = subprocess.run(
        [node, str(fact_check_cli), "surface", str(by_page), "--source-index", str(source_index_path), "--out", str(surface_path)],
        capture_output=True,
        text=True,
    )
    if surf_proc.returncode != 0:
        raise AssertionError(f"surface failed:\n{surf_proc.stdout}\n{surf_proc.stderr}")
    surface_doc = json.loads(surface_path.read_text(encoding="utf-8"))

    audit_path = planners_dir / "fact-audit.json"
    init_proc = subprocess.run(
        [
            node, str(fact_check_cli), "audit", "init", str(by_page),
            "--source-index", str(source_index_path),
            "--surface", str(surface_path),
            "--out", str(audit_path),
            "--checker", "test-checker",
        ],
        capture_output=True,
        text=True,
    )
    if init_proc.returncode != 0:
        raise AssertionError(f"audit init failed:\n{init_proc.stdout}\n{init_proc.stderr}")
    audit_payload = json.loads(audit_path.read_text(encoding="utf-8"))
    classified_orphans = []
    for item in audit_payload.get("orphan_notes") or []:
        if orphan_classifier is not None:
            classified_orphans.append(orphan_classifier(item))
        else:
            classified_orphans.append(
                {
                    "surface_id": item["surface_id"],
                    "surface": str(item["surface"]),
                    "line": item.get("line"),
                    "category": "non_factual",
                    "note": "测试夹具结构/版式编号",
                }
            )
    audit_payload["orphan_notes"] = classified_orphans
    audit_path.write_text(json.dumps(audit_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "by_page": by_page,
        "by_page_text": by_page_text,
        "source_index_path": source_index_path,
        "source_index": source_index,
        "surface_path": surface_path,
        "surface_doc": surface_doc,
        "audit_path": audit_path,
        "audit_payload": audit_payload,
        "img_path": img_path,
    }


class BypageIntakeGateTests(unittest.TestCase):
    def test_fact_audit_v2_accepts_clean_and_derived_orphans_and_rejects_retired_contracts(self):
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import intake

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)

            # 1) Clean fact-audit/2.0.0 bundle (0 findings, 0 orphans)
            clean_bundle = _write_valid_bypage_bundle(root / "clean")
            clean_receipt = intake.validate_sibling_fact_audit(
                clean_bundle["by_page"],
                clean_bundle["by_page"].read_bytes(),
                required=True,
            )
            self.assertTrue(clean_receipt["present"])
            self.assertEqual(clean_receipt["checker"], "test-checker")
            self.assertEqual(clean_receipt["finding_count"], 0)
            self.assertEqual(clean_receipt["orphan_note_count"], 0)
            self.assertNotIn("suspect_count", clean_receipt)

            # 2) Derived orphan_notes[] (65% derived from 78 / 120 in survey.md)
            derived_bundle = _write_valid_bypage_bundle(
                root / "derived",
                survey_text="调研样本 120 人中 78 人愿意复购。\n消费者调研报告 P12（2026-11）。\n",
                orphan_classifier=lambda item: {
                    "surface_id": item["surface_id"],
                    "surface": str(item["surface"]),
                    "line": item.get("line"),
                    "category": "derived",
                    "check": {"op": "pct", "numerator": 78, "denominator": 120, "reported": "65%"},
                    "evidence": {"source_id": "src-survey", "anchor": {"kind": "line", "value": "1"}},
                    "note": "78/120=65%",
                },
            )
            expected_orphans = len(derived_bundle["surface_doc"].get("unmatched_in_sources") or [])
            self.assertGreaterEqual(expected_orphans, 1)
            derived_receipt = intake.validate_sibling_fact_audit(
                derived_bundle["by_page"],
                derived_bundle["by_page"].read_bytes(),
                required=True,
            )
            self.assertTrue(derived_receipt["present"])
            self.assertEqual(derived_receipt["finding_count"], 0)
            self.assertEqual(derived_receipt["orphan_note_count"], expected_orphans)
            self.assertNotIn("suspect_count", derived_receipt)

            # 3) Sibling surface.json fallback when audit.surface.path is null
            no_surf_path = json.loads(json.dumps(derived_bundle["audit_payload"]))
            no_surf_path["surface"]["path"] = None
            derived_bundle["audit_path"].write_text(
                json.dumps(no_surf_path, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            fallback_receipt = intake.validate_sibling_fact_audit(
                derived_bundle["by_page"],
                derived_bundle["by_page"].read_bytes(),
                required=True,
            )
            self.assertEqual(fallback_receipt["orphan_note_count"], expected_orphans)

            # 4) Legacy fact-audit/1.0.0 and fact-audit/1.1.0 are both cleanly rejected
            for retired_version in ("fact-audit/1.0.0", "fact-audit/1.1.0"):
                retired_doc = json.loads(json.dumps(clean_bundle["audit_payload"]))
                retired_doc["contract_version"] = retired_version
                clean_bundle["audit_path"].write_text(
                    json.dumps(retired_doc, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                with self.assertRaises(ValueError, msg=f"{retired_version} must be rejected") as ctx:
                    intake.validate_sibling_fact_audit(
                        clean_bundle["by_page"],
                        clean_bundle["by_page"].read_bytes(),
                        required=True,
                    )
                self.assertIn("retired_fact_audit_contract", str(ctx.exception))

    def test_fact_audit_v2_blocks_unresolved_findings_and_allows_human_caveat(self):
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import intake

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bundle = _write_valid_bypage_bundle(root / ".planners")

            base_finding = {
                "id": "f1",
                "surface": "占比 65%",
                "location": {"page": 1, "line": 10},
                "kind": "drifting",
                "finding": "口径复核存在边界差异",
                "evidence": {"source_id": "src-survey", "anchor": {"kind": "line", "value": "1"}},
            }

            # Blocking verdicts: confirmed, no_source, pending
            for verdict, expected_code, note in (
                ("confirmed", "confirmed_unresolved", "需改回 65%"),
                ("no_source", "no_source_unresolved", "缺少直接来源"),
                ("pending", "pending_verdict", ""),
            ):
                bad_doc = json.loads(json.dumps(bundle["audit_payload"]))
                bad_doc["findings"] = [
                    {**base_finding, "verdict": verdict, "decided_by": "agent", "note": note}
                ]
                bundle["audit_path"].write_text(
                    json.dumps(bad_doc, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                with self.assertRaises(ValueError, msg=f"verdict={verdict} must block") as ctx:
                    intake.validate_sibling_fact_audit(
                        bundle["by_page"],
                        bundle["by_page"].read_bytes(),
                        required=True,
                    )
                self.assertIn(expected_code, str(ctx.exception))

            # accepted_with_caveat decided by agent or missing note -> blocked by gate
            for bad_caveat, expected_code in (
                ({"verdict": "accepted_with_caveat", "decided_by": "agent", "note": "暂留"}, "caveat_not_human"),
                ({"verdict": "accepted_with_caveat", "decided_by": "human", "note": ""}, "caveat_without_note"),
            ):
                bad_doc = json.loads(json.dumps(bundle["audit_payload"]))
                bad_doc["findings"] = [{**base_finding, **bad_caveat}]
                bundle["audit_path"].write_text(
                    json.dumps(bad_doc, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                with self.assertRaises(ValueError) as ctx:
                    intake.validate_sibling_fact_audit(
                        bundle["by_page"],
                        bundle["by_page"].read_bytes(),
                        required=True,
                    )
                self.assertIn(expected_code, str(ctx.exception))

            # accepted_with_caveat decided by human with explicit note -> approved by gate & intake
            caveat_doc = json.loads(json.dumps(bundle["audit_payload"]))
            caveat_doc["findings"] = [
                {
                    **base_finding,
                    "verdict": "accepted_with_caveat",
                    "decided_by": "human",
                    "note": "人工确认保留并附口径备注",
                }
            ]
            bundle["audit_path"].write_text(
                json.dumps(caveat_doc, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            receipt = intake.validate_sibling_fact_audit(
                bundle["by_page"],
                bundle["by_page"].read_bytes(),
                required=True,
            )
            self.assertTrue(receipt["present"])
            self.assertEqual(receipt["finding_count"], 1)
            self.assertEqual(receipt["orphan_note_count"], 0)
            self.assertNotIn("suspect_count", receipt)

    def test_fact_audit_v2_enforces_raw_byte_sha256_and_source_index_gate(self):
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import intake
        from lib.common import node_binary
        from lib.planners_modules import module_script

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bundle = _write_valid_bypage_bundle(root / ".planners")

            # 1) Empty source-index (sources: []) blocks via gate
            empty_src = json.loads(json.dumps(bundle["source_index"]))
            empty_src["sources"] = []
            bundle["source_index_path"].write_text(
                json.dumps(empty_src, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            with self.assertRaises(ValueError) as ctx_empty:
                intake.validate_sibling_fact_audit(
                    bundle["by_page"],
                    bundle["by_page"].read_bytes(),
                    required=True,
                )
            self.assertIn("source_index_invalid", str(ctx_empty.exception))
            bundle["source_index_path"].write_text(
                json.dumps(bundle["source_index"], ensure_ascii=False, indent=2), encoding="utf-8"
            )

            # 2) Raw-byte SHA-256 parity: legacy anchor comment or extra text both fail gate
            bundle["by_page"].write_text(bundle["by_page_text"] + "<!-- b:abc123 -->\n", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx_anchor:
                intake.validate_sibling_fact_audit(
                    bundle["by_page"],
                    bundle["by_page"].read_bytes(),
                    required=True,
                )
            self.assertIn("artifact_changed", str(ctx_anchor.exception))

            bundle["by_page"].write_text(bundle["by_page_text"] + "\n新增未审计。\n", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx_edit:
                intake.validate_sibling_fact_audit(
                    bundle["by_page"],
                    bundle["by_page"].read_bytes(),
                    required=True,
                )
            self.assertIn("artifact_changed", str(ctx_edit.exception))
            bundle["by_page"].write_text(bundle["by_page_text"], encoding="utf-8")

            # 3) Decoy sibling artifact: gate passes on decoy.md, but Python enforces raw-byte binding to by-page.md
            decoy_path = bundle["by_page"].parent / "decoy.md"
            decoy_path.write_text("# 替代文件\n\n调研样本 120 人中 78 人愿意复购，占比 65%。\n", encoding="utf-8")
            node = node_binary()
            fact_check_cli = module_script("planners-fact-check", "scripts/fact-check.mjs")
            for cmd in (
                [
                    node, str(fact_check_cli), "surface", str(decoy_path),
                    "--source-index", str(bundle["source_index_path"]),
                    "--out", str(bundle["surface_path"]),
                ],
                [
                    node, str(fact_check_cli), "audit", "init", str(decoy_path),
                    "--source-index", str(bundle["source_index_path"]),
                    "--surface", str(bundle["surface_path"]),
                    "--out", str(bundle["audit_path"]),
                    "--checker", "test-checker",
                ],
            ):
                proc = subprocess.run(cmd, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            with self.assertRaises(ValueError) as ctx_decoy:
                intake.validate_sibling_fact_audit(
                    bundle["by_page"],
                    bundle["by_page"].read_bytes(),
                    required=True,
                )
            self.assertIn("raw-byte sha256 mismatch", str(ctx_decoy.exception))

            # 4) Missing sibling fact-audit.json respects required flag
            bundle["audit_path"].unlink()
            self.assertEqual(
                intake.validate_sibling_fact_audit(
                    bundle["by_page"],
                    bundle["by_page"].read_bytes(),
                    required=False,
                ),
                {"present": False},
            )
            with self.assertRaises(ValueError) as ctx_missing:
                intake.validate_sibling_fact_audit(
                    bundle["by_page"],
                    bundle["by_page"].read_bytes(),
                    required=True,
                )
            self.assertIn("fact-audit.json", str(ctx_missing.exception))

    def test_fact_audit_v2_init_and_sync_upstream_receipt_end_to_end(self):
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import intake
        from lib.common import node_binary
        from lib.planners_modules import module_script

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bundle = _write_valid_bypage_bundle(
                root / ".planners",
                survey_text="调研样本 120 人中 78 人愿意复购。\n消费者调研报告 P12（2026-11）。\n",
                orphan_classifier=lambda item: {
                    "surface_id": item["surface_id"],
                    "surface": str(item["surface"]),
                    "line": item.get("line"),
                    "category": "derived",
                    "check": {"op": "pct", "numerator": 78, "denominator": 120, "reported": "65%"},
                    "evidence": {"source_id": "src-survey", "anchor": {"kind": "line", "value": "1"}},
                    "note": "78/120=65%",
                },
            )
            expected_orphans = len(bundle["surface_doc"].get("unmatched_in_sources") or [])
            proj = root / "proj-v2-sync"

            init_out = intake.init_project(str(proj), source=str(bundle["by_page"]))
            self.assertTrue(init_out["ok"])
            fa = init_out["upstream"]["fact_audit"]
            self.assertTrue(fa["present"])
            self.assertEqual(fa["finding_count"], 0)
            self.assertEqual(fa["orphan_note_count"], expected_orphans)
            self.assertNotIn("suspect_count", fa)
            self.assertNotIn("assets_manifest", init_out["upstream"])

            # Revise by-page.md -> sync_upstream blocks before re-audit
            revised_md = (
                bundle["by_page_text"]
                .replace("复购率达到 65%", "复购率达到 70%")
                .replace("78 人愿意复购，占比 65%", "84 人愿意复购，占比 70%")
            )
            bundle["by_page"].write_text(revised_md, encoding="utf-8")
            with self.assertRaises(ValueError) as ctx_stale:
                intake.sync_upstream(str(proj))
            self.assertIn("artifact_changed", str(ctx_stale.exception))

            # Re-register source-index/4.0.0 + surface/2.0.0 + audit init (fact-audit/2.0.0) with caveat
            node = node_binary()
            fact_check_cli = module_script("planners-fact-check", "scripts/fact-check.mjs")
            (root / ".planners" / "sources" / "survey.md").write_text(
                "调研样本 120 人中 84 人愿意复购，占比 70%。\n消费者调研报告 P12（2026-11）。\n",
                encoding="utf-8",
            )
            for cmd in (
                [
                    node, str(fact_check_cli), "ledger", "register", str(bundle["source_index_path"]),
                    "--id", "src-survey", "--path", "survey.md", "--provenance", "source", "--stamp",
                ],
                [
                    node, str(fact_check_cli), "surface", str(bundle["by_page"]),
                    "--source-index", str(bundle["source_index_path"]), "--out", str(bundle["surface_path"]),
                ],
                [
                    node, str(fact_check_cli), "audit", "init", str(bundle["by_page"]),
                    "--source-index", str(bundle["source_index_path"]),
                    "--surface", str(bundle["surface_path"]),
                    "--out", str(bundle["audit_path"]),
                    "--checker", "test-checker",
                ],
            ):
                proc = subprocess.run(cmd, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

            revised_audit = json.loads(bundle["audit_path"].read_text(encoding="utf-8"))
            revised_audit["findings"] = [
                {
                    "id": "f1",
                    "surface": "占比 70%",
                    "location": {"page": 1, "line": 10},
                    "kind": "weakened",
                    "finding": "人工确认口径说明放进备注",
                    "evidence": {"source_id": "src-survey", "anchor": {"kind": "line", "value": "1"}},
                    "verdict": "accepted_with_caveat",
                    "decided_by": "human",
                    "note": "人工拍板接受该表述边界",
                }
            ]
            bundle["audit_path"].write_text(
                json.dumps(revised_audit, ensure_ascii=False, indent=2), encoding="utf-8"
            )

            sync_out = intake.sync_upstream(str(proj))
            self.assertTrue(sync_out["ok"])
            sync_fa = sync_out["upstream"]["fact_audit"]
            self.assertTrue(sync_fa["present"])
            self.assertEqual(sync_fa["finding_count"], 1)
            self.assertEqual(sync_fa["orphan_note_count"], 0)
            self.assertNotIn("suspect_count", sync_fa)
            self.assertNotIn("assets_manifest", sync_out["upstream"])

    def test_valid_bypage_succeeds_and_invalid_audit_blocks(self):
        intake_source = (SCRIPTS_DIR / "intake.py").read_text(encoding="utf-8")
        self.assertIn("scripts/fact-check.mjs", intake_source, "intake.py must invoke unified scripts/fact-check.mjs")
        self.assertNotIn("validate-fact-audit.mjs", intake_source, "intake.py must not invoke legacy validate-fact-audit.mjs")
        self.assertNotIn("validate_sibling_assets_manifest", intake_source)
        self.assertNotIn("validate-assets", intake_source)
        self.assertNotIn("doc-assets/1", intake_source)

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bundle = _write_valid_bypage_bundle(root / ".planners")
            self.assertFalse((root / ".planners" / "by-page.assets.json").exists())
            proj_ok = root / "proj-ok"
            res = _run_cli("init", str(proj_ok), "--source", str(bundle["by_page"]))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertTrue(out["upstream"]["fact_audit"]["present"])
            self.assertEqual(out["upstream"]["fact_audit"]["finding_count"], 0)
            self.assertEqual(out["upstream"]["fact_audit"]["orphan_note_count"], 0)
            self.assertNotIn("suspect_count", out["upstream"]["fact_audit"])
            self.assertNotIn("assets_manifest", out["upstream"])
            src_assets = json.loads((proj_ok / "_internal" / "source" / "source_assets.json").read_text(encoding="utf-8"))
            self.assertEqual(src_assets["image_count"], 1)
            self.assertEqual(src_assets["assets"][0]["sha256"], _sha256_bytes(bundle["img_path"].read_bytes()))

            # 0) Sibling surface.json fallback when audit.surface.path is null/omitted
            audit_no_surf_path = json.loads(json.dumps(bundle["audit_payload"]))
            audit_no_surf_path["surface"]["path"] = None
            bundle["audit_path"].write_text(json.dumps(audit_no_surf_path, ensure_ascii=False, indent=2), encoding="utf-8")
            res_surf_fallback = _run_cli("init", str(root / "proj-surf-fallback"), "--source", str(bundle["by_page"]))
            self.assertEqual(res_surf_fallback.returncode, 0, res_surf_fallback.stdout + res_surf_fallback.stderr)

            # 1) Legacy fact-audit/1.0.0 and fact-audit/1.1.0 are strictly rejected (retired_fact_audit_contract)
            for retired_ver, tag in (("fact-audit/1.0.0", "1-0"), ("fact-audit/1.1.0", "1-1")):
                legacy_audit = json.loads(json.dumps(bundle["audit_payload"]))
                legacy_audit["contract_version"] = retired_ver
                bundle["audit_path"].write_text(json.dumps(legacy_audit, ensure_ascii=False, indent=2), encoding="utf-8")
                res_legacy = _run_cli("init", str(root / f"proj-legacy-{tag}"), "--source", str(bundle["by_page"]))
                self.assertNotEqual(res_legacy.returncode, 0)
                self.assertIn("retired_fact_audit_contract", res_legacy.stdout + res_legacy.stderr)

            # 2) Illegal empty source-index (sources: []) blocks init via gate
            bundle["audit_path"].write_text(json.dumps(bundle["audit_payload"], ensure_ascii=False, indent=2), encoding="utf-8")
            empty_src = json.loads(json.dumps(bundle["source_index"]))
            empty_src["sources"] = []
            bundle["source_index_path"].write_text(json.dumps(empty_src, ensure_ascii=False, indent=2), encoding="utf-8")
            res_empty_src = _run_cli("init", str(root / "proj-empty-sources"), "--source", str(bundle["by_page"]))
            self.assertNotEqual(res_empty_src.returncode, 0)
            self.assertIn("source_index_invalid", res_empty_src.stdout + res_empty_src.stderr)
            bundle["source_index_path"].write_text(json.dumps(bundle["source_index"], ensure_ascii=False, indent=2), encoding="utf-8")

            # 3) Blocking verdict in fact-audit.json findings[] blocks init
            bad_audit = json.loads(json.dumps(bundle["audit_payload"]))
            bad_audit["findings"] = [
                {
                    "id": "f1",
                    "surface": "占比 65%",
                    "location": {"page": 1, "line": 10},
                    "kind": "drifting",
                    "finding": "口径待修",
                    "evidence": {"source_id": "src-survey", "anchor": {"kind": "line", "value": "1"}},
                    "verdict": "confirmed",
                    "decided_by": "agent",
                    "note": "需改回 65%",
                }
            ]
            bundle["audit_path"].write_text(json.dumps(bad_audit, ensure_ascii=False, indent=2), encoding="utf-8")
            res_bad_verdict = _run_cli("init", str(root / "proj-bad-verdict"), "--source", str(bundle["by_page"]))
            self.assertNotEqual(res_bad_verdict.returncode, 0)
            self.assertIn("confirmed", res_bad_verdict.stdout + res_bad_verdict.stderr)

            # 4) Raw-byte SHA-256 parity: inserting legacy anchor comment or editing text both trigger artifact_changed
            bundle["audit_path"].write_text(json.dumps(bundle["audit_payload"], ensure_ascii=False, indent=2), encoding="utf-8")
            bundle["by_page"].write_text(bundle["by_page_text"] + "<!-- b:abc123 -->\n", encoding="utf-8")
            res_anchor_sha = _run_cli("init", str(root / "proj-anchor-sha"), "--source", str(bundle["by_page"]))
            self.assertNotEqual(res_anchor_sha.returncode, 0)
            self.assertIn("artifact_changed", res_anchor_sha.stdout + res_anchor_sha.stderr)

            bundle["by_page"].write_text(bundle["by_page_text"] + "\n新增未审计。\n", encoding="utf-8")
            res_bad_sha = _run_cli("init", str(root / "proj-bad-sha"), "--source", str(bundle["by_page"]))
            self.assertNotEqual(res_bad_sha.returncode, 0)
            self.assertIn("artifact_changed", res_bad_sha.stdout + res_bad_sha.stderr)

    def test_bypage_blocks_init_when_sibling_fact_audit_missing_and_allows_manifestless_bundle(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bundle = _write_valid_bypage_bundle(root / ".planners")

            # Missing fact-audit.json must block init
            audit_backup = bundle["audit_path"].read_text(encoding="utf-8")
            bundle["audit_path"].unlink()
            res_no_audit = _run_cli("init", str(root / "proj-no-audit"), "--source", str(bundle["by_page"]))
            self.assertNotEqual(res_no_audit.returncode, 0, "Missing fact-audit.json must block by-page init")
            self.assertIn("fact-audit.json", res_no_audit.stdout + res_no_audit.stderr)

            # Restore fact-audit.json with NO by-page.assets.json -> must succeed cleanly
            bundle["audit_path"].write_text(audit_backup, encoding="utf-8")
            self.assertFalse((root / ".planners" / "by-page.assets.json").exists())
            proj_ok = root / "proj-manifestless"
            res_ok = _run_cli("init", str(proj_ok), "--source", str(bundle["by_page"]))
            self.assertEqual(res_ok.returncode, 0, res_ok.stdout + res_ok.stderr)
            out = json.loads(res_ok.stdout)
            self.assertNotIn("assets_manifest", out["upstream"])

    def test_doc_assets_manifest_validator_retired_while_markdown_helpers_retained(self):
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import intake
        from lib import doc_assets

        for retired in (
            "ASSET_CONTRACT",
            "default_manifest_path",
            "asset_kind",
            "validate_doc_assets_manifest",
            "_strip_frontmatter_and_code_blocks",
        ):
            self.assertFalse(hasattr(doc_assets, retired), f"Retired doc-assets/1 symbol still present: {retired}")

        for retired_intake in ("validate_sibling_assets_manifest", "resolve_module"):
            self.assertFalse(hasattr(intake, retired_intake), f"Retired intake symbol still present: {retired_intake}")

        for retained in (
            "IMAGE_REF_RE",
            "mask_markdown_non_prose",
            "extract_image_refs",
            "is_relative_asset_path",
            "resolve_inside",
            "real_path_inside",
        ):
            self.assertTrue(hasattr(doc_assets, retained), f"Retained Markdown/path helper missing: {retained}")

        spaced_refs = doc_assets.extract_image_refs(
            '---\ntitle: Test\n---\n\n'
            '```md\n![fenced](assets/ghost1.png)\n```\n\n'
            '~~~\n![tilde](assets/ghost2.png)\n~~~\n\n'
            '示例 `![inline1](assets/ghost3.png)` 与 ``![inline2](assets/ghost4.png)``。\n\n'
            '![带空格图表](<assets/my chart 2026.png> "带空格说明")\n'
        )
        self.assertEqual(spaced_refs, [{"alt": "带空格图表", "path": "assets/my chart 2026.png"}])

    def test_bypage_rejects_missing_empty_non_file_and_escaping_images_before_writing_source_assets(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            outside = root / "outside.png"
            outside.write_bytes(_png_bytes(48, 24, (0xAA, 0x22, 0x33)))

            # 1) 0-byte local image blocks init before writing project / source_assets.json
            b_empty = _write_valid_bypage_bundle(root / "case-empty")
            b_empty["img_path"].write_bytes(b"")
            proj_empty = root / "proj-empty-img"
            res_empty = _run_cli("init", str(proj_empty), "--source", str(b_empty["by_page"]))
            self.assertNotEqual(res_empty.returncode, 0, "0-byte local image must block by-page init")
            self.assertIn("empty", (res_empty.stdout + res_empty.stderr).lower())
            self.assertFalse((proj_empty / "_internal" / "source" / "source_assets.json").exists())

            # 2) Directory path referenced as image blocks init before writing source_assets.json
            dir_md = (
                "---\ncontract: planners-doc/2\ndoc: by-page\nproject: DirImg\n---\n\n"
                "# 一、结论\n\n## 目录误引\n\n### 正文\n\n调研样本 120 人中 78 人愿意复购，占比 65%。\n\n"
                "![目录](assets/subdir)\n"
            )
            b_dir = _write_valid_bypage_bundle(root / "case-dir", by_page_text=dir_md)
            (b_dir["by_page"].parent / "assets" / "subdir").mkdir(parents=True, exist_ok=True)
            proj_dir = root / "proj-dir-img"
            res_dir = _run_cli("init", str(proj_dir), "--source", str(b_dir["by_page"]))
            self.assertNotEqual(res_dir.returncode, 0, "Directory image reference must block by-page init")
            self.assertIn("regular file", (res_dir.stdout + res_dir.stderr).lower())
            self.assertFalse((proj_dir / "_internal" / "source" / "source_assets.json").exists())

            # 3) Missing local image blocks init
            b_missing = _write_valid_bypage_bundle(root / "case-missing")
            b_missing["img_path"].unlink()
            proj_missing = root / "proj-missing-img"
            res_missing = _run_cli("init", str(proj_missing), "--source", str(b_missing["by_page"]))
            self.assertNotEqual(res_missing.returncode, 0, "Missing local image must block by-page init")
            self.assertFalse((proj_missing / "_internal" / "source" / "source_assets.json").exists())

            # 4) Lexical parent-escape and symlink-escape block init before writing source_assets.json
            escape_md = (
                "---\ncontract: planners-doc/2\ndoc: by-page\nproject: EscImg\n---\n\n"
                "# 一、结论\n\n## 越界图片\n\n### 正文\n\n调研样本 120 人中 78 人愿意复购，占比 65%。\n\n"
                "![越界](../outside.png)\n"
            )
            b_esc = _write_valid_bypage_bundle(root / "case-esc", by_page_text=escape_md)
            proj_esc = root / "proj-esc-img"
            res_esc = _run_cli("init", str(proj_esc), "--source", str(b_esc["by_page"]))
            self.assertNotEqual(res_esc.returncode, 0, "Parent-escaping image must block by-page init")
            self.assertFalse((proj_esc / "_internal" / "source" / "source_assets.json").exists())

            sym_md = escape_md.replace("../outside.png", "assets/escape.png")
            b_sym = _write_valid_bypage_bundle(root / "case-sym", by_page_text=sym_md)
            sym_path = b_sym["by_page"].parent / "assets" / "escape.png"
            try:
                sym_path.symlink_to(outside)
            except OSError:
                sym_path = None
            if sym_path is not None:
                proj_sym = root / "proj-sym-img"
                res_sym = _run_cli("init", str(proj_sym), "--source", str(b_sym["by_page"]))
                self.assertNotEqual(res_sym.returncode, 0, "Symlink-escaping image must block by-page init")
                self.assertFalse((proj_sym / "_internal" / "source" / "source_assets.json").exists())

            # 5) sync-upstream rejects 0-byte image without overwriting existing valid source_assets.json
            b_sync = _write_valid_bypage_bundle(root / "case-sync")
            proj_sync = root / "proj-sync-empty-img"
            res_init = _run_cli("init", str(proj_sync), "--source", str(b_sync["by_page"]))
            self.assertEqual(res_init.returncode, 0, res_init.stdout + res_init.stderr)
            before_assets = (proj_sync / "_internal" / "source" / "source_assets.json").read_text(encoding="utf-8")
            b_sync["img_path"].write_bytes(b"")
            res_sync = _run_cli("sync-upstream", str(proj_sync))
            self.assertNotEqual(res_sync.returncode, 0, "0-byte image must block sync-upstream")
            self.assertIn("empty", (res_sync.stdout + res_sync.stderr).lower())
            after_assets = (proj_sync / "_internal" / "source" / "source_assets.json").read_text(encoding="utf-8")
            self.assertEqual(after_assets, before_assets, "Failed sync-upstream must not mutate source_assets.json")

    def test_bypage_trailing_sources_callout_exclusion_matches_bypage_check_parity(self):
        from lib.common import node_binary

        by_page_md = (
            "---\ncontract: planners-doc/2\ndoc: by-page\nproject: CalloutParity\n---\n\n"
            "# 一、核心策略\n\n"
            "## 混合页：Callout 留制作，后续双引用归出处\n\n"
            "### 正文\n\n"
            "调研样本 120 人中 78 人愿意复购，占比 65%。\n\n"
            "### 制作\n\n"
            "- 左图右表。\n\n"
            "> [!NOTE] 排版提示\n"
            "> 保持图表居中对齐。\n\n"
            "> 消费者调研报告 P12（2026-11）。\n\n"
            "> 复购追踪简表\n\n"
            "## 制作尾 Callout 不进出处\n\n"
            "### 正文\n\n"
            "品牌心智聚焦单一主轴。\n\n"
            "### 制作\n\n"
            "> [!TIP] 全页留白保持四成以上。\n\n"
            "## 正文尾多行小写 Callout 留在正文\n\n"
            "### 正文\n\n"
            "首期试点覆盖华东核心门店。\n\n"
            ">\n"
            "> [!warning] 口径说明\n"
            "> 仅含直营门店数据。\n\n"
            "## 口播尾 Callout 留在口播\n\n"
            "### 正文\n\n"
            "执行节奏按季度推进。\n\n"
            "### 口播\n\n"
            "开场先给结论。\n\n"
            "> [!IMPORTANT] 停顿三秒再切下一页。\n\n"
            "## 裸引用后接 Callout 遇 Callout 即停\n\n"
            "### 正文\n\n"
            "渠道协同减少内耗。\n\n"
            "### 制作\n\n"
            "> 视觉参考：暗底高对比。\n\n"
            "> [!CAUTION] 勿叠加装饰水印。\n\n"
            "## 代码块内的引用行不进出处\n\n"
            "### 正文\n\n"
            "输出标准引用模板。\n\n"
            "### 制作\n\n"
            "```markdown\n"
            "> 代码块里的伪引用\n"
            "```\n\n"
            "## 零出处封面观点页\n\n"
            "### 正文\n\n"
            "从渠道驱动转向产品心智驱动。\n"
        )

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bundle = _write_valid_bypage_bundle(root / ".planners", by_page_text=by_page_md)
            proj = root / "proj-callout-parity"
            res = _run_cli("init", str(proj), "--source", str(bundle["by_page"]))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

            pc = json.loads((proj / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))
            pages = {p["page_key"]: p for p in pc["pages"]}
            self.assertEqual(len(pages), 7)

            # p01: Callout stays in production_notes; both trailing non-Callout blocks go into sources
            self.assertIn("[!NOTE] 排版提示", pages["p01"]["production_notes"])
            self.assertIn("保持图表居中对齐。", pages["p01"]["production_notes"])
            self.assertNotIn("消费者调研报告", pages["p01"]["production_notes"])
            self.assertEqual(
                pages["p01"]["sources"],
                "> 消费者调研报告 P12（2026-11）。\n> 复购追踪简表",
            )

            # p02: single-line Callout stays in production_notes, sources empty
            self.assertEqual(pages["p02"]["production_notes"], "> [!TIP] 全页留白保持四成以上。")
            self.assertEqual(pages["p02"]["sources"], "")

            # p03: multi-line lowercase Callout with leading empty quote stays in content, sources empty
            self.assertIn("[!warning] 口径说明", pages["p03"]["content"])
            self.assertIn("仅含直营门店数据。", pages["p03"]["content"])
            self.assertEqual(pages["p03"]["sources"], "")

            # p04: Callout at end of spoken notes stays in notes, sources empty
            self.assertIn("[!IMPORTANT] 停顿三秒再切下一页。", pages["p04"]["notes"])
            self.assertEqual(pages["p04"]["sources"], "")

            # p05: bare quote followed by Callout -> stop at Callout, neither enters sources
            self.assertIn("视觉参考：暗底高对比。", pages["p05"]["production_notes"])
            self.assertIn("[!CAUTION] 勿叠加装饰水印。", pages["p05"]["production_notes"])
            self.assertEqual(pages["p05"]["sources"], "")

            # p06: fenced code block ending with > line stays in production_notes, sources empty
            self.assertIn("> 代码块里的伪引用", pages["p06"]["production_notes"])
            self.assertEqual(pages["p06"]["sources"], "")

            # p07: 0-source slide
            self.assertEqual(pages["p07"]["sources"], "")

            # Cross-check exact parity against sibling planners-bypage/scripts/check.mjs when present
            bypage_check = SKILL_ROOT.parents[1] / "02-content-assembly" / "planners-bypage" / "scripts" / "check.mjs"
            if bypage_check.is_file():
                chk = subprocess.run(
                    [node_binary(), str(bypage_check), str(bundle["by_page"])],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
                receipt = json.loads(chk.stdout)
                self.assertTrue(receipt["valid"], receipt)
                self.assertEqual(receipt["checked"]["pages"], len(pages))
                self.assertEqual(receipt["checked"]["source_blocks"], 2)

    def test_bypage_parser_is_fence_aware_for_mermaid_headings_and_chapter_intros(self):
        from lib.common import node_binary

        by_page_md = (
            "---\ncontract: planners-doc/2\ndoc: by-page\nproject: FenceAware\n---\n\n"
            "# 一、系统架构\n\n"
            "第一章引导说明，不归属任何单页。\n\n"
            "## 架构闭环总览\n\n"
            "### 正文\n\n"
            "核心闭环覆盖采集、编排与交付三阶段。\n\n"
            "```mermaid\n"
            "flowchart LR\n"
            "  # 伪章节标题\n"
            "  ## 伪页面标题\n"
            "  ### 制作\n"
            "  ### 伪小节\n"
            "  A[采集] --> B[编排] --> C[交付]\n"
            "```\n\n"
            "~~~markdown\n"
            "## 伪波浪页\n"
            "### 口播\n"
            "~~~\n\n"
            "````markdown\n"
            "```text\n"
            "## 伪四反引号页\n"
            "```\n"
            "````\n\n"
            "复购调研样本 120 人中 78 人愿意复购，占比 65%。\n\n"
            "### 口播\n\n"
            "从左到右讲清三阶段流转。\n\n"
            "### 制作\n\n"
            "- 用主题化 diagram 插槽重绘 Mermaid 流程。\n\n"
            "# 二、落地节奏\n\n"
            "第二章引导说明，不应泄漏进上一页制作区。\n\n"
            "## 季度推进排期\n\n"
            "### 正文\n\n"
            "首期聚焦直营试点，次季扩至全渠。\n"
        )

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bundle = _write_valid_bypage_bundle(root / ".planners", by_page_text=by_page_md)
            proj = root / "proj-fence-aware"
            res = _run_cli("init", str(proj), "--source", str(bundle["by_page"]))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

            pc = json.loads((proj / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))
            self.assertEqual([p["page_key"] for p in pc["pages"]], ["p01", "p02"])
            p01, p02 = pc["pages"]
            self.assertEqual(p01["chapter"], "一、系统架构")
            self.assertEqual(p01["title"], "架构闭环总览")
            self.assertIn("flowchart LR", p01["content"])
            self.assertIn("### 制作", p01["content"])
            self.assertIn("## 伪四反引号页", p01["content"])
            self.assertIn("复购调研样本 120 人中 78 人愿意复购，占比 65%。", p01["content"])
            self.assertEqual(p01["notes"], "从左到右讲清三阶段流转。")
            self.assertEqual(p01["production_notes"], "- 用主题化 diagram 插槽重绘 Mermaid 流程。")
            self.assertNotIn("第二章引导说明", p01["production_notes"])

            self.assertEqual(p02["chapter"], "二、落地节奏")
            self.assertEqual(p02["title"], "季度推进排期")
            self.assertEqual(p02["content"], "首期聚焦直营试点，次季扩至全渠。")

            bypage_check = SKILL_ROOT.parents[1] / "02-content-assembly" / "planners-bypage" / "scripts" / "check.mjs"
            if bypage_check.is_file():
                chk = subprocess.run(
                    [node_binary(), str(bypage_check), str(bundle["by_page"])],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
                receipt = json.loads(chk.stdout)
                self.assertTrue(receipt["valid"], receipt)
                self.assertEqual(receipt["checked"]["chapters"], 2)
                self.assertEqual(receipt["checked"]["pages"], 2)

    def test_sync_upstream_reconciles_removed_pages_cleanly_while_preserving_revision_history(self):
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        from lib.common import node_binary
        from lib.planners_modules import module_script

        fact_check_cli = module_script("planners-fact-check", "scripts/fact-check.mjs")
        node = node_binary()

        def _refresh_audit(planners_dir, by_page_text):
            by_page = planners_dir / "by-page.md"
            by_page.write_text(by_page_text, encoding="utf-8")
            source_index_path = planners_dir / "source-index.json"
            surface_path = planners_dir / "surface.json"
            surf_proc = subprocess.run(
                [node, str(fact_check_cli), "surface", str(by_page), "--source-index", str(source_index_path), "--out", str(surface_path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(surf_proc.returncode, 0, surf_proc.stdout + surf_proc.stderr)
            audit_path = planners_dir / "fact-audit.json"
            init_proc = subprocess.run(
                [
                    node, str(fact_check_cli), "audit", "init", str(by_page),
                    "--source-index", str(source_index_path),
                    "--surface", str(surface_path),
                    "--out", str(audit_path),
                    "--checker", "test-checker",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(init_proc.returncode, 0, init_proc.stdout + init_proc.stderr)
            audit_payload = json.loads(audit_path.read_text(encoding="utf-8"))
            audit_payload["orphan_notes"] = [
                {
                    "surface_id": item["surface_id"],
                    "surface": str(item["surface"]),
                    "line": item.get("line"),
                    "category": "non_factual",
                    "note": "测试夹具结构编号",
                }
                for item in (audit_payload.get("orphan_notes") or [])
            ]
            audit_path.write_text(
                json.dumps(audit_payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            planners_dir = root / ".planners"
            bundle = _write_valid_bypage_bundle(planners_dir)

            img3_bytes = _png_bytes(44, 22, (0xAA, 0x33, 0x44))
            img3_path = planners_dir / "assets" / "extra.png"
            img3_path.write_bytes(img3_bytes)

            three_page_md = (
                "---\ncontract: planners-doc/2\ndoc: by-page\nproject: SyncRemoval\n---\n\n"
                "# 一、结论\n\n"
                "## 第一页核心结论\n\n### 正文\n\n调研样本 120 人中 78 人愿意复购，占比 65%。\n\n![证据图](assets/evidence.png)\n\n"
                "## 第二页增长路径\n\n### 正文\n\n聚焦高复购渠道。\n\n"
                "## 第三页待删附录\n\n### 正文\n\n此页后续将从上游移除。\n\n![第三页配图](assets/extra.png)\n"
            )
            _refresh_audit(planners_dir, three_page_md)

            proj = root / "proj-sync-removal"
            init_res = _run_cli("init", str(proj), "--source", str(bundle["by_page"]))
            self.assertEqual(init_res.returncode, 0, init_res.stdout + init_res.stderr)
            st0 = json.loads(_run_cli("state", str(proj)).stdout)
            self.assertEqual(st0["order"], ["p01", "p02", "p03"])
            p03_rev = st0["pages"]["p03"]["revision"]
            p03_rev_dir = proj / "_internal" / "store" / "revisions" / p03_rev
            self.assertTrue((p03_rev_dir / "page.svg").is_file())

            # Simulate cached preview PNG and a pending feedback task targeting p03
            p03_png = proj / "_internal" / "preview" / "pages" / "p03.png"
            p03_png.parent.mkdir(parents=True, exist_ok=True)
            p03_png.write_bytes(_png_bytes(16, 16))
            fb_res, fb_data = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_fb_p03_before_removal",
                    "scope": "page",
                    "pages": {"p03": {"revision": p03_rev, "feedback": "Polish p03"}},
                },
                browser=True,
            )
            self.assertEqual(fb_res.returncode, 0, fb_res.stderr)
            task_id = fb_data["task_id"]

            # 1) Revise upstream by-page.md to remove page 3 (2 pages remain)
            two_page_md = (
                "---\ncontract: planners-doc/2\ndoc: by-page\nproject: SyncRemoval\n---\n\n"
                "# 一、结论\n\n"
                "## 第一页核心结论\n\n### 正文\n\n调研样本 120 人中 78 人愿意复购，占比 65%。\n\n![证据图](assets/evidence.png)\n\n"
                "## 第二页增长路径\n\n### 正文\n\n聚焦高复购渠道并精简页数。\n"
            )
            _refresh_audit(planners_dir, two_page_md)

            sync_res = _run_cli("sync-upstream", str(proj))
            self.assertEqual(sync_res.returncode, 0, sync_res.stdout + sync_res.stderr)
            sync_out = json.loads(sync_res.stdout)
            self.assertTrue(sync_out["ok"])
            self.assertNotIn("assets_manifest", sync_out["upstream"])
            self.assertEqual(sync_out["synced_pages"], ["p01", "p02"])
            self.assertEqual(sync_out["removed_pages"], ["p03"])
            self.assertEqual(sync_out["order"], ["p01", "p02"])

            head_after = json.loads((proj / "_internal" / "store" / "head.json").read_text(encoding="utf-8"))
            manifest_after = json.loads((proj / "_internal" / "manifest.json").read_text(encoding="utf-8"))
            pc_after = json.loads((proj / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))

            self.assertEqual(head_after["order"], ["p01", "p02"])
            self.assertEqual(sorted(head_after["pages"].keys()), ["p01", "p02"])
            self.assertIn("p03", head_after.get("deleted_pages") or {})
            self.assertEqual(manifest_after["pages"], ["p01", "p02"])
            self.assertEqual([p["page_key"] for p in pc_after["pages"]], ["p01", "p02"])
            self.assertFalse((proj / "slides" / "p03.svg").exists(), "Stale working slides/p03.svg must be removed")
            self.assertFalse(p03_png.exists(), "Stale preview PNG for removed page must be removed")
            self.assertTrue((p03_rev_dir / "page.svg").is_file(), "Revision history in store must remain intact")
            self.assertTrue((p03_rev_dir / "revision.json").is_file())
            self.assertEqual(head_after["tasks"][task_id]["status"], "cancelled")
            self.assertIn("p03", head_after["tasks"][task_id].get("removed_pages") or {})

            # Clean state & lint-only check succeed on the 2-page project
            st1 = json.loads(_run_cli("state", str(proj)).stdout)
            self.assertTrue(st1["ok"])
            self.assertEqual(st1["order"], ["p01", "p02"])

            # 2) Re-adding a 3rd page in a subsequent upstream revision cleanly restores p03
            restored_three_md = two_page_md + "\n## 第三页新增结论\n\n### 正文\n\n重新纳入第三页。\n"
            _refresh_audit(planners_dir, restored_three_md)
            sync2 = _run_cli("sync-upstream", str(proj))
            self.assertEqual(sync2.returncode, 0, sync2.stdout + sync2.stderr)
            sync2_out = json.loads(sync2.stdout)
            self.assertEqual(sync2_out["order"], ["p01", "p02", "p03"])
            self.assertEqual(sync2_out["removed_pages"], [])
            self.assertTrue((proj / "slides" / "p03.svg").is_file())
            head_readded = json.loads((proj / "_internal" / "store" / "head.json").read_text(encoding="utf-8"))
            self.assertNotIn("p03", head_readded.get("deleted_pages") or {})
            # Subsequent metadata sync (reorder) must not accidentally unlink re-added slides/p03.svg
            reord_res, _ = _run_store(
                proj,
                {"op": "reorder", "operation_id": "op_reord_after_readd", "order": ["p03", "p01", "p02"], "base_order": ["p01", "p02", "p03"]},
                browser=True,
            )
            self.assertEqual(reord_res.returncode, 0, reord_res.stderr)
            self.assertTrue((proj / "slides" / "p03.svg").is_file())


class TextGuardTests(unittest.TestCase):
    def test_text_guard_protects_human_edits_deletions_baseline_and_exempts_only_chrome_axis_tick(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bundle = _write_valid_bypage_bundle(root / ".planners")
            proj = root / "proj"
            init_res = _run_cli("init", str(proj), "--source", str(bundle["by_page"]))
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            _, state_data = _run_store(proj, {"op": "state"}, browser=True)
            rev1 = state_data["pages"]["p01"]["revision"]

            # 1) Browser edits title via apply_edits
            res_edit, edit_data = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_human_text_1",
                    "page_key": "p01",
                    "base_revision": rev1,
                    "author": "human",
                    "edits": [
                        {"element_id": "title", "kind": "text", "value": "复购率达到 65%（已定稿）"}
                    ],
                },
                browser=True,
            )
            self.assertEqual(res_edit.returncode, 0, res_edit.stderr)
            rev2 = edit_data["revision"]

            # Model silently alters human-edited title on slides/p01.svg -> BLOCKED
            working = proj / "slides" / "p01.svg"
            working_text = working.read_text(encoding="utf-8")
            working.write_text(working_text.replace("复购率达到 65%（已定稿）", "复购率达到 66%"), encoding="utf-8")
            res_bad_commit = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertNotEqual(res_bad_commit.returncode, 0)
            bad_out = json.loads(res_bad_commit.stdout)
            self.assertEqual(bad_out["code"], "text_guard_violation")

            # Verify head revision was NOT corrupted
            _, state_after = _run_store(proj, {"op": "state"}, browser=True)
            self.assertEqual(state_after["pages"]["p01"]["revision"], rev2)

            # 2) Model wraps human-edited text across <tspan> lines with XML indentation AND adds chrome/axis-tick -> ALLOWED!
            wrapped_svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="120" y="180" font-family="PingFang SC" font-size="44" fill="#111827">\n'
                '    <tspan x="120" dy="0">复购率达到</tspan>\n'
                '    <tspan x="120" dy="54">65%（已定稿）</tspan>\n'
                '  </text>\n'
                '  <g data-slot-id="s_chart" data-slot-engine="chart">\n'
                '    <text id="tick_0" data-workbench-id="tick_0" data-role="axis-tick" x="100" y="900" font-family="PingFang SC" font-size="14" fill="#64748B">0%</text>\n'
                '    <text id="tick_100" data-workbench-id="tick_100" data-role="axis-tick" x="500" y="900" font-family="PingFang SC" font-size="14" fill="#64748B">100%</text>\n'
                '    <text id="chart_lbl" data-workbench-id="chart_lbl" x="300" y="700" font-family="PingFang SC" font-size="20" fill="#111827">占比 65%</text>\n'
                '  </g>\n'
                '  <text id="body" data-workbench-id="body" x="120" y="340" font-family="PingFang SC" font-size="24" fill="#1F2937">调研样本 120 人中 78 人愿意复购，占比 65%。</text>\n'
                '  <text id="page_num" data-workbench-id="page_num" data-role="chrome" x="1840" y="1040" font-family="PingFang SC" font-size="16" fill="#64748B">P01 / 01</text>\n'
                '</svg>\n'
            )
            working.write_text(wrapped_svg, encoding="utf-8")
            res_wrap = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertEqual(res_wrap.returncode, 0, res_wrap.stdout + res_wrap.stderr)
            rev3 = json.loads(res_wrap.stdout)["revision"]

            # 3) Asymmetric Text Guard (ADR-0011):
            # 3a) Purely additive non-exempt text (chart/diagram label) does NOT block commit,
            #     and surfaces transparently in added_text + check COPY_ADDED_TEXT warning.
            working.write_text(
                wrapped_svg.replace("占比 65%</text>", "占比 99%</text>")
                .replace("</svg>", '  <g data-slot-id="d1" data-slot-engine="diagram"><text id="n1" data-workbench-id="n1" x="600" y="500" font-family="PingFang SC" font-size="20" fill="#111827">触发路径</text></g>\n</svg>'),
                encoding="utf-8",
            )
            res_additive = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertEqual(res_additive.returncode, 0, res_additive.stdout + res_additive.stderr)
            add_out = json.loads(res_additive.stdout)
            added_texts = [item["text"] for item in add_out.get("added_text", [])]
            self.assertIn("占比 99%", added_texts)
            self.assertIn("触发路径", added_texts)

            chk_add = _run_cli("check", str(proj), "--pages", "p01", "--lint-only")
            self.assertEqual(chk_add.returncode, 0, chk_add.stdout + chk_add.stderr)
            chk_add_out = json.loads(chk_add.stdout)
            p1_audit = chk_add_out["pages"][0]["copy_audit"]
            self.assertEqual(p1_audit["status"], "warning")
            self.assertIn("COPY_ADDED_TEXT", [i["code"] for i in p1_audit["issues"]])
            self.assertIn("触发路径", [item["text"] for item in p1_audit["added_text"]])

            # 3b) Mutating or omitting any confirmed baseline clause MUST hard-block commit
            working.write_text(
                wrapped_svg.replace("调研样本 120 人中 78 人愿意复购，占比 65%。", "调研样本 120 人中 78 人愿意复购，占比 99%。"),
                encoding="utf-8",
            )
            res_mutated = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertNotEqual(res_mutated.returncode, 0)
            mut_out = json.loads(res_mutated.stdout)
            self.assertEqual(mut_out["code"], "text_guard_violation")
            self.assertIn("baseline_copy_missing", [v["kind"] for v in mut_out["violations"]])

            # Restore wrapped_svg cleanly before deletion test
            working.write_text(wrapped_svg, encoding="utf-8")
            res_restore_wrap = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertEqual(res_restore_wrap.returncode, 0, res_restore_wrap.stdout + res_restore_wrap.stderr)
            rev3 = json.loads(res_restore_wrap.stdout)["revision"]

            # 4) Explicit deletion in browser cannot be resurrected by model
            res_del_el, del_el_data = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_human_del_1",
                    "page_key": "p01",
                    "base_revision": rev3,
                    "author": "human",
                    "edits": [{"element_id": "chart_lbl", "kind": "delete"}],
                },
                browser=True,
            )
            self.assertEqual(res_del_el.returncode, 0, res_del_el.stderr)
            rev4 = del_el_data["revision"]

            # Model tries to resurrect deleted element chart_lbl -> BLOCKED
            working.write_text(wrapped_svg, encoding="utf-8")
            res_resurrect = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertNotEqual(res_resurrect.returncode, 0)
            self.assertEqual(json.loads(res_resurrect.stdout)["code"], "text_guard_violation")

            # 5) Browser feedback task authorizes rewrite_elements -> model rewrite succeeds & resolves
            res_fb, fb_data = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_fb_1",
                    "scope": "page",
                    "pages": {
                        "p01": {
                            "revision": rev4,
                            "rewrite_elements": ["title"],
                            "comments": [{"text": "Shorten title"}],
                        }
                    },
                },
                browser=True,
            )
            self.assertEqual(res_fb.returncode, 0, res_fb.stderr)
            task_id = fb_data["task_id"]

            # Note: update working SVG without deleted chart_lbl and with title authorized for rewrite
            # Also human copy of title is synced when authorized; for confirmed baseline we keep content intact
            authorized_svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="120" y="180" font-family="PingFang SC" font-size="44" fill="#111827">复购率 65%</text>\n'
                '  <text id="body" data-workbench-id="body" x="120" y="340" font-family="PingFang SC" font-size="24" fill="#1F2937">调研样本 120 人中 78 人愿意复购，占比 65%。</text>\n'
                '  <text id="page_num" data-workbench-id="page_num" data-role="chrome" x="1840" y="1040" font-family="PingFang SC" font-size="16" fill="#64748B">P01 / 01</text>\n'
                '</svg>\n'
            )
            working.write_text(authorized_svg, encoding="utf-8")
            # Wait: title in baseline was "复购率达到 65%" which was edited to "复购率达到 65%（已定稿）" then rewritten.
            # Test without task_id first: blocked because title is in human_text_ledger!
            res_no_task = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertNotEqual(res_no_task.returncode, 0)

            # With --task-id: title rewrite ("复购率达到 65%（已定稿）" -> "复购率 65%") is authorized!
            res_with_task = _run_cli("commit", "--root", str(proj), "--page", "p01", "--task-id", task_id)
            self.assertEqual(res_with_task.returncode, 0, res_with_task.stdout + res_with_task.stderr)
            rev5 = json.loads(res_with_task.stdout)["revision"]

            res_resolve = _run_cli(
                "resolve", "--root", str(proj), "--task-id", task_id,
                "--result", f"p01={rev5}", "--note", "Updated title per feedback",
            )
            self.assertEqual(res_resolve.returncode, 0, res_resolve.stdout + res_resolve.stderr)
            self.assertEqual(json.loads(res_resolve.stdout)["status"], "resolved")

            # Raw page_content.json baseline was NEVER mutated by browser edits or authorized rewrites,
            # yet subsequent lint check stays green via human_text_ledger overlay
            pc_final = json.loads((proj / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))
            self.assertEqual(pc_final["pages"][0]["title"], "复购率达到 65%")
            chk_post_rw = _run_cli("check", str(proj), "--pages", "p01", "--lint-only")
            self.assertEqual(chk_post_rw.returncode, 0, chk_post_rw.stdout + chk_post_rw.stderr)
            self.assertEqual(json.loads(chk_post_rw.stdout)["pages"][0]["copy_audit"]["status"], "matched")

    def test_browser_edits_overlay_ledger_without_mutating_baseline_and_catches_silent_typo_fix(self):
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import board_store
        from lib import guards

        self.assertFalse(hasattr(board_store, "sync_human_copy"))
        self.assertFalse(hasattr(guards, "norm_space"))

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            pc = root / "page_content.json"
            orig_title = "亚朵深睡体验"
            orig_content = "传播表达与产品设计都从同一生活理念自然延展。\n产品设计\n提升团队效律 30%。"
            pc.write_text(
                json.dumps(
                    {
                        "pages": [
                            {
                                "page_key": "p01",
                                "title": orig_title,
                                "content": orig_content,
                                "copy_confirmed": True,
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proj = root / "proj-ledger-overlay"
            self.assertEqual(_run_cli("init", str(proj), "--source", str(pc), "--copy-confirmed").returncode, 0)

            working = proj / "slides" / "p01.svg"
            base_svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#0C0D11"/>\n'
                '  <text id="title" data-workbench-id="title" x="100" y="180" font-family="PingFang SC" font-size="48" fill="#F9FAFB">亚朵深睡体验</text>\n'
                '  <text id="core_desc" data-workbench-id="core_desc" x="100" y="280" font-family="PingFang SC" font-size="20" fill="#CBD2DC">传播表达与产品设计都从同一生活理念自然延展。</text>\n'
                '  <text id="h_2" data-workbench-id="h_2" x="100" y="380" font-family="PingFang SC" font-size="32" fill="#F9FAFB">产品设计</text>\n'
                '  <text id="b_2" data-workbench-id="b_2" x="100" y="430" font-family="PingFang SC" font-size="19" fill="#CBD2DC">提升团队效律 30%。</text>\n'
                '</svg>\n'
            )
            working.write_text(base_svg, encoding="utf-8")
            res_c0 = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertEqual(res_c0.returncode, 0, res_c0.stdout + res_c0.stderr)
            rev0 = json.loads(res_c0.stdout)["revision"]
            committed_svg = working.read_text(encoding="utf-8")

            # 1) Silent typo fix by model (效律 -> 效率) MUST be hard-blocked!
            working.write_text(committed_svg.replace("效律", "效率"), encoding="utf-8")
            res_typo = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertNotEqual(res_typo.returncode, 0)
            typo_out = json.loads(res_typo.stdout)
            self.assertEqual(typo_out["code"], "text_guard_violation")
            self.assertIn("baseline_copy_missing", [v["kind"] for v in typo_out["violations"]])
            working.write_text(committed_svg, encoding="utf-8")

            # 2) Browser human edit changes h_2 and title and deletes b_2 -> page_content.json stays UNMUTATED
            res_ed, ed_data = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_overlay_1",
                    "page_key": "p01",
                    "base_revision": rev0,
                    "author": "human",
                    "edits": [
                        {"element_id": "h_2", "kind": "text", "value": "产品设计解决日常痛点"},
                        {"element_id": "title", "kind": "text", "value": "亚朵深睡新标题"},
                        {"element_id": "b_2", "kind": "delete"},
                    ],
                },
                browser=True,
            )
            self.assertEqual(res_ed.returncode, 0, res_ed.stdout + res_ed.stderr)
            self.assertTrue(ed_data["ok"], ed_data)

            pc_after = json.loads((proj / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))
            self.assertEqual(pc_after["pages"][0]["title"], orig_title)
            self.assertEqual(pc_after["pages"][0]["content"], orig_content)

            # Check passes with copy_status == "matched" via ledger overlay
            chk = _run_cli("check", str(proj), "--pages", "p01", "--summary")
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            self.assertEqual(json.loads(chk.stdout)["pages"][0]["copy_status"], "matched")

            # Frozen export snapshot STILL honestly flags divergence relative to raw baseline!
            snap_res, snap = _run_store(proj, {"op": "snapshot", "operation_id": "op_overlay_snap", "purpose": "slides"})
            self.assertEqual(snap_res.returncode, 0, snap_res.stdout + snap_res.stderr)
            self.assertEqual(snap["content_binding"], "changed_needs_check")
            self.assertTrue(snap["pages"][0]["content_delta"])
            self.assertEqual(snap["pages"][0]["fact_audit_coverage"], "upstream_baseline_only")

    def test_update_copy_requires_user_confirmation_and_preserves_other_human_edits(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            pc = root / "page_content.json"
            pc.write_text(
                json.dumps(
                    {
                        "pages": [
                            {
                                "page_key": "p01",
                                "title": "旧主标题",
                                "content": "旧左栏\n旧右栏",
                                "copy_confirmed": True,
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proj = root / "proj-update-copy"
            self.assertEqual(_run_cli("init", str(proj), "--source", str(pc), "--copy-confirmed").returncode, 0)
            working = proj / "slides" / "p01.svg"
            base_svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#0C0D11"/>\n'
                '  <text id="title" data-workbench-id="title" x="100" y="180" font-family="PingFang SC" font-size="48" fill="#F9FAFB">旧主标题</text>\n'
                '  <text id="left_head" data-workbench-id="left_head" x="100" y="340" font-family="PingFang SC" font-size="28" fill="#CBD2DC">旧左栏</text>\n'
                '  <text id="right_head" data-workbench-id="right_head" x="960" y="340" font-family="PingFang SC" font-size="28" fill="#E2F827">旧右栏</text>\n'
                '</svg>\n'
            )
            working.write_text(base_svg, encoding="utf-8")
            rev0 = json.loads(_run_cli("commit", "--root", str(proj), "--page", "p01").stdout)["revision"]

            # Browser human edits right_head
            res_ed, ed_data = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_uc_human_1",
                    "page_key": "p01",
                    "base_revision": rev0,
                    "author": "human",
                    "edits": [{"element_id": "right_head", "kind": "text", "value": "浏览器右栏"}],
                },
                browser=True,
            )
            self.assertEqual(res_ed.returncode, 0, res_ed.stdout + res_ed.stderr)

            # Without --confirmed-by-user -> rejected cleanly without modifying baseline
            bad = _run_cli("update-copy", str(proj), "--page", "p01", "--replace", "旧左栏=新左栏")
            self.assertNotEqual(bad.returncode, 0)
            pc_before = json.loads((proj / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))
            self.assertIn("旧左栏", pc_before["pages"][0]["content"])

            # Browser transport cannot invoke update_copy either
            res_br, br_data = _run_store(
                proj,
                {"op": "update_copy", "operation_id": "op_uc_br", "page_key": "p01", "confirmed_by_user": True, "title": "x"},
                browser=True,
            )
            self.assertNotEqual(res_br.returncode, 0)
            self.assertEqual(br_data["code"], "invalid_command")

            # Authorized update-copy updates title & left copy while keeping browser right_head protection
            good = _run_cli(
                "update-copy",
                str(proj),
                "--page",
                "p01",
                "--confirmed-by-user",
                "--title",
                "新主标题",
                "--replace",
                "旧左栏=新左栏",
            )
            self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
            good_out = json.loads(good.stdout)
            self.assertTrue(good_out["ok"])
            pc_after = json.loads((proj / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))
            self.assertEqual(pc_after["pages"][0]["title"], "新主标题")
            self.assertEqual(pc_after["pages"][0]["content"], "新左栏\n旧右栏")

            # Model tries to tamper browser-edited right_head -> still BLOCKED by Text Guard!
            working.write_text(
                base_svg.replace("旧主标题", "新主标题").replace("旧左栏", "新左栏").replace("旧右栏", "篡改右栏"),
                encoding="utf-8",
            )
            self.assertNotEqual(_run_cli("commit", "--root", str(proj), "--page", "p01").returncode, 0)

            # Preserving right_head passes check cleanly
            working.write_text(
                base_svg.replace("旧主标题", "新主标题").replace("旧左栏", "新左栏").replace("旧右栏", "浏览器右栏"),
                encoding="utf-8",
            )
            chk = _run_cli("check", str(proj), "--pages", "p01", "--summary")
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            self.assertEqual(json.loads(chk.stdout)["pages"][0]["copy_status"], "matched")

            # Explicit --clear-human-edit unlocks right_head rewrite when confirmed
            clr = _run_cli(
                "update-copy",
                str(proj),
                "--page",
                "p01",
                "--confirmed-by-user",
                "--replace",
                "浏览器右栏=授权改写右栏",
                "--clear-human-edit",
                "right_head",
            )
            self.assertEqual(clr.returncode, 0, clr.stdout + clr.stderr)
            working.write_text(
                base_svg.replace("旧主标题", "新主标题").replace("旧左栏", "新左栏").replace("旧右栏", "授权改写右栏"),
                encoding="utf-8",
            )
            chk2 = _run_cli("check", str(proj), "--pages", "p01", "--summary")
            self.assertEqual(chk2.returncode, 0, chk2.stdout + chk2.stderr)
            self.assertEqual(json.loads(chk2.stdout)["pages"][0]["copy_status"], "matched")

    def test_update_copy_activates_text_guard_and_copy_audit_after_unconfirmed_init(self):
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        from copy_audit import audit_copy

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)

            # 1) Init from --title without --copy-confirmed, then lock copy via update-copy --confirmed-by-user
            proj_title = root / "proj-from-title"
            self.assertEqual(_run_cli("init", str(proj_title), "--title", "草稿标题").returncode, 0)
            st0 = json.loads(_run_cli("state", str(proj_title)).stdout)
            self.assertFalse(st0["pages"]["p01"]["input"]["copy_confirmed"])
            self.assertFalse(st0.get("copy_confirmed", False))

            lock_res = _run_cli(
                "update-copy",
                str(proj_title),
                "--page",
                "p01",
                "--confirmed-by-user",
                "--title",
                "已锁定主标题",
                "--content",
                "高复购贡献 82% 核心营收。",
            )
            self.assertEqual(lock_res.returncode, 0, lock_res.stdout + lock_res.stderr)
            st1 = json.loads(_run_cli("state", str(proj_title)).stdout)
            self.assertTrue(st1["pages"]["p01"]["input"]["copy_confirmed"])
            self.assertTrue(st1.get("copy_confirmed"))

            pc1 = json.loads((proj_title / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))
            self.assertTrue(pc1["pages"][0]["copy_confirmed"])

            p1_svg = proj_title / "slides" / "p01.svg"
            valid_svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="100" y="160" font-family="PingFang SC" font-size="44" fill="#111827">已锁定主标题</text>\n'
                '  <text id="body" data-workbench-id="body" x="100" y="260" font-family="PingFang SC" font-size="24" fill="#374151">高复购贡献 82% 核心营收。</text>\n'
                '</svg>\n'
            )
            p1_svg.write_text(valid_svg, encoding="utf-8")
            chk_ok = _run_cli("check", str(proj_title), "--pages", "p01", "--summary")
            self.assertEqual(chk_ok.returncode, 0, chk_ok.stdout + chk_ok.stderr)
            self.assertEqual(json.loads(chk_ok.stdout)["pages"][0]["copy_status"], "matched")

            # Tampering canvas text after update-copy must be blocked by Text Guard AND flagged by copy_audit
            tampered_svg = valid_svg.replace("82%", "95%").replace("</svg>", '  <text id="rogue" x="100" y="360" font-family="PingFang SC" font-size="20" fill="#111827">擅自新增文案</text>\n</svg>')
            p1_svg.write_text(tampered_svg, encoding="utf-8")

            bad_commit = _run_cli("commit", str(proj_title), "--page", "p01")
            self.assertNotEqual(bad_commit.returncode, 0)
            self.assertEqual(json.loads(bad_commit.stdout)["code"], "text_guard_violation")

            bad_check = _run_cli("check", str(proj_title), "--pages", "p01", "--lint-only")
            self.assertNotEqual(bad_check.returncode, 0)
            self.assertEqual(json.loads(bad_check.stdout)["code"], "text_guard_violation")

            audit_res = audit_copy(proj_title, pc1["pages"][0], p1_svg)
            self.assertEqual(audit_res["status"], "error")
            audit_codes = {i["code"] for i in audit_res["issues"]}
            self.assertIn("COPY_ADDED_TEXT", audit_codes)
            self.assertIn("COPY_MISSING_FROM_SVG", audit_codes)
            self.assertTrue(any("擅自新增文案" in s["text"] for s in audit_res["added_text"]), audit_res)

            # 2) Init from declarative 2-page pages.json without --copy-confirmed, then confirm pages via bare --confirmed-by-user
            pages_src = root / "plain_pages.json"
            pages_src.write_text(
                json.dumps(
                    {
                        "project": "提案",
                        "pages": [
                            {"title": "第一页判断", "content": "核心留存 68%。"},
                            {"title": "第二页路径", "content": "聚焦私域触达。"},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proj_md = root / "proj-from-json"
            self.assertEqual(_run_cli("init", str(proj_md), "--source", str(pages_src)).returncode, 0)

            res_p1 = _run_cli("update-copy", str(proj_md), "--page", "p01", "--confirmed-by-user")
            self.assertEqual(res_p1.returncode, 0, res_p1.stdout + res_p1.stderr)
            st_mid = json.loads(_run_cli("state", str(proj_md)).stdout)
            self.assertTrue(st_mid["pages"]["p01"]["input"]["copy_confirmed"])
            self.assertFalse(st_mid["pages"]["p02"]["input"]["copy_confirmed"])
            self.assertFalse(st_mid.get("copy_confirmed"))

            # Tampering p01 is immediately blocked by full check even before p02 is confirmed
            md_p1 = proj_md / "slides" / "p01.svg"
            md_p1.write_text(md_p1.read_text(encoding="utf-8").replace("68%", "99%"), encoding="utf-8")
            bad_md_chk = _run_cli("check", str(proj_md), "--pages", "p01")
            self.assertNotEqual(bad_md_chk.returncode, 0)
            self.assertEqual(json.loads(bad_md_chk.stdout)["code"], "text_guard_violation")

            # Confirming p02 flips project-level copy_confirmed to True
            res_p2 = _run_cli("update-copy", str(proj_md), "--page", "p02", "--confirmed-by-user")
            self.assertEqual(res_p2.returncode, 0, res_p2.stdout + res_p2.stderr)
            st_all = json.loads(_run_cli("state", str(proj_md)).stdout)
            self.assertTrue(st_all.get("copy_confirmed"))

    def test_text_guard_strips_inline_mermaid_fences_while_protecting_surrounding_prose_and_inline_code(self):
        mermaid_bypage = (
            "---\ncontract: planners-doc/2\ndoc: by-page\nproject: MermaidGuard\n---\n\n"
            "# 一、闭环架构\n\n"
            "## 复购率达到 65% 的三层闭环\n\n"
            "### 正文\n\n"
            "调研样本 120 人中 78 人愿意复购，占比 65%，并遵循 `UTF-8` 标准。\n\n"
            "```mermaid\n"
            "flowchart LR\n"
            "  subgraph 引擎层\n"
            "    A[数据采集] --> B[策略编排]\n"
            "  end\n"
            "  B --> C[画布交付]\n"
            "```\n\n"
            "~~~mermaid\n"
            "graph TD\n"
            "  X[复盘] --> Y[沉淀]\n"
            "~~~\n\n"
            "核心结论经独立审计确认。\n\n"
            "> 消费者调研报告 P12（2026-11）。\n"
        )
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bundle = _write_valid_bypage_bundle(root / ".planners", by_page_text=mermaid_bypage)
            proj = root / "proj-mermaid-guard"
            init_res = _run_cli("init", str(proj), "--source", str(bundle["by_page"]))
            self.assertEqual(init_res.returncode, 0, init_res.stdout + init_res.stderr)

            # 1) Starter SVG must not dump raw Mermaid DSL lines onto the canvas and passes lint-only cleanly
            working = proj / "slides" / "p01.svg"
            starter_text = working.read_text(encoding="utf-8")
            self.assertNotIn("flowchart LR", starter_text)
            self.assertNotIn("subgraph", starter_text)
            self.assertNotIn("graph TD", starter_text)
            chk_starter = _run_cli("check", str(proj), "--pages", "p01", "--lint-only")
            self.assertEqual(chk_starter.returncode, 0, chk_starter.stdout + chk_starter.stderr)
            starter_report = json.loads(chk_starter.stdout)
            p01_starter_audit = next(p for p in starter_report["pages"] if p["page_key"] == "p01")["copy_audit"]
            self.assertEqual(p01_starter_audit["missing_text"], [])
            self.assertEqual(p01_starter_audit["added_text"], [])

            # 2) Designed SVG replaces inline Mermaid with a themed Visual Slot (zero raw Mermaid DSL tokens) -> PASSES!
            themed_slot_svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="96" y="120" font-family="PingFang SC" font-size="44" font-weight="700" fill="#111827">复购率达到 65% 的三层闭环</text>\n'
                '  <text id="body_1" data-workbench-id="body_1" x="96" y="210" font-family="PingFang SC" font-size="24" fill="#1F2937">调研样本 120 人中 78 人愿意复购，占比 65%，并遵循 UTF-8 标准。</text>\n'
                '  <text id="body_2" data-workbench-id="body_2" x="96" y="260" font-family="PingFang SC" font-size="24" fill="#1F2937">核心结论经独立审计确认。</text>\n'
                '  <g id="slot_arch" data-slot-id="d_01" data-slot-engine="diagram">\n'
                '    <rect x="96" y="360" width="320" height="120" rx="8" fill="#F3F4F6" stroke="#111827" stroke-width="1.5"/>\n'
                '    <text id="n1" data-workbench-id="n1" x="256" y="428" text-anchor="middle" font-family="PingFang SC" font-size="22" fill="#111827">数据采集</text>\n'
                '    <rect x="520" y="360" width="320" height="120" rx="8" fill="#F3F4F6" stroke="#111827" stroke-width="1.5"/>\n'
                '    <text id="n2" data-workbench-id="n2" x="680" y="428" text-anchor="middle" font-family="PingFang SC" font-size="22" fill="#111827">策略编排</text>\n'
                '  </g>\n'
                '</svg>\n'
            )
            working.write_text(themed_slot_svg, encoding="utf-8")
            commit_ok = _run_cli("commit", str(proj), "--page", "p01")
            self.assertEqual(commit_ok.returncode, 0, commit_ok.stdout + commit_ok.stderr)

            chk_slot = _run_cli("check", str(proj), "--pages", "p01", "--lint-only")
            self.assertEqual(chk_slot.returncode, 0, chk_slot.stdout + chk_slot.stderr)
            slot_audit = next(p for p in json.loads(chk_slot.stdout)["pages"] if p["page_key"] == "p01")["copy_audit"]
            self.assertEqual(slot_audit["missing_text"], [])

            # 3) Omitting surrounding prose or mutating inline-code text still hard-blocks with baseline_copy_missing
            working.write_text(themed_slot_svg.replace("核心结论经独立审计确认。", ""), encoding="utf-8")
            bad_prose = _run_cli("commit", str(proj), "--page", "p01")
            self.assertNotEqual(bad_prose.returncode, 0)
            bad_prose_out = json.loads(bad_prose.stdout)
            self.assertEqual(bad_prose_out["code"], "text_guard_violation")
            self.assertTrue(any(v["kind"] == "baseline_copy_missing" for v in bad_prose_out.get("violations") or []))

            working.write_text(themed_slot_svg.replace("UTF-8", "GBK"), encoding="utf-8")
            bad_inline = _run_cli("commit", str(proj), "--page", "p01")
            self.assertNotEqual(bad_inline.returncode, 0)
            bad_inline_out = json.loads(bad_inline.stdout)
            self.assertEqual(bad_inline_out["code"], "text_guard_violation")
            self.assertTrue(any(v["kind"] == "baseline_copy_missing" for v in bad_inline_out.get("violations") or []))


class AssetGuardAndUnlockedGeometryTests(unittest.TestCase):
    def test_asset_guard_blocks_lost_image_while_unlocked_geometry_allows_free_relayout(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "proj"
            init_res = _run_cli("init", str(proj), "--title", "Visual Board")
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            img_old = proj / "_internal" / "source" / "assets" / "old.png"
            img_old.write_bytes(_png_bytes(32, 32, (0xAA, 0x11, 0x11)))
            img_new = proj / "_internal" / "uploads" / "new.png"
            img_new.write_bytes(_png_bytes(32, 32, (0x11, 0xAA, 0x22)))

            working = proj / "slides" / "p01.svg"
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <text id="title" data-workbench-id="title" x="80" y="100" font-size="44">Visual Board</text>\n'
                '  <image id="hero" data-workbench-id="hero" x="100" y="200" width="400" height="300" href="../_internal/source/assets/old.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            c1 = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertEqual(c1.returncode, 0, c1.stdout)
            rev1 = json.loads(c1.stdout)["revision"]

            # Browser swaps image AND edits text AND drags/resizes geometry (x, y, width, transform)
            res_patch, patch_data = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_img_geom_1",
                    "page_key": "p01",
                    "base_revision": rev1,
                    "author": "human",
                    "edits": [
                        {"element_id": "title", "kind": "text", "value": "Human Confirmed Title"},
                        {"element_id": "title", "kind": "attributes", "attributes": {"x": "120", "y": "140"}},
                        {"element_id": "hero", "kind": "image", "asset_rel": "_internal/uploads/new.png", "preserve_aspect_ratio": "xMidYMid slice"},
                        {"element_id": "hero", "kind": "attributes", "attributes": {"x": "150", "y": "240", "transform": "translate(10,10)"}},
                    ],
                },
                browser=True,
            )
            self.assertEqual(res_patch.returncode, 0, res_patch.stdout + res_patch.stderr)

            # 1) Model overwrites hero back to old.png -> BLOCKED by Asset Guard!
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <text id="title" data-workbench-id="title" x="900" y="500" font-size="44">Human Confirmed Title</text>\n'
                '  <image id="hero" data-workbench-id="hero" x="80" y="120" width="600" height="450" preserveAspectRatio="xMidYMid slice" href="../_internal/source/assets/old.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            bad_asset_commit = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertNotEqual(bad_asset_commit.returncode, 0)
            self.assertEqual(json.loads(bad_asset_commit.stdout)["code"], "asset_guard_violation")

            # 2) Model keeps frozen new.png asset and human text, but completely relayouts x, y, width, height, transform -> SUCCEEDS (geometry unlocked)!
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <text id="title" data-workbench-id="title" x="1100" y="620" transform="translate(20, 30)" font-size="48">Human Confirmed Title</text>\n'
                '  <image id="hero" data-workbench-id="hero" x="80" y="120" width="800" height="600" preserveAspectRatio="xMidYMid slice" href="../_internal/uploads/new.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            good_relayout = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertEqual(good_relayout.returncode, 0, good_relayout.stdout + good_relayout.stderr)
            self.assertTrue(json.loads(good_relayout.stdout)["committed"])

    def test_asset_add_and_asset_list_cli_manage_dimensions_and_page_links(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "proj-assets"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Asset Test").returncode, 0)

            ext1 = root / "Wide Banner.png"
            ext1.write_bytes(_png_bytes(1600, 1000, (0x12, 0x34, 0x56)))
            res_add = _run_cli("asset", "add", str(proj), str(ext1), "--id", "hero-v2", "--page", "p01")
            self.assertEqual(res_add.returncode, 0, res_add.stdout + res_add.stderr)
            add_out = json.loads(res_add.stdout)
            self.assertTrue(add_out["ok"])
            self.assertEqual(add_out["asset_id"], "hero-v2")
            self.assertEqual(add_out["width_px"], 1600)
            self.assertEqual(add_out["height_px"], 1000)
            self.assertAlmostEqual(add_out["aspect_ratio"], 1.6, places=4)
            self.assertEqual(add_out["safe_slice_aspect_range"], [round(1.6 / 1.5, 3), round(1.6 * 1.5, 3)])
            self.assertTrue((proj / add_out["normalized_path"]).is_file())

            # Re-adding same --id replaces cleanly without duplicating source_assets.json
            ext2 = root / "Updated Banner.png"
            ext2.write_bytes(_png_bytes(800, 400, (0x65, 0x43, 0x21)))
            res_rep = _run_cli("asset", "add", str(proj), str(ext2), "--id", "hero-v2", "--page", "p01")
            self.assertEqual(res_rep.returncode, 0, res_rep.stdout + res_rep.stderr)
            rep_out = json.loads(res_rep.stdout)
            self.assertEqual(rep_out["width_px"], 800)
            self.assertEqual(rep_out["height_px"], 400)

            res_list = _run_cli("asset", "list", str(proj))
            self.assertEqual(res_list.returncode, 0, res_list.stdout + res_list.stderr)
            listed = json.loads(res_list.stdout)
            self.assertTrue(listed["ok"])
            heroes = [a for a in listed["assets"] if a["asset_id"] == "hero-v2"]
            self.assertEqual(len(heroes), 1)
            self.assertEqual(heroes[0]["width_px"], 800)
            self.assertEqual(heroes[0]["height_px"], 400)
            self.assertEqual(heroes[0]["safe_slice_aspect_range"], [round(2.0 / 1.5, 3), round(2.0 * 1.5, 3)])
            self.assertEqual(heroes[0]["pages"], ["p01"])
            pc = json.loads((proj / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))
            self.assertEqual(pc["pages"][0]["source_assets"], ["hero-v2"])

            # Browser transport rejects add_asset
            _, br_out = _run_store(proj, {"op": "add_asset", "operation_id": "op_br_asset"}, browser=True)
            self.assertEqual(br_out["code"], "invalid_command")

            # Reject external URIs cleanly and support auto-slug without --id + cwd-relative paths
            bad_uri = _run_cli("asset", "add", str(proj), "https://example.com/pic.png")
            self.assertNotEqual(bad_uri.returncode, 0)
            self.assertEqual(json.loads(bad_uri.stdout)["code"], "invalid_asset")

            cwd_img = root / "Cwd Auto Img.png"
            cwd_img.write_bytes(_png_bytes(600, 600, (0x20, 0x30, 0x40)))
            res_cwd = subprocess.run(
                [sys.executable, str(BOARD_CLI), "asset", "add", str(proj), "Cwd Auto Img.png"],
                cwd=str(root),
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_cwd.returncode, 0, res_cwd.stdout + res_cwd.stderr)
            cwd_out = json.loads(res_cwd.stdout)
            self.assertEqual(cwd_out["asset_id"], "Cwd_Auto_Img")
            self.assertEqual(cwd_out["aspect_ratio"], 1.0)


class BrowserTransportAndCollectionTests(unittest.TestCase):
    def test_browser_isolation_add_delete_reorder_restore_and_snapshot(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "proj"
            _run_cli("init", str(proj), "--title", "Page One")

            # Browser must reject model-only routes
            for op in ("commit_working", "add_page", "delete_page", "resolve"):
                res, data = _run_store(proj, {"op": op, "operation_id": f"op_{op}"}, browser=True)
                self.assertNotEqual(res.returncode, 0)
                self.assertEqual(data["code"], "invalid_command")

            # Browser rejects author=model on save
            _, st = _run_store(proj, {"op": "state"}, browser=True)
            rev1 = st["pages"]["p01"]["revision"]
            res_m, data_m = _run_store(
                proj,
                {"op": "save", "operation_id": "op_bad_author", "page_key": "p01", "base_revision": rev1, "author": "model"},
                browser=True,
            )
            self.assertNotEqual(res_m.returncode, 0)
            self.assertEqual(data_m["code"], "invalid_author")

            # Model adds p02 directly via slides/p02.svg
            p2_svg = proj / "slides" / "p02.svg"
            p2_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">'
                '<text id="t2" data-workbench-id="t2" x="80" y="100">Page Two</text></svg>',
                encoding="utf-8",
            )
            res_add = _run_cli("add-page", "--root", str(proj), "--page", "p02", "--title", "Page Two")
            self.assertEqual(res_add.returncode, 0, res_add.stdout)
            self.assertEqual(json.loads(res_add.stdout)["order"], ["p01", "p02"])

            # Browser reorders pages
            res_ord, ord_data = _run_store(
                proj,
                {"op": "reorder", "operation_id": "op_ord_1", "order": ["p02", "p01"], "base_order": ["p01", "p02"]},
                browser=True,
            )
            self.assertEqual(res_ord.returncode, 0, res_ord.stderr)
            self.assertEqual(ord_data["order"], ["p02", "p01"])

            # Browser edits p01 then restores rev1
            res_ed, ed_data = _run_store(
                proj,
                {
                    "op": "save",
                    "operation_id": "op_ed_p1",
                    "page_key": "p01",
                    "base_revision": rev1,
                    "author": "human",
                    "edits": [{"element_id": "title", "kind": "text", "value": "Temp Edit"}],
                },
                browser=True,
            )
            self.assertEqual(res_ed.returncode, 0)
            rev_ed = ed_data["revision"]

            res_rest, rest_data = _run_store(
                proj,
                {"op": "restore", "operation_id": "op_rest_1", "page_key": "p01", "base_revision": rev_ed, "revision": rev1},
                browser=True,
            )
            self.assertEqual(res_rest.returncode, 0, res_rest.stderr)
            _, get_rest = _run_store(proj, {"op": "get", "page_key": "p01"}, browser=True)
            self.assertIn("Page One", get_rest["svg"])

            # Browser creates frozen snapshot
            res_snap, snap_data = _run_store(
                proj,
                {"op": "snapshot", "operation_id": "op_snap_1", "purpose": "export"},
                browser=True,
            )
            self.assertEqual(res_snap.returncode, 0, res_snap.stderr)
            self.assertTrue(Path(snap_data["path"]).is_file())
            self.assertEqual(snap_data["order"], ["p02", "p01"])

            # Model deletes p02, cannot delete last remaining p01
            res_del = _run_cli("delete-page", "--root", str(proj), "--page", "p02")
            self.assertEqual(res_del.returncode, 0, res_del.stdout)
            self.assertFalse(p2_svg.exists())
            res_del_last = _run_cli("delete-page", "--root", str(proj), "--page", "p01")
            self.assertNotEqual(res_del_last.returncode, 0)
            self.assertEqual(json.loads(res_del_last.stdout)["code"], "last_page")

    def test_review_core_discovers_planners_board_backend_without_collision(self):
        repo_root = SKILL_ROOT.parents[1]
        review_cmd = repo_root / "00-system" / "planners-review-core" / "scripts" / "lib" / "review-command.mjs"
        self.assertTrue(review_cmd.is_file())
        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "proj"
            _run_cli("init", str(proj), "--title", "Discovery Test")
            (proj / "_internal" / "review").mkdir(parents=True, exist_ok=True)
            surface_file = proj / "_internal" / "review" / "review-surface.json"
            surface_file.write_text("{}", encoding="utf-8")

            js_probe = """
            import { resolveBackendManifest, runBrowserCommand } from %s;
            const pb = resolveBackendManifest('planners-board/1');
            const note = resolveBackendManifest('planners-note/1');
            const retired = resolveBackendManifest('svg-workbench/1');
            if (!pb || !note || pb.backend_id === note.backend_id || retired !== null) process.exit(2);
            const surface = {
              dir: %s,
              projectRoot: %s,
              file: %s,
              data: { command_backend: 'planners-board/1', capabilities: ['command'] },
            };
            const st = await runBrowserCommand(surface, { op: 'state' });
            const blocked = await runBrowserCommand(surface, { op: 'commit_working', operation_id: 'op_x' });
            console.log(JSON.stringify({ pb: pb.backend_id, note: note.backend_id, retired, st, blocked }));
            """ % (
                json.dumps(review_cmd.as_uri()),
                json.dumps(str((proj / "_internal" / "review").resolve())),
                json.dumps(str(proj.resolve())),
                json.dumps(str(surface_file.resolve())),
            )
            env = dict(os.environ)
            env["PLANNERS_REVIEW_SKILL_ROOTS"] = os.pathsep.join([
                str((repo_root / "03-design-delivery").resolve()),
                str((repo_root / "00-system").resolve()),
            ])
            proc = subprocess.run(["node", "--input-type=module", "-e", js_probe], capture_output=True, text=True, env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            out = json.loads(proc.stdout)
            self.assertEqual(out["pb"], "planners-board/1")
            self.assertEqual(out["note"], "planners-note/1")
            self.assertIsNone(out["retired"])
            self.assertTrue(out["st"]["ok"])
            self.assertEqual(out["st"]["order"], ["p01"])
            self.assertFalse(out["blocked"]["ok"])
            self.assertEqual(out["blocked"]["code"], "command_operation")

    def test_project_path_accepted_as_positional_or_root_flag_across_all_subcommands(self):
        sys.path.insert(0, str(SCRIPTS_DIR))
        import board_store

        self.assertNotIn("checkout", board_store.MODEL_ONLY_OPS)

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            proj_a = base / "proj-a"
            proj_b = base / "proj-b"

            # init works with positional OR --root
            self.assertEqual(_run_cli("init", str(proj_a), "--title", "Positional Init").returncode, 0)
            self.assertEqual(_run_cli("init", "--root", str(proj_b), "--title", "Root Flag Init").returncode, 0)

            # state, get, commit work with positional project
            res_st = _run_cli("state", str(proj_a))
            self.assertEqual(res_st.returncode, 0, res_st.stdout + res_st.stderr)
            self.assertEqual(json.loads(res_st.stdout)["order"], ["p01"])

            res_get = _run_cli("get", str(proj_a), "--page", "p01")
            self.assertEqual(res_get.returncode, 0, res_get.stdout + res_get.stderr)

            svg_p1 = proj_a / "slides" / "p01.svg"
            svg_p1.write_text(svg_p1.read_text(encoding="utf-8").replace("Positional Init", "Updated Init"), encoding="utf-8")
            res_commit = _run_cli("commit", str(proj_a), "--page", "p01")
            self.assertEqual(res_commit.returncode, 0, res_commit.stdout + res_commit.stderr)

            # add-page and delete-page work with positional project
            p2 = proj_a / "slides" / "p02.svg"
            p2.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">'
                '<text id="t2" x="80" y="100" font-size="32">Two</text></svg>\n',
                encoding="utf-8",
            )
            self.assertEqual(_run_cli("add-page", str(proj_a), "--page", "p02", "--title", "Two").returncode, 0)
            self.assertEqual(_run_cli("delete-page", str(proj_a), "--page", "p02").returncode, 0)

            # slot works with positional project
            spec_path = base / "diag.json"
            spec_path.write_text(
                json.dumps({
                    "slot_id": "d1",
                    "engine": "diagram",
                    "mode": "anchored",
                    "nodes": [{"id": "n1", "cx": 400, "cy": 400, "w": 220, "h": 90, "label": "Node"}],
                    "edges": [],
                }),
                encoding="utf-8",
            )
            res_slot = _run_cli("slot", "diagram", str(proj_a), "--spec", str(spec_path), "--page", "p01")
            self.assertEqual(res_slot.returncode, 0, res_slot.stdout + res_slot.stderr)

            # resolve works with positional project (after feedback task)
            rev = json.loads(_run_cli("state", "--root", str(proj_a)).stdout)["pages"]["p01"]["revision"]
            _, fb = _run_store(
                proj_a,
                {"op": "feedback", "operation_id": "op_fb_pos", "scope": "page", "pages": {"p01": {"revision": rev, "rewrite_elements": []}}},
                browser=True,
            )
            res_res = _run_cli("resolve", str(proj_a), "--task-id", fb["task_id"], "--result", f"p01={rev}", "--note", "Done")
            self.assertEqual(res_res.returncode, 0, res_res.stdout + res_res.stderr)

            # check, review, export, theme apply work with --root as well as positional
            self.assertEqual(_run_cli("theme", "apply", "--root", str(proj_a), "--theme-id", "soft-bento").returncode, 0)
            self.assertEqual(_run_cli("check", "--root", str(proj_a), "--summary").returncode, 0)
            self.assertEqual(_run_cli("review", "--root", str(proj_a), "--surface-only").returncode, 0)
            self.assertEqual(_run_cli("export", "--root", str(proj_a), "--format", "pptx").returncode, 0)

    def test_init_copy_confirmed_mode_and_page_content_json_intake(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            draft_json = base / "draft_pages.json"
            draft_json.write_text(
                json.dumps(
                    {
                        "project": "Deck",
                        "pages": [
                            {"title": "第一页标题", "content": "核心正文保留。"},
                            {"title": "第二页标题", "content": "第二页正文。"},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            proj_cli_flags = base / "proj-cli-flags"
            res_flags = _run_cli("init", str(proj_cli_flags), "--source", str(draft_json), "--copy-confirmed", "--mode", "讲")
            self.assertEqual(res_flags.returncode, 0, res_flags.stdout + res_flags.stderr)
            st_flags = json.loads(_run_cli("state", str(proj_cli_flags)).stdout)
            for key in ("p01", "p02"):
                self.assertTrue(st_flags["pages"][key]["input"]["copy_confirmed"])
                self.assertEqual(st_flags["pages"][key]["input"]["mode"], "讲")

            pc_json = base / "page_content.json"
            pc_json.write_text(
                json.dumps(
                    {
                        "project": "JSON 提案",
                        "pages": [
                            {
                                "page_key": "old_1",
                                "mode": "讲",
                                "title": "第一页定稿标题",
                                "content": "第一行定稿正文\n01 / 01",
                                "copy_confirmed": True,
                                "notes": "口播备注",
                                "source_assets": ["asset_001", "diagram_02"],
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proj_json = base / "proj-json"
            res_json = _run_cli("init", str(proj_json), "--source", str(pc_json))
            self.assertEqual(res_json.returncode, 0, res_json.stdout + res_json.stderr)
            out_json = json.loads(res_json.stdout)
            self.assertEqual(out_json["input_kind"], "page-content-json")
            st_json = json.loads(_run_cli("state", str(proj_json)).stdout)
            p1_input = st_json["pages"]["p01"]["input"]
            self.assertTrue(p1_input["copy_confirmed"])
            self.assertEqual(p1_input["mode"], "讲")
            self.assertEqual(p1_input["content"], "第一行定稿正文\n01 / 01")
            self.assertEqual(p1_input["source_assets"], ["asset_001", "diagram_02"])
            self.assertEqual(_run_cli("check", str(proj_json), "--summary").returncode, 0)

    def test_explicit_freeze_text_replaces_implicit_scan_and_deck_resolve_accepts_superset(self):
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import board_store

        self.assertFalse(hasattr(board_store, "_is_layout_only_freeze"))

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            pages_src = base / "unconfirmed.json"
            pages_src.write_text(
                json.dumps(
                    {
                        "project": "Deck",
                        "pages": [
                            {"title": "现状判断", "content": "保留第一句正文。"},
                            {"title": "行动路径", "content": "保留第二页正文。"},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proj = base / "proj-freeze"
            self.assertEqual(_run_cli("init", str(proj), "--source", str(pages_src)).returncode, 0)
            st0 = json.loads(_run_cli("state", str(proj)).stdout)
            self.assertFalse(st0["pages"]["p01"]["input"]["copy_confirmed"])
            rev1 = st0["pages"]["p01"]["revision"]
            rev2 = st0["pages"]["p02"]["revision"]

            # Non-boolean freeze_text is rejected cleanly
            res_bad_ft, bad_ft = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_bad_freeze_type",
                    "scope": "page",
                    "freeze_text": "yes",
                    "pages": {"p01": {"revision": rev1}},
                },
                browser=True,
            )
            self.assertNotEqual(res_bad_ft.returncode, 0)
            self.assertEqual(bad_ft["code"], "invalid_feedback")

            # 1) Task WITHOUT freeze_text (defaults to False) does NOT silently freeze text
            _, fb_default = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_layout_default",
                    "scope": "deck",
                    "pages": {
                        "p01": {"revision": rev1, "layout_id": "architecture-flow", "annotations": [], "rewrite_elements": [], "feedback": ""},
                    },
                },
                browser=True,
            )
            st_def = json.loads(_run_cli("state", str(proj)).stdout)
            self.assertIs(st_def["tasks"][fb_default["task_id"]]["freeze_text"], False)

            p1_svg = proj / "slides" / "p01.svg"
            relayout_svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#0C0D11"/>\n'
                '  <text id="title" data-workbench-id="title" x="140" y="140" font-size="40" fill="#F2F4F8">现状判断</text>\n'
                '  <text id="body" data-workbench-id="body" x="140" y="280" font-size="22" fill="#B8C0D0">'
                '<tspan x="140" dy="0">保留第一句</tspan><tspan x="140" dy="32">正文。</tspan></text>\n'
                '  <text id="page_num" data-workbench-id="page_num" data-role="chrome" x="1840" y="1040" font-size="16" fill="#838C9E">01 / 02</text>\n'
                '</svg>\n'
            )
            p1_svg.write_text(
                relayout_svg.replace("</svg>", '  <text id="note_add" x="140" y="360" font-size="14" fill="#B8C0D0">补充标签</text>\n</svg>'),
                encoding="utf-8",
            )
            unfrozen_commit = _run_cli("commit", str(proj), "--page", "p01", "--task-id", fb_default["task_id"])
            self.assertEqual(unfrozen_commit.returncode, 0, unfrozen_commit.stdout + unfrozen_commit.stderr)

            # Reset to clean relayout_svg for explicit freeze_text=True testing
            p1_svg.write_text(relayout_svg, encoding="utf-8")
            ok_commit = _run_cli("commit", str(proj), "--page", "p01")
            self.assertEqual(ok_commit.returncode, 0, ok_commit.stdout + ok_commit.stderr)
            rev1_new = json.loads(ok_commit.stdout)["revision"]

            # 2) Explicit freeze_text=True task freezes text when committing with --task-id
            _, fb2 = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_layout_freeze_true",
                    "scope": "deck",
                    "freeze_text": True,
                    "pages": {
                        "p01": {"revision": rev1_new, "layout_id": "architecture-flow", "annotations": [], "rewrite_elements": [], "feedback": ""},
                    },
                },
                browser=True,
            )
            st_f2 = json.loads(_run_cli("state", str(proj)).stdout)
            self.assertIs(st_f2["tasks"][fb2["task_id"]]["freeze_text"], True)

            # Pure relayout keeping identical text passes commit with --task-id
            p1_svg.write_text(relayout_svg.replace('x="140"', 'x="160"'), encoding="utf-8")
            ok_frozen_relayout = _run_cli("commit", str(proj), "--page", "p01", "--task-id", fb2["task_id"])
            self.assertEqual(ok_frozen_relayout.returncode, 0, ok_frozen_relayout.stdout + ok_frozen_relayout.stderr)
            rev1_frozen = json.loads(ok_frozen_relayout.stdout)["revision"]

            # Adding text under explicit freeze_text=True is blocked
            p1_svg.write_text(
                relayout_svg.replace("</svg>", '  <text id="extra" x="140" y="360" font-size="14" fill="#B8C0D0">CUT-IN</text>\n</svg>'),
                encoding="utf-8",
            )
            bad_add = _run_cli("commit", str(proj), "--page", "p01", "--task-id", fb2["task_id"])
            self.assertNotEqual(bad_add.returncode, 0)
            bad_out = json.loads(bad_add.stdout)
            self.assertEqual(bad_out["code"], "text_guard_violation")
            self.assertIn("layout_only_text_added", [v["kind"] for v in bad_out["violations"]])

            # Dropping text under explicit freeze_text=True is blocked
            p1_svg.write_text(relayout_svg.replace("正文。", ""), encoding="utf-8")
            bad_del = _run_cli("commit", str(proj), "--page", "p01", "--task-id", fb2["task_id"])
            self.assertNotEqual(bad_del.returncode, 0)
            bad_del_out = json.loads(bad_del.stdout)
            self.assertEqual(bad_del_out["code"], "text_guard_violation")
            self.assertIn("layout_only_text_removed", [v["kind"] for v in bad_del_out["violations"]])

            # 3) Without passing --task-id, unrelated pending freeze_text=True task does NOT silently freeze commit
            no_tid_commit = _run_cli("commit", str(proj), "--page", "p01")
            self.assertEqual(no_tid_commit.returncode, 0, no_tid_commit.stdout + no_tid_commit.stderr)

            # Restore clean text & test resolve on scope=="deck" accepts superset results covering task pages
            p1_svg.write_text(relayout_svg, encoding="utf-8")
            rev1_restored = json.loads(_run_cli("commit", str(proj), "--page", "p01").stdout)["revision"]
            superset_res = _run_cli(
                "resolve",
                str(proj),
                "--task-id",
                fb2["task_id"],
                "--result",
                f"p01={rev1_restored}",
                "--result",
                f"p02={rev2}",
                "--note",
                "Resolved deck theme + layout",
            )
            self.assertEqual(superset_res.returncode, 0, superset_res.stdout + superset_res.stderr)

            # 4) Extra page on scope=page is still rejected
            _, fb_text = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_text_edit",
                    "scope": "page",
                    "pages": {
                        "p01": {"revision": rev1_restored, "layout_id": "architecture-flow", "feedback": "精简副标题"},
                    },
                },
                browser=True,
            )
            extra_res = _run_cli(
                "resolve",
                str(proj),
                "--task-id",
                fb_text["task_id"],
                "--result",
                f"p01={rev1_restored}",
                "--result",
                f"p02={rev2}",
                "--note",
                "extra",
            )
            self.assertNotEqual(extra_res.returncode, 0)
            self.assertIn("p02", json.loads(extra_res.stdout).get("extra_pages", []))

            p1_svg.write_text(relayout_svg.replace("保留第一句", "精简第一句"), encoding="utf-8")
            lifted = _run_cli("commit", str(proj), "--page", "p01", "--task-id", fb_text["task_id"])
            self.assertEqual(lifted.returncode, 0, lifted.stdout + lifted.stderr)

    def test_stale_task_allows_unrelated_human_edits_and_blocks_conflicting_rewrite_elements(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "proj-stale"
            self.assertEqual(_run_cli("init", str(proj), "--title", "原标题").returncode, 0)

            working = proj / "slides" / "p01.svg"
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="100" y="160" font-family="PingFang SC" font-size="44" fill="#111827">原标题</text>\n'
                '  <text id="subtitle" data-workbench-id="subtitle" x="100" y="260" font-family="PingFang SC" font-size="24" fill="#374151">原副标题</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            c1 = _run_cli("commit", str(proj), "--page", "p01")
            self.assertEqual(c1.returncode, 0, c1.stdout + c1.stderr)
            rev1 = json.loads(c1.stdout)["revision"]

            # Browser edits title first so it is in human_text_ledger
            _, ed0 = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_st_ed0",
                    "page_key": "p01",
                    "base_revision": rev1,
                    "edits": [{"element_id": "title", "kind": "text", "value": "人工初版标题"}],
                },
                browser=True,
            )
            rev2 = ed0["revision"]

            # Submit task authorizing rewrite of "title" at rev2
            _, fb1 = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_st_fb1",
                    "scope": "page",
                    "pages": {
                        "p01": {"revision": rev2, "rewrite_elements": ["title"], "feedback": "压缩标题"},
                    },
                },
                browser=True,
            )

            # While model is working, human edits UNRELATED "subtitle" in browser (advancing revision to rev3)
            _, ed_unrelated = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_st_unrelated",
                    "page_key": "p01",
                    "base_revision": rev2,
                    "edits": [{"element_id": "subtitle", "kind": "text", "value": "人工随手改副标题"}],
                },
                browser=True,
            )
            self.assertTrue(ed_unrelated["ok"])
            rev3 = ed_unrelated["revision"]
            self.assertNotEqual(rev3, rev2)

            # Model rewrites authorized "title" while keeping human's new "subtitle" -> MUST SUCCEED (no stale_task!)
            cur_svg = working.read_text(encoding="utf-8")
            self.assertIn("人工随手改副标题", cur_svg)
            working.write_text(cur_svg.replace("人工初版标题", "精简授权标题"), encoding="utf-8")
            ok_res = _run_cli("commit", str(proj), "--page", "p01", "--task-id", fb1["task_id"])
            self.assertEqual(ok_res.returncode, 0, ok_res.stdout + ok_res.stderr)
            rev4 = json.loads(ok_res.stdout)["revision"]

            # Submit second task authorizing rewrite of "title" at rev4
            _, fb2 = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_st_fb2",
                    "scope": "page",
                    "pages": {
                        "p01": {"revision": rev4, "rewrite_elements": ["title"], "feedback": "再改标题"},
                    },
                },
                browser=True,
            )

            # Human concurrently edits "title" itself -> MUST FAIL with stale_task!
            _, ed_conflict = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_st_conflict",
                    "page_key": "p01",
                    "base_revision": rev4,
                    "edits": [{"element_id": "title", "kind": "text", "value": "并发冲突标题"}],
                },
                browser=True,
            )
            self.assertTrue(ed_conflict["ok"])
            rev5 = ed_conflict["revision"]
            working.write_text(working.read_text(encoding="utf-8").replace("并发冲突标题", "模型覆盖标题"), encoding="utf-8")
            bad_conflict = _run_cli("commit", str(proj), "--page", "p01", "--task-id", fb2["task_id"])
            self.assertNotEqual(bad_conflict.returncode, 0)
            conflict_out = json.loads(bad_conflict.stdout)
            self.assertEqual(conflict_out["code"], "stale_task")
            self.assertIn("title", conflict_out.get("conflicting_elements", []))

            # Submit third task authorizing rewrite of "subtitle" at rev5, then human deletes "subtitle" -> stale_task!
            _, fb3 = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_st_fb3",
                    "scope": "page",
                    "pages": {
                        "p01": {"revision": rev5, "rewrite_elements": ["subtitle"], "feedback": "改副标题"},
                    },
                },
                browser=True,
            )
            # Reset working file cleanly before browser delete
            working.write_text(json.loads(_run_cli("get", str(proj), "--page", "p01").stdout)["svg"], encoding="utf-8")
            _, ed_del = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_st_del",
                    "page_key": "p01",
                    "base_revision": rev5,
                    "edits": [{"element_id": "subtitle", "kind": "delete"}],
                },
                browser=True,
            )
            self.assertTrue(ed_del["ok"])
            working.write_text(working.read_text(encoding="utf-8").replace("并发冲突标题", "并发冲突标题2"), encoding="utf-8")
            bad_del = _run_cli("commit", str(proj), "--page", "p01", "--task-id", fb3["task_id"])
            self.assertNotEqual(bad_del.returncode, 0)
            del_out = json.loads(bad_del.stdout)
            self.assertEqual(del_out["code"], "stale_task")
            self.assertIn("subtitle", del_out.get("conflicting_elements", []))

    def test_resolve_defaults_missing_results_to_current_head_revisions(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            pages_src = base / "two.json"
            pages_src.write_text(
                json.dumps(
                    {
                        "project": "Deck",
                        "pages": [
                            {"title": "Page One", "content": "Alpha copy."},
                            {"title": "Page Two", "content": "Beta copy."},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proj = base / "proj-resolve-default"
            self.assertEqual(_run_cli("init", str(proj), "--source", str(pages_src)).returncode, 0)
            st0 = json.loads(_run_cli("state", str(proj)).stdout)
            rev1_old = st0["pages"]["p01"]["revision"]
            rev2 = st0["pages"]["p02"]["revision"]

            # 1) Deck task on p01 + p02, advance p01, resolve WITHOUT --result/--results
            _, fb1 = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_res_fb1",
                    "scope": "deck",
                    "pages": {
                        "p01": {"revision": rev1_old, "feedback": "Polish p01"},
                        "p02": {"revision": rev2, "feedback": "Check p02"},
                    },
                },
                browser=True,
            )
            p1_svg = proj / "slides" / "p01.svg"
            p1_svg.write_text(p1_svg.read_text(encoding="utf-8").replace("Alpha copy.", "Alpha copy updated."), encoding="utf-8")
            c1 = _run_cli("commit", str(proj), "--page", "p01", "--task-id", fb1["task_id"])
            self.assertEqual(c1.returncode, 0, c1.stdout + c1.stderr)
            rev1_new = json.loads(c1.stdout)["revision"]

            res_auto = _run_cli("resolve", str(proj), "--task-id", fb1["task_id"], "--note", "Auto-bound head revisions")
            self.assertEqual(res_auto.returncode, 0, res_auto.stdout + res_auto.stderr)
            auto_out = json.loads(res_auto.stdout)
            self.assertEqual(auto_out["status"], "resolved")
            self.assertEqual(auto_out["results"], {"p01": rev1_new, "p02": rev2})
            _, st_br = _run_store(proj, {"op": "state"}, browser=True)
            self.assertEqual(st_br["tasks"][fb1["task_id"]]["results"], {"p01": rev1_new, "p02": rev2})

            # 2) Partial explicit --result honors explicit mapping and defaults omitted task pages
            _, fb2 = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_res_fb2",
                    "scope": "deck",
                    "pages": {
                        "p01": {"revision": rev1_new, "feedback": "Check p01"},
                        "p02": {"revision": rev2, "feedback": "Check p02"},
                    },
                },
                browser=True,
            )
            res_partial = _run_cli(
                "resolve", str(proj), "--task-id", fb2["task_id"],
                "--result", f"p01={rev1_old}", "--note", "Explicit p01, default p02",
            )
            self.assertEqual(res_partial.returncode, 0, res_partial.stdout + res_partial.stderr)
            self.assertEqual(json.loads(res_partial.stdout)["results"], {"p01": rev1_old, "p02": rev2})

            # 3) Single-page task rejects extra page and wrong-page revision, succeeds with zero --result
            _, fb3 = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_res_fb3",
                    "scope": "page",
                    "pages": {"p01": {"revision": rev1_new, "feedback": "Single page"}},
                },
                browser=True,
            )
            bad_extra = _run_cli("resolve", str(proj), "--task-id", fb3["task_id"], "--result", f"p02={rev2}", "--note", "bad")
            self.assertNotEqual(bad_extra.returncode, 0)
            self.assertIn("p02", json.loads(bad_extra.stdout).get("extra_pages", []))

            bad_wrong = _run_cli("resolve", str(proj), "--task-id", fb3["task_id"], "--result", f"p01={rev2}", "--note", "bad")
            self.assertNotEqual(bad_wrong.returncode, 0)
            self.assertEqual(json.loads(bad_wrong.stdout)["code"], "invalid_result")

            ok_single = _run_cli("resolve", str(proj), "--task-id", fb3["task_id"], "--note", "Default single page")
            self.assertEqual(ok_single.returncode, 0, ok_single.stdout + ok_single.stderr)
            self.assertEqual(json.loads(ok_single.stdout)["results"], {"p01": rev1_new})

    def test_page_metadata_manifests_stay_synchronized_across_order_add_delete_without_collection_managed(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            pages_src = base / "two.json"
            pages_src.write_text(
                json.dumps(
                    {
                        "project": "Deck",
                        "pages": [
                            {"title": "Page One", "content": "Alpha."},
                            {"title": "Page Two", "content": "Beta."},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proj = base / "proj-sync-meta"
            self.assertEqual(_run_cli("init", str(proj), "--source", str(pages_src)).returncode, 0)

            def _read_orders():
                head = json.loads((proj / "_internal" / "store" / "head.json").read_text(encoding="utf-8"))
                manifest = json.loads((proj / "_internal" / "manifest.json").read_text(encoding="utf-8"))
                pc = json.loads((proj / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))
                return head, head["order"], manifest["pages"], [p["page_key"] for p in pc["pages"]]

            # 1) Reorder BEFORE any add-page/delete-page must sync head, manifest, and page_content
            res_ord, _ = _run_store(
                proj,
                {"op": "reorder", "operation_id": "op_meta_ord", "order": ["p02", "p01"], "base_order": ["p01", "p02"]},
                browser=True,
            )
            self.assertEqual(res_ord.returncode, 0, res_ord.stderr)
            head, h_ord, m_ord, pc_ord = _read_orders()
            self.assertEqual(h_ord, ["p02", "p01"])
            self.assertEqual(m_ord, ["p02", "p01"])
            self.assertEqual(pc_ord, ["p02", "p01"])
            self.assertNotIn("collection_managed", head)

            # 2) add-page inserts cleanly across all three files
            p3_svg = proj / "slides" / "p03.svg"
            p3_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">'
                '<text id="t3" data-workbench-id="t3" x="80" y="100" font-size="32" fill="#111827">Page Three</text></svg>\n',
                encoding="utf-8",
            )
            res_add = _run_cli("add-page", str(proj), "--page", "p03", "--title", "Page Three", "--before", "p01")
            self.assertEqual(res_add.returncode, 0, res_add.stdout + res_add.stderr)
            head, h_ord, m_ord, pc_ord = _read_orders()
            self.assertEqual(h_ord, ["p02", "p03", "p01"])
            self.assertEqual(m_ord, ["p02", "p03", "p01"])
            self.assertEqual(pc_ord, ["p02", "p03", "p01"])
            self.assertNotIn("collection_managed", head)

            # 3) delete-page removes cleanly across all three files and unlinks working SVG
            res_del = _run_cli("delete-page", str(proj), "--page", "p02")
            self.assertEqual(res_del.returncode, 0, res_del.stdout + res_del.stderr)
            head, h_ord, m_ord, pc_ord = _read_orders()
            self.assertEqual(h_ord, ["p03", "p01"])
            self.assertEqual(m_ord, ["p03", "p01"])
            self.assertEqual(pc_ord, ["p03", "p01"])
            self.assertNotIn("collection_managed", head)
            self.assertFalse((proj / "slides" / "p02.svg").exists())

    def test_head_operations_are_bounded_without_full_receipt_bloat_and_preserve_idempotency(self):
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import board_store

        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "proj-ops-bound"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Ops Bound").returncode, 0)
            st0 = board_store.commit(proj, {"op": "state"})
            cur_rev = st0["pages"]["p01"]["revision"]

            cap = getattr(board_store, "MAX_HEAD_OPERATIONS", 128)
            first_cmd = {
                "op": "save",
                "operation_id": "op_bound_000",
                "page_key": "p01",
                "base_revision": cur_rev,
                "edits": [{"element_id": "title", "kind": "text", "value": "Edit 0"}],
            }
            first_receipt = board_store.commit(proj, first_cmd, browser=True)
            self.assertTrue(first_receipt["ok"])
            cur_rev = first_receipt["revision"]

            for idx in range(1, cap + 12):
                cmd = {
                    "op": "save",
                    "operation_id": f"op_bound_{idx:03d}",
                    "page_key": "p01",
                    "base_revision": cur_rev,
                    "edits": [{"element_id": "title", "kind": "text", "value": f"Edit {idx}"}],
                }
                res = board_store.commit(proj, cmd, browser=True)
                self.assertTrue(res["ok"])
                cur_rev = res["revision"]

            head = json.loads((proj / "_internal" / "store" / "head.json").read_text(encoding="utf-8"))
            ops = head["operations"]
            self.assertLessEqual(len(ops), cap)
            self.assertNotIn("op_bound_000", ops)
            for meta in ops.values():
                self.assertNotIn("receipt", meta)

            # Replaying pruned op_bound_000 with identical command returns exact original receipt
            replayed = board_store.commit(proj, first_cmd, browser=True)
            self.assertEqual(replayed, first_receipt)

            # Replaying pruned op_bound_000 with different command raises operation_reused
            altered = {**first_cmd, "edits": [{"element_id": "title", "kind": "text", "value": "Tampered"}]}
            with self.assertRaises(board_store.StoreError) as ctx:
                board_store.commit(proj, altered, browser=True)
            self.assertEqual(ctx.exception.code, "operation_reused")

    def test_human_changes_reports_style_and_image_geometry_edits_and_strips_conflicting_inline_style(self):
        import xml.etree.ElementTree as ET

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "proj-style-geom"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Style Geom").returncode, 0)
            img = root / "hero.png"
            img.write_bytes(_png_bytes(160, 100, (0x22, 0x44, 0x66)))
            self.assertEqual(_run_cli("asset", "add", str(proj), str(img), "--id", "hero", "--page", "p01").returncode, 0)

            working = proj / "slides" / "p01.svg"
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="styled_txt" data-workbench-id="styled_txt" x="120" y="160" font-family="PingFang SC" font-weight="400" style="fill: #111827; font-size: 24px; letter-spacing: 0.5px">Styled Title</text>\n'
                '  <image id="hero_img" data-workbench-id="hero_img" x="120" y="300" width="480" height="300" preserveAspectRatio="xMidYMid slice" href="../_internal/source/assets/hero.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            c1 = _run_cli("commit", str(proj), "--page", "p01")
            self.assertEqual(c1.returncode, 0, c1.stdout + c1.stderr)
            r_model = json.loads(c1.stdout)["revision"]

            res_ed, ed = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_sg_1",
                    "page_key": "p01",
                    "base_revision": r_model,
                    "edits": [
                        {
                            "element_id": "styled_txt",
                            "kind": "attributes",
                            "attributes": {"fill": "#E24B2B", "font-size": "36", "font-weight": "700"},
                        },
                        {
                            "element_id": "hero_img",
                            "kind": "attributes",
                            "attributes": {"x": "200", "y": "340", "width": "640", "height": "400"},
                        },
                        {
                            "element_id": "hero_img",
                            "kind": "image",
                            "preserve_aspect_ratio": "xMidYMid meet",
                        },
                    ],
                },
                browser=True,
            )
            self.assertEqual(res_ed.returncode, 0, res_ed.stdout + res_ed.stderr)
            r_h1 = ed["revision"]

            # Inline style conflicts stripped while preserving non-conflicting declarations; inline_svg stays updated
            _, got = _run_store(proj, {"op": "get", "page_key": "p01"}, browser=True)
            stored_tree = ET.fromstring(got["svg"])
            stored_txt = next(n for n in stored_tree.iter() if n.get("data-workbench-id") == "styled_txt")
            self.assertEqual(stored_txt.get("fill"), "#E24B2B")
            self.assertEqual(stored_txt.get("font-size"), "36")
            self.assertEqual(stored_txt.get("font-weight"), "700")
            self.assertIn("letter-spacing: 0.5px", stored_txt.get("style", ""))
            self.assertNotIn("fill:", stored_txt.get("style", ""))
            self.assertNotIn("font-size:", stored_txt.get("style", ""))

            inline_tree = ET.fromstring(got["inline_svg"])
            inline_txt = next(n for n in inline_tree.iter() if n.get("data-review-id") == "styled_txt")
            self.assertEqual(inline_txt.get("fill"), "#E24B2B")
            self.assertEqual(inline_txt.get("font-size"), "36")
            self.assertEqual(inline_txt.get("font-weight"), "700")

            # Net human_changes reports style_changes and image_geometry_changes with element_id
            _, fb = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_sg_fb",
                    "scope": "page",
                    "pages": {"p01": {"revision": r_h1, "feedback": "Keep edits"}},
                },
                browser=True,
            )
            st = json.loads(_run_cli("state", str(proj)).stdout)
            hc = st["tasks"][fb["task_id"]]["pages"]["p01"]["human_changes"]
            self.assertTrue(hc["has_changes"])
            self.assertEqual(
                hc["style_changes"],
                [
                    {
                        "element_id": "styled_txt",
                        "tag": "text",
                        "before": {"font-size": "24px", "font-weight": "400", "fill": "#111827"},
                        "after": {"font-size": "36", "font-weight": "700", "fill": "#E24B2B"},
                    }
                ],
            )
            self.assertEqual(
                hc["image_geometry_changes"],
                [
                    {
                        "element_id": "hero_img",
                        "before": {
                            "x": "120",
                            "y": "300",
                            "width": "480",
                            "height": "300",
                            "preserveAspectRatio": "xMidYMid slice",
                        },
                        "after": {
                            "x": "200",
                            "y": "340",
                            "width": "640",
                            "height": "400",
                            "preserveAspectRatio": "xMidYMid meet",
                        },
                    }
                ],
            )

    def test_multiline_text_lines_dy_step_matches_workbench_explicit_dy_y_delta_and_1_35x(self):
        import xml.etree.ElementTree as ET

        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "proj-dy"
            self.assertEqual(_run_cli("init", str(proj), "--title", "DY Test").returncode, 0)
            working = proj / "slides" / "p01.svg"
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <text id="t_single" data-workbench-id="t_single" x="100" y="120" style="font-size: 20px" fill="#111827">One</text>\n'
                '  <text id="t_abs_y" data-workbench-id="t_abs_y" x="100" y="200" font-size="24" fill="#111827">'
                '<tspan x="100" y="200">L1</tspan><tspan x="100" y="242">L2</tspan></text>\n'
                '  <text id="t_explicit_dy" data-workbench-id="t_explicit_dy" x="100" y="340" font-size="24" fill="#111827">'
                '<tspan x="100" dy="0">A</tspan><tspan x="100" dy="38">B</tspan></text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rev0 = json.loads(_run_cli("commit", str(proj), "--page", "p01").stdout)["revision"]
            res_ed, ed = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_dy_1",
                    "page_key": "p01",
                    "base_revision": rev0,
                    "edits": [
                        {"element_id": "t_single", "kind": "text_lines", "lines": ["One", "Two"]},
                        {"element_id": "t_abs_y", "kind": "text_lines", "lines": ["L1", "L2", "L3"]},
                        {"element_id": "t_explicit_dy", "kind": "text_lines", "lines": ["A", "B", "C"]},
                    ],
                },
                browser=True,
            )
            self.assertEqual(res_ed.returncode, 0, res_ed.stdout + res_ed.stderr)
            _, got = _run_store(proj, {"op": "get", "page_key": "p01"}, browser=True)
            tree = ET.fromstring(got["svg"])

            def _tspans(eid):
                node = next(n for n in tree.iter() if n.get("data-workbench-id") == eid)
                return [c for c in list(node) if c.tag.split("}")[-1] == "tspan"]

            s_spans = _tspans("t_single")
            self.assertEqual([s.get("dy") for s in s_spans], ["0", "27"])

            y_spans = _tspans("t_abs_y")
            self.assertEqual(y_spans[2].get("dy"), "42")
            self.assertIsNone(y_spans[2].get("y"))

            d_spans = _tspans("t_explicit_dy")
            self.assertEqual(d_spans[2].get("dy"), "38")

    def test_deferred_visual_audit_allows_extra_pages_on_page_resolve_and_clears_pending(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            pages_src = base / "two.json"
            pages_src.write_text(
                json.dumps(
                    {
                        "project": "Deck",
                        "pages": [
                            {"title": "Page One", "content": "Alpha copy."},
                            {"title": "Page Two", "content": "Beta copy."},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proj = base / "proj-audit"
            self.assertEqual(_run_cli("init", str(proj), "--source", str(pages_src)).returncode, 0)
            self.assertEqual(_run_cli("theme", "apply", str(proj), "--theme-id", "editorial-wireframe").returncode, 0)

            # Instant reskin via browser apply_theme sets theme_visual_audit.pending = True
            _, reskin = _run_store(
                proj,
                {"op": "apply_theme", "operation_id": "op_reskin_audit", "theme_id": "dark-cockpit"},
                browser=True,
            )
            self.assertTrue(reskin["ok"], reskin)
            st1 = json.loads(_run_cli("state", str(proj)).stdout)
            self.assertTrue(st1["theme_visual_audit"]["pending"])
            self.assertEqual(st1["theme_visual_audit"]["to_theme"], "dark-cockpit")
            rev1 = st1["pages"]["p01"]["revision"]
            rev2 = st1["pages"]["p02"]["revision"]

            # 1) Normal single-page resolve WITHOUT --audit-done rejects extra out-of-scope pages and leaves pending=True
            _, fb_plain = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_fb_plain",
                    "scope": "page",
                    "pages": {"p01": {"revision": rev1, "feedback": "Fix typo", "annotations": [], "rewrite_elements": []}},
                },
                browser=True,
            )
            res_extra_rejected = _run_cli(
                "resolve",
                str(proj),
                "--task-id",
                fb_plain["task_id"],
                "--result",
                f"p01={rev1}",
                "--result",
                f"p02={rev2}",
                "--note",
                "Extra page without --audit-done",
            )
            self.assertNotEqual(res_extra_rejected.returncode, 0)

            res_plain = _run_cli(
                "resolve",
                str(proj),
                "--task-id",
                fb_plain["task_id"],
                "--result",
                f"p01={rev1}",
                "--note",
                "Fixed p01 only",
            )
            self.assertEqual(res_plain.returncode, 0, res_plain.stdout + res_plain.stderr)
            st_mid = json.loads(_run_cli("state", str(proj)).stdout)
            self.assertTrue(st_mid["theme_visual_audit"]["pending"])

            # 2) Explicit --audit-done allows resolving both p01 and audited p02, and clears pending
            _, fb_audit = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_fb_audit",
                    "scope": "page",
                    "pages": {"p01": {"revision": rev1, "feedback": "Tune contrast", "annotations": [], "rewrite_elements": []}},
                },
                browser=True,
            )
            res = _run_cli(
                "resolve",
                str(proj),
                "--task-id",
                fb_audit["task_id"],
                "--result",
                f"p01={rev1}",
                "--result",
                f"p02={rev2}",
                "--note",
                "Fixed p01 and audited p02 after dark-cockpit reskin",
                "--audit-done",
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            st2 = json.loads(_run_cli("state", str(proj)).stdout)
            self.assertFalse(st2["theme_visual_audit"]["pending"])


class SessionLeaseAndWaitTests(unittest.TestCase):
    def _wait_for_lease(self, proj, expected_session, timeout=4.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            res, st = _run_store(proj, {"op": "lease"}, browser=True)
            lease = st.get("session_lease") or {}
            if res.returncode == 0 and lease.get("connected") and lease.get("session_id") == expected_session:
                return lease
            time.sleep(0.05)
        self.fail(f"Timed out waiting for session_lease {expected_session}")

    def test_wait_receives_feedback_task_and_export_wakeup_and_timeout(self):
        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "wait-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Wait Test").returncode, 0)
            st0 = json.loads(_run_cli("state", str(proj)).stdout)
            rev1 = st0["pages"]["p01"]["revision"]
            self.assertFalse((st0.get("session_lease") or {}).get("connected"))

            # 1) Start wait listener and deliver feedback task
            proc = subprocess.Popen(
                [sys.executable, str(BOARD_CLI), "wait", str(proj), "--session", "sess_alpha_1234", "--timeout", "6000", "--poll", "40"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                lease = self._wait_for_lease(proj, "sess_alpha_1234")
                self.assertTrue(lease["waiter"])
                self.assertEqual(lease["short_id"], "sess_alp")

                _, fb = _run_store(
                    proj,
                    {
                        "op": "feedback",
                        "operation_id": "op_wait_fb_1",
                        "scope": "page",
                        "pages": {"p01": {"revision": rev1, "feedback": "Tighten layout", "annotations": [], "rewrite_elements": []}},
                    },
                    browser=True,
                )
                self.assertTrue(fb["ok"])
                stdout, stderr = proc.communicate(timeout=5)
                self.assertEqual(proc.returncode, 0, stderr)
                evt = json.loads(stdout)
                self.assertTrue(evt["ok"])
                self.assertEqual(evt["event"], "task")
                self.assertEqual(evt["task"]["task_id"], fb["task_id"])
                self.assertIn("theme_visual_audit", evt)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=3)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

            # 2) Start wait listener and deliver browser export snapshot wakeup
            proc2 = subprocess.Popen(
                [sys.executable, str(BOARD_CLI), "wait", str(proj), "--session", "sess_alpha_1234", "--timeout", "6000", "--poll", "40"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                self._wait_for_lease(proj, "sess_alpha_1234")
                _, snap = _run_store(proj, {"op": "snapshot", "operation_id": "op_wait_snap_1", "purpose": "board"}, browser=True)
                self.assertTrue(snap["ok"])
                stdout2, stderr2 = proc2.communicate(timeout=5)
                self.assertEqual(proc2.returncode, 0, stderr2)
                evt2 = json.loads(stdout2)
                self.assertTrue(evt2["ok"])
                self.assertEqual(evt2["event"], "export")
                self.assertEqual(evt2["export"]["snapshot_id"], snap["snapshot_id"])
                self.assertEqual(evt2["export"]["format"], "pptx")
            finally:
                if proc2.poll() is None:
                    proc2.kill()
                    proc2.wait(timeout=3)
                if proc2.stdout:
                    proc2.stdout.close()
                if proc2.stderr:
                    proc2.stderr.close()

            # 3) Timeout exits 0 cleanly and clears waiter online state
            res_to = _run_cli("wait", str(proj), "--session", "sess_timeout", "--timeout", "120", "--poll", "30")
            self.assertEqual(res_to.returncode, 0, res_to.stderr)
            evt_to = json.loads(res_to.stdout)
            self.assertEqual(evt_to["event"], "timeout")
            st_after = json.loads(_run_cli("state", str(proj)).stdout)
            self.assertFalse((st_after.get("session_lease") or {}).get("waiter"))

    def test_wait_superseded_by_new_session_and_dsh_surface_only(self):
        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "sup-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Supersede Test").returncode, 0)

            p_old = subprocess.Popen(
                [sys.executable, str(BOARD_CLI), "wait", str(proj), "--session", "sess_old", "--timeout", "6000", "--poll", "40"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            p_new = None
            try:
                self._wait_for_lease(proj, "sess_old")
                p_new = subprocess.Popen(
                    [sys.executable, str(BOARD_CLI), "wait", str(proj), "--session", "sess_new", "--timeout", "6000", "--poll", "40"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                out_old, err_old = p_old.communicate(timeout=5)
                self.assertEqual(p_old.returncode, 0, err_old)
                evt_old = json.loads(out_old)
                self.assertEqual(evt_old["event"], "superseded")
                self.assertEqual(evt_old["taken_by"], "sess_new")
                self.assertEqual(evt_old["superseded_by"], "sess_new")

                # DSH review --surface-only supersedes sess_new
                self._wait_for_lease(proj, "sess_new")
                rev_res = _run_cli("review", str(proj), "--surface-only")
                self.assertEqual(rev_res.returncode, 0, rev_res.stdout + rev_res.stderr)
                out_new, err_new = p_new.communicate(timeout=5)
                self.assertEqual(p_new.returncode, 0, err_new)
                evt_new = json.loads(out_new)
                self.assertEqual(evt_new["event"], "superseded")
                self.assertEqual(evt_new["taken_by"], "dsh-sidebar")
                self.assertEqual(evt_new["superseded_by"], "dsh-sidebar")
            finally:
                for p in (p_old, p_new):
                    if p is not None and p.poll() is None:
                        p.kill()
                        p.wait(timeout=3)
                    if p is not None and p.stdout:
                        p.stdout.close()
                    if p is not None and p.stderr:
                        p.stderr.close()

    def test_state_and_wait_include_net_human_changes_summary(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "hc-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Revision A").returncode, 0)

            old_img = root / "old.png"
            new_img = root / "new.png"
            old_img.write_bytes(_png_bytes(160, 100, (0x11, 0x22, 0x33)))
            new_img.write_bytes(_png_bytes(160, 100, (0xAA, 0xBB, 0xCC)))
            self.assertEqual(_run_cli("asset", "add", str(proj), str(old_img), "--id", "hero", "--page", "p01").returncode, 0)
            uploads_dir = proj / "_internal" / "uploads"
            uploads_dir.mkdir(parents=True, exist_ok=True)
            (uploads_dir / "new.png").write_bytes(new_img.read_bytes())

            working = proj / "slides" / "p01.svg"
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <text id="title" data-workbench-id="title" x="120" y="160" font-size="44" font-family="PingFang SC" fill="#111827">Revision A</text>\n'
                '  <text id="subtitle" data-workbench-id="subtitle" x="120" y="240" font-size="24" font-family="PingFang SC" fill="#475569">Moved Block</text>\n'
                '  <image id="hero_img" data-workbench-id="hero_img" x="120" y="300" width="480" height="300" preserveAspectRatio="xMidYMid slice" href="../_internal/source/assets/hero.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            res_commit = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertEqual(res_commit.returncode, 0, res_commit.stdout + res_commit.stderr)
            r_model = json.loads(res_commit.stdout)["revision"]

            # Browser edit 1: text A -> B and drag translate(0, 20)
            _, s1 = _run_store(
                proj,
                {
                    "op": "save",
                    "operation_id": "op_hc_1",
                    "page_key": "p01",
                    "base_revision": r_model,
                    "edits": [
                        {"element_id": "title", "kind": "text", "value": "Revision B"},
                        {"element_id": "subtitle", "kind": "attributes", "attributes": {"transform": "translate(0, 20)"}},
                    ],
                },
                browser=True,
            )
            self.assertTrue(s1["ok"])
            r_h1 = s1["revision"]

            # Browser edit 2: text B -> C, drag translate(0, 74), and image asset swap
            _, s2 = _run_store(
                proj,
                {
                    "op": "save",
                    "operation_id": "op_hc_2",
                    "page_key": "p01",
                    "base_revision": r_h1,
                    "edits": [
                        {"element_id": "title", "kind": "text", "value": "Revision C"},
                        {"element_id": "subtitle", "kind": "attributes", "attributes": {"transform": "translate(0, 74)"}},
                        {"element_id": "hero_img", "kind": "image", "asset_rel": "_internal/uploads/new.png"},
                    ],
                },
                browser=True,
            )
            self.assertTrue(s2["ok"])
            r_h2 = s2["revision"]

            proc = subprocess.Popen(
                [sys.executable, str(BOARD_CLI), "wait", str(proj), "--session", "sess_hc_wait", "--timeout", "6000", "--poll", "40"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                self._wait_for_lease(proj, "sess_hc_wait")
                _, fb = _run_store(
                    proj,
                    {
                        "op": "feedback",
                        "operation_id": "op_hc_fb",
                        "scope": "page",
                        "pages": {"p01": {"revision": r_h2, "feedback": "Polish alignment", "annotations": [], "rewrite_elements": []}},
                    },
                    browser=True,
                )
                self.assertTrue(fb["ok"])
                out_wait, err_wait = proc.communicate(timeout=5)
                self.assertEqual(proc.returncode, 0, err_wait)
                evt = json.loads(out_wait)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=3)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()

            st = json.loads(_run_cli("state", str(proj)).stdout)
            _, st_browser = _run_store(proj, {"op": "state"}, browser=True)
            state_hc = st["tasks"][fb["task_id"]]["pages"]["p01"]["human_changes"]
            browser_hc = st_browser["tasks"][fb["task_id"]]["pages"]["p01"]["human_changes"]
            wait_hc = evt["task"]["pages"]["p01"]["human_changes"]
            self.assertEqual(state_hc, wait_hc)
            self.assertEqual(browser_hc, wait_hc)
            self.assertEqual(wait_hc["base_revision"], r_model)
            self.assertEqual(wait_hc["target_revision"], r_h2)
            self.assertTrue(wait_hc["has_changes"])
            self.assertEqual(wait_hc["text_edits"], [{"element_id": "title", "before": "Revision A", "after": "Revision C"}])
            self.assertEqual(
                wait_hc["transform_changes"],
                [{"element_id": "subtitle", "tag": "text", "before_transform": "", "after_transform": "translate(0, 74)"}],
            )
            self.assertEqual(len(wait_hc["asset_swaps"]), 1)
            self.assertEqual(wait_hc["asset_swaps"][0]["element_id"], "hero_img")
            self.assertNotEqual(wait_hc["asset_swaps"][0]["before_sha256"], wait_hc["asset_swaps"][0]["after_sha256"])

    def test_wait_wakes_immediately_on_preexisting_unacknowledged_events_and_skips_idle_rehashing(self):
        from unittest.mock import patch

        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import board_store
        import board_wait

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "wait-race-perf"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Race Perf").returncode, 0)
            st0 = json.loads(_run_cli("state", str(proj)).stdout)
            rev0 = st0["pages"]["p01"]["revision"]

            # Make a browser edit so human_changes is non-empty when enriched
            _, ed = _run_store(
                proj,
                {
                    "op": "save",
                    "operation_id": "op_wp_ed",
                    "page_key": "p01",
                    "base_revision": rev0,
                    "edits": [{"element_id": "title", "kind": "text", "value": "Race Perf Edited"}],
                },
                browser=True,
            )
            self.assertTrue(ed["ok"])
            rev1 = ed["revision"]

            # 1) Task submitted BEFORE wait attaches -> wakes immediately with enriched human_changes!
            _, fb1 = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_wp_fb1",
                    "scope": "page",
                    "pages": {"p01": {"revision": rev1, "feedback": "Submitted before wait"}},
                },
                browser=True,
            )
            self.assertTrue(fb1["ok"])

            t0 = time.monotonic()
            res_w1 = _run_cli("wait", str(proj), "--session", "sess_race_1", "--timeout", "3000", "--poll", "25")
            elapsed_w1 = time.monotonic() - t0
            self.assertEqual(res_w1.returncode, 0, res_w1.stdout + res_w1.stderr)
            evt1 = json.loads(res_w1.stdout)
            self.assertEqual(evt1["event"], "task")
            self.assertEqual(evt1["task"]["task_id"], fb1["task_id"])
            self.assertTrue(evt1["task"]["pages"]["p01"]["human_changes"]["has_changes"])
            self.assertLess(elapsed_w1, 2.5)

            # Second wait does NOT re-deliver already-acknowledged fb1
            res_w1_again = _run_cli("wait", str(proj), "--session", "sess_race_1b", "--timeout", "120", "--poll", "25")
            self.assertEqual(res_w1_again.returncode, 0, res_w1_again.stderr)
            self.assertEqual(json.loads(res_w1_again.stdout)["event"], "timeout")

            # 2) Export request submitted BEFORE wait attaches -> wakes immediately, then acknowledged
            _, snap1 = _run_store(
                proj,
                {"op": "snapshot", "operation_id": "op_wp_snap1", "purpose": "board"},
                browser=True,
            )
            self.assertTrue(snap1["ok"])
            res_w2 = _run_cli("wait", str(proj), "--session", "sess_race_2", "--timeout", "3000", "--poll", "25")
            self.assertEqual(res_w2.returncode, 0, res_w2.stdout + res_w2.stderr)
            evt2 = json.loads(res_w2.stdout)
            self.assertEqual(evt2["event"], "export")
            self.assertEqual(evt2["export"]["snapshot_id"], snap1["snapshot_id"])

            res_w2_again = _run_cli("wait", str(proj), "--session", "sess_race_2b", "--timeout", "120", "--poll", "25")
            self.assertEqual(res_w2_again.returncode, 0, res_w2_again.stderr)
            self.assertEqual(json.loads(res_w2_again.stdout)["event"], "timeout")

            # 3) Explicit --after now suppresses pre-existing unacknowledged task without losing it
            _, fb2 = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_wp_fb2",
                    "scope": "page",
                    "pages": {"p01": {"revision": rev1, "feedback": "Filtered by after"}},
                },
                browser=True,
            )
            res_after = _run_cli("wait", str(proj), "--session", "sess_after", "--after", "now", "--timeout", "120", "--poll", "25")
            self.assertEqual(res_after.returncode, 0, res_after.stdout + res_after.stderr)
            self.assertEqual(json.loads(res_after.stdout)["event"], "timeout")

            # Without --after now, fb2 wakes immediately
            res_fb2 = _run_cli("wait", str(proj), "--session", "sess_after_2", "--timeout", "3000", "--poll", "25")
            self.assertEqual(res_fb2.returncode, 0, res_fb2.stdout + res_fb2.stderr)
            self.assertEqual(json.loads(res_fb2.stdout)["task"]["task_id"], fb2["task_id"])

            # 4) Idle polling with unchanged head.json (even with pending tasks in store) does ZERO XML/revision hashing
            rev_calls = 0
            hc_calls = 0
            snap_calls = 0
            real_rev_record = board_store.revision_record
            real_summarize = board_store.summarize_human_changes
            real_read_wait = board_wait.read_wait_snapshot

            def counting_rev(*args, **kwargs):
                nonlocal rev_calls
                rev_calls += 1
                return real_rev_record(*args, **kwargs)

            def counting_hc(*args, **kwargs):
                nonlocal hc_calls
                hc_calls += 1
                return real_summarize(*args, **kwargs)

            def counting_read_wait(*args, **kwargs):
                nonlocal snap_calls
                snap_calls += 1
                return real_read_wait(*args, **kwargs)

            with patch.object(board_store, "revision_record", side_effect=counting_rev), \
                 patch.object(board_store, "summarize_human_changes", side_effect=counting_hc), \
                 patch.object(board_wait, "read_wait_snapshot", side_effect=counting_read_wait):
                evt_idle = board_wait.wait_for_board_event(
                    proj,
                    session_id="sess_idle_perf",
                    timeout_ms=220,
                    poll_ms=25,
                )
            self.assertEqual(evt_idle["event"], "timeout")
            self.assertEqual(rev_calls, 0, f"Idle wait must not hash/read revisions, got {rev_calls}")
            self.assertEqual(hc_calls, 0, f"Idle wait must not compute human_changes, got {hc_calls}")
            self.assertLessEqual(snap_calls, 1, f"Idle wait must guard polling on head.json stat, got {snap_calls} reads")

            # 5) Lazy human_changes runs ONLY once for the newly woken task (not for fb1/fb2)
            _, fb3 = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_wp_fb3",
                    "scope": "page",
                    "pages": {"p01": {"revision": rev1, "feedback": "Lazy wake check"}},
                },
                browser=True,
            )
            hc_calls = 0
            with patch.object(board_store, "summarize_human_changes", side_effect=counting_hc):
                evt_lazy = board_wait.wait_for_board_event(
                    proj,
                    session_id="sess_lazy_perf",
                    timeout_ms=1000,
                    poll_ms=25,
                )
            self.assertEqual(evt_lazy["event"], "task")
            self.assertEqual(evt_lazy["task"]["task_id"], fb3["task_id"])
            self.assertEqual(hc_calls, 1, f"Expected lazy human_changes once for woken task, got {hc_calls}")

    def test_allowed_image_extensions_and_atomic_hash_helpers_are_unified_across_intake_store_and_validation(self):
        from PIL import Image
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import board_store
        import check_svg
        import intake
        from lib import common

        self.assertEqual(common.ALLOWED_IMAGE_EXTENSIONS, (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"))
        self.assertIs(board_store.ALLOWED_IMAGE_EXTENSIONS, common.ALLOWED_IMAGE_EXTENSIONS)
        self.assertEqual(set(intake.IMAGE_SUFFIXES), set(common.ALLOWED_IMAGE_EXTENSIONS))
        self.assertIs(board_store.atomic, common.atomic_bytes)
        self.assertIs(board_store.digest, common.sha256_bytes)

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)

            # 1) Flat image folder containing only .bmp (unsupported by store) is rejected by intake
            bmp_only_dir = root / "bmp_only"
            bmp_only_dir.mkdir()
            Image.new("RGB", (20, 20), (10, 20, 30)).save(bmp_only_dir / "legacy.bmp", format="BMP")
            res_bmp = _run_cli("init", str(root / "proj-bmp"), "--source", str(bmp_only_dir))
            self.assertNotEqual(res_bmp.returncode, 0, res_bmp.stdout)

            # 2) Flat image folder with .png + .bmp only ingests the allowed .png
            mixed_dir = root / "mixed"
            mixed_dir.mkdir()
            Image.new("RGB", (40, 20), (10, 20, 30)).save(mixed_dir / "ok.png", format="PNG")
            Image.new("RGB", (40, 20), (40, 50, 60)).save(mixed_dir / "skip.bmp", format="BMP")
            proj = root / "proj-mixed"
            res_ok = _run_cli("init", str(proj), "--source", str(mixed_dir))
            self.assertEqual(res_ok.returncode, 0, res_ok.stdout + res_ok.stderr)
            assets_doc = json.loads((proj / "_internal" / "source" / "source_assets.json").read_text(encoding="utf-8"))
            self.assertEqual([a["original_ref"] for a in assets_doc["assets"]], ["ok.png"])

            # 3) check_svg rejects local <image> with unsupported extension (.bmp) consistent with store
            bmp_asset = proj / "_internal" / "source" / "assets" / "bad.bmp"
            Image.new("RGB", (40, 20), (10, 20, 30)).save(bmp_asset, format="BMP")
            bad_svg = proj / "slides" / "p01.svg"
            bad_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <image id="bmp_img" x="100" y="200" width="200" height="100" preserveAspectRatio="xMidYMid meet" href="../_internal/source/assets/bad.bmp"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep = check_svg.validate_file(bad_svg)
            self.assertEqual(rep["status"], "fail", rep["issues"])
            err_codes = [i["code"] for i in rep["issues"] if i["severity"] == "error"]
            self.assertTrue(any("IMAGE" in code for code in err_codes), rep["issues"])

    def test_wait_does_not_miss_wakeup_on_concurrent_head_update_during_read(self):
        from unittest.mock import patch
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import board_store
        import board_wait

        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "wait-toctou"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Wait TOCTOU").returncode, 0)
            st = json.loads(_run_cli("state", str(proj)).stdout)
            rev1 = st["pages"]["p01"]["revision"]

            real_read_wait = board_wait.read_wait_snapshot
            injected_task_id = {}
            call_count = 0

            def racing_read_wait(*args, **kwargs):
                nonlocal call_count
                call_count += 1
                snap = real_read_wait(*args, **kwargs)
                if call_count == 1:
                    # Simulate a concurrent browser feedback write landing between read and stat update
                    fb = board_store.commit(
                        proj,
                        {
                            "op": "feedback",
                            "operation_id": "op_toctou_race",
                            "scope": "page",
                            "pages": {"p01": {"revision": rev1, "feedback": "Concurrent wake task"}},
                        },
                        browser=True,
                    )
                    injected_task_id["id"] = fb["task_id"]
                return snap

            with patch.object(board_wait, "read_wait_snapshot", side_effect=racing_read_wait):
                evt = board_wait.wait_for_board_event(
                    proj,
                    session_id="sess_toctou",
                    timeout_ms=600,
                    poll_ms=20,
                )
            self.assertEqual(evt["event"], "task", f"Waiter missed concurrent wakeup during read: {evt}")
            self.assertEqual(evt["task"]["task_id"], injected_task_id["id"])

    def test_state_handles_missing_or_damaged_historical_revision_without_swallowing_other_errors(self):
        import shutil
        from unittest.mock import patch
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import board_store

        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "missing-rev-enrich"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Enrich Fallback").returncode, 0)
            st0 = json.loads(_run_cli("state", str(proj)).stdout)
            rev1 = st0["pages"]["p01"]["revision"]

            # Create a pending feedback task referencing rev1, then advance head so rev1 is historical
            _, fb = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_hist_fb",
                    "scope": "page",
                    "pages": {"p01": {"revision": rev1, "feedback": "Polish layout"}},
                },
                browser=True,
            )
            tid = fb["task_id"]

            # 1) Remove page.svg inside rev1 -> FileNotFoundError path
            rev1_dir = proj / "_internal" / "store" / "revisions" / rev1
            (rev1_dir / "page.svg").unlink()
            res_missing_svg = _run_cli("state", str(proj))
            self.assertEqual(res_missing_svg.returncode, 0, res_missing_svg.stdout + res_missing_svg.stderr)
            st_missing_svg = json.loads(res_missing_svg.stdout)
            hc1 = st_missing_svg["tasks"][tid]["pages"]["p01"]["human_changes"]
            self.assertFalse(hc1["has_changes"])
            self.assertEqual(hc1["target_revision"], rev1)

            # 2) Remove entire rev1 directory -> StoreError("damaged_revision") path
            shutil.rmtree(rev1_dir)
            res_missing_dir = _run_cli("state", str(proj))
            self.assertEqual(res_missing_dir.returncode, 0, res_missing_dir.stdout + res_missing_dir.stderr)
            st_missing_dir = json.loads(res_missing_dir.stdout)
            hc2 = st_missing_dir["tasks"][tid]["pages"]["p01"]["human_changes"]
            self.assertFalse(hc2["has_changes"])
            self.assertEqual(hc2["target_revision"], rev1)

            # 3) Unrelated StoreError MUST NOT be swallowed
            with patch.object(
                board_store,
                "summarize_human_changes",
                side_effect=board_store.StoreError("lock_timeout", "simulated unrelated failure"),
            ):
                with self.assertRaises(board_store.StoreError) as ctx:
                    board_store.commit(proj, {"op": "state"})
                self.assertEqual(ctx.exception.code, "lock_timeout")




