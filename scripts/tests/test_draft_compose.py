from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
from itertools import count
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

from PIL import Image


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from draft_compose import (
    _parse_layer_spec, assert_unencrypted_draft, clean_subtitles, main, overlay, pack_draft,
    repair_editable, update_ledger, verify_draft,
)
from verify_cut_semantics import verify_plan


class DraftComposeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "voice.mp4").write_bytes(b"video")
        (self.source / "voice.wav").write_bytes(b"audio")
        self.draft_path = self.source / "draft_content.json"
        self.draft = {"duration": 2_000_000, "tracks": [{"type": "video", "name": "口播", "segments": [
            {"material_id": "video1", "target_timerange": {"start": 0, "duration": 1_000_000}},
            {"material_id": "video1", "target_timerange": {"start": 1_000_000, "duration": 1_000_000}}]}],
            "materials": {"videos": [{"id": "video1", "path": "voice.mp4"}], "audios": [{"path": "voice.wav"}]}}
        self.write_draft()

    def write_draft(self):
        self.draft_path.write_text(json.dumps(self.draft), encoding="utf-8")

    def run_cli(self, *args):
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(main(list(map(str, args))), 0)
        return json.loads(stdout.getvalue())

    def assert_native_video_fields(self, material, custom=None):
        expected = {
            "audio_fade": None, "category_id": "", "category_name": "local", "check_flag": 63487,
            "crop": {
                "lower_left_x": 0.0, "lower_left_y": 1.0, "lower_right_x": 1.0, "lower_right_y": 1.0,
                "upper_left_x": 0.0, "upper_left_y": 0.0, "upper_right_x": 1.0, "upper_right_y": 0.0,
            },
            "crop_ratio": "free", "crop_scale": 1.0, "local_material_id": "",
            "material_id": "", "media_path": "", "width": 1080, "height": 1920,
        }
        expected.update(custom or {})
        self.assertEqual({key: material[key] for key in expected}, expected)

    def assert_native_segment_fields(self, segment, custom=None):
        expected = {
            "common_keyframes": [], "keyframe_refs": [], "enable_adjust": True,
            "enable_color_correct_adjust": False, "enable_color_curves": True,
            "enable_color_match_adjust": False, "enable_color_wheels": True, "enable_lut": True,
            "enable_smart_color_adjust": False, "hdr_settings": {"intensity": 1.0, "mode": 1, "nits": 1000},
            "is_tone_modify": False, "last_nonzero_volume": 1.0, "reverse": False,
            "track_attribute": 0, "track_render_index": 0, "uniform_scale": {"on": True, "value": 1.0},
        }
        expected.update(custom or {})
        self.assertEqual({key: segment[key] for key in expected}, expected)

    def test_unencrypted_bom_and_reject_encrypted(self):
        self.draft_path.write_text("\ufeff  \n" + json.dumps(self.draft), encoding="utf-8")
        self.assertEqual(assert_unencrypted_draft(self.draft_path)["duration"], 2_000_000)
        self.draft_path.write_bytes(b"encrypted")
        with self.assertRaises(ValueError):
            assert_unencrypted_draft(self.draft_path)

    def test_verify_timing_materials_and_digest(self):
        result = verify_draft(self.draft_path)
        self.assertTrue(result["ok"])
        self.assertEqual(result["duration_us"], 2_000_000)
        self.assertEqual(result["sha256"], hashlib.sha256(self.draft_path.read_bytes()).hexdigest())
        self.draft["tracks"][0]["segments"][1]["target_timerange"]["start"] = 900_000
        self.write_draft()
        self.assertIn("重叠", str(verify_draft(self.draft_path)["problems"]))
        self.draft["tracks"][0]["segments"][1]["target_timerange"]["start"] = 1_100_000
        self.write_draft()
        self.assertIn("空隙", str(verify_draft(self.draft_path)["problems"]))
        (self.source / "voice.wav").unlink()
        self.assertIn("audios", str(verify_draft(self.draft_path)["problems"]))
        self.draft["tracks"].insert(0, {"type": "video", "segments": []})
        self.write_draft()
        self.assertIn("主视频轨", str(verify_draft(self.draft_path)["problems"]))
        self.draft["tracks"].pop(0)
        self.draft["materials"]["videos"] = []
        self.write_draft()
        self.assertIn("未绑定", str(verify_draft(self.draft_path)["problems"]))

    def make_relay_draft(self):
        tracks = []
        for i in range(5):
            start = i * 2_000_000
            segments = [{"material_id": "video1", "target_timerange": {
                "start": start + offset, "duration": 1_000_000}} for offset in (0, 1_000_000)]
            tracks.append({"type": "video", "segments": segments})
            tracks.append({"type": "text", "segments": [
                {"target_timerange": {"start": start, "duration": 2_000_000}}]})
        self.draft.update(duration=10_000_000, tracks=tracks)
        return tracks

    def test_verify_five_video_and_five_subtitle_tracks(self):
        tracks = self.make_relay_draft()
        tracks.reverse()  # Track order is independent of timeline order.
        self.write_draft()
        result = verify_draft(self.draft_path)
        self.assertEqual(result["problems"], [])
        self.assertTrue(result["ok"])
        self.assertEqual(result["duration_us"], 10_000_000)

    def test_verify_relay_errors(self):
        for location, delta, expected in (
            ("boundary", 1, "视频轨间空隙：2000000–2000001"),
            ("boundary", -1, "视频轨间重叠：1999999 < 2000000"),
            ("internal", 1, "第 2 条视频轨空隙：3000000–3000001"),
            ("internal", -1, "第 2 条视频轨重叠：2999999 < 3000000"),
            ("duration", 1, "总时长不符：声明 10000001，接龙视频轨 10000000"),
        ):
            with self.subTest(location=location, delta=delta):
                tracks = self.make_relay_draft()
                if location == "duration":
                    self.draft["duration"] += delta
                else:
                    index = 0 if location == "boundary" else 1
                    timerange = tracks[2]["segments"][index]["target_timerange"]
                    timerange["start"] += delta
                    timerange["duration"] -= delta
                self.write_draft()
                result = verify_draft(self.draft_path)
                self.assertFalse(result["ok"])
                self.assertEqual(result["problems"], [expected])
                self.assertEqual(result["duration_us"], 10_000_000)

    def test_muted_high_layer_relay_in_either_order(self):
        first, second = self.draft["tracks"][0]["segments"]
        first.update(volume=0, render_index=3)
        tracks = [{"type": "video", "segments": [seg]} for seg in (first, second)]
        for order in (tracks, tracks[::-1]):
            with self.subTest(first=order[0]):
                self.draft["tracks"] = order
                self.write_draft()
                result = verify_draft(self.draft_path)
                self.assertEqual(result["problems"], [])
                self.assertEqual(result["duration_us"], 2_000_000)

    def make_muted_voice_track(self, start):
        material_id = "a" * 32
        self.draft["materials"]["videos"].append({"id": material_id, "path": "voice.mp4"})
        return {"id": "b" * 32, "type": "video", "name": "口播", "segments": [{
            "id": "c" * 32, "material_id": material_id, "name": "口播片段",
            "volume": 0.0, "visible": True, "speed": 1.0, "render_index": 1,
            "source_timerange": {"start": 0, "duration": 1_000_000},
            "target_timerange": {"start": start, "duration": 1_000_000}}]}

    def test_muted_uuid_voice_track_is_main_timeline(self):
        self.draft.update(duration=1_000_000, tracks=[self.make_muted_voice_track(0)])
        self.write_draft()
        result = verify_draft(self.draft_path)
        self.assertTrue(result["ok"], result["problems"])
        self.assertEqual(result["duration_us"], 1_000_000)

    def test_muted_uuid_voice_track_completes_relay_in_either_order(self):
        first = self.draft["tracks"][0]
        first["segments"].pop()
        second = self.make_muted_voice_track(1_000_000)
        for tracks in ([first, second], [second, first]):
            with self.subTest(muted_first=tracks[0] is second):
                self.draft["tracks"] = tracks
                self.write_draft()
                result = verify_draft(self.draft_path)
                self.assertTrue(result["ok"], result["problems"])
                self.assertEqual(result["duration_us"], 2_000_000)

    def test_generated_overlay_cannot_extend_timeline(self):
        for name in ("空镜", "镜头 B"):
            with self.subTest(name=name):
                manifest = self.root / "clips.json"
                manifest.write_text(json.dumps([{"path": "source/voice.mp4",
                    "start_sec": 1, "duration_sec": 1}]), encoding="utf-8")
                out = self.root / name
                overlay(self.draft_path, manifest, out, name, skip_process_check=True)
                path = out / "draft_content.json"
                draft = assert_unencrypted_draft(path)
                shot_track = draft["tracks"][-1]
                self.assertEqual(shot_track["draft_compose_source"], "overlay")
                if name == "空镜":
                    del shot_track["draft_compose_source"]  # Legacy default track.
                shot_track["segments"][0]["target_timerange"]["start"] = 2_000_000
                draft["duration"] = 3_000_000
                for order in (draft["tracks"], draft["tracks"][::-1]):
                    draft["tracks"] = order
                    path.write_text(json.dumps(draft), encoding="utf-8")
                    result = verify_draft(path)
                    self.assertFalse(result["ok"])
                    self.assertIn("超出主时间线", str(result["problems"]))
                    self.assertEqual(result["duration_us"], 2_000_000)

    def test_generated_overlay_over_negative_render_layer(self):
        for seg in self.draft["tracks"][0]["segments"]:
            seg["render_index"] = -2
        self.write_draft()
        manifest = self.root / "clips.json"
        manifest.write_text(json.dumps([{"path": "source/voice.mp4",
            "start_sec": .5, "duration_sec": 1}]), encoding="utf-8")
        out = self.root / "negative"
        result = overlay(self.draft_path, manifest, out, skip_process_check=True)
        self.assertEqual(result["problems"], [])
        tracks = assert_unencrypted_draft(out / "draft_content.json")["tracks"]
        self.assertEqual(tracks[-1]["segments"][0]["render_index"], -1)
        with self.assertRaisesRegex(ValueError, "母稿"):
            overlay(out / "draft_content.json", manifest, self.root / "duplicate", skip_process_check=True)
        # Also exercise layer inference without producer identifiers.
        self.draft["tracks"].insert(0, {"type": "video", "segments": [{
            "material_id": "video1", "volume": 0, "render_index": -1,
            "target_timerange": {"start": 500_000, "duration": 1_000_000}}]})
        self.write_draft()
        self.assertEqual(verify_draft(self.draft_path)["problems"], [])

    def test_microseconds_require_json_integers(self):
        timerange = self.draft["tracks"][0]["segments"][1]["target_timerange"]
        for obj, field in ((timerange, "start"), (timerange, "duration"), (self.draft, "duration")):
            original = obj[field]
            for invalid in (original + .9, float(original), str(original), True, False, None):
                with self.subTest(top_level=obj is self.draft, field=field, value=invalid):
                    obj[field] = invalid
                    self.write_draft()
                    result = verify_draft(self.draft_path)
                    self.assertFalse(result["ok"])
                    self.assertIn(field, str(result["problems"]))
                    self.assertIn("整数", str(result["problems"]))
            obj[field] = original

    def test_overlay_independent_directory_and_unchanged_main(self):
        clip = self.root / "shot.mp4"
        clip.write_bytes(b"shot")
        manifest = self.root / "clips.json"
        manifest.write_text(json.dumps([{"path": "shot.mp4", "start_sec": .5,
                                         "duration_sec": 1, "label": "镜01"}]), encoding="utf-8")
        original = self.draft_path.read_bytes()
        out = self.root / "out"
        result = overlay(self.draft_path, manifest, out, skip_process_check=True)
        self.assertTrue(result["ok"])
        self.assertEqual(self.draft_path.read_bytes(), original)
        output = assert_unencrypted_draft(out / "draft_content.json")
        self.assertEqual(output["tracks"][0], self.draft["tracks"][0])
        self.assertEqual(output["tracks"][-1]["name"], "空镜")
        self.assertEqual(Path(output["materials"]["videos"][-1]["path"]), clip.resolve())
        with self.assertRaises(ValueError):
            overlay(self.draft_path, manifest, out, skip_process_check=True)

    def test_compose_parses_windows_drive_letter(self):
        clips = Path(r"F:\path\clips.json")
        self.assertEqual(_parse_layer_spec(r"F:\path\clips.json:10000:AI空镜"), (clips, 10000, "AI空镜"))
        self.assertEqual(_parse_layer_spec(r"F:\path\clips.json:11000"), (clips, 11000, "空镜"))

    def test_compose_help_names_layers_that_must_precede_kinetic(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout), self.assertRaises(SystemExit) as exit_result:
            main(["compose", "--help"])
        self.assertEqual(exit_result.exception.code, 0)
        help_text = " ".join(stdout.getvalue().split())
        for label in ("namebar (11200)", "hunyuan-icon-gen (11500)", "12000", "scripts/pipeline_compose.py"):
            self.assertIn(label, help_text)

    def test_compose_stable_layer_order_matches_serial_overlays(self):
        layers = [
            (12000, "纯文字排版"), (11000, "章节进度条"), (10000, "AI空镜"), (11000, "同层第二轨"),
        ]
        manifests = []
        for index, (layer, name) in enumerate(layers):
            media = self.root / f"asset-{index}.mp4"
            media.write_bytes(bytes([index]))
            clips = self.root / f"clips-{index}.json"
            clips.write_text(json.dumps([{"path": media.name, "start_sec": .5, "duration_sec": 1}]),
                             encoding="utf-8")
            manifests.append((layer, name, clips))

        source_bytes = self.draft_path.read_bytes()
        composed = self.root / "composed"
        args = ["compose", "--draft", str(self.draft_path), "--out", str(composed)]
        for layer, name, clips in manifests:
            args.extend(("--layer", f"{clips}:{layer}:{name}"))
        ids = count(1)
        with (patch("draft_compose.uuid.uuid4", side_effect=lambda: UUID(int=next(ids))),
              patch("draft_compose.assert_jianying_closed") as check,
              redirect_stdout(io.StringIO())):
            self.assertEqual(main(args), 0)
            check.assert_called_once()

        serial = self.draft_path
        ids = count(1)
        with patch("draft_compose.uuid.uuid4", side_effect=lambda: UUID(int=next(ids))):
            for index, (layer, name, clips) in enumerate(sorted(manifests, key=lambda row: row[0])):
                destination = self.root / f"serial-{index}"
                overlay(serial, clips, destination, name, render_index=layer)
                serial = destination / serial.name
        output = composed / self.draft_path.name
        self.assertEqual(output.read_bytes(), serial.read_bytes())
        self.assertEqual(verify_draft(output), verify_draft(serial))
        tracks = assert_unencrypted_draft(output)["tracks"][1:]
        self.assertEqual([track["name"] for track in tracks], ["AI空镜", "章节进度条", "同层第二轨", "纯文字排版"])
        self.assertEqual([track["segments"][0]["render_index"] for track in tracks], [10000, 11000, 11000, 12000])
        self.assertEqual(self.draft_path.read_bytes(), source_bytes)

    def test_explicit_overlay_layer_stays_below_namebar_in_either_order(self):
        repo = Path(__file__).resolve().parents[2]
        png = self.root / "namebar.png"
        Image.new("RGBA", (1080, 1920)).save(png)
        clip = self.root / "clip.mp4"
        clip.write_bytes(b"shot")
        clips = self.root / "clips.json"
        clips.write_text(json.dumps([{"path": clip.name, "start_sec": .5, "duration_sec": 1}]), encoding="utf-8")

        def run(script, *args):
            result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(repo / script), *map(str, args)],
                                    capture_output=True, encoding="utf-8", check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        for namebar_first in (True, False):
            with self.subTest(namebar_first=namebar_first):
                self.write_draft()
                out = self.root / f"overlay-{namebar_first}"
                composed = out / self.draft_path.name
                namebar_target = self.draft_path if namebar_first else composed
                steps = [
                    ("namebar/cli.py", "inject", "--draft", namebar_target, "--png", png,
                     "--start-s", 0, "--duration-s", 2),
                    ("scripts/draft_compose.py", "overlay", "--draft", self.draft_path, "--clips", clips,
                     "--out", out, "--render-index", 10000),
                ]
                for script, *args in steps if namebar_first else reversed(steps):
                    run(script, *args)
                picture_tracks = {track["name"]: track["segments"][0]["render_index"]
                                  for track in assert_unencrypted_draft(composed)["tracks"]
                                  if track.get("draft_compose_source") == "overlay"}
                self.assertEqual(picture_tracks, {"空镜": 10000, "医生人名条": 11200})
                run("scripts/draft_compose.py", "verify-draft", composed, "--json")

    def test_ledger_idempotence_conflicts_and_dashboard(self):
        batch = self.root / "广济医疗-医生IP-打标素材" / "批次A"
        batch.mkdir(parents=True)
        dst = "标题_打标.MP4"
        (batch / dst).write_bytes(b"original")
        final = batch / "成果" / "draft_content.json"
        final.parent.mkdir()
        # The draft's relative media paths are resolved from its own directory.
        for media in ("voice.mp4", "voice.wav"):
            (final.parent / media).write_bytes(b"media")
        final.write_text(json.dumps(self.draft), encoding="utf-8")
        for _ in range(2):
            row = update_ledger(batch, "医生", "01", dst,
                                sets=["draft=成果/draft_content.json"], shots=[str(self.source / "voice.mp4")])
        self.assertEqual(len(json.loads((batch / "交付清单.json").read_text(encoding="utf-8"))["episodes"]), 1)
        self.assertEqual(len(row["files"]["shots"]), 1)
        with self.assertRaises(ValueError):
            update_ledger(batch, "另一人", "02", dst)
        (batch / "01_asr.txt").write_text("你好", encoding="utf-8")
        plan = batch / "plan.json"
        plan.write_text(json.dumps({"cuts": [{"id": "01", "asr_primary": "01_asr.txt",
                                              "must_present": ["你好"]}]}), encoding="utf-8")
        receipt = batch / "receipt.json"
        receipt.write_text(json.dumps(verify_plan(plan)), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "--plan"):
            update_ledger(batch, "医生", "01", dst, reviewer="验收员")
        row = update_ledger(batch, "医生", "01", dst, reviewer="验收员",
                            plan="plan.json", receipt="receipt.json", cut_id="01")
        self.assertEqual(row["review"]["sha256"], hashlib.sha256(final.read_bytes()).hexdigest())
        self.assertEqual(row["review"]["semantic"]["cut_id"], "01")
        self.assertEqual(len(row["review"]["media"]), 2)
        cover = batch / "封面.png"
        cover.write_bytes(b"cover")
        self.assertEqual(main(["ledger", "--batch-dir", str(batch), "--subject", "医生",
                               "--episode", "01", "--dst", dst, "--set",
                               "draft=成果/draft_content.json", "cover=封面.png"]), 0)
        self.assertEqual(json.loads((batch / "交付清单.json").read_text(encoding="utf-8"))["episodes"][0]["files"]["cover"], "封面.png")
        repo = Path(__file__).resolve().parents[2]
        dsh_node = Path.home() / ".dsh/dsh-runtimes/dsh-next-primary-runtime/dependencies/node/bin/node.exe"
        node_bin = str(dsh_node) if dsh_node.is_file() else "node"
        node = subprocess.run([node_bin, "--input-type=module", "-e",
            "import {buildData} from './cut-workbench-dashboard/index.js';"
            "console.log(JSON.stringify(buildData().batches[0].episodes[0]))",
            ], env={**os.environ, "WORKBENCH_ROOT": str(self.root)}, cwd=repo, encoding="utf-8", capture_output=True, check=True)
        episode = json.loads(node.stdout)
        self.assertTrue(episode["generated"])
        self.assertTrue(episode["reviewed"])
        final.write_text(final.read_text(encoding="utf-8") + " ", encoding="utf-8")
        node = subprocess.run([node_bin, "--input-type=module", "-e",
            "import {buildData} from './cut-workbench-dashboard/index.js';"
            "console.log(JSON.stringify(buildData().batches[0].episodes[0]))",
            ], env={**os.environ, "WORKBENCH_ROOT": str(self.root)}, cwd=repo, encoding="utf-8", capture_output=True, check=True)
        self.assertFalse(json.loads(node.stdout)["reviewed"])

    def test_ledger_review_rejects_stale_semantics_and_preserves_progress(self):
        batch = self.root / "batch"
        batch.mkdir()
        dst = "本期_打标.mp4"
        (batch / dst).write_bytes(b"video")
        (batch / "01_asr.txt").write_text("你好", encoding="utf-8")
        plan = batch / "plan.json"
        plan.write_text(json.dumps({"cuts": [{"id": "01", "asr_primary": "01_asr.txt",
                                              "must_present": ["你好"]}]}), encoding="utf-8")
        receipt = batch / "receipt.json"
        receipt.write_text(json.dumps(verify_plan(plan)), encoding="utf-8")
        row = update_ledger(batch, "医生", "01", dst,
                            sets=["edit=01_asr.txt", f"draft={self.draft_path}"])
        self.assertNotIn("review", row)
        with self.assertRaisesRegex(ValueError, "本期 cut_id"):
            update_ledger(batch, "医生", "01", dst, reviewer="验收员",
                          plan="plan.json", receipt="receipt.json", cut_id="02")
        (batch / "第二期.mp4").write_bytes(b"video")
        with self.assertRaisesRegex(ValueError, "episode 不符"):
            update_ledger(batch, "医生", "02", "第二期.mp4", reviewer="验收员",
                          sets=[f"draft={self.draft_path}"], plan="plan.json", receipt="receipt.json", cut_id="01")
        (batch / "01_asr.txt").write_text("改了", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "语义计划或回执"):
            update_ledger(batch, "医生", "01", dst, reviewer="验收员",
                          plan="plan.json", receipt="receipt.json", cut_id="01")
        self.assertEqual(json.loads((batch / "交付清单.json").read_text())["episodes"][0]["files"]["edit"], "01_asr.txt")

    def test_overlay_emits_editable_clip_and_dedicated_speed_bindings(self):
        manifest = self.root / "clips_editable.json"
        manifest.write_text(json.dumps([
            {"path": "source/voice.mp4", "start_sec": 0.0, "duration_sec": 0.8, "label": "shot1"},
            {"path": "source/voice.mp4", "start_sec": 1.0, "duration_sec": 0.8, "label": "shot2"},
        ]), encoding="utf-8")
        out = self.root / "editable_out"
        overlay(self.draft_path, manifest, out, "AI空镜", skip_process_check=True, render_index=10000)
        draft = assert_unencrypted_draft(out / "draft_content.json")
        track = draft["tracks"][-1]
        self.assertEqual(track["attribute"], 0)
        self.assertEqual(track["flag"], 0)
        videos = {video["id"]: video for video in draft["materials"]["videos"]}
        speed_ids = {s["id"] for s in draft["materials"]["speeds"]}
        seen = set()
        for seg in track["segments"]:
            self.assert_native_segment_fields(seg)
            self.assert_native_video_fields(videos[seg["material_id"]])
            self.assertEqual(seg["clip"]["scale"], {"x": 1.0, "y": 1.0})
            self.assertEqual(seg["clip"]["transform"], {"x": 0.0, "y": 0.0})
            self.assertTrue(seg["enable_adjust"])
            self.assertEqual(len(seg["extra_material_refs"]), 1)
            sp_id = seg["extra_material_refs"][0]
            self.assertIn(sp_id, speed_ids)
            self.assertNotIn(sp_id, seen)
            seen.add(sp_id)

    def test_repair_editable_backfills_missing_clip_and_dedupes_shared_speeds(self):
        shared_speed = {"id": "SHARED_SP", "mode": 1, "speed": 1.25, "type": "speed",
                        "curve_speed": {"speed_points": [{"speed": 1.5}]}, "custom": "保留"}
        self.draft["materials"]["speeds"] = [shared_speed]
        track = self.draft["tracks"][0]
        track["flag"] = 2
        first, second = track["segments"]
        first.update(extra_material_refs=["SHARED_SP"], clip={"scale": {"x": 0.7}},
                     uniform_scale={"value": 0.8}, reverse=True, enable_adjust=False,
                     common_keyframes=[{"id": "保留"}])
        second["extra_material_refs"] = ["effect", "SHARED_SP", "SHARED_SP"]
        self.draft["materials"]["videos"][0].update(check_flag=43, width=720, height=0)
        self.draft["materials"]["videos"].append({"id": "unused", "path": "voice.mp4", "width": -1})
        self.write_draft()
        res1 = repair_editable(self.draft_path)
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["fixed_tracks"], 1)
        self.assertEqual(res1["fixed_clips"], 2)
        self.assertEqual(res1["deduped_speeds"], 1)
        self.assertEqual(res1["fixed_video_dims"], 2)
        self.assertEqual(res1["fixed_material_flags"], 2)
        self.assertEqual(res1["fixed_segment_fields"], 2)
        repaired = assert_unencrypted_draft(self.draft_path)
        track = repaired["tracks"][0]
        self.assertEqual(track["flag"], 2)
        first, second = track["segments"]
        self.assertEqual(first["clip"]["scale"], {"x": 0.7, "y": 1.0})
        self.assert_native_segment_fields(first, {"uniform_scale": {"on": True, "value": 0.8},
                                                   "reverse": True, "enable_adjust": False,
                                                   "common_keyframes": [{"id": "保留"}]})
        self.assert_native_segment_fields(second)
        video, unused = repaired["materials"]["videos"]
        self.assert_native_video_fields(video, {"check_flag": 43, "width": 720})
        self.assert_native_video_fields(unused)
        original, cloned = repaired["materials"]["speeds"]
        self.assertNotEqual(original["id"], cloned["id"])
        self.assertEqual(original, shared_speed)
        self.assertEqual({**cloned, "id": original["id"]}, original)
        self.assertEqual(first["extra_material_refs"], [original["id"]])
        self.assertEqual(second["extra_material_refs"], ["effect", cloned["id"]])
        res2 = repair_editable(self.draft_path)
        self.assertTrue(all(value == 0 for key, value in res2.items()
                            if key.startswith("fixed_") or key == "deduped_speeds"))
        self.assertEqual(res2["sha256"], res1["sha256"])

    def test_clean_subtitles_maps_styles_across_deleted_and_collapsed_characters(self):
        text = "，第一个,吐到。，\n。每天一个蛋，  一杯奶、"
        payload = {"text": text, "language": "zh", "styles": [
            {"range": [1, 4], "name": "第一个"},
            {"range": [5, 7], "name": "吐到"},
            {"range": [19, 22], "name": "一杯奶"},
            {"range": [-20, 99], "name": "整段"},
            {"range": [7, 9], "name": "尾标点"},
            {"range": [17, 19], "name": "额外空格"},
            {"range": [7, 2], "name": "反向范围"},
        ]}
        self.draft["materials"]["texts"] = [
            {"content": json.dumps(payload, ensure_ascii=False)},
            {"content": "、每天一个蛋,一杯奶。 \r\n，，。"},
            {"content": json.dumps({"text": "，、。", "styles": [{"range": [0, 3]}]})},
            {"content": json.dumps({"text": "，😀，好", "styles": [{"range": [3, 4]}]})},
            {"content": '{"custom": [1, 2]}'},
            {"content": "原样"},
        ]
        self.write_draft()
        result = clean_subtitles(self.draft_path)
        self.assertEqual(result, {"ok": True, "cleaned_texts": 4, "removed_commas": 10,
                                  "recolored_highlights": 0,
                                  "sha256": verify_draft(self.draft_path)["sha256"]})
        rows = assert_unencrypted_draft(self.draft_path)["materials"]["texts"]
        cleaned = json.loads(rows[0]["content"])
        self.assertEqual(cleaned["text"], "第一个 吐到\n每天一个蛋 一杯奶")
        self.assertEqual(cleaned["language"], "zh")
        self.assertEqual(cleaned["styles"], [
            {"range": [0, 3], "name": "第一个"},
            {"range": [4, 6], "name": "吐到"},
            {"range": [13, 16], "name": "一杯奶"},
            {"range": [0, 16], "name": "整段"},
        ])
        self.assertEqual(rows[1]["content"], "每天一个蛋 一杯奶\r\n")
        self.assertEqual(json.loads(rows[2]["content"]), {"text": "", "styles": []})
        self.assertEqual(json.loads(rows[3]["content"]), {"text": "😀 好", "styles": [{"range": [2, 3]}]})
        self.assertEqual(rows[4:], self.draft["materials"]["texts"][4:])
        self.assertEqual(clean_subtitles(self.draft_path),
                         {**result, "cleaned_texts": 0, "removed_commas": 0})

    def test_clean_subtitles_cli_with_out_keeps_relative_media_resolvable(self):
        self.draft["materials"]["texts"] = [{"content": "甲,乙"}]
        self.write_draft()
        original = self.draft_path.read_bytes()
        out = self.root / "other" / "clean.json"
        result = self.run_cli("clean-subtitles", self.draft_path, "--out", out)
        self.assertEqual(result["cleaned_texts"], 1)
        self.assertEqual(result["removed_commas"], 1)
        self.assertEqual(self.draft_path.read_bytes(), original)
        self.assertEqual(json.loads(out.read_bytes())["materials"]["texts"], [{"content": "甲 乙"}])
        self.assertTrue(verify_draft(out)["ok"])

    def test_clean_subtitles_failed_validation_keeps_original_file(self):
        self.draft["materials"]["texts"] = [{"content": "甲，乙"}]
        self.write_draft()
        original = self.draft_path.read_bytes()
        (self.source / "voice.mp4").unlink()
        before = set(self.source.iterdir())
        with self.assertRaisesRegex(ValueError, "字幕清理后草稿校验失败"):
            clean_subtitles(self.draft_path)
        self.assertEqual(self.draft_path.read_bytes(), original)
        self.assertEqual(set(self.source.iterdir()), before)

    def test_pack_draft_classifies_referenced_media_and_uses_one_copy_per_source(self):
        batch = self.root / "batch"
        for group in ("a", "b"):
            (batch / group).mkdir(parents=True)
        tracks = self.draft["tracks"]
        videos = self.draft["materials"]["videos"]

        def add_video(mid, name, source, *, managed=False, local_only=False):
            row = {"id": mid}
            if local_only:
                row["local_path"] = str(source)
            else:
                row["path"] = str(source)
            videos.append(row)
            tracks.append({"type": "video", "name": name, "hunyuan_icon_managed": managed,
                           "segments": [{"material_id": mid, "volume": 0, "render_index": 10,
                                         "target_timerange": {"start": 100_000, "duration": 200_000}}]})

        # The first track is deliberately an overlay, and both same-name files carry different bytes.
        for mid, name, group, filename, options in (
            ("shot-a", "AI空镜 1", "a", "same.mp4", {}),
            ("shot-b", "Overlay 2", "b", "same.mp4", {"local_only": True}),
            ("text", "纯文字排版 overlay", "a", "text.mp4", {}),
            ("icon", "改过名的混元轨", "b", "icon.png", {"managed": True}),
            ("chapter", "章节进度条", "b", "chapter.mp4", {}),
            ("name", "医生人名条", "a", "name.png", {}),
            ("other", "手动贴图", "a", "other.png", {}),
        ):
            media = batch / group / filename
            media.write_bytes(mid.encode("utf-8"))
            if mid == "shot-b":
                media = Path("../batch/b/same.mp4")
            add_video(mid, name, media, **options)
        add_video("reuse", "AI空镜 3", Path("voice.mp4"))
        tracks.insert(0, tracks.pop(1))
        garbage = batch / "garbage.mp4"
        garbage.write_bytes(b"unused")
        videos.append({"id": "unused", "path": str(garbage)})
        (self.source / "unlisted.mp4").write_bytes(b"unlisted")
        self.draft["materials"]["audios"].append({"id": "sfx", "path": "voice.wav",
                                                  "local_path": "old-location.wav"})
        extra = batch / "effect.wav"
        extra.write_bytes(b"extra")
        self.draft["materials"]["audios"].append({"id": "effect", "path": str(extra)})
        tracks.append({"type": "audio", "segments": [{"material_id": "sfx", "extra_material_refs": ["effect"]}]})
        self.draft["materials"]["texts"] = [{"content": "第一个,吐到"}]
        self.write_draft()
        doc = b'{"draft_name":"source","kept":true}\n'
        (self.source / "draft_meta_info.json").write_bytes(doc)
        (self.source / "draft_info.json").write_bytes(b"stale")
        before = self.draft_path.read_bytes()

        out = self.root / "packed"
        result = pack_draft(self.draft_path, out)
        self.assertEqual(self.draft_path.read_bytes(), before)
        self.assertEqual((self.source / "draft_info.json").read_bytes(), b"stale")
        self.assertEqual(result["files_by_category"], {
            "01_口播": 1, "02_AI空镜": 2, "03_纯文字排版": 1, "04_混元图标": 1,
            "05_章节进度条": 1, "06_人名条": 1, "07_音效": 2, "08_其他素材": 1,
        })
        self.assertEqual(result["cleaned_texts"], 1)
        self.assertEqual(result["removed_commas"], 1)
        self.assertGreater(result["repair_stats"]["fixed_segment_fields"], 0)
        meta_out = json.loads((out / "draft_meta_info.json").read_text(encoding="utf-8"))
        self.assertTrue(meta_out["kept"])
        self.assertEqual(meta_out["draft_name"], out.name)
        meta_group0 = next(g for g in meta_out["draft_materials"] if g["type"] == 0)["value"]
        self.assertEqual(result["meta_materials_synced"], 10)
        self.assertEqual(len(meta_group0), 10)
        self.assertEqual({item["file_Path"] for item in meta_group0},
                         {Path(row["path"]).as_posix() for row in json.loads((out / "draft_content.json").read_bytes())["materials"]["videos"]}
                         | {Path(row["path"]).as_posix() for row in json.loads((out / "draft_content.json").read_bytes())["materials"]["audios"]})
        meta_types = {Path(item["file_Path"]).name: item["metetype"] for item in meta_group0}
        self.assertEqual(meta_types["voice.mp4"], "video")
        self.assertEqual(meta_types["icon.png"], "photo")
        self.assertEqual(meta_types["effect.wav"], "music")
        content = out / "draft_content.json"
        raw = content.read_bytes()
        self.assertEqual((out / "draft_info.json").read_bytes(), raw)
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r\n", raw)
        self.assertEqual(result["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(json.loads(raw)["materials"]["texts"], [{"content": "第一个 吐到"}])

        materials = json.loads(raw)["materials"]
        packed = {row["id"]: row for kind in ("videos", "audios") for row in materials[kind]}
        self.assertEqual(set(packed), {"video1", "shot-a", "shot-b", "text", "icon", "chapter",
                                       "name", "other", "reuse", "sfx", "effect"})
        for mid, category in (
            ("video1", "01_口播"), ("reuse", "01_口播"), ("shot-a", "02_AI空镜"), ("shot-b", "02_AI空镜"),
            ("text", "03_纯文字排版"), ("icon", "04_混元图标"), ("chapter", "05_章节进度条"),
            ("name", "06_人名条"), ("sfx", "07_音效"), ("effect", "07_音效"), ("other", "08_其他素材"),
        ):
            self.assertEqual(Path(packed[mid]["path"]).parent, out.resolve() / "Resources" / category)
        self.assertEqual(packed["video1"]["path"], packed["reuse"]["path"])
        for mid in ("shot-a", "shot-b"):
            self.assertEqual(Path(packed[mid]["path"]).read_bytes(), mid.encode("utf-8"))
        for mid in ("shot-b", "sfx"):
            self.assertEqual(packed[mid]["local_path"], packed[mid]["path"])
        copied = [path for path in (out.resolve() / "Resources").rglob("*") if path.is_file()]
        self.assertEqual(set(copied), {Path(row["path"]) for row in packed.values()})
        self.assertEqual(result["total_bytes"], sum(path.stat().st_size for path in copied))
        shutil.rmtree(batch)

    def test_pack_draft_applies_source_han_serif_font_and_shadow_by_default(self):
        self.draft["materials"]["texts"] = [
            {"id": "t1", "type": "subtitle", "content": json.dumps({
                "text": "第一句，测试",
                "styles": [{"range": [0, 6], "size": 14.0, "font": {"id": "6740435892441190919", "path": "D:"},
                            "fill": {"content": {"solid": {"color": [1.0, 1.0, 1.0]}}}}],
            }, ensure_ascii=False)},
            {"id": "h1", "type": "text", "content": json.dumps({
                "text": "重点词",
                "styles": [{"range": [0, 3], "size": 16.1, "bold": True, "font": {"id": "", "path": "D:"},
                            "fill": {"content": {"solid": {"color": [1.0, 0.15, 0.15]}}}}],
            }, ensure_ascii=False)},
        ]
        self.draft["tracks"].append({"type": "text", "name": "字幕_01", "segments": [{"material_id": "t1"}]})
        self.draft["tracks"].append({"type": "text", "name": "重点词强调", "segments": [{"material_id": "h1"}]})
        self.write_draft()
        out = self.root / "styled-pack"
        result = pack_draft(self.draft_path, out)
        self.assertEqual(result["styled_texts"], 2)
        self.assertEqual(result["recolored_highlights"], 1)
        texts = {row["id"]: row for row in json.loads((out / "draft_content.json").read_bytes())["materials"]["texts"]}
        for tid in ("t1", "h1"):
            self.assertEqual(texts[tid]["type"], "text")
            style = json.loads(texts[tid]["content"])["styles"][0]
            self.assertEqual(style["font"], {
                "id": "",
                "path": "C:/Users/Administrator/AppData/Local/Microsoft/Windows/Fonts/思源宋体 Bold.otf",
            })
            self.assertEqual(len(style["shadows"]), 1)
            self.assertEqual(style["shadows"][0]["alpha"], 0.55)
        hl_color = json.loads(texts["h1"]["content"])["styles"][0]["fill"]["content"]["solid"]["color"]
        self.assertAlmostEqual(hl_color[0], 1.0, places=4)
        self.assertAlmostEqual(hl_color[1], 245 / 255, places=4)
        self.assertAlmostEqual(hl_color[2], 137 / 255, places=4)
        shutil.rmtree(self.source)
        self.assertTrue(verify_draft(out / "draft_content.json")["ok"])

    def test_pack_draft_cli_switches_and_staging_cleanup(self):
        self.draft["materials"]["texts"] = [{"content": "甲,乙"}]
        self.write_draft()
        out = self.root / "minimal"
        result = self.run_cli("pack-draft", self.draft_path, "--out-dir", out,
                              "--no-clean-subtitles", "--no-repair-editable", "--no-sync-draft-info")
        content = out / "draft_content.json"
        self.assertEqual(result["repair_stats"], {})
        self.assertEqual(result["cleaned_texts"], 0)
        self.assertTrue(verify_draft(content)["ok"])
        self.assertFalse((out / "draft_info.json").exists())
        materials = assert_unencrypted_draft(content)["materials"]
        self.assertNotIn("check_flag", materials["videos"][0])
        self.assertEqual(materials["texts"], [{"content": "甲,乙"}])
        for blocked in (out, self.source, self.source / "inside"):
            with self.subTest(blocked=blocked), self.assertRaisesRegex(ValueError, "新的独立目录"):
                pack_draft(self.draft_path, blocked)
        self.assertFalse((self.source / "inside").exists())
        before = set(self.root.iterdir())
        with patch("draft_compose.shutil.copyfile", side_effect=OSError("复制失败")):
            with self.assertRaisesRegex(OSError, "复制失败"):
                pack_draft(self.draft_path, self.root / "failed")
        self.assertEqual(set(self.root.iterdir()), before)

    def test_pack_draft_cli_one_copy_worker_copies_serially(self):
        self.draft["materials"]["audios"][0]["id"] = "voice_audio"
        self.draft["tracks"].append({"type": "audio", "segments": [{"material_id": "voice_audio"}]})
        self.write_draft()
        out = self.root / "serial"
        with patch("draft_compose.ThreadPoolExecutor") as pool:
            result = self.run_cli("pack-draft", self.draft_path, "--out-dir", out, "--copy-workers", 1)
            pool.assert_not_called()
        self.assertEqual(sum(result["files_by_category"].values()), 2)
        self.assertTrue(verify_draft(out / self.draft_path.name)["ok"])

    def test_pack_draft_rejects_copy_workers_below_one_before_writing(self):
        out = self.root / "invalid"
        for workers in (0, -1):
            with self.subTest(workers=workers):
                error = io.StringIO()
                with redirect_stderr(error):
                    self.assertEqual(main([
                        "pack-draft", str(self.draft_path), "--out-dir", str(out), "--copy-workers", str(workers),
                    ]), 1)
                self.assertIn("copy_workers 必须 >= 1", error.getvalue())
        self.assertEqual(set(self.root.iterdir()), {self.source})

    def test_pack_draft_removes_output_if_final_verification_fails(self):
        out = self.root / "rejected"

        def fail_published_draft(path, base_dir=None):
            if path.parent == out.resolve():
                return {"ok": False, "problems": ["发布后素材校验失败"]}
            return verify_draft(path, base_dir)

        with patch("draft_compose.verify_draft", side_effect=fail_published_draft):
            with self.assertRaisesRegex(ValueError, "发布后素材校验失败"):
                pack_draft(self.draft_path, out)
        self.assertEqual(set(self.root.iterdir()), {self.source})

    def test_pack_draft_rejects_encrypted_or_invalid_source(self):
        out = self.root / "packed"
        (self.source / "voice.mp4").unlink()
        with self.assertRaisesRegex(ValueError, "源草稿校验失败"):
            pack_draft(self.draft_path, out)
        self.draft_path.write_bytes(b"encrypted")
        with self.assertRaisesRegex(ValueError, "草稿不是未加密 JSON"):
            pack_draft(self.draft_path, out)
        self.assertEqual(set(self.root.iterdir()), {self.source})

    def test_repair_converts_subtitle_type_and_clean_recolors_highlight_to_fff589(self):
        self.draft["tracks"].extend([
            {"type": "text", "name": "字幕_01", "segments": [{"material_id": "sub1", "target_timerange": {"start": 0, "duration": 1_000_000}}]},
            {"type": "text", "name": "重点词强调", "segments": [{"material_id": "hl1", "target_timerange": {"start": 0, "duration": 1_000_000}}]},
        ])
        self.draft["materials"]["texts"] = [
            {"id": "sub1", "type": "subtitle", "content": json.dumps({
                "text": "普通,字幕",
                "styles": [{"range": [0, 5], "fill": {"content": {"solid": {"color": [1.0, 1.0, 1.0]}}}}],
            }, ensure_ascii=False)},
            {"id": "hl1", "type": "text", "content": json.dumps({
                "text": "重点词",
                "styles": [{"range": [0, 3], "fill": {"content": {"solid": {"color": [1.0, 0.15, 0.15]}}}}],
            }, ensure_ascii=False)},
        ]
        self.write_draft()
        rep = repair_editable(self.draft_path)
        self.assertEqual(rep["fixed_subtitle_types"], 1)
        self.assertEqual(repair_editable(self.draft_path)["fixed_subtitle_types"], 0)
        cln = clean_subtitles(self.draft_path)
        self.assertEqual(cln["cleaned_texts"], 1)
        self.assertEqual(cln["recolored_highlights"], 1)
        self.assertEqual(clean_subtitles(self.draft_path)["recolored_highlights"], 0)
        draft = assert_unencrypted_draft(self.draft_path)
        by_id = {t["id"]: t for t in draft["materials"]["texts"]}
        self.assertEqual(by_id["sub1"]["type"], "text")
        self.assertEqual(json.loads(by_id["sub1"]["content"])["styles"][0]["fill"]["content"]["solid"]["color"], [1.0, 1.0, 1.0])
        hl_color = json.loads(by_id["hl1"]["content"])["styles"][0]["fill"]["content"]["solid"]["color"]
        self.assertAlmostEqual(hl_color[0], 1.0, places=4)
        self.assertAlmostEqual(hl_color[1], 245 / 255, places=4)
        self.assertAlmostEqual(hl_color[2], 137 / 255, places=4)


if __name__ == "__main__":
    unittest.main()
