#!/usr/bin/env python3
"""Deterministic SVG layout and readability gate for planners-board."""
import argparse
import json
import math
import re
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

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
from lib.common import (  # noqa: E402
    ALLOWED_IMAGE_EXTENSIONS,
    decode_data_uri,
    fingerprint_files,
    image_dimensions as _shared_image_dimensions,
    sha256_file,
)
from lib.css_color import (  # noqa: E402
    blend_rgb as _blend_rgb,
    parse_alpha_token as _parse_alpha_token,
    parse_css_color as _parse_rgb_color,
    relative_luminance as _relative_luminance,
    wcag_contrast_ratio as _wcag_contrast_ratio,
)
from lib.svg_geometry import compose_axis_aligned, parse_axis_aligned_transform  # noqa: E402
from lib.svg_style_inline import (  # noqa: E402
    UNRESOLVED_VAR,
    css_declarations,
    inline_svg_styles_and_vars,
    strip_style_elements,
)
from render_preview import build_overview_png, png_dimensions, render_svgs_to_png  # noqa: E402
from template_ops import GENERIC_FONT_FAMILIES  # noqa: E402

TEXT_RE = re.compile(r"\s+")
_EVENT_HANDLER_ATTR_RE = re.compile(r"^on[a-z]+$", re.I)
_NUM_TOK = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_VIEWBOX_RE = re.compile(
    rf"^\s*({_NUM_TOK})(?:\s*,\s*|\s+)({_NUM_TOK})(?:\s*,\s*|\s+)({_NUM_TOK})(?:\s*,\s*|\s+)({_NUM_TOK})\s*$"
)
_NON_RENDERING_TAGS = frozenset({"defs", "clipPath", "mask", "pattern", "symbol", "metadata"})
_DEF_EXEMPT_TAGS = frozenset({"filter", "marker", "mask", "symbol"})
_ANIMATE_TAGS = frozenset({"animate", "animatetransform", "animatemotion"})
_PROHIBITED_TRANSFORM_RE = re.compile(r"\b(rotate|skew[xy]?|matrix)\s*\(", re.I)
_URL_REF_ALL_RE = re.compile(r"""url\(\s*(['"]?)#([^)'"\s]+)\1\s*\)""", re.I)
_MARKER_ATTRS = frozenset({"marker-start", "marker-mid", "marker-end", "marker"})
_VALID_FONT_WEIGHTS = frozenset({"normal", "bold", "100", "200", "300", "400", "500", "600", "700", "800", "900"})
_NARROW_UNICODE_SYMBOLS = frozenset("•·×÷±°§†‡")
_NARROW_ASCII_CHARS = frozenset(" ilItfrj1()[]{}.,:;!|/'\"`-")
_FULLWIDTH_NARROW_PUNCT = frozenset("（）【】「」『』：；，。、“”‘’！？")

_PAGE_MODES = ("讲", "读")
DEFAULT_MODE = "读"
_CONTRAST_EXEMPT_ROLES = frozenset({"chrome", "axis-tick", "decorative"})


def validator_fingerprint(scripts_dir=SCRIPTS_DIR):
    """Hash checker source and shared geometry/style/color libraries for render cache invalidation."""
    rel_paths = (
        "check_svg.py",
        "copy_audit.py",
        "lib/common.py",
        "lib/css_color.py",
        "lib/svg_geometry.py",
        "lib/svg_style_inline.py",
        "lib/canvas_frame.py",
        "lib/guards.py",
    )
    return fingerprint_files(scripts_dir, rel_paths)


def project_root_of(path):
    """Walk ancestor directories to locate a planners-board project root."""
    cur = Path(path).resolve()
    for parent in cur.parents:
        if (parent / "_internal" / "manifest.json").is_file() or (parent / "_internal" / "store" / "head.json").is_file():
            return parent
    return None


def _local_tag(node):
    return node.tag.split("}")[-1] if "}" in node.tag else node.tag


def _node_target(node, fallback=None):
    return node.get("data-workbench-id") or node.get("id") or fallback or _local_tag(node)


def _matches_canvas_size(root, frame):
    w = _parse_strict_number(root.get("width"))
    h = _parse_strict_number(root.get("height"))
    return (
        w is not None
        and h is not None
        and math.isclose(w, float(frame.width), rel_tol=0.0, abs_tol=1e-6)
        and math.isclose(h, float(frame.height), rel_tol=0.0, abs_tol=1e-6)
    )


def _matches_viewbox(root, frame):
    match = _VIEWBOX_RE.match(str(root.get("viewBox") or ""))
    if not match:
        return False
    vals = [float(match.group(i)) for i in range(1, 5)]
    if not all(math.isfinite(v) for v in vals):
        return False
    expected = (0.0, 0.0, float(frame.width), float(frame.height))
    return all(math.isclose(a, b, rel_tol=0.0, abs_tol=1e-6) for a, b in zip(vals, expected))


def _confinement_root_of(svg_path, project_root=None):
    if project_root is not None:
        return Path(project_root).resolve()
    cur = Path(svg_path).resolve()
    for parent in cur.parents:
        if (parent / "snapshot.json").is_file():
            return parent
    return cur.parent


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


def _is_hidden_node(node, parent_map):
    cur = node
    seen_vis = None
    while cur is not None:
        if _local_tag(cur) in _NON_RENDERING_TAGS:
            return True
        if cur.get("display") == "none":
            return True
        if seen_vis is None and cur.get("visibility") is not None:
            seen_vis = str(cur.get("visibility")).strip().lower()
        cur = parent_map.get(cur)
    return seen_vis in ("hidden", "collapse")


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


def _accumulated_group_opacity(node, parent_map):
    acc = 1.0
    cur = node
    while cur is not None:
        raw_op = cur.get("opacity")
        if raw_op is not None:
            acc *= _parse_alpha_token(raw_op) if "%" in str(raw_op) else max(0.0, min(1.0, _parse_float(raw_op, 1.0)))
        cur = parent_map.get(cur)
    return acc


