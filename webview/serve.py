"""Local read-only lead page for LeadAtlas. Stopgap until the Phase 2 dashboard exists.

One long-lived process holding one database pool; every page is filtered and paged in SQL.
Listens on 127.0.0.1 only.
"""

import asyncio
import json
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Coroutine
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from pydantic import ValidationError

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)  # Settings reads .env from the working directory

from leadatlas.bootstrap import LeadBoard, open_lead_board  # noqa: E402
from leadatlas.domain import (  # noqa: E402
    LeadBoardQuery,
    Settings,
    suggest,
    understand_search,
)
from leadatlas.export import write_board_csv  # noqa: E402

ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
CSP = "default-src 'self'; img-src 'self' data: https://tile.openstreetmap.org https://server.arcgisonline.com https://tile.opentopomap.org; base-uri 'none'; form-action 'self'"
PORT = 8765
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
SCORE_EVERY_S = 30.0
CSV_TIMEOUT_S = 600.0
CSV_IN_MEMORY = 8 * 1024 * 1024
ASK_MAX = 200


class Backend:
    """Runs the async board on its own event loop for the threaded HTTP server."""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True).start()
        self._context = open_lead_board(Settings())
        self.board: LeadBoard = self.run(self._context.__aenter__())
        self._scored_at = 0.0
        self._lock = threading.Lock()

    def run[T](self, coro: Coroutine[object, object, T], timeout_s: float = 60) -> T:
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return future.result(timeout=timeout_s)
        finally:
            future.cancel()  # no effect once done; stops the query after a timeout

    def refresh_scores(self) -> None:
        """Score newly collected Google leads, at most every ``SCORE_EVERY_S``."""
        with self._lock:
            if time.monotonic() - self._scored_at >= SCORE_EVERY_S:
                self.run(self.board.score_google_leads())
                self._scored_at = time.monotonic()


class Handler(BaseHTTPRequestHandler):
    backend: Backend

    def do_GET(self) -> None:
        if self.headers.get("Host") not in HOSTS:  # no DNS rebinding
            self.send_error(403)
            return
        url = urlsplit(self.path)
        if url.path in ASSETS:
            name, kind = ASSETS[url.path]
            self._send(Path(__file__).with_name(name).read_bytes(), kind)
            return
        if url.path in {"/understand", "/suggest"}:
            self._read_line(url.path, url.query)
            return
        if url.path not in {"/data", "/categories", "/leads.csv"}:
            self.send_error(404)
            return
        try:
            query = LeadBoardQuery.model_validate(dict(parse_qsl(url.query)))
        except ValidationError:
            self.send_error(400, "bad filter")
            return
        try:
            self._api(url.path, query)
        except Exception as exc:  # boundary: the page shows that the data could not be read
            self.log_error("%r", exc)
            self.send_error(500, "cannot read the leads; is the database running?")

    def _read_line(self, path: str, query: str) -> None:
        """How one typed line reads as a search, or ways to finish it; text rules, no database."""
        line = dict(parse_qsl(query)).get("q", "")
        if len(line) > ASK_MAX:
            self.send_error(400, "search too long")
            return
        if path == "/suggest":
            body = json.dumps([s.model_dump() for s in suggest(line)]).encode()
        else:
            body = understand_search(line).model_dump_json().encode()
        self._send(body, "application/json")

    def _api(self, path: str, query: LeadBoardQuery) -> None:
        backend = self.backend
        if path == "/categories":
            body = json.dumps(backend.run(backend.board.categories())).encode()
            self._send(body, "application/json")
            return
        backend.refresh_scores()
        if path == "/leads.csv":
            self._send_csv(query)
        else:
            page = backend.run(backend.board.page(query))
            self._send(page.model_dump_json().encode(), "application/json")

    def _send_csv(self, query: LeadBoardQuery) -> None:
        """Every match, spooled to disk when large so the length is known before sending."""
        with tempfile.SpooledTemporaryFile(max_size=CSV_IN_MEMORY) as out:
            rows = write_board_csv(self.backend.board.stream(query), out)
            self.backend.run(rows, CSV_TIMEOUT_S)
            self._headers("text/csv; charset=utf-8", out.tell(), "leads.csv")
            out.seek(0)
            shutil.copyfileobj(out, self.wfile)

    def _headers(self, kind: str, length: int, filename: str | None = None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()

    def _send(self, body: bytes, kind: str) -> None:
        self._headers(kind, len(body))
        self.wfile.write(body)


if __name__ == "__main__":
    Handler.backend = Backend()
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
