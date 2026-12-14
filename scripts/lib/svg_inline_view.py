"""Shared inline SVG view preparation for workbench HTML and Store `get`."""
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from lib.canvas_frame import FRAME_H_INT, FRAME_W_INT  # noqa: E402
from lib.common import sha256_file  # noqa: E402
from lib.svg_style_inline import expand_for_inline  # noqa: E402

XLINK_HREF = '{http://www.w3.org/1999/xlink}href'
SVG_NS = 'http://www.w3.org/2000/svg'
_URL_REF_RE = re.compile(r"""url\(\s*(['"]?)#([^)'"\s]+)\1\s*\)""", re.I)
ET.register_namespace('', SVG_NS)
ET.register_namespace('xlink', 'http://www.w3.org/1999/xlink')


def _local_path(root_dir, target):
    root = Path(root_dir).resolve()
    result = Path(target).resolve()
    if result == root or root not in result.parents:
        raise ValueError(f'Path is outside project: {target}')
    return result


def inline_svg_document(
    raw_svg,
    svg_path,
    root_dir,
    *,
    id_prefix,
    image_mode='project_rel',
    fallback_size=(FRAME_W_INT, FRAME_H_INT),
    page_key=None,
    set_review_attrs=True,
    set_explicit_size=False,
):
    """Expand `<style>`/`:root` vars, strip `<style>`, isolate IDs, and resolve image refs safely."""
    if not (raw_svg or '').strip():
        return ''
    svg_path = Path(svg_path)
    root_resolved = Path(root_dir).resolve()
    svg_root = ET.fromstring(raw_svg)
    expand_for_inline(svg_root, raw_svg_text=raw_svg)

    id_map = {}

    def walk_assign(node):
        tag = node.tag.split('}')[-1]
        if set_review_attrs:
            identity = node.get('data-workbench-id')
            if identity:
                node.set('data-review-id', identity)
            else:
                node.attrib.pop('data-review-id', None)
        orig_id = node.get('id')
        if orig_id:
            new_id = id_prefix + orig_id
            id_map[orig_id] = new_id
            if set_review_attrs:
                node.set('data-orig-id', orig_id)
            node.set('id', new_id)
        if tag == 'image':
            if image_mode == 'project_rel':
                href = node.get('href') or node.get(XLINK_HREF) or ''
                if href and not href.startswith(('data:', 'http:', 'https:', '#')):
                    img_file = _local_path(root_resolved, str((svg_path.parent / href).resolve()))
                    try:
                        if img_file.is_file():
                            rel = img_file.relative_to(root_resolved).as_posix()
                            ver = sha256_file(img_file)[:12]
                            node.set('data-project-rel', rel)
                            node.set('data-project-ver', ver)
                    except OSError:
                        pass
            elif image_mode == 'file_uri':
                for attr in ('href', XLINK_HREF):
                    href = (node.get(attr) or '').strip()
                    if href and not href.startswith(('data:', 'http:', 'https:', '#')):
                        img_file = _local_path(root_resolved, str((svg_path.parent / href).resolve()))
                        node.set(attr, img_file.as_uri())
            else:
                raise ValueError(f'Unsupported image_mode: {image_mode!r}')
        for child in node:
            walk_assign(child)

    walk_assign(svg_root)

    if id_map:
        for node in svg_root.iter():
            for attr, val in list(node.attrib.items()):
                if not isinstance(val, str):
                    continue
                if 'url(' in val.lower():
                    node.set(
                        attr,
                        _URL_REF_RE.sub(
                            lambda m: f'url(#{id_map[m.group(2)]})' if m.group(2) in id_map else m.group(0),
                            val,
                        ),
                    )
                elif attr in ('href', XLINK_HREF) and val.startswith('#'):
                    ref_id = val[1:]
                    if ref_id in id_map:
                        node.set(attr, '#' + id_map[ref_id])

    if page_key is not None:
        svg_root.set('data-review-page', page_key)
    fw, fh = fallback_size
    if not svg_root.get('viewBox'):
        w = svg_root.get('width') or str(fw)
        h = svg_root.get('height') or str(fh)
        svg_root.set('viewBox', f'0 0 {w} {h}')
    if set_explicit_size:
        svg_root.set('width', str(fw))
        svg_root.set('height', str(fh))
    return ET.tostring(svg_root, encoding='unicode')


def prepare_inline_svg(root, key, page_record):
    """Expand `<style>`/`:root` vars, strip `<style>`, isolate IDs, and stamp project asset refs."""
    raw_svg = page_record.get('svg') or ''
    if not raw_svg.strip():
        return ''
    svg_path = Path(page_record.get('svg_path') or Path(root) / 'slides' / f'{key}.svg')
    try:
        return inline_svg_document(
            raw_svg,
            svg_path,
            root,
            id_prefix=f'rvsvg_{key}_',
            image_mode='project_rel',
            fallback_size=(FRAME_W_INT, FRAME_H_INT),
            page_key=key,
            set_review_attrs=True,
            set_explicit_size=False,
        )
    except ET.ParseError:
        return ''
    except ValueError as exc:
        raise ValueError(f'{key}: {exc}') from exc
