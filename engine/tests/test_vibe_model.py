import duckdb
import numpy as np
from scipy import sparse

from engine import vibe_model, vibes


def mood_database(con: duckdb.DuckDBPyConnection) -> None:
    """60 comedies tagged "cheerful", 60 horror films tagged "suspenseful", and untagged titles."""
    con.execute("CREATE TABLE titles (title_id VARCHAR, kind VARCHAR, genres VARCHAR[])")
    con.execute("CREATE TABLE tmdb_keywords (title_id VARCHAR, keyword_id INTEGER, keyword VARCHAR)")
    titles, keywords = [], []
    for index in range(60):
        titles += [(f"c{index}", "movie", ["Comedy"]), (f"h{index}", "movie", ["Horror"])]
        keywords += [(f"c{index}", "cheerful"), (f"c{index}", "wedding"), (f"c{index}", "hilarious")]
        keywords += [(f"h{index}", "suspenseful"), (f"h{index}", "haunted house")]
    titles += [("comedy", "series", ["Comedy"]), ("horror", "movie", ["Horror"]), ("drama", "movie", ["Drama"])]
    titles += [("amused", "movie", ["Horror"]), ("wedding", "movie", ["Drama"])]
    keywords += [("amused", "amused"), ("amused", "haunted house"), ("wedding", "wedding")]
    # "wedding" is mostly on unlabelled titles, so it stays a feature; "hilarious" is only on labelled ones.
    for index in range(150):
        titles.append((f"w{index}", "movie", ["Romance"]))
        keywords.append((f"w{index}", "wedding"))
    con.executemany("INSERT INTO titles VALUES (?, ?, ?)", titles)
    con.executemany("INSERT INTO tmdb_keywords VALUES (?, 1, ?)", keywords)


def test_fit_separates_the_classes_and_auc_counts_ties_half():
    matrix = sparse.csr_matrix(np.array([[1.0, 0.0], [1.0, 0.0], [0.0, 1.0], [0.0, 1.0]]))
    labels = np.array([1.0, 1.0, 0.0, 0.0])
    weights = vibe_model.fit(matrix, labels, l2=0.01)
    assert weights[0] > 0 > weights[1]
    ratio = vibe_model.log_odds_ratio(matrix, weights, base_rate=0.5)
    assert ratio[0] > 0 > ratio[2]
    assert vibe_model.auc(np.array([0.9, 0.8, 0.2, 0.1]), np.array([True, True, False, False])) == 1.0
    assert vibe_model.auc(np.array([0.5, 0.5, 0.5, 0.5]), np.array([True, True, False, False])) == 0.5


def test_features_leave_out_mood_and_tone_keywords():
    with duckdb.connect() as con:
        mood_database(con)
        labelled = {f"{prefix}{index}" for prefix in "ch" for index in range(60)} | {"amused"}
        features = vibe_model.load_features(con, labelled, {"cheerful", "suspenseful", "amused"})
    assert features.names == ["genre:Comedy", "genre:Drama", "genre:Horror", "genre:Romance", "series", "keyword:wedding"]
    row = features.matrix[features.title_ids.index("comedy")].toarray()[0]
    assert row.tolist() == [1, 0, 0, 0, 1, 0]


def test_scores_follow_the_genres_of_the_human_tags():
    with duckdb.connect() as con:
        mood_database(con)
        human = vibes.keyword_tags(con)
        features = vibe_model.load_features(con, set(human), {"cheerful", "suspenseful", "amused"})
    labels = {title_id: set(tags) for title_id, tags in human.items()}
    odds = vibe_model.score(features, labels, ["tense", "feel-good"]).by_title()
    assert odds["comedy"]["feel-good"] > 2 > 0.5 > odds["comedy"]["tense"]
    assert odds["horror"]["tense"] > 2 > 0.5 > odds["horror"]["feel-good"]
    assert odds["comedy"]["feel-good"] > odds["drama"]["feel-good"] > odds["horror"]["feel-good"]  # No evidence.
    report = vibe_model.cross_validate(features, labels, ["tense", "feel-good"], threshold=2.0)
    assert report["tense"]["auc"] > 0.95 and report["feel-good"]["titles"] == 61


