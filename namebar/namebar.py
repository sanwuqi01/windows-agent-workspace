"""Validate doctor metadata and render configurable, transparent Pillow cards."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import sys
import unicodedata

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageFont, ImageOps

from paths import assert_input_file, assert_no_symlink_path, publish_external_file
from png import validate_png

MODULE_DIR = Path(__file__).resolve().parent
TOKENS = json.loads((MODULE_DIR / "tokens.json").read_text(encoding="utf-8"))
CANVAS = tuple(TOKENS["canvas"])
DEFAULT_PRESET = TOKENS["default_preset"]
PLACEHOLDERS = ("未登记", "待补充", "未知", "待确认", "待定", "tbd", "n/a", "示例", "测试医生")
DIVIDER = "｜"


@dataclass(frozen=True)
class Spec:
    name: str
    org: str
    title: str
    preset: str
    order: str

    @property
    def detail_parts(self) -> tuple[str, str]:
        return (self.org, self.title) if self.order == "org_first" else (self.title, self.org)


def validate_spec(value: dict) -> Spec:
    if not isinstance(value, dict):
        raise ValueError("人名条 spec 必须是 JSON 对象")

    def field(key: str, minimum: int, maximum: int) -> str:
        text = value.get(key)
        if not isinstance(text, str):
            raise ValueError(f"{key} 必须填写已核对的文本")
        if any(unicodedata.category(c)[0] in "CZ" and c not in " \u3000" for c in text):
            raise ValueError(f"{key} 禁止控制字符或不可见字符")
        text = text.strip(" \u3000")
        if "\u3000" in text or not any(c.isalnum() for c in text):
            raise ValueError(f"{key} 必须填写有效文本")
        length = len(text.replace(" ", "")) if key == "name" else len(text)
        if not minimum <= length <= maximum or len(text) > maximum:
            raise ValueError(f"{key} 必须为 {minimum}–{maximum} 个字符")
        normalized = unicodedata.normalize("NFKC", text).casefold().replace(" ", "")
        if any(word in normalized for word in PLACEHOLDERS):
            raise ValueError(f"{key} 包含占位词，请核对来源后填写：{text}")
        return text

    name, org, title = field("name", 2, 4), field("org", 1, 12), field("title", 1, 12)
    order = value.get("order", "org_first")
    if order not in ("org_first", "title_first"):
        raise ValueError("order 仅支持 org_first 或 title_first")
    preset = value.get("preset", DEFAULT_PRESET)
    if not isinstance(preset, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", preset):
        raise ValueError("preset 必须是有效的风格 ID")
    return Spec(name, org, title, preset, order)


def _integer(value, field: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{field} 必须为 {minimum}–{maximum} 间的整数")
    return value


def _object(value, field: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{field} 必须是对象")
    return value


def _coordinates(value, field: str, count: int) -> tuple[int, ...]:
    if not isinstance(value, list) or len(value) != count:
        raise ValueError(f"{field} 必须有 {count} 个整数")
    return tuple(_integer(n, field, 0, max(CANVAS)) for n in value)


def _inside(inner, outer) -> bool:
    x, y, w, h = inner
    left, top, width, height = outer
    return (w > 0 and h > 0 and x >= left and y >= top
            and x + w <= left + width and y + h <= top + height)


def _overlaps(first, second) -> bool:
    x, y, w, h = first
    left, top, width, height = second
    return x < left + width and left < x + w and y < top + height and top < y + h


def _card_bounds(card: dict) -> tuple[int, int, int, int]:
    """Reserve the same shadow margin for safety checks and rendering."""
    x, y, w, h = card["box"]
    blur = card.get("shadow", 0)
    pad = 3 * blur
    return x - pad, y - pad, w + 2 * pad, h + 2 * pad + blur // 2


def _color(value) -> str:
    if isinstance(value, str):
        color = TOKENS["palette"].get(value, value)
        if re.fullmatch(r"#[a-fA-F0-9]{6}", color):
            return color
    raise ValueError(f"无效色板名称或 #RRGGBB 颜色：{value!r}")


def _tint(base: str, accent: str, percent: int) -> str:
    """Derive secondary shades from the active theme, including dark cards."""
    channels = zip(ImageColor.getrgb(base), ImageColor.getrgb(accent))
    return "#" + "".join(f"{round(a + (b - a) * percent / 100):02x}" for a, b in channels)


def _style(path: Path) -> dict:
    assert_input_file(path)
    value = _object(json.loads(path.read_text(encoding="utf-8")), "风格")
    try:
        return _validate_style(value)
    except (KeyError, ValueError) as exc:
        raise ValueError(f"风格 {path.name} 无效：{exc}") from exc


def _validate_style(style: dict) -> dict:
    _integer(style["schema_version"], "schema_version", 1, 1)
    if not isinstance(style["id"], str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", style["id"]):
        raise ValueError("id 必须由小写字母、数字、横线或下划线组成，并以字母开头")
    if not isinstance(style["label"], str) or not style["label"].strip():
        raise ValueError("label 必须为非空字符串")
    layout = style["layout"]
    if layout not in ("vertical", "horizontal"):
        raise ValueError("layout 仅支持 vertical 或 horizontal")

    card = _object(style["card"], "card")
    card["box"] = _coordinates(card["box"], "card.box", 4)
    x, y, w, h = card["box"]
    _integer(card["radius"], "card.radius", 0, min(w, h) // 2)
    _integer(card["border_width"], "card.border_width", 0, min(w, h) // 2)
    card["fill"] = _color(card["fill"])
    _integer(card.get("tint", 0), "card.tint", 0, 100)
    _integer(card.get("opacity", 255), "card.opacity", 1, 255)
    _integer(card.get("shadow", 0), "card.shadow", 0, 24)
    if "feather" in card:
        fx, fy = _coordinates(card["feather"], "card.feather", 2)
        if not (0 < fx <= w and 0 < fy <= h // 2) or x != 0:
            raise ValueError("羽化底须贴左边，水平和垂直渐隐距离须在卡片内")
        if card.get("shadow") or card["border_width"] or "split" in style:
            raise ValueError("羽化底不支持卡片阴影、描边或分块")
    if card["border_width"]:
        card["border"] = _color(card["border"])
        _integer(card.get("border_inset", 0), "card.border_inset", 0, min(w, h) // 2 - card["border_width"])
    logo = _object(style["logo"], "logo")
    if type(logo.get("rings", True)) is not bool:
        raise ValueError("logo.rings 必须为布尔值")
    cx, cy = _coordinates(logo["center"], "logo.center", 2)
    diameter = _integer(logo["diameter"], "logo.diameter", 2 * sum(TOKENS["logo_rings"]) + 1, min(CANVAS))
    logo["box"] = (cx - diameter // 2, cy - diameter // 2, diameter, diameter)
    if "feather" in card and not _inside(logo["box"], card["box"]):
        raise ValueError("羽化底样式的 logo 须在底图内")
    left, top, right, bottom = TOKENS["face_box"]
    for box in (_card_bounds(card), logo["box"]):
        if not _inside(box, (0, 0, CANVAS[0], TOKENS["subtitle_y"])):
            raise ValueError("卡片及 logo 必须在画布内且在字幕禁区上方")
        if _overlaps(box, (left, top, right - left, bottom - top)):
            raise ValueError("卡片或 logo 侵入人脸保护区")

    accent = _object(style["accent"], "accent")
    accent["color"] = _color(accent["color"])
    details = _object(style["details"], "details")
    _integer(details.get("columns", 1), "details.columns", 1, 2 if layout == "vertical" else 1)
    if "second_box" in details and layout != "horizontal":
        raise ValueError("details.second_box 仅支持横排")
    if "leader" in details and (type(details["leader"]) is not bool or "second_box" not in details):
        raise ValueError("details.leader 仅可在横排分行时设为布尔值")
    if details.get("divider", DIVIDER) not in (DIVIDER, "·"):
        raise ValueError("details.divider 须为 ｜ 或 ·")
    if "title_tint" in details:
        if details.get("columns") != 2 and "second_box" not in details:
            raise ValueError("details.title_tint 仅支持分开排版的机构和职务")
        _integer(details["title_tint"], "details.title_tint", 0, 100)
    boxes = []
    for key in ("name", "details", "accent"):
        section = _object(style[key], key)
        box = section["box"] = _coordinates(section["box"], f"{key}.box", 4)
        bottom_margin = 32 if layout == "vertical" and key == "details" else 0
        if "second_box" in section:
            if key == "name":
                raise ValueError("姓名不支持 second_box")
            section["second_box"] = _coordinates(section["second_box"], f"{key}.second_box", 4)
        for rect in (box, section.get("second_box")):
            if rect is None:
                continue
            if not _inside(rect, (x, y, w, h - bottom_margin)):
                raise ValueError(f"{key}.box 超出卡片文字安全区")
            boxes.append(rect)
        if key == "accent":
            if "tip_height" in section:
                _integer(section["tip_height"], "accent.tip_height", 1, box[3])
            continue
        _integer(section["size"], f"{key}.size", 24, min(CANVAS))
        _integer(section["min_size"], f"{key}.min_size", 24, section["size"])
        section["color"] = _color(section["color"])
        if key == "name" and section.get("font", "heavy") not in ("heavy", "serif"):
            raise ValueError("name.font 仅支持 heavy 或 serif")
        if section.get("align", "left") not in ("left", "center"):
            raise ValueError(f"{key}.align 仅支持 left 或 center")
        if layout == "vertical":
            _integer(section["tracking"], f"{key}.tracking", 0, min(w, h))
            _integer(section.get("min_tracking", 0), f"{key}.min_tracking", 0, section["tracking"])
            if key == "name":
                _integer(section["four_char_size"], "name.four_char_size", section["min_size"], section["size"])
    for i, box in enumerate(boxes):
        if any(_overlaps(box, other) for other in [logo["box"], *boxes[:i]]):
            raise ValueError("姓名、机构职务、logo 与强调线各自的区域不得重叠")

    backgrounds = [(card["box"], card["fill"])]
    if "split" in style:
        split = _object(style["split"], "split")
        _integer(split["width"], "split.width", 1, w - 1)
        _integer(split["rule_width"], "split.rule_width", 1, w - split["width"])
        split["fill"] = _color(split["fill"])
        split["rule_color"] = _color(split["rule_color"])
        rule_x = x + split["width"]
        right_x = rule_x + split["rule_width"]
        inset = _integer(split.get("inset_y", 0), "split.inset_y", 0, (h - 1) // 2)
        if inset:
            for rect in boxes:
                if rect[0] + rect[2] > right_x and not _inside(rect, (x, y + inset, w, h - 2 * inset)):
                    raise ValueError("分块右侧内容超出缩进范围")
        backgrounds = [((x, y, split["width"], h), split["fill"]),
                       ((rule_x, y, split["rule_width"], h), split["rule_color"])]
        if right_x < x + w:
            backgrounds.append(((right_x, y, x + w - right_x, h), card["fill"]))
    if card.get("tint"):
        backgrounds.append((card["box"], _tint(card["fill"], accent["color"], card["tint"])))
    for key in ("name", "details"):
        section = style[key]
        colors = {section["color"].casefold()}
        if key == "details" and section.get("title_tint"):
            colors.add(_tint(section["color"], accent["color"], section["title_tint"]))
        regions = [section["box"]]
        if "second_box" in section:
            regions.append(section["second_box"])
        if any(color.casefold() in colors and _overlaps(region, box)
               for box, color in backgrounds for region in regions):
            raise ValueError(f"{key}.color 不得与文字区域的卡片背景同色")
    return style


def load_styles() -> dict[str, dict]:
    styles = {}
    for path in sorted((MODULE_DIR / "styles").glob("*.json")):
        style = _style(path)
        if style["id"] in styles:
            raise ValueError(f"重复的风格 ID：{style['id']}")
        styles[style["id"]] = style
    return styles


def select_style(preset: str, style_file: Path | None = None) -> dict:
    if style_file is not None:
        return _style(style_file)
    styles = load_styles()
    if preset not in styles:
        raise ValueError(f"未知风格 {preset}，请运行 list-styles")
    return styles[preset]


def resolve_font(weight: str, explicit: Path | None = None) -> Path:
    fonts = TOKENS["fonts"]
    directories = fonts["windows_dirs"] if os.name == "nt" else fonts["macos_dirs"] if sys.platform == "darwin" else []
    candidates = [Path(folder).expanduser() / filename for folder in directories for filename in fonts[weight]]
    if explicit is not None:
        candidates = [explicit.expanduser()]
        assert_no_symlink_path(candidates[0])
    for path in candidates:
        if path.is_file():
            assert_input_file(path)
            return path
    if weight == "serif" and explicit is None:
        return resolve_font("heavy")
    searched = "、".join(map(str, candidates))
    flag = "heavy" if weight == "serif" else weight
    raise ValueError(f"找不到 {weight} 字体，请用 --font-{flag} 指定字体文件。已查找：{searched or '无平台候选'}")


def validate_glyphs(path: Path, text: str) -> None:
    font = ImageFont.truetype(str(path), 64)
    missing = font.getmask("\U0010ffff", mode="L")
    notdef = (missing.size, bytes(missing))
    absent = []
    for char in dict.fromkeys(text.replace(" ", "")):
        mask = font.getmask(char, mode="L")
        if mask.getbbox() is None or (mask.size, bytes(mask)) == notdef:
            absent.append(f"{char} (U+{ord(char):04X})")
    if absent:
        raise ValueError(f"字体 {path.name} 缺少字形：{'、'.join(absent)}")


@dataclass(frozen=True)
class TextLayout:
    size: int
    font: ImageFont.FreeTypeFont
    runs: list[tuple[str | None, int, int, str]]


def _vertical_runs(columns, font, section, factor):
    x, y, w, h = (n * factor for n in section["box"])
    width = w // len(columns)
    runs = []
    for index, (chars, color) in enumerate(columns):
        bounds = [font.getbbox(c, anchor="lt") if c else (0, 0, 0, 0) for c in chars]
        if any(right - left > width for left, _, right, _ in bounds):
            return None
        heights = [max(font.size, bottom - top) for _, top, _, bottom in bounds]
        space = h - sum(heights)
        gaps = len(chars) - 1
        # Compress tracking before reducing the shared font size of both columns.
        minimum = section.get("min_tracking", section["tracking"]) * factor
        if space < gaps * minimum:
            return None
        gap = min(section["tracking"] * factor, space // max(1, gaps))
        row = y + (space - gaps * gap) // 2
        cx = x + (2 * index + 1) * width // 2
        for char, (left, top, right, bottom), height in zip(chars, bounds, heights):
            runs.append((char, cx - (left + right) // 2, row + height // 2 - (top + bottom) // 2, color))
            row += height + gap
    return runs


def _horizontal_runs(lines, font, section, factor):
    runs = []
    for i, (text, color) in enumerate(lines):
        x, y, w, h = (n * factor for n in section["second_box" if i else "box"])
        left, top, right, bottom = font.getbbox(text, anchor="lt")
        if right - left > w or bottom - top > h:
            return None
        if section.get("align") == "center":
            x += (w - right + left) // 2
        runs.append((text, x - left, y + (h - top - bottom) // 2, color))
    return runs


def _fit_text(lines, section: dict, font_path: Path, factor: int, *,
              vertical: bool, label: str, four_chars: bool = False) -> TextLayout:
    size = section["four_char_size"] if vertical and four_chars else section["size"]
    minimum = section["min_size"]
    layout = _vertical_runs if vertical else _horizontal_runs
    for px in range(size, minimum - 1, -1):
        if (size - px) % 2 and px != minimum:
            continue
        font = ImageFont.truetype(str(font_path), px * factor)
        if section.get("font") == "serif" and font_path.name.casefold() == "sourcehanserifsc-vf.otf":
            font.set_variation_by_axes([700])
        runs = layout(lines, font, section, factor)
        if runs is not None:
            return TextLayout(px, font, runs)
    raise ValueError(f"{label}溢出，字号降至 {minimum}px 仍放不下，请核对并缩短文案")


def prepare_layout(spec: Spec, style: dict, heavy: Path, regular: Path,
                   factor: int = 2) -> tuple[TextLayout, TextLayout]:
    first, second = spec.detail_parts
    vertical = style["layout"] == "vertical"
    info = style["details"]
    name = [(spec.name, style["name"]["color"])]
    glyphs = first + second
    if info.get("columns") == 2 or "second_box" in info:
        title_color = _tint(info["color"], style["accent"]["color"], info.get("title_tint", 0))
        details = [(spec.org, info["color"]), (spec.title, title_color)]
        if spec.order == "title_first":
            details.reverse()
    elif vertical:
        details = [([*first, None, *second], info["color"])]
    else:
        glyphs = f"{first} {info.get('divider', DIVIDER)} {second}"
        details = [(glyphs, info["color"])]
    validate_glyphs(heavy, spec.name)
    validate_glyphs(regular, glyphs)
    return (
        _fit_text(name, style["name"], heavy, factor, vertical=vertical, label="姓名",
                  four_chars=len(spec.name.replace(" ", "")) == 4),
        _fit_text(details, style["details"], regular, factor, vertical=vertical, label="机构职务"),
    )


def _edges(box):
    x, y, w, h = box
    return x, y, x + w - 1, y + h - 1


def _feathered_backdrop(foreground, card, factor):
    """A soft left-edge scrim and two soft shadows keep white type legible on a lab coat."""
    width, height = foreground.size
    fx, fy = (n * factor for n in card["feather"])

    def fade(distance, span):
        return round(127.5 * (1 - math.cos(math.pi * min(1, distance / span))))

    horizontal = Image.new("L", (width, 1))
    vertical = Image.new("L", (1, height))
    horizontal.putdata([fade(width - 1 - i, fx) for i in range(width)])
    vertical.putdata([fade(min(i, height - 1 - i), fy) for i in range(height)])
    mask = ImageChops.multiply(horizontal.resize(foreground.size), vertical.resize(foreground.size))
    base = Image.new("RGBA", foreground.size, card["fill"])
    base.putalpha(mask.point(lambda a: a * card.get("opacity", 255) / 255))
    alpha = foreground.getchannel("A")
    for radius, opacity, offset in ((13, 0.80, 5), (3, 0.73, 2)):
        shadow = Image.new("RGBA", foreground.size, card["fill"])
        shadow.putalpha(alpha.filter(ImageFilter.GaussianBlur(radius * factor)).point(lambda a: a * opacity))
        base.alpha_composite(shadow, (0, offset * factor))
    base.alpha_composite(foreground)
    return base


def _draw_card(tile, frame, radius, card, accent_color, factor):
    x, y, right, bottom = frame
    size = right - x + 1, bottom - y + 1
    blur = card.get("shadow", 0)
    if blur:
        shadow = Image.new("L", tile.size)
        offset = (blur // 2) * factor
        ImageDraw.Draw(shadow).rounded_rectangle((x, y + offset, right, bottom + offset), radius, fill=52)
        tile.paste("#06212E", (0, 0, *tile.size))
        tile.putalpha(shadow.filter(ImageFilter.GaussianBlur(blur * factor)))
    if card.get("tint"):
        ramp = Image.linear_gradient("L").resize((1, size[1]))
        end = _tint(card["fill"], accent_color, card["tint"])
        panel = ImageOps.colorize(ramp, card["fill"], end).resize(size)
    else:
        panel = Image.new("RGBA", size, card["fill"])
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius, fill=card.get("opacity", 255))
    panel.putalpha(mask)
    tile.alpha_composite(panel, (x, y))


def render_image(spec: Spec, style: dict, heavy: Path, regular: Path, *, scale: int = 1) -> Image.Image:
    factor = scale * 2
    name, details = prepare_layout(spec, style, heavy, regular, factor)
    card, logo = style["card"], style["logo"]
    x, y, w, h = card["box"]
    lx, ly, lw, lh = logo["box"]
    bx, by, bw, bh = _card_bounds(card)
    left, top = min(bx, lx), min(by, ly)
    width, height = max(bx + bw, lx + lw) - left, max(by + bh, ly + lh) - top

    def local(box):
        bx, by, bw, bh = box
        return (bx - left) * factor, (by - top) * factor, bw * factor, bh * factor

    tile = Image.new("RGBA", (width * factor, height * factor))
    draw = ImageDraw.Draw(tile)
    frame = _edges(local(card["box"]))
    radius = card["radius"] * factor
    accent = style["accent"]
    inset_y = style.get("split", {}).get("inset_y", 0) * factor
    if "feather" not in card:
        panel_frame = (frame[0], frame[1] + inset_y, frame[2], frame[3] - inset_y)
        _draw_card(tile, panel_frame, radius, card, accent["color"], factor)
    if "split" in style:
        split = style["split"]
        split_mask = Image.new("L", tile.size)
        mask_frame = frame
        if inset_y:
            mask_frame = _edges(local((x, y, split["width"] + split["rule_width"], h)))
        ImageDraw.Draw(split_mask).rounded_rectangle(mask_frame, radius, fill=255)
        overlay = Image.new("RGBA", tile.size)
        panel = ImageDraw.Draw(overlay)
        panel.rectangle(_edges(local((x, y, split["width"], h))), fill=split["fill"])
        panel.rectangle(_edges(local((x + split["width"], y, split["rule_width"], h))), fill=split["rule_color"])
        overlay.putalpha(Image.composite(overlay.getchannel("A"), Image.new("L", tile.size), split_mask))
        tile.alpha_composite(overlay)
    if card["border_width"]:
        inset = card.get("border_inset", 0) * factor
        border = (frame[0] + inset, frame[1] + inset, frame[2] - inset, frame[3] - inset)
        draw.rounded_rectangle(border, max(0, radius - inset), outline=card["border"], width=card["border_width"] * factor)

    bar = local(accent["box"])
    if "tip_height" in accent:
        ax, ay, aw, ah = bar
        rule = (ax + aw // 4, ay, aw - 2 * (aw // 4), ah)
        draw.rounded_rectangle(_edges(rule), aw // 4, fill=_tint(card["fill"], accent["color"], 40))
        bar = (ax, ay, aw, accent["tip_height"] * factor)
    draw.rounded_rectangle(_edges(bar), min(bar[2:]) // 2, fill=accent["color"])
    if "second_box" in accent:
        bar = local(accent["second_box"])
        draw.rounded_rectangle(_edges(bar), min(bar[2:]) // 2, fill=accent["color"])
    if style["details"].get("leader"):
        # Fill only the space left after the first line, even for long institution names.
        text, tx, _, _ = details.runs[0]
        ax, ay, aw, ah = local(style["details"]["box"])
        start = tx - left * factor + details.font.getbbox(text, anchor="lt")[2] + 24 * factor
        if ax + aw - start >= 32 * factor:
            draw.line((start, ay + ah // 2, ax + aw - 1, ay + ah // 2), fill=accent["color"], width=2 * factor)

    for layout in (name, details):
        for char, cx, cy, color in layout.runs:
            tx, ty = cx - left * factor, cy - top * factor
            if char is None:
                half_height = layout.size * factor // 3
                stroke = max(2, layout.size // 12) * factor
                draw.rounded_rectangle(_edges((tx - stroke // 2, ty - half_height, stroke, 2 * half_height)),
                                       stroke // 2, fill=color)
            else:
                stroke = factor // 2 if "feather" in card and layout is details else 0
                draw.text((tx, ty), char, font=layout.font, fill=color, anchor="lt", stroke_width=stroke)

    dx, dy, diameter, _ = local(logo["box"])
    inset = 0
    if logo.get("rings", True):
        outer, inner = (ring * factor for ring in TOKENS["logo_rings"])
        draw.ellipse(_edges((dx, dy, diameter, diameter)), fill=TOKENS["palette"]["white"])
        blue_diameter = diameter - 2 * outer
        draw.ellipse(_edges((dx + outer, dy + outer, blue_diameter, blue_diameter)), fill=TOKENS["palette"]["bright"])
        inset = outer + inner
    size = diameter - 2 * inset
    logo_path = MODULE_DIR / "assets" / "logo.png"
    assert_input_file(logo_path)
    with Image.open(logo_path, formats=["PNG"]) as source:
        mark = ImageOps.fit(source.convert("RGBA"), (size, size), method=Image.Resampling.LANCZOS)
    face = Image.new("RGBA", mark.size, TOKENS["palette"]["white"])
    face.alpha_composite(mark)
    mask = Image.new("L", face.size)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    face.putalpha(mask)
    tile.alpha_composite(face, (dx + inset, dy + inset))

    if "feather" in card:
        tile = _feathered_backdrop(tile, card, factor)
    card_image = tile.resize((width * scale, height * scale), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", tuple(n * scale for n in CANVAS))
    canvas.paste(card_image, (left * scale, top * scale))
    return canvas


def write_render(image: Image.Image, target: Path, *, crop: bool = False) -> None:
    if target.suffix.lower() != ".png":
        raise ValueError("render 的输出扩展名必须是 .png")
    if crop:
        image = image.crop(image.getchannel("A").getbbox())

    def write(staged: Path) -> None:
        image.save(staged, format="PNG", compress_level=1)
        validate_png(staged)

    publish_external_file(target, write)


def write_preview(image: Image.Image, background: Path, target: Path) -> None:
    suffix = target.suffix.lower()
    if suffix not in (".png", ".jpg", ".jpeg"):
        raise ValueError("preview 的输出扩展名必须是 .png、.jpg 或 .jpeg")
    assert_input_file(background)
    with Image.open(background) as source:
        canvas = ImageOps.fit(ImageOps.exif_transpose(source).convert("RGBA"), image.size, method=Image.Resampling.LANCZOS)
    canvas.alpha_composite(image)

    def write(staged: Path) -> None:
        if suffix == ".png":
            canvas.save(staged, format="PNG", compress_level=1)
            validate_png(staged)
        else:
            matte = Image.new("RGBA", canvas.size, "#FFFFFF")
            matte.alpha_composite(canvas)
            matte.convert("RGB").save(staged, format="JPEG", quality=92)
            with Image.open(staged, formats=["JPEG"]) as result:
                result.load()

    publish_external_file(target, write)
