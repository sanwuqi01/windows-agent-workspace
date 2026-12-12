"""Local, single-writer production queue. Never writes a human review."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from graphlib import TopologicalSorter
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from time import perf_counter
import uuid

if __package__:
    from . import presets, render_cache, versions, asset_library, delivery_guard, item_edits, themes, draft_compose
    from .production_modules import Context, REGISTRY, ROOT, catalog, normalize, read
    from .pipeline_compose import READ_ONLY_ROOTS
else:
    import presets
    import render_cache, versions, asset_library, delivery_guard, item_edits, themes, draft_compose
    from production_modules import Context, REGISTRY, ROOT, catalog, normalize, read
    from pipeline_compose import READ_ONLY_ROOTS


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def module_schema():
    """JSON Schema for resolved step parameters, after preset defaults and switches."""
    kinds = {"int": {"type": "integer", "minimum": 1}, "bool": {"type": "boolean"},
             "seconds": {"type": "number", "minimum": 0}}
    properties = {}
    for name, module in REGISTRY.items():
        fields = {key: kinds.get(kind.rstrip("?"), {"type": "string", "minLength": 1})
                  for key, kind in module.inputs.items()}
        if "subtitle_font" in fields:
            fields["subtitle_font"] = {"type": "string"}
        properties[name] = {"type": "object", "properties": fields, "additionalProperties": False,
                            "required": [k for k, v in module.inputs.items() if not v.endswith("?")]}
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
            "properties": properties, "minProperties": 1, "additionalProperties": False,
            "dependentRequired": {name: list(m.requires) for name, m in REGISTRY.items() if m.requires}}


def prepare(path):
    """Validate the whole graph before any step is started."""
    path = Path(path).resolve()
    spec = read(path)
    if (not isinstance(spec, dict) or type(spec.get("schema_version")) is not int
            or spec["schema_version"] != 1 or set(spec) - {"schema_version", "task", "modules", "packaging"}):
        raise ValueError("任务需 schema_version=1、task、modules 和可选 packaging")
    task = spec.get("task")
    if not isinstance(task, str) or not task.strip() or len(task) > 180:
        raise ValueError("需要非空任务标识 task（最多 180 字）")
    selected = spec.get("modules")
    if not isinstance(selected, dict) or not selected or selected.keys() - REGISTRY.keys():
        raise ValueError(f"modules 为空或含未知模块，可用项 {list(REGISTRY)}")
    package = presets.resolve(spec["packaging"], path.parent) if "packaging" in spec else {}
    steps = {}
    disabled = []
    for name, values in selected.items():
        if not isinstance(values, dict):
            raise ValueError(f"{name} 配置须为对象")
        defaults = package.get("modules", {}).get(name, {})
        if defaults.get("enabled") is False:
            disabled.append(name)
            continue
        params = defaults.get("params", {})
        if name == "namebar" and "preset" in values and "style_file" not in values and "style_file" in params:
            raise ValueError("请在 packaging.overrides 中切换人名条模板，避免沿用旧样式文件")
        if "frozen" in spec.get("packaging", {}) and params.keys() & values.keys():
            raise ValueError("冻结方案不允许覆盖已冻结的参数")
        steps[name] = normalize(name, {**params, **values}, path.parent)
    if "register" in steps:
        batch = Path(steps["register"]["batch_dir"])
        if any(batch.is_relative_to(p.resolve()) for p in READ_ONLY_ROOTS):
            raise ValueError("不能向原素材或备份目录登记")
        dst = steps["register"]["dst"]
        if Path(dst).name != dst or Path(dst).suffix.lower() not in {".mov", ".mp4"}:
            raise ValueError("register.dst 必须是本批次内视频文件名")
    if not steps:
        raise ValueError("没有启用的模块")
    if "chapter" in steps and "srt" not in steps["chapter"] and "roughcut" not in steps:
        raise ValueError("chapter 需要 srt 或 roughcut")
    graph = {}
    for name in steps:
        module = REGISTRY[name]
        missing = set(module.requires) - steps.keys()
        if missing:
            raise ValueError(f"{name} 缺少依赖 {sorted(missing)}")
        graph[name] = list(module.requires) + [key for key in module.after if key in steps]
    order = list(TopologicalSorter(graph).static_order())
    return {"task": task, "source": str(path), "preset": package.get("preset"), "disabled": disabled,
            "steps": steps, "dependencies": graph, "order": order,
            **({"theme": package["theme"]} if "theme" in package else {})}


def references(kind, path):
    """Track the data behind manifests, including same-name media replacements."""
    if kind == "draft":
        media = read(path)["materials"]
        for group in ("videos", "audios"):
            for row in media.get(group, []):
                yield row.get("path") or row["local_path"]
    elif kind == "plan_inputs":
        for cut in read(path)["cuts"]:
            for field in ("asr_primary", "asr_secondary", "captions_json"):
                if cut.get(field):
                    yield cut[field]
    elif kind in ("clips", "kinetic", "sfx"):
        data = read(path)
        for item in data if isinstance(data, list) else data["items" if kind == "sfx" else "clips"]:
            yield item["path"]
            if kind == "kinetic" and item.get("keyframe_png"):
                yield item["keyframe_png"]
    elif kind == "namebar":
        for item in read(path)["items"]:
            yield item["png"]
    elif kind == "item_edits":
        yield from item_edits.read_replacements(path).values()
    elif kind == "placements":
        for row in read(path)["items"]:
            if row.get("source"):
                yield row["source"]
    elif kind == "inventory":
        yield from read(path)


class Files:
    def __init__(self):
        self.memo = {}

    def sha(self, path):
        st = path.stat()
        if not path.is_file() or not st.st_size:
            raise ValueError(f"文件无效或为空 {path}")
        key = (str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
        if key not in self.memo:
            h = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    h.update(block)
            self.memo[key] = h.hexdigest()
        return self.memo[key]

    def fingerprint(self, paths, *, within=None):
        result = {}
        for key, (value, kind) in paths.items():
            path = Path(value)
            if within is not None:
                render_cache.check_artifact(path, within)
            result[key] = {"path": str(path), "sha256": self.sha(path)}
            refs = {}
            for item in references(kind, path):
                ref = path.parent / item
                if within is not None:
                    render_cache.check_artifact(ref, within)
                ref = ref.resolve()
                refs[str(ref)] = self.sha(ref)
            if refs:
                result[key]["references"] = refs
        return result

    def inputs(self, name, params):
        paths = {}
        for key, value in params.items():
            kind = REGISTRY[name].inputs[key].rstrip("?")
            if kind == "file":
                paths[key] = (value, {"plan": "plan_inputs", "draft": "draft", "clips": "clips", "edits": "item_edits"}.get(key))
            elif kind == "dir":
                folder = Path(value)
                if not folder.is_dir():
                    raise FileNotFoundError(f"缺少目录 {folder}")
                if key == "source":
                    for item in folder.iterdir():
                        if item.is_file() and item.suffix.lower() in (".mp4", ".mov", ".docx"):
                            paths[item.name] = (item, None)
                elif key == "batch_dir":
                    paths["dst"] = (folder / params["dst"], None)
            elif key == "subtitle_font" and Path(value).is_file():
                paths[key] = (value, None)
        if name == "shots" and "edits" in params:
            edits = item_edits.read_replacements(Path(params["edits"]))
            clips = Path(params["clips"])
            paths["clips"] = (clips, None)
            for i, row in enumerate(read(clips)):
                if row.get("id") not in edits:
                    paths[f"source.{i}"] = (clips.parent / row["path"], None)
        if name == "roughcut":
            meta = Path(params["draft"]).with_name("draft_meta_info.json")
            if meta.exists():
                if not isinstance(read(meta), dict):
                    raise ValueError("草稿元数据必须是对象")
                paths["draft_meta_info"] = (meta, None)
        return self.fingerprint(paths)

    def outputs(self, name, outputs, *, within=None):
        if set(outputs) != set(REGISTRY[name].outputs):
            raise ValueError(f"{name} 返回的产物与模块约定不一致")
        kinds = {"draft": "draft", "clips": "clips", "manifest": name, "inventory": "inventory", "plan": name, "placements": "placements"}
        result = self.fingerprint({key: (path, kinds.get(key)) for key, path in outputs.items()}, within=within)
        if name == "compose":
            draft = Path(outputs["draft"])
            companions = {}
            for filename in ("draft_info.json", "workbench_timeline.json", "draft_meta_info.json"):
                companion = draft.with_name(filename)
                if filename == "draft_meta_info.json" and not companion.exists():
                    continue
                companions[filename] = self.sha(companion)
                if filename == "draft_info.json":
                    if companions[filename] != result["draft"]["sha256"]:
                        raise ValueError("draft_info.json 与主草稿不一致")
                elif not isinstance(read(companion), dict):
                    raise ValueError(f"损坏的草稿附件 {filename}")
            result["draft"]["companions"] = companions
        return result


@contextmanager
def writer(root):
    root = Path(root).resolve()
    if any(root.is_relative_to(p.resolve()) for p in (ROOT, *READ_ONLY_ROOTS)):
        raise ValueError("任务状态和产物应放在代码库、原素材及备份目录外")
    root.mkdir(parents=True, exist_ok=True)
    with draft_compose.exclusive_file(root / ".writer", "工作区有任务正在写入"):
        with closing(sqlite3.connect(root / "production.sqlite3", isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs(
                    id INTEGER PRIMARY KEY, task TEXT, created TEXT, status TEXT, plan TEXT, steps TEXT);
                CREATE INDEX IF NOT EXISTS task_runs ON runs(task,id);
            """)
            render_cache.initialize(db)
            versions.initialize(db)
            asset_library.initialize(db)
            db.execute("UPDATE runs SET status='interrupted' WHERE status='running'")
            yield db


