"""Unified CSS Color 4 parsing, alpha blending, and WCAG 2.1 luminance/contrast primitives."""
import colorsys
import math
import re

# Complete W3C CSS Color Module Level 4 named colors (148 keywords, lowercase -> RGB tuple).
_CSS_NAMED_HEX = {
    "aliceblue": "#f0f8ff",
    "antiquewhite": "#faebd7",
    "aqua": "#00ffff",
    "aquamarine": "#7fffd4",
    "azure": "#f0ffff",
    "beige": "#f5f5dc",
    "bisque": "#ffe4c4",
    "black": "#000000",
    "blanchedalmond": "#ffebcd",
    "blue": "#0000ff",
    "blueviolet": "#8a2be2",
    "brown": "#a52a2a",
    "burlywood": "#deb887",
    "cadetblue": "#5f9ea0",
    "chartreuse": "#7fff00",
    "chocolate": "#d2691e",
    "coral": "#ff7f50",
    "cornflowerblue": "#6495ed",
    "cornsilk": "#fff8dc",
    "crimson": "#dc143c",
    "cyan": "#00ffff",
    "darkblue": "#00008b",
    "darkcyan": "#008b8b",
    "darkgoldenrod": "#b8860b",
    "darkgray": "#a9a9a9",
    "darkgreen": "#006400",
    "darkgrey": "#a9a9a9",
    "darkkhaki": "#bdb76b",
    "darkmagenta": "#8b008b",
    "darkolivegreen": "#556b2f",
    "darkorange": "#ff8c00",
    "darkorchid": "#9932cc",
    "darkred": "#8b0000",
    "darksalmon": "#e9967a",
    "darkseagreen": "#8fbc8f",
    "darkslateblue": "#483d8b",
    "darkslategray": "#2f4f4f",
    "darkslategrey": "#2f4f4f",
    "darkturquoise": "#00ced1",
    "darkviolet": "#9400d3",
    "deeppink": "#ff1493",
    "deepskyblue": "#00bfff",
    "dimgray": "#696969",
    "dimgrey": "#696969",
    "dodgerblue": "#1e90ff",
    "firebrick": "#b22222",
    "floralwhite": "#fffaf0",
    "forestgreen": "#228b22",
    "fuchsia": "#ff00ff",
    "gainsboro": "#dcdcdc",
    "ghostwhite": "#f8f8ff",
    "gold": "#ffd700",
    "goldenrod": "#daa520",
    "gray": "#808080",
    "green": "#008000",
    "greenyellow": "#adff2f",
    "grey": "#808080",
    "honeydew": "#f0fff0",
    "hotpink": "#ff69b4",
    "indianred": "#cd5c5c",
    "indigo": "#4b0082",
    "ivory": "#fffff0",
    "khaki": "#f0e68c",
    "lavender": "#e6e6fa",
    "lavenderblush": "#fff0f5",
    "lawngreen": "#7cfc00",
    "lemonchiffon": "#fffacd",
    "lightblue": "#add8e6",
    "lightcoral": "#f08080",
    "lightcyan": "#e0ffff",
    "lightgoldenrodyellow": "#fafad2",
    "lightgray": "#d3d3d3",
    "lightgreen": "#90ee90",
    "lightgrey": "#d3d3d3",
    "lightpink": "#ffb6c1",
    "lightsalmon": "#ffa07a",
    "lightseagreen": "#20b2aa",
    "lightskyblue": "#87cefa",
    "lightslategray": "#778899",
    "lightslategrey": "#778899",
    "lightsteelblue": "#b0c4de",
    "lightyellow": "#ffffe0",
    "lime": "#00ff00",
    "limegreen": "#32cd32",
    "linen": "#faf0e6",
    "magenta": "#ff00ff",
    "maroon": "#800000",
    "mediumaquamarine": "#66cdaa",
    "mediumblue": "#0000cd",
    "mediumorchid": "#ba55d3",
    "mediumpurple": "#9370db",
    "mediumseagreen": "#3cb371",
    "mediumslateblue": "#7b68ee",
    "mediumspringgreen": "#00fa9a",
    "mediumturquoise": "#48d1cc",
    "mediumvioletred": "#c71585",
    "midnightblue": "#191970",
    "mintcream": "#f5fffa",
    "mistyrose": "#ffe4e1",
    "moccasin": "#ffe4b5",
    "navajowhite": "#ffdead",
    "navy": "#000080",
    "oldlace": "#fdf5e6",
    "olive": "#808000",
    "olivedrab": "#6b8e23",
    "orange": "#ffa500",
    "orangered": "#ff4500",
    "orchid": "#da70d6",
    "palegoldenrod": "#eee8aa",
    "palegreen": "#98fb98",
    "paleturquoise": "#afeeee",
    "palevioletred": "#db7093",
    "papayawhip": "#ffefd5",
    "peachpuff": "#ffdab9",
    "peru": "#cd853f",
    "pink": "#ffc0cb",
    "plum": "#dda0dd",
    "powderblue": "#b0e0e6",
    "purple": "#800080",
    "rebeccapurple": "#663399",
    "red": "#ff0000",
    "rosybrown": "#bc8f8f",
    "royalblue": "#4169e1",
    "saddlebrown": "#8b4513",
    "salmon": "#fa8072",
    "sandybrown": "#f4a460",
    "seagreen": "#2e8b57",
    "seashell": "#fff5ee",
    "sienna": "#a0522d",
    "silver": "#c0c0c0",
    "skyblue": "#87ceeb",
    "slateblue": "#6a5acd",
    "slategray": "#708090",
    "slategrey": "#708090",
    "snow": "#fffafa",
    "springgreen": "#00ff7f",
    "steelblue": "#4682b4",
    "tan": "#d2b48c",
    "teal": "#008080",
    "thistle": "#d8bfd8",
    "tomato": "#ff6347",
    "turquoise": "#40e0d0",
    "violet": "#ee82ee",
    "wheat": "#f5deb3",
    "white": "#ffffff",
    "whitesmoke": "#f5f5f5",
    "yellow": "#ffff00",
    "yellowgreen": "#9acd32",
}

