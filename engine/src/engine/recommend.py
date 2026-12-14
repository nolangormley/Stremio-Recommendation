"""Personal recommendations from the judgements in the addon's ratings.json.

Each judged title is a seed. A rating counts by its distance from the
profile's own mean, in standard deviations, so a profile that rates
everything 6-8 still gets clear likes and dislikes. "Not interested" is a
negative seed. A feedback verdict (loved, fine, disliked, want) has a fixed
weight. "Haven't seen" and "dismissed" carry no taste signal. A judgement
in the profile's fixed test set is never a seed; a stale `holdout` flag outside
it is an ordinary judgement.

A title the profile has seen or refused is never recommended. A title it has
not seen ("haven't seen", "want") can be.

A candidate scores the sum, over its seeds, of seed weight times blended
similarity. Each seed adds to its nearest neighbors only, so a long tail
of weak similarities does not add noise.
"""

import json
import zlib
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
from scipy.stats import norm

from engine import content_warnings, pairwise, test_sets
from engine.formats import DROP_IN
from engine.graph import CORATING_WEIGHT, TONE_WEIGHT, Graph, blended_similarity
from engine.links import link_phrase
from engine.reasons import explain

# NOT_INTERESTED_WEIGHT is in standard deviations of the profile's ratings
# (tuned with `engine evaluate`, 2026-10-03). POPULARITY_PRIOR is added times
# each title's popularity (0-1) before each member's scores are scaled
# (fitted by `engine fit`, 2026-10-09; raised to 3.0 with HUB_DAMPING on
# 2026-10-28, which keeps recall at the level it had before the damping).
NOT_INTERESTED_WEIGHT = -0.75
# How a rating becomes a seed weight. "z": distance from the profile mean in
# standard deviations. "rank": the rating's mid-rank percentile in the
# profile's history, mapped to the normal scale, so ties in a 6-8 bunch spread out.
RATING_SCALE = "z"
# Times the weight of a rating within MID_BAND standard deviations of the mean.
# Mid ratings are the least repeatable (Amatriain 2009).
MID_RATING_WEIGHT = 1.0
MID_BAND = 1.0
# Largest rating offset from "which did you like more?" answers (see pairwise.py).
PAIR_SPREAD = 0.4
POPULARITY_PRIOR = 3.0
# ERA_PRIOR is added times each title's era (0 for releases up to ERA_START,
# rising to 1 by ERA_START + ERA_SPAN, 0.5 when the year is unknown). Swept and
# fitted on 2026-10-09; the first prior that improved ranking within a kind.
ERA_PRIOR = 2.0
ERA_START = 1985
ERA_SPAN = 15
# Swept on 2026-10-09: monotone gains to 300, flat beyond.
NEIGHBORS_PER_SEED = 300
# A seed with a large neighborhood mass (a long network series shares crew with
# hundreds of titles) adds to many titles strongly and fills a row with one
# cluster. Each seed above the median mass has its contributions multiplied by
# (median mass / own mass) ** HUB_DAMPING, so the seed weight decides the pull,
# not the mass. Swept on 2026-10-28 with POPULARITY_PRIOR 3.0: AUC 0.868 -> 0.882.
HUB_DAMPING = 1.0
# GENRE_QUALITY_PRIOR is added times genre_quality (see GENRE_QUALITY_SQL). It replaced
# a hard IMDb floor of 6.0 on 2026-10-30: the floor hid 7% of the liked titles, and
# AUC was 0.892 with this prior and no floor, 0.855 with the floor.
GENRE_QUALITY_PRIOR = 1.0
# A title's IMDb rating as a percentile (0-1) within each of its genres and its
# kind, averaged over its genres. IMDb voters rate whole genres low (reality TV),
# so the rank within the genre says more than the absolute rating.
GENRE_QUALITY_SQL = """
    SELECT title_id, avg(rank) AS genre_quality FROM (
        SELECT title_id, percent_rank() OVER (PARTITION BY kind, genre ORDER BY avg_rating) AS rank
        FROM (SELECT title_id, kind, avg_rating, unnest(genres) AS genre FROM titles WHERE avg_rating IS NOT NULL)
    ) GROUP BY title_id
"""
# Score multiplier for a title in a franchise (TMDB collection) that the profile
# already judged, or a spin-off named "<judged title>: ...". The profile knows
# that the next sequel exists.
KNOWN_FRANCHISE_FACTOR = 0.5
SPINOFF_MIN_NAME = 3
SEED_BLOCK = 200
# Diversity re-ranking (maximal marginal relevance): a pick's normalized score
# is reduced by DIVERSITY times its similarity to the picks already placed, so
# that one cluster (one director, one vibe) cannot fill the first screen.
DIVERSITY = 0.5
# Feedback verdicts, in the same SD units as ratings. "want" was swept on
# 2026-10-09 (monotone gains up to 1.5); it is kept below "loved".
VERDICT_WEIGHTS = {"loved": 1.5, "fine": 0.0, "disliked": -1.5, "want": 1.0, "maybe": 0.0, "pass": 0.0}
# "maybe" is "not sure" for an unseen title. "pass" is a thumbs-down on the live
# page: "not tonight", not a taste judgement, so it has no seed weight. Both
# leave the title recommendable.
UNSEEN_VERDICTS = {"want", "maybe", "pass"}
# Only "want" is real want intent for the want-list reason line and rotation.
WANT_VERDICT = "want"
# Implicit seeds from the Stremio history, for titles without a judgement, in
# the same SD units as verdicts. A finished movie, or a show with several
# episodes played, is a mild positive. A title abandoned early is a negative.
# Thresholds: a movie counts as finished at FINISHED_FRACTION of its runtime,
# and as abandoned below ABANDONED_FRACTION after ATTEMPT_MINUTES. A show is
# engaged at ENGAGED_EPISODES or ENGAGED_MINUTES, and abandoned after one
# episode or less with ATTEMPT_MINUTES to ABANDONED_MINUTES of viewing.
IMPLICIT_WEIGHTS = {"finished": 0.5, "engaged": 0.5, "abandoned": -0.75}
FINISHED_FRACTION = 0.85
ABANDONED_FRACTION = 0.5
ATTEMPT_MINUTES = 10
ENGAGED_EPISODES = 3
ENGAGED_MINUTES = 120
ABANDONED_MINUTES = 90
# The exploration sample: titles known well enough to judge from a poster.
EXPLORE_MIN_VOTES = 10_000
EXPLORE_COUNT = 300
# See decade_weights().
EXPLORE_PRIOR_COUNT = 20
EXPLORE_MIN_WEIGHT = 0.05


