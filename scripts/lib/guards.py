"""Asymmetric single-source Text Guard and Asset Guard for planners-board (ADR-0002, ADR-0011)."""
from collections import Counter
import re
import unicodedata

from lib.common import sha256_bytes

ID_ATTR = "data-workbench-id"
XLINK = "{http://www.w3.org/1999/xlink}href"
EXEMPT_ROLES = frozenset({"chrome", "axis-tick"})
_HIDDEN_TAGS = frozenset(
    {"defs", "clipPath", "mask", "pattern", "symbol", "metadata", "title", "desc"}
)
_LIST_PREFIX_RE = re.compile(r"^\s*(?:>\s*|[-*+•·●○▪■□]\s+|\d+[.)、]\s+)")
_MD_RULE_RE = re.compile(r"^[\s|:\-*_=─—]+$")
_CLAUSE_SPLIT_RE = re.compile(r"[。！？；|]+|(?<!\d)[.!?](?!\d)")
_REMAINDER_PUNCT_RE = re.compile(r"[\n，,、：:；;。！？!?\-—()（）【】\[\]\"'“”‘’]+")


def norm_compact(value):
    """NFKC-normalize and strip all whitespace for tspan-wrapping-immune comparison."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or ""))


def texts_equivalent(a, b):
    """Return True when two text values match after tspan joining and whitespace normalization."""
    return norm_compact(a) == norm_compact(b)


def join_text_element(node):
    """Join contiguous <tspan> children inside a <text> element cleanly."""
    if not list(node):
        return "".join(node.itertext())
    parts = []
    if node.text and (node.text.strip() or "\n" not in node.text):
        parts.append(node.text)
    for child in node:
        tag = child.tag.split("}")[-1]
        if tag == "tspan":
            parts.append(join_text_element(child))
        else:
            parts.append("".join(child.itertext()))
        if child.tail and (child.tail.strip() or "\n" not in child.tail):
            parts.append(child.tail)
    return "".join(parts)


def manuscript_text(value):
    """Strip Markdown formatting tokens and fenced code blocks while preserving prose and numbers."""
    from lib.doc_assets import IMAGE_REF_RE, mask_markdown_non_prose, strip_fenced_code_blocks

    raw = strip_fenced_code_blocks(str(value or ""))
    masked = mask_markdown_non_prose(raw, mask_frontmatter=False)
    pieces = []
    cursor = 0
    for match in IMAGE_REF_RE.finditer(masked):
        start, end = match.span()
        pieces.append(raw[cursor:start])
        cursor = end
    pieces.append(raw[cursor:])
    value = "".join(pieces)
    value = re.sub(r"\[([^\]]+)\]\([^\n]*?\)", r"\1", value)
    value = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", value)
    value = re.sub(r"(\*\*|__)(.+?)\1", r"\2", value)
    value = re.sub(r"(?<!\w)([*_])(.+?)\1(?!\w)", r"\2", value)
    return value.replace("`", "")


def baseline_clauses(title, content):
    """Extract normalized meaningful clauses from confirmed title and content."""
    clauses = []
    seen = set()
    for source_name, raw in (("title", title), ("content", content)):
        plain = manuscript_text(raw)
        for raw_line in plain.splitlines():
            line = _LIST_PREFIX_RE.sub("", raw_line).strip()
            if not line or _MD_RULE_RE.fullmatch(line):
                continue
            for part in _CLAUSE_SPLIT_RE.split(line):
                clause = part.strip()
                norm = norm_compact(clause)
                if len(norm) < 2 or re.fullmatch(r"[\W_]+", norm):
                    continue
                if norm in seen:
                    continue
                seen.add(norm)
                clauses.append((source_name, clause, norm))
    return clauses


def extract_svg_text_runs(tree):
    """Walk SVG tree and collect visible text elements with inherited data-role awareness."""
    runs = []

    def visit(node, hidden=False, inherited_role=""):
        tag = node.tag.split("}")[-1]
        hidden = hidden or tag in _HIDDEN_TAGS
        hidden = (
            hidden
            or node.get("display") == "none"
            or bool(re.search(r"display\s*:\s*none", node.get("style", "")))
        )
        role = node.get("data-role") or inherited_role
        if tag == "text" and not hidden:
            eid = node.get(ID_ATTR) or node.get("id") or ""
            raw = join_text_element(node)
            compact = norm_compact(raw)
            runs.append(
                {
                    "element_id": eid,
                    "raw": raw,
                    "compact": compact,
                    "role": role,
                    "exempt": role in EXEMPT_ROLES,
                }
            )
            return
        for child in node:
            visit(child, hidden, role)

    visit(tree)
    return runs


def collect_elements_by_id(tree):
    """Map stable element identity (data-workbench-id or id) to XML node."""
    mapping = {}
    for node in tree.iter():
        eid = node.get(ID_ATTR) or node.get("id")
        if eid and eid not in mapping:
            mapping[eid] = node
    return mapping


def _superseded_parts(superseded_texts):
    full_compacts = set()
    sub_parts = set()
    for raw in superseded_texts:
        comp = norm_compact(raw)
        if len(comp) >= 2:
            full_compacts.add(comp)
            sub_parts.add(comp)
        for seg in _CLAUSE_SPLIT_RE.split(str(raw or "")):
            seg_comp = norm_compact(seg)
            if len(seg_comp) >= 2 and not re.fullmatch(r"[\W_]+", seg_comp):
                sub_parts.add(seg_comp)
    return full_compacts, sub_parts


def _clause_superseded(clause_norm, full_compacts, sub_parts, svg_concat):
    """Return True when a missing baseline clause was legitimately replaced or deleted."""
    if any(clause_norm in oc for oc in full_compacts):
        return True
    matched = sorted((part for part in sub_parts if part in clause_norm), key=len, reverse=True)
    if not matched:
        return False
    remainder = clause_norm
    for part in matched:
        remainder = remainder.replace(part, "\n")
    leftovers = [
        chunk
        for chunk in _REMAINDER_PUNCT_RE.split(remainder)
        if len(chunk) >= 2 and not re.fullmatch(r"[\W_]+", chunk)
    ]
    return all(chunk in svg_concat for chunk in leftovers)


def _collect_ledger_superseded(ledger, authorized_old_compacts=()):
    superseded = [val for val in (authorized_old_compacts or ()) if val]
    human_edits = (ledger or {}).get("edits") or {}
    human_deleted = (ledger or {}).get("deleted") or {}
    authorized_rewrites = (ledger or {}).get("authorized_rewrites") or {}

    for entry in human_deleted.values():
        if not isinstance(entry, dict):
            continue
        if entry.get("text") and not entry.get("existed_elsewhere"):
            superseded.append(entry["text"])
        for orig in entry.get("original_texts") or ():
            if orig:
                superseded.append(orig)

    for entry in human_edits.values():
        if not isinstance(entry, dict):
            continue
        if entry.get("original_text") and not entry.get("original_existed_elsewhere"):
            superseded.append(entry["original_text"])
        for orig in entry.get("original_texts") or ():
            if orig:
                superseded.append(orig)

    for entry in authorized_rewrites.values():
        if not isinstance(entry, dict):
            continue
        for orig in entry.get("original_texts") or ():
            if orig:
                superseded.append(orig)

    return superseded


def analyze_baseline_copy(
    tree_or_runs,
    title,
    content,
    *,
    human_text_ledger=None,
    authorized=(),
    authorized_old_compacts=(),
    apply_ledger=True,
):
    """Single-source baseline copy analyzer shared by Text Guard, copy_audit, and snapshot delta."""
    runs = tree_or_runs if isinstance(tree_or_runs, list) else extract_svg_text_runs(tree_or_runs)
    authorized_set = set(authorized or ())
    ledger = (human_text_ledger or {}) if apply_ledger else {}
    human_edits = ledger.get("edits") or {}
    human_deleted = ledger.get("deleted") or {}
    authorized_rewrites = ledger.get("authorized_rewrites") or {}

    exempt_text = []
    non_exempt_runs = []
    for run in runs:
        if not run["compact"]:
            continue
        if run["exempt"]:
            exempt_text.append({"element_id": run["element_id"], "role": run["role"], "text": run["raw"]})
            continue
        non_exempt_runs.append(run)

    allowed_baseline = norm_compact("\n".join(manuscript_text(x) for x in (title, content)))
    baseline_sha256 = sha256_bytes(allowed_baseline.encode("utf-8"))
    svg_concat = "".join(r["compact"] for r in non_exempt_runs)

    superseded_texts = _collect_ledger_superseded(ledger, authorized_old_compacts) if apply_ledger else []
    full_compacts, sub_parts = _superseded_parts(superseded_texts)

    missing_text = []
    clauses = baseline_clauses(title, content)
    if clauses:
        for source_name, clause, clause_norm in clauses:
            if clause_norm in svg_concat:
                continue
            if apply_ledger and _clause_superseded(clause_norm, full_compacts, sub_parts, svg_concat):
                continue
            missing_text.append({"source": source_name, "text": clause})
    elif allowed_baseline and allowed_baseline not in svg_concat:
        if not (apply_ledger and _clause_superseded(allowed_baseline, full_compacts, sub_parts, svg_concat)):
            missing_text.append({"source": "baseline", "text": str(title or content or "").strip()})

    if apply_ledger and authorized_rewrites:
        for eid, entry in authorized_rewrites.items():
            if eid in authorized_set or eid in human_edits or eid in human_deleted:
                continue
            rw_text = (entry or {}).get("text") or ""
            for _src, clause, clause_norm in baseline_clauses("", rw_text):
                if clause_norm not in svg_concat:
                    missing_text.append({"source": "authorized_rewrite", "text": clause})

    human_edit_compacts = {
        eid: norm_compact(entry.get("text", ""))
        for eid, entry in human_edits.items()
        if isinstance(entry, dict)
    }
    authorized_rewrite_compacts = {
        eid: norm_compact(entry.get("text", ""))
        for eid, entry in authorized_rewrites.items()
        if isinstance(entry, dict)
    }

    added_text = []
    for run in non_exempt_runs:
        eid = run["element_id"]
        compact = run["compact"]
        if apply_ledger:
            if eid in authorized_set:
                continue
            if eid in human_edit_compacts and human_edit_compacts[eid] == compact:
                continue
            if eid in authorized_rewrite_compacts and authorized_rewrite_compacts[eid] == compact:
                continue
        if compact in allowed_baseline:
            continue
        added_text.append({"element_id": eid, "text": run["raw"]})

    return {
        "baseline_sha256": baseline_sha256,
        "missing_text": missing_text,
        "added_text": added_text,
        "exempt_text": exempt_text,
        "non_exempt_runs": non_exempt_runs,
    }


def diff_svg_text_runs(before_tree, after_tree):
    """Compare non-exempt SVG text runs between two trees when no baseline copy text exists."""
    before_runs = [r for r in extract_svg_text_runs(before_tree) if not r["exempt"] and r["compact"]]
    after_runs = [r for r in extract_svg_text_runs(after_tree) if not r["exempt"] and r["compact"]]
    before_concat = "".join(r["compact"] for r in before_runs)
    after_concat = "".join(r["compact"] for r in after_runs)
    missing_text = [
        {"element_id": run["element_id"], "text": run["raw"]}
        for run in before_runs
        if run["compact"] not in after_concat
    ]
    added_text = [
        {"element_id": run["element_id"], "text": run["raw"]}
        for run in after_runs
        if run["compact"] not in before_concat
    ]
    return {"missing_text": missing_text, "added_text": added_text}


def evaluate_text_guard(
    tree,
    human_text_ledger,
    page_input,
    *,
    authorized=(),
    prev_tree=None,
    freeze_prev_text=False,
):
    """Enforce asymmetric Text Guard (ADR-0011) in a single pass over the SVG tree.

    Hard-blocking violations:
    1. Overwriting/dropping human browser edits or resurrecting deleted elements/text
       (excluding explicitly authorized rewrite_elements).
    2. Omitting, abbreviating, or mutating any confirmed baseline clause
       (accounting for human_text_ledger overlay and authorized rewrites).
    3. Mutating text under an explicit task `freeze_text=True` lock.

    Non-blocking transparent report:
    - `added_text`: non-exempt canvas text beyond confirmed baseline + ledger overlay.
    """
    authorized_set = set(authorized or ())
    ledger = human_text_ledger or {}
    human_edits = ledger.get("edits") or {}
    human_deleted = ledger.get("deleted") or {}

    authorized_old_compacts = set()
    if prev_tree is not None and authorized_set:
        prev_lookup = collect_elements_by_id(prev_tree)
        for eid in authorized_set:
            pnode = prev_lookup.get(eid)
            if pnode is not None and pnode.tag.split("}")[-1] == "text":
                comp = norm_compact(join_text_element(pnode))
                if comp:
                    authorized_old_compacts.add(comp)

    lookup = collect_elements_by_id(tree)
    runs = extract_svg_text_runs(tree)
    non_exempt_runs = [r for r in runs if not r["exempt"] and r["compact"]]
    exempt_text = [
        {"element_id": r["element_id"], "role": r["role"], "text": r["raw"]}
        for r in runs
        if r["exempt"] and r["compact"]
    ]

    violations = []

    # 1a. Human text edits must remain present and verbatim-equivalent (tspan/whitespace normalized).
    for eid, entry in human_edits.items():
        if eid in authorized_set:
            continue
        node = lookup.get(eid)
        expected = entry.get("text", "")
        if node is None:
            violations.append(
                {
                    "kind": "missing_human_text",
                    "element_id": eid,
                    "expected_text": expected,
                }
            )
            continue
        actual = join_text_element(node)
        if not texts_equivalent(actual, expected):
            violations.append(
                {
                    "kind": "altered_human_text",
                    "element_id": eid,
                    "expected_text": expected,
                    "actual_text": actual,
                }
            )

    # 1b. Explicitly deleted elements (and their deleted text) must not be resurrected.
    non_exempt_compacts = {r["compact"] for r in non_exempt_runs}
    edited_compacts = {norm_compact(e.get("text", "")) for e in human_edits.values() if isinstance(e, dict)}
    for eid, entry in human_deleted.items():
        if eid in authorized_set:
            continue
        if eid in lookup:
            violations.append(
                {
                    "kind": "resurrected_deleted_element",
                    "element_id": eid,
                }
            )
            continue
        del_text = entry.get("text") or ""
        del_compact = norm_compact(del_text)
        if (
            del_compact
            and not entry.get("existed_elsewhere")
            and del_compact not in edited_compacts
            and del_compact in non_exempt_compacts
        ):
            violations.append(
                {
                    "kind": "resurrected_deleted_text",
                    "element_id": eid,
                    "text": del_text,
                }
            )

    # 2. Asymmetric confirmed baseline copy verification (hard-block missing/mutated, report added_text).
    copy_confirmed = (page_input or {}).get("copy_confirmed") is True
    missing_text = []
    added_text = []
    baseline_sha256 = None
    if copy_confirmed:
        analysis = analyze_baseline_copy(
            runs,
            (page_input or {}).get("title") or "",
            (page_input or {}).get("content") or "",
            human_text_ledger=ledger,
            authorized=authorized_set,
            authorized_old_compacts=authorized_old_compacts,
            apply_ledger=True,
        )
        baseline_sha256 = analysis["baseline_sha256"]
        missing_text = analysis["missing_text"]
        added_text = analysis["added_text"]
        exempt_text = analysis["exempt_text"]
        for item in missing_text:
            violations.append(
                {
                    "kind": "baseline_copy_missing",
                    "source": item["source"],
                    "text": item["text"],
                }
            )

    # 3. Explicit task freeze_text lock against prev_tree.
    if freeze_prev_text and prev_tree is not None:
        prev_runs = [
            r
            for r in extract_svg_text_runs(prev_tree)
            if not r["exempt"] and r["compact"] and r["element_id"] not in authorized_set
        ]
        curr_runs = [r for r in non_exempt_runs if r["element_id"] not in authorized_set]
        prev_concat = "".join(r["compact"] for r in prev_runs)
        curr_concat = "".join(r["compact"] for r in curr_runs)
        prev_counter = Counter(prev_concat)
        curr_counter = Counter(curr_concat)
        if prev_counter != curr_counter:
            missing_chars = dict(prev_counter - curr_counter)
            added_chars = dict(curr_counter - prev_counter)
            if missing_chars:
                violations.append(
                    {
                        "kind": "layout_only_text_removed",
                        "missing_runs": [r["raw"] for r in prev_runs if r["compact"] not in curr_concat][:10],
                        "missing_chars": missing_chars,
                    }
                )
            if added_chars:
                violations.append(
                    {
                        "kind": "layout_only_text_added",
                        "added_runs": [r["raw"] for r in curr_runs if r["compact"] not in prev_concat][:10],
                        "added_chars": added_chars,
                    }
                )

    return {
        "violations": violations,
        "added_text": added_text,
        "missing_text": missing_text,
        "exempt_text": exempt_text,
        "baseline_sha256": baseline_sha256,
        "copy_confirmed": copy_confirmed,
    }


def verify_text_guard(tree, human_text_ledger, page_input, authorized=(), prev_tree=None, freeze_prev_text=False):
    """Return hard-blocking Text Guard violations from single-source evaluate_text_guard."""
    return evaluate_text_guard(
        tree,
        human_text_ledger,
        page_input,
        authorized=authorized,
        prev_tree=prev_tree,
        freeze_prev_text=freeze_prev_text,
    )["violations"]


def verify_asset_guard(tree, human_asset_ledger, frozen_assets, authorized=()):
    """Enforce Asset Guard: protect browser-swapped and frozen image hashes."""
    authorized_set = set(authorized or ())
    ledger = human_asset_ledger or {}
    if not ledger:
        return []

    lookup = collect_elements_by_id(tree)
    by_id = {a.get("element_id"): a for a in (frozen_assets or []) if a.get("element_id")}
    violations = []

    for eid, expected in ledger.items():
        if eid in authorized_set:
            continue
        node = lookup.get(eid)
        if node is None or node.tag.split("}")[-1] != "image":
            violations.append(
                {
                    "kind": "missing_human_asset",
                    "element_id": eid,
                    "expected_sha256": expected.get("sha256"),
                }
            )
            continue
        actual_asset = by_id.get(eid) or {}
        expected_sha = expected.get("sha256")
        expected_src_sha = expected.get("source_sha256")
        actual_sha = actual_asset.get("sha256")
        actual_src_sha = actual_asset.get("source_sha256")
        sha_matches = (
            (expected_sha and actual_sha == expected_sha)
            or (expected_src_sha and actual_src_sha == expected_src_sha)
        )
        if expected_sha and not sha_matches:
            violations.append(
                {
                    "kind": "altered_human_asset",
                    "element_id": eid,
                    "expected_sha256": expected_sha,
                    "actual_sha256": actual_sha,
                }
            )
            continue
        expected_par = expected.get("preserve_aspect_ratio")
        if expected_par is not None and node.get("preserveAspectRatio") != expected_par:
            violations.append(
                {
                    "kind": "altered_human_asset_aspect",
                    "element_id": eid,
                    "expected_preserve_aspect_ratio": expected_par,
                    "actual_preserve_aspect_ratio": node.get("preserveAspectRatio"),
                }
            )

    return violations
