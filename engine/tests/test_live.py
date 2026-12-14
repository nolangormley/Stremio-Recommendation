import json
import os
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

import duckdb
import pytest

from engine import graph, live, live_marks, recommend, vibes

# (title_id, kind, name, genres, year, runtime, avg_rating)
TITLES = [
    ("a1", "movie", "Seed Thriller", ["Thriller"], 2010, 110, 8.0),
    ("a2", "movie", "Similar Thriller", ["Thriller"], 2012, 95, 7.5),
    ("a3", "movie", "Old Thriller", ["Thriller", "Crime"], 1975, 130, 7.2),
    ("b1", "movie", "Seed Comedy", ["Comedy"], 2018, 100, 7.0),
    ("b2", "movie", "Similar Comedy", ["Comedy"], 2019, 90, 6.8),
    ("b3", "movie", "Bad Comedy", ["Comedy"], 2020, 85, 4.0),
    ("s1", "series", "Thriller Show", ["Thriller"], 2016, 50, 8.2),
    ("s2", "series", "Comedy Show", ["Comedy"], 2021, 25, 7.9),
    ("s3", "series", "Show Without Runtime", ["Comedy"], 2022, None, 7.1),
]
CREDITS = [
    *[(title, "director_a", "director") for title in ("a1", "a2", "a3", "s1")],
    *[(title, "director_b", "director") for title in ("b1", "b2", "b3", "s2", "s3")],
]


@pytest.fixture
def paths(tmp_path):
    db_path = tmp_path / "engine.duckdb"
    with duckdb.connect(db_path) as con:
        con.execute("""CREATE TABLE titles (title_id VARCHAR, kind VARCHAR, name VARCHAR, genres VARCHAR[],
            start_year INTEGER, runtime_minutes INTEGER, avg_rating DOUBLE, num_votes INTEGER)""")
        con.executemany("INSERT INTO titles VALUES (?, ?, ?, ?, ?, ?, ?, 50000)", TITLES)
        con.execute("CREATE TABLE credits (title_id VARCHAR, person_id VARCHAR, role VARCHAR, billing INTEGER)")
        con.executemany("INSERT INTO credits VALUES (?, ?, ?, NULL)", CREDITS)
        con.execute("CREATE TABLE people (person_id VARCHAR, name VARCHAR)")
        con.executemany("INSERT INTO people VALUES (?, ?)", [("director_a", "A"), ("director_b", "B")])
        con.execute(f"CREATE TABLE title_vibes (title_id VARCHAR, tokens INTEGER, {', '.join(f'{emotion} DOUBLE' for emotion in vibes.EMOTIONS)}, tags VARCHAR[])")
        con.executemany(
            f"INSERT INTO title_vibes VALUES (?, 50, {', '.join('0' for _ in vibes.EMOTIONS)}, ?)",
            [("a2", ["tense"]), ("a3", ["tense", "grim"]), ("b2", ["joyful"])],
        )
        graph.build(con)
    ratings = tmp_path / "ratings.json"
    ratings.write_text(json.dumps({"profiles": {
        "alex": {"a1": {"rating": 9}, "b1": {"rating": 5}, "x0": {"rating": 7}},
        "sam": {"b1": {"rating": 9}, "a1": {"rating": 5}, "x0": {"rating": 7}},
    }}))
    watched = tmp_path / "watched.json"
    watched.write_text("[]")
    return db_path, ratings, watched


@pytest.fixture
def engine(paths):
    return live.LiveEngine(*paths)


def ids(response):
    return [pick["id"] for pick in response["picks"]]


def test_taste_ranks_and_explains(engine):
    response = engine.recommend(live.Request(members=["alex"], kind="movie", count=5))
    assert ids(response)[0] == "a2"
    assert response["picks"][0]["because"] == ["Seed Thriller"]
    # Judged titles are left out. A badly reviewed title is not (no IMDb floor).
    assert not {"a1", "b1"} & set(ids(response))
    assert "b3" in ids(response)


def test_filters(engine):
    assert set(ids(engine.recommend(live.Request(members=["alex"], kind="series", count=5)))) == {"s1", "s2", "s3"}
    assert ids(engine.recommend(live.Request(members=["alex"], genres=["Crime"], count=5))) == ["a3"]
    assert ids(engine.recommend(live.Request(members=["alex"], year_max=1990, count=5))) == ["a3"]
    assert set(ids(engine.recommend(live.Request(members=["alex"], year_min=2019, count=5)))) == {"b2", "b3", "s2", "s3"}
    assert "a3" not in ids(engine.recommend(live.Request(members=["alex"], kind="movie", max_runtime=120, count=5)))


