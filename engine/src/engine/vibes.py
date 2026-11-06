"""Vibe tags: one or two mood words per title, from its overview, tagline, and reviews.

The words come from the NRC emotion lexicon (6,468 English words, each
tagged with some of eight emotions). A title's text is tokenized, each
token is weighted by its rarity in the corpus (IDF, so that plot nouns
such as "young" or "police" count little), and the weighted share of
tokens that carry each emotion is measured. Each share is compared with
the corpus (a z-score), so that "tense" means more tense than most
titles, not merely tense. Tags combine the emotions that mean something
in plot summaries (TAGS); the top one or two above Z_MIN are kept. No
model is involved.
"""

import json
import re
from collections import Counter
from importlib import resources

import duckdb
import numpy as np

EMOTIONS = ("anger", "anticipation", "disgust", "fear", "joy", "sadness", "surprise", "trust")
# The emotions that describe the tone of a plot (see TAGS), as tone_vectors() uses them.
TONE_EMOTIONS = ("anger", "disgust", "fear", "joy", "sadness", "surprise")
# Tag -> the emotions it averages. "trust" and "anticipation" fire on plot nouns
# (police, father, team, young, time), so they are not tagged.
TAGS = {
    "tense": ("fear",),
    "melancholy": ("sadness",),
    "dark": ("anger", "disgust"),
    "feel-good": ("joy",),
    "twisty": ("surprise",),
}
# TMDB's mood keywords are set by people, so where a title has any they
# replace the lexicon's tags.
MOOD_KEYWORDS = {
    "tense": ("suspenseful", "intense", "tense", "frightened", "anxious", "horrified"),
    "melancholy": ("melancholy", "depressing", "somber", "sad", "sentimental"),
    "dark": ("dark", "harsh", "disgusted", "hostile", "cynicism", "brutality"),
    "feel-good": ("amused", "cheerful", "joyful", "lighthearted", "playful", "comforting", "wholesome", "whimsical"),
    "twisty": ("mysterious", "shocking"),
}
# Reviews are longer than overviews and speak about the viewer, so they count little.
REVIEW_WEIGHT = 0.25
MAX_REVIEWS = 3
MAX_REVIEW_CHARS = 2000
# Fewer tokens than this gives no tags: in a 12-word synopsis one rare word decides.
MIN_TOKENS = 20
# A share measured over more tokens is better evidence, so its z-score is scaled
# by sqrt(tokens / median), with tokens capped at Z_TOKEN_CAP.
Z_TOKEN_CAP = 400
Z_MIN = 0.75
MAX_TAGS = 2
TOKEN = re.compile(r"[a-z][a-z']+")


def load_lexicon() -> dict[str, frozenset[str]]:
    with resources.files("nrclex.data").joinpath("nrc_en.json").open() as handle:
        raw = json.load(handle)
    return {word: frozenset(e for e in emotions if e in EMOTIONS) for word, emotions in raw.items()}


def tokenize(text: str) -> list[str]:
    return TOKEN.findall(text.lower())


def lookup(token: str, lexicon: dict[str, frozenset[str]]) -> frozenset[str] | None:
    return lexicon.get(token) or (lexicon.get(token[:-1]) if token.endswith("s") else None)


def emotion_rates(text: str, lexicon: dict[str, frozenset[str]], idf: dict[str, float] | None = None) -> tuple[np.ndarray, int]:
    """Weighted share of tokens carrying each emotion (in EMOTIONS order), and the token count.

    Each token weighs its IDF (1.0 without `idf`), so common words count less.
    """
    tokens = tokenize(text)
    weights: Counter[str] = Counter()
    total = 0.0
    for token in tokens:
        weight = idf.get(token, 1.0) if idf else 1.0
        total += weight
        emotions = lookup(token, lexicon)
        if emotions:
            for emotion in emotions:
                weights[emotion] += weight
    rates = np.array([weights[emotion] for emotion in EMOTIONS], dtype=float)
    return (rates / total if total else rates), len(tokens)


def review_text(reviews: list[str]) -> str:
    return " ".join(review[:MAX_REVIEW_CHARS] for review in reviews[:MAX_REVIEWS])


def title_rates(
    overview: str, tagline: str, reviews: list[str], lexicon: dict[str, frozenset[str]], idf: dict[str, float] | None = None
) -> tuple[np.ndarray, int]:
    """Weighted emotion rates of a title: the overview and tagline, plus reviews at REVIEW_WEIGHT."""
    own, own_tokens = emotion_rates(f"{overview} {tagline}", lexicon, idf)
    reviewed, review_tokens = emotion_rates(review_text(reviews), lexicon, idf)
    if own_tokens and review_tokens:
        rates = (own + REVIEW_WEIGHT * reviewed) / (1 + REVIEW_WEIGHT)
    else:
        rates = own if own_tokens else reviewed
    return rates, own_tokens + review_tokens


def tags_for(z_scores: np.ndarray) -> list[str]:
    """The top MAX_TAGS tags whose mean emotion z-score is at least Z_MIN."""
    scored = {tag: float(np.mean([z_scores[EMOTIONS.index(emotion)] for emotion in emotions])) for tag, emotions in TAGS.items()}
    ranked = sorted(scored, key=lambda tag: -scored[tag])
    return [tag for tag in ranked[:MAX_TAGS] if scored[tag] >= Z_MIN]