def _effective_fill_alpha(node, parent_map, color_alpha=1.0):
    raw_fop = _attr_value(node, parent_map, "fill-opacity")
    fop = (_parse_alpha_token(raw_fop) if "%" in str(raw_fop) else max(0.0, min(1.0, _parse_float(raw_fop, 1.0)))) if raw_fop is not None else 1.0
    return _accumulated_group_opacity(node, parent_map) * fop * max(0.0, min(1.0, float(color_alpha)))


def _is_bold_font_weight(weight_val):
    low = str(weight_val or "").strip().lower()
    if low in ("bold", "bolder"):
        return True
    try:
        return float(low) >= 700.0
    except ValueError:
        return False


def _is_wcag_large_text(effective_font_size, weight_val):
    if effective_font_size >= 24.0 - 1e-6:
        return True
    return _is_bold_font_weight(weight_val) and effective_font_size >= 19.0 - 1e-6


_PATH_TOKEN_RE = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d*\.)?\d+(?:[eE][-+]?\d+)?")


def _parse_coord_or_pct(raw, default_val, span=1.0):
    if raw is None:
        return default_val
    s = str(raw).strip()
    if not s:
        return default_val
    if s.endswith("%"):
        return (float(s[:-1]) / 100.0) * span
    return float(s)


def _build_gradient_index(root):
    raw_nodes = {}
    for node in root.iter():
        if _local_tag(node) in ("linearGradient", "radialGradient") and node.get("id"):
            raw_nodes[node.get("id")] = node

    def _stops_for(gid, visited=None):
        visited = visited or set()
        if gid in visited or gid not in raw_nodes:
            return []
        visited.add(gid)
        gnode = raw_nodes[gid]
        stops = []
        last_off = 0.0
        for child in gnode:
            if _local_tag(child) != "stop":
                continue
            off_raw = child.get("offset")
            off = _parse_coord_or_pct(off_raw, last_off, span=1.0)
            off = max(last_off, min(1.0, off))
            last_off = off
            sc = _parse_rgb_color(child.get("stop-color") or "#000000") or (0, 0, 0, 1.0)
            sop_raw = child.get("stop-opacity")
            sop = _parse_alpha_token(sop_raw) if sop_raw is not None else 1.0
            stops.append((off, (float(sc[0]), float(sc[1]), float(sc[2]), sc[3] * sop)))
        if not stops:
            ref = (gnode.get("href") or gnode.get("{http://www.w3.org/1999/xlink}href") or "").strip()
            if ref.startswith("#"):
                return _stops_for(ref[1:], visited)
        return stops

    index = {}
    for gid, gnode in raw_nodes.items():
        stops = _stops_for(gid)
        if stops:
            index[gid] = (gnode, stops)
    return index


def _interp_gradient_stops(stops, t):
    if t <= stops[0][0]:
        return stops[0][1]
    if t >= stops[-1][0]:
        return stops[-1][1]
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t0 <= t <= t1:
            if t1 - t0 <= 1e-9:
                return c1
            u = (t - t0) / (t1 - t0)
            return (
                c0[0] + (c1[0] - c0[0]) * u,
                c0[1] + (c1[1] - c0[1]) * u,
                c0[2] + (c1[2] - c0[2]) * u,
                c0[3] + (c1[3] - c0[3]) * u,
            )
    return stops[-1][1]


def _sample_gradient_rgba_list(grad_entry, sbox, tbox, frame, shape_alpha=1.0):
    gnode, stops = grad_entry
    tag = _local_tag(gnode)
    units = (gnode.get("gradientUnits") or "objectBoundingBox").strip()
    has_tf = bool((gnode.get("gradientTransform") or "").strip())
    bx, by, bw, bh = sbox
    tx, ty, tw, th = tbox
    corners = [(tx, ty), (tx + tw, ty), (tx, ty + th), (tx + tw, ty + th), (tx + tw / 2.0, ty + th / 2.0)]
    ts = None

    if not has_tf and tag == "linearGradient":
        if units == "userSpaceOnUse":
            gx1 = _parse_coord_or_pct(gnode.get("x1"), 0.0, frame.width)
            gy1 = _parse_coord_or_pct(gnode.get("y1"), 0.0, frame.height)
            gx2 = _parse_coord_or_pct(gnode.get("x2"), float(frame.width), frame.width)
            gy2 = _parse_coord_or_pct(gnode.get("y2"), 0.0, frame.height)
        else:
            gx1 = bx + _parse_coord_or_pct(gnode.get("x1"), 0.0, 1.0) * bw
            gy1 = by + _parse_coord_or_pct(gnode.get("y1"), 0.0, 1.0) * bh
            gx2 = bx + _parse_coord_or_pct(gnode.get("x2"), 1.0, 1.0) * bw
            gy2 = by + _parse_coord_or_pct(gnode.get("y2"), 0.0, 1.0) * bh
        dx, dy = gx2 - gx1, gy2 - gy1
        len_sq = dx * dx + dy * dy
        if len_sq > 1e-6:
            proj = [max(0.0, min(1.0, ((px - gx1) * dx + (py - gy1) * dy) / len_sq)) for px, py in corners]
            t_min, t_max = min(proj), max(proj)
            ts = sorted({t_min, t_max, *(off for off, _ in stops if t_min <= off <= t_max)})
    elif not has_tf and tag == "radialGradient":
        if units == "userSpaceOnUse":
            cx = _parse_coord_or_pct(gnode.get("cx"), frame.width * 0.5, frame.width)
            cy = _parse_coord_or_pct(gnode.get("cy"), frame.height * 0.5, frame.height)
            rx = ry = max(1e-3, _parse_coord_or_pct(gnode.get("r"), min(frame.width, frame.height) * 0.5, min(frame.width, frame.height)))
        else:
            cx = bx + _parse_coord_or_pct(gnode.get("cx"), 0.5, 1.0) * bw
            cy = by + _parse_coord_or_pct(gnode.get("cy"), 0.5, 1.0) * bh
            r_norm = max(1e-3, _parse_coord_or_pct(gnode.get("r"), 0.5, 1.0))
            rx, ry = max(1e-3, r_norm * bw), max(1e-3, r_norm * bh)
        dists = [max(0.0, min(1.0, math.hypot((px - cx) / rx, (py - cy) / ry))) for px, py in corners]
        t_min = 0.0 if (tx <= cx <= tx + tw and ty <= cy <= ty + th) else min(dists)
        t_max = max(dists)
        ts = sorted({t_min, t_max, *(off for off, _ in stops if t_min <= off <= t_max)})

    if not ts:
        ts = sorted({off for off, _ in stops})
    out = []
    for t in ts:
        r, g, b, a = _interp_gradient_stops(stops, t)
        out.append((r, g, b, a * shape_alpha))
    return out


