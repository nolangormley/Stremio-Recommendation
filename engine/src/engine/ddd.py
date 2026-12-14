"""Does The Dog Die (DDD) votes on the sexual assault topics, cached on disk.

DDD (doesthedogdie.com) has crowd yes/no votes per title and topic. The API key
allows 30 requests per minute and 5,000 per month, so each answer is kept as one
JSON file per IMDb id (the addon's /check page reads the same files), and the
backfill is slow, resumable, and stops before the monthly quota is used up.
A title costs one request (IMDb lookup), plus one (votes) when it has any votes.
"""

import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb

BASE_URL = "https://www.doesthedogdie.com"
DDD = json.loads((Path(__file__).parent / "content_warning_rules.json").read_text())["ddd"]
TOPIC_ID = str(DDD["topic_id"])
ITEM_KINDS = {15: "movie", 16: "series"}  # DDD ItemTypeId
RETRY_CODES = {429, 500, 502, 503, 504}
MAX_RETRIES = 4
BACKOFF_SECONDS = 30.0
MAX_FAILURES = 5  # The backfill stops after this many failed titles in a row.

# Fetch(path) -> (JSON body, requests left this month or None).
Fetch = Callable[[str], tuple[dict, int | None]]


class QuotaReached(Exception):
    pass


def make_fetch(api_key: str, sleep: Callable[[float], None] = time.sleep) -> Fetch:
    """A GET function for the DDD API. It retries 429 and 5xx with a growing pause."""

    def fetch(path: str) -> tuple[dict, int | None]:
        request = urllib.request.Request(
            BASE_URL + path,
            headers={"Accept": "application/json", "X-API-KEY": api_key, "User-Agent": "stremio-fork-engine"},
        )
        for attempt in range(MAX_RETRIES):
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    remaining = response.headers.get("x-ratelimit-remaining-month")
                    return json.load(response), int(remaining) if remaining else None
            except urllib.error.HTTPError as error:
                if error.code == 429 and error.headers.get("x-ratelimit-remaining-month") == "0":
                    raise QuotaReached("the DDD monthly quota is used up") from error
                if error.code not in RETRY_CODES or attempt == MAX_RETRIES - 1:
                    raise
                sleep(float(error.headers.get("Retry-After") or BACKOFF_SECONDS * 2**attempt))

    return fetch


@dataclass
class Session:
    """Paces the requests and stops when the month has `reserve` requests left."""

    fetch: Fetch
    pause: float
    reserve: int
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    requests: int = 0
    remaining: int | None = None
    last_request: float | None = None

    def get(self, path: str) -> dict:
        if self.remaining is not None and self.remaining <= self.reserve:
            raise QuotaReached(f"{self.remaining} DDD requests left this month (reserve {self.reserve})")
        if self.last_request is not None:
            wait = self.last_request + self.pause - self.clock()
            if wait > 0:
                self.sleep(wait)
        try:
            data, remaining = self.fetch(path)
        finally:
            self.last_request = self.clock()
            self.requests += 1
        if remaining is not None:
            self.remaining = remaining
        return data


@dataclass(frozen=True)
class Title:
    imdb_id: str
    name: str | None = None
    year: int | None = None
    kind: str | None = None  # "movie" or "series"


def normalized(name: str) -> str:
    """Lower case letters and digits only, without a leading article."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"^(the|a|an)\s+", "", name.lower()))


def matches(item: dict, title: Title) -> bool:
    """Whether a DDD search result is this title (for titles that DDD does not link to IMDb)."""
    if item.get("imdbId") not in (None, title.imdb_id) or not title.name:
        return False
    kind = ITEM_KINDS.get(item.get("ItemTypeId"))
    if title.kind and kind and kind != title.kind:
        return False
    if title.year and str(item.get("releaseYear")) != str(title.year):
        return False
    return normalized(item.get("name") or "") == normalized(title.name)


def find_item(session: Session, title: Title) -> dict | None:
    """The DDD item for a title: by IMDb id, else by name, year and kind."""
    items = session.get("/dddsearch?" + urllib.parse.urlencode({"imdb": title.imdb_id})).get("items") or []
    item = next((item for item in items if item.get("imdbId") == title.imdb_id), None)
    if item is None and title.name:
        items = session.get("/dddsearch?" + urllib.parse.urlencode({"q": title.name})).get("items") or []
        item = next((item for item in items if matches(item, title)), None)
    return item


def topic_votes(media: dict) -> dict[str, dict]:
    """Votes on the topics of the DDD "Sexual Assault" category, by topic id."""
    votes = {}
    for stat in media.get("topicItemStats") or []:
        topic = stat.get("topic") or {}
        if topic.get("TopicCategoryId") != DDD["category_id"]:
            continue
        entry = {"name": topic.get("name"), "yes": stat.get("yesSum") or 0, "no": stat.get("noSum") or 0}
        severity = stat.get("severity") or {}
        if severity.get("levels"):
            entry["severity"] = dict(zip(severity["levels"], severity["counts"], strict=True))
        votes[str(topic["id"])] = entry
    return votes


def fetch_record(session: Session, title: Title, now: datetime) -> dict:
    """The cache record of a title. `ddd_id` is None when DDD does not know it."""
    record = {"imdb_id": title.imdb_id, "ddd_id": None, "fetched_at": now.isoformat(timespec="seconds")}
    item = find_item(session, title)
    if item is None:
        return record
    record.update(ddd_id=item["id"], name=item.get("name"), year=item.get("releaseYear"),
                  num_ratings=item.get("numRatings") or 0, topics={})
    # A title without any rating has no votes, so the second request is skipped.
    if record["num_ratings"]:
        record["topics"] = topic_votes(session.get(f"/media/{item['id']}"))
    return record


def read_record(cache_dir: Path, imdb_id: str) -> dict | None:
    path = cache_dir / f"{imdb_id}.json"
    return json.loads(path.read_text()) if path.exists() else None


def write_record(cache_dir: Path, record: dict) -> None:
    """Atomic, so that the addon never reads a half-written file."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=cache_dir, suffix=".tmp", delete=False) as handle:
        json.dump(record, handle)
    os.replace(handle.name, cache_dir / f"{record['imdb_id']}.json")


