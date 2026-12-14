from dataclasses import replace

import numpy as np
import pytest
from scipy import sparse

from engine import evaluate, recommend
from tests.test_recommend import ALEX, title_graph_and_catalog  # noqa: F401 (fixture)


def test_auc_counts_wins_and_half_ties():
    assert evaluate.auc(np.array([3.0, 2.0]), np.array([1.0, 0.0])) == 1.0
    assert evaluate.auc(np.array([1.0]), np.array([1.0])) == 0.5
    assert evaluate.auc(np.array([0.0, 2.0]), np.array([1.0])) == 0.5
    assert np.isnan(evaluate.auc(np.array([]), np.array([1.0])))


def test_folds_hide_each_labeled_title_once_per_repeat(title_graph_and_catalog):
    title_graph, _ = title_graph_and_catalog
    judgements = {**ALEX, "m2": {"notInterested": True}, "s1": {"unseen": True}}
    folds = evaluate.make_folds(title_graph, judgements, folds=2, repeats=3)

    assert len(folds) == 6
    for repeat in range(3):
        hidden = []
        for fold in folds[repeat * 2:(repeat + 1) * 2]:
            fold_hidden = [title_graph.title_ids[i] for i in np.concatenate([fold.liked, fold.negative])]
            assert not set(fold_hidden) & set(fold.train)
            hidden += fold_hidden
        # m1 is liked, m4 disliked, m2 not interested; m7 (at the mean) and s1 (unseen) are not labels.
        assert sorted(hidden) == ["m1", "m2", "m4"]
    assert all("s1" in fold.train for fold in folds)


def test_folds_leave_holdout_judgements_out_of_training_and_baselines(title_graph_and_catalog):
    title_graph, _ = title_graph_and_catalog
    judgements = {
        **ALEX,
        "m2": {"notInterested": True},
        "m3": {"rating": 10, "holdout": True},
        "m5": {"verdict": "want", "holdout": True},
    }
    folds = evaluate.make_folds(title_graph, judgements, folds=2, repeats=1)
    assert len(folds) == 2
    for fold in folds:
        assert "m3" not in fold.train and "m5" not in fold.train
        assert not {"m3", "m5"} & set(title_graph.title_ids[i] for i in np.concatenate([fold.liked, fold.negative]))
    weights = evaluate.without_holdout_ids({"m3": 1.0, "m5": 1.0, "m1": 0.5}, judgements)
    assert weights == {"m1": 0.5}


def test_folds_label_verdict_only_judgements(title_graph_and_catalog):
    title_graph, _ = title_graph_and_catalog
    judgements = {
        "m1": {"verdict": "loved"},
        "m2": {"verdict": "want"},
        "m4": {"verdict": "disliked"},
        "m7": {"verdict": "maybe"},
        "s1": {"notInterested": True},
    }
    folds = evaluate.make_folds(title_graph, judgements, folds=1, repeats=1)
    fold = folds[0]
    names = lambda indices: sorted(str(title_graph.title_ids[i]) for i in indices)  # noqa: E731
    assert names(fold.liked) == ["m1", "m2"]
    assert names(fold.negative) == ["m4", "s1"]
    assert fold.liked_rated.size == 0 and fold.negative_rated.size == 0
    assert not set(names(fold.liked) + names(fold.negative)) & set(fold.train)


def test_seed_ids_include_implicit_history_seeds_but_not_holdout():
    judgements = {"m1": {"rating": 9}, "m9": {"verdict": "want", "holdout": True}}
    history = [{"id": "m2", "type": "movie", "minutes": 100, "fraction": 1.0}, {"id": "m9", "type": "movie", "minutes": 100, "fraction": 1.0}]
    seeds = evaluate.seed_ids(judgements, frozenset({"m4"}), history)
    assert seeds == ["m1", "m2", "m4"]


