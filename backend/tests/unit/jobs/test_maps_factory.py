"""The real ``MapsFactory`` of the composition root (R5.1): one collector per mode, one browser.

Nothing here launches Chrome, opens a connection or sends a request: the launcher and the
transport are spies where the factory allows injection, and side effects are forbidden
otherwise.
"""

import socket

import asyncpg  # type: ignore[import-untyped]  # asyncpg ships no type stubs
import playwright.async_api
import pytest

from leadatlas import bootstrap
from leadatlas.domain import CollectMode
from leadatlas.maps import (
    BrowserCollector,
    BrowserManager,
    FastCollector,
    GoogleDetailEnricher,
    HybridCollector,
)
from leadatlas.maps.transport_page import AutoTransport, InPageTransport
from tests.unit.jobs.bootstrap_support import (
    SpyLauncher,
    SpyMaps,
    SpyTransport,
    maps_context,
    refuse,
    settings,
)


def test_factory_builds_one_collector_per_mode() -> None:
    ports = bootstrap.build_maps_ports(maps_context(settings()), launcher=SpyLauncher())
    assert set(ports.collectors) == set(CollectMode)
    assert isinstance(ports.collectors[CollectMode.FAST], FastCollector)
    assert isinstance(ports.collectors[CollectMode.DETAILED], BrowserCollector)
    assert isinstance(ports.collectors[CollectMode.HYBRID], HybridCollector)
    for mode, collector in ports.collectors.items():
        assert collector.mode is mode
    assert isinstance(ports.detail, GoogleDetailEnricher)
    assert [type(owner) for owner in ports.browsers] == [BrowserManager]


def test_hybrid_keeps_the_browser_fallback() -> None:
    ports = bootstrap.build_maps_ports(maps_context(settings()), launcher=SpyLauncher())
    hybrid = ports.collectors[CollectMode.HYBRID]
    assert isinstance(hybrid, HybridCollector)
    # The browser side of the hybrid is the DETAILED collector, never the fast one (X9).
    assert hybrid._browser is ports.collectors[CollectMode.DETAILED]


def test_factory_reads_its_tuning_from_settings() -> None:
    default = bootstrap.build_maps_ports(maps_context(settings()), launcher=SpyLauncher())
    fast = default.collectors[CollectMode.FAST]
    assert isinstance(fast, FastCollector)
    assert isinstance(fast._transport, AutoTransport)  # maps_fast_transport defaults to "auto"
    in_page = bootstrap.build_maps_ports(
        maps_context(settings(maps_fast_transport="in_page")), launcher=SpyLauncher()
    )
    other = in_page.collectors[CollectMode.FAST]
    assert isinstance(other, FastCollector)
    assert isinstance(other._transport, InPageTransport)


def test_collectors_and_transport_receive_the_configured_origin() -> None:
    origin = "http://127.0.0.1:8765"
    cfg = settings(maps_google_origin=origin, maps_fast_transport="in_page")
    ports = bootstrap.build_maps_ports(maps_context(cfg), launcher=SpyLauncher())
    fast, browser = ports.collectors[CollectMode.FAST], ports.collectors[CollectMode.DETAILED]
    assert isinstance(fast, FastCollector)
    assert fast._url == f"{origin}/search"  # the paged search requests
    assert isinstance(fast._transport, InPageTransport)
    assert fast._transport._home == f"{origin}/maps?hl=en"  # the page the in-page fetch lives on
    assert isinstance(browser, BrowserCollector)
    assert browser._origin == origin  # the direct navigations
    assert isinstance(ports.detail, GoogleDetailEnricher)
    assert ports.detail._origin == origin  # the preview request and the place pages


async def test_maps_ports_aclose_closes_the_transport_then_the_browser_manager() -> None:
    log: list[str] = []
    launcher, transport = SpyLauncher(log), SpyTransport(log)
    ports = bootstrap.build_maps_ports(
        maps_context(settings()), launcher=launcher, transport=transport
    )
    assert ports.aclose is not None
    await ports.aclose()
    assert log == ["transport", "launcher"]
    assert (launcher.launches, transport.requests) == (0, 0)


async def test_maps_ports_closes_the_browser_even_if_the_transport_refuses() -> None:
    launcher, transport = SpyLauncher(), SpyTransport(fails=True)
    ports = bootstrap.build_maps_ports(
        maps_context(settings()), launcher=launcher, transport=transport
    )
    assert ports.aclose is not None
    with pytest.raises(RuntimeError, match="refused to close"):
        await ports.aclose()
    assert launcher.closed == 1


async def test_container_uses_the_real_factory_by_default() -> None:
    container = bootstrap.build_container(settings(), "cli")
    try:
        deps = container.deps
        assert deps is not None
        collectors = deps.collectors
        assert isinstance(collectors[CollectMode.FAST], FastCollector)
        assert isinstance(collectors[CollectMode.DETAILED], BrowserCollector)
        hybrid = collectors[CollectMode.HYBRID]
        assert isinstance(hybrid, HybridCollector)
        assert hybrid._browser is collectors[CollectMode.DETAILED]
        assert isinstance(deps.detail, GoogleDetailEnricher)
        assert isinstance(deps.browsers[0], BrowserManager)
    finally:
        await container.aclose()


async def test_construction_launches_no_chrome_and_opens_no_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(asyncpg, "connect", refuse)
    monkeypatch.setattr(playwright.async_api, "async_playwright", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    container = bootstrap.build_container(settings(), "worker")
    await container.aclose()


async def test_container_closes_the_maps_ports_on_aclose() -> None:
    maps = SpyMaps()
    container = bootstrap.build_container(settings(), "worker", maps=maps)
    assert maps.context is not None
    assert maps.context.settings is container.settings
    await container.aclose()
    assert maps.closed == 1
