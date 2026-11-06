import io
import json
import urllib.error
from datetime import UTC, datetime, timedelta
from email.message import Message

import duckdb
import pytest

from engine import ddd

NOW = datetime(2026, 11, 6, tzinfo=UTC)


def media(yes: int, no: int, severity: list[int] | None = None) -> dict:
    stat = {"yesSum": yes, "noSum": no, "topic": {"id": 182, "name": "someone is sexually assaulted", "TopicCategoryId": 50}}
    if severity is not None:
        stat["severity"] = {"levels": ["Implied", "Groping", "Explicit"], "counts": severity}
    other = {"yesSum": 9, "noSum": 0, "topic": {"id": 153, "name": "a dog dies", "TopicCategoryId": 2}}
    return {"topicItemStats": [stat, other]}


class FakeApi:
    def __init__(self, responses: dict[str, dict], remaining: int | None = 4000):
        self.responses = responses
        self.remaining = remaining
        self.paths: list[str] = []

    def __call__(self, path: str) -> tuple[dict, int | None]:
        self.paths.append(path)
        return self.responses.get(path, {"items": []}), self.remaining


def session(api: FakeApi, reserve: int = 0) -> ddd.Session:
    return ddd.Session(api, pause=0, reserve=reserve, sleep=lambda seconds: None)


def record(yes: int, no: int, severity: dict | None = None) -> dict:
    votes = {"yes": yes, "no": no, **({"severity": severity} if severity is not None else {})}
    return {"imdb_id": "tt1", "ddd_id": 7, "topics": {"182": votes}}


def test_fetch_record_looks_up_the_imdb_id_and_keeps_the_sexual_assault_topics():
    api = FakeApi({
        "/dddsearch?imdb=tt0094608": {"items": [{"id": 15814, "name": "The Accused", "releaseYear": "1988", "imdbId": "tt0094608", "numRatings": 176}]},
        "/media/15814": media(11, 0, [0, 0, 6]),
    })
    result = ddd.fetch_record(session(api), ddd.Title("tt0094608", "The Accused", 1988, "movie"), NOW)
    assert result["ddd_id"] == 15814
    assert result["topics"] == {"182": {"name": "someone is sexually assaulted", "yes": 11, "no": 0,
                                        "severity": {"Implied": 0, "Groping": 0, "Explicit": 6}}}
    assert api.paths == ["/dddsearch?imdb=tt0094608", "/media/15814"]


def test_fetch_record_skips_the_votes_request_for_a_title_without_ratings():
    api = FakeApi({"/dddsearch?imdb=tt5": {"items": [{"id": 5, "name": "New", "imdbId": "tt5", "numRatings": 0}]}})
    result = ddd.fetch_record(session(api), ddd.Title("tt5"), NOW)
    assert (result["ddd_id"], result["topics"]) == (5, {})
    assert api.paths == ["/dddsearch?imdb=tt5"]


def test_fetch_record_falls_back_to_name_year_and_kind():
    items = [
        {"id": 1, "name": "Accused", "releaseYear": "1988", "ItemTypeId": 16, "imdbId": None, "numRatings": 3},
        {"id": 2, "name": "The Accused", "releaseYear": "1988", "ItemTypeId": 15, "imdbId": "tt999", "numRatings": 3},
        {"id": 3, "name": "Accused", "releaseYear": "1988", "ItemTypeId": 15, "imdbId": None, "numRatings": 3},
    ]
    api = FakeApi({"/dddsearch?q=The+Accused": {"items": items}, "/media/3": media(2, 0)})
    result = ddd.fetch_record(session(api), ddd.Title("tt0094608", "The Accused", 1988, "movie"), NOW)
    assert result["ddd_id"] == 3  # 1 is a series, 2 is linked to another IMDb id.


def test_fetch_record_without_a_match_is_cached_as_not_on_ddd():
    result = ddd.fetch_record(session(FakeApi({})), ddd.Title("tt8", "Unknown", 2020, "movie"), NOW)
    assert result == {"imdb_id": "tt8", "ddd_id": None, "fetched_at": "2026-11-06T00:00:00+00:00"}


def test_session_paces_requests_and_stops_at_the_reserve():
    clock = iter([0.0, 1.0, 6.0]).__next__
    waits: list[float] = []
    paced = ddd.Session(FakeApi({}, remaining=1000), pause=5, reserve=999, sleep=waits.append, clock=clock)
    paced.get("/a")
    paced.get("/b")
    assert waits == [4.0]
    paced.remaining = 999
    with pytest.raises(ddd.QuotaReached):
        paced.get("/c")


def http_error(code: int, headers: dict[str, str]) -> urllib.error.HTTPError:
    message = Message()
    for key, value in headers.items():
        message[key] = value
    return urllib.error.HTTPError("https://example.test", code, "error", message, io.BytesIO(b""))


class FakeResponse(io.BytesIO):
    headers = {"x-ratelimit-remaining-month": "4321"}


def test_make_fetch_retries_429_and_stops_when_the_month_is_used_up(monkeypatch):
    answers = [http_error(429, {"Retry-After": "2"}), FakeResponse(json.dumps({"items": []}).encode())]

    def urlopen(request, timeout):
        assert request.get_header("X-api-key") == "secret"
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(ddd.urllib.request, "urlopen", urlopen)
    waits: list[float] = []
    assert ddd.make_fetch("secret", sleep=waits.append)("/x") == ({"items": []}, 4321)
    assert waits == [2.0]

    answers[:] = [http_error(429, {"x-ratelimit-remaining-month": "0"})]
    with pytest.raises(ddd.QuotaReached):
        ddd.make_fetch("secret", sleep=waits.append)("/x")


