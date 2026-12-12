"""Versioned production steps. Only this registry can select executable code."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from typing import Callable

if __package__:
    from .item_edits import replace_media
else:
    from item_edits import replace_media

ROOT = Path(__file__).resolve().parents[1]
STORYBOARD = "kuaizi-empty-shot/00_项目_筷子平台接入/03_skill_通用生成技能/storyboard.mjs"


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return path


@dataclass(frozen=True)
class Module:
    run: Callable
    inputs: dict[str, str]
    outputs: tuple[str, ...]
    requires: tuple[str, ...]
    after: tuple[str, ...]
    version: int


REGISTRY: dict[str, Module] = {}


def module(name, inputs, outputs, *, requires=(), after=(), version=1):
    """A '?' suffix denotes an optional parameter. after only orders selected steps."""
    def register(fn):
        if name in REGISTRY:
            raise ValueError(f"重复模块 {name}")
        REGISTRY[name] = Module(fn, inputs, tuple(outputs.split()), requires, after, version)
        return fn
    return register


def catalog():
    return {k: {"version": v.version, "inputs": v.inputs, "outputs": v.outputs,
                "requires": v.requires, "after": v.after} for k, v in REGISTRY.items()}


def normalize(name, params, base):
    fields = REGISTRY[name].inputs
    unknown = params.keys() - fields.keys()
    if unknown:
        raise ValueError(f"{name} 未知参数 {sorted(unknown)}")
    values = {}
    for key, kind in fields.items():
        if key not in params and kind.endswith("?"):
            continue
        kind = kind.rstrip("?")
        value = params.get(key)
        if key == "subtitle_font" and value in (None, "") and key in params:
            values[key] = ""
            continue
        if kind in ("file", "dir", "path", "text"):
            valid = isinstance(value, str) and bool(value.strip())
        elif kind == "bool":
            valid = type(value) is bool
        elif kind == "int":
            valid = type(value) is int and value >= 1
        elif kind == "seconds":
            valid = type(value) in (int, float) and math.isfinite(value) and value >= 0
        else:
            raise ValueError(f"未知参数类型 {kind}")
        if not valid:
            raise ValueError(f"{name}.{key} 需要 {kind}")
        values[key] = str((base / value).resolve()) if kind in ("file", "dir", "path") else value
    return values


@dataclass
class Context:
    out: Path
    params: dict
    upstream: dict[str, dict[str, Path]]
    workspace: Path
    beat_cache_scope: str | None = None
    beat_cache: dict | None = None
    before_register: Callable | None = None
    render_settings: dict | None = None

    def call(self, script, *args):
        executable = ["node"] if script.endswith(".mjs") else [sys.executable, "-B"]
        cmd = [*executable, str(ROOT / script), *map(str, args)]
        log = self.out / "execution.log"
        timeout = float(os.environ.get("WORKBENCH_STEP_TIMEOUT_SECONDS", "7200"))
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("WORKBENCH_STEP_TIMEOUT_SECONDS 须为正数")
        with log.open("ab") as stream:
            try:
                result = subprocess.run(cmd, cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1"},
                                        stdout=stream, stderr=subprocess.STDOUT, timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError(f"{script} 执行超时（{timeout:g} 秒），日志 {log}") from exc
        if result.returncode:
            with log.open("rb") as stream:
                stream.seek(max(0, log.stat().st_size - 1000))
                error = stream.read().decode("utf-8", "replace").strip()
            raise RuntimeError(f"{script} 返回 {result.returncode}，日志 {log}\n{error}")

    def flags(self, *keys):
        args = []
        for key in keys:
            if key not in self.params:
                continue
            value = self.params[key]
            if value is not False:
                args.append("--" + key.replace("_", "-"))
                if value is not True:
                    args.append(value)
        return args


@module("intake", {"source": "dir", "transcode": "bool?", "fix_docx": "bool?", "workers": "int?"},
        "ledger inventory")
def intake(c):
    args = ["intake", "--source", c.params["source"], "--work-dir", c.out / "batch",
            *c.flags("fix_docx", "workers")]
    if c.params.get("transcode"):
        args.extend(["--transcode-dir", c.out / "transcoded"])
    c.call("scripts/batch_intake.py", *args)
    files = [str(p) for p in c.out.rglob("*") if p.is_file() and p.suffix.lower() in (".mp4", ".mov", ".docx")]
    return {"ledger": c.out / "batch/交付清单.json", "inventory": write(c.out / "files.json", files)}


@module("audit", {"transcript": "file", "glossary": "file?"}, "report", after=("intake",))
def audit(c):
    report = c.out / "audit.json"
    c.call("scripts/asr_audit.py", c.params["transcript"], *c.flags("glossary"), "--out", report)
    return {"report": report}


@module("roughcut", {"draft": "file", "srt": "file"}, "draft srt", after=("intake", "audit"))
def roughcut(c):
    # The actual talking-head checkout and config exist only on the production host.
    draft = Path(c.params["draft"])
    with draft.open("rb") as stream:
        if stream.read(1) != b"{":
            raise ValueError("需要未加密口播母稿")
    c.call("scripts/draft_compose.py", "verify-draft", draft, "--json")
    return {"draft": draft, "srt": Path(c.params["srt"])}


@module("verify", {"plan": "file"}, "receipt", after=("audit", "roughcut"))
def verify(c):
    receipt = c.out / "verify_receipt.json"
    c.call("scripts/verify_cut_semantics.py", "verify", c.params["plan"], "--out", receipt)
    c.call("scripts/verify_cut_semantics.py", "check-receipt", c.params["plan"], receipt)
    return {"receipt": receipt}


TIMELINE = ("roughcut", "verify")


@module("storyboard", {"manuscript": "file", "storyboard": "file?"}, "storyboard batch", after=TIMELINE)
def storyboard(c):
    p = c.params
    out = c.out / "plan"
    args = [p["manuscript"], out, "--kuaizi-only"]
    if "storyboard" in p:
        out.mkdir()
        write(out / "storyboard.json", read(p["storyboard"]))
        args.append("--resume")
    c.call("medical-motion/plan.py", *args)
    plan = out / "storyboard.json"
    batch = c.out / "batch.json"
    c.call(STORYBOARD, "plan", p["manuscript"], "--shots", plan, "--out", batch)
    return {"storyboard": plan, "batch": batch}


@module("shots", {"clips": "file", "mode": "text?", "edits": "file?"}, "clips avoid",
        after=(*TIMELINE, "storyboard"), version=2)
def shots(c):
    if c.params.get("mode", "kuaizi_only") != "kuaizi_only":
        raise ValueError("只支持 kuaizi_only")
    clips = Path(c.params["clips"])
    items = read(clips)
    if not isinstance(items, list):
        raise ValueError("空镜清单必须是数组")
    if "edits" in c.params:
        items = replace_media(items, Path(c.params["edits"]), c.out, id_field="id", kind="video",
                              duration_field="duration_sec")
        items = [{**row, "path": str((clips.parent / row["path"]).resolve())} for row in items]
        clips = write(c.out / "clips.json", items)
    ranges = [{"start_s": row["start_sec"], "duration_s": row["duration_sec"], "label": "shots"} for row in items]
    return {"clips": clips, "avoid": write(c.out / "avoid.json", {"ranges": ranges})}


@module("chapter", {"chapters": "file", "style": "file", "srt": "file?"}, "aligned clips", after=TIMELINE)
def chapter(c):
    p = c.params
    srt = p.get("srt") or c.upstream["roughcut"]["srt"]
    layout = read(p["style"]).get("layout", "classic")
    aligned = c.out / "aligned.json"
    video = c.out / ("bar.mov" if layout in ("line", "focus") else "bar.mp4")
    tool = "chapter-progress-bar/chapter_bar.py"
    duration = []
    if "roughcut" in c.upstream:
        duration = ["--duration", read(c.upstream["roughcut"]["draft"])["duration"] / 1_000_000]
    c.call(tool, "align", "--chapters", p["chapters"], "--srt", srt, "--out-plan", aligned, *duration)
    c.call(tool, "render", "--chapters", aligned, "--style", p["style"], "--out", video)
    clips = [{"path": str(video), "start_sec": 0, "duration_sec": read(aligned)["chapters"][-1]["end"]}]
    return {"aligned": aligned, "clips": write(c.out / "clips.json", clips)}


@module("namebar", {"spec": "file", "start_s": "seconds", "duration_s": "seconds",
                    "preset": "text?", "style_file": "file?", "order": "text?",
                    "font_heavy": "file?", "font_regular": "file?"}, "manifest avoid", after=TIMELINE, version=2)
def namebar(c):
    p = c.params
    spec = read(p["spec"])
    for key in ("preset", "order"):
        if key in p:
            spec[key] = p[key]
    if not 2 <= p["duration_s"] <= 10:
        raise ValueError("人名条时长须为 2–10 秒")
    png = c.out / "name.png"
    c.call("namebar/cli.py", "render", "--spec", write(c.out / "spec.json", spec),
           "--out", png, *c.flags("style_file", "font_heavy", "font_regular"))
    timing = {"start_s": p["start_s"], "duration_s": p["duration_s"]}
    item = {"png": str(png), **timing}
    box = (c.render_settings or {}).get("style", {}).get("card", {}).get("box")
    if box:
        x, y, width, height = box
        item["bounds_px"] = [x, y, x + width, y + height]
    manifest = {"schema_version": 1, "items": [item]}
    return {"manifest": write(c.out / "manifest.json", manifest),
            "avoid": write(c.out / "avoid.json", {"ranges": [{**timing, "label": "namebar"}]})}


@module("kinetic", {"beats": "file", "workers": "int?", "prores_mov": "bool?", "accent_color": "text?"},
        "manifest", after=TIMELINE, version=2)
def kinetic(c):
    beats = c.params["beats"]
    if "accent_color" in c.params:
        beats = write(c.out / "beats.json", {**read(beats), "accent_color": c.params["accent_color"]})
    c.call("kinetic-typography/validate_beats.py", beats)
    cache_args = []
    if c.beat_cache_scope:
        cache_spec = write(c.out / "beat-cache.json", {"scope": c.beat_cache_scope, "entries": c.beat_cache or {}})
        cache_args = ["--beat-cache", cache_spec]
    c.call("kinetic-typography/render_kinetic.mjs", beats, c.out / "render", "--per-beat",
           *c.flags("workers", "prores_mov"), *cache_args)
    return {"manifest": c.out / "render/kinetic_manifest.json"}


@module("sfx", {"sfx_root": "dir?", "edits": "file?"}, "plan", requires=("kinetic",), version=2)
def sfx(c):
    plan = c.out / "sfx_plan.json"
    edits = c.params.get("edits")
    c.call("kinetic-sfx/attach_sfx.py", c.upstream["kinetic"]["manifest"], "--plan-out", plan,
           *([] if edits else ["--check-files"]), *c.flags("sfx_root"))
    if edits:
        result = read(plan)
        result["items"] = replace_media(result["items"], Path(edits), c.out, id_field="id", kind="audio",
                                        duration_field="duration_s")
        for row in result["items"]:
            if not Path(row["path"]).is_file():
                raise FileNotFoundError(f"精选音效文件不存在：{row['path']}")
        write(plan, result)
    return {"plan": plan}


@module("icons", {"brief": "file", "min_gap": "seconds?", "tail_guard": "seconds?",
                  "avoid_ranges": "file?", "edits": "file?"}, "placements",
        after=(*TIMELINE, "shots", "namebar", "kinetic"), version=5)
def icons(c):
    target = c.out / "placements.json"
    args = c.flags("min_gap", "tail_guard", "avoid_ranges")
    if "roughcut" in c.upstream:
        args.extend(["--draft", c.upstream["roughcut"]["draft"], "--srt", c.upstream["roughcut"]["srt"]])
    for key in ("shots", "namebar"):
        if key in c.upstream:
            args.extend(["--avoid-ranges", c.upstream[key]["avoid"]])
    if "kinetic" in c.upstream:
        args.extend(["--kinetic-manifest", c.upstream["kinetic"]["manifest"]])
    c.call("hunyuan-icon-gen/cli.py", "compile", c.params["brief"], target, *args)
    if "edits" in c.params:
        result = read(target)
        result["items"] = replace_media(result["items"], Path(c.params["edits"]), c.out,
                                        id_field="concept_id", kind="icon")
        write(target, result)
    return {"placements": target}


@module("compose", {"pack": "bool?", "subtitle_font": "path?", "subtitle_style": "bool?", "theme_config": "file?",
                    "copy_workers": "int?", "icon_auto_generate": "bool?", "icon_workers": "int?",
                    "icon_shared_cache": "path?"}, "draft", requires=("roughcut", "verify"),
        after=("shots", "chapter", "namebar", "icons", "kinetic", "sfx"), version=2)
def compose(c):
    steps = c.upstream
    target = c.out / "draft"
    args = ["--draft", steps["roughcut"]["draft"], "--out-dir", target,
            *c.flags("pack", "copy_workers", "subtitle_font", "icon_workers", "theme_config")]
    if c.params.get("subtitle_style") is False:
        args.append("--no-subtitle-style")
    for key, output, flag in (("shots", "clips", "--empty-shots"), ("chapter", "clips", "--chapter-bar"),
                              ("namebar", "manifest", "--namebar-manifest"), ("kinetic", "manifest", "--kinetic-clips"),
                              ("icons", "placements", "--icon-placements")):
        if key in steps:
            args.extend([flag, steps[key][output]])
    if "icons" in steps:
        args.extend(["--icon-cache-dir", c.workspace / "icons_cache",
                     *c.flags("icon_auto_generate", "icon_shared_cache")])
    if "sfx" in steps:
        args.extend(["--sfx-plan", steps["sfx"]["plan"]])
    c.call("scripts/pipeline_compose.py", *args)
    return {"draft": target / "draft_content.json"}


@module("register", {"batch_dir": "dir", "subject": "text", "episode": "text", "dst": "text",
                     "cover": "file?"}, "entry", requires=("compose", "verify", "roughcut"),
        after=("shots", "kinetic", "sfx"))
def register_progress(c):
    """Register generated work only. Final playback review remains a separate command."""
    if __package__:
        from .draft_compose import update_ledger
    else:
        from draft_compose import update_ledger
    p = c.params
    steps = c.upstream
    sets = [f"draft={steps['compose']['draft']}", f"edit={steps['roughcut']['draft']}"]
    shot_files = []
    if "cover" in p:
        sets.append(f"cover={p['cover']}")
    if "sfx" in steps:
        sets.append(f"sfx={steps['sfx']['plan']}")
    if "kinetic" in steps:
        sets.append(f"hl={steps['kinetic']['manifest']}")
    if "shots" in steps:
        clips = steps["shots"]["clips"]
        sets.append(f"overlay={clips}")
        shot_files = [str(clips.parent / item["path"]) for item in read(clips)]
    row = update_ledger(p["batch_dir"], p["subject"], p["episode"], p["dst"], sets=sets,
                        shots=shot_files, replace_packaging=True, before_commit=c.before_register)
    return {"entry": write(c.out / "execution.log", row)}
