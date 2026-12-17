"""The scheduled code scan (a switch per repository on the console's repositories page, off until the customer turns it
on, one scan a week at the most and only when the branch has moved, drawn from the credit as a scan started by hand is):
what makes a repository due (`code_scan_store.is_due`), what the hourly errand queues (`queue_due`, `deliveries`), what
the latest-scan exception in `forget_old` keeps, and the switch itself on the page and through its route.

THE RULE THIS HOLDS: a customer may turn the scan on in the settings or press its button, but nothing automatic may draw
credit merely because an account was opened. So the first things asserted are the ways nothing is queued: a repository
nobody switched, an account that is not allowed, a code switch that does not name it, a balance that is spent.
"""
from __future__ import annotations

import datetime as dt

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.service import code_scan_store, deliveries, preferences, records  # noqa: E402 - after the importorskip, on purpose
from diffox.service.code_scan_store import is_due  # noqa: E402
from tests.service import proto_seed  # noqa: E402
from tests.service.test_console import _settings  # noqa: E402
from tests.service import ledger_before  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

I = 9_501  # an installation no other test uses
#: GitHub's ids of three repositories, the cast's own (`proto_seed.repo_id`), so the page's list and the App's list agree on them.
R1, R2, R3 = proto_seed.repo_id("acme/api"), proto_seed.repo_id("acme/web"), proto_seed.repo_id("acme/docs")
NOW = dt.datetime(2026, 11, 10, 12, 0, tzinfo=dt.timezone.utc)
WEEK = dt.timedelta(days=7)


# ---- the rule, with no database ---------------------------------------------------------------------------------------------

class TestIsDue:
    def test_never_tried_is_due_whatever_the_branch_did(self):
        assert is_due(last_attempt=None, scanned_head=None, branch_head=None, now=NOW)
        assert is_due(last_attempt=None, scanned_head="a" * 40, branch_head="a" * 40, now=NOW)

    @pytest.mark.parametrize("age", [dt.timedelta(0), dt.timedelta(hours=1), dt.timedelta(days=6, hours=23)])
    def test_tried_within_the_week_is_not_due_however_much_the_branch_moved(self, age):
        assert not is_due(last_attempt=NOW - age, scanned_head="a" * 40, branch_head="b" * 40, now=NOW)
        assert not is_due(last_attempt=NOW - age, scanned_head=None, branch_head="b" * 40, now=NOW), "a failed try counts too"

    def test_the_week_is_from_the_attempt_and_it_is_the_whole_week(self):
        edge = NOW - WEEK
        assert is_due(last_attempt=edge, scanned_head="a" * 40, branch_head="b" * 40, now=NOW), "exactly a week ago: due"
        assert not is_due(last_attempt=edge + dt.timedelta(seconds=1), scanned_head="a" * 40, branch_head="b" * 40, now=NOW)

    def test_a_week_on_with_the_branch_unmoved_or_unknown_is_not_due(self):
        old = NOW - dt.timedelta(days=30)
        assert not is_due(last_attempt=old, scanned_head="a" * 40, branch_head="a" * 40, now=NOW), "no push, no scan"
        assert not is_due(last_attempt=old, scanned_head="a" * 40, branch_head=None, now=NOW), (
            "no free check left to compare is read as unchanged: it is what a quiet repository looks like")

    def test_a_week_on_with_the_branch_moved_is_due(self):
        assert is_due(last_attempt=NOW - dt.timedelta(days=8), scanned_head="a" * 40, branch_head="b" * 40, now=NOW)

    def test_no_attempt_ever_read_a_commit_is_due_once_a_week(self):
        """NO ATTEMPT READ A COMMIT AND MAY HAVE SPENT THE MODEL'S MONEY (each failed before it could: the clone, an empty repository,
        a missing key): none spent it, so one attempt a week is a job and not a cost. One that did has a `scanned_head` and is held to
        the branch moving."""
        assert is_due(last_attempt=NOW - dt.timedelta(days=8), scanned_head=None, branch_head=None, now=NOW)

    def test_the_week_is_the_policys_and_is_asked_for(self):
        assert code_scan_store.EVERY_DAYS == 7, "the design: at most once a week"
        assert is_due(last_attempt=NOW - dt.timedelta(days=2), scanned_head="a" * 40, branch_head="b" * 40, now=NOW, every_days=1)


# ---- the errand's queue, on the database ------------------------------------------------------------------------------------

