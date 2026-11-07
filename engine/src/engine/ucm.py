"""Unconsenting Media (UCM) entries on sexual violence, cached on disk.

Unconsenting Media (unconsentingmedia.org) is a volunteer database: one written
entry per title, with yes/no flags such as rape on screen, rape off screen and
attempted rape. A mirror API (`UCM_API_URL`, `UCM_API_KEY`) serves the entries
with IMDb ids. It allows 20 requests per minute, so `sync()` reads all movie and
series entries in pages of 50 (about 270 requests) and keeps them in one JSON
file keyed by IMDb id. The addon reads the same file.
"""

import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

UCM = json.loads((Path(__file__).parent / "content_warning_rules.json").read_text())["ucm"]
KINDS = {"movie": "movie", "tv": "series"}  # UCM item type -> engine kind
PAGE_SIZE = 50  # The API maximum.
RETRY_CODES = {429, 500, 502, 503, 504}
MAX_RETRIES = 4
BACKOFF_SECONDS = 30.0
# IMDb match quality from the mirror, best first.
MATCH_ORDER = {"year": 0, "title": 1}

# Fetch(path) -> JSON body.
Fetch = Callable[[str], dict]


def make_fetch(base_url: str, api_key: str | None, sleep: Callable[[float], None] = time.sleep) -> Fetch:
    """A GET function for the UCM mirror. It retries 429 and 5xx with a growing pause."""
    headers = {"Accept": "application/json", "User-Agent": "stremio-fork-engine"}
    if api_key:
        headers["X-API-Key"] = api_key

    def fetch(path: str) -> dict:
        request = urllib.request.Request(base_url.rstrip("/") + path, headers=headers)
        for attempt in range(MAX_RETRIES):
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                if error.code not in RETRY_CODES or attempt == MAX_RETRIES - 1:
                    raise
                sleep(float(error.headers.get("Retry-After") or BACKOFF_SECONDS * 2**attempt))
    return fetch


def to_record(item: dict) -> dict:
    """The cached fields of a UCM item. `flags` holds the names of the true flags."""
    return {
        "imdb_id": item["imdb_id"],
        "ucm_id": item["id"],
        "title": item.get("title"),
        "year": item.get("year"),
        "kind": KINDS[item["type"]],
        "severity": item.get("severity"),
        "flags": sorted(name for name, value in (item.get("flags") or {}).items() if value),
        "url": item.get("source_url"),
        "imdb_match": item.get("imdb_match"),
    }


def rank(record: dict) -> tuple[int, int]:
    """Lower is better: the IMDb match quality, then the UCM id."""
    return MATCH_ORDER.get(record["imdb_match"], len(MATCH_ORDER)), record["ucm_id"]


def sync(fetch: Fetch, pause: float, sleep: Callable[[float], None] = time.sleep,
         now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> dict:
    """All movie and series entries with an IMDb id: {"fetched_at", "source_updated_at", "requests", "items": {imdb id: record}}."""
    meta = fetch("/v1/meta")
    requests = 1
    records: dict[str, dict] = {}
    for item_type in KINDS:
        offset, total = 0, None
        while total is None or offset < total:
            sleep(pause)
            page = fetch("/v1/items?" + urllib.parse.urlencode({"type": item_type, "limit": PAGE_SIZE, "offset": offset}))
            requests += 1
            total = page["total"]
            for item in page["items"]:
                if item.get("imdb_id"):
                    record = to_record(item)
                    old = records.get(record["imdb_id"])
                    if old is None or rank(record) < rank(old):
                        records[record["imdb_id"]] = record
            offset += PAGE_SIZE
    return {"fetched_at": now().isoformat(timespec="seconds"), "source_updated_at": meta.get("source_updated_at"),
            "requests": requests, "items": records}


def write_cache(path: Path, data: dict) -> None:
    """Atomic, so that the addon never reads a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, suffix=".tmp", delete=False) as handle:
        json.dump(data, handle)
    os.replace(handle.name, path)


def read_items(path: Path) -> dict[str, dict]:
    """IMDb id -> record. Empty without the file."""
    return json.loads(path.read_text())["items"] if path.exists() else {}


def is_fresh(path: Path, now: datetime) -> bool:
    if not path.exists():
        return False
    fetched_at = datetime.fromisoformat(json.loads(path.read_text())["fetched_at"])
    return fetched_at > now - timedelta(days=UCM["refresh_days"])


@dataclass(frozen=True)
class Verdict:
    level: str | None  # None when the entry says there is no rape.
    flags: tuple[str, ...]
    ucm_id: int
    url: str | None


def level_of(flags: set[str]) -> str | None:
    """The level of the first true flag in the `levels` order. A flag with level null (harassment) does not decide."""
    return next((level for flag, level in UCM["levels"] if flag in flags and level), None)


def verdict(record: dict | None) -> Verdict | None:
    """UCM's answer, or None when the entry does not decide.

    Flagged: a flag in `levels` is true (the first one gives the level).
    Clear: `no_rape` is true and no flag in `levels` is.
    Otherwise (for example incest only) DDD or the TMDB keywords decide.
    """
    if not record:
        return None
    flags = set(record["flags"])
    level = level_of(flags)
    if level is None and "no_rape" not in flags:
        return None
    return Verdict(level, tuple(record["flags"]), record["ucm_id"], record["url"])


def evidence(result: Verdict) -> str:
    """For example "Unconsenting Media: rape on screen, attempted rape", in the `flag_names` order."""
    flags = set(result.flags) if result.level is None else set(result.flags) - {"no_rape"}
    names = [name for flag, name in UCM["flag_names"].items() if flag in flags]
    return f"Unconsenting Media: {', '.join(names)}"
