"""The console's lists of posted findings are one row per comment, and every count on those pages is read off the same fold
(the panels' design of 2026-11-14, slices 4 and 5, rest B and rest C).

WHY A FOLD: A ROW PER ROUND HANGS ON ONE COMMENT. A re-review that finds a fingerprint already commented on posts nothing
and names the STANDING comment on its own row (`handler._record_inline_ids` hands `records.record_finding_comment_ids` every
marker of the pull request's listing) — so one comment on the pull request carries a row per round that found it, and a
count of the rows (as `posted.total` was, until Bulgular's old views left) counts that one comment once a round. `posted.tally`, `posted.listed`, `posted.by_review`
and `posted.of_review` fold the rows by `records.one_row_per_comment_sql`: across the window for Bulgular, and within one
review for İncelemeler's row and its detail.

AN OUTCOME IS ONE OF THREE (design decision 9) — the lines merged unchanged, changed before the merge, the pull request still
open — or none, and `posted.outcome` (a row in hand) and `posted.OUTCOME_WHERE` (SQL) say the same of every row.

THE ROWS ARE THE PRODUCT'S WRITERS' OWN: reviews filed by `records.file_review`, findings recorded by `records.record_findings`
from the real capture row's shape (`proto_seed._capture_row` over `capture_rows.json`), comment ids by
`records.record_finding_comment_ids`, merges by `records.record_merge` and verdicts by `records.record_at_merge`.
"""
from __future__ import annotations

import itertools
import json

import pytest

from diffox.comment.badges import BLOCKING, MINOR, SUGGESTION
from diffox.service import posted, records
from tests.service import proto_seed

pytestmark = pytest.mark.usefixtures("_database_gate")

IID, OTHER = 6311, 6312
_REAL = json.loads(proto_seed._REAL_ROWS.read_text(encoding="utf-8"))["published"]


def _install(db, iid: int) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, %s, 'allowed') "
               "ON CONFLICT (installation_id) DO NOTHING", (iid, f"fold{iid}"))


def _review(db, iid: int, repo: str, pr: int, head: str) -> str:
    key = records._ReviewKey(iid, repo, pr, head)
    assert records.file_review(db, key)
    return records.review_id_for_delivery(key)


def _found(db, rid: str, specs: list) -> dict:
    """Record `specs` (`{"fp", "cls", "category"}`) on `rid` as published capture rows: `{fingerprint: seq}`."""
    rows = [proto_seed._capture_row(_REAL, {"cls": s["cls"], "category": s["category"], "published": True},
                                    fingerprint=s["fp"]) for s in specs]
    assert records.record_findings(db, rid, rows) == len(rows)
    return {fp: seq for seq, fp in db.execute("SELECT seq, fingerprint FROM findings WHERE review_id = %s", (rid,))}


@pytest.fixture
def rounds(db):
    """ONE PULL REQUEST, TWO ROUNDS, THREE ROWS, TWO COMMENTS. Round one posts a critical finding (comment 501) and a warning
    (502); round two finds the critical one again and its row names the standing comment 501, as `_record_inline_ids`
    writes it. Another account holds a review of its own, which no read of this one may return."""
    _install(db, IID)
    _install(db, OTHER)
    first = _review(db, IID, "acme/api", 5, "a" * 40)
    seqs = _found(db, first, [{"fp": "pf-71", "cls": BLOCKING, "category": "security"},
                              {"fp": "pf-72", "cls": MINOR, "category": "correctness"}])
    assert records.record_finding_comment_ids(db, first, {"pf-71": 501, "pf-72": 502}) == 2
    second = _review(db, IID, "acme/api", 5, "b" * 40)
    again = _found(db, second, [{"fp": "pf-71", "cls": BLOCKING, "category": "security"}])
    assert records.record_finding_comment_ids(db, second, {"pf-71": 501}) == 1
    theirs = _review(db, OTHER, "beta/api", 5, "c" * 40)
    _found(db, theirs, [{"fp": "pf-73", "cls": MINOR, "category": "api"}])
    assert records.record_finding_comment_ids(db, theirs, {"pf-73": 503}) == 1
    return {"first": first, "second": second, "theirs": theirs, "crit": seqs["pf-71"], "again": again["pf-71"]}


def test_a_comment_two_rounds_hang_on_is_one_finding(rounds, db):
    pop = posted.Population(IID, 30)
    rows = db.execute("SELECT count(*) FROM findings f JOIN reviews r USING (review_id) "
                      f"WHERE r.installation_id = %s AND {records.SHOWN_ON_PR}", (IID,)).fetchone()[0]
    assert rows == 3, "the disagreement: a count of rows counts 501 twice"
    tally = posted.tally(db, pop)
    assert tally.classes[""] == 2 and tally.classes[BLOCKING] == 1 and tally.classes[MINOR] == 1
    listed = posted.listed(db, pop, limit=10)
    assert sorted(f.comment_id for f in listed) == [501, 502]
    crit = next(f for f in listed if f.comment_id == 501)
    assert (crit.seq, crit.review_id) == (rounds["crit"], rounds["first"]), "the first row names the finding"


