"""SVG 页内 `<style>` / `:root` 变量展开 —— 审阅工作台与 PPT 转换共用这一份实现。

同一个 SVG 文件有两个消费方：审阅工作台（内联进 HTML 预览）与 PPT 转换器。
两边曾经各写一套：转换器会把 `.class` 规则和 `var(--token)` 展开成字面属性，
工作台则直接拒绝任何 `<style>`。同一条文档承诺（`design_craft.md`）
于是在必经的审阅路径上失效。这里把展开逻辑收成唯一实现，两边都 import 它。

对外只有两个动作：
  · `inline_svg_styles_and_vars(root)` —— 把规则、`style=""`、`var(--…)` 落到元素属性上；
  · `strip_style_elements(root)` —— 展开之后把 `<style>` 节点摘掉，避免它跟着内联进宿主页面，
    把规则泄漏到别的页或宿主自身。
"""

import re
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
_ROOT_BLOCK_RE = re.compile(r":root\s*\{[^}]*\}", re.S)
_XML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_STYLE_ELEMENT_RE = re.compile(r"<style\b[^>]*>(.*?)</style>", re.S | re.I)
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_CSS_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_VAR_START_RE = re.compile(r"var\(\s*(--[A-Za-z0-9_-]+)\s*", re.S)


def css_declarations(text):
    declarations = {}
    for piece in str(text or "").split(";"):
        if ":" not in piece:
            continue
        prop, value = piece.split(":", 1)
        prop = prop.strip()
        if not prop.startswith("--"):
            prop = prop.lower()
        value = value.strip()
        if prop and value:
            declarations[prop] = value
    return declarations


_css_declarations = css_declarations


def _find_var_call(text, start=0):
    """Find the next balanced-parentheses var(--token[, fallback]) call from start."""
    search_from = start
    while search_from < len(text):
        match = _VAR_START_RE.search(text, search_from)
        if not match:
            return None
        call_start = match.start()
        token = match.group(1)
        pos = match.end()
        if pos >= len(text):
            return None
        if text[pos] == ")":
            return (call_start, pos + 1, token, None)
        if text[pos] != ",":
            search_from = pos
            continue
        fb_start = pos + 1
        depth = 1
        i = fb_start
        in_quote = None
        while i < len(text) and depth > 0:
            ch = text[i]
            if in_quote:
                if ch == "\\" and i + 1 < len(text):
                    i += 2
                    continue
                if ch == in_quote:
                    in_quote = None
            else:
                if ch in ("'", '"'):
                    in_quote = ch
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        return (call_start, i + 1, token, text[fb_start:i])
            i += 1
        search_from = pos + 1
    return None


def _resolve_var_string(value, custom_props, on_undefined=None):
    """Expand var(--token, fallback) references with balanced parentheses up to 10 levels deep."""
    if not value or "var(" not in str(value):
        return value
    resolved = str(value)
    for _ in range(10):
        if "var(" not in resolved:
            break
        changed = False
        out = []
        cursor = 0
        while cursor < len(resolved):
            found = _find_var_call(resolved, cursor)
            if found is None:
                out.append(resolved[cursor:])
                break
            call_start, call_end, token, fallback = found
            out.append(resolved[cursor:call_start])
            if token in custom_props:
                out.append(custom_props[token])
                changed = True
            elif fallback is not None and fallback.strip():
                out.append(fallback.strip())
                changed = True
            else:
                out.append(resolved[call_start:call_end])
            cursor = call_end
        resolved = "".join(out)
        if not changed:
            break

    if on_undefined is not None and "var(" in resolved:
        cursor = 0
        while cursor < len(resolved):
            found = _find_var_call(resolved, cursor)
            if found is None:
                break
            _, call_end, token, fallback = found
            on_undefined(token, fallback)
            cursor = call_end
    return resolved


resolve_var_string = _resolve_var_string


