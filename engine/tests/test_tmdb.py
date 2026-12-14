import io
import urllib.error

import duckdb
import pytest

from engine import tmdb

MOVIE_RESPONSES = {
    "/find/tt01": {"movie_results": [{"id": 11}], "tv_results": []},
    "/movie/11": {
        "belongs_to_collection": {"id": 900, "name": "Saga Collection"},
        "keywords": {"keywords": [{"id": 1, "name": "neo-noir"}, {"id": 2, "name": "heist"}]},
    },
    "/find/tt02": {"movie_results": [], "tv_results": [{"id": 22}]},
    "/tv/22": {"keywords": {"results": [{"id": 3, "name": "small town"}]}},
    "/find/tt03": {"movie_results": [], "tv_results": []},
}


def fake_fetch(responses=MOVIE_RESPONSES, fail=frozenset(), error=urllib.error.URLError("boom")):
    calls = []

    def fetch(path, params):
        calls.append(path)
        if path in fail:
            raise error
        return responses[path]

    fetch.calls = calls
    return fetch


@pytest.fixture
def con():
    with duckdb.connect() as connection:
        connection.execute("CREATE TABLE titles (title_id VARCHAR, kind VARCHAR, num_votes INTEGER)")
        connection.executemany(
            "INSERT INTO titles VALUES (?, ?, ?)",
            [("tt01", "movie", 300), ("tt02", "series", 200), ("tt03", "movie", 100)],
        )
        yield connection


def test_fetch_details_reads_movie_keywords_and_collection():
    details = tmdb.fetch_details(fake_fetch(), "tt01", "movie")
    assert details == tmdb.TitleDetails("tt01", 11, 900, "Saga Collection", [(1, "neo-noir"), (2, "heist")])


def test_fetch_details_reads_series_keywords():
    details = tmdb.fetch_details(fake_fetch(), "tt02", "series")
    assert details == tmdb.TitleDetails("tt02", 22, None, None, [(3, "small town")])


def test_fetch_details_handles_unknown_titles():
    assert tmdb.fetch_details(fake_fetch(), "tt03", "movie") == tmdb.TitleDetails("tt03", None)


def test_enrich_stores_titles_and_keywords(con):
    counts = tmdb.enrich(con, fake_fetch(), workers=2, log=lambda message: None)

    assert counts == {"saved": 3, "failed": 0}
    assert con.execute("SELECT * FROM tmdb_titles ORDER BY title_id").fetchall() == [
        ("tt01", 11, 900, "Saga Collection"),
        ("tt02", 22, None, None),
        ("tt03", None, None, None),
    ]
    assert con.execute("SELECT * FROM tmdb_keywords ORDER BY keyword_id").fetchall() == [
        ("tt01", 1, "neo-noir"),
        ("tt01", 2, "heist"),
        ("tt02", 3, "small town"),
    ]


def test_enrich_resumes_and_retries_failures(con):
    first = tmdb.enrich(con, fake_fetch(fail={"/find/tt02"}), workers=2, log=lambda message: None)
    assert first == {"saved": 2, "failed": 1}

    fetch = fake_fetch()
    second = tmdb.enrich(con, fetch, workers=2, log=lambda message: None)
    assert second == {"saved": 1, "failed": 0}
    assert fetch.calls == ["/find/tt02", "/tv/22"]


def test_enrich_counts_connection_resets_as_failures(con):
    fetch = fake_fetch(fail={"/movie/11"}, error=ConnectionResetError(54, "reset by peer"))
    counts = tmdb.enrich(con, fetch, workers=2, log=lambda message: None)
    assert counts == {"saved": 2, "failed": 1}


def test_enrich_respects_limit_in_vote_order(con):
    tmdb.enrich(con, fake_fetch(), limit=1, log=lambda message: None)
    assert con.execute("SELECT title_id FROM tmdb_titles").fetchall() == [("tt01",)]


def test_save_replaces_a_title_without_duplicate_keywords(con):
    tmdb.create_tables(con)
    tmdb.save(con, [tmdb.TitleDetails("tt01", 11, None, None, [(1, "one")])])
    tmdb.save(con, [tmdb.TitleDetails("tt01", 11, None, None, [(2, "two")])])
    assert con.execute("SELECT * FROM tmdb_titles").fetchall() == [("tt01", 11, None, None)]
    assert con.execute("SELECT * FROM tmdb_keywords ORDER BY keyword_id").fetchall() == [("tt01", 2, "two")]


