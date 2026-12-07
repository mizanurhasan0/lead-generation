"""``InMemoryWebsiteRepo``: ``storage.website_rules`` applied to a ``MemoryStore``."""

from dataclasses import replace

from leadatlas.domain import Clock, WebsiteId, WebsiteProfile
from leadatlas.storage.mappers.website import state_to_profile
from leadatlas.storage.website_rules import apply_save, initial_state, is_fresh
from tests.fakes.repos_store import MemoryStore

DEFAULT_FAILURE_TTL_S = 86_400


class InMemoryWebsiteRepo:
    """``WebsiteRepo`` over a ``MemoryStore``; the same save and freshness rules as SQL."""

    def __init__(
        self,
        clock: Clock,
        store: MemoryStore | None = None,
        *,
        failure_ttl_s: int = DEFAULT_FAILURE_TTL_S,
    ) -> None:
        self._clock = clock
        self.store = store or MemoryStore()
        self._failure_ttl_s = failure_ttl_s

    async def get_fresh(self, domain: str, max_age_s: int) -> WebsiteProfile | None:
        """The stored profile when its latest attempt is fresh."""
        state = self.store.websites.get(domain.lower())
        if state is None or not is_fresh(state, max_age_s, self._failure_ttl_s, self._clock.now()):
            return None
        assert state.id is not None
        return state_to_profile(state, self.store.contacts.get(state.id, {}).values())

    async def save(self, profile: WebsiteProfile) -> WebsiteId:
        """Store one crawl result; a late, older result changes nothing."""
        now = self._clock.now()
        state = self.store.websites.get(profile.domain)
        inserted = state is None
        if state is None:
            state = replace(initial_state(profile, now), id=self.store.new_id())
        assert state.id is not None
        contacts = self.store.contacts.setdefault(state.id, {})
        outcome = apply_save(state, contacts, profile, now, inserted=inserted)
        if outcome is None:
            return WebsiteId(state.id)
        self.store.websites[profile.domain] = outcome.state
        contacts.update({c.key: c for c in outcome.contacts})
        return WebsiteId(state.id)
