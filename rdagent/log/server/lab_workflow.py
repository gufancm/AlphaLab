"""A deterministic LangGraph research workflow. No model, order submission or arbitrary code."""

from time import perf_counter
from typing import Literal, TypedDict

import numpy as np
import pandas as pd
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from pydantic import BaseModel, ConfigDict

from rdagent.log.server.horizons import daily_scores

VERSION = "2.0"
MIN_HOLDOUT = 30


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    factor: Literal["momentum", "reversal", "low_vol"]
    lookback: Literal[5, 10, 20, 60]
    horizon: Literal[1, 5, 10, 20]


class State(TypedDict, total=False):
    plan: Plan
    close: pd.DataFrame
    active: pd.DataFrame
    split: int
    signal: pd.DataFrame
    checks: dict[str, bool]
    train: dict
    test: dict
    verdict: str


def make_signal(close: pd.DataFrame, plan: Plan) -> pd.DataFrame:
    """Only current and previous closes enter the signal. Never forward-fill missing trades."""
    if plan.factor == "low_vol":
        returns = close.pct_change(fill_method=None)
        return -returns.rolling(plan.lookback).std()
    momentum = close.pct_change(plan.lookback, fill_method=None)
    return -momentum if plan.factor == "reversal" else momentum


def prepare(state: State) -> State:
    return {"split": len(state["close"]) * 7 // 10}


def compute(state: State) -> State:
    return {"signal": make_signal(state["close"], state["plan"])}


def review(state: State) -> State:
    """Compare a truncated recomputation to the original signal at two cutoffs."""
    close, signal, split = state["close"], state["signal"], state["split"]
    prefix_ok = all(
        signal.iloc[:stop].equals(make_signal(close.iloc[:stop], state["plan"])) for stop in (split // 2, split)
    )
    return {
        "checks": {
            "calendar": close.index.is_monotonic_increasing and close.index.is_unique,
            "prefix": prefix_ok,
            "finite": not bool(np.isinf(signal.to_numpy()).any()),
            "aligned": signal.index.equals(close.index) and signal.columns.equals(close.columns),
        }
    }


def summarize_segment(close: pd.DataFrame, signal: pd.DataFrame, horizon: int) -> dict:
    # Shift within each time segment. No training label may touch the holdout.
    label = close.shift(-(horizon + 1)).div(close.shift(-1)).sub(1)
    scores = daily_scores(signal, label)
    return {
        "start": str(close.index[0].date()),
        "end": str(close.index[-1].date()),
        "days": len(scores),
        "pairs": int(scores.pairs.sum()),
        "ic": float(scores.ic.mean()) if len(scores) else None,
        "rank_ic": float(scores.rank_ic.mean()) if len(scores) else None,
        "positive": float((scores.rank_ic > 0).mean()) if len(scores) else None,
        "series": [[str(day.date()), float(value)] for day, value in scores.rank_ic.items()],
    }


def evaluate_split(state: State) -> State:
    split, horizon = state["split"], state["plan"].horizon
    close, signal = state["close"], state["signal"].where(state["active"])
    return {
        "train": summarize_segment(close.iloc[:split], signal.iloc[:split], horizon),
        "test": summarize_segment(close.iloc[split:], signal.iloc[split:], horizon),
    }


def conclude(state: State) -> State:
    if not all(state["checks"].values()):
        return {"verdict": "blocked"}
    train, test = state["train"], state["test"]
    if min(train["days"], test["days"]) < MIN_HOLDOUT:
        return {"verdict": "insufficient"}
    left, right = train["rank_ic"], test["rank_ic"]
    if left * right < 0:
        return {"verdict": "changed"}
    if left * right == 0:
        return {"verdict": "neutral"}
    return {"verdict": "positive" if right > 0 else "negative"}


def _route(state: State) -> str:
    return "evaluate" if all(state["checks"].values()) else "report"


def _build_graph() -> CompiledStateGraph:
    graph = StateGraph(State)
    graph.add_node("plan_run", prepare)
    graph.add_node("compute", compute)
    graph.add_node("review", review)
    graph.add_node("evaluate", evaluate_split)
    graph.add_node("report", conclude)
    graph.add_edge(START, "plan_run")
    graph.add_edge("plan_run", "compute")
    graph.add_edge("compute", "review")
    graph.add_conditional_edges("review", _route, ["evaluate", "report"])
    graph.add_edge("evaluate", "report")
    graph.add_edge("report", END)
    return graph.compile()


GRAPH = _build_graph()


def split_panel(close: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Separate prices and point-in-time membership on the same calendar."""
    mask_cols = close.columns.str.startswith("member_")
    members = close.loc[:, mask_cols]
    close = close.loc[:, ~mask_cols]
    active = pd.DataFrame(True, index=close.index, columns=close.columns)
    if not members.empty:
        active = members.rename(columns=lambda name: name.removeprefix("member_")).eq(1)
        if not active.columns.equals(close.columns):
            raise ValueError("Invalid membership columns")
    return close, active


def run_study(plan: Plan, close: pd.DataFrame) -> dict:
    """Only small JSON-compatible updates are persisted, never live graph state."""
    report = {"version": VERSION, "plan": plan.model_dump(), "trace": []}
    close, active = split_panel(close)
    last = perf_counter()
    for update in GRAPH.stream({"plan": plan, "close": close, "active": active}, stream_mode="updates"):
        for name, fields in update.items():
            now = perf_counter()
            report["trace"].append({"name": name, "ms": round((now - last) * 1000)})
            last = now
            report.update({k: v for k, v in fields.items() if k != "signal"})
    return report
