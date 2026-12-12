"""Convert black-background (or white-background) Hunyuan generated icons into crisp RGBA transparent PNGs.

FFmpeg keys the background. Pillow fits the subject and applies the selected finish.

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
    from .plan_icons import TOKENS, TRACK_DEFAULTS, assert_external_path, publish_external_file
else:
    from plan_icons import TOKENS, TRACK_DEFAULTS, assert_external_path, publish_external_file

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


def _screen_details(white, alpha) -> None:
    """Add an earpiece and home bar only inside an empty, clearly outlined phone."""
    from PIL import ImageDraw

    mask = white.point(lambda a: 255 if a >= 128 else 0)
    box = mask.getbbox()
    if box is None:
        return
    x0, top, x1, bottom = box
    height = bottom - top
    if height < 64 or not .32 < (x1 - x0) / height < .85:
        return
    draw = ImageDraw.Draw(white)
    for upper in (True, False):
        row = round(top + height * (.16 if upper else .84))
        sides = mask.crop((0, row, mask.width, row + 1)).getbbox()
        if not sides:
            continue
        left, _, right, _ = sides
        span = right - left
        if not .35 < span / height < .72:
            continue
        # Sample the short edge at both ends of the proposed stroke, following its tilt.
        half = round(span * (.15 if upper else .20))
        cx = (left + right) // 2
        mid = (top + bottom) // 2
        cols = [mask.crop((x, 0, x + 1, mask.height)).getbbox() for x in (cx - half, cx + half)]
        if not all(cols):
            continue
        y1, y2 = [col[1 if upper else 3] for col in cols]
        if abs(y2 - y1) > .25 * (2 * half) or min(abs(y1 - mid), abs(y2 - mid)) < .39 * height:
            continue
        shift = round(height * (.083 if upper else -.074))
        y1, y2 = y1 + shift, y2 + shift
        pad = max(3, round(height * .024))
        if alpha.crop((cx - half - pad, min(y1, y2) - pad,
                       cx + half + pad, max(y1, y2) + pad)).getbbox():
            continue
        thickness = max(2, round(height * (.024 if upper else .010)))
        draw.line((cx - half, y1, cx + half, y2), fill=255, width=thickness)
        radius = thickness // 2
        for x, y in ((cx - half, y1), (cx + half, y2)):
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)


def _envelope_folds(gold) -> None:
    """Finish an open V-shaped envelope only when both lower panels are solid."""
    from PIL import ImageDraw, ImageFilter

    solid = gold.point(lambda a: 255 if a >= 140 else 0).filter(ImageFilter.MinFilter(7))
    box = solid.getbbox()
    if not box:
        return
    left, top, right, bottom = box
    span = right - left
    height = bottom - top
    if span < gold.width * .32 or not .42 < height / span < .92:
        return
    # A notch in the middle and an unbroken, nearly straight bottom edge
    # distinguish a blank envelope from one that already has fold lines.
    edges = []
    for frac in (.16, .35, .50, .65, .84):
        x = round(left + frac * span)
        col = solid.crop((x, 0, x + 1, solid.height))
        run = col.getbbox()
        if not run or col.histogram()[255] != run[3] - run[1]:
            return
        edges.append((x, run[1], run[3]))
    a, b, c, d, e = edges
    if (not a[1] < b[1] < c[1] > d[1] > e[1] or
            c[1] - max(a[1], e[1]) < .16 * height or
            max(abs(row[2] - c[2]) for row in edges) > .16 * height):
        return
    draw = ImageDraw.Draw(gold)
    for outer, inner in ((a, b), (e, d)):
        delta = outer[0] - inner[0]
        x = outer[0] + round(.61 * delta)
        y = outer[2] + round(.61 * (outer[2] - inner[2]))
        draw.line((inner[0], inner[1] - 6, x, y), fill=0, width=max(3, round(span * .026)))


def _kinetic_ink(subject, *, phone: bool):
    """Recover flat white/yellow inks from the keyed JPEG and retain transparent counters."""
    from PIL import Image, ImageChops, ImageFilter

    palette = TOKENS["styles"]["kinetic_ink"]
    red, green, blue, alpha = subject.split()
    light = ImageChops.lighter(red, green)
    coverage = ImageChops.lighter(light, blue).point(lambda v: (v - 20) * 255 / 219)
    coverage = ImageChops.darker(coverage, alpha)
    chroma = ImageChops.subtract(ImageChops.darker(red, green), blue)
    # JPEG chroma fades before the silhouette. Extend the classification, never the coverage.
    yellow = chroma.point(lambda v: (v - 32) * 255 / 36).filter(ImageFilter.MaxFilter(5))
    gold = ImageChops.darker(coverage, yellow)
    white = ImageChops.subtract(coverage, yellow)
    if phone:
        _screen_details(white, coverage)
        _envelope_folds(gold)
    # The thinnest white strokes would disappear when scaled for a phone screen.
    width = max(1, round(subject.width / 256))
    white = white.filter(ImageFilter.MaxFilter(2 * width + 1))
    result = Image.new("RGBA", subject.size, palette["accent"])
    result.putalpha(gold)
    outlines = Image.new("RGBA", subject.size, palette["primary"])
    outlines.putalpha(white)
    result.alpha_composite(outlines)
    return _with_shadow(result, radius=width * 1.5, strength=.42)


def _with_shadow(image, *, radius: float, strength: float):
    """Composite behind the silhouette, before adding the untouched provider mark."""
    from PIL import Image, ImageFilter

    shadow = Image.new("RGBA", image.size)
    shade = image.getchannel("A").filter(ImageFilter.GaussianBlur(radius))
    opacity = Image.new("L", image.size)
    opacity.paste(shade.point(lambda v: v * strength), (0, round(radius)))
    shadow.putalpha(opacity)
    shadow.alpha_composite(image)
    return shadow


def _single_subject_mask(image, mask):
    """Ignore isolated paint specks, but never silently crop a second object."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    # Work on a coarse silhouette so pencil strokes and small gaps stay connected.
    small = mask.resize((128, 128), Image.Resampling.BOX).point(lambda a: 255 if a >= 96 else 0)
    small = small.filter(ImageFilter.MaxFilter(3))
    parts = []
    while (first := small.tobytes().find(b"\xff")) >= 0:
        ImageDraw.floodfill(small, (first % 128, first // 128), 128)
        area = small.histogram()[128]
        if area >= 48:
            parts.append((area, small.point(lambda v: 255 if v == 128 else 0)))
        small = small.point(lambda v: 255 if v == 255 else 0)
    if not parts:
        raise ValueError("图标去背后没有可见主体")
    parts.sort(key=lambda pair: pair[0], reverse=True)
    if len(parts) > 1 and parts[1][0] >= parts[0][0] * .04:
        raise ValueError("彩铅水彩图标有多个分离主体，请只生成一个物件")
    keep = parts[0][1].resize(mask.size, Image.Resampling.NEAREST)
    image.putalpha(ImageChops.darker(image.getchannel("A"), keep))
    return ImageChops.darker(mask, keep)


def _fit_subject(path: Path, size: int, *, ink_kind: str | None = None, shadow: bool = False,
                 watercolor: bool = False) -> None:
    """Fit the keyed subject once, keeping a detached provider mark in its original corner."""
    from PIL import Image

    with Image.open(path) as source:
        image = source.convert("RGBA")
    w, h = image.size
    mask = image.getchannel("A").point(lambda a: 255 if a >= 96 else 0)
    # The provider may include its mark at lower right. Only separate that corner
    # when transparent gutters on both inner edges distinguish it from the object.
    x, y = round(w * .76), round(h * .90)
    corner = (x, y, w, h)
    mark = None
    if (mask.crop(corner).getbbox() and not mask.crop((x - 2, y, x + 2, h)).getbbox()
            and not mask.crop((x, y - 2, w, y + 2)).getbbox()):
        mark = image.crop(corner)
        mark.thumbnail((max(1, round(size * .24)), max(1, round(size * .10))), Image.Resampling.LANCZOS)
        mask.paste(0, corner)
        image.paste((0, 0, 0, 0), corner)
    if watercolor:
        mask = _single_subject_mask(image, mask)
    box = mask.getbbox()
    if box is None:
        raise ValueError("图标去背后没有可见主体")
    left, top, right, bottom = box
    longest = max(right - left, bottom - top)
    if longest < min(w, h) * .30 or mask.histogram()[255] < longest ** 2 * .10:
        raise ValueError("图标主体过小或过于零散，请改用单一清晰物件")
    if left == 0 or top == 0 or right == w or bottom == h:
        raise ValueError("图标主体触边或背景未去净，请检查原图")
    factor = size * TRACK_DEFAULTS["subject_fill"] / longest
    # Keep the soft antialiased edge outside the measurement threshold.
    subject = image.crop((left - 2, top - 2, right + 2, bottom + 2))
    subject = subject.resize(tuple(max(1, round(v * factor)) for v in subject.size), Image.Resampling.LANCZOS)
    result = Image.new("RGBA", (size, size))
    x, y = (size - subject.width) // 2, (size - subject.height) // 2
    if watercolor and mark is not None:
        gap = round(size * .02)
        right = max(0, size - mark.width - gap - x)
        if right < subject.width:
            edge = subject.getchannel("A").crop((right, 0, subject.width, subject.height)).getbbox()
            if edge:
                y = max(0, min(y, size - mark.height - gap - edge[3]))
    result.paste(subject, (x, y))
    if ink_kind:
        result = _kinetic_ink(result, phone=ink_kind == "sms_phone")
    elif shadow:
        result = _with_shadow(result, radius=size / 100, strength=.29)
    if mark is not None:
        result.alpha_composite(mark, dest=(size - mark.width, size - mark.height))
    result.save(path, format="PNG")


def _black_threshold(path: Path) -> float:
    """Match the near-black JPEG backdrop while keeping dark material shading opaque."""
    from PIL import Image

    with Image.open(path) as original:
        w, h = original.size
        # Omit the lower edge where the provider's mark can change the sample.
        band = max(1, min(w, h) // 50)
        edges = [(0, 0, w, band), (0, 0, band, h * 4 // 5), (w - band, 0, w, h * 4 // 5)]
        histogram = [0] * 256
        for region in edges:
            counts = original.crop(region).convert("L").histogram()
            histogram = [total + count for total, count in zip(histogram, counts)]
    remaining = sum(histogram) * .99
    for level, count in enumerate(histogram):
        remaining -= count
        if remaining <= 0:
            # Leave non-black backgrounds to the existing fit/edge validation.
            return min(.14, max(.045, (level + 4) / 255))
    return .12


def key_icon_to_transparent_png(
    input_path: Path,
    output_path: Path,
    *,
    bg: str = "black",
    size: int = 512,
    similarity: float = 0.12,
    blend: float = 0.08,
    fit_subject: bool = False,
    ink_kind: str | None = None,
    object_color: bool = False,
    watercolor: bool = False,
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
    object_color = object_color or watercolor
    if object_color and bg == "black":
        from PIL import UnidentifiedImageError
        try:
            similarity, blend = _black_threshold(input_path), .035
            if watercolor:
                # Black watercolor backdrops can include faint brush texture.
                similarity = max(.10, similarity)
        except UnidentifiedImageError:
            # FFmpeg remains the decoder for formats Pillow does not recognize.
            pass
    fit_subject = fit_subject or ink_kind is not None or object_color
    scale = "1024:1024:force_original_aspect_ratio=decrease" if fit_subject else f"{size}:{size}"
    vf = (
        f"format=rgba,"
        f"colorkey={key_hex}:{similarity:.4f}:{blend:.4f},"
        f"scale={scale}:flags=lanczos"
    )
    def render(staged: Path) -> None:
        subprocess.run([
            find_ffmpeg(), "-y", "-i", str(input_path), "-vf", vf,
            "-frames:v", "1", "-c:v", "png", "-pix_fmt", "rgba", "-f", "image2", str(staged),
        ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if fit_subject:
            _fit_subject(staged, size, ink_kind=ink_kind, shadow=object_color, watercolor=watercolor)
        validate_rgba_png(staged, (size, size))

    publish_external_file(output_path, render, path_error=path_error)
    return output_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="将混元生图纯黑/纯白底图标转为 512x512 RGBA 透明 PNG")
    parser.add_argument("input_image", type=Path)
    parser.add_argument("output_png", type=Path)
    parser.add_argument("--bg", choices=("black", "white"), default="black")
    parser.add_argument("--size", type=int, default=512)
    parser.add_argument("--fit-subject", action="store_true", help="按可见主体等比居中，保留右下角标")
    args = parser.parse_args(argv)
    out = key_icon_to_transparent_png(args.input_image, args.output_png, bg=args.bg, size=args.size,
                                      fit_subject=args.fit_subject)
    print(f"ICON_ALPHA_OK: {out}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"ICON_ALPHA_ERROR: {exc}")
