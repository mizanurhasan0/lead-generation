"""Per-platform social profile rules (04-enrich.md section 6.3 table)."""

import re
from collections.abc import Callable
from dataclasses import dataclass

import phonenumbers

from leadatlas.domain import SocialPlatform
from leadatlas.enrich.extract.social_url import SocialUrl, split_social_url

_TWO = 2  # segments of a "<kind>/<name>" profile path
_THREE = 3  # segments of a "people/<name>/<id>" path
Rule = Callable[[SocialUrl], tuple[str, str] | None]


@dataclass(frozen=True, slots=True)
class SocialMatch:
    """An accepted social profile: platform, canonical URL and handle."""

    platform: SocialPlatform
    url: str
    handle: str


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


_PLATFORM_NAMES: dict[SocialPlatform, frozenset[str]] = {
    platform: frozenset({platform.value}) for platform in SocialPlatform
} | {SocialPlatform.X: frozenset({"x", "twitter"})}


def _root(url: SocialUrl, size: int, tabs: frozenset[str]) -> bool:
    """True when the URL has no segment beyond the profile root, or one allowed tab."""
    extra = url.segments[size:]
    return not extra or (len(extra) == 1 and extra[0].lower() in tabs)


def _dots_ok(handle: str) -> bool:
    return not handle.startswith(".") and not handle.endswith(".")


_LI_KINDS = _words("company school showcase")
_LI_TABS = _words("about posts jobs people life")
_LI_SLUG = re.compile(r"[a-z0-9._%-]{1,100}")


def _linkedin(url: SocialUrl) -> tuple[str, str] | None:
    seg = url.segments
    if len(seg) < _TWO or seg[0].lower() not in _LI_KINDS or not _root(url, _TWO, _LI_TABS):
        return None
    kind, slug = seg[0].lower(), seg[1].lower()
    if not _LI_SLUG.fullmatch(slug) or not _dots_ok(slug):
        return None
    return slug, f"https://www.linkedin.com/{kind}/{slug}"


_FB_REJECT = _words(
    "sharer sharer.php share share.php dialog plugins tr login login.php l.php events groups "
    "watch marketplace gaming hashtag help policies privacy legal terms ads business photo "
    "photo.php photos video videos story.php permalink.php media notes home.php recover reg r.php"
)
_FB_TABS = _words("about reviews photos videos services shop community menu")
_FB_HANDLE = re.compile(r"[a-z0-9.]{5,50}")
_FB_SLUG = re.compile(r"[a-z0-9._-]{1,100}")
_FB_ID = "https://www.facebook.com/profile.php?id="


def _facebook(url: SocialUrl) -> tuple[str, str] | None:
    seg = url.segments
    first = seg[0].lower() if seg else ""
    if first == "profile.php":
        page_id = url.query.get("id", "")
        ok = page_id.isdigit() and _root(url, 1, _FB_TABS)
        return (page_id, _FB_ID + page_id) if ok else None
    if first in {"people", "pages"}:
        ok = len(seg) >= _THREE and seg[2].isdigit() and _root(url, _THREE, _FB_TABS)
        return (seg[2], _FB_ID + seg[2]) if ok else None
    if first == "p":
        slug = seg[1].lower() if len(seg) > 1 else ""
        ok = bool(_FB_SLUG.fullmatch(slug)) and _root(url, 2, _FB_TABS)
        return (slug, f"https://www.facebook.com/p/{slug}") if ok else None
    size = 1
    if first == "pg" and len(seg) > 1:
        first, size = seg[1].lower(), 2
    if first in _FB_REJECT or first.endswith(".php") or not _root(url, size, _FB_TABS):
        return None
    if not _FB_HANDLE.fullmatch(first) or not _dots_ok(first):
        return None
    return first, f"https://www.facebook.com/{first}"


_IG_REJECT = _words(
    "p reel reels tv explore accounts stories direct about developer legal privacy terms share "
    "web api oauth challenge directory tags locations"
)
_IG_TABS = _words("reels tagged")
_IG_HANDLE = re.compile(r"[a-z0-9._]{1,30}")


