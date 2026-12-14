"""Native DrawingML SVG -> PPTX converter with ghost filtering and slot PNG fallback."""
from dataclasses import dataclass, field
import io
import json
import math
import os
from pathlib import Path
import re
import tempfile
from typing import Optional
from urllib.parse import unquote, urlparse
import xml.etree.ElementTree as ET

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.oxml.ns import qn
from pptx.parts.image import Image as PptxImage
from pptx.util import Emu, Inches, Pt

from lib.canvas_frame import Canvas, FRAME_H_INT, FRAME_W_INT
from lib.common import decode_data_uri
from lib.css_color import parse_css_color
from lib.svg_geometry import (
    _parse_path_to_points,
    compose_axis_aligned,
    parse_axis_aligned_transform,
)
from lib.svg_inline_view import inline_svg_document
from lib.svg_style_inline import css_declarations, inline_svg_styles_and_vars
from template_ops import GENERIC_FONT_FAMILIES

DEFAULT_SLIDE_W_IN = 13.333
MAX_SLIDE_IN = 55.0
MIN_STROKE_PT = 0.5
DEFAULT_FONT_FAMILY = "PingFang SC"

_NUM_CLEAN_RE = re.compile(r"[-+]?(?:\d*\.)?\d+(?:[eE][-+]?\d+)?")
_URL_REF_RE = re.compile(r"url\(\s*['\"]?#(.+?)['\"]?\s*\)")
_NON_AXIS_TRANSFORMS = ("rotate(", "skew(", "skewx(", "skewy(", "matrix(")
_COMPLEX_SLOT_TAGS = frozenset({"foreignobject", "use", "mask", "pattern", "filter", "marker"})
_COMPLEX_SLOT_ATTRS = frozenset({"filter", "mask", "marker-start", "marker-mid", "marker-end", "marker"})


def _local_tag(node):
    return node.tag.split("}")[-1] if "}" in node.tag else node.tag


def _parse_svg_num(val, default=0.0):
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return float(val)
    match = _NUM_CLEAN_RE.search(str(val).strip())
    return float(match.group(0)) if match else default


def _parse_spacing_px(spacing_val, font_size_svg=20.0):
    if not spacing_val:
        return 0.0
    text = str(spacing_val).strip().lower()
    if not text or text == "normal":
        return 0.0
    try:
        if text.endswith("em"):
            return float(text[:-2].strip()) * float(font_size_svg)
        if text.endswith("%"):
            return (float(text[:-1].strip()) / 100.0) * float(font_size_svg)
        return _parse_svg_num(text, 0.0)
    except ValueError:
        return 0.0


def parse_svg_canvas_size(svg_path):
    """Infer Canvas dimensions from an SVG root viewBox or width/height."""
    try:
        root = ET.parse(svg_path).getroot()
        vb = root.attrib.get("viewBox") or root.attrib.get("viewbox")
        if vb:
            parts = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
            if len(parts) == 4 and parts[2] > 0 and parts[3] > 0:
                return Canvas(int(round(parts[2])), int(round(parts[3])))
        w = _parse_svg_num(root.attrib.get("width"), 0.0)
        h = _parse_svg_num(root.attrib.get("height"), 0.0)
        if w > 0 and h > 0:
            return Canvas(int(round(w)), int(round(h)))
    except Exception:
        pass
    return Canvas(FRAME_W_INT, FRAME_H_INT)


def _slide_dimensions_in(canvas):
    slide_w = DEFAULT_SLIDE_W_IN
    slide_h = slide_w * (canvas.height / canvas.width)
    if slide_h > MAX_SLIDE_IN:
        ratio = MAX_SLIDE_IN / slide_h
        slide_w *= ratio
        slide_h = MAX_SLIDE_IN
    return slide_w, slide_h


def _parse_stop_offset(offset_str):
    if not offset_str:
        return 0
    s = str(offset_str).strip()
    try:
        pct = float(s[:-1].strip()) / 100.0 if s.endswith("%") else float(s)
        return max(0, min(100000, int(round(pct * 100000))))
    except ValueError:
        return 0


def _collect_defs(root):
    """Collect clipPath radii/geometry, gradients, and pattern IDs from <defs>."""
    clip_rx_map = {}
    complex_clips = set()
    grad_defs = {}
    pattern_ids = set()

    for node in root.iter():
        tag = _local_tag(node)
        nid = (node.attrib.get("id") or "").strip()
        if tag == "clipPath" and nid:
            children = list(node)
            if len(children) != 1 or _local_tag(children[0]) not in ("rect", "path"):
                complex_clips.add(nid)
            elif _local_tag(children[0]) == "path":
                # Non-chart arbitrary path clipPaths exceed DrawingML clipping; Vega chart bar corner clips stay native.
                complex_clips.add(nid)
            for child in children:
                if _local_tag(child) == "rect" and child.attrib.get("rx"):
                    clip_rx_map[nid] = child.attrib["rx"]
        elif tag == "pattern" and nid:
            pattern_ids.add(nid)
        elif tag in ("linearGradient", "radialGradient") and nid:
            x1 = _parse_stop_offset(node.attrib.get("x1", "0%")) / 100000.0
            y1 = _parse_stop_offset(node.attrib.get("y1", "0%")) / 100000.0
            x2 = _parse_stop_offset(node.attrib.get("x2", "100%")) / 100000.0
            y2 = _parse_stop_offset(node.attrib.get("y2", "0%")) / 100000.0
            dx, dy = x2 - x1, y2 - y1
            angle_deg = math.degrees(math.atan2(dy, dx)) % 360.0 if (abs(dx) > 1e-6 or abs(dy) > 1e-6) else 0.0
            stops = []
            for child in node:
                if _local_tag(child) != "stop":
                    continue
                inline_st = css_declarations(child.attrib.get("style"))
                color = child.attrib.get("stop-color") or inline_st.get("stop-color", "")
                op_str = child.attrib.get("stop-opacity") or inline_st.get("stop-opacity", "1")
                pos = _parse_stop_offset(child.attrib.get("offset", "0%"))
                try:
                    stop_op = max(0.0, min(1.0, float(op_str)))
                except ValueError:
                    stop_op = 1.0
                if color:
                    stops.append({"pos": pos, "color": color, "opacity": stop_op})
            if stops:
                grad_defs[nid] = {
                    "type": "linear" if tag == "linearGradient" else "radial",
                    "angle": angle_deg,
                    "stops": stops,
                    "has_focal_or_tf": bool(
                        node.attrib.get("fx") or node.attrib.get("fy") or node.attrib.get("gradientTransform")
                    ),
                }

    grad_map = {gid: info["stops"][0]["color"] for gid, info in grad_defs.items() if info.get("stops")}
    return {
        "clip_rx_map": clip_rx_map,
        "complex_clips": complex_clips,
        "grad_defs": grad_defs,
        "grad_map": grad_map,
        "pattern_ids": pattern_ids,
    }


