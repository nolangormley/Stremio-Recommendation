# engine

The Python recommender engine (uv project).
It builds a title graph from IMDb (and later TMDB and MovieLens) data in DuckDB.

- `src/engine/cli.py`: the `engine` command. Run `uv run engine download|ingest|graph|similar <title>`. Data goes in `data/` (git-ignored): `data/raw/` for the source files and `data/engine.duckdb`.
- `src/engine/imdb.py`: `download()` fetches the IMDb TSVs and skips files that exist. `ingest()` builds these tables:
  - `titles`: movies and series above a vote floor
  - `credits`: title, person, role, and billing, merged from `title.principals` and `title.crew`
  - `people`
- `src/engine/graph.py`: `build()` writes `graph_edges` (title, feature, weight). A feature is a person or a genre. Each weight is a role weight (`ROLE_WEIGHTS`, plus billing for actors) multiplied by the feature IDF. `load()` makes an L2-row-normalized sparse `Graph`. `similar()` ranks titles by cosine similarity and explains each match with its top shared features.
- `tests/`: pytest with small fixtures; run it with `uv run pytest`.
