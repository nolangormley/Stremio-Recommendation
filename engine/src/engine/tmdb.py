"""Fetch TMDB keywords and collections for the ingested titles.

The fetch can resume: each title is recorded once, including titles that
TMDB does not know, so a new run continues from where the last one stopped.
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import duckdb

BASE_URL = "https://api.themoviedb.org/3"
TMDB_TYPES = {"movie": "movie", "series": "tv"}
MAX_RETRIES = 5

Fetch = Callable[[str, dict[str, str]], dict]


@dataclass(frozen=True)
class TitleDetails:
    title_id: str
    tmdb_id: int | None
    collection_id: int | None = None
    collection_name: str | None = None
    keywords: list[tuple[int, str]] = field(default_factory=list)


def make_fetch(api_key: str) -> Fetch:
    """Return a GET function for the TMDB API. It accepts a v3 key or a v4 token."""
    is_v4_token = api_key.count(".") == 2

    def fetch(path: str, params: dict[str, str]) -> dict:
        query = dict(params) if is_v4_token else {**params, "api_key": api_key}
        request = urllib.request.Request(f"{BASE_URL}{path}?{urllib.parse.urlencode(query)}")
        if is_v4_token:
            request.add_header("Authorization", f"Bearer {api_key}")

        for _ in range(MAX_RETRIES - 1):
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                if error.code != 429:
                    raise
                time.sleep(float(error.headers.get("Retry-After", 1)))
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    return fetch


def fetch_details(fetch: Fetch, title_id: str, kind: str) -> TitleDetails:
    tmdb_type = TMDB_TYPES[kind]
    found = fetch(f"/find/{title_id}", {"external_source": "imdb_id"})
    matches = found.get(f"{tmdb_type}_results") or []
    if not matches:
        return TitleDetails(title_id=title_id, tmdb_id=None)

    tmdb_id = matches[0]["id"]
    details = fetch(f"/{tmdb_type}/{tmdb_id}", {"append_to_response": "keywords"})
    # Movies list keywords under "keywords"; series list them under "results".
    keyword_block = details.get("keywords") or {}
    keywords = keyword_block.get("keywords") or keyword_block.get("results") or []
    collection = details.get("belongs_to_collection") or {}
    return TitleDetails(
        title_id=title_id,
        tmdb_id=tmdb_id,
        collection_id=collection.get("id"),
        collection_name=collection.get("name"),
        keywords=[(keyword["id"], keyword["name"]) for keyword in keywords],
    )


def create_tables(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS tmdb_titles (
            title_id VARCHAR PRIMARY KEY, tmdb_id INTEGER, collection_id INTEGER, collection_name VARCHAR
        )
    """)
    con.execute("CREATE TABLE IF NOT EXISTS tmdb_keywords (title_id VARCHAR, keyword_id INTEGER, keyword VARCHAR)")


def pending_titles(con: duckdb.DuckDBPyConnection, limit: int | None) -> list[tuple[str, str]]:
    """Titles not fetched yet, most-voted first."""
    return con.execute(
        """
        SELECT titles.title_id, titles.kind FROM titles ANTI JOIN tmdb_titles USING (title_id)
        ORDER BY titles.num_votes DESC LIMIT $limit
        """,
        {"limit": limit},
    ).fetchall()


def _transaction(con: duckdb.DuckDBPyConnection, work: Callable[[], None]) -> None:
    con.execute("BEGIN TRANSACTION")
    try:
        work()
    except Exception:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


def save(con: duckdb.DuckDBPyConnection, batch: list[TitleDetails]) -> None:
    keyword_rows = [(item.title_id, keyword_id, name) for item in batch for keyword_id, name in item.keywords]

    def write() -> None:
        ids = [(item.title_id,) for item in batch]
        con.executemany("DELETE FROM tmdb_keywords WHERE title_id = ?", ids)
        con.executemany("DELETE FROM tmdb_titles WHERE title_id = ?", ids)
        con.executemany(
            "INSERT INTO tmdb_titles VALUES (?, ?, ?, ?)",
            [(item.title_id, item.tmdb_id, item.collection_id, item.collection_name) for item in batch],
        )
        if keyword_rows:
            con.executemany("INSERT INTO tmdb_keywords VALUES (?, ?, ?)", keyword_rows)

    _transaction(con, write)


