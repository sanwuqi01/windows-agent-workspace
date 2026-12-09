"""Apply Step 6 to one plaintext Jianying draft and publish a new verified directory."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from decimal import Decimal
from functools import cache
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
    from . import draft_compose as drafts
else:
    import draft_compose as drafts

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


def _add_overlay(draft: dict, clips: Path, duration_us: int, layer: int, track: str) -> None:
    entries = drafts._load_overlay_entries(clips)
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
    empty_shots: Path,
    chapter_bar: Path,
    kinetic_clips: Path,
    namebar_manifest: Path | None = None,
    icon_placements: Path | None = None,
    icon_cache_dir: Path | None = None,
    icon_shared_cache: Path | None = None,
    icon_auto_generate: bool = False,
    icon_workers: int = 4,
    kinetic_manifest: Path | None = None,
    sfx_root: str | None = None,
    pack: bool = False,
) -> dict:
    """Run the existing track builders in layer order against one in-memory draft."""
    drafts.assert_jianying_closed()
    src = draft.resolve()
    out = out_dir.resolve()
    _assert_writable_location(out, src.parent)
    if out_dir.is_symlink() or out.exists():
        raise ValueError("输出目录必须是新的独立目录")
    if icon_placements is not None and icon_cache_dir is None:
        raise ValueError("--icon-placements 需要 --icon-cache-dir")
    if icon_workers < 1:
        raise ValueError("--icon-workers 必须大于等于 1")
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

    target = out / "draft_content.json"
    result = {"ok": True, "path": str(out), "duration_us": duration_us}
    with _step_modules() as namespace:
        _add_overlay(data, empty_shots, duration_us, 10000, "AI空镜")
        _add_overlay(data, chapter_bar, duration_us, 11000, "章节进度条")
        if namebar_manifest is not None:
            namebar = import_module(f"{namespace}.namebar.namebar_track")
            namebar.assert_input_file(namebar_manifest)
            manifest = json.loads(namebar_manifest.read_text(encoding="utf-8"), parse_float=Decimal)
            placements = namebar._placements(manifest, namebar_manifest.parent)
            result["namebar"], _ = namebar._inject_namebar_data(data, placements, target)

        assets = []
        if icon_placements is not None:
            icons = import_module(f"{namespace}.hunyuan-icon-gen.icon_track")
            placements = icons.read_plan_json(icon_placements)
            icons._check_injection_inputs(placements, icon_cache_dir, icon_shared_cache)
            result["icons"], assets, _ = icons._prepare_icon_injection(
                data, placements, cache_dir=icon_cache_dir,
                shared_cache=icon_shared_cache, can_generate=icon_auto_generate,
            )

        _add_overlay(data, kinetic_clips, duration_us, 12000, "纯文字排版")
        if kinetic_manifest is not None:
            sfx = import_module(f"{namespace}.kinetic-sfx.attach_sfx")
            manifest = json.loads(kinetic_manifest.read_text(encoding="utf-8-sig"))
            plan = sfx.build_sfx_plan(manifest, sfx_root=sfx_root, check_files=True)
            sfx._inject_sfx_data(data, plan)
            result["sfx_count"] = plan["count"]

        result["repair_stats"] = drafts._repair_editable(data)
        result.update(drafts._clean_subtitles(data))
        if assets:
            icons._publish_icon_assets(
                assets, icon_cache_dir, cache(icons.load_http_config) if icon_auto_generate else None,
                workers=icon_workers,
            )

        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".pipeline-compose-", dir=out.parent) as staging:
            staged = Path(staging) / "draft"
            if pack:
                _require_valid(drafts._verify_draft_data(data, b"{}", src.parent), "合轨草稿")
                rows, categories = drafts._pack_media(data, src.parent)
                result.update(drafts._stage_packed_draft(data, src.parent, staged, out, rows, categories))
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
            if out.exists() or out.is_symlink():
                raise ValueError("输出目录已存在")
            staged.rename(out)

        if assets:
            result["icons"]["shared_cache_warnings"] = icons._sync_shared_cache(assets)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--draft", type=Path, required=True, help="源明文 draft_content.json")
    parser.add_argument("--out-dir", type=Path, required=True, help="全新的输出目录")
    parser.add_argument("--empty-shots", type=Path, required=True, help="AI 空镜 clips.json")
    parser.add_argument("--chapter-bar", type=Path, required=True, help="章节进度条 clips.json")
    parser.add_argument("--kinetic-clips", type=Path, required=True, help="纯文字排版 clips.json")
    parser.add_argument("--namebar-manifest", type=Path, help="人名条注入清单")
    parser.add_argument("--icon-placements", type=Path, help="混元图标落点 JSON")
    parser.add_argument("--icon-cache-dir", type=Path, help="外部当期图标缓存目录")
    parser.add_argument("--icon-shared-cache", type=Path, help="外部跨期图标缓存目录")
    parser.add_argument("--icon-auto-generate", action="store_true", help="缓存缺失时允许 CloudBase 生图")
    parser.add_argument("--icon-workers", type=int, default=4, help="图标生成或去背并发数")
    parser.add_argument("--kinetic-manifest", type=Path, help="提供时从 sfx_events 生成并注入音轨")
    parser.add_argument("--sfx-root", help="自定义音效库根目录")
    parser.add_argument("--pack", action="store_true", help="将引用的媒体复制到 Resources")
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
