"""Waiting for something outside the test process, with an explicit timeout.

A scenario watches rows change while the product runs in another process, so it polls the
database. Real sleeps are a last resort here: these tests time real processes (11-quality.md
section 3 forbids sleeps only for code under test driven by the fake clock).
"""

import asyncio
from collections.abc import Awaitable, Callable

POLL_S = 0.05


async def wait_until[T](
    fetch: Callable[[], Awaitable[T]],
    done: Callable[[T], bool],
    *,
    timeout_s: float,
    what: str,
) -> T:
    """Poll ``fetch`` until ``done`` holds for its value; fail naming ``what`` after ``timeout_s``.

    The failure message carries the last value, which is what the scenario was waiting for.
    Every poll and the whole wait are bounded by the same timeout.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    last: object = "nothing was fetched"
    while (remaining := deadline - loop.time()) > 0:
        value = await asyncio.wait_for(fetch(), remaining)
        last = value
        if done(value):
            return value
        await asyncio.sleep(min(POLL_S, max(deadline - loop.time(), 0.0)))
    raise AssertionError(f"{what} did not happen within {timeout_s} s; last seen: {last!r}")
