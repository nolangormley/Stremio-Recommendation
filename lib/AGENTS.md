# lib

- `server.js`: Express routes for the addon, the `/rate` page, and the JSON API (`/api/profiles`, `/api/watched`, `/api/deck`, `/api/ratings`, `/api/refresh`).
- `ratings.js`: per-profile judgements (a 1-10 rating, unseen, or notInterested) in `.cache/ratings.json`. `parseJudgement()` validates API input; `householdRatings()` feeds the recommender.
- `deck.js`: the quick-fire queue. It pages TMDB discover by vote count, caches the pool in `.cache/deck-pool.json`, and returns titles that the profile has not judged. Calls are serialized.
- `recommend.js`: the current TMDB-based recommender, with genre coverage.
- `refresh.js`: a de-duplicated refresh that fetches the Stremio library, builds recommendations, and writes the cache.
- `tmdb.js`, `stremioApi.js`: thin HTTP clients.
- `cache.js`: JSON file storage in `.cache/` (or in `CACHE_DIR`, for tests).
- `genres.js`: static TMDB genre maps.
