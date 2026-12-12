import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from scripts import production as prod
from scripts.production_modules import ROOT, write, read
from scripts.presets import freeze


class ProductionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.root = self.base / "任务"
        src = self.base / "source"
        src.mkdir()
        self.media = src / "main.mp4"
        self.media.write_bytes(b"input")
        self.master = write(src / "draft_content.json", {
            "duration": 16000000,
            "tracks": [{"name": "主轨", "type": "video", "segments": [
                {"material_id": "voice", "target_timerange": {"start": 0, "duration": 16000000}}]}],
            "materials": {"videos": [{"id": "voice", "path": "main.mp4", "type": "video"}]},
        })
        self.demo = ROOT / "chapter-progress-bar/examples/demo16s"
        shutil.copyfile(self.demo / "subs.srt", self.base / "subs.srt")
        self.asr = self.base / "01.txt"
        self.asr.write_text("早餐怎么吃", encoding="utf-8")
        write(self.base / "plan.json", {"cuts": [{"id": "01", "must_present": ["早餐怎么吃"],
                                                 "asr_primary": "01.txt"}]})
        self.shot = self.base / "b.mov"
        self.shot.write_bytes(b"fixture")
        write(self.base / "shots.json", [{"path": "b.mov", "start_sec": 5, "duration_sec": 1}])
        self.steps = {"compose": {}, "shots": {"clips": "shots.json"}, "verify": {"plan": "plan.json"},
                      "roughcut": {"draft": "source/draft_content.json", "srt": "subs.srt"},
                      "audit": {"transcript": "subs.srt"}}
        self.recipe = {"schema_version": 1, "task": "批次A/01", "modules": self.steps,
                       "packaging": {"preset": "clinical-blue@1.0.0"}}
        self.path = self.base / "task.json"

    def invoke(self, action="run", *args, code=0):
        write(self.path, self.recipe)
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            result = prod.main([action, "--root", str(self.root), str(self.path), *map(str, args)])
        self.assertEqual(result, code, stream.getvalue()[-2000:])
        return json.loads(stream.getvalue())[0]["steps"]

    def registration(self, episode="01"):
        batch = self.base / "batch"
        batch.mkdir()
        (batch / "tag.mp4").write_bytes(b"tag")
        self.steps["register"] = {"batch_dir": "batch", "subject": "演示", "episode": episode, "dst": "tag.mp4"}
        return batch / "交付清单.json"

    def test_manual_conflict_survives_blocked_and_failed_runs(self):
        ledger = self.registration()
        self.invoke()
        data = read(ledger)
        data["episodes"][0]["files"]["draft"] = "other/draft_content.json"
        write(ledger, data)
        self.assertTrue(self.invoke("resume", code=1)["register"]["conflict"])
        self.shot.unlink()
        self.assertEqual(self.invoke("resume", code=1)["register"]["status"], "blocked")
        self.shot.write_bytes(b"recovered")
        self.assertTrue(self.invoke("resume", code=1)["register"]["conflict"])
        self.assertEqual(read(ledger), data)

    def test_episode_and_changed_evidence_rejected_before_publication(self):
        from scripts import preflight
        ledger = self.registration("02")
        self.assertFalse(preflight.inspect(self.root, prod.prepare(write(self.path, self.recipe)))["ok"])
        self.assertFalse(self.root.exists())
        self.assertIn("episode", self.invoke(code=1)["compose"]["error"])
        self.steps["register"]["episode"] = "01"
        for phase in ("verify", "compose"):
            self.asr.write_text("早餐怎么吃", encoding="utf-8")
            def mutate(data):
                if data["steps"][phase]["status"] == "done":
                    self.asr.write_text("变更证据", encoding="utf-8")
            with prod.writer(self.root) as db:
                result = prod.execute(db, self.root, prod.prepare(write(self.path, self.recipe)), on_progress=mutate)
            self.assertEqual(result["status"], "failed")
            self.assertFalse(ledger.exists())

    def test_draft_companions_preflight_theme_version_lock_restore(self):
        from scripts import preflight, versions, asset_library
        self.recipe["packaging"]["theme"] = "clinical-blue@1.0.0"
        write(self.master.with_name("draft_meta_info.json"), {"draft_materials": []})
        plan = prod.prepare(write(self.path, self.recipe))
        report = preflight.inspect(self.root, plan)
        self.assertTrue(report["ok"], report)
        self.assertFalse(self.root.exists())
        first = self.invoke()
        target = Path(first["compose"]["outputs"]["draft"])
        self.assertEqual(read(target.with_name("workbench_timeline.json"))["duration_s"], 16)
        self.assertTrue(all(s["action"] == "reuse" for s in preflight.inspect(self.root, plan)["steps"].values()))
        info = target.with_name("draft_info.json")
        info.write_bytes(b"{}")
        second = self.invoke("resume")
        self.assertFalse(second["compose"]["reused"])
        info.write_bytes(target.read_bytes())
        Path(second["compose"]["outputs"]["draft"]).with_name("draft_meta_info.json").unlink()
        self.assertFalse(self.invoke("resume")["compose"]["reused"])
        task = plan["task"]
        with prod.writer(self.root) as db:
            self.assertEqual(versions.compare(db, task, 1, 2)["compose"], "rebuilt")
            with self.assertRaisesRegex(ValueError, "产物已变化"):
                versions.change(db, task, "restore", 2, prod.Files())
            versions.change(db, task, "restore", 1, prod.Files())
            versions.change(db, task, "lock", 1, prod.Files())
            with self.assertRaisesRegex(ValueError, "锁定"):
                prod.execute(db, self.root, plan, force="compose")
            versions.change(db, task, "label", 1, prod.Files(), "首版")
            versions.change(db, task, "unlock", 1, prod.Files())
            self.assertEqual(versions.summary(db, task, prod.Files())["current"], 1)
            self.assertEqual(asset_library.summary(db, task, selected_run=1)["asset_count"], 1)
            self.assertEqual(prod.execute(db, self.root, plan)["steps"]["compose"]["outputs"]["draft"], str(target))

    def test_batch_ledger_has_one_writer_and_rejects_external_race(self):
        from scripts import draft_compose as drafts
        path = self.registration()
        args = (path.parent, "演示", "01", "tag.mp4")
        with drafts.exclusive_file(path.parent / ".ledger.writer", "busy"):
            with self.assertRaisesRegex(RuntimeError, "正在登记"):
                drafts.update_ledger(*args)
        with self.assertRaisesRegex(ValueError, "清单已变更"):
            drafts.update_ledger(*args, before_commit=lambda: write(path, {"manual": True}))
        self.assertEqual(read(path), {"manual": True})

    def test_resume_rework_media_changes_and_semantic_block(self):
        first = self.invoke()
        target = Path(first["compose"]["outputs"]["draft"])
        self.assertTrue((target.parent / "Resources").is_dir())
        self.assertEqual(read(target)["tracks"][-1]["name"], "AI空镜")
        self.assertTrue(all(v["reused"] for v in self.invoke("resume").values()))
        self.shot.write_bytes(b"changed")
        changed = self.invoke("resume")
        self.assertEqual({k for k, v in changed.items() if not v["reused"]}, {"shots", "compose"})
        self.assertTrue(target.is_file())
        again = self.invoke("rerun", "--module", "shots")
        self.assertNotEqual(again["compose"]["attempt"], changed["compose"]["attempt"])
        self.assertTrue(again["roughcut"]["reused"])
        Path(again["compose"]["outputs"]["draft"]).unlink()
        self.assertFalse(self.invoke("resume")["compose"]["reused"])
        self.asr.write_text("无关", encoding="utf-8")
        failed = self.invoke("resume", code=1)
        self.assertEqual(failed["verify"]["status"], "failed")
        self.assertEqual(failed["compose"]["status"], "blocked")
        self.asr.write_text("早餐怎么吃", encoding="utf-8")
        self.media.write_bytes(b"newer")
        recovered = self.invoke("resume")
        self.assertTrue(recovered["audit"]["reused"])
        self.assertFalse(recovered["roughcut"]["reused"])
        self.assertEqual(len(prod.status(self.root, self.recipe["task"], True)), 7)
        self.assertNotIn("review", read(target))

    def test_register_only_generated_and_guard_against_manual_edits(self):
        batch = self.base / "batch"
        batch.mkdir()
        (batch / "tag.mp4").write_bytes(b"tag")
        self.steps["register"] = {"batch_dir": "batch", "subject": "演示", "episode": "01", "dst": "tag.mp4"}
        first = self.invoke()
        path = batch / "交付清单.json"
        ledger = read(path)
        row = ledger["episodes"][0]
        self.assertNotIn("review", row)
        self.assertEqual(row["files"]["draft"], first["compose"]["outputs"]["draft"])
        self.assertEqual(row["files"]["shots"], [str(self.shot)])
        self.assertTrue(self.invoke("resume")["register"]["reused"])
        row["files"]["draft"] = "manual/draft_content.json"
        write(path, ledger)
        self.assertTrue(self.invoke("resume", code=1)["register"]["conflict"])
        self.assertEqual(read(path), ledger)
        self.recipe["packaging"] = {"preset": "editorial-dark"}
        self.invoke("rerun", "--module", "register")
        updated = read(path)["episodes"][0]
        self.assertNotIn("shots", updated["files"])
        self.assertNotIn("review", updated)

    def test_batch_waits_for_external_files_and_recovers(self):
        other = write(self.base / "other.json", {"schema_version": 1, "task": "批次A/02",
                                                 "modules": {"audit": {"transcript": "subs.srt"}}})
        self.shot.unlink()
        waiting = self.invoke("batch", other, code=1)
        self.assertEqual(waiting["shots"]["status"], "waiting")
        self.assertEqual(prod.status(self.root, "批次A/02")[0]["status"], "generated")
        self.shot.write_bytes(b"replacement")
        self.assertTrue(self.invoke("resume")["verify"]["reused"])

    def test_preset_disabled_and_bad_inputs(self):
        self.recipe["packaging"] = {"preset": "editorial-dark@1.0.0"}
        self.shot.unlink()
        steps = self.invoke()
        self.assertNotIn("shots", steps)
        self.assertEqual(len(read(steps["compose"]["outputs"]["draft"])["tracks"]), 1)
        self.steps["sfx"] = {}
        self.recipe.pop("packaging")
        with self.assertRaisesRegex(ValueError, "缺少依赖"):
            prod.prepare(write(self.path, self.recipe))
        self.steps.pop("sfx")
        self.steps["compose"]["skip_process_check"] = True
        with self.assertRaisesRegex(ValueError, "未知参数"):
            prod.prepare(write(self.path, self.recipe))

    def test_exclusive_writer_and_crash_recovery(self):
        with prod.writer(self.root) as db:
            with self.assertRaisesRegex(RuntimeError, "正在写入"):
                with prod.writer(self.root):
                    self.fail()
            db.execute("INSERT INTO runs(task,status,steps,plan) VALUES('aborted','running','{}','{}')")
        with prod.writer(self.root):
            self.assertEqual(prod.status(self.root)[0]["status"], "interrupted")
        with self.assertRaises(ValueError):
            with prod.writer(ROOT / "outputs"):
                self.fail()

    def test_icon_preflight_and_compile_share_final_captions(self):
        from scripts import preflight
        self.recipe["modules"] = {"roughcut": self.steps["roughcut"], "icons": {"brief": "brief.json"}}
        master = read(self.master)
        master["materials"]["texts"] = [{"id": "caption", "content": json.dumps({"text": "收到短信"})}]
        master["tracks"].append({"name": "字幕", "type": "text", "segments": [
            {"material_id": "caption", "target_timerange": {"start": 8_000_000, "duration": 2_000_000}}]})
        write(self.master, master)
        item = {"concept_id": "phone", "keyword": "短信", "start_s": 2, "duration_s": 1.8}
        brief = {"episode_id": "01", "duration_s": 16, "items": [item]}
        write(self.base / "brief.json", brief)
        plan = prod.prepare(write(self.path, self.recipe))
        report = preflight.inspect(self.root, plan)
        self.assertIn("未命中字幕原词", report["steps"]["icons"]["reason"])
        self.assertFalse(self.root.exists())
        self.assertIn("未命中字幕原词", self.invoke(code=1)["icons"]["error"])
        item["start_s"] = 8
        write(self.base / "brief.json", brief)
        report = preflight.inspect(self.root, plan)
        self.assertTrue(report["ok"], report)
        track = next(t for t in report["timeline"]["tracks"] if t["kind"] == "icons")
        self.assertEqual(track["ranges"][0]["label"], "短信")
        target = self.invoke("resume")["icons"]["outputs"]["placements"]
        placement = read(target)["items"][0]
        self.assertEqual(placement["keyword"], "短信")
        self.assertIn("智能手机", placement["visual_subject"])
        master["tracks"].pop()
        write(self.master, master)
        item.update(keyword="白粥", visual_subject="一碗白粥")
        write(self.base / "brief.json", brief)
        self.assertTrue(preflight.inspect(self.root, plan)["ok"])
        target = self.invoke("resume")["icons"]["outputs"]["placements"]
        self.assertEqual(read(target)["caption_basis"], "srt")

    def test_icons_respect_shot_ranges(self):
        self.recipe["modules"] = {"shots": self.steps["shots"], "icons": {"brief": "brief.json"}}
        brief = {"episode_id": "01", "duration_s": 16, "items": [{"concept_id": "apple", "visual_subject": "一颗红苹果",
                  "subtitle_ref": "苹果", "start_s": 5, "duration_s": 2, "corner": "top_right"}]}
        write(self.base / "brief.json", brief)
        self.assertEqual(self.invoke(code=1)["icons"]["status"], "failed")
        brief["items"][0]["start_s"] = 8
        write(self.base / "brief.json", brief)
        self.assertTrue(self.invoke("resume")["shots"]["reused"])

    def test_storyboard_compile_no_generation(self):
        import hashlib
        text = "早餐怎么吃"
        (self.base / "text.txt").write_text(text, encoding="utf-8")
        write(self.base / "story.json", {"schema_version": 2, "mode": "kuaizi_only", "mixed": True,
              "source_sha256": hashlib.sha256(text.encode()).hexdigest(), "code_shots": [],
              "kuaizi_shots": [{"source_sentence": text, "summary": text, "style": "warmReal",
                                "start": 0, "end": len(text), "anchor": "早餐食物"}]})
        self.recipe["modules"] = {"storyboard": {"manuscript": "text.txt", "storyboard": "story.json"}}
        output = self.invoke()["storyboard"]["outputs"]["batch"]
        self.assertIn("早餐食物", Path(output).read_text(encoding="utf-8"))

    def test_real_render_frozen_styles_and_partial_rerun(self):
        font = next((Path(p) for p in ("/System/Library/Fonts/STHeiti Medium.ttc",
                    "C:/Windows/Fonts/msyh.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
                     if Path(p).is_file()), None)
        if not font or not shutil.which("ffmpeg"):
            self.skipTest("需要中文字体和 ffmpeg")
        style = read(self.demo / "style.json")
        style["font"]["path"] = str(font)
        write(self.base / "style.json", style)
        write(self.base / "doctor.json", {"name": "甲乙", "org": "演示科室", "title": "医师"})
        self.recipe["packaging"]["overrides"] = {"chapter": {"params": {"style": "style.json"}}}
        freeze(self.base / "locked.json", self.recipe["packaging"], self.base)
        self.recipe["packaging"] = {"frozen": "locked.json"}
        self.steps["chapter"] = {"chapters": str(self.demo / "chapters.json")}
        self.steps["namebar"] = {"spec": "doctor.json", "start_s": 0, "duration_s": 3,
                                 "font_heavy": str(font), "font_regular": str(font)}
        first = self.invoke()
        draft = read(first["compose"]["outputs"]["draft"])
        self.assertEqual([t["name"] for t in draft["tracks"]], ["主轨", "AI空镜", "章节进度条", "医生人名条"])
        video = read(first["chapter"]["outputs"]["clips"])[0]["path"]
        self.assertEqual(Path(video).suffix, ".mov")
        subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", video, "-f", "null", "-"], check=True)
        write(self.base / "doctor.json", {"name": "乙丙", "org": "演示科室", "title": "医师"})
        again = self.invoke("resume")
        self.assertEqual({k for k, v in again.items() if not v["reused"]}, {"namebar", "compose"})

    def test_workspace_guard_before_db_and_invalid_output_contract(self):
        write(self.path, self.recipe)
        bad = self.master.parent / "run"
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(prod.main(["run", "--root", str(bad), str(self.path)]), 2)
        self.assertFalse(bad.exists())
        with self.assertRaisesRegex(ValueError, "产物"):
            prod.Files().outputs("compose", {"other": self.master})
        self.assertEqual(set(prod.module_schema()["properties"]), set(prod.catalog()))

    def test_new_module_contract_works_without_editing_scheduler(self):
        from scripts.production_modules import module
        @module("test_extension", {"source_file": "file"}, "artifact", requires=("audit",))
        def extension(c):
            return {"artifact": write(c.out / "data.json", {"audit": read(c.upstream["audit"]["report"])["pass"]})}
        self.addCleanup(prod.REGISTRY.pop, "test_extension")
        self.recipe["modules"] = {"test_extension": {"source_file": "subs.srt"}, "audit": self.steps["audit"]}
        first = self.invoke()
        self.assertTrue(read(first["test_extension"]["outputs"]["artifact"])["audit"])
        self.assertTrue(self.invoke("resume")["test_extension"]["reused"])
