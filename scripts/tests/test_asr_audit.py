import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.asr_audit import Segment, audit_segments, load_transcript, norm, parse_srt


SCRIPT = Path(__file__).resolve().parents[1] / "asr_audit.py"


def sequential(texts):
    return [Segment(index, index + 0.5, text) for index, text in enumerate(texts)]


class AuditTests(unittest.TestCase):
    def test_norm_preserves_numeric_separators_including_fullwidth_forms(self):
        for source, expected in (
            ("每天１．５毫克", "每天1.5毫克"), ("间隔１－２天", "间隔1-2天"),
            ("１～２", "1~2"), ("１／２", "1/2"), ("１：２", "1:2"),
            ("1.5-2.0", "1.5-2.0"), ("1 － 2", "1-2"), ("～按时／复查！", "按时复查"),
            ("1 －2天", "1-2天"), ("1- 2天", "1-2天"), ("1 - 2天", "1-2天"),
            ("1\t–\u00a02天", "1-2天"), ("1\u3000−\t2天", "1-2天"), ("1‑ 2天", "1-2天"),
            ("1 ~ 2", "1~2"), ("1 / 2", "1/2"), ("1 : 2", "1:2"),
            (".5毫克", ".5毫克"), ("每次．5毫克", "每次.5毫克"), ("−复查〜", "复查"),
            ("骨密度T值−2.5", "骨密度t值-2.5"), ("骨密度T值＋2.5", "骨密度t值+2.5"),
            ("骨密度T值− 2.5", "骨密度t值-2.5"), ("＋\t .5毫克", "+.5毫克"),
            ("1–.5毫克", "1-.5毫克"), ("1〜.5", "1~.5"), ("1／.5", "1/.5"), ("1：.5", "1:.5"),
        ):
            with self.subTest(source=source):
                self.assertEqual(norm(source), expected)
        for separator in "–—−‑－‐‒―":
            with self.subTest(separator=separator):
                self.assertEqual(norm(f"1{separator}2天"), "1-2天")
        for separator in "〜～〰⁓∼":
            with self.subTest(separator=separator):
                self.assertEqual(norm(f"1{separator}2天"), "1~2天")

    def test_norm_strips_control_and_format_characters(self):
        self.assertEqual(norm("\x00\x7f\x85\u200b\ufeff"), "")
        self.assertEqual(norm("按\x00时\u200b复查"), "按时复查")

    def test_norm_preserves_a_single_separator_between_numbers(self):
        for source, expected in (
            ("请看图3。1.5 毫克是单次用量。", "请看图3 1.5毫克是单次用量"),
            ("请看图3 1.5毫克", "请看图3 1.5毫克"),
            ("3，  、\t.5", "3 .5"), ("3。−.5", "3 -.5"), ("3。＋1", "3 +1"),
            ("3. 1.5", "3 1.5"), ("3\r\n1.5", "3 1.5"), ("3 -2", "3 -2"),
            ("3。 -2", "3 -2"), ("3 −2", "3 -2"), ("3 ‑2", "3 -2"),
            ("请参照图3\n−2.5是这次骨密度T值", "请参照图3 -2.5是这次骨密度t值"),
            ("骨密度T值−\n2.5", "骨密度t值2.5"),
        ):
            with self.subTest(source=source):
                self.assertEqual(norm(source), expected)

    def test_norm_never_folds_numeric_connectors_across_line_breaks(self):
        for line_break in ("\r", "\n", "\r\n"):
            for separator in "-−‑–—－~〜～/:":
                with self.subTest(line_break=line_break, separator=separator):
                    expected = "1 -2" if separator in "-−‑–—－" else "1 2"
                    self.assertEqual(norm(f"1{line_break}{separator}2"), expected)
                    self.assertEqual(norm(f"1{separator}{line_break}2"), "1 2")

    def test_norm_casefolds_unicode(self):
        self.assertEqual(norm("Straße"), "strasse")
        self.assertEqual(norm("STRASSE"), "strasse")

    def test_norm_strips_both_variation_selector_ranges(self):
        selectors = "".join(map(chr, (*range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0))))
        self.assertEqual(norm(selectors), "")
        self.assertEqual(norm(f'<font title="x">复{selectors}</font>查'), "复查")

    def test_a_detects_mixed_fillers_and_flushes_at_eof(self):
        segments = sequential(["医学内容", " 嗯 ", "对\n对", "呃", "呢", "呀啦"])
        report = audit_segments(segments)
        finding, = report["hallucinations"]["A"]
        self.assertFalse(report["pass"])
        self.assertEqual((finding["start"], finding["end"], finding["count"]), (1, 5.5, 5))

    def test_a_uses_the_last_filler_end_and_does_not_join_short_runs(self):
        segments = sequential(["哦"] * 5 + ["嗯好"] + ["是"] * 4 + [" ", "嗯嗯嗯", "去"])
        finding, = audit_segments(segments)["hallucinations"]["A"]
        self.assertEqual((finding["first_index"], finding["last_index"], finding["end"]), (0, 4, 4.5))

    def test_a_detects_five_punctuated_filler_cards(self):
        for cards in (["嗯。"] * 5, ["（嗯）", "嗯。", "，嗯、", "嗯， 啊！", " 嗯   "]):
            with self.subTest(cards=cards):
                finding, = audit_segments(sequential(cards))["hallucinations"]["A"]
                self.assertEqual((finding["first_index"], finding["count"]), (0, 5))

    def test_d_detects_single_glyph_after_removing_punctuation(self):
        cards = sequential([" 好！ ", "医学内容", "（来？）", "。"])
        orphans = audit_segments(cards)["warnings"]["orphans"]
        self.assertEqual([row["index"] for row in orphans], [0, 2])
        self.assertEqual(orphans[0]["text"], " 好！ ")

    def test_a_and_c_do_not_count_repeats_across_long_gaps(self):
        for rule, phrase, minimum in (("A", "嗯", 5), ("C", "按时复查", 10)):
            with self.subTest(rule=rule):
                segments = [Segment(60 * index, 60 * index + 0.5, phrase) for index in range(minimum)]
                self.assertTrue(audit_segments(segments)["pass"])
                self.assertEqual(audit_segments(segments, max_run_gap_s=59.5)["hallucinations"][rule][0]["count"], minimum)

    def test_a_and_c_flush_completed_runs_at_gap_and_eof(self):
        for rule, phrase, minimum in (("A", "嗯", 5), ("C", "按时复查", 10)):
            first = sequential([phrase] * minimum)
            second_start = first[-1].end + 5.001
            second = [Segment(second_start + seg.start, second_start + seg.end, seg.text) for seg in first]
            with self.subTest(rule=rule):
                findings = audit_segments(first + second)["hallucinations"][rule]
                self.assertEqual([(row["first_index"], row["count"]) for row in findings], [(0, minimum), (minimum, minimum)])

    def test_b_head_and_tail_only_with_all_terms(self):
        segments = [
            Segment(0, 1, "请不吝点赞，欢迎订阅，转发支持，打赏支持"),
            Segment(60, 61, "中文字幕"),
            Segment(150, 151, "我们这里可以转发"),
            Segment(240, 241, "本视频由团队制作，感谢观看"),
        ]
        report = audit_segments(segments, duration=300)
        matches = report["hallucinations"]["B"]
        self.assertFalse(report["pass"])
        self.assertEqual([item["index"] for item in matches], [0, 1, 3])
        self.assertEqual(matches[0]["terms"], ["请不吝点赞", "转发支持", "欢迎订阅", "打赏支持"])
        self.assertEqual(matches[-1]["terms"], ["本视频由", "感谢观看"])

    def test_b_allows_medical_instructions_at_the_edges(self):
        for text in (
            "就诊前请将检查报告转发给医生", "就诊前请转发这个视频给医生，方便评估步态",
            "请转发这个视频给门诊", "复诊时请转发这个视频发给护士，供本次步态的评估和记录",
            "请转发，这个视频给医生", "请先订阅复诊提醒，再转发这个视频给医生",
            "请订阅复诊提醒", "订阅复诊提醒",
        ):
            with self.subTest(text=text):
                segments = [Segment(5, 6, text), Segment(185, 186, text)]
                report = audit_segments(segments, duration=200)
                self.assertTrue(report["pass"])
                self.assertEqual(report["hallucinations"]["B"], [])

    def test_b_recognizes_explicit_promotional_phrases(self):
        terms = ("请不吝点赞", "点赞关注", "点赞订阅", "点赞转发", "转发支持", "关注转发", "一键三连",
                 "欢迎订阅", "订阅本频道", "请订阅本频道", "请订阅频道", "请订阅关注", "打赏支持",
                 "中文字幕", "本视频由", "感谢观看", "谢谢观看", "记得点赞", "字幕组")
        matches = audit_segments(sequential(terms))["hallucinations"]["B"]
        self.assertEqual(len(matches), len(terms))
        for row, term in zip(matches, terms):
            self.assertIn(term, row["terms"])

    def test_b_context_flags_promotional_and_subtitle_credits_at_both_edges(self):
        for text in (
            "转发一下这个视频", "转发这个视频", "转发这段视频", "转发支持", "字幕由某某字幕组校对",
            "字幕由志愿者提供", "记得订阅我们", "请点赞转发支持本频道", "欢迎订阅本频道",
            "请订阅我的频道", "订阅我们的频道", "记得订阅这个频道", "中文字幕由志愿者提供",
        ):
            with self.subTest(text=text):
                segments = [Segment(start, start + 1, text) for start in (5, 100, 185)]
                matches = audit_segments(segments, duration=200)["hallucinations"]["B"]
                self.assertEqual([row["index"] for row in matches], [0, 2])

    def test_b_medical_forwarding_does_not_exempt_other_promotions(self):
        for text, term in (
            *((f"请转发这个视频给家人{separator}给医生看检查报告", "转发这个视频")
              for separator in "，。！？；,.!?;"),
            *((f"请转发这个视频{separator}给医生看检查报告", "转发这个视频")
              for separator in "。！？；.!?;"),
            ("请转发这个视频给家人给医生看检查报告", "转发这个视频"),
            ("复诊时请转发这个视频供本次步态的评估和记录给护士", "转发这个视频"),
            *((f"{word}后请转发这个视频给医生", "转发这个视频")
              for word in ("关注并", "订阅并", "点赞", "打赏", "三连", "本频道",
                           "订阅频道", "关注我", "关注本", "关注公")),
            ("请关注转发这个视频给医生", "关注转发"),
            ("请转发支持这个视频给医生", "转发支持"),
            ("转发这个视频再将检查报告转发给医生", "转发这个视频"),
            ("转发这个视频给医生，请订阅我的频道", "请订阅我的频道"),
        ):
            with self.subTest(text=text):
                finding, = audit_segments(sequential([text]))["hallucinations"]["B"]
                self.assertIn(term, finding["terms"])

    def test_c_normalizes_and_flushes_at_eof(self):
        repeated = ["「检查 A！」", "检查 a。"] * 5
        segments = sequential(["其他内容", *repeated])
        finding, = audit_segments(segments)["hallucinations"]["C"]
        self.assertEqual((finding["start"], finding["end"], finding["count"]), (1, 10.5, 10))

    def test_c_ignores_nine_repeats_and_empty_normalization(self):
        segments = sequential(["相同文本"] * 9 + ["。"] * 10 + ["相同文本"] * 9)
        self.assertTrue(audit_segments(segments)["pass"])
        self.assertEqual(audit_segments([])["hallucinations"], {"A": [], "B": [], "C": []})

    def test_c_treats_styled_and_unicode_equivalent_text_as_a_repeat(self):
        variants = ["检查ＣＴ", "检\u200b查CT", "检查～CT", "<i>检查</i><b>CT</b>", r"{\an8}检查ct"]
        finding, = audit_segments(sequential(variants * 2))["hallucinations"]["C"]
        self.assertEqual(finding["count"], 10)

    def test_c_flushes_on_text_change(self):
        segments = sequential(["相同文本"] * 10 + ["另一句话"])
        finding, = audit_segments(segments)["hallucinations"]["C"]
        self.assertEqual((finding["start"], finding["end"], finding["count"]), (0, 9.5, 10))

    def test_orphans_include_neighbors_and_glossary_matches_are_advisory(self):
        segments = sequential([" 好 ", "心访颤动，心访颤动", "对", "再看心访颤动和站位", "来"])
        report = audit_segments(segments, {"心访颤动": "心房颤动", "站位": "占位", "无命中": "无"})
        self.assertTrue(report["pass"])
        first, middle, last = report["warnings"]["orphans"]
        self.assertIsNone(first["previous"])
        self.assertIsNone(last["next"])
        self.assertEqual((middle["start"], middle["end"]), (2, 2.5))
        self.assertEqual(middle["previous"]["text"], segments[1].text)
        self.assertEqual(middle["next"]["text"], segments[3].text)
        self.assertEqual(
            [(row["index"], row["wrong"], row["suggestion"], row["count"]) for row in report["warnings"]["glossary"]],
            [(1, "心访颤动", "心房颤动", 2), (3, "心访颤动", "心房颤动", 1), (3, "站位", "占位", 1)],
        )

    def test_srt_parses_multiline_bom_crlf_and_optional_index(self):
        content = ("\ufeff1\r\n00:00:01,250 --> 00:00:02,500\r\n第一行\r\n第二行\r\n \r\n  \r\n"
                   "01:02:03.125 --> 01:02:04.375 \t\r\n对\r\n")
        self.assertEqual(parse_srt(content), [Segment(1.25, 2.5, "第一行\n第二行"), Segment(3723.125, 3724.375, "对")])

    def test_srt_preserves_prose_arrow_and_accepts_coordinates_on_indented_timing(self):
        content = "1\n \t00:00:01,250 --> 00:00:02,500 \tX1:10  x2:20 Y1:30 y2:40 \t\n用药 --> 复查"
        self.assertEqual(parse_srt(content), [Segment(1.25, 2.5, "用药 --> 复查")])

    def test_srt_rejects_an_invalid_or_out_of_order_cue(self):
        for content in (
            "1\n00:00:00,000 --> 00:00:01,000\n有效\n\n2\n无效时码\n误识别",
            "1\n00:00:00,500 --> 00:00:00,000\n结束早于开始",
            "1\n00:00:03,000 --> 00:00:04,000\n较晚\n\n2\n00:00:00,500 --> 00:00:02,000\n较早",
        ):
            with self.subTest(content=content), self.assertRaises(ValueError):
                parse_srt(content)

    def test_whisper_duration_locates_tail_even_when_transcript_ends_early(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "whisper.json"
            path.write_text(json.dumps({"duration": 300, "segments": [
                {"start": 100, "end": 102, "text": "中间提及转发"},
            ]}), encoding="utf-8")
            segments, duration = load_transcript(path)
            self.assertEqual(duration, 300)
            self.assertTrue(audit_segments(segments, duration=duration)["pass"])


class AuditCliTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, encoding="utf-8")

    def test_cli_b_medical_forwarding_in_whisper_json_and_srt(self):
        cases = (
            ("请把您关注的动作录下来并转发这个视频给医生", 0, None),
            ("请转发这个，视频给医生", 0, None),
            ("就诊前请点赞转发这个视频给医生，方便评估步态", 2, "点赞转发"),
            ("请转发这个视频给家人，给医生看检查报告", 2, "转发这个视频"),
            ("请转发这个视频，然后把检查报告交给医生", 2, "转发这个视频"),
            ("请关注并转发这个视频给医生", 2, "转发这个视频"),
            ("请订阅并转发这个视频给医生", 2, "转发这个视频"),
            ("就诊前请转发这个视频给医生，方便评估步态", 0, None),
            ("就诊前请将检查报告转发给医生", 0, None),
            ("请关注双脚落地位置，并转发这个视频给医生评估步态", 0, None),
            ("请订阅复诊提醒，再转发这个视频给医生", 0, None),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            whisper, srt = root / "识别.json", root / "识别.srt"
            for sentence, exit_code, term in cases:
                whisper.write_text(json.dumps({"duration": 200, "segments": [
                    {"start": 5, "end": 6, "text": sentence},
                    {"start": 185, "end": 186, "text": sentence},
                    {"start": 199, "end": 200, "text": "结束"},
                ]}), encoding="utf-8")
                srt.write_text(f"00:00:05,000 --> 00:00:06,000\n{sentence}\n\n"
                               f"00:03:05,000 --> 00:03:06,000\n{sentence}\n\n"
                               "00:03:19,000 --> 00:03:20,000\n结束", encoding="utf-8")
                for transcript in (whisper, srt):
                    with self.subTest(sentence=sentence, suffix=transcript.suffix):
                        result = self.run_cli(transcript)
                        self.assertEqual(result.returncode, exit_code, result.stderr)
                        findings = json.loads(result.stdout)["hallucinations"]["B"]
                        self.assertEqual([finding["start"] for finding in findings], [5, 185] if term else [])
                        for finding in findings:
                            self.assertIn(term, finding["terms"])

    def test_cli_rejects_a_trailing_timing_suffix_and_a_cue_swallowed_into_text(self):
        with tempfile.TemporaryDirectory() as directory:
            srt = Path(directory) / "识别.srt"
            for suffix, diagnostic in (
                (" --> 00:00:99,000\n有效", "时间行无效"),
                (" X1:0 X2:1 junk\n有效", "时间行无效"),
                (" X1:0 X2:1 Y1:30 Y2:40 --> 00:00:03,000\n有效", "时间行无效"),
                ("\n有效\n2\n00:00:65,000 --> 00:00:00,000\n误识别", "正文含时码箭头"),
                ("\n有效\n2\n00:00:01,000 --> 00:00:02,000\n下一条", "正文含时码箭头"),
                ("\n有效\n2\n00 : 00 : 01,000 --> 无效\n下一条", "正文含时码箭头"),
            ):
                with self.subTest(suffix=suffix):
                    srt.write_text("1\n00:00:00,000 --> 00:00:01,000" + suffix, encoding="utf-8")
                    result = self.run_cli(srt, "--allow-warnings")
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(diagnostic, result.stderr)
                    self.assertEqual(result.stdout, "")

    def test_cli_accepts_coordinates_and_arrow_prose_and_rejects_huge_hours_without_traceback(self):
        with tempfile.TemporaryDirectory() as directory:
            srt = Path(directory) / "识别.srt"
            srt.write_text("1\n  00:00:00,000 --> 00:00:01,000 X1:10 X2:20 Y1:30 Y2:40\n用药 --> 复查",
                           encoding="utf-8")
            result = self.run_cli(srt)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["segment_count"], 1)
            srt.write_text(f"00:00:00,000 --> {'9' * 310}:00:01,000\n复查", encoding="utf-8")
            result = self.run_cli(srt)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("时间行无效", result.stderr)
            self.assertNotIn("Traceback", result.stderr)

    def test_cli_a_and_c_compare_exact_decimal_boundaries_in_whisper_json_and_srt(self):
        def timestamp(milliseconds):
            return f"00:00:{milliseconds // 1000:02},{milliseconds % 1000:03}"

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for rule, text, minimum in (("A", "嗯。", 5), ("C", "按时复查", 10)):
                for previous_end, limit, extra, blocked in (
                    (3000, "5.0", 0, True), (3002, "5.0", 0, True), (3002, "5.0", 1, False),
                    (3002, "5.01", -9, True), (1400, "0.8", 0, True), (1400, "0.8", 1, False),
                ):
                    final_start = previous_end + round(float(limit) * 1000) + extra
                    spans = [(i * 100, i * 100 + 50) for i in range(minimum - 2)]
                    spans += [(spans[-1][1], previous_end), (final_start, final_start + 100)]
                    whisper = root / "whisper.json"
                    whisper.write_text(json.dumps({"segments": [
                        {"start": start / 1000, "end": end / 1000, "text": text} for start, end in spans
                    ]}), encoding="utf-8")
                    srt = root / "识别.srt"
                    srt.write_text("\n\n".join(
                        f"{timestamp(start)} --> {timestamp(end)}\n{text}" for start, end in spans
                    ), encoding="utf-8")
                    args = () if limit == "5.0" else ("--max-run-gap", limit)
                    for transcript in (whisper, srt):
                        with self.subTest(rule=rule, transcript=transcript.name, limit=limit, start=final_start):
                            result = self.run_cli(transcript, *args)
                            self.assertEqual(result.returncode, 2 if blocked else 0, result.stderr)
                            findings = json.loads(result.stdout)["hallucinations"][rule]
                            self.assertEqual([row["count"] for row in findings], [minimum] if blocked else [])

    def test_cli_max_run_gap_overrides_default_and_rejects_invalid_values(self):
        with tempfile.TemporaryDirectory() as directory:
            transcript = Path(directory) / "whisper.json"
            transcript.write_text(json.dumps({"segments": [
                {"start": i * 6, "end": i * 6 + 0.5, "text": "嗯。"} for i in range(5)
            ]}), encoding="utf-8")
            self.assertEqual(self.run_cli(transcript).returncode, 0)
            result = self.run_cli(transcript, "--max-run-gap", "5.5")
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual(json.loads(result.stdout)["hallucinations"]["A"][0]["count"], 5)
            for invalid in ("-1", "nan", "inf"):
                with self.subTest(invalid=invalid):
                    result = self.run_cli(transcript, "--max-run-gap", invalid)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("max_run_gap_s", result.stderr)

    def test_cli_blocks_hallucinations_unless_override_keeps_failure_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            srt = root / "识别.srt"
            out = root / "审计.json"
            original = "1\r\n00:00:00,000 --> 00:00:04,000\r\n感谢观看\r\n".encode("utf-8-sig")
            srt.write_bytes(original)
            failed = self.run_cli(srt, "--out", out)
            self.assertEqual(failed.returncode, 2, failed.stderr)
            raw = out.read_bytes()
            self.assertNotIn(b"\r", raw)
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            self.assertFalse(json.loads(raw)["pass"])
            overridden = self.run_cli(srt, "--allow-warnings")
            self.assertEqual(overridden.returncode, 0, overridden.stderr)
            self.assertEqual(json.loads(overridden.stdout), json.loads(raw))
            self.assertEqual(srt.read_bytes(), original)

    def test_cli_loads_glossary_and_refuses_to_overwrite_an_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            srt = root / "识别.srt"
            glossary = root / "专名.json"
            srt.write_text("00:00:00,000 --> 00:00:01,000\n心访颤动", encoding="utf-8")
            glossary.write_text('{"心访颤动":"心房颤动"}', encoding="utf-8")
            passed = self.run_cli(srt, "--glossary", glossary)
            self.assertEqual(passed.returncode, 0, passed.stderr)
            self.assertEqual(json.loads(passed.stdout)["warnings"]["glossary"][0]["suggestion"], "心房颤动")
            original = glossary.read_bytes()
            rejected = self.run_cli(srt, "--glossary", glossary, "--out", glossary)
            self.assertEqual(rejected.returncode, 2)
            self.assertEqual(glossary.read_bytes(), original)