def _is_hidden(node):
    if (node.attrib.get("display") or "").strip().lower() == "none":
        return True
    if (node.attrib.get("visibility") or "").strip().lower() in ("hidden", "collapse"):
        return True
    return False


def _subtree_exceeds_drawingml(g_node, defs_info):
    """Detect SVG features inside a <g data-slot-id> that exceed native DrawingML fidelity."""
    for node in g_node.iter():
        if _is_hidden(node):
            continue
        tag = _local_tag(node).lower()
        if tag in _COMPLEX_SLOT_TAGS:
            return True
        if any(k.split("}")[-1].lower() in _COMPLEX_SLOT_ATTRS for k in node.attrib):
            return True
        style_str = (node.attrib.get("style") or "").lower()
        if "mix-blend-mode" in style_str:
            return True
        tf = (node.attrib.get("transform") or "").lower()
        if any(name in tf for name in _NON_AXIS_TRANSFORMS):
            return True
        clip_attr = node.attrib.get("clip-path") or ""
        m_clip = _URL_REF_RE.search(clip_attr)
        if m_clip and m_clip.group(1) in defs_info["complex_clips"]:
            return True
        for attr in ("fill", "stroke"):
            val = node.attrib.get(attr) or ""
            m_url = _URL_REF_RE.search(val)
            if m_url:
                ref = m_url.group(1)
                if ref in defs_info["pattern_ids"]:
                    return True
                ginfo = defs_info["grad_defs"].get(ref)
                if ginfo and ginfo["type"] == "radial" and ginfo["has_focal_or_tf"]:
                    return True
    return False


def _slot_needs_image_fallback(node, defs_info):
    export_mode = (node.attrib.get("data-slot-export") or "").strip().lower()
    if export_mode == "image":
        return True
    if export_mode == "native":
        return False
    if node.attrib.get("data-slot-id") is not None:
        return _subtree_exceeds_drawingml(node, defs_info)
    return False


def _is_ghost_subpath(pts, stroke_val):
    """Return True when a subpath has zero length/point-collapse or zero-area without stroke."""
    if len(pts) < 2:
        return True
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    dx = max(xs) - min(xs)
    dy = max(ys) - min(ys)
    if dx < 1e-6 and dy < 1e-6:
        return True
    has_stroke = bool(stroke_val and stroke_val != "none")
    if (dx < 1e-6 or dy < 1e-6) and not has_stroke:
        return True
    return False


def _max_stroke_pad(node):
    max_sw = 2.0
    for item in node.iter():
        sw = _parse_svg_num(item.attrib.get("stroke-width"), 0.0)
        if sw > max_sw:
            max_sw = sw
    return max(4.0, math.ceil(max_sw / 2.0) + 2.0)


def _render_slot_fallbacks(page_jobs):
    """Batch-render fallback <g> slots into transparent high-res PNG crops via Playwright Chromium."""
    if not page_jobs:
        return {}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is required for slot image fallback rendering (install playwright + chromium)."
        ) from exc

    results = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            for job in page_jobs:
                w, h = job["canvas"].width, job["canvas"].height
                context = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2)
                try:
                    page = context.new_page()
                    page.goto(job["html_path"].resolve().as_uri(), wait_until="load")
                    page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
                    page.wait_for_timeout(100)
                    for target_id, info in job["slots"].items():
                        page.evaluate(
                            """(tid) => {
                                const svg = document.querySelector('svg');
                                if (svg) svg.style.visibility = 'hidden';
                                document.querySelectorAll('[data-export-slot-target]').forEach(el => {
                                    el.style.visibility = (el.getAttribute('data-export-slot-target') === tid) ? 'visible' : 'hidden';
                                });
                            }""",
                            target_id,
                        )
                        rect = page.evaluate(
                            """(tid) => {
                                const el = document.querySelector(`[data-export-slot-target="${tid}"]`);
                                if (!el) return null;
                                const r = el.getBoundingClientRect();
                                return { x: r.left, y: r.top, width: r.width, height: r.height };
                            }""",
                            target_id,
                        )
                        if not rect or rect["width"] <= 0.5 or rect["height"] <= 0.5:
                            continue
                        pad = info["pad"]
                        bx = max(0.0, math.floor(rect["x"] - pad))
                        by = max(0.0, math.floor(rect["y"] - pad))
                        bx2 = min(float(w), math.ceil(rect["x"] + rect["width"] + pad))
                        by2 = min(float(h), math.ceil(rect["y"] + rect["height"] + pad))
                        bw = max(0.0, bx2 - bx)
                        bh = max(0.0, by2 - by)
                        if bw <= 0.5 or bh <= 0.5:
                            continue
                        out_png = info["png_path"]
                        page.screenshot(
                            path=str(out_png),
                            clip={"x": bx, "y": by, "width": bw, "height": bh},
                            omit_background=True,
                        )
                        results[(job["page_idx"], target_id)] = {
                            "png_path": out_png,
                            "box": (bx, by, bw, bh),
                            "slot_id": info["slot_id"],
                        }
                finally:
                    context.close()
        finally:
            browser.close()
    return results


@dataclass
class _SlideContext:
    svg_dir: Path
    canvas: Canvas
    scale: float
    font_scale: float
    defs_info: dict
    slot_images: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    image_fallback_slots: list = field(default_factory=list)
    strict_missing_images: bool = True
    tmp_dir: Optional[Path] = None

    def to_in(self, px):
        return float(px) * self.scale


