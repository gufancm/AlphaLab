"""Build the research snapshot in a separate process, away from the Flask server."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import qlib
from qlib.data import D

from rdagent.log.server.lab_market import store_panel


def membership(spans: pd.DataFrame, dates: pd.DatetimeIndex, instruments: list[str]) -> pd.DataFrame:
    """Membership at the signal date, including disjoint spells and both endpoints."""
    mask = pd.DataFrame(False, index=dates, columns=instruments)
    for ticker, first, last in spans.itertuples(index=False, name=None):
        mask.loc[first:last, ticker] = True
    return mask


def build(provider: Path, root: Path) -> dict:
    dates = pd.DatetimeIndex(pd.read_csv(provider / "calendars/day.txt", header=None, parse_dates=[0])[0].tail(500))
    if len(dates) != 500 or dates.has_duplicates or not dates.is_monotonic_increasing:
        raise ValueError("Expected a sorted trading calendar with at least 500 dates")
    spans = pd.read_csv(
        provider / "instruments/csi300.txt",
        sep="\t",
        header=None,
        names=["ticker", "first", "last"],
        parse_dates=["first", "last"],
    )
    spans = spans.loc[(spans["last"] >= dates[0]) & (spans["first"] <= dates[-1])]
    codes = sorted(spans.ticker.unique())
    active = membership(spans, dates, codes)
    if not active.sum(axis=1).between(270, 330).all():
        raise ValueError("Incomplete CSI 300 membership history")
    qlib.init(provider_uri=str(provider.resolve()), region="cn", kernels=1, expression_cache=None, dataset_cache=None)
    # Fetch price histories outside index membership so entry and exit prices can be evaluated after removal.
    frame = D.features(codes, ["$close"], start_time=dates[0], end_time=dates[-1], freq="day")
    close = frame.iloc[:, 0].unstack("instrument").reindex(index=dates, columns=codes)
    close = close.where(np.isfinite(close) & (close > 0))
    if ((close.notna() & active).sum(axis=1) < 250).any():
        raise ValueError("Insufficient daily price coverage")
    origin = provider / "studio-data-source.json"
    metadata = json.loads(origin.read_bytes()) if origin.exists() else {}
    return store_panel(root, close, datetime.now(UTC), "csi300", metadata.get("source", "Qlib local"), active)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", type=Path)
    parser.add_argument("--root", type=Path)
    args = parser.parse_args()
    target = Path(__file__).resolve().parents[3] / "git_ignore_folder" / "alphalab"
    result = build(args.provider, args.root or target)
    print({key: value for key, value in result.items() if key != "tickers"})
