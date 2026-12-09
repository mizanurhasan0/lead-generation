"""``leadatlas overture import``: load open-data places for an area as a second lead source."""

from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

from leadatlas.cli.exits import ExitCode, UsageProblem
from leadatlas.cli.options import parse_bbox, validation_problem
from leadatlas.cli.runtime import run_async
from leadatlas.cli.state import AppState, app_state
from leadatlas.domain import BBoxLocation, CityLocation, InvalidInput, LocationSpec

DEFAULT_DATA_DIR = Path("data/overture")

overture_app = typer.Typer(
    help="Open business data from Overture Maps (free, no account).", no_args_is_help=True
)


def _location(city: str | None, country: str | None, bbox: str | None) -> LocationSpec:
    if (city is None) == (bbox is None):
        raise UsageProblem("exactly one of --city or --bbox is required")
    try:
        if city is not None:
            code = None if country is None else country.upper()
            return CityLocation(name=city, country_code=code)
        return BBoxLocation.model_validate({"bbox": parse_bbox(bbox or "")})
    except ValidationError as exc:
        raise validation_problem(exc) from exc


async def _import(
    state: AppState, location: LocationSpec, file: Path | None, into: Path, source: str
) -> int:
    async with state.factories.overture(state.settings()) as importer:
        try:
            result = await importer.run(location, file=file, data_dir=into, source=source)
        except InvalidInput as exc:
            raise UsageProblem(str(exc)) from exc
    lines = [f"Imported   {result.places:,} places for {result.area}", f"Data file  {result.file}"]
    if result.skipped:
        lines.append(f"Skipped    {result.skipped:,} unusable lines")
    state.result("\n".join(lines))
    state.result_json(
        {
            "area": result.area,
            "places": result.places,
            "skipped": result.skipped,
            "file": str(result.file),
        }
    )
    return ExitCode.OK


@overture_app.command("import")
def import_places(  # noqa: PLR0913, PLR0917 - one parameter per Typer option
    ctx: typer.Context,
    city: Annotated[str | None, typer.Option("--city", help="City name.")] = None,
    country: Annotated[str | None, typer.Option("--country", help="e.g. BD.")] = None,
    bbox: Annotated[
        str | None, typer.Option("--bbox", help="MIN_LAT,MIN_LNG,MAX_LAT,MAX_LNG.")
    ] = None,
    file: Annotated[
        Path | None,
        typer.Option("--file", exists=True, dir_okay=False, help="Reuse a downloaded file."),
    ] = None,
    source: Annotated[
        str, typer.Option("--source", help="overture or osm (OpenStreetMap).")
    ] = "overture",
    data_dir: Annotated[
        Path, typer.Option("--data-dir", help="Where downloads are kept.")
    ] = DEFAULT_DATA_DIR,
) -> int:
    """Download and store the places of an area; importing again replaces that area."""
    if source not in {"overture", "osm"}:
        raise UsageProblem("--source must be overture or osm")
    location = _location(city, country, bbox)
    return run_async(_import(app_state(ctx), location, file, data_dir, source))