def _polygon_points(raw_points, dx, dy, sx, sy):
    nums = [float(v) for v in re.findall(r"[-+]?(?:\d*\.)?\d+(?:[eE][-+]?\d+)?", str(raw_points or ""))]
    return [(dx + nums[i] * sx, dy + nums[i + 1] * sy) for i in range(0, len(nums) - 1, 2)]


def _point_in_polygon(px, py, pts):
    inside = False
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        if ((y1 > py) != (y2 > py)) and (px < (x2 - x1) * (py - y1) / ((y2 - y1) or 1e-12) + x1):
            inside = not inside
    return inside


def _path_bbox(raw_d, dx, dy, sx, sy):
    tokens = _PATH_TOKEN_RE.findall(str(raw_d or ""))
    if not tokens:
        return None
    xs, ys = [], []
    cx = cy = start_x = start_y = 0.0
    cmd = None
    idx = 0
    arg_counts = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}
    while idx < len(tokens):
        tok = tokens[idx]
        if tok.isalpha():
            cmd = tok
            idx += 1
            if cmd in ("Z", "z"):
                cx, cy = start_x, start_y
            continue
        if cmd is None:
            break
        upper = cmd.upper()
        need = arg_counts.get(upper, 0)
        if need == 0 or idx + need > len(tokens):
            break
        try:
            vals = [float(tokens[idx + k]) for k in range(need)]
        except ValueError:
            break
        idx += need
        rel = cmd.islower()
        if upper == "M":
            cx = (cx + vals[0]) if rel else vals[0]
            cy = (cy + vals[1]) if rel else vals[1]
            start_x, start_y = cx, cy
            xs.append(dx + cx * sx)
            ys.append(dy + cy * sy)
            cmd = "l" if rel else "L"
        elif upper == "L":
            cx = (cx + vals[0]) if rel else vals[0]
            cy = (cy + vals[1]) if rel else vals[1]
            xs.append(dx + cx * sx)
            ys.append(dy + cy * sy)
        elif upper == "H":
            cx = (cx + vals[0]) if rel else vals[0]
            xs.append(dx + cx * sx)
            ys.append(dy + cy * sy)
        elif upper == "V":
            cy = (cy + vals[0]) if rel else vals[0]
            xs.append(dx + cx * sx)
            ys.append(dy + cy * sy)
        elif upper in ("C", "S", "Q", "T"):
            for k in range(0, need, 2):
                px = (cx + vals[k]) if rel else vals[k]
                py = (cy + vals[k + 1]) if rel else vals[k + 1]
                xs.append(dx + px * sx)
                ys.append(dy + py * sy)
            cx = (cx + vals[-2]) if rel else vals[-2]
            cy = (cy + vals[-1]) if rel else vals[-1]
        elif upper == "A":
            cx = (cx + vals[5]) if rel else vals[5]
            cy = (cy + vals[6]) if rel else vals[6]
            xs.append(dx + cx * sx)
            ys.append(dy + cy * sy)
    if not xs or not ys:
        return None
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    return (min_x, min_y, max_x - min_x, max_y - min_y)


def _url_ref_id(raw_value):
    match = _URL_REF_ALL_RE.search(str(raw_value or ""))
    return match.group(2) if match else None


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


def _outside_canvas(box, frame, tolerance=5.0):
    x, y, w, h = box
    return x + w > frame.width + tolerance or y + h > frame.height + tolerance or x < -tolerance or y < -tolerance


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


def _check_security(root, emit):
    for node in root.iter():
        tag = _local_tag(node).lower()
        target = _node_target(node, fallback="svg_structure")
        if tag == "script":
            emit(
                "error",
                "PROHIBITED_SCRIPT",
                "SVG contains <script> element — executable scripts are prohibited",
                target=target,
            )
        for attr_k, attr_v in node.attrib.items():
            local_attr = attr_k.split("}")[-1]
            if _EVENT_HANDLER_ATTR_RE.match(local_attr):
                emit(
                    "error",
                    "PROHIBITED_EVENT_HANDLER",
                    f"SVG element <{_local_tag(node)}> uses prohibited event handler attribute {local_attr!r}",
                    target=target,
                )
            elif local_attr.lower() == "href" and tag != "image" and str(attr_v or "").strip().lower().startswith("javascript:"):
                emit(
                    "error",
                    "PROHIBITED_SCRIPT",
                    f"SVG element <{_local_tag(node)}> uses prohibited javascript: href",
                    target=target,
                )


def _is_in_image_export_slot(node, parent_map):
    cur = node
    while cur is not None:
        if _local_tag(cur) == "g" and (cur.get("data-slot-export") or "").strip().lower() == "image":
            return True
        cur = parent_map.get(cur)
    return False


def _has_non_axis_transform(node, parent_map):
    cur = node
    while cur is not None:
        tf = cur.get("transform") or ""
        if tf and _PROHIBITED_TRANSFORM_RE.search(tf):
            return True
        cur = parent_map.get(cur)
    return False


def _collect_node_id_refs(node):
    refs = set()
    for attr_k, attr_v in node.attrib.items():
        if not attr_v:
            continue
        val = str(attr_v)
        for _quote, ref_id in _URL_REF_ALL_RE.findall(val):
            refs.add(ref_id)
        local_k = attr_k.split("}")[-1].lower()
        if local_k == "href" and val.strip().startswith("#"):
            refs.add(val.strip()[1:])
    return refs


