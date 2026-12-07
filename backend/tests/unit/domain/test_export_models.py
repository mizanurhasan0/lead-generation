import uuid

import pytest
from pydantic import ValidationError

from leadatlas.domain import (
    ExportFile,
    ExportFormat,
    ExportId,
    ExportProfile,
    ExportStatus,
    LeadFilter,
    SweepResult,
)
from tests.fakes.clock import DEFAULT_START

SHA = "a" * 64


def _export(**overrides: object) -> ExportFile:
    fields: dict[str, object] = {
        "id": ExportId(uuid.UUID(int=1)),
        "status": ExportStatus.PENDING,
        "fmt": ExportFormat.CSV,
        "profile": ExportProfile.COMPACT,
        "filter": LeadFilter(),
        "created_at": DEFAULT_START,
    }
    return ExportFile.model_validate({**fields, **overrides})


def test_ready_export_needs_its_file() -> None:
    ready = _export(status=ExportStatus.READY, row_count=0, size_bytes=3, sha256=SHA, path="x.csv")
    assert ExportFile.model_validate_json(ready.model_dump_json()) == ready
    with pytest.raises(ValidationError, match="ready export"):
        _export(status=ExportStatus.READY, row_count=1, size_bytes=3, path="x.csv")


def test_failed_export_needs_error() -> None:
    assert _export(status=ExportStatus.FAILED, error="disk: no space").error
    with pytest.raises(ValidationError, match="failed export"):
        _export(status=ExportStatus.FAILED)


@pytest.mark.parametrize("path", ["/data/x.csv", "../x.csv", "a/../../x.csv", "a\\x.csv"])
def test_export_path_must_stay_relative(path: str) -> None:
    with pytest.raises(ValidationError, match="relative"):
        _export(path=path)


@pytest.mark.parametrize("sha", ["A" * 64, "a" * 63, "g" * 64])
def test_export_sha256_shape(sha: str) -> None:
    with pytest.raises(ValidationError):
        _export(sha256=sha)


def test_sweep_result_defaults() -> None:
    result = SweepResult(counts={"sessions": 2}, expired_export_paths=("a.csv",))
    assert result.counts["sessions"] == 2
    assert SweepResult().expired_export_paths == ()
    with pytest.raises(ValidationError):
        SweepResult(counts={"sessions": -1})
