# engine

The Python recommender engine (uv project).
It builds a title graph from IMDb, TMDB, and MovieLens data in DuckDB.

- `src/engine/cli.py`: the `engine` command. Run `uv run engine download|ingest|tmdb|movielens|graph|similar <title>`. The `tmdb` command needs `--env-file ../.env`. Data goes in `data/` (git-ignored): `data/raw/` for the source files and `data/engine.duckdb`.
- `src/engine/imdb.py`: `download()` fetches the IMDb TSVs and skips files that exist. `ingest()` builds these tables:
  - `titles`: movies and series above a vote floor
  - `credits`: title, person, role, and billing, merged from `title.principals` and `title.crew`
  - `people`
- `src/engine/tmdb.py`: `enrich()` fetches keywords and the collection for each title into `tmdb_titles` and `tmdb_keywords`. It is resumable: it fetches most-voted titles first, records titles that TMDB does not know, retries failures on the next run, and backs off on 429.
- `src/engine/movielens.py`: `download()` and `ingest()` write `ml_ratings`: MovieLens 32M joined to titles through `links.csv`, with each user capped to their 500 most recent ratings. `similarity()` writes `corating_edges`: the top 50 neighbors per title by adjusted cosine (user-mean-centered) with shrinkage. It is computed in blocks of 1000 titles, takes about 75 s, and peaks at about 4.6 GB RAM.
- `src/engine/graph.py`: `build()` writes `graph_edges` (title, feature, weight). A feature is a person, a genre, or a TMDB keyword (when the TMDB tables exist). Each weight is a role weight (`ROLE_WEIGHTS`, plus billing for actors) multiplied by the feature IDF. `load()` makes an L2-row-normalized sparse `Graph`. `load()` also loads `corating_edges` as a symmetric title x title matrix. `similar()` blends feature cosine and co-rating similarity (`CORATING_MIX`). Each signal is scaled to its per-query maximum first. Titles without co-ratings (series, or titles after 2023) use features only.
- `tests/`: pytest with small fixtures; run it with `uv run pytest`.
