"""Static starter lists from ``data/*.txt``, loaded once at import (04-enrich.md section 0)."""

from importlib.resources import files


def _load(name: str) -> frozenset[str]:
    text = files("leadatlas.enrich.extract").joinpath("data", name).read_text(encoding="utf-8")
    entries = (line.split("#", 1)[0].strip().lower() for line in text.splitlines())
    return frozenset(entry for entry in entries if entry)


ROLE_LOCALS = _load("role_locals.txt")
COMPLIANCE_LOCALS = _load("compliance_locals.txt")
FREE_MAIL_DOMAINS = _load("free_mail.txt")
DISPOSABLE_DOMAINS = _load("disposable_domains.txt")
BLOCKED_EMAIL_DOMAINS = _load("blocked_email_domains.txt")
PLACEHOLDER_LOCALS = _load("placeholder_locals.txt")
VENDOR_HANDLES = _load("vendor_handles.txt")


def suffix_match(domain: str, entries: frozenset[str]) -> str | None:
    """Return the entry that ``domain`` equals or ends with on a label boundary, else ``None``."""
    labels = domain.split(".")
    for start in range(len(labels)):
        candidate = ".".join(labels[start:])
        if candidate in entries:
            return candidate
    return None
