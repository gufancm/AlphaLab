"""Local evaluation and optional metadata-only observability."""

import json
import os
from collections import Counter

from rdagent.log.server.loop.store import Store


def aggregate(jobs: list[dict]) -> dict:
    counts = Counter(j["status"] for j in jobs)
    terminal = [j for j in jobs if j["status"] in ("failed", "completed")]
    events = [e for j in jobs for e in j["trace"]]
    reviews = [e for e in events if e["role"] == "audit"]
    retry = [e for e in reviews if e["attempts"] > 1]
    total = sum(e["ms"] for j in terminal for e in j["trace"] if e["engine"] == "stage")
    tokens = sum(j["tokens"] for j in jobs)
    rate = os.getenv("ALPHALAB_PRICE_PER_MILLION", "")
    return dict(
        jobs=len(jobs),
        completed=counts["completed"],
        failed=counts["failed"],
        terminal=len(terminal),
        mean_ms=round(total / len(terminal)) if terminal else None,
        calls=sum(j["calls"] for j in jobs),
        tokens=tokens,
        unknown=sum(j["unknown"] for j in jobs),
        audits=len(reviews),
        first=sum(e["ok"] and e["attempts"] == 1 for e in reviews),
        retried=len(retry),
        repaired=sum(e["ok"] for e in retry),
        reused=sum(bool(r["reused"]) for j in jobs for r in j["rows"]),
        cost=round(tokens * float(rate) / 1_000_000, 6)
        if rate.replace(".", "", 1).isdigit() and len(rate) < 16
        else None,
    )


def evaluation(store: Store) -> dict:
    with store.connection() as db:
        items = [json.loads(row[0]) for row in db.execute("SELECT data FROM jobs ORDER BY updated DESC LIMIT 100")]
    groups = {"rules": [], "single": [], "team": []}
    for job in items:
        q = job["query"]
        groups["rules" if q["mode"] == "rules" else q.get("strategy", "team")].append(job)
    return {key: aggregate(group) for key, group in groups.items()}


def export_trace(job: dict) -> None:
    """Opt in only. Never export prompts, completions, prices, source, or user documents."""
    if os.getenv("ALPHALAB_LANGFUSE") != "1":
        return
    import logging

    try:
        from langfuse import get_client

        client = get_client()
        with client.start_as_current_observation(
            name="alphalab.run",
            as_type="span",
            metadata={"job": job["id"], "status": job["status"], "tokens": job["tokens"], "calls": job["calls"]},
        ):
            for event in job["trace"]:
                with client.start_as_current_observation(
                    name=event["role"],
                    as_type="span",
                    metadata={k: event[k] for k in ("at", "ms", "ok", "tokens") if k in event},
                ):
                    pass
    except Exception as exc:
        logging.getLogger(__name__).warning("Trace export unavailable (%s)", type(exc).__name__)
