"""Behavior tests for V6. No external API calls or user data."""

import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from flask import Flask
from flask.testing import FlaskClient

from rdagent.log.server.lab_market import CN_TZ, load_close, store_panel
from rdagent.log.server.lab_workflow import split_panel
from rdagent.log.server.loop.api import database
from rdagent.log.server.pilot import paper, records, spot
from rdagent.log.server.pilot.api import pilot
from rdagent.log.server.screener import daily, desk, evidence, headlines, selection, sources, tasks, updates
from rdagent.log.server.screener import prices as nominal
from rdagent.log.server.screener.api import picks
from rdagent.log.server.screener.intent import Query, interpret
from rdagent.log.server.screener.research import replay, technical
from rdagent.log.server.team import models
from rdagent.log.server.team.plans import ResearchError, parse_offline

BASE = "/studio/picks"
QUESTION = "帮我筛选沪深300中,近期走势强劲、波动较小、基本面较好的股票,选出10只供我研究"


def prices() -> pd.DataFrame:
    x = np.arange(250, dtype=float)
    frame = pd.DataFrame(
        {"SH600519": 100 + x, "SZ000001": 500 - x, "SH600000": 200 + x * 2},
        index=pd.bdate_range(end="2026-12-21", periods=len(x)),
    )
    return frame


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FlaskClient:
    app = Flask(__name__)
    monkeypatch.delenv("ALPHALAB_POSTGRES_DSN", raising=False)
    monkeypatch.setattr(models, "config", lambda: pytest.fail("Unexpected model lookup"))
    monkeypatch.setattr(sources, "get", lambda *_: pytest.fail("Unexpected network call"))
    app.config.update(TESTING=True, ALPHALAB_ROOT=tmp_path / "lab")
    app.register_blueprint(picks)
    app.register_blueprint(pilot)
    close = prices()
    active = close.notna()
    active.iloc[-1, -1] = False
    store_panel(tmp_path / "lab", close, datetime.now(UTC), "csi300", "test", active)
    return app.test_client()


@pytest.mark.parametrize(
    "text",
    [
        "选出高股息低波动",
        "近20日强势低波动31只",
        "强势反转",
        "强势但不要银行",
        "近10日强势20日低波",
        "3日低波动",
        "低波动且市值100亿",
        "5日强势的-2只",
    ],
)
def test_reject(text: str) -> None:
    with pytest.raises(ResearchError):
        interpret(Query(question=text))


def test_request_and_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    s = interpret(Query(question=QUESTION))
    assert s.factors == ["momentum", "low_vol", "quality"]
    assert (s.count, s.window) == (10, 20)
    monkeypatch.setattr(models, "config", lambda: {"model": "dummy"})
    monkeypatch.setattr(models, "client", lambda _: lambda *_: dict(count=2, window=10, factors=["reversal"]))
    assert interpret(Query(question="回调", ai=True)).count == 2
    monkeypatch.setattr(models, "client", lambda _: lambda *_: dict(count=1, window=20, factors=["invented"]))
    with pytest.raises(ResearchError):
        interpret(Query(question="任意", ai=True))


def test_prefix_and_membership() -> None:
    frame = prices()
    active = frame.notna()
    active.iloc[-1, -1] = False
    s = interpret(Query(question="强势"))
    full = technical(dict(close=frame, active=active, strategy=s))["prices"]
    prefix = technical(dict(close=frame.iloc[:-1], active=active.iloc[:-1], strategy=s))["prices"]
    pd.testing.assert_frame_equal(full.iloc[:-1], prefix)
    assert pd.isna(full.iloc[-1, -1])


def test_replay_entry_and_costs() -> None:
    frame = pd.DataFrame({"a": [5, 10, 9, 10, 10, 10, 11], "b": [10] * 7}, index=pd.date_range("2026-01-01", periods=7))
    score = frame * 0
    score.iloc[0, 0] = 1
    result = replay(frame, frame.notna(), score, 1)
    assert result["change"] == 9.79 and result["drawdown"] == 10.1
    assert len(result["curves"]) == 6
    frame.iloc[1, 0] = np.nan
    result = replay(frame, frame.notna(), score, 1)
    assert result["change"] == 0 and result["missing"] == 1


def test_offline_watch(client: FlaskClient) -> None:
    assert client.post(BASE, json=dict(question=QUESTION)).status_code == 422
    assert client.post(BASE + "/watch/SH600000", json=dict(follow=True)).status_code == 422
    path = BASE + "/watch/SZ000001"
    assert client.post(path, json=dict(follow=True)).status_code == 200
    assert client.post(path, json=dict(follow=True)).status_code == 409
    payload = dict(question="近20日强势、低波动的1只股票")
    result = client.post(BASE, json=payload).get_json()
    assert len(result["picks"]) == 1 and len(result["watch"]) == 1
    assert result["history"]["periods"] == 24 and result["coverage"] == 0
    assert parse_offline(result["question"]).horizon == 5
    chart = BASE + "/SH600519/chart"
    assert client.post(chart, json=dict(snapshot="bad")).status_code == 409
    data = client.post(chart, json=dict(snapshot=result["snapshot"])).get_json()
    assert data["line"][0] == 100 and not data["bars"]
    client.post(path, json=dict(follow=False))
    assert not client.post(BASE, json=payload).get_json()["watch"]


