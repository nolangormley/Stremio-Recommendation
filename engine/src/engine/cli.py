import argparse
import os
from pathlib import Path

import duckdb

from engine import graph, imdb, movielens, tmdb

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
RAW_DIR = DATA_DIR / "raw"
DB_PATH = DATA_DIR / "engine.duckdb"
TITLE_LABEL = "name || ' (' || coalesce(start_year::VARCHAR, '?') || ')'"


def resolve_title(con: duckdb.DuckDBPyConnection, query: str) -> tuple[str, str]:
    """Find a title by IMDb id, or else by name (the most-voted match wins)."""
    row = con.execute(
        f"""
        SELECT title_id, {TITLE_LABEL} FROM titles
        WHERE title_id = $query OR name ILIKE $query
        ORDER BY title_id = $query DESC, num_votes DESC LIMIT 1
        """,
        {"query": query},
    ).fetchone()
    if row is None:
        raise SystemExit(f"no title matches {query!r}")
    return row


def print_similar(query: str, count: int) -> None:
    with duckdb.connect(DB_PATH, read_only=True) as con:
        title_id, label = resolve_title(con, query)
        title_graph = graph.load(con)
        neighbors = graph.similar(title_graph, title_id, count)
        names = dict(con.execute(
            f"SELECT title_id, {TITLE_LABEL} FROM titles WHERE list_contains($ids, title_id)",
            {"ids": [neighbor.title_id for neighbor in neighbors]},
        ).fetchall())

    print(f"similar to {label} [{title_id}]")
    for neighbor in neighbors:
        reasons = neighbor.shared + ([f"{neighbor.co_raters:,} co-raters"] if neighbor.co_raters else [])
        print(f"  {neighbor.score:.3f}  {names[neighbor.title_id]}  ·  {', '.join(reasons)}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="engine")
    commands = parser.add_subparsers(dest="command", required=True)

    download = commands.add_parser("download", help="download the IMDb datasets")
    download.add_argument("--force", action="store_true", help="download again even if the files exist")

    ingest = commands.add_parser("ingest", help="load the IMDb datasets into DuckDB")
    ingest.add_argument("--min-votes", type=int, default=1000)

    enrich = commands.add_parser("tmdb", help="fetch TMDB keywords and collections (needs TMDB_API_KEY)")
    enrich.add_argument("--limit", type=int, help="fetch at most this many titles")
    enrich.add_argument("--workers", type=int, default=8)

    corating = commands.add_parser("movielens", help="download MovieLens and build co-rating neighbors")
    corating.add_argument("--max-per-user", type=int, default=500)
    corating.add_argument("--shrinkage", type=float, default=100.0)

    commands.add_parser("graph", help="build the weighted title-feature graph")

    similar = commands.add_parser("similar", help="show the titles nearest to one title")
    similar.add_argument("title", help="an IMDb id (tt...) or an exact title name")
    similar.add_argument("-n", "--count", type=int, default=10)

    args = parser.parse_args()
    if args.command == "download":
        imdb.download(RAW_DIR, force=args.force)
    elif args.command == "ingest":
        with duckdb.connect(DB_PATH) as con:
            counts = imdb.ingest(con, RAW_DIR, args.min_votes)
        for table, count in counts.items():
            print(f"{table}: {count:,} rows")
    elif args.command == "tmdb":
        api_key = os.environ.get("TMDB_API_KEY")
        if not api_key:
            raise SystemExit("set TMDB_API_KEY, for example: uv run --env-file ../.env engine tmdb")
        with duckdb.connect(DB_PATH) as con:
            counts = tmdb.enrich(con, tmdb.make_fetch(api_key), limit=args.limit, workers=args.workers)
        print(f"saved {counts['saved']:,}, failed {counts['failed']:,}")
    elif args.command == "movielens":
        movielens_dir = movielens.download(RAW_DIR)
        with duckdb.connect(DB_PATH) as con:
            print(f"ml_ratings: {movielens.ingest(con, movielens_dir, max_per_user=args.max_per_user):,} rows")
            print(f"corating_edges: {movielens.similarity(con, shrinkage=args.shrinkage):,} rows")
    elif args.command == "graph":
        with duckdb.connect(DB_PATH) as con:
            print(f"graph_edges: {graph.build(con):,} rows")
    elif args.command == "similar":
        print_similar(args.title, args.count)
