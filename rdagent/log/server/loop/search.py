"""Explicit search bounds, trial selection, and isolated LangGraph reviews."""

import re
from collections.abc import Callable
from typing import Literal

import pandas as pd
from pydantic import Field, ValidationError

from rdagent.log.server.team.graph import build_team
from rdagent.log.server.team.models import Completion
from rdagent.log.server.team.plans import Contract, Idea, Plan, Request, ResearchError, normalize

from .experiment import Engine


class Study(Request):
    hybrid: bool = False
    rag: bool = False
    explore: bool = False
    strategy: Literal["single", "team"] = "team"
    rounds: int = Field(ge=1, le=8)
    objective: Literal["ratio", "rank_ic"]
    approval: bool
    engine: Engine = "rules"
    target: float | None = Field(default=None, gt=0, le=100, allow_inf_nan=False)


class Action(Contract):
    action: Literal["pause", "continue", "cancel"]
    revision: int = Field(ge=0)
    lookback: int | None = Field(default=None, ge=2, le=120)


class Proposal(Contract):
    lookback: int
    note: str = Field(min_length=1, max_length=140)


def prepare(query: Study) -> Request:
    if query.hybrid and (not query.rag or query.mode != "model"):
        raise ResearchError("仅模型模式可显式开启远程混合检索。")
    if query.strategy == "single" and query.mode != "model":
        raise ResearchError("单智能体对照需要模型 API。")
    text = normalize(query.question, query.universe)
    limits = re.findall(r"(\d+)\s*轮", text)
    if limits and (len(limits) > 1 or int(limits[0]) != query.rounds):
        raise ResearchError("问题里的轮数和表单不一致。请调整最大轮数。")
    if query.objective != "ratio" and "收益回撤比" in text:
        raise ResearchError("请将优化目标切换为收益回撤比。")
    if query.objective != "rank_ic" and re.search(r"rank[ _]?ic", text):
        raise ResearchError("请将优化目标切换为 Rank IC。")
    if query.objective == "rank_ic" and query.target and query.target > 1:
        raise ResearchError("Rank IC 目标不能超过 1。")
    text = re.sub(r"(?:最多)?(?:迭代)?\s*\d+\s*轮|收益回撤比|rank[ _]?ic", "", text)
    if not re.search(r"\d+\s*(?:个?交易)?(?:日|天|days?|d\b)", text):
        text += " 20日 未来5日"
    if not 2 <= len(text.strip()) <= 500:
        raise ResearchError("请输入简短的研究问题。")
    return Request(question=text.strip(), snapshot=query.snapshot, mode=query.mode, universe=query.universe)


def variant(seed: Plan, window: int) -> Plan:
    try:
        primary = Idea(factor=seed.ideas[0].factor, lookback=window)
        return Plan(ideas=[primary, *seed.ideas[1:]], horizon=seed.horizon)
    except ValidationError as exc:
        raise ResearchError("新窗口与固定因子重复。") from exc


def winner(rows: list[dict], objective: str) -> dict:
    eligible = [row for row in rows if row["metrics"][objective] is not None]
    if not eligible:
        raise ResearchError("所选指标没有有效值。请检查净值曲线或改用 Rank IC。")
    return max(eligible, key=lambda row: row["metrics"][objective])


def propose(
    seed: Plan, rows: list[dict], objective: str, call: Completion | None, history: dict[int, dict]
) -> Proposal:
    best = winner(rows, objective)
    center = best["lookback"]
    score = best["metrics"][objective]
    used = {r["lookback"] for r in rows}
    if seed.ideas[0].factor == "skew":
        used.add(2)
    used.update(idea.lookback for idea in seed.ideas[1:] if idea.factor == seed.ideas[0].factor)
    # Promote a stronger historical window once, without spending a model request on exact recall.
    prior = {
        n: r[objective]
        for n, r in history.items()
        if n not in used and r[objective] is not None and r[objective] > score
    }
    if prior:
        window = max(prior, key=lambda n: (prior[n], -n))
        return Proposal(
            lookback=window, note=f"同一快照下 {window} 日窗口的研究期得分为 {prior[window]:.4f}。纳入对照复核。"
        )
    # Start with a broad neighborhood, shrink as trials accumulate. Break ties deterministically.
    steps = [max(1, center // (2 ** ((len(rows) + 1) // 2))), max(1, center // 2), 1, 2, 5, 10, 20, 30, 60]
    options = list(dict.fromkeys(w for d in steps for w in (center - d, center + d) if 2 <= w <= 120 and w not in used))
    if not options:
        options = [w for w in range(2, 121) if w not in used]
    if call:
        payload = {
            "objective": objective,
            "seed": seed.model_dump(),
            "candidates": options,
            "development": [
                {"lookback": r["lookback"], **{k: r["metrics"][k] for k in ("net", "drawdown", "ratio", "rank_ic")}}
                for r in rows
            ],
        }
        try:
            chosen = Proposal.model_validate(call("optimizer", payload))
        except ValidationError as exc:
            raise ResearchError("优化建议格式错误。") from exc
        if chosen.lookback not in options:
            raise ResearchError("建议的参数重复或超出候选范围。")
        return chosen
    return Proposal(lookback=options[0], note=f"当前领先窗口为 {center} 日。尝试相邻的 {options[0]} 日窗口。")


def audit(
    query: Request,
    plan: Plan,
    panel: pd.DataFrame,
    call: Completion | None,
    initial: bool,
    observe: Callable[[int, bool], None] | None = None,
) -> str:
    if not initial:
        description = "和".join(idea.label for idea in plan.ideas)
        query = query.model_copy(update={"question": f"评价{description}对未来{plan.horizon}日收益的预测能力"})
    graph = build_team(query, panel, call, prepared=plan)
    output = graph.invoke({"attempts": 0}, interrupt_before=["experiment"])
    if observe:
        observe(output["attempts"], output["decision"] == "accept")
    if output["decision"] != "accept":
        raise ResearchError("独立审查未通过。" + output.get("feedback", ""))
    return output["feedback"]
