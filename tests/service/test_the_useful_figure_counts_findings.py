"""The console's "Found useful" counts the reactions on FINDINGS — the ones still asked for.

THE SUMMARY STOPPED ASKING (2026-10-08, the comment from scratch, K4). Until then the figure was the sum of
`reviews.reaction_up/down`, the thumbs readers left on a review's summary comment; the question that earned them
left the summary in a release, so from then on the figure would have read an ever smaller sample of old reviews.
The question that is still asked sits under each finding (`f.thumbs`), and its answer is already counted three
other places — the agents' table, the dial that quiets an agent, the operator's "What came back" — through ONE
derivation (`records.one_vote_per_comment_sql`). This figure reads the same one, so the tables beside it and the
figure cannot disagree about a thumb (`CLAUDE.md`: a gate and the value it selects must search the same set).

The summaries' own reactions stay recorded and stay in `up`/`down`: a reaction left on a summary is still read
(K4), and the review page and the Reviews table show it. Two populations, two names.
"""
from __future__ import annotations

import json

import pytest

from diffox.service import metrics

pytestmark = pytest.mark.usefixtures("_database_gate")


def _installation(db, iid):
    db.execute("INSERT INTO installations (installation_id, account_login, status, lang) "
               "VALUES (%s, %s, 'allowed', 'en')", (iid, f"acct{iid}"))


def _review(db, rid, iid, *, days_ago=0, summary_up=None, summary_down=None, repo=None):
    db.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, usage, dollars, seconds, "
        "  completed, created_at, reaction_up, reaction_down) "
        "VALUES (%s, %s, %s, 1, %s, '{}'::jsonb, %s::jsonb, 0.1, 10, true, now() - make_interval(days => %s), %s, %s)",
        (rid, iid, repo or f"acct{iid}/api", "sha" + rid, json.dumps({}), days_ago, summary_up, summary_down))


def _finding(db, rid, fingerprint, *, comment_id, up, down, lens="Security"):
    db.execute(
        "INSERT INTO findings (review_id, fingerprint, category, severity, lens, published, comment_id, "
        "  reaction_up, reaction_down) VALUES (%s, %s, 'security', 'blocking', %s, true, %s, %s, %s)",
        (rid, fingerprint, lens, comment_id, up, down))


def test_the_figure_is_the_thumbs_on_findings_and_not_the_summarys(db):
    _installation(db, 42)
    _review(db, "r1", 42, summary_up=5, summary_down=0)
    _finding(db, "r1", "f1", comment_id=101, up=2, down=1)
    got = metrics.totals(db, installation_id=42, days=30)
    assert (got["finding_up"], got["finding_down"]) == (2, 1), got
    # AND THE SUMMARY'S OWN POPULATION IS WHERE IT WAS: the review page and the Reviews table still read it.
    assert (got["up"], got["down"]) == (5, 0), got


def test_one_comment_hung_on_two_rows_is_one_vote(db):
    """A re-review that re-finds a fingerprint posts nothing and hangs its row on the STANDING comment, so the
    thumbs scan reads that one comment once per row. A sum over rows would read one 👎 three times after three
    pushes (the dial's per-installation reader did, once); the figure counts the comment."""
    _installation(db, 42)
    for rid in ("r1", "r2", "r3"):
        _review(db, rid, 42)
        _finding(db, rid, "f1", comment_id=101, up=2, down=1)
    got = metrics.totals(db, installation_id=42, days=30)
    assert (got["finding_up"], got["finding_down"]) == (2, 1), got


def test_two_comments_are_two_votes_even_in_one_review(db):
    _installation(db, 42)
    _review(db, "r1", 42)
    _finding(db, "r1", "f1", comment_id=101, up=2, down=1)
    _finding(db, "r1", "f2", comment_id=102, up=0, down=3, lens="Logic & Correctness")
    got = metrics.totals(db, installation_id=42, days=30)
    assert (got["finding_up"], got["finding_down"]) == (2, 4), got


def test_a_window_no_scan_reached_is_unmeasured_not_zero(db):
    """`CLAUDE.md`: a missing measurement is `None`. A finding whose comment no thumbs scan has read carries
    `reaction_up IS NULL`; a figure that read it as 0 would say "0% found useful" about a review nobody asked."""
    _installation(db, 42)
    _review(db, "r1", 42)
    _finding(db, "r1", "f1", comment_id=101, up=None, down=None)
    got = metrics.totals(db, installation_id=42, days=30)
    assert got["finding_up"] is None and got["finding_down"] is None, got
    empty = metrics.totals(db, installation_id=999, days=30)
    assert empty["finding_up"] is None and empty["finding_down"] is None, "no review at all is no measurement"


def test_a_scanned_comment_nobody_reacted_to_is_a_measured_zero(db):
    """The control for the test above: scanned and silent is a real `0`, which is not the same state."""
    _installation(db, 42)
    _review(db, "r1", 42)
    _finding(db, "r1", "f1", comment_id=101, up=0, down=0)
    got = metrics.totals(db, installation_id=42, days=30)
    assert (got["finding_up"], got["finding_down"]) == (0, 0), got


def test_the_figure_follows_the_window_and_the_shifted_window(db):
    _installation(db, 42)
    _review(db, "now", 42)
    _finding(db, "now", "fn", comment_id=1, up=3, down=0)
    _review(db, "old", 42, days_ago=40)
    _finding(db, "old", "fo", comment_id=2, up=0, down=2)
    this = metrics.totals(db, installation_id=42, days=30)
    before = metrics.totals(db, installation_id=42, days=30, before=30)
    wide = metrics.totals(db, installation_id=42, days=90)
    assert (this["finding_up"], this["finding_down"]) == (3, 0), this
    assert (before["finding_up"], before["finding_down"]) == (0, 2), before
    assert (wide["finding_up"], wide["finding_down"]) == (3, 2), wide


