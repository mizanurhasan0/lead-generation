"""``StatsTap``: summary counters computed in the same pass as the export (07 §14.3).

Phone, email and verified-email counts use the export's own column getters, so the numbers
always equal the non-empty cells of those columns in the written file.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Final

from leadatlas.domain import ContactKind, LeadView, WebsiteKind
from leadatlas.domain.selection import ranked_contacts
from leadatlas.export import COLUMNS, WEBSITE_OK_STATUSES, ColumnDef, build_row

_COUNTED_KEYS: Final = ("phone", "email", "email_verified")
_COUNTED: Final[tuple[ColumnDef, ...]] = tuple(
    next(c for c in COLUMNS if c.key == key) for key in _COUNTED_KEYS
)


@dataclass(slots=True)
class LeadStats:
    """Counts over every streamed lead; ``leads`` is the denominator of every rate."""

    leads: int = 0
    phones: int = 0
    emails: int = 0
    verified_emails: int = 0
    socials: int = 0
    websites: int = 0
    in_area: int = 0

    def add(self, lead: LeadView) -> None:
        """Count one lead."""
        phone, email, verified = build_row(lead, _COUNTED)
        self.leads += 1
        self.phones += phone is not None
        self.emails += email is not None
        self.verified_emails += verified is True
        self.socials += lead.website_kind is WebsiteKind.SOCIAL_ONLY or bool(
            ranked_contacts(lead.website, ContactKind.SOCIAL)
        )
        self.websites += (
            lead.website is not None and lead.website.fetch_status in WEBSITE_OK_STATUSES
        )
        self.in_area += lead.in_area is True


class StatsTap:
    """Wraps a lead stream and counts every lead that flows through it."""

    def __init__(self, leads: AsyncIterator[LeadView]) -> None:
        self._leads = leads
        self.stats = LeadStats()

    async def stream(self) -> AsyncIterator[LeadView]:
        """The wrapped stream, counted."""
        async for lead in self._leads:
            self.stats.add(lead)
            yield lead

    async def drain(self) -> None:
        """Consume the stream for counting only (``--no-export``)."""
        async for _ in self.stream():
            pass


def percent(part: int, whole: int) -> int | None:
    """Integer percentage rounded half up; ``None`` when ``whole`` is 0."""
    if whole == 0:
        return None
    return (200 * part + whole) // (2 * whole)
