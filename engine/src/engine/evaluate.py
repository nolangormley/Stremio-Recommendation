"""Offline evaluation by cross-validation over one profile's judgements.

Each fold hides part of the labeled judgements, scores every title from
the rest, and measures:
- auc: how often a hidden liked title outscores a hidden negative title
  (a rating at least 0.5 SD below the mean, or "not interested").
- auc_rated: the same, but only between rated titles. This separates
  "loved it" from "watched it and was let down", which is harder.
- recall: the share of hidden liked titles that rank in the top
  RECALL_DEPTH of their kind, among all titles that are not training seeds.
0.5 is chance for both AUCs.
"""

from collections.abc import Callable
from dataclasses import dataclass, field, replace

import duckdb
import numpy as np

from engine import recommend, test_sets
from engine.graph import CORATING_WEIGHT, SHARED_SHRINKAGE, TONE_WEIGHT, TMDB_RECS_WEIGHT, Graph

LIKED = 0.5  # In SDs above the profile mean.
DISLIKED = -0.5
RECALL_DEPTH = 100
MAX_NEIGHBORS = 400
POSITIVE_VERDICTS = {"want", "loved"}
NEGATIVE_VERDICTS = {"disliked"}
RANKING_KS = (5, 10)
DIVERSITY_DEPTH = 10
# The addon's weightForRating() for its TMDB catalog.
TMDB_RATING_WEIGHTS = ((3, 0.0), (5, 0.5), (7, 1.0), (9, 1.75), (10, 2.5))


@dataclass(frozen=True)
class Params:
    corating: float = CORATING_WEIGHT
    keep: int = recommend.NEIGHBORS_PER_SEED
    not_interested: float = recommend.NOT_INTERESTED_WEIGHT
    unseen: float = 0.0
    # Scale on the implicit seeds from the Stremio history (0 turns them off).
    implicit: float = 1.0
    # Added to the score, times each title's popularity or IMDb quality, both scaled to 0-1.
    popularity: float = recommend.POPULARITY_PRIOR
    era: float = recommend.ERA_PRIOR
    quality: float = 0.0
    genre_quality: float = recommend.GENRE_QUALITY_PRIOR
    # Times recommend.decade_prior(), the profile's own decade mix. Eval only: no gain over ERA_PRIOR (2026-11-05).
    decade: float = 0.0
    hub_damping: float = recommend.HUB_DAMPING
    tone: float = TONE_WEIGHT
    rating_scale: str = recommend.RATING_SCALE
    mid_weight: float = recommend.MID_RATING_WEIGHT
    pair_spread: float = recommend.PAIR_SPREAD
    # Titles with an IMDb rating below this are never shown, so they rank last (0 turns it off).
    floor: float = 0.0


@dataclass(frozen=True)
class Fold:
    train: dict[str, dict]
    liked: np.ndarray  # Title indices.
    negative: np.ndarray
    negative_rated: np.ndarray
    liked_rated: np.ndarray


@dataclass
class Result:
    name: str
    auc: list[float] = field(default_factory=list)
    auc_rated: list[float] = field(default_factory=list)
    auc_movie: list[float] = field(default_factory=list)
    auc_series: list[float] = field(default_factory=list)
    recall: list[float] = field(default_factory=list)
    collections: list[float] = field(default_factory=list)
    similarity: list[float] = field(default_factory=list)

    def row(self) -> str:
        def summary(values: list[float]) -> str:
            return f"{np.mean(values):.3f} ±{np.std(values):.3f}" if values else "   -"

        def mean(values: list[float]) -> str:
            return f"{np.mean(values):.3f}" if values else "  -  "

        return (
            f"{self.name:<62} {summary(self.auc):>13} {summary(self.auc_rated):>13} "
            f"{mean(self.auc_movie) + '/' + mean(self.auc_series):>13} {summary(self.recall):>13} "
            f"{mean(self.collections):>8} {mean(self.similarity):>7}"
        )


def auc(positive: np.ndarray, negative: np.ndarray) -> float:
    """Probability that a random positive outscores a random negative (ties count half)."""
    if not positive.size or not negative.size:
        return float("nan")
    greater = (positive[:, None] > negative[None, :]).sum()
    ties = (positive[:, None] == negative[None, :]).sum()
    return float((greater + 0.5 * ties) / (positive.size * negative.size))


