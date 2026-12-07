"""Per-hop outcomes and the exception mapping of 04-enrich.md section 1.7."""

import ssl
from collections.abc import Iterator
from dataclasses import dataclass

import httpx

from leadatlas.domain import FailureCause, FetchStatus
from leadatlas.enrich.fetch.throttle import NO_RECORD, SUCCESS, Verdict, failure

CAUGHT = (
    httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, httpx.CookieConflict, OSError,
    ssl.SSLError, TimeoutError, UnicodeError, ValueError,
)  # fmt: skip
"""Exception types a hop converts to a result; anything else is a programmer error."""
_HOSTNAME_MISMATCH_CODE = 62  # X509_V_ERR_HOSTNAME_MISMATCH


@dataclass(frozen=True, slots=True)
class HopOutcome:
    """The final result of one hop (not a redirect)."""

    status: FetchStatus
    error: str | None
    verdict: Verdict
    http_status: int | None = None
    content_type: str | None = None
    headers: tuple[tuple[str, str], ...] = ()
    html: str | None = None
    proxy_ok: bool | None = None


@dataclass(frozen=True, slots=True)
class Redirect:
    """A 3xx answer to follow; ``cookies`` are the name/value pairs it set."""

    location: str | None
    http_status: int
    cookies: tuple[tuple[str, str], ...]
    verdict: Verdict = SUCCESS
    proxy_ok: bool | None = True


def total_timeout() -> HopOutcome:
    """Return the outcome of a hop that exceeded the call's total budget."""
    return HopOutcome(FetchStatus.TIMEOUT, "timeout: total", failure(FailureCause.TIMEOUT))


def _chain(exc: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def _ssl_detail(exc: BaseException) -> str | None:
    for item in _chain(exc):
        if isinstance(item, ssl.SSLCertVerificationError):
            # verify_code/verify_message are only set when OpenSSL raised the error itself.
            message = str(getattr(item, "verify_message", None) or item).lower()
            code = getattr(item, "verify_code", None)
            if code == _HOSTNAME_MISMATCH_CODE or "hostname" in message:
                return "hostname mismatch"
            return "certificate verify failed"
        if isinstance(item, ssl.SSLError):
            return "handshake failed"
    return None


def _connect_detail(exc: BaseException) -> str:
    for item in _chain(exc):
        text = str(item).lower()
        if isinstance(item, ConnectionRefusedError) or "refused" in text:
            return "refused"
        if isinstance(item, ConnectionResetError) or "reset" in text:
            return "reset"
    return "unreachable"


def _timeout(detail: str) -> HopOutcome:
    return HopOutcome(FetchStatus.TIMEOUT, f"timeout: {detail}", failure(FailureCause.TIMEOUT))


def classify_exception(  # noqa: PLR0911 - one return per row of the 1.7 table
    exc: BaseException, *, via_proxy: bool
) -> HopOutcome:
    """Map a caught transport exception to a hop outcome (status, error, breaker verdict)."""
    if isinstance(exc, httpx.InvalidURL):
        # httpx parses a 3xx Location while receiving the response, even with redirects off;
        # a Location it cannot parse means the server answered with an unusable redirect.
        return HopOutcome(FetchStatus.ERROR, "redirect: invalid location", SUCCESS)
    if isinstance(exc, (ValueError, UnicodeError)) and not isinstance(exc, httpx.HTTPError):
        return HopOutcome(FetchStatus.ERROR, "url: invalid", NO_RECORD)
    ssl_detail = _ssl_detail(exc)
    if ssl_detail is not None:
        return HopOutcome(
            FetchStatus.SSL_ERROR, f"ssl: {ssl_detail}", failure(FailureCause.OTHER), proxy_ok=True
        )
    if isinstance(exc, httpx.ProxyError) or (via_proxy and isinstance(exc, httpx.ConnectError)):
        detail = "auth required" if "407" in str(exc) else "connect failed"
        return HopOutcome(FetchStatus.ERROR, f"proxy: {detail}", NO_RECORD, proxy_ok=False)
    if isinstance(exc, (httpx.ConnectTimeout, httpx.PoolTimeout)):
        return _timeout("connect")
    if isinstance(exc, httpx.TimeoutException):
        return _timeout("read")
    if isinstance(exc, TimeoutError):
        return _timeout("total")
    if isinstance(exc, (httpx.ConnectError, httpx.ReadError, httpx.WriteError, OSError)):
        error = f"connect: {_connect_detail(exc)}"
        return HopOutcome(FetchStatus.ERROR, error, failure(FailureCause.CONNECTION))
    return HopOutcome(FetchStatus.ERROR, "http: protocol error", failure(FailureCause.OTHER))
