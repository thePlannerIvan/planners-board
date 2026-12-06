"""Bidirectional SVG copy audit reusing guards.py three-way text extraction."""
import hashlib
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from lib.guards import (  # noqa: E402
    baseline_clauses,
    extract_svg_text_runs,
    manuscript_text,
    norm_compact,
)


def audit_copy(root, page, svg_path, human_text_ledger=None):
    """Compare SVG visible text runs against confirmed page title/content.

    Reuses guards.py three-way extraction:
    - Joins <tspan> children and normalizes whitespace.
    - Exempts ONLY data-role="chrome" and data-role="axis-tick".
    - Audits regular prose AND chart data labels / diagram node text.
    """
    page = page or {}
    baseline = Path(root) / "_internal" / "content" / "page_content.json"
    result = {
        "status": "unchecked",
        "baseline": str(baseline),
        "page_key": page.get("page_key", Path(svg_path).stem),
        "issues": [],
        "suspect_text": [],
        "missing_text": [],
        "exempt_text": [],
    }
    if page.get("copy_confirmed") is not True:
        result["issues"] = [
            {
                "severity": "info",
                "code": "COPY_UNCHECKED",
                "message": "Page copy_confirmed is false; bidirectional copy audit skipped.",
            }
        ]
        return result

    title = page.get("title") or ""
    content = page.get("content") or ""
    allowed_baseline = norm_compact("\n".join(manuscript_text(x) for x in (title, content)))
    result["baseline_sha256"] = hashlib.sha256(allowed_baseline.encode("utf-8")).hexdigest()

    tree = ET.parse(svg_path).getroot()
    runs = extract_svg_text_runs(tree)

    ledger = human_text_ledger or {}
    human_edits = {
        eid: norm_compact(entry.get("text", ""))
        for eid, entry in (ledger.get("edits") or {}).items()
    }
    deleted_compacts = {
        norm_compact(entry.get("text", ""))
        for entry in (ledger.get("deleted") or {}).values()
        if entry.get("text")
    }

    non_exempt_runs = []
    for run in runs:
        if not run["compact"]:
            continue
        if run["exempt"]:
            result["exempt_text"].append({"element_id": run["element_id"], "role": run["role"], "text": run["raw"]})
            continue
        non_exempt_runs.append(run)
        eid = run["element_id"]
        compact = run["compact"]
        if eid in human_edits and human_edits[eid] == compact:
            continue
        if compact not in allowed_baseline:
            result["suspect_text"].append({"element_id": eid, "text": run["raw"]})

    svg_concat = "".join(r["compact"] for r in non_exempt_runs)
    for source_name, clause, clause_norm in baseline_clauses(title, content):
        if clause_norm not in svg_concat:
            if any(clause_norm in dc or dc in clause_norm for dc in deleted_compacts if len(dc) >= 2):
                continue
            result["missing_text"].append({"source": source_name, "text": clause})

    issues = []
    if result["suspect_text"]:
        issues.append(
            {
                "severity": "warning",
                "code": "COPY_NOT_IN_BASELINE",
                "message": "SVG contains text not found in the confirmed page copy; review additions or authorized revisions.",
            }
        )
    if result["missing_text"]:
        issues.append(
            {
                "severity": "warning",
                "code": "COPY_MISSING_FROM_SVG",
                "message": "Confirmed page title/content contains segments missing or truncated in SVG text.",
            }
        )
    result["issues"] = issues
    result["status"] = "warning" if issues else "matched"
    return result
