"""Export files on disk: private temporary file plus atomic publish, checksum, names (07 §6.2).

A reader never sees a half-written file: rows go to a uniquely named ``<name>.<token>.part``,
which is flushed, synced, hashed and only then published onto the final name. Each attempt has
its own temporary file, so concurrent attempts never share one and an existing ``<name>.part``
is never touched. The temporary file is private (mode 0600, created ``O_EXCL | O_NOFOLLOW``);
the published file gets the permissions of a normally created file. Publishing without
overwrite is a no-clobber hard link, so of concurrent publishers exactly one wins. A stored
export is named after its content (``stored_name``), so the file under a name never changes.
"""

import asyncio
import contextlib
import errno
import hashlib
import os
import re
import stat
import tempfile
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Final

from leadatlas.domain import Exporter, ExportFile, ExportFormat, ExportId, ExportProfile, LeadView

EXTENSIONS: Final[dict[ExportFormat, str]] = {
    ExportFormat.CSV: "csv",
    ExportFormat.XLSX: "xlsx",
    ExportFormat.JSON: "ndjson",
}
MEDIA_TYPES: Final[dict[ExportFormat, str]] = {
    ExportFormat.CSV: "text/csv; charset=utf-8",
    ExportFormat.XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ExportFormat.JSON: "application/x-ndjson",
}
PART_SUFFIX: Final = ".part"
FILE_MODE: Final = 0o666
"""Mode a file is created with before the umask is applied (what ``open(name, "wb")`` uses)."""
_NO_HARDLINKS: Final = frozenset({errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV})
"""Errors that mean the filesystem does not support hard links (FAT, some network shares)."""
_EXCL_FLAGS: Final = os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
HASH_CHUNK_BYTES: Final = 1 << 20
"""Checksum read size: 1 MiB chunks (07 §6.2 step 4)."""
SLUG_MAX: Final = 40
DEFAULT_SLUG: Final = "leads"
_NOT_SLUG = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True, slots=True)
class ExportResult:
    """A finished export file; ``published`` is ``False`` when another file held the name."""

    rows: int
    size_bytes: int
    sha256: str
    published: bool = True


def dedup_key(task: str, export_id: ExportId) -> str:
    """The queue dedup key of the task that runs ``export_id`` (06 A7.3).

    ``task`` is that task's name. This package does not declare it: ``jobs`` does, and the
    composition root hands it over as ``ExportServiceDeps.task``.
    """
    return f"{task}:{export_id}"


def stored_name(record: ExportFile, sha256: str) -> str:
    """``<export_id>.<sha256>.<ext>``: built from the id, checksum and format, never user input.

    The checksum in the name means two deliveries of one export that wrote different bytes never
    publish onto the same file, so what a record points at always has the recorded checksum.
    """
    return f"{record.id}.{sha256}.{EXTENSIONS[record.fmt]}"


def slugify(text: str | None) -> str:
    """``text`` reduced to ``[a-z0-9-]``, at most 40 characters; ``leads`` when nothing is left."""
    slug = _NOT_SLUG.sub("-", (text or "").lower()).strip("-")[:SLUG_MAX].strip("-")
    return slug or DEFAULT_SLUG


def download_filename(
    job_name: str | None, created_at: datetime, profile: ExportProfile, extension: str
) -> str:
    """``leadatlas-<slug>-<YYYYMMDD-HHMM>-<profile>.<ext>``; nothing in it comes from file data."""
    stamp = created_at.strftime("%Y%m%d-%H%M")
    return f"leadatlas-{slugify(job_name)}-{stamp}-{profile.value}.{extension}"


def sha256_and_size(path: Path) -> tuple[str, int]:
    """Checksum and size by one sequential read in 1 MiB chunks (blocking)."""
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        while chunk := fh.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def open_temp(path: Path, *, hidden: bool) -> tuple[BinaryIO, Path]:
    """A new, private temporary file next to ``path`` (blocking).

    The name is unique per call (``<name>.<token>.part``, with a leading dot when ``hidden``),
    so concurrent attempts never share a file and an existing ``<name>.part`` is never touched.
    ``mkstemp`` creates it with mode 0600 and ``O_CREAT | O_EXCL | O_NOFOLLOW``.
    """
    prefix = ("." if hidden else "") + path.name + "."
    fd, name = tempfile.mkstemp(suffix=PART_SUFFIX, prefix=prefix, dir=path.parent)
    return os.fdopen(fd, "wb"), Path(name)


def created_file_mode(temp: Path) -> int:
    """The permission bits the process umask gives a new file next to ``temp`` (blocking).

    Python can only read the umask by setting it, which would race with files other threads
    create; so a throwaway file is created the normal way and its mode is read instead. It is
    named like a temporary file, so cleanup removes it if the process dies meanwhile.
    """
    fd, name = tempfile.mkstemp(
        dir=temp.parent, prefix=temp.name[: -len(PART_SUFFIX)] + ".", suffix=PART_SUFFIX
    )
    os.close(fd)
    probe = Path(name)
    probe.unlink()
    fd = os.open(name, _EXCL_FLAGS | os.O_WRONLY, FILE_MODE)
    try:
        return stat.S_IMODE(os.fstat(fd).st_mode)
    finally:
        os.close(fd)
        probe.unlink()


