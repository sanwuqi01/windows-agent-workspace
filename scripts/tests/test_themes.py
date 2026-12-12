import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import presets
import themes


class ThemeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def write(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_inherited_tokens_affect_four_renderers_and_preserve_layout(self):
        self.assertEqual({row["id"] for row in themes.list_themes()}, {"clinical-blue", "editorial-dark"})
        baseline = presets.resolve({"preset": "clinical-blue"}, self.root)["modules"]
        chapter = Path(baseline["chapter"]["params"]["style"])
        namebar = Path(baseline["namebar"]["params"]["style_file"])
        blue = themes.resolve("clinical-blue")
        dark = themes.resolve("editorial-dark", overrides={"tokens": {"brand": "#ffb464"}})
        self.assertEqual([item["ref"] for item in dark["lineage"]], ["clinical-blue@1.0.0", "editorial-dark@1.0.0"])
        self.assertEqual(blue["styles"]["timeline"], dark["styles"]["timeline"])
        for name, theme in (("blue", blue), ("dark", dark)):
            target = self.root / name
            result = themes.materialize(theme, target, chapter_path=chapter, namebar_path=namebar)
            self.assertEqual(result, themes.materialize(theme, target, chapter_path=chapter, namebar_path=namebar))
            chapter_style = json.loads(result["chapter_style"].read_bytes())
            name_style = json.loads(result["namebar_style"].read_bytes())
            old_name_style = json.loads(namebar.read_bytes())
            self.assertEqual(chapter_style["progress"], theme["tokens"]["brand"])
            self.assertEqual(name_style["card"]["box"], old_name_style["card"]["box"])
            self.assertEqual(name_style["accent"]["color"], theme["tokens"]["brand"])
            self.assertEqual(result["kinetic_accent"], theme["tokens"]["accent"])
            self.assertEqual(result["subtitle"]["color"], theme["tokens"]["text"])
            self.assertEqual(json.loads(result["theme_config"].read_bytes()), theme)
        self.assertNotEqual(blue["styles"]["subtitle"], dark["styles"]["subtitle"])

    def test_project_then_episode_override_and_save_freeze_under_source_drift(self):
        definition = {"schema_version": 1, "id": "clinic", "version": "2.0.0", "label": "诊室",
                      "extends": "clinical-blue@1.0.0", "tokens": {"brand": "#116688"}}
        self.write("clinic@2.0.0.json", definition)
        self.write("project.json", {"schema_version": 1, "preset": "clinical-blue", "theme": "clinic",
                                    "theme_dir": ".", "theme_overrides": {"tokens": {"brand": "#123456"}}})
        request = {"project_default": "project.json", "theme_overrides": {"tokens": {"text": "#FAFAFA"},
                    "styles": {"timeline": {"subtitle_top": 0.79}}}}
        plan = presets.save_plan(self.root / "plan.json", request, self.root)
        frozen = presets.freeze(self.root / "frozen.json", request, self.root)
        original = presets.resolve(request, self.root)
        self.assertEqual(original, presets.resolve({"plan": plan.name}, self.root))
        self.assertEqual(original["theme"]["tokens"]["brand"], "#123456")
        self.assertEqual(original["theme"]["styles"]["subtitle"]["color"], "#FAFAFA")
        self.assertEqual(original["theme"]["styles"]["timeline"]["subtitle_top"], 0.79)
        self.write("clinic@2.0.0.json", {**definition, "label": "修改主题"})
        with self.assertRaisesRegex(ValueError, "主题内容已变化"):
            presets.resolve({"plan": plan.name}, self.root)
        restored = presets.resolve({"frozen": frozen.name}, self.root)
        self.assertEqual(original["theme"], restored["theme"])
        self.assertNotIn("theme_dir", restored)
        self.assertIsInstance(themes.materialize(restored["theme"], self.root / "restored")["theme_config"], Path)

    def test_invalid_theme_overrides_fail_before_rendering(self):
        for patch, phrase in (({"tokens": {"accent": "#C920C9"}}, "accent_color"),
                              ({"styles": {"timeline": {"subtitle_top": 0.99}}}, "安全区"),
                              ({"styles": {"subtitle": {"font_path": "test"}}}, "未知字段")):
            with self.subTest(patch=patch), self.assertRaisesRegex(ValueError, phrase):
                themes.resolve("clinical-blue", overrides=patch)
        for name, parent in (("loop-a", "loop-b"), ("loop-b", "loop-a")):
            self.write(f"{name}@1.0.0.json", {"schema_version": 1, "id": name, "version": "1.0.0",
                       "label": name, "extends": f"{parent}@1.0.0"})
        with self.assertRaisesRegex(ValueError, "继承出现循环"):
            themes.resolve("loop-a", self.root)


if __name__ == "__main__":
    unittest.main()
