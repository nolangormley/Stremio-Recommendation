import pytest

from engine import pairwise, recommend


def test_games_count_wins_and_split_ties_between_rated_titles():
    judgements = {
        "a": {"rating": 7, "beats": ["b", "gone"]},
        "b": {"rating": 7, "ties": ["c"]},
        "c": {"rating": 7},
        "gone": {"unseen": True},
    }
    assert sorted(pairwise.games(judgements)) == [("a", "b", 1.0), ("b", "c", 0.5), ("c", "b", 0.5)]


def test_offsets_order_titles_and_stay_inside_the_spread():
    judgements = {
        "a": {"rating": 7, "beats": ["b", "c"]},
        "b": {"rating": 7, "beats": ["c"]},
        "c": {"rating": 7},
    }
    nudge = pairwise.offsets(judgements, 0.4)
    assert nudge["a"] > nudge["b"] > nudge["c"]
    assert all(abs(value) < 0.4 for value in nudge.values())
    assert pairwise.offsets(judgements, 0.0) == {}


def test_a_single_answer_moves_titles_a_little_and_symmetrically():
    nudge = pairwise.offsets({"a": {"rating": 7, "beats": ["b"]}, "b": {"rating": 7}}, 0.4)
    assert nudge["a"] == pytest.approx(-nudge["b"])
    assert 0.05 < nudge["a"] < 0.3


def test_seed_weights_break_ties_with_answers():
    judgements = {"a": {"rating": 7, "beats": ["b"]}, "b": {"rating": 7}, "c": {"rating": 4}, "d": {"rating": 9}}
    weights = recommend.seed_weights(judgements)
    assert weights["a"] > weights["b"]
    assert recommend.seed_weights(judgements, pair_spread=0.0)["a"] == pytest.approx(recommend.seed_weights(judgements, pair_spread=0.0)["b"])
