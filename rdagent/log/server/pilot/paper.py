"""Event-based simulated accounts. No broker integration or real orders."""

from typing import Literal

import numpy as np
import pandas as pd
from pydantic import Field

from rdagent.log.server.lab_market import load_close
from rdagent.log.server.lab_workflow import split_panel
from rdagent.log.server.loop.experiment import signals_for
from rdagent.log.server.loop.store import Conflict, Store
from rdagent.log.server.team.plans import Contract, Plan, ResearchError

from . import records


class Account(Contract):
    job: str = Field(pattern=r"^[0-9a-f]{32}$")
    capital: float = Field(ge=10000, le=100000000, allow_inf_nan=False)
    size: int = Field(ge=1, le=30)
    fee_bps: int = Field(ge=0, le=100)
    slip_bps: int = Field(ge=0, le=100)
    limit_pct: int = Field(ge=5, le=30)
    stop_pct: int = Field(ge=1, le=60)
    start: Literal["replay", "forward"]
    auto: bool = False


class Command(Contract):
    revision: int = Field(ge=1)
    action: Literal["advance", "pause", "resume", "sync", "archive"]
    sessions: int = Field(default=1, ge=1, le=250)


def prices(store: Store, digest: str) -> pd.DataFrame:
    try:
        return load_close(store.root, digest)
    except (ValueError, FileNotFoundError) as exc:
        raise ResearchError("原始行情快照不可用。") from exc


def open_account(store: Store, request: Account, latest: str | None = None) -> dict:
    job = store.get(request.job)
    if job["status"] != "completed" or not job["best"]:
        raise ResearchError("请先完成研究和留出验证。")
    trial = job["rows"][job["best"] - 1]
    plan = Plan.model_validate(trial["plan"])
    snapshot = job["query"]["snapshot"]
    if request.start == "forward" and latest:
        snapshot = latest
    panel = prices(store, snapshot)
    cursor = len(panel) * 3 // 4 if request.start == "replay" else len(panel) - 1
    day = str(panel.index[cursor].date())
    initial = dict(date=day, equity=request.capital, benchmark=request.capital, drawdown=0.0)
    return records.add(
        store,
        "account",
        dict(
            config=request.model_dump(),
            plan=plan.model_dump(),
            label=trial["label"],
            version=trial["number"],
            snapshot=snapshot,
            universe=job["query"]["universe"],
            status="active",
            cash=request.capital,
            positions={},
            orders=[],
            curve=[initial],
            fees=0.0,
            blocked=0,
            alerts=[],
            peak=request.capital,
            remaining=len(panel) - 1 - cursor,
            asof=day,
            next_due=1,
            order_count=0,
        ),
    )


def tradable(price: float, previous: float, side: str, limit: int) -> str:
    if not np.isfinite(price) or price <= 0 or not np.isfinite(previous) or previous <= 0:
        return "缺价"
    move = (price / previous - 1) * 100
    if side == "buy" and move >= limit - 1e-7:
        return "上涨限制"
    if side == "sell" and move <= -limit + 1e-7:
        return "下跌限制"
    return ""


