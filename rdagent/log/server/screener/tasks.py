"""Durable latest task per Studio action, with no replay of paid work."""

import logging
import threading
from collections.abc import Callable
from uuid import uuid4

from rdagent.log.server.loop.store import Conflict, Store, now
from rdagent.log.server.pilot import records
from rdagent.log.server.team.plans import ResearchError

LOCK = threading.Lock()
CHANNELS = ("simulation", "interpret", "review")
Work = Callable[[str, Callable[[str], None]], dict]
LOGGER = logging.getLogger(__name__)


def latest(store: Store, channel: str) -> dict | None:
    if channel not in CHANNELS:
        raise ResearchError("选股任务类型无效。")
    found = records.recent(store, "picks_" + channel, 1)
    return found[0] if found else None


def save(store: Store, channel: str, item: dict, **changes: object) -> dict:
    return records.change(store, "picks_" + channel, item | changes, item["revision"])


def recover(store: Store) -> None:
    """Called once on single-server startup. An existing ledger wins over an incomplete status write."""
    for channel in CHANNELS:
        task = latest(store, channel)
        if not task or task["status"] != "running":
            continue
        if channel == "simulation":
            with store.connection() as db:
                exists = db.execute("SELECT 1 FROM records WHERE kind=? AND id=?", ("account", task["run"])).fetchone()
            if exists:
                save(store, channel, task, status="completed", result={"account": task["run"]}, finished=now())
                continue
        save(store, channel, task, status="failed", error="服务重启中断了任务。未自动重试。", finished=now())


def execute(store: Store, channel: str, task: dict, work: Work) -> None:
    def progress(stage: str) -> None:
        nonlocal task
        task = save(store, channel, task, stage=stage)

    try:
        result = work(task["run"], progress)
    except Exception as exc:
        # Raw provider and HTTP errors may include credentials. Store only safe domain messages.
        LOGGER.warning("Screener task %s failed at %s (%s)", task["run"], task["stage"], type(exc).__name__)
        message = str(exc) if isinstance(exc, ResearchError) else "任务执行异常。请检查数据和本地服务。"
        save(store, channel, task, status="failed", error=message, finished=now())
    else:
        save(store, channel, task, status="completed", result=result, finished=now())


def start(
    store: Store,
    channel: str,
    mode: str,
    work: Work,
    *,
    day: str | None = None,
    max_price_fen: int | None = None,
    style: str | None = None,
    account: str | None = None,
) -> dict:
    with LOCK:
        previous = latest(store, channel)
        if previous and previous["status"] == "running":
            raise Conflict("已有任务进行中。请查看进度。无需重新提交。")
        state = dict(
            run=uuid4().hex,
            account=account,
            mode=mode,
            day=day,
            max_price_fen=max_price_fen,
            style=style,
            status="running",
            started=now(),
            stage="准备数据",
            finished=None,
            result=None,
            error=None,
        )
        if previous:
            task = save(store, channel, previous, **state)
        else:
            task = records.add(store, "picks_" + channel, state, uid="latest")
        try:
            threading.Thread(
                target=execute, args=(store, channel, task, work), daemon=True, name="picks-" + channel
            ).start()
        except RuntimeError:
            return save(store, channel, task, status="failed", error="未能启动后台任务。", finished=now())
        return task
