"""Offline contract tests for multi-horizon diagnostics."""

from io import BytesIO

import numpy as np
import pytest
from flask import Flask

from rdagent.log.server.horizon_api import diagnostics
from rdagent.log.server.horizons import evaluate, example_panel, read_panel


@pytest.fixture
def app() -> Flask:
    server = Flask(__name__)
    server.register_blueprint(diagnostics)
    return server


def test_entry_is_next_close_and_no_incomplete_tail() -> None:
    frame = example_panel().iloc[: 7 * 24].copy()
    frame["factor"] = np.tile(np.arange(24), 7)
    frame["close"] = 100.0
    frame.loc[:23, "close"] = np.arange(24) + 1
    frame.loc[144:, "close"] = np.arange(24) + 101
    one, five, ten, twenty = evaluate(frame)["windows"]
    assert five["rank_ic"] == pytest.approx(1.0)
    assert five["days"] == 1 and five["pairs"] == 24
    assert five["series"][0][0] == "2025-01-02"
    assert one["days"] == 1  # constant daily returns are not informative
    assert ten["ic"] is None and twenty["rank_ic"] is None


def test_missing_security_does_not_compress_calendar() -> None:
    frame = example_panel().iloc[: 7 * 24].drop(index=24)
    five = evaluate(frame)["windows"][1]
    assert five["pairs"] == 23


def test_too_few_instruments() -> None:
    frame = example_panel()
    result = evaluate(frame[frame.instrument < "DEMO05"])
    assert all(window["days"] == 0 for window in result["windows"])


def test_example_round_trip(app: Flask) -> None:
    client = app.test_client()
    url = "/studio/horizons"
    sample = client.get(url).get_json()
    assert sample["source"] == "synthetic"
    assert [row["days"] for row in sample["windows"]] == [198, 194, 189, 179]
    content = client.get(url + "/example.csv").data
    response = client.post(url, data={"file": (BytesIO(content), "demo.csv")})
    assert response.status_code == 200
    report = response.get_json()
    assert report["source"] == "csv"
    assert report["windows"][1]["ic"] == pytest.approx(sample["windows"][1]["ic"])


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        b"foo,bar",
        b"2025-01-01,ABC,0,1",
        b"2025-02-30,A,3,1",
        b"2025-01-01,A,2,inf",
        b"2025-01-01,A,3,1\n2025-01-01,A,4,2",
    ],
)
def test_invalid_input(app: Flask, bad: bytes) -> None:
    content = b"date,instrument,close,factor\n" + bad
    response = app.test_client().post("/studio/horizons", data={"file": (BytesIO(content), "bad.csv")})
    assert response.status_code == 400 and response.get_json()["error"]


def test_preserve_stock_code() -> None:
    frame = read_panel(b"date,instrument,close,factor\n2025-01-01,000001,2,0")
    assert frame.instrument.iloc[0] == "000001"


def test_missing_and_oversized_files(app: Flask) -> None:
    client = app.test_client()
    assert client.post("/studio/horizons").status_code == 400
    response = client.post("/studio/horizons", data=b"x" * (5 * 1024 * 1024))
    assert response.status_code == 413


def test_negative_signal_and_tied_ranks() -> None:
    frame = example_panel().iloc[:72].copy()
    scores = np.repeat(np.arange(12), 2)
    frame.loc[:23, "factor"] = scores
    frame.loc[24:47, "close"] = 100.0
    frame.loc[48:, "close"] = 100.0 - scores
    row = evaluate(frame)["windows"][0]
    assert row["rank_ic"] == pytest.approx(-1.0)
    assert row["positive"] == 0.0
