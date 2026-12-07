"""URL normalisation and registrable domains (04-enrich.md sections 0 and 1.1)."""

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import idna
import tldextract

from leadatlas.domain import FetchStatus

MAX_URL_CHARS = 2_048
MAX_HOST_CHARS = 253
MIN_DNS_LABELS = 2
DEFAULT_PORTS = {"http": 80, "https": 443}
_ASCII_WS = " \t\n\r\x0b\x0c"
_DEL = 0x7F
_FIRST_PRINTABLE = 0x20
# A scheme prefix that is not "host:port" (a port is digits followed by "/" or the end).
_SCHEME_ONLY = re.compile(r"([A-Za-z][A-Za-z0-9+.-]{0,31}):(?!\d{1,5}(?:[/?#]|$))")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
# Names that never belong to a public business website (04 section 1.1 rule 6).
BLOCKED_NAME_SUFFIXES = (
    ".localhost", ".local", ".internal", ".intranet", ".lan", ".home", ".corp", ".home.arpa",
    ".onion", ".test", ".invalid", ".example",
)  # fmt: skip

# Only the snapshot shipped inside tldextract is used: no network fetch, no disk cache.
_EXTRACT = tldextract.TLDExtract(
    suffix_list_urls=(), cache_dir=None, fallback_to_snapshot=True, include_psl_private_domains=True
)


@dataclass(frozen=True, slots=True)
class NormalisedUrl:
    """A URL that passed the rules of 04 section 1.1; ``host`` is lower-case A-label form."""

    scheme: str
    host: str
    port: int
    path: str
    query: str
    is_ip: bool

    @property
    def authority(self) -> str:
        """Return ``host[:port]`` with brackets for IPv6 and the port only when non-default."""
        host = f"[{self.host}]" if ":" in self.host else self.host
        if self.port == DEFAULT_PORTS[self.scheme]:
            return host
        return f"{host}:{self.port}"

    @property
    def origin(self) -> str:
        """Return ``scheme://authority``."""
        return f"{self.scheme}://{self.authority}"

    @property
    def target(self) -> str:
        """Return the path plus the query, as sent in the request line."""
        return f"{self.path}?{self.query}" if self.query else self.path

    @property
    def url(self) -> str:
        """Return the normalised URL in hostname form."""
        return f"{self.origin}{self.target}"


@dataclass(frozen=True, slots=True)
class UrlRejected:
    """Why a URL failed 04 section 1.1; ``error`` is the prefixed result text."""

    status: FetchStatus
    error: str

    @property
    def reason(self) -> str:
        """Return the error text without its prefix (``host`` for ``unsafe: host``)."""
        return self.error.split(": ", 1)[-1]


def _invalid(detail: str = "invalid") -> UrlRejected:
    return UrlRejected(FetchStatus.ERROR, f"url: {detail}")


def _unsafe(detail: str) -> UrlRejected:
    return UrlRejected(FetchStatus.UNSAFE_TARGET, f"unsafe: {detail}")


def _has_bad_char(text: str) -> bool:
    return any(ord(c) < _FIRST_PRINTABLE or ord(c) == _DEL or c in " \\" for c in text)


def normalise_url(  # noqa: PLR0911 - one return per rule of 04 section 1.1
    raw: str, allowed_ports: frozenset[int]
) -> NormalisedUrl | UrlRejected:
    """Apply the eight rules of 04 section 1.1 without any DNS query."""
    text = raw.strip(_ASCII_WS)
    if not text or len(text) > MAX_URL_CHARS or _has_bad_char(text):
        return _invalid()
    scheme_only = _SCHEME_ONLY.match(text)
    if scheme_only and not text[scheme_only.end() :].startswith("//"):
        # "javascript:x", "mailto:x" or "https:foo": a scheme without an authority.
        return _invalid() if scheme_only.group(1).lower() in DEFAULT_PORTS else _unsafe("scheme")
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        explicit_port = parts.port
    except ValueError:
        return _invalid()
    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS:
        return _unsafe("scheme")
    if "@" in parts.netloc:
        return _unsafe("userinfo")
    host_or_reject = _normalise_host(parts.netloc)
    if isinstance(host_or_reject, UrlRejected):
        return host_or_reject
    host, is_ip = host_or_reject
    port = DEFAULT_PORTS[scheme] if explicit_port is None else explicit_port
    if port != DEFAULT_PORTS[scheme] and port not in allowed_ports:
        return _unsafe("port")
    return NormalisedUrl(scheme, host, port, parts.path or "/", parts.query, is_ip)


def _raw_host(netloc: str) -> str:
    if netloc.startswith("["):
        end = netloc.find("]")
        return netloc[1:end] if end > 0 else netloc[1:]
    return netloc.rsplit(":", 1)[0] if ":" in netloc else netloc


def _normalise_host(netloc: str) -> tuple[str, bool] | UrlRejected:  # noqa: PLR0911 - rules 4-6
    host = _raw_host(netloc)
    if netloc.startswith("["):
        if "%" in host:
            return _unsafe("host")
        try:
            return str(ipaddress.IPv6Address(host)), True
        except ValueError:
            return _unsafe("host")
    host = host.lower().removesuffix(".")
    if not host:
        return _invalid("bad host")
    if not host.isascii():
        try:
            host = idna.encode(host, uts46=True).decode("ascii")
        except (idna.IDNAError, UnicodeError):
            return _invalid("bad host")
    try:
        return str(ipaddress.IPv4Address(host)), True
    except ValueError:
        pass
    if not _is_dns_name(host):
        return _unsafe("host")
    if host == "localhost" or host.endswith(BLOCKED_NAME_SUFFIXES):
        return _unsafe("host")
    return host, False


def _is_dns_name(host: str) -> bool:
    labels = host.split(".")
    if len(host) > MAX_HOST_CHARS or len(labels) < MIN_DNS_LABELS:
        return False
    if labels[-1].isdigit():
        return False
    return all(_LABEL.fullmatch(label) for label in labels)


def host_of(url_or_host: str) -> str:
    """Return the lower-case host of a URL, or of a bare host; ``""`` when there is none."""
    text = url_or_host.strip(_ASCII_WS)
    if "://" not in text:
        text = "//" + text
    try:
        host = urlsplit(text).hostname or ""
    except ValueError:
        return ""
    return host.removesuffix(".")


def registrable_domain(url_or_host: str) -> str | None:
    """Return ``domain.suffix`` in lower case, or ``None`` for IP literals, bare suffixes and
    hosts longer than ``MAX_HOST_CHARS`` (no DNS name has one)."""
    host = host_of(url_or_host)
    if not host or len(host) > MAX_HOST_CHARS:
        return None
    result = _EXTRACT(host)
    if not result.domain or not result.suffix:
        return None
    return f"{result.domain}.{result.suffix}".lower()


def public_suffix(url_or_host: str) -> str | None:
    """Return the public suffix of the host (``com.bd``), or ``None`` when there is none."""
    host = host_of(url_or_host)
    suffix = _EXTRACT(host).suffix if host else ""
    return suffix.lower() or None


def site_label(registrable: str) -> str:
    """Return the leftmost label of a registrable domain (``rahimmotors`` for ``.com.bd``)."""
    return registrable.split(".", 1)[0]


def site_key_host(host: str) -> str:
    """Return the registrable domain of ``host``, or the host itself (IP literals)."""
    return registrable_domain(host) or host
