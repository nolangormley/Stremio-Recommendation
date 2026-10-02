# public

- `rate.html`: a self-contained, phone-friendly rating page. It has profile chips, a quick-fire deck (`/api/deck`), and the Stremio watch history (`/api/watched`), which lists only titles that the profile has not rated or dismissed yet. A rated or dismissed (X: watched briefly) row leaves the list, and the sticky status line offers undo. It writes to `/api/ratings`.
