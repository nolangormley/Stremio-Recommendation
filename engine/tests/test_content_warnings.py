import duckdb

from engine import content_warnings


def test_matching_keywords_takes_whole_words_only():
    keywords = ["rape and revenge", "grape", "drape", "skyscraper", "sexual abuse", "sexual humor", "statutory rape"]
    assert content_warnings.matching_keywords(keywords) == ["rape and revenge", "sexual abuse", "statutory rape"]


def test_matching_keywords_is_empty_without_a_flag():
    assert content_warnings.matching_keywords(["sexuality", "incest", "revenge"]) == []


def test_keyword_level_is_rape_when_a_keyword_names_rape():
    assert content_warnings.keyword_level(["gang rape", "sexual abuse"]) == "rape"
    assert content_warnings.keyword_level(["attempted rape"]) == "sexual_assault"
    assert content_warnings.keyword_level(["child molestation"]) == "sexual_assault"


def ddd_record(title_id: str, yes: int, no: int, severity: dict | None = None) -> dict:
    votes = {"yes": yes, "no": no, **({"severity": severity} if severity else {})}
    return {"imdb_id": title_id, "ddd_id": 100 + int(title_id[2:]), "topics": {"182": votes}}


def test_build_and_load_combine_keywords_and_ddd_votes():
    with duckdb.connect() as con:
        con.execute("CREATE TABLE titles (title_id VARCHAR)")
        con.execute("INSERT INTO titles VALUES ('tt1'), ('tt2'), ('tt3'), ('tt5'), ('tt6'), ('tt7'), ('tt8')")
        con.execute("CREATE TABLE tmdb_keywords (title_id VARCHAR, keyword_id INTEGER, keyword VARCHAR)")
        con.execute("""INSERT INTO tmdb_keywords VALUES
            ('tt1', 1, 'rape'), ('tt1', 2, 'sexual assault'), ('tt2', 3, 'grape'), ('tt4', 1, 'rape'),
            ('tt5', 1, 'rape'), ('tt6', 4, 'sexual abuse'), ('tt7', 4, 'sexual abuse'), ('tt8', 5, 'rape and revenge')""")
        records = {
            "tt3": ddd_record("tt3", 12, 1, {"Implied": 9, "Explicit": 1}),  # DDD only.
            "tt5": ddd_record("tt5", 0, 4),  # DDD voters say no: the keyword is overruled.
            "tt6": ddd_record("tt6", 1, 0),  # Too few votes: the keyword stays.
            "tt7": ddd_record("tt7", 8, 0, {"Explicit": 5}),  # DDD replaces the keyword; Explicit is not rape.
            "tt8": ddd_record("tt8", 6, 0),  # DDD confirms a keyword that names rape.
            "tt9": ddd_record("tt9", 5, 0),  # Not in the pool.
        }

        counts = content_warnings.build(con, records)
        warnings = content_warnings.load(con)

    assert counts == {"tmdb_keyword": 2, "ddd": 3}  # tt4 is not in titles.
    assert warnings == {
        "tt1": [{"topic": "sexual assault", "level": "rape", "source": "TMDB keyword: rape, sexual assault"}],
        "tt3": [{"topic": "sexual assault", "level": "implied", "source": "12 of 13 DDD voters; severity votes: implied 9, explicit 1",
                 "url": "https://www.doesthedogdie.com/media/103"}],
        "tt6": [{"topic": "sexual assault", "level": "sexual_assault", "source": "TMDB keyword: sexual abuse"}],
        "tt7": [{"topic": "sexual assault", "level": "sexual_assault", "source": "8 of 8 DDD voters; severity votes: explicit 5",
                 "url": "https://www.doesthedogdie.com/media/107"}],
        "tt8": [{"topic": "sexual assault", "level": "rape", "source": "TMDB keyword: rape and revenge; 6 of 6 DDD voters",
                 "url": "https://www.doesthedogdie.com/media/108"}],
    }


def test_load_is_empty_without_the_table():
    with duckdb.connect() as con:
        assert content_warnings.load(con) == {}
