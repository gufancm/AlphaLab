"""V5 Studio endpoints. All mutations require an explicit POST and validated input."""

import json
import os
from typing import TypeVar

from flask import Blueprint, Response, jsonify, request
from pydantic import Field, ValidationError

from rdagent.log.server.lab_api import current_snapshot
from rdagent.log.server.loop.api import database
from rdagent.log.server.loop.store import Conflict, Store
from rdagent.log.server.screener.evidence import index_history
from rdagent.log.server.team.plans import Contract, ResearchError

from . import accounts, analytics, paper, records, retrieval, scheduler, spot, validation

pilot = Blueprint("pilot", __name__, url_prefix="/studio/pilot")
T = TypeVar("T", bound=Contract)


class Toggle(Contract):
    revision: int = Field(ge=1)
    enabled: bool


def parse(schema: type[T]) -> T:
    request.max_content_length = 300000
    return schema.model_validate(request.get_json(silent=True))


@pilot.errorhandler(ResearchError)
def error(exc: ResearchError) -> tuple[Response, int]:
    return jsonify(error=str(exc)), 409 if isinstance(exc, Conflict) else 422


@pilot.errorhandler(ValidationError)
def invalid(_: ValidationError) -> tuple[Response, int]:
    return jsonify(error="请检查参数、数据范围和记录编号。"), 400


def finished(store: Store) -> list[dict]:
    with store.connection() as db:
        jobs = [
            json.loads(row[0])
            for row in db.execute(
                """SELECT data FROM jobs WHERE json_extract(data,'$.status')='completed'
                ORDER BY updated DESC LIMIT 50"""
            )
        ]
    return [
        dict(
            id=j["id"],
            question=j["query"]["question"],
            mode=j["query"]["mode"],
            created=j["created"],
            label=j["rows"][j["best"] - 1]["label"],
            universe=j["query"]["universe"],
            best=j["best"],
        )
        for j in jobs
    ]


@pilot.get("")
def index() -> Response:
    store = database()
    available, trash = accounts.summaries(store)
    docs = [
        {k: d[k] for k in ("id", "title", "kind", "enabled", "revision")} for d in records.recent(store, "doc", 200)
    ]
    plans = records.recent(store, "schedule")
    for item in plans:
        if item["latest"]:
            item["status"] = store.get(item["latest"])["status"]
    return jsonify(
        accounts=available,
        trash=trash,
        docs=docs,
        jobs=finished(store),
        schedules=plans,
        evaluation=analytics.evaluation(store),
        db="PostgreSQL" if store.dsn else "SQLite",
        queue="Celery" if os.getenv("ALPHALAB_REDIS_URL") else "ThreadPool",
        embed=retrieval.configured("EMBED"),
        rerank=retrieval.configured("RERANK"),
    )


@pilot.get("/accounts/<uid>")
def detail(uid: str) -> Response:
    book = records.find(database(), "account", uid)
    if request.args.get("estimate") != "1":
        return jsonify(book)
    group = (book.get("selection") or {}).get("group")
    store = database()
    history = index_history(store.root)
    if not group:
        return jsonify(spot.valuation(book, history=history))
    books = accounts.group_books(store, group, book)
    codes = sorted({code for b in books.values() for code in b["positions"]})
    ticks = {}
    if codes and spot.session(spot.clock()):
        try:
            spot.check_day(book["asof"])
            ticks = spot.quotes([*codes, "SH000300"])
        except ResearchError:
            pass
    summaries = []
    selected = book
    for arm in ("A", "B", "C"):
        if arm not in books:
            continue
        item = books[arm]
        marked = spot.valuation(item, ticks if item["asof"] == book["asof"] else {}, history=history)
        if item["id"] == uid:
            selected = marked
        summaries.append(
            dict(
                arm=arm,
                id=item["id"],
                asof=item["asof"],
                status=item["status"],
                held=len(item["positions"]),
                equity=marked["estimate"]["equity"],
                note=marked["estimate"]["note"],
                capital=item["config"]["capital"],
                fees=item["fees"],
                max_dd=max(row["drawdown"] for row in item["curve"]),
                exits=sum(o["side"] == "sell" for o in item["orders"]),
            )
        )
    return jsonify(selected | dict(comparison=summaries))


@pilot.post("/accounts/manage")
def manage_accounts() -> Response:
    form = parse(accounts.Manage)
    accounts.manage(database(), form)
    return jsonify(action=form.action, count=len(form.targets))


@pilot.post("/accounts")
def open_book() -> tuple[Response, int]:
    req = parse(paper.Account)
    store = database()
    snapshot = current_snapshot(store.get(req.job)["query"]["universe"])
    return jsonify(paper.open_account(store, req, snapshot["id"] if snapshot else None)), 201


@pilot.post("/accounts/<uid>")
def update_book(uid: str) -> Response:
    cmd = parse(paper.Command)
    store = database()
    snapshot = current_snapshot(records.find(store, "account", uid)["universe"])
    return jsonify(paper.operate(store, uid, cmd, snapshot["id"] if snapshot else None))


@pilot.get("/validation/<uid>")
def validate(uid: str) -> Response:
    store = database()
    return jsonify(validation.walk_forward(store, store.get(uid)))


@pilot.post("/documents")
def upload() -> tuple[Response, int]:
    if request.mimetype == "multipart/form-data":
        request.max_content_length = 3_100_000
        file = request.files.get("file")
        if not file:
            raise ResearchError("请选择有效文档。")
        text = retrieval.document_text(file.filename or "", file.read(3_000_001))
        doc = retrieval.Document(
            title=request.form.get("title") or file.filename, kind=request.form.get("kind"), text=text
        )
    else:
        doc = parse(retrieval.Document)
    return jsonify(retrieval.add_document(database(), doc)), 201


@pilot.post("/documents/<uid>")
def toggle(uid: str) -> Response:
    cmd = parse(Toggle)
    store = database()
    item = records.find(store, "doc", uid)
    item["enabled"] = cmd.enabled
    return jsonify(records.change(store, "doc", item, cmd.revision))


@pilot.post("/search")
def search() -> Response:
    return jsonify(retrieval.search(database(), parse(retrieval.Search)))


@pilot.post("/schedules")
def schedule() -> tuple[Response, int]:
    return jsonify(scheduler.create(database(), parse(scheduler.Schedule))), 201


@pilot.post("/schedules/<uid>")
def update_schedule(uid: str) -> Response:
    cmd = parse(scheduler.ScheduleAction)
    store = database()
    item = records.find(store, "schedule", uid)
    if item["revision"] != cmd.revision:
        raise Conflict("计划已更新。请刷新后重试。")
    if cmd.action == "run":
        return jsonify(scheduler.trigger(store, item, scheduler.local_time().date().isoformat(), manual=True))
    return jsonify(records.change(store, "schedule", item | {"enabled": cmd.action == "enable"}, cmd.revision))
