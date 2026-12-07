import asyncio
import uuid

from leadatlas.domain import (
    CheckOutcome,
    Contact,
    ContactFlag,
    ContactKind,
    EmailHost,
    JobId,
    JobSignal,
    JobSignalType,
    QueueStats,
    WebsiteKind,
)
from tests.fakes import (
    FakeBrowsers,
    FakeMailCheckApplier,
    FakeTaskQueue,
    FakeWebsiteClassifier,
    InMemoryJobSignals,
)
from tests.fakes.factories import make_website_profile

OK = CheckOutcome(succeeded=True, valid=True, exists=True, reason="mx: 1 records")
NO_MAIL = CheckOutcome(succeeded=True, valid=True, exists=False, reason="dns: nxdomain")
TIMEOUT = CheckOutcome(succeeded=False, reason="dns: timeout")


def _email(value: str, *flags: ContactFlag) -> Contact:
    return Contact(
        kind=ContactKind.EMAIL,
        value=value,
        sources=(),
        confidence=0.9,
        is_official=False,
        flags=frozenset(flags),
    )


def test_classifier_script_and_domain() -> None:
    classifier = FakeWebsiteClassifier({"https://fb.com/acme": WebsiteKind.SOCIAL_ONLY})
    assert classifier.classify(None) is WebsiteKind.NONE
    assert classifier.classify(" ") is WebsiteKind.NONE
    assert classifier.classify("https://fb.com/acme") is WebsiteKind.SOCIAL_ONLY
    assert classifier.classify("https://acme.example/") is WebsiteKind.SITE
    assert classifier.registrable_domain("https://WWW.Acme.example/x") == "acme.example"
    assert classifier.registrable_domain("acme.example") == "acme.example"
    assert classifier.registrable_domain("") is None
    assert len(classifier.classified) == 4


def test_mail_check_applier_flags_and_host() -> None:
    phone = Contact(
        kind=ContactKind.PHONE, value="+15551234567", sources=(), confidence=0.5, is_official=False
    )
    profile = make_website_profile(
        contacts=(
            _email("info@acme.example", ContactFlag.MX_FAIL),
            _email("x@gone.example"),
            _email("y@slow.example"),
            _email("z@other.example"),
            phone,
        )
    )
    applier = FakeMailCheckApplier()
    checks = {
        "acme.example": (OK, EmailHost.GOOGLE_WORKSPACE),
        "gone.example": (NO_MAIL, EmailHost.NONE),
        "slow.example": (TIMEOUT, None),
    }
    result = applier.apply(profile, checks)
    flags = [c.flags for c in result.contacts]
    assert flags[0] == {ContactFlag.MX_OK}
    assert flags[1] == {ContactFlag.MX_FAIL}
    assert flags[2] == frozenset()
    assert flags[3] == frozenset()
    assert result.contacts[4] == phone
    assert result.email_host is EmailHost.GOOGLE_WORKSPACE
    assert len(applier.calls) == 1
    failed_first = applier.apply(make_website_profile(contacts=(_email("y@slow.example"),)), checks)
    assert failed_first.email_host is None
    assert applier.apply(make_website_profile(), checks).email_host is None


async def test_job_signals_fan_out() -> None:
    signals = InMemoryJobSignals()
    job = JobId(uuid.UUID(int=1))
    other = JobId(uuid.UUID(int=2))
    stream = signals.subscribe(job)
    first = asyncio.ensure_future(anext(stream))
    await asyncio.sleep(0)
    await signals.publish(JobSignal(job_id=other, type=JobSignalType.STATUS))
    await signals.publish(JobSignal(job_id=job, type=JobSignalType.PROGRESS))
    assert (await first).type is JobSignalType.PROGRESS
    await stream.aclose()  # type: ignore[attr-defined]  # the fake returns an async generator
    assert len(signals.published) == 2
    await signals.publish(JobSignal(job_id=job, type=JobSignalType.CELL))


async def test_browsers_close_is_idempotent() -> None:
    browsers = FakeBrowsers(open_contexts=2)
    assert await browsers.close_contexts() == 2
    assert await browsers.close_contexts() == 0
    assert browsers.close_calls == 2


async def test_queue_delay_and_stats() -> None:
    queue = FakeTaskQueue()
    await queue.enqueue("run_job", {"job_id": "1"}, dedup_key="run_job:1", delay_s=30.0)
    await queue.enqueue("run_export", {"export_id": "2"})
    assert queue.enqueued[0].delay_s == 30.0
    assert await queue.stats() == QueueStats(ready={"run_job": 1, "run_export": 1})
    inline = FakeTaskQueue(handlers={"t": _noop})
    await inline.enqueue("t", {})
    assert await inline.stats() == QueueStats()


async def _noop(payload: object) -> None:
    del payload
