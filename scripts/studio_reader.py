"""Read existing kbcg delivery ledgers and explicit Jianying packages, without a job store."""
from __future__ import annotations

from datetime import datetime
import json
import math
from pathlib import Path
import re

if __package__:
    from . import timeline
else:
    import timeline


READ_ERRORS = (OSError, KeyError, ValueError, TypeError, AttributeError, IndexError, OverflowError)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def inside(root, name):
    # Reject foreign drives, network paths and parent references before probing the file.
    root = root.resolve()
    candidate = root / name
    if ".." in Path(name).parts or not candidate.is_relative_to(root):
        raise ValueError("路径不在指定目录中")
    path = candidate.resolve()
    if not path.is_relative_to(root) or path == root:
        raise ValueError("路径不在指定目录中")
    return path


def artifact(item, label, path):
    file = {"label": label, "path": str(path), "size": None}
    try:
        if path.is_file():
            file["size"] = path.stat().st_size
    except OSError:
        pass
    item["files"].append(file)
    return file


def task(key, title, batch, source):
    return dict(id=key, title=title, batch=batch, source=source, files=[], notes=[],
                duration_s=0, tracks=[])


def span(label, start, end):
    if not (0 <= start <= end and math.isfinite(end)):
        raise ValueError("时间区间无效")
    return {"label": str(label), "start_s": round(start, 6), "end_s": round(end, 6)}


def track(item, kind, label, ranges):
    intervals = sorted(ranges, key=lambda r: r["start_s"])
    if intervals:
        if intervals[-1]["start_s"] > item["duration_s"] or any(
                r["end_s"] > item["duration_s"] + 0.1 for r in intervals):
            raise ValueError("片段超出本期")
        item["tracks"].append({"kind": kind, "label": label, "ranges": intervals})


def draft_view(item, path):
    with path.open("rb") as stream:
        if stream.read(1) != b"{":
            item["notes"].append("草稿不是明文 JSON，无法读取轨道。")
            return
    draft = read(path)
    result = timeline.analyze(draft)
    item["duration_s"] = result["duration_s"]
    for row in result["tracks"]:
        ranges = [span(r["label"], r["start_s"], r["end_s"]) for r in row["ranges"]]
        if ranges:
            item["tracks"].append(dict(kind=row["kind"], label=row["label"], ranges=ranges))
    resources = path.parent / "Resources"
    seen = set()
    for key in ("videos", "audios"):
        for material in draft.get("materials", {}).get(key, []):
            name = material.get("path")
            if not name or not Path(name).is_relative_to(resources):
                continue
            try:
                file = inside(resources, name)
            except (ValueError, OSError):
                continue
            if file not in seen:
                artifact(item, file.parent.name, file)
                seen.add(file)
    if not result["ok"]:
        item["notes"].append("工程包的时间轴检查有阻塞项，请查看原始工程。")


def captions(item, path):
    data = read(path)
    fps = float(data["fps"])
    if not 0 < fps < math.inf or not 0 < data["total_us"] < math.inf:
        raise ValueError("时间基准无效")
    item["duration_s"] = data["total_us"] / 1_000_000
    track(item, "video", "口播剪辑", (
        span(f"片段 {i:02d}", r["tl_in_f"] / fps, r["tl_out_f"] / fps)
        for i, r in enumerate(data.get("segments_tl", []), 1)))
    subtitles = [*data["normal"], *data["highlight"]]
    track(item, "subtitles", "口播字幕", (
        span(r["text"], r["start_us"] / 1e6, r["end_us"] / 1e6) for r in subtitles))
    track(item, "highlights", "重点字幕", (
        span(r.get("keyword") or r["text"], r["start_us"] / 1e6, r["end_us"] / 1e6)
        for r in data["highlight"]))


def chapters(item, pack, ep):
    srt = inside(pack, f"chapters/{ep}.srt")
    aligned = inside(pack, f"chapters/{ep}.aligned.json")
    artifact(item, "字幕文件", srt)
    artifact(item, "章节对齐", aligned)
    data = read(aligned)
    if data["source"]["subtitle"] != srt.name:
        raise ValueError("章节对应的字幕不一致")
    track(item, "chapter", "章节", (
        span(c["title"], c["start"], c["end"]) for c in data["chapters"]))


