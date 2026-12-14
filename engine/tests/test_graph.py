import math
from dataclasses import replace

import duckdb
import numpy as np
import pytest
from scipy import sparse

from engine import graph, links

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
    assert edge_weight(con, "tt01", "director:nm_director") == pytest.approx(expected)


def test_actor_weight_follows_billing(con):
    lead = edge_weight(con, "tt01", "actor:nm_lead")
    extra = edge_weight(con, "tt01", "actor:nm_extra")
    assert lead / extra == pytest.approx(0.8 / graph.ROLE_WEIGHTS["actor"])


def test_person_with_two_roles_is_one_feature_per_role(con):
    # nm_both writes tt02 and tt05, and produces only tt02: the producer feature links nothing.
    expected = graph.ROLE_WEIGHTS["writer"] * math.log(TITLE_COUNT / 2)
    assert edge_weight(con, "tt02", "writer:nm_both") == pytest.approx(expected)
    assert edge_weight(con, "tt02", "producer:nm_both") is None


def test_features_that_link_nothing_are_dropped(con):
    assert edge_weight(con, "tt01", "composer:nm_once") is None
    # Every title is a drama, so the genre carries no information.
    assert edge_weight(con, "tt01", "genre:Drama") is None
    assert edge_weight(con, "tt01", "genre:Thriller") is not None


def test_load_ignores_stale_edges(con):
    con.execute("INSERT INTO graph_edges VALUES ('tt99', 'genre:Drama', 1.0)")
    title_graph = graph.load(con)
    assert list(title_graph.title_ids) == [title[0] for title in TITLES]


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


def test_series_director_weight_scales_only_series_director_edges(con):
    con.execute("INSERT INTO graph_edges VALUES ('tt05', 'director:nm_director', 1.0)")
    full = graph.load(con, series_director_weight=1.0)
    damped = graph.load(con, series_director_weight=0.5)
    series, movie = full.title_index("tt05"), full.title_index("tt01")
    director = int(np.flatnonzero(full.feature_ids == "director:nm_director")[0])
    writer = int(np.flatnonzero(full.feature_ids == "writer:nm_both")[0])

    def director_share(title_graph, row):
        return title_graph.matrix[row, director] / title_graph.matrix[row, writer]

    assert director_share(damped, series) == pytest.approx(0.5 * director_share(full, series))
    assert (damped.matrix[movie] != full.matrix[movie]).nnz == 0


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

    content_only = graph.similar(title_graph, "tt01", corating_weight=0)
    blended = graph.similar(title_graph, "tt01", corating_weight=3.0)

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

    blended = graph.blended_similarity(title_graph, np.array([first]), corating_weight=3.0)[:, 0]
    content = graph.blended_similarity(title_graph, np.array([first]), corating_weight=0)[:, 0]
    # tt02 has no co-rating data, so it keeps its full feature similarity.
    assert blended[second] == pytest.approx(content[second])
    assert blended[second] > 0


def test_few_shared_features_are_shrunk(con):
    title_graph = graph.load(con)
    first = title_graph.title_index("tt01")
    similarity = graph.blended_similarity(title_graph, np.array([first]), corating_weight=0)[:, 0]
    raw = (title_graph.matrix_weighted @ title_graph.matrix[first].T).toarray().ravel()

    # tt01 and tt03 share one feature (the lead actor).
    third = title_graph.title_index("tt03")
    assert similarity[third] == pytest.approx(raw[third] * 1 / (1 + graph.SHARED_SHRINKAGE))
    assert similarity[first] == 0


def test_corating_scale_matches_the_median_best_matches(con):
    add_corating(con, [("tt01", "tt02", 0.1, 50), ("tt03", "tt04", 0.1, 50)])
    title_graph = graph.load(con)
    rated = np.flatnonzero(title_graph.has_corating)
    content_best = np.median(graph.blended_similarity(title_graph, rated, corating_weight=0).max(axis=0))

    assert title_graph.corating_scale == pytest.approx(content_best / 0.1)


def test_corating_scale_is_one_without_co_ratings(con):
    assert graph.load(con).corating_scale == 1.0