def training_judgements(judgements: dict[str, dict], holdout_ids: frozenset[str] | None = None) -> dict[str, dict]:
    """The judgements that are not fixed test-set answers."""
    holdout = test_sets.effective_holdout_ids(judgements, holdout_ids)
    return {title_id: judgement for title_id, judgement in judgements.items() if title_id not in holdout}


def without_holdout_ids(
    weights: dict[str, float], judgements: dict[str, dict], holdout_ids: frozenset[str] | None = None
) -> dict[str, float]:
    """Drop seed weights for fixed test-set titles, for example implicit history seeds."""
    holdout = test_sets.effective_holdout_ids(judgements, holdout_ids)
    return {title_id: weight for title_id, weight in weights.items() if title_id not in holdout}


def seed_ids(
    judgements: dict[str, dict], watched: frozenset[str], history: list[dict], holdout_ids: frozenset[str] | None = None
) -> list[str]:
    """Every title that can be a training seed: judgements, watched titles and implicit history seeds."""
    holdout = test_sets.effective_holdout_ids(judgements, holdout_ids)
    implicit = set(recommend.implicit_weights(history, 1.0)) - holdout
    return sorted(set(training_judgements(judgements, holdout_ids)) | (set(watched) - holdout) | implicit)


def make_folds(
    graph: Graph, judgements: dict[str, dict], folds: int, repeats: int, seed: int = 0,
    holdout_ids: frozenset[str] | None = None,
) -> list[Fold]:
    index_of = {title_id: index for index, title_id in enumerate(graph.title_ids)}
    visible = training_judgements(judgements, holdout_ids)
    ratings = np.array([recommend.rating_of(j) for j in visible.values() if j.get("rating") is not None], dtype=float)
    mean, spread = (ratings.mean(), ratings.std() or 1.0) if ratings.size else (0.0, 1.0)

    labels: dict[str, str] = {}
    for title_id, judgement in visible.items():
        if title_id not in index_of:
            continue
        if judgement.get("rating") is not None:
            z = (recommend.rating_of(judgement) - mean) / spread
            if z >= LIKED:
                labels[title_id] = "liked"
            elif z <= DISLIKED:
                labels[title_id] = "disliked"
        elif judgement.get("notInterested") or judgement.get("verdict") in NEGATIVE_VERDICTS:
            labels[title_id] = "not_interested"
        elif judgement.get("verdict") in POSITIVE_VERDICTS:
            labels[title_id] = "verdict_liked"

    labeled = np.array(sorted(labels))
    result = []
    rng = np.random.default_rng(seed)
    for _ in range(repeats):
        for hidden in np.array_split(rng.permutation(labeled), folds):
            hidden_set = set(hidden)

            def indices(*kinds: str) -> np.ndarray:
                return np.array([index_of[t] for t in hidden if labels[t] in kinds], dtype=np.int64)

            result.append(Fold(
                train={t: j for t, j in visible.items() if t not in hidden_set},
                liked=indices("liked", "verdict_liked"),
                negative=indices("disliked", "not_interested"),
                negative_rated=indices("disliked"),
                liked_rated=indices("liked"),
            ))
    return result


def recall_at_depth(scores: np.ndarray, fold: Fold, train_mask: np.ndarray, kinds: np.ndarray) -> float:
    if not fold.liked.size:
        return float("nan")
    hits = 0
    for title in fold.liked:
        universe = (~train_mask) & (kinds == kinds[title])
        hits += int((scores[universe] > scores[title]).sum() < RECALL_DEPTH)
    return hits / fold.liked.size


