"""Inject validated namebar photos without touching hand-edited tracks."""
from __future__ import annotations

from contextlib import ExitStack, suppress
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import uuid

if __package__:
    from .paths import assert_external_path, assert_input_file, same_path
    from .png import validate_png
    from ..scripts.draft_compose import _video_timeline, assert_jianying_closed, parse_draft, verify_draft
else:
    from paths import REPO_ROOT, assert_external_path, assert_input_file, same_path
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


def _references(track: dict, *, require_material: bool) -> tuple[set[str], set[str]]:
    segments = track.get("segments", [])
    if not isinstance(segments, list):
        raise ValueError(f"轨道 {track.get('name')} 的 segments 必须是数组")
    primary_refs, extra_refs = set(), set()
    for segment in segments:
        if not isinstance(segment, dict):
            raise ValueError("草稿片段必须是对象")
        material = segment.get("material_id")
        extra = segment.get("extra_material_refs", [])
        if (require_material or material is not None) and (not isinstance(material, str) or not material):
            raise ValueError("material_id 必须是非空字符串")
        if not isinstance(extra, list) or any(not isinstance(ref, str) or not ref for ref in extra):
            raise ValueError("extra_material_refs 必须是非空素材 ID 的数组")
        extra_refs.update(extra)
        if material:
            primary_refs.add(material)
    return primary_refs, extra_refs


def _material_ids(materials: dict) -> set[str]:
    return {row["id"] for rows in materials.values() if isinstance(rows, list)
            for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)}


def _prune_materials(materials: dict, unreferenced: set[str]) -> None:
    for kind in ("videos", "speeds"):
        if kind in materials:
            rows = materials[kind]
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError(f"materials.{kind} 必须是素材对象数组")
            materials[kind] = [row for row in rows if row.get("id") not in unreferenced]


def _prune(draft: dict) -> tuple[bool, int]:
    tracks, materials = draft.get("tracks"), draft.get("materials")
    if not isinstance(tracks, list) or any(not isinstance(track, dict) for track in tracks):
        raise ValueError("草稿 tracks 必须是轨道对象数组")
    if not isinstance(materials, dict):
        raise ValueError("草稿 materials 必须是对象")
    retained = []
    retained_primary_refs, retained_extra_refs, removed_refs = set(), set(), set()
    for track in tracks:
        managed = track.get("namebar_managed") is True
        primary_refs, extra_refs = _references(track, require_material=not managed)
        if managed:
            removed_refs.update(primary_refs | extra_refs)
        else:
            retained.append(track)
            retained_primary_refs.update(primary_refs)
            retained_extra_refs.update(extra_refs)
    preexisting_dangling_extra = retained_extra_refs - _material_ids(materials)
    _prune_materials(materials, removed_refs - retained_primary_refs - retained_extra_refs)
    existing_ids_after = _material_ids(materials)
    dangling_primary = retained_primary_refs - existing_ids_after
    if dangling_primary:
        raise ValueError(f"保留轨道存在悬空素材引用 material_id：{'、'.join(sorted(dangling_primary))}")
    new_dangling_extra = retained_extra_refs - existing_ids_after - preexisting_dangling_extra
    if new_dangling_extra:
        raise ValueError(f"清理引入新的悬空素材引用 extra_material_refs：{'、'.join(sorted(new_dangling_extra))}")
    draft["tracks"] = retained
    return len(retained) != len(tracks), len(preexisting_dangling_extra)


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
    track = {
        "id": _id(track_seed), "type": "video", "name": TRACK_NAME, "attribute": 0, "flag": 0,
        "segments": segments, "namebar_managed": True, "draft_compose_source": "overlay",
    }
    primary_refs, speed_refs = _references(track, require_material=True)
    if primary_refs - _material_ids({"videos": videos}) or speed_refs - _material_ids({"speeds": speeds}):
        raise ValueError("新增人名条存在悬空素材引用 material_id 或 speed")
    draft["tracks"].append(track)


_URI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


