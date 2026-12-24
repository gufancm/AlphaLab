"""Immutable, content-addressed daily close snapshots for the local research workflow."""

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import numpy as np
import pandas as pd
import requests

TICKERS = (
    "sh600519",
    "sh601318",
    "sh600036",
    "sh600900",
    "sh601088",
    "sh600030",
    "sh600276",
    "sh600887",
    "sz000333",
    "sz000651",
    "sz300750",
    "sz002594",
    "sz000858",
    "sz002415",
    "sz000725",
    "sz002475",
)
SOURCE = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
CN_TZ = timezone(timedelta(hours=8))
MIN_SESSIONS = 240


def atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(f".{uuid4().hex}.tmp")
    try:
        temp.write_bytes(payload)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def parse_prices(content: bytes, ticker: str, today: str) -> pd.Series:
    """Only accept forward-adjusted bars. Exclude the current session to avoid intraday quotes."""
    try:
        body = json.loads(content)
        if body["code"] != 0:
            raise ValueError
        rows = body["data"][ticker]["qfqday"]
        index = pd.to_datetime([row[0] for row in rows], format="%Y-%m-%d")
        series = pd.Series([float(row[2]) for row in rows], index=index, name=ticker)
    except (IndexError, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{ticker} 前复权行情格式异常") from exc
    if not index.is_unique or index.hasnans or not index.is_monotonic_increasing:
        raise ValueError(f"{ticker} 日期重复或顺序异常")
    series = series.loc[series.index < pd.Timestamp(today)]
    if len(series) < MIN_SESSIONS or not np.isfinite(series).all() or (series <= 0).any():
        raise ValueError(f"{ticker} 历史不足或收盘价异常")
    return series


def _fetch(ticker: str) -> bytes:
    response = requests.get(f"{SOURCE}?param={ticker},day,,,500,qfq", timeout=(5, 12))
    response.raise_for_status()
    return response.content


def save_snapshot(root: Path, quotes: list[bytes], now: datetime) -> dict:
    """Commit the current pointer only after every expected ticker passes validation."""
    today = now.astimezone(CN_TZ).date().isoformat()
    prices = [parse_prices(data, ticker, today) for ticker, data in zip(TICKERS, quotes, strict=True)]
    if len({series.index[-1] for series in prices}) != 1:
        raise ValueError("各标的最新日期不一致。已保留原快照。")
    close = pd.concat(prices, axis=1).sort_index().tail(500)
    return store_panel(root, close, now, "sample16", SOURCE)


def store_panel(
    root: Path,
    close: pd.DataFrame,
    now: datetime,
    universe: str,
    source: str,
    active: pd.DataFrame | None = None,
    *,
    membership: str | None = None,
) -> dict:
    panel = close if active is None else close.join(active.astype("int8").add_prefix("member_"))
    payload = panel.to_csv(index_label="date", lineterminator="\n").encode()
    digest = hashlib.sha256(payload).hexdigest()
    info = {
        "id": digest,
        "downloaded": now.astimezone(UTC).isoformat(timespec="seconds"),
        "start": str(close.index[0].date()),
        "end": str(close.index[-1].date()),
        "sessions": len(close),
        "tickers": list(close.columns),
        "source": source,
        "universe": universe,
        "missing": int((close.isna() if active is None else close.isna() & active).sum().sum()),
        "latest_count": len(close.columns) if active is None else int(active.iloc[-1].sum()),
    }
    if membership:
        info["membership"] = membership
    atomic_write(root / "prices" / f"{digest}.csv", payload)
    atomic_write(root / f"{universe}.json", json.dumps(info).encode())
    return info


def refresh(root: Path) -> dict:
    with ThreadPoolExecutor(max_workers=3) as pool:
        quotes = list(pool.map(_fetch, TICKERS))
    return save_snapshot(root, quotes, datetime.now(UTC))


def load_close(root: Path, digest: str) -> pd.DataFrame:
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("无效的快照编号")
    raw = (root / "prices" / f"{digest}.csv").read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("行情快照校验失败。请重新获取。")
    return pd.read_csv(BytesIO(raw), index_col="date", parse_dates=True)