def _collect_drawingml_exempt_nodes(root, parent_map):
    """Collect nodes exempt from DrawingML-only rules: <g data-slot-export='image'> subtrees and their exclusive defs."""
    slot_nodes = {id(n) for n in root.iter() if _is_in_image_export_slot(n, parent_map)}
    if not slot_nodes:
        return set()

    def_roots_by_id = {}
    def_descendant_ids = set()
    for node in root.iter():
        if id(node) in slot_nodes:
            continue
        parent = parent_map.get(node)
        in_outer_defs = parent is not None and _local_tag(parent) == "defs" and id(parent) not in slot_nodes
        if in_outer_defs or _local_tag(node).lower() in _DEF_EXEMPT_TAGS:
            nid = (node.get("id") or "").strip()
            if nid:
                def_roots_by_id[nid] = node
            for sub in node.iter():
                def_descendant_ids.add(id(sub))

    slot_refs = set()
    ordinary_refs = set()
    for node in root.iter():
        nid_int = id(node)
        if nid_int in slot_nodes:
            slot_refs.update(_collect_node_id_refs(node))
        elif nid_int not in def_descendant_ids and _local_tag(node) != "defs":
            ordinary_refs.update(_collect_node_id_refs(node))

    def _expand_refs(seed_refs):
        expanded = set(seed_refs)
        queue = list(seed_refs)
        while queue:
            ref_id = queue.pop()
            target_node = def_roots_by_id.get(ref_id)
            if target_node is None:
                continue
            for sub in target_node.iter():
                for child_ref in _collect_node_id_refs(sub):
                    if child_ref not in expanded:
                        expanded.add(child_ref)
                        queue.append(child_ref)
        return expanded

    slot_refs = _expand_refs(slot_refs)
    ordinary_refs = _expand_refs(ordinary_refs)

    exempt = set(slot_nodes)
    for ref_id in slot_refs - ordinary_refs:
        target_node = def_roots_by_id.get(ref_id)
        if target_node is not None:
            for sub in target_node.iter():
                exempt.add(id(sub))
    return exempt


def _check_drawingml_syntax(root, exempt_nodes, emit):
    reported = set()

    def emit_once(node, code, message):
        key = (id(node), code)
        if key in reported:
            return
        reported.add(key)
        emit("error", code, message, target=_node_target(node, fallback="svg_structure"))

    for node in root.iter():
        if id(node) in exempt_nodes:
            continue
        raw_tag = _local_tag(node)
        tag = raw_tag.lower()
        if tag == "marker":
            emit_once(node, "PROHIBITED_MARKER", "SVG uses <marker> — use explicit rotated <polygon> arrowheads")
        elif tag == "filter":
            emit_once(node, "PROHIBITED_FILTER", "SVG uses <filter> — unsupported for deterministic PPTX/PDF fidelity")
        elif tag == "mask":
            emit_once(node, "PROHIBITED_MASK", "SVG uses <mask> — unsupported in export conversion")
        elif tag == "foreignobject":
            emit_once(node, "PROHIBITED_FOREIGNOBJECT", "SVG uses <foreignObject> — unsupported in export conversion")
        elif tag == "use":
            emit_once(node, "PROHIBITED_USE", "SVG uses <use> — unsupported in export conversion")
        elif tag in _ANIMATE_TAGS:
            emit_once(node, "PROHIBITED_ANIMATE", f"SVG uses <{raw_tag}> — unsupported in export conversion")

        for attr_k, attr_v in node.attrib.items():
            local_attr = attr_k.split("}")[-1].lower()
            val_low = str(attr_v or "").strip().lower()
            if local_attr in _MARKER_ATTRS and val_low and val_low != "none":
                emit_once(node, "PROHIBITED_MARKER", f"SVG uses {local_attr} — use explicit rotated <polygon> arrowheads")
            elif local_attr == "filter" and val_low and val_low != "none":
                emit_once(node, "PROHIBITED_FILTER", "SVG uses filter — unsupported for deterministic PPTX/PDF fidelity")
            elif local_attr == "mask" and val_low and val_low != "none":
                emit_once(node, "PROHIBITED_MASK", "SVG uses mask — unsupported in export conversion")
            elif local_attr == "textlength":
                emit_once(node, "PROHIBITED_TEXTLENGTH", "SVG uses textLength — unsupported in export conversion")
            elif local_attr == "lengthadjust":
                emit_once(node, "PROHIBITED_LENGTHADJUST", "SVG uses lengthAdjust — unsupported in export conversion")
            elif local_attr == "transform":
                tf_match = _PROHIBITED_TRANSFORM_RE.search(str(attr_v or ""))
                if tf_match:
                    emit_once(
                        node,
                        "PROHIBITED_TRANSFORM",
                        f"SVG uses transform with {tf_match.group(1)}() — only translate/scale allowed",
                    )


def _check_structure_and_css(root, content, frame, emit, tokens_css=None):
    if not _matches_canvas_size(root, frame):
        emit("error", "INVALID_CANVAS_SIZE", f'SVG root must use width="{frame.width}" and height="{frame.height}"', target="svg_root")
    if not _matches_viewbox(root, frame):
        emit("error", "INVALID_VIEWBOX", f'SVG root must use viewBox="{frame.viewbox}"', target="svg_root")

    _check_security(root, emit)

    # Expand <style>, :root vars (plus external theme tokens.css when present), and style="" BEFORE stripping <style>.
    undefined_refs = []
    style_source = f"<style>{tokens_css}</style>\n{content}" if tokens_css else content
    inline_svg_styles_and_vars(root, raw_svg_text=style_source, undefined_refs=undefined_refs)

    reported_undef = set()
    for node, attr_k, token, fallback in undefined_refs:
        nid = _node_target(node)
        key = (id(node), attr_k, token)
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
        inline_decls = css_declarations(node.attrib.get("style"))
        for attr_k, attr_v in node.attrib.items():
            if attr_k == "style" and inline_decls:
                continue
            if UNRESOLVED_VAR.search(str(attr_v)):
                nid = _node_target(node)
                for token in re.findall(r"var\(\s*(--[A-Za-z0-9_-]+)", str(attr_v)):
                    key = (id(node), attr_k, token)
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
    parent_map = _build_parent_map(root)
    exempt_nodes = _collect_drawingml_exempt_nodes(root, parent_map)
    _check_drawingml_syntax(root, exempt_nodes, emit)
    return parent_map, exempt_nodes