def _fetch_all(fetch: Fetch, titles: list[tuple[str, str]], workers: int) -> Iterator[TitleDetails | Exception]:
    def safe_fetch(title: tuple[str, str]) -> TitleDetails | Exception:
        try:
            return fetch_details(fetch, *title)
        # OSError covers URLError, timeouts, and connection resets during the read.
        except (OSError, KeyError, ValueError) as error:
            return error

    with ThreadPoolExecutor(max_workers=workers) as pool:
        yield from pool.map(safe_fetch, titles)


def enrich(
    con: duckdb.DuckDBPyConnection,
    fetch: Fetch,
    limit: int | None = None,
    workers: int = 8,
    batch_size: int = 200,
    log: Callable[[str], None] = print,
) -> dict[str, int]:
    """Fetch and store TMDB details for titles that have none yet.

    A title that fails is not stored, so that the next run tries it again.
    """
    create_tables(con)
    titles = pending_titles(con, limit)
    log(f"{len(titles):,} titles to fetch")

    counts = {"saved": 0, "failed": 0}
    batch: list[TitleDetails] = []
    for result in _fetch_all(fetch, titles, workers):
        if isinstance(result, Exception):
            counts["failed"] += 1
            continue
        batch.append(result)
        if len(batch) >= batch_size:
            save(con, batch)
            counts["saved"] += len(batch)
            batch = []
            log(f"saved {counts['saved']:,} / {len(titles):,} ({counts['failed']:,} failed)")
    if batch:
        save(con, batch)
        counts["saved"] += len(batch)
    return counts


def fetch_recommendations(
    con: duckdb.DuckDBPyConnection,
    fetch: Fetch,
    title_ids: list[str] | None,
    workers: int = 8,
    log: Callable[[str], None] = lambda message: None,
) -> int:
    """Cache TMDB's own recommendations in tmdb_recommendations, as the addon fetches them.

    `title_ids` limits the fetch; None means every title with a TMDB id. Like
    the addon, this uses /recommendations and falls back to /similar when that
    is empty. Titles that are cached already are skipped. Returns the number
    of titles fetched.
    """
    con.execute("CREATE TABLE IF NOT EXISTS tmdb_recommendations (title_id VARCHAR, rank INTEGER, rec_title_id VARCHAR)")
    con.execute("CREATE TABLE IF NOT EXISTS tmdb_recommendations_done (title_id VARCHAR PRIMARY KEY)")
    con.execute("CREATE TEMP TABLE wanted (title_id VARCHAR)")
    if title_ids is not None:
        con.executemany("INSERT INTO wanted VALUES (?)", [(title_id,) for title_id in title_ids])
    else:
        con.execute("INSERT INTO wanted SELECT title_id FROM titles")
    todo = con.execute(
        """
        SELECT titles.title_id, titles.kind, tmdb_titles.tmdb_id
        FROM titles JOIN tmdb_titles USING (title_id) SEMI JOIN wanted USING (title_id)
        WHERE tmdb_titles.tmdb_id IS NOT NULL
        AND titles.title_id NOT IN (SELECT title_id FROM tmdb_recommendations_done)
        ORDER BY titles.num_votes DESC
        """
    ).fetchall()
    con.execute("DROP TABLE wanted")
    log(f"{len(todo):,} titles to fetch")
    imdb_of = {
        (kind, tmdb_id): title_id
        for title_id, kind, tmdb_id in con.execute(
            "SELECT title_id, kind, tmdb_id FROM titles JOIN tmdb_titles USING (title_id) WHERE tmdb_id IS NOT NULL"
        ).fetchall()
    }

    def related(row: tuple[str, str, int]) -> tuple[str, list[str]] | None:
        title_id, kind, tmdb_id = row
        path = f"/{TMDB_TYPES[kind]}/{tmdb_id}"
        try:
            results = fetch(f"{path}/recommendations", {}).get("results") or fetch(f"{path}/similar", {}).get("results") or []
        except (OSError, KeyError, ValueError):
            return None
        return title_id, [imdb_of[(kind, item["id"])] for item in results if (kind, item["id"]) in imdb_of]

    fetched = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for result in pool.map(related, todo):
            if result is None:
                continue
            title_id, recs = result

            def write(title_id: str = title_id, recs: list[str] = recs) -> None:
                con.execute("DELETE FROM tmdb_recommendations WHERE title_id = ?", [title_id])
                if recs:
                    con.executemany("INSERT INTO tmdb_recommendations VALUES (?, ?, ?)", [(title_id, rank, rec) for rank, rec in enumerate(recs)])
                con.execute("INSERT INTO tmdb_recommendations_done VALUES (?)", [title_id])

            _transaction(con, write)
            fetched += 1
            if fetched % 1000 == 0:
                log(f"fetched {fetched:,} / {len(todo):,}")
    return fetched



