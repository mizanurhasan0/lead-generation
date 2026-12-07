"""Task registry, payload validation, handlers and per-run proxy rebuild (06 A7.3, B4)."""

import uuid

import pytest
from pydantic import SecretStr

from leadatlas.domain import CanaryMode, JobId, Proxy, ProxyPool
from leadatlas.jobs import RebuildableProxyPool
from leadatlas.jobs.queue import ClaimedTask, backoff_s, stored_error
from leadatlas.jobs.tasks import (
    InvalidPayload,
    TaskRegistry,
    job_id_of,
    run_canary_handler,
    run_job_handler,
)
from tests.fakes import FakeProxyPool

TASK = ClaimedTask(1, "run_job", {}, 1, None, 3)


class RecordingRunner:
    def __init__(self) -> None:
        self.ran: list[JobId] = []

    async def run(self, job_id: JobId) -> None:
        self.ran.append(job_id)


class RecordingCanary:
    def __init__(self) -> None:
        self.modes: list[CanaryMode] = []

    async def run(self, mode: CanaryMode) -> None:
        self.modes.append(mode)


async def noop(payload: object, task: ClaimedTask) -> None:
    del payload, task


def test_registry_slots_attempts_and_duplicates() -> None:
    registry = TaskRegistry()
    registry.register("run_job", noop, max_attempts=3, slot="job")
    registry.register("run_canary", noop, max_attempts=1, slot="aux")
    assert registry.names("job") == ("run_job",)
    assert registry.names("aux") == ("run_canary",)
    assert registry.attempts_for("run_canary") == 1
    assert registry.attempts_for("run_unknown") == 3
    assert registry.get("nope") is None
    with pytest.raises(ValueError, match="already registered"):
        registry.register("run_job", noop, max_attempts=3, slot="job")


async def test_registry_dead_hook_dispatch() -> None:
    seen: list[int] = []

    async def hook(task: ClaimedTask) -> None:
        seen.append(task.id)

    registry = TaskRegistry()
    registry.register("run_job", noop, max_attempts=3, slot="job", on_dead=hook)
    registry.register("run_export", noop, max_attempts=3, slot="aux")
    await registry.on_dead(TASK)
    await registry.on_dead(ClaimedTask(2, "run_export", {}, 4, None, 3))
    await registry.on_dead(ClaimedTask(3, "unknown", {}, 4, None, 3))
    assert seen == [1]


@pytest.mark.parametrize("payload", [{}, {"job_id": 5}, {"job_id": "x"}])
def test_job_id_validation(payload: dict[str, object]) -> None:
    with pytest.raises(InvalidPayload):
        job_id_of(payload)  # type: ignore[arg-type]  # deliberately wrong payloads


async def test_run_job_handler_rebuilds_before_run() -> None:
    runner = RecordingRunner()
    rebuilt: list[bool] = []
    handler = run_job_handler(runner, lambda: rebuilt.append(True))
    job_id = uuid.UUID(int=7)
    await handler({"job_id": str(job_id)}, TASK)
    assert runner.ran == [job_id]
    assert rebuilt == [True]


async def test_run_canary_handler() -> None:
    canary = RecordingCanary()
    handler = run_canary_handler(canary)  # type: ignore[arg-type]  # structural stand-in
    await handler({"mode": "fast"}, TASK)
    assert canary.modes == [CanaryMode.FAST]
    for bad in ({"mode": "slow"}, {"mode": 1}, {}):
        with pytest.raises(InvalidPayload):
            await handler(bad, TASK)


def test_backoff_and_stored_error() -> None:
    assert [backoff_s(n) for n in (1, 2, 3, 6, 10)] == [30, 60, 120, 600, 600]
    assert backoff_s(0) == 30
    assert stored_error("x" * 900) == "x" * 500
    assert "pw" not in stored_error("https://u:pw@h/")


def proxy(n: int) -> Proxy:
    return Proxy(
        url=SecretStr(f"http://10.0.0.{n}:8080"), scheme="http", label=f"http://10.0.0.{n}:8080"
    )


def test_rebuildable_proxy_pool() -> None:
    built: list[ProxyPool] = []

    def factory() -> ProxyPool:
        if len(built) == 2:
            msg = "bad proxy list"
            raise ValueError(msg)
        pool = FakeProxyPool([proxy(len(built) + 1)])
        built.append(pool)
        return pool

    pool = RebuildableProxyPool(factory)
    first = pool.acquire("google.search")
    assert first == proxy(1)
    pool.report(first, ok=True)
    pool.rebuild()
    assert pool.acquire("google.search") == proxy(2)
    pool.rebuild()  # the factory fails: the previous pool stays
    assert pool.current is built[1]
