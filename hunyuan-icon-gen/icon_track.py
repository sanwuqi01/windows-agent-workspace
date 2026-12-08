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
from functools import cache
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import urllib.error
import urllib.request
import uuid
from typing import Any, Callable

from plan_icons import (
    DEFAULT_SCALE, SAFE_CORNERS, TOKENS, TRACK_DEFAULTS,
    EXCLUDED_RUNTIME_TOP_DIRS as EXCLUDED_RUNTIME_TOP_DIRS,
    assert_external_path as _assert_outside_repo,
    publish_external_file as _publish_file,
)
from remove_bg import key_icon_to_transparent_png

TRACK_NAME = TRACK_DEFAULTS["track_name"]
RENDER_INDEX = int(TRACK_DEFAULTS["render_index"])
DEFAULT_CONFIG_PATH = Path.home() / ".dsh" / "hunyuan_icon.json"

CANVAS_W = 1080.0
CANVAS_H = 1920.0


def px_to_jianying_transform(x_px: float, y_px: float) -> tuple[float, float]:
    tx = round((x_px - CANVAS_W / 2.0) / (CANVAS_W / 2.0), 7)
    ty = round((CANVAS_H / 2.0 - y_px) / CANVAS_H, 7)
    return tx, ty


def _alpha_cache_path(cache_dir: Path, concept: str) -> Path:
    if not concept or re.search(r'[<>:"/\\|?*\x00-\x1f]', concept):
        raise ValueError(f"concept_id 无法作为缓存文件名：{concept!r}")
    path = cache_dir / f"{concept}_alpha.png"
    _assert_outside_repo(path)
    return path


def load_http_config(
    endpoint: str | None = None,
    token: str | None = None,
    config_path: Path | None = None,
) -> tuple[str, str]:
    """Resolve CloudBase HTTP endpoint and token from CLI -> env -> non-git local config."""
    cfg_url = ""
    cfg_tok = ""
    cfg_file = config_path or DEFAULT_CONFIG_PATH
    if cfg_file and cfg_file.is_file():
        data = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            cfg_url = str(data.get("endpoint") or data.get("url") or "").strip()
            cfg_tok = str(data.get("token") or data.get("icon_api_token") or "").strip()

    resolved_url = (endpoint or os.environ.get("CLOUDBASE_ICON_URL", "") or cfg_url).strip()
    resolved_tok = (token or os.environ.get("CLOUDBASE_ICON_TOKEN", "") or cfg_tok).strip()
    if not resolved_url or not resolved_tok:
        raise ValueError(
            "缺少混元生图 HTTP 触发配置：请设置环境变量 CLOUDBASE_ICON_URL / CLOUDBASE_ICON_TOKEN，"
            f"或在非仓库本机文件 {cfg_file} 中写入 endpoint 与 token。"
        )
    if not resolved_url.startswith(("https://", "http://")):
        raise ValueError(f"无效的混元生图 HTTP 地址：{resolved_url}")
    return resolved_url, resolved_tok


def _call_cloudbase_http(
    *,
    endpoint: str,
    token: str,
    prompt: str,
    concept_id: str,
    size: str = "1024x1024",
    seed: int | None = None,
    timeout: int = 180,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "prompt": prompt,
        "conceptId": concept_id,
        "size": size,
    }
    if isinstance(seed, int):
        body["seed"] = seed
    raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=raw_body,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "X-Icon-Token": token,
            "User-Agent": "hunyuan-icon-gen/2.1",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        with exc:
            err_text = exc.read().decode("utf-8", errors="replace")[:300]
        raise ValueError(f"CloudBase HTTP 生图失败（HTTP {exc.code}）：{err_text}") from exc
    if not isinstance(payload, dict) or payload.get("ok") is False or payload.get("error"):
        raise ValueError(f"CloudBase 生图返回异常：{payload}")
    if not payload.get("tempFileURL"):
        raise ValueError(f"CloudBase 生图未返回 tempFileURL：{payload}")
    return payload


