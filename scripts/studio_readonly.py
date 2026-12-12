"""Loopback-only desktop reader. No queue, operator API or file-serving routes."""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import webbrowser

if __package__:
    from . import studio_reader
else:
    import studio_reader


UI = Path(__file__).resolve().parents[1] / "studio"
ASSETS = {"": ("readonly.html", "text/html"), "studio.css": ("studio.css", "text/css"),
          "readonly.js": ("readonly.js", "text/javascript"), "readonly.css": ("readonly.css", "text/css")}


class Reader(BaseHTTPRequestHandler):
    media_policy = ""

    def log_message(self, *args):
        pass  # Session URLs and project paths stay out of logs.

    def respond(self, status, content=b"", mime="text/plain"):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
                         "style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; "
                         "base-uri 'none'; form-action 'none'; " + self.media_policy)
        self.end_headers()
        self.wfile.write(content)

    def route(self):
        server = self.server
        if (self.headers.get("Host") != server.host or not self.path.startswith(server.prefix)
                or self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")):
            return None
        return self.path[len(server.prefix):]

    def do_GET(self):
        server = self.server
        route = self.route()
        if route in server.assets:
            self.respond(200, *server.assets[route])
        elif route in server.readers:
            try:
                data = server.readers[route]()
                content = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
            except studio_reader.READ_ERRORS:
                return self.respond(500)
            self.respond(200, content, "application/json")
        elif route == "ping":
            self.respond(204)
        else:
            return self.respond(404)
        server.last_seen = time.monotonic()

    def do_POST(self):
        self.respond(405)

    do_PUT = do_PATCH = do_DELETE = do_POST


class ReadOnlyServer(ThreadingHTTPServer):
    handler = Reader

    def __init__(self, config):
        self.assets = {route: ((UI / name).read_bytes(), mime)
                       for route, (name, mime) in ASSETS.items()}
        self.config = config
        self.readers = {"data": lambda: studio_reader.snapshot(config)}
        super().__init__(("127.0.0.1", 0), self.handler)
        self.host = "127.0.0.1:" + str(self.server_port)
        self.prefix = "/" + secrets.token_urlsafe(32) + "/"
        self.url = "http://" + self.host + self.prefix
        self.timeout = 2
        self.last_seen = time.monotonic()


def open_view(url):
    if os.name == "nt":
        for root in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            edge = Path(os.environ.get(root, "")) / "Microsoft/Edge/Application/msedge.exe"
            if edge.is_file():
                profile = Path(os.environ["LOCALAPPDATA"]) / "FrameStudio" / "ProductionView"
                subprocess.Popen([str(edge), "--no-first-run", "--no-default-browser-check",
                                  "--disable-background-mode", f"--user-data-dir={profile}",
                                  "--app=" + url, "--start-maximized"])
                return
    if not webbrowser.open(url):
        raise OSError("无法打开浏览器")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    config = studio_reader.read(args.config)
    if not isinstance(config, dict) or not (config.get("batches") or config.get("drafts")):
        raise ValueError("请配置交付清单或工程包")
    with ReadOnlyServer(config) as server:
        if args.open:
            open_view(server.url)
        else:
            print(server.url, flush=True)
        while time.monotonic() - server.last_seen < 600:
            server.handle_request()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if os.name != "nt" or sys.stderr is not None:
            raise
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(exc), "帧序 · 生产只读启动失败", 16)
