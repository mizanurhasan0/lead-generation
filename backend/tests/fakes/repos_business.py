"""``InMemoryBusinessRepo``: the SQL repository's identity, merge and paging rules in memory."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime
from typing import Any

from leadatlas.domain import (
    BusinessId,
    Clock,
    InvalidInput,
    LeadFilter,
    LeadView,
    NotFound,
    Page,
    PageRequest,
    PhoneNumber,
    Place,
    UpsertResult,
    WebsiteKind,
)
from leadatlas.storage import cursor
from leadatlas.storage.identity import record_id_keys, resolve
from leadatlas.storage.lead_read import capped_total
from leadatlas.storage.mappers.business import business_id_of, place_to_record
from leadatlas.storage.merge import changed_fields, created_fields, fold_rows, merge_business
from leadatlas.storage.records import BusinessRecord
from tests.fakes.repos_leads import LeadRow, joined_rows, matches, sort_key, to_lead
from tests.fakes.repos_store import FAKE_CURSOR_KEY, MemoryStore

DEFAULT_COUNT_CAP = 10_000


def _is_candidate(row: BusinessRecord, incoming: BusinessRecord) -> bool:
    keys = set(record_id_keys(incoming))
    return (
        any(
            getattr(incoming, k) is not None and getattr(row, k) == getattr(incoming, k)
            for k in ("place_id", "cid", "data_id")
        )
        or (incoming.fingerprint is not None and row.fingerprint == incoming.fingerprint)
        or bool(keys & set(row.prior_ids))
    )


def _beyond(key: tuple[Any, uuid.UUID], after: tuple[Any, uuid.UUID], scope: Any) -> bool:
    """Whether ``key`` comes strictly after the cursor position in the scope's direction."""
    return bool(key < after) if scope.descending else bool(key > after)


class InMemoryBusinessRepo:
    """``BusinessRepo`` over a ``MemoryStore``."""

    def __init__(
        self,
        clock: Clock,
        store: MemoryStore | None = None,
        *,
        signing_key: bytes = FAKE_CURSOR_KEY,
        count_cap: int = DEFAULT_COUNT_CAP,
    ) -> None:
        self._clock = clock
        self.store = store or MemoryStore()
        self._key = signing_key
        self._cap = count_cap

    async def upsert(
        self,
        place: Place,
        phone: PhoneNumber | None,
        website_kind: WebsiteKind,
        *,
        website_domain: str | None = None,
    ) -> UpsertResult:
        """Insert or merge ``place`` exactly as ``PgBusinessRepo.upsert``."""
        incoming = place_to_record(place, phone, website_kind, website_domain)
        if not record_id_keys(incoming) and incoming.fingerprint is None:
            msg = "a place needs a Google id or an address/location for its fingerprint"
            raise InvalidInput(msg)
        rows = [r for r in self.store.businesses.values() if _is_candidate(r, incoming)]
        resolution = resolve(incoming, rows)
        now = self._clock.now()
        if resolution.target is None:
            rec = replace(incoming, id=self.store.new_id(), updated_at=now)
            self.store.businesses[business_id_of(rec)] = rec
            return UpsertResult(
                business_id=BusinessId(business_id_of(rec)),
                created=True,
                changed_fields=created_fields(rec),
            )
        target = resolution.target
        base = target
        if resolution.merge_away:
            base = fold_rows(target, resolution.merge_away)
            self._merge_rows(business_id_of(target), resolution.merge_away, now)
        merged, changed = merge_business(base, incoming, now)
        if resolution.merge_away:
            changed = changed_fields(target, merged) | {"ids"}
            merged = replace(merged, updated_at=now)
        self.store.businesses[business_id_of(target)] = merged
        return UpsertResult(
            business_id=BusinessId(business_id_of(target)), created=False, changed_fields=changed
        )

    def _merge_rows(
        self, survivor: uuid.UUID, others: tuple[BusinessRecord, ...], now: datetime
    ) -> None:
        del now
        store = self.store
        gone = {business_id_of(r) for r in others}
        for (job_id, bid), result in list(store.results.items()):
            if bid in gone:
                store.results.setdefault((job_id, survivor), result)
                del store.results[(job_id, bid)]
        for old, new in list(store.merges.items()):
            if new in gone:
                store.merges[old] = survivor
        for bid in gone:
            store.merges[bid] = survivor
            del store.businesses[bid]
        for key in [k for k in store.scores if k[0] in gone]:
            del store.scores[key]

    async def get(self, business_id: BusinessId) -> LeadView | None:
        """The lead with profile ``default``; merged ids resolve to their survivor."""
        target = BusinessId(self.store.resolve(business_id))
        page = await self.search(LeadFilter(business_ids=frozenset({target})), PageRequest(limit=1))
        return page.items[0] if page.items else None

    def _ordered(self, flt: LeadFilter) -> list[LeadRow]:
        descending = cursor.lead_scope(flt).descending
        rows = [r for r in joined_rows(flt, self.store) if matches(flt, r)]
        return sorted(rows, key=lambda r: (sort_key(flt.sort, r), r.id), reverse=descending)

    async def search(self, flt: LeadFilter, page: PageRequest) -> Page[LeadView]:
        """One keyset page, with the same cursor format and checks as the SQL repository."""
        scope = cursor.lead_scope(flt)
        rows = self._ordered(flt)
        if page.cursor is not None:
            kind = cursor.SORT_KEY_KIND[flt.sort]
            pos = cursor.decode(self._key, page.cursor, scope, kind)
            after: tuple[Any, uuid.UUID] = (pos.key, pos.id)
            rows = [r for r in rows if _beyond((sort_key(flt.sort, r), r.id), after, scope)]
        chunk = rows[: page.limit]
        next_cursor = None
        if len(rows) > page.limit:
            last = chunk[-1]
            pos = cursor.Position(sort_key(flt.sort, last), last.id)
            next_cursor = cursor.encode(self._key, scope, pos)
        total, lower = None, False
        if page.with_total and page.cursor is None:
            total, lower = capped_total(len(self._ordered(flt)), self._cap)
        return Page[LeadView](
            items=tuple(to_lead(r, self.store) for r in chunk),
            next_cursor=next_cursor,
            total=total,
            total_is_lower_bound=lower,
        )

    async def stream(self, flt: LeadFilter) -> AsyncIterator[LeadView]:
        """Every matching lead in sort order (a snapshot taken at the first iteration)."""
        for row in self._ordered(flt):
            yield to_lead(row, self.store)

    async def mark_detail_checked(self, business_id: BusinessId, at: datetime) -> None:
        """Record a clean detail lookup; the stored time never moves backwards."""
        bid = self.store.resolve(business_id)
        rec = self.store.businesses.get(bid)
        if rec is None:
            msg = f"no business {business_id}"
            raise NotFound(msg)
        current = rec.detail_checked_at
        self.store.businesses[bid] = replace(
            rec, detail_checked_at=at if current is None else max(current, at)
        )
