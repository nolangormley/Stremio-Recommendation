"""Learn the similarity weights from a profile's judgements.

A candidate's score is a weighted sum of components: one per feature type
(director, writer, actor, ..., genre, keyword), the scaled co-rating
similarity, and popularity. `fit_weights` finds the weights that best rank
a profile's liked titles above its disliked and "not interested" titles,
by cross-validation. `nested_cv` reports what that procedure achieves on
labels it never fitted on.
"""

from dataclasses import dataclass

import numpy as np
from scipy import optimize

from engine import evaluate, recommend
from engine.graph import SHARED_SHRINKAGE, Graph

CORATING = "corating"
TMDB = "tmdb"
# Pulls the fitted weights toward the starting weights. Small: the data decides.
L2 = 1e-3
INNER_FOLDS = 4


@dataclass(frozen=True)
class ComponentCache:
    """Per seed, its nearest titles and the value of each component for each of them."""

    names: list[str]  # Component names: feature types, then CORATING, then TMDB.
    seed_ids: list[str]
    neighbors: np.ndarray  # (seeds, keep) title indices
    components: np.ndarray  # (seeds, keep, len(names))
    prior_names: list[str]
    priors: np.ndarray  # (titles, len(prior_names))
    title_count: int

    @property
    def position(self) -> dict[str, int]:
        return {title_id: position for position, title_id in enumerate(self.seed_ids)}


def build_cache(
    graph: Graph, seeds: list[str], catalog: recommend.Catalog, keep: int = evaluate.MAX_NEIGHBORS, block_size: int = 200
) -> ComponentCache:
    """Compute the components for each seed's `keep` nearest titles (nearest under the current weights).

    This candidate topology is fixed for the whole fit: fit_weights() only re-weights
    these same neighbors, so a fitted weight cannot pull in a candidate outside the
    starting nearest set. That is what makes the linear fold matrix possible.
    """
    index_of = {title_id: index for index, title_id in enumerate(graph.title_ids)}
    seed_ids = [title_id for title_id in seeds if title_id in index_of]
    indices = np.array([index_of[title_id] for title_id in seed_ids])
    feature_types = graph.feature_types
    types = sorted(set(feature_types))
    masks = [np.flatnonzero(feature_types == feature_type) for feature_type in types]
    presence = graph.presence
    has_corating = graph.has_corating

    neighbors, _ = recommend.seed_neighbors(graph, indices, keep)
    components = np.zeros((len(seed_ids), neighbors.shape[1], len(types) + 2))
    for start in range(0, len(indices), block_size):
        block = indices[start:start + block_size]
        rows = np.arange(start, start + len(block))
        near = neighbors[rows]  # (block, keep)
        shared = (presence[near.ravel()].multiply(presence[np.repeat(block, near.shape[1])]).sum(axis=1))
        shrink = (np.asarray(shared).ravel() / (np.asarray(shared).ravel() + SHARED_SHRINKAGE)).reshape(near.shape)
        for column, mask in enumerate(masks):
            part = graph.matrix[:, mask][near.ravel()].multiply(graph.matrix[:, mask][np.repeat(block, near.shape[1])]).sum(axis=1)
            components[rows, :, column] = np.asarray(part).ravel().reshape(near.shape) * shrink
        corating = np.asarray(graph.corating[np.repeat(block, near.shape[1]), near.ravel()]).reshape(near.shape)
        both = has_corating[near] & has_corating[block][:, None]
        components[rows, :, -2] = np.where(both, corating * graph.corating_scale, 0.0)
        components[rows, :, -1] = np.asarray(graph.tmdb_recs[np.repeat(block, near.shape[1]), near.ravel()]).reshape(near.shape)
        # A title is never similar to itself (a seed can be its own "neighbor" in a small graph).
        components[start:start + len(block)][near == block[:, None]] = 0.0
    return ComponentCache(
        names=[*types, CORATING, TMDB],
        seed_ids=seed_ids,
        neighbors=neighbors,
        components=components,
        prior_names=["popularity", "era"],
        priors=np.column_stack([catalog.popularity, catalog.era]),
        title_count=len(graph.title_ids),
    )


def fold_matrix(cache: ComponentCache, seed_weights: dict[str, float]) -> np.ndarray:
    """(titles, components + priors): each component summed over the seeds, weighted, then the priors."""
    position = cache.position
    rows = np.array([position[t] for t in seed_weights if t in position], dtype=np.int64)
    weights = np.array([seed_weights[t] for t in seed_weights if t in position])
    count = len(cache.names)
    matrix = np.zeros((cache.title_count, count + len(cache.prior_names)))
    if rows.size:
        np.add.at(matrix[:, :count], cache.neighbors[rows].ravel(), (weights[:, None, None] * cache.components[rows]).reshape(-1, count))
    matrix[:, count:] = cache.priors
    return matrix


def pairwise_loss(weights: np.ndarray, pairs: list[tuple[np.ndarray, np.ndarray]], start: np.ndarray, l2: float) -> tuple[float, np.ndarray]:
    """Mean logistic loss over (liked, negative) pairs of each fold, plus an L2 pull toward `start`."""
    loss = 0.0
    gradient = np.zeros_like(weights)
    for positive, negative in pairs:
        difference = positive @ weights[:, None] - (negative @ weights)[None, :]
        loss += np.logaddexp(0, -difference).mean()
        sigmoid = 1 / (1 + np.exp(difference))
        gradient -= (sigmoid.sum(axis=1) @ positive - sigmoid.sum(axis=0) @ negative) / difference.size
    loss /= len(pairs)
    gradient /= len(pairs)
    return loss + l2 * float(((weights - start) ** 2).sum()), gradient + 2 * l2 * (weights - start)


