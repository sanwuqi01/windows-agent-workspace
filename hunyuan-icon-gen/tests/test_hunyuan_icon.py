"""Unit tests for hunyuan-icon-gen planner and alpha background removal."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import plan_icons
import remove_bg


class HunyuanIconTests(unittest.TestCase):
    def test_plans_icons_from_folic_acid_script_with_v35_protocol(self):
        script = "不是怀上了再补，而是孕前提前三个月吃叶酸，宝宝神经管闭合在四到六周，每天标准量0.4毫克。"
        plan = plan_icons.plan_icons_from_text(script, max_icons=4, base_seed=20261207)
        self.assertEqual(plan["model"], "hy-image-v3.5-preview")
        self.assertEqual(plan["provider"], "cloudbase")
        self.assertEqual(len(plan["icons"]), 4)
        for icon in plan["icons"]:
            req = icon["cloudbase_request"]
            self.assertEqual(req["model"], "hy-image-v3.5-preview")
            self.assertEqual(req["size"], "1024x1024")
            self.assertIn("#FFF589", icon["prompt"])
            self.assertIn("严禁出现任何文字", icon["prompt"])
            self.assertEqual(req["messages"][0]["role"], "user")

    def test_rejects_empty_text_and_bad_max(self):
        with self.assertRaises(ValueError):
            plan_icons.plan_icons_from_text("   ")
        with self.assertRaises(ValueError):
            plan_icons.plan_icons_from_text("叶酸", max_icons=0)

    def test_remove_bg_creates_valid_rgba_png(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            src = root / "black_icon.png"
            dst = root / "alpha_icon.png"
            # Generate a 128x128 synthetic black-bg icon with yellow center box via ffmpeg
            subprocess.run([
                remove_bg.find_ffmpeg(), "-y",
                "-f", "lavfi", "-i", "color=c=black:s=128x128:d=0.1,drawbox=x=32:y=32:w=64:h=64:color=0xFFF589:t=fill",
                "-frames:v", "1", str(src),
            ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            out = remove_bg.key_icon_to_transparent_png(src, dst, bg="black", size=256)
            self.assertTrue(out.is_file())
            self.assertGreater(out.stat().st_size, 200)


if __name__ == "__main__":
    unittest.main()
