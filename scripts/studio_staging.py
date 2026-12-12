"""Local production progress and manual Jianying import. The CLI can only prepare."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
import time

if __package__:
    from . import studio_agent, studio_jobs, studio_reader, studio_readonly as viewer
else:
    import studio_agent
    import studio_jobs
    import studio_reader
    import studio_readonly as viewer


class Operator(viewer.Reader):
    media_policy = "media-src 'self'; img-src 'self' data:"

    def do_GET(self):
        route = self.route()
        if route and route.startswith("icon/"):
            try:
                image, _ = self.server.agent.icons.image(route[5:])
            except studio_reader.READ_ERRORS:
                return self.respond(404)
            return self.respond(200, image, "image/png")
        if not route or not route.startswith("video/"):
            return super().do_GET()
        try:
            _, key, revision, number = route.split("/")
            if not re.fullmatch(r"[0-9]{1,6}", number):
                raise ValueError
            state = self.server.jobs.state(key)
            if revision != state["revision"]:
                raise ValueError
            name = state["artifacts"][int(number)]
            base = Path(state["result_dir"])
            if (not self.server.jobs.jobs[key].get("folder") or Path(name).name != name
                    or Path(name).suffix.lower() != ".mp4" or base.resolve() != base):
                raise ValueError
            video = base / name
            if video.resolve() != video or not video.is_file() or video.stat().st_nlink != 1:
                raise ValueError
            stream = video.open("rb")
        except studio_reader.READ_ERRORS:
            return self.respond(404)
        with stream:
            length = os.fstat(stream.fileno()).st_size
            start, end = 0, length - 1
            requested = self.headers.get("Range")
            if requested:
                match = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", requested)
                if not match or not any(match.groups()):
                    return self.respond(416)
                left, right = match.groups()
                if left:
                    start = int(left)
                    end = min(int(right), end) if right else end
                else:
                    start = max(0, length - int(right))
                if start > end:
                    return self.respond(416)
            self.send_response(206 if requested else 200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if requested:
                self.send_header("Content-Range", f"bytes {start}-{end}/{length}")
            self.send_header("Content-Length", str(end-start+1))
            self.end_headers()
            stream.seek(start)
            try:
                while start <= end:
                    chunk = stream.read(min(256 * 1024, end-start+1))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    start += len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def do_POST(self):
        route = self.route()
        if route not in ("prepare", "import", "attach", "message", "folders"):
            return self.respond(404)
        if (self.headers.get("Origin") != "http://" + self.server.host
                or self.headers.get("X-Studio-Action") != route
                or self.headers.get_content_type() != "application/json"):
            return self.respond(403)
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 1 <= length <= (16384 if route in ("attach", "message", "folders") else 2048):
                raise ValueError("请求大小无效")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("需要 JSON 对象")
            if route == "folders" and set(data) == {"path"}:
                listing = studio_agent.browse(self.server.config, data["path"])
                return self.respond(200, json.dumps(listing, ensure_ascii=False).encode(), "application/json")
            if route == "attach" and set(data) == {"path"}:
                key = self.server.agent.attach(data["path"])
                return self.respond(200, key.encode())
            if route == "message" and set(data) in ({"id", "text", "mode"}, {"id", "text", "mode", "choice"}):
                self.server.agent.send(data["id"], data["text"], data["mode"], data.get("choice"))
                return self.respond(200, b"ok")
            if route not in ("prepare", "import") or set(data) != {"id", "revision"} or not isinstance(data["id"], str):
                raise ValueError("只接受已配置的任务和版本")
            status = self.server.jobs.run(data["id"], route, data["revision"])
        except Exception as exc:
            return self.respond(409, (str(exc) or type(exc).__name__).encode())
        self.respond(200, status.encode())


class Studio(viewer.ReadOnlyServer):
    handler = Operator
    daemon_threads = False

    def __init__(self, config):
        self.jobs = studio_jobs.Jobs(studio_agent.with_projects(config))
        self.agent = studio_agent.Agent(config, self.jobs)
        super().__init__(config)
        for name, kind in (("", "text/html"), ("staging.js", "text/javascript"), ("staging.css", "text/css"),
                           ("edit.js", "text/javascript"), ("edit.css", "text/css"),
                           ("agent.js", "text/javascript"), ("agent.css", "text/css")):
            self.assets[name] = ((viewer.UI / (name or "staging.html")).read_bytes(), kind)
        self.readers["icon-history"] = self.agent.icons.catalog
        self.readers.update(data=self.snapshot, progress=self.jobs.progress, conversation=self.agent.public)

    def snapshot(self):
        self.agent.sync()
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
            if job.get("folder"):
                studio_agent.raw_view(item, job, state)
                item["previews"] = [{"name": name, "url": f"video/{key}/{state['revision']}/{n}"}
                                    for n, name in enumerate(state.get("artifacts", []))
                                    if Path(name).name == name and name.lower().endswith(".mp4")]
            elif source:
                path = Path(source)
                studio_reader.artifact(item, "工程包草稿", path)
                try:
                    studio_reader.draft_view(item, path)
                except studio_reader.READ_ERRORS:
                    item["notes"].append("当前工程不可读，请检查准备进度。")
            else:
                item["source"] = "待生成工程"
                item["notes"].append("完成制作后可查看合成轨道和产物。")
            item["shortcuts"] = studio_agent.shortcuts(job, item["files"])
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
        print(studio_jobs.Jobs(studio_agent.with_projects(config)).run(args.prepare, "prepare"))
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
