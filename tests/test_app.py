from xml.etree import ElementTree

from app import _load_env_file, _per_page_for_display, _server_config_from_env, create_app
from db import (
    connect,
    create_run,
    enqueue_detail_link,
    get_detail_links_for_run,
    get_run,
    init_db,
    mark_detail_link_completed,
    mark_detail_link_done,
    record_item,
)
from scraper import DetailLink, ScrapeConfig, ScrapedItem



def test_server_config_reads_env_file_without_overriding_existing_env(tmp_path, monkeypatch):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "APP_HOST=0.0.0.0\nAPP_PORT=5000\nAPP_DEBUG=true\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("APP_HOST", raising=False)
    monkeypatch.delenv("APP_DEBUG", raising=False)
    monkeypatch.setenv("APP_PORT", "7000")

    _load_env_file(env_path)
    config = _server_config_from_env()

    assert config == {"host": "0.0.0.0", "port": 7000, "debug": True}


def test_grid_display_uses_page_size_multiple_of_three():
    assert _per_page_for_display(25, "grid") == 24
    assert _per_page_for_display(100, "grid") == 99
    assert _per_page_for_display(5, "grid") == 6
    assert _per_page_for_display(25, "list") == 25


def test_stop_run_marks_non_active_run_stopping(tmp_path):
    database_path = tmp_path / "test.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(database_path)})
    client = app.test_client()

    with connect(str(database_path)) as conn:
        run_id = create_run(
            conn,
            ScrapeConfig(
                start_url="https://example.org/archive",
                pagination_template="?page={page}",
                page_start=1,
                page_end=2,
            ),
        )

    response = client.post(f"/runs/{run_id}/stop")

    assert response.status_code == 302
    with connect(str(database_path)) as conn:
        run = get_run(conn, run_id)
    assert run["status"] == "stopping"
    assert run["stop_requested_at"]


def test_stop_all_marks_non_active_runs_stopping(tmp_path):
    database_path = tmp_path / "test.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(database_path)})
    client = app.test_client()

    with connect(str(database_path)) as conn:
        first_run_id = create_run(conn, ScrapeConfig(start_url="https://example.org/one"))
        second_run_id = create_run(conn, ScrapeConfig(start_url="https://example.org/two"))

    response = client.post("/runs/stop-all")

    assert response.status_code == 302
    with connect(str(database_path)) as conn:
        first_run = get_run(conn, first_run_id)
        second_run = get_run(conn, second_run_id)
    assert first_run["status"] == "stopping"
    assert second_run["status"] == "stopping"
    assert first_run["stop_requested_at"]
    assert second_run["stop_requested_at"]


def test_crawl_form_allows_up_to_100_workers(tmp_path, monkeypatch):
    database_path = tmp_path / "test.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(database_path)})
    client = app.test_client()

    started = []

    def fake_start(run_id, config):
        started.append(config.worker_count)

    monkeypatch.setattr(app.extensions["crawl_jobs"], "start", fake_start)

    response = client.post(
        "/crawl",
        data={
            "start_url": "https://example.org/archive",
            "pagination_template": "",
            "page_start": "1",
            "page_end": "1",
            "max_detail_pages": "100",
            "delay_seconds": "0",
            "timeout_seconds": "20",
            "worker_count": "100",
        },
    )

    assert response.status_code == 302
    assert started == [100]


