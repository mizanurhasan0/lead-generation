"""E12 constant memory on a large stream and E13 no silent row cap."""

import io
import re
import tracemalloc
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from leadatlas.domain import ExportFormat, ExportProfile, LeadView
from leadatlas.export import LeadExporter
from tests.unit.export.fixture_leads import fixture_leads
from tests.unit.export.helpers import export_bytes

MIB = 1 << 20
PEAK_LIMIT = 64 * MIB
STREAM_ROWS = 200_000
CHECKPOINT = 50_000
# Peak growth allowed between the first 50,000 rows and the last 150,000 (07 §9 E12). A leak
# of 28 bytes per row would exceed it; the writers measure 0.01 MiB.
GROWTH_LIMIT = 4 * MIB
_SLOW = re.compile(r"\bslow\b")


def _slow_selected(config: pytest.Config) -> bool:
    """Whether the ``-m`` expression selects ``slow`` tests, as ``make test-slow`` does.

    ``make test`` keeps the default expression, under which a slow test would only be skipped
    by its own marker; so the test skips itself with a hint unless slow was asked for.
    """
    expr = str(config.getoption("markexpr") or "").replace("not slow", "")
    return _SLOW.search(expr) is not None


class _Probe:
    """Yields ``rows`` generated leads; at the checkpoint it records the peak and resets it.

    Every lead differs from the last (its name carries the row number), so no writer can get
    away with caching by value.
    """

    def __init__(self, lead: LeadView, rows: int) -> None:
        self.lead, self.rows = lead, rows
        self.early_peak = 0

    async def stream(self) -> AsyncIterator[LeadView]:
        lead = self.lead
        name = lead.place.name
        for i in range(self.rows):
            if i == CHECKPOINT:
                self.early_peak = tracemalloc.get_traced_memory()[1]
                tracemalloc.reset_peak()
            place = lead.place.model_copy(update={"name": f"{name} {i}"})
            yield lead.model_copy(update={"place": place})


@pytest.mark.slow
@pytest.mark.parametrize("fmt", list(ExportFormat))
async def test_memory_is_flat_on_a_large_stream(
    fmt: ExportFormat, tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    """E12: 200,000 generated leads per format; peak under 64 MiB and no growth from 50k to 200k.

    Minutes under ``tracemalloc``, so it runs only when ``slow`` is selected (``make test-slow``).
    """
    if not _slow_selected(request.config):
        pytest.skip("200,000-row memory test; run `make test-slow` (pytest -m slow)")
    probe = _Probe(fixture_leads()[0], STREAM_ROWS)
    exporter = LeadExporter(batch_rows=500, csv_excel_text=True)
    tracemalloc.start()
    try:
        with (tmp_path / "out").open("wb") as fh:
            written = await exporter.export(
                probe.stream(), fmt=fmt, profile=ExportProfile.COMPACT, dest=fh
            )
        late_peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert written == STREAM_ROWS
    assert max(probe.early_peak, late_peak) < PEAK_LIMIT
    assert late_peak - probe.early_peak < GROWTH_LIMIT


@pytest.mark.parametrize("n", [1_500, 12_345])
@pytest.mark.parametrize("fmt", [ExportFormat.CSV, ExportFormat.JSON])
async def test_no_silent_cap_text_formats(fmt: ExportFormat, n: int) -> None:
    rows, data = await export_bytes(
        [fixture_leads()[3]] * n, fmt, ExportProfile.COMPACT, batch_rows=500
    )
    lines = data.count(b"\n")
    assert rows == n
    assert lines == (n + 1 if fmt is ExportFormat.CSV else n)


@pytest.mark.parametrize("n", [1_500, 12_345])
async def test_no_silent_cap_xlsx(n: int) -> None:
    from openpyxl import load_workbook  # noqa: PLC0415 - only this test reads XLSX back

    rows, data = await export_bytes(
        [fixture_leads()[3]] * n, ExportFormat.XLSX, ExportProfile.COMPACT, batch_rows=500
    )
    ws = load_workbook(io.BytesIO(data), read_only=True).worksheets[0]
    assert rows == n
    assert sum(1 for _ in ws.iter_rows(min_row=2)) == n
