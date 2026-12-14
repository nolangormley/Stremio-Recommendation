# Roadmap: graph-based recommender

Goal: replace the TMDB `/recommendations` calls in `lib/recommend.js` with our own graph engine.
The engine uses cast, crew, keywords, and co-ratings.
The Node addon stays as the Stremio shell.
The Python engine (`engine/`, uv) does the heavy data work.

Each chunk is sized for about one evening.

## 0. Rating UI
- [x] Profiles per person in `ratings.json`
- [x] Quick-fire deck of the most-voted TMDB titles, with rate, haven't seen, skip, and undo
- [x] Separate "not interested" (an explicit negative) from "haven't seen" (no taste signal)
- [x] Phone-friendly `/rate` page, with keyboard shortcuts on desktop
- [x] Rate 100+ titles: ngormley (106)
- [ ] Rate 100+ titles: second profile
  Tiff's empty profile was removed on purpose (between 2026-11-02 05:07 and 18:12; confirmed 2026-11-06). There is one profile and no household rows until a second profile is added.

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
- [x] Download MovieLens 32M and join on `links.csv` IMDb ids. 26M ratings, with each user capped to their 500 most recent ratings.
- [x] Item-item adjusted cosine (user-mean-centered) with shrinkage, keeping the top 50 neighbors per movie. Result: 872k edges across 17,445 movies, built in about 75 s.
- [x] Blend into `similar()`. Each signal is scaled to its per-query maximum, then mixed 50/50 (`CORATING_MIX`).
- Result: Cast Away now gives Forrest Gump, The Green Mile, Catch Me If You Can, and Apollo 13 (The Polar Express falls to #6). Sicario now gives Prisoners, Wind River, Hell or High Water, and No Country.
- Bug fixed: DuckDB `lpad` truncates, so 7,067 MovieLens movies with 8-digit IMDb ids were dropped, or matched to the wrong title.
- Limits: the MovieLens data ends in Oct 2023 and has no series. Those titles use content features only.

## 5. Scoring
- [x] `notInterested` (511) is a strong negative seed (-1.5 SD). The old "unseen" judgements were split by hand: 511 not interested, 1,084 haven't seen. "Haven't seen" stays neutral.
- [x] Ratings are mean-centered per profile, in standard deviations, so the 6-8 bunching still separates likes from dislikes.
- [x] Scoring: weighted neighbor aggregation (one hop of personalized PageRank), not full PPR. It keeps explanations exact. Multi-hop PPR can be a challenger in chunk 7.
- [x] Household blend: each member's scores are scaled to that member's max and then averaged. A title that any member judged is left out.
- [x] One title per TMDB collection. A franchise the profile already knows is scored at 0.5x.
- [x] "Because you liked" seeds for each pick (the text for the Stremio description is chunk 6).
- Fixed: scaling each seed to a max of 1 erased confidence, so weak links to sparsely credited documentaries got full-strength votes (Mindhunter -> Diego Maradona).
  Similarity is now on one absolute scale: feature cosine shrunk by shared-feature count, and co-ratings multiplied by a learned scale (median best co-rating 0.024 vs. feature 0.29) and blended only where both titles have co-rating data.
- First list for ngormley: Hotel Rwanda, Gerald's Game, Traffic, Gone Baby Gone, Blow, Coherence, Sling Blade.
  Series are weaker (no co-ratings): The Midnight Club is good, but some spin-offs get through (Breaking Bad minisodes, PLL: Original Sin).

## 6. Wire into Node
- [x] `lib/refresh.js` runs `engine catalog` with the watched list excluded, alongside the TMDB recommendations, not instead of them, so that both can be compared in Stremio.
- [x] One Stremio catalog per profile and kind ("Picks for <name>"), plus a household catalog for two or more profiles. The description says "Because you liked ...", and posters come from metahub.
- Bug fixed: Stremio stores titles played without being added to the library as `removed`/`temp`, and `isRecentlyWatched` dropped them.
  310 of 336 watched titles were invisible to the TMDB recommender, the Watch history tab, and the engine exclude list.
- Found: 251 watched titles are unrated, and they now show in the Watch history tab.
  18 watched titles are marked "haven't seen" or "not interested" (probably abandoned).
- Open: a new profile needs a server restart, and Stremio must reinstall the addon to see the new catalogs.

## 7. Eval
- [x] 5-fold cross-validation × 2-4 repeats over ngormley's 406 ratings and 514 "not interested" (`engine evaluate`).
- [x] Baselines: random, popularity, IMDb rating, and TMDB's recommendations from the same rated seeds (the addon's old rows).
- [x] Settings sweep, then a combined check. Tuned: CORATING_MIX 0.5 -> 0.25, NOT_INTERESTED_WEIGHT -1.5 -> -0.75, POPULARITY_PRIOR 0 -> 0.5.
  The popularity prior only reorders titles that have taste evidence.

| method | AUC | AUC, rated only | recall@100 |
|---|---|---|---|
| TMDB recs (old rows) | 0.59 | 0.50 | 0.10 |
| popularity | 0.60 | 0.48 | 0.69 |
| IMDb rating | 0.65 | 0.67 | 0.04 |
| engine, first guesses | 0.82 | 0.77 | 0.21 |
| engine, tuned | 0.85 | 0.77 | 0.28 |

- Findings: "haven't seen" as a weak negative hurts (0.82 -> 0.75), so it stays neutral. Watched-but-unrated as weak positives: no effect. A quality prior adds nothing beyond the IMDb >= 6 filter.
- Caveat: the held-out titles come from a popularity-biased deck, so recall partly measures popularity (popularity alone gets 0.69).
  The research notes suggest a fixed, uniformly random test set for unbiased measurement.

## 8. Feedback loop
- [x] Feedback tab, designed from the elicitation literature: 5 verdicts instead of 1-10, no scores or reasons shown, and 25% random exploration in the picks queue.
- [x] A fixed 60-title random test set per profile (holdout, never seeds), for measuring without popularity or selection bias.
- [x] Fixed: titles marked "haven't seen" were never recommended (they counted as judged). Seen or refused titles are excluded; "haven't seen" and "want" titles are recommendable.
- [x] Exploration and test-set sampling follow each profile's liked decades (`decade_weights()`, smoothed with 20 pseudo-titles). For ngormley this gives about x0.2 before 1980 and x0.4 for the 1980s; the new test set has 5 of 60 titles from before 1990 (17% before). The test set was reset on 2026-10-03 with 0 answers lost.
- [x] Try a release-year prior in the engine itself (from the same decade mix), and keep it only if the eval improves.
  Run 2026-11-05: rejected. `recommend.decade_prior()` is the log of `decade_weights()` over the whole pool (computed from the training judgements of each fold), added times `Params.decade` in `engine evaluate` only; production keeps `ERA_PRIOR` 2.0.
  ngormley, same data and folds, era 2.0 with decade 0 / 0.25 / 0.5 / 1 / 2: AUC 0.880 -> 0.879 / 0.878 / 0.875 / 0.866, rated only 0.792 -> 0.789-0.767, movies/series 0.873/0.911 -> 0.874-0.863/0.911-0.895, recall@100 0.341 -> 0.328 / 0.334 / 0.317 / 0.265, test set 0.688 -> 0.683 / 0.673 / 0.647 / 0.611.
  In place of the era prior (era 0): best at decade 0.5, AUC 0.876, recall 0.332, test set 0.646, all below era 2.0 alone. Era 1.0 with decade 0.5 ties on AUC (0.880) but loses recall and test set.
  The shared era prior already does the job: none of ngormley's 150 row picks is from before 1990 (the oldest is 1997). A per-profile mix may matter for Tiff once she has ratings; retry then with `--sweep` (it now includes `decade`).
- [x] Test set answered (2026-10-03): 23 yes, 35 not for me, 14 not sure, with 20 extra answers from a stale queue (still random titles).
  `engine evaluate --test-set`: popularity 0.73, TMDB recs 0.72, engine 0.65, but chance alone spans 0.37-0.63 at this size, so the methods cannot be told apart.
  On random, mostly unfamiliar titles, general appeal dominates; on familiar titles (cross-validation) the engine is far ahead (0.85 vs. 0.59). No settings changed.
- [x] Live A/B: each Feedback pick records `source` (engine or explore); `engine evaluate --picks` compares their "yes" rates. This is the main quality measure from now on.
- [ ] Revisit the popularity prior (0.5 -> 1.0) once the A/B has data; both offline evals lean slightly toward 1.0.
- [ ] After the test set is answered: add test-set AUC to `engine evaluate`, and tune VERDICT_WEIGHTS (want +0.5, loved +1.5, disliked -1.5 are guesses).
  Checked 2026-11-06: test-set AUC exists (`--test-set`). Outside the test set ngormley has 45 want, 14 pass, 10 maybe, 5 fine, 4 loved and 0 disliked verdicts; only want has enough to tune, and section 10 already swept it (1.0). Wait for about 30 loved and disliked answers.
- [ ] Optional, from the research: A-vs-B comparisons in the 6-8 pile, and a re-rate check on another day for a noise ceiling.

