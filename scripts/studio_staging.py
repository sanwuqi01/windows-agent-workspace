"""Local production progress and manual Jianying import. The CLI can only prepare."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time

if __package__:
    from . import studio_jobs, studio_reader, studio_readonly as viewer
else:
    import studio_jobs
    import studio_reader
    import studio_readonly as viewer


class Operator(viewer.Reader):
    def do_POST(self):
        route = self.route()
        if route not in ("prepare", "import"):
            return self.respond(404)
        if (self.headers.get("Origin") != "http://" + self.server.host
                or self.headers.get("X-Studio-Action") != route
                or self.headers.get_content_type() != "application/json"):
            return self.respond(403)
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 1 <= length <= 2048:
                raise ValueError("请求大小无效")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict) or set(data) != {"id", "revision"} or not isinstance(data["id"], str):
                raise ValueError("只接受已配置的任务和版本")
            status = self.server.jobs.run(data["id"], route, data["revision"])
        except Exception as exc:
            return self.respond(409, (str(exc) or type(exc).__name__).encode())
        self.respond(200, status.encode())


class Studio(viewer.ReadOnlyServer):
    handler = Operator
    daemon_threads = False

    def __init__(self, config):
        self.jobs = studio_jobs.Jobs(config)
        super().__init__(config)
        for name, kind in (("", "text/html"), ("staging.js", "text/javascript"), ("staging.css", "text/css")):
            self.assets[name] = ((viewer.UI / (name or "staging.html")).read_bytes(), kind)
        self.readers.update(data=self.snapshot, progress=self.jobs.progress)

    def snapshot(self):
        result = studio_reader.snapshot({"batches": self.config.get("batches", [])})
        for task in result["tasks"]:
            batch = int(task["id"].split("/")[0].split("-")[1])
            task["job"] = self.config["batches"][batch-1].get("job")
        projects = []
        for key, job in self.jobs.jobs.items():
            state = self.jobs.state(key)
            item = studio_reader.task("project/" + key, job["title"], job["target"], "工程包实轨")
            item.update(job=key, group="制作任务")
            source = state.get("source") or job.get("source")
            if source:
                path = Path(source)
                studio_reader.artifact(item, "工程包草稿", path)
                try:
                    studio_reader.draft_view(item, path)
                except studio_reader.READ_ERRORS:
                    item["notes"].append("当前工程不可读，请检查准备进度。")
            else:
                item["source"] = "待生成工程"
                item["notes"].append("完成制作后可查看合成轨道和产物。")
            projects.append(item)
        result["tasks"] = projects + result["tasks"]
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prepare", metavar="JOB_ID", help="为已配置的任务制作或核验工程包，完成后停止")
    mode.add_argument("--open", action="store_true")
    args = parser.parse_args()
    config = studio_reader.read(args.config)
    if args.prepare:
        print(studio_jobs.Jobs(config).run(args.prepare, "prepare"))
        return
    with Studio(config) as server:
        if args.open:
            viewer.open_view(server.url)
        else:
            print(server.url, flush=True)
        while time.monotonic() - server.last_seen < 600 or server.jobs.busy():
            server.handle_request()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if os.name != "nt" or sys.stderr is not None:
            raise
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(exc), "帧序 · 制作与导入启动失败", 16)
