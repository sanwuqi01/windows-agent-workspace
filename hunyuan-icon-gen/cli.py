"""Unified CLI dispatcher for hunyuan-icon-gen (avoids Windows batch shift/%* pitfalls)."""
from __future__ import annotations

import subprocess
import sys

import icon_track
import plan_icons
import remove_bg


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        sys.stderr.write("Usage: cli.py <compile|free-windows|plan|generate|alpha|inject> ...\n")
        return 1
    sub, rest = args[0].lower(), args[1:]
    if sub == "compile":
        return plan_icons.compile_main(rest)
    if sub == "free-windows":
        return plan_icons.free_windows_main(rest)
    if sub == "plan":
        return plan_icons.legacy_plan_main(rest)
    if sub == "alpha":
        return remove_bg.main(rest)
    if sub == "generate":
        return icon_track.main(["generate", *rest])
    if sub == "inject":
        return icon_track.main(rest)
    sys.stderr.write(f"Unknown subcommand: {args[0]} (expected compile|free-windows|plan|generate|alpha|inject)\n")
    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"ICON_ERROR: {exc}")
