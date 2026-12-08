"""Verify rough-cut ASR evidence and issue a receipt bound to the plan."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from unicodedata import east_asian_width

if __package__:
    from .asr_audit import Segment, is_nonnegative_number, norm, parse_srt, read_json, write_report
else:
    from asr_audit import Segment, is_nonnegative_number, norm, parse_srt, read_json, write_report


DEFAULT_CAPTION_HARD_LIMIT = 13
DEFAULT_MAX_GAP_S = 0.8
GAP_TOLERANCE_S = 0.1


def caption_width(text: str) -> float:
    """Count full-width glyphs as one cell and half-width glyphs as half."""
    return sum(2 if east_asian_width(char) in {"F", "W", "A"} else 1 for char in text) / 2


def _read_asr(path: Path) -> tuple[str, list[Segment]]:
    content = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".srt":
        segments = parse_srt(content)
        return norm("".join(segment.text for segment in segments)), segments
    return norm(content), []


def _phrases(cut: dict, key: str) -> list[str]:
    phrases = cut.get(key, [])
    if not isinstance(phrases, list) or any(not isinstance(phrase, str) or not norm(phrase) for phrase in phrases):
        raise ValueError(f"{key} 须为包含有效文本的短语数组")
    return phrases


def _check_phrases(cut: dict, name: str, primary: str, secondary: str | None, receipt: dict) -> None:
    for rule in ("must_present", "must_absent"):
        for phrase in _phrases(cut, rule):
            needle = norm(phrase)
            primary_found = needle in primary
            secondary_found = None if secondary is None else needle in secondary
            heard = primary_found or secondary_found is True
            if rule == "must_present" and not heard:
                receipt["fails"].append(f"{name} · 该在的话没听到「{phrase}」")
            if rule == "must_absent" and heard:
                receipt["fails"].append(f"{name} · 该删的话还在「{phrase}」")
            if secondary_found is not None and primary_found != secondary_found:
                receipt["disagreements"].append({
                    "cut": name, "rule": rule, "phrase": phrase,
                    "primary_found": primary_found, "secondary_found": secondary_found,
                })
                if rule == "must_present":
                    source = "主" if primary_found else "副"
                    receipt["notes"].append(f"{name} · 「{phrase}」仅{source}识别听到，请人工复听")


def _note_gaps(segments: list[Segment], max_gap_s: float, label: str, notes: list[str]) -> None:
    previous_end = None
    for segment in segments:
        if not segment.text.strip():
            continue
        if previous_end is not None:
            gap = round(segment.start - previous_end, 3)
            if round(gap - GAP_TOLERANCE_S, 3) > max_gap_s:
                notes.append(f"{label} · SRT 空档 {previous_end:.3f}–{segment.start:.3f}s"
                             f"（{gap:.3f}s），请人工复听")
            previous_end = max(previous_end, segment.end)
        else:
            previous_end = segment.end


def _frame(record: dict, key: str) -> int:
    value = record.get(key)
    if type(value) is not int:
        raise ValueError(f"{key} 须为整数帧或整数段索引")
    return value


def _check_captions(data: dict, limit: float, name: str, fails: list[str]) -> None:
    if not isinstance(data, dict) or any(not isinstance(data.get(key), list) for key in ("normal", "segments_tl")):
        raise ValueError("字幕 JSON 须含 normal 和 segments_tl 数组")
    timeline = []
    for segment in data["segments_tl"]:
        if not isinstance(segment, dict):
            raise ValueError("segments_tl 的条目须为对象")
        start, end = _frame(segment, "tl_in_f"), _frame(segment, "tl_out_f")
        if not 0 <= start < end:
            raise ValueError("视频段须满足 0 <= tl_in_f < tl_out_f")
        timeline.append((start, end))

    for index, card in enumerate(data["normal"], 1):
        if not isinstance(card, dict) or not isinstance(card.get("text"), str):
            raise ValueError(f"第 {index} 张字幕须含文本")
        text = card["text"]
        label = f"{name} · 字幕 {index}「{text}」"
        actual_width = caption_width(text)
        if actual_width > limit:
            fails.append(f"{label} 超宽（{actual_width:g} > {limit:g}）")
        si, sf, ef = _frame(card, "si"), _frame(card, "sf"), _frame(card, "ef")
        if not 0 <= si < len(timeline):
            fails.append(f"{label} 的 si={si} 找不到所属视频段")
            continue
        tl_in, tl_out = timeline[si]
        if not tl_in <= sf < ef <= tl_out:
            fails.append(f"{label} 越过视频切点或帧范围无效（[{sf}, {ef}]，所属段 [{tl_in}, {tl_out}]）")


def verify_plan(
    plan_path: Path, asr_primary: list[Path], asr_secondary: list[Path] | None = None,
    captions_json: list[Path] | None = None,
) -> dict:
    """Verify one evidence set per cut in plan order and hash the plan bytes read."""
    raw_plan = plan_path.read_bytes()
    plan = json.loads(raw_plan.decode("utf-8-sig"))
    cuts = plan.get("cuts") if isinstance(plan, dict) else None
    if not isinstance(cuts, list) or not cuts or any(not isinstance(cut, dict) for cut in cuts):
        raise ValueError("plan.json 须含非空的 cuts 对象数组")
    for label, paths in (("主识别", asr_primary), ("副识别", asr_secondary), ("字幕", captions_json)):
        if paths is not None and len(paths) != len(cuts):
            raise ValueError(f"{label}须按 cuts 顺序提供 {len(cuts)} 个文件")

    receipt = {"plan_sha256": hashlib.sha256(raw_plan).hexdigest(), "fails": [], "notes": [], "disagreements": []}
    for index, cut in enumerate(cuts):
        name = f"粗剪 {index + 1}"
        if isinstance(cut.get("name"), str) and cut["name"].strip():
            name += f"「{cut['name']}」"
        limit = cut.get("caption_hard_limit", plan.get("caption_hard_limit", DEFAULT_CAPTION_HARD_LIMIT))
        max_gap_s = cut.get("max_gap_s", plan.get("max_gap_s", DEFAULT_MAX_GAP_S))
        if not is_nonnegative_number(limit) or limit == 0 or not is_nonnegative_number(max_gap_s):
            raise ValueError(f"{name} · caption_hard_limit 须为正数，max_gap_s 须为非负数")
        primary, primary_segments = _read_asr(asr_primary[index])
        secondary, secondary_segments = _read_asr(asr_secondary[index]) if asr_secondary else (None, [])
        _check_phrases(cut, name, primary, secondary, receipt)
        _note_gaps(primary_segments, max_gap_s, f"{name} 主识别", receipt["notes"])
        _note_gaps(secondary_segments, max_gap_s, f"{name} 副识别", receipt["notes"])
        if captions_json:
            _check_captions(read_json(captions_json[index]), limit, name, receipt["fails"])

    receipt["pass"] = not receipt["fails"]
    receipt["timestamp_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return receipt


def check_receipt(plan_path: Path, receipt_path: Path) -> bool:
    """Accept a passing receipt only for the exact plan content it checked."""
    receipt = read_json(receipt_path)
    return (isinstance(receipt, dict) and receipt.get("pass") is True
            and receipt.get("plan_sha256") == hashlib.sha256(plan_path.read_bytes()).hexdigest())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    verify = commands.add_parser("verify", help="核验粗剪识别证据并生成回执")
    verify.add_argument("plan", type=Path)
    verify.add_argument("asr_primary", type=Path, nargs="+", help="按 cuts 顺序提供主识别文本或 SRT")
    verify.add_argument("--asr-secondary", type=Path, nargs="+", help="按相同顺序提供独立副识别")
    verify.add_argument("--captions-json", type=Path, nargs="+", help="按相同顺序提供字幕计划")
    verify.add_argument("--out", type=Path, help="省略时将 JSON 写到标准输出")
    check = commands.add_parser("check-receipt", help="核验回执通过状态和计划哈希")
    check.add_argument("plan", type=Path)
    check.add_argument("receipt", type=Path)
    args = parser.parse_args(argv)

    try:
        if args.command == "check-receipt":
            if check_receipt(args.plan, args.receipt):
                return 0
            print("回执须为通过状态，且 plan_sha256 须与当前计划一致", file=sys.stderr)
            return 1
        receipt = verify_plan(args.plan, args.asr_primary, args.asr_secondary, args.captions_json)
        inputs = [args.plan, *args.asr_primary, *(args.asr_secondary or []), *(args.captions_json or [])]
        write_report(receipt, args.out, inputs)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    return 0 if receipt["pass"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
