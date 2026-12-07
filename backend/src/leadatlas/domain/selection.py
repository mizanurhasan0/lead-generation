"""Pure contact selection shared by export, scoring and API reads (01-contracts.md 3.3, 07-CR2)."""

from leadatlas.domain.enums import ContactKind, SocialPlatform
from leadatlas.domain.models import Contact, WebsiteProfile


def ranked_contacts(
    site: WebsiteProfile | None, kind: ContactKind, platform: SocialPlatform | None = None
) -> tuple[Contact, ...]:
    """Return the site's contacts of ``kind`` (and ``platform``, when given), best first.

    Empty when there is no site or the wrong-website guard fired. Order: official contacts
    first, then confidence descending, then value ascending, so the result is deterministic.
    """
    if site is None or site.mismatch:
        return ()
    matching = [
        c for c in site.contacts if c.kind is kind and (platform is None or c.platform is platform)
    ]
    return tuple(sorted(matching, key=lambda c: (not c.is_official, -c.confidence, c.value)))


def best_contact(
    site: WebsiteProfile | None, kind: ContactKind, platform: SocialPlatform | None = None
) -> Contact | None:
    """Return the first of ``ranked_contacts``, or ``None`` when there is none."""
    ranked = ranked_contacts(site, kind, platform)
    return ranked[0] if ranked else None