def test_make_fetch_retries_rate_limits(monkeypatch):
    attempts = []

    def urlopen(request, timeout):
        attempts.append(request.full_url)
        if len(attempts) < 3:
            raise urllib.error.HTTPError(request.full_url, 429, "slow down", {"Retry-After": "0"}, None)
        return io.BytesIO(b'{"ok": true}')

    monkeypatch.setattr(tmdb.urllib.request, "urlopen", urlopen)
    fetch = tmdb.make_fetch("plain-v3-key")

    assert fetch("/find/tt01", {"external_source": "imdb_id"}) == {"ok": True}
    assert len(attempts) == 3
    assert "api_key=plain-v3-key" in attempts[0]


def test_make_fetch_sends_v4_tokens_as_bearer(monkeypatch):
    seen = {}

    def urlopen(request, timeout):
        seen["auth"] = request.get_header("Authorization")
        seen["url"] = request.full_url
        return io.BytesIO(b"{}")

    monkeypatch.setattr(tmdb.urllib.request, "urlopen", urlopen)
    tmdb.make_fetch("header.payload.signature")("/movie/1", {})

    assert seen["auth"] == "Bearer header.payload.signature"
    assert "api_key" not in seen["url"]


def test_fetch_recommendations_maps_to_imdb_ids_and_falls_back_to_similar(con):
    con.execute("CREATE TABLE tmdb_titles (title_id VARCHAR, tmdb_id INTEGER, collection_id INTEGER, collection_name VARCHAR)")
    con.executemany("INSERT INTO tmdb_titles VALUES (?, ?, NULL, NULL)", [("tt01", 11), ("tt02", 22), ("tt03", 33)])
    responses = {
        "/movie/11/recommendations": {"results": [{"id": 33}, {"id": 999}]},
        "/tv/22/recommendations": {"results": []},
        "/tv/22/similar": {"results": [{"id": 22}]},
    }
    fetch = fake_fetch(responses)

    assert tmdb.fetch_recommendations(con, fetch, ["tt01", "tt02"], workers=1) == 2
    assert tmdb.fetch_recommendations(con, fake_fetch(responses), None, workers=1) == 0  # tt03 has no tmdb_id row
    assert con.execute("SELECT * FROM tmdb_recommendations ORDER BY title_id").fetchall() == [
        ("tt01", 0, "tt03"),
        ("tt02", 0, "tt02"),
    ]
    # Cached titles are not fetched again.
    assert tmdb.fetch_recommendations(con, fake_fetch(responses), ["tt01", "tt02"], workers=1) == 0



def test_fetch_text_stores_overview_tagline_and_reviews(con):
    con.execute("CREATE TABLE tmdb_titles (title_id VARCHAR, tmdb_id INTEGER, collection_id INTEGER, collection_name VARCHAR)")
    con.executemany("INSERT INTO tmdb_titles VALUES (?, ?, NULL, NULL)", [("tt01", 11), ("tt02", 22)])
    responses = {
        "/movie/11": {"overview": "A heist.", "tagline": "Trust no one.", "reviews": {"results": [{"content": "Tense!"}, {"content": ""}]}},
        "/tv/22": {"overview": "", "reviews": {"results": []}},
    }
    assert tmdb.fetch_text(con, fake_fetch(responses), workers=1) == 2
    assert con.execute("SELECT * FROM tmdb_text ORDER BY title_id").fetchall() == [
        ("tt01", "A heist.", "Trust no one.", ["Tense!"]),
        ("tt02", "", "", []),
    ]
    assert tmdb.fetch_text(con, fake_fetch(responses), workers=1) == 0


def test_fetch_networks_stores_series_networks_and_skips_cached(con):
    con.execute("CREATE TABLE tmdb_titles (title_id VARCHAR, tmdb_id INTEGER, collection_id INTEGER, collection_name VARCHAR)")
    con.executemany("INSERT INTO tmdb_titles VALUES (?, ?, NULL, NULL)", [("tt01", 11), ("tt02", 22)])
    responses = {"/tv/22": {"networks": [{"id": 84, "name": "TLC"}, {"id": 49, "name": "HBO"}]}}

    assert tmdb.fetch_networks(con, fake_fetch(responses, fail={"/tv/22"}), workers=1) == 0
    fetch = fake_fetch(responses)
    assert tmdb.fetch_networks(con, fetch, workers=1) == 1
    assert fetch.calls == ["/tv/22"]  # Movies have no networks.
    assert con.execute("SELECT * FROM tmdb_networks ORDER BY network_id").fetchall() == [("tt02", 49, "HBO"), ("tt02", 84, "TLC")]
    assert tmdb.fetch_networks(con, fake_fetch(responses), workers=1) == 0
