"""Fakes for pure processing ports and job plumbing: classifier, mail checks, signals, browsers."""

import asyncio
from collections.abc import AsyncIterator, Mapping
from urllib.parse import urlsplit

from leadatlas.domain import (
    ContactFlag,
    ContactKind,
    JobId,
    JobSignal,
    MailCheck,
    WebsiteKind,
    WebsiteProfile,
)

MX_FLAGS = frozenset({ContactFlag.MX_OK, ContactFlag.MX_FAIL})


class FakeWebsiteClassifier:
    """Classifies by a script keyed by URL; otherwise ``None`` is ``NONE`` and the rest ``SITE``.

    ``registrable_domain`` lower-cases the host and strips one leading ``www.``; it does not
    know public suffixes, which is enough for test domains such as ``acme.example``.
    """

    def __init__(self, kinds: Mapping[str, WebsiteKind] | None = None) -> None:
        self._kinds = dict(kinds or {})
        self.classified: list[str | None] = []

    def classify(self, url: str | None) -> WebsiteKind:
        """Return the scripted kind of ``url``."""
        self.classified.append(url)
        if url is None or not url.strip():
            return WebsiteKind.NONE
        return self._kinds.get(url, WebsiteKind.SITE)

    def registrable_domain(self, url_or_host: str) -> str | None:
        """Return the host of ``url_or_host`` without ``www.``, or ``None`` when there is none."""
        text = url_or_host if "://" in url_or_host else f"http://{url_or_host}"
        host = (urlsplit(text).hostname or "").lower().removeprefix("www.")
        return host or None


class FakeMailCheckApplier:
    """Applies the flag rule of 04-enrich.md 11.3 without reordering contacts; records calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[WebsiteProfile, Mapping[str, MailCheck]]] = []

    def apply(self, profile: WebsiteProfile, checks: Mapping[str, MailCheck]) -> WebsiteProfile:
        """Return ``profile`` with MX flags and ``email_host`` taken from ``checks``."""
        self.calls.append((profile, dict(checks)))
        contacts = []
        for contact in profile.contacts:
            check = checks.get(_mail_domain(contact.value))
            if contact.kind is not ContactKind.EMAIL or check is None:
                contacts.append(contact)
                continue
            outcome, _ = check
            flags = set(contact.flags - MX_FLAGS)
            if outcome.succeeded and outcome.exists is True:
                flags.add(ContactFlag.MX_OK)
            elif outcome.succeeded and (outcome.exists is False or outcome.valid is False):
                flags.add(ContactFlag.MX_FAIL)
            contacts.append(contact.model_copy(update={"flags": frozenset(flags)}))
        emails = [c for c in profile.contacts if c.kind is ContactKind.EMAIL]
        first = checks.get(_mail_domain(emails[0].value)) if emails else None
        host = first[1] if first is not None and first[0].succeeded else None
        return profile.model_copy(update={"contacts": tuple(contacts), "email_host": host})


def _mail_domain(value: str) -> str:
    return value.rpartition("@")[2]


class InMemoryJobSignals:
    """Keeps every published signal and fans it out to live subscribers of the same job."""

    def __init__(self) -> None:
        self.published: list[JobSignal] = []
        self._subscribers: dict[JobId, list[asyncio.Queue[JobSignal]]] = {}

    async def publish(self, signal: JobSignal) -> None:
        """Record ``signal`` and hand it to the job's subscribers."""
        self.published.append(signal)
        for queue in self._subscribers.get(signal.job_id, []):
            queue.put_nowait(signal)

    async def subscribe(self, job_id: JobId) -> AsyncIterator[JobSignal]:
        """Yield signals published for ``job_id`` after the subscription started."""
        queue: asyncio.Queue[JobSignal] = asyncio.Queue()
        self._subscribers.setdefault(job_id, []).append(queue)
        try:
            while True:
                yield await queue.get()
        finally:
            self._subscribers[job_id].remove(queue)


class FakeBrowsers:
    """A browser owner with a settable number of open contexts; records ``close_contexts``."""

    def __init__(self, open_contexts: int = 0) -> None:
        self.open_contexts = open_contexts
        self.close_calls = 0

    async def close_contexts(self) -> int:
        """Close every open context and return how many there were."""
        self.close_calls += 1
        closed, self.open_contexts = self.open_contexts, 0
        return closed
