"""Proxy parsing, validation and masking, plus client adapters (06 B4).

Credentials live only inside ``Proxy.url`` (a ``SecretStr``). Everything that may reach a log,
an exception message or an API response uses ``Proxy.label``, which never contains them.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import overload
from urllib.parse import quote, unquote, urlsplit

from pydantic import SecretStr

from leadatlas.domain import ConfigError, Proxy

ALLOWED_SCHEMES = frozenset({"http", "https", "socks5"})
MAX_PROXIES = 100
"""Upper bound on configured proxies (06 B4)."""

MAX_PORT = 65_535
MASK = "***"
AUTH_SUFFIX = " (auth)"
"""Appended to the label of a proxy that has credentials."""

SOCKS5_CREDENTIALS_MESSAGE = (
    "SOCKS5 proxies with a username or password are not supported, because Chrome cannot "
    "authenticate to a SOCKS proxy. Use an HTTP(S) proxy with credentials, or a SOCKS5 proxy "
    "without credentials. Entry: {label}"
)


@dataclass(frozen=True, slots=True)
class _Parts:
    scheme: str
    host: str
    port: int
    username: str | None
    password: str | None


def parse_proxies(urls: Iterable[str | SecretStr]) -> tuple[Proxy, ...]:
    """Validate proxy URLs and return them as ``Proxy`` values, duplicates removed.

    Raises ``ConfigError`` naming every bad entry by its masked label; the message never
    contains a user name or password.
    """
    proxies: list[Proxy] = []
    seen: set[tuple[str, str, int, str | None]] = set()
    labels: set[str] = set()
    problems: list[str] = []
    for raw in urls:
        text = raw.get_secret_value() if isinstance(raw, SecretStr) else raw
        try:
            parts = _parse(text.strip())
        except ValueError as exc:
            problems.append(str(exc))
            continue
        key = (parts.scheme, parts.host, parts.port, parts.username)
        if key not in seen:
            seen.add(key)
            proxies.append(_to_proxy(parts, labels))
    if len(proxies) > MAX_PROXIES:
        problems.append(f"{len(proxies)} proxies configured; at most {MAX_PROXIES} are allowed")
    if problems:
        raise ConfigError("invalid proxy configuration: " + "; ".join(problems))
    return tuple(proxies)


def mask_url(raw: str) -> str:
    """Return ``raw`` reduced to ``scheme://[***@]host:port``, safe to log or show."""
    scheme, sep, rest = raw.strip().partition("://")
    if not sep:
        scheme, rest = "", raw.strip()
    # Everything up to the LAST "@" may be credentials, even when an unencoded "/", "?" or
    # "#" in the password would make a URL parser end the authority early.
    if "@" in rest:
        rest = f"{MASK}@{rest.rsplit('@', 1)[1]}"
    for stop in "/?#":
        rest = rest.split(stop, 1)[0]
    return f"{scheme}://{rest}" if scheme else rest


def _parse(text: str) -> _Parts:
    label = mask_url(text)
    try:
        split = urlsplit(text)
        port = split.port
    except ValueError:
        msg = f"{label}: not a valid proxy URL (expected scheme://[user[:password]@]host:port)"
        raise ValueError(msg) from None
    scheme = split.scheme.lower()
    if "@" in text.partition("://")[2] and "@" not in split.netloc:
        msg = f"{label}: credentials must be percent-encoded (an '@' is outside the host part)"
        raise ValueError(msg)
    if scheme not in ALLOWED_SCHEMES:
        msg = f"{label}: scheme must be one of {sorted(ALLOWED_SCHEMES)}"
        raise ValueError(msg)
    if not split.hostname:
        msg = f"{label}: host is missing"
        raise ValueError(msg)
    if port is None or not 1 <= port <= MAX_PORT:
        msg = f"{label}: port is required (1..{MAX_PORT})"
        raise ValueError(msg)
    if split.path not in {"", "/"} or split.query or split.fragment:
        msg = f"{label}: a proxy URL has no path, query or fragment"
        raise ValueError(msg)
    username = unquote(split.username) if split.username else None
    password = unquote(split.password) if split.password else None
    if scheme == "socks5" and (username or password):
        raise ValueError(SOCKS5_CREDENTIALS_MESSAGE.format(label=label))
    return _Parts(scheme, split.hostname, port, username, password)


def _host_port(parts: _Parts) -> str:
    host = f"[{parts.host}]" if ":" in parts.host else parts.host
    return f"{host}:{parts.port}"


def _label(parts: _Parts, taken: set[str]) -> str:
    # The domain ``Proxy`` model forbids "@" in labels, so credentials are marked with a
    # suffix instead of the "***@" form of 06 B4 (contract change request in the hand-back).
    base = f"{parts.scheme}://{_host_port(parts)}"
    if parts.username is not None or parts.password is not None:
        base += AUTH_SUFFIX
    label, ordinal = base, 1
    while label in taken:
        ordinal += 1
        label = f"{base} #{ordinal}"
    taken.add(label)
    return label


def _to_proxy(parts: _Parts, taken: set[str]) -> Proxy:
    label = _label(parts, taken)
    server = f"{parts.scheme}://{_host_port(parts)}"
    if parts.username is None and parts.password is None:
        return Proxy(url=SecretStr(server), scheme=parts.scheme, label=label)
    userinfo = quote(parts.username or "", safe="")
    if parts.password is not None:
        userinfo += ":" + quote(parts.password, safe="")
    url = f"{parts.scheme}://{userinfo}@{_host_port(parts)}"
    return Proxy(url=SecretStr(url), scheme=parts.scheme, label=label)


@overload
def to_playwright_proxy(proxy: Proxy) -> dict[str, str]: ...
@overload
def to_playwright_proxy(proxy: None) -> None: ...
def to_playwright_proxy(proxy: Proxy | None) -> dict[str, str] | None:
    """Return the ``proxy=`` argument for ``browser.new_context``; ``None`` means direct.

    Credential keys are present only when the proxy has credentials.
    """
    if proxy is None:
        return None
    split = urlsplit(proxy.url.get_secret_value())
    host = split.hostname or ""
    host = f"[{host}]" if ":" in host else host
    config = {"server": f"{split.scheme}://{host}:{split.port}"}
    if split.username is not None:
        config["username"] = unquote(split.username)
    if split.password is not None:
        config["password"] = unquote(split.password)
    return config


@overload
def to_httpx_proxy(proxy: Proxy) -> str: ...
@overload
def to_httpx_proxy(proxy: None) -> None: ...
def to_httpx_proxy(proxy: Proxy | None) -> str | None:
    """Return the ``proxy=`` argument for ``httpx.AsyncClient``; ``None`` means direct.

    The proxy is fixed per client, so callers keep one client per ``Proxy.label``. SOCKS
    proxies need the ``httpx[socks]`` extra.
    """
    if proxy is None:
        return None
    return proxy.url.get_secret_value()