CSS_NAMED_COLORS = {
    name: (int(hx[1:3], 16), int(hx[3:5], 16), int(hx[5:7], 16))
    for name, hx in _CSS_NAMED_HEX.items()
}

_HEX_3_RE = re.compile(r"#[0-9a-f]{3}")
_HEX_4_RE = re.compile(r"#[0-9a-f]{4}")
_HEX_6_RE = re.compile(r"#[0-9a-f]{6}")
_HEX_8_RE = re.compile(r"#[0-9a-f]{8}")
_RGB_FUNC_RE = re.compile(r"rgba?\(\s*([^)]+)\s*\)")
_HSL_FUNC_RE = re.compile(r"hsla?\(\s*([^)]+)\s*\)")


def parse_alpha_token(token):
    """Parse a CSS alpha value (0..1 number or percentage) clamped to [0.0, 1.0]."""
    raw = str(token).strip()
    if not raw:
        raise ValueError("Empty alpha token")
    val = float(raw[:-1]) / 100.0 if raw.endswith("%") else float(raw)
    if not math.isfinite(val):
        raise ValueError(f"Non-finite alpha token: {token!r}")
    return max(0.0, min(1.0, val))


def _split_css_func_args(inner):
    """Split legacy comma-separated or CSS4 space/slash-separated color arguments."""
    if "," in inner:
        if "/" in inner:
            return None
        parts = [p.strip() for p in inner.split(",")]
    elif "/" in inner:
        head, tail = inner.split("/", 1)
        if "/" in tail:
            return None
        parts = head.split() + [tail.strip()]
    else:
        parts = inner.split()
    return parts if len(parts) in (3, 4) and all(parts) else None


