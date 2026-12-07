"""Email repairs, validation, junk filters and classification (04-enrich.md section 6.1)."""

import re

import idna

from leadatlas.domain import ContactFlag
from leadatlas.enrich.extract.lists import (
    BLOCKED_EMAIL_DOMAINS,
    COMPLIANCE_LOCALS,
    DISPOSABLE_DOMAINS,
    FREE_MAIL_DOMAINS,
    PLACEHOLDER_LOCALS,
    ROLE_LOCALS,
    suffix_match,
)
from leadatlas.enrich.extract.suffix import is_public_suffix, registrable_domain, split_host

MIN_EMAIL = 6
MAX_EMAIL = 254
_LOCAL = re.compile(r"[a-z0-9._%+-]{1,40}")
_LABEL = re.compile(r"[a-z0-9-]{1,63}")
_NUMERIC_PREFIX = re.compile(r"^[0-9]{6,}(?=[A-Za-z])")
_MIN_AFTER_PREFIX = 2
_MIN_SUFFIX_PREFIX = 2
_MAX_SUFFIX_LABEL = 24  # longest top-level label in the public suffix list
_MIN_LABELS = 2
_GLUED_WORD = re.compile(r"[A-Z][a-z]{2,}")

_ASSET_EXTENSIONS = tuple(
    "." + ext
    for ext in [
        "png",
        "jpg",
        "jpeg",
        "gif",
        "svg",
        "webp",
        "avif",
        "bmp",
        "ico",
        "tiff",
        "css",
        "js",
        "mjs",
        "map",
        "json",
        "xml",
        "woff",
        "woff2",
        "ttf",
        "eot",
        "otf",
        "pdf",
        "zip",
        "mp4",
        "webm",
        "mp3",
        "php",
        "html",
        "htm",
    ]
)
_RETINA = re.compile(r"^[0-9](?:\.[0-9])?x\.")
_HEX_RUN = re.compile(r"[0-9a-f]{20,}")
_ALL_HEX = re.compile(r"[0-9a-f]{16,}")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_LOCAL_SEPARATORS = re.compile(r"[._+-]")
_HEX_SEPARATORS = re.compile(r"[._-]")
_FREE_MAIL_LABELS = frozenset({"yahoo", "hotmail", "outlook", "live", "gmx"})
_DIGIT_ONLY_DOMAIN = "qq.com"


def to_alabels(domain: str) -> str | None:
    """Return ``domain`` in A-labels (IDNA/UTS 46), or ``None`` when it cannot be converted."""
    if domain.isascii():
        return domain
    try:
        return idna.encode(domain, uts46=True).decode("ascii")
    except UnicodeError:  # idna.IDNAError is a UnicodeError
        return None


def _valid_local(local: str) -> bool:
    return (
        local.isascii()
        and _LOCAL.fullmatch(local) is not None
        and not local.startswith(".")
        and not local.endswith(".")
        and ".." not in local
    )


def _valid_domain(domain: str) -> str | None:
    ascii_domain = to_alabels(domain)
    if ascii_domain is None or ascii_domain.startswith("www."):
        return None
    labels = ascii_domain.split(".")
    if len(labels) < _MIN_LABELS or not all(_LABEL.fullmatch(label) for label in labels):
        return None
    registrable, suffix = split_host(ascii_domain)
    return ascii_domain if registrable and suffix else None


def validate_email(raw: str) -> str | None:
    """Return the lower-cased, A-label address when ``raw`` passes validation, else ``None``."""
    text = raw.strip().lower()
    if text.count("@") != 1 or len(text) > MAX_EMAIL * 4:
        return None
    local, domain = text.split("@")
    ascii_domain = _valid_domain(domain) if _valid_local(local) else None
    if ascii_domain is None:
        return None
    address = f"{local}@{ascii_domain}"
    return address if MIN_EMAIL <= len(address) <= MAX_EMAIL else None


def repair_domain(domain: str) -> str:
    """R1: cut glued garbage off the last label (``site.comPhone`` gives ``site.com``)."""
    head, dot, last = domain.rpartition(".")
    if not dot or not head:
        return domain
    if _GLUED_WORD.fullmatch(last) and all(split_host(head.lower())):
        return head  # "acme.com.Phone": a capitalised word after a complete domain
    if is_public_suffix(last.lower()):
        return domain
    for index in range(1, len(last)):
        if last[index - 1].islower() and last[index].isupper():
            return f"{head}.{last[:index]}"
    lowered = last.lower()
    longest = min(len(lowered) - 1, _MAX_SUFFIX_LABEL)
    for size in range(longest, _MIN_SUFFIX_PREFIX - 1, -1):
        prefix = lowered[:size]
        if prefix.isalpha() and is_public_suffix(prefix):
            return f"{head}.{last[:size]}"
    return domain