class NeighborCache:
    """Nearest titles for every possible seed, computed once per co-rating and tone weight, so that a sweep only re-weights."""

    def __init__(self, graph: Graph, seeds: list[str], catalog: recommend.Catalog):
        index_of = {title_id: index for index, title_id in enumerate(graph.title_ids)}
        self.graph = graph
        self.seed_ids = [title_id for title_id in seeds if title_id in index_of]
        self.position = {title_id: position for position, title_id in enumerate(self.seed_ids)}
        self.indices = np.array([index_of[title_id] for title_id in self.seed_ids])
        self._by_weight: dict[tuple[float, float], tuple[np.ndarray, np.ndarray]] = {}
        self.popularity = catalog.popularity
        self.era = catalog.era
        self.avg_ratings = catalog.avg_ratings
        self.quality = catalog.avg_ratings / 10
        self.genre_quality = catalog.genre_quality
        self.catalog = catalog

    def neighbors(self, corating_weight: float, tone_weight: float) -> tuple[np.ndarray, np.ndarray]:
        key = (corating_weight, tone_weight)
        if key not in self._by_weight:
            self._by_weight[key] = recommend.seed_neighbors(self.graph, self.indices, MAX_NEIGHBORS, corating_weight, tone_weight)
        return self._by_weight[key]

    def score(self, weights: dict[str, float], params: Params, train: dict[str, dict]) -> np.ndarray:
        neighbors, similarities = self.neighbors(params.corating, params.tone)
        rows = np.array([self.position[t] for t in weights if t in self.position], dtype=np.int64)
        seed_weight = np.array([weights[t] for t in weights if t in self.position])
        scores = np.zeros(len(self.graph.title_ids))
        kept = similarities[rows, :params.keep]
        seed_weight = seed_weight * recommend.hub_factors(kept, params.hub_damping)
        np.add.at(scores, neighbors[rows, :params.keep], seed_weight[:, None] * kept)
        scores += params.popularity * self.popularity + params.era * self.era
        scores += params.quality * self.quality + params.genre_quality * self.genre_quality
        if params.decade:
            scores += params.decade * recommend.decade_prior(self.graph, self.catalog, train)
        scores[self.avg_ratings < params.floor] = -np.inf
        return scores


def tmdb_scores(graph: Graph, train: dict[str, dict], related: dict[str, list[str]], popularity: np.ndarray) -> np.ndarray:
    """The addon's TMDB catalog: each rated seed votes for TMDB's recommendations of it."""
    index_of = {title_id: index for index, title_id in enumerate(graph.title_ids)}
    scores = popularity * 1e-6  # The addon breaks ties by popularity.
    for title_id, judgement in train.items():
        rating = judgement.get("rating")
        if rating is None:
            continue
        weight = next(weight for limit, weight in TMDB_RATING_WEIGHTS if rating <= limit)
        for rec in related.get(title_id, []):
            if rec in index_of:
                scores[index_of[rec]] += weight
    return scores


def intra_list_similarity(graph: Graph, indices: np.ndarray) -> float:
    """Mean pairwise similarity of a ranked list, using the production blended similarity."""
    indices = np.asarray(indices, dtype=np.int64)
    if indices.size < 2:
        return 0.0
    weighted = (graph.matrix_weighted[indices] @ graph.matrix[indices].T).toarray()
    presence = graph.presence
    shared = (presence[indices] @ presence[indices].T).toarray()
    similarity = weighted * shared / (shared + SHARED_SHRINKAGE)
    if graph.corating.nnz:
        both = graph.has_corating[indices][:, None] & graph.has_corating[indices][None, :]
        corating = graph.corating[indices][:, indices].toarray() * graph.corating_scale
        similarity = np.where(both, similarity + CORATING_WEIGHT * corating, similarity)
    if graph.tmdb_recs.nnz:
        similarity += TMDB_RECS_WEIGHT * graph.tmdb_recs[indices][:, indices].toarray()
    np.fill_diagonal(similarity, 0.0)
    return float(similarity.sum() / (indices.size * (indices.size - 1)))


def diversity_metrics(graph: Graph, catalog: recommend.Catalog, indices: np.ndarray) -> tuple[float, float]:
    """Distinct TMDB collection share and mean intra-list similarity for a ranked list."""
    indices = np.asarray(indices, dtype=np.int64)
    if not indices.size:
        return float("nan"), float("nan")
    keys = [
        int(collection) if collection >= 0 else -1 - int(index)
        for collection, index in zip(catalog.collections[indices], indices)
    ]
    return len(set(keys)) / indices.size, intra_list_similarity(graph, indices)


def fold_diversity(
    graph: Graph, catalog: recommend.Catalog, scores: np.ndarray, train_mask: np.ndarray, kinds: np.ndarray,
    depth: int = DIVERSITY_DEPTH,
) -> tuple[float, float]:
    """Average distinct collection share and mean intra-list similarity of the top picks per kind."""
    collections, similarities = [], []
    for kind in ("movie", "series"):
        candidates = np.flatnonzero((~train_mask) & (kinds == kind))
        if not candidates.size:
            continue
        top = candidates[np.argsort(-scores[candidates], kind="stable")[:depth]]
        share, similarity = diversity_metrics(graph, catalog, top)
        collections.append(share)
        similarities.append(similarity)
    if not collections:
        return float("nan"), float("nan")
    return float(np.mean(collections)), float(np.mean(similarities))


