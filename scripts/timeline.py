"""Read-only episode timeline for planned assets and exported Jianying drafts."""
from __future__ import annotations

import argparse
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import json
import math
from pathlib import Path
import sys

if __package__:
    from . import draft_compose, themes
else:
    import draft_compose
    import themes


MICROS = 1_000_000
ROOT = Path(__file__).resolve().parents[1]
LABELS = {"video": "主口播", "shots": "AI空镜", "chapter": "章节进度条", "namebar": "医生人名条",
          "icons": "图标叠加", "kinetic": "纯文字排版", "subtitles": "字幕", "highlights": "重点词",
          "sfx": "纯文字动效音效", "voice": "口播音轨", "audio": "其他音轨", "retake": "重拍避让", "icon_avoid": "已声明避让",
          "other": "其他轨道"}
LAYERS = {10000: "shots", 11000: "chapter", 11200: "namebar", 11500: "icons", 12000: "kinetic"}
AVOID = {"shots", "namebar", "kinetic", "retake"}
MANAGED = {*LAYERS.values(), "sfx"}
DEFAULT_RULES = {"subtitle_top": 0.77, "subtitle_bottom": 0.93, "side_margin": 0.06,
                 "minimum_cut_gap_s": 0.5, "maximum_quiet_gap_s": 18}
ICON_TAIL_TOLERANCE_US = 50_000
SYNC_TOLERANCE_US = 70_000


def _load(value):
    if isinstance(value, (str, Path)):
        return json.loads(Path(value).read_text(encoding="utf-8-sig"))
    return value


def _seconds(value) -> int:
    if type(value) not in (int, float, str, Decimal):
        raise ValueError("时间应为有限秒数")
    try:
        number = Decimal(str(value))
        if number.is_finite() and abs(number) <= MICROS:
            return round(number * MICROS)
    except InvalidOperation:
        pass
    raise ValueError("时间应为有限秒数")


def _interval(start: int, end: int) -> dict:
    return {"start_us": start, "end_us": end, "duration_us": end - start,
            "start_s": start / MICROS, "end_s": end / MICROS, "duration_s": (end - start) / MICROS}


def _rect(value):
    if (isinstance(value, (list, tuple)) and len(value) == 4
            and all(type(x) in (int, float) and math.isfinite(x) for x in value)
            and value[0] < value[2] and value[1] < value[3]):
        return list(value)
    return None


@lru_cache(maxsize=1)
def _icon_defaults():
    return _load(ROOT / "hunyuan-icon-gen" / "tokens.json")["jianying_track_defaults"]


def _icon_bounds(item, canvas, *, segment: bool):
    width, height = canvas["width"], canvas["height"]
    if segment:
        clip = item.get("clip")
        if not isinstance(clip, dict):
            return None
        transform, scale_config = clip.get("transform"), clip.get("scale")
        if not isinstance(transform, dict) or not isinstance(scale_config, dict):
            return None
        x, y, scale = transform.get("x"), transform.get("y"), scale_config.get("x")
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in (x, y, scale)):
            return None
        x, y = (x + 1) * width / 2, (0.5 - y) * height
    else:
        defaults = _icon_defaults()
        center = defaults["safe_corners"].get(item.get("corner", defaults["default_corner"]))
        scale = item.get("scale", defaults["default_scale"])
        if center is None or type(scale) not in (int, float) or not math.isfinite(scale):
            return None
        x, y = center["x_px"] * width / 1080, center["y_px"] * height / 1920
    half = min(width, height) * scale / 2
    return _rect([round(x - half, 2), round(y - half, 2), round(x + half, 2), round(y + half, 2)])


