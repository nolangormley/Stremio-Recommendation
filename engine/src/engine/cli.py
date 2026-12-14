import argparse
import functools
import json
import os
import tempfile
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from engine import content_warnings, ddd, evaluate, fit, formats, graph, imdb, live, movielens, picks_json, recommend, test_sets, tmdb, ucm, vibes

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
RAW_DIR = DATA_DIR / "raw"
# ENGINE_DB_PATH lets a long fetch run against a copy of the database.
DB_PATH = Path(os.environ.get("ENGINE_DB_PATH") or DATA_DIR / "engine.duckdb")
RATINGS_PATH = DATA_DIR.parents[1] / ".cache" / "ratings.json"
WATCHED_PATH = DATA_DIR.parents[1] / ".cache" / "engine-exclude.json"
HISTORY_PATH = DATA_DIR.parents[1] / ".cache" / "engine-history.json"
FORMAT_LABELS_PATH = DATA_DIR.parents[1] / ".cache" / "format-labels.json"
DDD_CACHE_PATH = DATA_DIR.parents[1] / ".cache" / "ddd"
UCM_CACHE_PATH = DATA_DIR.parents[1] / ".cache" / "ucm.json"
PICKS_PATH = DATA_DIR.parents[1] / ".cache" / "engine-picks.json"


def positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"must be an integer: {value}") from error
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return parsed


def load_history(path: Path | None) -> list[dict]:
    return json.loads(path.read_text()) if path and path.exists() else []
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


def resolve_test_sets_path(ratings_path: Path, test_sets_path: Path | None) -> Path:
    return test_sets_path if test_sets_path is not None else test_sets.default_path(ratings_path)


def print_recommendations(
    ratings_path: Path, members: list[str], count: int, output: Path | None, test_sets_path: Path | None = None
) -> None:
    profiles = recommend.load_profiles(ratings_path)
    unknown = [member for member in members if member not in profiles]
    if unknown:
        raise SystemExit(f"unknown profile(s): {', '.join(unknown)}; known: {', '.join(profiles)}")

    holdouts = test_sets.holdout_ids_by_profile(profiles, resolve_test_sets_path(ratings_path, test_sets_path))
    with duckdb.connect(DB_PATH, read_only=True) as con:
        title_graph = graph.load(con)
        catalog = recommend.load_catalog(con, title_graph)
    results = recommend.recommend(
        title_graph, catalog, profiles, members, count, holdout_ids_by_profile=holdouts
    )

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


def write_catalog(
    ratings_path: Path, output: Path, exclude_path: Path | None, count: int, history_path: Path | None,
    labels_path: Path | None, test_sets_path: Path | None = None,
) -> None:
    profiles = recommend.load_profiles(ratings_path)
    exclude = frozenset(json.loads(exclude_path.read_text())) if exclude_path else frozenset()
    implicit = recommend.implicit_weights(load_history(history_path))
    holdouts = test_sets.holdout_ids_by_profile(profiles, resolve_test_sets_path(ratings_path, test_sets_path))
    with duckdb.connect(DB_PATH, read_only=True) as con:
        title_graph = graph.load(con)
        catalog = recommend.load_catalog(con, title_graph)
    catalog = replace(catalog, formats=formats.apply_labels(catalog.formats, title_graph.title_ids, formats.load_labels(labels_path)))
    picks = picks_json.catalogs(
        title_graph, catalog, profiles, count, exclude, implicit, holdout_ids_by_profile=holdouts
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=output.parent, prefix=f".{output.name}.", suffix=".part", delete=False) as handle:
            partial = Path(handle.name)
            json.dump(picks, handle, indent=2)
        partial.replace(output)
    finally:
        if partial and partial.exists():
            partial.unlink()
    print(f"wrote picks for {len(profiles)} profile(s) to {output}")


