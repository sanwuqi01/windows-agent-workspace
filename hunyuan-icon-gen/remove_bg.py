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
import struct
import subprocess
import sys
import zlib

from plan_icons import assert_external_path, publish_external_file


def validate_rgba_png(path: Path, expected_size: tuple[int, int] = (512, 512)) -> None:
    """Validate a regular, non-interlaced RGBA PNG through its last scanline."""
    def invalid(reason: str) -> ValueError:
        return ValueError(f"无效 RGBA PNG：{path}（{reason}）")

    if path.is_symlink() or not path.is_file():
        raise invalid("必须是普通文件且不能是符号链接")
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise invalid("文件签名错误")

    offset = 8
    compressed = bytearray()
    seen_idat = idat_ended = seen_palette = False
    width, height = expected_size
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
            header = struct.unpack(">IIBBBBB", payload)
            if header != (width, height, 8, 6, 0, 0, 0):
                raise invalid(f"需要 {width}×{height} 8-bit 非交错 RGBA")
        elif kind == b"IDAT":
            if idat_ended:
                raise invalid("IDAT 不连续")
            compressed.extend(payload)
            seen_idat = True
        elif kind == b"IEND":
            if length or not seen_idat or end + 4 != len(data):
                raise invalid("IEND 无效、缺少 IDAT 或含尾随数据")
            break
        elif kind == b"PLTE":
            if seen_idat or seen_palette or not 0 < length <= 768 or length % 3:
                raise invalid("PLTE 无效")
            seen_palette = True
        else:
            if kind[:1].isupper() or kind == b"tRNS":
                raise invalid(f"不适用的 chunk {kind!r}")
            idat_ended = seen_idat
        offset = end + 4
    else:
        raise invalid("缺少 IEND")

    stride = 1 + width * 4
    expected_length = height * stride
    decoder = zlib.decompressobj()
    try:
        scanlines = decoder.decompress(compressed, expected_length + 1)
    except zlib.error as exc:
        raise invalid(f"IDAT 解压失败：{exc}") from exc
    if (not decoder.eof or decoder.unused_data or decoder.unconsumed_tail
            or len(scanlines) != expected_length):
        raise invalid("IDAT 数据截断、含尾随数据或扫描线长度不符")
    if any(scanlines[index] > 4 for index in range(0, expected_length, stride)):
        raise invalid("扫描线滤波类型无效")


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
    if type(size) is not int or size <= 0:
        raise ValueError("size 必须为正整数")
    path_error = "禁止将生成的透明图标写入代码仓库目录"
    assert_external_path(output_path, path_error)
    if output_path.is_symlink():
        raise ValueError(f"禁止写入符号链接：{output_path}")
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
