import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import plan


class PlanTests(unittest.TestCase):
    def test_extract_unique_top_level_object(self):
        text = '{"a": {"b": "} {"}, "c": []}'
        expected = json.loads(text)
        self.assertEqual(plan.extract_json_object("说明\n```json\n" + text + "\n```结束"), expected)
        self.assertEqual(plan.extract_json_object(text + text), expected)
        for reply in ('[{"a": 1}]', 'none', '{"outer": {"inner":1}', '{} {"b": 1}', '{"x":1,"x":2}'):
            with self.subTest(reply=reply), self.assertRaises(ValueError):
                plan.extract_json_object(reply)

    def test_worker_retries_validation_with_feedback_and_model(self):
        good = b'{"code_shots":[],"kuaizi_shots":[]}'
        with mock.patch.object(plan.subprocess, "run", side_effect=[
            mock.Mock(stdout=b'{}'), mock.Mock(stdout=good)
        ]) as run:
            self.assertEqual(plan.worker_plan("原文", "model-A"), json.loads(good))
            self.assertEqual(run.call_count, 2)
            command = run.call_args.args[0]
            self.assertEqual(command[command.index("--model") + 1], "model-A")
            self.assertIn("缺少 code_shots", run.call_args.kwargs["input"].decode())
        with mock.patch.object(plan.subprocess, "run", return_value=mock.Mock(stdout=b"bad")) as run:
            with self.assertRaises(ValueError):
                plan.worker_plan("原文")
            self.assertEqual(run.call_count, 2)

    def test_zero_shots_and_nonoverlapping_kuaizi_shots(self):
        source = "先做第一步，再观察变化。这里是另一处画面。"
        self.assertEqual(plan.validate_plan({"code_shots": [], "kuaizi_shots": []}, source), ([], []))
        raw = {
            "code_shots": [],
            "kuaizi_shots": [
                {"source_sentence": "先做第一步，再观察变化。", "summary": "按步骤观察变化", "anchor": "检查步骤", "style": "medical3d"},
                {"source_sentence": "这里是另一处画面。", "summary": "另一处画面", "anchor": "画面", "style": "warmReal"},
            ],
        }
        codes, ai = plan.validate_plan(raw, source)
        self.assertEqual(codes, [])
        self.assertEqual((ai[0]["start"], ai[0]["end"]), (0, 12))
        self.assertEqual(ai[1]["source_sentence"], source[ai[1]["start"]:ai[1]["end"]])
        raw["kuaizi_shots"][1]["source_sentence"] = "再观察变化。"
        with self.assertRaisesRegex(ValueError, "重叠"):
            plan.validate_plan(raw, source)

    def test_duplicate_json_key_and_kuaizi_field_validation(self):
        with self.assertRaisesRegex(ValueError, "重复键"):
            plan.parse_json('{"code_shots":[],"code_shots":[],"kuaizi_shots":[]}')
        for bad_anchor in ("", "器械！", "检查 单", "一二三四五六七八九十十一十二十三"):
            with self.subTest(bad_anchor=bad_anchor), self.assertRaisesRegex(ValueError, "anchor"):
                plan.validate_plan({"code_shots": [], "kuaizi_shots": [
                    {"source_sentence": "原文。", "summary": "原文", "anchor": bad_anchor, "style": "medical3d"}
                ]}, "原文。")
        for bad_summary in ("第一句。第二句", "第一行\n第二行"):
            with self.subTest(bad_summary=bad_summary), self.assertRaisesRegex(ValueError, "单句"):
                plan.validate_plan({"code_shots": [], "kuaizi_shots": [
                    {"source_sentence": "原文。", "summary": bad_summary, "anchor": "检查单", "style": "warmReal"}
                ]}, "原文。")
        with self.assertRaisesRegex(ValueError, "style"):
            plan.validate_plan({"code_shots": [], "kuaizi_shots": [
                {"source_sentence": "原文。", "summary": "原文", "anchor": "检查单", "style": "anime"}
            ]}, "原文。")
        _, ai = plan.validate_plan({"code_shots": [], "kuaizi_shots": [
            {"source_sentence": "原文。", "summary": "数值为 2.5。", "anchor": "检查单", "style": "warmReal"}
        ]}, "原文。")
        self.assertEqual(ai[0]["summary"], "数值为 2.5")

    def test_default_kuaizi_only_blocks_legacy_code_shots(self):
        source = "很多宝妈这时候还不知道自己怀孕了。"
        kuaizi_raw = {
            "code_shots": [],
            "kuaizi_shots": [{
                "source_sentence": source,
                "summary": "孕早期很多宝妈尚未察觉怀孕",
                "anchor": "验孕棒与日历",
                "style": "warmReal",
            }],
        }
        with self.assertRaisesRegex(ValueError, "已停用"):
            plan.validate_plan({
                "code_shots": [{"source_quote": source, "visual_brief": "先显示文字再切换下一句说明内容。", "seconds": 5}],
                "kuaizi_shots": [],
            }, source)

        env = {k: v for k, v in plan.os.environ.items() if k != "DSH_PLAN_MODEL"}
        for extra_args in ([], ["--kuaizi-only"], ["--mixed"], ["--plan-only"]):
            with self.subTest(extra_args=extra_args), tempfile.TemporaryDirectory() as folder:
                script, out = Path(folder) / "script.txt", Path(folder).resolve() / "out"
                script.write_text(source, encoding="utf-8")
                with mock.patch.dict(plan.os.environ, env, clear=True), \
                     mock.patch.object(plan, "worker_plan", return_value=kuaizi_raw) as wp, \
                     mock.patch.object(sys, "argv", ["plan.py", str(script), str(out)] + extra_args):
                    plan.main()
                wp.assert_called_once_with(source, None)
                saved = json.loads((out / "storyboard.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["mode"], "kuaizi_only")
                self.assertEqual(saved["code_shots"], [])
                self.assertEqual(len(saved["kuaizi_shots"]), 1)

    def test_resume_validates_kuaizi_plan_and_blocks_legacy_code_shots(self):
        source = "先做第一步，再观察变化。"
        kuaizi_raw = {
            "code_shots": [],
            "kuaizi_shots": [{
                "source_sentence": source,
                "summary": "先做第一步再观察变化",
                "anchor": "检查步骤",
                "style": "medical3d",
            }],
        }
        with tempfile.TemporaryDirectory() as folder:
            script, out = Path(folder) / "script.txt", Path(folder).resolve() / "out"
            script.write_text(source, encoding="utf-8")
            with mock.patch.object(plan, "worker_plan", return_value=kuaizi_raw), \
                 mock.patch.object(sys, "argv", ["plan.py", str(script), str(out), "--kuaizi-only"]):
                plan.main()
            # Valid kuaizi_only plan resumes cleanly
            with mock.patch.object(sys, "argv", ["plan.py", str(script), str(out), "--resume"]):
                plan.main()
            # Legacy plan with non-empty code_shots is blocked on --resume
            base_plan = json.loads((out / "storyboard.json").read_text(encoding="utf-8"))
            legacy_plan = {**base_plan, "code_shots": [{"id": "code-01", "source_quote": source, "start": 0, "end": len(source), "seconds": 5}]}
            (out / "storyboard.json").write_text(json.dumps(legacy_plan, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(sys, "argv", ["plan.py", str(script), str(out), "--resume"]):
                with self.assertRaisesRegex(ValueError, "已停用"):
                    plan.main()
            # Legacy mode or mixed=False with kuaizi_shots is also blocked on --resume
            for bad_patch, pattern in (
                ({"mode": "legacy_code_shots", "mixed": False}, "已停用"),
                ({"mode": "custom", "mixed": False}, "mixed"),
            ):
                with self.subTest(bad_patch=bad_patch):
                    (out / "storyboard.json").write_text(
                        json.dumps({**base_plan, **bad_patch}, ensure_ascii=False), encoding="utf-8"
                    )
                    with mock.patch.object(sys, "argv", ["plan.py", str(script), str(out), "--resume"]):
                        with self.assertRaisesRegex(ValueError, pattern):
                            plan.main()
            # Source mismatch is also blocked on --resume
            (out / "storyboard.json").write_text(json.dumps(base_plan, ensure_ascii=False), encoding="utf-8")
            script.write_text(source + "补充。", encoding="utf-8")
            with mock.patch.object(sys, "argv", ["plan.py", str(script), str(out), "--resume"]):
                with self.assertRaisesRegex(ValueError, "不一致"):
                    plan.main()


if __name__ == "__main__":
    unittest.main()
