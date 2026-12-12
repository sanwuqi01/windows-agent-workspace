"""Versioned, task-local cache for render attempts published by production.py."""
from __future__ import annotations

from hashlib import sha256
from inspect import getsource
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

if __package__:
    from .production_modules import Context, REGISTRY, ROOT, read
else:
    from production_modules import Context, REGISTRY, ROOT, read


MODULES = frozenset(("chapter", "namebar", "kinetic"))
SOURCES = {
    "chapter": ("chapter-progress-bar/chapter_bar.py",),
    "namebar": ("namebar/cli.py", "namebar/namebar.py", "namebar/paths.py", "namebar/png.py",
                "namebar/tokens.json", "namebar/assets/logo.png"),
    "kinetic": ("kinetic-typography/render_kinetic.mjs", "kinetic-typography/validate_beats.py",
                "kinetic-typography/schema.py", "kinetic-typography/tokens.json"),
}


def initialize(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS render_cache (
            task TEXT NOT NULL,
            module TEXT NOT NULL,
            signature TEXT NOT NULL,
            run_id INTEGER NOT NULL,
            PRIMARY KEY(task, module, signature)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS kinetic_beat_cache (
            task TEXT NOT NULL,
            scope TEXT NOT NULL,
            signature TEXT NOT NULL,
            attempt TEXT NOT NULL,
            artifacts TEXT NOT NULL,
            PRIMARY KEY(task, scope, signature)
        )
    """)


def lookup(db, task, name, signature):
    row = db.execute("""
        SELECT runs.steps
        FROM render_cache JOIN runs ON runs.id=render_cache.run_id AND runs.task=render_cache.task
        WHERE render_cache.task=? AND render_cache.module=? AND render_cache.signature=?
    """, (task, name, signature)).fetchone()
    return json.loads(row["steps"]).get(name, {}) if row else {}


def remember(db, task, name, signature, run_id):
    db.execute("""
        INSERT INTO render_cache(task,module,signature,run_id) VALUES(?,?,?,?)
        ON CONFLICT(task,module,signature) DO UPDATE SET run_id=excluded.run_id
    """, (task, name, signature, run_id))


def attempt_directory(workspace, name, step):
    if not step.get("directory") or not step.get("attempt"):
        return None
    folder = Path(step["directory"])
    if folder.parent != workspace / name or folder.name != step["attempt"]:
        return None
    return folder


def check_artifact(path, within):
    if not path.is_relative_to(within) or path.resolve() != path:
        raise ValueError(f"渲染产物须为当前步骤内的普通文件 {path}")


def beat_scope(renderer_dependencies):
    data = json.dumps(renderer_dependencies, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def lookup_beats(db, task, scope, workspace):
    entries = {}
    for signature, attempt, packed in db.execute("""
        SELECT signature, attempt, artifacts FROM kinetic_beat_cache WHERE task=? AND scope=?
    """, (task, scope)):
        if not re.fullmatch(r"[0-9a-f]{32}", attempt):
            continue
        within = workspace / "kinetic" / attempt / "render"
        try:
            artifacts = json.loads(packed)
            for asset in artifacts.values():
                check_artifact(Path(asset["path"]), within)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
            continue
        entries[signature] = artifacts
    return entries


def remember_beats(db, task, scope, step):
    manifest = Path(step["outputs"]["manifest"])
    evidence = step["evidence"]["manifest"]
    raw = manifest.read_bytes()
    if sha256(raw).hexdigest() != evidence["sha256"]:
        return
    clips = json.loads(raw.decode("utf-8-sig"))["clips"]
    file_hashes = evidence.get("references", {})
    rows = []
    for clip in clips:
        signature = clip.get("cache_key")
        if not signature:
            continue
        if not re.fullmatch(r"[0-9a-f]{64}", signature):
            raise ValueError("文字动效拍点缓存键无效")
        artifacts = {}
        for field, key in (("path", "clip"), ("keyframe_png", "preview")):
            if clip.get(field):
                path = str((manifest.parent / clip[field]).resolve())
                artifacts[key] = {"path": path, "sha256": file_hashes[path]}
        rows.append((task, scope, signature, step["attempt"], json.dumps(artifacts, ensure_ascii=False)))
    db.executemany("""
        INSERT INTO kinetic_beat_cache(task, scope, signature, attempt, artifacts) VALUES(?, ?, ?, ?, ?)
        ON CONFLICT(task, scope, signature) DO UPDATE SET attempt=excluded.attempt, artifacts=excluded.artifacts
    """, rows)


def _probe(script, *args, stdin=None):
    command = ["node"] if script.endswith(".mjs") else [sys.executable, "-B"]
    try:
        result = subprocess.run(
            [*command, str(ROOT / script), *args], cwd=ROOT,
            env={**os.environ, "PYTHONUTF8": "1"}, capture_output=True,
            input=stdin, encoding="utf-8", errors="replace", timeout=10, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{script} 查询渲染依赖超时") from exc
    if result.returncode:
        raise RuntimeError(f"{script} 查询渲染依赖失败：{result.stderr.strip()[-1000:]}")
    return json.loads(result.stdout)


def dependencies(files, name, params, upstream):
    sources = [ROOT / item for item in SOURCES[name]]
    if name == "chapter":
        sources.extend(sorted((ROOT / "chapter-progress-bar/chapterbar").glob("*.py")))
        probe = _probe("chapter-progress-bar/chapter_bar.py", "dependencies", "--style", params["style"])
        if "roughcut" in upstream:
            roughcut = upstream["roughcut"]
            probe["settings"]["duration_s"] = read(roughcut["draft"])["duration"] / 1_000_000
            if "srt" not in params:
                probe["files"]["srt"] = str(roughcut["srt"])
    elif name == "namebar":
        spec = read(params["spec"])
        spec.update({key: params[key] for key in ("preset", "order") if key in params})
        args = [flag for key in ("style_file", "font_heavy", "font_regular") if key in params
                for flag in ("--" + key.replace("_", "-"), params[key])]
        probe = _probe("namebar/cli.py", "dependencies", *args, stdin=json.dumps(spec, ensure_ascii=False))
    else:
        probe = _probe("kinetic-typography/render_kinetic.mjs", "--dependencies")
        if probe["files"]["ffmpeg"] == "ffmpeg":
            ffmpeg = shutil.which("ffmpeg")
            if ffmpeg is None:
                raise FileNotFoundError("找不到 ffmpeg；请加入 PATH 或设 FFMPEG_BIN")
            probe["files"]["ffmpeg"] = ffmpeg
        browser = ROOT / probe["files"]["browser"]
        app_info = browser.parent.parent / "Info.plist"
        if browser.parent.name == "MacOS" and app_info.is_file():
            probe["files"]["browser_version"] = str(app_info)

    paths = {str(path.relative_to(ROOT)): (path, None) for path in sources}
    paths.update({key: (ROOT / value, None) for key, value in probe["files"].items()})
    return {
        "files": files.fingerprint(paths),
        "settings": probe["settings"],
        "adapter": sha256(getsource(REGISTRY[name].run).encode()).hexdigest(),
        "launcher": sha256(getsource(Context.call).encode()).hexdigest(),
    }


def signature(name, version, params, inputs):
    options = dict(params)
    if name == "kinetic":
        # Parallelism changes scheduling only. The encoder's default is lossless PNG.
        options.pop("workers", None)
        options.setdefault("prores_mov", False)
    return ["render-cache-v1", version, options, inputs]
