# public

- `rate.html`: a self-contained, phone-friendly rating page. It has profile chips, a quick-fire deck (`/api/deck`), and the Stremio watch history (`/api/watched`). It writes to `/api/ratings`.
- `triage.html` (temporary): splits old "unseen" judgements into "haven't seen" (F) and "not interested" (J), using `/api/unseen`. Delete both the page and the endpoint once the split is done.