def run_evaluation(
    ratings_path: Path, profile: str, watched_path: Path | None, sweep: bool, test_set: bool, picks: bool,
    history_path: Path | None, rerates: bool = False, test_sets_path: Path | None = None,
) -> None:
    judgements = recommend.load_profiles(ratings_path)[profile]
    history = load_history(history_path)
    if rerates:
        report = evaluate.rerate_report(judgements)
        if report is None:
            print("no re-rates yet")
        else:
            print(
                f"{report['count']} re-rates | same score {report['same']:.0%} | drift {report['drift']:+.2f} | "
                f"MAE {report['mae']:.2f} | RMSE {report['rmse']:.2f} points ({report['rmse_sd']:.2f} SD)"
            )
        return
    if picks:
        for source, row in evaluate.picks_report(judgements).items():
            extra = f", other {row['other']}" if "other" in row else ""
            print(
                f"{source:<8} {row['answers']:>4} answers | yes {row['yes']}, not sure {row['not sure']}, "
                f"fine {row['fine']}, no {row['no']}, pass {row['pass']}{extra} | "
                f"yes rate {row['yes_rate']:.0%} (90% interval {row['low']:.0%}-{row['high']:.0%})"
            )
        return
    watched = frozenset(json.loads(watched_path.read_text())) if watched_path else frozenset()
    holdout_ids = test_sets.resolve_holdout_ids(
        judgements, profile, resolve_test_sets_path(ratings_path, test_sets_path)
    )

    api_key = os.environ.get("TMDB_API_KEY")
    with duckdb.connect(DB_PATH) as con:
        if api_key:
            training = evaluate.training_judgements(judgements, holdout_ids)
            rated = [title_id for title_id, judgement in training.items() if judgement.get("rating") is not None]
            print(f"fetched TMDB recommendations for {tmdb.fetch_recommendations(con, tmdb.make_fetch(api_key), rated)} new titles")
        else:
            print("TMDB_API_KEY not set: the TMDB baseline uses only the recommendations cached already")
        title_graph = graph.load(con)
        configs = evaluate.sweep(evaluate.Params()) if sweep else [evaluate.Params()]
        if test_set:
            holdout, positives, negatives = evaluate.run_holdout(
                con, title_graph, judgements, watched, configs, history, holdout_ids
            )
            stale = test_sets.stale_holdout_ids(judgements, holdout_ids)
            print(
                f"test set: {positives} positive, {negatives} negative answers from the fixed {len(holdout_ids)}-title set; "
                f"AUC of positive over negative, with P@ and NDCG@ on the same answers"
            )
            if stale:
                print(
                    f"reclassified {len(stale)} stale holdout answer(s) outside the fixed test set as training/feedback "
                    f"(not counted in these metrics)"
                )
            for result in holdout:
                print(result.row())
            return
        results = evaluate.run(con, title_graph, judgements, watched, configs, history=history, holdout_ids=holdout_ids)
    print(evaluate.HEADER)
    for result in results:
        print(result.row())


def run_fit(
    ratings_path: Path, profile: str, watched_path: Path | None, repeats: int, history_path: Path | None,
    test_sets_path: Path | None = None,
) -> None:
    judgements = recommend.load_profiles(ratings_path)[profile]
    watched = frozenset(json.loads(watched_path.read_text())) if watched_path else frozenset()
    history = load_history(history_path)
    holdout_ids = test_sets.resolve_holdout_ids(
        judgements, profile, resolve_test_sets_path(ratings_path, test_sets_path)
    )
    implicit = evaluate.without_holdout_ids(recommend.implicit_weights(history), judgements, holdout_ids)
    training = evaluate.training_judgements(judgements, holdout_ids)

    with duckdb.connect(DB_PATH, read_only=True) as con:
        title_graph = graph.load(con)
        catalog = recommend.load_catalog(con, title_graph)
    print("building component cache...", flush=True)
    cache = fit.build_cache(title_graph, evaluate.seed_ids(judgements, watched, history, holdout_ids), catalog)
    start = fit.starting_weights(
        cache, graph.TYPE_WEIGHTS, graph.CORATING_WEIGHT, graph.TMDB_RECS_WEIGHT,
        {"popularity": recommend.POPULARITY_PRIOR, "era": recommend.ERA_PRIOR},
    )

    print("nested cross-validation (fit on inner folds, score the outer fold)...", flush=True)
    baseline, fitted = fit.nested_cv(
        cache, title_graph, training, implicit, catalog.kinds, start, repeats=repeats, holdout_ids=holdout_ids
    )
    print(f"  current weights: {fit.summarize(baseline)}")
    print(f"  fitted weights:  {fit.summarize(fitted)}")

    weights = fit.fit_all(
        cache, title_graph, training, implicit, catalog.kinds, start, repeats=repeats, holdout_ids=holdout_ids
    )
    print("weights fitted on all folds (type multipliers, co-rating and TMDB weights, priors):")
    for name, value in fit.as_settings(cache, weights).items():
        print(f"  {name:<20} {value:>8.3f}   (was {dict(zip([*cache.names, *cache.prior_names], start))[name]:.3f})")

    positive, negative = evaluate.holdout_labels(title_graph, judgements, holdout_ids)
    if positive.size and negative.size:
        matrix = fit.fold_matrix(
            cache, recommend.seed_weights(training, implicit=implicit, holdout_ids=holdout_ids)
        )
        for label, candidate in (("current", start), ("fitted", weights)):
            scores = matrix @ candidate
            print(f"test set ({positive.size} yes, {negative.size} no) with {label} weights: auc {evaluate.auc(scores[positive], scores[negative]):.3f}")


