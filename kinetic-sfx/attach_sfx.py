"""Auto-plan and directly inject curated editorial SFX audio tracks into Jianying drafts.

Reads `kinetic_manifest.json` (produced by `kinetic-typography/render_kinetic.mjs --per-beat`)
and maps each segment motion event to a non-repeating, restrained high-end SFX from `catalog.json`,
writing a dedicated `纯文字动效音效` audio track directly into an unencrypted `draft_content.json`.

Usage:
  python attach_sfx.py <kinetic_manifest.json> --plan-out <sfx_plan.json> [--draft <draft_content.json>] [--sfx-root "F:\\agent\\音效库"]
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path, PureWindowsPath
import sys
import uuid
from typing import Any

MODULE_DIR = Path(__file__).resolve().parent
CATALOG = json.loads((MODULE_DIR / "catalog.json").read_text(encoding="utf-8"))
TRACK_NAME = "纯文字动效音效"


def _join_sfx_path(root: str, rel_file: str) -> str:
    if "\\" in root or (len(root) >= 2 and root[1] == ":"):
        return str(PureWindowsPath(root) / PureWindowsPath(rel_file))
    return str(Path(root) / Path(rel_file.replace("\\", "/")))


def build_sfx_plan(
    manifest: dict[str, Any],
    *,
    sfx_root: str | None = None,
    check_files: bool = False,
) -> dict[str, Any]:
    root = sfx_root or CATALOG["default_library_root"]
    events = sorted(manifest.get("sfx_events") or [], key=lambda e: float(e.get("time_s", 0.0)))
    min_gap = float(CATALOG.get("min_gap_s", 0.55))
    max_per_beat = int(CATALOG.get("max_sfx_per_beat", 3))
    categories = CATALOG["categories"]

    cat_cursors: dict[str, int] = {}
    beat_counts: dict[str, int] = {}
    last_time = -999.0
    items: list[dict[str, Any]] = []

    for ev in events:
        t = float(ev["time_s"])
        beat_id = str(ev.get("beat_id", ""))
        if t - last_time < min_gap:
            continue
        if beat_counts.get(beat_id, 0) >= max_per_beat:
            continue
        cat_name = ev.get("sfx_category", "paper_reveal")
        if cat_name not in categories:
            cat_name = "paper_reveal"
        cat = categories[cat_name]
        files = cat["files"]
        idx = cat_cursors.get(cat_name, 0)
        rel_file = files[idx % len(files)]
        cat_cursors[cat_name] = idx + 1

        full_path = _join_sfx_path(root, rel_file)
        if check_files and not Path(full_path).is_file():
            raise FileNotFoundError(f"精选音效文件不存在：{full_path}")

        dur_s = float(cat["max_duration_s"])
        items.append({
            "id": f"{beat_id}:{ev.get('segment', '')}",
            "beat_id": beat_id,
            "segment": ev.get("segment", ""),
            "anim": ev.get("anim", ""),
            "category": cat_name,
            "start_s": round(t, 3),
            "duration_s": dur_s,
            "volume": float(cat["volume"]),
            "path": full_path,
            "name": Path(rel_file.replace("\\", "/")).stem,
        })
        last_time = t
        beat_counts[beat_id] = beat_counts.get(beat_id, 0) + 1

    # Prevent any audio segment overlap on the single track by trimming duration if needed
    for i in range(len(items) - 1):
        gap = round(items[i + 1]["start_s"] - items[i]["start_s"], 3)
        if items[i]["duration_s"] > gap:
            items[i]["duration_s"] = max(0.15, round(gap - 0.02, 3))

    return {
        "schema_version": 1,
        "track_name": TRACK_NAME,
        "sfx_root": root,
        "count": len(items),
        "items": items,
    }


def _inject_sfx_data(draft: dict[str, Any], sfx_plan: dict[str, Any]) -> None:
    # Idempotent cleanup of previously managed kinetic SFX track & its materials
    tracks = draft.setdefault("tracks", [])
    old_tracks = [t for t in tracks if t.get("kinetic_sfx_managed") or t.get("name") == TRACK_NAME]
    old_mat_ids = {
        seg.get("material_id")
        for t in old_tracks
        for seg in t.get("segments", [])
        if isinstance(seg, dict)
    }
    old_speed_ids = {
        ref
        for t in old_tracks
        for seg in t.get("segments", [])
        if isinstance(seg, dict)
        for ref in seg.get("extra_material_refs", [])
    }

    draft["tracks"] = [t for t in tracks if t not in old_tracks]
    materials = draft.setdefault("materials", {})
    materials["audios"] = [a for a in materials.get("audios", []) if a.get("id") not in old_mat_ids]
    materials["speeds"] = [s for s in materials.get("speeds", []) if s.get("id") not in old_speed_ids]

    new_segments = []
    for item in sfx_plan["items"]:
        audio_id = str(uuid.uuid4()).upper()
        speed_id = str(uuid.uuid4()).upper()
        start_us = int(round(item["start_s"] * 1_000_000))
        dur_us = int(round(item["duration_s"] * 1_000_000))

        materials["audios"].append({
            "id": audio_id,
            "name": item["name"],
            "path": item["path"],
            "type": "sound",
            "duration": dur_us,
            "category_name": "local",
            "source_platform": 0,
            "music_id": "",
            "effect_id": "",
        })
        materials["speeds"].append({
            "id": speed_id,
            "mode": 0,
            "speed": 1.0,
            "type": "speed",
            "curve_speed": None,
        })
        new_segments.append({
            "id": str(uuid.uuid4()).upper(),
            "material_id": audio_id,
            "source_timerange": {"start": 0, "duration": dur_us},
            "target_timerange": {"start": start_us, "duration": dur_us},
            "volume": item["volume"],
            "speed": 1.0,
            "visible": True,
            "extra_material_refs": [speed_id],
            "render_index": 0,
        })

    if new_segments:
        draft["tracks"].append({
            "id": str(uuid.uuid4()).upper(),
            "type": "audio",
            "name": TRACK_NAME,
            "attribute": 0,
            "flag": 0,
            "segments": new_segments,
            "kinetic_sfx_managed": True,
        })


def inject_sfx_into_draft(
    draft_content_path: Path,
    sfx_plan: dict[str, Any],
    *,
    output_path: Path | None = None,
) -> dict[str, Any]:
    raw = draft_content_path.read_bytes().decode("utf-8-sig")
    if not raw.lstrip().startswith("{"):
        raise ValueError(f"草稿已加密或非 JSON，禁止写入：{draft_content_path}")
    draft = json.loads(raw)
    _inject_sfx_data(draft, sfx_plan)
    target = output_path or draft_content_path
    target.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    return sfx_plan


def apply_sfx(draft: dict, manifest_path: Path, sfx_root: str | None = None) -> int:
    """Validate selected media and add the managed audio track in memory."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    plan = build_sfx_plan(manifest, sfx_root=sfx_root, check_files=True)
    _inject_sfx_data(draft, plan)
    return plan["count"]


