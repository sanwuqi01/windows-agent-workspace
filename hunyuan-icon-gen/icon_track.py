"""Mode 2: Download/alpha-key Hunyuan artwork into an external episode cache and inject a
standalone editable `图标叠加` track into an unencrypted Jianying draft_content.json.

- Zero files written into the git repository (hard path guard).
- Standalone video/photo track (`render_index=11500`, above AI empty shots 10000, below kinetic text 12000).
- Fully draggable & resizable by hand inside Jianying Pro.

Usage:
  python icon_track.py <placements.json> --cache-dir "<episode_work>\\icons_cache" --draft "<draft_content.json>"
"""
from __future__ import annotations

import argparse
from collections.abc import Iterable
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from contextlib import ExitStack
from dataclasses import dataclass
from decimal import Decimal
from functools import cache
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from threading import Event
import time
import unicodedata
import urllib.error
import urllib.request
import uuid
from typing import Any, Callable

if __package__:
    from .plan_icons import (
        DEFAULT_MIN_GAP_S, DEFAULT_SCALE, DEFAULT_TAIL_GUARD_S, SAFE_CORNERS, TOKENS, TRACK_DEFAULTS, US_PER_SECOND,
        _compute_free_windows_us, _format_us, _max_fittable, _number, _seconds, _timed_ranges, _to_us, _usable_seconds,
        check_avoid_ranges, compute_density_bounds, check_caption, check_scale, draft_captions, DEFAULT_CORNER,
        check_watercolor_item, read_plan_json, validate_placements, validated_concept_id,
        EXCLUDED_RUNTIME_TOP_DIRS as EXCLUDED_RUNTIME_TOP_DIRS,
        assert_external_path as _assert_outside_repo,
        publish_external_file as _publish_file,
    )
    from .remove_bg import _assert_no_symlink_path, key_icon_to_transparent_png, validate_rgba_png
else:
    from plan_icons import (
        DEFAULT_MIN_GAP_S, DEFAULT_SCALE, DEFAULT_TAIL_GUARD_S, SAFE_CORNERS, TOKENS, TRACK_DEFAULTS, US_PER_SECOND,
        _compute_free_windows_us, _format_us, _max_fittable, _number, _seconds, _timed_ranges, _to_us, _usable_seconds,
        check_avoid_ranges, compute_density_bounds, check_caption, check_scale, draft_captions, DEFAULT_CORNER,
        check_watercolor_item, read_plan_json, validate_placements, validated_concept_id,
        EXCLUDED_RUNTIME_TOP_DIRS as EXCLUDED_RUNTIME_TOP_DIRS,
        assert_external_path as _assert_outside_repo,
        publish_external_file as _publish_file,
    )
    from remove_bg import _assert_no_symlink_path, key_icon_to_transparent_png, validate_rgba_png

TRACK_NAME = TRACK_DEFAULTS["track_name"]
RENDER_INDEX = int(TRACK_DEFAULTS["render_index"])
DEFAULT_CONFIG_PATH = Path.home() / ".dsh" / "hunyuan_icon.json"

CANVAS_W = 1080.0
CANVAS_H = 1920.0


def px_to_jianying_transform(x_px: float, y_px: float) -> tuple[float, float]:
    tx = round((x_px - CANVAS_W / 2.0) / (CANVAS_W / 2.0), 7)
    ty = round((CANVAS_H / 2.0 - y_px) / CANVAS_H, 7)
    return tx, ty


def _check_cache_path(path: Path, *, directory: bool = False) -> None:
    _assert_no_symlink_path(path)
    _assert_outside_repo(path)
    if path.exists() and (not path.is_dir() if directory else not path.is_file()):
        expected = "目录" if directory else "普通文件"
        raise ValueError(f"图标缓存路径必须为{expected}：{path}")


def _int_value(value: Any, field: str) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value():
        if value.adjusted() <= 18:
            return int(value)
    raise ValueError(f"{field} 必须是整数")


def _trimmed_text(value: Any, field: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field} 必须是字符串")
    return value.strip()


def _alpha_filename(
    concept: str, style: str, model: str, prompt: str, source: str = "", *, key_bg: str = "black",
) -> str:
    key = concept.lower()
    if prompt or key_bg != "black":
        identity = [unicodedata.normalize("NFC", value.strip()) for value in (style, model, prompt, key_bg)]
        if source:
            identity.append(source)
        fingerprint = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
        key += f"_{fingerprint}"
    return f"{key}_alpha.png"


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
    retry_delay: float = 0.5,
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
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            with exc:
                if attempt == 2 or not (exc.code == 429 or 500 <= exc.code < 600):
                    err_text = exc.read().decode("utf-8", errors="replace")[:300]
                    raise ValueError(f"CloudBase HTTP 生图失败（HTTP {exc.code}）：{err_text}") from exc
            time.sleep(retry_delay * 3 ** attempt)
    if not isinstance(payload, dict) or payload.get("ok") is False or payload.get("error"):
        raise ValueError(f"CloudBase 生图返回异常：{payload}")
    if not payload.get("tempFileURL"):
        raise ValueError(f"CloudBase 生图未返回 tempFileURL：{payload}")
    return payload


