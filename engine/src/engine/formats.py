"""Classify each series as drop-in, in order, or anthology.

A drop-in show can be watched from any episode (sitcoms, adult animation,
procedurals, reality TV, talk shows). An in-order series makes little sense
out of order. An anthology is in order within a season (American Horror
Story, competition shows with a season arc).

The rule is a transparent sum of evidence from IMDb genres, TMDB keywords and
the episode runtime. It is a first version: once the household labels about
60 series, a fitted model can replace it if it does better on held-out labels.
"""

import json
import math
from collections.abc import Iterable, Sequence
from pathlib import Path

import duckdb
import numpy as np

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


def classify(genres: Iterable[str], keywords: Iterable[str], runtime_minutes: int | None) -> tuple[str, float]:
    """Return the format and a 0-1 drop-in score."""
    genres = list(genres)
    keywords = set(keywords)
    score = 1 / (1 + math.exp(-(evidence(genres, keywords, runtime_minutes) - THRESHOLD)))
    if keywords & MINISERIES_KEYWORDS:
        return IN_ORDER, score
    if keywords & (ANTHOLOGY_KEYWORDS | SEASON_ARC_KEYWORDS) or any(keyword.endswith(SEASON_ARC_SUFFIX) for keyword in keywords):
        return ANTHOLOGY, score
    return (DROP_IN if score >= 0.5 else IN_ORDER), score


def build(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """Write series_format (title_id, format, score) for every series. Returns the count per format."""
    rows = con.execute("""
        SELECT titles.title_id, coalesce(titles.genres, []), titles.runtime_minutes,
            coalesce(list(tmdb_keywords.keyword) FILTER (WHERE tmdb_keywords.keyword IS NOT NULL), [])
        FROM titles LEFT JOIN tmdb_keywords USING (title_id)
        WHERE titles.kind = 'series'
        GROUP BY ALL
    """).fetchall()
    formats = [(title_id, *classify(genres, keywords, runtime)) for title_id, genres, runtime, keywords in rows]
    con.execute("CREATE OR REPLACE TABLE series_format (title_id VARCHAR PRIMARY KEY, format VARCHAR, score DOUBLE)")
    con.executemany("INSERT INTO series_format VALUES (?, ?, ?)", formats)
    counts: dict[str, int] = {}
    for _, series_format, _ in formats:
        counts[series_format] = counts.get(series_format, 0) + 1
    return counts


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
    """How often the rule agrees with the labels, with the shows where it does not."""
    con.execute("CREATE OR REPLACE TEMP TABLE format_labels (title_id VARCHAR, label VARCHAR)")
    con.executemany("INSERT INTO format_labels VALUES (?, ?)", list(labels.items()))
    rows = con.execute("""
        SELECT titles.name, format_labels.label,
            CASE series_format.format WHEN ? THEN ? ELSE series_format.format END AS rule
        FROM format_labels JOIN series_format USING (title_id) JOIN titles USING (title_id)
        ORDER BY titles.name
    """, [ANTHOLOGY, IN_ORDER]).fetchall()
    misses = [(name, label, rule) for name, label, rule in rows if label != rule]
    return {"labels": len(rows), "agree": len(rows) - len(misses), "misses": misses}
