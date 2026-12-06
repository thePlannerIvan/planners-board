#!/usr/bin/env python3
"""Deterministic SVG guardrails and layout validator for planners-board."""
import argparse
import base64
import io
import json
import math
import re
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote_to_bytes

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from board_store import (  # noqa: E402
    CONTENT_REL,
    MANIFEST_REL,
    PNG as PREVIEW_PAGES_REL,
    STORE,
    StoreError,
    atomic,
    commit as store_commit,
    encoded,
    ensure as store_ensure,
    get_page,
    lint_working_guard,
    load,
    page_value,
)
from copy_audit import audit_copy  # noqa: E402
from lib.canvas_frame import Canvas, project_frame  # noqa: E402
from lib.common import image_dimensions as _shared_image_dimensions, sha256_bytes  # noqa: E402
from lib.svg_geometry import compose_axis_aligned, parse_axis_aligned_transform  # noqa: E402
from lib.svg_style_inline import (  # noqa: E402
    UNRESOLVED_VAR,
    inline_svg_styles_and_vars,
    strip_style_elements,
)
from render_preview import build_overview_png, png_dimensions, render_svgs_to_png  # noqa: E402
from template_ops import GENERIC_FONT_FAMILIES  # noqa: E402

TEXT_RE = re.compile(r"\s+")
XML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
EMOJI_RE = re.compile(
    r"[\U0001F300-\U0001FAFF\u2600-\u26FF\u2700-\u27BF\u2B50\u23F0-\u23FA]"
)
_NON_RENDERING_TAGS = frozenset({"defs", "clipPath", "mask", "pattern", "symbol", "metadata"})
_PROHIBITED_OTHER_TAGS = ("foreignObject", "use", "mask", "animate")
_PROHIBITED_OTHER_ATTRS = ("textLength", "lengthAdjust")
_PROHIBITED_TRANSFORMS = ("rotate(", "skew(", "skewX(", "skewY(", "matrix(")
_MARKER_ATTRS = ("marker-start", "marker-mid", "marker-end", "marker")
_VALID_FONT_WEIGHTS = {"normal", "bold", "100", "200", "300", "400", "500", "600", "700", "800", "900"}
_NARROW_UNICODE_SYMBOLS = frozenset("•·×÷±°§†‡")
_NARROW_ASCII_CHARS = frozenset(" ilItfrj1()[]{}.,:;!|/'\"`-")
_FULLWIDTH_NARROW_PUNCT = frozenset("（）【】「」『』：；，。、“”‘’！？")

MARGIN = 60.0
MODE_FLOOR = {"讲": 14.0, "读": 12.0}
DEFAULT_MODE = "读"

_NAMED_RGB = {
    "white": (255, 255, 255),
    "black": (0, 0, 0),
    "yellow": (255, 255, 0),
    "lightyellow": (255, 255, 224),
    "lemonchiffon": (255, 250, 205),
    "lightgoldenrodyellow": (250, 250, 210),
    "cornsilk": (255, 248, 220),
    "gold": (255, 215, 0),
    "khaki": (240, 230, 140),
    "palegoldenrod": (238, 232, 170),
    "ivory": (255, 255, 240),
    "snow": (255, 250, 250),
    "whitesmoke": (245, 245, 245),
    "aliceblue": (240, 248, 255),
    "ghostwhite": (248, 248, 255),
}


def validator_fingerprint(scripts_dir=SCRIPTS_DIR):
    """Hash checker source and shared geometry/style libraries for render cache invalidation."""
    scripts_dir = Path(scripts_dir)
    rel_paths = (
        "check_svg.py",
        "copy_audit.py",
        "lib/svg_geometry.py",
        "lib/svg_style_inline.py",
        "lib/canvas_frame.py",
        "lib/guards.py",
    )
    payload = {}
    for rel in rel_paths:
        target = scripts_dir / rel
        payload[rel] = sha256_bytes(target.read_bytes()) if target.is_file() else None
    raw_bytes = json.dumps(payload, sort_keys=True).encode("utf-8")
    return sha256_bytes(raw_bytes)


def project_root_of(path):
    """Walk ancestor directories to locate a planners-board project root."""
    cur = Path(path).resolve()
    for parent in cur.parents:
        if (parent / "_internal" / "manifest.json").is_file() or (parent / "_internal" / "store" / "head.json").is_file():
            return parent
    return None


def _local_tag(node):
    return node.tag.split("}")[-1] if "}" in node.tag else node.tag


def _parse_float(value, default=0.0):
    if value is None:
        return default
    match = re.search(r"[-+]?(?:\d*\.)?\d+(?:[eE][-+]?\d+)?", str(value))
    return float(match.group(0)) if match else default


def _parse_strict_number(value):
    match = re.fullmatch(r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(?:px)?\s*", str(value or ""))
    result = float(match[1]) if match else None
    return result if result is not None and math.isfinite(result) else None


def _build_parent_map(root):
    return {child: parent for parent in root.iter() for child in parent}


def _is_in_non_rendering_container(node, parent_map):
    cur = parent_map.get(node)
    while cur is not None:
        if _local_tag(cur) in _NON_RENDERING_TAGS:
            return True
        cur = parent_map.get(cur)
    return False


def _is_hidden_node(node, parent_map):
    cur = node
    while cur is not None:
        if _local_tag(cur) in _NON_RENDERING_TAGS:
            return True
        if cur.get("display") == "none":
            return True
        cur = parent_map.get(cur)
    return False


def _attr_value(node, parent_map, prop):
    """Read an expanded attribute from node or nearest ancestor <g>."""
    cur = node
    while cur is not None:
        val = cur.get(prop)
        if val is not None:
            return val
        cur = parent_map.get(cur)
    return None


def _get_accumulated_transform(node, parent_map):
    """Compose ancestor and self axis-aligned transforms via shared svg_geometry."""
    chain = [node]
    cur = node
    while cur in parent_map:
        cur = parent_map[cur]
        chain.append(cur)
    chain.reverse()
    acc = (0.0, 0.0, 1.0, 1.0)
    for item in chain:
        acc = compose_axis_aligned(acc, parse_axis_aligned_transform(item.get("transform", "")))
    return acc


def _parse_rgb_color(value):
    if not value:
        return None
    low = str(value).strip().lower()
    if not low or low in ("none", "transparent") or low.startswith(("url(", "var(")):
        return None
    if low in _NAMED_RGB:
        r, g, b = _NAMED_RGB[low]
        return (r, g, b, 1.0)
    if re.fullmatch(r"#[0-9a-f]{3}", low):
        return (int(low[1] * 2, 16), int(low[2] * 2, 16), int(low[3] * 2, 16), 1.0)
    if re.fullmatch(r"#[0-9a-f]{6}", low):
        return (int(low[1:3], 16), int(low[3:5], 16), int(low[5:7], 16), 1.0)
    if re.fullmatch(r"#[0-9a-f]{8}", low):
        return (int(low[1:3], 16), int(low[3:5], 16), int(low[5:7], 16), int(low[7:9], 16) / 255.0)
    match = re.fullmatch(r"rgba?\(\s*([^)]+)\s*\)", low)
    if match:
        parts = [p.strip() for p in match.group(1).split(",")]
        if len(parts) in (3, 4):
            def _chan(tok):
                if tok.endswith("%"):
                    return max(0, min(255, int(round(float(tok[:-1]) * 2.55))))
                return max(0, min(255, int(round(float(tok)))))

            try:
                r, g, b = _chan(parts[0]), _chan(parts[1]), _chan(parts[2])
                a = float(parts[3]) if len(parts) == 4 else 1.0
                return (r, g, b, max(0.0, min(1.0, a)))
            except ValueError:
                return None
    return None


def _srgb_luma(rgb):
    return (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]) / 255.0


