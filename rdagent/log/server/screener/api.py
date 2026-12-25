"""Studio routes for screening, dated evidence and a persistent watchlist."""

import re
from collections.abc import Callable
from datetime import date, datetime
from threading import Lock
from typing import Literal

from flask import Blueprint, Response, jsonify, request
from pydantic import Field, ValidationError

from rdagent.log.server.lab_api import current_snapshot, lab_root
from rdagent.log.server.lab_market import CN_TZ, load_close
from rdagent.log.server.lab_workflow import split_panel
from rdagent.log.server.loop.api import database
from rdagent.log.server.loop.store import Conflict
from rdagent.log.server.pilot import records
from rdagent.log.server.team.plans import Contract, ResearchError

from . import desk, headlines, selection, sources, tasks, updates
from .intent import Query, interpret
from .research import screen

picks = Blueprint("picks", __name__, url_prefix="/studio/picks")
selection_lock = Lock()


@picks.before_request
def limit() -> None:
    request.max_content_length = 4096


@picks.errorhandler(ResearchError)
def invalid(exc: ResearchError) -> tuple[Response, int]:
    return jsonify(error=str(exc)), 409 if isinstance(exc, Conflict) else 422


def panel(digest: str | None = None) -> tuple:
    snap = current_snapshot("csi300")
    if not snap:
        raise ResearchError("尚无沪深300快照。请先在左下角同步数据。完成后点“更新全部”。")
    if digest is not None and digest != snap["id"]:
        raise Conflict("行情已更新。请重新筛选。")
    try:
        close, active = split_panel(load_close(lab_root(), snap["id"]))
    except (OSError, ValueError):
        raise ResearchError("行情校验失败。请重新载入行情。") from None
    if close.empty or str(close.index[-1].date()) != snap["end"]:
        raise ResearchError("行情截止日不一致。")
    return snap, close, active


@picks.post("")
def candidates() -> Response:
    try:
        query = Query.model_validate(request.get_json(silent=True))
    except ValidationError:
        raise ResearchError("请输入250字以内的筛选条件。") from None
    snap, close, active = panel()
    end = snap["end"]
    strategy = interpret(query)
    data = sources.reports(lab_root(), end)
    if "quality" in strategy.factors and not data["rows"]:
        raise ResearchError("本期财报尚未载入。请先更新财报或去掉基本面条件。")
    result = screen.invoke(
        dict(
            root=lab_root(),
            close=close,
            active=active,
            end=end,
            strategy=strategy,
            reports=data,
            watch=[r["id"] for r in records.recent(database(), "watch", limit=500)],
        )
    )["result"]
    age = (datetime.now(CN_TZ).date() - date.fromisoformat(end)).days
    directory = [dict(symbol=k, name=data["rows"].get(k, {}).get("name", k)) for k in close.columns[active.iloc[-1]]]
    return jsonify(
        result
        | dict(
            snapshot=snap["id"],
            age=age,
            directory=directory,
            membership=snap.get("membership", end),
            quoteCount=int(close.iloc[-1].where(active.iloc[-1]).count()),
        )
    )


@picks.route("/updates", methods=["GET", "POST"])
def update_status() -> Response:
    root = lab_root()
    if request.method == "POST":
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or type(data.get("auto")) is not bool:
            raise ResearchError("请明确是否启用自动更新。")
        updates.config(root, data["auto"])
    return jsonify(updates.status(root))


@picks.post("/refresh/<kind>")
def refresh(kind: str) -> Response:
    if kind not in ("reports", "prices", "all") or request.get_json(silent=True) != {"confirm": True}:
        raise ResearchError("请明确选择要更新的数据。")
    root = lab_root()
    if kind == "all":
        updates.start(root)
        return jsonify(updates.status(root))
    # Legacy synchronous refresh endpoints also share the same writer lock.
    with updates.LOCK:
        if root in updates.STATES:
            raise Conflict("已有数据更新任务。请稍后重试。")
        updates.STATES[root] = "单项更新中"
    try:
        if kind == "reports":
            snap, close, active = panel()
            data = sources.refresh_reports(root, snap["end"], close.columns[active.iloc[-1]].tolist())
            return jsonify(count=len(data["rows"]))
        updates.local_base(root, current_snapshot("csi300") or {}, updates.daily.cutoff(datetime.now(CN_TZ)))
        return jsonify(ok=True)
    finally:
        with updates.LOCK:
            updates.STATES.pop(root, None)


@picks.get("/tasks/<channel>")
def task_status(channel: str) -> Response:
    return jsonify(task=tasks.latest(database(), channel))


@picks.post("/tasks/interpret")
def parse_screen() -> tuple[Response, int]:
    try:
        query = Query.model_validate(request.get_json(silent=True))
    except ValidationError:
        raise ResearchError("请输入250字以内的筛选条件。") from None

    def parse(_uid: str, progress: Callable[[str], None]) -> dict:
        progress("等待模型解析筛选条件" if query.ai else "解析筛选条件")
        return {"strategy": interpret(query).model_dump()}

    return jsonify(task=tasks.start(database(), "interpret", "model" if query.ai else "rules", parse)), 202


class ReviewRequest(Contract):
    account: str = Field(pattern=r"^[0-9a-f]{32}$")
    revision: int = Field(ge=1)
    confirm: Literal[True]


