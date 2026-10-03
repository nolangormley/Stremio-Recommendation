"""Title-feature graph: titles linked to the people and genres they share.

The graph is a sparse matrix with one row per title and one column per
feature. A feature is a person or a genre.
"""

from dataclasses import dataclass, replace

import duckdb
import numpy as np
from scipy import sparse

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
# Share of the similarity that comes from MovieLens co-ratings; the rest comes from shared features.
# Tuned with `engine evaluate` on 2026-10-03.
CORATING_MIX = 0.25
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
    # Multiplies co-rating similarity onto the scale of feature similarity.
    corating_scale: float = 1.0

    @property
    def presence(self) -> sparse.csr_matrix:
        return (self.matrix > 0).astype(np.float64)

    @property
    def has_corating(self) -> np.ndarray:
        return np.diff(self.corating.indptr) > 0

    def title_index(self, title_id: str) -> int:
        matches = np.flatnonzero(self.title_ids == title_id)
        if not matches.size:
            raise KeyError(title_id)
        return int(matches[0])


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


def build(con: duckdb.DuckDBPyConnection) -> int:
    """Write the weighted edges to the graph_edges table. Returns the edge count.

    The weight of an edge is the role weight multiplied by the IDF of the
    feature. Thus prolific people and broad genres link titles less strongly.
    A feature that has only one title links nothing, so it is removed.
    Keyword edges are included when the TMDB tables exist.
    """
    keyword_edges = f"""
        UNION ALL
        SELECT DISTINCT tmdb_keywords.title_id, 'keyword:' || tmdb_keywords.keyword_id, {KEYWORD_WEIGHT}
        FROM tmdb_keywords SEMI JOIN titles USING (title_id)
    """ if _has_table(con, "tmdb_keywords") else ""

    con.execute(f"""
        CREATE OR REPLACE TABLE graph_edges AS
        WITH role_weights(role, weight) AS (VALUES {_values(ROLE_WEIGHTS)}),
        person_edges AS (
            SELECT credits.title_id, 'person:' || credits.person_id AS feature_id,
                max(CASE WHEN credits.role = 'actor' THEN {_actor_weight_sql()} ELSE role_weights.weight END) AS weight
            FROM credits JOIN role_weights USING (role)
            GROUP BY ALL
        ),
        genre_edges AS (
            SELECT title_id, 'genre:' || unnest(genres) AS feature_id, {GENRE_WEIGHT} AS weight
            FROM titles WHERE genres IS NOT NULL
        ),
        edges AS (SELECT * FROM person_edges UNION ALL SELECT * FROM genre_edges {keyword_edges}),
        document_frequency AS (
            SELECT feature_id, count(*) AS title_count FROM edges GROUP BY feature_id HAVING count(*) >= 2
        ),
        total AS (SELECT count(*) AS title_count FROM titles)
        SELECT edges.title_id, edges.feature_id,
            edges.weight * ln(total.title_count / document_frequency.title_count) AS weight
        FROM edges JOIN document_frequency USING (feature_id), total
        WHERE document_frequency.title_count < total.title_count
    """)
    return con.execute("SELECT count(*) FROM graph_edges").fetchone()[0]


