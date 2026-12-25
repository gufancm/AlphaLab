"""V7 forward research. Specialist nodes share dated evidence, never trading tools."""

from pathlib import Path
from typing import Literal, TypedDict

import pandas as pd
from langgraph.graph import END, START, StateGraph
from pydantic import Field, ValidationError

from rdagent.log.server.pilot import spot
from rdagent.log.server.team import models
from rdagent.log.server.team.plans import Contract, ResearchError

from . import evidence, sources


class Context(TypedDict, total=False):
    root: Path
    close: pd.DataFrame
    active: pd.DataFrame
    codes: list[str]
    end: str
    reports: dict
    market: dict
    sector: dict
    indicators: dict
    statements: dict
    ratios: dict
    events: dict
    rows: dict
    veto: list[str]


def market(s: Context) -> dict:
    close = s["close"].where(s["active"])
    ret = close.pct_change(20, fill_method=None).iloc[-1].dropna()
    breadth = sources.number(100 * (ret > 0).mean())
    regime = "未知" if breadth is None else "偏弱" if breadth < 40 else "偏强" if breadth > 60 else "震荡"
    return dict(market=dict(breadth20=breadth, median20=sources.number(ret.median() * 100), regime=regime))


def industry(s: Context) -> dict:
    ret = s["close"].pct_change(20, fill_method=None).iloc[-1].where(s["active"].iloc[-1])
    groups = pd.Series({k: r.get("industry") for k, r in s["reports"]["rows"].items()}, dtype=object)
    mid = ret.groupby(groups).median()
    return dict(sector={k: sources.number(mid.get(groups.get(k), float("nan")) * 100) for k in s["codes"]})


def technical(s: Context) -> dict:
    values = {}
    for code in s["codes"]:
        price = s["close"][code].tail(90)
        changes = price.diff().tail(14)
        denom = changes.abs().sum()
        macd = price.ewm(span=12, adjust=False).mean() - price.ewm(span=26, adjust=False).mean()
        hist = macd - macd.ewm(span=9, adjust=False).mean()
        last = price.iloc[-1]
        values[code] = dict(
            ret20=sources.number(price.pct_change(20, fill_method=None).iloc[-1] * 100),
            vol20=sources.number(price.pct_change(fill_method=None).tail(20).std() * 100),
            ma20_gap=sources.number((last / price.tail(20).mean() - 1) * 100),
            rsi14=sources.number(100 * changes.clip(lower=0).sum() / denom)
            if denom and changes.count() == 14
            else None,
            macd_hist_pct=sources.number(hist.iloc[-1] * 200 / last)
            if price.tail(35).notna().all() and last > 0
            else None,
            drawdown20=sources.number((last / price.tail(20).max() - 1) * 100),
        )
        bars = sources.candles(s["root"], code, price)["bars"]
        if len(bars) >= 21:
            avg = sum(bar[4] for bar in bars[-21:-1]) / 20
            if avg > 0:
                values[code]["volume_ratio"] = sources.number(bars[-1][4] / avg)
    return dict(indicators=values)


def fundamentals(s: Context) -> dict:
    return dict(statements=evidence.accounts(s["codes"], s["reports"]["period"], s["end"]))


def valuation(s: Context) -> dict:
    return dict(ratios=evidence.ratios(s["root"], s["codes"], s["end"]))


def sentiment(s: Context) -> dict:
    return dict(events=evidence.coverage(s["root"], s["codes"], spot.clock().date().isoformat()))


def risk(s: Context) -> dict:
    rows = {}
    veto = []
    for code in s["codes"]:
        report = s["reports"]["rows"].get(code, {})
        row = {key: report.get(key) for key in ("industry", "roe", "growth", "profit", "revenue", "notice")}
        row["industry20"] = s["sector"][code]
        for key in ("indicators", "statements", "ratios", "events"):
            row.update(s[key].get(code, {}))
        flags = []
        if (row.get("notice_flags") or 0) > 0:
            flags.append("公告待核实")
        if (row.get("operating_cash") or 0) < 0:
            flags.append("经营现金流为负")
        if (row.get("negative_news") or 0) >= 2:
            flags.append("多条偏消极新闻")
        if (row["drawdown20"] or 0) <= -15 or (row["vol20"] or 0) >= 5:
            flags.append("近期价格风险过高")
            veto.append(code)
        row["flags"] = flags
        rows[code] = row
    return dict(rows=rows, veto=veto)


