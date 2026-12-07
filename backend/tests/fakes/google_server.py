"""A local fake of Google's fast-search endpoint, plus payload builders (11-quality.md §4.3).

Dependency-free: a minimal HTTP/1.1 server on ``asyncio.start_server`` bound to 127.0.0.1 (no
Starlette, so no new dependency). It serves payloads built from the real fixture records in
``tests/fixtures/google/`` with scriptable behaviours: paging by the pb offset (``8i``), a short
last batch, an empty result, HTTP 429, unusual-traffic and reCAPTCHA HTML, a consent page, and
redirects. Fixtures are never edited: synthetic pages copy fixture records and give each copy
fresh ids (and optionally a location) in memory.
"""

import asyncio
import copy
import json
import re
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Self
from urllib.parse import parse_qsl, urlsplit

from leadatlas.domain import GeoPoint

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "google"
PREFIX = ")]}'\n"
SEARCH_FIXTURE = "search_state_austin.txt"
EMPTY_FIXTURE = "search_past_end_austin_offset200.txt"
# Positions inside the fixture layout (spikes/findings.md field table); test data only.
RECORDS_SLOT = 64
DATA_ID, NAME, PLACE_ID, COORDS, RATING_BLOCK = 10, 11, 78, 9, 4
REVIEW_TEXT, REVIEW_COUNT, ALT_IDS = 3, 8, 227

UNUSUAL_TRAFFIC_HTML = (
    "<html><head><title>Sorry</title></head><body><p>Our systems have detected unusual traffic "
    "from your computer network.</p></body></html>"
)
CAPTCHA_HTML = (
    '<html><body><form id="captcha-form" action="index"><div class="g-recaptcha"></div>'
    '<script src="https://www.google.com/recaptcha/api.js"></script></form></body></html>'
)
SORRY_PATH = "/sorry/index?continue=x"


def consent_html(button_labels: Sequence[str]) -> str:
    """A synthetic consent interstitial: one ``consent.google`` form per label."""
    forms = "".join(
        f'<form action="https://consent.google.com/save" method="POST">'
        f'<input type="hidden" name="x" value="{i}"><button>{label}</button></form>'
        for i, label in enumerate(button_labels)
    )
    return f"<html><body><h1>Before you continue</h1>{forms}</body></html>"


def _fixture_root(name: str) -> list[object]:
    body = (FIXTURES / name).read_text(encoding="utf-8")
    root = json.loads(body[body.index("\n") + 1 :])
    assert isinstance(root, list)
    return root


def fixture_body(name: str) -> str:
    """A fixture body exactly as captured."""
    return (FIXTURES / name).read_text(encoding="utf-8")


def synth_records(
    count: int,
    *,
    start: int = 0,
    center: GeoPoint | None = None,
    limited: bool = False,
    template: str = SEARCH_FIXTURE,
) -> list[list[object]]:
    """``count`` business arrays copied from the fixture, ids ``start..start+count-1``.

    ``center`` moves every record onto that point; ``limited`` drops review counts (the
    limited-view signature).
    """
    root = _fixture_root(template)
    entries = root[RECORDS_SLOT]
    assert isinstance(entries, list)
    sources = [entry[1] for entry in entries]
    out: list[list[object]] = []
    for offset in range(count):
        n = start + offset
        business = copy.deepcopy(sources[n % len(sources)])
        data_id = f"0x{0x8644B5B055CD0000 + n:016x}:0x{0x90BD000000000000 + n:016x}"
        place_id = f"ChIJfake{n:018d}"
        business[DATA_ID] = data_id
        business[PLACE_ID] = place_id
        business[NAME] = f"Fixture Place {n}"
        if isinstance(business[ALT_IDS], list) and business[ALT_IDS]:
            business[ALT_IDS] = None
        if center is not None:
            business[COORDS] = [None, None, center.lat, center.lng]
        if limited:
            business[RATING_BLOCK][REVIEW_COUNT] = None
            business[RATING_BLOCK][REVIEW_TEXT] = None
        out.append(business)
    return out