## 9. Live page
- [x] `/live`: who is watching, movie or show, genre, era, and runtime; then 3 picks with 👍 😐 👎 that retune at once (4-17 ms per request after the first).
- [x] Thumbs persist for one person (👍 = want, 👎 = pass at -0.25, "not tonight"); household sessions persist nothing.
- [x] Vibe (2026-10-09): `engine tmdb-text` + `engine vibes` tag each title with one or two mood words from the NRC emotion lexicon over its overview, tagline and reviews, z-scored against the corpus. Chips on cards, "Vibe:" in Stremio descriptions, and a filter on /live.
- Vibe quality (61k titles, 51% tagged): tense/dark/melancholy track plot words well (war, murder, prison, lost, accident); "twisty" is the noisiest. Reviews weigh 0.25 (their language is about the viewing, not the plot), z-scores scale with text length, and synopses under 20 tokens get no tag (one rare word would decide). Known misses: Schindler's List "feel-good" (save, lives), Hush "melancholy" (deaf). A word-count method on synopses tops out around here; TMDB's own mood keywords (2.8k titles) could override it.
- [x] TMDB mood keywords (suspenseful, intense, melancholy, amused...) override the lexicon where present (2.8k titles): Get Out is now tense, Sicario dark and tense. 53% of titles tagged.
- [x] Emotion rates as a similarity signal (2026-11-05): rejected. `vibes.tone_vectors()` gives each title a unit vector of z-scored rates over six emotions (anger, disgust, fear, joy, sadness, surprise; 58,028 of 62,073 titles, the rest zeros). `blended_similarity(tone_weight=w)` scales each similarity by 1 + w * cos(tone of both titles), so tone only reorders titles that are already linked (the Cast Away -> The Polar Express kind of mismatch).
  Same data and folds (ngormley), tone 0 -> 0.25 / 0.5 / 1.0: AUC 0.881 -> 0.881 / 0.879 / 0.873, rated only 0.790 -> 0.791 / 0.789 / 0.782, movies/series 0.874/0.912 -> 0.873/0.912 / 0.872/0.911 / 0.867/0.904, recall@100 0.340 -> 0.327 / 0.324 / 0.323. Test set 0.688 -> 0.686 / 0.698 / 0.699 (interval 0.56-0.81).
  Synopsis word counts are too noisy to beat what credits, keywords and co-ratings already carry. `TONE_WEIGHT` stays 0; `Params.tone` keeps it in `engine evaluate --sweep`.
- [x] Phone layout of the pick cards (2026-11-12): at 390x664 each card was 443-451 px tall, with the text in a 212 px column next to the poster and empty space under the poster; only the first card fit, and its reactions sat at the bottom edge. Now, up to 640px, the poster (5rem) sits next to the title, year and synopsis only, and the reason, links and reactions use the full card width (CSS grid with `display: contents` on the body, `live.css`). Cards are 315-344 px, the page 1,656 -> 1,332 px, and the first card with its reactions fits above the fold. Layout only, so no eval.
- [x] Answered titles no longer fill the first screen (2026-11-14; answer of 2026-11-13: "Better /live picks"). A 👍 saves "want" and a 👎 saves "pass", both stay recommendable, and a want is its own seed, so they scored at the top: with no filters, 8 of the first 9 cards were titles ngormley had answered before (6 want, 2 pass), and the 5 titles passed that morning were back in the first 20.
  Now (`engine/src/engine/live_marks.py`): a passed title stays away for 14 days (`PASS_COOLDOWN_DAYS`), and want-list titles get one card per screen (`WANT_CARDS`), first, with "On your want list" in its reason line. That card walks through the 5 best matching wants, one per day (`WANT_ROTATION`, a day starts at 04:00); when it is answered, the next want takes its place. The other cards are titles without a want or pass.
  ngormley, 8 filter sets, first 9 cards: 0-6 wants and 0-2 passes before, 1 want and no pass after, in every set. No filters: Free Solo, Before I Wake (passed), Pearl -> Pluribus (want), Get Out, Million Dollar Baby. The blend scores, the Stremio rows and `engine evaluate` do not use these rules, so no eval. The 14 days and the single card are first guesses.
  Seen on the way: the "feel-good" vibe filter gives Pearl, Mystic River, Euphoria and The Ritual first. The lexicon tags are too noisy for a filter; a next chunk.
- [x] Mood tags from a model, not the lexicon (2026-11-14; the next chunk named above). Measured against TMDB's human mood keywords (3,201 titles): the lexicon's scores rank them with AUC 0.59 tense, 0.55 melancholy, 0.62 dark, 0.57 feel-good, 0.52 twisty, so it is near chance. Two of the four bad "feel-good" examples were human keywords, not the lexicon: "amused", "playful" and "whimsical" on horror films (Pearl, The Ritual, It: Chapter Two) are about the viewer.
  Now (`engine/src/engine/vibe_model.py`): one logistic regression per tag, trained on the human-tagged titles, with the IMDb genres, the kind and 2,357 plot keywords as features (no text, no mood or tone keywords). Held-out AUC (5 folds): 0.77 tense, 0.72 melancholy, 0.77 dark, 0.85 feel-good, 0.72 twisty. Genres alone give 0.76 / 0.71 / 0.71 / 0.84 / 0.72; the lexicon scores add nothing on top.
  Tag rule (`vibes.choose_tags()`): the model gives a tag from 2.0 times the usual odds (`MODEL_MIN_ODDS`), and to at most 15% of the pool (`MAX_TAG_SHARE`; without it "feel-good" was 20,759 titles, close to "comedy"). A human keyword stays, unless the model gives it under half the usual odds (`HUMAN_MIN_ODDS`; 251 of 3,693 human tags go). Two tags at most.
  Pool: 29,717 of 62,073 titles tagged (before 32,425); feel-good 11,415 -> 10,429, tense 10,125 -> 9,751, melancholy 9,433 -> 8,004, twisty 9,534 -> 3,308, dark 7,941 -> 2,221; 21,133 titles keep their tags. Pearl feel-good -> tense, dark; The Ritual feel-good -> twisty, tense; Mystic River melancholy, feel-good -> tense; Euphoria feel-good -> none; Schindler's List feel-good -> melancholy.
  ngormley on /live, "feel-good" movies, first 9: before Exposed, Nyad, Going Clear, Traffic, The Ritual, Catch Me If You Can, Hell or High Water, The Secret Life of Walter Mitty, The Blind Side; after Safety Not Guaranteed, Nomadland, Captain Fantastic, Almost Famous, In Bruges, 3 Idiots, The Ladykillers, Love Actually, The Secret Life of Walter Mitty. Series: before Hell's Kitchen, New Amsterdam, Mr Inbetween, Big Little Lies, True Blood; after Nitro Circus, Tenacious D, Mythic Quest, Review, Scrubs.
  The tags only filter /live and label cards and Stremio descriptions; the scores do not read them (the lexicon rates behind `TONE_WEIGHT` 0 are the same), so the eval cannot move. Run after the rebuild: AUC 0.881, rated only 0.783, movies/series 0.874/0.904, recall@100 0.326.
  Left: human keywords that the genres do not contradict stay (Nomadland, In Bruges and Barry are "feel-good"); "twisty" and "melancholy" have the weakest models (0.72). `engine vibes` prints the held-out numbers.
