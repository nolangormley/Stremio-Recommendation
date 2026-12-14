import io
import json
import urllib.error
from datetime import UTC, datetime, timedelta
from email.message import Message

import pytest

from engine import ucm

NOW = datetime(2026, 11, 7, tzinfo=UTC)
NO_FLAGS = {"no_rape": False, "rape_mentioned": False, "sexual_harassment": False, "adult_teen_relationship": False,
            "child_sexual_abuse": False, "incest": False, "attempted_rape": False, "rape_offscreen": False, "rape_onscreen": False}


def item(item_id: int, imdb_id: str | None, item_type: str = "movie", match: str | None = "year", **flags: bool) -> dict:
    return {"id": item_id, "title": f"Title {item_id}", "year": 2000, "type": item_type, "severity": "red",
            "flags": {**NO_FLAGS, **flags}, "imdb_id": imdb_id, "imdb_match": match,
            "source_url": f"https://www.unconsentingmedia.org/items/{item_id}"}


def record(*flags: str) -> dict:
    return {"imdb_id": "tt1", "ucm_id": 7, "flags": sorted(flags), "url": "https://www.unconsentingmedia.org/items/7"}


class FakeApi:
    def __init__(self, pages: dict[str, list[dict]]):
        self.pages = pages
        self.paths: list[str] = []

    def __call__(self, path: str) -> dict:
        self.paths.append(path)
        if path == "/v1/meta":
            return {"source_updated_at": "2026-11-04T06:01:07.000Z"}
        query = dict(part.split("=") for part in path.split("?")[1].split("&"))
        items = self.pages[query["type"]]
        offset = int(query["offset"])
        return {"total": len(items), "items": items[offset:offset + int(query["limit"])]}


def test_sync_pages_through_movies_and_series_and_keeps_items_with_an_imdb_id(monkeypatch):
    monkeypatch.setattr(ucm, "PAGE_SIZE", 2)
    api = FakeApi({
        "movie": [item(1, "tt1", rape_onscreen=True), item(2, None), item(3, "tt3", no_rape=True)],
        "tv": [item(4, "tt4", "tv", sexual_harassment=True)],
    })
    data = ucm.sync(api, pause=0, sleep=lambda seconds: None, now=lambda: NOW)
    assert sorted(data["items"]) == ["tt1", "tt3", "tt4"]
    assert data["items"]["tt4"] == {"imdb_id": "tt4", "ucm_id": 4, "title": "Title 4", "year": 2000, "kind": "series",
                                    "severity": "red", "flags": ["sexual_harassment"],
                                    "url": "https://www.unconsentingmedia.org/items/4", "imdb_match": "year"}
    assert data["requests"] == 4  # meta, two movie pages, one series page.
    assert data["fetched_at"] == NOW.isoformat(timespec="seconds")
    assert data["source_updated_at"] == "2026-11-04T06:01:07.000Z"


def test_sync_prefers_the_better_imdb_match_when_two_items_share_an_id():
    api = FakeApi({"movie": [item(5, "tt1", match="title"), item(9, "tt1", match="year"), item(2, "tt1", match="title")], "tv": []})
    data = ucm.sync(api, pause=0, sleep=lambda seconds: None, now=lambda: NOW)
    assert data["items"]["tt1"]["ucm_id"] == 9


def test_make_fetch_sends_the_key_and_retries_a_429(monkeypatch):
    calls = []

    def urlopen(request, timeout):
        calls.append(request)
        if len(calls) == 1:
            headers = Message()
            headers["Retry-After"] = "2"
            raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", headers, None)
        return io.BytesIO(json.dumps({"ok": True}).encode())

    monkeypatch.setattr(ucm.urllib.request, "urlopen", urlopen)
    pauses = []
    fetch = ucm.make_fetch("https://example.org/ucm/", "secret", sleep=pauses.append)
    assert fetch("/v1/meta") == {"ok": True}
    assert calls[0].full_url == "https://example.org/ucm/v1/meta"
    assert calls[0].get_header("X-api-key") == "secret"
    assert pauses == [2.0]


def test_make_fetch_raises_other_errors(monkeypatch):
    def urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", Message(), None)

    monkeypatch.setattr(ucm.urllib.request, "urlopen", urlopen)
    with pytest.raises(urllib.error.HTTPError):
        ucm.make_fetch("https://example.org", None)("/v1/meta")


@pytest.mark.parametrize(("flags", "level"), [
    (("rape_onscreen", "rape_offscreen", "attempted_rape"), "rape"),
    (("attempted_rape", "rape_offscreen"), "sexual_assault"),
    (("child_sexual_abuse", "rape_mentioned"), "sexual_assault"),
    (("sexual_harassment", "rape_mentioned"), "implied"),
    (("rape_offscreen", "rape_mentioned"), "implied"),
    (("no_rape", "rape_mentioned"), "implied"),
])
def test_verdict_takes_the_first_flag_in_the_level_order(flags, level):
    assert ucm.verdict(record(*flags)).level == level


def test_verdict_clears_a_title_with_no_rape_and_no_level_flag():
    result = ucm.verdict(record("no_rape", "incest"))
    assert result.level is None
    assert ucm.evidence(result) == "Unconsenting Media: incest, no rape"


def test_verdict_does_not_decide_without_a_level_flag_or_no_rape():
    assert ucm.verdict(record("incest")) is None
    assert ucm.verdict(record("sexual_harassment")) is None
    assert ucm.verdict(record()) is None
    assert ucm.verdict(None) is None


def test_evidence_names_the_true_flags_without_no_rape_when_flagged():
    result = ucm.verdict(record("no_rape", "rape_mentioned"))
    assert ucm.evidence(result) == "Unconsenting Media: rape mentioned"
    assert result.url == "https://www.unconsentingmedia.org/items/7"


def test_write_cache_and_read_items_round_trip(tmp_path):
    path = tmp_path / "ucm.json"
    assert ucm.read_items(path) == {}
    assert not ucm.is_fresh(path, NOW)
    ucm.write_cache(path, {"fetched_at": NOW.isoformat(), "items": {"tt1": record("rape_onscreen")}})
    assert ucm.read_items(path)["tt1"]["flags"] == ["rape_onscreen"]
    assert ucm.is_fresh(path, NOW + timedelta(days=6))
    assert not ucm.is_fresh(path, NOW + timedelta(days=8))


def test_dirty_ucm_cache_retries_the_warnings_rebuild(tmp_path, monkeypatch):
    import duckdb
    from engine import cli

    monkeypatch.setenv("UCM_API_URL", "https://example.org")
    cache = tmp_path / "ucm.json"
    ucm.write_cache(cache, {"fetched_at": datetime.now(UTC).isoformat(), "items": {}})
    dirty = cache.with_name(cache.name + ".warnings-dirty")
    dirty.write_text("1")
    calls = []
    monkeypatch.setattr(cli, "build_warnings", lambda ddd_cache, cache_path: calls.append(cache_path))
    cli.run_ucm_sync(cache, tmp_path / "ddd", 0, False)
    assert calls == [cache]
    assert not dirty.exists()

    dirty.write_text("1")
    def fail(ddd_cache, cache_path):
        raise duckdb.IOException("busy")
    monkeypatch.setattr(cli, "build_warnings", fail)
    cli.run_ucm_sync(cache, tmp_path / "ddd", 0, False)
    assert dirty.exists()
