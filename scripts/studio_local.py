"""Start one loopback-only studio and worker from an explicit list of local recipes."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time

import httpx
import uvicorn

if __package__:
    from . import backend, production, production_worker
else:
    import backend, production, production_worker


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="与 production.py 相同的外部工作目录")
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--project", default="本机项目")
    parser.add_argument("--recover", action="store_true", help="只核对并恢复上次未结任务")
    parser.add_argument("recipes", nargs="+", type=Path)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if any(root.is_relative_to(p.resolve()) for p in (production.ROOT, *production.READ_ONLY_ROOTS)):
        parser.error("工作目录必须位于源码和受保护目录外")
    recipes = [path.resolve() for path in args.recipes]
    plans = [production.prepare(path) for path in recipes]
    if len({p["task"] for p in plans}) != len(plans):
        parser.error("同一项目中任务名称须唯一")
    for plan in plans:
        production.check_workspace(root, plan)
    node = "local"
    provided = os.environ.get("WORKBENCH_TOKEN")
    if not provided and not sys.stdout.isatty():
        parser.error("非交互启动需设置 WORKBENCH_TOKEN")
    operator = provided or secrets.token_hex(24)
    worker_key = secrets.token_hex(24)
    os.environ.update(WORKBENCH_TOKEN=operator, STUDIO_LOCAL_WORKER_KEY=worker_key)
    try:
        app = backend.make_app(root / ".studio", {node: {"token_env": "STUDIO_LOCAL_WORKER_KEY",
                                                        "projects": [args.project]}})
    finally:
        for key in ("WORKBENCH_TOKEN", "STUDIO_LOCAL_WORKER_KEY", "WORKBENCH_NODE_TOKEN"):
            os.environ.pop(key, None)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", ws="none"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", args.port))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("工作台服务启动失败")
                time.sleep(.025)
            with httpx.Client(base_url=url, trust_env=False, timeout=10,
                              headers={"Authorization": "Bearer " + worker_key}) as client:
                worker = production_worker.Worker(client, node, {args.project: {"root": root, "recipes": recipes}})
                if args.recover:
                    print(worker.recover() or "无未结任务")
                    return
                if worker.request("GET", "/active"):
                    raise RuntimeError("有未结任务，确认原执行已停后使用相同参数加 --recover")
                worker.publish()
                print(f"剪辑工作台 {url}/studio/", flush=True)
                if not provided:
                    print(f"本次操作端令牌 {operator}", flush=True)
                published = time.monotonic()
                while thread.is_alive():
                    if time.monotonic() - published >= 30:
                        worker.publish()
                        published = time.monotonic()
                    if worker.once() is None:
                        time.sleep(.6)
        finally:
            server.should_exit = True
            thread.join(5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, KeyError, RuntimeError, httpx.HTTPError) as exc:
        sys.exit(str(exc))