def test_eval_scoring_matches_production_scoring(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    params = evaluate.Params(popularity=0.0, era=0.0, genre_quality=0.0, decade=0.0, floor=0.0)
    cache = evaluate.NeighborCache(title_graph, sorted(ALEX), catalog)
    weights = recommend.seed_weights(ALEX)

    production, _ = recommend.score_profile(title_graph, weights)
    assert cache.score(weights, params, ALEX) == pytest.approx(production)


def test_holdout_labels_use_only_test_set_answers(title_graph_and_catalog):
    title_graph, _ = title_graph_and_catalog
    judgements = {
        "m2": {"verdict": "want", "holdout": True},
        "m3": {"verdict": "loved", "holdout": True},
        "m5": {"notInterested": True, "holdout": True},
        "m6": {"verdict": "disliked", "holdout": True},
        "m7": {"verdict": "maybe", "holdout": True},
        "s1": {"verdict": "want"},  # Not a test answer.
    }
    positive, negative = evaluate.holdout_labels(title_graph, judgements)
    names = lambda indices: sorted(str(title_graph.title_ids[i]) for i in indices)  # noqa: E731
    assert names(positive) == ["m2", "m3"]
    assert names(negative) == ["m5", "m6"]


def test_holdout_labels_include_rated_answers(title_graph_and_catalog):
    title_graph, _ = title_graph_and_catalog
    judgements = {
        "m1": {"rating": 6},
        "m2": {"rating": 6},
        "m3": {"rating": 6},
        "m4": {"rating": 10, "holdout": True},
        "m5": {"rating": 2, "holdout": True},
        "m6": {"rating": 6, "holdout": True},
    }
    positive, negative = evaluate.holdout_labels(title_graph, judgements)
    names = lambda indices: sorted(str(title_graph.title_ids[i]) for i in indices)  # noqa: E731
    assert names(positive) == ["m4"]
    assert names(negative) == ["m5"]


def test_bootstrap_interval_handles_ties_and_is_repeatable():
    positive, negative = np.array([1.0, 1.0]), np.array([1.0, 0.0])
    assert evaluate.bootstrap_interval(positive, negative) == evaluate.bootstrap_interval(positive, negative)
    equal = evaluate.bootstrap_interval(np.array([1.0, 1.0]), np.array([1.0, 1.0]))
    assert equal == pytest.approx((0.5, 0.5))


def test_bootstrap_interval_brackets_the_auc():
    positive, negative = np.array([3.0, 2.5, 1.0, 2.0]), np.array([0.5, 1.5, 0.0, 2.2])
    low, high = evaluate.bootstrap_interval(positive, negative)
    assert low <= evaluate.auc(positive, negative) <= high
    assert evaluate.bootstrap_interval(positive, negative) == (low, high)  # Seeded, so repeatable.


def test_precision_and_ndcg_rank_held_out_positives_over_negatives():
    positive = np.array([3.0, 2.0, 1.0])
    negative = np.array([0.0, 0.5, 0.2])
    precision, ndcg = evaluate.precision_and_ndcg(positive, negative, 2)
    assert precision == 1.0
    assert ndcg == pytest.approx(1.0)

    # The best positive falls behind the negatives.
    precision, ndcg = evaluate.precision_and_ndcg(np.array([0.1]), np.array([3.0, 2.0]), 2)
    assert precision == 0.0 and ndcg == 0.0
    # One of the top two is relevant.
    precision, ndcg = evaluate.precision_and_ndcg(np.array([1.0]), np.array([2.0, 0.0]), 2)
    assert precision == 0.5 and 0 < ndcg < 1
    metric = evaluate.ranking_metric(np.array([3.0, 2.0]), np.array([1.0, 0.0]), 5)
    assert metric.k == 5 and metric.precision_low <= metric.precision <= metric.precision_high
    assert metric.ndcg_low <= metric.ndcg <= metric.ndcg_high


def test_diversity_metrics_count_collections_and_shared_similarity(title_graph_and_catalog):
    title_graph, catalog = title_graph_and_catalog
    together = np.array([title_graph.title_index("m2"), title_graph.title_index("m3")])
    share, similarity = evaluate.diversity_metrics(title_graph, catalog, together)
    assert share == 0.5  # m2 and m3 share one TMDB collection.
    assert similarity > 0  # Same director and collection.

    apart = np.array([title_graph.title_index("m1"), title_graph.title_index("m4")])
    share, similarity = evaluate.diversity_metrics(title_graph, catalog, apart)
    assert share == 1.0  # m1 has no collection and m4 has none either: both count separately.
    assert similarity == 0  # Different directors.

    # Dense title x title signals are indexed on both axes.
    count = len(title_graph.title_ids)
    first, second = together.tolist()
    corating = sparse.csr_matrix(([0.5, 0.5], ([first, second], [second, first])), shape=(count, count))
    linked = replace(title_graph, corating=corating)
    assert evaluate.intra_list_similarity(linked, together) == pytest.approx(
        evaluate.intra_list_similarity(title_graph, together) + 0.5 * evaluate.CORATING_WEIGHT
    )


def test_wilson_interval():
    low, high = evaluate.wilson_interval(5, 10)
    assert low < 0.5 < high
    assert evaluate.wilson_interval(0, 0) == (0.0, 1.0)
    low, high = evaluate.wilson_interval(0, 20)
    assert low == pytest.approx(0.0, abs=1e-9) and 0 < high < 0.2


def test_picks_report_compares_engine_and_exploration():
    judgements = {
        "a": {"verdict": "want", "source": "engine"},
        "b": {"verdict": "loved", "source": "engine"},
        "c": {"notInterested": True, "source": "engine"},
        "d": {"verdict": "maybe", "source": "engine"},
        "e": {"verdict": "want", "source": "explore"},
        "f": {"notInterested": True, "source": "explore"},
        "g": {"verdict": "fine", "source": "explore"},
        "h": {"verdict": "want"},  # No source: not a Feedback pick.
        "i": {"verdict": "pass", "source": "live"},
        "j": {"verdict": "want", "source": "live"},
    }
    report = evaluate.picks_report(judgements)
    assert report["engine"]["answers"] == 4 and report["engine"]["yes"] == 2 and report["engine"]["yes_rate"] == 0.5
    assert report["explore"]["answers"] == 3 and report["explore"]["fine"] == 1
    assert report["live"]["answers"] == 2 and report["live"]["pass"] == 1 and report["live"]["yes"] == 1
    for source in ("engine", "explore", "live"):
        row = report[source]
        bucket_sum = row["yes"] + row["not sure"] + row["fine"] + row["no"] + row["pass"] + row.get("other", 0)
        assert bucket_sum == row["answers"]
        assert 0.0 <= row["low"] <= row["high"] <= 1.0
    with_pass = evaluate.picks_report({"a": {"verdict": "pass", "source": "engine"}, "b": {"verdict": "want", "source": "engine"}})
    assert with_pass["engine"]["pass"] == 1 and with_pass["engine"]["yes"] == 1 and with_pass["engine"]["answers"] == 2


def test_rerate_report_measures_the_distance_to_the_first_rating():
    assert evaluate.rerate_report({"m1": {"rating": 7}}) is None
    report = evaluate.rerate_report({
        "m1": {"rating": 7, "rerates": [{"rating": 5}]},
        "m2": {"rating": 6, "rerates": [{"rating": 6}]},
        "m3": {"rating": 9},
    })
    assert report["count"] == 2
    assert report["drift"] == pytest.approx(-1.0)
    assert report["mae"] == pytest.approx(1.0)
    assert report["rmse"] == pytest.approx(np.sqrt(2))
    assert report["same"] == pytest.approx(0.5)
