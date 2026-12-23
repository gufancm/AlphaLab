"""Structured research contracts and an explicit, limited offline language parser."""

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Factor = Literal["momentum", "reversal", "low_vol", "mean_gap", "drawdown", "up_days", "skew"]
LABELS = {
    "up_days": "上涨占比",
    "skew": "收益偏度",
    "momentum": "动量",
    "reversal": "反转",
    "low_vol": "低波动",
    "mean_gap": "均线偏离",
    "drawdown": "高点回撤",
}
WORDS = {
    "up_days": r"上涨占比|上涨天数|up[ _-]?days",
    "skew": r"(?:收益)?偏度|skew",
    "momentum": r"动量|涨跌幅|涨幅|momentum",
    "reversal": r"反转|反向收益|reversal",
    "low_vol": r"低波动(?:率)?|低波|low[ _-]?vol(?:atility)?",
    "mean_gap": r"均线(?:偏离|乖离)|乖离率|mean[ _-]?gap",
    "drawdown": r"(?:高点|近期)?回撤|drawdown",
}


class ResearchError(ValueError):
    """Safe, actionable input or model failure suitable for a local UI."""


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Request(Contract):
    question: str = Field(min_length=2, max_length=500)
    mode: Literal["rules", "model"]
    snapshot: str = Field(pattern=r"^[a-f0-9]{64}$")
    universe: Literal["csi300", "sample16"]


class Idea(Contract):
    factor: Factor
    lookback: int = Field(ge=2, le=120)

    @model_validator(mode="after")
    def minimum_observations(self) -> "Idea":
        if self.factor == "skew" and self.lookback < 3:
            raise ValueError("偏度需要至少三个交易日。")
        return self

    @property
    def label(self) -> str:
        return f"{self.lookback} 日{LABELS[self.factor]}"


class Plan(Contract):
    ideas: list[Idea] = Field(min_length=1, max_length=3)
    horizon: int = Field(ge=1, le=30)

    @model_validator(mode="after")
    def unique(self) -> "Plan":
        if len(set(self.ideas)) != len(self.ideas):
            raise ValueError("重复的因子和窗口。")
        return self


class Draft(Contract):
    expressions: list[str] = Field(min_length=1, max_length=3)


class Review(Contract):
    action: Literal["accept", "revise", "clarify"]
    note: str = Field(min_length=1, max_length=240)


def normalize(question: str, universe: str) -> str:
    text = unicodedata.normalize("NFKC", question).lower().strip()
    text = re.sub(r"(?<=\d)-(?=days?\b)", " ", text)
    if not text or re.search(
        r"成交|换手|放量|缩量|财报|市值|新闻|市盈|资金流|行业中性|做空|买入|下单|美股|中证|volume|sharpe", text
    ):
        raise ResearchError("目前只研究收盘价因子和未来收益的相关性。请去掉其他数据或交易要求。")
    if (universe != "csi300" and re.search(r"沪深\s*300|csi\s*300", text)) or (
        universe != "sample16" and re.search(r"16\s*(股|只)", text)
    ):
        raise ResearchError("问题与所选股票池不一致。请调整股票池或研究问题。")
    if re.search(r"[-负]\s*\d+\s*(?:个?交易)?[日天]|\d+\.\d+\s*[日天]|最大回撤|超额收益|胜率", text):
        raise ResearchError("请用正整数指定交易日。此处评价未来收益的横截面相关性。")
    return text


def parse_offline(text: str) -> Plan:
    """Read explicit lookbacks and one common holding period. Do not invent missing parameters."""
    if re.search(r"不要|排除|剔除|加权|组合|个股|过去一年|近一年|不含|20\d\d年|周线|分钟|月线", text):
        raise ResearchError("离线模式无法处理该限制。请分别说明需要比较的因子和交易日窗口。")
    periods = list(
        re.finditer(
            r"(未来|接下来|随后|持有期?|评价期?|预测期?|后续|后|next|forward)?\s*(\d+)\s*(?:个?交易)?(?:日|天|days?|d\b)",
            text,
        )
    )
    targets = [p for p in periods if p[1]]
    if not targets and len(periods) > 1 and re.match(r"\s*(?:收益|回报|表现|return)", text[periods[-1].end() :]):
        targets = periods[-1:]
    if targets and re.match(r"\s*(?:和|、|或|及|与|,|/)\s*\d+\s*(?:个?交易)?[日天]", text[targets[0].end() :]):
        raise ResearchError("一次研究只支持一个未来评价周期。")
    if len(targets) != 1:
        raise ResearchError("请明确一个评价周期。例如“比较20日动量和10日反转对未来5日收益的预测能力”。")
    windows = [p for p in periods if p not in targets]
    matches = sorted((m.start(), kind) for kind, regex in WORDS.items() for m in re.finditer(regex, text))
    if not matches or not windows:
        raise ResearchError("请明确因子和回看窗口。例如“20日动量对未来5日收益的影响”。")
    if len(matches) == 1:
        specs = [(matches[0][1], int(p[2])) for p in windows]
    elif len(windows) == 1:
        specs = [(kind, int(windows[0][2])) for _, kind in matches]
    elif len(windows) == len(matches):
        specs = [(kind, int(p[2])) for (_, kind), p in zip(matches, windows, strict=True)]
    else:
        raise ResearchError("窗口和因子无法对应。请为每个因子单独写出回看期。")
    try:
        return Plan(ideas=[Idea(factor=k, lookback=n) for k, n in specs], horizon=int(targets[0][2]))
    except ValueError as exc:
        raise ResearchError("最多比较 3 个不重复的因子。回看 2-120 日。评价 1-30 日。") from exc
