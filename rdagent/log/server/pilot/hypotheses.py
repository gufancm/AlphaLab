"""Agent-selected, validated extensions of a seed hypothesis."""

import re

from pydantic import Field, ValidationError

from rdagent.log.server.team.models import Completion
from rdagent.log.server.team.plans import WORDS, Contract, Idea, Plan, ResearchError


class Selection(Contract):
    index: int = Field(ge=0)
    note: str = Field(min_length=1, max_length=160)


def propose_plan(leader: dict, rows: list[dict], objective: str, context: list[dict], call: Completion | None) -> dict:
    base = Plan.model_validate(leader["plan"])
    first = base.ideas[0]
    known = {tuple(sorted((i["factor"], i["lookback"]) for i in r["plan"]["ideas"])) for r in rows}
    choices = []
    reasons = []

    def offer(items: list[Idea], note: str) -> None:
        key = tuple(sorted((i.factor, i.lookback) for i in items))
        if not 1 <= len(items) <= 3 or len(set(items)) != len(items) or key in known:
            return
        known.add(key)
        choices.append(Plan(ideas=items, horizon=base.horizon))
        reasons.append(note)

    # Prefer diversification after a negative development return or unstable subperiods.
    metrics = leader["metrics"]
    prefer = "low_vol" if metrics["net"] < 0 or metrics["drawdown"] > 0.1 else "momentum"
    evidence = [k for hit in context for k, expr in WORDS.items() if re.search(expr, hit["text"], re.I)]
    factors = list(
        dict.fromkeys([*evidence, prefer, "reversal", "low_vol", "mean_gap", "momentum", "drawdown", "up_days", "skew"])
    )
    for factor in factors:
        if factor in {i.factor for i in base.ideas}:
            continue
        addition = Idea(factor=factor, lookback=max(first.lookback, 5))
        offer([*base.ideas[:2], addition], f"检验加入{addition.label}后的等权排名能否改善研究期得分。")
        offer([addition], f"单独检验{addition.label}以区分组合与单因子的贡献。")
    for i in range(len(base.ideas)):
        offer(base.ideas[:i] + base.ideas[i + 1 :], "移除一个因子以检查其边际贡献。")
    for w in (5, 10, 20, 40, 60, 120):
        offer([Idea(factor=first.factor, lookback=w), *base.ideas[1:]], "改变首因子的时间尺度。")
    if not choices:
        raise ResearchError("候选假设已用完。")
    index = 0
    if call:
        payload = dict(
            candidates=[p.model_dump() for p in choices],
            objective=objective,
            development=[
                dict(plan=r["plan"], score=r["metrics"][objective], drawdown=r["metrics"]["drawdown"]) for r in rows
            ],
        )
        try:
            decision = Selection.model_validate(call("hypothesis", payload))
            index = decision.index
            note = decision.note
        except ValidationError as exc:
            raise ResearchError("新假设格式错误。") from exc
        if index >= len(choices):
            raise ResearchError("新假设超出候选范围。")
    else:
        note = f"以 V{leader['number']} 为基准。" + reasons[index]
    selected = choices[index]
    return dict(plan=selected.model_dump(), lookback=selected.ideas[0].lookback, note=note)
