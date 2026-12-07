"""Schema validation and layout engine for Pure Kinetic Typography (1080x1920).

Hard visual rules (non-negotiable):
1. Zero background / zero card / zero illustration (100% transparent overlay).
2. Safe zone: bottom edge strictly <= 1420px (default upper screen above speaker face).
3. Max 2 text colors per screen: pure white (#FFFFFF) + restrained accent (#FFD700).
4. Strict text distillation: total meaningful characters per screen <= 16.
5. Four restrained templates: headline_punch, contrast_pair, minimal_list, stat_callout.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any

CANVAS_WIDTH = 1080
CANVAS_HEIGHT = 1920
SAFE_BOTTOM_MAX_PX = 1420
DEFAULT_SAFE_TOP_PX = 250
MAX_SCREEN_CHARS = 16

COLOR_WHITE = "#FFFFFF"
COLOR_ACCENT = "#FFF589"
COLOR_LEGACY_YELLOW = "#FFD700"
ALLOWED_COLORS = frozenset({COLOR_WHITE, COLOR_ACCENT, COLOR_LEGACY_YELLOW})

VALID_TEMPLATES = frozenset({
    "headline_punch",
    "contrast_pair",
    "minimal_list",
    "stat_callout",
})

FORBIDDEN_VISUAL_KEYS = frozenset({
    "background",
    "bg",
    "bg_color",
    "background_color",
    "card",
    "box",
    "border",
    "frame",
    "icon",
    "illustration",
    "image",
    "sticker",
    "scrim",
    "strikethrough",
    "backdrop",
    "glass",
})

# Jianying 1080x1920 verified coordinate conversion:
# pixel (540, 960) -> transform (0.0, 0.0); positive Y is UP, negative Y is DOWN.
def px_to_jianying_transform(x_px: float, y_px: float) -> tuple[float, float]:
    tx = round((x_px - CANVAS_WIDTH / 2.0) / (CANVAS_WIDTH / 2.0), 7)
    ty = round((CANVAS_HEIGHT / 2.0 - y_px) / CANVAS_HEIGHT, 7)
    return tx, ty


def count_meaningful_chars(text: str) -> int:
    """Count CJK + alphanumeric characters, ignoring whitespace and punctuation."""
    cleaned = re.sub(r"[\s·•/|—–\-:：,，.。!！?？、()（）\[\]【】\"'“”‘’]+", "", text)
    return len(cleaned)


def _check_no_forbidden_keys(obj: Any, path: str = "root") -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).strip().lower() in FORBIDDEN_VISUAL_KEYS:
                raise ValueError(f"严禁背景/卡片/装饰字段：{path}.{key}")
            _check_no_forbidden_keys(value, f"{path}.{key}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _check_no_forbidden_keys(item, f"{path}[{idx}]")


def _clean_phrase(value: Any, field_name: str, *, allow_slash: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"字段 {field_name} 必须为非空字符串")
    text = value.strip()
    if re.search(r"[，。！？!?；;]", text):
        raise ValueError(f"字段 {field_name} 含口语长句标点，请提纯为视觉短词：{text}")
    if not allow_slash and "\n" in text:
        raise ValueError(f"字段 {field_name} 不应包含换行符：{text}")
    return text


@dataclass(frozen=True)
class LayerSpec:
    track_slot: str
    text: str
    role: str
    font_size_px: int
    jianying_size: float
    font_weight: int
    color: str
    opacity: float
    x_px: int
    y_px: int
    transform_x: float
    transform_y: float
    start_s: float
    duration_s: float
    enter_anim: str
    align: str = "center"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _make_layer(
    *,
    track_slot: str,
    text: str,
    role: str,
    font_size_px: int,
    jianying_size: float,
    font_weight: int,
    color: str,
    opacity: float,
    x_px: int,
    y_px: int,
    start_s: float,
    duration_s: float,
    enter_anim: str,
    align: str = "center",
) -> LayerSpec:
    if color not in ALLOWED_COLORS:
        raise ValueError(f"字色 {color} 不在允许列表 {sorted(ALLOWED_COLORS)} 中")
    bottom_px = y_px + int(font_size_px * 0.65)
    if bottom_px > SAFE_BOTTOM_MAX_PX:
        raise ValueError(f"图层 {track_slot} 底边 {bottom_px}px 超出安全区上限 {SAFE_BOTTOM_MAX_PX}px")
    if y_px - int(font_size_px * 0.6) < 80:
        raise ValueError(f"图层 {track_slot} 顶边过近画幅顶部：y={y_px}px")
    tx, ty = px_to_jianying_transform(x_px, y_px)
    return LayerSpec(
        track_slot=track_slot,
        text=text,
        role=role,
        font_size_px=font_size_px,
        jianying_size=jianying_size,
        font_weight=font_weight,
        color=color,
        opacity=opacity,
        x_px=x_px,
        y_px=y_px,
        transform_x=tx,
        transform_y=ty,
        start_s=round(start_s, 3),
        duration_s=round(duration_s, 3),
        enter_anim=enter_anim,
        align=align,
    )


def build_shot_layers(shot: dict[str, Any]) -> list[LayerSpec]:
    """Validate one kinetic typography shot and compile it into positioned layers."""
    if not isinstance(shot, dict):
        raise ValueError("分镜项必须为对象")
    _check_no_forbidden_keys(shot)

    template = shot.get("template")
    if template not in VALID_TEMPLATES:
        raise ValueError(f"不支持的纯文字版式：{template}（可选：{sorted(VALID_TEMPLATES)}）")

    start_s = float(shot.get("start_s", 0.0))
    duration_s = float(shot.get("duration_s", 0.0))
    if start_s < 0 or duration_s < 1.5 or duration_s > 12.0:
        raise ValueError(f"时码无效：start_s={start_s}, duration_s={duration_s}（时长需 1.5–12.0s）")

    anchor_y = int(shot.get("anchor_y_px", DEFAULT_SAFE_TOP_PX))
    fields = shot.get("fields")
    if not isinstance(fields, dict):
        raise ValueError("缺少 fields 对象")

    layers: list[LayerSpec] = []
    all_texts: list[str] = []

    if template == "headline_punch":
        headline = _clean_phrase(fields.get("headline"), "fields.headline")
        subline = _clean_phrase(fields.get("subline"), "fields.subline")
        all_texts.extend([headline, subline])
        layers.append(_make_layer(
            track_slot="kinetic_primary",
            text=headline,
            role="headline",
            font_size_px=108,
            jianying_size=24.0,
            font_weight=900,
            color=COLOR_ACCENT,
            opacity=1.0,
            x_px=540,
            y_px=anchor_y + 70,
            start_s=start_s,
            duration_s=duration_s,
            enter_anim="fade_up_soft",
        ))
        sub_delay = min(0.32, duration_s * 0.15)
        layers.append(_make_layer(
            track_slot="kinetic_secondary",
            text=subline,
            role="subline",
            font_size_px=56,
            jianying_size=13.5,
            font_weight=600,
            color=COLOR_WHITE,
            opacity=0.95,
            x_px=540,
            y_px=anchor_y + 185,
            start_s=start_s + sub_delay,
            duration_s=duration_s - sub_delay,
            enter_anim="fade_in_subtle",
        ))

    elif template == "contrast_pair":
        primary_title = _clean_phrase(fields.get("primary_title"), "fields.primary_title")
        primary_note = _clean_phrase(fields.get("primary_note"), "fields.primary_note")
        secondary_title = _clean_phrase(fields.get("secondary_title"), "fields.secondary_title")
        secondary_note = _clean_phrase(fields.get("secondary_note"), "fields.secondary_note")
        all_texts.extend([primary_title, primary_note, secondary_title, secondary_note])
        layers.append(_make_layer(
            track_slot="kinetic_primary",
            text=primary_title,
            role="contrast_primary_title",
            font_size_px=86,
            jianying_size=19.5,
            font_weight=900,
            color=COLOR_ACCENT,
            opacity=1.0,
            x_px=540,
            y_px=anchor_y + 45,
            start_s=start_s,
            duration_s=duration_s,
            enter_anim="fade_up_soft",
        ))
        d1 = min(0.22, duration_s * 0.1)
        layers.append(_make_layer(
            track_slot="kinetic_secondary",
            text=primary_note,
            role="contrast_primary_note",
            font_size_px=44,
            jianying_size=11.0,
            font_weight=600,
            color=COLOR_WHITE,
            opacity=0.95,
            x_px=540,
            y_px=anchor_y + 125,
            start_s=start_s + d1,
            duration_s=duration_s - d1,
            enter_anim="fade_in_subtle",
        ))
        d2 = min(0.65, duration_s * 0.25)
        layers.append(_make_layer(
            track_slot="kinetic_tertiary",
            text=f"{secondary_title}  {secondary_note}",
            role="contrast_secondary",
            font_size_px=46,
            jianying_size=11.5,
            font_weight=500,
            color=COLOR_WHITE,
            opacity=0.68,
            x_px=540,
            y_px=anchor_y + 225,
            start_s=start_s + d2,
            duration_s=duration_s - d2,
            enter_anim="fade_up_soft",
        ))

    elif template == "minimal_list":
        items = fields.get("items")
        if not isinstance(items, list) or not 2 <= len(items) <= 3:
            raise ValueError("minimal_list 的 fields.items 必须为 2–3 条短词数组")
        cleaned_items = [_clean_phrase(item, f"fields.items[{i}]") for i, item in enumerate(items)]
        all_texts.extend(cleaned_items)
        step_delay = min(0.42, (duration_s * 0.45) / len(cleaned_items))
        slots = ("kinetic_primary", "kinetic_secondary", "kinetic_tertiary")
        for idx, item in enumerate(cleaned_items):
            delay = round(idx * step_delay, 3)
            layers.append(_make_layer(
                track_slot=slots[idx],
                text=f"0{idx + 1}  {item}",
                role=f"list_item_{idx + 1}",
                font_size_px=64,
                jianying_size=15.0,
                font_weight=800 if idx == 0 else 600,
                color=COLOR_ACCENT if idx == 0 else COLOR_WHITE,
                opacity=1.0 if idx == 0 else 0.92,
                x_px=540,
                y_px=anchor_y + 50 + idx * 96,
                start_s=start_s + delay,
                duration_s=duration_s - delay,
                enter_anim="fade_up_soft",
            ))

    elif template == "stat_callout":
        metric = _clean_phrase(fields.get("metric"), "fields.metric")
        label = _clean_phrase(fields.get("label"), "fields.label")
        all_texts.extend([metric, label])
        layers.append(_make_layer(
            track_slot="kinetic_primary",
            text=metric,
            role="stat_metric",
            font_size_px=132,
            jianying_size=30.0,
            font_weight=900,
            color=COLOR_ACCENT,
            opacity=1.0,
            x_px=540,
            y_px=anchor_y + 75,
            start_s=start_s,
            duration_s=duration_s,
            enter_anim="scale_pop_subtle",
        ))
        d1 = min(0.28, duration_s * 0.14)
        layers.append(_make_layer(
            track_slot="kinetic_secondary",
            text=label,
            role="stat_label",
            font_size_px=54,
            jianying_size=13.0,
            font_weight=600,
            color=COLOR_WHITE,
            opacity=0.95,
            x_px=540,
            y_px=anchor_y + 200,
            start_s=start_s + d1,
            duration_s=duration_s - d1,
            enter_anim="fade_in_subtle",
        ))

    total_chars = sum(count_meaningful_chars(t) for t in all_texts)
    if total_chars == 0:
        raise ValueError("屏显有效字数为 0")
    if total_chars > MAX_SCREEN_CHARS:
        raise ValueError(
            f"单屏总字数 {total_chars} 超出硬上限 {MAX_SCREEN_CHARS} 字，请进一步提纯文案：{all_texts}"
        )

    used_colors = {layer.color for layer in layers}
    if len(used_colors) > 2:
        raise ValueError(f"单屏字色不得超过 2 种，实际：{sorted(used_colors)}")

    return layers


def validate_plan(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate a full kinetic typography plan and return compiled shots."""
    if not isinstance(plan, dict) or not isinstance(plan.get("shots"), list):
        raise ValueError("排版动效计划缺少 shots 数组")
    _check_no_forbidden_keys(plan)
    compiled = []
    intervals: list[tuple[float, float]] = []
    for idx, shot in enumerate(plan["shots"], 1):
        layers = build_shot_layers(shot)
        start_s = float(shot["start_s"])
        end_s = start_s + float(shot["duration_s"])
        intervals.append((start_s, end_s))
        compiled.append({
            "id": shot.get("id") or f"kt-{idx:02d}",
            "template": shot["template"],
            "start_s": round(start_s, 3),
            "duration_s": round(float(shot["duration_s"]), 3),
            "source_excerpt": shot.get("source_excerpt", ""),
            "layers": [layer.to_dict() for layer in layers],
        })
    intervals.sort()
    for (s1, e1), (s2, _) in zip(intervals, intervals[1:]):
        if s2 < e1 - 1e-6:
            raise ValueError(f"纯文字排版镜头时间重叠：{s2}s < {e1}s")
    return compiled


