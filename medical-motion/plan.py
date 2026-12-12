"""Plan an approved full narration for Kuaizi AI empty shots (kuaizi_only)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata


MODULE = Path(__file__).resolve().parent


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 重复键：{key}")
        result[key] = value
    return result


def parse_json(value):
    return json.loads(value, object_pairs_hook=unique_object)


def extract_json_object(reply):
    """Skip surrounding prose and consume each decoded container as a whole."""
    decoder = json.JSONDecoder(object_pairs_hook=unique_object)
    found = None
    offset = 0
    for match in re.finditer(r"[\[{]", reply):
        if match.start() < offset:
            continue
        try:
            value, offset = decoder.raw_decode(reply, match.start())
        except json.JSONDecodeError as error:
            # Do not accept a nested object out of a truncated JSON plan.
            if re.match(r'\{\s*"|\[\s*[\[{"]', reply[match.start():]):
                raise ValueError(f"JSON 结构不完整：{error.msg}") from error
            continue
        if isinstance(value, dict):
            if found is not None and value != found:
                raise ValueError("DSH 返回多个不同的顶层 JSON 对象")
            found = value
    if found is None:
        raise ValueError("DSH 未返回顶层 JSON 对象")
    return found


def locate(source, quote):
    """Find one exact passage, allowing whitespace differences in the model reply."""
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("镜头缺少原文引用")
    words = re.findall(r"\S+", quote)
    pattern = r"\s*".join(re.escape(word) for word in words)
    matches = list(re.finditer(pattern, source))
    if len(matches) != 1:
        raise ValueError(f"原文引用必须唯一定位，实际匹配 {len(matches)} 次：{quote[:50]}")
    return matches[0].span()


def worker_plan(source, model=None):
    prompt = f"""你是医疗科普视频 AI 空镜分镜规划者。阅读下面整期已定稿的口播正文，只返回一个 JSON 对象，不加 Markdown 或解释。
