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
        for sub in ("init", "state", "get", "add-page", "delete-page", "update-copy", "sync-upstream", "asset", "commit", "resolve", "slot", "check", "review", "export", "template", "wait"):
            sub_help = _run_cli(sub, "--help")
            self.assertEqual(sub_help.returncode, 0, f"{sub} --help failed: {sub_help.stderr}")

    def test_single_page_title_quick_init_and_browser_state_get(self):
        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "arch-board"
            res = _run_cli("init", str(proj), "--title", "Agent Architecture", "--width", "1200", "--height", "900")
            self.assertEqual(res.returncode, 0, res.stderr)

            working_svg = proj / "slides" / "p01.svg"
            self.assertTrue(working_svg.is_file())
            self.assertIn("Agent Architecture", working_svg.read_text(encoding="utf-8"))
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

    def test_multi_section_markdown_and_image_folder_intake(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            md = root / "deck.md"
            md.write_text(
                "# 季度复盘\n\n## 核心结论\n\n增长 42%。\n\n## 下一步行动\n\n聚焦高复购渠道。\n",
                encoding="utf-8",
            )
            proj_md = root / "proj-md"
            res = _run_cli("init", str(proj_md), "--source", str(md))
            self.assertEqual(res.returncode, 0, res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data["order"], ["p01", "p02"])
            self.assertTrue((proj_md / "slides" / "p01.svg").is_file())
            self.assertTrue((proj_md / "slides" / "p02.svg").is_file())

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

    def test_markdown_code_masking_path_containment_and_root_relative_docx_images(self):
        import zipfile

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            outside_png = root / "outside_secret.png"
            outside_png.write_bytes(_png_bytes(48, 48, (0xEE, 0x11, 0x22)))

            doc_dir = root / "docs"
            assets_dir = doc_dir / "assets"
            assets_dir.mkdir(parents=True)
            real_png = assets_dir / "valid_chart.png"
            real_png_bytes = _png_bytes(64, 36, (0x11, 0x88, 0xCC))
            real_png.write_bytes(real_png_bytes)

            # 1) Markdown with frontmatter, backtick/tilde fences, and single/multi-backtick inline code image syntax
            md_code = doc_dir / "guide.md"
            md_code.write_text(
                "---\n"
                "title: Intake Guide\n"
                "example: \"![fm_ghost](missing_fm.png)\"\n"
                "---\n\n"
                "# Markdown 导入规范\n\n"
                "行内代码示例 `![alt](demo.png)` 以及双反引号 ``![alt2](../outside_secret.png)`` 均原样保留。\n\n"
                "```markdown\n"
                "![fenced_demo](demo_in_fence.png)\n"
                "```\n\n"
                "~~~\n"
                "![tilde_demo](/nonexistent/tilde.png)\n"
                "~~~\n\n"
                "![真实图表](assets/valid_chart.png)\n",
                encoding="utf-8",
            )
            proj_code = root / "proj-md-code"
            res_code = _run_cli("init", str(proj_code), "--source", str(md_code))
            self.assertEqual(res_code.returncode, 0, res_code.stdout + res_code.stderr)
            sa_code = json.loads((proj_code / "_internal" / "source" / "source_assets.json").read_text(encoding="utf-8"))
            self.assertEqual(sa_code["image_count"], 1)
            self.assertEqual(sa_code["assets"][0]["sha256"], _sha256_bytes(real_png_bytes))
            norm_md = (proj_code / "_internal" / "source" / "source.md").read_text(encoding="utf-8")
            self.assertIn("`![alt](demo.png)`", norm_md)
            self.assertIn("![fenced_demo](demo_in_fence.png)", norm_md)
            starter_svg = (proj_code / "slides" / "p01.svg").read_text(encoding="utf-8")
            self.assertIn("![alt](demo.png)", starter_svg)

            # 2) External image paths escaping source document directory must be hard-rejected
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

            for idx, (label, img_tag) in enumerate(escape_cases):
                bad_md = doc_dir / f"bad_{label}.md"
                bad_md.write_text(f"# Escape {label}\n\n{img_tag}\n", encoding="utf-8")
                bad_proj = root / f"proj-escape-{idx}"
                res_bad = _run_cli("init", str(bad_proj), "--source", str(bad_md))
                self.assertNotEqual(res_bad.returncode, 0, f"{label} should be rejected")
                self.assertFalse(json.loads(res_bad.stdout)["ok"])
                self.assertFalse(bad_proj.exists())

            # 3) DOCX with root-relative (/word/media/...) and relative (media/...) targets extracts 100% of images
            docx_path = root / "office_suite.docx"
            img1_bytes = _png_bytes(120, 80, (0x22, 0x55, 0x99))
            img2_bytes = _png_bytes(90, 90, (0x99, 0x44, 0x22))
            rels_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="/word/media/image1.png"/>'
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/image2.png"/>'
                '</Relationships>'
            )
            doc_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
                '<w:body>'
                '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>办公套件导入测试</w:t></w:r></w:p>'
                '<w:p><w:r><w:drawing><wp:docPr id="1" name="RootRel" descr="根相对配图"/>'
                '<a:graphic><a:graphicData><pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                '<pic:blipFill><a:blip r:embed="rId1"/></pic:blipFill></pic:pic></a:graphicData></a:graphic>'
                '</w:drawing></w:r></w:p>'
                '<w:p><w:r><w:drawing><wp:docPr id="2" name="Rel" descr="标准相对配图"/>'
                '<a:graphic><a:graphicData><pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                '<pic:blipFill><a:blip r:embed="rId2"/></pic:blipFill></pic:pic></a:graphicData></a:graphic>'
                '</w:drawing></w:r></w:p>'
                '</w:body></w:document>'
            )
            with zipfile.ZipFile(docx_path, "w") as zf:
                zf.writestr("word/_rels/document.xml.rels", rels_xml)
                zf.writestr("word/document.xml", doc_xml)
                zf.writestr("word/media/image1.png", img1_bytes)
                zf.writestr("word/media/image2.png", img2_bytes)

            proj_docx = root / "proj-docx"
            res_docx = _run_cli("init", str(proj_docx), "--source", str(docx_path))
            self.assertEqual(res_docx.returncode, 0, res_docx.stdout + res_docx.stderr)
            sa_docx = json.loads((proj_docx / "_internal" / "source" / "source_assets.json").read_text(encoding="utf-8"))
            self.assertEqual(sa_docx["image_count"], 2)
            extracted_shas = [a["sha256"] for a in sa_docx["assets"]]
            self.assertEqual(extracted_shas, [_sha256_bytes(img1_bytes), _sha256_bytes(img2_bytes)])
            extracted_alts = [a["alt"] for a in sa_docx["assets"]]
            self.assertEqual(extracted_alts, ["根相对配图", "标准相对配图"])
            pc_docx = json.loads((proj_docx / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))
            self.assertEqual(pc_docx["pages"][0]["source_assets"], ["asset_001", "asset_002"])


