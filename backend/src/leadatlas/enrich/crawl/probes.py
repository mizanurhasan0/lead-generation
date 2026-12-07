"""Blind probes: guessed key paths when the homepage links none (04-enrich.md section 4.5)."""

from leadatlas.enrich.crawl.dedup import dedup_key
from leadatlas.enrich.crawl.links import Link, classify_link

_BY_REGION: tuple[tuple[frozenset[str], tuple[str, ...]], ...] = (
    (frozenset({"DE", "AT", "CH"}), ("/kontakt", "/impressum")),
    (frozenset({"FR", "BE"}), ("/contact", "/mentions-legales")),
    (frozenset({"ES", "MX", "AR", "CO", "CL"}), ("/contacto", "/contact")),
    (frozenset({"IT"}), ("/contatti", "/contact")),
    (frozenset({"PT", "BR"}), ("/contato", "/contact")),
)
_DEFAULT = ("/contact", "/about")
NOT_FOUND_TITLES = (
    "404", "not found", "nicht gefunden", "introuvable", "no encontrada", "non trovata",
    "não encontrada",
)  # fmt: skip


def probe_paths(region: str | None) -> tuple[str, ...]:
    """Return the guessed paths for ``region``, in order."""
    for regions, paths in _BY_REGION:
        if region in regions:
            return paths
    return _DEFAULT


def blind_probes(origin: str, region: str | None, limit: int) -> list[Link]:
    """Return up to ``limit`` probe links under ``origin`` (``scheme://host``)."""
    links: list[Link] = []
    for path in probe_paths(region)[:limit]:
        url = origin + path
        bucket, kind = classify_link(url)
        links.append(Link(url, dedup_key(url), bucket, kind, bucket, 1, probe=True))
    return links


def looks_not_found(title: str | None) -> bool:
    """Return whether a page title says the page does not exist."""
    lower = (title or "").casefold()
    return any(marker in lower for marker in NOT_FOUND_TITLES)
