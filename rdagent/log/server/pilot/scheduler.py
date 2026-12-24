"""Persisted daily schedules. No automatic data pulls, real trades or remote inference."""

import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import Literal

from flask import Flask
from pydantic import Field

from rdagent.log.server.lab_api import current_snapshot
from rdagent.log.server.loop import worker
from rdagent.log.server.loop.search import Study
from rdagent.log.server.loop.store import Conflict, Store, now
from rdagent.log.server.screener import updates
from rdagent.log.server.team.plans import Contract, ResearchError

from . import paper, records

LOGGER = logging.getLogger(__name__)


class Schedule(Contract):
    job: str = Field(pattern=r"^[a-f0-9]{32}$")
    time: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class ScheduleAction(Contract):
    action: Literal["enable", "disable", "run"]
    revision: int = Field(ge=1)


def create(store: Store, request: Schedule) -> dict:
    job = store.get(request.job)
    if job["status"] != "completed" or job["query"]["mode"] != "rules":
        raise ResearchError("定时研究只接受已完成的离线规则实验。")
    return records.add(
        store,
        "schedule",
        dict(
            job=job["id"],
            time=request.time,
            enabled=True,
            question=job["query"]["question"],
            universe=job["query"]["universe"],
            last_day="",
            last_snapshot=job["query"]["snapshot"],
            latest=None,
            message="等待下一份行情快照。",
            checked=None,
        ),
    )


def trigger(store: Store, item: dict, day: str, manual: bool = False) -> dict:
    """Reserve the day's run before dispatch so duplicate timers cannot both submit."""
    data = current_snapshot(item["universe"])
    if not data:
        raise ResearchError("无可用行情。")
    item.update(checked=now(), last_day=day)
    if not manual and item["last_snapshot"] == data["id"]:
        item.update(message="行情未更新。已跳过。")
        return records.change(store, "schedule", item, item["revision"])
    item["message"] = "正在提交。"
    reserved = records.change(store, "schedule", item, item["revision"])
    original = store.get(item["job"])
    query = Study.model_validate(
        original["query"]
        | dict(snapshot=data["id"], approval=False, mode="rules", engine="rules", strategy="team", hybrid=False)
    )
    try:
        job = store.create(query, None)
        worker.schedule(store, job, None)
        reserved.update(latest=job["id"], last_snapshot=data["id"], message="已提交离线研究。")
    except ResearchError as exc:
        reserved["message"] = str(exc)
    return records.change(store, "schedule", reserved, reserved["revision"])


def local_time() -> datetime:
    return datetime.now(UTC) + timedelta(hours=8)


def tick(store: Store, clock: datetime) -> None:
    day = clock.date().isoformat()
    for item in records.recent(store, "schedule", 500):
        if item["enabled"] and item["last_day"] != day and clock.strftime("%H:%M") >= item["time"]:
            try:
                trigger(store, item, day)
            except Conflict:
                continue
            except ResearchError as exc:
                item.update(checked=now(), last_day=day, message=str(exc))
                records.change(store, "schedule", item, item["revision"])
    for account in records.recent(store, "account", 500):
        if not account["config"]["auto"] or account["status"] != "active" or account["remaining"]:
            continue
        if (account.get("selection") or {}).get("max_price_fen") and updates.status(store.root)["running"]:
            continue
        data = current_snapshot(account["universe"])
        if data and account["snapshot"] != data["id"]:
            try:
                paper.operate(
                    store, account["id"], paper.Command(action="sync", revision=account["revision"]), data["id"]
                )
            except ResearchError as exc:
                account["status"] = "paused"
                account["alerts"].append(dict(date=day, message=str(exc)))
                try:
                    records.change(store, "account", account, account["revision"])
                except Conflict:
                    continue


def launch(app: Flask) -> None:
    from rdagent.log.server.loop.api import database

    def poll() -> None:
        stop = threading.Event()
        while True:
            try:
                with app.app_context():
                    tick(database(), local_time())
            except Exception as exc:
                LOGGER.warning("Scheduler tick failed (%s)", type(exc).__name__)
            stop.wait(60)

    threading.Thread(target=poll, name="alphalab-daily", daemon=True).start()
