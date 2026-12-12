import hashlib
import json
from pathlib import Path
import struct
import unittest
from unittest import mock
import zlib

from scripts import studio_agent as agent, studio_edit as edit, studio_jobs as jobs
from scripts.tests import test_studio_agent as agents


def png():
    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))

    head = struct.pack(">IIBBBBB", 512, 512, 8, 6, 0, 0, 0)
    row = b"\0" + b"\0" * (128 * 4) + b"\x10\x99\x22\xff" * 256 + b"\0" * (128 * 4)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(row * 512)) + chunk(b"IEND", b"")


def rough_cut(directory, source, copied):
    draft = jobs.read(source)
    draft["materials"]["videos"][0]["path"] = str(copied)
    draft["materials"]["texts"] = []
    for name, text in (("字幕", "手机短信"), ("重点词", "短信")):
        draft["materials"]["texts"].append(dict(id=name, content=json.dumps(dict(text=text), ensure_ascii=False)))
        segment = dict(material_id=name, target_timerange=dict(start=1000000, duration=3000000))
        draft["tracks"].append(dict(type="text", name=name, segments=[segment]))
    (directory / "底稿").mkdir()
    for file in ("draft_content.json", "draft_info.json"):
        jobs.atomic(directory / "底稿" / file, draft)
    (directory / "定稿.srt").write_text("1\n00:00:01,000 --> 00:00:04,000\n手机短信\n", encoding="utf-8")
    (directory / "剪辑记录.md").write_text("保留原句", encoding="utf-8")
    item = dict(concept_id="phone", keyword="手机", noun="手机", subtitle_ref="手机短信",
                start_s=1.1, duration_s=1.8, corner="top_left")
    jobs.atomic(directory / "icon_brief.json", dict(items=[item]))
    return draft


