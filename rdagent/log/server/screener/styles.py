"""Forward-only, public-principle screens. No historical substitution of current fundamentals."""

import json
import math
from pathlib import Path
from typing import Literal

import pandas as pd

from rdagent.log.server.team.plans import ResearchError

from . import desk, sources

Style = Literal["classic", "adaptive", "quality", "growth", "value_momentum"]
NAMES = {
    "classic": "经典等权",
    "adaptive": "动态组合",
    "quality": "质量稳健",
    "growth": "成长强势",
    "value_momentum": "价值动量",
}
SIGNALS = ("quality", "growth", "value_momentum")


def closing_pe(root: Path, code: str, day: str) -> float | None:
    """Use only the locally captured, positive PE from the requested close."""
    try:
        data = json.loads((root / "screener" / "valuations" / f"{code}.json").read_bytes())
    except (OSError, ValueError):
        return None
    pe = data.get(day) if isinstance(data, dict) else None
    return pe if type(pe) in (int, float) and math.isfinite(pe) and pe > 0 else None


def weights(style: Style, breadth: float | None) -> dict[str, int]:
    if style != "adaptive":
        return {key: 100 if key == style else 0 for key in SIGNALS}
    # Keep both quality and growth in the mix, even at extreme market breadth.
    growth = 10 + round(0.6 * (50 if breadth is None else breadth))
    return dict(quality=80 - growth, growth=growth, value_momentum=20)


def shortlist(
    root: Path, day: str, close: pd.DataFrame, active: pd.DataFrame, reports: dict, allowed: set[str], style: Style
) -> tuple[list[dict], dict]:
    """Compute cross-sectional ranks before intersecting with each account's budget."""
    rows = reports["rows"]
    current = active.iloc[-1]
    prices = close.tail(61)
    ret20 = prices.pct_change(20, fill_method=None).iloc[-1]
    ret60 = prices.pct_change(60, fill_method=None).iloc[-1]
    vol = prices.pct_change(fill_method=None).tail(20).std(skipna=False)
    frame = (
        pd.DataFrame.from_dict(rows, orient="index")
        .reindex(index=current.index, columns=["roe", "profit", "growth", "revenue"])
        .astype(float)
    )
    valid = current & (frame.profit > 0) & (frame.roe > 0) & vol.notna() & ret20.notna()
    frame = frame.loc[valid]
    if frame.empty:
        raise ResearchError("没有符合盈利要求且行情完整的股票。请先更新行情和财报。")
    frame["pe"] = pd.Series({code: closing_pe(root, code, day) for code in frame.index}, dtype=float)
    frame["ret20"] = ret20
    frame["ret60"] = ret60
    frame["stability"] = -vol
    rank = frame.rank(pct=True) * 100
    cheap = (-frame.pe).rank(pct=True) * 100
    quality = 0.7 * rank.roe + 0.3 * rank.stability
    growing = (frame.growth > 0) & (frame.revenue > 0)
    growth = (0.30 * rank.growth + 0.25 * rank.revenue + 0.45 * rank.ret60).where(growing)
    value = 0.5 * cheap + 0.5 * rank.ret60
    scores = pd.DataFrame(dict(quality=quality, growth=growth, value_momentum=value))
    market = desk.market(dict(close=close, active=active))["market"]
    mix = weights(style, market["breadth20"])
    eligible = scores.loc[scores.index.isin(allowed)]
    if style == "value_momentum" and not eligible.value_momentum.notna().any():
        raise ResearchError("预算内缺少当日正市盈率或60日行情。请更新数据或选择其他风格。")
    # An unavailable signal cannot add points. Never impute missing PE as cheap.
    score = eligible.fillna(0).dot(pd.Series(mix)) / 100 if style == "adaptive" else eligible[style].dropna()
    ranked = score.sort_index().sort_values(ascending=False, kind="stable")
    policy = dict(
        style=style,
        name=NAMES[style],
        weights=mix,
        breadth20=market["breadth20"],
        eligible=len(ranked),
        coverage={key: int(eligible[key].count()) for key in SIGNALS},
        version=1,
    )
    pool = []
    for code, total in ranked.head(30).items():
        info = rows[code]
        pool.append(
            dict(
                symbol=code,
                name=info["name"],
                report=info,
                score=sources.number(total),
                change=sources.number(ret20[code] * 100),
                vol=sources.number(vol[code] * 100),
                breakdown=dict(
                    quality=sources.number(rank.roe[code]),
                    momentum=sources.number(rank.ret20[code]),
                    low_vol=sources.number(rank.stability[code]),
                ),
                signals={key: sources.number(scores.at[code, key]) for key in SIGNALS},
                close_pe=sources.number(frame.pe[code]),
                ret60=sources.number(ret60[code] * 100),
            )
        )
    return pool, policy