def _draft_kind(track, main: bool) -> str:
    name = "".join(str(track.get("name", "")).casefold().split())
    kind = track.get("type")
    if kind == "text":
        return "highlights" if "重点" in name or "highlight" in name else "subtitles"
    if kind == "audio":
        if track.get("kinetic_sfx_managed") or "纯文字动效音效" in name:
            return "sfx"
        return "voice" if any(key in name for key in ("口播", "voiceover", "narration")) else "audio"
    if kind != "video":
        return "other"
    for field, mapping in (("namebar_managed", "namebar"), ("hunyuan_icon_managed", "icons")):
        if track.get(field):
            return mapping
    for token, mapping in (("空镜", "shots"), ("章节进度条", "chapter"), ("人名条", "namebar"),
                           ("图标叠加", "icons"), ("纯文字排版", "kinetic"), ("重拍", "retake")):
        if token in name:
            return mapping
    layers = {row.get("render_index", 0) for row in track.get("segments", [])
              if isinstance(row, dict) and type(row.get("render_index", 0)) is int}
    if len(layers) == 1 and next(iter(layers)) in LAYERS:
        return LAYERS[next(iter(layers))]
    return "video" if main else "other"


def _manifest_rows(value, key: str, *, require_object: bool = False) -> list:
    if isinstance(value, dict):
        value = value.get(key)
    elif require_object:
        raise ValueError(f"清单须为包含 {key} 数组的对象")
    if not isinstance(value, list):
        raise ValueError(f"{key} 必须是数组")
    return value


def _manifest_timing(row):
    start = _seconds(row.get("start_s", row.get("start_sec")))
    if "end_s" in row and "duration_s" not in row and "duration_sec" not in row:
        return start, _seconds(row["end_s"])
    end = start + _seconds(row.get("duration_s", row.get("duration_sec")))
    if "end_s" in row and abs(end - _seconds(row["end_s"])) > 1:
        raise ValueError("end_s 与开始、时长不一致")
    return start, end


def _placement_metadata(manifest, key):
    if not isinstance(manifest, dict) or key not in manifest:
        return {}
    result = {}
    for row in _manifest_rows(manifest, key):
        if not isinstance(row, dict):
            continue
        try:
            timing = _manifest_timing(row)
        except ValueError:
            continue
        result[timing] = row
    return result


def _caption_labels(draft):
    materials = draft.get("materials")
    rows = materials.get("texts") if isinstance(materials, dict) else None
    if not isinstance(rows, list):
        return {}
    labels = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not isinstance(row.get("content"), str):
            continue
        text = row["content"]
        try:
            parsed = json.loads(text)
        except ValueError:
            pass
        else:
            text = parsed.get("text") if isinstance(parsed, dict) else text
        if isinstance(text, str) and text.strip():
            labels[row["id"]] = " ".join(text.split())[:100]
    return labels


def _ordered(ranges):
    return sorted(ranges, key=lambda row: (row["start_us"], row["end_us"], row["id"]))


def _overlaps(first, second):
    """Return positive-width intersections of two start-ordered interval lists."""
    offset = 0
    for left in first:
        while offset < len(second) and second[offset]["end_us"] <= left["start_us"]:
            offset += 1
        for index in range(offset, len(second)):
            right = second[index]
            if right["start_us"] >= left["end_us"]:
                break
            start, end = max(left["start_us"], right["start_us"]), min(left["end_us"], right["end_us"])
            if start < end:
                yield left, right, start, end


def _gaps(ranges, duration):
    end = 0
    for row in ranges:
        if row["start_us"] > end:
            yield end, row["start_us"]
        end = max(end, row["end_us"])
    if end < duration:
        yield end, duration


def _intersects_rect(left, right):
    return left[0] < right[2] and right[0] < left[2] and left[1] < right[3] and right[1] < left[3]