def _account(db, *, status="allowed", lang=None, balance="5.00", iid=I, key=True):
    db.execute("INSERT INTO installations (installation_id, account_login, status, lang) VALUES (%s, 'acme', %s, %s) "
               "ON CONFLICT (installation_id) DO UPDATE SET status = EXCLUDED.status, uninstalled_at = NULL, lang = EXCLUDED.lang",
               (iid, status, lang))
    if balance is not None:
        ledger_before.credit(db, iid, balance)
    if key:
        # THE ACCOUNT'S OWN KEY (step 6 of the own-key program): without it its scheduled scan is not queued,
        # which `test_one_gate_holds_keyless_work.py` is about and this file is not. The key card's row; nothing opens it.
        db.execute("INSERT INTO provider_keys (installation_id, provider, sealed, tail) VALUES (%s, 'anthropic', "
                   "'v1.sealed.console-test', 'Q7xa') ON CONFLICT (installation_id, provider) DO NOTHING", (iid,))


def _on(db, repo="acme/api", rid=R1, *, product="inherit", iid=I):
    """Switch the repository's scheduled scan on through the writer the route uses."""
    assert preferences.set_repository(db, iid, repo, {"mode": "inherit", "product": product, "code_scan": "on"}, repository_id=rid)


def _settings_on(**over):
    return _settings(scan_repos=("*",), code_scan_repos=("*",), **over)


def _attempt(db, rid, *, state="done", head="a" * 40, ago=dt.timedelta(days=8), iid=I, repo="acme/api", reads=None, error=None,
             cost=None):
    """A code scan row as an earlier run left it: `ago` before the database's now. It has a commit when it finished, and when it
    failed only if it `reads` one: a failure after the fetch records the commit it read, one before it (the clone) does not. A
    failure carries the `error` word and the `cost` the model client's ledger totalled, as `code_scan_job` writes them
    (`TestWhatAFailureLeavesTheSchedule` in `test_the_code_scan_job.py` runs the real job and holds these shapes): `setup:...` and no
    cost when there was no model client; `model:...` and a cost of 0 when every call was refused before a stream opened, NULL when a
    stream was lost after it opened; `ceiling` and `no_answer` and the cost they spent."""
    seconds = ago.total_seconds()
    keeps = (state == "done") if reads is None else reads
    db.execute(
        "INSERT INTO code_scans (installation_id, repository_id, repo, product, lang, trigger, state, head_sha, error, cost_usd, "
        "queued_at, scanned_at) VALUES (%s, %s, %s, 'normal', 'en', 'manual', %s, %s, %s, %s, now() - make_interval(secs => %s), "
        "now() - make_interval(secs => %s))", (iid, rid, repo, state, head if keeps else None, error, cost, seconds, seconds))


def _branch(db, rid, head, *, iid=I, repo="acme/api", ago=dt.timedelta(0)):
    """The free check of a push to the default branch: it finished at `head`, `ago` before the database's now."""
    seconds = ago.total_seconds()
    db.execute("INSERT INTO repo_scans (installation_id, repository_id, repo, state, branch, head_sha, queued_at, scanned_at) "
               "VALUES (%s, %s, %s, 'done', 'main', %s, now() - make_interval(secs => %s), now() - make_interval(secs => %s))",
               (iid, rid, repo, head, seconds, seconds))


def _branch_failed(db, rid, *, iid=I, repo="acme/api", ago=dt.timedelta(0)):
    """The free check of a push that FAILED: a failed check writes no commit (`scan_store.fail`)."""
    seconds = ago.total_seconds()
    db.execute("INSERT INTO repo_scans (installation_id, repository_id, repo, state, error, queued_at, scanned_at) "
               "VALUES (%s, %s, %s, 'failed', 'clone', now() - make_interval(secs => %s), now() - make_interval(secs => %s))",
               (iid, rid, repo, seconds, seconds))


def _rows(db, iid=I):
    return db.execute("SELECT repository_id, trigger, requested_by, product, lang, state FROM code_scans "
                      "WHERE installation_id = %s AND trigger = 'auto' ORDER BY scan_id", (iid,)).fetchall()


