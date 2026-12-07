"""Score stage (06 A4.8): score every in-area result with the job's profile, in batches."""

import structlog

from leadatlas.domain import BusinessId, LeadFilter, LeadScore
from leadatlas.jobs.context import RunContext
from leadatlas.jobs.deps import Deps

SCORE_BATCH = 200
"""Scores persisted per ``ScoreRepo.save_many`` call (06 A4.8)."""

_log = structlog.get_logger(__name__)


async def run_score(deps: Deps, ctx: RunContext) -> None:
    """Load custom profiles, score each in-area lead and upsert the scores."""
    scorer = deps.scorer.with_custom(await deps.score_profiles.list())
    profile = ctx.spec.score_profile
    batch: list[tuple[BusinessId, LeadScore]] = []
    scored = 0
    async for lead in deps.businesses.stream(LeadFilter(job_id=ctx.job.id, in_area=True)):
        batch.append((lead.business_id, scorer.score(lead, profile)))
        if len(batch) >= SCORE_BATCH:
            await deps.scores.save_many(batch)
            scored += len(batch)
            batch = []
            await deps.clock.sleep(0)
    if batch:
        await deps.scores.save_many(batch)
        scored += len(batch)
    _log.info("score.finished", scored=scored, profile=profile)
