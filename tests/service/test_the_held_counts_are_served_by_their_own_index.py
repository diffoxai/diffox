"""Every held-finding query can be answered from `findings_held_with_text` (2026-09-21).

THE FINDINGS PAGE ASKS ONE COUNT PER CHIP, AND EACH COUNT WAS A WHOLE-TABLE SCAN. Measured
on the box that day with `EXPLAIN (ANALYZE, BUFFERS)` over the dogfood installation: a
single held count read every row of `findings`, every installation's, for
about 8.7 ms — and the page sends one per chip plus the rail's own count. Asking once per
chip is a decision `console.py` records ("not a hand-rolled GROUP BY that could drift from
it"), so what changed is the PATH to the rows and not the question: a partial index whose
predicate is the held predicate, small because `forget_held_text` wipes the text of a held
finding after `HELD_TEXT_DAYS` and the row leaves the index with it.

WHAT THIS FILE ASSERTS IS "CAN", NOT "WILL". `enable_seqscan = off` asks Postgres whether
the index is usable for the exact SQL each function sends; whether the planner chooses it
under production statistics was measured on the pull request that added it, and is not a
property a fixture of a dozen rows can decide.

🔴 THE BREAK IT CATCHES IS PREDICATE DRIFT. A partial index serves a query only while
Postgres can PROVE the query's WHERE implies the index's. `HELD_FINDING_WHERE` carries the
held predicate as a constant, and not every rewording of it breaks the proof — which is why this is asserted rather than argued.
Mutated on the day it was written: `f.claim <> ''` in place of `f.claim IS NOT NULL` still
proves it (a strict operator cannot be true of a NULL, and the planner knows that), while
`coalesce(f.claim, '') <> ''`, `f.published IS NOT TRUE`, or dropping the claim condition
does not — the index silently stops serving the query and every page goes back to
scanning the table, with no error anywhere. The SQL is captured from the functions
themselves rather than retyped here, for that reason.

THE CONTROL: a count of PUBLISHED findings must not name this index. A plan-walker that
found the name everywhere would pass every case above for nothing, and an index that lost
its `WHERE` would be caught here rather than shipped as a full copy of the column.
"""
from __future__ import annotations

import pytest

from diffox.service import metrics, records

pytestmark = pytest.mark.usefixtures("_database_gate")
IID = 4873
INDEX = "findings_held_with_text"
#: Published findings spread over the three reviews (`_seed`), against four held ones.
POSTED = 3000


class _Recording:
    """The real connection, keeping every statement it is sent so it can be EXPLAINed."""

    def __init__(self, conn):
        self._conn = conn
        self.sent: list[tuple] = []

    def execute(self, query, params=None, *args, **kwargs):
        self.sent.append((query, params))
        return self._conn.execute(query, params, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def _seed(db):
    """Held findings with text over two repositories, plus the two rows the held predicate
    must exclude: a published one and one whose text is gone."""
    db.execute("INSERT INTO installations (installation_id, account_login, status) "
               "VALUES (%s, 'acme', 'allowed')", (IID,))
    for i in range(3):
        db.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, "
            " completed, created_at) VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, true, "
            " now() - make_interval(mins => %s))",
            (f"hx-{i}", IID, "acme/web" if i else "acme/api", 100 + i, f"sha{i}", i))
    for n, (rid, lens, sev) in enumerate([("hx-0", "k5_security", "high"),
                                          ("hx-0", "k1_contract", "low"),
                                          ("hx-1", "k5_security", "low"),
                                          ("hx-2", "k7_error", "high")]):
        db.execute(
            "INSERT INTO findings (review_id, fingerprint, file, line, lens, severity, "
            " published, claim) VALUES (%s, %s, 'src/a.py', %s, %s, %s, false, 'held text')",
            (rid, f"hx-held-{n}", 10 + n, lens, sev))
    db.execute("INSERT INTO findings (review_id, fingerprint, lens, severity, published, claim) "
               "VALUES ('hx-0', 'hx-published', 'k5_security', 'high', true, 'was posted')")
    db.execute("INSERT INTO findings (review_id, fingerprint, lens, severity, published, claim) "
               "VALUES ('hx-0', 'hx-forgotten', 'k5_security', 'high', false, NULL)")
    # 🔴 A FIXTURE THAT DISCRIMINATES, OR THE PLANNER TOSSES A COIN. With six rows the plan through the held index
    # and the best plan without it cost the same, 21.40 against 21.44 for `count` and a ratio of 1.00 in all seven
    # cases. So `findings_by_review` (the same key, `review_id`, without the held predicate) won on GitHub's runners
    # whenever their statistics leaned that way: one CI run failed five cases and its re-run two others, with the
    # ANALYZE in `_plans` in place. A thousand published findings per review are what a held query must NOT read,
    # and the shape the index exists for. With them, the plan without the index costs 7.8 to 33.8 times more
    # (measured on 2026-10-23). A predicate that drifted still loses the index,
    # and the cases still fail.
    db.execute("INSERT INTO findings (review_id, fingerprint, lens, severity, published) "
               "SELECT 'hx-' || (g %% 3), 'hx-posted-' || g, 'k1_contract', 'low', true "
               "FROM generate_series(1, %s) AS g", (POSTED,))