def _rgb_hsv(rgb):
    r, g, b = rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0
    mx, mn = max(r, g, b), min(r, g, b)
    diff = mx - mn
    if diff == 0:
        h = 0.0
    elif mx == r:
        h = (60.0 * ((g - b) / diff) + 360.0) % 360.0
    elif mx == g:
        h = (60.0 * ((b - r) / diff) + 120.0) % 360.0
    else:
        h = (60.0 * ((r - g) / diff) + 240.0) % 360.0
    s = 0.0 if mx == 0 else diff / mx
    return (h, s, mx)


def _is_high_luma_yellow(rgb):
    if rgb is None or rgb[3] <= 0.1:
        return False
    h, s, _ = _rgb_hsv(rgb)
    return _srgb_luma(rgb) > 0.70 and 38.0 <= h <= 78.0 and s >= 0.25


def _gradient_luma(root, url_value):
    match = re.search(r"url\(\s*#([^)\s]+)\s*\)", str(url_value or ""))
    if not match:
        return None
    grad_id = match.group(1)
    for node in root.iter():
        if _local_tag(node) in ("linearGradient", "radialGradient") and node.get("id") == grad_id:
            lumas = []
            for stop in node:
                if _local_tag(stop) != "stop":
                    continue
                rgba = _parse_rgb_color(stop.get("stop-color"))
                if rgba and rgba[3] >= 0.5:
                    lumas.append(_srgb_luma(rgba))
            return min(lumas) if lumas else None
    return None


def _effective_bg_luma(point, el_z, bg_rects):
    px, py = point
    for rz, rb, bg_luma in reversed(bg_rects):
        if rz >= el_z:
            continue
        if (rb[0] - 2.0 <= px <= rb[0] + rb[2] + 2.0) and (rb[1] - 2.0 <= py <= rb[1] + rb[3] + 2.0):
            return bg_luma
    return 1.0


def _is_pingfang_or_cjk_font(font_family):
    fam = str(font_family or "").lower()
    return any(
        kw in fam
        for kw in ("pingfang", "苹方", "hiragino", "yahei", "microsoft", "noto sans sc", "noto sans cjk", "source han")
    )


def estimate_text_width(content, font_size, font_family=None):
    """Estimate rendered text width with calibrated CJK, narrow ASCII, and punctuation metrics."""
    cjk_font = _is_pingfang_or_cjk_font(font_family)
    w = 0.0
    for ch in content:
        if ch in _NARROW_ASCII_CHARS or ch in _NARROW_UNICODE_SYMBOLS:
            w += font_size * 0.32
        elif ord(ch) < 128:
            w += font_size * 0.54
        elif ch in _FULLWIDTH_NARROW_PUNCT:
            w += font_size * 0.78
        else:
            is_cjk = ("\u4e00" <= ch <= "\u9fff") or ("\u3000" <= ch <= "\u303f") or ("\uff00" <= ch <= "\uffef")
            w += font_size * 0.92 * (1.10 if (cjk_font or is_cjk) else 1.0)
    return w


def estimate_text_box(node, parent_map):
    """Estimate bounding box (x, y, w, h) honoring transform, text-anchor, <tspan dy>, and font-family."""
    dx, dy, sx, sy = _get_accumulated_transform(node, parent_map)
    scale_f = min(sx, sy)
    x = dx + _parse_float(node.get("x")) * sx
    y = dy + _parse_float(node.get("y")) * sy

    base_fs = _parse_float(_attr_value(node, parent_map, "font-size"), 24.0) * scale_f
    base_ls = _parse_float(_attr_value(node, parent_map, "letter-spacing"), 0.0) * scale_f
    base_fam = str(_attr_value(node, parent_map, "font-family") or "")

    lines = [{"dy": 0.0, "w": 0.0, "max_fs": base_fs}]
    if node.text and node.text.strip():
        txt = TEXT_RE.sub(" ", node.text.strip())
        lines[-1]["w"] += estimate_text_width(txt, base_fs, base_fam) + max(0.0, base_ls) * len(txt)

    for child in node:
        if _local_tag(child) == "tspan":
            cfs = _parse_float(child.get("font-size"), base_fs / scale_f if scale_f else 24.0) * scale_f
            cls_val = _parse_float(child.get("letter-spacing"), base_ls / scale_f if scale_f else 0.0) * scale_f
            cfam = str(child.get("font-family") or base_fam or "")
            cdy_str = child.get("dy")
            cdy = 0.0
            if cdy_str:
                if str(cdy_str).strip().lower().endswith("em"):
                    cdy = _parse_float(cdy_str, 0.0) * cfs
                else:
                    cdy = _parse_float(cdy_str, 0.0) * sy
            if abs(cdy) > 1e-3:
                if lines[-1]["w"] > 0:
                    lines.append({"dy": cdy, "w": 0.0, "max_fs": cfs})
                else:
                    y += cdy
            if child.text and child.text.strip():
                ctxt = TEXT_RE.sub(" ", child.text.strip())
                lines[-1]["w"] += estimate_text_width(ctxt, cfs, cfam) + max(0.0, cls_val) * len(ctxt)
                lines[-1]["max_fs"] = max(lines[-1]["max_fs"], cfs)
        if child.tail and child.tail.strip():
            ttxt = TEXT_RE.sub(" ", child.tail.strip())
            lines[-1]["w"] += estimate_text_width(ttxt, base_fs, base_fam) + max(0.0, base_ls) * len(ttxt)

    non_empty = [ln for ln in lines if ln["w"] > 0]
    if not non_empty:
        return (x, y - base_fs, 0.0, base_fs * 1.18)

    w = max(ln["w"] for ln in non_empty)
    total_dy = sum(max(0.0, ln["dy"]) for ln in non_empty[1:])
    first_fs = non_empty[0]["max_fs"]
    h = (first_fs * 1.55 + total_dy) if total_dy > 0 else (first_fs * 1.18)

    anchor = (_attr_value(node, parent_map, "text-anchor") or "start").strip()
    if anchor == "middle":
        x -= w / 2.0
    elif anchor == "end":
        x -= w
    return (x, y - first_fs, w, h)


def _rect_box(node, parent_map):
    dx, dy, sx, sy = _get_accumulated_transform(node, parent_map)
    return (
        dx + _parse_float(node.get("x")) * sx,
        dy + _parse_float(node.get("y")) * sy,
        _parse_float(node.get("width")) * sx,
        _parse_float(node.get("height")) * sy,
    )


