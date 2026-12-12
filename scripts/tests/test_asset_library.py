from contextlib import closing, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import asset_library as library


class AssetLibraryTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))
        self.db = self.enterContext(closing(sqlite3.connect(":memory:", isolation_level=None)))
        self.db.row_factory = sqlite3.Row
        library.initialize(self.db)

    def file(self, name, data):
        file = self.path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        return file

    def json(self, name, data):
        return self.file(name, json.dumps(data).encode("utf-8"))

    def state(self, output, file, **extra):
        return {"status": "done", "outputs": {output: str(file)}, **extra}

    def shots(self, *paths):
        clips = self.json("shots/clips.json", [
            {"path": str(path), "start_sec": number, "duration_sec": 1, "label": "心脏", "style": "medical3d"}
            for number, path in enumerate(paths)
        ])
        return {"shots": self.state("clips", clips)}

    def test_dedup_history_no_rehash_and_explicit_review(self):
        first = self.file("shots/heart.mp4", b"heart")
        second = self.file("shots/copy.mp4", b"heart")
        steps = self.shots(first, second)
        self.assertEqual(library.record_run(self.db, "一期", 1, steps), 2)
        assets = library.summary(self.db, "一期")
        self.assertEqual((assets["asset_count"], assets["usage_count"], assets["unique_bytes"],
                          assets["logical_bytes"], assets["reused_count"]), (1, 2, 5, 10, 0))
        self.assertEqual(assets["assets"][0]["style"], "medical3d")
        asset_id = assets["assets"][0]["id"]
        self.assertEqual(library.find(self.db, query="心脏")[0]["id"], asset_id)
        with self.assertRaisesRegex(ValueError, "尚未标记"):
            library.select(self.db, asset_id)
        with patch.object(library, "_digest", side_effect=AssertionError("重复读媒体")):
            library.record_run(self.db, "二期", 2, steps)
            library.record_run(self.db, "二期", 2, steps)
            self.assertEqual(library.summary(self.db, "二期")["reused_count"], 2)
            self.assertEqual(len(library.find(self.db, asset_id=asset_id)), 4)
        library._approve(self.db, asset_id, "reusable", "审核人", "心脏空镜可跨期")
        first.write_bytes(b"wrong")
        self.assertEqual(Path(library.select(self.db, asset_id)["path"]), second.resolve())
        second.unlink()
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            library.select(self.db, asset_id)
        library._approve(self.db, asset_id, "blocked", "审核人", "撤回")
        self.assertEqual(library.summary(self.db, "一期")["assets"][0]["review_status"], "blocked")

    def test_observes_current_media_and_packed_icon_original(self):
        chapter = self.file("chapter/chapter.mp4", b"chapter")
        namebar = self.file("namebar/name.png", b"name")
        motion = self.file("kinetic/title.mov", b"motion")
        sound = self.file("sfx/whoosh.wav", b"sound")
        original = self.file("cache/heart.png", b"icon")
        packed = self.file("compose/Resources/heart.png", b"icon")
        voice = self.file("compose/voice.mp4", b"voice")
        draft = self.json("compose/draft_content.json", {
            "materials": {"videos": [{"id": "icon", "path": str(packed)}, {"id": "voice", "path": str(voice)}]},
            "tracks": [{"segments": [{"material_id": "voice"}]}, {
                "hunyuan_icon_managed": True,
                "segments": [{"material_id": "icon", "target_timerange": {"start": 1_000_000, "duration": 2_000_000}}],
            }],
        })
        (draft.parent / "execution.log").write_text("warning\n" + json.dumps(
            {"ok": True, "icons": {"items": [{"concept_id": "heart", "alpha_png": str(original), "start_s": 1}]}},
            indent=2,
        ), encoding="utf-8")
        self.json("namebar/spec.json", {"preset": "doctor"})
        steps = {
            "chapter": self.state("clips", self.json("chapter/clips.json", [{"path": chapter.name}])),
            "namebar": self.state("manifest", self.json("namebar/manifest.json", {"items": [{"png": namebar.name}]})),
            "kinetic": self.state("manifest", self.json("kinetic/manifest.json", {
                "clips": [{"path": motion.name, "layout": "stacked", "keyframe_png": "preview.png"}],
            })),
            "sfx": self.state("plan", self.json("sfx/plan.json", {"items": [{"path": sound.name, "category": "whoosh"}]})),
            "icons": self.state("placements", self.json("placements.json", {
                "style_id": "frosted_3d", "items": [{"concept_id": "heart", "start_s": 1}, {
                    "concept_id": "unused", "start_s": 5,
                }],
            })),
            "compose": self.state("draft", draft, directory=str(draft.parent)),
        }
        library.record_run(self.db, "assets", 1, steps)
        assets = {item["category"]: item for item in library.summary(self.db, "assets")["assets"]}
        self.assertEqual(set(assets), {"chapter", "namebar", "motion", "sfx", "icon"})
        self.assertEqual(assets["namebar"]["style"], "doctor")
        self.assertEqual(assets["icon"]["style"], "frosted_3d")
        self.assertEqual(assets["icon"]["path"], str(packed.resolve()))
        self.assertEqual(assets["icon"]["original_path"], str(original.resolve()))
        self.assertEqual(assets["icon"]["timing"], {"start_s": 1, "duration_s": 2})

    def test_index_rolls_back_if_output_missing_or_changed(self):
        file = self.file("shot.mp4", b"source")
        steps = self.shots(file, self.path / "absent.mp4")
        with self.assertRaises(FileNotFoundError):
            library.record_run(self.db, "task", 1, steps)
        self.assertIsNone(library.summary(self.db, "task")["run_id"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM asset_library_assets").fetchone()[0], 0)
        steps = self.shots(file)
        clips = steps["shots"]["outputs"]["clips"]
        steps["shots"]["evidence"] = {"clips": {
            "path": clips, "sha256": library._digest(Path(clips)), "references": {str(file.resolve()): "stale"},
        }}
        with self.assertRaisesRegex(ValueError, "内容已变化"):
            library.record_run(self.db, "task", 2, steps)
        self.assertIsNone(library.summary(self.db, "task")["run_id"])

    def test_cost_replay_conflict_and_independent_currencies(self):
        params = {"task": "task", "reference": "bill-1", "amount": "0.10", "currency": "usd", "source": "provider"}
        library.add_cost(self.db, **params)
        library.add_cost(self.db, **params)
        with self.assertRaisesRegex(ValueError, "不同内容"):
            library.add_cost(self.db, **{**params, "amount": "1.00"})
        library.add_cost(self.db, **{**params, "reference": "bill-2", "amount": "0.20"})
        library.add_cost(self.db, **{**params, "reference": "bill-3", "currency": "CNY", "amount": "1000"})
        library.add_cost(self.db, **{**params, "task": "other"})
        self.assertEqual(library.summary(self.db, "task")["costs_by_currency"], {"CNY": "1000", "USD": "0.3"})

    def test_old_database_read_is_empty(self):
        with closing(sqlite3.connect(":memory:")) as bare:
            bare.row_factory = sqlite3.Row
            self.assertEqual(library.summary(bare, "legacy")["assets"], [])
            self.assertEqual(library.find(bare), [])
            self.assertFalse(library._exists(bare))

    def test_cli_review_select_and_export(self):
        import production

        root = self.path / "production"
        media = self.file("ready.mp4", b"ready")
        with production.writer(root) as db:
            db.execute(
                "INSERT INTO runs(id,task,status,steps) VALUES(1,?,?,?)",
                ("测试", "generated", json.dumps(self.shots(media))),
            )
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(library.main(["--root", str(root), "index", "--task", "测试"]), 0)
        self.assertEqual(json.loads(output.getvalue())["asset_count"], 1)
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(library.main([
                "--root", str(root), "review", "1", "--status", "reusable", "--reviewer", "编导",
            ]), 0)
        self.assertEqual(json.loads(output.getvalue())["review_status"], "reusable")
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(library.main(["--root", str(root), "export", "1", "1"]), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(len(result["assets"]), 1)
        self.assertEqual(result["assets"][0]["path"], str(media.resolve()))
