"""Translate a request to a small auditable set of factors."""

import re
import unicodedata
from typing import Literal

from pydantic import Field, ValidationError, model_validator

from rdagent.log.server.team import models
from rdagent.log.server.team.plans import Contract, ResearchError

Factor = Literal["momentum", "low_vol", "reversal", "quality"]
LABELS = {"momentum": "动量", "low_vol": "低波动", "reversal": "反转", "quality": "基本面"}
PATTERNS = {
    "momentum": r"动量|强势|走强|强劲|涨幅|上涨|趋势|momentum",
    "low_vol": r"低波动?|波动(?:率)?(?:比较|较|更|偏|最)?[低小]|稳健|平稳|low volatility",
    "reversal": r"反转|超跌|跌幅|回调|reversal",
    "quality": r"基本面|盈利能力|绩优|高质量|quality",
}


class Query(Contract):
    question: str = Field(min_length=1, max_length=250)
    ai: bool = False


class Strategy(Contract):
    factors: list[Factor] = Field(min_length=1, max_length=3)
    window: int = Field(ge=5, le=120)
    count: int = Field(ge=1, le=30)

    @model_validator(mode="after")
    def coherent(self) -> "Strategy":
        if len(set(self.factors)) != len(self.factors) or {"momentum", "reversal"} <= set(self.factors):
            raise ValueError("conflicting factors")
        return self


def interpret(query: Query) -> Strategy:
    text = unicodedata.normalize("NFKC", query.question).strip().lower()
    if re.search(
        r"不要|不含|排除|剔除|不选|避开|高于|低于|大于|小于|超过|至少|至多|[<>%]|中证|上证|美股|港股|全市场|市盈|市值|行业|板块|成交|换手|分红|股息|估值|均线|资金流|新闻|公告|回撤|涨停|净利润|营收|roe|\d+月|\d+周|\d+年",
        text,
    ):
        raise ResearchError("仅支持沪深300的动量、低波动、反转和基本面排序。暂不支持其他股票池、阈值或行业过滤。")
    if query.ai:
        settings = models.config()
        if not settings or settings.get("model") in ("1", "", None):
            raise ResearchError("请先在设置中选择有效的聊天模型。也可以直接用本地规则筛选。")
        payload = models.client(settings)("screener", dict(question=query.question))
    else:
        factors = [key for key, value in PATTERNS.items() if re.search(value, text)]
        windows = set(re.findall(r"(\d+)\s*(?:个?交易)?[日天]", text))
        counts = set(re.findall(r"(\d+)\s*(?:只|支|家|名)|(?:前|top)\s*(\d+)", text))
        counts = {a or b for a, b in counts}
        rest = re.sub(r"沪深\s*300|csi\s*300|\d+\s*(?:个?交易)?[日天]|\d+\s*[只支家名]|(?:前|top)\s*\d+", "", text)
        for pattern in PATTERNS.values():
            rest = re.sub(pattern, "", rest)
        rest = re.sub(
            r"帮我|请|筛选|选出|找出|股票|公司|个股|近期|最近|过去|走势|表现|较好|良好|优秀|优先|靠前|较大|较高|最好|较强|排名|供我研究|筛出|在|里|值得关注|推荐|选择|挑选|候选|排序|[的中与和及选前近找大小高强好]|[\s,、。.?!+]+",
            "",
            rest,
        )
        if rest or not factors or len(windows) > 1 or len(counts) > 1:
            raise ResearchError("无法完整理解条件。试试“近20日强势、低波动的10只股票”。一次使用一个交易日窗口。")
        payload = dict(factors=factors, window=int(next(iter(windows), "20")), count=int(next(iter(counts), "10")))
    try:
        return Strategy.model_validate(payload)
    except ValidationError:
        raise ResearchError("请设定5到120个交易日、1到30只股票。强势与反转不能同时使用。") from None
