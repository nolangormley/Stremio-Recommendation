from dataclasses import replace

import pytest

from engine import picks_json, recommend, seed_rows
from tests.test_recommend import ALEX, title_graph_and_catalog  # noqa: F401 (pytest fixture)


@pytest.fixture(autouse=True)
def short_rows(monkeypatch):
    monkeypatch.setattr(seed_rows, "MIN_PICKS", 1)


def blend_for(title_graph, catalog, judgements, exclude=frozenset()):
    return recommend.blend_profiles(title_graph, catalog, {"alex": judgements}, ["alex"], exclude)


def test_liked_seeds_keep_favorites_of_one_kind(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    judgements = {"m1": {"rating": 10}, "s1": {"rating": 10}, "m4": {"rating": 4}, "m5": {"rating": 4}, "m7": {"rating": 7}, "m2": {"verdict": "want"}}

    movies = seed_rows.liked_seeds(title_graph, catalog, judgements, "movie")
    series = seed_rows.liked_seeds(title_graph, catalog, judgements, "series")

    # m4 and m5 are disliked, m7 is at the mean, and a wanted title is not seen yet.
    assert [str(title_graph.title_ids[index]) for index in movies] == ["m1"]
    assert [str(title_graph.title_ids[index]) for index in series] == ["s1"]


def test_liked_seeds_put_higher_ratings_then_recent_ratings_first(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    judgements = {
        "m1": {"rating": 9, "ratedAt": "2026-10-01"},
        "m2": {"rating": 10, "ratedAt": "2026-09-01"},
        "m3": {"rating": 9, "ratedAt": "2026-10-20"},
        **{title_id: {"rating": 2} for title_id in ("m4", "m5", "m6", "m7")},
    }

    seeds = seed_rows.liked_seeds(title_graph, catalog, judgements, "movie")

    assert [str(title_graph.title_ids[index]) for index in seeds] == ["m2", "m3", "m1"]


def test_seed_row_lists_unjudged_neighbors_of_the_seed_with_a_link(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    rows = seed_rows.seed_rows(title_graph, catalog, ALEX, blend_for(title_graph, catalog, ALEX))

    [(seed, picks)] = rows["movie"]
    assert str(title_graph.title_ids[seed]) == "m1"
    titles = [pick.title_id for pick in picks]
    # m2 and m3 are one TMDB collection, so only one of them is listed.
    assert len({"m2", "m3"} & set(titles)) == 1
    assert "m6" in titles
    assert not {"m1", "m4", "m7", "s1"} & set(titles)
    assert all(pick.because == ["m1"] and pick.link == "director A" for pick in picks)
    assert rows["series"] == []


def test_seed_row_leaves_out_titles_before_the_minimum_year(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    years = catalog.years.copy()
    years[title_graph.title_index("m6")] = seed_rows.MIN_YEAR - 1
    catalog = replace(catalog, years=years)

    [(_, picks)] = seed_rows.seed_rows(title_graph, catalog, ALEX, blend_for(title_graph, catalog, ALEX))["movie"]

    assert "m6" not in [pick.title_id for pick in picks]


def test_seed_row_leaves_out_excluded_titles(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    blend = blend_for(title_graph, catalog, ALEX, exclude=frozenset({"m6"}))

    [(_, picks)] = seed_rows.seed_rows(title_graph, catalog, ALEX, blend)["movie"]

    assert "m6" not in [pick.title_id for pick in picks]


def test_seeds_with_too_few_picks_get_no_row(title_graph_and_catalog, monkeypatch):
    title_graph, catalog = title_graph_and_catalog
    monkeypatch.setattr(seed_rows, "MIN_PICKS", 10)

    assert seed_rows.seed_rows(title_graph, catalog, ALEX, blend_for(title_graph, catalog, ALEX))["movie"] == []


def test_catalogs_carry_the_because_rows(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog

    because = picks_json.catalogs(title_graph, catalog, {"alex": ALEX})["profiles"]["alex"]["because"]

    [row] = because["movie"]
    assert row["seed"]["id"] == "m1" and row["seed"]["name"] == "Liked"
    assert row["picks"][0]["because"] == ["Liked"]
    assert row["picks"][0]["link"] == "director A"
    assert because["series"] == []
