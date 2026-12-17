# tests/service/test_an_empty_diff_is_not_our_failure.py
"""An empty diff is an ENDING, not a failure — and a real failure says why.

Measured on the box 2026-09-02 (`webhook_deliveries` where `last_error` starts with
`prepare failed`): 9 deliveries since 2026-08-26, 45 attempts, every one an empty diff.
Two shapes reach it — an empty commit pushed to re-run a check (the incremental base is
the last reviewed head, so the diff since it is empty) and a `merge -s ours` absorb
whose tree already matched its base. `prepare` refused each one correctly, with
"nothing to review" on stderr, and with EXIT 1 — the same code as a broken clone. So
the worker retried five times (five clones), the delivery ended `failed`, and the commit
status read "not reviewed — something went wrong on our side" over a pull request that
had nothing wrong with it.

Two of CLAUDE.md's rules at once: a record that cannot tell "nothing was wrong" from
"the stage died", and an absorbed error (prepare's stderr reached no journal) that
never reached the caller.
"""
import json

import pytest

from diffox.harness.prepare import EXIT_NOTHING_TO_REVIEW
from diffox.service import records
from diffox.service.worker import WorkerError
from tests.service import test_handler as _handler_tests
from tests.service.test_handler import _USAGE, _body, _review

seeded = _handler_tests.seeded


def _funnel(conn, *, repo="acme/widgets", pr=12):
    with conn.cursor() as cur:
        cur.execute("SELECT funnel FROM reviews WHERE repo = %s AND pr = %s", (repo, pr))
        rows = cur.fetchall()
    assert len(rows) == 1, rows
    funnel = rows[0][0]
    return funnel if isinstance(funnel, dict) else json.loads(funnel)


def test_nothing_to_review_ends_once_with_its_own_label(seeded, tmp_path, monkeypatch,
                                                        capsys):
    statuses: list = []
    order: list = []

    def _status(target, *, token, state, description, **_kw):
        statuses.append((state, description))

    out = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, body=_body(pr=12),
                  prepare_exit=EXIT_NOTHING_TO_REVIEW,
                  prepare_stderr="diffox prepare: no changes between a and b — nothing "
                                 "to review.\n",
                  status=_status, order=order)

    # ONE pass, no engine: clone, fetch, prepare — and nothing after.
    assert out is None
    assert order.count("prepare") == 1 and "review" not in order, order
    # THE LABEL SAYS WHAT HAPPENED, in the words a reader can act on, and it is not the
    # failure label.
    assert statuses[-1][0] == "success"
    assert "nothing to review" in statuses[-1][1].lower(), statuses
    assert "went wrong" not in statuses[-1][1], statuses
    # THE ROW SAYS WHICH ENDING THIS WAS, the way `paused` and `capped` do.
    assert _funnel(seeded)["settled"] == "empty"
    # And the journal carries the reason too.
    assert "nothing to review" in capsys.readouterr().err


def test_a_real_prepare_failure_still_fails_and_the_journal_says_why(seeded, tmp_path,
                                                                     monkeypatch, capsys):
    """The positive control: exit 1 is still a failure the worker retries — and the ONE
    line prepare wrote to stderr now reaches the journal, where before only the exit
    code did and the cause had to be reproduced by hand."""
    with pytest.raises(WorkerError):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, body=_body(pr=12),
                prepare_exit=1,
                prepare_stderr="diffox prepare: git merge-base origin/dev failed while "
                               "reading the fork point\n")
    assert "fork point" in capsys.readouterr().err
    assert "settled" not in _funnel(seeded)


def test_empty_is_a_settlement_this_service_writes():
    assert "empty" in records.SETTLEMENTS