def _line_coords(node, parent_map):
    dx, dy, sx, sy = _get_accumulated_transform(node, parent_map)
    return (
        dx + _parse_float(node.get("x1")) * sx,
        dy + _parse_float(node.get("y1")) * sy,
        dx + _parse_float(node.get("x2")) * sx,
        dy + _parse_float(node.get("y2")) * sy,
    )


def _circle_or_ellipse_box(node, parent_map):
    dx, dy, sx, sy = _get_accumulated_transform(node, parent_map)
    cx = dx + _parse_float(node.get("cx")) * sx
    cy = dy + _parse_float(node.get("cy")) * sy
    if _local_tag(node) == "circle":
        r = _parse_float(node.get("r"))
        rx, ry = r * sx, r * sy
    else:
        rx = _parse_float(node.get("rx")) * sx
        ry = _parse_float(node.get("ry")) * sy
    return (cx - rx, cy - ry, 2.0 * rx, 2.0 * ry)


def _shape_sample_point(node, parent_map):
    tag = _local_tag(node)
    dx, dy, sx, sy = _get_accumulated_transform(node, parent_map)
    if tag == "line":
        x1, y1, x2, y2 = _line_coords(node, parent_map)
        return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)
    if tag == "rect":
        rx, ry, rw, rh = _rect_box(node, parent_map)
        return (rx + rw / 2.0, ry + rh / 2.0)
    if tag in ("circle", "ellipse"):
        return (dx + _parse_float(node.get("cx")) * sx, dy + _parse_float(node.get("cy")) * sy)
    raw = node.get("points") or node.get("d") or ""
    nums = [float(v) for v in re.findall(r"[-+]?(?:\d*\.)?\d+(?:[eE][-+]?\d+)?", raw)]
    if len(nums) >= 2:
        xs, ys = nums[0::2], nums[1::2]
        return (dx + (sum(xs) / len(xs)) * sx, dy + (sum(ys) / len(ys)) * sy)
    return (dx, dy)


def _outside_canvas(box, frame, tolerance=5.0):
    x, y, w, h = box
    return x + w > frame.width + tolerance or y + h > frame.height + tolerance or x < -tolerance or y < -tolerance


def _outside_safe_margin(box, frame, margin=MARGIN):
    x, y, w, h = box
    return x < margin or y < margin or x + w > frame.width - margin or y + h > frame.height - margin


