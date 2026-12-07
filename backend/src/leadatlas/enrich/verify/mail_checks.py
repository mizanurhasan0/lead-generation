"""Folding mail-domain checks into a profile (04-enrich.md section 11.3)."""

from collections.abc import Mapping

from leadatlas.domain import Contact, ContactFlag, ContactKind, MailCheck, WebsiteProfile

_MX_FLAGS = frozenset({ContactFlag.MX_OK, ContactFlag.MX_FAIL})


def _domain(contact: Contact) -> str:
    return contact.value.rpartition("@")[2].lower()


def _flagged(contact: Contact, checks: Mapping[str, MailCheck]) -> Contact:
    check = checks.get(_domain(contact))
    if check is None:
        return contact
    outcome = check[0]
    flags = set(contact.flags - _MX_FLAGS)
    if outcome.succeeded and outcome.exists is True:
        flags.add(ContactFlag.MX_OK)
    if outcome.succeeded and (outcome.exists is False or outcome.valid is False):
        flags.add(ContactFlag.MX_FAIL)
    return contact.model_copy(update={"flags": frozenset(flags)})


def _official(contact: Contact, *, first: bool, threshold: float) -> Contact:
    official = (
        first
        and ContactFlag.MX_FAIL not in contact.flags
        and ContactFlag.DISPOSABLE not in contact.flags
        and contact.confidence >= threshold
    )
    if official == contact.is_official:
        return contact
    return contact.model_copy(update={"is_official": official})


def apply_mail_checks(
    profile: WebsiteProfile, checks: Mapping[str, MailCheck], *, threshold: float
) -> WebsiteProfile:
    """Return ``profile`` with ``MX_OK``/``MX_FAIL`` flags, email order, ``is_official`` and
    ``email_host`` derived from ``checks`` (keyed by lower-case mail domain).

    A check that did not succeed adds no flag. Addresses with ``MX_FAIL`` are kept and moved
    behind the others; confidences never change. Pure and idempotent.
    """
    emails = [_flagged(c, checks) for c in profile.contacts if c.kind is ContactKind.EMAIL]
    others = [c for c in profile.contacts if c.kind is not ContactKind.EMAIL]
    good = [c for c in emails if ContactFlag.MX_FAIL not in c.flags]
    failed = [c for c in emails if ContactFlag.MX_FAIL in c.flags]
    ordered = [
        _official(c, first=index == 0, threshold=threshold) for index, c in enumerate(good + failed)
    ]
    host = None
    if ordered:
        check = checks.get(_domain(ordered[0]))
        if check is not None and check[0].succeeded:
            host = check[1]
    return profile.model_copy(update={"contacts": (*ordered, *others), "email_host": host})


class DefaultMailCheckApplier:
    """The ``MailCheckApplier`` port: ``apply_mail_checks`` with a fixed threshold."""

    def __init__(self, threshold: float) -> None:
        self._threshold = threshold

    def apply(self, profile: WebsiteProfile, checks: Mapping[str, MailCheck]) -> WebsiteProfile:
        """Fold ``checks`` into ``profile`` (see ``apply_mail_checks``)."""
        return apply_mail_checks(profile, checks, threshold=self._threshold)
