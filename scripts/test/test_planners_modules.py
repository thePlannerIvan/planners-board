"""Unit tests for the read-only planners_modules resolver."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
RESOLVER_PATH = SCRIPTS_DIR / "lib" / "planners_modules.py"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from lib import planners_modules  # noqa: E402


class PlannersModulesResolverTests(unittest.TestCase):
    def test_installer_module_is_retired(self):
        installer = SCRIPTS_DIR / "lib" / "planners_modules_install.py"
        self.assertFalse(installer.exists(), "planners_modules_install.py must be retired")

    def test_resolves_planners_modules_home_monorepo_install_dir_and_runtime_roots_read_only(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            home_dir = base / "home"
            custom_home = base / "modules_home"
            skills_root = base / "skills_root"
            repo_root = base / "repo_root"
            install_dir = base / "install_dir"

            (custom_home / "planners-review-core").mkdir(parents=True)
            (repo_root / "00-system" / "planners-fact-check").mkdir(parents=True)
            (install_dir / "planners-note").mkdir(parents=True)
            (home_dir / ".planners-modules" / "planners-extra").mkdir(parents=True)
            (home_dir / ".gemini" / "config" / "skills" / "planners-gemini-only").mkdir(parents=True)

            resolved_home = planners_modules.resolve_module(
                "planners-review-core",
                env={"PLANNERS_MODULES_HOME": str(custom_home)},
                home=home_dir,
                skills_root=skills_root,
                repo_root=repo_root,
            )
            self.assertEqual(resolved_home, custom_home / "planners-review-core")

            resolved_monorepo = planners_modules.resolve_module(
                "planners-fact-check",
                env={},
                home=home_dir,
                skills_root=skills_root,
                repo_root=repo_root,
            )
            self.assertEqual(resolved_monorepo, repo_root / "00-system" / "planners-fact-check")

            resolved_install = planners_modules.resolve_module(
                "planners-note",
                env={"PLANNERS_MODULES_INSTALL_DIR": str(install_dir)},
                home=home_dir,
                skills_root=skills_root,
                repo_root=repo_root,
            )
            self.assertEqual(resolved_install, install_dir / "planners-note")

            resolved_default_dot = planners_modules.resolve_module(
                "planners-extra",
                env={},
                home=home_dir,
                skills_root=skills_root,
                repo_root=repo_root,
            )
            self.assertEqual(resolved_default_dot, home_dir / ".planners-modules" / "planners-extra")

            resolved_gemini = planners_modules.resolve_module(
                "planners-gemini-only",
                env={},
                home=home_dir,
                skills_root=skills_root,
                repo_root=repo_root,
            )
            self.assertEqual(resolved_gemini, home_dir / ".gemini" / "config" / "skills" / "planners-gemini-only")

            candidates = [
                str(p)
                for p in planners_modules.module_candidates(
                    "planners-fact-check",
                    env={},
                    home=home_dir,
                    skills_root=skills_root,
                    repo_root=repo_root,
                )
            ]
            for rel in (".agents/skills", ".codex/skills", ".claude/skills", ".gemini/config/skills"):
                self.assertTrue(
                    any(c.endswith(f"{rel}/planners-fact-check") for c in candidates),
                    f"Missing runtime skill root {rel} in {candidates}",
                )

    def test_missing_module_raises_clear_error_without_creating_directories(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            empty_home = base / "empty_home"
            empty_skills = base / "empty_skills"
            empty_repo = base / "empty_repo"

            with self.assertRaises(ValueError) as ctx:
                planners_modules.resolve_module(
                    "planners-review-core",
                    env={},
                    home=empty_home,
                    skills_root=empty_skills,
                    repo_root=empty_repo,
                )

            msg = str(ctx.exception)
            self.assertIn("planners-review-core", msg)
            self.assertIn("npx skills add https://github.com/thePlannerIvan/planners-review-core --skill planners-review-core", msg)
            self.assertIn("PLANNERS_MODULES_HOME", msg)
            self.assertFalse((empty_home / ".planners-modules").exists(), "Read-only resolver must not create directories")

    def test_module_script_help_and_symlinked_check_cli(self):
        script_path = planners_modules.module_script("planners-fact-check", "scripts/fact-check.mjs")
        self.assertTrue(script_path.is_file())

        help_res = subprocess.run([sys.executable, str(RESOLVER_PATH), "--help"], capture_output=True, text=True)
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        self.assertIn("--check", help_res.stdout)

        with tempfile.TemporaryDirectory() as raw:
            link_path = Path(raw) / "planners_modules_link.py"
            link_path.symlink_to(RESOLVER_PATH)
            sym_res = subprocess.run([sys.executable, str(link_path), "--check"], capture_output=True, text=True)
            self.assertEqual(sym_res.returncode, 0, sym_res.stdout + sym_res.stderr)
            self.assertIn("✓ planners-fact-check →", sym_res.stdout)
            self.assertIn("✓ planners-review-core →", sym_res.stdout)
            self.assertIn("planners-note（可选增强", sym_res.stdout)
            self.assertEqual(planners_modules.CHECK_OPTIONAL_MODULES, ("planners-note",))


if __name__ == "__main__":
    unittest.main()
