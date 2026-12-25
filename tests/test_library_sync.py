from app import create_app
from db import connect, create_run, enqueue_detail_link, get_detail_links_for_run, mark_detail_link_completed, record_item, save_library_snapshot, save_library_error, get_library_snapshot
from library_sync import LibraryIndex, LibrarySync, _record, fetch_jellyfin, fetch_radarr
from scraper import DetailLink, ScrapedItem, ScrapeConfig, extract_detail_metadata


class Response:
    status_code = 200
    def __init__(self, data): self.data = data
    def json(self): return self.data


class Session:
    def __init__(self, handler): self.handler = handler
    def get(self, url, **kwargs):
        assert kwargs["allow_redirects"] is False
        return Response(self.handler(url, kwargs))


def test_read_only_jellyfin_pages_and_modern_auth():
    def handler(url, kwargs):
        assert url.endswith("/Items")
        assert kwargs["headers"] == {"Authorization": 'MediaBrowser Token="test"'}
        n = kwargs["params"]["StartIndex"]
        return {"Items": [{"Id":str(n), "Name":f"Film {n}", "ProductionYear":2024,
                "ProviderIds":{"Imdb":"tt123", "Tmdb":42}, "MediaStreams":[{"Type":"Video","Width":3840}]}],
                "TotalRecordCount":2}
    rows = fetch_jellyfin(Session(handler), "http://jellyfin:8096", "test")
    assert len(rows) == 2 and rows[0]["quality"] == "4K" and rows[0]["imdb"] == "tt123"


def test_radarr_queue_is_distinct_from_monitored_missing():
    def handler(url, kwargs):
        assert kwargs["headers"] == {"X-Api-Key":"test"}
        if url.endswith("/movie"):
            return [{"id":n, "title":str(n), "year":2024,"monitored":True,"hasFile":n==3} for n in (1,2,3)]
        return {"records":[{"movieId":1}], "totalRecords":1}
    rows = fetch_radarr(Session(handler), "http://radarr:7878", "test")
    assert [r["status"] for r in rows] == ["queued", "monitored", "radarr_file"]


def test_matching_provider_identity_fallback_and_ambiguity():
    rows = [_record("jellyfin", "a", "Local title", 2024, "tt123", 10, "available", "1080p"),
            _record("radarr", 2, "Same title", 2024, "tt456", 20, "queued"),
            _record("radarr", 3, "Same title", 2024, "tt789", 30, "monitored")]
    idx = LibraryIndex(rows, ready=True)
    assert idx.match("Different title", 2023, "tt123").status == "available"
    assert idx.match("Local title", 2024).basis == "title/year"
    assert idx.match("Local title", 2024, "tt999").status == "not_found"
    assert idx.match("Same title", 2024).status == "unknown"
    assert idx.match("Local title", "").status == "unknown"
    assert idx.match("Missing title", 2024).status == "not_found"
    assert LibraryIndex([], ready=False).match("Missing title", 2024).status == "unknown"


def test_integration_filters_and_stale_snapshot(tmp_path):
    database = str(tmp_path / "db.sqlite")
    app = create_app({"TESTING":True, "DATABASE":database, "SECRET_KEY":"test-secret",
                      "JELLYFIN_URL":"http://jellyfin:8096", "JELLYFIN_API_KEY":"secret",
                      "JELLYFIN_PUBLIC_URL":"http://server:8096", "RADARR_URL":"", "RADARR_API_KEY":""})
    client = app.test_client()
    source = "https://example.org"
    with connect(database) as conn:
        run = create_run(conn, ScrapeConfig(source))
        for i in range(7):
            detail = f"{source}/movie/{i}"
            enqueue_detail_link(conn, run, source, DetailLink(detail, f"Film {i}", "2024"))
            rec = get_detail_links_for_run(conn, run)[0]
            mark_detail_link_completed(conn, rec["id"], imdb="tt123" if i==0 else "")
            record_item(conn, run, ScrapedItem(source, detail, f"{source}/{i}.torrent", "torrent", f"Film {i}", "2024"))
        save_library_snapshot(conn, "jellyfin", [_record("jellyfin", "a", "Other title", 2024, "tt123", "", "available","1080p")])
    page = client.get("/items?library=available").get_data(as_text=True)
    assert "Film 0" in page and "In library" in page and "Film 1" not in page and "Open in Jellyfin" in page
    page = client.get("/items?library=hide_owned&per_page=5").get_data(as_text=True)
    assert "6 titles" in page and "library=hide_owned" in page and "Film 0" not in page
    assert "6 titles" in client.get("/items?library=not_found").get_data(as_text=True)
    assert client.post("/library/refresh").status_code == 403
    settings = client.get("/library").get_data(as_text=True)
    assert "Connected" in settings and "secret" not in settings
    with client.session_transaction() as sess:
        token = sess["library_csrf"]
    assert client.post("/library/refresh", data={"csrf_token":token}).status_code == 302
    with connect(database) as conn:
        save_library_error(conn, "jellyfin", "test failure")
    assert "0 titles" in client.get("/items?library=not_found").get_data(as_text=True)
    page = client.get("/items?library=available").get_data(as_text=True)
    assert "Film 0" in page and "stale" in page
    with connect(database) as conn:
        states, rows = get_library_snapshot(conn, ("jellyfin",))
        assert states[0]["count"] == 1 and len(rows) == 1


def test_provider_ids_from_movie_info_only():
    html = """<div id="movie-info"><a href="https://www.imdb.com/title/tt123/">IMDb</a>
    <a href="https://www.themoviedb.org/movie/456-sample">TMDB</a></div>
    <a href="https://imdb.com/title/tt999/">Other movie</a>"""
    meta = extract_detail_metadata(html, "https://example.org/movie")
    assert (meta.imdb, meta.tmdb) == ("tt123", "456")
