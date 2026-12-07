"""Plan an approved full narration for Kuaizi AI empty shots (default) or legacy code-motion shots (deprecated)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata

import templates
from generate import MODULE, generate_and_render, render_html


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


def worker_plan(source, mixed, model=None, *, kuaizi_only=False):
    if kuaizi_only:
        prompt = f"""你是医疗科普视频 AI 空镜分镜规划者。阅读下面整期已定稿的口播正文，只返回一个 JSON 对象，不加 Markdown 或解释。
JSON 格式：{{"code_shots":[],"kuaizi_shots":[{{"source_sentence":"原文连续片段","summary":"忠实压缩句","anchor":"1–15字单一可视机制或物象","style":"medical3d"}}]}}。
本次仅规划筷子 AI 空镜（kuaizi_shots），code_shots 必须为空数组 []（旧版带背景代码动效已下架停用）。
如有明确适合 3D 医疗机制或温暖写实空景的 AI 空镜，可选少量 kuaizi_shots；写实画面仅限无人物的器械、检查单或环境空景，禁止出现人物。style 仅 medical3d 或 warmReal。
每个 source_sentence 必须是正文中唯一可定位的连续原文，保留原字词、否定、条件、数字和标点；不同镜头的原文范围不能重叠，也不能重复同一片段。
summary 忠实压缩成一个完整句子，可有一个句末标点，小数点保留；anchor 为 1–15 字单一具体可视物象或机制，不含标点或空白。没有合适片段时 kuaizi_shots 可为空数组。
全文如下：
{source}
"""
    else:
        prompt = f"""你是医疗科普视频分镜规划者。阅读下面整期已定稿的口播正文，只返回一个 JSON 对象，不加 Markdown 或解释。
JSON 格式：{{"code_shots":[{{"source_quote":"原文连续片段","template":"checklist","fields":{{"title":"原文短语","items":["原文要点"]}},"seconds":6}}],"kuaizi_shots":[{{"source_sentence":"原文连续片段","summary":"忠实压缩句","anchor":"1–15字单一可视机制或物象","style":"medical3d"}}]}}。
每个 code_shots 优先给出 template 和 fields。fields 均含 title，可选 kicker、index_label。checklist 用 items (1–4)，steps 用 items (2–4)，均可加 sub、foot；compare 用 left_label、left_items、right_label、right_items（每栏 1–3 项）；negation 用 wrong、right，可加 points（1–2）；compare 和 negation 可加 foot；takeaway 用 points（1–3）和 conclusion。列表字段必须是字符串数组。屏显字段逐字取自 source_quote，保留限定词，以 / 标注语义断行，每行至多9个全角字，双栏文字更短。仅五种版式均无法表达时省略 template 和 fields，写 visual_brief 供自由生成。
code_shots 每镜只讲一件事。可选并列列举（2–4 项）、条件或因果链、前后对比、步骤流程、否定结论或原文自带的数量结构。选择最少的必要镜头，可为零。跳过纯铺垫、悬念、自我介绍、号召、合规收束、抽象泛谈、与已有空镜同义或不足 3 秒的段落。seconds 为 3–30 的整数。
visual_brief 只写信息结构：先讲什么关系、再讲什么、最后落到原文哪句。用中文引号逐条标明直接取自原文的屏幕文字，需要断行时用 / 标出语义边界，每行最多 9 个全角字，每镜最多 12 个词块。保留原文的条件、否定、数量、单位和不确定性，不补医学结论。6 秒最多 3 拍，7 秒最多 4 拍。不要写颜色、材质、光影、镜头语言、组件数量、坐标或动效轨迹；由项目视觉规范统一决定。
每个 source_quote/source_sentence 必须是正文中唯一可定位的连续原文，保留原字词、否定、条件、数字和标点；不同镜头的原文范围不能重叠，也不能重复同一片段。不要为了凑镜头数量选抽象泛谈、重复表达或没有可靠视觉映射的句子。
{"如有明确适合 3D 医疗机制或温暖写实空景的 AI 空镜，可选少量 kuaizi_shots；它们只做候选计划，不与代码镜头重叠。写实画面可选无人物的器械、检查单或环境空景。style 仅 medical3d 或 warmReal。summary 忠实压缩成一个完整句子，可有一个句末标点，小数点保留；anchor 为 1–15 字单一具体可视物象或机制，不含标点或空白。可为零。" if mixed else "本次仅做代码动效，kuaizi_shots 必须为空数组。"}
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
            validate_plan(raw, source, True if kuaizi_only else mixed, allow_code_shots=not kuaizi_only)
            return raw
        except ValueError as error:
            if attempt:
                raise
            prompt += f"\n上次计划未通过检查：{error}。请修正后重新返回完整 JSON。\n"


