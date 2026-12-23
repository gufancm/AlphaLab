"""Generate pandas functions. Interpret only exact matches to approved syntax trees."""

import ast
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .plans import Idea, ResearchError

TEMPLATES = {
    "up_days": "close.diff().gt(0).astype(float).where(close.diff().notna()).rolling({n}).mean()",
    "skew": "close.pct_change(fill_method=None).rolling({n}).skew()",
    "momentum": "close.pct_change({n}, fill_method=None)",
    "reversal": "-close.pct_change({n}, fill_method=None)",
    "low_vol": "-close.pct_change(fill_method=None).rolling({n}).std()",
    "mean_gap": "close / close.rolling({n}).mean() - 1",
    "drawdown": "close / close.rolling({n}).max() - 1",
}


def expression(idea: Idea) -> str:
    return TEMPLATES[idea.factor].format(n=idea.lookback)


def validate_expression(source: str, idea: Idea) -> str:
    """Fail closed. No evaluation, dynamic dispatch, imports or paths from model text."""
    if len(source) > 180 or not source.isascii() or "#" in source or "\n" in source:
        raise ResearchError("只接受单行白名单表达式。")
    try:
        node = ast.parse(source.strip(), mode="eval")
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise ResearchError("表达式语法不正确。") from exc
    expected = ast.parse(expression(idea), mode="eval")
    if ast.dump(node) != ast.dump(expected):
        raise ResearchError(f"{idea.label} 的运算、参数或时间方向不符合计划。")
    return ast.unparse(node)


def render_module(expressions: list[str]) -> str:
    """Emit a standalone, downloadable module only from canonical expressions."""
    header = (
        '"""Signals on daily closes. Rows are ascending sessions and columns are tickers."""\n\nimport pandas as pd\n'
    )
    functions = [
        f"\n\ndef factor_{i}(close: pd.DataFrame) -> pd.DataFrame:\n    return {expr}\n"
        for i, expr in enumerate(expressions, start=1)
    ]
    return header + "".join(functions)


def interpret(source: str, idea: Idea, close: pd.DataFrame) -> pd.DataFrame:
    """Dispatch by verified plan, never run model text as Python."""
    validate_expression(source, idea)
    n = idea.lookback
    match idea.factor:
        case "momentum":
            return close.pct_change(n, fill_method=None)
        case "reversal":
            return -close.pct_change(n, fill_method=None)
        case "up_days":
            diff = close.diff()
            return diff.gt(0).astype(float).where(diff.notna()).rolling(n).mean()
        case "skew":
            if n < 3:
                raise ResearchError("偏度需要至少 3 个交易日。")
            return close.pct_change(fill_method=None).rolling(n).skew()
        case "low_vol":
            return -close.pct_change(fill_method=None).rolling(n).std()
        case "mean_gap":
            return close / close.rolling(n).mean() - 1
        case "drawdown":
            return close / close.rolling(n).max() - 1
        case _:
            raise ResearchError("未知因子。")


@dataclass(frozen=True)
class CheckedSignal:
    signal: pd.DataFrame
    checks: dict[str, bool]


def verify_signal(source: str, idea: Idea, close: pd.DataFrame) -> CheckedSignal:
    signal = interpret(source, idea, close)
    cuts = [len(close) * k // 10 for k in (4, 7, 9)]
    history_ok = all(signal.iloc[:cut].equals(interpret(source, idea, close.iloc[:cut])) for cut in cuts)
    return CheckedSignal(
        signal,
        {
            "prefix": history_ok,
            "aligned": close.index.is_unique
            and close.index.is_monotonic_increasing
            and close.index.equals(signal.index)
            and signal.columns.equals(close.columns),
            "finite": not bool(np.isinf(signal.to_numpy()).any()),
            "warmup": bool(
                signal.iloc[: idea.lookback - int(idea.factor in ("mean_gap", "drawdown"))].isna().all().all()
            ),
        },
    )