def seal(fh: BinaryIO, temp: Path) -> None:
    """Flush, fsync and close a finished temporary file (blocking).

    It was private while being written; it now gets the permissions of a normally created file,
    which the rename keeps.
    """
    fh.flush()
    # On the open file, not by name: a symlink swapped in at ``temp`` is never followed.
    os.fchmod(fh.fileno(), created_file_mode(temp))
    os.fsync(fh.fileno())
    fh.close()


def publish(temp: Path, path: Path, *, overwrite: bool) -> bool:
    """Move ``temp`` onto ``path`` (blocking); ``False`` when ``path`` is taken.

    With ``overwrite`` the rename replaces any file (``temp`` is then gone). Without it the file
    is hard-linked into place, which fails if ``path`` exists, so of two concurrent publishers
    exactly one wins and a file created after the pre-flight check is never clobbered. ``temp``
    is otherwise left where it is: the caller owns it and removes it afterwards
    (``write_export_file`` does, in every case).
    """
    if overwrite:
        temp.replace(path)
    elif not _link_or_claim(temp, path):
        return False
    _sync_dir(path.parent)
    return True


def _link_or_claim(temp: Path, path: Path) -> bool:
    try:
        os.link(temp, path)
    except FileExistsError:
        return False
    except OSError as exc:
        if exc.errno not in _NO_HARDLINKS:
            raise
        return _claim_then_replace(temp, path)
    return True


def _claim_then_replace(temp: Path, path: Path) -> bool:
    """Publish where hard links are not supported.

    The name is claimed by an exclusive create, so two publishers still cannot both win. Between
    the claim and the rename ``path`` exists but is empty; an export is recorded as ready only
    after publishing, so nothing serves the file from that moment.
    """
    try:
        os.close(os.open(path, _EXCL_FLAGS | os.O_WRONLY, 0o600))
    except FileExistsError:
        return False
    try:
        temp.replace(path)
    except BaseException:
        path.unlink(missing_ok=True)  # our empty claim, not a file of anyone else's
        raise
    return True


def _sync_dir(directory: Path) -> None:
    # Make the rename itself durable; not every platform can open a directory.
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        with contextlib.suppress(OSError):
            os.fsync(fd)
    finally:
        os.close(fd)


def discard(fh: BinaryIO | None, temp: Path | None) -> None:
    """Close and delete a temporary file (blocking; a missing file is fine)."""
    if fh is not None:
        with contextlib.suppress(OSError):
            fh.close()
    if temp is not None:
        temp.unlink(missing_ok=True)


async def write_export_file(  # noqa: PLR0913 - exporter inputs plus the publish options
    exporter: Exporter,
    path: Path,
    leads: AsyncIterator[LeadView],
    fmt: ExportFormat,
    profile: ExportProfile,
    *,
    overwrite: bool,
    hidden: bool = False,
    final_for: Callable[[str], Path] | None = None,
) -> ExportResult:
    """Export into a private temporary file, then publish it onto ``path``.

    The result describes the file this call wrote. With ``final_for`` the file is published onto
    ``final_for(sha256)`` instead, and ``path`` only names the temporary file. ``published`` is
    ``False`` when the final name was taken and ``overwrite`` was off. On any error nothing is
    left behind and an existing file is untouched.
    """
    fh: BinaryIO | None = None
    temp: Path | None = None
    try:
        # Not in a thread: a cancellation there would lose the new file's name and leave it behind.
        opened, tmp = open_temp(path, hidden=hidden)
        fh, temp = opened, tmp
        rows = await exporter.export(leads, fmt=fmt, profile=profile, dest=opened)
        await asyncio.to_thread(seal, opened, tmp)
        fh = None  # sealed, hence closed
        digest, size = await asyncio.to_thread(sha256_and_size, tmp)
        final = path if final_for is None else final_for(digest)
        published = await asyncio.to_thread(publish, tmp, final, overwrite=overwrite)
        result = ExportResult(rows=rows, size_bytes=size, sha256=digest, published=published)
    except BaseException:
        await asyncio.to_thread(discard, fh, temp)
        raise
    await asyncio.to_thread(discard, None, temp)  # unless a rename consumed it
    return result


async def write_export_to_path(  # noqa: PLR0913 - exporter inputs plus the overwrite decision
    exporter: Exporter,
    path: Path,
    leads: AsyncIterator[LeadView],
    fmt: ExportFormat,
    profile: ExportProfile,
    *,
    overwrite: bool,
) -> ExportResult:
    """CLI export (07 §6.4): write the user's ``path`` atomically; no ``export_file`` record.

    The temporary file is a hidden, uniquely named sibling, so a user's own ``<path>.part`` is
    never truncated or deleted. Without ``overwrite`` a file that appeared at ``path`` during the
    export is kept and ``FileExistsError`` is raised.
    """
    result = await write_export_file(
        exporter, path, leads, fmt, profile, overwrite=overwrite, hidden=True
    )
    if not result.published:
        raise FileExistsError(errno.EEXIST, "output file appeared during the export", str(path))
    return result