def evaluate(
    name: str, folds: list[Fold], score: Callable[[Fold], np.ndarray], graph: Graph, kinds: np.ndarray,
    catalog: recommend.Catalog | None = None,
) -> Result:
    index_of = {title_id: index for index, title_id in enumerate(graph.title_ids)}
    result = Result(name)
    for fold in folds:
        scores = score(fold)
        train_mask = np.zeros(len(graph.title_ids), dtype=bool)
        train_mask[[index_of[t] for t in fold.train if t in index_of]] = True
        result.auc.append(auc(scores[fold.liked], scores[fold.negative]))
        result.auc_rated.append(auc(scores[fold.liked_rated], scores[fold.negative_rated]))
        for kind, values in (("movie", result.auc_movie), ("series", result.auc_series)):
            values.append(auc(scores[fold.liked[kinds[fold.liked] == kind]], scores[fold.negative[kinds[fold.negative] == kind]]))
        result.recall.append(recall_at_depth(scores, fold, train_mask, kinds))
        if catalog is not None:
            collections, similarity = fold_diversity(graph, catalog, scores, train_mask, kinds)
            if not np.isnan(collections):
                result.collections.append(collections)
                result.similarity.append(similarity)
    for values in (result.auc, result.auc_rated, result.auc_movie, result.auc_series, result.recall, result.collections, result.similarity):
        values[:] = [value for value in values if not np.isnan(value)]
    return result


def params_label(params: Params) -> str:
    return (
        f"engine co={params.corating} k={params.keep} ni={params.not_interested} un={params.unseen} "
        f"im={params.implicit} pop={params.popularity} era={params.era} q={params.quality} gq={params.genre_quality} dec={params.decade} "
        f"hub={params.hub_damping} floor={params.floor} tone={params.tone} rs={params.rating_scale} mid={params.mid_weight} pair={params.pair_spread}"
    )


def sweep(base: Params) -> list[Params]:
    """Change one setting at a time around `base`."""
    options = {
        "corating": [0.0, 0.15, 0.33, 0.6, 1.0],
        "keep": [25, 50, 100, 200],
        "not_interested": [0.0, -0.75, -1.5, -3.0],
        "unseen": [0.0, -0.25],
        "implicit": [0.0, 0.5, 1.0, 2.0],
        "popularity": [0.0, 0.25, 0.5, 1.0, 2.0],
        "era": [0.0, 0.5, 1.0, 2.0],
        "quality": [0.0, 0.25, 0.5, 1.0, 2.0],
        "genre_quality": [0.0, 0.5, 1.0, 2.0],
        "decade": [0.0, 0.25, 0.5, 1.0],
        "floor": [0.0, 3.0, 5.0, 6.0],
        "hub_damping": [0.0, 0.25, 0.5, 0.75, 1.0],
        "tone": [0.0, 0.25, 0.5, 1.0],
        "rating_scale": ["z", "rank"],
        "mid_weight": [0.25, 0.5, 0.75, 1.0],
        "pair_spread": [0.0, 0.2, 0.4, 0.6],
    }
    configs = [base]
    for name, values in options.items():
        configs += [replace(base, **{name: value}) for value in values if value != getattr(base, name)]
    return configs


