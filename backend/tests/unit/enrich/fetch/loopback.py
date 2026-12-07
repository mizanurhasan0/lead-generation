"""Tiny loopback HTTP servers for the egress-proxy tests (127.0.0.1 only, never the internet)."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

Reply = tuple[int, dict[str, str], bytes]
Router = Callable[[str, dict[str, str]], Reply]


@dataclass
class LoopbackServer:
    """Answers each request with ``router(path, headers)`` and records what it saw."""

    router: Router
    requests: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)
    connections: int = 0
    port: int = 0
    _server: asyncio.Server | None = None

    async def start(self) -> "LoopbackServer":
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = int(self._server.sockets[0].getsockname()[1])
        return self

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        try:
            head = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, OSError):
            writer.close()
            return
        lines = head.decode("latin-1").split("\r\n")
        method, path, _version = lines[0].split(" ", 2)
        headers = {}
        for line in lines[1:]:
            name, sep, value = line.partition(":")
            if sep:
                headers[name.strip().lower()] = value.strip()
        self.requests.append((method, path, headers))
        status, extra, body = self.router(path, headers)
        out = [f"HTTP/1.1 {status} X", f"Content-Length: {len(body)}", "Connection: close"]
        out += [f"{k}: {v}" for k, v in extra.items()]
        writer.write(("\r\n".join(out) + "\r\n\r\n").encode() + body)
        await writer.drain()
        writer.close()

    async def aclose(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server.abort_clients()
            await self._server.wait_closed()


Streams = tuple[asyncio.StreamReader, asyncio.StreamWriter]


def mapped_connector(
    mapping: dict[str, int], attempts: list[tuple[str, int]]
) -> Callable[[str, int], Awaitable[Streams]]:
    """Return a ``Connector`` that sends validated public IPs to local ports and records every
    attempt; any other address raises (it would mean the egress let it through)."""

    async def connect(address: str, port: int) -> Streams:
        attempts.append((address, port))
        if address not in mapping:
            msg = f"unexpected connection to {address}:{port}"
            raise OSError(msg)
        return await asyncio.open_connection("127.0.0.1", mapping[address])

    return connect