BEAT_LAYOUT_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "cross_overlap": ("watermark", "cross_phrase", "punch_prefix", "punch_hero"),
    "staircase_stagger": ("edge_vertical", "bg_num", "step1_small", "step1_big", "step2_track"),
    "vertical_edge_split": ("left_vertical_hero", "cursor_phrase", "sub_note"),
    "surround_scatter": ("bg_watermark", "tilt_punch", "stat_num", "stat_unit", "side_vertical", "lower_punch"),
}


def validate_beats_plan(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate a v3 multi-directional spoken-keyword beats plan."""
    if not isinstance(plan, dict) or not isinstance(plan.get("beats"), list) or not plan["beats"]:
        raise ValueError("多方向排版计划缺少非空 beats 数组")
    _check_no_forbidden_keys(plan)
    accent = str(plan.get("accent_color", COLOR_ACCENT)).upper()
    if accent not in ALLOWED_COLORS:
        raise ValueError(f"accent_color {accent} 不在允许列表 {sorted(ALLOWED_COLORS)} 中")

    intervals: list[tuple[float, float]] = []
    validated: list[dict[str, Any]] = []
    for idx, beat in enumerate(plan["beats"], 1):
        if not isinstance(beat, dict):
            raise ValueError(f"第 {idx} 拍格式错误")
        layout = beat.get("layout")
        if layout not in BEAT_LAYOUT_REQUIRED_FIELDS:
            raise ValueError(f"第 {idx} 拍版式不支持：{layout}（可选：{sorted(BEAT_LAYOUT_REQUIRED_FIELDS)}）")
        start_s = float(beat.get("start_s", -1))
        duration_s = float(beat.get("duration_s", 0))
        if start_s < 0 or not 0.8 <= duration_s <= 10.0:
            raise ValueError(f"第 {idx} 拍时码无效：start_s={start_s}, duration_s={duration_s}（单拍 0.8–10.0s）")
        intervals.append((start_s, start_s + duration_s))

        required = BEAT_LAYOUT_REQUIRED_FIELDS[layout]
        for field in required:
            val = _clean_phrase(beat.get(field), f"beats[{idx - 1}].{field}")
            if count_meaningful_chars(val) > 8:
                raise ValueError(f"第 {idx} 拍字段 {field} 过长（应为 2–6 字重点词）：{val}")
        validated.append(beat)

    intervals.sort()
    for (s1, e1), (s2, _) in zip(intervals, intervals[1:]):
        if s2 < e1 - 1e-6:
            raise ValueError(f"节拍时间重叠：{s2}s < {e1}s")
    return validated

