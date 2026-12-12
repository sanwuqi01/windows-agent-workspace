import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import presets


class PresetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()

    def write(self, name, value):
        path = self.base / name
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return path

    def test_builtin_styles_and_distinct_module_combinations(self):
        rows = presets.list_presets()
        self.assertEqual({row["id"] for row in rows}, {"clinical-blue", "editorial-dark"})
        blue = presets.resolve({"preset": "clinical-blue@1.0.0"}, self.base)
        dark = presets.resolve({"preset": "editorial-dark@1.0.0"}, self.base)
        self.assertTrue(blue["modules"]["icons"]["enabled"])
        self.assertFalse(dark["modules"]["icons"]["enabled"])
        self.assertTrue(Path(blue["modules"]["chapter"]["params"]["style"]).is_absolute())
        self.assertEqual(dark["modules"]["namebar"]["params"]["preset"], "horizontal_duotone")
        json.dumps(blue)

    def test_project_default_episode_override_and_saved_plan(self):
        self.write("project.json", {"schema_version": 1, "preset": "clinical-blue@1.0.0",
                                    "overrides": {"sfx": {"enabled": False},
                                                  "kinetic": {"params": {"workers": 3}}}})
        request = {"project_default": "project.json",
                   "overrides": {"sfx": {"enabled": True},
                                 "namebar": {"params": {"order": "title_first"}}}}
        resolved = presets.resolve(request, self.base)
        self.assertTrue(resolved["modules"]["sfx"]["enabled"])
        self.assertEqual(resolved["modules"]["kinetic"]["params"]["workers"], 3)
        saved = presets.save_plan(self.base / "episode.json", request, self.base)
        restored = presets.resolve({"plan": saved.name}, self.base)
        self.assertEqual(resolved, restored)
        with self.assertRaisesRegex(ValueError, "已存在"):
            presets.save_plan(saved, request, self.base)

    def test_freeze_copies_assets_and_rejects_tamper(self):
        request = {"preset": "editorial-dark@1.0.0",
                   "overrides": {"compose": {"params": {"pack": True}}}}
        path = presets.freeze(self.base / "frozen.json", request, self.base)
        restored = presets.resolve({"frozen": path.name}, self.base)
        self.assertTrue(restored["modules"]["compose"]["params"]["pack"])
        style = Path(restored["modules"]["chapter"]["params"]["style"])
        self.assertEqual(style.parent, self.base / "frozen.assets")
        style.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "哈希不匹配"):
            presets.resolve({"frozen": path.name}, self.base)

    def test_invalid_fields_and_template_version_drift(self):
        with self.assertRaisesRegex(ValueError, "未知字段"):
            presets.resolve({"preset": "clinical-blue", "overrides":
                             {"icons": {"params": {"api_token": "secret"}}}}, self.base)
        with self.assertRaisesRegex(ValueError, "workers"):
            presets.resolve({"preset": "clinical-blue", "overrides":
                             {"kinetic": {"params": {"workers": 0}}}}, self.base)
        plan = presets.save_plan(self.base / "episode.json", {"preset": "clinical-blue"}, self.base)
        value = json.loads(plan.read_text(encoding="utf-8"))
        value["preset_sha256"] = "0" * 64
        plan.write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "模板内容已变化"):
            presets.resolve({"plan": plan.name}, self.base)

    def test_unrelated_broken_template_does_not_block_selection(self):
        source = presets.BUILTIN_DIR / "clinical-blue@1.0.0.json"
        template = json.loads(source.read_text(encoding="utf-8"))
        for module, key in presets.PATH_PARAMS:
            params = template["modules"][module]["params"]
            params[key] = str((source.parent / params[key]).resolve())
        self.write(source.name, template)
        self.write("unfinished@1.0.0.json", {})
        resolved = presets.resolve({"preset_dir": ".", "preset": "clinical-blue@1.0.0"}, self.base)
        self.assertEqual(resolved["preset"]["id"], "clinical-blue")

    def test_namebar_preset_override_changes_style_file(self):
        result = presets.resolve({"preset": "clinical-blue",
                                  "overrides": {"namebar": {"params": {"preset": "horizontal_blue"}}}},
                                 self.base)
        params = result["modules"]["namebar"]["params"]
        self.assertEqual(params["preset"], "horizontal_blue")
        self.assertEqual(Path(params["style_file"]).name, "horizontal_blue.json")

    def test_existing_freeze_assets_are_not_deleted(self):
        assets = self.base / "frozen.assets"
        assets.mkdir()
        marker = assets / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        with self.assertRaises(ValueError):
            presets.freeze(self.base / "frozen.json", {"preset": "clinical-blue"}, self.base)
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_external_preset_directory(self):
        folder = self.base / "custom"
        folder.mkdir()
        source = presets.BUILTIN_DIR / "clinical-blue@1.0.0.json"
        raw = json.loads(source.read_text(encoding="utf-8"))
        raw["id"] = "custom-blue"
        for module, key in presets.PATH_PARAMS:
            value = raw["modules"][module]["params"][key]
            raw["modules"][module]["params"][key] = str((source.parent / value).resolve())
        (folder / "custom-blue@1.0.0.json").write_text(json.dumps(raw), encoding="utf-8")
        result = presets.resolve({"preset": "custom-blue@1.0.0", "preset_dir": "custom"}, self.base)
        self.assertEqual(result["preset"]["id"], "custom-blue")
        self.assertEqual(len(presets.list_presets(folder)), 1)


if __name__ == "__main__":
    unittest.main()
