"""Live, interactive recommendations for the /live page.

The graph stays in memory. A request names who is watching, the filters
(kind, genres, era, runtime), the session reactions so far, and the titles
already shown. The base scores of each group of members are cached until
ratings.json changes. A thumbs-up adds score near that title; a thumbs-down is
"not tonight" and only hides the title. The neighbors of each reacted title
are cached, so a new request costs milliseconds.
"""

import json
import os
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

import duckdb
import numpy as np

from engine import formats
from engine import graph as graph_module
from engine import links, live_marks, reasons, recommend, remakes, similar_view, test_sets

# Score added at the nearest neighbor of a reacted title; others get less, in
# proportion to their similarity. Blended base scores are scaled to about 0-1.
# A thumbs-down is "not tonight", not a taste signal, so it adds no score.
SESSION_REACTIONS = {"up": 0.6, "down": 0.0}
SESSION_NEIGHBORS = 100
COUNT_LIMIT = 20
SIMILAR_COUNT = 12
# The picks are chosen by maximal marginal relevance from this many top candidates,
# also penalizing similarity to the cards on screen.
DIVERSITY_POOL = 30
# The neighbor lists of reacted titles are cached for the life of the process, bounded as an LRU.
NEIGHBOR_CACHE_SIZE = 256


@dataclass(frozen=True)
class Request:
    members: list[str]
    kind: str | None = None  # "movie", "series", "dropin" (drop-in series only), or None for any
    genres: list[str] | None = None  # Any of these
    year_min: int | None = None
    year_max: int | None = None
    max_runtime: int | None = None
    vibes: list[str] | None = None  # Any of these mood words.
    session: dict[str, str] | None = None  # title id -> "up" | "neutral" | "down"
    shown: list[str] | None = None
    screen: list[str] | None = None  # The cards on screen now; new picks are kept different from them.
    count: int = 3


@dataclass(frozen=True)
class SimilarRequest:
    title_id: str | None = None
    query: str | None = None  # A typed name, used when there is no id.
    kind: str | None = None  # Limits the name search to "movie" or "series".
    members: list[str] | None = None
    count: int = SIMILAR_COUNT