def _instagram(url: SocialUrl) -> tuple[str, str] | None:
    seg = url.segments
    start = 1 if seg and seg[0].lower() == "_u" else 0
    if len(seg) <= start or not _root(url, start + 1, _IG_TABS):
        return None
    handle = seg[start].lower()
    if handle in _IG_REJECT or not _IG_HANDLE.fullmatch(handle) or not _dots_ok(handle):
        return None
    return handle, f"https://www.instagram.com/{handle}"


_X_REJECT = _words(
    "intent share home search hashtag i explore login signup settings messages notifications "
    "compose tos privacy about download account widgets oauth"
)
_X_TABS = _words("with_replies media")
_X_HANDLE = re.compile(r"[a-z0-9_]{1,15}")


def _x(url: SocialUrl) -> tuple[str, str] | None:
    seg = url.segments
    if not seg and url.fragment.startswith("!/"):
        legacy = tuple(part for part in url.fragment[2:].split("/") if part)
        url = SocialUrl(url.platform, url.host, legacy, {}, "")
        seg = legacy
    if not seg or not _root(url, 1, _X_TABS):
        return None
    handle = seg[0].lower()
    if handle in _X_REJECT or not _X_HANDLE.fullmatch(handle):
        return None
    return handle, f"https://x.com/{handle}"


_YT_TABS = _words("featured videos about streams shorts playlists community")
_YT_HANDLE = re.compile(r"[A-Za-z0-9._-]{3,30}")
_YT_CHANNEL = re.compile(r"UC[A-Za-z0-9_-]{22}")
_YT_NAME = re.compile(r"[a-z0-9._-]{1,100}")


def _youtube(url: SocialUrl) -> tuple[str, str] | None:
    seg = url.segments
    if not seg:
        return None
    first = seg[0]
    if first.startswith("@"):
        handle = first[1:].lower()
        ok = bool(_YT_HANDLE.fullmatch(handle)) and _dots_ok(handle) and _root(url, 1, _YT_TABS)
        return (handle, f"https://www.youtube.com/@{handle}") if ok else None
    kind = first.lower()
    if len(seg) < _TWO or not _root(url, _TWO, _YT_TABS):
        return None
    if kind == "channel" and _YT_CHANNEL.fullmatch(seg[1]):
        return seg[1], f"https://www.youtube.com/channel/{seg[1]}"
    name = seg[1].lower()
    if kind in {"c", "user"} and _YT_NAME.fullmatch(name):
        return name, f"https://www.youtube.com/{kind}/{name}"
    return None


def _at_handle(url: SocialUrl, pattern: re.Pattern[str]) -> str | None:
    seg = url.segments
    if len(seg) != 1 or not seg[0].startswith("@"):
        return None
    handle = seg[0][1:].lower()
    return handle if pattern.fullmatch(handle) and _dots_ok(handle) else None


_TT_HANDLE = re.compile(r"[a-z0-9._]{2,24}")
_THREADS_HANDLE = re.compile(r"[a-z0-9._]{1,30}")


def _tiktok(url: SocialUrl) -> tuple[str, str] | None:
    handle = _at_handle(url, _TT_HANDLE)
    return (handle, f"https://www.tiktok.com/@{handle}") if handle else None


def _threads(url: SocialUrl) -> tuple[str, str] | None:
    handle = _at_handle(url, _THREADS_HANDLE)
    return (handle, f"https://www.threads.com/@{handle}") if handle else None


_PIN_REJECT = _words(
    "pin pins search explore ideas login signup oauth business about _ today topics categories "
    "settings password source offsite resource discover videos shopping"
)
_PIN_HANDLE = re.compile(r"[a-z0-9_]{3,30}")


def _pinterest(url: SocialUrl) -> tuple[str, str] | None:
    handle = url.segments[0].lower() if url.segments else ""
    if handle in _PIN_REJECT or not _PIN_HANDLE.fullmatch(handle):
        return None
    return handle, f"https://www.pinterest.com/{handle}"


