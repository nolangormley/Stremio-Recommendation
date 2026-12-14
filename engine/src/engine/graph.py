"""Title-feature graph: titles linked to the people and genres they share.

The graph is a sparse matrix with one row per title and one column per
feature. A feature is a person or a genre.
"""

from dataclasses import dataclass, field, replace
from functools import cached_property

import duckdb
import numpy as np
from scipy import sparse

from engine import vibes

# Crew roles say more about how a title feels than the cast does.
ROLE_WEIGHTS = {
    "director": 1.0,
    "writer": 0.7,
    "cinematographer": 0.7,
    "composer": 0.6,
    "editor": 0.5,
    "production_designer": 0.5,
    "producer": 0.3,
    "actor": 0.4,
    # On-screen talent of unscripted titles (see imdb.UNSCRIPTED_GENRES), weighted like a lead actor.
    "self": 0.8,
}
# Top-billed actors get more weight than supporting actors.
ACTOR_BILLING_WEIGHTS = ((2, 0.8), (4, 0.6))
GENRE_WEIGHT = 0.3
# TMDB keywords ("neo-noir", "unreliable narrator") describe tone better than credits do.
KEYWORD_WEIGHT = 0.5
# TMDB networks ("TLC", "HBO") of a series. Much of the taste for unscripted TV is a
# taste for a network and its era, which credits and keywords do not show.
NETWORK_WEIGHT = 0.5
# Streamers and syndication carry every kind of show, so they say little about
# taste. They are not network features. TMDB network ids.
GENERIC_NETWORK_IDS = (
    213,  # Netflix
    1024,  # Prime Video
    453,  # Hulu
    2739,  # Disney+
    2552,  # Apple TV
    3186, 6783, 8304,  # HBO Max, Max
    3353,  # Peacock
    4330, 6100, 5506,  # Paramount+
    247, 1436,  # YouTube, YouTube Premium
    184,  # Syndication
)
# Multiplier per feature type on top of the build-time weights, applied when the
# graph loads. 1.0 everywhere reproduces the build-time weights. Fitted by
# `engine fit` on ngormley's judgements, 2026-10-09: who directed and wrote a
# title, and what it is about, matter about three times more than its cast.
TYPE_WEIGHTS: dict[str, float] = {
    "actor": 1.805,
    "cinematographer": 1.033,
    "composer": 1.109,
    "director": 3.463,
    "editor": 0.959,
    "genre": 1.231,
    "keyword": 3.045,
    # Set by hand on 2026-11-06, not fitted: the user chose network links (ROADMAP 13c).
    # Offline it ties with no networks (AUC 0.888, recall@100 0.357).
    "network": 6.0,
    "producer": 0.979,
    "production_designer": 0.968,
    "self": 1.337,
    "writer": 3.167,
}
# Multiplier on director edges of series rows, applied before row normalization.
# A series lists many episode directors, who often work on unrelated shows.
# Swept on 2026-10-30 (1.0, 0.5, 0.3, 0.15): 0.5 lifts series AUC and recall;
# lower values add nothing.
SERIES_DIRECTOR_WEIGHT = 0.5
# Weight of the (scaled) MovieLens co-rating similarity, added to the feature
# similarity where both titles have co-rating data. Fitted by `engine fit`.
CORATING_WEIGHT = 0.177
# Weight of a TMDB recommendation link (1 where TMDB recommends one title from
# the other). TMDB's own collaborative signal, and the only one that covers TV.
# Swept on 2026-10-09: 0.1 lifts every metric; heavier weights cost recall.
TMDB_RECS_WEIGHT = 0.1
# Tone agreement scales a similarity by 1 + TONE_WEIGHT * cos(tone of both titles),
# where tone is the z-scored emotion mix of the synopsis (vibes.tone_vectors). It only
# reorders titles that are already linked. 0 turns it off.
TONE_WEIGHT = 0.0
# Feature similarity is multiplied by shared / (shared + this). One shared
# person between two sparsely credited titles is weak evidence.
SHARED_SHRINKAGE = 2.0
# Titles sampled to find the scale factor between the two signals.
SCALE_SAMPLE = 500


