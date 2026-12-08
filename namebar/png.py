"""Validate namebar PNGs with the production icon pipeline's PNG decoder."""
from pathlib import Path
import sys

from PIL import Image

from paths import REPO_ROOT, assert_no_symlink_path

sys.path.append(str(REPO_ROOT / "hunyuan-icon-gen"))
from remove_bg import validate_rgba_png as _validate_rgba_png


def validate_png(path: Path) -> tuple[int, int]:
    assert_no_symlink_path(path)
    if not path.is_file():
        raise ValueError(f"PNG 必须是普通文件：{path}")
    with Image.open(path, formats=["PNG"]) as image:
        size = image.size
        if image.mode != "RGBA" or size[0] * size[1] > 2160 * 3840:
            raise ValueError(f"需要 8-bit RGBA PNG，像素数不得超过 2160×3840：{path}")
        _validate_rgba_png(path, size)
        image.load()
    return size