@dataclass(frozen=True)
class Catalog:
    """Title metadata, aligned with Graph.title_ids."""

    kinds: np.ndarray
    names: np.ndarray
    years: np.ndarray  # 0 when unknown
    avg_ratings: np.ndarray
    genre_quality: np.ndarray  # See genre_quality_sql().
    votes: np.ndarray
    popularity: np.ndarray  # log(IMDb votes), scaled to 0-1
    era: np.ndarray  # See ERA_PRIOR.
    spinoff_prefix: np.ndarray  # The part of the name before ": ", or "".
    vibes: list[list[str]]  # Mood words per title (see vibes.py); empty when untagged.
    collections: np.ndarray  # TMDB collection id, or -1
    formats: np.ndarray  # Series format (see formats.py), or "" for movies and unclassified titles.
    keywords: list[list[str]]  # TMDB keywords that flag sexual assault, per title (see content_warnings.py); empty when none.
    genres: list[list[str]]  # IMDb genres per title; empty when none.


@dataclass(frozen=True)
class Recommendation:
    title_id: str
    kind: str
    score: float
    because: list[str]  # The liked seeds that contribute most, as title ids.
    link: str | None = None  # How the first `because` seed links to the title (see `links.link_phrase`).
    because_wanted: bool = False  # True when the `because` seeds are want-list titles (see reasons.py).


