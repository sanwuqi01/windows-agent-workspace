"""One selected clip, one DSH rough cut and one deterministic packaging pass."""
from __future__ import annotations

from importlib import import_module
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

if __package__:
    from . import asr_audit, batch_intake, pipeline_compose as pipeline, studio_icons, studio_jobs as jobs
else:
    import asr_audit
    import batch_intake
    import pipeline_compose as pipeline
    import studio_icons
    import studio_jobs as jobs


FEATURES = {"trim": "去气口", "captions": "字幕", "keywords": "重点词", "motion": "文字动效",
            "icons": "混元图标", "draft": "剪映草稿"}
PACKS = {"six": "通用六式", "magazine": "杂志大字", "ink": "暗字叠影", "vermilion": "红白错位",
         "hold": "金字留题", "flash": "粉白快切", "simple": "基础版"}


def motion_available():
    return (pipeline.ROOT / "kinetic-typography" / "subtitle_pack.mjs").is_file()


def selection(job, choice, mode, note, library):
    if (mode != "work" or not job.get("folder") or not isinstance(note, str)
            or set(choice) != {"id", "video", "features", "pack", "icons"} or choice["id"] != "edit"):
        raise ValueError("请选择原素材和本次制作内容")
    video, names = choice["video"], choice["features"]
    if not any(p.name == video for p in batch_intake.videos(Path(job["folder"]))):
        raise ValueError("请选择当前文件夹的一条视频")
    if (not isinstance(names, list) or not names or not all(isinstance(k, str) and k in FEATURES for k in names)
            or len(set(names)) != len(names)):
        raise ValueError("制作选项无效，请重新点选")
    if {"keywords", "icons", "motion"}.intersection(names) and not {"captions", "draft"}.issubset(names):
        raise ValueError("重点词、图标和文字动效需要定稿字幕和剪映工程")
    pack, icons = choice["pack"], choice["icons"]
    if ("motion" in names and (not isinstance(pack, str) or pack not in PACKS)
            or "motion" not in names and pack is not None):
        raise ValueError("请核对文字动效模板")
    title = "、".join(label for k, label in FEATURES.items() if k in names)
    text = "只处理原片 " + json.dumps(video, ensure_ascii=False) + "。一次完成" + title + "。"
    if pack:
        text += "文字模板选用「" + PACKS[pack] + "」。"
    if "icons" in names:
        if not isinstance(icons, dict):
            raise ValueError("请选择混元图标")
        if set(icons) == {"asset"}:
            _, title = library.image(icons["asset"])
            text += "只复用已选图标「" + title + "」，在原词匹配处使用一次，不生新图。"
        elif (set(icons) == {"style"} and isinstance(icons["style"], str)
              and icons["style"] in studio_icons.STYLES):
            if re.search(r"离线|(?:只|仅)(?:用|做|需)?(?:缓存|预检|规划|检查|计划)|\boffline\b|"
                         r"(?:不|勿|禁止|无需)(?:要|需|需要|允许|调用|使用|再|重新|自动){0,3}"
                         r"(?:联网|付费|生图|补图|生成新图|混元|云端)", note, re.I):
                raise ValueError("自动配图可能需要联网。请点「选图」复用已有图片，或取消混元图标。")
            text += (f"图标风格「{studio_icons.STYLES[icons['style']]}」。通读整期定稿字幕，"
                     "只给值得用图解释的重点词配图，按内容和画面空档决定数量，不凑数。")
        else:
            raise ValueError("请重新打开工作台，选择图标风格或已有图片")
    elif icons is not None:
        raise ValueError("未选混元图标")
    if note.strip():
        text += "\n补充要求：" + note.strip()
    return text, "produce", video


