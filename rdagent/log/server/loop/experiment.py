"""Comparable, chronological trials. Never pass a validation frame into the search."""

from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd

from rdagent.log.server.lab_workflow import MIN_HOLDOUT, split_panel, summarize_segment
from rdagent.log.server.team.codegen import expression, render_module, verify_signal
from rdagent.log.server.team.plans import Plan, ResearchError

from .sandbox import check_in_container

Engine = Literal["rules", "docker"]
WARMUP = 120
FEE = 0.001


@dataclass(frozen=True)
class Sample:
    panel: pd.DataFrame
    start: int


def samples(panel: pd.DataFrame) -> tuple[Sample, Sample]:
    cut = len(panel) * 3 // 4
    if min(cut - WARMUP, len(panel) - cut) <= MIN_HOLDOUT:
        raise ResearchError("快照过短。需要预热 120 日并保留足够的研究和验证样本。")
    return Sample(panel.iloc[:cut], WARMUP), Sample(panel, cut)


def module(plan: Plan) -> str:
    """Generate the same equal-rank blend used by the local interpreter."""
    source = render_module([expression(idea) for idea in plan.ideas])
    calls = [f"factor_{i}(close).where(active)" for i in range(1, len(plan.ideas) + 1)]
    body = (
        calls[0]
        if len(calls) == 1
        else "(" + " + ".join(f"{call}.rank(axis=1, pct=True)" for call in calls) + f") / {len(calls)}"
    )
    return source + f"\n\ndef signal(close: pd.DataFrame, active: pd.DataFrame) -> pd.DataFrame:\n    return {body}\n"


def portfolio(close: pd.DataFrame, signal: pd.DataFrame, horizon: int) -> dict:
    """Close-to-close equal-weight top quintile. T signal, T+1 entry, explicit cash for failed fills."""
    prices = close.to_numpy(dtype=float)
    signals = signal.to_numpy(dtype=float)
    nav = [1.0]
    sessions = [str(close.index[1].date())]
    trades = 0
    missing = 0
    for t in range(0, len(close) - horizon - 1, horizon):
        row = signals[t]
        eligible = np.flatnonzero(np.isfinite(row))
        count = len(eligible) // 5
        if count == 0:
            nav.extend([nav[-1]] * horizon)
        else:
            picks = eligible[np.argsort(-row[eligible], kind="stable")[:count]]
            path = prices[t + 1 : t + 2 + horizon, picks]
            filled = np.isfinite(path[0]) & (path[0] > 0)
            missing += int((~filled).sum())
            trades += int(filled.sum())
            # Mark missing closes at their last known value. Never drop a holding based on its future availability.
            marked = np.where(np.isfinite(path) & (path > 0), path, np.nan)
            missing += int(np.isnan(marked[1:, filled]).sum())
            last = np.where(filled, marked[0], 1.0)
            base = last.copy()
            capital = nav[-1]
            for k, values in enumerate(marked[1:], start=1):
                last = np.where(np.isfinite(values), values, last)
                growth = np.where(filled, last / base * (1 - FEE) ** (1 + int(k == horizon)), 1.0)
                nav.append(float(capital * growth.mean()))
        sessions.extend(str(day.date()) for day in close.index[t + 2 : t + 2 + horizon])
    if not trades:
        raise ResearchError("没有足够的可交易样本。已停止实验。")
    drawdown = float(1 - np.min(np.asarray(nav) / np.maximum.accumulate(nav)))
    return {
        "net": nav[-1] - 1,
        "drawdown": drawdown,
        "ratio": (nav[-1] - 1) / drawdown if drawdown > 1e-10 else None,
        "curve": list(zip(sessions, nav, strict=True)),
        "trades": trades,
        "missing": missing,
    }


def signals_for(plan: Plan, close: pd.DataFrame, active: pd.DataFrame) -> pd.DataFrame:
    signals = []
    for idea in plan.ideas:
        checked = verify_signal(expression(idea), idea, close)
        if not all(checked.checks.values()):
            raise ResearchError("信号检查未通过。已停止实验。")
        signals.append(checked.signal.where(active))
    signal = signals[0]
    if len(signals) > 1:
        signal = sum(s.rank(axis=1, pct=True) for s in signals) / len(signals)
    return signal


def measure(plan: Plan, sample: Sample, engine: Engine) -> dict:
    close, active = split_panel(sample.panel)
    signal = signals_for(plan, close, active)
    if engine == "docker":
        check_in_container(module(plan), close, active, signal)
    close, signal = close.iloc[sample.start :], signal.iloc[sample.start :]
    scores = summarize_segment(close, signal, plan.horizon)
    if scores["days"] < MIN_HOLDOUT:
        raise ResearchError("有效评价少于 30 日。无法比较。请缩短持有期或更换快照。")
    return {key: scores[key] for key in ("start", "end", "days", "rank_ic")} | portfolio(close, signal, plan.horizon)
