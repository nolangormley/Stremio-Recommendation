"""Classify each series as drop-in, in order, or anthology.

A drop-in show can be watched from any episode (sitcoms, adult animation,
procedurals, reality TV, talk shows). An in-order series makes little sense
out of order. An anthology is in order within a season (American Horror
Story, competition shows with a season arc).

The rule is a transparent sum of evidence from IMDb genres, TMDB keywords and
the episode runtime. With MIN_LABELS household labels from the /rate Drop-in
tab, build() fits a logistic model on the same signals plus the start year and
the TV network type, with its weights shrunk toward the rule's. The model
replaces the rule's drop-in score only when it beats the rule in
cross-validation on the labels.
"""

import json
import math
from collections.abc import Iterable, Sequence
from pathlib import Path

import duckdb
import numpy as np
from scipy.optimize import minimize

DROP_IN = "drop_in"
IN_ORDER = "in_order"
ANTHOLOGY = "anthology"

KEYWORD_EVIDENCE = {
    "sitcom": 2.0,
    "adult animation": 2.0,
    "sketch comedy": 2.0,
    "police procedural": 2.0,
    "medical drama": 2.0,
    "legal drama": 2.0,
}
GENRE_EVIDENCE = {
    "Reality-TV": 2.0,
    "Talk-Show": 2.0,
    "Game-Show": 1.0,
    "Comedy": 1.0,
    "Animation": 0.5,
    "Thriller": -1.0,
    "Horror": -1.0,
    "Mystery": -0.5,
}
# A documentary series is drop-in (nature, science, MythBusters), but true
# crime docuseries usually tell one case in order (Making a Murderer).
DOCUMENTARY_EVIDENCE = 1.5
SHORT_EPISODE_MINUTES = 30
SHORT_EPISODE_EVIDENCE = 1.0
LONG_EPISODE_MINUTES = 40
LONG_EPISODE_EVIDENCE = -0.5
# The evidence sum at which a show is equally likely to be either.
THRESHOLD = 1.0

MINISERIES_KEYWORDS = frozenset({"miniseries"})
ANTHOLOGY_KEYWORDS = frozenset({"anthology", "horror anthology"})
# Competition and dating formats have a season arc ("cooking competition", "reality competition", ...).
SEASON_ARC_KEYWORDS = frozenset({"competition", "dating show", "elimination"})
SEASON_ARC_SUFFIX = " competition"

# TV network types. Broadcast and unscripted cable series are mostly episodic,
# streaming and premium series mostly serialized, and anime is mostly serialized.
NETWORK_GROUPS = {
    "broadcast": frozenset({"ABC", "NBC", "CBS", "FOX", "The CW", "UPN", "The WB", "Syndication"}),
    "streaming": frozenset({"Netflix", "Prime Video", "Hulu", "Disney+", "Apple TV", "Apple TV+", "HBO Max", "Max", "Paramount+", "Peacock"}),
    "premium": frozenset({"HBO", "Showtime", "Starz", "AMC", "FX"}),
    "unscripted": frozenset({"TLC", "Discovery", "A&E", "Travel Channel", "History", "Food Network", "HGTV", "Bravo", "Animal Planet",
                             "Investigation Discovery", "National Geographic", "Lifetime", "E!", "Science Channel", "Destination America"}),
    "anime": frozenset({"TOKYO MX", "AT-X", "TV Tokyo", "BS11", "MBS", "Fuji TV", "TV Aichi", "Nippon TV", "TBS Television"}),
}
MODEL_GENRES = ["Reality-TV", "Talk-Show", "Game-Show", "Comedy", "Animation", "Thriller", "Horror", "Mystery", "Crime", "Drama", "Sci-Fi", "Fantasy"]
SITCOM_KEYWORDS = frozenset({"sitcom", "adult animation", "sketch comedy"})
PROCEDURAL_KEYWORDS = frozenset({"police procedural", "medical drama", "legal drama"})
UNKNOWN_START_YEAR = 2010
# Fewer drop-in and in-order labels than this, and the rule is used as is.
MIN_LABELS = 60
# The pull of each model weight toward the rule's weight; 1.0 was best in
# 10-fold cross-validation on 141 labels (2026-11-02).
MODEL_L2 = 1.0
CV_FOLDS = 10
CV_REPEATS = 5


def evidence(genres: Iterable[str], keywords: Iterable[str], runtime_minutes: int | None) -> float:
    genres = set(genres)
    keywords = set(keywords)
    total = sum(KEYWORD_EVIDENCE.get(keyword, 0.0) for keyword in keywords)
    total += sum(GENRE_EVIDENCE.get(genre, 0.0) for genre in genres)
    if "Documentary" in genres and "Crime" not in genres:
        total += DOCUMENTARY_EVIDENCE
    if runtime_minutes is not None:
        if runtime_minutes <= SHORT_EPISODE_MINUTES:
            total += SHORT_EPISODE_EVIDENCE
        elif runtime_minutes >= LONG_EPISODE_MINUTES:
            total += LONG_EPISODE_EVIDENCE
    return total


