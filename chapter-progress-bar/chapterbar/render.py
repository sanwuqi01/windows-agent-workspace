"""五段等宽章节条。支持透明细线、当前章名和旧版整格填充。

内存策略：文字层每格只预渲染一次（RGBA），每帧只按时间算进度、贴填充、贴文字层，
逐帧直接写进 FFmpeg 管道，不把整段帧堆在内存里（16s@30fps=480 帧也只占一帧内存）。

可重复性：所有几何量取整、进度按帧时刻计算（末帧强制取成片时长），同一配置两次渲染得到逐像素一致的帧。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Iterator

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .errors import ConfigError
from .model import Plan
from .style import Style

MAX_LINES = 2  # 标题最多两行（任务单：标题常显可两行）

_TITLE_TOKEN_RE = re.compile(
    r"[A-Za-z0-9]+(?:[._+&~～\-][A-Za-z0-9]+)*"
    r"\s*(?:%|％|天|周|岁|个月|次|倍|步|代|个|年|厘米|毫米|毫升)?"
    r"|第[一二三四五六七八九十\d]+[步条项点次天周月年代件个]"
)
_BOUND_CLITICS = frozenset("的了着吗呢吧呀啦")
_OVERLAP_GUARD_WORDS: tuple[str, ...] = (
    "中医", "西医", "医保", "社保", "体检", "产检", "孕检", "考试", "测试", "电子", "月子",
)
TITLE_ATOMIC_WORDS: tuple[str, ...] = (
    # 医疗 / 生殖 / 科普高频复合词（避免两行折行把词腰斩成「生育力保 / 护加码」）
    "无精子症", "试管婴儿", "人工授精", "辅助生殖", "子宫内膜", "多囊卵巢",
    "生育力", "无精症", "少精症", "弱精症", "畸形率", "输卵管", "宫外孕", "盆底肌",
    "内分泌", "雌激素", "孕激素", "促排卵", "染色体", "适应症", "禁忌症", "蛋白质",
    "保护", "加码", "少精", "弱精", "精液", "精子", "男性", "女性", "不育", "不孕", "专业",
    "试管", "辅助", "生殖", "卵巢", "卵泡", "早衰", "子宫", "内膜", "宫颈",
    "促排", "取卵", "移植", "囊胚", "胚胎", "着床", "保胎", "多囊", "肌瘤", "囊肿",
    "炎症", "白带", "排卵", "备孕", "怀孕", "孕酮", "月经", "痛经", "绝经", "同房", "禁欲",
    "医保", "报销", "结算", "门诊", "住院", "检查", "复查", "手术", "微创", "治疗", "调理",
    "超声", "造影", "医生", "主任", "医院",
    # 通用短标题高频双音节词
    "早餐", "午餐", "晚餐", "主食", "粗细", "搭配", "白粥", "咸菜", "空腹", "咖啡", "水果", "正餐",
    "误区", "到底", "怎么", "什么", "为什么", "怎么办", "怎么样",
    "记住", "注意", "警惕", "关键", "核心", "真相", "信号", "习惯", "方法", "步骤", "原则", "指南", "建议",
)


class TextOverflowError(ConfigError):
    """标题在当前字号/格宽下排不进两行，或单个字形就超宽/超高。"""


def load_font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size=size)
    except OSError as exc:  # pragma: no cover - 依赖本机字体
        raise ConfigError(f"无法加载字体 {path}：{exc}") from exc


def _glyph_bitmap(font: ImageFont.FreeTypeFont, char: str, box: int) -> bytes:
    image = Image.new("L", (box, box), 255)
    ImageDraw.Draw(image).text((box // 4, box // 4), char, font=font, fill=0)
    return image.tobytes()


def missing_glyphs(font: ImageFont.FreeTypeFont, text: str, font_size: int) -> list[str]:
    """用私用区字形做「豆腐块」基准，找出字体里没有字形的字符。

    中文字体缺失时字符会渲染成同一个 .notdef 方框（或空白），与私用区字符的位图相同，
    因此可以据此判定「缺字」，而不是靠肉眼看预览。
    """
    box = max(32, int(font_size * 2.5))
    ref = _glyph_bitmap(font, "\ue000", box)
    missing: list[str] = []
    for char in dict.fromkeys(text):
        if char.isspace():
            continue
        if _glyph_bitmap(font, char, box) == ref:
            missing.append(char)
    return missing


def _greedy_lines(font: ImageFont.FreeTypeFont, text: str, max_width: float) -> list[str]:
    lines: list[str] = []
    current = ""
    for char in text:
        candidate = current + char
        if current and font.getlength(candidate) > max_width:
            lines.append(current)
            current = char
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def _balanced_lines(text: str, count: int) -> list[str]:
    """把字符尽量均分到 count 行；避免出现 6+1 这种孤字尾巴。"""
    cap = math.ceil(len(text) / count)
    lines: list[str] = []
    current = ""
    for char in text:
        if len(current) < cap:
            current += char
        else:
            lines.append(current)
            current = char
    if current:
        lines.append(current)
    return lines


def _boundary_penalty(text: str, split_at: int) -> int:
    """评估两行折行切点 `split_at` 是否劈开不可拆术语、英文/数字单元或把助词顶到行首。"""
    penalty = 0
    for match in _TITLE_TOKEN_RE.finditer(text):
        if match.start() < split_at < match.end():
            penalty += 100
    guard_spans: list[tuple[int, int]] = []
    for guard in _OVERLAP_GUARD_WORDS:
        pos = 0
        while True:
            idx = text.find(guard, pos)
            if idx < 0:
                break
            guard_spans.append((idx, idx + len(guard)))
            pos = idx + 1
    for word in TITLE_ATOMIC_WORDS:
        pos = 0
        while True:
            idx = text.find(word, pos)
            if idx < 0:
                break
            end = idx + len(word)
            if len(word) == 2 and any(
                (gs < idx < ge and ge < end) or (idx < gs and gs < end < ge)
                for gs, ge in guard_spans
            ):
                pos = idx + 1
                continue
            if idx < split_at < end:
                penalty += 100
            pos = idx + 1
    if 0 < split_at < len(text) and text[split_at] in _BOUND_CLITICS:
        penalty += 50
    return penalty


def wrap_text(font: ImageFont.FreeTypeFont, text: str, max_width: float) -> list[str]:
    """按像素宽度与词界优先折行。

    放不下一行且需要排成两行时，在满足 `max_width` 的全部切点中，
       优先选择不劈开复合词/术语/数字单元的语义切点（如「生育力 / 保护加码」优于「生育力保 / 护加码」），
       同分时再避免单字孤行，按字数均衡与上重下轻排序。
    """
    if not text:
        return []
    if font.getlength(text) <= max_width:
        return [text]
    greedy = _greedy_lines(font, text, max_width)
    if len(greedy) <= 1:
        return greedy
    if len(greedy) == 2:
        n = len(text)
        valid = [
            k
            for k in range(1, n)
            if font.getlength(text[:k]) <= max_width and font.getlength(text[k:]) <= max_width
        ]
        if valid:
            best_k = min(
                valid,
                key=lambda k: (
                    _boundary_penalty(text, k),
                    1 if min(k, n - k) < 2 else 0,
                    abs(2 * k - n),
                    0 if k >= n - k else 1,
                ),
            )
            return [text[:best_k], text[best_k:]]
    balanced = _balanced_lines(text, len(greedy))
    if all(font.getlength(line) <= max_width for line in balanced):
        return balanced
    return greedy


@dataclass
class _CellLayer:
    lines: list[str]
    image: Image.Image  # RGBA，格内尺寸，背景透明


def layout_title(
    style: Style, font: ImageFont.FreeTypeFont, title: str, index: int,
    lines: list[str] | None = None,
) -> list[str]:
    """只做排版计算（不画图）：返回标题被折成的行。

    供 `check` 在渲染前就发现「文字溢出」，也是 BarRenderer 预渲染文字层的前置步骤。
    """
    cell_w = style.cell_width
    bar_h = style.bar_height
    max_width = style.title_width
    if max_width <= 0:
        raise TextOverflowError(
            f"第 {index} 段：格宽 {cell_w}px 减掉 text_padding 后没有可用宽度"
        )
    lines = lines if lines is not None else wrap_text(font, title, max_width)
    if len(lines) > MAX_LINES:
        raise TextOverflowError(
            f"第 {index} 段标题「{title}」在 {style.title_size}px 字号 / {max_width}px 格宽下"
            f"排成 {len(lines)} 行（{lines}），超过 {MAX_LINES} 行；"
            "请缩短标题、减小 font_size 或加大 width"
        )
    for line in lines:
        width = font.getlength(line)
        if width > max_width:
            raise TextOverflowError(
                f"第 {index} 段标题「{title}」单行「{line}」宽 {width:.1f}px，超出可用 {max_width}px"
            )
    if style.layout != "classic":
        # Use the visible ink box for labels, without reserving an entire
        # typographic line of descenders above the thin progress rail.
        line_h = max(font.getbbox(line)[3] - font.getbbox(line)[1] for line in lines)
    else:
        line_h = sum(font.getmetrics())
    block_h = line_h * len(lines) + style.line_gap * (len(lines) - 1)
    if block_h > bar_h - 2 * max(0, style.text_padding // 2):
        raise TextOverflowError(
            f"第 {index} 段标题「{title}」{len(lines)} 行共 {block_h}px 高，"
            f"超出条高 {bar_h}px；请减小 font_size 或加大 height"
        )
    return lines


class BarRenderer:
    """把 chapters + style 变成逐帧 RGB 位图。"""

    def __init__(self, style: Style, plan: Plan, *, transparent: bool = False):
        if not plan.has_times:
            raise ConfigError("chapters.json 缺少 start/end，先跑 align 生成时码再渲染")
        self.style = style
        self.plan = plan
        self.transparent = transparent
        if transparent and style.layout == "classic":
            raise ConfigError("透明 MOV 需要 line 或 focus 排版")
        self.duration = float(plan.chapters[-1].end or 0.0)
        if self.duration <= 0:
            raise ConfigError("成片时长必须为正")
        self.font = load_font(style.font_path, style.title_size)

        titles = "".join(ch.title for ch in plan.chapters)
        missing = missing_glyphs(self.font, titles, style.title_size)
        if missing:
            raise ConfigError(
                f"字体 {style.font_path} 缺少这些字的字形：{' '.join(missing)}；"
                "换一个含中文字形的字体（如 C:/Windows/Fonts/msyh.ttc）"
            )

        self.strip_height = style.height + (round(style.height * .65) if transparent else 0)
        self.output_height = 2 * round(style.width * 8 / 9) if transparent else style.height
        if self.strip_height > self.output_height:
            raise ConfigError("章节条超出竖屏画布高度")
        self._size = (style.width, self.strip_height)
        self._background = style.rgb("background")
        self._cell_rgb = style.rgb("cell")
        self._progress_rgb = style.rgb("progress")
        self._text_rgba = style.rgb("text") + (255,)
        self._stroke_rgba = style.rgb("stroke") + (255,)
        self._border_rgb = style.rgb("cell_border") if style.cell_border else None
        self._bytes_cache: dict[tuple[int, ...], bytes] = {}
        self._bytes_cache_limit = 16
        if style.layout != "classic":
            self._labels = [layout_title(style, self.font, c.title, c.index, c.lines) for c in plan.chapters]
            self._bases: dict[int, Image.Image] = {}
            return
        self._layers = [self._build_layer(ch.title, ch.index, ch.lines) for ch in plan.chapters]
        self._fill_mask = self._build_fill_mask()
        self._fill_layer = (
            Image.new("RGB", (style.cell_width, style.bar_height), self._progress_rgb)
            if self._fill_mask is not None
            else None
        )

    # ---- 预渲染 ---------------------------------------------------------
    def _build_layer(self, title: str, index: int, lines: list[str] | None) -> _CellLayer:
        style = self.style
        cell_w = style.cell_width
        bar_h = style.bar_height
        lines = layout_title(style, self.font, title, index, lines)
        ascent, descent = self.font.getmetrics()
        line_h = ascent + descent
        block_h = line_h * len(lines) + style.line_gap * (len(lines) - 1)

        layer = Image.new("RGBA", (cell_w, bar_h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        top = (bar_h - block_h) // 2
        for pos, line in enumerate(lines):
            center_y = top + pos * (line_h + style.line_gap) + line_h // 2
            draw.text(
                (cell_w // 2, center_y),
                line,
                font=self.font,
                fill=self._text_rgba,
                anchor="mm",
                stroke_width=style.stroke_width,
                stroke_fill=self._stroke_rgba,
            )
        return _CellLayer(lines=lines, image=layer)

    def _build_fill_mask(self) -> Image.Image | None:
        style = self.style
        if style.corner_radius <= 0:
            return None
        mask = Image.new("L", (style.cell_width, style.bar_height), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            [0, 0, style.cell_width - 1, style.bar_height - 1],
            radius=min(style.corner_radius, style.bar_height // 2),
            fill=255,
        )
        return mask

    def _rail(self, index: int) -> tuple[int, int]:
        s = self.style
        left = s.width - s.padding - 5 * s.rail_width - 4 * s.gap if s.layout == "focus" else s.padding
        y = s.height * (.65 if s.layout == "focus" else .94) if self.transparent else (
            s.height * (.50 if s.layout == "focus" else .86))
        return left + index * (s.rail_width + s.gap), round(y)

    def _minimal_base(self, active: int) -> Image.Image:
        s = self.style
        base = Image.new("RGBA", self._size, (15, 21, 31) if self.transparent else self._background)
        if self.transparent:
            # A smooth fade keeps the ink legible over both white coats and dark footage.
            ramp = Image.new("L", (1, self.strip_height))
            samples = (y / (self.strip_height - 1) for y in range(self.strip_height))
            ramp.putdata([round(160 * (1 - u * u * (3 - 2 * u))) for u in samples])
            base.putalpha(ramp.resize(self._size))
        ink = Image.new("RGBA", self._size)
        draw = ImageDraw.Draw(ink)
        fg = (255, 255, 255) if self.transparent else s.rgb("text")
        accent = s.rgb("overlay_accent") if self.transparent else self._progress_rgb
        muted = fg + (194 if self.transparent else 164,)
        for i, lines in enumerate(self._labels):
            if s.layout == "focus" and i != active:
                continue
            x, y = self._rail(i)
            if s.layout == "focus":
                divider = s.padding + round(2.05 * s.title_size)
                draw.text((s.padding, y), f"{i + 1:02d}", font=self.font, anchor="lm", fill=accent)
                draw.line((divider, y - s.title_size // 3, divider, y + s.title_size // 3),
                          fill=fg + (125,), width=2)
                cx, cy = divider + round(.72 * s.title_size), y
                color = fg
            else:
                cx = x + s.rail_width // 2
                cy = y - round(s.height * .44)
                color = accent if i == active else muted
            boxes = [self.font.getbbox(line) for line in lines]
            top = cy - (sum(b - t for _, t, _, b in boxes) + s.line_gap * (len(lines) - 1)) // 2
            for line, (l, t, r, b) in zip(lines, boxes):
                left = cx if s.layout == "focus" else cx - (r - l) // 2
                draw.text((left - l, top - t), line, font=self.font, fill=color)
                top += b - t + s.line_gap
        if self.transparent:
            shadow = Image.new("RGBA", self._size, (0, 0, 0, 0))
            shadow.putalpha(ink.getchannel("A").filter(ImageFilter.GaussianBlur(3)).point(lambda a: a * .65))
            base.alpha_composite(shadow, dest=(0, 2))
        for i in range(5):
            x, y = self._rail(i)
            draw.line((x, y, x + s.rail_width - 1, y), fill=fg + (78 if self.transparent else 45,),
                      width=max(2, round(s.width / 216)))
        base.alpha_composite(ink)
        return base if self.transparent else base.convert("RGB")

    def _active(self, t: float) -> int:
        return next((i for i, ch in enumerate(self.plan.chapters) if t < ch.end), 4)

    # ---- 进度与帧 -------------------------------------------------------
    @property
    def frame_count(self) -> int:
        return max(1, int(round(self.duration * self.style.fps)))

    def progress(self, index: int, t: float) -> float:
        chapter = self.plan.chapters[index]
        start = float(chapter.start or 0.0)
        end = float(chapter.end or 0.0)
        if t <= start:
            return 0.0
        if t >= end:
            return 1.0
        if end <= start:
            return 1.0
        return (t - start) / (end - start)

    def _fill_widths(self, t: float) -> tuple[int, ...]:
        cell_w = self.style.rail_width
        return tuple(
            max(0, min(int(round(self.progress(index, t) * cell_w)), cell_w))
            for index in range(len(self.plan.chapters))
        )

    def _render_widths(self, widths: tuple[int, ...], active: int) -> Image.Image:
        style = self.style
        if style.layout != "classic":
            if active not in self._bases:
                self._bases[active] = self._minimal_base(active)
            image = self._bases[active].copy()
            draw = ImageDraw.Draw(image)
            accent = style.rgb("overlay_accent") if self.transparent else self._progress_rgb
            for index, px in enumerate(widths):
                if px:
                    x, y = self._rail(index)
                    draw.line((x, y, x + px - 1, y), fill=accent, width=max(2, round(style.width / 216)))
            return image
        image = Image.new("RGB", self._size, self._background)
        draw = ImageDraw.Draw(image)
        fill_layer = self._fill_layer

        for index, px in enumerate(widths):
            x0, y0, x1, y1 = style.cell_box(index)
            draw.rectangle(
                [x0, y0, x1, y1],
                fill=self._cell_rgb,
                outline=self._border_rgb,
                width=style.cell_border_width if self._border_rgb else 0,
            )
            if px > 0:
                if self._fill_mask is None:
                    draw.rectangle([x0, y0, x0 + px - 1, y1], fill=self._progress_rgb)
                else:
                    if fill_layer is None:
                        fill_layer = Image.new("RGB", (style.cell_width, style.bar_height), self._progress_rgb)
                    # 圆角填充：整体圆角遮罩，把超出 px 的部分遮掉，保持左圆右直
                    mask = self._fill_mask
                    if px < style.cell_width:
                        mask = mask.copy()
                        ImageDraw.Draw(mask).rectangle(
                            [px, 0, style.cell_width - 1, style.bar_height - 1], fill=0
                        )
                    image.paste(fill_layer, (x0, y0), mask)
            # 文字永远最后贴，保证填充在文字下层
            image.paste(self._layers[index].image, (x0, y0), self._layers[index].image)
        return image

    def render(self, t: float) -> Image.Image:
        """渲染时刻 t 的一帧（t 为「该帧覆盖到的时刻」，末帧传 duration 即全满）。"""
        return self._render_widths(self._fill_widths(t), self._active(t))

    def render_rgb_bytes(self, t: float) -> bytes:
        """渲染时刻 t 的 RGB 或 RGBA 原始字节，相同章节和填充宽度的连续帧直接复用缓存。"""
        widths = self._fill_widths(t)
        active = self._active(t)
        # A rounded fill may reach 100% one frame before the title actually changes.
        key = (active, *widths)
        cached = self._bytes_cache.get(key)
        if cached is not None:
            return cached
        raw = self._render_widths(widths, active).tobytes()
        if len(self._bytes_cache) >= self._bytes_cache_limit:
            self._bytes_cache.pop(next(iter(self._bytes_cache)))
        self._bytes_cache[key] = raw
        return raw

    def frame_time(self, frame_index: int) -> float:
        """第 frame_index 帧（0 基）用于计算进度的时间点。

        取帧起始时刻（第 0 帧 = 0s，开始预览不出现橡皮头蓝边），
        但**最后一帧强制取 duration**，保证「末帧全满」；两者差不到 1 帧，肉眼无感。
        """
        if frame_index >= self.frame_count - 1:
            return self.duration
        return frame_index / self.style.fps

    def frames(self) -> Iterator[tuple[int, float, Image.Image]]:
        for frame_index in range(self.frame_count):
            t = self.frame_time(frame_index)
            yield frame_index, t, self.render(t)

    def frames_between(self, start: float, end: float) -> Iterator[tuple[int, float, Image.Image]]:
        """只渲染 [start, end) 区间（短动画预览用），帧号仍按全片计算，进度与全片一致。"""
        first = max(0, int(round(start * self.style.fps)))
        last = min(self.frame_count, int(round(end * self.style.fps)))
        for frame_index in range(first, last):
            t = self.frame_time(frame_index)
            yield frame_index, t, self.render(t)

    def frame_bytes_between(self, start: float, end: float) -> Iterator[tuple[int, float, bytes]]:
        """只渲染 [start, end) 区间的 RGB 或 RGBA 原始字节（复用帧缓存）。"""
        first = max(0, int(round(start * self.style.fps)))
        last = min(self.frame_count, int(round(end * self.style.fps)))
        for frame_index in range(first, last):
            t = self.frame_time(frame_index)
            yield frame_index, t, self.render_rgb_bytes(t)

    def preview_time(self, seconds: float) -> tuple[int, float]:
        """把一个时刻落到实际帧上：返回 (帧号, 该帧用于算进度的时间)。"""
        frame_index = int(seconds * self.style.fps)
        frame_index = max(0, min(frame_index, self.frame_count - 1))
        return frame_index, self.frame_time(frame_index)
