"""Order titles within one rating level from "which did you like more?" answers.

The deck asks about two titles with the same rating. A winner lists the loser
in `beats`; a tie is listed in `ties` of one title and counts as half a win for
each. A Bradley-Terry fit (minorization-maximization) gives each compared
title a strength. Each title also plays PRIOR_GAMES virtual games against an
average title and wins half of them, so a single answer moves it only a little.
The rating offset is `spread * tanh(log strength)`, so it stays inside
(-spread, spread) and never moves a title past the next rating level.
"""

import math
from collections import defaultdict

PRIOR_GAMES = 2.0
ITERATIONS = 100


def games(judgements: dict[str, dict]) -> list[tuple[str, str, float]]:
    """(winner, loser, weight) per answer between two rated titles; a tie gives both directions at 0.5."""
    rated = {title_id for title_id, judgement in judgements.items() if judgement.get("rating") is not None}
    result = []
    for title_id, judgement in judgements.items():
        if title_id not in rated:
            continue
        result += [(title_id, other, 1.0) for other in judgement.get("beats", []) if other in rated]
        for other in judgement.get("ties", []):
            if other in rated:
                result += [(title_id, other, 0.5), (other, title_id, 0.5)]
    return result


def strengths(game_list: list[tuple[str, str, float]]) -> dict[str, float]:
    """Bradley-Terry strength per title; an average title has strength 1."""
    wins: dict[str, float] = defaultdict(lambda: PRIOR_GAMES / 2)
    opponents: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for winner, loser, weight in game_list:
        wins[winner] += weight
        wins[loser] += 0.0
        opponents[winner].append((loser, weight))
        opponents[loser].append((winner, weight))

    strength = dict.fromkeys(wins, 1.0)
    for _ in range(ITERATIONS):
        strength = {
            title: wins[title] / (
                PRIOR_GAMES / (strength[title] + 1.0)
                + sum(weight / (strength[title] + strength[other]) for other, weight in opponents[title])
            )
            for title in strength
        }
    return strength


def offsets(judgements: dict[str, dict], spread: float) -> dict[str, float]:
    """Rating offset per compared title, in rating points."""
    if not spread:
        return {}
    return {title: spread * math.tanh(math.log(value)) for title, value in strengths(games(judgements)).items()}