def ddd_session(pause: float, reserve: int) -> ddd.Session:
    api_key = os.environ.get("DDD_API_KEY")
    if not api_key:
        raise SystemExit("set DDD_API_KEY, for example: uv run --env-file ../.env engine ddd")
    return ddd.Session(ddd.make_fetch(api_key), pause=pause, reserve=reserve)


def build_warnings(cache_dir: Path, ucm_cache: Path = UCM_CACHE_PATH) -> None:
    with duckdb.connect(DB_PATH) as con:
        counts = content_warnings.build(con, ddd.read_records(cache_dir), ucm.read_items(ucm_cache))
    print(f"content_warnings: {counts[content_warnings.TMDB_KEYWORD]:,} titles flagged by TMDB keywords, "
          f"{counts[content_warnings.DDD_SOURCE]:,} by DDD votes, {counts[content_warnings.UCM_SOURCE]:,} by Unconsenting Media")


def run_ddd_backfill(cache_dir: Path, limit: int, picks_path: Path | None, pause: float, reserve: int) -> None:
    """Fetch DDD votes for the pool (shown titles first), then rebuild content_warnings."""
    session = ddd_session(pause, reserve)
    first = ddd.shown_ids(json.loads(picks_path.read_text())) if picks_path and picks_path.exists() else []
    now = datetime.now(UTC)
    with duckdb.connect(DB_PATH, read_only=True) as con:
        queue = ddd.backfill_order(con, ddd.read_records(cache_dir), first, now)
    print(f"{len(queue):,} titles to fetch; this run fetches at most {limit:,}", flush=True)
    counts = ddd.fetch_titles(session, cache_dir, queue, limit, log=functools.partial(print, flush=True))
    print(f"ddd: {counts}, {session.requests} requests, {session.remaining} left this month")
    if counts["fetched"]:
        try:
            build_warnings(cache_dir)
        except duckdb.IOException as error:
            # The addon's catalog run holds the database for a few seconds; the next run rebuilds the rows.
            print(f"content_warnings not rebuilt: {error}")


def _warnings_dirty_path(cache_path: Path) -> Path:
    return cache_path.with_name(cache_path.name + ".warnings-dirty")


def run_ucm_sync(cache_path: Path, ddd_cache: Path, pause: float, force: bool) -> None:
    """Download all Unconsenting Media entries when the cache is stale, then rebuild content_warnings.

    A marker file stays next to the cache when the rebuild failed or did not run;
    a later run with a fresh cache retries the rebuild.
    """
    base_url = os.environ.get("UCM_API_URL")
    if not base_url:
        raise SystemExit("set UCM_API_URL, for example: uv run --env-file ../.env engine ucm")
    dirty = _warnings_dirty_path(cache_path)
    if not force and ucm.is_fresh(cache_path, datetime.now(UTC)):
        if not dirty.exists():
            print(f"ucm: {cache_path} is fresh, nothing to fetch")
            return
        print(f"ucm: {cache_path} is fresh, rebuilding stale content_warnings")
        try:
            build_warnings(ddd_cache, cache_path)
            dirty.unlink(missing_ok=True)
        except duckdb.IOException as error:
            print(f"content_warnings not rebuilt: {error}")
        return
    data = ucm.sync(ucm.make_fetch(base_url, os.environ.get("UCM_API_KEY")), pause)
    ucm.write_cache(cache_path, data)
    dirty.touch()
    print(f"ucm: {len(data['items']):,} entries with an IMDb id, {data['requests']} requests", flush=True)
    try:
        build_warnings(ddd_cache, cache_path)
        dirty.unlink(missing_ok=True)
    except duckdb.IOException as error:
        print(f"content_warnings not rebuilt: {error}")