def _is_uri_ref(value: str) -> bool:
    return bool(_URI_SCHEME_RE.match(value))


def _rebase_materials(draft: dict, base: Path) -> None:
    for kind in ("videos", "audios"):
        rows = draft["materials"].get(kind, [])
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError(f"materials.{kind} 必须是素材对象数组")
        for row in rows:
            for field in ("path", "local_path"):
                value = row.get(field)
                if isinstance(value, str) and value and not _is_uri_ref(value) and not Path(value).is_absolute():
                    row[field] = str((base / value).resolve())


def _encoded(data: dict) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _protect_outputs(draft_path: Path, materials: dict, target: Path, avoid_path: Path | None,
                     inputs: list[Path]) -> None:
    if not isinstance(materials, dict):
        raise ValueError("草稿 materials 必须是对象")
    media_paths = [draft_path.parent / value
                   for rows in materials.values() if isinstance(rows, list)
                   for row in rows if isinstance(row, dict)
                   for field in ("path", "local_path")
                   if isinstance(value := row.get(field), str) and value and not _is_uri_ref(value)]
    if target.resolve() != draft_path.resolve() and same_path(target, draft_path):
        raise ValueError(f"草稿输出与原草稿的别名路径冲突：{target}")
    outputs = [(target, inputs)]
    if avoid_path is not None:
        outputs.append((avoid_path, [draft_path, target, *inputs]))
    for output, protected in outputs:
        if any(same_path(output, path) for path in protected):
            raise ValueError(f"输出与草稿、PNG、清单输入或另一输出路径冲突：{output}")
        for media in media_paths:
            if same_path(output, media):
                raise ValueError(f"输出与草稿引用素材路径冲突：{output}（{media}）")


def _stage_output(stack: ExitStack, target: Path, content: bytes, created_dirs: list[Path]) -> Path:
    directory = target.parent.resolve()
    missing = []
    for parent in (directory, *directory.parents):
        if parent.exists():
            break
        missing.append(parent)
    for parent in reversed(missing):
        parent.mkdir()
        created_dirs.append(parent)
    staging = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix=".namebar-", dir=directory,
                                                                   ignore_cleanup_errors=True)))
    staged = staging / target.name
    staged.write_bytes(content)
    return staged


def _publish_injection(target: Path, content: bytes | None, avoid_path: Path | None, ranges: dict) -> None:
    created_dirs: list[Path] = []
    backup = None
    keep_backup = False
    try:
        with ExitStack() as stack:
            staged_draft = _stage_output(stack, target, content, created_dirs) if content is not None else None
            result = verify_draft(staged_draft or target, base_dir=target.parent)
            if not result["ok"]:
                raise ValueError("人名条草稿校验失败：" + "、".join(result["problems"]))
            if avoid_path is not None:
                staged_avoid = _stage_output(stack, avoid_path, _encoded(ranges), created_dirs)
                if json.loads(staged_avoid.read_bytes()) != ranges:
                    raise ValueError("暂存避让清单校验失败")
                assert_external_path(avoid_path)
            if staged_draft is not None:
                assert_external_path(target)
                if avoid_path is not None and target.exists():
                    prior_draft = target.read_bytes()
                    with tempfile.NamedTemporaryFile(prefix=".namebar-draft-backup-", suffix=".json",
                                                     dir=target.parent, delete=False) as saved:
                        backup = Path(saved.name)
                        saved.write(prior_draft)
                os.replace(staged_draft, target)
            if avoid_path is None:
                return
            try:
                os.replace(staged_avoid, avoid_path)
            except OSError as publish_error:
                if staged_draft is not None:
                    try:
                        if backup is None:
                            target.unlink()
                        else:
                            os.replace(backup, target)
                    except OSError as rollback_error:
                        keep_backup = backup is not None
                        recovery = (f"修复写入权限后，将备份 {backup} 原子替换回 {target}，再重试注入"
                                    if keep_backup else f"修复写入权限后，移除本次新建的 {target}，再重试注入")
                        raise RuntimeError(f"避让清单发布失败：{publish_error}。"
                                           f"草稿回滚失败：{rollback_error}。{recovery}") from rollback_error
                raise
    finally:
        if backup is not None and not keep_backup:
            with suppress(OSError):
                backup.unlink(missing_ok=True)
        # Committed outputs and recovery files keep their parent directories nonempty.
        for parent in reversed(created_dirs):
            with suppress(OSError):
                parent.rmdir()


