"""structlog configuration and redaction (06 B7): JSON lines, one event per line.

Redaction, applied to every event: (1) secret-looking keys become ``"***"``; (2) body-like keys
are replaced by ``<key>_len``; (3) URL user info (the authority up to its last ``@``) in any
string becomes ``://***@``; (4) strings over 500 characters are truncated; (5) exceptions are
rendered as structured tracebacks without local variables, and their text passes through rules
3 and 4. Values that are not JSON
primitives are stringified before rules 3 and 4. Stdlib ``logging`` records go through the
same chain.
"""

import logging
import re
import sys
from collections.abc import Mapping
from typing import Any, TextIO

import structlog
from structlog.processors import ExceptionRenderer
from structlog.tracebacks import ExceptionDictTransformer
from structlog.typing import EventDict, Processor, WrappedLogger

from leadatlas import __version__
from leadatlas.domain import Clock, ConfigError, Settings
from leadatlas.reliability.clock import SystemClock

SECRET_KEY_RE = re.compile(
    r"password|passwd|secret|token|authorization|cookie|api[_-]?key|dsn|database_url|proxy_url",
    re.IGNORECASE,
)
BODY_KEYS = frozenset({"html", "body", "raw", "payload", "content"})
URL_AUTHORITY_RE = re.compile(r"://([^/?#\s]*)")
"""The authority part of a URL; user info is everything in it up to the last ``@``."""
MAX_STRING = 500
"""Longer strings are truncated with a ``…[+n]`` suffix (06 B7 rule 4)."""

MASK = "***"
SERVICES = frozenset({"worker", "api", "cli"})


def redact_value(value: object) -> object:
    """Apply rules 1 to 4 to ``value``, recursing into mappings, lists and tuples.

    Values that are not JSON primitives (exceptions, URLs, arbitrary objects) are turned into
    text first, so the renderer can never write an unredacted ``repr``.
    """
    if isinstance(value, str):
        return _redact_string(value)
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, Mapping):
        return redact_mapping(value)
    if isinstance(value, list | tuple | set | frozenset):
        return [redact_value(v) for v in value]
    if isinstance(value, BaseException):
        return _redact_string(f"{type(value).__name__}: {value}")
    return _redact_string(str(value))


def redact_mapping(data: Mapping[Any, object]) -> dict[Any, object]:
    """Return a copy of ``data`` with rules 1 to 4 applied to every key and value."""
    out: dict[Any, object] = {}
    for key, value in data.items():
        name = str(key)
        if SECRET_KEY_RE.search(name):
            out[key] = MASK
        elif name in BODY_KEYS:
            if isinstance(value, str | bytes | list | tuple | Mapping):
                out[f"{name}_len"] = len(value)
        else:
            out[key] = redact_value(value)
    return out


def _mask_authority(match: re.Match[str]) -> str:
    authority = match.group(1)
    if "@" not in authority:
        return match.group(0)
    return f"://{MASK}@{authority.rsplit('@', 1)[1]}"


def _redact_string(text: str) -> str:
    text = URL_AUTHORITY_RE.sub(_mask_authority, text)
    if len(text) > MAX_STRING:
        text = f"{text[:MAX_STRING]}…[+{len(text) - MAX_STRING}]"
    return text


def redact(_logger: WrappedLogger, _method: str, event_dict: EventDict) -> EventDict:
    """structlog processor applying the redaction rules to the whole event."""
    return redact_mapping(event_dict)


def mask_email(email: str) -> str:
    """``john@example.com`` → ``j***@example.com``; for DEBUG lines about lead contacts only."""
    local, sep, domain = email.partition("@")
    if not sep:
        return MASK
    return f"{local[:1]}{MASK}@{domain}"


def mask_phone(phone: str) -> str:
    """Keep the leading ``+`` and the last two digits; for DEBUG lines only."""
    tail = phone[-2:] if len(phone) > 2 else ""  # noqa: PLR2004 - two digits stay visible
    return f"{'+' if phone.startswith('+') else ''}{MASK}{tail}"


class _Stamp:
    """Adds ``ts`` (ISO 8601 UTC, milliseconds), ``service`` and ``version``."""

    def __init__(self, clock: Clock, service: str) -> None:
        self._clock = clock
        self._service = service

    def __call__(self, _logger: WrappedLogger, _method: str, event_dict: EventDict) -> EventDict:
        ts = self._clock.now().isoformat(timespec="milliseconds").replace("+00:00", "Z")
        event_dict["ts"] = ts
        event_dict.setdefault("service", self._service)
        event_dict.setdefault("version", __version__)
        return event_dict


def _rename_level(_logger: WrappedLogger, method: str, event_dict: EventDict) -> EventDict:
    level = event_dict.get("level", method)
    event_dict["level"] = "warning" if level == "warn" else str(level)
    return event_dict


def _pre_chain(clock: Clock, service: str) -> list[Processor]:
    return [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        _rename_level,
        _Stamp(clock, service),
    ]


def _render_chain() -> list[Processor]:
    transformer = ExceptionDictTransformer(show_locals=False, use_rich=False)
    return [
        ExceptionRenderer(transformer),
        redact,
        structlog.processors.JSONRenderer(sort_keys=False),
    ]


def build_processors(clock: Clock, service: str) -> list[Processor]:
    """The processor chain of ``configure_logging`` (exposed for tests)."""
    return [*_pre_chain(clock, service), *_render_chain()]


def stdlib_handler(clock: Clock, service: str, stream: TextIO) -> logging.Handler:
    """A handler that renders stdlib log records (httpx, asyncpg, uvicorn, …) through the same
    stamping and redaction chain as structlog events."""
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=[structlog.stdlib.add_logger_name, *_pre_chain(clock, service)],
        processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, *_render_chain()],
    )
    handler = logging.StreamHandler(stream)
    handler.setFormatter(formatter)
    return handler


def configure_logging(
    settings: Settings | None,
    service: str,
    *,
    clock: Clock | None = None,
    stream: TextIO | None = None,
    level: int | None = None,
) -> None:
    """Configure structlog once per process: JSON lines on stdout at ``settings.log_level``.

    ``service`` is ``worker``, ``api`` or ``cli``. ``clock`` and ``stream`` exist for tests.
    ``level`` (a ``logging`` level) replaces ``settings.log_level`` and is the one case where
    ``settings`` may be ``None``: the CLI chooses its level from its ``-v`` count.
    """
    if service not in SERVICES:
        msg = f"service must be one of {sorted(SERVICES)}, not {service!r}"
        raise ConfigError(msg)
    if level is None:
        if settings is None:
            msg = "configure_logging needs settings or a level"
            raise ConfigError(msg)
        level = logging.getLevelNamesMapping()[settings.log_level]
    clock = clock or SystemClock()
    out = stream or sys.stdout
    structlog.configure(
        processors=build_processors(clock, service),
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.WriteLoggerFactory(file=out),
        context_class=dict,
        cache_logger_on_first_use=False,
    )
    root = logging.getLogger()
    for old in list(root.handlers):
        root.removeHandler(old)
    root.addHandler(stdlib_handler(clock, service, out))
    root.setLevel(level)
