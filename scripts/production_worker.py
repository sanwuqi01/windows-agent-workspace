"""Pull jobs for one configured node. Media and the production database stay local."""
from __future__ import annotations

import argparse
from contextlib import closing
import platform
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time

import httpx

if __package__:
    from . import production, preflight
else:
    import production, preflight


def read_config(path):
    path = path.resolve()
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", data["node"]):
        raise ValueError("节点 ID 无效")
    projects = {}
    for name, spec in data["projects"].items():
        root = (path.parent / spec["root"]).resolve()
        if any(root.is_relative_to(p.resolve()) for p in (production.ROOT, *production.READ_ONLY_ROOTS)):
            raise ValueError(f"项目 {name} 的运行目录受保护")
        if any(root == v["root"] for v in projects.values()):
            raise ValueError("每个项目须使用独立运行目录")
        recipes = [(path.parent / f).resolve() for f in spec["recipes"]]
        projects[name] = {"root": root, "recipes": recipes}
    if not projects:
        raise ValueError("节点未配置项目")
    return data["node"], projects


def revision(plan):
    files, styles = production.Files(), {}
    for name, params in plan["steps"].items():
        for field in ("style", "style_file", "theme_config", "font_heavy", "font_regular", "subtitle_font"):
            path = params.get(field)
            if path:
                styles[name, field] = files.sha(Path(path)) if Path(path).is_file() else None
    if "namebar" in plan["steps"] and not plan["steps"]["namebar"].get("style_file"):
        # A doctor spec can select the layout at run time. Pin the available layouts as a group.
        for path in (production.ROOT / "namebar/styles").glob("*.json"):
            styles["namebar", path.name] = files.sha(path)
    return production.digest([plan, sorted(styles.items()), {n: production.REGISTRY[n].version for n in plan["order"]}])


def binding(root):
    return production.digest([platform.node(), os.path.normcase(str(Path(root).resolve()))])


def details(db, task):
    history = production.versions.summary(db, task, production.Files())
    result = {"history": history, "library": production.asset_library.summary(db, task, selected_run=history["current"])}
    if history["current"]:
        current = production.versions.version(db, task, history["current"])
        result["current_steps"] = snapshot(current)["steps"]
        draft = current["steps"].get("compose", {}).get("outputs", {}).get("draft")
        if draft:
            timeline = Path(draft).with_name("workbench_timeline.json")
            proof = current["steps"]["compose"]["evidence"]["draft"]
            if timeline.is_file() and production.Files().sha(timeline) == proof.get("companions", {}).get(timeline.name):
                result["timeline"] = production.read(timeline)
            else:
                result["warning"] = "时间轴缺失或已更改，请续跑重新生成。"
    return result


def snapshot(progress):
    """Exclude raw business inputs, logs and checksums from the central queue."""
    keys = ("status", "elapsed_ms", "reused", "outputs", "dependencies", "attempt")
    steps = {}
    for name, step in progress["steps"].items():
        item = {k: step[k] for k in keys if k in step}
        if step.get("error"):
            item["error"] = step["error"].splitlines()[0][:512]
        steps[name] = item
    return {"id": progress["id"], "status": progress["status"], "steps": steps}