class TestWhatIsQueued:
    def test_a_repository_switched_on_and_never_scanned_is_queued_as_an_auto_scan_for_nobody(self, db):
        _account(db)
        _on(db)
        run = code_scan_store.queue_due(db, _settings_on())
        assert (run.scheduled, run.due, run.queued) == (1, 1, 1)
        assert _rows(db) == [(R1, "auto", None, "normal", "en", "pending")], "no one requested it; the box's default language"
        assert db.execute("SELECT count(*) FROM webhook_deliveries WHERE installation_id = %s AND kind = 'console_code_scan'",
                          (I,)).fetchone()[0] == 1, "the job the worker claims is queued with it"

    def test_the_findings_are_written_in_the_language_the_account_chose_for_its_reviews(self, db):
        _account(db, lang="tr")
        _on(db)
        code_scan_store.queue_due(db, _settings_on())
        assert _rows(db)[0][4] == "tr"

    def test_a_repository_nobody_switched_is_not_queued_and_a_switched_one_beside_it_is(self, db):
        """THE DEFAULT IS OFF: an account with settings for other things and a repository with none."""
        _account(db)
        preferences.set_repository(db, I, "acme/docs", {"mode": "manual", "product": "inherit"}, repository_id=R2)
        run = code_scan_store.queue_due(db, _settings_on())
        assert (run.scheduled, run.queued) == (0, 0) and _rows(db) == []
        _on(db)
        run = code_scan_store.queue_due(db, _settings_on())
        assert (run.scheduled, run.queued) == (1, 1) and [r[0] for r in _rows(db)] == [R1], "positive control"

    @pytest.mark.parametrize("status", ["pending", "blocked"])
    def test_an_account_that_is_not_allowed_queues_nothing(self, db, status):
        _account(db, status=status)
        _on(db)
        assert code_scan_store.queue_due(db, _settings_on()).queued == 0 and _rows(db) == []
        db.execute("UPDATE installations SET status = 'allowed' WHERE installation_id = %s", (I,))
        assert code_scan_store.queue_due(db, _settings_on()).queued == 1, "positive control: the same account, allowed"

    def test_an_uninstalled_account_queues_nothing(self, db):
        _account(db)
        _on(db)
        db.execute("UPDATE installations SET uninstalled_at = now() WHERE installation_id = %s", (I,))
        assert code_scan_store.queue_due(db, _settings_on()).queued == 0 and _rows(db) == []

    def test_a_code_switch_that_does_not_name_the_repository_queues_nothing(self, db):
        """THE ROLLBACK IS THE SAME EMPTY SWITCH: with `DIFFOX_CODE_SCAN_REPOS` empty or naming others nothing is queued here."""
        _account(db)
        _on(db)
        for naming in ((), ("acme/web",)):
            run = code_scan_store.queue_due(db, _settings(scan_repos=("*",), code_scan_repos=naming))
            assert (run.scheduled, run.queued) == (0, 0) and _rows(db) == [], naming
        assert code_scan_store.queue_due(db, _settings_on()).queued == 1, "positive control: the switch names it"

    def test_a_spent_balance_holds_nothing_back_and_a_missing_key_is_counted_apart(self, db):
        _account(db, balance="0", key=False)
        _on(db)
        run = code_scan_store.queue_due(db, _settings_on())
        assert (run.due, run.queued, run.no_key) == (1, 0, 1) and _rows(db) == []
        _account(db, balance=None)
        run = code_scan_store.queue_due(db, _settings_on())
        assert (run.due, run.queued, run.no_key) == (1, 1, 0), "control: the same spent account, its key stored"

    def test_the_repositorys_own_product_is_the_scans(self, db):
        _account(db)
        _on(db, product="ultra")
        code_scan_store.queue_due(db, _settings_on(ultra_selectable=True))
        assert _rows(db)[0][3] == "ultra"

    def test_a_second_run_right_after_queues_nothing_more(self, db):
        """THE WAITING SCAN IS THE WEEK'S ATTEMPT: the hourly run does not find the repository due again every hour."""
        _account(db)
        _on(db)
        assert code_scan_store.queue_due(db, _settings_on()).queued == 1
        again = code_scan_store.queue_due(db, _settings_on())
        assert (again.scheduled, again.due, again.queued) == (1, 0, 0) and len(_rows(db)) == 1


