import duckdb
import numpy as np
import pytest

from engine import vibes

LEXICON = {
    "dread": frozenset({"fear"}),
    "terror": frozenset({"fear", "anger"}),
    "grief": frozenset({"sadness"}),
    "delight": frozenset({"joy"}),
    "friend": frozenset({"trust"}),
    "horrors": frozenset({"fear"}),
}


def test_tokenize_and_rates_with_a_plural_fallback():
    rates, count = vibes.emotion_rates("Dread, terror and grief. Terrors!", LEXICON)
    assert count == 5
    # fear: dread, terror, terror(s) -> 3/5; anger: terror, terrors -> 2/5; sadness 1/5.
    assert rates[vibes.EMOTIONS.index("fear")] == pytest.approx(3 / 5)
    assert rates[vibes.EMOTIONS.index("anger")] == pytest.approx(2 / 5)
    assert rates[vibes.EMOTIONS.index("sadness")] == pytest.approx(1 / 5)
    assert vibes.emotion_rates("", LEXICON) == (pytest.approx(np.zeros(8)), 0)


def test_reviews_count_less_than_the_overview():
    own, _ = vibes.emotion_rates("dread dread", LEXICON)
    rates, count = vibes.title_rates("dread dread", "", ["delight delight"], LEXICON)
    assert count == 4
    weight = vibes.REVIEW_WEIGHT
    assert rates[vibes.EMOTIONS.index("fear")] == pytest.approx(1 / (1 + weight))
    assert rates[vibes.EMOTIONS.index("joy")] == pytest.approx(weight / (1 + weight))
    # Without an overview the reviews stand alone.
    alone, _ = vibes.title_rates("", "", ["delight"], LEXICON)
    assert alone[vibes.EMOTIONS.index("joy")] == 1.0


def test_tags_take_the_top_emotions_above_the_threshold():
    z = np.zeros(8)
    z[vibes.EMOTIONS.index("fear")] = 2.0
    z[vibes.EMOTIONS.index("sadness")] = 1.0
    z[vibes.EMOTIONS.index("joy")] = 0.5
    z[vibes.EMOTIONS.index("trust")] = 5.0  # Not a tag.
    assert vibes.tags_for(z) == ["tense", "melancholy"]
    assert vibes.tags_for(np.zeros(8)) == []
    dark = np.zeros(8)
    dark[vibes.EMOTIONS.index("anger")] = 2.0
    dark[vibes.EMOTIONS.index("disgust")] = 1.0
    assert vibes.tags_for(dark) == ["dark"]  # Mean 1.5 for "dark"; anger alone is not a tag.


def test_idf_weighting_discounts_common_words():
    idf = vibes.inverse_document_frequency(["dread dread", "dread grief", "grief delight"])
    assert idf["dread"] == pytest.approx(np.log(3 / 2)) and idf["delight"] == pytest.approx(np.log(3))
    plain, _ = vibes.emotion_rates("dread delight", LEXICON)
    weighted, _ = vibes.emotion_rates("dread delight", LEXICON, idf)
    assert plain[vibes.EMOTIONS.index("fear")] == plain[vibes.EMOTIONS.index("joy")]
    assert weighted[vibes.EMOTIONS.index("joy")] > weighted[vibes.EMOTIONS.index("fear")]


def test_build_scores_titles_against_the_corpus(monkeypatch):
    monkeypatch.setattr(vibes, "load_lexicon", lambda: LEXICON)
    monkeypatch.setattr(vibes, "MIN_TOKENS", 3)
    monkeypatch.setattr(vibes, "Z_TOKEN_CAP", 3)
    with duckdb.connect() as con:
        con.execute("CREATE TABLE tmdb_text (title_id VARCHAR, overview VARCHAR, tagline VARCHAR, reviews VARCHAR[])")
        con.executemany("INSERT INTO tmdb_text VALUES (?, ?, ?, ?)", [
            ("scary", "dread terror horrors tonight", "", []),
            ("happy", "delight with a friend today", "", []),
            ("plain", "a quiet day in town", "", []),
            ("short", "dread", "", []),
        ])
        tagged = vibes.build(con)
        rows = dict(con.execute("SELECT title_id, tags FROM title_vibes").fetchall())
    assert tagged == 2
    assert "tense" in rows["scary"]
    assert rows["happy"] == ["feel-good"]
    assert rows["plain"] == [] and rows["short"] == []


