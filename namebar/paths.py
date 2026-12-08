"""Keep episode output outside the source tree and off redirected paths."""
from __future__ import annotations

import os
from pathlib import Path
import stat
import sys
import tempfile
from typing import Callable


REPO_ROOT = Path(__file__).resolve().parents[1]
# Match the runtime directories allowed by hunyuan-icon-gen/plan_icons.py.
EXCLUDED_RUNTIME_TOP_DIRS = {
    "广济医疗-医生IP-打标素材",
    "广济-医生IP-原素材",
    "广济-医生IP-终稿",
    "广济-医生IP-代码动效",
    "音效库",
}


def assert_no_symlink_path(path: Path) -> None:
    # macOS ships these aliases for system directories, including the temp root.
    aliases = {Path("/var"), Path("/tmp"), Path("/etc")} if sys.platform == "darwin" else set()
    absolute = path.absolute()
    for component in (*reversed(absolute.parents), absolute):
        if component in aliases:
            continue
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        reparse_point = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        if stat.S_ISLNK(info.st_mode) or reparse_point:
            raise ValueError(f"人名条路径禁止使用符号链接或重解析点：{component}")
        if component != absolute and not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"人名条路径的父路径必须是目录：{component}")


def assert_external_path(path: Path) -> None:
    """Check both the lexical destination and the filesystem destination."""
    assert_no_symlink_path(path)
    for candidate in (Path(os.path.abspath(path)), path.resolve()):
        for ancestor in (candidate, *candidate.parents):
            # Detect other spellings of the same directory on case-insensitive volumes.
            if ancestor == REPO_ROOT or same_path(ancestor, REPO_ROOT):
                parts = candidate.relative_to(ancestor).parts
                if not parts or parts[0] not in EXCLUDED_RUNTIME_TOP_DIRS:
                    raise ValueError(f"人名条产物必须写入外部工作目录：{candidate}")
                break
    if path.exists() and not path.is_file():
        raise ValueError(f"人名条输出必须是普通文件：{path}")


def assert_input_file(path: Path) -> None:
    assert_no_symlink_path(path)
    if not path.is_file():
        raise ValueError(f"人名条输入必须是存在的普通文件：{path}")


def same_path(first: Path, second: Path) -> bool:
    """Compare normalized destinations and existing filesystem aliases."""
    if str(first.resolve()).casefold() == str(second.resolve()).casefold():
        return True
    try:
        return first.samefile(second)
    except (FileNotFoundError, NotADirectoryError):
        return False


def publish_external_file(target: Path, write: Callable[[Path], None]) -> None:
    """Publish a complete file with an atomic replacement on the same volume."""
    assert_external_path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        staged = Path(directory) / target.name
        write(staged)
        assert_external_path(target)
        os.replace(staged, target)