def load_profiles(ratings_path: Path) -> dict[str, dict[str, dict]]:
    return json.loads(ratings_path.read_text())["profiles"]


def load_catalog(con: duckdb.DuckDBPyConnection, graph: Graph) -> Catalog:
    has_tmdb = con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'tmdb_titles'").fetchone()[0]
    collection = "coalesce(tmdb_titles.collection_id, -1)" if has_tmdb else "-1"
    join = "LEFT JOIN tmdb_titles USING (title_id)" if has_tmdb else ""
    has_vibes = con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'title_vibes'").fetchone()[0]
    vibe_tags = "coalesce(title_vibes.tags, [])" if has_vibes else "[]::VARCHAR[]"
    vibe_join = "LEFT JOIN title_vibes USING (title_id)" if has_vibes else ""
    has_formats = con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'series_format'").fetchone()[0]
    series_format = "coalesce(series_format.format, '')" if has_formats else "''"
    format_join = "LEFT JOIN series_format USING (title_id)" if has_formats else ""
    rows = con.execute(f"""
        SELECT titles.title_id AS title_id, titles.kind, titles.name, coalesce(titles.start_year, 0) AS start_year,
            coalesce(titles.avg_rating, 0) AS avg_rating, coalesce(titles.num_votes, 0) AS num_votes,
            ln(1 + coalesce(titles.num_votes, 0)) AS popularity,
            {collection} AS collection_id, {vibe_tags} AS vibes, coalesce(quality.genre_quality, 0.5) AS genre_quality,
            {series_format} AS series_format, coalesce(titles.genres, []::VARCHAR[]) AS genres
        FROM titles {join} {vibe_join} {format_join} LEFT JOIN ({GENRE_QUALITY_SQL}) AS quality USING (title_id)
        ORDER BY titles.title_id
    """).fetchnumpy()
    if not np.array_equal(rows["title_id"], graph.title_ids):
        raise ValueError("catalog titles do not match the graph's title order")
    keywords = content_warnings.keyword_matches(con)
    return Catalog(
        kinds=rows["kind"],
        names=rows["name"],
        years=rows["start_year"],
        avg_ratings=rows["avg_rating"],
        genre_quality=rows["genre_quality"],
        votes=rows["num_votes"],
        popularity=rows["popularity"] / max(rows["popularity"].max(), 1e-12),
        era=np.where(rows["start_year"] > 0, np.clip((rows["start_year"] - ERA_START) / ERA_SPAN, 0, 1), 0.5),
        spinoff_prefix=np.array([str(name).split(": ", 1)[0] if ": " in str(name) else "" for name in rows["name"]]),
        vibes=[list(tags) if tags is not None else [] for tags in rows["vibes"]],
        collections=rows["collection_id"],
        formats=rows["series_format"],
        keywords=[keywords.get(str(title_id), []) for title_id in graph.title_ids],
        genres=[list(genres) if genres is not None else [] for genres in rows["genres"]],
    )


def completion(item: dict) -> str | None:
    """How a Stremio history item ended: "finished", "engaged", "abandoned", or None (no signal)."""
    minutes = item.get("minutes") or 0
    if item.get("type") == "movie":
        fraction = item.get("fraction")
        if fraction is None or minutes < ATTEMPT_MINUTES:
            return None
        if fraction >= FINISHED_FRACTION:
            return "finished"
        return "abandoned" if fraction < ABANDONED_FRACTION else None
    episodes = item.get("episodes") or 0
    if episodes >= ENGAGED_EPISODES or minutes >= ENGAGED_MINUTES:
        return "engaged"
    if episodes <= 1 and ATTEMPT_MINUTES <= minutes <= ABANDONED_MINUTES:
        return "abandoned"
    return None


def implicit_weights(history: list[dict], scale: float = 1.0) -> dict[str, float]:
    """Seed weights from the Stremio history (see `completion`), for titles without a judgement."""
    weights = {}
    for item in history:
        outcome = completion(item)
        if outcome is not None and item.get("id") and scale:
            weights[item["id"]] = scale * IMPLICIT_WEIGHTS[outcome]
    return weights


