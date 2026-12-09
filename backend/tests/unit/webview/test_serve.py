"""The stopgap web page's CSV download over HTTP, on an ephemeral port with a fake board."""

import asyncio
import importlib.util
import json
import threading
from collections.abc import AsyncIterator, Coroutine, Sequence
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from urllib.parse import quote

import pytest

from leadatlas.domain import LeadBoardQuery, LeadBoardRow, LeadSourceFilter

SERVE = Path(__file__).parents[4] / "webview" / "serve.py"
ROWS = 20_500


class FakeBoard:
    async def stream(self, _query: LeadBoardQuery) -> AsyncIterator[Sequence[LeadBoardRow]]:
        for start in range(0, ROWS, 500):
            yield [
                LeadBoardRow(source=LeadSourceFilter.GOOGLE, key=str(i), name=f"n{i}")
                for i in range(start, start + 500)
            ]


class FakeBackend:
    board = FakeBoard()

    def run[T](self, coro: Coroutine[object, object, T], _timeout_s: float = 60) -> T:
        return asyncio.run(coro)


def load(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.chdir(Path.cwd())  # the module changes directory on import; undone afterwards
    spec = importlib.util.spec_from_file_location("webview_serve", SERVE)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_csv_download_is_not_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    serve = load(monkeypatch)
    serve.Handler.backend = FakeBackend()
    serve.Handler.log_message = lambda *_: None
    monkeypatch.setattr(FakeBackend, "refresh_scores", lambda _: None, raising=False)
    with ThreadingHTTPServer(("127.0.0.1", 0), serve.Handler) as server:
        host = f"127.0.0.1:{server.server_address[1]}"
        monkeypatch.setattr(serve, "HOSTS", {host})
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = HTTPConnection(host, timeout=30)
        try:
            connection.request("GET", "/leads.csv")
            response = connection.getresponse()
            body = response.read()
        finally:
            connection.close()
            server.shutdown()
            thread.join()
    assert response.status == 200
    assert int(response.headers["Content-Length"]) == len(body)
    assert len(body.decode("utf-8-sig").splitlines()) == ROWS + 1


def get(monkeypatch: pytest.MonkeyPatch, path: str) -> tuple[int, bytes]:
    serve = load(monkeypatch)
    serve.Handler.backend = FakeBackend()
    serve.Handler.log_message = lambda *_: None
    with ThreadingHTTPServer(("127.0.0.1", 0), serve.Handler) as server:
        host = f"127.0.0.1:{server.server_address[1]}"
        monkeypatch.setattr(serve, "HOSTS", {host})
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = HTTPConnection(host, timeout=30)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()
            server.shutdown()
            thread.join()


def test_understand_reads_a_typed_line_without_the_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    line = quote("গুলশানে resturant jader website nai")
    status, body = get(monkeypatch, f"/understand?q={line}")
    assert status == 200
    intent = json.loads(body)
    assert intent["areas"] == ["gulshan"]
    assert intent["has_website"] is False
    assert [u["part"] for u in intent["understood"]] == ["kind", "area", "website"]


def test_understand_refuses_a_very_long_line(monkeypatch: pytest.MonkeyPatch) -> None:
    status, _ = get(monkeypatch, "/understand?q=" + "a" * 201)
    assert status == 400


def test_suggest_finishes_the_last_word_without_the_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    status, body = get(monkeypatch, "/suggest?q=" + quote("pharmacy in gul"))
    assert status == 200
    first = json.loads(body)[0]
    assert first == {"label": "Gulshan", "kind": "area", "line": "pharmacy in Gulshan "}


def test_suggest_refuses_a_very_long_line(monkeypatch: pytest.MonkeyPatch) -> None:
    status, _ = get(monkeypatch, "/suggest?q=" + "a" * 201)
    assert status == 400
