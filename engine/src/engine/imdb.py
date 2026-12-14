"""Download the IMDb non-commercial datasets and load them into DuckDB."""

import shutil
import urllib.request
from pathlib import Path

import duckdb

BASE_URL = "https://datasets.imdbws.com"
FILES = (
    "title.basics.tsv.gz",
    "title.ratings.tsv.gz",
    "title.principals.tsv.gz",
    "title.crew.tsv.gz",
    "name.basics.tsv.gz",
)
TITLE_TYPES = {"movie": "movie", "tvSeries": "series", "tvMiniSeries": "series"}
# IMDb uses "actor" and "actress"; the graph needs only one acting role.
# Archive footage does not say anything about the title itself. "self" is
# kept only for UNSCRIPTED_GENRES, where it is the cast (hosts, contestants,
# subjects); in scripted titles it is mostly cameos.
PRINCIPAL_ROLES = {
    "actor": "actor",
    "actress": "actor",
    "director": "director",
    "writer": "writer",
    "producer": "producer",
    "composer": "composer",
    "cinematographer": "cinematographer",
    "editor": "editor",
    "production_designer": "production_designer",
    "self": "self",
}
UNSCRIPTED_GENRES = ("Reality-TV", "Talk-Show", "Game-Show", "Documentary")
# IMDb "job" values of a writer credit that mean the person created the series.
# Source credits such as "based on characters created by" are not creators.
CREATOR_JOBS = ("creator", "created by", "created for television by", "series created by", "series creator")
DOWNLOAD_TIMEOUT_SECONDS = 120


def download(raw_dir: Path, force: bool = False) -> list[Path]:
    raw_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name in FILES:
        path = raw_dir / name
        if force or not path.exists():
            print(f"downloading {name}")
            partial = path.with_suffix(".part")
            with urllib.request.urlopen(f"{BASE_URL}/{name}", timeout=DOWNLOAD_TIMEOUT_SECONDS) as response, partial.open("wb") as out:
                shutil.copyfileobj(response, out)
            partial.rename(path)
        paths.append(path)
    return paths


def _read_tsv(path: Path) -> str:
    # IMDb TSVs do not quote fields, and titles can contain raw quote characters.
    return f"read_csv('{path}', delim='\t', header=true, quote='', escape='', nullstr='\\N', all_varchar=true)"


def _mapping_values(mapping: dict[str, str]) -> str:
    return ", ".join(f"('{key}', '{value}')" for key, value in mapping.items())


def ingest(con: duckdb.DuckDBPyConnection, raw_dir: Path, min_votes: int, unscripted_min_votes: int) -> dict[str, int]:
    """Build the titles, credits, and people tables. Returns the row count of each table.

    Unscripted series (UNSCRIPTED_GENRES) use the lower `unscripted_min_votes`
    floor, because IMDb users vote much less on reality TV.
    """
    con.execute(f"""
        CREATE OR REPLACE TABLE titles AS
        WITH title_types(title_type, kind) AS (VALUES {_mapping_values(TITLE_TYPES)})
        SELECT
            basics.tconst AS title_id,
            title_types.kind,
            basics.primaryTitle AS name,
            TRY_CAST(basics.startYear AS INTEGER) AS start_year,
            TRY_CAST(basics.runtimeMinutes AS INTEGER) AS runtime_minutes,
            string_split(basics.genres, ',') AS genres,
            CAST(title_ratings.averageRating AS DOUBLE) AS avg_rating,
            CAST(title_ratings.numVotes AS INTEGER) AS num_votes
        FROM {_read_tsv(raw_dir / "title.basics.tsv.gz")} AS basics
        JOIN title_types ON title_types.title_type = basics.titleType
        JOIN {_read_tsv(raw_dir / "title.ratings.tsv.gz")} AS title_ratings USING (tconst)
        WHERE basics.isAdult = '0' AND (
            CAST(title_ratings.numVotes AS INTEGER) >= $min_votes
            OR (title_types.kind = 'series'
                AND list_has_any(string_split(basics.genres, ','), {list(UNSCRIPTED_GENRES)})
                AND CAST(title_ratings.numVotes AS INTEGER) >= $unscripted_min_votes)
        )
    """, {"min_votes": min_votes, "unscripted_min_votes": unscripted_min_votes})

    # title.principals holds only the top-billed people, so the full director
    # and writer lists from title.crew are merged in.
    con.execute(f"""
        CREATE OR REPLACE TABLE credits AS
        WITH principal_roles(category, role) AS (VALUES {_mapping_values(PRINCIPAL_ROLES)}),
        principal_credits AS (
            SELECT principals.tconst AS title_id, principals.nconst AS person_id,
                principal_roles.role, CAST(principals.ordering AS INTEGER) AS billing
            FROM {_read_tsv(raw_dir / "title.principals.tsv.gz")} AS principals
            JOIN principal_roles USING (category)
            WHERE principal_roles.role != 'self' OR principals.tconst IN (
                SELECT title_id FROM titles WHERE list_has_any(genres, {list(UNSCRIPTED_GENRES)})
            )
        ),
        crew AS (SELECT * FROM {_read_tsv(raw_dir / "title.crew.tsv.gz")}),
        crew_credits AS (
            SELECT tconst AS title_id, unnest(string_split(directors, ',')) AS person_id,
                'director' AS role, NULL::INTEGER AS billing
            FROM crew WHERE directors IS NOT NULL
            UNION ALL
            SELECT tconst, unnest(string_split(writers, ',')), 'writer', NULL
            FROM crew WHERE writers IS NOT NULL
        )
        SELECT all_credits.title_id, all_credits.person_id, all_credits.role, min(all_credits.billing) AS billing
        FROM (SELECT * FROM principal_credits UNION ALL SELECT * FROM crew_credits) AS all_credits
        SEMI JOIN titles USING (title_id)
        GROUP BY ALL
    """)

    con.execute(f"""
        CREATE OR REPLACE TABLE people AS
        SELECT names.nconst AS person_id, names.primaryName AS name
        FROM {_read_tsv(raw_dir / "name.basics.tsv.gz")} AS names
        WHERE names.nconst IN (SELECT DISTINCT person_id FROM credits)
    """)
    ingest_creators(con, raw_dir)

    return {table: con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in ("titles", "credits", "people", "creators")}


def ingest_creators(con: duckdb.DuckDBPyConnection, raw_dir: Path) -> int:
    """Build the `creators` table (title_id, person_id) for the series in `titles`.

    It is for the "because" line only: the graph has no creator feature.
    """
    con.execute(f"""
        CREATE OR REPLACE TABLE creators AS
        SELECT DISTINCT principals.tconst AS title_id, principals.nconst AS person_id
        FROM {_read_tsv(raw_dir / "title.principals.tsv.gz")} AS principals
        WHERE principals.category = 'writer' AND lower(principals.job) IN {CREATOR_JOBS}
            AND principals.tconst IN (SELECT title_id FROM titles WHERE kind = 'series')
    """)
    return con.execute("SELECT count(*) FROM creators").fetchone()[0]
