# engine

The Python recommender engine (uv project).
It builds a title graph from IMDb, TMDB, and MovieLens data in DuckDB.

- `src/engine/cli.py`: the `engine` command. Run `uv run engine download|ingest|tmdb|movielens|graph|similar <title>|recommend --profile <name>|catalog|evaluate --profile <name>`. The `tmdb` command needs `--env-file ../.env`. Data goes in `data/` (git-ignored): `data/raw/` for the source files and `data/engine.duckdb`.
- `src/engine/imdb.py`: `download()` fetches the IMDb TSVs and skips files that exist. `ingest()` builds these tables:
  - `titles`: movies and series above a vote floor
  - `credits`: title, person, role, and billing, merged from `title.principals` and `title.crew`
  - `people`
- `src/engine/tmdb.py`: `enrich()` fetches keywords and the collection for each title into `tmdb_titles` and `tmdb_keywords`. It is resumable: it fetches most-voted titles first, records titles that TMDB does not know, retries failures on the next run, and backs off on 429.
- `src/engine/movielens.py`: `download()` and `ingest()` write `ml_ratings`: MovieLens 32M joined to titles through `links.csv`, with each user capped to their 500 most recent ratings. `similarity()` writes `corating_edges`: the top 50 neighbors per title by adjusted cosine (user-mean-centered) with shrinkage. It is computed in blocks of 1000 titles, takes about 75 s, and peaks at about 4.6 GB RAM.
- `src/engine/graph.py`: `build()` writes `graph_edges` (title, feature, weight). A feature is a person, a genre, or a TMDB keyword (when the TMDB tables exist). Each weight is a role weight (`ROLE_WEIGHTS`, plus billing for actors) multiplied by the feature IDF. `load()` makes an L2-row-normalized sparse `Graph`. `load()` also loads `corating_edges` as a symmetric title x title matrix. `blended_similarity()` gives the similarity of every title to a set of titles on one absolute scale, so it can be summed. The feature cosine is shrunk by shared-feature count (`SHARED_SHRINKAGE`). The co-ratings are scaled by `corating_scale` (the ratio of the median best match of each signal) and mixed in by `CORATING_MIX`, but only where both titles have co-rating data. `similar()` ranks by it.
- `src/engine/recommend.py`: makes personal recommendations from `.cache/ratings.json`.
  - `seed_weights()` centers each rating on the profile mean in standard deviations; "not interested" is a strong negative and "haven't seen" is neutral.
  - `score_profile()` sums seed weight times `blended_similarity` over each seed's 100 nearest titles.
  - `explore_sample()` gives a stable random order for the test set and exploration, weighted by `decade_weights()` (the profile's liked-decade mix over the pool's).
  - `recommend()` returns the top titles per kind. It blends several profiles (each scaled to its max), leaves out titles that any member judged, filters out IMDb ratings below 6, keeps one title per TMDB collection, halves the score of franchises the profile already knows, and lists the liked seeds behind each pick.
- `src/engine/live.py`: the live engine behind `/live` (`engine serve`, a stdlib HTTP server on 127.0.0.1). It keeps the graph in memory (about 2 GB), caches each group's `blend_profiles()` until ratings.json or the watched list changes, and applies session reactions through cached neighbors of each reacted title (milliseconds per request). It filters by kind, genres, era, and runtime.
- `src/engine/evaluate.py`: offline cross-validation over one profile's judgements. The metrics are AUC (likes vs. dislikes and "not interested"), AUC among rated titles only, and recall@100. Baselines: random, popularity, IMDb rating, and TMDB's own recommendations (cached in `tmdb_recommendations`, as the addon's old rows use them). `NeighborCache` computes each seed's 200 nearest titles once per mix, so a sweep only re-weights. A test checks that it scores the same as `score_profile()`. Run: `uv run --env-file ../.env engine evaluate --profile <name> --ratings <ratings.json> --watched <engine-exclude.json> [--sweep]`.
- `tests/`: pytest with small fixtures; run it with `uv run pytest`.
