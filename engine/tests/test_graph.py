import math

import duckdb
import numpy as np
import pytest

from engine import graph

# (title_id, kind, genres)
TITLES = [
    ("tt01", "movie", ["Drama", "Thriller"]),
    ("tt02", "movie", ["Drama", "Thriller"]),
    ("tt03", "movie", ["Drama", "Comedy"]),
    ("tt04", "movie", ["Drama", "Comedy"]),
    ("tt05", "series", ["Drama"]),
    ("tt06", "movie", ["Drama"]),
]
# (title_id, person_id, role, billing)
CREDITS = [
    ("tt01", "nm_director", "director", None),
    ("tt02", "nm_director", "director", None),
    ("tt01", "nm_lead", "actor", 1),
    ("tt03", "nm_lead", "actor", 1),
    ("tt01", "nm_extra", "actor", 9),
    ("tt04", "nm_extra", "actor", 9),
    ("tt01", "nm_once", "composer", None),
    ("tt02", "nm_both", "writer", None),
    ("tt02", "nm_both", "producer", None),
    ("tt05", "nm_both", "writer", None),
    *[("tt05", f"nm_writer{ii}", "writer", None) for ii in range(30)],
    *[("tt06", f"nm_writer{ii}", "writer", None) for ii in range(30)],
]
TITLE_COUNT = len(TITLES)


@pytest.fixture
def con():
    with duckdb.connect() as connection:
        connection.execute("CREATE TABLE titles (title_id VARCHAR, kind VARCHAR, genres VARCHAR[])")
        connection.executemany("INSERT INTO titles VALUES (?, ?, ?)", TITLES)
        connection.execute("CREATE TABLE credits (title_id VARCHAR, person_id VARCHAR, role VARCHAR, billing INTEGER)")
        connection.executemany("INSERT INTO credits VALUES (?, ?, ?, ?)", CREDITS)
        person_ids = sorted({credit[1] for credit in CREDITS})
        connection.execute("CREATE TABLE people (person_id VARCHAR, name VARCHAR)")
        connection.executemany("INSERT INTO people VALUES (?, ?)", [(pid, pid.upper()) for pid in person_ids])
        graph.build(connection)
        yield connection


def edge_weight(con, title_id, feature_id):
    row = con.execute(
        "SELECT weight FROM graph_edges WHERE title_id = ? AND feature_id = ?", [title_id, feature_id]
    ).fetchone()
    return None if row is None else row[0]


def test_edge_weight_is_role_weight_times_idf(con):
    expected = graph.ROLE_WEIGHTS["director"] * math.log(TITLE_COUNT / 2)
    assert edge_weight(con, "tt01", "person:nm_director") == pytest.approx(expected)


def test_actor_weight_follows_billing(con):
    lead = edge_weight(con, "tt01", "person:nm_lead")
    extra = edge_weight(con, "tt01", "person:nm_extra")
    assert lead / extra == pytest.approx(0.8 / graph.ROLE_WEIGHTS["actor"])


def test_person_with_two_roles_keeps_the_stronger_one(con):
    expected = graph.ROLE_WEIGHTS["writer"] * math.log(TITLE_COUNT / 2)
    assert edge_weight(con, "tt02", "person:nm_both") == pytest.approx(expected)


def test_features_that_link_nothing_are_dropped(con):
    assert edge_weight(con, "tt01", "person:nm_once") is None
    # Every title is a drama, so the genre carries no information.
    assert edge_weight(con, "tt01", "genre:Drama") is None
    assert edge_weight(con, "tt01", "genre:Thriller") is not None


def test_loaded_rows_are_unit_length(con):
    title_graph = graph.load(con)
    norms = np.sqrt(np.asarray(title_graph.matrix.multiply(title_graph.matrix).sum(axis=1)).ravel())
    assert norms == pytest.approx(np.ones(TITLE_COUNT))


def test_similar_ranks_shared_crew_above_shared_cast(con):
    neighbors = graph.similar(graph.load(con), "tt01")

    assert [neighbor.title_id for neighbor in neighbors] == ["tt02", "tt03", "tt04"]
    assert neighbors[0].shared == ["NM_DIRECTOR", "Thriller"]


def test_large_credit_lists_do_not_dominate(con):
    # tt05 shares one writer with tt02, but its 31 writers dilute that link.
    # tt06 shares all 30 of its writers with tt05.
    title_graph = graph.load(con)
    from_tt02 = {neighbor.title_id: neighbor.score for neighbor in graph.similar(title_graph, "tt02")}
    from_tt05 = {neighbor.title_id: neighbor.score for neighbor in graph.similar(title_graph, "tt05")}

    assert from_tt02["tt05"] < from_tt02["tt01"]
    assert from_tt05["tt06"] > 0.9