def fetch_text(
    con: duckdb.DuckDBPyConnection, fetch: Fetch, workers: int = 8, log: Callable[[str], None] = lambda message: None
) -> int:
    """Cache each title's overview, tagline, and user reviews in tmdb_text, for the vibe tags.

    One request per title (`append_to_response=reviews`). Titles that are
    cached already are skipped. Returns the number of titles fetched.
    """
    con.execute("""
        CREATE TABLE IF NOT EXISTS tmdb_text (
            title_id VARCHAR PRIMARY KEY, overview VARCHAR, tagline VARCHAR, reviews VARCHAR[]
        )
    """)
    todo = con.execute("""
        SELECT titles.title_id, titles.kind, tmdb_titles.tmdb_id
        FROM titles JOIN tmdb_titles USING (title_id)
        WHERE tmdb_titles.tmdb_id IS NOT NULL AND titles.title_id NOT IN (SELECT title_id FROM tmdb_text)
        ORDER BY titles.num_votes DESC
    """).fetchall()
    log(f"{len(todo):,} titles to fetch")

    def text(row: tuple[str, str, int]) -> tuple[str, str, str, list[str]] | None:
        title_id, kind, tmdb_id = row
        try:
            details = fetch(f"/{TMDB_TYPES[kind]}/{tmdb_id}", {"append_to_response": "reviews"})
        except (OSError, KeyError, ValueError):
            return None
        reviews = [review.get("content") or "" for review in (details.get("reviews") or {}).get("results") or []]
        return title_id, details.get("overview") or "", details.get("tagline") or "", [review for review in reviews if review]

    fetched = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for result in pool.map(text, todo):
            if result is None:
                continue
            con.execute("INSERT INTO tmdb_text VALUES (?, ?, ?, ?)", list(result))
            fetched += 1
            if fetched % 1000 == 0:
                log(f"fetched {fetched:,} / {len(todo):,}")
    return fetched


def fetch_networks(
    con: duckdb.DuckDBPyConnection, fetch: Fetch, workers: int = 8, log: Callable[[str], None] = lambda message: None
) -> int:
    """Cache the TV networks of each series in tmdb_networks ("TLC", "HBO").

    One request per series. Series that are cached already are skipped,
    including series without a network. Returns the number of series fetched.
    """
    con.execute("CREATE TABLE IF NOT EXISTS tmdb_networks (title_id VARCHAR, network_id INTEGER, network VARCHAR)")
    con.execute("CREATE TABLE IF NOT EXISTS tmdb_networks_done (title_id VARCHAR PRIMARY KEY)")
    todo = con.execute("""
        SELECT titles.title_id, tmdb_titles.tmdb_id
        FROM titles JOIN tmdb_titles USING (title_id)
        WHERE titles.kind = 'series' AND tmdb_titles.tmdb_id IS NOT NULL
        AND titles.title_id NOT IN (SELECT title_id FROM tmdb_networks_done)
        ORDER BY titles.num_votes DESC
    """).fetchall()
    log(f"{len(todo):,} series to fetch")

    def networks(row: tuple[str, int]) -> tuple[str, list[tuple[int, str]]] | None:
        title_id, tmdb_id = row
        try:
            details = fetch(f"/tv/{tmdb_id}", {})
        except (OSError, KeyError, ValueError):
            return None
        return title_id, [(network["id"], network["name"]) for network in details.get("networks") or []]

    fetched = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for result in pool.map(networks, todo):
            if result is None:
                continue
            title_id, found = result

            def write(title_id: str = title_id, found: list[tuple[int, str]] = found) -> None:
                con.execute("DELETE FROM tmdb_networks WHERE title_id = ?", [title_id])
                if found:
                    con.executemany("INSERT INTO tmdb_networks VALUES (?, ?, ?)", [(title_id, *network) for network in found])
                con.execute("INSERT INTO tmdb_networks_done VALUES (?)", [title_id])

            _transaction(con, write)
            fetched += 1
            if fetched % 1000 == 0:
                log(f"fetched {fetched:,} / {len(todo):,}")
    return fetched
