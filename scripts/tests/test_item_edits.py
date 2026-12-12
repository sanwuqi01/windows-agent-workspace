from hashlib import sha256
from importlib import import_module
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import wave
import zlib

from scripts import production as prod
from scripts.pipeline_compose import compose_pipeline
from scripts.production_modules import ROOT, Context, REGISTRY, read, write


class ItemEditsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()

    def edits(self, name, *replacements):
        return write(self.base / name, {"schema_version": 1, "replacements": [
            {"id": identity, "path": path.name} for identity, path in replacements]})

    def make_context(self, step, params, upstream=None):
        out = self.base / step
        out.mkdir()
        return Context(out, params, upstream or {}, self.base)

    def test_replace_one_shot_updates_manifest_preserving_avoidance(self):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            self.skipTest("FFmpeg and ffprobe required")
        old, kept, replacement = (self.base / f"{name}.mp4" for name in ("old", "kept", "replacement"))
        subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=black:s=64x64:d=2",
                        "-c:v", "mpeg4", str(replacement)], check=True, capture_output=True, timeout=20)
        old.write_bytes(b"old")
        kept.write_bytes(b"kept")
        original = [{"id": "first", "path": old.name, "start_sec": 2, "duration_sec": 1},
                    {"id": "second", "path": kept.name, "start_sec": 5, "duration_sec": 1}]
        clips = write(self.base / "clips.json", original)
        edits = self.edits("shots-edits.json", ("first", replacement))
        ctx = self.make_context("shots", {"clips": str(clips), "edits": str(edits)})
        outputs = REGISTRY["shots"].run(ctx)
        edited = read(outputs["clips"])
        self.assertEqual(edited[1], {**original[1], "path": str(kept)})
        staged = Path(edited[0]["path"])
        self.assertTrue(staged.is_relative_to(ctx.out))
        self.assertEqual(staged.read_bytes(), replacement.read_bytes())
        self.assertEqual(read(clips), original)
        self.assertEqual(old.read_bytes(), b"old")
        self.assertEqual(read(outputs["avoid"])["ranges"], [
            {"start_s": 2, "duration_s": 1, "label": "shots"},
            {"start_s": 5, "duration_s": 1, "label": "shots"},
        ])
        old.unlink()
        self.assertIn(str(replacement), prod.Files().inputs("shots", ctx.params)["edits"]["references"])
        with self.assertRaisesRegex(ValueError, "找不到可替换的素材 id"):
            invalid = self.edits("unknown.json", ("unknown", replacement))
            REGISTRY["shots"].run(self.make_context("no-match", {"clips": str(clips), "edits": str(invalid)}))
        original[0]["duration_sec"] = 3
        write(clips, original)
        with self.assertRaisesRegex(ValueError, "须覆盖原时长"):
            REGISTRY["shots"].run(self.make_context("short", {"clips": str(clips), "edits": str(edits)}))

    def test_replace_icon_preserves_one_unique_concept_and_its_placement(self):
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        replacement = self.base / "new.png"
        replacement.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 512, 512, 8, 6, 0, 0, 0))
                                + chunk(b"IDAT", zlib.compress((b"\0" + b"\xff\x00\x00\x80" * 512) * 512))
                                + chunk(b"IEND", b""))
        brief = write(self.base / "brief.json", {"episode_id": "ep", "duration_s": 20, "items": [
            {"concept_id": "a", "visual_subject": "一颗大苹果", "start_s": 3, "duration_s": 2},
            {"concept_id": "b", "visual_subject": "一台呼吸机", "start_s": 9, "duration_s": 2},
        ]})
        before = REGISTRY["icons"].run(self.make_context("before", {"brief": str(brief)}))
        edits = self.edits("icons-edits.json", ("b", replacement))
        after = REGISTRY["icons"].run(self.make_context("after", {"brief": str(brief), "edits": str(edits)}))
        placements = read(after["placements"])["items"]
        original = read(before["placements"])["items"]
        self.assertEqual(placements[0], original[0])
        path = Path(placements[1].pop("source"))
        self.assertTrue(placements[1].pop("already_transparent"))
        self.assertEqual(placements[1], original[1])
        self.assertTrue(path.is_relative_to(after["placements"].parent))
        self.assertEqual(path.read_bytes(), replacement.read_bytes())

    def test_replace_one_selected_sfx_and_use_edited_plan_in_audio_track(self):
        if not shutil.which("ffprobe"):
            self.skipTest("ffprobe required")
        tool = import_module("kinetic-sfx.attach_sfx")
        library = self.base / "library"
        library.mkdir()
        replacement = self.base / "new.wav"
        with wave.open(str(replacement), "wb") as audio:
            audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\0\0" * 16000)
        manifest = {"sfx_events": [
            {"beat_id": "b1", "segment": "wm", "time_s": 1, "sfx_category": "paper_reveal"},
            {"beat_id": "b2", "segment": "cur", "time_s": 3, "sfx_category": "subtle_click"},
        ]}
        original = tool.build_sfx_plan(manifest, sfx_root=str(library))
        self.assertFalse(Path(original["items"][0]["path"]).exists())
        other = Path(original["items"][1]["path"])
        other.parent.mkdir(parents=True)
        other.write_bytes(b"existing catalog clip")
        path = write(self.base / "kinetic_manifest.json", manifest)
        edits = self.edits("sfx-edits.json", ("b1:wm", replacement))
        ctx = self.make_context("sfx", {"sfx_root": str(library), "edits": str(edits)}, {"kinetic": {"manifest": path}})
        plan = REGISTRY["sfx"].run(ctx)["plan"]
        after = read(plan)
        first = after["items"][0]
        staged = Path(first["path"])
        self.assertEqual(staged.read_bytes(), replacement.read_bytes())
        self.assertEqual(first, {**original["items"][0], "path": str(staged), "name": "new"})
        self.assertEqual(after["items"][1], original["items"][1])
        source = self.base / "source"
        source.mkdir()
        (source / "voice.mp4").write_bytes(b"voice media")
        mother = write(source / "draft_content.json", {
            "duration": 6_000_000,
            "tracks": [{"type": "video", "name": "主口播", "segments": [
                {"material_id": "voice", "target_timerange": {"start": 0, "duration": 6_000_000}}]}],
            "materials": {"videos": [{"id": "voice", "path": "voice.mp4", "type": "video"}]},
        })
        before = mother.read_bytes()
        composed = self.base / "composed"
        result = compose_pipeline(mother, composed, sfx_plan=plan, skip_process_check=True)
        self.assertEqual(result["sfx_count"], 2)
        self.assertEqual(mother.read_bytes(), before)
        draft = read(composed / "draft_content.json")
        self.assertEqual([row["path"] for row in draft["materials"]["audios"]], [str(staged), str(other)])
        self.assertEqual(draft["tracks"][-1]["segments"][0]["target_timerange"]["start"], 1_000_000)


