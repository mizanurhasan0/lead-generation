"""Task names, payload validation, ``TaskRegistry`` and the jobs-owned handlers (06 A7.3).

Delivery is at least once: a payload carries only the id of a durable entity, and a handler
acts on that entity's current state. ``run_job`` on a finished job is a no-op.
"""

import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

import structlog

from leadatlas.domain import (
    CanaryMode,
    JobId,
    JobRepo,
    JobSignals,
    JobStatus,
    JsonValue,
)
from leadatlas.jobs.events import publish_safely, status_signal
from leadatlas.jobs.queue import DEFAULT_MAX_ATTEMPTS, ClaimedTask
from leadatlas.jobs.service import TASK_RUN_JOB
from leadatlas.reliability import TASK_RUN_CANARY, CanaryRunner

TASK_RUN_EXPORT = "run_export"
TASK_RUN_CAMPAIGN = "run_campaign"

type Slot = Literal["job", "aux"]
type TaskHandler = Callable[[Mapping[str, JsonValue], ClaimedTask], Awaitable[None]]
type DeadHook = Callable[[ClaimedTask], Awaitable[None]]

_log = structlog.get_logger(__name__)

__all__ = [
    "TASK_RUN_CAMPAIGN",
    "TASK_RUN_CANARY",
    "TASK_RUN_EXPORT",
    "TASK_RUN_JOB",
    "InvalidPayload",
    "RegisteredTask",
    "TaskHandler",
    "TaskRegistry",
    "job_dead_letter",
    "run_canary_handler",
    "run_job_handler",
]


class InvalidPayload(ValueError):  # noqa: N818 - named for what the worker sees
    """The payload does not fit the task; the task fails without retry."""


@dataclass(frozen=True, slots=True)
class RegisteredTask:
    """A handler with its delivery rules."""

    name: str
    handler: TaskHandler
    max_attempts: int
    slot: Slot
    on_dead: DeadHook | None = None


class TaskRegistry:
    """Handlers by task name; filled by ``bootstrap.py``."""

    def __init__(self) -> None:
        self._tasks: dict[str, RegisteredTask] = {}

    def register(
        self,
        name: str,
        handler: TaskHandler,
        *,
        max_attempts: int,
        slot: Slot,
        on_dead: DeadHook | None = None,
    ) -> None:
        """Register ``handler`` for ``name``; registering a name twice is an error."""
        if name in self._tasks:
            msg = f"task {name!r} is already registered"
            raise ValueError(msg)
        self._tasks[name] = RegisteredTask(name, handler, max_attempts, slot, on_dead)

    def get(self, name: str) -> RegisteredTask | None:
        """The registration of ``name``, if any."""
        return self._tasks.get(name)

    def names(self, slot: Slot) -> tuple[str, ...]:
        """Task names served by ``slot``."""
        return tuple(name for name, task in self._tasks.items() if task.slot == slot)

    def attempts_for(self, name: str) -> int:
        """Max attempts of ``name`` (the queue stores it per row); unknown names get the default."""
        task = self._tasks.get(name)
        return DEFAULT_MAX_ATTEMPTS if task is None else task.max_attempts

    async def on_dead(self, task: ClaimedTask) -> None:
        """Run the dead-letter hook of ``task``'s name, if it has one."""
        registered = self._tasks.get(task.task)
        if registered is not None and registered.on_dead is not None:
            await registered.on_dead(task)


def job_id_of(payload: Mapping[str, JsonValue]) -> JobId:
    """The ``job_id`` of a ``run_job`` payload; ``InvalidPayload`` otherwise."""
    raw = payload.get("job_id")
    if not isinstance(raw, str):
        msg = "run_job needs a string job_id"
        raise InvalidPayload(msg)
    try:
        return JobId(uuid.UUID(raw))
    except ValueError as exc:
        msg = "run_job job_id is not a UUID"
        raise InvalidPayload(msg) from exc


class JobRunnerLike(Protocol):
    """What ``run_job_handler`` needs: ``JobRunner.run``."""

    async def run(self, job_id: JobId) -> None:
        """Run the job."""


def run_job_handler(
    runner: JobRunnerLike, before_run: Callable[[], None] | None = None
) -> TaskHandler:
    """Handler of ``run_job``: ``JobRunner.run(job_id)``; ``before_run`` rebuilds per-run state
    such as the proxy pool (06 B4)."""

    async def handle(payload: Mapping[str, JsonValue], task: ClaimedTask) -> None:
        job_id = job_id_of(payload)
        with structlog.contextvars.bound_contextvars(task_id=task.id, attempt=task.attempt):
            if before_run is not None:
                before_run()
            await runner.run(job_id)

    return handle


def run_canary_handler(canary: CanaryRunner) -> TaskHandler:
    """Handler of ``run_canary``: ``CanaryRunner.run(mode)`` (a no-op within 60 s of a run)."""

    async def handle(payload: Mapping[str, JsonValue], task: ClaimedTask) -> None:
        raw = payload.get("mode")
        try:
            mode = CanaryMode(raw) if isinstance(raw, str) else None
        except ValueError:
            mode = None
        if mode is None:
            msg = "run_canary needs mode 'fast' or 'browser'"
            raise InvalidPayload(msg)
        with structlog.contextvars.bound_contextvars(task_id=task.id, attempt=task.attempt):
            await canary.run(mode)

    return handle


def job_dead_letter(jobs: JobRepo, signals: JobSignals) -> DeadHook:
    """Dead-letter hook of ``run_job``: reset cells and fail the job; it stays resumable."""

    async def hook(task: ClaimedTask) -> None:
        try:
            job_id = job_id_of(task.payload)
        except InvalidPayload:
            return
        await jobs.reset_running_cells(job_id)
        error = f"worker_crashed: {task.max_attempts} attempts"
        moved = await jobs.transition(
            job_id, expected=frozenset({JobStatus.RUNNING}), to=JobStatus.FAILED, error=error
        )
        if moved:
            _log.error("job.failed", job_id=str(job_id), error=error)
            await publish_safely(signals, status_signal(job_id, JobStatus.FAILED, None, error))

    return hook