def test_choose_tags_keeps_human_tags_unless_the_model_contradicts_them():
    odds = {"tense": 3.0, "melancholy": 1.0, "dark": 2.5, "feel-good": 0.2, "twisty": 0.9}
    usual = {tag: 2.0 for tag in odds}
    assert vibes.choose_tags([], odds, usual) == ["tense", "dark"]
    assert vibes.choose_tags(["melancholy"], odds, usual) == ["melancholy", "tense"]  # A human tag comes first.
    assert vibes.choose_tags(["feel-good"], odds, usual) == ["tense", "dark"]  # Under HUMAN_MIN_ODDS.
    assert vibes.choose_tags(["twisty", "melancholy", "tense"], odds, usual) == ["twisty", "melancholy"]
    assert vibes.choose_tags([], {tag: 1.0 for tag in odds}, usual) == []
    # A tag with a higher threshold needs more, and the order is by odds over the threshold.
    assert vibes.choose_tags([], odds, usual | {"tense": 4.0}) == ["dark"]
    assert vibes.choose_tags([], odds, usual | {"tense": 2.9}) == ["dark", "tense"]


def test_choose_tags_drops_the_doubted_side_of_a_clash():
    usual = {tag: 2.0 for tag in vibes.TAGS}
    odds = {"tense": 1.5, "melancholy": 1.2, "dark": 0.8, "feel-good": 0.7, "twisty": 2.3}
    # The model supports "tense" and doubts "feel-good"; the model's next tag takes the place.
    assert vibes.choose_tags(["tense", "feel-good"], odds, usual) == ["tense", "twisty"]
    # The other way: "dark" goes.
    assert vibes.choose_tags(["dark", "feel-good"], odds | {"feel-good": 2.5}, usual) == ["feel-good", "twisty"]
    # Both supported, or both doubted: both stay.
    assert vibes.choose_tags(["tense", "feel-good"], odds | {"feel-good": 1.1}, usual) == ["tense", "feel-good"]
    assert vibes.choose_tags(["dark", "feel-good"], odds, usual) == ["dark", "feel-good"]
    # "melancholy" with "feel-good" is not a clash.
    assert vibes.choose_tags(["melancholy", "feel-good"], odds, usual) == ["melancholy", "feel-good"]


def test_all_or_none_tag_keeps_its_human_tag_and_gets_no_model_tag():
    with duckdb.connect() as con:
        mood_database(con)
        features = vibe_model.load_features(con, {"c0", "c1"}, {"cheerful", "suspenseful", "amused"})
    labels = {"c0": {"feel-good"}, "c1": {"feel-good"}}
    scores = vibe_model.score(features, labels, ["feel-good", "tense"])
    assert (scores.odds[:, 0] == 1.0).all()
    assert (scores.odds[:, 1] == 1.0).all()
    odds = scores.by_title()["comedy"]
    thresholds = {"feel-good": 2.0, "tense": 2.0}
    assert vibes.choose_tags(["feel-good"], odds, thresholds) == ["feel-good"]
    assert vibes.choose_tags([], odds, thresholds) == []


def test_thresholds_keep_a_common_tag_to_its_share_of_the_titles(monkeypatch):
    monkeypatch.setattr(vibes, "MAX_TAG_SHARE", 0.25)
    odds = np.array([[1.0, 9.0], [1.0, 8.0], [1.0, 7.0], [3.0, 6.0], [1.0, 5.0], [1.0, 4.0], [1.0, 3.0], [1.0, 1.0]])
    thresholds = vibes.tag_thresholds(vibe_model.Scores([f"t{index}" for index in range(8)], ["rare", "common"], odds))
    assert thresholds["rare"] == vibes.MODEL_MIN_ODDS  # One title in 8 is above it.
    assert 7.0 < thresholds["common"] <= 8.0  # The top quarter only.


def test_build_tags_with_the_model_when_there_are_enough_human_tags(monkeypatch):
    monkeypatch.setattr(vibes, "MIN_LABELLED", 100)
    monkeypatch.setattr(vibes, "MAX_TAG_SHARE", 0.5)  # A fifth of these titles are comedies.
    with duckdb.connect() as con:
        mood_database(con)
        con.execute("CREATE TABLE tmdb_text (title_id VARCHAR, overview VARCHAR, tagline VARCHAR, reviews VARCHAR[])")
        con.execute("INSERT INTO tmdb_text VALUES ('comedy', 'A joyful and happy celebration of love and friendship in a small town.', '', [])")
        vibes.build(con)
        rows = dict(con.execute("SELECT title_id, tags FROM title_vibes").fetchall())
        tokens = dict(con.execute("SELECT title_id, tokens FROM title_vibes").fetchall())
        assert set(vibes.model_report(con)) == {"tense", "feel-good"}  # No title has another human tag.
    assert rows["comedy"] == ["feel-good"] and tokens["comedy"] > 0
    assert rows["horror"] == ["tense"] and tokens["horror"] == 0  # No text is needed.
    assert rows["c0"] == ["feel-good"] and rows["h0"] == ["tense"]
    assert rows["amused"] == ["tense"]  # The human "amused" on a horror film is dropped.
