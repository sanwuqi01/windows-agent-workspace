#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""视频包装效果 · 竖屏 · 纸感 —— 一条命令出一镜（可直接 render.cmd）。

用法：
  python new_shot.py <输出目录> --title "不同城市" \
      --item "能报项目" --item "报销条件" --item "结算规则" \
      --foot "都可能有较大差别" --seconds 6 [--variant paper|kraft] [--sub "具体说明"]

产物：<输出目录>/index.html（单文件、无外链、GSAP 契约齐全）
下一步：medical-motion\\render.cmd "<输出目录>\\index.html" "<另给一个新目录>" <seconds>
"""
import argparse
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
THEME = (HERE / "theme.css").read_text(encoding="utf-8")
TEMPLATE = (HERE / "template.html").read_text(encoding="utf-8")
META = json.loads((HERE / "tokens.json").read_text(encoding="utf-8"))

# 条目纵向布局：n -> (首行 top, 行距, hairline top, 脚注 top)
LAYOUT = {
    1: (700, 0, 980, 1080),
    2: (620, 210, 1140, 1220),
    3: (560, 210, 1130, 1210),
    4: (520, 192, 1180, 1250),
}

TICK_SVG = ('<div class="box"><svg viewBox="0 0 40 32">'
            '<path pathLength="1" d="M3 16l11 12L37 3"/></svg></div>')


def build(args):
    items = [t.strip() for t in args.item if t and t.strip()]
    if not 1 <= len(items) <= 4:
        sys.exit("条目数量应为 1–4 条（竖屏一屏放不下更多）")
    if any(len(t) > 9 for t in items):
        sys.exit("单条不超过 9 个全角字，超了要拆行或换布局")
    if not 5 <= args.seconds <= 15:
        sys.exit("时长建议 5–15 秒整数")
    variant = "theme-paper" if args.variant == "paper" else "theme-kraft"
    conf = META["variants"][args.variant]

    first, gap, hair_top, foot_top = LAYOUT[len(items)]
    blocks = []
    for i, text in enumerate(items):
        top = first + i * gap
        blocks.append(
            f'  <div class="rule" data-rule style="top:{top - 48}px"></div>\n'
            f'  <div class="item" style="top:{top}px">{TICK_SVG}'
            f'<span class="tx">{text}</span></div>'
        )

    subline = (f'  <div class="sub" id="sub">{args.sub}</div>\n' if args.sub else "")
    foot = (f'  <div class="foot" id="foot" style="top:{foot_top}px">{args.foot}</div>'
            if args.foot else "")

    html = (TEMPLATE
            .replace("<!--INLINE:theme.css-->", THEME)
            .replace("{{TITLE_TEXT}}", args.title)
            .replace("{{TITLE}}", args.title)
            .replace("{{SUBLINE}}", subline.rstrip("\n"))
            .replace("{{ITEMS}}", "\n".join(blocks))
            .replace("{{HAIR_TOP}}", str(hair_top))
            .replace("{{FOOT}}", foot)
            .replace("{{VARIANT}}", variant)
            .replace("{{ID}}", args.id or "paperShot")
            .replace("{{SECONDS}}", str(args.seconds))
            .replace("{{MOTTLE}}", str(conf["mottle"]))
            .replace("{{TOOTH}}", str(conf["tooth"])))
    if "{{" in html:
        left = sorted(set(re.findall(r"\{\{[A-Z_]+\}\}", html)))
        sys.exit(f"模板占位未替换：{left}")
    return html


def main():
    ap = argparse.ArgumentParser(description="视频包装效果-竖屏-纸感：生成一镜 HTML")
    ap.add_argument("out", type=pathlib.Path)
    ap.add_argument("--title", required=True)
    ap.add_argument("--sub", default="")
    ap.add_argument("--item", action="append", default=[])
    ap.add_argument("--foot", default="")
    ap.add_argument("--seconds", type=int, default=6)
    ap.add_argument("--variant", choices=["paper", "kraft"], default="paper")
    ap.add_argument("--id", default="paperShot")
    args = ap.parse_args()

    html = build(args)
    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / "index.html"
    target.write_text(html, encoding="utf-8")
    print(target)
    print(f'渲染：render.cmd "{target}" "<新目录>" {args.seconds}')


if __name__ == "__main__":
    main()
