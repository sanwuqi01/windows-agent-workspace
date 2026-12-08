"""Tests for v3 compilation, CloudBase caching and Jianying injection."""
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import struct
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cli
import plan_icons
import remove_bg
import icon_track


ENDPOINT = "https://cloudbase.example.test/generateImage"
IMAGE_URL = "https://cloudbase.example.test/icon.png"
TEST_TOKEN = "mock-token"
EMPTY_HTTP_ENV = {"CLOUDBASE_ICON_URL": "", "CLOUDBASE_ICON_TOKEN": ""}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def new_draft(path):
    return write_json(path, {"tracks": [], "materials": {"videos": [], "speeds": []}})


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def render_test_icon(path):
    subprocess.run([
        remove_bg.find_ffmpeg(), "-y",
        "-f", "lavfi", "-i", "color=c=black:s=128x128:d=0.1,drawbox=x=32:y=32:w=64:h=64:color=0xFFF589:t=fill",
        "-frames:v", "1", str(path),
    ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def mock_cloudbase(image_path, calls):
    """Stub the transport while exercising urllib request construction and real FFmpeg."""
    image = image_path.read_bytes()

    def urlopen(request, *, timeout):
        if request.get_method() == "GET" and request.full_url == IMAGE_URL:
            return BytesIO(image)
        if request.get_method() != "POST" or request.full_url != ENDPOINT:
            raise AssertionError(f"Unexpected request: {request.full_url}")
        if request.get_header("X-icon-token") != TEST_TOKEN:
            raise HTTPError(ENDPOINT, 401, "Unauthorized", None, BytesIO(b'{"ok":false}'))
        body = json.loads(request.data)
        calls.append(body)
        return BytesIO(json.dumps({
            "ok": True,
            "conceptId": body["conceptId"],
            "style": "frosted_3d",
            "fileID": f"cloud://env/kinetic-icons/frosted_3d/{body['conceptId']}.jpg",
            "tempFileURL": IMAGE_URL,
        }).encode("utf-8"))

    return patch.object(icon_track.urllib.request, "urlopen", side_effect=urlopen)


def proposal(concept="salmon_dha", start=2, duration=3.5, **overrides):
    return {
        "concept_id": concept,
        "visual_subject": "三文鱼切片搭配两个代表DHA的分子球",
        "subtitle_ref": "每周吃两次深海鱼补充DHA",
        "start_s": start,
        "duration_s": duration,
        **overrides,
    }


def brief(duration=30, *items):
    return {"episode_id": "ep02_孕期必吃三样", "duration_s": duration, "items": list(items)}


class HunyuanIconTests(unittest.TestCase):
    def test_plans_icons_locked_to_frosted_3d_with_v35_protocol(self):
        script = "不是怀上了再补，而是孕前提前三个月吃叶酸，宝宝神经管闭合在四到六周，每天标准量0.4毫克。"
        plan = plan_icons.plan_icons_from_text(script, max_icons=4, base_seed=20261207)
        self.assertEqual(plan["model"], "hy-image-v3.5-preview")
        self.assertEqual(plan["provider"], "cloudbase")
        self.assertEqual(len(plan["icons"]), 4)
        for icon in plan["icons"]:
            self.assertEqual(icon["style_id"], "frosted_3d")
            req = icon["cloudbase_request"]
            self.assertEqual(req["model"], "hy-image-v3.5-preview")
            self.assertEqual(req["size"], "1024x1024")
            self.assertIn("#FFF589", icon["prompt"])
            self.assertIn("磨砂玻璃", icon["prompt"])

    def test_blocks_writing_plan_or_cache_into_repo(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "s.txt"
            src.write_text("叶酸", encoding="utf-8")
            bad_out = Path(__file__).resolve().parents[1] / "should_be_blocked.json"
            with self.assertRaisesRegex(ValueError, "禁止将生成的图标计划数据写入代码仓库目录"):
                plan_icons.main([str(src), str(bad_out)])

    def test_mode2_icon_track_injects_idempotently_and_guards_repo_and_encrypted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw_img = root / "folic_raw.png"
            subprocess.run([
                remove_bg.find_ffmpeg(), "-y",
                "-f", "lavfi", "-i", "color=c=black:s=128x128:d=0.1,drawbox=x=32:y=32:w=64:h=64:color=0xFFF589:t=fill",
                "-frames:v", "1", str(raw_img),
            ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

            draft_path = root / "draft_content.json"
            draft_path.write_text(json.dumps({"tracks": [], "materials": {"videos": [], "speeds": []}}), encoding="utf-8")
            cache_dir = root / "icons_cache"
            placements = {
                "items": [
                    {
                        "concept_id": "folic_capsule",
                        "source": str(raw_img),
                        "start_s": 5.32,
                        "duration_s": 3.44,
                        "corner": "top_right",
                    }
                ]
            }

            # Reject cache inside repo
            with self.assertRaisesRegex(ValueError, "严禁将图标缓存写入代码仓库目录"):
                icon_track.inject_icon_track(draft_path, placements, cache_dir=Path(__file__).resolve().parents[1] / "bad_cache")

            # Valid injection + idempotence
            res = icon_track.inject_icon_track(draft_path, placements, cache_dir=cache_dir)
            self.assertEqual(res["count"], 1)
            self.assertEqual(res["render_index"], 11500)
            self.assertTrue((cache_dir / "folic_capsule_alpha.png").is_file())
            d1 = json.loads(draft_path.read_text(encoding="utf-8"))
            self.assertEqual(len(d1["tracks"]), 1)
            self.assertEqual(d1["tracks"][0]["name"], "图标叠加")
            self.assertEqual(len(d1["materials"]["videos"]), 1)

            icon_track.inject_icon_track(draft_path, placements, cache_dir=cache_dir)
            d2 = json.loads(draft_path.read_text(encoding="utf-8"))
            self.assertEqual(len(d2["tracks"]), 1)
            self.assertEqual(len(d2["materials"]["videos"]), 1)

            # Encrypted draft guard
            enc = root / "enc.json"
            enc.write_bytes(b"9ENCRYPTED")
            with self.assertRaisesRegex(ValueError, "已加密"):
                icon_track.inject_icon_track(enc, placements, cache_dir=cache_dir)

    def test_scheme_a_http_trigger_auth_cache_and_auto_inject(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw_img = root / "generated_raw.png"
            render_test_icon(raw_img)
            calls = []
            with mock_cloudbase(raw_img, calls) as transport, patch.dict(icon_track.os.environ, EMPTY_HTTP_ENV):
                cache_dir = root / "icons_cache"
                plan = plan_icons.plan_icons_from_text("孕早期补叶酸", max_icons=1, base_seed=20261208)

                with self.assertRaisesRegex(ValueError, "HTTP 401"):
                    icon_track.generate_icons_via_http(plan, cache_dir=cache_dir, endpoint=ENDPOINT, token="wrong")

                first = icon_track.generate_icons_via_http(plan, cache_dir=cache_dir, endpoint=ENDPOINT, token=TEST_TOKEN)
                self.assertEqual(first["count"], 1)
                self.assertFalse(first["icons"][0]["cached"])
                self.assertTrue(Path(first["icons"][0]["alpha_png"]).is_file())
                self.assertEqual(len(calls), 1)

                second = icon_track.generate_icons_via_http(plan, cache_dir=cache_dir, endpoint=ENDPOINT, token=TEST_TOKEN)
                self.assertTrue(second["icons"][0]["cached"])
                self.assertEqual(len(calls), 1)
                self.assertEqual(transport.call_count, 3)  # denied POST, valid POST, image GET

                cfg = write_json(root / "hunyuan_icon.json", {"endpoint": ENDPOINT, "token": TEST_TOKEN})
                placements = write_json(root / "placements.json", {
                    "items": [{
                        "concept_id": "auto_pill",
                        "prompt": "磨砂玻璃胶囊图标",
                        "start_s": 2.0,
                        "duration_s": 3.0,
                        "corner": "top_right",
                    }],
                })
                draft = new_draft(root / "draft_content.json")
                rc = icon_track.main([
                    str(placements), "--cache-dir", str(cache_dir), "--draft", str(draft),
                    "--auto-generate", "--config", str(cfg),
                ])
                self.assertEqual(rc, 0)
                self.assertEqual(len(calls), 2)
                self.assertTrue((cache_dir / "auto_pill_alpha.png").is_file())
                self.assertEqual(read_json(draft)["tracks"][0]["name"], "图标叠加")


class IconCompileTests(unittest.TestCase):
    def test_compile_clips_and_merges_avoid_time_and_builds_frosted_items(self):
        data = brief(
            72, proposal("yogurt", 39, 2.5, corner="mid_left", scale=0.31),
            proposal(), proposal("eggs", 25, 4.5),
        )
        avoid = {"ranges": [
            {"start_s": 65, "end_s": 85},
            {"start_s": 61, "end_s": 70},
            {"start_s": -3, "end_s": 2},
            {"start_s": 8, "end_s": 15},
            {"start_s": 10, "end_s": 19},
            {"start_s": 75, "end_s": 80},
        ]}
        result = plan_icons.compile_icon_brief(data, avoid_ranges=avoid, base_seed=100)
        self.assertEqual(result["schema_version"], 3)
        self.assertEqual(result["episode_id"], data["episode_id"])
        self.assertEqual(result["style_id"], "frosted_3d")
        self.assertEqual(result["model"], "hy-image-v3.5-preview")
        self.assertEqual(result["pacing_summary"], {
            "duration_s": 72, "avoid_total_s": 24, "available_s": 48,
            "min_recommended": 2, "max_recommended": 4, "actual_count": 3,
            "min_gap_s": 6, "density_status": "within_range",
        })
        first, second, third = result["items"]
        self.assertEqual(first, {
            **proposal(), "prompt": plan_icons.build_prompt(first["visual_subject"], "frosted_3d"),
            "size": "1024x1024", "seed": 100, "corner": "top_right",
            "scale": 0.28, "key_bg": "black",
        })
        self.assertIn("磨砂玻璃", first["prompt"])
        self.assertEqual((second["concept_id"], second["corner"], second["seed"]), ("eggs", "top_left", 101))
        self.assertEqual((third["corner"], third["scale"]), ("mid_left", 0.31))
        self.assertEqual(result["warnings"], [])

    def test_density_intervals_and_caps(self):
        for duration, expected in ((0, (0, 2)), (19.9, (0, 2)), (20, (2, 3)),
                                   (30, (2, 3)), (48, (2, 4)), (50, (2, 5)),
                                   (72, (4, 6)), (500, (6, 8))):
            with self.subTest(duration=duration):
                pacing = plan_icons.compile_icon_brief(brief(duration))["pacing_summary"]
                self.assertEqual((pacing["min_recommended"], pacing["max_recommended"]), expected)
        avoid = [{"start_s": -2, "end_s": 35}]
        result = plan_icons.compile_icon_brief(brief(), avoid_ranges=avoid)
        self.assertEqual(result["pacing_summary"]["available_s"], 0)
        self.assertEqual(result["pacing_summary"]["avoid_total_s"], 30)

        with self.assertRaisesRegex(ValueError, "推荐上限 2"):
            plan_icons.compile_icon_brief(brief(19, *(proposal(str(i), i * 6) for i in range(3))))
        eight = [proposal(str(i), i * 10) for i in range(8)]
        self.assertEqual(len(plan_icons.compile_icon_brief(brief(120, *eight))["items"]), 8)
        with self.assertRaisesRegex(ValueError, "硬顶 8"):
            plan_icons.compile_icon_brief(brief(500, *eight, proposal("ninth", 80)))

    def test_density_thresholds_use_decimal_available_time(self):
        for duration, avoided, expected in ((32.3, 12.3, (20, 2, 3)), (64.4, 16.4, (48, 2, 4))):
            with self.subTest(duration=duration):
                pacing = plan_icons.compile_icon_brief(
                    brief(duration), avoid_ranges=[{"start_s": 0, "end_s": avoided}],
                )["pacing_summary"]
                self.assertEqual(
                    (pacing["available_s"], pacing["min_recommended"], pacing["max_recommended"]), expected,
                )
        data = brief(56, *(proposal(str(i), i * 9.5) for i in range(4)))
        self.assertEqual(len(plan_icons.compile_icon_brief(data)["items"]), 4)
        with self.assertRaisesRegex(ValueError, "推荐上限 3"):
            plan_icons.compile_icon_brief(data, avoid_ranges=[{"start_s": 32, "end_s": 56}])

    def test_low_density_warning_and_strict_rejection(self):
        data = brief(30, proposal())
        result = plan_icons.compile_icon_brief(data)
        self.assertEqual(result["pacing_summary"]["density_status"], "below_minimum")
        self.assertRegex(result["warnings"][0], "density_warning.*低于推荐下限 2")
        with self.assertRaisesRegex(ValueError, "density_warning"):
            plan_icons.compile_icon_brief(data, strict_density=True)

    def test_avoid_range_formats_reject_any_material_overlap(self):
        listed = [{"start_s": 4, "end_s": 7}]
        timed = [{"start_s": 4, "duration_s": 3}]
        for avoid in (listed, {"ranges": listed}, {"shots": timed}, {"clips": timed}):
            with self.subTest(avoid=avoid):
                with self.assertRaisesRegex(ValueError, "salmon_dha.*空镜.*4–7s"):
                    plan_icons.compile_icon_brief(brief(12, proposal()), avoid_ranges=avoid)
        for start in (5.5, 5.4999995, 5.499999):
            result = plan_icons.compile_icon_brief(
                brief(12, proposal()), avoid_ranges=[{"start_s": start, "end_s": 7}],
            )
            self.assertEqual(len(result["items"]), 1)
        with self.assertRaisesRegex(ValueError, "重叠"):
            plan_icons.compile_icon_brief(
                brief(12, proposal()), avoid_ranges=[{"start_s": 5.499998, "end_s": 7}],
            )

    def test_bad_avoid_files_fail_closed(self):
        for avoid in (None, {"unknown": []}, {"ranges": [], "shots": []},
                      {"ranges": {}}, [{"start_s": 2}], [{"start_s": 4, "end_s": 3}]):
            with self.subTest(avoid=avoid), self.assertRaisesRegex(ValueError, "全屏避让"):
                plan_icons.compile_icon_brief(brief(12, proposal()), avoid_ranges=avoid)

    def test_kinetic_manifest_warns_with_context_but_does_not_change_density(self):
        manifest = {"clips": [
            {"id": "beat_07", "start_s": 4, "duration_s": 3},
            {"id": "beat_08", "start_s": 7, "duration_s": 3},
        ]}
        result = plan_icons.compile_icon_brief(brief(15, proposal()), kinetic_manifest=manifest)
        self.assertEqual(result["pacing_summary"]["available_s"], 15)
        self.assertEqual(result["items"][0]["corner"], "top_right")
        self.assertEqual(len(result["warnings"]), 1)
        self.assertRegex(result["warnings"][0], "salmon_dha.*beat_07.*对角安全角位")

    def test_cooldown_is_measured_from_previous_end(self):
        first = proposal()
        with self.assertRaisesRegex(ValueError, "salmon_dha.*eggs.*冷却间隔"):
            plan_icons.compile_icon_brief(brief(30, proposal("eggs", 11.4), first))
        self.assertEqual(len(plan_icons.compile_icon_brief(brief(30, first, proposal("eggs", 11.5)))["items"]), 2)
        self.assertEqual(len(plan_icons.compile_icon_brief(
            brief(30, first, proposal("eggs", 6)), min_gap_s=0.5,
        )["items"]), 2)
        with self.assertRaisesRegex(ValueError, "不得重叠"):
            plan_icons.compile_icon_brief(brief(30, first, proposal("eggs", 5.4)), min_gap_s=0)
        with self.assertRaisesRegex(ValueError, "不得重叠"):
            plan_icons.compile_icon_brief(brief(30, first, proposal("eggs", 5.4999999999)), min_gap_s=0)
        with self.assertRaisesRegex(ValueError, "min_gap_s"):
            plan_icons.compile_icon_brief(brief(30), min_gap_s=-1)

    def test_invalid_brief_items(self):
        for item, message in (
            (proposal(""), "concept_id"), (proposal("fish/egg"), "concept_id"),
            (proposal("鱼"), "concept_id"), (proposal(duration=2.49), "duration_s"),
            (proposal(duration=4.51), "duration_s"), (proposal(start=-1), "start_s"),
            (proposal(start=float("nan")), "有限数字"), (proposal(start=True), "有限数字"),
            (proposal(start=7.56), "越过片尾"), (proposal(visual_subject="三文鱼"), "visual_subject"),
            (proposal(visual_subject="鱼" * 81), "visual_subject"),
            (proposal(corner="bottom_left"), "corner"), (proposal(scale=0), "scale"),
        ):
            with self.subTest(item=item), self.assertRaisesRegex(ValueError, message):
                plan_icons.compile_icon_brief(brief(11, item))
        self.assertEqual(len(plan_icons.compile_icon_brief(brief(11, proposal(start=7.55)))["items"]), 1)
        for repeated in ("salmon_dha", "SALMON_DHA"):
            with self.subTest(repeated=repeated), self.assertRaisesRegex(ValueError, "重复 concept_id"):
                plan_icons.compile_icon_brief(brief(30, proposal(), proposal(repeated, 20)))

    def test_cli_density_flag_and_output_path_guard(self):
        repo = plan_icons.MODULE_DIR.parent
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = write_json(root / "icon_brief.json", brief(30, proposal()))
            output = root / "icon_placements.json"
            with self.assertRaisesRegex(ValueError, "density_warning"):
                cli.main(["compile", str(source), str(output), "--strict-density"])
            self.assertFalse(output.exists())
            with self.assertRaisesRegex(ValueError, "禁止将生成的图标计划数据写入代码仓库目录"):
                cli.main(["compile", str(source), str(repo / "icon_placements.json")])
            for name in plan_icons.EXCLUDED_RUNTIME_TOP_DIRS:
                plan_icons.assert_external_path(repo / name / "icon_placements.json")

    def test_cli_routes_all_commands(self):
        for subcommand, module, forwarded in (
            ("compile", plan_icons, ["compile", "fixture", "--flag"]),
            ("plan", plan_icons, ["fixture", "--flag"]),
            ("generate", icon_track, ["generate", "fixture", "--flag"]),
            ("inject", icon_track, ["fixture", "--flag"]),
            ("alpha", remove_bg, ["fixture", "--flag"]),
        ):
            with self.subTest(subcommand=subcommand), patch.object(module, "main", return_value=0) as entry:
                self.assertEqual(cli.main([subcommand, "fixture", "--flag"]), 0)
                entry.assert_called_once_with(forwarded)


class SharedCacheTests(unittest.TestCase):
    def test_compile_inject_and_cross_episode_cache_reuse_through_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw = root / "icon.png"
            render_test_icon(raw)
            avoid = write_json(root / "avoid.json", {"shots": [{"start_s": 10, "duration_s": 2}]})
            kinetic = write_json(root / "kinetic_manifest.json", {"clips": [{"id": "beat_01", "start_s": 3, "duration_s": 2}]})
            config = write_json(root / "config.json", {"endpoint": ENDPOINT, "token": TEST_TOKEN})
            shared = root / "shared"
            calls = []

            with mock_cloudbase(raw, calls) as transport, patch.dict(icon_track.os.environ, EMPTY_HTTP_ENV):
                for ep in (1, 2):
                    episode = root / f"ep{ep}"
                    episode.mkdir()
                    source = write_json(episode / "icon_brief.json", {**brief(15, proposal()), "episode_id": f"ep{ep}"})
                    output = episode / "icon_placements.json"
                    draft = new_draft(episode / "draft_content.json")
                    local = episode / "icons_cache"
                    self.assertEqual(cli.main([
                        "compile", str(source), str(output), "--avoid-ranges", str(avoid),
                        "--kinetic-manifest", str(kinetic), "--min-gap", "5", "--seed", "81",
                    ]), 0)
                    placements = read_json(output)
                    self.assertEqual(placements["pacing_summary"]["available_s"], 13)
                    self.assertEqual(placements["pacing_summary"]["min_gap_s"], 5)
                    self.assertRegex(placements["warnings"][0], "beat_01")
                    self.assertNotIn("source", placements["items"][0])

                    args = ["inject", str(output), "--draft", str(draft), "--cache-dir", str(local),
                            "--shared-cache", str(shared), "--auto-generate", "--config", str(config)]
                    if ep == 1:
                        self.assertEqual(cli.main(args), 0)
                        config.unlink()
                    else:
                        with patch.object(icon_track, "load_http_config", side_effect=AssertionError("cache hit loaded config")):
                            self.assertEqual(cli.main(args), 0)
                            # Local is preferred even when the shared copy is currently unavailable.
                            (shared / "salmon_dha_alpha.png").unlink()
                            self.assertEqual(cli.main(args), 0)

                    self.assertEqual(len(calls), 1)
                    self.assertEqual(transport.call_count, 2)  # first episode POST and GET only
                    local_png = local / "salmon_dha_alpha.png"
                    png = local_png.read_bytes()
                    self.assertEqual(struct.unpack(">IIBB", png[16:26]), (512, 512, 8, 6))
                    if ep == 1:
                        self.assertEqual((shared / local_png.name).read_bytes(), png)
                        first_png = png
                    else:
                        self.assertEqual(png, first_png)

                    result = read_json(draft)
                    self.assertEqual(len(result["tracks"]), 1)
                    self.assertEqual(result["tracks"][0]["name"], "图标叠加")
                    self.assertEqual(len(result["materials"]["videos"]), 1)
                    self.assertEqual(result["materials"]["videos"][0]["path"], str(local_png))
                    segment, = result["tracks"][0]["segments"]
                    self.assertEqual(segment["target_timerange"], {"start": 2_000_000, "duration": 3_500_000})
                    self.assertEqual(segment["render_index"], 11500)
                    self.assertEqual(segment["clip"]["scale"], {"x": 0.28, "y": 0.28})

                self.assertEqual(calls, [{
                    "conceptId": "salmon_dha", "prompt": placements["items"][0]["prompt"],
                    "size": "1024x1024", "seed": 81,
                }])

    def test_zero_items_clears_only_old_icon_track_and_needs_no_http(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            main_track = {"name": "主视频", "segments": [{"material_id": "main", "extra_material_refs": []}]}
            icon_track_data = {
                "name": "图标叠加", "segments": [{"material_id": "icon", "extra_material_refs": ["icon_speed"]}],
            }
            draft = write_json(root / "draft.json", {
                "tracks": [main_track, icon_track_data],
                "materials": {"videos": [{"id": "main"}, {"id": "icon"}], "speeds": [{"id": "icon_speed"}]},
            })
            placements = write_json(root / "placements.json", plan_icons.compile_icon_brief(brief()))
            with patch.object(icon_track, "load_http_config", side_effect=AssertionError("zero items loaded config")):
                self.assertEqual(cli.main([
                    "inject", str(placements), "--draft", str(draft), "--cache-dir", str(root / "cache"),
                    "--auto-generate",
                ]), 0)
            self.assertEqual(read_json(draft), {
                "tracks": [main_track], "materials": {"videos": [{"id": "main"}], "speeds": []},
            })

    def test_shared_cache_path_guard_runs_before_http(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            draft = new_draft(root / "draft_content.json")
            placements = plan_icons.compile_icon_brief(brief(13, proposal()))
            with patch.object(icon_track, "_call_cloudbase_http") as http:
                with self.assertRaisesRegex(ValueError, "严禁将图标缓存写入代码仓库目录"):
                    icon_track.inject_icon_track(
                        draft, placements, cache_dir=root / "cache",
                        shared_cache=plan_icons.MODULE_DIR / "shared",
                        http_config=(ENDPOINT, TEST_TOKEN),
                    )
                http.assert_not_called()
            self.assertEqual(read_json(draft)["tracks"], [])

    def test_failed_alpha_preserves_draft_and_does_not_publish_cache_entries(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw = root / "icon.png"
            render_test_icon(raw)
            draft = new_draft(root / "draft_content.json")
            original = draft.read_bytes()
            placements = plan_icons.compile_icon_brief(brief(13, proposal()))
            local, shared = root / "cache", root / "shared"

            def incomplete_alpha(_input, output, **_kwargs):
                output.write_bytes(b"partial")
                raise ValueError("alpha failed")

            with mock_cloudbase(raw, []), patch.object(
                icon_track, "key_icon_to_transparent_png", side_effect=incomplete_alpha,
            ):
                with self.assertRaisesRegex(ValueError, "alpha failed"):
                    icon_track.inject_icon_track(
                        draft, placements, cache_dir=local, shared_cache=shared,
                        http_config=(ENDPOINT, TEST_TOKEN),
                    )
            self.assertEqual(draft.read_bytes(), original)
            self.assertFalse((local / "salmon_dha_alpha.png").exists())
            self.assertFalse((shared / "salmon_dha_alpha.png").exists())


if __name__ == "__main__":
    unittest.main()
