import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from draft_compose import assert_unencrypted_draft, main, overlay, repair_editable, update_ledger, verify_draft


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
        row = update_ledger(batch, "医生", "01", dst, reviewer="验收员")
        self.assertEqual(row["review"]["sha256"], hashlib.sha256(final.read_bytes()).hexdigest())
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
        speed_ids = {s["id"] for s in draft["materials"]["speeds"]}
        seen = set()
        for seg in track["segments"]:
            self.assertEqual(seg["clip"]["scale"], {"x": 1.0, "y": 1.0})
            self.assertEqual(seg["clip"]["transform"], {"x": 0.0, "y": 0.0})
            self.assertTrue(seg["enable_adjust"])
            self.assertEqual(len(seg["extra_material_refs"]), 1)
            sp_id = seg["extra_material_refs"][0]
            self.assertIn(sp_id, speed_ids)
            self.assertNotIn(sp_id, seen)
            seen.add(sp_id)

    def test_repair_editable_backfills_missing_clip_and_dedupes_shared_speeds(self):
        shared_speed = {"id": "SHARED_SP", "mode": 0, "speed": 1.0, "type": "speed", "curve_speed": None}
        self.draft["materials"]["speeds"] = [shared_speed]
        self.draft["tracks"][0]["segments"][0]["extra_material_refs"] = ["SHARED_SP"]
        self.draft["tracks"][0]["segments"][1]["extra_material_refs"] = ["SHARED_SP"]
        self.write_draft()
        res1 = repair_editable(self.draft_path)
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["fixed_tracks"], 1)
        self.assertEqual(res1["fixed_clips"], 2)
        self.assertEqual(res1["deduped_speeds"], 1)
        self.assertEqual(res1["fixed_video_dims"], 1)
        repaired = assert_unencrypted_draft(self.draft_path)
        refs0 = repaired["tracks"][0]["segments"][0]["extra_material_refs"]
        refs1 = repaired["tracks"][0]["segments"][1]["extra_material_refs"]
        self.assertNotEqual(refs0[0], refs1[0])
        # Second pass is idempotent
        res2 = repair_editable(self.draft_path)
        self.assertEqual(res2["fixed_clips"], 0)
        self.assertEqual(res2["fixed_speeds"], 0)
        self.assertEqual(res2["deduped_speeds"], 0)


if __name__ == "__main__":
    unittest.main()
