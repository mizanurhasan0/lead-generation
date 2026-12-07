"""``leadatlas enrich-site URL``: debug one website crawl; nothing is stored (07 §13.1).

Without ``--show-values`` only statuses and counts are printed (07 §14.4). ``--show-values``
is a human debugging aid that prints extracted values; agents must not use it.
"""

from collections import Counter
from typing import Annotated, Final
from urllib.parse import urlsplit

import typer
from pydantic import ValidationError

from leadatlas.cli.exits import ExitCode, UsageProblem
from leadatlas.cli.options import validation_problem
from leadatlas.cli.runtime import run_async
from leadatlas.cli.state import AppState, app_state
from leadatlas.domain import ContactKind, EnrichMode, JsonValue, ListingHints, WebsiteProfile
from leadatlas.export import WEBSITE_OK_STATUSES

_SCHEMES: Final = ("http", "https")


def default_name(url: str) -> str:
    """The domain label of the URL's host (``www.`` dropped), e.g. ``example``."""
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    return host.split(".")[0] or host


def _platforms(profile: WebsiteProfile) -> dict[str, int]:
    counted = Counter(c.platform.value for c in profile.contacts if c.platform is not None)
    return dict(sorted(counted.items()))


def _counts(profile: WebsiteProfile) -> dict[str, JsonValue]:
    kinds = Counter(c.kind.value for c in profile.contacts)
    return {
        **{kind.value: kinds.get(kind.value, 0) for kind in ContactKind},
        "platforms": _platforms(profile),
    }


def _values(profile: WebsiteProfile) -> list[JsonValue]:
    return [
        {
            "kind": c.kind.value,
            "platform": None if c.platform is None else c.platform.value,
            "value": c.value,
        }
        for c in profile.contacts
    ]


async def _run(state: AppState, url: str, hints: ListingHints, mode: EnrichMode, show: bool) -> int:
    async with state.factories.runtime(state.settings()) as rt:
        started = rt.clock.now()
        profile = await rt.crawler.crawl(url, hints, mode)
        elapsed = (rt.clock.now() - started).total_seconds()
    counts = _counts(profile)
    data: dict[str, JsonValue] = {
        "fetch_status": profile.fetch_status.value,
        "pages_crawled": profile.pages_crawled,
        "mismatch": profile.mismatch,
        "elapsed_s": round(elapsed, 3),
        "contacts": counts,
    }
    if show:
        data["values"] = _values(profile)
    state.result_json(data)
    platforms = _platforms(profile)
    per_platform = ", ".join(f"{k} {v}" for k, v in platforms.items()) or "none"
    state.result(
        f"Fetch      {profile.fetch_status.value}   pages {profile.pages_crawled}   "
        f"mismatch {'yes' if profile.mismatch else 'no'}   elapsed {elapsed:.1f} s"
    )
    state.result(
        "Contacts   "
        + ", ".join(f"{k.value} {counts[k.value]}" for k in ContactKind)
        + f"   social platforms: {per_platform}"
    )
    if show:
        for c in profile.contacts:
            platform = "" if c.platform is None else f" ({c.platform.value})"
            state.result(f"  {c.kind.value}{platform}: {c.value}")
    return ExitCode.OK if profile.fetch_status in WEBSITE_OK_STATUSES else ExitCode.FAILURE


def enrich_site(  # noqa: PLR0913, PLR0917 - Typer maps each option to one parameter
    ctx: typer.Context,
    url: Annotated[str, typer.Argument(help="Website URL (http or https).")],
    mode: Annotated[EnrichMode, typer.Option("--mode")] = EnrichMode.KEY_PAGES,
    name: Annotated[str | None, typer.Option("--name", help="Default: the domain label.")] = None,
    phone: Annotated[str | None, typer.Option("--phone", help="Listing phone, E.164.")] = None,
    category: Annotated[str | None, typer.Option("--category")] = None,
    country: Annotated[str | None, typer.Option("--country", help="ISO alpha-2.")] = None,
    show_values: Annotated[
        bool, typer.Option("--show-values", help="Print extracted values (for humans only).")
    ] = False,
) -> int:
    """Crawl one website with the real crawler and print what was found; nothing is stored."""
    if urlsplit(url).scheme.lower() not in _SCHEMES:
        raise UsageProblem("URL must start with http:// or https://")
    if mode is EnrichMode.OFF:
        raise UsageProblem("--mode off crawls nothing; use homepage, key_pages or deep")
    try:
        hints = ListingHints(
            name=name or default_name(url),
            phone_e164=phone,
            category=category,
            country_code=country,
        )
    except ValidationError as exc:
        raise validation_problem(exc) from exc
    return run_async(_run(app_state(ctx), url, hints, mode, show_values))