def rating_of(judgement: dict) -> float | None:
    """The mean of the first rating and any later re-rates, or None for no rating."""
    if judgement.get("rating") is None:
        return None
    values = [judgement["rating"], *(entry["rating"] for entry in judgement.get("rerates", []))]
    return sum(values) / len(values)


def rating_weights(ratings: np.ndarray, scale: str = RATING_SCALE, mid_weight: float = MID_RATING_WEIGHT) -> np.ndarray:
    """Seed weight per rating, relative to the other ratings of the same profile."""
    if not ratings.size:
        return ratings
    spread = ratings.std() or 1.0
    z = (ratings - ratings.mean()) / spread
    if scale == "rank":
        below = (ratings[None, :] < ratings[:, None]).sum(axis=1)
        equal = (ratings[None, :] == ratings[:, None]).sum(axis=1)
        weights = norm.ppf((below + 0.5 * equal) / ratings.size)
    else:
        weights = z
    return np.where(np.abs(z) < MID_BAND, mid_weight * weights, weights)


def seed_weights(
    judgements: dict[str, dict],
    not_interested: float = NOT_INTERESTED_WEIGHT,
    unseen: float = 0.0,
    implicit: dict[str, float] | None = None,
    rating_scale: str = RATING_SCALE,
    mid_weight: float = MID_RATING_WEIGHT,
    pair_spread: float = PAIR_SPREAD,
    holdout_ids: frozenset[str] | None = None,
) -> dict[str, float]:
    """Seed weight per title. `implicit` weights apply to titles without a judgement.

    Fixed test-set (holdout) judgements are left out before normalization,
    pairwise offsets and implicit seeds, so they never affect the other seed
    weights. With explicit `holdout_ids`, a bare `holdout` flag outside that set
    is an ordinary judgement.
    """
    holdout = test_sets.effective_holdout_ids(judgements, holdout_ids)
    visible = {title_id: judgement for title_id, judgement in judgements.items() if title_id not in holdout}
    rated = [title_id for title_id, judgement in visible.items() if judgement.get("rating") is not None]
    nudge = pairwise.offsets(visible, pair_spread)
    values = np.array([rating_of(visible[title_id]) + nudge.get(title_id, 0.0) for title_id in rated], dtype=float)
    rating_weight = dict(zip(rated, rating_weights(values, rating_scale, mid_weight)))

    weights = {
        title_id: weight
        for title_id, weight in (implicit or {}).items()
        if title_id not in visible and title_id not in holdout
    }
    for title_id, judgement in visible.items():
        if judgement.get("rating") is not None:
            weights[title_id] = rating_weight[title_id]
        elif judgement.get("notInterested"):
            weights[title_id] = not_interested
        elif judgement.get("unseen"):
            weights[title_id] = unseen
        elif judgement.get("verdict") in VERDICT_WEIGHTS:
            weights[title_id] = VERDICT_WEIGHTS[judgement["verdict"]]
    return {title_id: weight for title_id, weight in weights.items() if weight != 0}


def settled(judgement: dict) -> bool:
    """True when the profile has seen or refused the title, so it is not recommended."""
    return not (judgement.get("unseen") or judgement.get("verdict") in UNSEEN_VERDICTS)


