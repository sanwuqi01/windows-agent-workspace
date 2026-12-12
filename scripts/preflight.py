"""Read-only planning against a node's actual inputs, environment and verified cache."""
from __future__ import annotations

from contextlib import closing
from importlib import import_module
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile

if __package__:
    from . import production as prod, timeline, verify_cut_semantics
    from .pipeline_compose import _step_modules
else:
    import production as prod, timeline, verify_cut_semantics
    from pipeline_compose import _step_modules


def capabilities(root):
    location = Path(root).resolve()
    while not location.exists() and location.parent != location:
        location = location.parent
    return {"python": sys.version.split()[0], "platform": sys.platform,
            "node": bool(shutil.which("node")), "ffmpeg": bool(shutil.which(os.getenv("FFMPEG_BIN", "ffmpeg"))),
            "ffprobe": bool(shutil.which(os.getenv("FFPROBE_BIN", "ffprobe"))),
            "disk_free_bytes": shutil.disk_usage(location).free, "writable": os.access(location, os.W_OK)}


def inspect(root, plan, force=None):
    workspace = prod.check_workspace(root, plan)
    if any(Path(root).resolve().is_relative_to(p.resolve()) for p in (prod.ROOT, *prod.READ_ONLY_ROOTS)):
        raise ValueError("运行目录受保护")
    if force and force not in plan["steps"]:
        raise ValueError("指定模块未启用")
    path = Path(root).resolve() / "production.sqlite3"
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) if path.exists() else sqlite3.connect(":memory:")
    with closing(connection) as db, tempfile.TemporaryDirectory() as tmp:
        db.row_factory = sqlite3.Row
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        old = prod.previous(db, plan["task"]) if "runs" in tables else {}
        locked = False
        if "version_heads" in tables:
            current, locked = prod.versions.head(db, plan["task"])
            if current and current != db.execute("SELECT max(id) FROM runs WHERE task=? AND status='generated'",
                                                 (plan["task"],)).fetchone()[0]:
                old = prod.versions.version(db, plan["task"], current)["steps"]
        if plan.get("theme"):
            # Generate only in a disposable directory. Reuse identical, previously materialized files.
            plan = prod.apply_theme(plan, Path(tmp).resolve())
            for name, field in (("chapter", "style"), ("namebar", "style_file"), ("compose", "theme_config")):
                value = plan["steps"].get(name, {}).get(field)
                if value and Path(value).is_relative_to(Path(tmp).resolve()):
                    actual = workspace / Path(value).relative_to(Path(tmp).resolve())
                    if actual.is_file() and actual.read_bytes() == Path(value).read_bytes():
                        plan["steps"][name][field] = str(actual)
        return _plan(db, plan, old, workspace, tables, force, locked)


