"""The console's rail lists the installations, one installation lands on its own page, and
the search box finds a repository, a pull request or a file — only inside what GitHub lets
the session see (2026-09-06, the ledger round).
"""
from __future__ import annotations


import pytest

from diffox.service import metrics, records

pytestmark = pytest.mark.usefixtures("_database_gate")


def _install(db, iid, login):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, %s, 'allowed')",
               (iid, login))


def _review(db, rid, iid, repo, pr, *, files=(), minutes_ago=0):
    # DISTINCT TIMES: `now()` is transaction-stable, so three rows written in one
    # transaction would tie on `created_at` and "the latest review" would be a coin toss.
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, dollars, seconds, completed, created_at) "
               "VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, 0.04, 90, true, now() - make_interval(mins => %s))",
               (rid, iid, repo, pr, "sha-" + rid, minutes_ago))
    for i, path in enumerate(files):
        db.execute("INSERT INTO findings (review_id, fingerprint, file, line, published) VALUES (%s, %s, %s, 10, %s)",
                   (rid, f"{rid}-{i}", path, i == 0))


def test_the_pull_request_query_reads_its_three_spellings():
    """ONE READING FOR EVERY SEARCH BOX (`records.pull_request_query`): the top bar's, the operator's and the console's
    findings and reviews lists read a pull request the same way — they had two copies that disagreed about the spaces
    around `#` (the review of S2's Task 3)."""
    assert records.pull_request_query("#143") == (None, 143)
    assert records.pull_request_query("143") == (None, 143)
    assert records.pull_request_query("acme/api#143") == ("acme/api", 143)
    assert records.pull_request_query("acme/api #143") == records.pull_request_query(" acme/api # 143 ") == \
        ("acme/api", 143)                                                      # the prototype's search reads both
    assert records.pull_request_query("cart.ts") is None
    assert metrics._like("50%_off") == "%50\\%\\_off%", "what a person types is literal"
    assert metrics._like("a\\b_%") == records._like("a\\b_%"), "one pattern for both modules"
    assert records._like("a\\b") == "%a\\\\b%", "a backslash typed into a search is doubled, so it matches itself"
    # A REPOSITORY MAY END IN A DIGIT (2026-09-07, reviewer finding): `acme/api2` used to parse as
    # repository `acme/api`, pull request 2, and the search then looked for the wrong thing.
    assert records.pull_request_query("acme/api2") is None, "a repository name, not a pull request"
    assert records.pull_request_query("acme/api2#9") == ("acme/api2", 9)
    assert records.pull_request_query("acme/api 9") is None


def test_a_pull_request_named_with_its_repository_is_that_repositorys_alone(db):
    """`owner/name#N` IS ONE PULL REQUEST: the repository is matched whole (case aside), so `acme/api#9` is not also
    `acme/api-v2#9` — the top bar's search matched it as a substring until it read the console's one predicate."""
    _install(db, 4704, "acme")
    _review(db, "w-1", 4704, "acme/api", 9, minutes_ago=3)
    _review(db, "w-2", 4704, "acme/api-v2", 9, minutes_ago=1)
    for q in ("acme/api#9", "ACME/api #9"):
        assert [r[1] for r in metrics.search_reviews(db, [4704], q)] == ["w-1"], q
    assert sorted(r[1] for r in metrics.search_reviews(db, [4704], "#9")) == ["w-1", "w-2"]   # control: the number alone


# --- task 10: the held pill and the scope sentence ------------------------------------------


# --- the study's page (panels-2026-10-08) ---------------------------------------------------------------


def test_a_backslash_typed_into_a_search_matches_itself_and_a_percent_matches_only_itself(db):
    """THE ONLY CHECK THAT `records._like` ESCAPES A BACKSLASH IN THE DATABASE (the pattern is asked directly). `_like`
    serves İncelemeler's search, Ara and `posted.search_files`. An unescaped `\\` turns the pattern into "contains a %",
    which finds nothing: so the pattern must match a string that holds a backslash, and must not match one that holds a %
    and none."""
    assert db.execute("SELECT %s ILIKE %s ESCAPE '\\', %s ILIKE %s ESCAPE '\\'",
                      ("src\\win.py", records._like("\\"), "50%", records._like("\\"))).fetchone() == (True, False)
