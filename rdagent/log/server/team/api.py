"""Research team API. Model invocation is opt-in per run, never on page load or replay."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from flask import Blueprint, Response, jsonify, request
from pydantic import ValidationError

from rdagent.log.server.lab_api import current_snapshot, lab_root
from rdagent.log.server.lab_market import atomic_write, load_close

from . import models
from .codegen import expression
from .graph import evaluate, run_team
from .plans import Plan, Request, ResearchError

team = Blueprint("team", __name__, url_prefix="/studio/team")


def _folder() -> Path:
    return lab_root() / "team"


def _saved(uid: str) -> dict:
    if not isinstance(uid, str) or not re.fullmatch("[a-f0-9]{32}", uid):
        raise ResearchError("无效的报告编号。")
    path = _folder() / f"{uid}.json"
    if not path.is_file():
        raise ResearchError("报告不存在。")
    return json.loads(path.read_bytes())


@team.errorhandler(ResearchError)
def handle_error(exc: ResearchError) -> tuple[Response, int]:
    return jsonify(error=str(exc)), 422


@team.get("")
def overview() -> Response:
    recent = sorted(_folder().glob("*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    history = []
    for p in recent[:20]:
        item = _saved(p.stem)
        history.append({key: item[key] for key in ("id", "question", "mode", "decision", "created")})
    settings = models.config()
    return jsonify(
        model=settings["model"] if settings else None,
        history=history,
        snapshots=[s for u in ("csi300", "sample16") if (s := current_snapshot(u))],
    )


@team.get("/<uid>")
def report(uid: str) -> Response:
    return jsonify(_saved(uid))


@team.post("/runs")
def run() -> tuple[Response, int]:
    request.max_content_length = 8192
    try:
        query = Request.model_validate(request.get_json(silent=True))
    except ValidationError:
        return jsonify(error="请检查问题长度、股票池、快照与研究模式。"), 400
    snapshot = current_snapshot(query.universe)
    if not snapshot or query.snapshot != snapshot["id"]:
        return jsonify(error="行情快照不存在或已更新。请刷新页面。"), 409
    settings = models.config() if query.mode == "model" else None
    if query.mode == "model" and not settings:
        raise ResearchError("未配置模型 API。请在左侧模型设置中填写。")
    try:
        prices = load_close(lab_root(), snapshot["id"])
    except (FileNotFoundError, ValueError):
        return jsonify(error="行情快照缺失或校验失败。"), 409
    result = run_team(query, prices, models.client(settings) if settings else None)
    uid = uuid4().hex
    result.update(
        id=uid,
        created=datetime.now(UTC).isoformat(timespec="seconds"),
        snapshot=snapshot,
        model=settings["model"] if settings else None,
    )
    atomic_write(_folder() / f"{uid}.json", json.dumps(result, allow_nan=False).encode())
    return jsonify(result), 201


@team.post("/<uid>/verify")
def verify(uid: str) -> Response:
    """Re-evaluate the stored plan without re-sending a question or executing the saved script."""
    saved = _saved(uid)
    if saved["decision"] != "completed":
        raise ResearchError("未通过审查的报告无法复核。")
    try:
        panel = load_close(lab_root(), saved["snapshot"]["id"])
        plan = Plan.model_validate(saved["plan"])
    except (ValueError, FileNotFoundError) as exc:
        raise ResearchError("原始行情或研究参数不可用。") from exc
    new = evaluate(plan, [expression(idea) for idea in plan.ideas], panel)
    same = {key: saved.get(key) == new.get(key) for key in ("results", "source", "checks")}
    return jsonify(match=all(same.values()), details=same)
