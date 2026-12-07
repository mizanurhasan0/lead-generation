"""Public-suffix helpers over the snapshot bundled with ``tldextract`` (04-enrich.md section 0).

The registrable domain itself is the one of ``enrich.fetch.urls`` (W1-12): this module re-exports
it and adds the suffix queries the email and social rules need. The extractor here is configured
exactly like the one there (bundled snapshot only, no network, no disk cache, private suffixes
on), so ``split_host`` and ``registrable_domain`` always agree.
"""

import tldextract

from leadatlas.enrich.fetch.urls import registrable_domain

__all__ = [
    "is_public_suffix",
    "registrable_domain",
    "site_label",
    "split_host",
    "suffix_region",
]

_EXTRACT = tldextract.TLDExtract(
    suffix_list_urls=(),
    cache_dir=None,
    fallback_to_snapshot=True,
    include_psl_private_domains=True,
)
_MAX_HOST = 253


def split_host(host: str) -> tuple[str, str]:
    """Return ``(registrable label, public suffix)`` of a lower-case host; parts may be empty."""
    if not host or len(host) > _MAX_HOST:
        return "", ""
    result = _EXTRACT.extract_str(host)
    return result.domain, result.suffix


def site_label(url_or_host: str) -> str | None:
    """Return the leftmost label of the registrable domain (``rahimmotors`` for ``.com.bd``)."""
    domain = registrable_domain(url_or_host)
    return domain.split(".", 1)[0] if domain else None


def is_public_suffix(label: str) -> bool:
    """Return whether ``label`` (one or more labels) is exactly a public suffix."""
    if not label:
        return False
    _, suffix = split_host(f"x.{label.lower()}")
    return suffix == label.lower()


def suffix_region(domain: str) -> str | None:
    """Return the upper-cased last label of the public suffix of ``domain``, if any."""
    _, suffix = split_host(domain.lower())
    if not suffix:
        return None
    return suffix.rsplit(".", 1)[-1].upper()
