"""Per-render host table: one lookup and one public-address verdict per host (04 1.2, 3)."""

from leadatlas.enrich.fetch.netguard import (
    HostResolver,
    Resolved,
    ResolveFailed,
    resolve_and_validate,
)


class HostTable:
    """Caches ``resolve_and_validate`` per host for one render; shared by the request guard and
    the egress proxy, so Chrome's connections use exactly the addresses we validated."""

    def __init__(self, resolver: HostResolver) -> None:
        self._resolver = resolver
        self._hosts: dict[str, Resolved | ResolveFailed] = {}

    def trust(self, host: str, resolved: Resolved) -> None:
        """Record the pre-flight result for the page's own host."""
        self._hosts[host] = resolved

    async def lookup(self, host: str, *, is_ip: bool) -> Resolved | ResolveFailed:
        """Return the cached verdict for ``host``, resolving it the first time."""
        known = self._hosts.get(host)
        if known is None:
            known = await resolve_and_validate(self._resolver, host, is_ip=is_ip, redirect=True)
            self._hosts[host] = known
        return known
