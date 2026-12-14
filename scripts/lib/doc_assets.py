"""Pure Markdown non-prose masking, image reference extraction, and path-containment helpers."""
import os
from pathlib import Path
import re

_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
IMAGE_REF_RE = re.compile(
    r'!\[((?:\\\]|[^\]])*)\]\(\s*(<[^>\r\n]+>|[^)\s]+)(?:\s+(?:"(?:\\"|[^"])*"|\'(?:\\\'|[^\'])*\'|\([^)\r\n]*\)))?\s*\)'
)
_IMAGE_REF_RE = IMAGE_REF_RE
_NON_RELATIVE_RE = re.compile(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*:|/|\\|~)")


def _mask_inline_code_spans(text):
    """Replace inline code spans (single or N-backtick) with spaces, respecting backslash escapes."""
    out = []
    i = 0
    length = len(text)
    while i < length:
        if text[i] == "\\" and i + 1 < length:
            out.append(text[i : i + 2])
            i += 2
            continue
        if text[i] == "`":
            tick_len = 0
            while i + tick_len < length and text[i + tick_len] == "`":
                tick_len += 1
            search = i + tick_len
            close_idx = -1
            while search < length:
                if text[search] == "`":
                    run = 0
                    while search + run < length and text[search + run] == "`":
                        run += 1
                    if run == tick_len:
                        close_idx = search
                        break
                    search += run
                else:
                    search += 1
            if close_idx != -1:
                span_len = close_idx + tick_len - i
                out.append(" " * span_len)
                i = close_idx + tick_len
                continue
            out.append(text[i : i + tick_len])
            i += tick_len
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _is_fence_close(line_text, fence_char, fence_len):
    match = _FENCE_CLOSE_RE.match(line_text)
    return bool(match and match.group(1)[0] == fence_char and len(match.group(1)) >= fence_len)


def _blank_preserving_eol(line_text):
    return "".join(ch if ch in ("\r", "\n") else " " for ch in line_text)


def strip_fenced_code_blocks(raw):
    """Remove CommonMark backtick/tilde fenced code blocks while preserving surrounding Markdown."""
    text = raw if isinstance(raw, str) else str(raw or "")
    lines = text.splitlines(keepends=True)
    out = []
    idx = 0
    while idx < len(lines):
        stripped_eol = lines[idx].rstrip("\r\n")
        fence_match = _FENCE_OPEN_RE.match(stripped_eol)
        if fence_match:
            fence_seq = fence_match.group(1)
            fence_char = fence_seq[0]
            fence_len = len(fence_seq)
            info = fence_match.group(2) or ""
            if not (fence_char == "`" and "`" in info):
                idx += 1
                while idx < len(lines) and not _is_fence_close(lines[idx].rstrip("\r\n"), fence_char, fence_len):
                    idx += 1
                if idx < len(lines):
                    idx += 1
                continue
        out.append(lines[idx])
        idx += 1
    return "".join(out)


def mask_markdown_non_prose(raw, *, mask_frontmatter=True):
    """Return a length-preserving string where YAML frontmatter, code fences, and inline code become spaces."""
    text = raw if isinstance(raw, str) else str(raw or "")
    lines = text.splitlines(keepends=True)
    out_lines = list(lines)
    idx = 0
    if mask_frontmatter and len(lines) >= 2 and lines[0].rstrip("\r\n").strip() == "---":
        for end_idx in range(1, len(lines)):
            if lines[end_idx].rstrip("\r\n").strip() in ("---", "..."):
                for k in range(0, end_idx + 1):
                    out_lines[k] = _blank_preserving_eol(out_lines[k])
                idx = end_idx + 1
                break

    while idx < len(lines):
        stripped_eol = lines[idx].rstrip("\r\n")
        fence_match = _FENCE_OPEN_RE.match(stripped_eol)
        if fence_match:
            fence_seq = fence_match.group(1)
            fence_char = fence_seq[0]
            fence_len = len(fence_seq)
            info = fence_match.group(2) or ""
            if not (fence_char == "`" and "`" in info):
                out_lines[idx] = _blank_preserving_eol(out_lines[idx])
                idx += 1
                while idx < len(lines) and not _is_fence_close(lines[idx].rstrip("\r\n"), fence_char, fence_len):
                    out_lines[idx] = _blank_preserving_eol(out_lines[idx])
                    idx += 1
                if idx < len(lines):
                    out_lines[idx] = _blank_preserving_eol(out_lines[idx])
                    idx += 1
                continue
        idx += 1

    return _mask_inline_code_spans("".join(out_lines))


def extract_image_refs(raw):
    """Extract Markdown image references while ignoring YAML frontmatter, code fences, and inline code."""
    text = raw if isinstance(raw, str) else str(raw or "")
    masked = mask_markdown_non_prose(text, mask_frontmatter=True)
    refs = []
    for match in _IMAGE_REF_RE.finditer(masked):
        orig = _IMAGE_REF_RE.fullmatch(text[match.start() : match.end()])
        target = orig if orig is not None else match
        ref_path = re.sub(r"^<|>$", "", target.group(2))
        refs.append({"alt": target.group(1), "path": ref_path})
    return refs


def is_relative_asset_path(rel_path):
    """Return True if rel_path is a non-empty relative path without URL scheme, leading slash, backslash, or tilde."""
    return (
        isinstance(rel_path, str)
        and rel_path.strip() != ""
        and _NON_RELATIVE_RE.search(rel_path) is None
    )


def resolve_inside(doc_path, rel_path):
    """Resolve rel_path against doc_path's directory, rejecting lexical escapes."""
    if not is_relative_asset_path(rel_path):
        return None
    root = Path(os.path.abspath(str(Path(doc_path).parent)))
    target = Path(os.path.abspath(str(root / rel_path)))
    root_str = str(root)
    prefix = root_str if root_str.endswith(os.sep) else root_str + os.sep
    if not str(target).startswith(prefix):
        return None
    return target


def real_path_inside(doc_path, file_path):
    """Return True if realpath(file_path) resolves strictly inside realpath(doc_path.parent)."""
    try:
        root_real = os.path.realpath(os.path.abspath(str(Path(doc_path).parent)))
        target_real = os.path.realpath(str(file_path))
        prefix = root_real if root_real.endswith(os.sep) else root_real + os.sep
        return target_real.startswith(prefix)
    except OSError:
        return False
