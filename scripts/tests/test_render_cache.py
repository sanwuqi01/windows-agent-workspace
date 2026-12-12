from dataclasses import replace
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import production as prod
from scripts.production_modules import read, write


def render_chapter(c):
    video = c.out / "bar.mp4"
    video.write_bytes(b"chapter video")
    return {"clips": write(c.out / "clips.json", [{"path": str(video)}]),
            "aligned": write(c.out / "aligned.json", [])}


def render_namebar(c):
    image = c.out / "name.png"
    image.write_bytes(b"namebar image")
    return {"manifest": write(c.out / "manifest.json", {"items": [{"png": str(image)}]}),
            "avoid": write(c.out / "avoid.json", {"ranges": []})}


def render_kinetic(c):
    video = c.out / "clip.mov"
    video.write_bytes(b"kinetic video")
    preview = c.out / "preview.png"
    preview.write_bytes(b"kinetic preview")
    return {"manifest": write(c.out / "kinetic_manifest.json",
                              {"clips": [{"path": str(video), "keyframe_png": str(preview)}]})}


def fake_roughcut(c):
    return {name: Path(c.params[name]) for name in ("draft", "srt")}


def fake_verify(c):
    if read(c.params["plan"]).get("fail"):
        raise ValueError("verification failed")
    return {"receipt": write(c.out / "receipt.json", {"pass": True})}


class RenderCacheTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "out"
        self.path = self.base / "task.json"
        self.recipe = {"schema_version": 1, "task": "cache test", "modules": {
            "chapter": {"chapters": "chapters.json", "style": "style.json", "srt": "subs.srt"},
            "namebar": {"spec": "doctor.json", "start_s": 0, "duration_s": 3},
            "kinetic": {"beats": "beats.json"},
        }}
        self.fixtures = ("style.json", "doctor.json", "beats.json")
        for filename in (*self.fixtures, "chapters.json"):
            write(self.base / filename, {"version": 1})
        (self.base / "subs.srt").write_text("SRT", encoding="utf-8")
        self.fonts = {}
        for name in prod.render_cache.MODULES:
            path = self.base / f"{name}.ttf"
            path.write_bytes(b"first font version")
            self.fonts[name] = path
        for name, run in {"chapter": render_chapter, "namebar": render_namebar, "kinetic": render_kinetic,
                          "roughcut": fake_roughcut, "verify": fake_verify}.items():
            patcher = patch.dict(prod.REGISTRY, {name: replace(prod.REGISTRY[name], run=run)})
            patcher.start()
            self.addCleanup(patcher.stop)
        probe = patch.object(prod.render_cache, "_probe", side_effect=self.probe)
        probe.start()
        self.addCleanup(probe.stop)

    def probe(self, script, *args, stdin=None):
        name = {"chapter-progress-bar": "chapter", "kinetic-typography": "kinetic"}.get(script.split("/")[0],
                                                                                     "namebar")
        files = {"font": str(self.fonts[name])}
        if name == "kinetic":
            # The cache resolves these using the same tool paths returned by the real probe.
            files.update(browser=str(self.fonts[name]), ffmpeg=str(self.fonts[name]))
        return {"files": files, "settings": {"runtime": name}}

    def run_recipe(self, force=None, on_progress=None):
        plan = prod.prepare(write(self.path, self.recipe))
        with prod.writer(self.root) as db:
            return prod.execute(db, self.root, plan, force, on_progress=on_progress)["steps"]

    def assert_rendered(self, steps, expected):
        renders = {name: steps[name] for name in prod.render_cache.MODULES}
        self.assertTrue(all(step["status"] == "done" for step in renders.values()), renders)
        self.assertEqual({name for name, step in renders.items() if not step["reused"]}, set(expected))

    def test_history_reverts_and_damaged_media_is_regenerated(self):
        first = self.run_recipe()
        self.assert_rendered(first, prod.render_cache.MODULES)
        self.assert_rendered(self.run_recipe(), ())
        for filename in self.fixtures:
            write(self.base / filename, {"version": 2})
        self.assert_rendered(self.run_recipe(), prod.render_cache.MODULES)
        for filename in self.fixtures:
            write(self.base / filename, {"version": 1})
        restored = self.run_recipe()
        self.assert_rendered(restored, ())
        for name in restored:
            self.assertEqual(restored[name]["attempt"], first[name]["attempt"])
            self.assertEqual(restored[name]["evidence"], first[name]["evidence"])
        # Tampering with one manifest, one referenced video, and an optional preview
        # must invalidate their respective cached renders.
        chapter_clip = Path(read(first["chapter"]["outputs"]["clips"])[0]["path"])
        info = chapter_clip.stat()
        chapter_clip.write_bytes(b"CHAPTER VIDEO")
        os.utime(chapter_clip, ns=(info.st_atime_ns, info.st_mtime_ns))
        Path(first["namebar"]["outputs"]["manifest"]).write_bytes(b"no longer JSON")
        preview = Path(read(first["kinetic"]["outputs"]["manifest"])["clips"][0]["keyframe_png"])
        preview.unlink()
        self.assert_rendered(self.run_recipe(), prod.render_cache.MODULES)

    def test_font_key_and_forced_reruns_are_module_local(self):
        self.run_recipe()
        for name in sorted(prod.render_cache.MODULES):
            self.fonts[name].write_bytes(b"new font bytes")
            changed = self.run_recipe()
            self.assert_rendered(changed, (name,))
            rerun = self.run_recipe(force=name)
            self.assert_rendered(rerun, (name,))
            self.assertNotEqual(rerun[name]["attempt"], changed[name]["attempt"])
            self.assertEqual(self.run_recipe()[name]["attempt"], rerun[name]["attempt"])
        self.recipe["modules"]["kinetic"]["workers"] = 2
        self.assert_rendered(self.run_recipe(), ())
        self.recipe["modules"]["kinetic"]["prores_mov"] = True
        self.assert_rendered(self.run_recipe(), ("kinetic",))
        self.recipe["task"] = "another task"
        self.assert_rendered(self.run_recipe(), prod.render_cache.MODULES)

    def test_chapter_keys_on_srt_and_duration_but_respects_all_gates(self):
        self.recipe["modules"]["chapter"].pop("srt")
        self.recipe["modules"]["roughcut"] = {"draft": "source/draft.json", "srt": "subs.srt"}
        self.recipe["modules"]["verify"] = {"plan": "episode.json"}
        draft = {"duration": 2_000_000, "materials": {"videos": [{"path": "original.mp4"}]}}
        source = self.base / "source"
        source.mkdir()
        draft_path = write(source / "draft.json", draft)
        write(self.base / "episode.json", {"cuts": []})
        media = source / "original.mp4"
        media.write_bytes(b"version 1")
        self.run_recipe()
        media.write_bytes(b"version 2")
        changed = self.run_recipe()
        self.assertFalse(changed["roughcut"]["reused"])
        self.assert_rendered(changed, ())
        draft["duration"] = 3_000_000
        write(draft_path, draft)
        self.assert_rendered(self.run_recipe(), ("chapter",))
        (self.base / "subs.srt").write_text("Changed SRT", encoding="utf-8")
        self.assert_rendered(self.run_recipe(), ("chapter",))
        write(self.base / "episode.json", {"cuts": [], "fail": True})
        blocked = self.run_recipe()
        self.assertEqual(blocked["verify"]["status"], "failed")
        for name in prod.render_cache.MODULES:
            self.assertEqual(blocked[name]["status"], "blocked")
            self.assertIn("elapsed_ms", blocked[name])

    def test_legacy_storage_and_progress_observe_persisted_states(self):
        self.root.mkdir()
        db = sqlite3.connect(self.root / "production.sqlite3")
        with db:
            db.execute("CREATE TABLE runs(id INTEGER PRIMARY KEY, task TEXT, created TEXT, status TEXT, "
                       "plan TEXT, steps TEXT)")
            db.execute("INSERT INTO runs(task,status,plan,steps) VALUES(?,?,?,?)",
                       (self.recipe["task"], "generated", "{}", '{"chapter": {"status": "done"}}'))
        db.close()
        progress = []

        def callback(snapshot):
            latest = prod.status(self.root, self.recipe["task"])[0]
            self.assertEqual(latest["steps"], snapshot["steps"])
            self.assertEqual(latest["status"], snapshot["status"])
            progress.append(snapshot)

        self.run_recipe(on_progress=callback)
        self.assertEqual(progress[0]["steps"]["chapter"]["status"], "running")
        self.assertEqual(progress[-1]["status"], "generated")
        progress.clear()
        hit = self.run_recipe(on_progress=callback)
        self.assert_rendered(hit, ())
        self.assertEqual(len(progress), 4)
        self.assertEqual(progress[-1]["steps"], hit)
        self.assertTrue(all(step["elapsed_ms"] >= 0 for step in hit.values()))