@picks.post("/tasks/review")
def review_positions() -> tuple[Response, int]:
    try:
        form = ReviewRequest.model_validate(request.get_json(silent=True))
    except ValidationError:
        raise ResearchError("请先选择模拟持仓。") from None
    store = database()
    book = records.find(store, "account", form.account)
    if not book.get("selection") or not book["positions"] or book["status"] != "active":
        raise ResearchError("请选择有持仓的活跃选股账户。")
    if book["revision"] != form.revision:
        raise Conflict("账户已有更新。请刷新后再试。")
    snap, close, active = panel(book["snapshot"])

    def run(uid: str, progress: Callable[[str], None]) -> dict:
        # The account may have moved to trash before this review acquired its task slot.
        if records.find(store, "account", form.account)["revision"] != form.revision:
            raise Conflict("账户已变化。未调用模型。")
        progress("更新持仓证据与 AI 卖出时机建议")
        result = desk.review(store.root, book, close, active)
        book["reviews"] = [*book.get("reviews", []), result | dict(run=uid)][-30:]
        records.change(store, "account", book, form.revision)
        return dict(account=book["id"])

    return jsonify(task=tasks.start(store, "review", "model", run, day=snap["end"], account=form.account)), 202


@picks.post("/manual")
def manual() -> tuple[Response, int]:
    try:
        form = selection.Manual.model_validate(request.get_json(silent=True))
    except ValidationError:
        raise ResearchError("请选择1至10只股票。检查手续费设置并确认模拟。") from None
    if updates.status(lab_root())["running"]:
        raise Conflict("请等待行情更新完成。")
    snap, _, active = panel(form.snapshot)
    book = selection.manual(database(), form, snap, active)
    return jsonify(id=book["id"]), 201


@picks.post("/styles/preview")
def preview_style() -> Response:
    """Rank local observations without making a model request or opening a ledger."""
    try:
        form = selection.BasketQuery.model_validate(request.get_json(silent=True))
    except ValidationError:
        raise ResearchError("请检查选股风格、数量、价格和手续费。") from None
    if form.mode != "v7" or form.style == "classic":
        raise ResearchError("请选择一种新的V7风格。")
    snap, close, active = panel(form.snapshot)
    pool, policy, _, _, _ = selection.candidates(lab_root(), form, snap, close, active)
    items = [
        {k: item[k] for k in ("name", "symbol", "score", "signals", "close_pe", "ret60")} for item in pool[: form.count]
    ]
    return jsonify(policy=policy, items=items, day=snap["end"])


@picks.post("/tasks/simulation")
@picks.post("/simulate")
def simulate() -> Response | tuple[Response, int]:
    try:
        form = selection.Launch.model_validate(request.get_json(silent=True))
    except ValidationError:
        raise ResearchError("请检查选股风格、数量、行情日期、每股价格上限和手续费设置。") from None
    if not selection_lock.acquire(blocking=False):
        raise Conflict("已有选股任务执行中。")
    try:
        store = database()
        if updates.status(lab_root())["running"]:
            raise Conflict("请等数据更新结束后再创建模拟。")
        if (tasks.latest(store, "simulation") or {}).get("status") == "running":
            raise Conflict("后台已在选股。请查看当前任务。")
        snap, close, active = panel(form.snapshot)

        # Snapshot, request and database are captured here. The worker uses no Flask request context.
        def work(uid: str, progress: Callable[[str], None]) -> dict:
            progress("计算候选股排名")
            book = selection.open_basket(store, form, snap, close, active, uid=uid, progress=progress)
            return {"account": book["id"]}

        if request.path.endswith("/tasks/simulation"):
            return jsonify(
                task=tasks.start(
                    store,
                    "simulation",
                    form.mode,
                    work,
                    day=snap["end"],
                    max_price_fen=form.max_price_fen,
                    style=form.style,
                )
            ), 202
        # Backward compatibility with synchronous clients.
        book = selection.open_basket(store, form, snap, close, active)
        return jsonify(id=book["id"])
    finally:
        selection_lock.release()


def check_symbol(symbol: str) -> None:
    if not re.fullmatch("(?:SH|SZ)[0-9]{6}", symbol):
        raise ResearchError("股票代码无效。")


@picks.post("/watch/<symbol>")
def watch(symbol: str) -> Response:
    check_symbol(symbol)
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or type(body.get("follow")) is not bool:
        raise ResearchError("请明确添加或移除自选。")
    store = database()
    if body["follow"]:
        _, _, active = panel()
        if not active.iloc[-1].get(symbol, False):
            raise ResearchError("仅支持加入沪深300当前成分。")
        if len(records.recent(store, "watch", 500)) >= 500:
            raise ResearchError("自选已达500只。")
        records.add(store, "watch", {}, uid=symbol)
    else:
        with store.connection(write=True) as db:
            db.execute("DELETE FROM records WHERE kind=? AND id=?", ("watch", symbol))
    return jsonify(ok=True)


@picks.post("/<symbol>/<kind>")
def detail(symbol: str, kind: str) -> Response:
    check_symbol(symbol)
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("snapshot"), str):
        raise ResearchError("缺少快照编号。")
    snap, close, _ = panel(body["snapshot"])
    if symbol not in close:
        raise ResearchError("快照不包含此股票。")
    if kind == "chart":
        return jsonify(sources.candles(lab_root(), symbol, close[symbol]))
    if kind == "headlines":
        return jsonify(headlines.fetch(symbol, snap["end"]))
    if kind == "news":
        return jsonify(sources.news(lab_root(), symbol, snap["end"], refresh=True))
    raise ResearchError("未知资料类型。")
