"""Bounded body reading: our own decompression so decoded bytes never exceed the cap (1.6).

httpx's ``aiter_bytes`` expands a whole compressed chunk before we can count it, and stacked
encodings (``gzip, gzip``) multiply that. We read ``aiter_raw`` and inflate with
``max_length``, so at most ``cap`` decoded bytes (plus one zlib window) are ever held.
"""

import zlib
from collections.abc import AsyncIterator

import httpx

from leadatlas.enrich.fetch.decode import SNIFF_BYTES, sniff_html

ACCEPT_ENCODING = "gzip, deflate"
_GZIP = frozenset({"gzip", "x-gzip"})
_DEFLATE = frozenset({"deflate"})


class UnsupportedEncodingError(Exception):
    """The response uses a content coding we refuse (stacked or unknown)."""


class _Inflater:
    """Incremental gzip or deflate decoder with an output bound per call."""

    def __init__(self, coding: str) -> None:
        self._gzip = coding in _GZIP
        self._first = True
        self._d = self._new()

    def _new(self) -> "zlib._Decompress":  # private name of the stdlib type
        return zlib.decompressobj(16 + zlib.MAX_WBITS if self._gzip else zlib.MAX_WBITS)

    def feed(self, data: bytes, limit: int) -> tuple[bytes, bool]:
        """Return at most ``limit`` decoded bytes of ``data`` and whether input is left over."""
        try:
            out = self._d.decompress(data, limit)
        except zlib.error:
            if self._gzip or not self._first:
                raise
            self._d = zlib.decompressobj(-zlib.MAX_WBITS)  # raw deflate without zlib header
            out = self._d.decompress(data, limit)
        self._first = False
        if self._d.eof and self._d.unused_data and len(out) < limit:  # concatenated gzip members
            rest = self._d.unused_data
            self._d = self._new()
            more, left = self.feed(rest, limit - len(out))
            return out + more, left
        return out, bool(self._d.unconsumed_tail)

    def tail(self) -> bytes:
        """Return pending input not yet decoded because of the output bound."""
        return self._d.unconsumed_tail


def content_coding(response: httpx.Response) -> str | None:
    """Return the single accepted coding, ``None`` for identity; raise for stacked/unknown."""
    codings = [
        c.strip().lower()
        for value in response.headers.get_list("content-encoding")
        for c in value.split(",")
        if c.strip() and c.strip().lower() != "identity"
    ]
    if not codings:
        return None
    if len(codings) > 1 or codings[0] not in _GZIP | _DEFLATE:
        raise UnsupportedEncodingError(",".join(codings)[:40])
    return codings[0]


async def _decoded_chunks(response: httpx.Response, cap: int) -> AsyncIterator[bytes]:
    coding = content_coding(response)
    if response.is_stream_consumed:  # an in-memory response httpx already read and decoded
        yield response.content[: cap + 1]
        return
    inflater = _Inflater(coding) if coding is not None else None
    produced = 0
    async for raw in response.aiter_raw():
        if inflater is None:
            yield raw
            produced += len(raw)
            if produced > cap:
                return
            continue
        data = raw
        while True:
            out, left = inflater.feed(data, cap + 1 - produced)
            produced += len(out)
            if out:
                yield out
            if produced > cap or not left:
                break
            data = inflater.tail()
        if produced > cap:
            return


async def read_capped(
    response: httpx.Response, cap: int, *, sniff: bool = False
) -> tuple[bytes, bool] | None:
    """Read decoded bytes up to ``cap``; return (body, truncated), or ``None`` when the sniff
    test fails. An empty body passes the sniff (it is a render candidate, 1.6 step 5)."""
    buffer = bytearray()
    checked = not sniff
    truncated = False
    try:
        async for chunk in _decoded_chunks(response, cap):
            room = cap - len(buffer)
            if len(chunk) > room:
                buffer.extend(chunk[:room])
                truncated = True
                break
            buffer.extend(chunk)
            if not checked and len(buffer) >= SNIFF_BYTES:
                if not sniff_html(bytes(buffer)):
                    return None
                checked = True
    except zlib.error as exc:
        msg = "invalid compressed body"
        raise httpx.DecodingError(msg) from exc
    if not checked and buffer and not sniff_html(bytes(buffer)):
        return None
    return bytes(buffer), truncated
