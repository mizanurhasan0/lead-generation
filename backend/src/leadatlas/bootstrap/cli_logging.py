"""The CLI's logging (07 §12): ``reliability.configure_logging`` on stderr, level by ``-v`` count.

The CLI may not import ``reliability`` (import-linter contract), so ``cli.wiring`` obtains
``configure_cli_logging`` from the composition root by name, like the three ``open_*`` entry
points.
"""

import logging
import sys
from typing import Final

from leadatlas.reliability import configure_logging

LEVELS: Final = (logging.WARNING, logging.INFO, logging.DEBUG)
"""Verbosity 0, 1, and 2 or more (07 §12: ``-v`` is info, ``-vv`` debug, otherwise warnings)."""
CLI_SERVICE: Final = "cli"


def configure_cli_logging(verbosity: int) -> None:
    """Log JSON lines to stderr: warnings by default, info with ``-v``, debug with ``-vv``."""
    level = LEVELS[min(max(verbosity, 0), len(LEVELS) - 1)]
    configure_logging(None, CLI_SERVICE, level=level, stream=sys.stderr)
