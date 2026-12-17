"""A finding the gate held back keeps its words for thirty days, and what may be offered for publishing is one rule.

THE RULE: a held finding keeps its text for `HELD_TEXT_DAYS`, a published one keeps none. The
operator reads the text, and the privacy page promises that it is forgotten after thirty days
(the site's legal-page test pins that sentence to this column). Every piece of that is asserted here against a real
Postgres. The console has posted nothing from it since 2026-11-01.
"""
from __future__ import annotations

import datetime as dt

from diffox.service import records

from tests.service import test_the_panel as tp


def _held(db, review_id, *, fp="feedfacefeed", file="src/a.py", line=7, text=True,
          claim="the claim", scenario="how it fails"):
    db.execute(
        "INSERT INTO findings (review_id, fingerprint, file, line, severity, lens, published, "
        "claim, failure_scenario, fix) VALUES (%s, %s, %s, %s, 'minor', 'prose vs code', false, %s, %s, %s)",
        (review_id, fp, file, line, claim if text else None, scenario if text else None,
         "the fix" if text else None))
    return db.execute("SELECT max(seq) FROM findings WHERE review_id = %s", (review_id,)).fetchone()[0]


def _kept_text(db, seq):
    """The three columns the thirty days wipe, read straight off the row."""
    return db.execute("SELECT claim, failure_scenario, fix FROM findings WHERE seq = %s", (seq,)).fetchone()


def test_the_texts_of_held_findings_are_forgotten_after_thirty_days_and_kept_before(db):
    tp._install(db, 42, "acme", "allowed")
    tp._review_row(db, "r-old")
    tp._review_row(db, "r-new")
    db.execute("UPDATE reviews SET created_at = now() - interval '31 days' WHERE review_id = 'r-old'")
    old = _held(db, "r-old")
    new = _held(db, "r-new")
    assert _kept_text(db, old) == ("the claim", "how it fails", "the fix"), "positive control: text is there"

    assert records.forget_held_text(db) == 1
    assert _kept_text(db, old) == (None, None, None), "forgotten: nothing left on disk"
    assert _kept_text(db, new) == ("the claim", "how it fails", "the fix")
    assert records.forget_held_text(db) == 0, "idempotent: nothing left to forget"


def test_findings_for_says_whether_a_rows_text_is_still_there(db):
    """`has_text` IS READ BY LIVE CODE (`console_reviews.detail`, the operator's panel) AND WAS PINNED ONLY BY A TEST OF THE
    PUBLISH BUTTON THAT WENT WITH IT, so it is asserted here on its own: True for a row whose text is kept, False once the
    thirty days have wiped it. The column is found by `seq`'s position, the select's own anchor, and read as the next one."""
    tp._install(db, 42, "acme", "allowed")
    tp._review_row(db, "r-text")
    kept = _held(db, "r-text")
    wiped = _held(db, "r-text", fp="beadbeadbead", line=9)
    db.execute("UPDATE findings SET claim = NULL, failure_scenario = NULL, fix = NULL WHERE seq = %s", (wiped,))

    rows = {row[17]: row for row in records.findings_for(db, "r-text")}
    assert set(rows) == {kept, wiped}, "anchor: the 18th column of `findings_for` is the row's seq"
    assert rows[kept][18] is True and rows[wiped][18] is False


