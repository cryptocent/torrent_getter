"""Read-only Jellyfin/Radarr movie catalogue snapshots, with local matching."""
from __future__ import annotations

import re
import threading
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests


def title_key(value):
    return " ".join("".join(c if c.isalnum() else " " for c in unicodedata.normalize("NFKC", str(value or "")).casefold()).split())


def imdb_key(value):
    value = str(value or "").lower()
    return value if re.fullmatch(r"tt\d+", value) else ""


def tmdb_key(value):
    value = str(value or "")
    return value if value.isdigit() and int(value) > 0 else ""


def year_key(value):
    value = str(value or "")
    return value if re.fullmatch(r"\d{4}", value) else ""


def _get(session, base, path, headers, params=None):
    parsed = urlsplit(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Invalid server URL")
    response = session.get(base.rstrip("/") + path, headers=headers, params=params,
                           timeout=(5, 30), allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f"HTTP {response.status_code}")
    return response.json()


def _pages(fetch, rows_key, count_key, first, step):
    """Refuse truncated or inconsistent snapshots rather than publish false negatives."""
    rows = []
    index = first
    for _ in range(10000):
        data = fetch(index)
        page = data[rows_key]
        total = data[count_key]
        if not isinstance(page, list) or not isinstance(total, int) or total < 0:
            raise ValueError("Invalid page")
        rows.extend(page)
        if len(rows) == total:
            return rows
        if len(rows) > total:
            raise ValueError("Inconsistent page total")
        if not page:
            raise ValueError("Incomplete page")
        index += step if first == 1 else len(page)
    raise ValueError("Too many pages")


def _resolution(streams):
    widths = [s.get("Width") or 0 for s in streams if s.get("Type") == "Video"]
    width = max(widths, default=0)
    return "4K" if width >= 3800 else "1080p" if width >= 1800 else "720p" if width >= 1200 else "SD" if width else ""


def _record(source, id_, title, year, imdb, tmdb, status, quality="", original=""):
    return dict(source=source, source_id=str(id_), title=str(title), title_key=title_key(title),
                original_key=title_key(original), year=year_key(year), imdb=imdb_key(imdb),
                tmdb=tmdb_key(tmdb), status=status, quality=str(quality or ""))


def fetch_jellyfin(session, base, key):
    headers = {"Authorization": f'MediaBrowser Token="{key}"'}
    def fetch(index):
        return _get(session, base, "/Items", headers, {"Recursive":"true",
            "IncludeItemTypes":"Movie", "Fields":"ProviderIds,MediaStreams,OriginalTitle",
            "StartIndex":index, "Limit":500, "EnableTotalRecordCount":"true"})
    movies = _pages(fetch, "Items", "TotalRecordCount", 0, 500)
    result = []
    for movie in movies:
        if movie.get("IsVirtualItem") or movie.get("LocationType") == "Virtual":
            continue
        ids = {k.lower(): v for k, v in (movie.get("ProviderIds") or {}).items()}
        result.append(_record("jellyfin", movie["Id"], movie["Name"], movie.get("ProductionYear"),
                              ids.get("imdb"), ids.get("tmdb"), "available",
                              _resolution(movie.get("MediaStreams") or []), movie.get("OriginalTitle")))
    return result


def fetch_radarr(session, base, key):
    headers = {"X-Api-Key": key}
    movies = _get(session, base, "/api/v3/movie", headers)
    if not isinstance(movies, list):
        raise ValueError("Invalid movie list")
    queue = _pages(lambda page: _get(session, base, "/api/v3/queue", headers,
                    {"page":page, "pageSize":100}), "records", "totalRecords", 1, 1)
    queued_ids = {str(row.get("movieId")) for row in queue if row.get("movieId") is not None}
    result = []
    for movie in movies:
        status = "radarr_file" if movie.get("hasFile") else "queued" if str(movie["id"]) in queued_ids else "monitored" if movie.get("monitored") else "tracked"
        quality = (((movie.get("movieFile") or {}).get("quality") or {}).get("quality") or {}).get("name", "")
        result.append(_record("radarr", movie["id"], movie["title"], movie.get("year"),
                              movie.get("imdbId"), movie.get("tmdbId"), status, quality,
                              movie.get("originalTitle")))
    return result


@dataclass
class LibraryMatch:
    status: str
    quality: str = ""
    jellyfin_id: str = ""
    basis: str = ""


class LibraryIndex:
    """Index full snapshots once per browse request. No network calls from SQL."""
    def __init__(self, rows, ready=False):
        self.ready = ready
        self.by_imdb = {}
        self.by_tmdb = {}
        self.by_title = {}
        for raw in rows:
            row = dict(raw)
            for mapping, key in ((self.by_imdb, row["imdb"]), (self.by_tmdb, row["tmdb"])):
                if key:
                    mapping.setdefault(key, []).append(row)
            for key in {row["title_key"], row["original_key"]} - {""}:
                if row["year"]:
                    self.by_title.setdefault((key, row["year"]), []).append(row)

    def match(self, title, year, imdb="", tmdb=""):
        imdb, tmdb = imdb_key(imdb), tmdb_key(tmdb)
        def compatible(row):
            return not (imdb and row["imdb"] and imdb != row["imdb"] or
                        tmdb and row["tmdb"] and tmdb != row["tmdb"])
        exact = [r for r in self.by_imdb.get(imdb, []) + self.by_tmdb.get(tmdb, []) if compatible(r)]
        fallback = [r for r in self.by_title.get((title_key(title), year_key(year)), []) if compatible(r)]
        candidates = exact or fallback
        # Ambiguous title/year with conflicting identities: do not guess.
        if not exact and (len({r["imdb"] for r in candidates if r["imdb"]}) > 1 or
                          len({r["tmdb"] for r in candidates if r["tmdb"]}) > 1):
            return LibraryMatch("unknown")
        if not candidates:
            return LibraryMatch("not_found" if self.ready and (imdb or tmdb or (title_key(title) and year_key(year))) else "unknown")
        priority = {"available":0, "radarr_file":1, "queued":2, "monitored":3, "tracked":4}
        best = min(candidates, key=lambda r: priority[r["status"]])
        return LibraryMatch(best["status"], best["quality"],
                            best["source_id"] if best["source"] == "jellyfin" else "",
                            "provider ID" if exact else "title/year")


class LibrarySync:
    def __init__(self, database, sources, interval=900):
        self.database = database
        self.sources = sources
        self.interval = max(60, int(interval))
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.wake = threading.Event()

    def refresh(self):
        from db import connect, save_library_snapshot, save_library_error
        if not self.lock.acquire(blocking=False):
            return
        try:
            for source, (url, key) in self.sources.items():
                try:
                    with requests.Session() as session:
                        session.trust_env = False
                        rows = (fetch_jellyfin if source == "jellyfin" else fetch_radarr)(session, url, key)
                    with connect(self.database) as conn:
                        save_library_snapshot(conn, source, rows)
                except Exception:
                    # Do not expose credentials, URLs, or returned server data in errors.
                    with connect(self.database) as conn:
                        save_library_error(conn, source, "Connection or incomplete response; check server URL and API key.")
        finally:
            self.lock.release()

    def start(self):
        if not self.sources:
            return
        def loop():
            while not self.stop.is_set():
                self.refresh()
                self.wake.wait(self.interval)
                self.wake.clear()
        threading.Thread(target=loop, daemon=True, name="library-sync").start()

    def request_refresh(self):
        self.wake.set()

    def index(self, conn):
        from db import get_library_snapshot
        states, rows = get_library_snapshot(conn, tuple(self.sources))
        now = datetime.now(timezone.utc)
        def fresh(state):
            try:
                return not state["error"] and (now - datetime.fromisoformat(state["last_success"])).total_seconds() <= self.interval * 2
            except (ValueError, TypeError):
                return False
        for state in states:
            state["fresh"] = fresh(state)
        # Cached positives stay visible with a stale warning. Absence requires a
        # successful recent scan of Jellyfin and every configured provider.
        ready = "jellyfin" in self.sources and all(state["fresh"] for state in states)
        return LibraryIndex(rows, ready=ready), states
