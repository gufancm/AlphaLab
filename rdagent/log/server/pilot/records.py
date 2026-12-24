"""Shared transactional records for offline Studio and optional worker processes."""

import json
from uuid import uuid4

from rdagent.log.server.loop.store import Conflict, Store, encode, now
from rdagent.log.server.team.plans import ResearchError


def recent(store: Store, kind: str, limit: int = 100) -> list[dict]:
    with store.connection() as db:
        rows = db.execute("SELECT body FROM records WHERE kind=? ORDER BY updated DESC LIMIT ?", (kind, limit))
        return [json.loads(row[0]) for row in rows]


def find(store: Store, kind: str, uid: str) -> dict:
    with store.connection() as db:
        row = db.execute("SELECT body FROM records WHERE kind=? AND id=?", (kind, uid)).fetchone()
    if not row:
        raise ResearchError("记录不存在。")
    return json.loads(row[0])


def add(store: Store, kind: str, item: dict, uid: str | None = None) -> dict:
    data = item | dict(id=uid or uuid4().hex, created=now(), revision=1)
    with store.connection(write=True) as db:
        saved = db.execute(
            "INSERT INTO records(kind,id,updated,body) VALUES(?,?,?,?) ON CONFLICT DO NOTHING",
            (kind, data["id"], data["created"], encode(data)),
        )
        if not saved.rowcount:
            raise Conflict("相同记录已存在。")
    return data


def change(store: Store, kind: str, item: dict, revision: int) -> dict:
    updated = item | {"revision": revision + 1}
    with store.connection(write=True) as db:
        result = db.execute(
            """UPDATE records SET body=?, updated=? WHERE kind=? AND id=?
          AND CAST(json_extract(body,'$.revision') AS INTEGER)=?""",
            (encode(updated), now(), kind, item["id"], revision),
        )
        if not result.rowcount:
            raise Conflict("记录已更新。请刷新后再试。")
    return updated


def add_group(store: Store, books: dict[str, dict]) -> dict[str, dict]:
    """Publish all three ledgers in one transaction or none."""
    stamp = now()
    group = {uid: book | dict(id=uid, created=stamp, revision=1) for uid, book in books.items()}
    with store.connection(write=True) as db:
        for uid, book in group.items():
            saved = db.execute(
                "INSERT INTO records(kind,id,updated,body) VALUES(?,?,?,?) ON CONFLICT DO NOTHING",
                ("account", uid, stamp, encode(book)),
            )
            if not saved.rowcount:
                raise Conflict("模拟组已存在。")
    return group