def _indexes_used(db, query, params) -> set:
    """Every index any node of the plan names, subplans included."""
    plan = db.execute("EXPLAIN (FORMAT JSON) " + query, params).fetchone()[0][0]["Plan"]
    names, stack = set(), [plan]
    while stack:
        node = stack.pop()
        if "Index Name" in node:
            names.add(node["Index Name"])
        stack.extend(node.get("Plans", []))
    return names


def _plans(db, call) -> list:
    """The index names of each statement `call` sends, planned with sequential scans off."""
    _seed(db)
    # 🔴 THE PLANNER READS STATISTICS. Release run 39632390396 (2026-10-21) failed all seven cases below,
    # and its `_why_not` record showed what the planner had: autovacuum had analysed `findings` and
    # `reviews` minutes earlier, while every other test's rows were rolled back, leaving relpages 0 and
    # reltuples 0, and the plans walked `reviews` into `findings_by_review`. That is what was seen, not a
    # proven mechanism — the 2026-10-16 experiment with empty statistics chose the index. What is shown is
    # the effect: the same seven failed locally on every full run with `--shuffle-seed=1`, and pass with
    # this ANALYZE, which inside the test's transaction counts the rows the transaction itself inserted.
    db.execute("ANALYZE findings, reviews")
    recording = _Recording(db)
    call(recording)
    # THE FLOOR: a function that stopped reaching `execute` would leave nothing to EXPLAIN,
    # and an empty list would satisfy an `any` below as vacuously as it fails it.
    assert recording.sent, "the call sent no statement, so there is no plan to read"
    db.execute("SET LOCAL enable_seqscan = off")
    return [_indexes_used(db, query, params) for query, params in recording.sent]


def _why_not(db, plans) -> str:
    """WHAT THE DATABASE LOOKED LIKE WHEN THE INDEX WAS NOT IN A PLAN, for the message of the assertion below.

    ADDED 2026-10-16, after this test failed 7 of 7 in one CI run (the plans named `findings_by_review` and
    `reviews_one_per_head_sha`, never this index) and passed on the same commit in the next, with nothing in the pull request
    near it. The cause was not found then: a scratch database with no statistics, with empty statistics, and with a heap
    bloated by 20 000 rolled-back rows and then analysed all named the index in 7 of 7 plans. The record did its job on
    2026-10-21 (release run 39632390396): both tables analysed while empty, relpages 0 and reltuples 0 — the fix is the
    ANALYZE in `_plans`. This stays, so a failure for any other reason says the same things."""
    facts = {"plans": [sorted(used) for used in plans]}
    facts["indexes_on_findings"] = db.execute(
        "SELECT c.relname, i.indisvalid, i.indisready, i.indislive FROM pg_index i "
        "JOIN pg_class c ON c.oid = i.indexrelid WHERE i.indrelid = 'findings'::regclass ORDER BY 1").fetchall()
    facts["tables"] = db.execute(
        "SELECT c.relname, c.relpages, c.reltuples::bigint, s.n_live_tup, s.n_dead_tup, s.last_autoanalyze, s.last_analyze "
        "FROM pg_class c LEFT JOIN pg_stat_user_tables s ON s.relid = c.oid "
        "WHERE c.relname IN ('findings', 'reviews') ORDER BY 1").fetchall()
    facts["settings"] = dict(db.execute(
        "SELECT name, setting FROM pg_settings WHERE name IN ('enable_seqscan', 'enable_indexscan', 'enable_bitmapscan', "
        "'enable_indexonlyscan', 'random_page_cost', 'seq_page_cost', 'effective_cache_size') ORDER BY 1").fetchall())
    return "the held index was in none of the plans: " + repr(facts)


@pytest.mark.parametrize("call", [
    pytest.param(lambda c: records.review_counts_by_status(c, IID, 30), id="review-endings"),
])
def test_a_held_query_can_be_answered_from_the_held_index(db, call):
    plans = _plans(db, call)
    assert any(INDEX in used for used in plans), _why_not(db, plans)


def test_the_message_of_the_assertion_above_reads_the_index_and_the_planner(db):
    """The helper only runs on a failure, so a typo in one of its queries would surface on the day it is needed. This runs it
    once on a healthy database and asks for the facts it exists to report; mutating one of its three queries fails it."""
    text = _why_not(db, [{INDEX}])
    assert f"'plans': [['{INDEX}']]" in text, "the plans it was handed are not the first thing the message reports"
    assert "True, True, True" in text, "the held index is not listed as valid, ready and live"
    assert "'findings'" in text and "'reviews'" in text, "the tables' statistics are missing"
    assert "'enable_seqscan'" in text and "'random_page_cost'" in text, "the planner settings are missing"


def test_a_published_count_is_NOT_answered_from_the_held_index(db):
    """The control. `by_repo` counts published findings and all findings per repository;
    neither set is inside the index's predicate, so no plan of it may name the index."""
    plans = _plans(db, lambda c: metrics.by_repo(c, installation_id=IID, days=30))
    assert not any(INDEX in used for used in plans), plans
    # And the walker does find indexes in this query — so "not named" is a reading and not
    # a blind spot: `by_repo` reaches `findings` through `findings_by_review`.
    assert any("findings_by_review" in used for used in plans), plans
