"""Vibe tags: one or two mood words per title, from its overview, tagline, and reviews.

The words come from the NRC emotion lexicon (6,468 English words, each
tagged with some of eight emotions). A title's text is tokenized, the
share of tokens that carry each emotion is measured, and each share is
compared with the corpus (a z-score), so that "tense" means more tense
than most titles, not merely tense. The top one or two emotions above
Z_MIN become the tags. No model is involved.
"""

import json
import re
from collections import Counter
from importlib import resources

import duckdb
import numpy as np

EMOTIONS = ("anger", "anticipation", "disgust", "fear", "joy", "sadness", "surprise", "trust")
EMOTION_WORDS = {
    "anger": "fierce",
    "anticipation": "gripping",
    "disgust": "grim",
    "fear": "tense",
    "joy": "joyful",
    "sadness": "melancholy",
    "surprise": "surprising",
    "trust": "warm",
}
# Reviews are longer than overviews and speak about the viewer, so they count less.
REVIEW_WEIGHT = 0.5
MAX_REVIEWS = 3
MAX_REVIEW_CHARS = 2000
MIN_TOKENS = 12  # Fewer tokens than this gives no tags.
Z_MIN = 0.75
MAX_TAGS = 2
TOKEN = re.compile(r"[a-z][a-z']+")


def load_lexicon() -> dict[str, frozenset[str]]:
    with resources.files("nrclex.data").joinpath("nrc_en.json").open() as handle:
        raw = json.load(handle)
    return {word: frozenset(e for e in emotions if e in EMOTIONS) for word, emotions in raw.items()}


def tokenize(text: str) -> list[str]:
    return TOKEN.findall(text.lower())


def emotion_rates(text: str, lexicon: dict[str, frozenset[str]]) -> tuple[np.ndarray, int]:
    """Share of tokens carrying each emotion (in EMOTIONS order), and the token count."""
    tokens = tokenize(text)
    counts: Counter[str] = Counter()
    for token in tokens:
        emotions = lexicon.get(token) or (lexicon.get(token[:-1]) if token.endswith("s") else None)
        if emotions:
            counts.update(emotions)
    rates = np.array([counts[emotion] for emotion in EMOTIONS], dtype=float)
    return (rates / len(tokens) if tokens else rates), len(tokens)


def title_rates(overview: str, tagline: str, reviews: list[str], lexicon: dict[str, frozenset[str]]) -> tuple[np.ndarray, int]:
    """Weighted emotion rates of a title: the overview and tagline, plus reviews at REVIEW_WEIGHT."""
    own, own_tokens = emotion_rates(f"{overview} {tagline}", lexicon)
    review_text = " ".join(review[:MAX_REVIEW_CHARS] for review in reviews[:MAX_REVIEWS])
    reviewed, review_tokens = emotion_rates(review_text, lexicon)
    if own_tokens and review_tokens:
        rates = (own + REVIEW_WEIGHT * reviewed) / (1 + REVIEW_WEIGHT)
    else:
        rates = own if own_tokens else reviewed
    return rates, own_tokens + review_tokens


def tags_for(z_scores: np.ndarray) -> list[str]:
    order = np.argsort(-z_scores)
    return [EMOTION_WORDS[EMOTIONS[index]] for index in order[:MAX_TAGS] if z_scores[index] >= Z_MIN]


def build(con: duckdb.DuckDBPyConnection) -> int:
    """Write title_vibes from tmdb_text. Returns the number of titles with at least one tag."""
    lexicon = load_lexicon()
    rows = con.execute("SELECT title_id, overview, tagline, reviews FROM tmdb_text").fetchall()
    title_ids, rates, tokens = [], [], []
    for title_id, overview, tagline, reviews in rows:
        rate, count = title_rates(overview or "", tagline or "", list(reviews or []), lexicon)
        title_ids.append(title_id)
        rates.append(rate)
        tokens.append(count)
    rates = np.array(rates) if rates else np.zeros((0, len(EMOTIONS)))
    tokens = np.array(tokens)

    enough = tokens >= MIN_TOKENS
    mean = rates[enough].mean(axis=0) if enough.any() else np.zeros(len(EMOTIONS))
    spread = rates[enough].std(axis=0) if enough.any() else np.ones(len(EMOTIONS))
    spread[spread == 0] = 1
    z_scores = (rates - mean) / spread

    records = [
        (title_id, int(count), *rate.tolist(), tags_for(z) if count >= MIN_TOKENS else [])
        for title_id, count, rate, z in zip(title_ids, tokens, rates, z_scores)
    ]
    columns = ", ".join(f"{emotion} DOUBLE" for emotion in EMOTIONS)
    con.execute(f"CREATE OR REPLACE TABLE title_vibes (title_id VARCHAR, tokens INTEGER, {columns}, tags VARCHAR[])")
    con.executemany(f"INSERT INTO title_vibes VALUES (?, ?, {', '.join('?' * len(EMOTIONS))}, ?)", records)
    return sum(1 for record in records if record[-1])
