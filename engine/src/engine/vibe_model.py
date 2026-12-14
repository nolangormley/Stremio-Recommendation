"""Mood tags learned from TMDB's human mood keywords.

About 3,200 titles carry a mood keyword that a person set (vibes.MOOD_KEYWORDS).
One logistic regression per tag learns which genres and plot keywords go
with that mood on those titles, and then scores every title. The score is
an odds ratio against the tag's share of the labelled titles, so 3.0 means
"three times the usual odds of this mood". No text is read: on held-out
human tags the genres and keywords rank far better than the emotion
lexicon does (ROADMAP section 9, 2026-11-14).
"""

from collections import Counter
from dataclasses import dataclass

import duckdb
import numpy as np
from scipy import sparse
from scipy.optimize import minimize
from scipy.stats import rankdata

L2 = 0.01
FOLDS = 5
# A keyword is a feature when at least this many labelled titles carry it.
MIN_KEYWORD_TITLES = 3
# Tone keywords ("admiring", "hilarious") sit almost only on labelled titles.
# The titles to tag do not have them, so a keyword with this share of its
# titles labelled, or more, is not a feature.
MAX_LABELLED_SHARE = 0.3
SERIES = "series"


@dataclass
class Features:
    title_ids: list[str]
    names: list[str]
    matrix: sparse.csr_matrix  # title x feature, 0 or 1.


@dataclass
class Scores:
    title_ids: list[str]
    tags: list[str]
    odds: np.ndarray  # title x tag: the odds of the tag over its base odds.

    def by_title(self) -> dict[str, dict[str, float]]:
        return {title_id: dict(zip(self.tags, row.tolist())) for title_id, row in zip(self.title_ids, self.odds)}


def load_features(con: duckdb.DuckDBPyConnection, labelled: set[str], excluded: set[str]) -> Features:
    """Genres, kind, and plot keywords of every title in `titles`.

    `labelled` are the titles with a human mood tag; `excluded` are the mood keywords themselves.
    """
    titles = con.execute("SELECT title_id, kind, genres FROM titles ORDER BY title_id").fetchall()
    keywords: dict[str, set[str]] = {}
    for title_id, keyword in con.execute("SELECT title_id, keyword FROM tmdb_keywords").fetchall():
        keywords.setdefault(title_id, set()).add(keyword)
    pool_count = Counter(keyword for found in keywords.values() for keyword in found)
    labelled_count = Counter(keyword for title_id, found in keywords.items() if title_id in labelled for keyword in found)
    kept = sorted(
        keyword
        for keyword, count in labelled_count.items()
        if count >= MIN_KEYWORD_TITLES and count / pool_count[keyword] < MAX_LABELLED_SHARE and keyword not in excluded
    )
    genres = sorted({genre for _, _, title_genres in titles for genre in title_genres or []})
    names = [f"genre:{genre}" for genre in genres] + [SERIES] + [f"keyword:{keyword}" for keyword in kept]
    column = {name: index for index, name in enumerate(names)}
    rows, columns = [], []
    for row, (title_id, kind, title_genres) in enumerate(titles):
        present = [f"genre:{genre}" for genre in title_genres or []] + [f"keyword:{keyword}" for keyword in keywords.get(title_id, ())]
        if kind == "series":
            present.append(SERIES)
        for name in present:
            if name in column:
                rows.append(row)
                columns.append(column[name])
    matrix = sparse.csr_matrix((np.ones(len(rows)), (rows, columns)), shape=(len(titles), len(names)))
    return Features([title_id for title_id, _, _ in titles], names, matrix)


def fit(matrix: sparse.csr_matrix, labels: np.ndarray, l2: float = L2) -> np.ndarray:
    """Logistic regression weights (the intercept is last), with an L2 penalty on the weights only."""
    count = matrix.shape[0]

    def loss(weights: np.ndarray) -> tuple[float, np.ndarray]:
        margin = matrix @ weights[:-1] + weights[-1]
        error = 1 / (1 + np.exp(-margin)) - labels
        value = np.mean(np.logaddexp(0, margin) - labels * margin) + l2 * weights[:-1] @ weights[:-1] / 2
        return value, np.append(matrix.T @ error / count + l2 * weights[:-1], error.mean())

    return minimize(loss, np.zeros(matrix.shape[1] + 1), jac=True, method="L-BFGS-B").x


def log_odds_ratio(matrix: sparse.csr_matrix, weights: np.ndarray, base_rate: float) -> np.ndarray:
    return matrix @ weights[:-1] + weights[-1] - np.log(base_rate / (1 - base_rate))


def auc(scores: np.ndarray, labels: np.ndarray) -> float:
    """The chance that a positive scores above a negative (ties count half)."""
    ranks = rankdata(scores)
    positives = int(labels.sum())
    negatives = len(labels) - positives
    return float((ranks[labels].sum() - positives * (positives + 1) / 2) / (positives * negatives))


def label_matrix(features: Features, labels: dict[str, set[str]], tags: list[str]) -> tuple[np.ndarray, np.ndarray]:
    """The rows of the labelled titles, and a boolean row x tag matrix of their human tags."""
    rows = np.array([index for index, title_id in enumerate(features.title_ids) if title_id in labels])
    marked = np.array([[tag in labels[features.title_ids[index]] for tag in tags] for index in rows])
    return rows, marked


def score(features: Features, labels: dict[str, set[str]], tags: list[str]) -> Scores:
    """Fit one model per tag on the labelled titles and score every title.

    A tag that all or none of the labelled titles carry keeps odds 1.0 (the usual odds):
    there is nothing to learn, so it is never added by the model, while a human tag survives.
    """
    rows, marked = label_matrix(features, labels, tags)
    train = features.matrix[rows]
    odds = np.ones((len(features.title_ids), len(tags)))
    for column in range(len(tags)):
        if marked[:, column].all() or not marked[:, column].any():
            continue  # Nothing to learn from: the odds stay 1.0, so the tag is never added by the model.
        weights = fit(train, marked[:, column].astype(float))
        odds[:, column] = np.exp(log_odds_ratio(features.matrix, weights, marked[:, column].mean()))
    return Scores(features.title_ids, tags, odds)


def cross_validate(features: Features, labels: dict[str, set[str]], tags: list[str], threshold: float, seed: int = 0) -> dict[str, dict[str, float]]:
    """Held-out AUC per tag, with the precision and recall of `odds >= threshold`.

    A tag that all or none of the labelled titles carry is left out.
    """
    rows, marked = label_matrix(features, labels, tags)
    train = features.matrix[rows]
    fold = np.random.default_rng(seed).integers(0, FOLDS, len(rows))
    report = {}
    for column, tag in enumerate(tags):
        truth = marked[:, column]
        if truth.all() or not truth.any():
            continue
        held_out = np.zeros(len(rows))
        for index in range(FOLDS):
            inside = fold != index
            weights = fit(train[inside], truth[inside].astype(float))
            held_out[~inside] = log_odds_ratio(train[~inside], weights, truth[inside].mean())
        tagged = held_out >= np.log(threshold)
        report[tag] = {
            "titles": int(truth.sum()),
            "base": float(truth.mean()),
            "auc": auc(held_out, truth),
            "tagged": int(tagged.sum()),
            "precision": float(truth[tagged].mean()) if tagged.any() else 0.0,
            "recall": float(tagged[truth].mean()),
        }
    return report
