"""Fixtures for CLI tests: a fake runtime with sentinel-laden leads and a runner helper."""

from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from leadatlas.domain import (
    Contact,
    ContactFlag,
    ContactKind,
    FetchStatus,
    PhoneLineType,
    PhoneNumber,
    SocialPlatform,
    WebsiteKind,
)
from leadatlas.domain.settings import Settings
from tests.fakes.factories import make_place, make_website_profile
from tests.unit.cli.fakes import FakeRuntime, ScriptedLead

SENTINEL = "ZQXSENTINEL"
"""A token placed in every scraped text field; it must never reach stdout or stderr."""

type Invoke = Callable[..., Result]


def sentinel_leads() -> list[ScriptedLead]:
    """Three leads: a full one (phone, verified email, social), a social-only one, a bare one."""
    email = Contact(
        kind=ContactKind.EMAIL, value=f"{SENTINEL.lower()}@acme.example", sources=(
            f"https://acme.example/{SENTINEL}",), confidence=0.9, is_official=True,
        flags=frozenset({ContactFlag.MX_OK}),
    )  # fmt: skip
    social = Contact(
        kind=ContactKind.SOCIAL, value=f"https://facebook.com/{SENTINEL}",
        platform=SocialPlatform.FACEBOOK, sources=("https://acme.example/",), confidence=0.8,
        is_official=True,
    )  # fmt: skip
    site = make_website_profile(
        "acme.example", title=f"{SENTINEL} title", description=f"{SENTINEL} description",
        contacts=(email, social), error=None,
    )  # fmt: skip
    phone = PhoneNumber(
        e164="+8801712345678", national="01712-345678", country_code="BD",
        line_type=PhoneLineType.MOBILE, is_valid=True,
    )  # fmt: skip
    full = make_place(
        "ChIJone", name=f"{SENTINEL} Dental", address={"full": f"1 {SENTINEL} Road"},
        website_url="https://acme.example/", phone_raw="+880 1712-345678",
    )  # fmt: skip
    social_only = make_place("ChIJtwo", name=f"{SENTINEL} Cafe", description=SENTINEL)
    bare = make_place("ChIJthree", name=f"{SENTINEL} Shop", status_text=SENTINEL)
    return [
        ScriptedLead(full, phone, WebsiteKind.SITE, site),
        ScriptedLead(social_only, None, WebsiteKind.SOCIAL_ONLY),
        ScriptedLead(bare, None, WebsiteKind.NONE, in_area=False),
    ]


def failing_site() -> dict[str, object]:
    """Overrides for an unreachable site profile."""
    return {"fetch_status": FetchStatus.TIMEOUT, "pages_crawled": 0, "error": SENTINEL}


@pytest.fixture
def fake(tmp_path: Path) -> FakeRuntime:
    settings = Settings(export_dir=tmp_path / "exports", cli_progress_interval_s=1.0)
    return FakeRuntime(tmp_path=tmp_path, settings=settings, leads=sentinel_leads())


@pytest.fixture
def invoke(fake: FakeRuntime, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Invoke:
    monkeypatch.chdir(tmp_path)

    def run(args: Sequence[str], *, input: str | None = None) -> Result:
        return CliRunner().invoke(fake.app(), list(args), input=input)

    return run


def assert_clean(result: Result) -> None:
    """No scraped text in either channel (C9)."""
    for channel in (result.stdout, result.stderr):
        assert SENTINEL not in channel
        assert SENTINEL.lower() not in channel
