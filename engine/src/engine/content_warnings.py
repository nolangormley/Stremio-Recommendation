"""Content warnings per title, from TMDB keywords.

The first topic is sexual assault (ROADMAP 13a). TMDB keywords have high
precision and low recall: a flag is good evidence, but a missing flag does not
mean that a title is safe. Does The Dog Die votes are the planned second source.
"""

import json
import re
from collections.abc import Iterable
from pathlib import Path

import duckdb

# The /check page (lib/contentWarnings.js) reads the same rules, so both flag the same keywords.
RULES = json.loads((Path(__file__).parent / "content_warning_rules.json").read_text())
SEXUAL_ASSAULT = RULES["topic"]
TMDB_KEYWORD = "tmdb_keyword"

# Any keyword with a whole word from "whole_words" also counts ("rape and revenge",
# "statutory rape"), but not "grape", "drape" or "skyscraper".
WHOLE_WORDS = re.compile(r"\b(" + "|".join(map(re.escape, RULES["whole_words"])) + r")\b")
SEXUAL_ASSAULT_KEYWORDS = frozenset(RULES["keywords"])


def matching_keywords(keywords: Iterable[str]) -> list[str]:
    """The keywords that flag sexual assault, sorted."""
    return sorted({keyword for keyword in keywords if keyword in SEXUAL_ASSAULT_KEYWORDS or WHOLE_WORDS.search(keyword)})


def build(con: duckdb.DuckDBPyConnection) -> int:
    """Write content_warnings (title_id, topic, source, evidence). Returns the number of flagged titles."""
    rows = con.execute("""
        SELECT title_id, list(keyword)
        FROM titles JOIN tmdb_keywords USING (title_id)
        WHERE keyword IS NOT NULL
        GROUP BY title_id
    """).fetchall()
    warnings = []
    for title_id, keywords in rows:
        matches = matching_keywords(keywords)
        if matches:
            warnings.append((title_id, SEXUAL_ASSAULT, TMDB_KEYWORD, ", ".join(matches)))
    con.execute("CREATE OR REPLACE TABLE content_warnings (title_id VARCHAR, topic VARCHAR, source VARCHAR, evidence VARCHAR)")
    con.executemany("INSERT INTO content_warnings VALUES (?, ?, ?, ?)", warnings)
    return len(warnings)


def describe_source(source: str, evidence: str) -> str:
    return f"TMDB keyword: {evidence}" if source == TMDB_KEYWORD else evidence


def load(con: duckdb.DuckDBPyConnection) -> dict[str, list[dict]]:
    """title id -> [{"topic", "source"}], for the cards and the Stremio descriptions. Empty without the table."""
    has_table = con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'content_warnings'").fetchone()[0]
    if not has_table:
        return {}
    warnings: dict[str, list[dict]] = {}
    for title_id, topic, source, evidence in con.execute(
        "SELECT title_id, topic, source, evidence FROM content_warnings ORDER BY title_id, topic"
    ).fetchall():
        warnings.setdefault(title_id, []).append({"topic": topic, "source": describe_source(source, evidence)})
    return warnings
