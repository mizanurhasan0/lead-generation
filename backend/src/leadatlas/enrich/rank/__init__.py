"""Contact ranking: aggregation, confidence and ``is_official`` (04-enrich.md section 7)."""

from leadatlas.enrich.rank.rank import rank_contacts
from leadatlas.enrich.rank.scoring import confidence
from leadatlas.enrich.rank.similarity import Relation, SiteContext, best_relation, norm, relation

__all__ = [
    "Relation",
    "SiteContext",
    "best_relation",
    "confidence",
    "norm",
    "rank_contacts",
    "relation",
]
