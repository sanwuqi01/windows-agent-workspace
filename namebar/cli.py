"""检查、渲染和铺轨广济医生人名条。"""
from __future__ import annotations

import argparse
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys

from PIL import Image

from namebar import (
    DEFAULT_PRESET, load_styles, prepare_layout, render_image, resolve_font,
    select_style, validate_spec, write_preview, write_render,
)
from namebar_track import inject_namebar_track
from paths import assert_external_path, same_path


def _path(value: str) -> Path:
    return Path(value).expanduser()


def _spec_value(args) -> dict:
    fields = {key: getattr(args, key) for key in ("name", "org", "title", "preset", "order")
              if getattr(args, key) is not None}
    if args.spec is None:
        return fields
    if fields:
        raise ValueError("--spec 与 --name / --org / --title / --preset / --order 请择一使用")
    return json.loads(args.spec.read_text(encoding="utf-8"))


def _protect_inputs(output: Path, *inputs: Path | None) -> None:
    assert_external_path(output)
    if any(path is not None and same_path(output, path) for path in inputs):
        raise ValueError(f"输出路径与输入文件冲突：{output}")


def _inject(args) -> dict:
    if args.manifest is not None:
        if any(value is not None for value in (args.png, args.start_s, args.duration_s)):
            raise ValueError("--manifest 与 --png / --start-s / --duration-s 请择一使用")
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"), parse_float=Decimal)
        base = args.manifest.parent
    else:
        if args.png is None or args.start_s is None or args.duration_s is None:
            raise ValueError("请提供 --manifest，或同时提供 --png、--start-s、--duration-s")
        manifest = {"schema_version": 1, "items": [
            {"png": str(args.png), "start_s": args.start_s, "duration_s": args.duration_s},
        ]}
        base = Path.cwd()
    _protect_inputs(args.out or args.draft, args.manifest)
    if args.export_avoid_ranges:
        _protect_inputs(args.export_avoid_ranges, args.manifest)
    return inject_namebar_track(args.draft, manifest, manifest_base=base, output_path=args.out,
                                avoid_path=args.export_avoid_ranges)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list-styles", help=f"列出内置风格（默认 {DEFAULT_PRESET}）")
    for command in ("check", "render", "preview"):
        sub = commands.add_parser(command)
        sub.add_argument("--spec", type=_path, help="医生信息 JSON，或使用下面的文本参数")
        for field in ("name", "org", "title", "preset", "order"):
            sub.add_argument("--" + field)
        sub.add_argument("--style-file", type=_path)
        sub.add_argument("--font-heavy", type=_path)
        sub.add_argument("--font-regular", type=_path)
        if command != "check":
            sub.add_argument("--out", "--output", required=True, type=_path)
            sub.add_argument("--2x", dest="double", action="store_true")
        if command == "render":
            sub.add_argument("--crop", action="store_true")
        if command == "preview":
            sub.add_argument("--bg", required=True, type=_path)
    inject = commands.add_parser("inject")
    inject.add_argument("--draft", required=True, type=_path)
    inject.add_argument("--manifest", type=_path)
    inject.add_argument("--png", type=_path)
    inject.add_argument("--start-s")
    inject.add_argument("--duration-s")
    inject.add_argument("--out", "--output", type=_path, help="留空则原子替换 --draft")
    inject.add_argument("--export-avoid-ranges", type=_path)
    args = parser.parse_args(argv)
    try:
        if args.command == "list-styles":
            result = {"default": DEFAULT_PRESET, "styles": [
                {key: style[key] for key in ("id", "label", "layout")} for style in load_styles().values()
            ]}
        elif args.command == "inject":
            result = _inject(args)
        else:
            spec = validate_spec(_spec_value(args))
            style = select_style(spec.preset, args.style_file)
            heavy = resolve_font("heavy", args.font_heavy)
            regular = resolve_font("regular", args.font_regular)
            result = {"preset": style["id"], "order": spec.order}
            if args.command == "check":
                name, details = prepare_layout(spec, style, heavy, regular)
                result.update(name_size=name.size, details_size=details.size,
                              font_heavy=str(heavy), font_regular=str(regular))
            else:
                _protect_inputs(args.out, args.spec, args.style_file, heavy, regular, getattr(args, "bg", None))
                image = render_image(spec, style, heavy, regular, scale=2 if args.double else 1)
                if args.command == "render":
                    write_render(image, args.out, crop=args.crop)
                else:
                    write_preview(image, args.bg, args.out)
                result["out"] = str(args.out)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, OverflowError, RuntimeError, Image.DecompressionBombError,
            subprocess.SubprocessError) as exc:
        print(f"NAMEBAR_ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