def test_crawl_form_rejects_more_than_100_workers(tmp_path):
    database_path = tmp_path / "test.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(database_path)})
    client = app.test_client()

    response = client.post(
        "/crawl",
        data={
            "start_url": "https://example.org/archive",
            "pagination_template": "",
            "page_start": "1",
            "page_end": "1",
            "max_detail_pages": "100",
            "delay_seconds": "0",
            "timeout_seconds": "20",
            "worker_count": "101",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Workers must be between 1 and 100." in response.data


def test_run_detail_page_loads_with_detail_queue(tmp_path):
    database_path = tmp_path / "test.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(database_path)})
    client = app.test_client()

    with connect(str(database_path)) as conn:
        run_id = create_run(conn, ScrapeConfig(start_url="https://example.org/archive"))

    response = client.get(f"/runs/{run_id}")

    assert response.status_code == 200
    assert b"Discovered detail links" in response.data
    assert b"Run maintenance" in response.data


def test_items_page_displays_catalog_metadata_and_downloads(tmp_path):
    database_path = tmp_path / "test.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(database_path)})
    client = app.test_client()

    with connect(str(database_path)) as conn:
        run_id = create_run(conn, ScrapeConfig(start_url="https://example.org/archive"))
        detail_url = "https://example.org/detail/one"
        enqueue_detail_link(
            conn,
            run_id,
            "https://example.org/archive",
            DetailLink(url=detail_url, title="Movie One", publication_year="2024"),
        )
        detail = get_detail_links_for_run(conn, run_id)[0]
        mark_detail_link_completed(
            conn,
            detail["id"],
            synopsis="This synopsis should be visible on the browse page.",
            poster_url="https://example.org/poster.jpg",
            poster_path="poster.jpg",
        )
        record_item(
            conn,
            run_id,
            ScrapedItem(
                source_url="https://example.org/archive",
                detail_url=detail_url,
                link_url="magnet:?xt=urn:btih:abc",
                link_type="magnet",
                name="Movie One",
                publication_year="2024",
                description="Generic details mention 4K availability\n\nLink text: Download 1080p",
            ),
        )
        record_item(
            conn,
            run_id,
            ScrapedItem(
                source_url="https://example.org/archive",
                detail_url=detail_url,
                link_url="https://example.org/movie.torrent",
                link_type="torrent",
                name="Movie One",
                publication_year="2024",
                description="Generic details mention 4K availability\n\nLink text: Download 720p",
            ),
        )
        conn.commit()

    response = client.get("/items?year=2024&sort=title_asc&display=grid")

    assert response.status_code == 200
    assert b"Movie One" in response.data
    assert b"2024" in response.data
    assert b"This synopsis should be visible on the browse page." in response.data
    assert b"/posters/poster.jpg" in response.data
    assert b"catalog-grid" in response.data
    assert b'class="active">Grid' in response.data
    assert b"per_page=24" in response.data
    assert b"Open 1080p magnet" in response.data
    assert b"Download 720p torrent" in response.data
    assert b'target="_blank"' in response.data


def test_movie_rss_feed_contains_radarr_compatible_releases(tmp_path):
    database_path = tmp_path / "test.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(database_path)})
    client = app.test_client()

    with connect(str(database_path)) as conn:
        run_id = create_run(conn, ScrapeConfig(start_url="https://example.org/archive"))
        record_item(
            conn,
            run_id,
            ScrapedItem(
                source_url="https://example.org/archive",
                detail_url="https://example.org/detail/one",
                link_url="magnet:?xt=urn:btih:abc123&xl=734003200",
                link_type="magnet",
                name="Movie One",
                publication_year="2024",
                description="Synopsis\n\nLink text: Download 1080p",
            ),
        )
        conn.commit()

    response = client.get("/rss/movies.xml")

    assert response.status_code == 200
    assert response.content_type == "application/rss+xml; charset=utf-8"
    root = ElementTree.fromstring(response.data)
    entry = root.find("./channel/item")
    assert entry is not None
    assert entry.findtext("title") == "Movie One (2024) 1080p"
    assert entry.findtext("guid") == "ABC123"
    assert entry.findtext("infohash") == "ABC123"
    assert entry.findtext("pubDate")
    assert entry.findtext("link") == "magnet:?xt=urn:btih:abc123&xl=734003200"
    enclosure = entry.find("enclosure")
    assert enclosure is not None
    assert enclosure.attrib == {
        "url": "magnet:?xt=urn:btih:abc123&xl=734003200",
        "length": "734003200",
        "type": "application/x-bittorrent",
    }


def test_retry_errors_requeues_failed_work_and_restarts_run(tmp_path, monkeypatch):
    database_path = tmp_path / "test.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(database_path)})
    client = app.test_client()
    started = []

    def fake_start(run_id, config):
        started.append((run_id, config.start_url))

    monkeypatch.setattr(app.extensions["crawl_jobs"], "start", fake_start)

    with connect(str(database_path)) as conn:
        run_id = create_run(conn, ScrapeConfig(start_url="https://example.org/archive"))
        conn.execute("UPDATE crawl_runs SET status = 'completed_with_errors' WHERE id = ?", (run_id,))
        enqueue_detail_link(
            conn,
            run_id,
            "https://example.org/archive",
            DetailLink(url="https://example.org/detail/one", title="Failed detail", publication_year="2024"),
        )
        detail = get_detail_links_for_run(conn, run_id)[0]
        mark_detail_link_done(conn, detail["id"], "failed", "Fetch failed")
        conn.commit()

    response = client.post(f"/runs/{run_id}/retry-errors")

    assert response.status_code == 302
    assert started == [(run_id, "https://example.org/archive")]
    with connect(str(database_path)) as conn:
        detail = get_detail_links_for_run(conn, run_id)[0]
    assert detail["status"] == "pending"
    assert detail["error"] == ""


def test_cleanup_marks_pending_work_cancelled(tmp_path):
    database_path = tmp_path / "test.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(database_path)})
    client = app.test_client()

    with connect(str(database_path)) as conn:
        run_id = create_run(conn, ScrapeConfig(start_url="https://example.org/archive"))
        conn.execute("UPDATE crawl_runs SET status = 'stopping' WHERE id = ?", (run_id,))
        enqueue_detail_link(
            conn,
            run_id,
            "https://example.org/archive",
            DetailLink(url="https://example.org/detail/one", title="Pending detail", publication_year="2024"),
        )
        conn.commit()

    response = client.post(f"/runs/{run_id}/cleanup")

    assert response.status_code == 302
    with connect(str(database_path)) as conn:
        run = get_run(conn, run_id)
        detail = get_detail_links_for_run(conn, run_id)[0]
    assert run["status"] == "cancelled"
    assert detail["status"] == "cancelled"

def test_numbered_pagination_window():
    from app import _pagination_links

    assert _pagination_links(1, 1) == []
    assert _pagination_links(1, 3) == [1, 2, 3]
    assert _pagination_links(1, 30) == [1, 2, 3, None, 30]
    assert _pagination_links(15, 30) == [1, None, 13, 14, 15, 16, 17, None, 30]
    assert _pagination_links(30, 30) == [1, None, 28, 29, 30]


def test_browse_page_number_links_preserve_filters(tmp_path):
    database_path = tmp_path / "test.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(database_path)})
    client = app.test_client()

    with connect(str(database_path)) as conn:
        run_id = create_run(conn, ScrapeConfig(start_url="https://example.org/archive"))
        for index in range(12):
            record_item(
                conn,
                run_id,
                ScrapedItem(
                    source_url="https://example.org/archive",
                    detail_url=f"https://example.org/detail/{index}",
                    link_url=f"magnet:?xt=urn:btih:{index:040x}",
                    link_type="magnet",
                    name=f"Movie {index}",
                    publication_year="2024",
                ),
            )
        conn.commit()

    result = client.get(
        "/items?year=2024&type=magnet&sort=title_asc&display=grid&per_page=6&page=1"
    )
    html = result.get_data(as_text=True)
    assert result.status_code == 200
    assert 'aria-label="Browse result pages"' in html
    assert 'aria-current="page">1</span>' in html
    assert "Page 1 of 2" in html
    assert "page=2" in html
    assert "year=2024" in html
    assert "type=magnet" in html
    assert "display=grid" in html
    assert "sort=title_asc" in html

    out_of_range = client.get("/items?display=grid&per_page=6&page=999")
    assert out_of_range.status_code == 302
    assert "page=2" in out_of_range.headers["Location"]


def test_existing_saved_synopsis_hides_redundant_heading_on_catalog_and_detail(tmp_path):
    database_path = tmp_path / "test.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(database_path)})
    client = app.test_client()

    with connect(str(database_path)) as conn:
        run_id = create_run(conn, ScrapeConfig(start_url="https://example.org/archive"))
        detail_url = "https://example.org/detail/skate-to-hell"
        enqueue_detail_link(
            conn, run_id, "https://example.org/archive",
            DetailLink(url=detail_url, title="Skate to Hell", publication_year="2026"),
        )
        detail = get_detail_links_for_run(conn, run_id)[0]
        mark_detail_link_completed(
            conn,
            detail["id"],
            synopsis="Skate to Hell Synopsis\nA roller derby team faces unexpected trouble.",
        )
        record_item(
            conn,
            run_id,
            ScrapedItem(
                source_url="https://example.org/archive",
                detail_url=detail_url,
                link_url="magnet:?xt=urn:btih:0123456789abcdef",
                link_type="magnet",
                name="Skate to Hell",
                publication_year="2026",
            ),
        )
        item_id = conn.execute("SELECT id FROM items ORDER BY id DESC LIMIT 1").fetchone()[0]
        conn.commit()

    for url in ("/items", f"/items/{item_id}"):
        response = client.get(url)
        assert response.status_code == 200
        assert b"A roller derby team faces unexpected trouble." in response.data
        assert b"Skate to Hell Synopsis" not in response.data
        assert b"<h2>Synopsis</h2>" not in response.data


def test_actor_filter_and_cast_links_survive_recrawl_and_pagination(tmp_path):
    database_path = tmp_path / "test.sqlite"
    app = create_app({"TESTING": True, "DATABASE": str(database_path)})
    client = app.test_client()
    source = "https://example.org/archive"
    with connect(str(database_path)) as conn:
        run = create_run(conn, ScrapeConfig(start_url=source))
        for n in range(7):
            detail_url = f"https://example.org/movie/{n}"
            enqueue_detail_link(conn, run, source, DetailLink(detail_url, f"Film {n}", "2024"))
            detail = next(d for d in get_detail_links_for_run(conn, run) if d["detail_url"] == detail_url)
            cast = ("Renée O'Neil", "Alex Example") if n < 6 else ("Other Actor",)
            mark_detail_link_completed(conn, detail["id"], cast=cast)
            record_item(conn, run, ScrapedItem(source, detail_url, f"https://example.org/{n}.torrent",
                        "torrent", f"Film {n}", "2024"))
        # Existing cast survives a later scan with missing credits.
        mark_detail_link_completed(conn, detail["id"])
        second_run = create_run(conn, ScrapeConfig(start_url=source))
        enqueue_detail_link(conn, second_run, source, DetailLink("https://example.org/movie/0", "Film 0", "2024"))
        detail = get_detail_links_for_run(conn, second_run)[0]
        mark_detail_link_completed(conn, detail["id"])
        conn.commit()
        item_id = conn.execute("SELECT id FROM items WHERE detail_url = ?", ("https://example.org/movie/0",)).fetchone()[0]

    result = client.get("/items", query_string={"actor": "RENÉE", "year": "2024", "per_page": 5})
    assert result.status_code == 200
    assert "6 titles" in result.get_data(as_text=True)
    assert "Film 6" not in result.get_data(as_text=True)
    assert "actor=REN%C3%89E" in result.get_data(as_text=True)
    second = client.get("/items", query_string={"actor": "RENÉE", "per_page": 5, "page": 2})
    assert "Film 0" in second.get_data(as_text=True)
    assert "6 titles" in client.get("/items", query_string={"q": "renée"}).get_data(as_text=True)
    assert "0 titles" in client.get("/items", query_string={"actor": "%"}).get_data(as_text=True)
    assert "0 titles" in client.get("/items", query_string={"actor": "Renée", "year": "1999"}).get_data(as_text=True)
    detail = client.get(f"/items/{item_id}").get_data(as_text=True)
    assert "Renée O&#39;Neil" in detail
    assert "actor=Ren%C3%A9e" in detail
