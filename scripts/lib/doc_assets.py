"""Standalone Python validator for doc-assets/1 manifests with planners-note rule parity."""
import json
import os
from pathlib import Path
import re

from lib.common import sha256_bytes

ASSET_CONTRACT = "doc-assets/1"

_FENCE_OPEN_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
_IMAGE_REF_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'))?\)")
_NON_RELATIVE_RE = re.compile(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*:|/|\\|~)")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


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
    trimmed = line_text.strip()
    if not trimmed or trimmed[0] != fence_char:
        return False
    return len(trimmed) >= fence_len and all(ch == fence_char for ch in trimmed)


def _strip_frontmatter_and_code_blocks(raw):
    lines = [line.rstrip("\r") for line in raw.split("\n")]
    if lines and lines[-1] == "" and raw.endswith("\n"):
        lines.pop()
    idx = 0
    if len(lines) >= 2 and lines[0].strip() == "---":
        for end_idx in range(1, len(lines)):
            if lines[end_idx].strip() in ("---", "..."):
                idx = end_idx + 1
                break

    active_lines = []
    while idx < len(lines):
        line = lines[idx]
        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            fence_seq = fence_match.group(1)
            fence_char = fence_seq[0]
            fence_len = len(fence_seq)
            info = fence_match.group(2) or ""
            if not (fence_char == "`" and "`" in info):
                idx += 1
                while idx < len(lines) and not _is_fence_close(lines[idx], fence_char, fence_len):
                    idx += 1
                if idx < len(lines):
                    idx += 1
                continue
        active_lines.append(line)
        idx += 1
    return "\n".join(active_lines)


def _blank_preserving_eol(line_text):
    return "".join(ch if ch in ("\r", "\n") else " " for ch in line_text)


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


def default_manifest_path(doc_path):
    """Return sibling <doc>.assets.json path matching planners-note convention."""
    doc = Path(doc_path).resolve()
    return doc.with_suffix(".assets.json") if doc.suffix else Path(f"{doc}.assets.json")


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


def asset_kind(rel_path):
    """Return expected doc-assets/1 kind for a file path."""
    return "svg" if Path(rel_path).suffix.lower() == ".svg" else "bitmap"


