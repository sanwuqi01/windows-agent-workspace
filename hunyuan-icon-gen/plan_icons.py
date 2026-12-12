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
import unicodedata

MODULE_DIR = Path(__file__).resolve().parent
TOKENS = json.loads((MODULE_DIR / "tokens.json").read_text(encoding="utf-8"))
TRACK_DEFAULTS = TOKENS["jianying_track_defaults"]
SAFE_CORNERS = TRACK_DEFAULTS["safe_corners"]
DEFAULT_SCALE = float(TRACK_DEFAULTS["default_scale"])
DEFAULT_CORNER = TRACK_DEFAULTS["default_corner"]
STYLE_ID = TOKENS["default_style"]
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
    ("folic_capsule", ("胶囊", "叶酸", "叶酸胶囊"), "一颗橙白双色营养胶囊", "营养补充"),
    ("pill", ("药片", "片剂"), "一片乳白色圆形药片，略带厚度，正面有一条浅浅的直线刻痕，斜侧面朝前", "药品"),
    ("medicine_bottle", ("药瓶", "药品", "药物", "维生素", "维生素B6", "维生素B12"), "一只完整的乳白色维生素药瓶，蓝绿色细竖纹旋盖紧闭，瓶身有一道青绿色色带，微向左倾", "药品"),
    ("red_blood_cell", ("红细胞", "贫血", "红血球"), "一枚完整的珊瑚红色红细胞，斜俯视，双凹圆盘形，厚实圆润的边缘，中央浅凹但有底，内侧绯红渐变", "血液"),
    ("blood_drop", ("血滴", "一滴血"), "一滴鲜红的血滴，尖端向上，底部圆润饱满，左上有小块留白高光", "血液"),
    ("calendar_months", ("日历", "复查", "预约"), "一本蓝色双环台历，日期栏只有一个橙色圆点", "日期提醒"),
    ("clinic_report", ("检查报告", "报告单", "化验单", "诊断书"), "一张折角的白色检查报告单，蓝色分栏，浅灰短横线", "临床检查"),
    ("insurance_card", ("社保卡", "医保卡"), "一张横向蓝色社保卡，左侧嵌金色芯片", "就医材料"),
    ("sms_phone", ("手机", "短信", "手机提醒", "智能手机"), "一部竖向蓝色智能手机，浅色屏幕内有青绿色消息气泡", "短信提醒"),
    ("clinic_stamp", ("公章", "盖章"), "一枚红色圆柄办公印章，圆形印面朝下", "手续办理"),
    ("salmon", ("三文鱼",), "一片橙粉色三文鱼切片，弧状白色纹理清晰", "饮食"),
    ("ginger", ("生姜",), "一块浅黄色鲜姜，露出一处平整切面", "饮食"),
]

# Specify an object's own materials and the detail that should read at thumbnail scale.
COLOR_SUBJECTS = {
    "folic_capsule": "一粒橙白双色硬胶囊，从左上到右下倾斜约四十度，左半截鲜亮橙红色，右半截乳白色，正中接缝清楚，两端圆润饱满",
    "calendar_months": "一本翻页台历，砖红色顶边，银色双环扣，米白纸页轻轻卷起一角，浅灰日期方格中一格被红圈标记",
    "clinic_report": "一张白色检查报告单，右下角微微卷起，纸面有一条清晰的蓝绿色折线和几道浅灰横线",
    "insurance_card": "一张横放的浅蓝色医保卡，深蓝防伪波纹，左侧嵌入分区清楚的金属芯片，右侧浅色人像剪影",
    "sms_phone": "一部蓝灰色金属边框的智能手机向左微倾，青蓝渐变屏幕内有醒目的白色消息气泡，边框清晰",
    "clinic_stamp": "一枚朱红色圆柄公章，树脂手柄有柔亮反光，短银色连接环下方露出深红色橡胶印面",
    "salmon": "一块厚切三文鱼，鲜橙粉色切面有弯曲的乳白脂肪纹，侧面保留一条银灰鱼皮，湿润细腻",
    "ginger": "一块有自然分叉的鲜姜，浅棕色姜皮上有细短生长纹，向前露出淡黄色的湿润切面和纤维",
}

