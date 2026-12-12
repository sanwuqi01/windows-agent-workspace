"""Apply explicitly selected media replacements to a new production attempt."""
from __future__ import annotations

from importlib import import_module
import json
import math
import os
from pathlib import Path
import shutil
import subprocess


def read_replacements(path: Path) -> dict[str, Path]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(data, dict) or set(data) != {"schema_version", "replacements"}
            or type(data["schema_version"]) is not int or data["schema_version"] != 1
            or not isinstance(data["replacements"], list) or not data["replacements"]):
        raise ValueError(f"替换清单需要 schema_version=1 和非空 replacements 数组：{path}")
    selected = {}
    for row in data["replacements"]:
        if (not isinstance(row, dict) or set(row) != {"id", "path"}
                or not all(isinstance(row[key], str) and row[key].strip() for key in ("id", "path"))):
            raise ValueError("每项素材替换须有非空 id 和本地 path")
        identity = row["id"]
        if identity in selected:
            raise ValueError(f"替换清单重复 id：{identity}")
        selected[identity] = (path.parent / row["path"]).resolve()
    return selected


def _check_media(path: Path, kind: str, duration_s: float | None) -> None:
    if not path.is_file() or not path.stat().st_size:
        raise FileNotFoundError(f"替换素材缺失或为空：{path}")
    if kind == "icon":
        if path.suffix.lower() != ".png":
            raise ValueError(f"替换图标需要 .png：{path}")
        if __package__:
            from .pipeline_compose import _step_modules
        else:
            from pipeline_compose import _step_modules
        with _step_modules() as package:
            import_module(f"{package}.hunyuan-icon-gen.remove_bg").validate_rgba_png(path)
        return

    selected_stream = "v:0" if kind == "video" else "a:0"
    probe = os.environ.get("FFPROBE_BIN") or "ffprobe"
    try:
        result = subprocess.run(
            [probe, "-v", "error", "-select_streams", selected_stream, "-show_entries",
             "stream=duration:stream_disposition=attached_pic:format=duration", "-of", "json", str(path)],
            capture_output=True, encoding="utf-8", errors="replace", timeout=30,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"查询替换素材超时：{path}") from exc
    if result.returncode:
        raise ValueError(f"无法读取替换素材：{path}（{result.stderr.strip()[-300:]}）")
    info = json.loads(result.stdout)
    streams = info.get("streams") or []
    if not streams or streams[0].get("disposition", {}).get("attached_pic"):
        raise ValueError(f"替换素材缺少所需的 {kind} 轨：{path}")
    stream_duration = streams[0].get("duration")
    if stream_duration in (None, "N/A"):
        stream_duration = info.get("format", {}).get("duration")
    available = float(stream_duration) if stream_duration not in (None, "N/A") else math.nan
    if (not math.isfinite(available) or duration_s is None or not math.isfinite(duration_s) or duration_s <= 0
            or round(available * 1_000_000) < round(duration_s * 1_000_000)):
        raise ValueError(f"替换素材须覆盖原时长 {duration_s}s：{path}")


def replace_media(items, edits: Path, out: Path, *, id_field: str, kind: str, duration_field=None):
    """Preserve the item order and timing. Stage and validate only selected media."""
    replacements = read_replacements(edits)
    targets: dict[str, int] = {}
    for index, row in enumerate(items):
        identity = row.get(id_field)
        if identity in replacements:
            if identity in targets:
                raise ValueError(f"素材清单中的目标 id 不唯一：{identity}")
            targets[identity] = index
    missing = replacements.keys() - targets.keys()
    if missing:
        raise ValueError(f"找不到可替换的素材 id：{', '.join(sorted(missing))}")

    output = list(items)
    assets = out / "replacements"
    assets.mkdir()
    for identity, index in targets.items():
        original = items[index]
        source = replacements[identity]
        duration = float(original[duration_field]) if duration_field else None
        if not source.is_file():
            raise FileNotFoundError(f"找不到替换素材：{source}")
        target = assets / f"{index + 1:04d}{source.suffix.lower()}"
        shutil.copyfile(source, target)
        _check_media(target, kind, duration)
        if kind == "icon":
            output[index] = {**original, "source": str(target), "already_transparent": True}
        else:
            output[index] = {**original, "path": str(target)}
            if kind == "audio":
                output[index]["name"] = source.stem
    return output
