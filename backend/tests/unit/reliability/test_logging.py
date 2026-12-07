"""structlog configuration and the redaction rules of 06 B7."""

import io
import json
import logging
from collections.abc import Iterator

import pytest
import structlog

from leadatlas import __version__
from leadatlas.domain import ConfigError, Settings
from leadatlas.reliability import configure_logging, mask_email, mask_phone
from leadatlas.reliability.logging import redact_value
from tests.fakes import FakeClock

PASSWORD = "hunter2-secret"  # noqa: S105 - test credential


@pytest.fixture(autouse=True)
def restore_root_logger() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in list(root.handlers):
        root.removeHandler(handler)
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(level)


@pytest.fixture
def stream() -> Iterator[io.StringIO]:
    buffer = io.StringIO()
    configure_logging(Settings(), "worker", clock=FakeClock(), stream=buffer)
    yield buffer
    structlog.contextvars.clear_contextvars()
    structlog.reset_defaults()


def lines(buffer: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in buffer.getvalue().splitlines()]


def test_log_mandatory_fields(stream: io.StringIO) -> None:
    structlog.contextvars.bind_contextvars(job_id="j1", stage="collecting")
    with structlog.contextvars.bound_contextvars(cell_id="c0", keyword="cafe"):
        structlog.get_logger().info("cell.finished", target="google.search", duration_ms=12)
    (event,) = lines(stream)
    assert event == {
        "job_id": "j1",
        "stage": "collecting",
        "cell_id": "c0",
        "keyword": "cafe",
        "target": "google.search",
        "duration_ms": 12,
        "event": "cell.finished",
        "level": "info",
        "ts": "2026-01-01T00:00:00.000Z",
        "service": "worker",
        "version": __version__,
    }


def test_log_redaction(stream: io.StringIO) -> None:
    log = structlog.get_logger()
    log.warning(
        "block.detected",
        password=PASSWORD,
        Authorization="Bearer abc",
        proxy_url="http://u:p@h:1",
        api_key="k",
        database_url="postgresql://u:p@db/x",
        html="<html>" + "x" * 100,
        body=b"bytes",
        note=f"fetch http://alice:{PASSWORD}@proxy.example:8080 failed",
        nested={"token": "t", "items": [f"https://bob:{PASSWORD}@x.example"], "raw": "abc"},
        long="y" * 600,
    )
    (event,) = lines(stream)
    text = json.dumps(event)
    assert PASSWORD not in text
    assert "alice" not in text
    assert "bob" not in text
    for key in ("password", "Authorization", "proxy_url", "api_key", "database_url"):
        assert event[key] == "***"
    assert "html" not in event
    assert event["html_len"] == 106
    assert event["body_len"] == 5
    assert event["note"] == "fetch http://***@proxy.example:8080 failed"
    assert event["nested"] == {"token": "***", "items": ["https://***@x.example"], "raw_len": 3}
    assert event["long"] == "y" * 500 + "…[+100]"
    assert event["level"] == "warning"


def test_exception_rendered_without_locals(stream: io.StringIO) -> None:
    secret_local = PASSWORD
    try:
        msg = f"connect http://u:{secret_local}@db.example failed"
        raise RuntimeError(msg)
    except RuntimeError:
        structlog.get_logger().exception("job.failed")
    (event,) = lines(stream)
    text = json.dumps(event)
    assert PASSWORD not in text
    assert "http://***@db.example" in text
    exc = event["exception"]
    assert isinstance(exc, list)
    assert exc[0]["exc_type"] == "RuntimeError"
    assert all("locals" not in frame for frame in exc[0]["frames"])
    assert "secret_local" not in text
    assert event["level"] == "error"


def test_level_filtering() -> None:
    buffer = io.StringIO()
    configure_logging(Settings(log_level="WARNING"), "api", clock=FakeClock(), stream=buffer)
    try:
        structlog.get_logger().info("ignored")
        structlog.get_logger().warning("kept")
        assert [e["event"] for e in lines(buffer)] == ["kept"]
        assert lines(buffer)[0]["service"] == "api"
    finally:
        structlog.reset_defaults()