@dataclass(frozen=True)
class IconAsset:
    concept: str
    prompt: str
    source: str
    transparent: bool
    background: str
    size: str
    seed: int | None
    local: Path
    shared: Path | None
    cached: Path | None
    style: str

    @property
    def alpha_path(self) -> Path:
        return self.cached if self.cached is not None and self.cached != self.shared else self.local


def _prepare_asset(
    item: dict[str, Any], plan: dict[str, Any], cache_dir: Path,
    shared_cache: Path | None, can_generate: bool, *, strict: bool,
) -> IconAsset:
    raw_concept = item.get("concept_id", "icon")
    if strict:
        concept = validated_concept_id(raw_concept, "图标项")
    else:
        concept = str(raw_concept or "icon").strip()
        if (not 1 <= len(concept) <= 64 or len(concept.lower().encode("utf-8")) > 225
                or re.search(r'[<>:"/\\|?*\x00-\x1f]', concept)):
            raise ValueError(f"concept_id 无法作为缓存文件名（最多 64 字符）：{concept!r}")

    prompt = _trimmed_text(item.get("prompt", ""), f"{concept}.prompt")
    source = _trimmed_text(item.get("source", ""), f"{concept}.source")
    request = item.get("cloudbase_request", {})
    if not isinstance(request, dict):
        raise ValueError(f"{concept}.cloudbase_request 必须是对象")
    # Unversioned plans may carry pre-existing, custom prompts and keyed sources.
    style = _trimmed_text(item.get("style_id", plan.get("style_id", "frosted_3d")), f"{concept}.style_id")
    if style == "watercolor" and not source:
        check_watercolor_item(item)
    model = _trimmed_text(request.get("model", item.get("model", plan.get("model", TOKENS["model"]))), f"{concept}.model")
    size = _trimmed_text(request.get("size", item.get("size", TOKENS["size"])), f"{concept}.size")
    seed = request.get("seed", item.get("seed"))
    if seed is not None:
        seed = _int_value(seed, f"{concept}.seed")
    background = item.get("key_bg", "black")
    if background not in ("black", "white"):
        raise ValueError(f"{concept}.key_bg 仅支持 black 或 white")
    local = cache_dir / _alpha_filename(concept, style, model, prompt, source, key_bg=background)
    shared = shared_cache / local.name if shared_cache is not None and prompt and not source else None

    candidates = [local]
    if not prompt and background == "black" and concept != concept.lower():
        # Preserve pre-existing mixed-case files from old, prompt-less callers.
        candidates.append(cache_dir / f"{concept}_alpha.png")
    if shared is not None:
        candidates.append(shared)
    for candidate in candidates:
        _check_cache_path(candidate)

    transparent = bool(item.get("already_transparent"))
    if source and not source.startswith(("https://", "http://")):
        source_path = Path(source)
        _assert_no_symlink_path(source_path)
        if transparent and source_path.suffix.lower() == ".png":
            validate_rgba_png(source_path)
            return IconAsset(concept, prompt, source, transparent, background, size, seed, local, shared, source_path, style)

    cached = None
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            validate_rgba_png(candidate)
        except ValueError:
            if not can_generate or not (prompt or source):
                raise
        else:
            cached = candidate
            break

    if cached is None:
        if source and not source.startswith(("https://", "http://")) and not Path(source).is_file():
            raise FileNotFoundError(f"图标源文件不存在：{source}")
        if not source and not (prompt and can_generate):
            raise ValueError(f"图标项缺少可用缓存或 source（也可启用 --auto-generate + prompt）：{concept}")
        if not source:
            validated_concept_id(concept, "生图项")
    return IconAsset(concept, prompt, source, transparent, background, size, seed, local, shared, cached, style)


def _publish_alpha_copy(source: Path, target: Path) -> None:
    _check_cache_path(target)
    validate_rgba_png(source)
    if source == target:
        return
    target.parent.mkdir(parents=True, exist_ok=True)

    def copy_alpha(staged: Path) -> None:
        shutil.copyfile(source, staged)
        validate_rgba_png(staged)

    _publish_file(target, copy_alpha)


