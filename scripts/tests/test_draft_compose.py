import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from draft_compose import assert_unencrypted_draft, main, overlay, update_ledger, verify_draft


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


if __name__ == "__main__":
    unittest.main()