def _write_valid_bypage_bundle(planners_dir):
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
        "调研样本 120 人中 78 人愿意复购，占比 65%。\n消费者调研报告 P12（2026-11）。\n",
        encoding="utf-8",
    )

    by_page = planners_dir / "by-page.md"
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
            "--id", "src-survey", "--path", "survey.md", "--kind", "document",
            "--role", "消费者调研原始报告", "--provenance", "source", "--stamp",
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

    suspects = [
        {
            "id": "s1",
            "surface": "占比 65%",
            "kind": "miscalc",
            "class": "derived",
            "check": {
                "op": "pct",
                "numerator": 78,
                "denominator": 120,
                "reported": "65%",
                "recomputed": "65%",
                "agrees": True,
            },
            "evidence": {"source_id": "src-survey", "anchor": {"kind": "line", "value": "1"}},
            "verdict": "correct",
            "decided_by": "agent",
            "location": {"page": 1, "line": 10},
            "finding": "78/120=65%",
        }
    ]
    for u in surface_doc.get("unmatched_in_sources") or []:
        suspects.append(
            {
                "id": u["id"],
                "surface_id": u["id"],
                "surface": str(u["surface"]),
                "kind": "unsourced",
                "class": "non_factual",
                "verdict": "correct",
                "decided_by": "agent",
                "note": "测试夹具结构/版式编号",
            }
        )

    audit_path = planners_dir / "fact-audit.json"
    audit_payload = {
        "contract_version": "fact-audit/1.1.0",
        "artifact": {"path": "by-page.md", "sha256": _sha256_bytes(by_page_text.encode("utf-8"))},
        "surface": {
            "path": "surface.json",
            "sha256": surface_doc["surface_sha256"],
            "unmatched_count": len(surface_doc.get("unmatched_in_sources") or []),
        },
        "source_index": {
            "path": "source-index.json",
            "index_sha256": source_index["index_sha256"],
            "read_at": "2026-12-07",
        },
        "checker": "test-checker",
        "checked_at": "2026-12-07",
        "blind_spots": [],
        "suspects": suspects,
    }
    audit_path.write_text(json.dumps(audit_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    assets_manifest_path = planners_dir / "by-page.assets.json"
    assets_manifest = {
        "contract": "doc-assets/1",
        "doc": "by-page.md",
        "assets": [
            {
                "path": "assets/evidence.png",
                "kind": "bitmap",
                "sha256": _sha256_bytes(img_bytes),
                "bytes": len(img_bytes),
                "anchors": [],
                "alt": "证据图",
            }
        ],
    }
    assets_manifest_path.write_text(json.dumps(assets_manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "by_page": by_page,
        "by_page_text": by_page_text,
        "source_index_path": source_index_path,
        "source_index": source_index,
        "surface_path": surface_path,
        "surface_doc": surface_doc,
        "audit_path": audit_path,
        "audit_payload": audit_payload,
        "assets_manifest_path": assets_manifest_path,
        "img_path": img_path,
    }


class BypageIntakeGateTests(unittest.TestCase):
    def test_valid_bypage_succeeds_and_invalid_audit_or_assets_block(self):
        intake_source = (SCRIPTS_DIR / "intake.py").read_text(encoding="utf-8")
        self.assertIn("scripts/fact-check.mjs", intake_source, "intake.py must invoke unified scripts/fact-check.mjs")
        self.assertNotIn("validate-fact-audit.mjs", intake_source, "intake.py must not invoke legacy validate-fact-audit.mjs")

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bundle = _write_valid_bypage_bundle(root / ".planners")
            proj_ok = root / "proj-ok"
            res = _run_cli("init", str(proj_ok), "--source", str(bundle["by_page"]))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertTrue(out["upstream"]["fact_audit"]["present"])
            self.assertTrue(out["upstream"]["assets_manifest"]["present"])

            # 0) Sibling surface.json fallback when audit.surface.path is null/omitted
            audit_no_surf_path = json.loads(json.dumps(bundle["audit_payload"]))
            audit_no_surf_path["surface"]["path"] = None
            bundle["audit_path"].write_text(json.dumps(audit_no_surf_path, ensure_ascii=False, indent=2), encoding="utf-8")
            res_surf_fallback = _run_cli("init", str(root / "proj-surf-fallback"), "--source", str(bundle["by_page"]))
            self.assertEqual(res_surf_fallback.returncode, 0, res_surf_fallback.stdout + res_surf_fallback.stderr)

            # 1) Legacy fact-audit/1.0.0 is strictly rejected (retired_fact_audit_contract)
            legacy_audit = json.loads(json.dumps(bundle["audit_payload"]))
            legacy_audit["contract_version"] = "fact-audit/1.0.0"
            bundle["audit_path"].write_text(json.dumps(legacy_audit, ensure_ascii=False, indent=2), encoding="utf-8")
            res_legacy = _run_cli("init", str(root / "proj-legacy-1-0"), "--source", str(bundle["by_page"]))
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

            # 3) Blocking verdict in fact-audit.json blocks init
            bad_audit = json.loads(json.dumps(bundle["audit_payload"]))
            bad_audit["suspects"][0]["verdict"] = "confirmed"
            bad_audit["suspects"][0]["note"] = "需改回 65%"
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

            # 5) Restore by-page.md, tamper asset sha256 in by-page.assets.json
            bundle["by_page"].write_text(bundle["by_page_text"], encoding="utf-8")
            bad_assets = json.loads(bundle["assets_manifest_path"].read_text(encoding="utf-8"))
            bad_assets["assets"][0]["sha256"] = "0" * 64
            bundle["assets_manifest_path"].write_text(json.dumps(bad_assets, ensure_ascii=False, indent=2), encoding="utf-8")
            res_bad_assets = _run_cli("init", str(root / "proj-bad-assets"), "--source", str(bundle["by_page"]))
            self.assertNotEqual(res_bad_assets.returncode, 0)

    def test_bypage_blocks_init_when_sibling_fact_audit_or_assets_manifest_missing(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bundle = _write_valid_bypage_bundle(root / ".planners")

            # Missing fact-audit.json must block init
            audit_backup = bundle["audit_path"].read_text(encoding="utf-8")
            bundle["audit_path"].unlink()
            res_no_audit = _run_cli("init", str(root / "proj-no-audit"), "--source", str(bundle["by_page"]))
            self.assertNotEqual(res_no_audit.returncode, 0, "Missing fact-audit.json must block by-page init")
            self.assertIn("fact-audit.json", res_no_audit.stdout + res_no_audit.stderr)

            # Restore fact-audit.json, remove by-page.assets.json -> must block init
            bundle["audit_path"].write_text(audit_backup, encoding="utf-8")
            bundle["assets_manifest_path"].unlink()
            res_no_assets = _run_cli("init", str(root / "proj-no-assets"), "--source", str(bundle["by_page"]))
            self.assertNotEqual(res_no_assets.returncode, 0, "Missing by-page.assets.json must block by-page init")
            self.assertIn("by-page.assets.json", res_no_assets.stdout + res_no_assets.stderr)

    def test_bypage_standalone_doc_assets_fallback_without_planners_note(self):
        from unittest.mock import patch

        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import intake
        from lib import doc_assets

        real_resolve_module = intake.resolve_module

        def without_planners_note(name, **kwargs):
            if name == "planners-note":
                raise ValueError("找不到公共模组 planners-note")
            return real_resolve_module(name, **kwargs)

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            bundle = _write_valid_bypage_bundle(root / ".planners")

            with patch.object(intake, "resolve_module", side_effect=without_planners_note):
                # 1) Valid bundle succeeds without planners-note
                out = intake.init_project(str(root / "proj-standalone"), source=str(bundle["by_page"]))
                self.assertTrue(out["ok"])
                self.assertTrue(out["upstream"]["assets_manifest"]["present"])
                self.assertEqual(out["upstream"]["assets_manifest"]["asset_count"], 1)

                # 2) Markdown fences, N-backtick inline code, and <...> URLs match planners-note parser
                fenced_md = bundle["by_page_text"].replace(
                    "![证据图](assets/evidence.png)",
                    "```md\n![fenced](assets/ghost1.png)\n```\n\n"
                    "~~~\n![tilde](assets/ghost2.png)\n~~~\n\n"
                    "示例 `![inline1](assets/ghost3.png)` 与 ``![inline2](assets/ghost4.png)``。\n\n"
                    "![证据图](<assets/evidence.png> \"证据\")",
                )
                bundle["by_page"].write_text(fenced_md, encoding="utf-8")
                fenced_res = intake.validate_sibling_assets_manifest(bundle["by_page"], required=True)
                self.assertTrue(fenced_res["present"])
                self.assertEqual(fenced_res["asset_count"], 1)

                # Restore clean markdown & audit for fault-injection cases
                bundle["by_page"].write_text(bundle["by_page_text"], encoding="utf-8")
                bundle["audit_path"].write_text(json.dumps(bundle["audit_payload"], ensure_ascii=False, indent=2), encoding="utf-8")
                valid_manifest = json.loads(bundle["assets_manifest_path"].read_text(encoding="utf-8"))

                # 3) All 16 doc-assets/1 error codes fail loudly with matching codes
                outside = root / "secret.png"
                outside.write_bytes(_png_bytes())
                symlink_asset = bundle["by_page"].parent / "assets" / "escape.png"

                faults = [
                    ("manifest_syntax", "{not json"),
                    ("contract_version", {**valid_manifest, "contract": "doc-assets/99"}),
                    ("doc_mismatch", {**valid_manifest, "doc": "other.md"}),
                    ("assets_type", {**valid_manifest, "assets": {}}),
                    ("asset_shape", {**valid_manifest, "assets": ["bad"]}),
                    ("asset_path", {**valid_manifest, "assets": [{**valid_manifest["assets"][0], "path": "/abs/evidence.png"}]}),
                    ("asset_duplicate", {**valid_manifest, "assets": [valid_manifest["assets"][0], valid_manifest["assets"][0]]}),
                    ("asset_unregistered", {**valid_manifest, "assets": []}),
                    ("asset_kind", {**valid_manifest, "assets": [{**valid_manifest["assets"][0], "kind": "svg"}]}),
                    ("asset_hash_mismatch", {**valid_manifest, "assets": [{**valid_manifest["assets"][0], "sha256": "0" * 64}]}),
                    ("asset_bytes_mismatch", {**valid_manifest, "assets": [{**valid_manifest["assets"][0], "bytes": 999}]}),
                    ("asset_anchors", {**valid_manifest, "assets": [{**valid_manifest["assets"][0], "anchors": ["b1"]}]}),
                    ("asset_alt", {**valid_manifest, "assets": [{**valid_manifest["assets"][0], "alt": "错标题"}]}),
                    ("asset_lineage", {**valid_manifest, "assets": [{**valid_manifest["assets"][0], "replaced_from_sha256": "bad"}]}),
                    (
                        "asset_lineage",
                        {**valid_manifest, "assets": [{**valid_manifest["assets"][0], "replaced_from_sha256": valid_manifest["assets"][0]["sha256"]}]},
                    ),
                ]
                for idx, (expected_code, payload) in enumerate(faults):
                    raw_text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
                    bundle["assets_manifest_path"].write_text(raw_text, encoding="utf-8")
                    with self.assertRaises(ValueError, msg=f"Fault {expected_code} must raise") as ctx:
                        intake.init_project(str(root / f"proj-fault-{idx}"), source=str(bundle["by_page"]))
                    self.assertIn(f"[{expected_code}]", str(ctx.exception))

                # asset_unreferenced & asset_missing
                extra = {
                    **valid_manifest["assets"][0],
                    "path": "assets/unused.png",
                }
                (bundle["by_page"].parent / "assets" / "unused.png").write_bytes(_png_bytes())
                bundle["assets_manifest_path"].write_text(
                    json.dumps({**valid_manifest, "assets": [valid_manifest["assets"][0], extra]}, ensure_ascii=False),
                    encoding="utf-8",
                )
                with self.assertRaises(ValueError) as ctx_unref:
                    intake.init_project(str(root / "proj-unref"), source=str(bundle["by_page"]))
                self.assertIn("[asset_unreferenced]", str(ctx_unref.exception))

                # Symlink escaping doc dir -> asset_path
                try:
                    symlink_asset.symlink_to(outside)
                except OSError:
                    symlink_asset = None
                if symlink_asset is not None:
                    escape_md = bundle["by_page_text"].replace("assets/evidence.png", "assets/escape.png")
                    bundle["by_page"].write_text(escape_md, encoding="utf-8")
                    rec = doc_assets.validate_doc_assets_manifest(bundle["by_page"], bundle["assets_manifest_path"])
                    self.assertFalse(rec["valid"])
                    self.assertTrue(any(e["code"] == "asset_path" for e in rec["errors"]))
                    symlink_asset.unlink()
                    bundle["by_page"].write_text(bundle["by_page_text"], encoding="utf-8")

                # asset_missing (missing file on disk) and manifest_missing
                bundle["img_path"].unlink()
                bundle["assets_manifest_path"].write_text(json.dumps(valid_manifest, ensure_ascii=False), encoding="utf-8")
                with self.assertRaises(ValueError) as ctx_missing:
                    intake.validate_sibling_assets_manifest(bundle["by_page"], required=True)
                self.assertIn("[asset_missing]", str(ctx_missing.exception))

                rec_missing_manifest = doc_assets.validate_doc_assets_manifest(
                    bundle["by_page"], bundle["by_page"].with_name("absent.assets.json")
                )
                self.assertFalse(rec_missing_manifest["valid"])
                self.assertEqual(rec_missing_manifest["errors"][0]["code"], "manifest_missing")

            # 4) When planners-note IS installed and rejects manifest, fail loudly without falling back
            bundle["img_path"].write_bytes(_png_bytes())
            bad_manifest = json.loads(json.dumps(valid_manifest))
            bad_manifest["assets"][0]["sha256"] = "0" * 64
            bundle["assets_manifest_path"].write_text(json.dumps(bad_manifest, ensure_ascii=False), encoding="utf-8")
            with patch.object(doc_assets, "validate_doc_assets_manifest", side_effect=AssertionError("should not fallback")):
                with self.assertRaises(ValueError) as ctx_node:
                    intake.validate_sibling_assets_manifest(bundle["by_page"], required=True)
                self.assertIn("asset_hash_mismatch", str(ctx_node.exception))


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
                '  <text id="title" data-workbench-id="title" x="120" y="180" font-size="44">\n'
                '    <tspan x="120" dy="0">复购率达到</tspan>\n'
                '    <tspan x="120" dy="54">65%（已定稿）</tspan>\n'
                '  </text>\n'
                '  <g data-slot-id="s_chart" data-slot-engine="chart">\n'
                '    <text id="tick_0" data-workbench-id="tick_0" data-role="axis-tick" x="100" y="900">0%</text>\n'
                '    <text id="tick_100" data-workbench-id="tick_100" data-role="axis-tick" x="500" y="900">100%</text>\n'
                '    <text id="chart_lbl" data-workbench-id="chart_lbl" x="300" y="700">占比 65%</text>\n'
                '  </g>\n'
                '  <text id="body" data-workbench-id="body" x="120" y="340" font-size="24">调研样本 120 人中 78 人愿意复购，占比 65%。</text>\n'
                '  <text id="page_num" data-workbench-id="page_num" data-role="chrome" x="1840" y="1040">P01 / 01</text>\n'
                '</svg>\n'
            )
            working.write_text(wrapped_svg, encoding="utf-8")
            res_wrap = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertEqual(res_wrap.returncode, 0, res_wrap.stdout + res_wrap.stderr)
            rev3 = json.loads(res_wrap.stdout)["revision"]

            # 3) Chart data labels & diagram node text are NOT exempted!
            # Model drops chart_lbl ("占比 65%") or adds unconfirmed diagram text -> BLOCKED
            working.write_text(
                wrapped_svg.replace("占比 65%</text>", "占比 99%</text>")
                .replace("</svg>", '  <g data-slot-id="d1" data-slot-engine="diagram"><text id="n1">未确认节点</text></g>\n</svg>'),
                encoding="utf-8",
            )
            res_unconfirmed = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertNotEqual(res_unconfirmed.returncode, 0)
            self.assertEqual(json.loads(res_unconfirmed.stdout)["code"], "text_guard_violation")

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
                '  <text id="title" data-workbench-id="title" x="120" y="180" font-size="44">复购率 65%</text>\n'
                '  <text id="body" data-workbench-id="body" x="120" y="340" font-size="24">调研样本 120 人中 78 人愿意复购，占比 65%。</text>\n'
                '  <text id="page_num" data-workbench-id="page_num" data-role="chrome" x="1840" y="1040">P01 / 01</text>\n'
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

    def test_human_copy_sync_prefers_exact_line_over_earlier_substring_match(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            pc = root / "page_content.json"
            pc.write_text(
                json.dumps(
                    {
                        "pages": [
                            {
                                "page_key": "p01",
                                "title": "亚朵深睡体验",
                                "content": "传播表达与产品设计都从同一生活理念自然延展。\n产品设计\n做免被套深睡被。",
                                "copy_confirmed": True,
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proj = root / "proj-sync-exact"
            self.assertEqual(_run_cli("init", str(proj), "--source", str(pc), "--copy-confirmed").returncode, 0)

            working = proj / "slides" / "p01.svg"
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#0C0D11"/>\n'
                '  <text id="title" data-workbench-id="title" x="100" y="180" font-family="PingFang SC" font-size="48" fill="#F9FAFB">亚朵深睡体验</text>\n'
                '  <text id="core_desc" data-workbench-id="core_desc" x="100" y="280" font-family="PingFang SC" font-size="20" fill="#CBD2DC">传播表达与产品设计都从同一生活理念自然延展。</text>\n'
                '  <text id="h_2" data-workbench-id="h_2" x="100" y="380" font-family="PingFang SC" font-size="32" fill="#F9FAFB">产品设计</text>\n'
                '  <text id="b_2" data-workbench-id="b_2" x="100" y="430" font-family="PingFang SC" font-size="19" fill="#CBD2DC">做免被套深睡被。</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            res_c0 = _run_cli("commit", "--root", str(proj), "--page", "p01")
            self.assertEqual(res_c0.returncode, 0, res_c0.stdout + res_c0.stderr)
            rev0 = json.loads(res_c0.stdout)["revision"]

            # Browser human edit changes standalone short heading line "产品设计" -> "产品设计解决日常痛点"
            res_ed, ed_data = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_sync_exact_1",
                    "page_key": "p01",
                    "base_revision": rev0,
                    "author": "human",
                    "edits": [{"element_id": "h_2", "kind": "text", "value": "产品设计解决日常痛点"}],
                },
                browser=True,
            )
            self.assertEqual(res_ed.returncode, 0, res_ed.stdout + res_ed.stderr)
            self.assertTrue(ed_data["ok"], ed_data)

            synced_pc = json.loads((proj / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))
            self.assertEqual(
                synced_pc["pages"][0]["content"],
                "传播表达与产品设计都从同一生活理念自然延展。\n产品设计解决日常痛点\n做免被套深睡被。",
            )
            chk = _run_cli("check", str(proj), "--pages", "p01", "--summary")
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            self.assertEqual(json.loads(chk.stdout)["pages"][0]["copy_status"], "matched")

            # Editing <text id="title"> updates title cleanly without polluting content
            st_mid = json.loads(_run_cli("state", str(proj)).stdout)
            rev_mid = st_mid["pages"]["p01"]["revision"]
            res_t, t_data = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_sync_exact_title",
                    "page_key": "p01",
                    "base_revision": rev_mid,
                    "author": "human",
                    "edits": [
                        {"element_id": "title", "kind": "text", "value": "亚朵深睡新标题"},
                        {"element_id": "b_2", "kind": "delete"},
                    ],
                },
                browser=True,
            )
            self.assertEqual(res_t.returncode, 0, res_t.stdout + res_t.stderr)
            self.assertTrue(t_data["ok"])
            synced_pc2 = json.loads((proj / "_internal" / "content" / "page_content.json").read_text(encoding="utf-8"))
            self.assertEqual(synced_pc2["pages"][0]["title"], "亚朵深睡新标题")
            self.assertEqual(
                synced_pc2["pages"][0]["content"],
                "传播表达与产品设计都从同一生活理念自然延展。\n产品设计解决日常痛点",
            )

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
            self.assertEqual(pc_after["pages"][0]["content"], "新左栏\n浏览器右栏")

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
            self.assertEqual(audit_res["status"], "warning")
            audit_codes = {i["code"] for i in audit_res["issues"]}
            self.assertIn("COPY_NOT_IN_BASELINE", audit_codes)
            self.assertIn("COPY_MISSING_FROM_SVG", audit_codes)

            # 2) Init from plain 2-page Markdown without --copy-confirmed, then confirm pages via bare --confirmed-by-user
            md = root / "plain.md"
            md.write_text("# 提案\n\n## 第一页判断\n核心留存 68%。\n\n## 第二页路径\n聚焦私域触达。\n", encoding="utf-8")
            proj_md = root / "proj-from-md"
            self.assertEqual(_run_cli("init", str(proj_md), "--source", str(md)).returncode, 0)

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

            # check, review, export, template apply work with --root as well as positional
            self.assertEqual(_run_cli("template", "apply", "--root", str(proj_a), "--template-id", "soft-bento").returncode, 0)
            self.assertEqual(_run_cli("check", "--root", str(proj_a), "--summary").returncode, 0)
            self.assertEqual(_run_cli("review", "--root", str(proj_a), "--surface-only").returncode, 0)
            self.assertEqual(_run_cli("export", "--root", str(proj_a), "--format", "pptx").returncode, 0)

    def test_init_copy_confirmed_mode_and_page_content_json_intake(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            md = base / "draft.md"
            md.write_text("# Deck\n\n## 第一页标题\n核心正文保留。\n\n## 第二页标题\n第二页正文。\n", encoding="utf-8")

            proj_md = base / "proj-md"
            res_md = _run_cli("init", str(proj_md), "--source", str(md), "--copy-confirmed", "--mode", "讲")
            self.assertEqual(res_md.returncode, 0, res_md.stdout + res_md.stderr)
            st_md = json.loads(_run_cli("state", str(proj_md)).stdout)
            for key in ("p01", "p02"):
                self.assertTrue(st_md["pages"][key]["input"]["copy_confirmed"])
                self.assertEqual(st_md["pages"][key]["input"]["mode"], "讲")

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
            self.assertEqual(p1_input["content"], "第一行定稿正文")
            self.assertEqual(_run_cli("check", str(proj_json), "--summary").returncode, 0)

    def test_layout_only_task_freezes_previous_text_and_deck_resolve_accepts_superset(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            md = base / "unconfirmed.md"
            md.write_text("# Deck\n\n## 现状判断\n保留第一句正文。\n\n## 行动路径\n保留第二页正文。\n", encoding="utf-8")
            proj = base / "proj-freeze"
            self.assertEqual(_run_cli("init", str(proj), "--source", str(md)).returncode, 0)
            st0 = json.loads(_run_cli("state", str(proj)).stdout)
            self.assertFalse(st0["pages"]["p01"]["input"]["copy_confirmed"])
            rev1 = st0["pages"]["p01"]["revision"]
            rev2 = st0["pages"]["p02"]["revision"]

            # Pure deck theme + page layout feedback with zero text rewrite feedback
            _, fb = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_layout_only",
                    "scope": "deck",
                    "template_id": "dark-cockpit",
                    "pages": {
                        "p01": {"revision": rev1, "layout_id": "architecture-flow", "annotations": [], "rewrite_elements": [], "feedback": ""},
                    },
                },
                browser=True,
            )

            # 1) Pure geometric relayout keeping identical text passes commit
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
            p1_svg.write_text(relayout_svg, encoding="utf-8")
            ok_commit = _run_cli("commit", str(proj), "--page", "p01", "--task-id", fb["task_id"])
            self.assertEqual(ok_commit.returncode, 0, ok_commit.stdout + ok_commit.stderr)
            rev1_new = json.loads(ok_commit.stdout)["revision"]

            # 2) Re-bind layout-only task to new revision and try adding unsolicited label "CUT-IN" -> blocked!
            _, fb2 = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_layout_only_2",
                    "scope": "deck",
                    "template_id": "soft-bento",
                    "pages": {
                        "p01": {"revision": rev1_new, "layout_id": "architecture-flow", "annotations": [], "rewrite_elements": [], "feedback": ""},
                    },
                },
                browser=True,
            )
            p1_svg.write_text(
                relayout_svg.replace("</svg>", '  <text id="extra" x="140" y="360" font-size="14">CUT-IN</text>\n</svg>'),
                encoding="utf-8",
            )
            bad_add = _run_cli("commit", str(proj), "--page", "p01", "--task-id", fb2["task_id"])
            self.assertNotEqual(bad_add.returncode, 0)
            bad_out = json.loads(bad_add.stdout)
            self.assertEqual(bad_out["code"], "text_guard_violation")
            self.assertIn("layout_only_text_added", [v["kind"] for v in bad_out["violations"]])

            # 3) Dropping text also blocked (even without passing --task-id explicitly)
            p1_svg.write_text(relayout_svg.replace("正文。", ""), encoding="utf-8")
            bad_del = _run_cli("commit", str(proj), "--page", "p01")
            self.assertNotEqual(bad_del.returncode, 0)
            bad_del_out = json.loads(bad_del.stdout)
            self.assertEqual(bad_del_out["code"], "text_guard_violation")
            self.assertIn("layout_only_text_removed", [v["kind"] for v in bad_del_out["violations"]])

            # Restore clean text & test resolve on scope=="deck" accepts superset results covering task pages
            p1_svg.write_text(relayout_svg, encoding="utf-8")
            superset_res = _run_cli(
                "resolve",
                str(proj),
                "--task-id",
                fb2["task_id"],
                "--result",
                f"p01={rev1_new}",
                "--result",
                f"p02={rev2}",
                "--note",
                "Resolved deck theme + layout",
            )
            self.assertEqual(superset_res.returncode, 0, superset_res.stdout + superset_res.stderr)

            # 4) Explicit text feedback lifts layout-only freeze when copy_confirmed=False
            _, fb_text = _run_store(
                proj,
                {
                    "op": "feedback",
                    "operation_id": "op_text_edit",
                    "scope": "page",
                    "pages": {
                        "p01": {"revision": rev1_new, "layout_id": "architecture-flow", "feedback": "精简副标题"},
                    },
                },
                browser=True,
            )
            # Missing task page must report missing_pages; extra page on scope=page must be rejected
            miss_res = _run_cli("resolve", str(proj), "--task-id", fb_text["task_id"], "--result", f"p02={rev2}", "--note", "bad")
            self.assertNotEqual(miss_res.returncode, 0)
            self.assertIn("p01", json.loads(miss_res.stdout).get("missing_pages", []))
            extra_res = _run_cli(
                "resolve",
                str(proj),
                "--task-id",
                fb_text["task_id"],
                "--result",
                f"p01={rev1_new}",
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

    def test_deferred_visual_audit_allows_extra_pages_on_page_resolve_and_clears_pending(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            md = base / "two.md"
            md.write_text("# Deck\n\n## Page One\nAlpha copy.\n\n## Page Two\nBeta copy.\n", encoding="utf-8")
            proj = base / "proj-audit"
            self.assertEqual(_run_cli("init", str(proj), "--source", str(md)).returncode, 0)
            self.assertEqual(_run_cli("template", "apply", str(proj), "--template-id", "editorial-wireframe").returncode, 0)

            # Instant reskin via browser apply_theme sets theme_visual_audit.pending = True
            _, reskin = _run_store(
                proj,
                {"op": "apply_theme", "operation_id": "op_reskin_audit", "template_id": "dark-cockpit"},
                browser=True,
            )
            self.assertTrue(reskin["ok"], reskin)
            st1 = json.loads(_run_cli("state", str(proj)).stdout)
            self.assertTrue(st1["theme_visual_audit"]["pending"])
            self.assertEqual(st1["theme_visual_audit"]["to_theme"], "dark-cockpit")
            rev1 = st1["pages"]["p01"]["revision"]
            rev2 = st1["pages"]["p02"]["revision"]

            # Next page-scoped feedback task allows resolving both p01 and audited p02, and clears pending
            _, fb = _run_store(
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
                fb["task_id"],
                "--result",
                f"p01={rev1}",
                "--result",
                f"p02={rev2}",
                "--note",
                "Fixed p01 and audited p02 after dark-cockpit reskin",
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



