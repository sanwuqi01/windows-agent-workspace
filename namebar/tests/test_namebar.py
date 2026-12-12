from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "namebar"
sys.path.insert(0, str(MODULE))

import namebar
import namebar_track
from namebar_track import inject_namebar_track
import paths

ORIGINAL_STYLES = {
    "vertical_upright_name_left", "vertical_upright_name_right", "horizontal_blue",
    "horizontal_white", "horizontal_duotone",
}
PAIRED_STYLES = {f"{layout}_{style}" for layout in ("horizontal", "vertical")
                 for style in ("jade", "paper", "cinema")}
DOCTOR = {"name": " 李明 ", "org": "广济医疗", "title": "副主任医师"}
DOCTOR_ARGS = ["--name", DOCTOR["name"], "--org", DOCTOR["org"], "--title", DOCTOR["title"]]


def run_script(script: Path, *args) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, str(script), *map(str, args)], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", check=False)


def write_json(path: Path, value) -> Path:
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8", newline="\n")
    return path


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def managed(draft: dict) -> list:
    return [track for track in draft["tracks"] if track.get("namebar_managed") is True]


class NamebarTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="namebar-tests-")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()

    def cli(self, *args, error=None):
        result = run_script(MODULE / "cli.py", *args)
        if error is not None:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn(error, result.stderr)
            return result
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def symlink(self, link: Path, target: Path, *, directory=False):
        try:
            link.symlink_to(target, target_is_directory=directory)
        except (NotImplementedError, OSError) as exc:
            self.skipTest(f"该测试环境无法创建符号链接：{exc}")