def _parse_color_alpha(color_val, grad_map, _seen=None):
    if not color_val:
        return None, 1.0
    c = str(color_val).strip()
    if not c or c.lower() == "none":
        return None, 1.0
    if c.lower().startswith("url("):
        m = _URL_REF_RE.match(c)
        if m:
            gid = m.group(1)
            seen = _seen or set()
            if gid not in seen:
                fb = grad_map.get(gid)
                if fb:
                    return _parse_color_alpha(fb, grad_map, seen | {gid})
        return None, 1.0
    parsed = parse_css_color(c)
    if parsed is None:
        return None, 1.0
    r, g, b, a = parsed
    return RGBColor(r, g, b), a


def _find_spPr(shape):
    sp = shape._element
    spPr = sp.find(qn("p:spPr"))
    if spPr is None:
        for child in sp:
            if child.tag.endswith(("spPr", "cxnSpPr")):
                return child
    return spPr


def _remove_shadow(shape):
    spPr = _find_spPr(shape)
    if spPr is not None:
        for eff in spPr.findall(qn("a:effectLst")):
            spPr.remove(eff)
        etree.SubElement(spPr, qn("a:effectLst"))


def _set_solid_alpha(clr, alpha_val):
    if clr is None or alpha_val is None or alpha_val >= 1.0:
        return
    for old_a in clr.findall(qn("a:alpha")):
        clr.remove(old_a)
    alpha_el = etree.SubElement(clr, qn("a:alpha"))
    alpha_el.set("val", str(int(round(max(0.0, min(1.0, float(alpha_val))) * 100000))))


def _clear_fills(container):
    for child in list(container):
        if "Fill" in _local_tag(child):
            container.remove(child)


def _apply_native_gradient(shape, gid, ctx, base_alpha):
    ginfo = ctx.defs_info["grad_defs"].get(gid)
    if not ginfo or len(ginfo.get("stops", [])) < 2:
        return False
    valid_stops = []
    for st in ginfo["stops"]:
        rgb, c_alpha = _parse_color_alpha(st["color"], ctx.defs_info["grad_map"])
        if rgb is not None:
            valid_stops.append((st["pos"], f"{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}", st["opacity"] * c_alpha * base_alpha))
    if len(valid_stops) < 2:
        return False

    shape.fill.solid()
    spPr = _find_spPr(shape)
    if spPr is None:
        return False
    old_sf = spPr.find(qn("a:solidFill"))
    if old_sf is None:
        return False

    grad_fill = etree.Element(qn("a:gradFill"))
    grad_fill.set("flip", "none")
    grad_fill.set("rotWithShape", "1")
    gs_lst = etree.SubElement(grad_fill, qn("a:gsLst"))
    for pos, hex_val, stop_alpha in valid_stops:
        gs = etree.SubElement(gs_lst, qn("a:gs"))
        gs.set("pos", str(pos))
        clr = etree.SubElement(gs, qn("a:srgbClr"))
        clr.set("val", hex_val)
        _set_solid_alpha(clr, stop_alpha)

    if ginfo.get("type") == "linear":
        lin = etree.SubElement(grad_fill, qn("a:lin"))
        lin.set("ang", str(int(round((ginfo.get("angle", 0.0) % 360.0) * 60000))))
        lin.set("scaled", "1")
    else:
        path_el = etree.SubElement(grad_fill, qn("a:path"))
        path_el.set("path", "circle")
    spPr.replace(old_sf, grad_fill)
    return True


def _apply_fill_stroke(shape, node, ctx, inherited, parent_opacity):
    fill_val = node.attrib.get("fill") or inherited.get("fill")
    stroke_val = node.attrib.get("stroke") or inherited.get("stroke")
    stroke_width = node.attrib.get("stroke-width") or inherited.get("stroke-width") or "1"
    stroke_dasharray = node.attrib.get("stroke-dasharray") or inherited.get("stroke-dasharray")
    opacity_val = node.attrib.get("opacity") or inherited.get("opacity")
    fill_opacity_val = node.attrib.get("fill-opacity") or inherited.get("fill-opacity")
    stroke_opacity_val = node.attrib.get("stroke-opacity") or inherited.get("stroke-opacity")

    elem_opacity = float(parent_opacity)
    if opacity_val is not None:
        elem_opacity *= _parse_svg_num(opacity_val, 1.0)

    if hasattr(shape, "fill"):
        if fill_val and fill_val != "none":
            final_alpha = elem_opacity * (_parse_svg_num(fill_opacity_val, 1.0) if fill_opacity_val is not None else 1.0)
            m_grad = _URL_REF_RE.match(str(fill_val).strip())
            if not (m_grad and _apply_native_gradient(shape, m_grad.group(1), ctx, final_alpha)):
                rgb, rgba_alpha = _parse_color_alpha(fill_val, ctx.defs_info["grad_map"])
                final_alpha *= rgba_alpha
                if rgb and final_alpha > 0.0:
                    shape.fill.solid()
                    shape.fill.fore_color.rgb = rgb
                    spPr = _find_spPr(shape)
                    if final_alpha < 1.0 and spPr is not None:
                        sf = spPr.find(qn("a:solidFill"))
                        if sf is not None:
                            _set_solid_alpha(sf.find(qn("a:srgbClr")), final_alpha)
                else:
                    spPr = _find_spPr(shape)
                    if spPr is not None:
                        _clear_fills(spPr)
                        etree.SubElement(spPr, qn("a:noFill"))
        else:
            spPr = _find_spPr(shape)
            if spPr is not None:
                _clear_fills(spPr)
                etree.SubElement(spPr, qn("a:noFill"))

    if hasattr(shape, "line"):
        if stroke_val and stroke_val != "none":
            rgb, stroke_rgba_alpha = _parse_color_alpha(stroke_val, ctx.defs_info["grad_map"])
            so = elem_opacity * stroke_rgba_alpha
            if stroke_opacity_val is not None:
                so *= _parse_svg_num(stroke_opacity_val, 1.0)
            if rgb and so > 0.0:
                shape.line.color.rgb = rgb
                sw = _parse_svg_num(stroke_width, 1.0)
                line_pt = sw * ctx.font_scale
                shape.line.width = Pt(line_pt)
                if line_pt < MIN_STROKE_PT - 1e-4:
                    ctx.warnings.append(f"stroke-width {sw:g} converts to {line_pt:.2f}pt (< {MIN_STROKE_PT}pt)")
                if stroke_dasharray and stroke_dasharray != "none":
                    parts = [_parse_svg_num(p, 0.0) for p in re.split(r"[\s,]+", str(stroke_dasharray).strip()) if p]
                    shape.line.dash_style = MSO_LINE.ROUND_DOT if (parts and parts[0] <= sw * 1.5) else MSO_LINE.DASH
                if so < 1.0:
                    ln_el = shape._element.find(".//" + qn("a:ln"))
                    if ln_el is not None:
                        sf = ln_el.find(qn("a:solidFill"))
                        if sf is not None:
                            _set_solid_alpha(sf.find(qn("a:srgbClr")), so)
            else:
                spPr = _find_spPr(shape)
                if spPr is not None:
                    ln_el = spPr.find(qn("a:ln"))
                    if ln_el is None:
                        ln_el = etree.SubElement(spPr, qn("a:ln"))
                    else:
                        _clear_fills(ln_el)
                    etree.SubElement(ln_el, qn("a:noFill"))
        else:
            spPr = _find_spPr(shape)
            if spPr is not None:
                ln_el = spPr.find(qn("a:ln"))
                if ln_el is None:
                    ln_el = etree.SubElement(spPr, qn("a:ln"))
                else:
                    _clear_fills(ln_el)
                etree.SubElement(ln_el, qn("a:noFill"))

    _remove_shadow(shape)


