"""A ``ProxyPool`` whose inner pool is rebuilt at the start of each ``run_job`` (06 B4).

Collectors and fetchers are built once per process and keep a reference to this pool; the
``run_job`` handler calls ``rebuild`` so a changed proxy list takes effect for the next job.
"""

from collections.abc import Callable

import structlog

from leadatlas.domain import Proxy, ProxyPool

_log = structlog.get_logger(__name__)


class RebuildableProxyPool:
    """Delegates to the pool returned by ``factory``; ``rebuild`` makes a fresh one."""

    def __init__(self, factory: Callable[[], ProxyPool]) -> None:
        self._factory = factory
        self._pool = factory()

    @property
    def current(self) -> ProxyPool:
        """The pool serving requests now."""
        return self._pool

    def rebuild(self) -> None:
        """Replace the inner pool (health marks start fresh); a bad list keeps the old pool."""
        try:
            self._pool = self._factory()
        except Exception:  # boundary: a broken proxy list must not stop the job
            _log.error("proxy.rebuild_failed", exc_info=True)

    def acquire(self, scope: str) -> Proxy | None:
        """``ProxyPool.acquire`` on the current pool."""
        return self._pool.acquire(scope)

    def report(self, proxy: Proxy, ok: bool) -> None:
        """``ProxyPool.report`` on the current pool."""
        self._pool.report(proxy, ok)