def repair_local(local: str) -> str:
    """R2: drop a fused run of 6+ digits before a letter (``01712345678info`` gives ``info``)."""
    repaired = _NUMERIC_PREFIX.sub("", local, count=1)
    return repaired if len(repaired) >= _MIN_AFTER_PREFIX else local


def repair_email(raw: str) -> str:
    """Apply R2 and R1 to a text hit (case preserved; R1 reads case boundaries)."""
    local, _, domain = raw.partition("@")
    return f"{repair_local(local)}@{repair_domain(domain)}"


def is_asset_name(raw: str) -> bool:
    """F1 on a raw hit: it ends with a file extension (checked before R1 can trim it)."""
    return raw.lower().endswith(_ASSET_EXTENSIONS)


def _is_hex_id(local: str) -> bool:
    bare = _HEX_SEPARATORS.sub("", local)
    return bool(_HEX_RUN.search(bare) or _ALL_HEX.fullmatch(bare) or _UUID.fullmatch(local))


def _bad_shape(local: str, domain: str) -> bool:
    return len(local) == 1 or (local.isdigit() and domain != _DIGIT_ONLY_DOMAIN)


def junk_reason(email: str, *, own_domain: str | None = None) -> str | None:
    """Return the id of the first junk filter (F1-F6) that drops ``email``, else ``None``.

    ``email`` must be validated. A blocked-domain entry equal to ``own_domain`` (the crawled
    site's registrable domain) is ignored.
    """
    local, _, domain = email.partition("@")
    blocked = suffix_match(domain, BLOCKED_EMAIL_DOMAINS)
    checks = (
        ("f1_asset", is_asset_name(email)),
        ("f2_retina", _RETINA.match(domain) is not None),
        ("f3_hex_id", _is_hex_id(local)),
        ("f4_placeholder", local in PLACEHOLDER_LOCALS),
        ("f5_blocked_domain", blocked is not None and blocked != own_domain),
        ("f6_shape", _bad_shape(local, domain)),
    )
    return next((name for name, dropped in checks if dropped), None)


def _role_token(local: str) -> tuple[str, str]:
    first = _LOCAL_SEPARATORS.split(local, maxsplit=1)[0].rstrip("0123456789")
    return first, _LOCAL_SEPARATORS.sub("", local)


def is_role(email: str) -> bool:
    """Return whether the local part is a role word (``info``, ``sales.dhaka``, ``info2``)."""
    first, whole = _role_token(email.partition("@")[0])
    return first in ROLE_LOCALS or whole in ROLE_LOCALS


def is_compliance(email: str) -> bool:
    """Return whether the address is a compliance inbox (``privacy@``, ``webmaster@`` ...)."""
    first, whole = _role_token(email.partition("@")[0])
    return first in COMPLIANCE_LOCALS or whole in COMPLIANCE_LOCALS


def is_free_mail_domain(domain: str) -> bool:
    """Return whether ``domain`` is a free-mail provider."""
    if domain in FREE_MAIL_DOMAINS:
        return True
    registrable = registrable_domain(domain)
    return registrable is not None and registrable.split(".", 1)[0] in _FREE_MAIL_LABELS


def is_disposable_domain(domain: str) -> bool:
    """Return whether ``domain`` is (a subdomain of) a disposable-mail provider."""
    return suffix_match(domain, DISPOSABLE_DOMAINS) is not None


def email_flags(email: str, *, own_domains: frozenset[str]) -> frozenset[ContactFlag]:
    """Return the classification flags ``ROLE``, ``FREE_MAIL``, ``DISPOSABLE``, ``OWN_DOMAIN``."""
    domain = email.partition("@")[2]
    flags: set[ContactFlag] = set()
    if is_role(email):
        flags.add(ContactFlag.ROLE)
    if is_free_mail_domain(domain):
        flags.add(ContactFlag.FREE_MAIL)
    if is_disposable_domain(domain):
        flags.add(ContactFlag.DISPOSABLE)
    if registrable_domain(domain) in own_domains:
        flags.add(ContactFlag.OWN_DOMAIN)
    return frozenset(flags)