def analyze(draft: dict, *, duration_us: int | None = None, empty_shots=None, chapter_bar=None,
            namebar_manifest=None, icon_placements=None, kinetic_clips=None, kinetic_manifest=None,
            namebar_metadata=None, icon_metadata=None, sfx_plan=None, avoid_ranges=None, theme=None,
            allow_draft_track_overlap: bool = False) -> dict:
    """Return serializable timing, placement evidence and issues without opening media.

    Manifests accept paths or decoded JSON. Add planned clips before publication, or
    pass the finished draft alone with metadata-only kinetic_manifest and theme.
    """
    issues = []

    def issue(severity, code, message, *rows, span=None):
        item = {"severity": severity, "code": code, "message": message,
                "range_ids": [row["id"] for row in rows]}
        if span is not None:
            item.update(_interval(*span))
        issues.append(item)

    draft = _load(draft)
    if not isinstance(draft, dict) or not isinstance(draft.get("tracks"), list):
        raise ValueError("时间轴需明文草稿对象及 tracks 数组")
    video_tracks = [row for row in draft["tracks"] if isinstance(row, dict) and row.get("type") == "video"]
    actual_duration, _, main = draft_compose._analyze_video_timeline(video_tracks, [])
    declared = draft.get("duration")
    duration = duration_us if duration_us is not None else actual_duration
    if type(duration) is not int or duration <= 0:
        duration = 0
        issue("block", "missing_episode_duration", "无法从主口播获得有效全片时长")
    elif type(declared) is int and abs(duration - declared) > SYNC_TOLERANCE_US:
        issue("review", "draft_duration_mismatch", f"草稿声明时长与主口播末尾相差 {abs(duration - declared) / MICROS:.3f}s")
    raw_canvas = draft.get("canvas_config")
    if not isinstance(raw_canvas, dict):
        raw_canvas = {}
    canvas = {key: raw_canvas[key] if type(raw_canvas.get(key)) is int and raw_canvas[key] > 0 else default
              for key, default in (("width", 1080), ("height", 1920))}
    if theme is not None:
        rules = themes.validate_resolved(_load(theme))["styles"]["timeline"]
    else:
        rules = DEFAULT_RULES
    width, height = canvas["width"], canvas["height"]
    safe_rect = [round(width * rules["side_margin"], 2), round(height * rules["subtitle_top"], 2),
                 round(width * (1 - rules["side_margin"]), 2), round(height * rules["subtitle_bottom"], 2)]
    draft_video_index = {id(row): index for index, row in enumerate(video_tracks)}
    sources = {"shots": empty_shots, "chapter": chapter_bar, "namebar": namebar_manifest,
               "icons": icon_placements, "kinetic": kinetic_clips, "sfx": sfx_plan}
    tracks, grouped = [], defaultdict(list)
    captions = _caption_labels(draft)
    metadata = {}
    for kind, value, key in (("namebar", namebar_metadata, "items"), ("icons", icon_metadata, "items"),
                             ("kinetic", kinetic_manifest, "clips")):
        try:
            document = _load(value)
            metadata[kind] = (document, _placement_metadata(document, key))
        except (OSError, ValueError) as exc:
            issue("review", "unreadable_timeline_metadata", f"{LABELS[kind]}时序证据无法读取：{exc}")

    def add_track(track_id, kind, label, rows, *, source):
        ordered = _ordered(rows)
        tracks.append({"id": track_id, "kind": kind, "label": label, "source": source, "ranges": ordered})
        grouped[kind].extend(ordered)

    def add_range(rows, track_id, kind, index, row, start, end, *, source):
        track_label = LABELS[kind]
        if start < 0 or end <= start:
            issue("block" if source == "plan" or kind in MANAGED else "review", "invalid_range",
                  f"{track_label}第 {index} 段时码无效：{start / MICROS:g}–{end / MICROS:g}s")
            return
        range_id = f"{track_id}:{index}"
        placement = metadata.get(kind, (None, {}))[1].get((start, end), {}) if source == "draft" else row
        media_label = (row.get("label") or row.get("name") or placement.get("label") or placement.get("keyword")
                       or placement.get("concept_id") or placement.get("subtitle_ref") or placement.get("id"))
        if not media_label and kind in {"subtitles", "highlights"} and isinstance(row.get("material_id"), str):
            media_label = captions.get(row["material_id"])
        data = {"id": range_id, "label": str(media_label or track_label), "track_id": track_id,
                "source": source, **_interval(start, end)}
        rect = _rect(row.get("bounds_px")) or _rect(placement.get("bounds_px"))
        rect_basis = "declared"
        if rect is None and kind == "icons":
            rect = _icon_bounds(row, canvas, segment=source == "draft")
            rect_basis = "icon_transform"
        if rect is not None:
            data.update(rect=rect, rect_basis=rect_basis)
        if source == "plan" and isinstance(row.get("beat_id"), str):
            data["beat_id"] = row["beat_id"]
        if kind == "kinetic" and isinstance(placement.get("id"), str):
            data["beat_id"] = placement["id"]
        if duration and end > duration:
            if kind == "icons" and source == "plan" and end - duration <= ICON_TAIL_TOLERANCE_US:
                data.update(_interval(start, duration) if start < duration else _interval(start, end))
                severity = "review" if start < duration else "block"
            else:
                severity = "block" if kind in MANAGED or source == "plan" else "review"
            issue(severity, "episode_overrun", f"{track_label}第 {index} 段超出主轨总时长", data,
                  span=(max(start, duration), end))
        rows.append(data)

    for index, track in enumerate(draft["tracks"], 1):
        if not isinstance(track, dict) or not isinstance(track.get("segments"), list):
            continue
        kind = _draft_kind(track, draft_video_index.get(id(track)) in main)
        # Managed modules replace their earlier generated tracks when rerun.
        replaced = ((kind == "namebar" and track.get("namebar_managed"))
                    or (kind == "icons" and track.get("hunyuan_icon_managed"))
                    or (kind == "sfx" and track.get("kinetic_sfx_managed")))
        if replaced and sources.get(kind) is not None:
            continue
        track_id = f"draft:{index}"
        rows = []
        for sequence, row in enumerate(track["segments"], 1):
            timing = row.get("target_timerange") if isinstance(row, dict) else None
            if not isinstance(timing, dict) or any(type(timing.get(key)) is not int for key in ("start", "duration")):
                if kind in MANAGED:
                    issue("block", "missing_range", f"{LABELS[kind]}第 {sequence} 段缺少有效的微秒时码")
                continue
            if row.get("visible") is False:
                continue
            add_range(rows, track_id, kind, sequence, row, timing["start"],
                      timing["start"] + timing["duration"], source="draft")
        add_track(track_id, kind, str(track.get("name") or LABELS[kind]), rows, source="draft")

    loaded = {}
    for kind, value in sources.items():
        if value is None:
            continue
        track_id, rows = f"plan:{kind}", []
        try:
            manifest = loaded[kind] = _load(value)
            if kind in {"shots", "chapter"} and not isinstance(manifest, list):
                raise ValueError("clips 必须是数组")
            key = "items" if kind in {"namebar", "icons", "sfx"} else "clips"
            entries = _manifest_rows(manifest, key, require_object=key == "items")
        except (OSError, ValueError) as exc:
            issue("block", "invalid_manifest", f"{LABELS[kind]}清单无效：{exc}")
            continue
        for index, row in enumerate(entries, 1):
            try:
                if not isinstance(row, dict):
                    raise ValueError("片段须为对象")
                start, end = _manifest_timing(row)
            except ValueError as exc:
                issue("block", "invalid_range", f"{LABELS[kind]}第 {index} 段时码无效：{exc}")
                continue
            add_range(rows, track_id, kind, index, row, start, end, source="plan")
        add_track(track_id, kind, LABELS[kind], rows, source="plan")

    placements = loaded.get("icons", metadata.get("icons", ({}, {}))[0])
    explicit_avoid = placements.get("avoid_ranges") if isinstance(placements, dict) else None
    for name, source in (("retake", avoid_ranges), ("icon_avoid", explicit_avoid)):
        if source is None:
            continue
        try:
            rows = [_load(entry) for entry in source] if isinstance(source, (list, tuple)) else [_load(source)]
            if not rows or isinstance(rows[0], dict) and "start_s" in rows[0]:
                rows = [rows]
            for index, item in enumerate((entry for document in rows for entry in _manifest_rows(document, "ranges")), 1):
                if not isinstance(item, dict):
                    raise ValueError("避让片段须为对象")
                start, end = _manifest_timing(item)
                add_range(grouped[name], f"plan:{name}", name, index, item, start, end, source="plan")
        except (OSError, ValueError) as exc:
            issue("block", "invalid_avoid_manifest", f"避让区间清单无效：{exc}")
    for kind in ("retake", "icon_avoid"):
        rows = [row for row in grouped[kind] if row["source"] == "plan"]
        if rows:
            tracks.append({"id": f"plan:{kind}", "kind": kind, "label": LABELS[kind], "source": "plan",
                           "ranges": _ordered(rows)})
    for kind in grouped:
        grouped[kind] = _ordered(grouped[kind])

    for track in tracks:
        if track["kind"] not in MANAGED:
            continue
        previous = None
        for row in track["ranges"]:
            if previous and previous["end_us"] > row["start_us"]:
                issue("block", "track_overlap", f"{track['label']}同轨片段重叠", previous, row,
                      span=(row["start_us"], min(row["end_us"], previous["end_us"])))
            if previous is None or row["end_us"] > previous["end_us"]:
                previous = row

    for kind in (*sorted(AVOID), "icon_avoid"):
        for icon, obstacle, start, end in _overlaps(grouped["icons"], grouped[kind]):
            permitted = kind in {"shots", "namebar", "kinetic"} and allow_draft_track_overlap
            if kind == "kinetic" and isinstance(placements, dict) and placements.get("allow_kinetic_overlap") is True:
                permitted = True
            issue("review" if permitted else "block", "icon_avoid_overlap",
                  f"图标叠加与{LABELS[kind]}重叠", icon, obstacle, span=(start, end))

    for front, back in (("kinetic", "shots"), ("kinetic", "namebar"), ("namebar", "shots")):
        for left, right, start, end in _overlaps(grouped[front], grouped[back]):
            issue("review", "visual_stack", f"{LABELS[front]}与{LABELS[back]}同屏，复核遮挡和内容优先级",
                  left, right, span=(start, end))

    for kind in ("chapter", "namebar", "icons", "kinetic", "highlights"):
        for row in grouped[kind]:
            rect = row.get("rect")
            if rect and _intersects_rect(rect, safe_rect):
                issue("block" if kind == "icons" else "review", "subtitle_safe_zone",
                      f"{LABELS[kind]}画面范围进入字幕安全区", row,
                      span=(row["start_us"], row["end_us"]))
    for row in grouped["subtitles"]:
        rect = row.get("rect")
        if rect and (rect[0] < safe_rect[0] or rect[1] < safe_rect[1] or rect[2] > safe_rect[2] or rect[3] > safe_rect[3]):
            issue("review", "subtitle_outside_safe_zone", "字幕画面范围超出字幕安全区", row,
                  span=(row["start_us"], row["end_us"]))
    for kind in ("subtitles", "highlights"):
        for icon, caption, start, end in _overlaps(grouped["icons"], grouped[kind]):
            if icon.get("rect") and caption.get("rect") and _intersects_rect(icon["rect"], caption["rect"]):
                issue("block", "icon_caption_overlap", f"图标遮挡{LABELS[kind]}", icon, caption, span=(start, end))

    if grouped["voice"]:
        for start, end in _gaps(grouped["voice"], duration):
            if end - start > 250_000:
                issue("review", "voice_coverage_gap", "标记为口播的独立音轨在此段缺少覆盖，复核是否为留白或音画错位",
                      span=(start, end))

    try:
        cue_manifest = metadata.get("kinetic", (None, {}))[0] if kinetic_manifest is not None else loaded.get("kinetic")
        _check_sync(grouped["kinetic"], grouped["sfx"], cue_manifest, issue)
    except (OSError, ValueError) as exc:
        issue("review", "unreadable_cue_manifest", f"音画同步依据无效：{exc}")
    _check_pacing(grouped, duration, rules, placements, issue)

    avoidance = _ordered([row for kind in (*sorted(AVOID), "icon_avoid") for row in grouped[kind]])
    unique = dict.fromkeys((row["start_s"], row["end_s"], row["label"]) for row in avoidance)
    exported = [{"start_s": start, "end_s": end, "label": label} for start, end, label in unique]
    counts = {level: sum(row["severity"] == level for row in issues) for level in ("block", "review")}
    issues.sort(key=lambda row: (row["severity"] != "block", row.get("start_us", -1), row["code"]))
    return {"schema_version": 1, "ok": counts["block"] == 0, "duration_us": duration, "duration_s": duration / MICROS,
            "canvas": canvas, "subtitle_safe_rect": safe_rect, "tracks": tracks, "avoid_ranges": exported,
            "issues": issues, "summary": counts}