def motion(item, pack, ep):
    # Clip times use the combined project clock. Only an exact chapter label
    # and matching paths in both manifests establish the per-episode offset.
    bars = read(inside(pack, "chapterbars_clips.json"))
    bar, = (row for row in bars if row["label"] == "章节进度条_" + ep)
    offset = float(bar["start_sec"])
    if not 0 <= offset < math.inf or not math.isclose(bar["duration_sec"], item["duration_s"], abs_tol=0.1):
        raise ValueError("章节与分期时长不一致")
    artifact(item, "章节进度条", inside(pack, bar["path"]))
    number = re.match(r"^(\d+)_", ep)
    if not number:
        raise ValueError("缺少期号")
    folder = inside(pack, "kinetic/ep" + number[1])
    manifest = inside(folder, "kinetic_manifest.json")
    data = read(manifest)
    combined = read(inside(pack, "kinetic_clips.json"))
    clips, files, ids = [], [], set()
    for clip in data["clips"]:
        path = inside(folder, clip["path"])
        row, = (r for r in combined if Path(r["path"]) == path)
        if (row["label"] != clip["id"] or row["start_sec"] != clip["start_s"]
                or row["duration_sec"] != clip["duration_s"]):
            raise ValueError("动效清单不一致")
        start = clip["start_s"] - offset
        clips.append(span(clip["id"] + " · " + clip["layout"], start, start + clip["duration_s"]))
        files.append(("动效 " + clip["id"], path))
        ids.add(clip["id"])
    track(item, "kinetic", "文字动效", clips)
    artifact(item, "动效清单", manifest)
    for label, path in files:
        artifact(item, label, path)
    markers = []
    for event in data.get("sfx_events", []):
        if event["beat_id"] not in ids:
            item["notes"].append("部分音效未匹配动效，已跳过。")
            continue
        point = event["time_s"] - offset
        markers.append(span(event["sfx_category"], point, point))
    track(item, "sfx", "音效触发点", markers)


def episode(item, ledger, work, entry, allowed_draft):
    ep = entry["episode"]
    if not ep or Path(ep).name != ep:
        raise ValueError("分期标识无效")
    artifact(item, "交付清单", ledger)
    expected = (entry.get("files") or {}).get("draft")
    if expected and allowed_draft and Path(expected) == allowed_draft:
        file = artifact(item, "交付草稿", allowed_draft)
        item["draft"] = "交付草稿未找到"
        if file["size"] is not None:
            item["draft"] = "交付草稿已登记，未读取终稿轨道"
            try:
                with allowed_draft.open("rb") as stream:
                    if stream.read(1) != b"{":
                        item["draft"] = "交付草稿非明文，未读取终稿轨道"
            except OSError:
                item["draft"] = "交付草稿暂时无法读取"
    elif expected:
        item["notes"].append("交付草稿与配置不符，已跳过。")
    else:
        item["draft"] = "清单未登记交付草稿"
    folder = inside(work, ep)
    original = inside(ledger.parent, entry["dst"])
    artifact(item, "输入视频", original)
    if not original.is_file() or Path(read(inside(folder, "config.json"))["original_path"]) != original:
        item["notes"].append("输入视频缺失或与分期配置不匹配，已隐藏分期时间轴。")
        return
    plan = inside(folder, "captions_plan.json")
    artifact(item, "剪辑与字幕计划", plan)
    captions(item, plan)
    pack = inside(work, "_package")
    for load, label in ((chapters, "章节"), (motion, "动效或音效")):
        try:
            load(item, pack, ep)
        except READ_ERRORS:
            item["notes"].append(f"{label}资料缺失或不匹配，仅展示已核对的内容。")


def snapshot(config):
    tasks, notes = [], []
    for n, batch in enumerate(config.get("batches", []), 1):
        try:
            ledger = Path(batch["ledger"]).resolve()
            work = Path(batch["workspace"]).resolve()
            draft = Path(batch["draft"]) if batch.get("draft") else None
            data = read(ledger)
            if data["version"] != 1 or not isinstance(data["episodes"], list):
                raise ValueError("交付清单格式不支持")
            names = [entry["episode"] for entry in data["episodes"]]
            if len(names) != len(set(names)):
                raise ValueError("分期标识重复")
            batch_name = data["batch"]
        except READ_ERRORS:
            notes.append(f"第 {n} 份交付清单无法读取或分期标识不唯一。")
            continue
        for entry in data["episodes"]:
            ep = entry["episode"]
            item = task(f"batch-{n}/{ep}", ep, batch_name, "分期计划")
            tasks.append(item)
            try:
                episode(item, ledger, work, entry, draft)
            except READ_ERRORS:
                item["notes"].append("分期配置或计划缺失、格式不匹配，数据不完整。")
    for n, package in enumerate(config.get("drafts", []), 1):
        try:
            path = Path(package["path"])
            item = task(f"draft-{n}", package["name"], path.parent.name, "工程包实轨")
            tasks.append(item)
            artifact(item, "工程包草稿", path)
            draft_view(item, path)
        except READ_ERRORS:
            notes.append(f"第 {n} 个工程包暂时无法读取，请检查路径和文件。")
    return {"tasks": tasks, "notes": notes, "updated": datetime.now().strftime("%H:%M:%S")}
