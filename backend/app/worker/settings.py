from __future__ import annotations

from arq.connections import RedisSettings
from arq.cron import cron

from app.core.config import get_settings
from app.worker.tasks import reap_stale_runs, run_evaluation


class WorkerSettings:
    """ARQ worker configuration for EvalGate async runs and 60s reaper sweep."""

    functions = [run_evaluation]
    cron_jobs = [cron(reap_stale_runs, second=0)]
    queue_name = "evalgate"
    max_tries = 4
    job_timeout = 600
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url.get_secret_value())