# Older plans can still opt into the cutout treatment.
INK_SUBJECTS = {
    "folic_capsule": "一颗斜放的长胶囊，左半白色空心轮廓，右半浅柠檬黄实色，中缝清晰",
    "calendar_months": "一页白色双环台历，内部镂空，日期用简洁方格表示，只有一个格子涂实浅柠檬黄",
    "clinic_report": "白色轮廓的竖向检查报告夹，顶端夹扣，一道醒目的浅柠檬黄心电折线横穿中部",
    "insurance_card": "一张横向医保卡，白色空心外轮廓，左侧为一块浅柠檬黄芯片，芯片刻有分区切线",
    "sms_phone": "一部竖向智能手机，白色空心轮廓，纯黑屏幕内有浅柠檬黄消息气泡",
    "clinic_stamp": "一枚竖直办公印章，圆柄为白色轮廓，宽大的印面为浅柠檬黄实色，底部有一条清晰切缝",
    "salmon": "一片三文鱼排，弯月形浅柠檬黄鱼肉，白色弧形脂肪纹与外沿，切面朝前",
    "ginger": "一块分叉的鲜姜，白色外轮廓和短纹理，前端一处椭圆形切面为浅柠檬黄实色",
}


def _subject(concept_id: str, original: str, style_id: str) -> str:
    if style_id in ("watercolor", "object_color"):
        return COLOR_SUBJECTS.get(concept_id, original)
    return INK_SUBJECTS.get(concept_id, original) if style_id == "kinetic_ink" else original


# The first word is the drawable noun. Other words only anchor it to the transcript.
_BY_WORD = {word.casefold(): (cid, words[0], obj) for cid, words, obj, _ in CONCEPT_RULES for word in words}
_JOINED = re.compile(
    r"[、+＋&/／|]|以及|还有|并排|叠放|搭配|配上|旁边|旁放|一组|一对|一排|多枚|若干|"
    r"[两二三四五六七八九十多2-9][只个粒颗枚片瓶张块部滴]|(?:和|与|及|加上|跟|配)(?:另)?一[只个粒颗枚片瓶张块部滴]"
)
_OBJECT_WORDS = re.compile(r"药瓶|胶囊|药片|红细胞|红血球|血滴|手机|信封|注射器|听诊器|体温计|血压计")


def _single_word(value: Any, field: str) -> str:
    if isinstance(value, str):
        word = re.sub(r"\s+(?=[A-Za-z0-9])", "", value.strip())
        if (re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9-]{1,20}", word)
                and not re.search(r"(?<=.)[和与跟或及](?=.)|加上|配上|还有", word)
                and not _JOINED.search(word) and len(set(_OBJECT_WORDS.findall(word))) <= 1):
            return word
    raise ValueError(f"{field} 只能填一个名词。并列物件分别选取对应口播时码，空档不足时只选一个")


def _watercolor_subject(word: str) -> tuple[str, str]:
    match = _BY_WORD.get(word.casefold())
    if match:
        cid, noun, description = match
        return noun, _subject(cid, description, "watercolor")
    return word, f"唯一主体是{word}，以自然本色表现材质和识别特征"


def check_watercolor_item(item: dict) -> None:
    """Check the exact, single-subject prompt again before cache lookup or generation."""
    subject = item.get("visual_subject")
    if "keyword" in item:
        _single_word(item["keyword"], "keyword")
    if "noun" in item or "keyword" in item:
        _, subject = _watercolor_subject(_single_word(item.get("noun", item.get("keyword")), "noun"))
    if (not isinstance(subject, str) or not subject or subject != item.get("visual_subject")
            or item.get("prompt") != build_prompt(subject, "watercolor")):
        raise ValueError("彩铅水彩图标提示词与单物件描述不符，请重新 compile")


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
    if sid in ("watercolor", "object_color", "clinical_3d", "kinetic_ink") and re.search(
        r"磨砂玻璃|光球|光核|光环|光晕|光柱|光雾|光点|几何体|分子球|立方体|漂浮|悬浮|台阶|分屏|拼贴|九宫格", visual_subject
    ):
        raise ValueError(f"visual_subject 请直接描述台词里的实物，去掉抽象替身和装饰：{visual_subject}")
    if sid == "watercolor" and (
        _JOINED.search(visual_subject) or len(set(_OBJECT_WORDS.findall(visual_subject))) > 1
        or len(re.findall(r"一[枚只粒颗片瓶张块部滴个]", visual_subject)) > 1
        or re.search(r"(?<=.)[和与跟或及](?=.)", re.split(r"[，。,:：]", visual_subject, maxsplit=1)[0])
    ):
        raise ValueError("visual_subject 每张只能画一个物件，请用 noun 指定单个名词后重新编译")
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