def run(
    con: duckdb.DuckDBPyConnection,
    graph: Graph,
    judgements: dict[str, dict],
    watched: frozenset[str],
    configs: list[Params],
    folds: int = 5,
    repeats: int = 2,
    history: list[dict] = (),
    holdout_ids: frozenset[str] | None = None,
) -> list[Result]:
    catalog = recommend.load_catalog(con, graph)
    popularity = catalog.popularity
    related: dict[str, list[str]] = {}
    for title_id, rec in con.execute("SELECT title_id, rec_title_id FROM tmdb_recommendations ORDER BY title_id, rank").fetchall():
        related.setdefault(title_id, []).append(rec)

    fold_list = make_folds(graph, judgements, folds, repeats, holdout_ids=holdout_ids)
    cache = NeighborCache(graph, seed_ids(judgements, watched, history, holdout_ids), catalog)

    def engine_score(params: Params) -> Callable[[Fold], np.ndarray]:
        def score(fold: Fold) -> np.ndarray:
            implicit = without_holdout_ids(recommend.implicit_weights(history, params.implicit), judgements, holdout_ids)
            weights = recommend.seed_weights(
                fold.train, params.not_interested, params.unseen, implicit, params.rating_scale,
                params.mid_weight, params.pair_spread, holdout_ids=holdout_ids,
            )
            return cache.score(weights, params, fold.train)
        return score

    results = [
        evaluate("baseline: random", fold_list, lambda fold: np.random.default_rng(1).random(len(graph.title_ids)), graph, catalog.kinds, catalog),
        evaluate("baseline: popularity (IMDb votes)", fold_list, lambda fold: popularity, graph, catalog.kinds, catalog),
        evaluate("baseline: IMDb rating", fold_list, lambda fold: catalog.avg_ratings.astype(float), graph, catalog.kinds, catalog),
        evaluate("baseline: TMDB recs (addon's old rows)", fold_list,
                 lambda fold: tmdb_scores(graph, fold.train, related, popularity), graph, catalog.kinds, catalog),
    ]
    for params in configs:
        results.append(evaluate(params_label(params), fold_list, engine_score(params), graph, catalog.kinds, catalog))
    return results


HEADER = (
    f"{'method':<62} {'auc':>13} {'auc_rated':>13} {'movie/series':>13} "
    f"{'recall@' + str(RECALL_DEPTH):>13} {'collections':>8} {'sim':>7}"
)


# The test set: holdout judgements, scored with everything else as training.
BOOTSTRAP_ROUNDS = 2000


@dataclass(frozen=True)
class RankingMetric:
    k: int
    precision: float
    precision_low: float
    precision_high: float
    ndcg: float
    ndcg_low: float
    ndcg_high: float

    def row(self) -> str:
        return (
            f"P@{self.k} {self.precision:.2f} ({self.precision_low:.2f}-{self.precision_high:.2f}) "
            f"NDCG@{self.k} {self.ndcg:.2f} ({self.ndcg_low:.2f}-{self.ndcg_high:.2f})"
        )


@dataclass(frozen=True)
class HoldoutResult:
    name: str
    auc: float
    low: float
    high: float
    ranking: tuple[RankingMetric, ...] = ()

    def row(self) -> str:
        base = f"{self.name:<62} {self.auc:>6.3f}   90% interval {self.low:.2f}-{self.high:.2f}"
        if self.ranking:
            base += "  |  " + "  ".join(metric.row() for metric in self.ranking)
        return base


def precision_and_ndcg(positive_scores: np.ndarray, negative_scores: np.ndarray, k: int) -> tuple[float, float]:
    """Precision@k and NDCG@k of held-out positives against negatives (ties keep positive order)."""
    if not positive_scores.size:
        return 0.0, 0.0
    scored = np.concatenate([positive_scores, negative_scores])
    relevant = np.concatenate([np.ones(positive_scores.size, dtype=bool), np.zeros(negative_scores.size, dtype=bool)])
    order = np.argsort(-scored, kind="stable")
    depth = min(k, scored.size)
    top = relevant[order[:depth]]
    precision = float(top.sum() / depth) if depth else 0.0
    discounts = 1.0 / np.log2(np.arange(2, depth + 2))
    dcg = float((top * discounts).sum())
    ideal_depth = min(k, int(positive_scores.size))
    idcg = float((1.0 / np.log2(np.arange(2, ideal_depth + 2))).sum()) if ideal_depth else 0.0
    return precision, (dcg / idcg if idcg > 0 else 0.0)


