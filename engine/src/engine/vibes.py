"""Vibe tags: one or two mood words per title.

The tags come from TMDB's human mood keywords (MOOD_KEYWORDS) and from a
model that learns from them which genres and plot keywords go with each
mood (vibe_model.py, choose_tags()). The emotion lexicon below tags titles
only when there are too few human keywords to learn from; its rates also
feed tone_vectors().

The lexicon is the NRC emotion lexicon (6,468 English words, each
tagged with some of eight emotions). A title's text is tokenized, each
token is weighted by its rarity in the corpus (IDF, so that plot nouns
such as "young" or "police" count little), and the weighted share of
tokens that carry each emotion is measured. Each share is compared with
the corpus (a z-score), so that "tense" means more tense than most
titles, not merely tense. Tags combine the emotions that mean something
in plot summaries (TAGS); the top one or two above Z_MIN are kept.
"""

import json
import re
from collections import Counter
from importlib import resources

import duckdb
import numpy as np

from engine import vibe_model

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
# TMDB's mood keywords are set by people. They are the labels of the mood model.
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
# The mood model needs this many titles with a human mood keyword.
MIN_LABELLED = 200
# The model tags a title when the odds of the mood are this many times the usual odds.
MODEL_MIN_ODDS = 2.0
# A mood that fits a third of all titles does not filter much ("feel-good" is close to
# "comedy" at odds 2.0), so the model gives a tag to this share of the titles at most.
MAX_TAG_SHARE = 0.15
# A human keyword is dropped when the model gives the mood under this share of the
# usual odds: "amused" on a horror film is about the viewer, not a feel-good film.
HUMAN_MIN_ODDS = 0.5
# Moods that do not go together. When a title has both and the model supports only one
# (odds of 1.0 or more against less), the other is dropped: "amused" on Die Hard.
# "feel-good" with "melancholy" is not a clash: bittersweet titles have both.
CLASHES = frozenset(frozenset(("feel-good", other)) for other in ("tense", "dark"))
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
    """All tags per title from TMDB's mood keywords (see MOOD_KEYWORDS), most frequent tag first."""
    if not con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'tmdb_keywords'").fetchone()[0]:
        return {}
    tag_of = {keyword: tag for tag, keywords in MOOD_KEYWORDS.items() for keyword in keywords}
    tags: dict[str, Counter[str]] = {}
    for title_id, keyword in con.execute(
        "SELECT title_id, keyword FROM tmdb_keywords WHERE list_contains($k, keyword) ORDER BY title_id, keyword",
        {"k": list(tag_of)},
    ).fetchall():
        tags.setdefault(title_id, Counter())[tag_of[keyword]] += 1
    return {
        title_id: [tag for tag, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]
        for title_id, counts in tags.items()
    }


def mood_features(con: duckdb.DuckDBPyConnection, human: dict[str, list[str]]) -> vibe_model.Features | None:
    """The mood model's features, or None with fewer than MIN_LABELLED human-tagged titles."""
    if len(human) < MIN_LABELLED:
        return None
    mood_keywords = {keyword for keywords in MOOD_KEYWORDS.values() for keyword in keywords}
    return vibe_model.load_features(con, set(human), mood_keywords)


def tag_thresholds(scores: vibe_model.Scores) -> dict[str, float]:
    """The odds from which the model gives each tag: MODEL_MIN_ODDS, or more to keep to MAX_TAG_SHARE."""
    limits = np.quantile(scores.odds, 1 - MAX_TAG_SHARE, axis=0)
    return {tag: max(MODEL_MIN_ODDS, float(limit)) for tag, limit in zip(scores.tags, limits)}


def choose_tags(human: list[str], odds: dict[str, float], thresholds: dict[str, float]) -> list[str]:
    """Up to MAX_TAGS tags: the human tags that the model does not contradict, then the model's own, without clashes.

    `odds` is the model's odds ratio per tag (1.0 is the usual odds of the tag); the model
    gives a tag from its `thresholds` entry (see tag_thresholds()), strongest first.
    """
    kept = [tag for tag in human if odds[tag] >= HUMAN_MIN_ODDS]
    strength = {tag: odds[tag] / thresholds[tag] for tag in odds}
    learned = [tag for tag in sorted(strength, key=lambda tag: -strength[tag]) if strength[tag] >= 1 and tag not in kept]
    return without_clashes(kept + learned, odds)[:MAX_TAGS]


def without_clashes(tags: list[str], odds: dict[str, float]) -> list[str]:
    """`tags` without each tag that the model doubts while it supports a clashing tag (see CLASHES)."""
    doubted = {
        tag
        for tag in tags
        if odds[tag] < 1 and any(frozenset((tag, other)) in CLASHES and odds[other] >= 1 for other in tags)
    }
    return [tag for tag in tags if tag not in doubted]


def model_report(con: duckdb.DuckDBPyConnection) -> dict[str, dict[str, float]]:
    """Held-out accuracy of the mood model per tag (see vibe_model.cross_validate()); empty without a model."""
    human = keyword_tags(con)
    features = mood_features(con, human)
    if features is None:
        return {}
    return vibe_model.cross_validate(features, {title_id: set(tags) for title_id, tags in human.items()}, list(TAGS), MODEL_MIN_ODDS)


def build(con: duckdb.DuckDBPyConnection) -> int:
    """Write title_vibes: the lexicon's emotion rates per title of tmdb_text, and the tags.

    With MIN_LABELLED human-tagged titles the tags come from choose_tags(); with fewer,
    a human tag wins and the lexicon tags the rest. Returns the number of titles with a tag."""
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

    human = keyword_tags(con)
    features = mood_features(con, human)
    if features is None:
        tagged = {title_id: tags[:MAX_TAGS] for title_id, tags in human.items()}
        for title_id, count, z in zip(title_ids, tokens, z_scores):
            if title_id not in tagged and count >= MIN_TOKENS:
                tagged[title_id] = tags_for(z)
    else:
        scores = vibe_model.score(features, {title_id: set(tags) for title_id, tags in human.items()}, list(TAGS))
        thresholds = tag_thresholds(scores)
        tagged = {title_id: choose_tags(human.get(title_id, []), odds, thresholds) for title_id, odds in scores.by_title().items()}
    records = [(title_id, int(count), *rate.tolist(), tagged.get(title_id, [])) for title_id, count, rate in zip(title_ids, tokens, rates)]
    texted = set(title_ids)
    records += [(title_id, 0, *[0.0] * len(EMOTIONS), tags) for title_id, tags in tagged.items() if tags and title_id not in texted]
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
