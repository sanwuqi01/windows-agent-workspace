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
    if not main or not isinstance(main.get("segments"), list) or not main["segments"]:
        problems.append("主视频轨至少需要一个片段")
    end = 0
    if main and isinstance(main.get("segments"), list):
        intervals = []
        for i, seg in enumerate(main.get("segments", [])):
            try:
                tr = seg["target_timerange"]
                start, duration = int(tr["start"]), int(tr["duration"])
                if start < 0 or duration <= 0:
                    raise ValueError()
                intervals.append((start, start + duration))
            except (KeyError, TypeError, ValueError):
                problems.append(f"主轨片段 {i} 时间范围无效")
        for start, stop in sorted(intervals):
            if start < end:
                problems.append(f"主轨重叠：{start} < {end}")
            elif start > end:
                problems.append(f"主轨空隙：{end}–{start}")
            end = max(end, stop)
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
    if declared is not None and end:
        try:
            if int(declared) != end:
                problems.append(f"总时长不符：声明 {declared}，主轨 {end}")
        except (TypeError, ValueError):
            problems.append("总时长格式无效")
    return {"ok": not problems, "problems": problems, "duration_us": end,
            "sha256": hashlib.sha256(raw).hexdigest()}


def overlay(draft_path: str | Path, clips_path: str | Path, out: str | Path,
            track_name: str = "空镜", skip_process_check: bool = False) -> dict:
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
    materials = draft.setdefault("materials", {}).setdefault("videos", [])
    segments = []
    layer = max((segment.get("render_index", 0) for track in tracks if track.get("type") == "video"
                 for segment in track["segments"]), default=0) + 1
    for media, start, duration, label in entries:
        mid, sid = uuid.uuid4().hex, uuid.uuid4().hex
        materials.append({"id": mid, "path": str(media), "type": "video", "material_name": label,
                          "duration": duration})
        segments.append({"id": sid, "material_id": mid, "target_timerange": {"start": start, "duration": duration},
                         "source_timerange": {"start": 0, "duration": duration},
                         "render_index": layer,
                         "visible": True, "speed": 1.0, "volume": 0.0, "name": label})
    tracks.append({"id": uuid.uuid4().hex, "type": "video", "name": track_name, "segments": segments})
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".draft-compose-", dir=out.parent) as staging:
        staged = Path(staging) / "draft"
        shutil.copytree(source_dir, staged)
        target = staged / draft_path.name
        target.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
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
    verify = sub.add_parser("verify-draft")
    verify.add_argument("draft")
    verify.add_argument("--base-dir")
    verify.add_argument("--json", action="store_true")
    ov = sub.add_parser("overlay")
    for flag in ("draft", "clips", "out"):
        ov.add_argument("--" + flag, required=True)
    ov.add_argument("--track-name", default="空镜")
    ov.add_argument("--skip-process-check", action="store_true")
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
            result = overlay(args.draft, args.clips, args.out, args.track_name, args.skip_process_check)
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
