"""Deterministic editorial motion layouts for HyperFrames."""

from __future__ import annotations

import html
import json
import re
from collections.abc import Mapping
from pathlib import Path


_REQUIRED = {
    "checklist": {"title", "items"},
    "steps": {"title", "items"},
    "compare": {"title", "left_label", "right_label", "left_items", "right_items"},
    "negation": {"title", "wrong", "right"},
    "takeaway": {"title", "points", "conclusion"},
}
_OPTIONAL = {
    "checklist": {"kicker", "index_label", "sub", "foot"},
    "steps": {"kicker", "index_label", "sub", "foot"},
    "compare": {"kicker", "index_label", "foot"},
    "negation": {"kicker", "index_label", "points", "foot"},
    "takeaway": {"kicker", "index_label"},
}
_PALETTES = {
    "obsidian": ("#07090d", "#142230", "#f8fafc", "#94a8b8", "#2dd4bf", "#fb7185", "rgba(255,255,255,.065)", "rgba(255,255,255,.16)", "rgba(0,0,0,.42)"),
    "porcelain": ("#EFECE6", "#F7F6F2", "#16313a", "#55727a", "#0F766E", "#E11D48", "#FFFFFF", "rgba(30,75,82,.18)", "rgba(22,49,58,.12)"),
    "paper": ("#f8f1e4", "#eee1cb", "#241f1a", "#8a7b67", "#2e6c5d", "#b4462f", "rgba(255,252,245,.88)", "rgba(122,96,64,.34)", "rgba(96,70,42,.16)"),
    "kraft": ("#eeddbe", "#dcc396", "#2b2016", "#7a6147", "#2f5548", "#a63a26", "rgba(253,244,227,.64)", "rgba(92,66,38,.42)", "rgba(74,50,26,.15)"),
}


def _plain(value: object, name: str, *, width: int = 9, lines: int = 1) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{name} 必须是非空、无首尾空格的文字")
    value = re.sub(r"<br\s*/?>|<[^<>]*>|/", lambda m: (
        "\n" if m[0] == "/" or re.fullmatch(r"<br\s*/?>", m[0], re.I) else m[0]
    ), value, flags=re.I)
    parts = value.split("\n")
    if len(parts) > lines or any(not part.strip() or "\r" in part or "\t" in part for part in parts):
        raise ValueError(f"{name} 断行无效")
    if any(len(part) > width for part in parts):
        raise ValueError(f"{name} 单行超过版式容量")
    if any(re.search(r"(?i)(?:^|\b)(?:todo|tbd|xxx|placeholder)(?:$|\b)", part) or re.fullmatch(r"待定|示例|占位|待填写|具体内容|第[一二三四五六七八九十0-9]+段|(?:标题|内容)[一二三四五六七八九十0-9]+", part) for part in parts):
        raise ValueError(f"{name} 含占位文字")
    return value


def _array(value: object, name: str, lo: int, hi: int, *, width: int = 9) -> list[str]:
    if not isinstance(value, list) or not lo <= len(value) <= hi:
        raise ValueError(f"{name} 必须有 {lo}–{hi} 项")
    return [_plain(item, f"{name}[{i}]", width=width, lines=2) for i, item in enumerate(value)]


def _escape(value: str) -> str:
    return "<br>".join(html.escape(part, quote=True) for part in value.split("\n"))


def _source_check(fields: Mapping[str, object], quote: str) -> None:
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("source_quote 必须是非空原文")
    source = re.sub(r"\s+", "", quote)
    for key, value in fields.items():
        if key == "index_label" and isinstance(value, str) and re.fullmatch(r"\d{1,2}", value):
            continue
        for item in value if isinstance(value, list) else [value]:
            text = re.sub(r"\s+", "", item)
            matches = list(re.finditer(re.escape(text), source))
            if not matches:
                raise ValueError(f"{key} 文字不在 source_quote 中")
            qualifiers = ("才可能", "可能", "部分", "都", "不一定", "建议", "需要", "不", "才")
            if all(source[:m.start()].endswith(qualifiers) for m in matches):
                raise ValueError(f"{key} 应保留紧邻的原文限定词")