def _intersects(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and ax + aw > bx and by < ay + ah and by + bh > ay


def _is_full_canvas_rect(box, frame):
    x, y, w, h = box
    return x <= 5 and y <= 5 and w >= frame.width * 0.95 and h >= frame.height * 0.95


def _box_to_dict(box):
    return {"x": round(box[0], 1), "y": round(box[1], 1), "w": round(box[2], 1), "h": round(box[3], 1)}


def _issue(severity, code, message, target=None, detail=None, hint=None):
    item = {"severity": severity, "code": code, "message": message}
    if target:
        item["target"] = target
    if detail is not None:
        item["detail"] = detail
    if hint:
        item["hint"] = hint
    return item


def _image_dimensions(data):
    w, h = _shared_image_dimensions(data)
    return (w, h) if (w and h) else None


def _check_structure_and_css(root, content, frame, emit):
    uncommented = XML_COMMENT_RE.sub("", content)
    if root.get("width") != str(frame.width) or root.get("height") != str(frame.height):
        emit("error", "INVALID_CANVAS_SIZE", f'SVG root must use width="{frame.width}" and height="{frame.height}"', target="svg_root")
    if root.get("viewBox") != frame.viewbox:
        emit("error", "INVALID_VIEWBOX", f'SVG root must use viewBox="{frame.viewbox}"', target="svg_root")

    seen_tags = {_local_tag(n).lower() for n in root.iter()}
    seen_attrs = {k.split("}")[-1].lower() for n in root.iter() for k in n.attrib}

    if "marker" in seen_tags or "<marker" in uncommented.lower() or any(a in seen_attrs for a in _MARKER_ATTRS):
        emit("error", "PROHIBITED_MARKER", "SVG uses <marker> or marker-* attributes — use explicit rotated <polygon> arrowheads", target="svg_structure")
    if "filter" in seen_tags or "<filter" in uncommented.lower() or "filter" in seen_attrs:
        emit("error", "PROHIBITED_FILTER", "SVG uses <filter> — unsupported for deterministic PPTX/PDF fidelity", target="svg_structure")

    for tag in _PROHIBITED_OTHER_TAGS:
        if tag.lower() in seen_tags or f"<{tag}".lower() in uncommented.lower():
            emit("error", f"PROHIBITED_{tag.upper()}", f"SVG uses <{tag}> — unsupported in export conversion", target="svg_structure")
    for attr in _PROHIBITED_OTHER_ATTRS:
        if attr.lower() in seen_attrs:
            emit("error", f"PROHIBITED_{attr.upper()}", f"SVG uses {attr} — unsupported in export conversion", target="svg_structure")

    all_transforms = " ".join((n.get("transform") or "") for n in root.iter()).lower()
    for tf in _PROHIBITED_TRANSFORMS:
        if tf.lower() in all_transforms:
            emit("error", "PROHIBITED_TRANSFORM", f"SVG uses transform with {tf} — only translate/scale allowed", target="svg_structure")
            break

    # Expand <style>, :root vars, and style="" via shared svg_style_inline BEFORE stripping <style>.
    undefined_refs = []
    inline_svg_styles_and_vars(root, raw_svg_text=content, undefined_refs=undefined_refs)

    reported_undef = set()
    for node, attr_k, token, fallback in undefined_refs:
        nid = node.get("data-workbench-id") or node.get("id") or _local_tag(node)
        key = (nid, attr_k, token)
        if key in reported_undef:
            continue
        reported_undef.add(key)
        fb_note = f" (fallback {fallback.strip()})" if (fallback and fallback.strip()) else ""
        emit(
            "error",
            "UNDEFINED_CSS_VAR",
            f"Undefined CSS variable var({token}){fb_note} on <{_local_tag(node)}> {attr_k}",
            target=nid,
            detail={"token": token, "attribute": attr_k, "fallback": fallback.strip() if fallback else None},
            hint=f"Define {token} in :root inside <style> or replace with a defined Surface Grammar token.",
        )

    for node in root.iter():
        if _local_tag(node) == "style":
            continue
        for attr_k, attr_v in node.attrib.items():
            if UNRESOLVED_VAR.search(str(attr_v)):
                nid = node.get("data-workbench-id") or node.get("id") or _local_tag(node)
                for token in re.findall(r"var\(\s*(--[A-Za-z0-9_-]+)", str(attr_v)):
                    key = (nid, attr_k, token)
                    if key in reported_undef:
                        continue
                    reported_undef.add(key)
                    emit(
                        "error",
                        "UNDEFINED_CSS_VAR",
                        f"Unresolved CSS variable var({token}) on <{_local_tag(node)}> {attr_k}",
                        target=nid,
                    )

    strip_style_elements(root)


def _check_images(root, svg_path, parent_map, emit):
    image_nodes = [
        n for n in root.iter()
        if _local_tag(n) == "image" and not _is_hidden_node(n, parent_map)
    ]
    for idx, node in enumerate(image_nodes, 1):
        target = node.get("data-workbench-id") or node.get("id") or f"image_{idx}"
        href = (node.get("href") or node.get("{http://www.w3.org/1999/xlink}href") or "").strip()
        preserve = (node.get("preserveAspectRatio") or "xMidYMid meet").strip()
        stretched = preserve == "none" or not re.search(r"\b(meet|slice)\b", preserve)
        if stretched:
            emit(
                "error",
                "IMAGE_STRETCHED",
                f"Image uses preserveAspectRatio={preserve!r}; use meet or slice to prevent stretching",
                target=target,
            )

        data = None
        if not href:
            emit("error", "MISSING_IMAGE", "Image element has empty href", target=target)
        elif href.startswith(("http://", "https://", "javascript:", "file:", "#")):
            emit("error", "MISSING_IMAGE", f"Image href must be a local project file or data URI: {href}", target=target)
        elif href.startswith("data:"):
            try:
                header, payload = href.split(",", 1)
                data = base64.b64decode(payload, validate=True) if ";base64" in header else unquote_to_bytes(payload)
            except ValueError:
                emit("error", "MISSING_IMAGE", "Embedded data URI image could not be decoded", target=target)
        elif Path(href).is_absolute():
            emit("error", "MISSING_IMAGE", f"Image href must be relative, not absolute: {href}", target=target)
        else:
            resolved = (Path(svg_path).parent / href).resolve()
            if not resolved.is_file():
                emit("error", "MISSING_IMAGE", f"Image href does not resolve on disk: {href}", target=target)
            else:
                data = resolved.read_bytes()

        if data is None or stretched:
            continue

        size = _image_dimensions(data)
        w = _parse_strict_number(node.get("width"))
        h = _parse_strict_number(node.get("height"))
        if not size or min(size) <= 0 or not w or not h or min(w, h) <= 0:
            emit("warning", "IMAGE_FIT_UNMEASURED", "Unable to measure intrinsic image or slot dimensions", target=target)
            continue
        fit = "slice" if "slice" in preserve else "meet"
        ratio = (w / h) / (size[0] / size[1])
        mismatch = max(ratio, 1.0 / ratio)
        fraction = 1.0 / mismatch
        if fit == "slice" and mismatch > 1.5:
            emit("warning", "IMAGE_CROP_RISK", f"Slice retains about {fraction:.0%} of source area; inspect subject.", target=target)
        elif fit == "meet" and fraction < 0.6:
            emit("warning", "IMAGE_LOW_FILL", f"Meet fills about {fraction:.0%} of slot area; inspect whitespace.", target=target)
    return image_nodes


def _check_text_attributes(text_nodes, parent_map, page_mode, emit):
    floor = MODE_FLOOR.get(page_mode, MODE_FLOOR[DEFAULT_MODE])
    for idx, node in enumerate(text_nodes, 1):
        tid = f"text_{idx}"
        full_txt = "".join(node.itertext())
        snippet = full_txt.strip()[:40]

        fill_val = _attr_value(node, parent_map, "fill")
        fam_val = _attr_value(node, parent_map, "font-family")
        weight_val = (_attr_value(node, parent_map, "font-weight") or "").strip()

        if fill_val is None:
            emit("error", "MISSING_FILL", f"<text> has no fill attribute/style: '{snippet}'", target=tid)
        if fam_val is None:
            emit("warning", "MISSING_FONT_FAMILY", f"<text> has no font-family: '{snippet}'", target=tid)
        elif not str(fam_val).strip().startswith("var("):
            first_fam = str(fam_val).split(",", 1)[0].strip().strip("\"'").strip()
            if first_fam.lower() in GENERIC_FONT_FAMILIES:
                emit(
                    "error",
                    "GENERIC_FONT_FAMILY",
                    f"<text> places generic font {first_fam!r} first in font-family={fam_val!r}",
                    target=tid,
                    hint="Place a concrete font (e.g. 'Noto Sans SC', 'PingFang SC', 'Inter') first.",
                )

        if weight_val and weight_val not in _VALID_FONT_WEIGHTS:
            emit("error", "INVALID_FONT_WEIGHT", f"Invalid font-weight {weight_val!r}", target=tid)

        found_emojis = sorted(set(EMOJI_RE.findall(full_txt)))
        if found_emojis:
            emit(
                "error",
                "EMOJI_IN_SLIDE_TEXT",
                f"<text> contains system emoji ({''.join(found_emojis)}): '{snippet}'",
                target=tid,
                hint="Replace system emoji with native SVG geometry or index numerals.",
            )

        _, _, sx, sy = _get_accumulated_transform(node, parent_map)
        scale_f = min(sx, sy)
        base_fs = _parse_float(_attr_value(node, parent_map, "font-size"), 0.0) * scale_f
        min_fs = base_fs
        for child in node:
            if _local_tag(child) == "tspan" and "".join(child.itertext()).strip():
                cfs = _parse_float(child.get("font-size"), 0.0) * scale_f
                if 0 < cfs < (min_fs or float("inf")):
                    min_fs = cfs
        if 0 < min_fs < floor:
            emit(
                "error",
                "TEXT_BELOW_READABILITY_FLOOR",
                f"font-size {min_fs:.0f}px is below {page_mode} floor {floor:.0f}px: '{snippet}'",
                target=tid,
            )


def _is_decorative_watermark(t_node, parent_map):
    _, _, sx, sy = _get_accumulated_transform(t_node, parent_map)
    t_fs = _parse_float(_attr_value(t_node, parent_map, "font-size"), 20.0) * min(sx, sy)
    if t_fs < 88.0:
        return False
    t_op = _parse_float(_attr_value(t_node, parent_map, "opacity"), 1.0)
    if t_op <= 0.75:
        return True
    t_fill = str(_attr_value(t_node, parent_map, "fill") or "").strip().upper()
    if re.fullmatch(r"#[0-9A-F]{6}", t_fill):
        r, g, b = int(t_fill[1:3], 16), int(t_fill[3:5], 16), int(t_fill[5:7], 16)
        if min(r, g, b) >= 216:
            return True
    return False


def _check_geometry_and_contrast(root, text_nodes, visible_rects, visible_lines, parent_map, frame, margin, emit):
    text_boxes = []
    for idx, node in enumerate(text_nodes, 1):
        tbox = estimate_text_box(node, parent_map)
        if tbox[2] > 0:
            text_boxes.append((f"text_{idx}", node, tbox, "".join(node.itertext()).strip()[:30]))

    for i in range(len(text_boxes)):
        for j in range(i + 1, len(text_boxes)):
            tid_a, node_a, box_a, txt_a = text_boxes[i]
            tid_b, node_b, box_b, txt_b = text_boxes[j]
            if _is_decorative_watermark(node_a, parent_map) or _is_decorative_watermark(node_b, parent_map):
                continue
            if not _intersects(box_a, box_b):
                continue
            ox = min(box_a[0] + box_a[2], box_b[0] + box_b[2]) - max(box_a[0], box_b[0])
            oy = min(box_a[1] + box_a[3], box_b[1] + box_b[3]) - max(box_a[1], box_b[1])
            if ox > 5 and oy > 5:
                emit(
                    "warning",
                    "TEXT_OVERLAP",
                    f"Text elements overlap: '{txt_a}' and '{txt_b}'",
                    target=tid_a,
                    detail=f"overlaps {tid_b} ({ox:.0f}x{oy:.0f}px)",
                )

    for tid_a, _, tbox, _ in text_boxes:
        if _outside_safe_margin(tbox, frame, margin):
            emit("info", "OUTSIDE_SAFE_MARGIN", f"Text sits outside {margin:.0f}px safe margin", target=tid_a, detail=_box_to_dict(tbox))

    dom_order = {n: idx for idx, n in enumerate(root.iter())}
    opaque_rects = []
    for r_node in visible_rects:
        fill_v = (_attr_value(r_node, parent_map, "fill") or "").strip().lower()
        if not fill_v or fill_v in ("none", "transparent"):
            continue
        op_v = _parse_float(_attr_value(r_node, parent_map, "opacity"), 1.0)
        fop_v = _parse_float(_attr_value(r_node, parent_map, "fill-opacity"), 1.0)
        if op_v * fop_v < 0.75:
            continue
        rbox = _rect_box(r_node, parent_map)
        if not _is_full_canvas_rect(rbox, frame) and rbox[2] >= 20.0 and rbox[3] >= 16.0:
            opaque_rects.append((dom_order.get(r_node, 0), rbox))

    def _is_chart_bg_gridline(node):
        cur = node
        in_chart_slot = False
        is_axis_grid = False
        while cur is not None:
            cls = str(cur.get("class") or "")
            if "role-axis-grid" in cls.split():
                is_axis_grid = True
            if str(cur.get("data-slot-engine") or "") == "chart":
                in_chart_slot = True
            cur = parent_map.get(cur)
        return is_axis_grid and in_chart_slot

    divider_segments = []
    for l_idx, l_node in enumerate(visible_lines, 1):
        if _attr_value(l_node, parent_map, "stroke") == "none":
            continue
        if _is_chart_bg_gridline(l_node):
            continue
        _, _, lsx, lsy = _get_accumulated_transform(l_node, parent_map)
        sw = _parse_float(_attr_value(l_node, parent_map, "stroke-width"), 1.0) * min(lsx, lsy)
        dashed = bool((_attr_value(l_node, parent_map, "stroke-dasharray") or "").strip())
        x1, y1, x2, y2 = _line_coords(l_node, parent_map)
        lz = dom_order.get(l_node, 0)
        if abs(y1 - y2) <= 2.0 and abs(x2 - x1) >= 16.0 and sw <= 8.0:
            divider_segments.append(("horizontal", f"line_{l_idx}", min(x1, x2), max(x1, x2), (y1 + y2) / 2.0, max(0.5, sw / 2.0), lz, dashed))
        elif abs(x1 - x2) <= 2.0 and abs(y2 - y1) >= 40.0 and sw <= 8.0:
            divider_segments.append(("vertical", f"line_{l_idx}", min(y1, y2), max(y1, y2), (x1 + x2) / 2.0, max(0.5, sw / 2.0), lz, dashed))

    for r_idx, r_node in enumerate(visible_rects, 1):
        if _attr_value(r_node, parent_map, "fill") == "none":
            continue
        rx, ry, rw, rh = _rect_box(r_node, parent_map)
        rz = dom_order.get(r_node, 0)
        if 0.5 <= rh <= 6.0 and rw >= 16.0:
            divider_segments.append(("horizontal", f"rect_{r_idx}", rx, rx + rw, ry + rh / 2.0, rh / 2.0, rz, False))
        elif 0.5 <= rw <= 4.0 and rh >= 40.0:
            divider_segments.append(("vertical", f"rect_{r_idx}", ry, ry + rh, rx + rw / 2.0, rw / 2.0, rz, False))

    for tid_a, t_node, tbox, txt_a in text_boxes:
        tx, ty, tw, th = tbox
        tz = dom_order.get(t_node, 0)
        _, _, sx, sy = _get_accumulated_transform(t_node, parent_map)
        t_fs = _parse_float(_attr_value(t_node, parent_map, "font-size"), 20.0) * min(sx, sy)
        t_op = _parse_float(_attr_value(t_node, parent_map, "opacity"), 1.0)
        t_fill = str(_attr_value(t_node, parent_map, "fill") or "").strip().upper()
        if t_fs >= 80.0 or t_op <= 0.25 or (t_fs >= 56.0 and t_fill in ("#F0F0F0", "#EEEEEE", "#F5F5F5", "#EAECEF")):
            continue

        for kind, seg_id, s_min, s_max, s_pos, half_t, seg_z, is_dashed in divider_segments:
            if seg_z < tz and any(
                seg_z < rz < tz
                and rb[0] - 4.0 <= tx + tw / 2.0 <= rb[0] + rb[2] + 4.0
                and rb[1] - 4.0 <= ty + th / 2.0 <= rb[1] + rb[3] + 4.0
                and rb[2] < 600.0 and rb[3] < 120.0
                for rz, rb in opaque_rects
            ):
                continue
            if kind == "horizontal":
                overlap_w = min(s_max, tx + tw) - max(s_min, tx)
                bottom_hug = max(4.0, t_fs * 0.22)
                s_top, s_bot = s_pos - half_t, s_pos + half_t
                if is_dashed and seg_z < tz and (s_max - s_min) >= 500.0 and s_top >= (ty + t_fs):
                    continue
                if overlap_w > 6.0 and s_bot >= (ty + 2.0) and s_top <= (ty + th + bottom_hug):
                    emit(
                        "warning",
                        "LINE_CROSSES_TEXT",
                        f"Horizontal line/underline ({seg_id} at y={s_pos:.0f}) cuts or hugs text '{txt_a}'",
                        target=tid_a,
                        detail={"divider": seg_id, "line_y": round(s_pos, 1), "text_box": _box_to_dict(tbox)},
                    )
                    break
            else:
                overlap_h = min(s_max, ty + th) - max(s_min, ty)
                if overlap_h > 6.0 and (tx + 4.0) <= s_pos <= (tx + tw - 4.0):
                    emit(
                        "warning",
                        "LINE_CROSSES_TEXT",
                        f"Vertical divider ({seg_id} at x={s_pos:.0f}) cuts across text '{txt_a}'",
                        target=tid_a,
                        detail={"divider": seg_id, "line_x": round(s_pos, 1), "text_box": _box_to_dict(tbox)},
                    )
                    break

    # Container overflow guard (PingFang SC +10% measured width)
    container_rects = []
    for r_idx, r_node in enumerate(visible_rects, 1):
        rbox = _rect_box(r_node, parent_map)
        if _is_full_canvas_rect(rbox, frame):
            continue
        if rbox[2] >= 36.0 and rbox[3] >= 22.0:
            container_rects.append((f"rect_{r_idx}", rbox))

    for tid_a, t_node, tbox, txt_a in text_boxes:
        tx, ty, tw, th = tbox
        dx, dy, sx, sy = _get_accumulated_transform(t_node, parent_map)
        anchor_x = dx + _parse_float(t_node.get("x")) * sx
        anchor_y = dy + _parse_float(t_node.get("y")) * sy
        enclosing = [
            (rid, rb) for rid, rb in container_rects
            if (rb[0] <= anchor_x <= rb[0] + rb[2]) and (rb[1] <= anchor_y <= rb[1] + rb[3])
        ]
        if not enclosing:
            continue
        smallest_id, smallest_box = min(enclosing, key=lambda item: item[1][2] * item[1][3])
        rx, ry, rw, rh = smallest_box
        limit_w = rw if rh <= 56.0 else rw + 4.0
        if tw > limit_w or tx < rx - 4.0 or tx + tw > rx + limit_w:
            emit(
                "warning",
                "TEXT_OVERFLOWS_CONTAINER",
                f"<text> estimated width ({tw:.0f}px) overflows container {smallest_id} ({rw:.0f}px): '{txt_a}'",
                target=tid_a,
                detail={"container": smallest_id, "container_box": _box_to_dict(smallest_box), "text_box": _box_to_dict(tbox)},
            )

    # Low-contrast bright yellow on bright background (bg luma > 0.78)
    bg_rects = []
    for r_node in visible_rects:
        rbox = _rect_box(r_node, parent_map)
        if rbox[2] < 12.0 or rbox[3] < 12.0:
            continue
        op_v = _parse_float(_attr_value(r_node, parent_map, "opacity"), 1.0)
        fop_v = _parse_float(_attr_value(r_node, parent_map, "fill-opacity"), 1.0)
        if op_v * fop_v < 0.5:
            continue
        raw_fill = _attr_value(r_node, parent_map, "fill")
        rgba = _parse_rgb_color(raw_fill)
        if rgba is not None:
            if rgba[3] * op_v * fop_v >= 0.5:
                bg_rects.append((dom_order.get(r_node, 0), rbox, _srgb_luma(rgba)))
        elif raw_fill and "url(" in str(raw_fill).lower():
            gluma = _gradient_luma(root, raw_fill)
            if gluma is not None:
                bg_rects.append((dom_order.get(r_node, 0), rbox, gluma))

    for tid_a, t_node, tbox, txt_a in text_boxes:
        if _parse_float(_attr_value(t_node, parent_map, "opacity"), 1.0) <= 0.1:
            continue
        tz = dom_order.get(t_node, 0)
        bg_luma = _effective_bg_luma((tbox[0] + tbox[2] / 2.0, tbox[1] + tbox[3] / 2.0), tz, bg_rects)
        if bg_luma <= 0.78:
            continue
        fills = [_attr_value(t_node, parent_map, "fill")]
        fills.extend(c.get("fill") for c in t_node if _local_tag(c) == "tspan" and c.get("fill"))
        for raw_f in fills:
            rgba = _parse_rgb_color(raw_f)
            if _is_high_luma_yellow(rgba):
                emit(
                    "warning",
                    "LOW_CONTRAST_YELLOW_ON_LIGHT",
                    f"Low-contrast yellow text on bright background (bg luma {bg_luma:.2f}): '{txt_a}'",
                    target=tid_a,
                    detail={"fg_color": raw_f, "fg_luma": round(_srgb_luma(rgba), 3), "bg_luma": round(bg_luma, 3)},
                )
                break

    for r_idx, r_node in enumerate(visible_rects, 1):
        rx, ry, rw, rh = _rect_box(r_node, parent_map)
        rz = dom_order.get(r_node, 0)
        raw_fill = _attr_value(r_node, parent_map, "fill")
        rgba = _parse_rgb_color(raw_fill)
        is_thin = (0.5 <= rh <= 6.0 and rw >= 12.0) or (0.5 <= rw <= 6.0 and rh >= 12.0)
        has_text_inside = any(
            rx <= tb[0] + tb[2] / 2.0 <= rx + rw and ry <= tb[1] + tb[3] / 2.0 <= ry + rh
            for _, _, tb, _ in text_boxes
        )
        is_bar = (not is_thin) and min(rw, rh) <= 64.0 and max(rw, rh) >= 12.0 and not has_text_inside
        if (is_thin or is_bar) and _is_high_luma_yellow(rgba):
            bg_luma = _effective_bg_luma((rx + rw / 2.0, ry + rh / 2.0), rz, bg_rects)
            if bg_luma > 0.78:
                emit(
                    "warning",
                    "LOW_CONTRAST_YELLOW_ON_LIGHT",
                    f"Low-contrast yellow bar/rect (rect_{r_idx}) on bright background (bg luma {bg_luma:.2f})",
                    target=f"rect_{r_idx}",
                    detail={"fg_color": raw_fill, "fg_luma": round(_srgb_luma(rgba), 3), "bg_luma": round(bg_luma, 3)},
                )
                continue
        raw_stroke = _attr_value(r_node, parent_map, "stroke")
        sw = _parse_float(_attr_value(r_node, parent_map, "stroke-width"), 1.0)
        s_rgba = _parse_rgb_color(raw_stroke)
        if sw <= 6.0 and _is_high_luma_yellow(s_rgba):
            bg_luma = _effective_bg_luma((rx + rw / 2.0, ry + rh / 2.0), rz, bg_rects)
            if bg_luma > 0.78:
                emit("warning", "LOW_CONTRAST_YELLOW_ON_LIGHT", f"Low-contrast yellow border on rect_{r_idx}", target=f"rect_{r_idx}")

    counters = {}
    for node in root.iter():
        tag = _local_tag(node)
        if tag not in ("line", "path", "polyline", "polygon", "circle", "ellipse") or _is_hidden_node(node, parent_map):
            continue
        counters[tag] = counters.get(tag, 0) + 1
        raw_stroke = _attr_value(node, parent_map, "stroke")
        s_rgba = _parse_rgb_color(raw_stroke)
        if not _is_high_luma_yellow(s_rgba):
            continue
        _, _, sx, sy = _get_accumulated_transform(node, parent_map)
        sw = _parse_float(_attr_value(node, parent_map, "stroke-width"), 1.0) * min(sx, sy)
        if sw > 6.0:
            continue
        bg_luma = _effective_bg_luma(_shape_sample_point(node, parent_map), dom_order.get(node, 0), bg_rects)
        if bg_luma > 0.78:
            emit(
                "warning",
                "LOW_CONTRAST_YELLOW_ON_LIGHT",
                f"Low-contrast yellow stroke ({tag}_{counters[tag]}) on bright background (bg luma {bg_luma:.2f})",
                target=f"{tag}_{counters[tag]}",
            )


def _check_bounds(root, visible_rects, image_nodes, text_nodes, parent_map, frame, emit):
    for r_node in visible_rects:
        rbox = _rect_box(r_node, parent_map)
        if rbox[2] > 0 and rbox[3] > 0 and _outside_canvas(rbox, frame):
            emit("error", "OUT_OF_BOUNDS", f"<rect> extends beyond canvas {frame.width}x{frame.height}", target="svg_structure", detail=_box_to_dict(rbox))
    for i_node in image_nodes:
        ibox = _rect_box(i_node, parent_map)
        if ibox[2] > 0 and ibox[3] > 0 and _outside_canvas(ibox, frame):
            emit("error", "OUT_OF_BOUNDS", f"<image> extends beyond canvas {frame.width}x{frame.height}", target="svg_structure", detail=_box_to_dict(ibox))
    for node in root.iter():
        tag = _local_tag(node)
        if _is_hidden_node(node, parent_map):
            continue
        if tag in ("circle", "ellipse"):
            cbox = _circle_or_ellipse_box(node, parent_map)
            if cbox[2] > 0 and cbox[3] > 0 and _outside_canvas(cbox, frame):
                emit("error", "OUT_OF_BOUNDS", f"<{tag}> extends beyond canvas {frame.width}x{frame.height}", target="svg_structure", detail=_box_to_dict(cbox))
        elif tag == "line":
            x1, y1, x2, y2 = _line_coords(node, parent_map)
            lbox = (min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))
            if _outside_canvas(lbox, frame):
                emit("error", "OUT_OF_BOUNDS", f"<line> extends beyond canvas {frame.width}x{frame.height}", target="svg_structure", detail=_box_to_dict(lbox))
    for idx, t_node in enumerate(text_nodes, 1):
        tbox = estimate_text_box(t_node, parent_map)
        if tbox[2] > 0 and _outside_canvas(tbox, frame):
            snippet = "".join(t_node.itertext()).strip()[:30]
            emit("error", "TEXT_OUT_OF_BOUNDS", f"<text> extends beyond canvas {frame.width}x{frame.height}: '{snippet}'", target=f"text_{idx}", detail=_box_to_dict(tbox))