def _inject_namebar_data(draft: dict, placements: list[Placement], target: Path, *,
                         rebase_from: Path | None = None) -> tuple[dict, bool]:
    removed, preexisting_dangling = _prune(draft)
    problems = []
    video_tracks = [track for track in draft["tracks"] if track.get("type") == "video"]
    end, _ = _video_timeline(video_tracks, problems)
    if not video_tracks or problems:
        raise ValueError("草稿主时间线无效：" + "、".join(problems or ["缺少主视频轨"]))
    if any(item.end > end for item in placements):
        raise ValueError(f"人名条结束时间超过草稿主轨（{end} 微秒）")
    sizes = {path: validate_png(path, full_canvas=True) for path in dict.fromkeys(item.png for item in placements)}
    if rebase_from is not None:
        _rebase_materials(draft, rebase_from)
    if placements:
        _add_track(draft, placements, sizes, target)
    result = {"track_name": TRACK_NAME, "render_index": RENDER_INDEX, "count": len(placements),
              "duration_us": end, "draft": str(target), "preexisting_dangling_extra_refs": preexisting_dangling}
    return result, bool(placements or removed)


def apply_namebar(draft: dict, manifest_path: Path, target: Path) -> tuple[dict, dict]:
    """Apply to an in-memory draft. The caller publishes both outputs."""
    assert_input_file(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"), parse_float=Decimal)
    placements = _placements(manifest, manifest_path.parent)
    result, _ = _inject_namebar_data(draft, placements, target)
    return result, {"ranges": [
        {"start_s": p.start / US_PER_SECOND, "end_s": p.end / US_PER_SECOND, "label": "namebar"}
        for p in placements
    ]}


def inject_namebar_track(draft_path: Path, manifest: dict, *,
                         manifest_base: Path | None = None, output_path: Path | None = None,
                         avoid_path: Path | None = None, manifest_path: Path | None = None) -> dict:
    """Check the retained timeline, stage a verified draft, and publish atomically."""
    assert_jianying_closed()
    target = output_path if output_path is not None else draft_path
    assert_external_path(draft_path)
    assert_input_file(draft_path)
    for output in (target, avoid_path):
        if output is not None:
            if output.suffix.lower() != ".json":
                raise ValueError(f"inject 的输出扩展名必须是 .json：{output}")
            assert_external_path(output)
    placements = _placements(manifest, manifest_base if manifest_base is not None else Path.cwd())

    raw = draft_path.read_bytes()
    if not raw.startswith(b"{"):
        raise ValueError(f"草稿首字节须为 {{，已加密或非明文 JSON：{draft_path}")
    draft = parse_draft(raw, draft_path)
    png_inputs = list(dict.fromkeys(item.png for item in placements))
    inputs = png_inputs if manifest_path is None else [*png_inputs, manifest_path]
    _protect_outputs(draft_path, draft.get("materials"), target, avoid_path, inputs)
    rebase_from = draft_path.parent if target.parent.resolve() != draft_path.parent.resolve() else None
    result, changed = _inject_namebar_data(draft, placements, target, rebase_from=rebase_from)
    rendered = _encoded(draft) if changed or target != draft_path else raw
    ranges = {"ranges": [{"start_s": item.start / US_PER_SECOND, "end_s": item.end / US_PER_SECOND,
                          "label": "namebar"} for item in placements]}
    content = None if target == draft_path and rendered == raw else rendered
    _publish_injection(target, content, avoid_path, ranges)
    return result