class StudioEditTests(unittest.TestCase):
    def setUp(self):
        t = self.t = agents.AgentTests()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.library = t.agent.icons
        base = t.fixture.base
        for name in ("receipts", "raw", "proof"):
            (base / name).mkdir()
        self.library.runner.config["icon_samples"] = [str(base)]
        for name in ("a", "b", "bad"):
            (base / "raw" / (name + ".jpg")).write_bytes(b"raw")
            digest = hashlib.sha256(b"raw").hexdigest() if name != "bad" else "mismatch"
            jobs.atomic(base / "receipts" / (name + ".json"),
                        dict(subject="手机", style="watercolor", sha256=digest, url="private"))
        self.proof = base / "proof/a.png"
        self.proof.write_bytes(png())
        self.items = self.library.catalog()["items"]
        self.asset, = [item["asset"] for item in self.items if item.get("asset")]
        self.job = t.server.jobs.jobs[t.key]
        self.pick = dict(id="edit", features=list(edit.FEATURES), video=t.video.name, pack="six",
                         icons=dict(asset=self.asset))

    def test_records_and_selection_are_bound_to_verified_files(self):
        self.assertEqual(len(self.items), 2)
        self.assertNotIn("private", json.dumps(self.items))
        self.assertEqual({item["status"] for item in self.items}, {"已生成", "缺少透明图"})
        text, _, _ = edit.selection(self.job, self.pick, "work", "", self.library)
        self.assertIn("只复用", text)
        for invalid in (dict(video="../一号.mp4"), dict(features=["icons"]), dict(pack="unknown"),
                        dict(icons=dict(style="watercolor", limit=8)), dict(icons=dict(asset=str(self.proof))),
                        dict(icons=dict(asset=self.asset, style="watercolor")), dict(features=["draft", "draft"])):
            with self.assertRaises(ValueError):
                edit.selection(self.job, dict(self.pick, **invalid), "work", "", self.library)
        auto = dict(self.pick, icons=dict(style="watercolor"))
        for note in ("离线剪辑", "请不要联网", "仅规划", "不自动生图"):
            with self.assertRaisesRegex(ValueError, "选图"):
                edit.selection(self.job, auto, "work", note, self.library)
        self.proof.write_bytes(b"broken")
        with self.assertRaises(ValueError):
            self.library.image(self.asset)

    def test_automatic_icons_follow_the_brief_and_available_subtitle_windows(self):
        auto = dict(self.pick, icons=dict(style="watercolor"))
        text, _, _ = edit.selection(self.job, auto, "work", "", self.library)
        self.assertNotIn("最多", text)
        base = self.t.fixture.base
        words = ["手机", "药瓶", "体温计", "听诊器", "胶囊", "红细胞", "血压计", "信封", "水杯", "苹果"]
        texts, segments, items = [], [], []
        for index, word in enumerate(words):
            start = 1 + index * 5
            texts.append(dict(id=word, content=json.dumps(dict(text=word))))
            segments.append(dict(material_id=word, target_timerange=dict(start=start * 1000000, duration=2000000)))
            items.append(dict(concept_id=f"item{index}", keyword=word, noun=word, subtitle_ref=word,
                              start_s=start, duration_s=2))
        draft = dict(duration=60000000, materials=dict(texts=texts),
                     tracks=[dict(type="text", name="字幕", segments=segments)])
        manifest = base / "motion.json"
        jobs.atomic(manifest, dict(clips=[dict(id="m", start_s=6, duration_s=2)]))
        for proposal in ([], items[:1], items):
            jobs.atomic(base / "icon_brief.json", dict(items=proposal))
            path, skipped = edit.placements(base, draft, auto["icons"], self.library, manifest)
            expected = [row["keyword"] for row in proposal if row["keyword"] != "药瓶"]
            self.assertEqual([row["keyword"] for row in jobs.read(path)["items"]], expected)
            self.assertEqual(skipped, ["药瓶"] if proposal == items else [])
        with self.assertRaisesRegex(ValueError, "只复用一次"):
            edit.placements(base, draft, self.pick["icons"], self.library, None)

    def test_overlap_skips_icon_and_bad_keyword_is_rejected(self):
        base = self.t.fixture.base
        draft = rough_cut(base, self.t.fixture.source, self.t.video)
        manifest = base / "motion.json"
        jobs.atomic(manifest, dict(clips=[dict(id="m", start_s=1, duration_s=2)]))
        path, skipped = edit.placements(base, draft, self.pick["icons"], self.library, manifest)
        self.assertEqual(skipped, ["手机"])
        self.assertEqual(jobs.read(path)["items"], [])
        brief = jobs.read(base / "icon_brief.json")
        brief["items"][0].update(keyword="轮船", subtitle_ref="轮船")
        jobs.atomic(base / "icon_brief.json", brief)
        with self.assertRaisesRegex(ValueError, "原词"):
            edit.placements(base, draft, self.pick["icons"], self.library, None)

    def test_reuse_packs_once_and_never_imports(self):
        t = self.t

        def run(prompt, session, cwd, *, update=None, tools_dir=None):
            if not update:
                return "session", "执行组合", "produce"
            self.assertIn("icon_brief.json", prompt)
            rough_cut(next(cwd.glob("result-*")), t.fixture.source, cwd / "batch" / "一号_打标.mp4")
            return session, "完成底稿", "done"

        def motion(srt, folder, pack, config):
            self.assertEqual(pack, "six")
            folder.mkdir()
            file = folder / "test.mov"
            file.write_bytes(b"clip")
            manifest = folder / "kinetic_manifest.json"
            jobs.atomic(manifest, dict(clips=[dict(id="m", start_s=6, duration_s=2, path=str(file))]))
            return manifest

        with mock.patch.object(agent, "invoke", side_effect=run), mock.patch.object(edit, "render_motion", motion), \
                mock.patch.object(jobs.drafts, "assert_jianying_closed"), \
                mock.patch.object(edit.pipeline, "compose_pipeline", wraps=edit.pipeline.compose_pipeline) as compose:
            t.agent.send(t.key, "", "work", self.pick)
        compose.assert_called_once()
        self.assertIs(compose.call_args.kwargs["icon_auto_generate"], False)
        state = t.server.jobs.state(t.key)
        self.assertEqual(state["status"], "ready")
        report = jobs.read(Path(state["result_dir"]) / "制作记录.json")
        self.assertEqual((report["icons"], report["motion"]), (1, 1))
        rows = [item for item in self.library.catalog()["items"] if item["job"] == t.key]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["asset"], self.asset)
        self.assertEqual(t.video.read_bytes(), b"original")
        self.assertFalse(list(t.fixture.box.iterdir()))
