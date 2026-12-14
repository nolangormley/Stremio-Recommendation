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


def test_write_catalog_uses_a_unique_temporary_file(tmp_path, monkeypatch):
    db_path = tmp_path / "engine.duckdb"
    with duckdb.connect(db_path) as con:
        con.execute("CREATE TABLE titles (title_id VARCHAR, kind VARCHAR, name VARCHAR, avg_rating DOUBLE, genres VARCHAR[], start_year INTEGER, num_votes INTEGER)")
        con.executemany("INSERT INTO titles VALUES (?, 'movie', ?, 8.0, ['Drama'], 2000, 5000)", [("m1", "One"), ("m2", "Two"), ("m3", "Three"), ("m4", "Four")])
        con.execute("CREATE TABLE credits (title_id VARCHAR, person_id VARCHAR, role VARCHAR, billing INTEGER)")
        con.executemany("INSERT INTO credits VALUES (?, ?, 'director', NULL)", [("m1", "director_a"), ("m2", "director_a"), ("m3", "director_b"), ("m4", "director_b")])
        con.execute("CREATE TABLE people (person_id VARCHAR, name VARCHAR)")
        con.executemany("INSERT INTO people VALUES (?, ?)", [("director_a", "A"), ("director_b", "B")])
        graph.build(con)
    ratings = tmp_path / "ratings.json"
    ratings.write_text(json.dumps({"profiles": {"alex": {"m1": {"rating": 9}, "m3": {"rating": 4}}}}))
    output = tmp_path / "picks.json"
    monkeypatch.setattr(cli, "DB_PATH", db_path)
    cli.write_catalog(ratings, output, None, 5, None, None)
    assert output.exists()
    assert not list(tmp_path.glob("*.part"))
    assert "profiles" in json.loads(output.read_text())
