"""Index generated media and explicitly approved reuse in the production database."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import stat
import sys


def initialize(db):
    db.executescript("""
        BEGIN;
        CREATE TABLE IF NOT EXISTS asset_library_assets(
            id INTEGER PRIMARY KEY, sha256 TEXT UNIQUE NOT NULL, size_bytes INTEGER NOT NULL,
            review_status TEXT NOT NULL DEFAULT 'pending', reviewer TEXT, reviewed_at TEXT,
            review_note TEXT, tags TEXT NOT NULL DEFAULT '[]', style TEXT
        );
        CREATE TABLE IF NOT EXISTS asset_library_files(
            path TEXT PRIMARY KEY, asset_id INTEGER NOT NULL, signature TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS asset_library_runs(
            run_id INTEGER PRIMARY KEY, task TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS asset_library_task_runs ON asset_library_runs(task, run_id);
        CREATE TABLE IF NOT EXISTS asset_library_uses(
            run_id INTEGER NOT NULL, position INTEGER NOT NULL, asset_id INTEGER NOT NULL,
            category TEXT NOT NULL, source TEXT NOT NULL, path TEXT NOT NULL, original_path TEXT NOT NULL,
            tags TEXT NOT NULL, style TEXT, reused INTEGER NOT NULL, timing TEXT NOT NULL,
            PRIMARY KEY(run_id, position)
        );
        CREATE INDEX IF NOT EXISTS asset_library_asset_uses ON asset_library_uses(asset_id, run_id);
        CREATE TABLE IF NOT EXISTS asset_library_costs(
            task TEXT NOT NULL, reference TEXT NOT NULL, run_id INTEGER, asset_id INTEGER,
            amount_micros INTEGER NOT NULL, currency TEXT NOT NULL, source TEXT NOT NULL,
            recorded_at TEXT NOT NULL, PRIMARY KEY(task, reference)
        );
        COMMIT;
    """)


def _read(path, expected=None):
    raw = path.read_bytes()
    if expected is not None and hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"素材清单内容已变化：{path}")
    return json.loads(raw.decode("utf-8-sig"))


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _exists(db):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='asset_library_runs'"
    ).fetchone() is not None


@contextmanager
def _recording(db):
    db.execute("SAVEPOINT asset_library_recording")
    try:
        yield
    except BaseException:
        db.execute("ROLLBACK TO asset_library_recording")
        raise
    finally:
        db.execute("RELEASE asset_library_recording")


def _output(steps, step, name):
    state = steps.get(step, {})
    if state.get("status") == "done" and name in state["outputs"]:
        return Path(state["outputs"][name])
    return None


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _signature(path):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
        raise ValueError(f"素材不是有效的非空文件：{path}")
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_dev, info.st_ino


def _tags(*values):
    return sorted({value.strip() for value in values if isinstance(value, str) and value.strip()})


def _style(*values):
    return next((value.strip() for value in values if isinstance(value, str) and value.strip()), None)


@dataclass(frozen=True)
class Media:
    category: str
    source: str
    path: Path
    tags: list[str]
    style: str | None
    timing: dict
    step: str
    original_path: Path | None = None


def _timing(row):
    result = {}
    for key in ("start", "duration"):
        value = row.get(f"{key}_s", row.get(f"{key}_sec"))
        if type(value) in (int, float):
            result[key + "_s"] = value
    return result


def _icon_origins(compose_state):
    # The successful compositor prints its result after any cache warnings.
    directory = compose_state.get("directory")
    log = Path(directory) / "execution.log" if directory else None
    if log is not None and log.is_file():
        payload = log.read_text(encoding="utf-8-sig")
        start = re.search(r"^\{\s*\n\s*\"ok\"\s*:", payload, re.MULTILINE)
        if start:
            result, _ = json.JSONDecoder().raw_decode(payload[start.start():])
            return {
                round(row["start_s"] * 1_000_000): row
                for row in result.get("icons", {}).get("items", [])
            }
    return {}


def _icons(steps, draft, placements, expected):
    data = _read(draft, expected.get(draft.resolve()))
    plan = _read(placements, expected.get(placements.resolve())) if placements else {}
    plan_by_start = {
        round(row["start_s"] * 1_000_000): row for row in plan.get("items", [])
    }
    origins = _icon_origins(steps["compose"])
    videos = {item["id"]: item for item in data["materials"].get("videos", [])}
    for track in data.get("tracks", []):
        if track.get("hunyuan_icon_managed") is not True:
            continue
        for segment in track["segments"]:
            material = videos[segment["material_id"]]
            path = draft.parent / (material.get("path") or material["local_path"])
            time = segment["target_timerange"]
            item = plan_by_start.get(time["start"], {})
            origin = origins.get(time["start"], {})
            provenance = "provided_icon" if item.get("source") else "hunyuan_icon"
            tags = _tags(item.get("concept_id"), origin.get("concept_id"), item.get("visual_subject"),
                         item.get("category"), plan.get("model"))
            timing = {"start_s": time["start"] / 1_000_000, "duration_s": time["duration"] / 1_000_000}
            original_path = Path(origin["alpha_png"]) if origin.get("alpha_png") else None
            yield Media("icon", provenance, path, tags, _style(item.get("style_id"), plan.get("style_id")),
                        timing, "compose", original_path)


def _observations(steps, expected):
    for step, output, key, path_key, category, source in (
        ("shots", "clips", None, "path", "shot", "kuaizi"),
        ("chapter", "clips", None, "path", "chapter", "chapter_progress_bar"),
        ("namebar", "manifest", "items", "png", "namebar", "namebar"),
        ("kinetic", "manifest", "clips", "path", "motion", "kinetic_typography"),
        ("sfx", "plan", "items", "path", "sfx", "kinetic_sfx_library"),
    ):
        manifest = _output(steps, step, output)
        if manifest is None:
            continue
        data = _read(manifest, expected.get(manifest.resolve()))
        rows = data[key] if key else data
        style = None
        if step == "chapter":
            inputs = steps[step].get("inputs", {})
            if inputs.get("style"):
                style = Path(inputs["style"]["path"]).stem
        elif step == "namebar":
            # The module writes the exact spec passed to the renderer beside the manifest.
            spec = manifest.parent / "spec.json"
            if spec.is_file():
                style = _read(spec).get("preset")
        for row in rows:
            tags = _tags(row.get("label"), row.get("keyword"), row.get("anchor"),
                         row.get("category"), row.get("name"))
            yield Media(category, source, manifest.parent / row[path_key], tags,
                        _style(row.get("style"), row.get("layout"), row.get("anim"), style),
                        _timing(row), step)
    draft = _output(steps, "compose", "draft")
    if draft:
        yield from _icons(steps, draft, _output(steps, "icons", "placements"), expected)
    register = steps.get("register", {})
    cover = register.get("inputs", {}).get("cover")
    if register.get("status") == "done" and cover:
        yield Media("cover", "provided_cover", Path(cover["path"]), [], None, {}, "register")


def _expected_hashes(steps):
    files = {}
    for state in steps.values():
        for item in state.get("evidence", {}).values():
            files[Path(item["path"]).resolve()] = item["sha256"]
            files.update({Path(path): digest for path, digest in item.get("references", {}).items()})
        cover = state.get("inputs", {}).get("cover")
        if cover:
            files[Path(cover["path"]).resolve()] = cover["sha256"]
    return files


def _index_file(db, path, expected, file_sha):
    signature = _signature(path)
    fingerprint = _json(signature)
    old = db.execute("""
        SELECT a.id, a.sha256 FROM asset_library_files f JOIN asset_library_assets a ON a.id=f.asset_id
        WHERE f.path=? AND f.signature=?
    """, (str(path), fingerprint)).fetchone()
    sha = old["sha256"] if old is not None else file_sha(path)
    if _signature(path) != signature or (expected is not None and expected != sha):
        raise ValueError(f"素材内容已变化：{path}")
    if old is not None:
        return old["id"]
    db.execute("""
        INSERT INTO asset_library_assets(sha256, size_bytes) VALUES(?,?)
        ON CONFLICT(sha256) DO NOTHING
    """, (sha, signature[0]))
    asset_id = db.execute("SELECT id FROM asset_library_assets WHERE sha256=?", (sha,)).fetchone()["id"]
    db.execute("""
        INSERT INTO asset_library_files(path, asset_id, signature) VALUES(?,?,?)
        ON CONFLICT(path) DO UPDATE SET asset_id=excluded.asset_id, signature=excluded.signature
    """, (str(path), asset_id, fingerprint))
    return asset_id


def record_run(db, task, run_id, steps, *, file_sha=None):
    """Record only successful runs. file_sha can be the current production hash memo."""
    if not steps or any(state.get("status") != "done" for state in steps.values()):
        raise ValueError("只能登记全部步骤已生成的运行")
    file_sha = file_sha or _digest
    expected = _expected_hashes(steps)
    with _recording(db):
        existing = db.execute("SELECT task FROM asset_library_runs WHERE run_id=?", (run_id,)).fetchone()
        if existing is not None and existing["task"] != task:
            raise ValueError("运行编号已绑定其他任务")
        db.execute("INSERT OR IGNORE INTO asset_library_runs(run_id, task) VALUES(?,?)", (run_id, task))
        db.execute("DELETE FROM asset_library_uses WHERE run_id=?", (run_id,))
        count = 0
        for count, item in enumerate(_observations(steps, expected), 1):
            path = item.path.resolve()
            origin = (item.original_path or path).resolve()
            asset_id = _index_file(db, path, expected.get(path), file_sha)
            reused = steps[item.step].get("reused") or db.execute("""
                SELECT 1 FROM asset_library_uses WHERE asset_id=? AND run_id<?
                AND (path IN (?,?) OR original_path IN (?,?)) LIMIT 1
            """, (asset_id, run_id, str(path), str(origin), str(path), str(origin))).fetchone()
            db.execute("""
                INSERT INTO asset_library_uses(run_id, position, asset_id, category, source, path,
                                               original_path, tags, style, reused, timing)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """, (run_id, count, asset_id, item.category, item.source, str(path), str(origin),
                  _json(item.tags), item.style, bool(reused), _json(item.timing)))
    return count


_ASSETS = """
    SELECT a.id, a.sha256, a.size_bytes, a.review_status, a.reviewer, a.reviewed_at, a.review_note,
           a.tags AS asset_tags, a.style AS asset_style, r.task,
           u.run_id, u.position, u.category, u.source, u.path, u.original_path, u.tags, u.style,
           u.reused, u.timing
    FROM asset_library_uses u JOIN asset_library_assets a ON a.id=u.asset_id
    JOIN asset_library_runs r ON r.run_id=u.run_id
"""


def _asset(row):
    item = dict(row)
    item["tags"] = _tags(*json.loads(item.pop("asset_tags")), *json.loads(item["tags"]))
    item["style"] = item.pop("asset_style") or item["style"]
    item["timing"] = json.loads(item["timing"])
    item["reused"] = bool(item["reused"])
    return item


def _totals(assets):
    return {
        "asset_count": len({item["id"] for item in assets}),
        "usage_count": len(assets),
        "logical_bytes": sum({(item["path"], item["id"]): item["size_bytes"] for item in assets}.values()),
        "unique_bytes": sum({item["id"]: item["size_bytes"] for item in assets}.values()),
        "reused_count": sum(item["reused"] for item in assets),
        "reused_bytes": sum({item["id"]: item["size_bytes"] for item in assets if item["reused"]}.values()),
    }


def _costs(db, task=None):
    where, params = ("WHERE task=?", (task,)) if task is not None else ("", ())
    rows = db.execute(f"SELECT currency, amount_micros FROM asset_library_costs {where}", params)
    totals = {}
    for row in rows:
        code = row["currency"]
        totals[code] = totals.get(code, 0) + row["amount_micros"]
    return {code: format(Decimal(micros).scaleb(-6).normalize(), "f")
            for code, micros in sorted(totals.items())}


def summary(db, task, *, selected_run=None):
    run_id, assets, costs = None, [], {}
    if _exists(db):
        latest = db.execute(
            "SELECT MAX(run_id) AS id FROM asset_library_runs WHERE task=? AND (? IS NULL OR run_id=?)",
            (task, selected_run, selected_run)
        ).fetchone()
        run_id = latest["id"]
        if run_id is not None:
            assets = [_asset(row) for row in db.execute(_ASSETS + " WHERE u.run_id=? ORDER BY u.position", (run_id,))]
        costs = _costs(db, task)
    return {"task": task, "run_id": run_id, "assets": assets, **_totals(assets), "costs_by_currency": costs}


def find(db, *, category=None, status=None, query=None, asset_id=None):
    if not _exists(db):
        return []
    filters, params = [], []
    for expression, value in (("u.category=?", category), ("a.review_status=?", status), ("a.id=?", asset_id)):
        if value is not None:
            filters.append(expression)
            params.append(value)
    where = " WHERE " + " AND ".join(filters) if filters else ""
    rows = db.execute(_ASSETS + where + " ORDER BY u.run_id DESC, u.position", params)
    query = query.casefold() if query else None
    return [
        item for item in map(_asset, rows)
        if not query or query in " ".join([item["task"], item["original_path"], item["category"],
                                           item["source"], item["style"] or "", *item["tags"]]).casefold()
    ]


def _approve(db, asset_id, status, reviewer, note):
    if not reviewer.strip():
        raise ValueError("素材复用审核需要审核人")
    if status == "reusable":
        _verified_asset(asset_id, find(db, asset_id=asset_id))
    affected = db.execute("""
        UPDATE asset_library_assets SET review_status=?, reviewer=?, reviewed_at=?, review_note=?
        WHERE id=?
    """, (status, reviewer.strip(), datetime.now(timezone.utc).isoformat(), note, asset_id)).rowcount
    if not affected:
        raise ValueError(f"未知素材 ID：{asset_id}")


def select(db, asset_id):
    history = find(db, asset_id=asset_id)
    if not history or history[0]["review_status"] != "reusable":
        raise ValueError(f"素材 {asset_id} 尚未标记为可复用")
    return _verified_asset(asset_id, history)


def _verified_asset(asset_id, history):
    checked = set()
    for item in history:
        for name in ("original_path", "path"):
            path = Path(item[name])
            if path in checked:
                continue
            checked.add(path)
            try:
                signature = _signature(path)
                if signature[0] != item["size_bytes"]:
                    continue
                if _digest(path) == item["sha256"] and _signature(path) == signature:
                    return {**item, "path": str(path)}
            except (OSError, ValueError):
                continue
    raise ValueError(f"素材 {asset_id} 找不到与登记 SHA-256 一致的文件")


def add_cost(db, *, task, reference, currency, amount, source, run_id=None, asset_id=None):
    task, reference, source = task.strip(), reference.strip(), source.strip()
    if not all((task, reference, source)):
        raise ValueError("成本需提供任务、账单标识和来源")
    currency = currency.strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("币种须为三个字母，例如 USD、CNY")
    if not re.fullmatch(r"\d{1,12}(?:\.\d{1,6})?", amount, re.ASCII):
        raise ValueError("金额须为非负十进制数，最多 12 位整数和 6 位小数")
    if run_id is not None:
        run = db.execute("SELECT task FROM runs WHERE id=?", (run_id,)).fetchone()
        if run is None or run["task"] != task:
            raise ValueError("成本所属的运行编号与任务不符")
    if asset_id is not None and db.execute(
        "SELECT 1 FROM asset_library_assets WHERE id=?", (asset_id,)
    ).fetchone() is None:
        raise ValueError(f"未知素材 ID：{asset_id}")
    micros = int(Decimal(amount) * 1_000_000)
    values = (run_id, asset_id, micros, currency, source)
    previous = db.execute("""
        SELECT run_id, asset_id, amount_micros, currency, source FROM asset_library_costs
        WHERE task=? AND reference=?
    """, (task, reference)).fetchone()
    if previous is not None:
        if tuple(previous) != values:
            raise ValueError("同一账单标识已登记不同内容")
        return
    db.execute("""
        INSERT INTO asset_library_costs(task, reference, run_id, asset_id, amount_micros,
                                        currency, source, recorded_at) VALUES(?,?,?,?,?,?,?,?)
    """, (task, reference, *values, datetime.now(timezone.utc).isoformat()))


_STATES = ("pending", "reusable", "blocked")


def _manage(db, args):
    if args.command == "index":
        run = db.execute("""
            SELECT id, steps FROM runs WHERE task=? AND status='generated' AND (? IS NULL OR id=?)
            ORDER BY id DESC LIMIT 1
        """, (args.task, args.run_id, args.run_id)).fetchone()
        if run is None:
            raise ValueError("找不到任务的已生成运行")
        record_run(db, args.task, run["id"], json.loads(run["steps"]))
        return summary(db, args.task) if args.run_id is None else {
            "task": args.task, "run_id": run["id"], "indexed": True,
        }
    if args.command == "review":
        _approve(db, args.id, args.status, args.reviewer, args.note)
        return {"id": args.id, "review_status": args.status}
    if args.command == "annotate":
        if args.tag is None and args.style is None:
            raise ValueError("annotate 需要 --tag 或 --style")
        changed = db.execute("""
            UPDATE asset_library_assets SET tags=COALESCE(?,tags),
                   style=CASE WHEN ? IS NULL THEN style ELSE NULLIF(?,'') END WHERE id=?
        """, (None if args.tag is None else _json(_tags(*args.tag)), args.style, args.style, args.id)).rowcount
        if not changed:
            raise ValueError(f"未知素材 ID：{args.id}")
        return {"id": args.id, "updated": True}
    add_cost(db, task=args.task, reference=args.reference, amount=args.amount, currency=args.currency,
             source=args.source, run_id=args.run_id, asset_id=args.asset_id)
    return {"task": args.task, "reference": args.reference, "costs_by_currency": _costs(db, args.task)}


def _query(db, args):
    if args.command == "list":
        entries = find(db, category=args.category, status=args.status, query=args.query)
        unique = {}
        for entry in entries:
            unique.setdefault(entry["id"], entry)
        return list(unique.values())
    if args.command == "history":
        return find(db, asset_id=args.id)
    if args.command == "select":
        return select(db, args.id)
    if args.command == "export":
        return {"schema_version": 1, "assets": [select(db, i) for i in dict.fromkeys(args.ids)]}
    if args.command == "costs":
        if not _exists(db):
            return []
        return [dict(row) for row in db.execute("""
            SELECT task, reference, run_id, asset_id, amount_micros, currency, source, recorded_at
            FROM asset_library_costs WHERE task=? ORDER BY recorded_at, reference
        """, (args.task,))]
    if args.task:
        return summary(db, args.task)
    if not _exists(db):
        return {**_totals([]), "costs_by_currency": {}}
    return {**_totals(find(db)), "costs_by_currency": _costs(db)}


def main(argv=None):
    parser = argparse.ArgumentParser(description="管理生产工作区的素材索引与成本")
    parser.add_argument("--root", type=Path, required=True, help="已有的生产状态目录")
    commands = parser.add_subparsers(dest="command", required=True)

    listing = commands.add_parser("list", help="检索素材")
    listing.add_argument("--category")
    listing.add_argument("--status", choices=_STATES)
    listing.add_argument("--query", help="按标签、风格、来源、路径或任务检索")
    for command in ("history", "select", "annotate", "review"):
        item = commands.add_parser(command)
        item.add_argument("id", type=int)
        if command == "annotate":
            item.add_argument("--tag", action="append")
            item.add_argument("--style")
        if command == "review":
            item.add_argument("--status", choices=_STATES, required=True)
            item.add_argument("--reviewer", required=True)
            item.add_argument("--note", default="")
    commands.add_parser("export", help="校验多个已审核素材并输出 JSON").add_argument("ids", type=int, nargs="+")
    commands.add_parser("stats").add_argument("--task")
    commands.add_parser("costs").add_argument("--task", required=True)
    index = commands.add_parser("index", help="为已有的成功运行重建素材索引")
    index.add_argument("--task", required=True)
    index.add_argument("--run-id", type=int)
    cost = commands.add_parser("cost", help="登记一笔已有账单")
    for field in ("task", "reference", "currency", "amount", "source"):
        cost.add_argument("--" + field, required=True)
    cost.add_argument("--run-id", type=int)
    cost.add_argument("--asset-id", type=int)
    args = parser.parse_args(argv)

    path = args.root.resolve() / "production.sqlite3"
    try:
        if not path.is_file():
            raise FileNotFoundError(f"生产数据库不存在：{path}")
        if args.command in ("review", "annotate", "cost", "index"):
            from production import writer

            with writer(args.root) as db:
                initialize(db)
                result = _manage(db, args)
        else:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                result = _query(db, args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        print(f"素材库操作失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
