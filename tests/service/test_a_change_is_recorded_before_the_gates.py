"""A push and a merged pull request reach the repo diary before the allowlist and the cap (step 3c/3d of the
front door), and the diary's start is queued when an installation is admitted or gains repositories.

Real Postgres throughout: what is asserted is the row the door leaves in `webhook_deliveries`, and one test drives
`queue.claim_next` on separate connections because an advisory lock is only a lock between backends.

THE PAYLOADS. The push is `diary_push_payload.json`, a real delivery (provenance in `test_identity.py`), with
only the fields a case is about changed. The merged pull request is `test_webhook._closed` (its provenance is
in its docstring). `_added`'s `repositories_added` entries carry the five keys, with the types, of the
`installation_repositories.added` this service stored as 5578f4c0-c154-11f1-803b-e0dd3b843055 — read back out of
`webhook_deliveries.body` on the deployment box on 2026-11-01, types only.
"""
from __future__ import annotations

import copy
import itertools
import json
import pathlib

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
pytest.importorskip("fastapi", reason="the `service` extra is not installed")

from diffox.service import diary_store, queue, records, webhook  # noqa: E402
from diffox.service.identity import diary_pr_id, diary_start_id  # noqa: E402
from diffox.service.queue import Outcome, claim_next_fairly  # noqa: E402
from tests.service.diary_fakes import _job  # noqa: E402
from tests.service.test_queue import worker  # noqa: E402,F401 - a fixture, found by name
from tests.service.test_webhook import (  # noqa: E402
    _client, _closed, _delivery_row, _finding, _install, _installation, _pr, _settings, _stamps,
)
from tests.service.test_webhook import _post as _post_one  # noqa: E402

_PUSH = json.loads((pathlib.Path(__file__).parent / "diary_push_payload.json").read_text())
_NO_OBJECT = "0" * 40


def _push(installation_id, *, ref, deleted=False, repository_id=501, default_branch="main"):
    """The real push with the installation, repository, ref and default branch of the case. A deletion is
    what GitHub sends for one: `deleted`, an all-zeros `after`, no `head_commit` and no commits."""
    payload = copy.deepcopy(_PUSH)
    payload["installation"]["id"] = installation_id
    payload["repository"]["id"] = repository_id
    payload["repository"]["default_branch"] = default_branch
    payload["ref"] = ref
    if deleted:
        payload.update(deleted=True, after=_NO_OBJECT, head_commit=None, commits=[])
    return payload


def _added(installation_id, *, ids):
    payload = _installation(installation_id, action="added")
    payload["repositories_added"] = [
        {"id": one, "node_id": f"R_{one}", "name": f"r{one}", "full_name": f"acme/r{one}", "private": False}
        for one in ids]
    return payload


def _branches(db, installation_id, repository_id, *, default, diary):
    diary_store.store_branches(db, installation_id=installation_id, repository_id=repository_id,
                               default_branch=default, diary_branch=diary, counted=None)
    db.commit()


#: THE DELIVERY IDS THIS MODULE'S TESTS POSTED, which `_owning` deletes. A row the door settles without a
#: queue (`no_trigger`) carries no installation id, so the installation column cannot find it; and a
#: jsonb cast over the whole table can not be used to find it either: the shared test database holds
#: another test's committed, 60,000-deep body that no cast survives.
_SENT: list = []

#: THIS MODULE'S OWN DELIVERY IDS, never `test_webhook._next`'s `d-N`. That module is imported here under a
#: second name (`tests.service...`) from the one pytest collects, so its counter starts again at 1 and would
#: repeat an id the collected copy used. The collected copy removes what it commits after each test, so that
#: repeat no longer finds a row; the door would answer `replay` to a first delivery if it ever did, and this
#: module does not depend on the other's housekeeping.
_IDS = itertools.count(1)


def _post(client, payload, **kw):
    delivery, response = _post_one(client, payload, delivery=f"gate-{next(_IDS)}", **kw)
    _SENT.append(delivery)
    return delivery, response


def _jobs(db, installation_id, kind):
    """How many rows of one KIND the installation has: the column the door writes, not a delivery-id
    pattern that a changed id format would turn into a count of nothing."""
    return db.execute("SELECT count(*) FROM webhook_deliveries WHERE installation_id = %s AND kind = %s",
                      (installation_id, kind)).fetchone()[0]


def _installation_status(db, installation_id):
    return db.execute("SELECT status FROM installations WHERE installation_id = %s",
                      (installation_id,)).fetchone()[0]


def _body(db, delivery_id):
    return bytes(db.execute("SELECT body FROM webhook_deliveries WHERE delivery_id = %s",
                            (delivery_id,)).fetchone()[0])