_PPTX_NATIVE_MIME_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
    "image/tiff": ".tiff",
}


def _sniff_native_image_ext(data, mime_type=""):
    if mime_type in _PPTX_NATIVE_MIME_EXT:
        return _PPTX_NATIVE_MIME_EXT[mime_type]
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:2] == b"\xff\xd8":
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:2] == b"BM":
        return ".bmp"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return ".tiff"
    return None


def _materialize_data_uri_image(href, tmp_dir=None):
    """Decode a data: URI image to a temporary file readable by python-pptx (caller unlinks)."""
    mime_type, data = decode_data_uri(href)
    ext = _sniff_native_image_ext(data, mime_type)
    out_bytes = data
    if ext is None:
        try:
            from PIL import Image

            with Image.open(io.BytesIO(data)) as img:
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                out_bytes = buf.getvalue()
                ext = ".png"
        except Exception as exc:
            raise ValueError(f"unsupported or corrupt image data ({mime_type or 'unknown'}): {exc}") from exc

    fd, tmp_name = tempfile.mkstemp(prefix="pb-data-img-", suffix=ext, dir=str(tmp_dir) if tmp_dir else None)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(out_bytes)
        PptxImage.from_file(tmp_name)
        return tmp_name
    except Exception as exc:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise ValueError(f"unreadable data URI image ({mime_type or ext}): {exc}") from exc


def _resolve_image_path(href, svg_dir):
    if not href:
        return None
    href = href.strip()
    if href.startswith("data:"):
        return None
    if href.startswith("file:"):
        parsed = urlparse(href)
        path = unquote(parsed.path or "")
        if re.match(r"^/[A-Za-z]:", path):
            path = path[1:]
        return path.replace("/", os.sep)
    if os.path.isabs(href):
        return href
    return str((svg_dir / href).resolve())


def _add_fitted_picture(slide, image_path, x, y, w, h, preserve_aspect_ratio="xMidYMid meet"):
    preserve = (preserve_aspect_ratio or "xMidYMid meet").strip()
    mode = "slice" if "slice" in preserve else "meet"
    image = PptxImage.from_file(image_path)
    img_w, img_h = image.size
    if not img_w or not img_h:
        return slide.shapes.add_picture(image_path, Inches(x), Inches(y), width=Inches(w))
    img_ratio = img_w / img_h
    box_ratio = w / h
    token = preserve.split()[0]
    anchor_x = 0.0 if "xMin" in token else (1.0 if "xMax" in token else 0.5)
    anchor_y = 0.0 if "YMin" in token else (1.0 if "YMax" in token else 0.5)

    if mode == "meet":
        if img_ratio >= box_ratio:
            fw, fh = w, w / img_ratio
        else:
            fh, fw = h, h * img_ratio
        fx = x + (w - fw) * anchor_x
        fy = y + (h - fh) * anchor_y
        return slide.shapes.add_picture(image_path, Inches(fx), Inches(fy), width=Inches(fw), height=Inches(fh))

    pic = slide.shapes.add_picture(image_path, Inches(x), Inches(y), width=Inches(w), height=Inches(h))
    if img_ratio > box_ratio:
        crop = 1.0 - box_ratio / img_ratio
        pic.crop_left = crop * anchor_x
        pic.crop_right = crop * (1.0 - anchor_x)
    elif img_ratio < box_ratio:
        crop = 1.0 - img_ratio / box_ratio
        pic.crop_top = crop * anchor_y
        pic.crop_bottom = crop * (1.0 - anchor_y)
    return pic


def _estimate_text_width_in(text, font_size_pt):
    if not text:
        return 0.0
    width_pt = sum(font_size_pt if ord(ch) > 0x2E7F else font_size_pt * 0.58 for ch in text)
    return width_pt / 72.0


def _set_run_font_family(run, family, ctx):
    first = str(family).split(",")[0].strip().strip("'\"")
    if not first:
        ctx.errors.append("<text> has empty font-family")
        return
    if first.lower() in GENERIC_FONT_FAMILIES:
        ctx.errors.append(f"Generic font-family {first!r} cannot be first; use a concrete font name")
        return
    run.font.name = first
    rPr = run._r.get_or_add_rPr()
    ea = rPr.find(qn("a:ea"))
    if ea is None:
        ea = etree.SubElement(rPr, qn("a:ea"))
    ea.set("typeface", first)


