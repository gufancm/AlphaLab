"""Cross-sectional factor diagnostics on a common, explicitly supplied trading calendar."""

from io import BytesIO

import numpy as np
import pandas as pd

HORIZONS = (1, 5, 10, 20)
MIN_PAIRS = 6
MAX_CELLS = 1_000_000
MAX_DATES = 10000
MAX_INSTRUMENTS = 10000
COLUMNS = ("date", "instrument", "close", "factor")


def example_panel() -> pd.DataFrame:
    """A reproducible synthetic panel. No real securities or trading calendars."""
    rng = np.random.default_rng(71)
    dates = pd.bdate_range("2025-01-02", periods=200)
    instruments = [f"DEMO{i:02d}" for i in range(24)]
    shape = (len(dates), len(instruments))
    factor = rng.standard_normal(shape)
    returns = rng.normal(0, 0.014, shape)
    # A weak planted next-period effect makes the example useful as a sanity check.
    returns[2:] += 0.0015 * factor[:-2]
    close = 100 * np.exp(returns.cumsum(axis=0))
    index = pd.MultiIndex.from_product([dates, instruments], names=COLUMNS[:2])
    return pd.DataFrame({"close": close.ravel(), "factor": factor.ravel()}, index=index).reset_index()


def read_panel(content: bytes) -> pd.DataFrame:
    """Read UTF-8 CSV, preserving leading zeroes in security identifiers."""
    try:
        frame = pd.read_csv(BytesIO(content), dtype=str, keep_default_na=False, encoding="utf-8-sig")
    except (ValueError, UnicodeError) as exc:
        raise ValueError("无法解析 CSV。请使用 UTF-8 编码。") from exc
    if set(frame.columns) != set(COLUMNS) or frame.empty or not isinstance(frame.index, pd.RangeIndex):
        raise ValueError("请提供 date, instrument, close, factor 四列和至少一条记录。")
    frame["date"] = pd.to_datetime(frame.date, format="%Y-%m-%d", errors="coerce")
    frame["instrument"] = frame.instrument.str.strip()
    if frame.date.isna().any() or frame.instrument.eq("").any():
        raise ValueError("日期应为 YYYY-MM-DD。标的代码不能为空。")
    if frame.duplicated(["date", "instrument"]).any():
        raise ValueError("同一日期的同一标的存在重复记录。")
    for column in ("close", "factor"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    if not np.isfinite(frame[["close", "factor"]]).all().all() or (frame.close <= 0).any():
        raise ValueError("收盘价必须为正数。因子值必须为有限数字。")
    dates, instruments = frame.date.nunique(), frame.instrument.nunique()
    if dates > MAX_DATES or instruments > MAX_INSTRUMENTS:
        raise ValueError("日期和标的分别最多 10000 个。")
    if dates * instruments > MAX_CELLS:
        raise ValueError("日期数与标的数的乘积最多为 100 万。请缩小数据范围。")
    return frame


def daily_scores(factor: pd.DataFrame, returns: pd.DataFrame) -> pd.DataFrame:
    # Mask both sides before ranking. Suspensions must not shift another stock's horizon.
    valid = np.isfinite(returns) & factor.notna()
    counts = valid.sum(axis=1)
    left, right = factor.where(valid), returns.where(valid)
    eligible = (counts >= MIN_PAIRS) & (left.nunique(axis=1) > 1) & (right.nunique(axis=1) > 1)
    left, right = left.loc[eligible], right.loc[eligible]
    scores = pd.DataFrame(
        {
            "pairs": counts.loc[eligible],
            "ic": left.corrwith(right, axis=1),
            "rank_ic": left.rank(axis=1).corrwith(right.rank(axis=1), axis=1),
        }
    )
    return scores.replace([np.inf, -np.inf], np.nan).dropna()


def evaluate(frame: pd.DataFrame) -> dict[str, object]:
    """A signal observed on t is evaluated from the close of t+1 to t+1+h."""
    panel = frame.pivot(index="date", columns="instrument", values=["close", "factor"]).sort_index()
    close = panel["close"]
    entry = close.shift(-1)
    windows = []
    for horizon in HORIZONS:
        returns = close.shift(-(1 + horizon)).div(entry).sub(1)
        scores = daily_scores(panel["factor"], returns)
        windows.append(
            {
                "horizon": horizon,
                "days": len(scores),
                "pairs": int(scores.pairs.sum()),
                "ic": float(scores.ic.mean()) if not scores.empty else None,
                "rank_ic": float(scores.rank_ic.mean()) if not scores.empty else None,
                "positive": float((scores.rank_ic > 0).mean()) if not scores.empty else None,
                "series": [[str(day.date()), float(value)] for day, value in scores.rank_ic.items()],
            }
        )
    return {
        "start": str(close.index.min().date()),
        "end": str(close.index.max().date()),
        "instruments": len(close.columns),
        "days": len(close),
        "windows": windows,
    }