def test_one_installations_thumbs_never_enter_anothers_figure_and_the_fleet_sums_both(db):
    for iid in (42, 43):
        _installation(db, iid)
        _review(db, f"r{iid}", iid)
    _finding(db, "r42", "f1", comment_id=101, up=2, down=1)
    _finding(db, "r43", "f2", comment_id=202, up=7, down=4)
    mine = metrics.totals(db, installation_id=42, days=30)
    fleet = metrics.totals(db, days=30)
    assert (mine["finding_up"], mine["finding_down"]) == (2, 1), mine
    assert (fleet["finding_up"], fleet["finding_down"]) == (9, 5), fleet


def test_the_operators_figure_counts_the_same_population_and_draws_a_dash_for_none():
    """The operator's "found useful" — Depolar's card-foot fact since premium panels S4, Task 16 (`admin_account.repo_facts`;
    it was `panel._useful_tile`, on one installation's quality strip) — is the same figure the customer's console draws: one
    population, two readers."""
    from diffox.service import admin_account, language

    def useful(**votes):
        with language.speaking("en"):         # PINNED: the fact is worded per call in the language of whoever asks
            return admin_account.repo_facts({"up": 9, "down": 0, "published": 0, "shown": 0, "found": 0, **votes}, [], word=str)[0]

    assert useful(finding_up=3, finding_down=1) == "Found useful 75% (👍 3 · 👎 1)"
    assert "9" not in useful(finding_up=3, finding_down=1), "the summaries' own thumbs are another population"
    assert useful(finding_up=None, finding_down=None) == "Found useful — (👍 — · 👎 —)"
    # A MEASURED ZERO IS NOT AN UNMEASURED WINDOW: comments were scanned and nobody reacted. The share is a dash either way
    # (a ratio over nothing), and the counts are what tell them apart.
    assert useful(finding_up=0, finding_down=0) == "Found useful — (👍 0 · 👎 0)"


# ── the tables beside the figure read the same derivation ─────────────────────────────────────────────────────────


def test_the_repository_table_counts_the_findings_thumbs_per_repository(db):
    """🔴 THE FIGURE AND THE TABLE BESIDE IT (the final review of this change, 2026-10-08). The Findings tab draws a
    "useful" column per repository next to the Overview's "Found useful"; it summed the summaries' reactions, so
    after the switch it decayed to a dash on every repository while the Overview said 75%. One derivation:
    `by_repo`'s `up`/`down` are the findings' own thumbs, one vote per standing comment, `None` where no comment
    of the repository was scanned."""
    _installation(db, 42)
    _review(db, "ra", 42, repo="acme/api", summary_up=9, summary_down=0)
    _finding(db, "ra", "f1", comment_id=101, up=3, down=1)
    _review(db, "ra2", 42, repo="acme/api")
    _finding(db, "ra2", "f1", comment_id=101, up=3, down=1)      # a re-review hung on the standing comment
    _review(db, "rw", 42, repo="acme/web", summary_up=9, summary_down=0)
    _finding(db, "rw", "f2", comment_id=202, up=None, down=None)  # a summary with thumbs, a comment no scan read
    _review(db, "old", 42, repo="acme/api", days_ago=40)
    _finding(db, "old", "f3", comment_id=303, up=7, down=7)       # outside the window
    _installation(db, 43)
    _review(db, "rx", 43, repo="acme/api")                         # ANOTHER INSTALLATION'S repository of the same name
    _finding(db, "rx", "f4", comment_id=404, up=6, down=6)
    rows = {r[0]: r for r in metrics.by_repo(db, installation_id=42, days=30)}
    assert (rows["acme/api"][5], rows["acme/api"][6]) == (3, 1), rows["acme/api"]
    assert (rows["acme/web"][5], rows["acme/web"][6]) == (None, None), rows["acme/web"]
    assert rows["acme/api"][1] == 2 and rows["acme/web"][1] == 1, "the rest of the row is where it was"


def test_the_accounts_table_counts_the_findings_thumbs_per_installation(db):
    """The operator's Accounts table is the fleet's twin of the repository table: its "useful · not" column and
    the `rated` count beside it. `rated` is how many standing COMMENTS a scan has read (it was how many summaries),
    which is what makes `up`/`down` a measurement — and `0` with `None` beside it for an account nobody asked."""
    for iid in (42, 43, 44):
        _installation(db, iid)
    _review(db, "r42", 42)
    _finding(db, "r42", "f1", comment_id=101, up=3, down=1)
    _finding(db, "r42", "f2", comment_id=102, up=0, down=2)
    _review(db, "r42b", 42)
    _finding(db, "r42b", "f1", comment_id=101, up=3, down=1)      # the standing comment again
    _review(db, "r43", 43, summary_up=9, summary_down=0)
    _finding(db, "r43", "f9", comment_id=909, up=None, down=None)
    rows = {r[0]: r for r in metrics.fleet(db, days=30) if r[0] in (42, 43, 44)}
    assert (rows[42][6], rows[42][7], rows[42][-1]) == (3, 3, 2), rows[42]
    assert (rows[43][6], rows[43][7], rows[43][-1]) == (None, None, 0), rows[43]
    assert (rows[44][6], rows[44][7], rows[44][-1]) == (None, None, 0), "an account with no review at all"
    assert rows[42][3] == 2 and rows[43][3] == 1 and rows[44][3] == 0, "the review counts are where they were"


# THE ACCOUNT-WIDE "FOUND USEFUL" TILE LEFT WITH THE LIST PAGE'S TILES (premium panels S3, Task 11; Q5: the accounts' figures
# are one summary line now), and with it the test of its foot's singular.
