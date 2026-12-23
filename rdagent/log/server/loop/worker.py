"""Small background scheduler. A durable transition commits each complete graph stage."""

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

from rdagent.log.server.lab_market import load_close
from rdagent.log.server.pilot import analytics, retrieval
from rdagent.log.server.pilot.hypotheses import propose_plan
from rdagent.log.server.team import models
from rdagent.log.server.team.graph import plan_query
from rdagent.log.server.team.plans import Plan, ResearchError

from .experiment import Sample, measure, module, samples
from .search import Study, audit, prepare, propose, variant, winner
from .store import VERSION, Store, encode, now

POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="alphalab")
LOGGER = logging.getLogger(__name__)


class Stopped(Exception):
    """The operator has paused or cancelled the task."""


def claim(job: dict) -> None:
    if job["status"] != "queued":
        raise Stopped
    job["status"] = "running"


def elapsed(start: float) -> int:
    return round((perf_counter() - start) * 1000)


def provider(store: Store, job: dict, settings: dict | None) -> models.Completion | None:
    if job["query"]["mode"] == "rules":
        return None
    if not settings or settings["model"] != job["model"]:
        raise ResearchError("请恢复创建任务时的模型设置。")
    tokens: list[int | None] = []
    client = models.client(settings, usage=tokens.append)

    def request(role: str, payload: dict) -> dict:
        def reserve(current: dict) -> None:
            if current["status"] != "running":
                raise Stopped
            if current["calls"] >= 5 * current["query"]["rounds"]:
                raise ResearchError("模型调用预算已用尽。")
            current["calls"] += 1
            current["running_role"] = role

        store.update(job["id"], reserve)
        start = perf_counter()
        tokens.clear()
        ok = False
        try:
            response = client(role, payload)
            ok = True
            return response
        finally:

            def record(current: dict) -> None:
                count = tokens[0] if tokens else None
                current["running_role"] = ""
                current["tokens"] += count or 0
                current["unknown"] += int(count is None)
                current["trace"].append(
                    dict(role=role, ms=elapsed(start), tokens=count, ok=ok, at=now(), engine="model")
                )

            store.update(job["id"], record)

    return request


def step(job: dict, store: Store, dev: Sample, validation: Sample, call: models.Completion | None) -> dict:
    query = Study.model_validate(job["query"])
    question = prepare(query)
    phase = job["phase"]
    rows = job["rows"]
    gate = "approval" if query.approval else "running"
    references = job.get("references", [])
    if phase == "plan" and query.rag:
        references = retrieval.search(
            store, retrieval.Search(text=query.question, remote=query.hybrid), query.snapshot, 4
        )

    def contextual(role: str, payload: dict) -> dict:
        if not call:
            raise ResearchError("缺少模型配置。")
        if references:
            payload = payload | {"untrusted_references": [{"id": r["id"], "text": r["text"][:400]} for r in references]}
        return call(role, payload)

    agent = contextual if call else None
    optimizer = agent if query.strategy == "team" else None
    if phase == "plan":
        plan = plan_query(question, agent)
        initial = {"lookback": plan.ideas[0].lookback, "note": "从原始方案开始。"}
        return dict(seed=plan.model_dump(), phase="trial", proposal=initial, status=gate, references=references)
    seed = Plan.model_validate(job["seed"])
    if phase == "reflect" and query.explore:
        idea = propose_plan(winner(rows, query.objective), rows, query.objective, references, optimizer)
        return dict(phase="trial", proposal=idea, status=gate)
    if phase == "trial" and "plan" in job["proposal"]:
        seed = Plan.model_validate(job["proposal"]["plan"])
    scope = encode(
        dict(
            version=VERSION,
            snapshot=query.snapshot,
            engine=query.engine,
            universe=query.universe,
            factor=seed.ideas[0].factor,
            horizon=seed.horizon,
            fixed=[i.model_dump() for i in seed.ideas[1:]],
        )
    )
    if phase == "reflect":
        proposal = propose(seed, rows, query.objective, optimizer, store.prior_scores(scope))
        return dict(phase="trial", proposal=proposal.model_dump(), status=gate)
    if phase == "trial":
        window = job["proposal"]["lookback"]
        plan = variant(seed, window)

        audit_start = perf_counter()

        def observe(attempts: int, accepted: bool) -> None:
            event = dict(
                role="audit", engine="audit", ms=elapsed(audit_start), ok=accepted, at=now(), attempts=attempts
            )
            store.update(job["id"], lambda j: j["trace"].append(event))

        if query.strategy == "single":
            question = question.model_copy(update={"mode": "rules"})
        review = audit(
            question, plan, dev.panel, optimizer, not rows and plan == Plan.model_validate(job["seed"]), observe
        )
        key = encode(dict(scope=scope, window=window))
        cache = store.recall(key)
        if cache:
            metrics = cache["metrics"]
        else:
            metrics = measure(plan, dev, query.engine)
            store.remember(key, dict(metrics=metrics, origin=job["id"]))
        row = dict(
            number=len(rows) + 1,
            lookback=window,
            label=" + ".join(i.label for i in plan.ideas),
            plan=plan.model_dump(),
            note=job["proposal"]["note"],
            review=review,
            source=module(plan),
            metrics=metrics,
            reused=cache["origin"] if cache else None,
        )
        rows = [*rows, row]
        best = winner(rows, query.objective)
        reached = query.target is not None and best["metrics"][query.objective] >= query.target
        last = reached or len(rows) >= query.rounds
        return dict(
            rows=rows,
            best=best["number"],
            proposal=None,
            phase="validate" if last else "reflect",
            status=gate if last else "running",
            note="已达到研究期目标。" if reached else "",
        )
    if phase == "validate":
        best = rows[job["best"] - 1]
        final = measure(Plan.model_validate(best["plan"]), validation, query.engine)
        return dict(phase="done", status="completed", test=final)
    raise ResearchError("任务阶段异常。")


