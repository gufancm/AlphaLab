"""Explicit public data refresh, independent of provider keys and model calls."""

import json
import math
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from rdagent.log.server.lab_market import CN_TZ, atomic_write
from rdagent.log.server.team.plans import ResearchError

from .daily import overlay

REPORTS = "https://datacenter-web.eastmoney.com/api/data/v1/get"
ANNOUNCEMENTS = "https://np-anotice-stock.eastmoney.com/api/security/ann"
COLUMNS = (
    "SECURITY_CODE,SECURITY_NAME_ABBR,PUBLISHNAME,REPORTDATE,NOTICE_DATE,WEIGHTAVG_ROE,SJLTZ,YSTZ,PARENT_NETPROFIT"
)


def get(url: str, params: dict) -> dict:
    try:
        response = requests.get(url, params=params, timeout=(4, 10))
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict):
            return data
    except (requests.RequestException, ValueError):
        pass
    raise ResearchError("公开数据源暂不可用。请稍后重试。")


def number(value: object) -> float | None:
    if isinstance(value, (int, float)) and math.isfinite(value):
        return round(value, 2)
    return None


def quarter(asof: date) -> str:
    # Common reporting period after the ordinary disclosure window. Still check each announcement.
    if asof.month >= 11:
        return f"{asof.year}-09-30"
    if asof.month >= 9:
        return f"{asof.year}-06-30"
    if asof.month >= 5:
        return f"{asof.year}-03-31"
    return f"{asof.year - 1}-09-30"


def report_path(root: Path, end: str) -> Path:
    return root / "screener" / f"{quarter(date.fromisoformat(end))}.json"


def refresh_reports(root: Path, end: str, symbols: list[str]) -> dict:
    period = quarter(date.fromisoformat(end))
    keep = {symbol[2:]: symbol for symbol in symbols}
    rows = {}
    for page in range(1, 31):
        result = get(
            REPORTS,
            dict(
                reportName="RPT_LICO_FN_CPD",
                columns=COLUMNS,
                filter=f"(REPORTDATE='{period}')",
                sortColumns="SECURITY_CODE",
                sortTypes=1,
                pageNumber=page,
                pageSize=500,
                source="WEB",
                client="WEB",
            ),
        ).get("result")
        if not isinstance(result, dict) or not result.get("data") or not isinstance(result.get("pages"), int):
            raise ResearchError("财报数据不完整。保留上次缓存。")
        for item in result["data"]:
            symbol = keep.get(item.get("SECURITY_CODE"))
            notice = str(item.get("NOTICE_DATE"))[:10]
            if not symbol or str(item.get("REPORTDATE"))[:10] != period or not period <= notice <= end:
                continue
            rows[symbol] = dict(
                name=item.get("SECURITY_NAME_ABBR") or symbol,
                industry=item.get("PUBLISHNAME") or "",
                notice=notice,
                roe=number(item.get("WEIGHTAVG_ROE")),
                growth=number(item.get("SJLTZ")),
                revenue=number(item.get("YSTZ")),
                profit=number(item.get("PARENT_NETPROFIT")),
            )
        if page == result["pages"]:
            break
    else:
        raise ResearchError("财报页数异常。保留上次缓存。")
    if len(rows) < len(symbols) * 0.8:
        raise ResearchError("财报覆盖不足 80%。保留上次缓存。")
    data = dict(period=period, fetched=datetime.now(CN_TZ).isoformat(timespec="seconds"), rows=rows)
    atomic_write(report_path(root, end), json.dumps(data, allow_nan=False).encode())
    return data


def reports(root: Path, end: str) -> dict:
    path = report_path(root, end)
    if not path.exists():
        return dict(period=path.stem, fetched=None, rows={})
    data = json.loads(path.read_bytes())
    data["rows"] = {k: v for k, v in data["rows"].items() if v["notice"] <= end}
    return data


def news(root: Path, symbol: str, end: str, refresh: bool = False) -> list[dict] | None:
    path = root / "screener" / end / f"{symbol}.json"
    if not refresh:
        return json.loads(path.read_bytes()) if path.exists() else None
    start = (date.fromisoformat(end) - timedelta(days=59)).isoformat()
    code = symbol[2:]
    data = get(
        ANNOUNCEMENTS,
        dict(sr=-1, page_size=10, page_index=1, ann_type="A", stock_list=code, begin_time=start, end_time=end),
    ).get("data")
    if not isinstance(data, dict) or not isinstance(data.get("list"), list):
        raise ResearchError("公告接口返回异常。")
    result = []
    for row in data["list"]:
        day = str(row.get("notice_date"))[:10]
        uid = str(row.get("art_code"))
        title = str(row.get("title") or "")[:180]
        if not title or not start <= day <= end or not re.fullmatch("AN[0-9]+", uid):
            continue
        if not any(c.get("stock_code") == code for c in row.get("codes", [])):
            continue
        tag = (
            "需核实"
            if re.search("减持|诉讼|处罚|预亏|立案|风险|质押|问询|亏损", title)
            else ("积极线索" if re.search("增持|回购|预增|中标", title) else "中性")
        )
        result.append(
            dict(day=day, title=title, tag=tag, url=f"https://data.eastmoney.com/notices/detail/{code}/{uid}.html")
        )
    atomic_write(path, json.dumps(result).encode())
    return result


def candles(root: Path, symbol: str, close: pd.Series) -> dict:
    """Normalize OHLC to the first close. Fall back to snapshot closes on any provider mismatch."""
    series = close.tail(90).dropna()
    if series.empty:
        return dict(days=[], bars=[], line=[])
    days = series.index.strftime("%Y-%m-%d").tolist()
    scale = 100 / series.iloc[0]
    result = dict(days=days, line=(series * scale).round(3).tolist(), bars=[])
    result["bars"] = overlay(root, symbol, series)
    if result["bars"]:
        return result
    provider = root.parent / "market/qlib_bin"
    try:
        calendar = (provider / "calendars/day.txt").read_text().splitlines()
        offsets = {day: i for i, day in enumerate(calendar)}
        columns = []
        for field in ("open", "close", "low", "high", "volume"):
            values = np.fromfile(provider / "features" / symbol.lower() / f"{field}.day.bin", dtype="<f4")
            index = np.array([offsets[day] for day in days]) - int(values[0]) + 1
            if index.min() < 1:
                return result
            columns.append(values[index].astype(float))
        o, c, lo, hi, vol = columns
        if not np.allclose(c, series, rtol=1e-5) or not np.isfinite(columns).all():
            return result
        if (lo <= 0).any() or (lo > np.minimum(o, c)).any() or (hi < np.maximum(o, c)).any() or (vol < 0).any():
            return result
        result["bars"] = np.column_stack((o * scale, c * scale, lo * scale, hi * scale, vol)).round(3).tolist()
    except (OSError, ValueError, IndexError, KeyError, OverflowError):
        return result
    return result
