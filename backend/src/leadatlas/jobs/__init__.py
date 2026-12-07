"""Jobs: orchestrator, task queue, worker, checkpoints, resume and progress events (06 Part A).

The only package that knows the whole pipeline. Every collaborator is injected through
``Deps``, built by ``leadatlas.bootstrap``.
"""

from leadatlas.jobs.deps import Deps, Gates
from leadatlas.jobs.maintenance import Maintenance
from leadatlas.jobs.page_analyzer import ExtractorPageAnalyzer
from leadatlas.jobs.proxies import RebuildableProxyPool
from leadatlas.jobs.queue import ClaimedTask, QueueBackend
from leadatlas.jobs.queue_pg import PgTaskQueue
from leadatlas.jobs.runner import JobRunner
from leadatlas.jobs.service import JobService, run_job_key
from leadatlas.jobs.signals_pg import PgJobSignals
from leadatlas.jobs.tasks import (
    TASK_RUN_CAMPAIGN,
    TASK_RUN_CANARY,
    TASK_RUN_EXPORT,
    TASK_RUN_JOB,
    InvalidPayload,
    TaskHandler,
    TaskRegistry,
)
from leadatlas.jobs.worker import Worker

__all__ = [
    "TASK_RUN_CAMPAIGN",
    "TASK_RUN_CANARY",
    "TASK_RUN_EXPORT",
    "TASK_RUN_JOB",
    "ClaimedTask",
    "Deps",
    "ExtractorPageAnalyzer",
    "Gates",
    "InvalidPayload",
    "JobRunner",
    "JobService",
    "Maintenance",
    "PgJobSignals",
    "PgTaskQueue",
    "QueueBackend",
    "RebuildableProxyPool",
    "TaskHandler",
    "TaskRegistry",
    "Worker",
    "run_job_key",
]
