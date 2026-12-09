"""Open-data import and the combined lead board, wired for the CLI and the local web page."""

from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from leadatlas.bootstrap.pipeline import base_container
from leadatlas.domain import (
    BusinessId,
    CityLocation,
    LeadBoardPage,
    LeadBoardQuery,
    LeadBoardRow,
    LeadFilter,
    LeadScore,
    LocationSpec,
    OpenPlace,
    OpenSource,
    Settings,
)
from leadatlas.enrich import DefaultWebsiteClassifier, LibPhoneNormalizer
from leadatlas.jobs.container import Container
from leadatlas.opendata import (
    OsmDownloader,
    OsmParser,
    OvertureDownloader,
    OvertureParser,
    ReadStats,
    file_slug,
    read_batches,
)
from leadatlas.scoring import WeightedScorer
from leadatlas.storage import PgLeadBoard, PgOpenPlaceRepo

BOARD_PROFILE = "needs_website"
SCORE_BATCH = 200


@dataclass(frozen=True, slots=True)
class ImportResult:
    """What one import stored and where its downloaded copy is."""

    area: str
    places: int
    file: Path
    skipped: int = 0


class OvertureImport:
    """Resolve the area, download its places (or reuse a file) and store them."""

    def __init__(
        self,
        container: Container,
        downloader: OvertureDownloader,
        osm_downloader: OsmDownloader | None = None,
    ) -> None:
        self._container = container
        self._downloader = downloader
        self._osm_downloader = osm_downloader or OsmDownloader()
        self._repo = PgOpenPlaceRepo(container.db, container.clock)

    async def run(
        self, location: LocationSpec, *, file: Path | None, data_dir: Path, source: str = "overture"
    ) -> ImportResult:
        """Import ``location`` from ``source``; with ``file`` nothing is downloaded."""
        dataset = OpenSource(source)
        area = await self._container.geocoder.resolve(location)
        box = area.bbox
        if isinstance(location, CityLocation):
            label = f"{location.name.strip()} {area.country_code or ''}".strip().lower()
        else:
            label = f"box {box.min_lat},{box.min_lng},{box.max_lat},{box.max_lng}"
        if dataset is OpenSource.OSM:
            label = f"osm {label}"
        if file is None:
            file = data_dir / f"{file_slug(label)}.geojsonseq"
            downloader = self._osm_downloader if dataset is OpenSource.OSM else self._downloader
            await downloader.download(box, file)
        settings = self._container.settings
        parser_type = OsmParser if dataset is OpenSource.OSM else OvertureParser
        parser = parser_type(
            LibPhoneNormalizer(),
            DefaultWebsiteClassifier(frozenset(settings.fetch_allowed_ports)),
            area.country_code,
        )
        data_file, stats = file, ReadStats()

        def batches() -> Iterator[list[OpenPlace]]:
            return read_batches(data_file, parser, stats=stats)

        count = await self._repo.replace_area(label, batches)
        return ImportResult(label, count, file, stats.skipped)


class LeadBoard:
    """The combined list of Google and open-data leads."""

    def __init__(self, container: Container) -> None:
        self._container = container
        self._board = PgLeadBoard(container.db, BOARD_PROFILE)

    async def page(self, query: LeadBoardQuery) -> LeadBoardPage:
        """One page and the counts."""
        return await self._board.page(query)

    def stream(self, query: LeadBoardQuery) -> AsyncIterator[Sequence[LeadBoardRow]]:
        """Every match in batches, for a download."""
        return self._board.stream(query)

    async def categories(self) -> tuple[str, ...]:
        """Common categories, for suggestions."""
        return await self._board.categories()

    async def score_google_leads(self) -> int:
        """Score every collected lead for the board's order; returns how many."""
        repos, scorer = self._container.repos, WeightedScorer()
        batch: list[tuple[BusinessId, LeadScore]] = []
        count = 0
        async for lead in repos.businesses.stream(LeadFilter()):
            batch.append((lead.business_id, scorer.score(lead, BOARD_PROFILE)))
            count += 1
            if len(batch) >= SCORE_BATCH:
                await repos.scores.save_many(batch)
                batch = []
        if batch:
            await repos.scores.save_many(batch)
        return count


@asynccontextmanager
async def _checked(settings: Settings) -> AsyncIterator[Container]:
    container, _ = base_container(settings, "cli")
    try:
        await container.check_schema()
        yield container
    finally:
        await container.aclose()


@asynccontextmanager
async def open_overture_import(
    settings: Settings, downloader: OvertureDownloader | None = None
) -> AsyncIterator[OvertureImport]:
    """The importer over a checked database."""
    async with _checked(settings) as container:
        yield OvertureImport(container, downloader or OvertureDownloader())


@asynccontextmanager
async def open_lead_board(settings: Settings) -> AsyncIterator[LeadBoard]:
    """The lead board over a checked database."""
    async with _checked(settings) as container:
        yield LeadBoard(container)
