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
import stat
import struct
import subprocess
import sys
from typing import Callable
import zlib

if __package__:
    from .plan_icons import assert_external_path, publish_external_file
else:
    from plan_icons import assert_external_path, publish_external_file

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_BIT_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
ADAM7_PASSES = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
                (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def _assert_no_symlink_path(path: Path) -> None:
    # Inspect lexical path components before resolving them. These aliases are installed by macOS.
    aliases = {Path("/var"), Path("/tmp"), Path("/etc")} if sys.platform == "darwin" else set()
    absolute = path.absolute()
    for part in (*reversed(absolute.parents), absolute):
        if part in aliases:
            continue
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        reparse_point = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        if stat.S_ISLNK(info.st_mode) or reparse_point:
            raise ValueError(f"图标路径禁止使用符号链接：{part}")
        if part != absolute and not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"图标路径的父路径必须是目录：{part}")


def _validate_png(
    path: Path, invalid: Callable[[str], ValueError], expected_size: tuple[int, int] | None = None,
) -> None:
    if not path.is_file():
        raise invalid("必须是普通文件")
    data = path.read_bytes()
    if not data.startswith(PNG_SIGNATURE):
        raise invalid("文件签名错误")

    offset = 8
    compressed = bytearray()
    seen_idat = idat_ended = seen_palette = False
    while offset < len(data):
        if len(data) - offset < 12:
            raise invalid("chunk 截断")
        length, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + length
        if length > 0x7fffffff or end + 4 > len(data):
            raise invalid("chunk 长度无效或截断")
        payload = memoryview(data)[offset + 8:end]
        expected_crc, = struct.unpack_from(">I", data, end)
        if zlib.crc32(payload, zlib.crc32(kind)) != expected_crc:
            raise invalid(f"{kind!r} CRC32 不符")
        if not kind.isalpha() or not kind[2:3].isupper():
            raise invalid(f"无效 chunk 类型 {kind!r}")

        if offset == 8:
            if kind != b"IHDR" or length != 13:
                raise invalid("缺少有效的首个 IHDR")
            width, height, depth, color, compression, filter_method, interlace = struct.unpack(">IIBBBBB", payload)
            if (not 0 < width <= 0x7fffffff or not 0 < height <= 0x7fffffff
                    or depth not in PNG_BIT_DEPTHS.get(color, ())
                    or compression or filter_method or interlace not in (0, 1)):
                raise invalid("IHDR 参数无效")
            if expected_size is not None and ((width, height) != expected_size or (depth, color) != (8, 6)):
                raise invalid(f"需要 {expected_size[0]}×{expected_size[1]} 8-bit RGBA")
        elif kind == b"IDAT":
            if idat_ended or (color == 3 and not seen_palette):
                raise invalid("IDAT 不连续或索引色缺少 PLTE")
            compressed.extend(payload)
            seen_idat = True
        elif kind == b"IEND":
            if length or not seen_idat or end + 4 != len(data):
                raise invalid("IEND 无效、缺少 IDAT 或含尾随数据")
            break
        elif kind == b"PLTE":
            if (seen_idat or seen_palette or color in (0, 4) or not 0 < length <= 768 or length % 3
                    or (color == 3 and length // 3 > 1 << depth)):
                raise invalid("PLTE 无效")
            seen_palette = True
        else:
            if kind[:1].isupper() or (kind == b"tRNS" and color in (4, 6)):
                raise invalid(f"不适用的 chunk {kind!r}")
            idat_ended = seen_idat
        offset = end + 4
    else:
        raise invalid("缺少 IEND")

    bits_per_pixel = PNG_CHANNELS[color] * depth
    passes = ADAM7_PASSES if interlace else ((0, 0, 1, 1),)
    scan_layout = []
    for x, y, dx, dy in passes:
        columns = len(range(x, width, dx))
        rows = len(range(y, height, dy))
        if columns and rows:
            scan_layout.append((1 + (columns * bits_per_pixel + 7) // 8, rows))

    expected_length = sum(stride * rows for stride, rows in scan_layout)
    decoder = zlib.decompressobj()
    try:
        scanlines = decoder.decompress(compressed, min(expected_length + 1, sys.maxsize))
    except zlib.error as exc:
        raise invalid(f"IDAT 解压失败：{exc}") from exc
    if (not decoder.eof or decoder.unused_data or decoder.unconsumed_tail
            or len(scanlines) != expected_length):
        raise invalid("IDAT 数据截断、含尾随数据或扫描线长度不符")
    offset = 0
    for stride, rows in scan_layout:
        end = offset + stride * rows
        if any(scanlines[index] > 4 for index in range(offset, end, stride)):
            raise invalid("扫描线滤波类型无效")
        offset = end


def validate_rgba_png(path: Path, expected_size: tuple[int, int] = (512, 512)) -> None:
    """Validate a regular RGBA PNG through its last scanline, including Adam7."""
    _assert_no_symlink_path(path)
    _validate_png(path, lambda reason: ValueError(f"无效 RGBA PNG：{path}（{reason}）"), expected_size)


from functools import lru_cache


@lru_cache(maxsize=8)
def _find_ffmpeg_cached(env_bin: str | None, env_path: str | None) -> str:
    for candidate in (
        env_bin,
        r"C:\Users\Administrator\ffmpeg-dl\bin\ffmpeg.exe" if os.name == "nt" else None,
        shutil.which("ffmpeg"),
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return "ffmpeg"


def find_ffmpeg() -> str:
    return _find_ffmpeg_cached(os.environ.get("FFMPEG_BIN"), os.environ.get("PATH"))


def key_icon_to_transparent_png(
    input_path: Path,
    output_path: Path,
    *,
    bg: str = "black",
    size: int = 512,
    similarity: float = 0.12,
    blend: float = 0.08,
) -> Path:
    _assert_no_symlink_path(input_path)
    _assert_no_symlink_path(output_path)
    if not input_path.is_file():
        raise FileNotFoundError(f"输入图片不存在：{input_path}")
    if bg not in ("black", "white"):
        raise ValueError("bg 仅支持 black 或 white")
    if type(size) is not int or size <= 0:
        raise ValueError("size 必须为正整数")
    path_error = "禁止将生成的透明图标写入代码仓库目录"
    assert_external_path(output_path, path_error)
    with input_path.open("rb") as source:
        signature = source.read(len(PNG_SIGNATURE))
    if input_path.suffix.lower() == ".png" or signature == PNG_SIGNATURE:
        _validate_png(input_path, lambda reason: ValueError(f"无效源 PNG：{input_path}（{reason}）"))
    key_hex = "0x000000" if bg == "black" else "0xFFFFFF"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    vf = (
        f"format=rgba,"
        f"colorkey={key_hex}:{similarity:.2f}:{blend:.2f},"
        f"scale={size}:{size}:flags=lanczos"
    )
    def render(staged: Path) -> None:
        subprocess.run([
            find_ffmpeg(), "-y", "-i", str(input_path), "-vf", vf,
            "-frames:v", "1", "-c:v", "png", "-pix_fmt", "rgba", "-f", "image2", str(staged),
        ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        validate_rgba_png(staged, (size, size))

    publish_external_file(output_path, render, path_error=path_error)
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
