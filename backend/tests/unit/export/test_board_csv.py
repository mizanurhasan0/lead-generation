import csv
import io
from collections.abc import AsyncIterator, Sequence
from pathlib import Path

from leadatlas.domain import LeadBoardRow, LeadSourceFilter
from leadatlas.export import (
    BOARD_CSV_COLUMNS,
    OSM_ATTRIBUTION,
    OVERTURE_ATTRIBUTION,
    write_board_csv,
)

PAGE = Path(__file__).parents[4] / "webview" / "index.html"


def row(index: int, **fields: object) -> LeadBoardRow:
    values: dict[str, object] = {
        "source": LeadSourceFilter.GOOGLE,
        "key": str(index),
        "name": f"n{index}",
    }
    return LeadBoardRow.model_validate(values | fields)


async def parts(*batches: list[LeadBoardRow]) -> AsyncIterator[Sequence[LeadBoardRow]]:
    for batch in batches:
        yield batch


async def write(*batches: list[LeadBoardRow]) -> tuple[int, list[list[str]]]:
    out = io.BytesIO()
    count = await write_board_csv(parts(*batches), out)
    text = out.getvalue().decode("utf-8-sig")
    return count, list(csv.reader(io.StringIO(text, newline="")))


async def test_every_row_of_every_batch_is_written() -> None:
    batches = [[row(i * 1000 + j) for j in range(1000)] for i in range(25)]
    count, rows = await write(*batches)
    assert (count, len(rows)) == (25_000, 25_001)


async def test_open_data_rows_carry_the_attribution_and_stay_plain_csv() -> None:
    _, rows = await write(
        [
            row(1),
            row(2, also_in_overture=True),
            row(3, source=LeadSourceFilter.OVERTURE, name="=1+1", confidence=None),
            row(4, also_in_osm=True),
        ]
    )
    assert rows[0] == [*BOARD_CSV_COLUMNS, "attribution"]
    assert {len(r) for r in rows} == {len(rows[0])}
    assert [r[-1] for r in rows[1:]] == [
        "",
        OVERTURE_ATTRIBUTION,
        OVERTURE_ATTRIBUTION,
        OSM_ATTRIBUTION,
    ]
    assert rows[3][0] == "'=1+1"
    assert rows[3][rows[0].index("confidence")] == ""


def test_the_page_names_the_source_and_does_not_show_unknown_as_zero() -> None:
    page = PAGE.read_text(encoding="utf-8")
    assert "Overture Maps Foundation" in page
    assert "not verified" in page
    assert "l.confidence == null ?" in PAGE.with_name("app.js").read_text(encoding="utf-8")
