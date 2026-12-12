"""Tests for v3 compilation, CloudBase caching and Jianying injection."""
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from io import BytesIO, StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import struct
from threading import Barrier, Event
import unittest
import zlib
from unittest.mock import call, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cli
import plan_icons
import remove_bg
import icon_track

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.draft_compose import verify_draft


ENDPOINT = "https://cloudbase.example.test/generateImage"
IMAGE_URL = "https://cloudbase.example.test/icon.png"
TEST_TOKEN = "mock-token"
EMPTY_HTTP_ENV = {"CLOUDBASE_ICON_URL": "", "CLOUDBASE_ICON_TOKEN": ""}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def new_draft(path, duration_us=None, *, source=None):
    draft = {"tracks": [], "materials": {"videos": [], "speeds": []}}
    if duration_us is not None:
        draft["duration"] = duration_us
        draft["tracks"].append({
            "name": "主视频", "type": "video", "segments": [{
                "material_id": "main", "render_index": 0,
                "target_timerange": {"start": 0, "duration": duration_us},
            }],
        })
        draft["materials"]["videos"].append({"id": "main", "path": str(source or path), "type": "video"})
    return write_json(path, draft)


def png_bytes(*, width=512, height=512, color_type=6, pixels=None, compressed=None, interlace=0, depth=8, palette=None):
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

    header = struct.pack(">IIBBBBB", width, height, depth, color_type, 0, 0, interlace)
    if compressed is None:
        channels = 4 if color_type == 6 else 3
        data = pixels if pixels is not None else b"\x00" * ((1 + width * channels) * height)
        compressed = zlib.compress(data)
    mid = len(compressed) // 2
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + (chunk(b"PLTE", palette) if palette else b"")
            + chunk(b"IDAT", compressed[:mid]) + chunk(b"IDAT", compressed[mid:]) + chunk(b"IEND", b""))


def plan_cache_file(directory, plan, index=0):
    item = plan["items"][index]
    name = icon_track._alpha_filename(
        item["concept_id"], plan["style_id"], plan["model"], item["prompt"], key_bg=item.get("key_bg", "black"),
    )
    return directory / name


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
        "visual_subject": "一片橙粉色三文鱼切片",
        "subtitle_ref": "每周吃两次深海鱼补充DHA",
        "start_s": start,
        "duration_s": duration,
        **overrides,
    }


def brief(duration=30, *items):
    return {"episode_id": "ep02_孕期必吃三样", "duration_s": duration, "items": list(items)}