class _owning:
    """Removes, in a `finally`, what a test committed under its own installation ids and repositories: the
    front door commits, so `db`'s rollback takes none of it back (the reason `test_webhook` has a fixture that
    removes what its tests commit, which this module's tests, collected apart from it, do not get)."""

    def __init__(self, db, *installations, repositories=()):
        self.db, self.installations, self.repositories = db, installations, repositories

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.rollback()
        for inst in self.installations:
            self.db.execute("DELETE FROM findings WHERE review_id IN "
                            "(SELECT review_id FROM reviews WHERE installation_id = %s)", (inst,))
            self.db.execute("DELETE FROM reviews WHERE installation_id = %s", (inst,))
            self.db.execute("DELETE FROM webhook_deliveries WHERE installation_id = %s", (inst,))
            self.db.execute("DELETE FROM installations WHERE installation_id = %s", (inst,))
        self.db.execute("DELETE FROM webhook_deliveries WHERE delivery_id = ANY(%s)", (list(_SENT),))
        _SENT.clear()
        for repository in self.repositories:
            self.db.execute("DELETE FROM diary_branches WHERE repository_id = %s", (repository,))
        self.db.commit()


def test_a_push_to_the_diary_branch_is_queued_even_over_the_daily_cap(db):
    inst = 12_020  # not 12_001: that id is test_webhook.py's own, and a block of ids stays one file's
    with _owning(db, inst, repositories=(501,)):
        _install(db, inst, "allowed")
        client = _client(db, settings=_settings(daily_review_cap=1))
        _post(client, _pr(inst, action="opened", number=1, sha="cap0001"))          # spends today's cap
        capped, _ = _post(client, _pr(inst, action="synchronize", number=1, sha="cap0002"))
        assert _delivery_row(db, capped)["state"] == webhook.STATE_CAPPED, "the cap is spent and does refuse"
        _branches(db, inst, 501, default="main", diary="dev")
        d, r = _post(client, _push(inst, ref="refs/heads/dev"), event="push")
        assert r.status_code == 202
        assert (_delivery_row(db, d)["state"], _delivery_row(db, d)["kind"]) == ("pending", "diary_push")


def test_which_pushes_are_queued(db):
    inst = 12_002
    with _owning(db, inst, repositories=(501, 999)):
        _install(db, inst, "allowed")
        client = _client(db)
        _branches(db, inst, 501, default="main", diary="dev")

        def state(**kw):
            return _delivery_row(db, _post(client, _push(inst, **kw), event="push")[0])["state"]

        assert state(ref="refs/heads/main") == "pending"              # the default branch
        assert state(ref="refs/heads/feat/x") == "no_trigger"         # a feature branch arrives through its PR
        assert state(ref="refs/tags/v1") == "pending"                 # the worker decides whether it is on a tracked branch
        assert state(ref="refs/tags/v1", deleted=True) == "pending"   # a deleted tag reaches forget_tag
        assert state(ref="refs/heads/dev", deleted=True) == "no_trigger"
        assert state(ref="refs/heads/anything", repository_id=999) == "pending"   # not derived yet: the worker decides


def test_the_payload_default_branch_wins_over_a_stale_stored_one(db):
    """The stored default is up to a day old; a repository renamed its default this morning."""
    inst = 12_011
    with _owning(db, inst, repositories=(501,)):
        _install(db, inst, "allowed")
        client = _client(db)
        _branches(db, inst, 501, default="master", diary="dev")
        d, _ = _post(client, _push(inst, ref="refs/heads/main", default_branch="main"), event="push")
        assert _delivery_row(db, d)["state"] == "pending"
        d, _ = _post(client, _push(inst, ref="refs/heads/master", default_branch="main"), event="push")
        assert _delivery_row(db, d)["state"] == "no_trigger"


def test_a_pending_installation_records_and_a_blocked_one_gets_nothing(db):
    with _owning(db, 12_003, 12_004, 12_005):
        for inst, status, expected in ((12_003, "pending", "pending"), (12_004, "blocked", "not_allowed")):
            _install(db, inst, status)
            d, _ = _post(_client(db), _push(inst, ref="refs/heads/main"), event="push")
            assert _delivery_row(db, d)["state"] == expected
        d, _ = _post(_client(db), _push(12_005, ref="refs/heads/main"), event="push")           # no row at all
        assert _delivery_row(db, d)["state"] == "not_allowed"


def test_a_push_the_diary_cannot_read_falls_through_to_the_allowlist(db):
    inst = 12_012
    with _owning(db, inst):
        _install(db, inst, "allowed")
        unreadable = _push(inst, ref="refs/heads/main")
        del unreadable["repository"]["id"]
        d, _ = _post(_client(db), unreadable, event="push")
        row = _delivery_row(db, d)
        assert (row["state"], row["kind"]) == ("no_trigger", None)


