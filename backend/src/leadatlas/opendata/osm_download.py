"""Download OpenStreetMap businesses for a bounding box from the public Overpass API.

One polite request per import, with a server-side time limit and a size cap. The answer is
written as one JSON element per line (the shape ``OsmParser`` reads); the file is published only
when the download finished, so the old file survives a failure. OpenStreetMap data is ODbL:
credit "OpenStreetMap contributors".
"""

import json
from pathlib import Path
from typing import Final

import httpx

from leadatlas.domain import BBox, InvalidInput, OpenDataUnavailable
from leadatlas.opendata.osm import KINDS

ENDPOINT: Final = "https://overpass-api.de/api/interpreter"
USER_AGENT: Final = "leadatlas-open-data-import/1.0"
TIMEOUT_S: Final = 240.0
QUERY_TIMEOUT_S: Final = 180
MAX_AREA_DEG2: Final = 1.0
MAX_BYTES: Final = 512 * 1024**2
"""Far above a metro area's businesses; a larger answer means something went wrong."""


def build_query(bbox: BBox) -> str:
    """Overpass QL: named elements with a business tag, a centre point for areas."""
    box = f"{bbox.min_lat},{bbox.min_lng},{bbox.max_lat},{bbox.max_lng}"
    kinds = "".join(f'nwr["{kind}"]["name"]({box});' for kind in KINDS)
    return f"[out:json][timeout:{QUERY_TIMEOUT_S}];({kinds});out center tags;"


class OsmDownloader:
    """Runs one Overpass query; ``endpoint`` and ``client`` are replaceable in tests."""

    def __init__(
        self,
        endpoint: str = ENDPOINT,
        client: httpx.AsyncClient | None = None,
        max_bytes: int = MAX_BYTES,
    ) -> None:
        self._endpoint = endpoint
        self._client = client
        self._max_bytes = max_bytes

    async def download(self, bbox: BBox, dest: Path) -> None:
        """Write the elements inside ``bbox`` to ``dest``, one per line."""
        area = (bbox.max_lat - bbox.min_lat) * (bbox.max_lng - bbox.min_lng)
        if area > MAX_AREA_DEG2:
            msg = "the area is too large for one download; choose a city or a smaller box"
            raise InvalidInput(msg)
        body = await self._fetch(build_query(bbox))
        try:
            elements = json.loads(body).get("elements")
        except (ValueError, AttributeError) as exc:
            raise OpenDataUnavailable("OpenStreetMap answered with unreadable data") from exc
        if not isinstance(elements, list) or not elements:
            raise OpenDataUnavailable("OpenStreetMap returned no places for this area")
        part = dest.with_name(dest.name + ".part")
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with part.open("w", encoding="utf-8") as out:
                for element in elements:
                    out.write(json.dumps(element, ensure_ascii=False) + "\n")
            part.replace(dest)
        except OSError as exc:
            msg = f"cannot write the downloaded file ({type(exc).__name__})"
            raise OpenDataUnavailable(msg) from exc
        finally:
            part.unlink(missing_ok=True)

    async def _fetch(self, query: str) -> bytes:
        client = self._client or httpx.AsyncClient(timeout=TIMEOUT_S)
        try:
            async with client.stream(
                "POST", self._endpoint, data={"data": query}, headers={"User-Agent": USER_AGENT}
            ) as response:
                if response.status_code != httpx.codes.OK:
                    msg = f"OpenStreetMap (Overpass) answered {response.status_code}; try later"
                    raise OpenDataUnavailable(msg)
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > self._max_bytes:
                        raise OpenDataUnavailable("the download is larger than the size limit")
                    chunks.append(chunk)
                return b"".join(chunks)
        except httpx.HTTPError as exc:
            msg = f"cannot reach OpenStreetMap ({type(exc).__name__})"
            raise OpenDataUnavailable(msg) from exc
        finally:
            if self._client is None:
                await client.aclose()
