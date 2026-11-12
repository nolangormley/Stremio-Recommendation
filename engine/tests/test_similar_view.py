from dataclasses import replace

import numpy as np
from scipy import sparse

from engine import recommend, remakes, similar_view
from tests.test_recommend import ALEX, title_graph_and_catalog  # noqa: F401 (pytest fixture)


def titles(title_graph, picks):
    return [str(title_graph.title_ids[index]) for index, _ in picks]


def index_of(title_graph, title_id):
    return int(np.flatnonzero(title_graph.title_ids == title_id)[0])


def test_similar_titles_keep_the_kind_and_one_title_per_collection(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    picks = titles(title_graph, similar_view.similar_titles(title_graph, catalog, index_of(title_graph, "m1"), 10))
    assert len({"m2", "m3"} & set(picks)) == 1
    assert "m6" in picks
    assert not {"m1", "m4", "m5", "s1"} & set(picks)


def test_similar_titles_leave_out_spin_offs_of_the_title(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    spinoff = np.where(title_graph.title_ids == "m6", "Liked", catalog.spinoff_prefix)
    picks = similar_view.similar_titles(title_graph, replace(catalog, spinoff_prefix=spinoff), index_of(title_graph, "m1"), 10)
    assert "m6" not in titles(title_graph, picks)


def test_similar_titles_with_a_profile_leave_out_its_judged_titles(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    blend = recommend.blend_profiles(title_graph, catalog, {"alex": ALEX}, ["alex"], frozenset({"m6"}))
    picks = titles(title_graph, similar_view.similar_titles(title_graph, catalog, index_of(title_graph, "m2"), 10, blend))
    assert picks == ["m3"]  # m1 is rated, m6 is watched; m3 shares m2's collection, which is no reason to hide it.


def test_find_title_prefers_exact_then_prefix_then_substring_then_votes(title_graph_and_catalog):
    _, catalog = title_graph_and_catalog
    names = [similar_view.normalize(str(name)) for name in catalog.names]

    def found(query, kind=None):
        return similar_view.find_title(catalog, names, query, kind)

    assert catalog.names[found("liked")] == "Liked"
    assert catalog.names[found("saga")] == "Saga One"  # Same votes; the first in id order.
    assert catalog.names[found("disliked")] == "Disliked"
    assert catalog.names[found("show", "series")] == "Show"
    assert found("show", "movie") is None
    assert found("") is None


def test_similar_titles_leave_out_other_versions_of_the_title(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    names = [similar_view.normalize(str(name)) for name in catalog.names]
    index = remakes.RemakeIndex(names=names, tails={index_of(title_graph, "m6"): ["of liked set in space"]})
    picks = similar_view.similar_titles(title_graph, catalog, index_of(title_graph, "m1"), 10, remakes=index)
    assert "m6" not in titles(title_graph, picks)


def test_co_ratings_count_only_for_titles_with_shared_content(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    liked, hub, shared = (index_of(title_graph, title_id) for title_id in ("m1", "m7", "m6"))
    corating = sparse.lil_matrix((len(title_graph.title_ids),) * 2)
    for other in (hub, shared):
        corating[liked, other] = corating[other, liked] = 0.9
    with_corating = replace(title_graph, corating=corating.tocsr())

    similarity = similar_view.gated_similarity(with_corating, liked)
    assert similarity[hub] == 0  # Co-rated with m1, but no shared director or genre.
    assert similarity[shared] > similar_view.gated_similarity(title_graph, liked)[shared]  # Shares director A.
    assert "m7" not in titles(title_graph, similar_view.similar_titles(with_corating, catalog, liked, 10))


def test_hub_factors_damp_titles_near_many_popular_titles(title_graph_and_catalog, monkeypatch):
    title_graph, catalog = title_graph_and_catalog
    monkeypatch.setattr(similar_view, "HUB_REFERENCES", 3)
    votes = {"m2": 9000, "m3": 8000, "m4": 7000}
    popular = replace(catalog, votes=np.array([votes.get(str(title_id), 100) for title_id in title_graph.title_ids]))

    factors = dict(zip(title_graph.title_ids, similar_view.hub_factors(title_graph, popular)))
    # m1 and m6 share director A with two references (m2, m3); the median reference is near one.
    assert np.isclose(factors["m1"], np.sqrt(0.5))
    assert np.isclose(factors["m6"], np.sqrt(0.5))
    assert all(factors[title_id] == 1 for title_id in ("m2", "m3", "m4", "m5", "m7", "s1"))
    assert (similar_view.hub_factors(title_graph, popular, damping=0) == 1).all()


def test_similar_titles_scale_candidates_by_their_hub_factor(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    hubs = np.where(title_graph.title_ids == "m6", 0.0, 1.0)
    picks = similar_view.similar_titles(title_graph, catalog, index_of(title_graph, "m1"), 10, hubs=hubs)
    assert "m6" not in titles(title_graph, picks)
