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


def table(con) -> dict[str, tuple]:
    rows = con.execute("SELECT title_id, level, source, evidence, url FROM content_warnings").fetchall()
    return {title_id: rest for title_id, *rest in rows}


def ddd_record(title_id: str, yes: int, no: int, severity: dict | None = None) -> dict:
    votes = {"yes": yes, "no": no, **({"severity": severity} if severity else {})}
    return {"imdb_id": title_id, "ddd_id": 100 + int(title_id[2:]), "topics": {"182": votes}}


def test_build_combines_keywords_and_ddd_votes():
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
        warnings = table(con)

    assert counts == {"tmdb_keyword": 2, "ddd": 3, "ucm": 0}  # tt4 is not in titles.
    assert warnings == {
        "tt1": ["rape", "tmdb_keyword", "rape, sexual assault", None],
        "tt3": ["implied", "ddd", "12 of 13 DDD voters; severity votes: implied 9, explicit 1", "https://www.doesthedogdie.com/media/103"],
        "tt6": ["sexual_assault", "tmdb_keyword", "sexual abuse", None],
        "tt7": ["sexual_assault", "ddd", "8 of 8 DDD voters; severity votes: explicit 5", "https://www.doesthedogdie.com/media/107"],
        "tt8": ["rape", "ddd", "TMDB keyword: rape and revenge; 6 of 6 DDD voters", "https://www.doesthedogdie.com/media/108"],
    }


def test_ddd_implied_votes_replace_a_rape_keyword_with_implied():
    with duckdb.connect() as con:
        con.execute("CREATE TABLE titles (title_id VARCHAR)")
        con.execute("INSERT INTO titles VALUES ('tt1')")
        con.execute("CREATE TABLE tmdb_keywords (title_id VARCHAR, keyword_id INTEGER, keyword VARCHAR)")
        con.execute("INSERT INTO tmdb_keywords VALUES ('tt1', 1, 'rape')")
        records = {"tt1": ddd_record("tt1", 8, 0, {"Implied": 6})}
        counts = content_warnings.build(con, records)
        warnings = table(con)
    assert counts == {"tmdb_keyword": 0, "ddd": 1, "ucm": 0}
    assert warnings["tt1"][:2] == ["implied", "ddd"]


def ucm_item(title_id: str, *flags: str) -> dict:
    ucm_id = 200 + int(title_id[2:])
    return {"imdb_id": title_id, "ucm_id": ucm_id, "flags": sorted(flags), "url": f"https://www.unconsentingmedia.org/items/{ucm_id}"}


def test_build_puts_unconsenting_media_over_ddd_and_keywords():
    with duckdb.connect() as con:
        con.execute("CREATE TABLE titles (title_id VARCHAR)")
        con.execute("INSERT INTO titles VALUES ('tt1'), ('tt2'), ('tt3'), ('tt4')")
        con.execute("CREATE TABLE tmdb_keywords (title_id VARCHAR, keyword_id INTEGER, keyword VARCHAR)")
        con.execute("INSERT INTO tmdb_keywords VALUES ('tt2', 1, 'rape'), ('tt4', 1, 'rape')")
        records = {"tt1": ddd_record("tt1", 20, 0, {"Explicit": 20}), "tt3": ddd_record("tt3", 9, 0)}
        items = {
            "tt1": ucm_item("tt1", "rape_offscreen", "rape_mentioned"),  # Replaces DDD Explicit votes.
            "tt2": ucm_item("tt2", "no_rape"),  # Clears a keyword flag.
            "tt3": ucm_item("tt3", "incest"),  # Does not decide: DDD stays.
            "tt4": ucm_item("tt4", "rape_onscreen"),
        }

        counts = content_warnings.build(con, records, items)
        warnings = table(con)

    assert counts == {"tmdb_keyword": 0, "ddd": 1, "ucm": 2}
    assert warnings["tt1"] == ["implied", "ucm", "Unconsenting Media: rape off screen, rape mentioned", "https://www.unconsentingmedia.org/items/201"]
    assert "tt2" not in warnings
    assert warnings["tt3"][2] == "9 of 9 DDD voters"
    assert warnings["tt4"][0] == "rape"


def test_keyword_matches_lists_the_flagging_keywords_of_pool_titles():
    with duckdb.connect() as con:
        assert content_warnings.keyword_matches(con) == {}
        con.execute("CREATE TABLE titles (title_id VARCHAR)")
        con.execute("INSERT INTO titles VALUES ('tt1'), ('tt2')")
        con.execute("CREATE TABLE tmdb_keywords (title_id VARCHAR, keyword_id INTEGER, keyword VARCHAR)")
        con.execute("INSERT INTO tmdb_keywords VALUES ('tt1', 1, 'gang rape'), ('tt1', 2, 'revenge'), ('tt2', 3, 'grape'), ('tt3', 1, 'rape')")
        assert content_warnings.keyword_matches(con) == {"tt1": ["gang rape"]}


def test_warning_rule_level_orders_match_the_shared_severity_order():
    rules = content_warnings.RULES
    order = list(rules["levels"])

    def follows_shared_order(levels):
        positions = [order.index(level) for level in levels if level]
        return all(level in order for level in levels if level) and positions == sorted(positions)

    assert follows_shared_order([level for _, level in rules["ucm"]["levels"]])
    assert follows_shared_order([level for _, level in rules["ddd"]["severity"]])
    assert rules["ddd"]["unclear_severity"] in order
