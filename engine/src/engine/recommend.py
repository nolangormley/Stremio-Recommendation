"""Personal recommendations from the judgements in the addon's ratings.json.

Each judged title is a seed. A rating counts by its distance from the
profile's own mean, in standard deviations, so a profile that rates
everything 6-8 still gets clear likes and dislikes. "Not interested" is a
strong negative seed. "Haven't seen" carries no taste signal: those titles
are not seeds, but they can be recommended.

A candidate scores the sum, over its seeds, of seed weight times blended
similarity. Each seed adds to its nearest neighbors only, so a long tail
of weak similarities does not add noise.
"""

import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np

from engine.graph import CORATING_MIX, Graph, blended_similarity

# NOT_INTERESTED_WEIGHT is in standard deviations of the profile's ratings.
# POPULARITY_PRIOR is added times each title's popularity (0-1) before each
# member's scores are scaled. Both were tuned with `engine evaluate` on 2026-10-03.
NOT_INTERESTED_WEIGHT = -0.75
POPULARITY_PRIOR = 0.5
NEIGHBORS_PER_SEED = 100
MIN_AVG_RATING = 6.0
# Score multiplier for a title in a franchise (TMDB collection) that the profile
# already judged. The profile knows that the next sequel exists.
KNOWN_FRANCHISE_FACTOR = 0.5
SEED_BLOCK = 200
EXPLAIN = 3


@dataclass(frozen=True)
class Catalog:
    """Title metadata, aligned with Graph.title_ids."""

    kinds: np.ndarray
    names: np.ndarray
    years: np.ndarray  # 0 when unknown
    avg_ratings: np.ndarray
    popularity: np.ndarray  # log(IMDb votes), scaled to 0-1
    collections: np.ndarray  # TMDB collection id, or -1


@dataclass(frozen=True)
class Recommendation:
    title_id: str
    kind: str
    score: float
    because: list[str]  # The liked seeds that contribute most, as title ids.


def load_profiles(ratings_path: Path) -> dict[str, dict[str, dict]]:
    return json.loads(ratings_path.read_text())["profiles"]


def load_catalog(con: duckdb.DuckDBPyConnection, graph: Graph) -> Catalog:
    has_tmdb = con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'tmdb_titles'").fetchone()[0]
    collection = "coalesce(tmdb_titles.collection_id, -1)" if has_tmdb else "-1"
    join = "LEFT JOIN tmdb_titles USING (title_id)" if has_tmdb else ""
    rows = con.execute(f"""
        SELECT titles.kind, titles.name, coalesce(titles.start_year, 0) AS start_year,
            coalesce(titles.avg_rating, 0) AS avg_rating, ln(1 + coalesce(titles.num_votes, 0)) AS popularity,
            {collection} AS collection_id
        FROM titles {join} ORDER BY titles.title_id
    """).fetchnumpy()
    return Catalog(
        kinds=rows["kind"],
        names=rows["name"],
        years=rows["start_year"],
        avg_ratings=rows["avg_rating"],
        popularity=rows["popularity"] / max(rows["popularity"].max(), 1e-12),
        collections=rows["collection_id"],
    )


def seed_weights(
    judgements: dict[str, dict],
    not_interested: float = NOT_INTERESTED_WEIGHT,
    unseen: float = 0.0,
    watched: frozenset[str] = frozenset(),
    watched_weight: float = 0.0,
) -> dict[str, float]:
    """Seed weight per title. `watched` titles without a judgement get `watched_weight`."""
    ratings = np.array([judgement["rating"] for judgement in judgements.values() if judgement.get("rating") is not None])
    mean = ratings.mean() if ratings.size else 0.0
    spread = ratings.std() if ratings.size > 1 else 0.0
    spread = spread or 1.0

    weights = {title_id: watched_weight for title_id in watched if title_id not in judgements}
    for title_id, judgement in judgements.items():
        if judgement.get("rating") is not None:
            weights[title_id] = (judgement["rating"] - mean) / spread
        elif judgement.get("notInterested"):
            weights[title_id] = not_interested
        elif judgement.get("unseen"):
            weights[title_id] = unseen
    return {title_id: weight for title_id, weight in weights.items() if weight != 0}


def seed_neighbors(
    graph: Graph, seeds: np.ndarray, keep: int = NEIGHBORS_PER_SEED, mix: float = CORATING_MIX
) -> tuple[np.ndarray, np.ndarray]:
    """The `keep` nearest titles of each seed, as (seeds, keep) index and similarity arrays, nearest first."""
    keep = min(keep, len(graph.title_ids) - 1)
    neighbors = np.empty((len(seeds), keep), dtype=np.int64)
    similarities = np.empty((len(seeds), keep))
    for start in range(0, len(seeds), SEED_BLOCK):
        block = seeds[start:start + SEED_BLOCK]
        similarity = blended_similarity(graph, block, mix)
        nearest = np.argpartition(-similarity, keep - 1, axis=0)[:keep]
        nearest_similarity = np.take_along_axis(similarity, nearest, axis=0)
        order = np.argsort(-nearest_similarity, axis=0)
        neighbors[start:start + len(block)] = np.take_along_axis(nearest, order, axis=0).T
        similarities[start:start + len(block)] = np.take_along_axis(nearest_similarity, order, axis=0).T
    return neighbors, similarities


