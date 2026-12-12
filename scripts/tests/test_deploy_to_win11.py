import contextlib
import io
import sys
from pathlib import Path
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import deploy_to_win11 as deploy


class DeployTests(unittest.TestCase):
    def test_only_managed_sources(self):
        for name in ("scripts/draft_compose.py", "tools/dsh-worker.ps1",
                     "medical-motion/plan.py", "medical-motion/AGENT.md",
                     "namebar/paths.py", "namebar/assets/logo.png", "namebar/AGENT.md",
                     "namebar/cli.py", "namebar/png.py", "namebar/namebar.py", "namebar/namebar_track.py",
                     "namebar/run.cmd", "namebar/tests/test_namebar.py", "namebar/tokens.json",
                     "namebar/styles/vertical_upright_name_left.json", "namebar/styles/vertical_upright_name_right.json",
                     "namebar/styles/horizontal_blue.json", "namebar/styles/horizontal_white.json",
                     "namebar/styles/horizontal_duotone.json"):
            self.assertTrue(deploy.managed(name))
        for name in ("tools/worker.patch.yml", "_edge_live/session.js", ".workbench/core.py",
                     "docs/dsh-storyboard.md", "medical-motion/fonts/regular.otf", "medical-motion/outputs/shot.js",
                     "scripts/交付清单.json", "cut-workbench-dashboard/credentials.json", "scripts/input.mp4",
                     "namebar/avoid_ranges.json", "namebar/preview.png", "namebar/assets/output.png",
                     "namebar/styles/custom.json", "namebar/tests/sample_draft.json"):
            self.assertFalse(deploy.managed(name))

    def test_dry_run_never_connects(self):
        with mock.patch.object(sys, "argv", ["deploy", "--allow-dirty", "--dry-run"]), mock.patch.object(
            deploy, "git", side_effect=[b"M", b"1234abc", b"100644 abcd 0\tscripts/draft_compose.py\0", b"scripts/old.py\0", b"scripts/new.py\0"]
        ), mock.patch.object(deploy.subprocess, "run") as ssh, contextlib.redirect_stdout(io.StringIO()) as output:
            deploy.main()
        ssh.assert_not_called()
        self.assertIn("scripts/draft_compose.py", output.getvalue())
        self.assertIn("scripts/old.py", output.getvalue())
        self.assertIn("scripts/new.py", output.getvalue())

    def test_omissions_block_publish_and_ignore_runtime_files(self):
        with mock.patch.object(sys, "argv", ["deploy", "--allow-dirty"]), mock.patch.object(
            deploy, "git", side_effect=[b"M", b"abc", b"100644 abcd 0\tscripts/draft_compose.py\0", b"",
                                        b"scripts/new.py\0scripts/private.json\0"]
        ), mock.patch.object(deploy.subprocess, "run") as ssh, contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            deploy.main()
        ssh.assert_not_called()
        self.assertNotIn("private.json", out.getvalue())

    def test_previous_manifest_and_successful_publication_receipt(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            old = Path(folder) / "old.json"
            new = Path(folder) / "new.json"
            old.write_text(json.dumps({"host": "office-win11", "root": "F:/agent",
                                       "files": ["medical-motion/render.mjs"]}), encoding="utf-8")
            with mock.patch.object(sys, "argv", ["deploy", "--previous-manifest", str(old),
                                               "--save-manifest", str(new)]), mock.patch.object(
                    deploy, "git", side_effect=[b"", b"abcd", b"100644 abcd 0\tscripts/draft_compose.py\0", b""]
            ), mock.patch.object(deploy.subprocess, "run") as transport, contextlib.redirect_stdout(io.StringIO()):
                deploy.main()
            self.assertEqual(transport.call_count, 3)
            result = json.loads(new.read_text(encoding="utf-8"))
            self.assertEqual(result["retired_candidates"], ["medical-motion/render.mjs"])
            self.assertEqual(result["files"], ["scripts/draft_compose.py"])
