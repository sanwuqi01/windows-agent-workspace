"""Validate doctor metadata and render configurable, transparent Pillow cards."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
import unicodedata

from PIL import Image, ImageDraw, ImageFont, ImageOps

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


def _color(value) -> str:
    if isinstance(value, str):
        color = TOKENS["palette"].get(value, value)
        if re.fullmatch(r"#[a-fA-F0-9]{6}", color):
            return color
    raise ValueError(f"无效色板名称或 #RRGGBB 颜色：{value!r}")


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
    if card["border_width"]:
        card["border"] = _color(card["border"])
    logo = _object(style["logo"], "logo")
    cx, cy = _coordinates(logo["center"], "logo.center", 2)
    diameter = _integer(logo["diameter"], "logo.diameter", 2 * sum(TOKENS["logo_rings"]) + 1, min(CANVAS))
    logo["box"] = (cx - diameter // 2, cy - diameter // 2, diameter, diameter)
    left, top, right, bottom = TOKENS["face_box"]
    for box in (card["box"], logo["box"]):
        if not _inside(box, (0, 0, CANVAS[0], TOKENS["subtitle_y"])):
            raise ValueError("卡片及 logo 必须在画布内且在字幕禁区上方")
        if _overlaps(box, (left, top, right - left, bottom - top)):
            raise ValueError("卡片或 logo 侵入人脸保护区")

    accent = _object(style["accent"], "accent")
    accent["color"] = _color(accent["color"])
    for key in ("name", "details", "accent"):
        section = _object(style[key], key)
        box = section["box"] = _coordinates(section["box"], f"{key}.box", 4)
        bottom_margin = 32 if layout == "vertical" and key == "details" else 0
        if not _inside(box, (x, y, w, h - bottom_margin)):
            raise ValueError(f"{key}.box 超出卡片文字安全区")
        if key == "accent":
            continue
        _integer(section["size"], f"{key}.size", 24, min(CANVAS))
        _integer(section["min_size"], f"{key}.min_size", 24, section["size"])
        section["color"] = _color(section["color"])
        if layout == "vertical":
            _integer(section["tracking"], f"{key}.tracking", 0, min(w, h))
            if key == "name":
                _integer(section["four_char_size"], "name.four_char_size", section["min_size"], section["size"])
    boxes = [style[key]["box"] for key in ("name", "details", "accent")]
    for i, box in enumerate(boxes):
        if any(_overlaps(box, other) for other in [logo["box"], *boxes[:i]]):
            raise ValueError("姓名、机构职务、logo 与强调线各自的区域不得重叠")

    backgrounds = [(card["box"], card["fill"])]
    if "split" in style:
        if layout != "horizontal":
            raise ValueError("split 仅支持横条")
        split = _object(style["split"], "split")
        _integer(split["width"], "split.width", 1, w - 1)
        _integer(split["rule_width"], "split.rule_width", 1, w - split["width"])
        split["fill"] = _color(split["fill"])
        split["rule_color"] = _color(split["rule_color"])
        rule_x = x + split["width"]
        right_x = rule_x + split["rule_width"]
        backgrounds = [((x, y, split["width"], h), split["fill"]),
                       ((rule_x, y, split["rule_width"], h), split["rule_color"])]
        if right_x < x + w:
            backgrounds.append(((right_x, y, x + w - right_x, h), card["fill"]))
    for key in ("name", "details"):
        section = style[key]
        if any(section["color"].casefold() == color.casefold() and _overlaps(section["box"], box)
               for box, color in backgrounds):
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
    searched = "、".join(map(str, candidates))
    raise ValueError(f"找不到 {weight} 字体，请用 --font-{weight} 指定思源黑体文件。已查找：{searched or '无平台候选'}")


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
    runs: list[tuple[str | None, int, int]]


def _center_text(text, bounds, cx, cy):
    left, top, right, bottom = bounds
    return text, cx - (left + right) // 2, cy - (top + bottom) // 2


def _fit_text(text, section: dict, font_path: Path, factor: int, *,
              vertical: bool, label: str, four_chars: bool = False) -> TextLayout:
    x, y, w, h = (n * factor for n in section["box"])
    size = section["four_char_size"] if vertical and four_chars else section["size"]
    minimum = section["min_size"]
    for px in range(size, minimum - 1, -1):
        if (size - px) % 2 and px != minimum:
            continue
        font = ImageFont.truetype(str(font_path), px * factor)
        if not vertical:
            left, top, right, bottom = font.getbbox(text, anchor="lt")
            if right - left <= w and bottom - top <= h:
                return TextLayout(px, font, [(text, x - left, y + (h - top - bottom) // 2)])
            continue
        bounds = [font.getbbox(char, anchor="lt") if char else (0, 0, 0, 0) for char in text]
        if any(right - left > w for left, _, right, _ in bounds):
            continue
        heights = [max(px * factor, rect[3] - rect[1]) for rect in bounds]
        gap = section["tracking"] * factor
        used = sum(heights) + gap * (len(heights) - 1)
        if used <= h:
            runs = []
            row = y + (h - used) // 2
            for char, rect, height in zip(text, bounds, heights):
                runs.append(_center_text(char, rect, x + w // 2, row + height // 2))
                row += height + gap
            return TextLayout(px, font, runs)
    raise ValueError(f"{label}溢出，字号降至 {minimum}px 仍放不下，请核对并缩短文案")


def prepare_layout(spec: Spec, style: dict, heavy: Path, regular: Path,
                   factor: int = 2) -> tuple[TextLayout, TextLayout]:
    first, second = spec.detail_parts
    vertical = style["layout"] == "vertical"
    details = [*first, None, *second] if vertical else f"{first} {DIVIDER} {second}"
    validate_glyphs(heavy, spec.name)
    validate_glyphs(regular, first + second if vertical else details)
    return (
        _fit_text(spec.name, style["name"], heavy, factor, vertical=vertical, label="姓名",
                  four_chars=len(spec.name.replace(" ", "")) == 4),
        _fit_text(details, style["details"], regular, factor, vertical=vertical, label="机构职务"),
    )


def _edges(box):
    x, y, w, h = box
    return x, y, x + w - 1, y + h - 1


def render_image(spec: Spec, style: dict, heavy: Path, regular: Path, *, scale: int = 1) -> Image.Image:
    factor = scale * 2
    name, details = prepare_layout(spec, style, heavy, regular, factor)
    card, logo = style["card"], style["logo"]
    x, y, w, h = card["box"]
    lx, ly, lw, lh = logo["box"]
    left, top = min(x, lx), min(y, ly)
    width, height = max(x + w, lx + lw) - left, max(y + h, ly + lh) - top

    def local(box):
        bx, by, bw, bh = box
        return (bx - left) * factor, (by - top) * factor, bw * factor, bh * factor

    tile = Image.new("RGBA", (width * factor, height * factor))
    draw = ImageDraw.Draw(tile)
    frame = _edges(local(card["box"]))
    radius = card["radius"] * factor
    draw.rounded_rectangle(frame, radius, fill=card["fill"])
    if "split" in style:
        split = style["split"]
        split_mask = Image.new("L", tile.size)
        ImageDraw.Draw(split_mask).rounded_rectangle(frame, radius, fill=255)
        overlay = Image.new("RGBA", tile.size)
        panel = ImageDraw.Draw(overlay)
        panel.rectangle(_edges(local((x, y, split["width"], h))), fill=split["fill"])
        panel.rectangle(_edges(local((x + split["width"], y, split["rule_width"], h))), fill=split["rule_color"])
        overlay.putalpha(Image.composite(overlay.getchannel("A"), Image.new("L", tile.size), split_mask))
        tile.alpha_composite(overlay)
    if card["border_width"]:
        draw.rounded_rectangle(frame, radius, outline=card["border"], width=card["border_width"] * factor)

    accent = style["accent"]
    bar = local(accent["box"])
    draw.rounded_rectangle(_edges(bar), min(bar[2:]) // 2, fill=accent["color"])

    for layout, section in ((name, style["name"]), (details, style["details"])):
        for char, cx, cy in layout.runs:
            tx, ty = cx - left * factor, cy - top * factor
            if char is None:
                half_height = layout.size * factor // 3
                stroke = max(2, layout.size // 12) * factor
                draw.rounded_rectangle(_edges((tx - stroke // 2, ty - half_height, stroke, 2 * half_height)),
                                       stroke // 2, fill=section["color"])
            else:
                draw.text((tx, ty), char, font=layout.font, fill=section["color"], anchor="lt")

    dx, dy, diameter, _ = local(logo["box"])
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
