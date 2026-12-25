"""Select one forward paper basket from dated public metrics. No brokerage actions."""

from collections.abc import Callable
from pathlib import Path
from typing import Literal
from uuid import uuid4

import pandas as pd
from pydantic import Field, ValidationError

from rdagent.log.server.loop.store import Store
from rdagent.log.server.pilot import fees, paper, records, spot
from rdagent.log.server.team import models
from rdagent.log.server.team.plans import Contract, ResearchError

from . import desk, prices, sources, styles
from .intent import Strategy
from .research import screen


class BasketQuery(fees.FeeSchedule):
    mode: Literal["model", "rules", "v7", "compare"]
    count: int = Field(default=10, ge=1, le=10)
    snapshot: str = Field(pattern=r"^[0-9a-f]{64}$")
    style: styles.Style = "classic"
    execution: Literal["now", "close"] = "close"
    max_price_fen: int | None = Field(default=None, ge=1, le=99_999_999)


class Launch(BasketQuery):
    confirm: Literal[True]


class Choice(Contract):
    id: int = Field(ge=1, le=30)
    focus: Literal["momentum", "low_vol", "quality"]


class Choices(Contract):
    picks: list[Choice] = Field(min_length=1, max_length=10)


def decide(pool: list[dict], mode: str, end: str, count: int = 10) -> tuple[list[Choice], str | None]:
    if len(pool) < count:
        raise ResearchError(f"有效候选少于{count}只。请更新行情和财报。")
    if mode == "rules":
        return [
            Choice(id=i, focus=max(row["breakdown"], key=row["breakdown"].get)) for i, row in enumerate(pool[:count], 1)
        ], None
    settings = models.config()
    if not settings or settings.get("model") in ("1", "", None):
        raise ResearchError("请先在左下角模型设置中选择可用模型。")
    # No account identifiers, watchlist, company names, third-party prose or raw model text.
    data = [
        dict(
            id=i,
            ranks=row["breakdown"],
            industry=row["report"]["industry"],
            growth=row["report"]["growth"],
            return20=row["change"],
            daily_vol=row["vol"],
        )
        for i, row in enumerate(pool, 1)
    ]
    response = models.client(settings)(
        "select_ten" if count == 10 else "select_n", dict(asof=end, candidates=data, count=count)
    )
    try:
        choices = Choices.model_validate(response).picks
    except ValidationError:
        raise ResearchError(f"模型未按要求返回{count}只股票。未创建账户。") from None
    if (
        len(choices) != count
        or len({item.id for item in choices}) != count
        or any(item.id > len(pool) for item in choices)
    ):
        raise ResearchError("模型选择重复或超出候选范围。未创建账户。")
    return choices, settings["model"]


def candidates(
    root: Path, request: BasketQuery, snap: dict, close: pd.DataFrame, active: pd.DataFrame
) -> tuple[list[dict], dict | None, dict, dict, float]:
    reports = sources.reports(root, snap["end"])
    if not reports["rows"]:
        raise ResearchError("请先更新财报。")
    strategy = Strategy(window=20, count=30, factors=["momentum", "low_vol", "quality"])
    cash = prices.load(root, snap["end"])
    limit = request.max_price_fen
    inputs = dict(root=root, close=close, active=active, end=snap["end"], strategy=strategy, reports=reports, watch=[])
    count = request.count
    costs = request.fee_config()
    # A 100-share lot costs the quote in fen expressed in yuan, before slippage.
    max_lot = fees.buying_power(costs, paper.DEFAULT_CAPITAL / count) / 1.0005
    enhanced = request.mode in ("v7", "compare")
    if limit is not None or enhanced:
        if not cash:
            raise ResearchError("缺少实际收盘价。请先更新全部。未调用模型。")
        inputs["allowed"] = {
            code
            for code, price in cash.items()
            if (limit is None or price <= limit) and (not enhanced or price <= max_lot)
        }
    policy = None
    if request.style != "classic":
        if not enhanced:
            raise ResearchError("风格仅支持V7和对照实验。")
        pool, policy = styles.shortlist(root, snap["end"], close, active, reports, inputs["allowed"], request.style)
    else:
        pool = screen.invoke(inputs)["result"]["picks"]
    return pool, policy, cash, reports, max_lot


