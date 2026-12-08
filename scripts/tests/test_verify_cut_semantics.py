from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.verify_cut_semantics import caption_width, check_receipt, norm, verify_plan, visual_width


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

    def test_cli_rejects_numeric_substrings_and_keeps_doses_and_intervals_distinct(self):
        pairs = (
            ("1.5毫克", "15毫克"), ("1.5毫克", "11.5毫克"), ("1.5-2.0", "1.5-2.01"),
            ("1.5-2.0毫克", "15-20毫克"), ("1/2片", "12片"), ("1:2", "12"),
            (".5毫克", "5毫克"), ("每次.5毫克", "每次5毫克"), ("5毫克", "15毫克"),
            ("5", "50"), ("5", "5.5"),
            *((f"1{separator}2天", "12天") for separator in "-–—−‑－~〜～"),
        )
        for left, right in pairs:
            for expected, heard in ((left, right), (right, left)):
                primary = self.write("primary.txt", f"每次{heard}复查")
                secondary = self.write("secondary.txt", f"每次{heard}复查")
                for rule, exit_code in (("must_present", 1), ("must_absent", 0)):
                    with self.subTest(expected=expected, heard=heard, rule=rule):
                        plan = self.write_json("numeric.json", {"cuts": [{rule: [expected]}]})
                        result = self.run_cli("verify", plan, primary, "--asr-secondary", secondary)
                        self.assertEqual(result.returncode, exit_code, result.stderr)
                        receipt = json.loads(result.stdout)
                        self.assertIs(receipt["pass"], exit_code == 0)
                        self.assertEqual((receipt["notes"], receipt["disagreements"]), ([], []))

    def test_cli_numeric_boundaries_with_independent_txt_and_srt_evidence(self):
        cases = (
            ("2片", "每次1/2片", (1, 0)),
            ("骨密度T值2.5", "骨密度T值−2.5", (1, 0)),
            ("骨密度T值2.5", "骨密度T值− 2.5", (1, 0)),
            ("骨密度T值-2.5", "骨密度T值− 2.5", (0, 1)),
            ("3-2.5", "请参照图3\n−2.5是这次骨密度T值", (1, 0)),
            ("-2.5是这次骨密度T值", "请参照图3\n−2.5是这次骨密度T值", (0, 1)),
            ("1-2天", "1 －2天", (0, 1)), ("1 －2天", "1-2天", (0, 1)),
            ("5毫克", "每次٣5毫克", (1, 0)), ("每次٣", "每次٣5毫克", (1, 0)),
            ("每次5", "每次5٣毫克", (1, 0)), ("٣毫克", "每次5٣毫克", (1, 0)),
            ("STRASSE", "Straße", (0, 1)), ("Straße", "STRASSE", (0, 1)),
            ("1.5毫克", "1–.5毫克", (1, 0)),
            ("1.5毫克", "请看图3。1.5毫克是单次用量。", (0, 1)),
            ("31.5毫克", "请看图3。1.5毫克是单次用量。", (1, 0)),
            ("1", "每次1/2片", (1, 0)),
            ("2.5", "−2.5", (1, 0)), ("2.5", "+2.5", (1, 0)),
            (".5毫克", "1~.5毫克", (1, 0)), ("2片", "比例1:2片", (1, 0)),
        )
        for phrase, heard, exit_codes in cases:
            for suffix in ("txt", "srt"):
                content = heard if suffix == "txt" else f"00:00:00,000 --> 00:00:01,000\n{heard}"
                primary = self.write(f"primary.{suffix}", content)
                secondary = self.write(f"secondary.{suffix}", content)
                for rule, exit_code in zip(("must_present", "must_absent"), exit_codes):
                    with self.subTest(phrase=phrase, heard=heard, suffix=suffix, rule=rule):
                        plan = self.write_json("numeric.json", {"cuts": [{rule: [phrase]}]})
                        result = self.run_cli("verify", plan, primary, "--asr-secondary", secondary)
                        self.assertEqual(result.returncode, exit_code, result.stderr)
                        receipt = json.loads(result.stdout)
                        self.assertIs(receipt["pass"], exit_code == 0)
                        self.assertEqual((receipt["notes"], receipt["disagreements"]), ([], []))

    def test_matches_unicode_equivalents_and_srt_styles_for_both_phrase_rules(self):
        examples = (
            ("检查ＣＴ", "检查CT", ".txt"), ("按\u200b时\ufeff复查", "按时复查", ".txt"),
            ("按时～复查", "按时复查", ".txt"), ("间隔１～２天", "间隔1~2天", ".txt"),
            ("每次．５毫克", ".5毫克", ".txt"), ("每天１．５毫克", "1.5毫克", ".txt"),
            ("骨密度Ｔ值−２．５", "骨密度T值-2.5", ".txt"), ("＋．５毫克", "+.5毫克", ".txt"),
            ("１／２片", "1/2片", ".txt"), ("比例１：２", "1:2", ".txt"),
            *((f"间隔１{separator}２天", "1-2天", ".srt") for separator in "–—−‑－"),
            ("间隔１〜２天", "1~2天", ".srt"),
            ("cafe\u0301", "café", ".txt"),
            (r'{\an8}<i>按时</i><b><font color="red">复查</font></b>', "按时复查", ".srt"),
        )
        for text, phrase, suffix in examples:
            content = f"00:00:00,000 --> 00:00:01,000\n{text}" if suffix == ".srt" else text
            path = self.write(f"equivalent{suffix}", content)
            for rule in ("must_present", "must_absent"):
                with self.subTest(text=text, rule=rule):
                    plan = self.write_json("equivalence.json", {"cuts": [{rule: [phrase]}]})
                    receipt = verify_plan(plan, [path])
                    self.assertIs(receipt["pass"], rule == "must_present")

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
        also_missing = self.write("also_missing.txt", "就诊前做好准备。")
        receipt = verify_plan(self.plan, [missing], [also_missing])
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
        also_forbidden = self.write("also_forbidden.txt", "检查 CT，这一句，删掉。")
        for primary, secondary, differences in (
            (forbidden, self.secondary, 1), (self.primary, forbidden, 1), (forbidden, also_forbidden, 0),
        ):
            with self.subTest(primary=primary.name, secondary=secondary.name):
                receipt = verify_plan(self.plan, [primary], [secondary])
                self.assertFalse(receipt["pass"])
                self.assertIn("该删的话还在", receipt["fails"][0])
                self.assertEqual(len(receipt["disagreements"]), differences)
        self.assertFalse(verify_plan(self.plan, [forbidden])["pass"])

    def test_caption_width_and_cut_bounds_accept_exact_limits(self):
        self.assertEqual(caption_width("核ｶAＡ"), 3)
        cards = self.captions({"text": "汉" * 12 + "CT", "si": 0, "sf": 0, "ef": 120},
                              {"text": "复查", "si": 1, "sf": 120, "ef": 180})
        self.assertTrue(verify_plan(self.plan, [self.primary], captions_json=[cards])["pass"])

    def test_caption_width_groups_combining_marks_and_emoji(self):
        self.assertEqual(visual_width("e\u0301"), visual_width("é"))
        self.assertEqual(visual_width("a\u0338"), visual_width("a"))
        for text in ("👩‍⚕️", "1️⃣", "👩🏽‍⚕️", "👨‍👩‍👧‍👦", "🏳️‍🌈"):
            with self.subTest(text=text):
                self.assertEqual(visual_width(text), 1.0)
                self.assertEqual(visual_width(f"a{text}汉"), 2.5)

    def test_caption_width_groups_hangul_jamo_and_syllables(self):
        for text in ("ᄀᄀ", "가", "ᄀ가ᅡᆨᆨ", "가ᅡ", "각", "각ᆨ", "ᄀ가", "ᄀ각", "\ua960\ud7b0\ud7cb"):
            with self.subTest(text=text):
                self.assertEqual(visual_width(text), 1.0)
                self.assertEqual(visual_width(f"汉{text}汉"), 3.0)
        self.assertEqual(visual_width("각가"), 2.0)
        self.assertEqual(visual_width("ᄀ\u0301ᄀ"), 2.0)

    def test_caption_guard_accepts_clusters_at_exact_width_limit(self):
        for text in ("e\u0301", "é", "👩‍⚕️", "1️⃣", "ᄀᄀ"):
            with self.subTest(text=text):
                card = self.captions({"text": "汉" * 12 + text, "si": 0, "sf": 0, "ef": 1})
                self.assertTrue(verify_plan(self.plan, [self.primary], captions_json=[card])["pass"])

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
            "cuts": [{"caption_hard_limit": 1, "asr_primary": active.name, "captions_json": "captions.json"},
                     {"asr_primary": "其他识别.srt", "captions_json": "other_captions.json"}],
        })
        caps = self.captions({"text": "复查", "si": 0, "sf": 0, "ef": 1})
        other_active = self.write("其他识别.srt", active.read_text(encoding="utf-8"))
        other_caps = self.write("other_captions.json", caps.read_text(encoding="utf-8"))
        configured = verify_plan(plan, [active, other_active], captions_json=[caps, other_caps])
        self.assertEqual(configured["notes"], [])
        self.assertEqual(len(configured["fails"]), 1)
        self.assertIn("粗剪 1", configured["fails"][0])

    def test_srt_cannot_make_a_phrase_from_cues_separated_by_a_long_gap(self):
        for invisible in (None, "<i></i>", r"{\an8}", "。", " \t", "\u200b\x00\x85", "\ufe0f", "\U000e0100"):
            middle = "" if invisible is None else f"00:00:01,000 --> 00:00:30,000\n{invisible}\n\n"
            content = f"00:00:00,000 --> 00:00:01,000\n按时\n\n{middle}00:00:30,000 --> 00:00:31,000\n复查"
            primary = self.write("long_gap.srt", content)
            secondary = self.write("other_long_gap.srt", content)
            for rule in ("must_present", "must_absent"):
                with self.subTest(invisible=invisible, rule=rule):
                    plan = self.write_json("gap.json", {"cuts": [{rule: ["按时复查"]}]})
                    receipt = verify_plan(plan, [primary], [secondary])
                    self.assertIs(receipt["pass"], rule == "must_absent")
                    self.assertEqual(receipt["disagreements"], [])
                    self.assertEqual(len(receipt["notes"]), 2)
                    self.assertTrue(all("29.000s" in note for note in receipt["notes"]))

    def test_srt_matching_uses_exact_cut_threshold_and_covered_end(self):
        prefix = ("00:00:00,000 --> 00:00:01,000\n按\n\n"
                  "00:00:00,100 --> 00:00:00,200\n时\n\n")
        primary = self.write("edge_gap.srt", prefix + "00:00:01,800 --> 00:00:02,000\n复查")
        secondary = self.write("beyond_gap.srt", prefix + "00:00:01,801 --> 00:00:02,000\n复查")
        plan = self.write_json("gap.json", {"cuts": [{"must_present": ["按时复查"]}]})
        self.assertTrue(verify_plan(plan, [primary])["pass"])
        receipt = verify_plan(plan, [secondary])
        self.assertFalse(receipt["pass"])
        self.assertEqual(receipt["notes"], [])
        plan = self.write_json("gap.json", {"max_gap_s": 0.1, "cuts": [{
            "must_present": ["按时复查"], "max_gap_s": 0.801,
        }]})
        self.assertTrue(verify_plan(plan, [secondary])["pass"])

    def test_srt_compares_exact_decimal_gap_and_review_boundaries(self):
        for limit, end, start, matched, notes in (
            (5.0, "03,002", "08,002", True, 0), (5.0, "03,002", "08,003", False, 0),
            (5.0, "03,002", "08,102", False, 0), (5.0, "03,002", "08,103", False, 1),
            (0.8, "01,400", "02,200", True, 0), (0.8, "01,400", "02,201", False, 0),
            (0.8, "01,400", "02,300", False, 0), (0.8, "01,400", "02,301", False, 1),
        ):
            with self.subTest(limit=limit, end=end, start=start):
                plan = self.write_json("gap.json", {"max_gap_s": limit, "cuts": [{"must_present": ["按时复查"]}]})
                primary = self.write("boundaries.srt", f"00:00:00,000 --> 00:00:{end}\n按时\n\n"
                                     f"00:00:{start} --> 00:00:09,000\n复查")
                receipt = verify_plan(plan, [primary])
                self.assertIs(receipt["pass"], matched)
                self.assertEqual(len(receipt["notes"]), notes)

    def test_cli_srt_joins_split_numbers_and_preserves_boundaries_between_adjacent_cues(self):
        cases = (
            ("1", "-2天", "1-2天", (0, 1)),
            ("1–", "2天", "1-2天", (0, 1)),
            ("1–", "2天", "12天", (1, 0)),
            ("剂量为1", ".5毫克", "1.5毫克", (0, 1)),
            ("剂量为1", "．5毫克", "1.5毫克", (0, 1)),
            ("请看图3", "1.5毫克是单次用量", "1.5毫克", (0, 1)),
            ("请看图3", "1.5毫克是单次用量", "31.5毫克", (1, 0)),
            ("请看图3.", "5毫克是单次用量", "5毫克", (0, 1)),
            ("请看图3.", "5毫克是单次用量", "3.5毫克", (1, 0)),
            ("请看图3.", "1.5毫克是单次用量", "1.5毫克", (0, 1)),
            ("请看图3．", "1.5毫克是单次用量", "1.5毫克", (0, 1)),
            ("检查", "CT", "检查CT", (0, 1)),
        )
        for first, second, phrase, exit_codes in cases:
            content = (f"00:00:00,000 --> 00:00:01,000\n{first}\n\n"
                       f"00:00:01,100 --> 00:00:02,000\n{second}")
            primary = self.write("primary.srt", content)
            secondary = self.write("secondary.srt", content)
            for rule, exit_code in zip(("must_present", "must_absent"), exit_codes):
                with self.subTest(first=first, second=second, phrase=phrase, rule=rule):
                    plan = self.write_json("numeric.json", {"cuts": [{rule: [phrase]}]})
                    result = self.run_cli("verify", plan, primary, "--asr-secondary", secondary)
                    self.assertEqual(result.returncode, exit_code, result.stderr)
                    receipt = json.loads(result.stdout)
                    self.assertIs(receipt["pass"], exit_code == 0)
                    self.assertEqual((receipt["notes"], receipt["disagreements"]), ([], []))

    def test_verify_cli_rejects_malformed_srt_in_each_asr_role(self):
        timing = "00:00:00,000 --> 00:00:01,000"
        for content in (timing + " --> 00:00:99,000\n检查 CT", timing + " X1:10 junk\n检查 CT",
                        timing + " X1:10 X2:20 Y1:30 Y2:40 --> 00:00:02,000\n检查 CT",
                        f"00:00:00,000 --> {'9' * 310}:00:01,000\n检查 CT",
                        timing + "\n检查 CT\n2\n00:00:65,000 --> 00:00:00,000\n误识别"):
            broken = self.write("broken.srt", content)
            for evidence in ((broken,), (self.primary, "--asr-secondary", broken)):
                with self.subTest(content=content, evidence=evidence):
                    result = self.run_cli("verify", self.plan, *evidence)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("SRT 第 1 段", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertEqual(result.stdout, "")

    def test_verify_cli_accepts_srt_coordinates_and_arrow_in_prose(self):
        plan = self.write_json("arrow.json", {"cuts": [{"must_present": ["用药 --> 复查"]}]})
        primary = self.write("arrow.srt", "1\n  00:00:00,000 --> 00:00:01,000 \tX1:10 x2:20 Y1:30 y2:40 \t"
                             "\n用药 --> 复查")
        result = self.run_cli("verify", plan, primary)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_empty_primary_and_secondary_evidence_block_even_with_only_must_absent(self):
        plan = self.write_json("only_forbidden.json", {"cuts": [{"must_absent": ["删掉"]}]})
        for filename, text in (
            ("blank.txt", " \t\n"), ("null.txt", "\x00"), ("blank.srt", "\ufeff\n"),
            ("styles.srt", "00:00:00,000 --> 00:00:01,000\n<i>。\u200b</i>"),
            ("selector.txt", "\ufe0f"), ("selector.srt", "00:00:00,000 --> 00:00:01,000\n\ufe0f"),
            ("supplementary.txt", "\U000e0100"),
        ):
            blank = self.write(filename, text)
            for primary, secondary, role in ((blank, None, "主识别"), (self.primary, blank, "副识别")):
                with self.subTest(filename=filename, role=role):
                    receipt = verify_plan(plan, [primary], [secondary] if secondary else None)
                    self.assertFalse(receipt["pass"])
                    self.assertEqual(len(receipt["fails"]), 1)
                    self.assertIn(f"{role} · empty ASR evidence", receipt["fails"][0])

    def test_explicitly_empty_caption_timeline_or_cards_block(self):
        card = {"text": "检查", "si": 0, "sf": 0, "ef": 1}
        segment = {"tl_in_f": 0, "tl_out_f": 120}
        for timeline, cards in (([], []), ([segment], []), ([], [card])):
            with self.subTest(timeline=timeline, cards=cards):
                captions = self.write_json("empty_captions.json", {"segments_tl": timeline, "normal": cards})
                receipt = verify_plan(self.plan, [self.primary], captions_json=[captions])
                self.assertFalse(receipt["pass"])
                self.assertIn("empty captions evidence", receipt["fails"][0])

    def test_caption_evidence_requires_at_least_one_visible_card(self):
        plan = self.write_json("only_forbidden.json", {"cuts": [{"must_absent": ["删掉"]}]})
        for text in ("", " \u200b", "\x00\t\x7f\ufeff", "\ufe0f", "\U000e0100", " \t\ufe0f\u200b "):
            with self.subTest(text=text):
                self.assertEqual(visual_width(text), 0)
                invisible = {"text": text, "si": 0, "sf": 0, "ef": 1}
                captions = self.captions(invisible)
                result = self.run_cli("verify", plan, self.primary, "--captions-json", captions)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("empty captions evidence", json.loads(result.stdout)["fails"][0])
                captions = self.captions(invisible, {**invisible, "sf": 1, "ef": 2, "text": "。"})
                self.assertTrue(verify_plan(plan, [self.primary], captions_json=[captions])["pass"])

    def test_each_cut_uses_its_own_evidence(self):
        first = self.write("first.txt", "甲方")
        second = self.write("second.txt", "乙方")
        plan = self.write_json("multiple.json", {"cuts": [
            {"asr_primary": first.name, "must_present": ["甲方"]},
            {"asr_primary": second.name, "must_present": ["乙方"]},
        ]})
        self.assertTrue(verify_plan(plan, [first, second])["pass"])
        first.write_text("乙方", encoding="utf-8")
        second.write_text("甲方", encoding="utf-8")
        swapped = verify_plan(plan)
        self.assertFalse(swapped["pass"])
        self.assertEqual(len(swapped["fails"]), 2)
        with self.assertRaisesRegex(ValueError, "主识别须按 cuts"):
            verify_plan(plan, [first])
        with self.assertRaisesRegex(ValueError, "副识别须按 cuts"):
            verify_plan(plan, [first, second], [first])

    def test_cli_rejects_symlink_duplicates_within_each_evidence_role(self):
        plan = self.write_json("multiple.json", {"cuts": [
            {"id": "ep-01"}, {"id": "ep-02"},
        ]})
        primary = self.write("ep-01_primary.txt", "按时复查")
        other_primary = self.write("ep-02_primary.txt", "按时复查")
        secondary = self.write("ep-01_secondary.txt", "按时复查")
        captions = self.captions({"text": "复查", "si": 0, "sf": 0, "ef": 1})
        named_captions = self.write("ep-01_captions.json", captions.read_text(encoding="utf-8"))
        for source, label, prefix in (
            (primary, "主识别", ()),
            (secondary, "副识别", (primary, other_primary, "--asr-secondary")),
            (named_captions, "字幕", (primary, other_primary, "--captions-json")),
        ):
            with self.subTest(label=label):
                alias = self.root / f"alias_{source.name}"
                alias.symlink_to(source)
                result = self.run_cli("verify", plan, *prefix, source, alias)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(f"{label}证据文件跨期重复", result.stderr)

    def test_cli_rejects_same_file_as_primary_and_secondary_for_one_cut(self):
        subdirectory = self.root / "subdirectory"
        subdirectory.mkdir()
        alias = subdirectory / ".." / self.primary.name
        result = self.run_cli("verify", self.plan, self.primary, "--asr-secondary", alias)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("主识别与副识别指向同一文件", result.stderr)

    def test_cli_rejects_hardlink_as_same_cut_secondary_or_another_cut_primary(self):
        first = self.write("ep-01.txt", "检查CT")
        alias = self.root / "ep-02.txt"
        os.link(first, alias)
        with self.subTest(scope="same cut"):
            result = self.run_cli("verify", self.plan, first, "--asr-secondary", alias)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("主识别与副识别指向同一文件", result.stderr)
        with self.subTest(scope="different cut"):
            plan = self.write_json("multiple.json", {"cuts": [{"id": "ep-01"}, {"id": "ep-02"}]})
            result = self.run_cli("verify", plan, first, alias)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("主识别证据文件跨期重复", result.stderr)

    def test_cli_rejects_cross_cut_reuse_across_roles_in_both_directions(self):
        for first_role, second_role in (("asr_primary", "asr_secondary"), ("asr_secondary", "asr_primary"),
                                        ("asr_primary", "captions_json"), ("captions_json", "asr_primary")):
            with self.subTest(first_role=first_role, second_role=second_role):
                plan = self.write_json("multiple.json", {"cuts": [
                    {"asr_primary": self.primary.name, first_role: self.secondary.name},
                    {"asr_primary": self.write("second.txt", "复查").name, second_role: self.secondary.name},
                ]})
                result = self.run_cli("verify", plan)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("证据文件跨期重复", result.stderr)

    def test_cli_rejects_anonymous_multicut_evidence_in_either_order(self):
        first = self.write("a.txt", "按时复查")
        second = self.write("b.txt", "按时复查")
        for cuts in ([{}, {}], [{"id": "ep-01"}, {"id": "ep-02"}]):
            plan = self.write_json("multiple.json", {"cuts": cuts})
            for evidence in ((first, second), (second, first)):
                with self.subTest(cuts=cuts, evidence=evidence):
                    result = self.run_cli("verify", plan, *evidence)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("多期校验请在 plan.json 逐期绑定证据路径或在文件名中携带 cut id", result.stderr)

    def test_cli_requires_every_cut_id_when_even_one_evidence_path_is_unbound(self):
        first = self.write("bound.txt", "按时复查")
        second = self.write("ep-02.txt", "按时复查")
        first_cut = {"asr_primary": first.name}
        plan = self.write_json("multiple.json", {"cuts": [first_cut, {"id": "ep-02"}]})
        result = self.run_cli("verify", plan, first, second)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("计划中有 cut 缺少 id 或 cut_id", result.stderr)

        plan = self.write_json("multiple.json", {"cuts": [{**first_cut, "id": "ep-01"}, {"id": "ep-02"}]})
        result = self.run_cli("verify", plan, first, second)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(check_receipt(plan, self.write("mixed_receipt.json", result.stdout)))

    def test_cli_checks_both_symlink_and_target_stems_for_multicut_ownership(self):
        first = self.write("ep-01.txt", "按时复查")
        second = self.write("ep-02.txt", "按时复查")
        spoof = self.root / "ep-01-renamed.txt"
        spoof.symlink_to(second)
        neutral = self.root / "anonymous.txt"
        neutral.symlink_to(first)
        plan = self.write_json("multiple.json", {"cuts": [{"id": "ep-01"}, {"cut_id": "ep-02"}]})
        result = self.run_cli("verify", plan, spoof, second)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("命中其他 cut id：ep-02", result.stderr)
        self.assertEqual(self.run_cli("verify", plan, neutral, second).returncode, 0)

        spoof.unlink()
        first.rename(self.root / "source.txt")
        spoof.symlink_to(self.root / "source.txt")
        self.assertEqual(self.run_cli("verify", plan, spoof, second).returncode, 0)
        ambiguous = self.write("ep-01_ep-02.txt", "按时复查")
        result = self.run_cli("verify", plan, ambiguous, second)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("命中其他 cut id：ep-02", result.stderr)

    def test_cli_rejects_swaps_in_each_role_when_stems_identify_the_other_cut(self):
        plan = self.write_json("multiple.json", {"cuts": [
            {"id": "ep-01", "must_present": ["按时复查"]}, {"cut_id": "ep-02", "must_present": ["按时复查"]},
        ]})
        first = self.write("ep-01.txt", "按时复查")
        second = self.write("ep-02.txt", "按时复查")
        secondaries = [self.write(f"secondary_EP-{i:02}.txt", "按时复查") for i in (1, 2)]
        captions = [self.write_json(f"ep-{i:02}.captions.json", {
            "segments_tl": [{"tl_in_f": 0, "tl_out_f": 5}],
            "normal": [{"text": "复查", "si": 0, "sf": 0, "ef": 1}],
        }) for i in (1, 2)]
        result = self.run_cli("verify", plan, first, second, "--asr-secondary", *secondaries,
                              "--captions-json", *captions)
        self.assertEqual(result.returncode, 0, result.stderr)
        for evidence, label in (
            ((second, first), "主识别"),
            ((first, second, "--asr-secondary", *reversed(secondaries)), "副识别"),
            ((first, second, "--captions-json", *reversed(captions)), "字幕"),
        ):
            with self.subTest(label=label):
                result = self.run_cli("verify", plan, *evidence)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(f"{label}文件", result.stderr)
                self.assertIn("命中其他 cut id：ep-02", result.stderr)

    def test_plan_only_binding_records_each_cut_and_exact_evidence_sha256(self):
        first = self.write("evidence_a.txt", "按时复查")
        first.write_bytes("按时复查\r\n".encode("utf-8-sig"))
        second = self.write("evidence_b.txt", "按时复查")
        captions = self.captions({"text": "复查", "si": 0, "sf": 0, "ef": 1})
        directory = self.root / "plans"
        directory.mkdir()
        plan = self.write_json("plans/multiple.json", {"cuts": [{
            "id": "a", "must_present": ["按时复查"], "asr_primary": f"../{first.name}",
            "asr_secondary": str(self.secondary), "captions_json": f"../{captions.name}",
        }, {
            "cut_id": "b", "must_present": ["按时复查"], "asr_primary": str(second),
        }]})
        result = self.run_cli("verify", plan)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["schema_version"], 2)
        self.assertEqual([(row["cut_index"], row["cut_id"]) for row in receipt["cuts"]], [(0, "a"), (1, "b")])
        for row, paths in zip(receipt["cuts"], ((first, self.secondary, captions), (second, None, None))):
            for role, path in zip(("primary", "secondary", "captions"), paths):
                with self.subTest(cut=row["cut_id"], role=role):
                    recorded = row[f"{role}_path"]
                    self.assertEqual(Path(recorded).resolve() if recorded else None, path.resolve() if path else None)
                    self.assertEqual(row[f"{role}_sha256"], hashlib.sha256(path.read_bytes()).hexdigest() if path else None)
        self.assertTrue(check_receipt(plan, self.write_json("bound_receipt.json", receipt)))

    def test_plan_binding_rejects_conflicts_and_protects_bound_inputs_from_out(self):
        plan = self.write_json("bound.json", {"cuts": [{"asr_primary": self.primary.name}]})
        matched = self.run_cli("verify", plan, self.primary)
        self.assertEqual(matched.returncode, 0, matched.stderr)
        conflict = self.run_cli("verify", plan, self.secondary)
        self.assertEqual(conflict.returncode, 2, conflict.stderr)
        self.assertIn("命令行路径与计划绑定不一致", conflict.stderr)
        original = self.primary.read_bytes()
        overwrite = self.run_cli("verify", plan, "--out", self.primary)
        self.assertEqual(overwrite.returncode, 2, overwrite.stderr)
        self.assertIn("--out 不能指向输入文件", overwrite.stderr)
        self.assertEqual(self.primary.read_bytes(), original)
        missing = self.run_cli("verify", self.plan)
        self.assertEqual(missing.returncode, 2, missing.stderr)
        self.assertIn("主识别缺少证据文件", missing.stderr)

    def test_plan_binding_rejects_reused_evidence_even_without_positionals(self):
        plan = self.write_json("duplicate.json", {"cuts": [
            {"asr_primary": self.primary.name, "asr_secondary": self.secondary.name},
            {"asr_primary": self.primary.name},
        ]})
        result = self.run_cli("verify", plan)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("主识别证据文件跨期重复", result.stderr)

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

    def test_check_receipt_cli_rejects_legacy_version_and_missing_or_malformed_cut_records(self):
        receipt = verify_plan(self.plan, [self.primary], [self.secondary])
        row, = receipt["cuts"]
        variants = (
            {key: value for key, value in receipt.items() if key != "schema_version"},
            {**receipt, "schema_version": 1}, {**receipt, "schema_version": "2"},
            {**receipt, "schema_version": 2.0},
            {key: value for key, value in receipt.items() if key != "cuts"},
            *({**receipt, "cuts": cuts} for cuts in (
                [], {}, [None], [row, row], [{"primary_sha256": row["primary_sha256"]}],
                [{"primary_path": row["primary_path"]}], [{**row, "secondary_sha256": None}],
                [{**row, "primary_sha256": "0" * 64}],
            )),
        )
        for variant in variants:
            with self.subTest(variant=variant):
                path = self.write_json("receipt.json", variant)
                result = self.run_cli("check-receipt", self.plan, path)
                self.assertEqual(result.returncode, 1, result.stderr)

    def test_check_receipt_requires_exact_typed_cut_metadata(self):
        plan = self.write_json("multiple.json", {"cuts": [
            {"id": 1, "asr_primary": self.primary.name},
            {"cut_id": "ep-02", "asr_primary": self.secondary.name},
            {"asr_primary": self.write("third.txt", "复查").name},
        ]})
        receipt = verify_plan(plan)
        rows = receipt["cuts"]
        self.assertEqual([(row["cut_index"], row["cut_id"]) for row in rows], [(0, 1), (1, "ep-02"), (2, None)])
        path = self.write_json("receipt.json", receipt)
        self.assertEqual(self.run_cli("check-receipt", plan, path).returncode, 0)
        for index, row in enumerate(rows):
            variants = (
                {key: value for key, value in row.items() if key != "cut_index"},
                {key: value for key, value in row.items() if key != "cut_id"},
                {**row, "cut_index": (index + 1) % len(rows)},
                {**row, "cut_index": float(index)},
                {**row, "cut_id": rows[(index + 1) % len(rows)]["cut_id"]},
            )
            if index == 0:
                variants += ({**row, "cut_index": False}, {**row, "cut_id": True}, {**row, "cut_id": 1.0})
            for variant in variants:
                with self.subTest(index=index, variant=variant):
                    tampered = [*rows[:index], variant, *rows[index + 1:]]
                    path = self.write_json("receipt.json", {**receipt, "cuts": tampered})
                    result = self.run_cli("check-receipt", plan, path)
                    self.assertEqual(result.returncode, 1, result.stderr)

    def test_check_receipt_rehashes_all_six_evidence_files_and_rejects_missing_files(self):
        cuts = []
        evidence = {}
        for index in (1, 2):
            primary = self.write(f"ep-{index:02}.txt", "每天1.5毫克")
            primary.write_bytes("每天1.5毫克\r\n".encode("utf-8-sig"))
            secondary = self.write(f"ep-{index:02}_secondary.txt", "每天1.5毫克")
            captions = self.write_json(f"ep-{index:02}_captions.json", {
                "segments_tl": [{"tl_in_f": 0, "tl_out_f": 5}],
                "normal": [{"text": "每天1.5毫克", "si": 0, "sf": 0, "ef": 1}],
            })
            cuts.append({"id": f"ep-{index:02}", "must_present": ["1.5毫克"],
                         "asr_primary": primary.name, "asr_secondary": secondary.name,
                         "captions_json": captions.name})
            for role, path in (("primary", primary), ("secondary", secondary), ("captions", captions)):
                evidence[index, role] = path

        plan = self.write_json("multiple.json", {"cuts": cuts})
        plan.write_bytes((plan.read_text(encoding="utf-8") + "\r\n").encode("utf-8-sig"))
        original_plan = plan.read_bytes()
        out = self.root / "receipt.json"
        fresh = self.run_cli("verify", plan, "--out", out)
        self.assertEqual(fresh.returncode, 0, fresh.stderr)
        receipt = json.loads(out.read_bytes())
        self.assertEqual(receipt["plan_sha256"], hashlib.sha256(original_plan).hexdigest())
        for (index, role), path in evidence.items():
            original = path.read_bytes()
            row = receipt["cuts"][index - 1]
            self.assertEqual(Path(row[f"{role}_path"]), path)
            self.assertEqual(row[f"{role}_sha256"], hashlib.sha256(original).hexdigest())
            with self.subTest(index=index, role=role, state="modified"):
                self.assertEqual(self.run_cli("check-receipt", plan, out).returncode, 0)
                path.write_bytes(original + b" ")
                self.assertEqual(self.run_cli("check-receipt", plan, out).returncode, 1)
            with self.subTest(index=index, role=role, state="missing"):
                path.unlink()
                self.assertEqual(self.run_cli("check-receipt", plan, out).returncode, 1)
            path.write_bytes(original)

        for role in ("primary", "secondary"):
            evidence[1, role].write_text("每天15毫克", encoding="utf-8")
        self.assertEqual(plan.read_bytes(), original_plan)
        self.assertEqual(self.run_cli("check-receipt", plan, out).returncode, 1)
        self.assertEqual(self.run_cli("verify", plan).returncode, 1)

    def test_check_receipt_rejects_binding_substitution_even_with_identical_bytes(self):
        captions = self.captions({"text": "复查", "si": 0, "sf": 0, "ef": 1})
        plan = self.write_json("bound.json", {"cuts": [{
            "asr_primary": self.primary.name, "asr_secondary": self.secondary.name, "captions_json": captions.name,
        }]})
        receipt = verify_plan(plan)
        row, = receipt["cuts"]
        for role in ("primary", "secondary", "captions"):
            path = Path(row[f"{role}_path"])
            copy = self.root / f"copy_{path.name}"
            copy.write_bytes(path.read_bytes())
            for replacement in ({f"{role}_path": str(copy)}, {f"{role}_path": None, f"{role}_sha256": None}):
                with self.subTest(role=role, replacement=replacement):
                    altered = self.write_json("altered.json", {**receipt, "cuts": [{**row, **replacement}]})
                    self.assertEqual(self.run_cli("check-receipt", plan, altered).returncode, 1)

    def test_check_receipt_rechecks_identity_for_positionals_with_unchanged_bytes(self):
        first = self.write("ep-01.txt", "按时复查")
        second = self.write("ep-02.txt", "按时复查")
        plan = self.write_json("multiple.json", {"cuts": [{"id": "ep-01"}, {"id": "ep-02"}]})
        out = self.write_json("receipt.json", verify_plan(plan, [first, second]))
        self.assertTrue(check_receipt(plan, out))
        second.unlink()
        os.link(first, second)
        self.assertEqual(self.run_cli("check-receipt", plan, out).returncode, 1)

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
