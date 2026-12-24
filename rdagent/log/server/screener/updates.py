"""One shared refresh path for the Studio button and Beijing-time daily checks."""

import json
import logging
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from flask import Flask

from rdagent.log.server.lab_api import lab_root
from rdagent.log.server.lab_market import CN_TZ, atomic_write, load_close
from rdagent.log.server.lab_workflow import split_panel
from rdagent.log.server.loop.store import Conflict
from rdagent.log.server.team.plans import ResearchError

from . import daily, evidence, prices, sources

LOGGER = logging.getLogger(__name__)
LOCK = threading.Lock()
STATES: dict[Path, str] = {}


def read(path: Path) -> dict:
    return json.loads(path.read_bytes()) if path.is_file() else {}


def config(root: Path, auto: bool | None = None) -> dict:
    file = root / "screener" / "preferences.json"
    if auto is not None:
        atomic_write(file, json.dumps(dict(auto=auto)).encode())
    return {"auto": True} | read(file)


def status(root: Path) -> dict:
    with LOCK:
        progress = STATES.get(root)
        snap = read(root / "csi300.json")
        return (
            config(root)
            | read(root / "screener" / "daily.json")
            | dict(running=progress is not None, progress=progress, end=snap.get("end"), snapshot=snap.get("id"))
        )


def due(root: Path, clock: datetime) -> bool:
    data = status(root)
    if not data["auto"] or data["running"]:
        return False
    if not (root / "csi300.json").exists() and not (root.parent / "market/qlib_bin/calendars/day.txt").exists():
        return False
    if data.get("target") != daily.cutoff(clock):
        return True
    return bool(
        data.get("errors")
        and data["attempt"] < 3
        and clock - datetime.fromisoformat(data["finished"]) >= timedelta(hours=1)
    )


def local_base(root: Path, snap: dict, until: str) -> dict:
    """Rebuild in staging. A delayed local full release must never roll back a newer session."""
    provider = root.parent / "market/qlib_bin"
    file = provider / "calendars/day.txt"
    if not file.is_file():
        if snap:
            return snap
        raise ResearchError("没有基础行情。请先从左侧同步 Qlib 数据。")
    latest = file.read_text().splitlines()[-1]
    if snap and (latest <= snap.get("membership", snap["end"]) or latest < snap["end"]):
        return snap
    if latest > until:
        if snap:
            return snap
        raise ResearchError("请在北京时间16点后载入完整收盘行情。")
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        try:
            subprocess.run(
                [sys.executable, "-m", "rdagent.log.server.lab_qlib", str(provider), "--root", tmp],
                check=True,
                timeout=120,
                capture_output=True,
            )
        except (subprocess.SubprocessError, OSError):
            raise ResearchError("本地 Qlib 载入失败。请检查左侧同步状态。") from None
        new = read(stage / "csi300.json")
        if new.get("end") != latest:
            raise ResearchError("本地快照日期校验失败。")
        load_close(stage, new["id"])
        path = Path("prices") / (new["id"] + ".csv")
        atomic_write(root / path, (stage / path).read_bytes())
        atomic_write(root / "csi300.json", json.dumps(new).encode())
        return new


def _run(root: Path, clock: datetime, kind: str) -> None:
    def progress(message: str) -> None:
        with LOCK:
            STATES[root] = message

    target = daily.cutoff(clock)
    errors = []
    try:
        path = root / "screener" / "daily.json"
        prior = read(path)
        snap = read(root / "csi300.json")
        before = snap.get("end")
        if kind != "reports":
            progress("检查基础行情和交易日")
            try:
                snap = local_base(root, snap, target)
                snap = daily.extend(root, snap, clock, progress)
            except Exception as exc:
                LOGGER.warning("Price refresh failed (%s)", type(exc).__name__)
                errors.append(str(exc) if isinstance(exc, ResearchError) else "行情更新失败。保留最近有效快照。")
            if snap:
                progress("核对每股实际收盘价")
                try:
                    _, active = split_panel(load_close(root, snap["id"]))
                    day = snap["end"]
                    known = prices.load(root, day)
                    missing = [code for code in active.columns[active.iloc[-1]] if code not in known]
                    if missing:
                        quotes = daily.bulk(missing)
                        fresh = {code: bar[1] for code, (stamp, _, bar) in quotes.items() if stamp == day}
                        if not prices.save(root, day, fresh):
                            errors.append("未取得当天实际收盘价。暂时不能按每股上限选股。")
                except Exception as exc:
                    LOGGER.warning("Nominal close refresh failed (%s)", type(exc).__name__)
                    errors.append("实际收盘价更新失败。限价选股会跳过缺价股票。")
        if snap and kind != "prices":
            progress("核对已披露财报")
            try:
                close, active = split_panel(load_close(root, snap["id"]))
                sources.refresh_reports(root, snap["end"], close.columns[active.iloc[-1]].tolist())
            except Exception as exc:
                LOGGER.warning("Financial refresh failed (%s)", type(exc).__name__)
                errors.append(str(exc) if isinstance(exc, ResearchError) else "财报更新失败。保留上次缓存。")
        if snap and kind == "all":
            progress("补充沪深300基准和估值记录")
            try:
                _, members = split_panel(load_close(root, snap["id"]))
                evidence.capture(root, members.columns[members.iloc[-1]].tolist(), snap["end"])
            except (OSError, ValueError, ResearchError) as exc:
                LOGGER.warning("Benchmark capture failed (%s)", type(exc).__name__)
                errors.append("指数或估值记录未补齐。已保留现有数据。")
        finished = datetime.now(CN_TZ).isoformat(timespec="seconds")
        attempt = prior.get("attempt", 0) + 1 if target == prior.get("target") else 1
        data = dict(
            target=target if kind == "all" else None,
            finished=finished,
            attempt=attempt,
            previous=before,
            end=snap.get("end"),
            errors=errors,
        )
        atomic_write(path, json.dumps(data).encode())
    finally:
        with LOCK:
            STATES.pop(root, None)


def start(root: Path, kind: str = "all", clock: datetime | None = None) -> None:
    with LOCK:
        if root in STATES:
            raise Conflict("已在更新。请等待完成。")
        STATES[root] = "准备更新"
    threading.Thread(
        target=_run, args=(root, clock or datetime.now(CN_TZ), kind), name="picks-refresh", daemon=True
    ).start()


def launch(app: Flask) -> None:
    def run() -> None:
        with app.app_context():
            root = lab_root()
        while True:
            try:
                clock = datetime.now(CN_TZ)
                if due(root, clock):
                    start(root, clock=clock)
            except Exception as exc:
                LOGGER.warning("Daily data check failed (%s)", type(exc).__name__)
            threading.Event().wait(60)

    threading.Thread(target=run, name="picks-daily", daemon=True).start()
