"""Unit tests for Pure Kinetic Typography schema and Jianying native track builder."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import schema
import jianying_tracks


class KineticSchemaTests(unittest.TestCase):
    def test_all_four_templates_compile_within_safe_zone(self):
        plan = {
            "shots": [
                {
                    "id": "kt-01",
                    "template": "headline_punch",
                    "start_s": 5.32,
                    "duration_s": 3.44,
                    "fields": {"headline": "孕前就要补", "subline": "提前 3 个月"},
                },
                {
                    "id": "kt-02",
                    "template": "contrast_pair",
                    "start_s": 26.92,
                    "duration_s": 5.0,
                    "fields": {
                        "primary_title": "普通叶酸",
                        "primary_note": "多数适用",
                        "secondary_title": "活性叶酸",
                        "secondary_note": "代谢障碍",
                    },
                },
                {
                    "id": "kt-03",
                    "template": "minimal_list",
                    "start_s": 35.0,
                    "duration_s": 4.0,
                    "fields": {"items": ["提前三个月", "普通即可", "别超量"]},
                },
                {
                    "id": "kt-04",
                    "template": "stat_callout",
                    "start_s": 58.52,
                    "duration_s": 4.28,
                    "fields": {"metric": "0.4mg", "label": "每日标准量"},
                },
            ]
        }
        compiled = schema.validate_plan(plan)
        self.assertEqual(len(compiled), 4)
        for shot in compiled:
            for layer in shot["layers"]:
                self.assertIn(layer["color"], schema.ALLOWED_COLORS)
                self.assertLessEqual(layer["y_px"] + int(layer["font_size_px"] * 0.65), schema.SAFE_BOTTOM_MAX_PX)

    def test_rejects_background_and_card_keys(self):
        for bad_key in ("background", "bg_color", "card", "icon", "illustration", "scrim"):
            with self.subTest(bad_key=bad_key), self.assertRaisesRegex(ValueError, "严禁背景"):
                schema.build_shot_layers({
                    "template": "headline_punch",
                    "start_s": 0.0,
                    "duration_s": 3.0,
                    "fields": {"headline": "孕前就要补", "subline": "提前三个月"},
                    bad_key: "#000000",
                })

    def test_rejects_asr_long_sentence_over_16_chars_or_punctuation(self):
        # Punctuation from raw ASR
        with self.assertRaisesRegex(ValueError, "口语长句标点"):
            schema.build_shot_layers({
                "template": "headline_punch",
                "start_s": 5.32,
                "duration_s": 3.44,
                "fields": {"headline": "不是怀上了再补，", "subline": "而是孕前就要补"},
            })
        # Over 16 meaningful characters
        with self.assertRaisesRegex(ValueError, "超出硬上限 16 字"):
            schema.build_shot_layers({
                "template": "headline_punch",
                "start_s": 5.32,
                "duration_s": 3.44,
                "fields": {"headline": "备孕期女性每天都要记得补叶酸", "subline": "提前三个月开始吃"},
            })

    def test_rejects_safe_zone_violation_below_1420px(self):
        with self.assertRaisesRegex(ValueError, "超出安全区上限 1420px"):
            schema.build_shot_layers({
                "template": "headline_punch",
                "start_s": 0.0,
                "duration_s": 3.0,
                "anchor_y_px": 1300,
                "fields": {"headline": "孕前就要补", "subline": "提前三个月"},
            })

    def test_jianying_coordinate_conversion_matches_verified_r5_formula(self):
        # Verified r5 subtitle: pixel_y = 1688 -> transform.y = (960 - 1688) / 1920 = -0.3791667
        tx, ty = schema.px_to_jianying_transform(540, 1688)
        self.assertEqual(tx, 0.0)
        self.assertAlmostEqual(ty, -0.3791667, places=6)

    def test_jianying_native_injection_is_idempotent_and_guards_encrypted(self):
        plan = {
            "shots": [
                {
                    "id": "kt-01",
                    "template": "headline_punch",
                    "start_s": 5.32,
                    "duration_s": 3.44,
                    "fields": {"headline": "孕前就要补", "subline": "提前 3 个月"},
                }
            ]
        }
        with tempfile.TemporaryDirectory() as folder:
            draft_path = Path(folder) / "draft_content.json"
            draft_path.write_text(json.dumps({"tracks": [], "materials": {"texts": []}}), encoding="utf-8")
            jianying_tracks.inject_into_draft(draft_path, plan)
            first = json.loads(draft_path.read_text(encoding="utf-8"))
            self.assertEqual(len(first["tracks"]), 2)
            self.assertEqual(len(first["materials"]["texts"]), 2)
            # Re-inject should replace cleanly without duplicating
            jianying_tracks.inject_into_draft(draft_path, plan)
            second = json.loads(draft_path.read_text(encoding="utf-8"))
            self.assertEqual(len(second["tracks"]), 2)
            self.assertEqual(len(second["materials"]["texts"]), 2)

            # Encrypted draft guard
            enc_path = Path(folder) / "encrypted.json"
            enc_path.write_bytes(b"8ENCRYPTED_BINARY")
            with self.assertRaisesRegex(ValueError, "已加密"):
                jianying_tracks.inject_into_draft(enc_path, plan)

    def test_v3_multidirectional_beats_plan_validation(self):
        example_path = Path(__file__).resolve().parents[1] / "examples" / "lidanzhu_v3_multidir.json"
        plan = json.loads(example_path.read_text(encoding="utf-8"))
        beats = schema.validate_beats_plan(plan)
        self.assertEqual(len(beats), 4)
        self.assertEqual(
            [b["layout"] for b in beats],
            ["cross_overlap", "staircase_stagger", "vertical_edge_split", "surround_scatter"],
        )
        # Reject long ASR sentence inside a keyword slot
        bad = json.loads(example_path.read_text(encoding="utf-8"))
        bad["beats"][0]["cross_phrase"] = "不是怀上了再补而是孕前就要补叶酸"
        with self.assertRaisesRegex(ValueError, "过长"):
            schema.validate_beats_plan(bad)
        # Reject forbidden background key
        bad_bg = json.loads(example_path.read_text(encoding="utf-8"))
        bad_bg["beats"][0]["background"] = "#000000"
        with self.assertRaisesRegex(ValueError, "严禁背景"):
            schema.validate_beats_plan(bad_bg)


if __name__ == "__main__":
    unittest.main()
