"""Scoring: explainable lead scores under named weight profiles (03-coverage-scoring.md part B).

Pure and synchronous; imports only ``leadatlas.domain`` and the standard library.
"""

from leadatlas.scoring.profiles import BUILTIN_PROFILES, validate_profile
from leadatlas.scoring.scorer import WeightedScorer
from leadatlas.scoring.signals import SIGNAL_NAMES

__all__ = ["BUILTIN_PROFILES", "SIGNAL_NAMES", "WeightedScorer", "validate_profile"]
