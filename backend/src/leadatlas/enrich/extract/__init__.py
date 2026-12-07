"""Pure, deterministic extractors for emails, phones and social profiles (04-enrich.md 6)."""

from leadatlas.enrich.extract.dom import parse_page
from leadatlas.enrich.extract.email_filters import email_flags, junk_reason, validate_email
from leadatlas.enrich.extract.emails import emails_from_parsed, extract_emails
from leadatlas.enrich.extract.page import ParsedPage
from leadatlas.enrich.extract.phones import extract_phones, phone_regions, phones_from_parsed
from leadatlas.enrich.extract.social_rules import SocialMatch, parse_social_url
from leadatlas.enrich.extract.social_url import platform_for_host
from leadatlas.enrich.extract.socials import extract_socials, socials_from_parsed
from leadatlas.enrich.extract.types import (
    EmailCandidate,
    EmailSource,
    Evidence,
    PhoneCandidate,
    PhoneSource,
    SocialCandidate,
    SocialSource,
)

__all__ = [
    "EmailCandidate",
    "EmailSource",
    "Evidence",
    "ParsedPage",
    "PhoneCandidate",
    "PhoneSource",
    "SocialCandidate",
    "SocialMatch",
    "SocialSource",
    "email_flags",
    "emails_from_parsed",
    "extract_emails",
    "extract_phones",
    "extract_socials",
    "junk_reason",
    "parse_page",
    "parse_social_url",
    "phone_regions",
    "phones_from_parsed",
    "platform_for_host",
    "socials_from_parsed",
    "validate_email",
]
