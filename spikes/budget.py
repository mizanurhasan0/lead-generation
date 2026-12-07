"""Shared, persistent Google request budget for all spikes.

Every script must call ``Budget.load()`` and then ``nav()`` before each browser
navigation to Google Maps and ``http()`` before each direct HTTP request. The
counters live in ``request_ledger.json`` (counts, timestamps and URL paths only:
no cookies, no tokens) so the limit holds across separate script runs.

Hard limits (task rules): 14 browser navigations, 40 direct HTTP requests.
If any script records a block signal, every later script refuses to start.
"""
from __future__ import annotations

import json
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

LEDGER = Path(__file__).with_name("request_ledger.json")
MAX_NAV = 14
MAX_HTTP = 40
MIN_GAP_S, MAX_GAP_S = 3.0, 6.0

BLOCK_TEXT_MARKERS = (
    "unusual traffic",
    "our systems have detected",
    "g-recaptcha",
    "recaptcha/api",
    "/sorry/index",
)


class BudgetExceeded(SystemExit):
    pass


class Blocked(SystemExit):
    pass


@dataclass
class Budget:
    nav_count: int = 0
    http_count: int = 0
    blocked: dict | None = None
    events: list = field(default_factory=list)
    _last: float = 0.0

    @classmethod
    def load(cls) -> "Budget":
        b = cls()
        if LEDGER.exists():
            d = json.loads(LEDGER.read_text())
            b.nav_count, b.http_count = d["nav_count"], d["http_count"]
            b.blocked, b.events = d.get("blocked"), d.get("events", [])
        if b.blocked:
            print(f"REFUSING TO RUN: a block signal was recorded earlier: {b.blocked}")
            raise Blocked(3)
        return b

    def save(self) -> None:
        LEDGER.write_text(json.dumps({
            "limits": {"nav": MAX_NAV, "http": MAX_HTTP},
            "nav_count": self.nav_count, "http_count": self.http_count,
            "blocked": self.blocked, "events": self.events}, indent=1))

    def _pace(self) -> None:
        gap = random.uniform(MIN_GAP_S, MAX_GAP_S)
        wait = self._last + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()

    def nav(self, script: str, url_path: str) -> None:
        if self.nav_count + 1 > MAX_NAV:
            self.save()
            print(f"ABORT: navigation budget {MAX_NAV} exhausted")
            raise BudgetExceeded(2)
        self._pace()
        self.nav_count += 1
        self.events.append({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": "nav",
                            "n": self.nav_count, "script": script, "path": url_path})
        self.save()

    def http(self, script: str, url_path: str, note: str = "") -> None:
        if self.http_count + 1 > MAX_HTTP:
            self.save()
            print(f"ABORT: direct HTTP budget {MAX_HTTP} exhausted")
            raise BudgetExceeded(2)
        self._pace()
        self.http_count += 1
        self.events.append({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": "http",
                            "n": self.http_count, "script": script, "path": url_path,
                            "note": note})
        self.save()

    def block(self, script: str, what: str) -> None:
        self.blocked = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "script": script,
                        "what": what, "nav_count": self.nav_count,
                        "http_count": self.http_count}
        self.save()
        print(f"BLOCK SIGNAL: {what} -- stopping all Google requests.")
        raise Blocked(3)


def looks_blocked(status: int | None, url: str, text: str | None) -> str | None:
    """Return a description of the block signal, or None."""
    if status == 429:
        return f"HTTP 429 at {url[:120]}"
    if "/sorry/" in url:
        return f"/sorry/ URL {url[:120]}"
    if text:
        low = text[:200_000].lower()
        for m in BLOCK_TEXT_MARKERS:
            if m in low:
                return f"marker {m!r} in body of {url[:120]}"
    return None


if __name__ == "__main__":
    b = Budget.load()
    print(f"navigations {b.nav_count}/{MAX_NAV}, direct http {b.http_count}/{MAX_HTTP}")
    sys.exit(0)
