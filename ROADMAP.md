# Roadmap: graph-based recommender

Goal: replace the TMDB `/recommendations` calls in `lib/recommend.js` with our own graph engine.
The engine uses cast, crew, keywords, and co-ratings.
The Node addon stays as the Stremio shell.
The Python engine (`engine/`, uv) does the heavy data work.

Each chunk is sized for about one evening.

## 0. Rating UI
- [x] Profiles per person in `ratings.json`
- [x] Quick-fire deck of the most-voted TMDB titles, with rate, haven't seen, skip, and undo
- [x] Phone-friendly `/rate` page, with keyboard shortcuts on desktop
- [x] Rate 100+ titles: ngormley (106)
- [ ] Rate 100+ titles: second profile

## 1. Ingest
- [x] Create the `engine/` uv project
- [x] Ingest code and fixture tests
- [x] Download the IMDb non-commercial TSVs (basics, principals, crew, ratings)
- [x] Load them into DuckDB and filter to movies and series with 1k+ votes. Result: 62k titles (49k movies, 13k series), 1.25M credits, 394k people. 363 of the 364 judged ids are covered.

## 2. Graph
- [x] Nodes: titles, people, genres. The graph is a title x feature sparse matrix with 1.07M edges, stored in the `graph_edges` table.
- [x] Edge weights by role: director > writer, DP, composer > lead > supporting
- [x] IDF hub penalty. Features with only one title, and features shared by every title, are dropped.
- [x] L2 row normalization, so a series with hundreds of crew has the same total weight as a film.
- [x] `engine similar <title>` for checking results by eye
- Finding: director edges dominate, so every neighbor list is mostly that director's filmography (for example, Cast Away -> The Polar Express).
  Chunks 3-4 should fix the tone mismatch, and chunk 7 should tune the weights, instead of tuning by eye now.

## 3. TMDB enrichment
- [x] Keywords for the filtered set (cached), added as keyword nodes. Result: 61,332 of 62,072 titles matched, 369k keyword links, 32.8k distinct keywords. The graph has 1.43M edges.
- [x] Collections (`belongs_to_collection`) stored for 6,774 titles. They are used in chunk 5 to collapse franchises.
- Finding: keywords are topical, not about taste.
  With keywords only, Cast Away gives deserted-island films (Crusoe, Man Friday), and Interstellar gives astronaut films (Passengers, but also Space Milkshake).
  The matches are on-topic but blind to quality, and they lean obscure.
  In the combined graph, people still carry about 66% of a title's weight, so director filmographies still win.
  Neither signal alone is enough. Chunk 4's co-ratings add the missing quality and taste signal, and chunk 7 tunes the weights between the three.
- Known: TMDB returns 404 for the details of tt15168124, so that title is retried on every run (2 calls). This is harmless.

## 4. MovieLens co-ratings (movies only)
- [ ] Download MovieLens 32M and join on `links.csv` IMDb ids
- [ ] Item-item similarity with shrinkage, keeping the top-k neighbors per movie

## 5. Scoring
- [ ] Mean-center ratings per profile, because ratings bunch up at 6-8 (only 1 of 106 is 3 or lower), so raw 1-3 exclusion almost never fires
- [ ] Personalized PageRank, seeded from watch history and ratings per profile
- [ ] A household blend for "both of us" movie night
- [ ] Franchise collapse and genre coverage
- [ ] "Why" explanations, put in the Stremio `description` field

## 6. Wire into Node
- [ ] `lib/refresh.js` runs the engine instead of the TMDB recommendation loop
- [ ] One Stremio catalog per profile, plus a household catalog

## 7. Eval
- [ ] Leave-one-out over each person's ratings and history: hit@k for graph vs. the TMDB baseline
- [ ] Tune edge weights against that metric

## Notes
- `recommend.js` currently reads `ratings.householdRatings()`, the mean rating across profiles.
  This is temporary until chunk 5.
- The rating API has no auth.
  Anyone on the LAN can rate.