def _add_text_element(slide, node, transform, ctx, inherited, parent_opacity):
    ox, oy, sx, sy = transform
    node_tf = node.attrib.get("transform", "")
    if node_tf:
        ox, oy, sx, sy = compose_axis_aligned((ox, oy, sx, sy), parse_axis_aligned_transform(node_tf))
    scale_factor = min(sx, sy)

    x_svg = ox + _parse_svg_num(node.attrib.get("x", 0)) * sx
    y_svg = oy + _parse_svg_num(node.attrib.get("y", 0)) * sy
    base_fs_unscaled = _parse_svg_num(node.attrib.get("font-size", inherited.get("font-size", "20")), 20.0)
    fs_svg = base_fs_unscaled * scale_factor
    fs_pt = fs_svg * ctx.font_scale

    anchor = (node.attrib.get("text-anchor") or inherited.get("text-anchor") or "start").strip()
    baseline = (
        node.attrib.get("dominant-baseline")
        or node.attrib.get("alignment-baseline")
        or inherited.get("dominant-baseline")
        or "alphabetic"
    ).strip().lower()

    fill_str = node.attrib.get("fill") or inherited.get("fill") or "#333333"
    base_fill, fill_rgba_alpha = _parse_color_alpha(fill_str, ctx.defs_info["grad_map"])
    text_opacity = float(parent_opacity) * fill_rgba_alpha
    if node.attrib.get("opacity") is not None:
        text_opacity *= _parse_svg_num(node.attrib.get("opacity"), 1.0)
    fill_op = node.attrib.get("fill-opacity") or inherited.get("fill-opacity")
    if fill_op is not None:
        text_opacity *= _parse_svg_num(fill_op, 1.0)
    text_opacity = max(0.0, min(1.0, text_opacity))

    font_weight = (node.attrib.get("font-weight") or inherited.get("font-weight") or "normal").strip()
    raw_fam = node.attrib.get("font-family") or inherited.get("font-family") or DEFAULT_FONT_FAMILY
    font_family = raw_fam.split(",")[0].strip().strip("'\"") or DEFAULT_FONT_FAMILY
    letter_spacing = node.attrib.get("letter-spacing") or inherited.get("letter-spacing")

    lines = [{"dy_px": 0.0, "runs": []}]
    if node.text and node.text.strip():
        lines[-1]["runs"].append({
            "text": node.text.strip() if not list(node) else node.text,
            "fs_svg": fs_svg,
            "weight": font_weight,
            "color": base_fill,
            "alpha": text_opacity,
            "family": font_family,
            "ls": letter_spacing,
            "dx_px": 0.0,
        })

    for child in node:
        if _local_tag(child) == "tspan" and not _is_hidden(child):
            c_fs_unscaled = _parse_svg_num(child.attrib.get("font-size"), base_fs_unscaled)
            c_fs_svg = c_fs_unscaled * scale_factor
            dy_attr = child.attrib.get("dy")
            dy_px = _parse_spacing_px(dy_attr, c_fs_unscaled) * sy if dy_attr else 0.0
            dx_attr = child.attrib.get("dx")
            dx_px = _parse_spacing_px(dx_attr, c_fs_unscaled) * sx if dx_attr else 0.0
            if abs(dy_px) > 1e-3:
                if lines[-1]["runs"]:
                    lines.append({"dy_px": dy_px, "runs": []})
                else:
                    y_svg += dy_px
            if child.text:
                c_fill_str = child.attrib.get("fill")
                c_color, c_rgba_a = _parse_color_alpha(c_fill_str, ctx.defs_info["grad_map"]) if c_fill_str else (base_fill, 1.0)
                c_alpha = text_opacity * c_rgba_a
                if child.attrib.get("opacity") is not None:
                    c_alpha *= _parse_svg_num(child.attrib.get("opacity"), 1.0)
                if child.attrib.get("fill-opacity") is not None:
                    c_alpha *= _parse_svg_num(child.attrib.get("fill-opacity"), 1.0)
                run_text = child.text
                if dx_px > 2.0 and lines[-1]["runs"]:
                    space_count = max(1, int(round(dx_px / max(c_fs_svg * 0.35, 4.0))))
                    run_text = (" " * space_count) + run_text
                lines[-1]["runs"].append({
                    "text": run_text,
                    "fs_svg": c_fs_svg,
                    "weight": (child.attrib.get("font-weight") or font_weight).strip(),
                    "color": c_color or base_fill,
                    "alpha": max(0.0, min(1.0, c_alpha)),
                    "family": child.attrib.get("font-family") or font_family,
                    "ls": child.attrib.get("letter-spacing") if child.attrib.get("letter-spacing") is not None else letter_spacing,
                    "dx_px": max(0.0, dx_px),
                })
        if child.tail and child.tail.strip():
            lines[-1]["runs"].append({
                "text": child.tail,
                "fs_svg": fs_svg,
                "weight": font_weight,
                "color": base_fill,
                "alpha": text_opacity,
                "family": font_family,
                "ls": letter_spacing,
                "dx_px": 0.0,
            })

    lines = [ln for ln in lines if ln["runs"] and "".join(r["text"] for r in ln["runs"]).strip()]
    if not lines:
        return

    line_widths_in = []
    line_heights_in = []
    for idx_ln, ln in enumerate(lines):
        w_in = 0.0
        max_fs_pt = fs_pt
        for r in ln["runs"]:
            r_pt = r["fs_svg"] * ctx.font_scale
            max_fs_pt = max(max_fs_pt, r_pt)
            r_ls_in = _parse_spacing_px(r["ls"], r["fs_svg"]) * len(r["text"]) * ctx.scale
            w_in += _estimate_text_width_in(r["text"], r_pt) * 1.20 + r_ls_in + ctx.to_in(r["dx_px"])
        line_widths_in.append(w_in)
        if idx_ln == 0:
            line_heights_in.append((max_fs_pt / 72.0) * 1.55)
        else:
            line_heights_in.append(ctx.to_in(max(ln["dy_px"], max_fs_pt / ctx.font_scale * 1.15)))

    text_w = max(max(line_widths_in) + 0.08, 0.5)
    text_h = max(sum(line_heights_in), (fs_pt / 72.0) * 1.6)
    x_in = ctx.to_in(x_svg)
    y_in = ctx.to_in(y_svg)

    first_pt = max((r["fs_svg"] * ctx.font_scale for r in lines[0]["runs"]), default=fs_pt)
    if baseline in ("central", "middle"):
        y_top = y_in - (first_pt / 72.0) * 0.54
    elif baseline in ("hanging", "text-before-edge", "top"):
        y_top = y_in - (first_pt / 72.0) * 0.10
    else:
        y_top = y_in - (first_pt / 72.0) * 0.85

    if anchor == "middle":
        tx, align = x_in - text_w / 2.0, PP_ALIGN.CENTER
    elif anchor == "end":
        tx, align = x_in - text_w, PP_ALIGN.RIGHT
    else:
        tx, align = x_in, PP_ALIGN.LEFT

    tb = slide.shapes.add_textbox(Inches(max(tx, 0.0)), Inches(max(y_top, 0.0)), Inches(text_w), Inches(text_h))
    tf = tb.text_frame
    tf.word_wrap = False
    tf.auto_size = None
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = Emu(0)

    prev_fs_svg = lines[0]["runs"][0]["fs_svg"]
    for idx_ln, ln in enumerate(lines):
        p = tf.paragraphs[0] if idx_ln == 0 else tf.add_paragraph()
        p.alignment = align
        if idx_ln > 0 and ln["dy_px"] > 0:
            extra_px = max(0.0, ln["dy_px"] - prev_fs_svg * 1.15)
            if extra_px > 0:
                p.space_before = Pt(extra_px * ctx.font_scale)
        for r in ln["runs"]:
            run = p.add_run()
            run.text = r["text"]
            run.font.size = Pt(r["fs_svg"] * ctx.font_scale)
            run.font.bold = r["weight"] in ("bold", "900", "800", "700", "600")
            _set_run_font_family(run, r["family"], ctx)
            if r["color"]:
                run.font.color.rgb = r["color"]
            ls_px = _parse_spacing_px(r["ls"], r["fs_svg"])
            if abs(ls_px) >= 1e-6:
                rPr = run._r.get_or_add_rPr()
                rPr.set("spc", str(int(round(ls_px * ctx.font_scale * 100))))
            if r["alpha"] < 1.0:
                rPr = run._r.find(qn("a:rPr"))
                if rPr is not None:
                    sf = rPr.find(qn("a:solidFill"))
                    if sf is not None:
                        _set_solid_alpha(sf.find(qn("a:srgbClr")), r["alpha"])
        prev_fs_svg = max((r["fs_svg"] for r in ln["runs"]), default=fs_svg)
    _remove_shadow(tb)


