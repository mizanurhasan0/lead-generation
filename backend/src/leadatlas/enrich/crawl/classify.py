"""Listing website classification (04-enrich.md section 11.4). Pure."""

from leadatlas.domain import WebsiteKind
from leadatlas.enrich.crawl.lists import DIRECTORY_HOSTS, is_social_host, suffix_match
from leadatlas.enrich.fetch.urls import UrlRejected, normalise_url, registrable_domain

DEFAULT_PORTS = frozenset({80, 443, 8080, 8443})


class DefaultWebsiteClassifier:
    """Implements ``domain.ports.WebsiteClassifier``."""

    def __init__(self, allowed_ports: frozenset[int] = DEFAULT_PORTS) -> None:
        self._ports = allowed_ports

    def classify(self, url: str | None) -> WebsiteKind:
        """Return ``NONE``, ``INVALID``, ``SOCIAL_ONLY``, ``DIRECTORY`` or ``SITE``."""
        if url is None or not url.strip():
            return WebsiteKind.NONE
        target = normalise_url(url, self._ports)
        if isinstance(target, UrlRejected):
            return WebsiteKind.INVALID
        domain = registrable_domain(target.host)
        if domain is None:
            return WebsiteKind.INVALID
        if is_social_host(target.host):
            return WebsiteKind.SOCIAL_ONLY
        if suffix_match(domain, DIRECTORY_HOSTS):
            return WebsiteKind.DIRECTORY
        return WebsiteKind.SITE

    def registrable_domain(self, url_or_host: str) -> str | None:
        """Return the registrable domain, computed like ``WebsiteProfile.domain``."""
        return registrable_domain(url_or_host)