def decade_weights(graph: Graph, catalog: Catalog, candidates: np.ndarray, judgements: dict[str, dict]) -> dict[int, float]:
    """Sampling weight per decade: its share among the profile's liked titles, over its share of `candidates`.

    Liked titles are ratings at or above the profile mean, "loved", and "want".
    EXPLORE_PRIOR_COUNT pseudo-titles in the pool's own mix keep a thin
    decade from swinging far, and give a profile without likes weight 1 everywhere.
    """
    decades = catalog.years // 10 * 10
    pool_decades, pool_counts = np.unique(decades[candidates], return_counts=True)
    pool_share = dict(zip(pool_decades.tolist(), (pool_counts / pool_counts.sum()).tolist()))

    ratings = [judgement["rating"] for judgement in judgements.values() if judgement.get("rating") is not None]
    mean = float(np.mean(ratings)) if ratings else 0.0
    index_of = {title_id: index for index, title_id in enumerate(graph.title_ids)}
    liked = [
        index_of[title_id]
        for title_id, judgement in judgements.items()
        if title_id in index_of
        and ((judgement.get("rating") is not None and judgement["rating"] >= mean) or judgement.get("verdict") in ("loved", "want"))
    ]
    liked_decades, liked_counts = np.unique(decades[liked], return_counts=True) if liked else ([], [])
    liked_count = dict(zip(np.asarray(liked_decades).tolist(), np.asarray(liked_counts).tolist()))

    total = len(liked) + EXPLORE_PRIOR_COUNT
    return {
        decade: max((liked_count.get(decade, 0) + EXPLORE_PRIOR_COUNT * share) / total / share, EXPLORE_MIN_WEIGHT)
        for decade, share in pool_share.items()
    }


def decade_prior(graph: Graph, catalog: Catalog, judgements: dict[str, dict]) -> np.ndarray:
    """Log of decade_weights() over the whole pool, per title. 0 for a decade the profile likes as much as the pool."""
    weights = decade_weights(graph, catalog, np.arange(len(graph.title_ids)), judgements)
    decades = catalog.years // 10 * 10
    return np.log([weights[decade] for decade in decades.tolist()])


