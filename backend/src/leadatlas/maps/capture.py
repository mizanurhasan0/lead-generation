"""Branch N: capture of the ``/search?tbm=map`` responses a scrolling feed fetches (ADR-0004).

The page event handlers never raise and never parse. A started matching request is counted as
in flight until its response or its failure is seen; a response schedules a body read into a
queue. The collector drains the queue after each scroll iteration. Every body read is a tracked
task, awaited or cancelled in ``aclose``.
"""

import asyncio
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta

from leadatlas.domain import Clock
from leadatlas.maps.browser import MapsRequest, MapsResponse
from leadatlas.maps.urls import GOOGLE_ORIGIN, is_search_response

BODY_UNAVAILABLE = "xhr_body_unavailable"
INFLIGHT_POLL_S = 0.1
BODY_READ_TIMEOUT_S = 2.0
"""Bound on reading bodies of responses that already arrived (the body is local by then)."""


@dataclass(frozen=True, slots=True)
class Captured:
    """One matching response; ``body`` is ``None`` when it could not be read."""

    status: int
    url: str
    body: str | None


class ResponseCapture:
    """Collects the matching requests and responses of one page."""

    def __init__(self, *, max_chars: int, origin: str = GOOGLE_ORIGIN) -> None:
        self._max_chars = max_chars
        self._origin = origin
        self._tasks: set[asyncio.Task[None]] = set()
        self._ready: list[Captured] = []
        self._pending: Counter[str] = Counter()
        """Matching requests per URL that started and were neither answered nor failed yet."""

    def on_request(self, request: MapsRequest) -> None:
        """Page event handler: a matching request started; its answer may still be in flight."""
        if is_search_response(request.url, origin=self._origin):
            self._pending[request.url] += 1

    def on_request_failed(self, request: MapsRequest) -> None:
        """Page event handler: a matching request failed or was aborted; no answer will come."""
        self._settled(request.url)

    def on_response(self, response: MapsResponse) -> None:
        """Page event handler: schedule the body read of a matching response."""
        url = response.url
        if not is_search_response(url, origin=self._origin):
            return
        self._settled(url)
        task = asyncio.get_running_loop().create_task(self._read(response, url))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _settled(self, url: str) -> None:
        if self._pending[url] > 0:
            self._pending[url] -= 1
            if not self._pending[url]:
                del self._pending[url]

    async def _read(self, response: MapsResponse, url: str) -> None:
        status = response.status
        try:
            body: str | None = (await response.text())[: self._max_chars + 1]
        except Exception:  # any failed body read is data: xhr_body_unavailable
            body = None
        self._ready.append(Captured(status, url, body))

    @property
    def inflight(self) -> int:
        """Matching requests still waiting for an answer, plus body reads still running."""
        return sum(self._pending.values()) + len(self._tasks)

    async def drain(self, read_timeout_s: float = BODY_READ_TIMEOUT_S) -> list[Captured]:
        """Let body reads already scheduled finish (bounded), then return and forget every
        response read so far, in order of completion."""
        pending = set(self._tasks)
        if pending:
            await asyncio.wait(pending, timeout=read_timeout_s)
        ready, self._ready = self._ready, []
        return ready

    async def wait_inflight(self, clock: Clock, timeout_s: float) -> None:
        """Wait up to ``timeout_s`` (measured on ``clock``) for matching requests still in
        flight and for body reads still running (02 §4.4 step 4)."""
        end = clock.now() + timedelta(seconds=timeout_s)
        while self.inflight:
            left = (end - clock.now()).total_seconds()
            if left <= 0:
                return
            await clock.sleep(min(INFLIGHT_POLL_S, left))

    async def aclose(self) -> None:
        """Cancel and await every running body read."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