def render_template_html(
    template_name: str, fields: Mapping[str, object], seconds: int, *,
    theme: str = "obsidian", composition_id: str = "shot",
    source_quote: str | None = None, subtitle_scrim: bool | None = None,
) -> str:
    """Return one self-contained shot HTML document (GSAP is the sole script asset)."""
    if not isinstance(template_name, str) or template_name not in _REQUIRED:
        raise ValueError(f"未知模板：{template_name}")
    if not isinstance(fields, Mapping) or not _REQUIRED[template_name] <= set(fields) or not set(fields) <= _REQUIRED[template_name] | _OPTIONAL[template_name]:
        raise ValueError(f"{template_name} 字段必须满足 {sorted(_REQUIRED[template_name])}；可选 {sorted(_OPTIONAL[template_name])}")
    if type(seconds) is not int or not 3 <= seconds <= 30:
        raise ValueError("seconds 必须为 3–30 的整数")
    if theme == "dark-teal":
        theme = "obsidian"
    if not isinstance(theme, str) or theme not in _PALETTES:
        raise ValueError(f"未知主题：{theme}")
    if not isinstance(composition_id, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", composition_id):
        raise ValueError("composition_id 必须是安全的标识符")
    if subtitle_scrim is None:
        subtitle_scrim = theme == "porcelain"
    if type(subtitle_scrim) is not bool:
        raise ValueError("subtitle_scrim 必须为布尔值")

    checked = {}
    limits = {"items": (2 if template_name == "steps" else 1, 4),
              "points": (1, 2 if template_name == "negation" else 3),
              "left_items": (1, 3), "right_items": (1, 3)}
    for key, value in fields.items():
        if key in limits:
            checked[key] = _array(value, key, *limits[key])
        else:
            checked[key] = _plain(value, key, lines=2)
    if source_quote is not None:
        _source_check(checked, source_quote)

    def esc(key):
        return _escape(checked[key])
    rows = []
    foot = f'<div class="foot" data-item><span>{esc("foot")}</span></div>' if "foot" in checked else ""
    if template_name in ("checklist", "steps"):
        for i, value in enumerate(checked["items"]):
            icon = '<svg viewBox="0 0 40 32"><path pathLength="1" d="M3 16l11 12L37 3"/></svg>' if template_name == "checklist" else f"{i + 1:02d}"
            size = " prominent" if "\n" not in value and len(value) <= 7 else ""
            rows.append(f'<div class="row {template_name}" data-item><span class="row-icon">{icon}</span><span class="row-text{size}">{_escape(value)}</span></div>')
        sub = f'<div class="sub" data-item>{esc("sub")}</div>' if "sub" in checked else ""
        body = f'{sub}<div class="rows {template_name}-rows">{"".join(rows)}</div>{foot}'
        if template_name == "steps":
            row_gap = 6 if "\n" in checked.get("sub", "") else 18
            spine_height = (len(checked["items"]) - 1) * (134 + row_gap)
            spine_top = 67 + (118 if row_gap == 6 else 78) if sub else 67
            body = body.replace('<div class="rows steps-rows">', f'<div class="spine" style="top:{spine_top}px;height:{spine_height}px"></div><div class="rows steps-rows">')
    elif template_name == "compare":
        columns = []
        for side in ("left", "right"):
            longest = max(len(line) for value in [checked[side + "_label"], *checked[side + "_items"]]
                          for line in value.split("\n"))
            density = " compact" if longest > 6 else ""
            items = "".join(f'<div class="compare-row"><span>{_escape(v)}</span></div>' for v in checked[f"{side}_items"])
            columns.append(f'<div class="compare-col {side}{density}" data-item><div class="compare-label">{esc(side + "_label")}</div>{items}</div>')
        body = f'<div class="compare-grid">{"".join(columns)}</div>{foot}'
    elif template_name == "negation":
        points = "".join(f'<div class="point" data-item><span>{_escape(v)}</span></div>' for v in checked.get("points", []))
        body = f'<div class="wrong" data-item><span class="cross">✕</span><span>{esc("wrong")}</span><div class="strike"></div></div><div class="correction" data-item><span>{esc("right")}</span></div><div class="points">{points}</div>{foot}'
    else:
        points = "".join(f'<div class="point" data-item><span>{_escape(v)}</span></div>' for v in checked.get("points", []))
        body = f'<div class="points takeaway-points">{points}</div><div class="conclusion" data-item><span>{esc("conclusion")}</span></div>'

    bg1, bg2, ink, mute, accent, danger, card, edge, shadow = _PALETTES[theme]
    paper = theme in ("paper", "kraft")
    paper_css = ""
    grain = ""
    if paper:
        style_dir = Path(__file__).parent / "styles" / "视频包装效果-竖屏-纸感"
        paper_css = (style_dir / "theme.css").read_text(encoding="utf-8").split("/* ---------- 4.")[0]
        variant = json.loads((style_dir / "tokens.json").read_text(encoding="utf-8"))["variants"][theme]
        template = (style_dir / "template.html").read_text(encoding="utf-8-sig")
        grain = template[template.index('<svg id="grain"'):template.index('</svg>', template.index('<svg id="grain"')) + 6]
        grain = grain.replace("{{MOTTLE}}", str(variant["mottle"])).replace("{{TOOTH}}", str(variant["tooth"]))
        grain = grain.replace('id="grain"', 'id="grain" data-background')
    scrim = '<div class="subtitle-scrim" data-background></div>' if subtitle_scrim and theme != "obsidian" else ""
    texture = grain + '<div class="bg-glow" data-background></div>' if paper else '<div class="bg-grid" data-background></div><div class="bg-glow" data-background></div>'
    if theme == "obsidian":
        texture += '<div class="bg-vignette" data-background></div>'
    css = """
@font-face { font-family: "思源宋体"; src: url("assets/fonts/SourceHanSerifSC-Regular.otf"); font-weight: 400; }
@font-face { font-family: "思源宋体"; src: url("assets/fonts/SourceHanSerifSC-Bold.otf"); font-weight: 700; }
@font-face { font-family: "Source Han Serif SC"; src: url("assets/fonts/SourceHanSerifSC-Regular.otf"); font-weight: 400; }
@font-face { font-family: "Source Han Serif SC"; src: url("assets/fonts/SourceHanSerifSC-Bold.otf"); font-weight: 700; }
* { box-sizing: border-box; }
html, body { margin: 0; width: 1080px; height: 1920px; }
#stage {
  position: relative; width: 1080px; height: 1920px; overflow: hidden;
  --bg1: BG1; --bg2: BG2; --ink: INK; --mute: MUTE;
  --accent: ACCENT; --danger: DANGER; --card: CARD;
  --edge: EDGE; --shadow: SHADOW;
  letter-spacing: 2px; color: var(--ink); font-family: "思源宋体", "Source Han Serif SC", serif;
  background: radial-gradient(120% 70% at 50% 0%, var(--bg2), var(--bg1));
}
.bg-grid, .bg-vignette { position: absolute; inset: 0; pointer-events: none; }
.bg-grid {
  background-image: linear-gradient(to right, rgba(128,145,150,.032) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(128,145,150,.032) 1px, transparent 1px);
  background-size: 72px 72px;
  mask-image: radial-gradient(76% 62% at 50% 36%, black 20%, transparent 92%);
}
.theme-obsidian { background: radial-gradient(125% 75% at 50% -10%, #142230, #0b1017 48%, #07090D) !important; }
.bg-vignette { background: radial-gradient(85% 70% at 50% 42%, transparent 56%, rgba(3,5,8,.6) 100%);
}
.bg-glow {
  position: absolute; left: 150px; top: -120px; width: 760px; height: 760px;
  border-radius: 50%; pointer-events: none;
  background: radial-gradient(circle, rgba(56,189,248,.14), rgba(45,212,191,.06) 44%, transparent 72%);
}
.subtitle-scrim {
  position: absolute; left: 0; top: 1450px; width: 1080px; height: 470px;
  background: linear-gradient(transparent, rgba(20,14,8,.35)); pointer-events: none;
}
.kicker {
  position: absolute; left: 96px; top: 196px; width: 888px;
  display: flex; justify-content: space-between; align-items: center;
  font-size: 46px; color: var(--mute); line-height: 1.1;
}
.kicker-label:before {
  content: ""; display: inline-block; width: 14px; height: 14px;
  border-radius: 50%; background: var(--accent); margin-right: 8px;
}
.top-rule {
  position: absolute; left: 96px; top: 266px; width: 888px; height: 1px;
  background: linear-gradient(90deg, var(--accent), var(--edge) 58%, transparent);
  transform-origin: left center;
}
.title-mask { position: absolute; left: 96px; top: 306px; width: 888px; overflow: hidden; }
.title { font-size: 92px; font-weight: 700; line-height: 1.18; letter-spacing: 2px; }
.body { position: absolute; left: 96px; top: 560px; width: 888px; height: 846px; }
.sub { font-size: 56px; color: var(--mute); height: 78px; }
.rows { position: relative; display: flex; flex-direction: column; gap: 18px; }
.row {
  height: 134px; border: 1px solid var(--edge); border-radius: 28px;
  background: var(--card); box-shadow: 0 20px 44px var(--shadow), inset 0 1px 0 rgba(255,255,255,.16);
  display: flex; align-items: center; padding: 0 40px; gap: 32px;
}
.row-icon {
  width: 60px; height: 60px; flex: 0 0 60px;
  border: 2px solid var(--edge); border-radius: 16px;
  display: flex; align-items: center; justify-content: center;
  color: var(--accent); font-size: 46px;
}
.row-icon svg { width: 40px; height: 32px; }
.row-icon path {
  fill: none; stroke: var(--accent); stroke-width: 5; stroke-dasharray: 1;
  stroke-linecap: round; stroke-linejoin: round;
}
.row-text { line-height: 1.04; font-size: 62px; white-space: nowrap; }
.spine {
  position: absolute; left: 69px; top: 150px; width: 3px; height: 530px;
  background: var(--accent); transform-origin: top center;
}
.foot, .conclusion {
  position: absolute; left: 0; bottom: 0; width: 888px; min-height: 150px;
  border: 1px solid var(--edge); border-radius: 28px;
  background: var(--card); box-shadow: 0 20px 44px var(--shadow);
  display: flex; align-items: center; justify-content: center;
  padding: 16px 36px; text-align: center; color: var(--accent);
  font-size: 62px; font-weight: 700; line-height: 1.12;
}
.compare-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.compare-col {
  height: 640px; border: 1px solid var(--edge); border-radius: 28px;
  background: var(--card); padding: 32px 24px;
  display: flex; flex-direction: column; gap: 24px;
}
.compare-col.compact { padding-left: 1px; padding-right: 1px; }
.compare-col.compact .compare-row, .compare-col.compact .compare-label { font-size: 46px; }
.compare-col.right { border-color: var(--accent); }
.compare-label { font-size: 46px; color: var(--mute); min-height: 76px; }
.compare-col.right .compare-label { color: var(--accent); }
.compare-row {
  font-size: 56px; min-height: 110px; line-height: 1.2;
  display: flex; align-items: center; border-top: 1px solid var(--edge); white-space: nowrap;
}
.wrong, .correction {
  position: relative; min-height: 150px; padding: 24px 36px;
  border-radius: 28px; border: 1px solid var(--edge);
  display: flex; align-items: center; gap: 24px;
  font-size: 62px; line-height: 1.12; background: var(--card);
}
.wrong { color: var(--danger); }
.cross { border: 2px solid currentColor; border-radius: 50%; width: 76px; height: 76px;
  flex: none; display: grid; place-items: center; font-size: 46px; }
.steps .row-icon { border-radius: 50%; }
.checklist-rows .row:last-child { border-color: color-mix(in srgb, var(--accent) 42%, var(--edge)); }
.row-text { font-weight: 700; }
.title-mask, .kicker, .body, .top-rule { z-index: 4; }
.short-title { font-size: 104px; }
.prominent { font-size: 76px; }
.long-kicker .top-rule { top: 304px; }
.long-kicker .title-mask { top: 326px; }
.long-sub .sub { height: 118px; line-height: 1.04; }
.long-sub .rows { gap: 6px; }
.row, .foot, .conclusion, .correction, .compare-col, .wrong {
  background-image: linear-gradient(180deg, rgba(255,255,255,.065), transparent);
}
.foot, .conclusion, .correction, .compare-col.right {
  box-shadow: inset 0 1px 0 rgba(255,255,255,.25), 0 20px 44px var(--shadow);
  border-color: color-mix(in srgb, var(--accent) 50%, transparent);
  background-image: linear-gradient(135deg, color-mix(in srgb, var(--accent) 14%, transparent), transparent);
}
.strike {
  position: absolute; left: 110px; right: 30px; top: 50%; height: 3px;
  background: var(--danger); transform-origin: left center;
}
.correction { margin-top: 28px; border-color: var(--accent); color: var(--accent); }
.layout-negation .wrong, .layout-negation .correction { min-height: 126px; padding: 12px 32px; }
.layout-negation .correction, .layout-negation .points { margin-top: 14px; }
.layout-negation .point { padding-block: 4px; }
.points { display: flex; flex-direction: column; gap: 18px; margin-top: 28px; }
.point {
  min-height: 94px; line-height: 1.1; padding: 10px 28px; border-left: 4px solid var(--accent);
  font-size: 56px; display: flex; align-items: center;
}
.takeaway-points { margin-top: 20px; }
.conclusion { bottom: 0; }
"""
    for token, value in {
        "BG1": bg1, "BG2": bg2, "INK": ink, "MUTE": mute,
        "ACCENT": accent, "DANGER": danger, "CARD": card,
        "EDGE": edge, "SHADOW": shadow,
    }.items():
        css = css.replace(token, value)
    if paper:
        # The pack's canvas, fibre and vignette layers are shared. Keep its
        # legacy typography out of these v2 layouts.
        css += "\n" + paper_css.replace('"Noto Serif SC"', '"思源宋体"')

    script = """
const stage = document.getElementById('stage');
const duration = Number(stage.dataset.duration);
const tl = gsap.timeline({ paused: true, defaults: { ease: 'expo.out' } });
window.__timelines = { COMPOSITION: tl };
if (document.querySelector('.kicker'))
  tl.from('.kicker', { opacity: 0, y: 18, duration: .48 }, 0);
tl.from('.top-rule', { scaleX: 0, duration: .55 }, .08)
  .from('.title', { yPercent: 112, opacity: 0, duration: .72 }, .14);
const rows = [...document.querySelectorAll('.body [data-item]')];
const step = Math.max(.42, Math.min(.85, (duration - 2.5) / Math.max(1, rows.length - 1)));
rows.forEach((el, i) => {
  const at = Math.min(duration - 1.75, .85 + i * step);
  tl.from(el, { opacity: 0, y: 36, scale: .965, duration: .65 }, at);
});
document.querySelectorAll('.row-icon path').forEach((el, i) => {
  tl.fromTo(el, { strokeDashoffset: 1 },
    { strokeDashoffset: 0, duration: .38, ease: 'power2.inOut' },
    Math.min(duration - 1.4, 1.05 + rows.indexOf(el.closest("[data-item]")) * step));
});
if (document.querySelector('.spine')) tl.from('.spine', { scaleY: 0, duration: .7 }, .85);
if (document.querySelector('.strike')) tl.from('.strike', { scaleX: 0, duration: .5 }, 1.15);
if (document.querySelector('.bg-glow'))
  tl.to('.bg-glow', { x: 26, y: 18, scale: 1.06, duration, ease: 'none' }, 0);
tl.to({}, { duration: .01 }, duration - .01);
""".replace("COMPOSITION", json.dumps(composition_id))

    title_style = " short-title" if len(checked["title"]) <= 6 and "\n" not in checked["title"] else ""
    modifiers = []
    if any("\n" in checked.get(key, "") for key in ("kicker", "index_label")):
        modifiers.append("long-kicker")
    if "\n" in checked.get("sub", ""):
        modifiers.append("long-sub")
    labels = []
    if "kicker" in checked:
        labels.append(f'<span class="kicker-label">{esc("kicker")}</span>')
    if "index_label" in checked:
        labels.append(f'<span>{esc("index_label")}</span>')
    kicker = f'<div class="kicker" data-item>{"".join(labels)}</div>' if labels else ""
    return f'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{html.escape(checked["title"].replace(chr(10), " "))}</title>
<script src="assets/gsap.min.js"></script>
<style>{css}</style>
</head>
<body>
<div id="stage" class="theme-{theme} layout-{template_name} {" ".join(modifiers)}" data-composition-id="{composition_id}"
     data-start="0" data-duration="{seconds}" data-width="1080"
     data-height="1920" data-fps="30">
{texture}{scrim}
{kicker}
<div class="top-rule"></div>
<div class="title-mask"><div class="title{title_style}" data-item>{esc("title")}</div></div>
<div class="body">{body}</div>
</div>
<script>{script}</script>
</body>
</html>'''