def search_body(records: Sequence[list[object]]) -> str:
    """A prefixed ``root[64]`` payload holding ``records`` (``root[64]`` null when empty)."""
    root = _fixture_root(SEARCH_FIXTURE)
    root[RECORDS_SLOT] = [[None, r] for r in records] if records else None
    return PREFIX + json.dumps(root, ensure_ascii=False)


def empty_body() -> str:
    """S1's genuinely empty answer past the end of the list."""
    return fixture_body(EMPTY_FIXTURE)


@dataclass(frozen=True, slots=True)
class Reply:
    """One scripted HTTP answer."""

    status: int = 200
    body: str = ""
    headers: tuple[tuple[str, str], ...] = (("content-type", "application/json; charset=UTF-8"),)


def html(body: str, status: int = 200) -> Reply:
    """An HTML answer."""
    return Reply(status, body, (("content-type", "text/html; charset=UTF-8"),))


def redirect(location: str, status: int = 302) -> Reply:
    """A redirect answer."""
    return Reply(status, "", (("location", location), ("content-type", "text/html")))


@dataclass(frozen=True, slots=True)
class SeenRequest:
    """What reached the server."""

    path: str
    query: dict[str, str]
    headers: dict[str, str]

    @property
    def offset(self) -> int:
        """The pb offset (``8i``), 0 when absent."""
        match = re.search(r"!8i(\d+)", self.query.get("pb", ""))
        return 0 if match is None else int(match.group(1))

    @property
    def page_size(self) -> int:
        """The pb page size (``7i``), 20 when absent."""
        match = re.search(r"!7i(\d+)", self.query.get("pb", ""))
        return 20 if match is None else int(match.group(1))


@dataclass(slots=True)
class PagedSearch:
    """Default behaviour: ``total`` results served by pb offset, then an empty answer."""

    total: int = 145
    center: GeoPoint | None = None
    limited: bool = False

    def __call__(self, request: SeenRequest) -> Reply:
        """Answer one search request."""
        count = max(0, min(request.page_size, self.total - request.offset))
        if count == 0:
            return Reply(body=empty_body())
        records = synth_records(
            count, start=request.offset, center=self.center, limited=self.limited
        )
        return Reply(body=search_body(records))


@dataclass(slots=True)
class FakeGoogleServer:
    """The fake endpoint; scripted replies are served first, then ``behaviour``."""

    behaviour: Callable[[SeenRequest], Reply] = field(default_factory=PagedSearch)
    requests: list[SeenRequest] = field(default_factory=list)
    _script: deque[Reply] = field(default_factory=deque)
    _server: asyncio.Server | None = None
    port: int = 0

    @property
    def origin(self) -> str:
        """``http://127.0.0.1:<port>``."""
        return f"http://127.0.0.1:{self.port}"

    def script(self, *replies: Reply) -> None:
        """Queue replies for the next requests."""
        self._script.extend(replies)

    async def __aenter__(self) -> Self:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            request = _parse_request(head.decode("latin-1"))
            self.requests.append(request)
            reply = self._script.popleft() if self._script else self.behaviour(request)
            payload = reply.body.encode("utf-8")
            lines = [f"HTTP/1.1 {reply.status} X", f"content-length: {len(payload)}"]
            lines += [f"{k}: {v}" for k, v in reply.headers]
            lines += ["connection: close", "", ""]
            writer.write("\r\n".join(lines).encode("latin-1") + payload)
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()


def _parse_request(head: str) -> SeenRequest:
    first, *rest = head.split("\r\n")
    target = first.split(" ")[1]
    parts = urlsplit(target)
    headers = {}
    for line in rest:
        if ":" in line:
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
    return SeenRequest(parts.path, dict(parse_qsl(parts.query)), headers)
