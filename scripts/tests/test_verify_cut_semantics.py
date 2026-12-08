from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.verify_cut_semantics import caption_width, check_receipt, norm, verify_plan


SCRIPT = Path(__file__).resolve().parents[1] / "verify_cut_semantics.py"


class VerifyCutTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.plan = self.write_json("plan.json", {"cuts": [{
            "name": "第 1 期", "must_present": ["检查 CT"], "must_absent": ["这一句删掉"],
        }]})
        self.primary = self.write("主识别.txt", "请检查 CT。")
        self.secondary = self.write("副识别.txt", "检查 ct")

    def write(self, name, content):
        path = self.root / name
        path.write_text(content, encoding="utf-8", newline="\n")
        return path

    def write_json(self, name, data):
        return self.write(name, json.dumps(data, ensure_ascii=False))

    def captions(self, *cards):
        return self.write_json("captions.json", {
            "segments_tl": [{"tl_in_f": 0, "tl_out_f": 120}, {"tl_in_f": 120, "tl_out_f": 180}],
            "normal": list(cards),
        })

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, encoding="utf-8")

    def test_normalization_strips_chinese_and_ascii_punctuation_and_whitespace(self):
        self.assertEqual(norm(" 「检查：C.T.」\n（好！） — 'OK?' "), "检查ct好ok")

    def test_both_recognizers_find_required_phrase_with_srt(self):
        secondary = self.write("副识别.SRT", "1\n00:00:00,000 --> 00:00:01,000\n检查\n\n"
                               "2\n00:00:01,000 --> 00:00:02,000\nc.t.")
        receipt = verify_plan(self.plan, [self.primary], [secondary])
        self.assertTrue(receipt["pass"])
        self.assertEqual((receipt["fails"], receipt["notes"], receipt["disagreements"]), ([], [], []))

    def test_one_recognizer_has_required_phrase_and_requests_human_review(self):
        missing = self.write("missing.txt", "就诊前做好准备。")
        for primary, secondary, source in ((self.primary, missing, "主"), (missing, self.secondary, "副")):
            with self.subTest(source=source):
                receipt = verify_plan(self.plan, [primary], [secondary])
                self.assertTrue(receipt["pass"])
                self.assertEqual(receipt["fails"], [])
                self.assertIn(f"仅{source}识别听到，请人工复听", receipt["notes"][0])
                difference, = receipt["disagreements"]
                self.assertEqual(difference["rule"], "must_present")
                self.assertIs(difference["primary_found"], source == "主")
                self.assertIs(difference["secondary_found"], source == "副")

    def test_both_recognizers_miss_required_phrase(self):
        missing = self.write("missing.txt", "就诊前做好准备。")
        receipt = verify_plan(self.plan, [missing], [missing])
        self.assertFalse(receipt["pass"])
        self.assertIn("该在的话没听到", receipt["fails"][0])
        self.assertEqual(receipt["disagreements"], [])

    def test_single_recognizer_is_sufficient_only_if_it_finds_required_phrase(self):
        receipt = verify_plan(self.plan, [self.primary])
        self.assertTrue(receipt["pass"])
        self.assertEqual(receipt["notes"], [])
        self.assertEqual(receipt["disagreements"], [])
        missing = self.write("missing.txt", "")
        self.assertFalse(verify_plan(self.plan, [missing])["pass"])

    def test_either_recognizer_finding_forbidden_phrase_blocks(self):
        forbidden = self.write("forbidden.txt", "检查 CT，这一句，删掉。")
        for primary, secondary in ((forbidden, self.secondary), (self.primary, forbidden), (forbidden, forbidden)):
            with self.subTest(primary=primary.name, secondary=secondary.name):
                receipt = verify_plan(self.plan, [primary], [secondary])
                self.assertFalse(receipt["pass"])
                self.assertIn("该删的话还在", receipt["fails"][0])
                self.assertEqual(len(receipt["disagreements"]), int(primary != secondary))
        self.assertFalse(verify_plan(self.plan, [forbidden])["pass"])

    def test_caption_width_and_cut_bounds_accept_exact_limits(self):
        self.assertEqual(caption_width("核ｶAＡ"), 3)
        cards = self.captions({"text": "汉" * 12 + "CT", "si": 0, "sf": 0, "ef": 120},
                              {"text": "复查", "si": 1, "sf": 120, "ef": 180})
        self.assertTrue(verify_plan(self.plan, [self.primary], captions_json=[cards])["pass"])

    def test_overwide_caption_and_both_directions_of_crossing_block(self):
        cards = self.captions(
            {"text": "汉" * 13 + "A", "si": 0, "sf": 0, "ef": 120},
            {"text": "越过右切点", "si": 0, "sf": 119, "ef": 121},
            {"text": "越过左切点", "si": 1, "sf": 119, "ef": 130},
            {"text": "零帧", "si": 1, "sf": 130, "ef": 130},
            {"text": "错绑", "si": -1, "sf": 120, "ef": 122},
        )
        receipt = verify_plan(self.plan, [self.primary], captions_json=[cards])
        self.assertFalse(receipt["pass"])
        self.assertEqual(len(receipt["fails"]), 5)
        self.assertIn("超宽", receipt["fails"][0])
        self.assertTrue(all("越过视频切点" in fail for fail in receipt["fails"][1:4]))
        self.assertIn("找不到所属视频段", receipt["fails"][-1])

    def test_caption_limit_and_gap_settings_and_srt_gap_boundary(self):
        active = self.write("识别.srt", "1\n00:00:00,000 --> 00:00:01,000\n先\n\n"
                            "2\n00:00:01,900 --> 00:00:03,000\n检查 CT\n\n"
                            "3\n00:00:02,000 --> 00:00:02,100\n请\n\n"
                            "4\n00:00:04,000 --> 00:00:05,000\n复查")
        default = verify_plan(self.plan, [active])
        self.assertTrue(default["pass"])
        self.assertEqual(len(default["notes"]), 1)
        self.assertIn("3.000–4.000s", default["notes"][0])
        plan = self.write_json("configured.json", {
            "caption_hard_limit": 2, "max_gap_s": 0.9,
            "cuts": [{"caption_hard_limit": 1}, {}],
        })
        caps = self.captions({"text": "复查", "si": 0, "sf": 0, "ef": 1})
        configured = verify_plan(plan, [active, active], captions_json=[caps, caps])
        self.assertEqual(configured["notes"], [])
        self.assertEqual(len(configured["fails"]), 1)
        self.assertIn("粗剪 1", configured["fails"][0])

    def test_each_cut_uses_its_own_evidence(self):
        plan = self.write_json("multiple.json", {"cuts": [{"must_present": ["甲方"]}, {"must_present": ["乙方"]}]})
        first = self.write("first.txt", "甲方")
        second = self.write("second.txt", "乙方")
        self.assertTrue(verify_plan(plan, [first, second])["pass"])
        swapped = verify_plan(plan, [second, first])
        self.assertFalse(swapped["pass"])
        self.assertEqual(len(swapped["fails"]), 2)
        with self.assertRaisesRegex(ValueError, "主识别须按 cuts"):
            verify_plan(plan, [first])
        with self.assertRaisesRegex(ValueError, "副识别须按 cuts"):
            verify_plan(plan, [first, second], [first])

    def test_invalid_plan_rules_fail_closed(self):
        for cuts in ([], [{"must_present": ["。 ？"]}], [{"must_absent": "这一句删掉"}]):
            with self.subTest(cuts=cuts), self.assertRaises(ValueError):
                verify_plan(self.write_json("invalid.json", {"cuts": cuts}), [self.primary])

    def test_check_receipt_checks_exact_plan_bytes_and_requires_boolean_pass(self):
        receipt = verify_plan(self.plan, [self.primary], [self.secondary])
        self.assertEqual(receipt["plan_sha256"], hashlib.sha256(self.plan.read_bytes()).hexdigest())
        self.assertEqual(datetime.fromisoformat(receipt["timestamp_utc"]).utcoffset(), timedelta(0))
        path = self.write_json("verify_receipt.json", receipt)
        self.assertTrue(check_receipt(self.plan, path))
        for invalid in (False, 1, "true", None):
            with self.subTest(invalid=invalid):
                path = self.write_json("verify_receipt.json", {**receipt, "pass": invalid})
                self.assertFalse(check_receipt(self.plan, path))
        path = self.write_json("verify_receipt.json", receipt)
        self.plan.write_bytes(self.plan.read_bytes() + b"\n")
        self.assertFalse(check_receipt(self.plan, path))

    def test_cli_publishes_receipt_and_rejects_tampered_plan_and_failed_check(self):
        out = self.root / "verify_receipt.json"
        passed = self.run_cli("verify", self.plan, self.primary, "--asr-secondary", self.secondary, "--out", out)
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertTrue(json.loads(out.read_bytes())["pass"])
        self.assertEqual(self.run_cli("check-receipt", self.plan, out).returncode, 0)
        self.plan.write_bytes(self.plan.read_bytes() + b"\n")
        self.assertEqual(self.run_cli("check-receipt", self.plan, out).returncode, 1)
        missing = self.write("missing.txt", "这一句删掉")
        failed = self.run_cli("verify", self.plan, missing, "--out", out)
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertFalse(json.loads(out.read_bytes())["pass"])
        self.assertEqual(self.run_cli("check-receipt", self.plan, out).returncode, 1)
