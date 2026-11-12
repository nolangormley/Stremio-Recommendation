"""The "Similar to this" list on a title's detail panel (/live and /rate).

It ranks the nearest titles of the same kind by graph similarity to the
title. With a profile, titles that the profile has settled (or watched) are
left out, and the profile's own score is added, as in the "Because you liked"
rows. One title per TMDB collection is kept, and the list is re-ranked by
maximal marginal relevance so that one cluster does not fill it.
"""

import re

import numpy as np

from engine.graph import Graph, blended_similarity
from engine.recommend import Blend, Catalog, mmr_order
from engine.remakes import RemakeIndex
from engine.seed_rows import NEIGHBOR_POOL

# How much the profile score (0-1) adds to the similarity (0-1). Lower than in the "Because you liked" rows,
# so that the list stays about the title.
PROFILE_WEIGHT = 0.25
# Without a profile, a small quality and popularity nudge (each 0-1) keeps obscure near-duplicates down.
QUALITY_WEIGHT = 0.15
POPULARITY_WEIGHT = 0.15
# Lower than the rows' DIVERSITY: the list is about one title, so a tight cluster is expected.
DIVERSITY = 0.3
# The list is chosen by maximal marginal relevance from this many top candidates per title asked for.
POOL_PER_TITLE = 3
# Co-ratings and TMDB links count in full only for a candidate whose content similarity (shared people, keywords,
# genres, networks) is at least this, and in proportion below it. Without the gate, co-rating hubs with no shared
# content (WALL·E, Saving Private Ryan after The Dark Knight) fill the list.
CONTENT_GATE = 0.1


def gated_similarity(graph: Graph, seed: int) -> np.ndarray:
    """The blended similarity to `seed`, with the co-rating and TMDB parts scaled by content agreement (see CONTENT_GATE)."""
    seeds = np.array([seed])
    content = blended_similarity(graph, seeds, corating_weight=0, tmdb_weight=0)[:, 0]
    linked = blended_similarity(graph, seeds)[:, 0] - content
    return content + linked * np.minimum(content / CONTENT_GATE, 1)


def similar_titles(
    graph: Graph, catalog: Catalog, seed: int, count: int, blend: Blend | None = None, remakes: RemakeIndex | None = None
) -> list[tuple[int, float]]:
    """Up to `count` (index, score) pairs of titles like `seed`, best first.

    With `remakes`, other versions of the same story are left out.
    """
    similarity = gated_similarity(graph, seed)
    allowed = (catalog.kinds == catalog.kinds[seed]) & (similarity > 0)
    allowed[seed] = False
    # Spin-offs named "<title>: ..." (minisodes, specials, stage versions).
    allowed &= catalog.spinoff_prefix != str(catalog.names[seed])
    if blend is not None:
        allowed &= ~blend.judged
    candidates = np.flatnonzero(allowed)
    candidates = candidates[np.argsort(-similarity[candidates])[:NEIGHBOR_POOL]]
    if remakes is not None:
        candidates = candidates[~remakes.same_story(seed, candidates)]
    if not candidates.size:
        return []

    scores = similarity[candidates] / similarity[candidates].max()
    if blend is not None and blend.scores.max() > 0:
        scores = scores + PROFILE_WEIGHT * blend.scores[candidates] / blend.scores.max()
    else:
        scores = scores + QUALITY_WEIGHT * catalog.genre_quality[candidates] + POPULARITY_WEIGHT * catalog.popularity[candidates]

    pool: list[int] = []
    seen_collections: set[int] = set()
    for order in np.argsort(-scores):
        collection = int(catalog.collections[candidates[order]])
        if collection >= 0:
            if collection in seen_collections:
                continue
            seen_collections.add(collection)
        pool.append(int(order))
        if len(pool) == count * POOL_PER_TITLE:
            break

    pool_indices = candidates[pool]
    between = blended_similarity(graph, pool_indices)[pool_indices]
    ranked = mmr_order(scores[pool], between, strength=DIVERSITY)[:count]
    return [(int(pool_indices[position]), float(scores[pool][position])) for position in ranked]


def normalize(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def find_title(catalog: Catalog, names: list[str], query: str, kind: str | None = None) -> int | None:
    """The best title for a typed name: an exact name, then a name that starts with it, then one that contains it.

    Ties go to the most-voted title. `names` are the catalog names, normalized.
    `kind` limits the search to "movie" or "series".
    """
    wanted = normalize(query)
    if not wanted:
        return None
    best: tuple[int, int, int] | None = None
    for index, normalized in enumerate(names):
        if kind and catalog.kinds[index] != kind:
            continue
        if normalized == wanted:
            rank = 0
        elif normalized.startswith(wanted):
            rank = 1
        elif wanted in normalized:
            rank = 2
        else:
            continue
        key = (rank, -int(catalog.votes[index]), index)
        if best is None or key < best:
            best = key
    return best[2] if best else None