class KineticBeatCacheTests(unittest.TestCase):
    def test_production_renders_only_missing_or_changed_beats_and_regenerates_timing(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node required")
        stub = ROOT / "kinetic-typography/tests/mock_render_runtime.mjs"
        example = ROOT / "kinetic-typography/examples/lidanzhu_v3_multidir.json"
        beats = read(example)
        beats["fps"] = 1
        beats["beats"] = beats["beats"][:2]
        one, two = beats["beats"]
        two["start_s"] = 7
        three = {**one, "id": "same-layout-next", "start_s": 75}
        beats["beats"].append(three)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            font = root / "font.otf"
            font.write_bytes(b"font v1")
            env = {"NODE_OPTIONS": f"--import={stub.as_uri()}", "CHROME_BIN": node, "FFMPEG_BIN": node,
                   "KINETIC_FONT_HEAVY": str(font), "KINETIC_FONT_LIGHT": str(font),
                   "TEST_KINETIC_REPORT": str(root / "runtime.json")}
            with patch.dict(os.environ, env):
                task = write(root / "task.json", {"schema_version": 1, "task": "Episode testing",
                             "modules": {"kinetic": {"beats": "beats.json"}}})

                def advance(force=None):
                    write(root / "beats.json", beats)
                    workspace = root / "work"
                    with prod.writer(workspace) as db:
                        step = prod.execute(db, workspace, prod.prepare(task), force)["steps"]["kinetic"]
                    self.assertEqual(step["status"], "done", step)
                    manifest = read(step["outputs"]["manifest"])
                    return step, manifest, [row["cache_hit"] for row in manifest["clips"]]

                first, original, hit = advance()
                self.assertEqual(hit, [False, False, False])
                original_digest = sha256(Path(original["clips"][0]["path"]).read_bytes()).hexdigest()
                one["start_s"] += 1
                two["step2_track"] = "试验词条"
                _, moved, hit = advance()
                self.assertEqual(hit, [True, False, True])
                self.assertEqual(moved["sfx_events"][0]["time_s"], original["sfx_events"][0]["time_s"] + 1)
                self.assertEqual(sha256(Path(moved["clips"][0]["path"]).read_bytes()).hexdigest(), original_digest)

                Path(moved["clips"][0]["path"]).write_bytes(b"corrupt")
                _, recovered, hit = advance()
                self.assertEqual(hit, [False, True, True])
                self.assertEqual(sha256(Path(recovered["clips"][0]["path"]).read_bytes()).hexdigest(), original_digest)
                self.assertTrue(advance()[0]["reused"])
                self.assertNotEqual(advance("kinetic")[0]["attempt"], first["attempt"])

                beats["beats"] = [three, two, one]
                _, reversed_manifest, hit = advance()
                self.assertEqual(hit, [False, True, False])
                self.assertNotEqual(reversed_manifest["clips"][0]["segment_animations"],
                                    recovered["clips"][2]["segment_animations"])
                beats["accent_color"] = "#FFFFFF"
                self.assertEqual(advance()[2], [False, False, False])
                font.write_bytes(b"font v2")
                self.assertEqual(advance()[2], [False, False, False])
                self.assertEqual(advance("kinetic")[2], [False, False, False])


if __name__ == "__main__":
    unittest.main()