def run_ddd_fetch(cache_dir: Path, titles_json: str, pause: float, reserve: int) -> None:
    """Fetch the given titles that have no fresh record (the addon's lazy lookup)."""
    now = datetime.now(UTC)
    titles = [ddd.Title(item["id"], item.get("name"), item.get("year"), item.get("kind")) for item in json.loads(titles_json)]
    missing = [title for title in titles if not ddd.is_fresh(ddd.read_record(cache_dir, title.imdb_id), now)]
    if missing:
        counts = ddd.fetch_titles(ddd_session(pause, reserve), cache_dir, missing, len(missing))
        print(f"ddd: {counts}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="engine")
    commands = parser.add_subparsers(dest="command", required=True)

    download = commands.add_parser("download", help="download the IMDb datasets")
    download.add_argument("--force", action="store_true", help="download again even if the files exist")

    ingest = commands.add_parser("ingest", help="load the IMDb datasets into DuckDB")
    ingest.add_argument("--min-votes", type=int, default=1000)
    ingest.add_argument("--unscripted-min-votes", type=int, default=1000)
    commands.add_parser("creators", help="rebuild only the series creators table from the IMDb files")

    enrich = commands.add_parser("tmdb", help="fetch TMDB keywords and collections (needs TMDB_API_KEY)")
    enrich.add_argument("--limit", type=int, help="fetch at most this many titles")
    enrich.add_argument("--workers", type=int, default=8)

    corating = commands.add_parser("movielens", help="download MovieLens and build co-rating neighbors")
    corating.add_argument("--max-per-user", type=int, default=500)
    corating.add_argument("--shrinkage", type=float, default=100.0)

    recs = commands.add_parser("tmdb-recs", help="cache TMDB's recommendations for every title (needs TMDB_API_KEY)")
    recs.add_argument("--workers", type=int, default=8)

    text = commands.add_parser("tmdb-text", help="cache overviews, taglines and reviews for every title (needs TMDB_API_KEY)")
    text.add_argument("--workers", type=int, default=8)

    networks = commands.add_parser("tmdb-networks", help="cache the TV networks of every series (needs TMDB_API_KEY)")
    networks.add_argument("--workers", type=int, default=8)

    commands.add_parser("vibes", help="tag every title with one or two mood words from its TMDB text")
    classify = commands.add_parser("formats", help="classify each series as drop-in, in order, or anthology")
    classify.add_argument("--labels", type=Path, default=FORMAT_LABELS_PATH, help="compare the rule with these Drop-in tab answers")
    flag = commands.add_parser("warnings", help="flag content warnings (sexual assault) from TMDB keywords, cached DDD votes and Unconsenting Media entries")
    flag.add_argument("--ddd-cache", type=Path, default=DDD_CACHE_PATH)
    flag.add_argument("--ucm-cache", type=Path, default=UCM_CACHE_PATH)

    sync = commands.add_parser("ucm", help="download the Unconsenting Media entries when the cache is stale (needs UCM_API_URL)")
    sync.add_argument("--cache", type=Path, default=UCM_CACHE_PATH)
    sync.add_argument("--ddd-cache", type=Path, default=DDD_CACHE_PATH)
    sync.add_argument("--pause", type=float, default=3.5, help="seconds between requests (the API allows 20 per minute)")
    sync.add_argument("--force", action="store_true", help="download also when the cache is fresh")

    backfill = commands.add_parser("ddd", help="fetch Does The Dog Die votes for the pool, slowly (needs DDD_API_KEY)")
    backfill.add_argument("--cache-dir", type=Path, default=DDD_CACHE_PATH)
    backfill.add_argument("--limit", type=positive_int, default=120, help="titles per run")
    backfill.add_argument("--picks", type=Path, default=PICKS_PATH, help="fetch the titles in these rows first")
    backfill.add_argument("--pause", type=float, default=5.0, help="seconds between requests (the API allows 30 per minute)")
    backfill.add_argument("--reserve", type=int, default=1000, help="stop when this many requests are left this month")

    lookup = commands.add_parser("ddd-fetch", help="fetch Does The Dog Die votes for some titles (needs DDD_API_KEY)")
    lookup.add_argument("--cache-dir", type=Path, default=DDD_CACHE_PATH)
    lookup.add_argument("--titles", required=True, help='JSON list of {"id", "name", "year", "kind"}')
    lookup.add_argument("--pause", type=float, default=0.5)
    lookup.add_argument("--reserve", type=int, default=50)

    build_graph = commands.add_parser("graph", help="build the weighted title-feature graph")
    build_graph.add_argument("--no-networks", dest="networks", action="store_false", help="leave out the TV network features")

    similar = commands.add_parser("similar", help="show the titles nearest to one title")
    similar.add_argument("title", help="an IMDb id (tt...) or an exact title name")
    similar.add_argument("-n", "--count", type=positive_int, default=10)

    picks = commands.add_parser("recommend", help="recommend titles for one profile, or a blend of several")
    picks.add_argument("--profile", action="append", required=True, help="repeat for a household blend")
    picks.add_argument("-n", "--count", type=positive_int, default=15, help="titles per kind")
    picks.add_argument("--ratings", type=Path, default=RATINGS_PATH)
    picks.add_argument("--test-sets", type=Path, help="test-sets.json (default: next to the ratings file)")
    picks.add_argument("--output", type=Path, help="write JSON here instead of printing")

    export = commands.add_parser("catalog", help="write picks for every profile and the household as JSON")
    export.add_argument("--output", type=Path, required=True)
    export.add_argument("--exclude", type=Path, help="a JSON list of IMDb ids to leave out (for example, watched titles)")
    export.add_argument("-n", "--count", type=positive_int, default=50, help="titles per kind")
    export.add_argument("--ratings", type=Path, default=RATINGS_PATH)
    export.add_argument("--test-sets", type=Path, help="test-sets.json (default: next to the ratings file)")
    export.add_argument("--history", type=Path, default=HISTORY_PATH, help="the addon's engine-history.json (completion signals)")
    export.add_argument("--format-labels", type=Path, default=FORMAT_LABELS_PATH, help="the addon's format-labels.json (Drop-in tab answers)")

    check = commands.add_parser("evaluate", help="cross-validate the engine against baselines on one profile")
    check.add_argument("--profile", required=True)
    check.add_argument("--ratings", type=Path, default=RATINGS_PATH)
    check.add_argument("--test-sets", type=Path, help="test-sets.json (default: next to the ratings file)")
    check.add_argument("--watched", type=Path, help="a JSON list of watched IMDb ids (the addon's engine-exclude.json)")
    check.add_argument("--sweep", action="store_true", help="also try each setting change around the defaults")
    check.add_argument("--test-set", action="store_true", help="score the fixed test set instead of cross-validating")
    check.add_argument("--picks", action="store_true", help="compare the \"yes\" rate of engine picks with random exploration picks")
    check.add_argument("--rerates", action="store_true", help="report how far re-rates land from the first rating (the rating noise)")
    check.add_argument("--history", type=Path, default=HISTORY_PATH)

    learn = commands.add_parser("fit", help="learn the similarity weights from one profile's judgements")
    learn.add_argument("--profile", required=True)
    learn.add_argument("--ratings", type=Path, default=RATINGS_PATH)
    learn.add_argument("--test-sets", type=Path, help="test-sets.json (default: next to the ratings file)")
    learn.add_argument("--watched", type=Path, default=WATCHED_PATH)
    learn.add_argument("--repeats", type=int, default=2)
    learn.add_argument("--history", type=Path, default=HISTORY_PATH)

    server = commands.add_parser("serve", help="run the live recommendation service on 127.0.0.1")
    server.add_argument("--port", type=int, default=7071)
    server.add_argument("--ratings", type=Path, default=RATINGS_PATH)
    server.add_argument("--test-sets", type=Path, help="test-sets.json (default: next to the ratings file)")
    server.add_argument("--watched", type=Path, default=WATCHED_PATH)
    server.add_argument("--history", type=Path, default=HISTORY_PATH)
    server.add_argument("--format-labels", type=Path, default=FORMAT_LABELS_PATH)

    args = parser.parse_args()
    if args.command == "download":
        imdb.download(RAW_DIR, force=args.force)
    elif args.command == "ingest":
        with duckdb.connect(DB_PATH) as con:
            counts = imdb.ingest(con, RAW_DIR, args.min_votes, args.unscripted_min_votes)
        for table, count in counts.items():
            print(f"{table}: {count:,} rows")
    elif args.command == "creators":
        with duckdb.connect(DB_PATH) as con:
            print(f"creators: {imdb.ingest_creators(con, RAW_DIR):,} rows")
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
    elif args.command == "tmdb-recs":
        api_key = os.environ.get("TMDB_API_KEY")
        if not api_key:
            raise SystemExit("set TMDB_API_KEY, for example: uv run --env-file ../.env engine tmdb-recs")
        with duckdb.connect(DB_PATH) as con:
            count = tmdb.fetch_recommendations(con, tmdb.make_fetch(api_key), None, args.workers, functools.partial(print, flush=True))
        print(f"fetched recommendations for {count:,} titles")
    elif args.command == "tmdb-text":
        api_key = os.environ.get("TMDB_API_KEY")
        if not api_key:
            raise SystemExit("set TMDB_API_KEY, for example: uv run --env-file ../.env engine tmdb-text")
        with duckdb.connect(DB_PATH) as con:
            count = tmdb.fetch_text(con, tmdb.make_fetch(api_key), args.workers, functools.partial(print, flush=True))
        print(f"fetched text for {count:,} titles")
    elif args.command == "tmdb-networks":
        api_key = os.environ.get("TMDB_API_KEY")
        if not api_key:
            raise SystemExit("set TMDB_API_KEY, for example: uv run --env-file ../.env engine tmdb-networks")
        with duckdb.connect(DB_PATH) as con:
            count = tmdb.fetch_networks(con, tmdb.make_fetch(api_key), args.workers, functools.partial(print, flush=True))
        print(f"fetched networks for {count:,} series")
    elif args.command == "vibes":
        with duckdb.connect(DB_PATH) as con:
            print(f"tagged {vibes.build(con):,} titles")
            for tag, result in vibes.model_report(con).items():
                print(
                    f"  {tag}: {result['titles']:,} human-tagged titles, held-out AUC {result['auc']:.3f}, "
                    f"precision {result['precision']:.2f} and recall {result['recall']:.2f} at odds {vibes.MODEL_MIN_ODDS}"
                )
    elif args.command == "formats":
        with duckdb.connect(DB_PATH) as con:
            labels = formats.load_labels(args.labels)
            result = formats.build(con, labels)
            print(f"series_format: {result['counts']}")
            if "labels" in result:
                print(f"cross-validated on {result['labels']} labels: model {result['model_accuracy']:.3f}, rule {result['rule_accuracy']:.3f}"
                      f" -> {'model' if result['model'] else 'rule'} in use")
            if labels:
                report = formats.agreement(con, labels)
                print(f"series_format agrees with {report['agree']} of {report['labels']} labels" + (" (in sample)" if result["model"] else ""))
                for name, label, rule in report["misses"]:
                    print(f"  {name}: labelled {label}, classified {rule}")
    elif args.command == "warnings":
        build_warnings(args.ddd_cache, args.ucm_cache)
    elif args.command == "ucm":
        run_ucm_sync(args.cache, args.ddd_cache, args.pause, args.force)
    elif args.command == "ddd":
        run_ddd_backfill(args.cache_dir, args.limit, args.picks, args.pause, args.reserve)
    elif args.command == "ddd-fetch":
        run_ddd_fetch(args.cache_dir, args.titles, args.pause, args.reserve)
    elif args.command == "graph":
        with duckdb.connect(DB_PATH) as con:
            print(f"graph_edges: {graph.build(con, networks=args.networks):,} rows")
    elif args.command == "similar":
        print_similar(args.title, args.count)
    elif args.command == "recommend":
        print_recommendations(args.ratings, args.profile, args.count, args.output, args.test_sets)
    elif args.command == "catalog":
        write_catalog(
            args.ratings, args.output, args.exclude, args.count, args.history, args.format_labels, args.test_sets
        )
    elif args.command == "fit":
        run_fit(args.ratings, args.profile, args.watched, args.repeats, args.history, args.test_sets)
    elif args.command == "serve":
        live.serve(
            DB_PATH, args.ratings, args.watched, args.port, functools.partial(print, flush=True), args.history,
            args.format_labels, args.test_sets,
        )
    elif args.command == "evaluate":
        run_evaluation(
            args.ratings, args.profile, args.watched, args.sweep, args.test_set, args.picks, args.history,
            args.rerates, args.test_sets,
        )
