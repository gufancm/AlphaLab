"""Offline V2 study contract, time alignment, membership and replay tests."""

import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from flask import Flask

from rdagent.log.server import lab_workflow as flow
from rdagent.log.server.lab_api import lab
from rdagent.log.server.lab_market import TICKERS, parse_prices, save_snapshot, store_panel
from rdagent.log.server.lab_qlib import membership


@pytest.fixture
def close() -> pd.DataFrame:
    rng = np.random.default_rng(15)
    prices = 100 * np.exp(rng.normal(0, 0.02, (300, 10)).cumsum(axis=0))
    return pd.DataFrame(prices, index=pd.bdate_range("2024-01-01", periods=300), columns=list("ABCDEFGHIJ"))


@pytest.mark.parametrize("factor", ["momentum", "reversal", "low_vol"])
def test_holdout_and_prefix(close: pd.DataFrame, factor: str) -> None:
    plan = flow.Plan(factor=factor, lookback=10, horizon=5)
    first = flow.run_study(plan, close)
    assert all(first["checks"].values())
    assert first["train"]["days"] == 210 - 10 - 6
    assert first["test"]["days"] == 90 - 6
    assert first["train"]["series"][-1][0] == str(close.index[203].date())
    close.iloc[210:] = close.iloc[210:] * 1.2
    assert flow.run_study(plan, close)["train"] == first["train"]


def test_injected_future_signal_is_blocked(close: pd.DataFrame, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(flow, "make_signal", lambda panel, _: panel.shift(-1))
    report = flow.run_study(flow.Plan(factor="momentum", lookback=20, horizon=5), close)
    assert report["verdict"] == "blocked"
    assert not report["checks"]["prefix"]
    assert "test" not in report
    assert [step["name"] for step in report["trace"]] == ["plan_run", "compute", "review", "report"]


def test_date_specific_membership(close: pd.DataFrame) -> None:
    dates = close.index
    spans = pd.DataFrame([["A", dates[0], dates[3]], ["A", dates[7], dates[9]]])
    mask = membership(spans, dates, ["A"])
    assert mask.A.sum() == 7 and not mask.A.iloc[5]
    plan = flow.Plan(factor="reversal", lookback=5, horizon=1)
    active = pd.DataFrame(1, index=dates, columns=close.columns)
    active.iloc[6, 0] = 0
    panel = close.join(active.add_prefix("member_"))
    assert flow.run_study(plan, panel)["train"]["pairs"] == (210 - 5 - 2) * 10 - 1


def test_api_replay_is_bound_to_original_data(tmp_path: Path, close: pd.DataFrame) -> None:
    app = Flask("lab")
    app.config["ALPHALAB_ROOT"] = tmp_path
    app.register_blueprint(lab)
    client = app.test_client()
    endpoint = "/studio/lab/runs"
    assert client.get("/studio/lab").get_json()["snapshots"] == []
    seed = store_panel(tmp_path, close, datetime.now(UTC), "sample16", "fixture")
    body = dict(universe="sample16", snapshot=seed["id"], factor="momentum", lookback=20, horizon=5)
    assert client.post(endpoint, json={**body, "horizon": -1}).status_code == 400
    assert client.post(endpoint, json={**body, "code": "invalid"}).status_code == 400
    first = client.post(endpoint, json=body).get_json()
    assert client.get(endpoint + "/" + first["id"]).get_json() == first
    store_panel(tmp_path, close + 5, datetime.now(UTC), "sample16", "fixture")
    assert client.post(endpoint, json=body).status_code == 409
    replay = client.post(endpoint, json={"replay": first["id"]}).get_json()
    assert replay["test"] == first["test"] and replay["id"] != first["id"]
    assert len(client.get("/studio/lab").get_json()["runs"]) == 2
    (tmp_path / "prices" / (seed["id"] + ".csv")).write_bytes(b"modified")
    assert client.post(endpoint, json={"replay": first["id"]}).status_code == 409
    assert client.post(endpoint, json={"replay": "../bad"}).status_code == 404
    assert client.post("/studio/lab/refresh", json={}).status_code == 400


def test_vendor_format_and_incomplete_refresh(tmp_path: Path) -> None:
    rows = [[str(day.date()), "1", "2.5"] for day in pd.bdate_range("2024-01-01", periods=250)]
    payload = [json.dumps({"code": 0, "data": {ticker: {"qfqday": rows}}}).encode() for ticker in TICKERS]
    series = parse_prices(payload[0], TICKERS[0], rows[-1][0])
    assert len(series) == 249 and series.iloc[0] == 2.5
    now = datetime(2025, 1, 1, tzinfo=UTC)
    save_snapshot(tmp_path, payload, now)
    pointer = tmp_path / "sample16.json"
    original = pointer.read_bytes()
    payload[-1] = b'{"code": 1}'
    with pytest.raises(ValueError, match="前复权"):
        save_snapshot(tmp_path, payload, now)
    assert pointer.read_bytes() == original