def test_reports_and_news(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    items = [
        dict(
            SECURITY_NAME_ABBR="公司",
            SECURITY_CODE=code,
            REPORTDATE="2026-09-30",
            NOTICE_DATE="2026-10-30",
            PARENT_NETPROFIT=100,
            WEIGHTAVG_ROE=8,
            SJLTZ=value,
        )
        for code, value in (("600519", 10), ("000001", -1))
    ]
    monkeypatch.setattr(sources, "get", lambda *_: dict(result=dict(data=items, pages=1)))
    assert client.post(BASE + "/refresh/reports", json=dict(confirm=True)).get_json()["count"] == 2
    data = client.post(BASE, json=dict(question=QUESTION)).get_json()
    assert len(data["picks"]) == 1 and data["picks"][0]["symbol"] == "SH600519"
    first = data["picks"][0]
    assert first["score"] == pytest.approx(sum(first["breakdown"].values()) / 3, abs=0.01)
    assert data["history"] == client.post(BASE, json=dict(question="强势低波动")).get_json()["history"]
    assert client.post(BASE, json=dict(question="基本面好")).get_json()["history"] is None
    notice = dict(codes=[dict(stock_code="600519")], notice_date="2026-12-01", title="诉讼进展", art_code="AN12")
    listing = [notice, notice | dict(notice_date="2026-12-23"), notice | dict(art_code="http://bad")]
    monkeypatch.setattr(sources, "get", lambda *_: dict(data=dict(list=listing)))
    result = client.post(BASE + "/SH600519/news", json=dict(snapshot=data["snapshot"])).get_json()
    assert len(result) == 1 and result[0]["tag"] == "需核实"
    items[0]["NOTICE_DATE"] = "2026-12-31"
    monkeypatch.setattr(sources, "get", lambda *_: dict(result=dict(data=items, pages=1)))
    assert client.post(BASE + "/refresh/reports", json=dict(confirm=True)).status_code == 422
    again = client.post(BASE, json=dict(question=QUESTION)).get_json()
    assert "公告需核实" in again["picks"][0]["risks"]


def test_media_dates_and_domains() -> None:
    entry = "2026-12-21&nbsp;13:15&nbsp;<a href='https://finance.sina.com.cn/test'>业绩增长</a>"
    page = entry + entry + entry.replace("21", "22") + entry.replace("finance.sina.com.cn", "other.com")
    rows = headlines.parse(page, "2026-12-21")
    assert len(rows) == 1 and rows[0]["tag"] == "偏积极"
    with pytest.raises(ResearchError):
        headlines.parse("invalid", "2026-12-21")


def test_clock_and_schedule(client: FlaskClient, tmp_path: Path) -> None:
    root = tmp_path / "lab"
    before = datetime(2026, 12, 23, 15, 59, tzinfo=CN_TZ)
    assert daily.cutoff(before) == "2026-12-22"
    assert daily.cutoff(before + timedelta(minutes=1)) == "2026-12-23"
    assert updates.due(root, before)
    assert client.post(BASE + "/updates", json={"auto": False}).get_json()["auto"] is False
    assert not updates.due(root, before)
    assert client.post(BASE + "/updates", json={"auto": "yes"}).status_code == 422
    assert client.post(BASE + "/updates", json={"auto": True}).get_json()["auto"]
    (root / "screener/daily.json").write_text(json.dumps(dict(target="2026-12-22", errors=[], attempt=1)))
    assert not updates.due(root, before)
    assert updates.due(root, before + timedelta(minutes=1))


def test_incremental(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = datetime(2026, 12, 23, 17, tzinfo=CN_TZ)
    frame = prices()
    old = store_panel(tmp_path, frame, clock, "csi300", "test", frame.notna())
    bars = {
        "2026-12-21": [50, 50, 49, 51, 120],
        "2026-12-22": [51, 52, 50, 53, 133],
        "2026-12-23": [52, 54, 51, 55, 177],
    }
    monkeypatch.setattr(daily, "download", lambda *_: bars)
    monkeypatch.setattr(daily, "collect", lambda *_: {"SH600519": bars})
    with pytest.raises(ResearchError):
        daily.extend(tmp_path, old, clock, lambda _: None)
    assert updates.read(tmp_path / "csi300.json") == old
    monkeypatch.setattr(daily, "collect", lambda *_: dict.fromkeys(frame.columns, bars))
    new = daily.extend(tmp_path, old, clock, lambda _: None)
    close, active = split_panel(load_close(tmp_path, new["id"]))
    assert new["end"] == "2026-12-23" and new["membership"] == old["end"]
    assert active.iloc[-1].all()
    assert close.iloc[-1, 0] == pytest.approx(frame.iloc[-1, 0] * 54 / 50)
    assert close.iloc[-3, 0] == frame.iloc[-1, 0]
    assert daily.overlay(tmp_path, "SH600519", close.iloc[-3:, 0])[-1][1] == 108
    assert daily.extend(tmp_path, new, clock, lambda _: None) == new


def test_daily_validation() -> None:
    with pytest.raises(ValueError):
        daily.validate([["2026-12-22", 10, 11, 9, 8, 10]], "2026-12-22")
    assert (
        len(daily.validate([["2026-12-21", 10, 10, 12, 8, 10], ["2026-12-22", 10, 10, 12, 8, 10]], "2026-12-21")) == 1
    )


def test_batch_references(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "screener" / "bars"
    folder.mkdir(parents=True)
    (folder / "2026-12-22.json").write_text(json.dumps({"SZ000001": {"2026-12-22": [100, 100, 95, 105, 80]}}))
    monkeypatch.setattr(daily, "bulk", lambda codes: dict.fromkeys(codes, ("2026-12-23", 50, [49, 51, 48, 52, 111])))
    days, quotes = daily.latest_batch(tmp_path, ["SZ000001"], "2026-12-22", "2026-12-23")
    assert days == ["2026-12-23"]
    assert quotes["SZ000001"][days[0]][1] == 102
    assert nominal.load(tmp_path, days[0]) == {"SZ000001": 5100}


def basket_panel(tmp_path: Path, size: int) -> tuple[Path, pd.DataFrame, dict]:
    root = tmp_path / "lab"
    frame = prices()
    frame = pd.DataFrame({f"SH{600000 + i}": frame.iloc[:, 0] + i * np.sin(np.arange(len(frame))) for i in range(size)})
    snap = store_panel(root, frame, datetime.now(UTC), "csi300", "test", frame.notna())
    path = sources.report_path(root, snap["end"])
    path.parent.mkdir(exist_ok=True)
    rows = {s: dict(name=s, industry="sector", roe=8, growth=12, profit=100, notice="2026-10-30") for s in frame}
    path.write_text(json.dumps(dict(rows=rows, fetched="test", period="2026-09-30")))
    return root, frame, snap


def test_price_limit(client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, frame, snap = basket_panel(tmp_path, 45)
    route = BASE + "/simulate"
    body = dict(snapshot=snap["id"], mode="model", confirm=True, max_price_fen=2000)
    monkeypatch.setattr(models, "config", lambda: pytest.fail("No model call for invalid or insufficient quotes"))
    for bad in (0, -1, True, 1.2, 100_000_000):
        assert client.post(route, json=body | dict(max_price_fen=bad)).status_code == 422
    assert client.post(route, json=body).status_code == 422
    strategy = selection.Strategy(window=20, count=30, factors=["momentum", "low_vol", "quality"])
    pool = selection.screen.invoke(
        dict(
            root=root,
            close=frame,
            active=frame.notna(),
            end=snap["end"],
            strategy=strategy,
            reports=sources.reports(root, snap["end"]),
            watch=[],
        )
    )["result"]["picks"]
    expensive = {r["symbol"] for r in pool}
    eligible = sorted(set(frame) - expensive)
    assert len(eligible) == 15
    nominal.save(root, snap["end"], dict.fromkeys(expensive, 20.01) | dict.fromkeys(eligible[:9], 20.0))
    response = client.post(route, json=body)
    assert response.status_code == 422 and "9 只" in str(response.get_json())
    nominal.save(root, snap["end"], {eligible[9]: 20})

    def choose(role: str, data: dict) -> dict:
        assert role == "select_ten" and len(data["candidates"]) == 10
        return {"picks": [dict(id=i, focus="quality") for i in range(1, 11)]}

    monkeypatch.setattr(models, "config", lambda: dict(model="fake"))
    monkeypatch.setattr(models, "client", lambda _: choose)
    result = client.post(route, json=body).get_json()
    with client.application.app_context():
        store = database()
        book = records.find(store, "account", result["id"])
        items = book["selection"]["items"]
        assert {i["symbol"] for i in items} == set(eligible[:10])
        assert {i["close_fen"] for i in items} == {2000}
        frame.loc[pd.Timestamp("2026-12-22")] = frame.iloc[-1] * 1.01
        updated = store_panel(root, frame, datetime.now(UTC), "csi300", "test", frame.notna())
        nominal.save(root, updated["end"], dict.fromkeys(eligible[:8], 19.99) | {eligible[8]: 20})
        book = paper.operate(store, book["id"], paper.Command(action="sync", revision=1), updated["id"])
        assert set(book["positions"]) == set(eligible[:8])
        assert book["blocked"] == 2 and book["cash"] >= 2000
        blocked = {o["close_fen"]: o["reason"] for o in book["orders"] if o["reason"]}
        assert blocked == {2000: "含滑点价格超上限", None: "缺少实际收盘价"}


@pytest.mark.parametrize("mode", ["rules", "model"])
def test_frozen_ten(client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    root, frame, snap = basket_panel(tmp_path, 14)
    body = dict(snapshot=snap["id"], mode=mode, confirm=True)
    route = BASE + "/simulate"
    assert client.post(route, json=body | dict(confirm=False)).status_code == 422
    assert client.post(route, json=body | dict(snapshot="a" * 64)).status_code == 409
    if mode == "model":
        monkeypatch.setattr(models, "config", lambda: dict(model="fake"))
        monkeypatch.setattr(models, "client", lambda _: lambda *_: {"picks": [dict(id=1, focus="quality")] * 10})
        assert client.post(route, json=body).status_code == 422

        def choose(role: str, data: dict) -> dict:
            assert role == "select_ten" and len(data["candidates"]) == 14
            assert "SH600" not in str(data)
            return {"picks": [dict(id=i, focus="quality") for i in range(14, 4, -1)]}

        monkeypatch.setattr(models, "client", lambda _: choose)
    result = client.post(route, json=body).get_json()
    with client.application.app_context():
        store = database()
        book = records.find(store, "account", result["id"])
        items = book["selection"]["items"]
        assert len(items) == 10 and items[0]["rank"] == (14 if mode == "model" else 1)
        assert book["cash"] == book["config"]["capital"] == 10_000
        assert not book["positions"] and book["config"]["auto"]
        frame.loc[pd.Timestamp("2026-12-22")] = frame.iloc[-1] * 1.01
        frame.loc[pd.Timestamp("2026-12-23")] = frame.iloc[-1] * 1.02
        updated = store_panel(root, frame, datetime.now(UTC), "csi300", "test", frame.notna())
        book = paper.operate(store, book["id"], paper.Command(action="sync", revision=1), updated["id"])
        assert set(book["positions"]) == {row["symbol"] for row in items}
        assert len(book["orders"]) == 10 and book["orders"][0]["date"] == "2026-12-22"
        assert book["curve"][-1]["equity"] > 10_000


def test_background_job_survives_navigation(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    digest = client.get(BASE + "/updates").get_json()["snapshot"]
    url = BASE + "/tasks/simulation"
    body = dict(snapshot=digest, mode="model", confirm=True, max_price_fen=1234)
    entered = threading.Event()
    release = threading.Event()

    def worker(*_args: object, uid: str, progress: Callable[[str], None]) -> dict:
        progress("模型处理中")
        entered.set()
        assert release.wait(5)
        return {"id": uid}

    monkeypatch.setattr(selection, "open_basket", worker)
    with client.application.app_context():
        store = database()
    app = client.application
    assert client.get(url).get_json()["task"] is None
    submitted = client.post(url, json=body)
    assert submitted.status_code == 202
    candidate = submitted.get_json()["task"]
    assert entered.wait(5)
    try:
        other = app.test_client()
        task = other.get(url).get_json()["task"]
        assert task["max_price_fen"] == 1234
        assert task["run"] == candidate["run"] and task["stage"] == "模型处理中"
        assert other.post(url, json=body).status_code == 409
        assert other.post(BASE + "/simulate", json=body).status_code == 409
    finally:
        release.set()
    for _ in range(150):
        item = tasks.latest(store, "simulation")
        if item["status"] != "running":
            break
        threading.Event().wait(0.02)
    assert item["status"] == "completed" and item["result"]["account"] == candidate["run"]
    assert other.get(url).get_json()["task"] == item


def test_restart_without_rebilling(client: FlaskClient) -> None:
    with client.application.app_context():
        store = database()
    records.add(store, "picks_simulation", dict(run="lost", status="running"), uid="latest")
    tasks.recover(store)
    task = client.get(BASE + "/tasks/simulation").get_json()["task"]
    assert task["status"] == "failed" and "未自动重试" in task["error"]


def test_interpret_recovery(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def run(thread: threading.Thread) -> None:
        thread.run()

    monkeypatch.setattr(tasks.threading.Thread, "start", run)
    path = BASE + "/tasks/interpret"
    response = client.post(path, json=dict(question="近10日低波动的5只股票"))
    assert response.status_code == 202
    saved = client.get(path).get_json()["task"]
    assert saved["status"] == "completed" and saved["result"]["strategy"] == dict(
        count=5, window=10, factors=["low_vol"]
    )
    assert "question" not in saved
    client.post(path, json=dict(question="不支持的要求"))
    failed = client.get(path).get_json()["task"]
    assert failed["status"] == "failed" and failed["error"] and not failed["result"]


@pytest.mark.parametrize(
    ("text", "hint"),
    [("timeout", "超时"), ("response_format", "格式参数"), ("<html>", "网页"), ("RateLimitError", "限流")],
)
def test_provider_failure_is_actionable(text: str, hint: str) -> None:
    calls = []

    def fail(**params: object) -> None:
        calls.append(params)
        raise RuntimeError("secret-not-for-client " + text)

    with pytest.raises(ResearchError) as error:
        models.client(dict(model="test", api_key="test", provider="openai_compatible"), fail)("select_ten", {})
    assert "secret" not in str(error.value) and hint in str(error.value)
    assert len(calls) == 1 and "response_format" not in calls[0] and calls[0]["timeout"] == 120


def test_fenced_json_and_length_errors() -> None:
    data = dict(picks=[dict(id=i, focus="momentum") for i in range(1, 11)])
    body = "<think>ignored</think>\n```json\n" + json.dumps(data) + "\n```"
    choice = SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=body))
    assert models.parse_message(choice) == data
    choice.finish_reason = "length"
    with pytest.raises(ResearchError, match="截断"):
        models.parse_message(choice)
    choice.finish_reason = "stop"
    choice.message.content = "invalid secret"
    with pytest.raises(ResearchError, match="无法解析") as error:
        models.parse_message(choice)
    assert "secret" not in str(error.value)


def test_refresh_nominal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    frame = prices()
    clock = datetime(2026, 12, 21, 17, tzinfo=CN_TZ)
    snap = store_panel(tmp_path, frame, clock, "csi300", "test", frame.notna())
    rows = {"SH600519": (snap["end"], 20, [19, 20, 18, 21, 120]), "SZ000001": ("2026-12-18", 20, [19, 18, 17, 21, 11])}
    monkeypatch.setattr(daily, "bulk", lambda *_: rows)
    updates._run(tmp_path, clock, "prices")
    assert nominal.load(tmp_path, snap["end"]) == {"SH600519": 2000}


def test_quote_freshness() -> None:
    at = datetime(2026, 12, 22, 10, 5, tzinfo=CN_TZ)
    fields = [""] * 50
    fields[0] = 'v_sh600000="1'
    fields[2:7] = ["600000", "10.22", "10", "10", "300"]
    fields[30] = "20261222100459"
    fields[33:35] = ["10.30", "9.50"]
    fields[47] = "11.00"
    line = "~".join(fields)
    assert spot.parse(line, ["SH600000"], at)["SH600000"].fen == 1022
    assert not spot.parse(line, ["SH600000"], at + timedelta(seconds=90))
    assert not spot.parse(line, ["SH600000"], at - timedelta(seconds=2))
    assert not spot.parse(line, ["SH600001"], at)
    assert not spot.parse(line.replace("10.22", "0.00"), ["SH600000"], at)
    assert not spot.session(at.replace(hour=12))


def test_spot_manual(client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, frame, snap = basket_panel(tmp_path, 12)
    clock = datetime(2026, 12, 22, 10, 0, tzinfo=CN_TZ)
    monkeypatch.setattr(spot, "clock", lambda: clock)
    quote = spot.Quote(clock, 1000, 1000, 1100)
    ticks = {"SH600000": quote, "SH600001": spot.Quote(clock, 1100, 1000, 1100)}
    monkeypatch.setattr(spot, "quotes", lambda symbols: {k: ticks[k] for k in symbols if k in ticks})
    body = dict(snapshot=snap["id"], confirm=True, symbols=["SH600000", "SH600001", "SH600002"])
    for codes in ([], ["SH600000"] * 2, ["SH608888"], list(frame.columns)):
        assert client.post(BASE + "/manual", json=body | dict(symbols=codes)).status_code == 422
    result = client.post(BASE + "/manual", json=body)
    assert result.status_code == 201
    url = "/studio/pilot/accounts/" + result.get_json()["id"]
    book = client.get(url).get_json()
    assert book["positions"]["SH600000"]["units"] == 300
    assert book["cash"] == pytest.approx(10_000 - 300 * 10 * 1.0005 * 1.001)
    assert [o["reason"] for o in book["orders"]] == ["", "上涨限制", "缺价或报价过期"]
    assert client.post(url, json=dict(action="enter", revision=1)).status_code == 422
    ticks["SH600000"] = spot.Quote(clock, 1010, 1000, 1100)
    estimate = client.get(url + "?estimate=1").get_json()["estimate"]
    assert estimate["equity"] == pytest.approx(book["cash"] + 300 * 10.1)
    assert client.get(url).get_json() == book
    frame.loc[pd.Timestamp("2026-12-22")] = frame.iloc[-1] * 1.02
    store_panel(root, frame, clock, "csi300", "test", frame.notna())
    settled = client.post(url, json=dict(action="sync", revision=1)).get_json()
    assert settled["orders"] == book["orders"]
    assert settled["curve"][-1]["equity"] == pytest.approx(book["cash"] + 300 * 10.2)


@pytest.mark.parametrize("path", ["existing", "new", "retry"])
def test_spot_ai(path: str, client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, frame, snap = basket_panel(tmp_path, 10)
    nominal.save(root, snap["end"], dict.fromkeys(frame, 9.5))
    clock = datetime(2026, 12, 22, 10, 0, tzinfo=CN_TZ)
    monkeypatch.setattr(spot, "clock", lambda: clock)
    calls = []

    def choose(role: str, data: dict) -> dict:
        calls.append(role)
        return {"picks": [dict(id=i, focus="quality") for i in range(1, 11)]}

    monkeypatch.setattr(models, "config", lambda: dict(model="fake"))
    monkeypatch.setattr(models, "client", lambda _: choose)
    body = dict(snapshot=snap["id"], mode="model", confirm=True, max_price_fen=2000, execution="now")
    monkeypatch.setattr(spot, "quotes", lambda _: {})
    assert client.post(BASE + "/simulate", json=body).status_code == 422
    assert not calls
    ticks = {"SH000300": spot.Quote(clock, 390000, 400000, 0)}

    def provide(symbols: list[str]) -> dict:
        return {k: ticks[k] for k in symbols if k in ticks}

    monkeypatch.setattr(spot, "quotes", provide)
    if path == "existing":
        del body["execution"]
    selected = dict.fromkeys(frame, spot.Quote(clock, 998, 950, 1045))
    selected["SH600000"] = spot.Quote(clock, 2000, 1950, 2150)
    selected["SH600001"] = spot.Quote(clock, 999, 950, 1045)
    if path != "retry":
        ticks.update(selected)
    result = client.post(BASE + "/simulate", json=body).get_json()
    url = "/studio/pilot/accounts/" + result["id"]
    book = client.get(url).get_json()
    if path != "new":
        assert not book["positions"]
        if path == "retry":
            assert book["selection"]["entry_error"]
        ticks.update(selected)
        book = client.post(url, json=dict(action="enter", revision=1)).get_json()
        assert "entry_error" not in book["selection"]
        assert client.post(url, json=dict(action="enter", revision=1)).status_code == 409
    assert book["config"]["capital"] == 10_000
    assert len(book["positions"]) == 8
    assert all(pos["units"] == 100 for pos in book["positions"].values())
    blocked = {o["symbol"]: o["reason"] for o in book["orders"] if o["reason"]}
    assert blocked == {"SH600000": "含滑点价格超上限", "SH600001": "不足一手"}
    assert book["order_count"] == 10
    assert calls == ["select_ten"]


def mock_desk(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.setattr(
        evidence, "accounts", lambda codes, *args: {c: dict(debt_pct=35, operating_cash=10) for c in codes}
    )
    monkeypatch.setattr(evidence, "ratios", lambda root, codes, end: {c: dict(pe=12, pb=1.1) for c in codes})
    monkeypatch.setattr(
        evidence,
        "coverage",
        lambda root, codes, end: {c: dict(notice_flags=1, links=[dict(title="PRIVATE")]) for c in codes},
    )
    monkeypatch.setattr(models, "config", lambda: dict(model="mock"))
    calls = []

    def respond(role: str, data: dict) -> dict:
        calls.append(role)
        assert "PRIVATE" not in str(data) and "SH600" not in str(data)
        if role == "exit_v7":
            return dict(
                reviews=[
                    dict(id=h["id"], action="sell", reason="测试卖出", trigger="测试触发") for h in data["holdings"]
                ]
            )
        if role == "portfolio_v7":
            f = data["candidates"][0]["metrics"]
            assert f["pe"] == 12 and f["notice_flags"] == 1 and "rsi14" in f and f["debt_pct"] == 35
            return dict(
                picks=[
                    dict(id=i, focus="quality", reason="盈利增长", exit_if="业绩转弱")
                    for i in range(1, data["count"] + 1)
                ]
            )
        return dict(picks=[dict(id=i, focus="low_vol") for i in range(1, data["count"] + 1)])

    monkeypatch.setattr(models, "client", lambda _: respond)
    return calls


def test_v7_compare_review_and_exit(client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, frame, snap = basket_panel(tmp_path, 12)
    nominal.save(root, snap["end"], dict.fromkeys(frame, 10.0))
    calls = mock_desk(monkeypatch)
    clock = datetime(2026, 12, 22, 10, tzinfo=CN_TZ)
    monkeypatch.setattr(spot, "clock", lambda: clock)
    tick = spot.Quote(clock, 1000, 1000, 1100, 900)
    monkeypatch.setattr(spot, "quotes", lambda codes: dict.fromkeys(codes, tick))
    body = dict(snapshot=snap["id"], mode="compare", execution="now", count=3, confirm=True)
    result = client.post(BASE + "/simulate", json=body).get_json()
    uid = result["id"]
    url = "/studio/pilot/accounts/" + uid
    book = client.get(url + "?estimate=1").get_json()
    assert [b["arm"] for b in book["comparison"]] == list("ABC")
    assert len({b["equity"] for b in book["comparison"]}) == 1
    assert len(book["positions"]) == 3 and len(book["orders"]) == 3
    assert book["selection"]["items"][0]["exit_if"] == "业绩转弱"
    assert calls == ["portfolio_v7", "select_n"]
    review_url = BASE + "/tasks/review"
    response = client.post(review_url, json=dict(account=uid, revision=1, confirm=True))
    assert response.status_code == 202
    for _ in range(250):
        task = client.get(review_url).get_json()["task"]
        if task["status"] != "running":
            break
        threading.Event().wait(0.02)
    assert task["status"] == "completed" and task["account"] == uid
    reviewed = client.get(url).get_json()
    assert reviewed["orders"] == book["orders"] and reviewed["positions"] == book["positions"]
    code = next(iter(book["positions"]))
    assert reviewed["reviews"][0]["rows"][code]["action"] == "sell"
    cmd = dict(action="sell", symbol=code, revision=2)
    assert client.post(url, json=cmd).status_code == 422
    frame.loc[pd.Timestamp("2026-12-22")] = frame.iloc[-1] * 1.02
    store_panel(root, frame, clock, "csi300", "test", frame.notna())
    assert client.post(url, json=dict(action="sync", revision=2)).status_code == 200
    clock += timedelta(days=1)
    tick = spot.Quote(clock, 918, 1020, 1122, 918)
    cmd["revision"] = 3
    assert client.post(url, json=cmd).status_code == 422
    tick = spot.Quote(clock, 1030, 1020, 1122, 918)
    sold = client.post(url, json=cmd).get_json()
    assert code not in sold["positions"] and len(sold["orders"]) == 4
    assert client.post(url, json=cmd).status_code == 409
    assert client.post(url, json=cmd | dict(revision=4)).status_code == 422
    expected = 300 * (10.30 * 0.9995 * 0.999 - 10 * 1.0005 * 1.001)
    assert sold["orders"][-1]["realized"] == pytest.approx(expected)
    estimate = client.get(url + "?estimate=1").get_json()["estimate"]
    assert estimate["index_return"] == pytest.approx(0.03)
    assert estimate["realized"] == pytest.approx(expected)
    assert estimate["equity"] == pytest.approx(10000 + expected + estimate["floating"])
    assert calls == ["portfolio_v7", "select_n", "exit_v7"]
    sibling = book["selection"]["group"]["B"]
    manage = "/studio/pilot/accounts/manage"
    request = dict(action="trash", targets=[dict(id=sibling, revision=1)], confirm=True)
    assert client.post(manage, json=request).status_code == 200
    assert [a["arm"] for a in client.get(url + "?estimate=1").get_json()["comparison"]] == ["A", "C"]
    request["targets"][0]["revision"] = 2
    assert client.post(manage, json=request | dict(action="restore")).status_code == 200
    assert len(client.get(url + "?estimate=1").get_json()["comparison"]) == 3


@pytest.mark.parametrize("fees", [{}, dict(fee_bps=2.5, sell_fee_bps=0, min_fee=5)])
def test_v7_submission_with_optional_fees(
    client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fees: dict
) -> None:
    root, frame, snap = basket_panel(tmp_path, 12)
    nominal.save(root, snap["end"], dict.fromkeys(frame, 10.0))
    calls = mock_desk(monkeypatch)
    body = dict(snapshot=snap["id"], mode="v7", count=5, max_price_fen=2000, execution="close", confirm=True)
    path = BASE + "/tasks/simulation"
    assert client.post(path, json=body | fees).status_code == 202
    for _ in range(250):
        task = client.get(path).get_json()["task"]
        if task["status"] != "running":
            break
        threading.Event().wait(0.02)
    assert task["status"] == "completed" and calls == ["portfolio_v7"]
    book = client.get("/studio/pilot/accounts/" + task["result"]["account"]).get_json()
    cfg = book["config"]
    assert cfg["fee_bps"] == fees.get("fee_bps", 10)
    assert cfg["sell_fee_bps"] == fees.get("sell_fee_bps")
    assert cfg["min_fee"] == fees.get("min_fee", 0)


def test_strategy_previews(client: FlaskClient, tmp_path: Path) -> None:
    root, frame, snap = basket_panel(tmp_path, 12)
    nominal.save(root, snap["end"], dict.fromkeys(frame, 10.0) | {"SH600011": 21.0})
    path = sources.report_path(root, snap["end"])
    reports = json.loads(path.read_bytes())
    for i, row in enumerate(reports["rows"].values()):
        row.update(roe=20 - i, growth=i - 1, revenue=2 * i)
    reports["rows"]["SH600010"]["notice"] = "2027-01-01"
    path.write_text(json.dumps(reports))
    url = BASE + "/styles/preview"
    params = dict(snapshot=snap["id"], count=5, max_price_fen=2000, mode="v7")

    def preview(style: str) -> dict:
        result = client.post(url, json=params | dict(style=style))
        assert result.status_code == 200
        return result.get_json()

    assert client.post(url, json=params | dict(style="unknown")).status_code == 422
    assert client.post(url, json=params | dict(style="growth", snapshot="0" * 64)).status_code == 409
    quality = preview("quality")
    assert quality["items"][0]["symbol"] == "SH600000"
    assert quality["policy"]["eligible"] == 10
    assert preview("growth")["policy"]["eligible"] == 8
    policy = preview("adaptive")["policy"]
    assert sum(policy["weights"].values()) == 100 and policy["weights"]["growth"] > policy["weights"]["quality"]
    cache = root / "screener" / "valuations"
    cache.mkdir()
    file = cache / "SH600004.json"
    file.write_text(json.dumps({"2027-01-01": 1, snap["end"]: -3}))
    assert client.post(url, json=params | dict(style="value_momentum")).status_code == 422
    file.write_text(json.dumps({"2027-01-01": 1, snap["end"]: 12}))
    value = preview("value_momentum")
    assert len(value["items"]) == 1 and value["items"][0]["close_pe"] == 12
    assert client.get(BASE + "/tasks/simulation").get_json()["task"] is None
    assert not client.get("/studio/pilot").get_json()["accounts"]


def test_strategy_follows_decision(client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, frame, snap = basket_panel(tmp_path, 12)
    nominal.save(root, snap["end"], dict.fromkeys(frame, 10.0))
    calls = mock_desk(monkeypatch)
    body = dict(snapshot=snap["id"], count=3, style="adaptive", mode="compare", confirm=True)
    result = client.post(BASE + "/simulate", json=body).get_json()
    assert calls == ["portfolio_v7", "select_n"]
    url = "/studio/pilot/accounts/"
    book = client.get(url + result["id"]).get_json()
    for uid in book["selection"]["group"].values():
        selection_data = client.get(url + uid).get_json()["selection"]
        assert selection_data["policy"]["style"] == "adaptive"
        assert selection_data["items"][0]["signals"]["quality"] > 0
    assert book["selection"]["items"][0]["evidence"]["style_score"] > 0
    assert client.post(BASE + "/simulate", json=body | dict(mode="rules")).status_code == 422


def test_v7_fee_filter(client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, frame, snap = basket_panel(tmp_path, 12)
    nominal.save(root, snap["end"], dict.fromkeys(frame, 19.98))
    calls = mock_desk(monkeypatch)
    body = dict(
        snapshot=snap["id"], mode="compare", count=5, execution="close", confirm=True, fee_bps=0, sell_fee_bps=5
    )
    for override in [dict(min_fee=5), dict(fee_bps=-1), dict(sell_fee_bps=101), dict(min_fee=-1)]:
        assert client.post(BASE + "/simulate", json=body | override).status_code == 422
    assert not calls
    result = client.post(BASE + "/simulate", json=body)
    assert result.status_code == 200
    accounts = client.get("/studio/pilot").get_json()["accounts"]
    assert len(accounts) == 3
    for account in accounts:
        cfg = client.get("/studio/pilot/accounts/" + account["id"]).get_json()["config"]
        assert cfg["fee_bps"] == 0 and cfg["sell_fee_bps"] == 5


def test_manual_fees(client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, frame, snap = basket_panel(tmp_path, 12)
    clock = datetime(2026, 12, 22, 10, tzinfo=CN_TZ)
    monkeypatch.setattr(spot, "clock", lambda: clock)
    code = "SH600000"
    monkeypatch.setattr(spot, "quotes", lambda _: {code: spot.Quote(clock, 1000, 1000, 1100, 900)})
    body = dict(snapshot=snap["id"], confirm=True, symbols=[code, "SH600001"], fee_bps=2.5, sell_fee_bps=20, min_fee=5)
    result = client.post(BASE + "/manual", json=body)
    url = "/studio/pilot/accounts/" + result.get_json()["id"]
    book = client.get(url + "?estimate=1").get_json()
    assert [o["fee"] for o in book["orders"]] == [5, 0]
    assert book["estimate"]["floating"] == pytest.approx(-7)
    assert book["estimate"]["equity"] == pytest.approx(9993)
    frame.loc[pd.Timestamp("2026-12-22")] = frame.iloc[-1]
    store_panel(root, frame, clock, "csi300", "test", frame.notna())
    assert client.post(url, json=dict(action="sync", revision=1)).status_code == 200
    clock += timedelta(days=1)
    sold = client.post(url, json=dict(action="sell", symbol=code, revision=2)).get_json()
    sell_fee = 4000 * 0.9995 * 0.002
    assert sold["fees"] == pytest.approx(5 + sell_fee)
    assert sold["orders"][-1]["realized"] == pytest.approx(-9 - sell_fee)
    assert sold["cash"] == pytest.approx(10000 - 9 - sell_fee)
    estimate = client.get(url + "?estimate=1").get_json()["estimate"]
    assert estimate["equity"] == pytest.approx(sold["cash"])
    assert estimate["realized"] == pytest.approx(estimate["equity"] - 10000)


def test_v7_guardrails(client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, frame, snap = basket_panel(tmp_path, 12)
    nominal.save(root, snap["end"], dict.fromkeys(frame, 20.0))
    calls = mock_desk(monkeypatch)
    body = dict(snapshot=snap["id"], mode="v7", count=5, execution="close", confirm=True)
    for count in (0, 5, 11, True):
        assert client.post(BASE + "/simulate", json=body | dict(count=count)).status_code == 422
    assert not calls
    body["count"] = 3
    book = client.post(BASE + "/simulate", json=body).get_json()
    assert "id" in book and calls == ["portfolio_v7"]
    monkeypatch.setattr(
        models,
        "client",
        lambda _: lambda *args: dict(picks=[dict(id=1, focus="quality", reason="入选依据", exit_if="退出条件")] * 3),
    )
    assert client.post(BASE + "/simulate", json=body).status_code == 422
    assert len(client.get("/studio/pilot").get_json()["accounts"]) == 1
    context = dict(
        indicators={"SH600000": {"drawdown20": -16, "vol20": 2}},
        statements={},
        ratios={},
        events={},
        reports=dict(rows={}),
        sector={"SH600000": 0},
        codes=["SH600000"],
    )
    assert desk.risk(context)["veto"] == ["SH600000"]


@pytest.mark.parametrize("role", ["portfolio_v7", "exit_v7"])
def test_v7_response_budget(role: str) -> None:
    calls = []

    def reply(**params: object) -> SimpleNamespace:
        calls.append(params)
        choice = SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content='{"ok":true}'))
        return SimpleNamespace(choices=[choice])

    cfg = dict(provider="openai_compatible", model="openai/gpt-6.3-astra", api_key="dummy")
    assert models.client(cfg, reply)(role, {}) == {"ok": True}
    assert len(calls) == 1
    request = calls[0]
    assert request["max_tokens"] == 8192 and request["timeout"] == 240
    assert request["reasoning_effort"] == "low"
    assert request["num_retries"] == 0 and "response_format" not in request
    models.client(cfg | dict(model="openai/other"), reply)(role, {})
    assert "reasoning_effort" not in calls[-1]
    models.client(cfg, reply)("select_n", {})
    assert calls[-1]["max_tokens"] == 4096 and "reasoning_effort" not in calls[-1]


def test_v7_truncation_is_terminal_and_redacted() -> None:
    calls = []

    def truncated(**params: object) -> SimpleNamespace:
        calls.append(params)
        choice = SimpleNamespace(finish_reason="length", message=SimpleNamespace(content="secret-partial-output"))
        details = SimpleNamespace(reasoning_tokens=3920)
        used = SimpleNamespace(completion_tokens=4096, completion_tokens_details=details)
        return SimpleNamespace(choices=[choice], usage=used)

    cfg = dict(provider="openai_compatible", model="openai/gpt-6.3-astra", api_key="unused")
    with pytest.raises(ResearchError, match="截断") as exc:
        models.client(cfg, truncated)("portfolio_v7", {})
    assert len(calls) == 1 and "secret" not in str(exc.value)
    assert all(str(v) in str(exc.value) for v in (8192, 4096, 3920))
