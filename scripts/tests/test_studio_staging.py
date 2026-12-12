from http.client import HTTPConnection
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest import mock

from scripts import studio_jobs as jobs, studio_staging
from scripts.production_modules import write, read


class StagingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.box = self.base / "草稿箱"
        self.box.mkdir()
        source = self.base / "source"
        source.mkdir()
        self.media = source / "sample.mp4"
        self.media.write_bytes(b"sample input")
        self.source = write(source / "draft_content.json", {
            "duration": 16_000_000, "tracks": [{"type": "video", "name": "口播", "segments": [
                {"material_id": "main", "target_timerange": {"start": 0, "duration": 16_000_000}}]}],
            "materials": {"videos": [{"id": "main", "path": str(self.media), "type": "video"}]}})
        (source / "draft_info.json").write_bytes(self.source.read_bytes())
        (self.base / "index").mkdir()
        self.index = write(self.base / "index" / "root_meta_info.json", {"all_draft_store": [], "draft_ids": 0})
        adapter = self.base / "p4j_登记草稿箱.py"
        adapter.write_text("def root_entry(path, meta, size):\n    return meta\n", encoding="utf-8")
        self.job = dict(id="proj", source=str(self.source), target="新工程", title="测试工程")
        self.config = dict(root=str(self.base / "runs"), jobs=[self.job], root_meta=str(self.index),
                           draft_root=str(self.box), registrar=str(adapter),
                           registrar_sha256=jobs.production.Files().sha(adapter))
        self.jobs = jobs.Jobs(self.config)

    def prepare(self):
        self.assertEqual(self.jobs.run("proj", "prepare"), "ready")
        progress = self.jobs.progress()["proj"]
        self.assertNotIn("proof", progress)
        self.assertEqual(list(self.box.iterdir()), [])
        self.assertEqual(read(self.index)["all_draft_store"], [])
        return progress["revision"]

    def test_prepare_never_imports_and_confirmation_is_version_bound(self):
        old = self.prepare()
        revision = self.prepare()
        with self.assertRaisesRegex(ValueError, "版本"):
            self.jobs.run("proj", "import", old)
        with mock.patch.object(jobs.drafts, "assert_jianying_closed", side_effect=RuntimeError("剪映仍在运行")):
            with self.assertRaisesRegex(RuntimeError, "仍在运行"):
                self.jobs.run("proj", "import", revision)
        self.assertEqual(self.jobs.state("proj")["status"], "ready")
        self.media.write_bytes(b"changed")
        with mock.patch.object(jobs.drafts, "assert_jianying_closed"), self.assertRaisesRegex(ValueError, "文件已变更"):
            self.jobs.run("proj", "import", revision)
        self.assertEqual(list(self.box.iterdir()), [])
        self.assertEqual(read(self.index)["draft_ids"], 0)

    def test_import_to_isolated_box_with_backup_and_no_duplicate(self):
        original = self.index.read_bytes()
        revision = self.prepare()
        with mock.patch.object(jobs.drafts, "assert_jianying_closed") as check:
            self.assertEqual(self.jobs.run("proj", "import", revision), "imported")
            self.assertGreaterEqual(check.call_count, 2)
        target = self.box / self.job["target"]
        self.assertTrue(jobs.drafts.verify_draft(target / "draft_content.json")["ok"])
        self.assertEqual((target / "draft_content.json").read_bytes(), (target / "draft_info.json").read_bytes())
        self.assertEqual(read(self.index)["draft_ids"], 1)
        backup, = self.jobs.root.glob("backups/*/root_meta_info.json")
        self.assertEqual(original, backup.read_bytes())
        self.assertTrue(self.jobs.progress()["proj"]["conflict"])
        self.jobs.run("proj", "prepare")
        with self.assertRaisesRegex(ValueError, "已有"):
            self.jobs.run("proj", "import", self.jobs.state("proj")["revision"])
        self.assertEqual(read(self.index)["draft_ids"], 1)

    def test_index_write_failure_leaves_no_partial_project(self):
        revision = self.prepare()
        original = jobs.atomic

        def fail_index(path, payload):
            if path == self.index:
                raise OSError("index unavailable")
            original(path, payload)
        with mock.patch.object(jobs, "atomic", fail_index), mock.patch.object(jobs.drafts, "assert_jianying_closed"):
            with self.assertRaisesRegex(OSError, "index unavailable"):
                self.jobs.run("proj", "import", revision)
        self.assertEqual(list(self.box.iterdir()), [])
        self.assertEqual(read(self.index)["draft_ids"], 0)

    @unittest.skipIf(os.name == "nt", "Real compose enforces Jianying process state on Windows")
    def test_production_recipe_runs_without_implicit_ledger(self):
        (self.base / "01.txt").write_text("早餐怎么吃", encoding="utf-8")
        (self.base / "subs.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n早餐怎么吃\n", encoding="utf-8")
        write(self.base / "plan.json", {"cuts": [dict(id="01", asr_primary="01.txt", must_present=["早餐怎么吃"])]})
        params = {"roughcut": dict(draft=str(self.source), srt="subs.srt"), "verify": {"plan": "plan.json"},
                  "compose": {"subtitle_style": False}, "register": dict(batch_dir=str(self.media.parent),
                       subject="样例", episode="01", dst="sample.mp4")}
        recipe = write(self.base / "task.json", dict(schema_version=1, task="test/01", modules=params))
        del self.job["source"]
        self.job["recipe"] = str(recipe)
        self.jobs = jobs.Jobs(self.config)
        revision = self.prepare()
        state = self.jobs.state("proj")
        self.assertTrue(Path(state["source"]).is_relative_to(self.jobs.root))
        self.assertFalse((self.media.parent / "交付清单.json").exists())
        self.assertEqual([step["status"] for step in state["steps"]], ["done"] * 5)
        (self.base / "01.txt").write_text("变更", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "语义回执"):
            self.jobs.run("proj", "import", revision)

    def test_live_progress_and_local_only_actions(self):
        with studio_staging.Studio(self.config) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
            thread.start()
            try:
                def send(route, method="GET", **params):
                    client = HTTPConnection(*server.server_address, timeout=4)
                    headers = {"Content-Type": "application/json", "X-Studio-Action": route,
                               "Origin": params.pop("origin", "http://" + server.host)}
                    client.request(method, server.prefix + route, json.dumps(params), headers)
                    r = client.getresponse()
                    body = r.read()
                    client.close()
                    return r.status, body

                self.assertEqual(send("prepare", "POST", origin="https://external.invalid")[0], 403)
                self.assertEqual(send("prepare", "POST", id="proj", revision=None, path="other")[0], 409)
                self.assertEqual(send("import", "POST", id="proj", revision="obsolete")[0], 409)
                self.assertEqual(send("prepare", "POST", id="proj", revision=None)[0], 200)
                self.assertEqual(json.loads(send("progress")[1])["proj"]["status"], "ready")
                self.assertEqual(json.loads(send("data")[1])["tasks"][0]["job"], "proj")
                with jobs.drafts.exclusive_file(self.jobs.lock, "locked"):
                    self.assertTrue(json.loads(send("progress")[1])["proj"]["busy"])
                    self.assertEqual(send("prepare", "POST", id="proj", revision=None)[0], 409)
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