def classify(
    genres: Iterable[str], keywords: Iterable[str], runtime_minutes: int | None, score: float | None = None
) -> tuple[str, float]:
    """Return the format and a 0-1 drop-in score. `score` replaces the rule's score (a fitted model's probability)."""
    genres = list(genres)
    keywords = set(keywords)
    if score is None:
        score = 1 / (1 + math.exp(-(evidence(genres, keywords, runtime_minutes) - THRESHOLD)))
    if keywords & MINISERIES_KEYWORDS:
        return IN_ORDER, score
    if keywords & (ANTHOLOGY_KEYWORDS | SEASON_ARC_KEYWORDS) or any(keyword.endswith(SEASON_ARC_SUFFIX) for keyword in keywords):
        return ANTHOLOGY, score
    return (DROP_IN if score >= 0.5 else IN_ORDER), score


def model_features(
    genres: Iterable[str], keywords: Iterable[str], networks: Iterable[str], runtime_minutes: int | None, start_year: int | None
) -> list[float]:
    genres, keywords, networks = set(genres), set(keywords), set(networks)
    year = UNKNOWN_START_YEAR if start_year is None else start_year
    return [
        *(float(genre in genres) for genre in MODEL_GENRES),
        float("Documentary" in genres and "Crime" not in genres),
        float(bool(keywords & SITCOM_KEYWORDS)),
        float(bool(keywords & PROCEDURAL_KEYWORDS)),
        float(runtime_minutes is not None and runtime_minutes <= SHORT_EPISODE_MINUTES),
        float(runtime_minutes is not None and runtime_minutes >= LONG_EPISODE_MINUTES),
        float(np.clip((year - 2005) / 10, -2, 2)),
        float(year < 2005),
        *(float(bool(networks & group)) for group in NETWORK_GROUPS.values()),
    ]


# The rule's weights in model_features() order, with the bias first. The new signals start at 0.
RULE_WEIGHTS = np.array([
    -THRESHOLD,
    *(GENRE_EVIDENCE.get(genre, 0.0) for genre in MODEL_GENRES),
    DOCUMENTARY_EVIDENCE,
    max(KEYWORD_EVIDENCE[keyword] for keyword in SITCOM_KEYWORDS),
    max(KEYWORD_EVIDENCE[keyword] for keyword in PROCEDURAL_KEYWORDS),
    SHORT_EPISODE_EVIDENCE,
    LONG_EPISODE_EVIDENCE,
    0.0, 0.0,
    *(0.0 for _ in NETWORK_GROUPS),
])


def fit_model(features: np.ndarray, drop_in: np.ndarray, l2: float = MODEL_L2) -> np.ndarray:
    """Logistic regression with the weights (not the bias) shrunk toward RULE_WEIGHTS."""

    def loss(weights: np.ndarray) -> tuple[float, np.ndarray]:
        logits = features @ weights[1:] + weights[0]
        residuals = 1 / (1 + np.exp(-logits)) - drop_in
        shift = weights[1:] - RULE_WEIGHTS[1:]
        value = np.sum(np.logaddexp(0, logits) - drop_in * logits) + l2 * np.sum(shift**2)
        return value, np.concatenate([[residuals.sum()], features.T @ residuals + 2 * l2 * shift])

    return minimize(loss, RULE_WEIGHTS.copy(), jac=True, method="L-BFGS-B").x


def predict_model(weights: np.ndarray, features: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-(features @ weights[1:] + weights[0])))


def cross_validate(features: np.ndarray, drop_in: np.ndarray, rule_scores: np.ndarray, seed: int = 7) -> tuple[float, float]:
    """Mean accuracy of the model and of the rule in repeated, stratified CV_FOLDS-fold cross-validation."""
    rng = np.random.default_rng(seed)
    accuracies = []
    for _ in range(CV_REPEATS):
        folds = np.empty(len(drop_in), dtype=int)
        for outcome in (0.0, 1.0):
            members = rng.permutation(np.flatnonzero(drop_in == outcome))
            folds[members] = np.arange(len(members)) % CV_FOLDS
        predicted = np.zeros(len(drop_in))
        for fold in range(CV_FOLDS):
            held_out = folds == fold
            predicted[held_out] = predict_model(fit_model(features[~held_out], drop_in[~held_out]), features[held_out])
        accuracies.append(np.mean((predicted >= 0.5) == drop_in))
    return float(np.mean(accuracies)), float(np.mean((rule_scores >= 0.5) == drop_in))


