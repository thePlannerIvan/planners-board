"""只读公共模组解析器（planners-review-core 与 planners-fact-check；可选 planners-note）。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

CHECK_REQUIRED_MODULES: tuple[str, ...] = ("planners-review-core", "planners-fact-check")
CHECK_OPTIONAL_MODULES: tuple[str, ...] = ("planners-note",)

# === CANONICAL PLANNERS-MODULES ENGINE (DO NOT EDIT PER-SKILL) ===
REPO_OWNER = "thePlannerIvan"
RUNTIME_SKILL_ROOTS: tuple[str, ...] = (
    ".agents/skills",
    ".codex/skills",
    ".claude/skills",
    ".gemini/config/skills",
)


def _find_skill_root(start: Path) -> Path:
    current = start.resolve()
    for candidate in (current, *current.parents):
        if (candidate / "SKILL.md").is_file():
            return candidate
    return current.parents[1] if len(current.parents) > 1 else current


HERE = Path(__file__).resolve().parent
SKILL_ROOT = _find_skill_root(HERE)
SKILLS_ROOT = SKILL_ROOT.parent
REPO_ROOT = SKILLS_ROOT.parent


def _is_category_dir(path: Path) -> bool:
    return path.is_dir() and len(path.name) >= 3 and path.name[:2].isdigit() and path.name[2] == "-"


def repo_categories(repo_root: Path | str | None = None) -> list[Path]:
    root = REPO_ROOT if repo_root is None else Path(repo_root)
    try:
        return sorted(p for p in root.iterdir() if _is_category_dir(p))
    except OSError:
        return []


def _dedupe_paths(paths: list[Path | None]) -> list[Path]:
    seen: set[str] = set()
    ordered: list[Path] = []
    for path in paths:
        if path is None:
            continue
        key = str(path)
        if key not in seen:
            seen.add(key)
            ordered.append(path)
    return ordered


def _resolve_home(env_map: dict[str, str] | os._Environ[str], home: Path | str | None) -> Path:
    if home is not None:
        return Path(home)
    env_home = (env_map.get("HOME") or env_map.get("USERPROFILE") or "").strip()
    return Path(env_home) if env_home else Path.home()


def module_candidates(
    name: str,
    *,
    env: dict[str, str] | os._Environ[str] | None = None,
    home: Path | str | None = None,
    skills_root: Path | str | None = None,
    repo_root: Path | str | None = None,
) -> list[Path]:
    env_map = os.environ if env is None else env
    home_dir = _resolve_home(env_map, home)
    explicit_roots = skills_root is not None or repo_root is not None
    eff_skills_root = SKILLS_ROOT if skills_root is None else Path(skills_root)
    eff_repo_root = REPO_ROOT if repo_root is None else Path(repo_root)

    candidates: list[Path] = []

    modules_home = (env_map.get("PLANNERS_MODULES_HOME") or "").strip()
    if modules_home:
        candidates.append(Path(modules_home) / name)

    candidates.append(eff_skills_root / name)
    for category in repo_categories(eff_repo_root):
        candidates.append(category / name)

    if not explicit_roots:
        for ancestor in list(SKILL_ROOT.parents)[:4]:
            candidates.append(ancestor / name)
            for category in repo_categories(ancestor):
                candidates.append(category / name)

    install_dir = (env_map.get("PLANNERS_MODULES_INSTALL_DIR") or "").strip()
    if install_dir:
        candidates.append(Path(install_dir) / name)
    else:
        candidates.append(home_dir / ".planners-modules" / name)

    for runtime_rel in RUNTIME_SKILL_ROOTS:
        candidates.append(home_dir / runtime_rel / name)

    return _dedupe_paths(candidates)


def module_not_found(name: str, candidates: list[Path]) -> ValueError:
    install_cmd = f"npx skills add https://github.com/{REPO_OWNER}/{name} --skill {name}"
    searched = "\n  ".join(str(path) for path in candidates)
    return ValueError(
        f"找不到公共模组 {name}（只读解析模式，不自动下载）。找过：\n  {searched}\n"
        f"请手动安装：\n  {install_cmd}\n"
        f"或设 PLANNERS_MODULES_HOME 指向已有模组的目录。"
    )


def resolve_module(
    name: str,
    *,
    env: dict[str, str] | os._Environ[str] | None = None,
    home: Path | str | None = None,
    skills_root: Path | str | None = None,
    repo_root: Path | str | None = None,
) -> Path:
    candidates = module_candidates(
        name,
        env=env,
        home=home,
        skills_root=skills_root,
        repo_root=repo_root,
    )
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    raise module_not_found(name, candidates)


def module_script(
    name: str,
    rel_path: str,
    *,
    env: dict[str, str] | os._Environ[str] | None = None,
    home: Path | str | None = None,
    skills_root: Path | str | None = None,
    repo_root: Path | str | None = None,
) -> Path:
    path = resolve_module(
        name,
        env=env,
        home=home,
        skills_root=skills_root,
        repo_root=repo_root,
    ) / rel_path
    if not path.exists():
        raise ValueError(f"公共模组 {name} 里没有这个脚本：{rel_path}")
    return path


def _main(argv: list[str]) -> int:
    if "--help" in argv or "-h" in argv:
        print(
            "用法：python3 planners_modules.py --check\n\n"
            "只读解析并校验当前 Skill 所需的公共模组（不自动克隆安装）。\n"
            "搜索顺序：$PLANNERS_MODULES_HOME → 祖先/分类目录 → $PLANNERS_MODULES_INSTALL_DIR (~/.planners-modules) → ~/.agents|~/.codex|~/.claude|~/.gemini/config/skills"
        )
        return 0
    if "--check" in argv:
        ok = True
        for module in CHECK_REQUIRED_MODULES:
            try:
                print(f"✓ {module} → {resolve_module(module)}")
            except ValueError as error:
                ok = False
                print(f"✗ {module}：{str(error).splitlines()[0]}")
        for module in CHECK_OPTIONAL_MODULES:
            try:
                print(f"✓ {module}（可选增强）→ {resolve_module(module)}")
            except ValueError:
                print(f"- {module}（可选增强，未安装；按需跳过）")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
