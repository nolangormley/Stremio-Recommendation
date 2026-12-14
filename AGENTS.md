# stremio_fork

A Stremio addon that serves the graph engine's "Picks for ..." catalogs, plus a `/rate` page for household ratings.
See `ROADMAP.md` for the planned graph-based engine.

- `index.js`: starts the Express server, the refresh timer, the ratings backup timer, and (with `DDD_API_KEY`) the daily Does The Dog Die backfill.
- `addon.js`: the Stremio manifest and catalog handler. It serves the engine catalogs from `.cache/engine-picks.json` and the "More like this" search catalogs (`lib/similar.js`); an unknown catalog id gets no metas. The Picks rows offer an optional Stremio `genre` extra (shared list in `engine/src/engine/genre_options.json`). The engine catalogs come from the profiles that exist at startup. It is configurable: the catalog handler passes the install's settings (`lib/addonConfig.js`) to the warnings and the catalog `extra` to `lib/engine.js`.
- `lib/`: server, data, and recommendation modules.
- `engine/`: the Python (uv) graph recommender, which is in progress.
- `public/`: the static rating page, the /live page, and the /check content lookup.
- `scripts/refresh.js`: runs one recommendation refresh from the CLI.
- `dev/`: a local pf rule that forwards port 80 to 7000.
- `deploy/`: the launchd service and the deploy notes for the Mac mini.
- `test/`: `node:test` suites, run with `npm test`.
- `.cache/` (git-ignored): ratings, recommendations, the deck pool, DDD votes (`ddd/`), Unconsenting Media entries (`ucm.json`) and emblem posters (`posters/`).