class Worker:
    def __init__(self, client, node, projects):
        self.client = client
        self.base = "/worker/" + node
        self.projects = projects
        self.recipes = {}

    def request(self, method, path, body=None):
        response = self.client.request(method, self.base + path, json=body)
        response.raise_for_status()
        return response.json()

    def publish(self):
        catalog, recipes = {}, {}
        for project, spec in self.projects.items():
            catalog[project] = {}
            for path in spec["recipes"]:
                try:
                    plan = production.prepare(path)
                    production.check_workspace(spec["root"], plan)
                    rev = revision(plan)
                except (ValueError, OSError, KeyError, TypeError) as exc:
                    print(f"未发布 {path}，{exc}", file=sys.stderr)
                    continue
                name = plan["task"]
                if name in catalog[project]:
                    raise ValueError(f"同项目内 task 重复 {project}/{name}")
                preset = plan.get("preset")
                catalog[project][name] = {"revision": rev, "order": plan["order"],
                                          "workspace": binding(spec["root"]),
                                          "capabilities": preflight.capabilities(spec["root"]),
                                          "theme": (plan.get("theme") or {}).get("id"),
                                          "auto_generate": bool(plan["steps"].get("compose", {}).get("icon_auto_generate")),
                                          "preset": f"{preset['id']}@{preset['version']}" if preset else None}
                recipes[project, name] = path
        self.request("PUT", "/catalog", {"projects": catalog})
        self.recipes = recipes

    def send(self, job, progress=None):
        self.request("POST", f"/jobs/{job['id']}", {"lease": job["lease"], "progress": progress})

    def recover(self):
        # Run explicitly after stopping the old worker. No re-execution of paid steps.
        active = self.request("GET", "/active")
        if not active:
            return None
        root = self.projects[active["project"]]["root"]
        if active.get("workspace") != binding(root):
            raise RuntimeError("原执行工作区与当前节点配置不一致，不能恢复或中断任务")
        with production.writer(root):
            pending = root / f".report-{active['id']}.json"
            if pending.is_file():
                result = json.loads(pending.read_text(encoding="utf-8"))
                self.send(active, result)
                pending.unlink()
                return result["status"]
            return self.request("POST", f"/jobs/{active['id']}/recover",
                                {"lease": active["lease"]})["status"]

    def process(self, job):
        root = self.projects[job["project"]]["root"]
        path = self.recipes.get((job["project"], job["name"]))
        stop = threading.Event()

        def notify(data=None):
            try:
                self.send(job, data)
            except httpx.HTTPError as exc:
                print(f"临时进度上报失败 {exc}", file=sys.stderr)

        def heartbeat():
            while not stop.wait(10):
                notify()

        def progress(data):
            if data["status"] == "running":
                notify(snapshot(data))

        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        try:
            if job.get("workspace") != binding(root):
                raise ValueError("排队后执行工作区已切换，请重新发布任务")
            if not path:
                raise ValueError("任务已从节点配置移除")
            plan = production.prepare(path)
            if revision(plan) != job["revision"]:
                raise ValueError("任务配置在排队后发生变化，请确认新版再提交")
            production.check_workspace(root, plan)
            action, task = job["action"], plan["task"]
            pending = None
            if action == "preflight":
                report = preflight.inspect(root, plan, job["module"])
                extra = {}
                db_path = root / "production.sqlite3"
                if db_path.exists():
                    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
                        db.row_factory = sqlite3.Row
                        if db.execute("SELECT 1 FROM sqlite_master WHERE name='version_heads'").fetchone():
                            extra = details(db, task)
                result = {"status": "inspected", "steps": {}, "details": {**extra, "preflight": report}}
            else:
                with production.writer(root) as db:
                    if action in ("restore", "lock", "unlock", "label"):
                        production.versions.change(db, task, action, job["version_id"], production.Files(), job["label"])
                        result = {"status": "updated", "steps": {}}
                    else:
                        data = production.execute(db, root, plan, job["module"], on_progress=progress,
                                                  from_version=job.get("version_id"))
                        result = snapshot(data)
                    try:
                        result["details"] = details(db, task)
                    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
                        result["details"] = {"warning": str(exc)[:512]}
                    pending = root / f".report-{job['id']}.json"
                    tmp = pending.with_suffix(".tmp")
                    tmp.write_text(production.encode(result), encoding="utf-8")
                    os.replace(tmp, pending)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error) as exc:
            result = {"status": "failed", "error": str(exc)[:512]}
            pending = None
        finally:
            stop.set()
            thread.join()
        for delay in (0, 1, 3):
            if delay:
                time.sleep(delay)
            try:
                self.send(job, result)
                if pending:
                    pending.unlink(missing_ok=True)
                return result
            except httpx.HTTPError:
                if delay == 3:
                    raise

    def once(self):
        job = self.request("POST", "/claim")
        return self.process(job) if job else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--port", type=int, default=8765)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--once", action="store_true")
    modes.add_argument("--publish", action="store_true")
    modes.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    node, projects = read_config(args.config)
    credential = os.environ.get("WORKBENCH_NODE_TOKEN")
    if not credential:
        parser.error("缺少 WORKBENCH_NODE_TOKEN")
    # Do not pass coordinator or worker credentials to renderers.
    os.environ.pop("WORKBENCH_NODE_TOKEN", None)
    os.environ.pop("WORKBENCH_TOKEN", None)
    with httpx.Client(base_url=f"http://127.0.0.1:{args.port}", trust_env=False, timeout=10,
                      headers={"Authorization": "Bearer " + credential}) as client:
        worker = Worker(client, node, projects)
        if args.recover:
            print(worker.recover() or "无待恢复任务")
            return 0
        next_publish = 0
        while True:
            try:
                if time.monotonic() >= next_publish:
                    worker.publish()
                    next_publish = time.monotonic() + 30
                if args.publish:
                    return 0
                result = worker.once()
                if args.once:
                    print(json.dumps(result, ensure_ascii=False))
                    return int(bool(result and result["status"] not in ("generated", "updated", "inspected")))
                if result is None:
                    time.sleep(3)
            except httpx.TransportError as exc:
                if args.once or args.publish:
                    raise
                # After an ambiguous claim or final report never poll forever behind our own job.
                try:
                    active = worker.request("GET", "/active")
                except httpx.TransportError:
                    active = None
                if active:
                    raise RuntimeError(f"节点有未结任务 {active['id']}，核对原进程后使用 --recover") from exc
                print(f"连接中断 {exc}，检查节点活动任务后可用 --recover 补报", file=sys.stderr)
                time.sleep(5)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, RuntimeError, KeyError, httpx.HTTPError) as error:
        sys.exit(str(error))
