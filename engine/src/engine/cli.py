import argparse
from pathlib import Path

import duckdb

from engine import imdb

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
RAW_DIR = DATA_DIR / "raw"
DB_PATH = DATA_DIR / "engine.duckdb"


def main() -> None:
    parser = argparse.ArgumentParser(prog="engine")
    commands = parser.add_subparsers(dest="command", required=True)

    download = commands.add_parser("download", help="download the IMDb datasets")
    download.add_argument("--force", action="store_true", help="download again even if the files exist")

    ingest = commands.add_parser("ingest", help="load the IMDb datasets into DuckDB")
    ingest.add_argument("--min-votes", type=int, default=1000)

    args = parser.parse_args()
    if args.command == "download":
        imdb.download(RAW_DIR, force=args.force)
    elif args.command == "ingest":
        with duckdb.connect(DB_PATH) as con:
            counts = imdb.ingest(con, RAW_DIR, args.min_votes)
        for table, count in counts.items():
            print(f"{table}: {count:,} rows")
