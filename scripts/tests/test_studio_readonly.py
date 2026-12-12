from http.client import HTTPConnection
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import studio_reader as reader
from studio_readonly import ReadOnlyServer


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class ReaderTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.ledger = base / "input" / "交付清单.json"
        self.draft = base / "draft_content.json"
        self.draft.write_bytes(b"opaque")
        self.work = base / "work"
        self.ep = "02_样例"
        self.folder = self.work / self.ep
        self.pack = self.work / "_package"
        self.entry = dict(episode=self.ep, dst="02.mp4", files={"draft": str(self.draft)})
        write(self.ledger, dict(version=1, batch="样例批次", episodes=[self.entry]))
        source = self.ledger.parent / "02.mp4"
        source.touch()
        write(self.folder / "config.json", {"original_path": str(source)})
        write(self.folder / "captions_plan.json", dict(fps=25, total_us=4_000_000, normal=[],
              highlight=[dict(text="字幕", keyword="字", start_us=0, end_us=900_000)],
              segments_tl=[dict(tl_in_f=0, tl_out_f=100)]))
        write(self.pack / "chapters" / (self.ep + ".aligned.json"),
              dict(source=dict(subtitle=self.ep + ".srt"), chapters=[dict(start=0, end=4, title="开头")]))
        self.bar = dict(label="章节进度条_" + self.ep, duration_sec=4, start_sec=35, path=str(self.pack / "bar.mp4"))
        write(self.pack / "chapterbars_clips.json", [self.bar])
        folder = self.pack / "kinetic" / "ep02"
        mov = str(folder / "k.mov")
        write(folder / "kinetic_manifest.json", dict(
            clips=[dict(start_s=36, duration_s=2, path=mov, id="k", layout="layout")],
            sfx_events=[dict(beat_id="k", time_s=36.12, sfx_category="pop")]))
        write(self.pack / "kinetic_clips.json", [dict(start_sec=36, duration_sec=2, label="k", path=mov)])
        self.config = {"batches": [dict(ledger=str(self.ledger), workspace=str(self.work), draft=str(self.draft))]}

    def test_ledger_identity_batch_clock_and_opaque_draft(self):
        def state():
            return {p: p.stat().st_mtime_ns for p in self.work.parent.rglob("*")}
        before = state()
        item, = reader.snapshot(self.config)["tasks"]
        self.assertEqual(state(), before)
        self.assertEqual(item["notes"], [])
        self.assertIn("非明文", item["draft"])
        self.assertEqual(item["source"], "分期计划")
        self.assertEqual(len(item["tracks"]), 6)
        self.assertEqual(item["tracks"][-2]["ranges"][0]["start_s"], 1)
        self.assertEqual(item["tracks"][-1]["ranges"][0], reader.span("pop", 1.12, 1.12))
        self.assertIsNone(item["files"][-1]["size"])

    def test_wrong_source_or_ambiguous_offset_never_guesses(self):
        write(self.pack / "chapterbars_clips.json", [self.bar, self.bar])
        item, = reader.snapshot(self.config)["tasks"]
        self.assertNotIn("kinetic", [r["kind"] for r in item["tracks"]])
        self.assertTrue(item["notes"])
        write(self.folder / "config.json", {"original_path": str(self.work / "02.mp4")})
        item, = reader.snapshot(self.config)["tasks"]
        self.assertEqual(item["tracks"], [])
        self.assertTrue(item["notes"])

    def test_outside_input_rejected_and_package_still_visible(self):
        self.entry["dst"] = "../draft_content.json"
        write(self.ledger, dict(version=1, batch="样例", episodes=[self.entry]))
        media = self.draft.parent / "Resources" / "video" / "sample.mp4"
        write(self.draft, dict(duration=1_000_000, tracks=[dict(type="video", name="主轨",
            segments=[dict(target_timerange=dict(start=0, duration=1_000_000))])],
            materials=dict(videos=[dict(path=str(media)), dict(path=str(media)), dict(path=str(self.ledger))])))
        self.config["drafts"] = [dict(path=str(self.draft), name="合并包")]
        plan, actual = reader.snapshot(self.config)["tasks"]
        self.assertEqual(plan["tracks"], [])
        self.assertEqual(actual["tracks"][0]["label"], "主轨")
        self.assertEqual([f["path"] for f in actual["files"]], [str(self.draft), str(media)])

    def test_http_surface_is_local_read_only_and_has_no_file_browser(self):
        with ReadOnlyServer(self.config) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
            thread.start()
            try:
                def request(path, method="GET", **headers):
                    conn = HTTPConnection(*server.server_address, timeout=3)
                    conn.request(method, path, headers=headers)
                    response = conn.getresponse()
                    data = response.read()
                    conn.close()
                    return response.status, data
                prefix = server.prefix
                self.assertEqual(server.server_address[0], "127.0.0.1")
                self.assertEqual(request(prefix)[0], 200)
                code, body = request(prefix + "data")
                self.assertEqual(code, 200)
                self.assertEqual(len(json.loads(body)["tasks"]), 1)
                for path in ("/data", prefix + "../config.json", prefix + "demo.js",
                             prefix + "api/tasks", prefix + "data?path=sample.mp4"):
                    self.assertEqual(request(path)[0], 404)
                self.assertEqual(request(prefix + "data", Host="wrong.invalid")[0], 404)
                self.assertEqual(request(prefix + "data", **{"Sec-Fetch-Site": "cross-site"})[0], 404)
                self.assertEqual(request(prefix + "data", "POST")[0], 405)
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
