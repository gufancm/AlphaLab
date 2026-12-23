"""Local, single-server transactional job checkpoints and development-only memoization."""

import json
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from rdagent.log.server.team.plans import Plan, ResearchError

from .search import Action, Study, variant

ACTIVE = ("queued", "running", "pausing")
VERSION = "5.0"


class Conflict(ResearchError):
    """A stale page or competing command lost an optimistic concurrency check."""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def encode(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class Store:
    def __init__(self, root: Path, *, recover: bool = True) -> None:
        root.mkdir(exist_ok=True, parents=True)
        self.root = root
        self.dsn = os.environ.get("ALPHALAB_POSTGRES_DSN", "")
        self.path = root / "loop.sqlite3"
        with self.connection(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, updated TEXT, data TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS memory (key TEXT PRIMARY KEY, data TEXT)")
            db.execute("""CREATE TABLE IF NOT EXISTS records(kind TEXT,id TEXT,updated TEXT,body TEXT,
                      PRIMARY KEY(kind,id))""")
            if not recover or os.getenv("ALPHALAB_REDIS_URL"):
                return
            # A restarted single-process server never silently resumes paid requests.
            for _uid, data in db.execute(
                "SELECT id,data FROM jobs WHERE json_extract(data,'$.status') IN ('queued','running','pausing')"
            ).fetchall():
                job = json.loads(data)
                job.update(status="paused", note="服务重启。已保留上个完整检查点。")
                self._write(db, job)

    @contextmanager
    def connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        if self.dsn:
            from .postgres import transaction

            with transaction(self.dsn, write) as db:
                yield db
            return
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    @staticmethod
    def _capacity(db: sqlite3.Connection) -> None:
        count = db.execute(
            "SELECT count(*) FROM jobs WHERE json_extract(data,'$.status') IN ('queued','running','pausing')"
        ).fetchone()[0]
        if count >= 8:
            raise Conflict("已有 8 个任务待处理。请稍后再试。")

    @staticmethod
    def _prior(db: sqlite3.Connection, snapshot: str) -> int:
        return db.execute(
            """SELECT count(*) FROM jobs WHERE json_extract(data,'$.query.snapshot')=?
                AND json_extract(data,'$.test') IS NOT NULL""",
            (snapshot,),
        ).fetchone()[0]

    def _write(self, db: sqlite3.Connection, job: dict) -> None:
        if job["status"] == "completed":
            job["previous"] = self._prior(db, job["query"]["snapshot"])
        job["revision"] += 1
        job["updated"] = now()
        db.execute(
            """INSERT INTO jobs VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET
                    updated=excluded.updated,data=excluded.data""",
            (job["id"], job["updated"], encode(job)),
        )

    def create(self, query: Study, model: str | None) -> dict:
        with self.connection(write=True) as db:
            self._capacity(db)
            previous = self._prior(db, query.snapshot)
            job = dict(
                id=uuid4().hex,
                version=VERSION,
                query=query.model_dump(),
                model=model,
                created=now(),
                revision=0,
                status="queued",
                phase="plan",
                seed=None,
                proposal=None,
                rows=[],
                trace=[],
                test=None,
                best=None,
                previous=previous,
                note="",
                error="",
                calls=0,
                tokens=0,
                unknown=0,
            )
            self._write(db, job)
            return job

    def recent(self) -> list[dict]:
        with self.connection() as db:
            rows = db.execute("""SELECT id,updated,json_extract(data,'$.query.question'),json_extract(data,'$.status'),
              json_array_length(data,'$.rows'),json_extract(data,'$.query.rounds')
              FROM jobs ORDER BY updated DESC LIMIT 50""")
            return [
                dict(zip(("id", "updated", "question", "status", "done", "rounds"), row, strict=True)) for row in rows
            ]

    @staticmethod
    def _load(db: sqlite3.Connection, uid: str) -> dict:
        row = db.execute("SELECT data FROM jobs WHERE id=?", (uid,)).fetchone()
        if not row:
            raise ResearchError("找不到该任务。")
        return json.loads(row[0])

    def get(self, uid: str) -> dict:
        with self.connection() as db:
            return self._load(db, uid)

    def update(self, uid: str, change: Callable[[dict], None]) -> dict:
        with self.connection(write=True) as db:
            job = self._load(db, uid)
            change(job)
            if job["status"] == "queued":
                self._capacity(db)
            self._write(db, job)
            return job

    def control(self, uid: str, action: Action) -> dict:
        def apply(job: dict) -> None:
            if job["revision"] != action.revision:
                raise Conflict("任务进度已更新。请按当前状态重试。")
            status = job["status"]
            if action.action == "cancel" and status not in ("cancelled", "completed"):
                job.update(status="cancelled", note="已取消。保留完成的轮次。")
            elif action.action == "pause" and status in ("queued", "running"):
                job.update(status="paused" if status == "queued" else "pausing")
            elif action.action == "continue" and status in ("paused", "approval", "failed"):
                if job["version"] not in ("4.0", VERSION):
                    raise Conflict("任务版本不同。请新建研究。")
                if action.lookback is not None:
                    if job["phase"] != "trial" or not job["proposal"]:
                        raise Conflict("当前阶段不允许调整窗口。")
                    edited = variant(Plan.model_validate(job["proposal"].get("plan", job["seed"])), action.lookback)
                    if any(r["plan"] == edited.model_dump() for r in job["rows"]):
                        raise ResearchError("窗口已经试过。")
                    job.update(
                        proposal={
                            "plan": edited.model_dump(),
                            "lookback": action.lookback,
                            "note": "人工指定回看窗口。",
                        }
                    )
                job.update(status="queued", error="")
                if job["phase"] != "validate":
                    job["note"] = ""
            else:
                raise Conflict("当前状态不支持此操作。")
            job["trace"].append(
                dict(role=action.action, engine="user", ms=0, at=now(), ok=True, lookback=action.lookback)
            )

        return self.update(uid, apply)

    def prior_scores(self, scope: str) -> dict[int, dict]:
        """Only successful development metrics with equal instruments, horizon and fixed factors."""
        with self.connection() as db:
            rows = db.execute(
                """SELECT json_extract(key,'$.window'),json_extract(data,'$.metrics.ratio'),
                    json_extract(data,'$.metrics.rank_ic'),json_extract(data,'$.origin')
                    FROM memory WHERE json_extract(key,'$.scope')=?""",
                (scope,),
            )
            return {
                int(n): dict(
                    ratio=float(ratio) if ratio is not None else None,
                    rank_ic=float(ic) if ic is not None else None,
                    origin=origin,
                )
                for n, ratio, ic, origin in rows
            }

    def recall(self, key: str) -> dict | None:
        with self.connection() as db:
            row = db.execute("SELECT data FROM memory WHERE key=?", (key,)).fetchone()
            return json.loads(row[0]) if row else None

    def remember(self, key: str, data: dict) -> None:
        with self.connection(write=True) as db:
            db.execute("INSERT INTO memory VALUES(?,?) ON CONFLICT DO NOTHING", (key, encode(data)))
