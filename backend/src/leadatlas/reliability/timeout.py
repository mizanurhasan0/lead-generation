"""A timeout built on the injected ``Clock`` instead of ``asyncio.timeout``."""

import asyncio
from collections.abc import Coroutine
from typing import Any


async def run_with_timeout[T](
    clock_sleep: Coroutine[Any, Any, None], work: Coroutine[Any, Any, T]
) -> T:
    """Run ``work`` until it finishes or ``clock_sleep`` ends, whichever is first.

    Raises ``TimeoutError`` when the sleep ends first; ``work`` is then cancelled and awaited.
    Both tasks are always finished before this returns, also when the caller is cancelled.
    """
    task = asyncio.create_task(work)
    timer = asyncio.create_task(clock_sleep)
    try:
        await asyncio.wait({task, timer}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        pending = [t for t in (task, timer) if not t.done()]
        for t in pending:
            t.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    if task.cancelled():
        raise TimeoutError
    return task.result()