def _words(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def draft_captions(draft: dict) -> list[tuple[int, int, str]]:
    """Use final, cut-relative text, including words moved out of subtitles into highlights."""
    labels = {}
    for row in draft.get("materials", {}).get("texts", []):
        content = row.get("content", "")
        if isinstance(content, str) and content.lstrip().startswith("{"):
            try:
                content = json.loads(content)
            except ValueError:
                continue
        if isinstance(content, dict):
            content = content.get("text", "")
        if row.get("id") and isinstance(content, str) and _words(content):
            labels[row["id"]] = content
    cues = []
    text_tracks = [t for t in draft.get("tracks", []) if t.get("type") == "text" and t.get("visible") is not False]
    named = [t for t in text_tracks if re.search("字幕|重点|subtitle|caption|highlight", str(t.get("name")), re.I)]
    for track in named or text_tracks:
        for seg in track.get("segments", []):
            timer = seg.get("target_timerange") or {}
            start, length = timer.get("start"), timer.get("duration")
            text = labels.get(seg.get("material_id"))
            if (text and seg.get("visible") is not False and type(start) is int
                    and type(length) is int and start >= 0 and length > 0):
                cues.append((start, start + length, text))
    return sorted(cues)


def check_caption(placement: Placement, cues: list[tuple[int, int, str]] | None) -> None:
    item = placement.item
    ref = item.get("subtitle_ref", "")
    keyword = item.get("keyword", ref)
    if (not isinstance(keyword, str) or not _words(keyword) or not isinstance(ref, str)
            or (ref and _words(keyword) not in _words(ref))):
        raise ValueError(f"{item['concept_id']} 需要字幕原词 keyword，须与 subtitle_ref 一致")
    if cues is None:
        return
    start = placement.start_us
    # Allow a short lead-in but don't accept a flash at the outgoing cue boundary.
    active = [text for left, right, text in cues
              if left <= start + 300_000 and min(right, placement.end_us) - max(left, start) >= 200_000]
    if not any(_words(keyword) in _words(text) for text in active):
        raise ValueError(f"{item['concept_id']} 在 {_format_us(start)}s 未命中字幕原词「{keyword}」，"
                         f"本处字幕「{' / '.join(active) or '无'}」。核对定稿时码，无合适空档则省略")


def _read_draft(path: Path) -> dict:
    raw = path.read_bytes()
    if not raw.startswith(b"{"):
        raise ValueError(f"需要明文草稿：{path}")
    return json.loads(raw)


def _srt_captions(path: Path) -> list[tuple[int, int, str]]:
    # Use the workbench's existing SRT parser even when invoked through run.cmd.
    if __package__ and "." in __package__:
        from ..scripts.asr_audit import parse_srt
    else:
        sys.path.insert(0, str(MODULE_DIR.parent))
        try:
            from scripts.asr_audit import parse_srt
        finally:
            sys.path.pop(0)
    return [(round(c.start * US_PER_SECOND), round(c.end * US_PER_SECOND), c.text)
            for c in parse_srt(path.read_text(encoding="utf-8-sig")) if _words(c.text)]


def check_scale(corner: str, scale: float) -> None:
    # Keep the full square, including the provider mark, inside the portrait frame.
    center = SAFE_CORNERS[corner]
    x, y = center["x_px"], center["y_px"]
    if scale <= 0 or scale * 540 > min(x - 16, 1080 - x - 16, y - 120, 1920 * .72 - y):
        raise ValueError(f"{corner} 的 scale={scale} 超出图标安全区，请避开画边、章节条和字幕")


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
    draft: dict | None = None,
    srt: Path | None = None,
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
    style_id = brief.get("style_id", STYLE_ID)
    if not isinstance(style_id, str) or style_id not in TOKENS["styles"]:
        raise ValueError(f"不支持的图标风格：{style_id}")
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
    cues = draft_captions(draft) if draft is not None else []
    basis = "draft" if cues else None
    if not cues and items and srt is not None:
        cues = _srt_captions(srt)
        basis = "srt"
    if (draft is not None or srt is not None) and items and not cues:
        raise ValueError("图标编排缺少定稿字幕或重点词时码，请检查口播母稿和 SRT")
    if (draft is not None or srt is not None) and not strict_density:
        min_count = 0  # A quiet passage need not have an illustration.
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

    default_corner = brief.get("corner", DEFAULT_CORNER)
    if not isinstance(default_corner, str) or default_corner not in SAFE_CORNERS:
        raise ValueError("icon_brief.corner 不是安全角位")
    for index, placement in enumerate(valid):
        item = placement.item
        concept = item["concept_id"]
        subject = item.get("visual_subject")
        keyword = item.get("keyword")
        noun = None
        if "keyword" in item:
            if not isinstance(keyword, str) or not _words(keyword):
                raise ValueError(f"{concept} 的 keyword 必须是字幕原词")
            if style_id == "watercolor":
                _single_word(keyword, f"{concept}.keyword")
            elif subject is None:
                subject = next((_subject(cid, obj, style_id) for cid, words, obj, _ in CONCEPT_RULES
                                if keyword in words), None)
        if style_id == "watercolor" and ("noun" in item or keyword is not None):
            # Never append a free-form brief or the rest of the sentence to a named object.
            word = _single_word(item.get("noun", keyword), f"{concept}.noun")
            noun, subject = _watercolor_subject(word)
        if not isinstance(subject, str) or not 4 <= len(subject.strip()) <= 80:
            raise ValueError(f"{concept} 的 visual_subject 必须是 4–80 字的字符串")
        subtitle = item.get("subtitle_ref", keyword or "")
        if not isinstance(subtitle, str):
            raise ValueError(f"{concept} 的 subtitle_ref 必须是字符串")

        if cues or keyword is not None:
            check_caption(placement, cues or None)
        corner = item.get("corner", default_corner)
        if not isinstance(corner, str) or corner not in SAFE_CORNERS:
            raise ValueError(f"{concept} 的 corner 必须属于安全角位 {', '.join(SAFE_CORNERS)}")
        scale = _number(item.get("scale", DEFAULT_SCALE), f"{concept}.scale")
        check_scale(corner, scale)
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
            **({"noun": noun} if noun is not None else {}),
            "subtitle_ref": subtitle,
            **({"keyword": keyword.strip()} if keyword is not None else {}),
            "prompt": build_prompt(subject.strip(), style_id),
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
        **({"caption_basis": basis} if basis else {}),
        "episode_id": episode_id.strip(),
        "style_id": style_id,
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
    for concept_id, keywords, original, category in CONCEPT_RULES:
        hits = [kw for kw in keywords if kw.lower() in lowered]
        if not hits:
            continue
        matched_concepts += 1
        for sid in styles_to_use:
            visual_subject = _subject(concept_id, original, sid)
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
                "matched_keywords": [max(hits, key=len)] if sid == "watercolor" else hits,
                **({"noun": keywords[0]} if sid == "watercolor" else {}),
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
    parser.add_argument("--draft", type=Path, help="核对定稿字幕和重点词的实际时码")
    parser.add_argument("--srt", type=Path, help="仅在缺少草稿字幕时读取本期定稿 SRT")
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
        brief, draft=_read_draft(args.draft) if args.draft else None, srt=args.srt,
        avoid_ranges=avoid, kinetic_manifest=kinetic,
        min_gap_s=args.min_gap, tail_guard_s=args.tail_guard, strict_density=args.strict_density, base_seed=args.seed,
        allow_kinetic_overlap=args.allow_kinetic_overlap,
    )
    if _write_plan(args.output_json, placements):
        print(f"ICON_COMPILE_OK: {len(placements['items'])} icons -> {args.output_json}")
    return 0


