import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.asr_audit import Segment, audit_segments, load_transcript, parse_srt


SCRIPT = Path(__file__).resolve().parents[1] / "asr_audit.py"


def sequential(texts):
    return [Segment(index, index + 0.5, text) for index, text in enumerate(texts)]


class AuditTests(unittest.TestCase):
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

    def test_b_head_and_tail_only_with_all_terms(self):
        segments = [
            Segment(0, 1, "请不吝点赞，订阅，转发，打赏支持"),
            Segment(60, 61, "中文字幕"),
            Segment(150, 151, "我们这里可以转发"),
            Segment(240, 241, "本视频由团队制作，感谢观看"),
        ]
        report = audit_segments(segments, duration=300)
        matches = report["hallucinations"]["B"]
        self.assertFalse(report["pass"])
        self.assertEqual([item["index"] for item in matches], [0, 1, 3])
        self.assertEqual(matches[0]["terms"], ["请不吝点赞", "订阅", "转发", "打赏支持"])
        self.assertEqual(matches[-1]["terms"], ["本视频由", "感谢观看"])

    def test_c_normalizes_and_flushes_at_eof(self):
        repeated = ["「检查 A！」", "检查 a。"] * 5
        segments = sequential(["其他内容", *repeated])
        finding, = audit_segments(segments)["hallucinations"]["C"]
        self.assertEqual((finding["start"], finding["end"], finding["count"]), (1, 10.5, 10))

    def test_c_ignores_nine_repeats_and_empty_normalization(self):
        segments = sequential(["相同文本"] * 9 + ["。"] * 10 + ["相同文本"] * 9)
        self.assertTrue(audit_segments(segments)["pass"])
        self.assertEqual(audit_segments([])["hallucinations"], {"A": [], "B": [], "C": []})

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
                   "01:02:03.125 --> 01:02:04.375 X1:0 X2:1\r\n对\r\n")
        self.assertEqual(parse_srt(content), [Segment(1.25, 2.5, "第一行\n第二行"), Segment(3723.125, 3724.375, "对")])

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
