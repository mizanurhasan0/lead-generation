"""``CliRuntime``: what the CLI commands read from a ``cli`` container (07 §15, §16).

``cli.runtime.CliRuntime`` is the CLI's own view of the same fields. The CLI reaches the runtime
by attribute and obtains it from ``leadatlas.bootstrap.open_cli_runtime`` by name, so the field
lists must stay identical; the composition root must not import ``leadatlas.cli`` (D1), hence
this mirror.
"""

from dataclasses import dataclass

from leadatlas.domain import (
    BusinessRepo,
    Clock,
    Exporter,
    Geocoder,
    HealthRepo,
    JobRepo,
    Settings,
    SiteCrawler,
)
from leadatlas.jobs import JobRunner, JobService
from leadatlas.reliability import CanaryRunner


@dataclass(frozen=True, slots=True)
class CliRuntime:
    """The runtime the CLI commands run on; a view over the ``cli`` container."""

    settings: Settings
    clock: Clock
    job_service: JobService
    runner: JobRunner
    jobs: JobRepo
    businesses: BusinessRepo
    exporter: Exporter
    crawler: SiteCrawler
    health: HealthRepo
    canary: CanaryRunner
    geocoder: Geocoder
