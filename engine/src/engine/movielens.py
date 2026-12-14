"""MovieLens co-ratings: "people who rated X high also rated Y high".

The similarity is the adjusted cosine between items: each rating is
centered on the mean of its user, so a generous rater and a strict rater
count the same. Shrinkage lowers the similarity of pairs that few users
rated together.
"""

import shutil
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

import duckdb
import numpy as np
from scipy import sparse

URL = "https://files.grouplens.org/datasets/movielens/ml-32m.zip"
ARCHIVE = "ml-32m.zip"
MEMBERS = ("ml-32m/ratings.csv", "ml-32m/links.csv")
DOWNLOAD_TIMEOUT_SECONDS = 120


def download(raw_dir: Path, force: bool = False) -> Path:
    raw_dir.mkdir(parents=True, exist_ok=True)
    archive = raw_dir / ARCHIVE
    if force or not archive.exists():
        print(f"downloading {ARCHIVE}")
        partial = archive.with_suffix(".part")
        with urllib.request.urlopen(URL, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response, partial.open("wb") as out:
            shutil.copyfileobj(response, out)
        partial.rename(archive)
    with zipfile.ZipFile(archive) as zipped:
        for member in MEMBERS:
            if force or not (raw_dir / member).exists():
                zipped.extract(member, raw_dir)
    return raw_dir / "ml-32m"


def ingest(
    con: duckdb.DuckDBPyConnection, movielens_dir: Path, min_ratings: int = 20, max_per_user: int = 500
) -> int:
    """Write ml_ratings (user_id, title_id, rating) for the ingested titles. Returns the row count.

    A user keeps only their `max_per_user` most recent ratings. A few users
    rated thousands of titles, and without the cap they would dominate both
    the run time and the similarities.
    """
    con.execute(f"""
        CREATE OR REPLACE TABLE ml_ratings AS
        WITH links AS (
            SELECT movieId, printf('tt%07d', imdbId) AS title_id
            FROM read_csv('{movielens_dir / "links.csv"}', types = {{'imdbId': 'BIGINT'}})
        ),
        matched AS (
            SELECT ratings.userId AS user_id, links.title_id, ratings.rating::FLOAT AS rating,
                row_number() OVER (PARTITION BY ratings.userId ORDER BY ratings.timestamp DESC, ratings.movieId) AS recency
            FROM read_csv('{movielens_dir / "ratings.csv"}') AS ratings
            JOIN links USING (movieId)
            SEMI JOIN titles USING (title_id)
        ),
        capped AS (SELECT user_id, title_id, rating FROM matched WHERE recency <= $max_per_user),
        rated_enough AS (SELECT title_id FROM capped GROUP BY title_id HAVING count(*) >= $min_ratings)
        SELECT capped.* FROM capped SEMI JOIN rated_enough USING (title_id)
    """, {"max_per_user": max_per_user, "min_ratings": min_ratings})
    return con.execute("SELECT count(*) FROM ml_ratings").fetchone()[0]


def _centered_matrix(con: duckdb.DuckDBPyConnection) -> tuple[sparse.csr_matrix, np.ndarray]:
    data = con.execute("""
        SELECT user_id, title_id, rating - avg(rating) OVER (PARTITION BY user_id) AS centered
        FROM ml_ratings
    """).fetchnumpy()
    _, users = np.unique(data["user_id"], return_inverse=True)
    item_ids, items = np.unique(data["title_id"], return_inverse=True)
    matrix = sparse.csr_matrix(
        (data["centered"].astype(np.float32), (users, items)), shape=(users.max() + 1, len(item_ids))
    )
    return matrix, item_ids


def similarity(
    con: duckdb.DuckDBPyConnection,
    neighbors: int = 50,
    shrinkage: float = 100.0,
    min_co_raters: int = 5,
    block_size: int = 1000,
    log: Callable[[str], None] = print,
) -> int:
    """Write the top neighbors of each title to corating_edges. Returns the edge count."""
    ratings, item_ids = _centered_matrix(con)
    rated = ratings.copy()
    rated.data = np.ones_like(rated.data)
    norms = np.sqrt(np.asarray(ratings.multiply(ratings).sum(axis=0)).ravel())
    norms[norms == 0] = 1
    ratings_by_item = ratings.T.tocsr()
    rated_by_item = rated.T.tocsr()

    sources, targets, similarities, counts = [], [], [], []
    item_count = len(item_ids)
    for start in range(0, item_count, block_size):
        stop = min(start + block_size, item_count)
        dots = (ratings_by_item[start:stop] @ ratings).toarray()
        co_raters = (rated_by_item[start:stop] @ rated).toarray()

        scores = dots / np.outer(norms[start:stop], norms) * (co_raters / (co_raters + shrinkage))
        scores[co_raters < min_co_raters] = 0
        scores[np.arange(stop - start), np.arange(start, stop)] = 0

        keep = min(neighbors, item_count - 1)
        top = np.argpartition(-scores, keep - 1, axis=1)[:, :keep] if keep else np.empty((stop - start, 0), int)
        top_scores = np.take_along_axis(scores, top, axis=1)
        # Stable tie order: higher score first, then lower target item index.
        order = np.lexsort((top, -top_scores), axis=1)
        top = np.take_along_axis(top, order, axis=1)
        top_scores = np.take_along_axis(top_scores, order, axis=1)
        positive = top_scores > 0
        sources.append(np.repeat(np.arange(start, stop), keep).reshape(-1, keep)[positive])
        targets.append(top[positive])
        similarities.append(top_scores[positive])
        counts.append(np.take_along_axis(co_raters, top, axis=1)[positive].astype(np.int32))
        log(f"similarity: {stop:,} / {item_count:,} titles")

    con.register("new_corating_edges", {
        "title_id": item_ids[np.concatenate(sources)],
        "neighbor_id": item_ids[np.concatenate(targets)],
        "similarity": np.concatenate(similarities).astype(np.float64),
        "co_raters": np.concatenate(counts),
    })
    con.execute("CREATE OR REPLACE TABLE corating_edges AS SELECT * FROM new_corating_edges")
    con.unregister("new_corating_edges")
    return con.execute("SELECT count(*) FROM corating_edges").fetchone()[0]