def test_tmdb_recommendations_become_a_symmetric_similarity_signal(con):
    con.execute("CREATE TABLE tmdb_recommendations (title_id VARCHAR, rank INTEGER, rec_title_id VARCHAR)")
    con.executemany("INSERT INTO tmdb_recommendations VALUES (?, ?, ?)", [("tt01", 0, "tt04"), ("tt01", 1, "tt99"), ("tt01", 2, "tt01")])
    title_graph = graph.load(con)
    first, fourth = title_graph.title_index("tt01"), title_graph.title_index("tt04")

    assert title_graph.tmdb_recs[first, fourth] == 1 and title_graph.tmdb_recs[fourth, first] == 1
    assert title_graph.tmdb_recs.nnz == 2  # tt99 is unknown and the self link is dropped.
    without = graph.blended_similarity(title_graph, np.array([first]), tmdb_weight=0.0)[:, 0]
    with_recs = graph.blended_similarity(title_graph, np.array([first]), tmdb_weight=0.5)[:, 0]
    assert with_recs[fourth] == pytest.approx(without[fourth] + 0.5)
    assert graph.similar(title_graph, "tt01")[0].title_id == "tt02"  # The default weight is 0 until fitted.


def test_link_phrase_names_the_strongest_shared_feature(con):
    title_graph = graph.load(con)
    first, second, third, fifth = (title_graph.title_index(title_id) for title_id in ("tt01", "tt02", "tt03", "tt05"))
    assert links.link_phrase(title_graph, first, second) == "director NM_DIRECTOR"
    assert links.link_phrase(title_graph, first, third) == "also stars NM_LEAD"
    assert links.link_phrase(title_graph, first, fifth) is None


def test_link_phrase_names_a_behavioral_link_when_it_is_stronger(con):
    add_corating(con, [("tt01", "tt04", 0.5, 400), ("tt02", "tt03", 0.5, 400)])
    title_graph = replace(graph.load(con), corating_scale=100.0)
    first, fourth, fifth = (title_graph.title_index(title_id) for title_id in ("tt01", "tt04", "tt05"))
    assert links.link_phrase(title_graph, first, fourth) == links.CORATING_PHRASE

    recs = sparse.csr_matrix(([1.0, 1.0], ([first, fifth], [fifth, first])), shape=title_graph.corating.shape)
    assert links.link_phrase(replace(title_graph, tmdb_recs=recs), first, fifth) == links.TMDB_RECS_PHRASE


def shared_value(title_graph, seed, candidate):
    contributions = title_graph.matrix_weighted[seed].multiply(title_graph.matrix[candidate])
    return contributions.sum() * contributions.nnz / (contributions.nnz + graph.SHARED_SHRINKAGE)


def with_recs_link(title_graph, seed, candidate, strength):
    recs = sparse.csr_matrix(([strength] * 2, ([seed, candidate], [candidate, seed])), shape=title_graph.corating.shape)
    return replace(title_graph, tmdb_recs=recs)


def test_link_phrase_prefers_a_named_link_near_an_opaque_one(con):
    title_graph = graph.load(con)
    first, fourth = title_graph.title_index("tt01"), title_graph.title_index("tt04")
    named = shared_value(title_graph, first, fourth)
    near = named / (0.5 * graph.TMDB_RECS_WEIGHT)
    far = named / (0.2 * graph.TMDB_RECS_WEIGHT)
    assert links.link_phrase(with_recs_link(title_graph, first, fourth, near), first, fourth) == "also stars NM_EXTRA"
    assert links.link_phrase(with_recs_link(title_graph, first, fourth, far), first, fourth) == links.TMDB_RECS_PHRASE


def test_link_phrase_does_not_prefer_a_writer_over_an_opaque_link(con):
    title_graph = graph.load(con)
    second, fifth = title_graph.title_index("tt02"), title_graph.title_index("tt05")
    near = shared_value(title_graph, second, fifth) / (0.5 * graph.TMDB_RECS_WEIGHT)
    assert links.link_phrase(title_graph, second, fifth) == "writer NM_BOTH"
    assert links.link_phrase(with_recs_link(title_graph, second, fifth, near), second, fifth) == links.TMDB_RECS_PHRASE