def _check_images(root, svg_path, parent_map, emit, confinement_root=None):
    base_boundary = Path(confinement_root).resolve() if confinement_root else Path(svg_path).resolve().parent
    image_nodes = [
        n for n in root.iter()
        if _local_tag(n) == "image" and not _is_hidden_node(n, parent_map)
    ]
    for idx, node in enumerate(image_nodes, 1):
        target = _node_target(node, fallback=f"image_{idx}")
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
                _, data = decode_data_uri(href)
            except ValueError:
                emit("error", "MISSING_IMAGE", "Embedded data URI image could not be decoded", target=target)
        elif Path(href).is_absolute():
            emit("error", "MISSING_IMAGE", f"Image href must be relative, not absolute: {href}", target=target)
        else:
            resolved = (Path(svg_path).resolve().parent / href).resolve()
            if resolved == base_boundary or base_boundary not in resolved.parents:
                emit(
                    "error",
                    "IMAGE_PATH_TRAVERSAL",
                    f"Image href escapes project root: {href}",
                    target=target,
                    detail={"href": href, "project_root": str(base_boundary)},
                )
            elif not resolved.is_file():
                emit("error", "MISSING_IMAGE", f"Image href does not resolve on disk: {href}", target=target)
            elif resolved.suffix.lower() not in ALLOWED_IMAGE_EXTENSIONS:
                emit(
                    "error",
                    "UNSUPPORTED_IMAGE_FORMAT",
                    f"Unsupported image extension '{resolved.suffix.lower()}'; expected one of {', '.join(ALLOWED_IMAGE_EXTENSIONS)}",
                    target=target,
                )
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


def _check_text_attributes(text_nodes, parent_map, exempt_nodes, emit):
    for idx, node in enumerate(text_nodes, 1):
        tid = _node_target(node, fallback=f"text_{idx}")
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

        if id(node) not in exempt_nodes:
            if weight_val and weight_val not in _VALID_FONT_WEIGHTS:
                emit("error", "INVALID_FONT_WEIGHT", f"Invalid font-weight {weight_val!r}", target=tid)
            for child in node.iter():
                if child is node or _local_tag(child) != "tspan" or _is_hidden_node(child, parent_map):
                    continue
                if id(child) in exempt_nodes:
                    continue
                c_wt = (child.get("font-weight") or "").strip()
                if c_wt and c_wt not in _VALID_FONT_WEIGHTS:
                    emit("error", "INVALID_FONT_WEIGHT", f"Invalid font-weight {c_wt!r}", target=_node_target(child, fallback=tid))


def _is_contrast_exempt(node, parent_map):
    role = (_attr_value(node, parent_map, "data-role") or "").strip().lower()
    return role in _CONTRAST_EXEMPT_ROLES