def test_session_reactions_retune_and_hide(engine):
    base = ids(engine.recommend(live.Request(members=["alex"], kind="movie", count=5)))
    assert base.index("a2") < base.index("b2")

    tuned = engine.recommend(live.Request(members=["alex"], kind="movie", session={"a3": "down", "s2": "up"}, count=5))
    assert "a3" not in ids(tuned)
    assert ids(tuned)[0] == "b2"
    assert tuned["picks"][0]["becauseTonight"] == ["Comedy Show"]

    # A thumbs-down is "not tonight": it hides the card without penalizing its neighbors.
    down = engine.recommend(live.Request(members=["alex"], kind="movie", session={"a3": "down"}, count=5))
    assert "a3" not in ids(down)
    assert ids(down).index("a2") < ids(down).index("b2")

    shown = engine.recommend(live.Request(members=["alex"], kind="movie", shown=["a2"], count=5))
    assert "a2" not in ids(shown)


def test_household_blend_and_cache_refresh(engine, paths):
    _, ratings, watched = paths
    both = engine.recommend(live.Request(members=["alex", "sam"], kind="movie", count=5))
    assert not {"a1", "b1"} & set(ids(both))

    watched.write_text(json.dumps(["a2"]))
    time.sleep(0.01)
    assert "a2" not in ids(engine.recommend(live.Request(members=["alex"], kind="movie", count=5)))

    data = json.loads(ratings.read_text())
    data["profiles"]["alex"]["a2"] = {"verdict": "fine"}
    ratings.write_text(json.dumps(data))
    watched.write_text("[]")
    assert "a2" not in ids(engine.recommend(live.Request(members=["alex"], kind="movie", count=5)))

    with pytest.raises(ValueError, match="unknown profile"):
        engine.recommend(live.Request(members=["ghost"]))


def test_parse_request_validates_input():
    request = live.parse_request({"members": ["alex"], "kind": "series", "genres": ["Comedy"], "yearMin": 2000,
                                  "session": {"a1": "up"}, "shown": ["b1"], "count": 4})
    assert request == live.Request(members=["alex"], kind="series", genres=["Comedy"], year_min=2000,
                                   vibes=[], session={"a1": "up"}, shown=["b1"], screen=[], count=4)
    assert live.parse_request({"members": ["alex"], "kind": "either"}).kind is None
    for bad in (
        [], {}, {"members": []}, {"members": ["alex"], "yearMin": "2000"}, {"members": ["alex"], "session": {"a1": "love"}},
        {"members": ["alex"], "genres": "Comedy"}, {"members": ["alex"], "vibes": ["tense", 4]},
        {"members": ["alex"], "shown": "a1"}, {"members": ["alex"], "count": -1}, {"members": ["alex"], "count": True},
    ):
        with pytest.raises(ValueError):
            live.parse_request(bad)


