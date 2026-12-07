# ruff: noqa: E501 - page scripts are long one-liners
"""Real Chrome sends nothing that bypasses the egress proxy: no WebRTC UDP, no QUIC.

The egress proxy only sees TCP that Chrome sends to it. STUN and TURN over UDP, and QUIC
(HTTP/3, WebTransport), would go straight from Chrome to any address, so the launcher turns
them off (``CHROME_ARGS``). A UDP listener on 127.0.0.1 stands in for an internal service and
must receive zero datagrams; TURN over TCP has to go through the egress and is refused there.
Marked ``browser``; nothing leaves 127.0.0.1.
"""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import pytest

from leadatlas.domain import FetchStatus, Proxy, Settings
from leadatlas.enrich.render.egress import EgressLike, EgressProxy
from leadatlas.enrich.render.hosts import HostTable
from leadatlas.enrich.render.renderer import PlaywrightPageRenderer
from tests.fakes import FakeCircuitBreaker, FakeClock, FakeRateLimiter
from tests.unit.enrich.fetch.helpers import PUBLIC_IP, FakeResolver
from tests.unit.enrich.fetch.loopback import LoopbackServer, mapped_connector

pytestmark = pytest.mark.browser

SITE = "http://shop.example-cafe.com:8080/"
TEXT = "Fresh bread and coffee every morning in Austin. " * 10
# The page only becomes "ready" (200+ chars of text) once ICE gathering is over, so the
# renderer is still on the page while Chrome would be sending STUN/TURN packets.
READY_AFTER_ICE = (
    "function ready() { document.getElementById('t').textContent = '" + TEXT + "'; }"
    "setTimeout(ready, 4000);"
)
PEER = (
    "var pc = new RTCPeerConnection({iceServers: [{SERVER}]{POLICY}});"
    "pc.onicegatheringstatechange = function () { if (pc.iceGatheringState === 'complete') setTimeout(ready, 300); };"
    "pc.createDataChannel('x'); pc.createOffer().then(function (o) { return pc.setLocalDescription(o); }).catch(ready);"
)
VECTORS = {
    "stun": ("{urls: 'stun:127.0.0.1:{U}'}", ""),
    "stun_many": ("{urls: ['stun:127.0.0.1:{U}', 'stun:[::1]:{U}', 'stun:localhost:{U}']}", ""),
    "turn_udp": (
        "{urls: 'turn:127.0.0.1:{U}?transport=udp', username: 'attacker', credential: 'p'}",
        ", iceTransportPolicy: 'relay'",
    ),
    "turn_default": (
        "{urls: 'turn:127.0.0.1:{U}', username: 'attacker', credential: 'p'}",
        ", iceTransportPolicy: 'relay'",
    ),
    "turn_tcp": (
        "{urls: 'turn:127.0.0.1:{T}?transport=tcp', username: 'attacker', credential: 'p'}",
        ", iceTransportPolicy: 'relay'",
    ),
    "turns_tcp": (
        "{urls: 'turns:127.0.0.1:{T}?transport=tcp', username: 'attacker', credential: 'p'}",
        ", iceTransportPolicy: 'relay'",
    ),
}
WEBTRANSPORT = (
    "try { new WebTransport('https://127.0.0.1:{U}/x').ready.catch(function () {}); } catch (e) {}"
    "setTimeout(ready, 1500);"
)


class Datagrams(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.received: list[tuple[int, tuple[str, int]]] = []

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.received.append((len(data), addr))


@dataclass
class World:
    udp: Datagrams
    internal: LoopbackServer
    site: LoopbackServer
    renderer: PlaywrightPageRenderer
    egresses: list[EgressProxy] = field(default_factory=list)


def _page(vector: str, udp_port: int, tcp_port: int) -> bytes:
    if vector == "webtransport":
        script = WEBTRANSPORT
    else:
        server, policy = VECTORS[vector]
        script = PEER.replace("{SERVER}", server).replace("{POLICY}", policy)
    script = READY_AFTER_ICE + script.replace("{U}", str(udp_port)).replace("{T}", str(tcp_port))
    return (
        f"<html><body><h1>Cafe</h1><p id='t'></p><script>{script}</script></body></html>".encode()
    )


@pytest.fixture
async def world(request: pytest.FixtureRequest) -> AsyncIterator[World]:
    loop = asyncio.get_running_loop()
    transports: list[asyncio.DatagramTransport] = []
    udp = Datagrams()
    for host in ("127.0.0.1", "::1"):  # one port on both loopbacks
        port = transports[0].get_extra_info("sockname")[1] if transports else 0
        try:
            transport, _ = await loop.create_datagram_endpoint(lambda: udp, local_addr=(host, port))
        except OSError:
            continue  # no IPv6 loopback here: the IPv4 listener still counts
        transports.append(transport)
    udp_port = transports[0].get_extra_info("sockname")[1]
    internal = await LoopbackServer(lambda _p, _h: (200, {}, b"secret")).start()
    page = _page(request.param, udp_port, internal.port)
    site = await LoopbackServer(lambda _p, _h: (200, {"Content-Type": "text/html"}, page)).start()
    egresses: list[EgressProxy] = []

    def egress(hosts: HostTable, upstream: Proxy | None) -> EgressLike:
        made = EgressProxy(
            hosts, Settings().fetch_allowed_ports, upstream=upstream,
            connector=mapped_connector({PUBLIC_IP: site.port}, []),
        )  # fmt: skip
        egresses.append(made)
        return made

    renderer = PlaywrightPageRenderer(
        Settings(), FakeRateLimiter(), FakeCircuitBreaker(), FakeClock(),
        resolver=FakeResolver({}, default=(PUBLIC_IP,)), egress=egress,
    )  # fmt: skip
    yield World(udp, internal, site, renderer, egresses)
    await renderer.aclose()
    await site.aclose()
    await internal.aclose()
    for transport in transports:
        transport.close()


@pytest.mark.parametrize("world", [*VECTORS, "webtransport"], indirect=True)
async def test_no_udp_or_direct_connection_leaves_chrome(world: World) -> None:
    result = await world.renderer.render(SITE, timeout_s=20)
    await asyncio.sleep(0.5)  # late datagrams would still arrive here
    assert result.status is FetchStatus.RENDERED, result.error
    assert result.html is not None
    assert "Fresh bread" in result.html  # the page really ran its script
    assert world.udp.received == []
    assert world.internal.connections == 0