def _stage_alpha_icon(
    asset: IconAsset, stage: Path, get_http_config: Callable[[], tuple[str, str]] | None, *, timeout: int = 180,
) -> tuple[Path, dict[str, Any]]:
    response = {}
    source = asset.source
    if not source:
        if get_http_config is None:
            raise ValueError(f"未启用自动生图：{asset.concept}")
        endpoint, token = get_http_config()
        response = _call_cloudbase_http(
            endpoint=endpoint, token=token, prompt=asset.prompt, concept_id=asset.concept,
            size=asset.size, seed=asset.seed, timeout=timeout,
        )
        source = response["tempFileURL"]
        if not isinstance(source, str) or not source.startswith(("https://", "http://")):
            raise ValueError("CloudBase tempFileURL 必须是 HTTP(S) 地址")

    if source.startswith(("https://", "http://")):
        raw_path = stage / "download"
        _assert_outside_repo(raw_path)
        req = urllib.request.Request(source, headers={"User-Agent": "hunyuan-icon-gen/2.1"})
        with urllib.request.urlopen(req, timeout=30) as resp, raw_path.open("wb") as raw_file:
            shutil.copyfileobj(resp, raw_file)
    else:
        raw_path = Path(source)
        _assert_no_symlink_path(raw_path)
    staged_alpha = stage / "alpha.png"
    if asset.transparent and Path(source.split("?", 1)[0]).suffix.lower() == ".png":
        shutil.copyfile(raw_path, staged_alpha)
    else:
        ink_kind = None
        if asset.style == "kinetic_ink" and asset.background == "black":
            ink_kind = "sms_phone" if "手机" in asset.prompt and "信封" in asset.prompt else "object"
        color = asset.style in ("watercolor", "object_color")
        key_icon_to_transparent_png(
            raw_path, staged_alpha, bg=asset.background, fit_subject=color or asset.style == "clinical_3d",
            ink_kind=ink_kind, object_color=color, watercolor=asset.style == "watercolor",
        )
    validate_rgba_png(staged_alpha)
    return staged_alpha, response


def _materialize_alpha_icon(
    asset: IconAsset, get_http_config: Callable[[], tuple[str, str]], *, timeout: int,
) -> tuple[Path, dict[str, Any]]:
    # A repeated legacy item may have filled this cache after preflight.
    if asset.cached is not None:
        return asset.cached, {}
    _check_cache_path(asset.local)
    if asset.local.is_file():
        try:
            validate_rgba_png(asset.local)
        except ValueError:
            pass
        else:
            return asset.local, {}
    asset.local.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=asset.local.parent) as directory:
        staged_alpha, response = _stage_alpha_icon(asset, Path(directory), get_http_config, timeout=timeout)
        _check_cache_path(asset.local)
        os.replace(staged_alpha, asset.local)
    return asset.local, response


def _run_icon_jobs(fn, jobs, workers: int, **kwargs):
    """Stop queued work on the first failure and return successful results in input order."""
    failed = Event()

    def run(args):
        # A worker may dequeue another job before the caller can cancel the queue.
        if failed.is_set():
            return
        try:
            return fn(*args, **kwargs)
        except BaseException:
            failed.set()
            raise

    with ThreadPoolExecutor(max_workers=min(workers, len(jobs))) as pool:
        try:
            futures = [pool.submit(run, args) for args in jobs]
            completed, _ = wait(futures, return_when=FIRST_EXCEPTION)
            for future in completed:
                future.result()
            return [future.result() for future in futures]
        except BaseException:
            pool.shutdown(wait=True, cancel_futures=True)
            raise


