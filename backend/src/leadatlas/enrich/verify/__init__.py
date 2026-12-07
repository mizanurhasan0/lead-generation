"""Phone normalization, mail-domain verification and mail-check folding (04 §8, §9, §11.3)."""

from leadatlas.enrich.verify.mail_checks import DefaultMailCheckApplier, apply_mail_checks
from leadatlas.enrich.verify.mx import DnsDomainVerifier
from leadatlas.enrich.verify.mx_lookup import (
    DnsAddressResolver,
    DnspythonResolver,
    MxResolver,
    configured_dns_server,
    email_host,
)
from leadatlas.enrich.verify.phone import LibPhoneNormalizer

__all__ = [
    "DefaultMailCheckApplier",
    "DnsAddressResolver",
    "DnsDomainVerifier",
    "DnspythonResolver",
    "LibPhoneNormalizer",
    "MxResolver",
    "apply_mail_checks",
    "configured_dns_server",
    "email_host",
]
