"""Deterministic cell identifiers (03-coverage-scoring.md A3)."""

import hashlib

from leadatlas.coverage.geo import MicroBox
from leadatlas.domain import BBox, CellId

CELL_ID_VERSION = "v1"
CELL_ID_HEX_CHARS = 20
"""80 bits: collisions are negligible for any realistic number of cells."""


def micro_cell_id(box: MicroBox, zoom: int, depth: int) -> CellId:
    """Return the id of a cell given its edges in micro-degrees."""
    canonical = (
        f"{CELL_ID_VERSION}|{box.min_lat}|{box.min_lng}|{box.max_lat}|{box.max_lng}|{zoom}|{depth}"
    )
    return CellId(hashlib.sha256(canonical.encode("ascii")).hexdigest()[:CELL_ID_HEX_CHARS])


def make_cell_id(bbox: BBox, zoom: int, depth: int) -> CellId:
    """Return the id of the cell with ``bbox``, ``zoom`` and ``depth``.

    Only the box (snapped to micro-degrees), the zoom and the depth go in, so equal cells get
    equal ids on any machine and after a round trip through the database.
    """
    return micro_cell_id(MicroBox.of(bbox), zoom, depth)