def _check_contrast(root, text_nodes, parent_map, frame, emit):
    """Linearized WCAG 2.1 text contrast gate with declarative role exemptions and image-backdrop downgrade."""
    text_boxes = []
    for idx, node in enumerate(text_nodes, 1):
        tbox = estimate_text_box(node, parent_map)
        if tbox[2] > 0:
            text_boxes.append((_node_target(node, fallback=f"text_{idx}"), node, tbox, "".join(node.itertext()).strip()[:30]))

    dom_order = {n: idx for idx, n in enumerate(root.iter())}
    gradients = _build_gradient_index(root)
    canvas_backdrop = (255.0, 255.0, 255.0)
    root_bg = _parse_rgb_color(root.get("background-color") or root.get("background"))
    if root_bg is not None and root_bg[3] > 0:
        canvas_backdrop = _blend_rgb(root_bg, canvas_backdrop, root_bg[3])

    bg_layers = []
    for node in root.iter():
        tag = _local_tag(node)
        if _is_hidden_node(node, parent_map):
            continue
        if tag == "image":
            if _accumulated_group_opacity(node, parent_map) <= 1e-4:
                continue
            ibox = _rect_box(node, parent_map)
            if ibox[2] > 0.0 and ibox[3] > 0.0:
                bg_layers.append((dom_order.get(node, 0), ibox, ("image_rect", ibox), ("image",)))
            continue
        if tag not in ("rect", "circle", "ellipse", "polygon", "path"):
            continue
        raw_fill = _attr_value(node, parent_map, "fill")
        if tag in ("path", "polygon") and raw_fill is None:
            continue
        eff_fill = raw_fill if raw_fill is not None else "#000000"
        low_fill = str(eff_fill).strip().lower()
        if not low_fill or low_fill in ("none", "transparent"):
            continue

        shape_base_alpha = _effective_fill_alpha(node, parent_map, 1.0)
        if shape_base_alpha <= 1e-4:
            continue

        sbox = None
        geom = None
        if tag == "rect":
            sbox = _rect_box(node, parent_map)
            geom = ("rect", sbox)
        elif tag in ("circle", "ellipse"):
            sbox = _circle_or_ellipse_box(node, parent_map)
            geom = ("ellipse", (sbox[0] + sbox[2] / 2.0, sbox[1] + sbox[3] / 2.0, sbox[2] / 2.0, sbox[3] / 2.0))
        elif tag == "polygon":
            dx, dy, sx, sy = _get_accumulated_transform(node, parent_map)
            pts = _polygon_points(node.get("points"), dx, dy, sx, sy)
            if len(pts) >= 3:
                xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                sbox = (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
                geom = ("polygon", pts, sbox)
        elif tag == "path":
            dx, dy, sx, sy = _get_accumulated_transform(node, parent_map)
            sbox = _path_bbox(node.get("d"), dx, dy, sx, sy)
            if sbox is not None:
                geom = ("rect", sbox)

        if sbox is None or geom is None or sbox[2] < 12.0 or sbox[3] < 12.0:
            continue

        rgba = _parse_rgb_color(eff_fill)
        if rgba is not None:
            eff_a = shape_base_alpha * rgba[3]
            if eff_a > 1e-4:
                bg_layers.append((dom_order.get(node, 0), sbox, geom, ("solid", (float(rgba[0]), float(rgba[1]), float(rgba[2]), eff_a))))
        else:
            gid = _url_ref_id(eff_fill)
            if gid and gid in gradients:
                bg_layers.append((dom_order.get(node, 0), sbox, geom, ("gradient", gradients[gid], shape_base_alpha)))

    def _layer_covers_point(geom, px, py):
        kind = geom[0]
        if kind == "image_rect":
            rb = geom[1]
            return (rb[0] <= px <= rb[0] + rb[2]) and (rb[1] <= py <= rb[1] + rb[3])
        if kind == "rect":
            rb = geom[1]
            return (rb[0] - 2.0 <= px <= rb[0] + rb[2] + 2.0) and (rb[1] - 2.0 <= py <= rb[1] + rb[3] + 2.0)
        if kind == "ellipse":
            cx, cy, rx, ry = geom[1]
            return ((px - cx) / (rx + 2.0)) ** 2 + ((py - cy) / (ry + 2.0)) ** 2 <= 1.0
        if kind == "polygon":
            pts, pb = geom[1], geom[2]
            if not ((pb[0] - 2.0 <= px <= pb[0] + pb[2] + 2.0) and (pb[1] - 2.0 <= py <= pb[1] + pb[3] + 2.0)):
                return False
            return _point_in_polygon(px, py, pts)
        return False

    def _effective_bg_candidates(point, tbox, el_z):
        px, py = point
        candidates = [canvas_backdrop]
        over_image = False
        for lz, sbox, geom, paint in bg_layers:
            if lz >= el_z:
                break
            if not _layer_covers_point(geom, px, py):
                continue
            if paint[0] == "image":
                over_image = True
            elif paint[0] == "solid":
                r, g, b, a = paint[1]
                if a >= 1.0 - 1e-6:
                    candidates = [(r, g, b)]
                    over_image = False
                else:
                    candidates = [_blend_rgb((r, g, b), bg, a) for bg in candidates]
            else:
                rgba_stops = _sample_gradient_rgba_list(paint[1], sbox, tbox, frame, shape_alpha=paint[2])
                next_cands = []
                for r, g, b, a in rgba_stops:
                    if a >= 1.0 - 1e-6:
                        next_cands.append((r, g, b))
                    else:
                        next_cands.extend(_blend_rgb((r, g, b), bg, a) for bg in candidates)
                if rgba_stops and all(a >= 1.0 - 1e-6 for _, _, _, a in rgba_stops):
                    over_image = False
                if len(next_cands) > 8:
                    next_cands.sort(key=_relative_luminance)
                    next_cands = [next_cands[0], next_cands[len(next_cands) // 2], next_cands[-1]]
                candidates = next_cands or candidates
        return candidates, over_image

    for tid_a, t_node, tbox, txt_a in text_boxes:
        if _is_contrast_exempt(t_node, parent_map):
            continue
        tz = dom_order.get(t_node, 0)
        bg_candidates, over_image = _effective_bg_candidates((tbox[0] + tbox[2] / 2.0, tbox[1] + tbox[3] / 2.0), tbox, tz)

        _, _, sx, sy = _get_accumulated_transform(t_node, parent_map)
        scale_f = min(abs(sx), abs(sy))
        runs = []
        has_direct_text = bool((t_node.text or "").strip()) or any(bool((c.tail or "").strip()) for c in t_node)
        tspans = [c for c in t_node.iter() if _local_tag(c) == "tspan" and not _is_hidden_node(c, parent_map) and (c.text or "").strip()]
        if has_direct_text or not tspans:
            runs.append(t_node)
        runs.extend(tspans)

        worst_fail = None
        for run_node in runs:
            if _is_contrast_exempt(run_node, parent_map):
                continue
            raw_f = _attr_value(run_node, parent_map, "fill")
            fg_samples = []
            rgba = _parse_rgb_color(raw_f)
            if rgba is not None:
                eff_a = _effective_fill_alpha(run_node, parent_map, rgba[3])
                if eff_a <= 1e-4:
                    continue
                fg_samples.append((float(rgba[0]), float(rgba[1]), float(rgba[2]), eff_a))
            else:
                gid = _url_ref_id(raw_f)
                if gid and gid in gradients:
                    base_a = _effective_fill_alpha(run_node, parent_map, 1.0)
                    if base_a <= 1e-4:
                        continue
                    fg_samples.extend(_sample_gradient_rgba_list(gradients[gid], tbox, tbox, frame, shape_alpha=base_a))
            if not fg_samples:
                continue

            eff_fs = _parse_float(_attr_value(run_node, parent_map, "font-size"), 16.0) * scale_f
            eff_fw = (_attr_value(run_node, parent_map, "font-weight") or "normal").strip()
            is_large = _is_wcag_large_text(eff_fs, eff_fw)
            required_ratio = 3.0 if is_large else 4.5

            for fg_r, fg_g, fg_b, fg_a in fg_samples:
                for bg_rgb in bg_candidates:
                    bg_lum = _relative_luminance(bg_rgb)
                    comp_fg = _blend_rgb((fg_r, fg_g, fg_b), bg_rgb, fg_a)
                    fg_lum = _relative_luminance(comp_fg)
                    ratio = _wcag_contrast_ratio(fg_lum, bg_lum)
                    if ratio < required_ratio:
                        if worst_fail is None or ratio < worst_fail["ratio"]:
                            worst_fail = {
                                "raw_f": raw_f,
                                "ratio": ratio,
                                "required_ratio": required_ratio,
                                "is_large": is_large,
                                "eff_fs": eff_fs,
                                "eff_fw": eff_fw,
                                "eff_opacity": fg_a,
                                "fg_lum": fg_lum,
                                "bg_lum": bg_lum,
                            }

        if worst_fail is not None:
            detail = {
                "fg_color": worst_fail["raw_f"],
                "contrast_ratio": round(worst_fail["ratio"], 2),
                "required_ratio": worst_fail["required_ratio"],
                "is_large_text": worst_fail["is_large"],
                "effective_font_size": round(worst_fail["eff_fs"], 1),
                "font_weight": worst_fail["eff_fw"],
                "effective_opacity": round(worst_fail["eff_opacity"], 3),
                "fg_luminance": round(worst_fail["fg_lum"], 4),
                "bg_luminance": round(worst_fail["bg_lum"], 4),
            }
            if over_image:
                detail["over_image_backdrop"] = True
                emit(
                    "warning",
                    "LOW_CONTRAST_TEXT",
                    f"Text over <image> backdrop has low contrast against fallback vector background ({worst_fail['ratio']:.2f}:1 < {worst_fail['required_ratio']:.1f}:1); verify legibility in Visual QA: '{txt_a}'",
                    target=tid_a,
                    detail=detail,
                    hint="Text intersects an earlier-z-order <image>; confirm contrast in Chromium PNG Visual QA or adjust text/scrim.",
                )
            else:
                emit(
                    "error",
                    "LOW_CONTRAST_TEXT",
                    f"Low text contrast {worst_fail['ratio']:.2f}:1 (< {worst_fail['required_ratio']:.1f}:1 WCAG threshold): '{txt_a}'",
                    target=tid_a,
                    detail=detail,
                    hint="Increase text/background contrast to >= 4.5:1 for body copy or >= 3.0:1 for large display text (>=24px or >=19px bold).",
                )


def _check_bounds(root, visible_rects, image_nodes, text_nodes, parent_map, frame, emit):
    for idx, r_node in enumerate(visible_rects, 1):
        if _has_non_axis_transform(r_node, parent_map):
            continue
        rbox = _rect_box(r_node, parent_map)
        if rbox[2] > 0 and rbox[3] > 0 and _outside_canvas(rbox, frame):
            emit("error", "OUT_OF_BOUNDS", f"<rect> extends beyond canvas {frame.width}x{frame.height}", target=_node_target(r_node, fallback=f"rect_{idx}"), detail=_box_to_dict(rbox))
    for idx, i_node in enumerate(image_nodes, 1):
        if _has_non_axis_transform(i_node, parent_map):
            continue
        ibox = _rect_box(i_node, parent_map)
        if ibox[2] > 0 and ibox[3] > 0 and _outside_canvas(ibox, frame):
            emit("error", "OUT_OF_BOUNDS", f"<image> extends beyond canvas {frame.width}x{frame.height}", target=_node_target(i_node, fallback=f"image_{idx}"), detail=_box_to_dict(ibox))
    shape_idx = 0
    for node in root.iter():
        tag = _local_tag(node)
        if _is_hidden_node(node, parent_map) or _has_non_axis_transform(node, parent_map):
            continue
        if tag in ("circle", "ellipse"):
            shape_idx += 1
            cbox = _circle_or_ellipse_box(node, parent_map)
            if cbox[2] > 0 and cbox[3] > 0 and _outside_canvas(cbox, frame):
                emit("error", "OUT_OF_BOUNDS", f"<{tag}> extends beyond canvas {frame.width}x{frame.height}", target=_node_target(node, fallback=f"{tag}_{shape_idx}"), detail=_box_to_dict(cbox))
        elif tag == "line":
            shape_idx += 1
            x1, y1, x2, y2 = _line_coords(node, parent_map)
            lbox = (min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))
            if _outside_canvas(lbox, frame):
                emit("error", "OUT_OF_BOUNDS", f"<line> extends beyond canvas {frame.width}x{frame.height}", target=_node_target(node, fallback=f"line_{shape_idx}"), detail=_box_to_dict(lbox))
    for idx, t_node in enumerate(text_nodes, 1):
        if _has_non_axis_transform(t_node, parent_map):
            continue
        tbox = estimate_text_box(t_node, parent_map)
        if tbox[2] <= 0:
            continue
        dx, dy, sx, sy = _get_accumulated_transform(t_node, parent_map)
        anchor_x = dx + _parse_float(t_node.get("x")) * sx
        anchor_y = dy + _parse_float(t_node.get("y")) * sy
        anchor_outside = (
            anchor_x < -5.0
            or anchor_x > frame.width + 5.0
            or anchor_y < -5.0
            or anchor_y > frame.height + 5.0
        )
        if anchor_outside:
            snippet = "".join(t_node.itertext()).strip()[:30]
            emit(
                "error",
                "TEXT_OUT_OF_BOUNDS",
                f"<text> anchor ({anchor_x:.1f}, {anchor_y:.1f}) lies outside canvas {frame.width}x{frame.height}: '{snippet}'",
                target=_node_target(t_node, fallback=f"text_{idx}"),
                detail={**_box_to_dict(tbox), "anchor_x": round(anchor_x, 1), "anchor_y": round(anchor_y, 1)},
            )
        elif _outside_canvas(tbox, frame):
            snippet = "".join(t_node.itertext()).strip()[:30]
            emit(
                "warning",
                "TEXT_OUT_OF_BOUNDS",
                f"<text> estimated bounds extend beyond canvas {frame.width}x{frame.height}; verify in Visual QA: '{snippet}'",
                target=_node_target(t_node, fallback=f"text_{idx}"),
                detail={**_box_to_dict(tbox), "estimated": True},
            )


def _invalid_xml_report(svg_path, page_mode, message, detail=None):
    issue = _issue(
        "error",
        "INVALID_XML",
        message,
        target="svg_root",
        detail=detail,
        hint="Fix XML syntax errors (unclosed tags, unescaped '&' or '<' in text, mismatched quotes).",
    )
    return {
        "file": str(svg_path),
        "page_mode": page_mode,
        "status": "fail",
        "summary": {"errors": 1, "warnings": 0, "infos": 0},
        "issues": [issue],
    }


def _parse_raw_svg(svg_path):
    """Read and parse an SVG file once, returning (content, raw_tree, error_tuple)."""
    try:
        content = Path(svg_path).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        return None, None, (f"Unreadable UTF-8 SVG content: {exc}", None)
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        pos = getattr(exc, "position", None)
        detail = {"line": pos[0], "column": pos[1]} if pos else None
        return content, None, (f"Malformed SVG XML: {exc}", detail)
    if _local_tag(root) != "svg":
        return content, None, (f"SVG root element must be <svg>, got <{_local_tag(root)}>", None)
    return content, root, None


def validate_file(path, page_mode=DEFAULT_MODE, quick_mode=False, frame=None, tokens_css=None, *, parsed_tree=None, raw_content=None):
    """Validate a single SVG file against planners-board structural, DrawingML editability, and contrast gate."""
    svg_path = Path(path)
    proj_root = project_root_of(svg_path)
    frame = frame or project_frame(proj_root)

    if parsed_tree is not None and raw_content is not None:
        content, root = raw_content, parsed_tree
    else:
        content, root, xml_err = _parse_raw_svg(svg_path)
        if xml_err is not None:
            return _invalid_xml_report(svg_path, page_mode, xml_err[0], detail=xml_err[1])

    if tokens_css is None and svg_path.parent.name == "layouts":
        sibling_tokens = svg_path.parent.parent / "tokens.css"
        if sibling_tokens.is_file():
            tokens_css = sibling_tokens.read_text(encoding="utf-8")
        else:
            themes_sibling = svg_path.parent.parent / "themes"
            default_theme_tokens = themes_sibling / "editorial-wireframe" / "tokens.css"
            if default_theme_tokens.is_file():
                tokens_css = default_theme_tokens.read_text(encoding="utf-8")
            elif themes_sibling.is_dir():
                first_tokens = next(sorted(themes_sibling.glob("*/tokens.css")), None)
                if first_tokens is not None and first_tokens.is_file():
                    tokens_css = first_tokens.read_text(encoding="utf-8")

    issues = []

    def emit(severity, code, message, target=None, detail=None, hint=None):
        issues.append(_issue(severity, code, message, target=target, detail=detail, hint=hint))

    parent_map, exempt_nodes = _check_structure_and_css(root, content, frame, emit, tokens_css=tokens_css)

    confinement_root = _confinement_root_of(svg_path, proj_root)
    image_nodes = _check_images(root, svg_path, parent_map, emit, confinement_root=confinement_root)
    text_nodes = [
        n for n in root.iter()
        if _local_tag(n) == "text" and not _is_hidden_node(n, parent_map)
    ]
    _check_text_attributes(text_nodes, parent_map, exempt_nodes, emit)

    visible_rects = [
        n for n in root.iter()
        if _local_tag(n) == "rect" and not _is_hidden_node(n, parent_map)
    ]

    if not quick_mode:
        _check_contrast(root, text_nodes, parent_map, frame, emit)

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


def _safe_audit_copy(root, page_input, svg_path, validation, human_text_ledger=None, *, tree=None):
    if any(i["code"] == "INVALID_XML" for i in validation.get("issues", [])):
        return {
            "status": "unchecked",
            "page_key": (page_input or {}).get("page_key", Path(svg_path).stem),
            "issues": [],
            "added_text": [],
            "missing_text": [],
            "exempt_text": [],
        }
    return audit_copy(root, page_input, svg_path, human_text_ledger=human_text_ledger, tree=tree)


def _validate_and_audit_page(root, page_input, svg_path, page_mode, canvas, human_text_ledger=None):
    """Parse raw SVG once, audit copy on the pre-inlining tree, then run structural/contrast validation."""
    content, raw_tree, xml_err = _parse_raw_svg(svg_path)
    if xml_err is not None:
        validation = _invalid_xml_report(svg_path, page_mode, xml_err[0], detail=xml_err[1])
        copy_res = _safe_audit_copy(root, page_input, svg_path, validation, human_text_ledger=human_text_ledger)
        return validation, copy_res
    copy_res = _safe_audit_copy(
        root,
        page_input,
        svg_path,
        {"issues": []},
        human_text_ledger=human_text_ledger,
        tree=raw_tree,
    )
    validation = validate_file(
        svg_path,
        page_mode=page_mode,
        frame=canvas,
        parsed_tree=raw_tree,
        raw_content=content,
    )
    return validation, copy_res


def _check_pages_lint_only(root, head, selected, order, content_pages, canvas, task_id):
    page_records = {}
    preview_pages_dir = root / PREVIEW_PAGES_REL
    for key in selected:
        page_rec = page_value(root, head, key)
        svg_path = lint_working_guard(root, head, key, task_id=task_id)
        page_input = content_pages.get(key) or head["pages"][key].get("input") or {}
        page_mode = page_input.get("mode") or DEFAULT_MODE
        validation, copy_res = _validate_and_audit_page(
            root,
            page_input,
            svg_path,
            page_mode,
            canvas,
            human_text_ledger=page_rec.get("human_text_ledger"),
        )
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
        png_sha = sha256_file(png_path, missing_ok=True) or None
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
            copy_res = _safe_audit_copy(root, page_input, svg_path, validation, human_text_ledger=page_rec.get("human_text_ledger"))
        else:
            validation, copy_res = _validate_and_audit_page(
                root,
                page_input,
                svg_path,
                page_mode,
                canvas,
                human_text_ledger=page_rec.get("human_text_ledger"),
            )
            render_queue.append((key, svg_path, png_path, revision, page_mode, validation, cache_file))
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
            png_sha = sha256_file(png_path)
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
    parser.add_argument("--page-mode", default=DEFAULT_MODE, choices=sorted(_PAGE_MODES))
    parser.add_argument("--width", type=int)
    parser.add_argument("--height", type=int)
    parser.add_argument("--tokens", help="Optional Surface Grammar tokens.css file")
    args = parser.parse_args(argv)
    if (args.width is None) != (args.height is None):
        parser.error("--width and --height must be supplied together")
    frame = Canvas(args.width, args.height) if args.width is not None else None
    tokens_css = Path(args.tokens).read_text(encoding="utf-8") if args.tokens else None
    reports = [validate_file(f, page_mode=args.page_mode, frame=frame, tokens_css=tokens_css) for f in args.files]
    total_errors = sum(r["summary"]["errors"] for r in reports)
    print(json.dumps({"ok": total_errors == 0, "reports": reports}, ensure_ascii=False, indent=2))
    return 1 if total_errors else 0


if __name__ == "__main__":
    sys.exit(main())
