"""``ProgressTracker`` throttling (06 A4.9): at most one write per second, final state written."""

from datetime import datetime
from itertools import pairwise

from leadatlas.domain import JobId, JobStage, Progress, Settings
from leadatlas.jobs.progress import ProgressTracker
from tests.fakes import InMemoryJobSignals
from tests.fakes.factories import make_job_spec
from tests.fakes.repos import InMemoryJobRepo
from tests.integration.pipeline.simclock import SimClock


class RecordingJobs(InMemoryJobRepo):
    """Records the time of every ``update_progress``."""

    def __init__(self, clock: SimClock) -> None:
        super().__init__(clock)
        self.writes: list[tuple[datetime, Progress]] = []
        self.fail_next = False

    async def update_progress(self, job_id: JobId, progress: Progress) -> None:
        if self.fail_next:
            self.fail_next = False
            msg = "database down"
            raise RuntimeError(msg)
        self.writes.append((self._clock.now(), progress))
        await super().update_progress(job_id, progress)


async def make(sim: SimClock) -> tuple[ProgressTracker, RecordingJobs, InMemoryJobSignals]:
    jobs = RecordingJobs(sim)
    job = await jobs.create(make_job_spec(), None)
    signals = InMemoryJobSignals()
    interval = Settings().progress_min_interval_s
    tracker = ProgressTracker(job.id, jobs, signals, sim, interval, job.progress)
    return tracker, jobs, signals


def gaps(jobs: RecordingJobs) -> list[float]:
    times = [t for t, _ in jobs.writes]
    return [(b - a).total_seconds() for a, b in pairwise(times)]


async def test_progress_throttled(sim: SimClock) -> None:
    tracker, jobs, signals = await make(sim)
    for _ in range(50):
        tracker.add("places_found")
        await sim.sleep(0.01)
    assert len(jobs.writes) == 1  # 50 changes in 0.5 s -> one write so far
    await sim.sleep(2)
    assert len(jobs.writes) == 2  # the trailing write carried the rest
    assert jobs.writes[-1][1].places_found == 50
    tracker.add("places_found")
    await tracker.flush(JobStage.DONE)
    assert jobs.writes[-1][1].places_found == 51
    assert jobs.writes[-1][1].stage is JobStage.DONE
    assert all(gap >= 1.0 for gap in gaps(jobs))
    assert len(signals.published) == len(jobs.writes)
    await tracker.aclose()


async def test_forced_flush_waits_and_never_skips(sim: SimClock) -> None:
    tracker, jobs, _ = await make(sim)
    await tracker.flush(JobStage.PLANNING)
    await tracker.flush(JobStage.COLLECTING)
    await tracker.flush()
    assert len(jobs.writes) == 3
    assert gaps(jobs) == [1.0, 1.0]
    tracker.set(cells_total=4)
    tracker.set(cells_total=4)  # unchanged: no extra write scheduled
    await sim.sleep(3)
    assert len(jobs.writes) == 4
    await tracker.aclose()


async def test_failed_background_write_is_logged_and_retried(sim: SimClock) -> None:
    tracker, jobs, _ = await make(sim)
    jobs.fail_next = True
    tracker.add("cells_done")
    await sim.sleep(0.5)
    assert jobs.writes == []
    tracker.add("cells_done")
    await sim.sleep(2)
    assert jobs.writes[-1][1].cells_done == 2
    await tracker.aclose()


async def test_change_during_forced_flush_keeps_interval(sim: SimClock) -> None:
    tracker, jobs, _ = await make(sim)
    await tracker.flush()
    tracker.add("cells_total")
    await tracker.flush()
    tracker.add("cells_total")
    await sim.sleep(5)
    assert all(gap >= 1.0 for gap in gaps(jobs))
    assert jobs.writes[-1][1].cells_total == 2
    await tracker.aclose()