def _simple_compound_matches(node, compound):
    """Check if a single selector compound (e.g. 'text.title#hero' or '.card' or ':root') matches node."""
    if compound in (":root", "svg"):
        tag = node.tag.split("}")[-1] if "}" in node.tag else node.tag
        return tag == "svg"
    tag = node.tag.split("}")[-1] if "}" in node.tag else node.tag
    node_id = (node.attrib.get("id") or "").strip()
    node_classes = set((node.attrib.get("class") or "").split())

    # Extract tag if present at start
    m_tag = re.match(r"^([A-Za-z][A-Za-z0-9_-]*)", compound)
    if m_tag and m_tag.group(1) != tag:
        return False
    for m_id in re.findall(r"#([A-Za-z_][-\w]*)", compound):
        if m_id != node_id:
            return False
    for m_cls in re.findall(r"\.([A-Za-z_][-\w]*)", compound):
        if m_cls not in node_classes:
            return False
    return bool(m_tag or "#" in compound or "." in compound)


def _selector_matches_node(node, parent_map, compounds):
    """Match descendant selector compounds from right to left."""
    current = node
    for index, compound in enumerate(reversed(compounds)):
        if index == 0:
            if not _simple_compound_matches(current, compound):
                return False
        else:
            while current is not None and not _simple_compound_matches(current, compound):
                current = parent_map.get(current)
            if current is None:
                return False
        current = parent_map.get(current)
    return True


def _collect_style_rules_and_props(root, raw_svg_text=None):
    """Collect `<style>` rules and transitively resolved CSS custom properties without mutating `root`."""
    style_blocks = []
    if raw_svg_text:
        style_blocks.extend(_STYLE_ELEMENT_RE.findall(_XML_COMMENT_RE.sub("", raw_svg_text)))
    if root is not None:
        for node in root.iter():
            tag = node.tag.split("}")[-1] if "}" in node.tag else node.tag
            if tag == "style":
                txt = "".join(node.itertext())
                if txt and txt not in style_blocks:
                    style_blocks.append(txt)

    rules = []
    custom_props = {}

    for block in style_blocks:
        clean_block = _CSS_COMMENT_RE.sub("", block)
        for match in _CSS_RULE_RE.finditer(clean_block):
            decls = _css_declarations(match.group(2))
            if not decls:
                continue
            for k, v in decls.items():
                if k.startswith("--"):
                    custom_props[k] = v
            selectors = []
            for part in match.group(1).split(","):
                compounds = [c.strip() for c in part.strip().split() if c.strip()]
                if compounds:
                    selectors.append(compounds)
            if selectors:
                rules.append((selectors, decls))

    if root is not None:
        for node in root.iter():
            for k, v in _css_declarations(node.attrib.get("style")).items():
                if k.startswith("--"):
                    custom_props[k] = v

    # Resolve transitive var(--...) inside custom_props
    for _ in range(10):
        changed = False
        for k, v in list(custom_props.items()):
            new_v = _resolve_var_string(v, custom_props)
            if new_v != v:
                custom_props[k] = new_v
                changed = True
        if not changed:
            break

    return rules, custom_props


def extract_custom_props(root, raw_svg_text=None):
    """Extract and transitively resolve CSS custom properties (`--*`) from an SVG tree without mutating it."""
    if root is None and not raw_svg_text:
        return {}
    _, custom_props = _collect_style_rules_and_props(root, raw_svg_text=raw_svg_text)
    return custom_props


def inline_svg_styles_and_vars(root, raw_svg_text=None, undefined_refs=None):
    """Expand inline <style> rules, inline style='' attributes, and :root CSS variables (var(--...))
    directly onto SVG DOM element attributes before PPT conversion.
    """
    rules, custom_props = _collect_style_rules_and_props(root, raw_svg_text=raw_svg_text)

    parent_map = {child: parent for parent in root.iter() for child in parent}

    for node in root.iter():
        tag = node.tag.split("}")[-1] if "}" in node.tag else node.tag
        if tag == "style":
            continue

        # 1. Apply matched <style> rules (if attribute not explicitly set on element)
        if rules:
            matched_props = {}
            for selectors, decls in rules:
                if any(_selector_matches_node(node, parent_map, comp) for comp in selectors):
                    for k, v in decls.items():
                        if not k.startswith("--"):
                            matched_props[k] = v
            for k, v in matched_props.items():
                if k not in node.attrib:
                    node.set(k, v)

        # 2. Apply inline style="..." declarations (overrides element attributes)
        inline_decls = _css_declarations(node.attrib.get("style"))
        for k, v in inline_decls.items():
            if not k.startswith("--"):
                node.set(k, v)

        # 3. Expand var(--...) across all attributes on node (skip duplicate reporting on style when promoted)
        for attr_k, attr_v in list(node.attrib.items()):
            if "var(" in str(attr_v):
                report_undef = undefined_refs is not None and not (attr_k == "style" and inline_decls)
                if report_undef:
                    resolved_val = _resolve_var_string(
                        attr_v,
                        custom_props,
                        on_undefined=lambda tok, fb, _n=node, _k=attr_k: undefined_refs.append((_n, _k, tok, fb)),
                    )
                else:
                    resolved_val = _resolve_var_string(attr_v, custom_props)
                node.set(attr_k, resolved_val)

    return custom_props