def validate_file(path, page_mode=DEFAULT_MODE, margin=MARGIN, quick_mode=False, frame=None):
    """Validate a single SVG file against planners-board guardrails and export rules."""
    svg_path = Path(path)
    frame = frame or project_frame(project_root_of(svg_path))
    content = svg_path.read_text(encoding="utf-8-sig")
    root = ET.fromstring(content)

    issues = []

    def emit(severity, code, message, target=None, detail=None, hint=None):
        issues.append(_issue(severity, code, message, target=target, detail=detail, hint=hint))

    _check_structure_and_css(root, content, frame, emit)
    parent_map = _build_parent_map(root)

    image_nodes = _check_images(root, svg_path, parent_map, emit)
    text_nodes = [
        n for n in root.iter()
        if _local_tag(n) == "text" and not _is_hidden_node(n, parent_map)
    ]
    _check_text_attributes(text_nodes, parent_map, page_mode, emit)

    visible_rects = [
        n for n in root.iter()
        if _local_tag(n) == "rect" and not _is_hidden_node(n, parent_map)
    ]
    visible_lines = [
        n for n in root.iter()
        if _local_tag(n) == "line" and not _is_hidden_node(n, parent_map)
    ]

    if not quick_mode:
        _check_geometry_and_contrast(root, text_nodes, visible_rects, visible_lines, parent_map, frame, margin, emit)

    _check_bounds(root, visible_rects, image_nodes, text_nodes, parent_map, frame, emit)

    drawable = [
        n for n in root.iter()
        if _local_tag(n) in ("path", "circle", "ellipse", "polygon", "polyline", "line", "rect")
        and not _is_hidden_node(n, parent_map)
        and not (_local_tag(n) == "rect" and _is_full_canvas_rect(_rect_box(n, parent_map), frame))
    ]
    if not text_nodes and not image_nodes and not drawable:
        emit("warning", "EMPTY_SLIDE", "Page has neither text, image, nor drawing", target="svg_structure")

    errors = sum(1 for i in issues if i["severity"] == "error")
    warnings = sum(1 for i in issues if i["severity"] == "warning")
    infos = sum(1 for i in issues if i["severity"] == "info")
    status = "fail" if errors else ("warning" if warnings else "pass")
    return {
        "file": str(svg_path),
        "page_mode": page_mode,
        "status": status,
        "summary": {"errors": errors, "warnings": warnings, "infos": infos},
        "issues": issues,
    }


