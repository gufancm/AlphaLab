"""Experiment submission, optimistic controls and server-sent checkpoints."""

import threading
import time
from collections.abc import Iterator

from flask import Blueprint, Response, current_app, jsonify, request
from pydantic import ValidationError

from rdagent.log.server.lab_api import current_snapshot, lab_root
from rdagent.log.server.pilot.retrieval import configured
from rdagent.log.server.team import models
from rdagent.log.server.team.graph import plan_query
from rdagent.log.server.team.plans import ResearchError

from . import sandbox, worker
from .search import Action, Study, prepare
from .store import ACTIVE, Conflict, Store, encode

loop = Blueprint("loop", __name__, url_prefix="/studio/loop")
LOCK = threading.Lock()


def database() -> Store:
    with LOCK:
        if "alphalab_loop" not in current_app.extensions:
            current_app.extensions["alphalab_loop"] = Store(lab_root())
        return current_app.extensions["alphalab_loop"]


@loop.errorhandler(ResearchError)
def error(exc: ResearchError) -> tuple[Response, int]:
    return jsonify(error=str(exc)), 409 if isinstance(exc, Conflict) else 422


@loop.get("")
def overview() -> Response:
    settings = models.config()
    return jsonify(
        history=database().recent(),
        docker=sandbox.enabled(),
        embed=configured("EMBED"),
        model=settings["model"] if settings else None,
        snapshots=[s for u in ("csi300", "sample16") if (s := current_snapshot(u))],
    )


def check(query: Study) -> dict | None:
    if query.engine == "docker" and not sandbox.enabled():
        raise ResearchError("未启用 Docker 复核。")
    if query.hybrid and not configured("EMBED"):
        raise ResearchError("请先配置向量服务。")
    if query.mode == "rules":
        return None
    settings = models.config()
    if not settings:
        raise ResearchError("尚未配置模型 API。")
    return settings


@loop.post("/runs")
def create() -> tuple[Response, int]:
    request.max_content_length = 8192
    try:
        query = Study.model_validate(request.get_json(silent=True))
    except ValidationError:
        return jsonify(error="请检查研究问题、轮数、目标和快照。"), 400
    snapshot = current_snapshot(query.universe)
    if not snapshot or snapshot["id"] != query.snapshot:
        raise Conflict("快照已更新或不存在。请刷新配置。")
    question = prepare(query)
    settings = check(query)
    if query.mode == "rules":
        plan_query(question, None)
    db = database()
    job = db.create(query, settings["model"] if settings else None)
    worker.schedule(db, job, settings)
    return jsonify(job), 202


@loop.get("/<uid>")
def detail(uid: str) -> Response:
    return jsonify(database().get(uid))


@loop.post("/<uid>/control")
def control(uid: str) -> Response:
    request.max_content_length = 2048
    try:
        action = Action.model_validate(request.get_json(silent=True))
    except ValidationError:
        return jsonify(error="请检查操作与回看天数。"), 400
    db = database()
    settings = None
    if action.action == "continue":
        item = db.get(uid)
        settings = check(Study.model_validate(item["query"]))
        if settings and settings["model"] != item["model"]:
            raise Conflict("模型已变更。请恢复原模型或新建任务。")
    job = db.control(uid, action)
    if job["status"] == "queued":
        worker.schedule(db, job, settings)
    return jsonify(job)


@loop.get("/<uid>/events")
def events(uid: str) -> Response:
    db = database()
    first = db.get(uid)

    def stream() -> Iterator[str]:
        revision = -1
        item = first
        for tick in range(240):
            if item["revision"] != revision:
                revision = item["revision"]
                yield f"id: {revision}\ndata: {encode(item)}\n\n"
            elif tick % 40 == 0:
                yield ": keepalive\n\n"
            if item["status"] not in ACTIVE:
                break
            time.sleep(0.25)
            item = db.get(uid)

    return Response(
        stream(), mimetype="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    )
