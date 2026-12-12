"""Apply Step 6 to one plaintext Jianying draft and publish a new verified directory."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from importlib import import_module
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import ModuleType
import uuid

if __package__:
    from . import draft_compose as drafts, themes, timeline
else:
    import draft_compose as drafts, themes, timeline

ROOT = Path(__file__).resolve().parents[1]
READ_ONLY_ROOTS = (
    ROOT / "广济-医生IP-原素材",
    ROOT / "广济医疗-医生IP-原素材",
    *((Path("E:/广济医疗-医生IP-原素材"), Path("E:/广济工作台")) if os.name == "nt" else ()),
)


@contextmanager
def _step_modules():
    # Scope the sibling packages to this run. Legacy CLI imports keep their own
    # top-level names, and neither those names nor sys.path are changed here.
    name = f"_pipeline_compose_{uuid.uuid4().hex}"
    package = ModuleType(name)
    package.__path__ = [str(ROOT)]
    sys.modules[name] = package
    try:
        yield name
    finally:
        for key in tuple(sys.modules):
            if key == name or key.startswith(name + "."):
                del sys.modules[key]


def _assert_writable_location(path: Path, source_dir: Path) -> None:
    resolved = path.resolve()
    if resolved.is_relative_to(source_dir):
        raise ValueError(f"输出不能位于源草稿目录内：{path}")
    if any(resolved.is_relative_to(root.resolve()) for root in READ_ONLY_ROOTS):
        raise ValueError(f"输出不能位于只读素材或备份目录内：{path}")


def _load_overlay_entries(
    clips: Path,
    *,
    allow_kinetic_manifest: bool = False,
) -> list[tuple[Path, int, int, str]]:
    resolved = clips.resolve()
    raw = json.loads(resolved.read_text(encoding="utf-8-sig"))
    if isinstance(raw, dict):
        if not allow_kinetic_manifest or not isinstance(raw.get("clips"), list):
            raise ValueError(
                "clips 必须是数组"
                + ("或包含 clips[] 的 kinetic_manifest 对象" if allow_kinetic_manifest else "")
            )
        items = raw["clips"]
        manifest_mode = True
    elif isinstance(raw, list):
        items = raw
        manifest_mode = False
    else:
        raise ValueError(
            "clips 必须是数组"
            + ("或包含 clips[] 的 kinetic_manifest 对象" if allow_kinetic_manifest else "")
        )

    if not items:
        return []
    if not manifest_mode:
        return drafts._load_overlay_entries(resolved)

    blend_mode = raw.get("blend_mode")
    if blend_mode is not None and blend_mode != "normal":
        raise ValueError(
            f"kinetic_manifest.json 的 blend_mode={blend_mode!r} 暂不支持直接合轨（仅支持 'normal' 透明通道输出）"
        )

    entries: list[tuple[Path, int, int, str]] = []
    for clip in items:
        if not isinstance(clip, dict):
            raise ValueError("每条 clip 必须是对象")
        media = Path(clip["path"]).expanduser()
        media = (media if media.is_absolute() else resolved.parent / media).resolve()
        start_val = clip["start_s"] if "start_s" in clip else clip["start_sec"]
        duration_val = clip["duration_s"] if "duration_s" in clip else clip["duration_sec"]
        start = round(float(start_val) * 1_000_000)
        duration = round(float(duration_val) * 1_000_000)
        if not media.is_file() or start < 0 or duration <= 0:
            raise ValueError(f"clip 路径或时间无效：{clip}")
        label = str(clip.get("label") or clip.get("id") or media.stem)
        entries.append((media, start, duration, label))
    entries.sort(key=lambda entry: entry[1])
    for previous, following in zip(entries, entries[1:]):
        if following[1] < previous[1] + previous[2]:
            raise ValueError("空镜片段重叠")
    return entries


def _add_overlay(
    draft: dict,
    clips: Path | None,
    duration_us: int,
    layer: int,
    track: str,
    *,
    allow_kinetic_manifest: bool = False,
) -> None:
    if clips is None:
        return
    entries = _load_overlay_entries(clips, allow_kinetic_manifest=allow_kinetic_manifest)
    if not entries:
        return
    if any(start + length > duration_us for _, start, length, _ in entries):
        raise ValueError(f"{track}超过主轨总时长")
    drafts._append_overlay_track(draft, entries, track_name=track, render_index=layer)


def _require_valid(result: dict, label: str) -> None:
    if not result["ok"]:
        raise ValueError(f"{label}校验失败：" + "、".join(result["problems"]))


def compose_pipeline(
    draft: Path,
    out_dir: Path,
    *,
    empty_shots: Path | None = None,
    chapter_bar: Path | None = None,
    kinetic_clips: Path | None = None,
    namebar_manifest: Path | None = None,
    namebar_avoid_out: Path | None = None,
    icon_placements: Path | None = None,
    icon_cache_dir: Path | None = None,
    icon_shared_cache: Path | None = None,
    icon_auto_generate: bool = False,
    icon_endpoint: str | None = None,
    icon_token: str | None = None,
    icon_config: Path | None = None,
    allow_draft_track_overlap: bool = False,
    icon_workers: int = 4,
    kinetic_manifest: Path | None = None,
    sfx_root: str | None = None,
    sfx_plan: Path | None = None,
    theme_config: Path | None = None,
    subtitle_font: str | None = drafts._DEFAULT_SUBTITLE_FONT_PATH,
    subtitle_style: bool = True,
    pack: bool = False,
    copy_workers: int = 4,
    skip_process_check: bool = False,
) -> dict:
    """Run the existing track builders in layer order against one in-memory draft."""
    if not skip_process_check:
        drafts.assert_jianying_closed()
    src = draft.resolve()
    out = out_dir.resolve()
    _assert_writable_location(out, src.parent)
    if out_dir.is_symlink() or out.exists():
        raise ValueError("输出目录必须是新的独立目录")
    if namebar_avoid_out is not None:
        if namebar_manifest is None:
            raise ValueError("--namebar-avoid-out 需要 --namebar-manifest")
        if namebar_avoid_out.suffix.lower() != ".json":
            raise ValueError(f"--namebar-avoid-out 扩展名必须是 .json：{namebar_avoid_out}")
        _assert_writable_location(namebar_avoid_out, src.parent)
        avoid_resolved = namebar_avoid_out.resolve()
        if avoid_resolved.is_dir():
            raise ValueError(f"--namebar-avoid-out 不能是目录：{namebar_avoid_out}")
        if avoid_resolved.is_relative_to(out):
            raise ValueError("--namebar-avoid-out 不能位于新输出目录内")
        input_paths = (
            src, empty_shots, chapter_bar, kinetic_clips,
            namebar_manifest, icon_placements, icon_config, kinetic_manifest, sfx_plan, theme_config,
        )
        for input_path in input_paths:
            if input_path is not None and avoid_resolved == input_path.resolve():
                raise ValueError(f"--namebar-avoid-out 不能与输入文件路径冲突：{namebar_avoid_out}")
    if icon_placements is not None and icon_cache_dir is None:
        raise ValueError("--icon-placements 需要 --icon-cache-dir")
    if icon_workers < 1:
        raise ValueError("--icon-workers 必须大于等于 1")
    if copy_workers < 1:
        raise ValueError("--copy-workers 必须大于等于 1")
    for cache_dir in (icon_cache_dir, icon_shared_cache):
        if cache_dir is not None:
            _assert_writable_location(cache_dir, src.parent)
            if cache_dir.resolve().is_relative_to(out):
                raise ValueError("图标缓存不能位于新输出目录内")

    raw = src.read_bytes()
    if not raw.startswith(b"{"):
        raise ValueError(f"草稿首字节须为 {{，已加密或非明文 JSON：{src}")
    data = drafts.parse_draft(raw, src)
    original = drafts._verify_draft_data(data, raw, src.parent)
    _require_valid(original, "源草稿")
    duration_us = original["duration_us"]
    drafts._rebase_external_relative_media(data, src.parent)

    if sfx_plan and (kinetic_manifest or sfx_root):
        raise ValueError("已有音效计划不能再指定自动生成参数")
    theme = themes.validate_resolved(json.loads(theme_config.read_text(encoding="utf-8-sig"))) if theme_config else None
    target = out / "draft_content.json"
    result = {"ok": True, "path": str(out), "duration_us": duration_us}
    namebar_ranges: dict | None = None
    with _step_modules() as namespace:
        _add_overlay(data, empty_shots, duration_us, 10000, "AI空镜")
        _add_overlay(data, chapter_bar, duration_us, 11000, "章节进度条")
        if namebar_manifest is not None:
            namebar = import_module(f"{namespace}.namebar.namebar_track")
            result["namebar"], namebar_ranges = namebar.apply_namebar(data, namebar_manifest, target)

        icon_layer = None
        if icon_placements is not None:
            icons = import_module(f"{namespace}.hunyuan-icon-gen.icon_track")
            icon_layer = icons.prepare_icons(
                data, icon_placements, icon_cache_dir, shared_cache=icon_shared_cache,
                auto_generate=icon_auto_generate, allow_overlap=allow_draft_track_overlap,
            )
            result["icons"] = icon_layer.result

        _add_overlay(data, kinetic_clips, duration_us, 12000, "纯文字排版", allow_kinetic_manifest=True)
        if sfx_plan is not None:
            sfx = import_module(f"{namespace}.kinetic-sfx.attach_sfx")
            result["sfx_count"] = sfx.apply_sfx_plan(data, sfx_plan)
        if kinetic_manifest is not None:
            sfx = import_module(f"{namespace}.kinetic-sfx.attach_sfx")
            result["sfx_count"] = sfx.apply_sfx(data, kinetic_manifest, sfx_root)

        result["repair_stats"] = drafts._repair_editable(data)
        font_path = (subtitle_font or None) if subtitle_style else None
        colors = theme["styles"]["subtitle"] if theme and subtitle_style else None
        result.update(drafts._clean_subtitles(data, font_path=font_path, apply_shadow=subtitle_style, colors=colors))
        report = timeline.analyze(data, duration_us=duration_us, theme=theme,
                                  kinetic_manifest=kinetic_manifest or kinetic_clips,
                                  namebar_metadata=namebar_manifest, icon_metadata=icon_placements,
                                  allow_draft_track_overlap=allow_draft_track_overlap)
        result["timeline"] = report
        if not report["ok"]:
            raise ValueError("时间轴冲突 " + str([x for x in report["issues"] if x["severity"] == "block"][:5]))
        if icon_layer:
            icon_layer.publish(endpoint=icon_endpoint, token=icon_token, config=icon_config, workers=icon_workers)

        out.parent.mkdir(parents=True, exist_ok=True)
        avoid_resolved = namebar_avoid_out.resolve() if namebar_avoid_out is not None else None
        if avoid_resolved is not None and namebar_ranges is not None:
            if avoid_resolved.is_dir():
                raise ValueError(f"--namebar-avoid-out 不能是目录：{namebar_avoid_out}")
            avoid_resolved.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".pipeline-compose-", dir=out.parent) as staging:
            staged = Path(staging) / "draft"
            if pack:
                _require_valid(drafts._verify_draft_data(data, b"{}", src.parent), "合轨草稿")
                rows, categories = drafts._pack_media(data, src.parent)
                result.update(drafts._stage_packed_draft(
                    data, src.parent, staged, out, rows, categories, copy_workers=copy_workers,
                ))
            else:
                def ignore_draft_json(directory, names):
                    if Path(directory) == src.parent:
                        return {src.name, target.name, "draft_info.json"}.intersection(names)
                    return set()

                shutil.copytree(src.parent, staged, ignore=ignore_draft_json)
                encoded = drafts._draft_bytes(data)
                verified = drafts._verify_draft_data(data, encoded, staged)
                _require_valid(verified, "输出草稿")
                (staged / target.name).write_bytes(encoded)
                (staged / "draft_info.json").write_bytes(encoded)
                result["sha256"] = verified["sha256"]
            (staged / "workbench_timeline.json").write_text(
                json.dumps(report, ensure_ascii=False, allow_nan=False), encoding="utf-8")
            if avoid_resolved is not None and namebar_ranges is not None:
                avoid_bytes = (
                    json.dumps(namebar_ranges, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
                ).encode("utf-8")
                with tempfile.TemporaryDirectory(prefix=".pipeline-avoid-", dir=avoid_resolved.parent) as avoid_stage:
                    staged_avoid = Path(avoid_stage) / avoid_resolved.name
                    staged_avoid.write_bytes(avoid_bytes)
                    if avoid_resolved.is_dir():
                        raise ValueError(f"--namebar-avoid-out 不能是目录：{namebar_avoid_out}")
                    if out.exists() or out.is_symlink():
                        raise ValueError("输出目录已存在")
                    staged.rename(out)
                    os.replace(staged_avoid, avoid_resolved)
                    result["namebar_avoid_out"] = str(avoid_resolved)
            else:
                if out.exists() or out.is_symlink():
                    raise ValueError("输出目录已存在")
                staged.rename(out)

        if icon_layer:
            icon_layer.sync_cache()
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--draft", type=Path, required=True, help="源明文 draft_content.json")
    parser.add_argument("--out-dir", type=Path, required=True, help="全新的输出目录")
    parser.add_argument("--empty-shots", type=Path, help="可选：AI 空镜 clips.json（省略或空数组时跳过）")
    parser.add_argument("--chapter-bar", type=Path, help="可选：章节进度条 clips.json（省略或空数组时跳过）")
    parser.add_argument(
        "--kinetic-clips",
        type=Path,
        help="可选：纯文字排版 clips.json 或 kinetic_manifest.json（省略或空数组时跳过）",
    )
    parser.add_argument("--namebar-manifest", type=Path, help="人名条注入清单")
    parser.add_argument("--namebar-avoid-out", type=Path, help="可选：导出人名条避让区间 JSON（供图标规划使用）")
    parser.add_argument("--icon-placements", type=Path, help="混元图标落点 JSON")
    parser.add_argument("--icon-cache-dir", type=Path, help="外部当期图标缓存目录")
    parser.add_argument("--icon-shared-cache", type=Path, help="外部跨期图标缓存目录")
    parser.add_argument("--icon-auto-generate", action="store_true", help="缓存缺失时允许 CloudBase 生图")
    parser.add_argument("--icon-endpoint", default=None, help="可选：CloudBase HTTP 触发 URL")
    parser.add_argument("--icon-token", default=None, help="可选：X-Icon-Token 口令")
    parser.add_argument("--icon-config", type=Path, default=None, help="可选：非仓库本机图标配置文件路径")
    parser.add_argument("--allow-draft-track-overlap", action="store_true", help="调试：允许图标与草稿内视觉占位轨重叠")
    parser.add_argument("--icon-workers", type=int, default=4, help="图标生成或去背并发数")
    parser.add_argument("--kinetic-manifest", type=Path, help="提供时从 sfx_events 生成并注入音轨")
    parser.add_argument("--sfx-plan", type=Path)
    parser.add_argument("--theme-config", type=Path)
    parser.add_argument("--sfx-root", help="自定义音效库根目录")
    parser.add_argument(
        "--subtitle-font",
        default=drafts._DEFAULT_SUBTITLE_FONT_PATH,
        help="统一字幕字体路径（默认思源宋体 Bold；传空串可跳过）",
    )
    parser.add_argument(
        "--subtitle-style",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="统一字幕字体与标准投影（默认开启）",
    )
    parser.add_argument("--pack", action="store_true", help="将引用的媒体复制到 Resources")
    parser.add_argument("--copy-workers", type=int, default=4, help="打包复制素材并发数（至少为 1，默认 4）")
    parser.add_argument("--skip-process-check", action="store_true", help="跳过剪映进程检测")
    args = parser.parse_args(argv)
    try:
        result = compose_pipeline(**vars(args))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f"PIPELINE_COMPOSE_ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