def previous(db, task):
    # An interrupted retry may not have reached every previously completed branch.
    result = {}
    for row in db.execute("SELECT status,steps FROM runs WHERE task=? ORDER BY id DESC", (task,)):
        for name, step in json.loads(row["steps"]).items():
            if step["status"] != "pending":
                result.setdefault(name, step)
        if row["status"] != "interrupted":
            break
    return result


def status(root, task=None, history=False):
    path = Path(root).resolve() / "production.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        query, args = "SELECT * FROM runs", []
        if task:
            query += " WHERE task=?"
            args.append(task)
        if not history:
            query += " AND " if task else " WHERE "
            query += "id IN (SELECT max(id) FROM runs GROUP BY task)"
        rows = []
        for row in db.execute(query + " ORDER BY id DESC", args):
            data = dict(row)
            data.update(steps=json.loads(data["steps"]), plan=json.loads(data["plan"]))
            rows.append(data)
        return rows


def reusable(files, name, old, signature, *, within=None):
    if old.get("status") != "done" or old.get("signature") != signature:
        return False
    try:
        return files.outputs(name, old["outputs"], within=within) == old["evidence"]
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        return False


def check_workspace(root, plan):
    root = Path(root).resolve()
    workspace = root / digest(plan["task"])
    if workspace.resolve() != workspace:
        raise ValueError("任务目录不能通过链接重定向")
    for p in plan["steps"].values():
        if "source" in p and root.is_relative_to(Path(p["source"])):
            raise ValueError("工作区不能位于入库源目录内")
        if "draft" in p and root.is_relative_to(Path(p["draft"]).parent):
            raise ValueError("工作区不能位于源草稿目录内")
    return workspace