def validate_plan(raw, source, mixed, *, legacy=False, allow_code_shots=False):
    if not isinstance(raw, dict) or not isinstance(raw.get("code_shots"), list) or not isinstance(raw.get("kuaizi_shots"), list):
        raise ValueError("分镜计划缺少 code_shots 或 kuaizi_shots 数组")
    if not allow_code_shots and raw["code_shots"]:
        raise ValueError("旧版 code_shots 已停用（默认关闭），仅允许规划 kuaizi_shots；code_shots 必须为空数组")
    if not mixed and raw["kuaizi_shots"]:
        raise ValueError("未指定 --mixed 时不能规划 AI 空镜")
    intervals = []
    codes, ai = [], []
    for index, shot in enumerate(raw["code_shots"], 1):
        if not isinstance(shot, dict):
            raise ValueError("代码镜头格式错误")
        quote, brief, seconds = (shot.get(key) for key in ("source_quote", "visual_brief", "seconds"))
        start, end = locate(source, quote)
        has_template = "template" in shot or "fields" in shot
        if has_template:
            templates.render_template_html(shot.get("template"), shot.get("fields"), seconds,
                                           source_quote=source[start:end])
        if not has_template or brief is not None:
            if not isinstance(brief, str) or len(brief.strip()) < 20:
                raise ValueError(f"代码镜头 {index} 缺少可执行视觉说明")
            if re.search(r"16\s*[:：/]\s*9|1920\s*[×xX*]\s*1080|横屏", brief):
                raise ValueError(f"代码镜头 {index} 视觉说明误写横屏，应为 9:16、1080×1920")
            if not legacy:
                # A medical label such as “胶囊” can be legitimate on-screen source text.
                directions = re.sub(r'“([^”]+)”|「([^」]+)」|"([^"]+)"',
                                    lambda m: "" if m[m.lastindex].replace("/", "") in quote else m[0], brief)
                if re.search(r"深青|渐变底|胶囊|微光|描边动画|悬浮|发光|色调|摄影|镜头|体积光|景深", directions):
                    raise ValueError(f"代码镜头 {index} 的 visual_brief 写了美术描述，应只写信息结构")
        minimum = 2 if legacy else 3
        if type(seconds) is not int or not minimum <= seconds <= 30:
            raise ValueError(f"代码镜头 {index} 时长应为 {minimum}–30 秒整数")
        intervals.append((start, end))
        codes.append({"id": f"code-{index:02d}", "source_quote": source[start:end], "start": start,
                      "end": end, "seconds": seconds})
        if brief is not None:
            codes[-1]["visual_brief"] = brief.strip()
        if has_template:
            codes[-1].update(template=shot["template"], fields=shot["fields"])
    for index, shot in enumerate(raw["kuaizi_shots"], 1):
        if not isinstance(shot, dict):
            raise ValueError("AI 空镜格式错误")
        sentence, summary, anchor, style = (shot.get(key) for key in ("source_sentence", "summary", "anchor", "style"))
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError(f"AI 空镜 {index} 缺少 summary")
        summary = summary.strip()
        if summary[-1] in "。！？.!?;；":
            summary = summary[:-1].rstrip()
        if not summary or any(mark in summary for mark in "。！？；!?;") or any(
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
    return codes, ai


def main():
    parser = argparse.ArgumentParser(description="从整期已定稿口播规划筷子 AI 空镜（默认）；旧版 code_shots 代码动效已停用")
    parser.add_argument("manuscript", type=Path, help="整期已定稿正文 UTF-8 文件")
    parser.add_argument("output", type=Path, help="本期工作区输出目录")
    parser.add_argument("--plan-only", action="store_true", help="只保存分镜计划，不生成 MP4")
    parser.add_argument("--resume", action="store_true", help="读取已有 storyboard.json 继续生成")
    parser.add_argument("--kuaizi-only", action="store_true", help="仅规划筷子 AI 空镜（默认模式），绝不触发旧版 code_shots 渲染")
    parser.add_argument("--mixed", action="store_true", help="[已弃用] 旧版混合规划开关；默认已收口为仅规划 kuaizi_shots，需搭配 --allow-legacy-code-shots 才含旧版 code_shots")
    parser.add_argument("--allow-legacy-code-shots", action="store_true", help="[已弃用] 显式允许规划或渲染旧版带背景 code_shots 动画")
    parser.add_argument("--model", default=os.environ.get("DSH_PLAN_MODEL"))
    parser.add_argument("--theme", choices=("obsidian", "porcelain", "paper", "kraft", "dark-teal"))
    parser.add_argument("--subtitle-scrim", action="store_true")
    args = parser.parse_args()
    if args.kuaizi_only and args.allow_legacy_code_shots:
        parser.error("--kuaizi-only 与 --allow-legacy-code-shots 不能同时使用")
    kuaizi_only = not args.allow_legacy_code_shots
    if args.allow_legacy_code_shots:
        print("[DEPRECATED] --allow-legacy-code-shots 已弃用：旧版带背景 code_shots 动画已从 DSH 生产下架，请迁移至无背景纯文字排版动效。", file=sys.stderr)
    elif args.mixed:
        print("[DEPRECATED] 旧版 code_shots 已默认关闭：--mixed 将按 --kuaizi-only 执行，仅输出 kuaizi_shots（AI 空镜）计划。", file=sys.stderr)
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
        mixed = bool(plan.get("mixed")) or plan.get("mode") == "kuaizi_only"
        if plan.get("schema_version") not in (1, 2):
            raise ValueError("不支持的分镜计划版本")
        if plan.get("code_shots") and not args.allow_legacy_code_shots:
            raise ValueError("该分镜计划包含已停用的旧版 code_shots；如需强制续跑旧版代码动效渲染，请显式传入 --allow-legacy-code-shots")
        codes, ai = validate_plan(
            plan, source, mixed,
            legacy=plan["schema_version"] == 1,
            allow_code_shots=args.allow_legacy_code_shots,
        )
        if codes != plan["code_shots"] or ai != plan["kuaizi_shots"]:
            raise ValueError("计划引用位置或内容与原文不一致")
    else:
        if output.exists():
            parser.error("输出目录已存在；续跑请使用 --resume")
        mixed = True if kuaizi_only else args.mixed
        raw = worker_plan(source, mixed, args.model, kuaizi_only=kuaizi_only)
        codes, ai = validate_plan(raw, source, mixed, allow_code_shots=args.allow_legacy_code_shots)
        output.mkdir(parents=True)
        plan = {
            "schema_version": 2,
            "mode": "kuaizi_only" if kuaizi_only else "legacy_code_shots",
            "source_sha256": digest,
            "mixed": mixed,
            "code_shots": codes,
            "kuaizi_shots": ai,
        }
        if not kuaizi_only:
            plan["theme"] = args.theme or "obsidian"
            plan["subtitle_scrim"] = args.subtitle_scrim
        plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(plan_path)
    if args.plan_only or kuaizi_only:
        return
    theme = args.theme or plan.get("theme", "obsidian")
    scrim = theme == "porcelain" or (theme in ("paper", "kraft") and
                                    (args.subtitle_scrim or plan.get("subtitle_scrim", False)))
    for shot in codes:
        target = output / shot["id"]
        request_path = output / f"{shot['id']}.request.json"
        request = {key: shot[key] for key in ("source_quote", "start", "end", "visual_brief", "seconds",
                                                   "template", "fields") if key in shot}
        if "template" in shot or theme not in ("obsidian", "dark-teal"):
            request.update(theme=theme, subtitle_scrim=scrim)
        if request_path.exists():
            if parse_json(request_path.read_text(encoding="utf-8")) != request:
                raise ValueError(f"{shot['id']} 方案已变更；旧 HTML/MP4 不能续用，请在新输出目录重新规划")
        elif target.exists():
            raise ValueError(f"{shot['id']} 缺少镜头方案记录，不能确认旧产物；请在新输出目录重新规划")
        else:
            request_path.write_text(json.dumps(request, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if (target / "motion.mp4").is_file():
            print(f"已完成：{target / 'motion.mp4'}")
            continue
        saved_html = target / "project" / "index.html"
        html_path = output / f"{shot['id']}.html"
        existing = saved_html if saved_html.is_file() else html_path
        if "template" in shot:
            document = templates.render_template_html(shot["template"], shot["fields"], shot["seconds"],
                theme=request["theme"], composition_id=shot["id"], source_quote=shot["source_quote"],
                subtitle_scrim=request["subtitle_scrim"])
            html_path.write_text(document, encoding="utf-8")
            render_html(html_path, target, shot["seconds"], layout_qa=True)
        elif existing.is_file():
            render_html(existing, target, shot["seconds"], layout_qa=plan["schema_version"] == 2)
        else:
            generate_and_render(shot["source_quote"], shot["seconds"], shot["visual_brief"], html_path, target,
                                model=args.model, theme=theme, subtitle_scrim=scrim)
        print(target / "motion.mp4")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, json.JSONDecodeError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