def test_link_phrase_does_not_prefer_an_episode_director_over_an_opaque_link(con):
    con.execute("INSERT INTO titles VALUES ('tt07', 'series', ['Drama'])")
    con.executemany("INSERT INTO credits VALUES (?, 'nm_episodes', 'director', NULL)", [("tt05",), ("tt07",)])
    con.execute("INSERT INTO people VALUES ('nm_episodes', 'NM_EPISODES')")
    graph.build(con)
    title_graph = graph.load(con)
    fifth, seventh = title_graph.title_index("tt05"), title_graph.title_index("tt07")
    near = shared_value(title_graph, fifth, seventh) / (0.5 * graph.TMDB_RECS_WEIGHT)
    assert links.link_phrase(title_graph, fifth, seventh) == "director NM_EPISODES"
    assert links.link_phrase(with_recs_link(title_graph, fifth, seventh, near), fifth, seventh) == links.TMDB_RECS_PHRASE


def test_link_phrase_skips_tone_and_decade_keywords(con):
    con.execute("CREATE TABLE tmdb_keywords (title_id VARCHAR, keyword_id INTEGER, keyword VARCHAR)")
    keywords = [(1, "intense"), (2, "1980s"), (3, "woman director")]
    con.executemany(
        "INSERT INTO tmdb_keywords VALUES (?, ?, ?)",
        [(title_id, *keyword) for title_id in ("tt03", "tt04") for keyword in keywords],
    )
    graph.build(con)
    title_graph = graph.load(con)
    third, fourth = title_graph.title_index("tt03"), title_graph.title_index("tt04")
    assert links.link_phrase(title_graph, third, fourth) is None

    con.executemany("INSERT INTO tmdb_keywords VALUES (?, 4, 'true crime')", [("tt03",), ("tt04",)])
    graph.build(con)
    assert links.link_phrase(graph.load(con), third, fourth) == "also about true crime"


def test_has_corating_and_title_index_are_cached(con):
    title_graph = graph.load(con)
    assert title_graph.has_corating is title_graph.has_corating
    assert title_graph.title_index("tt01") == title_graph.title_index("tt01")
    with pytest.raises(KeyError):
        title_graph.title_index("tt99")


def test_blended_similarity_skips_the_corating_matrix_when_disabled(con):
    add_corating(con, [("tt01", "tt04", 0.5, 400), ("tt01", "tt02", 0.01, 20)])
    con.execute("CREATE TABLE tmdb_recommendations (title_id VARCHAR, rank INTEGER, rec_title_id VARCHAR)")
    con.execute("INSERT INTO tmdb_recommendations VALUES ('tt01', 0, 'tt03')")
    title_graph = graph.load(con)
    first = title_graph.title_index("tt01")
    indices = np.array([first])
    content = graph.content_similarity(title_graph, indices)
    plain = graph.blended_similarity(title_graph, indices, corating_weight=0, tmdb_weight=0, content=content)
    assert plain == pytest.approx(content)
    boosted = graph.blended_similarity(title_graph, indices, corating_weight=0, tmdb_weight=0.5, content=content)
    assert boosted[title_graph.title_index("tt03"), 0] == pytest.approx(content[title_graph.title_index("tt03"), 0] + 0.5)
    assert content[title_graph.title_index("tt03"), 0] < boosted[title_graph.title_index("tt03"), 0]


def test_unnamed_keywords_include_every_mood_keyword(con):
    assert links.MOOD_KEYWORDS <= links.UNNAMED_KEYWORDS
    for word in ("dark", "mysterious", "hostile", "cynicism", "brutality", "sad"):
        assert word in links.UNNAMED_KEYWORDS
    con.execute("CREATE TABLE tmdb_keywords (title_id VARCHAR, keyword_id INTEGER, keyword VARCHAR)")
    con.executemany("INSERT INTO tmdb_keywords VALUES (?, ?, ?)", [
        ("tt03", 1, "mysterious"), ("tt04", 1, "mysterious"),
        ("tt03", 2, "hostile"), ("tt04", 2, "hostile"),
    ])
    graph.build(con)
    title_graph = graph.load(con)
    third, fourth = title_graph.title_index("tt03"), title_graph.title_index("tt04")
    assert links.link_phrase(title_graph, third, fourth) is None


