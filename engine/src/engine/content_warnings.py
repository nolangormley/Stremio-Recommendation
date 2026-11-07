"""Content warnings per title, from Unconsenting Media, Does The Dog Die votes and TMDB keywords.

The topic is sexual assault (ROADMAP 13a), at one of three levels: `rape`,
`sexual_assault`, or `implied` (implied or mentioned). TMDB keywords have high
precision and low recall. DDD votes (see ddd.py) replace the keywords of a
title where the votes decide, also when the voters say no. DDD has no topic for
rape, so `rape` needs a TMDB keyword that names rape; DDD votes that confirm
an assault on screen (not only implied) keep it. Unconsenting Media entries
(see ucm.py) replace both where they decide: they are written by hand and say
whether a rape is on screen.
"""

import json
import re
from collections.abc import Iterable
from pathlib import Path

import duckdb

from engine import ddd, ucm

# The addon (lib/contentWarnings.js) reads the same rules, so both flag the same titles.
RULES = json.loads((Path(__file__).parent / "content_warning_rules.json").read_text())
SEXUAL_ASSAULT = RULES["topic"]
TMDB_KEYWORD = "tmdb_keyword"
DDD_SOURCE = "ddd"
UCM_SOURCE = "ucm"
SOURCES = (TMDB_KEYWORD, DDD_SOURCE, UCM_SOURCE)

# Any keyword with a whole word from "whole_words" also counts ("rape and revenge",
# "statutory rape"), but not "grape", "drape" or "skyscraper".
WHOLE_WORDS = re.compile(r"\b(" + "|".join(map(re.escape, RULES["whole_words"])) + r")\b")
SEXUAL_ASSAULT_KEYWORDS = frozenset(RULES["keywords"])
NOT_RAPE_KEYWORDS = frozenset(RULES["not_rape_keywords"])


def matching_keywords(keywords: Iterable[str]) -> list[str]:
    """The keywords that flag sexual assault, sorted."""
    return sorted({keyword for keyword in keywords if keyword in SEXUAL_ASSAULT_KEYWORDS or WHOLE_WORDS.search(keyword)})


def keyword_level(matches: Iterable[str]) -> str:
    """`rape` when a keyword names rape ("rape", "gang rape"; not "attempted rape"), else `sexual_assault`."""
    names_rape = any(WHOLE_WORDS.search(keyword) and keyword not in NOT_RAPE_KEYWORDS for keyword in matches)
    return "rape" if names_rape else "sexual_assault"


def build(con: duckdb.DuckDBPyConnection, ddd_records: dict[str, dict] | None = None,
          ucm_items: dict[str, dict] | None = None) -> dict[str, int]:
    """Write content_warnings (title_id, topic, level, source, evidence, url) for the pool titles.

    Returns the number of flagged titles per source.
    """
    keyword_rows = con.execute("""
        SELECT title_id, list(keyword)
        FROM titles JOIN tmdb_keywords USING (title_id)
        WHERE keyword IS NOT NULL
        GROUP BY title_id
    """).fetchall()
    keyword_matches = {title_id: matching_keywords(keywords) for title_id, keywords in keyword_rows}
    pool = {title_id for (title_id,) in con.execute("SELECT title_id FROM titles").fetchall()}
    verdicts = {title_id: ddd.verdict(record) for title_id, record in (ddd_records or {}).items() if title_id in pool}
    ucm_verdicts = {title_id: ucm.verdict(record) for title_id, record in (ucm_items or {}).items() if title_id in pool}

    warnings = []
    for title_id in sorted(pool):
        ucm_result = ucm_verdicts.get(title_id)
        result = verdicts.get(title_id)
        matches = keyword_matches.get(title_id)
        if ucm_result is not None:
            if ucm_result.level:
                warnings.append((title_id, SEXUAL_ASSAULT, ucm_result.level, UCM_SOURCE, ucm.evidence(ucm_result), ucm_result.url))
        elif result is not None:
            if result.level == "sexual_assault" and matches and keyword_level(matches) == "rape":
                evidence = f"TMDB keyword: {', '.join(matches)}; {ddd.evidence(result)}"
                warnings.append((title_id, SEXUAL_ASSAULT, "rape", DDD_SOURCE, evidence, ddd.media_url(result.ddd_id)))
            elif result.level:
                warnings.append((title_id, SEXUAL_ASSAULT, result.level, DDD_SOURCE, ddd.evidence(result), ddd.media_url(result.ddd_id)))
        elif matches:
            warnings.append((title_id, SEXUAL_ASSAULT, keyword_level(matches), TMDB_KEYWORD, ", ".join(matches), None))
    con.execute("""CREATE OR REPLACE TABLE content_warnings
        (title_id VARCHAR, topic VARCHAR, level VARCHAR, source VARCHAR, evidence VARCHAR, url VARCHAR)""")
    con.executemany("INSERT INTO content_warnings VALUES (?, ?, ?, ?, ?, ?)", warnings)
    return {source: sum(row[3] == source for row in warnings) for source in SOURCES}


def describe_source(source: str, evidence: str) -> str:
    return f"TMDB keyword: {evidence}" if source == TMDB_KEYWORD else evidence


def load(con: duckdb.DuckDBPyConnection) -> dict[str, list[dict]]:
    """title id -> [{"topic", "level", "source", "url"?}], for the cards and the Stremio rows. Empty without the table."""
    has_table = con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'content_warnings'").fetchone()[0]
    if not has_table:
        return {}
    warnings: dict[str, list[dict]] = {}
    for title_id, topic, level, source, evidence, url in con.execute(
        "SELECT title_id, topic, level, source, evidence, url FROM content_warnings ORDER BY title_id, topic"
    ).fetchall():
        warning = {"topic": topic, "level": level, "source": describe_source(source, evidence)}
        if url is not None:
            warning["url"] = url
        warnings.setdefault(title_id, []).append(warning)
    return warnings
