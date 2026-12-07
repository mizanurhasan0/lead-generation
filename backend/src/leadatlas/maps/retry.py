"""One Google request with the retry rule of 02 §3.3 / §6.2, returning a block instead of raising.

A transport error or a 5xx is retried twice, after 2 s and 4 s (+-25 % from ``Rng``), and the
limiter is acquired again before each retry. Any other refusal is returned as a block at once.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from leadatlas.domain import BlockKind, BlockSignal, Proxy
from leadatlas.maps.deps import MapsDeps
from leadatlas.maps.signals import Verdict, classify_http, make_signal
from leadatlas.maps.transport import GoogleTransport, TransportError, TransportResponse
from leadatlas.maps.tuning import RETRY_JITTER, TRANSPORT_RETRY_WAITS_S

_TRANSPORT_BLOCKS = {"timeout": BlockKind.TIMEOUT, "connect": BlockKind.CONNECTION}
RETRIES_EXHAUSTED = "retries_exhausted"


@dataclass(frozen=True, slots=True)
class Request:
    """What to send, and which limiter key paces it."""

    url: str
    params: Mapping[str, str]
    timeout_s: float
    target: str
    proxy: Proxy | None = None


@dataclass(frozen=True, slots=True)
class Refused:
    """A classified refusal and the answer that carried it."""

    signal: BlockSignal
    verdict: Verdict


class TransportRefusedError(Exception):
    """The transport itself was refused before it could send (a consent wall on its own page).

    Unlike ``TransportError`` this is not retried: retrying cannot leave a consent page. The
    verdict travels with it and becomes the block.
    """

    def __init__(self, verdict: Verdict) -> None:
        super().__init__(verdict.detail)
        self.verdict = verdict


async def send_with_retries(
    deps: MapsDeps, transport: GoogleTransport, request: Request
) -> TransportResponse | Refused | BlockSignal:
    """The clean answer, a ``Refused`` answer, or a block after the retries ran out."""
    failure = BlockKind.CONNECTION
    for attempt in range(len(TRANSPORT_RETRY_WAITS_S) + 1):
        if attempt > 0:
            base = TRANSPORT_RETRY_WAITS_S[attempt - 1]
            factor = deps.rng.uniform(1 - RETRY_JITTER, 1 + RETRY_JITTER)
            await deps.clock.sleep(base * factor)
            await deps.rate_limiter.acquire(request.target)
        try:
            answer = await transport.get(
                request.url, request.params, timeout_s=request.timeout_s, proxy=request.proxy
            )
        except TransportRefusedError as exc:
            signal = make_signal(exc.verdict.kind, request.target, exc.verdict.detail, deps.clock)
            return Refused(signal, exc.verdict)
        except TransportError as exc:
            failure = _TRANSPORT_BLOCKS[exc.kind]
            continue
        verdict = classify_http(answer)
        if verdict is None:
            return answer
        if verdict.kind is not BlockKind.HTTP_5XX:
            signal = make_signal(verdict.kind, request.target, verdict.detail, deps.clock)
            return Refused(signal, verdict)
        failure = BlockKind.HTTP_5XX
    return make_signal(failure, request.target, RETRIES_EXHAUSTED, deps.clock)