def read_records(cache_dir: Path) -> dict[str, dict]:
    """IMDb id -> record, for every cached title. Empty without the folder."""
    if not cache_dir.is_dir():
        return {}
    records = (json.loads(path.read_text()) for path in cache_dir.glob("tt*.json"))
    return {record["imdb_id"]: record for record in records}


def is_fresh(record: dict | None, now: datetime) -> bool:
    return record is not None and datetime.fromisoformat(record["fetched_at"]) > now - timedelta(days=DDD["refresh_days"])


@dataclass(frozen=True)
class Verdict:
    level: str | None  # None when the voters say no.
    yes: int
    no: int
    severity: dict[str, int]
    ddd_id: int


def severity_level(severity: dict[str, int]) -> str:
    """The most severe level with at least `severity_min_votes` votes and `severity_share` of the severity votes."""
    total = sum(severity.values())
    for name, level in DDD["severity"]:
        count = severity.get(name, 0)
        if count >= DDD["severity_min_votes"] and count >= DDD["severity_share"] * total:
            return level
    # Assault confirmed, severity unknown.
    return DDD["unclear_severity"]


def verdict(record: dict | None) -> Verdict | None:
    """DDD's answer on "someone is sexually assaulted", or None when the votes do not decide.

    Flagged: at least `min_yes` yes votes and no fewer yes than no (a tie warns).
    Clear: at least `min_no` no votes and more no than yes. Otherwise the TMDB keywords decide.
    """
    votes = (record or {}).get("topics", {}).get(TOPIC_ID)
    if not votes:
        return None
    yes, no, severity = votes["yes"], votes["no"], votes.get("severity", {})
    if yes >= DDD["min_yes"] and yes >= no:
        return Verdict(severity_level(severity), yes, no, severity, record["ddd_id"])
    if no >= DDD["min_no"] and no > yes:
        return Verdict(None, yes, no, severity, record["ddd_id"])
    return None


def evidence(result: Verdict) -> str:
    """For example "11 of 11 DDD voters; severity votes: explicit 6"."""
    text = f"{result.yes} of {result.yes + result.no} DDD voters"
    counts = [f"{name.lower()} {count}" for name, count in result.severity.items() if count]
    return text + (f"; severity votes: {', '.join(counts)}" if counts else "")


def media_url(ddd_id: int) -> str:
    return f"{BASE_URL}/media/{ddd_id}"


def fetch_titles(session: Session, cache_dir: Path, titles: Iterable[Title], limit: int,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC), log: Callable[[str], None] = print) -> dict:
    """Fetch and cache up to `limit` titles in order. Returns counts."""
    counts = {"fetched": 0, "with_votes": 0, "not_on_ddd": 0, "failed": 0}
    failures = 0
    for title in titles:
        if counts["fetched"] >= limit:
            break
        try:
            record = fetch_record(session, title, now())
        except QuotaReached as error:
            log(f"stopped: {error}")
            break
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError) as error:
            counts["failed"] += 1
            failures += 1
            log(f"{title.imdb_id}: {error}")
            if failures >= MAX_FAILURES:
                log(f"stopped after {failures} failures in a row")
                break
            continue
        failures = 0
        write_record(cache_dir, record)
        counts["fetched"] += 1
        counts["with_votes"] += bool(record.get("topics"))
        counts["not_on_ddd"] += record["ddd_id"] is None
    return counts


def backfill_order(con: duckdb.DuckDBPyConnection, records: dict[str, dict], first: Iterable[str], now: datetime) -> list[Title]:
    """Pool titles to fetch: `first` (titles that are shown), then never fetched, then stale; most IMDb votes first."""
    rows = con.execute("SELECT title_id, name, start_year, kind FROM titles ORDER BY num_votes DESC, title_id").fetchall()
    titles = {title_id: Title(title_id, name, year, kind) for title_id, name, year, kind in rows}
    first_ids = [title_id for title_id in dict.fromkeys(first) if title_id in titles]
    first_set = set(first_ids)
    rest = [title_id for title_id in titles if title_id not in first_set]
    rest.sort(key=lambda title_id: title_id in records)  # Stable: keeps the vote order within each group.
    return [titles[title_id] for title_id in first_ids + rest if not is_fresh(records.get(title_id), now)]


def shown_ids(picks: dict) -> list[str]:
    """The IMDb ids in a picks file's rows, in file order (the Stremio rows, the because rows and the explore sample)."""
    found: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            if isinstance(node.get("id"), str) and node["id"].startswith("tt"):
                found.append(node["id"])
            for key, value in node.items():
                if key != "keywords":
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk({key: value for key, value in picks.items() if key != "keywords"})
    return list(dict.fromkeys(found))
