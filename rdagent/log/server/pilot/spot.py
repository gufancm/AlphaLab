"""One-time, quote-based virtual purchases. Never write intraday ticks into daily history."""

import math
import re
from dataclasses import dataclass
from datetime import datetime, time

import pandas as pd
import requests

from rdagent.log.server.lab_market import CN_TZ
from rdagent.log.server.screener import daily
from rdagent.log.server.team.plans import ResearchError

from . import fees


@dataclass(frozen=True)
class Quote:
    stamp: datetime
    fen: int
    previous: int
    upper: int
    lower: int = 0


def clock() -> datetime:
    return datetime.now(CN_TZ)


def session(at: datetime) -> bool:
    return at.weekday() < 5 and (time(9, 30) <= at.time() < time(11, 30) or time(13) <= at.time() < time(14, 57))


def cents(raw: str) -> int:
    if not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,2})?", raw):
        raise ValueError("Invalid quote")
    return round(float(raw) * 100)


def parse(body: str, symbols: list[str], at: datetime) -> dict[str, Quote]:
    found = {}
    for line in body.splitlines():
        fields = line.split("~")
        code = fields[0][2:10].upper()
        try:
            if code not in symbols or fields[2] != code[2:] or not fields[0].startswith("v_"):
                continue
            stamp = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=CN_TZ)
            if not session(stamp) or not session(at) or not 0 <= (at - stamp).total_seconds() <= 90:
                continue
            last, previous, low, high = (cents(fields[i]) for i in (3, 4, 34, 33))
            if not (0 < low <= last <= high and previous > 0 and int(fields[6]) > 0):
                continue
            upper = cents(fields[47]) if code != "SH000300" else 0
            if code != "SH000300" and not upper:
                continue
            lower = cents(fields[48]) if fields[48] and code != "SH000300" else 0
            found[code] = Quote(stamp, last, previous, upper, lower)
        except (ValueError, IndexError):
            continue
    return found


def quotes(symbols: list[str]) -> dict[str, Quote]:
    if not session(clock()):
        raise ResearchError("当前不在盘中模拟时段。请于交易日 09:30-11:30 或 13:00-14:57 重试。")
    try:
        response = requests.get("https://qt.gtimg.cn/q=" + ",".join(symbols).lower(), timeout=(3, 5))
        response.raise_for_status()
    except requests.RequestException:
        raise ResearchError("盘中报价暂不可用。请稍后重试。") from None
    return parse(response.content.decode("gb18030", errors="replace"), symbols, clock())


def check_day(end: str) -> None:
    at = clock()
    if not session(at):
        raise ResearchError("请在交易日 09:30-11:30 或 13:00-14:57 按现价建仓。也可以选择下一交易日收盘建仓。")
    today = at.date().isoformat()
    # Map a quote's reference close only to the immediately preceding daily bar.
    if (at.date() - datetime.fromisoformat(end).date()).days != 1:
        history = daily.download("SH000300", today)
        if max((day for day in history if day < today), default=None) != end:
            raise ResearchError("收盘数据没有衔接到上个交易日。请先更新全部。")


def preflight(end: str) -> None:
    check_day(end)
    if "SH000300" not in quotes(["SH000300"]):
        raise ResearchError("没有新鲜的盘中指数报价。请稍后重试或选择收盘建仓。未调用模型。")


