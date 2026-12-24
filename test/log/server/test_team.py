"""Contracts for V3. Every provider call is a controlled fixture; no external requests."""

import ast
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from flask import Flask

from rdagent.log.server import studio_llm
from rdagent.log.server.lab_market import store_panel
from rdagent.log.server.team import models
from rdagent.log.server.team.api import team
from rdagent.log.server.team.codegen import expression, interpret, validate_expression
from rdagent.log.server.team.graph import run_team
from rdagent.log.server.team.plans import Idea, Request, ResearchError, normalize, parse_offline

QUESTION = "沪深300中比较20日动量和10日反转对未来5日收益的预测能力"
PLAN = {"ideas": [{"factor": "momentum", "lookback": 20}], "horizon": 5}
VALID = {"expressions": ["close.pct_change(20, fill_method=None)"]}
ACCEPT = {"action": "accept", "note": "计划一致"}


@pytest.fixture
def panel() -> pd.DataFrame:
    rng = np.random.default_rng(4)
    return pd.DataFrame(
        rng.lognormal(2, 0.1, (220, 10)), index=pd.bdate_range("2023-01-01", periods=220), columns=list("ABCDEFGHIJ")
    )


def model_request() -> Request:
    return Request(question="20日动量未来5日", universe="csi300", mode="model", snapshot="0" * 64)


def test_offline_compare_and_download(panel: pd.DataFrame) -> None:
    query = Request(question=QUESTION, mode="rules", universe="csi300", snapshot="0" * 64)
    result = run_team(query, panel)
    assert result["decision"] == "completed"
    assert [row["label"] for row in result["results"]] == ["20 日动量", "10 日反转"]
    assert result["plan"]["horizon"] == 5
    assert [node.name for node in ast.parse(result["source"]).body if isinstance(node, ast.FunctionDef)] == [
        "factor_1",
        "factor_2",
    ]
    assert result["results"][0]["train"]["days"] == 154 - 20 - 6
    assert result["results"][0]["test"]["days"] == 66 - 6


@pytest.mark.parametrize(
    "text",
    [
        "未来5日收益",
        "研究20日动量",
        "成交量和20日动量未来5日",
        "200日动量未来5日",
        "沪深300未来5天",
        "10日动量未来0天",
        "20日反转未来5日和未来10日",
    ],
)
def test_incomplete_or_unsupported(text: str) -> None:
    with pytest.raises(ResearchError):
        parse_offline(normalize(text, "csi300"))


@pytest.mark.parametrize("factor", ["momentum", "reversal", "low_vol", "mean_gap", "drawdown"])
def test_generated_signal_uses_no_future_prices(factor: str, panel: pd.DataFrame) -> None:
    idea = Idea(factor=factor, lookback=12)
    actual = interpret(expression(idea), idea, panel)
    assert actual.iloc[:90].equals(interpret(expression(idea), idea, panel.iloc[:90]))


@pytest.mark.parametrize(
    "line",
    [
        "close.shift(-1)",
        "close.pct_change(10, fill_method=None)",
        "close.mean()",
        "close.__class__",
        "close\nprint(1)",
        "1 + 1",
        "close.pct_change(20, fill_method=None) # comment",
    ],
)
def test_reject_unapproved_syntax(line: str) -> None:
    with pytest.raises(ResearchError):
        validate_expression(line, Idea(factor="momentum", lookback=20))


def test_model_retry_routes_to_coder_without_prices(panel: pd.DataFrame) -> None:
    sent = []
    replies = iter([PLAN, VALID, {"action": "revise", "note": "check again"}, VALID, ACCEPT])

    def complete(role: str, payload: dict) -> dict:
        sent.append((role, payload))
        return next(replies)

    result = run_team(model_request(), panel, complete)
    assert result["decision"] == "completed" and result["attempts"] == 2
    assert [r for r, _ in sent] == ["planner", "coder", "reviewer", "coder", "reviewer"]
    assert sent[3][1]["review"] == "check again"
    assert "prices" not in json.dumps(sent)
    assert "question" not in sent[1][1]
    assert [s["engine"] for s in result["trace"]][-2:] == ["local", "local"]


def test_invalid_code_never_reaches_experiment(panel: pd.DataFrame) -> None:
    def bad(role: str, _: dict) -> dict:
        return PLAN if role == "planner" else {"expressions": ["close.shift(-1)"]}

    report = run_team(model_request(), panel, bad)
    assert report["attempts"] == 2 and report["decision"] == "blocked"
    assert "source" not in report and "results" not in report
    assert "shift" not in json.dumps(report)


def test_reviewer_veto(panel: pd.DataFrame) -> None:
    replies = iter([PLAN, VALID, {"action": "clarify", "note": "请确认评价周期"}])
    report = run_team(model_request(), panel, lambda *_: next(replies))
    assert report["decision"] == "blocked" and report["attempts"] == 1