def apply_sfx_plan(draft: dict, plan_path: Path) -> int:
    """Apply a resolved plan, including any per-event media replacements."""
    plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
    if (not isinstance(plan, dict) or plan.get("schema_version") != 1 or plan.get("track_name") != TRACK_NAME
            or not isinstance(plan.get("items"), list) or plan.get("count") != len(plan["items"])):
        raise ValueError(f"文字动效音效清单格式错误：{plan_path}")
    items = []
    previous_end = 0
    for item in plan["items"]:
        if (not isinstance(item, dict)
                or not all(isinstance(item.get(key), str) and item[key].strip() for key in ("path", "name"))
                or not all(type(item.get(key)) in (int, float) and math.isfinite(item[key])
                           for key in ("start_s", "duration_s", "volume"))):
            raise ValueError(f"文字动效音效项格式错误：{plan_path}")
        start = round(item["start_s"] * 1_000_000)
        length = round(item["duration_s"] * 1_000_000)
        if start < previous_end or length <= 0 or not 0 <= item["volume"] <= 1:
            raise ValueError(f"文字动效音效项重叠或时长、音量无效：{plan_path}")
        previous_end = start + length
        media = (plan_path.parent / item["path"]).resolve()
        if not media.is_file() or not media.stat().st_size:
            raise FileNotFoundError(f"精选音效文件不存在或为空：{media}")
        items.append({**item, "path": str(media)})
    _inject_sfx_data(draft, {**plan, "items": items})
    return len(items)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="根据 kinetic_manifest.json 自动匹配高级感音效并写入剪映音轨")
    parser.add_argument("manifest_json", type=Path, help="kinetic-typography 输出的 kinetic_manifest.json")
    parser.add_argument("--plan-out", type=Path, required=True, help="输出 sfx_plan.json 路径")
    parser.add_argument("--draft", type=Path, help="可选：直接幂等注入到指定明文 draft_content.json")
    parser.add_argument("--sfx-root", default=None, help="覆盖音效库根目录（默认 F:\\agent\\音效库）")
    parser.add_argument("--check-files", action="store_true", help="校验所有精选音效文件在磁盘上存在")
    args = parser.parse_args(argv)

    manifest = json.loads(args.manifest_json.read_text(encoding="utf-8-sig"))
    sfx_plan = build_sfx_plan(manifest, sfx_root=args.sfx_root, check_files=args.check_files)
    args.plan_out.parent.mkdir(parents=True, exist_ok=True)
    args.plan_out.write_text(json.dumps(sfx_plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.draft:
        inject_sfx_into_draft(args.draft, sfx_plan)
        print(f"KINETIC_SFX_INJECTED: {sfx_plan['count']} clips -> {args.draft}")
    else:
        print(f"KINETIC_SFX_PLAN_OK: {sfx_plan['count']} clips -> {args.plan_out}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        sys.exit(f"KINETIC_SFX_ERROR: {exc}")
