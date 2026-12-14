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

    def test_retired_python_geometry_and_aesthetic_heuristics_no_longer_emit_issues(self):
        from check_svg import validate_file

        retired_codes = {
            "LINE_CROSSES_TEXT",
            "TEXT_OVERFLOWS_CONTAINER",
            "TEXT_OVERLAP",
            "OUTSIDE_SAFE_MARGIN",
            "EMOJI_IN_SLIDE_TEXT",
            "TEXT_BELOW_READABILITY_FLOOR",
        }
        with tempfile.TemporaryDirectory() as raw:
            svg = Path(raw) / "creative_ok.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="edge_emoji" x="12" y="42" font-size="10" font-family="PingFang SC" fill="#111111">🎯 10px Edge Emoji</text>\n'
                '  <text id="crossed" x="100" y="200" font-size="28" font-family="PingFang SC" fill="#111111">Underline Creative</text>\n'
                '  <line x1="100" y1="204" x2="260" y2="204" stroke="#E11D48" stroke-width="2"/>\n'
                '  <line x1="140" y1="160" x2="140" y2="230" stroke="#111111" stroke-width="2"/>\n'
                '  <rect x="100" y="280" width="140" height="40" rx="20" fill="#111111"/>\n'
                '  <text id="tight_pill" x="170" y="306" text-anchor="middle" font-size="20" font-family="PingFang SC" fill="#FFFFFF">品牌战略核心词组测试</text>\n'
                '  <text id="overlap_a" x="100" y="420" font-size="28" font-family="PingFang SC" fill="#111111">First Layer</text>\n'
                '  <text id="overlap_b" x="120" y="428" font-size="28" font-family="PingFang SC" fill="#111111">Second Layer</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            for mode in ("读", "讲"):
                rep = validate_file(svg, page_mode=mode)
                codes = {i["code"] for i in rep["issues"]}
                self.assertEqual(codes & retired_codes, set(), f"mode={mode}: {rep['issues']}")
                self.assertEqual(rep["status"], "pass", f"mode={mode}: {rep['issues']}")
                self.assertEqual(rep["summary"], {"errors": 0, "warnings": 0, "infos": 0})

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
            self.assertEqual(
                flagged_targets,
                {
                    "bad_yellow",
                    "bad_gray",
                    "bad_cyan",
                    "bad_pink",
                    "bad_dark_on_dark",
                    "bad_gamma_body",
                    "bad_semibold_19",
                    "bad_large_28",
                },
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
            self.assertEqual(
                contrast_targets,
                {"alpha_fail", "overlay_fail", "grad_right_fail", "named_fail", "hsl_fail"},
                rep["issues"],
            )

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

    def test_de_special_cased_wcag_contrast_exempts_only_declarative_roles_and_fixes_dark_mode_hero_numerals(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)

            # 1) Light canvas: NO personal watermark exemptions, NO 0.22/0.92 band hacks, NO rgb>=216 bright-large-text hacks,
            #    NO English _PRIMARY_COPY_IDS allowlist. ONLY data-role="chrome" | "axis-tick" | "decorative" are exempt.
            light_svg = root / "light_clean.svg"
            light_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text data-workbench-id="wb_cn_title" id="主标题" x="96" y="130" font-size="44" font-weight="700" opacity="0.20" font-family="PingFang SC" fill="#111827">任意中文ID低透明标题</text>\n'
                '  <text id="faded_midband" x="96" y="540" font-size="64" opacity="0.15" font-family="Inter" fill="#111827">MIDBAND</text>\n'
                '  <text id="bright_large_on_white" x="1200" y="520" font-size="120" font-weight="800" font-family="Inter" fill="#F1F5F9">02</text>\n'
                '  <text id="fg_over_bright" x="1210" y="490" font-size="32" font-weight="700" font-family="PingFang SC" fill="#0F172A">前景核心主张</text>\n'
                '  <text id="untagged_author_wm" x="96" y="1036" font-size="13" font-family="PingFang SC" fill="#CBD5E1">阿祖不看 TVC · demyth.info</text>\n'
                '  <text id="untagged_url_wm" x="500" y="1036" font-size="13" font-family="Inter" fill="#CBD5E1">https://demyth.info</text>\n'
                '  <text id="chrome_page" data-role="chrome" x="1824" y="1032" text-anchor="end" font-size="14" font-family="Inter" fill="#9CA3AF">01 / 08</text>\n'
                '  <text id="tick_direct" data-role="axis-tick" x="160" y="880" font-size="14" font-family="Inter" fill="#CBD5E1">0%</text>\n'
                '  <g data-role="axis-tick"><text id="tick_inherited" x="260" y="880" font-size="14" font-family="Inter" fill="#CBD5E1">100%</text></g>\n'
                '  <text id="explicit_decor" data-role="decorative" x="96" y="720" font-size="140" font-weight="800" opacity="0.12" font-family="Inter" fill="#111827">01</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_light = validate_file(light_svg)
            contrast_issues = [i for i in rep_light["issues"] if i["code"] == "LOW_CONTRAST_TEXT"]
            self.assertTrue(all(i["severity"] == "error" for i in contrast_issues), contrast_issues)
            self.assertEqual(
                {i["target"] for i in contrast_issues},
                {"wb_cn_title", "faded_midband", "bright_large_on_white", "untagged_author_wm", "untagged_url_wm"},
                contrast_issues,
            )

            # 2) Dark-mode hero slide: 120px white (#FFFFFF) KPI numeral on dark background passes cleanly,
            #    while dim 120px gray (#1F2937) numeral on dark background fails contrast (no watermark misclassification).
            dark_svg = root / "dark_hero.svg"
            dark_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#0C0D11"/>\n'
                '  <text id="hero_kpi_white" x="120" y="420" font-size="120" font-weight="800" font-family="Inter" fill="#FFFFFF">94.8%</text>\n'
                '  <text id="hero_kpi_dim" x="120" y="640" font-size="120" font-weight="800" font-family="Inter" fill="#1F2937">12.0%</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_dark = validate_file(dark_svg)
            dark_contrast = [i for i in rep_dark["issues"] if i["code"] == "LOW_CONTRAST_TEXT"]
            self.assertEqual([i["target"] for i in dark_contrast], ["hero_kpi_dim"], rep_dark["issues"])

    def test_text_over_earlier_image_downgrades_contrast_to_warning_while_later_or_occluded_image_stays_error(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "dark_photo.png").write_bytes(_png_bytes(400, 200, (0x10, 0x12, 0x18)))

            # 1) White title directly over earlier-z-order <image> + white subtitle over <image> + semi-transparent scrim
            #    -> both downgrade to non-blocking warning noting image backdrop & Visual QA; overall errors == 0!
            photo_hero = root / "photo_hero.svg"
            photo_hero.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <image id="hero_bg" x="80" y="100" width="1200" height="600" preserveAspectRatio="xMidYMid slice" href="dark_photo.png"/>\n'
                '  <text data-workbench-id="wb_photo_title" id="photo_title" x="140" y="260" font-size="48" font-weight="700" font-family="PingFang SC" fill="#FFFFFF">Photo Hero Headline</text>\n'
                '  <rect x="80" y="420" width="1200" height="280" fill="#000000" fill-opacity="0.30"/>\n'
                '  <text id="scrim_body" x="140" y="540" font-size="20" font-family="PingFang SC" fill="#FFFFFF">Subtitle Over Photo Scrim</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_hero = validate_file(photo_hero)
            self.assertEqual(rep_hero["status"], "warning", rep_hero["issues"])
            self.assertEqual(rep_hero["summary"]["errors"], 0, rep_hero["issues"])
            contrast_warns = [i for i in rep_hero["issues"] if i["code"] == "LOW_CONTRAST_TEXT"]
            self.assertEqual({i["target"] for i in contrast_warns}, {"wb_photo_title", "scrim_body"}, contrast_warns)
            for item in contrast_warns:
                self.assertEqual(item["severity"], "warning", item)
                self.assertIn("Visual QA", item["message"])
                self.assertTrue(item["detail"].get("over_image_backdrop"), item)

            # 2) Text drawn BEFORE <image> (later z-order image) OR text over a fully opaque <rect> drawn on top of <image>
            #    MUST remain a hard error!
            strict_cases = root / "photo_zorder_strict.svg"
            strict_cases.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="before_img_fail" x="140" y="220" font-size="32" font-family="PingFang SC" fill="#FFFFFF">Drawn Before Photo</text>\n'
                '  <image id="late_photo" x="80" y="100" width="1200" height="600" preserveAspectRatio="xMidYMid slice" href="dark_photo.png"/>\n'
                '  <rect x="120" y="360" width="520" height="160" fill="#FFFFFF"/>\n'
                '  <text id="opaque_card_fail" x="160" y="450" font-size="24" font-family="PingFang SC" fill="#E5E7EB">Occluded Card Bad Gray</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_strict = validate_file(strict_cases)
            self.assertEqual(rep_strict["status"], "fail", rep_strict["issues"])
            strict_errs = [i for i in rep_strict["issues"] if i["code"] == "LOW_CONTRAST_TEXT" and i["severity"] == "error"]
            self.assertEqual({i["target"] for i in strict_errs}, {"before_img_fail", "opaque_card_fail"}, rep_strict["issues"])

    def test_canvas_bounds_checks_flag_elements_with_stable_targets(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            svg = Path(raw) / "bounds.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <rect data-workbench-id="wb_rect_oob" id="rect_oob" x="1800" y="500" width="200" height="80" fill="#E5E7EB"/>\n'
                '  <text id="txt_anchor_oob" x="1960" y="220" font-size="24" font-family="PingFang SC" fill="#111111">锚点越界</text>\n'
                '  <text id="txt_oob" x="1750" y="650" font-size="24" font-family="PingFang SC" fill="#111111">九个中文字超出右边界</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep = validate_file(svg)
            oob_rect = [i for i in rep["issues"] if i["code"] == "OUT_OF_BOUNDS"]
            oob_txt = {i["target"]: i for i in rep["issues"] if i["code"] == "TEXT_OUT_OF_BOUNDS"}
            self.assertEqual([i["target"] for i in oob_rect], ["wb_rect_oob"], rep["issues"])
            self.assertEqual(oob_rect[0]["severity"], "error")
            self.assertEqual(set(oob_txt), {"txt_anchor_oob", "txt_oob"}, rep["issues"])
            self.assertEqual(oob_txt["txt_anchor_oob"]["severity"], "error", oob_txt)
            self.assertEqual(oob_txt["txt_oob"]["severity"], "warning", oob_txt)

            # Estimated-width-only text overflow (anchor inside canvas) emits non-blocking warning
            est_only = Path(raw) / "est_only.svg"
            est_only.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="txt_est" x="1750" y="650" font-size="24" font-family="PingFang SC" fill="#111111">九个中文字超出右边界</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_est = validate_file(est_only)
            self.assertEqual(rep_est["status"], "warning", rep_est["issues"])
            self.assertEqual(rep_est["summary"]["errors"], 0, rep_est["issues"])
            self.assertEqual(rep_est["summary"]["warnings"], 1, rep_est["issues"])

    def test_undefined_css_var_images_font_weight_markers_filters_and_generic_font(self):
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
                '  <text id="t_compat" x="80" y="120" font-size="28" font-family="sans-serif" font-weight="ultra-bold" fill="var(--ink)">🎯 Emoji Title</text>\n'
                '  <text id="t_fb" class="bad" x="80" y="200" font-size="24" font-family="PingFang SC">Missing Var Fallback</text>\n'
                '  <text id="t_bare" x="80" y="260" font-size="24" font-family="PingFang SC" fill="var(--no-fallback)">Missing Var Bare</text>\n'
                '  <line id="l_arr" x1="80" y1="320" x2="300" y2="320" stroke="#111111" stroke-width="2" marker-end="url(#arr)"/>\n'
                '  <image id="img_bad" x="80" y="400" width="300" height="200" preserveAspectRatio="none" href="does_not_exist.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep = validate_file(svg)
            codes = {i["code"] for i in rep["issues"]}
            self.assertNotIn("EMOJI_IN_SLIDE_TEXT", codes)
            for expected in (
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
            self.assertEqual(len(undef), 1, undef)
            self.assertEqual(undef[0]["detail"]["token"], "--no-fallback")
            self.assertEqual(undef[0]["target"], "t_bare")

    def test_shared_css_color_parsing_across_check_and_template_contrast_and_fingerprint(self):
        import shutil
        from check_svg import validate_file, validator_fingerprint
        from template_ops import contrast_ratio

        # WCAG contrast_ratio agrees across hex, CSS4 rgb/hsl, and standard CSS named colors
        self.assertAlmostEqual(contrast_ratio("#000000", "#FFFFFF"), 21.0, places=2)
        self.assertAlmostEqual(contrast_ratio("black", "white"), 21.0, places=2)
        self.assertAlmostEqual(contrast_ratio("red", "#FFFFFF"), contrast_ratio("#FF0000", "#FFFFFF"), places=4)
        self.assertAlmostEqual(contrast_ratio("rgb(0 0 0 / 100%)", "hsl(0 0% 100%)"), 21.0, places=2)
        self.assertAlmostEqual(contrast_ratio("rebeccapurple", "#FFFFFF"), contrast_ratio("#663399", "#FFFFFF"), places=4)

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            svg = root / "named_css4.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="white"/>\n'
                '  <text id="ok_rebecca" x="100" y="140" font-size="24" font-family="PingFang SC" fill="rebeccapurple">High Contrast Purple</text>\n'
                '  <text id="bad_papaya" x="100" y="220" font-size="24" font-family="PingFang SC" fill="papayawhip">Invisible Papaya</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep = validate_file(svg)
            low_targets = {i["target"] for i in rep["issues"] if i["code"] == "LOW_CONTRAST_TEXT"}
            self.assertEqual(low_targets, {"bad_papaya"}, rep["issues"])

            # validator_fingerprint must change when lib/css_color.py changes
            fake_scripts = root / "scripts"
            shutil.copytree(SCRIPTS_DIR / "lib", fake_scripts / "lib")
            for fname in ("check_svg.py", "copy_audit.py"):
                shutil.copy2(SCRIPTS_DIR / fname, fake_scripts / fname)
            css_color_copy = fake_scripts / "lib" / "css_color.py"
            self.assertTrue(css_color_copy.is_file(), "Expected shared lib/css_color.py module")
            fp1 = validator_fingerprint(fake_scripts)
            css_color_copy.write_text(css_color_copy.read_text(encoding="utf-8") + "\n# touch\n", encoding="utf-8")
            fp2 = validator_fingerprint(fake_scripts)
            self.assertNotEqual(fp1, fp2)

    def test_css_var_fallbacks_resolve_cleanly_and_inline_style_does_not_double_report(self):
        import xml.etree.ElementTree as ET
        from check_svg import validate_file
        from lib.svg_style_inline import expand_for_inline

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)

            # 1) Legal var(--token, fallback) expressions (hex, rgba() with parens, nested var(), defined with unused fallback)
            #    resolve cleanly with zero UNDEFINED_CSS_VAR; resolved fallback participates in WCAG contrast.
            valid_svg = root / "fallbacks.svg"
            valid_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <defs><style>:root { --ink: #111827; }</style></defs>\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="fb_hex" x="100" y="120" font-size="24" font-family="PingFang SC" fill="var(--missing-1, #111827)">Hex Fallback</text>\n'
                '  <text id="fb_rgba" x="100" y="180" font-size="24" font-family="PingFang SC" fill="var(--missing-2, rgba(17, 24, 39, 0.95))">RGBA Fallback</text>\n'
                '  <text id="fb_nested" x="100" y="240" font-size="24" font-family="PingFang SC" fill="var(--missing-a, var(--missing-b, #0F172A))">Nested Fallback</text>\n'
                '  <text id="fb_defined" x="100" y="300" font-size="24" font-family="PingFang SC" fill="var(--ink, var(--unused-missing))">Defined Primary</text>\n'
                '  <text id="fb_inline_low" x="100" y="360" font-size="24" font-family="PingFang SC" style="fill: var(--missing-3, #CBD5E1)">Low Contrast Fallback</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_valid = validate_file(valid_svg)
            self.assertEqual([i for i in rep_valid["issues"] if i["code"] == "UNDEFINED_CSS_VAR"], [], rep_valid["issues"])
            low_contrast = [i for i in rep_valid["issues"] if i["code"] == "LOW_CONTRAST_TEXT"]
            self.assertEqual([i["target"] for i in low_contrast], ["fb_inline_low"], rep_valid["issues"])

            # expand_for_inline also resolves all legal fallbacks cleanly
            tree_ok = ET.fromstring(valid_svg.read_text(encoding="utf-8"))
            expand_for_inline(tree_ok, raw_svg_text=valid_svg.read_text(encoding="utf-8"))
            by_id = {n.get("id"): n for n in tree_ok.iter() if n.get("id")}
            self.assertEqual(by_id["fb_hex"].get("fill"), "#111827")
            self.assertEqual(by_id["fb_rgba"].get("fill"), "rgba(17, 24, 39, 0.95)")
            self.assertEqual(by_id["fb_nested"].get("fill"), "#0F172A")
            self.assertEqual(by_id["fb_defined"].get("fill"), "#111827")
            self.assertEqual(by_id["fb_inline_low"].get("fill"), "#CBD5E1")

            # 2) Inline style="fill: var(--missing)" reports ONCE (on fill, NOT duplicated on style)
            #    and chained var(--a, var(--b)) with both undefined reports ONCE for --b.
            bad_svg = root / "undef_inline.svg"
            bad_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="t_inline_missing" x="100" y="140" font-size="24" font-family="PingFang SC" style="fill: var(--missing-inline)">Inline Missing</text>\n'
                '  <text id="t_chained_missing" x="100" y="220" font-size="24" font-family="PingFang SC" fill="var(--a-miss, var(--b-miss))">Chained Missing</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_bad = validate_file(bad_svg)
            undef_issues = [i for i in rep_bad["issues"] if i["code"] == "UNDEFINED_CSS_VAR"]
            self.assertEqual(len(undef_issues), 2, undef_issues)
            by_target = {i["target"]: i for i in undef_issues}
            self.assertEqual(set(by_target), {"t_inline_missing", "t_chained_missing"})
            self.assertEqual(by_target["t_inline_missing"]["detail"]["attribute"], "fill")
            self.assertEqual(by_target["t_inline_missing"]["detail"]["token"], "--missing-inline")
            self.assertEqual(by_target["t_chained_missing"]["detail"]["attribute"], "fill")
            self.assertEqual(by_target["t_chained_missing"]["detail"]["token"], "--b-miss")

            # expand_for_inline also does not duplicate style= alongside fill=
            tree_bad = ET.fromstring(bad_svg.read_text(encoding="utf-8"))
            with self.assertRaises(ValueError) as ctx:
                expand_for_inline(tree_bad, raw_svg_text=bad_svg.read_text(encoding="utf-8"))
            err_msg = str(ctx.exception)
            self.assertIn("fill='var(--missing-inline)'", err_msg)
            self.assertNotIn("style=", err_msg)

    def test_malformed_xml_canvas_numeric_equivalence_security_and_image_path_traversal(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)

            # 1) Malformed XML emits structured INVALID_XML error instead of raising ET.ParseError
            for name, bad_xml in (
                ("unclosed.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080"><text>unclosed</svg>'),
                ("unescaped_amp.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080"><text>A & B</text></svg>'),
                ("empty.svg", ""),
                ("not_svg.svg", "<html><body>hello</body></html>"),
            ):
                p = root / name
                p.write_text(bad_xml, encoding="utf-8")
                rep = validate_file(p)
                self.assertEqual(rep["status"], "fail", f"{name}: {rep}")
                self.assertEqual(rep["summary"]["errors"], 1, f"{name}: {rep}")
                self.assertEqual(rep["issues"][0]["code"], "INVALID_XML", f"{name}: {rep}")
                self.assertEqual(rep["issues"][0]["severity"], "error", f"{name}: {rep}")

            # 2) Root width/height/viewBox numeric equivalence
            equiv_svg = root / "equiv.svg"
            equiv_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920px" height="1080.0" viewBox="0, 0, 1920.0, 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="ok_txt" x="80" y="120" font-size="32" font-family="PingFang SC" fill="#111827">Numeric Equiv</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_equiv = validate_file(equiv_svg)
            self.assertEqual(rep_equiv["status"], "pass", rep_equiv["issues"])

            bad_canvas = root / "bad_canvas.svg"
            bad_canvas.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="1080" viewBox="10 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text x="80" y="120" font-size="32" font-family="PingFang SC" fill="#111827">Bad Canvas</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_bad_canvas = validate_file(bad_canvas)
            bad_canvas_codes = {i["code"] for i in rep_bad_canvas["issues"] if i["severity"] == "error"}
            self.assertIn("INVALID_CANVAS_SIZE", bad_canvas_codes)
            self.assertIn("INVALID_VIEWBOX", bad_canvas_codes)

            # 3) Security: <script>, javascript: hrefs, and on* event handlers blocked everywhere (including inside data-slot-export="image")
            sec_svg = root / "security.svg"
            sec_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF" onload="alert(1)"/>\n'
                '  <script id="evil_script">alert(1)</script>\n'
                '  <a id="js_link" href="javascript:alert(1)"><text x="80" y="120" font-size="24" font-family="PingFang SC" fill="#111111">Link</text></a>\n'
                '  <g data-slot-id="fx_1" data-slot-export="image">\n'
                '    <rect data-workbench-id="wb_click" id="inner_rect" x="100" y="200" width="200" height="100" fill="#111827" onclick="evil()"/>\n'
                '    <script id="inner_script">console.log(1)</script>\n'
                '  </g>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_sec = validate_file(sec_svg)
            self.assertEqual(rep_sec["status"], "fail")
            script_targets = {i["target"] for i in rep_sec["issues"] if i["code"] == "PROHIBITED_SCRIPT" and i["severity"] == "error"}
            handler_targets = {i["target"] for i in rep_sec["issues"] if i["code"] == "PROHIBITED_EVENT_HANDLER" and i["severity"] == "error"}
            self.assertEqual(script_targets, {"evil_script", "js_link", "inner_script"}, rep_sec["issues"])
            self.assertEqual(handler_targets, {"bg", "wb_click"}, rep_sec["issues"])

            # 4) Image path traversal escaping project root (and standalone dir) is blocked even when target exists on disk
            (root / "secret.png").write_bytes(_png_bytes(40, 20))
            proj = root / "board_proj"
            (proj / "_internal").mkdir(parents=True)
            (proj / "_internal" / "manifest.json").write_text(json.dumps({"canvas": {"width": 1920, "height": 1080}}), encoding="utf-8")
            (proj / "_internal" / "uploads").mkdir(parents=True)
            (proj / "_internal" / "uploads" / "ok.png").write_bytes(_png_bytes(40, 20))
            (proj / "slides").mkdir(parents=True)
            trav_svg = proj / "slides" / "p01.svg"
            trav_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <image id="ok_img" x="80" y="80" width="200" height="100" preserveAspectRatio="xMidYMid meet" href="../_internal/uploads/ok.png"/>\n'
                '  <image data-workbench-id="wb_escape" id="esc_img" x="320" y="80" width="200" height="100" preserveAspectRatio="xMidYMid meet" href="../../secret.png"/>\n'
                '  <g data-slot-export="image">\n'
                '    <image id="slot_escape" x="560" y="80" width="200" height="100" preserveAspectRatio="xMidYMid meet" href="../../secret.png"/>\n'
                '  </g>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_trav = validate_file(trav_svg)
            self.assertEqual(rep_trav["status"], "fail")
            trav_issues = [i for i in rep_trav["issues"] if i["code"] == "IMAGE_PATH_TRAVERSAL" and i["severity"] == "error"]
            self.assertEqual({i["target"] for i in trav_issues}, {"wb_escape", "slot_escape"}, rep_trav["issues"])

            # Standalone SVG without project root confines to svg directory
            sub_dir = root / "standalone"
            sub_dir.mkdir()
            standalone_svg = sub_dir / "slide.svg"
            standalone_svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <image id="stand_escape" x="80" y="80" width="200" height="100" preserveAspectRatio="xMidYMid meet" href="../secret.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_stand = validate_file(standalone_svg)
            stand_trav = [i for i in rep_stand["issues"] if i["code"] == "IMAGE_PATH_TRAVERSAL"]
            self.assertEqual([i["target"] for i in stand_trav], ["stand_escape"], rep_stand["issues"])

    def test_drawingml_redlines_block_ordinary_elements_but_exempt_image_export_slot_subtrees(self):
        from check_svg import validate_file

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)

            # 1) Ordinary elements hit every DrawingML hard error with stable data-workbench-id / id targets
            ordinary_bad = root / "ordinary_bad.svg"
            ordinary_bad.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <defs>\n'
                '    <filter id="f_bad"><feGaussianBlur stdDeviation="2"/></filter>\n'
                '    <marker id="m_bad" markerWidth="10" markerHeight="10"><path d="M0,0 L10,5 L0,10 z"/></marker>\n'
                '    <mask id="k_bad"><rect x="0" y="0" width="200" height="200" fill="#FFFFFF"/></mask>\n'
                '    <g id="sym_bad"><rect x="0" y="0" width="20" height="20" fill="#111111"/></g>\n'
                '  </defs>\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <rect data-workbench-id="wb_filt" id="r_filt" x="80" y="80" width="120" height="60" fill="#4F46E5" filter="url(#f_bad)"/>\n'
                '  <line id="l_mark" x1="80" y1="180" x2="240" y2="180" stroke="#111111" stroke-width="2" marker-end="url(#m_bad)"/>\n'
                '  <rect id="r_mask" x="80" y="220" width="120" height="60" fill="#4F46E5" mask="url(#k_bad)"/>\n'
                '  <foreignObject id="fo_bad" x="80" y="300" width="120" height="60"><div xmlns="http://www.w3.org/1999/xhtml">hi</div></foreignObject>\n'
                '  <use id="use_bad" href="#sym_bad" x="80" y="380"/>\n'
                '  <rect id="r_anim" x="80" y="420" width="60" height="40" fill="#111111"><animate id="anim_bad" attributeName="x" from="80" to="160" dur="1s"/></rect>\n'
                '  <rect data-workbench-id="wb_rot" id="r_rot" x="300" y="80" width="100" height="60" fill="#111111" transform="rotate(15 350 110)"/>\n'
                '  <text data-workbench-id="wb_tlen" id="t_len" x="300" y="220" font-size="24" font-family="PingFang SC" fill="#111111" textLength="180" lengthAdjust="spacing">Stretched</text>\n'
                '  <text id="t_wt" x="300" y="280" font-size="24" font-family="PingFang SC" font-weight="550" fill="#111111">Bad Weight</text>\n'
                '  <text id="t_gen" x="300" y="340" font-size="24" font-family="sans-serif" fill="#111111">Generic Font</text>\n'
                '  <text id="t_nofill" x="300" y="400" font-size="24" font-family="PingFang SC">Missing Fill</text>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_bad = validate_file(ordinary_bad)
            self.assertEqual(rep_bad["status"], "fail")
            by_code = {}
            for issue in rep_bad["issues"]:
                if issue["severity"] == "error":
                    by_code.setdefault(issue["code"], set()).add(issue["target"])
            self.assertIn("wb_filt", by_code.get("PROHIBITED_FILTER", set()))
            self.assertIn("l_mark", by_code.get("PROHIBITED_MARKER", set()))
            self.assertIn("r_mask", by_code.get("PROHIBITED_MASK", set()))
            self.assertIn("fo_bad", by_code.get("PROHIBITED_FOREIGNOBJECT", set()))
            self.assertIn("use_bad", by_code.get("PROHIBITED_USE", set()))
            self.assertIn("anim_bad", by_code.get("PROHIBITED_ANIMATE", set()))
            self.assertIn("wb_rot", by_code.get("PROHIBITED_TRANSFORM", set()))
            self.assertIn("wb_tlen", by_code.get("PROHIBITED_TEXTLENGTH", set()))
            self.assertIn("wb_tlen", by_code.get("PROHIBITED_LENGTHADJUST", set()))
            self.assertIn("t_wt", by_code.get("INVALID_FONT_WEIGHT", set()))
            self.assertIn("t_gen", by_code.get("GENERIC_FONT_FAMILY", set()))
            self.assertIn("t_nofill", by_code.get("MISSING_FILL", set()))

            # 2) Descendants of <g data-slot-export="image"> (plus top-level <defs> referenced exclusively by it)
            #    pass daily check without triggering DrawingML-only syntax errors.
            slot_ok = root / "slot_image_ok.svg"
            slot_ok.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <defs>\n'
                '    <filter id="fx_blur"><feGaussianBlur stdDeviation="3"/></filter>\n'
                '    <marker id="fx_arr" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#4F46E5"/></marker>\n'
                '    <mask id="fx_mask"><rect x="100" y="200" width="400" height="200" fill="#FFFFFF" transform="rotate(5 300 300)"/></mask>\n'
                '    <g id="fx_icon"><rect x="0" y="0" width="24" height="24" fill="#4F46E5" transform="rotate(45 12 12)"/></g>\n'
                '  </defs>\n'
                '  <rect id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="outer_title" x="80" y="120" font-size="40" font-weight="700" font-family="PingFang SC" fill="#111827">Editable Outer Title</text>\n'
                '  <g data-slot-id="fx_01" data-slot-export="image">\n'
                '    <rect id="s_filt" x="120" y="240" width="320" height="180" rx="16" fill="#EEF2FF" filter="url(#fx_blur)" transform="rotate(-6 280 330)"/>\n'
                '    <line id="s_arr" x1="160" y1="480" x2="420" y2="480" stroke="#4F46E5" stroke-width="3" marker-end="url(#fx_arr)"/>\n'
                '    <rect id="s_mask" x="520" y="240" width="240" height="160" fill="#DBEAFE" mask="url(#fx_mask)"/>\n'
                '    <use id="s_use" href="#fx_icon" x="560" y="450"/>\n'
                '    <foreignObject id="s_fo" x="820" y="240" width="200" height="80"><div xmlns="http://www.w3.org/1999/xhtml">HTML</div></foreignObject>\n'
                '    <rect id="s_anim" x="820" y="360" width="80" height="40" fill="#4F46E5"><animate attributeName="opacity" from="0.5" to="1" dur="1s"/></rect>\n'
                '    <text id="s_txt" x="160" y="330" font-size="24" font-family="PingFang SC" font-weight="550" fill="#1E1B4B" textLength="160" lengthAdjust="spacing">Slot Text</text>\n'
                '    <text id="s_rot_txt" x="0" y="0" font-size="20" font-family="PingFang SC" fill="#111827" transform="rotate(-90) translate(-600 900)">Rotated Inside Slot</text>\n'
                '  </g>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_ok = validate_file(slot_ok)
            self.assertEqual(rep_ok["status"], "pass", rep_ok["issues"])
            self.assertEqual(rep_ok["summary"]["errors"], 0, rep_ok["issues"])

            # 3) Shared <filter> used by both image-export slot and an ordinary element still fails on ordinary element
            mixed = root / "mixed_filter.svg"
            mixed.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <defs><filter id="shared_f"><feGaussianBlur stdDeviation="2"/></filter></defs>\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <rect id="outer_offender" x="80" y="80" width="200" height="100" fill="#4F46E5" filter="url(#shared_f)"/>\n'
                '  <g data-slot-export="image"><rect id="inner_ok" x="400" y="80" width="200" height="100" fill="#4F46E5" filter="url(#shared_f)"/></g>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_mixed = validate_file(mixed)
            filt_targets = {i["target"] for i in rep_mixed["issues"] if i["code"] == "PROHIBITED_FILTER"}
            self.assertIn("outer_offender", filt_targets, rep_mixed["issues"])
            self.assertNotIn("inner_ok", filt_targets, rep_mixed["issues"])

            # 4) Non-DrawingML invariants (GENERIC_FONT_FAMILY, MISSING_FILL, UNDEFINED_CSS_VAR, IMAGE_STRETCHED)
            #    remain active inside <g data-slot-export="image">.
            slot_non_dml = root / "slot_non_dml.svg"
            slot_non_dml.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <g data-slot-export="image">\n'
                '    <text id="s_gen" x="120" y="200" font-size="24" font-family="sans-serif" fill="#111111">Generic</text>\n'
                '    <text id="s_nofill" x="120" y="260" font-size="24" font-family="PingFang SC">NoFill</text>\n'
                '    <rect id="s_undef" x="120" y="300" width="100" height="60" fill="var(--not-defined)"/>\n'
                '  </g>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            rep_non_dml = validate_file(slot_non_dml)
            non_dml_codes = {i["code"] for i in rep_non_dml["issues"] if i["severity"] == "error"}
            for expected in ("GENERIC_FONT_FAMILY", "MISSING_FILL", "UNDEFINED_CSS_VAR"):
                self.assertIn(expected, non_dml_codes, rep_non_dml["issues"])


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

            # 2) Purely additive chart data label (82% -> 85% while 82% stays in body) emits COPY_ADDED_TEXT warning
            svg.write_text(matched_svg.replace(">82%</text>", ">85%</text>"), encoding="utf-8")
            chart_res = audit_copy(root, page, svg)
            self.assertEqual(chart_res["status"], "warning", chart_res)
            self.assertIn("COPY_ADDED_TEXT", [i["code"] for i in chart_res["issues"]])
            self.assertTrue(any("85%" in s["text"] for s in chart_res["added_text"]), chart_res)

            # 3) Added prose + missing baseline sentence -> both COPY_ADDED_TEXT & COPY_MISSING_FROM_SVG
            svg.write_text(
                matched_svg
                .replace("核心网关 API Gateway 稳定支撑", "未确认的新增文案")
                .replace("82% 营收。", "82% 营收。"),
                encoding="utf-8",
            )
            both_res = audit_copy(root, page, svg)
            codes = {i["code"] for i in both_res["issues"]}
            self.assertIn("COPY_ADDED_TEXT", codes)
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
            pages_json = root / "pages.json"
            pages_json.write_text(
                json.dumps(
                    {
                        "project": "Deck",
                        "pages": [
                            {"title": "Slide One", "content": "Alpha"},
                            {"title": "Slide Two", "content": "Beta"},
                            {"title": "Slide Three", "content": "Gamma"},
                            {"title": "Slide Four", "content": "Delta"},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proj = root / "multi-proj"
            init_res = _run_cli("init", str(proj), "--source", str(pages_json))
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

            # 3) Valid text & asset, but adds SVG hard error (generic font) -> check fails with exit 1 & renders PNG for Visual QA
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <text id="title" data-workbench-id="title" x="80" y="120" font-size="40" font-family="PingFang SC" fill="#111827">Human Locked Title</text>\n'
                '  <text id="bad_font" data-workbench-id="bad_font" x="80" y="180" font-size="24" font-family="sans-serif" fill="#111827">Blocked Font</text>\n'
                '  <image id="hero" data-workbench-id="hero" x="80" y="220" width="400" height="300" preserveAspectRatio="xMidYMid slice" href="../_internal/uploads/new.png"/>\n'
                '</svg>\n',
                encoding="utf-8",
            )
            bad_svg = _run_cli("check", str(proj), "--summary")
            self.assertNotEqual(bad_svg.returncode, 0)
            bad_svg_out = json.loads(bad_svg.stdout)
            self.assertFalse(bad_svg_out["ok"])
            self.assertIn("GENERIC_FONT_FAMILY", bad_svg_out["pages"][0]["issue_codes"])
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

            photo = proj / "_internal" / "uploads" / "dark_bg.png"
            photo.parent.mkdir(parents=True, exist_ok=True)
            photo.write_bytes(_png_bytes(400, 200, (0x10, 0x12, 0x18)))
            working = proj / "slides" / "p01.svg"
            working.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="1080" viewBox="0 0 1920 1080">\n'
                '  <rect id="bg" data-workbench-id="bg" x="0" y="0" width="1920" height="1080" fill="#FFFFFF"/>\n'
                '  <image id="hero_photo" data-workbench-id="hero_photo" x="80" y="120" width="800" height="400" preserveAspectRatio="xMidYMid slice" href="../_internal/uploads/dark_bg.png"/>\n'
                '  <text id="title" data-workbench-id="title" x="120" y="260" font-size="36" font-family="PingFang SC" fill="#FFFFFF">Lint Title</text>\n'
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
            self.assertIn("LOW_CONTRAST_TEXT", warn_out["pages"][0]["issue_codes"])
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

            apply_res = _run_cli("theme", "apply", str(proj), "--theme-id", "soft-bento")
            self.assertEqual(apply_res.returncode, 0, apply_res.stdout + apply_res.stderr)

            diag_spec = root / "diag.json"
            diag_spec.write_text(
                json.dumps(
                    {
                        "slot_id": "arch_01",
                        "engine": "diagram",
                        "mode": "anchored",
                        "nodes": [
                            {"id": "a", "role": "accent", "shape": "pill", "cx": 400, "cy": 380, "w": 280, "h": 96, "label": "Input"},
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

    def test_check_parses_each_page_svg_once_without_copy_audit_reparse(self):
        from unittest.mock import patch
        import check_svg
        import copy_audit

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            src_json = base / "pages.json"
            src_json.write_text(
                json.dumps(
                    {
                        "project": "Single Parse Deck",
                        "pages": [
                            {
                                "title": "单次解析验证标题",
                                "content": "确认基线正文一句。",
                                "copy_confirmed": True,
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            proj = base / "single-parse-proj"
            res_init = _run_cli("init", str(proj), "--source", str(src_json))
            self.assertEqual(res_init.returncode, 0, res_init.stdout + res_init.stderr)

            with patch.object(copy_audit.ET, "parse", side_effect=AssertionError("copy_audit must not re-parse SVG")):
                lint_rep = check_svg.check_pages(proj, lint_only=True)
                self.assertTrue(lint_rep["ok"], lint_rep)
                self.assertEqual(lint_rep["pages"][0]["copy_audit"]["status"], "matched")

                full_rep = check_svg.check_pages(proj)
                self.assertTrue(full_rep["ok"], full_rep)
                self.assertEqual(full_rep["pages"][0]["copy_audit"]["status"], "matched")
