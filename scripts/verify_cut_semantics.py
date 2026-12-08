"""Verify rough-cut ASR evidence and issue a receipt bound to the plan."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from unicodedata import category, east_asian_width, normalize

if __package__:
    from .asr_audit import (
        Segment, is_nonnegative_number, norm, parse_srt, read_json,
        seconds_to_microseconds, write_report,
    )
else:
    from asr_audit import (
        Segment, is_nonnegative_number, norm, parse_srt, read_json,
        seconds_to_microseconds, write_report,
    )


DEFAULT_CAPTION_HARD_LIMIT = 13
DEFAULT_MAX_GAP_S = 0.8
GAP_TOLERANCE_S = 0.1
RECEIPT_SCHEMA_VERSION = 2
NUM_BOUND = r"[\d./:+\-~]"
EVIDENCE_LABELS = {"primary": "主识别", "secondary": "副识别", "captions": "字幕"}
EVIDENCE_KEYS = {"primary": "asr_primary", "secondary": "asr_secondary", "captions": "captions_json"}
MULTICUT_OWNERSHIP_HINT = "多期校验请在 plan.json 逐期绑定证据路径或在文件名中携带 cut id"
HANGUL_FOLLOWS = {"L": {"L", "V", "LV", "LVT"}, "LV": {"V", "T"}, "V": {"V", "T"},
                  "LVT": {"T"}, "T": {"T"}}


def _hangul_type(char: str) -> str:
    code = ord(char)
    if 0x1100 <= code <= 0x115F or 0xA960 <= code <= 0xA97C:
        return "L"
    if 0x1160 <= code <= 0x11A7 or 0xD7B0 <= code <= 0xD7C6:
        return "V"
    if 0x11A8 <= code <= 0x11FF or 0xD7CB <= code <= 0xD7FB:
        return "T"
    if 0xAC00 <= code <= 0xD7A3:
        return "LVT" if (code - 0xAC00) % 28 else "LV"
    return ""


def visual_width(text: str) -> float:
    """Measure caption cells, grouping common combining and emoji sequences."""
    total = cluster = 0.0
    base = ""
    join_emoji = False
    previous_hangul = ""
    has_visible_base = False
    for char in normalize("NFC", text):
        kind = category(char)
        hangul = _hangul_type(char)
        join_hangul = hangul in HANGUL_FOLLOWS.get(previous_hangul, ())
        previous_hangul = hangul
        emoji_base = bool(base) and category(base) == "So"
        if char == "\u200d":
            join_emoji = emoji_base
        elif (char == "\u20e3" and base and base in "0123456789#*") or (char == "\ufe0f" and emoji_base):
            cluster = 1.0
        elif kind in {"Cc", "Cf", "Mc", "Mn", "Me"} or (emoji_base and "🏻" <= char <= "🏿"):
            continue
        else:
            has_visible_base |= not char.isspace()
            if join_hangul or (join_emoji and kind == "So"):
                cluster = 1.0
            else:
                total += cluster
                cluster = 1.0 if east_asian_width(char) in {"F", "W", "A"} else 0.5
            base = char
            join_emoji = False
    return total + cluster if has_visible_base else 0.0


caption_width = visual_width


def _asr_chunks(path: Path, raw: bytes, max_gap_s: float, label: str, notes: list[str]) -> list[str]:
    content = raw.decode("utf-8-sig")
    if path.suffix.lower() == ".srt":
        return _srt_chunks(parse_srt(content), max_gap_s, label, notes)
    normalized = norm(content)
    return [normalized] if normalized else []


def _phrases(cut: dict, key: str) -> list[str]:
    phrases = cut.get(key, [])
    if not isinstance(phrases, list) or any(not isinstance(phrase, str) or not norm(phrase) for phrase in phrases):
        raise ValueError(f"{key} 须为包含有效文本的短语数组")
    return phrases


def contains_phrase(text: str, phrase: str) -> bool:
    """Match normalized text without treating part of a number as a whole dose."""
    if not phrase:
        return False
    start = rf"(?<!{NUM_BOUND})" if re.match(r"[\d.]", phrase) else ""
    end = rf"(?!{NUM_BOUND})" if re.fullmatch(r"\d", phrase[-1]) else ""
    return re.search(start + re.escape(phrase) + end, text) is not None


def _check_phrases(cut: dict, name: str, primary: list[str], secondary: list[str] | None, receipt: dict) -> None:
    for rule in ("must_present", "must_absent"):
        for phrase in _phrases(cut, rule):
            needle = norm(phrase)
            primary_found = any(contains_phrase(chunk, needle) for chunk in primary)
            secondary_found = None if secondary is None else any(contains_phrase(chunk, needle) for chunk in secondary)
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


def _srt_cue_separator(prev_raw: str, next_raw: str) -> str:
    previous, following = prev_raw.rstrip(), next_raw.lstrip()
    if re.search(r"\d[-–—－~〜～/:]$", previous) and re.match(r"\d", following):
        return ""
    if re.search(r"\d$", previous) and re.match(r"(?:[.．]|[-−‑–—－~〜～/:][.．]?)\d", following):
        return ""
    return " "


def _srt_chunks(segments: list[Segment], max_gap_s: float, label: str, notes: list[str]) -> list[str]:
    chunks = []
    current = []
    covered_end = None
    max_gap_us = seconds_to_microseconds(max_gap_s)
    review_gap_us = max_gap_us + seconds_to_microseconds(GAP_TOLERANCE_S)
    for segment in segments:
        if not norm(segment.text):
            continue
        if covered_end is not None:
            gap_us = seconds_to_microseconds(segment.start) - seconds_to_microseconds(covered_end)
            if gap_us > review_gap_us:
                notes.append(f"{label} · SRT 空档 {covered_end:.3f}–{segment.start:.3f}s"
                             f"（{gap_us / 1_000_000:.3f}s），请人工复听")
            if gap_us > max_gap_us:
                chunks.append(norm("".join(current)))
                current = []
        if current:
            current.append(_srt_cue_separator(current[-1], segment.text))
        current.append(segment.text)
        covered_end = segment.end if covered_end is None else max(covered_end, segment.end)
    chunks.append(norm("".join(current)))
    return [chunk for chunk in chunks if chunk]


def _frame(record: dict, key: str) -> int:
    value = record.get(key)
    if type(value) is not int:
        raise ValueError(f"{key} 须为整数帧或整数段索引")
    return value


def _check_captions(data: dict, limit: float, name: str, fails: list[str]) -> None:
    if not isinstance(data, dict) or any(not isinstance(data.get(key), list) for key in ("normal", "segments_tl")):
        raise ValueError("字幕 JSON 须含 normal 和 segments_tl 数组")
    if not data["segments_tl"]:
        fails.append(f"{name} · empty captions evidence（segments_tl 为空）")
    timeline = []
    for segment in data["segments_tl"]:
        if not isinstance(segment, dict):
            raise ValueError("segments_tl 的条目须为对象")
        start, end = _frame(segment, "tl_in_f"), _frame(segment, "tl_out_f")
        if not 0 <= start < end:
            raise ValueError("视频段须满足 0 <= tl_in_f < tl_out_f")
        timeline.append((start, end))

    has_visible_text = False
    for index, card in enumerate(data["normal"], 1):
        if not isinstance(card, dict) or not isinstance(card.get("text"), str):
            raise ValueError(f"第 {index} 张字幕须含文本")
        text = card["text"]
        label = f"{name} · 字幕 {index}「{text}」"
        actual_width = visual_width(text)
        has_visible_text |= actual_width > 0
        if actual_width > limit:
            fails.append(f"{label} 超宽（{actual_width:g} > {limit:g}）")
        si, sf, ef = _frame(card, "si"), _frame(card, "sf"), _frame(card, "ef")
        if not 0 <= si < len(timeline):
            fails.append(f"{label} 的 si={si} 找不到所属视频段")
            continue
        tl_in, tl_out = timeline[si]
        if not tl_in <= sf < ef <= tl_out:
            fails.append(f"{label} 越过视频切点或帧范围无效（[{sf}, {ef}]，所属段 [{tl_in}, {tl_out}]）")
    if not has_visible_text:
        fails.append(f"{name} · empty captions evidence（normal 无可见文字）")


def _cut_ids(cuts: list[dict]) -> list[str | int | None]:
    ids = []
    seen = set()
    for cut in cuts:
        cut_id = cut.get("id", cut.get("cut_id"))
        if cut_id is not None:
            if not (type(cut_id) is int or isinstance(cut_id, str) and cut_id.strip()):
                raise ValueError("cut 的 id 或 cut_id 须为非空字符串或整数")
            key = str(cut_id).casefold()
            if key in seen:
                raise ValueError(f"cut id 重复：{cut_id}")
            seen.add(key)
        ids.append(cut_id)
    return ids


def _check_evidence_id(
    paths: tuple[Path, ...], index: int, ids: list[str | int | None], label: str, *, required: bool,
) -> None:
    keys = {str(cut_id).casefold(): i for i, cut_id in enumerate(ids) if cut_id is not None}
    identified = False
    for path in paths:
        stem = path.stem.casefold()
        if stem in keys:
            matches = {keys[stem]}
        else:
            matches = {i for key, i in keys.items() if re.search(rf"(?<![^\W_]){re.escape(key)}(?![^\W_])", stem)}
        other = matches - {index}
        if other:
            names = ", ".join(str(ids[i]) for i in sorted(other))
            raise ValueError(f"{label}文件 {path.name} 命中其他 cut id：{names}")
        identified |= index in matches
    if required and not identified:
        raise ValueError(f"{label}文件 {paths[0].name} 归属不明。{MULTICUT_OWNERSHIP_HINT}")


def _bind_evidence(plan_path: Path, cuts: list[dict], ids: list[str | int | None], groups: dict) -> list[dict]:
    seen: dict[tuple[int, int], tuple[int, str]] = {}
    all_cuts_identified = None not in ids
    for role, paths in groups.items():
        if paths is not None and len(paths) != len(cuts):
            raise ValueError(f"{EVIDENCE_LABELS[role]}须按 cuts 顺序提供 {len(cuts)} 个文件")

    bindings = []
    for index, cut in enumerate(cuts):
        files = {}
        for role, paths in groups.items():
            label = f"粗剪 {index + 1} · {EVIDENCE_LABELS[role]}"
            key = EVIDENCE_KEYS[role]
            value = cut.get(key)
            supplied = paths[index] if paths is not None else None
            if value is not None:
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"{label} · {key} 须为非空路径")
                path = plan_path.parent / value
            else:
                path = supplied
            files[role] = path.absolute() if path is not None else None
            if path is None:
                if role == "primary":
                    raise ValueError(f"{label}缺少证据文件")
                continue
            real_path = Path(os.path.realpath(path, strict=True))
            if value is not None and supplied is not None and real_path != Path(os.path.realpath(supplied, strict=True)):
                raise ValueError(f"{label}命令行路径与计划绑定不一致")
            stat = os.stat(real_path)
            identity = (stat.st_dev, stat.st_ino)
            previous_index, previous_role = seen.setdefault(identity, (index, role))
            if previous_index != index:
                raise ValueError(f"{label}证据文件跨期重复：{real_path}")
            if previous_role == "primary" and role == "secondary":
                raise ValueError(f"粗剪 {index + 1} · 主识别与副识别指向同一文件")
            if len(cuts) > 1:
                if value is None and not all_cuts_identified:
                    raise ValueError(f"{label} · 计划中有 cut 缺少 id 或 cut_id。{MULTICUT_OWNERSHIP_HINT}")
                named_paths = (path, real_path)
                if supplied is not None and supplied != path:
                    named_paths += (supplied,)
                _check_evidence_id(named_paths, index, ids, label, required=value is None)
        bindings.append(files)
    return bindings


def verify_plan(
    plan_path: Path, asr_primary: list[Path] | None = None, asr_secondary: list[Path] | None = None,
    captions_json: list[Path] | None = None,
) -> dict:
    """Verify each cut and record the hashes of the exact evidence bytes read."""
    raw_plan = plan_path.read_bytes()
    plan = json.loads(raw_plan.decode("utf-8-sig"))
    cuts = plan.get("cuts") if isinstance(plan, dict) else None
    if not isinstance(cuts, list) or not cuts or any(not isinstance(cut, dict) for cut in cuts):
        raise ValueError("plan.json 须含非空的 cuts 对象数组")
    ids = _cut_ids(cuts)
    bindings = _bind_evidence(plan_path, cuts, ids, {
        "primary": asr_primary, "secondary": asr_secondary, "captions": captions_json,
    })

    receipt = {"schema_version": RECEIPT_SCHEMA_VERSION, "plan_sha256": hashlib.sha256(raw_plan).hexdigest(),
               "fails": [], "notes": [],
               "disagreements": [], "cuts": []}
    for index, cut in enumerate(cuts):
        name = f"粗剪 {index + 1}"
        if isinstance(cut.get("name"), str) and cut["name"].strip():
            name += f"「{cut['name']}」"
        limit = cut.get("caption_hard_limit", plan.get("caption_hard_limit", DEFAULT_CAPTION_HARD_LIMIT))
        max_gap_s = cut.get("max_gap_s", plan.get("max_gap_s", DEFAULT_MAX_GAP_S))
        if not is_nonnegative_number(limit) or limit == 0 or not is_nonnegative_number(max_gap_s):
            raise ValueError(f"{name} · caption_hard_limit 须为正数，max_gap_s 须为非负数")
        binding = {"cut_index": index, "cut_id": ids[index]}
        asr = {}
        for role, path in bindings[index].items():
            raw = path.read_bytes() if path is not None else None
            binding[f"{role}_path"] = str(path) if path is not None else None
            binding[f"{role}_sha256"] = hashlib.sha256(raw).hexdigest() if raw is not None else None
            if raw is None:
                continue
            label = f"{name} {EVIDENCE_LABELS[role]}"
            if role == "captions":
                _check_captions(json.loads(raw.decode("utf-8-sig")), limit, name, receipt["fails"])
            else:
                asr[role] = _asr_chunks(path, raw, max_gap_s, label, receipt["notes"])
                if not asr[role]:
                    receipt["fails"].append(f"{label} · empty ASR evidence（归一化后无文本）")
        _check_phrases(cut, name, asr["primary"], asr.get("secondary"), receipt)
        receipt["cuts"].append(binding)

    receipt["pass"] = not receipt["fails"]
    receipt["timestamp_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return receipt


def check_receipt(plan_path: Path, receipt_path: Path) -> bool:
    """Check a passing v2 receipt against the current plan and evidence bytes."""
    receipt = read_json(receipt_path)
    raw_plan = plan_path.read_bytes()
    if (not isinstance(receipt, dict) or type(receipt.get("schema_version")) is not int
            or receipt["schema_version"] != RECEIPT_SCHEMA_VERSION or receipt.get("pass") is not True
            or receipt.get("plan_sha256") != hashlib.sha256(raw_plan).hexdigest()):
        return False
    plan = json.loads(raw_plan.decode("utf-8-sig"))
    cuts = plan.get("cuts") if isinstance(plan, dict) else None
    records = receipt.get("cuts")
    if (not isinstance(cuts, list) or not cuts or any(not isinstance(cut, dict) for cut in cuts)
            or not isinstance(records, list) or len(records) != len(cuts)):
        return False

    try:
        ids = _cut_ids(cuts)
        groups = {role: [] for role in EVIDENCE_KEYS}
        for index, (cut, record, cut_id) in enumerate(zip(cuts, records, ids)):
            if (not isinstance(record, dict) or type(record.get("cut_index")) is not int
                    or record["cut_index"] != index or "cut_id" not in record
                    or type(record["cut_id"]) is not type(cut_id) or record["cut_id"] != cut_id):
                return False
            for role, key in EVIDENCE_KEYS.items():
                path = record.get(f"{role}_path")
                digest = record.get(f"{role}_sha256")
                if path is None:
                    if role == "primary" or cut.get(key) is not None or digest is not None:
                        return False
                    groups[role].append(None)
                elif isinstance(path, str) and Path(path).is_absolute() and isinstance(digest, str):
                    groups[role].append(Path(path))
                else:
                    return False

        _bind_evidence(plan_path, cuts, ids, groups)
        for role, paths in groups.items():
            for path, record in zip(paths, records):
                if path is not None and hashlib.sha256(path.read_bytes()).hexdigest() != record[f"{role}_sha256"]:
                    return False
    except (ValueError, OSError):
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    verify = commands.add_parser("verify", help="核验粗剪识别证据并生成回执")
    verify.add_argument("plan", type=Path)
    verify.add_argument("asr_primary", type=Path, nargs="*", help="按 cuts 顺序提供主识别文本或 SRT，亦可在计划中绑定")
    verify.add_argument("--asr-secondary", type=Path, nargs="+", help="按相同顺序提供独立副识别")
    verify.add_argument("--captions-json", type=Path, nargs="+", help="按相同顺序提供字幕计划")
    verify.add_argument("--out", type=Path, help="省略时将 JSON 写到标准输出")
    check = commands.add_parser("check-receipt", help="核验 v2 回执与当前计划和证据哈希")
    check.add_argument("plan", type=Path)
    check.add_argument("receipt", type=Path)
    args = parser.parse_args(argv)

    try:
        if args.command == "check-receipt":
            if check_receipt(args.plan, args.receipt):
                return 0
            print("回执须为通过的 schema_version=2 回执，且期号、逐期证据绑定、计划及证据 SHA-256 须与当前文件一致",
                  file=sys.stderr)
            return 1
        receipt = verify_plan(args.plan, args.asr_primary or None, args.asr_secondary, args.captions_json)
        inputs = [args.plan]
        for cut in receipt["cuts"]:
            inputs.extend(Path(cut[f"{role}_path"]) for role in EVIDENCE_LABELS if cut[f"{role}_path"] is not None)
        write_report(receipt, args.out, inputs)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    return 0 if receipt["pass"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