def _add_elements(slide, parent_node, transform, parent_opacity, inherited, ctx):
    min_inch = max(ctx.to_in(0.2), 0.0005)
    ox, oy, sx, sy = transform

    for node in parent_node:
        tag = _local_tag(node)
        if tag in ("defs", "style", "animate", "animateTransform", "animateMotion", "set", "metadata", "clipPath", "mask", "marker", "filter"):
            continue
        if _is_hidden(node):
            continue

        target_key = node.attrib.get("data-export-slot-target")
        if tag == "g" and target_key and target_key in ctx.slot_images:
            slot_info = ctx.slot_images[target_key]
            bx, by, bw, bh = slot_info["box"]
            pic = slide.shapes.add_picture(
                str(slot_info["png_path"]),
                Inches(ctx.to_in(bx)),
                Inches(ctx.to_in(by)),
                width=Inches(ctx.to_in(bw)),
                height=Inches(ctx.to_in(bh)),
            )
            _remove_shadow(pic)
            ctx.image_fallback_slots.append({
                "slot_id": slot_info["slot_id"],
                "box": {"x": bx, "y": by, "w": bw, "h": bh},
            })
            continue

        node_tf = node.attrib.get("transform", "")
        if tag == "g":
            local = parse_axis_aligned_transform(node_tf)
            g_opacity = _parse_svg_num(node.attrib.get("opacity", 1.0), 1.0)
            new_inherited = dict(inherited)
            for attr_name in (
                "fill", "font-size", "font-weight", "font-family", "letter-spacing",
                "dominant-baseline", "text-anchor", "stroke", "stroke-width",
                "stroke-dasharray", "fill-opacity", "stroke-opacity",
            ):
                if node.attrib.get(attr_name):
                    new_inherited[attr_name] = node.attrib[attr_name]
            next_tf = compose_axis_aligned((ox, oy, sx, sy), local)
            _add_elements(slide, node, next_tf, parent_opacity * g_opacity, new_inherited, ctx)
            continue

        if tag == "text":
            _add_text_element(slide, node, (ox, oy, sx, sy), ctx, inherited, parent_opacity)
            continue

        eff_ox, eff_oy, eff_sx, eff_sy = (
            compose_axis_aligned((ox, oy, sx, sy), parse_axis_aligned_transform(node_tf))
            if node_tf else (ox, oy, sx, sy)
        )

        if tag == "rect":
            raw_x = eff_ox + _parse_svg_num(node.attrib.get("x", 0)) * eff_sx
            raw_y = eff_oy + _parse_svg_num(node.attrib.get("y", 0)) * eff_sy
            raw_w = _parse_svg_num(node.attrib.get("width", 0)) * eff_sx
            raw_h = _parse_svg_num(node.attrib.get("height", 0)) * eff_sy
            if raw_w >= (ctx.canvas.width - 20) and raw_h >= (ctx.canvas.height - 20) and raw_x <= 10 and raw_y <= 10:
                fill_val = node.attrib.get("fill") or inherited.get("fill")
                rect_op = parent_opacity * _parse_svg_num(node.attrib.get("opacity", 1.0), 1.0) * _parse_svg_num(
                    node.attrib.get("fill-opacity", inherited.get("fill-opacity", 1.0)), 1.0
                )
                if fill_val and fill_val != "none" and rect_op >= 0.99 and not str(fill_val).strip().startswith("url("):
                    c, rgba_a = _parse_color_alpha(fill_val, ctx.defs_info["grad_map"])
                    if c and rgba_a >= 0.99:
                        fill = slide.background.fill
                        fill.solid()
                        fill.fore_color.rgb = c
                        continue
            x, y, w, h = ctx.to_in(raw_x), ctx.to_in(raw_y), ctx.to_in(raw_w), ctx.to_in(raw_h)
            if w < min_inch or h < min_inch:
                continue
            rx = node.attrib.get("rx") or node.attrib.get("ry")
            if not rx:
                cp = node.attrib.get("clip-path", "")
                m = _URL_REF_RE.match(cp)
                if m:
                    rx = ctx.defs_info["clip_rx_map"].get(m.group(1))
                elif "inset" in cp and "round" in cp:
                    nums = re.findall(r"[\d.]+", cp.split("round", 1)[1])
                    if nums:
                        rx = str(max(float(n) for n in nums))
            rx_num = _parse_svg_num(rx, 0.0) if rx else 0.0
            mso = MSO_SHAPE.ROUNDED_RECTANGLE if rx_num > 0 else MSO_SHAPE.RECTANGLE
            shape = slide.shapes.add_shape(mso, Inches(x), Inches(y), Inches(w), Inches(h))
            _apply_fill_stroke(shape, node, ctx, inherited, parent_opacity)
            if rx_num > 0:
                try:
                    shape.adjustments[0] = min(ctx.to_in(rx_num * min(eff_sx, eff_sy)) / min(w, h), 0.5)
                except Exception:
                    pass

        elif tag in ("circle", "ellipse"):
            cx = ctx.to_in(eff_ox + _parse_svg_num(node.attrib.get("cx", 0)) * eff_sx)
            cy = ctx.to_in(eff_oy + _parse_svg_num(node.attrib.get("cy", 0)) * eff_sy)
            if tag == "circle":
                r = _parse_svg_num(node.attrib.get("r", 0))
                rx, ry = ctx.to_in(r * eff_sx), ctx.to_in(r * eff_sy)
            else:
                rx = ctx.to_in(_parse_svg_num(node.attrib.get("rx", 0)) * eff_sx)
                ry = ctx.to_in(_parse_svg_num(node.attrib.get("ry", 0)) * eff_sy)
            if rx < min_inch or ry < min_inch:
                continue
            shape = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(cx - rx), Inches(cy - ry), Inches(rx * 2), Inches(ry * 2))
            _apply_fill_stroke(shape, node, ctx, inherited, parent_opacity)

        elif tag == "line":
            x1 = ctx.to_in(eff_ox + _parse_svg_num(node.attrib.get("x1", 0)) * eff_sx)
            y1 = ctx.to_in(eff_oy + _parse_svg_num(node.attrib.get("y1", 0)) * eff_sy)
            x2 = ctx.to_in(eff_ox + _parse_svg_num(node.attrib.get("x2", 0)) * eff_sx)
            y2 = ctx.to_in(eff_oy + _parse_svg_num(node.attrib.get("y2", 0)) * eff_sy)
            conn = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
            _apply_fill_stroke(conn, node, ctx, inherited, parent_opacity)

        elif tag in ("polygon", "polyline"):
            pts = (node.attrib.get("points") or "").replace(",", " ").split()
            coords = [
                (Inches(ctx.to_in(eff_ox + float(pts[i]) * eff_sx)), Inches(ctx.to_in(eff_oy + float(pts[i + 1]) * eff_sy)))
                for i in range(0, len(pts) - 1, 2)
            ]
            min_pts = 3 if tag == "polygon" else 2
            if len(coords) >= min_pts:
                builder = slide.shapes.build_freeform(coords[0][0], coords[0][1])
                builder.add_line_segments(coords[1:] + ([coords[0]] if tag == "polygon" else []))
                shape = builder.convert_to_shape()
                if tag == "polyline":
                    for close_el in shape._element.findall(".//" + qn("a:close")):
                        close_el.getparent().remove(close_el)
                _apply_fill_stroke(shape, node, ctx, inherited, parent_opacity)

        elif tag == "path":
            d = (node.attrib.get("d") or "").strip()
            if not d:
                continue
            subpaths = _parse_path_to_points(d, eff_ox, eff_oy, eff_sx, eff_sy)
            fill_val = node.attrib.get("fill") or inherited.get("fill")
            stroke_val = node.attrib.get("stroke") or inherited.get("stroke")
            keep_close = bool(re.search(r"[Zz]", d)) and bool(fill_val and fill_val != "none")
            for pts in subpaths:
                if _is_ghost_subpath(pts, stroke_val):
                    continue
                inch_pts = [(Inches(ctx.to_in(px)), Inches(ctx.to_in(py))) for px, py in pts]
                builder = slide.shapes.build_freeform(inch_pts[0][0], inch_pts[0][1])
                builder.add_line_segments(inch_pts[1:])
                shape = builder.convert_to_shape()
                if not keep_close:
                    for close_el in shape._element.findall(".//" + qn("a:close")):
                        close_el.getparent().remove(close_el)
                _apply_fill_stroke(shape, node, ctx, inherited, parent_opacity)

        elif tag == "image":
            raw_x = eff_ox + _parse_svg_num(node.attrib.get("x", 0)) * eff_sx
            raw_y = eff_oy + _parse_svg_num(node.attrib.get("y", 0)) * eff_sy
            raw_w = _parse_svg_num(node.attrib.get("width", 0)) * eff_sx
            raw_h = _parse_svg_num(node.attrib.get("height", 0)) * eff_sy
            if raw_w <= 0.2 or raw_h <= 0.2:
                continue
            href = node.attrib.get("href") or node.attrib.get("{http://www.w3.org/1999/xlink}href")
            preserve = node.attrib.get("preserveAspectRatio", "xMidYMid meet")
            if preserve.strip() == "none":
                ctx.errors.append(f"image requests preserveAspectRatio='none': {href[:80] if href else href}")
                continue
            temp_img_path = None
            try:
                if href and href.strip().lower().startswith("data:"):
                    try:
                        img_path = temp_img_path = _materialize_data_uri_image(href.strip(), tmp_dir=ctx.tmp_dir)
                    except ValueError as exc:
                        msg = f"invalid data URI image: {exc}"
                        if ctx.strict_missing_images:
                            ctx.errors.append(msg)
                        else:
                            ctx.warnings.append(msg)
                        continue
                else:
                    img_path = _resolve_image_path(href, ctx.svg_dir)
                    if not img_path or not os.path.isfile(img_path):
                        msg = f"image not found: {href}"
                        if ctx.strict_missing_images:
                            ctx.errors.append(msg)
                        else:
                            ctx.warnings.append(msg)
                        continue
                pic = _add_fitted_picture(
                    slide, img_path, ctx.to_in(raw_x), ctx.to_in(raw_y), ctx.to_in(raw_w), ctx.to_in(raw_h), preserve
                )
                _remove_shadow(pic)
            finally:
                if temp_img_path and os.path.exists(temp_img_path):
                    try:
                        os.unlink(temp_img_path)
                    except OSError:
                        pass


