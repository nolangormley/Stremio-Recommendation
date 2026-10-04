import argparse
import functools
import json
import os
from dataclasses import asdict
from pathlib import Path

import duckdb

from engine import evaluate, graph, imdb, live, movielens, recommend, tmdb

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
RAW_DIR = DATA_DIR / "raw"
DB_PATH = DATA_DIR / "engine.duckdb"
RATINGS_PATH = DATA_DIR.parents[1] / ".cache" / "ratings.json"
WATCHED_PATH = DATA_DIR.parents[1] / ".cache" / "engine-exclude.json"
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


def print_recommendations(ratings_path: Path, members: list[str], count: int, output: Path | None) -> None:
    profiles = recommend.load_profiles(ratings_path)
    unknown = [member for member in members if member not in profiles]
    if unknown:
        raise SystemExit(f"unknown profile(s): {', '.join(unknown)}; known: {', '.join(profiles)}")

    with duckdb.connect(DB_PATH, read_only=True) as con:
        title_graph = graph.load(con)
        catalog = recommend.load_catalog(con, title_graph)
    results = recommend.recommend(title_graph, catalog, profiles, members, count)

    if output:
        output.write_text(json.dumps({kind: [asdict(item) for item in items] for kind, items in results.items()}, indent=2))
        print(f"wrote {sum(map(len, results.values()))} recommendations to {output}")
        return

    name_of = dict(zip(title_graph.title_ids, catalog.names))
    for kind, items in results.items():
        print(f"{kind} for {' + '.join(members)}")
        for item in items:
            because = ", ".join(name_of[title_id] for title_id in item.because)
            print(f"  {item.score:6.3f}  {name_of[item.title_id]}  ·  because: {because}")


def write_catalog(ratings_path: Path, output: Path, exclude_path: Path | None, count: int) -> None:
    profiles = recommend.load_profiles(ratings_path)
    exclude = frozenset(json.loads(exclude_path.read_text())) if exclude_path else frozenset()
    with duckdb.connect(DB_PATH, read_only=True) as con:
        title_graph = graph.load(con)
        catalog = recommend.load_catalog(con, title_graph)
    picks = recommend.catalogs(title_graph, catalog, profiles, count, exclude)
    partial = output.with_suffix(".part")
    partial.write_text(json.dumps(picks, indent=2))
    partial.replace(output)
    print(f"wrote picks for {len(profiles)} profile(s) to {output}")


def run_evaluation(ratings_path: Path, profile: str, watched_path: Path | None, sweep: bool, test_set: bool, picks: bool) -> None:
    judgements = recommend.load_profiles(ratings_path)[profile]
    if picks:
        for source, row in evaluate.picks_report(judgements).items():
            print(
                f"{source:<8} {row['answers']:>4} answers | yes {row['yes']}, not sure {row['not sure']}, "
                f"fine {row['fine']}, no {row['no']} | yes rate {row['yes_rate']:.0%} (90% interval {row['low']:.0%}-{row['high']:.0%})"
            )
        return
    watched = frozenset(json.loads(watched_path.read_text())) if watched_path else frozenset()

    api_key = os.environ.get("TMDB_API_KEY")
    with duckdb.connect(DB_PATH) as con:
        if api_key:
            rated = [title_id for title_id, judgement in judgements.items() if judgement.get("rating") is not None]
            print(f"fetched TMDB recommendations for {tmdb.fetch_recommendations(con, tmdb.make_fetch(api_key), rated)} new titles")
        else:
            print("TMDB_API_KEY not set: the TMDB baseline uses only the recommendations cached already")
        title_graph = graph.load(con)
        configs = evaluate.sweep(evaluate.Params()) if sweep else [evaluate.Params()]
        if test_set:
            holdout, positives, negatives = evaluate.run_holdout(con, title_graph, judgements, watched, configs)
            print(f"test set: {positives} positive, {negatives} negative answers; AUC of positive over negative")
            for result in holdout:
                print(result.row())
            return
        results = evaluate.run(con, title_graph, judgements, watched, configs)

    print(evaluate.HEADER)
    for result in results:
        print(result.row())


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

    picks = commands.add_parser("recommend", help="recommend titles for one profile, or a blend of several")
    picks.add_argument("--profile", action="append", required=True, help="repeat for a household blend")
    picks.add_argument("-n", "--count", type=int, default=15, help="titles per kind")
    picks.add_argument("--ratings", type=Path, default=RATINGS_PATH)
    picks.add_argument("--output", type=Path, help="write JSON here instead of printing")

    export = commands.add_parser("catalog", help="write picks for every profile and the household as JSON")
    export.add_argument("--output", type=Path, required=True)
    export.add_argument("--exclude", type=Path, help="a JSON list of IMDb ids to leave out (for example, watched titles)")
    export.add_argument("-n", "--count", type=int, default=50, help="titles per kind")
    export.add_argument("--ratings", type=Path, default=RATINGS_PATH)

    check = commands.add_parser("evaluate", help="cross-validate the engine against baselines on one profile")
    check.add_argument("--profile", required=True)
    check.add_argument("--ratings", type=Path, default=RATINGS_PATH)
    check.add_argument("--watched", type=Path, help="a JSON list of watched IMDb ids (the addon's engine-exclude.json)")
    check.add_argument("--sweep", action="store_true", help="also try each setting change around the defaults")
    check.add_argument("--test-set", action="store_true", help="score the fixed test set (holdout answers) instead of cross-validating")
    check.add_argument("--picks", action="store_true", help="compare the \"yes\" rate of engine picks with random exploration picks")

    server = commands.add_parser("serve", help="run the live recommendation service on 127.0.0.1")
    server.add_argument("--port", type=int, default=7071)
    server.add_argument("--ratings", type=Path, default=RATINGS_PATH)
    server.add_argument("--watched", type=Path, default=WATCHED_PATH)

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
    elif args.command == "recommend":
        print_recommendations(args.ratings, args.profile, args.count, args.output)
    elif args.command == "catalog":
        write_catalog(args.ratings, args.output, args.exclude, args.count)
    elif args.command == "serve":
        live.serve(DB_PATH, args.ratings, args.watched, args.port, functools.partial(print, flush=True))
    elif args.command == "evaluate":
        run_evaluation(args.ratings, args.profile, args.watched, args.sweep, args.test_set, args.picks)
