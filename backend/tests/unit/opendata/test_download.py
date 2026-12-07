import asyncio
import os
import sys
from pathlib import Path

import pytest

from leadatlas.domain import BBox, InvalidInput, OpenDataUnavailable
from leadatlas.opendata import OvertureDownloader, file_slug

BOX = BBox(min_lat=23.7, min_lng=90.3, max_lat=23.8, max_lng=90.4)
WRITE = "import sys,pathlib; a=sys.argv; o=pathlib.Path(a[a.index('-o')+1]); "


def tool(body: str, timeout_s: float = 30.0) -> OvertureDownloader:
    """A downloader whose client is a small Python program."""
    return OvertureDownloader((sys.executable, "-c", WRITE + body), timeout_s)


def read(path: Path) -> str:
    return path.read_text()


def contents(folder: Path) -> list[Path]:
    return list(folder.iterdir())


async def test_publishes_the_file_with_the_box_in_lng_lat_order(tmp_path: Path) -> None:
    dest = tmp_path / "data" / "d.geojsonseq"
    await tool("o.write_text(' '.join(a)); pathlib.Path(str(o)+'.state').write_text('x')").download(
        BOX, dest
    )
    assert "--bbox=90.3,23.7,90.4,23.8" in read(dest)
    assert contents(dest.parent) == [dest]


@pytest.mark.parametrize("body", ["o.write_text('half'); sys.exit(3)", "o.write_text('')", "pass"])
async def test_failure_keeps_the_old_file(tmp_path: Path, body: str) -> None:
    dest = tmp_path / "d.geojsonseq"
    dest.write_text("old")
    with pytest.raises(OpenDataUnavailable):
        await tool(body).download(BOX, dest)
    assert read(dest) == "old"
    assert contents(tmp_path) == [dest]


async def test_timeout_and_missing_tool(tmp_path: Path) -> None:
    with pytest.raises(OpenDataUnavailable, match="timed out"):
        await tool("import time; time.sleep(60)", timeout_s=0.2).download(BOX, tmp_path / "d")
    with pytest.raises(OpenDataUnavailable, match="uv"):
        await OvertureDownloader((str(tmp_path / "no-such-tool"),)).download(BOX, tmp_path / "d")


async def test_a_country_sized_box_is_refused(tmp_path: Path) -> None:
    box = BBox(min_lat=20.0, min_lng=88.0, max_lat=26.0, max_lng=92.0)
    with pytest.raises(InvalidInput):
        await tool("pass").download(box, tmp_path / "d")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def test_timeout_also_kills_what_the_tool_started(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    spawn = (
        "import subprocess,time; "
        "c=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
        f"pathlib.Path({str(pid_file)!r}).write_text(str(c.pid)); time.sleep(60)"
    )
    with pytest.raises(OpenDataUnavailable, match="timed out"):
        await tool(spawn, timeout_s=3.0).download(BOX, tmp_path / "d")
    pid = int(read(pid_file))
    try:
        for _ in range(100):
            if not alive(pid):
                break
            await asyncio.sleep(0.05)
        assert not alive(pid)
    finally:
        if alive(pid):
            os.kill(pid, 9)


@pytest.mark.parametrize("after", ["time.sleep(60)", "pass"])
async def test_a_download_over_the_size_cap_is_refused(tmp_path: Path, after: str) -> None:
    body = f"import time; o.write_text('x'*100); {after}"
    downloader = OvertureDownloader((sys.executable, "-c", WRITE + body), 30.0, max_bytes=10)
    with pytest.raises(OpenDataUnavailable, match="size limit"):
        await downloader.download(BOX, tmp_path / "d")
    assert contents(tmp_path) == []


async def test_the_tool_does_not_inherit_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LEADATLAS_SECRET_KEY", "not-for-the-tool")
    monkeypatch.setenv("SOME_OTHER_TOKEN", "nor-this")
    dest = tmp_path / "d"
    await tool("import os; o.write_text(' '.join(os.environ))").download(BOX, dest)
    names = read(dest).split()
    assert "PATH" in names
    assert not [n for n in names if n.startswith("LEADATLAS_") or n == "SOME_OTHER_TOKEN"]


async def test_a_long_city_name_gives_a_usable_file_name(tmp_path: Path) -> None:
    slug = file_slug("\u09a2\u09be\u0995\u09be " * 80 + "bd")
    assert len(slug.encode()) < 150
    assert slug != file_slug("\u09a2\u09be\u0995\u09be " * 81 + "bd")
    assert file_slug("dhaka bd") == "dhaka-bd"
    await tool("o.write_text('x')").download(BOX, tmp_path / f"{slug}.geojsonseq")


async def test_an_unwritable_destination_is_a_domain_error(tmp_path: Path) -> None:
    with pytest.raises(OpenDataUnavailable, match="cannot write"):
        await tool("o.write_text('x')").download(BOX, tmp_path / ("n" * 400))
