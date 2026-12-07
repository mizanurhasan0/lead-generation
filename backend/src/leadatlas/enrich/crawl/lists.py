"""Starter lists in ``crawl/data/`` loaded once at import, and the region helpers built on them."""

from dataclasses import dataclass
from importlib.resources import files

from leadatlas.domain import PageKind
from leadatlas.enrich.fetch.urls import public_suffix, registrable_domain

_DATA = files("leadatlas.enrich.crawl") / "data"


def _lines(name: str) -> list[str]:
    text = (_DATA / name).read_text(encoding="utf-8")
    return [s for line in text.splitlines() if (s := line.split("#", 1)[0].strip())]


@dataclass(frozen=True, slots=True)
class Keyword:
    """One link keyword: its tokens, bucket and page kind."""

    tokens: tuple[str, ...]
    bucket: int
    kind: PageKind


def _keywords() -> tuple[Keyword, ...]:
    result: list[Keyword] = []
    for line in _lines("link_keywords.txt"):
        bucket, kind, *words = line.split()
        result.extend(
            Keyword(tuple(w.lower().split("-")), int(bucket), PageKind(kind)) for w in words
        )
    return tuple(result)


KEYWORDS = _keywords()
DIRECTORY_HOSTS = frozenset(_lines("directory_hosts.txt"))
SOCIAL_HOSTS = frozenset(_lines("social_hosts.txt"))
REGIONS = frozenset(code for line in _lines("regions.txt") for code in line.split())
# ccTLDs used generically rather than for their country (04 section 6.2).
GENERIC_CCTLDS = frozenset(
    {"io", "co", "ai", "me", "tv", "cc", "fm", "ly", "to", "gg", "sh", "ws", "nu"}
)


def suffix_match(domain: str, entries: frozenset[str]) -> bool:
    """Return whether ``domain`` equals an entry or ends with ``.`` + an entry."""
    labels = domain.split(".")
    return any(".".join(labels[i:]) in entries for i in range(len(labels)))


def is_social_host(url_or_host: str) -> bool:
    """Return whether the host belongs to a social platform of 04 section 6.3."""
    domain = registrable_domain(url_or_host)
    return domain is not None and suffix_match(domain, SOCIAL_HOSTS)


def cctld_region(url_or_host: str) -> str | None:
    """Return the region of the site's ccTLD (``uk`` gives ``GB``), or ``None``."""
    suffix = public_suffix(url_or_host)
    if suffix is None:
        return None
    label = suffix.rsplit(".", 1)[-1]
    if label in GENERIC_CCTLDS:
        return None
    region = "GB" if label == "uk" else label.upper()
    return region if region in REGIONS else None


def phone_regions(country_code: str | None, site_url: str) -> tuple[str, ...]:
    """Return the listing country, then the ccTLD region, without duplicates or ``None``."""
    regions: list[str] = []
    for region in (country_code, cctld_region(site_url)):
        if region is not None and region not in regions:
            regions.append(region)
    return tuple(regions)
