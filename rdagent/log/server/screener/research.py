"""Evidence graph. Only the price branch has historical point-in-time coverage."""

from pathlib import Path
from typing import TypedDict

import numpy as np
import pandas as pd
from langgraph.graph import END, START, StateGraph

from . import sources
from .intent import LABELS, Strategy

HOLD = 5
FEE = 0.001


class State(TypedDict, total=False):
    root: Path
    close: pd.DataFrame
    active: pd.DataFrame
    strategy: Strategy
    end: str
    reports: dict
    watch: list[str]
    returns: pd.DataFrame
    volatility: pd.DataFrame
    prices: pd.DataFrame | None
    components: dict[str, pd.Series]
    financial: pd.Series
    allowed: set[str]
    scores: pd.Series
    market: dict
    risks: dict
    events: dict
    history: dict | None
    result: dict


def technical(s: State) -> dict:
    close, active, plan = s["close"], s["active"], s["strategy"]
    n = plan.window
    vol = close.pct_change(fill_method=None).rolling(n).std()
    ret = close.pct_change(n, fill_method=None).where(vol.notna())
    features = {"momentum": ret, "reversal": -ret, "low_vol": -vol}
    ranks = {k: features[k].where(active).rank(axis=1, pct=True) * 100 for k in plan.factors if k in features}
    return dict(
        returns=ret,
        volatility=vol,
        prices=sum(ranks.values()) / len(ranks) if ranks else None,
        components={k: frame.iloc[-1] for k, frame in ranks.items()},
    )


def fundamental(s: State) -> dict:
    rows = s["reports"]["rows"]
    frame = (
        pd.DataFrame.from_dict(rows, orient="index")
        .reindex(index=s["active"].columns, columns=["roe", "growth", "profit"])
        .astype(float)
    )
    eligible = frame.where(s["active"].iloc[-1], axis=0).dropna()
    eligible = eligible.loc[(eligible.profit > 0) & (eligible.roe > 0) & (eligible.growth > 0)]
    return dict(financial=eligible[["roe", "growth"]].rank(pct=True).mean(axis=1) * 100)


def breadth(s: State) -> dict:
    ret = s["returns"].iloc[-1].where(s["active"].iloc[-1]).dropna()
    industries = pd.Series({k: v["industry"] for k, v in s["reports"]["rows"].items() if v["industry"]}, dtype=object)
    group = ret.groupby(industries).agg(["median", "size"])
    group = group[group["size"] >= 3].sort_values("median", ascending=False)
    return dict(
        market=dict(
            up=int((ret > 0).sum()),
            valid=len(ret),
            median=sources.number(ret.median() * 100),
            sectors=[
                dict(name=k, change=sources.number(v["median"] * 100), count=int(v["size"]))
                for k, v in group.head(3).iterrows()
            ],
        )
    )


