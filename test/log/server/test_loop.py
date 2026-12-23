"""End-to-end autonomous trials. No network, real credentials or Docker daemon required."""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from flask import Flask

from rdagent.log.server.lab_market import store_panel
from rdagent.log.server.loop import sandbox, worker
from rdagent.log.server.loop.api import loop
from rdagent.log.server.loop.experiment import FEE, measure, portfolio, samples
from rdagent.log.server.loop.search import Action, Study, prepare, propose
from rdagent.log.server.loop.store import Conflict, Store
from rdagent.log.server.team import models
from rdagent.log.server.team.plans import Plan, ResearchError

URL = "/studio/loop"


@pytest.fixture
def panel() -> pd.DataFrame:
    random = np.random.default_rng(76)
    prices = 100 * np.exp(random.normal(0, 0.015, size=(320, 12)).cumsum(axis=0))
    return pd.DataFrame(prices, index=pd.bdate_range("2022-01-01", periods=320), columns=list("abcdefghijkl"))


@pytest.fixture
def study(tmp_path: Path, panel: pd.DataFrame) -> Study:
    snapshot = store_panel(tmp_path, panel, datetime.now(UTC), "csi300", "fixture")
    return Study(
        question="20日动量持有5日",
        mode="rules",
        universe="csi300",
        snapshot=snapshot["id"],
        rounds=3,
        objective="ratio",
        approval=False,
    )


def test_search_and_memory(tmp_path: Path, study: Study) -> None:
    store = Store(tmp_path)
    for index in range(2):
        job = store.create(study, None)
        worker.run(store, job["id"])
        saved = store.get(job["id"])
        assert saved["status"] == "completed" and saved["previous"] == index
        assert saved["calls"] == 0 and len({row["lookback"] for row in saved["rows"]}) == 3
        assert bool(saved["rows"][0]["reused"]) == bool(index)
        best = max(saved["rows"], key=lambda row: row["metrics"]["ratio"])
        assert best["number"] == saved["best"] and best["metrics"]["end"] < saved["test"]["start"]
        assert sum(t["role"] == "validate" for t in saved["trace"]) == 1


def test_holdout_does_not_change_training(panel: pd.DataFrame) -> None:
    before, _ = samples(panel)
    changed = panel.copy()
    changed.iloc[240:] = changed.iloc[240:] * 7
    after, _ = samples(changed)
    plan = Plan.model_validate(
        {"ideas": [{"factor": "low_vol", "lookback": 20}, {"factor": "momentum", "lookback": 10}], "horizon": 5}
    )
    assert measure(plan, before, "rules") == measure(plan, after, "rules")


def test_timing_cost_and_missing_mark() -> None:
    close = pd.DataFrame(
        [[1] * 5, [100] * 5, [np.nan, 100, 100, 100, 100], [110, 100, 100, 100, 100]],
        index=pd.bdate_range("2022-01-01", periods=4),
    )
    signal = pd.DataFrame([[1, 0, 0, 0, 0]] * 4, index=close.index)
    result = portfolio(close, signal, 2)
    assert result["missing"] == 1 and result["trades"] == 1
    assert result["net"] == pytest.approx(1.1 * (1 - FEE) ** 2 - 1)
    assert len(result["curve"]) == 3


def test_approval_change_and_validation(tmp_path: Path, study: Study) -> None:
    store = Store(tmp_path)
    uid = store.create(study.model_copy(update={"approval": True, "rounds": 1}), None)["id"]
    worker.run(store, uid)
    draft = store.get(uid)
    assert draft["status"] == "approval" and not draft["rows"]
    edit = Action(action="continue", revision=draft["revision"], lookback=34)
    store.control(uid, edit)
    with pytest.raises(Conflict):
        store.control(uid, edit)
    worker.run(store, uid)
    waiting = store.get(uid)
    assert waiting["phase"] == "validate" and waiting["test"] is None
    assert waiting["rows"][0]["lookback"] == 34
    with pytest.raises(Conflict):
        store.control(uid, edit.model_copy(update={"revision": waiting["revision"]}))
    store.control(uid, Action(action="continue", revision=waiting["revision"]))
    worker.run(store, uid)
    completed = store.get(uid)
    assert completed["status"] == "completed" and completed["test"]
    with pytest.raises(Conflict):
        store.control(uid, Action(action="continue", revision=completed["revision"]))


def test_restart_pause_and_cancel(tmp_path: Path, study: Study) -> None:
    store = Store(tmp_path)
    uid = store.create(study, None)["id"]
    store.update(uid, worker.claim)
    restarted = Store(tmp_path)
    paused = restarted.get(uid)
    assert paused["status"] == "paused"
    queued = restarted.control(uid, Action(action="continue", revision=paused["revision"]))
    cancelled = restarted.control(uid, Action(action="cancel", revision=queued["revision"]))
    worker.run(restarted, uid)
    assert restarted.get(uid) == cancelled


