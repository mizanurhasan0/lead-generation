"""Open datasets as a second lead source (today: Overture Maps places).

Imports ``domain`` only. Losing this source never touches leads collected elsewhere.
"""

from leadatlas.opendata.download import OvertureDownloader, file_slug
from leadatlas.opendata.osm import OsmParser
from leadatlas.opendata.osm_download import OsmDownloader
from leadatlas.opendata.overture import OvertureParser
from leadatlas.opendata.reader import ReadStats, read_batches

__all__ = [
    "OsmDownloader",
    "OsmParser",
    "OvertureDownloader",
    "OvertureParser",
    "ReadStats",
    "file_slug",
    "read_batches",
]
