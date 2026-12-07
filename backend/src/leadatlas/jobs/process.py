"""Starting the worker process: logging, the container, the schema check, signals (06 A7.5).

``python -m leadatlas.jobs.worker`` runs ``serve``. A database that cannot be reached, or whose
schema is behind the head migration, ends the start with one CRITICAL line and a non-zero exit
status. The line names the server and the database; it never carries the URL, which holds the
password.
"""

import asyncio
import os
import signal

import structlog

from leadatlas.domain import SchemaNotCurrentError, Settings, StorageError
from leadatlas.jobs.container import Container
from leadatlas.jobs.worker import Worker

EXIT_ON_SECOND_SIGNAL = 1
EXIT_UNAVAILABLE = 69
"""Exit status when the database cannot be used: the CLI's code for the same condition."""
MIGRATE_HINT = "leadatlas db migrate"

_log = structlog.get_logger(__name__)


async def serve(settings: Settings) -> int:
    """Build the worker container, check the schema and run until a signal arrives.

    Returns the process's exit status: ``EXIT_UNAVAILABLE`` when the database cannot be used,
    ``0`` after a normal shutdown. The container is closed on every path.
    """
    from leadatlas.bootstrap import build_container  # noqa: PLC0415 - composition root
    from leadatlas.reliability import configure_logging  # noqa: PLC0415

    configure_logging(settings, "worker")
    container = build_container(settings, "worker")
    try:
        try:
            await container.check_schema()
        except (StorageError, SchemaNotCurrentError) as exc:
            # The driver's text is left out on purpose: only our own words reach the log.
            _log.critical("worker.start_failed", **_reason(exc), **_target(container))
            return EXIT_UNAVAILABLE
        worker = container.make_worker()
        _install_signals(worker)
        await worker.run()
    finally:
        await container.aclose()
    return 0


def _reason(exc: StorageError | SchemaNotCurrentError) -> dict[str, str]:
    if isinstance(exc, SchemaNotCurrentError):
        return {"reason": type(exc).__name__, "hint": MIGRATE_HINT}
    return {"reason": type(exc).__name__}


def _target(container: Container) -> dict[str, object]:
    """Where the database is, read from the engine's parsed URL: host, port and name only."""
    url = container.db.engine.url
    return {"host": url.host, "port": url.port, "database": url.database}


def _install_signals(worker: Worker) -> None:
    loop = asyncio.get_running_loop()
    seen = {"count": 0}

    def on_signal() -> None:
        seen["count"] += 1
        if seen["count"] > 1:
            os._exit(EXIT_ON_SECOND_SIGNAL)
        _log.warning("worker.signal", count=seen["count"])
        worker.request_stop()

    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, on_signal)