def _publish_icon_assets(
    assets: list[IconAsset], cache_dir: Path,
    get_http_config: Callable[[], tuple[str, str]] | None,
    *, workers: int = 1,
) -> None:
    if workers < 1:
        raise ValueError(f"workers 必须 >= 1：{workers}")
    with ExitStack() as stack:
        pending: dict[Path, tuple[IconAsset, Path]] = {}
        staging = None
        uncached_jobs: list[tuple[IconAsset, Path]] = []
        seen_locals: set[Path] = set()
        for asset in assets:
            if asset.local in seen_locals:
                continue
            seen_locals.add(asset.local)
            if asset.cached is None:
                if staging is None:
                    _check_cache_path(cache_dir, directory=True)
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    staging = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=cache_dir)))
                item_stage = staging / str(len(uncached_jobs))
                item_stage.mkdir()
                uncached_jobs.append((asset, item_stage))
            elif asset.cached == asset.shared:
                pending[asset.local] = asset, asset.cached

        if uncached_jobs:
            resolved_getter = get_http_config
            if workers > 1 and len(uncached_jobs) > 1 and get_http_config is not None and any(not a.source for a, _ in uncached_jobs):
                cfg = get_http_config()
                resolved_getter = lambda _cfg=cfg: _cfg

            if workers > 1 and len(uncached_jobs) > 1:
                staged_results = _run_icon_jobs(
                    _stage_alpha_icon,
                    [(asset, item_stage, resolved_getter) for asset, item_stage in uncached_jobs],
                    workers,
                )
            else:
                staged_results = [
                    _stage_alpha_icon(asset, item_stage, resolved_getter)
                    for asset, item_stage in uncached_jobs
                ]
            for (asset, _), (alpha, _) in zip(uncached_jobs, staged_results):
                pending[asset.local] = asset, alpha

        for local, (asset, alpha) in pending.items():
            if asset.cached is None:
                _check_cache_path(local)
                os.replace(alpha, local)
            else:
                _publish_alpha_copy(alpha, local)



def _sync_shared_cache(assets: list[IconAsset]) -> list[str]:
    entries = {asset.shared: asset.local for asset in assets
               if asset.shared is not None and asset.cached != asset.shared}
    warnings = []
    for shared, local in entries.items():
        try:
            if shared.is_file():
                try:
                    validate_rgba_png(shared)
                except ValueError:
                    pass
                else:
                    continue
            _publish_alpha_copy(local, shared)
        except (OSError, ValueError) as exc:
            warning = f"草稿已提交，共享缓存条目 {shared} 未同步完成：{exc}。可用相同参数重试补齐。"
            warnings.append(warning)
            print(f"ICON_SHARED_CACHE_WARNING: {warning}", file=sys.stderr)
    return warnings


def generate_icons_via_http(
    plan: dict[str, Any], *, cache_dir: Path, endpoint: str | None = None, token: str | None = None,
    timeout: int = 180, get_http_config: Callable[[], tuple[str, str]] | None = None,
    workers: int = 1,
) -> dict[str, Any]:
    """Generate a legacy icon plan using the same validated cache as inject."""
    if workers < 1:
        raise ValueError(f"workers 必须 >= 1：{workers}")
    _check_cache_path(cache_dir, directory=True)
    icons = plan.get("icons") if isinstance(plan, dict) else None
    if not isinstance(icons, list) or not icons:
        raise ValueError("icon_plan 缺少非空 icons 数组")
    if get_http_config is None:
        @cache
        def get_http_config() -> tuple[str, str]:
            if endpoint and token:
                return endpoint, token
            return load_http_config(endpoint, token)

    assets = []
    for index, icon in enumerate(icons, 1):
        if not isinstance(icon, dict):
            raise ValueError(f"icons[{index}] 必须是对象")
        item = {**icon, "concept_id": icon.get("concept_id") or f"icon_{index}"}
        assets.append(_prepare_asset(item, plan, cache_dir, None, True, strict=False))

    unique_assets: list[IconAsset] = []
    seen_locals: set[Path] = set()
    for asset in assets:
        if asset.local not in seen_locals:
            seen_locals.add(asset.local)
            unique_assets.append(asset)

    resolved_getter = get_http_config
    if workers > 1 and len(unique_assets) > 1 and any(a.cached is None and not a.source for a in unique_assets):
        cfg = get_http_config()
        resolved_getter = lambda _cfg=cfg: _cfg

    if workers > 1 and len(unique_assets) > 1:
        generated = _run_icon_jobs(
            _materialize_alpha_icon, [(asset, resolved_getter) for asset in unique_assets], workers, timeout=timeout,
        )
        materialized = {asset.local: result for asset, result in zip(unique_assets, generated)}
    else:
        materialized = {
            asset.local: _materialize_alpha_icon(asset, resolved_getter, timeout=timeout)
            for asset in unique_assets
        }

    results = []
    emitted_locals: set[Path] = set()
    for asset in assets:
        alpha_png, response = materialized[asset.local]
        if asset.local in emitted_locals:
            response = {}
        emitted_locals.add(asset.local)
        result = {
            "concept_id": asset.concept, "alpha_png": str(alpha_png), "source": str(alpha_png),
            "already_transparent": True, "cached": asset.cached is not None or (not asset.source and not response),
        }
        if response:
            result.update(style=asset.style, fileID=response.get("fileID", ""),
                          tempFileURL=response["tempFileURL"])
        results.append(result)
    return {"provider": "cloudbase_http", "count": len(results), "icons": results}