def test_api_empty_model_config_and_local_replay(
    tmp_path: Path, panel: pd.DataFrame, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = Flask("team_test")
    app.register_blueprint(team)
    app.config["ALPHALAB_ROOT"] = tmp_path
    snapshot = store_panel(tmp_path, panel, datetime.now(UTC), "csi300", "fixture")
    client = app.test_client()
    url = "/studio/team"
    body = {"question": QUESTION, "mode": "rules", "universe": "csi300", "snapshot": snapshot["id"]}
    monkeypatch.setattr(models, "config", lambda: None)
    monkeypatch.setattr(models, "client", lambda *_: pytest.fail("unrequested provider call"))
    assert client.get(url).get_json()["model"] is None
    assert client.post(url + "/runs", json={**body, "mode": "model"}).status_code == 422
    assert client.post(url + "/runs", json={**body, "snapshot": "0" * 64}).status_code == 409
    assert client.post(url + "/runs", json={**body, "api_key": "x"}).status_code == 400
    result = client.post(url + "/runs", json=body).get_json()
    saved = url + "/" + result["id"]
    assert client.get(saved).get_json() == result
    assert client.post(saved + "/verify").get_json()["match"]
    assert client.get(url).get_json()["history"][0]["id"] == result["id"]


def test_model_adapter_redacts_errors_and_uses_saved_endpoint() -> None:
    settings = {"api_key": "dummy-not-secret", "model": "openai/demo", "base_url": "https://example.invalid/v1"}

    def provider(**params: object) -> SimpleNamespace:
        assert params["api_base"] == settings["base_url"] and params["num_retries"] == 0
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(PLAN)))])

    assert models.client(settings, provider)("planner", {}) == PLAN

    def fails(**_kwargs: object) -> None:
        raise RuntimeError(settings["api_key"])

    with pytest.raises(ResearchError) as caught:
        models.client(settings, fails)("planner", {})
    assert settings["api_key"] not in str(caught.value)


def test_english_prompts_and_ambiguous_horizons() -> None:
    text = normalize("Compare 20-day momentum and 10-day reversal over the next 5 days", "csi300")
    assert parse_offline(text).ideas == [Idea(factor="momentum", lookback=20), Idea(factor="reversal", lookback=10)]
    with pytest.raises(ResearchError):
        parse_offline("20日动量未来5日和10日收益")


def test_api_provider_orchestration_offline(
    tmp_path: Path, panel: pd.DataFrame, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = Flask("integration_team")
    app.register_blueprint(team)
    app.config["ALPHALAB_ROOT"] = tmp_path
    snapshot = store_panel(tmp_path, panel, datetime.now(UTC), "csi300", "fixture")
    client = app.test_client()
    settings = {"model": "mock/test", "api_key": "dummy-not-secret", "base_url": "https://example.invalid"}
    replies = iter([PLAN, VALID, ACCEPT])
    monkeypatch.setattr(models, "config", lambda: settings)
    monkeypatch.setattr(models, "client", lambda _: lambda *_: next(replies))
    body = model_request().model_dump()
    body["snapshot"] = snapshot["id"]
    result = client.post("/studio/team/runs", json=body)
    assert result.status_code == 201
    saved = result.get_json()
    assert saved["decision"] == "completed" and saved["mode"] == "model"
    assert settings["api_key"] not in json.dumps(saved)
    assert settings["base_url"] not in json.dumps(saved)
    assert client.post("/studio/team/" + saved["id"] + "/verify").get_json()["match"]


def test_direct_transport_scoped_to_exact_origin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(studio_llm, "_settings_path", tmp_path / "llm.json")
    form = dict(provider="openai_compatible", model="demo", base_url="https://host.invalid/v1", api_key="fake")
    assert not studio_llm.save(form)["current"]["direct"]
    result = studio_llm.save(form | dict(direct=True))
    assert result["current"]["direct"] and "fake" not in str(result["current"].get("direct"))
    settings = studio_llm.resolve()
    assert settings and settings["direct"]
    for base in (
        "https://host.invalid.other/v1",
        "https://host.invalid:8443/v1",
        "https://other.invalid",
        "http://host.invalid",
    ):
        assert not studio_llm.resolve(form | dict(base_url=base))["direct"]
    with pytest.raises(ValueError):
        studio_llm.save(form | dict(base_url="http://host.invalid", direct=True))
    with studio_llm.chat_options(settings, 120) as args:
        client = args["client"]
        assert client.max_retries == 0
        assert not client._client.trust_env
        assert not client._client.follow_redirects
    assert client.is_closed()
    studio_llm.save(form | dict(direct=False))
    assert not studio_llm.resolve()["direct"]
    with studio_llm.chat_options(studio_llm.resolve(), 45) as args:
        assert not args


def test_tls_failure_not_reported_as_upstream_http_error() -> None:
    class GatewayError(Exception):
        status_code = 500

    error = GatewayError("sensitive token")
    error.__cause__ = RuntimeError("SSL: UNEXPECTED_EOF_WHILE_READING")
    message = str(models.provider_error(error, 120))
    assert "TLS" in message and "500" not in message and "token" not in message
    assert "证书" in str(models.provider_error(RuntimeError("CERTIFICATE_VERIFY_FAILED"), 120))
    assert "HTTP 500" in str(models.provider_error(GatewayError("Internal Server Error"), 120))
