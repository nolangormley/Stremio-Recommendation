# test

`node:test` suites; run them with `npm test`.
`tempCache.js` points `CACHE_DIR` at a temporary folder in this directory before the lib modules load.
The deck tests use a fake TMDB client, so they make no network calls.
The D-pad tests load `public/dpad.js` directly; it exports its geometry functions under Node.
