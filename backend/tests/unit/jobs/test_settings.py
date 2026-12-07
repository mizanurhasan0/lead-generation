"""Queue settings: a lease must outlast four missed heartbeats (06 C6, review F4).

With a slower heartbeat the worker's lease expires before it can notice a loss and stop its
handler, so two workers would run one task.
"""

import os

import pytest
from pydantic import ValidationError

from leadatlas.domain import Settings

HEARTBEATS_PER_LEASE = 4


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """No ``LEADATLAS_*`` variable in the environment may feed the settings under test."""
    for name in list(os.environ):
        if name.startswith("LEADATLAS_"):
            monkeypatch.delenv(name)


def test_defaults_leave_half_a_lease_of_margin() -> None:
    settings = Settings.model_validate({})
    misses = settings.queue_visibility_timeout_s / settings.queue_heartbeat_interval_s
    assert misses == HEARTBEATS_PER_LEASE  # a loss is noticed after two, at half the lease


@pytest.mark.parametrize(
    ("visibility_s", "interval_s"),
    [(120.0, 30.0), (120.0, 29.9), (120.5, 30.0)],  # the boundary itself is allowed
)
def test_four_heartbeats_fit_the_visibility_timeout(visibility_s: float, interval_s: float) -> None:
    settings = Settings.model_validate(
        {"queue_visibility_timeout_s": visibility_s, "queue_heartbeat_interval_s": interval_s}
    )
    assert settings.queue_heartbeat_interval_s == interval_s


@pytest.mark.parametrize(
    ("visibility_s", "interval_s"),
    [(120.0, 30.1), (119.0, 30.0), (30.0, 30.0), (120.0, 60.0)],
)
def test_heartbeat_too_slow_for_the_visibility_timeout_is_rejected(
    visibility_s: float, interval_s: float
) -> None:
    with pytest.raises(ValidationError) as raised:
        Settings.model_validate(
            {"queue_visibility_timeout_s": visibility_s, "queue_heartbeat_interval_s": interval_s}
        )
    message = str(raised.value)
    assert "queue_heartbeat_interval_s" in message
    assert "queue_visibility_timeout_s" in message