@dataclass(frozen=True)
class Graph:
    # Rows are L2-normalized. Thus a title with hundreds of credits (for
    # example a long-running series) has the same total weight as a film.
    matrix: sparse.csr_matrix
    title_ids: np.ndarray
    feature_ids: np.ndarray
    feature_labels: dict[str, str]
    # Title x title, symmetric. Empty when there are no co-rating edges.
    corating: sparse.csr_matrix
    co_raters: sparse.csr_matrix
    # Title x title, symmetric, 1 where TMDB recommends one from the other.
    tmdb_recs: sparse.csr_matrix
    # True for each series row.
    is_series: np.ndarray
    # Multiplies co-rating similarity onto the scale of feature similarity.
    corating_scale: float = 1.0
    # The feature matrix with each column multiplied by its type weight. Used
    # for similarity; `matrix` stays unweighted for learning the weights.
    matrix_weighted: sparse.csr_matrix | None = None
    # Series row index -> {person_id: name} of its creators (the `creators` table).
    creators: dict[int, dict[str, str]] = field(default_factory=dict)
    # Unit tone vector per title (zeros where unknown), or None.
    tone: np.ndarray | None = None

    @property
    def feature_types(self) -> np.ndarray:
        """The type of each feature column: a role, "genre", or "keyword"."""
        return np.array([feature_id.split(":", 1)[0] for feature_id in self.feature_ids])

    # Computed once per graph: every similarity call uses it.
    @cached_property
    def presence(self) -> sparse.csr_matrix:
        return (self.matrix > 0).astype(np.float64)

    @cached_property
    def has_corating(self) -> np.ndarray:
        return np.diff(self.corating.indptr) > 0

    @cached_property
    def _title_positions(self) -> dict[str, int]:
        return {str(title_id): index for index, title_id in enumerate(self.title_ids)}

    def title_index(self, title_id: str) -> int:
        return self._title_positions[str(title_id)]


@dataclass(frozen=True)
class Neighbor:
    title_id: str
    score: float
    shared: list[str]
    co_raters: int = 0


