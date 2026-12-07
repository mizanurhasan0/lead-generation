"""Mapping of browser navigation failures to results (04-enrich.md sections 1.7 and 3)."""

from leadatlas.domain import FailureCause, FetchStatus
from leadatlas.enrich.fetch.outcome import HopOutcome
from leadatlas.enrich.fetch.throttle import NO_RECORD, SUCCESS, failure
from leadatlas.enrich.render.routing import Refusal

# Chrome net error names, checked in order; the first contained in the message wins.
_NET_ERRORS: tuple[tuple[str, FetchStatus, str, FailureCause | None], ...] = (
    ("ERR_PROXY_CONNECTION_FAILED", FetchStatus.ERROR, "proxy: connect failed", None),
    ("ERR_TUNNEL_CONNECTION_FAILED", FetchStatus.ERROR, "proxy: connect failed", None),
    ("ERR_PROXY_AUTH", FetchStatus.ERROR, "proxy: auth required", None),
    ("ERR_NAME_NOT_RESOLVED", FetchStatus.DNS_ERROR, "dns: no such host", FailureCause.CONNECTION),
    ("ERR_CONNECTION_REFUSED", FetchStatus.ERROR, "connect: refused", FailureCause.CONNECTION),
    ("ERR_CONNECTION_RESET", FetchStatus.ERROR, "connect: reset", FailureCause.CONNECTION),
    ("ERR_CONNECTION_CLOSED", FetchStatus.ERROR, "connect: reset", FailureCause.CONNECTION),
    ("ERR_ADDRESS_UNREACHABLE", FetchStatus.ERROR, "connect: unreachable", FailureCause.CONNECTION),
    ("ERR_INTERNET_DISCONNECTED", FetchStatus.ERROR, "connect: unreachable", FailureCause.CONNECTION),  # noqa: E501
    ("ERR_CONNECTION_TIMED_OUT", FetchStatus.TIMEOUT, "timeout: connect", FailureCause.TIMEOUT),
    ("ERR_TIMED_OUT", FetchStatus.TIMEOUT, "timeout: connect", FailureCause.TIMEOUT),
    ("ERR_CERT_COMMON_NAME_INVALID", FetchStatus.SSL_ERROR, "ssl: hostname mismatch", FailureCause.OTHER),  # noqa: E501
    ("ERR_CERT_", FetchStatus.SSL_ERROR, "ssl: certificate verify failed", FailureCause.OTHER),
    ("ERR_SSL_", FetchStatus.SSL_ERROR, "ssl: handshake failed", FailureCause.OTHER),
    ("ERR_TOO_MANY_REDIRECTS", FetchStatus.ERROR, "redirect: too many", None),
    ("ERR_INVALID_RESPONSE", FetchStatus.ERROR, "http: protocol error", FailureCause.OTHER),
    ("ERR_EMPTY_RESPONSE", FetchStatus.ERROR, "http: protocol error", FailureCause.OTHER),
)  # fmt: skip


def navigation_failure(message: str, blocked: Refusal | None) -> HopOutcome:
    """Map the error text of a failed ``page.goto`` to a hop outcome.

    A navigation our route handler aborted reports the handler's reason, not Chrome's text.
    """
    if blocked is not None:
        verdict = (
            NO_RECORD
            if blocked.status is FetchStatus.UNSAFE_TARGET
            else failure(FailureCause.CONNECTION)
        )
        return HopOutcome(blocked.status, blocked.error, verdict)
    if "Download is starting" in message:
        return HopOutcome(FetchStatus.NON_HTML, "non_html: download", SUCCESS)
    for name, status, error, cause in _NET_ERRORS:
        if name in message:
            if error.startswith("proxy:"):
                return HopOutcome(status, error, NO_RECORD, proxy_ok=False)
            verdict = SUCCESS if cause is None else failure(cause)
            return HopOutcome(status, error, verdict)
    return HopOutcome(FetchStatus.ERROR, "render: navigation failed", failure(FailureCause.OTHER))


def navigation_timeout() -> HopOutcome:
    """Return the outcome of a navigation that did not reach ``domcontentloaded`` in time."""
    return HopOutcome(FetchStatus.TIMEOUT, "timeout: navigation", failure(FailureCause.TIMEOUT))