def replay(close: pd.DataFrame, active: pd.DataFrame, ranks: pd.DataFrame, count: int) -> dict | None:
    """Form at T, enter at T+1, mark daily, exit at T+6. Never replace a failed entry."""
    days = min(120, ((len(close) - 2) // HOLD) * HOLD)
    start = len(close) - days - 2
    curves = [[str(close.index[start + 1].date()), 100.0, 100.0]]
    nav = base = 1.0
    wins = missing = periods = 0
    for day in range(start, len(close) - HOLD - 1, HOLD):
        scores = ranks.iloc[day].dropna().sort_values(ascending=False, kind="stable")
        if len(scores) < count:
            return None
        chosen = scores.index[:count]
        pool = active.columns[active.iloc[day]]
        prices = close.iloc[day + 1 : day + HOLD + 2].loc[:, pool]
        missing += int(prices.isna().any().sum())
        valid = prices.iloc[0].notna()
        changes = prices.ffill().div(prices.iloc[0]) - 1
        changes = changes.fillna(0)
        net = changes.loc[:, chosen].mean(axis=1) - FEE * valid[chosen].mean()
        benchmark = changes.mean(axis=1) - FEE * valid.mean()
        net.iloc[-1] -= FEE * (changes.loc[:, chosen].iloc[-1] + valid[chosen].astype(float)).mean()
        benchmark.iloc[-1] -= FEE * (changes.iloc[-1] + valid.astype(float)).mean()
        for i in range(1, HOLD + 1):
            curves.append(
                [str(prices.index[i].date()), nav * (1 + net.iloc[i]) * 100, base * (1 + benchmark.iloc[i]) * 100]
            )
        nav, base = curves[-1][1] / 100, curves[-1][2] / 100
        wins += int(net.iloc[-1] > 0)
        periods += 1
    if not periods:
        return None
    values = np.array([row[1] for row in curves])
    return dict(
        curves=curves,
        periods=periods,
        wins=wins,
        missing=missing,
        change=round((nav - 1) * 100, 2),
        benchmark=round((base - 1) * 100, 2),
        drawdown=round((1 - (values / np.maximum.accumulate(values)).min()) * 100, 2),
    )


def quant(s: State) -> dict:
    ranks = s["prices"]
    return dict(history=None if ranks is None else replay(s["close"], s["active"], ranks, s["strategy"].count))


def combine(s: State) -> dict:
    plan = s["strategy"]
    prices = s["prices"]
    scores = prices.iloc[-1] if prices is not None else s["financial"]
    if prices is not None and "quality" in plan.factors:
        scores = (scores * (len(plan.factors) - 1) + s["financial"]) / len(plan.factors)
    scores = scores.where(s["active"].iloc[-1] & s["returns"].iloc[-1].notna()).dropna()
    if "allowed" in s:
        scores = scores[scores.index.isin(s["allowed"])]
    return dict(scores=scores.sort_index().sort_values(ascending=False, kind="stable"))


def announcements(s: State) -> dict:
    codes = set(s["scores"].head(s["strategy"].count).index) | set(s["watch"])
    return dict(events={k: sources.news(s["root"], k, s["end"]) for k in codes})


def risk(s: State) -> dict:
    last = s["close"].iloc[-1]
    fall = last / s["close"].tail(21).max() - 1
    results = {}
    for code in s["events"]:
        flags = []
        if not s["active"].iloc[-1].get(code, False):
            flags.append("已不在股票池")
        elif pd.isna(s["returns"].iloc[-1][code]):
            flags.append("行情不完整")
        if fall.get(code, 0) <= -0.1:
            flags.append(f"距近21日高点下跌 {-fall[code]:.1%}")
        if s["volatility"].iloc[-1].get(code, 0) >= 0.03:
            flags.append("日波动 ≥ 3%")
        report = s["reports"]["rows"].get(code, {})
        if (report.get("profit") or 0) < 0:
            flags.append("报告期亏损")
        if (report.get("growth") or 0) < 0:
            flags.append("净利润同比下滑")
        if any(row["tag"] == "需核实" for row in s["events"][code] or []):
            flags.append("公告需核实")
        results[code] = flags
    return dict(risks=results)


def summarize(s: State) -> dict:
    plan = s["strategy"]

    factors = s["components"] | {"quality": s["financial"]}

    def row(code: str) -> dict:
        info = s["reports"]["rows"].get(code)
        line = s["close"][code].tail(30).dropna() if code in s["close"] else pd.Series(dtype=float)
        return dict(
            symbol=code,
            name=info["name"] if info else code,
            report=info,
            breakdown={key: sources.number(factors[key].get(code)) for key in plan.factors},
            score=sources.number(s["scores"].get(code)),
            change=sources.number(s["returns"].iloc[-1].get(code, np.nan) * 100),
            vol=sources.number(s["volatility"].iloc[-1].get(code, np.nan) * 100),
            risks=s["risks"][code],
            news=s["events"][code],
            line=line.tolist(),
            available=code in s["close"] and bool(s["active"].iloc[-1][code]),
        )

    price = [LABELS[k] for k in plan.factors if k != "quality"]
    return dict(
        result=dict(
            end=s["end"],
            strategy=plan.model_dump(),
            market=s["market"],
            eligible=len(s["scores"]),
            coverage=sum(k in s["reports"]["rows"] for k in s["active"].columns[s["active"].iloc[-1]]),
            period=s["reports"]["period"],
            fetched=s["reports"]["fetched"],
            history=s["history"],
            question=f"{plan.window}日{'和'.join(price)}对未来5日收益的影响" if price else None,
            picks=[row(code) for code in s["scores"].head(plan.count).index],
            watch=[row(code) for code in s["watch"]],
        )
    )


def build_graph() -> object:
    graph = StateGraph(State)
    for stage in (technical, fundamental, breadth, quant, combine, announcements, risk, summarize):
        graph.add_node(stage.__name__, stage)
    graph.add_edge(START, "technical")
    graph.add_edge(START, "fundamental")
    graph.add_edge("technical", "breadth")
    graph.add_edge("technical", "quant")
    graph.add_edge(["technical", "fundamental"], "combine")
    graph.add_edge("combine", "announcements")
    graph.add_edge("announcements", "risk")
    graph.add_edge(["risk", "quant", "breadth"], "summarize")
    graph.add_edge("summarize", END)
    return graph.compile()


screen = build_graph()
