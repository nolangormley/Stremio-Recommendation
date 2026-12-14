"""Find other versions of one story (remakes, foreign versions, reboots) for the "Similar to this" list.

Two titles tell the same story when they have the same exact name (The Office, 2001 and 2005),
or when the TMDB overview of one names the other just after a remake word
("A Colombian remake of the U.S. TV show Breaking Bad"). similar_view() only compares
titles of the same kind. Exact short names ("It", "Us") match; in an overview tail,
names shorter than MIN_NAME_LENGTH are ignored because they match too much ordinary text.
"""

import re
from dataclasses import dataclass

import duckdb
import numpy as np

REMAKE_WORDS = re.compile(r"\b(?:remake|reboot|re ?imagining|re ?imagined|version|adaptation|adapted)\b")
# The other title's name must start within this many characters after the remake word.
NAME_WINDOW = 80
# Shorter names ("Us", "It") match too much ordinary text in an overview tail.
MIN_NAME_LENGTH = 4


@dataclass(frozen=True)
class RemakeIndex:
    names: list[str]  # Normalized catalog names, aligned with Graph.title_ids.
    tails: dict[int, list[str]]  # Per title index: the normalized overview text after each remake word.

    def same_story(self, seed: int, candidates: np.ndarray) -> np.ndarray:
        """A mask over `candidates`: True where the title is another version of `seed`."""
        return np.array([self._versions(seed, int(candidate)) for candidate in candidates], dtype=bool)

    def _versions(self, first: int, second: int) -> bool:
        if self.names[first] == self.names[second]:
            return True
        return self._names(first, self.names[second]) or self._names(second, self.names[first])

    def _names(self, index: int, name: str) -> bool:
        if len(name) < MIN_NAME_LENGTH:
            return False
        return any(0 <= f" {tail} ".find(f" {name} ") <= NAME_WINDOW for tail in self.tails.get(index, []))


def normalized_text(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def remake_tails(overview: str) -> list[str]:
    text = normalized_text(overview)
    return [text[match.end():].strip() for match in REMAKE_WORDS.finditer(text)]


def load_remakes(con: duckdb.DuckDBPyConnection, title_ids: np.ndarray, names: list[str]) -> RemakeIndex:
    has_text = con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'tmdb_text'").fetchone()[0]
    if not has_text:
        return RemakeIndex(names=names, tails={})
    index_of = {str(title_id): index for index, title_id in enumerate(title_ids)}
    rows = con.execute(
        "SELECT title_id, overview FROM tmdb_text WHERE regexp_matches(overview, '(?i)remake|reboot|imagin|version|adapt')"
    ).fetchall()
    tails = {}
    for title_id, overview in rows:
        found = remake_tails(overview)
        if found and title_id in index_of:
            tails[index_of[title_id]] = found
    return RemakeIndex(names=names, tails=tails)