@pytest.mark.parametrize(("yes", "no", "severity", "level"), [
    (11, 0, {"Implied": 0, "Groping": 0, "Explicit": 6}, "sexual_assault"),  # DDD has no rape topic.
    (9, 1, {"Implied": 10, "Groping": 0, "Explicit": 5}, "sexual_assault"),  # 5 of 15 severity votes is a third.
    (5, 1, {"Implied": 5, "Groping": 0, "Explicit": 1}, "implied"),
    (3, 0, {"Implied": 1, "Groping": 5, "Explicit": 0}, "sexual_assault"),
    (7, 2, {"Implied": 1, "Groping": 0, "Explicit": 2}, "sexual_assault"),  # Too few severity votes to pick a level.
    (2, 2, None, "sexual_assault"),  # A tie warns; no severity votes.
])
def test_verdict_flags_with_the_most_severe_level_that_has_enough_votes(yes, no, severity, level):
    assert ddd.verdict(record(yes, no, severity)).level == level


def test_verdict_clears_with_two_no_votes_and_is_undecided_on_few_votes():
    assert ddd.verdict(record(0, 3)).level is None
    assert ddd.verdict(record(1, 0)) is None
    assert ddd.verdict(record(1, 1)) is None
    assert ddd.verdict({"imdb_id": "tt1", "ddd_id": None}) is None
    assert ddd.verdict(None) is None


def test_evidence_names_the_votes_and_the_severity():
    result = ddd.verdict(record(11, 1, {"Implied": 2, "Groping": 0, "Explicit": 6}))
    assert ddd.evidence(result) == "11 of 12 DDD voters; severity votes: implied 2, explicit 6"


def test_records_round_trip_and_freshness(tmp_path):
    ddd.write_record(tmp_path, {"imdb_id": "tt1", "ddd_id": None, "fetched_at": NOW.isoformat()})
    assert ddd.read_records(tmp_path)["tt1"]["ddd_id"] is None
    assert ddd.read_record(tmp_path, "tt2") is None
    assert ddd.is_fresh(ddd.read_record(tmp_path, "tt1"), NOW + timedelta(days=89))
    assert not ddd.is_fresh(ddd.read_record(tmp_path, "tt1"), NOW + timedelta(days=91))
    assert ddd.read_records(tmp_path / "missing") == {}


def test_backfill_order_puts_shown_titles_first_then_unfetched_then_stale():
    old = (NOW - timedelta(days=200)).isoformat()
    records = {"tt1": {"fetched_at": NOW.isoformat()}, "tt2": {"fetched_at": old}}
    with duckdb.connect() as con:
        con.execute("CREATE TABLE titles (title_id VARCHAR, name VARCHAR, start_year INTEGER, kind VARCHAR, num_votes INTEGER)")
        con.execute("""INSERT INTO titles VALUES ('tt1', 'One', 2001, 'movie', 900), ('tt2', 'Two', 2002, 'movie', 800),
            ('tt3', 'Three', 2003, 'series', 700), ('tt4', 'Four', 2004, 'movie', 600)""")
        order = ddd.backfill_order(con, records, ["tt4", "tt1", "tt404"], NOW)
    assert [title.imdb_id for title in order] == ["tt4", "tt3", "tt2"]
    assert order[1] == ddd.Title("tt3", "Three", 2003, "series")


def test_fetch_titles_caches_each_title_and_stops_at_the_quota(tmp_path):
    api = FakeApi({"/dddsearch?imdb=tt1": {"items": [{"id": 1, "imdbId": "tt1", "numRatings": 2}]}, "/media/1": media(2, 0)},
                  remaining=10)
    titles = [ddd.Title("tt1"), ddd.Title("tt2"), ddd.Title("tt3")]
    counts = ddd.fetch_titles(session(api, reserve=8), tmp_path, titles, limit=5, now=lambda: NOW, log=lambda line: None)
    assert counts == {"fetched": 3, "with_votes": 1, "not_on_ddd": 2, "failed": 0}
    api.remaining = 8
    counts = ddd.fetch_titles(session(api, reserve=8), tmp_path, [ddd.Title("tt4"), ddd.Title("tt5")], limit=5,
                              now=lambda: NOW, log=lambda line: None)
    assert counts["fetched"] == 1  # The first answer says 8 left, so the second title is not asked.
    assert sorted(ddd.read_records(tmp_path)) == ["tt1", "tt2", "tt3", "tt4"]
    assert ddd.read_records(tmp_path)["tt1"]["topics"]["182"]["yes"] == 2


def test_shown_ids_walks_the_rows_and_skips_the_warnings_map():
    picks = {
        "profiles": {"sam": {"movie": [{"id": "tt1"}], "because": {"movie": [{"seed": {"id": "tt2"}, "picks": [{"id": "tt3"}]}]}}},
        "household": {"series": [{"id": "tt1"}, {"id": "tt4"}]},
        "warnings": {"tt9": [{"topic": "sexual assault"}]},
    }
    assert ddd.shown_ids(picks) == ["tt1", "tt2", "tt3", "tt4"]


def test_normalized_drops_a_leading_article_word_only():
    assert ddd.normalized("The Accused") == ddd.normalized("Accused") == "accused"
    assert ddd.normalized("An American Werewolf in London") == "americanwerewolfinlondon"
    assert ddd.normalized("Anora") == "anora"
