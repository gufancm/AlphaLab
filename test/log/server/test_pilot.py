"""Integration coverage of AlphaLab V5 with synthetic panels and no remote requests."""

import io
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from flask import Flask

from rdagent.log.server.lab_market import store_panel
from rdagent.log.server.loop import worker
from rdagent.log.server.loop.api import loop
from rdagent.log.server.loop.postgres import postgres_sql
from rdagent.log.server.loop.search import Study
from rdagent.log.server.loop.store import Conflict, Store
from rdagent.log.server.pilot import analytics, paper, records, retrieval, scheduler, validation
from rdagent.log.server.pilot.api import pilot
from rdagent.log.server.team import models
from rdagent.log.server.team.plans import ResearchError

URL = "/studio/pilot"


@pytest.fixture(autouse=True)
def isolate(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("POSTGRES_DSN", "REDIS_URL", "LANGFUSE", "EMBED_KEY", "RERANK_KEY", "PRICE_PER_MILLION"):
        monkeypatch.delenv("ALPHALAB_" + key, raising=False)


@pytest.fixture
def panel() -> pd.DataFrame:
    rng = np.random.default_rng(125)
    return pd.DataFrame(
        12 * np.exp(rng.normal(0, 0.018, (400, 15)).cumsum(axis=0)),
        index=pd.bdate_range("2020-01-01", periods=400),
        columns=[f"X{i}" for i in range(15)],
    )


@pytest.fixture
def store(tmp_path: Path, panel: pd.DataFrame) -> Store:
    store_panel(tmp_path, panel, datetime.now(UTC), "csi300", "fixture")
    return Store(tmp_path)


def run(store: Store, **kwargs: object) -> dict:
    sid = json.loads((store.root / "csi300.json").read_bytes())["id"]
    body = dict(
        question="20日动量持有5日",
        rounds=2,
        objective="rank_ic",
        approval=False,
        mode="rules",
        universe="csi300",
        snapshot=sid,
    )
    q = Study.model_validate(body | kwargs)
    j = store.create(q, "mock" if q.mode == "model" else None)
    worker.run(store, j["id"], {"model": "mock"} if q.mode == "model" else None)
    return store.get(j["id"])


def config(j: dict, **kwargs: object) -> paper.Account:
    return paper.Account.model_validate(
        dict(job=j["id"], capital=100000, size=3, fee_bps=10, slip_bps=5, limit_pct=10, stop_pct=60, start="replay")
        | kwargs
    )


def test_ledger_balance_timing_and_duplicates(store: Store, panel: pd.DataFrame) -> None:
    j = run(store)
    a = paper.open_account(store, config(j))
    cmd = paper.Command(action="advance", sessions=1, revision=1)
    first = paper.operate(store, a["id"], cmd)
    assert first["asof"] == str(panel.index[301].date()) and first["order_count"] == 3
    assert all(o["units"] % 100 == 0 and o["date"] == first["asof"] for o in first["orders"])
    assert first["cash"] >= 0 and first["curve"][-1]["equity"] < 100000
    assert first["curve"][-1]["equity"] == pytest.approx(
        first["cash"] + sum(p["mark"] * p["units"] for p in first["positions"].values())
    )
    with pytest.raises(Conflict):
        paper.operate(store, a["id"], cmd)
    stopped = paper.operate(store, a["id"], paper.Command(action="pause", revision=2))
    assert stopped["positions"] == first["positions"]
    with pytest.raises(Conflict):
        paper.operate(store, a["id"], paper.Command(action="advance", revision=3))


def test_split_replay_and_risk(store: Store, panel: pd.DataFrame) -> None:
    j = run(store)
    first = paper.open_account(store, config(j))
    other = paper.open_account(store, config(j))
    paper.advance(first, panel, 20)
    paper.advance(other, panel, 7)
    paper.advance(other, panel, 13)
    assert first["curve"] == other["curve"] and first["orders"] == other["orders"]
    risk = paper.open_account(store, config(j, stop_pct=5))
    reduced = panel.copy()
    reduced.iloc[302:] *= 0.5
    paper.advance(risk, reduced, 10)
    assert risk["status"] == "paused" and risk["alerts"] and risk["positions"]


def test_forward_and_sync(store: Store, panel: pd.DataFrame) -> None:
    j = run(store)
    account = paper.open_account(store, config(j, start="forward"))
    assert account["remaining"] == 0
    extended = panel.copy()
    extended.loc[panel.index[-1] + timedelta(days=1)] = panel.iloc[-1] * 1.001
    latest = store_panel(store.root, extended, datetime.now(UTC), "csi300", "fixture")
    result = paper.operate(store, account["id"], paper.Command(action="sync", revision=1), latest["id"])
    assert result["order_count"] == 3 and result["snapshot"] == latest["id"]
    extended.iloc[-1] *= 3
    extended.loc[extended.index[-1] + timedelta(days=1)] = extended.iloc[-1]
    changed = store_panel(store.root, extended, datetime.now(UTC), "csi300", "fixture")
    with pytest.raises(Conflict, match="复权"):
        paper.operate(store, account["id"], paper.Command(action="sync", revision=2), changed["id"])


@pytest.mark.parametrize(
    ("price", "side", "blocked"), [(np.nan, "buy", True), (11, "buy", True), (9, "sell", True), (9, "buy", False)]
)
def test_fills(price: float, side: str, blocked: bool) -> None:
    assert bool(paper.tradable(price, 10, side, 10)) == blocked


def test_asymmetric_close_fees_and_budget() -> None:
    cfg = config(dict(id="a" * 32), fee_bps=2.5, sell_fee_bps=80, min_fee=5, slip_bps=0)
    state = dict(config=cfg.model_dump(), positions={}, cash=10000, fees=0, blocked=0, order_count=0, orders=[])
    quote = pd.Series({"A": 10.0})
    paper.transact(state, "2026-01-01", "A", "buy", quote, quote, 1004)
    assert state["blocked"] == 1 and state["fees"] == 0 and state["cash"] == 10000
    paper.transact(state, "2026-01-02", "A", "buy", quote, quote, 1005)
    assert state["positions"]["A"]["cost"] == pytest.approx(10.05)
    paper.transact(state, "2026-01-03", "A", "sell", quote, quote, 0)
    assert [o["fee"] for o in state["orders"]] == [0, 5, 8]
    assert state["cash"] == 9987 and state["fees"] == 13
    assert state["orders"][-1]["realized"] == pytest.approx(-13)


def test_memory_has_no_holdout(store: Store) -> None:
    job = run(store)
    store.update(job["id"], lambda j: j["test"].update(hidden="NO_FUTURE"))
    hits = retrieval.search(store, retrieval.Search(text="动量", kind="research"))
    assert len(hits) == 2 and "NO_FUTURE" not in json.dumps(hits)
    assert not retrieval.history(store, "0" * 64)
    assert all(h["kind"] == "code" for h in retrieval.search(store, retrieval.Search(text="momentum", kind="code")))


def test_documents_enable_retrieval_and_exploration(store: Store) -> None:
    note = retrieval.Document(title="动量检验", kind="reference", text="动量可以考虑加入收益偏度作为对照。")
    item = retrieval.add_document(store, note)
    with pytest.raises(Conflict):
        retrieval.add_document(store, note)
    result = run(store, explore=True, rag=True)
    assert result["status"] == "completed" and result["references"][0]["id"] == item["id"]
    assert result["rows"][1]["plan"]["ideas"][1]["factor"] == "skew"
    records.change(store, "doc", item | {"enabled": False}, 1)
    assert not retrieval.search(store, retrieval.Search(text="动量", kind="reference"))


def test_hybrid_ranking_and_missing_settings(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    for n in (1, 2):
        retrieval.add_document(store, retrieval.Document(title=str(n), kind="reference", text=f"低波动资料{n}"))
    req = retrieval.Search(text="波动", remote=True)
    with pytest.raises(ResearchError):
        retrieval.search(store, req)
    monkeypatch.setattr(retrieval, "configured", lambda _: True)

    def mock(prefix: str, payload: dict) -> dict:
        if prefix == "EMBED":
            return {"data": [dict(index=i, embedding=[1, i]) for i in range(len(payload["input"]))]}
        return {"results": [{"index": 0, "relevance_score": 0.2}, {"index": 1, "relevance_score": 0.8}]}

    monkeypatch.setattr(retrieval, "post", mock)
    hits = retrieval.search(store, req)
    assert hits[0]["score"] == 0.8 and "rerank" in hits[0]["method"]


def test_single_planner_and_statistics(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(_: dict, usage: Callable) -> Callable:
        def respond(role: str, _payload: dict) -> dict:
            assert role == "planner"
            usage(21)
            return {"ideas": [dict(factor="momentum", lookback=20)], "horizon": 5}

        return respond

    monkeypatch.setattr(models, "client", fake)
    j = run(store, mode="model", strategy="single")
    assert j["status"] == "completed" and j["calls"] == 1
    stats = analytics.evaluation(store)["single"]
    assert stats["tokens"] == 21 and stats["first"] == 2 and stats["retried"] == 0


def test_diagnostics_exclude_holdout(store: Store, panel: pd.DataFrame, monkeypatch: pytest.MonkeyPatch) -> None:
    job = run(store)
    result = validation.walk_forward(store, job)
    assert len(result) == 3 and result[-1]["end"] < job["test"]["start"]
    changed = paper.prices(store, job["query"]["snapshot"])
    changed.iloc[300:] = np.nan
    monkeypatch.setattr(validation, "prices", lambda *_: changed)
    assert validation.walk_forward(store, job) == result


def test_schedule_skips_and_runs_once(store: Store, panel: pd.DataFrame, monkeypatch: pytest.MonkeyPatch) -> None:
    job = run(store)
    template = scheduler.create(store, scheduler.Schedule(job=job["id"], time="16:00"))
    monkeypatch.setattr(worker, "schedule", lambda db, j, settings: worker.run(db, j["id"]))
    app = Flask("scheduling")
    app.config["ALPHALAB_ROOT"] = store.root
    with app.app_context():
        day = datetime(2025, 1, 6, 17, tzinfo=UTC)
        scheduler.tick(store, day)
        assert records.find(store, "schedule", template["id"])["latest"] is None
        store_panel(store.root, panel * 2, datetime.now(UTC), "csi300", "fixture")
        scheduler.tick(store, day + timedelta(days=1))
        scheduler.tick(store, day + timedelta(days=1))
        latest = records.find(store, "schedule", template["id"])["latest"]
        assert store.get(latest)["status"] == "completed" and len(store.recent()) == 2


def test_dashboard_api_and_files(store: Store) -> None:
    job = run(store)
    app = Flask("pilot")
    app.config["ALPHALAB_ROOT"] = store.root
    app.register_blueprint(loop)
    app.register_blueprint(pilot)
    app.extensions["alphalab_loop"] = store
    c = app.test_client()
    assert c.get(URL).get_json()["jobs"][0]["id"] == job["id"]
    assert c.post(URL + "/accounts", json={"job": job["id"]}).status_code == 400
    response = c.post(URL + "/accounts", json=config(job).model_dump())
    assert response.status_code == 201
    path = URL + "/accounts/" + response.get_json()["id"]
    assert c.post(path, json=dict(action="advance", revision=1, sessions=2)).status_code == 200
    assert c.get(path).get_json()["remaining"] == 97
    assert (
        c.post(
            URL + "/documents", data={"file": (io.BytesIO(b"momentum notes"), "notes.md"), "kind": "reference"}
        ).status_code
        == 201
    )
    assert c.post(URL + "/search", json={"text": "momentum", "kind": "reference"}).get_json()[0]["title"] == "notes.md"
    with pytest.raises(ResearchError):
        retrieval.document_text("a.exe", b"abc")


def test_postgres_path_conversion() -> None:
    sql = postgres_sql(
        "SELECT json_extract(data,'$.query.snapshot'),json_array_length(json_extract(data,'$.rows')) WHERE id=?"
    )
    assert "jsonb_array_length" in sql and "{query,snapshot}" in sql and "id=%s" in sql


def test_hybrid_mode_never_leaves_rules(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(retrieval, "post", lambda *args: pytest.fail("Unexpected remote retrieval"))
    failed = run(store, rag=True, hybrid=True)
    assert failed["status"] == "failed" and failed["calls"] == 0


def test_auto_monitor_advances_once(store: Store, panel: pd.DataFrame) -> None:
    job = run(store)
    account = paper.open_account(store, config(job, start="forward", auto=True))
    panel.loc[panel.index[-1] + timedelta(days=1)] = panel.iloc[-1] * 1.002
    store_panel(store.root, panel, datetime.now(UTC), "csi300", "fixture")
    app = Flask("monitor")
    app.config["ALPHALAB_ROOT"] = store.root
    with app.app_context():
        scheduler.tick(store, scheduler.local_time())
        scheduler.tick(store, scheduler.local_time())
    refreshed = records.find(store, "account", account["id"])
    assert refreshed["revision"] == 2 and len(refreshed["curve"]) == 2


def test_multi_agent_counterproposal_with_citations(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    from rdagent.log.server.team.codegen import expression
    from rdagent.log.server.team.plans import Plan

    retrieval.add_document(store, retrieval.Document(title="动量", kind="reference", text="动量与低波动"))
    roles = []

    def fake(_: dict, usage: Callable) -> Callable:
        def respond(role: str, payload: dict) -> dict:
            assert payload["untrusted_references"][0]["text"] == "动量与低波动"
            assert "test" not in payload
            roles.append(role)
            usage(7)
            if role == "planner":
                return {"ideas": [dict(factor="momentum", lookback=20)], "horizon": 5}
            if role == "hypothesis":
                return {"index": 0, "note": "检验组合因子"}
            if role == "coder":
                if roles.count("coder") == 1:
                    return {"expressions": ["close.shift(-2)"]}
                plan = Plan.model_validate(payload["plan"])
                return {"expressions": [expression(i) for i in plan.ideas]}
            return {"action": "accept", "note": "ok"}

        return respond

    monkeypatch.setattr(models, "client", fake)
    j = run(store, mode="model", explore=True, rag=True)
    assert j["status"] == "completed" and roles.count("hypothesis") == 1
    stats = analytics.evaluation(store)["team"]
    assert stats["first"] == 1 and stats["repaired"] == 1 and stats["tokens"] == 49


def test_account_trash_restore_and_purge(store: Store) -> None:
    job = run(store)
    app = Flask("accounts")
    app.config["ALPHALAB_ROOT"] = store.root
    app.register_blueprint(pilot)
    app.extensions["alphalab_loop"] = store
    client = app.test_client()
    url = URL + "/accounts/manage"
    book = paper.open_account(store, config(job))
    book = paper.operate(store, book["id"], paper.Command(action="advance", revision=1))
    detail = URL + "/accounts/" + book["id"]
    target = dict(id=book["id"], revision=2)
    body = dict(action="trash", targets=[target], confirm=True)
    assert client.post(url, json=body | dict(confirm=False)).status_code == 400
    assert client.post(url, json=body | dict(action="purge", permanent=True)).status_code == 409
    assert client.post(url, json=body | dict(targets=[target, target])).status_code == 422
    assert client.post(url, json=body).status_code == 200
    index = client.get(URL).get_json()
    assert not index["accounts"] and index["trash"][0]["held"] == len(book["positions"])
    assert client.get(detail).status_code == 422
    assert client.post(url, json=body).status_code == 409
    target["revision"] = 3
    assert client.post(url, json=body | dict(action="restore")).status_code == 200
    restored = client.get(detail).get_json()
    assert restored["status"] == "paused" and restored["revision"] == 4
    for key in ["orders", "positions", "curve", "cash", "fees"]:
        assert restored[key] == book[key]
    target["revision"] = 4
    assert client.post(url, json=body).status_code == 200
    target["revision"] = 5
    assert client.post(url, json=body | dict(action="purge")).status_code == 422
    assert client.post(url, json=body | dict(action="purge", permanent=True)).status_code == 200
    assert not client.get(URL).get_json()["trash"]
    assert client.post(url, json=body | dict(action="restore")).status_code == 409
    assert store.get(job["id"])["status"] == "completed"


def test_management_is_atomic(store: Store) -> None:
    from rdagent.log.server.pilot import accounts

    job = run(store)
    first = paper.open_account(store, config(job))
    second = paper.open_account(store, config(job))
    paper.operate(store, second["id"], paper.Command(action="archive", revision=1))
    targets = [dict(id=first["id"], revision=1), dict(id=second["id"], revision=1)]
    with pytest.raises(Conflict):
        accounts.manage(store, accounts.Manage(action="trash", targets=targets, confirm=True))
    assert len(records.recent(store, "account")) == 2 and not records.recent(store, "account_trash")
    targets[1]["revision"] = 2
    records.add(
        store,
        "picks_simulation",
        dict(run=first["id"], result=dict(account=first["id"]), status="completed"),
        uid="latest",
    )
    task = records.add(store, "picks_review", dict(account=first["id"], status="running"), uid="latest")
    with pytest.raises(Conflict):
        accounts.manage(store, accounts.Manage(action="trash", targets=targets, confirm=True))
    records.change(store, "picks_review", task | dict(status="completed"), 1)
    accounts.manage(store, accounts.Manage(action="trash", targets=targets, confirm=True))
    assert not records.recent(store, "account")
    assert records.find(store, "picks_simulation", "latest")["result"] == dict(removed="trash")
    for t in targets:
        t["revision"] += 1
    accounts.manage(store, accounts.Manage(action="restore", targets=targets, confirm=True))
    assert records.find(store, "account", second["id"])["status"] == "archived"
    assert records.find(store, "picks_simulation", "latest")["result"] == dict(account=first["id"])