def open_basket(
    store: Store,
    request: Launch,
    snap: dict,
    close: pd.DataFrame,
    active: pd.DataFrame,
    *,
    uid: str | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict:
    pool, policy, cash, reports, max_lot = candidates(store.root, request, snap, close, active)
    limit = request.max_price_fen
    count = request.count
    costs = request.fee_config()
    enhanced = request.mode in ("v7", "compare")
    if len(pool) < count:
        raise ResearchError(f"符合价格、预算和财务条件的只有 {len(pool)} 只。请减少数量或调整上限。未调用模型。")

    def stage(message: str) -> None:
        if progress:
            progress(message)

    if request.execution == "now":
        stage("检查盘中报价")
        spot.preflight(snap["end"])
    if not enhanced:
        stage(f"等待模型选择 {count} 只股票" if request.mode == "model" else f"按规则选择 {count} 只股票")
        chosen, model = decide(pool, request.mode, snap["end"], count)
        info = basket(request, snap, reports, cash, pool, chosen, model, request.mode)
        stage("保存模拟账户")
        return create(store, info, label(info), uid, costs=costs)
    desk.settings()
    stage("并行分析大盘、行业、技术、财务、估值和舆情")
    context = desk.desk.invoke(
        dict(
            root=store.root,
            codes=[p["symbol"] for p in pool],
            end=snap["end"],
            close=close,
            active=active,
            reports=reports,
        )
    )
    pool = [r for r in pool if r["symbol"] not in context["veto"]]
    if len(pool) < count:
        raise ResearchError("风险筛选后股票不足。请减少数量。未调用模型。")
    if request.execution == "now":
        stage("核对盘中价格和整手预算")
        spot.check_day(snap["end"])
        ticks = spot.quotes([p["symbol"] for p in pool])
        pool = [
            r
            for r in pool
            if (q := ticks.get(r["symbol"]))
            and q.fen <= max_lot
            and (limit is None or q.fen * 10005 <= limit * 10000)
            and q.fen * 1.0005 < q.upper
            and q.fen * 100 < 110 * q.previous
        ]
        if len(pool) < count:
            raise ResearchError(f"盘中报价有效且预算足够的只有 {len(pool)} 只。请减少数量。未调用模型。")
        for row in pool:
            q = ticks[row["symbol"]]
            context["rows"][row["symbol"]]["intraday_pct"] = round((q.fen / q.previous - 1) * 100, 2)
    if policy:
        context["policy"] = policy
        for item in pool:
            context["rows"][item["symbol"]].update(
                style_score=item["score"], signals=item["signals"], close_pe=item["close_pe"], ret60=item["ret60"]
            )
    stage("V7 投资决策与退出计划")
    chosen, model = desk.choose(context, pool, count)
    main = basket(request, snap, reports, cash, pool, chosen, model, "v7")
    main.update(
        market=context["market"], veto=len(context["veto"]), analysed_at=spot.clock().isoformat(timespec="seconds")
    )
    if policy:
        main["policy"] = policy
    for row in main["items"]:
        row["evidence"] = context["rows"][row["symbol"]]
    if request.mode != "compare":
        stage("按名单建立模拟账户")
        return create(store, main, label(main), uid, costs=costs)
    stage("生成原版 AI 与纯规则对照")
    group = {"C": uid or uuid4().hex, "A": uuid4().hex, "B": uuid4().hex}
    selections = {"C": main}
    for key, mode in [("A", "rules"), ("B", "model")]:
        picks, name = decide(pool, mode, snap["end"], count)
        selections[key] = basket(request, snap, reports, cash, pool, picks, name, mode)
    batch = None
    if request.execution == "now":
        stage("为三组获取同一批建仓报价")
        try:
            batch = spot.quotes(["SH000300", *[p["symbol"] for p in pool]])
        except ResearchError:
            batch = {}
    books = {}
    for key, info in selections.items():
        if policy:
            info["policy"] = policy
        info.update(group=group, arm=key)
        books[group[key]] = create(
            store, info, key + " · " + label(info), group[key], costs=costs, stage=True, batch=batch
        )
    return records.add_group(store, books)[group["C"]]


def label(info: dict) -> str:
    name = {"v7": "V7 综合研判", "model": "AI 选股", "rules": "规则选股"}[info["mode"]]
    if info.get("policy"):
        name += " · " + info["policy"]["name"]
    limit = info["max_price_fen"]
    return f"{name} · {info['date']} · {len(info['items'])}只" + (f" · ≤{limit / 100:.2f}元" if limit else "")


def basket(
    request: Launch,
    snap: dict,
    reports: dict,
    cash: dict,
    pool: list[dict],
    choices: list,
    model: str | None,
    mode: str,
) -> dict:
    items = []
    for pick in choices:
        item = pool[pick.id - 1]
        items.append(
            dict(
                symbol=item["symbol"],
                name=item["name"],
                close_fen=cash.get(item["symbol"]),
                score=item["score"],
                breakdown=item["breakdown"],
                industry=item["report"]["industry"],
                rank=pick.id,
                **({"signals": item["signals"]} if "signals" in item else {}),
                **pick.model_dump(exclude={"id"}),
            )
        )
    return dict(
        execution=request.execution,
        max_price_fen=request.max_price_fen,
        mode=mode,
        model=model,
        items=items,
        date=snap["end"],
        period=reports["period"],
        pool=len(pool),
        snapshot=snap["id"],
    )


class Manual(fees.FeeSchedule):
    snapshot: str = Field(pattern=r"^[0-9a-f]{64}$")
    symbols: list[str] = Field(min_length=1, max_length=10)
    confirm: Literal[True]


def manual(store: Store, req: Manual, snap: dict, active: pd.DataFrame) -> dict:
    codes = req.symbols
    universe = set(active.columns[active.iloc[-1]])
    if len(set(codes)) != len(codes) or not set(codes).issubset(universe):
        raise ResearchError("请从沪深300中选择不重复的股票。")
    end = snap["end"]
    rows = sources.reports(store.root, end)["rows"]
    cash = prices.load(store.root, end)
    items = []
    for code in codes:
        report = rows.get(code, {})
        items.append(
            dict(
                symbol=code,
                name=report.get("name", code),
                industry=report.get("industry") or "—",
                close_fen=cash.get(code),
            )
        )
    selection = dict(
        execution="now",
        mode="manual",
        model=None,
        date=end,
        items=items,
        snapshot=req.snapshot,
        max_price_fen=None,
        period=None,
        pool=len(codes),
    )
    return create(store, selection, f"手动选股 · {end} · {len(codes)}只", None, costs=req.fee_config())


def create(
    store: Store,
    selection: dict,
    label: str,
    uid: str | None,
    *,
    costs: dict,
    stage: bool = False,
    batch: dict[str, spot.Quote] | None = None,
) -> dict:
    config = dict(
        job=None,
        capital=paper.DEFAULT_CAPITAL,
        size=len(selection["items"]),
        **costs,
        slip_bps=5,
        limit_pct=10,
        stop_pct=20,
        start="forward",
        auto=True,
    )
    return paper.create_account(
        store, config, selection["snapshot"], "csi300", label, 1, selection=selection, uid=uid, stage=stage, batch=batch
    )
