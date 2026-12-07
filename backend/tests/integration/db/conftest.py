"""Fixtures for the PostgreSQL tests; every module here sets ``pytestmark = pytest.mark.db``."""

from _pytest.terminal import TerminalReporter

from tests.integration.db.fixtures import clock, db, pg_url

__all__ = ["clock", "db", "pg_url"]

SKIP_TEXT = "PostgreSQL not reachable"


def pytest_terminal_summary(terminalreporter: TerminalReporter) -> None:
    """Print how many database tests were skipped (05 section 14)."""
    skipped = terminalreporter.stats.get("skipped", [])
    count = sum(1 for report in skipped if SKIP_TEXT in str(report.longrepr))
    if count:
        terminalreporter.write_line(f"{count} database tests skipped: {SKIP_TEXT}")
