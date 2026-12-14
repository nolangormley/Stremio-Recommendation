"""Rows of titles like one liked title, for the "Because you liked <title>" Stremio rows.

The engine writes a short row for each of a profile's favorite titles; the
addon shows one seed per day (see `lib/rotation.js`).
"""

import numpy as np

from engine.graph import Graph, blended_similarity
from engine.links import link_phrase
from engine.recommend import Blend, Catalog, Recommendation, seed_weights, settled

# A seed must be rated at least this many standard deviations above the profile mean.
MIN_SEED_WEIGHT = 1.0
SEEDS_PER_KIND = 30
PICKS_PER_SEED = 20
# A seed with fewer picks than this gets no row.
MIN_PICKS = 10
# The nearest titles of the seed that are ranked; the rest are too far to explain by the seed.
NEIGHBOR_POOL = 200
# How much the profile's own score (priors included, 0-1) adds to the seed similarity (scaled to 0-1).
PROFILE_WEIGHT = 0.5
# The household does not watch older titles. A title with an unknown year (0) stays.
MIN_YEAR = 1990


def liked_seeds(
    graph: Graph, catalog: Catalog, judgements: dict[str, dict], kind: str,
    holdout_ids: frozenset[str] | None = None,
) -> list[int]:
    """The profile's favorite titles of one kind, as graph indices: highest weight first, then most recently rated."""
    weights = seed_weights(judgements, holdout_ids=holdout_ids)
    liked = [
        title_id for title_id, weight in weights.items()
        if weight >= MIN_SEED_WEIGHT and title_id in judgements and settled(judgements[title_id])
    ]
    index_of = {str(title_id): index for index, title_id in enumerate(graph.title_ids)}
    liked = [title_id for title_id in liked if title_id in index_of and catalog.kinds[index_of[title_id]] == kind]
    liked.sort(key=lambda title_id: judgements[title_id].get("ratedAt") or "", reverse=True)
    liked.sort(key=lambda title_id: weights[title_id], reverse=True)
    return [index_of[title_id] for title_id in liked[:SEEDS_PER_KIND]]


def seed_row(graph: Graph, catalog: Catalog, blend: Blend, seed: int, similarity: np.ndarray, count: int) -> list[Recommendation]:
    """Unjudged titles of the seed's kind, ranked by similarity to the seed plus the profile score.

    `similarity` is the seed's column of `blended_similarity`. One title per TMDB collection is kept.
    """
    allowed = (catalog.kinds == catalog.kinds[seed]) & ~blend.judged & (similarity > 0) & ((catalog.years >= MIN_YEAR) | (catalog.years == 0))
    candidates = np.flatnonzero(allowed)
    candidates = candidates[np.argsort(-similarity[candidates])[:NEIGHBOR_POOL]]
    if not candidates.size:
        return []
    top_profile = blend.scores.max()
    profile = blend.scores[candidates] / top_profile if top_profile > 0 else np.zeros(len(candidates))
    scores = similarity[candidates] / similarity[candidates].max() + PROFILE_WEIGHT * profile

    picked: list[Recommendation] = []
    seen_collections: set[int] = set()
    for order in np.argsort(-scores):
        candidate = int(candidates[order])
        collection = int(catalog.collections[candidate])
        if collection >= 0:
            if collection in seen_collections:
                continue
            seen_collections.add(collection)
        picked.append(Recommendation(
            title_id=str(graph.title_ids[candidate]),
            kind=str(catalog.kinds[candidate]),
            score=float(scores[order]),
            because=[str(graph.title_ids[seed])],
            link=link_phrase(graph, seed, candidate),
        ))
        if len(picked) == count:
            break
    return picked


def seed_rows(
    graph: Graph, catalog: Catalog, judgements: dict[str, dict], blend: Blend, count: int = PICKS_PER_SEED,
    holdout_ids: frozenset[str] | None = None,
) -> dict[str, list[tuple[int, list[Recommendation]]]]:
    """Per kind ("movie", "series"), a (seed index, picks) pair for each liked seed with enough picks."""
    rows: dict[str, list[tuple[int, list[Recommendation]]]] = {}
    for kind in ("movie", "series"):
        seeds = liked_seeds(graph, catalog, judgements, kind, holdout_ids)
        similarity = blended_similarity(graph, np.array(seeds, dtype=np.int64)) if seeds else np.zeros((0, 0))
        rows[kind] = [
            (seed, picks)
            for column, seed in enumerate(seeds)
            if len(picks := seed_row(graph, catalog, blend, seed, similarity[:, column], count)) >= MIN_PICKS
        ]
    return rows
