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
        for name in ("scripts/draft_compose.py", "tools/dsh-worker.ps1", "medical-motion/templates.py",
                     "namebar/paths.py", "namebar/assets/logo.png", "namebar/AGENT.md",
                     "namebar/cli.py", "namebar/png.py", "namebar/namebar.py", "namebar/namebar_track.py",
                     "namebar/run.cmd", "namebar/tests/test_namebar.py", "namebar/tokens.json",
                     "namebar/styles/vertical_upright_name_left.json", "namebar/styles/vertical_upright_name_right.json",
                     "namebar/styles/horizontal_blue.json", "namebar/styles/horizontal_white.json",
                     "namebar/styles/horizontal_duotone.json"):
            self.assertTrue(deploy.managed(name))
        for name in ("tools/worker.patch.yml", "_edge_live/session.js", ".workbench/core.py",
                     "medical-motion/fonts/regular.otf", "medical-motion/outputs/shot.js",
                     "scripts/交付清单.json", "cut-workbench-dashboard/credentials.json", "scripts/input.mp4",
                     "namebar/avoid_ranges.json", "namebar/preview.png", "namebar/assets/output.png",
                     "namebar/styles/custom.json", "namebar/tests/sample_draft.json"):
            self.assertFalse(deploy.managed(name))

    def test_dry_run_never_connects(self):
        with mock.patch.object(sys, "argv", ["deploy", "--allow-dirty", "--dry-run"]), mock.patch.object(
            deploy, "git", side_effect=[b"M", b"1234abc", b"100644 abcd 0\tscripts/draft_compose.py\0"]
        ), mock.patch.object(deploy.subprocess, "run") as ssh, contextlib.redirect_stdout(io.StringIO()) as output:
            deploy.main()
        ssh.assert_not_called()
        self.assertIn("scripts/draft_compose.py", output.getvalue())
