# engine

The Python recommender engine (uv project).
It builds a title graph from IMDb (and later TMDB and MovieLens) data in DuckDB.

- `src/engine/cli.py`: the `engine` command (`uv run engine download|ingest`). Data goes in `data/` (git-ignored): `data/raw/` for the source files and `data/engine.duckdb`.
- `src/engine/imdb.py`: `download()` fetches the IMDb TSVs and skips files that exist. `ingest()` builds these tables:
  - `titles`: movies and series above a vote floor
  - `credits`: title, person, role, and billing, merged from `title.principals` and `title.crew`
  - `people`
- `tests/`: pytest with small gzipped TSV fixtures; run it with `uv run pytest`.