def apply_theme(plan, workspace):
    if not plan.get("theme"):
        return plan
    plan = deepcopy(plan)
    steps = plan["steps"]
    base = {"chapter_path": steps.get("chapter", {}).get("style"),
            "namebar_path": steps.get("namebar", {}).get("style_file")}
    if "namebar" in steps and not base["namebar_path"]:
        params = steps["namebar"]
        style = params.get("preset") or read(params["spec"]).get("preset") or read(ROOT / "namebar/tokens.json")["default_preset"]
        if style not in {p.stem for p in (ROOT / "namebar/styles").glob("*.json")}:
            raise ValueError("主题需要一个可用的人名条样式文件")
        base["namebar_path"] = str(ROOT / "namebar/styles" / (style + ".json"))
    files = Files()
    key = digest([plan["theme"]["sha256"], {k: [v, files.sha(Path(v))] for k, v in base.items() if v}])
    directory = workspace / ".themes" / key
    if directory.resolve() != directory:
        raise ValueError("主题目录不能重定向")
    values = themes.materialize(plan["theme"], directory, **base)
    for name, field, key in (("chapter", "style", "chapter_style"), ("namebar", "style_file", "namebar_style"),
                             ("compose", "theme_config", "theme_config"), ("kinetic", "accent_color", "kinetic_accent")):
        if name in steps and key in values:
            steps[name][field] = str(values[key])
    return plan


def signature_for(files, name, params, upstream, states):
    inputs = files.inputs(name, params)
    if name in render_cache.MODULES:
        inputs["renderer"] = render_cache.dependencies(files, name, params, upstream)
        signature = digest(render_cache.signature(name, REGISTRY[name].version, params, inputs))
    else:
        signature = digest([REGISTRY[name].version, params, inputs,
                            {dep: states[dep]["attempt"] for dep in upstream}])
    return inputs, signature


