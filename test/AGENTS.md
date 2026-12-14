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
`frontend.test.js` is a static check of the pages, styles and scripts: contrast tokens, reduced motion, live regions, labels, ARIA state, dialogs, error/retry panels, undo behavior, mobile layout, shared `dom.js` loading and the system font stack.
`dom.test.js` loads `public/dom.js` under Node for the JSON response, localStorage and status helpers.
`serverRoutes.test.js` starts the Express app with a fake live-engine HTTP server and fake TMDB client to cover the JSON API routes, error responses and invalid JSON bodies.
`authKey.test.js` checks the memoized Stremio login promise; the DDD/UCM tests cover the shared engine-job queue, the DDD record mtime cache and the dirty UCM warnings rebuild.
