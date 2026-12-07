"""Website enrichment settings (01-contracts.md section 7.4, 04-enrich.md section 17)."""

from typing import Annotated

from pydantic import BaseModel, Field, PositiveFloat, PositiveInt, field_validator

from leadatlas import __version__
from leadatlas.domain.settings.hosts import DNS_PORT, parse_host_port

Port = Annotated[int, Field(ge=1, le=65_535)]


class EnrichSettings(BaseModel):
    """Tunables of the ``enrich`` module."""

    site_user_agent: str = Field(
        default=f"Mozilla/5.0 (compatible; LeadAtlas/{__version__})", min_length=1
    )
    site_fetch_use_proxy: bool = False
    fetch_allowed_ports: frozenset[Port] = frozenset({80, 443, 8080, 8443})
    dns_timeout_s: PositiveFloat = 5.0
    dns_concurrency: PositiveInt = 8
    mx_cache_ttl_s: PositiveInt = 86_400
    mx_failure_cache_ttl_s: PositiveInt = 300
    crawl_site_parallel: PositiveInt = 2
    crawl_max_consecutive_failures: PositiveInt = 3
    crawl_blind_probes: int = Field(default=2, ge=0)
    crawl_respect_robots: bool = True
    render_min_budget_s: PositiveFloat = 5.0
    render_networkidle_s: PositiveFloat = 2.0
    render_settle_s: PositiveFloat = 8.0
    contacts_max_per_kind: PositiveInt = 10
    socials_max_per_platform: PositiveInt = 3
    website_failure_ttl_s: int = Field(
        default=86_400, ge=0, description="freshness of a non-conclusive website profile"
    )
    site_fetch_gateway: str | None = Field(
        default=None,
        description="host:port that every website request is sent to instead of the URL's own "
        "host and port (the Host header and path stay); for the offline tests and for an "
        "operator who routes all website traffic through one egress gateway",
    )
    dns_server: str | None = Field(
        default=None,
        description="host or host:port (port 53 unless given) used for every DNS lookup instead "
        "of the system resolver configuration",
    )

    @field_validator("site_fetch_gateway")
    @classmethod
    def _gateway_address(cls, value: str | None) -> str | None:
        if value is not None:
            parse_host_port(value)  # a port is required
        return value

    @field_validator("dns_server")
    @classmethod
    def _dns_address(cls, value: str | None) -> str | None:
        if value is not None:
            parse_host_port(value, default_port=DNS_PORT)
        return value
