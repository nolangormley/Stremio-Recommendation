# lib

- `server.js`: Express routes for the addon, the `/rate` page, and the JSON API (`/api/profiles`, `/api/watched`, `/api/deck`, `/api/ratings`, `/api/refresh`).
- `ratings.js`: per-profile judgements (a 1-10 rating, or one of unseen, notInterested, dismissed) in `.cache/ratings.json`. `parseJudgement()` validates API input; `householdRatings()` feeds the recommender.
- `deck.js`: the quick-fire queue. It pages TMDB discover by vote count, caches the pool in `.cache/deck-pool.json`, and returns titles that the profile has not judged. Calls are serialized.
- `recommend.js`: the TMDB-based recommender, with genre coverage. `isRecentlyWatched()` counts any played title, including titles that Stremio stores as `removed`/`temp` because they were never added to the library.
- `history.js`: `pendingHistory()` gives the watched titles that a profile has not rated or dismissed yet. The Stremio history is shared, so only that profile's judgements hide a title.
- `feedback.js`: the Feedback tab queues (`/api/feedback`). Test set: 60 titles, fixed once in `.cache/test-sets.json` from the start of the engine's random exploration sample; its answers carry `holdout` and are never seeds. Picks: engine picks with a random exploration title in every 4th place (test-set titles are always reserved). Cards get a TMDB overview, cached in `.cache/card-details.json`.
- `engine.js`: the bridge to the Python engine. `refreshPicks()` writes the watched ids to `.cache/engine-exclude.json`, runs `uv run engine catalog`, and reads `.cache/engine-picks.json`. `catalogsFor()` gives the manifest catalogs (one per profile and kind, plus a household catalog for two or more profiles). `metasFor()` serves them, with metahub posters and a "Because you liked ..." description.
- `refresh.js`: a de-duplicated refresh. It fetches the Stremio library, then refreshes the engine picks and the TMDB recommendations; a failure in one does not stop the other. `refreshStatus()` reports whether a refresh is running or scheduled, and its errors (the /rate button shows them). `refreshSoon()` is debounced, and `/api/ratings` calls it, so a rating session causes one rebuild `AUTO_REFRESH_MINUTES` after the last rating.
- `tmdb.js`, `stremioApi.js`: thin HTTP clients.
- `backup.js`: `backupRatings()` makes dated copies of `ratings.json` in `BACKUP_DIR` and/or over ssh/scp to `BACKUP_SSH`. It copies only when the content changed (each destination has a hash in `.cache/backup-state.json`) and keeps the newest 60. A failed destination is tried again on the next run. `index.js` runs it at startup and every `BACKUP_INTERVAL_HOURS`.
- `cache.js`: JSON file storage in `.cache/` (or in `CACHE_DIR`, for tests).
- `genres.js`: static TMDB genre maps.
