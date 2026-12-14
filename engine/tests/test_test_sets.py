import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from engine import evaluate, recommend, test_sets


def make_profile():
    fixed = [f"f{ii:02d}" for ii in range(60)]
    stale = [f"s{ii:02d}" for ii in range(20)]
    judgements = {}
    for position, title_id in enumerate(fixed):
        if position < 30:
            judgements[title_id] = {"verdict": "want", "holdout": True}
        elif position < 50:
            judgements[title_id] = {"verdict": "disliked", "holdout": True}
        else:
            judgements[title_id] = {"verdict": "maybe", "holdout": True}
    for position, title_id in enumerate(stale):
        if position < 10:
            judgements[title_id] = {"verdict": "want", "holdout": True}
        else:
            judgements[title_id] = {"notInterested": True, "holdout": True}
    # A new answer outside the legacy file still belongs to the fixed set by its marker.
    judgements["tagged"] = {"verdict": "want", "holdout": True, "testSet": True}
    return fixed, stale, judgements


def test_fixed_test_set_is_file_ids_plus_test_set_answers(tmp_path: Path):
    fixed, stale, judgements = make_profile()
    path = tmp_path / "test-sets.json"
    path.write_text(json.dumps({"alex": [{"id": title_id} for title_id in fixed]}))

    holdout = test_sets.resolve_holdout_ids(judgements, "alex", path)
    assert len(holdout) == 61
    assert set(fixed) <= holdout and "tagged" in holdout
    assert not (set(stale) & holdout)
    assert test_sets.stale_holdout_ids(judgements, holdout) == set(stale)

    # With an explicit fixed set, stale bare holdout flags are not holdouts.
    effective = test_sets.effective_holdout_ids(judgements, holdout)
    assert effective == holdout
    # Without one, legacy direct callers keep the bare holdout flag.
    legacy = test_sets.effective_holdout_ids(judgements)
    assert set(stale) <= legacy and set(fixed) <= legacy


def test_only_fixed_test_answers_are_holdouts_and_stale_ones_train():
    fixed, stale, judgements = make_profile()

    training = evaluate.training_judgements(judgements, frozenset(fixed))
    assert set(stale) <= set(training)
    assert not (set(fixed) & set(training))
    assert "tagged" not in training

    weights = {"f00": 1.0, "s00": 1.0, "f01": -1.0, "tagged": 1.0, "kept": 1.0}
    kept = evaluate.without_holdout_ids(weights, judgements, frozenset(fixed))
    assert kept == {"s00": 1.0, "kept": 1.0}

    seeds = evaluate.seed_ids(judgements, frozenset({"f02", "s01"}), [], frozenset(fixed))
    assert "s01" in seeds and "f02" not in seeds
    assert "tagged" not in seeds


def test_folds_leave_fixed_out_and_treat_stale_as_normal_labels():
    fixed, stale, judgements = make_profile()
    graph = SimpleNamespace(title_ids=np.array([*fixed, *stale, "tagged"]))
    folds = evaluate.make_folds(graph, judgements, folds=2, repeats=1, holdout_ids=frozenset(fixed))

    fixed_set, stale_set = set(fixed), set(stale)
    all_hidden = set()
    all_train = set()
    for fold in folds:
        train_ids = set(fold.train)
        hidden_ids = set(graph.title_ids[np.concatenate([fold.liked, fold.negative])].tolist())
        assert not (fixed_set & train_ids) and not (fixed_set & hidden_ids)
        assert hidden_ids <= stale_set  # Stale answers are normal CV labels.
        assert "tagged" not in train_ids and "tagged" not in hidden_ids
        all_hidden |= hidden_ids
        all_train |= train_ids
    assert all_hidden == stale_set
    assert stale_set & all_train


def test_holdout_labels_count_only_fixed_test_answers():
    fixed, stale, judgements = make_profile()
    graph = SimpleNamespace(title_ids=np.array([*fixed, *stale, "tagged"]))
    positive, negative = evaluate.holdout_labels(graph, judgements, frozenset(fixed))

    assert positive.size == 31  # 30 fixed wants plus the tagged want.
    assert negative.size == 20  # 20 fixed dislikes; the 10 stale negatives are ignored.
    names = set(graph.title_ids[np.concatenate([positive, negative])].tolist())
    assert not (names & set(stale))
    assert "tagged" in names


def test_seed_weights_use_the_fixed_set_not_stale_flags():
    base = {"m1": {"rating": 9}, "m4": {"rating": 5}, "m7": {"rating": 7}}
    combined = {
        **base,
        "f01": {"rating": 10, "holdout": True},
        "s01": {"rating": 2, "holdout": True},
        "tagged": {"verdict": "want", "holdout": True, "testSet": True},
    }
    weights = recommend.seed_weights(combined, holdout_ids=frozenset({"f01"}))
    assert "s01" in weights
    assert "f01" not in weights
    assert "tagged" not in weights
    assert weights["s01"] == recommend.seed_weights({**base, "s01": {"rating": 2}})["s01"]