def ranking_metric(positive_scores: np.ndarray, negative_scores: np.ndarray, k: int) -> RankingMetric:
    """Precision@k and NDCG@k with 90% bootstrap intervals over both label sets."""
    precision, ndcg = precision_and_ndcg(positive_scores, negative_scores, k)
    if not positive_scores.size or not negative_scores.size:
        return RankingMetric(k, precision, precision, precision, ndcg, ndcg, ndcg)
    rng = np.random.default_rng(0)
    precisions, ndcgs = [], []
    for _ in range(BOOTSTRAP_ROUNDS):
        sampled_positive = positive_scores[rng.integers(0, positive_scores.size, positive_scores.size)]
        sampled_negative = negative_scores[rng.integers(0, negative_scores.size, negative_scores.size)]
        sample_precision, sample_ndcg = precision_and_ndcg(sampled_positive, sampled_negative, k)
        precisions.append(sample_precision)
        ndcgs.append(sample_ndcg)
    return RankingMetric(
        k=k,
        precision=precision,
        precision_low=float(np.percentile(precisions, 5)),
        precision_high=float(np.percentile(precisions, 95)),
        ndcg=ndcg,
        ndcg_low=float(np.percentile(ndcgs, 5)),
        ndcg_high=float(np.percentile(ndcgs, 95)),
    )