def transact(
    state: dict, date: str, symbol: str, side: str, current: pd.Series, previous: pd.Series, budget: float
) -> None:
    cfg = state["config"]
    mid = float(current.get(symbol, np.nan))
    reason = tradable(mid, float(previous.get(symbol, np.nan)), side, cfg["limit_pct"])
    sign = 1 if side == "buy" else -1
    price = mid * (1 + sign * cfg["slip_bps"] / 10000)
    rate = cfg["fee_bps"] / 10000
    units = 0
    if not reason:
        if side == "buy":
            units = int(min(budget, state["cash"]) / (price * (1 + rate)) // 100) * 100
            if not units:
                reason = "不足一手"
        else:
            units = state["positions"][symbol]["units"]
    fee = 0.0
    if reason:
        state["blocked"] += 1
    else:
        fee = price * units * rate
        state["fees"] += fee
        state["cash"] -= sign * price * units + fee
        if side == "buy":
            state["positions"][symbol] = dict(units=units, mark=mid, cost=price * (1 + rate))
        else:
            del state["positions"][symbol]
    state["order_count"] += 1
    state["orders"].append(
        dict(date=date, symbol=symbol, side=side, units=units, price=None if reason else price, fee=fee, reason=reason)
    )


def advance(state: dict, panel: pd.DataFrame, sessions: int) -> None:
    """Only yesterday's eligibility and signal can determine today's candidate list."""
    if state["status"] != "active":
        raise Conflict("账户已暂停或归档。")
    plan = Plan.model_validate(state["plan"])
    cfg = state["config"]
    if pd.Timestamp(state["asof"]) not in panel.index:
        raise Conflict("快照缺少上次结算日。")
    cursor = int(panel.index.get_loc(pd.Timestamp(state["asof"])))
    stop = min(cursor + sessions + 1, len(panel))
    if stop <= cursor + 1:
        raise Conflict("已经到达快照末日。请同步后再推进。")
    close, active = split_panel(panel.iloc[:stop])
    signals = signals_for(plan, close, active)
    for i in range(cursor + 1, stop):
        date = str(close.index[i].date())
        current, previous = close.iloc[i], close.iloc[i - 1]
        positions = state["positions"]
        if len(state["curve"]) >= state["next_due"]:
            picks = signals.iloc[i - 1].dropna().nlargest(cfg["size"]).index.tolist()
            for symbol in list(positions):
                if symbol not in picks:
                    transact(state, date, symbol, "sell", current, previous, 0)
            entries = [s for s in picks if s not in positions][: max(0, cfg["size"] - len(positions))]
            budget = state["cash"] / max(1, len(entries))
            for symbol in entries:
                transact(state, date, symbol, "buy", current, previous, budget)
            state["next_due"] += plan.horizon
        for symbol, pos in positions.items():
            mark = float(current.get(symbol, np.nan))
            pos["stale"] = not np.isfinite(mark) or mark <= 0
            if not pos["stale"]:
                pos["mark"] = mark
        equity = state["cash"] + sum(pos["mark"] * pos["units"] for pos in positions.values())
        state["peak"] = max(state["peak"], equity)
        dd = 1 - equity / state["peak"]
        returns = current.div(previous).sub(1).where(active.iloc[i - 1]).replace([np.inf, -np.inf], np.nan)
        bench = state["curve"][-1]["benchmark"] * (
            1 + float(returns.fillna(0)[active.iloc[i - 1]].mean() if active.iloc[i - 1].any() else 0)
        )
        state["curve"].append(dict(date=date, equity=equity, benchmark=bench, drawdown=dd))
        state.update(asof=date, remaining=len(panel) - 1 - i)
        if dd * 100 >= cfg["stop_pct"]:
            state["status"] = "paused"
            state["alerts"].append(dict(date=date, message=f"回撤达到 {dd:.2%}。已暂停模拟并保留持仓。"))
            break


def operate(store: Store, uid: str, cmd: Command, latest: str | None = None) -> dict:
    state = records.find(store, "account", uid)
    if state["revision"] != cmd.revision or state["status"] == "archived":
        raise Conflict("账户状态已变化或已归档。")
    if cmd.action == "advance":
        advance(state, prices(store, state["snapshot"]), cmd.sessions)
    elif cmd.action == "sync":
        if not latest or latest == state["snapshot"] or state["remaining"]:
            raise Conflict("尚无新行情或当前回放未结束。")
        old = prices(store, state["snapshot"])
        new = prices(store, latest)
        boundary = pd.Timestamp(state["asof"])
        if boundary not in new.index or new.index[-1] <= boundary:
            raise Conflict("新快照与结算日不连续。")
        old_close, _ = split_panel(old)
        new_close, _ = split_panel(new)
        held = list(state["positions"])
        if held and (
            not set(held).issubset(new_close.columns)
            or not np.allclose(old_close.loc[boundary, held], new_close.loc[boundary, held], equal_nan=True, rtol=1e-6)
        ):
            raise Conflict("持仓复权价格发生变化。为避免虚假盈亏请新建账户。")
        if new.index.get_loc(boundary) < max(i.lookback for i in Plan.model_validate(state["plan"]).ideas):
            raise Conflict("新行情预热天数不足。")
        advance(state, new, len(new))
        state["snapshot"] = latest
    elif cmd.action == "archive":
        state["status"] = "archived"
    elif cmd.action == "pause" and state["status"] == "active":
        state["status"] = "paused"
    elif cmd.action == "resume" and state["status"] == "paused":
        state["status"] = "active"
    else:
        raise Conflict("当前账户状态不支持该操作。")
    return records.change(store, "account", state, cmd.revision)
