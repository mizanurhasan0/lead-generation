import pytest
from pydantic import ValidationError

from leadatlas.domain import LeadBoardQuery


def test_names_to_leave_out_come_as_one_comma_separated_value() -> None:
    query = LeadBoardQuery.model_validate({"exclude": " kfc ,pizza   hut,, kfc"})
    assert query.exclude == ("kfc", "pizza hut")


@pytest.mark.parametrize(
    "values",
    [
        {"exclude": ",".join("abcdef")},
        {"exclude": "x" * 61},
        {"min_rating": "5.5"},
        {"min_rating": "nan"},
        {"min_reviews": "-1"},
    ],
)
def test_limits_out_of_range_are_refused(values: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        LeadBoardQuery.model_validate(values)
