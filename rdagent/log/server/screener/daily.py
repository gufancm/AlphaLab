"""Append completed trading sessions without mutating historical close snapshots."""

import json
import math
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import suppress
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from rdagent.log.server.lab_market import CN_TZ, SOURCE, atomic_write, load_close, store_panel
from rdagent.log.server.lab_workflow import split_panel
from rdagent.log.server.team.plans import ResearchError

from . import prices

Bar = list[float]
Bars = dict[str, Bar]
LOCAL = threading.local()


def cutoff(clock: datetime) -> str:
    local = clock.astimezone(CN_TZ)
    return (local.date() - timedelta(days=int(local.time() < time(16, 0)))).isoformat()


def validate(rows: list, until: str) -> Bars:
    result = {}
    for row in rows:
        day = date.fromisoformat(row[0]).isoformat()
        if day > until:
            continue
        o, c, hi, lo, volume = map(float, row[1:6])
        if (result and day <= next(reversed(result))) or not all(map(math.isfinite, [o, c, hi, lo, volume])):
            raise ValueError("invalid daily data")
        if lo <= 0 or lo > min(o, c) or hi < max(o, c) or volume < 0:
            raise ValueError("invalid OHLC")
        result[day] = [o, c, lo, hi, volume]
    if not result:
        raise ValueError("missing daily data")
    return result


def download(symbol: str, until: str) -> Bars:
    code = symbol.lower()
    if not hasattr(LOCAL, "session"):
        LOCAL.session = requests.Session()
    for length in (110, 120):
        try:
            r = LOCAL.session.get(SOURCE, params=dict(param=f"{code},day,,,{length},qfq"), timeout=(4, 9))
            r.raise_for_status()
            payload = r.json()["data"][code]
            if "qfqday" in payload:
                return validate(payload["qfqday"], until)
            # Tencent sometimes returns only day for a qfq request without adjustment events.
            rows = payload["day"]
            if code != "sh000300" and any(len(row) > 6 for row in rows):
                raise ValueError("ambiguous corporate action")
            return validate(rows, until)
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError, AttributeError):
            continue
    raise ResearchError(f"{symbol} 日线未通过校验。")


def collect(symbols: list[str], until: str, progress: Callable[[str], None]) -> dict[str, Bars]:
    quotes = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        tasks = {pool.submit(download, k, until): k for k in symbols}
        for n, f in enumerate(as_completed(tasks), 1):
            with suppress(ResearchError):
                quotes[tasks[f]] = f.result()
            if n % 10 == 0:
                progress(f"核对日线 {n}/{len(symbols)}")
    return quotes


def bulk(symbols: list[str]) -> dict[str, tuple[str, float, Bar]]:
    result = {}
    for i in range(0, len(symbols), 40):
        chunk = symbols[i : i + 40]
        try:
            response = requests.get("https://qt.gtimg.cn/q=" + ",".join(chunk).lower(), timeout=(4, 8))
            response.raise_for_status()
        except requests.RequestException as exc:
            raise ResearchError("批量收盘源未响应。") from exc
        for line in response.content.decode("gb18030", errors="replace").splitlines():
            fields = line.split("~")
            code = fields[0][2:10].upper()
            try:
                if code not in chunk or fields[2] != code[2:] or fields[30][8:12] < "1500":
                    continue
                day = datetime.strptime(fields[30][:8], "%Y%m%d").date().isoformat()
                previous = float(fields[4])
                bar = validate([[day, fields[5], fields[3], fields[33], fields[34], fields[6]]], day)[day]
                if math.isfinite(previous) and previous > 0 and bar[-1] > 0:
                    result[code] = (day, previous, bar)
            except (IndexError, ValueError):
                continue
    return result