class TestWhenARepositoryIsDue:
    """`is_due`'s rule through the database's three facts: the last attempt, the commit the last finished scan read, and the
    branch's tip as the newest finished free check saw it."""

    def _queued(self, db):
        return code_scan_store.queue_due(db, _settings_on()).queued

    def test_scanned_a_week_ago_and_the_branch_has_moved_is_queued(self, db):
        _account(db)
        _on(db)
        _attempt(db, R1, head="a" * 40)
        _branch(db, R1, "b" * 40)
        assert self._queued(db) == 1

    def test_scanned_a_week_ago_and_the_branch_has_not_moved_is_not_queued(self, db):
        _account(db)
        _on(db)
        _attempt(db, R1, head="a" * 40)
        _branch(db, R1, "a" * 40)
        assert self._queued(db) == 0

    def test_scanned_a_week_ago_and_nobody_has_pushed_is_not_queued(self, db):
        _account(db)
        _on(db)
        _attempt(db, R1, head="a" * 40)
        assert self._queued(db) == 0, "no free check on record: no push in the thirty days they are kept"

    def test_scanned_three_days_ago_is_not_queued_though_the_branch_moved(self, db):
        _account(db)
        _on(db)
        _attempt(db, R1, head="a" * 40, ago=dt.timedelta(days=3))
        _branch(db, R1, "b" * 40)
        assert self._queued(db) == 0
        db.execute("UPDATE code_scans SET queued_at = now() - interval '8 days', scanned_at = now() - interval '8 days' "
                   "WHERE installation_id = %s", (I,))
        assert self._queued(db) == 1, "positive control: the same rows a week on"

    def test_a_scan_the_customer_started_by_hand_is_the_weeks_scan(self, db):
        _account(db)
        _on(db)
        _attempt(db, R1, head="a" * 40, ago=dt.timedelta(hours=2))
        _branch(db, R1, "b" * 40)
        assert self._queued(db) == 0

    def test_a_free_check_from_before_the_last_scan_is_not_a_push_since(self, db):
        """A check that finished before the scan saw the branch before the scan read it. Compared as it stood, its
        commit differed from the scan's every week and a scan was queued and charged each week, for a branch that had
        not moved, until the old check was forgotten."""
        _account(db)
        _on(db)
        _branch(db, R1, "b" * 40, ago=dt.timedelta(days=12))
        _attempt(db, R1, head="c" * 40, ago=dt.timedelta(days=9))
        assert self._queued(db) == 0, "the scan is the newer word on the tip"
        _branch(db, R1, "d" * 40, ago=dt.timedelta(days=1))
        assert self._queued(db) == 1, "positive control: a check AFTER the scan that saw another commit is a push since"

    def test_a_push_whose_free_check_failed_does_not_set_the_schedule_off(self, db):
        """THE SCENARIO: a check done at one commit, the next push's check failed (it writes no commit), and a scan that
        read the real tip. The failed check is no word on the tip at all and the old one is older than the scan."""
        _account(db)
        _on(db)
        _branch(db, R1, "b" * 40, ago=dt.timedelta(days=12))
        _branch_failed(db, R1, ago=dt.timedelta(days=10))
        _attempt(db, R1, head="c" * 40, ago=dt.timedelta(days=9))
        assert self._queued(db) == 0

    def test_a_check_finished_at_the_moment_of_the_scan_is_not_after_it(self, db):
        _account(db)
        _on(db)
        _branch(db, R1, "b" * 40, ago=dt.timedelta(days=9))
        _attempt(db, R1, head="c" * 40, ago=dt.timedelta(days=9))
        assert self._queued(db) == 0

    def test_a_finished_free_check_with_no_time_is_no_word_on_the_tip(self, db):
        """A row that says finished and says when never: its age is unknown, so it is not taken for newer than the scan. Wrong the
        cheap way, a missed push and not a charge."""
        _account(db)
        _on(db)
        db.execute("INSERT INTO repo_scans (installation_id, repository_id, repo, state, branch, head_sha, queued_at) "
                   "VALUES (%s, %s, 'acme/api', 'done', 'main', %s, now() - interval '12 days')", (I, R1, "b" * 40))
        _attempt(db, R1, head="c" * 40, ago=dt.timedelta(days=9))
        assert self._queued(db) == 0

    def test_a_scan_that_failed_after_reading_the_branch_is_not_run_again_for_a_branch_that_did_not_move(self, db):
        """A scan that fails after the model ran (a ceiling of a dollar, no answer) is not charged to the customer and
        costs the box; run again every week for a branch that had not moved, such a repository cost a dollar a week for
        nothing. It is held to the branch moving like a finished one."""
        _account(db)
        _on(db)
        _attempt(db, R1, state="failed", head="a" * 40, reads=True, error="ceiling", cost=1.0, ago=dt.timedelta(days=9))
        assert self._queued(db) == 0, "no push on record"
        _branch(db, R1, "a" * 40, ago=dt.timedelta(days=1))
        assert self._queued(db) == 0, "a check after it saw the commit it read"
        _branch(db, R1, "b" * 40, ago=dt.timedelta(hours=1))
        assert self._queued(db) == 1, "positive control: the branch moved since"

    def test_the_newest_attempt_that_read_a_commit_is_the_one_the_branch_is_held_to(self, db):
        """A finished scan at one commit and, after it, a failure that read another (the branch where the failure read it): not run
        again. Held to the finished scan alone, the two differ and the failure would be run again at once, week after week."""
        _account(db)
        _on(db)
        _attempt(db, R1, state="done", head="a" * 40, ago=dt.timedelta(days=20))
        _attempt(db, R1, state="failed", head="b" * 40, reads=True, error="no_answer", cost=0.4, ago=dt.timedelta(days=9))
        _branch(db, R1, "b" * 40, ago=dt.timedelta(days=1))
        assert self._queued(db) == 0

    @pytest.mark.parametrize("error, cost", [("setup:MissingKeyError", None), ("model:APIConnectionError", 0)],
                             ids=["no model client", "every call refused before a stream opened"])
    def test_a_failure_that_spent_nothing_is_tried_again_a_week_on_though_the_branch_did_not_move(self, db, error, cost):
        """A missing key (`setup:MissingKeyError`) is raised after the fetch and before any call, so the failure records
        a commit and no money; held to the branch moving, the repository would not be tried again after the operator
        mended the key. The same for a model that refused every call before a stream opened (a credit balance at zero):
        the client's ledger totals a known zero. The week is from the attempt, so not before it."""
        _account(db)
        _on(db)
        _attempt(db, R1, state="failed", head="a" * 40, reads=True, error=error, cost=cost, ago=dt.timedelta(days=3))
        _branch(db, R1, "a" * 40, ago=dt.timedelta(days=1))
        assert self._queued(db) == 0, "not within the week"
        db.execute("UPDATE code_scans SET queued_at = now() - interval '9 days', scanned_at = now() - interval '9 days' "
                   "WHERE installation_id = %s", (I,))
        assert self._queued(db) == 1, "a week on, with the branch where the failure read it: tried again"

    def test_a_failure_whose_cost_nobody_saw_may_have_been_billed_and_is_held_to_the_branch(self, db):
        """A stream that opened and was lost has a bill the vendor may have charged and nothing here saw
        (`LLMClient._send`: its row says unmeasured, not free), so `llm.dollars()` is NULL and so is the run's `calls`
        (the scan raised before it returned). Told from `setup:` by the word and not by the NULLs, which the two
        share."""
        _account(db)
        _on(db)
        _attempt(db, R1, state="failed", head="a" * 40, reads=True, error="model:RemoteProtocolError", cost=None,
                 ago=dt.timedelta(days=9))
        _branch(db, R1, "a" * 40, ago=dt.timedelta(days=1))
        assert self._queued(db) == 0, "held to the branch, which did not move"
        _branch(db, R1, "b" * 40, ago=dt.timedelta(hours=1))
        assert self._queued(db) == 1, "positive control: the branch moved since"

    def test_a_failure_with_no_word_is_judged_by_its_money_alone(self, db):
        """The job always writes a word and the column allows none: a NULL word is not a `setup:` one, so the cost decides (and `NULL
        <> 'setup:'` is NULL, which would have dropped the row from the schedule altogether)."""
        _account(db)
        _on(db)
        _attempt(db, R1, state="failed", head="a" * 40, reads=True, error=None, cost=0.4, ago=dt.timedelta(days=9))
        _branch(db, R1, "a" * 40, ago=dt.timedelta(days=1))
        assert self._queued(db) == 0

    def test_a_row_that_records_money_and_no_commit_is_no_word_on_the_branch(self, db):
        """Malformed, and the guard is cheap: a failure that records a cost and no commit is not taken for the newest attempt that read
        one, so it does not blank out the commit an earlier finished scan read."""
        _account(db)
        _on(db)
        _attempt(db, R1, state="done", head="a" * 40, ago=dt.timedelta(days=20))
        _attempt(db, R1, state="failed", reads=False, cost=0.3, ago=dt.timedelta(days=9))
        _branch(db, R1, "a" * 40, ago=dt.timedelta(days=1))
        assert self._queued(db) == 0

    def test_a_failure_that_read_nothing_does_not_erase_the_commit_an_earlier_scan_read(self, db):
        """A clone that failed (no commit) after a finished scan: the branch is held to what the finished scan read, so a branch that
        did not move is not scanned again because the last attempt happened to be a failure."""
        _account(db)
        _on(db)
        _attempt(db, R1, state="done", head="a" * 40, ago=dt.timedelta(days=20))
        _attempt(db, R1, state="failed", reads=False, ago=dt.timedelta(days=9))
        _branch(db, R1, "a" * 40, ago=dt.timedelta(days=1))
        assert self._queued(db) == 0

    def test_a_failed_try_is_tried_again_a_week_on_and_not_before(self, db):
        _account(db)
        _on(db)
        _attempt(db, R1, state="failed", ago=dt.timedelta(days=3))
        assert self._queued(db) == 0
        db.execute("UPDATE code_scans SET queued_at = now() - interval '8 days', scanned_at = now() - interval '8 days'")
        assert self._queued(db) == 1

    def test_the_oldest_and_the_never_tried_come_first_and_the_run_has_a_ceiling(self, db):
        _account(db)
        for repo, rid in (("acme/api", R1), ("acme/web", R2), ("acme/docs", R3)):
            _on(db, repo, rid)
        _attempt(db, R1, head="a" * 40, ago=dt.timedelta(days=9), repo="acme/api")
        _attempt(db, R2, head="a" * 40, ago=dt.timedelta(days=30), repo="acme/web")
        _branch(db, R1, "b" * 40)
        _branch(db, R2, "b" * 40, repo="acme/web")
        run = code_scan_store.queue_due(db, _settings_on(), limit=2)
        assert (run.scheduled, run.due, run.queued, run.over_limit) == (3, 3, 2, 1)
        assert [r[0] for r in _rows(db)] == [R3, R2], "acme/docs never tried, then acme/web, tried longest ago; acme/api waits"
        later = code_scan_store.queue_due(db, _settings_on(), limit=2)
        assert (later.due, later.queued) == (1, 1) and [r[0] for r in _rows(db)] == [R3, R2, R1], "the hour after, the rest"

    def test_the_ceiling_is_a_policy_that_is_not_the_customers(self):
        assert code_scan_store.PER_RUN == 10


