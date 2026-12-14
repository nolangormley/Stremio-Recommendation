"""Resolve the fixed test set of a profile.

The fixed test set is the stored IDs in test-sets.json for the profile plus
every judgement tagged `testSet: true`. Legacy test answers carry only
`holdout: true`; their membership comes from test-sets.json. A bare `holdout`
flag outside the fixed set is stale and is treated as a normal judgement.
"""

import json
from collections.abc import Iterable, Mapping
from pathlib import Path

TEST_SETS_NAME = "test-sets.json"


def default_path(ratings_path: Path) -> Path:
    """The test-sets file next to the ratings file."""
    return ratings_path.with_name(TEST_SETS_NAME)


def load_test_sets(path: Path | None) -> dict[str, frozenset[str]]:
    """Stored test-set title IDs per profile. Missing or malformed files give no IDs."""
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    result: dict[str, frozenset[str]] = {}
    for profile, cards in data.items():
        if not isinstance(cards, list):
            continue
        result[str(profile)] = frozenset(
            card["id"] for card in cards if isinstance(card, dict) and isinstance(card.get("id"), str)
        )
    return result


def fixed_test_ids(judgements: Mapping[str, dict], test_ids: Iterable[str] = ()) -> frozenset[str]:
    """The fixed test-set IDs: the stored IDs union answers tagged `testSet`."""
    tagged = {
        title_id for title_id, judgement in judgements.items()
        if isinstance(judgement, dict) and judgement.get("testSet") is True
    }
    return frozenset(test_ids) | tagged


def resolve_holdout_ids(judgements: Mapping[str, dict], profile: str, path: Path | None = None) -> frozenset[str]:
    """The fixed test-set IDs for one profile, from its ratings and the test-sets file."""
    return fixed_test_ids(judgements, load_test_sets(path).get(profile, frozenset()))


def holdout_ids_by_profile(profiles: Mapping[str, Mapping[str, dict]], path: Path | None = None) -> dict[str, frozenset[str]]:
    """The fixed test-set IDs for every profile in a ratings file."""
    stored = load_test_sets(path)
    return {
        profile: fixed_test_ids(judgements, stored.get(profile, frozenset()))
        for profile, judgements in profiles.items()
    }


def effective_holdout_ids(judgements: Mapping[str, dict], holdout_ids: Iterable[str] | None = None) -> frozenset[str]:
    """The holdout IDs a function should use.

    With explicit holdout_ids (production callers pass the fixed test set),
    only those IDs and `testSet` answers are holdouts. Without them (direct
    calls and older tests), a bare `holdout` flag keeps its legacy meaning.
    """
    if holdout_ids is None:
        legacy = {title_id for title_id, judgement in judgements.items() if judgement.get("holdout")}
        return fixed_test_ids(judgements, legacy)
    return fixed_test_ids(judgements, holdout_ids)


def stale_holdout_ids(judgements: Mapping[str, dict], holdout_ids: Iterable[str] | None = None) -> frozenset[str]:
    """Judgements with a bare `holdout` flag that is not in the fixed test set."""
    holdouts = effective_holdout_ids(judgements, holdout_ids)
    return frozenset(
        title_id for title_id, judgement in judgements.items()
        if judgement.get("holdout") and title_id not in holdouts
    )
