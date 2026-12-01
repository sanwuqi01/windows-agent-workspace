import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from templates import render_template_html


COMMON = {"title": "就诊前", "kicker": "就诊要点", "index_label": "01"}
CASES = {
    "checklist": {"items": ["药品名称", "报销条件", "结算方式"], "sub": "先问清楚", "foot": "问清楚再安排"},
    "steps": {"items": ["先核对名称", "再核对剂量"], "sub": "按顺序核对", "foot": "核对后再服用"},
    "compare": {"left_label": "常见误区", "right_label": "医学事实", "left_items": ["只看价格"], "right_items": ["先看适应症"], "foot": "先核对适应症"},
    "negation": {"wrong": "人人都适合", "right": "不是人人适合", "points": ["先看病史", "再问医生"], "foot": "需个体评估"},
    "takeaway": {"points": ["看清条件", "核对剂量"], "conclusion": "才可能有效"},
}


class TemplateTests(unittest.TestCase):
    def test_all_layouts_and_themes_follow_contract(self):
        for name, specific in CASES.items():
            for theme in ("obsidian", "porcelain", "paper", "kraft", "dark-teal"):
                with self.subTest(name=name, theme=theme):
                    rendered = render_template_html(name, COMMON | specific, 7, theme=theme, composition_id="testShot")
                    self.assertIn('id="stage"', rendered)
                    for attr in ('data-composition-id="testShot"', 'data-start="0"', 'data-duration="7"', 'data-width="1080"', 'data-height="1920"', 'data-fps="30"'):
                        self.assertIn(attr, rendered)
                    self.assertEqual(rendered.count('<script src='), 1)
                    self.assertIn('window.__timelines', rendered)
                    self.assertIn('paused: true', rendered)
                    self.assertIn('duration - .01', rendered)
                    self.assertIn('left: 96px', rendered)
                    self.assertIn('top: 560px', rendered)
                    self.assertIn('height: 846px', rendered)
                    self.assertNotIn('theme-dark-teal', rendered)

    def test_composition_ids_and_tween_contract(self):
        scripts = []
        for name, fields in CASES.items():
            for theme in ("obsidian", "porcelain", "paper", "kraft"):
                output = render_template_html(name, COMMON | fields, 3, theme=theme, composition_id="code-01")
                css = output.split("<style>")[1].split("</style>")[0]
                sizes = set(map(int, re.findall(r"font-size:\s*(\d+)px", css)))
                self.assertLessEqual(sizes, {104, 92, 76, 62, 56, 46})
                self.assertRegex(css, r"\.title-mask\s*\{[^}]*overflow:\s*hidden")
                script = output.split("<script>")[1].split("</script>")[0]
                self.assertNotRegex(script, r"\b(letterSpacing|fontSize|width|height|top|left|margin|padding|borderRadius)\s*:")
                self.assertIn("yPercent: 112", script)
                self.assertIn("scale: .965", script)
                scripts.append(script)
        # Parse and execute the exported JS, including the production code-01 ID.
        harness = """
const vm = require('node:vm');
for (const code of JSON.parse(require('node:fs').readFileSync(0, 'utf8'))) {
  const tl = {to() {return this}, from() {return this}, fromTo() {return this}};
  const context = {gsap:{timeline:()=>tl}, window:{}, document:{
    getElementById:()=>({dataset:{duration:'3'}}), querySelector:()=>null,
    querySelectorAll:()=>[]}};
  vm.runInNewContext(code, context);
  if (context.window.__timelines['code-01'] !== tl) throw Error('timeline registration failed');
}
"""
        dsh_node = Path.home() / ".dsh/dsh-runtimes/dsh-next-primary-runtime/dependencies/node/bin/node.exe"
        node_bin = str(dsh_node) if dsh_node.is_file() else "node"
        subprocess.run([node_bin, "-e", harness], input=json.dumps(scripts).encode(), check=True)

    def test_field_boundaries_and_source_qualifiers(self):
        for title in ("待定", "第一段", "标题1", "内容一"):
            with self.subTest(title=title), self.assertRaises(ValueError):
                render_template_html("steps", {"title": title, "items": ["核对", "确认"]}, 6)
        for field in ("有效", "才/有效"):
            with self.assertRaises(ValueError):
                render_template_html("checklist", {"title": "结果", "items": [field]}, 6,
                                     source_quote="结果才可能有效")
        for theme, colors in {"obsidian": ["#07090d", "#2dd4bf", "#fb7185"],
                              "porcelain": ["#F7F6F2", "#EFECE6", "#0F766E", "#E11D48"]}.items():
            output = render_template_html("takeaway", COMMON | CASES["takeaway"], 3, theme=theme)
            for color in colors:
                self.assertIn(color, output)
        for template in (None, []):
            with self.assertRaises(ValueError):
                render_template_html(template, {}, 3)

    def test_validation_and_escaping(self):
        fields = COMMON | CASES["checklist"]
        with self.assertRaises(ValueError):
            render_template_html("unknown", fields, 7)
        with self.assertRaises(ValueError):
            render_template_html("checklist", fields | {"extra": "x"}, 7)
        with self.assertRaises(ValueError):
            render_template_html("checklist", fields | {"items": []}, 7)
        with self.assertRaises(ValueError):
            render_template_html("checklist", fields | {"items": ["一二三四五六七八九十", "二"]}, 7)
        with self.assertRaises(ValueError):
            render_template_html("checklist", fields, 2)
        with self.assertRaises(ValueError):
            render_template_html("checklist", fields, 7, composition_id="bad id")
        with self.assertRaises(ValueError):
            render_template_html("checklist", fields, 7, source_quote="无关原文")
        special = fields | {"title": "A&B<病>"}
        output = render_template_html("checklist", special, 7)
        self.assertIn("A&amp;B&lt;病&gt;", output)
        self.assertNotIn("A&B<病>", output)

    def test_source_and_scrim(self):
        fields = COMMON | CASES["takeaway"]
        quote = "。".join([*COMMON.values(), *CASES["takeaway"]["points"], CASES["takeaway"]["conclusion"]])
        rendered = render_template_html("takeaway", fields, 6, source_quote=quote, theme="paper", subtitle_scrim=True)
        self.assertIn('class="subtitle-scrim" data-background', rendered)
        self.assertIn('top: 1450px', rendered)
        self.assertNotIn("letterSpacing", rendered)
        self.assertFalse(re.search(r"\.(?:to|from|fromTo)\([^\n]*?(?:fontSize|width|height|left|top):", rendered))

    def test_optional_fields_and_bounds(self):
        one = render_template_html("checklist", {"title": "核对", "items": ["药名"]}, 3)
        self.assertIn("药名", one)
        self.assertNotIn('class="foot"', one)
        self.assertNotIn('class="kicker"', one)
        self.assertIn("duration - 1.75", one)
        no_points = render_template_html("negation", {"title": "误区", "wrong": "都适合", "right": "须评估"}, 5)
        self.assertIn("须评估", no_points)
        with self.assertRaises(ValueError):
            render_template_html("negation", {"title": "误区", "wrong": "都适合", "right": "须评估", "points": ["一", "二", "三"]}, 5)
        largest = render_template_html("checklist", {
            "title": "就诊前<br>先核对", "items": ["核对药名", "核对剂量", "核对禁忌", "核对病史"],
            "sub": "按顺序核对", "foot": "确认后再使用",
        }, 6)
        self.assertIn("就诊前<br>先核对", largest)
        self.assertIn("height: 134px", largest)
        self.assertEqual(largest.count('class="row checklist"'), 4)

    def test_breaks_placeholders_and_theme_assets(self):
        fields = {"title": "核对/剂量", "items": ["核对药名"], "foot": "需要<br/>问医生"}
        output = render_template_html("checklist", fields, 6)
        self.assertIn("核对<br>剂量", output)
        self.assertIn("需要<br>问医生", output)
        with self.assertRaisesRegex(ValueError, "占位"):
            render_template_html("checklist", {"title": "核对", "items": ["标题1"]}, 6)
        porcelain = render_template_html("takeaway", {"title": "条件", "points": ["需就诊"], "conclusion": "先评估"}, 6, theme="porcelain")
        self.assertIn('class="subtitle-scrim" data-background', porcelain)
        paper = render_template_html("takeaway", {"title": "条件", "points": ["需就诊"], "conclusion": "先评估"}, 6, theme="paper")
        self.assertIn('id="grain" data-background', paper)
        self.assertIn("feDiffuseLighting", paper)
        self.assertIn("repeating-linear-gradient(90.6deg", paper)
        self.assertIn('window.__timelines = { "shot": tl }', paper)


if __name__ == "__main__":
    unittest.main()
