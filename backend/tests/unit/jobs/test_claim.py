"""``JobRunner`` claiming a ``PENDING`` job (06 A4.2 step 2)."""

from dataclasses import replace
from typing import Any

from leadatlas.domain import JobStatus
from tests.integration.pipeline.harness import Harness
from tests.integration.pipeline.simclock import SimClock


class ContendedJobs:
    """Delegates to the job repository; the first ``lost`` claims lose their compare-and-set
    and the job still reads ``PENDING`` (it was taken and resumed again in between)."""

    def __init__(self, inner: Any, lost: int) -> None:
        self._inner = inner
        self.lost = lost

    async def transition(self, *args: Any, **kw: Any) -> bool:
        if kw["to"] is JobStatus.RUNNING and self.lost > 0:
            self.lost -= 1
            return False
        moved: bool = await self._inner.transition(*args, **kw)
        return moved

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


async def test_a_lost_claim_is_retried_for_as_long_as_the_job_reads_pending(sim: SimClock) -> None:
    h = Harness.build(sim)
    jobs = ContendedJobs(h.deps.jobs, lost=10)
    h.deps = replace(h.deps, jobs=jobs)
    job = await h.run()
    assert jobs.lost == 0
    assert job.status is JobStatus.COMPLETED