class TestALockHeldByAnotherRequest:
    def test_a_repository_whose_lock_is_held_costs_that_repository_and_not_the_run(self, db, another_connection, monkeypatch):
        _account(db)
        _on(db, "acme/api", R1)
        _on(db, "acme/web", R2)
        monkeypatch.setattr(records, "RESERVE_LOCK_TIMEOUT_MS", 200)
        other = another_connection()
        # `another_connection` sees only what the session's connection committed: the account is its own to write
        db.commit()
        try:
            assert code_scan_store.queue_code_scan(other, installation_id=I, repository_id=R1, repo="acme/api", product="normal",
                                                   lang="en", trigger="manual", requested_by=7) is not None
            run = code_scan_store.queue_due(db, _settings_on())
            assert (run.due, run.queued, run.busy) == (2, 1, 1), run
            assert [r[0] for r in _rows(db)] == [R2], "the other repository was queued"
        finally:
            other.rollback()
            db.execute("DELETE FROM webhook_deliveries WHERE installation_id = %s", (I,))
            db.execute("DELETE FROM code_scans WHERE installation_id = %s", (I,))
            db.execute("DELETE FROM installations WHERE installation_id = %s", (I,))
            db.commit()


# ---- what the errand keeps -------------------------------------------------------------------------------------------------

