import gzip
from pathlib import Path

import duckdb
import pytest

from engine import imdb

NULL = "\\N"


def write_tsv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    lines = ["\t".join(header)] + ["\t".join(row) for row in rows]
    with gzip.open(path, "wt") as out:
        out.write("\n".join(lines) + "\n")


@pytest.fixture
def raw_dir(tmp_path: Path) -> Path:
    write_tsv(
        tmp_path / "title.basics.tsv.gz",
        ["tconst", "titleType", "primaryTitle", "originalTitle", "isAdult", "startYear", "endYear", "runtimeMinutes", "genres"],
        [
            ["tt01", "movie", 'The "Quoted" Film', 'The "Quoted" Film', "0", "1999", NULL, "120", "Drama,Thriller"],
            ["tt02", "tvSeries", "A Show", "A Show", "0", "2010", "2014", NULL, NULL],
            ["tt03", "tvMiniSeries", "A Miniseries", "A Miniseries", "0", "2020", "2020", "55", "Crime"],
            ["tt04", "movie", "Obscure Film", "Obscure Film", "0", "2001", NULL, "90", "Comedy"],
            ["tt05", "tvEpisode", "An Episode", "An Episode", "0", "2011", NULL, "45", "Drama"],
            ["tt06", "movie", "Adult Film", "Adult Film", "1", "2005", NULL, "80", "Adult"],
            ["tt07", "tvSeries", "A Reality Show", "A Reality Show", "0", "2019", NULL, "45", "Reality-TV"],
            ["tt08", "tvSeries", "Small Reality Show", "Small Reality Show", "0", "2012", NULL, "42", "Documentary,Reality-TV"],
            ["tt09", "movie", "Small Documentary", "Small Documentary", "0", "2015", NULL, "90", "Documentary"],
        ],
    )
    write_tsv(
        tmp_path / "title.ratings.tsv.gz",
        ["tconst", "averageRating", "numVotes"],
        [["tt01", "8.1", "50000"], ["tt02", "7.0", "2000"], ["tt03", "7.9", "1000"], ["tt04", "6.0", "999"],
         ["tt05", "9.0", "90000"], ["tt06", "5.0", "90000"], ["tt07", "6.5", "4000"], ["tt08", "4.5", "300"], ["tt09", "7.0", "300"]],
    )
    write_tsv(
        tmp_path / "title.principals.tsv.gz",
        ["tconst", "ordering", "nconst", "category", "job", "characters"],
        [
            ["tt01", "1", "nm01", "actress", NULL, '["Lead"]'],
            ["tt01", "2", "nm02", "actor", NULL, '["Sidekick"]'],
            ["tt01", "3", "nm03", "director", NULL, NULL],
            ["tt01", "4", "nm04", "self", NULL, NULL],
            ["tt01", "5", "nm05", "cinematographer", "director of photography", NULL],
            ["tt02", "1", "nm01", "actress", NULL, NULL],
            ["tt02", "2", "nm07", "writer", "created by", NULL],
            ["tt02", "3", "nm08", "writer", "based on characters created by", NULL],
            ["tt04", "1", "nm06", "actor", NULL, NULL],
            ["tt07", "1", "nm09", "self", NULL, NULL],
        ],
    )
    write_tsv(
        tmp_path / "title.crew.tsv.gz",
        ["tconst", "directors", "writers"],
        [["tt01", "nm03", "nm07,nm08"], ["tt03", "nm09", NULL], ["tt04", "nm06", NULL]],
    )
    write_tsv(
        tmp_path / "name.basics.tsv.gz",
        ["nconst", "primaryName", "birthYear", "deathYear", "primaryProfession", "knownForTitles"],
        [[f"nm0{ii}", f"Person {ii}", NULL, NULL, NULL, NULL] for ii in range(1, 10)],
    )
    return tmp_path


@pytest.fixture
def con():
    with duckdb.connect() as connection:
        yield connection


def test_titles_keep_movies_and_series_above_the_vote_floors(con, raw_dir):
    imdb.ingest(con, raw_dir, min_votes=1000, unscripted_min_votes=200)
    rows = con.execute("SELECT title_id, kind, name, start_year, runtime_minutes, genres FROM titles ORDER BY title_id").fetchall()

    assert rows == [
        ("tt01", "movie", 'The "Quoted" Film', 1999, 120, ["Drama", "Thriller"]),
        ("tt02", "series", "A Show", 2010, None, None),
        ("tt03", "series", "A Miniseries", 2020, 55, ["Crime"]),
        ("tt07", "series", "A Reality Show", 2019, 45, ["Reality-TV"]),
        ("tt08", "series", "Small Reality Show", 2012, 42, ["Documentary", "Reality-TV"]),
    ]


def test_credits_merge_principals_and_crew(con, raw_dir):
    imdb.ingest(con, raw_dir, min_votes=1000, unscripted_min_votes=200)
    rows = con.execute("SELECT title_id, person_id, role, billing FROM credits ORDER BY ALL").fetchall()

    assert rows == [
        ("tt01", "nm01", "actor", 1),
        ("tt01", "nm02", "actor", 2),
        ("tt01", "nm03", "director", 3),
        ("tt01", "nm05", "cinematographer", 5),
        ("tt01", "nm07", "writer", None),
        ("tt01", "nm08", "writer", None),
        ("tt02", "nm01", "actor", 1),
        ("tt02", "nm07", "writer", 2),
        ("tt02", "nm08", "writer", 3),
        ("tt03", "nm09", "director", None),
        # "self" is kept for unscripted titles (the cast of a reality show), and dropped for tt01 (a drama).
        ("tt07", "nm09", "self", 1),
    ]


def test_people_cover_only_credited_people(con, raw_dir):
    counts = imdb.ingest(con, raw_dir, min_votes=1000, unscripted_min_votes=200)
    people = [row[0] for row in con.execute("SELECT person_id FROM people ORDER BY person_id").fetchall()]

    assert people == ["nm01", "nm02", "nm03", "nm05", "nm07", "nm08", "nm09"]
    assert counts == {"titles": 5, "credits": 11, "people": 7, "creators": 1}


def test_unscripted_floor_applies_only_to_series(con, raw_dir):
    imdb.ingest(con, raw_dir, min_votes=1000, unscripted_min_votes=200)
    title_ids = {row[0] for row in con.execute("SELECT title_id FROM titles").fetchall()}

    # tt08 (a reality series, 300 votes) passes the lower floor; tt09 (a documentary film, 300 votes) does not.
    assert "tt08" in title_ids
    assert "tt09" not in title_ids


def test_vote_floor_is_configurable(con, raw_dir):
    counts = imdb.ingest(con, raw_dir, min_votes=0, unscripted_min_votes=0)
    assert counts["titles"] == 7


def test_download_skips_existing_files(tmp_path, monkeypatch):
    for name in imdb.FILES:
        (tmp_path / name).write_bytes(b"cached")
    monkeypatch.setattr(imdb.urllib.request, "urlopen", lambda url: pytest.fail(f"fetched {url}"))

    assert imdb.download(tmp_path) == [tmp_path / name for name in imdb.FILES]


def test_creators_keep_only_series_creator_credits(con, raw_dir):
    imdb.ingest(con, raw_dir, min_votes=1000, unscripted_min_votes=200)
    # nm08 on tt02 is a source credit ("based on characters created by"), not a creator.
    assert con.execute("SELECT title_id, person_id FROM creators").fetchall() == [("tt02", "nm07")]
    assert imdb.ingest_creators(con, raw_dir) == 1
