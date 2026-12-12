"""Task-local version pointers. Only an independent ledger review can establish acceptance."""
from __future__ import annotations

import json
from pathlib import Path

if __package__:
    from . import draft_compose as drafts
else:
    import draft_compose as drafts


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS version_heads(
            task TEXT PRIMARY KEY, selected INTEGER NOT NULL, locked INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS version_labels(
            run_id INTEGER PRIMARY KEY, label TEXT NOT NULL);
    """)


def version(db, task, run_id):
    row = db.execute("SELECT * FROM runs WHERE task=? AND id=? AND status='generated'",
                     (task, run_id)).fetchone()
    if not row:
        raise ValueError("未找到本任务已成功生成的版本")
    return {**dict(row), "plan": json.loads(row["plan"]), "steps": json.loads(row["steps"])}


def head(db, task):
    row = db.execute("SELECT * FROM version_heads WHERE task=?", (task,)).fetchone()
    if row:
        return row["selected"], bool(row["locked"])
    return db.execute("SELECT MAX(id) FROM runs WHERE task=? AND status='generated'", (task,)).fetchone()[0], False


def select(db, task, run_id):
    db.execute("INSERT INTO version_heads(task,selected) VALUES(?,?) ON CONFLICT(task) "
               "DO UPDATE SET selected=excluded.selected WHERE locked=0", (task, run_id))


def change(db, task, action, run_id, files, label=None):
    row = version(db, task, run_id)
    current, locked = head(db, task)
    if action == "label":
        if not isinstance(label, str) or not label.strip() or len(label) > 80:
            raise ValueError("版本名称需为 1 至 80 字")
        db.execute("INSERT OR REPLACE INTO version_labels VALUES(?,?)", (run_id, label.strip()))
    elif action in ("lock", "unlock"):
        if current != run_id:
            raise ValueError("工作版本已变化，刷新后再操作")
        db.execute("INSERT OR REPLACE INTO version_heads VALUES(?,?,?)", (task, run_id, int(action == "lock")))
    elif action == "restore":
        if locked:
            raise ValueError("工作版本已锁定，请先解除锁定")
        # A packed draft remains usable after its external source footage moves.
        steps = row["steps"]
        for name in (["compose"] if "compose" in steps else steps):
            step = steps[name]
            if files.outputs(name, step["outputs"]) != step["evidence"]:
                raise ValueError(f"{name} 产物已变化，不能切换到此版本")
        select(db, task, run_id)
    else:
        raise ValueError("未知版本操作")


def accepted(plan, draft, files):
    p = plan["steps"].get("register")
    if not p or not draft:
        return False
    batch = Path(p["batch_dir"])
    try:
        rows = json.loads((batch / "交付清单.json").read_text(encoding="utf-8-sig"))["episodes"]
        row, = [r for r in rows if all(r[k] == p[k] for k in ("subject", "episode", "dst"))]
        review = row["review"]
        if (not review["reviewer"].strip() or any(review[k] != p[k] for k in ("subject", "episode", "dst"))
                or (batch / row["files"]["draft"]).resolve() != Path(draft["path"]).resolve()
                or files.sha(Path(draft["path"])) != review["sha256"] or draft["sha256"] != review["sha256"]):
            return False
        if any(files.sha(Path(draft["path"]).with_name(name)) != sha
               for name, sha in draft.get("companions", {}).items()):
            return False
        proof = review["semantic"]
        verified = drafts._review_semantics(proof["plan"], proof["receipt"], str(proof["cut_id"]), batch, p["episode"])
        return proof == verified and review["media"] == drafts._review_media(Path(draft["path"]), batch)
    except (OSError, KeyError, ValueError, TypeError, AttributeError, IndexError):
        return False


def summary(db, task, files):
    current, locked = head(db, task)
    rows, seen, reviewed = [], set(), None
    latest = None
    for row in db.execute("""SELECT r.id,r.created,r.steps,r.plan,l.label FROM runs r
                             LEFT JOIN version_labels l ON r.id=l.run_id
                             WHERE r.task=? AND r.status='generated' ORDER BY r.id DESC""", (task,)):
        steps = json.loads(row["steps"])
        identity = tuple(sorted((k, v.get("attempt")) for k, v in steps.items()))
        if identity in seen and row["id"] != current and not row["label"]:
            continue
        seen.add(identity)
        plan = json.loads(row["plan"])
        draft = steps.get("compose", {}).get("evidence", {}).get("draft")
        if reviewed is None and accepted(plan, draft, files):
            reviewed = row["id"]
        latest = latest or row["id"]
        rows.append({"id": row["id"], "created": row["created"], "label": row["label"],
                     "preset": (plan.get("preset") or {}).get("id"), "theme": (plan.get("theme") or {}).get("id"),
                     "draft": draft and draft["path"],
                     "modules": {k: v.get("attempt") for k, v in steps.items()}})
    return {"current": current, "locked": locked, "last_success": latest, "accepted": reviewed, "versions": rows}


def compare(db, task, first, second):
    a, b = (version(db, task, i)["steps"] for i in (first, second))
    return {name: ("added" if name not in a else "removed" if name not in b else
                   "unchanged" if a[name]["attempt"] == b[name]["attempt"] else
                   "inputs" if a[name]["inputs"] != b[name]["inputs"] else "rebuilt")
            for name in sorted(a.keys() | b.keys())}