class TestWhatTheHourlyForgettingKeeps:
    def _count(self, db, rid):
        return db.execute("SELECT count(*) FROM code_scans WHERE installation_id = %s AND repository_id = %s", (I, rid)).fetchone()[0]

    def test_the_latest_scan_of_a_repository_switched_on_outlives_the_thirty_days_and_older_ones_do_not(self, db):
        """OTHERWISE A QUIET REPOSITORY READS AS NEVER SCANNED AND IS SCANNED AGAIN EVERY MONTH, for a branch that did not move."""
        _account(db)
        _on(db, "acme/api", R1)
        _attempt(db, R1, ago=dt.timedelta(days=60))
        _attempt(db, R1, ago=dt.timedelta(days=45))
        assert code_scan_store.forget_old(db) == 1, "the older of the two goes"
        assert self._count(db, R1) == 1, "the latest stays, though it is past the thirty days"
        assert db.execute("SELECT queued_at < now() - interval '40 days' FROM code_scans WHERE installation_id = %s", (I,)
                          ).fetchone()[0], "and it is the 45-day one"

    def test_a_scan_that_failed_after_the_finished_one_does_not_cost_it_its_place(self, db):
        """Kept by "the latest that is not waiting", the finished scan went at thirty days and the failed one after it
        stayed, the commit the schedule compares against was gone, and the repository was scanned and charged again."""
        _account(db)
        _on(db, "acme/api", R1)
        _attempt(db, R1, state="done", head="a" * 40, ago=dt.timedelta(days=50))
        _attempt(db, R1, state="failed", ago=dt.timedelta(days=35))
        assert code_scan_store.forget_old(db) == 1, "the failed one, which nothing needs, goes"
        assert db.execute("SELECT state FROM code_scans WHERE installation_id = %s AND repository_id = %s", (I, R1)).fetchall() == [
            ("done",)], "the finished one stays"

    def test_the_repository_is_not_scanned_again_for_nothing_after_the_forgetting(self, db):
        """THE WHOLE OF IT, from the rows to the queue: a finished scan, a failure after it, thirty days on, the branch where the scan
        read it. Nothing is queued, so nothing is charged."""
        _account(db)
        _on(db, "acme/api", R1)
        _attempt(db, R1, state="done", head="a" * 40, ago=dt.timedelta(days=50))
        _attempt(db, R1, state="failed", ago=dt.timedelta(days=35))
        _branch(db, R1, "a" * 40, ago=dt.timedelta(days=1))
        code_scan_store.forget_old(db)
        assert code_scan_store.queue_due(db, _settings_on()).queued == 0

    def test_a_failure_inside_the_thirty_days_is_kept_beside_the_finished_scan(self, db):
        _account(db)
        _on(db, "acme/api", R1)
        _attempt(db, R1, state="done", head="a" * 40, ago=dt.timedelta(days=50))
        _attempt(db, R1, state="failed", ago=dt.timedelta(days=5))
        assert code_scan_store.forget_old(db) == 0

    def test_a_scheduled_repository_with_no_finished_scan_still_forgets_its_old_failures(self, db):
        """With no finished scan the "latest finished" subquery is NULL, and a predicate that is NULL deletes nothing,
        so a repository whose clone always fails kept every failed attempt for ever, past the thirty days."""
        _account(db)
        _on(db, "acme/api", R1)
        _attempt(db, R1, state="failed", ago=dt.timedelta(days=40))
        _attempt(db, R1, state="failed", ago=dt.timedelta(days=35))
        _attempt(db, R1, state="failed", ago=dt.timedelta(days=5))
        assert code_scan_store.forget_old(db) == 2, "the two past the thirty days"
        assert self._count(db, R1) == 1, "the one inside them stays"

    def test_a_repository_nobody_switched_on_forgets_all_of_its_old_scans(self, db):
        _account(db)
        _attempt(db, R2, ago=dt.timedelta(days=45), repo="acme/web")
        assert code_scan_store.forget_old(db) == 1 and self._count(db, R2) == 0

    def test_a_switch_turned_off_lets_the_latest_go_too(self, db):
        _account(db)
        _on(db, "acme/api", R1)
        _attempt(db, R1, ago=dt.timedelta(days=45))
        assert code_scan_store.forget_old(db) == 0, "positive control: on, it is kept"
        preferences.set_repository(db, I, "acme/api", {"mode": "inherit", "product": "inherit", "code_scan": "inherit"},
                                   repository_id=R1)
        assert code_scan_store.forget_old(db) == 1

    def test_a_scan_inside_the_thirty_days_is_never_forgotten(self, db):
        _account(db)
        _attempt(db, R2, ago=dt.timedelta(days=5), repo="acme/web")
        assert code_scan_store.forget_old(db) == 0

    def test_the_ids_in_an_account_that_stores_none_do_not_break_the_query(self, db):
        """An entry with no id, one that is not an object, and an account with no settings at all."""
        _account(db)
        db.execute("UPDATE installations SET repository_settings = %s::jsonb WHERE installation_id = %s",
                   ('{"acme/old": {"code_scan": "on", "repository": "acme/old"}, "junk": 7, '
                    '"acme/huge": {"code_scan": "on", "repository": "acme/huge", "repository_id": 999999999999999999999999}}', I))
        _attempt(db, R1, ago=dt.timedelta(days=45))
        assert code_scan_store.forget_old(db) == 1, (
            "no id names no repository and an id too long for a bigint is none, so nothing is kept for either, and the query still runs")
        db.execute("UPDATE installations SET repository_settings = NULL WHERE installation_id = %s", (I,))
        assert code_scan_store.queue_due(db, _settings_on()).scheduled == 0