def parse_css_color(value):
    """Parse a CSS color string into (r, g, b, alpha) with RGB in 0..255 and alpha in 0..1, or None."""
    if not value:
        return None
    low = str(value).strip().lower()
    if not low or low == "none" or low.startswith(("url(", "var(")):
        return None
    if low == "transparent":
        return (0, 0, 0, 0.0)
    if low in CSS_NAMED_COLORS:
        r, g, b = CSS_NAMED_COLORS[low]
        return (r, g, b, 1.0)
    if _HEX_3_RE.fullmatch(low):
        return (int(low[1] * 2, 16), int(low[2] * 2, 16), int(low[3] * 2, 16), 1.0)
    if _HEX_4_RE.fullmatch(low):
        return (
            int(low[1] * 2, 16),
            int(low[2] * 2, 16),
            int(low[3] * 2, 16),
            int(low[4] * 2, 16) / 255.0,
        )
    if _HEX_6_RE.fullmatch(low):
        return (int(low[1:3], 16), int(low[3:5], 16), int(low[5:7], 16), 1.0)
    if _HEX_8_RE.fullmatch(low):
        return (
            int(low[1:3], 16),
            int(low[3:5], 16),
            int(low[5:7], 16),
            int(low[7:9], 16) / 255.0,
        )

    rgb_match = _RGB_FUNC_RE.fullmatch(low)
    if rgb_match:
        parts = _split_css_func_args(rgb_match.group(1).strip())
        if not parts:
            return None

        def _channel(tok):
            raw_num = float(tok[:-1]) * 2.55 if tok.endswith("%") else float(tok)
            if not math.isfinite(raw_num):
                raise ValueError(f"Non-finite channel: {tok!r}")
            return max(0, min(255, int(round(raw_num))))

        try:
            r, g, b = _channel(parts[0]), _channel(parts[1]), _channel(parts[2])
            a = parse_alpha_token(parts[3]) if len(parts) == 4 else 1.0
            return (r, g, b, a)
        except ValueError:
            return None

    hsl_match = _HSL_FUNC_RE.fullmatch(low)
    if hsl_match:
        parts = _split_css_func_args(hsl_match.group(1).strip())
        if not parts:
            return None
        try:
            h_str = parts[0]
            if h_str.endswith("turn"):
                h_deg = float(h_str[:-4]) * 360.0
            elif h_str.endswith("grad"):
                h_deg = float(h_str[:-4]) * 0.9
            elif h_str.endswith("rad"):
                h_deg = math.degrees(float(h_str[:-3]))
            elif h_str.endswith("deg"):
                h_deg = float(h_str[:-3])
            else:
                h_deg = float(h_str)
            s_str, l_str = parts[1], parts[2]
            if not (s_str.endswith("%") and l_str.endswith("%")):
                return None
            s_raw = float(s_str[:-1])
            l_raw = float(l_str[:-1])
            if not (math.isfinite(h_deg) and math.isfinite(s_raw) and math.isfinite(l_raw)):
                return None
            s_val = max(0.0, min(1.0, s_raw / 100.0))
            l_val = max(0.0, min(1.0, l_raw / 100.0))
            rf, gf, bf = colorsys.hls_to_rgb((h_deg % 360.0) / 360.0, l_val, s_val)
            a = parse_alpha_token(parts[3]) if len(parts) == 4 else 1.0
            return (int(round(rf * 255.0)), int(round(gf * 255.0)), int(round(bf * 255.0)), a)
        except ValueError:
            return None

    return None


def blend_rgb(fg_rgb, bg_rgb, alpha):
    """Alpha-composite foreground RGB over background RGB using source-over blending."""
    a = max(0.0, min(1.0, float(alpha)))
    inv = 1.0 - a
    return (
        float(fg_rgb[0]) * a + float(bg_rgb[0]) * inv,
        float(fg_rgb[1]) * a + float(bg_rgb[1]) * inv,
        float(fg_rgb[2]) * a + float(bg_rgb[2]) * inv,
    )


def srgb_channel_to_linear(channel):
    """Convert an 8-bit sRGB channel (0..255) to linear intensity per IEC 61966-2-1."""
    c = max(0.0, min(1.0, float(channel) / 255.0))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb):
    """Compute WCAG 2.1 relative luminance for an RGB 3-tuple."""
    return (
        0.2126 * srgb_channel_to_linear(rgb[0])
        + 0.7152 * srgb_channel_to_linear(rgb[1])
        + 0.0722 * srgb_channel_to_linear(rgb[2])
    )


def wcag_contrast_ratio(lum_a, lum_b):
    """Compute WCAG 2.1 contrast ratio from two relative luminance values."""
    lighter, darker = max(lum_a, lum_b), min(lum_a, lum_b)
    return (lighter + 0.05) / (darker + 0.05)


def color_contrast_ratio(color_a, color_b):
    """Compute WCAG 2.1 contrast ratio between two CSS color strings."""
    parsed_a = parse_css_color(color_a)
    parsed_b = parse_css_color(color_b)
    if parsed_a is None:
        raise ValueError(f"Unsupported CSS color: {color_a!r}")
    if parsed_b is None:
        raise ValueError(f"Unsupported CSS color: {color_b!r}")
    return wcag_contrast_ratio(relative_luminance(parsed_a[:3]), relative_luminance(parsed_b[:3]))