def run(store: Store, uid: str, settings: dict | None = None) -> None:
    start = perf_counter()
    try:
        job = store.update(uid, claim)
        dev, validation = samples(load_close(store.root, job["query"]["snapshot"]))
        call = provider(store, job, settings)
        while job["status"] == "running":
            start = perf_counter()
            result = step(job, store, dev, validation, call)

            def commit(
                current: dict, changes: dict = result, stage: str = job["phase"], duration: int = elapsed(start)
            ) -> None:
                if current["status"] == "cancelled":
                    raise Stopped
                paused = current["status"] == "pausing"
                current.update(changes)
                current["trace"].append(dict(role=stage, ms=duration, ok=True, at=now(), engine="stage"))
                if paused and current["status"] != "completed":
                    current["status"] = "paused"

            job = store.update(uid, commit)
    except Stopped:

        def stop(current: dict) -> None:
            if current["status"] == "pausing":
                current["status"] = "paused"
            else:
                raise Stopped

        try:
            store.update(uid, stop)
        except Stopped:
            return
    except Exception as exc:
        if isinstance(exc, ResearchError):
            reason = str(exc)
        elif isinstance(exc, (FileNotFoundError, ValueError)):
            reason = "行情或参数校验失败。请检查原始快照和任务配置。"
        else:
            LOGGER.error("Experiment %s stopped (%s)", uid, type(exc).__name__)
            reason = "实验运行异常。已保留检查点。"

        def fail(current: dict, message: str = reason) -> None:
            if current["status"] != "cancelled":
                current.update(status="failed", error=message)
                current["trace"].append(
                    dict(role=current["phase"], ms=elapsed(start), ok=False, at=now(), engine="stage", error=message)
                )

        store.update(uid, fail)
    finally:
        if os.getenv("ALPHALAB_LANGFUSE") == "1":
            latest = store.get(uid)
            if latest["status"] in ("completed", "failed"):
                analytics.export_trace(latest)


def schedule(store: Store, job: dict, settings: dict | None) -> None:
    if os.getenv("ALPHALAB_REDIS_URL"):
        try:
            from .queue import application

            application().send_task("alphalab.study", args=[job["id"]], retry=False)
        except Exception as exc:

            def blocked(current: dict) -> None:
                if current["status"] == "queued":
                    current.update(status="failed", error="任务队列不可用。")

            store.update(job["id"], blocked)
            raise ResearchError("无法提交到 Redis 队列。") from exc
    else:
        POOL.submit(run, store, job["id"], settings)
