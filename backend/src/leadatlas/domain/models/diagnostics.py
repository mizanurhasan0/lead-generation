"""Diagnostic checks of ``leadatlas doctor`` (07-export-cli.md section 13.1).

Shared by the CLI and the composition root, which may not import each other (D8): the domain
declares them once. ``CheckLevel`` is one of the domain enums.
"""

from leadatlas.domain.base import DomainModel
from leadatlas.domain.enums import CheckLevel


class CheckResult(DomainModel):
    """One ``doctor`` line: our own short texts only, never remote content."""

    name: str
    level: CheckLevel
    hint: str