class LiveEngine:
    def __init__(
        self, db_path: Path, ratings_path: Path, watched_path: Path | None, history_path: Path | None = None,
        format_labels_path: Path | None = None, test_sets_path: Path | None = None,
    ):
        self.ratings_path = ratings_path
        self.test_sets_path = test_sets_path if test_sets_path is not None else test_sets.default_path(ratings_path)
        self.watched_path = watched_path
        self.history_path = history_path
        self.format_labels_path = format_labels_path
        self._formats: tuple[int, np.ndarray] | None = None
        with duckdb.connect(db_path, read_only=True) as con:
            self.graph = graph_module.load(con)
            self.catalog = recommend.load_catalog(con, self.graph)
            details = con.execute(
                "SELECT coalesce(genres, []) AS genres, runtime_minutes FROM titles ORDER BY title_id"
            ).fetchnumpy()
        self.title_genres = [set(genres) for genres in details["genres"]]
        # DuckDB returns NULL runtimes masked; 0 means unknown.
        self.runtimes = np.ma.filled(np.ma.asarray(details["runtime_minutes"]).astype(float), 0.0)
        self.genre_names = sorted({genre for genres in self.title_genres for genre in genres})
        self.index_of = {title_id: index for index, title_id in enumerate(self.graph.title_ids)}
        self.search_names = [similar_view.normalize(str(name)) for name in self.catalog.names]
        with duckdb.connect(db_path, read_only=True) as con:
            self.remakes = remakes.load_remakes(con, self.graph.title_ids, self.search_names)
        self.hubs = similar_view.hub_factors(self.graph, self.catalog)
        self._groups: dict[tuple, tuple[recommend.Blend, live_marks.Marks]] = {}
        self._group_locks: dict[tuple, Lock] = {}
        self.clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
        self._neighbors: OrderedDict[int, tuple[np.ndarray, np.ndarray]] = OrderedDict()
        self._neighbor_stamp: tuple[int, int, int, int] | None = None
        self._lock = Lock()

    def _stamp(self) -> tuple[int, int, int, int]:
        def mtime(path: Path | None) -> int:
            return path.stat().st_mtime_ns if path and path.exists() else 0

        return (
            mtime(self.ratings_path), mtime(self.watched_path), mtime(self.history_path), mtime(self.test_sets_path)
        )

    def _blend(self, members: list[str]) -> recommend.Blend:
        return self._group(members)[0]

    def _group(self, members: list[str]) -> tuple[recommend.Blend, live_marks.Marks]:
        """The blended scores of the members and their want and pass answers."""
        stamp = self._stamp()
        key = (tuple(sorted(members)), stamp)
        with self._lock:
            cached = self._groups.get(key)
            if cached is not None:
                return cached
            lock = self._group_locks.get(key)
            if lock is None:
                lock = Lock()
                self._group_locks[key] = lock
        # Compute a missing group under a per-group lock, not the global lock, so
        # one slow blend does not block other groups or the /series and /similar reads.
        with lock:
            with self._lock:
                cached = self._groups.get(key)
                if cached is not None:
                    return cached
            profiles = recommend.load_profiles(self.ratings_path)
            unknown = [member for member in members if member not in profiles]
            if unknown:
                raise ValueError(f"unknown profile(s): {', '.join(unknown)}")
            watched = frozenset(json.loads(self.watched_path.read_text())) if self.watched_path and self.watched_path.exists() else frozenset()
            history = json.loads(self.history_path.read_text()) if self.history_path and self.history_path.exists() else []
            implicit = recommend.implicit_weights(history)
            holdouts = {
                member: test_sets.resolve_holdout_ids(profiles[member], member, self.test_sets_path)
                for member in members
            }
            blend = recommend.blend_profiles(
                self.graph, self.catalog, profiles, members, watched, implicit, holdout_ids_by_profile=holdouts
            )
            group = (blend, live_marks.load_marks(profiles, members, self.index_of))
            with self._lock:
                # One entry per group of members, all dropped when ratings or the watched list change.
                self._groups = {cached_key: value for cached_key, value in self._groups.items() if cached_key[1] == stamp}
                self._groups[key] = group
                self._group_locks = {
                    cached_key: cached_lock for cached_key, cached_lock in self._group_locks.items()
                    if cached_key[1] == stamp or cached_lock.locked()
                }
            return group

    def _title_neighbors(self, index: int) -> tuple[np.ndarray, np.ndarray]:
        stamp = self._stamp()
        with self._lock:
            if self._neighbor_stamp != stamp:
                self._neighbors.clear()
                self._neighbor_stamp = stamp
            cached = self._neighbors.get(index)
            if cached is not None:
                self._neighbors.move_to_end(index)
                return cached
        neighbors, similarities = recommend.seed_neighbors(self.graph, np.array([index]), SESSION_NEIGHBORS)
        value = (neighbors[0], similarities[0])
        with self._lock:
            if self._neighbor_stamp != stamp:
                self._neighbors.clear()
                self._neighbor_stamp = stamp
            self._neighbors[index] = value
            self._neighbors.move_to_end(index)
            while len(self._neighbors) > NEIGHBOR_CACHE_SIZE:
                self._neighbors.popitem(last=False)
        return value

    def _series_formats(self) -> np.ndarray:
        """The catalog formats with the household's Drop-in tab labels applied, reloaded when the labels change."""
        path = self.format_labels_path
        stamp = path.stat().st_mtime_ns if path and path.exists() else 0
        with self._lock:
            if self._formats is None or self._formats[0] != stamp:
                labels = formats.load_labels(path)
                self._formats = (stamp, formats.apply_labels(self.catalog.formats, self.graph.title_ids, labels))
            return self._formats[1]

    def _filter_mask(self, request: Request) -> np.ndarray:
        catalog = self.catalog
        mask = np.ones(len(catalog.kinds), dtype=bool)
        if request.kind in ("movie", "series"):
            mask &= catalog.kinds == request.kind
        elif request.kind == "dropin":
            mask &= (catalog.kinds == "series") & (self._series_formats() == formats.DROP_IN)
        if request.genres:
            wanted = set(request.genres)
            mask &= np.array([bool(genres & wanted) for genres in self.title_genres])
        if request.year_min is not None:
            mask &= catalog.years >= request.year_min
        if request.year_max is not None:
            mask &= (catalog.years <= request.year_max) & (catalog.years > 0)
        if request.max_runtime is not None:
            mask &= (self.runtimes > 0) & (self.runtimes <= request.max_runtime)
        if request.vibes:
            wanted = set(request.vibes)
            mask &= np.array([bool(wanted & set(tags)) for tags in catalog.vibes])
        return mask

    def recommend(self, request: Request) -> dict:
        blend, marks = self._group(request.members)
        scores = blend.scores.copy()
        liked_in_session: dict[int, list[int]] = {}

        for title_id, reaction in (request.session or {}).items():
            weight = SESSION_REACTIONS.get(reaction)
            index = self.index_of.get(title_id)
            if not weight or index is None:
                continue
            neighbors, similarities = self._title_neighbors(index)
            if similarities.size and similarities[0] > 0:
                scores[neighbors] += weight * similarities / similarities[0]
                if weight > 0:
                    for neighbor in neighbors[:20]:
                        liked_in_session.setdefault(int(neighbor), []).append(index)

        now = self.clock()
        hidden = set(request.session or {}) | set(request.shown or [])
        allowed = self._filter_mask(request) & ~blend.judged
        allowed[live_marks.cooling(marks, now)] = False
        wanted = np.zeros(len(allowed), dtype=bool)
        wanted[list(marks.wanted)] = True
        # The want-list order comes from the cached blend scores and all the
        # wants that match, so it does not shift during a session.
        matching_wants = np.flatnonzero(allowed & wanted)
        wants = live_marks.rotate_wants(matching_wants[np.argsort(-blend.scores[matching_wants])].tolist(), live_marks.day_number(now))
        wants = [want for want in wants if self.graph.title_ids[want] not in hidden]
        allowed &= ~wanted & ~np.isin(self.graph.title_ids, list(hidden))

        pool: list[int] = []
        seen_collections: set[int] = set()
        candidates = np.flatnonzero(allowed)
        for candidate in candidates[np.argsort(-scores[candidates])]:
            collection = int(self.catalog.collections[candidate])
            if collection >= 0:
                if collection in seen_collections:
                    continue
                seen_collections.add(collection)
            pool.append(int(candidate))
            if len(pool) == DIVERSITY_POOL:
                break

        count = min(request.count, COUNT_LIMIT)
        screen = [self.index_of[title_id] for title_id in request.screen or [] if title_id in self.index_of]
        wants_on_screen = sum(1 for index in screen if index in marks.wanted)
        want_cards = wants[: max(live_marks.WANT_CARDS - wants_on_screen, 0)]
        chosen = (want_cards + self._diverse(pool, scores, screen + want_cards))[:count]
        return {"picks": [
            {**self._describe(candidate, scores, blend, liked_in_session), "wanted": candidate in marks.wanted}
            for candidate in chosen
        ]}

    def _diverse(self, pool: list[int], scores: np.ndarray, screen: list[int]) -> list[int]:
        """Order the pool by maximal marginal relevance, starting from its similarity to the cards on screen."""
        if len(pool) < 2:
            return pool
        indices = np.array(pool)
        similarity = graph_module.blended_similarity(self.graph, indices)
        penalty = similarity[screen].max(axis=0) if screen else None
        order = recommend.mmr_order(scores[indices], similarity[indices], penalty=penalty)
        return [pool[position] for position in order]

    def _card(self, index: int) -> dict:
        return {
            "id": str(self.graph.title_ids[index]),
            "kind": str(self.catalog.kinds[index]),
            "name": str(self.catalog.names[index]),
            "year": int(self.catalog.years[index]) or None,
            "genres": sorted(self.title_genres[index]),
            "runtime": int(self.runtimes[index]) or None,
            "rating": round(float(self.catalog.avg_ratings[index]), 1),
            "vibes": self.catalog.vibes[index],
            "keywords": self.catalog.keywords[index],
            "format": str(self._series_formats()[index]) or None,
        }

    def _describe(self, index: int, scores: np.ndarray, blend: "recommend.Blend", liked_in_session: dict[int, list[int]]) -> dict:
        names = self.catalog.names
        explanation = reasons.explain(self.graph, blend.reasons, index, blend.wanted)
        because = explanation.seeds
        return {
            **self._card(index),
            "score": round(float(scores[index]), 4),
            "because": [str(names[self.index_of[seed]]) for seed in because],
            "link": links.link_phrase(self.graph, self.index_of[because[0]], index) if because else None,
            "becauseWanted": explanation.wanted,
            "becauseTonight": [str(names[seed]) for seed in dict.fromkeys(liked_in_session.get(index, []))][:2],
        }

    def similar(self, request: SimilarRequest) -> dict:
        """The title (by id, or the best match for a typed name) and the titles like it.

        With members, their settled and watched titles are left out and their taste adds to the order.
        """
        if request.title_id is not None:
            seed = self.index_of.get(request.title_id)
        else:
            seed = similar_view.find_title(self.catalog, self.search_names, request.query or "", request.kind)
        if seed is None:
            return {"title": None, "similar": []}
        blend = self._blend(request.members) if request.members else None
        picks = similar_view.similar_titles(self.graph, self.catalog, seed, min(request.count, COUNT_LIMIT), blend, self.remakes, self.hubs)
        return {
            "title": self._card(seed),
            "similar": [
                {**self._card(index), "score": round(score, 4), "link": links.link_phrase(self.graph, seed, index)}
                for index, score in picks
            ],
        }

    def options(self) -> dict:
        counts: dict[str, int] = {}
        for tags in self.catalog.vibes:
            for tag in tags:
                counts[tag] = counts.get(tag, 0) + 1
        return {"genres": self.genre_names, "vibes": sorted(counts, key=lambda tag: -counts[tag])}

    def series(self, title_ids: list[str]) -> dict:
        """Name and year of each id that is a series, in the given order (for the drop-in label deck)."""
        indexes = [self.index_of.get(title_id) for title_id in title_ids]
        return {"series": [
            {"id": self.graph.title_ids[index], "name": str(self.catalog.names[index]), "year": int(self.catalog.years[index]) or None}
            for index in indexes
            if index is not None and self.catalog.kinds[index] == "series"
        ]}