def holdout_labels(
    graph: Graph, judgements: dict[str, dict], holdout_ids: frozenset[str] | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """Title indices of the fixed test-set positives ("yes", "loved", or a rating >= LIKED) and negatives
    ("not for me", "disliked", or a rating <= DISLIKED). "Not sure" and "fine" are not labels.
    Ratings use the training profile's mean and spread, as in make_folds().
    """
    index_of = {title_id: index for index, title_id in enumerate(graph.title_ids)}
    holdout = test_sets.effective_holdout_ids(judgements, holdout_ids)
    visible = training_judgements(judgements, holdout_ids)
    ratings = np.array([recommend.rating_of(j) for j in visible.values() if j.get("rating") is not None], dtype=float)
    if not ratings.size:
        ratings = np.array([recommend.rating_of(j) for j in judgements.values() if j.get("rating") is not None], dtype=float)
    mean, spread = (ratings.mean(), ratings.std() or 1.0) if ratings.size else (0.0, 1.0)
    positive, negative = [], []
    for title_id, judgement in judgements.items():
        if title_id not in holdout or title_id not in index_of:
            continue
        if judgement.get("rating") is not None:
            z = (recommend.rating_of(judgement) - mean) / spread
            if z >= LIKED:
                positive.append(index_of[title_id])
            elif z <= DISLIKED:
                negative.append(index_of[title_id])
        elif judgement.get("verdict") in POSITIVE_VERDICTS:
            positive.append(index_of[title_id])
        elif judgement.get("notInterested") or judgement.get("verdict") in NEGATIVE_VERDICTS:
            negative.append(index_of[title_id])
    return np.array(positive, dtype=np.int64), np.array(negative, dtype=np.int64)


def bootstrap_interval(positive: np.ndarray, negative: np.ndarray, seed: int = 0) -> tuple[float, float]:
    """5th and 95th percentile of the AUC when both label sets are resampled with replacement.

    Ranks each sampled positive against the sorted sampled negatives (O((p+n) log n)
    per round) instead of building the full positive x negative comparison matrix.
    """
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(BOOTSTRAP_ROUNDS):
        sampled_positive = positive[rng.integers(0, positive.size, positive.size)]
        sampled_negative = np.sort(negative[rng.integers(0, negative.size, negative.size)])
        below = np.searchsorted(sampled_negative, sampled_positive, side="left")
        ties = np.searchsorted(sampled_negative, sampled_positive, side="right") - below
        values.append(float((below.sum() + 0.5 * ties.sum()) / (positive.size * negative.size)))
    return float(np.percentile(values, 5)), float(np.percentile(values, 95))


def run_holdout(
    con: duckdb.DuckDBPyConnection,
    graph: Graph,
    judgements: dict[str, dict],
    watched: frozenset[str],
    configs: list[Params],
    history: list[dict] = (),
    holdout_ids: frozenset[str] | None = None,
) -> tuple[list[HoldoutResult], int, int]:
    """Score the fixed test set with each method. Returns the results and the positive and negative counts."""
    positive, negative = holdout_labels(graph, judgements, holdout_ids)
    if not positive.size or not negative.size:
        raise ValueError("the test set needs both positive and negative answers")
    catalog = recommend.load_catalog(con, graph)
    related: dict[str, list[str]] = {}
    for title_id, rec in con.execute("SELECT title_id, rec_title_id FROM tmdb_recommendations ORDER BY title_id, rank").fetchall():
        related.setdefault(title_id, []).append(rec)
    train = training_judgements(judgements, holdout_ids)
    cache = NeighborCache(graph, seed_ids(judgements, watched, history, holdout_ids), catalog)

    def result(name: str, scores: np.ndarray) -> HoldoutResult:
        positive_scores = scores[positive]
        negative_scores = scores[negative]
        low, high = bootstrap_interval(positive_scores, negative_scores)
        ranking = tuple(ranking_metric(positive_scores, negative_scores, k) for k in RANKING_KS)
        return HoldoutResult(name, auc(positive_scores, negative_scores), low, high, ranking)

    results = [
        result("baseline: random", np.random.default_rng(1).random(len(graph.title_ids))),
        result("baseline: popularity (IMDb votes)", catalog.popularity),
        result("baseline: IMDb rating", catalog.avg_ratings.astype(float)),
        result("baseline: TMDB recs (addon's old rows)", tmdb_scores(graph, train, related, catalog.popularity)),
    ]
    for params in configs:
        implicit = without_holdout_ids(recommend.implicit_weights(history, params.implicit), judgements, holdout_ids)
        weights = recommend.seed_weights(
            train, params.not_interested, params.unseen, implicit, params.rating_scale,
            params.mid_weight, params.pair_spread, holdout_ids=holdout_ids,
        )
        results.append(result(params_label(params), cache.score(weights, params, train)))
    return results, positive.size, negative.size


# Live A/B: Feedback picks record whether the engine chose them or they were
# random exploration cards. A good engine gets a higher "yes" rate. /live
# answers have their own source and stay out of that comparison.
PICK_SOURCES = ("engine", "explore", "live")
YES_VERDICTS = {"want", "loved"}
NO_VERDICTS = {"disliked"}


def wilson_interval(successes: int, total: int, z: float = 1.645) -> tuple[float, float]:
    """90% Wilson score interval for a proportion."""
    if not total:
        return 0.0, 1.0
    rate = successes / total
    center = (rate + z * z / (2 * total)) / (1 + z * z / total)
    margin = z * np.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return float(center - margin), float(center + margin)


def picks_report(judgements: dict[str, dict]) -> dict[str, dict]:
    """Answer counts and the "yes" rate (want or loved, over all answers) per pick source.

    Every answer falls in exactly one bucket: yes, not sure, fine, no, or pass
    (not tonight). Each source row reports its own n and Wilson interval.
    """
    report = {}
    for source in PICK_SOURCES:
        answers = [judgement for judgement in judgements.values() if judgement.get("source") == source]
        counts = {
            "yes": sum(1 for j in answers if j.get("verdict") in YES_VERDICTS),
            "not sure": sum(1 for j in answers if j.get("verdict") == "maybe"),
            "fine": sum(1 for j in answers if j.get("verdict") == "fine"),
            "no": sum(1 for j in answers if j.get("notInterested") or j.get("verdict") in NO_VERDICTS),
            "pass": sum(1 for j in answers if j.get("verdict") == "pass"),
        }
        counted = sum(counts.values())
        if counted != len(answers):
            counts["other"] = len(answers) - counted
        low, high = wilson_interval(counts["yes"], len(answers))
        report[source] = {"answers": len(answers), **counts, "yes_rate": counts["yes"] / len(answers) if answers else 0.0, "low": low, "high": high}
    return report


def rerate_report(judgements: dict[str, dict]) -> dict[str, float] | None:
    """How far re-rates land from the first rating: the rating noise of the profile.

    `drift` is the mean of (re-rate - first rating); `rmse` is in rating points
    and `rmse_sd` in the profile's standard deviations. None without re-rates.
    """
    differences = [
        entry["rating"] - judgement["rating"]
        for judgement in judgements.values() if judgement.get("rating") is not None
        for entry in judgement.get("rerates", [])
    ]
    if not differences:
        return None
    ratings = np.array([j["rating"] for j in judgements.values() if j.get("rating") is not None], dtype=float)
    values = np.array(differences, dtype=float)
    rmse = float(np.sqrt(np.mean(values ** 2)))
    return {
        "count": len(values),
        "drift": float(values.mean()),
        "mae": float(np.abs(values).mean()),
        "rmse": rmse,
        "rmse_sd": rmse / (ratings.std() or 1.0),
        "same": float(np.mean(values == 0)),
    }
