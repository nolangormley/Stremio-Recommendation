from dataclasses import replace

import duckdb
import numpy as np
import pytest
from scipy.stats import norm

from engine import graph, picks_json, recommend
from engine.formats import DROP_IN

# (title_id, kind, name, avg_rating)
TITLES = [
    ("m1", "movie", "Liked", 8.0),
    ("m2", "movie", "Saga One", 7.5),
    ("m3", "movie", "Saga Two", 7.0),
    ("m4", "movie", "Disliked", 7.0),
    ("m5", "movie", "Like Disliked", 7.0),
    ("m6", "movie", "Badly Reviewed", 4.0),
    ("m7", "movie", "Middling", 7.0),
    ("s1", "series", "Show", 8.0),
]
# (title_id, person_id, role)
CREDITS = [
    *[(title, "director_a", "director") for title in ("m1", "m2", "m3", "m6", "s1")],
    ("m4", "director_b", "director"),
    ("m5", "director_b", "director"),
]
COLLECTIONS = [("m2", 100), ("m3", 100)]


@pytest.fixture
def title_graph_and_catalog():
    with duckdb.connect() as con:
        con.execute("CREATE TABLE titles (title_id VARCHAR, kind VARCHAR, name VARCHAR, avg_rating DOUBLE, genres VARCHAR[], start_year INTEGER, num_votes INTEGER)")
        con.executemany("INSERT INTO titles VALUES (?, ?, ?, ?, NULL, 2000, 5000)", TITLES)
        con.execute("CREATE TABLE credits (title_id VARCHAR, person_id VARCHAR, role VARCHAR, billing INTEGER)")
        con.executemany("INSERT INTO credits VALUES (?, ?, ?, NULL)", CREDITS)
        con.execute("CREATE TABLE people (person_id VARCHAR, name VARCHAR)")
        con.executemany("INSERT INTO people VALUES (?, ?)", [("director_a", "A"), ("director_b", "B")])
        con.execute("CREATE TABLE tmdb_titles (title_id VARCHAR, tmdb_id INTEGER, collection_id INTEGER, collection_name VARCHAR)")
        con.executemany("INSERT INTO tmdb_titles VALUES (?, 1, ?, 'Saga')", COLLECTIONS)
        graph.build(con)
        title_graph = graph.load(con)
        yield title_graph, recommend.load_catalog(con, title_graph)


ALEX = {"m1": {"rating": 9}, "m4": {"rating": 5}, "m7": {"rating": 7}}


def ids(items):
    return [item.title_id for item in items]


def test_seed_weights_center_on_the_profile_mean():
    weights = recommend.seed_weights({
        **ALEX,
        "x1": {"notInterested": True},
        "x2": {"unseen": True},
    })
    spread = np.std([9, 5, 7])

    assert weights["m1"] == pytest.approx(2 / spread)
    assert weights["m4"] == pytest.approx(-2 / spread)
    assert weights["x1"] == recommend.NOT_INTERESTED_WEIGHT
    # A rating at the mean and "haven't seen" carry no signal.
    assert "m7" not in weights and "x2" not in weights


def test_seed_weights_handle_a_single_rating():
    assert recommend.seed_weights({"m1": {"rating": 8}}) == {}
    assert recommend.seed_weights({"m1": {"notInterested": True}}) == {"m1": recommend.NOT_INTERESTED_WEIGHT}


def test_seed_weights_ignore_holdout_judgements_and_implicit_seeds():
    holdout = {"m2": {"rating": 1, "holdout": True}, "m3": {"verdict": "disliked", "holdout": True}}
    assert recommend.seed_weights({**ALEX, **holdout}, implicit={"m2": 1.0}) == recommend.seed_weights(ALEX)
    assert recommend.seed_weights({"m2": {"rating": 9, "holdout": True}}, implicit={"m2": 1.0}) == {}


