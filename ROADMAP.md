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
- [ ] Nodes: titles, people, genres
- [ ] Edge weights by role: director > writer, DP, composer > lead > supporting
- [ ] IDF hub penalty, so prolific people and broad genres do not connect everything. The biggest person hubs are composers (Morricone 162, Goldsmith 152, Zimmer 138).
- [ ] Normalize by title degree as well. `title.crew` collects every episode's directors and writers onto a series (Tatort has 677 writers, SNL 451), so long-running shows become mega-hubs.
- [ ] Store the graph as a scipy sparse matrix

## 3. TMDB enrichment
- [ ] Keywords for the filtered set (cached), added as keyword nodes
- [ ] Collections (`belongs_to_collection`), used to collapse franchises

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