def test_within_a_review_the_fold_is_that_review_s(rounds, db):
    """İNCELEMELER COUNTS ONE REVIEW'S FINDINGS: the second round's row on the standing comment is that round's finding, so
    its row counts one and its detail lists one — each review folded within itself."""
    found = posted.by_review(db, [rounds["first"], rounds["second"]])
    assert found[rounds["first"]].shown == 2 and found[rounds["second"]].shown == 1
    assert found[rounds["second"]].classes == {BLOCKING: 1, MINOR: 0, SUGGESTION: 0}
    second = posted.of_review(db, IID, rounds["second"])
    assert [(f.seq, f.comment_id) for f in second] == [(rounds["again"], 501)]
    assert sorted(f.comment_id for f in posted.of_review(db, IID, rounds["first"])) == [501, 502]


def test_another_account_s_review_is_never_read(rounds, db):
    assert posted.of_review(db, IID, rounds["theirs"]) == []
    assert [f.comment_id for f in posted.of_review(db, OTHER, rounds["theirs"])] == [503], "positive control"
    assert 503 not in {f.comment_id for f in posted.listed(db, posted.Population(IID, 30), limit=10)}


def test_a_finding_held_off_the_pull_request_is_in_no_fold(rounds, db):
    """A ROW `records.SHOWN_ON_PR` REFUSES is in none of the four reads: the warning's comment declined afterwards."""
    db.execute("UPDATE findings SET held_by = %s WHERE review_id = %s AND fingerprint = 'pf-72'",
               (records.DECLINED, rounds["first"]))
    assert posted.tally(db, posted.Population(IID, 30)).classes[""] == 1
    assert [f.comment_id for f in posted.listed(db, posted.Population(IID, 30), limit=10)] == [501]
    assert posted.by_review(db, [rounds["first"]])[rounds["first"]].shown == 1
    assert [f.comment_id for f in posted.of_review(db, IID, rounds["first"])] == [501]


# ---- the outcome: one vocabulary, a Python twin and a SQL one -----------------------------------------------------------

@pytest.fixture
def outcomes(db):
    """Every outcome there is, each on its own pull request: changed, unchanged, file gone and unchecked on merged pull
    requests, one closed without merging, and one still open."""
    _install(db, IID)
    for n, (state, verdict) in enumerate((("merged", "changed"), ("merged", "unchanged"), ("merged", "file_gone"),
                                          ("merged", None), ("closed", None), ("open", None))):
        rid = _review(db, IID, "acme/api", 100 + n, f"{n:x}" * 40)
        seq = _found(db, rid, [{"fp": f"pf-{80 + n}", "cls": MINOR, "category": "api"}])[f"pf-{80 + n}"]
        assert records.record_finding_comment_ids(db, rid, {f"pf-{80 + n}": 600 + n}) == 1
        if state != "open":
            at = db.execute("SELECT now()").fetchone()[0]
            assert records.record_merge(db, IID, "acme/api", 100 + n, merged_at=at if state == "merged" else None,
                                        closed_at=at) == 1
        if verdict is not None:
            assert records.record_at_merge(db, seq, verdict)
    return db


def test_the_python_outcome_and_the_sql_one_agree_row_by_row(outcomes):
    pop = posted.Population(IID, 30)
    rows = {f.comment_id: f for f in posted.listed(outcomes, pop, limit=50)}
    assert len(rows) == 6, "floor: every state was written"
    for key in posted.OUTCOMES:
        selected = {f.comment_id for f in posted.listed(outcomes, pop, outcome_=key, limit=50)}
        assert selected == {cid for cid, f in rows.items() if f.outcome == key}, key
    said = {cid - 600: f.outcome for cid, f in rows.items()}
    assert said == {0: "changed", 1: "unchanged", 2: None, 3: None, 4: None, 5: "open"}


def test_every_count_is_the_rows_its_filters_list(outcomes, rounds):
    """THE THREE FILTERS COMPOSE, and each control's count is the rows choosing it lists: every class × outcome × category
    the population holds, against `listed` under the same three."""
    pop = posted.Population(IID, 30)
    categories = [key for key, _n in posted.tally(outcomes, pop).categories] + [""]
    assert len(categories) >= 3, "floor: more than one category"
    for cls, outcome_, cat in itertools.product(posted.CLASSES, ("",) + posted.OUTCOMES, categories):
        tally = posted.tally(outcomes, pop, cls=cls, outcome_=outcome_, cat=cat)
        rows = posted.listed(outcomes, pop, cls=cls, outcome_=outcome_, cat=cat, limit=100)
        assert tally.shown == len(rows) == tally.classes[cls] == tally.outcomes[outcome_], (cls, outcome_, cat)
        chips = dict(tally.categories)
        assert sum(chips.values()) == len(posted.listed(outcomes, pop, cls=cls, outcome_=outcome_, limit=100))
        if cat:
            assert (chips[cat] if cat in chips else 0) == len(rows), (cls, outcome_, cat)


def test_the_fixed_share_is_the_two_outcome_tabs(outcomes):
    tally = posted.tally(outcomes, posted.Population(IID, 30))
    assert tally.fixed == (1, 2) == (tally.outcomes["changed"], tally.outcomes["changed"] + tally.outcomes["unchanged"])
    assert posted.changed_before_merge(outcomes, installation_id=IID, days=30) == tally.fixed, \
        "with one row per comment, the row count and the fold agree"