def z_scored(rates: np.ndarray, tokens: np.ndarray, mean: np.ndarray, spread: np.ndarray, median_tokens: float) -> np.ndarray:
    """Standardize each emotion share, scaled up for longer texts (see Z_TOKEN_CAP)."""
    evidence = np.sqrt(np.minimum(tokens, Z_TOKEN_CAP) / max(median_tokens, 1.0))
    return (rates - mean) / spread * evidence[:, None]


def inverse_document_frequency(documents: list[str]) -> dict[str, float]:
    """log(N / df) per token over `documents`, for the tokens that appear in more than one."""
    frequency: Counter[str] = Counter()
    for document in documents:
        frequency.update(set(tokenize(document)))
    count = len(documents)
    return {token: float(np.log(count / df)) for token, df in frequency.items()}


def keyword_tags(con: duckdb.DuckDBPyConnection) -> dict[str, list[str]]:
    """Tags per title from TMDB's mood keywords (see MOOD_KEYWORDS), most frequent tag first."""
    if not con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'tmdb_keywords'").fetchone()[0]:
        return {}
    tag_of = {keyword: tag for tag, keywords in MOOD_KEYWORDS.items() for keyword in keywords}
    tags: dict[str, Counter[str]] = {}
    for title_id, keyword in con.execute("SELECT title_id, keyword FROM tmdb_keywords WHERE list_contains($k, keyword)", {"k": list(tag_of)}).fetchall():
        tags.setdefault(title_id, Counter())[tag_of[keyword]] += 1
    return {title_id: [tag for tag, _ in counts.most_common(MAX_TAGS)] for title_id, counts in tags.items()}


def build(con: duckdb.DuckDBPyConnection) -> int:
    """Write title_vibes from tmdb_text, with TMDB mood keywords overriding where present.

    Returns the number of titles with at least one tag."""
    lexicon = load_lexicon()
    rows = con.execute("SELECT title_id, overview, tagline, reviews FROM tmdb_text").fetchall()
    idf = inverse_document_frequency([f"{overview or ''} {tagline or ''} {review_text(list(reviews or []))}" for _, overview, tagline, reviews in rows])
    title_ids, rates, tokens = [], [], []
    for title_id, overview, tagline, reviews in rows:
        rate, count = title_rates(overview or "", tagline or "", list(reviews or []), lexicon, idf)
        title_ids.append(title_id)
        rates.append(rate)
        tokens.append(count)
    rates = np.array(rates) if rates else np.zeros((0, len(EMOTIONS)))
    tokens = np.array(tokens)

    enough = tokens >= MIN_TOKENS
    mean = rates[enough].mean(axis=0) if enough.any() else np.zeros(len(EMOTIONS))
    spread = rates[enough].std(axis=0) if enough.any() else np.ones(len(EMOTIONS))
    spread[spread == 0] = 1
    z_scores = z_scored(rates, tokens, mean, spread, float(np.median(tokens[enough])) if enough.any() else 1.0)

    curated = keyword_tags(con)
    records = [
        (title_id, int(count), *rate.tolist(), curated.get(title_id) or (tags_for(z) if count >= MIN_TOKENS else []))
        for title_id, count, rate, z in zip(title_ids, tokens, rates, z_scores)
    ]
    for title_id, tags in curated.items():
        if title_id not in set(title_ids):
            records.append((title_id, 0, *[0.0] * len(EMOTIONS), tags))
    columns = ", ".join(f"{emotion} DOUBLE" for emotion in EMOTIONS)
    con.execute(f"CREATE OR REPLACE TABLE title_vibes (title_id VARCHAR, tokens INTEGER, {columns}, tags VARCHAR[])")
    con.executemany(f"INSERT INTO title_vibes VALUES (?, ?, {', '.join('?' * len(EMOTIONS))}, ?)", records)
    return sum(1 for record in records if record[-1])


def tone_vectors(con: duckdb.DuckDBPyConnection, title_ids: np.ndarray) -> np.ndarray:
    """Unit-length z-scores of the TONE_EMOTIONS rates per title, in `title_ids` order.

    A title with no row in title_vibes, or with fewer than MIN_TOKENS tokens, gets a zero vector.
    """
    tone = np.zeros((len(title_ids), len(TONE_EMOTIONS)))
    if not con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'title_vibes'").fetchone()[0]:
        return tone
    rows = con.execute(
        f"SELECT title_id, {', '.join(TONE_EMOTIONS)} FROM title_vibes WHERE tokens >= {MIN_TOKENS}"
    ).fetchall()
    if not rows:
        return tone
    rates = np.array([row[1:] for row in rows], dtype=float)
    spread = rates.std(axis=0)
    spread[spread == 0] = 1
    z_scores = (rates - rates.mean(axis=0)) / spread
    norms = np.linalg.norm(z_scores, axis=1, keepdims=True)
    z_scores = np.divide(z_scores, norms, out=np.zeros_like(z_scores), where=norms > 0)
    index_of = {title_id: index for index, title_id in enumerate(title_ids)}
    for row, z_score in zip(rows, z_scores):
        if row[0] in index_of:
            tone[index_of[row[0]]] = z_score
    return tone