def _has_table(con: duckdb.DuckDBPyConnection, name: str) -> bool:
    return bool(con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = ?", [name]).fetchone()[0])


def _values(mapping: dict[str, float]) -> str:
    return ", ".join(f"('{key}', {value})" for key, value in mapping.items())


def _actor_weight_sql() -> str:
    cases = " ".join(f"WHEN credits.billing <= {billing} THEN {weight}" for billing, weight in ACTOR_BILLING_WEIGHTS)
    return f"CASE {cases} ELSE {ROLE_WEIGHTS['actor']} END"


def build(con: duckdb.DuckDBPyConnection, role_features: bool = True, networks: bool = True) -> int:
    """Write the weighted edges to the graph_edges table. Returns the edge count.

    With `role_features` (the default), a person is one feature per role.
    Without it, a person is one feature with their strongest role's weight
    (the earlier scheme, kept for comparison).

    The weight of an edge is the role weight multiplied by the IDF of the
    feature. Thus prolific people and broad genres link titles less strongly.
    A feature that has only one title links nothing, so it is removed.
    Keyword edges are included when the TMDB tables exist, and TV network
    edges too unless `networks` is false (ROADMAP 13c).
    """
    keyword_edges = f"""
        UNION ALL
        SELECT DISTINCT tmdb_keywords.title_id, 'keyword:' || tmdb_keywords.keyword_id, {KEYWORD_WEIGHT}, 'all'
        FROM tmdb_keywords SEMI JOIN titles USING (title_id)
    """ if _has_table(con, "tmdb_keywords") else ""
    # Only series have networks, so the IDF of a network counts series only.
    # Otherwise Netflix (1,600 of 12,900 series) looks as rare as a niche
    # keyword among all 62,000 titles.
    network_edges = f"""
        UNION ALL
        SELECT DISTINCT tmdb_networks.title_id, 'network:' || tmdb_networks.network_id, {NETWORK_WEIGHT}, 'series'
        FROM tmdb_networks SEMI JOIN titles USING (title_id)
        WHERE tmdb_networks.network_id NOT IN ({", ".join(map(str, GENERIC_NETWORK_IDS))})
    """ if networks and _has_table(con, "tmdb_networks") else ""

    # A person is one feature per role ("director:nm..."), so that a shared
    # director and a shared producer are different signals with different weights.
    con.execute(f"""
        CREATE OR REPLACE TABLE graph_edges AS
        WITH role_weights(role, weight) AS (VALUES {_values(ROLE_WEIGHTS)}),
        person_edges AS (
            SELECT credits.title_id, {"credits.role" if role_features else "'person'"} || ':' || credits.person_id AS feature_id,
                max(CASE WHEN credits.role = 'actor' THEN {_actor_weight_sql()} ELSE role_weights.weight END) AS weight,
                'all' AS idf_scope
            FROM credits JOIN role_weights USING (role)
            GROUP BY ALL
        ),
        genre_edges AS (
            SELECT title_id, 'genre:' || unnest(genres) AS feature_id, {GENRE_WEIGHT} AS weight, 'all' AS idf_scope
            FROM titles WHERE genres IS NOT NULL
        ),
        edges AS (SELECT * FROM person_edges UNION ALL SELECT * FROM genre_edges {keyword_edges} {network_edges}),
        document_frequency AS (
            SELECT feature_id, count(*) AS title_count FROM edges GROUP BY feature_id HAVING count(*) >= 2
        ),
        total AS (
            SELECT 'all' AS idf_scope, count(*) AS title_count FROM titles
            UNION ALL
            SELECT 'series', count(*) FROM titles WHERE kind = 'series'
        )
        SELECT edges.title_id, edges.feature_id,
            edges.weight * ln(total.title_count / document_frequency.title_count) AS weight
        FROM edges JOIN document_frequency USING (feature_id) JOIN total USING (idf_scope)
        WHERE document_frequency.title_count < total.title_count
    """)
    return con.execute("SELECT count(*) FROM graph_edges").fetchone()[0]


def load(
    con: duckdb.DuckDBPyConnection,
    type_weights: dict[str, float] | None = None,
    series_director_weight: float = SERIES_DIRECTOR_WEIGHT,
) -> Graph:
    if type_weights is None:
        type_weights = TYPE_WEIGHTS
    title_rows = con.execute("SELECT title_id, kind FROM titles ORDER BY title_id").fetchall()
    title_ids = np.array([row[0] for row in title_rows])
    is_series = np.array([row[1] == "series" for row in title_rows])
    edges = con.execute("SELECT title_id, feature_id, weight FROM graph_edges ORDER BY title_id, feature_id").fetchnumpy()

    rows = np.searchsorted(title_ids, edges["title_id"])
    # Drop stale edges whose title is no longer in titles, and check that every
    # edge maps to its own title row.
    inside = rows < len(title_ids)
    valid_rows = np.flatnonzero(inside)
    inside[valid_rows] = title_ids[rows[valid_rows]] == edges["title_id"][valid_rows]
    if not inside.all():
        edges = {key: values[inside] for key, values in edges.items()}
        rows = rows[inside]
    feature_ids, columns = np.unique(edges["feature_id"], return_inverse=True)
    is_director = np.array([str(feature_id).startswith("director:") for feature_id in feature_ids])
    weights = np.where(is_series[rows] & is_director[columns], edges["weight"] * series_director_weight, edges["weight"])
    matrix = sparse.csr_matrix(
        (weights, (rows, columns)), shape=(len(title_ids), len(feature_ids)), dtype=np.float64
    )

    norms = np.sqrt(np.asarray(matrix.multiply(matrix).sum(axis=1)).ravel())
    norms[norms == 0] = 1
    matrix = sparse.diags(1 / norms) @ matrix

    # The join key is computed from one side only, so that DuckDB can hash it.
    labels = dict(con.execute("""
        WITH person_features AS (
            SELECT DISTINCT feature_id, split_part(feature_id, ':', 2) AS person_id FROM graph_edges
            WHERE feature_id NOT LIKE 'genre:%' AND feature_id NOT LIKE 'keyword:%' AND feature_id NOT LIKE 'network:%'
        )
        SELECT person_features.feature_id, people.name FROM person_features JOIN people USING (person_id)
        UNION ALL
        SELECT DISTINCT feature_id, replace(feature_id, 'genre:', '') FROM graph_edges WHERE feature_id LIKE 'genre:%'
    """).fetchall())
    if _has_table(con, "tmdb_keywords"):
        labels.update(con.execute(
            "SELECT DISTINCT 'keyword:' || keyword_id, '#' || keyword FROM tmdb_keywords"
        ).fetchall())
    if _has_table(con, "tmdb_networks"):
        labels.update(con.execute("SELECT DISTINCT 'network:' || network_id, network FROM tmdb_networks").fetchall())
    corating, co_raters = _load_corating(con, title_ids)
    title_graph = Graph(
        matrix=matrix.tocsr(),
        title_ids=title_ids,
        feature_ids=feature_ids,
        feature_labels=labels,
        corating=corating,
        co_raters=co_raters,
        tmdb_recs=_load_tmdb_recs(con, title_ids),
        is_series=is_series,
        creators=_load_creators(con, title_ids),
        tone=vibes.tone_vectors(con, title_ids),
    )
    title_graph = with_type_weights(title_graph, type_weights)
    return replace(title_graph, corating_scale=_corating_scale(title_graph))


def with_type_weights(graph: Graph, type_weights: dict[str, float]) -> Graph:
    """Apply a multiplier per feature type. Types not named keep weight 1.0."""
    column_weights = np.array([type_weights.get(feature_type, 1.0) for feature_type in graph.feature_types])
    return replace(graph, matrix_weighted=(graph.matrix @ sparse.diags(column_weights)).tocsr())


def _corating_scale(graph: Graph) -> float:
    """Ratio of the median best-neighbor score of each signal.

    With this factor, a typical co-rating match and a typical feature match
    have the same weight before CORATING_MIX is applied.
    """
    rated = np.flatnonzero(graph.has_corating)
    if not rated.size:
        return 1.0
    sample = np.random.default_rng(0).choice(rated, min(SCALE_SAMPLE, rated.size), replace=False)
    content = content_similarity(graph, sample).max(axis=0)
    corating = graph.corating[sample].max(axis=1).toarray().ravel()
    content_median, corating_median = np.median(content), np.median(corating)
    return float(content_median / corating_median) if content_median > 0 and corating_median > 0 else 1.0


def content_similarity(graph: Graph, indices: np.ndarray) -> np.ndarray:
    """Shrunk feature cosine of every title to each title in `indices`, without self matches."""
    cosine = (graph.matrix_weighted @ graph.matrix[indices].T).toarray()
    presence = graph.presence
    shared = (presence @ presence[indices].T).toarray()
    cosine *= shared / (shared + SHARED_SHRINKAGE)
    cosine[indices, np.arange(len(indices))] = 0
    return cosine


def _load_corating(con: duckdb.DuckDBPyConnection, title_ids: np.ndarray) -> tuple[sparse.csr_matrix, sparse.csr_matrix]:
    """Top-k neighbor lists are not symmetric, so each pair keeps its larger value."""
    shape = (len(title_ids), len(title_ids))
    if not _has_table(con, "corating_edges"):
        return sparse.csr_matrix(shape), sparse.csr_matrix(shape)

    edges = con.execute("""
        SELECT title_id, neighbor_id, similarity, co_raters FROM corating_edges
        SEMI JOIN titles USING (title_id)
        WHERE neighbor_id IN (SELECT title_id FROM titles)
    """).fetchnumpy()
    rows = np.searchsorted(title_ids, edges["title_id"])
    columns = np.searchsorted(title_ids, edges["neighbor_id"])
    corating = sparse.csr_matrix((edges["similarity"], (rows, columns)), shape=shape)
    co_raters = sparse.csr_matrix((edges["co_raters"].astype(np.float64), (rows, columns)), shape=shape)
    return corating.maximum(corating.T).tocsr(), co_raters.maximum(co_raters.T).tocsr()


def _load_creators(con: duckdb.DuckDBPyConnection, title_ids: np.ndarray) -> dict[int, dict[str, str]]:
    if not _has_table(con, "creators"):
        return {}
    rows = con.execute("SELECT title_id, person_id, name FROM creators JOIN people USING (person_id)").fetchall()
    creators: dict[int, dict[str, str]] = {}
    for title_id, person_id, name in rows:
        index = int(np.searchsorted(title_ids, title_id))
        if index < len(title_ids) and title_ids[index] == title_id:
            creators.setdefault(index, {})[person_id] = name
    return creators


def _load_tmdb_recs(con: duckdb.DuckDBPyConnection, title_ids: np.ndarray) -> sparse.csr_matrix:
    shape = (len(title_ids), len(title_ids))
    if not _has_table(con, "tmdb_recommendations"):
        return sparse.csr_matrix(shape)
    edges = con.execute("""
        SELECT DISTINCT title_id, rec_title_id FROM tmdb_recommendations
        SEMI JOIN titles USING (title_id)
        WHERE rec_title_id IN (SELECT title_id FROM titles) AND rec_title_id != title_id
    """).fetchnumpy()
    rows = np.searchsorted(title_ids, edges["title_id"])
    columns = np.searchsorted(title_ids, edges["rec_title_id"])
    recs = sparse.csr_matrix((np.ones(len(rows)), (rows, columns)), shape=shape)
    return recs.maximum(recs.T).tocsr()


def blended_similarity(
    graph: Graph,
    indices: np.ndarray,
    corating_weight: float = CORATING_WEIGHT,
    tmdb_weight: float = TMDB_RECS_WEIGHT,
    tone_weight: float = TONE_WEIGHT,
    content: np.ndarray | None = None,
) -> np.ndarray:
    """Similarity of every title to each title in `indices`, as a (titles, len(indices)) array.

    Values are on one absolute scale for all columns, so they can be summed
    across seeds. The feature similarity is the weighted sum of the per-type
    cosines. The scaled co-rating similarity, times `corating_weight`, is
    added only where both titles have co-rating data. A series, or a title
    newer than the MovieLens data, uses features only. With `tone_weight`, the
    sum is scaled by the tone agreement of the two titles (see TONE_WEIGHT).
    A title is never similar to itself. `content` is the `content_similarity()`
    result for the same `indices`, for a caller that has it already.
    """
    if content is None:
        content = content_similarity(graph, indices)
    tmdb = tmdb_weight and graph.tmdb_recs.nnz
    tone = tone_weight and graph.tone is not None
    if corating_weight and graph.corating.nnz:
        corating = graph.corating[indices].T.toarray() * graph.corating_scale
        corating[indices, np.arange(len(indices))] = 0
        has_corating = graph.has_corating
        both = has_corating[:, None] & has_corating[indices][None, :]
        similarity = np.where(both, content + corating_weight * corating, content)
    else:
        similarity = content.copy() if tmdb or tone else content
    if tmdb:
        similarity += tmdb_weight * graph.tmdb_recs[indices].T.toarray()
    if tone:
        similarity *= np.maximum(1 + tone_weight * (graph.tone @ graph.tone[indices].T), 0)
    return similarity


def similar(
    graph: Graph, title_id: str, count: int = 10, explain: int = 3, corating_weight: float = CORATING_WEIGHT
) -> list[Neighbor]:
    """Rank titles by blended similarity to `title_id`.

    Each neighbor lists the shared features that contribute most.
    """
    index = graph.title_index(title_id)
    scores = blended_similarity(graph, np.array([index]), corating_weight)[:, 0]

    neighbors = []
    for candidate in np.argsort(-scores)[:count]:
        if scores[candidate] <= 0:
            break
        contributions = graph.matrix_weighted[index].multiply(graph.matrix[candidate]).tocoo()
        top = contributions.col[np.argsort(-contributions.data)[:explain]]
        shared = [graph.feature_labels.get(graph.feature_ids[column], graph.feature_ids[column]) for column in top]
        neighbors.append(Neighbor(
            title_id=str(graph.title_ids[candidate]),
            score=float(scores[candidate]),
            shared=shared,
            co_raters=int(graph.co_raters[index, candidate]),
        ))
    return neighbors
