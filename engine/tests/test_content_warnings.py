import duckdb

from engine import content_warnings


def test_matching_keywords_takes_whole_words_only():
    keywords = ["rape and revenge", "grape", "drape", "skyscraper", "sexual abuse", "sexual humor", "statutory rape"]
    assert content_warnings.matching_keywords(keywords) == ["rape and revenge", "sexual abuse", "statutory rape"]


def test_matching_keywords_is_empty_without_a_flag():
    assert content_warnings.matching_keywords(["sexuality", "incest", "revenge"]) == []


def test_build_and_load_flag_titles_with_their_evidence():
    with duckdb.connect() as con:
        con.execute("CREATE TABLE titles (title_id VARCHAR)")
        con.execute("INSERT INTO titles VALUES ('tt1'), ('tt2'), ('tt3')")
        con.execute("CREATE TABLE tmdb_keywords (title_id VARCHAR, keyword_id INTEGER, keyword VARCHAR)")
        con.execute("""INSERT INTO tmdb_keywords VALUES
            ('tt1', 1, 'rape'), ('tt1', 2, 'sexual assault'), ('tt2', 3, 'grape'), ('tt4', 1, 'rape')""")

        flagged = content_warnings.build(con)
        warnings = content_warnings.load(con)

    assert flagged == 1  # tt4 is not in titles.
    assert warnings == {"tt1": [{"topic": "sexual assault", "source": "TMDB keyword: rape, sexual assault"}]}


def test_load_is_empty_without_the_table():
    with duckdb.connect() as con:
        assert content_warnings.load(con) == {}
