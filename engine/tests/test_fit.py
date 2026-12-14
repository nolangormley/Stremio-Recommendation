import numpy as np
import pytest

from engine import evaluate, fit, graph, recommend
from tests.test_recommend import ALEX, title_graph_and_catalog  # noqa: F401 (fixture)


def test_components_sum_to_the_blended_similarity(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    cache = fit.build_cache(title_graph, sorted(ALEX), catalog, keep=5)
    start = fit.starting_weights(cache, graph.TYPE_WEIGHTS, graph.CORATING_WEIGHT, graph.TMDB_RECS_WEIGHT, {})

    for row, seed_id in enumerate(cache.seed_ids):
        index = title_graph.title_index(seed_id)
        blended = graph.blended_similarity(title_graph, np.array([index]))[:, 0]
        summed = cache.components[row] @ start[:len(cache.names)]
        assert summed == pytest.approx(blended[cache.neighbors[row]], abs=1e-9)


def test_fold_matrix_matches_production_scoring(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    cache = fit.build_cache(title_graph, sorted(ALEX), catalog, keep=5)
    weights = recommend.seed_weights(ALEX)
    start = fit.starting_weights(cache, graph.TYPE_WEIGHTS, graph.CORATING_WEIGHT, graph.TMDB_RECS_WEIGHT, {})

    matrix = fit.fold_matrix(cache, weights)
    production, _ = recommend.score_profile(title_graph, weights, keep=5, hub_damping=0.0)
    assert matrix @ start == pytest.approx(production)


def test_fit_weights_separates_a_clear_signal():
    # Component 0 separates liked from negative; component 1 is noise.
    rng = np.random.default_rng(0)
    matrix = rng.random((40, 2))
    matrix[:20, 0] += 1.0
    fold = evaluate.Fold(train={}, liked=np.arange(20), negative=np.arange(20, 40), negative_rated=np.array([], dtype=np.int64), liked_rated=np.arange(20))
    start = np.array([1.0, 1.0])

    fitted = fit.fit_weights([matrix], [fold], start, l2=0.0)
    assert fitted[0] > fitted[1]
    assert evaluate.auc((matrix @ fitted)[:20], (matrix @ fitted)[20:]) >= evaluate.auc((matrix @ start)[:20], (matrix @ start)[20:])


def test_pairwise_loss_gradient_matches_finite_differences():
    rng = np.random.default_rng(1)
    pairs = [(rng.random((6, 3)), rng.random((7, 3)))]
    weights, start = rng.random(3), np.ones(3)
    loss, gradient = fit.pairwise_loss(weights, pairs, start, l2=0.01)
    for ii in range(3):
        step = np.zeros(3)
        step[ii] = 1e-6
        numeric = (fit.pairwise_loss(weights + step, pairs, start, 0.01)[0] - fit.pairwise_loss(weights - step, pairs, start, 0.01)[0]) / 2e-6
        assert gradient[ii] == pytest.approx(numeric, rel=1e-4, abs=1e-6)


def test_nested_cv_runs_on_the_fixture(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    judgements = {**ALEX, "m2": {"rating": 9}, "m3": {"rating": 4}, "m5": {"notInterested": True}, "s1": {"rating": 9}}
    cache = fit.build_cache(title_graph, sorted(judgements), catalog, keep=5)
    start = fit.starting_weights(cache, {}, graph.CORATING_WEIGHT, graph.TMDB_RECS_WEIGHT, {})
    baseline, fitted = fit.nested_cv(cache, title_graph, judgements, {}, catalog.kinds, start, folds=2, repeats=1)
    assert len(baseline) == len(fitted) == 2
    weights = fit.fit_all(cache, title_graph, judgements, {}, catalog.kinds, start, folds=2, repeats=1)
    assert set(fit.as_settings(cache, weights)) == {*cache.names, *cache.prior_names}



def test_kind_pairs_keep_only_same_kind_pairs():
    matrix = np.arange(12, dtype=float).reshape(6, 2)
    kinds = np.array(["movie", "movie", "series", "series", "movie", "series"])
    fold = evaluate.Fold(train={}, liked=np.array([0, 2]), negative=np.array([1, 3, 4, 5]), negative_rated=np.array([], dtype=np.int64), liked_rated=np.array([0, 2]))
    pairs = fit.kind_pairs(matrix, fold, kinds)
    assert [(p.shape[0], n.shape[0]) for p, n in pairs] == [(1, 2), (1, 2)]
    assert fit.kind_pairs(matrix, fold, None)[0][1].shape[0] == 4


def test_fit_keeps_the_fixed_candidate_topology(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    cache = fit.build_cache(title_graph, ["m1"], catalog, keep=5)
    row = cache.position["m1"]
    expected = set(cache.neighbors[row].tolist())
    matrix = fit.fold_matrix(cache, {"m1": 1.0})
    component_support = np.flatnonzero(np.abs(matrix[:, :len(cache.names)]).sum(axis=1) > 0)
    assert set(component_support.tolist()) <= expected
    assert fit.fit_weights([matrix], [evaluate.Fold(train={}, liked=np.array([0]), negative=np.array([1]), negative_rated=np.array([], dtype=np.int64), liked_rated=np.array([]))], np.ones(len(cache.names) + len(cache.prior_names))).shape == (len(cache.names) + len(cache.prior_names),)


def test_fold_matrix_carries_the_priors(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    cache = fit.build_cache(title_graph, sorted(ALEX), catalog, keep=5)
    matrix = fit.fold_matrix(cache, recommend.seed_weights(ALEX))
    assert matrix[:, -2] == pytest.approx(catalog.popularity)
    assert matrix[:, -1] == pytest.approx(catalog.era)
    start = fit.starting_weights(cache, {}, 0.0, 0.0, {"era": 2.0})
    assert start[-1] == 2.0 and start[-2] == 0.0