def latest_batch(root: Path, symbols: list[str], end: str, until: str) -> tuple[list[str], dict[str, Bars]] | None:
    """Use exchange reference closes only across a single session, never across a gap."""
    cache = root / "screener" / "bars" / f"{end}.json"
    if not cache.exists():
        return None
    latest = bulk(["SH000300"]).get("SH000300")
    if not latest:
        return None
    day = latest[0]
    if day <= end:
        return [], {}
    if day > until or pd.bdate_range(end, day).size != 2:
        return None
    history = json.loads(cache.read_bytes())
    result = {}
    quotes = bulk(symbols)
    prices.save(root, day, {code: bar[1] for code, (stamp, _, bar) in quotes.items() if stamp == day})
    for code, (stamp, previous, bar) in quotes.items():
        if stamp != day or code not in history or end not in history[code]:
            continue
        rows = history[code]
        # Preserve a continuous price basis across distributions with the ex-date reference.
        scale = rows[end][1] / previous
        rows[day] = [*(v * scale for v in bar[:4]), bar[4]]
        result[code] = {d: rows[d] for d in list(rows)[-110:]}
    return ([day], result) if len(result) >= 0.98 * len(symbols) else None


def extend(root: Path, snap: dict, clock: datetime, progress: Callable[[str], None]) -> dict:
    until = cutoff(clock)
    end = snap["end"]
    if until <= end:
        return snap
    close, active = split_panel(load_close(root, snap["id"]))
    symbols = active.columns[active.iloc[-1]].tolist()
    try:
        batch = latest_batch(root, symbols, end, until)
    except ResearchError:
        batch = None
    if batch is None:
        calendar = download("SH000300", until)
        days = [d for d in calendar if d > end]
        if not days:
            return snap
        if end not in calendar:
            raise ResearchError("行情相隔过久。请先在左侧同步 Qlib 全量数据。")
        quotes = collect(symbols, until, progress)
    else:
        days, quotes = batch
        if not days:
            return snap
    index = pd.to_datetime(days)
    extra = pd.DataFrame(np.nan, index=index, columns=close.columns)
    valid = {}
    for k, series in quotes.items():
        observed = close[k].dropna()
        if observed.empty:
            continue
        anchor = str(observed.index[-1].date())
        if anchor not in series:
            continue
        ratio = float(observed.iloc[-1]) / series[anchor][1]
        last = float(observed.iloc[-1])
        for day in days:
            if day not in series:
                continue
            price = series[day][1] * ratio
            if not 0.69 <= price / last <= 1.31:
                break
            extra.loc[day, k] = price
            last = price
            valid[k] = series
    counts = extra.notna().sum(axis=1)
    if counts.min() < 0.98 * len(symbols):
        raise ResearchError(f"日线最低覆盖 {counts.min()}/{len(symbols)}。未达到98%。保留原快照。")
    # Only completed bars are published. All past values retain their original basis.
    bars = root / "screener" / "bars" / f"{days[-1]}.json"
    atomic_write(bars, json.dumps(valid, allow_nan=False, separators=(",", ":")).encode())
    membership = snap.get("membership", end)
    extra_active = pd.DataFrame([active.iloc[-1].to_numpy()] * len(days), index=index, columns=active.columns)
    return store_panel(
        root,
        pd.concat([close, extra]).tail(500),
        clock,
        "csi300",
        SOURCE,
        pd.concat([active, extra_active]).tail(500),
        membership=membership,
    )


def overlay(root: Path, symbol: str, series: pd.Series) -> list[list[float]]:
    if series.empty:
        return []
    end = series.index[-1].date()
    path = root / "screener" / "bars" / f"{end}.json"
    if not path.is_file():
        return []
    rows = json.loads(path.read_bytes()).get(symbol, {})
    result = []
    for stamp, price in series.items():
        bar = rows.get(str(stamp.date()))
        if not bar:
            return []
        # Preserve each original close exactly. Intraday ratios all use the same daily adjustment.
        ratio = price / bar[1] * 100 / series.iloc[0]
        result.append([*(round(v * ratio, 3) for v in bar[:4]), bar[4]])
    return result
