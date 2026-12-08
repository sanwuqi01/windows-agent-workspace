from datetime import datetime, timedelta
import hashlib
import json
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

    def test_cli_never_equates_a_dose_or_interval_with_its_digits_concatenated(self):
        for expected, heard in (("每天1.5毫克", "每天15毫克"), ("间隔1-2天", "间隔12天")):
            primary = self.write("primary.txt", heard)
            secondary = self.write("secondary.txt", heard)
            for rule, exit_code in (("must_present", 1), ("must_absent", 0)):
                with self.subTest(expected=expected, rule=rule):
                    plan = self.write_json("numeric.json", {"cuts": [{rule: [expected]}]})
                    result = self.run_cli("verify", plan, primary, "--asr-secondary", secondary)
                    self.assertEqual(result.returncode, exit_code, result.stderr)
                    receipt = json.loads(result.stdout)
                    self.assertIs(receipt["pass"], exit_code == 0)
                    self.assertEqual(receipt["disagreements"], [])

    def test_matches_unicode_equivalents_and_srt_styles_for_both_phrase_rules(self):
        examples = (
            ("检查ＣＴ", "检查CT", ".txt"), ("按\u200b时\ufeff复查", "按时复查", ".txt"),
            ("按时～复查", "按时复查", ".txt"), ("间隔１～２天", "间隔1~2天", ".txt"),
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

    def test_caption_guard_accepts_clusters_at_exact_width_limit(self):
        for text in ("e\u0301", "é", "👩‍⚕️", "1️⃣"):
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
            "cuts": [{"caption_hard_limit": 1}, {}],
        })
        caps = self.captions({"text": "复查", "si": 0, "sf": 0, "ef": 1})
        other_active = self.write("其他识别.srt", active.read_text(encoding="utf-8"))
        other_caps = self.write("other_captions.json", caps.read_text(encoding="utf-8"))
        configured = verify_plan(plan, [active, other_active], captions_json=[caps, other_caps])
        self.assertEqual(configured["notes"], [])
        self.assertEqual(len(configured["fails"]), 1)
        self.assertIn("粗剪 1", configured["fails"][0])

    def test_srt_cannot_make_a_phrase_from_cues_separated_by_a_long_gap(self):
        content = "00:00:00,000 --> 00:00:01,000\n按时\n\n00:00:30,000 --> 00:00:31,000\n复查"
        primary = self.write("long_gap.srt", content)
        secondary = self.write("other_long_gap.srt", content)
        for rule in ("must_present", "must_absent"):
            with self.subTest(rule=rule):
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

    def test_verify_cli_rejects_malformed_srt_in_each_asr_role(self):
        timing = "00:00:00,000 --> 00:00:01,000"
        for content in (timing + " --> 00:00:99,000\n检查 CT",
                        timing + "\n检查 CT\n2\n00:00:65,000 --> 00:00:00,000\n误识别"):
            broken = self.write("broken.srt", content)
            for evidence in ((broken,), (self.primary, "--asr-secondary", broken)):
                with self.subTest(content=content, evidence=evidence):
                    result = self.run_cli("verify", self.plan, *evidence)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("SRT 第 1 段", result.stderr)
                    self.assertEqual(result.stdout, "")

    def test_empty_primary_and_secondary_evidence_block_even_with_only_must_absent(self):
        plan = self.write_json("only_forbidden.json", {"cuts": [{"must_absent": ["删掉"]}]})
        for filename, text in (("blank.txt", " \t\n"), ("blank.srt", "\ufeff\n"),
                               ("styles.srt", "00:00:00,000 --> 00:00:01,000\n<i>。\u200b</i>")):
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

    def test_cli_rejects_symlink_duplicates_within_each_evidence_role(self):
        plan = self.write_json("multiple.json", {"cuts": [{}, {}]})
        primary = self.write("first.txt", "按时复查")
        other_primary = self.write("second.txt", "按时复查")
        captions = self.captions({"text": "复查", "si": 0, "sf": 0, "ef": 1})
        for source, label, prefix in (
            (primary, "主识别", ()),
            (self.secondary, "副识别", (primary, other_primary, "--asr-secondary")),
            (captions, "字幕", (primary, other_primary, "--captions-json")),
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
        self.assertEqual([(row["cut_index"], row["cut_id"]) for row in receipt["cuts"]], [(0, "a"), (1, "b")])
        for row, paths in zip(receipt["cuts"], ((first, self.secondary, captions), (second, None, None))):
            for role, path in zip(("primary", "secondary", "captions"), paths):
                with self.subTest(cut=row["cut_id"], role=role):
                    recorded = row[f"{role}_path"]
                    self.assertEqual(Path(recorded).resolve() if recorded else None, path.resolve() if path else None)
                    self.assertEqual(row[f"{role}_sha256"], hashlib.sha256(path.read_bytes()).hexdigest() if path else None)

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
