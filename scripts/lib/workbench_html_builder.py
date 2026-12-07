"""Single-file Workbench HTML assembler and source fingerprint helper."""
import json
from pathlib import Path
import re
import sys

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from lib.common import sha256_file  # noqa: E402

SKILL_ROOT = Path(__file__).resolve().parents[2]
ASSETS_DIR = SKILL_ROOT / "assets" / "workbench"
WORKBENCH_TOKENS_PATH = SKILL_ROOT / "assets" / "workbench-tokens.css"
SHELL_PATH = ASSETS_DIR / "shell.html"
UI_BASE_CSS_PATH = ASSETS_DIR / "ui-base.css"
WORKBENCH_CSS_PATH = ASSETS_DIR / "workbench.css"
LOGICS_MARK_PATH = ASSETS_DIR / "logics-mark.svg"
ICONS_JS_PATH = ASSETS_DIR / "icons.js"

WORKBENCH_SCRIPTS = (
    "icons.js",
    "js/core/transport.js",
    "js/core/rail.js",
    "js/core/stage-viewer.js",
    "js/core/annotations.js",
    "js/slides/state-store.js",
    "js/slides/selection-edit.js",
    "js/slides/find-replace.js",
    "js/slides/galleries.js",
    "js/slides/controller.js",
)

_PLACEHOLDER_RE = re.compile(
    r"__(?:WORKBENCH_TOKENS|UI_BASE_CSS|WORKBENCH_CSS|BRAND_MARK|DATA|SCRIPTS)__"
)
_CLOSING_SCRIPT_RE = re.compile(r"</script", re.IGNORECASE)


def all_participating_files():
    """Return all deterministic source files that participate in Workbench HTML assembly."""
    script_files = sorted(ASSETS_DIR.glob("js/**/*.js"))
    files = [
        Path(__file__).resolve(),
        SHELL_PATH,
        UI_BASE_CSS_PATH,
        WORKBENCH_CSS_PATH,
        LOGICS_MARK_PATH,
        ICONS_JS_PATH,
        *script_files,
        WORKBENCH_TOKENS_PATH,
    ]
    return [path for path in files if path.is_file()]


def builder_fingerprint():
    """Compute combined hash across all participating CSS, JS, HTML shell, tokens, and builder."""
    return ":".join(sha256_file(path, missing_ok=True) for path in all_participating_files())


def _safe_inline_script(source):
    return _CLOSING_SCRIPT_RE.sub(r"<\\/script", source)


def _ui_base_css():
    return UI_BASE_CSS_PATH.read_text(encoding="utf-8")


def _brand_mark_svg():
    raw = LOGICS_MARK_PATH.read_text(encoding="utf-8").strip()
    return raw.replace(
        "<svg ",
        '<svg class="review-brand-mark" width="22" height="22" aria-hidden="true" focusable="false" ',
        1,
    )


def build_workbench_html(data, template_path=None):
    """Assemble a self-contained single-file Workbench HTML page preserving {{REVIEW_BRIDGE}}."""
    tpl_file = Path(template_path) if template_path else SHELL_PATH
    if not tpl_file.is_file():
        tpl_file = SHELL_PATH
    template = tpl_file.read_text(encoding="utf-8")
    tokens = WORKBENCH_TOKENS_PATH.read_text(encoding="utf-8")
    ui_css = _ui_base_css()
    workbench_css = WORKBENCH_CSS_PATH.read_text(encoding="utf-8")
    scripts = "\n".join(
        _safe_inline_script((ASSETS_DIR / rel).read_text(encoding="utf-8"))
        for rel in WORKBENCH_SCRIPTS
    )
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    replacements = {
        "__WORKBENCH_TOKENS__": tokens,
        "__UI_BASE_CSS__": ui_css,
        "__WORKBENCH_CSS__": workbench_css,
        "__BRAND_MARK__": _brand_mark_svg(),
        "__DATA__": payload,
        "__SCRIPTS__": scripts,
    }
    return _PLACEHOLDER_RE.sub(lambda match: replacements[match.group(0)], template)
