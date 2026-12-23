"""Research delegation, bounded coding feedback, independent checks and local analysis."""

from time import perf_counter
from typing import Literal, TypedDict

import pandas as pd
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from pydantic import ValidationError

from rdagent.log.server.lab_workflow import MIN_HOLDOUT, split_panel, summarize_segment

from .codegen import expression, render_module, validate_expression, verify_signal
from .models import Completion
from .plans import Draft, Plan, Request, ResearchError, Review, normalize, parse_offline

MAX_ATTEMPTS = 2


class State(TypedDict, total=False):
    plan: Plan
    draft: list[str]
    attempts: int
    decision: str
    feedback: str
    source: str
    checks: list[dict]
    results: list[dict]
    conclusion: str


def interpret_result(train: dict, test: dict) -> str:
    if min(train["days"], test["days"]) < MIN_HOLDOUT:
        return "insufficient"
    left, right = train["rank_ic"], test["rank_ic"]
    if left * right < 0:
        return "changed"
    if left * right == 0:
        return "neutral"
    return "positive" if right > 0 else "negative"


def evaluate(plan: Plan, expressions: list[str], panel: pd.DataFrame) -> State:
    close, active = split_panel(panel)
    cut = len(close) * 7 // 10
    scores, checks = [], []
    for idea, source in zip(plan.ideas, expressions, strict=True):
        candidate = verify_signal(source, idea, close)
        checks.append(candidate.checks)
        if not all(candidate.checks.values()):
            return {"decision": "blocked", "checks": checks, "feedback": "截断复算或时间对齐检查失败。"}
        signal = candidate.signal.where(active)
        train = summarize_segment(close.iloc[:cut], signal.iloc[:cut], plan.horizon)
        test = summarize_segment(close.iloc[cut:], signal.iloc[cut:], plan.horizon)
        scores.append({"label": idea.label, "train": train, "test": test, "verdict": interpret_result(train, test)})
    return {"results": scores, "checks": checks, "source": render_module(expressions)}


def plan_query(query: Request, call: Completion | None) -> Plan:
    text = normalize(query.question, query.universe)
    if (query.mode == "model") != bool(call):
        raise ResearchError("研究模式与模型配置不一致。")
    if not call:
        return parse_offline(text)
    result = call("planner", {"question": text, "universe": query.universe})
    if result.get("unsupported"):
        raise ResearchError("请明确可用的价格因子、回看天数和未来评价天数。")
    try:
        return Plan.model_validate(result)
    except ValidationError as exc:
        raise ResearchError("模型给出的计划超出支持范围。请重新描述窗口和因子。") from exc


def build_team(
    query: Request, panel: pd.DataFrame, call: Completion | None, *, prepared: Plan | None = None
) -> CompiledStateGraph:
    text = normalize(query.question, query.universe)
    if query.mode == "model" and call is None:
        raise ResearchError("请先配置模型 API。也可主动选择离线规则。")
    if query.mode == "rules" and call is not None:
        raise ResearchError("离线模式不允许调用模型。")

    def planner(_: State) -> State:
        return {"plan": prepared or plan_query(query, call)}

    def coder(state: State) -> State:
        plan = state["plan"]
        if call:
            raw = call("coder", {"plan": plan.model_dump(), "review": state.get("feedback", "")})
            try:
                lines = Draft.model_validate(raw).expressions
            except ValidationError:
                lines = []
        else:
            lines = [expression(idea) for idea in plan.ideas]
        return {"draft": lines, "attempts": state.get("attempts", 0) + 1}

    def reviewer(state: State) -> State:
        plan, lines = state["plan"], state["draft"]
        try:
            if len(lines) != len(plan.ideas):
                raise ResearchError("请按计划顺序为每个因子生成一个表达式。")
            canonical = [validate_expression(src, idea) for src, idea in zip(lines, plan.ideas, strict=True)]
        except ResearchError as exc:
            return {"decision": "revise", "feedback": str(exc)}
        if call:
            raw = call(
                "reviewer",
                {"question": text, "universe": query.universe, "plan": plan.model_dump(), "expressions": canonical},
            )
            try:
                review = Review.model_validate(raw)
            except ValidationError as exc:
                raise ResearchError("审查结果格式错误。未执行实验。") from exc
            return {"decision": review.action, "feedback": review.note, "draft": canonical}
        return {"decision": "accept", "feedback": "表达式与计划一致。", "draft": canonical}

    def route(state: State) -> Literal["coder", "experiment", "analyst"]:
        if state["decision"] == "accept":
            return "experiment"
        if state["decision"] == "revise" and state["attempts"] < MAX_ATTEMPTS:
            return "coder"
        return "analyst"

    def experiment(state: State) -> State:
        return evaluate(state["plan"], state["draft"], panel)

    def analyst(state: State) -> State:
        if not state.get("results"):
            return {"decision": "blocked", "conclusion": state["feedback"]}
        rows = state["results"]
        verdict = {
            "positive": "两段同为正",
            "negative": "两段同为负",
            "changed": "两段方向相反",
            "insufficient": "有效天数不足",
            "neutral": "至少一段均值为零",
        }
        summary = "。".join(f"{r['label']}的 Rank IC 均值{verdict[r['verdict']]}" for r in rows)
        return {"decision": "completed", "conclusion": summary + "。"}

    graph = StateGraph(State)
    graph.add_node("planner", planner)
    graph.add_node("coder", coder)
    graph.add_node("reviewer", reviewer)
    graph.add_node("experiment", experiment)
    graph.add_node("analyst", analyst)
    graph.add_edge(START, "planner")
    graph.add_edge("planner", "coder")
    graph.add_edge("coder", "reviewer")
    graph.add_conditional_edges("reviewer", route)
    graph.add_edge("experiment", "analyst")
    graph.add_edge("analyst", END)
    return graph.compile()


def run_team(query: Request, panel: pd.DataFrame, call: Completion | None = None) -> dict:
    graph = build_team(query, panel, call)
    trace = []
    output = {"version": "3.0", "question": query.question, "mode": query.mode, "trace": trace}
    start = perf_counter()
    for update in graph.stream({"attempts": 0}, stream_mode="updates"):
        for role, fields in update.items():
            elapsed = round((perf_counter() - start) * 1000)
            engine = "model" if call and role in ("planner", "coder", "reviewer") else "local"
            trace.append(
                {
                    "role": role,
                    "ms": elapsed,
                    "engine": engine,
                    "note": fields.get("feedback", ""),
                    "decision": fields.get("decision", ""),
                }
            )
            for key in ("source", "checks", "decision", "conclusion", "results", "attempts"):
                if key in fields:
                    output[key] = fields[key]
            if role == "planner":
                output["plan"] = fields["plan"].model_dump()
            start = perf_counter()
    return output
