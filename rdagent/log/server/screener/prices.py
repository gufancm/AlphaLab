"""Unadjusted CNY closes for hard price limits. Never derive these from chart or return series."""

import json
import math
from datetime import date
from pathlib import Path

from rdagent.log.server.lab_market import atomic_write


def file(root: Path, day: str) -> Path:
    return root / "screener" / "cash" / f"{date.fromisoformat(day)}.json"


def load(root: Path, day: str) -> dict[str, int]:
    try:
        data = json.loads(file(root, day).read_bytes())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("day") != day or not isinstance(data.get("fen"), dict):
        return {}
    return {k: v for k, v in data["fen"].items() if type(v) is int and v > 0}


def save(root: Path, day: str, quotes: dict[str, float]) -> dict[str, int]:
    values = load(root, day)
    for code, price in quotes.items():
        if not math.isfinite(price) or price <= 0:
            continue
        cents = round(price * 100)
        if cents > 0 and abs(cents - price * 100) < 1e-6:
            values[code] = cents
    if values:
        atomic_write(file(root, day), json.dumps(dict(day=day, fen=values, source="qt.gtimg.cn")).encode())
    return values
