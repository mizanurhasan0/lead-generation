"""The network guard: a product process reaches exactly the ports of its scenario, on loopback.

The scenarios point each configurable origin of the product at a fake server on 127.0.0.1
(``env.py``) and assert on the request logs of those servers. The guard is the proof that nothing
else was tried. Under it a process may open TCP and UDP connections to a short list of ports
(the database and the scenario's fake servers), may use unix sockets inside the test's temporary
directory (Chrome keeps its process singleton there), and nothing else: no other port, no other
host, and neither the sockets nor the Mach services of the system resolver, so no host name can
be looked up through the operating system.

On macOS the guard is a ``sandbox-exec`` profile. Its ``localhost`` keyword covers every address
of the machine, loopback included; every server of a scenario binds 127.0.0.1 only. Another
platform has no guard: tests then see ``None`` and every test that may start a search or a
browser skips, naming the missing tool, because without the guard it could not prove that it
stayed offline. (A Linux network namespace with loopback only would also hide the PostgreSQL
server from the process.)

``self_check`` runs once per session and fails the run when the guard is not what it claims.
"""

import contextlib
import json
import os
import platform
import socket
import subprocess
import sys
import threading
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")
RESOLVER_SOCKETS = ("/var/run/mDNSResponder", "/private/var/run/mDNSResponder")
CHECK_TIMEOUT_S = 30.0
MAX_PORT = 65535

_PROFILE = """\
(version 1)
(allow default)
(deny network*)
(allow network-bind (local unix-socket))
(allow network-inbound (local unix-socket))
{ports}(allow network-outbound (remote unix-socket (subpath {tmp})))
(deny mach-lookup (global-name "com.apple.dnssd.service"))
(deny mach-lookup (global-name "com.apple.SystemConfiguration.configd"))
"""
"""A blanket deny, then exactly what a scenario needs. A port is matched by ``remote tcp`` or
``remote udp``; an ``ip`` filter takes only ``*`` or ``localhost``."""

_UDP_REPLIES = '(allow network-inbound (local udp "*:*"))\n'
"""Added when a scenario has a UDP server. A DNS client sends unconnected datagrams, which the
sandbox refuses without this rule even towards an allowed port. Where a datagram may be *sent*
is still decided by the per-port outbound rules; ``self_check`` proves both."""

# Runs under the guard with two loopback ports: ``allowed`` must connect, ``refused`` (a port the
# test process listens on) must be refused for TCP and UDP. Nothing leaves the loopback.
_PROBE = """\
import json, socket, sys


def attempt(action):
    try:
        action()
        return "ok"
    except OSError as exc:
        return type(exc).__name__


def tcp(host, port):
    def run():
        socket.create_connection((host, port), timeout=3).close()

    return run


def udp(host, port):
    def run():
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.sendto(b"x", (host, port))
        finally:
            sock.close()

    return run


def unix(path):
    def run():
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(path)
        finally:
            sock.close()

    return run


def udp_round_trip(host, port):
    def run():
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(3)
        try:
            sock.sendto(b"x", (host, port))
            sock.recv(16)
        finally:
            sock.close()

    return run


allowed, refused, echo = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
results = {
    "udp_allowed": attempt(udp_round_trip("127.0.0.1", echo)),
    "allowed": attempt(tcp("127.0.0.1", allowed)),
    "tcp_refused": attempt(tcp("127.0.0.1", refused)),
    "udp_refused": attempt(udp("127.0.0.1", refused)),
    "resolver": [attempt(unix(path)) for path in sys.argv[4:]],
}
print(json.dumps(results))
"""


class GuardIneffectiveError(Exception):
    """The guard is installed but lets something through, or blocks what the tests need."""


@dataclass(frozen=True, slots=True)
class NetworkGuard:
    """Wraps a command line so that the process it starts reaches the allowed ports only."""

    tool: str
    profile: str

    def wrap(self, argv: Sequence[str]) -> tuple[str, ...]:
        """``argv`` prefixed with the tool and its profile."""
        return (self.tool, "-p", self.profile, *argv)


@dataclass(frozen=True, slots=True)
class GuardFactory:
    """Builds the guards of one session: the same tool and the same temporary root."""

    tmp_root: Path

    def build(self, *, tcp: Sequence[int], udp: Sequence[int]) -> NetworkGuard:
        """The guard that lets loopback ``tcp`` and ``udp`` ports through, nothing else."""
        rules = [
            f'(allow network-outbound (remote {proto} "localhost:{port}"))\n'
            for proto, ports in (("tcp", tcp), ("udp", udp))
            for port in ports
        ]
        if udp:
            rules.append(_UDP_REPLIES)
        profile = _PROFILE.format(ports="".join(rules), tmp=json.dumps(str(self.tmp_root)))
        return NetworkGuard(str(SANDBOX_EXEC), profile)


def missing_tool() -> str | None:
    """Why this platform has no guard; ``None`` when it has one."""
    if platform.system() != "Darwin":
        return (
            f"no network guard exists for {platform.system()}: "
            f"{SANDBOX_EXEC} (macOS) is the only one"
        )
    if not SANDBOX_EXEC.is_file() or not os.access(SANDBOX_EXEC, os.X_OK):
        return f"{SANDBOX_EXEC} is missing or not executable"
    return None


@contextlib.contextmanager
def udp_echo() -> Iterator[int]:
    """A loopback UDP port that answers every datagram, for the guard's own check."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(0.1)
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            try:
                data, peer = sock.recvfrom(16)
            except TimeoutError:
                continue
            sock.sendto(data, peer)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield sock.getsockname()[1]
    finally:
        stop.set()
        thread.join()
        sock.close()


def self_check(guard: NetworkGuard, *, allowed: int, refused: int, echo: int) -> None:
    """Raise ``GuardIneffectiveError`` unless, under the guard, ``allowed`` connects and ``echo``
    answers a datagram on loopback, and ``refused``, the resolver's sockets and (by the same
    rules) every other port do not."""
    for port in (allowed, refused, echo):
        if not 1 <= port <= MAX_PORT:
            raise GuardIneffectiveError(f"{port} is not a port number")
    ports = (str(allowed), str(refused), str(echo))
    argv = guard.wrap([sys.executable, "-c", _PROBE, *ports, *RESOLVER_SOCKETS])
    try:
        run = subprocess.run(  # noqa: S603 - the sandbox tool and this interpreter, nothing else
            argv, capture_output=True, text=True, check=False, timeout=CHECK_TIMEOUT_S
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GuardIneffectiveError(f"{guard.tool} could not run its probe: {exc}") from exc
    if run.returncode != 0:
        raise GuardIneffectiveError(f"the guard's probe exited {run.returncode}: {run.stderr}")
    seen = json.loads(run.stdout)
    problems = _problems(seen)
    if problems:
        raise GuardIneffectiveError(
            f"{SANDBOX_EXEC} is not effective: " + "; ".join(problems) + f" (probe: {seen})"
        )


def _problems(seen: dict[str, object]) -> list[str]:
    expected = {
        "allowed": "ok",
        "udp_allowed": "ok",
        "tcp_refused": "PermissionError",
        "udp_refused": "PermissionError",
    }
    problems = [
        f"{name} gave {seen.get(name)!r}, expected {want!r}"
        for name, want in expected.items()
        if seen.get(name) != want
    ]
    resolvers = seen.get("resolver")
    if not isinstance(resolvers, list) or any(r != "PermissionError" for r in resolvers):
        problems.append(f"the system resolver socket is not refused (probe: {resolvers})")
    return problems