def test_http_round_trip(engine):
    server = ThreadingHTTPServer(("127.0.0.1", 0), live.make_handler(engine, lambda message: None))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        options = json.load(urllib.request.urlopen(f"{base}/options"))
        assert options["genres"] == ["Comedy", "Crime", "Thriller"]

        request = urllib.request.Request(f"{base}/recommend", data=json.dumps({"members": ["alex"], "kind": "movie"}).encode(),
                                         headers={"content-type": "application/json"})
        assert ids(json.load(urllib.request.urlopen(request)))[0] == "a2"

        series = urllib.request.Request(f"{base}/series", data=json.dumps({"ids": ["s2", "a1", "nope", "s3"]}).encode(),
                                        headers={"content-type": "application/json"})
        assert json.load(urllib.request.urlopen(series))["series"] == [
            {"id": "s2", "name": "Comedy Show", "year": 2021}, {"id": "s3", "name": "Show Without Runtime", "year": 2022}]

        bad = urllib.request.Request(f"{base}/recommend", data=b'{"members": []}', headers={"content-type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(bad)
        assert error.value.code == 400

        bad_series = urllib.request.Request(f"{base}/series", data=b'{"ids": "s2"}', headers={"content-type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(bad_series)
        assert error.value.code == 400
    finally:
        server.shutdown()


def test_titles_without_runtime_are_served_and_filtered_out_by_length(engine):
    show = next(pick for pick in engine.recommend(live.Request(members=["alex"], kind="series", count=5))["picks"] if pick["id"] == "s3")
    assert show["runtime"] is None
    assert "s3" not in ids(engine.recommend(live.Request(members=["alex"], max_runtime=200, count=10)))


def test_picks_are_diverse_and_avoid_the_cards_on_screen(engine):
    # a2 and a3 share a director with each other; without diversity a2 then a3 would lead.
    plain = ids(engine.recommend(live.Request(members=["alex"], kind="movie", count=3)))
    assert plain[0] == "a2"
    assert "b2" in plain  # The comedy gets in ahead of a second thriller.
    with_screen = ids(engine.recommend(live.Request(members=["alex"], kind="movie", count=1, screen=["a2"], shown=["a2"])))
    assert with_screen == ["b2"]
    assert live.parse_request({"members": ["alex"], "screen": ["a2"]}).screen == ["a2"]


def test_vibe_filter_options_and_cards(engine):
    options = engine.options()
    assert options["vibes"] == ["tense", "grim", "joyful"]
    tense = engine.recommend(live.Request(members=["alex"], vibes=["tense"], count=5))
    assert set(ids(tense)) == {"a2", "a3"}
    assert tense["picks"][0]["vibes"] == ["tense"] or tense["picks"][0]["vibes"] == ["tense", "grim"]
    assert ids(engine.recommend(live.Request(members=["alex"], vibes=["joyful", "grim"], count=5))) == ["b2", "a3"] or set(ids(engine.recommend(live.Request(members=["alex"], vibes=["joyful", "grim"], count=5)))) == {"b2", "a3"}
    assert live.parse_request({"members": ["alex"], "vibes": ["tense"]}).vibes == ["tense"]


def test_drop_in_filter_uses_the_household_labels(paths, tmp_path):
    db_path, ratings, watched = paths
    with duckdb.connect(db_path) as con:
        con.execute("CREATE TABLE series_format (title_id VARCHAR, format VARCHAR, score DOUBLE)")
        con.execute("INSERT INTO series_format VALUES ('s1', 'in_order', 0.2), ('s2', 'drop_in', 0.9), ('s3', 'drop_in', 0.8)")
    labels = tmp_path / "format-labels.json"
    labels.write_text(json.dumps({"s3": {"format": "in_order", "by": "alex"}}))
    engine = live.LiveEngine(db_path, ratings, watched, None, labels)

    assert ids(engine.recommend(live.Request(members=["alex"], kind="dropin", count=5))) == ["s2"]
    series_cards = {pick["id"]: pick["format"] for pick in engine.recommend(live.Request(members=["alex"], kind="series", count=5))["picks"]}
    assert series_cards == {"s1": "in_order", "s2": "drop_in", "s3": "in_order"}
    assert all(pick["format"] is None for pick in engine.recommend(live.Request(members=["alex"], kind="movie", count=5))["picks"])
    assert set(ids(engine.recommend(live.Request(members=["alex"], kind="series", count=5)))) == {"s1", "s2", "s3"}

    labels.write_text(json.dumps({"s1": {"format": "drop_in", "by": "alex"}, "s3": {"format": "in_order", "by": "alex"}}))
    os.utime(labels, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
    assert set(ids(engine.recommend(live.Request(members=["alex"], kind="dropin", count=5)))) == {"s1", "s2"}


def test_parse_request_accepts_the_drop_in_kind():
    assert live.parse_request({"members": ["alex"], "kind": "dropin"}).kind == "dropin"


def similar_ids(response):
    return [card["id"] for card in response["similar"]]


def test_similar_keeps_the_kind_and_names_the_link(engine):
    response = engine.similar(live.SimilarRequest(title_id="a1"))
    assert response["title"]["name"] == "Seed Thriller"
    assert similar_ids(response) == ["a2", "a3"]  # Same kind only; the comedies share nothing with it.
    assert response["similar"][0]["link"] == "director A"
    assert similar_ids(engine.similar(live.SimilarRequest(title_id="s2"))) == ["s3"]
    assert engine.similar(live.SimilarRequest(title_id="nope")) == {"title": None, "similar": []}


def test_similar_leaves_out_what_the_members_judged_or_watched(engine, paths):
    _, _, watched = paths
    assert "a1" in similar_ids(engine.similar(live.SimilarRequest(title_id="a2")))
    assert similar_ids(engine.similar(live.SimilarRequest(title_id="a2", members=["alex"]))) == ["a3"]
    watched.write_text(json.dumps(["a3"]))
    time.sleep(0.01)
    assert similar_ids(engine.similar(live.SimilarRequest(title_id="a2", members=["alex"]))) == []
    with pytest.raises(ValueError, match="unknown profile"):
        engine.similar(live.SimilarRequest(title_id="a2", members=["ghost"]))


def test_similar_finds_a_typed_name(engine):
    assert engine.similar(live.SimilarRequest(query="seed THRILLER!"))["title"]["id"] == "a1"
    assert engine.similar(live.SimilarRequest(query="thriller", kind="series"))["title"]["id"] == "s1"
    assert engine.similar(live.SimilarRequest(query="comedy"))["title"]["id"] == "s2"  # A name that starts with it wins.
    assert engine.similar(live.SimilarRequest(query="  "))["title"] is None


def test_parse_similar_request_validates_input():
    assert live.parse_similar_request({"id": "a1", "members": ["alex"], "count": 5}) == live.SimilarRequest(
        title_id="a1", members=["alex"], count=5)
    assert live.parse_similar_request({"query": "heat", "kind": "movie"}) == live.SimilarRequest(query="heat", kind="movie", members=[])
    for bad in ([], {}, {"id": 3}, {"id": "a1", "members": "alex"}, {"id": "a1", "count": 0}, {"id": "a1", "count": True}):
        with pytest.raises(ValueError):
            live.parse_similar_request(bad)


def test_similar_http_round_trip(engine):
    server = ThreadingHTTPServer(("127.0.0.1", 0), live.make_handler(engine, lambda message: None))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        request = urllib.request.Request(f"{base}/similar", data=json.dumps({"id": "a1", "count": 1}).encode(),
                                         headers={"content-type": "application/json"})
        assert similar_ids(json.load(urllib.request.urlopen(request))) == ["a2"]
        bad = urllib.request.Request(f"{base}/similar", data=b'{"id": 1}', headers={"content-type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(bad)
        assert error.value.code == 400
    finally:
        server.shutdown()


def test_http_answers_an_engine_failure_with_500(engine, monkeypatch):
    def broken(request):
        raise RuntimeError("ratings file is missing")

    monkeypatch.setattr(engine, "recommend", broken)
    messages = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), live.make_handler(engine, messages.append))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    request = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/recommend", data=b'{"members": ["alex"]}',
                                     headers={"content-type": "application/json"})
    try:
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request)
        assert error.value.code == 500
        assert "ratings file is missing" in json.load(error.value)["error"]
        assert any("/recommend failed" in message for message in messages)
    finally:
        server.shutdown()


def set_judgements(ratings, judgements):
    data = json.loads(ratings.read_text())
    data["profiles"]["alex"].update(judgements)
    ratings.write_text(json.dumps(data))


def test_a_passed_title_stays_away_for_the_cool_down(engine, paths):
    _, ratings, _ = paths
    set_judgements(ratings, {"a2": {"verdict": "pass", "ratedAt": "2026-11-14T14:10:22.622Z"}})
    request = live.Request(members=["alex"], kind="movie", count=5)

    engine.clock = lambda: datetime(2026, 11, 20, tzinfo=timezone.utc)
    assert "a2" not in ids(engine.recommend(request))
    engine.clock = lambda: datetime(2026, 11, 29, tzinfo=timezone.utc)
    assert "a2" in ids(engine.recommend(request))


def test_one_want_list_card_per_screen(engine, paths):
    _, ratings, _ = paths
    set_judgements(ratings, {title_id: {"verdict": "want", "ratedAt": "2026-11-01T00:00:00Z"} for title_id in ("a2", "a3", "b2")})
    engine.clock = lambda: datetime(2026, 11, 14, 12, tzinfo=timezone.utc)
    picks = engine.recommend(live.Request(members=["alex"], count=9))["picks"]
    assert [pick["wanted"] for pick in picks] == [True, False, False, False, False]

    # With a want-list card on screen, a replacement is a new title; without one, it is the next want.
    first = picks[0]["id"]
    shown = [pick["id"] for pick in picks]
    fresh = engine.recommend(live.Request(members=["alex"], count=1, shown=shown, screen=shown[:3]))["picks"]
    assert fresh == []
    following = engine.recommend(live.Request(members=["alex"], count=1, shown=shown, screen=shown[1:3]))["picks"]
    assert following[0]["wanted"] and following[0]["id"] != first


def test_a_stronger_seen_seed_leaves_the_want_out_of_the_reason(engine, paths):
    _, ratings, _ = paths
    set_judgements(ratings, {"a2": {"verdict": "want", "ratedAt": "2026-11-01T00:00:00Z"}})
    picks = engine.recommend(live.Request(members=["alex"], kind="movie", count=5))["picks"]
    by_id = {pick["id"]: pick for pick in picks}
    # "a3" has the director of "a1" (rated 9) and of the wanted "a2": the rating is the stronger seed.
    assert (by_id["a3"]["because"], by_id["a3"]["becauseWanted"]) == (["Seed Thriller"], False)


def test_the_first_want_changes_each_day():
    assert live_marks.rotate_wants([1, 2, 3], 0) == [1, 2, 3]
    assert live_marks.rotate_wants([1, 2, 3], 1) == [2, 3, 1]
    assert live_marks.rotate_wants(list(range(8)), live_marks.WANT_ROTATION + 1)[0] == 1
    assert live_marks.rotate_wants([], 4) == []
    # A day starts at 04:00 local time.
    late = datetime(2026, 11, 14, 23, 0).astimezone()
    assert live_marks.day_number(late + timedelta(hours=4)) == live_marks.day_number(late)
    assert live_marks.day_number(late + timedelta(hours=6)) == live_marks.day_number(late) + 1


def test_marks_ignore_missing_or_naive_pass_timestamps():
    profiles = {
        "alex": {
            "a1": {"verdict": "pass"},
            "a2": {"verdict": "pass", "ratedAt": "2020-01-01T00:00:00"},
            "a3": {"verdict": "pass", "ratedAt": "not a date"},
        }
    }
    marks = live_marks.load_marks(profiles, ["alex"], {"a1": 0, "a2": 1, "a3": 2})
    assert set(marks.passed_at) == {1}
    assert live_marks.cooling(marks, datetime(2026, 11, 20, tzinfo=timezone.utc)) == []
    assert live_marks.cooling(marks, datetime(2026, 11, 20)) == []


def test_marks_keep_the_newest_pass_of_a_group():
    profiles = {
        "alex": {"a1": {"verdict": "pass", "ratedAt": "2026-11-01T00:00:00Z"}, "a2": {"verdict": "want", "ratedAt": "2026-11-01T00:00:00Z"}},
        "sam": {"a1": {"verdict": "pass", "ratedAt": "2026-11-10T00:00:00Z"}, "zz": {"verdict": "want", "ratedAt": "2026-11-01T00:00:00Z"}},
    }
    marks = live_marks.load_marks(profiles, ["alex", "sam"], {"a1": 0, "a2": 1})
    assert marks.wanted == {1}
    assert live_marks.cooling(marks, datetime(2026, 11, 20, tzinfo=timezone.utc)) == [0]
    assert live_marks.cooling(marks, datetime(2026, 11, 25, tzinfo=timezone.utc)) == []


def test_marks_keep_a_want_with_pass_at_and_cool_it():
    profiles = {
        "alex": {
            "a1": {"verdict": "want", "ratedAt": "2026-11-01T00:00:00Z", "passAt": "2026-11-14T14:10:22Z"},
            "a2": {"verdict": "want", "ratedAt": "2026-11-01T00:00:00Z"},
            "a3": {"verdict": "pass", "ratedAt": "2026-11-14T14:10:22Z", "source": "live"},
        }
    }
    marks = live_marks.load_marks(profiles, ["alex"], {"a1": 0, "a2": 1, "a3": 2})
    assert marks.wanted == {0, 1}
    assert live_marks.cooling(marks, datetime(2026, 11, 20, tzinfo=timezone.utc)) == [0, 2]
    assert live_marks.cooling(marks, datetime(2026, 11, 29, tzinfo=timezone.utc)) == []


def test_neighbor_cache_is_bounded_and_clears_when_data_changes(engine, paths, monkeypatch):
    _, _, watched = paths
    monkeypatch.setattr(live, "NEIGHBOR_CACHE_SIZE", 2)
    for title_id in ("a1", "a2", "a3"):
        engine._title_neighbors(engine.index_of[title_id])
    assert len(engine._neighbors) == 2
    first_stamp = engine._neighbor_stamp
    watched.write_text(json.dumps(["a4"]))
    os.utime(watched, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
    engine._title_neighbors(engine.index_of["a1"])
    assert engine._neighbor_stamp != first_stamp
    assert len(engine._neighbors) <= 2


def test_groups_blend_without_holding_the_global_lock(engine, monkeypatch):
    barrier = threading.Barrier(2)
    real = recommend.blend_profiles

    def wrapped(*args, **kwargs):
        barrier.wait(timeout=3)
        return real(*args, **kwargs)

    monkeypatch.setattr(recommend, "blend_profiles", wrapped)
    errors = []

    def run(members):
        try:
            engine._group(members)
        except Exception as error:  # noqa: BLE001 - the assertion reports the barrier timeout
            errors.append(error)

    threads = [threading.Thread(target=run, args=(members,)) for members in (["alex"], ["sam"])]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
