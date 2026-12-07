"""``DnsDomainVerifier``: the ``DomainVerifier`` port with cache and in-flight sharing (04 §9)."""

import asyncio
from collections import OrderedDict
from datetime import datetime, timedelta

from leadatlas.domain import CheckOutcome, Clock, EmailHost, MailCheck
from leadatlas.domain.settings.enrich import EnrichSettings
from leadatlas.enrich.extract.lists import FREE_MAIL_DOMAINS
from leadatlas.enrich.verify.mx_lookup import (
    DnspythonResolver,
    MxResolver,
    configured_dns_server,
    lookup_mail_domain,
    normalise_mail_domain,
)

MAX_CACHE_ENTRIES = 10_000
TIMEOUT_GRACE_S = 1.0
"""Extra time over ``dns_timeout_s`` before our own guard cancels a resolver call."""
SYNTAX_INVALID: MailCheck = (
    CheckOutcome(succeeded=True, valid=False, exists=None, reason="syntax: invalid domain"),
    None,
)
FREE_MAIL: MailCheck = (
    CheckOutcome(succeeded=True, valid=True, exists=True, reason="known: free-mail provider"),
    EmailHost.OTHER,
)


class DnsDomainVerifier:
    """Checks whether a domain can receive mail using DNS only (MX, then A/AAAA).

    Concluded results are cached ``mx_cache_ttl_s``; failed checks only
    ``mx_failure_cache_ttl_s``, so a resolver outage is never frozen as an answer. Concurrent
    calls for one domain share one lookup; ``dns_concurrency`` bounds parallel lookups.
    """

    def __init__(
        self, settings: EnrichSettings, clock: Clock, *, resolver: MxResolver | None = None
    ) -> None:
        self._settings = settings
        self._clock = clock
        self._resolver = resolver or DnspythonResolver(
            settings.dns_timeout_s, server=configured_dns_server(settings)
        )
        self._cache: OrderedDict[str, tuple[datetime, MailCheck]] = OrderedDict()
        self._inflight: dict[str, asyncio.Task[MailCheck]] = {}
        self._semaphore = asyncio.Semaphore(settings.dns_concurrency)

    async def check_mail_domain(self, domain: str) -> MailCheck:
        """Check the mail setup of ``domain``; DNS failures give ``succeeded=False``."""
        name = normalise_mail_domain(domain)
        if name is None:
            return SYNTAX_INVALID
        if name in FREE_MAIL_DOMAINS:
            return FREE_MAIL
        cached = self._cached(name)
        if cached is not None:
            return cached
        task = self._inflight.get(name)
        if task is None:
            task = asyncio.create_task(self._lookup(name))
            self._inflight[name] = task
            task.add_done_callback(lambda _: self._inflight.pop(name, None))
        return await asyncio.shield(task)

    async def aclose(self) -> None:
        """Cancel and await every lookup still in flight."""
        tasks = list(self._inflight.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _cached(self, name: str) -> MailCheck | None:
        entry = self._cache.get(name)
        if entry is None:
            return None
        expires_at, result = entry
        if self._clock.now() >= expires_at:
            del self._cache[name]
            return None
        self._cache.move_to_end(name)
        return result

    async def _lookup(self, name: str) -> MailCheck:
        async with self._semaphore:
            try:
                async with asyncio.timeout(self._settings.dns_timeout_s + TIMEOUT_GRACE_S):
                    result = await lookup_mail_domain(self._resolver, name)
            except TimeoutError:
                result = (CheckOutcome(succeeded=False, reason="dns: timeout"), None)
        self._store(name, result)
        return result

    def _store(self, name: str, result: MailCheck) -> None:
        concluded = result[0].succeeded
        ttl = self._settings.mx_cache_ttl_s if concluded else self._settings.mx_failure_cache_ttl_s
        self._cache[name] = (self._clock.now() + timedelta(seconds=ttl), result)
        self._cache.move_to_end(name)
        while len(self._cache) > MAX_CACHE_ENTRIES:
            self._cache.popitem(last=False)
