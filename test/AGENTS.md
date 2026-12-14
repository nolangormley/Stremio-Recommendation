# test

`node:test` suites; run them with `npm test`.
`tempCache.js` points `CACHE_DIR` at a temporary folder in this directory before the lib modules load.
The deck tests use a fake TMDB client, so they make no network calls.
The D-pad tests load `public/dpad.js` directly; it exports its geometry functions under Node.
The stage tests load `public/stage.js` the same way to check that the rating buckets cover 1-10.
The genre tests load `public/genres.js` the same way to check which genre chips show.
The DDD tests use fake engine runs and fake records, and the poster tests a fake metahub fetch, so no test calls DDD or metahub.
The server tests start the Express app on a free port with a temporary cache; they call only routes that need no network.
The Stremio API tests replace the global `fetch`.
`frontend.test.js` is a static check of the pages, styles and scripts: contrast tokens, reduced motion, live regions, labels, ARIA state, dialogs, error/retry panels, undo behavior and mobile layout.
