"""Local production coordinator. Serve through loopback, including SSH-forwarded connections."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import json
import os
from pathlib import Path
import re
import secrets
import time
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

if __package__:
    from . import dispatch, production, presets
else:
    import dispatch, production, presets


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Task(Body):
    project: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=180)


class Recipe(Body):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    order: list[str]
    preset: str | None = None
    theme: str | None = None
    workspace: str = Field(pattern=r"^[0-9a-f]{64}$")
    capabilities: dict = Field(default_factory=dict)
    auto_generate: bool = False


class Action(Body):
    action: Literal["run", "resume", "rerun", "preflight", "restore", "lock", "unlock", "label"]
    priority: int = Field(default=0, ge=0, le=9)
    ttl: int | None = Field(None, ge=1, le=604800)
    module: str | None = None
    version_id: int | None = Field(None, ge=1)
    label: str | None = Field(None, min_length=1, max_length=80)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class Catalog(Body):
    projects: dict[str, dict[str, Recipe]]


class Progress(Body):
    status: Literal["running", "waiting", "failed", "generated", "inspected", "updated"]
    id: int | None = None
    steps: dict[str, dict] = Field(default_factory=dict)
    error: str | None = None
    details: dict | None = None


class Report(Body):
    lease: str = Field(pattern=r"^[0-9a-f]{48}$")
    progress: Progress | None = None


def token(env):
    value = os.environ.get(env, "")
    if len(value) < 24 or not value.isascii() or re.search(r"\s", value):
        raise ValueError(f"请设置 {env}，至少 24 位无空白 ASCII 字符")
    return value


def make_app(state: Path, nodes: dict):
    state = state.resolve()
    if any(state.is_relative_to(p.resolve()) for p in (production.ROOT, *production.READ_ONLY_ROOTS)):
        raise ValueError("调度库必须在代码、原素材及备份目录外")
    admin_key = token("WORKBENCH_TOKEN")
    routes, keys = {}, {}
    if not isinstance(nodes, dict) or not nodes:
        raise ValueError("至少配置一个执行节点")
    for node, config in nodes.items():
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", node):
            raise ValueError("无效节点 ID")
        key = token(config["token_env"])
        if key in [admin_key, *keys.values()]:
            raise ValueError("操作端和各节点须使用不同凭证")
        keys[node] = key
        if not isinstance(config["projects"], list) or not config["projects"]:
            raise ValueError("节点需要 projects 数组")
        for project in config["projects"]:
            if not isinstance(project, str) or not project.strip() or project in routes:
                raise ValueError("项目名称不能为空且只能分配给一个节点")
            routes[project] = node
    queue = dispatch.Queue(state / "dispatch.sqlite3")
    app = FastAPI(title="剪辑工作台生产接口", version="1.0.0", docs_url=None, redoc_url=None)
    bearer = HTTPBearer(auto_error=False)

    def authorize(auth, key):
        if not auth or not auth.credentials.isascii() or not secrets.compare_digest(auth.credentials, key):
            raise HTTPException(401, "凭证无效", headers={"WWW-Authenticate": "Bearer"})

    def operator(auth: HTTPAuthorizationCredentials | None = Depends(bearer)):
        authorize(auth, admin_key)

    def worker(node: str, auth: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if node not in keys:
            raise HTTPException(403, "未知节点")
        authorize(auth, keys[node])

    @app.exception_handler(dispatch.Conflict)
    async def conflict(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(LookupError)
    async def missing(_request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.get("/health")
    def health():
        return {"ok": True, "version": 1}

    api = APIRouter(prefix="/api", dependencies=[Depends(operator)])
    internal = APIRouter(prefix="/worker/{node}", dependencies=[Depends(worker)], include_in_schema=False)

    @api.get("/projects")
    def projects():
        observed = queue.nodes()
        result = []
        for project, node in routes.items():
            info = observed.get(node, {})
            result.append({"project": project, "node": node, "last_seen": info.get("seen"),
                           "online": time.time() - info.get("seen", 0) < 45,
                           "recipes": info.get("projects", {}).get(project, {})})
        return result

    @api.get("/modules")
    def modules():
        return production.catalog()

    @api.get("/schema")
    def schema():
        return production.module_schema()

    @api.get("/templates")
    def templates():
        return [{k: v for k, v in item.items() if k != "path"} for item in presets.list_presets()]

    @api.get("/themes")
    def themes():
        return production.themes.list_themes()

    @api.get("/namebar-styles")
    def namebar_styles():
        result = []
        for path in sorted((production.ROOT / "namebar/styles").glob("*.json")):
            if path.is_symlink():
                continue
            style = production.read(path)
            if style.get("schema_version") == 1 and style.get("id") == path.stem:
                result.append({key: style.get(key) for key in ("id", "label", "layout")})
        return result

    @api.post("/tasks", status_code=201)
    def create(task: Task):
        if task.project not in routes:
            raise HTTPException(404, "未知项目")
        return queue.create(routes[task.project], task.project, task.name)

    @api.get("/tasks")
    def tasks():
        return queue.tasks()

    @api.get("/tasks/{task_id}")
    def task_detail(task_id: str):
        task = queue.tasks(task_id)[0]
        return {**task, "latest": queue.job(task["job_id"]) if task["job_id"] else None}

    @api.get("/tasks/{task_id}/jobs")
    def jobs(task_id: str, limit: int = Query(20, ge=1, le=200), compact: bool = False):
        queue.tasks(task_id)
        rows = queue.history(task_id, limit)
        if compact:
            for row in rows:
                row["progress"].pop("details", None)
        return rows

    @api.post("/tasks/{task_id}/run", status_code=202)
    def run(task_id: str, idempotency_key: str | None = Header(None, min_length=1, max_length=128)):
        return queue.enqueue(routes, task_id, "run", None, idempotency_key)

    @api.post("/tasks/{task_id}/resume", status_code=202)
    def resume(task_id: str, idempotency_key: str | None = Header(None, min_length=1, max_length=128)):
        return queue.enqueue(routes, task_id, "resume", None, idempotency_key)

    @api.post("/tasks/{task_id}/rerun/{module}", status_code=202)
    def rerun(task_id: str, module: str, idempotency_key: str | None = Header(None, min_length=1, max_length=128)):
        return queue.enqueue(routes, task_id, "rerun", module, idempotency_key)

    @api.post("/tasks/{task_id}/actions", status_code=202)
    def command(task_id: str, data: Action, idempotency_key: str | None = Header(None, min_length=1, max_length=128)):
        if (data.action == "rerun" and not data.module or
                data.module is not None and data.action not in ("rerun", "preflight") or
                data.action in ("lock", "unlock", "label", "restore") and not data.version_id or
                data.action == "preflight" and data.version_id is not None or
                (data.action == "label") != (data.label is not None)):
            raise HTTPException(422, "模块、版本或命名参数与操作不符")
        return queue.enqueue(routes, task_id, data.action, data.module, idempotency_key,
                             priority=data.priority, version_id=data.version_id, label=data.label,
                             revision=data.revision, ttl=data.ttl)

    @api.get("/tasks/{task_id}/workspace")
    def workspace(task_id: str):
        queue.tasks(task_id)
        result = queue.latest_result(task_id, with_details=True)
        return {"job_id": result["id"], **(result["progress"].get("details") or {})} if result else {}

    @api.get("/jobs/{job_id}")
    def job(job_id: str):
        return queue.job(job_id)

    @api.post("/jobs/{job_id}/cancel")
    def cancel(job_id: str):
        return queue.cancel(job_id)

    @api.get("/tasks/{task_id}/artifacts")
    def artifacts(task_id: str):
        task = queue.tasks(task_id)[0]
        if not task["job_id"]:
            return {"job_id": None, "outputs": {}}
        job = queue.latest_result(task_id) or queue.job(task["job_id"])
        steps = job["progress"].get("steps", {})
        return {"job_id": job["id"], "node": job["node"], "status": job["status"],
                "latest_job_id": task["job_id"], "latest_status": task["status"],
                "outputs": {k: v["outputs"] for k, v in steps.items() if v.get("status") == "done"}}

    @api.get("/tasks/{task_id}/metrics")
    def metrics(task_id: str, limit: int = Query(20, ge=1, le=200)):
        rows = jobs(task_id, limit)
        durations, reused, runs = Counter(), Counter(), Counter()
        for row in rows:
            for name, step in row["progress"].get("steps", {}).items():
                if step.get("status") == "done":
                    durations[name] += step.get("elapsed_ms", 0)
                    reused[name] += int(step.get("reused", False))
                    runs[name] += 1
        return {"jobs": len(rows), "statuses": dict(Counter(r["status"] for r in rows)),
                "errors": dict(Counter(k for r in rows for k, v in r["progress"].get("steps", {}).items()
                                       if v.get("status") == "failed")), "modules": {n: {"completed": runs[n], "reused": reused[n],
                "elapsed_ms": durations[n]} for n in runs}}

    @api.get("/jobs/{job_id}/events", response_class=StreamingResponse)
    async def events(job_id: str, request: Request, last_event_id: int = Header(0, ge=0)):
        queue.job(job_id)

        async def stream():
            cursor = last_event_id
            idle = 0
            while not await request.is_disconnected():
                rows = await asyncio.to_thread(queue.events, job_id, cursor)
                for row in rows:
                    cursor = row["seq"]
                    yield f"id: {cursor}\nevent: progress\ndata: {row['data']}\n\n"
                if rows:
                    idle = 0
                    continue
                if queue.job(job_id)["status"] not in ("queued", "running"):
                    if not queue.events(job_id, cursor):
                        break
                    continue
                idle += 1
                if idle % 30 == 0:
                    yield ": keepalive\n\n"
                await asyncio.sleep(0.5)
        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @internal.put("/catalog")
    def publish(node: str, catalog: Catalog):
        if set(catalog.projects) != set(nodes[node]["projects"]):
            raise HTTPException(403, "发布项目与节点分配不一致")
        queue.advertise(node, catalog.model_dump()["projects"])
        return {"ok": True}

    @internal.post("/claim")
    def claim(node: str):
        return queue.claim(node, nodes[node]["projects"])

    @internal.get("/active")
    def active(node: str):
        row = queue.active(node)
        return {k: row[k] for k in ("id", "lease", "project", "heartbeat", "workspace")} if row else None

    @internal.post("/jobs/{job_id}")
    def report(node: str, job_id: str, data: Report):
        queue.report(node, job_id, data.lease, data.progress.model_dump(exclude_none=True) if data.progress else None)
        return {"ok": True}

    @internal.post("/jobs/{job_id}/recover")
    def recover(node: str, job_id: str, data: Report):
        return queue.recover(node, job_id, data.lease)

    app.include_router(api)
    app.include_router(internal)

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/studio/")

    app.mount("/studio", StaticFiles(directory=production.ROOT / "studio", html=True), name="studio")
    return app


def main():
    import uvicorn
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--nodes", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    app = make_app(args.state, json.loads(args.nodes.read_text(encoding="utf-8-sig")))
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
