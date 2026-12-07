"""Download Overture places for a bounding box with the official client (MIT), run as a tool.

The client is run through ``uvx`` at a pinned version, so its heavy dependencies stay out of the
project. It gets a minimal environment (never the ``LEADATLAS_*`` secrets) and its own process
group, which is killed as a whole. The file is published only when the download finished.
"""

import asyncio
import contextlib
import hashlib
import os
import signal
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from leadatlas.domain import BBox, InvalidInput, OpenDataUnavailable

CLIENT: Final = "overturemaps==2.1.1"
TIMEOUT_S: Final = 900.0
MAX_AREA_DEG2: Final = 1.0
"""About a large metro area; a whole country would be many gigabytes."""

MAX_BYTES: Final = 2 * 1024**3
"""Far above a metro area's places as GeoJSON; a larger file means something went wrong."""

POLL_S: Final = 0.5
"""How often the size of the growing file is checked."""

MAX_SLUG_BYTES: Final = 100
"""Leaves room for the suffixes inside the usual 255-byte file name limit."""

CHILD_ENV: Final = frozenset(
    {
        "PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE",
        "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
        "SSL_CERT_FILE", "SSL_CERT_DIR", "XDG_CACHE_HOME", "XDG_DATA_HOME",
        "UV_CACHE_DIR", "UV_TOOL_DIR", "UV_PYTHON_INSTALL_DIR", "UV_OFFLINE",
    }
)  # fmt: skip
"""The only variables the client inherits."""


def file_slug(label: str) -> str:
    """A file name stem for ``label``; a long one is cut and told apart by a digest."""
    slug = "".join(c if c.isalnum() else "-" for c in label).strip("-")
    raw = slug.encode("utf-8", "replace")
    if len(raw) <= MAX_SLUG_BYTES:
        return slug
    digest = hashlib.sha256(label.encode("utf-8", "replace")).hexdigest()[:12]
    return f"{raw[:MAX_SLUG_BYTES].decode('utf-8', 'ignore')}-{digest}"


def _child_env(source: Mapping[str, str]) -> dict[str, str]:
    return {name: value for name, value in source.items() if name in CHILD_ENV}


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


class OvertureDownloader:
    """Runs ``overturemaps download``; ``command`` is replaceable in tests."""

    def __init__(
        self, command: Sequence[str] = ("uvx", "--from", CLIENT, "overturemaps"),
        timeout_s: float = TIMEOUT_S, max_bytes: int = MAX_BYTES,
    ) -> None:  # fmt: skip
        self._command = tuple(command)
        self._timeout_s = timeout_s
        self._max_bytes = max_bytes

    async def download(self, bbox: BBox, dest: Path) -> None:
        """Write the places inside ``bbox`` to ``dest``; the old file survives a failure."""
        area = (bbox.max_lat - bbox.min_lat) * (bbox.max_lng - bbox.min_lng)
        if area > MAX_AREA_DEG2:
            msg = "the area is too large for one download; choose a city or a smaller box"
            raise InvalidInput(msg)
        part = dest.with_name(dest.name + ".part")
        box = f"{bbox.min_lng},{bbox.min_lat},{bbox.max_lng},{bbox.max_lat}"
        args = ("download", f"--bbox={box}", "-f", "geojsonseq", "-t", "place", "-o", str(part))
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            await self._run(args, part)
            if _size(part) == 0:
                raise OpenDataUnavailable("the download produced no data")
            part.replace(dest)
        except OSError as exc:
            msg = f"cannot write the downloaded file ({type(exc).__name__})"
            raise OpenDataUnavailable(msg) from exc
        finally:
            for leftover in (part, part.with_name(part.name + ".state")):  # client's note
                with contextlib.suppress(OSError):
                    leftover.unlink()

    async def _run(self, args: tuple[str, ...], part: Path) -> None:
        try:
            process = await asyncio.create_subprocess_exec(
                *self._command, *args,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                env=_child_env(os.environ), start_new_session=True,
            )  # fmt: skip
        except OSError as exc:
            msg = "cannot start the Overture download tool; is `uv` installed?"
            raise OpenDataUnavailable(msg) from exc
        exited = asyncio.ensure_future(process.wait())
        try:
            async with asyncio.timeout(self._timeout_s):
                while not exited.done():
                    await asyncio.wait({exited}, timeout=POLL_S)
                    if _size(part) > self._max_bytes:
                        raise OpenDataUnavailable("the download is larger than the size limit")
        except TimeoutError as exc:
            raise OpenDataUnavailable("the Overture download timed out") from exc
        finally:
            # The group, not the child: ``uvx`` starts the real client as its own child.
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            code = await exited
        if code != 0:
            raise OpenDataUnavailable(f"the Overture download failed (exit {code})")
