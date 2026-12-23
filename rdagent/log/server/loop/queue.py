"""Opt-in Redis broker. Workers resolve settings locally. The message contains only the job ID."""

import os
from functools import lru_cache

from .store import Store
from .worker import run


@lru_cache
def application() -> object:
    from celery import Celery

    app = Celery("alphalab", broker=os.environ["ALPHALAB_REDIS_URL"])
    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        task_ignore_result=True,
        task_default_queue="alphalab",
        worker_prefetch_multiplier=1,
        task_publish_retry=False,
        broker_connection_timeout=4,
        broker_transport_options={"max_retries": 1},
    )
    app.task(name="alphalab.study")(execute)
    return app


def execute(uid: str) -> None:
    from rdagent.log.server.lab_api import ROOT
    from rdagent.log.server.team import models

    store = Store(ROOT, recover=False)
    job = store.get(uid)
    settings = models.config() if job["query"]["mode"] == "model" else None
    run(store, uid, settings)


if os.getenv("ALPHALAB_REDIS_URL"):
    celery = application()
