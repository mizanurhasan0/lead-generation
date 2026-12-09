import dataclasses
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from typer.testing import CliRunner

from leadatlas.cli.main import build_app
from leadatlas.cli.runtime import ImportResultView, OvertureImportPort
from leadatlas.domain import InvalidInput, LocationSpec, OpenDataUnavailable
from leadatlas.domain.settings import Settings
from tests.unit.cli.fakes import FakeRuntime


@dataclasses.dataclass
class Result:
    area: str
    places: int
    file: Path
    skipped: int = 0


class FakeImporter:
    def __init__(self, error: Exception | None = None, skipped: int = 0) -> None:
        self.error = error
        self.skipped = skipped
        self.calls: list[tuple[LocationSpec, Path | None, Path]] = []

    async def run(
        self, location: LocationSpec, *, file: Path | None, data_dir: Path, source: str = "overture"
    ) -> ImportResultView:
        self.calls.append((location, file, data_dir))
        self.source = source
        if self.error is not None:
            raise self.error
        return Result("dhaka bd", 1234, data_dir / "dhaka-bd.geojsonseq", self.skipped)


def invoke(fake: FakeRuntime, importer: FakeImporter, *args: str) -> tuple[int, str]:
    @asynccontextmanager
    async def open_importer(_: Settings) -> AsyncIterator[OvertureImportPort]:
        yield importer

    app = build_app(dataclasses.replace(fake.factories(), overture=open_importer))
    result = CliRunner().invoke(app, ["overture", "import", *args])
    return result.exit_code, result.stdout + result.stderr


def test_imports_a_city(fake: FakeRuntime) -> None:
    importer = FakeImporter()
    code, out = invoke(fake, importer, "--city", "Dhaka", "--country", "bd")
    assert code == 0
    assert "1,234 places for dhaka bd" in out
    assert importer.calls[0][0].model_dump()["country_code"] == "BD"


def test_skipped_lines_are_reported(fake: FakeRuntime) -> None:
    code, out = invoke(fake, FakeImporter(skipped=7), "--bbox", "23.7,90.3,23.8,90.4")
    assert code == 0
    assert "7 unusable lines" in out


@pytest.mark.parametrize(
    "args", [(), ("--city", "Dhaka", "--bbox", "1,1,2,2"), ("--bbox", "nonsense")]
)
def test_bad_location_is_a_usage_error(fake: FakeRuntime, args: tuple[str, ...]) -> None:
    importer = FakeImporter()
    assert invoke(fake, importer, *args)[0] == 64
    assert importer.calls == []


@pytest.mark.parametrize(
    ("error", "code"), [(OpenDataUnavailable("no network"), 69), (InvalidInput("too large"), 64)]
)
def test_import_failures_have_exit_codes(fake: FakeRuntime, error: Exception, code: int) -> None:
    assert invoke(fake, FakeImporter(error), "--bbox", "23.7,90.3,23.8,90.4")[0] == code
