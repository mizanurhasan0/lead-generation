"""Live progress on stderr (07 §14.2): a redrawn line on a TTY, plain lines otherwise."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

import typer

from leadatlas.cli.render import progress_plain, progress_tty
from leadatlas.domain import Job, JobStage

PLAIN_MAX_INTERVAL_S: Final = 15.0
"""Without a TTY a line is printed on each stage change and at most every 15 s."""


@dataclass(slots=True)
class ProgressPrinter:
    """Prints progress for one run; ``enabled`` is false with ``--quiet``."""

    enabled: bool
    redraw: bool
    _last_stage: JobStage | None = None
    _last_plain: datetime | None = None
    _drawn: bool = field(default=False)
    _width: int = 0

    def update(self, job: Job, now: datetime) -> None:
        """Render the job's current progress."""
        if not self.enabled:
            return
        if self.redraw:
            line = progress_tty(job, now)
            # Pad with spaces over a longer previous line instead of terminal escape codes.
            typer.echo("\r" + line.ljust(self._width), err=True, nl=False)
            self._width = max(self._width, len(line))
            self._drawn = True
            return
        stage = job.progress.stage
        due = (
            self._last_plain is None
            or (now - self._last_plain).total_seconds() >= PLAIN_MAX_INTERVAL_S
        )
        if stage is not self._last_stage or due:
            typer.echo(progress_plain(job, now), err=True)
            self._last_stage = stage
            self._last_plain = now

    def close(self) -> None:
        """End a redrawn line so later output starts on a fresh line."""
        if self._drawn:
            typer.echo("", err=True)
            self._drawn = False
