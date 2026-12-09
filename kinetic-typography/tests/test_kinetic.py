"""Unit tests for Pure Kinetic Typography schema and Jianying native track builder."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import schema
import jianying_tracks


class KineticRendererTests(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node")
        if self.node is None:
            self.skipTest("Node.js is required for renderer tests")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.out = self.root / "out"
        self.module = Path(__file__).resolve().parents[1]
        example = self.module / "examples" / "lidanzhu_v3_multidir.json"
        self.plan = json.loads(example.read_text(encoding="utf-8"))
        self.plan["fps"] = 1
        self.plan["beats"] = self.plan["beats"][:3]
        for beat in self.plan["beats"]:
            beat["duration_s"] = 1

    def run_renderer(self, *flags, fail=False):
        plan_file = self.root / "plan.json"
        plan_file.write_text(json.dumps(self.plan), encoding="utf-8")
        report = self.root / "runtime.json"
        stub = Path(__file__).resolve().with_name("mock_render_runtime.mjs")
        result = subprocess.run([
            self.node, "--import", stub.as_uri(), str(self.module / "render_kinetic.mjs"),
            str(plan_file), str(self.out), "--per-beat", "--preview", *flags,
        ], env={
            **os.environ, "CHROME_BIN": self.node, "KINETIC_FONT_HEAVY": str(stub), "KINETIC_FONT_LIGHT": str(stub),
            "TEST_KINETIC_REPORT": str(report), "TEST_KINETIC_FAIL": str(int(fail)),
        }, capture_output=True, text=True, encoding="utf-8", timeout=15)
        return result, json.loads(report.read_text(encoding="utf-8"))

    def test_duplicate_beat_outputs_fail_before_launch(self):
        self.plan["beats"][1] = self.plan["beats"][0].copy()
        result, runtime = self.run_renderer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Duplicate beat output path", result.stderr)
        self.assertEqual(runtime["browsers"], [])
        self.assertEqual(list(self.out.iterdir()), [])

    def test_default_workers_use_private_ephemeral_ports_and_fast_png(self):
        result, runtime = self.run_renderer()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(runtime["browsers"]), 2)
        self.assertCountEqual(runtime["fetches"], [47200, 47201])
        self.assertTrue(all(browser["closed"] for browser in runtime["browsers"]))
        self.assertEqual(runtime["screenshots"], [
            {"format": "png", "omitBackground": True, "optimizeForSpeed": True},
        ] * 3)
        manifest_file = self.out / "kinetic_manifest.json"
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        self.assertEqual([clip["id"] for clip in manifest["clips"]], [beat["id"] for beat in self.plan["beats"]])
        files = {manifest_file}
        for clip in manifest["clips"]:
            files.update((Path(clip["path"]), Path(clip["keyframe_png"])))
        self.assertEqual(set(self.out.iterdir()), files)

    def test_failed_beat_cancels_in_flight_peer_and_cleans_before_returning(self):
        result, runtime = self.run_renderer("--workers", "2", fail=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("simulated encoder failure", result.stderr)
        self.assertEqual(len(runtime["browsers"]), 2)
        self.assertTrue(all(browser["closed"] for browser in runtime["browsers"]))
        self.assertCountEqual(runtime["encoders"], [{"code": 1, "signal": None}, {"code": None, "signal": "SIGKILL"}])
        self.assertEqual(list(self.out.iterdir()), [])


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