def _auto_commit_pages(root, head, selected, task_id=None):
    """Auto-commit dirty working SVGs for selected pages through board_store guards."""
    if len(selected) == len(head.get("order", [])) and set(selected) == set(head.get("order", [])):
        cmd = {"op": "commit_working", "operation_id": f"chk_{uuid.uuid4().hex}"}
        if task_id:
            cmd["task_id"] = task_id
        res = store_commit(root, cmd)
        if not res.get("ok"):
            return res, set()
        return None, set(res.get("committed_pages") or [])

    committed = set()
    for key in selected:
        cmd = {"op": "commit_working", "page_key": key, "operation_id": f"chk_{uuid.uuid4().hex}"}
        if task_id:
            cmd["task_id"] = task_id
        res = store_commit(root, cmd)
        if not res.get("ok"):
            return res, committed
        if res.get("committed"):
            committed.add(key)
    return None, committed


def _summarize_check(report):
    out = {
        "ok": report["ok"],
        "status": report["status"],
        "project": report["project"],
        "page_count": report["page_count"],
        "committed_pages": report["committed_pages"],
        "overview": report["overview"],
        "pages": [
            {
                "page_key": p["page_key"],
                "revision": p["revision"],
                "status": p["status"],
                "cached": p["cached"],
                "png": p["png"],
                "copy_status": p["copy_audit"]["status"],
                "issue_codes": p["issue_codes"],
            }
            for p in report["pages"]
        ],
    }
    if report.get("lint_only"):
        out["lint_only"] = True
    return out


