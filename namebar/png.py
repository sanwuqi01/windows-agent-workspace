"""Validate namebar PNGs with the production icon pipeline's PNG decoder."""
from pathlib import Path
from importlib import import_module
import struct
import sys

from PIL import Image

if __package__:
    from .paths import assert_input_file

    _validate_rgba_png = import_module("..hunyuan-icon-gen.remove_bg", __package__).validate_rgba_png
else:
    from paths import REPO_ROOT, assert_input_file

    sys.path.append(str(REPO_ROOT / "hunyuan-icon-gen"))
    from remove_bg import validate_rgba_png as _validate_rgba_png


def validate_png(path: Path, *, full_canvas: bool = False) -> tuple[int, int]:
    assert_input_file(path)
    with Image.open(path, formats=["PNG"]) as image:
        size = image.size
        if image.mode != "RGBA" or size[0] * size[1] > 2160 * 3840:
            raise ValueError(f"需要 8-bit RGBA PNG，像素数不得超过 2160×3840：{path}")
        if full_canvas and size not in ((1080, 1920), (2160, 3840)):
            raise ValueError(f"inject 需要 1080×1920 或 2160×3840 全画布 PNG：{path}")
        _validate_rgba_png(path, size)
        # Inspect validated chunks, including acTL declarations Pillow may ignore.
        with path.open("rb") as png:
            png.seek(8)
            while True:
                length, kind = struct.unpack(">I4s", png.read(8))
                if kind == b"acTL":
                    raise ValueError(f"需要静态 PNG，禁止 APNG：{path}")
                if kind == b"IEND":
                    break
                png.seek(length + 4, 1)
        image.load()
    return size
