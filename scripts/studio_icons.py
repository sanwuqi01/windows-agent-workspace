"""Read only the studio's configured icon receipts and packaged Hunyuan tracks."""
from __future__ import annotations

from datetime import datetime
from importlib import import_module
import hashlib
from pathlib import Path
import re
import threading

if __package__:
    from . import pipeline_compose, studio_jobs as jobs, studio_reader
else:
    import pipeline_compose
    import studio_jobs as jobs
    import studio_reader


TOKENS = jobs.read(Path(__file__).resolve().parents[1] / "hunyuan-icon-gen" / "tokens.json")
STYLES = {key: row["label"] for key, row in TOKENS["styles"].items()}


def safe_file(path, root):
    return (path.is_relative_to(root) and ".." not in path.parts and path.resolve() == path
            and path.is_file() and path.stat().st_nlink == 1)


def png(path):
    if (path.suffix.lower() != ".png" or not safe_file(path, path.parent)
            or path.stat().st_size > 4 * 1024 * 1024):
        raise ValueError("图标路径无效")
    return path.read_bytes()


class Library:
    def __init__(self, runner):
        self.runner = runner
        self._lock = threading.Lock()
        self._entries = {}

    def _samples(self):
        # Examples are explicitly configured outside the checkout. The receipt
        # may contain a signed URL or a prompt, neither is returned to the page.
        for folder in self.runner.config.get("icon_samples", []):
            root = Path(folder).resolve()
            for receipt in sorted((root / "receipts").glob("*.json"), reverse=True):
                try:
                    if not safe_file(receipt, root):
                        continue
                    row = jobs.read(receipt)
                    raw = root / "raw" / (receipt.stem + ".jpg")
                    if (not safe_file(raw, root) or
                            hashlib.sha256(raw.read_bytes()).hexdigest() != row.get("sha256")):
                        continue
                    style = str(row["style"])
                    title = str(row["subject"])[:44]
                    yield root / "proof" / (receipt.stem + ".png"), dict(
                        job="", group="风格试图", title=title, style=STYLES.get(style, style),
                        date=datetime.fromtimestamp(receipt.stat().st_mtime).strftime("%Y-%m-%d"),
                        status="已生成", start=None)
                except studio_reader.READ_ERRORS:
                    continue

    def _projects(self):
        for key, job in self.runner.jobs.items():
            current = self.runner.state(key).get("source") or job.get("source")
            if current:
                yield key, job["title"], Path(current), True
            if job.get("folder"):
                root = self.runner.root / "intake" / jobs.production.digest(job) / "workspace"
                for record in sorted(root.glob("result-*/制作记录.json"), key=lambda f: f.stat().st_mtime,
                                     reverse=True):
                    draft = record.parent / "工程包" / "draft_content.json"
                    if str(draft) != current and safe_file(draft, root):
                        yield key, job["title"], draft, False

    def _tracks(self):
        for key, title, path, current in self._projects():
            try:
                if path.resolve() != path or not path.is_file():
                    continue
                draft = jobs.read(path)
                resources = path.parent / "Resources"
                videos = {v["id"]: v for v in draft["materials"]["videos"]}
                date = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")
                record = path.parent.parent / "制作记录.json"
                report = {}
                if (path.parent.name == "工程包" and path.parent.parent.name.startswith("result-")
                        and safe_file(record, self.runner.root)):
                    report = jobs.read(record)
                words = report.get("icon_words", [])
                options = report.get("selection", {}).get("icons") or {}
                style = STYLES.get(options.get("style"), "")
                for track in draft["tracks"]:
                    if not track.get("hunyuan_icon_managed"):
                        continue
                    for index, segment in enumerate(track["segments"]):
                        video = videos.get(segment.get("material_id"), {})
                        name = video.get("path") or video.get("local_path") or ""
                        timer = segment["target_timerange"]
                        file = path.parent / name
                        if (not file.is_relative_to(resources) or ".." in file.parts
                                or file.suffix.lower() != ".png" or video.get("type") != "photo"):
                            file = None
                        label = re.sub(r"(_[0-9a-f]{16})?_alpha$", "", Path(name).stem)
                        if index < len(words):
                            label = str(words[index])[:44]
                        yield file, dict(job=key, group=title, date=date, current=current,
                                         title=label or "图标素材", status="已上轨", style=style,
                                         start=timer["start"] / 1e6, duration=timer["duration"] / 1e6)
            except studio_reader.READ_ERRORS:
                continue

    def catalog(self):
        with self._lock, pipeline_compose._step_modules() as namespace:
            validate = import_module(namespace + ".hunyuan-icon-gen.remove_bg").validate_rgba_png
            items, entries = [], {}
            for source in (self._samples(), self._tracks()):
                for file, row in source:
                    try:
                        if file is None:
                            raise ValueError
                        data = png(file)
                        validate(file)
                        key = hashlib.sha256(data).hexdigest()
                        entries.setdefault(key, (file, row["title"]))
                        row["asset"] = key
                    except studio_reader.READ_ERRORS:
                        row["status"] = "缺少透明图"
                    items.append(row)
            self._entries = entries
            return dict(items=items)

    def image(self, key):
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key):
            raise ValueError("请重新选择图标")
        with self._lock:
            entry = self._entries.get(key)
        if entry is None:
            raise ValueError("图标记录已更新，请重新选择")
        file, title = entry
        data = png(file)
        if hashlib.sha256(data).hexdigest() != key:
            raise ValueError("图标文件有变化，请刷新后重新选择")
        return data, title