def _segment_refs(track: dict, *, require_material: bool = False) -> tuple[set[str], set[str]]:
    primary_refs, extra_refs = set(), set()
    name = track.get("name") or track.get("id") or "?"
    segments = track.get("segments", [])
    if not isinstance(segments, list):
        raise ValueError(f"轨道 {name} 的 segments 必须是数组")
    for index, segment in enumerate(segments, 1):
        field = f"轨道 {name} 片段 {index}"
        if not isinstance(segment, dict):
            raise ValueError(f"{field} 必须是对象")
        material = segment.get("material_id")
        extra = segment.get("extra_material_refs", [])
        if require_material and not material:
            raise ValueError(f"{field}.material_id 缺少素材引用")
        if material is not None and not isinstance(material, str):
            raise ValueError(f"{field}.material_id 必须是字符串")
        if not isinstance(extra, list) or any(not isinstance(ref, str) or not ref for ref in extra):
            raise ValueError(f"{field}.extra_material_refs 必须是非空素材 ID 的数组")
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
                raise ValueError(f"草稿 materials.{kind} 必须是素材对象数组")
            materials[kind] = [row for row in rows if row.get("id") not in unreferenced]


def _prune_managed_tracks(draft: dict) -> tuple[list, dict, int]:
    tracks = draft.setdefault("tracks", [])
    materials = draft.setdefault("materials", {})
    if not isinstance(tracks, list) or any(not isinstance(track, dict) for track in tracks):
        raise ValueError("草稿 tracks 必须是轨道对象数组")
    if not isinstance(materials, dict):
        raise ValueError("草稿 materials 必须是对象")
    retained = []
    removed_refs, retained_primary_refs, retained_extra_refs = set(), set(), set()
    for track in tracks:
        managed = track.get("hunyuan_icon_managed") is True
        primary_refs, extra_refs = _segment_refs(track, require_material=not managed)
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
        raise ValueError(f"保留轨道存在悬空素材引用 material_id：{', '.join(sorted(dangling_primary))}")
    new_dangling_extra = retained_extra_refs - existing_ids_after - preexisting_dangling_extra
    if new_dangling_extra:
        raise ValueError(f"清理引入新的悬空素材引用 extra_material_refs：{', '.join(sorted(new_dangling_extra))}")
    draft["tracks"] = retained
    return retained, materials, len(preexisting_dangling_extra)


@dataclass
class _VideoTrack:
    intervals: list[tuple[int, int]]
    layers: list[int | float]
    muted: bool


def _covers(coverage: Iterable[tuple[int, int]], intervals: list[tuple[int, int]]) -> bool:
    """Check sorted intervals against the union of lower layers, as in draft_compose."""
    merged: list[tuple[int, int]] = []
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


def _draft_duration_s(draft: dict, *, strict: bool, required: bool) -> Decimal | None:
    declared = draft.get("duration")
    if "duration" in draft and (type(declared) is not int or declared < 0):
        raise ValueError("草稿 duration 必须是非负整数微秒")
    candidates = []
    for track in draft["tracks"]:
        if (track.get("type") != "video" or track.get("draft_compose_source") == "overlay"
                or track.get("kinetic_typography_managed") is True
                or any(str(track.get(key, "")).casefold() in {"空镜", "overlay"} for key in ("name", "id"))):
            continue
        intervals = []
        segments = track.get("segments", [])
        for segment in segments:
            time = segment.get("target_timerange", {})
            if not isinstance(time, dict):
                continue
            start, duration = time.get("start"), time.get("duration")
            if type(start) is int and type(duration) is int and start >= 0 and duration > 0:
                intervals.append((start, start + duration))
        if not intervals:
            continue
        layers = [segment.get("render_index", 0) for segment in segments]
        if not all(type(layer) in (int, float) for layer in layers):
            layers = []
        muted = all(segment.get("volume") == 0 for segment in segments)
        candidates.append(_VideoTrack(sorted(intervals), layers, muted))

    spans = []
    for track in candidates:
        if track.muted and track.layers:
            lower = (interval for other in candidates if other.layers and max(other.layers) < min(track.layers)
                     for interval in other.intervals)
            if _covers(lower, track.intervals):
                continue
        start = end = track.intervals[0][0]
        for left, right in track.intervals:
            if left > end:
                break
            end = max(end, right)
        spans.append((start, min(track.layers, default=0), end))

    # The first base video track can be followed by episode tracks laid end to end.
    # Other overlapping tracks cannot extend the main timeline.
    main_end = 0
    for start, _, end in sorted(spans, key=lambda span: (span[0], span[1], -span[2])):
        if start == main_end:
            main_end = end

    if required and not main_end:
        raise ValueError("v3 落点需要有有效时间范围的草稿主视频轨")
    limits = [limit for limit in (main_end or None, None if strict else declared) if limit is not None]
    return _seconds(Decimal(min(limits)).scaleb(-6), "草稿主轨时长") if limits else None


