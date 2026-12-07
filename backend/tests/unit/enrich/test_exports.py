"""The public API of ``leadatlas.enrich`` is exactly the one 04-enrich.md section 12 promises.

The names come from the spec sentence "Exports of ``leadatlas.enrich``"; the composition root
and the tests of other modules import them from the package, never from its sub-packages.
"""

import importlib.util

import pytest

import leadatlas.enrich
from leadatlas.enrich.verify import mail_checks

SPEC_EXPORTS = (
    "HttpSafeFetcher",
    "PlaywrightPageRenderer",
    "DefaultSiteCrawler",
    "DnsDomainVerifier",
    "LibPhoneNormalizer",
    "DefaultMailCheckApplier",
    "DefaultWebsiteClassifier",
    "extract_emails",
    "extract_phones",
    "extract_socials",
    "detect_tech",
    "apply_mail_checks",
    "registrable_domain",
)
"""Thirteen names, in the order of the spec sentence."""


def test_the_spec_lists_thirteen_names() -> None:
    assert len(SPEC_EXPORTS) == len(set(SPEC_EXPORTS)) == 13


@pytest.mark.parametrize("name", SPEC_EXPORTS)
def test_every_spec_name_is_importable_from_the_package(name: str) -> None:
    assert name in leadatlas.enrich.__all__
    assert getattr(leadatlas.enrich, name, None) is not None


@pytest.mark.parametrize(
    ("name", "module"),
    [
        ("DnsDomainVerifier", "leadatlas.enrich.verify.mx"),
        ("LibPhoneNormalizer", "leadatlas.enrich.verify.phone"),
        ("extract_emails", "leadatlas.enrich.extract.emails"),
        ("extract_phones", "leadatlas.enrich.extract.phones"),
        ("extract_socials", "leadatlas.enrich.extract.socials"),
        ("detect_tech", "leadatlas.enrich.tech.detect"),
    ],
)
def test_late_exports_come_from_the_module_that_defines_them(name: str, module: str) -> None:
    """No renaming and no copy: the package hands out the defining module's object."""
    assert getattr(leadatlas.enrich, name) is getattr(importlib.import_module(module), name)


def test_mail_checks_have_one_implementation() -> None:
    """W1-14: ``verify/mail_checks.py`` is the one the package exports (04-CR-2)."""
    assert leadatlas.enrich.DefaultMailCheckApplier is mail_checks.DefaultMailCheckApplier
    assert leadatlas.enrich.apply_mail_checks is mail_checks.apply_mail_checks
    assert importlib.util.find_spec("leadatlas.enrich.crawl.mailcheck") is None
