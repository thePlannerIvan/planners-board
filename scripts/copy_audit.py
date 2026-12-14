"""Asymmetric SVG copy audit projecting single-source lib/guards.py results (ADR-0011)."""
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from lib.guards import evaluate_text_guard  # noqa: E402


def audit_copy(root, page, svg_path, human_text_ledger=None, *, authorized=(), tree=None):
    """Compare SVG visible text runs against confirmed baseline copy via lib/guards.py.

    - Reuses single-source asymmetric Text Guard (exempting only chrome & axis-tick).
    - Missing/altered confirmed baseline clauses emit COPY_MISSING_FROM_SVG error.
    - Purely additive non-exempt text emits COPY_ADDED_TEXT warning (non-blocking).
    """
    page = page or {}
    baseline = Path(root) / "_internal" / "content" / "page_content.json"
    result = {
        "status": "unchecked",
        "baseline": str(baseline),
        "page_key": page.get("page_key", Path(svg_path).stem),
        "issues": [],
        "added_text": [],
        "missing_text": [],
        "exempt_text": [],
    }
    if page.get("copy_confirmed") is not True:
        result["issues"] = [
            {
                "severity": "info",
                "code": "COPY_UNCHECKED",
                "message": "Page copy_confirmed is false; copy audit skipped.",
            }
        ]
        return result

    svg_tree = tree if tree is not None else ET.parse(svg_path).getroot()
    eval_res = evaluate_text_guard(
        svg_tree,
        human_text_ledger,
        page,
        authorized=authorized,
    )
    result["baseline_sha256"] = eval_res["baseline_sha256"]
    result["added_text"] = eval_res["added_text"]
    result["missing_text"] = eval_res["missing_text"]
    result["exempt_text"] = eval_res["exempt_text"]

    issues = []
    if result["missing_text"]:
        issues.append(
            {
                "severity": "error",
                "code": "COPY_MISSING_FROM_SVG",
                "message": "Confirmed page title/content contains segments missing or altered in SVG text.",
            }
        )
    if result["added_text"]:
        issues.append(
            {
                "severity": "warning",
                "code": "COPY_ADDED_TEXT",
                "message": "SVG contains non-exempt text beyond confirmed baseline copy; review added labels and disclose on delivery.",
            }
        )
    result["issues"] = issues
    if result["missing_text"]:
        result["status"] = "error"
    elif result["added_text"]:
        result["status"] = "warning"
    else:
        result["status"] = "matched"
    return result