def test_recommends_neighbors_of_liked_titles_and_explains_them(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    results = recommend.recommend(title_graph, catalog, {"alex": ALEX}, ["alex"])

    assert ids(results["series"]) == ["s1"]
    assert results["series"][0].because == ["m1"]
    assert results["series"][0].link == "director A"
    movies = ids(results["movie"])
    # The neighbor of the disliked title and judged titles are left out. A badly reviewed title is not.
    assert not {"m5", "m1", "m4", "m7"} & set(movies)
    assert "m6" in movies


def test_a_pick_says_when_its_seeds_are_wants(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    wants_only = recommend.recommend(title_graph, catalog, {"alex": {"m1": {"verdict": "want"}}}, ["alex"])
    assert (wants_only["series"][0].because, wants_only["series"][0].because_wanted) == (["m1"], True)

    # "m2" has the same director as "m1", so it also adds to the show, but the profile has not seen it.
    mixed = recommend.recommend(title_graph, catalog, {"alex": {**ALEX, "m2": {"verdict": "want"}}}, ["alex"])
    assert (mixed["series"][0].because, mixed["series"][0].because_wanted) == (["m1"], False)

    # A want that another member has rated is a seen title for the group.
    household = {"alex": {"m1": {"verdict": "want"}}, "sam": {"m1": {"rating": 9}, "m4": {"rating": 5}, "m7": {"rating": 7}}}
    assert not recommend.blend_profiles(title_graph, catalog, household, ["alex", "sam"]).wanted


def test_genre_quality_ranks_ratings_within_each_genre_and_kind():
    with duckdb.connect() as con:
        con.execute("CREATE TABLE titles (title_id VARCHAR, kind VARCHAR, avg_rating DOUBLE, genres VARCHAR[])")
        con.executemany("INSERT INTO titles VALUES (?, ?, ?, ?)", [
            ("drama_high", "movie", 8.0, ["Drama"]),
            ("drama_low", "movie", 6.0, ["Drama"]),
            ("reality_high", "series", 4.5, ["Reality-TV"]),
            ("reality_low", "series", 2.0, ["Reality-TV"]),
            ("both", "movie", 7.0, ["Drama", "Comedy"]),
            ("comedy", "movie", 5.0, ["Comedy"]),
            ("unrated", "movie", None, ["Drama"]),
        ])
        quality = dict(con.execute(recommend.GENRE_QUALITY_SQL).fetchall())

    # A reality show rated 4.5 ranks as high in its genre as a drama rated 8.0.
    assert quality["reality_high"] == quality["drama_high"] == 1.0
    assert quality["reality_low"] == quality["drama_low"] == 0.0
    # The mean over its genres: 0.5 among dramas, 1.0 among comedies.
    assert quality["both"] == pytest.approx(0.75)
    assert "unrated" not in quality


def test_keeps_one_title_per_franchise(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    movies = ids(recommend.recommend(title_graph, catalog, {"alex": ALEX}, ["alex"])["movie"])

    assert len({"m2", "m3"} & set(movies)) == 1


def test_known_franchises_are_scored_lower(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    fresh = recommend.recommend(title_graph, catalog, {"alex": ALEX}, ["alex"])["movie"]
    knows_saga = {**ALEX, "m2": {"dismissed": True}}
    after = recommend.recommend(title_graph, catalog, {"alex": knows_saga}, ["alex"])["movie"]

    fresh_score = next(item.score for item in fresh if item.title_id in {"m2", "m3"})
    sequel = next(item for item in after if item.title_id == "m3")
    assert sequel.score == pytest.approx(fresh_score * recommend.KNOWN_FRANCHISE_FACTOR)


def test_not_interested_pushes_neighbors_down(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    profile = {"m1": {"rating": 9}, "m7": {"rating": 5}, "m2": {"notInterested": True}}
    scores, _ = recommend.score_profile(title_graph, recommend.seed_weights(profile))
    baseline, _ = recommend.score_profile(title_graph, recommend.seed_weights({"m1": {"rating": 9}, "m7": {"rating": 5}}))

    third = title_graph.title_index("m3")
    assert scores[third] < baseline[third]


def test_household_blend_leaves_out_titles_any_member_judged(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    profiles = {"alex": ALEX, "sam": {"s1": {"notInterested": True}, "m5": {"rating": 9}, "m6": {"rating": 3}}}
    results = recommend.recommend(title_graph, catalog, profiles, ["alex", "sam"])

    assert "s1" not in ids(results["series"])
    assert recommend.recommend(title_graph, catalog, profiles, ["alex"])["series"][0].title_id == "s1"


def test_exclude_removes_titles(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    results = recommend.recommend(title_graph, catalog, {"alex": ALEX}, ["alex"], exclude=frozenset({"s1"}))
    assert results["series"] == []


def test_catalogs_describe_each_profile_and_the_household(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    profiles = {"alex": ALEX, "sam": {"m5": {"rating": 9}, "m6": {"rating": 3}}}
    output = picks_json.catalogs(title_graph, catalog, profiles, exclude=frozenset({"m2"}))

    assert set(output) == {"profiles", "household", "keywords"}
    assert set(output["profiles"]) == {"alex", "sam"}
    show = output["profiles"]["alex"]["series"][0]
    assert show == {"id": "s1", "name": "Show", "year": 2000, "score": show["score"], "because": ["Liked"], "link": "director A", "becauseWanted": False, "vibes": [], "keywords": []}
    assert all(item["id"] != "m2" for item in output["profiles"]["alex"]["movie"])


def test_catalogs_skip_the_household_for_one_profile(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    assert "household" not in picks_json.catalogs(title_graph, catalog, {"alex": ALEX})


def test_catalogs_use_the_fixed_test_set_for_stale_holdouts(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    profiles = {"alex": {"m1": {"verdict": "want", "holdout": True}}}
    fixed = picks_json.catalogs(
        title_graph, catalog, profiles, holdout_ids_by_profile={"alex": frozenset()}
    )
    legacy = picks_json.catalogs(title_graph, catalog, profiles)
    assert fixed["profiles"]["alex"]["series"]
    assert legacy["profiles"]["alex"]["series"] == []


def test_drop_in_series_get_their_own_row(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    formats = np.where(title_graph.title_ids == "s1", DROP_IN, catalog.formats)
    results = recommend.recommend(title_graph, replace(catalog, formats=formats), {"alex": ALEX}, ["alex"])

    assert ids(results["dropin"]) == ["s1"]
    assert results["dropin"][0].kind == "series"
    assert "s1" not in ids(results["series"])


def test_catalogs_handle_a_profile_without_judgements(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    output = picks_json.catalogs(title_graph, catalog, {"alex": ALEX, "new": {}})
    empty_rows = {"movie": [], "series": [], "dropin": []}
    assert output["profiles"]["new"] == {
        **empty_rows,
        "byGenre": {genre: empty_rows for genre in picks_json.GENRE_OPTIONS},
        "explore": [],
        "because": {"movie": [], "series": []},
    }


def test_load_catalog_carries_imdb_genres():
    with duckdb.connect() as con:
        con.execute("CREATE TABLE titles (title_id VARCHAR, kind VARCHAR, name VARCHAR, avg_rating DOUBLE, genres VARCHAR[], start_year INTEGER, num_votes INTEGER)")
        con.executemany("INSERT INTO titles VALUES (?, ?, ?, ?, ?, ?, ?)", [
            ("g1", "movie", "Both", 8.0, ["Drama", "Comedy"], 2000, 5000),
            ("g2", "series", "No Genre", 7.0, None, 2001, 5000),
            ("g3", "movie", "Drama Only", 7.0, ["Drama"], 2002, 5000),
        ])
        con.execute("CREATE TABLE credits (title_id VARCHAR, person_id VARCHAR, role VARCHAR, billing INTEGER)")
        con.executemany("INSERT INTO credits VALUES (?, ?, ?, NULL)", [
            ("g1", "p1", "director"), ("g2", "p1", "director"), ("g3", "p2", "director"),
        ])
        con.execute("CREATE TABLE people (person_id VARCHAR, name VARCHAR)")
        con.execute("INSERT INTO people VALUES ('p1', 'A'), ('p2', 'B')")
        graph.build(con)
        catalog = recommend.load_catalog(con, graph.load(con))

    assert catalog.genres == [["Drama", "Comedy"], [], ["Drama"]]


def genre_catalog(title_graph, catalog):
    genres = {
        "m1": ["Drama"], "m2": ["Drama", "Action"], "m3": ["Comedy"], "m4": ["Comedy"],
        "m5": ["Action"], "m6": ["Comedy"], "m7": ["Drama"], "s1": ["Comedy"],
    }
    formats = np.where(title_graph.title_ids == "s1", DROP_IN, catalog.formats)
    return replace(catalog, formats=formats, genres=[genres[str(title_id)] for title_id in title_graph.title_ids])


def test_genre_filter_keeps_only_matching_titles_and_the_same_rules(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    catalog = genre_catalog(title_graph, catalog)

    drama = recommend.recommend(title_graph, catalog, {"alex": ALEX}, ["alex"], genre="Drama")
    action = recommend.recommend(title_graph, catalog, {"alex": ALEX}, ["alex"], genre="Action")
    comedy = recommend.recommend(title_graph, catalog, {"alex": ALEX}, ["alex"], genre="Comedy")

    # A title with two genres appears in both genre rows.
    assert ids(drama["movie"]) == ["m2"]
    assert ids(action["movie"]) == ["m2"]
    assert set(ids(comedy["movie"])) == {"m3", "m6"}
    # Judged titles stay out, and drop-in series stay in the drop-in row of their genre.
    assert not {"m1", "m4", "m7"} & set(ids(drama["movie"]) + ids(action["movie"]) + ids(comedy["movie"]))
    assert ids(drama["series"]) == [] and comedy["series"] == []
    assert ids(comedy["dropin"]) == ["s1"]
    assert comedy["series"] == []
    # The base rows are unchanged when no genre is given.
    base = recommend.recommend(title_graph, catalog, {"alex": ALEX}, ["alex"])
    assert base == recommend.recommend(title_graph, catalog, {"alex": ALEX}, ["alex"], genre=None)
    assert "m6" in ids(base["movie"]) and len({"m2", "m3"} & set(ids(base["movie"]))) == 1
    assert ids(base["dropin"]) == ["s1"]


def test_genre_filter_leaves_out_excluded_titles(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    catalog = genre_catalog(title_graph, catalog)
    results = recommend.recommend(title_graph, catalog, {"alex": ALEX}, ["alex"], exclude=frozenset({"m2", "s1"}), genre="Drama")
    assert results["movie"] == []
    results = recommend.recommend(title_graph, catalog, {"alex": ALEX}, ["alex"], exclude=frozenset({"s1"}), genre="Comedy")
    assert results["dropin"] == []


def test_catalogs_carry_genre_rows_for_profiles_and_the_household(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    catalog = genre_catalog(title_graph, catalog)
    genres = {str(title_graph.title_ids[index]): values for index, values in enumerate(catalog.genres)}
    kinds = {str(title_graph.title_ids[index]): str(catalog.kinds[index]) for index in range(len(title_graph.title_ids))}
    profiles = {"alex": ALEX, "sam": {"m5": {"rating": 9}, "m6": {"rating": 3}}}
    output = picks_json.catalogs(title_graph, catalog, profiles, exclude=frozenset({"m6"}))

    for owner in ("alex", "household"):
        lists = output["profiles"]["alex"] if owner == "alex" else output["household"]
        assert set(lists["byGenre"]) == set(picks_json.GENRE_OPTIONS)
        for genre, rows in lists["byGenre"].items():
            for row, picks in rows.items():
                for item in picks:
                    assert genre in genres[item["id"]]
                    assert item["id"] not in {"m1", "m4", "m7", "m6"}
                    assert kinds[item["id"]] == ("movie" if row == "movie" else "series")

    alex = output["profiles"]["alex"]
    assert ids_from_picks(alex["byGenre"]["Drama"]["movie"]) == ["m2"]
    assert ids_from_picks(alex["byGenre"]["Comedy"]["movie"]) == ["m3"]
    assert ids_from_picks(alex["byGenre"]["Comedy"]["dropin"]) == ["s1"]
    assert alex["byGenre"]["Comedy"]["series"] == []
    # The base row is still the unfiltered recommendation.
    assert len(set(ids_from_picks(alex["movie"])) & {"m2", "m3"}) == 1


def ids_from_picks(picks):
    return [item["id"] for item in picks]


def test_catalog_genre_rows_respect_the_catalog_count(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    catalog = genre_catalog(title_graph, catalog)
    output = picks_json.catalogs(title_graph, catalog, {"alex": ALEX}, count=1)
    rows = output["profiles"]["alex"]["byGenre"]
    comedy_movie = ids_from_picks(rows["Comedy"]["movie"])
    assert len(comedy_movie) == 1 and comedy_movie[0] in {"m3", "m6"}
    assert all(len(picks) <= 1 for genre_rows in rows.values() for picks in genre_rows.values())


def test_dismissed_titles_carry_no_taste_signal():
    assert recommend.seed_weights({**ALEX, "x1": {"dismissed": True}}) == recommend.seed_weights(ALEX)


def test_seed_weights_experiment_options():
    judgements = {**ALEX, "x1": {"unseen": True}, "x2": {"notInterested": True}}
    weights = recommend.seed_weights(judgements, not_interested=-3.0, unseen=-0.25, implicit={"m1": 0.5, "w1": 0.5})

    assert weights["x1"] == -0.25
    assert weights["x2"] == -3.0
    assert weights["w1"] == 0.5
    # A watched title that has a rating keeps its rating weight.
    assert weights["m1"] == recommend.seed_weights(ALEX)["m1"]


def test_completion_from_the_stremio_history():
    movie = lambda fraction, minutes: {"type": "movie", "fraction": fraction, "minutes": minutes}  # noqa: E731
    show = lambda episodes, minutes: {"type": "series", "episodes": episodes, "minutes": minutes}  # noqa: E731
    assert recommend.completion(movie(0.93, 100)) == "finished"
    assert recommend.completion(movie(0.3, 35)) == "abandoned"
    assert recommend.completion(movie(0.05, 12)) == "abandoned"
    assert recommend.completion(movie(0.05, 4)) is None  # A misclick.
    assert recommend.completion(movie(0.7, 80)) is None  # Stopped near the end: no signal.
    assert recommend.completion(movie(None, 80)) is None  # No runtime known.
    assert recommend.completion(show(5, 200)) == "engaged"
    assert recommend.completion(show(2, 317)) == "engaged"  # Many minutes count, even with few episodes.
    assert recommend.completion(show(1, 45)) == "abandoned"
    assert recommend.completion(show(0, 25)) == "abandoned"
    assert recommend.completion(show(0, 5)) is None
    assert recommend.completion(show(2, 100)) is None


def test_implicit_weights_scale_and_skip_titles_without_signal():
    history = [
        {"id": "f1", "type": "movie", "fraction": 0.95, "minutes": 90},
        {"id": "a1", "type": "series", "episodes": 1, "minutes": 40},
        {"id": "n1", "type": "movie", "fraction": 0.02, "minutes": 1},
    ]
    assert recommend.implicit_weights(history) == {"f1": 0.5, "a1": -0.75}
    assert recommend.implicit_weights(history, scale=2.0) == {"f1": 1.0, "a1": -1.5}
    assert recommend.implicit_weights(history, scale=0.0) == {}


def test_popularity_never_recommends_a_title_without_taste_evidence(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    popularity = catalog.popularity.copy()
    popularity[title_graph.title_index("m5")] = 1000.0  # Only linked to the disliked m4.
    boosted = replace(catalog, popularity=popularity)

    movies = ids(recommend.recommend(title_graph, boosted, {"alex": ALEX}, ["alex"])["movie"])
    assert "m5" not in movies


def test_unseen_and_wanted_titles_can_be_recommended(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    for verdict in ({"unseen": True}, {"verdict": "want"}):
        profile = {**ALEX, "s1": verdict}
        assert ids(recommend.recommend(title_graph, catalog, {"alex": profile}, ["alex"])["series"]) == ["s1"]
    seen = {**ALEX, "s1": {"verdict": "fine"}}
    assert recommend.recommend(title_graph, catalog, {"alex": seen}, ["alex"])["series"] == []


def test_verdicts_have_fixed_weights_and_holdout_is_never_a_seed():
    weights = recommend.seed_weights({
        **ALEX,
        "v1": {"verdict": "loved"},
        "v2": {"verdict": "fine"},
        "v3": {"verdict": "want", "holdout": True},
        "m1": {"rating": 9, "holdout": True},
        "p1": {"verdict": "pass"},
        "p2": {"verdict": "pass", "holdout": True, "testSet": True},
    })
    assert weights["v1"] == recommend.VERDICT_WEIGHTS["loved"]
    assert "v2" not in weights  # "fine" weighs 0.
    assert "p1" not in weights  # "pass" is "not tonight", not taste.
    assert "v3" not in weights and "m1" not in weights and "p2" not in weights


def test_stale_holdout_flag_is_a_normal_seed_with_explicit_holdout_ids(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    profile = {
        **ALEX,
        "m2": {"rating": 2, "holdout": True},  # Stale flag outside the fixed set.
        "m3": {"verdict": "want", "holdout": True, "testSet": True},
    }
    weights = recommend.seed_weights(profile, holdout_ids=frozenset())
    assert "m2" in weights and "m3" not in weights
    blend = recommend.blend_profiles(
        title_graph, catalog, {"alex": profile}, ["alex"], holdout_ids_by_profile={"alex": frozenset()}
    )
    assert blend.evidence[title_graph.title_index("m2")]


def test_only_wants_are_want_list_reasons(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    profile = {**ALEX, "m2": {"verdict": "maybe"}, "m3": {"verdict": "pass"}, "s1": {"verdict": "want"}}
    blend = recommend.blend_profiles(title_graph, catalog, {"alex": profile}, ["alex"])
    assert blend.wanted == frozenset({title_graph.title_index("s1")})


def test_explore_sample_is_stable_and_skips_settled_titles(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    known = replace(catalog, votes=np.full(len(title_graph.title_ids), recommend.EXPLORE_MIN_VOTES))
    names = lambda sample: [str(title_graph.title_ids[index]) for index in sample]  # noqa: E731

    first = names(recommend.explore_sample(title_graph, known, "alex", {}))
    assert sorted(first) == sorted(title_graph.title_ids)
    assert names(recommend.explore_sample(title_graph, known, "alex", {})) == first
    assert names(recommend.explore_sample(title_graph, known, "sam", {})) != first

    judged = {first[0]: {"rating": 8}, first[1]: {"unseen": True}}
    assert names(recommend.explore_sample(title_graph, known, "alex", judged)) == first[1:]
    assert recommend.explore_sample(title_graph, catalog, "alex", {}) == []  # Every fixture title has 5,000 votes.


def test_maybe_carries_no_signal_and_stays_recommendable(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    assert "s1" not in recommend.seed_weights({**ALEX, "s1": {"verdict": "maybe"}})
    profile = {**ALEX, "s1": {"verdict": "maybe"}}
    assert ids(recommend.recommend(title_graph, catalog, {"alex": profile}, ["alex"])["series"]) == ["s1"]


def test_decade_weights_follow_the_profiles_liked_decades(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    years = np.array([1975, 1975, 1975, 1975, 2015, 2015, 2015, 2015])
    dated = replace(catalog, years=years)
    candidates = np.arange(len(title_graph.title_ids))

    assert recommend.decade_weights(title_graph, dated, candidates, {}) == {1970: 1.0, 2010: 1.0}

    liked_recent = {title_graph.title_ids[index]: {"verdict": "loved"} for index in (4, 5, 6, 7)}
    weights = recommend.decade_weights(title_graph, dated, candidates, liked_recent)
    prior = recommend.EXPLORE_PRIOR_COUNT
    assert weights[2010] == pytest.approx((4 + prior * 0.5) / (4 + prior) / 0.5)
    assert weights[1970] == pytest.approx(max((0 + prior * 0.5) / (4 + prior) / 0.5, recommend.EXPLORE_MIN_WEIGHT))
    assert weights[2010] > 1 > weights[1970]



def test_decade_prior_is_the_log_of_the_decade_weights(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    years = np.array([1975, 1975, 1975, 1975, 2015, 2015, 2015, 2015])
    dated = replace(catalog, years=years)
    assert recommend.decade_prior(title_graph, dated, {}) == pytest.approx(np.zeros(8))

    liked_recent = {title_graph.title_ids[index]: {"verdict": "loved"} for index in (4, 5, 6, 7)}
    weights = recommend.decade_weights(title_graph, dated, np.arange(8), liked_recent)
    prior = recommend.decade_prior(title_graph, dated, liked_recent)
    assert prior[:4] == pytest.approx(np.full(4, np.log(weights[1970])))
    assert prior[4:] == pytest.approx(np.full(4, np.log(weights[2010])))
    assert prior[0] < 0 < prior[7]

def test_explore_sample_undersamples_disliked_decades():
    rng = np.random.default_rng(0)
    count = 2000
    title_ids = np.array([f"t{ii:04d}" for ii in range(count)])
    years = np.where(np.arange(count) < count // 2, 1975, 2015)
    fake_graph = type("G", (), {"title_ids": title_ids})()
    fake_catalog = type("C", (), {"votes": np.full(count, recommend.EXPLORE_MIN_VOTES), "years": years})()
    # The profile loved 200 recent titles and no old ones.
    judgements = {title_ids[index]: {"verdict": "loved"} for index in rng.choice(np.arange(count // 2, count), 200, replace=False)}

    sample = recommend.explore_sample(fake_graph, fake_catalog, "alex", judgements)
    old_share = np.mean(years[sample] < 2000)
    assert old_share < 0.2



def test_diversify_pushes_near_duplicates_down_and_keeps_the_leader():
    pick = lambda title, score: recommend.Recommendation(title, "movie", score, [])  # noqa: E731
    picks = [pick("a1", 10), pick("a2", 9), pick("b1", 8), pick("a3", 7)]
    # a1, a2, a3 are near-duplicates of each other; b1 is unrelated.
    similarity = np.array([
        [1.0, 0.8, 0.0, 0.8],
        [0.8, 1.0, 0.0, 0.8],
        [0.0, 0.0, 1.0, 0.0],
        [0.8, 0.8, 0.0, 1.0],
    ])
    assert [p.title_id for p in recommend.diversify(picks, similarity)] == ["a1", "b1", "a2", "a3"]
    assert [p.title_id for p in recommend.diversify(picks, similarity, strength=0.0)] == ["a1", "a2", "b1", "a3"]
    assert recommend.diversify([], np.zeros((0, 0))) == []
    assert [p.title_id for p in recommend.diversify(picks[:1], np.ones((1, 1)))] == ["a1"]


def test_era_rises_from_1985_to_2000_and_is_neutral_when_unknown(title_graph_and_catalog):
    _, catalog = title_graph_and_catalog
    years = np.array([1970, 1985, 1992, 2000, 2024, 0])
    era = np.where(years > 0, np.clip((years - recommend.ERA_START) / recommend.ERA_SPAN, 0, 1), 0.5)
    assert era.tolist() == pytest.approx([0.0, 0.0, 7 / 15, 1.0, 1.0, 0.5])
    assert catalog.era.tolist() == pytest.approx([1.0] * len(catalog.era))  # Every fixture title is from 2000.


def test_spin_offs_of_judged_titles_are_scored_lower(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    names = catalog.names.copy()
    names[title_graph.title_index("m2")] = "Liked: The Minisodes"
    spun = replace(catalog, names=names, spinoff_prefix=np.array([str(n).split(": ", 1)[0] if ": " in str(n) else "" for n in names]))

    plain = recommend.blend_profiles(title_graph, catalog, {"alex": ALEX}, ["alex"])
    penalized = recommend.blend_profiles(title_graph, spun, {"alex": ALEX}, ["alex"])
    second = title_graph.title_index("m2")
    assert penalized.scores[second] == pytest.approx(plain.scores[second] * recommend.KNOWN_FRANCHISE_FACTOR)


def test_mmr_order_starts_from_a_given_penalty():
    scores = np.array([10.0, 9.0, 8.0])
    similarity = np.eye(3)
    # Without a penalty, score order. With the first candidate already "on screen", it goes last.
    assert recommend.mmr_order(scores, similarity) == [0, 1, 2]
    assert recommend.mmr_order(scores, similarity, penalty=np.array([1.0, 0.0, 0.0])) == [1, 2, 0]


def test_catalog_cards_carry_vibes(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    assert catalog.vibes == [[] for _ in title_graph.title_ids]  # No title_vibes table in the fixture.
    tagged = replace(catalog, vibes=[["tense"] if title_id == "s1" else [] for title_id in title_graph.title_ids])
    output = picks_json.catalogs(title_graph, tagged, {"alex": ALEX})
    assert output["profiles"]["alex"]["series"][0]["vibes"] == ["tense"]


def test_catalog_cards_carry_keyword_matches(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    assert catalog.keywords == [[] for _ in title_graph.title_ids]  # No tmdb_keywords table in the fixture.
    flagged = replace(catalog, keywords=[["rape"] if title_id == "s1" else [] for title_id in title_graph.title_ids])
    output = picks_json.catalogs(title_graph, flagged, {"alex": ALEX})
    assert output["profiles"]["alex"]["series"][0]["keywords"] == ["rape"]
    assert output["keywords"] == {"s1": ["rape"]}


def test_hub_factors_damp_only_seeds_above_the_median_mass():
    similarities = np.array([
        [1.0, 1.0, 1.0, 1.0],  # mass 4: the hub.
        [1.0, 1.0, 0.0, 0.0],  # mass 2: the median.
        [0.5, 0.5, -1.0, 0.0],  # mass 1: negatives do not count; sparse seeds are not boosted.
    ])
    assert recommend.hub_factors(similarities, damping=1.0).tolist() == pytest.approx([0.5, 1.0, 1.0])
    assert recommend.hub_factors(similarities, damping=0.5).tolist() == pytest.approx([0.5 ** 0.5, 1.0, 1.0])
    assert recommend.hub_factors(similarities, damping=0.0).tolist() == [1.0, 1.0, 1.0]
    assert recommend.hub_factors(np.zeros((2, 3)), damping=1.0).tolist() == [1.0, 1.0]


def test_score_profile_applies_hub_factors_to_each_seed(title_graph_and_catalog):
    title_graph, _ = title_graph_and_catalog
    weights = recommend.seed_weights(ALEX)
    seeds = np.array([title_graph.title_index(title_id) for title_id in weights])
    neighbors, similarities = recommend.seed_neighbors(title_graph, seeds)
    expected = np.zeros(len(title_graph.title_ids))
    factors = recommend.hub_factors(similarities, damping=1.0)
    np.add.at(expected, neighbors, (np.array(list(weights.values())) * factors)[:, None] * similarities)

    damped, _ = recommend.score_profile(title_graph, weights, hub_damping=1.0)
    assert damped == pytest.approx(expected)
    assert factors.min() < 1.0  # The fixture has a hub, so the check is not trivial.


def test_rating_weights_rank_scale_spreads_ties_by_mid_rank():
    weights = recommend.rating_weights(np.array([6.0, 7.0, 7.0, 7.0, 8.0]), scale="rank")
    assert weights[1] == weights[2] == weights[3] == pytest.approx(0.0)
    assert weights[0] == pytest.approx(-weights[4])
    assert weights[0] == pytest.approx(norm.ppf(0.1))


def test_rating_weights_shrink_mid_ratings_only():
    ratings = np.array([2.0, 6.0, 7.0, 7.0, 8.0, 10.0])
    full = recommend.rating_weights(ratings)
    shrunk = recommend.rating_weights(ratings, mid_weight=0.5)
    mid = np.abs(full) < recommend.MID_BAND
    assert mid.any() and (~mid).any()
    assert shrunk[mid] == pytest.approx(0.5 * full[mid])
    assert shrunk[~mid] == pytest.approx(full[~mid])


def test_rating_of_averages_the_first_rating_and_rerates():
    assert recommend.rating_of({"verdict": "loved"}) is None
    assert recommend.rating_of({"rating": 7}) == 7
    assert recommend.rating_of({"rating": 7, "rerates": [{"rating": 5}, {"rating": 6}]}) == 6