def build(con: duckdb.DuckDBPyConnection, labels: dict[str, str] | None = None) -> dict:
    """Write series_format (title_id, format, score) for every series.

    `labels` (from load_labels()) train the model. Returns the count per format,
    and the cross-validated accuracy of the model and the rule when they were compared.
    """
    has_networks = con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'tmdb_networks'").fetchone()[0]
    networks = "coalesce(list(DISTINCT tmdb_networks.network) FILTER (WHERE tmdb_networks.network IS NOT NULL), [])" if has_networks else "[]"
    network_join = "LEFT JOIN tmdb_networks USING (title_id)" if has_networks else ""
    rows = con.execute(f"""
        SELECT titles.title_id, coalesce(titles.genres, []), titles.runtime_minutes, titles.start_year,
            coalesce(list(DISTINCT tmdb_keywords.keyword) FILTER (WHERE tmdb_keywords.keyword IS NOT NULL), []), {networks}
        FROM titles LEFT JOIN tmdb_keywords USING (title_id) {network_join}
        WHERE titles.kind = 'series'
        GROUP BY ALL
        ORDER BY titles.title_id
    """).fetchall()
    rule = [classify(genres, keywords, runtime) for _, genres, runtime, _, keywords, _ in rows]
    scores: list[float | None] = [None] * len(rows)
    report: dict = {"model": False}

    labels = labels or {}
    labelled = [index for index, row in enumerate(rows) if row[0] in labels]
    if len(labelled) >= MIN_LABELS:
        features = np.array([model_features(genres, keywords, networks, runtime, year) for _, genres, runtime, year, keywords, networks in rows])
        drop_in = np.array([labels[rows[index][0]] == DROP_IN for index in labelled], dtype=float)
        rule_scores = np.array([rule[index][1] for index in labelled])
        model_accuracy, rule_accuracy = cross_validate(features[labelled], drop_in, rule_scores)
        report = {"labels": len(labelled), "model_accuracy": round(model_accuracy, 3), "rule_accuracy": round(rule_accuracy, 3),
                  "model": model_accuracy > rule_accuracy}
        if report["model"]:
            scores = list(predict_model(fit_model(features[labelled], drop_in), features))

    formats = [(row[0], *classify(row[1], row[4], row[2], score)) for row, score in zip(rows, scores)]
    con.execute("CREATE OR REPLACE TABLE series_format (title_id VARCHAR PRIMARY KEY, format VARCHAR, score DOUBLE)")
    con.executemany("INSERT INTO series_format VALUES (?, ?, ?)", formats)
    counts: dict[str, int] = {}
    for _, series_format, _ in formats:
        counts[series_format] = counts.get(series_format, 0) + 1
    return {"counts": counts, **report}


def load_labels(path: Path | None) -> dict[str, str]:
    """The household's answers from the /rate Drop-in tab: title id -> DROP_IN or IN_ORDER ("unsure" is left out)."""
    if not path or not path.exists():
        return {}
    labels = json.loads(path.read_text())
    return {title_id: label["format"] for title_id, label in labels.items() if label["format"] in (DROP_IN, IN_ORDER)}


def apply_labels(series_formats: np.ndarray, title_ids: Sequence[str], labels: dict[str, str]) -> np.ndarray:
    """A label replaces the rule. An "in order" label keeps a series that the rule calls an anthology as one."""
    labelled = series_formats.copy()
    for index, title_id in enumerate(title_ids):
        label = labels.get(title_id)
        if label == DROP_IN or (label == IN_ORDER and labelled[index] != ANTHOLOGY):
            labelled[index] = label
    return labelled


def agreement(con: duckdb.DuckDBPyConnection, labels: dict[str, str]) -> dict:
    """How often series_format agrees with the labels, with the shows where it does not."""
    con.execute("CREATE OR REPLACE TEMP TABLE format_labels (title_id VARCHAR, label VARCHAR)")
    con.executemany("INSERT INTO format_labels VALUES (?, ?)", list(labels.items()))
    rows = con.execute("""
        SELECT titles.name, format_labels.label,
            CASE series_format.format WHEN ? THEN ? ELSE series_format.format END AS rule
        FROM format_labels JOIN series_format USING (title_id) JOIN titles USING (title_id)
        ORDER BY titles.name, titles.title_id
    """, [ANTHOLOGY, IN_ORDER]).fetchall()
    misses = [(name, label, rule) for name, label, rule in rows if label != rule]
    return {"labels": len(rows), "agree": len(rows) - len(misses), "misses": misses}
