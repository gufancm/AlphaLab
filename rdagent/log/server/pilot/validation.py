"""Expanding-window diagnostics over a prespecified grid. Holdout observations are excluded."""

from itertools import pairwise

import numpy as np

from rdagent.log.server.lab_workflow import split_panel
from rdagent.log.server.loop.experiment import WARMUP, portfolio, samples, signals_for
from rdagent.log.server.loop.search import variant
from rdagent.log.server.loop.store import Store
from rdagent.log.server.team.plans import Plan, ResearchError

from .paper import prices


def walk_forward(store: Store, job: dict) -> list[dict]:
    if job["status"] != "completed":
        raise ResearchError("请先完成实验。")
    seed = Plan.model_validate(job["seed"])
    dev, _ = samples(prices(store, job["query"]["snapshot"]))
    close, active = split_panel(dev.panel)
    candidates = {}
    for w in (5, 20, 60):
        try:
            plan = variant(seed, w)
        except ResearchError:
            continue
        candidates[w] = signals_for(plan, close, active)
    edges = np.linspace(WARMUP, len(close), 5, dtype=int)
    results = []
    for left, right in pairwise(edges[1:]):
        if right - left < max(20, seed.horizon + 2):
            raise ResearchError("研究期不足以进行三段滚动验证。")
        train = {
            w: portfolio(close.iloc[WARMUP:left], sig.iloc[WARMUP:left], seed.horizon)["net"]
            for w, sig in candidates.items()
        }
        selected = max(train, key=train.get)
        test = portfolio(close.iloc[left:right], candidates[selected].iloc[left:right], seed.horizon)
        daily = (
            close.iloc[left:right]
            .pct_change(fill_method=None)
            .fillna(0)
            .where(active.iloc[left:right].shift(1, fill_value=False))
        )
        benchmark = float((1 + daily.iloc[2 : len(test["curve"]) + 1].mean(axis=1).fillna(0)).prod() - 1)
        results.append(
            dict(
                window=selected,
                train=train[selected],
                net=test["net"],
                benchmark=benchmark,
                start=test["curve"][0][0],
                end=test["curve"][-1][0],
                drawdown=test["drawdown"],
            )
        )
    return results
