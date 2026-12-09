"""Validate CapCut/Jianying drafts and maintain the delivery ledger.

Times inside a Jianying draft are microseconds; clip manifests use seconds.
This script only handles unencrypted JSON drafts and never opens Jianying.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass


def parse_draft(raw, path):
    text = raw.decode("utf-8-sig")
    if not text.lstrip().startswith("{"):
        raise ValueError(f"草稿不是未加密 JSON：{path}")
    draft = json.loads(text)
    if not isinstance(draft, dict):
        raise ValueError("草稿顶层必须是对象")
    return draft


def assert_unencrypted_draft(draft_content_path: str | Path) -> dict:
    return parse_draft(Path(draft_content_path).read_bytes(), draft_content_path)


def assert_jianying_closed(skip_check: bool = False) -> None:
    if skip_check or os.name != "nt":
        return
    result = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", check=True)
    names = [line.split(',')[0].strip('"').lower() for line in result.stdout.splitlines()]
    if "jianyingpro.exe" in names:
        raise RuntimeError("剪映仍在运行，请完全退出后再写草稿")


def _material_path(material: dict) -> str | None:
    return material.get("path") or material.get("local_path")


def _resolve_material(value: str, base: Path) -> Path:
    return Path(value) if Path(value).is_absolute() else base / value


def _video_intervals(track, label, problems):
    intervals = []
    segments = track.get("segments")
    if isinstance(segments, list):
        for i, seg in enumerate(segments):
            try:
                tr = seg["target_timerange"]
                start, duration = tr["start"], tr["duration"]
                if type(start) is not int or type(duration) is not int:
                    problems.append(f"{label}片段 {i} 的 start 和 duration 必须为整数微秒")
                    continue
                if start < 0 or duration <= 0:
                    raise ValueError()
                intervals.append((start, start + duration))
            except (KeyError, TypeError, ValueError):
                problems.append(f"{label}片段 {i} 时间范围无效")
    return sorted(intervals)


def _check_continuity(intervals, end, label, problems):
    for start, stop in intervals:
        if start < end:
            problems.append(f"{label}重叠：{start} < {end}")
        elif start > end:
            problems.append(f"{label}空隙：{end}–{start}")
        end = max(end, stop)
    return end


def _covers(coverage, intervals):
    """Check containment in the union of the supplied half-open intervals."""
    merged = []
    for start, end in sorted(coverage):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    i = 0
    for start, end in intervals:
        while i < len(merged) and merged[i][1] <= start:
            i += 1
        if i == len(merged) or merged[i][0] > start or merged[i][1] < end:
            return False
    return True


def _known_overlay(track):
    return track.get("draft_compose_source") == "overlay" or any(
        str(track.get(field, "")).casefold() in {"空镜", "overlay"} for field in ("name", "id"))


@dataclass
class _VideoTrack:
    label: str
    intervals: list
    layers: list
    muted: bool


def _video_timeline(video_tracks, problems):
    candidates = []
    overlays = []
    for i, track in enumerate(video_tracks):
        label = "主轨" if len(video_tracks) == 1 else f"第 {i + 1} 条视频轨"
        segments = track.get("segments")
        if not isinstance(segments, list) or not segments:
            problems.append("主视频轨至少需要一个片段" if i == 0 else f"{label}至少需要一个片段")
            continue
        intervals = _video_intervals(track, label, problems)
        if not intervals:
            continue
        if _known_overlay(track):
            overlays.append((label, intervals))
            continue
        if len(video_tracks) == 1:
            return _check_continuity(intervals, 0, label, problems), label
        layers = [seg.get("render_index", 0) for seg in segments if isinstance(seg, dict)]
        if len(layers) != len(segments) or not all(type(x) in (int, float) for x in layers):
            layers = []
        muted = all(isinstance(seg, dict) and seg.get("volume") == 0 for seg in segments)
        candidates.append(_VideoTrack(label, intervals, layers, muted))

    spans = []
    main_intervals = []
    for track in candidates:
        if track.muted and track.layers:
            lower = (interval for other in candidates if other.layers and max(other.layers) < min(track.layers)
                     for interval in other.intervals)
            if _covers(lower, track.intervals):
                continue
        start = track.intervals[0][0]
        end = _check_continuity(track.intervals, start, track.label, problems)
        spans.append((start, end))
        main_intervals.extend(track.intervals)

    for label, intervals in overlays:
        if not _covers(main_intervals, intervals):
            problems.append(f"{label}叠加片段超出主时间线")
    end = _check_continuity(sorted(spans), 0, "视频轨间", problems)
    return end, "接龙视频轨" if len(spans) > 1 else "主轨"


def verify_draft(path: str | Path, base_dir: str | Path | None = None) -> dict:
    path = Path(path)
    raw = path.read_bytes()
    draft = parse_draft(raw, path)
    base = Path(base_dir) if base_dir else path.parent
    problems = []
    tracks = draft.get("tracks")
    if not isinstance(tracks, list):
        tracks = []
        problems.append("tracks 缺失")
    video_tracks = [t for t in tracks if isinstance(t, dict) and t.get("type") == "video"]
    main = video_tracks[0] if video_tracks else None
    if not video_tracks:
        problems.append("主视频轨至少需要一个片段")
    end, timeline_label = _video_timeline(video_tracks, problems)
    materials = draft.get("materials") or {}
    if main and not (isinstance(materials, dict) and isinstance(materials.get("videos"), list) and materials["videos"]):
        problems.append("materials.videos 缺少主轨素材")
    for kind in ("videos", "audios"):
        rows = materials.get(kind, []) if isinstance(materials, dict) else []
        if not isinstance(rows, list):
            problems.append(f"materials.{kind} 格式无效")
            continue
        for i, row in enumerate(rows):
            value = _material_path(row) if isinstance(row, dict) else None
            if not isinstance(value, str) or not value or not _resolve_material(value, base).is_file():
                problems.append(f"materials.{kind}[{i}] 路径不存在：{value}")
    if isinstance(materials, dict):
        for track in tracks:
            if not isinstance(track, dict) or track.get("type") not in {"video", "audio"}:
                continue
            kind = "videos" if track["type"] == "video" else "audios"
            rows = materials.get(kind, [])
            ids = {r.get("id") for r in rows if isinstance(r, dict) and r.get("id")} if isinstance(rows, list) else set()
            if not isinstance(track.get("segments"), list):
                problems.append(f"{track['type']} 轨缺少片段列表")
                continue
            for i, segment in enumerate(track["segments"]):
                mid = segment.get("material_id") if isinstance(segment, dict) else None
                if not mid or mid not in ids:
                    problems.append(f"{track['type']} 轨片段 {i} 未绑定 materials.{kind}")
    declared = draft.get("duration")
    if type(declared) is not int:
        problems.append("顶层 duration 必须为整数微秒")
    elif declared != end:
        problems.append(f"总时长不符：声明 {declared}，{timeline_label} {end}")
    return {"ok": not problems, "problems": problems, "duration_us": end,
            "sha256": hashlib.sha256(raw).hexdigest()}


def _default_clip() -> dict:
    return {
        "alpha": 1.0,
        "flip": {"horizontal": False, "vertical": False},
        "rotation": 0.0,
        "scale": {"x": 1.0, "y": 1.0},
        "transform": {"x": 0.0, "y": 0.0},
    }


def _new_speed_material(speed_value: float = 1.0) -> dict:
    return {
        "id": uuid.uuid4().hex.upper(),
        "mode": 0,
        "speed": float(speed_value),
        "type": "speed",
        "curve_speed": None,
    }


def repair_editable(draft_path: str | Path, out_path: str | Path | None = None,
                    default_width: int = 1080, default_height: int = 1920) -> dict:
    """Backfill missing clip, per-segment speed bindings, track flags, and video dims so Jianying UI unlocks scale/speed."""
    src = Path(draft_path).resolve()
    dst = Path(out_path).resolve() if out_path else src
    draft = assert_unencrypted_draft(src)
    tracks = draft.setdefault("tracks", [])
    materials = draft.setdefault("materials", {})
    speeds = materials.setdefault("speeds", [])
    videos = materials.setdefault("videos", [])
    speed_by_id = {s.get("id"): s for s in speeds if isinstance(s, dict) and s.get("id")}
    video_by_id = {v.get("id"): v for v in videos if isinstance(v, dict) and v.get("id")}

    used_speed_ids: set[str] = set()
    stats = {"fixed_tracks": 0, "fixed_clips": 0, "fixed_speeds": 0, "deduped_speeds": 0, "fixed_video_dims": 0}

    for track in tracks:
        if not isinstance(track, dict) or track.get("type") != "video":
            continue
        track_changed = False
        if "attribute" not in track:
            track["attribute"] = 0
            track_changed = True
        if "flag" not in track:
            track["flag"] = 0
            track_changed = True
        if track_changed:
            stats["fixed_tracks"] += 1

        for seg in track.get("segments", []):
            if not isinstance(seg, dict):
                continue
            # 1) Ensure clip object is complete so Jianying scale/position handles unlock
            clip = seg.get("clip")
            default_c = _default_clip()
            if not isinstance(clip, dict):
                seg["clip"] = default_c
                stats["fixed_clips"] += 1
            else:
                clip_changed = False
                for key, val in default_c.items():
                    if key not in clip or (isinstance(val, dict) and not isinstance(clip.get(key), dict)):
                        clip[key] = val
                        clip_changed = True
                    elif isinstance(val, dict):
                        for sub_k, sub_v in val.items():
                            if sub_k not in clip[key]:
                                clip[key][sub_k] = sub_v
                                clip_changed = True
                if clip_changed:
                    stats["fixed_clips"] += 1

            if "enable_adjust" not in seg:
                seg["enable_adjust"] = True

            # 2) Ensure every video segment has its own unique materials.speeds binding
            refs = seg.get("extra_material_refs")
            if not isinstance(refs, list):
                refs = []
                seg["extra_material_refs"] = refs
            bound_speed_ids = [r for r in refs if r in speed_by_id]
            seg_speed_val = seg.get("speed")
            speed_float = float(seg_speed_val) if isinstance(seg_speed_val, (int, float)) and not isinstance(seg_speed_val, bool) and seg_speed_val > 0 else 1.0
            if not bound_speed_ids:
                sp = _new_speed_material(speed_float)
                speeds.append(sp)
                speed_by_id[sp["id"]] = sp
                refs.append(sp["id"])
                used_speed_ids.add(sp["id"])
                stats["fixed_speeds"] += 1
            else:
                primary_sp = bound_speed_ids[0]
                if primary_sp in used_speed_ids:
                    # Clone dedicated speed object so editing one segment never locks/mutates another
                    orig = speed_by_id[primary_sp]
                    sp = _new_speed_material(orig.get("speed", speed_float))
                    speeds.append(sp)
                    speed_by_id[sp["id"]] = sp
                    idx = refs.index(primary_sp)
                    refs[idx] = sp["id"]
                    used_speed_ids.add(sp["id"])
                    stats["deduped_speeds"] += 1
                else:
                    used_speed_ids.add(primary_sp)

            # 3) Ensure video material has positive width/height
            mat = video_by_id.get(seg.get("material_id"))
            if isinstance(mat, dict):
                w, h = mat.get("width"), mat.get("height")
                if not (isinstance(w, int) and w > 0) or not (isinstance(h, int) and h > 0):
                    mat["width"] = default_width
                    mat["height"] = default_height
                    stats["fixed_video_dims"] += 1

    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=dst.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            json.dump(draft, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.close()
            tmp.replace(dst)
        finally:
            tmp.unlink(missing_ok=True)

    verified = verify_draft(dst, base_dir=src.parent if dst != src else None)
    if not verified["ok"]:
        raise ValueError("修复后草稿校验失败：" + "; ".join(verified["problems"]))
    return {"ok": True, "path": str(dst), **stats, "sha256": verified["sha256"]}


def overlay(draft_path: str | Path, clips_path: str | Path, out: str | Path,
            track_name: str = "空镜", skip_process_check: bool = False, *, render_index: int | None = None) -> dict:
    if render_index is not None and type(render_index) is not int:
        raise ValueError("render_index 必须为整数")
    assert_jianying_closed(skip_process_check)
    draft_path, out = Path(draft_path).resolve(), Path(out).resolve()
    draft = assert_unencrypted_draft(draft_path)
    source_dir = draft_path.parent
    if out.exists() or out == source_dir or source_dir in out.parents:
        raise ValueError("输出目录必须是新的独立目录")
    clips_path = Path(clips_path).resolve()
    clips = json.loads(clips_path.read_text(encoding="utf-8-sig"))
    if not isinstance(clips, list) or not clips:
        raise ValueError("clips 必须是非空数组")
    entries = []
    for clip in clips:
        if not isinstance(clip, dict):
            raise ValueError("每条 clip 必须是对象")
        media = Path(clip["path"]).expanduser()
        media = (media if media.is_absolute() else clips_path.parent / media).resolve()
        start = round(float(clip["start_sec"]) * 1_000_000)
        duration = round(float(clip["duration_sec"]) * 1_000_000)
        if not media.is_file() or start < 0 or duration <= 0:
            raise ValueError(f"clip 路径或时间无效：{clip}")
        entries.append((media, start, duration, str(clip.get("label") or media.stem)))
    entries.sort(key=lambda entry: entry[1])
    for previous, following in zip(entries, entries[1:]):
        if following[1] < previous[1] + previous[2]:
            raise ValueError("空镜片段重叠")
    original = verify_draft(draft_path)
    if not original["ok"]:
        raise ValueError("源草稿校验失败：" + "; ".join(original["problems"]))
    if any(s + d > original["duration_us"] for _, s, d, _ in entries):
        raise ValueError("空镜超过主轨总时长")
    # Internal relative media move with the draft. External relative media must
    # continue to point at the same file after the copy changes directory.
    for kind in ("videos", "audios"):
        for material in draft["materials"].get(kind, []):
            for field in ("path", "local_path"):
                value = material.get(field)
                if value and not Path(value).is_absolute():
                    resolved = (source_dir / value).resolve()
                    if not resolved.is_relative_to(source_dir):
                        material[field] = str(resolved)
    tracks = draft["tracks"]
    materials_root = draft.setdefault("materials", {})
    materials = materials_root.setdefault("videos", [])
    speeds = materials_root.setdefault("speeds", [])
    segments = []
    layer = render_index
    if layer is None:
        layer = max((segment.get("render_index", 0) for track in tracks if track.get("type") == "video"
                     for segment in track["segments"]), default=0) + 1
    for media, start, duration, label in entries:
        mid, sid = uuid.uuid4().hex.upper(), uuid.uuid4().hex.upper()
        sp = _new_speed_material(1.0)
        speeds.append(sp)
        materials.append({"id": mid, "path": str(media), "type": "video", "material_name": label,
                          "duration": duration, "width": 1080, "height": 1920, "has_audio": False})
        segments.append({"id": sid, "material_id": mid, "target_timerange": {"start": start, "duration": duration},
                         "source_timerange": {"start": 0, "duration": duration},
                         "clip": _default_clip(),
                         "enable_adjust": True,
                         "extra_material_refs": [sp["id"]],
                         "render_index": layer,
                         "visible": True, "speed": 1.0, "volume": 0.0, "name": label})
    tracks.append({"id": uuid.uuid4().hex.upper(), "type": "video", "name": track_name,
                   "attribute": 0, "flag": 0,
                   "draft_compose_source": "overlay", "segments": segments})
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".draft-compose-", dir=out.parent) as staging:
        staged = Path(staging) / "draft"
        shutil.copytree(source_dir, staged)
        target = staged / draft_path.name
        target.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
        result = verify_draft(target, staged)
        if not result["ok"]:
            raise ValueError("输出草稿校验失败：" + "; ".join(result["problems"]))
        if out.exists():
            raise ValueError("输出目录已存在")
        staged.rename(out)
        return result


def _ledger_ref(path: str, batch_dir: Path) -> str:
    p = Path(path).expanduser()
    p = (p if p.is_absolute() else batch_dir / p).resolve()
    if not p.is_file() or p.stat().st_size == 0:
        raise ValueError(f"登记文件不存在或为空：{path}")
    return os.path.relpath(p, batch_dir) if p.is_relative_to(batch_dir) else str(p)


def update_ledger(batch_dir: str | Path, subject: str, episode: str, dst: str,
                  sets: list[str] | None = None, shots: list[str] | None = None,
                  reviewer: str | None = None) -> dict:
    batch_dir = Path(batch_dir).resolve()
    if not all(x.strip() for x in (subject, episode, dst)):
        raise ValueError("subject、episode、dst 均不能为空")
    if Path(dst).suffix.lower() not in {".mov", ".mp4"} or not (batch_dir / dst).is_file() or Path(dst).name != dst:
        raise ValueError("dst 必须是批次目录中的实际视频文件名")
    path = batch_dir / "交付清单.json"
    data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {"version": 1, "batch": batch_dir.name, "episodes": []}
    if data.get("version") != 1 or data.get("batch") != batch_dir.name or not isinstance(data.get("episodes"), list):
        raise ValueError("清单格式或批次不符")
    rows = data["episodes"]
    ids, dsts = set(), set()
    for row in rows:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip()
                                                for k in ("subject", "episode", "dst")):
            raise ValueError("清单缺少单期身份")
        identity = (row["subject"], row["episode"])
        if identity in ids or row.get("dst") in dsts:
            raise ValueError("清单现有身份或 dst 冲突")
        ids.add(identity)
        dsts.add(row["dst"])
    identity = (subject, episode)
    row = next((r for r in rows if (r["subject"], r["episode"]) == identity), None)
    if row and row["dst"] != dst or not row and dst in dsts:
        raise ValueError("subject+episode 与 dst 必须一一对应")
    if row is None:
        row = {"subject": subject, "episode": episode, "dst": dst, "files": {}}
        rows.append(row)
    files = row.setdefault("files", {})
    if not isinstance(files, dict) or not isinstance(files.get("shots", []), list):
        raise ValueError("清单 files 或 shots 格式错误")
    old_draft = files.get("draft")
    for setting in sets or []:
        key, sep, value = setting.partition("=")
        key = key.removeprefix("files.")
        if not sep or key not in {"edit", "hl", "sfx", "overlay", "cover", "draft"} or not value:
            raise ValueError(f"不支持的 --set：{setting}")
        ref = _ledger_ref(value, batch_dir)
        if key == "draft" and Path(ref).name != "draft_content.json":
            raise ValueError("files.draft 必须指向 draft_content.json 文件")
        files[key] = ref
    if shots:
        current = files.setdefault("shots", [])
        for shot in shots:
            ref = _ledger_ref(shot, batch_dir)
            if ref not in current:
                current.append(ref)
    if files.get("draft") != old_draft:
        row.pop("review", None)
    if reviewer is not None:
        if not reviewer.strip() or not files.get("draft"):
            raise ValueError("验收需提供 reviewer 和 files.draft")
        draft = (batch_dir / files["draft"]).resolve()
        result = verify_draft(draft)
        if not result["ok"] or draft.name != "draft_content.json":
            raise ValueError("最终草稿校验失败，不能登记验收")
        row["review"] = {"reviewer": reviewer.strip(), "sha256": result["sha256"]}
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=batch_dir, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    return row


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify-draft", description=(
        "视频主时间线从 0 连续接龙，按时间校验轨内和轨间空隙、重叠。"
        "视频片段 start、duration 和顶层 duration 必须为整数微秒。"
        "带 draft_compose_source=overlay 标记，或 name、id 任一为“空镜”或“overlay”（忽略大小写）的轨道，"
        "按空镜校验，每段均须被主时间线完整覆盖。其他全静音高层轨仅在被低层视频完整覆盖时视为叠加。"
        "字幕和叠加轨不计入总时长。校验视频、音频素材路径和绑定。"))
    verify.add_argument("draft")
    verify.add_argument("--base-dir", help="相对素材路径的基准目录，默认使用草稿文件所在目录")
    verify.add_argument("--json", action="store_true")
    ov = sub.add_parser("overlay")
    for flag in ("draft", "clips", "out"):
        ov.add_argument("--" + flag, required=True)
    ov.add_argument("--track-name", default="空镜", help="空镜轨名称（默认：空镜）。自定义名称同样写入空镜来源标记。")
    ov.add_argument("--render-index", type=int, help="指定视频层序。生产 AI 空镜用 10000，省略时取现有视频层最高值加一。")
    ov.add_argument("--skip-process-check", action="store_true")
    rep = sub.add_parser("repair-editable", description="为视频轨片段补齐 clip、独立 speed 绑定与画布尺寸，解除剪映变速/缩放锁死。")
    rep.add_argument("draft")
    rep.add_argument("--out", help="可选输出路径，省略则原地原子更新")
    led = sub.add_parser("ledger")
    for flag in ("batch-dir", "subject", "episode", "dst"):
        led.add_argument("--" + flag, required=True)
    led.add_argument("--set", nargs="+", action="append", default=[])
    led.add_argument("--add-shot", nargs="+", action="extend", default=[])
    led.add_argument("--reviewer")
    args = parser.parse_args(argv)
    try:
        if args.command == "verify-draft":
            result = verify_draft(args.draft, args.base_dir)
            print(json.dumps(result, ensure_ascii=False) if args.json else (f"通过，时长 {result['duration_us']} 微秒，SHA-256 {result['sha256']}" if result["ok"] else "\n".join(result["problems"])))
            return 0 if result["ok"] else 1
        if args.command == "overlay":
            result = overlay(args.draft, args.clips, args.out, args.track_name, args.skip_process_check,
                             render_index=args.render_index)
        elif args.command == "repair-editable":
            result = repair_editable(args.draft, args.out)
        else:
            result = update_ledger(args.batch_dir, args.subject, args.episode, args.dst,
                                   [item for group in args.set for item in group], args.add_shot, args.reviewer)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RuntimeError, subprocess.SubprocessError) as exc:
        if args.command == "verify-draft" and args.json:
            print(json.dumps({"ok": False, "problems": [str(exc)]}, ensure_ascii=False))
            return 1
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
