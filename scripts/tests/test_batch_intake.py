from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Barrier, Event
import unittest
from unittest.mock import patch
import zipfile


SCRIPT = Path(__file__).resolve().parents[1] / "batch_intake.py"
spec = importlib.util.spec_from_file_location("batch_intake", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def make_docx(path, title):
    xml = f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{title}</w:t></w:r></w:p></w:body></w:document>'
    with zipfile.ZipFile(path, "w") as doc:
        doc.writestr("word/document.xml", xml)


class BatchIntakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "raw" / "batch-A"
        self.work = self.root / "work" / "batch-A"
        self.source.mkdir(parents=True)

    def test_locate_requires_unique_exact_directory(self):
        self.assertEqual(module.locate("batch-A", [self.root / "raw"]), self.source.resolve())
        with self.assertRaises(ValueError):
            module.locate("batch-B", [self.root])
        duplicate = self.root / "other" / "batch-A"
        duplicate.mkdir(parents=True)
        with self.assertRaises(ValueError):
            module.locate("batch-A", [self.root])

    def test_copy_checksum_case_extensions_and_retry(self):
        (self.source / "one.MP4").write_bytes(b"video-one")
        (self.source / "two.mov").write_bytes(b"video-two")
        (self.source / "nested").mkdir()
        (self.source / "nested" / "skip.mp4").write_bytes(b"skip")
        result = module.intake(self.source, self.work, None, False, None, "missing-test-probe", "ffmpeg")
        self.assertEqual({r["dst"] for r in result["videos"]}, {"one_打标.MP4", "two_打标.mov"})
        for row in result["videos"]:
            self.assertEqual(row["sha256"], module.digest(self.work / row["dst"]))
        self.assertEqual(json.loads((self.work / "交付清单.json").read_text(encoding="utf-8")), {"version": 1, "batch": "batch-A", "episodes": []})
        module.intake(self.source, self.work, None, False, None, "missing-test-probe", "ffmpeg")
        (self.work / "one_打标.MP4").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "differs"):
            module.intake(self.source, self.work, None, False, None, "missing-test-probe", "ffmpeg")
        self.assertEqual((self.source / "one.MP4").read_bytes(), b"video-one")

    def test_streaming_copy_hash_matches_digest_and_rereads_only_target(self):
        payload = bytes(range(256)) * 8193
        source = self.source / "large.mp4"
        source.write_bytes(payload)
        target = self.work / source.name
        expected = hashlib.sha256(payload).hexdigest()
        with patch.object(module, "digest", wraps=module.digest) as digest:
            self.assertEqual(module.copy_verified(source, target), expected)
            digest.assert_called_once_with(target)
        self.assertEqual(target.read_bytes(), payload)
        self.assertFalse(target.samefile(source))

    def test_nvenc_command_uses_constant_quality_vbr_and_maps_veryfast(self):
        command = module._build_transcode_cmd(
            "ffmpeg", Path("wide.mov"), Path("vertical.mp4"), encoder="h264_nvenc", preset="veryfast",
        )
        rc = command.index("-rc")
        self.assertEqual(command[rc:rc + 6], ["-rc", "vbr", "-cq", "21", "-b:v", "0"])
        self.assertEqual(command[command.index("-preset") + 1], "p3")

    def test_transcode_command_omits_unset_preset(self):
        for encoder in ("libx264", "h264_nvenc"):
            with self.subTest(encoder=encoder):
                command = module._build_transcode_cmd(
                    "ffmpeg", Path("wide.mov"), Path("vertical.mp4"), encoder=encoder, preset=None,
                )
                self.assertNotIn("-preset", command)

    def test_intake_cli_uses_encoder_default_preset_and_passes_explicit_value(self):
        args = ["intake", "--source", str(self.source), "--work-dir", str(self.work)]
        with patch.object(module, "intake", return_value={}) as intake, redirect_stdout(StringIO()):
            self.assertEqual(module.main(args), 0)
            self.assertIsNone(intake.call_args.kwargs["preset"])
            self.assertEqual(module.main(args + ["--preset", "veryfast"]), 0)
            self.assertEqual(intake.call_args.kwargs["preset"], "veryfast")

    def test_auto_transcode_logs_successful_encoder_only_for_new_output(self):
        source = self.source / "wide.mov"
        source.write_bytes(b"wide")
        target = self.work / "vertical.mp4"

        def encode(args, **_kwargs):
            if "h264_nvenc" in args:
                raise subprocess.CalledProcessError(1, args)
            Path(args[-1]).write_bytes(b"vertical")

        log = StringIO()
        with (patch.object(module, "dimensions", return_value=(1080, 1920)),
              patch.object(module.subprocess, "run", side_effect=encode) as run,
              redirect_stderr(log)):
            self.assertTrue(module.transcode(source, target, "probe", "encode", video_encoder="auto"))
            self.assertTrue(module.transcode(source, target, "probe", "encode", video_encoder="auto"))
        self.assertEqual(run.call_count, 2)
        self.assertEqual(log.getvalue().splitlines(), [f"batch_intake: transcoded {target} (encoder=libx264)"])

    def test_transcode_reuses_known_sha256_and_verifies_written_media(self):
        source = self.source / "wide.mov"
        source.write_bytes(b"wide")
        target = self.work / "vertical.mp4"
        expected = module.digest(source)

        def encode(args, **_kwargs):
            Path(args[-1]).write_bytes(b"vertical")

        with (patch.object(module, "digest", wraps=module.digest) as digest,
              patch.object(module, "dimensions", return_value=(1080, 1920)),
              patch.object(module.subprocess, "run", side_effect=encode) as run):
            self.assertTrue(module.transcode(source, target, "probe", "encode", known_sha256=expected))
            self.assertTrue(module.transcode(source, target, "probe", "encode", known_sha256=expected))
            run.assert_called_once()
            self.assertNotIn(source, [call.args[0] for call in digest.call_args_list])
            self.assertEqual(digest.call_args.args, (target,))
        receipt = json.loads(target.with_name(target.name + ".sha256.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt, {"source_sha256": expected, "output_sha256": module.digest(target)})

    def test_parallel_transcodes_preserve_source_order_and_pass_known_hashes(self):
        for name in ("B.mov", "a.mp4"):
            (self.source / name).write_text(name, encoding="utf-8")
        barrier = Barrier(2, timeout=5)
        second_finished = Event()
        finished = []

        def encode(path, target, _probe, _encoder, *, known_sha256, **_kwargs):
            self.assertEqual(known_sha256, module.digest(path))
            barrier.wait()
            if path.name.startswith("a"):
                self.assertTrue(second_finished.wait(5))
            target.write_bytes(b"vertical")
            finished.append(target.name)
            if path.name.startswith("B"):
                second_finished.set()
            return True

        out = self.root / "transcoded"
        out.mkdir()
        with (patch.object(module, "dimensions", return_value=(1920, 1080)),
              patch.object(module, "transcode", side_effect=encode)):
            result = module.intake(self.source, self.work, out, False, None, "probe", "encode", workers=2)
        self.assertEqual(finished, ["B_打标.mp4", "a_打标.mp4"])
        self.assertEqual([Path(path).name for path in result["transcoded"]], ["a_打标.mp4", "B_打标.mp4"])
        self.assertEqual([row["dst"] for row in result["videos"]], ["a_打标.mp4", "B_打标.mov"])

    def test_parallel_request_rejects_same_stem_transcode_targets_before_writing(self):
        (self.source / "wide.mov").write_bytes(b"first source")
        (self.source / "wide.mp4").write_bytes(b"conflicting source")
        out = self.root / "transcoded"

        with patch.object(module, "transcode") as encode:
            with self.assertRaisesRegex(ValueError, "transcoded filenames collide"):
                module.intake(self.source, self.work, out, False, None, "probe", "encode", workers=2)
            encode.assert_not_called()
        self.assertFalse(self.work.exists())
        self.assertFalse(out.exists())

    def test_docx_fix_backup_and_retry(self):
        (self.source / "v.mp4").write_bytes(b"v")
        doc = self.source / "title.docx"
        make_docx(doc, "早餐建议")
        result = module.intake(self.source, self.work, None, False, None, "missing-test-probe", "ffmpeg")
        self.assertFalse(result["has_title"]["title.docx"])
        result = module.intake(self.source, self.work, None, True, None, "missing-test-probe", "ffmpeg")
        self.assertTrue(result["has_title"]["title.docx"])
        self.assertEqual(result["fixed_docx"], ["title.docx"])
        self.assertEqual(module.digest(doc), module.digest(self.work / "title.orig.docx"))
        with zipfile.ZipFile(self.work / "title.docx") as fixed:
            self.assertIn("标题：早餐建议", fixed.read("word/document.xml").decode())
        result = module.intake(self.source, self.work, None, True, None, "missing-test-probe", "ffmpeg")
        self.assertEqual(result["fixed_docx"], [])

    def test_docx_preserves_namespace_prefix_references(self):
        (self.source / "v.mp4").write_bytes(b"v")
        doc = self.source / "title.docx"
        xml = '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" xmlns:w14="urn:example" mc:Ignorable="w14"><w:body><w:p><w:r><w:t>短标题</w:t></w:r></w:p></w:body></w:document>'
        with zipfile.ZipFile(doc, "w") as archive:
            archive.writestr("word/document.xml", xml)
        module.intake(self.source, self.work, None, True, "custom-batch", "missing-test-probe", "ffmpeg")
        with zipfile.ZipFile(self.work / "title.docx") as archive:
            fixed = archive.read("word/document.xml").decode()
        self.assertIn('mc:Ignorable="w14"', fixed)
        self.assertIn("标题：短标题", fixed)
        self.assertEqual(json.loads((self.work / "交付清单.json").read_text(encoding="utf-8"))["batch"], "custom-batch")

    def test_overlap_and_existing_ledger_are_safe(self):
        (self.source / "v.mp4").write_bytes(b"v")
        with self.assertRaisesRegex(ValueError, "overlap"):
            module.intake(self.source, self.source / "child", None, False, None, "missing-test-probe", "ffmpeg")
        self.work.mkdir(parents=True)
        ledger = self.work / "交付清单.json"
        ledger.write_text(json.dumps({"version": 1, "batch": "batch-A", "episodes": [{"subject": "s", "episode": "01", "dst": "x"}]}))
        module.intake(self.source, self.work, None, False, None, "missing-test-probe", "ffmpeg")
        self.assertEqual(len(json.loads(ledger.read_text(encoding="utf-8"))["episodes"]), 1)

    def test_existing_hard_link_to_source_is_rejected(self):
        original = self.source / "v.mp4"
        original.write_bytes(b"v")
        self.work.mkdir(parents=True)
        os.link(original, self.work / "v_打标.mp4")
        with self.assertRaisesRegex(ValueError, "hard-linked"):
            module.intake(self.source, self.work, None, False, None, "missing-test-probe", "ffmpeg")

    def test_transcode_uses_video_h264_audio_copy_and_verified_retry(self):
        (self.source / "wide.mov").write_bytes(b"wide")
        calls = []

        def fake_run(args, **kwargs):
            calls.append(args)
            if args[0] == "probe":
                size = (1000, 500) if str(args[-1]).endswith("wide_打标.mov") else (1080, 1920)
                return type("Result", (), {"stdout": json.dumps({"streams": [{"width": size[0], "height": size[1]}]})})()
            Path(args[-1]).write_bytes(b"transcoded")
            return type("Result", (), {"stdout": ""})()

        with patch.object(module.subprocess, "run", side_effect=fake_run):
            result = module.intake(self.source, self.work, self.root / "transcoded", False, None, "probe", "encode")
            self.assertEqual(len(result["transcoded"]), 1)
            encode = next(args for args in calls if args[0] == "encode")
            self.assertEqual(encode[encode.index("-c:v") + 1], "libx264")
            self.assertEqual(encode[encode.index("-c:a") + 1], "copy")
            self.assertNotIn("-preset", encode)
            module.intake(self.source, self.work, self.root / "transcoded", False, None, "probe", "encode")
            self.assertEqual(sum(args[0] == "encode" for args in calls), 1)
        Path(result["transcoded"][0]).write_bytes(b"tampered")
        with patch.object(module.subprocess, "run", side_effect=fake_run):
            with self.assertRaisesRegex(ValueError, "differs"):
                module.intake(self.source, self.work, self.root / "transcoded", False, None, "probe", "encode")


if __name__ == "__main__":
    unittest.main()