def score_profile(
    graph: Graph, weights: dict[str, float], keep: int = NEIGHBORS_PER_SEED, mix: float = CORATING_MIX
) -> tuple[np.ndarray, dict[int, list[tuple[float, int]]]]:
    """Return a score per title, plus the positive (contribution, seed index) pairs per candidate."""
    index_of = {title_id: index for index, title_id in enumerate(graph.title_ids)}
    pairs = [(index_of[title_id], weight) for title_id, weight in weights.items() if title_id in index_of]
    scores = np.zeros(len(graph.title_ids))
    reasons: dict[int, list[tuple[float, int]]] = defaultdict(list)
    if not pairs:
        return scores, reasons

    seeds = np.array([index for index, _ in pairs])
    seed_weight = np.array([weight for _, weight in pairs])
    neighbors, similarities = seed_neighbors(graph, seeds, keep, mix)
    contributions = seed_weight[:, None] * similarities
    np.add.at(scores, neighbors, contributions)
    for row in np.flatnonzero(seed_weight > 0):
        for candidate, contribution in zip(neighbors[row], contributions[row]):
            if contribution > 0:
                reasons[int(candidate)].append((float(contribution), int(seeds[row])))
    return scores, reasons


def recommend(
    graph: Graph,
    catalog: Catalog,
    profiles: dict[str, dict[str, dict]],
    members: list[str],
    count: int = 50,
    exclude: frozenset[str] = frozenset(),
) -> dict[str, list[Recommendation]]:
    """Top titles per kind ("movie", "series") for one profile, or a blend of several.

    For a blend, the score of each member is scaled to its own maximum, then
    the scores are averaged. Thus a member with more ratings does not
    outweigh the others. A title that any member judged is left out. The
    popularity prior only reorders titles with positive taste evidence from
    at least one member, so that every pick has a reason.
    """
    blended = np.zeros(len(graph.title_ids))
    evidence = np.zeros(len(graph.title_ids), dtype=bool)
    reasons: dict[int, list[tuple[float, int]]] = defaultdict(list)
    judged: set[str] = set(exclude)
    for member in members:
        judgements = profiles[member]
        judged.update(judgements)
        scores, member_reasons = score_profile(graph, seed_weights(judgements))
        evidence |= scores > 0
        scores = scores + POPULARITY_PRIOR * catalog.popularity
        top = scores.max()
        blended += scores / top if top > 0 else scores
        for candidate, pairs in member_reasons.items():
            reasons[candidate].extend(pairs)
    blended /= len(members)

    judged_mask = np.isin(graph.title_ids, list(judged))
    known_collections = np.unique(catalog.collections[judged_mask & (catalog.collections >= 0)])
    blended[np.isin(catalog.collections, known_collections)] *= KNOWN_FRANCHISE_FACTOR

    allowed = evidence & (blended > 0) & (catalog.avg_ratings >= MIN_AVG_RATING) & ~judged_mask

    results: dict[str, list[Recommendation]] = {}
    for kind in ("movie", "series"):
        picked: list[Recommendation] = []
        seen_collections: set[int] = set()
        candidates = np.flatnonzero(allowed & (catalog.kinds == kind))
        for candidate in candidates[np.argsort(-blended[candidates])]:
            collection = int(catalog.collections[candidate])
            if collection >= 0:
                if collection in seen_collections:
                    continue
                seen_collections.add(collection)
            because = list(dict.fromkeys(str(graph.title_ids[seed]) for _, seed in sorted(reasons[int(candidate)], reverse=True)))
            picked.append(Recommendation(
                title_id=str(graph.title_ids[candidate]),
                kind=kind,
                score=float(blended[candidate]),
                because=because[:EXPLAIN],
            ))
            if len(picked) == count:
                break
        results[kind] = picked
    return results


def catalogs(
    graph: Graph,
    catalog: Catalog,
    profiles: dict[str, dict[str, dict]],
    count: int = 50,
    exclude: frozenset[str] = frozenset(),
) -> dict:
    """JSON-ready picks for each profile and, with two or more profiles, for the household."""
    index_of = {title_id: index for index, title_id in enumerate(graph.title_ids)}

    def describe(results: dict[str, list[Recommendation]]) -> dict[str, list[dict]]:
        return {
            kind: [
                {
                    "id": item.title_id,
                    "name": str(catalog.names[index_of[item.title_id]]),
                    "year": int(catalog.years[index_of[item.title_id]]) or None,
                    "score": round(item.score, 4),
                    "because": [str(catalog.names[index_of[seed]]) for seed in item.because],
                }
                for item in items
            ]
            for kind, items in results.items()
        }

    output: dict = {
        "profiles": {name: describe(recommend(graph, catalog, profiles, [name], count, exclude)) for name in profiles}
    }
    if len(profiles) > 1:
        output["household"] = describe(recommend(graph, catalog, profiles, list(profiles), count, exclude))
    return output
