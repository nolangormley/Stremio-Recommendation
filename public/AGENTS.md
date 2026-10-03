# public

- `live.html`, `live.js`: the "What should we watch?" page (`/live`). It asks who is watching, movie or show, genres, era, and runtime, then shows 3 picks with 👍 😐 👎. A reaction replaces that card with the next-best title under the updated tuning. For one person, 👍 is saved as `want` and 👎 as `pass` (not tonight); a household session saves nothing.
- `media.js`: shared by the recommendation views (live page, Feedback tab). It adds a trailer button that loads a youtube-nocookie player only when opened, and Rotten Tomatoes and IMDb links.
- `feedback.js`: the Feedback tab (loaded by rate.html). It has Picks and Test set modes and 5 verdicts (loved, fine, didn't like, want to watch, not for me; keys 1-5), with skip and undo. It never shows scores or reasons, to avoid anchoring.
- `rate.html`: a self-contained, phone-friendly rating page. It has profile chips, a quick-fire deck (`/api/deck`), and the Stremio watch history (`/api/watched`), which lists only titles that the profile has not rated or dismissed yet. A rated or dismissed (X: watched briefly) row leaves the list, and the sticky status line offers undo. It writes to `/api/ratings`.
