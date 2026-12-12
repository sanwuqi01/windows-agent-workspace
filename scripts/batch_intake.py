"""Locate a source batch and copy its first-level media into a tagged work batch."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from xml.dom import minidom
import zipfile

VIDEO_EXTENSIONS = {".mp4", ".mov"}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def same_or_nested(a: Path, b: Path) -> bool:
    a, b = a.resolve(), b.resolve()
    return a == b or a in b.parents or b in a.parents


def videos(folder: Path) -> list[Path]:
    return sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS), key=lambda p: p.name.casefold())


def locate(batch: str, roots: list[Path]) -> Path:
    if not batch or batch in {".", ".."} or Path(batch).name != batch:
        raise ValueError("batch must be one directory name")
    found: set[Path] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for base, dirs, _ in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            if Path(base).name == batch:
                found.add(Path(base).resolve())

    if len(found) != 1:
        raise ValueError(f"batch {batch!r}: expected exactly one candidate, found {len(found)}: {', '.join(map(str, sorted(found)))}")
    return found.pop()


def copy_verified(source: Path, target: Path) -> str:
    if target.is_symlink():
        raise ValueError(f"destination is a symbolic link: {target}")
    if target.exists():
        expected = digest(source)
        if target.stat().st_nlink != 1 or target.samefile(source):
            raise ValueError(f"destination is hard-linked: {target}")
        if not target.is_file() or digest(target) != expected:
            raise ValueError(f"existing destination differs: {target}")
        return expected
    target.parent.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256()
    with source.open("rb") as original, target.open("xb") as copy:
        try:
            while chunk := original.read(1024 * 1024):
                h.update(chunk)
                copy.write(chunk)
            copy.flush()
            expected = h.hexdigest()
            if digest(target) != expected:
                raise ValueError(f"copy checksum mismatch: {source}")
        except BaseException:
            copy.close()
            target.unlink(missing_ok=True)
            raise
    return expected


def document_titles(xml):
    """Find existing prefixes and candidate title runs, retaining the document namespaces."""
    root = ET.fromstring(xml)
    present = False
    candidates = []
    first = True
    for index, paragraph in enumerate(root.iter(W + "p")):
        runs = list(paragraph.iter(W + "t"))
        value = "".join(run.text or "" for run in runs).strip()
        if not value:
            continue
        style = paragraph.find(f"{W}pPr/{W}pStyle")
        styled = style is not None and style.get(W + "val", "").lower() in {"title", "标题", "heading1"}
        if value.startswith("标题："):
            present = True
        elif (first or styled) and 2 <= len(value) <= 12 and not re.search(r"[。！？.!?，,；;：:]|\s", value):
            candidates.append((index, next(i for i, run in enumerate(runs) if run.text)))
        first = False
    return present, candidates


def fix_docx(path: Path) -> bool:
    with zipfile.ZipFile(path) as source_zip:
        original_xml = source_zip.read("word/document.xml")
    _, candidates = document_titles(original_xml)
    if not candidates:
        return False
    # Preserve namespace declarations referenced in Word mc:Ignorable attributes.
    namespace = W[1:-1]
    with minidom.parseString(original_xml) as document:
        paragraphs = document.getElementsByTagNameNS(namespace, "p")
        for paragraph, run in candidates:
            node = paragraphs[paragraph].getElementsByTagNameNS(namespace, "t")[run]
            node.insertBefore(document.createTextNode("标题："), node.firstChild)
        updated = document.toxml(encoding="utf-8")
    backup = path.with_name(path.stem + ".orig.docx")
    copy_verified(path, backup)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".docx-", suffix=".docx", delete=False) as stream:
        temp = Path(stream.name)
    try:
        with zipfile.ZipFile(path) as source_zip, zipfile.ZipFile(temp, "w") as target_zip:
            for info in source_zip.infolist():
                target_zip.writestr(info, updated if info.filename == "word/document.xml" else source_zip.read(info.filename))
        with zipfile.ZipFile(temp) as check:
            ET.fromstring(check.read("word/document.xml"))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return True


def dimensions(path: Path, ffprobe: str) -> tuple[int, int]:
    run = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    streams = json.loads(run.stdout).get("streams", [])
    if not streams:
        raise ValueError(f"no video stream: {path}")
    return int(streams[0]["width"]), int(streams[0]["height"])


NVENC_PRESET_MAP = {
    "ultrafast": "p1",
    "superfast": "p2",
    "veryfast": "p3",
    "faster": "p4",
    "fast": "p4",
    "medium": "p5",
    "slow": "p6",
    "slower": "p7",
}


def _build_transcode_cmd(
    ffmpeg: str, path: Path, temp: Path, *, encoder: str, preset: str | None
) -> list[str]:
    cmd = [
        ffmpeg, "-y", "-i", str(path), "-map", "0:v:0", "-map", "0:a?",
        "-vf", "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2",
        "-c:v", encoder,
    ]
    if encoder == "h264_nvenc":
        cmd.extend(["-rc", "vbr", "-cq", "21", "-b:v", "0"])
    if preset:
        mapped = NVENC_PRESET_MAP.get(preset, preset) if encoder == "h264_nvenc" else preset
        cmd.extend(["-preset", mapped])
    cmd.extend(["-pix_fmt", "yuv420p", "-c:a", "copy", str(temp)])
    return cmd


def transcode(
    path: Path,
    target: Path,
    ffprobe: str,
    ffmpeg: str,
    *,
    known_sha256: str | None = None,
    video_encoder: str = "libx264",
    preset: str | None = None,
) -> bool:
    receipt = target.with_name(target.name + ".sha256.json")
    source_sha = known_sha256 or digest(path)
    if target.exists():
        try:
            metadata = json.loads(receipt.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"existing transcode lacks verification receipt: {target}") from exc
        if not target.is_file() or metadata != {"source_sha256": source_sha, "output_sha256": digest(target)} or dimensions(target, ffprobe) != (1080, 1920):
            raise ValueError(f"existing transcode differs or has wrong dimensions: {target}")
        return True
    if receipt.exists():
        raise ValueError(f"transcode receipt exists without output: {receipt}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".transcode-", suffix=".mp4", delete=False) as stream:
        temp = Path(stream.name)
    try:
        encoders = ("h264_nvenc", "libx264") if video_encoder == "auto" else (video_encoder,)
        for idx, enc in enumerate(encoders):
            try:
                subprocess.run(
                    _build_transcode_cmd(ffmpeg, path, temp, encoder=enc, preset=preset),
                    check=True, capture_output=True, text=True,
                )
                break
            except subprocess.CalledProcessError:
                temp.unlink(missing_ok=True)
                if idx + 1 >= len(encoders):
                    raise
        if dimensions(temp, ffprobe) != (1080, 1920):
            raise ValueError(f"transcode dimensions incorrect: {path}")
        output_sha = digest(temp)
        os.replace(temp, target)
        receipt.write_text(json.dumps({"source_sha256": source_sha, "output_sha256": output_sha}) + "\n", encoding="utf-8")
        print(f"batch_intake: transcoded {target} (encoder={enc})", file=sys.stderr)
    finally:
        temp.unlink(missing_ok=True)
    return True


def intake(
    source: Path,
    work_dir: Path,
    transcode_dir: Path | None,
    fix_titles: bool,
    batch_name: str | None,
    ffprobe: str,
    ffmpeg: str,
    *,
    workers: int = 1,
    video_encoder: str = "libx264",
    preset: str | None = None,
    on_copy=None,
    selected: str | None = None,
) -> dict:
    if workers < 1:
        raise ValueError(f"workers must be >= 1: {workers}")
    if not source.is_dir():
        raise ValueError(f"source directory missing: {source}")
    if same_or_nested(source, work_dir) or (transcode_dir and same_or_nested(source, transcode_dir)):
        raise ValueError("source and destination directories must not overlap")
    if transcode_dir and transcode_dir.resolve() == work_dir.resolve():
        raise ValueError("transcode directory must be separate from work directory")
    batch = batch_name or work_dir.name
    originals = videos(source)
    if selected is not None:
        originals = [v for v in originals if v.name == selected]
    if not originals:
        raise ValueError(f"no first-level MP4/MOV files: {source}")
    names = [(p, p.name if p.stem.endswith("_打标") else p.stem + "_打标" + p.suffix) for p in originals]
    if len({name.casefold() for _, name in names}) != len(names):
        raise ValueError("tagged filenames collide")
    docs = sorted((p for p in source.iterdir() if p.is_file() and p.suffix.lower() == ".docx" and not p.name.startswith("~$")), key=lambda p: p.name.casefold())
    ledger = work_dir / "交付清单.json"
    if ledger.exists():
        try:
            data = json.loads(ledger.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"existing ledger cannot be read: {ledger}") from exc
        if not isinstance(data, dict) or data.get("version") != 1 or data.get("batch") != batch or not isinstance(data.get("episodes"), list):
            raise ValueError(f"existing ledger has incompatible batch/schema: {ledger}")
    if transcode_dir:
        outputs = [Path(name).stem.casefold() + ".mp4" for _, name in names]
        if len(set(outputs)) != len(outputs):
            raise ValueError("transcoded filenames collide")
    work_dir.mkdir(parents=True, exist_ok=True)
    copied = []
    for original, name in names:
        target = work_dir / name
        sha = copy_verified(original, target)
        copied.append({"source": str(original), "dst": name, "sha256": sha})
        if on_copy:
            on_copy(len(copied), len(names))
    fixed = []
    has_title = {}
    for doc in docs:
        target = work_dir / doc.name
        if target.is_symlink() or (target.exists() and target.stat().st_nlink != 1):
            raise ValueError(f"linked DOCX destination: {target}")
        if target.exists() and fix_titles and (target.with_name(target.stem + ".orig.docx")).exists():
            # A previous successful title fix is already present; verify its preserved source copy.
            copy_verified(doc, target.with_name(target.stem + ".orig.docx"))
        else:
            copy_verified(doc, target)
        target.chmod(target.stat().st_mode | stat.S_IWUSR)
        if fix_titles and fix_docx(target):
            fixed.append(doc.name)
        with zipfile.ZipFile(target) as archive:
            has_title[doc.name], _ = document_titles(archive.read("word/document.xml"))
    transcoded = []
    if shutil.which(ffprobe) or transcode_dir:
        def _probe_and_transcode(row: dict) -> tuple[tuple[int, int], bool, str | None]:
            video_path = work_dir / row["dst"]
            size = dimensions(video_path, ffprobe)
            needs = size != (1080, 1920)
            if not transcode_dir or not needs:
                return size, needs, None
            target = transcode_dir / (Path(row["dst"]).stem + ".mp4")
            ok = transcode(
                video_path, target, ffprobe, ffmpeg,
                known_sha256=row["sha256"], video_encoder=video_encoder, preset=preset,
            )
            return size, needs, str(target) if ok else None

        if workers > 1 and len(copied) > 1:
            with ThreadPoolExecutor(max_workers=min(workers, len(copied))) as pool:
                outcomes = list(pool.map(_probe_and_transcode, copied))
        else:
            outcomes = [_probe_and_transcode(row) for row in copied]

        for row, (size, needs, out_target) in zip(copied, outcomes):
            row.update(width=size[0], height=size[1], needs_transcode=needs)
            if out_target:
                transcoded.append(out_target)
    if not ledger.exists():
        payload = json.dumps({"version": 1, "batch": batch, "episodes": []}, ensure_ascii=False, indent=2) + "\n"
        with ledger.open("x", encoding="utf-8") as stream:
            stream.write(payload)
    return {"batch": batch, "source": str(source.resolve()), "work_dir": str(work_dir.resolve()), "videos": copied, "docx": [p.name for p in docs], "has_title": has_title, "fixed_docx": fixed, "transcoded": transcoded, "ledger": str(ledger)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_locate = sub.add_parser("locate")
    p_locate.add_argument("--batch", required=True)
    p_locate.add_argument("--search-roots", help="comma-separated directories; default: Windows raw-media directory, otherwise cwd")
    p_intake = sub.add_parser("intake")
    p_intake.add_argument("--source", type=Path, required=True)
    p_intake.add_argument("--work-dir", type=Path, required=True)
    p_intake.add_argument("--transcode-dir", type=Path)
    p_intake.add_argument("--fix-docx", action="store_true")
    p_intake.add_argument("--batch-name")
    p_intake.add_argument("--ffprobe", default="ffprobe")
    p_intake.add_argument("--ffmpeg", default="ffmpeg")
    p_intake.add_argument("--workers", type=int, default=1, help="parallel ffprobe/transcode workers (default: 1)")
    p_intake.add_argument("--video-encoder", choices=("libx264", "h264_nvenc", "auto"), default="libx264")
    p_intake.add_argument("--preset", default=None, help="video encoder preset (defaults to the encoder's own preset)")
    args = parser.parse_args(argv)
    try:
        if args.command == "locate":
            roots = [Path(s.strip()) for s in args.search_roots.split(",") if s.strip()] if args.search_roots else ([Path(r"E:\广济医疗-医生IP-原素材")] if os.name == "nt" else [Path.cwd()])
            print(json.dumps({"batch": args.batch, "source": str(locate(args.batch, roots))}, ensure_ascii=False))
        else:
            print(json.dumps(intake(
                args.source, args.work_dir, args.transcode_dir, args.fix_docx,
                args.batch_name, args.ffprobe, args.ffmpeg,
                workers=args.workers, video_encoder=args.video_encoder, preset=args.preset,
            ), ensure_ascii=False))
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        print(f"batch_intake: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
