from types import SimpleNamespace

from engine import reasons

GRAPH = SimpleNamespace(title_ids=["t0", "t1", "t2", "t3", "t4"])
# Candidate 0 has four seeds; seed 2 is the strongest, then 3, 1 and 4.
REASONS = {0: [(0.2, 1), (0.9, 2), (0.5, 3), (0.1, 4), (0.3, 2)]}


def test_names_the_strongest_seeds_once():
    assert reasons.explain(GRAPH, REASONS, 0) == reasons.Explanation(["t2", "t3", "t1"], wanted=False)


def test_a_seen_lead_leaves_out_the_wants():
    assert reasons.explain(GRAPH, REASONS, 0, frozenset({3, 4})) == reasons.Explanation(["t2", "t1"], wanted=False)


def test_a_wanted_lead_names_only_wants_and_is_marked():
    assert reasons.explain(GRAPH, REASONS, 0, frozenset({2, 1})) == reasons.Explanation(["t2", "t1"], wanted=True)


def test_a_pick_without_seeds_has_no_explanation():
    assert reasons.explain(GRAPH, REASONS, 9, frozenset({2})) == reasons.Explanation([], wanted=False)