_WA_CODE = re.compile(r"[A-Z0-9]{8,24}")
_WA_DIGITS = re.compile(r"[0-9]{7,15}")


def whatsapp_digits(raw: str) -> str | None:
    """Return the international digits of a WhatsApp number when it is a valid phone number."""
    digits = raw.replace("+", "").replace(" ", "").replace("-", "")
    digits = digits.removeprefix("00")
    if not _WA_DIGITS.fullmatch(digits):
        return None
    try:
        number = phonenumbers.parse("+" + digits, None)
    except phonenumbers.NumberParseException:
        return None
    return digits if phonenumbers.is_valid_number(number) else None


def _whatsapp(url: SocialUrl) -> tuple[str, str] | None:
    seg = url.segments
    if url.host == "wa.me" and len(seg) == _TWO and seg[0] == "message":
        code = seg[1]
        return (code, f"https://wa.me/message/{code}") if _WA_CODE.fullmatch(code) else None
    if url.host == "wa.me" and len(seg) == 1:
        raw = seg[0]
    elif (url.host, seg) in {("wa.me", ()), ("whatsapp:send", ())} or (
        url.host in {"api.whatsapp.com", "whatsapp.com"} and seg in {("send",), ()}
    ):
        raw = url.query.get("phone", "")
    else:
        return None
    digits = whatsapp_digits(raw)
    return (digits, f"https://wa.me/{digits}") if digits else None


_TG_REJECT = _words(
    "joinchat share addstickers addemoji addtheme proxy socks setlanguage iv c login "
    "confirmphone invoice boost m"
)
_TG_HANDLE = re.compile(r"[a-z][a-z0-9_]{3,31}")


def _telegram(url: SocialUrl) -> tuple[str, str] | None:
    seg = url.segments
    if seg and seg[0].lower() == "s":
        seg = seg[1:]
    if len(seg) != 1:
        return None
    handle = seg[0].lower()
    if handle in _TG_REJECT or not _TG_HANDLE.fullmatch(handle):
        return None
    return handle, f"https://t.me/{handle}"


_GH_REJECT = _words(
    "login join signup features pricing about contact enterprise marketplace explore topics "
    "collections trending sponsors settings notifications search apps site security "
    "customer-stories readme new issues pulls codespaces organizations share"
)
_GH_OWNER = re.compile(r"[a-z0-9][a-z0-9-]{0,38}")


def _github(url: SocialUrl) -> tuple[str, str] | None:
    seg = url.segments
    index = 1 if seg and seg[0].lower() == "orgs" else 0
    owner = seg[index].lower() if len(seg) > index else ""
    if owner in _GH_REJECT or not _GH_OWNER.fullmatch(owner):
        return None
    if "--" in owner or owner.endswith("-"):
        return None
    return owner, f"https://github.com/{owner}"


_RULES: dict[SocialPlatform, Rule] = {
    SocialPlatform.LINKEDIN: _linkedin,
    SocialPlatform.FACEBOOK: _facebook,
    SocialPlatform.INSTAGRAM: _instagram,
    SocialPlatform.X: _x,
    SocialPlatform.YOUTUBE: _youtube,
    SocialPlatform.TIKTOK: _tiktok,
    SocialPlatform.PINTEREST: _pinterest,
    SocialPlatform.WHATSAPP: _whatsapp,
    SocialPlatform.TELEGRAM: _telegram,
    SocialPlatform.THREADS: _threads,
    SocialPlatform.GITHUB: _github,
}


def parse_social_url(url: str, *, base: str | None = None) -> SocialMatch | None:
    """Return the canonical profile behind ``url`` when a platform rule accepts it.

    Share links, content links, personal LinkedIn profiles, short links and the platform's
    own account are rejected. ``base`` resolves relative URLs.
    """
    parts = split_social_url(url, base=base)
    if parts is None:
        return None
    accepted = _RULES[parts.platform](parts)
    if accepted is None:
        return None
    handle, canonical = accepted
    if handle.lower() in _PLATFORM_NAMES[parts.platform]:
        return None
    return SocialMatch(parts.platform, canonical, handle)
