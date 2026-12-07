"""Resolve ``JOB`` arguments: a full UUID or a unique prefix of at least 8 hex characters."""

import re
import uuid
from collections.abc import AsyncIterator
from typing import Final

from leadatlas.cli.exits import InputDataError, UsageProblem
from leadatlas.domain import Job, JobId, JobRepo, PageRequest

MIN_PREFIX: Final = 8
_PAGE: Final = 200
_HEX = re.compile(r"[0-9a-f]+")


async def resolve_job(jobs: JobRepo, text: str) -> Job:
    """The job ``text`` names; unknown or ambiguous is exit 65, a malformed id exit 64."""
    candidate = text.strip().lower()
    try:
        full = uuid.UUID(candidate)
    except ValueError:
        full = None
    if full is not None:
        job = await jobs.get(JobId(full))
        if job is None:
            msg = f"no job {full}"
            raise InputDataError(msg)
        return job
    prefix = candidate.replace("-", "")
    if len(prefix) < MIN_PREFIX or _HEX.fullmatch(prefix) is None:
        msg = f"JOB must be a job UUID or at least {MIN_PREFIX} hex characters"
        raise UsageProblem(msg)
    matches = [job async for job in _all_jobs(jobs) if job.id.hex.startswith(prefix)]
    if not matches:
        msg = f"no job id starts with {prefix}"
        raise InputDataError(msg)
    if len(matches) > 1:
        msg = f"job id prefix {prefix} is ambiguous ({len(matches)} jobs); give more characters"
        raise InputDataError(msg)
    return matches[0]


async def _all_jobs(jobs: JobRepo) -> AsyncIterator[Job]:
    cursor: str | None = None
    while True:
        page = await jobs.list(PageRequest(limit=_PAGE, cursor=cursor))
        for job in page.items:
            yield job
        if page.next_cursor is None:
            return
        cursor = page.next_cursor
