"""CLI schema gate for multi-directional beats JSON before rendering."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from schema import validate_beats_plan


def main() -> int:
    if len(sys.argv) < 2:
        sys.exit("Usage: python validate_beats.py <beats_plan.json>")
    plan_path = Path(sys.argv[1])
    plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
    beats = validate_beats_plan(plan)
    print(f"BEATS_VALID: {len(beats)} beats, accent={plan.get('accent_color', '#FFF589')}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        sys.exit(f"SCHEMA_ERROR: {exc}")
