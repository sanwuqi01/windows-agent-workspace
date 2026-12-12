"""Compose, validate, and package Jianying drafts and maintain the delivery ledger.

Times inside a Jianying draft are microseconds; clip manifests use seconds.
This script only handles unencrypted JSON drafts and never opens Jianying.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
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
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq JianyingPro.exe", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )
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
    index: int
    label: str
    intervals: list
    layers: list
    muted: bool


def _analyze_video_timeline(video_tracks, problems):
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
            return _check_continuity(intervals, 0, label, problems), label, {i}
        layers = [seg.get("render_index", 0) for seg in segments if isinstance(seg, dict)]
        if len(layers) != len(segments) or not all(type(x) in (int, float) for x in layers):
            layers = []
        muted = all(isinstance(seg, dict) and seg.get("volume") == 0 for seg in segments)
        candidates.append(_VideoTrack(i, label, intervals, layers, muted))

    spans = []
    main_intervals = []
    main_indices = set()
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
        main_indices.add(track.index)

    for label, intervals in overlays:
        if not _covers(main_intervals, intervals):
            problems.append(f"{label}叠加片段超出主时间线")
    end = _check_continuity(sorted(spans), 0, "视频轨间", problems)
    return end, "接龙视频轨" if len(spans) > 1 else "主轨", main_indices


def _video_timeline(video_tracks, problems):
    end, label, _ = _analyze_video_timeline(video_tracks, problems)
    return end, label


def _verify_draft_data(draft: dict, raw: bytes, base: Path) -> dict:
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
    file_exists_cache: dict[Path, bool] = {}
    ids_by_kind: dict[str, set] = {}
    for kind in ("videos", "audios"):
        rows = materials.get(kind, []) if isinstance(materials, dict) else []
        if not isinstance(rows, list):
            problems.append(f"materials.{kind} 格式无效")
            ids_by_kind[kind] = set()
            continue
        ids = set()
        for i, row in enumerate(rows):
            if isinstance(row, dict) and row.get("id"):
                ids.add(row["id"])
            value = _material_path(row) if isinstance(row, dict) else None
            if not isinstance(value, str) or not value:
                problems.append(f"materials.{kind}[{i}] 路径不存在：{value}")
                continue
            resolved = _resolve_material(value, base)
            exists = file_exists_cache.get(resolved)
            if exists is None:
                exists = resolved.is_file()
                file_exists_cache[resolved] = exists
            if not exists:
                problems.append(f"materials.{kind}[{i}] 路径不存在：{value}")
        ids_by_kind[kind] = ids
    if isinstance(materials, dict):
        for track in tracks:
            if not isinstance(track, dict) or track.get("type") not in {"video", "audio"}:
                continue
            kind = "videos" if track["type"] == "video" else "audios"
            ids = ids_by_kind[kind]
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


def verify_draft(path: str | Path, base_dir: str | Path | None = None) -> dict:
    path = Path(path)
    raw = path.read_bytes()
    draft = parse_draft(raw, path)
    base = Path(base_dir) if base_dir else path.parent
    return _verify_draft_data(draft, raw, base)


_CLIP_DEFAULTS = {
    "alpha": 1.0,
    "flip": {"horizontal": False, "vertical": False},
    "rotation": 0.0,
    "scale": {"x": 1.0, "y": 1.0},
    "transform": {"x": 0.0, "y": 0.0},
}

_VIDEO_DEFAULTS = {
    "audio_fade": None,
    "category_id": "",
    "category_name": "local",
    "check_flag": 63487,
    "crop": {
        "lower_left_x": 0.0, "lower_left_y": 1.0,
        "lower_right_x": 1.0, "lower_right_y": 1.0,
        "upper_left_x": 0.0, "upper_left_y": 0.0,
        "upper_right_x": 1.0, "upper_right_y": 0.0,
    },
    "crop_ratio": "free",
    "crop_scale": 1.0,
    "local_material_id": "",
    "material_id": "",
    "media_path": "",
}

_SEGMENT_DEFAULTS = {
    "common_keyframes": [],
    "keyframe_refs": [],
    "enable_adjust": True,
    "enable_color_correct_adjust": False,
    "enable_color_curves": True,
    "enable_color_match_adjust": False,
    "enable_color_wheels": True,
    "enable_lut": True,
    "enable_smart_color_adjust": False,
    "hdr_settings": {"intensity": 1.0, "mode": 1, "nits": 1000},
    "is_tone_modify": False,
    "last_nonzero_volume": 1.0,
    "reverse": False,
    "track_attribute": 0,
    "track_render_index": 0,
    "uniform_scale": {"on": True, "value": 1.0},
}


def _fill_missing(values: dict, defaults: dict, *, repair_objects: bool = False) -> bool:
    changed = False
    for key, value in defaults.items():
        nested = isinstance(value, dict)
        if key not in values or (repair_objects and nested and not isinstance(values[key], dict)):
            values[key] = deepcopy(value)
            changed = True
        elif nested and isinstance(values[key], dict):
            if _fill_missing(values[key], value, repair_objects=repair_objects):
                changed = True
    return changed


def _fill_video_dimensions(material: dict, width: int, height: int) -> bool:
    changed = False
    for field, default in (("width", width), ("height", height)):
        value = material.get(field)
        if type(value) not in (int, float) or not value > 0:
            material[field] = default
            changed = True
    return changed


def _new_speed_material(speed_value: float = 1.0) -> dict:
    return {
        "id": uuid.uuid4().hex.upper(),
        "mode": 0,
        "speed": float(speed_value),
        "type": "speed",
        "curve_speed": None,
    }


def _repair_editable(draft: dict, default_width: int = 1080, default_height: int = 1920) -> dict:
    tracks = draft.setdefault("tracks", [])
    materials = draft.setdefault("materials", {})
    speeds = materials.setdefault("speeds", [])
    videos = materials.setdefault("videos", [])
    speed_by_id = {s.get("id"): s for s in speeds if isinstance(s, dict) and s.get("id")}

    used_speed_ids: set[str] = set()
    stats = dict.fromkeys(("fixed_tracks", "fixed_clips", "fixed_speeds", "deduped_speeds",
                           "fixed_video_dims", "fixed_material_flags", "fixed_segment_fields",
                           "fixed_subtitle_types"), 0)

    for text_mat in materials.get("texts", []):
        if isinstance(text_mat, dict) and text_mat.get("type") == "subtitle":
            text_mat["type"] = "text"
            stats["fixed_subtitle_types"] += 1

    for video in videos:
        if isinstance(video, dict):
            stats["fixed_material_flags"] += _fill_missing(video, _VIDEO_DEFAULTS)
            stats["fixed_video_dims"] += _fill_video_dimensions(video, default_width, default_height)

    for track in tracks:
        if not isinstance(track, dict) or track.get("type") not in {"video", "text"}:
            continue
        stats["fixed_tracks"] += _fill_missing(track, {"attribute": 0, "flag": 0})
        if track.get("type") != "video":
            continue

        for seg in track.get("segments", []):
            if not isinstance(seg, dict):
                continue
            stats["fixed_clips"] += _fill_missing(seg, {"clip": _CLIP_DEFAULTS}, repair_objects=True)
            stats["fixed_segment_fields"] += _fill_missing(seg, _SEGMENT_DEFAULTS)

            refs = seg.get("extra_material_refs")
            if not isinstance(refs, list):
                refs = []
                seg["extra_material_refs"] = refs
            speed_indices = [i for i, ref in enumerate(refs) if isinstance(ref, str) and ref in speed_by_id]
            if not speed_indices:
                value = seg.get("speed")
                speed = _new_speed_material(value if type(value) in (int, float) and value > 0 else 1.0)
                speeds.append(speed)
                speed_by_id[speed["id"]] = speed
                refs.append(speed["id"])
                used_speed_ids.add(speed["id"])
                stats["fixed_speeds"] += 1
                continue

            index = speed_indices[0]
            speed_id = refs[index]
            shared = speed_id in used_speed_ids
            if shared:
                speed = deepcopy(speed_by_id[speed_id])
                speed["id"] = uuid.uuid4().hex.upper()
                speed_id = refs[index] = speed["id"]
                speeds.append(speed)
                speed_by_id[speed_id] = speed
            used_speed_ids.add(speed_id)
            for duplicate in reversed(speed_indices[1:]):
                del refs[duplicate]
            stats["deduped_speeds"] += shared or len(speed_indices) > 1
    return stats


def _draft_bytes(draft: dict) -> bytes:
    return (json.dumps(draft, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _require_valid_draft(path: Path, message: str, base_dir: Path | None = None) -> dict:
    result = verify_draft(path, base_dir=base_dir)
    if not result["ok"]:
        raise ValueError(f"{message}：" + "; ".join(result["problems"]))
    return result


def _write_verified_draft(draft: dict, dst: Path, base_dir: Path, message: str) -> dict:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(_draft_bytes(draft))
        _require_valid_draft(tmp, message, base_dir)
        tmp.replace(dst)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return _require_valid_draft(dst, message, base_dir)


def repair_editable(draft_path: str | Path, out_path: str | Path | None = None,
                    default_width: int = 1080, default_height: int = 1920) -> dict:
    """Backfill native video editing fields and dedicate one speed material to each segment."""
    assert_jianying_closed()
    src = Path(draft_path).resolve()
    dst = Path(out_path).resolve() if out_path else src
    draft = assert_unencrypted_draft(src)
    stats = _repair_editable(draft, default_width, default_height)
    verified = _write_verified_draft(draft, dst, src.parent, "修复后草稿校验失败")
    return {"ok": True, "path": str(dst), **stats, "sha256": verified["sha256"]}


def _load_overlay_entries(clips_path: str | Path) -> list[tuple[Path, int, int, str]]:
    resolved_clips = Path(clips_path).resolve()
    clips = json.loads(resolved_clips.read_text(encoding="utf-8-sig"))
    if not isinstance(clips, list) or not clips:
        raise ValueError("clips 必须是非空数组")
    entries = []
    for clip in clips:
        if not isinstance(clip, dict):
            raise ValueError("每条 clip 必须是对象")
        media = Path(clip["path"]).expanduser()
        media = (media if media.is_absolute() else resolved_clips.parent / media).resolve()
        start = round(float(clip["start_sec"]) * 1_000_000)
        duration = round(float(clip["duration_sec"]) * 1_000_000)
        if not media.is_file() or start < 0 or duration <= 0:
            raise ValueError(f"clip 路径或时间无效：{clip}")
        entries.append((media, start, duration, str(clip.get("label") or media.stem)))
    entries.sort(key=lambda entry: entry[1])
    for previous, following in zip(entries, entries[1:]):
        if following[1] < previous[1] + previous[2]:
            raise ValueError("空镜片段重叠")
    return entries


def _rebase_external_relative_media(draft: dict, source_dir: Path) -> None:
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


def _append_overlay_track(
    draft: dict,
    entries: list[tuple[Path, int, int, str]],
    *,
    track_name: str,
    render_index: int | None,
) -> None:
    tracks = draft["tracks"]
    materials_root = draft.setdefault("materials", {})
    materials = materials_root.setdefault("videos", [])
    speeds = materials_root.setdefault("speeds", [])
    segments = []
    layer = render_index
    if layer is None:
        layer = max((segment.get("render_index", 0) for track in tracks if track.get("type") == "video"
                     for segment in track["segments"]), default=0) + 1
    for track in tracks:
        if (track.get("type") == "video" and track.get("draft_compose_source") == "overlay"
                and track.get("name") == track_name and (render_index is None or any(
                    isinstance(segment, dict) and segment.get("render_index") == layer
                    for segment in track.get("segments", [])))):
            raise ValueError(f"工具轨已存在：{track_name}（层序 {layer}），请从口播母稿重建")
    for media, start, duration, label in entries:
        mid, sid = uuid.uuid4().hex.upper(), uuid.uuid4().hex.upper()
        sp = _new_speed_material(1.0)
        speeds.append(sp)
        materials.append({**deepcopy(_VIDEO_DEFAULTS), "id": mid, "path": str(media), "type": "video",
                          "material_name": label, "duration": duration,
                          "width": 1080, "height": 1920, "has_audio": False})
        segments.append({"id": sid, "material_id": mid, "target_timerange": {"start": start, "duration": duration},
                         "source_timerange": {"start": 0, "duration": duration},
                         **deepcopy(_SEGMENT_DEFAULTS),
                         "clip": deepcopy(_CLIP_DEFAULTS),
                         "extra_material_refs": [sp["id"]],
                         "render_index": layer,
                         "visible": True, "speed": 1.0, "volume": 0.0, "name": label})
    tracks.append({"id": uuid.uuid4().hex.upper(), "type": "video", "name": track_name,
                   "attribute": 0, "flag": 0,
                   "draft_compose_source": "overlay", "segments": segments})


def _parse_layer_spec(spec: str) -> tuple[Path, int, str]:
    """Parse '<clips.json>:<render_index>[:<track_name>]' safely even with Windows drive letters."""
    parts3 = spec.rsplit(":", 2)
    if len(parts3) == 3 and parts3[0] and parts3[2] and re.fullmatch(r"-?\d+", parts3[1]):
        return Path(parts3[0]), int(parts3[1]), parts3[2]
    parts2 = spec.rsplit(":", 1)
    if len(parts2) == 2 and parts2[0] and re.fullmatch(r"-?\d+", parts2[1]):
        return Path(parts2[0]), int(parts2[1]), "空镜"
    raise ValueError(f"--layer 格式无效，应为 <clips.json>:<render_index>[:<track_name>]：{spec}")


def compose_overlays(
    draft_path: str | Path,
    layers: list[tuple[str | Path, int | None, str]],
    out: str | Path,
    skip_process_check: bool = False,
) -> dict:
    """按层序一次合并连续回填的轨道。

    若后续还要回填 namebar (11200) 或 hunyuan-icon-gen (11500)，切勿在本次混入
    纯文字排版 (12000)。完整多轨合轨请使用 scripts/pipeline_compose.py。
    """
    if not layers:
        raise ValueError("layers 必须是非空列表")
    for _, render_index, _ in layers:
        if render_index is not None and type(render_index) is not int:
            raise ValueError("render_index 必须为整数")
    assert_jianying_closed(skip_process_check)
    draft_path, out = Path(draft_path).resolve(), Path(out).resolve()
    raw = draft_path.read_bytes()
    draft = parse_draft(raw, draft_path)
    source_dir = draft_path.parent
    if out.exists() or out == source_dir or source_dir in out.parents:
        raise ValueError("输出目录必须是新的独立目录")

    original = _verify_draft_data(draft, raw, source_dir)
    if not original["ok"]:
        raise ValueError("源草稿校验失败：" + "; ".join(original["problems"]))

    prepared = []
    for idx, (clips_path, render_index, track_name) in enumerate(layers):
        entries = _load_overlay_entries(clips_path)
        if any(s + d > original["duration_us"] for _, s, d, _ in entries):
            raise ValueError("空镜超过主轨总时长")
        prepared.append((idx, render_index, track_name, entries))

    # Stable bottom-to-top sort: explicit integer layers ordered ascending, None appended in input order.
    prepared.sort(key=lambda item: (item[1] is None, item[1] if item[1] is not None else 0, item[0]))
    _rebase_external_relative_media(draft, source_dir)
    for _, render_index, track_name, entries in prepared:
        _append_overlay_track(draft, entries, track_name=track_name, render_index=render_index)

    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".draft-compose-", dir=out.parent) as staging:
        staged = Path(staging) / "draft"
        shutil.copytree(source_dir, staged)
        target = staged / draft_path.name
        rendered_bytes = json.dumps(draft, ensure_ascii=False, indent=2).encode("utf-8")
        target.write_bytes(rendered_bytes)
        result = _verify_draft_data(draft, rendered_bytes, staged)
        if not result["ok"]:
            raise ValueError("输出草稿校验失败：" + "; ".join(result["problems"]))
        if out.exists():
            raise ValueError("输出目录已存在")
        staged.rename(out)
        return result


def overlay(draft_path: str | Path, clips_path: str | Path, out: str | Path,
            track_name: str = "空镜", skip_process_check: bool = False, *, render_index: int | None = None) -> dict:
    return compose_overlays(draft_path, [(clips_path, render_index, track_name)], out,
                            skip_process_check=skip_process_check)


def _clean_subtitle_text(text: str) -> tuple[str, list[int]]:
    # Each old character boundary maps to the number of retained characters before it.
    output = []
    boundaries = [0]
    edge_chars = " ,，、。"
    for part, line in enumerate(re.split(r"(\r\n|\r|\n)", text)):
        start, end = 0, len(line)
        if part % 2 == 0:
            start = len(line) - len(line.lstrip(edge_chars))
            end = len(line.rstrip(edge_chars))
        for i, char in enumerate(line):
            if start <= i < end:
                if char in " ,，":
                    if not output or output[-1] != " ":
                        output.append(" ")
                else:
                    output.append(char)
            boundaries.append(len(output))
    return "".join(output), boundaries


def _remap_subtitle_styles(styles: list, boundaries: list[int]) -> list:
    mapped = []
    last = len(boundaries) - 1
    for style in styles:
        if not isinstance(style, dict) or "range" not in style:
            mapped.append(style)
            continue
        span = style["range"]
        if not isinstance(span, list) or len(span) != 2 or any(type(i) is not int for i in span):
            continue
        start, end = (boundaries[min(last, max(0, i))] for i in span)
        if start < end:
            mapped.append({**style, "range": [start, end]})
    return mapped


_HIGHLIGHT_YELLOW_RGB = [1.0, 245 / 255, 137 / 255]
_DEFAULT_SUBTITLE_FONT_PATH = "C:/Users/Administrator/AppData/Local/Microsoft/Windows/Fonts/思源宋体 Bold.otf"
_DEFAULT_SUBTITLE_SHADOW = {
    "alpha": 0.55,
    "angle": 135.0,
    "color": [0.0, 0.0, 0.0],
    "diffuse": 0.05,
    "distance": 8.0,
    "thickness_projection_enable": False,
}
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}


def _apply_subtitle_style(styles: list, *, font_path: str | None, apply_shadow: bool) -> tuple[list, bool]:
    if not font_path and not apply_shadow:
        return styles, False
    changed = False
    updated = []
    for style in styles:
        if not isinstance(style, dict):
            updated.append(style)
            continue
        copied = deepcopy(style)
        if font_path:
            font = copied.get("font")
            if not isinstance(font, dict) or font.get("path") != font_path or font.get("id") != "":
                copied["font"] = {"id": "", "path": font_path}
                changed = True
        if apply_shadow:
            shadows = copied.get("shadows")
            if not isinstance(shadows, list) or not shadows:
                copied["shadows"] = [deepcopy(_DEFAULT_SUBTITLE_SHADOW)]
                changed = True
        updated.append(copied)
    return updated, changed


def _color_close(actual: object, expected: list[float]) -> bool:
    return (isinstance(actual, list) and len(actual) == 3
            and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                    and abs(float(v) - e) < 1e-4 for v, e in zip(actual, expected)))


def _recolor_highlight_styles(styles: list) -> tuple[list, bool]:
    changed = False
    updated = []
    for style in styles:
        if not isinstance(style, dict):
            updated.append(style)
            continue
        fill = style.get("fill")
        solid = fill.get("content", {}).get("solid") if isinstance(fill, dict) and isinstance(fill.get("content"), dict) else None
        if isinstance(solid, dict) and "color" in solid and not _color_close(solid["color"], _HIGHLIGHT_YELLOW_RGB):
            copied = deepcopy(style)
            copied["fill"]["content"]["solid"]["color"] = list(_HIGHLIGHT_YELLOW_RGB)
            updated.append(copied)
            changed = True
        else:
            updated.append(style)
    return updated, changed


def _clean_subtitles(draft: dict, *, font_path: str | None = None, apply_shadow: bool = False, colors=None) -> dict:
    stats = {"cleaned_texts": 0, "removed_commas": 0, "recolored_highlights": 0}
    if font_path or apply_shadow:
        stats["styled_texts"] = 0
    materials = draft.get("materials")
    rows = materials.get("texts") if isinstance(materials, dict) else None
    if not isinstance(rows, list):
        return stats

    highlight_ids = set()
    for track in draft.get("tracks", []):
        if not isinstance(track, dict) or track.get("type") != "text":
            continue
        tname = str(track.get("name", "")).casefold()
        if "重点" in tname or "highlight" in tname:
            for seg in track.get("segments", []):
                if isinstance(seg, dict) and isinstance(seg.get("material_id"), str):
                    highlight_ids.add(seg["material_id"])

    for row in rows:
        content = row.get("content") if isinstance(row, dict) else None
        if not isinstance(content, str):
            continue
        try:
            payload = json.loads(content)
        except json.JSONDecodeError:
            payload = None
            text = content
        else:
            if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
                continue
            text = payload["text"]

        cleaned, boundaries = _clean_subtitle_text(text)
        recolored = False
        styled = False
        if payload is None:
            if cleaned == text:
                continue
            row["content"] = cleaned
        else:
            styles = payload.get("styles")
            mapped = _remap_subtitle_styles(styles, boundaries) if isinstance(styles, list) else styles
            if isinstance(mapped, list) and row.get("id") in highlight_ids:
                mapped, recolored = _recolor_highlight_styles(mapped)
            if isinstance(mapped, list) and (font_path or apply_shadow):
                mapped, styled = _apply_subtitle_style(mapped, font_path=font_path, apply_shadow=apply_shadow)
            if colors and isinstance(mapped, list) and row.get("id") not in highlight_ids:
                mapped = deepcopy(mapped)
                for style in mapped:
                    if not isinstance(style, dict):
                        continue
                    solid = style.get("fill", {}).get("content", {}).get("solid")
                    if isinstance(solid, dict):
                        solid["color"] = [v / 255 for v in bytes.fromhex(colors["color"][1:])]
                    for shadow in style.get("shadows", []):
                        if isinstance(shadow, dict):
                            shadow["color"] = [v / 255 for v in bytes.fromhex(colors["shadow_color"][1:])]
                styled = styled or mapped != styles
            if cleaned == text and mapped == styles and not recolored and not styled:
                continue
            payload["text"] = cleaned
            if isinstance(styles, list):
                payload["styles"] = mapped
            row["content"] = json.dumps(payload, ensure_ascii=False)
        if cleaned != text:
            stats["cleaned_texts"] += 1
            stats["removed_commas"] += text.count(",") + text.count("，")
        if recolored:
            stats["recolored_highlights"] += 1
        if styled:
            stats["styled_texts"] += 1
    return stats


def clean_subtitles(draft_path: str | Path, out_path: str | Path | None = None, *,
                    font_path: str | None = None, apply_shadow: bool = False) -> dict:
    """Clean subtitle text and remap its half-open style ranges."""
    assert_jianying_closed()
    src = Path(draft_path).resolve()
    dst = Path(out_path).resolve() if out_path else src
    draft = assert_unencrypted_draft(src)
    stats = _clean_subtitles(draft, font_path=font_path, apply_shadow=apply_shadow)
    if dst.parent != src.parent:
        _require_valid_draft(src, "源草稿校验失败")
        for kind in ("videos", "audios"):
            for row in draft["materials"].get(kind, []):
                for field in ("path", "local_path"):
                    value = row.get(field)
                    if value and not Path(value).is_absolute():
                        row[field] = str((src.parent / value).resolve())
    verified = _write_verified_draft(draft, dst, dst.parent, "字幕清理后草稿校验失败")
    return {"ok": True, **stats, "sha256": verified["sha256"]}


_VOICE_CATEGORY = "01_口播"
_AUDIO_CATEGORY = "07_音效"
_OTHER_CATEGORY = "08_其他素材"
_VIDEO_CATEGORIES = {
    "纯文字排版": "03_纯文字排版",
    "图标叠加": "04_混元图标",
    "章节进度条": "05_章节进度条",
    "人名条": "06_人名条",
}
_OVERLAY_CATEGORY = "02_AI空镜"


def _video_category(track: dict, on_main_timeline: bool) -> str:
    name = str(track.get("name", "")).casefold()
    if track.get("hunyuan_icon_managed") is True:
        return _VIDEO_CATEGORIES["图标叠加"]
    for match, category in _VIDEO_CATEGORIES.items():
        if match in name:
            return category
    if "空镜" in name or "overlay" in name or _known_overlay(track):
        return _OVERLAY_CATEGORY
    return _VOICE_CATEGORY if on_main_timeline else _OTHER_CATEGORY


def _pack_media(draft: dict, source_dir: Path) -> tuple[list, dict[Path, str]]:
    tracks = [track for track in draft["tracks"] if isinstance(track, dict)]
    video_tracks = [track for track in tracks if track.get("type") == "video"]
    _, _, main_indices = _analyze_video_timeline(video_tracks, [])
    video_categories = {}
    for i, track in enumerate(video_tracks):
        category = _video_category(track, i in main_indices)
        for segment in track["segments"]:
            mid = segment["material_id"]
            video_categories[mid] = min(category, video_categories.get(mid, category))

    referenced = set(video_categories)
    for track in tracks:
        segments = track.get("segments")
        if not isinstance(segments, list):
            continue
        for segment in segments:
            if not isinstance(segment, dict):
                continue
            if isinstance(segment.get("material_id"), str):
                referenced.add(segment["material_id"])
            refs = segment.get("extra_material_refs")
            if isinstance(refs, list):
                referenced.update(ref for ref in refs if isinstance(ref, str))

    rows = []
    categories = {}
    for kind in ("videos", "audios"):
        table = draft["materials"].get(kind, [])
        draft["materials"][kind] = [row for row in table if row.get("id") in referenced]
        for row in draft["materials"][kind]:
            source = _resolve_material(_material_path(row), source_dir).resolve()
            category = (_AUDIO_CATEGORY if kind == "audios"
                        else video_categories.get(row["id"], _OTHER_CATEGORY))
            categories[source] = min(category, categories.get(source, category))
            rows.append((row, source))
    return rows, categories


def _sync_packed_meta_info(source_dir: Path, staged: Path, out: Path, draft: dict,
                           rows: list, destinations: dict[Path, Path]) -> int:
    meta_src = source_dir / "draft_meta_info.json"
    if not meta_src.is_file():
        return 0
    try:
        meta = json.loads(meta_src.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        shutil.copyfile(meta_src, staged / meta_src.name)
        return 0
    if not isinstance(meta, dict):
        shutil.copyfile(meta_src, staged / meta_src.name)
        return 0

    audio_ids = {row.get("id") for row in draft.get("materials", {}).get("audios", []) if isinstance(row, dict)}
    seen_paths: set[str] = set()
    library_items: list[dict] = []
    for row, source in rows:
        final_path = out / destinations[source]
        posix_path = final_path.as_posix()
        key = posix_path.casefold()
        if key in seen_paths:
            continue
        seen_paths.add(key)
        is_audio = row.get("id") in audio_ids
        is_image = (not is_audio) and (
            str(row.get("type", "")).casefold() == "photo" or final_path.suffix.lower() in _IMAGE_SUFFIXES
        )
        metetype = "music" if is_audio else ("photo" if is_image else "video")
        raw_dur = row.get("duration")
        duration_us = float(raw_dur) if isinstance(raw_dur, (int, float)) and not isinstance(raw_dur, bool) and raw_dur > 0 else 5_000_000.0
        width = int(row.get("width")) if isinstance(row.get("width"), int) and row.get("width", 0) > 0 else (0 if is_audio else 1080)
        height = int(row.get("height")) if isinstance(row.get("height"), int) and row.get("height", 0) > 0 else (0 if is_audio else 1920)
        library_items.append({
            "duration": duration_us,
            "extra_info": final_path.name,
            "file_Path": posix_path,
            "height": height,
            "md5": "",
            "metetype": metetype,
            "roughcut_time_range": {"duration": duration_us + 10_000.0, "start": 0},
            "type": 0,
            "width": width,
        })

    groups = meta.setdefault("draft_materials", [])
    if isinstance(groups, list):
        video_group = next((g for g in groups if isinstance(g, dict) and g.get("type") == 0), None)
        if video_group is None:
            video_group = {"type": 0, "value": []}
            groups.insert(0, video_group)
        video_group["value"] = library_items
    if "draft_fold_path" in meta:
        meta["draft_fold_path"] = out.as_posix()
    if "draft_name" in meta:
        meta["draft_name"] = out.name
    if "tm_duration" in meta and isinstance(draft.get("duration"), int):
        meta["tm_duration"] = draft["duration"]
    (staged / meta_src.name).write_text(
        json.dumps(meta, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return len(library_items)


def _stage_packed_draft(draft: dict, source_dir: Path, staged: Path, out: Path,
                        rows: list, categories: dict[Path, str], *,
                        sync_draft_info: bool = True, copy_workers: int = 4) -> dict:
    files_by_category = dict.fromkeys(sorted({
        _VOICE_CATEGORY, _OVERLAY_CATEGORY, *_VIDEO_CATEGORIES.values(), _AUDIO_CATEGORY, _OTHER_CATEGORY,
    }), 0)
    total_bytes = 0

    resources = staged / "Resources"
    resources.mkdir(parents=True)
    destinations = {}
    used_paths = set()
    copy_jobs: list[tuple[Path, Path, str]] = []
    for source, category in sorted(categories.items(), key=lambda item: (item[1], str(item[0]))):
        directory = resources / category
        directory.mkdir(exist_ok=True)
        destination = directory / source.name
        number = 2
        while str(destination).casefold() in used_paths or destination.exists():
            destination = directory / f"{number}_{source.name}"
            number += 1
        used_paths.add(str(destination).casefold())
        destinations[source] = destination.relative_to(staged)
        copy_jobs.append((source, destination, category))

    if copy_workers > 1 and len(copy_jobs) > 1:
        with ThreadPoolExecutor(max_workers=min(copy_workers, len(copy_jobs))) as pool:
            futures = [pool.submit(shutil.copyfile, src_f, dst_f) for src_f, dst_f, _ in copy_jobs]
            for fut in futures:
                fut.result()
    else:
        for src_f, dst_f, _ in copy_jobs:
            shutil.copyfile(src_f, dst_f)

    for _, destination, category in copy_jobs:
        files_by_category[category] += 1
        total_bytes += destination.stat().st_size

    content = staged / "draft_content.json"
    meta_material_count = _sync_packed_meta_info(source_dir, staged, out, draft, rows, destinations)

    # Verify the same resource layout in-memory before publishing absolute paths at the final location.
    for row, source in rows:
        row["path"] = str(destinations[source])
        if row.get("local_path"):
            row["local_path"] = row["path"]
    staged_check = _verify_draft_data(draft, b"{}", staged)
    if not staged_check["ok"]:
        raise ValueError("暂存草稿校验失败：" + "; ".join(staged_check["problems"]))

    for row, source in rows:
        row["path"] = str(out / destinations[source])
        if row.get("local_path"):
            row["local_path"] = row["path"]
    data = _draft_bytes(draft)
    content.write_bytes(data)
    if sync_draft_info:
        (staged / "draft_info.json").write_bytes(data)
    return {"files_by_category": files_by_category, "total_bytes": total_bytes,
            "meta_materials_synced": meta_material_count,
            "sha256": hashlib.sha256(data).hexdigest()}


def pack_draft(draft_path: str | Path, out_dir: str | Path, *,
               clean_subtitles: bool = True, repair_editable: bool = True,
               sync_draft_info: bool = True, skip_process_check: bool = False,
               subtitle_font_path: str | None = _DEFAULT_SUBTITLE_FONT_PATH,
               subtitle_shadow: bool = True, copy_workers: int = 4) -> dict:
    """Publish a verified draft with one local copy of each referenced media file."""
    if copy_workers < 1:
        raise ValueError("copy_workers 必须 >= 1")
    assert_jianying_closed(skip_process_check)
    src = Path(draft_path).resolve()
    requested = Path(out_dir)
    out = requested.resolve()
    if requested.is_symlink() or out.exists() or out == src.parent or out.is_relative_to(src.parent):
        raise ValueError("打包输出目录必须是新的独立目录，且不能位于源草稿目录内")
    raw = src.read_bytes()
    draft = parse_draft(raw, src)
    src_check = _verify_draft_data(draft, raw, src.parent)
    if not src_check["ok"]:
        raise ValueError("源草稿校验失败：" + "; ".join(src_check["problems"]))
    rows, categories = _pack_media(draft, src.parent)
    repair_stats = _repair_editable(draft) if repair_editable else {}
    subtitle_stats = (
        _clean_subtitles(draft, font_path=subtitle_font_path, apply_shadow=subtitle_shadow)
        if clean_subtitles
        else {"cleaned_texts": 0, "removed_commas": 0}
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".draft-pack-", dir=out.parent) as staging:
        staged = Path(staging) / "draft"
        package = _stage_packed_draft(
            draft, src.parent, staged, out, rows, categories, sync_draft_info=sync_draft_info, copy_workers=copy_workers,
        )
        if out.exists() or out.is_symlink():
            raise ValueError("输出目录已存在")
        staged.rename(out)
        try:
            verified = _require_valid_draft(out / "draft_content.json", "打包后草稿校验失败")
        except Exception:
            shutil.rmtree(out)
            raise

    return {"ok": True, "path": str(out), **package, **subtitle_stats, "repair_stats": repair_stats,
            "sha256": verified["sha256"]}


def _ledger_ref(path: str, batch_dir: Path) -> str:
    p = Path(path).expanduser()
    p = (p if p.is_absolute() else batch_dir / p).resolve()
    if not p.is_file() or p.stat().st_size == 0:
        raise ValueError(f"登记文件不存在或为空：{path}")
    return os.path.relpath(p, batch_dir) if p.is_relative_to(batch_dir) else str(p)


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _review_media(draft: Path, batch_dir: Path) -> list[dict]:
    content = assert_unencrypted_draft(draft)
    media = {}
    materials = content.get("materials", {})
    for kind in ("videos", "audios"):
        for item in materials.get(kind, []):
            value = _material_path(item)
            resolved = _resolve_material(value, draft.parent).resolve()
            if resolved not in media:
                media[resolved] = {"path": _ledger_ref(str(resolved), batch_dir),
                                   "sha256": _file_digest(resolved)}
    return sorted(media.values(), key=lambda row: row["path"])


def _review_semantics(plan: str, receipt: str, cut_id: str, batch_dir: Path, episode: str) -> dict:
    try:
        from .verify_cut_semantics import check_receipt
    except ImportError:
        from verify_cut_semantics import check_receipt
    plan_path = _resolve_material(plan, batch_dir).expanduser().resolve()
    receipt_path = _resolve_material(receipt, batch_dir).expanduser().resolve()
    if not check_receipt(plan_path, receipt_path):
        raise ValueError("语义计划或回执未通过当前证据核验，不能登记验收")
    records = json.loads(receipt_path.read_text(encoding="utf-8-sig"))["cuts"]
    matches = [record for record in records if record.get("cut_id") is not None
               and str(record["cut_id"]) == cut_id]
    if len(matches) != 1:
        raise ValueError("--cut-id 必须唯一匹配当前计划与回执中的本期 cut_id")
    record = matches[0]
    cut = json.loads(plan_path.read_text(encoding="utf-8-sig"))["cuts"][record["cut_index"]]
    if str(cut.get("episode", cut_id)) != episode:
        raise ValueError("本期 cut_id 与 episode 不符，异名时请在计划的 cut 内显式绑定 episode")
    evidence = []
    for role in ("primary", "secondary", "captions"):
        value = record.get(f"{role}_path")
        if value is not None:
            evidence.append({"path": _ledger_ref(value, batch_dir),
                             "sha256": record[f"{role}_sha256"]})
    return {"plan": _ledger_ref(str(plan_path), batch_dir),
            "plan_sha256": _file_digest(plan_path),
            "receipt": _ledger_ref(str(receipt_path), batch_dir),
            "receipt_sha256": _file_digest(receipt_path),
            "cut_id": record["cut_id"], "cut_index": record["cut_index"],
            "evidence": evidence}


@contextmanager
def exclusive_file(path, message):
    with path.open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError(message) from exc
        yield


def update_ledger(batch_dir: str | Path, subject: str, episode: str, dst: str,
                  sets: list[str] | None = None, shots: list[str] | None = None,
                  reviewer: str | None = None, plan: str | None = None,
                  receipt: str | None = None, cut_id: str | None = None,
                  replace_packaging: bool = False, *, before_commit=None) -> dict:
    batch_dir = Path(batch_dir).resolve()
    with exclusive_file(batch_dir / ".ledger.writer", "本批次正在登记，请稍后重试"):
        return _update_ledger(batch_dir, subject, episode, dst, sets, shots, reviewer, plan,
                              receipt, cut_id, replace_packaging, before_commit=before_commit)


def _update_ledger(batch_dir: str | Path, subject: str, episode: str, dst: str,
                  sets: list[str] | None = None, shots: list[str] | None = None,
                  reviewer: str | None = None, plan: str | None = None,
                  receipt: str | None = None, cut_id: str | None = None,
                  replace_packaging: bool = False, *, before_commit=None) -> dict:
    batch_dir = Path(batch_dir).resolve()
    if not all(x.strip() for x in (subject, episode, dst)):
        raise ValueError("subject、episode、dst 均不能为空")
    if Path(dst).suffix.lower() not in {".mov", ".mp4"} or not (batch_dir / dst).is_file() or Path(dst).name != dst:
        raise ValueError("dst 必须是批次目录中的实际视频文件名")
    path = batch_dir / "交付清单.json"
    original = path.read_bytes() if path.exists() else None
    data = json.loads(original.decode("utf-8-sig")) if original is not None else {"version": 1, "batch": batch_dir.name, "episodes": []}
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
    if replace_packaging:
        for key in ("hl", "sfx", "overlay", "shots"):
            files.pop(key, None)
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
    if (files.get("draft") != old_draft or reviewer is not None) and "review" in row:
        row.setdefault("review_history", []).append({"draft": old_draft, "review": row.pop("review")})
    if reviewer is not None:
        if not reviewer.strip() or not files.get("draft"):
            raise ValueError("验收需提供 reviewer 和 files.draft")
        if not all((plan, receipt, cut_id)):
            raise ValueError("验收需同时提供 --plan、--receipt 和 --cut-id")
        draft = (batch_dir / files["draft"]).resolve()
        result = verify_draft(draft)
        if not result["ok"] or draft.name != "draft_content.json":
            raise ValueError("最终草稿校验失败，不能登记验收")
        semantics = _review_semantics(plan, receipt, cut_id, batch_dir, episode)
        row["review"] = {"reviewer": reviewer.strip(), "sha256": result["sha256"],
                         "subject": subject, "episode": episode, "dst": dst,
                         "semantic": semantics, "media": _review_media(draft, batch_dir)}
    elif any((plan, receipt, cut_id)):
        raise ValueError("--plan、--receipt、--cut-id 仅用于 --reviewer 验收")
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=batch_dir, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.close()
            if before_commit:
                before_commit()
            if (path.read_bytes() if path.exists() else None) != original:
                raise ValueError("登记期间清单已变更，请核对后重试")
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
    comp = sub.add_parser(
        "compose",
        description="在内存中一次性按层序叠加连续回填的多条视频轨，避免重复复制和解析草稿。",
        epilog="若后续还要回填 namebar (11200) 或 hunyuan-icon-gen (11500)，切勿在本次混入"
               "纯文字排版 (12000)。完整多轨合轨请使用 scripts/pipeline_compose.py。",
    )
    comp.add_argument("--draft", required=True)
    comp.add_argument("--out", required=True)
    comp.add_argument("--layer", action="append", required=True,
                      help="叠加层规格：<clips.json>:<render_index>[:<track_name>]，可多次传入")
    comp.add_argument("--skip-process-check", action="store_true")
    rep = sub.add_parser("repair-editable", description="补齐剪映原生视频素材和片段字段，并建立独立的变速绑定。")
    rep.add_argument("draft")
    rep.add_argument("--out", help="可选输出路径，省略则原地原子更新")
    clean = sub.add_parser("clean-subtitles", description="清理字幕逗号并重算样式范围。")
    clean.add_argument("draft")
    clean.add_argument("--out", help="可选输出路径，省略则原地原子更新")
    clean.add_argument("--font-path", help="可选强制统一字幕字体路径（例如思源宋体 Bold.otf）")
    clean.add_argument("--apply-shadow", action="store_true", help="为缺失阴影的字幕补齐标准投影")
    pack = sub.add_parser("pack-draft", description="将引用的素材分类复制到独立的剪映工程目录。")
    pack.add_argument("draft")
    pack.add_argument("--out-dir", required=True)
    pack.add_argument("--copy-workers", type=int, default=4, help="素材复制并发数（至少为 1，默认 4；机械硬盘可设为 1）")
    pack.add_argument("--skip-process-check", action="store_true", help="打包到外部暂存目录时跳过剪映进程检测")
    pack.add_argument("--subtitle-font", default=_DEFAULT_SUBTITLE_FONT_PATH,
                      help="打包时统一字幕字体路径（默认思源宋体 Bold；传空串可跳过）")
    pack.add_argument("--subtitle-style", action=argparse.BooleanOptionalAction, default=True,
                      help="打包时统一字幕字体与标准投影（默认开启）")
    for flag, help_text in (
        ("clean-subtitles", "清理字幕逗号"),
        ("repair-editable", "补齐剪映原生编辑字段"),
        ("sync-draft-info", "同步写出字节一致的 draft_info.json"),
    ):
        pack.add_argument("--" + flag, action=argparse.BooleanOptionalAction,
                          default=True, help=help_text + "（默认开启）")
    led = sub.add_parser("ledger")
    for flag in ("batch-dir", "subject", "episode", "dst"):
        led.add_argument("--" + flag, required=True)
    led.add_argument("--set", nargs="+", action="append", default=[])
    led.add_argument("--add-shot", nargs="+", action="extend", default=[])
    led.add_argument("--replace-packaging", action="store_true", help="按本次完整包装结果刷新 hl/sfx/overlay/shots")
    led.add_argument("--reviewer")
    led.add_argument("--plan", help="本期或多期粗剪语义计划 JSON")
    led.add_argument("--receipt", help="通过的 schema_version=2 回执")
    led.add_argument("--cut-id", help="本期在计划与回执中的 id/cut_id")
    args = parser.parse_args(argv)
    try:
        if args.command == "verify-draft":
            result = verify_draft(args.draft, args.base_dir)
            print(json.dumps(result, ensure_ascii=False) if args.json else (f"通过，时长 {result['duration_us']} 微秒，SHA-256 {result['sha256']}" if result["ok"] else "\n".join(result["problems"])))
            return 0 if result["ok"] else 1
        if args.command == "overlay":
            result = overlay(args.draft, args.clips, args.out, args.track_name, args.skip_process_check,
                             render_index=args.render_index)
        elif args.command == "compose":
            parsed_layers = [_parse_layer_spec(spec) for spec in args.layer]
            result = compose_overlays(args.draft, parsed_layers, args.out,
                                      skip_process_check=args.skip_process_check)
        elif args.command == "repair-editable":
            result = repair_editable(args.draft, args.out)
        elif args.command == "clean-subtitles":
            result = clean_subtitles(args.draft, args.out, font_path=args.font_path,
                                     apply_shadow=args.apply_shadow)
        elif args.command == "pack-draft":
            result = pack_draft(args.draft, args.out_dir, clean_subtitles=args.clean_subtitles,
                                repair_editable=args.repair_editable, sync_draft_info=args.sync_draft_info,
                                skip_process_check=args.skip_process_check,
                                subtitle_font_path=(args.subtitle_font or None) if args.subtitle_style else None,
                                subtitle_shadow=args.subtitle_style, copy_workers=args.copy_workers)
        else:
            result = update_ledger(args.batch_dir, args.subject, args.episode, args.dst,
                                   [item for group in args.set for item in group], args.add_shot,
                                   args.reviewer, args.plan, args.receipt, args.cut_id, args.replace_packaging)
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
