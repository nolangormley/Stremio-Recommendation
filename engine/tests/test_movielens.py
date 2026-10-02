from pathlib import Path

import duckdb
import pytest

from engine import movielens


def write_movielens(directory: Path, ratings: list[tuple[int, int, float, int]]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "links.csv").write_text(
        "movieId,imdbId,tmdbId\n1,0000001,11\n2,0000002,22\n3,0000003,33\n4,1234567,44\n5,12345678,55\n"
    )
    lines = ["userId,movieId,rating,timestamp"] + [f"{user},{movie},{rating},{stamp}" for user, movie, rating, stamp in ratings]
    (directory / "ratings.csv").write_text("\n".join(lines) + "\n")
    return directory


@pytest.fixture
def con():
    with duckdb.connect() as connection:
        connection.execute("CREATE TABLE titles (title_id VARCHAR)")
        connection.executemany(
            "INSERT INTO titles VALUES (?)", [("tt0000001",), ("tt0000002",), ("tt0000003",), ("tt12345678",)]
        )
        yield connection


def test_ingest_pads_imdb_ids_and_keeps_known_titles(con, tmp_path):
    ratings = [(1, 1, 4.0, 1), (1, 4, 3.0, 2), (1, 5, 5.0, 3), (2, 1, 2.0, 1)]
    count = movielens.ingest(con, write_movielens(tmp_path, ratings), min_ratings=1)

    assert count == 3
    rows = con.execute("SELECT user_id, title_id, rating FROM ml_ratings ORDER BY ALL").fetchall()
    # Movie 4 (tt1234567) is not in titles; movie 5 has an 8-digit IMDb id.
    assert rows == [(1, "tt0000001", 4.0), (1, "tt12345678", 5.0), (2, "tt0000001", 2.0)]


def test_ingest_caps_each_user_to_recent_ratings(con, tmp_path):
    ratings = [(1, 1, 4.0, 1), (1, 2, 4.0, 2), (1, 3, 4.0, 3)]
    movielens.ingest(con, write_movielens(tmp_path, ratings), min_ratings=1, max_per_user=2)

    titles = [row[0] for row in con.execute("SELECT title_id FROM ml_ratings ORDER BY title_id").fetchall()]
    assert titles == ["tt0000002", "tt0000003"]


def test_ingest_drops_titles_with_few_ratings(con, tmp_path):
    ratings = [(1, 1, 4.0, 1), (2, 1, 4.0, 1), (1, 2, 3.0, 2)]
    movielens.ingest(con, write_movielens(tmp_path, ratings), min_ratings=2)

    assert con.execute("SELECT DISTINCT title_id FROM ml_ratings").fetchall() == [("tt0000001",)]


def corating(con, rows):
    con.execute("CREATE OR REPLACE TABLE ml_ratings (user_id INTEGER, title_id VARCHAR, rating FLOAT)")
    con.executemany("INSERT INTO ml_ratings VALUES (?, ?, ?)", rows)
    movielens.similarity(con, neighbors=5, shrinkage=0, min_co_raters=1, block_size=2, log=lambda message: None)
    return {
        (title, neighbor): (similarity, co_raters)
        for title, neighbor, similarity, co_raters in con.execute("SELECT * FROM corating_edges").fetchall()
    }


def test_similarity_links_titles_that_the_same_users_rate_alike(con):
    # Users who like A also like B, and they dislike C.
    rows = []
    for user in range(4):
        rows += [(user, "A", 5.0), (user, "B", 5.0), (user, "C", 1.0)]
    edges = corating(con, rows)

    assert edges[("A", "B")][0] == pytest.approx(1.0)
    assert edges[("A", "B")][1] == 4
    # A and C have opposite centered ratings, so their negative similarity is not kept.
    assert ("A", "C") not in edges


def test_similarity_centers_each_user(con):
    # The generous user rates everything 4-5, and the strict user rates everything 1-2.
    # Both prefer A and B over C, so A and B must still be similar.
    rows = [
        ("generous", "A", 5.0), ("generous", "B", 5.0), ("generous", "C", 4.0),
        ("strict", "A", 2.0), ("strict", "B", 2.0), ("strict", "C", 1.0),
    ]
    edges = corating(con, [(0 if user == "generous" else 1, title, rating) for user, title, rating in rows])

    assert edges[("A", "B")][0] == pytest.approx(1.0)


def test_shrinkage_lowers_pairs_with_few_co_raters(con):
    con.execute("CREATE TABLE ml_ratings (user_id INTEGER, title_id VARCHAR, rating FLOAT)")
    con.executemany(
        "INSERT INTO ml_ratings VALUES (?, ?, ?)",
        [(0, "A", 5.0), (0, "B", 5.0), (0, "C", 1.0), (1, "A", 5.0), (1, "B", 5.0), (1, "C", 1.0)],
    )
    movielens.similarity(con, shrinkage=2, min_co_raters=1, log=lambda message: None)
    similarity, co_raters = con.execute(
        "SELECT similarity, co_raters FROM corating_edges WHERE title_id = 'A' AND neighbor_id = 'B'"
    ).fetchone()

    assert co_raters == 2
    assert similarity == pytest.approx(1.0 * 2 / (2 + 2))


def test_min_co_raters_removes_thin_pairs(con):
    con.execute("CREATE TABLE ml_ratings (user_id INTEGER, title_id VARCHAR, rating FLOAT)")
    con.executemany("INSERT INTO ml_ratings VALUES (?, ?, ?)", [(0, "A", 5.0), (0, "B", 5.0), (0, "C", 1.0)])
    assert movielens.similarity(con, shrinkage=0, min_co_raters=2, log=lambda message: None) == 0