def free_windows_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="计算全片未被视觉占位轨使用的裸口播窗口")
    parser.add_argument("--duration", type=_decimal_argument, required=True, help="全片时长（秒）")
    parser.add_argument("--draft", type=Path, help="附上每个空档内的定稿字幕和重点词")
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
    if args.draft:
        cues = draft_captions(_read_draft(args.draft))
        for window in data["free_windows"]:
            window["captions"] = [
                {"start_s": start / US_PER_SECOND, "end_s": end / US_PER_SECOND, "text": text}
                for start, end, text in cues
                if start / US_PER_SECOND < window["end_s"] and end / US_PER_SECOND > window["start_s"]
            ]
    _write_plan(args.output, data)
    return 0


def legacy_plan_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="离线兜底：用关键词从口播文稿/SRT/beats 规划混元图标")
    parser.add_argument("input_file", type=Path, help="口播文稿 .txt / .srt / beats .json")
    parser.add_argument("output_json", nargs="?", type=Path, help="可选：输出 icon_plan.json 路径（省略或用 '-' 则仅输出到 stdout，本机零落盘）")
    parser.add_argument("--max", type=int, default=4, dest="max_icons", help="最多规划概念数（默认 4）")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定随机种子以保证风格复现")
    parser.add_argument("--style", choices=tuple(TOKENS["styles"]), default=None, help="默认彩铅水彩单物件")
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