def _finalize_check_report(root, selected, total_pages, page_records, committed_set, overview_out, *, lint_only=False):
    pages_out = []
    total_errors = total_warnings = total_infos = 0
    for key in selected:
        rec = page_records[key]
        val = rec["validation"]
        total_errors += val["summary"]["errors"]
        total_warnings += val["summary"]["warnings"]
        total_infos += val["summary"]["infos"]
        codes = {i["code"] for i in val["issues"] if i["severity"] in ("error", "warning")}
        codes.update(i["code"] for i in rec["copy_audit"].get("issues", []))
        rec["issue_codes"] = sorted(codes)
        rec["status"] = val["status"]
        pages_out.append(rec)

    overall_status = "fail" if total_errors else ("warning" if total_warnings else "pass")
    result = {
        "ok": total_errors == 0,
        "status": overall_status,
        "project": str(root),
        "page_count": total_pages,
        "committed_pages": [] if lint_only else [k for k in selected if k in committed_set],
        "overview": overview_out,
        "summary": {
            "pages": len(pages_out),
            "errors": total_errors,
            "warnings": total_warnings,
            "infos": total_infos,
            "cached_pages": sum(1 for p in pages_out if p["cached"]),
            "rendered_pages": 0 if lint_only else sum(1 for p in pages_out if not p["cached"]),
        },
        "pages": pages_out,
    }
    if lint_only:
        result["lint_only"] = True
    return result


