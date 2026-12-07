"""Mapping between website / contact rows and ``WebsiteProfile`` / ``Contact`` (05 5.2, 13)."""

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import fields
from typing import Any

from leadatlas.domain.models import Contact, TechProfile, WebsiteProfile
from leadatlas.storage.website_rules import StoredContact, WebsiteState, contact_sort_key

STATE_COLUMNS: tuple[str, ...] = tuple(f.name for f in fields(WebsiteState))
CONTACT_COLUMNS: tuple[str, ...] = tuple(f.name for f in fields(StoredContact))


def state_to_values(state: WebsiteState) -> dict[str, Any]:
    """Column values of the ``website`` row (``id`` only when known)."""
    values = {name: getattr(state, name) for name in STATE_COLUMNS}
    if values["id"] is None:
        del values["id"]
    if values["pixels"] is not None:
        values["pixels"] = list(values["pixels"])
    return values


def row_to_state(row: Mapping[Any, Any]) -> WebsiteState:
    """The stored ``website`` row as a state record."""
    values = {name: row[name] for name in STATE_COLUMNS}
    if values["pixels"] is not None:
        values["pixels"] = tuple(values["pixels"])
    return WebsiteState(**values)


def contact_to_values(contact: StoredContact, website_id: uuid.UUID) -> dict[str, Any]:
    """Column values of a ``contact`` row."""
    values = {name: getattr(contact, name) for name in CONTACT_COLUMNS}
    values["sources"] = list(contact.sources)
    values["flags"] = list(contact.flags)
    values["website_id"] = website_id
    return values


def row_to_stored_contact(row: Mapping[Any, Any]) -> StoredContact:
    """The stored ``contact`` row as a record."""
    values = {name: row[name] for name in CONTACT_COLUMNS}
    values["sources"] = tuple(values["sources"])
    values["flags"] = tuple(sorted(values["flags"]))
    return StoredContact(**values)


def stored_to_contact(contact: StoredContact) -> Contact:
    """A stored contact as the domain ``Contact``."""
    return Contact.model_validate(
        {
            "kind": contact.kind,
            "value": contact.value,
            "platform": contact.platform,
            "sources": contact.sources,
            "confidence": contact.confidence,
            "is_official": contact.is_official,
            "flags": frozenset(contact.flags),
        }
    )


def state_to_profile(state: WebsiteState, contacts: Iterable[StoredContact]) -> WebsiteProfile:
    """Latest-attempt status plus the last replacing snapshot and its current contacts.

    While ``mismatch`` is set no contacts are returned; ``tech`` is ``None`` iff ``pixels`` is.
    """
    current = sorted((c for c in contacts if c.retired_at is None), key=contact_sort_key)
    tech = None
    if state.pixels is not None:
        tech = TechProfile.model_validate(
            {
                "cms": state.cms,
                "pixels": frozenset(state.pixels),
                "mobile_friendly": state.mobile_friendly,
                "https": state.https,
            }
        )
    return WebsiteProfile.model_validate(
        {
            "domain": state.domain,
            "start_url": state.start_url,
            "final_url": state.final_url,
            "fetch_status": state.fetch_status,
            "enrich_mode": state.enrich_mode,
            "pages_crawled": state.pages_crawled,
            "title": state.title,
            "description": state.description,
            "contacts": () if state.mismatch else tuple(stored_to_contact(c) for c in current),
            "tech": tech,
            "mismatch": state.mismatch,
            "email_host": state.email_host,
            "error": state.error,
            "crawled_at": state.crawled_at,
        }
    )