def parse_similar_request(body: dict) -> SimilarRequest:
    if not isinstance(body, dict):
        raise ValueError("request body must be a JSON object")
    title_id, query, members, count = body.get("id"), body.get("query"), body.get("members") or [], body.get("count")
    if not isinstance(title_id, str) and not isinstance(query, str):
        raise ValueError("id or query must be a string")
    if not isinstance(members, list) or not all(isinstance(member, str) for member in members):
        raise ValueError("members must be a list of profile names")
    if count is not None and (isinstance(count, bool) or not isinstance(count, int) or count < 1):
        raise ValueError("count must be a positive integer")
    return SimilarRequest(
        title_id=title_id if isinstance(title_id, str) else None,
        query=query if isinstance(query, str) else None,
        kind=body.get("kind") if body.get("kind") in ("movie", "series") else None,
        members=members,
        count=count or SIMILAR_COUNT,
    )


def parse_request(body: dict) -> Request:
    if not isinstance(body, dict):
        raise ValueError("request body must be a JSON object")
    members = body.get("members")
    if not isinstance(members, list) or not members or not all(isinstance(member, str) for member in members):
        raise ValueError("members must be a non-empty list of profile names")

    def optional_int(name: str, minimum: int | None = None) -> int | None:
        value = body.get(name)
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{name} must be an integer")
        if minimum is not None and value < minimum:
            raise ValueError(f"{name} must be at least {minimum}")
        return value

    def string_list(name: str) -> list[str]:
        value = body.get(name) or []
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError(f"{name} must be a list of strings")
        return value

    session = body.get("session") or {}
    if not isinstance(session, dict) or not all(isinstance(title_id, str) and reaction in ("up", "neutral", "down") for title_id, reaction in session.items()):
        raise ValueError('session must map title ids to "up", "neutral", or "down"')
    return Request(
        members=members,
        kind=body.get("kind") if body.get("kind") in ("movie", "series", "dropin") else None,
        genres=string_list("genres"),
        year_min=optional_int("yearMin"),
        year_max=optional_int("yearMax"),
        max_runtime=optional_int("maxRuntime"),
        vibes=string_list("vibes"),
        session=session,
        shown=string_list("shown"),
        screen=string_list("screen"),
        count=optional_int("count", 1) or 3,
    )


