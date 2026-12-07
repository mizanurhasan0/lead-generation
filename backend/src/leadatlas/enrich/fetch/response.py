"""Response handling of one hop: status first, content gate, byte cap, decode (04 section 1.6)."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum

import httpx

from leadatlas.domain import FailureCause, FetchStatus
from leadatlas.enrich.fetch.body import UnsupportedEncodingError, read_capped
from leadatlas.enrich.fetch.botwall import detect_bot_wall
from leadatlas.enrich.fetch.decode import (
    HTML_TYPES,
    TEXT_TYPES,
    cut_at_last_tag_end,
    decode_html,
    media_type,
)
from leadatlas.enrich.fetch.outcome import HopOutcome, Redirect
from leadatlas.enrich.fetch.throttle import SUCCESS, Verdict, failure

REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
REFUSAL_BODY_BYTES = 51_200
_HTTP_OK_MIN, _HTTP_OK_MAX = 200, 299
_CLIENT_ERROR_MIN = 400
_SERVER_ERROR_MIN = 500
_BLOCKING_STATUSES = frozenset({403, 429})
# Response headers kept on FetchResult: bot-wall and tech signals only (04 sections 2.1, 10).
KEPT_HEADERS = frozenset({
    "server", "x-powered-by", "x-generator", "x-pingback", "x-shopify-stage", "x-shopid",
    "x-wix-request-id", "x-drupal-cache", "cf-mitigated", "x-iinfo", "x-cdn", "x-datadome",
    "x-dd-b", "set-cookie",
})  # fmt: skip


class BodyMode(Enum):
    """What a 2xx body must be: an HTML page, or a plain-text file such as robots.txt."""

    HTML = "html"
    TEXT = "text"


def kept_headers(headers: Iterable[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
    """Return the allow-listed headers; ``set-cookie`` keeps only the cookie name."""
    kept: list[tuple[str, str]] = []
    for name, value in headers:
        lower = name.lower()
        if lower not in KEPT_HEADERS:
            continue
        kept.append((lower, value.split("=", 1)[0].strip() if lower == "set-cookie" else value))
    return tuple(kept)


def set_cookies(headers: httpx.Headers) -> tuple[tuple[str, str], ...]:
    """Return the name/value pairs of every ``Set-Cookie`` header (attributes ignored)."""
    pairs: list[tuple[str, str]] = []
    for raw in headers.get_list("set-cookie"):
        name, sep, value = raw.split(";", 1)[0].partition("=")
        if sep and name.strip():
            pairs.append((name.strip(), value.strip()))
    return tuple(pairs)


@dataclass(frozen=True, slots=True)
class _Meta:
    http_status: int
    content_type: str | None
    headers: tuple[tuple[str, str], ...]

    def out(
        self, status: FetchStatus, error: str | None, verdict: Verdict, html: str | None = None
    ) -> HopOutcome:
        return HopOutcome(
            status, error, verdict, self.http_status, self.content_type, self.headers, html, True
        )


async def _handle(
    response: httpx.Response, max_bytes: int, mode: BodyMode
) -> HopOutcome | Redirect:
    status = response.status_code
    if status in REDIRECT_STATUSES:
        return Redirect(response.headers.get("location"), status, set_cookies(response.headers))
    ctype = response.headers.get("content-type")
    meta = _Meta(status, ctype, kept_headers(response.headers.multi_items()))
    if status in _BLOCKING_STATUSES or status >= _SERVER_ERROR_MIN:
        read = await read_capped(response, REFUSAL_BODY_BYTES)
        body = decode_html(read[0], ctype) if read else ""
        wall = detect_bot_wall(status, dict(meta.headers), body)
        if wall is not None:
            return meta.out(FetchStatus.BLOCKED, wall.detail, failure(wall.cause))
        return meta.out(FetchStatus.ERROR, f"http: {status}", failure(FailureCause.HTTP_5XX))
    if not _HTTP_OK_MIN <= status <= _HTTP_OK_MAX:
        return meta.out(FetchStatus.ERROR, f"http: {status}", SUCCESS)
    return await _read_ok(response, max_bytes, mode, meta)


async def handle_response(
    response: httpx.Response, max_bytes: int, mode: BodyMode
) -> HopOutcome | Redirect:
    """Classify one received response per 1.6 and 1.7; stacked or unknown codings are refused."""
    try:
        return await _handle(response, max_bytes, mode)
    except UnsupportedEncodingError:
        return HopOutcome(
            FetchStatus.ERROR, "http: unsupported content encoding", failure(FailureCause.OTHER),
            response.status_code, response.headers.get("content-type"),
            kept_headers(response.headers.multi_items()), None, True,
        )  # fmt: skip


async def _read_ok(
    response: httpx.Response, max_bytes: int, mode: BodyMode, meta: _Meta
) -> HopOutcome:
    mtype = media_type(meta.content_type)
    accepted = HTML_TYPES if mode is BodyMode.HTML else TEXT_TYPES
    if mtype is not None and mtype not in accepted:
        return meta.out(FetchStatus.NON_HTML, f"non_html: {mtype}", SUCCESS)
    read = await read_capped(response, max_bytes, sniff=mtype is None and mode is BodyMode.HTML)
    if read is None:
        return meta.out(FetchStatus.NON_HTML, "non_html: unknown", SUCCESS)
    body, truncated = read
    text = decode_html(body, meta.content_type)
    if truncated:
        text = cut_at_last_tag_end(text) if mode is BodyMode.HTML else text
        return meta.out(
            FetchStatus.TOO_LARGE, f"too_large: cut at {max_bytes} bytes", SUCCESS, text
        )
    if mode is BodyMode.HTML:
        wall = detect_bot_wall(meta.http_status, dict(meta.headers), text)
        if wall is not None:
            return meta.out(FetchStatus.BLOCKED, wall.detail, failure(wall.cause))
    return meta.out(FetchStatus.HTTP, None, SUCCESS, text)
