"""Audit Whisper JSON or SRT before using the transcript for editing."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from unicodedata import category, normalize


FILLERS = frozenset("去嗯啊对哦呃是呢呀啦")
POLLUTION_TERMS = (
    "请不吝点赞", "点赞关注", "点赞订阅", "点赞转发", "转发支持", "关注转发", "一键三连",
    "欢迎订阅", "订阅本频道", "请订阅本频道", "请订阅频道", "请订阅关注", "打赏支持",
    "中文字幕", "本视频由", "感谢观看", "谢谢观看", "记得点赞", "字幕组",
)
POLLUTION_CONTEXTS = (
    re.compile(r"字幕.*(?:字幕组|校对|翻译|提供|制作)"),
    re.compile(r"(?:请|欢迎|记得)?订阅(?:我的|我们的|本|这个)?频道|(?:请|欢迎|记得)订阅(?:我们|关注|视频)"),
)
FORWARDING_CONTEXT = re.compile(r"转发(?:一下|给)?(?:这[个条部段]|本)?视频")
FORWARDING_CLAUSE_BREAK = re.compile(r"[，。！？；,.!?;．]")
PROMOTIONAL_WORDS = re.compile(r"点赞|关注|订阅|打赏|三连|本频道")
MEDICAL_RECIPIENT = re.compile(r".{0,12}给(?:医生|大夫|主任|护士|主治|门诊|医院)")
CONSULTATION_CONTEXT = re.compile(r"(?:就诊|复诊|问诊).{0,12}$")
CONSULTATION_RECIPIENT = re.compile(r".{0,16}给(?:医生|大夫|主任|护士)")
POLLUTION_CLAUSE_BREAK = re.compile(r"[。！？!?；;]|[.．](?!\d)")
EDGE_SECONDS = 60
DEFAULT_MAX_RUN_GAP_S = 5.0
TIMESTAMP = r"([0-9]{2,6}):([0-5][0-9]):([0-5][0-9])[,.]([0-9]{3})"
SRT_TIMING = re.compile(
    rf"[ \t]*{TIMESTAMP}[ \t]+-->[ \t]+{TIMESTAMP}(?:[ \t]+[XY][12]:[0-9]+)*[ \t]*",
    re.IGNORECASE,
)
SRT_BODY_TIMING = re.compile(r"[0-9]+\s*:\s*[0-9]{2}\s*:\s*[0-9]{2}[,.][0-9]{3}\s*-->"
                             r"|-->\s*[0-9]+\s*:\s*[0-9]{2}\s*:\s*[0-9]{2}")
SRT_STYLE = re.compile(r"</?[a-zA-Z][\w-]*(?=[\s/>])(?:[^<>\"'\n]|\"[^\"\n]*\"|'[^'\n]*')*>"
                       r"|\{\\[^{}\n]*\}")
HIDDEN_CATEGORIES = frozenset({"Cc", "Cf"})
VARIATION_SELECTORS = re.compile(r"[\ufe00-\ufe0f\U000e0100-\U000e01ef]")
NUMERIC_MARK = re.compile(r"\.(?=\d)|[+-](?=\.?\d)|(?<=\d)[~/:](?=\.?\d)")
NUMERIC_START = re.compile(r"[+-]?\.?\d")
SPACED_NUMERIC_CONNECTOR = re.compile(r"(?<=\d)\s*([-~/:])\s*(?=\.?\d)")
SPACED_NUMERIC_SIGN = re.compile(r"(?<!\d)([+-])\s*(?=\.?\d)")


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str


def norm(text: str) -> str:
    """Normalize transcript text while preserving numeric marks and boundaries."""
    text = VARIATION_SELECTORS.sub("", SRT_STYLE.sub("", text))
    # Whitespace controls still separate numbers, even though the controls themselves are removed.
    text = "".join(" " if char.isspace() else char for char in text
                   if char.isspace() or category(char) not in HIDDEN_CATEGORIES)
    text = normalize("NFC", normalize("NFKC", text)).casefold()
    text = "".join("~" if char in "〜〰⁓∼" else "-" if char == "−" or category(char) == "Pd" else char
                   for char in text)
    text = SPACED_NUMERIC_CONNECTOR.sub(r"\1", text)
    text = SPACED_NUMERIC_SIGN.sub(r"\1", text)
    result = []
    discarded_separator = False
    for index, char in enumerate(text):
        is_separator = char.isspace() or char in ".-+~/:" or category(char).startswith("P")
        if is_separator and not NUMERIC_MARK.match(text, index):
            discarded_separator = True
            continue
        if discarded_separator and result and result[-1].isdecimal() and NUMERIC_START.match(text, index):
            result.append(" ")
        result.append(char)
        discarded_separator = False
    return "".join(result)


def _srt_seconds(fields: tuple[str, ...]) -> float:
    hours, minutes, seconds, milliseconds = map(int, fields)
    return hours * 3600 + minutes * 60 + seconds + milliseconds / 1000


def parse_srt(content: str) -> list[Segment]:
    """Read SRT cues, including multiline text and optional cue numbers."""
    content = content.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not content:
        return []
    segments = []
    for index, block in enumerate(re.split(r"\n(?:[ \t]*\n)+", content), 1):
        lines = block.strip().split("\n")
        if lines[0].strip().isascii() and lines[0].strip().isdigit():
            lines = lines[1:]
        timing = SRT_TIMING.fullmatch(lines[0]) if lines else None
        if timing is None:
            raise ValueError(f"SRT 第 {index} 段时间行无效")
        if any(SRT_BODY_TIMING.search(line) for line in lines[1:]):
            raise ValueError(f"SRT 第 {index} 段正文含时码箭头，检查 cue 之间的空行")
        start, end = _srt_seconds(timing.groups()[:4]), _srt_seconds(timing.groups()[4:])
        segments.append(Segment(start, end, "\n".join(lines[1:]).strip()))
    _validate_segments(segments)
    return segments


def is_nonnegative_number(value: object) -> bool:
    return (type(value) is int and value >= 0
            or type(value) is float and math.isfinite(value) and value >= 0)


def seconds_to_microseconds(seconds: int | float) -> int:
    """Round nonnegative seconds to the nearest microsecond using integer arithmetic."""
    numerator, denominator = seconds.as_integer_ratio()
    return (numerator * 1_000_000 + denominator // 2) // denominator


def _validate_segments(segments: list[Segment]) -> None:
    previous_start = 0
    for index, segment in enumerate(segments, 1):
        if not (is_nonnegative_number(segment.start) and is_nonnegative_number(segment.end)
                and previous_start <= segment.start <= segment.end and isinstance(segment.text, str)):
            raise ValueError(f"第 {index} 段须有有效的起止秒数和文本，并按开始时间排列")
        previous_start = segment.start


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _transcript_duration(segments: list[Segment], duration: float | None = None) -> float:
    last_end = max((segment.end for segment in segments), default=0)
    if duration is None:
        return last_end
    if not is_nonnegative_number(duration) or duration < last_end:
        raise ValueError("duration 须为有效秒数且覆盖所有段")
    return duration


def load_transcript(path: str | Path) -> tuple[list[Segment], float]:
    """Return the timed transcript and the media duration when supplied."""
    path = Path(path)
    if path.suffix.lower() == ".srt":
        segments = parse_srt(path.read_text(encoding="utf-8-sig"))
        return segments, _transcript_duration(segments)

    data = read_json(path)
    rows = data.get("segments") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError("Whisper JSON 须含 segments 数组")
    segments = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not {"start", "end", "text"} <= row.keys():
            raise ValueError(f"Whisper JSON 第 {index} 段缺少 start、end 或 text")
        segments.append(Segment(row["start"], row["end"], row["text"]))
    _validate_segments(segments)
    return segments, _transcript_duration(segments, data.get("duration"))


def _run_findings(segments: list[Segment], keys: list[str], minimum: int, max_run_gap_s: float) -> list[dict]:
    findings = []
    start = 0
    previous = ""
    max_gap_us = seconds_to_microseconds(max_run_gap_s)

    def flush(stop: int) -> None:
        if previous and stop - start >= minimum:
            findings.append({
                "first_index": start,
                "last_index": stop - 1,
                "start": segments[start].start,
                "end": max(segment.end for segment in segments[start:stop]),
                "count": stop - start,
                "text": segments[start].text,
            })

    for index, key in enumerate(keys):
        if key != previous or (
            index > 0
            and seconds_to_microseconds(segments[index].start) - seconds_to_microseconds(segments[index - 1].end)
            > max_gap_us
        ):
            flush(index)
            start, previous = index, key
    flush(len(segments))
    return findings


def _mask_medical_forwarding(clause: str) -> str:
    if PROMOTIONAL_WORDS.search(clause):
        return clause
    # Stop the recipient search at the next forwarding action in the clause.
    parts = clause.split("转发")
    pieces = [parts[0]]
    for before, after in zip(parts, parts[1:]):
        medical = FORWARDING_CONTEXT.match("转发" + after) and (
            MEDICAL_RECIPIENT.match(after) or (
                CONSULTATION_CONTEXT.search(before) and CONSULTATION_RECIPIENT.match(after)
            )
        )
        pieces.extend((" " if medical else "转发", after))
    return "".join(pieces)


def _pollution_terms(text: str) -> list[str]:
    clauses = POLLUTION_CLAUSE_BREAK.split(SRT_STYLE.sub("", text))
    searchable = "\n".join(norm(clause) for clause in clauses)
    terms = [term for term in POLLUTION_TERMS if term in searchable]
    # Commas can interrupt a forwarding phrase but always end the recipient search.
    forwarding_text = "\n".join(
        "".join(_mask_medical_forwarding(norm(part)) for part in FORWARDING_CLAUSE_BREAK.split(clause))
        for clause in clauses
    )
    forwarding = FORWARDING_CONTEXT.search(forwarding_text)
    if forwarding is not None:
        terms.append(forwarding[0])
    for pattern in POLLUTION_CONTEXTS:
        match = pattern.search(searchable)
        if match and match[0] not in terms:
            terms.append(match[0])
    return terms


def audit_segments(
    segments: list[Segment], glossary: dict[str, str] | None = None, *, duration: float | None = None,
    max_run_gap_s: float = DEFAULT_MAX_RUN_GAP_S,
) -> dict:
    """Report detections and advisories without editing any transcript."""
    if glossary is None:
        glossary = {}
    if not isinstance(glossary, dict) or any(
        not isinstance(wrong, str) or not wrong.strip() or not isinstance(right, str) or not right.strip()
        for wrong, right in glossary.items()
    ):
        raise ValueError("专名表须为 {错词: 正词} 的 JSON 对象，词条不能为空")
    if not is_nonnegative_number(max_run_gap_s):
        raise ValueError("max_run_gap_s 须为非负秒数")
    _validate_segments(segments)
    duration = _transcript_duration(segments, duration)

    normalized = [norm(segment.text) for segment in segments]
    filler_keys = ["filler" if 1 <= len(text) <= 2 and FILLERS.issuperset(text) else "" for text in normalized]
    hallucinations = {
        "A": _run_findings(segments, filler_keys, 5, max_run_gap_s),
        "B": [],
        "C": _run_findings(segments, normalized, 10, max_run_gap_s),
    }
    warnings = {"orphans": [], "glossary": []}

    def context(index: int) -> dict | None:
        if 0 <= index < len(segments):
            return {"index": index, **asdict(segments[index])}
        return None

    for index, (segment, short_text) in enumerate(zip(segments, normalized)):
        if segment.start <= EDGE_SECONDS or segment.start >= duration - EDGE_SECONDS:
            terms = _pollution_terms(segment.text)
            if terms:
                hallucinations["B"].append({**context(index), "terms": terms})
        if len(short_text) == 1 and short_text.isalnum():
            warnings["orphans"].append({
                **context(index),
                "previous": context(index - 1),
                "next": context(index + 1),
            })
        for wrong, right in glossary.items():
            count = segment.text.count(wrong)
            if count:
                warnings["glossary"].append({**context(index), "wrong": wrong, "suggestion": right, "count": count})

    return {
        "pass": not any(hallucinations.values()),
        "duration_s": duration,
        "segment_count": len(segments),
        "hallucinations": hallucinations,
        "warnings": warnings,
    }


def write_report(report: dict, out: Path | None, inputs: list[Path]) -> None:
    """Publish complete UTF-8 JSON, preserving any source input."""
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if out is None:
        sys.stdout.write(payload)
        return
    if any(out.resolve() == source.resolve() or (out.exists() and out.samefile(source)) for source in inputs):
        raise ValueError("--out 不能指向输入文件")
    handle = NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=out.parent, delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(payload)
        temporary.replace(out)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcript", type=Path, help="Whisper JSON 或 SRT")
    parser.add_argument("--glossary", type=Path)
    parser.add_argument("--max-run-gap", type=float, default=DEFAULT_MAX_RUN_GAP_S,
                        help="A/C 类循环的最大相邻段间隔（秒，默认 5.0）")
    parser.add_argument("--out", type=Path, help="省略时将 JSON 写到标准输出")
    parser.add_argument("--allow-warnings", action="store_true", help="发现幻觉时仍返回 0，报告保留失败状态")
    args = parser.parse_args(argv)
    try:
        segments, duration = load_transcript(args.transcript)
        glossary = read_json(args.glossary) if args.glossary else {}
        if not isinstance(glossary, dict):
            raise ValueError("专名表须为 {错词: 正词} 的 JSON 对象")
        report = audit_segments(segments, glossary, duration=duration, max_run_gap_s=args.max_run_gap)
        inputs = [args.transcript, args.glossary] if args.glossary else [args.transcript]
        write_report(report, args.out, inputs)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    return 0 if report["pass"] or args.allow_warnings else 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