def kind_pairs(matrix: np.ndarray, fold: evaluate.Fold, kinds: np.ndarray | None) -> list[tuple[np.ndarray, np.ndarray]]:
    """(liked, negative) rows of one fold. With `kinds`, only pairs of the same kind: the rows and the
    live page rank within a kind, so ranking a movie against a show is not worth fitting."""
    if kinds is None:
        groups = [(fold.liked, fold.negative)]
    else:
        groups = [(fold.liked[kinds[fold.liked] == kind], fold.negative[kinds[fold.negative] == kind]) for kind in ("movie", "series")]
    return [(matrix[liked], matrix[negative]) for liked, negative in groups if liked.size and negative.size]


def fit_weights(
    matrices: list[np.ndarray], folds: list[evaluate.Fold], start: np.ndarray, kinds: np.ndarray | None = None, l2: float = L2
) -> np.ndarray:
    pairs = [pair for matrix, fold in zip(matrices, folds) for pair in kind_pairs(matrix, fold, kinds)]
    if not pairs:
        return start
    result = optimize.minimize(pairwise_loss, start, args=(pairs, start, l2), jac=True, method="L-BFGS-B")
    return result.x


def starting_weights(
    cache: ComponentCache, type_weights: dict[str, float], corating_weight: float, tmdb_weight: float, priors: dict[str, float]
) -> np.ndarray:
    return np.array([
        *(type_weights.get(name, 1.0) for name in cache.names[:-2]),
        corating_weight,
        tmdb_weight,
        *(priors.get(name, 0.0) for name in cache.prior_names),
    ])


def as_settings(cache: ComponentCache, weights: np.ndarray) -> dict[str, float]:
    return {name: round(float(value), 4) for name, value in zip([*cache.names, *cache.prior_names], weights)}


@dataclass(frozen=True)
class FoldScore:
    auc: float
    auc_movie: float
    auc_series: float


def score_fold(matrix: np.ndarray, weights: np.ndarray, fold: evaluate.Fold, kinds: np.ndarray) -> FoldScore:
    scores = matrix @ weights

    def by_kind(kind: str) -> float:
        liked = fold.liked[kinds[fold.liked] == kind]
        negative = fold.negative[kinds[fold.negative] == kind]
        return evaluate.auc(scores[liked], scores[negative])

    return FoldScore(evaluate.auc(scores[fold.liked], scores[fold.negative]), by_kind("movie"), by_kind("series"))


def nested_cv(
    cache: ComponentCache,
    graph: Graph,
    judgements: dict[str, dict],
    implicit: dict[str, float],
    kinds: np.ndarray,
    start: np.ndarray,
    folds: int = 5,
    repeats: int = 2,
    holdout_ids: frozenset[str] | None = None,
) -> tuple[list[FoldScore], list[FoldScore]]:
    """For each outer fold, fit on inner folds of the rest, then score the outer fold.

    Returns the scores of the starting weights and of the fitted weights, per outer fold.
    """
    baseline, fitted = [], []
    for repeat in range(repeats):
        for outer in evaluate.make_folds(graph, judgements, folds, 1, seed=repeat, holdout_ids=holdout_ids):
            held = {str(graph.title_ids[index]) for index in np.concatenate([outer.liked, outer.negative])}
            inner_judgements = {
                t: j for t, j in evaluate.training_judgements(judgements, holdout_ids).items() if t not in held
            }
            inner = evaluate.make_folds(
                graph, inner_judgements, INNER_FOLDS, 1, seed=100 + repeat, holdout_ids=holdout_ids
            )
            matrices = [
                fold_matrix(cache, recommend.seed_weights(fold.train, implicit=implicit, holdout_ids=holdout_ids))
                for fold in inner
            ]
            weights = fit_weights(matrices, inner, start, kinds)
            outer_matrix = fold_matrix(
                cache, recommend.seed_weights(outer.train, implicit=implicit, holdout_ids=holdout_ids)
            )
            baseline.append(score_fold(outer_matrix, start, outer, kinds))
            fitted.append(score_fold(outer_matrix, weights, outer, kinds))
    return baseline, fitted


def fit_all(
    cache: ComponentCache,
    graph: Graph,
    judgements: dict[str, dict],
    implicit: dict[str, float],
    kinds: np.ndarray,
    start: np.ndarray,
    folds: int = 5,
    repeats: int = 2,
    holdout_ids: frozenset[str] | None = None,
) -> np.ndarray:
    """The production weights: fitted on every fold of every repeat."""
    fold_list = evaluate.make_folds(graph, judgements, folds, repeats, holdout_ids=holdout_ids)
    matrices = [
        fold_matrix(cache, recommend.seed_weights(fold.train, implicit=implicit, holdout_ids=holdout_ids))
        for fold in fold_list
    ]
    return fit_weights(matrices, fold_list, start, kinds)


def summarize(scores: list[FoldScore]) -> str:
    def mean(values: list[float]) -> str:
        clean = [value for value in values if not np.isnan(value)]
        return f"{np.mean(clean):.3f} ±{np.std(clean):.3f}" if clean else "   -"

    return f"auc {mean([s.auc for s in scores])} | movies {mean([s.auc_movie for s in scores])} | series {mean([s.auc_series for s in scores])}"