def _check_sync(beats, sfx, manifest, issue):
    if not sfx and not isinstance(manifest, dict):
        return
    from bisect import bisect_left

    cues = defaultdict(list)
    if isinstance(manifest, dict):
        for event in _manifest_rows(manifest.get("sfx_events", []), "sfx_events"):
            if not isinstance(event, dict):
                raise ValueError("音效 cue 须为对象")
            cues[str(event.get("beat_id", ""))].append(_seconds(event.get("time_s")))
    authored_beats = {row["beat_id"]: row for row in beats if "beat_id" in row}
    all_cues = sorted(time for moments in cues.values() for time in moments)
    known_cues = {key: sorted(times) for key, times in cues.items()}
    for row in sfx:
        start = row["start_us"]
        candidates = known_cues.get(row["beat_id"], []) if "beat_id" in row else all_cues
        if all_cues:
            corner = bisect_left(candidates, start)
            if not any(abs(cue - start) <= SYNC_TOLERANCE_US for cue in candidates[max(0, corner - 1):corner + 1]):
                issue("review", "sfx_cue_offset", "文字动效音效与对应动画触发时码偏离超过约两帧", row,
                      span=(start, row["end_us"]))
        beat = authored_beats.get(row.get("beat_id"))
        if beat is not None:
            covered = beat["start_us"] - SYNC_TOLERANCE_US <= start < beat["end_us"]
        else:
            covered = any(beat["start_us"] - SYNC_TOLERANCE_US <= start < beat["end_us"] for beat in beats)
        if not covered:
            issue("review", "sfx_without_visual", "文字动效音效起点缺少对应的画面或超出该拍", row,
                  span=(start, row["end_us"]))


