"""Assertions A1 to A6 of 06 B5.3 against the pure ``evaluate``."""

import pytest

from leadatlas.domain import (
    Address,
    BlockKind,
    CanaryFill,
    CanaryOutcome,
    ConfigError,
    Settings,
)
from leadatlas.reliability import CanaryThresholds, evaluate
from leadatlas.reliability.canary_rules import (
    check_field_names,
    field_present,
    ratio,
    tracked_fields,
    worst,
)
from tests.fakes.factories import make_block, make_collect_result, make_place
from tests.unit.reliability.canary_support import full_place, good_result

THRESHOLDS = CanaryThresholds.from_settings(Settings())


def test_clean_result_passes() -> None:
    verdict = evaluate(good_result(12), THRESHOLDS)
    assert verdict.outcome is CanaryOutcome.PASS
    assert verdict.reasons == ()
    assert set(verdict.fill_rates) == set(THRESHOLDS.fields)


def test_a1_block() -> None:
    verdict = evaluate(good_result(12, block=make_block(BlockKind.CAPTCHA)), THRESHOLDS)
    assert verdict.outcome is CanaryOutcome.BLOCKED
    assert verdict.reasons == ("blocked:captcha",)


def test_a2_too_few_places() -> None:
    verdict = evaluate(good_result(9), THRESHOLDS)
    assert verdict.outcome is CanaryOutcome.FAIL
    assert verdict.reasons == ("places:9<10",)


def test_a2_empty_result_has_zero_rates() -> None:
    verdict = evaluate(make_collect_result(), THRESHOLDS)
    assert verdict.outcome is CanaryOutcome.FAIL
    assert verdict.fill_rates["name"] == 0.0


def test_a3_critical_field_fails() -> None:
    places = [full_place(i, location=None if i < 2 else full_place(0).location) for i in range(12)]
    verdict = evaluate(make_collect_result(*places), THRESHOLDS)
    assert verdict.outcome is CanaryOutcome.FAIL
    assert verdict.reasons == ("fill:location=0.83<0.95",)


def test_a4_important_field_warns() -> None:
    places = [full_place(i, website_url=None) for i in range(12)]
    verdict = evaluate(make_collect_result(*places), THRESHOLDS)
    assert verdict.outcome is CanaryOutcome.WARN
    assert verdict.reasons == ("fill:website_url=0.00<0.25",)


def test_a5_fallback_ratio_warns() -> None:
    result = good_result(10, fallback_hits={"rating": 3, "name": 2})
    verdict = evaluate(result, THRESHOLDS)
    assert verdict.outcome is CanaryOutcome.WARN
    assert verdict.reasons == ("fallback:rating=0.30>0.20",)
    assert verdict.fallback_ratios == {"rating": 0.3, "name": 0.2}


def test_a6_parser_warnings() -> None:
    assert evaluate(good_result(10, warnings=("w",) * 2), THRESHOLDS).outcome is CanaryOutcome.PASS
    verdict = evaluate(good_result(10, warnings=("w",) * 3), THRESHOLDS)
    assert verdict.outcome is CanaryOutcome.WARN
    assert verdict.reasons == ("warnings:3",)


def test_worst_violation_wins() -> None:
    places = [full_place(i, website_url=None, primary_category=None) for i in range(12)]
    verdict = evaluate(make_collect_result(*places), THRESHOLDS)
    assert verdict.outcome is CanaryOutcome.FAIL
    assert len(verdict.reasons) == 2
    assert worst(CanaryOutcome.WARN, CanaryOutcome.PASS) is CanaryOutcome.WARN
    assert worst(CanaryOutcome.WARN, CanaryOutcome.FAIL) is CanaryOutcome.FAIL


def test_field_present_handles_ids_and_paths() -> None:
    bare = make_place(place_id=None, ids={"place_id": None, "cid": "123", "data_id": None})
    assert field_present(bare, "ids")
    assert not field_present(make_place(None, ids={}), "ids")
    assert not field_present(bare, "address.full")
    assert field_present(make_place(address=Address(full="1 Main St")), "address.full")


def test_unknown_threshold_field_rejected() -> None:
    with pytest.raises(ConfigError, match="phone"):
        tracked_fields(CanaryFill(critical={"phone": 1.0}))
    with pytest.raises(ConfigError):
        check_field_names(["address.nope"])
    with pytest.raises(ConfigError):
        CanaryThresholds.from_settings(
            Settings(canary_min_fill=CanaryFill(important={"stars": 0.5}))
        )


def test_tracked_fields_deduplicates() -> None:
    fill = CanaryFill(critical={"name": 1.0}, important={"name": 0.5, "rating": 0.5})
    assert tracked_fields(fill) == ("name", "rating")


def test_ratio_clamps() -> None:
    assert ratio(3, 0) == 0.0
    assert ratio(5, 2) == 1.0
    assert ratio(1, 4) == 0.25