def _check_injection_inputs(placements: dict[str, Any], cache_dir: Path, shared_cache: Path | None) -> None:
    if not isinstance(placements, dict):
        raise ValueError("icon_placements 必须是对象")
    _check_cache_path(cache_dir, directory=True)
    if shared_cache is not None:
        _check_cache_path(shared_cache, directory=True)
        if cache_dir.resolve().is_relative_to(shared_cache.resolve()):
            raise ValueError("当期缓存必须位于共享缓存目录之外")


def _prepare_icon_injection(
    draft: dict[str, Any],
    placements: dict[str, Any],
    *,
    cache_dir: Path,
    shared_cache: Path | None,
    can_generate: bool,
    allow_draft_track_overlap: bool = False,
) -> tuple[dict[str, Any], list[IconAsset], bool]:
    schema = _int_value(placements.get("schema_version", 1), "schema_version")
    strict = schema >= 3
    items = placements.get("items")
    if not isinstance(items, list) or (not items and not strict):
        raise ValueError("icon_placements 缺少有效 items 数组")

    original_tracks = draft.get("tracks", [])
    tracks, materials, preexisting_dangling = _prune_managed_tracks(draft)
    removed_managed_tracks = len(tracks) != len(original_tracks)
    duration = _draft_duration_s(draft, strict=strict, required=strict and bool(items)) if items or strict else None
    min_gap, max_count = Decimal(0), None
    avoid = []
    if strict:
        pacing = placements.get("pacing_summary", {})
        if not isinstance(pacing, dict):
            raise ValueError("pacing_summary 必须是对象")
        min_gap = _seconds(pacing.get("min_gap_s", DEFAULT_MIN_GAP_S), "min_gap_s")
        if min_gap < 0:
            raise ValueError("min_gap_s 必须大于等于 0")
        tail_guard = _seconds(pacing.get("tail_guard_s", DEFAULT_TAIL_GUARD_S), "pacing_summary.tail_guard_s")
        if tail_guard < 0:
            raise ValueError("pacing_summary.tail_guard_s 必须大于等于 0")
        if "avoid_ranges" in placements:
            avoid = [
                (start, end, "空镜/全屏避让")
                for start, end, _ in _timed_ranges(placements["avoid_ranges"], "全屏避让")
            ]
        if "duration_s" in pacing:
            declared = _seconds(pacing["duration_s"], "pacing_summary.duration_s")
            if declared < 0:
                raise ValueError("pacing_summary.duration_s 必须大于等于 0")
            duration = min(declared, duration) if duration is not None else declared

    draft_visual_ranges = []
    if not allow_draft_track_overlap:
        wanted = ("纯文字排版", "ai空镜", "空镜", "医生人名条", "人名条")
        excluded = ("主口播", "口播", "字幕", "音效", "章节进度条")
        for track in tracks:
            name = " / ".join(str(track.get(key, "")) for key in ("name", "id"))
            folded = name.casefold()
            compact = re.sub(r"\s+", "", folded)
            if (track.get("hunyuan_icon_managed") is True
                    or str(track.get("type", "")).casefold() in {"audio", "sound", "text"}
                    or any(token in compact for token in excluded)
                    or not any(re.sub(r"\s+", "", token) in compact for token in wanted)):
                continue
            track_name = str(track.get("name") or track.get("id") or "未命名视觉占位轨")
            for segment in track.get("segments", []):
                timerange = segment.get("target_timerange", {})
                if not isinstance(timerange, dict):
                    continue
                start, length = timerange.get("start"), timerange.get("duration")
                if type(start) is int and type(length) is int and start >= 0 and length > 0:
                    draft_visual_ranges.append((start, start + length, track_name))

    if strict:
        if duration is not None:
            windows_us = _compute_free_windows_us(
                _to_us(duration), avoid + draft_visual_ranges, tail_guard_us=_to_us(tail_guard),
            )
            _, max_count = compute_density_bounds(_usable_seconds(windows_us), _max_fittable(windows_us, _to_us(min_gap)))
        if "max_recommended" in pacing:
            reported_max = _int_value(pacing["max_recommended"], "pacing_summary.max_recommended")
            if reported_max < 0:
                raise ValueError("pacing_summary.max_recommended 必须大于等于 0")
            if max_count is not None and reported_max > max_count:
                raise ValueError(f"pacing_summary.max_recommended {reported_max} 超过推荐上限 {max_count}")
            max_count = reported_max

    valid = validate_placements(items, duration_s=duration, min_gap_s=min_gap, max_count=max_count, strict=strict)
    cues = draft_captions(draft) if strict and valid else []
    prepared = []
    for placement in valid:
        item = placement.item
        check_avoid_ranges(placement, avoid)
        for start, end, track_name in draft_visual_ranges:
            if placement.start_us < end and start < placement.end_us:
                raise ValueError(
                    f"{item.get('concept_id')} 与草稿视觉占位轨「{track_name}」"
                    f" {_format_us(start)}–{_format_us(end)}s 重叠"
                )
        if strict and (cues or placements.get("caption_basis") == "draft"
                       or (item.get("keyword") and placements.get("caption_basis") != "srt")):
            check_caption(placement, cues)
        corner = item.get("corner", DEFAULT_CORNER)
        if not isinstance(corner, str) or corner not in SAFE_CORNERS:
            raise ValueError(f"无效角位 {corner}（可选：{sorted(SAFE_CORNERS)}）")
        scale = item.get("scale", DEFAULT_SCALE)
        if not strict and isinstance(scale, str):
            scale = float(scale)
        scale = _number(scale, "scale")
        check_scale(corner, scale)
        asset = _prepare_asset(item, placements, cache_dir, shared_cache, can_generate, strict=strict)
        prepared.append((placement, corner, scale, asset))

    new_segments = []
    manifest_items = []
    icon_size = int(TOKENS["output_png_size"])
    for placement, corner, scale, asset in prepared:
        item = placement.item
        pos = SAFE_CORNERS[corner]
        tx, ty = px_to_jianying_transform(pos["x_px"], pos["y_px"])
        alpha_png = asset.alpha_path
        mat_id = str(uuid.uuid4()).upper()
        speed_id = str(uuid.uuid4()).upper()
        start_us = placement.start_us
        dur_us = placement.end_us - start_us

        materials.setdefault("videos", []).append({
            "id": mat_id,
            "material_name": alpha_png.name,
            "path": str(alpha_png),
            "type": "photo",
            "width": icon_size,
            "height": icon_size,
            "duration": dur_us,
            "has_audio": False,
        })
        materials.setdefault("speeds", []).append({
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
            "start_s": start_us / US_PER_SECOND,
            "duration_s": dur_us / US_PER_SECOND,
            "corner": corner,
            "scale": scale,
            "transform": {"x": tx, "y": ty},
        })

    if new_segments:
        track = {
            "id": str(uuid.uuid4()).upper(),
            "type": "video",
            "name": TRACK_NAME,
            "attribute": 0,
            "flag": 0,
            "segments": new_segments,
            "hunyuan_icon_managed": True,
            "draft_compose_source": "overlay",
        }
        primary_refs, speed_refs = _segment_refs(track, require_material=True)
        if (primary_refs - _material_ids({"videos": materials["videos"]})
                or speed_refs - _material_ids({"speeds": materials["speeds"]})):
            raise ValueError("新增图标存在悬空素材引用 material_id 或 speed")
        tracks.append(track)

    result = {
        "track_name": TRACK_NAME, "render_index": RENDER_INDEX, "count": len(manifest_items),
        "items": manifest_items, "shared_cache_warnings": [],
        "preexisting_dangling_extra_refs": preexisting_dangling,
    }
    assets = [asset for _, _, _, asset in prepared]
    return result, assets, bool(new_segments or removed_managed_tracks)


