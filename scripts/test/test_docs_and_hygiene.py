"""Seam 3 acceptance tests: WFA docs, positive discipline, glossary/ADRs, evals, and library gates."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
LIBRARY_ROOT = SKILL_ROOT.parents[1]
VALIDATE_LIBRARY = LIBRARY_ROOT / "validate_library.py"


def _find_lint_skill():
    rel = Path("planning-before-create-skill") / "scripts" / "lint_skill.py"
    candidates = []
    modules_home = (os.environ.get("PLANNERS_MODULES_HOME") or "").strip()
    if modules_home:
        candidates.append(Path(modules_home) / rel)
    candidates.append(SKILL_ROOT.parent / rel)
    candidates.append(LIBRARY_ROOT / "06-agent-productivity" / rel)
    if LIBRARY_ROOT.is_dir():
        for category in sorted(LIBRARY_ROOT.iterdir()):
            if category.is_dir() and len(category.name) >= 3 and category.name[:2].isdigit() and category.name[2] == "-":
                candidates.append(category / rel)
    home = Path.home()
    for base in (
        home / ".gemini" / "config" / "skills",
        home / ".codex" / "skills",
        home / ".agents" / "skills",
        home / ".claude" / "skills",
    ):
        candidates.append(base / rel)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None

PROHIBITIVE_WORDING_RE = re.compile(r"严禁|禁止|不要|不允许|不得|切勿|绝不")
ATTRIBUTION_EXEMPT_FRAGMENT = "不写入客户最终 PPTX、导出 PDF/SVG 或 PNG"


def _strip_frontmatter(text):
    match = re.match(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", text, re.S)
    if not match:
        return "", text
    return match.group(1), text[match.end() :]


def _find_prohibitive_lines(text):
    hits = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        cleaned = line.replace(ATTRIBUTION_EXEMPT_FRAGMENT, "")
        if PROHIBITIVE_WORDING_RE.search(cleaned):
            hits.append(f"L{lineno}: {line.strip()}")
    return hits


class GlossaryAndAdrTests(unittest.TestCase):
    def test_purified_glossary_and_twelve_adrs_are_present(self):
        glossary = SKILL_ROOT / "GLOSSARY.md"
        self.assertTrue(glossary.is_file(), "GLOSSARY.md must be migrated into planners-board")
        glossary_text = glossary.read_text(encoding="utf-8")
        for term in (
            "Board / Canvas",
            "Deck Blueprint",
            "Visual Slot",
            "Slot Spec",
            "Slot Adapter",
            "Surface Grammar",
            "Text Guard",
            "Asset Guard",
            "Workbench",
            "Theme",
            "Golden Layout",
            "Visual QA",
            "Instant Reskin",
            "Deferred Visual Audit",
            "Session Lease",
            "门禁（Gate）",
            "守卫（Guard）",
        ):
            self.assertIn(term, glossary_text)

        adr_dir = SKILL_ROOT / "docs" / "adr"
        expected_adrs = (
            "0001-svg-ir-and-pluggable-visual-slots.md",
            "0002-text-guard-and-unlocked-layout-geometry.md",
            "0003-surface-grammar-tokens-for-cross-engine-styling.md",
            "0004-lean-workbench-and-single-surface-templates.md",
            "0005-open-source-kernels-and-thin-slot-adapters.md",
            "0006-instant-theme-reskin-and-deferred-visual-audit.md",
            "0007-board-scoped-session-lease-for-antigravity-wakeup.md",
            "0008-curated-chart-presets-over-raw-vegalite.md",
            "0009-workbench-design-tokens-and-intake-decoupling.md",
            "0010-thin-core-gate-and-visual-qa-boundary.md",
            "0011-asymmetric-text-guard-and-ledger-overlay.md",
            "0012-decoupled-themes-shared-layouts-and-token-driven-slots.md",
        )
        for name in expected_adrs:
            adr_path = adr_dir / name
            self.assertTrue(adr_path.is_file(), f"Missing ADR: {adr_path}")
            adr_raw = adr_path.read_text(encoding="utf-8")
            self.assertGreater(len(adr_raw.strip()), 100)
            adr_fm, _ = _strip_frontmatter(adr_raw)
            self.assertIn("status: accepted", adr_fm, f"{name} missing YAML frontmatter status: accepted")


class SkillEntryAndReadmeTests(unittest.TestCase):
    def test_skill_md_frontmatter_conciseness_and_positive_discipline(self):
        skill_md = SKILL_ROOT / "SKILL.md"
        self.assertTrue(skill_md.is_file())
        raw = skill_md.read_text(encoding="utf-8")
        lines = raw.splitlines()
        self.assertGreaterEqual(len(lines), 40, f"SKILL.md too short ({len(lines)} lines)")
        self.assertLessEqual(len(lines), 60, f"SKILL.md bloated ({len(lines)} lines; target ~45-55)")

        fm, body = _strip_frontmatter(raw)
        self.assertIn("name: planners-board", fm)
        self.assertNotIn("disable-model-invocation", fm)
        self.assertNotIn("验证期手动触发", raw)
        self.assertRegex(fm, r"(?m)^description:\s*\S+")

        self.assertIn("阿祖不看 TVC", raw)
        self.assertIn("https://demyth.info", raw)
        self.assertIn("Lawyif@163.com", raw)
        self.assertIn(ATTRIBUTION_EXEMPT_FRAGMENT, raw)

        # Unified N >= 1 playbook + v2.0 CLI + Completion Criteria + 3 disclosed references
        for token in (
            "scripts/board.py",
            "--help",
            "init",
            "state",
            "get",
            "commit",
            "add-page",
            "delete-page",
            "update-copy",
            "sync-upstream",
            "asset",
            "theme",
            "audit-done",
            "slot",
            "check",
            "review",
            "wait",
            "export",
            "resolve",
            "added_text",
            "Visual QA",
            "Completion",
            "references/design_craft.md",
            "references/slots.md",
            "references/workflow.md",
            "GLOSSARY.md",
        ):
            self.assertIn(token, body, f"SKILL.md missing {token}")

        # Zero pre-v2.0 sediment in SKILL.md
        self.assertNotRegex(
            body,
            r"\|\s*`template`\s*\||\btemplate\s+(?:list|apply|extract|pack|verify)\b",
            "SKILL.md must use v2.0 `theme` CLI instead of retired `template`",
        )
        self.assertNotIn("verdictRail", raw, "SKILL.md must not mention retired verdictRail")
        self.assertNotIn("DOCX", body, "SKILL.md must not advertise retired built-in DOCX intake")

        # Positive-only discipline
        self.assertEqual(_find_prohibitive_lines(body), [], "SKILL.md must use positive wording")

        # Zero browser shortcut bloat inside model entry
        for shortcut_noise in ("Cmd/Ctrl+Z", "Cmd/Ctrl+F", "ArrowRight", "Delete / Backspace", "快捷键 V", "快捷键 M"):
            self.assertNotIn(shortcut_noise, raw, f"Browser shortcut leaked into SKILL.md: {shortcut_noise}")

    def test_readme_covers_human_quickstart_and_workbench_shortcuts(self):
        readme = SKILL_ROOT / "README.md"
        self.assertTrue(readme.is_file(), "Missing README.md")
        text = readme.read_text(encoding="utf-8")
        self.assertIn("阿祖不看 TVC", text)
        self.assertIn("https://demyth.info", text)
        for theme_id in ("editorial-wireframe", "soft-bento", "dark-cockpit"):
            self.assertIn(theme_id, text)
        for item in (
            "scripts/board.py",
            "board.py theme list",
            "board.py theme apply",
            "board.py theme extract",
            "assets/themes/",
            "assets/layouts/",
            "0001..0012",
            "V",
            "M",
            "Esc",
            "Alt",
            "Cmd/Ctrl+Z",
            "Cmd/Ctrl+Shift+Z",
            "Cmd/Ctrl+F",
            "Delete",
            "Shift",
        ):
            self.assertIn(item, text, f"README.md missing {item}")
        self.assertNotIn("board.py template ", text, "README.md must use v2.0 `board.py theme` CLI")


class DisclosedReferencesAndHygieneTests(unittest.TestCase):
    def test_exactly_three_concise_positive_references_and_no_sediment(self):
        refs_dir = SKILL_ROOT / "references"
        self.assertTrue(refs_dir.is_dir(), "Missing references/ directory")
        all_entries = sorted(p.relative_to(refs_dir).as_posix() for p in refs_dir.rglob("*") if p.is_file())
        self.assertEqual(
            all_entries,
            ["design_craft.md", "slots.md", "workflow.md"],
            f"Expected exactly 3 reference docs, got {all_entries}",
        )

        total_bytes = sum((refs_dir / name).stat().st_size for name in all_entries)
        self.assertLessEqual(total_bytes, 15 * 1024, f"references/ exceeds 15 KB budget: {total_bytes} bytes")

        # Zero empty/sediment files or node_modules
        self.assertFalse((SKILL_ROOT / "GOTCHAS.md").exists(), "GOTCHAS.md must not be pre-created")
        self.assertFalse((SKILL_ROOT / "maintenance-history.md").exists())
        self.assertFalse((refs_dir / "maintenance-history.md").exists())
        self.assertEqual(list(SKILL_ROOT.rglob("node_modules")), [])

        for name in all_entries:
            content = (refs_dir / name).read_text(encoding="utf-8")
            self.assertEqual(_find_prohibitive_lines(content), [], f"{name} must use positive wording")
            # Avoid duplicating full tokens.css dumps or CLI --help option catalogs
            self.assertNotIn(":root {", content, f"{name} should not duplicate tokens.css :root blocks")
            self.assertNotIn("--base-order", content, f"{name} should not duplicate --help CLI flags")
            self.assertNotIn("--operation-id", content, f"{name} should not duplicate --help CLI flags")
            # Zero pre-v2.0 sediment
            self.assertNotIn("verdictRail", content, f"{name} must not mention retired verdictRail")
            self.assertNotRegex(
                content,
                r"\btemplate\s+(?:list|apply|extract|pack|verify)\b",
                f"{name} must use v2.0 `theme` CLI instead of retired `template`",
            )

        craft = (refs_dir / "design_craft.md").read_text(encoding="utf-8")
        for keyword in (
            "260",
            "900",
            "Single Focal Gravity",
            "High-Density Consulting Ledger & Grid",
            "Low-Density Spotlight & Manifesto",
            "var(--",
            'data-slot-export="image"',
            'data-role="chrome"',
            "axis-tick",
            "decorative",
            "Visual QA",
        ):
            self.assertIn(keyword, craft, f"design_craft.md missing {keyword}")

        slots_doc = (refs_dir / "slots.md").read_text(encoding="utf-8")
        for keyword in (
            "anchored",
            "elk",
            "ranked-bar",
            "line",
            "stacked-bar",
            "grouped-bar",
            "quadrant",
            "quadrantLabels",
            "tl",
            "tr",
            "bl",
            "br",
            "highlight",
            "var(--",
            'data-slot-export="native"',
            "data-slot-hash",
            "LAYOUT_ASPECT_MISMATCH",
            "Visual QA",
        ):
            self.assertIn(keyword, slots_doc, f"slots.md missing {keyword}")
        self.assertNotIn('"role": "apex"', slots_doc, "slots.md must not use retired apex diagram role")
        self.assertNotIn("allowBentoCard", slots_doc, "slots.md must not mention retired allowBentoCard")

        json_blocks = re.findall(r"```json\s*\n(.*?)\n```", slots_doc, re.S)
        self.assertGreaterEqual(len(json_blocks), 7, "slots.md should include minimal JSON specs for anchored, elk, and 5 chart kinds")
        default_tokens = SKILL_ROOT / "assets" / "themes" / "editorial-wireframe" / "tokens.css"
        with tempfile.TemporaryDirectory() as tmpdir:
            for idx, block in enumerate(json_blocks):
                parsed = json.loads(block)  # Validate JSON syntax
                engine = parsed.get("engine")
                self.assertIn(engine, ("diagram", "chart"), f"slots.md JSON block #{idx + 1} missing valid engine")
                bundle = SKILL_ROOT / "scripts" / "lib" / f"slot_{engine}.mjs"
                spec_path = Path(tmpdir) / f"spec_{idx}.json"
                spec_path.write_text(block, encoding="utf-8")
                proc = subprocess.run(
                    ["node", str(bundle), "--spec", str(spec_path), "--theme", str(default_tokens)],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(
                    proc.returncode,
                    0,
                    f"slots.md JSON example #{idx + 1} ({engine}) failed live compiler validation: {proc.stderr}",
                )

        workflow = (refs_dir / "workflow.md").read_text(encoding="utf-8")
        for keyword in (
            "by-page.md",
            "pages.json",
            "/docx",
            "planners-fact-check",
            "sync-upstream",
            "Text Guard",
            "added_text",
            "update-copy",
            "Asset Guard",
            "theme extract",
            "theme pack",
            "theme verify",
            "audit-done",
            "Golden Layout",
            "assets/themes/",
            "assets/layouts/",
            "export",
            ".planners/preferences.md",
            "SPEC.md",
        ):
            self.assertIn(keyword, workflow, f"workflow.md missing {keyword}")

        adr_files = sorted((SKILL_ROOT / "docs" / "adr").glob("*.md"))
        spec_files = sorted((SKILL_ROOT / "docs" / "specs").glob("*.md"))
        self.assertGreaterEqual(len(adr_files), 12, "Expected at least 12 ADR files under docs/adr/")
        self.assertGreaterEqual(len(spec_files), 4, "Expected at least 4 spec files under docs/specs/")

        active_docs = [
            SKILL_ROOT / "SKILL.md",
            SKILL_ROOT / "GLOSSARY.md",
            SKILL_ROOT / "README.md",
            SKILL_ROOT / "evals" / "evals.json",
            *(refs_dir / name for name in all_entries),
            *adr_files,
            *spec_files,
        ]
        forbidden_refs = (
            "-".join(("00", "chief", "of", "staff")),
            "/".join(("", "Users", "ivan")),
            "_".join(("publish", "skills.py")),
            "".join(("Codex", "Project")),
            "-".join(("planners", "ppt", "hell")),
            "-".join(("planners", "method", "wiki")),
            "-".join(("planners", "doc", "workbench")),
        )
        for doc_path in active_docs:
            doc_text = doc_path.read_text(encoding="utf-8")
            for needle in forbidden_refs:
                self.assertNotIn(needle, doc_text, f"{doc_path} must not contain {needle}")

        terminology_docs = [
            SKILL_ROOT / "SKILL.md",
            SKILL_ROOT / "README.md",
            *(refs_dir / name for name in all_entries),
            *adr_files,
        ]
        avoid_terms_re = re.compile(r"护栏|闸门|防线|围栏|哈希守卫|Visual Fallback|Storyline 工作台|核查工作台")
        bare_leading_words_re = re.compile(r"(?<!Style )Leading Words")
        for doc_path in terminology_docs:
            doc_text = doc_path.read_text(encoding="utf-8")
            self.assertIsNone(
                bare_leading_words_re.search(doc_text),
                f"{doc_path} contains bare 'Leading Words' (use canonical 'Style Leading Words')",
            )
            self.assertIsNone(
                avoid_terms_re.search(doc_text),
                f"{doc_path} contains _Avoid_ term: {avoid_terms_re.findall(doc_text)}",
            )

        for py_path in sorted((SKILL_ROOT / "scripts").glob("*.py")):
            py_text = py_path.read_text(encoding="utf-8")
            self.assertNotRegex(
                py_text,
                r"(?i)\bguardrails?\b|layout/copy guards",
                f"{py_path} mixes Guard/Gate or uses 'guardrail'",
            )


class EvalsAndGatesTests(unittest.TestCase):
    def test_evals_json_has_core_v2_regression_cases(self):
        evals_path = SKILL_ROOT / "evals" / "evals.json"
        self.assertTrue(evals_path.is_file(), "Missing evals/evals.json")
        doc = json.loads(evals_path.read_text(encoding="utf-8"))
        cases = doc.get("evals") or doc.get("cases")
        self.assertIsInstance(cases, list)
        self.assertGreaterEqual(len(cases), 4, f"Expected at least 4 regression cases, got {len(cases)}")

        joined = "\n".join(
            str(item)
            for case in cases
            for val in case.values()
            for item in (val if isinstance(val, list) else [val])
        )
        for required_concept in (
            "Deck Blueprint",
            "Visual QA",
            "Workbench",
            "Text Guard",
            "added_text",
            "错别字",
            "Surface Grammar",
            "theme apply",
            "audit-done",
            "LAYOUT_ASPECT_MISMATCH",
            "export --format both",
            "by-page.md",
            "pages.json",
            "/docx",
            'data-slot-export="image"',
            "role",
            "shape",
        ):
            self.assertIn(required_concept, joined, f"evals.json missing coverage for {required_concept}")
        self.assertNotIn("template apply", joined, "evals.json must use v2.0 `theme apply` instead of `template apply`")
        self.assertNotIn("verdictRail", joined, "evals.json must not mention retired verdictRail")

    def test_lint_skill_and_validate_library_pass_cleanly(self):
        if VALIDATE_LIBRARY.is_file():
            res_val = subprocess.run(
                [sys.executable, str(VALIDATE_LIBRARY), "--source-only", "--json"],
                capture_output=True,
                text=True,
            )
            self.assertIn(res_val.returncode, (0, 1), res_val.stdout + res_val.stderr)
            report = json.loads(res_val.stdout)
            board_errors = [
                err for err in report.get("errors", [])
                if "planners-board" in json.dumps(err, ensure_ascii=False)
                or err.get("check") in {"inventory", "unique"}
            ]
            self.assertEqual(board_errors, [], board_errors)

        lint_skill = _find_lint_skill()
        if lint_skill is None:
            self.skipTest("lint_skill.py not found in configured or standard skill roots")
        res_lint = subprocess.run(
            [sys.executable, str(lint_skill), str(SKILL_ROOT)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res_lint.returncode, 0, res_lint.stdout + res_lint.stderr)
        self.assertNotIn("ERROR:", res_lint.stdout)
        self.assertNotIn("REVIEW:", res_lint.stdout)


if __name__ == "__main__":
    unittest.main()