def convert_svgs_to_pptx(
    svg_paths,
    output_path,
    *,
    canvas=None,
    root_dir=None,
    notes_map=None,
    report_path=None,
    strict_missing_images=True,
):
    """Convert ordered SVG files to an editable PPTX with PNG slot fallback and JSON report."""
    paths = [Path(p).resolve() for p in svg_paths]
    if not paths:
        raise ValueError("At least one SVG file is required for PPTX conversion")

    active_canvas = canvas or parse_svg_canvas_size(paths[0])
    slide_w_in, slide_h_in = _slide_dimensions_in(active_canvas)
    scale = slide_w_in / active_canvas.width
    font_scale = scale * 72.0

    prs = Presentation()
    prs.slide_width = Inches(slide_w_in)
    prs.slide_height = Inches(slide_h_in)
    blank_layout = next(
        (ly for ly in prs.slide_layouts if ly.name in ("空白", "BLANK", "Blank")),
        prs.slide_layouts[min(6, len(prs.slide_layouts) - 1)],
    )

    prepared_pages = []
    with tempfile.TemporaryDirectory(prefix="pb-slot-fallback-") as tmpdir:
        tmp_path = Path(tmpdir)
        raster_jobs = []

        for page_idx, svg_path in enumerate(paths):
            raw_svg = svg_path.read_text(encoding="utf-8-sig")
            root = ET.fromstring(raw_svg)
            inline_svg_styles_and_vars(root, raw_svg_text=raw_svg)
            defs_info = _collect_defs(root)

            # Identify fallback <g> slots (excluding nested fallback inside another fallback)
            fallback_slots = {}
            slot_counter = 0

            def _tag_fallbacks(parent):
                nonlocal slot_counter
                for child in parent:
                    if _is_hidden(child):
                        continue
                    if _local_tag(child) == "g" and _slot_needs_image_fallback(child, defs_info):
                        slot_counter += 1
                        tkey = f"slot_{slot_counter}"
                        child.set("data-export-slot-target", tkey)
                        fallback_slots[tkey] = {
                            "slot_id": child.attrib.get("data-slot-id") or tkey,
                            "pad": _max_stroke_pad(child),
                            "png_path": tmp_path / f"p{page_idx}_{tkey}.png",
                        }
                    elif _local_tag(child) == "g":
                        _tag_fallbacks(child)

            _tag_fallbacks(root)

            if fallback_slots:
                inferred_root = root_dir or (
                    svg_path.parent.parent if (svg_path.parent.parent / "_internal").is_dir() else svg_path.parent
                )
                inlined_svg = inline_svg_document(
                    ET.tostring(root, encoding="unicode"),
                    svg_path,
                    inferred_root,
                    id_prefix=f"pb_slot_{page_idx}_",
                    image_mode="file_uri",
                    fallback_size=(active_canvas.width, active_canvas.height),
                    set_review_attrs=False,
                    set_explicit_size=True,
                )
                html_path = tmp_path / f"slot_p{page_idx}.html"
                html_path.write_text(
                    "<!doctype html><html><head><meta charset='utf-8'><style>"
                    "html, body { margin: 0; padding: 0; background: transparent; }"
                    f"svg {{ display: block; width: {active_canvas.width}px; height: {active_canvas.height}px; }}"
                    "</style></head><body>" + inlined_svg + "</body></html>",
                    encoding="utf-8",
                )
                raster_jobs.append({
                    "page_idx": page_idx,
                    "canvas": active_canvas,
                    "html_path": html_path,
                    "slots": fallback_slots,
                })

            prepared_pages.append((page_idx, svg_path, root, defs_info))

        rendered_slots = _render_slot_fallbacks(raster_jobs)

        all_errors = []
        all_warnings = []
        page_reports = []
        notes_lookup = notes_map or {}

        for page_idx, svg_path, root, defs_info in prepared_pages:
            slide = prs.slides.add_slide(blank_layout)
            slot_images = {
                tkey: info
                for (p_idx, tkey), info in rendered_slots.items()
                if p_idx == page_idx
            }
            ctx = _SlideContext(
                svg_dir=svg_path.parent,
                canvas=active_canvas,
                scale=scale,
                font_scale=font_scale,
                defs_info=defs_info,
                slot_images=slot_images,
                strict_missing_images=strict_missing_images,
                tmp_dir=tmp_path,
            )
            _add_elements(slide, root, (0.0, 0.0, 1.0, 1.0), 1.0, {}, ctx)

            notes_text = notes_lookup.get(svg_path.name, "")
            if notes_text:
                slide.notes_slide.notes_text_frame.text = notes_text

            all_errors.extend(ctx.errors)
            all_warnings.extend(ctx.warnings)
            page_reports.append({
                "file": str(svg_path),
                "status": "fail" if ctx.errors else "ok",
                "errors": ctx.errors,
                "warnings": ctx.warnings,
                "image_fallback_slots": ctx.image_fallback_slots,
            })

    report = {
        "output": str(output_path),
        "page_count": len(paths),
        "canvas": active_canvas.as_dict(),
        "status": "fail" if all_errors else "ok",
        "errors": all_errors,
        "warnings": all_warnings,
        "pages": page_reports,
    }
    if report_path:
        rp = Path(report_path)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if all_errors:
        raise ValueError("SVG to PPTX conversion failed: " + "; ".join(all_errors))

    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out_file))
    return report
