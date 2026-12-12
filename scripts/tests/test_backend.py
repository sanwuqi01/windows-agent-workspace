"""Real loopback HTTP tests with two worker identities and isolated production roots."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

if not all(importlib.util.find_spec(pkg) for pkg in ("fastapi", "httpx", "uvicorn")):
    raise unittest.SkipTest("API 测试需安装 scripts/backend-requirements.txt")

import httpx
import uvicorn

from scripts.backend import make_app
from scripts.production_worker import Worker, read_config
from scripts.production_modules import write
from scripts import production


class ServiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.routes = {n: {"token_env": n, "projects": [n]} for n in ("alpha", "beta")}
        self.clients = {}
        self.workers = {}
        self.configs = {}
        self.recipe = {"schema_version": 1, "task": "演示/01",
                       "modules": {"audit": {"transcript": "input.srt"}}}
        self.recipe_path = write(self.base / "task.json", self.recipe)
        (self.base / "input.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\n早餐吃什么？\n",
                                            encoding="utf-8")
        with patch.dict(os.environ, {"WORKBENCH_TOKEN": "x"*32, "alpha": "a"*32, "beta": "b"*32}):
            app = make_app(self.base / "control", self.routes)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(app, log_level="error", ws="none"))
        thread = threading.Thread(target=self.server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        self.addCleanup(self.stop, thread, sock)
        deadline = time.monotonic() + 5
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(self.server.started)
        for name, key in [("admin", "x"), ("alpha", "a"), ("beta", "b")]:
            client = httpx.Client(base_url=self.url, headers={"Authorization": "Bearer " + key*32},
                                  trust_env=False, timeout=10)
            self.clients[name] = client
            self.addCleanup(client.close)
            if name != "admin":
                config = write(self.base / (name + ".json"),
                               {"node": name, "projects": {name: {"root": name, "recipes": ["task.json"]}}})
                self.configs[name] = config
                self.workers[name] = Worker(client, *read_config(config))
                self.workers[name].publish()
        self.api = self.clients["admin"]

    def stop(self, thread, sock):
        self.server.should_exit = True
        thread.join(5)
        sock.close()
        self.assertFalse(thread.is_alive())

    def create(self, node="alpha"):
        r = self.api.post("/api/tasks", json={"project": node, "name": self.recipe["task"]})
        self.assertEqual(r.status_code, 201, r.text)
        return "/api/tasks/" + r.json()["id"]

    def test_workspace_recovery_style_revision_and_artifact_history(self):
        path = self.create()
        worker = self.workers["alpha"]
        self.api.post(path+"/run")
        first = worker.once()
        self.assertEqual(first["status"], "generated")
        queued = self.api.post(path+"/resume").json()
        self.api.post("/api/jobs/"+queued["id"]+"/cancel").raise_for_status()
        self.assertEqual(self.api.get(path+"/artifacts").json()["outputs"]["audit"], first["steps"]["audit"]["outputs"])
        self.api.post(path+"/resume")
        active = worker.request("POST", "/claim")
        original = worker.projects["alpha"]["root"]
        worker.projects["alpha"]["root"] = self.base / "wrong"
        with production.writer(original), self.assertRaisesRegex(RuntimeError, "工作区"):
            worker.recover()
        self.assertEqual(worker.request("GET", "/active")["id"], active["id"])
        self.assertFalse((self.base / "wrong").exists())
        worker.projects["alpha"]["root"] = original
        self.assertEqual(worker.recover(), "interrupted")
        style = write(self.base / "style.json", {"v": 1})
        self.recipe["modules"] = {"chapter": {"style": "style.json", "srt": "input.srt", "chapters": "chapters.json"}}
        write(self.recipe_path, self.recipe)
        worker.publish()
        self.api.post(path+"/resume").raise_for_status()
        write(style, {"v": 2})
        self.assertIn("发生变化", worker.once()["error"])

    def test_operator_actions_preflight_locks_and_priority(self):
        self.assertIn("帧序", self.api.get("/studio/").text)
        path = self.create()
        worker = self.workers["alpha"]
        revision = self.api.get("/api/projects").json()[0]["recipes"][self.recipe["task"]]["revision"]
        def command(action, **kwargs):
            return self.api.post(path+"/actions", json={"action":action, "revision":revision, **kwargs})
        self.assertEqual(command("resume", revision="a"*64).status_code, 409)
        command("preflight").raise_for_status()
        self.assertEqual(worker.once()["status"], "inspected")
        self.assertTrue(self.api.get(path+"/workspace").json()["preflight"]["ok"])
        self.assertFalse((self.base/"alpha").exists())
        command("run", priority=9).raise_for_status()
        self.assertEqual(worker.once()["status"], "generated")
        command("lock", version_id=1).raise_for_status()
        self.assertEqual(worker.once()["status"], "updated")
        self.assertTrue(self.api.get(path+"/workspace").json()["history"]["locked"])
        command("resume").raise_for_status()
        self.assertIn("锁定", worker.once()["error"])
        command("unlock", version_id=1).raise_for_status()
        self.assertEqual(worker.once()["status"], "updated")
        command("label", version_id=1, label="待审").raise_for_status()
        self.assertEqual(worker.once()["details"]["history"]["versions"][0]["label"], "待审")
        with patch("scripts.dispatch.time.time", return_value=time.time()-30):
            expired = command("resume", ttl=5).json()
        self.assertIsNone(worker.once())
        self.assertEqual(self.api.get("/api/jobs/"+expired["id"]).json()["status"], "expired")

    def test_priority_schedules_distinct_episodes_without_preempting_running_jobs(self):
        worker = self.workers["alpha"]
        other = write(self.base / "other.json", {**self.recipe, "task": "演示/02"})
        worker.projects["alpha"]["recipes"].append(other)
        worker.publish()
        path = self.create()
        second = self.api.post("/api/tasks", json={"project": "alpha", "name": "演示/02"}).json()
        recipe = self.api.get("/api/projects").json()[0]["recipes"]["演示/02"]
        first = self.api.post(path+"/run").json()
        second = self.api.post("/api/tasks/"+second["id"]+"/actions",
                               json={"action": "run", "revision": recipe["revision"], "priority": 8}).json()
        job = worker.request("POST", "/claim")
        self.assertEqual(job["id"], second["id"])
        self.assertIsNone(worker.request("POST", "/claim"))
        worker.process(job)
        self.assertEqual(worker.request("POST", "/claim")["id"], first["id"])

    def test_end_to_end_events_replay_and_metrics(self):
        path = self.create()
        self.assertEqual(self.create(), path)
        self.assertEqual(len(self.api.get("/api/projects").json()), 2)
        self.assertIn("audit", self.api.get("/api/modules").json())
        self.assertIn("properties", self.api.get("/api/schema").json())
        self.assertGreaterEqual(len(self.api.get("/api/templates").json()), 2)
        one = self.api.post(path+"/run", headers={"Idempotency-Key": "attempt-one"})
        self.assertEqual(one.status_code, 202)
        job = "/api/jobs/" + one.json()["id"]
        self.assertEqual(one.json(), self.api.post(path+"/run", headers={"Idempotency-Key": "attempt-one"}).json())
        self.assertEqual(self.api.post(path+"/run").status_code, 409)
        self.assertIsNone(self.workers["beta"].once())
        self.assertEqual(self.workers["alpha"].once()["status"], "generated")
        self.assertEqual(self.api.get(job).json()["status"], "generated")
        self.assertNotIn("lease", self.api.get(job).text)
        stream = self.api.get(job + "/events")
        lines = stream.text.splitlines()
        ids = [int(line[4:]) for line in lines if line.startswith("id: ")]
        self.assertGreaterEqual(len(ids), 4)
        replay = self.api.get(job + "/events", headers={"Last-Event-ID": str(ids[-2])})
        self.assertEqual(replay.text.count("event: progress"), 1)
        self.assertIn("generated", replay.text)
        output = self.api.get(path + "/artifacts").json()["outputs"]["audit"]["report"]
        self.assertTrue(Path(output).is_file())
        for action, reused in [("resume", True), ("rerun/audit", False)]:
            self.assertEqual(self.api.post(path + "/" + action).status_code, 202)
            result = self.workers["alpha"].once()
            self.assertEqual(result["steps"]["audit"]["reused"], reused)
        summary = self.api.get(path+"/metrics").json()["modules"]["audit"]
        self.assertEqual(summary["reused"], 1)
        self.assertEqual(summary["completed"], 3)
        self.assertGreater(summary["elapsed_ms"], 0)
        self.assertEqual(len(self.api.get(path+"/jobs").json()), 3)
        self.assertEqual(self.api.get(path).json()["latest"]["status"], "generated")
        self.assertNotIn("inputs", self.api.get(path).json()["latest"]["progress"]["steps"]["audit"])

    def test_boundaries_parallel_claim_and_recovery(self):
        self.assertEqual(httpx.get(self.url+"/api/tasks", trust_env=False).status_code, 401)
        self.assertEqual(self.clients["alpha"].post("/worker/beta/claim").status_code, 401)
        self.assertEqual(self.clients["alpha"].get("/api/tasks").status_code, 401)
        self.assertEqual(self.api.post("/api/tasks", json={"name":"../bad", "project":"alpha"}).status_code, 404)
        self.assertEqual(self.api.post("/api/tasks", json={"name":"x", "project":"alpha","cmd":"whoami"}).status_code, 422)
        a, b = self.create(), self.create("beta")
        self.assertNotEqual(a, b)
        self.assertEqual(self.api.post(a+"/rerun/compose").status_code, 409)
        queued = self.api.post(a+"/run").json()
        self.api.post(b+"/run")
        with ThreadPoolExecutor(max_workers=3) as pool:
            claims = list(pool.map(lambda _: self.workers["alpha"].request("POST", "/claim"), range(3)))
        self.assertEqual(sum(bool(c) for c in claims), 1)
        self.assertEqual(self.workers["beta"].once()["status"], "generated")
        job = "/api/jobs/" + queued["id"]
        self.assertEqual(self.api.post(job+"/cancel").status_code, 409)
        with production.writer(self.base/"alpha"):
            with self.assertRaises(RuntimeError):
                self.workers["alpha"].recover()
        self.assertEqual(self.workers["alpha"].recover(), "interrupted")
        self.assertEqual(self.api.get(job).json()["status"], "interrupted")
        self.assertIsNone(self.workers["alpha"].once())
        later = self.api.post(a+"/resume").json()
        self.assertEqual(self.api.post("/api/jobs/"+later["id"]+"/cancel").json()["status"], "cancelled")
        self.assertIsNone(self.workers["alpha"].once())

    def test_persisted_queue_survives_reopen(self):
        from scripts.dispatch import Queue
        path = self.create()
        queued = self.api.post(path+"/run").json()
        reopened = Queue(self.base/"control"/"dispatch.sqlite3")
        self.assertEqual(reopened.job(queued["id"])["status"], "queued")
        self.assertEqual(self.workers["alpha"].once()["status"], "generated")
        self.assertEqual(reopened.job(queued["id"])["status"], "generated")

    def test_definition_drift_waiting_and_outbox(self):
        path = self.create()
        self.api.post(path+"/run")
        self.recipe["modules"]["audit"]["transcript"] = "missing.srt"
        write(self.recipe_path, self.recipe)
        worker = self.workers["alpha"]
        self.assertEqual(worker.once()["status"], "failed")
        self.assertFalse((self.base/"alpha").exists())
        worker.publish()
        self.api.post(path+"/resume")
        self.assertEqual(worker.once()["status"], "waiting")
        self.api.post(path+"/resume")
        job = worker.request("POST", "/claim")
        pending = self.base/"alpha"/(".report-"+job["id"]+".json")
        write(pending, {"status": "waiting", "steps": {}})
        self.assertEqual(worker.recover(), "waiting")
        self.assertFalse(pending.exists())
        self.assertIsNone(worker.recover())

    def test_api_reuses_verified_render_after_switching_back(self):
        font = next((Path(p) for p in ("/System/Library/Fonts/STHeiti Medium.ttc",
                    "C:/Windows/Fonts/msyh.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
                    if Path(p).is_file()), None)
        if font is None or not importlib.util.find_spec("PIL"):
            self.skipTest("渲染联调需要 Pillow 和中文字体")
        self.recipe["packaging"] = {"preset": "clinical-blue@1.0.0"}
        self.recipe["modules"] = {"namebar": {"spec": "doctor.json", "start_s": 0, "duration_s": 3,
                                             "font_heavy": str(font), "font_regular": str(font)}}
        write(self.recipe_path, self.recipe)
        worker = self.workers["alpha"]
        worker.publish()
        path = self.create()

        def render(name):
            write(self.base / "doctor.json", {"name": name, "org": "演示科室", "title": "医师"})
            self.api.post(path + "/resume").raise_for_status()
            result = worker.once()
            self.assertEqual(result["status"], "generated", result)
            manifest = self.api.get(path + "/artifacts").json()["outputs"]["namebar"]["manifest"]
            return Path(json.loads(Path(manifest).read_text(encoding="utf-8"))["items"][0]["png"])

        first = render("甲乙")
        self.assertNotEqual(first, render("乙丙"))
        self.assertEqual(first, render("甲乙"))
        first.write_bytes(b"corrupt")
        repaired = render("甲乙")
        self.assertNotEqual(first, repaired)
        self.assertTrue(repaired.read_bytes().startswith(b"\x89PNG"))
        metrics = self.api.get(path + "/metrics").json()["modules"]["namebar"]
        self.assertEqual((metrics["completed"], metrics["reused"]), (4, 1))
