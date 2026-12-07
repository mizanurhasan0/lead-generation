import uuid

import pytest
from pydantic import SecretStr, ValidationError

from leadatlas.domain import (
    BreakerDecision,
    BreakerState,
    BusinessId,
    Proxy,
    UpsertResult,
    errors,
    site_target,
)
from leadatlas.domain.errors import LeadAtlasError


def test_site_target_key() -> None:
    assert site_target("acme.example") == "site:acme.example"


def test_breaker_decision_model() -> None:
    decision = BreakerDecision(allowed=False, state=BreakerState.OPEN, retry_after_s=30.0)
    assert not decision.allowed


def test_proxy_label_must_not_hold_credentials() -> None:
    proxy = Proxy(url=SecretStr("http://u:p@proxy:8080"), scheme="http", label="proxy-1")
    assert "u:p" not in repr(proxy)
    with pytest.raises(ValidationError, match="credentials"):
        Proxy(url=SecretStr("http://u:p@proxy:8080"), scheme="http", label="u:p@proxy")


def test_upsert_result_changed_fields_frozen() -> None:
    result = UpsertResult(
        business_id=BusinessId(uuid.UUID(int=1)), created=True, changed_fields=frozenset({"name"})
    )
    assert result.changed_fields == frozenset({"name"})


@pytest.mark.parametrize(
    "name",
    [
        "ConfigError",
        "InvalidInput",
        "LocationNotFound",
        "GeocoderUnavailable",
        "FormatChanged",
        "StorageError",
        "QueueError",
        "SchemaNotCurrentError",
        "NotFound",
        "Conflict",
    ],
)
def test_errors_derive_from_base(name: str) -> None:
    cls = getattr(errors, name)
    assert issubclass(cls, LeadAtlasError)
    assert issubclass(LeadAtlasError, Exception)