JSON 格式：{{"code_shots":[],"kuaizi_shots":[{{"source_sentence":"原文连续片段","summary":"忠实压缩句","anchor":"1–15字单一可视机制或物象","style":"medical3d"}}]}}。
本次仅规划筷子 AI 空镜（kuaizi_shots），code_shots 必须为空数组 []（旧版带背景代码动效已下架停用）。
如有明确适合 3D 医疗机制或温暖写实空景的 AI 空镜，可选少量 kuaizi_shots；写实画面仅限无人物的器械、检查单或环境空景，禁止出现人物。style 仅 medical3d 或 warmReal。
每个 source_sentence 必须是正文中唯一可定位的连续原文，保留原字词、否定、条件、数字和标点；不同镜头的原文范围不能重叠，也不能重复同一片段。
summary 忠实压缩成一个完整句子，可有一个句末标点，小数点保留；anchor 为 1–15 字单一具体可视物象或机制，不含标点或空白。没有合适片段时 kuaizi_shots 可为空数组。
全文如下：
{source}
"""
    worker = Path(os.environ.get("DSH_WORKER_PS1", MODULE.parent / "tools" / "dsh-worker.ps1"))
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(worker), "--stdin"]
    if model:
        command.extend(["--model", model])
    for attempt in range(2):
        result = subprocess.run(command, input=prompt.encode("utf-8"), stdout=subprocess.PIPE,
                                check=True, timeout=900)
        try:
            raw = extract_json_object(result.stdout.decode("utf-8-sig"))
            validate_plan(raw, source)
            return raw
        except ValueError as error:
            if attempt:
                raise
            prompt += f"\n上次计划未通过检查：{error}。请修正后重新返回完整 JSON。\n"


def validate_plan(raw, source):
    if not isinstance(raw, dict) or not isinstance(raw.get("code_shots"), list) or not isinstance(raw.get("kuaizi_shots"), list):
        raise ValueError("分镜计划缺少 code_shots 或 kuaizi_shots 数组")
    if raw["code_shots"]:
        raise ValueError("旧版 code_shots 已停用移除，仅允许规划 kuaizi_shots；code_shots 必须为空数组")
    intervals = []
    ai = []
    for index, shot in enumerate(raw["kuaizi_shots"], 1):
        if not isinstance(shot, dict):
            raise ValueError("AI 空镜格式错误")
        sentence, summary, anchor, style = (shot.get(key) for key in ("source_sentence", "summary", "anchor", "style"))
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError(f"AI 空镜 {index} 缺少 summary")
        summary = summary.strip()
        if summary[-1] in "。！？.!?;；":
            summary = summary[:-1].rstrip()
        if not summary or any(mark in summary for mark in "。！？；!?;\r\n") or any(
            char == "." and (position == 0 or position == len(summary) - 1 or
                             not summary[position - 1].isdigit() or not summary[position + 1].isdigit())
            for position, char in enumerate(summary)
        ):
            raise ValueError(f"AI 空镜 {index} summary 应为单句；仅小数点可在句中")
        if (not isinstance(anchor, str) or not 1 <= len(anchor) <= 15 or
                any(char.isspace() or unicodedata.category(char).startswith("P") for char in anchor)):
            raise ValueError(f"AI 空镜 {index} anchor 应为 1–15 字")
        if style not in ("medical3d", "warmReal"):
            raise ValueError(f"AI 空镜 {index} style 错误")
        start, end = locate(source, sentence)
        intervals.append((start, end))
        ai.append({"source_sentence": source[start:end], "summary": summary, "anchor": anchor.strip(),
                   "style": style, "start": start, "end": end})
    intervals.sort()
    if any(left[1] > right[0] for left, right in zip(intervals, intervals[1:])):
        raise ValueError("分镜引用原文区间重叠或重复")
    return [], ai


def main():
    parser = argparse.ArgumentParser(description="从整期已定稿口播规划筷子 AI 空镜（仅 kuaizi_shots；旧版 code_shots 已停用移除）")
    parser.add_argument("manuscript", type=Path, help="整期已定稿正文 UTF-8 文件")
    parser.add_argument("output", type=Path, help="本期工作区输出目录")
    parser.add_argument("--plan-only", action="store_true", help="仅保存分镜计划（默认行为，保留以兼容旧命令）")
    parser.add_argument("--resume", action="store_true", help="校验已有 storyboard.json（拦截含旧版 code_shots 的旧计划）")
    parser.add_argument("--kuaizi-only", action="store_true", help="仅规划筷子 AI 空镜（默认模式）")
    parser.add_argument("--mixed", action="store_true", help="[已弃用] 旧版混合规划开关；自动按 --kuaizi-only 执行")
    parser.add_argument("--model", default=os.environ.get("DSH_PLAN_MODEL"))
    args = parser.parse_args()
    if args.mixed:
        print("[DEPRECATED] 旧版 code_shots 已停用移除：--mixed 将按 --kuaizi-only 执行，仅输出 kuaizi_shots（AI 空镜）计划。", file=sys.stderr)
    source = args.manuscript.read_text(encoding="utf-8-sig").strip()
    if not source:
        parser.error("整稿为空")
    output = args.output.resolve()
    plan_path = output / "storyboard.json"
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    if args.resume:
        plan = parse_json(plan_path.read_text(encoding="utf-8"))
        if plan.get("source_sha256") != digest:
            raise ValueError("正文与已保存分镜计划不一致，不能续跑")
        if plan.get("schema_version") not in (1, 2):
            raise ValueError("不支持的分镜计划版本")
        if plan.get("code_shots") or plan.get("mode") == "legacy_code_shots":
            raise ValueError("该分镜计划包含已停用的旧版 code_shots，已禁止续跑")
        mixed = bool(plan.get("mixed")) or plan.get("mode") == "kuaizi_only"
        if not mixed and plan.get("kuaizi_shots"):
            raise ValueError("分镜计划未开启 mixed / kuaizi_only，不能包含 AI 空镜")
        codes, ai = validate_plan(plan, source)
        if codes != plan["code_shots"] or ai != plan["kuaizi_shots"]:
            raise ValueError("计划引用位置或内容与原文不一致")
        print(plan_path)
        return
    if output.exists():
        parser.error("输出目录已存在；续跑校验请使用 --resume")
    raw = worker_plan(source, args.model)
    codes, ai = validate_plan(raw, source)
    output.mkdir(parents=True)
    plan = {
        "schema_version": 2,
        "mode": "kuaizi_only",
        "source_sha256": digest,
        "mixed": True,
        "code_shots": codes,
        "kuaizi_shots": ai,
    }
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(plan_path)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, json.JSONDecodeError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
