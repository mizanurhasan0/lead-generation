"""Common social URL steps: absolute URL, redirector unwrap, host normalisation (04 §6.3)."""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

from leadatlas.domain import SocialPlatform

MAX_URL_CHARS = 2_048
MAX_UNWRAPS = 2
_HOST_PREFIXES = ("www.", "m.", "mobile.", "web.", "touch.", "mbasic.")
SHORT_LINK_HOSTS = frozenset(
    {"t.co", "youtu.be", "pin.it", "vm.tiktok.com", "vt.tiktok.com", "fb.me"}
)
_PINTEREST_SUFFIXES = frozenset(
    [
        "de",
        "fr",
        "es",
        "it",
        "pt",
        "ch",
        "at",
        "se",
        "dk",
        "ie",
        "ca",
        "jp",
        "ph",
        "nz",
        "cl",
        "co.uk",
        "com.au",
        "com.mx",
        "co.kr",
    ]
)
_EXACT_HOSTS: dict[str, SocialPlatform] = {
    "linkedin.com": SocialPlatform.LINKEDIN,
    "facebook.com": SocialPlatform.FACEBOOK,
    "fb.com": SocialPlatform.FACEBOOK,
    "instagram.com": SocialPlatform.INSTAGRAM,
    "instagr.am": SocialPlatform.INSTAGRAM,
    "x.com": SocialPlatform.X,
    "twitter.com": SocialPlatform.X,
    "youtube.com": SocialPlatform.YOUTUBE,
    "tiktok.com": SocialPlatform.TIKTOK,
    "pinterest.com": SocialPlatform.PINTEREST,
    "wa.me": SocialPlatform.WHATSAPP,
    "api.whatsapp.com": SocialPlatform.WHATSAPP,
    "web.whatsapp.com": SocialPlatform.WHATSAPP,
    "chat.whatsapp.com": SocialPlatform.WHATSAPP,
    "whatsapp.com": SocialPlatform.WHATSAPP,
    "t.me": SocialPlatform.TELEGRAM,
    "telegram.me": SocialPlatform.TELEGRAM,
    "telegram.dog": SocialPlatform.TELEGRAM,
    "threads.net": SocialPlatform.THREADS,
    "threads.com": SocialPlatform.THREADS,
    "github.com": SocialPlatform.GITHUB,
}
_CC_LINKEDIN = re.compile(r"[a-z]{2}\.linkedin\.com")
_LOCALE_FACEBOOK = re.compile(r"[a-z]{2}-[a-z]{2}\.facebook\.com")
_CC_PINTEREST = re.compile(r"[a-z]{2}\.pinterest\.com")


@dataclass(frozen=True, slots=True)
class SocialUrl:
    """A social URL split for the platform rules; ``segments`` are percent-decoded."""

    platform: SocialPlatform
    host: str
    segments: tuple[str, ...]
    query: dict[str, str]
    fragment: str


def strip_host(host: str) -> str:
    """Lower-case ``host`` and strip the ``www. m. mobile. web. touch. mbasic.`` prefixes."""
    host = host.lower().rstrip(".")
    stripped = True
    while stripped:
        stripped = False
        for prefix in _HOST_PREFIXES:
            if host.startswith(prefix) and host.count(".") > 1:
                host = host[len(prefix) :]
                stripped = True
    return host


def platform_for_host(host: str) -> SocialPlatform | None:
    """Return the social platform served at ``host``, or ``None`` (short-link hosts included)."""
    host = strip_host(host)
    if host in _EXACT_HOSTS:
        return _EXACT_HOSTS[host]
    if _CC_LINKEDIN.fullmatch(host):
        return SocialPlatform.LINKEDIN
    if _LOCALE_FACEBOOK.fullmatch(host):
        return SocialPlatform.FACEBOOK
    if _CC_PINTEREST.fullmatch(host) or (
        host.startswith("pinterest.") and host[len("pinterest.") :] in _PINTEREST_SUFFIXES
    ):
        return SocialPlatform.PINTEREST
    return None


def _first(query: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(query).items() if values}


def _redirect_target(url: str) -> str | None:
    parts = urlsplit(url)
    host, path, query = strip_host(parts.hostname or ""), parts.path, _first(parts.query)
    if host in {"l.facebook.com", "lm.facebook.com", "facebook.com"} and path == "/l.php":
        return query.get("u")
    if host == "l.instagram.com" and path in {"", "/"}:
        return query.get("u")
    if host == "google.com" and path == "/url":
        return query.get("q") or query.get("url")
    if host == "youtube.com" and path == "/redirect":
        return query.get("q")
    return None


def unwrap(url: str) -> str:
    """Follow known redirector links (offline, from their query) at most twice."""
    for _ in range(MAX_UNWRAPS):
        target = _redirect_target(url)
        if not target:
            break
        url = target.strip()
    return url


def split_social_url(url: str, *, base: str | None = None) -> SocialUrl | None:
    """Return the parts of ``url`` when it points at a social platform, else ``None``."""
    url = url.strip()
    if not url or len(url) > MAX_URL_CHARS:
        return None
    try:
        absolute = urljoin(base, url) if base else url
        absolute = unwrap(absolute)
        parts = urlsplit(absolute)
        host = parts.hostname or ""
    except ValueError:  # malformed authority such as an unclosed IPv6 bracket
        return None
    scheme = parts.scheme.lower()
    if scheme == "whatsapp":
        return SocialUrl(SocialPlatform.WHATSAPP, f"whatsapp:{host}", (), _first(parts.query), "")
    if scheme not in {"http", "https"} or strip_host(host) in SHORT_LINK_HOSTS:
        return None
    platform = platform_for_host(host)
    if platform is None:
        return None
    segments = tuple(seg for seg in unquote(parts.path).split("/") if seg)
    return SocialUrl(platform, strip_host(host), segments, _first(parts.query), parts.fragment)
