"""Unit tests for the read-only planners_modules resolver."""
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from lib import planners_modules  # noqa: E402


class PlannersModulesResolverTests(unittest.TestCase):
    def test_installer_module_is_retired(self):
        installer = SCRIPTS_DIR / "lib" / "planners_modules_install.py"
        self.assertFalse(installer.exists(), "planners_modules_install.py must be retired")

    def test_resolves_planners_modules_home_monorepo_and_install_dir_read_only(self):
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

    def test_module_script_resolves_live_monorepo_modules(self):
        script_path = planners_modules.module_script("planners-fact-check", "scripts/validate-fact-audit.mjs")
        self.assertTrue(script_path.is_file())


if __name__ == "__main__":
    unittest.main()