def generate_icons_via_http(
    plan: dict[str, Any],
    *,
    cache_dir: Path,
    endpoint: str,
    token: str,
    timeout: int = 180,
) -> dict[str, Any]:
    """Generate all icons in icon_plan.json via CloudBase HTTP trigger, cache & alpha-key externally."""
    _assert_outside_repo(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    icons = plan.get("icons")
    if not isinstance(icons, list) or not icons:
        raise ValueError("icon_plan 缺少非空 icons 数组")

    results: list[dict[str, Any]] = []
    for idx, icon in enumerate(icons):
        concept = str(icon.get("concept_id") or f"icon_{idx + 1}").strip()
        alpha_path = _alpha_cache_path(cache_dir, concept)
        if alpha_path.is_file():
            results.append({
                "concept_id": concept,
                "alpha_png": str(alpha_path),
                "source": str(alpha_path),
                "already_transparent": True,
                "cached": True,
            })
            continue

        prompt = str(icon.get("prompt") or "").strip()
        if not prompt:
            raise ValueError(f"图标项缺少 prompt：{concept}")
        req_meta = icon.get("cloudbase_request") if isinstance(icon.get("cloudbase_request"), dict) else {}
        size = str(req_meta.get("size") or TOKENS.get("size", "1024x1024"))
        seed = req_meta.get("seed") if isinstance(req_meta.get("seed"), int) else None

        resp = _call_cloudbase_http(
            endpoint=endpoint,
            token=token,
            prompt=prompt,
            concept_id=concept,
            size=size,
            seed=seed,
            timeout=timeout,
        )
        alpha_png = _materialize_alpha_icon(
            {"concept_id": concept, "source": resp["tempFileURL"], "key_bg": "black"},
            cache_dir,
            refresh_source=True,
        )
        results.append({
            "concept_id": concept,
            "style": resp.get("style", "frosted_3d"),
            "fileID": resp.get("fileID", ""),
            "tempFileURL": resp["tempFileURL"],
            "alpha_png": str(alpha_png),
            "source": str(alpha_png),
            "already_transparent": True,
            "cached": False,
        })
    return {"provider": "cloudbase_http", "count": len(results), "icons": results}


def _materialize_alpha_icon(
    item: dict[str, Any],
    cache_dir: Path,
    *,
    get_http_config: Callable[[], tuple[str, str]] | None = None,
    shared_cache: Path | None = None,
    refresh_source: bool = False,
) -> Path:
    concept = str(item.get("concept_id") or "icon").strip()
    alpha_path = _alpha_cache_path(cache_dir, concept)
    source = str(item.get("source") or "").strip()
    shared_path = None

    if not source and item.get("prompt") and (get_http_config is not None or shared_cache is not None):
        if alpha_path.is_file():
            return alpha_path
        if shared_cache is not None:
            shared_path = _alpha_cache_path(shared_cache, concept)
            if shared_path.is_file():
                _publish_file(alpha_path, lambda staged: shutil.copyfile(shared_path, staged))
                return alpha_path
        if get_http_config is not None:
            endpoint, token = get_http_config()
            resp = _call_cloudbase_http(
                endpoint=endpoint,
                token=token,
                prompt=str(item["prompt"]).strip(),
                concept_id=concept,
                size=str(item.get("size") or TOKENS.get("size", "1024x1024")),
                seed=item.get("seed") if isinstance(item.get("seed"), int) else None,
            )
            source = resp["tempFileURL"]
            refresh_source = True

    if not source:
        raise ValueError(f"图标项缺少 source（URL 或本地路径，或启用 --auto-generate + prompt）：{concept}")

    if source.startswith(("https://", "http://")):
        ext = Path(source.split("?", 1)[0]).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]+", ext):
            ext = ".jpg"
        raw_path = cache_dir / f"{concept}_raw{ext}"
        _assert_outside_repo(raw_path)
        if refresh_source or not raw_path.is_file():
            req = urllib.request.Request(source, headers={"User-Agent": "hunyuan-icon-gen/2.1"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                _publish_file(raw_path, lambda staged: staged.write_bytes(resp.read()))
    else:
        raw_path = Path(source)
        if not raw_path.is_file():
            raise FileNotFoundError(f"图标源文件不存在：{raw_path}")

    if item.get("already_transparent") and raw_path.suffix.lower() == ".png":
        return raw_path

    if not alpha_path.is_file():
        def render_alpha(staged: Path) -> None:
            key_icon_to_transparent_png(
                raw_path, staged,
                bg=str(item.get("key_bg", "black")),
                size=int(TOKENS.get("output_png_size", 512)),
            )
            if shared_path is not None:
                shared_path.parent.mkdir(parents=True, exist_ok=True)
                _publish_file(shared_path, lambda target: shutil.copyfile(staged, target))

        _publish_file(alpha_path, render_alpha)
    return alpha_path


def inject_icon_track(
    draft_content_path: Path,
    placements: dict[str, Any],
    *,
    cache_dir: Path,
    output_path: Path | None = None,
    http_config: tuple[str, str] | None = None,
    shared_cache: Path | None = None,
    get_http_config: Callable[[], tuple[str, str]] | None = None,
) -> dict[str, Any]:
    _assert_outside_repo(cache_dir)
    if shared_cache is not None:
        _assert_outside_repo(shared_cache)
    target = output_path or draft_content_path
    _assert_outside_repo(target)
    if http_config is not None:
        get_http_config = lambda: http_config

    raw = draft_content_path.read_bytes()
    if not raw.startswith(b"{"):
        raise ValueError(f"草稿已加密或非 JSON，禁止写入：{draft_content_path}")
    draft = json.loads(raw.decode("utf-8"))

    items = placements.get("items")
    if not isinstance(items, list) or (not items and placements.get("schema_version") != 3):
        raise ValueError("icon_placements 缺少有效 items 数组")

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

    if sorted_items:
        cache_dir.mkdir(parents=True, exist_ok=True)
    for item in sorted_items:
        start_s = float(item["start_s"])
        duration_s = float(item["duration_s"])
        if not math.isfinite(start_s + duration_s) or start_s < 0 or duration_s <= 0:
            raise ValueError(f"无效时码：start_s={start_s}, duration_s={duration_s}")

        corner = str(item.get("corner", "top_right"))
        if corner not in SAFE_CORNERS:
            raise ValueError(f"无效角位 {corner}（可选：{sorted(SAFE_CORNERS)}）")
        pos = SAFE_CORNERS[corner]
        tx, ty = px_to_jianying_transform(pos["x_px"], pos["y_px"])
        scale = float(item.get("scale", DEFAULT_SCALE))
        if not math.isfinite(scale) or scale <= 0:
            raise ValueError(f"无效 scale：{scale}")

        alpha_png = _materialize_alpha_icon(
            item, cache_dir, get_http_config=get_http_config, shared_cache=shared_cache,
        )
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

    if new_segments:
        draft["tracks"].append({
            "id": str(uuid.uuid4()).upper(),
            "type": "video",
            "name": TRACK_NAME,
            "attribute": 0,
            "flag": 0,
            "segments": new_segments,
            "hunyuan_icon_managed": True,
        })

    rendered = json.dumps(draft, ensure_ascii=False, indent=2)
    _publish_file(target, lambda staged: staged.write_text(rendered, encoding="utf-8", newline="\n"))
    return {"track_name": TRACK_NAME, "render_index": RENDER_INDEX, "count": len(manifest_items), "items": manifest_items}


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == "generate":
        parser = argparse.ArgumentParser(description="通过 CloudBase HTTP 触发器批量生图并去背至外部缓存")
        parser.add_argument("plan_json", type=Path, help="icon_plan.json 路径")
        parser.add_argument("--cache-dir", type=Path, required=True, help="外部当期图标缓存目录（严禁指向仓库内）")
        parser.add_argument("--out-manifest", type=Path, default=None, help="可选：输出已生成图标清单 JSON（严禁指向仓库内）")
        parser.add_argument("--endpoint", default=None, help="CloudBase HTTP 触发 URL（默认读 CLOUDBASE_ICON_URL 或 ~/.dsh/hunyuan_icon.json）")
        parser.add_argument("--token", default=None, help="X-Icon-Token 口令（默认读 CLOUDBASE_ICON_TOKEN 或 ~/.dsh/hunyuan_icon.json）")
        parser.add_argument("--config", type=Path, default=None, help="可选：非仓库本机配置文件路径")
        parsed = parser.parse_args(args_list[1:])
        if parsed.out_manifest:
            _assert_outside_repo(parsed.out_manifest)
        endpoint, token = load_http_config(parsed.endpoint, parsed.token, parsed.config)
        plan = json.loads(parsed.plan_json.read_text(encoding="utf-8-sig"))
        res = generate_icons_via_http(plan, cache_dir=parsed.cache_dir, endpoint=endpoint, token=token)
        if parsed.out_manifest:
            parsed.out_manifest.parent.mkdir(parents=True, exist_ok=True)
            rendered = json.dumps(res, ensure_ascii=False, indent=2)
            _publish_file(parsed.out_manifest, lambda staged: staged.write_text(rendered, encoding="utf-8", newline="\n"))
        print(f"ICON_HTTP_GENERATED: {res['count']} icons -> {parsed.cache_dir}")
        return 0

    parser = argparse.ArgumentParser(description="形态2：下载去背混元图标并幂等注入剪映独立「图标叠加」轨")
    parser.add_argument("placements_json", type=Path, help="图标落点计划 JSON")
    parser.add_argument("--cache-dir", type=Path, required=True, help="外部当期图标缓存目录（严禁指向仓库内）")
    parser.add_argument("--shared-cache", type=Path, help="可选：外部跨期缓存目录，按 concept_id 复用去背图标")
    parser.add_argument("--draft", type=Path, required=True, help="目标明文 draft_content.json")
    parser.add_argument("--auto-generate", action="store_true", help="若落点项仅含 prompt 无 source，则自动调 CloudBase HTTP 生图")
    parser.add_argument("--endpoint", default=None, help="可选：CloudBase HTTP 触发 URL")
    parser.add_argument("--token", default=None, help="可选：X-Icon-Token 口令")
    parser.add_argument("--config", type=Path, default=None, help="可选：非仓库本机配置文件路径")
    args = parser.parse_args(args_list)

    @cache
    def get_http_config() -> tuple[str, str]:
        return load_http_config(args.endpoint, args.token, args.config)

    placements = json.loads(args.placements_json.read_text(encoding="utf-8-sig"))
    res = inject_icon_track(
        args.draft, placements, cache_dir=args.cache_dir, shared_cache=args.shared_cache,
        get_http_config=get_http_config if args.auto_generate else None,
    )
    print(f"ICON_TRACK_INJECTED: {res['count']} icons -> {args.draft} (track={res['track_name']}, render_index={res['render_index']})")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        sys.exit(f"ICON_TRACK_ERROR: {exc}")