def instructions(choice):
    names = choice["features"]
    lines = [
        "仅处理指定视频。这是一次组合制作，以下交付约定优先。你只负责本地剪辑与提案，工作台负责渲染文字、混元补图和最终打包。"
        "不要自己联网、生图、绘制替代图、部署、注册或调用自动导入。不要改动原片、外部缓存或真实草稿箱。"
        "在本轮成果目录按下列文件名交付。源文件仅引用当前工作区副本。缺少必要条件时返回 waiting，禁止伪造结果。",
        "复用 F:/agent/talking-head-auot-cut 下的口播流程。先转写和审计，核对定稿时间轴、语义、必留必删及字幕切点。"
    ]
    if "trim" in names:
        lines.append("去气口和明显空白，保留自然停顿与完整语义。写出 剪辑记录.md，记录实际切点和保留理由。"
                     + ("在底稿中体现剪辑。" if "draft" in names else "输出可播放的 粗剪.mp4。"))
    else:
        lines.append("不删除气口或改动时长。")
    if "captions" in names:
        lines.append("按剪后时间线生成 定稿.srt，有底稿时同一份字幕放上主字幕轨。")
    if "keywords" in names:
        lines.append("从定稿原词提炼重点词，按 3–4 秒密度、至少间隔 2 秒，放入独立的「重点词」文本轨，避开字幕。")
    if "draft" in names:
        lines.append("只写 底稿/draft_content.json 和相同的 底稿/draft_info.json，保留原音，不要预先生成 工程包，"
                     "不要预先放入混元或文字动效轨。其余打包由工作台完成。")
    if "icons" in names:
        lines.append("通读整期定稿 SRT，按 F:/agent/hunyuan-icon-gen/AGENT.md 写 icon_brief.json。"
                     "用 free-windows --duration <剪后秒数> --draft <底稿路径> 核对空档内的原词，"
                     "避开空镜、重拍和人名条。工作台会在渲染后跳过与文字动效重叠的提案。")
        if "asset" in choice["icons"]:
            lines.append("只为所选图片提议一次最匹配的出场，找不到匹配原词就留空。")
        else:
            lines.append("先提炼能帮助观众理解内容的重点词，再从中选适合用单个物件表达的词。"
                         "图标数量由内容和画面空档决定，不按时长、重点词文字轨的密度或以往任务的数量配额排图。"
                         "同一处只选最重要的词，重复提及不必重复出图。")
        lines.append("每项必须包含 "
                     "concept_id、keyword（单个原词）、noun（一个具象物件）、subtitle_ref、start_s、duration_s 和 corner，"
                     "结合人物留白选侧。没有合适的重点词或干净空档时写空 items 和原因，不凑数。"
                     "不写 source、prompt、网址或密钥。不得调用生图工具。")
    lines.append("完成上述选中步骤后返回 done。后续自动合成不需要你等待或询问。")
    return "\n".join(lines)


def render_motion(srt, folder, pack, config):
    if folder.exists() or folder.is_symlink():
        raise ValueError("文字动效输出目录须由工作台创建")
    engine = pipeline.ROOT / "kinetic-typography" / "render_kinetic.mjs"
    if not motion_available():
        raise ValueError("此机缺少字幕动效渲染模块，请更新工作台")
    node = Path.home() / ".dsh/dsh-runtimes/dsh-next-primary-runtime/dependencies/node/bin/node.exe"
    env = os.environ.copy()
    if config.get("ffprobe"):
        env["PATH"] = str(Path(config["ffprobe"]).parent) + os.pathsep + env.get("PATH", "")
    result = subprocess.run([str(node) if node.is_file() else shutil.which("node") or "node",
                             str(engine), str(srt), str(folder), "--subtitle-pack", pack, "--per-beat"],
                            cwd=engine.parent, stdin=subprocess.DEVNULL, capture_output=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=3600, env=env)
    if result.returncode:
        raise ValueError("文字动效渲染失败，" + result.stderr.decode("utf8", "replace")[-320:])
    path = folder / "kinetic_manifest.json"
    data = jobs.read(path)
    if data.get("subtitle_pack") != pack or not isinstance(data.get("clips"), list):
        raise ValueError("生成的动效模板与选版不符")
    for row in data["clips"]:
        if not studio_icons.safe_file(folder / row["path"], folder):
            raise ValueError("文字动效引用了本轮渲染目录之外的文件")
    return path


def placements(directory, draft, options, library, motion):
    brief = jobs.read(directory / "icon_brief.json")
    items = brief.get("items")
    if not isinstance(items, list):
        raise ValueError("图标提案需要 items 数组，没有合适的重点词时可留空")
    if "asset" in options and len(items) > 1:
        raise ValueError("手选图片只复用一次，请保留最匹配的出场位置")
    style = options.get("style", studio_icons.TOKENS["default_style"])
    if any(not isinstance(item, dict) or not item.get("keyword") or not item.get("noun")
           or not all(k in item for k in ("concept_id", "start_s", "duration_s", "subtitle_ref"))
           or any(k in item for k in ("source", "prompt", "cloudbase_request")) for item in items):
        raise ValueError("图标提案必须绑定字幕原词和单个物件，不能自带生图接口或来源")
    blocks = jobs.read(motion)["clips"] if motion else []
    selected, skipped = [], []
    for item in items:
        start = float(item["start_s"])
        end = start + float(item["duration_s"])
        if any(start < c["start_s"] + c["duration_s"] and end > c["start_s"] for c in blocks):
            skipped.append(item["keyword"])
            continue
        clean = {k: item[k] for k in ("concept_id", "keyword", "noun", "subtitle_ref", "start_s",
                                        "duration_s", "corner") if k in item}
        if not isinstance(clean["noun"], str) or not 1 <= len(clean["noun"]) <= 24:
            raise ValueError("请为图标使用简短的单个名词")
        if style != "watercolor":
            clean["visual_subject"] = "单独一件" + clean["noun"]
        selected.append(clean)
    payload = dict(items=selected, duration_s=draft["duration"] / 1e6, episode_id="studio", style_id=style)
    with pipeline._step_modules() as namespace:
        planner = import_module(namespace + ".hunyuan-icon-gen.plan_icons")
        result = planner.compile_icon_brief(payload, draft=draft, kinetic_manifest={"clips": blocks})
    if "asset" in options and result["items"]:
        data, _ = library.image(options["asset"])
        image = directory / "已选图标.png"
        with image.open("xb") as stream:
            stream.write(data)
        result["items"][0].update(source=str(image), already_transparent=True)
    path = directory / "icon_placements.json"
    jobs.atomic(path, result)
    return path, skipped


