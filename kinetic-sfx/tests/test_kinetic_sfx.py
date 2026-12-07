"""Unit tests for curated editorial SFX catalog and Jianying auto-track injector."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import attach_sfx


class KineticSfxTests(unittest.TestCase):
    def test_catalog_contains_zero_blacklisted_cheap_sfx(self):
        blacklist = attach_sfx.CATALOG["blacklist_keywords"]
        for cat_name, cat in attach_sfx.CATALOG["categories"].items():
            self.assertGreater(len(cat["files"]), 0)
            self.assertLessEqual(cat["volume"], 0.40)
            for rel in cat["files"]:
                for bad in blacklist:
                    self.assertNotIn(bad, rel, f"廉价关键词 {bad} 混入高定分类 {cat_name}: {rel}")

    def test_plan_respects_min_gap_rotation_and_no_overlap(self):
        manifest = {
            "sfx_events": [
                {"beat_id": "b1", "segment": "wm", "anim": "scale_stamp_slow", "sfx_category": "low_thud", "time_s": 5.32},
                {"beat_id": "b1", "segment": "too_close", "anim": "mask_center_out", "sfx_category": "paper_reveal", "time_s": 5.50},
                {"beat_id": "b1", "segment": "cross", "anim": "mask_center_out", "sfx_category": "paper_reveal", "time_s": 6.05},
                {"beat_id": "b1", "segment": "punch", "anim": "mask_bottom_rise", "sfx_category": "paper_reveal", "time_s": 6.95},
            ]
        }
        plan = attach_sfx.build_sfx_plan(manifest)
        # 5.50 skipped due to min_gap 0.55s
        self.assertEqual(plan["count"], 3)
        # Two paper_reveal items must rotate to different files
        self.assertNotEqual(plan["items"][1]["path"], plan["items"][2]["path"])
        # Zero overlap guaranteed
        for a, b in zip(plan["items"], plan["items"][1:]):
            self.assertLessEqual(a["start_s"] + a["duration_s"], b["start_s"] + 1e-6)

    def test_idempotent_jianying_audio_injection_and_encrypted_guard(self):
        manifest = {
            "sfx_events": [
                {"beat_id": "b1", "segment": "wm", "anim": "scale_stamp_slow", "sfx_category": "low_thud", "time_s": 5.32},
                {"beat_id": "b2", "segment": "cur", "anim": "typewriter_cursor", "sfx_category": "subtle_click", "time_s": 10.20},
            ]
        }
        plan = attach_sfx.build_sfx_plan(manifest)
        with tempfile.TemporaryDirectory() as folder:
            draft_path = Path(folder) / "draft_content.json"
            draft_path.write_text(json.dumps({"tracks": [], "materials": {"audios": [], "speeds": []}}), encoding="utf-8")
            attach_sfx.inject_sfx_into_draft(draft_path, plan)
            d1 = json.loads(draft_path.read_text(encoding="utf-8"))
            self.assertEqual(len(d1["tracks"]), 1)
            self.assertEqual(len(d1["tracks"][0]["segments"]), 2)
            self.assertEqual(len(d1["materials"]["audios"]), 2)
            # Re-inject replaces cleanly without duplicating
            attach_sfx.inject_sfx_into_draft(draft_path, plan)
            d2 = json.loads(draft_path.read_text(encoding="utf-8"))
            self.assertEqual(len(d2["tracks"]), 1)
            self.assertEqual(len(d2["materials"]["audios"]), 2)

            enc = Path(folder) / "enc.json"
            enc.write_bytes(b"2ENCRYPTED")
            with self.assertRaisesRegex(ValueError, "已加密"):
                attach_sfx.inject_sfx_into_draft(enc, plan)


if __name__ == "__main__":
    unittest.main()