def test_networks_become_features_and_name_the_link(con):
    con.executemany("INSERT INTO titles VALUES (?, 'series', ['Reality-TV'])", [("tt07",), ("tt08",), ("tt09",)])
    con.execute("CREATE TABLE tmdb_networks (title_id VARCHAR, network_id INTEGER, network VARCHAR)")
    con.executemany(
        "INSERT INTO tmdb_networks VALUES (?, ?, ?)",
        [("tt07", 84, "TLC"), ("tt08", 84, "TLC"), ("tt08", 49, "HBO"), ("tt07", 213, "Netflix"), ("tt08", 213, "Netflix")],
    )
    graph.build(con, networks=False)
    assert edge_weight(con, "tt07", "network:84") is None
    graph.build(con)

    series_count = 4
    assert edge_weight(con, "tt07", "network:84") == pytest.approx(graph.NETWORK_WEIGHT * math.log(series_count / 2))
    assert edge_weight(con, "tt08", "network:49") is None
    assert edge_weight(con, "tt07", "network:213") is None
    title_graph = graph.load(con)
    seventh, eighth = (title_graph.title_index(title_id) for title_id in ("tt07", "tt08"))
    assert links.link_phrase(title_graph, seventh, eighth) == "also on TLC"


def test_link_phrase_names_a_shared_creator_before_a_stronger_feature(con):
    con.execute("INSERT INTO titles VALUES ('tt07', 'series', ['Drama'])")
    con.executemany("INSERT INTO credits VALUES (?, ?, 'writer', NULL)", [("tt05", "nm_creator"), ("tt07", "nm_creator"), ("tt07", "nm_both")])
    con.execute("INSERT INTO people VALUES ('nm_creator', 'NM_CREATOR')")
    graph.build(con)
    title_graph = graph.load(con)
    fifth, seventh = (title_graph.title_index(title_id) for title_id in ("tt05", "tt07"))
    assert title_graph.creators == {}
    assert links.link_phrase(title_graph, fifth, seventh).startswith("writer ")

    con.execute("CREATE TABLE creators (title_id VARCHAR, person_id VARCHAR)")
    con.executemany("INSERT INTO creators VALUES (?, ?)", [("tt05", "nm_creator"), ("tt07", "nm_creator")])
    assert links.link_phrase(graph.load(con), fifth, seventh) == "creator NM_CREATOR"

    con.executemany("INSERT INTO creators VALUES (?, ?)", [("tt05", "nm_both"), ("tt07", "nm_both")])
    assert links.link_phrase(graph.load(con), fifth, seventh) == "creators NM_BOTH and NM_CREATOR"


def test_tone_weight_scales_similarity_by_tone_agreement(con):
    title_graph = graph.load(con)
    first, second, third = (title_graph.title_index(title_id) for title_id in ("tt01", "tt02", "tt03"))
    tone = np.zeros((TITLE_COUNT, 2))
    tone[first], tone[second], tone[third] = [1.0, 0.0], [1.0, 0.0], [-1.0, 0.0]
    title_graph = replace(title_graph, tone=tone)

    without = graph.blended_similarity(title_graph, np.array([first]), tone_weight=0.0)[:, 0]
    with_tone = graph.blended_similarity(title_graph, np.array([first]), tone_weight=0.5)[:, 0]
    assert with_tone[second] == pytest.approx(1.5 * without[second])
    assert with_tone[third] == pytest.approx(0.5 * without[third])
    assert with_tone[title_graph.title_index("tt04")] == pytest.approx(without[title_graph.title_index("tt04")])
    assert graph.blended_similarity(title_graph, np.array([first]), tone_weight=2.0)[third, 0] == 0.0


def test_link_phrase_names_a_creator_of_one_series(con):
    con.execute("INSERT INTO titles VALUES ('tt07', 'series', ['Drama'])")
    con.executemany("INSERT INTO credits VALUES (?, 'nm_creator', 'writer', NULL)", [("tt05",), ("tt07",)])
    con.execute("INSERT INTO people VALUES ('nm_creator', 'NM_CREATOR')")
    con.execute("CREATE TABLE creators (title_id VARCHAR, person_id VARCHAR)")
    con.execute("INSERT INTO creators VALUES ('tt05', 'nm_creator')")
    graph.build(con)
    title_graph = graph.load(con)
    fifth, seventh = (title_graph.title_index(title_id) for title_id in ("tt05", "tt07"))
    assert links.link_phrase(title_graph, fifth, seventh) == "creator NM_CREATOR"
    assert links.link_phrase(title_graph, seventh, fifth) == "NM_CREATOR, who created this show"

    near = shared_value(title_graph, fifth, seventh) / (0.5 * graph.TMDB_RECS_WEIGHT)
    assert links.link_phrase(with_recs_link(title_graph, fifth, seventh, near), fifth, seventh) == "creator NM_CREATOR"
