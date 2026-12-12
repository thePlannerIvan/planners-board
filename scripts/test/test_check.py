"""Seam 1 tests: unified check_svg layout gate, bidirectional copy audit, and board.py check + PNG/overview rendering."""
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

BOARD_CLI = SCRIPTS_DIR / "board.py"
STORE_CLI = SCRIPTS_DIR / "board_store.py"


def _png_bytes(width=32, height=18, rgb=(0x22, 0x66, 0xAA)):
    row = b"\x00" + bytes(rgb) * width
    raw = row * height

    def chunk(kind, payload):
        crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _png_dimensions(path):
    data = Path(path).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"Not a valid PNG: {path}"
    return struct.unpack(">II", data[16:24])


def _run_cli(*args):
    return subprocess.run(
        [sys.executable, str(BOARD_CLI), *args],
        capture_output=True,
        text=True,
    )


def _run_store(root, payload, *, browser=False):
    args = [sys.executable, str(STORE_CLI), "--root", str(root), "--command-json"]
    if browser:
        args.append("--browser")
    res = subprocess.run(
        args,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
    )
    return res, json.loads(res.stdout)


class CheckSvgGateTests(unittest.TestCase):
    def test_clean_svg_with_tokens_passes_without_errors_or_warnings(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "photo.png").write_bytes(_png_bytes(200, 100))
            svg = root / "clean.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <defs><style>:root { --bg: #FFFFFF; --ink: #111827; --font: "Noto Sans SC", sans-serif; }</style></defs>\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="var(--bg)"/>\n'
                '  <text x="80" y="120" font-size="40" font-weight="700" font-family="var(--font)" fill="var(--ink)">Clean Slide</text>\n'
                '  <image x="80" y="200" width="400" height="200" preserveAspectRatio="xMidYMid meet" href="photo.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            report = validate_file(svg, page_mode="讲")
            self.assertEqual(report["status"], "pass", report["issues"])
            self.assertEqual(report["summary"]["errors"], 0)
            self.assertEqual(report["summary"]["warnings"], 0)

    def test_readability_floor_12_for_read_and_14_for_present(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            svg = Path(raw) / "floor.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text x="80" y="120" font-size="13" font-family="PingFang SC" fill="#111111">13px Text</text>\n'
                '  <text x="80" y="200" font-size="11" font-family="PingFang SC" fill="#111111">11px Text</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            read_rep = validate_file(svg, page_mode="读")
            read_floor = [i for i in read_rep["issues"] if i["code"] == "TEXT_BELOW_READABILITY_FLOOR"]
            self.assertEqual(len(read_floor), 1, read_floor)
            self.assertEqual(read_floor[0]["severity"], "error")

            pres_rep = validate_file(svg, page_mode="讲")
            pres_floor = [i for i in pres_rep["issues"] if i["code"] == "TEXT_BELOW_READABILITY_FLOOR"]
            self.assertEqual(len(pres_floor), 2, pres_floor)

    def test_line_crosses_text_underline_and_divider_but_allows_occluded_and_spaced(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            svg = Path(raw) / "lines.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="t1" x="100" y="200" font-size="28" font-family="PingFang SC" fill="#111111">Underline Cut</text>\n'
                '  <line x1="100" y1="204" x2="260" y2="204" stroke="#E11D48" stroke-width="2"/>\n'
                '  <text id="t2" x="100" y="340" font-size="28" font-family="PingFang SC" fill="#111111">Thin Rect Cut</text>\n'
                '  <rect x="100" y="343" width="140" height="4" fill="#E11D48"/>\n'
                '  <text id="t3" x="100" y="480" font-size="28" font-family="PingFang SC" fill="#111111">Vertical Cut</text>\n'
                '  <line x1="140" y1="440" x2="140" y2="520" stroke="#111111" stroke-width="2"/>\n'
                '  <line x1="80" y1="640" x2="500" y2="640" stroke="#CBD5E1" stroke-width="2"/>\n'
                '  <rect x="180" y="618" width="180" height="44" rx="22" fill="#FFFFFF"/>\n'
                '  <text id="t4" x="270" y="647" text-anchor="middle" font-size="20" font-family="PingFang SC" fill="#111111">Occluded Badge</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep = validate_file(svg)
            cuts = [i for i in rep["issues"] if i["code"] == "LINE_CROSSES_TEXT"]
            self.assertEqual([c["target"] for c in cuts], ["text_1", "text_2", "text_3"], cuts)
            self.assertTrue(all(c["severity"] == "warning" for c in cuts))
            self.assertEqual(rep["status"], "warning")

    def test_mixed_cjk_ascii_parenthetical_text_clearance_has_no_false_line_cross(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            svg = Path(raw) / "mixed.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="mixed" x="100" y="200" font-size="24" font-family="PingFang SC" fill="#111111">生活方式品牌（Lifestyle Brand）</text>\n'
                '  <line x1="465" y1="160" x2="465" y2="230" stroke="#CBD5E1" stroke-width="2"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep = validate_file(svg)
            cuts = [i for i in rep["issues"] if i["code"] == "LINE_CROSSES_TEXT"]
            self.assertEqual(cuts, [], cuts)
            self.assertEqual(rep["status"], "pass")

    def test_linearized_wcag_contrast_blocks_all_low_contrast_hues_and_grades_large_text(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            svg = Path(raw) / "contrast_slice1.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <style>:root { --neon: #FDE047; --bg: #F8FAFC; }</style>\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="var(--bg)"/>\n'
                # 1) Low-contrast across diverse hues on light background -> all must fail LOW_CONTRAST_TEXT
                '  <text id="bad_yellow" x="100" y="100" font-size="28" font-family="PingFang SC" fill="var(--neon)">Bright Yellow Text</text>\n'
                '  <text id="bad_gray" x="100" y="150" font-size="18" font-family="PingFang SC" fill="#CBD5E1">Light Gray Body</text>\n'
                '  <text id="bad_cyan" x="100" y="200" font-size="18" font-family="PingFang SC" fill="#67E8F9">Pale Cyan Body</text>\n'
                '  <text id="bad_pink" x="100" y="250" font-size="18" font-family="PingFang SC" fill="#F9A8D4">Pale Pink Body</text>\n'
                # 2) Dark gray on dark card -> must fail LOW_CONTRAST_TEXT; bright yellow on dark card -> must pass
                '  <rect x="100" y="280" width="520" height="120" rx="8" fill="#111827"/>\n'
                '  <text id="bad_dark_on_dark" x="130" y="325" font-size="18" font-family="PingFang SC" fill="#374151">Dark Gray on Dark</text>\n'
                '  <text id="ok_yellow_on_dark" x="130" y="375" font-size="18" font-family="PingFang SC" fill="#FDE047">Dark Card OK</text>\n'
                # 3) Exact IEC 61966-2-1 gamma 2.4 boundary on pure #FFFFFF card:
                #    #777777 on #FFFFFF is 4.48:1 (<4.5 fail); #767676 on #FFFFFF is 4.54:1 (>=4.5 pass)
                #    #959595 on #FFFFFF is 2.99:1 (<3.0 fail even large); #949494 on #FFFFFF is 3.03:1 (>=3.0 pass only when large)
                '  <rect x="100" y="430" width="900" height="460" fill="#FFFFFF"/>\n'
                '  <text id="bad_gamma_body" x="130" y="480" font-size="18" font-family="PingFang SC" fill="#777777">Gamma 4.48 Body Fail</text>\n'
                '  <text id="ok_gamma_body" x="130" y="520" font-size="18" font-family="PingFang SC" fill="#767676">Gamma 4.54 Body Pass</text>\n'
                '  <text id="ok_large_24" x="130" y="570" font-size="24" font-family="PingFang SC" fill="#949494">Large 24px 3.03 Pass</text>\n'
                '  <text id="ok_bold_19" x="130" y="620" font-size="19" font-weight="700" font-family="PingFang SC" fill="#949494">Bold 19px 3.03 Pass</text>\n'
                '  <text id="bad_semibold_19" x="130" y="670" font-size="19" font-weight="600" font-family="PingFang SC" fill="#949494">Semibold 19px Needs 4.5</text>\n'
                '  <text id="bad_large_28" x="130" y="720" font-size="28" font-weight="700" font-family="PingFang SC" fill="#959595">Large 28px 2.99 Fail</text>\n'
                # 4) Non-text decorative rect and hairline stroke are exempted
                '  <rect x="1100" y="200" width="320" height="28" fill="#FEF08A"/>\n'
                '  <line x1="1100" y1="280" x2="1420" y2="280" stroke="#FACC15" stroke-width="2"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep = validate_file(svg)
            self.assertEqual(rep["status"], "fail", rep["issues"])
            contrast_issues = [i for i in rep["issues"] if i["code"] == "LOW_CONTRAST_TEXT"]
            self.assertTrue(all(i["severity"] == "error" for i in contrast_issues), contrast_issues)
            flagged_targets = {i["target"] for i in contrast_issues}
            # text_1..5 (bad_yellow, bad_gray, bad_cyan, bad_pink, bad_dark_on_dark),
            # text_7 (bad_gamma_body), text_11 (bad_semibold_19), text_12 (bad_large_28)
            self.assertEqual(
                flagged_targets,
                {"text_1", "text_2", "text_3", "text_4", "text_5", "text_7", "text_11", "text_12"},
                contrast_issues,
            )
            self.assertEqual([i for i in rep["issues"] if i["code"] == "LOW_CONTRAST_YELLOW_ON_LIGHT"], [])

    def test_alpha_compositing_gradient_worst_case_non_rect_shapes_and_pack_tokens_css(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            svg = root / "compositing.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <defs>\n'
                '    <linearGradient id="splitGrad" x1="0%" y1="0%" x2="100%" y2="0%">\n'
                '      <stop offset="0%" stop-color="#0C0D11"/>\n'
                '      <stop offset="25%" stop-color="#1E293B"/>\n'
                '      <stop offset="100%" stop-color="#F8FAFC"/>\n'
                '    </linearGradient>\n'
                '  </defs>\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                # text_1: cumulative ancestor + text opacity = 0.6 * 0.75 = 0.45 (>= 0.35), #111827 on #FFFFFF -> ~3.05:1 (< 4.5 fail!)
                '  <g opacity="0.6">\n'
                '    <text id="alpha_fail" x="100" y="120" font-size="18" opacity="0.75" font-family="PingFang SC" fill="#111827">Nested Alpha Fail</text>\n'
                '  </g>\n'
                # text_2: semi-transparent dark overlay (0.55 black over white -> #737373), #808080 text -> ~1.17:1 (fail!)
                '  <rect x="100" y="160" width="460" height="72" fill="#000000" fill-opacity="0.55"/>\n'
                '  <text id="overlay_fail" x="130" y="204" font-size="18" font-family="PingFang SC" fill="#808080">Blended Overlay Fail</text>\n'
                # text_3: white text inside dark <ellipse> hub on white canvas -> must detect ellipse bg and pass!
                '  <ellipse cx="330" cy="320" rx="230" ry="56" fill="#141414"/>\n'
                '  <text id="ellipse_ok" x="330" y="328" text-anchor="middle" font-size="22" font-weight="700" font-family="PingFang SC" fill="#FFFFFF">Ellipse Hub OK</text>\n'
                # text_4 & text_5: gradient rect from dark left to bright right
                # text_4 sits on dark left (x=130..290 of 100..1100 -> t=0.03..0.19) -> high contrast white text passes!
                # text_5 sits on bright right (x=820..1040 -> t=0.72..0.94) -> white text over bright stop fails!
                '  <rect x="100" y="420" width="1000" height="120" fill="url(#splitGrad)"/>\n'
                '  <text id="grad_left_ok" x="130" y="490" font-size="22" font-weight="700" font-family="PingFang SC" fill="#FFFFFF">Dark End OK</text>\n'
                '  <text id="grad_right_fail" x="820" y="490" font-size="22" font-weight="700" font-family="PingFang SC" fill="#FFFFFF">Light End Fail</text>\n'
                # text_6: hsl() / named light color (silver) on white -> fails!
                '  <text id="named_fail" x="100" y="620" font-size="18" font-family="PingFang SC" fill="silver">Silver Fail</text>\n'
                '  <text id="hsl_fail" x="100" y="670" font-size="18" font-family="PingFang SC" fill="hsl(195, 80%, 78%)">HSL Cyan Fail</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep = validate_file(svg)
            contrast_targets = {i["target"] for i in rep["issues"] if i["code"] == "LOW_CONTRAST_TEXT"}
            self.assertEqual(contrast_targets, {"text_1", "text_2", "text_5", "text_6", "text_7"}, rep["issues"])

            # Template pack layout directory structure: pack/tokens.css + pack/layouts/sample.svg (no inline <style>)
            pack = root / "sample-pack"
            (pack / "layouts").mkdir(parents=True)
            (pack / "tokens.css").write_text(
                ':root {\n'
                '  --bg: #F8FAFC;\n'
                '  --ink: #0F172A;\n'
                '  --bad-muted: #CBD5E1;\n'
                '  --font-sans: "PingFang SC", sans-serif;\n'
                '  --size-body: 16px;\n'
                '}\n',
                encoding="utf-8",
            )
            layout_svg = pack / "layouts" / "sample.svg"
            layout_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="var(--bg)"/>\n'
                '  <text x="100" y="140" font-family="var(--font-sans)" font-size="36" font-weight="700" fill="var(--ink)">Valid Theme Title</text>\n'
                '  <text x="100" y="220" font-family="var(--font-sans)" font-size="var(--size-body)" fill="var(--bad-muted)">Unreadable Theme Token</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            pack_rep = validate_file(layout_svg)
            self.assertEqual([i for i in pack_rep["issues"] if i["code"] == "UNDEFINED_CSS_VAR"], [], pack_rep["issues"])
            pack_contrast = [i for i in pack_rep["issues"] if i["code"] == "LOW_CONTRAST_TEXT"]
            self.assertEqual([i["target"] for i in pack_contrast], ["text_2"], pack_rep["issues"])

    def test_decorative_watermarks_chrome_and_low_opacity_backdrops_exempted_without_excusing_titles_or_body(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            svg = Path(raw) / "exemptions.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                # text_1: broken faded main title (id="title" with opacity 0.20) -> MUST NOT be exempted!
                '  <text id="title" x="96" y="130" font-size="44" font-weight="700" opacity="0.20" font-family="PingFang SC" fill="#111827">Faded Main Title Must Fail</text>\n'
                # text_2: broken faded 16px body prose (rgba alpha 0.22, no decorative tag) -> MUST NOT be exempted!
                '  <text id="faded_body" x="96" y="280" font-size="16" font-family="PingFang SC" fill="rgba(17, 24, 39, 0.22)">Unreadable Faded Body Copy</text>\n'
                # text_3: intentional low-opacity (< 0.35) large decorative backdrop numeral -> EXEMPTED!
                '  <text x="96" y="620" font-size="140" font-weight="800" opacity="0.12" font-family="Inter" fill="#111827">01</text>\n'
                # text_4: intentional nested-group low-opacity (< 0.35) ambient backdrop word -> EXEMPTED!
                '  <g opacity="0.4"><text x="720" y="540" font-size="56" opacity="0.6" font-family="Inter" fill="#334155">STRATEGY</text></g>\n'
                # text_5: oversized pale watermark numeral sitting BEHIND foreground text -> EXEMPTED!
                '  <text x="1200" y="520" font-size="120" font-weight="800" font-family="Inter" fill="#F1F5F9">02</text>\n'
                '  <text x="1210" y="490" font-size="32" font-weight="700" font-family="PingFang SC" fill="#0F172A">前景核心主张</text>\n'
                # text_7: data-role="chrome" light footer page counter -> EXEMPTED!
                '  <text data-role="chrome" x="1824" y="1032" text-anchor="end" font-size="14" font-family="Inter" fill="#9CA3AF">01 / 08</text>\n'
                # text_8: untagged light footer attribution watermark in bottom margin -> EXEMPTED!
                '  <text x="96" y="1036" font-size="13" font-family="PingFang SC" fill="#9CA3AF">阿祖不看 TVC · demyth.info</text>\n'
                # text_9: explicit data-decorative="true" light tag -> EXEMPTED!
                '  <text data-decorative="true" x="960" y="1036" text-anchor="middle" font-size="13" font-family="Inter" fill="#CBD5E1">CONFIDENTIAL</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep = validate_file(svg)
            contrast_targets = {i["target"] for i in rep["issues"] if i["code"] == "LOW_CONTRAST_TEXT"}
            self.assertEqual(contrast_targets, {"text_1", "text_2"}, rep["issues"])

    def test_pingfang_plus_10_overflow_text_overlap_and_bounds(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            svg = Path(raw) / "geom.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <rect x="100" y="100" width="196" height="40" rx="20" fill="#111111"/>\n'
                '  <text x="198" y="126" text-anchor="middle" font-size="20" font-family="PingFang SC" fill="#FFFFFF">品牌战略核心词组测试</text>\n'
                '  <text x="100" y="300" font-size="28" font-family="PingFang SC" fill="#111111">First Overlapping Line</text>\n'
                '  <text x="120" y="308" font-size="28" font-family="PingFang SC" fill="#111111">Second Overlapping Line</text>\n'
                '  <rect x="1800" y="500" width="200" height="80" fill="#E5E7EB"/>\n'
                '  <text x="1750" y="650" font-size="24" font-family="PingFang SC" fill="#111111">九个中文字超出右边界</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep = validate_file(svg)
            codes = {i["code"] for i in rep["issues"]}
            self.assertIn("TEXT_OVERFLOWS_CONTAINER", codes)
            self.assertIn("TEXT_OVERLAP", codes)
            self.assertIn("OUT_OF_BOUNDS", codes)
            self.assertIn("TEXT_OUT_OF_BOUNDS", codes)

    def test_emoji_undefined_css_var_images_font_weight_markers_filters_and_generic_font(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            svg = Path(raw) / "compat.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <defs>\n'
                '    <marker id="arr" markerWidth="10" markerHeight="10"><path d="M0,0 L10,5 L0,10 z"/></marker>\n'
                '    <filter id="blur"><feGaussianBlur stdDeviation="2"/></filter>\n'
                '    <style>:root { --ink: #111111; } .bad { fill: var(--missing-tok, #333); }</style>\n'
                '  </defs>\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text x="80" y="120" font-size="28" font-family="sans-serif" font-weight="ultra-bold" fill="var(--ink)">🎯 Emoji Title</text>\n'
                '  <text class="bad" x="80" y="200" font-size="24" font-family="PingFang SC">Missing Var Fallback</text>\n'
                '  <text x="80" y="260" font-size="24" font-family="PingFang SC" fill="var(--no-fallback)">Missing Var Bare</text>\n'
                '  <line x1="80" y1="320" x2="300" y2="320" stroke="#111111" stroke-width="2" marker-end="url(#arr)"/>\n'
                '  <image x="80" y="400" width="300" height="200" preserveAspectRatio="none" href="does_not_exist.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep = validate_file(svg)
            codes = {i["code"] for i in rep["issues"]}
            for expected in (
                "EMOJI_IN_SLIDE_TEXT",
                "UNDEFINED_CSS_VAR",
                "MISSING_IMAGE",
                "IMAGE_STRETCHED",
                "INVALID_FONT_WEIGHT",
                "PROHIBITED_MARKER",
                "PROHIBITED_FILTER",
                "GENERIC_FONT_FAMILY",
            ):
                self.assertIn(expected, codes, f"Missing {expected} in {codes}")
            undef = [i for i in rep["issues"] if i["code"] == "UNDEFINED_CSS_VAR"]
            self.assertGreaterEqual(len(undef), 2, undef)

    def test_chart_bg_gridline_exempted_while_foreground_line_still_flags_crosses_text(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            svg = Path(raw) / "gridline.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <g data-slot-id="c1" data-slot-engine="chart" data-slot-hash="0123456789abcdef">\n'
                '    <g class="mark-rule role-axis-grid">\n'
                '      <line x1="200" y1="260" x2="200" y2="540" stroke="#D1D5DB" stroke-width="1"/>\n'
                '    </g>\n'
                '    <text id="chart_val" x="160" y="380" font-size="24" font-family="PingFang SC" fill="#111111">253 条</text>\n'
                '  </g>\n'
                '  <line x1="120" y1="700" x2="480" y2="700" stroke="#111111" stroke-width="2"/>\n'
                '  <text id="fg_text" x="200" y="706" font-size="24" font-family="PingFang SC" fill="#111111">Foreground Crossed</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep = validate_file(svg)
            crosses = [i for i in rep["issues"] if i["code"] == "LINE_CROSSES_TEXT"]
            self.assertEqual([c["target"] for c in crosses], ["text_2"], crosses)


class CopyAuditTests(unittest.TestCase):
    def test_copy_audit_unchecked_when_not_confirmed(self):
        from copy_audit import audit_copy

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            svg = root / "p01.svg"
            svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080"><text x="80" y="100">Draft</text></svg>', encoding="utf-8")
            page = {"page_key": "p01", "title": "Draft", "content": "Hello", "copy_confirmed": False}
            res = audit_copy(root, page, svg)
            self.assertEqual(res["status"], "unchecked")
            self.assertIn("COPY_UNCHECKED", [i["code"] for i in res["issues"]])

    def test_copy_audit_handles_tspan_wraps_exempts_chrome_axis_tick_and_catches_additions_omissions_and_chart_label_change(self):
        from copy_audit import audit_copy

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            page = {
                "page_key": "p01",
                "title": "Q3 核心增长复盘",
                "content": "高复购渠道贡献 82% 营收。\n核心网关 API Gateway 稳定支撑。",
                "copy_confirmed": True,
            }
            svg = root / "p01.svg"

            # 1) Exact match with <tspan> wraps + chrome + axis-tick + chart label + diagram node
            matched_svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <text id="t1" x="80" y="100">Q3 核心增长复盘</text>\n'
                '  <text id="b1" x="80" y="200">\n'
                '    <tspan x="80" dy="0">高复购渠道贡献</tspan>\n'
                '    <tspan x="80" dy="36">82% 营收。</tspan>\n'
                '  </text>\n'
                '  <g data-slot-id="c1" data-slot-engine="chart">\n'
                '    <text data-role="axis-tick" x="100" y="800">0%</text>\n'
                '    <text data-role="axis-tick" x="300" y="800">50%</text>\n'
                '    <text data-role="axis-tick" x="500" y="800">100%</text>\n'
                '    <text id="lbl_82" x="420" y="500">82%</text>\n'
                '  </g>\n'
                '  <g data-slot-id="d1" data-slot-engine="diagram">\n'
                '    <text id="n1" x="1200" y="500">核心网关 API Gateway 稳定支撑</text>\n'
                '  </g>\n'
                '  <text data-role="chrome" x="1840" y="1040">01 / 01</text>\n'
                '</svg>\n'
            )
            svg.write_text(matched_svg, encoding="utf-8")
            ok_res = audit_copy(root, page, svg)
            self.assertEqual(ok_res["status"], "matched", ok_res)
            self.assertEqual(ok_res["issues"], [])

            # 2) Altered chart data label (82% -> 85%) MUST be caught even though axis-ticks are ignored
            svg.write_text(matched_svg.replace(">82%</text>", ">85%</text>"), encoding="utf-8")
            chart_res = audit_copy(root, page, svg)
            self.assertEqual(chart_res["status"], "warning", chart_res)
            self.assertIn("COPY_NOT_IN_BASELINE", [i["code"] for i in chart_res["issues"]])
            self.assertTrue(any("85%" in s["text"] for s in chart_res["suspect_text"]), chart_res)

            # 3) Added prose + missing baseline sentence -> both COPY_NOT_IN_BASELINE & COPY_MISSING_FROM_SVG
            svg.write_text(
                matched_svg
                .replace("核心网关 API Gateway 稳定支撑", "未确认的新增文案")
                .replace("82% 营收。", "82% 营收。"),
                encoding="utf-8",
            )
            both_res = audit_copy(root, page, svg)
            codes = {i["code"] for i in both_res["issues"]}
            self.assertIn("COPY_NOT_IN_BASELINE", codes)
            self.assertIn("COPY_MISSING_FROM_SVG", codes)


class BoardCheckCliAndOverviewTests(unittest.TestCase):
    def test_single_page_check_auto_commits_renders_cached_png_and_omits_overview(self):
        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "single-proj"
            init_res = _run_cli("init", str(proj), "--title", "Single Board", "--width", "1200", "--height", "900")
            self.assertEqual(init_res.returncode, 0, init_res.stderr)
            rev1 = json.loads(init_res.stdout)["pages"]["p01"]

            # Direct 2-step workflow: edit slides/p01.svg -> board.py check
            working = proj / "slides" / "p01.svg"
            svg_text = working.read_text(encoding="utf-8")
            working.write_text(svg_text.replace("#FFFFFF", "#F8FAFC"), encoding="utf-8")

            res1 = _run_cli("check", str(proj), "--summary")
            self.assertEqual(res1.returncode, 0, res1.stdout + res1.stderr)
            out1 = json.loads(res1.stdout)
            self.assertTrue(out1["ok"])
            self.assertEqual(out1["committed_pages"], ["p01"])
            self.assertIsNone(out1.get("overview"))
            self.assertEqual(len(out1["pages"]), 1)
            p1 = out1["pages"][0]
            self.assertEqual(p1["page_key"], "p01")
            self.assertNotEqual(p1["revision"], rev1)
            self.assertFalse(p1["cached"])

            png_path = proj / "_internal" / "preview" / "pages" / "p01.png"
            overview_path = proj / "_internal" / "preview" / "overview.png"
            self.assertTrue(png_path.is_file())
            self.assertFalse(overview_path.exists())
            self.assertEqual(_png_dimensions(png_path), (1200, 900))
            mtime_before = png_path.stat().st_mtime_ns

            # Second unchanged check hits cache and skips redundant Playwright render
            res2 = _run_cli("check", str(proj), "--summary")
            self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
            out2 = json.loads(res2.stdout)
            self.assertTrue(out2["ok"])
            self.assertEqual(out2["committed_pages"], [])
            self.assertTrue(out2["pages"][0]["cached"])
            self.assertEqual(png_path.stat().st_mtime_ns, mtime_before)

    def test_multi_page_check_stitches_3_col_overview_and_filters_pages(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            md = root / "deck.md"
            md.write_text(
                "# Deck\n\n"
                "## Slide One\n\nAlpha\n\n"
                "## Slide Two\n\nBeta\n\n"
                "## Slide Three\n\nGamma\n\n"
                "## Slide Four\n\nDelta\n",
                encoding="utf-8",
            )
            proj = root / "multi-proj"
            init_res = _run_cli("init", str(proj), "--source", str(md))
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            res = _run_cli("check", str(proj))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            out = json.loads(res.stdout)
            self.assertTrue(out["ok"])
            self.assertEqual(out["page_count"], 4)
            self.assertEqual(len(out["pages"]), 4)
            overview_path = proj / "_internal" / "preview" / "overview.png"
            self.assertTrue(overview_path.is_file())
            self.assertEqual(out.get("overview"), str(overview_path.resolve()))

            ow, oh = _png_dimensions(overview_path)
            # 3 columns with 640px tiles -> width > 1800; 2 rows -> height > 700
            self.assertGreater(ow, 1800)
            self.assertGreater(oh, 700)
            self.assertLess(oh, 1100)

            # Edit p02 only and run check --pages p02 --summary
            p2 = proj / "slides" / "p02.svg"
            p2.write_text(p2.read_text(encoding="utf-8").replace("#FFFFFF", "#EEF2FF"), encoding="utf-8")
            res_p2 = _run_cli("check", str(proj), "--pages", "p02", "--summary")
            self.assertEqual(res_p2.returncode, 0, res_p2.stdout + res_p2.stderr)
            out_p2 = json.loads(res_p2.stdout)
            self.assertEqual(out_p2["committed_pages"], ["p02"])
            self.assertEqual([p["page_key"] for p in out_p2["pages"]], ["p02"])
            self.assertFalse(out_p2["pages"][0]["cached"])

    def test_check_blocks_text_guard_asset_guard_and_hard_svg_errors(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "guard-proj"
            init_res = _run_cli("init", str(proj), "--title", "Guard Board")
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            img_old = proj / "_internal" / "source" / "assets" / "old.png"
            img_old.write_bytes(_png_bytes(40, 30, (0xAA, 0x22, 0x22)))
            img_new = proj / "_internal" / "uploads" / "new.png"
            img_new.write_bytes(_png_bytes(40, 30, (0x22, 0xAA, 0x44)))

            working = proj / "slides" / "p01.svg"
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="80" y="120" font-size="40" font-family="PingFang SC" fill="#111827">Guard Board</text>\n'
                '  <image id="hero" data-workbench-id="hero" x="80" y="200" width="400" height="300" preserveAspectRatio="xMidYMid meet" href="../_internal/source/assets/old.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            c1 = _run_cli("check", str(proj), "--summary")
            self.assertEqual(c1.returncode, 0, c1.stdout + c1.stderr)
            rev1 = json.loads(c1.stdout)["pages"][0]["revision"]

            # Browser edits text and swaps image
            res_patch, patch_data = _run_store(
                proj,
                {
                    "op": "apply_edits",
                    "operation_id": "op_human_1",
                    "page_key": "p01",
                    "base_revision": rev1,
                    "author": "human",
                    "edits": [
                        {"element_id": "title", "kind": "text", "value": "Human Locked Title"},
                        {"element_id": "hero", "kind": "image", "asset_rel": "_internal/uploads/new.png", "preserve_aspect_ratio": "xMidYMid slice"},
                    ],
                },
                browser=True,
            )
            self.assertEqual(res_patch.returncode, 0, res_patch.stdout + res_patch.stderr)
            rev2 = patch_data["revision"]

            # 1) Dirty edit alters human text -> check blocks with text_guard_violation
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="80" y="120" font-size="40" font-family="PingFang SC" fill="#111827">Silently Changed</text>\n'
                '  <image id="hero" data-workbench-id="hero" x="80" y="200" width="400" height="300" preserveAspectRatio="xMidYMid slice" href="../_internal/uploads/new.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            bad_text = _run_cli("check", str(proj), "--summary")
            self.assertNotEqual(bad_text.returncode, 0)
            bad_text_out = json.loads(bad_text.stdout)
            self.assertFalse(bad_text_out["ok"])
            self.assertEqual(bad_text_out["code"], "text_guard_violation")

            # Verify head revision was preserved
            _, st = _run_store(proj, {"op": "state"}, browser=True)
            self.assertEqual(st["pages"]["p01"]["revision"], rev2)

            # 2) Dirty edit keeps human text but reverts swapped image -> check blocks with asset_guard_violation
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="80" y="120" font-size="40" font-family="PingFang SC" fill="#111827">Human Locked Title</text>\n'
                '  <image id="hero" data-workbench-id="hero" x="80" y="200" width="400" height="300" preserveAspectRatio="xMidYMid slice" href="../_internal/source/assets/old.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            bad_asset = _run_cli("check", str(proj), "--summary")
            self.assertNotEqual(bad_asset.returncode, 0)
            bad_asset_out = json.loads(bad_asset.stdout)
            self.assertFalse(bad_asset_out["ok"])
            self.assertEqual(bad_asset_out["code"], "asset_guard_violation")

            # 3) Valid text & asset, but adds SVG hard error (emoji) -> check fails with exit 1 & renders PNG for Visual QA
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="80" y="120" font-size="40" font-family="PingFang SC" fill="#111827">Human Locked Title</text>\n'
                '  <text id="bad_emoji" data-workbench-id="bad_emoji" x="80" y="180" font-size="24" font-family="PingFang SC" fill="#111827">🎯 Blocked</text>\n'
                '  <image id="hero" data-workbench-id="hero" x="80" y="220" width="400" height="300" preserveAspectRatio="xMidYMid slice" href="../_internal/uploads/new.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            bad_svg = _run_cli("check", str(proj), "--summary")
            self.assertNotEqual(bad_svg.returncode, 0)
            bad_svg_out = json.loads(bad_svg.stdout)
            self.assertFalse(bad_svg_out["ok"])
            self.assertIn("EMOJI_IN_SLIDE_TEXT", bad_svg_out["pages"][0]["issue_codes"])
            self.assertTrue((proj / "_internal" / "preview" / "pages" / "p01.png").is_file())

    def test_board_check_lint_only_reports_diagnostics_and_guards_without_mutating_store_or_preview(self):
        import hashlib

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "lint-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Lint Title", "--copy-confirmed").returncode, 0)
            self.assertEqual(_run_cli("check", str(proj), "--summary").returncode, 0)

            def _snapshot(directory):
                files = {}
                for path in sorted(Path(directory).rglob("*")):
                    if path.is_file():
                        files[path.relative_to(proj).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
                return files

            head_before = _snapshot(proj / "_internal" / "store")
            preview_before = _snapshot(proj / "_internal" / "preview")

            working = proj / "slides" / "p01.svg"
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="120" y="200" font-size="36" font-family="PingFang SC" fill="#111827">Lint Title</text>\n'
                '  <line x1="120" y1="204" x2="320" y2="204" stroke="#E11D48" stroke-width="2"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            lint_warn = _run_cli("check", str(proj), "--pages", "p01", "--lint-only", "--summary")
            self.assertEqual(lint_warn.returncode, 0, lint_warn.stdout + lint_warn.stderr)
            warn_out = json.loads(lint_warn.stdout)
            self.assertTrue(warn_out["ok"])
            self.assertTrue(warn_out["lint_only"])
            self.assertEqual(warn_out["committed_pages"], [])
            self.assertEqual(warn_out["status"], "warning")
            self.assertIn("LINE_CROSSES_TEXT", warn_out["pages"][0]["issue_codes"])
            self.assertEqual(_snapshot(proj / "_internal" / "store"), head_before)
            self.assertEqual(_snapshot(proj / "_internal" / "preview"), preview_before)

            # Silent copy alteration still caught under --lint-only without mutating store/preview
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="120" y="200" font-size="36" font-family="PingFang SC" fill="#111827">Unauthorized Rewrite</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            lint_guard = _run_cli("check", str(proj), "--pages", "p01", "--lint-only")
            self.assertNotEqual(lint_guard.returncode, 0)
            guard_out = json.loads(lint_guard.stdout)
            self.assertFalse(guard_out["ok"])
            self.assertEqual(guard_out["code"], "text_guard_violation")
            self.assertEqual(_snapshot(proj / "_internal" / "store"), head_before)
            self.assertEqual(_snapshot(proj / "_internal" / "preview"), preview_before)

            # Uncommitted page with missing working SVG returns structured missing_working_svg (no KeyError)
            head_path = proj / "_internal" / "store" / "head.json"
            head_data = json.loads(head_path.read_text(encoding="utf-8"))
            head_data["pages"]["p01"]["revision"] = None
            head_path.write_text(json.dumps(head_data), encoding="utf-8")
            working.unlink()
            miss_res = _run_cli("check", str(proj), "--pages", "p01", "--lint-only")
            self.assertNotEqual(miss_res.returncode, 0)
            self.assertEqual(json.loads(miss_res.stdout)["code"], "missing_working_svg")

    def test_compiled_diagram_and_chart_slots_pass_board_check_end_to_end(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            proj = root / "slot-proj"
            init_res = _run_cli("init", str(proj), "--title", "Slot Integration")
            self.assertEqual(init_res.returncode, 0, init_res.stderr)

            apply_res = _run_cli("template", "apply", str(proj), "--template-id", "soft-bento")
            self.assertEqual(apply_res.returncode, 0, apply_res.stdout + apply_res.stderr)

            diag_spec = root / "diag.json"
            diag_spec.write_text(
                json.dumps(
                    {
                        "slot_id": "arch_01",
                        "engine": "diagram",
                        "mode": "anchored",
                        "nodes": [
                            {"id": "a", "role": "apex", "shape": "pill", "cx": 400, "cy": 380, "w": 280, "h": 96, "label": "Input"},
                            {"id": "b", "role": "hub", "shape": "pill", "cx": 400, "cy": 640, "w": 280, "h": 96, "label": "Engine"},
                        ],
                        "edges": [{"from": "a", "to": "b", "label": "Flow", "labelDx": 36, "labelAnchor": "start"}],
                    }
                ),
                encoding="utf-8",
            )
            chart_spec = root / "chart.json"
            chart_spec.write_text(
                json.dumps(
                    {
                        "slot_id": "chart_01",
                        "engine": "chart",
                        "kind": "ranked-bar",
                        "box": {"x": 800, "y": 280, "width": 960, "height": 560},
                        "unit": "%",
                        "data": [
                            {"label": "Channel A", "value": 82, "highlight": True},
                            {"label": "Channel B", "value": 45},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            d_res = _run_cli("slot", "diagram", "--project", str(proj), "--page", "p01", "--spec", str(diag_spec))
            self.assertEqual(d_res.returncode, 0, d_res.stdout + d_res.stderr)
            c_res = _run_cli("slot", "chart", "--project", str(proj), "--page", "p01", "--spec", str(chart_spec))
            self.assertEqual(c_res.returncode, 0, c_res.stdout + c_res.stderr)

            chk = _run_cli("check", str(proj), "--summary")
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            out = json.loads(chk.stdout)
            self.assertTrue(out["ok"])
            self.assertTrue(Path(out["pages"][0]["png"]).is_file())

    def test_board_check_blocks_multi_hue_low_contrast_with_nonzero_exit_and_supports_lint_only(self):
        with tempfile.TemporaryDirectory() as raw:
            proj = Path(raw) / "contrast-cli-proj"
            self.assertEqual(_run_cli("init", str(proj), "--title", "Contrast Gate CLI").returncode, 0)
            working = proj / "slides" / "p01.svg"

            for case_name, bg_hex, fg_hex in (
                ("pale_yellow_on_white", "#FFFFFF", "#FEF08A"),
                ("light_gray_on_white", "#FFFFFF", "#CBD5E1"),
                ("pale_cyan_on_light", "#F1F5F9", "#67E8F9"),
                ("dark_gray_on_dark", "#0C0D11", "#333947"),
            ):
                working.write_text(
                    '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                    f'  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="{bg_hex}"/>\n'
                    f'  <text id="title" data-workbench-id="title" x="96" y="160" font-size="22" font-family="PingFang SC" fill="{fg_hex}">Contrast Gate CLI</text>\n'
                    '  <text id="page_num" data-workbench-id="page_num" data-role="chrome" x="1840" y="1040" text-anchor="end" font-size="14" font-family="Inter" fill="#9CA3AF">01 / 01</text>\n'
                    '</svg>\n',
                    encoding="utf-8",
                )
                lint_res = _run_cli("check", str(proj), "--pages", "p01", "--lint-only", "--summary")
                self.assertNotEqual(lint_res.returncode, 0, f"{case_name} --lint-only should report failure")
                lint_out = json.loads(lint_res.stdout)
                self.assertFalse(lint_out["ok"])
                self.assertTrue(lint_out["lint_only"])
                self.assertIn("LOW_CONTRAST_TEXT", lint_out["pages"][0]["issue_codes"])

                chk_res = _run_cli("check", str(proj), "--summary")
                self.assertNotEqual(chk_res.returncode, 0, f"{case_name} check must exit non-zero")
                chk_out = json.loads(chk_res.stdout)
                self.assertFalse(chk_out["ok"])
                self.assertEqual(chk_out["status"], "fail")
                self.assertIn("LOW_CONTRAST_TEXT", chk_out["pages"][0]["issue_codes"])

    def test_overview_png_loads_cjk_truetype_font(self):
        from render_preview import _load_overview_font, build_overview_png
        from PIL import ImageFont

        font = _load_overview_font(size=15)
        if sys.platform == "darwin":
            self.assertIsInstance(font, ImageFont.FreeTypeFont)

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            slide_png = root / "p01.png"
            slide_png.write_bytes(_png_bytes(64, 36))
            out_png = root / "overview.png"
            canvas = type("CanvasStub", (), {"width": 1920, "height": 1080})()
            written = build_overview_png([("p01", "中文标题渲染测试", slide_png)], out_png, canvas)
            self.assertTrue(Path(written).is_file())
            self.assertGreater(Path(written).stat().st_size, 500)
