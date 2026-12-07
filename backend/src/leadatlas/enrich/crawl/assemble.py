"""Building ``WebsiteProfile`` (04-enrich.md sections 11.1 and 11.2)."""

from dataclasses import dataclass

from leadatlas.domain import Contact, FetchStatus, TechProfile, WebsiteProfile
from leadatlas.enrich.crawl.state import CrawlRun
from leadatlas.enrich.fetch.htmlinfo import PageInfo, collapse
from leadatlas.enrich.fetch.urls import UrlRejected

MAX_TITLE = 300
MAX_DESCRIPTION = 500
MAX_DOMAIN = 253
ROBOTS_ERROR = "robots: disallowed"
SOCIAL_ERROR = "redirect: social profile"


@dataclass(slots=True)
class Outcome:
    """What the crawl produced, before it becomes a profile."""

    start_url: str
    final_url: str | None = None
    home: PageInfo | None = None
    home_error: str | None = None
    contacts: tuple[Contact, ...] = ()
    tech: TechProfile | None = None
    mismatch_error: str | None = None
    social: bool = False
    robots_blocked: bool = False
    home_status: FetchStatus | None = None


def _clip(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    text = collapse(value)[:limit].strip()
    return text or None


def title_of(page: PageInfo | None) -> str | None:
    """Homepage ``<title>``, else ``og:title``; collapsed, at most 300 chars."""
    if page is None:
        return None
    return _clip(page.title, MAX_TITLE) or _clip(page.meta.get("og:title"), MAX_TITLE)


def description_of(page: PageInfo | None) -> str | None:
    """Homepage meta description, else ``og:description``; collapsed, at most 500 chars."""
    if page is None:
        return None
    return _clip(page.meta.get("description"), MAX_DESCRIPTION) or _clip(
        page.meta.get("og:description"), MAX_DESCRIPTION
    )


def fallback_domain(host: str, raw: str) -> str:
    """Return the profile domain when no registrable domain exists (4.2)."""
    value = (host or raw.strip()[:MAX_DOMAIN]).lower()
    return value.removeprefix("www.")


def unusable_profile(
    run: CrawlRun, domain: str, start_url: str, rejected: UrlRejected
) -> WebsiteProfile:
    """Return the profile of a URL that failed 04 section 1.1 (no fetch was made)."""
    return WebsiteProfile(
        domain=domain, start_url=start_url, fetch_status=rejected.status, enrich_mode=run.mode,
        pages_crawled=0, contacts=(), error=rejected.error, crawled_at=run.clock.now(),
    )  # fmt: skip


def _error(run: CrawlRun, outcome: Outcome) -> str | None:
    if outcome.mismatch_error is not None:
        return outcome.mismatch_error
    if run.site_blocked is not None:
        return run.site_blocked
    if run.stop_error:
        return run.stop_error
    if outcome.social:
        return SOCIAL_ERROR
    if outcome.home is None:
        return (
            ROBOTS_ERROR if outcome.robots_blocked and run.attempts == 0 else run.best_outcome()[1]
        )
    return outcome.home_error


def build_profile(run: CrawlRun, outcome: Outcome) -> WebsiteProfile:
    """Assemble the profile; ``fetch_status`` is the best status of every attempt (11.2)."""
    status = run.best_outcome()[0]
    if outcome.home is None and outcome.robots_blocked and run.attempts == 0:
        status = FetchStatus.ERROR
    if outcome.mismatch_error is not None and outcome.home_status is not None:
        status = outcome.home_status
    return WebsiteProfile(
        domain=run.input_domain,
        start_url=outcome.start_url,
        final_url=outcome.final_url,
        fetch_status=status,
        enrich_mode=run.mode,
        pages_crawled=run.pages_crawled,
        title=title_of(outcome.home),
        description=description_of(outcome.home),
        contacts=() if outcome.mismatch_error else outcome.contacts,
        tech=None if outcome.mismatch_error else outcome.tech,
        mismatch=outcome.mismatch_error is not None,
        email_host=None,
        error=_error(run, outcome),
        crawled_at=run.clock.now(),
    )