def load(con: duckdb.DuckDBPyConnection) -> Graph:
    title_ids = np.array([row[0] for row in con.execute("SELECT title_id FROM titles ORDER BY title_id").fetchall()])
    edges = con.execute("SELECT title_id, feature_id, weight FROM graph_edges").fetchnumpy()

    feature_ids, columns = np.unique(edges["feature_id"], return_inverse=True)
    rows = np.searchsorted(title_ids, edges["title_id"])
    matrix = sparse.csr_matrix(
        (edges["weight"], (rows, columns)), shape=(len(title_ids), len(feature_ids)), dtype=np.float64
    )

    norms = np.sqrt(np.asarray(matrix.multiply(matrix).sum(axis=1)).ravel())
    norms[norms == 0] = 1
    matrix = sparse.diags(1 / norms) @ matrix

    labels = dict(con.execute("""
        SELECT 'person:' || person_id, name FROM people
        WHERE 'person:' || person_id IN (SELECT DISTINCT feature_id FROM graph_edges)
        UNION ALL
        SELECT DISTINCT feature_id, replace(feature_id, 'genre:', '') FROM graph_edges WHERE feature_id LIKE 'genre:%'
    """).fetchall())
    if _has_table(con, "tmdb_keywords"):
        labels.update(con.execute(
            "SELECT DISTINCT 'keyword:' || keyword_id, '#' || keyword FROM tmdb_keywords"
        ).fetchall())
    corating, co_raters = _load_corating(con, title_ids)
    title_graph = Graph(
        matrix=matrix.tocsr(),
        title_ids=title_ids,
        feature_ids=feature_ids,
        feature_labels=labels,
        corating=corating,
        co_raters=co_raters,
    )
    return replace(title_graph, corating_scale=_corating_scale(title_graph))


def _corating_scale(graph: Graph) -> float:
    """Ratio of the median best-neighbor score of each signal.

    With this factor, a typical co-rating match and a typical feature match
    have the same weight before CORATING_MIX is applied.
    """
    rated = np.flatnonzero(graph.has_corating)
    if not rated.size:
        return 1.0
    sample = np.random.default_rng(0).choice(rated, min(SCALE_SAMPLE, rated.size), replace=False)
    content = _content_similarity(graph, sample).max(axis=0)
    corating = graph.corating[sample].max(axis=1).toarray().ravel()
    content_median, corating_median = np.median(content), np.median(corating)
    return float(content_median / corating_median) if content_median > 0 and corating_median > 0 else 1.0


def _content_similarity(graph: Graph, indices: np.ndarray) -> np.ndarray:
    """Shrunk feature cosine of every title to each title in `indices`, without self matches."""
    cosine = (graph.matrix @ graph.matrix[indices].T).toarray()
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


def blended_similarity(graph: Graph, indices: np.ndarray, mix: float = CORATING_MIX) -> np.ndarray:
    """Similarity of every title to each title in `indices`, as a (titles, len(indices)) array.

    Values are on one absolute scale for all columns, so they can be summed
    across seeds. The co-ratings are blended in only where both titles have
    co-rating data. A series, or a title newer than the MovieLens data, uses
    features only and is not penalized for the missing signal. A title is
    never similar to itself.
    """
    content = _content_similarity(graph, indices)
    corating = graph.corating[indices].T.toarray() * graph.corating_scale
    corating[indices, np.arange(len(indices))] = 0
    has_corating = graph.has_corating
    both = has_corating[:, None] & has_corating[indices][None, :]
    return np.where(both, (1 - mix) * content + mix * corating, content)


def similar(
    graph: Graph, title_id: str, count: int = 10, explain: int = 3, mix: float = CORATING_MIX
) -> list[Neighbor]:
    """Rank titles by blended similarity to `title_id`.

    Each neighbor lists the shared features that contribute most.
    """
    index = graph.title_index(title_id)
    row = graph.matrix[index]
    scores = blended_similarity(graph, np.array([index]), mix)[:, 0]

    neighbors = []
    for candidate in np.argsort(-scores)[:count]:
        if scores[candidate] <= 0:
            break
        contributions = row.multiply(graph.matrix[candidate]).tocoo()
        top = contributions.col[np.argsort(-contributions.data)[:explain]]
        shared = [graph.feature_labels.get(graph.feature_ids[column], graph.feature_ids[column]) for column in top]
        neighbors.append(Neighbor(
            title_id=str(graph.title_ids[candidate]),
            score=float(scores[candidate]),
            shared=shared,
            co_raters=int(graph.co_raters[index, candidate]),
        ))
    return neighbors