# ---- the hourly errand -----------------------------------------------------------------------------------------------------

class TestTheHourlyErrand:
    def test_the_errand_is_not_asked_while_the_code_switch_names_nothing(self, db):
        _account(db)
        _on(db)
        assert deliveries._code_scan_schedule_errand(db, _settings(code_scan_repos=())) == "not asked"
        assert _rows(db) == []
        assert "not asked" in deliveries._schedule_said("not asked")

    def test_the_errand_answers_the_run_and_says_every_figure(self, db):
        _account(db)
        _on(db)
        run = deliveries._code_scan_schedule_errand(db, _settings_on())
        assert run.queued == 1
        said = deliveries._schedule_said(run)
        for part in ("1 queued", "1 switched on", "1 due", "0 left for a missing Anthropic key", "0 left for a later hour",
                     "0 already waiting", "0 busy"):
            assert part in said, (part, said)

    def test_an_errand_that_failed_says_so_and_is_not_an_empty_run(self, db, monkeypatch, capsys):
        def broken(*args, **kwargs):
            raise RuntimeError("the schedule broke")

        monkeypatch.setattr(code_scan_store, "queue_due", broken)
        assert deliveries._code_scan_schedule_errand(db, _settings_on()) is None
        assert "the scheduled code scans' errand failed: RuntimeError" in capsys.readouterr().err
        assert deliveries._schedule_said(None) == "FAILED, see above"
        assert deliveries._schedule_said(None) != deliveries._schedule_said("not asked")

    def test_settings_that_cannot_be_read_fail_inside_the_errand_and_not_the_hourly_run(self, capsys):
        """`test_reconcile.py` runs `deliveries.main` on stand-ins for the connection and the settings; the errand reads its switch
        inside its own try, as the other errands read theirs, so a stand-in is a reported failure and not a dead run."""
        assert deliveries._code_scan_schedule_errand(object(), object()) is None
        assert "the scheduled code scans' errand failed: AttributeError" in capsys.readouterr().err

    def test_a_failed_errand_leaves_the_transaction_usable_for_the_ones_after_it(self, db, monkeypatch):
        """IN A SAVEPOINT OF ITS OWN: the price journal and the rest share the transaction."""
        def broken(conn, *args, **kwargs):
            conn.execute("SELECT 1 FROM table_that_is_not_there")

        monkeypatch.setattr(code_scan_store, "queue_due", broken)
        assert deliveries._code_scan_schedule_errand(db, _settings_on()) is None
        assert db.execute("SELECT 1").fetchone() == (1,)


# ---- the switch: the page and the route ------------------------------------------------------------------------------------


class TestTheWriterKeepsAStoredChoice:
    def test_validate_accepts_the_two_and_the_three_and_nothing_else(self):
        two = {"mode": "automatic", "product": "inherit"}
        assert preferences.validate_repository(two) == {"mode": "automatic"}
        assert preferences.validate_repository({**two, "code_scan": "on"}) == {"mode": "automatic", "code_scan": "on"}
        assert preferences.validate_repository({**two, "code_scan": "inherit"}) == {"mode": "automatic"}
        for bad in ({"mode": "automatic"}, {**two, "code_scan": "yes"}, {**two, "other": "on"}, {"product": "inherit"}):
            with pytest.raises(ValueError):
                preferences.validate_repository(bad)

    def test_a_stored_choice_is_found_by_id_after_a_rename(self, db):
        _account(db)
        _on(db, "acme/old", R1)
        assert preferences.set_repository(db, I, "acme/new", {"mode": "manual", "product": "inherit"}, repository_id=R1)
        assert preferences.resolve(db, I, "acme/new", repository_id=R1).code_scan is True, "kept across the rename"
