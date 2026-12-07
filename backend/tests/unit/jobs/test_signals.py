"""Signal payloads, NOTIFY encoding and the listener fan-out of ``PgJobSignals`` (06 A8)."""

import asyncio
import json
import uuid
from collections.abc import Callable
from typing import Any

from leadatlas.domain import BlockKind, JobId, JobSignal, JobSignalType, JobStatus, StopReason
from leadatlas.jobs.events import block_signal, publish_safely, status_signal
from leadatlas.jobs.signals_pg import (
    MAX_PAYLOAD_BYTES,
    SUBSCRIBER_QUEUE,
    PgJobSignals,
    decode,
    encode,
)
from tests.integration.pipeline.simclock import SimClock

JOB = JobId(uuid.UUID(int=1))


class FakeListener:
    """A listener connection; ``drop`` makes it look closed."""

    def __init__(self) -> None:
        self.callback: Callable[..., object] | None = None
        self.closed = False

    async def add_listener(self, channel: str, callback: Callable[..., object]) -> None:
        assert channel == "leadatlas_job"
        self.callback = callback

    async def close(self) -> None:
        self.closed = True

    def is_closed(self) -> bool:
        return self.closed

    def notify(self, payload: str) -> None:
        assert self.callback is not None
        self.callback(self, 1, "leadatlas_job", payload)


def test_encode_decode_and_size_cap() -> None:
    signal = status_signal(JOB, JobStatus.PARTIAL, StopReason.BLOCKED, None)
    assert decode(encode(signal)) == signal
    big = JobSignal(job_id=JOB, type=JobSignalType.CELL, data={"x": "y" * 1000})
    raw = encode(big)
    assert len(raw.encode()) <= MAX_PAYLOAD_BYTES
    assert json.loads(raw)["d"] == {}
    assert decode("not json") is None
    assert decode('{"j": "x", "t": "cell"}') is None


def test_block_signal_payload() -> None:
    signal = block_signal(JOB, "google.search", BlockKind.CAPTCHA, retry_after_s=3.0, waiting=True)
    assert signal.data == {
        "target": "google.search",
        "kind": "captcha",
        "retry_after_s": 3.0,
        "waiting": True,
    }


async def test_publish_safely_swallows_failures() -> None:
    class Broken:
        async def publish(self, signal: JobSignal) -> None:
            del signal
            msg = "down"
            raise RuntimeError(msg)

        def subscribe(self, job_id: JobId) -> Any:
            del job_id

    await publish_safely(Broken(), status_signal(JOB, JobStatus.RUNNING, None, None))


async def test_listener_fans_out_and_resyncs(sim: SimClock) -> None:
    connections: list[FakeListener] = []

    async def connect() -> FakeListener:
        conn = FakeListener()
        connections.append(conn)
        return conn

    signals = PgJobSignals(db=None, clock=sim, connect=connect)  # type: ignore[arg-type]  # publish unused
    stream = signals.subscribe(JOB)
    first = asyncio.ensure_future(anext(stream))
    await signals.wait_listening()
    conn = connections[0]
    other = JobSignal(job_id=JobId(uuid.UUID(int=2)), type=JobSignalType.CELL)
    conn.notify(encode(other))
    conn.notify("garbage")
    conn.notify(encode(status_signal(JOB, JobStatus.RUNNING, None, None)))
    received = await first
    assert received.data["status"] == "running"
    for _ in range(SUBSCRIBER_QUEUE + 5):
        conn.notify(encode(JobSignal(job_id=JOB, type=JobSignalType.PROGRESS)))
    resync = await anext(stream)
    assert resync.data == {"resync": True}
    conn.closed = True  # the connection dropped: the listener reconnects
    await sim.sleep(5)
    assert len(connections) == 2
    await stream.aclose()
    await signals.aclose()


async def test_listener_reconnects_after_connect_error(sim: SimClock) -> None:
    attempts: list[float] = []

    async def connect() -> FakeListener:
        attempts.append(sim.elapsed())
        if len(attempts) < 3:
            msg = "refused"
            raise OSError(msg)
        return FakeListener()

    signals = PgJobSignals(db=None, clock=sim, connect=connect)  # type: ignore[arg-type]  # publish unused
    await signals.wait_listening()
    assert attempts == [0, 1, 3]  # backoff 1 s, then 2 s
    await signals.aclose()


async def test_subscribe_without_listener_factory_fails(sim: SimClock) -> None:
    signals = PgJobSignals(db=None, clock=sim)  # type: ignore[arg-type]  # publish unused
    stream = signals.subscribe(JOB)
    try:
        await anext(stream)
    except RuntimeError as exc:
        assert "listener" in str(exc)
    else:  # pragma: no cover - the assertion above must fire
        raise AssertionError