@dataclass
class IconLayer:
    """Separate planning from network access and post-publish cache updates."""
    result: dict
    assets: list[IconAsset]
    cache_dir: Path
    auto_generate: bool

    def publish(self, *, endpoint=None, token=None, config=None, workers=1):
        if self.assets:
            http = cache(lambda: load_http_config(endpoint, token, config)) if self.auto_generate else None
            _publish_icon_assets(self.assets, self.cache_dir, http, workers=workers)

    def sync_cache(self):
        if self.assets:
            self.result["shared_cache_warnings"] = _sync_shared_cache(self.assets)


def prepare_icons(draft: dict, path: Path, cache_dir: Path, *, shared_cache=None,
                  auto_generate=False, allow_overlap=False) -> IconLayer:
    placements = read_plan_json(path)
    _check_injection_inputs(placements, cache_dir, shared_cache)
    result, assets, _ = _prepare_icon_injection(
        draft, placements, cache_dir=cache_dir, shared_cache=shared_cache,
        can_generate=auto_generate, allow_draft_track_overlap=allow_overlap,
    )
    return IconLayer(result, assets, cache_dir, auto_generate)


def inject_icon_track(
    draft_content_path: Path,
    placements: dict[str, Any],
    *,
    cache_dir: Path,
    output_path: Path | None = None,
    http_config: tuple[str, str] | None = None,
    shared_cache: Path | None = None,
    get_http_config: Callable[[], tuple[str, str]] | None = None,
    allow_draft_track_overlap: bool = False,
    workers: int = 1,
) -> dict[str, Any]:
    _check_injection_inputs(placements, cache_dir, shared_cache)
    target = output_path or draft_content_path
    _assert_outside_repo(target)
    if http_config is not None:
        get_http_config = lambda: http_config

    raw = draft_content_path.read_bytes()
    if not raw.startswith(b"{"):
        raise ValueError(f"草稿已加密或非 JSON，禁止写入：{draft_content_path}")
    draft = json.loads(raw.decode("utf-8"))

    result, assets, changed = _prepare_icon_injection(
        draft, placements, cache_dir=cache_dir, shared_cache=shared_cache,
        can_generate=get_http_config is not None, allow_draft_track_overlap=allow_draft_track_overlap,
    )
    if changed or target != draft_content_path:
        rendered = json.dumps(draft, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        _publish_icon_assets(assets, cache_dir, get_http_config, workers=workers)
        _publish_file(target, lambda staged: staged.write_text(rendered, encoding="utf-8", newline="\n"))
        result["shared_cache_warnings"] = _sync_shared_cache(assets)
    return result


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
        parser.add_argument("--workers", type=int, default=1, help="并发生成/去背工作线程数（默认 1，生产推荐 4-6）")
        parsed = parser.parse_args(args_list[1:])
        if parsed.out_manifest:
            _assert_outside_repo(parsed.out_manifest)
        @cache
        def get_generate_config() -> tuple[str, str]:
            return load_http_config(parsed.endpoint, parsed.token, parsed.config)

        plan = read_plan_json(parsed.plan_json)
        res = generate_icons_via_http(plan, cache_dir=parsed.cache_dir, get_http_config=get_generate_config, workers=parsed.workers)
        if parsed.out_manifest:
            parsed.out_manifest.parent.mkdir(parents=True, exist_ok=True)
            rendered = json.dumps(res, ensure_ascii=False, indent=2)
            _publish_file(parsed.out_manifest, lambda staged: staged.write_text(rendered, encoding="utf-8", newline="\n"))
        print(f"ICON_HTTP_GENERATED: {res['count']} icons -> {parsed.cache_dir}")
        return 0

    parser = argparse.ArgumentParser(description="形态2：下载去背混元图标并幂等注入剪映独立「图标叠加」轨")
    parser.add_argument("placements_json", type=Path, help="图标落点计划 JSON")
    parser.add_argument("--cache-dir", type=Path, required=True, help="外部当期图标缓存目录（严禁指向仓库内）")
    parser.add_argument("--shared-cache", type=Path, help="可选：外部跨期缓存目录，按 concept_id 和视觉指纹复用去背图标")
    parser.add_argument("--draft", type=Path, required=True, help="目标明文 draft_content.json")
    parser.add_argument("--auto-generate", action="store_true", help="若落点项仅含 prompt 无 source，则自动调 CloudBase HTTP 生图")
    parser.add_argument("--endpoint", default=None, help="可选：CloudBase HTTP 触发 URL")
    parser.add_argument("--token", default=None, help="可选：X-Icon-Token 口令")
    parser.add_argument("--config", type=Path, default=None, help="可选：非仓库本机配置文件路径")
    parser.add_argument("--allow-draft-track-overlap", action="store_true", help="调试：允许图标与草稿内视觉占位轨重叠")
    parser.add_argument("--workers", type=int, default=1, help="并发生成/去背工作线程数（默认 1，生产推荐 4-6）")
    args = parser.parse_args(args_list)

    @cache
    def get_http_config() -> tuple[str, str]:
        return load_http_config(args.endpoint, args.token, args.config)

    placements = read_plan_json(args.placements_json)
    res = inject_icon_track(
        args.draft, placements, cache_dir=args.cache_dir, shared_cache=args.shared_cache,
        get_http_config=get_http_config if args.auto_generate else None,
        allow_draft_track_overlap=args.allow_draft_track_overlap,
        workers=args.workers,
    )
    print(f"ICON_TRACK_INJECTED: {res['count']} icons -> {args.draft} (track={res['track_name']}, render_index={res['render_index']})")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        sys.exit(f"ICON_TRACK_ERROR: {exc}")