def test_pause_mid_trial(tmp_path: Path, study: Study, monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store(tmp_path)
    uid = store.create(study, None)["id"]

    def pause(*a: object) -> dict:
        store.control(uid, Action(action="pause", revision=store.get(uid)["revision"]))
        return measure(*a)

    with monkeypatch.context() as patch:
        patch.setattr(worker, "measure", pause)
        worker.run(store, uid)
    job = store.get(uid)
    assert job["status"] == "paused" and len(job["rows"]) == 1
    store.control(uid, Action(action="continue", revision=job["revision"]))
    worker.run(store, uid)
    assert len(store.get(uid)["rows"]) == 3


def test_early_stop(tmp_path: Path, study: Study, monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store(tmp_path)
    uid = store.create(study.model_copy(update={"target": 0.5}), None)["id"]
    monkeypatch.setattr(worker, "measure", lambda *_: {"ratio": 0.6})
    worker.run(store, uid)
    job = store.get(uid)
    assert job["status"] == "completed" and len(job["rows"]) == 1 and job["test"]


def test_model_feedback_is_bounded(tmp_path: Path, study: Study, monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store(tmp_path)
    uid = store.create(study.model_copy(update={"mode": "model", "rounds": 2}), "fixture")["id"]
    calls = []

    def fixture(_: dict, usage: Callable) -> Callable:
        def send(role: str, payload: dict) -> dict:
            calls.append(role)
            usage(13)
            if role == "planner":
                return {"ideas": [{"factor": "momentum", "lookback": 20}], "horizon": 5}
            if role == "coder":
                n = payload["plan"]["ideas"][0]["lookback"]
                return {"expressions": [f"close.pct_change({n}, fill_method=None)"]}
            if role == "reviewer":
                return {"action": "accept", "note": "ok"}
            assert role == "optimizer" and len(payload["development"]) == 1
            assert not {"test", "curve", "snapshot", "question"}.intersection(payload)
            return {"lookback": payload["candidates"][0], "note": "shorter window"}

        return send

    monkeypatch.setattr(models, "client", fixture)
    worker.run(store, uid, {"model": "fixture", "api_key": "demo-key"})
    result = store.get(uid)
    assert result["status"] == "completed"
    assert calls == ["planner", "coder", "reviewer", "optimizer", "coder", "reviewer"]
    assert result["calls"] == 6 and result["tokens"] == 78 and "demo-key" not in json.dumps(result)


def test_api_controls_and_events(tmp_path: Path, study: Study, monkeypatch: pytest.MonkeyPatch) -> None:
    app = Flask("loop")
    app.config["ALPHALAB_ROOT"] = tmp_path
    app.register_blueprint(loop)
    client = app.test_client()
    monkeypatch.setattr(models, "config", lambda: None)
    monkeypatch.setattr(worker, "schedule", lambda db, job, settings: worker.run(db, job["id"], settings))
    monkeypatch.delenv("ALPHALAB_DOCKER_CHECK", raising=False)
    body = study.model_dump()
    for bad, code in [
        ({"mode": "model"}, 422),
        ({"engine": "docker"}, 422),
        ({"rounds": 9}, 400),
        ({"snapshot": "0" * 64}, 409),
        ({"question": "未知"}, 422),
        ({"target": 0}, 400),
        ({"api_key": "not-used"}, 400),
    ]:
        assert client.post(URL + "/runs", json=body | bad).status_code == code
    assert client.get(URL).get_json()["history"] == []
    response = client.post(URL + "/runs", json=body | {"approval": True})
    assert response.status_code == 202
    path = URL + "/" + response.get_json()["id"]
    job = client.get(path).get_json()
    stream = client.get(path + "/events")
    assert stream.mimetype == "text/event-stream" and b'"status":"approval"' in stream.data
    assert client.post(path + "/control", json={"revision": 0, "action": "continue"}).status_code == 409
    assert (
        client.post(path + "/control", json={"revision": job["revision"], "action": "cancel"}).get_json()["status"]
        == "cancelled"
    )


def test_docker_is_explicit_readonly_and_checks_result(monkeypatch: pytest.MonkeyPatch, panel: pd.DataFrame) -> None:
    monkeypatch.setenv("ALPHALAB_DOCKER_CHECK", "1")

    def fake(args: list[str], **kwargs: object) -> SimpleNamespace:
        assert {"--read-only", "--network=none", "--cap-drop=ALL", "--pull=never"} <= set(args)
        assert "-v" not in args and kwargs["timeout"] == 35
        return SimpleNamespace(stdout=b"[[1]]")

    monkeypatch.setattr(sandbox.subprocess, "run", fake)
    with pytest.raises(ResearchError, match="不一致"):
        sandbox.check_in_container("", panel, panel.notna(), panel)


@pytest.mark.parametrize("question", ["20日动量未来5日最多6轮", "沪深300的年报和市值", "20日动量未来5日 Rank IC"])
def test_conflicts(study: Study, question: str) -> None:
    with pytest.raises(ResearchError):
        prepare(study.model_copy(update={"question": question}))


def test_history_can_nominate_a_better_comparable_window() -> None:
    seed = Plan.model_validate({"ideas": [{"factor": "momentum", "lookback": 20}], "horizon": 5})
    rows = [dict(lookback=20, metrics={"ratio": 0.7})]
    prior = {37: {"ratio": 1.2}, 5: {"ratio": 0.4}}
    assert propose(seed, rows, "ratio", None, prior).lookback == 37
    assert propose(seed, rows, "ratio", None, {}).lookback == 10


def test_api_failure_keeps_checkpoint_and_redacts_details(
    tmp_path: Path, study: Study, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store(tmp_path)
    uid = store.create(study.model_copy(update={"mode": "model"}), "fixture")["id"]

    def rejected(*_: object) -> None:
        raise RuntimeError("private secret")

    monkeypatch.setattr(models, "client", lambda *a, **kw: rejected)
    worker.run(store, uid, {"model": "fixture"})
    job = store.get(uid)
    assert job["status"] == "failed" and job["calls"] == 1 and job["unknown"] == 1
    assert job["trace"][-1]["error"] == job["error"] and "private secret" not in json.dumps(job)


def test_default_period_and_budget(tmp_path: Path, study: Study) -> None:
    store = Store(tmp_path)
    query = study.model_copy(update={"question": "帮我研究沪深300的低波动策略。尝试优化收益回撤比。最多迭代3轮。"})
    uid = store.create(query, None)["id"]
    worker.run(store, uid)
    assert store.get(uid)["seed"] == {"ideas": [{"factor": "low_vol", "lookback": 20}], "horizon": 5}
