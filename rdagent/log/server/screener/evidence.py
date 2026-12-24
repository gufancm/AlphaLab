"""Dated public inputs for the forward-only portfolio desk."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests

from rdagent.log.server.lab_market import CN_TZ, atomic_write
from rdagent.log.server.team.plans import ResearchError

from . import daily, headlines, sources


def accounts(codes: list[str], period: str, end: str) -> dict:
    """Only financial statements published by the daily cutoff."""
    result = {code: {} for code in codes}
    symbols = ",".join('"' + code[2:] + '"' for code in codes)
    for table, col, field in [
        ("BALANCE", "DEBT_ASSET_RATIO", "debt_pct"),
        ("CASHFLOW", "NETCASH_OPERATE", "operating_cash"),
    ]:
        try:
            response = sources.get(
                sources.REPORTS,
                dict(
                    reportName="RPT_DMSK_FN_" + table,
                    columns=f"SECURITY_CODE,REPORT_DATE,{col},NOTICE_DATE",
                    filter=f"(REPORT_DATE='{period}')(SECURITY_CODE in ({symbols}))",
                    pageSize=100,
                    source="WEB",
                    client="WEB",
                ),
            )
            for row in response["result"]["data"]:
                for code in codes:
                    if (
                        code[2:] == row["SECURITY_CODE"]
                        and row["REPORT_DATE"][:10] == period
                        and period <= row["NOTICE_DATE"][:10] <= end
                    ):
                        result[code][field] = sources.number(row.get(col))
        except (ResearchError, KeyError, TypeError, AttributeError):
            continue
    return result


def ratios(root: Path, codes: list[str], end: str) -> dict:
    """Build a local last-250-observation history. Never invent a percentile at cold start."""
    result = {code: {} for code in codes}
    at = datetime.now(CN_TZ)
    try:
        r = requests.get("https://qt.gtimg.cn/q=" + ",".join(codes).lower(), timeout=(3, 6))
        r.raise_for_status()
    except requests.RequestException:
        return result
    for line in r.content.decode("gb18030", errors="replace").splitlines():
        f = line.split("~")
        code = f[0][2:10].upper()
        try:
            if code not in result or f[2] != code[2:]:
                continue
            stamp = datetime.strptime(f[30], "%Y%m%d%H%M%S").replace(tzinfo=CN_TZ)
            day = stamp.date().isoformat()
            if not end <= day <= at.date().isoformat() or stamp > at:
                continue
            pe, pb = sources.number(float(f[39])), sources.number(float(f[46]))
            info = dict(pe=pe, pb=pb, valuation_day=day)
            path = root / "screener" / "valuations" / (code + ".json")
            history = json.loads(path.read_bytes()) if path.exists() else {}
            if not isinstance(history, dict):
                history = {}
            past = [v for d, v in history.items() if d < day and isinstance(v, (float, int)) and v > 0]
            if pe and pe > 0:
                if len(past) >= 20:
                    info["pe_percentile"] = round(sum(x <= pe for x in past) * 100 / len(past), 1)
                if stamp.hour >= 15:
                    history[day] = pe
                    atomic_write(path, json.dumps(dict(sorted(history.items())[-250:])).encode())
            result[code] = info
        except (IndexError, ValueError, OSError, TypeError):
            continue
    return result


def events(root: Path, code: str, end: str) -> dict:
    """Numbers only go to inference. The original links stay in the local ledger."""
    out = {}
    path = root / "screener" / "events" / end / (code + ".json")
    try:
        if path.exists() and 0 <= datetime.now(CN_TZ).timestamp() - path.stat().st_mtime < 1800:
            return json.loads(path.read_bytes())
    except (OSError, ValueError):
        pass
    links = []
    try:
        notices = sources.news(root, code, end, True) or []
        out["notice_flags"] = sum(row["tag"] == "需核实" for row in notices)
        out["notice_positive"] = sum(row["tag"] == "积极线索" for row in notices)
        links.extend(sorted(notices, key=lambda r: r["tag"] == "中性")[:2])
    except (ResearchError, ValueError, KeyError, TypeError, OSError, AttributeError):
        pass
    try:
        articles = headlines.fetch(code, end)
        out["negative_news"] = sum(row["tag"] == "偏消极" for row in articles)
        out["positive_news"] = sum(row["tag"] == "偏积极" for row in articles)
        links.extend(articles[:2])
    except (ResearchError, ValueError, KeyError, TypeError, AttributeError):
        pass
    out["links"] = links
    if "notice_flags" in out and "negative_news" in out:
        atomic_write(path, json.dumps(out).encode())
    return out


def coverage(root: Path, codes: list[str], end: str) -> dict:
    with ThreadPoolExecutor(max_workers=5) as pool:
        rows = pool.map(lambda code: events(root, code, end), codes)
        return dict(zip(codes, rows, strict=True))


def index_history(root: Path) -> dict:
    try:
        series = json.loads((root / "screener" / "index.json").read_bytes())
        return series if isinstance(series, dict) else {}
    except (OSError, ValueError):
        return {}


def capture(root: Path, codes: list[str], end: str) -> None:
    """Observe daily fundamentals and the price index without altering return snapshots."""
    history = index_history(root)
    if end not in history:
        bars = daily.download("SH000300", end)
        history.update({day: bar[1] for day, bar in bars.items() if day <= end})
        atomic_write(root / "screener" / "index.json", json.dumps(history).encode())
    for i in range(0, len(codes), 40):
        ratios(root, codes[i : i + 40], end)
