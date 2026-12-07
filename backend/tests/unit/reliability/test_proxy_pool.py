"""Round-robin rotation, quarantine and probation of the proxy pool (06 B4)."""

from structlog.testing import capture_logs

from leadatlas.domain import Settings
from leadatlas.reliability import RoundRobinProxyPool, parse_proxies
from tests.fakes import FakeClock

URLS = ["http://a.example:1", "http://b.example:1", "http://c.example:1"]


def make_pool(clock: FakeClock, urls: list[str] = URLS) -> RoundRobinProxyPool:
    return RoundRobinProxyPool(parse_proxies(urls), clock, fail_threshold=3, quarantine_s=300.0)


def labels(pool: RoundRobinProxyPool, scope: str, n: int) -> list[str]:
    out: list[str] = []
    for _ in range(n):
        proxy = pool.acquire(scope)
        assert proxy is not None
        out.append(proxy.label.split("//")[1].split(".")[0])
    return out


def test_no_proxies_is_direct() -> None:
    pool = RoundRobinProxyPool.from_settings(Settings(), FakeClock())
    assert pool.acquire("google.search") is None
    assert pool.labels == ()


def test_nominatim_scope_is_direct() -> None:
    assert make_pool(FakeClock()).acquire("nominatim") is None


def test_round_robin_per_scope() -> None:
    pool = make_pool(FakeClock())
    assert labels(pool, "google.search", 4) == ["a", "b", "c", "a"]
    assert labels(pool, "site", 2) == ["a", "b"]
    assert labels(pool, "google.search", 1) == ["b"]


def test_quarantine_and_probation() -> None:
    clock = FakeClock()
    pool = make_pool(clock)
    a = pool.acquire("site")
    assert a is not None
    pool.report(a, ok=False)
    pool.report(a, ok=False)
    pool.report(a, ok=True)  # success resets the count
    pool.report(a, ok=False)
    pool.report(a, ok=False)
    assert labels(pool, "x", 3) == ["a", "b", "c"]
    with capture_logs() as logs:
        pool.report(a, ok=False)
    assert logs[0]["event"] == "proxy.quarantined"
    assert logs[0]["quarantine_s"] == 300.0
    assert labels(pool, "x", 3) == ["b", "c", "b"]
    pool.report(a, ok=False)  # late report while quarantined is ignored
    clock.advance(300)
    assert labels(pool, "x", 3) == ["c", "a", "b"]
    with capture_logs() as logs:
        pool.report(a, ok=False)  # probation: one failure quarantines again, for twice as long
    assert logs[0]["quarantine_s"] == 600.0
    clock.advance(600)
    pool.report(a, ok=True)
    pool.report(a, ok=False)
    assert "a" in labels(pool, "y", 3)


def test_quarantine_capped_at_one_hour() -> None:
    clock = FakeClock()
    pool = RoundRobinProxyPool(
        parse_proxies(URLS[:1]), clock, fail_threshold=1, quarantine_s=3000.0
    )
    proxy = pool.acquire("site")
    assert proxy is not None
    pool.report(proxy, ok=False)
    clock.advance(3000)
    with capture_logs() as logs:
        pool.report(proxy, ok=False)
    assert logs[0]["quarantine_s"] == 3600.0


def test_all_quarantined_not_direct() -> None:
    clock = FakeClock()
    pool = make_pool(clock, URLS[:2])
    first, second = parse_proxies(URLS[:2])
    for _ in range(3):
        pool.report(second, ok=False)
    clock.advance(10)
    for _ in range(3):
        pool.report(first, ok=False)
    with capture_logs() as logs:
        chosen = pool.acquire("google.search")
    assert chosen == second  # released first
    assert logs[0]["event"] == "proxy.all_quarantined"
    assert logs[0]["log_level"] == "warning"


def test_unknown_proxy_report_ignored() -> None:
    pool = make_pool(FakeClock())
    (other,) = parse_proxies(["http://zz.example:9"])
    pool.report(other, ok=False)
    assert labels(pool, "s", 1) == ["a"]
