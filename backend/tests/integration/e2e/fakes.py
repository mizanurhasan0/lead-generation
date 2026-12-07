"""The three fake servers of a search scenario, and the product pointed at them.

``fakes`` starts the fake Google server, the fake websites with the geocoder, and the fake DNS
server on loopback, then gives their addresses to the product (``E2e.point``) and opens exactly
their ports to the network guard (``E2e.open_ports``). Nothing else is reachable afterwards.
"""

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass

from tests.fakes.dns_server import (
    IMPLICIT_MX,
    NOT_FOUND,
    NULL_MX,
    SERVFAIL,
    DnsAnswer,
    FakeDnsServer,
    mx,
)
from tests.fakes.google_server import FakeGoogleServer, Reply, SeenRequest
from tests.fakes.website_server import FakeWebServer, Site
from tests.integration.e2e.scenario import E2e

Answer = Callable[[SeenRequest], Reply]
"""The behaviour of the fake Google server: one scripted answer per search request."""

MAIL: Mapping[str, DnsAnswer] = {
    "brightsidebakery.com": mx("mail.brightsidebakery.com."),
    "northwindplumbing.com": mx("smtp.google.com."),
    "harborautorepair.com": NULL_MX,
    "myexample.com": SERVFAIL,
    "polyglotdental.com": NOT_FOUND,
    "cedarlanevet.com": IMPLICIT_MX,
    "lindenhof-physio.de": mx("mx.lindenhof-physio.de."),
    "pixelstudio.io": mx("mx.pixelstudio.io."),
}
"""The mail domains of the scenario sites: the Austin ones give one answer of every kind of 04
section 9; the only address the Dhaka sites print belongs to their web designer."""


@dataclass(frozen=True, slots=True)
class Fakes:
    """The running fake servers and their request logs."""

    google: FakeGoogleServer
    web: FakeWebServer
    dns: FakeDnsServer


@asynccontextmanager
async def fakes(
    e2e: E2e, sites: Sequence[Site], answer: Answer, *, mail: Mapping[str, DnsAnswer] = MAIL
) -> AsyncIterator[Fakes]:
    """Run the fake servers for a scenario over ``sites`` and point the product at them."""
    async with (
        FakeGoogleServer(behaviour=answer) as google,
        FakeWebServer(sites) as web,
        FakeDnsServer(zones=dict(mail)) as dns,
    ):
        e2e.point(google=google.origin, nominatim=web.origin, websites=web.gateway, dns=dns.address)
        e2e.open_ports(tcp=(google.port, web.port), udp=(dns.port,))
        yield Fakes(google, web, dns)
