"""Three-way Text Guard and Asset Guard for planners-board (ADR-0002)."""
from collections import Counter
import re
import unicodedata
from pathlib import Path

ID_ATTR = "data-workbench-id"
XLINK = "{http://www.w3.org/1999/xlink}href"
EXEMPT_ROLES = frozenset({"chrome", "axis-tick"})
_HIDDEN_TAGS = frozenset(
    {"defs", "clipPath", "mask", "pattern", "symbol", "metadata", "title", "desc"}
)
_LIST_PREFIX_RE = re.compile(r"^\s*(?:>\s*|[-*+•·●○▪■□]\s+|\d+[.)、]\s+)")
_MD_RULE_RE = re.compile(r"^[\s|:\-*_=─—]+$")
_CLAUSE_SPLIT_RE = re.compile(r"[。！？；|]+|(?<!\d)[.!?](?!\d)")


def norm_compact(value):
    """NFKC-normalize and strip all whitespace for tspan-wrapping-immune comparison."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or ""))


def norm_space(value):
    """NFKC-normalize and collapse whitespace runs to single spaces."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value or "")).strip()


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
    """Strip Markdown formatting tokens while preserving prose and numbers."""
    from lib.doc_assets import mask_markdown_non_prose

    raw = str(value or "")
    masked = mask_markdown_non_prose(raw, mask_frontmatter=False)
    img_re = re.compile(r"!\[[^\]]*\]\((?:<[^>]+>|[^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
    pieces = []
    cursor = 0
    for match in img_re.finditer(masked):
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


def verify_text_guard(tree, human_text_ledger, page_input, authorized=(), prev_tree=None, freeze_prev_text=False):
    """Enforce three-way Text Guard without locking geometric coordinates.

    1. Human text edits & explicit deletions (hard lock, excluding authorized rewrite_elements).
    2. Confirmed baseline copy (bidirectional check when copy_confirmed is True).
    3. Layout/theme-only baseline text freeze (exact multiset match against prev_tree).
    """
    authorized_set = set(authorized or ())
    authorized_old_compacts = set()
    if prev_tree is not None and authorized_set:
        prev_lookup = collect_elements_by_id(prev_tree)
        for eid in authorized_set:
            pnode = prev_lookup.get(eid)
            if pnode is not None and pnode.tag.split("}")[-1] == "text":
                comp = norm_compact(join_text_element(pnode))
                if comp:
                    authorized_old_compacts.add(comp)
    ledger = human_text_ledger or {}
    human_edits = ledger.get("edits") or {}
    human_deleted = ledger.get("deleted") or {}

    lookup = collect_elements_by_id(tree)
    runs = extract_svg_text_runs(tree)
    non_exempt_runs = [r for r in runs if not r["exempt"] and r["compact"]]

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
    edited_compacts = {norm_compact(e.get("text", "")) for e in human_edits.values()}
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

    # 2. Confirmed baseline copy bidirectional verification.
    if (page_input or {}).get("copy_confirmed") is True:
        title = page_input.get("title") or ""
        content = page_input.get("content") or ""
        allowed_baseline = norm_compact("\n".join(manuscript_text(x) for x in (title, content)))
        svg_concat = "".join(r["compact"] for r in non_exempt_runs)

        for source_name, clause, clause_norm in baseline_clauses(title, content):
            if clause_norm not in svg_concat:
                if any(clause_norm in oc or oc in clause_norm for oc in authorized_old_compacts if len(oc) >= 2):
                    continue
                deleted_compacts = {
                    norm_compact(e.get("text", ""))
                    for e in human_deleted.values()
                    if e.get("text")
                }
                if any(clause_norm in dc or dc in clause_norm for dc in deleted_compacts if len(dc) >= 2):
                    continue
                violations.append(
                    {
                        "kind": "baseline_copy_missing",
                        "source": source_name,
                        "text": clause,
                    }
                )

        human_edit_compacts = {
            eid: norm_compact(entry.get("text", ""))
            for eid, entry in human_edits.items()
        }
        for run in non_exempt_runs:
            eid = run["element_id"]
            compact = run["compact"]
            if eid in authorized_set:
                continue
            if eid in human_edit_compacts and human_edit_compacts[eid] == compact:
                continue
            if compact in allowed_baseline:
                continue
            violations.append(
                {
                    "kind": "unconfirmed_text_addition",
                    "element_id": eid,
                    "text": run["raw"],
                }
            )

    # 3. Layout/theme-only freeze against prev_tree when no copy edits were requested.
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

    return violations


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