def _check_pacing(grouped, duration, rules, placements, issue):
    dynamic = _ordered([row for kind in ("shots", "namebar", "icons", "kinetic") for row in grouped[kind]])
    minimum = _seconds(rules["minimum_cut_gap_s"])
    maximum = _seconds(rules["maximum_quiet_gap_s"])
    for before, after in zip(dynamic, dynamic[1:]):
        delta = after["start_us"] - before["start_us"]
        if delta < minimum:
            issue("review", "dense_visual_entries", "视觉元素连续入场间隔偏短，复核节奏", before, after,
                  span=(before["start_us"], max(before["end_us"], after["end_us"])))
    if dynamic:
        for start, end in _gaps(dynamic, duration):
            if end - start > maximum:
                issue("review", "long_visual_gap", "此段持续口播缺少新增视觉层，复核是否需要补充画面", span=(start, end))
    if isinstance(placements, dict):
        pacing = placements.get("pacing_summary", {})
        if isinstance(pacing, dict) and pacing.get("density_status") == "below_minimum":
            issue("review", "icon_density", "图标数量偏离图标规划的推荐密度，复核本期需要")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("draft", type=Path)
    for flag in ("empty-shots", "chapter-bar", "namebar-manifest", "icon-placements", "kinetic-clips",
                 "kinetic-manifest", "namebar-metadata", "icon-metadata", "sfx-plan", "theme"):
        parser.add_argument(f"--{flag}", type=Path)
    parser.add_argument("--avoid-ranges", type=Path, action="append")
    parser.add_argument("--allow-draft-track-overlap", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = analyze(**vars(args))
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if result["ok"] else 1
    except (OSError, ValueError) as exc:
        print(f"TIMELINE_ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
