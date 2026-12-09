"""Compile Agent icon briefs and retain keyword planning as an offline fallback."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Callable

MODULE_DIR = Path(__file__).resolve().parent
TOKENS = json.loads((MODULE_DIR / "tokens.json").read_text(encoding="utf-8"))
TRACK_DEFAULTS = TOKENS["jianying_track_defaults"]
SAFE_CORNERS = TRACK_DEFAULTS["safe_corners"]
DEFAULT_SCALE = float(TRACK_DEFAULTS["default_scale"])
STYLE_ID = "frosted_3d"
DEFAULT_SEED = 20261207
_OMITTED = object()
US_PER_SECOND = 1_000_000
MAX_SECONDS = 86_400
MIN_ICON_US = 1_500_000
MIN_ICON_S = Decimal(MIN_ICON_US) / US_PER_SECOND
DEFAULT_MIN_GAP_S = Decimal("0.5")
DEFAULT_TAIL_GUARD_US = 1_500_000
DEFAULT_TAIL_GUARD_S = Decimal(DEFAULT_TAIL_GUARD_US).scaleb(-6)
TAIL_TOLERANCE_S = Decimal("0.05")
MAX_SECONDS_PRECISION = 1000
EXCLUDED_RUNTIME_TOP_DIRS = {
    "广济医疗-医生IP-打标素材",
    "广济-医生IP-原素材",
    "广济-医生IP-终稿",
    "广济-医生IP-代码动效",
    "音效库",
}


def assert_external_path(
    path: Path,
    message: str = "严禁将图标缓存写入代码仓库目录",
) -> None:
    repo_root = MODULE_DIR.parent.resolve()
    for candidate in (Path(os.path.abspath(path)), path.resolve()):
        if candidate.is_relative_to(repo_root):
            parts = candidate.relative_to(repo_root).parts
            if not parts or parts[0] not in EXCLUDED_RUNTIME_TOP_DIRS:
                raise ValueError(f"{message}：{candidate}")


def publish_external_file(
    target: Path,
    write: Callable[[Path], Any],
    *,
    path_error: str = "严禁将图标缓存写入代码仓库目录",
) -> None:
    """Stage beside the destination so readers and retries see complete files."""
    assert_external_path(target, path_error)
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        staged = Path(directory) / target.name
        write(staged)
        os.replace(staged, target)

# Deterministic medical & lifestyle icon concept dictionary (keyword triggers -> concrete visual object)
CONCEPT_RULES: list[tuple[str, tuple[str, ...], str, str]] = [
    ("folic_capsule", ("叶酸", "胶囊", "维生素", "药片", "活性叶酸"), "一颗精致半透明奶油暖金色与纯白双色医学营养胶囊", "营养补充"),
    ("calendar_months", ("提前", "三个月", "备孕", "孕前", "周期", "四到六周"), "极简高级感翻页日历图标配柔和暖金色时间标记", "时间周期"),
    ("neural_embryo", ("神经管", "胎儿", "宝宝", "早产", "发育"), "极简柔和暖金色与纯白发光胚胎保护光环抽象医学图标", "母婴发育"),
    ("dosage_scale", ("毫克", "微克", "标准量", "超量", "过量", "剂量", "mg", "μg"), "极简精密医学滴管与克制剂量刻度天平图标", "精准剂量"),
    ("metabolism_cell", ("代谢", "吸收", "障碍", "细胞", "血液"), "极简半透明磨砂玻璃质感双螺旋与健康细胞微光图标", "代谢机制"),
    ("shield_check", ("避雷", "注意", "保险", "风险", "安全", "防护"), "极简半透明纯白与奶油暖金医学防护盾牌图标", "安全防护"),
    ("clinic_report", ("检查", "报告", "化验", "诊断", "医院"), "极简磨砂玻璃质感体检报告单与暖金微光听诊器图标", "临床检查"),
    ("face_contour", ("颧骨", "太阳穴", "法令纹", "苹果肌", "面部", "韧带"), "极简细线条面部美学黄金比例轮廓微光图标", "美学轮廓"),
]


def _extract_plain_text(path: Path) -> str:
    raw = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get("beats"), list):
            parts = []
            for beat in data["beats"]:
                parts.append(str(beat.get("subtitle_ref", "")))
                for k, v in beat.items():
                    if isinstance(v, str) and k not in ("id", "layout", "subtitle_ref"):
                        parts.append(v)
            return "\n".join(parts)
        return json.dumps(data, ensure_ascii=False)
    # Strip SRT sequence numbers and timestamps if SRT
    lines = [
        line.strip()
        for line in raw.splitlines()
        if line.strip() and not re.fullmatch(r"\d+", line.strip()) and "-->" not in line
    ]
    return "\n".join(lines)


def build_prompt(visual_subject: str, style_id: str | None = None) -> str:
    sid = style_id or TOKENS["default_style"]
    styles = TOKENS["styles"]
    if sid not in styles:
        raise ValueError(f"不支持的图标风格：{sid}（可选：{sorted(styles)}）")
    style = styles[sid]["aesthetic"]
    return f"{visual_subject}。{style}。"


def read_plan_json(path: Path) -> Any:
    try:
        return json.loads(
            path.read_text(encoding="utf-8-sig"),
            parse_float=Decimal, parse_int=Decimal, parse_constant=Decimal,
        )
    except InvalidOperation as exc:
        raise ValueError(f"{path} 含无法解析的数字") from exc


def _seconds(value: Any, field: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{field} 必须是有限数字")
    seconds = value if isinstance(value, Decimal) else Decimal(str(value))
    if not seconds.is_finite():
        raise ValueError(f"{field} 必须是有限数字")
    if seconds.copy_abs() > MAX_SECONDS:
        raise ValueError(f"{field} 超出 ±{MAX_SECONDS} 秒范围：{seconds}")
    if Decimal("-0.0000005") < seconds < 0:
        raise ValueError(f"{field} 的负值小于半微秒：{seconds}")
    if seconds and seconds.as_tuple().exponent < -MAX_SECONDS_PRECISION:
        raise ValueError(f"{field} 的小数精度超出范围：{seconds}")
    return seconds if seconds else Decimal(0)


def _to_us(seconds: Decimal) -> int:
    # scaleb and addition must preserve input precision through the rounding boundary.
    with localcontext() as ctx:
        ctx.prec = MAX_SECONDS_PRECISION + 12
        return int(seconds.scaleb(6).to_integral_value(rounding=ROUND_HALF_UP))


def _format_us(microseconds: int) -> str:
    return f"{Decimal(microseconds).scaleb(-6).normalize():f}"


def _number(value: Any, field: str) -> float:
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        try:
            number = float(value)
            if math.isfinite(number):
                return number
        except (OverflowError, ValueError):
            pass
    raise ValueError(f"{field} 必须是有限数字")


def validated_concept_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", value):
        raise ValueError(f"{field}.concept_id 仅允许 1–64 个英文字母、数字、下划线和连字符")
    return value


@dataclass(frozen=True)
class Placement:
    item: dict[str, Any]
    start_us: int
    end_us: int


def validate_placements(
    items: list, *, duration_s: Decimal | None, min_gap_s: Decimal,
    max_count: int | None = None, strict: bool = True,
) -> list[Placement]:
    """Validate placement endpoints in the same units that Jianying writes."""
    if strict and max_count is not None and len(items) > max_count:
        raise ValueError(f"图标过密：实际 {len(items)} 个，推荐上限 {max_count} 个")
    if min_gap_s < 0:
        raise ValueError("min_gap_s 必须大于等于 0")

    seen = set()
    placements = []
    duration_us = _to_us(duration_s) if duration_s is not None else None
    for index, item in enumerate(items, 1):
        field = f"items[{index}]"
        if not isinstance(item, dict):
            raise ValueError(f"{field} 必须是对象")
        if strict:
            concept = validated_concept_id(item.get("concept_id"), field)
            identity = concept.lower()
            if identity in seen:
                raise ValueError(f"同一期重复 concept_id：{concept}")
            seen.add(identity)
        else:
            concept = item.get("concept_id") or field

        start, length = item.get("start_s"), item.get("duration_s")
        if not strict:
            try:
                start = Decimal(start) if isinstance(start, str) else start
                length = Decimal(length) if isinstance(length, str) else length
            except InvalidOperation as exc:
                raise ValueError(f"{concept} 的 start_s 和 duration_s 必须是有限数字") from exc
        start = _seconds(start, f"{concept}.start_s")
        length = _seconds(length, f"{concept}.duration_s")
        if start < 0:
            raise ValueError(f"{concept} 的 start_s 必须 ≥ 0")
        if strict and not MIN_ICON_S <= length <= Decimal("4.5"):
            raise ValueError(f"{concept} 的 duration_s 必须在 {MIN_ICON_S}–4.5 秒内")
        if length <= 0:
            raise ValueError(f"{concept} 的 duration_s 必须大于 0")

        with localcontext() as ctx:
            ctx.prec = MAX_SECONDS_PRECISION + 12
            end = _seconds(start + length, f"{concept}.start_s + duration_s")
            if duration_s is not None and end > duration_s + TAIL_TOLERANCE_S:
                raise ValueError(f"{concept} 越过片尾：{end:g}s > {duration_s:g}s + 0.05s")
        start_us, end_us = _to_us(start), _to_us(end)
        if duration_us is not None:
            end_us = min(end_us, duration_us)
        if end_us - start_us < (MIN_ICON_US if strict else 1):
            raise ValueError(f"{concept} 的 duration_s 在微秒取整或片尾裁剪后过短")
        placements.append(Placement(item, start_us, end_us))

    placements.sort(key=lambda placement: placement.start_us)
    min_gap_us = _to_us(min_gap_s)
    for previous, current in zip(placements, placements[1:]):
        gap = current.start_us - previous.end_us
        if gap < min_gap_us:
            raise ValueError(
                f"{previous.item.get('concept_id')} → {current.item.get('concept_id')} "
                f"冷却间隔 {_format_us(gap)}s，要求至少 {_format_us(min_gap_us)}s 且不得重叠"
            )
    return placements


def _timed_ranges(
    data: Any, label: str, *, kinetic: bool = False,
) -> list[tuple[int, int, str]]:
    if isinstance(data, dict):
        keys = ("clips",) if kinetic else ("ranges", "shots", "clips")
        present = [key for key in keys if key in data]
        if len(present) != 1:
            raise ValueError(f"{label} 必须指定一个时段数组（{' / '.join(keys)}）")
        data = data[present[0]]
    elif kinetic:
        raise ValueError(f"{label} 必须是含 clips 数组的对象")
    if not isinstance(data, list):
        raise ValueError(f"{label} 必须包含有效时段数组")

    ranges = []
    for index, entry in enumerate(data, 1):
        field = f"{label}[{index}]"
        if not isinstance(entry, dict):
            raise ValueError(f"{field} 必须是对象")
        start = _seconds(entry.get("start_s"), f"{field}.start_s")
        start_us = _to_us(start)
        end_value = entry.get("end_s")
        length_value = entry.get("duration_s")
        both = "end_s" in entry and "duration_s" in entry
        with localcontext() as ctx:
            ctx.prec = MAX_SECONDS_PRECISION + 12
            computed = f"{start} + {length_value!s}（无法计算）"
            try:
                if "duration_s" in entry or "end_s" not in entry:
                    length = _seconds(length_value, f"{field}.duration_s")
                    computed = start + length
                    if length <= 0:
                        raise ValueError(f"{field}.duration_s 必须大于 0")
                    _seconds(computed, f"{field}.start_s + duration_s")
                end = _seconds(end_value, f"{field}.end_s") if "end_s" in entry else computed
                if end <= start:
                    raise ValueError(f"{field} 的结束时间必须晚于开始时间")
                end_us = _to_us(end)
                if both:
                    duration_end_us = _to_us(computed)
                    if abs(end_us - duration_end_us) > 1_000:
                        raise ValueError(f"两种结束时间相差超过 0.001 秒（{end_us} µs / {duration_end_us} µs）")
                    end_us = max(end_us, duration_end_us)
            except ValueError as exc:
                if both:
                    raise ValueError(f"{field} end_s={end_value!s}, start_s + duration_s={computed}：{exc}") from exc
                raise
        if start_us < end_us:
            ranges.append((start_us, end_us, str(entry.get("id") or index)))
    return ranges


def _covered_seconds(ranges: list[tuple[int, int, str]], duration: Decimal) -> Decimal:
    """Measure the union of avoid ranges within the episode."""
    covered = cursor = Decimal(0)
    for start, end, _ in sorted(ranges):
        left = max(cursor, Decimal(start).scaleb(-6))
        right = min(duration, Decimal(end).scaleb(-6))
        if right > left:
            covered += right - left
            cursor = right
    return covered


def _merge_ranges(
    ranges: list[tuple[int, int, str]], duration_us: int,
) -> list[tuple[int, int, str]]:
    """Clip timed ranges to the episode and merge their union, retaining source labels."""
    clipped = sorted(
        (max(0, start), min(duration_us, end), label)
        for start, end, label in ranges
        if min(duration_us, end) > max(0, start)
    )
    merged: list[tuple[int, int, str]] = []
    for start, end, label in clipped:
        if merged and start <= merged[-1][1]:
            left, right, sources = merged[-1]
            labels = list(sources.split(" / "))
            if label not in labels:
                labels.append(label)
            merged[-1] = (left, max(right, end), " / ".join(labels))
        else:
            merged.append((start, end, label))
    return merged


def _compute_free_windows_us(
    duration_us: int,
    avoid_us: list[tuple[int, int, str]],
    min_window_us: int = MIN_ICON_US,
    tail_guard_us: int = DEFAULT_TAIL_GUARD_US,
) -> list[tuple[int, int]]:
    if type(duration_us) is not int or duration_us < 0:
        raise ValueError("duration_us 必须是非负整数")
    if type(min_window_us) is not int or min_window_us < 0:
        raise ValueError("min_window_us 必须是非负整数")
    if type(tail_guard_us) is not int or tail_guard_us < 0:
        raise ValueError("tail_guard_us 必须是非负整数")
    effective_end_us = duration_us
    if duration_us > tail_guard_us + MIN_ICON_US:
        effective_end_us -= tail_guard_us

    windows = []
    cursor = 0
    for start, end, _ in _merge_ranges(avoid_us, effective_end_us):
        if start - cursor >= min_window_us:
            windows.append((cursor, start))
        cursor = end
    if effective_end_us - cursor >= min_window_us:
        windows.append((cursor, effective_end_us))
    return windows


def _serialize_free_windows(windows_us: list[tuple[int, int]]) -> list[dict[str, float]]:
    return [
        {"start_s": start / US_PER_SECOND, "end_s": end / US_PER_SECOND,
         "duration_s": (end - start) / US_PER_SECOND}
        for start, end in windows_us
    ]


def compute_free_windows(
    duration_us: int,
    avoid_us: list[tuple[int, int, str]],
    min_window_us: int = MIN_ICON_US,
    tail_guard_us: int = DEFAULT_TAIL_GUARD_US,
) -> list[dict[str, float]]:
    return _serialize_free_windows(_compute_free_windows_us(duration_us, avoid_us, min_window_us, tail_guard_us))


def _usable_seconds(windows_us: list[tuple[int, int]]) -> Decimal:
    return Decimal(sum(end - start for start, end in windows_us)) / US_PER_SECOND


def _max_fittable(windows_us: list[tuple[int, int]], min_gap_us: int) -> int:
    """Pack minimum-length icons as early as possible, including across windows."""
    count = next_start = 0
    stride = MIN_ICON_US + min_gap_us
    for start, end in windows_us:
        first_start = max(start, next_start)
        fits = (end - first_start + min_gap_us) // stride
        if fits > 0:
            count += fits
            next_start = first_start + fits * stride
    return count


def compute_density_bounds(usable_s: Decimal, max_fittable: int | None = None) -> tuple[int, int]:
    if usable_s < 10:
        return 0, max(2, max_fittable or 2)
    raw_min = max(2, int(usable_s // 16))
    if max_fittable is not None:
        minimum = min(raw_min, max_fittable)
        return minimum, max(minimum, max_fittable)
    return raw_min, max(raw_min + 1, math.ceil(usable_s / Decimal("2.5")))


def check_avoid_ranges(placement: Placement, ranges: list[tuple[int, int, str]]) -> None:
    for start, end, source in ranges:
        if placement.start_us < end and start < placement.end_us:
            concept = placement.item["concept_id"]
            raise ValueError(
                f"{concept} 与{source} {_format_us(start)}–{_format_us(end)}s 重叠"
            )


def _normalize_avoid_inputs(data: Any) -> list[tuple[int, int, str]]:
    if data is _OMITTED:
        return []
    if isinstance(data, list) and data and not all(
        isinstance(item, dict) and "start_s" in item for item in data
    ):
        result = []
        for index, item in enumerate(data, 1):
            result.extend(_timed_ranges(item, f"全屏避让文件[{index}]"))
    else:
        result = _timed_ranges(data, "全屏避让")
    return [(start, end, "空镜/全屏避让") for start, end, _ in result]


def compile_icon_brief(
    brief: dict[str, Any],
    *,
    avoid_ranges: Any = _OMITTED,
    kinetic_manifest: Any = _OMITTED,
    min_gap_s: Decimal | float = DEFAULT_MIN_GAP_S,
    tail_guard_s: Decimal | float = DEFAULT_TAIL_GUARD_S,
    strict_density: bool = False,
    base_seed: int = DEFAULT_SEED,
    allow_kinetic_overlap: bool = False,
) -> dict[str, Any]:
    if not isinstance(brief, dict):
        raise ValueError("icon_brief 必须是 JSON 对象")
    episode_id = brief.get("episode_id")
    if not isinstance(episode_id, str) or not episode_id.strip():
        raise ValueError("episode_id 必须是非空字符串")
    duration = _seconds(brief.get("duration_s"), "icon_brief.duration_s")
    min_gap = _seconds(min_gap_s, "min_gap_s")
    tail_guard = _seconds(tail_guard_s, "tail_guard_s")
    if duration < 0 or min_gap < 0 or tail_guard < 0:
        raise ValueError("duration_s、min_gap_s 和 tail_guard_s 必须大于等于 0")
    items = brief.get("items")
    if not isinstance(items, list):
        raise ValueError("icon_brief.items 必须是数组")

    avoid_us = _normalize_avoid_inputs(avoid_ranges)
    kinetic_us = _timed_ranges(kinetic_manifest, "纯文字排版", kinetic=True) if kinetic_manifest is not _OMITTED else []
    duration_us = _to_us(duration)
    hard_avoid_us = _merge_ranges(
        avoid_us + ([] if allow_kinetic_overlap else [
            (start, end, f"纯文字排版拍 {beat}") for start, end, beat in kinetic_us
        ]),
        duration_us,
    )
    min_gap_us, tail_guard_us = _to_us(min_gap), _to_us(tail_guard)
    windows_us = _compute_free_windows_us(duration_us, hard_avoid_us, tail_guard_us=tail_guard_us)
    usable = _usable_seconds(windows_us)
    min_count, max_count = compute_density_bounds(usable, _max_fittable(windows_us, min_gap_us))
    # Preserve the decimal episode duration for the compatibility summary.
    with localcontext() as ctx:
        ctx.prec = MAX_SECONDS_PRECISION + 12
        avoid_total = _covered_seconds(hard_avoid_us, duration)
        available = duration - avoid_total

    valid = validate_placements(items, duration_s=duration, min_gap_s=min_gap, max_count=max_count)
    compiled = []
    count = len(valid)
    warnings = []
    density_status = "within_range"
    if count < min_count:
        warning = f"density_warning：实际 {count} 个，低于推荐下限 {min_count} 个（有效空档 {usable:f} 秒）"
        if strict_density:
            raise ValueError(warning)
        warnings.append(warning)
        density_status = "below_minimum"

    default_corners = ("top_right", "top_left")
    next_corner = 0
    for index, placement in enumerate(valid):
        item = placement.item
        concept = item["concept_id"]
        subject = item.get("visual_subject")
        if not isinstance(subject, str) or not 4 <= len(subject.strip()) <= 80:
            raise ValueError(f"{concept} 的 visual_subject 必须是 4–80 字的字符串")
        subtitle = item.get("subtitle_ref", "")
        if not isinstance(subtitle, str):
            raise ValueError(f"{concept} 的 subtitle_ref 必须是字符串")

        corner = item.get("corner")
        if "corner" in item and (not isinstance(corner, str) or corner not in SAFE_CORNERS):
            raise ValueError(f"{concept} 的 corner 必须属于安全角位 {', '.join(SAFE_CORNERS)}")
        scale = _number(item.get("scale", DEFAULT_SCALE), f"{concept}.scale")
        if scale <= 0:
            raise ValueError(f"{concept} 的 scale 必须大于 0")
        if corner is None:
            corner = default_corners[next_corner]
            next_corner = 1 - next_corner
        check_avoid_ranges(placement, avoid_us)
        if not allow_kinetic_overlap:
            check_avoid_ranges(placement, [
                (start, end, f"纯文字排版拍 {beat}") for start, end, beat in kinetic_us
            ])
        if allow_kinetic_overlap:
            for start, end, beat in kinetic_us:
                if placement.start_us < end and start < placement.end_us:
                    warnings.append(
                        f"{concept} 与纯文字排版拍 {beat}（{_format_us(start)}–{_format_us(end)}s）"
                        "同屏重叠，建议用对角安全角位，避开同一侧"
                    )
        if tail_guard_us and placement.end_us > duration_us - tail_guard_us:
            warnings.append(f"{concept} 结束于片尾最后 {_format_us(tail_guard_us)}s 内，建议提前至前序空档")
        compiled.append({
            "concept_id": concept,
            "visual_subject": subject.strip(),
            "subtitle_ref": subtitle,
            "prompt": build_prompt(subject.strip(), STYLE_ID),
            "size": TOKENS["size"],
            "start_s": placement.start_us / US_PER_SECOND,
            "duration_s": (placement.end_us - placement.start_us) / US_PER_SECOND,
            "corner": corner,
            "scale": scale,
            "key_bg": "black",
            "seed": base_seed + index,
        })

    return {
        "schema_version": 3,
        "episode_id": episode_id.strip(),
        "style_id": STYLE_ID,
        "model": TOKENS["model"],
        "pacing_summary": {
            "duration_s": float(duration),
            "avoid_total_s": float(avoid_total),
            "available_s": float(available),
            "usable_s": float(usable),
            "free_window_count": len(windows_us),
            "tail_guard_s": tail_guard_us / US_PER_SECOND,
            "min_recommended": min_count,
            "max_recommended": max_count,
            "actual_count": count,
            "min_gap_s": min_gap_us / US_PER_SECOND,
            "density_status": density_status,
        },
        "warnings": warnings,
        "items": compiled,
        "avoid_ranges": [
            {"start_s": start / US_PER_SECOND, "end_s": end / US_PER_SECOND}
            for start, end, _ in hard_avoid_us
        ],
        "free_windows": _serialize_free_windows(windows_us),
    }


def plan_icons_from_text(
    text: str,
    *,
    max_icons: int = 4,
    base_seed: int = DEFAULT_SEED,
    style_id: str | None = None,
    ab_test: bool = False,
) -> dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("输入口播文本为空，无法规划图标")
    if not 1 <= max_icons <= 8:
        raise ValueError("max_icons 必须在 1–8 之间")

    styles_to_use = list(TOKENS["styles"].keys()) if ab_test else [style_id or TOKENS["default_style"]]
    lowered = text.lower()
    picked: list[dict[str, Any]] = []
    matched_concepts = 0
    for concept_id, keywords, visual_subject, category in CONCEPT_RULES:
        hits = [kw for kw in keywords if kw.lower() in lowered]
        if not hits:
            continue
        matched_concepts += 1
        for sid in styles_to_use:
            prompt = build_prompt(visual_subject, sid)
            seed = base_seed + len(picked)
            style_meta = TOKENS["styles"][sid]
            picked.append({
                "id": f"icon-{len(picked) + 1:02d}-{concept_id}-{sid}",
                "concept_id": concept_id,
                "style_id": sid,
                "style_label": style_meta["label"],
                "blend_mode_hint": style_meta["blend_mode_hint"],
                "category": category,
                "matched_keywords": hits,
                "visual_subject": visual_subject,
                "prompt": prompt,
                "cloud_storage_path": f"{TOKENS['storage_isolation']['cloud_storage_prefix']}{concept_id}_{seed}.jpg",
                "cloudbase_request": {
                    "model": TOKENS["model"],
                    "size": TOKENS["size"],
                    "seed": seed,
                    "messages": [
                        {"role": "user", "content": [{"type": "text", "text": prompt}]}
                    ],
                },
                "postprocess": {
                    "key_color": "0x000000",
                    "output_size": TOKENS["output_png_size"],
                    "format": "rgba_png",
                },
            })
        if matched_concepts >= max_icons:
            break

    return {
        "schema_version": 2,
        "model": TOKENS["model"],
        "provider": TOKENS["provider"],
        "cloudbase_env": TOKENS["cloudbase_env"],
        "storage_isolation": TOKENS["storage_isolation"],
        "quota_notice": TOKENS["quota_rule"],
        "icons": picked,
    }


def _write_plan(path: Path | None, data: dict[str, Any]) -> bool:
    rendered = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if path is None or str(path) == "-":
        print(rendered, end="")
        return False
    path_error = "禁止将生成的图标计划数据写入代码仓库目录，请改用外部工作目录或 stdout"
    assert_external_path(path, path_error)
    path.parent.mkdir(parents=True, exist_ok=True)
    publish_external_file(
        path, lambda staged: staged.write_text(rendered, encoding="utf-8", newline="\n"),
        path_error=path_error,
    )
    return True


def _decimal_argument(value: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError(f"无效秒数：{value}") from exc


def compile_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="编译 Agent 图标提案，校验动态密度、冷却间隔和避障时段")
    parser.add_argument("brief_json", type=Path, help="Agent 根据本期完整 SRT 提炼的 icon_brief.json")
    parser.add_argument("output_json", type=Path, help="外部 icon_placements.json（用 '-' 输出到 stdout）")
    parser.add_argument("--avoid-ranges", type=Path, action="append", help="AI 空镜、人名条等全屏避让时段，可重复")
    parser.add_argument("--kinetic-manifest", type=Path, help="纯文字排版 kinetic_manifest.json，默认作为硬避让")
    parser.add_argument("--allow-kinetic-overlap", action="store_true", help="调试兼容：纯文字排版只提示，不作硬避让")
    parser.add_argument("--min-gap", type=_decimal_argument, default=DEFAULT_MIN_GAP_S,
                        help=f"相邻图标上一条结束到下一条开始的最小秒数，默认 {DEFAULT_MIN_GAP_S}")
    parser.add_argument("--tail-guard", type=_decimal_argument, default=DEFAULT_TAIL_GUARD_S, help="片尾留白秒数，默认 1.5，0 关闭")
    parser.add_argument("--strict-density", action="store_true", help="不足推荐下限时拦截")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="首个图标的固定随机种子")
    args = parser.parse_args(argv)

    brief = read_plan_json(args.brief_json)
    avoid = [read_plan_json(path) for path in args.avoid_ranges] if args.avoid_ranges else _OMITTED
    kinetic = read_plan_json(args.kinetic_manifest) if args.kinetic_manifest else _OMITTED
    placements = compile_icon_brief(
        brief, avoid_ranges=avoid, kinetic_manifest=kinetic,
        min_gap_s=args.min_gap, tail_guard_s=args.tail_guard, strict_density=args.strict_density, base_seed=args.seed,
        allow_kinetic_overlap=args.allow_kinetic_overlap,
    )
    if _write_plan(args.output_json, placements):
        print(f"ICON_COMPILE_OK: {len(placements['items'])} icons -> {args.output_json}")
    return 0


def free_windows_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="计算全片未被视觉占位轨使用的裸口播窗口")
    parser.add_argument("--duration", type=_decimal_argument, required=True, help="全片时长（秒）")
    parser.add_argument("--avoid-ranges", type=Path, action="append", help="避让 JSON，可重复传入")
    parser.add_argument("--kinetic-manifest", type=Path, help="纯文字排版 kinetic_manifest.json")
    parser.add_argument("--min-duration", type=_decimal_argument, default=MIN_ICON_S,
                        help=f"最短窗口秒数，默认 {MIN_ICON_S}")
    parser.add_argument("--tail-guard", type=_decimal_argument, default=DEFAULT_TAIL_GUARD_S, help="片尾留白秒数，默认 1.5，0 关闭")
    parser.add_argument("--output", type=Path, default=None, help="可选外部 JSON 路径，默认 stdout")
    args = parser.parse_args(argv)
    duration = _seconds(args.duration, "duration")
    minimum = _seconds(args.min_duration, "min_duration")
    tail_guard = _seconds(args.tail_guard, "tail_guard_s")
    if duration < 0 or minimum < 0 or tail_guard < 0:
        raise ValueError("duration、min_duration 和 tail_guard_s 必须大于等于 0")
    avoid = []
    for index, path in enumerate(args.avoid_ranges or [], 1):
        avoid.extend(_timed_ranges(read_plan_json(path), f"全屏避让文件[{index}]"))
    if args.kinetic_manifest:
        avoid.extend((start, end, f"纯文字排版拍 {beat}") for start, end, beat in
                     _timed_ranges(read_plan_json(args.kinetic_manifest), "纯文字排版", kinetic=True))
    duration_us = _to_us(duration)
    data = {"duration_s": float(duration), "avoid_ranges": [
        {"start_s": start / US_PER_SECOND, "end_s": end / US_PER_SECOND}
        for start, end, _ in _merge_ranges(avoid, duration_us)
    ], "free_windows": compute_free_windows(duration_us, avoid, _to_us(minimum), _to_us(tail_guard))}
    _write_plan(args.output, data)
    return 0


def legacy_plan_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="离线兜底：用关键词从口播文稿/SRT/beats 规划混元图标")
    parser.add_argument("input_file", type=Path, help="口播文稿 .txt / .srt / beats .json")
    parser.add_argument("output_json", nargs="?", type=Path, help="可选：输出 icon_plan.json 路径（省略或用 '-' 则仅输出到 stdout，本机零落盘）")
    parser.add_argument("--max", type=int, default=4, dest="max_icons", help="最多规划概念数（默认 4）")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定随机种子以保证风格复现")
    parser.add_argument("--style", choices=("frosted_3d",), default=None, help="已锁定唯一风格 frosted_3d")
    parser.add_argument("--ab-test", action="store_true", help="兼容旧参数，输出当前配置中的全部风格")
    args = parser.parse_args(argv)

    text = _extract_plain_text(args.input_file)
    plan = plan_icons_from_text(
        text,
        max_icons=args.max_icons,
        base_seed=args.seed,
        style_id=args.style,
        ab_test=args.ab_test,
    )
    if _write_plan(args.output_json, plan):
        print(f"ICON_PLAN_OK: {len(plan['icons'])} icons -> {args.output_json}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "compile":
        return compile_main(args[1:])
    return legacy_plan_main(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        sys.exit(f"ICON_PLAN_ERROR: {exc}")
