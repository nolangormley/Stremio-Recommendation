import json

import duckdb
import numpy as np
import pytest

from engine import formats

# The household's own examples (ROADMAP 13b), with the IMDb genres, TMDB
# keywords and runtimes from the database.
EXAMPLES = [
    ("Rick and Morty", ["Adventure", "Animation", "Comedy"], ["adult animation"], 23, formats.DROP_IN),
    ("It's Always Sunny in Philadelphia", ["Comedy"], ["sitcom"], 22, formats.DROP_IN),
    ("The Midnight Gospel", ["Adventure", "Animation", "Comedy"], [], 23, formats.DROP_IN),
    ("Breaking Bad", ["Crime", "Drama", "Thriller"], [], 48, formats.IN_ORDER),
    ("From", ["Drama", "Fantasy", "Horror"], [], 52, formats.IN_ORDER),
    ("American Horror Story", ["Drama", "Horror", "Sci-Fi"], ["anthology", "horror anthology"], 60, formats.ANTHOLOGY),
    ("MythBusters", ["Documentary", "Mystery", "Reality-TV"], [], 44, formats.DROP_IN),
    ("Law & Order: SVU", ["Crime", "Drama", "Mystery"], ["police procedural"], 60, formats.DROP_IN),
    ("Making a Murderer", ["Crime", "Documentary"], [], 60, formats.IN_ORDER),
    ("Survivor", ["Adventure", "Game-Show", "Reality-TV"], ["reality competition"], 60, formats.ANTHOLOGY),
    ("Hell's Kitchen", ["Game-Show", "Reality-TV"], ["cooking", "cooking competition"], 42, formats.ANTHOLOGY),
    ("Ramsay's Kitchen Nightmares", ["Reality-TV"], ["restaurant", "chef"], 43, formats.DROP_IN),
    ("Chernobyl", ["Drama", "History", "Thriller"], ["miniseries"], 60, formats.IN_ORDER),
]


@pytest.mark.parametrize(("name", "genres", "keywords", "runtime", "expected"), EXAMPLES, ids=[row[0] for row in EXAMPLES])
def test_classify_matches_the_household_examples(name, genres, keywords, runtime, expected):
    assert formats.classify(genres, keywords, runtime)[0] == expected


def test_score_rises_with_drop_in_evidence():
    sitcom = formats.classify(["Comedy"], ["sitcom"], 22)[1]
    thriller = formats.classify(["Drama", "Thriller"], [], 55)[1]
    assert 0 < thriller < 0.5 < sitcom < 1


def test_missing_runtime_adds_no_evidence():
    assert formats.evidence(["Comedy"], [], None) == formats.evidence(["Comedy"], [], 35)


def test_build_writes_one_row_per_series():
    with duckdb.connect() as con:
        con.execute("CREATE TABLE titles (title_id VARCHAR, kind VARCHAR, genres VARCHAR[], runtime_minutes INTEGER)")
        con.execute("""INSERT INTO titles VALUES
            ('tt1', 'series', ['Comedy'], 22), ('tt2', 'series', ['Drama', 'Thriller'], 50),
            ('tt3', 'movie', ['Comedy'], 90), ('tt4', 'series', NULL, NULL)""")
        con.execute("CREATE TABLE tmdb_keywords (title_id VARCHAR, keyword_id INTEGER, keyword VARCHAR)")
        con.execute("INSERT INTO tmdb_keywords VALUES ('tt1', 1, 'sitcom'), ('tt1', 2, 'family'), ('tt2', 3, 'miniseries')")

        counts = formats.build(con)
        rows = con.execute("SELECT title_id, format FROM series_format ORDER BY title_id").fetchall()

    assert rows == [("tt1", formats.DROP_IN), ("tt2", formats.IN_ORDER), ("tt4", formats.IN_ORDER)]
    assert counts == {formats.DROP_IN: 1, formats.IN_ORDER: 2}


def test_load_labels_keeps_drop_in_and_in_order(tmp_path):
    path = tmp_path / "format-labels.json"
    path.write_text(json.dumps({
        "tt1": {"format": "drop_in", "by": "alex"},
        "tt2": {"format": "in_order", "by": "sam"},
        "tt3": {"format": "unsure", "by": "alex"},
    }))
    assert formats.load_labels(path) == {"tt1": formats.DROP_IN, "tt2": formats.IN_ORDER}
    assert formats.load_labels(tmp_path / "missing.json") == {}
    assert formats.load_labels(None) == {}


def test_labels_replace_the_rule_but_keep_anthologies():
    rule = np.array([formats.DROP_IN, formats.IN_ORDER, formats.ANTHOLOGY, formats.ANTHOLOGY, ""], dtype=object)
    labels = {"tt1": formats.IN_ORDER, "tt2": formats.DROP_IN, "tt3": formats.IN_ORDER, "tt4": formats.DROP_IN}
    labelled = formats.apply_labels(rule, ["tt1", "tt2", "tt3", "tt4", "tt5"], labels)
    assert list(labelled) == [formats.IN_ORDER, formats.DROP_IN, formats.ANTHOLOGY, formats.DROP_IN, ""]
    assert rule[0] == formats.DROP_IN


def test_agreement_counts_anthologies_as_in_order():
    with duckdb.connect() as con:
        con.execute("CREATE TABLE titles (title_id VARCHAR, name VARCHAR)")
        con.execute("INSERT INTO titles VALUES ('tt1', 'Sitcom'), ('tt2', 'Anthology'), ('tt3', 'Damages')")
        con.execute("CREATE TABLE series_format (title_id VARCHAR, format VARCHAR, score DOUBLE)")
        con.execute(f"""INSERT INTO series_format VALUES
            ('tt1', '{formats.DROP_IN}', 0.9), ('tt2', '{formats.ANTHOLOGY}', 0.2), ('tt3', '{formats.DROP_IN}', 0.7)""")
        report = formats.agreement(con, {"tt1": formats.DROP_IN, "tt2": formats.IN_ORDER, "tt3": formats.IN_ORDER})
    assert report == {"labels": 3, "agree": 2, "misses": [("Damages", formats.IN_ORDER, formats.DROP_IN)]}
