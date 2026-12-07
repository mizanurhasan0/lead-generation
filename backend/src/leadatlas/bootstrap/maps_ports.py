"""The real ``MapsFactory``: the collectors of every mode over one ``BrowserManager``.

Nothing is launched or sent here. Chrome starts on first use, and the fast transport reads the
installed Chrome's user agent lazily, so building the ports touches neither a browser nor the
network.
"""

from leadatlas.domain import CollectMode
from leadatlas.jobs.container import Closer, MapsContext, MapsPorts
from leadatlas.maps import (
    BrowserCollector,
    BrowserManager,
    FastCollector,
    GoogleDetailEnricher,
    HybridCollector,
    MapsDeps,
    MapsTuning,
    PlaywrightLauncher,
    build_fast_transport,
)
from leadatlas.maps.browser import BrowserLauncher
from leadatlas.maps.transport import GoogleTransport


def build_maps_ports(
    context: MapsContext,
    *,
    launcher: BrowserLauncher | None = None,
    transport: GoogleTransport | None = None,
) -> MapsPorts:
    """Build the FAST, DETAILED and HYBRID collectors, the detail enricher and the browser owner.

    ``HYBRID`` wraps the very ``DETAILED`` collector, so it keeps the browser fallback (X9).
    ``launcher`` and ``transport`` are the seams of tests; production uses ``PlaywrightLauncher``
    and the transport named by ``maps_fast_transport``.
    """
    tuning = MapsTuning.from_settings(context.settings)
    deps = MapsDeps(
        context.parser, context.clock, context.rng, context.limiter, context.proxies, tuning
    )
    browsers = BrowserManager(
        tuning, context.clock, launcher if launcher is not None else PlaywrightLauncher()
    )
    # Every Maps request, page and place link follows maps_google_origin (the real Google by
    # default), so the offline tests can point the whole module at their fake server.
    origin = context.settings.maps_google_origin
    if transport is None:
        transport = build_fast_transport(tuning, browsers, context.clock, origin=origin)
    fast = FastCollector(deps, transport, origin=origin)
    browser = BrowserCollector(deps, browsers, origin=origin)
    hybrid = HybridCollector(
        fast, browser, rate_limiter=context.limiter, clock=context.clock, tuning=tuning
    )
    return MapsPorts(
        collectors={
            CollectMode.FAST: fast,
            CollectMode.DETAILED: browser,
            CollectMode.HYBRID: hybrid,
        },
        detail=GoogleDetailEnricher(deps, transport, browsers, origin=origin),
        browsers=(browsers,),
        aclose=_closer(transport, browsers),
    )


def _closer(transport: GoogleTransport, browsers: BrowserManager) -> Closer:
    """Close the transport first (it may hold a browser session), then the browser and driver."""

    async def aclose() -> None:
        try:
            # The transport protocol has no ``aclose``; the concrete ones close their clients.
            closer = getattr(transport, "aclose", None)
            if closer is not None:
                await closer()
        finally:
            await browsers.aclose()

    return aclose
