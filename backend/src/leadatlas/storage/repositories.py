"""``Repositories`` bundle and its factory (05-storage.md 13); used only by bootstrap and tests."""

from dataclasses import dataclass

from leadatlas.domain.ports import (
    BusinessRepo,
    Clock,
    ExportRepo,
    GeocodeCache,
    HealthRepo,
    JobRepo,
    MaintenanceRepo,
    Rng,
    ScoreProfileRepo,
    ScoreRepo,
    WebsiteRepo,
)
from leadatlas.domain.settings import Settings
from leadatlas.storage.admin_repos import PgExportRepo
from leadatlas.storage.business_repo import PgBusinessRepo
from leadatlas.storage.cache_repos import PgGeocodeCache
from leadatlas.storage.db import Database
from leadatlas.storage.job_repo import PgJobRepo
from leadatlas.storage.lead_read import LeadReader
from leadatlas.storage.maintenance import PgMaintenanceRepo
from leadatlas.storage.reliability_repos import PgHealthRepo
from leadatlas.storage.score_repo import PgScoreProfileRepo, PgScoreRepo
from leadatlas.storage.secrets import cursor_key
from leadatlas.storage.website_repo import PgWebsiteRepo


@dataclass(frozen=True, slots=True)
class Repositories:
    """One implementation per Phase 1 storage port."""

    businesses: BusinessRepo
    websites: WebsiteRepo
    jobs: JobRepo
    scores: ScoreRepo
    score_profiles: ScoreProfileRepo
    geocode_cache: GeocodeCache
    health: HealthRepo
    exports: ExportRepo
    maintenance: MaintenanceRepo


def build_repositories(db: Database, settings: Settings, clock: Clock, rng: Rng) -> Repositories:
    """Wire every PostgreSQL repository on ``db``.

    ``rng`` is accepted for symmetry with ``create_database`` (retry jitter lives in ``db``).
    """
    del rng
    key = cursor_key(settings.require_secret_key())
    cap = settings.lead_count_cap
    reader = LeadReader(db, key, count_cap=cap, chunk_rows=settings.db_stream_chunk_rows)
    return Repositories(
        businesses=PgBusinessRepo(db, reader, clock),
        websites=PgWebsiteRepo(db, clock, failure_ttl_s=settings.website_failure_ttl_s),
        jobs=PgJobRepo(db, clock, key, count_cap=cap),
        scores=PgScoreRepo(db, clock),
        score_profiles=PgScoreProfileRepo(db, clock),
        geocode_cache=PgGeocodeCache(db, clock),
        health=PgHealthRepo(db, clock),
        exports=PgExportRepo(db, clock, key, count_cap=cap),
        maintenance=PgMaintenanceRepo(
            db,
            contact_retention_days=settings.retired_contact_retention_days,
            geocode_ttl_s=settings.geocode_cache_ttl_s,
        ),
    )