class RenderTests(NamebarTestCase):
    def test_list_styles_and_check(self):
        result = self.cli("list-styles")
        self.assertEqual(result["default"], "vertical_upright_name_left")
        self.assertEqual({row["id"] for row in result["styles"]}, ORIGINAL_STYLES | PAIRED_STYLES)
        spec = write_json(self.work / "spec.json", DOCTOR)
        checked = self.cli("check", "--spec", spec)
        self.assertEqual(checked["preset"], result["default"])
        self.assertEqual((checked["name_size"], checked["details_size"]), (88, 36))
        self.assertTrue(Path(checked["font_heavy"]).is_file())
        self.cli("check", "--spec", spec, "--name", "李明", error="择一")

    def test_five_styles_rgba_geometry_colors_and_logo(self):
        for preset in ORIGINAL_STYLES:
            with self.subTest(preset=preset):
                output = self.work / f"{preset}.png"
                self.cli("render", *DOCTOR_ARGS, "--preset", preset, "--out", output)
                with Image.open(output) as image:
                    self.assertEqual((image.format, image.mode, image.size), ("PNG", "RGBA", (1080, 1920)))
                    alpha = image.getchannel("A")
                    for point in ((0, 0), (0, 1919), (1079, 0), (1079, 1919)):
                        self.assertEqual(alpha.getpixel(point), 0)
                    self.assertIsNone(alpha.crop((340, 740, 740, 1220)).getbbox())
                    self.assertIsNone(alpha.crop((0, 1560, 1080, 1920)).getbbox())
                    if preset.startswith("vertical"):
                        left, top, right, bottom = alpha.getbbox()
                        self.assertLessEqual(bottom - top, 460)
                        self.assertLessEqual(right, 340)
                        self.assertGreater(alpha.getpixel((62, 745)), 0)  # soft edge outside the card
                        self.assertLess(alpha.getpixel((62, 745)), 60)
                        self.assertGreater(image.getpixel((76, 620))[0], image.getpixel((76, 900))[0])
                        center = 132 if preset.endswith("_left") else 248
                        logo = image.crop((center - 29, 579, center + 29, 637))
                        name_region = (center - 47, 654, center + 47, 926)
                        name_crop = image.crop(name_region)
                        self.assertIn((14, 48, 70, 255),
                                      {color for _, color in name_crop.getcolors(name_crop.width * name_crop.height)})
                    else:
                        self.assertEqual(alpha.getbbox(), (66, 1222, 832, 1434))
                        logo = image.crop((92, 1272, 204, 1384))
                        scheme = {"horizontal_blue": (22, 103, 201), "horizontal_white": (255, 255, 255),
                                  "horizontal_duotone": (19, 26, 38)}
                        self.assertEqual(image.getpixel((755, 1325)), (*scheme[preset], 255))
                        if preset == "horizontal_duotone":
                            self.assertEqual(image.getpixel((230, 1328)), (22, 103, 201, 255))
                            rule = image.getpixel((243, 1328))
                            self.assertEqual((rule[0], rule[2], rule[3]), (255, 0, 255))
                            self.assertLessEqual(abs(rule[1] - 196), 3)
                    colors = {color for _, color in logo.getcolors(logo.width * logo.height)}
                    self.assertIn((1, 172, 187, 255), colors)
                    self.assertIn((255, 241, 0, 255), colors)

    def test_paired_styles_fit_maximum_fields_and_keep_screen_safe(self):
        for preset in sorted(PAIRED_STYLES):
            with self.subTest(preset=preset):
                out = self.work / f"{preset}.png"
                self.cli("render", "--name", "欧阳海宁", "--org", "广" * 12, "--title", "医" * 12,
                         "--order", "title_first", "--preset", preset, "--out", out)
                style = namebar.select_style(preset)
                with Image.open(out) as image:
                    self.assertEqual((image.mode, image.size), ("RGBA", (1080, 1920)))
                    alpha = image.getchannel("A")
                    self.assertIsNone(alpha.crop((340, 740, 740, 1220)).getbbox())
                    self.assertIsNone(alpha.crop((0, 1560, 1080, 1920)).getbbox())
                    for section in ("logo", "name", "details"):
                        x, y, w, h = style[section]["box"]
                        self.assertEqual(alpha.crop((x, y, x + w, y + h)).getextrema()[1], 255)
                    if "feather" in style["card"]:
                        x, y, w, h = style["card"]["box"]
                        self.assertEqual(alpha.getpixel((x, y + h // 2)), style["card"]["opacity"])
                        self.assertEqual(alpha.getpixel((x + w - 1, y + h // 2)), 0)

    def test_horizontal_rows_preserve_order_and_check_both_regions(self):
        for preset in ("horizontal_jade", "horizontal_paper"):
            raw = read_json(MODULE / "styles" / f"{preset}.json")
            style = namebar.select_style(preset)
            spec = namebar.validate_spec({**DOCTOR, "preset": preset, "order": "title_first"})
            _, rows = namebar.prepare_layout(spec, style, namebar.resolve_font(style["name"].get("font", "heavy")),
                                             namebar.resolve_font("regular"))
            self.assertEqual([run[0] for run in rows.runs], [DOCTOR["title"], DOCTOR["org"]])
            raw["details"]["second_box"] = raw["name"]["box"]
            with self.assertRaisesRegex(ValueError, "不得重叠"):
                namebar._validate_style(raw)

    def test_crop_and_double_resolution(self):
        full = self.work / "double.png"
        cropped = self.work / "crop.png"
        self.cli("render", *DOCTOR_ARGS, "--2x", "--out", full)
        self.cli("render", *DOCTOR_ARGS, "--2x", "--crop", "--out", cropped)
        with Image.open(full) as original, Image.open(cropped) as cut:
            self.assertEqual(original.size, (2160, 3840))
            self.assertLessEqual(cut.height, 920)
            self.assertGreater(cut.height, 812)
            self.assertIsNone(original.getchannel("A").crop((680, 1480, 1480, 2440)).getbbox())
            self.assertEqual(cut.mode, "RGBA")
            self.assertEqual(cut.tobytes(), original.crop(original.getchannel("A").getbbox()).tobytes())
            self.assertTrue(any(cut.getchannel("A").histogram()[1:128]))

    def test_title_first_renders_the_other_order(self):
        first = self.work / "org.png"
        second = self.work / "title.png"
        self.cli("render", *DOCTOR_ARGS, "--out", first)
        result = self.cli("render", *DOCTOR_ARGS, "--order", "title_first", "--out", second)
        self.assertEqual(result["order"], "title_first")
        with Image.open(first) as org, Image.open(second) as title:
            self.assertEqual(org.crop((85, 654, 179, 926)).tobytes(), title.crop((85, 654, 179, 926)).tobytes())
            col1, col2 = (206, 582, 253, 924), (253, 582, 300, 924)
            self.assertEqual(org.crop(col1).tobytes(), title.crop(col2).tobytes())
            self.assertEqual(org.crop(col2).tobytes(), title.crop(col1).tobytes())
            self.assertNotEqual(org.crop(col1).tobytes(), title.crop(col1).tobytes())
        spec = namebar.validate_spec({**DOCTOR, "order": "title_first"})
        self.assertEqual(spec.detail_parts, (DOCTOR["title"], DOCTOR["org"]))

    def test_custom_style_and_schema_validation(self):
        custom = read_json(MODULE / "styles" / "horizontal_white.json")
        custom.update(id="custom", label="自定义")
        custom["card"]["fill"] = "#ABCDEF"
        path = write_json(self.work / "custom.json", custom)
        output = self.work / "custom.png"
        result = self.cli("render", *DOCTOR_ARGS, "--style-file", path, "--out", output)
        self.assertEqual(result["preset"], "custom")
        with Image.open(output) as image:
            self.assertEqual(image.getpixel((750, 1325)), (171, 205, 239, 255))
        new_styles = self.work / "styles"
        new_styles.mkdir()
        write_json(new_styles / "custom.json", custom)
        with patch.object(namebar, "MODULE_DIR", self.work):
            self.assertEqual(list(namebar.load_styles()), ["custom"])
        custom["card"]["box"][1] = 1400
        write_json(path, custom)
        self.cli("check", *DOCTOR_ARGS, "--style-file", path, error="字幕禁区")
        del custom["logo"]
        write_json(path, custom)
        self.cli("check", *DOCTOR_ARGS, "--style-file", path, error="logo")

    def test_text_color_must_differ_from_its_background(self):
        for preset, color in (("horizontal_white", "#ffffff"), ("horizontal_white", "white"),
                              ("horizontal_duotone", "ink")):
            for key in ("name", "details"):
                with self.subTest(preset=preset, color=color, key=key):
                    style = read_json(MODULE / "styles" / f"{preset}.json")
                    style[key]["color"] = color
                    path = write_json(self.work / "style.json", style)
                    self.cli("check", *DOCTOR_ARGS, "--style-file", path, error=f"{key}.color")

    def test_control_characters_rejected_before_trimming_spaces(self):
        for field in ("name", "org", "title"):
            for value in ("\n李明", "李明\t", "李明\x1f", "李\r明", "李明\u2028", "\u2029李明"):
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, f"{field}.*控制字符"):
                        namebar.validate_spec({**DOCTOR, field: value})
        self.assertEqual(namebar.validate_spec({**DOCTOR, "name": " \u3000李明\u3000 "}).name, "李明")

    def test_input_ancestor_symlinks_rejected(self):
        inputs = self.work / "inputs"
        inputs.mkdir()
        link = self.work / "redirect"
        self.symlink(link, inputs, directory=True)
        write_json(inputs / "spec.json", DOCTOR)
        (inputs / "style.json").write_bytes((MODULE / "styles" / "horizontal_white.json").read_bytes())
        (inputs / "font.otf").write_bytes(b"fixture")
        Image.new("RGB", (8, 8)).save(inputs / "bg.png")
        output = self.work / "preview.png"
        self.cli("check", "--spec", link / "spec.json", error="符号链接")
        self.cli("check", *DOCTOR_ARGS, "--style-file", link / "style.json", error="符号链接")
        self.cli("preview", *DOCTOR_ARGS, "--bg", link / "bg.png", "--out", output, error="符号链接")
        for weight in ("heavy", "regular"):
            self.cli("check", *DOCTOR_ARGS, f"--font-{weight}", link / "font.otf", error="符号链接")
        self.assertFalse(output.exists())

    def test_fixed_brand_logo_symlink_rejected(self):
        # Exercise the fixed path in a temporary module directory without modifying the source logo.
        assets = self.work / "assets"
        assets.mkdir()
        style = namebar.select_style("horizontal_white")
        heavy, regular = namebar.resolve_font("heavy"), namebar.resolve_font("regular")
        self.symlink(assets / "logo.png", MODULE / "assets" / "logo.png")
        with patch.object(namebar, "MODULE_DIR", self.work), self.assertRaisesRegex(ValueError, "符号链接"):
            namebar.render_image(namebar.validate_spec(DOCTOR), style, heavy, regular)

    def test_preview_composites_background_into_png_and_jpeg(self):
        bg = self.work / "bg.png"
        Image.new("RGB", (32, 20), (9, 40, 95)).save(bg)
        for suffix, mode in (("png", "RGBA"), ("jpg", "RGB")):
            with self.subTest(suffix=suffix):
                out = self.work / f"preview.{suffix}"
                self.cli("preview", *DOCTOR_ARGS, "--bg", bg, "--out", out)
                with Image.open(out) as image:
                    self.assertEqual((image.size, image.mode), ((1080, 1920), mode))
                    for actual, expected in zip(image.getpixel((0, 0)), (9, 40, 95)):
                        self.assertLessEqual(abs(actual - expected), 3)
                    self.assertGreater(min(image.getpixel((76, 870))[:3]), 210)

    def test_vertical_columns_fit_long_fields_and_reserve_shadow_margin(self):
        for preset in ("vertical_upright_name_left", "vertical_upright_name_right"):
            with self.subTest(preset=preset):
                args = ["--name", "欧阳海宁", "--org", "广" * 12, "--title", "医" * 12, "--preset", preset]
                sizes = self.cli("check", *args)
                self.assertEqual(sizes["name_size"], 62)
                self.assertTrue(24 <= sizes["details_size"] < 36)
                raw = read_json(MODULE / "styles" / f"{preset}.json")
                raw["card"]["shadow"] = 10
                self.cli("check", *args, "--style-file", write_json(self.work / "unsafe.json", raw), error="人脸保护区")

    def test_auto_shrink_and_fail_closed_at_minimum(self):
        # Frozen single-column styles retain the original separator and fixed tracking.
        legacy = read_json(MODULE / "styles" / "vertical_upright_name_left.json")
        legacy["details"] = {"box": [206, 582, 94, 342], "size": 34, "min_size": 24,
                             "tracking": 2, "color": "muted"}
        for preset in ("vertical_upright_name_left", "horizontal_white"):
            with self.subTest(preset=preset):
                common = ["--name", "欧阳海宁", "--preset", preset]
                if preset.startswith("vertical"):
                    common.extend(["--style-file", write_json(self.work / "legacy.json", legacy)])
                sizes = self.cli("check", *common, "--org", "广" * (4 if preset.startswith("vertical") else 11),
                                 "--title", "医" * 7)
                self.assertLess(sizes["details_size"], 34)
                self.assertGreaterEqual(sizes["details_size"], 24)
                out = self.work / "keep.png"
                out.write_bytes(b"existing")
                self.cli("render", *common, "--org", "广" * 12, "--title", "医" * 12,
                         "--out", out, error="24px 仍放不下")
                self.assertEqual(out.read_bytes(), b"existing")

    def test_placeholders_bad_fields_and_missing_fonts_or_glyphs(self):
        for field, value in (("name", "未登记"), ("title", "待补充"), ("org", "ｔｂｄ"),
                             ("org", "N/A"), ("title", "示例"), ("name", "测试医生")):
            with self.subTest(field=field, value=value):
                spec = write_json(self.work / "spec.json", {**DOCTOR, field: value})
                self.cli("check", "--spec", spec, error="占位词")
        for field, value in (("title", "  "), ("name", "李"), ("name", "李\u200b明"),
                             ("org", "济" * 13), ("order", "both")):
            with self.subTest(field=field, value=value):
                spec = write_json(self.work / "spec.json", {**DOCTOR, field: value})
                self.cli("check", "--spec", spec, error=field)
        for weight in ("heavy", "regular"):
            self.cli("check", *DOCTOR_ARGS, "--font-" + weight, self.work / "missing.otf", error="找不到")
        self.cli("check", "--name", "李𐍈", "--org", "广济医疗", "--title", "副主任医师", error="U+10348")

    def test_render_and_preview_block_repo_and_mov_outputs(self):
        out = MODULE / "runtime_fixture.png"
        self.cli("render", *DOCTOR_ARGS, "--out", out, error="外部工作目录")
        self.assertFalse(out.exists())
        bg = self.work / "bg.jpg"
        Image.new("RGB", (8, 8)).save(bg)
        self.cli("preview", *DOCTOR_ARGS, "--bg", bg, "--out", out, error="外部工作目录")
        self.cli("render", *DOCTOR_ARGS, "--out", self.work / "bad.mov", error=".png")

    def test_ancestor_symlink_and_excluded_runtime_dir(self):
        target = self.work / "artifacts"
        target.mkdir()
        link = self.work / "redirect"
        self.symlink(link, target, directory=True)
        self.cli("render", *DOCTOR_ARGS, "--out", link / "nested" / "doctor.png", error="符号链接")
        self.assertEqual(list(target.iterdir()), [])
        with patch.object(paths, "REPO_ROOT", self.work):
            runtime = self.work / sorted(paths.EXCLUDED_RUNTIME_TOP_DIRS)[0]
            paths.publish_external_file(runtime / "allowed.json", lambda staged: staged.write_bytes(b"{}"))
        self.assertEqual((runtime / "allowed.json").read_bytes(), b"{}")


class InjectTests(NamebarTestCase):
    def setUp(self):
        super().setUp()
        movie = self.work / "main.mp4"
        movie.touch()
        tail = self.work / "tail.png"
        Image.new("RGB", (20, 20), "white").save(tail)
        self.png = self.work / "namebar.png"
        Image.new("RGBA", (1080, 1920), (4, 9, 8, 13)).save(self.png)
        self.draft = self.work / "draft_content.json"
        self.avoid = self.work / "namebar_avoid.json"

        def segment(mid: str, start: int, duration: int, **fields):
            return {"material_id": mid, "target_timerange": {"start": start, "duration": duration}, **fields}

        self.manual = {
            "type": "video", "name": "医生人名条", "namebar_managed": 1,
            "segments": [segment("main", 100_000, 2_000_000, render_index=11000, volume=0)],
        }
        write_json(self.draft, {
            "duration": 16_000_000,
            "tracks": [
                {"type": "video", "name": "第一期", "segments": [
                    segment("main", 0, 7_000_000), segment("tail", 7_000_000, 1_000_000, volume=0),
                ]},
                {"type": "video", "name": "第二期", "segments": [segment("main", 8_000_000, 8_000_000)]},
                self.manual,
            ],
            "materials": {"videos": [{"id": "main", "path": movie.name, "type": "video"},
                                     {"id": "tail", "path": tail.name, "type": "photo"}]},
        })

    def single(self, *, png=None, start="0.5", duration="5", extra=(), error=None):
        return self.cli("inject", "--draft", self.draft, "--png", png or self.png,
                        "--start-s", start, "--duration-s", duration, *extra, error=error)

    def manifest(self, *items):
        return write_json(self.work / "manifest.json", {"schema_version": 1, "items": list(items)})

    def verify(self, path=None):
        result = run_script(ROOT / "scripts" / "draft_compose.py", "verify-draft", path or self.draft, "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["duration_us"], 16_000_000)

    def test_render_inject_multiepisode_idempotence_and_icon_compile(self):
        self.cli("render", *DOCTOR_ARGS, "--out", self.png)
        manifest = self.manifest(
            {"png": self.png.name, "start_s": 10.500001, "duration_s": 5.000002},
            {"png": self.png.name, "start_s": 0.5, "duration_s": 5.0},
        )
        args = ["inject", "--draft", self.draft, "--manifest", manifest, "--export-avoid-ranges", self.avoid]
        stats = self.cli(*args)
        self.assertEqual((stats["count"], stats["render_index"]), (2, 11200))
        draft = read_json(self.draft)
        self.assertEqual(draft["tracks"][2], self.manual)
        track, = managed(draft)
        self.assertIs(track["namebar_managed"], True)
        self.assertEqual((track["name"], track["type"], track["draft_compose_source"]),
                         ("医生人名条", "video", "overlay"))
        self.assertEqual([segment["target_timerange"] for segment in track["segments"]],
                         [{"start": 500_000, "duration": 5_000_000}, {"start": 10_500_001, "duration": 5_000_002}])
        for segment, material in zip(track["segments"], draft["materials"]["videos"][2:]):
            self.assertEqual((segment["render_index"], segment["volume"]), (11200, 0.0))
            self.assertEqual((material["type"], material["width"], material["height"]), ("photo", 1080, 1920))
        before = self.draft.read_bytes()
        self.cli(*args)
        self.assertEqual(self.draft.read_bytes(), before)
        self.verify()
        self.assertEqual(read_json(self.avoid), {"ranges": [
            {"start_s": 0.5, "end_s": 5.5, "label": "namebar"},
            {"start_s": 10.500001, "end_s": 15.500003, "label": "namebar"},
        ]})
        brief = self.work / "brief.json"
        out = self.work / "icon_placements.json"
        icon = {"concept_id": "folic_capsule", "visual_subject": "绿色叶酸胶囊", "start_s": 6, "duration_s": 3}
        write_json(brief, {"episode_id": "combined", "duration_s": 16, "items": [icon]})
        icon_cli = ROOT / "hunyuan-icon-gen" / "cli.py"
        result = run_script(icon_cli, "compile", brief, out, "--avoid-ranges", self.avoid)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertAlmostEqual(read_json(out)["pacing_summary"]["available_s"], 5.999998)
        icon["start_s"] = 2
        write_json(brief, {"episode_id": "combined", "duration_s": 16, "items": [icon]})
        result = run_script(icon_cli, "compile", brief, out, "--avoid-ranges", self.avoid)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("全屏避让 0.5–5.5s 重叠", result.stderr)

    def test_static_tail_without_render_index_and_distinct_output(self):
        out = self.work / "export" / "draft_content.json"
        raw = self.draft.read_bytes()
        self.single(start="6", duration="2", extra=("--out", out))
        self.verify(out)
        self.assertEqual(self.draft.read_bytes(), raw)
        self.assertEqual(read_json(out)["materials"]["videos"][0]["path"], str(self.work / "main.mp4"))
        self.single(start="14.000001", duration="2", error="超过草稿主轨")
        self.assertEqual(self.draft.read_bytes(), raw)

    def test_cleanup_keeps_shared_primary_and_extra_refs(self):
        plan = self.manifest({"png": self.png.name, "start_s": 0, "duration_s": 2},
                             {"png": self.png.name, "start_s": 2, "duration_s": 2})
        self.cli("inject", "--draft", self.draft, "--manifest", plan)
        draft = read_json(self.draft)
        first, second = managed(draft)[0]["segments"]
        manual_segment = draft["tracks"][2]["segments"][0]
        manual_segment["material_id"] = first["material_id"]
        manual_segment["extra_material_refs"] = second["extra_material_refs"]
        manual_track = draft["tracks"][2].copy()
        write_json(self.draft, draft)
        empty = self.manifest()
        args = ["inject", "--draft", self.draft, "--manifest", empty, "--export-avoid-ranges", self.avoid]
        self.cli(*args)
        cleaned = read_json(self.draft)
        self.assertEqual(managed(cleaned), [])
        self.assertEqual(cleaned["tracks"][2], manual_track)
        self.assertEqual({row["id"] for row in cleaned["materials"]["videos"]},
                         {"main", "tail", first["material_id"]})
        self.assertEqual([row["id"] for row in cleaned["materials"]["speeds"]], second["extra_material_refs"])
        self.assertEqual(read_json(self.avoid), {"ranges": []})
        before = self.draft.read_bytes()
        self.cli(*args)
        self.assertEqual(self.draft.read_bytes(), before)
        self.verify()

    def test_invalid_time_overlap_schema_and_encrypted_draft_fail_closed(self):
        raw = self.draft.read_bytes()
        for field, bad in (("start_s", True), ("start_s", "NaN"), ("start_s", "Inf"), ("start_s", -1),
                           ("start_s", 86401), ("start_s", 0.0000001), ("duration_s", 1.999999),
                           ("duration_s", 10.000001)):
            with self.subTest(field=field, bad=bad):
                item = {"png": self.png.name, "start_s": 1, "duration_s": 2, field: bad}
                self.cli("inject", "--draft", self.draft, "--manifest", self.manifest(item), error=field)
        item = {"png": self.png.name, "start_s": 1, "duration_s": 2}
        overlap = self.manifest(item, {**item, "start_s": 2.999999})
        self.cli("inject", "--draft", self.draft, "--manifest", overlap, error="不得重叠")
        bad_schema = write_json(self.work / "bad-schema.json", {"schema_version": True, "items": []})
        self.cli("inject", "--draft", self.draft, "--manifest", bad_schema, error="schema_version=1")
        self.assertEqual(self.draft.read_bytes(), raw)
        for invalid in (b"encrypted", b"\xef\xbb\xbf" + raw, b" " + raw):
            self.draft.write_bytes(invalid)
            self.single(error="首字节")
            self.assertEqual(self.draft.read_bytes(), invalid)

    def test_bad_png_crc_truncated_idat_and_rgb_rejected(self):
        def chunk(kind: bytes, payload: bytes) -> bytes:
            return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

        self.single(png=self.work, error="普通文件")
        original = self.draft.read_bytes()
        data = self.png.read_bytes()
        length, = struct.unpack_from(">I", data, 33)
        bad_crc = bytearray(data)
        bad_crc[33 + 8 + length] ^= 1
        header = chunk(b"IHDR", struct.pack(">IIBBBBB", 1080, 1920, 8, 6, 0, 0, 0))
        idat = chunk(b"IDAT", zlib.compress(bytes((1 + 1080 * 4) * 1920))[:-2])
        truncated = b"\x89PNG\r\n\x1a\n" + header + idat + chunk(b"IEND", b"")
        for content, error in ((b"corrupt", "identify image"), (bad_crc, "CRC32"), (truncated, "IDAT 数据截断")):
            with self.subTest(error=error):
                self.png.write_bytes(content)
                self.single(error=error, extra=("--export-avoid-ranges", self.avoid))
        Image.new("RGB", (32, 32), "white").save(self.png)
        self.single(error="RGBA")
        self.assertEqual(self.draft.read_bytes(), original)
        self.assertFalse(self.avoid.exists())

    def test_inject_rejects_tiny_cropped_and_animated_png(self):
        original = self.draft.read_bytes()
        tiny = self.work / "tiny.png"
        Image.new("RGBA", (1, 1)).save(tiny)
        cropped = self.work / "cropped.png"
        self.cli("render", *DOCTOR_ARGS, "--crop", "--out", cropped)
        for path in (tiny, cropped):
            with self.subTest(path=path):
                self.single(png=path, extra=("--export-avoid-ranges", self.avoid), error="全画布 PNG")
        animated = self.work / "animated.png"
        with Image.new("RGBA", (1080, 1920), "white") as first, Image.new("RGBA", first.size, "black") as second:
            first.save(animated, save_all=True, append_images=[second], duration=100, loop=0)
        with Image.open(animated) as image:
            self.assertEqual(image.n_frames, 2)
        self.single(png=animated, extra=("--export-avoid-ranges", self.avoid), error="禁止 APNG")
        self.assertEqual(self.draft.read_bytes(), original)
        self.assertFalse(self.avoid.exists())

    def test_inject_accepts_both_canvas_sizes_with_adam7(self):
        def chunk(kind, payload):
            return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

        adam7_passes = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
                        (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
        for width, height in ((1080, 1920), (2160, 3840)):
            for interlace in (0, 1):
                with self.subTest(size=(width, height), interlace=interlace):
                    passes = adam7_passes if interlace else ((0, 0, 1, 1),)
                    count = sum((1 + 4 * len(range(x, width, dx))) * len(range(y, height, dy))
                                for x, y, dx, dy in passes)
                    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, interlace)
                    self.png.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                                         + chunk(b"IDAT", zlib.compress(bytes(count))) + chunk(b"IEND", b""))
                    self.single()
                    row = read_json(self.draft)["materials"]["videos"][-1]
                    self.assertEqual((row["width"], row["height"]), (width, height))
                    self.verify()

    def test_output_guards_and_png_symlink_ancestors(self):
        original = self.draft.read_bytes()
        self.single(extra=("--out", MODULE / "draft_fixture.json"), error="外部工作目录")
        self.single(extra=("--export-avoid-ranges", MODULE / "ranges_fixture.json"), error="外部工作目录")
        self.single(extra=("--export-avoid-ranges", self.draft), error="路径冲突")
        link = self.work / "parent_link"
        self.symlink(link, self.work, directory=True)
        self.single(png=link / self.png.name, error="符号链接")
        self.single(extra=("--out", link / "draft2.json"), error="符号链接")
        self.single(extra=("--export-avoid-ranges", link / "ranges2.json"), error="符号链接")
        direct = self.work / "file_link.png"
        self.symlink(direct, self.png)
        self.single(png=direct, error="符号链接")
        manifest = self.manifest()
        self.cli("inject", "--draft", self.draft, "--manifest", link / manifest.name, error="符号链接")
        self.assertEqual(self.draft.read_bytes(), original)

    def test_json_outputs_protect_referenced_media_and_inputs(self):
        main = self.work / "main.mov"
        short = self.work / "short.mov"
        held = self.work / "held-frame.json"
        sticker = self.work / "sticker.json"
        main.write_bytes(b"main mov bytes")
        short.write_bytes(b"short mov bytes")
        held.write_bytes((self.work / "tail.png").read_bytes())
        sticker.write_bytes(held.read_bytes())
        draft = read_json(self.draft)
        draft["materials"]["videos"][0].update(path=main.name, local_path=short.name)
        draft["materials"]["videos"][1].update(path=held.name)
        draft["materials"]["stickers"] = [{"id": "sticker", "path": "resource://sticker", "local_path": sticker.name}]
        write_json(self.draft, draft)
        manifest = self.manifest({"png": self.png.name, "start_s": 0, "duration_s": 2})
        protected = {path: path.read_bytes() for path in (main, short, held, sticker, manifest, self.png, self.draft)}
        self.single(extra=("--export-avoid-ranges", short), error=".json")
        self.single(extra=("--out", main), error=".json")
        self.single(extra=("--export-avoid-ranges", held), error="草稿引用素材路径冲突")
        self.single(extra=("--out", held.with_name("HELD-FRAME.JSON")), error="草稿引用素材路径冲突")
        self.single(extra=("--out", sticker), error="草稿引用素材路径冲突")
        self.single(extra=("--out", self.avoid, "--export-avoid-ranges", self.avoid), error="路径冲突")
        for option in ("--out", "--export-avoid-ranges"):
            self.cli("inject", "--draft", self.draft, "--manifest", manifest, option, manifest, error="路径冲突")
        self.assertEqual({path: path.read_bytes() for path in protected}, protected)
        self.assertFalse(self.avoid.exists())
        self.single(extra=("--out", self.draft, "--export-avoid-ranges", self.work / "ranges.JSON"))
        self.verify()

    def test_json_output_rejects_hardlink_aliases(self):
        for source, error in ((self.png, "路径冲突"), (self.draft, "别名路径冲突"),
                              (self.work / "main.mp4", "草稿引用素材路径冲突")):
            with self.subTest(source=source):
                alias = self.work / "alias.json"
                alias.hardlink_to(source)
                raw = source.read_bytes()
                self.single(extra=("--out", alias), error=error)
                self.assertTrue(alias.samefile(source))
                self.assertEqual((alias.read_bytes(), source.read_bytes()), (raw, raw))
                alias.unlink()

    def test_failed_publication_restores_avoid_ranges_and_draft(self):
        raw = self.draft.read_bytes()
        prior = b'{"ranges":[]}\n'
        self.avoid.write_bytes(prior)
        original_replace = os.replace

        manifest = {"schema_version": 1, "items": [{"png": str(self.png), "start_s": 1, "duration_s": 2}]}
        initial_files = set(self.work.iterdir())
        for locked, expected_order in ((self.draft, [self.draft]),
                                       (self.avoid, [self.draft, self.avoid, self.draft])):
            with self.subTest(locked=locked):
                def replace(source, target):
                    if target == locked:
                        raise PermissionError(f"mock locked {locked.name}")
                    original_replace(source, target)

                with patch.object(paths.os, "replace", side_effect=replace) as calls:
                    with self.assertRaisesRegex(PermissionError, f"locked {locked.name}"):
                        inject_namebar_track(self.draft, manifest, avoid_path=self.avoid)
                self.assertEqual([call.args[1] for call in calls.call_args_list], expected_order)
                self.assertEqual(self.draft.read_bytes(), raw)
                self.assertEqual(self.avoid.read_bytes(), prior)
                self.assertEqual(set(self.work.iterdir()), initial_files)

    def test_failed_publication_removes_new_output_directories(self):
        out = self.work / "new-draft" / "nested" / "draft.json"
        avoid = self.work / "new-ranges" / "nested" / "ranges.json"
        original_replace = os.replace
        originals = set(self.work.iterdir())
        original = self.draft.read_bytes()
        manifest = {"schema_version": 1, "items": [{"png": str(self.png), "start_s": 1, "duration_s": 2}]}
        for locked in (out, avoid):
            with self.subTest(locked=locked):
                def replace(source, target):
                    if target == locked:
                        raise OSError("simulated publication failure")
                    original_replace(source, target)

                with patch.object(paths.os, "replace", side_effect=replace):
                    with self.assertRaisesRegex(OSError, "publication failure"):
                        inject_namebar_track(self.draft, manifest, output_path=out, avoid_path=avoid)
                self.assertEqual(set(self.work.iterdir()), originals)
                self.assertEqual(self.draft.read_bytes(), original)

    def test_rollback_failure_reports_both_errors_and_preserves_recovery_copy(self):
        original = self.draft.read_bytes()
        self.avoid.write_bytes(b"old ranges")
        original_replace = os.replace
        originals = set(self.work.iterdir())
        manifest = {"schema_version": 1, "items": [{"png": str(self.png), "start_s": 1, "duration_s": 2}]}

        def replace(source, target):
            if target == self.avoid:
                raise PermissionError("avoid replacement blocked")
            if source.name.startswith(".namebar-draft-backup-"):
                raise PermissionError("draft rollback blocked")
            original_replace(source, target)

        with patch.object(paths.os, "replace", side_effect=replace), self.assertRaises(RuntimeError) as error:
            inject_namebar_track(self.draft, manifest, avoid_path=self.avoid)
        backup, = set(self.work.iterdir()) - originals
        for detail in ("avoid replacement blocked", "draft rollback blocked", str(backup), str(self.draft), "重试"):
            self.assertIn(detail, str(error.exception))
        self.assertEqual(backup.read_bytes(), original)
        self.assertNotEqual(self.draft.read_bytes(), original)
        self.assertEqual(self.avoid.read_bytes(), b"old ranges")
        os.replace(backup, self.draft)
        self.assertEqual(self.draft.read_bytes(), original)

    def test_invalid_staged_avoid_never_publishes_draft(self):
        manifest = {"schema_version": 1, "items": [{"png": str(self.png), "start_s": 1, "duration_s": 2}]}
        out = self.work / "draft-copy" / self.draft.name
        avoid = self.work / "ranges" / self.avoid.name
        originals = set(self.work.iterdir())
        encode = namebar_track._encoded
        with patch.object(namebar_track, "_encoded", side_effect=lambda data: b'{}' if "ranges" in data else encode(data)):
            with patch.object(paths.os, "replace") as replace:
                with self.assertRaisesRegex(ValueError, "暂存避让清单校验失败"):
                    inject_namebar_track(self.draft, manifest, output_path=out, avoid_path=avoid)
                replace.assert_not_called()
        self.assertEqual(set(self.work.iterdir()), originals)

    def test_existing_dangling_subtitle_extra_refs_are_preserved(self):
        draft = read_json(self.draft)
        subtitle = {"type": "text", "segments": [{"material_id": "caption", "extra_material_refs": ["old", "old"]}]}
        draft["tracks"].append(subtitle)
        draft["materials"]["texts"] = [{"id": "caption", "content": "保留字幕"}]
        write_json(self.draft, draft)
        self.verify()
        self.assertEqual(self.single()["preexisting_dangling_extra_refs"], 1)
        result = read_json(self.draft)
        self.assertEqual(result["tracks"][-2], subtitle)
        segment, = managed(result)[0]["segments"]
        self.assertIn(segment["material_id"], {row["id"] for row in result["materials"]["videos"]})
        self.assertEqual(segment["extra_material_refs"], [row["id"] for row in result["materials"]["speeds"]])
        self.verify()

    def test_dangling_retained_primary_ref_fails_before_writing(self):
        draft = read_json(self.draft)
        draft["tracks"].append({"type": "text", "segments": [{"material_id": "missing"}]})
        write_json(self.draft, draft)
        original = self.draft.read_bytes()
        self.single(error="悬空素材引用 material_id", extra=("--export-avoid-ranges", self.avoid))
        self.assertEqual(self.draft.read_bytes(), original)
        self.assertFalse(self.avoid.exists())

    def test_cleanup_cannot_introduce_new_dangling_extra_ref(self):
        self.single()
        draft = read_json(self.draft)
        shared, = managed(draft)[0]["segments"][0]["extra_material_refs"]
        draft["tracks"][2]["segments"][0]["extra_material_refs"] = ["old", shared]
        write_json(self.draft, draft)
        original = self.draft.read_bytes()
        prune = namebar_track._prune_materials

        def faulty_prune(materials, unreferenced):
            prune(materials, unreferenced | {shared})

        with patch.object(namebar_track, "_prune_materials", side_effect=faulty_prune):
            with self.assertRaisesRegex(ValueError, "新的悬空素材引用.*" + shared):
                inject_namebar_track(self.draft, {"schema_version": 1, "items": []}, avoid_path=self.avoid)
        self.assertEqual(self.draft.read_bytes(), original)
        self.assertFalse(self.avoid.exists())

    def test_invalid_draft_fails_before_writing(self):
        draft = read_json(self.draft)
        draft["duration"] = 15_999_999
        write_json(self.draft, draft)
        original = self.draft.read_bytes()
        self.single(error="总时长不符", extra=("--export-avoid-ranges", self.avoid))
        self.assertEqual(self.draft.read_bytes(), original)
        self.assertFalse(self.avoid.exists())


if __name__ == "__main__":
    unittest.main()
