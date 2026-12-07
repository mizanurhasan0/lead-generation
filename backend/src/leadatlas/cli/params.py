"""Typer parameter declarations shared by several commands (07 §13 option tables)."""

from pathlib import Path
from typing import Annotated

import typer

from leadatlas.domain import CollectMode, EnrichMode, ExportFormat, ExportProfile

SEARCH = "Search options"
OUTPUT = "Output options"

Keywords = Annotated[
    list[str] | None,
    typer.Argument(help="1..20 keywords, each 2..120 characters.", show_default=False),
]
KeywordsFile = Annotated[
    Path | None,
    typer.Option(
        "--keywords-file",
        help="One keyword per line; blank lines and # comments ignored.",
        rich_help_panel=SEARCH,
    ),
]
City = Annotated[
    str | None,
    typer.Option("--city", help="City name as you would type it.", rich_help_panel=SEARCH),
]
Country = Annotated[
    str | None,
    typer.Option("--country", help="ISO alpha-2 country code, e.g. BD.", rich_help_panel=SEARCH),
]
Center = Annotated[
    str | None,
    typer.Option("--center", help="LAT,LNG; requires --radius.", rich_help_panel=SEARCH),
]
Radius = Annotated[
    str | None,
    typer.Option("--radius", help="5, 5km or 800m (no unit = km).", rich_help_panel=SEARCH),
]
BBoxOpt = Annotated[
    str | None,
    typer.Option("--bbox", help="MIN_LAT,MIN_LNG,MAX_LAT,MAX_LNG.", rich_help_panel=SEARCH),
]
Language = Annotated[str, typer.Option("--language", rich_help_panel=SEARCH)]
Mode = Annotated[CollectMode, typer.Option("--mode", rich_help_panel=SEARCH)]
Enrich = Annotated[EnrichMode, typer.Option("--enrich", rich_help_panel=SEARCH)]
VerifyEmails = Annotated[
    bool, typer.Option("--verify-emails/--no-verify-emails", rich_help_panel=SEARCH)
]
Tech = Annotated[bool, typer.Option("--tech/--no-tech", rich_help_panel=SEARCH)]
MaxResults = Annotated[
    int | None, typer.Option("--max-results", min=1, help="Default: none.", rich_help_panel=SEARCH)
]
MaxDuration = Annotated[
    str, typer.Option("--max-duration", help="90s, 45m, 2h or seconds.", rich_help_panel=SEARCH)
]
GridCellKm = Annotated[
    float | None,
    typer.Option("--grid-cell-km", help="Default: auto from the area.", rich_help_panel=SEARCH),
]
GridMaxDepth = Annotated[int, typer.Option("--grid-max-depth", rich_help_panel=SEARCH)]
GridSaturation = Annotated[int, typer.Option("--grid-saturation", rich_help_panel=SEARCH)]
GridMaxCells = Annotated[int, typer.Option("--grid-max-cells", rich_help_panel=SEARCH)]
StrictClip = Annotated[bool, typer.Option("--strict-clip/--no-strict-clip", rich_help_panel=SEARCH)]
ScoreProfile = Annotated[str, typer.Option("--score-profile", rich_help_panel=SEARCH)]
Name = Annotated[
    str | None,
    typer.Option(
        "--name",
        help='Job name. Default: "<first keyword> — <location as typed>", cut to 120.',
        rich_help_panel=SEARCH,
    ),
]

Out = Annotated[
    Path | None,
    typer.Option(
        "--out",
        help="Default: ./leadatlas-<slug>-<first 8 hex of job id>.<ext>.",
        rich_help_panel=OUTPUT,
    ),
]
Format = Annotated[
    ExportFormat | None,
    typer.Option(
        "--format", help="Default: from the --out extension, else csv.", rich_help_panel=OUTPUT
    ),
]
Profile = Annotated[ExportProfile, typer.Option("--profile", rich_help_panel=OUTPUT)]
IncludeOutOfArea = Annotated[
    bool,
    typer.Option(
        "--include-out-of-area", help="Also export leads outside the area.", rich_help_panel=OUTPUT
    ),
]
Overwrite = Annotated[
    bool,
    typer.Option("--overwrite", help="Replace an existing --out file.", rich_help_panel=OUTPUT),
]
NoExport = Annotated[
    bool, typer.Option("--no-export", help="Skip writing a file.", rich_help_panel=OUTPUT)
]
Yes = Annotated[bool, typer.Option("--yes", "-y", help="Do not ask for confirmation.")]