def finish(directory, choice, library, progress):
    """Run only after a completed DSH response, before the import eligibility check."""
    features = choice["features"]
    report = dict(selection=choice)
    srt = directory / "定稿.srt"
    if "trim" in features:
        if not (directory / "剪辑记录.md").read_text(encoding="utf-8-sig").strip():
            raise ValueError("缺少去气口的剪辑记录")
        if "draft" not in features and not (directory / "粗剪.mp4").stat().st_size:
            raise ValueError("未找到粗剪视频")
    if "captions" in features:
        cues = asr_audit.parse_srt(srt.read_text(encoding="utf-8-sig"))
        if not cues or any(c.end <= c.start or not c.text for c in cues):
            raise ValueError("没有可核验的定稿字幕")
        report["captions"] = len(cues)
        progress("核对定稿字幕", f"{len(cues)} 条")
    if "draft" in features:
        base = directory / "底稿" / "draft_content.json"
        if (directory / "工程包").exists():
            raise ValueError("请提供未合成的底稿，工作台将统一打包")
        draft = jobs.read(base)
        if "captions" in features and any(c.end * 1e6 > draft["duration"] + 1000 for c in cues):
            raise ValueError("字幕超出底稿时长，请检查剪后时间轴")
        workspace = directory.parent
        for name in jobs.production.references("draft", base):
            media = base.parent / name
            if not media.resolve().is_relative_to(workspace):
                raise ValueError("底稿素材不在本项目内")
        jobs.drafts.assert_jianying_closed()
        jobs.inspect_package(base, lambda *args: None)
        tracks = jobs.timeline.analyze(draft)["tracks"]
        counts = {}
        for row in tracks:
            counts[row["kind"]] = counts.get(row["kind"], 0) + len(row["ranges"])
        if counts.get("icons") or counts.get("kinetic"):
            raise ValueError("底稿已含图标或文字动效，请勿重复合成")
        for feature, track in (("captions", "subtitles"), ("keywords", "highlights")):
            if feature in features and not counts.get(track):
                raise ValueError(f"底稿缺少{FEATURES[feature]}轨，未执行后续合成")
        if "keywords" in features:
            progress("核对重点词", f"{counts['highlights']} 条")
        motion = None
        if "motion" in features:
            progress("文字动效", PACKS[choice["pack"]], False)
            motion = render_motion(srt, directory / "动效", choice["pack"], library.runner.config)
            report["motion"] = len(jobs.read(motion)["clips"])
            progress("文字动效", f"{report['motion']} 段" if report["motion"] else "字幕没有匹配的句式")
        params = {}
        if "icons" in features:
            progress("混元图标", "核对原词与可用空档", False)
            path, skipped = placements(directory, draft, choice["icons"], library, motion)
            report["skipped"] = skipped
            params.update(icon_placements=path, icon_cache_dir=directory / "图标缓存",
                          icon_shared_cache=library.runner.root / "hunyuan_icons",
                          icon_auto_generate="asset" not in choice["icons"])
        progress("合成工程包", "核对轨道并打包", False)
        result = pipeline.compose_pipeline(base, directory / "工程包", pack=True, kinetic_clips=motion,
                                           subtitle_style=False, **params)
        if "icons" in features:
            count = result["icons"]["count"]
            report["icons"] = count
            report["icon_words"] = [item["keyword"] for item in jobs.read(path)["items"]]
            progress("混元图标", f"上轨 {count} 个" if count else "没有合适的重点词或画面空档，未配图")
        progress("合成工程包", "已打包")
    jobs.atomic(directory / "制作记录.json", report)
    return report