def buy(state: dict, previous: pd.Series, batch: dict[str, Quote] | None = None) -> None:
    """Fill a frozen list once. Each available slot has its own equal cash budget."""
    selection = state.get("selection")
    if not selection or state["status"] != "active" or state["orders"] or state["positions"] or state["remaining"]:
        raise ResearchError("仅支持尚未建仓的活跃选股账户。")
    check_day(state["asof"])
    symbols = [row["symbol"] for row in selection["items"]]
    prices = quotes([*symbols, "SH000300"]) if batch is None else batch
    ticks = {k: prices[k] for k in symbols if k in prices}
    if not ticks:
        raise ResearchError("未取得 90 秒内的有效盘中报价。未成交。")
    cfg = state["config"]
    budget = cfg["capital"] / len(symbols)
    ceiling = selection.get("max_price_fen")
    at = clock().isoformat(timespec="seconds")
    selection["execution"] = "now"
    selection.pop("entry_error", None)
    state["entered_at"] = at
    if "SH000300" in prices:
        state["index_entry"] = prices["SH000300"].fen / 100
    for code in symbols:
        tick = ticks.get(code)
        ref = float(previous.get(code, float("nan")))
        reason = ""
        price = fee = 0.0
        units = 0
        if not tick or not math.isfinite(ref) or ref <= 0:
            reason = "缺价或报价过期"
        else:
            scaled = tick.fen * (10000 + cfg["slip_bps"])
            price = scaled / 1_000_000
            if ceiling is not None and scaled > ceiling * 10000:
                reason = "含滑点价格超上限"
            elif (
                tick.fen >= tick.upper
                or scaled > tick.upper * 10000
                or tick.fen * 100 >= tick.previous * (100 + cfg["limit_pct"])
            ):
                reason = "上涨限制"
            else:
                available = fees.buying_power(cfg, min(budget, state["cash"]))
                units = int(available // (100 * price)) * 100
                if units:
                    fee = fees.charge(cfg, "buy", units * price)
                    cost = price + fee / units
                    state["fees"] += fee
                    state["cash"] -= units * price + fee
                    # Future adjusted bars use the same basis as the snapshot's final bar.
                    state["positions"][code] = dict(
                        units=units, mark=tick.fen / 100, cost=cost, scale=tick.previous / (100 * ref), stale=False
                    )
                else:
                    reason = "不足一手"
        if reason:
            state["blocked"] += 1
        state["orders"].append(
            dict(
                date=at[:10],
                quote_at=tick.stamp.isoformat() if tick else None,
                symbol=code,
                side="buy",
                units=units,
                price=None if reason else price,
                fee=fee,
                reason=reason,
                quote_fen=tick.fen if tick else None,
            )
        )
    state["order_count"] = len(state["orders"])


def live_mark(state: dict, pos: dict, tick: Quote) -> float:
    if state.get("entered_at") and state["asof"] < state["entered_at"][:10]:
        return tick.fen / 100
    return pos["mark"] * tick.fen / tick.previous


def sell(state: dict, code: str) -> None:
    """One explicitly confirmed full exit. A model response never invokes this function."""
    pos = state["positions"].get(code)
    if not state.get("selection") or state["status"] != "active" or not pos:
        raise ResearchError("仅活跃的选股账户可卖出已有持仓。")
    if pos["stale"]:
        raise ResearchError("持仓缺少上一交易日收盘价。请更新行情。")
    check_day(state["asof"])
    entry = next(o for o in state["orders"] if o["symbol"] == code and o["side"] == "buy" and o["units"])
    tick = quotes([code]).get(code)
    if not tick or not tick.lower:
        raise ResearchError("缺少有效报价或跌停参考价。未卖出。")
    day = tick.stamp.date().isoformat()
    if entry["date"] >= day:
        raise ResearchError("模拟账户采用 T+1。买入日不能卖出。")
    cfg = state["config"]
    factor = 1 - cfg["slip_bps"] / 10000
    if tick.fen * factor < tick.lower or tick.fen * 100 <= tick.previous * (100 - cfg["limit_pct"]):
        raise ResearchError("达到下跌限制。保留持仓。")
    price = live_mark(state, pos, tick) * factor
    credit = price * pos["units"]
    fee = fees.charge(cfg, "sell", credit)
    realized = credit - fee - pos["cost"] * pos["units"]
    state["cash"] += credit - fee
    state["fees"] += fee
    state["orders"].append(
        dict(
            date=day,
            quote_at=tick.stamp.isoformat(),
            quote_fen=tick.fen,
            symbol=code,
            side="sell",
            units=pos["units"],
            price=price,
            fee=fee,
            reason="",
            realized=realized,
        )
    )
    state["order_count"] += 1
    del state["positions"][code]


def valuation(state: dict, batch: dict[str, Quote] | None = None, *, history: dict | None = None) -> dict:
    """Read-only marks and P&L. Never change historical closes or order state."""
    if not state.get("selection"):
        return state
    positions = state["positions"]
    ticks = {}
    note = "按账面价估值"
    reference = None
    if (positions or state["orders"]) and state["status"] == "active" and session(clock()):
        try:
            if batch is None:
                check_day(state["asof"])
                batch = quotes([*positions, "SH000300"])
            reference = batch.get("SH000300")
            ticks = {k: batch[k] for k in positions if k in batch}
        except ResearchError as exc:
            note = str(exc)
    marks = {k: live_mark(state, positions[k], q) for k, q in ticks.items() if not positions[k]["stale"]}
    if marks:
        note = "盘中估值 · " + min(q.stamp.strftime("%H:%M:%S") for q in ticks.values())
        if len(marks) < len(positions):
            note += " · 缺价沿用账面价"
    floating = sum(p["units"] * (marks.get(k, p["mark"]) - p["cost"]) for k, p in positions.items())
    realized = sum(o.get("realized", 0) for o in state["orders"])
    equity = state["cash"] + sum(p["units"] * marks.get(k, p["mark"]) for k, p in positions.items())
    series = history or {}
    first = next((o["date"] for o in state["orders"] if o["side"] == "buy" and o["units"]), None)
    base = state.get("index_entry") if state.get("entered_at") else series.get(first)
    current = reference.fen / 100 if reference and (not positions or marks) else series.get(state["asof"])
    if state.get("entered_at") and state["asof"] < state["entered_at"][:10] and not marks:
        current = None
    benchmark = current / base - 1 if base and current and first else None
    return state | dict(
        estimate=dict(
            equity=equity,
            index_return=benchmark,
            marks=marks,
            note=note,
            floating=floating,
            realized=realized,
            market_day=clock().date().isoformat(),
            session=session(clock()),
        )
    )