def test_unknown_title_raises(con):
    with pytest.raises(KeyError):
        graph.similar(graph.load(con), "tt99")


def test_keywords_become_features_when_tmdb_tables_exist(con):
    con.execute("CREATE TABLE tmdb_keywords (title_id VARCHAR, keyword_id INTEGER, keyword VARCHAR)")
    con.executemany(
        "INSERT INTO tmdb_keywords VALUES (?, ?, ?)",
        [("tt03", 7, "heist"), ("tt04", 7, "heist"), ("tt04", 8, "one-off")],
    )
    graph.build(con)

    expected = graph.KEYWORD_WEIGHT * math.log(TITLE_COUNT / 2)
    assert edge_weight(con, "tt03", "keyword:7") == pytest.approx(expected)
    assert edge_weight(con, "tt04", "keyword:8") is None
    neighbors = graph.similar(graph.load(con), "tt03")
    assert neighbors[0].title_id == "tt04"
    assert neighbors[0].shared[0] == "#heist"


def add_corating(con, rows):
    con.execute("CREATE TABLE corating_edges (title_id VARCHAR, neighbor_id VARCHAR, similarity DOUBLE, co_raters INTEGER)")
    con.executemany("INSERT INTO corating_edges VALUES (?, ?, ?, ?)", rows)


def test_corating_edges_are_symmetric_and_keep_the_larger_value(con):
    add_corating(con, [("tt01", "tt04", 0.2, 50), ("tt04", "tt01", 0.6, 50), ("tt01", "tt99", 0.9, 10)])
    title_graph = graph.load(con)
    first, fourth = title_graph.title_index("tt01"), title_graph.title_index("tt04")

    assert title_graph.corating[first, fourth] == pytest.approx(0.6)
    assert title_graph.corating[fourth, first] == pytest.approx(0.6)
    # tt99 is not an ingested title, so its edge is dropped.
    assert title_graph.corating.nnz == 2


def test_co_ratings_can_reorder_feature_neighbors(con):
    # By features alone, tt02 (shared director) beats tt04 (shared extra).
    # All three titles have co-ratings, so the blend applies to both candidates.
    add_corating(con, [("tt01", "tt04", 0.5, 400), ("tt01", "tt02", 0.01, 20)])
    title_graph = graph.load(con)

    content_only = graph.similar(title_graph, "tt01", mix=0)
    blended = graph.similar(title_graph, "tt01", mix=0.8)

    assert content_only[0].title_id == "tt02"
    assert blended[0].title_id == "tt04"
    assert blended[0].co_raters == 400


def test_titles_without_co_ratings_use_features_only(con):
    add_corating(con, [("tt01", "tt04", 0.5, 400)])
    title_graph = graph.load(con)

    assert [neighbor.title_id for neighbor in graph.similar(title_graph, "tt05")] == ["tt06", "tt02"]


def test_titles_without_co_ratings_are_not_penalized(con):
    add_corating(con, [("tt01", "tt04", 0.5, 400)])
    title_graph = graph.load(con)
    first, second = title_graph.title_index("tt01"), title_graph.title_index("tt02")

    blended = graph.blended_similarity(title_graph, np.array([first]), mix=0.8)[:, 0]
    content = graph.blended_similarity(title_graph, np.array([first]), mix=0)[:, 0]
    # tt02 has no co-rating data, so it keeps its full feature similarity.
    assert blended[second] == pytest.approx(content[second])
    assert blended[second] > 0


def test_few_shared_features_are_shrunk(con):
    title_graph = graph.load(con)
    first = title_graph.title_index("tt01")
    similarity = graph.blended_similarity(title_graph, np.array([first]), mix=0)[:, 0]
    raw = (title_graph.matrix @ title_graph.matrix[first].T).toarray().ravel()

    # tt01 and tt03 share one feature (the lead actor).
    third = title_graph.title_index("tt03")
    assert similarity[third] == pytest.approx(raw[third] * 1 / (1 + graph.SHARED_SHRINKAGE))
    assert similarity[first] == 0


def test_corating_scale_matches_the_median_best_matches(con):
    add_corating(con, [("tt01", "tt02", 0.1, 50), ("tt03", "tt04", 0.1, 50)])
    title_graph = graph.load(con)
    rated = np.flatnonzero(title_graph.has_corating)
    content_best = np.median(graph.blended_similarity(title_graph, rated, mix=0).max(axis=0))

    assert title_graph.corating_scale == pytest.approx(content_best / 0.1)


def test_corating_scale_is_one_without_co_ratings(con):
    assert graph.load(con).corating_scale == 1.0
