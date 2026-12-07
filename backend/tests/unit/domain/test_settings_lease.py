"""The queue lease must last four heartbeat intervals (06 C6; review R2 F1, lead decision).

With a slower heartbeat a lease expires before its holder can notice and stop the handler, so
two workers would run one task.
"""

import pytest
from pydantic import ValidationError

from leadatlas.domain.settings.jobs import JobsSettings


def test_defaults_satisfy_the_lease_relation() -> None:
    settings = JobsSettings()
    assert settings.queue_heartbeat_interval_s * 4 <= settings.queue_visibility_timeout_s


def test_heartbeat_of_exactly_a_quarter_lease_is_accepted() -> None:
    JobsSettings(queue_heartbeat_interval_s=30, queue_visibility_timeout_s=120)


@pytest.mark.parametrize(("heartbeat", "lease"), [(200, 120), (31, 120), (30, 100)])
def test_heartbeat_slower_than_a_quarter_lease_is_rejected(heartbeat: float, lease: float) -> None:
    with pytest.raises(ValidationError, match="at most a quarter"):
        JobsSettings(queue_heartbeat_interval_s=heartbeat, queue_visibility_timeout_s=lease)