def strip_style_elements(root):
    """摘掉所有 `<style>` 节点，返回摘掉的个数。

    只在 `inline_svg_styles_and_vars` 之后调用：此时规则已经落到元素属性上，
    留着 `<style>` 只会让内联进宿主文档的 CSS 互相污染。
    """
    removed = 0
    for parent in list(root.iter()):
        for child in list(parent):
            tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
            if tag == "style":
                parent.remove(child)
                removed += 1
    return removed


UNRESOLVED_VAR = re.compile(r"var\(")


def expand_for_inline(root, raw_svg_text=None):
    """审阅工作台入口：展开 → 摘 style → 复查没有残留的 `var(`。

    残留的 `var(--x)` 意味着页内引用了没定义的 token；浏览器会静默丢掉这条声明，
    页面看着「突然没颜色了」。这里让它当场报错，并点名是哪个元素的哪个属性。
    """
    inline_svg_styles_and_vars(root, raw_svg_text=raw_svg_text)
    strip_style_elements(root)
    leftovers = []
    for node in root.iter():
        inline_decls = _css_declarations(node.attrib.get("style"))
        for key, value in node.attrib.items():
            if key == "style" and inline_decls:
                continue
            if UNRESOLVED_VAR.search(str(value)):
                leftovers.append((node.tag.split("}")[-1], node.get("id") or "", key, value))
    if leftovers:
        detail = ", ".join(f"<{tag} id={i or '-'}> {k}={v!r}" for tag, i, k, v in leftovers[:5])
        raise ValueError(f"undefined CSS variable left after expansion: {detail}")


def upsert_root_theme_style(slide_root, tokens_css_text):
    """Insert or update the `:root { ... }` block inside `<defs><style data-surface-grammar='true'>`."""
    use_ns = slide_root.tag.startswith(f"{{{SVG_NS}}}")
    defs_tag = f"{{{SVG_NS}}}defs" if use_ns else "defs"
    style_tag = f"{{{SVG_NS}}}style" if use_ns else "style"

    defs = None
    for child in list(slide_root):
        tag = child.tag.split("}", 1)[-1] if "}" in child.tag else child.tag
        if tag == "defs":
            defs = child
            break
    if defs is None:
        defs = ET.Element(defs_tag)
        slide_root.insert(0, defs)

    style_el = None
    for child in list(defs):
        tag = child.tag.split("}", 1)[-1] if "}" in child.tag else child.tag
        if tag == "style" and (
            child.get("data-surface-grammar") == "true" or ":root" in (child.text or "")
        ):
            style_el = child
            break
    if style_el is None:
        style_el = ET.SubElement(defs, style_tag, {"data-surface-grammar": "true"})

    clean_css = (tokens_css_text or "").strip()
    existing_css = (style_el.text or "").strip()
    new_root_match = _ROOT_BLOCK_RE.search(clean_css)
    if existing_css and _ROOT_BLOCK_RE.search(existing_css) and new_root_match:
        new_root = new_root_match.group(0)
        style_el.text = "\n" + _ROOT_BLOCK_RE.sub(lambda _m: new_root, existing_css, count=1) + "\n"
    else:
        style_el.text = "\n" + clean_css + "\n"