class HunyuanIconTests(unittest.TestCase):
    def test_cloudbase_429_retries_successfully(self):
        limited = HTTPError(ENDPOINT, 429, "Too Many Requests", None, BytesIO(b"rate limited"))
        payload = {"ok": True, "tempFileURL": IMAGE_URL}
        with (patch.object(icon_track.urllib.request, "urlopen", side_effect=[
            limited, BytesIO(json.dumps(payload).encode("utf-8")),
        ]) as request, patch.object(icon_track.time, "sleep") as delay):
            result = icon_track._call_cloudbase_http(
                endpoint=ENDPOINT, token=TEST_TOKEN, prompt="测试", concept_id="test",
            )
        self.assertEqual(result, payload)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args_list[0], request.call_args_list[1])
        self.assertTrue(limited.fp.closed)
        delay.assert_called_once_with(0.5)

    def test_cloudbase_stops_after_two_retries_and_reports_final_http_error(self):
        for codes in ((429, 429, 429), (429, 500, 503)):
            with self.subTest(codes=codes):
                errors = [HTTPError(ENDPOINT, code, "Failed", None, BytesIO(b"try again")) for code in codes]
                with (patch.object(icon_track.urllib.request, "urlopen", side_effect=errors) as request,
                      patch.object(icon_track.time, "sleep") as delay):
                    with self.assertRaisesRegex(ValueError, f"HTTP {codes[-1]}.*try again"):
                        icon_track._call_cloudbase_http(
                            endpoint=ENDPOINT, token=TEST_TOKEN, prompt="测试", concept_id="test",
                        )
                self.assertEqual(request.call_count, 3)
                self.assertEqual(delay.call_args_list, [call(0.5), call(1.5)])
                self.assertTrue(all(error.fp.closed for error in errors))

    def test_icon_pools_skip_queued_generation_after_a_later_job_fails(self):
        class SignalingExecutor(icon_track.ThreadPoolExecutor):
            def shutdown(self, wait=True, *, cancel_futures=False):
                if cancel_futures:
                    cancelling.set()
                super().shutdown(wait=wait, cancel_futures=cancel_futures)

        items = [
            {"concept_id": concept, "prompt": "公共提示词", "start_s": start * 3, "duration_s": 1.5}
            for start, concept in enumerate(("first", "fail", "queued1", "queued2"), 1)
        ]
        # A slow first item must stay in flight until the later failure shuts down the queue.
        for inject in (False, True):
            with self.subTest(inject=inject), tempfile.TemporaryDirectory() as folder:
                cancelling, first_started = Event(), Event()
                root = Path(folder)
                cache = root / "cache"
                draft = new_draft(root / "draft_content.json", 15_000_000)
                original = draft.read_bytes()

                def stage(asset, staging, _config, **_kwargs):
                    if asset.concept == "first":
                        first_started.set()
                        self.assertTrue(cancelling.wait(5))
                        alpha = staging / "alpha.png"
                        alpha.write_bytes(png_bytes())
                        return alpha, {}
                    self.assertEqual(asset.concept, "fail")
                    self.assertTrue(first_started.wait(5))
                    raise ValueError("staging failed")

                with (patch.object(icon_track, "ThreadPoolExecutor", SignalingExecutor),
                      patch.object(icon_track, "_stage_alpha_icon", side_effect=stage) as jobs):
                    with self.assertRaisesRegex(ValueError, "staging failed"):
                        if inject:
                            icon_track.inject_icon_track(
                                draft, {"items": items}, cache_dir=cache, http_config=(ENDPOINT, TEST_TOKEN), workers=2,
                            )
                        else:
                            icon_track.generate_icons_via_http(
                                {"icons": items}, cache_dir=cache, endpoint=ENDPOINT, token=TEST_TOKEN, workers=2,
                            )
                self.assertEqual(jobs.call_count, 2)
                self.assertFalse(any(path.is_dir() for path in cache.iterdir()))
                self.assertEqual(draft.read_bytes(), original)

    def test_four_workers_deduplicate_generation_and_keep_injection_order(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            draft = new_draft(root / "draft_content.json", 15_000_000)
            original = draft.read_bytes()
            items = [
                {"concept_id": concept, "prompt": "公共提示词", "start_s": start, "duration_s": 1.5}
                for concept, start in [("first", 1), ("later", 9), ("FIRST", 5), ("middle", 3), ("last", 12)]
            ]
            alpha_png = png_bytes()

            def stage_jobs():
                barrier = Barrier(4, timeout=5)
                later_finished = Event()
                finished = []

                def stage(asset, directory, _config, **_kwargs):
                    barrier.wait()
                    if asset.concept == "first":
                        self.assertTrue(later_finished.wait(5))
                    self.assertEqual(draft.read_bytes(), original)
                    alpha = directory / "alpha.png"
                    alpha.write_bytes(alpha_png)
                    finished.append(asset.concept)
                    if asset.concept == "later":
                        later_finished.set()
                    return alpha, {"tempFileURL": IMAGE_URL}

                return stage, finished

            stage, finished = stage_jobs()
            cache = root / "generated"
            with patch.object(icon_track, "_stage_alpha_icon", side_effect=stage) as jobs:
                generated = icon_track.generate_icons_via_http(
                    {"icons": items}, cache_dir=cache, endpoint=ENDPOINT, token=TEST_TOKEN, workers=4,
                )
            self.assertEqual(jobs.call_count, 4)
            self.assertCountEqual(finished, ["first", "later", "middle", "last"])
            self.assertLess(finished.index("later"), finished.index("first"))
            self.assertEqual([row["concept_id"] for row in generated["icons"]],
                             ["first", "later", "FIRST", "middle", "last"])
            self.assertEqual(generated["icons"][0]["alpha_png"], generated["icons"][2]["alpha_png"])
            self.assertEqual(len(list(cache.glob("*.png"))), 4)

            stage, finished = stage_jobs()
            cache = root / "injected"
            shared = root / "shared"
            with patch.object(icon_track, "_stage_alpha_icon", side_effect=stage) as jobs:
                injected = icon_track.inject_icon_track(
                    draft, {"items": items}, cache_dir=cache, shared_cache=shared,
                    http_config=(ENDPOINT, TEST_TOKEN), workers=4,
                )
            self.assertEqual(jobs.call_count, 4)
            self.assertCountEqual(finished, ["first", "later", "middle", "last"])
            self.assertLess(finished.index("later"), finished.index("first"))
            self.assertEqual([row["concept_id"] for row in injected["items"]],
                             ["first", "middle", "FIRST", "later", "last"])
            saved = read_json(draft)
            segments = saved["tracks"][-1]["segments"]
            self.assertEqual([segment["target_timerange"]["start"] for segment in segments],
                             [1_000_000, 3_000_000, 5_000_000, 9_000_000, 12_000_000])
            materials = saved["materials"]["videos"][1:]
            self.assertEqual([segment["material_id"] for segment in segments], [row["id"] for row in materials])
            self.assertEqual([row["path"] for row in materials], [row["alpha_png"] for row in injected["items"]])
            self.assertEqual(materials[0]["path"], materials[2]["path"])
            self.assertEqual(len(list(cache.glob("*.png"))), 4)
            self.assertEqual(len(list(shared.glob("*.png"))), 4)
            self.assertTrue(verify_draft(draft)["ok"])

    def test_plan_prefers_literal_objects_with_v35_protocol(self):
        script = "不是怀上了再补，而是孕前提前三个月吃叶酸，宝宝神经管闭合在四到六周，每天标准量0.4毫克。"
        plan = plan_icons.plan_icons_from_text(script, max_icons=4, base_seed=20261207)
        self.assertEqual(plan["model"], "hy-image-v3.5-preview")
        self.assertEqual(plan["provider"], "cloudbase")
        self.assertEqual([row["concept_id"] for row in plan["icons"]], ["folic_capsule"])
        self.assertEqual(plan_icons.plan_icons_from_text("一定要注意这四步，避免风险")["icons"], [])
        for icon in plan["icons"]:
            self.assertEqual(icon["style_id"], "watercolor")
            req = icon["cloudbase_request"]
            self.assertEqual(req["model"], "hy-image-v3.5-preview")
            self.assertEqual(req["size"], "1024x1024")
            self.assertIn("橙白双色硬胶囊", icon["prompt"])
            self.assertNotIn("磨砂玻璃", icon["prompt"])

    def test_new_and_legacy_plans_agree_on_subject_and_cannot_share_a_cache(self):
        item = {"keyword": "短信", "concept_id": "sms_phone", "start_s": 2, "duration_s": 1.8}
        data = brief(12, item)
        watercolor = plan_icons.compile_icon_brief(data)
        color = plan_icons.compile_icon_brief({**data, "style_id": "object_color"})
        ink = plan_icons.compile_icon_brief({**data, "style_id": "kinetic_ink"})
        old = plan_icons.compile_icon_brief({**data, "style_id": "clinical_3d"})
        self.assertIn("智能手机", old["items"][0]["prompt"])
        self.assertIn("浅柠檬黄", ink["items"][0]["prompt"])
        self.assertIn("金属边框", color["items"][0]["prompt"])
        self.assertIn("彩铅", watercolor["items"][0]["prompt"])
        self.assertEqual(len({plan_cache_file(Path("cache"), p) for p in (watercolor, color, ink, old)}), 4)
        for plan in (watercolor, color, ink, old):
            self.assertNotIn("信封", plan["items"][0]["prompt"])
            legacy = plan_icons.plan_icons_from_text("会收到短信", style_id=plan["style_id"])["icons"][0]
            self.assertEqual(plan["items"][0]["prompt"], legacy["cloudbase_request"]["messages"][0]["content"][0]["text"])
        with self.assertRaisesRegex(ValueError, "不支持的图标风格"):
            plan_icons.compile_icon_brief({**data, "style_id": "unknown"})
        subjects = set()
        for concept, words, _, _ in plan_icons.CONCEPT_RULES:
            with self.subTest(concept=concept):
                compiled = plan_icons.compile_icon_brief(brief(12, {**item, "keyword": words[0]}))
                subject = compiled["items"][0]["visual_subject"]
                subjects.add(subject)
                self.assertNotRegex(compiled["items"][0]["prompt"], "浅柠檬黄|两种油墨|白色空心轮廓")
        self.assertEqual(len(subjects), len(plan_icons.CONCEPT_RULES))

    def test_color_icon_keeps_original_shading_on_near_black_model_output(self):
        from PIL import Image, ImageDraw
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            raw = tmp / "phone.png"
            src = Image.new("RGB", (512, 512), (21, 20, 16))
            draw = ImageDraw.Draw(src)
            draw.rectangle((64, 64, 447, 447), fill=(31, 54, 78))
            draw.rectangle((150, 100, 389, 254), fill=(89, 194, 219))
            draw.rectangle((150, 255, 389, 390), fill=(240, 105, 96))
            draw.rectangle((426, 471, 498, 491), fill="white")
            src.save(raw)
            plan = plan_icons.plan_icons_from_text("短信", style_id="object_color")
            plan["icons"][0]["source"] = str(raw)
            result = icon_track.generate_icons_via_http(plan, cache_dir=tmp / "cached")
            with Image.open(result["icons"][0]["alpha_png"]) as im:
                self.assertEqual(im.getpixel((3, 3))[3], 0)
                self.assertEqual(im.getpixel((460, 480)), (255, 255, 255, 255))
                for point, rgb in [((95, 185), (31, 54, 78)), ((220, 155), (89, 194, 219)),
                                   ((220, 300), (240, 105, 96))]:
                    self.assertEqual(im.getpixel(point), (*rgb, 255))

    def test_ink_preserves_cutouts_and_only_finishes_a_matching_empty_phone(self):
        from PIL import Image, ImageDraw
        source = Image.new("RGBA", (512, 512))
        draw = ImageDraw.Draw(source)
        draw.rectangle((145, 36, 365, 475), outline="#F1F1EF", width=7)
        draw.polygon([(111, 189), (256, 274), (401, 189), (401, 370), (111, 370)], fill="#FBFA96")
        generic = remove_bg._kinetic_ink(source, phone=False)
        sms = remove_bg._kinetic_ink(source, phone=True)
        self.assertEqual(generic.getpixel((256, 72))[3], 0)
        self.assertEqual(sms.getpixel((256, 72)), (255, 255, 255, 255))
        self.assertEqual(sms.getpixel((256, 324)), (255, 245, 137, 255))
        self.assertEqual(sms.getpixel((256, 160))[3], 0)
        self.assertEqual(sms.getpixel((256, 250))[3], 0)
        self.assertLess(min(sms.getpixel((x, 315))[3] for x in range(135, 210)), 128)
        self.assertEqual(min(generic.getpixel((x, 315))[3] for x in range(135, 210)), 255)
        # Existing screen details and an already-closed envelope are not drawn over.
        draw.rectangle((212, 69, 300, 77), fill="#FFF589")
        draw.rectangle((111, 189, 401, 370), fill="#FFF589")
        existing = remove_bg._kinetic_ink(source, phone=True)
        self.assertEqual(existing.getpixel((256, 72)), (255, 245, 137, 255))
        self.assertEqual(min(existing.getpixel((x, 315))[3] for x in range(135, 210)), 255)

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
            raw_img = root / "generated_raw.jpg"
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
                materials = read_json(draft)["materials"]["videos"]
                cached_png = Path(materials[0]["path"])
                self.assertRegex(cached_png.name, r"^auto_pill_[0-9a-f]{16}_alpha\.png$")
                remove_bg.validate_rgba_png(cached_png)
                self.assertEqual(read_json(draft)["tracks"][0]["name"], "图标叠加")


class IconCompileTests(unittest.TestCase):
    def test_watercolor_separates_spoken_words_from_the_one_drawable_noun(self):
        words = [("贫血", "红细胞"), ("维生素 B6", "药瓶"), ("胶囊", "胶囊"), ("药片", "药片")]
        items = [proposal(f"icon{i}", start=i * 3, duration=2, keyword=word,
                          subtitle_ref="贫血和维生素 B6，药瓶、胶囊、药片",
                          visual_subject="一只药瓶旁有两粒胶囊和红细胞") for i, (word, _) in enumerate(words)]
        plan = plan_icons.compile_icon_brief(brief(20, *items))
        for item, (word, noun) in zip(plan["items"], words):
            self.assertEqual((item["keyword"], item["noun"]), (word, noun))
            self.assertIn(noun, item["prompt"])
            self.assertNotIn("血滴", item["prompt"])
            self.assertFalse(any(other in item["prompt"] for _, other in words if other != noun))
            plan_icons.check_watercolor_item(item)
        manual = dict(items[0], keyword="贫血", noun="血滴")
        selected = plan_icons.compile_icon_brief(brief(12, manual))["items"][0]
        self.assertIn("血滴", selected["prompt"])
        self.assertNotIn("红细胞", selected["prompt"])
        fallback = plan_icons.plan_icons_from_text("药瓶中的药片和胶囊，贫血与红细胞", max_icons=8)
        self.assertCountEqual([icon["noun"] for icon in fallback["icons"]], [noun for _, noun in words])
        for icon in fallback["icons"]:
            self.assertEqual(len(icon["matched_keywords"]), 1)
            plan_icons.check_watercolor_item(icon)

    def test_rejects_lists_overlaps_and_changed_prompts_before_http(self):
        item = dict(keyword="贫血", concept_id="cell", start_s=2, duration_s=2)
        for field, value in [("keyword", "胶囊和药瓶"), ("noun", "药瓶、胶囊"), ("noun", "两枚红细胞"),
                             ("noun", "药片+药瓶"), ("noun", "红细胞血滴"), ("noun", ["胶囊", "药片"])]:
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, "一个名词"):
                plan_icons.compile_icon_brief(brief(12, {**item, field: value}))
        for legacy in ("一只药瓶和一粒胶囊", "苹果和香蕉"):
            with self.assertRaisesRegex(ValueError, "只能画一个物件"):
                plan_icons.compile_icon_brief(brief(12, proposal(visual_subject=legacy)))
        with self.assertRaisesRegex(ValueError, "不得重叠"):
            plan_icons.compile_icon_brief(brief(12, item, dict(item, concept_id="pill", keyword="胶囊", start_s=3)))
        plan = plan_icons.plan_icons_from_text("贫血和维生素B6")
        plan["icons"][-1]["prompt"] += "再配两粒胶囊"
        with tempfile.TemporaryDirectory() as tmp, patch.object(icon_track, "_call_cloudbase_http") as http:
            with self.assertRaisesRegex(ValueError, "重新 compile"):
                icon_track.generate_icons_via_http(plan, cache_dir=Path(tmp), endpoint=ENDPOINT, token=TEST_TOKEN)
            http.assert_not_called()

    def test_watercolor_filters_specks_and_keeps_clearance_around_the_mark(self):
        from PIL import Image, ImageDraw
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "icon.png"
            source = Image.new("RGBA", (512, 512))
            draw = ImageDraw.Draw(source)
            draw.rectangle((64, 64, 447, 447), fill="#e46842")
            draw.point((32, 64), fill="white")
            draw.rectangle((426, 471, 498, 491), fill="white")
            source.save(path)
            remove_bg._fit_subject(path, 512, watercolor=True)
            with Image.open(path) as result:
                self.assertEqual(result.getpixel((460, 480)), (255, 255, 255, 255))
                self.assertEqual(result.getpixel((460, 456))[3], 0)
                visible = result.getchannel("A").point(lambda a: 255 if a >= 96 else 0)
                self.assertLessEqual(abs(visible.crop((0, 0, 512, 460)).getbbox()[0] - 36), 2)
            draw.rectangle((0, 0, 511, 511), fill=(0, 0, 0, 0))
            draw.ellipse((40, 50, 295, 315), fill="red")
            draw.ellipse((320, 300, 440, 420), fill="red")
            source.save(path)
            with self.assertRaisesRegex(ValueError, "多个分离主体"):
                remove_bg._fit_subject(path, 512, watercolor=True)

    def test_word_must_be_at_the_cut_position_before_any_cloud_request(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = new_draft(root / "draft.json", 30_000_000)
            draft = read_json(path)
            draft["materials"]["texts"] = [
                {"id": "line", "content": json.dumps({"text": "前往服务台"})},
                {"id": "word", "content": {"text": "短 信！"}},
            ]
            for name, key, start in (("字幕", "line", 2), ("重点词强调", "word", 8)):
                draft["tracks"].append({"type": "text", "name": name, "segments": [{
                    "material_id": key, "target_timerange": {"start": start * 1_000_000, "duration": 2_000_000},
                }]})
            write_json(path, draft)
            item = {"keyword": "短信", "concept_id": "sms_phone", "start_s": 8, "duration_s": 2}
            plan = plan_icons.compile_icon_brief(brief(30, item), draft=draft)
            self.assertEqual(plan["pacing_summary"]["min_recommended"], 0)
            self.assertIn("智能手机", plan["items"][0]["prompt"])
            self.assertNotIn("前往服务台", plan["items"][0]["prompt"])
            with self.assertRaisesRegex(ValueError, "未命中字幕原词.*前往服务台"):
                plan_icons.compile_icon_brief(brief(30, {**item, "start_s": 2}), draft=draft)
            with self.assertRaisesRegex(ValueError, "去掉抽象替身"):
                plan_icons.compile_icon_brief(brief(30, proposal(visual_subject="七颗光球围成一圈")))
            plan["items"][0]["start_s"] = 2
            with patch.object(icon_track, "_call_cloudbase_http") as http, self.assertRaisesRegex(ValueError, "未命中"):
                icon_track.inject_icon_track(path, plan, cache_dir=root / "cache", http_config=(ENDPOINT, TEST_TOKEN))
            http.assert_not_called()
            self.assertEqual(read_json(path), draft)
            self.assertFalse((root / "cache").exists())

    def test_fit_is_proportional_and_keeps_the_detached_corner_mark(self):
        from PIL import Image, ImageDraw
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "alpha.png"
            image = Image.new("RGBA", (512, 512))
            draw = ImageDraw.Draw(image)
            draw.rectangle((60, 140, 259, 239), fill="orange")
            draw.rectangle((430, 475, 495, 491), fill="white")
            image.save(path)
            remove_bg._fit_subject(path, 512)
            with Image.open(path) as fitted:
                self.assertEqual(fitted.getpixel((460, 480)), (255, 255, 255, 255))
                alpha = fitted.getchannel("A").point(lambda a: 255 if a >= 128 else 0)
                alpha.paste(0, (390, 461, 512, 512))
                for actual, expected in zip(alpha.getbbox(), (36, 146, 476, 366)):
                    self.assertAlmostEqual(actual, expected, delta=1)  # Lanczos rounding at odd dimensions.
            for box in (None, (0, 100, 240, 250), (170, 180, 200, 210)):
                with self.subTest(box=box):
                    invalid = Image.new("RGBA", (512, 512))
                    if box:
                        ImageDraw.Draw(invalid).rectangle(box, fill="white")
                    invalid.save(path)
                    with self.assertRaisesRegex(ValueError, "主体"):
                        remove_bg._fit_subject(path, 512)

    def test_compile_clips_and_merges_avoid_time_and_builds_color_items(self):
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
        self.assertEqual(result["style_id"], "watercolor")
        self.assertEqual(result["model"], "hy-image-v3.5-preview")
        self.assertEqual(result["pacing_summary"], {
            "duration_s": 72, "avoid_total_s": 24, "available_s": 48,
            "usable_s": 48, "free_window_count": 2, "tail_guard_s": 1.5,
            "min_recommended": 3, "max_recommended": 24, "actual_count": 3,
            "min_gap_s": 0.5, "density_status": "within_range",
        })
        first, second, third = result["items"]
        self.assertEqual(first, {
            **proposal(), "prompt": plan_icons.build_prompt(first["visual_subject"], "watercolor"),
            "size": "1024x1024", "seed": 100, "corner": "top_left",
            "scale": 0.34, "key_bg": "black",
        })
        self.assertIn("85%", first["prompt"])
        self.assertEqual((second["concept_id"], second["corner"], second["seed"]), ("eggs", "top_left", 101))
        self.assertEqual((third["corner"], third["scale"]), ("mid_left", 0.31))
        self.assertEqual(result["warnings"], [])

    def test_density_bounds_use_effective_seconds(self):
        for usable, expected in (("0", (0, 2)), ("9.999999", (0, 2)), ("10", (2, 4)),
                                 ("30", (2, 12)), ("48", (3, 20)), ("72.6", (4, 30)),
                                 ("130", (8, 52)), ("500", (31, 200))):
            with self.subTest(usable=usable):
                self.assertEqual(plan_icons.compute_density_bounds(Decimal(usable)), expected)
        self.assertEqual(plan_icons.compute_density_bounds(Decimal(0), max_fittable=0), (0, 2))
        self.assertEqual(plan_icons.compute_density_bounds(Decimal("9.999999"), max_fittable=5), (0, 5))
        self.assertEqual(plan_icons.compute_density_bounds(Decimal(10), max_fittable=0), (0, 0))
        self.assertEqual(plan_icons.compute_density_bounds(Decimal("72.6"), max_fittable=27), (4, 27))
        avoid = [{"start_s": -2, "end_s": 35}]
        result = plan_icons.compile_icon_brief(brief(), avoid_ranges=avoid)
        self.assertEqual(result["pacing_summary"]["available_s"], 0)
        self.assertEqual(result["pacing_summary"]["usable_s"], 0)
        self.assertEqual(result["pacing_summary"]["avoid_total_s"], 30)

    def test_density_thresholds_use_exact_sum_of_microsecond_windows(self):
        for end, expected in (("17.7", (48, 3, 24)), ("17.700001", (47.999999, 2, 23))):
            with self.subTest(end=end):
                pacing = plan_icons.compile_icon_brief(
                    brief(54.7), avoid_ranges=[{"start_s": 12.5, "end_s": Decimal(end)}],
                )["pacing_summary"]
                self.assertEqual(
                    (pacing["usable_s"], pacing["min_recommended"], pacing["max_recommended"]), expected,
                )

    def test_five_episode_quota_accepts_physical_capacity_and_rejects_one_more(self):
        avoid = [{"start_s": i * 70 + 26, "end_s": (i + 1) * 70} for i in range(5)]
        items = [proposal(f"ep{episode}_{i}", episode * 70 + i * 6, 1.5)
                 for episode in range(5) for i in range(5)]
        result = plan_icons.compile_icon_brief(brief(350, *items), avoid_ranges=avoid, min_gap_s=4.5)
        pacing = result["pacing_summary"]
        self.assertEqual((pacing["usable_s"], pacing["min_recommended"], pacing["max_recommended"]), (130, 8, 25))
        self.assertEqual(len(result["items"]), 25)
        with self.assertRaisesRegex(ValueError, "实际 26 个，推荐上限 25"):
            plan_icons.compile_icon_brief(
                brief(350, *items, proposal("extra", 2, 1.5)), avoid_ranges=avoid, min_gap_s=4.5,
            )

    def test_strict_minimum_accounts_for_cooldown_across_windows(self):
        result = plan_icons.compile_icon_brief(
            brief(22.5, proposal(start=0)), avoid_ranges=[{"start_s": 10, "end_s": 11}],
            min_gap_s=19, strict_density=True,
        )
        pacing = result["pacing_summary"]
        self.assertEqual((pacing["usable_s"], pacing["min_recommended"], pacing["max_recommended"]), (20, 1, 1))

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
        for start in (5.5, 5.4999995):
            result = plan_icons.compile_icon_brief(
                brief(12, proposal()), avoid_ranges=[{"start_s": start, "end_s": 7}],
            )
            self.assertEqual(len(result["items"]), 1)
        with self.assertRaisesRegex(ValueError, "重叠"):
            plan_icons.compile_icon_brief(
                brief(12, proposal()), avoid_ranges=[{"start_s": 5.499999, "end_s": 7}],
            )

    def test_bad_avoid_files_fail_closed(self):
        for avoid in (None, {"unknown": []}, {"ranges": [], "shots": []},
                      {"ranges": {}}, [{"start_s": 2}], [{"start_s": 4, "end_s": 3}]):
            with self.subTest(avoid=avoid), self.assertRaisesRegex(ValueError, "全屏避让"):
                plan_icons.compile_icon_brief(brief(12, proposal()), avoid_ranges=avoid)

    def test_kinetic_manifest_is_hard_avoidance_unless_compatibility_enabled(self):
        manifest = {"clips": [
            {"id": "beat_07", "start_s": 4, "duration_s": 3},
            {"id": "beat_08", "start_s": 7, "duration_s": 3},
        ]}
        with self.assertRaisesRegex(ValueError, "salmon_dha.*纯文字排版拍 beat_07.*4–7s 重叠"):
            plan_icons.compile_icon_brief(brief(15, proposal()), kinetic_manifest=manifest)
        result = plan_icons.compile_icon_brief(
            brief(15, proposal()), kinetic_manifest=manifest, allow_kinetic_overlap=True,
        )
        self.assertEqual(result["pacing_summary"]["available_s"], 15)
        self.assertEqual(result["items"][0]["corner"], "top_left")
        density_warning, overlap_warning = result["warnings"]
        self.assertIn("density_warning", density_warning)
        self.assertRegex(overlap_warning, "salmon_dha.*beat_07.*对角安全角位")
        clear = plan_icons.compile_icon_brief(brief(15, proposal(start=10)), kinetic_manifest=manifest)
        self.assertEqual(clear["pacing_summary"]["available_s"], 9)
        self.assertEqual(clear["avoid_ranges"], [{"start_s": 4, "end_s": 10}])
        self.assertEqual(clear["free_windows"], [
            {"start_s": 0.0, "end_s": 4.0, "duration_s": 4.0},
            {"start_s": 10.0, "end_s": 13.5, "duration_s": 3.5},
        ])

    def test_cooldown_is_measured_from_previous_end(self):
        first = proposal()
        with self.assertRaisesRegex(ValueError, "salmon_dha.*eggs.*冷却间隔"):
            plan_icons.compile_icon_brief(brief(30, proposal("eggs", 11.4), first), min_gap_s=6)
        self.assertEqual(len(plan_icons.compile_icon_brief(
            brief(30, first, proposal("eggs", 11.5)), min_gap_s=6,
        )["items"]), 2)
        self.assertEqual(len(plan_icons.compile_icon_brief(
            brief(30, first, proposal("eggs", 6)), min_gap_s=0.5,
        )["items"]), 2)
        with self.assertRaisesRegex(ValueError, "不得重叠"):
            plan_icons.compile_icon_brief(brief(30, first, proposal("eggs", 5.4)), min_gap_s=0)
        self.assertEqual(len(plan_icons.compile_icon_brief(
            brief(30, first, proposal("eggs", 5.4999999999)), min_gap_s=0,
        )["items"]), 2)
        with self.assertRaisesRegex(ValueError, "min_gap_s"):
            plan_icons.compile_icon_brief(brief(30), min_gap_s=-1)

    def test_invalid_brief_items(self):
        for item, message in (
            (proposal(""), "concept_id"), (proposal("fish/egg"), "concept_id"),
            (proposal("鱼"), "concept_id"), (proposal(duration=1.499999), "duration_s"),
            (proposal(duration=4.51), "duration_s"), (proposal(start=-1), "start_s"),
            (proposal(start=float("nan")), "有限数字"), (proposal(start=True), "有限数字"),
            (proposal(start=7.56), "越过片尾"), (proposal(visual_subject="三文鱼"), "visual_subject"),
            (proposal(visual_subject="鱼" * 81), "visual_subject"),
            (proposal(corner="bottom_left"), "corner"), (proposal(scale=0), "scale"),
            (proposal(scale=0.6), "安全区"),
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

    def test_cli_repeated_avoid_ranges_and_free_windows(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            brief_path = write_json(root / "brief.json", brief(12))
            avoid_a = write_json(root / "empty-shots.json", {"shots": [{"start_s": 2, "end_s": 4}]})
            avoid_b = write_json(root / "namebar.json", {"ranges": [{"start_s": 6, "end_s": 7}]})
            kinetic = write_json(root / "kinetic.json", {"clips": [
                {"id": "beat-2", "start_s": 4, "end_s": 6},
                {"id": "tiny", "start_s": 8.5, "end_s": 9.5},
            ]})
            output = root / "placements.json"
            cli.main([
                "compile", str(brief_path), str(output), "--avoid-ranges", str(avoid_a),
                "--avoid-ranges", str(avoid_b), "--kinetic-manifest", str(kinetic),
            ])
            compiled = read_json(output)
            self.assertEqual(compiled["pacing_summary"]["available_s"], 6)
            self.assertEqual(compiled["pacing_summary"]["usable_s"], 3.5)
            self.assertEqual(compiled["avoid_ranges"], [
                {"start_s": 2.0, "end_s": 7.0}, {"start_s": 8.5, "end_s": 9.5},
            ])

            stdout = StringIO()
            with redirect_stdout(stdout):
                cli.main([
                    "free-windows", "--duration", "12", "--avoid-ranges", str(avoid_a),
                    "--avoid-ranges", str(avoid_b), "--kinetic-manifest", str(kinetic),
                ])
            windows = json.loads(stdout.getvalue())
            self.assertEqual(windows["free_windows"], [
                {"start_s": 0.0, "end_s": 2.0, "duration_s": 2.0},
                {"start_s": 7.0, "end_s": 8.5, "duration_s": 1.5},
            ])
            self.assertEqual(windows["free_windows"], compiled["free_windows"])
            stdout = StringIO()
            with redirect_stdout(stdout):
                cli.main([
                    "free-windows", "--duration", "12", "--avoid-ranges", str(avoid_a),
                    "--avoid-ranges", str(avoid_b), "--kinetic-manifest", str(kinetic),
                    "--tail-guard", "0", "--min-duration", "2.5",
                ])
            self.assertEqual(json.loads(stdout.getvalue())["free_windows"], [
                {"start_s": 9.5, "end_s": 12.0, "duration_s": 2.5},
            ])

    def test_tail_guard_trims_windows_except_on_very_short_clips(self):
        for duration, end, length in ((3_000_000, 3, 3), (3_000_001, 1.500001, 1.500001),
                                      (12_000_000, 10.5, 10.5)):
            with self.subTest(duration=duration):
                self.assertEqual(plan_icons.compute_free_windows(duration, []), [
                    {"start_s": 0, "end_s": end, "duration_s": length},
                ])

    def test_compile_warns_only_when_icon_ends_inside_the_tail_guard(self):
        with tempfile.TemporaryDirectory() as folder:
            first = proposal("first", start=0)
            source = write_json(Path(folder) / "brief.json", brief(12, first, proposal(start=8.4)))
            stdout = StringIO()
            with redirect_stdout(stdout):
                cli.main(["compile", str(source), "-"])
            compiled = json.loads(stdout.getvalue())
            self.assertEqual(compiled["pacing_summary"]["usable_s"], 10.5)
            self.assertEqual(compiled["warnings"], ["salmon_dha 结束于片尾最后 1.5s 内，建议提前至前序空档"])
            self.assertEqual(plan_icons.compile_icon_brief(brief(12, first, proposal(start=7)))["warnings"], [])

            stdout = StringIO()
            with redirect_stdout(stdout):
                cli.main(["compile", str(source), "-", "--tail-guard", "0"])
            compiled = json.loads(stdout.getvalue())
            self.assertEqual(compiled["pacing_summary"]["tail_guard_s"], 0)
            self.assertEqual(compiled["pacing_summary"]["usable_s"], 12)
            self.assertEqual(compiled["warnings"], [])

    def test_inject_fails_closed_on_existing_visual_tracks_and_ignores_nonvisual_tracks(self):
        for track_name in ("纯文字排版", "AI空镜", "医生人名条"):
            with self.subTest(track_name=track_name), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                draft_path = new_draft(root / "draft.json", 15_000_000)
                draft = read_json(draft_path)
                draft["tracks"].append({"name": track_name, "type": "video", "segments": [{
                    "material_id": "main",
                    "target_timerange": {"start": 3_000_000, "duration": 2_000_001},
                }]})
                write_json(draft_path, draft)
                placements = plan_icons.compile_icon_brief(brief(15, proposal(start=5)))
                placements["pacing_summary"].pop("max_recommended")
                with self.assertRaisesRegex(ValueError, rf"草稿视觉占位轨「{track_name}」 3–5\.000001s 重叠"):
                    icon_track.inject_icon_track(
                        draft_path, placements, cache_dir=root / "cache",
                    )

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw = root / "raw.png"
            render_test_icon(raw)
            draft_path = new_draft(root / "draft.json", 15_000_000)
            draft = read_json(draft_path)
            for name in ("主口播", "章节进度条"):
                draft["tracks"].append({"name": name, "type": "video", "segments": [{
                    "material_id": "main",
                    "target_timerange": {"start": 2_000_000, "duration": 5_000_000},
                }]})
            draft["tracks"].append({"name": "纯文字排版", "type": "video", "segments": [{
                "material_id": "main",
                "target_timerange": {"start": 2_000_000, "duration": 5_000_000},
            }]})
            write_json(draft_path, draft)
            placements = plan_icons.compile_icon_brief(brief(15, proposal(start=3)))
            placements["items"][0]["source"] = str(raw)
            result = icon_track.inject_icon_track(
                draft_path, placements, cache_dir=root / "cache", allow_draft_track_overlap=True,
            )
            self.assertEqual(result["count"], 1)

    def test_cli_routes_all_commands(self):
        for subcommand, module, entrypoint, forwarded in (
            ("compile", plan_icons, "compile_main", ["fixture", "--flag"]),
            ("plan", plan_icons, "legacy_plan_main", ["fixture", "--flag"]),
            ("generate", icon_track, "main", ["generate", "fixture", "--flag"]),
            ("inject", icon_track, "main", ["fixture", "--flag"]),
            ("alpha", remove_bg, "main", ["fixture", "--flag"]),
        ):
            with self.subTest(subcommand=subcommand), patch.object(module, entrypoint, return_value=0) as entry:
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
                    source = write_json(episode / "icon_brief.json", {**brief(15, proposal(start=5.5)), "episode_id": f"ep{ep}"})
                    output = episode / "icon_placements.json"
                    draft = new_draft(episode / "draft_content.json", 15_000_000)
                    local = episode / "icons_cache"
                    self.assertEqual(cli.main([
                        "compile", str(source), str(output), "--avoid-ranges", str(avoid),
                        "--kinetic-manifest", str(kinetic), "--min-gap", "5", "--seed", "81",
                    ]), 0)
                    placements = read_json(output)
                    self.assertEqual(placements["pacing_summary"]["available_s"], 11)
                    self.assertEqual(placements["pacing_summary"]["min_gap_s"], 5)
                    self.assertEqual(placements["avoid_ranges"], [
                        {"start_s": 3.0, "end_s": 5.0}, {"start_s": 10.0, "end_s": 12.0},
                    ])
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
                            plan_cache_file(shared, placements).unlink()
                            self.assertEqual(cli.main(args), 0)

                    self.assertEqual(len(calls), 1)
                    self.assertEqual(transport.call_count, 2)  # first episode POST and GET only
                    local_png = plan_cache_file(local, placements)
                    png = local_png.read_bytes()
                    self.assertEqual(struct.unpack(">IIBB", png[16:26]), (512, 512, 8, 6))
                    if ep == 1:
                        self.assertEqual((shared / local_png.name).read_bytes(), png)
                        first_png = png
                    else:
                        self.assertEqual(png, first_png)

                    result = read_json(draft)
                    self.assertEqual(len(result["tracks"]), 2)
                    self.assertEqual(result["tracks"][1]["name"], "图标叠加")
                    self.assertEqual(len(result["materials"]["videos"]), 2)
                    self.assertEqual(result["materials"]["videos"][1]["path"], str(local_png))
                    segment, = result["tracks"][1]["segments"]
                    self.assertEqual(segment["target_timerange"], {"start": 5_500_000, "duration": 3_500_000})
                    self.assertEqual(segment["render_index"], 11500)
                    self.assertEqual(segment["clip"]["scale"], {"x": 0.34, "y": 0.34})

                self.assertEqual(calls, [{
                    "conceptId": "salmon_dha", "prompt": placements["items"][0]["prompt"],
                    "size": "1024x1024", "seed": 81,
                }])

    def test_zero_items_clears_only_old_icon_track_and_needs_no_http(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            main_track = {"name": "主视频", "segments": [{"material_id": "main", "extra_material_refs": []}]}
            icon_track_data = {
                "name": "已改名的模块轨", "hunyuan_icon_managed": True,
                "segments": [{"material_id": "icon", "extra_material_refs": ["icon_speed"]}],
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
            draft = new_draft(root / "draft_content.json", 13_000_000)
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
            self.assertEqual(list(local.iterdir()), [])
            self.assertFalse(shared.exists())


class PlacementRegressionTests(unittest.TestCase):
    def test_dual_end_fields_must_agree_for_both_manifests(self):
        for argument, container, label in (
            ("avoid_ranges", "shots", "全屏避让"), ("kinetic_manifest", "clips", "纯文字排版"),
        ):
            for end, duration in (
                (2, 9), (2, True), (2, -1), (2, 0), (2, Decimal("NaN")), (2, Decimal("Infinity")),
                (True, 1), (Decimal("Infinity"), 1), (1, 1), (2, Decimal("1.0010006")),
            ):
                data = {container: [{"start_s": 1, "end_s": end, "duration_s": duration}]}
                with self.subTest(argument=argument, end=end, duration=duration):
                    with self.assertRaisesRegex(ValueError, rf"{label}\[1\].*end_s=.*start_s \+ duration_s="):
                        plan_icons.compile_icon_brief(brief(12), **{argument: data})
            data = {container: [{"start_s": 1, "end_s": 2, "duration_s": Decimal("1.0010000000000001")}]}
            self.assertEqual(plan_icons.compile_icon_brief(brief(12), **{argument: data})["items"], [])

    def test_dual_end_uses_later_endpoint_for_avoidance_density_and_kinetic(self):
        data = brief(21.0005, proposal(start=2.0005))
        for end, length in ((2, 1.001), (2.001, 1)):
            with self.subTest(end=end, length=length):
                timed = [{"id": "beat_1", "start_s": 1, "end_s": end, "duration_s": length}]
                with self.assertRaisesRegex(ValueError, r"1–2\.001s 重叠"):
                    plan_icons.compile_icon_brief(data, avoid_ranges={"shots": timed})
                with self.assertRaisesRegex(ValueError, "纯文字排版拍 beat_1"):
                    plan_icons.compile_icon_brief(data, kinetic_manifest={"clips": timed})
                with_kinetic = plan_icons.compile_icon_brief(
                    data, kinetic_manifest={"clips": timed}, allow_kinetic_overlap=True,
                )
                self.assertRegex(with_kinetic["warnings"][-1], r"beat_1（1–2\.001s）同屏重叠")
                without_items = plan_icons.compile_icon_brief(brief(18.500999), avoid_ranges=timed)
                self.assertEqual(without_items["avoid_ranges"], [{"start_s": 1, "end_s": 2.001}])
                self.assertEqual(without_items["pacing_summary"]["avoid_total_s"], 1.001)
                self.assertEqual(without_items["pacing_summary"]["max_recommended"], 7)

    def test_dual_end_rounds_decimal_sum_before_checking_microsecond_overlap(self):
        placement = brief(11, proposal(start=2))
        timestamp = Decimal("1.0000004")
        interval = {"start_s": timestamp, "duration_s": timestamp}
        for avoid in (interval, {**interval, "end_s": 2}):
            with self.subTest(avoid=avoid):
                with self.assertRaisesRegex(ValueError, r"1–2\.000001s 重叠"):
                    plan_icons.compile_icon_brief(placement, avoid_ranges=[avoid])

    def test_direct_v3_inject_rejects_invalid_placements_before_config(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            draft = new_draft(root / "draft.json", 12_000_000)
            # A longer declared duration cannot overrule the real main track.
            overstated = read_json(draft)
            overstated["duration"] = 100_000_000
            write_json(draft, overstated)
            original = draft.read_bytes()
            item = proposal(prompt="测试图标")
            cases = [
                ([dict(item, start_s=True)], {}, "有限数字"),
                ([dict(item, start_s="2")], {}, "有限数字"),
                ([dict(item, start_s=float("nan"))], {}, "有限数字"),
                ([dict(item, start_s=float("inf"))], {}, "有限数字"),
                ([dict(item, start_s=-0.2)], {}, "start_s"),
                ([dict(item, duration_s=True)], {}, "有限数字"),
                ([dict(item, duration_s=1.499999)], {}, "1.5–4.5"),
                ([dict(item, duration_s=4.51)], {}, "1.5–4.5"),
                ([dict(item, concept_id="bad/name")], {}, "concept_id"),
                ([dict(item, concept_id="a" * 65)], {}, "concept_id"),
                ([item, dict(item, concept_id="SALMON_DHA", start_s=9)], {"min_gap_s": 0}, "重复 concept_id"),
                ([dict(item, concept_id=str(i)) for i in range(9)], {}, "实际 9 个，推荐上限 5"),
                ([item], {"max_recommended": 0}, "推荐上限 0"),
                ([item], {"max_recommended": True}, "max_recommended"),
                ([item], {"min_gap_s": False}, "min_gap_s"),
                ([item], {"min_gap_s": -1.5}, "min_gap_s"),
                ([item], {"tail_guard_s": -1}, "tail_guard_s"),
                ([item, dict(item, concept_id="second", start_s=5.999999)], {}, "冷却间隔"),
                ([dict(item, start_s=99)], {"duration_s": 100}, "越过片尾"),
                ([dict(item, start_s=10, duration_s=2.5)], {}, "越过片尾"),
                ([dict(item, start_s=10.500001, duration_s=1.5)], {}, "裁剪后过短"),
            ]
            with patch.object(icon_track, "load_http_config") as config, patch.object(icon_track, "_call_cloudbase_http") as http:
                for items, pacing, error in cases:
                    with self.subTest(error=error, pacing=pacing):
                        plan = write_json(root / "placements.json", {
                            "schema_version": 4, "pacing_summary": pacing, "items": items,
                        })
                        with self.assertRaisesRegex(ValueError, error):
                            cli.main(["inject", str(plan), "--draft", str(draft),
                                      "--cache-dir", str(root / "cache"), "--auto-generate"])
                config.assert_not_called()
                http.assert_not_called()
            self.assertEqual(draft.read_bytes(), original)

    def test_direct_v3_inject_recomputes_density_before_using_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            draft = root / "draft.json"
            eight = [proposal(str(i), i * 2, 1.5, prompt="测试图标") for i in range(8)]
            for duration, cases in (
                (16_400_000, [
                    (eight, {}, "实际 8 个，推荐上限 7"),
                    (eight, {"pacing_summary": {"duration_s": 16.4, "max_recommended": 17}},
                     r"max_recommended 17 超过推荐上限 7"),
                    (eight[:1], {"pacing_summary": {"duration_s": 50, "max_recommended": 8}},
                     r"max_recommended 8 超过推荐上限 7"),
                ]),
                (30_000_000, [
                    (eight, {"avoid_ranges": [{"start_s": 14.9, "end_s": 35},
                                              {"start_s": 22, "end_s": 28}]}, "实际 8 个，推荐上限 7"),
                ]),
            ):
                new_draft(draft, duration)
                data = read_json(draft)
                data["duration"] = 60_000_000  # The top-level declaration cannot expand the main track.
                write_json(draft, data)
                original = draft.read_bytes()
                with patch.object(icon_track, "load_http_config") as config, patch.object(icon_track, "_call_cloudbase_http") as http:
                    for items, fields, error in cases:
                        with self.subTest(duration=duration, fields=fields):
                            plan = write_json(root / "placements.json", {"schema_version": 3, "items": items, **fields})
                            with self.assertRaisesRegex(ValueError, error):
                                cli.main(["inject", str(plan), "--draft", str(draft), "--cache-dir", str(root / "cache"),
                                          "--auto-generate"])
                    config.assert_not_called()
                    http.assert_not_called()
                self.assertEqual(draft.read_bytes(), original)
                self.assertFalse((root / "cache").exists())

    def test_short_icons_and_compact_default_gap_in_compile_and_inject(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = root / "icon.png"
            image.write_bytes(png_bytes())
            draft = new_draft(root / "draft.json", 12_000_000, source=image)
            first, second = proposal("first", 0, 1.5), proposal("second", 2, 1.5)
            source = write_json(root / "brief.json", brief(12, first, second))
            output = root / "placements.json"
            self.assertEqual(cli.main(["compile", str(source), str(output)]), 0)
            plan = read_json(output)
            self.assertEqual(plan["pacing_summary"].pop("min_gap_s"), 0.5)
            expected = [(0, 1.5), (2, 1.5)]
            self.assertEqual([(item["start_s"], item["duration_s"]) for item in plan["items"]], expected)
            for item in plan["items"]:
                item.update(source=str(image), already_transparent=True)
            cache_dir = root / "cache"
            result = icon_track.inject_icon_track(draft, plan, cache_dir=cache_dir)
            self.assertEqual([(item["start_s"], item["duration_s"]) for item in result["items"]], expected)
            original = draft.read_bytes()

            for changes, error in (
                ({"duration_s": 1.499999}, "1.5–4.5"),
                ({"start_s": 1.999999}, "冷却间隔 0.499999s"),
                ({"start_s": 1.499999}, "不得重叠"),
                ({"start_s": 10.500001}, "片尾裁剪后过短"),
            ):
                with self.subTest(changes=changes):
                    with self.assertRaisesRegex(ValueError, error):
                        plan_icons.compile_icon_brief(brief(12, first, {**second, **changes}))
                    valid_first, valid_second = plan["items"]
                    invalid = {**plan, "items": [valid_first, {**valid_second, **changes}]}
                    with self.assertRaisesRegex(ValueError, error):
                        icon_track.inject_icon_track(draft, invalid, cache_dir=cache_dir)
                    self.assertEqual(draft.read_bytes(), original)

    def test_three_episode_keyword_plan_compiles_injects_and_verifies_twenty_icons(self):
        duration_us = 211_733_000
        episode_ranges = [(0, 70_000_000), (70_000_000, 140_000_000), (140_000_000, duration_us)]
        episode_windows = [
            (2_000_000, 7_400_000), (12_000_000, 17_400_000), (25_000_000, 30_400_000),
            (38_000_000, 40_700_000), (50_000_000, 52_700_000), (64_000_000, 66_600_000),
        ]
        free = [(offset + start, offset + end)
                for offset, _ in episode_ranges for start, end in episode_windows]
        gaps = [(0, 0), *free, (duration_us, duration_us)]
        occupied = [(end, next_start) for (_, end), (next_start, _) in zip(gaps, gaps[1:]) if end < next_start]
        tracks = {"AI 空镜": occupied[::3], "纯文字排版": occupied[1::3], "医生人名条": occupied[2::3]}

        def to_plan_ranges(intervals):
            return [{"start_s": start / 1_000_000, "end_s": end / 1_000_000} for start, end in intervals]

        keywords = [
            ("folic", 2, 1.5, "叶酸胶囊"), ("dose", 4, 1.5, "剂量刻度"),
            ("calendar", 12, 1.5, "备孕日历"), ("embryo", 14, 1.5, "胎儿发育"),
            ("report", 25, 3.5, "检查报告"), ("bottle", 38, 2, "营养药瓶"),
            ("shield", 50, 2, "医学盾牌"),
        ]
        items = [
            proposal(f"ep{episode}_{concept}", offset / 1_000_000 + start, length,
                     visual_subject=f"立体{keyword}图标", subtitle_ref=keyword)
            for episode, ((offset, _), count) in enumerate(zip(episode_ranges, (7, 7, 6)), 1)
            for concept, start, length, keyword in keywords[:count]
        ]

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = root / "icon.png"
            image.write_bytes(png_bytes())
            draft = new_draft(root / "draft.json", duration_us, source=image)
            data = read_json(draft)
            main = data["tracks"][0]
            data["tracks"] = [
                {**main, "name": f"主口播 {i}", "segments": [
                    {**main["segments"][0], "target_timerange": {"start": start, "duration": end - start}},
                ]}
                for i, (start, end) in enumerate(episode_ranges, 1)
            ]
            for name, intervals in tracks.items():
                data["tracks"].append({"name": name, "type": "video", "draft_compose_source": "overlay",
                                       "segments": [{"material_id": "main", "target_timerange": {
                                           "start": start, "duration": end - start,
                                       }} for start, end in intervals]})
            write_json(draft, data)

            plan = plan_icons.compile_icon_brief(
                brief(211.733, *items), strict_density=True,
                avoid_ranges=to_plan_ranges(tracks["AI 空镜"] + tracks["医生人名条"]),
                kinetic_manifest={"clips": to_plan_ranges(tracks["纯文字排版"])},
            )
            pacing = plan["pacing_summary"]
            self.assertEqual((pacing["available_s"], pacing["usable_s"], pacing["free_window_count"]), (72.6, 72.6, 18))
            self.assertEqual((pacing["min_recommended"], pacing["max_recommended"], pacing["actual_count"]), (4, 27, 20))
            self.assertEqual([item["corner"] for item in plan["items"]], ["top_left"] * 20)
            self.assertEqual(plan["warnings"], [])
            for item in plan["items"]:
                item.update(source=str(image), already_transparent=True)
            plan_file = write_json(root / "placements.json", plan)
            self.assertEqual(cli.main(["inject", str(plan_file), "--draft", str(draft),
                                       "--cache-dir", str(root / "cache")]), 0)
            written_tracks = read_json(draft)["tracks"]
            segments = written_tracks[-1]["segments"]
            self.assertEqual(len(segments), 20)
            icon_ranges = [(time["start"], time["start"] + time["duration"])
                           for time in (segment["target_timerange"] for segment in segments)]
            self.assertEqual([sum(start <= left < right <= end for left, right in icon_ranges)
                              for start, end in episode_ranges], [7, 7, 6])
            for track in written_tracks[-4:-1]:
                for segment in track["segments"]:
                    time = segment["target_timerange"]
                    overlap_us = sum(max(0, min(right, time["start"] + time["duration"]) - max(left, time["start"]))
                                     for left, right in icon_ranges)
                    self.assertEqual(overlap_us, 0, track["name"])
            verified = verify_draft(draft)
            self.assertTrue(verified["ok"], verified)
            self.assertEqual(verified["duration_us"], duration_us)

    def test_inject_uses_compiled_tail_guard_and_scanned_avoidance_for_quota(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = root / "icon.png"
            image.write_bytes(png_bytes())
            draft = new_draft(root / "draft.json", 19_400_000, source=image)
            items = [proposal(str(i), start, 2.5) for i, start in enumerate((0, 6, 10.5))]
            plan = plan_icons.compile_icon_brief(
                brief(19.4, *items), avoid_ranges=[{"start_s": 13.3, "end_s": 16.3}],
                min_gap_s=0, tail_guard_s=0,
            )
            for item in plan["items"]:
                item.update(source=str(image), already_transparent=True)

            data = read_json(draft)
            data["tracks"].append({"name": "医生人名条", "type": "video", "segments": [{
                "material_id": "main", "target_timerange": {"start": 15_900_000, "duration": 1_900_000},
            }]})
            write_json(draft, data)
            cache = root / "cache"
            with self.assertRaisesRegex(ValueError, "max_recommended 10 超过推荐上限 9"):
                icon_track.inject_icon_track(draft, plan, cache_dir=cache)
            self.assertFalse(cache.exists())
            result = icon_track.inject_icon_track(draft, plan, cache_dir=cache, allow_draft_track_overlap=True)
            self.assertEqual(result["count"], 3)

    def test_compile_and_inject_share_endpoints_and_verify_draft(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = root / "synthetic.png"
            image.write_bytes(png_bytes())
            draft = new_draft(root / "draft.json", 11_000_000, source=image)
            first = proposal("a", Decimal("0.0000006"), Decimal("2.5000006"))
            second = proposal("b", Decimal("2.5000012"), 2.5)
            tail = proposal("tail", Decimal("9.5"), 1.55)
            plan = plan_icons.compile_icon_brief(brief(11, second, first), min_gap_s=0)
            self.assertEqual(plan["items"][0]["start_s"], 0.000001)
            self.assertEqual(plan["items"][0]["duration_s"], 2.5)
            for item in plan["items"]:
                item.update(source=str(image), already_transparent=True)
            plan_file = write_json(root / "placements.json", plan)
            cli.main(["inject", str(plan_file), "--draft", str(draft), "--cache-dir", str(root / "cache")])
            result = read_json(draft)
            self.assertEqual([segment["target_timerange"] for segment in result["tracks"][1]["segments"]], [
                {"start": 1, "duration": 2_500_000}, {"start": 2_500_001, "duration": 2_500_000},
            ])
            verification = verify_draft(draft)
            self.assertTrue(verification["ok"], verification)
            self.assertEqual(verification["duration_us"], 11_000_000)
            tail_plan = plan_icons.compile_icon_brief(brief(11, tail))
            tail_plan["items"][0].update(source=str(image), already_transparent=True)
            cli.main(["inject", str(write_json(plan_file, tail_plan)), "--draft", str(draft),
                      "--cache-dir", str(root / "cache")])
            self.assertEqual(read_json(draft)["tracks"][1]["segments"][0]["target_timerange"],
                             {"start": 9_500_000, "duration": 1_500_000})
            verification = verify_draft(draft)
            self.assertTrue(verification["ok"], verification)

            # An actual one-microsecond overlap with a compiled avoid range is rejected.
            with self.assertRaisesRegex(ValueError, "2.5–3s 重叠"):
                plan_icons.compile_icon_brief(brief(11, first), avoid_ranges=[{"start_s": 2.5, "end_s": 3}])
            plan["avoid_ranges"] = [{"start_s": 2.5, "end_s": 3}]
            plan["pacing_summary"].pop("max_recommended")
            before = draft.read_bytes()
            with self.assertRaisesRegex(ValueError, "重叠"):
                icon_track.inject_icon_track(draft, plan, cache_dir=root / "cache")
            self.assertEqual(draft.read_bytes(), before)

    def test_main_video_timeline_includes_trailing_photo_and_verifies(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = root / "still.png"
            image.write_bytes(png_bytes())
            draft = new_draft(root / "draft.json", 11_000_000, source=image)
            data = read_json(draft)
            segments = data["tracks"][0]["segments"]
            segments[0]["target_timerange"]["duration"] = 8_000_000
            segments.append({"material_id": "still", "render_index": 0,
                             "target_timerange": {"start": 8_000_000, "duration": 3_000_000}})
            data["materials"]["videos"].append({"id": "still", "path": str(image), "type": "photo"})
            write_json(draft, data)

            plan = plan_icons.compile_icon_brief(brief(11, proposal(start=6, duration=3)))
            plan["items"][0].update(source=str(image), already_transparent=True)
            plan_file = write_json(root / "placements.json", plan)
            self.assertEqual(cli.main(["inject", str(plan_file), "--draft", str(draft),
                                       "--cache-dir", str(root / "cache")]), 0)
            tracks = read_json(draft)["tracks"]
            self.assertEqual(tracks[0]["segments"], segments)
            self.assertEqual(tracks[1]["segments"][0]["target_timerange"], {"start": 6_000_000, "duration": 3_000_000})
            verified = verify_draft(draft)
            self.assertTrue(verified["ok"], verified)
            self.assertEqual(verified["duration_us"], 11_000_000)

    def test_lower_render_index_main_track_wins_over_first_muted_overlay(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = root / "icon.png"
            image.write_bytes(png_bytes())
            draft = new_draft(root / "draft.json", 11_000_000)
            data = read_json(draft)
            data["tracks"][0]["segments"][0]["render_index"] = 5
            data["tracks"].insert(0, {
                "name": "手工叠加", "type": "video", "segments": [{
                    "material_id": "manual", "render_index": 120, "volume": 0,
                    "target_timerange": {"start": 0, "duration": 5_000_000},
                }],
            })
            data["materials"]["videos"].append({"id": "manual", "path": str(image), "type": "photo"})
            write_json(draft, data)

            plan = plan_icons.compile_icon_brief(brief(11, proposal(start=6, duration=3)))
            plan["items"][0].update(source=str(image), already_transparent=True)
            plan_file = write_json(root / "placements.json", plan)
            self.assertEqual(cli.main(["inject", str(plan_file), "--draft", str(draft),
                                       "--cache-dir", str(root / "cache")]), 0)
            tracks = read_json(draft)["tracks"]
            self.assertEqual(tracks[:2], data["tracks"])
            segment, = tracks[2]["segments"]
            self.assertEqual(segment["target_timerange"], {"start": 6_000_000, "duration": 3_000_000})
            verified = verify_draft(draft)
            self.assertTrue(verified["ok"], verified)
            self.assertEqual(verified["duration_us"], 11_000_000)

    def test_missing_segment_render_index_ignores_main_track_render_index(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = root / "icon.png"
            image.write_bytes(png_bytes())
            draft = new_draft(root / "draft.json", 11_000_000)
            data = read_json(draft)
            main = data["tracks"][0]
            main["render_index"] = 150
            del main["segments"][0]["render_index"]
            main["segments"][0]["volume"] = 1
            data["tracks"].append({
                "name": "手工叠加", "type": "video", "segments": [{
                    "material_id": "manual", "render_index": 120, "volume": 0,
                    "target_timerange": {"start": 0, "duration": 5_000_000},
                }],
            })
            data["materials"]["videos"].append({"id": "manual", "path": str(draft), "type": "video"})
            write_json(draft, data)
            verified = verify_draft(draft)
            self.assertTrue(verified["ok"], verified)

            plan = plan_icons.compile_icon_brief(brief(11, proposal(start=6, duration=3)))
            plan["items"][0].update(source=str(image), already_transparent=True)
            plan_file = write_json(root / "placements.json", plan)
            self.assertEqual(cli.main(["inject", str(plan_file), "--draft", str(draft),
                                       "--cache-dir", str(root / "cache")]), 0)
            tracks = read_json(draft)["tracks"]
            self.assertEqual(tracks[:2], data["tracks"])
            segment, = tracks[2]["segments"]
            self.assertEqual(segment["target_timerange"], {"start": 6_000_000, "duration": 3_000_000})
            verified = verify_draft(draft)
            self.assertTrue(verified["ok"], verified)
            self.assertEqual(verified["duration_us"], 11_000_000)

    def test_decimal_json_and_cli_keep_original_numeric_boundaries(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, output = root / "brief.json", root / "placements.json"
            data = brief(16.5, *(proposal(str(i), i * 1.5, 1.5) for i in range(10)))
            source.write_text(json.dumps(data).replace('"duration_s": 16.5', '"duration_s": 16.4999994999999999'),
                              encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "实际 10 个，推荐上限 9"):
                cli.main(["compile", str(source), str(output), "--min-gap", "0"])

            for number, error in (
                ("7.5500000000000001", "越过片尾"), ("-1e-400", "start_s"),
                ("1e30", "86400"), ("86400.000000000000001", "86400"),
                ("NaN", "有限数字"), ("Infinity", "有限数字"), ("true", "有限数字"),
            ):
                with self.subTest(number=number):
                    raw = json.dumps(brief(11, proposal(start=777)))
                    source.write_text(raw.replace('"start_s": 777', f'"start_s": {number}'), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, error):
                        cli.main(["compile", str(source), str(output)])
            write_json(source, brief(11, proposal()))
            for gap in ("-1e-400", "NaN", "Inf", "86400.0000000000001"):
                with self.subTest(gap=gap), self.assertRaisesRegex(ValueError, "min_gap_s"):
                    cli.main(["compile", str(source), str(output), f"--min-gap={gap}"])
            self.assertFalse(output.exists())

            cli.main(["compile", str(source), str(output), "--min-gap=-0"])
            self.assertEqual(read_json(output)["pacing_summary"]["min_gap_s"], 0)

    def test_plan_accepts_relative_input_named_compile(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "compile").write_text("孕前要补充叶酸", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(Path(cli.__file__).resolve()), "plan", "compile", "-"],
                cwd=folder, capture_output=True, encoding="utf-8", check=True,
            )
            self.assertEqual(json.loads(result.stdout)["icons"][0]["concept_id"], "folic_capsule")


class DraftProtectionTests(unittest.TestCase):
    def test_manual_same_name_survives_cleanup_and_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = root / "synthetic.png"
            image.write_bytes(png_bytes())
            draft = new_draft(root / "draft.json", 11_000_000)
            data = read_json(draft)
            manual = {"name": "图标叠加", "type": "video", "segments": [{"material_id": "manual"}]}
            managed = {"name": "改过名的模块轨", "hunyuan_icon_managed": True, "segments": [{"material_id": "old"}]}
            data["tracks"].extend([manual, managed])
            data["materials"]["videos"].extend([{"id": "manual", "type": "photo"}, {"id": "old"}])
            write_json(draft, data)
            cache = root / "cache"
            icon_track.inject_icon_track(draft, {"schema_version": 3, "items": []}, cache_dir=cache)
            self.assertEqual(read_json(draft)["tracks"], [data["tracks"][0], manual])

            plan = {"schema_version": 3, "items": [proposal(source=str(image), already_transparent=True)]}
            for _ in range(2):
                icon_track.inject_icon_track(draft, plan, cache_dir=cache)
                result = read_json(draft)
                self.assertEqual(result["tracks"][:2], [data["tracks"][0], manual])
                self.assertEqual(len(result["tracks"]), 3)
                self.assertIs(result["tracks"][2]["hunyuan_icon_managed"], True)
                self.assertEqual(result["tracks"][2]["name"], "图标叠加")
                self.assertEqual(result["materials"]["videos"][:2], data["materials"]["videos"][:2])
                self.assertEqual(len(result["materials"]["videos"]), 3)
                self.assertEqual(len(result["materials"]["speeds"]), 1)

    def test_empty_cleanup_preserves_shared_refs_and_is_byte_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            main = {"type": "video", "segments": [{
                "material_id": "shared", "extra_material_refs": ["shared_speed", "via_extra", "effect"],
            }]}
            managed = {"hunyuan_icon_managed": True, "segments": [
                {"material_id": "shared", "extra_material_refs": ["shared_speed", "unused_speed"]},
                {"material_id": "via_extra"}, {"material_id": "unused"},
            ]}
            draft = write_json(root / "draft.json", {
                "tracks": [main, managed], "materials": {
                    "videos": [{"id": name} for name in ("shared", "via_extra", "unused")],
                    "speeds": [{"id": name} for name in ("shared_speed", "unused_speed")],
                    "video_effects": [{"id": "effect"}],
                },
            })
            placements = {"schema_version": 3, "items": []}
            icon_track.inject_icon_track(draft, placements, cache_dir=root / "cache")
            self.assertEqual(read_json(draft), {
                "tracks": [main], "materials": {
                    "videos": [{"id": "shared"}, {"id": "via_extra"}],
                    "speeds": [{"id": "shared_speed"}], "video_effects": [{"id": "effect"}],
                },
            })
            original = draft.read_bytes()
            icon_track.inject_icon_track(draft, placements, cache_dir=root / "cache")
            self.assertEqual(draft.read_bytes(), original)
            self.assertFalse((root / "cache").exists())

    def test_existing_dangling_subtitle_extra_refs_are_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            draft = new_draft(root / "draft.json", 11_000_000)
            data = read_json(draft)
            subtitle = {"type": "text", "segments": [{"material_id": "caption", "extra_material_refs": ["old", "old"]}]}
            data["tracks"].append(subtitle)
            data["materials"]["texts"] = [{"id": "caption", "content": "保留字幕"}]
            write_json(draft, data)
            self.assertTrue(verify_draft(draft)["ok"])
            image = root / "icon.png"
            image.write_bytes(png_bytes())
            plan = write_json(root / "placements.json", {
                "schema_version": 3, "items": [proposal(source=str(image), already_transparent=True)],
            })
            results = []
            inject = icon_track.inject_icon_track

            def capture_result(*args, **kwargs):
                result = inject(*args, **kwargs)
                results.append(result)
                return result

            with patch.object(icon_track, "inject_icon_track", side_effect=capture_result):
                self.assertEqual(cli.main(["inject", str(plan), "--draft", str(draft),
                                           "--cache-dir", str(root / "cache")]), 0)
            self.assertEqual(results[0]["preexisting_dangling_extra_refs"], 1)
            result = read_json(draft)
            self.assertEqual(result["tracks"][1], subtitle)
            segment, = result["tracks"][2]["segments"]
            self.assertIn(segment["material_id"], {row["id"] for row in result["materials"]["videos"]})
            self.assertEqual(segment["extra_material_refs"], [row["id"] for row in result["materials"]["speeds"]])
            self.assertTrue(verify_draft(draft)["ok"])

    def test_dangling_primary_ref_blocks_atomic_draft_write(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for segment, error in (
                ({"material_id": "missing"}, "悬空素材引用.*missing"),
                ({"material_id": ""}, "material_id 缺少素材引用"),
            ):
                with self.subTest(segment=segment):
                    draft = write_json(root / "draft.json", {
                        "tracks": [{"type": "text", "segments": [segment]}], "materials": {"texts": [{"id": "caption"}]},
                    })
                    original = draft.read_bytes()
                    with self.assertRaisesRegex(ValueError, error):
                        icon_track.inject_icon_track(draft, {"schema_version": 3, "items": []}, cache_dir=root / "cache")
                    self.assertEqual(draft.read_bytes(), original)

    def test_cleanup_cannot_introduce_new_dangling_extra_ref(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            draft = new_draft(root / "draft.json", 11_000_000)
            data = read_json(draft)
            data["tracks"][0]["segments"][0]["extra_material_refs"] = ["old", "shared_speed"]
            data["tracks"].append({"hunyuan_icon_managed": True, "segments": [
                {"material_id": "unused", "extra_material_refs": ["shared_speed"]},
            ]})
            data["materials"]["videos"].append({"id": "unused"})
            data["materials"]["speeds"].append({"id": "shared_speed"})
            write_json(draft, data)
            original = draft.read_bytes()
            prune = icon_track._prune_materials

            def faulty_prune(materials, unreferenced):
                prune(materials, unreferenced | {"shared_speed"})

            with patch.object(icon_track, "_prune_materials", side_effect=faulty_prune):
                with self.assertRaisesRegex(ValueError, "新的悬空素材引用.*shared_speed"):
                    icon_track.inject_icon_track(draft, {"schema_version": 3, "items": []}, cache_dir=root / "cache")
            self.assertEqual(draft.read_bytes(), original)
            self.assertFalse((root / "cache").exists())


class CacheRegressionTests(unittest.TestCase):
    def test_validate_adam7_rgba_checks_all_pass_lengths_and_filters(self):
        # Exact column/row counts for each pass in a 512×512 Adam7 image.
        shapes = ((64, 64), (64, 64), (128, 64), (128, 128), (256, 128), (256, 256), (512, 256))
        passes = [bytearray((b"\0" + b"\xff\xf5\x89\xff" * columns) * rows) for columns, rows in shapes]
        pixels = b"".join(passes)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "adam7.png"
            path.write_bytes(png_bytes(interlace=1, pixels=pixels))
            remove_bg.validate_rgba_png(path)
            for index, pass_data in enumerate(passes):
                with self.subTest(pass_index=index):
                    pass_data[0] = 5
                    path.write_bytes(png_bytes(interlace=1, pixels=b"".join(passes)))
                    with self.assertRaisesRegex(ValueError, "滤波类型无效"):
                        remove_bg.validate_rgba_png(path)
                    pass_data[0] = 0
            path.write_bytes(png_bytes(interlace=1, pixels=pixels[:-1]))
            with self.assertRaisesRegex(ValueError, "扫描线长度不符"):
                remove_bg.validate_rgba_png(path)

    def test_validate_png_checks_structure_crc_deflate_dimensions_and_filters(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "candidate.png"
            good = png_bytes()
            path.write_bytes(good)
            remove_bg.validate_rgba_png(path)
            corrupt_crc = bytearray(good)
            corrupt_crc[32] ^= 1
            bad_inputs = {
                "empty": b"", "text": b"not png", "header only": good[:33],
                "truncated": good[:-1], "trailing": good + b"x", "bad CRC": corrupt_crc,
                "wrong dimensions": png_bytes(width=511), "wrong color type": png_bytes(color_type=2),
                "invalid deflate": png_bytes(compressed=b"invalid"),
                "truncated zlib": png_bytes(compressed=zlib.compress(b"\0" * 512 * 2049)[:-1]),
                "too many pixels": png_bytes(pixels=b"\0" * (512 * 2049 + 1)),
                "too few pixels": png_bytes(pixels=b"\0"),
                "invalid filter": png_bytes(pixels=b"\5" + b"\0" * (512 * 2049 - 1)),
            }
            for failure, data in bad_inputs.items():
                with self.subTest(failure=failure):
                    path.write_bytes(data)
                    with self.assertRaisesRegex(ValueError, "无效 RGBA PNG"):
                        remove_bg.validate_rgba_png(path)

    def test_bad_local_and_shared_cache_fail_closed_then_regenerate(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw = root / "raw.png"
            render_test_icon(raw)
            plan = plan_icons.compile_icon_brief(brief(15, proposal()))
            for bad_tier, bad_png in (("local", b""), ("shared", png_bytes()[:33]), ("local", png_bytes(width=128))):
                with self.subTest(tier=bad_tier, bytes=len(bad_png)), tempfile.TemporaryDirectory(dir=root) as ep:
                    episode = Path(ep)
                    cache, shared = episode / "local", episode / "shared"
                    bad_path = plan_cache_file(episode / bad_tier, plan)
                    bad_path.parent.mkdir()
                    bad_path.write_bytes(bad_png)
                    draft = new_draft(episode / "draft.json", 15_000_000)
                    original = draft.read_bytes()
                    with self.assertRaisesRegex(ValueError, "无效 RGBA PNG"):
                        icon_track.inject_icon_track(draft, plan, cache_dir=cache, shared_cache=shared)
                    self.assertEqual(draft.read_bytes(), original)
                    self.assertEqual(bad_path.read_bytes(), bad_png)

                    with mock_cloudbase(raw, []) as transport:
                        icon_track.inject_icon_track(draft, plan, cache_dir=cache, shared_cache=shared,
                                                     http_config=(ENDPOINT, TEST_TOKEN))
                    self.assertEqual(transport.call_count, 2)
                    remove_bg.validate_rgba_png(plan_cache_file(cache, plan))
                    self.assertEqual(plan_cache_file(cache, plan).read_bytes(), plan_cache_file(shared, plan).read_bytes())

    def test_local_source_png_must_also_pass_validation_on_inject(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "bad.png"
            source.write_bytes(png_bytes()[:33])
            draft = new_draft(root / "draft.json", 11_000_000)
            original = draft.read_bytes()
            plan = {"schema_version": 3, "items": [proposal(source=str(source), already_transparent=True)]}
            with self.assertRaisesRegex(ValueError, "无效 RGBA PNG"):
                icon_track.inject_icon_track(draft, plan, cache_dir=root / "cache")
            self.assertEqual(draft.read_bytes(), original)

    def test_source_png_crc_is_checked_before_ffmpeg_by_suffix_or_signature(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            draft = new_draft(root / "draft.json", 11_000_000)
            original = draft.read_bytes()
            good = png_bytes(width=32, height=48, color_type=2)
            corrupt = bytearray(good)
            first_idat_length, = struct.unpack_from(">I", corrupt, 33)
            corrupt[33 + 8 + first_idat_length] ^= 1  # Leave the compressed pixels intact.
            cache = root / "cache"
            for name, image, error in (("raw.PNG", corrupt, "IDAT.*CRC32"),
                                       ("raw.bin", corrupt, "IDAT.*CRC32"),
                                       ("short.png", good[:-1], "截断"),
                                       ("fake.PNG", b"not a PNG", "签名错误")):
                with self.subTest(name=name), patch.object(remove_bg.subprocess, "run") as ffmpeg:
                    source = root / name
                    source.write_bytes(image)
                    plan = {"schema_version": 3, "items": [proposal(source=str(source))]}
                    with self.assertRaisesRegex(ValueError, error):
                        icon_track.inject_icon_track(draft, plan, cache_dir=cache)
                    ffmpeg.assert_not_called()
                    self.assertEqual(draft.read_bytes(), original)
                    self.assertEqual(list(cache.iterdir()), [])

            rgb, jpg = root / "rgb.png", root / "photo.jpg"
            rgb.write_bytes(good)
            render_test_icon(jpg)
            for source in (rgb, jpg):
                with self.subTest(source=source):
                    plan = {"schema_version": 3, "items": [proposal(source=str(source), prompt="测试原图")]}
                    result = icon_track.inject_icon_track(draft, plan, cache_dir=cache)
                    remove_bg.validate_rgba_png(Path(result["items"][0]["alpha_png"]))

    def test_source_png_scanlines_are_checked_before_ffmpeg_by_inject_and_alpha(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            draft = new_draft(root / "draft.json", 11_000_000)
            original = draft.read_bytes()
            rgb_row = b"\0" * (1 + 32 * 3)
            rgb = rgb_row * 24
            compressed = zlib.compress(rgb)
            output, cache = root / "alpha.png", root / "cache"
            bad_streams = {
                "truncated deflate": compressed[:len(compressed) // 2],
                "missing checksum": compressed[:-1],
                "trailing data": compressed + b"extra",
                "short scanline data": zlib.compress(rgb[:-1]),
                "invalid filter": zlib.compress(rgb_row * 23 + b"\5" + rgb_row[1:]),
            }
            for suffix in (".png", ".dat"):
                source = root / f"raw{suffix}"
                plan = {"schema_version": 3, "items": [proposal(source=str(source))]}
                plan_file = write_json(root / "placements.json", plan)
                for failure, stream in bad_streams.items():
                    with self.subTest(suffix=suffix, failure=failure), patch.object(remove_bg.subprocess, "run") as ffmpeg:
                        source.write_bytes(png_bytes(width=32, height=24, color_type=2, compressed=stream))
                        error = r"无效源 PNG.*(?:IDAT .*扫描线长度|扫描线滤波类型)"
                        with self.assertRaisesRegex(ValueError, error):
                            cli.main(["inject", str(plan_file), "--draft", str(draft), "--cache-dir", str(cache)])
                        with self.assertRaisesRegex(ValueError, error):
                            cli.main(["alpha", str(source), str(output)])
                        ffmpeg.assert_not_called()
                        self.assertEqual(draft.read_bytes(), original)
                        self.assertFalse(output.exists())
                        self.assertEqual(list(cache.iterdir()), [])

            # Exercise real FFmpeg with packed grayscale, Adam7 palette, and 16-bit grayscale with alpha.
            # A 3×3 Adam7 image has six scanlines across its nonempty passes.
            for name, valid in {
                "rgb.dat": png_bytes(width=32, height=24, color_type=2, pixels=rgb),
                "gray.png": png_bytes(width=9, height=3, color_type=0, depth=1, pixels=b"\0" * 9),
                "palette.png": png_bytes(width=3, height=3, color_type=3, depth=2, interlace=1,
                                         palette=b"\0\0\0", pixels=b"\0" * 12),
                "gray_alpha.png": png_bytes(width=3, height=2, color_type=4, depth=16, pixels=b"\0" * 26),
            }.items():
                with self.subTest(name=name):
                    source = root / name
                    source.write_bytes(valid)
                    self.assertEqual(cli.main(["alpha", str(source), str(output)]), 0)
                    remove_bg.validate_rgba_png(output)

    def test_asset_paths_reject_symlink_ancestors_before_ffmpeg_or_http(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            actual, linked = root / "actual", root / "linked"
            actual.mkdir()
            linked.symlink_to(actual, target_is_directory=True)
            image = actual / "image.png"
            image.write_bytes(png_bytes())
            file_link = root / "file-link.png"
            file_link.symlink_to(image)
            draft = new_draft(root / "draft.json", 11_000_000)
            original = draft.read_bytes()
            cache = root / "cache"
            legacy = write_json(root / "plan.json", {"icons": [{"concept_id": "heart"}]})
            with patch.object(remove_bg.subprocess, "run") as ffmpeg, patch.object(icon_track, "load_http_config") as config:
                for source in (linked / "image.png", file_link):
                    for transparent in (True, False):
                        with self.subTest(source=source, already_transparent=transparent):
                            item = proposal(source=str(source), already_transparent=transparent)
                            with self.assertRaisesRegex(ValueError, "符号链接"):
                                icon_track.inject_icon_track(draft, {"schema_version": 3, "items": [item]}, cache_dir=cache)
                for source, output in ((linked / "image.png", root / "alpha.png"), (image, linked / "alpha.png")):
                    with self.subTest(source=source, output=output), self.assertRaisesRegex(ValueError, "符号链接"):
                        cli.main(["alpha", str(source), str(output)])
                plan = plan_icons.compile_icon_brief(brief(11, proposal()))
                for local, shared in ((linked / "cache", None), (cache, linked / "shared")):
                    with self.subTest(local=local, shared=shared), self.assertRaisesRegex(ValueError, "符号链接"):
                        icon_track.inject_icon_track(draft, plan, cache_dir=local, shared_cache=shared, get_http_config=config)
                with self.assertRaisesRegex(ValueError, "符号链接"):
                    cli.main(["generate", str(legacy), "--cache-dir", str(linked / "cache")])
                ffmpeg.assert_not_called()
                config.assert_not_called()
            self.assertEqual(draft.read_bytes(), original)
            self.assertEqual(list(actual.iterdir()), [image])

    def test_visual_fingerprint_prevents_local_and_shared_mixups_and_folds_case(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw_a, raw_b = root / "red.png", root / "blue.png"
            render_test_icon(raw_a)
            from PIL import Image, ImageDraw
            blue_img = Image.new("RGB", (512, 512))
            ImageDraw.Draw(blue_img).ellipse((70, 70, 440, 440), fill="blue")
            blue_img.save(raw_b)
            red = plan_icons.compile_icon_brief(brief(15, proposal("heart", visual_subject="红色健康心脏")))
            blue = plan_icons.compile_icon_brief(brief(15, proposal("heart", visual_subject="蓝色磨砂心电图")))
            uppercase = plan_icons.compile_icon_brief(brief(15, proposal("HEART", visual_subject="红色健康心脏")))
            cache, shared = root / "local", root / "shared"
            draft = new_draft(root / "draft.json", 15_000_000)
            calls = []
            for plan, raw in ((red, raw_a), (blue, raw_b)):
                with mock_cloudbase(raw, calls):
                    icon_track.inject_icon_track(draft, plan, cache_dir=cache, shared_cache=shared,
                                                 http_config=(ENDPOINT, TEST_TOKEN))
            self.assertEqual([call["prompt"] for call in calls], [red["items"][0]["prompt"], blue["items"][0]["prompt"]])
            self.assertNotEqual(plan_cache_file(cache, red), plan_cache_file(cache, blue))
            self.assertNotEqual(plan_cache_file(cache, red).read_bytes(), plan_cache_file(cache, blue).read_bytes())
            self.assertRegex(plan_cache_file(cache, red).name, r"^heart_[0-9a-f]{16}_alpha\.png$")
            second_cache = root / "episode2"
            with patch.object(icon_track, "load_http_config") as config, patch.object(icon_track, "_call_cloudbase_http") as http:
                icon_track.inject_icon_track(draft, uppercase, cache_dir=second_cache, shared_cache=shared,
                                             get_http_config=config)
                config.assert_not_called()
                http.assert_not_called()
            self.assertEqual(plan_cache_file(second_cache, uppercase).read_bytes(), plan_cache_file(shared, red).read_bytes())

    def test_key_background_separates_local_and_shared_cache_entries(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw = root / "raw.png"
            render_test_icon(raw)
            draft = new_draft(root / "draft.json", 15_000_000)
            local, shared = root / "local", root / "shared"
            plan = plan_icons.compile_icon_brief(brief(15, proposal("heart")))
            plan["style_id"] = "frosted_3d"  # Legacy custom key colors permit full-frame backgrounds.
            calls, paths = [], {}
            for background in ("black", "white", "black"):
                plan["items"][0]["key_bg"] = background
                with mock_cloudbase(raw, calls):
                    result = icon_track.inject_icon_track(draft, plan, cache_dir=local, shared_cache=shared,
                                                          http_config=(ENDPOINT, TEST_TOKEN))
                path = plan_cache_file(local, plan)
                self.assertEqual(result["items"][0]["alpha_png"], str(path))
                self.assertEqual(path.read_bytes(), (shared / path.name).read_bytes())
                paths[background] = path
            self.assertEqual(len(calls), 2)
            self.assertNotEqual(paths["black"], paths["white"])
            self.assertNotEqual(paths["black"].read_bytes(), paths["white"].read_bytes())

            second_cache = root / "episode2"
            with patch.object(icon_track, "load_http_config") as config:
                for background in ("white", "black"):
                    plan["items"][0]["key_bg"] = background
                    icon_track.inject_icon_track(draft, plan, cache_dir=second_cache, shared_cache=shared, get_http_config=config)
                    self.assertEqual(plan_cache_file(second_cache, plan).read_bytes(), paths[background].read_bytes())
                config.assert_not_called()

    def test_legacy_generate_accepts_only_valid_promptless_preseed_and_is_lazy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cache = root / "cache"
            cache.mkdir()
            image = cache / "heart_alpha.png"
            image.write_bytes(png_bytes())
            plan = write_json(root / "plan.json", {"icons": [{"concept_id": "HEART"}]})
            with patch.object(icon_track, "load_http_config") as config, patch.object(icon_track, "_call_cloudbase_http") as http:
                self.assertEqual(cli.main(["generate", str(plan), "--cache-dir", str(cache)]), 0)
                image.write_bytes(image.read_bytes()[:33])
                with self.assertRaisesRegex(ValueError, "无效 RGBA PNG"):
                    cli.main(["generate", str(plan), "--cache-dir", str(cache)])
                image.unlink()
                image.symlink_to(root / "missing.png")
                with self.assertRaisesRegex(ValueError, "符号链接"):
                    cli.main(["generate", str(plan), "--cache-dir", str(cache)])
                config.assert_not_called()
                http.assert_not_called()

    def test_inject_checks_later_cache_paths_and_ids_before_config_or_http(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            draft = new_draft(root / "draft.json", 30_000_000)
            original = draft.read_bytes()
            plan = plan_icons.compile_icon_brief(brief(30, proposal("first"), proposal("second", 15)))
            target = root / "unrelated.png"
            target.write_bytes(png_bytes())
            local, shared = root / "local", root / "shared"
            local.mkdir()
            shared.mkdir()
            with patch.object(icon_track, "load_http_config") as config, patch.object(icon_track, "_call_cloudbase_http") as http:
                for directory in (local, shared):
                    with self.subTest(directory=directory):
                        link = plan_cache_file(directory, plan, index=1)
                        link.symlink_to(target)
                        with self.assertRaisesRegex(ValueError, "符号链接"):
                            icon_track.inject_icon_track(draft, plan, cache_dir=local, shared_cache=shared,
                                                         get_http_config=config)
                        link.unlink()
                linked_root = root / "linked"
                linked_root.symlink_to(shared, target_is_directory=True)
                with self.assertRaisesRegex(ValueError, "符号链接"):
                    icon_track.inject_icon_track(draft, plan, cache_dir=local, shared_cache=linked_root / "child",
                                                 get_http_config=config)
                plan["items"][1]["concept_id"] = "x" * 65
                with self.assertRaisesRegex(ValueError, "concept_id"):
                    icon_track.inject_icon_track(draft, plan, cache_dir=local, shared_cache=shared,
                                                 get_http_config=config)
                config.assert_not_called()
                http.assert_not_called()
            self.assertEqual(draft.read_bytes(), original)
            self.assertEqual(list(local.iterdir()) + list(shared.iterdir()), [])
            self.assertEqual(target.read_bytes(), png_bytes())

    def test_download_or_current_replace_failure_never_publishes_shared(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            draft = new_draft(root / "draft.json", 15_000_000)
            original = draft.read_bytes()
            plan = plan_icons.compile_icon_brief(brief(15, proposal()))
            image = root / "download.png"
            local, shared = root / "local", root / "shared"
            with patch.object(icon_track.urllib.request, "urlopen", side_effect=OSError("GET failed")), patch.object(
                icon_track, "_call_cloudbase_http", return_value={"tempFileURL": IMAGE_URL},
            ):
                with self.assertRaisesRegex(OSError, "GET failed"):
                    icon_track.inject_icon_track(draft, plan, cache_dir=local, shared_cache=shared,
                                                 http_config=(ENDPOINT, TEST_TOKEN))
            self.assertEqual(list(local.iterdir()), [])
            self.assertFalse(shared.exists())

            image.write_bytes(b"broken download")
            with mock_cloudbase(image, []), self.assertRaises(subprocess.CalledProcessError):
                icon_track.inject_icon_track(draft, plan, cache_dir=local, shared_cache=shared,
                                             http_config=(ENDPOINT, TEST_TOKEN))
            self.assertEqual(list(local.iterdir()), [])
            self.assertFalse(shared.exists())

            render_test_icon(image)
            current = plan_cache_file(local, plan)
            real_replace = icon_track.os.replace

            def fail_current(source, destination):
                if destination == current:
                    raise OSError("current replace failed")
                return real_replace(source, destination)

            with mock_cloudbase(image, []), patch.object(icon_track.os, "replace", side_effect=fail_current):
                with self.assertRaisesRegex(OSError, "current replace failed"):
                    icon_track.inject_icon_track(draft, plan, cache_dir=local, shared_cache=shared,
                                                 http_config=(ENDPOINT, TEST_TOKEN))
            self.assertEqual(list(local.iterdir()), [])
            self.assertFalse(shared.exists())
            self.assertEqual(draft.read_bytes(), original)

    def test_second_item_and_draft_failures_preserve_existing_shared_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw = root / "raw.png"
            render_test_icon(raw)
            plan = plan_icons.compile_icon_brief(brief(30, proposal("first"), proposal("second", 15)))
            real_key, real_replace = icon_track.key_icon_to_transparent_png, icon_track.os.replace
            for failure, local_count in (("GET", 0), ("FFmpeg", 0), ("cache replace", 1), ("draft replace", 2)):
                with self.subTest(failure=failure), tempfile.TemporaryDirectory(dir=root) as episode:
                    work = Path(episode)
                    draft = new_draft(work / "draft.json", 30_000_000)
                    original = draft.read_bytes()
                    local, shared = work / "local", work / "shared"
                    shared.mkdir()
                    existing = shared / "existing_alpha.png"
                    existing.write_bytes(png_bytes())
                    second = plan_cache_file(local, plan, index=1)
                    calls = []

                    def key(input_path, output_path, **kwargs):
                        if failure == "FFmpeg" and calls[-1]["conceptId"] == "second":
                            output_path.write_bytes(b"partial PNG")
                            raise OSError("FFmpeg failed")
                        return real_key(input_path, output_path, **kwargs)

                    def replace(source, destination):
                        if (failure == "cache replace" and destination == second
                                or failure == "draft replace" and destination == draft):
                            raise OSError(f"{failure} failed")
                        return real_replace(source, destination)

                    with mock_cloudbase(raw, calls) as transport, patch.object(
                        icon_track, "key_icon_to_transparent_png", side_effect=key,
                    ), patch.object(icon_track.os, "replace", side_effect=replace):
                        respond = transport.side_effect

                        def urlopen(request, *, timeout):
                            if failure == "GET" and request.get_method() == "GET" and calls[-1]["conceptId"] == "second":
                                raise OSError("GET failed")
                            return respond(request, timeout=timeout)

                        transport.side_effect = urlopen
                        with self.assertRaisesRegex(OSError, f"{failure} failed"):
                            icon_track.inject_icon_track(draft, plan, cache_dir=local, shared_cache=shared,
                                                         http_config=(ENDPOINT, TEST_TOKEN))
                    self.assertEqual([call["conceptId"] for call in calls], ["first", "second"])
                    self.assertEqual(set(work.iterdir()), {draft, local, shared})
                    self.assertEqual(draft.read_bytes(), original)
                    self.assertEqual({path.name: path.read_bytes() for path in shared.iterdir()},
                                     {existing.name: png_bytes()})
                    self.assertEqual(set(local.iterdir()), {plan_cache_file(local, plan, i) for i in range(local_count)})

    def test_shared_replace_failure_warns_after_commit_and_retry_backfills_without_http(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw, draft = root / "raw.png", new_draft(root / "draft.json", 30_000_000)
            render_test_icon(raw)
            original = draft.read_bytes()
            plan = plan_icons.compile_icon_brief(brief(30, proposal("first"), proposal("second", 15)))
            plan_file = write_json(root / "placements.json", plan)
            config = write_json(root / "config.json", {"endpoint": ENDPOINT, "token": TEST_TOKEN})
            local, shared = root / "local", root / "shared"
            first, second = (plan_cache_file(shared, plan, i) for i in range(2))
            args = ["inject", str(plan_file), "--draft", str(draft), "--cache-dir", str(local),
                    "--shared-cache", str(shared), "--auto-generate", "--config", str(config)]
            real_replace, real_inject = icon_track.os.replace, icon_track.inject_icon_track
            results = []

            def replace(source, destination):
                if destination == second:
                    self.assertNotEqual(draft.read_bytes(), original)
                    raise OSError("second shared replace failed")
                return real_replace(source, destination)

            def inject(*args, **kwargs):
                result = real_inject(*args, **kwargs)
                results.append(result)
                return result

            calls, stderr = [], StringIO()
            with mock_cloudbase(raw, calls) as transport, patch.dict(icon_track.os.environ, EMPTY_HTTP_ENV), patch.object(
                icon_track, "inject_icon_track", side_effect=inject,
            ):
                with patch.object(icon_track.os, "replace", side_effect=replace), redirect_stderr(stderr):
                    self.assertEqual(cli.main(args), 0)
                self.assertEqual(transport.call_count, 4)
                self.assertEqual([call["conceptId"] for call in calls], ["first", "second"])
                warning, = results[-1]["shared_cache_warnings"]
                for detail in ("草稿已提交", str(second), "未同步完成", "second shared replace failed", "重试补齐"):
                    self.assertIn(detail, warning)
                self.assertIn(warning, stderr.getvalue())
                self.assertEqual(results[-1]["count"], 2)
                self.assertEqual(set(shared.iterdir()), {first})
                self.assertEqual({path.name for path in local.iterdir()}, {first.name, second.name})
                verified = verify_draft(draft)
                self.assertTrue(verified["ok"], verified)

                transport.reset_mock()
                with patch.object(icon_track, "load_http_config", side_effect=AssertionError("cache hit loaded config")):
                    for damaged in (False, True):
                        with self.subTest(damaged=damaged):
                            if damaged:
                                second.write_bytes(b"corrupt")
                            self.assertEqual(cli.main(args), 0)
                            self.assertEqual(results[-1]["shared_cache_warnings"], [])
                            self.assertEqual(set(shared.iterdir()), {first, second})
                            for path in (first, second):
                                self.assertEqual(path.read_bytes(), (local / path.name).read_bytes())
                            verified = verify_draft(draft)
                            self.assertTrue(verified["ok"], verified)
                transport.assert_not_called()

    def test_standalone_alpha_keeps_existing_output_on_ffmpeg_or_validation_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw, output = root / "raw.png", root / "alpha.png"
            raw.write_bytes(png_bytes())
            original = png_bytes()
            output.write_bytes(original)

            for ffmpeg_fails in (True, False):
                with self.subTest(ffmpeg_fails=ffmpeg_fails):
                    def render_bad(cmd, **kwargs):
                        Path(cmd[-1]).write_bytes(b"partial")
                        if ffmpeg_fails:
                            raise subprocess.CalledProcessError(1, cmd)
                    with patch.object(remove_bg.subprocess, "run", side_effect=render_bad):
                        with self.assertRaises(subprocess.CalledProcessError if ffmpeg_fails else ValueError):
                            cli.main(["alpha", str(raw), str(output)])
                    self.assertEqual(output.read_bytes(), original)
                    self.assertEqual(set(root.iterdir()), {raw, output})


if __name__ == "__main__":
    unittest.main()