def test_the_purge_reaches_a_HELD_ROW_THE_WRITER_LEFT_WITHOUT_A_CLAIM(db):
    """🔴 THE PURGE MUST NOT BE NARROWER THAN THE WRITER. `_held_text` keeps each of the
    three fields on ITS OWN test — a non-blank string, else NULL, field by field — so a
    finding whose `claim` is blank and whose `fix` is not lands as
    `(NULL, NULL, 'do this instead')`. `forget_held_text` selected `f.claim IS NOT NULL`,
    so that row was never reached and its prose outlived the thirty days the privacy page
    promises (the site's legal-page test pins that sentence to this column).

    THE REACHABLE SET IS EMPTY TODAY, enumerated rather than argued: 0 of 31,804
    findings across 138 stored run captures carry a blank claim (2026-09-07;
    24,750 of them are held), and the schema requires `claim` while setting no `minLength`
    — an open shape with no member. It is closed anyway because the cost of being wrong is
    one-directional: it is a privacy promise, and the guard is one predicate.

    THE FIXTURE IS THE WRITER'S OWN OUTPUT and not a hand-built row — the rows go in
    through `record_findings`, so what is purged here is what the writer can actually
    write. Two positive controls keep this from passing by wiping everything: an ordinary
    old held row must also go, and a fresh one must stay.
    """
    tp._install(db, 42, "acme", "allowed")
    for rid in ("r-noclaim", "r-normal", "r-fresh"):
        tp._review_row(db, rid)
    db.execute("UPDATE reviews SET created_at = now() - interval '31 days' "
               "WHERE review_id IN ('r-noclaim', 'r-normal')")

    def _capture(claim, fix):
        return {"fingerprint": "ab" * 6, "published": False,
                "finding": {"file": "src/a.py", "line": 7, "severity": "MAJOR",
                            "claim": claim, "failure_scenario": "", "fix": fix}}

    records.record_findings(db, "r-noclaim", [_capture("   ", "do this instead")])
    records.record_findings(db, "r-normal", [_capture("the claim", "the fix")])
    records.record_findings(db, "r-fresh", [_capture("   ", "do this instead")])

    def _text(rid):
        return db.execute("SELECT claim, failure_scenario, fix FROM findings "
                          "WHERE review_id = %s", (rid,)).fetchone()

    assert _text("r-noclaim") == (None, None, "do this instead"), (
        "premise: the writer keeps `fix` while dropping a blank `claim`")

    assert records.forget_held_text(db) == 2, "both old rows: the one with a claim and the one without"
    assert _text("r-noclaim") == (None, None, None), "the fix outlived the thirty days"
    assert _text("r-normal") == (None, None, None), "positive control: an ordinary old row goes"
    assert _text("r-fresh") == (None, None, "do this instead"), (
        "positive control: a fresh row stays, so this cannot pass by wiping everything")
    assert records.forget_held_text(db) == 0, "idempotent: nothing left to forget"


# ---- what may be offered for publishing: one rule, in SQL and in Python ----------------------------------------------

_NOW = dt.datetime(2026, 9, 5, 12, 0, tzinfo=dt.timezone.utc)


def _seed_review(db, review_id="r-h"):
    db.execute("INSERT INTO installations (installation_id, account_login, status, lang) VALUES (4601, 'acme', 'allowed', 'en')")
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, created_at, "
               "dollars, seconds, completed) VALUES (%s, 4601, 'acme/api', 7, 'abc123', '{}'::jsonb, %s, 0.49, 30, true)",
               (review_id, _NOW))


#: WHAT MAY BE OFFERED FOR PUBLISHING, per stored reason — written by hand, and each half of the rule (the SQL fragment the
#: operator's counts read, the Python the operator's pages read) is held to it rather than to the other.
# `sensitivity` IS OFFERED: what an installation's raised sensitivity held waits on Findings and can be published from
# there (the sensitivity design, § In short) — the setting decides what is POSTED, not what may ever be.
_OFFERED = {"refuted": False, "budget": True, "floor": True, "sensitivity": True, "confidence": True,
            "duplicate": True, "agreement": True, "scope": True, "unverified": True, "quiet:Convention": True,
            None: True}


def _held_as(db, review_id, held_by, *, fp, claim):
    seq = _held(db, review_id, fp=fp, claim=claim)
    db.execute("UPDATE findings SET held_by = %s WHERE seq = %s", (held_by, seq))
    return seq


def test_one_rule_says_what_may_be_published_in_sql_and_on_the_page(db):
    """THE SQL FRAGMENT AND THE PYTHON PREDICATE ARE TWO HALVES OF ONE RULE, one in SQL
    (`records.HELD_FINDING_WHERE`, which carries `NOT_REFUTED`) and one in Python
    (`records.offered_for_publishing`); each answers to `_OFFERED`, written by hand, and neither to the other — a shared
    predicate would only confirm itself. Every reason `records.HELD_REASONS` names must be in the table, so a new
    reason arrives here red rather than offered by default."""
    assert set(records.HELD_REASONS) <= set(_OFFERED), set(records.HELD_REASONS) - set(_OFFERED)
    _seed_review(db, "r-rule")
    for i, (held_by, offered) in enumerate(_OFFERED.items()):
        seq = _held_as(db, "r-rule", held_by, fp=f"{i:012x}", claim=f"claim {i}")
        in_sql = db.execute("SELECT count(*) FROM findings f WHERE f.seq = %s AND " + records.HELD_FINDING_WHERE,
                            (seq,)).fetchone()[0]
        assert (in_sql == 1) is offered, held_by
        assert records.offered_for_publishing(held_by) is offered, held_by