def _select_pages_and_context(root, head, pages):
    order = list(head.get("order") or [])
    if pages:
        unknown = sorted(set(pages) - set(head.get("pages") or {}))
        if unknown:
            raise StoreError("unknown_page", f"Unknown page key(s): {', '.join(unknown)}", unknown=unknown)
        selected = list(dict.fromkeys(pages))
    else:
        selected = order
    page_content = load(root / CONTENT_REL, {}) or {}
    content_pages = {p["page_key"]: p for p in page_content.get("pages", []) if isinstance(p, dict) and p.get("page_key")}
    return order, selected, content_pages, project_frame(root)


def _check_pages_lint_only(root, head, selected, order, content_pages, canvas, task_id):
    page_records = {}
    preview_pages_dir = root / PREVIEW_PAGES_REL
    for key in selected:
        page_rec = page_value(root, head, key)
        svg_path = lint_working_guard(root, head, key, task_id=task_id)
        page_input = content_pages.get(key) or head["pages"][key].get("input") or {}
        page_mode = page_input.get("mode") or DEFAULT_MODE
        validation = validate_file(svg_path, page_mode=page_mode, frame=canvas)
        copy_res = audit_copy(root, page_input, svg_path, human_text_ledger=page_rec.get("human_text_ledger"))
        png_path = preview_pages_dir / f"{key}.png"
        page_records[key] = {
            "page_key": key,
            "revision": page_rec.get("revision"),
            "committed": False,
            "cached": False,
            "png": str(png_path.resolve()) if png_path.is_file() else None,
            "png_sha256": None,
            "validation": validation,
            "copy_audit": copy_res,
        }
    return _finalize_check_report(root, selected, len(order), page_records, set(), None, lint_only=True)


def check_pages(project_dir, pages=None, summary=False, task_id=None, lint_only=False):
    """Validate pages (stateless under --lint-only; else auto-commit, audit, and render previews)."""
    if not project_dir:
        raise StoreError("missing_project", "Project root is required")
    root = Path(project_dir).expanduser().resolve()

    if lint_only:
        head_path = root / STORE / "head.json"
        if not (head_path.is_file() or (root / MANIFEST_REL).is_file()):
            raise StoreError("missing_project", f"Not an initialized planners-board project: {root}")
        head = load(head_path, {}) or {}
        if not isinstance(head.get("pages"), dict):
            raise StoreError("missing_project", f"Not an initialized planners-board project: {root}")
        order, selected, content_pages, canvas = _select_pages_and_context(root, head, pages)
        report = _check_pages_lint_only(root, head, selected, order, content_pages, canvas, task_id)
        return _summarize_check(report) if summary else report

    head = store_ensure(root)
    order, selected, content_pages, canvas = _select_pages_and_context(root, head, pages)

    failure, committed_set = _auto_commit_pages(root, head, selected, task_id=task_id)
    if failure is not None:
        return failure

    head = store_ensure(root)
    order, selected, content_pages, canvas = _select_pages_and_context(root, head, pages)
    checker_sha = validator_fingerprint(SCRIPTS_DIR)

    preview_pages_dir = root / PREVIEW_PAGES_REL
    cache_dir = root / "_internal" / "preview" / "cache"
    preview_pages_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    render_queue = []
    page_records = {}

    for key in selected:
        page_rec = get_page(root, key)
        revision = page_rec.get("revision")
        if not revision:
            raise StoreError("missing_svg", f"Page {key} has no committed revision", page_key=key)
        svg_path = Path(page_rec["svg_path"])
        page_input = content_pages.get(key) or head["pages"][key].get("input") or {}
        page_mode = page_input.get("mode") or DEFAULT_MODE
        png_path = preview_pages_dir / f"{key}.png"
        cache_file = cache_dir / f"{key}.json"

        cached_meta = load(cache_file)
        png_sha = sha256_bytes(png_path.read_bytes()) if png_path.is_file() else None
        cache_hit = (
            isinstance(cached_meta, dict)
            and cached_meta.get("revision") == revision
            and cached_meta.get("checker_sha256") == checker_sha
            and cached_meta.get("canvas") == canvas.as_dict()
            and cached_meta.get("page_mode") == page_mode
            and png_sha is not None
            and png_sha == cached_meta.get("png_sha256")
            and png_dimensions(png_path) == (canvas.width, canvas.height)
        )

        if cache_hit:
            validation = cached_meta["validation"]
        else:
            validation = validate_file(svg_path, page_mode=page_mode, frame=canvas)
            render_queue.append((key, svg_path, png_path, revision, page_mode, validation, cache_file))

        copy_res = audit_copy(root, page_input, svg_path, human_text_ledger=page_rec.get("human_text_ledger"))
        page_records[key] = {
            "page_key": key,
            "revision": revision,
            "committed": key in committed_set,
            "cached": cache_hit,
            "png": str(png_path.resolve()),
            "png_sha256": png_sha,
            "validation": validation,
            "copy_audit": copy_res,
        }

    if render_queue:
        render_svgs_to_png([(svg, png, canvas.width, canvas.height) for _, svg, png, _, _, _, _ in render_queue])
        for key, _svg, png_path, revision, page_mode, validation, cache_file in render_queue:
            png_sha = sha256_bytes(png_path.read_bytes())
            page_records[key]["png_sha256"] = png_sha
            cache_payload = {
                "page_key": key,
                "revision": revision,
                "checker_sha256": checker_sha,
                "canvas": canvas.as_dict(),
                "page_mode": page_mode,
                "png_sha256": png_sha,
                "validation": validation,
            }
            atomic(cache_file, encoded(cache_payload))

    overview_path = root / "_internal" / "preview" / "overview.png"
    total_pages = len(order)
    if total_pages > 1:
        overview_entries = []
        for k in order:
            p_png = preview_pages_dir / f"{k}.png"
            if p_png.is_file():
                title = (content_pages.get(k) or head["pages"].get(k, {})).get("title") or k
                overview_entries.append((k, title, p_png))
        if len(overview_entries) > 1:
            build_overview_png(overview_entries, overview_path, canvas)
        overview_out = str(overview_path.resolve()) if overview_path.is_file() else None
    else:
        if overview_path.is_file():
            overview_path.unlink()
        overview_out = None

    result = _finalize_check_report(root, selected, total_pages, page_records, committed_set, overview_out, lint_only=False)
    return _summarize_check(result) if summary else result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate planners-board SVGs.")
    parser.add_argument("files", nargs="+", help="SVG file(s) to validate")
    parser.add_argument("--page-mode", default=DEFAULT_MODE, choices=sorted(MODE_FLOOR))
    parser.add_argument("--width", type=int)
    parser.add_argument("--height", type=int)
    args = parser.parse_args(argv)
    if (args.width is None) != (args.height is None):
        parser.error("--width and --height must be supplied together")
    frame = Canvas(args.width, args.height) if args.width is not None else None
    reports = [validate_file(f, page_mode=args.page_mode, frame=frame) for f in args.files]
    total_errors = sum(r["summary"]["errors"] for r in reports)
    print(json.dumps({"ok": total_errors == 0, "reports": reports}, ensure_ascii=False, indent=2))
    return 1 if total_errors else 0


if __name__ == "__main__":
    sys.exit(main())
