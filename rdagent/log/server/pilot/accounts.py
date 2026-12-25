"""Transactional lifecycle for simulated ledgers, separate from live orders and research."""

import json
from typing import Literal

from pydantic import Field

from rdagent.log.server.loop.store import Conflict, Store, encode, now
from rdagent.log.server.team.plans import Contract, ResearchError

LIVE = "account"
TRASH = "account_trash"


class Target(Contract):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    revision: int = Field(ge=1)


class Manage(Contract):
    action: Literal["trash", "restore", "purge"]
    targets: list[Target] = Field(min_length=1, max_length=500)
    confirm: Literal[True]
    permanent: bool = False


def summaries(store: Store) -> tuple[list[dict], list[dict]]:
    """Return dropdown metadata only. Do not load price feeds or expose positions in trash."""
    live, trash = [], []
    with store.connection() as db:
        rows = db.execute("SELECT kind,body FROM records WHERE kind IN (?,?) ORDER BY updated DESC,id", (LIVE, TRASH))
        for kind, body in rows:
            item = json.loads(body)
            info = {k: item[k] for k in ("id", "revision", "label", "asof", "status", "universe", "version", "created")}
            info.update(
                capital=item["config"]["capital"], held=len(item["positions"]), deleted_at=item.get("deleted_at")
            )
            (live if kind == LIVE else trash).append(info)
    return live, trash


def group_books(store: Store, group: dict, selected: dict) -> dict:
    """A sibling may have been removed or restored since the comparison was created."""
    result = {}
    with store.connection() as db:
        for arm, uid in group.items():
            if uid == selected["id"]:
                result[arm] = selected
                continue
            row = db.execute("SELECT body FROM records WHERE kind=? AND id=?", (LIVE, uid)).fetchone()
            if row:
                result[arm] = json.loads(row[0])
    return result


def manage(store: Store, request: Manage) -> None:
    ids = {t.id for t in request.targets}
    if len(ids) != len(request.targets):
        raise ResearchError("不能重复选择同一账户。")
    if request.permanent != (request.action == "purge"):
        raise ResearchError("请在回收站确认永久删除。")
    source = LIVE if request.action == "trash" else TRASH
    stamp = now()
    with store.connection(write=True) as db:
        tasks = {
            kind: json.loads(body)
            for kind, body in db.execute(
                "SELECT kind,body FROM records WHERE kind IN (?,?) AND id=?",
                ("picks_review", "picks_simulation", "latest"),
            )
        }
        for task in tasks.values():
            if task["status"] == "running" and (task.get("account") in ids or task.get("run") in ids):
                raise Conflict("所选账户正在执行任务。请等任务完成后再试。")
        for target in request.targets:
            row = db.execute("SELECT body FROM records WHERE kind=? AND id=?", (source, target.id)).fetchone()
            if not row or (item := json.loads(row[0]))["revision"] != target.revision:
                raise Conflict("账户列表已变化。本次操作已取消。请刷新后重新选择。")
            if request.action == "purge":
                db.execute("DELETE FROM records WHERE kind=? AND id=?", (TRASH, target.id))
                continue
            if request.action == "trash":
                item["deleted_at"] = stamp
                destination = TRASH
            else:
                item.pop("deleted_at", None)
                if item["status"] == "active":
                    item["status"] = "paused"
                destination = LIVE
            item["revision"] += 1
            db.execute(
                "UPDATE records SET kind=?,updated=?,body=? WHERE kind=? AND id=?",
                (destination, stamp, encode(item), source, target.id),
            )
        # Retain task history, but never offer a broken deep link to a removed ledger.
        task = tasks.get("picks_simulation")
        if task and task.get("run") in ids and task["status"] == "completed":
            task["revision"] += 1
            task["result"] = {"account": task["run"]} if request.action == "restore" else {"removed": request.action}
            db.execute(
                "UPDATE records SET body=?,updated=? WHERE kind=? AND id=?",
                (encode(task), stamp, "picks_simulation", "latest"),
            )