def validate_doc_assets_manifest(doc_path, manifest_path=None):
    """Validate a doc-assets/1 manifest against Markdown image refs and files on disk."""
    errors = []

    def push(code, message, **extra):
        errors.append({"code": code, "message": message, **extra})

    doc = Path(os.path.abspath(str(doc_path)))
    manifest_file = Path(os.path.abspath(str(manifest_path))) if manifest_path is not None else default_manifest_path(doc)
    raw_doc = doc.read_text(encoding="utf-8")
    raw_refs = extract_image_refs(raw_doc)

    by_path = {}
    for ref in raw_refs:
        entry = by_path.get(ref["path"])
        if entry is None:
            entry = {"path": ref["path"], "alt": ""}
            by_path[ref["path"]] = entry
        if not entry["alt"] and ref["alt"]:
            entry["alt"] = ref["alt"]
    references = list(by_path.values())
    checked = {"doc": str(doc), "manifest": str(manifest_file), "assets": len(raw_refs)}

    if not manifest_file.exists():
        push("manifest_missing", f"资产清单不存在：{manifest_file}")
        return {"contract": ASSET_CONTRACT, "valid": False, "errors": errors, "checked": checked}

    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        push("manifest_syntax", f"资产清单不是合法 JSON：{exc}")
        return {"contract": ASSET_CONTRACT, "valid": False, "errors": errors, "checked": checked}

    if not isinstance(manifest, dict):
        manifest = {}

    if manifest.get("contract") != ASSET_CONTRACT:
        push(
            "contract_version",
            f'contract 必须是 "{ASSET_CONTRACT}"，实际 {json.dumps(manifest.get("contract"))}',
        )
    if manifest.get("doc") != doc.name:
        push(
            "doc_mismatch",
            f'清单属于 {json.dumps(manifest.get("doc"))}，不是 {doc.name}',
        )
    if not isinstance(manifest.get("assets"), list):
        push("assets_type", "assets 必须是数组")
        return {"contract": ASSET_CONTRACT, "valid": False, "errors": errors, "checked": checked}

    entries = {}
    for idx, asset in enumerate(manifest["assets"]):
        if not isinstance(asset, dict):
            push("asset_shape", f"第 {idx + 1} 个条目不是对象", index=idx)
            continue
        asset_path = asset.get("path") if isinstance(asset.get("path"), str) else ""
        if not is_relative_asset_path(asset_path):
            push(
                "asset_path",
                f"第 {idx + 1} 个条目的 path 必须是相对路径，实际 {json.dumps(asset.get('path'))}",
                index=idx,
            )
            continue
        if asset_path in entries:
            push("asset_duplicate", f"资产 {asset_path} 在清单里出现了两次", path=asset_path)
            continue
        entries[asset_path] = {"asset": asset, "index": idx}

    expected = {ref["path"]: ref for ref in references}
    for ref in references:
        ref_path = ref["path"]
        resolved = resolve_inside(doc, ref_path)
        if resolved is None or not resolved.exists() or not resolved.is_file():
            push("asset_missing", f"正文引用的图不存在：{ref_path}", path=ref_path)
            continue
        if not real_path_inside(doc, resolved):
            push("asset_path", f"图片指向文档目录之外：{ref_path}", path=ref_path)
            continue
        if ref_path not in entries:
            push("asset_unregistered", f"正文引用了 {ref_path}，但清单里没有登记", path=ref_path)

    for asset_path, meta in entries.items():
        asset = meta["asset"]
        idx = meta["index"]
        reference = expected.get(asset_path)
        if reference is None:
            push("asset_unreferenced", f"清单里的 {asset_path} 没有被正文引用", path=asset_path, index=idx)
            continue
        resolved = resolve_inside(doc, asset_path)
        if resolved is None or not resolved.exists() or not resolved.is_file():
            push("asset_missing", f"清单里的 {asset_path} 指向的文件不存在", path=asset_path, index=idx)
            continue
        if not real_path_inside(doc, resolved):
            push("asset_path", f"图片指向文档目录之外：{asset_path}", path=asset_path, index=idx)
            continue
        raw_bytes = resolved.read_bytes()
        expected_kind = asset_kind(asset_path)
        if asset.get("kind") != expected_kind:
            push(
                "asset_kind",
                f"{asset_path} 的 kind 应为 {expected_kind}，实际 {json.dumps(asset.get('kind'))}",
                path=asset_path,
                index=idx,
            )
        digest = sha256_bytes(raw_bytes)
        if not asset.get("sha256") or asset.get("sha256") != digest:
            push(
                "asset_hash_mismatch",
                f"{asset_path} 的 sha256 与磁盘文件不一致；文件被换过或清单过期",
                path=asset_path,
                index=idx,
            )
        asset_bytes = asset.get("bytes")
        if isinstance(asset_bytes, bool) or asset_bytes != len(raw_bytes):
            push(
                "asset_bytes_mismatch",
                f"{asset_path} 的 bytes 应为 {len(raw_bytes)}，实际 {json.dumps(asset_bytes)}",
                path=asset_path,
                index=idx,
            )
        anchors = asset.get("anchors")
        if not isinstance(anchors, list) or len(anchors) != 0:
            push(
                "asset_anchors",
                f"{asset_path} 绑定的块身份应为 []，实际 {json.dumps(anchors)}",
                path=asset_path,
                index=idx,
            )
        actual_alt = "" if asset.get("alt") is None else asset.get("alt")
        if actual_alt != reference["alt"]:
            push(
                "asset_alt",
                f"{asset_path} 的 alt 应为 {json.dumps(reference['alt'])}，实际 {json.dumps(asset.get('alt'))}",
                path=asset_path,
                index=idx,
            )
        if "replaced_from_sha256" in asset:
            prev = asset.get("replaced_from_sha256")
            if not isinstance(prev, str) or _HEX64_RE.match(prev) is None:
                push(
                    "asset_lineage",
                    f"{asset_path} 的 replaced_from_sha256 必须是 64 位小写十六进制",
                    path=asset_path,
                    index=idx,
                )
            elif prev == asset.get("sha256"):
                push(
                    "asset_lineage",
                    f"{asset_path} 的 replaced_from_sha256 不能等于当前 sha256",
                    path=asset_path,
                    index=idx,
                )

    return {"contract": ASSET_CONTRACT, "valid": len(errors) == 0, "errors": errors, "checked": checked}
