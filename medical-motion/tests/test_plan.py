import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import plan
import generate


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
            self.assertEqual(plan.worker_plan("原文", False, "model-A"), json.loads(good))
            self.assertEqual(run.call_count, 2)
            command = run.call_args.args[0]
            self.assertEqual(command[command.index("--model") + 1], "model-A")
            self.assertIn("缺少 code_shots", run.call_args.kwargs["input"].decode())
        with mock.patch.object(plan.subprocess, "run", return_value=mock.Mock(stdout=b"bad")) as run:
            with self.assertRaises(ValueError):
                plan.worker_plan("原文", False)
            self.assertEqual(run.call_count, 2)

    def test_template_plan_renders_without_html_worker(self):
        source = "就诊前，问清项目。"
        fields = {"title": "就诊前", "items": ["问清项目"]}
        shot = {"source_quote": source, "template": "checklist", "fields": fields, "seconds": 5}
        raw = {"code_shots": [shot], "kuaizi_shots": []}
        for changes in ({"template": "missing"}, {"fields": {}},
                        {"fields": {**fields, "items": ["新增结论"]}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                plan.validate_plan({**raw, "code_shots": [{**shot, **changes}]}, source, False, allow_code_shots=True)
        with tempfile.TemporaryDirectory() as folder:
            script, out = Path(folder) / "script", Path(folder).resolve() / "out"
            script.write_text(source, encoding="utf-8")
            argv = ["plan.py", str(script), str(out), "--allow-legacy-code-shots"]
            with mock.patch.object(plan, "worker_plan", return_value=raw), mock.patch.object(
                sys, "argv", argv + ["--plan-only", "--theme", "paper", "--subtitle-scrim"]
            ):
                plan.main()
            with mock.patch.object(sys, "argv", argv + ["--resume"]), mock.patch.object(
                plan, "generate_and_render", side_effect=AssertionError("template used free mode")
            ), mock.patch.object(plan, "render_html") as render:
                plan.main()
            render.assert_called_once_with(out / "code-01.html", out / "code-01", 5, layout_qa=True)
            self.assertIn('data-composition-id="code-01"', (out / "code-01.html").read_text(encoding="utf-8"))
            request = json.loads((out / "code-01.request.json").read_text(encoding="utf-8"))
            self.assertEqual((request["fields"], request["theme"], request["subtitle_scrim"]), (fields, "paper", True))

    def test_free_generation_passes_model_and_theme_to_worker(self):
        reply = b'<!doctype html><html><head></head><body></body></html>'
        with mock.patch.object(generate.subprocess, "run", return_value=mock.Mock(stdout=reply)) as call:
            generate.generate_html("核对", 6, model="deepseek-v4-pro", theme="porcelain", subtitle_scrim=True)
        self.assertIn("--model", call.call_args.args[0])
        self.assertIn("deepseek-v4-pro", call.call_args.args[0])
        prompt = call.call_args.kwargs["input"].decode()
        self.assertIn("本镜头主题为 porcelain", prompt)
        self.assertIn("从 y=1450 起", prompt)

    def test_zero_shots_and_nonoverlapping_mixed_shots(self):
        source = "先做第一步，再观察变化。这里是另一处画面。"
        self.assertEqual(plan.validate_plan({"code_shots": [], "kuaizi_shots": []}, source, False), ([], []))
        raw = {
            "code_shots": [{"source_quote": "先做第一步，再观察变化。", "visual_brief": "先显示第一步方框，再以箭头显示观察变化。", "seconds": 6}],
            "kuaizi_shots": [{"source_sentence": "这里是另一处画面。", "summary": "另一处画面", "anchor": "画面", "style": "warmReal"}],
        }
        codes, ai = plan.validate_plan(raw, source, True, allow_code_shots=True)
        self.assertEqual((codes[0]["start"], codes[0]["end"]), (0, 12))
        self.assertEqual(ai[0]["source_sentence"], source[ai[0]["start"]:ai[0]["end"]])
        raw["kuaizi_shots"][0]["source_sentence"] = "再观察变化。"
        with self.assertRaisesRegex(ValueError, "重叠"):
            plan.validate_plan(raw, source, True, allow_code_shots=True)

    def test_information_only_brief_and_legacy_plan(self):
        quote = "先核对胶囊的名称，再核对剂量。"
        shot = {"source_quote": quote, "visual_brief": "先读“胶囊的名称”，再读“剂量”，两者按原文顺序呈现。", "seconds": 6}
        raw = {"code_shots": [shot], "kuaizi_shots": []}
        plan.validate_plan(raw, quote, False, allow_code_shots=True)
        shot["visual_brief"] += " 用渐变底。"
        with self.assertRaisesRegex(ValueError, "美术描述"):
            plan.validate_plan(raw, quote, False, allow_code_shots=True)
        shot["seconds"] = 2
        plan.validate_plan(raw, quote, False, legacy=True, allow_code_shots=True)

    def test_layout_failure_gets_exactly_one_correction(self):
        with tempfile.TemporaryDirectory() as folder:
            html = Path(folder) / "shot.html"
            with mock.patch.object(generate, "generate_html", side_effect=["first", "second"]) as author, mock.patch.object(
                generate, "render_html", side_effect=[generate.LayoutError("文字越界"), generate.LayoutError("条目重叠")]
            ), self.assertRaisesRegex(generate.LayoutError, "条目重叠"):
                generate.generate_and_render("原文", 6, "信息结构", html, Path(folder) / "out")
            self.assertEqual(author.call_args_list[-1], mock.call("原文", 6, "信息结构", "文字越界"))
            self.assertEqual(html.read_text(encoding="utf-8"), "second")

    def test_duplicate_json_key_and_bad_anchor(self):
        with self.assertRaisesRegex(ValueError, "重复键"):
            plan.parse_json('{"code_shots":[],"code_shots":[],"kuaizi_shots":[]}')
        with self.assertRaisesRegex(ValueError, "anchor"):
            plan.validate_plan({"code_shots": [], "kuaizi_shots": [
                {"source_sentence": "原文。", "summary": "原文", "anchor": "器械！", "style": "medical3d"}
            ]}, "原文。", True)
        _, ai = plan.validate_plan({"code_shots": [], "kuaizi_shots": [
            {"source_sentence": "原文。", "summary": "数值为 2.5。", "anchor": "检查单", "style": "warmReal"}
        ]}, "原文。", True)
        self.assertEqual(ai[0]["summary"], "数值为 2.5")

    def test_failed_render_can_resume_but_changed_brief_cannot_skip(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "script.txt"
            source.write_text("先看步骤，再看结果。", encoding="utf-8")
            output = root / "episode"
            raw = {"code_shots": [{"source_quote": "先看步骤，再看结果。", "visual_brief": "画面左侧显示步骤，箭头逐帧移动到右侧结果。", "seconds": 6}], "kuaizi_shots": []}

            def fail_render(html, target, seconds, *, layout_qa):
                self.assertTrue(layout_qa)
                (target / "project").mkdir(parents=True)
                (target / "project" / "index.html").write_text(html.read_text(encoding="utf-8"), encoding="utf-8")
                raise RuntimeError("render failed")

            with mock.patch.object(plan, "worker_plan", return_value=raw), mock.patch.object(generate, "generate_html", return_value="<html></html>"), mock.patch.object(generate, "render_html", side_effect=fail_render), mock.patch.object(sys, "argv", ["plan.py", str(source), str(output), "--allow-legacy-code-shots"]):
                with self.assertRaisesRegex(RuntimeError, "render failed"):
                    plan.main()
            self.assertTrue((output / "storyboard.json").is_file())
            self.assertTrue((output / "code-01" / "project" / "index.html").is_file())

            def finish_render(html, target, seconds, *, layout_qa):
                self.assertTrue(layout_qa)
                self.assertEqual(html, target / "project" / "index.html")
                (target / "motion.mp4").write_bytes(b"test")

            with mock.patch.object(generate, "generate_html", side_effect=AssertionError("must reuse HTML")), mock.patch.object(plan, "render_html", side_effect=finish_render), mock.patch.object(sys, "argv", ["plan.py", str(source), str(output), "--resume", "--allow-legacy-code-shots"]):
                plan.main()
            saved = json.loads((output / "storyboard.json").read_text(encoding="utf-8"))
            saved["code_shots"][0]["visual_brief"] += " 修改"
            (output / "storyboard.json").write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(sys, "argv", ["plan.py", str(source), str(output), "--resume", "--allow-legacy-code-shots"]):
                with self.assertRaisesRegex(ValueError, "方案已变更"):
                    plan.main()

    def test_default_kuaizi_only_blocks_legacy_code_shots_and_skips_render(self):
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
        # Default validate_plan rejects non-empty code_shots
        with self.assertRaisesRegex(ValueError, "已停用"):
            plan.validate_plan({
                "code_shots": [{"source_quote": source, "visual_brief": "先显示文字再切换下一句说明内容。", "seconds": 5}],
                "kuaizi_shots": [],
            }, source, True)

        # Default CLI invocation (and --mixed without --allow-legacy-code-shots) runs kuaizi_only and never renders
        for extra_args in ([], ["--kuaizi-only"], ["--mixed"]):
            with self.subTest(extra_args=extra_args), tempfile.TemporaryDirectory() as folder:
                script, out = Path(folder) / "script.txt", Path(folder).resolve() / "out"
                script.write_text(source, encoding="utf-8")
                with mock.patch.object(plan, "worker_plan", return_value=kuaizi_raw) as wp, \
                     mock.patch.object(plan, "render_html", side_effect=AssertionError("must not render")), \
                     mock.patch.object(plan, "generate_and_render", side_effect=AssertionError("must not render")), \
                     mock.patch.object(sys, "argv", ["plan.py", str(script), str(out)] + extra_args):
                    plan.main()
                self.assertTrue(wp.call_args.kwargs["kuaizi_only"])
                saved = json.loads((out / "storyboard.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["mode"], "kuaizi_only")
                self.assertEqual(saved["code_shots"], [])
                self.assertEqual(len(saved["kuaizi_shots"]), 1)

    def test_resume_rejects_legacy_code_shots_without_explicit_opt_in(self):
        source = "先做第一步，再观察变化。"
        raw = {"code_shots": [{"source_quote": source, "visual_brief": "画面左侧先显示第一步文字，再通过箭头展示观察变化过程。", "seconds": 5}], "kuaizi_shots": []}
        with tempfile.TemporaryDirectory() as folder:
            script, out = Path(folder) / "script.txt", Path(folder).resolve() / "out"
            script.write_text(source, encoding="utf-8")
            with mock.patch.object(plan, "worker_plan", return_value=raw), \
                 mock.patch.object(sys, "argv", ["plan.py", str(script), str(out), "--allow-legacy-code-shots", "--plan-only"]):
                plan.main()
            with mock.patch.object(sys, "argv", ["plan.py", str(script), str(out), "--resume"]):
                with self.assertRaisesRegex(ValueError, "已停用"):
                    plan.main()

    def test_mutually_exclusive_kuaizi_only_and_legacy_flag(self):
        with tempfile.TemporaryDirectory() as folder:
            script, out = Path(folder) / "script.txt", Path(folder).resolve() / "out"
            script.write_text("原文。", encoding="utf-8")
            with mock.patch.object(sys, "argv", ["plan.py", str(script), str(out), "--kuaizi-only", "--allow-legacy-code-shots"]):
                with self.assertRaises(SystemExit):
                    plan.main()


if __name__ == "__main__":
    unittest.main()