def make_handler(engine: LiveEngine, log: Callable[[str], None]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, payload: dict) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path == "/options":
                self._send(200, engine.options())
            elif self.path == "/health":
                self._send(200, {"ok": True})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self) -> None:
            if self.path not in ("/recommend", "/series", "/similar"):
                self._send(404, {"error": "not found"})
                return
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("request body must be a JSON object")
                if self.path == "/series":
                    ids = body.get("ids")
                    if not isinstance(ids, list) or not all(isinstance(title_id, str) for title_id in ids):
                        raise ValueError("ids must be a list of strings")
                    self._send(200, engine.series(ids))
                elif self.path == "/similar":
                    self._send(200, engine.similar(parse_similar_request(body)))
                else:
                    self._send(200, engine.recommend(parse_request(body)))
            except (ValueError, json.JSONDecodeError) as error:
                self._send(400, {"error": str(error)})
            except Exception as error:
                # Without an answer, the addon reads a closed connection as "the engine is starting" and tries again.
                log(f"live: {self.path} failed: {error!r}")
                self._send(500, {"error": f"The live engine failed: {error}"})

        def log_message(self, format: str, *args) -> None:
            # Routine access lines are noisy in the launchd log; failures are logged in do_POST.
            pass

    return Handler


def serve(
    db_path: Path, ratings_path: Path, watched_path: Path | None, port: int, log: Callable[[str], None] = print,
    history_path: Path | None = None, format_labels_path: Path | None = None, test_sets_path: Path | None = None
) -> None:
    engine = LiveEngine(db_path, ratings_path, watched_path, history_path, format_labels_path, test_sets_path)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(engine, log))
    log(f"live engine ready on 127.0.0.1:{port} (pid {os.getpid()})")
    server.serve_forever()
