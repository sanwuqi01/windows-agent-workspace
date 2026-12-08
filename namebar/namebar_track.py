"""Inject validated namebar photos without touching hand-edited tracks."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import sys
import uuid

from paths import REPO_ROOT, assert_external_path, publish_external_file, same_path
from png import validate_png

sys.path.append(str(REPO_ROOT))
from scripts.draft_compose import _video_timeline, assert_jianying_closed, parse_draft, verify_draft

TRACK_NAME = "医生人名条"
RENDER_INDEX = 11200
US_PER_SECOND = 1_000_000
MAX_SECONDS = 86_400


@dataclass(frozen=True)
class Placement:
    png: Path
    start: int
    duration: int

    @property
    def end(self) -> int:
        return self.start + self.duration


def _microseconds(value, field: str, low: int, high: int) -> int:
    if type(value) not in (str, int, float, Decimal):
        raise ValueError(f"{field} 必须是秒数")
    try:
        seconds = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{field} 必须是有效秒数") from exc
    if not seconds.is_finite() or not low <= seconds <= high:
        raise ValueError(f"{field} 必须在 [{low}, {high}] 秒内")
    micros = int(seconds * US_PER_SECOND)
    if seconds != Decimal(micros).scaleb(-6):
        raise ValueError(f"{field} 必须能精确表示为整数微秒")
    return micros


def _placements(manifest, base: Path) -> list[Placement]:
    if (not isinstance(manifest, dict) or type(manifest.get("schema_version")) is not int
            or manifest["schema_version"] != 1 or not isinstance(manifest.get("items"), list)):
        raise ValueError("清单必须包含 schema_version=1 和 items 数组")
    placements = []
    for index, item in enumerate(manifest["items"], 1):
        if not isinstance(item, dict) or not isinstance(item.get("png"), str) or not item["png"].strip():
            raise ValueError(f"清单第 {index} 项缺少有效 png 路径")
        png = base / Path(item["png"]).expanduser()
        start = _microseconds(item.get("start_s"), f"第 {index} 项 start_s", 0, MAX_SECONDS)
        duration = _microseconds(item.get("duration_s"), f"第 {index} 项 duration_s", 2, 10)
        if start + duration > MAX_SECONDS * US_PER_SECOND:
            raise ValueError(f"清单第 {index} 项结束时间超过 {MAX_SECONDS} 秒")
        placements.append(Placement(png, start, duration))
    placements.sort(key=lambda item: item.start)
    if any(next_.start < prev.end for prev, next_ in zip(placements, placements[1:])):
        raise ValueError("同一医生人名条轨道的片段不得重叠")
    return placements


def _references(track: dict) -> set[str]:
    segments = track.get("segments", [])
    if not isinstance(segments, list):
        raise ValueError(f"轨道 {track.get('name')} 的 segments 必须是数组")
    refs = set()
    for segment in segments:
        if not isinstance(segment, dict):
            raise ValueError("草稿片段必须是对象")
        material = segment.get("material_id")
        extra = segment.get("extra_material_refs", [])
        if material is not None and (not isinstance(material, str) or not material):
            raise ValueError("material_id 必须是非空字符串")
        if not isinstance(extra, list) or any(not isinstance(ref, str) or not ref for ref in extra):
            raise ValueError("extra_material_refs 必须是非空素材 ID 的数组")
        refs.update(extra)
        if material:
            refs.add(material)
    return refs


def _prune(draft: dict) -> bool:
    tracks, materials = draft.get("tracks"), draft.get("materials")
    if not isinstance(tracks, list) or any(not isinstance(track, dict) for track in tracks):
        raise ValueError("草稿 tracks 必须是轨道对象数组")
    if not isinstance(materials, dict):
        raise ValueError("草稿 materials 必须是对象")
    retained, retained_refs, removed_refs = [], set(), set()
    for track in tracks:
        refs = _references(track)
        if track.get("namebar_managed") is True:
            removed_refs.update(refs)
        else:
            retained.append(track)
            retained_refs.update(refs)
    unreferenced = removed_refs - retained_refs
    for kind in ("videos", "speeds"):
        if kind in materials:
            rows = materials[kind]
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError(f"materials.{kind} 必须是素材对象数组")
            materials[kind] = [row for row in rows if row.get("id") not in unreferenced]
    existing = {row["id"] for rows in materials.values() if isinstance(rows, list)
                for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)}
    dangling = retained_refs - existing
    if dangling:
        raise ValueError(f"保留轨道存在悬空素材引用：{'、'.join(sorted(dangling))}")
    draft["tracks"] = retained
    return len(retained) != len(tracks)


def _id(seed: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "jianying:namebar:" + seed)).upper()


def _material(rows: list, material_id: str, **fields) -> str:
    row = {"id": material_id, **fields}
    for saved in rows:
        if saved.get("id") == material_id:
            if saved != row:
                raise ValueError(f"已有同 ID 的人名条素材字段不一致：{material_id}")
            return material_id
    rows.append(row)
    return material_id


def _add_track(draft: dict, placements: list[Placement], sizes: dict, target: Path) -> None:
    materials = draft["materials"]
    videos = materials.setdefault("videos", [])
    speeds = materials.setdefault("speeds", [])
    segments = []
    track_seed = str(target.resolve())
    for item in placements:
        png = item.png.resolve()
        width, height = sizes[item.png]
        seed = json.dumps([track_seed, str(png), width, height, item.start, item.duration], ensure_ascii=False)
        video_id = _material(videos, _id(seed + "#photo"), material_name=png.name, path=str(png),
                             type="photo", width=width, height=height, duration=item.duration, has_audio=False)
        speed_id = _material(speeds, _id(seed + "#speed"), mode=0, speed=1.0, type="speed", curve_speed=None)
        segments.append({
            "id": _id(seed + "#segment"),
            "material_id": video_id,
            "source_timerange": {"start": 0, "duration": item.duration},
            "target_timerange": {"start": item.start, "duration": item.duration},
            "clip": {
                "alpha": 1.0, "flip": {"horizontal": False, "vertical": False}, "rotation": 0.0,
                "scale": {"x": 1.0, "y": 1.0}, "transform": {"x": 0.0, "y": 0.0},
            },
            "volume": 0.0, "speed": 1.0, "visible": True, "render_index": RENDER_INDEX,
            "extra_material_refs": [speed_id],
        })
    draft["tracks"].append({
        "id": _id(track_seed), "type": "video", "name": TRACK_NAME, "attribute": 0, "flag": 0,
        "segments": segments, "namebar_managed": True, "draft_compose_source": "overlay",
    })


def _rebase_materials(draft: dict, base: Path) -> None:
    for kind in ("videos", "audios"):
        rows = draft["materials"].get(kind, [])
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError(f"materials.{kind} 必须是素材对象数组")
        for row in rows:
            for field in ("path", "local_path"):
                value = row.get(field)
                if isinstance(value, str) and value and not Path(value).is_absolute():
                    row[field] = str((base / value).resolve())


def _encoded(data: dict) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def inject_namebar_track(draft_path: Path, manifest: dict, *,
                         manifest_base: Path | None = None, output_path: Path | None = None,
                         avoid_path: Path | None = None) -> dict:
    """Check the retained timeline, stage a verified draft, and publish atomically."""
    assert_jianying_closed()
    target = output_path if output_path is not None else draft_path
    assert_external_path(draft_path)
    assert_external_path(target)
    placements = _placements(manifest, manifest_base if manifest_base is not None else Path.cwd())
    if avoid_path is not None:
        assert_external_path(avoid_path)
        if any(same_path(avoid_path, path) for path in (draft_path, target, *(item.png for item in placements))):
            raise ValueError("避让清单输出与草稿或 PNG 路径冲突")
    if any(same_path(target, item.png) for item in placements):
        raise ValueError("草稿输出与 PNG 路径冲突")

    raw = draft_path.read_bytes()
    if not raw.startswith(b"{"):
        raise ValueError(f"草稿首字节须为 {{，已加密或非明文 JSON：{draft_path}")
    draft = parse_draft(raw, draft_path)
    removed = _prune(draft)
    problems = []
    video_tracks = [track for track in draft["tracks"] if track.get("type") == "video"]
    end, _ = _video_timeline(video_tracks, problems)
    if not video_tracks or problems:
        raise ValueError("草稿主时间线无效：" + "、".join(problems or ["缺少主视频轨"]))
    if any(item.end > end for item in placements):
        raise ValueError(f"人名条结束时间超过草稿主轨（{end} 微秒）")
    sizes = {path: validate_png(path) for path in dict.fromkeys(item.png for item in placements)}
    if target.parent.resolve() != draft_path.parent.resolve():
        _rebase_materials(draft, draft_path.parent)
    if placements:
        _add_track(draft, placements, sizes, target)
    rendered = _encoded(draft) if placements or removed or target != draft_path else raw
    if avoid_path is not None:
        ranges = {"ranges": [{"start_s": item.start / US_PER_SECOND, "end_s": item.end / US_PER_SECOND,
                              "label": "namebar"} for item in placements]}
        prior_avoid = avoid_path.read_bytes() if avoid_path.exists() else None
    avoid_written = False

    def write_avoid() -> None:
        nonlocal avoid_written
        if avoid_path is not None:
            publish_external_file(avoid_path, lambda staged: staged.write_bytes(_encoded(ranges)))
            avoid_written = True

    def verify(path: Path) -> None:
        result = verify_draft(path, base_dir=target.parent)
        if not result["ok"]:
            raise ValueError("人名条草稿校验失败：" + "、".join(result["problems"]))

    def write_draft(staged: Path) -> None:
        staged.write_bytes(rendered)
        verify(staged)
        write_avoid()

    if target == draft_path and rendered == raw:
        verify(draft_path)
        write_avoid()
    else:
        try:
            publish_external_file(target, write_draft)
        except (OSError, ValueError):
            if avoid_written and avoid_path is not None:
                if prior_avoid is None:
                    assert_external_path(avoid_path)
                    avoid_path.unlink()
                else:
                    publish_external_file(avoid_path, lambda staged: staged.write_bytes(prior_avoid))
            raise
    return {"track_name": TRACK_NAME, "render_index": RENDER_INDEX, "count": len(placements),
            "duration_us": end, "draft": str(target)}