def test_longer_texts_get_larger_z_scores_up_to_the_cap():
    rates = np.full((3, 8), 0.2)
    tokens = np.array([25, 100, 10_000])
    z = vibes.z_scored(rates, tokens, np.full(8, 0.1), np.full(8, 0.1), median_tokens=100.0)
    assert z[0, 0] == pytest.approx(0.5) and z[1, 0] == pytest.approx(1.0)
    assert z[2, 0] == pytest.approx(np.sqrt(vibes.Z_TOKEN_CAP / 100))


def test_tmdb_mood_keywords_override_the_lexicon(monkeypatch):
    monkeypatch.setattr(vibes, "load_lexicon", lambda: LEXICON)
    monkeypatch.setattr(vibes, "MIN_TOKENS", 3)
    with duckdb.connect() as con:
        con.execute("CREATE TABLE tmdb_text (title_id VARCHAR, overview VARCHAR, tagline VARCHAR, reviews VARCHAR[])")
        con.executemany("INSERT INTO tmdb_text VALUES (?, ?, ?, ?)", [
            ("scary", "dread terror horrors tonight", "", []),
            ("happy", "delight with a friend today", "", []),
            ("plain", "a quiet day in town", "", []),
        ])
        con.execute("CREATE TABLE tmdb_keywords (title_id VARCHAR, keyword_id INTEGER, keyword VARCHAR)")
        con.executemany("INSERT INTO tmdb_keywords VALUES (?, 1, ?)", [
            ("scary", "amused"), ("scary", "cheerful"), ("scary", "suspenseful"), ("plain", "heist"), ("untexted", "melancholy"),
        ])
        vibes.build(con)
        rows = dict(con.execute("SELECT title_id, tags FROM title_vibes").fetchall())
    assert rows["scary"] == ["feel-good", "tense"]  # Curated keywords win, most frequent first.
    assert rows["happy"] == ["feel-good"]  # No mood keyword: the lexicon decides.
    assert rows["plain"] == []  # "heist" is not a mood keyword.
    assert rows["untexted"] == ["melancholy"]  # Keywords tag a title even without text.


def test_keyword_tags_tie_order_is_deterministic():
    with duckdb.connect() as con:
        con.execute("CREATE TABLE tmdb_keywords (title_id VARCHAR, keyword_id INTEGER, keyword VARCHAR)")
        con.executemany("INSERT INTO tmdb_keywords VALUES (?, ?, ?)", [
            ("tt1", 1, "suspenseful"), ("tt1", 2, "amused"),
            ("tt2", 1, "amused"), ("tt2", 2, "suspenseful"),
        ])
        tags = vibes.keyword_tags(con)
    assert tags["tt1"] == ["feel-good", "tense"]
    assert tags["tt2"] == tags["tt1"]


def test_tone_vectors_are_unit_z_scores_and_zero_without_evidence():
    with duckdb.connect() as con:
        columns = ", ".join(f"{emotion} DOUBLE" for emotion in vibes.EMOTIONS)
        con.execute(f"CREATE TABLE title_vibes (title_id VARCHAR, tokens INTEGER, {columns}, tags VARCHAR[])")
        rows = [
            ("tt1", 50, 0.0, 0.0, 0.0, 0.3, 0.0, 0.0, 0.0, 0.0),
            ("tt2", 50, 0.0, 0.0, 0.0, 0.0, 0.3, 0.0, 0.0, 0.0),
            ("tt3", 50, 0.0, 0.0, 0.0, 0.2, 0.1, 0.0, 0.0, 0.0),
            ("tt4", 5, 0.0, 0.0, 0.0, 0.9, 0.0, 0.0, 0.0, 0.0),
        ]
        con.executemany(f"INSERT INTO title_vibes VALUES (?, ?, {', '.join('?' * len(vibes.EMOTIONS))}, [])", rows)
        tone = vibes.tone_vectors(con, np.array(["tt1", "tt2", "tt3", "tt4", "tt5"]))
    assert tone.shape == (5, len(vibes.TONE_EMOTIONS))
    assert np.linalg.norm(tone[:3], axis=1) == pytest.approx([1.0, 1.0, 1.0])
    assert tone[0] @ tone[1] < 0  # Fear only vs. joy only.
    assert not tone[3].any() and not tone[4].any()  # Too few tokens; no row.


def test_tone_vectors_are_zero_without_the_table():
    with duckdb.connect() as con:
        assert not vibes.tone_vectors(con, np.array(["tt1"])).any()
