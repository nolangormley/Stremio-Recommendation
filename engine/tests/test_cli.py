import json
from pathlib import Path

import duckdb
import pytest

from engine import cli, graph


def test_positive_int_accepts_positive_values_only():
    assert cli.positive_int("3") == 3
    for value in ("0", "-2", "x"):
        with pytest.raises(Exception):
            cli.positive_int(value)


def build_db(db_path):
    with duckdb.connect(db_path) as con:
        con.execute("CREATE TABLE titles (title_id VARCHAR, kind VARCHAR, name VARCHAR, avg_rating DOUBLE, genres VARCHAR[], start_year INTEGER, num_votes INTEGER)")
        con.executemany("INSERT INTO titles VALUES (?, 'movie', ?, 8.0, ['Drama'], 2000, 5000)", [("m1", "One"), ("m2", "Two"), ("m3", "Three"), ("m4", "Four"), ("m5", "Five")])
        con.execute("CREATE TABLE credits (title_id VARCHAR, person_id VARCHAR, role VARCHAR, billing INTEGER)")
        con.executemany("INSERT INTO credits VALUES (?, ?, 'director', NULL)", [("m1", "director_a"), ("m2", "director_a"), ("m3", "director_b"), ("m4", "director_b"), ("m5", "director_a")])
        con.execute("CREATE TABLE people (person_id VARCHAR, name VARCHAR)")
        con.executemany("INSERT INTO people VALUES (?, ?)", [("director_a", "A"), ("director_b", "B")])
        con.execute("CREATE TABLE tmdb_recommendations (title_id VARCHAR, rec_title_id VARCHAR, rank INTEGER)")
        graph.build(con)


def test_write_catalog_uses_a_unique_temporary_file(tmp_path, monkeypatch):
    db_path = tmp_path / "engine.duckdb"
    build_db(db_path)
    ratings = tmp_path / "ratings.json"
    ratings.write_text(json.dumps({"profiles": {"alex": {"m1": {"rating": 9}, "m3": {"rating": 4}}}}))
    output = tmp_path / "picks.json"
    monkeypatch.setattr(cli, "DB_PATH", db_path)
    cli.write_catalog(ratings, output, None, 5, None, None)
    assert output.exists()
    assert not list(tmp_path.glob("*.part"))
    assert "profiles" in json.loads(output.read_text())


def test_test_set_evaluation_reports_fixed_set_and_reclassified_stale_answers(tmp_path, monkeypatch, capsys):
    db_path = tmp_path / "engine.duckdb"
    build_db(db_path)
    ratings = tmp_path / "ratings.json"
    ratings.write_text(json.dumps({"profiles": {"alex": {
        "m1": {"verdict": "want", "holdout": True},
        "m2": {"verdict": "disliked", "holdout": True},
        "m3": {"verdict": "maybe", "holdout": True},
        "m4": {"verdict": "want", "holdout": True},  # Stale: not in test-sets.json.
        "m5": {"rating": 9},
    }}}))
    test_sets = tmp_path / "test-sets.json"
    test_sets.write_text(json.dumps({"alex": [{"id": title_id} for title_id in ("m1", "m2", "m3")]}))
    monkeypatch.setattr(cli, "DB_PATH", db_path)
    monkeypatch.delenv("TMDB_API_KEY", raising=False)

    cli.run_evaluation(ratings, "alex", None, False, True, False, None, False, test_sets)
    output = capsys.readouterr().out
    assert "test set: 1 positive, 1 negative answers from the fixed 3-title set" in output
    assert "reclassified 1 stale holdout answer(s)" in output
    assert "P@5" in output and "NDCG@10" in output
    assert output.count("not counted in these metrics") == 1
