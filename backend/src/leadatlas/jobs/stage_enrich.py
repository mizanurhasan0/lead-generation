"""Enrich stage (06 A4.7): crawl each distinct website domain once, verify mail domains.

Website failures are data in ``fetch_status``; they never stop the job and never touch a
Google breaker. Site pacing and breaker records happen inside ``enrich`` per request.
"""

import asyncio
from dataclasses import dataclass

import structlog

from leadatlas.domain import (
    ContactFlag,
    ContactKind,
    EnrichMode,
    LeadFilter,
    LeadSort,
    ListingHints,
    MailCheck,
    StopReason,
    WebsiteKind,
    WebsiteProfile,
)
from leadatlas.jobs.context import ErrorBudget, RunContext
from leadatlas.jobs.deps import Deps

MX_FLAGS = frozenset({ContactFlag.MX_OK, ContactFlag.MX_FAIL})
DEPTH = {mode: index for index, mode in enumerate(EnrichMode)}
"""``EnrichMode`` declaration order is depth order (01 section 2)."""

_log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class SiteWork:
    """One domain to enrich: the nearest listing's URL and hints."""

    domain: str
    start_url: str
    hints: ListingHints


def usable(cached: WebsiteProfile | None, mode: EnrichMode) -> bool:
    """A cached profile is reused only without ``mismatch`` and when it is at least as deep."""
    return cached is not None and not cached.mismatch and DEPTH[cached.enrich_mode] >= DEPTH[mode]


def unverified_mail_domains(profile: WebsiteProfile) -> tuple[str, ...]:
    """Distinct domains of emails that carry neither ``MX_OK`` nor ``MX_FAIL``."""
    domains: dict[str, None] = {}
    for contact in profile.contacts:
        if contact.kind is ContactKind.EMAIL and not contact.flags & MX_FLAGS:
            domains[contact.value.rpartition("@")[2]] = None
    return tuple(domains)


class EnrichStage:
    """One run of the enrich stage."""

    def __init__(self, deps: Deps, ctx: RunContext) -> None:
        self._deps = deps
        self._ctx = ctx
        self._errors = ErrorBudget(
            deps.settings.error_budget_consecutive, deps.settings.error_budget_total
        )
        self._mail: dict[str, asyncio.Future[MailCheck]] = {}

    async def run(self) -> None:
        """Build the domain map (nearest listing first) and enrich every domain."""
        work = await self._domain_map()
        self._ctx.progress.set(websites_total=len(work), websites_done=0)
        async with asyncio.TaskGroup() as group:
            for item in work:
                group.create_task(self._site(item))

    async def _domain_map(self) -> list[SiteWork]:
        deps, ctx = self._deps, self._ctx
        flt = LeadFilter(
            job_id=ctx.job.id,
            in_area=True,
            website_kind=frozenset({WebsiteKind.SITE}),
            sort=LeadSort.DISTANCE,
        )
        area = ctx.require_area()
        found: dict[str, SiteWork] = {}
        async for lead in deps.businesses.stream(flt):
            url = lead.place.website_url
            domain = None if url is None else deps.classifier.registrable_domain(url)
            if url is None or domain is None or domain in found:
                continue
            place = lead.place
            hints = ListingHints(
                name=place.name,
                phone_e164=None if lead.phone is None else lead.phone.e164,
                category=place.primary_category,
                country_code=place.address.country_code
                or area.country_code
                or ctx.spec.country_code,
            )
            found[domain] = SiteWork(domain=domain, start_url=url, hints=hints)
        return list(found.values())

    async def _site(self, item: SiteWork) -> None:
        deps, ctx = self._deps, self._ctx
        async with deps.gates.sites:
            if ctx.stop.stage_stopped():
                return
            with structlog.contextvars.bound_contextvars(target=f"site:{item.domain}"):
                try:
                    await self._enrich(item)
                except Exception:  # boundary: one site (06 A4.11); nothing saved for it
                    _log.error("site.failed", domain=item.domain, exc_info=True)
                    ctx.counters["site_failed"] += 1
                    if self._errors.record_error():
                        ctx.stop.request(StopReason.ERROR_BUDGET, scope="stage")
                    return
                self._errors.record_ok()
                ctx.progress.add("websites_done")

    async def _enrich(self, item: SiteWork) -> None:
        deps, spec = self._deps, self._ctx.spec
        cached = await deps.websites.get_fresh(item.domain, deps.settings.website_cache_ttl_s)
        crawled = not usable(cached, spec.enrich_mode)
        if cached is None or crawled:
            profile = await deps.crawler.crawl(item.start_url, item.hints, spec.enrich_mode)
        else:
            profile = cached
        before = profile
        if spec.verify_emails:
            profile = await self._verify(profile)
        if not spec.detect_tech and profile.tech is not None:
            profile = profile.model_copy(update={"tech": None})
        if crawled or profile != before:
            await deps.websites.save(profile)

    async def _verify(self, profile: WebsiteProfile) -> WebsiteProfile:
        domains = unverified_mail_domains(profile)
        if not domains:
            return profile
        checks = {domain: await self._mail_check(domain) for domain in domains}
        return self._deps.mail_checks.apply(profile, checks)

    async def _mail_check(self, domain: str) -> MailCheck:
        """Check each mail domain once per run; concurrent askers share the first check."""
        pending = self._mail.get(domain)
        if pending is not None:
            return await asyncio.shield(pending)
        future: asyncio.Future[MailCheck] = asyncio.get_running_loop().create_future()
        self._mail[domain] = future
        try:
            result = await self._deps.verifier.check_mail_domain(domain)
        except asyncio.CancelledError:
            del self._mail[domain]
            future.cancel()
            raise
        except Exception as exc:
            del self._mail[domain]
            future.set_exception(exc)
            future.exception()  # retrieved here; other askers re-raise it themselves
            raise
        future.set_result(result)
        return result


async def run_enrich(deps: Deps, ctx: RunContext) -> None:
    """Run the enrich stage of ``ctx``'s job."""
    await EnrichStage(deps, ctx).run()
