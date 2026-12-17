"""Genel bakış's "diffox'un uyarıları birleşmeden önce düzeltildi mi" card (Sağlık's D7) counts the findings SHOWN on the pull
request. It is the card "Merge öncesi değişen" became when
the overview turned into the repository's diary (repo diary P3, E4), and it is the same measure.

`metrics.totals` stays the operator's and counts what the engine PUBLISHED: a finding held before posting because the same
fingerprint was 👎'd on an earlier comment (`records.DECLINED`) is published, never shown, and its merge verdict is in that
pair. The customer's card reads `diary_views.review_facts` instead (over `records.SHOWN_ON_PR`, the pair
`posted.changed_before_merge` reads), so it never speaks of a finding the pull request did not carry. The seed tells the two
apart: one declined row whose line changed. THE CARD IS DRAWN ONLY OVER `JUDGED_FLOOR` FINDINGS, so the page tests below add
filler findings that were shown and judged.
"""
from __future__ import annotations

import pytest


from diffox.service import metrics, posted, records
from tests.service.test_the_overview_draws_the_gate import IID
from tests.service import ledger_before  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

OTHER = IID + 1


def _review(db, rid: str, iid: int, age: str) -> None:
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, dollars, seconds, completed, "
               " charged_usd, price_version, created_at) VALUES (%s, %s, 'acme/api', %s, %s, '{}'::jsonb, 0.05, 60, true, "
               " 0.40, '2026-09d/normal', now() - %s::interval)", (rid, iid, abs(hash(rid)) % 900 + 1, "sha-" + rid, age))


def _finding(db, rid: str, fp: str, *, published: bool, at_merge, held_by=None) -> None:
    db.execute("INSERT INTO findings (review_id, fingerprint, file, line, severity, lens, published, at_merge, held_by) "
               "VALUES (%s, %s, 'src/a.py', 5, %s, 'correctness', %s, %s, %s)",
               (rid, fp, "medium" if published else "low", published, at_merge, held_by))


def _seed(db) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed'), "
               "(%s, 'other', 'allowed')", (IID, OTHER))
    ledger_before.credit(db, IID, "20.00")
    _review(db, "cm-now", IID, "1 day")
    _review(db, "cm-old", IID, "40 days")
    _review(db, "cm-other", OTHER, "1 day")
    _finding(db, "cm-now", "shown-changed", published=True, at_merge="changed")
    _finding(db, "cm-now", "shown-unchanged", published=True, at_merge="unchanged")
    _finding(db, "cm-now", "declined-changed", published=True, at_merge="changed", held_by=records.DECLINED)
    _finding(db, "cm-now", "held-changed", published=False, at_merge="changed")
    _finding(db, "cm-now", "shown-unjudged", published=True, at_merge=None)
    _finding(db, "cm-old", "old-changed", published=True, at_merge="changed")
    _finding(db, "cm-other", "other-changed", published=True, at_merge="changed")


def test_a_finding_kept_off_the_pull_request_moves_the_operators_pair_and_not_the_customers(db):
    _seed(db)
    totals = metrics.totals(db, installation_id=IID, days=30)
    assert (totals["addressed"], totals["judged"]) == (2, 3), "the operator's pair counts what the engine published"
    assert posted.changed_before_merge(db, installation_id=IID, days=30) == (1, 2), \
        "the customer's pair leaves the declined row out; the held, the old and the other account's rows were never in it"