def test_a_merged_pull_request_queues_its_diary_job_beside_the_merge_stamp(db):
    """A REVIEWED pull request, so `_record_merge` has a stamp to write: the diary row and the stamp (or, when a
    finding is waiting to be judged, the `merge` row) are both there after the one delivery."""
    inst = 12_006
    with _owning(db, inst):
        _install(db, inst, "allowed")
        client = _client(db)
        _post(client, _pr(inst, action="opened", number=12, sha="m0001"))
        assert _stamps(db, inst, 12) == (None, None)
        d, _ = _post(client, _closed(inst, number=12, sha="m0001", merged=True, repository_id=501))
        assert _delivery_row(db, d)["state"] == webhook.STATE_MERGE_RECORDED
        assert _stamps(db, inst, 12)[0] is not None, "the merge stamp is written"
        job = diary_pr_id(inst, 501, 12)
        assert _job(db, job) == ("diary_pr", "pending", "pull_request")
        assert _body(db, job) == _body(db, d), "the job carries the delivery's own bytes"
        _post(client, _closed(inst, number=12, sha="m0001", merged=True, repository_id=501))     # a redelivery
        assert _jobs(db, inst, "diary_pr") == 1

        _post(client, _pr(inst, action="opened", number=13, sha="m0006"))
        _finding(db, inst, 13)                           # a finding waiting: the delivery itself becomes a `merge`
        merged, _ = _post(client, _closed(inst, number=13, sha="m0006", merged=True, repository_id=501))
        row = _delivery_row(db, merged)
        assert (row["state"], row["kind"]) == (webhook.STATE_PENDING, webhook.KIND_MERGE)
        assert _job(db, diary_pr_id(inst, 501, 13)) == ("diary_pr", "pending", "pull_request")


def test_a_merged_pull_request_nobody_reviewed_still_queues_its_diary_job(db):
    inst = 12_019
    with _owning(db, inst):
        _install(db, inst, "allowed")
        d, _ = _post(_client(db), _closed(inst, number=12, sha="m0007", merged=True, repository_id=501))
        assert _delivery_row(db, d)["state"] == "no_trigger"           # nothing reviewed: unchanged from today
        assert _job(db, diary_pr_id(inst, 501, 12)) == ("diary_pr", "pending", "pull_request")


def test_a_merged_pull_request_of_a_pending_installation_queues_its_job_too(db):
    inst = 12_013
    with _owning(db, inst):
        _install(db, inst, "pending")
        _post(_client(db), _closed(inst, number=2, sha="m0004", merged=True, repository_id=504))
        assert _job(db, diary_pr_id(inst, 504, 2)) == ("diary_pr", "pending", "pull_request")


def test_a_close_without_merge_and_a_blocked_installation_queue_no_diary_job(db):
    with _owning(db, 12_007, 12_008):
        _install(db, 12_007, "allowed")
        _install(db, 12_008, "blocked")
        client = _client(db)
        _post(client, _closed(12_007, number=3, sha="m0002", merged=False, repository_id=502))
        _post(client, _closed(12_008, number=4, sha="m0003", merged=True, repository_id=503))
        assert _jobs(db, 12_007, "diary_pr") == 0 and _jobs(db, 12_008, "diary_pr") == 0
        # THE POSITIVE CONTROL: the same two deliveries, merged and allowed, do leave a row to be counted.
        _post(client, _closed(12_007, number=6, sha="m0008", merged=True, repository_id=502))
        assert _jobs(db, 12_007, "diary_pr") == 1


def test_a_merged_pull_request_with_no_repository_id_queues_no_diary_job(db):
    inst = 12_014
    with _owning(db, inst):
        _install(db, inst, "allowed")
        client = _client(db)
        d, _ = _post(client, _closed(inst, number=5, sha="m0005", merged=True))
        assert _delivery_row(db, d)["state"] == "no_trigger"
        assert _jobs(db, inst, "diary_pr") == 0
        _post(client, _closed(inst, number=5, sha="m0005", merged=True, repository_id=505))    # the control
        assert _jobs(db, inst, "diary_pr") == 1


def test_repositories_added_to_an_allowed_installation_queue_their_start(db):
    with _owning(db, 12_009, 12_010):
        _install(db, 12_009, "allowed")
        _install(db, 12_010, "pending")
        d, _ = _post(_client(db), _added(12_009, ids=[601, 602]), event="installation_repositories")
        assert json.loads(_body(db, diary_start_id(12_009, d)))["repositories"] == [601, 602]
        assert json.loads(_body(db, diary_start_id(12_009, d)))["all"] is False  # a list names exactly those
        assert _job(db, diary_start_id(12_009, d))[:2] == ("diary_start", "pending")
        _post(_client(db), _added(12_010, ids=[603]), event="installation_repositories")
        assert _jobs(db, 12_010, "diary_start") == 0                   # pending starts no backfill