def graph() -> object:
    g = StateGraph(Context)
    agents = (market, industry, technical, fundamentals, valuation, sentiment)
    for agent in agents:
        g.add_node(agent.__name__, agent)
        g.add_edge(START, agent.__name__)
    g.add_node("risk", risk)
    g.add_edge([a.__name__ for a in agents], "risk")
    g.add_edge("risk", END)
    return g.compile()


desk = graph()


class Pick(Contract):
    id: int = Field(ge=1, le=30)
    focus: Literal["momentum", "quality", "low_vol"]
    reason: str = Field(min_length=2, max_length=180)
    exit_if: str = Field(min_length=2, max_length=140)


class Decision(Contract):
    picks: list[Pick] = Field(min_length=1, max_length=10)


class Advice(Contract):
    id: int = Field(ge=1, le=10)
    action: Literal["hold", "watch", "sell"]
    reason: str = Field(min_length=2, max_length=180)
    trigger: str = Field(min_length=2, max_length=140)


class Review(Contract):
    reviews: list[Advice] = Field(min_length=1, max_length=10)


def settings() -> dict:
    config = models.config()
    if not config or config.get("model") in (None, "", "1"):
        raise ResearchError("请先配置可用模型。")
    return config


def public_metrics(row: dict) -> dict:
    return {k: v for k, v in row.items() if k != "links" and v is not None}


def choose(context: dict, pool: list[dict], count: int) -> tuple[list[Pick], str]:
    config = settings()
    data = [
        dict(id=i, ranks=item["breakdown"], metrics=public_metrics(context["rows"][item["symbol"]]))
        for i, item in enumerate(pool, 1)
    ]
    payload = dict(count=count, asof=context["end"], market=context["market"], candidates=data)
    if context.get("policy"):
        payload["policy"] = context["policy"]
    reply = models.client(config)("portfolio_v7", payload)
    try:
        picks = Decision.model_validate(reply).picks
        if len(picks) == count and len({p.id for p in picks}) == count and all(p.id <= len(pool) for p in picks):
            return picks, config["model"]
    except ValidationError:
        pass
    raise ResearchError("V7 结果缺少依据或卖出条件、数量错误或编号无效。未建仓。")


def review(root: Path, book: dict, close: pd.DataFrame, active: pd.DataFrame) -> dict:
    config = settings()
    codes = sorted(book["positions"])
    end = book["asof"]
    context = desk.invoke(
        dict(root=root, codes=codes, end=end, close=close, active=active, reports=sources.reports(root, end))
    )
    marked = spot.valuation(book)
    estimate = marked["estimate"]
    data = []
    for i, code in enumerate(codes, 1):
        pos = book["positions"][code]
        mark = estimate["marks"].get(code, pos["mark"])
        original = next(item for item in book["selection"]["items"] if item["symbol"] == code)
        data.append(
            dict(
                id=i,
                net_return_pct=sources.number((mark / pos["cost"] - 1) * 100),
                original_exit_if=original.get("exit_if"),
                live=code in estimate["marks"],
                metrics=public_metrics(context["rows"][code]),
            )
        )
    stamp = spot.clock().isoformat(timespec="seconds")
    payload = dict(market=context["market"], asof=end, holdings=data)
    if book["selection"].get("policy"):
        payload["entry_policy"] = book["selection"]["policy"]
    result = models.client(config)("exit_v7", payload)
    try:
        decisions = Review.model_validate(result).reviews
    except ValidationError:
        raise ResearchError("模型未返回完整的持仓复核意见。未执行交易。") from None
    if sorted(d.id for d in decisions) != list(range(1, len(codes) + 1)):
        raise ResearchError("持仓编号重复、缺失或超出范围。未执行交易。")
    rows = {
        codes[d.id - 1]: d.model_dump(exclude={"id"})
        | dict(
            pnl=data[d.id - 1]["net_return_pct"],
            live=data[d.id - 1]["live"],
            flags=context["rows"][codes[d.id - 1]]["flags"],
        )
        for d in decisions
    }
    return dict(at=stamp, asof=end, model=config["model"], market=context["market"], rows=rows)
