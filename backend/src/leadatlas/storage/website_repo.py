"""``PgWebsiteRepo``: crawl results per registrable domain with contacts (05-storage.md 5).

``save`` creates or row-locks the domain with ``INSERT … ON CONFLICT DO UPDATE``, so two saves
of one domain are serialised; the pure rules of ``website_rules`` decide what changes.
"""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain.ids import WebsiteId
from leadatlas.domain.models import WebsiteProfile
from leadatlas.domain.ports import Clock
from leadatlas.storage.db import Database
from leadatlas.storage.mappers.website import (
    STATE_COLUMNS,
    contact_to_values,
    row_to_state,
    row_to_stored_contact,
    state_to_profile,
    state_to_values,
)
from leadatlas.storage.tables import ContactRow, Website
from leadatlas.storage.website_rules import (
    StoredContact,
    apply_save,
    initial_state,
    is_fresh,
)

_MUTABLE = tuple(c for c in STATE_COLUMNS if c not in {"id", "domain", "created_at"})
_CONTACT_UPDATE = (
    "platform",
    "sources",
    "confidence",
    "is_official",
    "flags",
    "first_seen_at",
    "last_seen_at",
    "retired_at",
)


async def load_stored_contacts(
    conn: AsyncConnection, website_id: uuid.UUID, *, current_only: bool
) -> list[StoredContact]:
    """Contacts of one website (all rows, or only current ones)."""
    stmt = select(ContactRow.__table__).where(ContactRow.website_id == website_id)
    if current_only:
        stmt = stmt.where(ContactRow.retired_at.is_(None))
    return [row_to_stored_contact(r) for r in (await conn.execute(stmt)).mappings()]


async def write_contacts(
    conn: AsyncConnection, website_id: uuid.UUID, contacts: Sequence[StoredContact]
) -> None:
    """Upsert ``contacts`` on ``(website_id, kind, value)`` with their full new values."""
    if not contacts:
        return
    stmt = pg_insert(ContactRow).values([contact_to_values(c, website_id) for c in contacts])
    stmt = stmt.on_conflict_do_update(
        constraint="uq_contact_website_kind_value",
        set_={name: stmt.excluded[name] for name in _CONTACT_UPDATE},
    )
    await conn.execute(stmt)


def recount_statement(website_ids: Sequence[uuid.UUID]) -> Any:
    """Recompute the four counters of ``website_ids`` from their current contacts."""
    current = (ContactRow.website_id == Website.id) & ContactRow.retired_at.is_(None)

    def count(*conds: Any) -> Any:
        return select(func.count()).select_from(ContactRow).where(current, *conds).scalar_subquery()

    email = ContactRow.kind == "email"
    return (
        update(Website)
        .where(Website.id.in_(list(website_ids)))
        .values(
            email_count=count(email),
            verified_email_count=count(email, ContactRow.flags.contains(["mx_ok"])),
            phone_count=count(ContactRow.kind == "phone"),
            social_count=count(ContactRow.kind == "social"),
        )
    )


class PgWebsiteRepo:
    """``WebsiteRepo`` on PostgreSQL."""

    def __init__(self, db: Database, clock: Clock, *, failure_ttl_s: int) -> None:
        self._db = db
        self._clock = clock
        self._failure_ttl_s = failure_ttl_s

    async def get_fresh(self, domain: str, max_age_s: int) -> WebsiteProfile | None:
        """The stored profile when its latest attempt is fresh (05 5.2, D:X10)."""
        if max_age_s <= 0:
            return None
        now = self._clock.now()

        async def read(conn: AsyncConnection) -> WebsiteProfile | None:
            stmt = select(Website.__table__).where(Website.domain == domain.lower())
            row = (await conn.execute(stmt)).mappings().first()
            if row is None:
                return None
            state = row_to_state(row)
            if not is_fresh(state, max_age_s, self._failure_ttl_s, now):
                return None
            contacts = await load_stored_contacts(conn, row["id"], current_only=True)
            return state_to_profile(state, contacts)

        return await self._db.run(read)

    async def save(self, profile: WebsiteProfile) -> WebsiteId:
        """Store one crawl result (05 5.1); a late, older result changes nothing."""

        async def tx(conn: AsyncConnection) -> WebsiteId:
            now = self._clock.now()
            stmt = pg_insert(Website).values(**state_to_values(initial_state(profile, now)))
            upsert = stmt.on_conflict_do_update(
                index_elements=["domain"], set_={"domain": stmt.excluded.domain}
            ).returning(*Website.__table__.c, literal_column("(xmax = 0)").label("inserted"))
            row = (await conn.execute(upsert)).mappings().one()
            state = row_to_state(row)
            website_id = row["id"]
            stored = await load_stored_contacts(conn, website_id, current_only=False)
            outcome = apply_save(
                state, {c.key: c for c in stored}, profile, now, inserted=bool(row["inserted"])
            )
            if outcome is None:
                return WebsiteId(website_id)
            await write_contacts(conn, website_id, outcome.contacts)
            values = state_to_values(outcome.state)
            changes = {name: values[name] for name in _MUTABLE}
            await conn.execute(update(Website).where(Website.id == website_id).values(**changes))
            return WebsiteId(website_id)

        return await self._db.run(tx, retry_unique=True)