- [x] Clashing mood tags (2026-11-15): 57 titles had "feel-good" with "tense" or "dark", 56 of them from human keywords ("amused" on Die Hard, Justified and It: Welcome to Derry), so the "feel-good" filter on /live gave them.
  Now (`vibes.without_clashes()`, `CLASHES`): when a title has "feel-good" with "tense" or "dark" and the model supports only one side (odds of 1.0 or more against less), the other tag goes. 46 titles change: "feel-good" goes from 22 (Die Hard, Justified, Sinners, Super 8, It: Welcome to Derry, Thelma & Louise), "tense" from 19 and "dark" from 5 (Barry, Super Troopers, Charlie's Angels keep "feel-good").
  "feel-good" with "melancholy" stays (bittersweet: Anne with an E, The Marvelous Mrs. Maisel). As a clash it changed 140 titles and took "feel-good" from The Greatest Showman, Footloose and Chocolat, because the "melancholy" model leans on Drama; not adopted.
  Tags only, the scores do not read them. Eval after the rebuild, same as before: AUC 0.881, rated only 0.783, movies/series 0.874/0.904, recall@100 0.326.
- [ ] A vibe-aware "because" line (the chips already show the vibe; low value until asked).
- [x] Phone layout of the questions (2026-11-11): at 390x664 the page was 1,498 px tall and "Show me something" sat at y=1353, two screens down, under 26 genre chips. Now the 12 common genres show, with a "More genres (15)" chip for the rest (`public/genres.js`; a selected rare genre stays visible), and on screens up to 640px the button sticks to the bottom edge. Layout only, so no eval.
- [x] The "because" line names the link (2026-10-29): "Because you liked Ouija: Origin of Evil (director Mike Flanagan), ...". `graph.link_phrase()` takes the largest single part of the seed-to-pick similarity: one shared person or keyword, the co-ratings ("liked by its fans"), or the TMDB link ("often recommended together"). Genres are never named. It shows in Stremio descriptions and on /live cards.
  ngormley, top 50 per kind: movies 14 director, 32 co-ratings, 4 TMDB; series 41 director, 1 writer, 7 TMDB, 1 co-ratings. Keywords never win alone. Text only, so no eval.
- [x] The "because" line does not say "liked" for want-list titles (2026-11-16). A want is a positive seed (+1.0), and the line named it as liked: "Because you liked Meru" on Free Solo, when ngormley has seen neither. With 74 wants, 34 of the 50 movie picks, 23 of 50 series and 23 of 50 drop-in picks named a want; it was the first seed of 17, 6 and 12.
  Now (`engine/src/engine/reasons.py`): the line names seeds of one sort, the sort of the strongest seed. Strongest is a want: only wants, and the text is "Because you want to watch Meru (director Jimmy Chin), The Dawn Wall, The Rescue" (`becauseWanted`; 14 movie, 6 series and 12 drop-in picks). Strongest is a seen title: the wants are left out (Get Out: "Everything Everywhere All at Once, The Menu, Gone Girl" -> "..., The Cabin in the Woods"). Stremio descriptions and /live cards.
  A first try named seen seeds whenever a pick had one; it gave weak reasons (Free Solo: "Because you liked Tickled (liked by its fans)"; Ramsay's Kitchen Nightmares USA: "The Menu (also about food)"), so it was not adopted.
  A want that is in the Stremio watched list counts as seen (1 title: Spotlight, watched but not rated). Text only: the 150 row picks and the seed rows have the same titles in the same order, so no eval.
- [ ] Session reactions (+-0.6 at the nearest neighbor) and the pass weight are guesses; tune them once there is usage data.

## 10. Learning the weights (2026-10-09)
- [x] Person features split by role (`director:nm...`), so that role weights can be learned. Same accuracy as before (0.834 vs. 0.837).
- [x] `engine fit`: pairwise-logistic fit of per-type multipliers, co-rating weight, and popularity prior, with nested CV. Within a kind the fit is flat (the ranking there is already ~0.87); it helps across kinds and on the test set. Adopted: director 3.5x, writer 3.2x, keyword 3.0x, actor 1.8x, crew ~1x, co-ratings 0.18, popularity 2.36.
- [x] Completion signal from the Stremio history: finished movie / engaged show = +0.5, abandoned = -0.75, misclicks ignored. AUC 0.828 -> 0.834; small because most watched titles are already rated.
- [x] Rows re-ranked for diversity (maximal marginal relevance). Interleaving by top reason was not enough: three Flanagan films each cited a different Flanagan show.
- [x] Era prior (0 before 1985, 1 from 2000): the first change that improves ranking within a kind. Sweep alone: AUC 0.849 -> 0.860, movies 0.866 -> 0.877, series 0.874 -> 0.890, liked-vs-let-down 0.756 -> 0.770.
- [x] Spin-offs named "<judged title>: ..." are scored at 0.5x like known franchises (Breaking Bad: Original Minisodes). A runtime floor was rejected: it would drop Over the Garden Wall and The Eric Andre Show.
- [x] TMDB's own recommendations as a similarity signal: 1.09M links over 61k titles (12.5k series), the first behavioral signal that covers TV. Weight 0.1 (swept with neighbors recomputed): AUC 0.860 -> 0.867, series 0.890 -> 0.894, recall 0.324 -> 0.330; heavier weights cost recall.
- [x] Adopted after an end-to-end comparison: era 2.0 and TMDB 0.1 on top of the fitted type weights (the "conservative" set). The fully fitted set (popularity 3.2, TMDB 0.22) scored the same within noise but lost recall and liked-vs-let-down.
- Session result, same data and folds: AUC 0.834 -> 0.867, movies 0.867 -> 0.880, series 0.867 -> 0.894, recall 0.298 -> 0.330.
- [x] Per-kind eval shows series at 0.87, same as movies, so the "shows are weak" belief was wrong for ranking; the weak part was spin-offs, now penalized.
- [x] "Want" seeds weigh 1.0 (swept: monotone gains up to 1.5, kept below "loved"). The live page's picks use MMR too, and a replacement card is kept different from the cards on screen.
- [x] Two-hop propagation (the personalized PageRank challenger): rejected. At alpha 0.25 it trades liked-vs-let-down (0.775 -> 0.766) and series (0.900 -> 0.883) for recall (0.340 -> 0.369); at alpha 1.0 series falls to 0.79. It smooths toward hubs.
- [x] Neighbors per seed 100 -> 300 (swept under the new weights: AUC 0.870 -> 0.878, liked-vs-let-down 0.773 -> 0.783, series 0.895 -> 0.904; flat beyond 300). "Not interested" -0.75 and shrinkage 2.0 re-confirmed.
- Production config at the end of the session, same data and folds as its start: AUC 0.834 -> 0.878, movies 0.867 -> 0.891, series 0.867 -> 0.904, liked-vs-let-down 0.765 -> 0.783, recall@100 0.298 -> 0.312. Test set 0.59 -> 0.68 (popularity 0.73, within noise).

## 11. Worker loop (from 2026-10-28)
A scheduled Claude run picks up one chunk at a time, deploys it to winnie, and logs it on the Picks Lab page (https://claude.ai/artifact/5NHDVwrEAgvG42V32QKB15).
- [x] Questions card on `/rate`: open questions from `.cache/questions.json` on winnie, answered with one tap or a short text, stored back in the same file. The worker reads answers from here and from Picks Lab.
  Done 2026-10-28: `lib/questions.js`, `GET /api/questions`, `POST /api/questions/:id/answer`, `public/questions.js`. An answer is an option, a text, or both; it is tagged with the selected profile.
- [x] The questions inbox is on `/live` too (2026-11-16). The two open questions were about /live, but only /rate showed them, and since the first was asked (2026-11-14) all 11 of ngormley's answers were /live thumbs (5 want, 6 pass), none from /rate; both questions are still open.
  Now `/live` has the same inbox button above the filters (it stays while the picks show) and the same dialog. The inbox styles moved from `rate.css` to `app.css`; a failed send shows its error in the question card, because the status line is behind the dialog. An answer is tagged with the single /live member (nobody for a household session). Page only, so no eval.
- [x] Screenshot step: the worker captures `/rate` and `/live` after each deploy for the run log.
  Done 2026-11-10: the worker opens the page in the built-in browser at a phone size and uploads the PNG to Picks Lab when a run changes something visible.
- [x] Priority from 2026-10-30: do section 13 (user requests; 13c reality TV is the most wanted) before any other unchecked item, the screenshot step included.
  Done 2026-11-11: all of section 13 is checked except the hide setting, which the user said is not needed (warn only).

## 12. Repetition and the rating flow (answers of 2026-10-28)
The first worker question ("what bugs you most?") got two answers: "picks feel repetitive" (Picks Lab) and "rating flow is tedious" (/rate).
- [x] Hub damping (`HUB_DAMPING` 1.0): a seed whose neighborhood mass is above the profile median has its pull scaled by median / mass. Long network series are hubs (House, Law & Order, ER: mass about 50 vs. a series median of 24), and House was a reason for 26 of 50 series picks. Now 16; the movie row changes 11 of 50 titles.
  An uncapped version (it also boosted sparse seeds) cut House to 8 but pushed The Dudesons Movie and Jackass up the movie row, so the factor is capped at 1.
  Damping alone costs recall (popular hubs lose pull), so POPULARITY_PRIOR goes 2.363 -> 3.0. Same data and folds: AUC 0.870 -> 0.884, movies 0.882 -> 0.888, series 0.890 -> 0.895, recall@100 0.293 -> 0.294, rated-only 0.797 -> 0.792 (noise ±0.06). Test set 0.673 -> 0.687 (interval 0.56-0.80). A quality prior (q=1-2) adds about +0.03 recall on top; not adopted, since production has no quality prior yet.
- [x] Rating flow (2026-10-29): watched titles first in Quick-fire.
  Measured: ngormley had judged the whole deck (1,993 of 1,993 cards), so Quick-fire was empty, and 53% of all deck taps were "haven't seen" (1,062 vs. 381 ratings).
  The share of ratings falls with depth: 43% in the top 200 movies, 12% at 800-1000; for series 26% -> 5%. Pre-1990 is only 6% of the pool (118 cards), so it is not the problem.
  Meanwhile 146 watched titles (ngormley) and 388 (Tiff, shared history) waited in the Watch history tab, which has no overview and a small 1-10 row.
  Now the deck serves those first as full cards ("In your Stremio history", newest first, with "Barely watched" = dismiss), then the TMDB pool. No ranking code changed, so no eval.
- [x] Deck order after the history (2026-10-29): in the TMDB pool, titles that another profile has rated (a rating, or a loved/fine/disliked verdict) come first, in vote-count order, with a "Rated by <profile>" label.
  Tiff answered "we watch most things together", so a title ngormley has seen is the best sign that she has seen it too. That puts 257 movies and 127 series ahead of the rest of her pool.
  ngormley's own pool order: seen share falls with vote rank (movies 44% in the top 200 to 12% at 800-1000), so vote-count order stays as the fallback. Year adds little once rank is known.
  Not measured yet: Tiff has no judgements. Check her ratings per 100 taps after her first sessions. No ranking code changed, so no eval.
- [x] Day-to-day rotation of the Stremio rows (2026-11-01). The user confirmed "the same ones every day". `lib/rotation.js` reorders each engine row once a day (Gumbel top-k over the rank, temperature 8, seeded by row and day, day starts 04:00).
  Simulated: about 5 of the first 10 titles change per day, 3.7 of the engine top 5 stay on the first screen, and 0.6 titles from rank 25+ reach it. It only reorders the same 50 picks, so the ranking eval does not change.
  Not done: a picks pool that also changes (the 50 picks change only when ratings or the history change). Next if it still feels stale: show recent first-screen titles less (impression decay).
- [x] Episode directors damped on series (2026-10-30): `SERIES_DIRECTOR_WEIGHT` 0.5 scales the director edges of series rows before row normalization.
  Before, 41 of ngormley's top 50 series cited a director, mostly journeyman episode directors (Game of Thrones <- Breaking Bad via Michelle MacLaren and Michael Slovis; Lie to Me and Third Watch <- House). Now 6.
  Same data and folds (no history): AUC 0.882 -> 0.883, movies 0.885 -> 0.883, series 0.897 -> 0.903, rated-only 0.793 -> 0.794, recall@100 0.276 -> 0.296. Test set 0.694 -> 0.684 (interval 0.56-0.80). 0.3 and 0.15 give the same AUC and no more recall.
  The series row changes 22 of 50 titles (in: Chernobyl via Craig Mazin, Succession, Adolescence, Narcos, Dopesick; out: Third Watch, Suits, The Blacklist, Mythic Quest). The movie row changes 2.
  Watch: a few network procedurals came in through House writers (Grey's Anatomy, Chicago Med, New Amsterdam). The "because" line now often names a staff writer (Better Call Saul -> Pluribus "writer Gordon Smith"), not the creator; naming the creator is a next chunk.
- [x] Name the creator in the "because" line (2026-11-04): a `creators` table (6,354 rows, 4,279 of 12,898 series) from IMDb writer credits with the job "creator", "created by", "created for television by", "series created by" or "series creator". Two series with a shared creator always get "creator <name>" (up to two names); otherwise the strongest link wins as before.
  Before, ngormley's series rows named a writer 35 times of 100 picks and the "because" series rows 189 times. Now 39 lines changed, among them Pluribus "writer Gordon Smith" -> "creator Vince Gilligan", Feud "writer Tim Minear" -> "creator Ryan Murphy", Pose -> "creators Brad Falchuk and Ryan Murphy", FBI "often recommended together" -> "creator Dick Wolf". The rows are identical (0 id changes), so no eval.
  Not done: a creator of only one of the two titles (Vince Gilligan wrote for The X-Files) still shows as "writer"; IMDb lists creators only for the top-billed people, so two thirds of series have none.
- [x] A creator of only one of the two series (2026-11-06): a shared person who created the seed reads "creator <name>" (any role on the pick), and one who created only the pick reads "<name>, who created this show". Both count as a preferred link, so they replace an opaque one at `NAMED_LINK_SHARE`.
  ngormley, same data: 39 of 1,550 lines changed, writer lines 207 -> 172, opaque lines 652 -> 650. Examples: Flight of the Conchords -> What We Do in the Shadows "creator Jemaine Clement"; Fleabag -> Crashing "Phoebe Waller-Bridge, who created this show"; Jury Duty Presents -> The Office "creator Gene Stupnitsky"; Boardwalk Empire "often recommended together" -> "Terence Winter, who created this show". Rows identical (0 id changes), so no eval.

## 13. Household requests (2026-10-30)
Both come from the user directly. No LLM or AI API in either; classic data and rules only.

### 13a. Content warnings (sexual assault first)
Tiff usually does not want movies that depict rape. The user wants to see this at a glance for any title, also outside the picks.
- Existing data: TMDB keywords flag 761 movies and 91 series (`rape`, `sexual assault`, `sexual abuse`, `sexual violence`, `attempted rape`, `gang rape`, `rape and revenge`, `child sexual abuse`, ...; exclude `grape`, `drape`, `scrape`). High precision, low recall: Irreversible, The Accused and Deliverance are flagged; A Clockwork Orange is not.
- Better source: Does The Dog Die (doesthedogdie.com), crowd yes/no votes per topic, including sexual assault on screen. It has a JSON API that needs a free account API key (`DDD_API_KEY` in `.env`; the user must create it). Cache every response; fetch lazily (titles that are shown) and in a slow background backfill, most-voted first, with backoff. Store per title: topic, yes votes, no votes, fetched_at.
- [x] `content_warnings` table: one row per title and topic, source (`tmdb_keyword` or `ddd`), and evidence (keyword, or vote counts). The keyword pass needs no key, so it ships first.
  Done 2026-11-02 (`engine/src/engine/content_warnings.py`, `engine warnings`): 843 titles flagged (752 movies, 91 series) by a whole-word "rape" match plus an explicit keyword set (sexual assault, sexual abuse, child molestation, ...). Irreversible, The Accused, Deliverance and 13 Reasons Why are flagged; A Clockwork Orange, Game of Thrones and The Shawshank Redemption are not (low recall, as expected).
- [x] Show it: a warning chip on `/live` cards and in the deck, and a "Warning: sexual assault" line in the Stremio description, with the source ("12 of 13 DDD voters"; "TMDB keyword: rape and revenge").
  Done 2026-11-02 except the deck: the picks JSON carries `warnings`; the Stremio description starts with "Warning: sexual assault (TMDB keyword: ...)."; `/live` and Feedback cards show a red "⚠ sexual assault" chip (the source is the tooltip). No ranking change, so no eval.
  Flagged in the rows at deploy: ngormley movies 3 of 50 (Spotlight, Memories of Murder, Mystic River), series 3 (When They See Us, Big Little Lies, Bag of Bones); household movies 4, series 3. Not done: the Quick-fire deck (its cards come from TMDB, not the engine catalog).
  Deck done 2026-11-04: the picks file now carries `warnings` for every flagged title in the engine pool (843), not only the picks, and `/api/deck` adds them to each card (`withWarnings()` in `lib/engine.js`), so the deck needs no extra TMDB calls. In the deck pool: 14 of 997 movies (The Revenant, American History X, Gran Torino, Spotlight, Mystic River) and 15 of 996 series (13 Reasons Why, Law & Order: SVU, The Handmaid's Tale, Baby Reindeer). A deck title outside the engine pool gets no chip; `/check` covers those. The rows are unchanged (same ids), so no eval.
- [ ] Per-profile setting: warn (default) or hide. Hide applies to that profile's catalogs and to any household blend that includes the profile. Ask the user which default Tiff wants before turning hide on.
  Answered 2026-11-01: warn only, for Tiff too. The warn path ships first; hide is not needed now.
- [x] Lookup page `/check`: search any title by name and show its warnings, also titles outside the engine's pool (DDD search by name). This is the "easily see it for any movie" part.
  Done 2026-11-03 with TMDB keywords (no DDD key yet): `/check` searches TMDB by name (movies and series, any year), fetches each result's keywords, and flags it with the engine's rules, now in one file (`content_warning_rules.json`) that Python and Node both read. Linked from /rate and /live. No ranking change, so no eval.
  Smoke test: The Accused (1988) and 13 Reasons Why are flagged; A Clockwork Orange is not (26 keywords, none match), and Toddlers & Tiaras has no keywords ("unknown"). The page says that no flag is not a promise. DDD votes go into the same result card once the key exists.
- [x] DDD client once the key exists. Until then, ask for the key on Picks Lab and keep the keyword pass live.
  Done 2026-11-06 on branch `ddd` (`engine/src/engine/ddd.py`, `engine ddd`, `engine ddd-fetch`, `lib/ddd.js`, `lib/poster.js`, `public/emblems.js`). The API allows 30 requests per minute and only 5,000 per month; a title costs 2 requests (IMDb lookup, then votes; 1 when it has no ratings). DDD has one topic for this: 182 "someone is sexually assaulted" (assault or harassment), with severity votes Implied / Groping / Explicit; there is no separate "raped on screen" topic any more.
  Three levels and emblems: `rape` (red octagon, Explicit), `sexual_assault` (orange triangle, Groping or no severity votes), `implied` (yellow dashed circle, Implied or mentioned). Vote rule: flagged with yes >= 2 and yes >= no (a tie warns), at the most severe level with at least a third of the severity votes; clear with no >= 2 and no > yes, which removes a TMDB keyword flag; otherwise the TMDB keywords decide (a keyword naming rape gives `rape`, others `sexual_assault`).
  Changed 2026-11-06: a severity level also needs at least 5 votes of its own (`severity_min_votes`), else `sexual_assault`. The Exorcist (2016 series) was `rape` on 2 Explicit votes of 3; the user says it has no rape. This also moves The Good Wife, The Night Of, Dopesick, Boardwalk Empire and Crash to `sexual_assault`. Open: Pluribus is `rape` on 23 Explicit votes, and the user says it has no rape either; DDD "Explicit" means shown on screen, not rape.
  Done 2026-11-06 (user chose both fixes): `rape` now needs a TMDB keyword that names rape, confirmed by DDD when it has votes (DDD Explicit and Groping give `sexual_assault`, Implied gives `implied`). Pluribus, Game of Thrones and A Clockwork Orange (no rape keyword) are now `sexual_assault`; The Accused stays `rape`. Household labels override everything: a "Warning label" select on the detail panel and /check (`POST /api/warnings`, `.cache/warning-overrides.json`), shown at once in the pages and the Stremio posters.
  Shown on /live, the deck, the Feedback tab, the detail panel and /check (emblem with "11 of 12 DDD voters", votes and a link to the DDD page; /check looks up uncached titles in a second request). In Stremio, a flagged title's poster comes through `/poster/<level>/<id>.jpg` with the emblem and level name drawn on the metahub poster (RPDB style, `sharp`), and the description starts with "Warning: rape or explicit sexual assault (11 of 12 DDD voters; ...)". A daily backfill (70 titles, titles in the rows first, then most IMDb votes) runs from `index.js`. No ranking change, so no eval.
  Key: `DDD_API_KEY` in `~/apps/stremio_fork/.env` only (local runs: `uv run --env-file ~/apps/stremio_fork/.env engine ddd ...`).
  Test backfill (60 titles, 116 requests, worktree database): 56 had votes; 30 flagged by DDD (12 rape: Game of Thrones, Euphoria, A Clockwork Orange, The Accused, Killing Eve; 4 sexual assault: The Witch, Good Time; 14 implied: Gone Girl, Get Out, Spotlight, Mystic River), and DDD voters cleared 3 TMDB keyword flags. A full pool backfill (62,071 titles) would take about 2.5 years at the quota; the 6,000 most-voted titles take about 3 months.
  Answered 2026-11-06: DDD wins. A DDD clear (no >= 2 and no > yes) removes a TMDB keyword flag; keep this rule.
- [x] Unconsenting Media (unconsentingmedia.org) as the first source, through the household's mirror API (`UCM_API_URL`, `UCM_API_KEY` in `~/apps/stremio_fork/.env`). Each entry is written by hand and says whether a rape is on screen, off screen, attempted or only mentioned, so it fixes the DDD "Explicit is not rape" problem without the TMDB keyword patch.
  Done 2026-11-07 (`engine/src/engine/ucm.py`, `engine ucm`, `lib/ucm.js`, `lib/warningSources.js`). Precedence: household label > Unconsenting Media > DDD > TMDB keywords. Mapping (in `content_warning_rules.json`): rape on screen -> `rape`; attempted rape or child sexual abuse -> `sexual_assault`; rape off screen or mentioned -> `implied`; `no_rape` alone clears. Harassment, incest or an adult-teen relationship alone does not decide (harassment alone was 1,508 of the 3,956 `sexual_assault` flags, for example Good Will Hunting and Suits). A weekly bulk download (about 270 requests at the 20 per minute limit) replaces per-title lookups: per-title `/v1/imdb/{tt}` calls for the 62k pool would take days. /check shows an Unconsenting Media line with a link. No ranking change, so no eval.
  Stremio settings (2026-11-07, user request): `/configure` offers one select per source (Unconsenting Media, DDD votes, TMDB keywords: Use or Ignore) and one per category (each Unconsenting Media flag, each DDD severity plus "too few severity votes", TMDB keyword naming rape, other TMDB keyword: Rape, Sexual assault, Implied or No warning), all defaulting to the rules above. "No warning" means that evidence does not decide, so the next source does; an ignored source is skipped, its clears too. To make this possible the engine now sends each title's TMDB keyword matches (`keywords`) instead of a resolved warning, and the addon resolves all three sources per request (`lib/warningSources.js`). The settings change only the Stremio rows; the pages use the defaults. A new choice needs a reinstall from the Configure page (Stremio keeps settings in the install URL).
  First sync (271 requests, about 25 min): 12,448 entries with an IMDb id, 10,511 of them in the pool. Warnings in the pool: 4,811 by Unconsenting Media (1,205 rape, 1,364 sexual assault, 2,242 implied), 41 by DDD, 465 by TMDB keywords. 4,046 pool titles are cleared by an entry; only 5 of them had a DDD or keyword flag (Pixels, Hot Pursuit). Spot checks: The Accused, Game of Thrones, A Clockwork Orange `rape`; Pluribus, Good Will Hunting, Gone Girl, Get Out `implied`; Shawshank `sexual_assault` (attempted); The Exorcist (2016 series) has harassment only, so DDD still decides (`sexual_assault`). Open: Spotlight is `sexual_assault` from the child sexual abuse flag, which does not say on or off screen; The Exorcist (1973) is `rape` (rape on screen). 53 entries are typed movie for a series (3 Body Problem), but the IMDb id matches, so they count.
- Later, only if asked: more DDD topics (the API has many).

### 13b. Drop-in vs. in-order series
The user's distinction: a drop-in show can be watched from any episode (Rick and Morty, It's Always Sunny, The Midnight Gospel); an in-order series makes little sense out of order (Breaking Bad, From). American Horror Story is in-order within a season (anthology).
- Signals already in the database: TMDB keywords (`sitcom` 723 series, `adult animation` 122, `sketch comedy` 96, `medical drama` 89, `police procedural` 78, `legal drama` 45 lean drop-in; `miniseries` 1,047 is in-order; `anthology` 153 is in-order per season). Episode runtime splits the six examples cleanly (22-23 min vs. 48-60 min). Genres help (Comedy and Animation vs. Drama, Thriller, Horror).
- Reality TV, talk shows, game shows, and most docuseries are drop-in too (Hoarders, My 600-lb Life, Cake Boss, MythBusters, Bar Rescue). Exception: competition and dating formats with a season arc (Survivor, Alone, Love Is Blind, Top Chef) are in-order per season, like an anthology. Use IMDb genres `Reality-TV`, `Talk-Show`, `Game-Show`, `Documentary` and TMDB keywords (`competition`, `reality competition`, `dating show`, `elimination`) to split them.
- [x] `series_format` per series: drop-in, in-order, or anthology (in-order per season), with a 0-1 score. Start with a transparent rule from the signals above; the six examples are the first test cases.
  Done 2026-11-02 (`engine/src/engine/formats.py`, `engine formats`): 5,776 drop-in, 6,759 in order, 363 anthology of 12,898 series. The six examples and MythBusters, Law & Order: SVU, Making a Murderer, Survivor, Hell's Kitchen, Kitchen Nightmares and Chernobyl are test cases.
  Known misses: serialized dramas with a procedural keyword (Damages, Nip/Tuck), serialized comedies (Only Murders in the Building, Dead to Me), episode anthologies (Black Mirror is drop-in in practice, but labeled anthology), nature miniseries (Planet Earth). The label deck below is the fix.
- [x] Labels: a quick deck on `/rate` that asks "can you drop into any episode?" for series the household has watched (three taps: drop-in, in order, not sure).
  Done 2026-11-02: the Drop-in tab (`public/formats.js`, `/api/formats`, `.cache/format-labels.json`, one label per show for the household). Shows come from the Stremio history (newest first), then series any profile has rated or seen. A label replaces the rule in the Stremio rows at the next rebuild; `engine formats` prints where the rule disagrees with the labels.
- [x] Fit a small logistic model on the signals once there are about 60 labels (the tab shows the count), and keep it only if it beats the rule on held-out labels.
  Done 2026-11-02 on 141 labels: the rule's signals plus start year (older network shows are episodic) and TV network type (broadcast, streaming, premium, unscripted cable, anime), with the weights shrunk toward the rule's. 10-fold cross-validation: 88.4% vs. 78.0% for the rule. `engine formats` refits it from the labels and uses it only while it beats the rule. Now 4,244 drop-in, 8,291 in order, 363 anthology.
- [x] Stremio rows (user, 2026-11-02): each profile and the household get three rows: movies, series (in order and anthology), and "Drop-in picks" (drop-in series). Same scores; the series candidates are only split, so no eval. ngormley's drop-in row starts with Kitchen Nightmares, The Good Doctor, Tenacious D, Love on the Spectrum, The Mentalist, Jon Benjamin Has a Van, How To with John Wilson.
- [x] Use it on `/live`: a format filter (drop-in "put something on" vs. "start something new").
  Done 2026-11-02: "Drop-in show" is a fourth answer to "Movie or show?" (Any, Movie, Show, Drop-in show). The live engine applies the Drop-in tab labels and reloads them when they change.
- [x] A format chip on /live cards (2026-11-03): series cards show "Drop-in", "In order" or "In order per season" after any warning chip. The /live engine sends `format` per pick, with the Drop-in tab labels applied, so a household label shows at once. Movies get no chip. No ranking change, so no eval.
- Naming (decided 2026-10-30): the interface says "Drop-in" and "In order". Internal names: `drop_in`, `in_order`, `anthology`.

### 13c. Reality TV recommendations
The user watches a lot of junk reality TV ("old TLC shows") and never gets good picks for it.
Measured 2026-10-30: ngormley has judged 36 reality titles and liked many (Nightwatch 9, Viva la Bam 9, Hoarders 8, My 600-lb Life 8, MythBusters 8; "want" on Kitchen Nightmares, Hell's Kitchen, Pawn Stars, Rob & Big). The engine blocks this kind of show in two places:
- The IMDb rating floor (`MIN_AVG_RATING` 6.0) removes 164 of the 587 reality series in the pool, and exactly the TLC core: Toddlers & Tiaras 1.8, Here Comes Honey Boo Boo 2.6, Jersey Shore 4.0, Jon & Kate Plus 8 4.5, Sister Wives 4.6, Say Yes to the Dress 5.7, My Strange Addiction 5.7. IMDb voters hate-rate reality TV, so the absolute rating says little about whether this household enjoys it.
- The 1,000-vote ingest floor leaves out 19 Kids and Counting, Extreme Couponing, Trading Spaces, and others. Reality TV gets few IMDb votes.
- Other suspects to measure: the popularity prior (3.0) pushes low-vote shows down; `EXPLORE_MIN_VOTES` 10,000 keeps almost all reality TV out of exploration; reality shows have thin credits (no real directors or writers), so the graph has few person edges for them.
- [x] Replace the hard IMDb floor everywhere, not only for reality TV (user, 2026-10-30: "some of my favorite movies and shows have terrible reviews"). Measured: 14 of ngormley's 197 liked or wanted titles (7%) are under 6.0 (The Last Airbender 3.9, Exposed 4.4, xXx: Return of Xander Cage 5.2, The Counselor 5.4, Blackhat 5.5, Jennifer's Body 5.6), while the floor hides 16,954 of 49,175 movies (34%) and 1,224 of 12,898 series.
  Compare on the same folds: (a) no floor, (b) floor only where the profile has no taste evidence, (c) a soft rating prior fitted by `engine fit` (genre-relative: the rating's percentile within the title's main genre), (d) the current 6.0 floor. Also look at the top 50 of each row by eye for obvious garbage, and count reality titles in the series row. Adopt the best of (a)-(c) if AUC and recall hold; keep a low safety floor (for example 3.0) only if the rows show garbage without one.
  Done 2026-10-30: (c) adopted, with no floor. `GENRE_QUALITY_PRIOR` 1.0 times `genre_quality` (the IMDb rating as a percentile within each of the title's genres and kind, averaged), and `MIN_AVG_RATING` removed from `recommend` and `/live`.
  The earlier eval never modeled the floor; `Params.floor` now ranks floored titles last. Same data and folds (ngormley):

  | config | AUC | rated only | movies/series | recall@100 | test set |
  |---|---|---|---|---|---|
  | (d) floor 6.0 (production before) | 0.855 | 0.766 | 0.824/0.908 | 0.325 | 0.588 |
  | (a) no floor | 0.887 | 0.793 | 0.886/0.904 | 0.299 | 0.684 |
  | floor 3.0 / 5.0 | 0.888 / 0.890 | 0.793 / 0.794 | 0.886-0.889/0.906 | 0.299 / 0.303 | 0.689 / 0.683 |
  | (c) no floor, genre quality 1.0 (adopted) | 0.892 | 0.794 | 0.887/0.913 | 0.364 | 0.697 |
  | genre quality 0.5 / 2.0 | 0.890 / 0.890 | 0.794 / 0.791 | 0.886-0.881/0.910-0.912 | 0.349 / 0.388 | 0.701 / 0.692 |

  (b) equals (a) for the rows: every pick already needs taste evidence. Floor 3.0 on top of (c) gives the same rows, so there is no safety floor.
  Rows by eye: no garbage. Movies change 4 of 50 (in: I Saw the TV Glow 5.8, Absentia 5.8, Lion, Blood Diamond); series 12 of 50 (in: True Detective, Boardwalk Empire, Homeland, Love on the Spectrum Australia, Bag of Bones 5.7; out: Grey's Anatomy, Chicago Med, Riverdale, Hotel Hell, Doctor Odyssey).
  Reality titles in the series row: 3 before and after. The floor was not what kept the TLC core out of the row; thin graph links are (next: the ingest vote floor and TV networks).
- [x] Lower the ingest vote floor for `Reality-TV` series (for example 200), re-run ingest, graph, TMDB keywords and recommendations for the new titles, then eval.
  Code done 2026-11-01 (`--unscripted-min-votes` 200 for series in `UNSCRIPTED_GENRES`; Documentary is needed too, since Hoarding: Buried Alive and Extreme Couponing are tagged Documentary only). It adds 4,164 series (1,446 Reality-TV, 2,109 Documentary) to the 12.9k. Not run yet: ingest, `engine tmdb`, `tmdb-recs`, `tmdb-text`, `vibes`, `graph`, then eval. Note: 19 Kids and Counting is not in the IMDb files under that name.
  Run 2026-11-01: rejected for now. Ingest gave 66,237 titles; TMDB keywords, recs and text were fetched for the 4,165 new series. Same ratings, before -> after: AUC 0.883 -> 0.880, rated only 0.795 -> 0.787, movies/series 0.876/0.920 -> 0.875/0.914, recall@100 0.342 -> 0.313 (noise about ±0.03-0.06).
  No new low-vote show reached the series row; unscripted titles in it fell 8 -> 5 (Cold Case Files, The Predator of Seville, John of God out; This Is Us, Black Bird, Boardwalk Empire in). The new shows have thin links (few credits, few TMDB recs) and the popularity prior (3.0) pushes them down, so they only add competition.
  Production keeps the 1,000-vote pool. The expanded database is kept on winnie as `engine/data/engine.duckdb.unscripted` (git-ignored) for the networks chunk; retry the floor together with `network:<id>` features. `engine ingest` keeps the 1,000 floor by default; pass `--unscripted-min-votes 200` to rebuild the expanded pool.
- [x] TV networks as graph features: TMDB TV details list each show's networks (TLC, Bravo, A&E, Discovery, MTV). "An old TLC show" is mostly a network-and-era taste, which the graph cannot see now. Fetch networks for all series (cached, resumable like `engine tmdb`), add `network:<id>` features with a fitted weight, and eval.
  Run 2026-11-02: rejected for now; the code stays as an opt-in experiment (`engine tmdb-networks`, `engine graph --networks`). `tmdb_networks` has 16.5k rows for 12.3k series (1,151 networks; Netflix 1,591, BBC One 536 ... TLC only 38 in the 1,000-vote pool).
  Production pool, same data and folds, no networks -> network type weight 0.5 / 1 / 2 / 3: AUC 0.883 -> 0.882 / 0.883 / 0.883 / 0.883, rated only 0.795 -> 0.794-0.796, movies/series 0.876/0.920 -> 0.876/0.919-0.922, recall@100 0.342 -> 0.336 / 0.336 / 0.326 / 0.317. At 1.0 no "also on" link wins in any row; the drop-in row loses reality shows (Dirty Jobs, Life Below Zero out; Heartstopper, Drive to Survive in).
  Expanded pool (`engine.duckdb.unscripted`, 200-vote floor for unscripted series, now with networks and `series_format`), weight 1 / 3 / 6: AUC 0.881, rated only 0.789-0.791, recall 0.323 / 0.304 / 0.271. At 3 the drop-in row has 25 unscripted titles of 50 (19 in production), 17 by a network link, but the links are often a streamer ("Flavours of Romania <- Love on the Spectrum, also on Netflix"); a few are the intended kind ("The First 48 Presents <- Beyond Scared Straight, also on A&E").
  Next to try: network IDF over series only (now over all titles, so Netflix still looks rare), and leave out the big streamers (Netflix, Prime Video, Hulu, Disney+) as features, then retry on the expanded pool.
  Run 2026-11-03: network IDF now counts series only, and streamers and syndication (`GENERIC_NETWORK_IDS`: Netflix, Prime Video, Hulu, Disney+, Apple TV, Max, Peacock, Paramount+, YouTube) are not features. Still opt-in; production unchanged.
  Production pool, same data and folds, no networks -> network weight 1 / 3 / 6: AUC 0.881 -> 0.881 / 0.881 / 0.881, rated only 0.790 -> 0.790-0.791, movies/series 0.874/0.912 -> 0.873-0.874/0.911-0.913, recall@100 0.340 -> 0.337 / 0.337 / 0.334, test set 0.688 -> 0.688 (w3) / 0.681 (w6). The recall cost is now about a tenth of the 2026-11-02 run (0.342 -> 0.317 at 3).
  Expanded pool, weight 1 / 3 / 6: AUC 0.880 / 0.880 / 0.879, rated only 0.785, recall 0.316 / 0.313 / 0.307.
  Rows (production pool): no "also on Netflix" links are left. At 3 the drop-in row changes 6 of 50 (in: 60 Days In and Storage Wars, both "also on A&E" <- Beyond Scared Straight; out: Life Below Zero, Dirty Jobs, Instant Hotel, Queer Eye: Germany). At 6 it changes 9 (also Live PD, Shipping Wars, Departures via OLN <- Survivorman) and the series row gains The First 48. Unscripted titles in the drop-in row: 21 -> 17 (w3) / 19 (w6); the movie row does not change.
  Not adopted: offline it is a wash, and whether A&E-style picks beat the Discovery and Netflix ones they replace is a taste call. Asked on Picks Lab (q-2026-11-03-network-picks). If yes: set `TYPE_WEIGHTS["network"]`, build with `--networks` by default, and deploy the rebuilt `engine.duckdb`.
  Adopted 2026-11-06 (user: "Yes, turn it on"): `TYPE_WEIGHTS["network"]` 6.0, the weight whose rows the question described; `engine graph` adds networks by default (`--no-networks` leaves them out). Same data and folds, before -> after: AUC 0.888 -> 0.888, rated only 0.797 -> 0.798, movies/series 0.879/0.917 -> 0.879/0.920, recall@100 0.357 -> 0.357 (weight 3: 0.888, 0.797, 0.879/0.919, 0.353).
  ngormley rows: the drop-in row changes 10 of 50 (in: 60 Days In, Storage Wars, Live PD, Shipping Wars, all "also on A&E" <- Beyond Scared Straight; Departures "also on OLN" <- Survivorman; American Restoration, Rob Dyrdek's Fantasy Factory, Crashing; out: Dirty Jobs, Life Below Zero, Queer Eye: Germany, Instant Hotel, Blue Bloods, Cold Justice), the series row 4 (in: The First 48 "also on A&E", The Night Manager, Halt and Catch Fire, Bag of Bones; out: Peaky Blinders, The Diplomat, True Detective, Marianne), the movie row 1.
- [x] A "because" line that can name the network ("TLC, like Hoarders").
  Done 2026-11-06 with the network features: `links.link_phrase()` already names a network link, so the Stremio description and /live cards say "Beyond Scared Straight (also on A&E)". 6 of ngormley's 100 series picks carry one.
- Check after each step: reality titles in the series row, and the "yes" rate of reality picks in the Feedback A/B.

## 14. Fire TV app (user request, 2026-11-01)
The user wants the rating site as an Amazon Fire TV (Firestick) app, installed by sideloading an APK.
- [ ] Android TV wrapper: a small WebView app (Kotlin, `android/` folder) that opens `/rate` on winnie, with a leanback launcher banner so it shows on the Fire TV home screen. No Play Store; build a debug or self-signed APK and sideload it (Downloader app or `adb install`).
- [x] D-pad support on `/rate` and `/live`: focus rings, arrow-key movement between buttons, and Select to tap. The keyboard shortcuts exist, but the remote sends only arrows, Select and Back.
  Done 2026-11-04: `public/dpad.js` on /rate, /live and /check. Arrows move focus to the nearest control in that direction (no wrap), Select clicks it, and after a card re-renders focus lands on the control at the same place, so Select on "Haven't seen" can be pressed again and again. White focus ring. The right arrow no longer skips in the decks (S still does). Not tested on a real Fire TV yet; the WebView wrapper is the next item. No ranking change, so no eval.
- [ ] A stable address for winnie first (see Notes), or the app stops working when the IP changes.

## 15. Stremio rows (2026-11-02)
- [x] Removed the TMDB "Because You Watched" rows (user, 2026-11-02). They scored AUC 0.59 against 0.89 for the engine, did not rotate, and made half the API calls of each refresh. `lib/recommend.js` and `lib/genres.js` are gone; the addon serves only the "Picks for ..." rows.
- [x] Other lists: the user wants more rows, but not these. Ask which kinds before building any.
  Answered 2026-11-02 (on /rate): "Because you liked <one title>". Not wanted for now: hidden gems, new releases, short movies.
- [x] "Because <profile> liked" rows (2026-11-02): two per profile (movies, series), after the Picks rows; manifest 0.4.0. The engine writes a 20-title row for each of up to 30 favorites per kind (rated 1 SD or more above the profile mean, highest first, then newest), and the addon shows one favorite per day, walking through all of them before one repeats.
  A row ranks the seed's 200 nearest unjudged titles by similarity to the seed (0-1) plus 0.5 times the profile's own score (priors included), one title per TMDB collection, 1990 and later only. Each description says "Because you liked <seed> (<link>)."
  ngormley: 25 movie seeds and 30 series seeds. Examples: The Ballad of Buster Scruggs -> eight Coen films; Law Abiding Citizen -> The Equalizer, Fracture, The Lincoln Lawyer; The Midnight Gospel -> Bee and PuppyCat, TripTank, Love, Death & Robots.
  The Picks rows are unchanged (same ids, scores and reasons on the same data; `catalogs()` moved to `picks_json.py`), so no eval. Stremio shows the new rows only after the addon is reinstalled (the catalog list is in the manifest), and the row name cannot name the seed, since Stremio caches the manifest.
  Watch: weak links in some lines ("writer Dani Parker", "also about 2010s"), and network procedurals after The Pitt.
- [x] Clearer "because" lines (2026-11-05): `engine/src/engine/links.py` (moved out of `graph.py`). 774 of 1,250 lines (62%) said only "often recommended together" or "liked by its fans", and some keyword lines named a TMDB tone or production tag ("also about intense", "also about 2010s", "also about woman director").
  Now a named link wins over the opaque one when it is at least 1/3 as strong (`NAMED_LINK_SHARE`), but only a director (movies only), actor, keyword or network; writers and series episode directors still lose, as they are mostly staff. Tone tags, decades, production facts, genre repeats and broad source tags ("based on novel or book") are never named (`UNNAMED_KEYWORDS`).
  ngormley, same data: opaque lines 774 -> 652, 138 lines changed (11 in the Picks rows), 14 lines with no link (was 7). Examples: Pearl "director Ti West", Changeling "director Clint Eastwood", Peep Show "also stars Olivia Colman", Pig "also stars Nicolas Cage", Prank Encounters "also about hidden camera", Big Boys "also about 2010s" -> "also about london, england". Rows, scores and order are identical, so no eval.

- Speed check 2026-11-10 (deployed app, from winnie): manifest 1 ms, Picks rows 5-25 ms, Because rows 9 ms, "More like this" search 85-190 ms. Nothing to gain; "faster rows" is not a useful chunk now.

## 16. "Similar to this" (user request, 2026-11-06)
The user asked for what streaming services have: click a title, see a "similar to this" list.
- [x] Live engine `POST /similar` (`engine/src/engine/similar_view.py`): the 200 nearest titles of the same kind by `blended_similarity`, without spin-offs of the title ("<title>: ...") and with one title per TMDB collection, re-ranked by MMR (diversity 0.3). Without a profile, a small genre-quality and popularity nudge (0.15 each); with members, their settled and watched titles are left out and 0.25 times their blended score is added. Each title carries its link phrase. About 60-100 ms per title; the first call for a group also builds its blend (about 3 s, then cached).
  A new view; the picks ranking is unchanged, so no eval.
  Examples (no profile): Heat -> The Usual Suspects, The Insider, Casino, Collateral, The Last of the Mohicans, Thief; Spirited Away -> Howl's Moving Castle, The Matrix, Seven Samurai, Amélie, My Neighbor Totoro; Breaking Bad -> Better Call Saul, Metástasis, Hannibal, House, El Chapo.
  Known: remakes (Metástasis, The Office (2019)) and co-rating hubs (WALL·E after The Dark Knight) get in; no profile filter is applied in the Stremio search row.
  Remakes fixed 2026-11-11 (`engine/src/engine/remakes.py`): a candidate with the title's exact name, or whose TMDB overview names the title just after a remake word ("A Colombian remake of the U.S. TV show Breaking Bad"), or the reverse, is left out of the list and the "More like this" search rows. 535 titles have such an overview.
  Top 300 titles per kind (1990 and later), 12 similar each: 25 of 600 lists change. Out: Metástasis (Breaking Bad), The Office 2019 and 2001 (The Office), The Lion King 2019, Dune 1984, Cowboy Bebop 2021, Twin Peaks 2017, Gossip Girl 2021, Battlestar Galactica 2003, Death Note 2015. In a few lists, more titles change: the scores are scaled by the best match, and a removed remake was often that best match. Not a ranking change for the picks, so no eval.
- [x] Web: `GET /api/similar?id=&members=` and `public/detail.js`. The poster (focusable) or the title of a /live pick, a Feedback card or a deck card opens a modal with the poster, overview, links and a "Similar to this" grid; a similar title opens in the same modal, and Back, Escape or a remote's Back key steps back.
- [x] Inside Stremio (checked in the stremio-web and stremio-core sources, 2026-11-06): a row on Stremio's own title page is not possible without replacing Cinemeta.
  The title page shows the meta of the first addon, in install order, that answers for the id (`serialize_meta_details` takes the first Ready `meta_items` entry); Cinemeta is first and a new addon is appended. Metas from several addons are not merged.
  A meta's `links` do render as chips (any category except `imdb`, `share` and `Writers`; `stremio:///discover/...`, `/search` and `/detail` links are allowed), so a hidden catalog with a required extra could be the target, but only our own meta could carry the link. That needs either our own id prefix (breaks the library, the watch history and our Stremio history sync, which use tt ids) or a tt meta proxy ordered above Cinemeta (Stremio has no reorder UI; only a third-party tool that rewrites the addon collection).
  Done instead: two search catalogs, "More like this" (movie and series, required `search` extra, so not on the Board or Discover). Searching a name in Stremio adds a row of titles like the best match (exact name, then prefix, then substring; most votes wins), each described "Like Heat (1995): director Michael Mann." Manifest 0.5.0; Stremio shows the rows only after the addon is reinstalled.
- [x] Co-rating hubs (2026-11-11): `similar_view.gated_similarity()` scales the co-rating and TMDB parts of the similarity by `min(content / CONTENT_GATE, 1)`, where content is the shared people, keywords, genres and networks. WALL·E and Saving Private Ryan had content 0.0 to The Dark Knight and came in on co-ratings alone.
  Top 300 titles per kind (1990 and later), 12 similar each (7,200 picks): picks with under a quarter of their score from content 2,793 -> 1,069; no list gets shorter than 12. Gate 0.05 / 0.1 / 0.2 gives 1,622 / 1,069 / 670; 0.2 starts to drop close co-rated neighbors (Ronin, True Romance and Reservoir Dogs after Heat), so 0.1.
  Examples: The Dark Knight loses WALL·E, Saving Private Ryan, Inglourious Basterds and Casino Royale (in: Joker, Batman: Mask of the Phantasm, Man of Steel); Spirited Away loses The Matrix, The Shining, Seven Samurai and Parasite (in: My Neighbor Totoro, A Silent Voice, From Up on Poppy Hill); Pulp Fiction loses Schindler's List and The Godfather (in: Jackie Brown, In Bruges). The Office and Breaking Bad barely change (series have no co-ratings).
  Also applies to the Stremio "More like this" search rows. The picks and "Because you liked" rows do not use it, so no eval. Left: genre-driven hubs (superhero films and The Walking Dead appear in many lists through shared genres and keywords).
- [x] Genre-driven hubs (2026-11-12): `similar_view.hub_factors()` damps a candidate by (median reference mass / its mass) ** `HUB_DAMPING`, at most 1. Mass is the sum of its gated similarity to the 2,000 most-voted titles of its kind (1990 and later); the median is over those 2,000. A CSLS-style hubness correction; computed once at live start (about 8 s).
  Top 300 titles per kind, 12 similar each (7,200 picks): titles in 8 or more lists 92 -> 45 (damping 1.0: 24), distinct titles 3,637 -> 4,039, the 50 most frequent titles' share 8.1% -> 6.1%, co-rating-only picks 1,069 -> 930; no short lists. 534 of 600 lists change, 1,292 titles swapped. Out of the top: The Walking Dead (19 lists), Dexter (19), Agents of S.H.I.E.L.D., Big Hero 6.
  Damping 1.0 drops clear matches (Jackie Brown and True Romance after Pulp Fiction, The Usual Suspects after Heat), so 0.5. Examples at 0.5: Heat gains Ali, Miami Vice, Dog Day Afternoon (loses GoodFellas, Manhunter); Spirited Away gains Porco Rosso, Ponyo (loses Jurassic Park, Harry Potter); Breaking Bad loses The Walking Dead and The X-Files (in: Sons of Anarchy, Pluribus). Similar view and search rows only, so no eval.
- [ ] Optional, only if asked: a tt meta proxy that adds a "More like this" link chip, for a household that reorders its addons with a third-party tool.

## 17. Rating bias (user request, 2026-11-06)
ngormley feels his ratings have a strong positive bias (they bunch at 6-8).
Research write-up: https://claude.ai/artifact/L9FtLoWGaCunPFTc96WHbo. Mid ratings are the least repeatable and the extremes the most (Amatriain 2009); a shown prediction pulls a rating toward it (Cosley 2003); choosing what to watch skews ratings up (Hu, Pavlou and Zhang 2009).
Ship each item only if `engine evaluate` holds or improves (ranking changes) or it is a rating-flow change only.
- [x] Center ratings per profile before similarity and training. Already done: section 5 centers in standard deviations per profile.
- [x] Ratings as ranks (2026-11-06): rejected. `recommend.rating_weights(scale="rank")` maps each rating to its mid-rank percentile in the profile, then to the normal scale (`Params.rating_scale`).
  ngormley (561 ratings, mean 6.86, SD 1.44; 77% within 1 SD), same data and folds: AUC 0.888 -> 0.886, rated only 0.798 -> 0.795, movies/series 0.879/0.920 -> 0.876/0.921, recall@100 0.357 -> 0.351, test set 0.682 -> 0.680. The z-score already spreads the 6-8 bunch; ranks add nothing.
- [x] Reliability weights (2026-11-06): rejected. `mid_weight` scales ratings within 1 SD of the mean (`MID_BAND`, `Params.mid_weight`).
  Same data and folds, mid 1.0 -> 0.75 / 0.5 / 0.25: AUC 0.888 -> 0.888 / 0.887 / 0.884, rated only 0.798 -> 0.800 / 0.799 / 0.799, recall@100 0.357 -> 0.339 / 0.330 / 0.314, test set 0.682 -> 0.688 / 0.687 / 0.696 (interval 0.56-0.81). Rank with mid 0.5: 0.886, recall 0.333.
  The other way (1.25 / 1.5) gains recall (0.363 / 0.373) but loses rated only (0.796 / 0.794) and test set (0.680 / 0.673). Mid ratings are mostly popular titles, so their weight trades recall for taste; no setting wins beyond noise. Production stays at z and 1.0; both options are in `engine evaluate --sweep`.
- [ ] Implicit signals: abandons (quit after 1-2 episodes or early in a movie) as negatives, completion and rewatches as positives. Partly done: section 10 has the completion signal (abandoned -0.75, finished +0.5); rewatches are not used yet.
  Rewatches checked 2026-11-06: not a taste signal here. Stremio never counts a movie rewatch (`timesWatched` is 0-1 for all 285 movies). Watch time of 1.8x the runtime or more: 33 of 244 movies, mostly household replays (Casper, Anaconda, Scooby-Doo on Zombie Island, Corpse Bride), rated 6-7 where rated (profile mean 6.86). Such a title already gets "finished" (+0.5). Not adopted; abandons and completion stay as they are.
- [x] Pairwise prompts (2026-11-06): one "Which did you like more?" card per Quick-fire batch (position 5): two pool titles of one type that the profile gave the same rating, never compared before, from the rating level with the fewest answers per title (`deck.pairCard()`, `public/pairs.js`). Two posters, "About the same", Skip; keys 1, 2, E, S. Answers are stored on the judgements (`beats`, `ties`; `POST /api/comparisons`).
  The engine fits Bradley-Terry (`engine/src/engine/pairwise.py`, 2 virtual games against an average title) and adds `0.4 * tanh(log strength)` to the rating, so answers only order titles inside one rating level. ngormley has 120 movie 7s and 109 movie 6s to order.
  No answers yet, so scoring is unchanged (the offsets are empty). `PAIR_SPREAD` 0.4 is a first guess: rerun `engine evaluate` with `pair_spread` 0 / 0.2 / 0.4 / 0.6 once there are about 50 answers.
- [ ] Evaluate `PAIR_SPREAD` after about 50 pair answers; set it to 0 if it does not help.
- [x] No predicted score on the rating screens. Already true: Quick-fire, History and Feedback never show an engine score (section 8). The detail panel shows the IMDb rating, but only when opened.
- [x] Re-rate cards (2026-11-06): one card per Quick-fire batch (position 10 of 20) asks again about the oldest mid rating (within 1 SD of the mean) of a pool title, rated 14 or more days ago and never re-rated. The card says "Rate it again" and never shows the earlier score; only the bar and Skip are offered.
  The first rating stays in `rating`; re-rates go to `rerates` and the engine uses the mean (`recommend.rating_of()`). `engine evaluate --rerates` prints the noise (same-score share, drift, MAE, RMSE in points and SD). ngormley has about 290 candidates (ratings 6-8 in the pool), so about one card in 20 is a re-rate.
  No re-rates yet, so scoring is unchanged. Use: once there are about 30, the RMSE in SD is the noise ceiling for the eval, and the drift says whether old ratings run high.
- [ ] Bulk rating in Quick-fire groups similar titles together, not in vote order.
  Deferred 2026-11-06: ngormley has judged the whole TMDB pool (1,993 of 1,993), so his Quick-fire serves only history cards and re-rate or pair cards; grouping would change the deck only for a new profile. There it would pull less-voted titles forward (more "haven't seen" taps) in the first sessions, where the household-first order matters most. Revisit after a second profile has rated about 100 titles, comparing ratings per 100 taps.
- [x] Anchor titles on the rating bar (2026-11-06), the "compare to anchor titles" part of the rating guide. Pointing at or focusing a score shows up to two titles the profile already gave that score, same type first ("Your other 7s: Forrest Gump, Harry Potter and the Philosopher's Stone"). They come from the TMDB pool (the most-voted titles, so the best known), most-voted first, never the title on screen (`deck.ratingAnchors()`, `/api/anchors`, `scoreAnchors()` in `public/stage.js`). Quick-fire and History.
  ngormley has pool anchors at every score from 2 to 10 (2: 1, 3: 6, 4: 17, 5: 31, 6: 109, 7: 120, 8: 67, 9: 20, 10: 13). Shows on hover (desktop) and d-pad focus (TV), not on touch screens, where a tap rates at once. Rating flow only, so no eval.
- [x] Rest of the rating guide (2026-11-06): bucket first on phones only (answer of 2026-11-06: "Only on phones (no anchors there)"). On a touch screen (`(hover: none) and (pointer: coarse)`; a TV remote reports `pointer: none` and keeps the bar), the rating bar is two taps: "Didn’t like it" (or quit early, 1-4), "It was fine" (finished it, 5-7), "Loved it" (a favorite, 8-10), then the scores of that bucket, each with one anchor title ("7 · Good, like Forrest Gump"), and Back. Quick-fire, re-rate cards and History (`bucketStrip()`, `RATING_BUCKETS` in `public/stage.js`).
  Rating flow only, so no eval. Check after a few weeks whether phone ratings spread wider than desktop ones (the device is not logged yet).
  Fold fix 2026-11-10: at an iPhone Safari view (390x664) the buckets started at y=666, below the fold, so every card needed a scroll before rating. The phone stage now has less backdrop above the poster (8rem -> 4.5rem, gradient moved up to match), a 2-line synopsis and a slimmer mode bar; the buckets sit at 568-627. A bucket tap scrolls its scores and Back into view (`scrollIntoView`, nearest). Layout only, so no eval.

## 18. Code review pass (user request, 2026-11-12)
A read through the whole repo for things to make better. No ranking change, so no eval.
- [x] Cache files are written in one step (`lib/cache.js`: temporary file, then rename). Before, `ratings.json` was written in place; a crash during the write, or the live engine reading at that moment, could find half a file.
- [x] Undo puts back the earlier judgement (`ratings.undoJudgement()`, `POST /api/ratings` with `undo: true`). Before, every undo cleared the title: a title marked "want" or "haven't seen", then rated from the History tab or reacted to on /live, lost that mark when the answer was undone.
- [x] Time limits on all outgoing requests (Stremio API 20 s, TMDB 15 s, metahub posters 15 s, live engine 30 s). Before, a request to a host that did not answer kept `/api/deck` waiting without end.
- [x] The rating pages share one Stremio library fetch per 60 s (`stremioApi.fetchRecentLibrary()`). `/api/deck` 470-770 ms -> about 20 ms after the first call, `/api/watched` 320 -> 5 ms, `/api/formats` 370 -> 25 ms.
- [x] The live engine answers an unexpected error with a 500 and the message. Before, the connection closed, the addon reported "the engine is starting", and /live tried again for 20 s.
- [x] Similarity speed: `Graph.presence` is computed once (was 4.6 ms in each `blended_similarity` call), `similar_view` computes the feature similarity once per title, not twice, and /live does not copy the reasons of all titles per request.
  Hub factors at live start 7.6 s -> 5.2 s; "Similar to this" 68 -> 50 ms per title. Same outputs: the 150 picks of ngormley and 600 similar lists (top 300 per kind) have the same titles in the same order.
  Found on the way: scores differ in the last digit from one run to the next, with the old code too (most likely the row order of `graph_edges`, which is read without ORDER BY). Harmless.
- [x] Removed: two unused TMDB client methods (`recommendations`, `similar`), and a test line that could not fail (`... or True`).
- [ ] Open question: on /live, 👎 on a title marked "want" replaces the want (+1.0) with "pass" (-0.25). "Not tonight" should perhaps keep the want.

## 19. Full review P0 fixes (2026-12-14)
The top findings of a full review of the addon, engine, frontend and UX.
- [x] Empty or misspelled rating and comparison requests cannot clear stored data (`lib/ratings.js`: an explicit judgement or `rating: null` / `outcome: null` is required; missing fields are an error).
- [x] Rating page shortcuts do not fire while typing in a field, while a dialog is open, or while a key is held (`public/keys.js`).
- [x] D-pad leaves select value changes and page scrolling alone; arrows only stop the page when focus moves (`public/dpad.js`).
- [x] Feedback cards keep TMDB keyword matches, including stored test-set cards (`lib/feedback.js`).
- [x] Holdout answers are left out of seed weight normalization, pairwise offsets, implicit seeds, CV folds and baselines (`recommend.py`, `evaluate.py`, `cli.py`). This can change picks for a profile with test-set answers.
  Eval on the winnie data copy (2026-12-14, `ngormley`): AUC 0.875 ±0.019 -> 0.880 ±0.032, recall@100 0.320 -> 0.330; test set AUC 0.681 -> 0.681 (90% interval 0.56-0.80).
- [x] Engine processes run in their own process group; timeouts and shutdown stop the whole group, the live engine handles spawn errors and restarts with backoff up to 5 min, and shutdown waits for it (`lib/process.js`, `lib/live.js`, `index.js`).
- [x] Backups have remote command timeouts, one run at a time, per-destination state, a `host:dir` target check, a presence check when the content is unchanged, and an atomic local copy (`lib/backup.js`).

## 20. Full review P1 fixes (2026-12-14)
Correctness and data-integrity fixes from the same review.
- [x] Stale API responses no longer overwrite newer profile/mode/filter state: deck, History, Feedback and Drop-in use epochs, `/check` uses a token, and a failed DDD lookup keeps the TMDB results. `/live` clears screen slots on a new Show, locks a card while a reaction is in flight, and keeps the first error visible.
- [x] Rating answers, comparisons, formats and `/live` saves run through ordered queues, so a quick undo cannot reach the server before its answer. `setStatus` cancels a toast timer, so a later error is not cleared after five seconds.
- [x] The deck helpers (`ratingAnchors`, `pairCard`, `rerateCard`) use `effectiveRating()` (mean of rating and re-rates), matching the engine. `topUp()` stops on empty pages or `total_pages` and retries a page after an external-id failure.
- [x] Details and `/check` cache updates are serialized; poster renders share one in-flight request and use unique temporary files.
- [x] Profile validation rejects reserved names (`household`, `__proto__`, `constructor`, `prototype`); profile and title lookups use own properties; rating, format, comparison and warning routes validate IMDb ids through `lib/ids.js`; `/api/warnings` attributes unknown profiles to the household; `/check` shows no Unconsenting Media status for a result without an IMDb id.
- [x] Engine: CV labels verdict-only judgements; implicit history seeds are included in `NeighborCache` and `fit`; TMDB writes use transactions and replace old rows; `graph_edges` loads in deterministic order, drops stale edges and `load_catalog()` checks alignment; `/live` rejects non-object bodies, non-list fields, booleans and non-positive counts; `live_marks` handles missing or naive timestamps; want rotation uses cached blend scores; DDD backfill stops rebuilding a set per title and counts malformed API payloads as failures.

## Notes
- winnie is at 192.168.1.162 since the internet provider change (2026-11-01; before: 10.0.0.229). The addon URL is `http://192.168.1.162:7070/manifest.json`. The old address hangs about 75 s, so a Stremio install that still uses it loads slowly or not at all.
  The user changed internet providers and chose the new address (2026-11-01): docs and worker links use 192.168.1.162. The TV still showed the old series row (Suits, The Blacklist) because Stremio uses the old URL; reinstall the addon from a computer.
- The rating API has no auth.
  Anyone on the LAN can rate.
