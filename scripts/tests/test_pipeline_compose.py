import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pipeline_compose as pipeline


class PipelineComposeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "source"
        self.source.mkdir()
        self.draft = self.source / "draft_content.json"
        (self.source / "voice.mp4").write_bytes(b"source video")
        (self.root / "voice.wav").write_bytes(b"source audio")
        (self.source / "draft_meta_info.json").write_bytes('{"draft_name":"整个流程"}'.encode("utf-8"))
        (self.source / "draft_info.json").write_bytes(b'{"older":true}')
        self.write_json(self.draft, {
            "duration": 20_000_000,
            "tracks": [
                {"name": "主口播", "type": "video", "segments": [
                    {"id": "voice-segment", "material_id": "voice", "render_index": 0,
                     "target_timerange": {"start": 0, "duration": 20_000_000},
                     "clip": {"rotation": 2.0}},
                ]},
                {"name": "字幕", "type": "text", "segments": [{"material_id": "subtitle"}]},
                {"name": "口播音轨", "type": "audio", "segments": [{"material_id": "voice-audio"}]},
            ],
            "materials": {
                "videos": [{"id": "voice", "path": "voice.mp4", "type": "video"}],
                "audios": [{"id": "voice-audio", "local_path": "../voice.wav"}],
                "texts": [{"id": "subtitle", "content": json.dumps({
                    "text": "，先检查，再复诊。",
                    "styles": [{"range": [0, 9], "font_size": 12}],
                }, ensure_ascii=False)}],
            },
        })
        self.original = self.draft.read_bytes()
        self.clips = {
            "empty_shots": self.clip_manifest("empty", 2, 2),
            "chapter_bar": self.clip_manifest("chapter", 0, 20),
            "kinetic_clips": self.clip_manifest("kinetic", 10, 2),
        }

    @staticmethod
    def write_json(path, data):
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def clip_manifest(self, name, start, duration):
        media = self.root / (name + ".mp4")
        media.write_bytes(name.encode())
        return self.write_json(self.root / (name + ".json"), [
            {"path": media.name, "start_sec": start, "duration_sec": duration},
        ])

    def namebar_manifest(self):
        png = self.root / "namebar.png"
        Image.new("RGBA", (1080, 1920), (255, 255, 255, 128)).save(png)
        return self.write_json(self.root / "namebar.json", {
            "schema_version": 1, "items": [{"png": png.name, "start_s": 4, "duration_s": 2}],
        })

    def icon_placements(self, start=7):
        png = self.root / "icon.png"
        Image.new("RGBA", (512, 512), (255, 245, 137, 128)).save(png)
        return self.write_json(self.root / "icons.json", {
            "schema_version": 3, "items": [
                {"concept_id": "clinic", "source": str(png), "already_transparent": True,
                 "start_s": start, "duration_s": 1.5},
            ],
        })

    def sfx_manifest(self):
        sfx_root = self.root / "sfx"
        catalog = json.loads((pipeline.ROOT / "kinetic-sfx/catalog.json").read_text(encoding="utf-8"))
        sample = sfx_root / catalog["categories"]["paper_reveal"]["files"][0].replace("\\", "/")
        sample.parent.mkdir(parents=True)
        sample.write_bytes(b"fixture for audio binding")
        manifest = self.write_json(self.root / "kinetic_manifest.json", {
            "sfx_events": [{"time_s": 10, "beat_id": "b1", "sfx_category": "paper_reveal"}],
        })
        return manifest, sfx_root

    def cli(self, script, *args):
        run = subprocess.run([sys.executable, "-B", "-X", "utf8", str(pipeline.ROOT / script), *map(str, args)],
                             capture_output=True, encoding="utf-8", check=False)
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        return run.stdout

    @staticmethod
    def normalize(draft_path):
        # Rename generated IDs consistently with their references and make the
        # two destination roots comparable. All other values and list order stay exact.
        namespaces = {}
        root = str(draft_path.parent)

        def normalize_value(value):
            if isinstance(value, str):
                if re.fullmatch(r"[0-9A-F]{32}|[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}", value):
                    return namespaces.setdefault(value, f"$ID{len(namespaces)}")
                if value.startswith(root) and value[len(root):len(root) + 1] in ("/", "\\"):
                    return "$DRAFT" + value[len(root):]
                return value
            if isinstance(value, dict):
                return {key: normalize_value(item) for key, item in value.items()}
            if isinstance(value, list):
                return [normalize_value(item) for item in value]
            return value

        return normalize_value(json.loads(draft_path.read_bytes()))

    def test_full_cli_matches_serial_with_and_without_pack(self):
        namebar, icons = self.namebar_manifest(), self.icon_placements()
        kinetic, sfx_root = self.sfx_manifest()
        cache_dir = self.root / "icons"
        compose = "scripts/draft_compose.py"

        def overlay(source, name, layer, clips_key):
            destination = self.root / f"serial-{layer}"
            self.cli(compose, "overlay", "--draft", source, "--clips", self.clips[clips_key],
                     "--out", destination, "--render-index", layer, "--track-name", name)
            return destination / self.draft.name

        serial = overlay(self.draft, "AI空镜", 10000, "empty_shots")
        serial = overlay(serial, "章节进度条", 11000, "chapter_bar")
        self.cli("namebar/cli.py", "inject", "--draft", serial, "--manifest", namebar)
        self.cli("hunyuan-icon-gen/cli.py", "inject", icons, "--cache-dir", cache_dir, "--draft", serial)
        serial = overlay(serial, "纯文字排版", 12000, "kinetic_clips")
        self.cli("kinetic-sfx/attach_sfx.py", kinetic, "--draft", serial,
                 "--sfx-root", sfx_root, "--plan-out", self.root / "sfx_plan.json", "--check-files")
        self.cli(compose, "repair-editable", serial)
        self.cli(
            compose, "clean-subtitles", serial,
            "--font-path", pipeline.drafts._DEFAULT_SUBTITLE_FONT_PATH,
            "--apply-shadow",
        )
        serial_packed = self.root / "serial-packed"
        self.cli(compose, "pack-draft", serial, "--out-dir", serial_packed)

        args = ["--draft", self.draft, "--namebar-manifest", namebar, "--icon-placements", icons,
                "--icon-cache-dir", cache_dir, "--kinetic-manifest", kinetic, "--sfx-root", sfx_root]
        for key, value in self.clips.items():
            args.extend(("--" + key.replace("_", "-"), value))
        for packed, expected in ((False, serial), (True, serial_packed / self.draft.name)):
            with self.subTest(packed=packed):
                out = self.root / f"pipeline-{packed}"
                result = json.loads(self.cli("scripts/pipeline_compose.py", *args, "--out-dir", out,
                                             *(["--pack"] if packed else [])))
                actual = out / self.draft.name
                actual_bytes = actual.read_bytes()
                self.assertEqual(actual_bytes, (out / "draft_info.json").read_bytes())
                normalized = self.normalize(actual)
                self.assertEqual(normalized, self.normalize(expected))
                tracks = normalized["tracks"]
                overlays = [track for track in tracks if track.get("draft_compose_source") == "overlay"]
                self.assertEqual([track["segments"][0]["render_index"] for track in overlays],
                                 [10000, 11000, 11200, 11500, 12000])
                self.assertTrue(tracks[-1]["kinetic_sfx_managed"])
                self.assertEqual(tracks[0]["segments"][0]["clip"]["rotation"], 2.0)
                self.assertEqual(tracks[0]["segments"][0]["clip"]["scale"], {"x": 1.0, "y": 1.0})
                self.assertEqual(normalized["materials"]["videos"][0]["check_flag"], 63487)
                subtitle = json.loads(normalized["materials"]["texts"][0]["content"])
                self.assertEqual(subtitle["text"], "先检查 再复诊")
                self.assertEqual(subtitle["styles"][0]["range"], [0, 7])
                self.assertEqual(
                    subtitle["styles"][0]["font"]["path"],
                    pipeline.drafts._DEFAULT_SUBTITLE_FONT_PATH,
                )
                self.assertEqual(
                    subtitle["styles"][0]["shadows"],
                    [pipeline.drafts._DEFAULT_SUBTITLE_SHADOW],
                )

                checked = json.loads(self.cli(compose, "verify-draft", actual, "--json"))
                serial_checked = json.loads(self.cli(compose, "verify-draft", expected, "--json"))
                self.assertEqual(checked.pop("sha256"), hashlib.sha256(actual_bytes).hexdigest())
                self.assertEqual(result["sha256"], hashlib.sha256(actual_bytes).hexdigest())
                serial_checked.pop("sha256")
                self.assertTrue(checked["ok"])
                self.assertEqual(checked, serial_checked)
                if packed:
                    meta_out = json.loads((out / "draft_meta_info.json").read_text(encoding="utf-8"))
                    meta_group0 = next(g for g in meta_out["draft_materials"] if g["type"] == 0)["value"]
                    self.assertEqual(len(meta_group0), 8)
                    resources = sorted(p.relative_to(out) for p in (out / "Resources").rglob("*") if p.is_file())
                    self.assertEqual(len(resources), 8)
                    for resource in resources:
                        self.assertEqual((out / resource).read_bytes(), (serial_packed / resource).read_bytes())
                        self.assertFalse((out / resource).samefile(serial_packed / resource))
                    self.assertFalse((out / resources[0]).samefile(self.source / "voice.mp4"))
                else:
                    self.assertEqual((out / "draft_meta_info.json").read_bytes(),
                                     (self.source / "draft_meta_info.json").read_bytes())
                    self.assertFalse((out / "voice.mp4").samefile(self.source / "voice.mp4"))
        self.assertEqual(self.draft.read_bytes(), self.original)
        self.assertEqual((self.source / "draft_info.json").read_bytes(), b'{"older":true}')

    def test_checks_process_and_reads_source_once_with_isolated_imports(self):
        namebar, icons = self.namebar_manifest(), self.icon_placements()
        kinetic, sfx_root = self.sfx_manifest()
        reads = []
        read_bytes = Path.read_bytes

        def track_reads(path):
            reads.append(path)
            return read_bytes(path)

        sentinels = {name: ModuleType(name) for name in ("namebar", "paths", "schema", "png", "plan_icons", "remove_bg",
                                                         "namebar_track", "icon_track", "attach_sfx")}
        original_path = sys.path[:]
        with (patch.dict(sys.modules, sentinels),
              patch.object(pipeline.drafts, "assert_jianying_closed") as check,
              patch.object(Path, "read_bytes", track_reads)):
            result = pipeline.compose_pipeline(
                self.draft, self.root / "once", **self.clips, namebar_manifest=namebar, icon_placements=icons,
                icon_cache_dir=self.root / "icon-cache", kinetic_manifest=kinetic, sfx_root=str(sfx_root),
            )
            check.assert_called_once_with()
            self.assertEqual([path for path in reads if path.suffix == ".json"], [self.draft])
            self.assertEqual(sys.path, original_path)
            for name, module in sentinels.items():
                self.assertIs(sys.modules[name], module)
            self.assertFalse(any(name.startswith("_pipeline_compose_") for name in sys.modules))
        self.assertTrue(result["ok"])

    def test_icon_avoids_current_empty_shots_and_namebar_before_assets(self):
        namebar = self.namebar_manifest()
        out = self.root / "rejected"
        for start, track in ((2.5, "AI空镜"), (4.5, "医生人名条")):
            with self.subTest(track=track):
                with self.assertRaisesRegex(ValueError, track):
                    pipeline.compose_pipeline(
                        self.draft, out, **self.clips, namebar_manifest=namebar,
                        icon_placements=self.icon_placements(start), icon_cache_dir=self.root / "icons",
                    )
                self.assertFalse(out.exists())
                self.assertFalse((self.root / "icons").exists())
        self.assertEqual(self.draft.read_bytes(), self.original)

    def test_rejects_running_jianying_before_reading_draft(self):
        out = self.root / "rejected"
        with (patch.object(pipeline.drafts, "assert_jianying_closed", side_effect=RuntimeError("剪映仍在运行")),
              patch.object(Path, "read_bytes") as read):
            with self.assertRaisesRegex(RuntimeError, "剪映仍在运行"):
                pipeline.compose_pipeline(self.draft, out, **self.clips)
            read.assert_not_called()
        self.assertFalse(out.exists())

    def test_rejects_non_plaintext_invalid_and_existing_output(self):
        out = self.root / "untouched"
        for prefix in (b"encrypted", b" ", b"\xef\xbb\xbf"):
            with self.subTest(prefix=prefix):
                self.draft.write_bytes(prefix + self.original)
                with self.assertRaisesRegex(ValueError, "草稿首字节"):
                    pipeline.compose_pipeline(self.draft, out, **self.clips)
                self.assertFalse(out.exists())
        self.draft.write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "源草稿校验失败"):
            pipeline.compose_pipeline(self.draft, out, **self.clips)
        self.draft.write_bytes(self.original)
        out.mkdir()
        sentinel = out / "keep"
        sentinel.write_bytes(b"keep")
        with self.assertRaisesRegex(ValueError, "新的独立目录"):
            pipeline.compose_pipeline(self.draft, out, **self.clips)
        self.assertEqual(list(out.iterdir()), [sentinel])
        with self.assertRaisesRegex(ValueError, "源草稿目录"):
            pipeline.compose_pipeline(self.draft, self.source / "inside", **self.clips)
        with patch.object(pipeline, "READ_ONLY_ROOTS", (self.root / "archive",)):
            with self.assertRaisesRegex(ValueError, "只读素材"):
                pipeline.compose_pipeline(self.draft, self.root / "archive/out", **self.clips)

    def test_stage_failure_leaves_no_partial_directory_and_can_retry(self):
        out = self.root / "packed"
        with patch.object(pipeline.shutil, "copyfile", side_effect=OSError("模拟复制失败")):
            with self.assertRaisesRegex(OSError, "模拟复制失败"):
                pipeline.compose_pipeline(self.draft, out, **self.clips, pack=True)
        self.assertFalse(out.exists())
        self.assertEqual(list(self.root.glob(".pipeline-compose-*")), [])
        self.assertEqual(self.draft.read_bytes(), self.original)
        result = pipeline.compose_pipeline(self.draft, out, **self.clips, pack=True)
        self.assertTrue(result["ok"])
        self.assertTrue(pipeline.drafts.verify_draft(out / self.draft.name)["ok"])

    def test_subtitle_style_defaults_and_overrides(self):
        out_default = self.root / "sub-default"
        self.cli("scripts/pipeline_compose.py", "--draft", self.draft, "--out-dir", out_default)
        sub_default = json.loads(
            json.loads((out_default / self.draft.name).read_bytes())["materials"]["texts"][0]["content"]
        )
        self.assertEqual(sub_default["text"], "先检查 再复诊")
        self.assertEqual(sub_default["styles"][0]["font"]["path"], pipeline.drafts._DEFAULT_SUBTITLE_FONT_PATH)
        self.assertEqual(sub_default["styles"][0]["shadows"], [pipeline.drafts._DEFAULT_SUBTITLE_SHADOW])

        out_no_style = self.root / "sub-no-style"
        self.cli(
            "scripts/pipeline_compose.py", "--draft", self.draft, "--out-dir", out_no_style,
            "--no-subtitle-style",
        )
        sub_no_style = json.loads(
            json.loads((out_no_style / self.draft.name).read_bytes())["materials"]["texts"][0]["content"]
        )
        self.assertEqual(sub_no_style["text"], "先检查 再复诊")
        self.assertNotIn("font", sub_no_style["styles"][0])
        self.assertNotIn("shadows", sub_no_style["styles"][0])

        out_empty_font = self.root / "sub-empty-font"
        self.cli(
            "scripts/pipeline_compose.py", "--draft", self.draft, "--out-dir", out_empty_font,
            "--subtitle-font", "",
        )
        sub_empty_font = json.loads(
            json.loads((out_empty_font / self.draft.name).read_bytes())["materials"]["texts"][0]["content"]
        )
        self.assertNotIn("font", sub_empty_font["styles"][0])
        self.assertEqual(sub_empty_font["styles"][0]["shadows"], [pipeline.drafts._DEFAULT_SUBTITLE_SHADOW])

        out_custom = self.root / "sub-custom"
        self.cli(
            "scripts/pipeline_compose.py", "--draft", self.draft, "--out-dir", out_custom,
            "--subtitle-font", "C:/Fonts/Custom.otf",
        )
        sub_custom = json.loads(
            json.loads((out_custom / self.draft.name).read_bytes())["materials"]["texts"][0]["content"]
        )
        self.assertEqual(sub_custom["styles"][0]["font"]["path"], "C:/Fonts/Custom.otf")
        self.assertEqual(sub_custom["styles"][0]["shadows"], [pipeline.drafts._DEFAULT_SUBTITLE_SHADOW])

    def test_rejects_duplicate_tool_layers_without_rewriting_source(self):
        for key, clips in self.clips.items():
            with self.subTest(key=key):
                first = self.root / key
                pipeline.compose_pipeline(self.draft, first, **{key: clips})
                src = first / self.draft.name
                original = src.read_bytes()
                second = self.root / (key + "-again")
                with self.assertRaisesRegex(ValueError, "母稿"):
                    pipeline.compose_pipeline(src, second, **{key: clips})
                self.assertFalse(second.exists())
                self.assertEqual(src.read_bytes(), original)
                data = json.loads(original)
                data["tracks"][-1].pop("draft_compose_source")
                self.write_json(src, data)
                pipeline.compose_pipeline(src, second, **{key: clips})
                self.assertEqual(len(json.loads((second / src.name).read_bytes())["tracks"]),
                                 len(data["tracks"]) + 1)

    def test_optional_and_empty_overlay_layers_skipped(self):
        out_omitted = self.root / "no-overlays"
        result = json.loads(self.cli("scripts/pipeline_compose.py", "--draft", self.draft, "--out-dir", out_omitted))
        self.assertTrue(result["ok"])
        data = json.loads((out_omitted / self.draft.name).read_bytes())
        overlays = [track for track in data["tracks"] if track.get("draft_compose_source") == "overlay"]
        self.assertEqual(overlays, [])

        empty_list = self.write_json(self.root / "empty_list.json", [])
        empty_manifest = self.write_json(self.root / "empty_manifest.json", {"schema_version": 6, "clips": []})
        out_empty = self.root / "empty-overlays"
        result2 = json.loads(self.cli(
            "scripts/pipeline_compose.py", "--draft", self.draft, "--out-dir", out_empty,
            "--empty-shots", empty_list,
            "--chapter-bar", empty_list,
            "--kinetic-clips", empty_manifest,
        ))
        self.assertTrue(result2["ok"])
        data2 = json.loads((out_empty / self.draft.name).read_bytes())
        overlays2 = [track for track in data2["tracks"] if track.get("draft_compose_source") == "overlay"]
        self.assertEqual(overlays2, [])

        bad_dict = self.write_json(self.root / "bad_dict.json", {"clips": []})
        with self.assertRaisesRegex(ValueError, "clips 必须是数组"):
            pipeline.compose_pipeline(self.draft, self.root / "bad-empty-shots", empty_shots=bad_dict)

    def test_kinetic_clips_accepts_kinetic_manifest_directly(self):
        media = self.root / "beat_01.mov"
        media.write_bytes(b"kinetic mov")
        list_clips = self.write_json(self.root / "kinetic_list.json", [
            {"path": media.name, "start_sec": 10.5, "duration_sec": 2.0, "label": "b1"},
        ])
        manifest_clips = self.write_json(self.root / "kinetic_direct_manifest.json", {
            "schema_version": 6,
            "fps": 30,
            "width": 1080,
            "height": 1920,
            "codec": "png",
            "alpha_mode": "straight",
            "clips": [
                {
                    "id": "b1",
                    "layout": "cross_overlap",
                    "path": media.name,
                    "start_s": 10.5,
                    "duration_s": 2.0,
                    "subtitle_ref": "先检查",
                }
            ],
            "sfx_events": [],
        })
        out_list = self.root / "kinetic-from-list"
        out_manifest = self.root / "kinetic-from-manifest"
        self.cli("scripts/pipeline_compose.py", "--draft", self.draft, "--out-dir", out_list,
                 "--kinetic-clips", list_clips)
        self.cli("scripts/pipeline_compose.py", "--draft", self.draft, "--out-dir", out_manifest,
                 "--kinetic-clips", manifest_clips)
        self.assertEqual(
            self.normalize(out_list / self.draft.name),
            self.normalize(out_manifest / self.draft.name),
        )
        data = json.loads((out_manifest / self.draft.name).read_bytes())
        kinetic_tracks = [t for t in data["tracks"] if t.get("name") == "纯文字排版"]
        self.assertEqual(len(kinetic_tracks), 1)
        seg = kinetic_tracks[0]["segments"][0]
        self.assertEqual(seg["render_index"], 12000)
        self.assertEqual(seg["target_timerange"], {"start": 10_500_000, "duration": 2_000_000})

        bad_manifest = self.write_json(self.root / "bad_manifest.json", {"schema_version": 6})
        with self.assertRaisesRegex(ValueError, "kinetic_manifest"):
            pipeline.compose_pipeline(self.draft, self.root / "bad-manifest-out", kinetic_clips=bad_manifest)

        screen_manifest = self.write_json(self.root / "screen_manifest.json", {
            "schema_version": 6,
            "blend_mode": "screen",
            "clips": [{"id": "b1", "path": media.name, "start_s": 10.5, "duration_s": 2.0}],
        })
        with self.assertRaisesRegex(ValueError, "blend_mode"):
            pipeline.compose_pipeline(self.draft, self.root / "screen-manifest-out", kinetic_clips=screen_manifest)

    def test_namebar_avoid_out_and_validation(self):
        namebar = self.namebar_manifest()
        avoid_out = self.root / "namebar_avoid.json"
        out = self.root / "with-avoid"
        result = json.loads(self.cli(
            "scripts/pipeline_compose.py", "--draft", self.draft, "--out-dir", out,
            "--namebar-manifest", namebar, "--namebar-avoid-out", avoid_out,
        ))
        self.assertEqual(result["namebar_avoid_out"], str(avoid_out.resolve()))
        self.assertEqual(
            json.loads(avoid_out.read_text(encoding="utf-8")),
            {"ranges": [{"start_s": 4.0, "end_s": 6.0, "label": "namebar"}]},
        )

        with self.assertRaisesRegex(ValueError, "--namebar-avoid-out 需要 --namebar-manifest"):
            pipeline.compose_pipeline(
                self.draft, self.root / "no-namebar", namebar_avoid_out=self.root / "unused.json",
            )
        with self.assertRaisesRegex(ValueError, "扩展名必须是 .json"):
            pipeline.compose_pipeline(
                self.draft, self.root / "bad-ext", namebar_manifest=namebar,
                namebar_avoid_out=self.root / "avoid.txt",
            )
        with self.assertRaisesRegex(ValueError, "不能位于新输出目录内"):
            pipeline.compose_pipeline(
                self.draft, self.root / "inside-out", namebar_manifest=namebar,
                namebar_avoid_out=self.root / "inside-out" / "avoid.json",
            )
        with self.assertRaisesRegex(ValueError, "输入文件路径冲突"):
            pipeline.compose_pipeline(
                self.draft, self.root / "collide-empty-shots",
                empty_shots=self.clips["empty_shots"],
                namebar_manifest=namebar,
                namebar_avoid_out=self.clips["empty_shots"],
            )
        avoid_dir = self.root / "avoid_dir.json"
        avoid_dir.mkdir()
        out_dir_target = self.root / "avoid-is-dir"
        with self.assertRaisesRegex(ValueError, "不能是目录"):
            pipeline.compose_pipeline(
                self.draft, out_dir_target, namebar_manifest=namebar,
                namebar_avoid_out=avoid_dir,
            )
        self.assertFalse(out_dir_target.exists())

    def test_icon_flags_skip_process_check_and_copy_workers(self):
        namebar = self.namebar_manifest()
        out_overlap = self.root / "allow-overlap"
        result = json.loads(self.cli(
            "scripts/pipeline_compose.py", "--draft", self.draft, "--out-dir", out_overlap,
            "--empty-shots", self.clips["empty_shots"],
            "--namebar-manifest", namebar,
            "--icon-placements", self.icon_placements(start=4.5),
            "--icon-cache-dir", self.root / "icons-overlap",
            "--allow-draft-track-overlap",
        ))
        self.assertTrue(result["ok"])
        self.assertEqual(result["icons"]["count"], 1)

        out_skip = self.root / "skip-process"
        with patch.object(pipeline.drafts, "assert_jianying_closed", side_effect=RuntimeError("剪映仍在运行")) as check:
            res_skip = pipeline.compose_pipeline(self.draft, out_skip, skip_process_check=True)
            check.assert_not_called()
        self.assertTrue(res_skip["ok"])

        with self.assertRaisesRegex(ValueError, "--copy-workers"):
            pipeline.compose_pipeline(self.draft, self.root / "bad-workers", pack=True, copy_workers=0)

        out_packed = self.root / "packed-workers"
        with patch.object(pipeline.drafts, "_stage_packed_draft", wraps=pipeline.drafts._stage_packed_draft) as spy:
            pipeline.compose_pipeline(self.draft, out_packed, pack=True, copy_workers=2)
            self.assertEqual(spy.call_args.kwargs["copy_workers"], 2)

        # Verify icon_endpoint / icon_token / icon_config are passed to load_http_config when auto-generating.
        gen_plan = self.write_json(self.root / "gen_icons.json", {
            "schema_version": 3,
            "items": [{"concept_id": "stethoscope", "prompt": "minimal gold stethoscope", "start_s": 7, "duration_s": 1.5}],
        })
        cfg_path = self.root / "icon_cfg.json"
        cfg_path.write_text("{}", encoding="utf-8")
        captured_http_args = []

        def fake_publish(assets, cache_dir, get_http_config, *, workers=1):
            self.assertIsNotNone(get_http_config)
            get_http_config()
            cache_dir.mkdir(parents=True, exist_ok=True)
            for asset in assets:
                Image.new("RGBA", (512, 512), (255, 245, 137, 128)).save(asset.local)

        real_import = pipeline.import_module

        def wrapped_import(name, *a, **kw):
            mod = real_import(name, *a, **kw)
            if name.endswith(".hunyuan-icon-gen.icon_track"):
                mod.load_http_config = lambda ep=None, tok=None, cfg=None: (
                    captured_http_args.append((ep, tok, cfg)) or ("https://example.invalid", "tok")
                )
                mod._publish_icon_assets = fake_publish
            return mod

        with patch.object(pipeline, "import_module", side_effect=wrapped_import):
            pipeline.compose_pipeline(
                self.draft, self.root / "icon-http-flags",
                icon_placements=gen_plan,
                icon_cache_dir=self.root / "icon-gen-cache",
                icon_auto_generate=True,
                icon_endpoint="https://cb.example/icon",
                icon_token="secret-token",
                icon_config=cfg_path,
            )
        self.assertEqual(captured_http_args, [("https://cb.example/icon", "secret-token", cfg_path)])


if __name__ == "__main__":
    unittest.main()