def _plan(db, plan, old, workspace, tables, force, locked):
    caps = capabilities(workspace)
    checks, steps, states = [], {}, {}
    files = prod.Files()
    selected = plan["steps"]
    def check(label, state, detail):
        checks.append({"name": label, "status": state, "detail": str(detail)[:400]})

    check("工作目录", "block" if locked or not caps["writable"] else "ok",
          "工作版本已锁定" if locked else f"可用空间 {caps['disk_free_bytes']/2**30:.1f} GB")
    check("Python", "ok", caps["python"])
    for tool, needed in (("node", {"storyboard", "kinetic"}), ("ffmpeg", {"kinetic", "chapter", "intake"}),
                         ("ffprobe", {k for k in ("sfx", "shots") if selected.get(k, {}).get("edits")})):
        if needed & selected.keys():
            check(tool, "ok" if caps[tool] else "block", "可用" if caps[tool] else "未找到")
    if "compose" in selected:
        try:
            prod.draft_compose.assert_jianying_closed()
            check("剪映进程", "ok" if os.name == "nt" else "review",
                  "剪映已退出" if os.name == "nt" else "仅 Windows 节点可核对剪映")
        except (RuntimeError, OSError) as exc:
            check("剪映进程", "block", exc)
        compose = selected["compose"]
        font = compose.get("subtitle_font", prod.draft_compose._DEFAULT_SUBTITLE_FONT_PATH)
        if font and compose.get("subtitle_style", True):
            check("字幕字体", "ok" if Path(font).is_file() else "review", font)
    estimated_icons = 0
    icon_plan = None
    for name in plan["order"]:
        params = selected[name]
        deps = plan["dependencies"][name]
        try:
            files.inputs(name, params)
            if name == "verify":
                path = Path(params["plan"])
                receipt = verify_cut_semantics.verify_plan(path)
                if receipt["fails"]:
                    raise ValueError("语义计划未通过，需核对转写和字幕")
                prod.delivery_guard.verify_episode(plan, path, receipt)
                if receipt["notes"]:
                    check("语义核验", "review", f"有 {len(receipt['notes'])} 项需复听")
            if name == "roughcut":
                result = prod.draft_compose.verify_draft(params["draft"])
                if not result["ok"]:
                    raise ValueError("、".join(result["problems"]))
            if name == "icons":
                with _step_modules() as namespace:
                    planner = import_module(f"{namespace}.hunyuan-icon-gen.plan_icons")
                    options = {f"{key}_s": params[key] for key in ("min_gap", "tail_guard") if key in params}
                    if "avoid_ranges" in params:
                        options["avoid_ranges"] = planner.read_plan_json(Path(params["avoid_ranges"]))
                    if "roughcut" in selected:
                        options["draft"] = prod.read(selected["roughcut"]["draft"])
                        options["srt"] = Path(selected["roughcut"]["srt"])
                    icon_plan = planner.compile_icon_brief(planner.read_plan_json(Path(params["brief"])), **options)
                if selected.get("compose", {}).get("icon_auto_generate"):
                    estimated_icons = len(icon_plan["items"])
            if name == "sfx" and "sfx_root" not in params:
                check("音效库", "review", "按动效清单核对节点默认音效库")
            if name == "register" and name != force:
                prod.delivery_guard.check_ledger(db if "runs" in tables else None, plan["task"], params, files)
            upstream = {key: {k: Path(v) for k, v in states[key]["outputs"].items()} for key in deps if key in states}
            if "roughcut" in deps and "roughcut" not in upstream and "roughcut" in selected:
                upstream["roughcut"] = {k: Path(v) for k, v in selected["roughcut"].items()}
            changed = [key for key in deps if key not in states]
            if any(steps[key]["action"] == "blocked" for key in deps):
                steps[name] = {"action": "blocked", "reason": "上游阻塞 " + "、".join(changed)}
                continue
            cached = name in prod.render_cache.MODULES
            candidate = None
            if cached or not changed:
                _, sig = prod.signature_for(files, name, params, upstream, states)
                if name != force and (not cached or "render_cache" in tables):
                    candidate = prod.candidate_for(db, plan["task"], workspace, name, old, sig, files)
            if candidate:
                states[name] = candidate
                steps[name] = {"action": "reuse", "reason": "输入和产物校验通过"}
            else:
                reason = "指定返工" if force == name else "上游变化 " + "、".join(changed) if changed else "无有效缓存"
                steps[name] = {"action": "run", "reason": reason}
        except (ValueError, RuntimeError, KeyError, TypeError, OSError, IndexError, AttributeError) as exc:
            steps[name] = {"action": "blocked", "reason": str(exc)[:400]}
            check(name, "block", exc)
    if "storyboard" in selected:
        check("筷子", "review", "仅规划，需在生产机单独探测 Edge 并确认生成")
    if "compose" in states:
        estimated_icons = 0
    if estimated_icons:
        check("图标生成", "review", f"最多 {estimated_icons} 个，实际调用受缓存和本地替换影响")
    report = None
    if "roughcut" in selected:
        try:
            report = timeline.analyze(prod.read(selected["roughcut"]["draft"]),
                                      empty_shots=selected.get("shots", {}).get("clips"),
                                      icon_placements=icon_plan,
                                      theme=plan.get("theme"))
            if not report["ok"]:
                check("时间轴", "block", [r for r in report["issues"] if r["severity"] == "block"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            check("时间轴", "block", exc)
    return {"ok": not any(c["status"] == "block" for c in checks), "task": plan["task"], "checks": checks,
            "steps": steps, "disabled": plan["disabled"], "timeline": report, "capabilities": caps,
            "estimated_ai": {"icons_upper_bound": estimated_icons, "kuaizi_submissions": 0}}
