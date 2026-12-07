"""Every setting of a ``leadatlas`` subprocess, passed through the environment.

Nothing is inherited from the developer's shell except a few names Python and Chrome need
(``INHERITED``): an inherited ``LEADATLAS_*`` variable, a proxy variable or the ``.env`` of a
project folder would silently send the command somewhere else. Each subprocess runs in a
temporary folder, so the ``.env`` the command reads from its working directory does not exist.

Two kinds of values live here. ``BASE`` closes the real-network paths the product takes by
default, each with the path it closes; a test changes none of them. ``Origins`` points the
product's configurable clients at the loopback fake servers of a scenario.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

INHERITED = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "LC_ALL", "LC_CTYPE")
SECRET_KEY = "e2e-test-secret-key-0123456789abcdef0123456789"  # noqa: S105 - a test key
HEADED_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)
"""A headed Chrome user agent (a fixture value, not a spoof: nothing real receives it)."""

BASE: Mapping[str, str] = {
    # Search requests never leave the httpx transport: the default ``auto`` switches to the
    # in-page transport (real Chrome on https://www.google.com/maps) after a 403, a bot wall or
    # a consent page (maps/transport_page.py, AutoTransport).
    "LEADATLAS_MAPS_FAST_TRANSPORT": "httpx",
    # With no user agent the transport launches the installed headed Chrome to read its own
    # (maps/browser_manager.py, BrowserManager.user_agent).
    "LEADATLAS_MAPS_FAST_USER_AGENT": HEADED_UA,
    # Strategy Q opens each place's real maps URL (hard-coded www.google.com in
    # maps/parser_normalize.py) in headed Chrome: the detail stage of hybrid jobs and the
    # canary's detail probe (maps/detail.py, GoogleDetailEnricher._place_page).
    "LEADATLAS_MAPS_DETAIL_ALLOW_PLACE_PAGE": "false",
    # Rendering a site page launches headless Chrome behind an egress proxy that resolves with
    # the operating system (enrich/render/renderer.py). Zero renders per site keeps the crawler
    # on plain HTTP.
    "LEADATLAS_RENDER_MAX_PER_SITE": "0",
    # A worker's maintenance loop enqueues a canary search as soon as one is due
    # (reliability/canary_schedule.py, CanaryScheduler.due).
    "LEADATLAS_CANARY_ENABLED": "false",
}
"""Settings of every subprocess. They close real-network paths; tests never override them."""

PACING: Mapping[str, str] = {
    "LEADATLAS_GOOGLE_SEARCH_MIN_INTERVAL_S": "0",
    "LEADATLAS_GOOGLE_SEARCH_JITTER_S": "0",
    "LEADATLAS_NOMINATIM_MIN_INTERVAL_S": "0",
    "LEADATLAS_SITE_MIN_INTERVAL_S": "0",
    "LEADATLAS_CLI_PROGRESS_INTERVAL_S": "0.1",
    "LEADATLAS_QUEUE_POLL_INTERVAL_S": "0.1",
}
"""Real waits of the product that a test does not need; the fakes answer at once."""


@dataclass(frozen=True, slots=True)
class Origins:
    """The loopback fake servers a scenario runs, or ``None`` where a scenario has none.

    ``websites`` is the ``host:port`` of the fake website server (``site_fetch_gateway``) and
    ``dns`` the ``host:port`` of the fake DNS server (``dns_server``).
    """

    google: str | None = None
    nominatim: str | None = None
    websites: str | None = None
    dns: str | None = None


def environment(
    database_url: str, tmp: Path, origins: Origins, *, extra: Mapping[str, str] | None = None
) -> dict[str, str]:
    """The whole environment of one subprocess: inherited names, ``TMPDIR``, settings, origins."""
    env = {name: os.environ[name] for name in INHERITED if name in os.environ}
    env["TMPDIR"] = str(tmp)  # Chrome keeps its profile, and its sockets, under the test folder
    env.update(BASE)
    env.update(PACING)
    env.update(
        {
            "LEADATLAS_DATABASE_URL": database_url,
            "LEADATLAS_SECRET_KEY": SECRET_KEY,
            "LEADATLAS_EXPORT_DIR": str(tmp / "exports"),
        }
    )
    pointed = {
        "LEADATLAS_MAPS_GOOGLE_ORIGIN": origins.google,
        "LEADATLAS_NOMINATIM_BASE_URL": origins.nominatim,
        "LEADATLAS_SITE_FETCH_GATEWAY": origins.websites,
        "LEADATLAS_DNS_SERVER": origins.dns,
    }
    env.update({name: value for name, value in pointed.items() if value is not None})
    if extra is not None:
        protected = BASE.keys() & extra.keys()
        if protected:
            msg = f"a test may not override the network-closing settings {sorted(protected)}"
            raise ValueError(msg)
        env.update(extra)
    return env
