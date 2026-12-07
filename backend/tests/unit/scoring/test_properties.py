"""Property tests of the scorer (03-coverage-scoring.md B5)."""

from hypothesis import given
from hypothesis import strategies as st

from leadatlas.domain import ContactFlag, ContactKind, LeadView, PhoneLineType
from leadatlas.scoring import BUILTIN_PROFILES, WeightedScorer
from tests.unit.scoring.golden import phone
from tests.unit.scoring.strategies import leads

SCORER = WeightedScorer()
PROFILES = tuple(BUILTIN_PROFILES)


def totals(lead: LeadView) -> list[int]:
    return [SCORER.score(lead, p).total for p in PROFILES]


def at_least(after: LeadView, before: LeadView, profiles: tuple[str, ...] = PROFILES) -> None:
    for p in profiles:
        assert SCORER.score(after, p).total >= SCORER.score(before, p).total, p


def with_place(lead: LeadView, **update: object) -> LeadView:
    return lead.model_copy(update={"place": lead.place.model_copy(update=update)})


@given(leads())
def test_parts_sum_to_total(lead: LeadView) -> None:
    for profile in PROFILES:
        result = SCORER.score(lead, profile)
        assert sum(p.points for p in result.parts) == result.total
        assert 0 <= result.total <= 100


@given(leads(), st.floats(0, 5), st.floats(0, 5))
def test_monotonic_rating(lead: LeadView, a: float, b: float) -> None:
    low, high = sorted((a, b))
    at_least(with_place(lead, rating=high), with_place(lead, rating=low))
    at_least(with_place(lead, rating=low), with_place(lead, rating=None))


@given(leads(), st.integers(0, 10_000), st.integers(0, 10_000))
def test_monotonic_reviews(lead: LeadView, a: int, b: int) -> None:
    low, high = sorted((a, b))
    at_least(with_place(lead, review_count=high), with_place(lead, review_count=low))


@given(leads(), st.data())
def test_better_contact_never_hurts(lead: LeadView, data: st.DataObject) -> None:
    if lead.phone is not None:
        mobile = phone(PhoneLineType.MOBILE, valid=lead.phone.is_valid)
        at_least(lead.model_copy(update={"phone": mobile}), lead)
    site = lead.website
    if site is None:
        return
    emails = [i for i, c in enumerate(site.contacts) if c.kind is ContactKind.EMAIL]
    if not emails:
        return
    index = data.draw(st.sampled_from(emails))
    contact = site.contacts[index]
    if ContactFlag.MX_FAIL in contact.flags:
        return  # an email cannot be both MX_OK and MX_FAIL
    better = contact.model_copy(update={"flags": contact.flags | {ContactFlag.MX_OK}})
    contacts = (*site.contacts[:index], better, *site.contacts[index + 1 :])
    improved = lead.model_copy(update={"website": site.model_copy(update={"contacts": contacts})})
    at_least(improved, lead)


@given(leads(), st.sampled_from(["Permanently closed", "Temporarily closed"]))
def test_penalties_never_raise(lead: LeadView, status: str) -> None:
    open_lead = with_place(lead, status_text=None)
    at_least(open_lead, with_place(lead, status_text=status))
    site = lead.website
    if site is not None and not site.mismatch:
        mismatched = lead.model_copy(
            update={"website": site.model_copy(update={"mismatch": True, "contacts": ()})}
        )
        penalised = tuple(
            name for name, p in BUILTIN_PROFILES.items() if p.weights.get("website_mismatch", 0) < 0
        )
        assert "needs_website" not in penalised
        at_least(lead, mismatched, penalised)


@given(leads(), st.randoms(use_true_random=False))
def test_deterministic(lead: LeadView, rnd: object) -> None:
    import random  # noqa: PLC0415 - only for the shuffled copy below

    assert isinstance(rnd, random.Random)
    for profile in PROFILES:
        assert SCORER.score(lead, profile) == SCORER.score(lead, profile)
    if lead.website is not None:
        shuffled = list(lead.website.contacts)
        rnd.shuffle(shuffled)
        reordered = lead.model_copy(
            update={"website": lead.website.model_copy(update={"contacts": tuple(shuffled)})}
        )
        assert totals(reordered) == totals(lead)
        for profile in PROFILES:
            assert SCORER.score(reordered, profile) == SCORER.score(lead, profile)


def test_score_ignores_job_context() -> None:
    from tests.unit.scoring.golden import LEAD_A  # noqa: PLC0415

    scored = SCORER.score(LEAD_A, "default")
    in_job = LEAD_A.model_copy(update={"distance_m": 12_345.0, "in_area": False, "score": scored})
    assert SCORER.score(in_job, "default") == scored