def test_a_created_installation_queues_one_start_for_every_repository_when_allowed(db):
    """`created` for an account that is already `allowed` (a returning one keeps its status) starts the whole
    account, once: a redelivery is the same job. A new, pending account starts nothing."""
    with _owning(db, 12_015, 12_016):
        _install(db, 12_015, "allowed")
        client = _client(db)
        _post(client, _installation(12_015, action="created"), event="installation")
        _post(client, _installation(12_015, action="created"), event="installation")
        assert json.loads(_body(db, diary_start_id(12_015))) == {"installation": {"id": 12015}, "repositories": None,
                                                                  "all": False}  # capped: the account's own start
        assert _jobs(db, 12_015, "diary_start") == 1
        # A NEW ROW inherits the status of an earlier installation of the same account id (a reinstall), and the
        # shared test database holds other tests' rows under `_installation`'s default account: an id of its own.
        _post(client, _installation(12_016, action="created", login="diary-new-12016", account_id=912_016),
              event="installation")
        assert _installation_status(db, 12_016) == "pending"
        assert _jobs(db, 12_016, "diary_start") == 0


def test_an_added_list_the_door_cannot_read_starts_every_repository_and_an_empty_one_nothing(db):
    with _owning(db, 12_017):
        _install(db, 12_017, "allowed")
        client = _client(db)
        unreadable = _added(12_017, ids=[1])
        unreadable["repositories_added"] = [{"full_name": "acme/r1"}]            # an entry with no integer id
        d, _ = _post(client, unreadable, event="installation_repositories")
        assert json.loads(_body(db, diary_start_id(12_017, d)))["repositories"] is None
        assert json.loads(_body(db, diary_start_id(12_017, d)))["all"] is True  # every one, not the first ten
        empty, _ = _post(client, _added(12_017, ids=[]), event="installation_repositories")
        assert _job(db, diary_start_id(12_017, empty)) is None
        # `bool` is an `int` in Python: `"id": true` must not be read as repository 1.
        boolean = _added(12_017, ids=[1])
        boolean["repositories_added"][0]["id"] = True
        d, _ = _post(client, boolean, event="installation_repositories")
        assert json.loads(_body(db, diary_start_id(12_017, d)))["repositories"] is None


def test_a_diary_job_does_not_wait_behind_a_review_of_its_own_pull_request(admin, worker):  # noqa: F811
    """The merged pull request's job keeps event `pull_request` and the delivery's bytes, so the claim would
    otherwise read a target out of it and take, or wait for, that pull request's lock. Another worker is
    mid-review of pull request 12; the history job must still be handed out."""
    review = json.dumps(_pr(7, action="synchronize", number=12, sha="a" * 40)).encode()
    merged = json.dumps(_closed(7, number=12, sha="a" * 40, merged=True, repository_id=501)).encode()
    admin.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, action, kind, body, signature_ok, state, "
        "installation_id, received_at) VALUES ('d-review', 'pull_request', 'synchronize', 'review', %s, "
        "true, 'pending', 7, now() - interval '5 minutes')", (review,))
    assert records.queue_diary_job(admin, diary_pr_id(7, 501, 12), event="pull_request", action="closed",
                                   kind="diary_pr", state="pending", body=merged, installation_id=7)
    holder, other = worker(), worker()

    assert claim_next_fairly(holder, worker="w1", slots=0).delivery_id == "d-review"
    got = claim_next_fairly(other, worker="w2", slots=0)

    assert got is not None and got.delivery_id == diary_pr_id(7, 501, 12), (
        "a history job waited behind the review of the pull request it records")
    queue.release(other, got.delivery_id, Outcome.done())


def test_a_diary_job_waits_only_when_it_is_told_to_and_is_written_once(db):
    """`wait_s` is the row's own "not yet" (`not_before`), `None` is claimable now, and the id is the job."""
    with _owning(db, 12_018):
        _install(db, 12_018, "allowed")
        write = lambda job, **kw: records.queue_diary_job(  # noqa: E731
            db, job, event="push", action=None, kind="diary_push", state="pending", body=b"{}",
            installation_id=12_018, **kw)
        assert write("diary-wait:12018:a", wait_s=300) is True
        assert write("diary-wait:12018:b") is True
        assert write("diary-wait:12018:a", wait_s=300) is False, "the same id is the same job"
        db.commit()
        ahead = lambda job: db.execute(  # noqa: E731
            "SELECT extract(epoch FROM not_before - clock_timestamp()) FROM webhook_deliveries "
            "WHERE delivery_id = %s", (job,)).fetchone()[0]
        assert 290 < ahead("diary-wait:12018:a") <= 300
        assert ahead("diary-wait:12018:b") is None
