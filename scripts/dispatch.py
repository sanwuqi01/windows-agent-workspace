"""Durable job routing. Only the coordinator owns this local SQLite database."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import secrets
import sqlite3
import time
import uuid


class Conflict(ValueError):
    pass


def one(db, sql, args):
    row = db.execute(sql, args).fetchone()
    if row is None:
        raise LookupError("未找到记录")
    return dict(row)


def public(row):
    job = dict(row)
    job.pop("lease", None)
    job.pop("request_key", None)
    job["progress"] = json.loads(job["progress"])
    return job


def event(db, job_id):
    row = one(db, "SELECT * FROM jobs WHERE id=?", (job_id,))
    db.execute("INSERT INTO events(job_id,data) VALUES(?,?)",
               (job_id, json.dumps(public(row), ensure_ascii=False)))
    return public(row)


class Queue:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS nodes(
                    node TEXT PRIMARY KEY, seen REAL NOT NULL, catalog TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks(
                    id TEXT PRIMARY KEY, project TEXT NOT NULL, name TEXT NOT NULL,
                    UNIQUE(project,name));
                CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, task_id TEXT NOT NULL, project TEXT NOT NULL,
                    name TEXT NOT NULL, revision TEXT NOT NULL, node TEXT NOT NULL,
                    action TEXT NOT NULL, module TEXT, request_key TEXT UNIQUE,
                    created REAL NOT NULL, started REAL, heartbeat REAL, finished REAL,
                    status TEXT NOT NULL, lease TEXT, progress TEXT NOT NULL DEFAULT '{}');
                CREATE INDEX IF NOT EXISTS job_history ON jobs(task_id,created);
                CREATE INDEX IF NOT EXISTS pending ON jobs(node,status,created);
                CREATE UNIQUE INDEX IF NOT EXISTS active_task ON jobs(task_id)
                    WHERE status IN ('queued','running');
                CREATE UNIQUE INDEX IF NOT EXISTS active_node ON jobs(node) WHERE status='running';
                CREATE TABLE IF NOT EXISTS events(
                    seq INTEGER PRIMARY KEY, job_id TEXT NOT NULL, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS stream ON events(job_id,seq);
            """)

            existing = {r["name"] for r in db.execute("PRAGMA table_info(jobs)")}
            for key, definition in (("workspace", "TEXT"), ("priority", "INTEGER NOT NULL DEFAULT 0"),
                                    ("version_id", "INTEGER"), ("label", "TEXT"), ("expires", "REAL")):
                if key not in existing:
                    db.execute(f"ALTER TABLE jobs ADD COLUMN {key} {definition}")

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()

    def advertise(self, node, projects):
        with self.connect(True) as db:
            db.execute("INSERT OR REPLACE INTO nodes VALUES(?,?,?)",
                       (node, time.time(), json.dumps(projects, ensure_ascii=False)))

    def nodes(self):
        with self.connect() as db:
            return {row["node"]: {"seen": row["seen"], "projects": json.loads(row["catalog"])}
                    for row in db.execute("SELECT * FROM nodes")}

    @staticmethod
    def recipe(db, node, project, name):
        raw = one(db, "SELECT catalog FROM nodes WHERE node=?", (node,))
        recipe = json.loads(raw["catalog"]).get(project, {}).get(name)
        if not recipe:
            raise LookupError("节点没有发布此任务，请检查任务配置")
        return recipe

    def create(self, node, project, name):
        with self.connect(True) as db:
            self.recipe(db, node, project, name)
            db.execute("INSERT OR IGNORE INTO tasks VALUES(?,?,?)", (uuid.uuid4().hex, project, name))
            return one(db, "SELECT * FROM tasks WHERE project=? AND name=?", (project, name))

    def expire_due(self):
        with self.connect() as db:
            if not db.execute("SELECT 1 FROM jobs WHERE status='queued' AND expires<=? LIMIT 1",
                              (time.time(),)).fetchone():
                return
        with self.connect(True) as db:
            self.expire(db)

    def tasks(self, task_id=None):
        self.expire_due()
        with self.connect() as db:
            rows = db.execute("""
                SELECT t.*,j.id AS job_id,j.status,j.created FROM tasks t LEFT JOIN jobs j
                ON j.id=(SELECT id FROM jobs WHERE task_id=t.id ORDER BY created DESC,rowid DESC LIMIT 1)
                WHERE (? IS NULL OR t.id=?) ORDER BY j.created DESC,t.id
            """, (task_id, task_id)).fetchall()
            if task_id and not rows:
                raise LookupError("任务不存在")
            return [dict(row) for row in rows]

    @staticmethod
    def expire(db):
        now = time.time()
        rows = db.execute("SELECT id FROM jobs WHERE status='queued' AND expires<=?", (now,)).fetchall()
        for row in rows:
            db.execute("UPDATE jobs SET status='expired',finished=? WHERE id=?", (now, row["id"]))
            event(db, row["id"])

    def enqueue(self, routes, task_id, action, module, key, *, priority=0, version_id=None,
                label=None, ttl=None, revision=None):
        with self.connect(True) as db:
            self.expire(db)
            if key:
                old = db.execute("SELECT * FROM jobs WHERE request_key=?", (key,)).fetchone()
                if old:
                    if ((old["task_id"], old["action"], old["module"], old["priority"], old["version_id"], old["label"])
                            != (task_id, action, module, priority, version_id, label)
                            or (revision and revision != old["revision"])
                            or (round(old["expires"] - old["created"]) if old["expires"] else None) != ttl):
                        raise Conflict("同一请求键已用于其他操作")
                    return public(old)
            task = one(db, "SELECT * FROM tasks WHERE id=?", (task_id,))
            node = routes.get(task["project"])
            recipe = self.recipe(db, node, task["project"], task["name"])
            if revision and recipe["revision"] != revision:
                raise Conflict("任务定义已更新，请刷新看板并重新预检")
            if module and module not in recipe["order"]:
                raise Conflict("该任务未启用指定模块")
            if db.execute("SELECT 1 FROM jobs WHERE task_id=? AND status IN ('queued','running')",
                          (task_id,)).fetchone():
                raise Conflict("同一期已经在队列中或执行中")
            job_id = uuid.uuid4().hex
            db.execute("""INSERT INTO jobs(id,task_id,project,name,revision,node,action,module,request_key,created,status)
                          VALUES(?,?,?,?,?,?,?,?,?,?,'queued')""",
                       (job_id, task_id, task["project"], task["name"], recipe["revision"],
                        node, action, module, key, time.time()))
            db.execute("UPDATE jobs SET workspace=?,priority=?,version_id=?,label=?,expires=? WHERE id=?",
                       (recipe.get("workspace"), priority, version_id, label, time.time()+ttl if ttl else None, job_id))
            return event(db, job_id)

    def latest_result(self, task_id, *, with_details=False):
        clause = "status IN ('generated','updated','inspected')" if with_details else "status='generated'"
        with self.connect() as db:
            row = db.execute(f"SELECT * FROM jobs WHERE task_id=? AND {clause} ORDER BY created DESC,rowid DESC LIMIT 1",
                             (task_id,)).fetchone()
            return public(row) if row else None

    def claim(self, node, projects):
        with self.connect(True) as db:
            self.expire(db)
            now = time.time()
            db.execute("UPDATE nodes SET seen=? WHERE node=?", (now, node))
            if db.execute("SELECT 1 FROM jobs WHERE node=? AND status='running'", (node,)).fetchone():
                return None
            rows = db.execute("""SELECT id,project FROM jobs WHERE node=? AND status='queued'
                                 ORDER BY priority DESC,created,rowid""", (node,))
            job_id = next((r["id"] for r in rows if r["project"] in projects), None)
            if not job_id:
                return None
            lease = secrets.token_hex(24)
            db.execute("UPDATE jobs SET status='running',started=?,heartbeat=?,lease=? WHERE id=?",
                       (now, now, lease, job_id))
            return {**event(db, job_id), "lease": lease}

    def report(self, node, job_id, lease, progress=None):
        with self.connect(True) as db:
            job = one(db, "SELECT * FROM jobs WHERE id=? AND node=?", (job_id, node))
            if not job["lease"] or not secrets.compare_digest(job["lease"], lease):
                raise Conflict("执行凭证不匹配")
            if job["status"] != "running":
                if progress and json.loads(job["progress"]) == progress:
                    return
                raise Conflict("执行已结束")
            now = time.time()
            db.execute("UPDATE nodes SET seen=? WHERE node=?", (now, node))
            db.execute("UPDATE jobs SET heartbeat=? WHERE id=?", (now, job_id))
            if progress is not None:
                state = progress["status"]
                db.execute("UPDATE jobs SET status=?,progress=?,finished=? WHERE id=?",
                           (state, json.dumps(progress, ensure_ascii=False),
                            None if state == "running" else now, job_id))
                event(db, job_id)

    def cancel(self, job_id):
        with self.connect(True) as db:
            row = one(db, "SELECT status FROM jobs WHERE id=?", (job_id,))
            if row["status"] != "queued":
                raise Conflict("只可取消排队中的任务")
            db.execute("UPDATE jobs SET status='cancelled',finished=? WHERE id=?", (time.time(), job_id))
            return event(db, job_id)

    def recover(self, node, job_id, lease):
        # Worker holds the original production writer lock when reconciling an abandoned claim.
        with self.connect(True) as db:
            row = one(db, "SELECT * FROM jobs WHERE id=? AND node=?", (job_id, node))
            if row["status"] != "running":
                return public(row)
            if not secrets.compare_digest(row["lease"], lease):
                raise Conflict("执行凭证不匹配")
            db.execute("UPDATE jobs SET status='interrupted',finished=? WHERE id=?", (time.time(), job_id))
            return event(db, job_id)

    def active(self, node):
        with self.connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE node=? AND status='running'", (node,)).fetchone()
            return dict(row) if row else None

    def job(self, job_id):
        self.expire_due()
        with self.connect() as db:
            return public(one(db, "SELECT * FROM jobs WHERE id=?", (job_id,)))

    def history(self, task_id, limit):
        with self.connect() as db:
            return [public(row) for row in db.execute(
                "SELECT * FROM jobs WHERE task_id=? ORDER BY created DESC,rowid DESC LIMIT ?", (task_id, limit))]

    def events(self, job_id, after):
        with self.connect() as db:
            return db.execute("SELECT seq,data FROM events WHERE job_id=? AND seq>? ORDER BY seq LIMIT 64",
                              (job_id, after)).fetchall()
