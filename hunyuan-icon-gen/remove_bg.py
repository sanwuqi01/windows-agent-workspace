"""Convert black-background (or white-background) Hunyuan generated icons into crisp RGBA transparent PNGs.

Uses ffmpeg colorkey + soft alpha edge feathering (zero heavy ML dependencies, works identically on Mac & Win 11).

Usage:
  python remove_bg.py <input_image> <output_transparent.png> [--bg black|white] [--size 512]
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

from plan_icons import assert_external_path


def find_ffmpeg() -> str:
    for candidate in (
        os.environ.get("FFMPEG_BIN"),
        r"C:\Users\Administrator\ffmpeg-dl\bin\ffmpeg.exe" if os.name == "nt" else None,
        shutil.which("ffmpeg"),
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return "ffmpeg"


def key_icon_to_transparent_png(
    input_path: Path,
    output_path: Path,
    *,
    bg: str = "black",
    size: int = 512,
    similarity: float = 0.12,
    blend: float = 0.08,
) -> Path:
    if not input_path.is_file():
        raise FileNotFoundError(f"输入图片不存在：{input_path}")
    if bg not in ("black", "white"):
        raise ValueError("bg 仅支持 black 或 white")
    assert_external_path(output_path, "禁止将生成的透明图标写入代码仓库目录")
    key_hex = "0x000000" if bg == "black" else "0xFFFFFF"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    vf = (
        f"format=rgba,"
        f"colorkey={key_hex}:{similarity:.2f}:{blend:.2f},"
        f"scale={size}:{size}:flags=lanczos"
    )
    cmd = [
        find_ffmpeg(), "-y",
        "-i", str(input_path),
        "-vf", vf,
        "-frames:v", "1",
        str(output_path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return output_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="将混元生图纯黑/纯白底图标转为 512x512 RGBA 透明 PNG")
    parser.add_argument("input_image", type=Path)
    parser.add_argument("output_png", type=Path)
    parser.add_argument("--bg", choices=("black", "white"), default="black")
    parser.add_argument("--size", type=int, default=512)
    args = parser.parse_args(argv)
    out = key_icon_to_transparent_png(args.input_image, args.output_png, bg=args.bg, size=args.size)
    print(f"ICON_ALPHA_OK: {out}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"ICON_ALPHA_ERROR: {exc}")