def test_level_override() -> None:
    """A caller that picks its own level (the CLI's ``-v`` counts) beats ``log_level``."""
    buffer = io.StringIO()
    configure_logging(
        Settings(log_level="DEBUG"), "cli", level=logging.WARNING, clock=FakeClock(), stream=buffer
    )
    try:
        structlog.get_logger().info("ignored")
        structlog.get_logger().warning("kept")
        assert [e["event"] for e in lines(buffer)] == ["kept"]
        assert lines(buffer)[0]["service"] == "cli"
        assert logging.getLogger().level == logging.WARNING
    finally:
        structlog.reset_defaults()


def test_level_without_settings() -> None:
    """A caller that names its level needs no settings (the CLI configures logging first)."""
    buffer = io.StringIO()
    configure_logging(None, "cli", level=logging.INFO, clock=FakeClock(), stream=buffer)
    try:
        structlog.get_logger().info("kept")
        structlog.get_logger().debug("ignored")
        assert [e["event"] for e in lines(buffer)] == ["kept"]
        assert lines(buffer)[0]["service"] == "cli"
    finally:
        structlog.reset_defaults()


def test_needs_settings_or_a_level() -> None:
    with pytest.raises(ConfigError, match="settings or a level"):
        configure_logging(None, "worker", stream=io.StringIO())


def test_unknown_service_rejected() -> None:
    with pytest.raises(ConfigError):
        configure_logging(Settings(), "scheduler")


def test_redact_value_passthrough() -> None:
    assert redact_value(5) == 5
    assert redact_value(("a", 1)) == ["a", 1]
    assert redact_value({"payload": None}) == {}


def test_contact_masks() -> None:
    assert mask_email("john@example.com") == "j***@example.com"
    assert mask_email("not-an-email") == "***"
    assert mask_phone("+8801712345678") == "+***78"
    assert mask_phone("12") == "***"


class Opaque:
    def __repr__(self) -> str:
        return f"Opaque(http://alice:{PASSWORD}@proxy:8080)"

    __str__ = __repr__


def test_non_primitive_values_are_redacted(stream: io.StringIO) -> None:
    structlog.get_logger().warning(
        "fetch.failed",
        error=ValueError(f"via http://alice:{PASSWORD}@proxy:8080"),
        obj=Opaque(),
        items={("x", f"socks5://bob:{PASSWORD}@h:1")},
        count=3,
        ok=True,
        nothing=None,
    )
    (event,) = lines(stream)
    assert PASSWORD not in json.dumps(event)
    assert event["error"] == "ValueError: via http://***@proxy:8080"
    assert event["obj"] == "Opaque(http://***@proxy:8080)"
    assert (event["count"], event["ok"], event["nothing"]) == (3, True, None)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("http://alice:p@ss@proxy:8080/x", "http://***@proxy:8080/x"),
        ("http://alice:pw@proxy", "http://***@proxy"),
        (
            "https://example.com/page?email=info@acme.com",
            "https://example.com/page?email=info@acme.com",
        ),
        ("https://example.com/a@b#c@d", "https://example.com/a@b#c@d"),
        ("see https://u:p@h1 and http://h2/q?x=a@b", "see https://***@h1 and http://h2/q?x=a@b"),
    ],
)
def test_url_userinfo_rule(text: str, expected: str) -> None:
    assert redact_value(text) == expected


def test_stdlib_logging_is_redacted_json(stream: io.StringIO) -> None:
    logging.getLogger("httpx").warning("proxy http://alice:%s@proxy.example:8080 refused", PASSWORD)
    logging.getLogger("asyncpg").debug("below the configured level")
    (event,) = lines(stream)
    assert PASSWORD not in json.dumps(event)
    assert event["event"] == "proxy http://***@proxy.example:8080 refused"
    assert event["level"] == "warning"
    assert event["logger"] == "httpx"
    assert event["service"] == "worker"
    assert event["ts"] == "2026-01-01T00:00:00.000Z"


def test_stdlib_exception_is_structured_and_redacted(stream: io.StringIO) -> None:
    try:
        msg = f"dsn postgresql://app:{PASSWORD}@db/x"
        raise ConnectionError(msg)
    except ConnectionError:
        logging.getLogger("asyncpg").exception("pool failed")
    (event,) = lines(stream)
    assert PASSWORD not in json.dumps(event)
    exc = event["exception"]
    assert isinstance(exc, list)
    assert exc[0]["exc_type"] == "ConnectionError"
