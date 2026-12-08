"""Mode 2: Download/alpha-key Hunyuan 3D icons into an external episode cache and inject a
standalone editable `图标叠加` track into an unencrypted Jianying draft_content.json.

- Zero files written into the git repository (hard path guard).
- Standalone video/photo track (`render_index=11500`, above AI empty shots 10000, below kinetic text 12000).
- Fully draggable & resizable by hand inside Jianying Pro.

Usage:
  python icon_track.py <placements.json> --cache-dir "<episode_work>\\icons_cache" --draft "<draft_content.json>"
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import urllib.request
import uuid
from typing import Any

from remove_bg import key_icon_to_transparent_png

MODULE_DIR = Path(__file__).resolve().parent
TOKENS = json.loads((MODULE_DIR / "tokens.json").read_text(encoding="utf-8"))
TRACK_DEFAULTS = TOKENS["jianying_track_defaults"]
TRACK_NAME = TRACK_DEFAULTS["track_name"]
RENDER_INDEX = int(TRACK_DEFAULTS["render_index"])
DEFAULT_SCALE = float(TRACK_DEFAULTS["default_scale"])
SAFE_CORNERS: dict[str, dict[str, int]] = TRACK_DEFAULTS["safe_corners"]

CANVAS_W = 1080.0
CANVAS_H = 1920.0


def px_to_jianying_transform(x_px: float, y_px: float) -> tuple[float, float]:
    tx = round((x_px - CANVAS_W / 2.0) / (CANVAS_W / 2.0), 7)
    ty = round((CANVAS_H / 2.0 - y_px) / CANVAS_H, 7)
    return tx, ty


def _assert_outside_repo(path: Path) -> None:
    resolved = path.resolve()
    repo_root = MODULE_DIR.parent.resolve()
    if resolved == repo_root or repo_root in resolved.parents:
        raise ValueError(f"严禁将图标缓存写入代码仓库目录：{resolved}")


def _materialize_alpha_icon(item: dict[str, Any], cache_dir: Path) -> Path:
    concept = str(item.get("concept_id") or "icon").strip()
    source = str(item.get("source") or "").strip()
    if not source:
        raise ValueError(f"图标项缺少 source（URL 或本地路径）：{concept}")

    if source.startswith(("https://", "http://")):
        ext = Path(source.split("?", 1)[0]).suffix.lower() or ".jpg"
        raw_path = cache_dir / f"{concept}_raw{ext}"
        if not raw_path.is_file():
            req = urllib.request.Request(source, headers={"User-Agent": "hunyuan-icon-gen/2.0"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw_path.write_bytes(resp.read())
    else:
        raw_path = Path(source)
        if not raw_path.is_file():
            raise FileNotFoundError(f"图标源文件不存在：{raw_path}")

    if item.get("already_transparent") and raw_path.suffix.lower() == ".png":
        return raw_path

    alpha_path = cache_dir / f"{concept}_alpha.png"
    if not alpha_path.is_file():
        key_icon_to_transparent_png(
            raw_path,
            alpha_path,
            bg=str(item.get("key_bg", "black")),
            size=int(TOKENS.get("output_png_size", 512)),
        )
    return alpha_path


def inject_icon_track(
    draft_content_path: Path,
    placements: dict[str, Any],
    *,
    cache_dir: Path,
    output_path: Path | None = None,
) -> dict[str, Any]:
    _assert_outside_repo(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    raw = draft_content_path.read_bytes().decode("utf-8-sig")
    if not raw.lstrip().startswith("{"):
        raise ValueError(f"草稿已加密或非 JSON，禁止写入：{draft_content_path}")
    draft = json.loads(raw)

    items = placements.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("icon_placements 缺少非空 items 数组")

    # Sort and validate zero overlap
    sorted_items = sorted(items, key=lambda x: float(x["start_s"]))
    for a, b in zip(sorted_items, sorted_items[1:]):
        a_end = float(a["start_s"]) + float(a["duration_s"])
        if float(b["start_s"]) < a_end - 1e-6:
            raise ValueError(f"图标轨时间重叠：{b['start_s']}s < {a_end}s")

    # Idempotent cleanup of previously managed icon track & materials
    tracks = draft.setdefault("tracks", [])
    old_tracks = [t for t in tracks if t.get("hunyuan_icon_managed") or t.get("name") == TRACK_NAME]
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
    materials["videos"] = [v for v in materials.get("videos", []) if v.get("id") not in old_mat_ids]
    materials["speeds"] = [s for s in materials.get("speeds", []) if s.get("id") not in old_speed_ids]

    new_segments = []
    manifest_items = []
    icon_size = int(TOKENS.get("output_png_size", 512))

    for item in sorted_items:
        start_s = float(item["start_s"])
        duration_s = float(item["duration_s"])
        if start_s < 0 or duration_s <= 0:
            raise ValueError(f"无效时码：start_s={start_s}, duration_s={duration_s}")

        corner = str(item.get("corner", "top_right"))
        if corner not in SAFE_CORNERS:
            raise ValueError(f"无效角位 {corner}（可选：{sorted(SAFE_CORNERS)}）")
        pos = SAFE_CORNERS[corner]
        tx, ty = px_to_jianying_transform(pos["x_px"], pos["y_px"])
        scale = float(item.get("scale", DEFAULT_SCALE))

        alpha_png = _materialize_alpha_icon(item, cache_dir)
        mat_id = str(uuid.uuid4()).upper()
        speed_id = str(uuid.uuid4()).upper()
        start_us = int(round(start_s * 1_000_000))
        dur_us = int(round(duration_s * 1_000_000))

        materials["videos"].append({
            "id": mat_id,
            "material_name": alpha_png.name,
            "path": str(alpha_png),
            "type": "photo",
            "width": icon_size,
            "height": icon_size,
            "duration": dur_us,
            "has_audio": False,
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
            "material_id": mat_id,
            "source_timerange": {"start": 0, "duration": dur_us},
            "target_timerange": {"start": start_us, "duration": dur_us},
            "clip": {
                "alpha": 1.0,
                "flip": {"horizontal": False, "vertical": False},
                "rotation": 0.0,
                "scale": {"x": scale, "y": scale},
                "transform": {"x": tx, "y": ty},
            },
            "volume": 0.0,
            "speed": 1.0,
            "visible": True,
            "render_index": RENDER_INDEX,
            "extra_material_refs": [speed_id],
        })
        manifest_items.append({
            "concept_id": item.get("concept_id"),
            "alpha_png": str(alpha_png),
            "start_s": start_s,
            "duration_s": duration_s,
            "corner": corner,
            "scale": scale,
            "transform": {"x": tx, "y": ty},
        })

    draft["tracks"].append({
        "id": str(uuid.uuid4()).upper(),
        "type": "video",
        "name": TRACK_NAME,
        "attribute": 0,
        "flag": 0,
        "segments": new_segments,
        "hunyuan_icon_managed": True,
    })

    target = output_path or draft_content_path
    target.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"track_name": TRACK_NAME, "render_index": RENDER_INDEX, "count": len(manifest_items), "items": manifest_items}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="形态2：下载去背混元图标并幂等注入剪映独立「图标叠加」轨")
    parser.add_argument("placements_json", type=Path, help="图标落点计划 JSON")
    parser.add_argument("--cache-dir", type=Path, required=True, help="外部当期图标缓存目录（严禁指向仓库内）")
    parser.add_argument("--draft", type=Path, required=True, help="目标明文 draft_content.json")
    args = parser.parse_args(argv)

    placements = json.loads(args.placements_json.read_text(encoding="utf-8-sig"))
    res = inject_icon_track(args.draft, placements, cache_dir=args.cache_dir)
    print(f"ICON_TRACK_INJECTED: {res['count']} icons -> {args.draft} (track={res['track_name']}, render_index={res['render_index']})")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        sys.exit(f"ICON_TRACK_ERROR: {exc}")