def explore_sample(graph: Graph, catalog: Catalog, profile: str, judgements: dict[str, dict]) -> list[int]:
    """Title indices in a random order that is stable for each profile, for the test set and exploration.

    Each decade is sampled in proportion to how much the profile likes it
    (decade_weights), so a profile that rarely watches old films gets few.
    Titles the profile has settled are left out.
    """
    candidates = np.flatnonzero(catalog.votes >= EXPLORE_MIN_VOTES)
    weights = decade_weights(graph, catalog, candidates, judgements)
    title_weights = np.array([weights[decade] for decade in (catalog.years[candidates] // 10 * 10).tolist()])
    # Weighted sampling without replacement (Efraimidis and Spirakis): sort by u ** (1 / w).
    keys = np.random.default_rng(zlib.crc32(profile.encode())).random(len(candidates)) ** (1 / title_weights)
    order = candidates[np.argsort(-keys)]
    settled_ids = {title_id for title_id, judgement in judgements.items() if settled(judgement)}
    return [int(index) for index in order if graph.title_ids[index] not in settled_ids][:EXPLORE_COUNT]


def seed_neighbors(
    graph: Graph,
    seeds: np.ndarray,
    keep: int = NEIGHBORS_PER_SEED,
    corating_weight: float = CORATING_WEIGHT,
    tone_weight: float = TONE_WEIGHT,
) -> tuple[np.ndarray, np.ndarray]:
    """The `keep` nearest titles of each seed, as (seeds, keep) index and similarity arrays, nearest first."""
    keep = min(keep, len(graph.title_ids) - 1)
    neighbors = np.empty((len(seeds), keep), dtype=np.int64)
    similarities = np.empty((len(seeds), keep))
    for start in range(0, len(seeds), SEED_BLOCK):
        block = seeds[start:start + SEED_BLOCK]
        similarity = blended_similarity(graph, block, corating_weight, tone_weight=tone_weight)
        nearest = np.argpartition(-similarity, keep - 1, axis=0)[:keep]
        nearest_similarity = np.take_along_axis(similarity, nearest, axis=0)
        order = np.argsort(-nearest_similarity, axis=0)
        neighbors[start:start + len(block)] = np.take_along_axis(nearest, order, axis=0).T
        similarities[start:start + len(block)] = np.take_along_axis(nearest_similarity, order, axis=0).T
    return neighbors, similarities


def hub_factors(similarities: np.ndarray, damping: float = HUB_DAMPING) -> np.ndarray:
    """A multiplier per seed row: (median mass / row mass) ** damping, at most 1.

    Mass is the sum of a row's positive similarities. Only seeds above the
    median mass are damped; a seed with a sparse neighborhood is not boosted.
    """
    mass = similarities.clip(min=0).sum(axis=1)
    if damping == 0 or not (mass > 0).any():
        return np.ones(len(mass))
    reference = np.median(mass[mass > 0])
    return np.minimum(1.0, (reference / np.maximum(mass, reference)) ** damping)


def score_profile(
    graph: Graph,
    weights: dict[str, float],
    keep: int = NEIGHBORS_PER_SEED,
    corating_weight: float = CORATING_WEIGHT,
    hub_damping: float = HUB_DAMPING,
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
    neighbors, similarities = seed_neighbors(graph, seeds, keep, corating_weight)
    contributions = (seed_weight * hub_factors(similarities, hub_damping))[:, None] * similarities
    np.add.at(scores, neighbors, contributions)
    for row in np.flatnonzero(seed_weight > 0):
        for candidate, contribution in zip(neighbors[row], contributions[row]):
            if contribution > 0:
                reasons[int(candidate)].append((float(contribution), int(seeds[row])))
    return scores, reasons


@dataclass(frozen=True)
class Blend:
    """Scores for one profile or a blend of several, aligned with Graph.title_ids."""

    scores: np.ndarray
    evidence: np.ndarray  # True where some member has positive taste evidence.
    judged: np.ndarray  # True where some member settled the title, or it is excluded.
    reasons: dict[int, list[tuple[float, int]]]
    wanted: frozenset[int] = frozenset()  # Title indices on a member's want list that no member has seen.


def blend_profiles(
    graph: Graph,
    catalog: Catalog,
    profiles: dict[str, dict[str, dict]],
    members: list[str],
    exclude: frozenset[str] = frozenset(),
    implicit: dict[str, float] | None = None,
    holdout_ids_by_profile: Mapping[str, frozenset[str]] | None = None,
) -> Blend:
    """Score each member, add the popularity prior, scale each to its own maximum, and average.

    Thus a member with more ratings does not outweigh the others. Franchises
    that a member already knows are scored lower.
    """
    blended = np.zeros(len(graph.title_ids))
    evidence = np.zeros(len(graph.title_ids), dtype=bool)
    reasons: dict[int, list[tuple[float, int]]] = defaultdict(list)
    judged: set[str] = set(exclude)
    wanted_ids: set[str] = set()
    for member in members:
        judgements = profiles[member]
        judged.update(title_id for title_id, judgement in judgements.items() if settled(judgement))
        wanted_ids.update(title_id for title_id, judgement in judgements.items() if judgement.get("verdict") == WANT_VERDICT)
        member_holdout = (holdout_ids_by_profile or {}).get(member)
        scores, member_reasons = score_profile(
            graph, seed_weights(judgements, implicit=implicit, holdout_ids=member_holdout)
        )
        evidence |= scores > 0
        scores = scores + POPULARITY_PRIOR * catalog.popularity + ERA_PRIOR * catalog.era
        scores = scores + GENRE_QUALITY_PRIOR * catalog.genre_quality
        top = scores.max()
        blended += scores / top if top > 0 else scores
        for candidate, pairs in member_reasons.items():
            reasons[candidate].extend(pairs)
    blended /= len(members)

    judged_mask = np.isin(graph.title_ids, list(judged))
    known_collections = np.unique(catalog.collections[judged_mask & (catalog.collections >= 0)])
    judged_names = [str(name) for name in catalog.names[judged_mask] if len(str(name)) >= SPINOFF_MIN_NAME]
    spinoff = (catalog.spinoff_prefix != "") & np.isin(catalog.spinoff_prefix, judged_names)
    blended[np.isin(catalog.collections, known_collections) | spinoff] *= KNOWN_FRANCHISE_FACTOR
    wanted = frozenset(np.flatnonzero(np.isin(graph.title_ids, list(wanted_ids - judged))).tolist())
    return Blend(scores=blended, evidence=evidence, judged=judged_mask, reasons=reasons, wanted=wanted)


def mmr_order(
    scores: np.ndarray, similarity: np.ndarray, strength: float = DIVERSITY, penalty: np.ndarray | None = None
) -> list[int]:
    """Order candidates by maximal marginal relevance.

    `similarity` is the (candidates x candidates) similarity between them.
    Each step takes the candidate with the highest normalized score minus
    `strength` times its highest similarity to a candidate already placed.
    `penalty` is an optional starting similarity to titles placed elsewhere
    (for example, the cards already on screen).
    """
    scores = scores / scores.max() if scores.size and scores.max() > 0 else scores
    remaining = list(range(len(scores)))
    placed: list[int] = []
    penalty = np.zeros(len(scores)) if penalty is None else penalty.copy()
    while remaining:
        best = max(remaining, key=lambda index: scores[index] - strength * penalty[index])
        placed.append(best)
        remaining.remove(best)
        penalty = np.maximum(penalty, similarity[best])
    return placed


def diversify(picks: list[Recommendation], similarity: np.ndarray, strength: float = DIVERSITY) -> list[Recommendation]:
    """Reorder score-sorted picks by maximal marginal relevance (see `mmr_order`). The first pick stays first."""
    if len(picks) < 2:
        return list(picks)
    order = mmr_order(np.array([pick.score for pick in picks]), similarity, strength)
    return [picks[index] for index in order]


def recommend(
    graph: Graph,
    catalog: Catalog,
    profiles: dict[str, dict[str, dict]],
    members: list[str],
    count: int = 50,
    exclude: frozenset[str] = frozenset(),
    implicit: dict[str, float] | None = None,
    blend: Blend | None = None,
    holdout_ids_by_profile: Mapping[str, frozenset[str]] | None = None,
    genre: str | None = None,
) -> dict[str, list[Recommendation]]:
    """Top titles per row for one profile, or a blend of several.

    The rows are "movie", "series" (in-order series and anthologies) and
    "dropin" (series that can be watched from any episode, see formats.py).

    A title that any member judged is left out. The popularity prior only
    reorders titles with positive taste evidence from at least one member,
    so that every pick has a reason. The top `count` by score are then
    re-ranked for diversity (see `diversify`). `blend` is the precomputed
    `blend_profiles()` result for the same arguments, if the caller has it.
    With `genre`, only titles whose IMDb genres include it are recommended.
    """
    if blend is None:
        blend = blend_profiles(
            graph, catalog, profiles, members, exclude, implicit, holdout_ids_by_profile=holdout_ids_by_profile
        )
    blended = blend.scores
    allowed = blend.evidence & (blended > 0) & ~blend.judged
    if genre is not None:
        allowed &= np.array([genre in title_genres for title_genres in catalog.genres], dtype=bool)

    results: dict[str, list[Recommendation]] = {}
    is_series = catalog.kinds == "series"
    rows = {
        "movie": catalog.kinds == "movie",
        "series": is_series & (catalog.formats != DROP_IN),
        "dropin": is_series & (catalog.formats == DROP_IN),
    }
    for row, in_row in rows.items():
        picked: list[Recommendation] = []
        seen_collections: set[int] = set()
        candidates = np.flatnonzero(allowed & in_row)
        for candidate in candidates[np.argsort(-blended[candidates])]:
            collection = int(catalog.collections[candidate])
            if collection >= 0:
                if collection in seen_collections:
                    continue
                seen_collections.add(collection)
            explanation = explain(graph, blend.reasons, int(candidate), blend.wanted)
            because = explanation.seeds
            picked.append(Recommendation(
                title_id=str(graph.title_ids[candidate]),
                kind=str(catalog.kinds[candidate]),
                score=float(blended[candidate]),
                because=because,
                link=link_phrase(graph, graph.title_index(because[0]), int(candidate)) if because else None,
                because_wanted=explanation.wanted,
            ))
            if len(picked) == count:
                break
        indices = np.array([graph.title_index(pick.title_id) for pick in picked], dtype=np.int64)
        among = blended_similarity(graph, indices)[indices] if len(picked) > 1 else np.zeros((len(picked), len(picked)))
        results[row] = diversify(picked, among)
    return results
