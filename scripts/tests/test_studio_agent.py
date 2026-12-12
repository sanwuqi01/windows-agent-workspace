from http.client import HTTPConnection
import json
from pathlib import Path
from threading import Thread
import unittest
from unittest import mock

from scripts import studio_agent as agent, studio_staging
from scripts.tests import test_studio_staging as staging


class AgentTests(unittest.TestCase):
    def setUp(self):
        fixture = staging.StagingTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.source = fixture.base / "素材" / "原片"
        self.source.mkdir(parents=True)
        self.video = self.source / "一号.mp4"
        self.video.write_bytes(b"original")
        self.config = dict(fixture.config, jobs=[], agent_roots=[str(self.source.parent)])
        self.fixture = fixture
        self.server = studio_staging.Studio(self.config)
        self.addCleanup(self.server.server_close)
        self.agent = self.server.agent
        self.key = self.agent.attach(str(self.source))
        for patch in (mock.patch.object(agent.batch_intake, "dimensions", return_value=(1080, 1920)),
                      mock.patch.object(agent, "probe", return_value=[dict(name=self.video.name, seconds=1.2)])):
            patch.start()
            self.addCleanup(patch.stop)

    def execute(self, writer, outcome="done"):
        def worker(prompt, session, cwd, *, update=None, tools_dir=None):
            if not update:
                self.assertIn("一号.mp4", prompt)
                return "session-test", "制作计划", "produce"
            self.assertEqual(session, "session-test")
            update("写入文件")
            state = self.server.jobs.state(self.key)
            self.assertEqual(state["status"], "preparing")
            copied = cwd / "batch" / "一号_打标.mp4"
            self.assertEqual(copied.read_bytes(), b"original")
            self.assertFalse(copied.samefile(self.video))
            writer(Path(state["result_dir"]), copied)
            return session, "DSH 回复", outcome

        with mock.patch.object(agent, "invoke", side_effect=worker):
            self.agent.send(self.key, "按计划制作", "work")
        return self.server.jobs.state(self.key)

    def test_browse_one_level_only_inside_configured_roots(self):
        original = agent.catalog_path(self.config).read_bytes()
        (self.source / "子批次").mkdir()
        (self.source / "子批次" / "另一个.mov").write_bytes(b"other")
        (self.source / "讲稿.docx").touch()
        (self.source / "~$讲稿.docx").touch()
        (self.source / "其它.txt").touch()
        roots = agent.browse(self.config, "")
        parent = agent.browse(self.config, roots["folders"][0]["path"])
        self.assertEqual(parent["parent"], "")
        self.assertFalse(parent["videos"])
        info = agent.browse(self.config, parent["folders"][0]["path"])
        self.assertEqual(info["parent"], str(self.source.parent))
        self.assertEqual(info["videos"], ["一号.mp4"])
        self.assertEqual(info["docs"], 1)
        self.assertEqual([row["name"] for row in info["folders"]], ["子批次"])
        for path in (self.fixture.base, self.source / "..", self.video):
            with self.assertRaises(ValueError):
                agent.browse(self.config, str(path))
        self.assertEqual(original, agent.catalog_path(self.config).read_bytes())
        self.assertEqual(self.agent.public()[self.key]["messages"], [])
        self.assertIn("match", [c["id"] for c in self.server.snapshot()["tasks"][0]["shortcuts"]])

    def test_click_preview_only_copies_selected_video_and_checks_mode(self):
        second = self.source / "二号.MOV"
        second.write_bytes(b"chosen")
        task, = self.server.snapshot()["tasks"]
        self.assertEqual(set(task["clips"]), {self.video.name, second.name})
        options = {c["id"]: c for c in task["shortcuts"]}
        self.assertNotIn("match", options)
        self.assertEqual(options["check"]["mode"], "chat")
        self.assertTrue(options["preview"]["single"])
        pick = dict(id="preview", video=second.name, seconds=5)
        prompts = []

        def worker(prompt, session, cwd, *, update=None, tools_dir=None):
            prompts.append(prompt)
            if not update:
                return "session-click", "计划", "produce"
            self.assertEqual([f.name for f in (cwd / "batch").glob("*.MOV")], ["二号_打标.MOV"])
            self.assertFalse((cwd / "batch" / "一号_打标.mp4").exists())
            (next(cwd.glob("result-*")) / "preview.mp4").write_bytes(b"clip")
            return session, "预览", "done"

        with mock.patch.object(agent, "invoke", side_effect=worker):
            for bad in (dict(pick, video=None), dict(pick, seconds=600), dict(pick, video="../二号.MOV"),
                        dict(pick, id="verify"), dict(pick, id="import")):
                with self.assertRaises(ValueError):
                    self.agent.send(self.key, "", "work", bad)
            with self.assertRaises(ValueError):
                self.agent.send(self.key, "", "chat", pick)
            self.assertFalse(prompts)
            self.agent.send(self.key, "", "work", pick)
            self.assertEqual(len(prompts), 2)
            for prompt in prompts:
                self.assertIn("二号.MOV", prompt)
                self.assertIn("开头 5 秒", prompt)
            self.assertEqual(self.server.jobs.state(self.key)["status"], "files_ready")
            second.unlink()
            with self.assertRaises(ValueError):
                self.agent.send(self.key, "", "work", pick)
            self.assertEqual(len(prompts), 2)

    def test_shortcut_http_browsing_and_read_only_request(self):
        server = self.server
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        def post(route, data, *, origin=None):
            conn = HTTPConnection(server.host, timeout=4)
            try:
                conn.request("POST", server.prefix + route, json.dumps(data), {
                    "Content-Type": "application/json", "X-Studio-Action": route,
                    "Origin": origin or "http://" + server.host})
                response = conn.getresponse()
                return response.status, response.read()
            finally:
                conn.close()

        self.assertEqual(post("folders", {"path": ""}, origin="https://elsewhere.invalid")[0], 403)
        self.assertEqual(post("folders", {"path": str(self.fixture.base)})[0], 409)
        self.assertEqual(json.loads(post("folders", {"path": str(self.source)})[1])["videos"], ["一号.mp4"])
        with mock.patch.object(agent, "invoke", return_value=("session-test", "检查结果", "produce")) as call:
            data = dict(id=self.key, mode="chat", text="", choice=dict(id="check", video=None, seconds=None))
            self.assertEqual(post("message", data)[0], 200)
            self.assertEqual(call.call_count, 1)
            self.assertIn("音轨", call.call_args.args[0])
            self.assertEqual(server.jobs.state(self.key)["status"], "idle")
            self.assertFalse(list(server.jobs.root.rglob("batch")))

    def test_reopen_same_folder_and_refuse_unconfigured_or_nested_only(self):
        self.assertEqual(self.agent.attach(f'"{self.source}"'), self.key)
        for value in (self.fixture.media.parent, self.source.parent, self.video, "原片"):
            with self.assertRaises(ValueError):
                self.agent.attach(str(value))
        self.assertEqual(len(agent.with_projects(self.config)["jobs"]), 1)
        self.assertEqual(agent.with_projects(dict(self.config, agent_roots=[]))["jobs"], [])

    def test_chat_does_not_trigger_work_and_session_survives_restart(self):
        with mock.patch.object(agent, "invoke", return_value=("session-test", "请检查", "produce")) as call:
            self.agent.send(self.key, "给一个计划", "chat")
            with studio_staging.Studio(self.config) as other:
                self.assertEqual(other.agent.public()[self.key]["messages"][0]["text"], "给一个计划")
                other.agent.send(self.key, "再说一遍", "chat")
                self.assertEqual(call.call_args.args[1], "session-test")
                self.assertEqual(other.jobs.state(self.key)["status"], "idle")
                other.agent.send(self.key, "", "reset")
                self.assertEqual(other.agent.public()[self.key]["messages"], [])
            self.assertEqual(call.call_count, 2)
        self.assertFalse(list(self.server.jobs.root.rglob("batch")))

    def test_preview_is_bound_to_current_output_and_supports_seeking(self):
        def render(directory, copied):
            (directory / "preview.mp4").write_bytes(b"0123456789")
            (directory / "notes.md").write_text("ok")
            (directory / "nested").mkdir()
            (directory / "nested" / "other.mp4").write_bytes(b"other")

        state = self.execute(render)
        self.assertEqual(state["status"], "files_ready")
        task, = self.server.snapshot()["tasks"]
        video, = task["previews"]
        self.assertEqual(video["name"], "preview.mp4")
        self.assertEqual(task["files"][0]["label"], "DSH 产物")
        server = self.server
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        def get(url, byte_range="bytes=2-5"):
            conn = HTTPConnection(server.host, timeout=4)
            try:
                conn.request("GET", server.prefix + url, headers={"Range": byte_range})
                response = conn.getresponse()
                return response.status, response.read(), response.getheader("Content-Range")
            finally:
                conn.close()

        url = video["url"]
        self.assertEqual(get(url), (206, b"2345", "bytes 2-5/10"))
        self.assertEqual(get(url, "bytes=-2")[1], b"89")
        self.assertEqual(get(url, "bytes=15-")[0], 416)
        for suffix in ("0", "1", "99", "../", "preview.mp4"):
            self.assertEqual(get(url.rsplit("/", 1)[0] + "/" + suffix)[0], 404)
        self.assertEqual(get(url.replace(state["revision"], "stale"))[0], 404)
        with self.assertRaises(ValueError):
            server.jobs.run(self.key, "import", state["revision"])
        self.assertEqual(self.video.read_bytes(), b"original")
        self.assertFalse(list(self.fixture.box.iterdir()))

    def test_files_survive_ambiguous_receipts_without_enabling_import(self):
        state = self.execute(self.package, outcome="chat")
        self.assertEqual(state["status"], "files_ready")
        self.assertEqual(len(state["artifacts"]), 2)
        self.assertNotIn("proof", state)
        self.assertIn("未明确标记完成", self.agent.public()[self.key]["messages"][-1]["text"])
        state = self.execute(lambda d, _: (d / "选片单.md").write_text("01"), outcome="waiting")
        self.assertEqual(state["status"], "needs_input")
        self.assertEqual(state["artifacts"], ["选片单.md"])

    def test_waiting_and_unsubstantiated_completion(self):
        state = self.execute(lambda *_: None, outcome="waiting")
        self.assertEqual(state["status"], "needs_input")
        with self.assertRaisesRegex(ValueError, "没有返回可核对的产物"):
            self.execute(lambda *_: None)
        self.assertEqual(self.server.jobs.state(self.key)["status"], "failed")
        self.assertEqual(self.agent.public()[self.key]["messages"][-1]["role"], "error")

    def package(self, directory, media):
        pack = directory / "工程包"
        pack.mkdir()
        draft = json.loads(self.fixture.source.read_bytes())
        draft["materials"]["videos"][0]["path"] = str(media)
        for name in ("draft_content.json", "draft_info.json"):
            (pack / name).write_text(json.dumps(draft), encoding="utf-8")

    def test_verified_package_stops_before_manual_import(self):
        original = self.fixture.index.read_bytes()
        state = self.execute(self.package)
        self.assertEqual(state["status"], "ready")
        self.assertTrue(self.server.snapshot()["tasks"][0]["tracks"])
        self.assertEqual(self.fixture.index.read_bytes(), original)
        self.assertFalse(list(self.fixture.box.iterdir()))

    def test_package_cannot_point_at_original_media(self):
        with self.assertRaisesRegex(ValueError, "工作区以外"):
            self.execute(lambda directory, _: self.package(directory, self.video))
        self.assertEqual(self.server.jobs.state(self.key)["status"], "failed")

    def test_ignore_nonfinal_events_and_unrecognized_actions(self):
        event = dict(type="final", reason={"kind": "completed"}, sessionId="session-abc",
                     text=json.dumps(dict(reply="ok", action="import")))
        noise = b'{"type":"tool_call","text":"false success"}\n'
        data = noise + json.dumps(event).encode()
        self.assertEqual(agent.parse_final(data), ("session-abc", "ok", "chat"))
        for bad in (noise, b'{"type":"final","reason":{"kind":"failed"}}'):
            with self.assertRaises(RuntimeError):
                agent.parse_final(bad)
        with self.assertRaisesRegex(RuntimeError, "会话不匹配"):
            agent.parse_final(data, "session-another")


if __name__ == "__main__":
    unittest.main()