def candidate_for(db, task, workspace, name, old, signature, files):
    candidate = old.get(name, {})
    within = None
    if name in render_cache.MODULES:
        candidate = render_cache.lookup(db, task, name, signature)
        within = render_cache.attempt_directory(workspace, name, candidate)
        if within is None:
            return None
    if reusable(files, name, candidate, signature, within=within):
        return candidate


def execute(db, root, plan, force=None, *, on_progress=None, from_version=None):
    task = plan["task"]
    current, locked = versions.head(db, task)
    if locked:
        raise ValueError("当前工作版本已锁定，解锁后才能制作")
    old = versions.version(db, task, from_version)["steps"] if from_version else previous(db, task)
    if current and not from_version:
        last = db.execute("SELECT id FROM runs WHERE task=? AND status='generated' ORDER BY id DESC LIMIT 1", (task,)).fetchone()
        if last and current != last["id"]:
            old = versions.version(db, task, current)["steps"]
    if force and force not in plan["steps"]:
        raise ValueError(f"重跑模块未启用 {force}")
    workspace = check_workspace(root, plan)
    plan = apply_theme(plan, workspace)
    states = {name: {"status": "pending"} for name in plan["order"]}
    run_id = db.execute("INSERT INTO runs(task,created,status,plan,steps) VALUES(?,?,?,?,?)",
                        (task, datetime.now(timezone.utc).isoformat(), "running", encode(plan), encode(states))).lastrowid

    def save(state="running", rendered=None, *, notify=True):
        payload = encode(states)
        update = "UPDATE runs SET steps=?,status=? WHERE id=?"
        if rendered is None:
            db.execute(update, (payload, state, run_id))
        else:
            db.execute("SAVEPOINT cache_render")
            try:
                db.execute(update, (payload, state, run_id))
                render_cache.remember(db, task, rendered, states[rendered]["signature"], run_id)
                if rendered == "kinetic":
                    render_cache.remember_beats(db, task, scope, states[rendered])
            except BaseException:
                db.execute("ROLLBACK TO cache_render")
                raise
            finally:
                db.execute("RELEASE cache_render")
        if notify and on_progress is not None:
            on_progress({"id": run_id, "task": task, "status": state, "steps": json.loads(payload)})

    files = Files()
    for name in plan["order"]:
        started = perf_counter()
        deps = plan["dependencies"][name]
        waiting = [dep for dep in deps if states[dep]["status"] != "done"]
        if waiting:
            states[name] = {"status": "blocked", "dependencies": waiting, "reused": False,
                            "elapsed_ms": round((perf_counter() - started) * 1000, 3)}
            save()
            continue
        params = plan["steps"][name]
        state = states[name]
        state["reused"] = False
        upstream = {dep: {k: Path(v) for k, v in states[dep]["outputs"].items()} for dep in deps}
        cached_render = name in render_cache.MODULES

        def check_delivery():
            delivery_guard.verify(plan, states, files, name)
            if name == "register":
                if files.inputs(name, params) != inputs:
                    raise ValueError("待登记的目标文件已发生变化")
                if name != force:
                    try:
                        return delivery_guard.check_ledger(db, task, params, files)
                    except (OSError, ValueError, KeyError):
                        state["conflict"] = True
                        raise

        rendered = None
        try:
            inputs, signature = signature_for(files, name, params, upstream, states)
            if name != force:
                candidate = candidate_for(db, task, workspace, name, old, signature, files)
                if candidate:
                    if name == "compose":
                        check_delivery()
                    if name == "register" and check_delivery() != candidate["attempt"]:
                        candidate = None
                if candidate:
                    states[name] = {**candidate, "reused": True,
                                    "elapsed_ms": round((perf_counter() - started) * 1000, 3)}
                    save()
                    continue
            attempt = uuid.uuid4().hex
            out = workspace / name / attempt
            if out.resolve() != out:
                raise ValueError("步骤目录不能通过链接重定向")
            out.mkdir(parents=True)
            state.update(status="running", signature=signature, attempt=attempt, directory=str(out),
                         inputs=inputs, elapsed_ms=round((perf_counter() - started) * 1000, 3))
            save()
            scope = render_cache.beat_scope(inputs["renderer"]) if name == "kinetic" else None
            beats = render_cache.lookup_beats(db, task, scope, workspace) if scope and name != force else {}
            if name in ("compose", "register"):
                check_delivery()
            outputs = REGISTRY[name].run(Context(out, params, upstream, workspace, beat_cache_scope=scope,
                                                beat_cache=beats, before_register=check_delivery,
                                                render_settings=inputs.get("renderer", {}).get("settings")))
            if name == "compose":
                check_delivery()
            evidence = files.outputs(name, outputs, within=out if cached_render else None)
            if signature_for(files, name, params, upstream, states)[0] != inputs:
                raise ValueError("执行期间输入变化，需重新运行")
            state.update(status="done", outputs={k: str(v) for k, v in outputs.items()}, evidence=evidence)
            if cached_render:
                rendered = name
        except FileNotFoundError as exc:
            state.update(status="waiting" if "attempt" not in state else "failed", error=str(exc))
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, IndexError, AttributeError) as exc:
            state.update(status="failed", error=str(exc))
        state["elapsed_ms"] = round((perf_counter() - started) * 1000, 3)
        save(rendered=rendered)

    flags = {s["status"] for s in states.values()}
    result = "failed" if "failed" in flags else "waiting" if flags != {"done"} else "generated"
    db.execute("SAVEPOINT finish_run")
    try:
        if result == "generated":
            try:
                asset_library.record_run(db, task, run_id, states, file_sha=files.sha)
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
                print(f"素材索引未完成，可重建：{exc}", file=sys.stderr)
            versions.select(db, task, run_id)
        save(result, notify=False)
    except BaseException:
        db.execute("ROLLBACK TO finish_run")
        raise
    finally:
        db.execute("RELEASE finish_run")
    final = {"id": run_id, "task": task, "status": result, "steps": states}
    if on_progress is not None:
        on_progress(deepcopy(final))
    return final


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("modules")
    commands.add_parser("schema")
    commands.add_parser("plan").add_argument("recipe", type=Path)
    check = commands.add_parser("preflight")
    check.add_argument("--root", type=Path, required=True)
    check.add_argument("recipe", type=Path)
    check.add_argument("--module")
    for action in ("versions", "restore", "lock", "unlock", "label", "compare"):
        cmd = commands.add_parser(action)
        cmd.add_argument("--root", type=Path, required=True)
        cmd.add_argument("--task", required=True)
        if action != "versions":
            cmd.add_argument("version", type=int)
        if action == "label":
            cmd.add_argument("label")
        if action == "compare":
            cmd.add_argument("other", type=int)
    for action in ("run", "resume", "rerun", "batch", "status"):
        cmd = commands.add_parser(action)
        cmd.add_argument("--root", type=Path, required=True)
        if action == "status":
            cmd.add_argument("--task")
            cmd.add_argument("--history", action="store_true")
        else:
            cmd.add_argument("recipes", type=Path, nargs="+" if action == "batch" else 1)
            if action != "batch":
                cmd.add_argument("--from-version", type=int)
            if action == "rerun":
                cmd.add_argument("--module", required=True)
    args = parser.parse_args(argv)
    code = 0
    try:
        if args.command == "modules":
            result = catalog()
        elif args.command == "schema":
            result = module_schema()
        elif args.command == "plan":
            result = prepare(args.recipe)
        elif args.command == "preflight":
            if __package__:
                from . import preflight
            else:
                import preflight
            result = preflight.inspect(args.root, prepare(args.recipe), args.module)
            code = 0 if result["ok"] else 1
        elif args.command in ("versions", "restore", "lock", "unlock", "label", "compare"):
            with writer(args.root) as db:
                if args.command == "compare":
                    result = versions.compare(db, args.task, args.version, args.other)
                else:
                    if args.command != "versions":
                        versions.change(db, args.task, args.command, args.version, Files(), getattr(args, "label", None))
                    result = versions.summary(db, args.task, Files())
        elif args.command == "status":
            result = status(args.root, args.task, args.history)
        else:
            plans = [prepare(path) for path in args.recipes]
            if len({p["task"] for p in plans}) != len(plans):
                raise ValueError("同批 task 必须唯一")
            for plan in plans:
                check_workspace(args.root, plan)
            with writer(args.root) as db:
                result = [execute(db, args.root, plan, getattr(args, "module", None),
                                  from_version=getattr(args, "from_version", None)) for plan in plans]
            if any(row["status"] != "generated" for row in result):
                code = 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return code
    except (ValueError, TypeError, OSError, RuntimeError, sqlite3.Error, KeyError) as exc:
        print(f"PRODUCTION_ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
