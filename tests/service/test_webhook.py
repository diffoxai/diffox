"""The order is the design, and every one of these tests is about the order.

WHY THESE RUN AGAINST A REAL POSTGRES AND NOT A FAKE. Half of what this handler
promises is a promise Postgres keeps: `webhook_deliveries.delivery_id` is the replay
guard and `reviews_one_per_head_sha` is the whole of the idempotency, and neither is an
`if exists` check this code could be asked to prove by a stub. A fake connection would
assert what the author believes a unique constraint does, which is the belief under
test. So this module uses the `db` fixture, which skips and names `DATABASE_URL_TEST`
on a machine with no server — and the report for this task says which of the two
outcomes was actually observed.

THE HANDLER COMMITS, SO THESE TESTS DO NOT SHARE ROWS BY ROLLBACK. `db` rolls its
transaction back, but the point of the first step is that the delivery row survives the
handler's own later failure, which means a real `COMMIT` inside the request. Every test
therefore owns its installation id and its delivery ids outright — `_next` hands out
fresh ones — rather than relying on an isolation the code under test deliberately does
not have.

WHAT IS NOT TESTED HERE, said out loud: nothing in this module reaches GitHub, and the
package's `_no_network` fixture refuses the attempt. A comment that is a MENTION or a
VERDICT is left `pending` for the worker, so what this file pins about them is that they
are RECORDED and that they queue no review — not what the worker later does with one.

🔴 THAT SENTENCE READ "Every comment on a pull request is left `pending`" UNTIL
2026-08-25, AND IT DESCRIBED THE DEFECT RATHER THAN THE DESIGN. It was accurate about
the code and the code was wrong: brief step 6 says `issue_comment` triggers only on an
`@`-mention and is otherwise a verdict write, and an ordinary "lgtm" is neither — so
every comment in every allowlisted repository became a row a worker claims and releases
with nothing to do. Kept here as a correction rather than replaced silently, because the
docstring was the only place the cost was written down.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import itertools
import json
import time
from contextlib import contextmanager

import pytest

pytest.importorskip("fastapi", reason="the `service` extra is not installed")
psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
# The error classes below are in a submodule the top-level import does not bring in.
pytest.importorskip("psycopg.errors", reason="the `service` extra is not installed")

from fastapi.testclient import TestClient  # noqa: E402

from diffox.service import webhook  # noqa: E402
from diffox.service.app import create_app  # noqa: E402
from diffox.service import queue  # noqa: E402
from diffox.service.settings import Settings  # noqa: E402
from tests.service import leak_audit  # noqa: E402

#: Not a secret and deliberately says so. The HMAC under test is keyed on whatever the
#: two sides share, so a test key proves exactly what a real one would — and a real one
#: in a test file is the leak `CLAUDE.md` refuses, arriving through the door nobody
#: watches.
SECRET = "not-a-real-secret"

#: The id the loop guard compares against. §5.2 compares the ID and never the login.
OUR_BOT_ID = 909_090

#: The App handle a customer types to ask for a review by hand (§5.4). A test value and
#: not the product name, because what is under test is the matching rule and not the
#: string — and a handle hard-coded here would pass for the wrong reason the day a
#: deployment sets a different one.
OUR_MENTION = "@testbot"

_counter = itertools.count(1)


def _next(prefix: str) -> str:
    return f"{prefix}-{next(_counter)}"


def _sign(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _settings(**over) -> Settings:
    base = dict(
        # Never opened: every test injects its own connection, because the one this
        # would name is the developer's own database.
        database_url="postgresql://unused/unused",
        webhook_secret=SECRET,
        app_id="1",
    )
    base.update(over)
    return Settings(**base)


@contextmanager
def _factory(conn):
    """The handler's unit of work, over a connection the test already owns.

    Rolls back on an exception exactly as `db.connect` does — a test that provokes a
    statement timeout would otherwise leave the shared session in an aborted
    transaction and turn one deliberate failure into a cascade on whatever ran next.
    """
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise


def _client(
    conn,
    *,
    settings=None,
    our_bot_id=OUR_BOT_ID,
    our_mention=OUR_MENTION,
    raise_server_exceptions=True,
):
    app = create_app(
        settings if settings is not None else _settings(),
        our_bot_id=our_bot_id,
        our_mention=our_mention,
        connect=lambda: _factory(conn),
    )
    # `raise_server_exceptions=False` is what lets a test see the 500 a real deployment
    # would send. The default re-raises inside the test process, which reads as a crashed
    # test rather than as the response GitHub receives — and "what does the caller get"
    # is the whole question for one of the tests below.
    return TestClient(app, raise_server_exceptions=raise_server_exceptions)


def _post(client, payload, *, event="pull_request", delivery=None, signature=None):
    body = json.dumps(payload).encode("utf-8")
    delivery = delivery or _next("d")
    headers = {
        "X-GitHub-Delivery": delivery,
        "X-GitHub-Event": event,
        "X-Hub-Signature-256": _sign(body) if signature is None else signature,
        "Content-Type": "application/json",
    }
    return delivery, client.post("/webhook", content=body, headers=headers)


# --------------------------------------------------------------------------- payloads


def _pr(installation_id, *, action="opened", repo="acme/widgets", number=7,
        sha="0123456789abcdef", draft=False, sender_id=4242, head_repo=None,
        association=None):
    """`head.repo.full_name` is where the branch LIVES — the repository itself unless
    `head_repo` says otherwise (a fork). `author_association` is sent on every real
    `pull_request` payload; it is absent here by default so that the same-repository
    tests above and below prove no relationship is asked of an insider's own branch."""
    pull = {"number": number, "draft": draft,
            "head": {"sha": sha, "repo": {"full_name": head_repo or repo}}}
    if association is not None:
        pull["author_association"] = association
    return {
        "action": action,
        "installation": {"id": installation_id},
        "repository": {"full_name": repo},
        "pull_request": pull,
        "sender": {"id": sender_id, "login": "a-human"},
    }


def _installation(installation_id, *, action="created", login="a-customer",
                  account_id=99, event_repos=False):
    """An `installation` (or `installation_repositories`) payload.

    🔴 VERIFIED AGAINST A REAL DELIVERY, not imagined: the `installation` event this
    service received from GitHub on 2026-08-26 carried `action`, `installation.id` and
    `installation.account.{login,id}` at exactly these paths — read back out of
    `webhook_deliveries.body` on the deployment box rather than copied from the docs.
    """
    payload = {
        "action": action,
        "installation": {
            "id": installation_id,
            "account": {"login": login, "id": account_id, "type": "User"},
        },
        "sender": {"id": 4242, "login": login},
    }
    if event_repos:
        payload["repositories_added"] = [{"full_name": "acme/widgets"}]
    return payload


def _comment(installation_id, *, body_text="/fixed abcdef", user_type="User",
             sender_id=4242, repo="acme/widgets", number=7, association="OWNER"):
    """An issue comment as GitHub sends one.

    🔴 `author_association` IS PART OF THE PAYLOAD AND THE ROUTE READS IT. A mention now
    needs an author inside the repository's trust boundary — see `webhook._may_spend`,
    which is NOT a write-access check and says why — so a fixture without the field would
    make every mention test fail for a reason none of them is about. `OWNER` is what our
    own installation actually sends, and the tests that are ABOUT the gate live in
    `test_a_mention_needs_write_access.py` and pass their own value.
    """
    return {
        "action": "created",
        "installation": {"id": installation_id},
        "repository": {"full_name": repo},
        "issue": {"number": number, "pull_request": {"url": "https://example.invalid"}},
        "comment": {"id": 1, "body": body_text, "user": {"type": user_type},
                    "author_association": association},
        "sender": {"id": sender_id, "login": "someone"},
    }


def _thread_comment(installation_id, *, body_text, user_type="User", sender_id=4242,
                    repo="acme/widgets", number=7, sha="0123456789abcdef", association="OWNER"):
    """A reply in a finding's thread, as GitHub sends `pull_request_review_comment`:
    the pull request object rides along, head and base included."""
    return {
        "action": "created",
        "installation": {"id": installation_id},
        "repository": {"full_name": repo},
        "pull_request": {"number": number, "head": {"sha": sha}, "base": {"ref": "main"}},
        "comment": {"id": 501, "body": body_text, "user": {"type": user_type},
                    "author_association": association, "in_reply_to_id": 400},
        "sender": {"id": sender_id, "login": "someone"},
    }


# ----------------------------------------------------------------------------- helpers

#: Every table a test of this file can leave a committed row in, with the column that names a row of it.
#: `findings` is not here: it hangs off `reviews` and goes with it (`ON DELETE CASCADE`). The list is
#: not trusted to be the whole of it: the fixture below counts EVERY table after each test.
_COMMITTED_BY_THE_FILE = (
    ("webhook_deliveries", "delivery_id"),
    ("reviews", "review_id"),
    ("installations", "installation_id"),
    # THE KEY AN ALLOWED ACCOUNT STORES (`_install`), committed with the installation the handler's commit takes along.
    ("provider_keys", "installation_id"),
    # THE CONSOLE SIGN-INS AN INSTALL SENDS TO READ THEIR ACCOUNTS AGAIN (`_a_sign_in`), committed with the delivery.
    ("api_sessions", "family_id"),
)

#: Rows the fixture below deleted, by table, over this module's run: the floor under its audit.
_REMOVED: dict = {}
#: The node ids of the tests that were set up, over this module's run: what the floor reads to tell a run of the whole file
#: from a part of it. The session's kept items cannot: `-x` and `--maxfail` keep every item and stop running them (Task 19b).
_RAN: set = set()


def _keys_held(conn) -> dict:
    # The identifiers are from the tuple above and never from a caller: neither a table nor a column
    # name takes a parameter, so these strings ARE the statements.
    return {table: {row[0] for row in conn.execute(f"SELECT {key} FROM {table}")}
            for table, key in _COMMITTED_BY_THE_FILE}


@pytest.fixture(autouse=True)
def _note_that_the_test_ran(request):
    """The witness the floor below reads: this test was set up. A FIXTURE OF ITS OWN AND NOT A LINE IN THE AUDIT'S, because the
    floor exists to notice that the audit did not run (a renamed fixture, a dropped `autouse`): a record the audit keeps would
    be empty exactly then, the file would read as not having run whole, and the floor would stay silent about the one thing it
    is for (found by dropping the audit's `autouse` and running the whole file)."""
    _RAN.add(request.node.nodeid)
    yield


@pytest.fixture(autouse=True)
def _forget_what_the_test_committed(request, _scratch_database, _migrated_connection):
    """Every row a test of this file commits is removed when the test is over, by its key — and
    every table of the schema is counted again to say so.

    🔴 THE HANDLER COMMITS, SO THESE ROWS SURVIVE `db`'s ROLLBACK, AND A ROW THAT SURVIVES IS
    ANOTHER FILE'S ACCOUNT. Step 1 commits the delivery row before it checks anything, which is the
    behaviour most of this file pins, and the commit takes the whole session connection with it — the
    installation a test planted, the review the handler inserted. Every page that reads the whole
    fleet then listed accounts no test of its own had written: `test_the_customers_page` and one
    more file failed six tests when they ran after this file, and only a shuffled file order runs
    them so. An earlier cleanup removed the `received` rows that `_strand` wrote (`test_reconcile`
    read them as its own faults) and left every other table as it was.

    THE KEYS ARE READ, NOT REGISTERED. A list of ids a helper appends to is one more thing to forget
    on the next helper, and the next test that calls the handler directly; the rows a test wrote are
    the keys present afterwards that were not before it. Removal is by those keys and not a truncate,
    so a row some earlier file committed — a snapshot taken at setup holds it — is left alone.

    THE AUDIT IS NOT THE LIST. After the delete, `leak_audit.committed_rows` counts every table of
    `public` and the counts are compared with the ones taken at setup, so a test that starts committing
    into a table `_COMMITTED_BY_THE_FILE` does not name fails HERE, at its own teardown, naming the
    table and the count — and not six files away in a fleet page that cannot say whose rows it counted.
    A leak that stays in the database is in the next test's setup count, so one leak is one error.

    THE TEARDOWN RUNS AFTER `db`'S ROLLBACK, which is the order the fixtures are torn down in:
    autouse fixtures are set up first, so they are torn down last. It is on a connection of its own
    for that reason — the test's has already rolled back, and rolling back is precisely what did not
    reach these rows. `_migrated_connection` is asked for because the snapshot reads tables that only
    exist once the schema is built, and an autouse fixture is set up before the test's own `db`.

    ASKING FOR THE DATABASE COSTS THIS FILE NOTHING, which is measured rather than assumed: with
    `DATABASE_URL_TEST` unset every test here already skips — the whole file does, not some of it — so
    the fixture cannot turn a pass into a silent skip the way `conftest.py` warns an autouse fixture
    can. A file with database-free tests in it would need the address out of band instead.
    """
    with psycopg.connect(_scratch_database, autocommit=True) as conn:
        before = _keys_held(conn)
        counted = leak_audit.committed_rows(conn)
        yield
        held = _keys_held(conn)
        for table, key in _COMMITTED_BY_THE_FILE:
            written = held[table] - before[table]
            if written:
                removed = conn.execute(f"DELETE FROM {table} WHERE {key} = ANY(%s)", (list(written),)).rowcount
                _REMOVED[table] = _REMOVED.get(table, 0) + removed
        left = leak_audit.leftovers(counted, leak_audit.committed_rows(conn))
        assert left == {}, (
            f"{request.node.name} left committed rows behind, by table: {left}. They are in the scratch "
            "database for every test that runs after it, and the operator pages that read the whole fleet "
            "will list them as accounts")


def _tests_under(node) -> list:
    """Every test function a collector holds, whatever it is nested in (a class is a node of its own)."""
    if isinstance(node, pytest.Function):
        return [node]
    return [test for child in node.collect() for test in _tests_under(child)]


@pytest.fixture(autouse=True, scope="module")
def _the_fixture_above_removed_committed_rows(request, _scratch_database):
    """The floor under the audit: it saw rows to remove, in each table this file commits into.

    An audit that finds nothing is what a fixture that never ran finds, too — a renamed fixture, a
    dropped `autouse`, a handler that stopped committing. So over a whole run of the file every table in
    `_COMMITTED_BY_THE_FILE` must have had rows deleted. NOT over a part of one: `-k` or a single
    node id runs tests that write one table, and a floor that failed on that would be an error reported
    against a test that did nothing wrong. Whether the file ran whole is read off the module's own
    collection (`_tests_under`) against the tests that were SET UP (`_RAN`, kept by the witness
    above) — not against the items the session kept, which `-x` and `--maxfail` leave whole while stopping the run:
    over a half run the floor asserted anyway, with a message about a fixture that was fine, and under
    a broken fixture it crashed pytest at `pytest_sessionfinish` with no summary (Task 19b).

    ASKS FOR `_scratch_database` so that it skips with the rest of the file when there is no database,
    for the same reason the fixture above does."""
    _REMOVED.clear()
    _RAN.clear()
    yield
    if not {test.nodeid for test in _tests_under(request.node)} <= _RAN:
        return
    unseen = [table for table, _ in _COMMITTED_BY_THE_FILE if not _REMOVED.get(table)]
    assert not unseen, (
        f"the audit above removed nothing from {unseen} over a whole run of this file (removed {_REMOVED}): "
        "it did not run, or no test committed there any more, and its silence proves nothing")


def _install(conn, installation_id, status):
    """A row for the handler to find. NOT COMMITTED: the handler's first step commits the connection and
    takes this row with it, so a commit here only made the row outlive a test in which no handler ran.

    AN ALLOWED ACCOUNT STORES ITS OWN ANTHROPIC KEY (`_hold_a_key`), as every account that is reviewed must (step 6 of the
    own-key program): without it the front door holds its pull requests for the key, which is
    `test_a_keyless_pull_request_waits_for_its_key.py`'s subject and not this file's."""
    conn.execute(
        "INSERT INTO installations (installation_id, account_login, status) "
        "VALUES (%s, %s, %s)",
        (installation_id, f"acct-{installation_id}", status),
    )
    if status == "allowed":
        _hold_a_key(conn, installation_id)


def _hold_a_key(conn, installation_id):
    """The account's own key, as the key card leaves its row: a seal's shape and its tail. The door reads whether the row
    exists (`records.held_back`) and opens nothing."""
    conn.execute("INSERT INTO provider_keys (installation_id, provider, sealed, tail) VALUES (%s, 'anthropic', "
                 "'v1.sealed.webhook-test', 'Q7xa') ON CONFLICT (installation_id, provider) DO NOTHING",
                 (installation_id,))


def _installation_row(conn, installation_id):
    row = conn.execute(
        "SELECT account_login, account_id, status, uninstalled_at "
        "FROM installations WHERE installation_id = %s",
        (installation_id,),
    ).fetchone()
    if row is None:
        return None
    return dict(zip(("account_login", "account_id", "status", "uninstalled_at"), row))


def _delivery_row(conn, delivery_id):
    row = conn.execute(
        "SELECT body, signature_ok, state, event, action, processed_at, kind "
        "FROM webhook_deliveries WHERE delivery_id = %s",
        (delivery_id,),
    ).fetchone()
    if row is None:
        return None
    keys = ("body", "signature_ok", "state", "event", "action", "processed_at", "kind")
    return dict(zip(keys, row))


def _reviews(conn, installation_id):
    return conn.execute(
        "SELECT count(*) FROM reviews WHERE installation_id = %s", (installation_id,)
    ).fetchone()[0]


@pytest.mark.parametrize("n, association",
                          list(enumerate(["CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "NONE", None])))
def test_a_fork_pull_request_from_OUTSIDE_the_trust_boundary_queues_nothing(db, n, association):
    """Anyone can open a fork pull request against a public repository the App is
    installed on, and every `opened`/`synchronize` used to queue a paid review charged to
    the installation — `pr_review_cap` × `daily_review_cap` of the customer's money a day
    for a stranger (dev @ adf67234). The same `_MAY_SPEND` that gates a mention gates a
    fork's pull request; an absent field is a refusal, as it is for comments.

    `n` GIVES EACH PARAMETRIZE CASE ITS OWN INSTALLATION. `installations` is not in
    `conftest._COMMITTED_TABLES`: nothing truncates it between tests, `_install` commits,
    and `db`'s rollback cannot undo a commit that already landed — so a literal `inst`
    shared across parametrize cases collides on `installations_pkey` on the second case,
    for a reason that has nothing to do with the gate this test names."""
    inst = 12_101 + n
    _install(db, inst, "allowed")
    delivery, response = _post(_client(db), _pr(inst, head_repo="stranger/widgets",
                                                 association=association))
    assert (response.status_code, response.json()["state"]) == (202, "outsider")
    assert _delivery_row(db, delivery)["state"] == "outsider"
    assert _reviews(db, inst) == 0, "a stranger's fork queued a paid review"


@pytest.mark.parametrize("n, association", list(enumerate(sorted(webhook._MAY_SPEND))))
def test_a_fork_pull_request_from_INSIDE_the_boundary_is_queued(db, n, association):
    """The positive control: a member working from their own fork is a member.

    `n` is the same per-case installation as the test above and for the same reason."""
    inst = 12_201 + n
    _install(db, inst, "allowed")
    delivery, response = _post(_client(db), _pr(inst, head_repo="member/widgets",
                                                 association=association))
    assert (response.status_code, response.json()["state"]) == (202, "pending")
    assert _reviews(db, inst) == 1


def test_a_same_repository_pull_request_asks_for_no_relationship(db):
    """`_pr` carries no `author_association` and every other test in this file rides on
    that: a branch inside the repository was pushed by somebody who can push there."""
    inst = 12_301
    _install(db, inst, "allowed")
    delivery, response = _post(_client(db), _pr(inst))
    assert response.json()["state"] == "pending"


def test_a_fork_whose_repository_is_GONE_is_an_outsider_unless_the_author_may_spend(db):
    """GitHub sends `head.repo: null` when the fork was deleted. Unprovable is outside."""
    inst = 12_401
    _install(db, inst, "allowed")
    payload = _pr(inst, association="CONTRIBUTOR")
    payload["pull_request"]["head"]["repo"] = None
    _, response = _post(_client(db), payload)
    assert response.json()["state"] == "outsider"
    payload = _pr(inst, sha="fedcba9876543210", association="MEMBER")
    payload["pull_request"]["head"]["repo"] = None
    _, response = _post(_client(db), payload)
    assert response.json()["state"] == "pending"


def test_a_pull_request_with_no_repository_full_name_is_no_trigger_not_outsider(db):
    """`route_of` used to read `repo` and compare it to `head_repo` before confirming it
    was a string, so a payload missing `repository.full_name` (`repo=None`) compared
    unequal to a present `head.repo.full_name` and settled `outsider` — for a delivery
    that never named a repository at all, which is `no_trigger`'s own case. `association`
    is left unset, same as `_pr`'s own default and NOT one of `_MAY_SPEND`, so the old
    ordering would have refused this as a stranger's fork rather than as malformed."""
    inst = 12_501
    _install(db, inst, "allowed")
    payload = _pr(inst, head_repo="member/widgets")
    del payload["repository"]["full_name"]
    _, response = _post(_client(db), payload)
    assert response.json()["state"] == "no_trigger"


# ------------------------------------------------------------------------------- tests


def test_a_forged_delivery_is_refused_BEFORE_anything_is_written(db, capsys):
    """A request that fails the HMAC was never GitHub's. §5.1 once said "ham gövde, başka
    hiçbir şey yapılmadan önce Postgres'e yazılır" and that made `/webhook` an
    unauthenticated write of `MAX_BODY_BYTES` per invented delivery id, kept three days by
    `sweep_forged`, on the disk that holds the ledger (dev @ adf67234). GitHub retries
    nothing about a forged delivery because it never sent one, `redecide` re-runs only
    `signature_ok = true` rows, so the row bought nothing. The HMAC runs over bytes
    already in memory; it costs microseconds and opens nothing."""
    inst = 11_001
    _install(db, inst, "allowed")
    client = _client(db)
    body = json.dumps(_pr(inst)).encode("utf-8")
    delivery = _next("d")
    response = client.post("/webhook", content=body, headers={
        "X-GitHub-Delivery": delivery, "X-GitHub-Event": "pull_request",
        "X-Hub-Signature-256": "sha256=" + "0" * 64})
    assert response.status_code == 401
    assert response.json() == {"delivery": delivery, "state": "forged", "recorded": False}
    # WITH NO ROW, THE JOURNAL LINE IS THE ONLY RECORD LEFT — this is what a
    # `webhook_secret` rotated without updating `.env` would leave on the box for an
    # operator to find, and it carries the delivery id but never the body it refused.
    err = capsys.readouterr().err
    assert delivery in err
    assert body.decode("utf-8") not in err
    assert _delivery_row(db, delivery) is None, "a forged body reached the disk"


def test_a_SIGNED_delivery_is_still_recorded_byte_for_byte(db):
    """The positive control the test above needs: what moved is the forged request's
    ending, not the signed request's. `bytea` holds exactly what was signed."""
    inst = 12_001
    _install(db, inst, "allowed")
    client = _client(db)
    delivery, response = _post(client, _pr(inst))
    assert response.status_code == 202
    row = _delivery_row(db, delivery)
    assert row is not None and bytes(row["body"]) == json.dumps(_pr(inst)).encode("utf-8")


def test_a_bad_signature_is_401_and_leaves_no_row(db):
    """§5.3(c): a missing or wrong signature is a REFUSAL, never a skip.

    401 is the one non-2XX this handler emits, and now the row never exists at all: the
    route refuses a forged signature before the first statement, so there is no
    `signature_ok` column left to say "we looked and it was forged" — the refusal itself
    is the record.
    """
    inst = 11_002
    _install(db, inst, "allowed")
    client = _client(db)
    delivery, response = _post(client, _pr(inst), signature="sha256=" + "f" * 64)

    assert response.status_code == 401
    assert _delivery_row(db, delivery) is None


def test_a_missing_signature_header_is_refused_and_not_skipped(db):
    """§5.3(c) again, in the shape that reads as an accident rather than an attack.

    A proxy that strips the header and an attacker who omits it are the same request,
    and an absent header read as valid is `CLAUDE.md`'s "absent key read as a value"
    arriving where it costs most.
    """
    inst = 11_003
    _install(db, inst, "allowed")
    client = _client(db)
    body = json.dumps(_pr(inst)).encode("utf-8")
    delivery = _next("d")
    response = client.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Delivery": delivery, "X-GitHub-Event": "pull_request"},
    )

    assert response.status_code == 401
    assert _delivery_row(db, delivery) is None


def test_our_own_bot_comment_does_not_queue_anything(db):
    """§5.2: `issue_comment` `created` is both a trigger and the thing we write.

    Without the guard a review posts a comment, the comment arrives as a webhook, and
    the service reviews again — at our cost, with no bound, and on a surface where
    comments are never edited and never deleted, so every loop leaves a second one.
    """
    inst = 11_004
    _install(db, inst, "allowed")
    client = _client(db)
    delivery, response = _post(
        client,
        _comment(inst, user_type="Bot", sender_id=OUR_BOT_ID, body_text="please take a look"),
        event="issue_comment",
    )

    assert response.status_code == 202
    row = _delivery_row(db, delivery)
    assert row["state"] == webhook.STATE_BOT_LOOP
    # The state is terminal, which is what keeps the worker from picking it up. The
    # delivery row IS the queue; a `pending` here would be the loop with one more step.
    assert row["processed_at"] is not None
    assert _reviews(db, inst) == 0


def test_another_bots_comment_is_not_ours_and_is_not_dropped(db):
    """§5.2 needs BOTH halves, and this is the half a one-line guard would lose.

    `comment.user.type == "Bot"` alone drops every other bot's comment on a customer's
    pull request, including the `@`-mention §5.4 says is the one `issue_comment` that
    MAY queue work.

    THE BODY IS A MENTION, and that is what makes this test say what its docstring says.
    An earlier version used ordinary prose and asserted `pending`, which passed only
    because every comment was claimable then; with the routing telling the three cases
    apart, ordinary prose from another bot would settle `no_trigger` for a reason that
    has nothing to do with §5.2. The mention is the case the docstring names.
    """
    inst = 11_005
    _install(db, inst, "allowed")
    client = _client(db)
    delivery, response = _post(
        client,
        _comment(
            inst,
            user_type="Bot",
            sender_id=OUR_BOT_ID + 1,
            body_text=f"{OUR_MENTION} please take a look",
        ),
        event="issue_comment",
    )

    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_PENDING


def test_a_pending_installation_is_recorded_and_queues_NOTHING(db):
    """§4.4: "`pending` bir installation'ın webhook'u 202 alır, kaydedilir, hiçbir şey
    koşmaz ve hiçbir yorum yazılmaz" — so an unexpected install spends nothing.

    `pending` is the DEFAULT, which is what makes the allowlist an allowlist: an install
    is not an authorisation.
    """
    inst = 11_006
    _install(db, inst, "pending")
    client = _client(db)
    delivery, response = _post(client, _pr(inst))

    assert response.status_code == 202
    row = _delivery_row(db, delivery)
    assert row["state"] == webhook.STATE_NOT_ALLOWED
    assert bytes(row["body"])  # recorded, in full
    assert _reviews(db, inst) == 0


def test_an_installation_we_never_recorded_is_not_allowed(db):
    """Absent is at most as permissive as `pending`, and never more.

    A webhook can arrive for an installation this service never wrote a row for. The
    allowlist has to read that as "no", because the other reading turns a missing row
    into the one state that spends money.
    """
    client = _client(db)
    delivery, response = _post(client, _pr(11_007))

    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_NOT_ALLOWED


def test_a_draft_pull_request_does_not_trigger_and_ready_for_review_does(db):
    """§4.2: "`opened` draft'ta da tetiklenir … `ready_for_review` geldiğinde koşulur."

    Otherwise a draft is reviewed once, early, and never at the moment it was actually
    asked for.
    """
    inst = 11_008
    _install(db, inst, "allowed")
    client = _client(db)

    draft_delivery, draft_response = _post(
        client, _pr(inst, action="opened", draft=True, sha="aaaa1111")
    )
    assert draft_response.status_code == 202
    assert _delivery_row(db, draft_delivery)["state"] == webhook.STATE_NO_TRIGGER
    assert _reviews(db, inst) == 0

    ready_delivery, ready_response = _post(
        client, _pr(inst, action="ready_for_review", draft=False, sha="aaaa1111")
    )
    assert ready_response.status_code == 202
    assert _delivery_row(db, ready_delivery)["state"] == webhook.STATE_PENDING
    assert _reviews(db, inst) == 1


def test_synchronize_IS_a_review_now_and_the_spec_was_overridden(db):
    """§4.2 said `synchronize` is "yalnız 'yeni commit geldi' kaydı" and never a review.
    It is a review now, and the override is deliberate.

    🔴 TWO PARTS OF ONE PRODUCT HELD OPPOSITE POSITIONS ON ONE QUESTION. The spec refused
    the event; `review-pr.yml` reviewed every push and argued why in its own comment — "a
    PR's later commits are the ones least likely to have been read carefully". Turning the
    Actions path off on 2026-08-27 resolved the disagreement BY ACCIDENT, in the direction
    nobody had argued for: a push to an open pull request stopped being reviewed at all.

    Settled by measuring the market rather than by picking a side. One review product
    re-reviews on every push by default; measured on one pull request, it left comments
    on 5 of 40 commits and then paused, which is its documented pause after a set number
    of reviewed commits. Another bills per review past a cap.
    Nobody reviews only the opening commit.

    The bill is bounded by the two mechanisms that come with the event — an INCREMENTAL
    base and `AUTO_PAUSE_AFTER_REVIEWED_COMMITS` — not by refusing it.
    """
    inst = 11_009
    _install(db, inst, "allowed")
    client = _client(db)
    delivery, response = _post(client, _pr(inst, action="synchronize", sha="bbbb2222"))

    assert response.status_code == 202
    row = _delivery_row(db, delivery)
    assert row["state"] == webhook.STATE_PENDING, "a push is work now"
    assert row["kind"] == webhook.KIND_REVIEW
    assert row["action"] == "synchronize"
    assert bytes(row["body"])
    # AND THE ROW IS FILED. The front door writes the `reviews` row for a
    # `pull_request` because it knows the head SHA; that row is what the worker
    # later completes, and what `records.reviewed_heads` counts for the pause.
    assert _reviews(db, inst) == 1


def _retarget(installation_id, *, sha, left="main", base="release"):
    """The shape GitHub sends for a retarget: `action: edited`, the new base on
    `pull_request.base`, and the old one under `changes.base`."""
    retarget = _pr(installation_id, action="edited", sha=sha)
    retarget["pull_request"]["base"] = {"ref": base}
    retarget["changes"] = {"base": {"ref": {"from": left}, "sha": {"from": "0" * 40}}}
    return retarget


def test_a_retarget_alone_queues_no_review(db):
    """🔴 `edited` WITH `changes.base` IS NOT A REVIEW TRIGGER, and
    `webhook.TRIGGERING_PR_ACTIONS` says why: its head already has a review row, a second
    review of one commit needs the base in the review's identity, and a base flipped back
    and forth would buy one review per flip. The push after a retarget is what is reviewed
    — whole, from the new base
    (`tests/service/test_a_retargeted_pull_request_is_reviewed_from_its_new_base.py`).

    WHAT IT QUEUES SINCE 2026-10-25 IS WORK THAT REVIEWS NOTHING (`KIND_BASE_CHANGED`): the
    worker says on the head's status that its review was made against the previous base. So
    the row is `pending` under that kind, and still files no `reviews` row — nothing the
    daily cap counts, nothing a worker could charge as a review."""
    inst = 11_925
    _install(db, inst, "allowed")
    client = _client(db)
    retarget = _retarget(inst, sha="dddd4444")

    delivery, response = _post(client, retarget)

    assert response.status_code == 202
    row = _delivery_row(db, delivery)
    assert (row["state"], row["kind"]) == (webhook.STATE_PENDING, webhook.KIND_BASE_CHANGED), row
    assert _reviews(db, inst) == 0
    # POSITIVE CONTROL: the same pull request pushed to is a review, so the missing review is
    # the action's and not the payload's.
    pushed, _ = _post(client, dict(retarget, action="synchronize"))
    row = _delivery_row(db, pushed)
    assert (row["state"], row["kind"]) == (webhook.STATE_PENDING, webhook.KIND_REVIEW), row
    assert _reviews(db, inst) == 1


def test_an_edit_that_leaves_the_base_alone_queues_nothing(db):
    """A title or a body edited is `edited` too, and only `changes.base` makes one a
    retarget: the rest is recorded and claimable by nobody, as before the job existed. The
    retarget beside it is the positive control — the same action, one key apart."""
    inst = 11_926
    _install(db, inst, "allowed")
    client = _client(db)
    retitled = _pr(inst, action="edited", sha="dddd5555")
    retitled["changes"] = {"title": {"from": "an older title"}}

    delivery, _ = _post(client, retitled)

    row = _delivery_row(db, delivery)
    assert (row["state"], row["kind"]) == (webhook.STATE_NO_TRIGGER, None), row
    retargeted, _ = _post(client, _retarget(inst, sha="dddd5555"))
    assert _delivery_row(db, retargeted)["kind"] == webhook.KIND_BASE_CHANGED
    assert _reviews(db, inst) == 0


def test_a_retarget_that_names_no_head_queues_nothing():
    """The worker reads the pull request out of the stored body (`identity.target_of`), so a
    retarget whose body names none is a job nobody could do: queued, it would fail five
    times and settle `failed`. The same body with its head is the positive control."""
    whole = _retarget(11_928, sha="ffff0000")
    headless = json.loads(json.dumps(whole))
    del headless["pull_request"]["head"]["sha"]

    assert webhook.route_of(whole, "pull_request", our_mention=None).kind == webhook.KIND_BASE_CHANGED
    route = webhook.route_of(headless, "pull_request", our_mention=None)
    # AND RECORDED AS WHAT IT IS — nothing to do — and not as a stranger's fork, which is the
    # other state a route that queues nothing can carry, and what the console would then say.
    assert (route.queue, route.state) == (False, webhook.STATE_NO_TRIGGER), route


def test_a_retarget_on_a_capped_day_is_queued_and_announces_no_cap(db):
    """The daily cap bounds review work, and a retarget is none (`webhook._NOT_REVIEW_WORK`):
    refused, it would queue a `capped_notice` — "not reviewed, the day's cap is spent" on a
    head whose review is on the pull request — and the stale review it exists to mark would
    stand. The push beside it is the positive control: the cap is spent and does refuse."""
    inst = 11_927
    _install(db, inst, "allowed")
    client = _client(db, settings=_settings(daily_review_cap=1))
    _post(client, _pr(inst, action="opened", sha="eeee1111"))
    assert _reviews(db, inst) == 1, "the day's one review is spent"

    retargeted, _ = _post(client, _retarget(inst, sha="eeee1111"))

    row = _delivery_row(db, retargeted)
    assert (row["state"], row["kind"]) == (webhook.STATE_PENDING, webhook.KIND_BASE_CHANGED), row
    assert _capped_jobs(db, inst) == [], "nothing was refused, so nothing is announced"
    pushed, _ = _post(client, _pr(inst, action="synchronize", sha="eeee2222"))
    assert _delivery_row(db, pushed)["state"] == webhook.STATE_CAPPED
    assert _reviews(db, inst) == 1


def test_the_same_delivery_id_twice_inserts_one_row(db):
    """§5.4: uniqueness on `X-GitHub-Delivery`, and the PRIMARY KEY is the whole of it.

    No `if exists` check is involved, because a check and an insert are two statements
    with a race between them — and a re-delivery is exactly the moment two of them
    arrive at once.
    """
    inst = 11_010
    _install(db, inst, "allowed")
    client = _client(db)
    payload = _pr(inst, sha="cccc3333")
    delivery, first = _post(client, payload)
    _, second = _post(client, payload, delivery=delivery)

    assert first.status_code == 202
    assert second.status_code == 202
    count = db.execute(
        "SELECT count(*) FROM webhook_deliveries WHERE delivery_id = %s", (delivery,)
    ).fetchone()[0]
    assert count == 1
    # And the second answer says which door it left by, so a replay is legible in the
    # response as well as in the table.
    assert second.json()["state"] == webhook.STATE_REPLAY


def test_close_and_reopen_at_the_same_sha_queues_one_review(db):
    """§5.4(1): "`reopened`'a abone olduğumuz için bir fork PR sahibi kendi PR'ını
    kapatıp açarak … inceleme döngüsü kurabilir. Aynı SHA'da reopen = aynı review."

    The attacker needs no credentials at all, and the defence is one constraint rather
    than a check: `UNIQUE (installation_id, repo, pr, head_sha)`.
    """
    inst = 11_011
    _install(db, inst, "allowed")
    client = _client(db)
    _, opened = _post(client, _pr(inst, action="opened", sha="dddd4444"))
    reopen_delivery, reopened = _post(
        client, _pr(inst, action="reopened", sha="dddd4444")
    )

    assert opened.status_code == 202
    assert reopened.status_code == 202
    assert _reviews(db, inst) == 1
    assert _delivery_row(db, reopen_delivery)["state"] == webhook.STATE_DUPLICATE


def test_a_new_head_sha_is_a_new_review_and_not_a_duplicate(db):
    """The `head_sha` column is the one that is easy to drop from the key.

    Without it the constraint says "one review per pull request" and a genuinely new
    revision is refused as a duplicate — the opposite failure, and a silent one: the
    customer sees no review and no error.
    """
    inst = 11_012
    _install(db, inst, "allowed")
    client = _client(db)
    _post(client, _pr(inst, action="opened", sha="eeee5555"))
    _post(client, _pr(inst, action="reopened", sha="ffff6666"))

    assert _reviews(db, inst) == 2


def test_the_daily_cap_stops_the_queue_and_not_the_record(db):
    """§5.4, second layer: "installation başına günlük review sayacı, yine
    `/webhook`'ta, görev yaratılmadan önce."

    The cap is a spending ceiling and not a filter on the record: the delivery is still
    written in full, because a capped day is exactly when somebody needs to read what
    arrived.
    """
    inst = 11_013
    _install(db, inst, "allowed")
    client = _client(db, settings=_settings(daily_review_cap=1))
    _post(client, _pr(inst, action="opened", sha="1111aaaa"))
    assert _reviews(db, inst) == 1

    delivery, response = _post(client, _pr(inst, action="opened", sha="2222bbbb"))

    assert response.status_code == 202
    row = _delivery_row(db, delivery)
    assert row["state"] == webhook.STATE_CAPPED
    assert bytes(row["body"])
    assert _reviews(db, inst) == 1


def test_a_comment_carrying_the_RETIRED_grammar_is_an_ordinary_comment(db):
    """🔄 IT USED TO BE WORK. §5.4 read "Bir `/fixed` cevabı bir veritabanı yazımıdır,
    inceleme değil", and the row stayed `pending` because the verdict write WAS the work
    the queue carried.

    The grammar left the product on 2026-09-05 and nothing reads the marker any more, so
    a comment carrying one is what any other comment is: recorded, because the body is in
    the table, and claimable by nobody. Kept as a test rather than deleted because the
    two failure directions are not symmetric — a marker that quietly starts queueing
    again would stand up work for a grammar with no reader at the other end, and the row
    would sit `pending` forever.
    """
    inst = 11_014
    _install(db, inst, "allowed")
    client = _client(db)
    delivery, response = _post(client, _comment(inst), event="issue_comment")

    assert response.status_code == 202
    row = _delivery_row(db, delivery)
    assert row["state"] == webhook.STATE_NO_TRIGGER, dict(row)
    assert row["kind"] is None, "a retired grammar named a kind"
    assert _reviews(db, inst) == 0


def test_an_ordinary_comment_is_recorded_and_is_NOT_claimable_work(db):
    """Brief step 6: "`issue_comment` triggers only on `@`-mention and otherwise is a
    verdict write." An "lgtm" is neither.

    THIS IS A CORRECTION AND THE COST IT REMOVES IS THE POINT. The first implementation
    left EVERY comment on a pull request `pending`, so every "lgtm" in every allowlisted
    repository became a row Task 5's worker claims and releases with nothing to do and
    Task 6's reconciliation scan walks. Recorded — the body is in the table, which is
    what a later reconciliation reads — and claimed by nobody, which is exactly the
    treatment `synchronize` gets.
    """
    inst = 11_022
    _install(db, inst, "allowed")
    client = _client(db)
    delivery, response = _post(
        client, _comment(inst, body_text="lgtm, nice work"), event="issue_comment"
    )

    assert response.status_code == 202
    row = _delivery_row(db, delivery)
    assert row["state"] == webhook.STATE_NO_TRIGGER
    assert bytes(row["body"])  # recorded, in full
    assert _reviews(db, inst) == 0


def test_an_at_mention_is_the_one_comment_that_asks_for_a_review(db):
    """§5.4: "`issue_comment` olayları `/run` görevi yaratmaz — `@vipuna` talebi hariç."

    The trigger has to EXIST for that exception to mean anything: without it the one
    `issue_comment` the spec says may queue a review is indistinguishable from every
    other comment, and "triggers only on `@`-mention" is a sentence with no code under
    it.
    """
    inst = 11_023
    _install(db, inst, "allowed")
    client = _client(db)
    delivery, response = _post(
        client,
        _comment(inst, body_text=f"hey {OUR_MENTION} can you look at this again"),
        event="issue_comment",
    )

    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_PENDING
    # NO review row: an `issue_comment` payload carries no head SHA and this handler may
    # not ask GitHub for one. The worker that resolves it owns the UNIQUE.
    assert _reviews(db, inst) == 0


def test_an_unconfigured_mention_handle_recognises_NOTHING(db):
    """Fails CLOSED, like `our_bot_id` beside it and for a sharper reason.

    `our_mention` is `None` on every deployment there is today, because the App is not
    registered. Absent read as "matches" would turn every comment on every allowlisted
    repository into a review at our expense — the "absent key read as a value" class
    arriving where it spends money. Giving up a feature nothing can reach yet costs
    nothing at all.
    """
    inst = 11_024
    _install(db, inst, "allowed")
    client = _client(db, our_mention=None)
    delivery, response = _post(
        client,
        _comment(inst, body_text=f"{OUR_MENTION} please review"),
        event="issue_comment",
    )

    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_NO_TRIGGER


def test_a_reply_that_QUOTES_our_summary_is_not_a_review_request(db):
    """GitHub's "Quote reply" copies the summary — and its footer's `@diffoxai review` — above whatever the reader
    types, and an e-mail reply to the summary's notification quotes it the same way. Read whole, that was a paid
    review nobody asked for. Only the commenter's own words are read for a mention
    (`tests/service/test_a_quoted_mention_asks_for_nothing.py` holds the reading; this is the front door)."""
    inst = 11_090
    _install(db, inst, "allowed")
    client = _client(db)
    quoted = f"> tekrar: `{OUR_MENTION} review` · ayarlar\n\nThanks, fixed in the last commit."
    delivery, response = _post(client, _comment(inst, body_text=quoted), event="issue_comment")
    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_NO_TRIGGER

    typed, _ = _post(client, _comment(inst, body_text=quoted + f"\n\n{OUR_MENTION} one more look, please"),
                     event="issue_comment")
    assert _delivery_row(db, typed)["state"] == webhook.STATE_PENDING, \
        "POSITIVE CONTROL: the same reply with the mention typed under the quote asks"


def test_a_mention_is_a_whole_token_and_not_a_prefix(db):
    """`@testbot` must not fire on `@testbot-staging` or on `mail@testbot.test`.

    A GitHub login is alphanumerics and hyphens, so a substring test hands a second
    App's mentions — or an email address in a code snippet — to this installation's
    budget. The handle is matched with boundaries on both sides and case-insensitively,
    because GitHub logins are.
    """
    inst = 11_025
    _install(db, inst, "allowed")
    client = _client(db)

    for text in (f"{OUR_MENTION}-staging please review", f"write to mail{OUR_MENTION}.dev"):
        delivery, response = _post(
            client, _comment(inst, body_text=text), event="issue_comment"
        )
        assert response.status_code == 202
        assert _delivery_row(db, delivery)["state"] == webhook.STATE_NO_TRIGGER, text

    delivery, _ = _post(
        client,
        _comment(inst, body_text=OUR_MENTION.upper() + " please review"),
        event="issue_comment",
    )
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_PENDING


def test_a_capped_pull_request_gets_ONE_notice_job_a_day_and_the_refusal_stays(db):
    """🔴 THE REFUSAL WAS SILENT. The status and the notice that name the cap live on the
    worker's path, and a front-door `capped` never reaches a worker — measured on this
    repository's own day: 100 rows, 77 runs, 22 refusals in three hours, a thread that
    went quiet. The door queues one label-only job per pull request per day; the
    delivery itself still reads `capped`, so nothing that counts refusals moves."""
    inst = 11_888
    _install(db, inst, "allowed")
    client = _client(db, settings=_settings(daily_review_cap=1))
    _post(client, _pr(inst, action="opened", sha="1111aaaa"))
    first, _ = _post(client, _pr(inst, action="synchronize", sha="2222bbbb"))
    second, _ = _post(client, _pr(inst, action="synchronize", sha="3333cccc"))

    assert _delivery_row(db, first)["state"] == webhook.STATE_CAPPED
    assert _delivery_row(db, second)["state"] == webhook.STATE_CAPPED
    jobs = db.execute(
        "SELECT delivery_id, kind, state, event FROM webhook_deliveries "
        "WHERE delivery_id LIKE %s ORDER BY delivery_id", (f"capped:{inst}:%",)).fetchall()
    assert len(jobs) == 1, jobs
    assert jobs[0][0].startswith(f"capped:{inst}:acme/widgets:7:")
    assert jobs[0][1] == webhook.KIND_CAPPED_NOTICE and jobs[0][2] == webhook.STATE_PENDING
    assert jobs[0][3] == "pull_request"
    # THE JOB IS NOT WORK ACCEPTED: it adds no `reviews` row and cannot itself be capped.
    assert _reviews(db, inst) == 1


def _capped_jobs(conn, installation_id):
    return conn.execute(
        "SELECT delivery_id, event FROM webhook_deliveries WHERE delivery_id LIKE %s "
        "ORDER BY delivery_id", (f"capped:{installation_id}:%",)).fetchall()


def test_only_a_delivery_that_would_have_been_REVIEWED_is_told_about_the_cap(db):
    """🔴 THE NOTICE WENT TO PULL REQUESTS THAT ASKED FOR NOTHING. Step 5 ran before
    `route_of`, so on a capped day a label, a review request, an edit, a draft push or a
    stranger's "LGTM" queued a `capped_notice` — which puts a status under the ONE
    `STATUS_CONTEXT` on that head (replacing a real "reviewed" one) and a refusal comment
    about a review nobody asked for. The refusal itself is unchanged: the delivery still
    settles `capped` and every counter still counts it.

    THE `synchronize` HALF IS THE POSITIVE CONTROL. Without it this test would pass over a
    door that queued no notice at all, which is the feature removed rather than fixed.
    """
    inst = 11_889
    _install(db, inst, "allowed")
    client = _client(db, settings=_settings(daily_review_cap=1))
    _post(client, _pr(inst, action="opened", sha="1111aaaa"))
    assert _reviews(db, inst) == 1, "the day's one review is spent"

    labelled, _ = _post(client, _pr(inst, action="labeled", sha="2222bbbb"))
    chatter, _ = _post(
        client, _comment(inst, body_text="LGTM", association="NONE"), event="issue_comment")

    assert _delivery_row(db, labelled)["state"] == webhook.STATE_CAPPED
    assert _delivery_row(db, chatter)["state"] == webhook.STATE_CAPPED
    assert _capped_jobs(db, inst) == [], "neither would have been reviewed at any cap"

    pushed, _ = _post(client, _pr(inst, action="synchronize", sha="3333cccc"))

    assert _delivery_row(db, pushed)["state"] == webhook.STATE_CAPPED
    jobs = _capped_jobs(db, inst)
    assert len(jobs) == 1 and jobs[0][1] == "pull_request", jobs


def test_a_publish_command_costs_no_review_and_the_daily_cap_does_not_refuse_it(db):
    """`@diffox publish 2` asks for no model and clones nothing: since 2026-09-23 the
    worker answers it with the console's address and publishes nothing, so no cap has a
    spend to bound here — and refusing it would leave a reader with no answer at all.

    A MENTION IS DELIBERATELY NOT EXEMPT — it writes no `reviews` row, so the cap is the
    only thing bounding it (`test_a_mention_from_a_capped_installation_queues_nothing`).
    """
    inst = 11_890
    _install(db, inst, "allowed")
    client = _client(db, settings=_settings(daily_review_cap=1))
    _post(client, _pr(inst, action="opened", sha="4444dddd"))
    assert _reviews(db, inst) == 1

    delivery, response = _post(
        client, _comment(inst, body_text=f"{OUR_MENTION} publish 2"), event="issue_comment")

    assert response.status_code == 202
    row = _delivery_row(db, delivery)
    assert row["state"] == webhook.STATE_PENDING
    assert row["kind"] == webhook.KIND_PUBLISH
    assert _capped_jobs(db, inst) == [], "nothing was refused, so nothing is announced"
    assert _reviews(db, inst) == 1, "a publish is not work accepted: no `reviews` row"


def test_a_mention_from_a_capped_installation_queues_nothing(db):
    """The mention path cannot reach `reviews_one_per_head_sha`, so the CAP is what
    bounds it — and that is the whole of the bound, stated rather than assumed.

    An `issue_comment` payload has no head SHA, so no `reviews` row can be written here
    and §5.4's constraint is applied later by whoever resolves one. What stops a mention
    loop meanwhile is the daily cap, which step 5 asks BEFORE the routing precisely so
    that it applies to every claimable delivery and not only to the ones that carry four
    identity columns.
    """
    inst = 11_026
    _install(db, inst, "allowed")
    client = _client(db, settings=_settings(daily_review_cap=1))
    _post(client, _pr(inst, action="opened", sha="6666ffff"))
    assert _reviews(db, inst) == 1

    delivery, response = _post(
        client,
        _comment(inst, body_text=f"{OUR_MENTION} again please"),
        event="issue_comment",
    )

    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_CAPPED


def test_the_command_from_a_capped_installation_queues_nothing_and_is_told(db):
    """The dearer command is a mention with one fact more, and the day's cap bounds it exactly as it bounds
    the test above: refused at the front door, before the route, and announced the way a capped mention is.
    A cap that exempted the one request that costs most would be a cap on everything else."""
    inst = 11_779
    _install(db, inst, "allowed")
    client = _client(db, settings=_settings(daily_review_cap=1))
    _post(client, _pr(inst, action="opened", sha="7777aaaa"))
    assert _reviews(db, inst) == 1

    delivery, response = _post(client, _comment(inst, body_text=f"{OUR_MENTION} ultra review"),
                               event="issue_comment")

    assert response.status_code == 202
    row = _delivery_row(db, delivery)
    assert (row["state"], row["kind"]) == (webhook.STATE_CAPPED, None), dict(row)
    assert len(_capped_jobs(db, inst)) == 1, "and the refusal is announced, once"


def test_the_kind_the_front_door_DECIDED_is_ON_THE_ROW_and_is_not_re_derived(db):
    """A queued row names what it is, because the worker CANNOT recompute it.

    🔴 THIS TEST ASSERTED PURITY AND THE PURITY WAS NOT THERE. It read "`route_of` is a
    pure function of the body and the event, both of which the row already holds, so the
    worker asks the same question of the same bytes" — and it passed only because it
    handed the SAME `our_mention` to both sides. `route_of` takes a THIRD input: the
    App's handle, which is a `mount_webhook` argument, is stored in no column, and which
    `queue.Delivery` did not carry. The same stored row therefore yields different
    answers to two callers, and both directions cost real money: a worker without the
    handle re-derives a queued mention as a verdict (or as no work at all) and the
    customer's review request vanishes behind a `done` row, while a worker with a handle
    the front door did not have re-derives a stored verdict as a mention and runs a full
    review nobody authorised and no cap counted.

    The kind is now a COLUMN, written by the promotion at the end of §5.1 — the front
    door decided, and one authority is what makes two answers impossible. The second half
    of this test is the impurity itself, kept as an assertion so that reverting the column
    cannot look harmless.
    """
    inst = 11_027
    _install(db, inst, "allowed")
    client = _client(db)
    mention, _ = _post(
        client,
        _comment(inst, body_text=f"{OUR_MENTION} please"),
        event="issue_comment",
    )
    review, _ = _post(client, _pr(inst, sha="cafe0001"))

    # A `verdict` row stood here as the second kind until 2026-09-05. The grammar left the
    # product, so the pair is now the two kinds the front door still decides between on
    # the SAME event: a mention (work) and a review (work) — and the impurity below is
    # what the column exists for, which is unchanged by having one fewer kind.
    for delivery, expected in (
        (mention, webhook.KIND_MENTION),
        (review, webhook.KIND_REVIEW),
    ):
        row = _delivery_row(db, delivery)
        assert row["state"] == webhook.STATE_PENDING
        assert row["kind"] == expected, "a promoted row does not say what it is"

    # WHY THE COLUMN HAD TO EXIST: the same bytes, one handle apart, are a different
    # kind of work. Nothing in the row carries the handle, so this is not recoverable
    # from the record — it has to be decided once and written down.
    stored = json.loads(bytes(_delivery_row(db, mention)["body"]))
    assert webhook.route_of(stored, "issue_comment", our_mention=OUR_MENTION).kind == (
        webhook.KIND_MENTION
    )
    assert webhook.route_of(stored, "issue_comment", our_mention=None).kind != (
        webhook.KIND_MENTION
    )


def test_a_delivery_that_queues_NOTHING_names_no_kind(db):
    """`kind` is NULL exactly where there is no work, which is a fact and not an absence.

    A `no_trigger` row was never routed to anything, so the honest answer is NULL — the
    same argument `installations.lang` makes one table over. A default here would tell a
    worker that a `synchronize` was a review.
    """
    inst = 11_033
    _install(db, inst, "allowed")
    client = _client(db)
    # `closed` rather than `synchronize`: the latter became a review on 2026-08-27, and a
    # test of "no work" needs an action that still is none.
    delivery, _ = _post(client, _pr(inst, action="closed", sha="cafe0002"))

    row = _delivery_row(db, delivery)
    assert row["state"] == webhook.STATE_NO_TRIGGER
    assert row["kind"] is None


def test_a_comment_on_an_issue_that_is_not_a_pull_request_does_not_trigger(db):
    """§4.2: "`issue_comment` issue'lar için de düşer → `payload.issue.pull_request`
    varlığıyla ayrılır."

    Read with `in` and never `.get(...) or default`: an absent key is what separates an
    issue from a pull request here, and reading it as a value reviews a thing that has
    no diff.
    """
    inst = 11_015
    _install(db, inst, "allowed")
    client = _client(db)
    payload = _comment(inst, body_text="please take a look")
    del payload["issue"]["pull_request"]
    delivery, response = _post(client, payload, event="issue_comment")

    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_NO_TRIGGER


def test_every_deliberate_drop_answers_202(db):
    """A drop is not an error. §5.1: GitHub retries nothing, and a non-2XX teaches it
    the delivery FAILED — which, with no retry, loses the review for good.

    This is the test a reader will want to change, which is why it enumerates the drops
    together rather than leaving each one to argue for itself in its own module.
    """
    allowed = 11_016
    blocked = 11_017
    _install(db, allowed, "allowed")
    _install(db, blocked, "blocked")
    client = _client(db)

    drops = [
        ("a blocked installation", "pull_request", _pr(blocked)),
        ("an unrecorded installation", "pull_request", _pr(11_018)),
        ("a draft", "pull_request", _pr(allowed, draft=True, sha="3333cccc")),
        ("synchronize", "pull_request", _pr(allowed, action="synchronize")),
        ("an action we do not act on", "pull_request", _pr(allowed, action="labeled")),
        ("an event we do not act on", "star", {"action": "created"}),
        ("a payload with no installation", "pull_request", {"action": "opened"}),
        (
            "our own comment",
            "issue_comment",
            _comment(allowed, user_type="Bot", sender_id=OUR_BOT_ID),
        ),
    ]
    for name, event, payload in drops:
        _, response = _post(client, payload, event=event)
        assert response.status_code == 202, f"{name} answered {response.status_code}"


def test_a_body_NESTED_PAST_THE_INTERPRETERS_LIMIT_is_decided_and_not_left_forever(db):
    """The Critical's own named trigger, driven end to end rather than reasoned about.

    🔴 `json.loads` RAISES `RecursionError` AND NOT A `ValueError`, so the parse site
    caught two classes and let the third out of `handle`. The request was a 500 and the
    row stayed `received` — and §5.1's only recovery is a redelivery of the SAME BYTES,
    which re-runs the same `json.loads` and fails the same way. So the delivery was
    reportable by `reconcile.scan_stranded` and processable by nothing, forever: not a
    delivery that was lost once, a delivery that could never be finished.

    THE ASSERTION IS THE SECOND DELIVERY AND NOT THE FIRST. A fix that only stopped the
    500 would still be a delivery with no path out if the row did not reach a decision;
    what closes the finding is that the redelivery finds a DECIDED row and answers
    `replay`, which is what "there is nothing left to do here" looks like from GitHub's
    side.

    `sys.setrecursionlimit` IS NOT TOUCHED. The depth is chosen to exceed the default so
    that the failure is the one a real delivery produces on a real deployment; a test
    that lowered the limit would be asserting against its own configuration.
    """
    inst = 11_037
    _install(db, inst, "allowed")
    client = _client(db)
    body = (b"[" * 60_000) + (b"]" * 60_000)
    with pytest.raises(RecursionError):
        json.loads(body)  # the premise, pinned: this is not a ValueError

    delivery = _next("d")
    headers = {
        "X-GitHub-Delivery": delivery,
        "X-GitHub-Event": "pull_request",
        "X-Hub-Signature-256": _sign(body),
        "Content-Type": "application/json",
    }
    first = client.post("/webhook", content=body, headers=headers)

    assert first.status_code == 202, "a signed body still crashed the handler"
    assert first.json()["state"] == webhook.STATE_NO_TRIGGER
    row = _delivery_row(db, delivery)
    assert row["state"] == webhook.STATE_NO_TRIGGER
    assert row["signature_ok"] is True, "the bytes DID verify; only the parse failed"
    assert bytes(row["body"]) == body, "§5.1 stores what was signed"

    second = client.post("/webhook", content=body, headers=headers)
    assert second.status_code == 202
    assert second.json()["state"] == webhook.STATE_REPLAY, (
        "the redelivery re-entered a delivery no parse can ever finish"
    )
    assert _reviews(db, inst) == 0


def test_a_delivery_with_no_id_is_refused_rather_than_filed_under_an_invented_one(db):
    """The delivery id is the PRIMARY KEY and the replay guard both.

    A request without one cannot be recorded, and inventing an id for it would file a
    row under an identity that names no delivery — design §7.2 rule 2, one table over. 400 rather than 202 because this is not a GitHub delivery being
    dropped; it is a request that cannot be one.

    THE COUNT IS READ BEFORE AND AFTER, and the first version of this test asserted
    `count >= 0` instead — a count is never negative, so it could not fail for any
    implementation and the half of the name about filing nothing was untested. Mutating
    the handler to file the row under a `uuid4()` and still answer 400 kept it green.
    That is the vacuous-assertion class, which has been caught twice before.
    """
    client = _client(db)
    body = json.dumps(_pr(11_019)).encode("utf-8")
    before = db.execute("SELECT count(*) FROM webhook_deliveries").fetchone()[0]
    response = client.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": _sign(body)},
    )
    after = db.execute("SELECT count(*) FROM webhook_deliveries").fetchone()[0]

    assert response.status_code == 400
    assert after == before, "a request with no delivery id was filed under some other id"


# ------------------------------------------- what the per-statement ceiling does do


class _SlowConnection:
    """A real connection with a delay bolted to its first `INSERT`.

    NOT A FAKE. Every statement still reaches Postgres and every constraint still
    fires; what is simulated is the one thing a unit test cannot otherwise produce on
    demand — a database that is slow rather than absent.
    """

    def __init__(self, conn, *, seconds=None, sql=None):
        self._conn = conn
        self._seconds = seconds
        self._sql = sql
        self._fired = False

    def execute(self, query, params=None, **kwargs):
        text = query if isinstance(query, str) else query.decode("utf-8", "replace")
        if not self._fired and text.lstrip().upper().startswith("INSERT"):
            self._fired = True
            if self._seconds is not None:
                time.sleep(self._seconds)
            if self._sql is not None:
                self._conn.execute(self._sql)
        if params is None:
            return self._conn.execute(query, **kwargs)
        return self._conn.execute(query, params, **kwargs)

    def commit(self):
        return self._conn.commit()

    def rollback(self):
        return self._conn.rollback()


def test_a_two_second_database_is_SLOW_and_not_a_FAILURE(db):
    """A database that answers late is not a database that did not answer.

    🔴 THIS TEST WAS NAMED `..._still_answers_inside_the_ten_second_budget` AND ASSERTED
    `elapsed < 10.0`, WHICH IS A BOUND NOTHING IN THE HANDLER PROVIDES. It passed because
    two seconds is less than ten, not because anything held it there — the same shape as
    the two watchdog tests deleted further down, at the smallest scale. §5.1's ten-second
    REQUEST bound is UNMET and recorded as such in `webhook.py`; a green test may not
    imply otherwise, so the assertion on the sum is gone and what is left is what this
    double can actually establish.

    WHAT IT ESTABLISHES: a slow statement that COMPLETES is a 202 with the delivery
    recorded, and it is not turned into a 503 by the per-statement ceiling above it. The
    sibling below drives the other side, where the statement does not complete in time.
    """
    inst = 11_020
    _install(db, inst, "allowed")
    client = _client(_SlowConnection(db, seconds=2.0))
    started = time.monotonic()
    delivery, response = _post(client, _pr(inst, sha="4444dddd"))
    elapsed = time.monotonic() - started

    assert response.status_code == 202
    assert elapsed >= 2.0, "the delay never fired, so this measured nothing"
    assert _delivery_row(db, delivery) is not None


def test_a_database_that_does_not_answer_fails_LOUDLY_and_not_by_hanging(db, monkeypatch):
    """An unbounded insert is an unbounded loss: the request holds a worker AND the
    delivery is counted failed anyway, so hanging costs strictly more than refusing.

    The bound is server-side (`statement_timeout`), which is the only kind a Python
    handler cannot talk itself out of, and this test measures it against a real
    `pg_sleep` rather than asserting the setting is present.
    """
    monkeypatch.setattr(webhook, "STATEMENT_TIMEOUT_MS", 250)
    inst = 11_021
    _install(db, inst, "allowed")
    client = _client(_SlowConnection(db, sql="SELECT pg_sleep(5)"))
    started = time.monotonic()
    _, response = _post(client, _pr(inst, sha="5555eeee"))
    elapsed = time.monotonic() - started

    assert response.status_code == 503
    assert elapsed < 5.0, f"the statement timeout did not bind: {elapsed:.1f}s"
    # WHICH failure it was, and not merely that there was one — see the two tests below
    # for why the distinction is the finding rather than a nicety.
    assert response.json()["state"] == webhook.STATE_DB_TIMEOUT


# ------------------------------------------------- what the 503 is allowed to cover


class _RaisingConnection:
    """A real connection that raises a chosen exception on its first `INSERT`.

    NOT A FAKE CONNECTION EITHER: everything except the one statement still reaches
    Postgres. What is simulated is the class of the failure, which is the whole subject
    of the tests below — a driver error is easy to produce and impossible to CHOOSE from
    the outside.

    `on` NAMES WHICH STATEMENT DIES, and it is a parameter because WHERE the handler
    dies is the whole subject of one test below: dying on the first `INSERT` leaves no
    row at all, while dying on the first `UPDATE` leaves a row COMMITTED in `received`
    that no worker will ever claim. The second is the stranded delivery, and it is not
    reachable by killing the insert.

    `needle` IS THE SAME KNOB AIMED FINER: `on` picks a KIND of statement, and one test
    below has to kill exactly the LAST write of the eight steps — the promotion — which
    is not reachable by naming a prefix.

    🔴 "WHICH IS THE FOURTH `UPDATE` THE HANDLER SENDS" STOOD HERE AND WAS WRONG BY TWO.
    Instrumented against the real database, the accept path sends exactly two: step 2's
    `UPDATE ... SET signature_ok = true, action = %s` and step 8's promotion. The
    `needle` mechanism this sentence justifies is right and the test using it works; the
    COUNT was the part a reader would have used to decide whether `on="UPDATE"` plus a
    counter would do instead, and it is removed rather than corrected because it is the
    same class of number this file has already had wrong three times over.
    """

    def __init__(self, conn, exc, *, on="INSERT", needle=None):
        self._conn = conn
        self._exc = exc
        self._on = on
        self._needle = needle
        self._fired = False

    def _matches(self, text):
        if self._needle is not None:
            return self._needle in text
        return text.lstrip().upper().startswith(self._on)

    def execute(self, query, params=None, **kwargs):
        text = query if isinstance(query, str) else query.decode("utf-8", "replace")
        if not self._fired and self._matches(text):
            self._fired = True
            raise self._exc
        if params is None:
            return self._conn.execute(query, **kwargs)
        return self._conn.execute(query, params, **kwargs)

    def commit(self):
        return self._conn.commit()

    def rollback(self):
        return self._conn.rollback()


def test_our_own_broken_SQL_is_a_500_and_is_never_dressed_as_a_timeout(db):
    """§5.1's 503 covers "the database did not answer", and nothing else.

    The handler used to catch `psycopg.Error` — every driver error — while the comment
    on that clause claimed "a bug in this module still reaches the caller as a 500
    rather than being dressed as a timeout". It was false for the likeliest bug of all:
    `UndefinedColumn` is a `ProgrammingError`, a `psycopg.Error` and NOT an availability
    failure, so a typo'd column shipped in a later edit would answer 503 on every single
    delivery. The operator reads GitHub's delivery log, sees a timeout shape, and goes
    and tunes a database that is working perfectly — the record-of-the-wrong-thing class
    arriving through an `except` clause that asserted the opposite of what it did.
    """
    inst = 11_028
    _install(db, inst, "allowed")
    broken = psycopg.errors.UndefinedColumn("column \"nope\" does not exist")
    client = _client(
        _RaisingConnection(db, broken), raise_server_exceptions=False
    )
    _, response = _post(client, _pr(inst, sha="7777aaaa"))

    assert response.status_code == 500
    assert response.status_code != 503


def test_slow_and_unreachable_do_not_read_alike_and_both_are_LOGGED(db, caplog):
    """"the database was slow" and "the database is not there" send an operator to two
    different places, so they may not share one answer.

    The first version returned the state `"unrecorded"` for both and logged nothing, so
    the two were indistinguishable from every artifact the run left behind — and the row
    cannot carry either, because the failure IS that the row could not be written. The
    log line is therefore the only record there can be, and it names the delivery, the
    exception class and the SQLSTATE. NOT the driver's message: that names a host and a
    user, and this project does not put a connection string in a log to save a reader one
    lookup.
    """
    inst = 11_029
    _install(db, inst, "allowed")
    gone = psycopg.OperationalError("connection failed")
    client = _client(_RaisingConnection(db, gone))
    with caplog.at_level("ERROR", logger="diffox.service.webhook"):
        delivery, response = _post(client, _pr(inst, sha="8888bbbb"))

    assert response.status_code == 503
    assert response.json()["state"] == webhook.STATE_DB_UNAVAILABLE
    assert webhook.STATE_DB_UNAVAILABLE != webhook.STATE_DB_TIMEOUT

    (record,) = [r for r in caplog.records if r.name == "diffox.service.webhook"]
    logged = record.getMessage()
    assert delivery in logged
    assert "OperationalError" in logged
    assert "connection failed" not in logged, "the driver's own message reached a log"


# ------------------------------------------- the delivery that was stranded in `received`


def test_a_delivery_the_handler_DIED_in_the_middle_of_is_recovered_by_a_redelivery(db):
    """§5.1's only recovery is manual re-delivery, and it arrives under the SAME guid.

    🔴 THIS IS THE BRANCH'S STATED DELIVERABLE, MEASURED. Step 1 commits the row as
    `received` before anything has checked it; if the handler then dies at steps 2-8 —
    a 503 from an unavailable database, a restart mid-request, an uncaught driver error
    — the row stays `received` forever. `queue.claim_next` walks `pending` only, so no
    worker takes it; the reconciliation scan asks guid PRESENCE and reads it as recorded.
    That left exactly one door, and it was shut too: the re-delivery an operator clicks
    after the 503 arrives under the same guid, hit `ON CONFLICT DO NOTHING`, saw
    `rowcount == 0` and answered `replay` WITHOUT LOOKING AT THE ROW. Every record was a
    green zero and the delivery was gone.

    The row's own state is what decides. `received` is the one state that means "no pass
    finished deciding this", so a replay against it RE-ENTERS §5.1 at step 2; every other
    state is a decision a replay may not rewrite.
    """
    inst = 11_030
    _install(db, inst, "allowed")
    payload = _pr(inst, sha="9999cccc")

    # The handler dies AFTER the body is committed and before anything is settled.
    gone = psycopg.OperationalError("connection failed")
    crashing = _client(_RaisingConnection(db, gone, on="UPDATE"))
    delivery, first = _post(crashing, payload)

    assert first.status_code == 503
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_RECEIVED, (
        "the row this test is about was never stranded, so nothing below measures anything"
    )

    # The operator clicks Redeliver. GitHub reuses the guid.
    _, second = _post(_client(db), payload, delivery=delivery)

    assert second.status_code == 202
    assert second.json()["state"] == webhook.STATE_PENDING, (
        "a stranded delivery answered `replay` again: both recovery paths are still shut"
    )
    row = _delivery_row(db, delivery)
    assert row["state"] == webhook.STATE_PENDING
    assert row["signature_ok"] is True
    assert _reviews(db, inst) == 1


def test_a_replay_against_a_DECIDED_row_still_rewrites_nothing(db):
    """The other direction, and it is what stops the recovery above being a rewrite.

    A delivery whose first pass reached a decision keeps that decision: re-entering §5.1
    for a `not_allowed` or a `forged` row would let a replay overwrite the history of
    the delivery it is a replay OF, which is the whole reason `STATE_REPLAY` exists.
    """
    inst = 11_031
    _install(db, inst, "blocked")
    client = _client(db)
    payload = _pr(inst, sha="aaaa1111")
    delivery, first = _post(client, payload)
    assert first.json()["state"] == webhook.STATE_NOT_ALLOWED

    # The world changed between the two deliveries; the record of the first must not.
    db.execute(
        "UPDATE installations SET status = 'allowed' WHERE installation_id = %s",
        (inst,),
    )
    _, second = _post(client, payload, delivery=delivery)

    assert second.status_code == 202
    assert second.json()["state"] == webhook.STATE_REPLAY
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_NOT_ALLOWED


def test_a_crash_between_the_reviews_row_and_the_PROMOTION_loses_neither(db):
    """Steps 7 and 8 are two halves of one operation and must land together.

    The `reviews` row says "this review is claimed" and the promotion says "this delivery
    is the work". With a commit between them, a crash left the first without the second —
    and the recovery above could not repair it either: the re-delivery finds `received`,
    re-enters §5.1, and is refused at step 7 by ITS OWN earlier `reviews` row as a
    duplicate. The delivery then settles `duplicate` with no worker ever having seen it,
    which is the original loss wearing a decided state.

    The two writes are now one transaction, so the crash rolls back BOTH and the
    re-delivery re-enters a clean slate.
    """
    inst = 11_032
    _install(db, inst, "allowed")
    payload = _pr(inst, sha="bbbb2222")

    gone = psycopg.OperationalError("connection failed")
    # The promotion, and only the promotion: `_queue`'s UPDATE is the one that writes
    # `state` and `kind` together and stamps no `processed_at`.
    crashing = _client(
        _RaisingConnection(db, gone, needle="SET state = %s, kind = %s")
    )
    delivery, first = _post(crashing, payload)

    assert first.status_code == 503
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_RECEIVED
    assert _reviews(db, inst) == 0, (
        "the `reviews` row outlived the transaction that was supposed to carry it"
    )

    _, second = _post(_client(db), payload, delivery=delivery)

    assert second.json()["state"] == webhook.STATE_PENDING
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_PENDING
    assert _reviews(db, inst) == 1


# ------------------------------------------- TWO PASSES OVER ONE GUID, ON TWO CONNECTIONS


def _a_worker_reaches(dsn, delivery_id):
    """Does a worker walking `claim_next` get handed THIS delivery?

    A LOOP AND NOT ONE CALL, because `claim_next` is oldest-first over the whole table
    and this suite's other tests commit their own rows into it — a single call would be
    asserting something about their leftovers. Nothing is kept: `claim_next` does not
    commit (the row lock IS the claim), so the rollback below returns every row this
    walk touched, including the `attempts` increment.
    """
    with psycopg.connect(dsn) as worker:
        try:
            while True:
                delivery = queue.claim_next(worker, worker="w-walks-the-queue")
                if delivery is None:
                    return False
                if delivery.delivery_id == delivery_id:
                    return True
        finally:
            worker.rollback()


def _seed_received(conn, delivery_id, body, event="pull_request", age_seconds=0):
    """The row exactly as step 1 commits it: the raw body, `received`, nothing checked.

    Written with a literal INSERT rather than by calling `handle` and killing it, because
    what the tests below are about is the state a SECOND pass reads at step 1 — and the
    statement here is the one step 1 sends, so the artifact is the same one the front
    door produces.

    `age_seconds` BACKDATES `received_at` and it is not decoration: `queue.claim_next` is
    oldest-first over the WHOLE table, and this module commits its rows (the handler
    commits, so `db`'s rollback does not reach them). A test that needs a worker to be
    handed ITS delivery makes that delivery the oldest one, and asserts which delivery
    came back so that an unexpected leftover fails loudly instead of quietly changing
    what the test measures.
    """
    conn.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, body, state, received_at) "
        "VALUES (%s, %s, %s, %s, now() - %s * interval '1 second')",
        (delivery_id, event, body, webhook.STATE_RECEIVED, age_seconds),
    )
    conn.commit()


def _interleave_at(monkeypatch, where, other_pass):
    """Run `other_pass` inside this pass's call to `where`, once.

    THE WINDOW IS WIDE AND THIS IS NOT A SLEEP RACE. A second pass need only have read
    `received` at step 1 before the first pass commits step 8, which is the whole of
    steps 2-8 — not microseconds, and (this clause used to say otherwise) not bounded by
    ten seconds either: §5.1's request bound is UNMET, so the window is as long as the
    handler takes. So the
    interleave point is a choice, and it is the parameter, because WHERE the overtaken
    pass is standing decides WHICH guarded write catches it:

      `verify_signature` — step 2, the earliest exit there is. The guarded write that
                           stops it is the `signature_ok`/`action` UPDATE.
      `route_of`         — step 6, so this pass has ALREADY committed step 2 and is
                           stopped by `_settle` (the duplicate exit) or by `_queue` (the
                           promotion). Those two are unreachable from the earlier point,
                           which is why one test is not enough.

    RE-ENTRANT ON PURPOSE: the flag is set BEFORE `other_pass` runs, because the other
    pass calls the same function and would otherwise recurse forever.
    """
    real = getattr(webhook, where)
    fired = {"done": False}

    def _hooked(*args, **kwargs):
        if not fired["done"]:
            fired["done"] = True
            other_pass()
        return real(*args, **kwargs)

    monkeypatch.setattr(webhook, where, _hooked)
    return fired


def test_a_second_pass_that_LOST_THE_RACE_answers_replay_and_rewrites_NOTHING(
    db, _scratch_database, monkeypatch
):
    """Two deliveries of one guid, both re-entering §5.1, and the loser must not write.

    🔴 THE RECOVERY RE-ENTRY IS ITSELF A WAY TO LOSE A DELIVERY UNLESS THE WRITES ARE
    CONDITIONAL. Step 1 re-enters §5.1 when the row reads `received`, and that state is
    what BOTH passes see — the one that arrives while the first is still working reads it
    just as legitimately. With unconditional terminal writes the last pass to commit wins:
    measured against this database, pass B settled `duplicate` OVER pass A's `pending`,
    on a conflict with A's OWN `reviews` row, and `claim_next` then handed out nothing.
    The delivery was lost a second time and the record read as a decision.

    The trigger is §5.1's own named recovery — Redeliver clicked twice, or clicked while
    the original request GitHub already timed out at ten seconds is still running.

    What closes it is a compare-and-set: every write of steps 2-8 carries
    `AND state = 'received'`, so a pass whose row has been decided under it matches no
    row, writes nothing, and answers `replay` — the same answer step 1 gives a decided
    row, arrived at one step later.
    """
    inst = 11_040
    _install(db, inst, "allowed")
    payload = _pr(inst, sha="cccc3333")
    body = json.dumps(payload).encode("utf-8")
    delivery = _next("d")
    _seed_received(db, delivery, body)

    with psycopg.connect(_scratch_database) as other:
        won = {}

        def _pass_a():
            won["decision"] = webhook.handle(
                other,
                _settings(),
                delivery_id=delivery,
                event="pull_request",
                signature=_sign(body),
                body=body,
                our_bot_id=OUR_BOT_ID,
                our_mention=OUR_MENTION,
            )

        _interleave_at(monkeypatch, "verify_signature", _pass_a)

        b = webhook.handle(
            db,
            _settings(),
            delivery_id=delivery,
            event="pull_request",
            signature=_sign(body),
            body=body,
            our_bot_id=OUR_BOT_ID,
            our_mention=OUR_MENTION,
        )

    assert won["decision"].state == webhook.STATE_PENDING, (
        "pass A never promoted, so nothing below measures a lost race"
    )
    assert b.state == webhook.STATE_REPLAY, (
        "the pass that lost the race wrote a decision over one already made"
    )
    row = _delivery_row(db, delivery)
    assert row["state"] == webhook.STATE_PENDING, (
        "the delivery is unclaimable again: this is the original Critical, reproduced "
        "through the fix for it and now wearing a decided state the scan cannot see"
    )
    assert row["kind"] == "review"
    assert _reviews(db, inst) == 1
    assert _a_worker_reaches(_scratch_database, delivery), (
        "the promotion pass A committed did not survive, so no worker will ever take it"
    )


def test_a_pass_that_lost_the_race_does_not_RE_QUEUE_work_a_worker_already_FINISHED(
    db, _scratch_database, monkeypatch
):
    """The most expensive shape of the same defect: finished work promoted back to work.

    A mention takes the branch that writes NO `reviews` row, so nothing on that path is
    refused by `reviews_one_per_head_sha` — the losing pass's step 8 is a bare UPDATE to
    `pending`. Measured before the compare-and-set: the row went `done` -> `pending`,
    `claim_next` handed it out a SECOND time with `attempts = 2`, and §5.4(2) says
    comments are never edited or deleted, so that is a permanent duplicate comment on a
    customer's pull request. The mention path also writes no `reviews` row, so the second
    review is uncounted against the daily cap.
    """
    inst = 11_041
    _install(db, inst, "allowed")
    payload = _comment(inst, body_text=f"{OUR_MENTION} please review")
    body = json.dumps(payload).encode("utf-8")
    delivery = _next("d")
    # A day old, so `claim_next` — oldest-first over the whole table — is handed THIS
    # delivery and not a row some earlier test in this module committed.
    _seed_received(db, delivery, body, event="issue_comment", age_seconds=86_400)

    with psycopg.connect(_scratch_database) as other:
        ran = {}

        def _pass_a_and_then_the_worker():
            ran["decision"] = webhook.handle(
                other,
                _settings(),
                delivery_id=delivery,
                event="issue_comment",
                signature=_sign(body),
                body=body,
                our_bot_id=OUR_BOT_ID,
                our_mention=OUR_MENTION,
            )
            ran["claimed"] = queue.claim_next(other, worker="w-1")
            ran["released"] = queue.release(other, delivery, queue.Outcome.done())

        _interleave_at(monkeypatch, "route_of", _pass_a_and_then_the_worker)

        b = webhook.handle(
            db,
            _settings(),
            delivery_id=delivery,
            event="issue_comment",
            signature=_sign(body),
            body=body,
            our_bot_id=OUR_BOT_ID,
            our_mention=OUR_MENTION,
        )

    assert ran["decision"].state == webhook.STATE_PENDING
    assert ran["claimed"] is not None and ran["claimed"].delivery_id == delivery, (
        "the worker was handed a different delivery, so nothing below measures this one"
    )
    assert ran["claimed"].kind == "mention"
    assert ran["released"] == "done", "the review never finished, so nothing is measured"

    assert b.state == webhook.STATE_REPLAY
    row = _delivery_row(db, delivery)
    assert row["state"] == "done", (
        "a review that RAN was promoted back to work: the worker will claim it again "
        "and post a second comment that §5.4(2) forbids anyone to delete"
    )
    # Asserted on THIS row rather than on `claim_next` returning None, which is a
    # statement about every other row in the database as well: `attempts` is the count
    # of handouts, so 1 says the second claim never happened.
    handouts, held_by = db.execute(
        "SELECT attempts, claimed_by FROM webhook_deliveries WHERE delivery_id = %s",
        (delivery,),
    ).fetchone()
    assert (handouts, held_by) == (1, "w-1")

def test_a_pass_overtaken_AFTER_step_2_does_not_settle_DUPLICATE_over_the_promotion(
    db, _scratch_database, monkeypatch
):
    """The measured loss, exactly: `duplicate` written over `pending`, and it is terminal.

    This pass is stopped later than the one above — it has already committed step 2, so
    the write that catches it is `_settle`'s. What it was about to settle is `duplicate`,
    and that is what makes this the sharper half of the Critical: `duplicate` is a
    DECISION, so `reconcile.scan_stranded` counts it as finished and an operator reading
    the table sees a delivery that was correctly de-duplicated. The `reviews` row it
    conflicted with is its OWN — pass A's — which is why the conflict happens at all.
    """
    inst = 11_042
    _install(db, inst, "allowed")
    payload = _pr(inst, sha="dddd4444")
    body = json.dumps(payload).encode("utf-8")
    delivery = _next("d")
    _seed_received(db, delivery, body)

    with psycopg.connect(_scratch_database) as other:
        won = {}

        def _pass_a():
            won["decision"] = webhook.handle(
                other,
                _settings(),
                delivery_id=delivery,
                event="pull_request",
                signature=_sign(body),
                body=body,
                our_bot_id=OUR_BOT_ID,
                our_mention=OUR_MENTION,
            )

        _interleave_at(monkeypatch, "route_of", _pass_a)

        b = webhook.handle(
            db,
            _settings(),
            delivery_id=delivery,
            event="pull_request",
            signature=_sign(body),
            body=body,
            our_bot_id=OUR_BOT_ID,
            our_mention=OUR_MENTION,
        )

    assert won["decision"].state == webhook.STATE_PENDING
    assert b.state == webhook.STATE_REPLAY, (
        "the overtaken pass settled a decision of its own over one already committed"
    )
    row = _delivery_row(db, delivery)
    assert row["state"] == webhook.STATE_PENDING, (
        "`duplicate` over `pending` is the original Critical wearing a decided state: "
        "the delivery is unclaimable and the reconciliation scan reads it as finished"
    )
    assert _reviews(db, inst) == 1
    assert _a_worker_reaches(_scratch_database, delivery)


def test_a_forged_REDELIVERY_of_a_row_already_settled_forged_rewrites_no_timestamp(
    db, _scratch_database, monkeypatch
):
    """The third guarded write, and the only one whose loss is a timestamp.

    Both passes carry the same bad signature — they must, because step 1 now refuses to
    re-enter on bytes that are not the stored ones — so the pass that loses the race is
    about to write `state = 'forged', processed_at = now()` over a row that already says
    exactly that. Nothing is lost and one thing is falsified: `processed_at`, which is
    when this delivery was decided. A replay may not move it, which is the same rule
    step 1 applies to a decided row, and it answers the same way: `replay`, not a second
    401 for a decision somebody else already published.
    """
    inst = 11_043
    _install(db, inst, "allowed")
    payload = _pr(inst, sha="eeee5555")
    body = json.dumps(payload).encode("utf-8")
    delivery = _next("d")
    _seed_received(db, delivery, body)
    forged = "sha256=" + "0" * 64

    with psycopg.connect(_scratch_database) as other:
        won = {}

        def _pass_a():
            won["decision"] = webhook.handle(
                other,
                _settings(),
                delivery_id=delivery,
                event="pull_request",
                signature=forged,
                body=body,
                our_bot_id=OUR_BOT_ID,
                our_mention=OUR_MENTION,
            )
            won["at"] = _delivery_row(other, delivery)["processed_at"]

        _interleave_at(monkeypatch, "verify_signature", _pass_a)

        b = webhook.handle(
            db,
            _settings(),
            delivery_id=delivery,
            event="pull_request",
            signature=forged,
            body=body,
            our_bot_id=OUR_BOT_ID,
            our_mention=OUR_MENTION,
        )

    assert (won["decision"].http_status, won["decision"].state) == (401, "forged")
    assert (b.http_status, b.state) == (202, webhook.STATE_REPLAY)
    row = _delivery_row(db, delivery)
    assert row["state"] == "forged" and row["signature_ok"] is False
    assert row["processed_at"] == won["at"], (
        "the losing pass moved the timestamp that says when this delivery was decided"
    )


def test_a_pass_stopped_at_the_PROMOTION_leaves_no_orphan_reviews_row(
    db, _scratch_database, monkeypatch
):
    """The rollback in `handle`'s `except`, and it is not tidiness.

    Steps 7 and 8 are ONE transaction on purpose, so a pass that inserts the `reviews`
    row and is then refused the promotion is holding an uncommitted review. `handle`
    catches `_Superseded` and RETURNS, and a return is a clean exit — `db.connect`
    commits on one. Without the rollback the losing pass answers `replay` and leaves
    behind a `reviews` row with nothing claimable behind it: a review that is charged
    against the daily cap and will never run, which is §7.2 rule 4's exact shape.

    The world changing between the two passes is what makes this reachable: pass B read
    the allowlist while the installation was `allowed`, and pass A — which runs later but
    commits first — reads it after it was blocked and settles `not_allowed`. Both passes
    carry the same bytes, so this is the only way their branches can differ.
    """
    inst = 11_044
    _install(db, inst, "allowed")
    payload = _pr(inst, sha="ffff6666")
    body = json.dumps(payload).encode("utf-8")
    delivery = _next("d")
    _seed_received(db, delivery, body)

    with psycopg.connect(_scratch_database) as other:
        won = {}

        def _the_world_changes_and_pass_a_settles():
            other.execute(
                "UPDATE installations SET status = 'blocked' WHERE installation_id = %s",
                (inst,),
            )
            other.commit()
            won["decision"] = webhook.handle(
                other,
                _settings(),
                delivery_id=delivery,
                event="pull_request",
                signature=_sign(body),
                body=body,
                our_bot_id=OUR_BOT_ID,
                our_mention=OUR_MENTION,
            )

        _interleave_at(monkeypatch, "route_of", _the_world_changes_and_pass_a_settles)

        b = webhook.handle(
            db,
            _settings(),
            delivery_id=delivery,
            event="pull_request",
            signature=_sign(body),
            body=body,
            our_bot_id=OUR_BOT_ID,
            our_mention=OUR_MENTION,
        )

    assert won["decision"].state == webhook.STATE_NOT_ALLOWED, (
        "pass A did not settle, so the promotion below was never refused"
    )
    assert b.state == webhook.STATE_REPLAY
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_NOT_ALLOWED
    # Read on `db`, which is the connection that made the insert: an uncommitted row is
    # visible to its own transaction and to nothing else, so this is the one place the
    # missing rollback can be seen at all.
    assert _reviews(db, inst) == 0, (
        "the losing pass left a `reviews` row behind: it spends the daily cap and no "
        "delivery will ever be claimed against it"
    )


# ------------------------------------- the redelivery that carries DIFFERENT bytes


def test_a_recovery_re_entry_REFUSES_bytes_that_are_not_the_ones_it_stored(db):
    """§5.1's recovery decides over the arriving bytes and queues the STORED ones.

    🔴 MEASURED BEFORE THIS REFUSAL: a `received` row holding a payload for head SHA
    `1111aaaa` was re-entered with a correctly signed payload for `2222bbbb`, promoted to
    `pending`, charged the daily cap for `2222bbbb`, and handed `1111aaaa` to the worker.
    Signature, action, `kind`, head SHA and the `reviews` row all came from the new
    document; `queue.Delivery.body` came from the old one. Two halves of one operation
    derived from two values.

    The stored bytes win because they are the ones the `bytea` column exists to hold and
    the ones a worker is handed, and they cannot be re-verified here — `signature_ok` is
    stored and the signature is not. So the re-entry declines, the row stays `received`
    (still stranded, still reported by `reconcile.scan_stranded`, still recoverable by a
    redelivery of the original bytes) and `last_error` records why.
    """
    inst = 11_045
    _install(db, inst, "allowed")
    stored = json.dumps(_pr(inst, sha="1111aaaa", number=1)).encode("utf-8")
    arriving = json.dumps(_pr(inst, sha="2222bbbb", number=2)).encode("utf-8")
    assert stored != arriving
    delivery = _next("d")
    _seed_received(db, delivery, stored)

    decision = webhook.handle(
        db,
        _settings(),
        delivery_id=delivery,
        event="pull_request",
        signature=_sign(arriving),
        body=arriving,
        our_bot_id=OUR_BOT_ID,
        our_mention=OUR_MENTION,
    )

    assert (decision.http_status, decision.state) == (202, webhook.STATE_REPLAY)
    row = _delivery_row(db, delivery)
    assert row["state"] == webhook.STATE_RECEIVED, (
        "the delivery was promoted over bytes the row does not hold: the worker gets "
        "one payload and the cap was charged for another"
    )
    assert row["kind"] is None and row["signature_ok"] is None
    assert bytes(row["body"]) == stored
    assert _reviews(db, inst) == 0
    recorded = db.execute(
        "SELECT last_error FROM webhook_deliveries WHERE delivery_id = %s", (delivery,)
    ).fetchone()[0]
    assert recorded is not None and "different bytes" in recorded, (
        "one recovery attempt declined and left no account of itself"
    )


# ---------------------------------- §5.1's REQUEST bound, and why it is not here

# 🔴 TWO DOUBLES AND TWO GREEN TESTS STOOD HERE AND THEY DEFENDED A BOUND THAT DID NOT
# EXIST. `_UniformlySlowConnection` (every statement slow) and `_SlowestAtTheEndConnection`
# (cheap, then expensive in the last transaction) each injected their delay as
# `pg_sleep`, and their tests asserted the request answered inside `REQUEST_BUDGET_S`.
# Both passed, and both were unable to fail for the reason the claim was false: a
# `pg_sleep` is precisely the time `statement_timeout` and a Postgres cancel CAN see,
# while the distributions that break the bound are a PYTHON sleep between two statements
# (measured 1.97x) and a slow FIRST statement, before anything is armed (measured 2.51x).
# The mechanism they were written for has been removed and §5.1's request bound is
# recorded UNMET — see `webhook.py`'s §5.1 block. The tests went with it
# rather than being re-pointed, because a test whose double cannot express the failing
# distribution is the artifact this branch has now produced three times.
#
# What is left below is the two facts that ARE true and are asserted rather than
# described: the ceiling is per statement and installed per transaction
# (`test_the_statement_ceiling_is_applied_ONCE_PER_TRANSACTION_and_not_before_every_statement`),
# and no symbol in the module claims otherwise
# (`test_no_symbol_in_the_module_claims_a_REQUEST_level_bound`).


def test_a_recovery_that_SUCCEEDS_clears_the_decline_it_superseded(db):
    """A `pending` row may not still be explaining a refusal that was superseded.

    🔴 MEASURED BEFORE THIS: a `received` row that declined a different-bytes redelivery
    through `_record_body_mismatch` and was then recovered by the ORIGINAL bytes ended up
    `pending`/`review`/claimable and STILL CARRYING the decline text. Nothing cleared it
    — `_queue` wrote `state` and `kind` only, and `queue.release` overwrites `last_error`
    on a FAILED outcome and never on a successful one — so the row kept it for the life
    of the record, and `queue.py` calls that column "the only account a terminal row
    gives of why it failed". An operator reading a `done` row would go looking for a
    decline that had been superseded minutes earlier.

    THE COLUMN IS CLEARED IN THE SAME STATEMENT AS THE STATE, which is `kind`'s argument:
    "this is the work" and "no earlier attempt is still being explained" are one fact, and
    two statements are two facts that can disagree.
    """
    inst = 11_046
    _install(db, inst, "allowed")
    stored = json.dumps(_pr(inst, sha="9999ffff", number=3)).encode("utf-8")
    other = json.dumps(_pr(inst, sha="8888eeee", number=4)).encode("utf-8")
    delivery = _next("d")
    _seed_received(db, delivery, stored)

    # The decline that writes `last_error` and leaves the row where it is.
    webhook.handle(
        db,
        _settings(),
        delivery_id=delivery,
        event="pull_request",
        signature=_sign(other),
        body=other,
        our_bot_id=OUR_BOT_ID,
        our_mention=OUR_MENTION,
    )
    declined = db.execute(
        "SELECT state, last_error FROM webhook_deliveries WHERE delivery_id = %s",
        (delivery,),
    ).fetchone()
    assert declined[0] == webhook.STATE_RECEIVED
    assert declined[1] is not None, "the decline left no account, so this measures nothing"

    # §5.1's own recovery: the ORIGINAL bytes, redelivered under the same guid.
    decision = webhook.handle(
        db,
        _settings(),
        delivery_id=delivery,
        event="pull_request",
        signature=_sign(stored),
        body=stored,
        our_bot_id=OUR_BOT_ID,
        our_mention=OUR_MENTION,
    )

    assert (decision.http_status, decision.state) == (202, webhook.STATE_PENDING)
    recovered = db.execute(
        "SELECT state, kind, last_error FROM webhook_deliveries WHERE delivery_id = %s",
        (delivery,),
    ).fetchone()
    assert (recovered[0], recovered[1]) == (webhook.STATE_PENDING, webhook.KIND_REVIEW)
    assert recovered[2] is None, (
        "the row recovered and is claimable work, and it still carries the account of a "
        f"decline that was superseded: {recovered[2]!r}"
    )


class _CountingConnection:
    """A real connection that keeps the text of every statement the handler sends.

    RECORDS AND CHANGES NOTHING — no delay, no failure, no rewriting. It exists so that
    a number three comments in this branch got wrong is DERIVED by a test instead of
    typed by a person: `statement_timeout` is per statement, so how many statements one
    accepted delivery sends — and how few ceilings cover them — is the whole of why §5.1's
    request bound is recorded UNMET rather than claimed.
    """

    def __init__(self, conn):
        self._conn = conn
        self.sent = []

    def execute(self, query, params=None, **kwargs):
        self.sent.append(query if isinstance(query, str) else str(query))
        if params is None:
            return self._conn.execute(query, **kwargs)
        return self._conn.execute(query, params, **kwargs)

    def commit(self):
        return self._conn.commit()

    def rollback(self):
        return self._conn.rollback()


def test_the_statement_ceiling_is_applied_ONCE_PER_TRANSACTION_and_not_before_every_statement(db):
    """THE FACT §5.1 IS RECORDED UNMET ON, asserted rather than described in prose.

    `_apply_statement_ceiling` issues a `SET LOCAL` and `LOCAL` is transaction-scoped, so
    its only call sites are the open and each commit. Every statement BETWEEN two of
    those shares one ceiling, and there are more statements than ceilings — which is the
    whole of why a per-statement bound cannot add up to a request bound, and therefore
    the whole of why `webhook.py` now records §5.1's ten seconds as UNMET instead of
    claiming them.

    🔴 SIX SITES ACROSS THREE FIX ROUNDS SAID THE BUDGET WAS CHECKED BEFORE EACH
    STATEMENT, OR THAT SOMETHING ELSE MADE UP THE DIFFERENCE. The first was a comment, the
    last was a watchdog with two measured holes. Both were prose about a relationship a
    test can measure directly, so it is measured here and the prose points at it.

    NO COUNT IS ASSERTED, ON PURPOSE. "Eleven statements" was written into three comments
    and a test name and was ten by the time anybody counted; the number moves whenever a
    commit is added or removed. What is asserted is the RELATIONSHIP, and the failure
    message carries today's numbers for a reader who wants them.
    """
    inst = 11_036
    _install(db, inst, "allowed")
    counting = _CountingConnection(db)
    _, response = _post(_client(counting), _pr(inst, sha="cafe0005"))
    assert response.status_code == 202

    ceilings = [q for q in counting.sent if q.startswith("SET LOCAL statement_timeout")]
    work = [q for q in counting.sent if not q.startswith("SET LOCAL statement_timeout")]

    assert ceilings, "no statement ceiling was applied to this connection at all"
    assert len(ceilings) < len(work), (
        "the ceiling IS applied before every statement, which would make the per-"
        "statement bound a per-request one after all and §5.1's UNMET record wrong: "
        f"{len(ceilings)} ceilings against {len(work)} statements"
    )


def test_no_symbol_in_the_module_claims_a_REQUEST_level_bound(db):
    """§5.1's ten seconds are UNMET, and this is where that is a FACT and not a comment.

    🔴 THE STATUS OF THIS BOUND HAS BEEN WRITTEN IN PROSE THREE TIMES AND HAS BEEN WRONG
    THREE TIMES — four sites in round 1, five in round 2 (one of them missed), six in
    round 3 — while the code underneath was measured at 1.36x, 1.97x, 2.48x and 2.51x of
    the ten seconds it promised. CLAUDE.md's answer to a status that keeps rotting in
    prose is to assert it, so it is asserted: the module carries no deadline object, no
    request-budget constant, no `RequestBudgetSpent` and no watchdog.

    WHAT MAKES THIS FAIL IS THE RIGHT THING FAILING. Re-introducing any of these names
    turns it red, and the fix is not to edit this list: it is to build the bound (both
    holes, both tests), MEASURE it against
    the distributions that
    refuted the last attempt, and then rewrite this test to assert the bound instead of
    its absence. A name that reads as enforcement is exactly what shipped three times.
    """
    withdrawn = (
        "REQUEST_BUDGET_S",
        "_Deadline",
        "_statement_bound",
        "RequestBudgetSpent",
        "_cancelled_when_the_budget_runs_out",
        "_BOUNDED",
    )
    present = [name for name in withdrawn if hasattr(webhook, name)]
    assert not present, (
        "§5.1's REQUEST bound is recorded UNMET in webhook.py, and these "
        f"symbols claim otherwise: {present}. Either the "
        "bound was built and measured — in which case rewrite this test to assert it — "
        "or a fourth attempt is asserting what the first three could not."
    )


# --- the front door and `identity` must not drift ------------------------------


def test_identity_target_of_agrees_with_the_row_the_FRONT_DOOR_wrote(db):
    """🔴 TWO HAND-WRITTEN DERIVATIONS OF ONE FACT, AND THIS IS WHAT STOPS THEM DRIFTING.

    `route_of` reads the installation, repository, pull request and head SHA out of a
    payload and `handle` writes them into `reviews`. `identity.target_of` reads the same
    four out of the same payload, for a worker that must not import `fastapi` and
    `psycopg` to do it — so the parse exists twice on purpose, and CLAUDE.md's answer to
    duplication ("collapse it") is unavailable: the front door's copy lives behind a web
    server the worker has no reason to load.

    What is available is the repository's other rule — derive the fact two independent
    ways and throw on disagreement. This drives the REAL handler over HTTP, reads what it
    COMMITTED, and asserts the pure parser said the same thing. A change to either side
    that the other does not follow fails here.

    Placed in this file and not `test_identity.py` because the signing, seeding and
    settings machinery is here; copying it over would be the duplication this test is
    about, one level out.
    """
    from diffox.service.identity import target_of

    inst = 11_099
    _install(db, inst, "allowed")
    client = _client(db)
    payload = _pr(inst, action="opened", repo="acme/widgets", number=7, sha="ffff9999")
    _, response = _post(client, payload)
    assert response.status_code == 202

    stored = db.execute(
        "SELECT installation_id, repo, pr, head_sha FROM reviews "
        "WHERE installation_id = %s",
        (inst,),
    ).fetchone()
    assert stored is not None, "the front door queued no review to compare against"

    parsed = target_of("pull_request", payload)
    assert parsed is not None
    assert (parsed.installation_id, parsed.repo, parsed.pr, parsed.head_sha) == stored


# --------------------------------------------------------------- the installation loop
#
# 🔴 THESE EXIST BECAUSE THE PRODUCT COULD NOT ONBOARD ANYBODY AND EVERY DELIVERY WAS A
# GREEN 202. `remember_installation` and `forget_installation` were built earlier and
# called by nothing, and the allowlist — which refuses an installation with no row — sat
# in front of the only event that could have written one. Found on 2026-08-26 by reading
# the two deliveries GitHub had actually sent, an hour after the webhook went live.


def test_an_INSTALLATION_event_writes_the_row_the_allowlist_looks_for(db):
    """The circle, broken. Before this, the delivery that creates a customer was refused
    for the customer not existing."""
    payload = _installation(5001)
    # SIGNUP PINNED CLOSED, because this test is about the installations ROW and an open
    # gate queues the delivery for admission instead of settling it — a second variable
    # this test never meant to move (CLAUDE.md: a test isolates one variable).
    delivery, response = _post(_client(db, settings=_settings(open_signup=False)),
                               payload, event="installation")
    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == "installation_recorded"

    # Read from the PAYLOAD rather than retyped: a change to `_installation`'s defaults
    # would otherwise leave this asserting a coincidence.
    account = payload["installation"]["account"]
    row = _installation_row(db, 5001)
    assert row is not None, "the installation event still wrote nothing"
    assert row["account_login"] == account["login"]
    assert row["account_id"] == account["id"]


def test_a_NEW_installation_is_pending_so_the_cost_gate_still_holds(db):
    """Being remembered is not being allowed. §4.4's whole point is that an install is
    not an authorisation — a stranger installing us must not spend a cent."""
    _post(_client(db), _installation(5002), event="installation")
    assert _installation_row(db, 5002)["status"] == "pending"

    client = _client(db)
    delivery, response = _post(client, _pr(5002))
    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == "not_allowed"
    assert _reviews(db, 5002) == 0


def test_the_WHOLE_onboarding_sequence_ends_in_a_queued_review(db):
    """install → pending → operator allows → the next pull request queues. This is the
    path a paying customer walks, and nothing had ever walked it end to end."""
    _post(_client(db), _installation(5003), event="installation")
    assert _installation_row(db, 5003)["status"] == "pending"

    db.execute("UPDATE installations SET status = 'allowed' WHERE installation_id = %s",
               (5003,))
    # AND THE ACCOUNT STORES ITS OWN KEY (step 6 of the own-key program), the step before any review can run.
    _hold_a_key(db, 5003)

    delivery, response = _post(_client(db), _pr(5003))
    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == "pending", "the review was not queued"
    assert _reviews(db, 5003) == 1


def _a_sign_in(db, github_user_id: int, *, ended: bool = False) -> int:
    """A console sign-in of `github_user_id` whose accounts were read just now, as `api_store` keeps one; `ended` is one
    the person signed out of."""
    return db.execute(
        "INSERT INTO api_sessions (github_user_id, login, token, origin, created_at, expires_at, accounts_read_at, "
        "revoked_at, revoked_reason) VALUES (%s, %s, %s, 'https://console.example', now(), now() + interval '8 hours', "
        "now(), %s, %s) RETURNING family_id",
        (github_user_id, f"user{github_user_id}", None if ended else "gh-user-token",
         dt.datetime.now(dt.timezone.utc) if ended else None, "signed_out" if ended else None)).fetchone()[0]


def _accounts_read(db, family_id: int) -> bool:
    return db.execute("SELECT accounts_read_at IS NOT NULL FROM api_sessions WHERE family_id = %s",
                      (family_id,)).fetchone()[0]


@pytest.mark.parametrize("action", webhook.INSTALLATION_GAINED)
def test_an_account_gained_sends_the_installers_live_sign_ins_to_read_their_accounts_again(db, action):
    """GITHUB SENDS THE INSTALLER STRAIGHT TO THE NEW ACCOUNT'S HOME, and the list their console sign-in keeps was read
    before the account existed, so that home answered `404` until the next refresh, up to an access token's life later
    (found live on 2026-12-17). The delivery that says the account was gained sends every live sign-in of the person
    who did it (`sender`) to read its accounts again (`api_store.ask_accounts_again`)."""
    sender = _installation(5101)["sender"]["id"]
    if action != "created":
        _post(_client(db), _installation(5101), event="installation")
    mine, also_mine = _a_sign_in(db, sender), _a_sign_in(db, sender)
    ended, theirs = _a_sign_in(db, sender, ended=True), _a_sign_in(db, sender + 1)
    _post(_client(db), _installation(5101, action=action), event="installation")
    assert not _accounts_read(db, mine) and not _accounts_read(db, also_mine)
    assert _accounts_read(db, ended), "a sign-in that ended is left as it was"
    assert _accounts_read(db, theirs), "control: somebody else's sign-in keeps its list"


@pytest.mark.parametrize("event, action", [("installation", "deleted"), ("installation", "suspend"),
                                           ("installation_repositories", "added"),
                                           ("installation_repositories", "removed")])
def test_a_delivery_that_gains_the_person_no_account_leaves_their_list_alone(db, event, action):
    sender = _installation(5102)["sender"]["id"]
    _post(_client(db), _installation(5102), event="installation")
    mine = _a_sign_in(db, sender)
    _post(_client(db), _installation(5102, action=action, event_repos=action == "added"), event=event)
    assert _accounts_read(db, mine)


def test_a_sender_that_is_not_a_github_id_marks_nobody(db):
    """`type(...) is int`, the discipline every id this handler reads keeps: `true` is not user 1."""
    payload = _installation(5103)
    payload["sender"]["id"] = True
    mine = _a_sign_in(db, 1)
    _post(_client(db), payload, event="installation")
    assert _accounts_read(db, mine)
    assert _installation_row(db, 5103) is not None, "control: the delivery itself was recorded"


def test_UNINSTALLING_keeps_the_row_and_marks_it(db):
    """The row is the record of who this was, and `blocked` lives in it."""
    _post(_client(db), _installation(5004), event="installation")
    delivery, response = _post(_client(db), _installation(5004, action="deleted"),
                               event="installation")
    assert _delivery_row(db, delivery)["state"] == "installation_recorded"

    row = _installation_row(db, 5004)
    assert row is not None, "the row was deleted, taking `blocked` and `installed_at` too"
    assert row["uninstalled_at"] is not None


def test_a_BLOCKED_account_cannot_clear_itself_by_REINSTALLING(db):
    """🔴 THE SECURITY PROPERTY OF REACHING THIS BEFORE THE ALLOWLIST. Uninstalling and
    reinstalling needs no credentials. If it reset the row to `pending`, a blocked
    account would come back looking new and an operator working a list of pending
    installations would allow it.

    The property lives in `records.remember_installation`, which never writes `status`.
    This asserts it survives the path the front door now takes to get there.
    """
    _install(db, 5005, "blocked")
    _post(_client(db), _installation(5005, action="deleted"), event="installation")
    _post(_client(db), _installation(5005, action="created"), event="installation")

    row = _installation_row(db, 5005)
    assert row["status"] == "blocked", "reinstalling laundered a blocked account"
    assert row["uninstalled_at"] is None, "and the row still reads as uninstalled"


def test_SUSPENDING_ends_it_and_UNSUSPENDING_brings_it_back(db):
    """A suspended App mints no token, so the effect is a deletion. Unsuspending is the
    reinstall path and must clear the mark it set."""
    _post(_client(db), _installation(5006), event="installation")
    _post(_client(db), _installation(5006, action="suspend"), event="installation")
    assert _installation_row(db, 5006)["uninstalled_at"] is not None

    _post(_client(db), _installation(5006, action="unsuspend"), event="installation")
    assert _installation_row(db, 5006)["uninstalled_at"] is None


def test_a_REPOSITORY_change_refreshes_the_installation_and_does_not_end_it(db):
    """`installation_repositories` is the same customer adding a repo, not leaving."""
    _post(_client(db), _installation(5007), event="installation")
    delivery, _ = _post(_client(db),
                        _installation(5007, action="added", event_repos=True),
                        event="installation_repositories")
    assert _delivery_row(db, delivery)["state"] == "installation_recorded"
    assert _installation_row(db, 5007)["uninstalled_at"] is None


def test_a_RENAMED_account_is_followed(db):
    """A login is renamed on GitHub at any time, and a table holding the old one sends a
    human looking for an account that no longer answers to that name."""
    _post(_client(db), _installation(5008, login="before"), event="installation")
    _post(_client(db), _installation(5008, login="after", action="new_permissions_accepted"),
          event="installation")
    assert _installation_row(db, 5008)["account_login"] == "after"


def test_an_installation_event_naming_NO_ACCOUNT_writes_nothing(db):
    """`account_login` is NOT NULL. An installation we cannot name is one an operator
    could not act on even if it were stored — recorded, 202, and no row."""
    payload = _installation(5009)
    payload["installation"].pop("account")
    delivery, response = _post(_client(db), payload, event="installation")
    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == "unknown_installation"
    assert _installation_row(db, 5009) is None


def test_an_installation_id_of_TRUE_is_not_installation_number_ONE(db):
    """🔴 `bool` IS A SUBCLASS OF `int` IN PYTHON, so `isinstance(x, int)` accepts
    `True` and JSON `true` would have been read as installation 1 — writing a row
    against, or reading the allowlist status of, somebody else's account."""
    payload = _installation(1)
    payload["installation"]["id"] = True
    delivery, response = _post(_client(db), payload, event="installation")
    assert _delivery_row(db, delivery)["state"] == "unknown_installation"
    assert _installation_row(db, 1) is None


def test_the_ALLOWLIST_also_refuses_an_id_of_TRUE(db):
    """The same two characters, on the gate that decides whether to spend money."""
    _install(db, 1, "allowed")
    payload = _pr(1)
    payload["installation"]["id"] = True
    delivery, response = _post(_client(db), payload)
    assert _delivery_row(db, delivery)["state"] == "unknown_installation"
    assert _reviews(db, 1) == 0


def test_UNINSTALLING_something_we_never_KNEW_records_that_nothing_changed(db):
    """🔴 `installation_recorded` WOULD BE A LIE HERE. `forget_installation` answers
    whether a row was there to mark, and for an installation we never saw the answer is
    `False`: nothing changed. A delivery row claiming a record was applied while
    `installations` holds none is the defect class CLAUDE.md calls the most expensive in
    this repository — an empty result and a dead stage collapsing into one word.

    It sat inside the change written to close that same class one
    level up. `no_trigger` is the honest word: recorded, and nothing to do.
    """
    delivery, response = _post(_client(db), _installation(5010, action="deleted"),
                               event="installation")
    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == "no_trigger"
    assert _installation_row(db, 5010) is None, "an uninstall CREATED a row"


def test_uninstalling_one_we_DO_know_still_records_that_it_changed(db):
    """The other direction, or the test above would pass with the branch always taken."""
    _post(_client(db), _installation(5011), event="installation")
    delivery, _ = _post(_client(db), _installation(5011, action="deleted"),
                        event="installation")
    assert _delivery_row(db, delivery)["state"] == "installation_recorded"
    assert _installation_row(db, 5011)["uninstalled_at"] is not None


def _plan(db, installation_id, *, daily):
    with db.cursor() as cur:
        cur.execute("UPDATE installations SET daily_review_cap = %s "
                    "WHERE installation_id = %s", (daily, installation_id))


def test_THE_FRONT_DOOR_ASKS_THE_INSTALLATIONS_OWN_CEILING_NOT_THE_DEPLOYMENTS(db):
    """🔴 THE GATE THAT FIRES FIRST WAS STILL ON THE OLD NUMBER.

    `records.caps_for` shipped with a docstring saying "ONE DERIVATION FOR BOTH GATES …
    the resolution of NULL-against-default happens here and nowhere else", and only the
    WORKER gate was rewired. This one runs earlier, so an installation raised above the
    deployment default never reached the gate that would have allowed it: the panel
    showed 200, the operator believed it, and the customer stopped at 50.

    THE DEPLOYMENT DEFAULT IS THE SMALLER ONE HERE, deliberately. If the resolution were
    `min(...)`, or if the column were still ignored, this second delivery would be capped
    — and the assertion is that it is not. A test where the installation's number was the
    smaller one would pass under both readings.
    """
    inst = 11_200
    _install(db, inst, "allowed")
    _plan(db, inst, daily=5)
    client = _client(db, settings=_settings(daily_review_cap=1))
    _post(client, _pr(inst, action="opened", sha="aaaa0001"))
    assert _reviews(db, inst) == 1

    delivery, response = _post(client, _pr(inst, action="opened", sha="bbbb0002"))

    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] != webhook.STATE_CAPPED, (
        "the front door refused an installation that is on a bigger plan")
    assert _reviews(db, inst) == 2


def test_and_the_front_door_STILL_STOPS_at_the_installations_own_ceiling(db):
    """The other direction, and without it the test above passes on a gate that never
    fires. A ceiling that only ever raises the limit is not a ceiling — and this
    direction is the one that costs money: an installation lowered to 1 had up to
    `daily_review_cap` deliveries accepted, cloned and resolved before the worker
    refused them."""
    inst = 11_201
    _install(db, inst, "allowed")
    _plan(db, inst, daily=1)
    client = _client(db, settings=_settings(daily_review_cap=99))
    _post(client, _pr(inst, action="opened", sha="cccc0003"))
    assert _reviews(db, inst) == 1

    delivery, response = _post(client, _pr(inst, action="opened", sha="dddd0004"))

    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_CAPPED


def test_a_queued_delivery_carries_the_installation_the_front_door_resolved(db) -> None:
    """🔴 BİR OLGU, BİR KEZ TÜRETİLİR.

    `webhook.handle` `installation_id`'yi zaten çözüyor — üç yerde
    `_field(payload, "installation", "id")`. Kuyruğun onu bayt'lardan yeniden türetmesi
    ikinci bir türetme olurdu, ve `convert_from(body,'UTF8')::jsonb` geçersiz UTF-8 ya da
    geçersiz JSON'da FIRLATIR: bugün çalışan bir claim istisna olurdu. Adil pay kilidi bu
    sütunu okuyacak.
    """
    inst = 11_300
    _install(db, inst, "allowed")
    client = _client(db)

    _post(client, _pr(inst, action="opened", sha="aaaa1111"))

    with db.cursor() as cur:
        cur.execute("SELECT installation_id FROM webhook_deliveries "
                    "WHERE state = 'pending' ORDER BY received_at DESC LIMIT 1")
        assert cur.fetchone() == (inst,)


def test_a_FORGED_delivery_records_NOTHING_so_it_can_name_no_installation(db) -> None:
    """🔴 THE COLUMN THE FAIRNESS LOCK KEYS ON MUST NEVER COME FROM A PAYLOAD NOBODY HAS
    VERIFIED, AND THE ROUTE NOW ENFORCES THAT ONE DOOR EARLIER THAN IT USED TO.

    Before this task, a forged delivery was still INSERTed as `received` with
    `installation_id` left NULL — `_queue` only writes that column at promotion, after
    `verify_signature` and after the allowlist — so the payload's `installation` claim
    reached a real row but never reached the column. Now the route refuses the
    signature before a connection is even opened, so a forged delivery has no row at
    all: there is nothing left for its `installation` claim to name.

    WHAT WOULD STILL GO WRONG IF SOMEBODY "FIXED" THE NULL, for the caller that reaches
    `handle()` directly rather than through the route (`redecide`, a test): its own
    step 1 still runs before its own step 2 verifies anything, so moving the
    installation write to the INSERT would put an attacker-controlled number into the
    column `queue.claim_next_fairly` derives its advisory-lock key from. Today that
    value is unreachable because the walk reads only `pending` rows; it would stop
    being unreachable the moment anything else read the column. Verified in production
    2026-09-01: after the release, a promoted delivery carried 156694141 and seven
    settled non-promoted ones carried NULL.
    """
    inst = 11_400
    _install(db, inst, "allowed")
    client = _client(db)

    delivery, response = _post(client, _pr(inst), signature="sha256=" + "f" * 64)

    assert response.status_code == 401
    assert _delivery_row(db, delivery) is None


def test_a_delivery_the_front_door_PROMOTED_does_carry_one(db) -> None:
    """THE FLOOR UNDER THE TEST ABOVE, and without it that one passes against a front door
    that never writes `installation_id` at all — which is the column being dead rather
    than being written late. The two differ in exactly one thing: the signature.
    """
    inst = 11_401
    _install(db, inst, "allowed")
    client = _client(db)

    delivery, response = _post(client, _pr(inst, action="opened", sha="bbbb2222"))

    assert response.status_code == 202, response.text
    got = db.execute(
        "SELECT state, installation_id FROM webhook_deliveries WHERE delivery_id = %s",
        (delivery,),
    ).fetchone()
    assert got == (webhook.STATE_PENDING, inst), got


# ---- the merge (`pull_request.closed`) -------------------------------------------

def _closed(installation_id, *, number, sha, merged, at="2026-09-03T08:41:36Z",
            repository_id=None, default_branch="main", base_ref="main", head_ref="feat/x"):
    """A `pull_request.closed` payload as GitHub sends one: `merged`, `merged_at` and
    `closed_at` live under `pull_request` beside `number` and `head.sha`.

    THREE KEYWORD GROUPS THE DIARY READS, at the paths GitHub documents for the event:
    `repository.id` ONLY WHEN GIVEN (an allowed installation's merge would otherwise queue a
    `diary-pr` row in every existing merge test), `repository.default_branch`, and the
    `base.ref` / `head.ref` of the pull request. The defaults leave every older caller's
    payload meaning what it meant.

    🔴 VERIFIED AGAINST A REAL DELIVERY on 2026-11-01: the merged `pull_request.closed` this
    service stored as 65dd77f0-d57c-11f1-94dc-f7403e884660 carries every path written here,
    with these types — `repository.id` a number, `repository.default_branch`, `base.ref` and
    `head.ref` strings, `merged` a boolean, `merged_at`/`closed_at` strings — read back out of
    `webhook_deliveries.body` on the deployment box, types only."""
    payload = _pr(installation_id, action="closed", number=number, sha=sha)
    if repository_id is not None:
        payload["repository"]["id"] = repository_id
    payload["repository"]["default_branch"] = default_branch
    payload["pull_request"]["base"] = {"ref": base_ref}
    payload["pull_request"]["head"]["ref"] = head_ref
    payload["pull_request"]["merged"] = merged
    payload["pull_request"]["merged_at"] = at if merged else None
    payload["pull_request"]["closed_at"] = at
    return payload


def _stamps(db, installation_id, number):
    return db.execute(
        "SELECT merged_at, closed_at FROM reviews WHERE installation_id = %s AND pr = %s",
        (installation_id, number)).fetchone()


def test_a_merged_pull_request_stamps_every_review_it_had_and_keeps_the_first_stamp(db):
    """Step 3c: the front door writes `merged_at`/`closed_at` on the pull request's
    review rows from GitHub's own timestamps and settles the delivery `merge_recorded`.
    A second close — a redelivery, a reopen-and-close — cannot move a merge that
    happened: `coalesce` keeps the first stamp."""
    inst = 11_140
    _install(db, inst, "allowed")
    client = _client(db)
    _post(client, _pr(inst, action="opened", number=9, sha="feed0001"))
    assert _stamps(db, inst, 9) == (None, None), "open: nothing stamped yet"

    delivery, r = _post(client, _closed(inst, number=9, sha="feed0001", merged=True))
    assert r.status_code == 202
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_MERGE_RECORDED
    merged_at, closed_at = _stamps(db, inst, 9)
    assert merged_at.isoformat() == "2026-09-03T08:41:36+00:00" and closed_at == merged_at

    again, _ = _post(client, _closed(inst, number=9, sha="feed0001", merged=True,
                                     at="2026-09-04T00:00:00Z"))
    assert _delivery_row(db, again)["state"] == webhook.STATE_MERGE_RECORDED
    assert _stamps(db, inst, 9)[0].isoformat() == "2026-09-03T08:41:36+00:00"


def test_a_pull_request_closed_without_merging_is_closed_and_not_merged(db):
    inst = 11_141
    _install(db, inst, "allowed")
    client = _client(db)
    _post(client, _pr(inst, action="opened", number=3, sha="feed0002"))
    delivery, _ = _post(client, _closed(inst, number=3, sha="feed0002", merged=False))
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_MERGE_RECORDED
    merged_at, closed_at = _stamps(db, inst, 3)
    assert merged_at is None and closed_at.isoformat() == "2026-09-03T08:41:36+00:00"


def test_a_close_is_stamped_even_when_the_installation_is_over_its_daily_cap(db):
    """3c sits BEFORE the cap: a merge costs nothing, and settling it `capped` would lose
    the timestamp on exactly the busy days a customer looks at."""
    inst = 11_142
    _install(db, inst, "allowed")
    client = _client(db, settings=_settings(daily_review_cap=1))
    _post(client, _pr(inst, action="opened", number=5, sha="feed0003"))
    delivery, _ = _post(client, _closed(inst, number=5, sha="feed0003", merged=True))
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_MERGE_RECORDED
    assert _stamps(db, inst, 5)[0] is not None


def _finding(db, installation_id, number, *, file="merge/check.py", line=3):
    """One anchored finding on the review row the `opened` delivery created.

    NOT COMMITTED HERE: the handler commits this connection on its next call, which is when the
    finding becomes durable — and the file's fixture removes it with its review (`ON DELETE CASCADE`):
    a committed finding leaks into every fleet-wide count another test file asserts (`2 / 4` on the
    fleet page became `5 / 7` under the shuffled file order, on one release)."""
    rid = db.execute("SELECT review_id FROM reviews WHERE installation_id = %s AND pr = %s",
                     (installation_id, number)).fetchone()[0]
    db.execute("INSERT INTO findings (review_id, fingerprint, file, line, published) "
               "VALUES (%s, 'mergecheck01', %s, %s, true)", (rid, file, line))


def test_a_merge_with_findings_is_queued_for_the_merge_check_and_one_without_is_not(db):
    """3c stamps first and queues second: a merged pull request whose reviews anchored a
    finding becomes a `merge` delivery for a worker; one with nothing to judge is
    settled `merge_recorded` on the spot. A close without a merge never queues."""
    inst = 11_143
    _install(db, inst, "allowed")
    client = _client(db)
    _post(client, _pr(inst, action="opened", number=4, sha="feed0004"))
    _finding(db, inst, 4)
    delivery, _ = _post(client, _closed(inst, number=4, sha="feed0004", merged=True))
    row = _delivery_row(db, delivery)
    assert (row["state"], row["kind"]) == (webhook.STATE_PENDING, webhook.KIND_MERGE)
    assert _stamps(db, inst, 4)[0] is not None, "stamped before it was queued"

    _post(client, _pr(inst, action="opened", number=6, sha="feed0006"))
    bare, _ = _post(client, _closed(inst, number=6, sha="feed0006", merged=True))
    assert _delivery_row(db, bare)["state"] == webhook.STATE_MERGE_RECORDED

    _post(client, _pr(inst, action="opened", number=8, sha="feed0008"))
    _finding(db, inst, 8)
    closed, _ = _post(client, _closed(inst, number=8, sha="feed0008", merged=False))
    assert _delivery_row(db, closed)["state"] == webhook.STATE_MERGE_RECORDED


def test_a_blocked_installation_s_merge_is_stamped_but_never_read(db):
    """A read on a stranger's behalf is still spend: the stamp costs nothing and is
    written; the file reads are for allowed installations only."""
    inst = 11_144
    _install(db, inst, "allowed")
    client = _client(db)
    _post(client, _pr(inst, action="opened", number=2, sha="feed0009"))
    _finding(db, inst, 2)
    db.execute("UPDATE installations SET status = 'blocked' WHERE installation_id = %s", (inst,))
    delivery, _ = _post(client, _closed(inst, number=2, sha="feed0009", merged=True))
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_MERGE_RECORDED
    assert _stamps(db, inst, 2)[0] is not None


# ---- the gate says hello ------------------------------------------------------------

def _greet_row(db, installation_id):
    return db.execute("SELECT kind, state FROM webhook_deliveries WHERE delivery_id = %s",
                      (f"greet:{installation_id}",)).fetchone()


def test_a_pending_installation_s_first_pull_request_queues_ONE_greeting(db):
    """The refused delivery stays `not_allowed` (that is what `release_waiting` reviews
    later); beside it, one `greet` row per installation, however many pull requests wait."""
    inst = 11_150
    _install(db, inst, "pending")
    client = _client(db)
    first, _ = _post(client, _pr(inst, action="opened", number=1, sha="feed0101"))
    assert _delivery_row(db, first)["state"] == webhook.STATE_NOT_ALLOWED
    assert _greet_row(db, inst) == (webhook.KIND_GREET, webhook.STATE_PENDING)
    _post(client, _pr(inst, action="opened", number=2, sha="feed0102"))
    assert db.execute("SELECT count(*) FROM webhook_deliveries WHERE kind = %s AND installation_id = %s",
                      (webhook.KIND_GREET, inst)).fetchone()[0] == 1


def test_a_blocked_installation_and_a_draft_and_a_comment_queue_no_greeting(db):
    inst = 11_151
    _install(db, inst, "blocked")
    client = _client(db)
    _post(client, _pr(inst, action="opened", number=1, sha="feed0111"))
    assert _greet_row(db, inst) is None, "blocked was refused on purpose and is owed nothing"
    db.execute("UPDATE installations SET status = 'pending' WHERE installation_id = %s", (inst,))
    _post(client, _pr(inst, action="opened", number=2, sha="feed0112", draft=True))
    assert _greet_row(db, inst) is None, "a draft would not have been reviewed"
    _post(client, _comment(inst, body_text="lgtm"), event="issue_comment")
    assert _greet_row(db, inst) is None, "a comment is not the first pull request"
    _post(client, _pr(inst, action="opened", number=3, sha="feed0113"))
    assert _greet_row(db, inst) is not None, "the positive control"


def test_the_greeting_promises_a_review_only_to_what_the_router_would_review(db):
    """The greeting says "this pull request is queued and will be reviewed". Whether that
    is true is `route_of`'s answer and nobody else's: a dependency bot's version bump and
    an outside contributor's fork are both `pull_request` deliveries, opened and not
    drafts, and admission releases neither (`records.release_waiting` asks the same
    router). The rule here used to be that triple, written out by hand."""
    inst = 11_152
    _install(db, inst, "pending")
    client = _client(db)
    bump = _pr(inst, action="opened", number=1, sha="feed0121")
    bump["pull_request"]["user"] = {"login": "dependabot[bot]", "id": 49699333, "type": "Bot"}
    delivery, _ = _post(client, bump)
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_NOT_ALLOWED
    assert _greet_row(db, inst) is None, "a version bump is not going to be reviewed"
    _post(client, _pr(inst, action="opened", number=2, sha="feed0122",
                      head_repo="a-stranger/widgets", association="NONE"))
    assert _greet_row(db, inst) is None, "an outside contributor's fork is not either"
    _post(client, _pr(inst, action="opened", number=3, sha="feed0123"))
    assert _greet_row(db, inst) is not None, "the positive control"


def test_a_retarget_is_promised_no_review_by_the_greeting(db):
    """A retarget queues work that reviews nothing (`KIND_BASE_CHANGED`), so it is not "a pull
    request queued to be reviewed": the greeting asks `webhook.queues_a_review`, the same
    question admission asks before it releases a row as a review, and "queues anything" is
    not it."""
    inst = 11_929
    _install(db, inst, "pending")
    client = _client(db)
    delivery, _ = _post(client, _retarget(inst, sha="feed0141"))
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_NOT_ALLOWED
    assert _greet_row(db, inst) is None, "a retarget is not going to be reviewed"
    _post(client, _pr(inst, action="opened", number=8, sha="feed0142"))
    assert _greet_row(db, inst) is not None, "the positive control"


def test_a_mention_is_promised_no_review_by_the_greeting(db):
    """The other work that queues and is not a review: a mention queues a mention, and
    admission never releases one (`records.release_waiting` is `pull_request` only, and says
    why). So `webhook.queues_a_review` answers no for it too, and the greeting's "queued and
    will be reviewed" is no promise made to it."""
    inst = 11_930
    _install(db, inst, "pending")
    client = _client(db)
    delivery, _ = _post(client, _comment(inst, body_text=f"{OUR_MENTION} review please"),
                        event="issue_comment")
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_NOT_ALLOWED
    assert webhook.route_of(_comment(inst, body_text=f"{OUR_MENTION} review please"), "issue_comment",
                            our_mention=OUR_MENTION).kind == webhook.KIND_MENTION, \
        "control: allowed, this comment would queue a mention"
    assert _greet_row(db, inst) is None, "a mention is not going to be reviewed by an admission"
    _post(client, _pr(inst, action="opened", number=8, sha="feed0143"))
    assert _greet_row(db, inst) is not None, "the positive control"


def test_the_router_is_asked_about_a_greeting_only_for_a_pending_installation(db, monkeypatch):
    """A blocked installation is owed no greeting, so nothing about its delivery is the
    router's business: it settles `not_allowed` as it did before the greeting asked
    `route_of` anything. The first version of that change asked first and looked at the
    row second, so every refusal was routed and the answer thrown away. What is held
    here is the ORDER: a blocked installation's delivery is not routed at all."""
    inst = 11_153
    _install(db, inst, "blocked")
    client = _client(db)
    asked: list = []
    real = webhook.route_of

    def _recording(payload, event, *, our_mention):
        asked.append(event)
        return real(payload, event, our_mention=our_mention)

    monkeypatch.setattr(webhook, "route_of", _recording)
    delivery, response = _post(client, _pr(inst, action="opened", number=1, sha="feed0131"))
    assert response.status_code == 202
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_NOT_ALLOWED
    assert asked == [], "a blocked installation's delivery was routed"
    db.execute("UPDATE installations SET status = 'pending' WHERE installation_id = %s", (inst,))
    _post(client, _pr(inst, action="opened", number=2, sha="feed0132"))
    assert asked == ["pull_request"], "the positive control: a pending one IS asked, once"


# ---- a stranded row, decided again (`redecide`) -------------------------------------

def _strand(db, installation_id, payload, *, verified=True, age_seconds=31 * 60):
    """A `received` row the front door never finished: stored, verified bytes, older
    than the reconciler's grace — exactly the four rows found on the box on 2026-09-05.

    COMMITTED, AND THE COMMIT IS THE PREMISE. A stranded row is one the front door committed and never
    finished; it is the reconcile timer, on a connection of its own, that finds it. A later `_strand`
    in the same test commits everything written before it, so an unverified row is committed by its
    verified neighbour — which is exactly the pair that stranded six reconcile tests, and why the file's
    fixture removes by what is there afterwards and not by what a helper remembered.
    """
    delivery_id = _next("stranded")
    _seed_received(db, delivery_id, json.dumps(payload).encode(), age_seconds=age_seconds)
    if verified:
        db.execute("UPDATE webhook_deliveries SET signature_ok = true WHERE delivery_id = %s", (delivery_id,))
        db.commit()
    return delivery_id


def test_a_stranded_merge_event_is_decided_again_over_its_stored_bytes(db):
    """🔴 MEASURED ON THE BOX: a pull request merged while its review ran left its `closed`
    delivery in `received` — the front door's UPDATE waited on the worker's row lock and
    the statement timeout cancelled it. The scan reported it for two days; this is what
    the reconcile timer now does about it."""
    inst = 11_170
    _install(db, inst, "allowed")
    client = _client(db)
    _post(client, _pr(inst, action="opened", number=4, sha="feed0004"))
    assert _stamps(db, inst, 4) == (None, None)
    delivery = _strand(db, inst, _closed(inst, number=4, sha="feed0004", merged=True))
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_RECEIVED, "positive control: stranded"

    report = webhook.redecide_stranded(db, _settings(), our_bot_id=None)

    assert report == {"tried": 1, "decided": {webhook.STATE_MERGE_RECORDED: 1}, "left": 0}, report
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_MERGE_RECORDED
    merged_at, _closed_at = _stamps(db, inst, 4)
    assert merged_at is not None and merged_at.isoformat() == "2026-09-03T08:41:36+00:00"


def test_redecide_leaves_alone_what_it_must_not_decide(db):
    """Unverified bytes are not decided over (`signature_ok` is the record that they were
    signed by GitHub, and the signature itself is not stored); a fresh row is a delivery
    in progress, not a stranded one; and a row that is not `received` is somebody else's."""
    inst = 11_171
    _install(db, inst, "allowed")
    client = _client(db)
    _post(client, _pr(inst, action="opened", number=5, sha="feed0005"))
    unverified = _strand(db, inst, _closed(inst, number=5, sha="feed0005", merged=True), verified=False)
    fresh = _strand(db, inst, _closed(inst, number=5, sha="feed0005", merged=True), age_seconds=0)

    assert webhook.redecide(db, _settings(), delivery_id=unverified, our_bot_id=None) is None
    report = webhook.redecide_stranded(db, _settings(), our_bot_id=None)

    assert report["decided"] == {} and report["tried"] == 0, report
    assert _delivery_row(db, unverified)["state"] == webhook.STATE_RECEIVED
    assert _delivery_row(db, fresh)["state"] == webhook.STATE_RECEIVED, "younger than the grace: not tried"
    assert _stamps(db, inst, 5) == (None, None)
    assert webhook.redecide(db, _settings(), delivery_id="no-such-row", our_bot_id=None) is None


def _stalled_ids(db) -> set:
    """The deliveries the queue's first tab names as stalled (`metrics.queue_list`, over `reconcile.STRANDED_PREDICATE`)."""
    from diffox.service import metrics  # noqa: PLC0415

    return {row.delivery_id for row in metrics.queue_list(db, "attention", limit=10**6)[0] if row.stalled}


@pytest.mark.parametrize("older_state", [webhook.STATE_PENDING, "claimed", webhook.STATE_RECEIVED])
def test_recovery_selects_retryable_rows_before_limiting_the_batch(db, older_state):
    inst = 11_179
    _install(db, inst, "allowed")
    _post(_client(db), _pr(inst, action="opened", number=9, sha="feed0009"))
    payload = _closed(inst, number=9, sha="feed0009", merged=True)
    older = []
    for _ in range(3):
        delivery = _strand(db, inst, payload, verified=older_state != webhook.STATE_RECEIVED,
                           age_seconds=60 * 60)
        db.execute("UPDATE webhook_deliveries SET state = %s WHERE delivery_id = %s", (older_state, delivery))
        older.append(delivery)
    ready = _strand(db, inst, payload)
    before = _stalled_ids(db)
    assert set(older + [ready]) <= before, "the diagnostic scan must still show all unfinished states"

    report = webhook.redecide_stranded(db, _settings(), our_bot_id=None, limit=2)

    assert report == {"tried": 1, "decided": {webhook.STATE_MERGE_RECORDED: 1}, "left": 0}
    assert _delivery_row(db, ready)["state"] == webhook.STATE_MERGE_RECORDED
    after = _stalled_ids(db)
    assert set(older) <= after and ready not in after
    assert all(_delivery_row(db, delivery)["state"] == older_state for delivery in older)



def test_redecide_under_the_review_s_lock_times_out_records_why_and_leaves_the_row_for_the_next_tick(
        db, another_connection, monkeypatch):
    """The lock that stranded the four rows, reproduced: another connection holds the
    review row `FOR UPDATE` the way a running claim does. The statement ceiling cancels
    the UPDATE, the row stays `received` with the reason on it, and nothing is lost —
    the next hour's tick finds the row again."""
    inst = 11_172
    _install(db, inst, "allowed")
    client = _client(db)
    _post(client, _pr(inst, action="opened", number=6, sha="feed0006"))
    delivery = _strand(db, inst, _closed(inst, number=6, sha="feed0006", merged=True))
    monkeypatch.setattr(webhook, "STATEMENT_TIMEOUT_MS", 300)
    other = another_connection()
    other.execute(
        "SELECT review_id FROM reviews WHERE installation_id = %s AND pr = %s FOR UPDATE", (inst, 6))
    try:
        decision = webhook.redecide(db, _settings(), delivery_id=delivery, our_bot_id=None)
    finally:
        other.rollback()
    assert decision is None
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_RECEIVED
    why = db.execute("SELECT last_error FROM webhook_deliveries WHERE delivery_id = %s", (delivery,)).fetchone()[0]
    assert why.startswith("redecide: QueryCanceled (db_timeout)"), why
    # AND ONCE THE LOCK IS GONE, THE SAME ROW DECIDES: the row was left, not lost.
    monkeypatch.setattr(webhook, "STATEMENT_TIMEOUT_MS", 5_000)
    assert webhook.redecide(db, _settings(), delivery_id=delivery, our_bot_id=None).state == webhook.STATE_MERGE_RECORDED


def test_a_mention_IN_A_FINDINGS_THREAD_asks_for_a_review_and_a_plain_reply_does_not(db):
    """The decision: no reply grammar under a finding — a person who
    disagrees types `@diffoxai` where they stand, under the finding, and that is a
    review request; anything else typed there is recorded and not acted on."""
    inst = 11_777
    _install(db, inst, "allowed")
    client = _client(db, settings=_settings())
    asked, r = _post(client, _thread_comment(inst, body_text=f"{OUR_MENTION} bu null olamaz, bir daha bak"),
                     event="pull_request_review_comment")
    assert r.status_code == 202
    row = _delivery_row(db, asked)
    assert (row["state"], row["kind"]) == (webhook.STATE_PENDING, webhook.KIND_MENTION), dict(row)

    plain, _ = _post(client, _thread_comment(inst, body_text="bu null olamaz, üstte kontrol var"),
                     event="pull_request_review_comment")
    assert _delivery_row(db, plain)["state"] == webhook.STATE_NO_TRIGGER

    verdict, _ = _post(client, _thread_comment(inst, body_text="/fp abcdef"),
                       event="pull_request_review_comment")
    assert _delivery_row(db, verdict)["state"] == webhook.STATE_NO_TRIGGER, \
        "a verdict typed in a thread is recorded, not acted on — as before"

    edited = dict(_thread_comment(inst, body_text=f"{OUR_MENTION} again"), action="edited")
    edited_id, _ = _post(client, edited, event="pull_request_review_comment")
    assert _delivery_row(db, edited_id)["state"] == webhook.STATE_NO_TRIGGER

    ours, _ = _post(client, _thread_comment(inst, body_text=f"{OUR_MENTION} loop", user_type="Bot",
                                            sender_id=OUR_BOT_ID),
                    event="pull_request_review_comment")
    assert _delivery_row(db, ours)["state"] == webhook.STATE_BOT_LOOP, \
        "our own thread reply must never come back as a request — the loop guard keys on our id"

    other_bot, _ = _post(client, _thread_comment(inst, body_text=f"{OUR_MENTION} loop", user_type="Bot",
                                                 sender_id=OUR_BOT_ID + 1),
                         event="pull_request_review_comment")
    assert _delivery_row(db, other_bot)["state"] == webhook.STATE_PENDING, \
        "another bot's mention is a request, as it is in the conversation (§5.4)"


def test_a_mention_that_names_the_product_is_queued_as_its_own_kind_at_both_doors(db):
    """`kind` IS A COLUMN FOR EXACTLY THIS (`_Route`): what the front door decided with the handle in hand is
    what a worker reads. `@testbot ultra review` is `mention_ultra`; no `reviews` row is filed for either
    door's comment, because a comment's job resolves its commit at the worker."""
    inst = 11_778
    _install(db, inst, "allowed")
    client = _client(db, settings=_settings())
    asked, r = _post(client, _comment(inst, body_text=f"{OUR_MENTION} ultra review"), event="issue_comment")
    assert r.status_code == 202
    under, r = _post(client, _thread_comment(inst, body_text=f"{OUR_MENTION} ultra review"),
                     event="pull_request_review_comment")
    assert r.status_code == 202
    plain, r = _post(client, _comment(inst, body_text=f"{OUR_MENTION} review"), event="issue_comment")
    assert r.status_code == 202
    for delivery in (asked, under):
        row = _delivery_row(db, delivery)
        assert (row["state"], row["kind"]) == (webhook.STATE_PENDING, webhook.KIND_MENTION_ULTRA), dict(row)
    assert _delivery_row(db, plain)["kind"] == webhook.KIND_MENTION, "POSITIVE CONTROL: a plain mention is one"
    assert _reviews(db, inst) == 0


# ------------------------------------------------- the body, before the signature
#
# 🔴 AN UNAUTHENTICATED REQUEST OF ANY SIZE WAS BUFFERED WHOLE AND THEN COMMITTED AS A
# ROW BEFORE ITS SIGNATURE WAS CHECKED. `await request.body()` had no cap, uvicorn,
# starlette and h11 impose none, `serve._uvicorn_kwargs` sets none, and this repository
# carries no Caddy config — so anyone who can reach `/webhook` with a fresh
# `X-GitHub-Delivery` bought one durable `forged` row per request on the box that also
# holds production Postgres, at their own bandwidth, and a single large enough body
# OOM-kills the front door. Measured with a 64 MiB body and a bogus signature:
# `insert_body_bytes: 67108864`, two commits, then `401 forged`.
#
# THE CONNECTION IS FAKE ON PURPOSE, and it is the whole assertion: what these three
# tests say is that the DATABASE IS NEVER TOUCHED, and a real connection can only be
# asked what it holds afterwards — which cannot tell "never asked" from "asked and
# rolled back". A recorder answers the question directly.


class _Recorder:
    """A connection that records the statements it is handed and answers nothing.

    `rowcount = 1` and `fetchone() -> None` are what the accept path reads on the way
    past step 1; no test here gets that far on purpose, and a recorder that silently
    answered differently would make a 413 look like a refusal it is not.

    THE ALLOWLIST IS THE ONE ANSWER IT GIVES, because a test must satisfy every flag it
    is not testing. What these tests are about is the cap and the signature, and step 4
    would refuse an installation nobody recorded — so a reordering that put the allowlist
    in front of the signature would turn a 401 into a `not_allowed` 202 and read as
    though the signature gate had fired. That is the shape `CLAUDE.md`'s "runs without an
    Anthropic key" failure took.
    """

    def __init__(self):
        self.statements: list = []

    def execute(self, sql, params=None):
        statement = " ".join(sql.split())
        self.statements.append(statement)
        row = ("allowed",) if statement.startswith("SELECT status FROM installations") else None
        return type("C", (), {"rowcount": 1, "fetchone": lambda self: row})()

    def commit(self):
        self.statements.append("COMMIT")

    def rollback(self):
        self.statements.append("ROLLBACK")


def _inserts(recorder) -> list:
    return [s for s in recorder.statements if s.startswith("INSERT INTO webhook_deliveries")]


def _oversize_client():
    recorder = _Recorder()
    return recorder, _client(recorder)


def test_a_body_ONE_BYTE_over_the_limit_is_refused_BEFORE_THE_DATABASE_IS_TOUCHED():
    """413, and no row — the request never reaches step 1's INSERT.

    ONE BYTE OVER and not "much larger", because the assertion is about the boundary and
    a 64 MiB body would also pass against a 32 MiB cap. The signature is bogus, which is
    what an attacker's would be: the point is that the refusal happens before anything is
    written, not that a `forged` row is written more cheaply.
    """
    recorder, client = _oversize_client()
    response = client.post(
        "/webhook",
        content=b"A" * (webhook.MAX_BODY_BYTES + 1),
        headers={"X-GitHub-Delivery": _next("big"), "X-GitHub-Event": "pull_request",
                 "X-Hub-Signature-256": "sha256=" + "0" * 64},
    )

    assert response.status_code == 413, response.text
    assert _inserts(recorder) == [], (
        "an unsigned oversized body reached `webhook_deliveries`: the cap is behind the "
        "INSERT, which is the defect")
    assert recorder.statements == [], "the connection was opened at all for a body we refuse"


def test_a_CHUNKED_body_with_no_content_length_is_refused_TOO():
    """🔴 A `Content-Length` CHECK ALONE IS BYPASSABLE AND WOULD HAVE SHIPPED AS THE FIX.

    `Transfer-Encoding: chunked` carries no length to check, so a header-only guard reads
    "no declared size" and lets the whole body through. The counter has to run over the
    stream itself; the header is a fast path and never the gate.
    """
    recorder, client = _oversize_client()

    def _chunks():
        sent = 0
        while sent <= webhook.MAX_BODY_BYTES:
            block = b"B" * (1024 * 1024)
            sent += len(block)
            yield block

    response = client.post(
        "/webhook",
        content=_chunks(),
        headers={"X-GitHub-Delivery": _next("chunked"), "X-GitHub-Event": "pull_request",
                 "X-Hub-Signature-256": "sha256=" + "0" * 64},
    )

    assert "content-length" not in {k.lower() for k in response.request.headers}, (
        "httpx declared a length, so this test is not the chunked case it names")
    assert response.status_code == 413, response.text
    assert _inserts(recorder) == [], "a chunked oversized body reached the database"


def _drive_asgi(app, headers, chunks):
    """POST to `/webhook` through the ASGI interface, counting pulls on the RECEIVE
    CHANNEL.

    NOT `TestClient`, and that is the whole point of this helper. Reading the body IS
    pulling from the receive channel, and `TestClient` hides that channel — httpx has
    already consumed whatever it was given by the time the app runs, so a test driven
    through it can see the response and never see whether the body was read. Driving the
    app directly makes the one thing under test observable.

    Answers `(number of receive pulls, the response start message)`.
    """
    import asyncio  # noqa: PLC0415

    pulls = []
    sent = []
    pending = list(chunks)

    async def _receive():
        pulls.append(1)
        if pending:
            body = pending.pop(0)
            return {"type": "http.request", "body": body, "more_body": bool(pending)}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(message):
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "path": "/webhook", "raw_path": b"/webhook",
        "query_string": b"", "root_path": "", "scheme": "http",
        "server": ("testserver", 80), "client": ("testclient", 50000),
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }
    asyncio.run(app(scope, _receive, _send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    return len(pulls), start


def test_a_DECLARED_length_over_the_limit_is_refused_WITHOUT_READING_A_SINGLE_BYTE():
    """The fast path's own effect, and the assertion is the READ COUNT.

    🔴 THE FIRST VERSION OF THIS TEST ASSERTED 413 AND NO INSERT, WHICH IS NOT WHAT ITS
    NAME SAID. An implementation that buffered the whole declared body and only then
    checked the header would pass both of those — so the "before a single chunk is read"
    promise, which is the entire reason the header is looked at at all, was carried by the
    name and by nothing else. That is the search-standing-in-for-an-assertion shape
    `CLAUDE.md` names, and this repository's own review of this branch found it here.

    So the body arrives in chunks the test hands over one pull at a time, and what is
    asserted is that the route asked for NONE of them. Delete the header check and the
    stream counter takes over: the pulls become non-zero and this goes red.
    """
    recorder = _Recorder()
    app = create_app(_settings(), our_bot_id=OUR_BOT_ID, our_mention=OUR_MENTION,
                     connect=lambda: _factory(recorder))

    pulls, start = _drive_asgi(app, {
        "X-GitHub-Delivery": _next("declared"), "X-GitHub-Event": "pull_request",
        "X-Hub-Signature-256": "sha256=" + "0" * 64,
        "Content-Length": str(webhook.MAX_BODY_BYTES + 1),
    }, [b"x"])

    assert start["status"] == 413
    assert pulls == 0, (
        f"{pulls} chunk(s) were read off the receive channel before the refusal: a "
        "declared 500 MB is buffered whole, which is what the header check exists to stop")
    assert recorder.statements == []


def test_BOTH_INSTRUMENTS_ARE_LIVE_on_a_body_the_route_reads_and_records():
    """The positive control for BOTH zeros the tests above assert, on the same connection
    and the same driver they use.

    Neither zero is falsifiable on its own. A `_drive_asgi` that never wired the receive
    channel up would report zero pulls for every request, and a `_Recorder` that recorded
    nothing — or a `_factory` that never handed it over — would report an empty statement
    list for every request, INCLUDING the ones that certainly read a body and certainly
    wrote a row. So this drives a body under the cap through the same seam and asserts
    both instruments move.

    A BODY THE ROUTE READS AND ACCEPTS, and the signature has to be genuine now: Task 1
    put the signature check in front of the INSERT, so a forged body under the cap is
    refused exactly like one over it — neither writes a row any more, which is what
    `test_A_NORMAL_SIZED_FORGED_BODY_IS_401_AND_CAUSES_NO_INSERT` below asserts. A bogus
    signature can therefore no longer serve as this control; a genuine one from our own
    bot settles at the loop guard (step 3) after exactly one INSERT, which is the
    cheapest accept path this fake connection can run without a real `installations`
    table behind step 4's allowlist query.
    """
    recorder = _Recorder()
    app = create_app(_settings(), our_bot_id=OUR_BOT_ID, our_mention=OUR_MENTION,
                     connect=lambda: _factory(recorder))
    body = json.dumps(_comment(4242, user_type="Bot", sender_id=OUR_BOT_ID)).encode("utf-8")

    pulls, start = _drive_asgi(app, {
        "X-GitHub-Delivery": _next("normal"), "X-GitHub-Event": "issue_comment",
        "X-Hub-Signature-256": _sign(body),
        "Content-Length": str(len(body)),
    }, [body])

    assert start["status"] == 202, "a signed comment from our own bot settles at the loop guard"
    assert pulls > 0, "the receive channel is not wired up, so the zero above proves nothing"
    assert len(_inserts(recorder)) == 1, (
        "the recorder saw no INSERT for a body that certainly wrote one, so every "
        "`statements == []` above is a zero the instrument would report either way")


def test_A_NORMAL_SIZED_FORGED_BODY_IS_401_AND_CAUSES_NO_INSERT():
    """THE OLD PREMISE IS GONE. This used to be the positive control proving a body
    under the cap still reached the database even when its signature was bogus —
    without it, the two size-cap tests above would pass on a route that refuses
    everything, signed or not. Task 1 removed exactly that distinction: a forged body
    is now refused before the first statement regardless of its size, so "under the
    cap" and "over it" look identical to this recorder — both are zero statements.
    `test_BOTH_INSTRUMENTS_ARE_LIVE_on_a_body_the_route_reads_and_records` above is the
    control now, with a genuine signature, because a forged one can no longer prove the
    INSERT instrument works.
    """
    recorder, client = _oversize_client()
    _delivery, response = _post(client, _pr(4242), signature="sha256=" + "0" * 64)

    assert (response.status_code, response.json()["state"]) == (401, webhook.STATE_FORGED)
    assert _inserts(recorder) == [], (
        "a forged body under the cap reached `webhook_deliveries`: the signature check "
        "is supposed to run before the first statement, exactly like the size cap does")
    assert recorder.statements == [], "the connection was used at all for a body we refuse"


def test_the_limit_IS_GITHUBS_OWN_PAYLOAD_LIMIT_and_not_a_number_somebody_liked():
    """25 MB is GitHub's documented maximum webhook payload, so a body above it is not a
    delivery this service could ever have to accept. Asserted through the same arithmetic
    the constant is written with rather than as a magic integer, so a change of unit —
    MB for MiB, say — still reads here."""
    assert webhook.MAX_BODY_BYTES == 25 * 1024 * 1024


def _post_now(app, chunks, *, stall_after_first=None):
    """POST `chunks` to `/webhook` through the ASGI interface, inside the caller's event
    loop so several can be read AT ONCE, which `_drive_asgi` cannot do. With
    `stall_after_first` the second pull waits on it, so the first chunk is held as read
    until the test lets go; a stall that is never let go of ends after two seconds, so a
    route with no deadline answers late here instead of hanging the suite.
    Answers the response status.
    """
    import asyncio  # noqa: PLC0415

    sent = []
    pending = list(chunks)

    async def _receive():
        if stall_after_first is not None and len(pending) < len(chunks):
            stall_after_first.waiting.set()
            try:
                await asyncio.wait_for(stall_after_first.release.wait(), 2.0)
            except TimeoutError:
                pass
        if pending:
            body = pending.pop(0)
            return {"type": "http.request", "body": body, "more_body": bool(pending)}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(message):
        sent.append(message)

    headers = {"X-GitHub-Delivery": _next("at-once"), "X-GitHub-Event": "pull_request",
               "X-Hub-Signature-256": "sha256=" + "0" * 64}
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "path": "/webhook", "raw_path": b"/webhook",
        "query_string": b"", "root_path": "", "scheme": "http",
        "server": ("testserver", 80), "client": ("testclient", 50000),
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }

    async def _go():
        await app(scope, _receive, _send)
        return next(m for m in sent if m["type"] == "http.response.start")["status"]

    return _go()


class _Stall:
    def __init__(self):
        import asyncio  # noqa: PLC0415

        self.waiting = asyncio.Event()
        self.release = asyncio.Event()


def test_bodies_read_AT_ONCE_are_bounded_together_and_released_when_reading_stops(monkeypatch):
    """`MAX_BODY_BYTES` bounds one request and nothing bounded how many were read at
    once, so a hundred slow connections held 2.5 GB before any signature was checked.

    Every answer here is a 401 except the one refusal, because the signature is wrong on
    purpose: a 401 is the route having read the whole body, which is the positive control
    for the 503. The last request is the release: it fits only once the held body has
    left the count.
    """
    import asyncio  # noqa: PLC0415

    monkeypatch.setattr(webhook, "UNVERIFIED_BYTES_AT_ONCE", 1000)
    app = create_app(_settings(), our_bot_id=OUR_BOT_ID, our_mention=OUR_MENTION,
                     connect=lambda: _factory(_Recorder()))

    async def scenario():
        stall = _Stall()
        held = asyncio.ensure_future(_post_now(app, [b"a" * 600, b"a"], stall_after_first=stall))
        await stall.waiting.wait()
        over = await _post_now(app, [b"b" * 600])
        under = await _post_now(app, [b"c" * 300])
        stall.release.set()
        first = await held
        after = await _post_now(app, [b"d" * 900])
        return over, under, first, after

    over, under, first, after = asyncio.run(scenario())
    assert over == 503
    assert (under, first, after) == (401, 401, 401)


def test_a_body_that_stops_arriving_is_answered_and_its_bytes_released(monkeypatch):
    """A connection that sends one chunk and then nothing held its share of the count for
    as long as it stayed open. GitHub gives up on a delivery after ten seconds, so a body
    still arriving then is not one GitHub is waiting on."""
    import asyncio  # noqa: PLC0415

    monkeypatch.setattr(webhook, "UNVERIFIED_BYTES_AT_ONCE", 1000)
    monkeypatch.setattr(webhook, "BODY_READ_SECONDS", 0.1)
    app = create_app(_settings(), our_bot_id=OUR_BOT_ID, our_mention=OUR_MENTION,
                     connect=lambda: _factory(_Recorder()))

    async def scenario():
        stalled = await _post_now(app, [b"a" * 900, b"a"], stall_after_first=_Stall())
        after = await _post_now(app, [b"b" * 900])
        return stalled, after

    assert asyncio.run(scenario()) == (408, 401)


def test_the_STRANDED_ROWS_THIS_FILE_COMMITS_ARE_GONE_BY_THE_NEXT_TEST(db, another_connection):
    """The cleanup's own detector for the row that started it, in the file that causes the fault
    instead of six files away in `test_reconcile.py`, whose exact-dict assertions were what noticed.

    TWO HALVES, and the first is what keeps the second from being vacuous. `_strand` COMMITS, so its
    row is real to every other connection — assert that, or a cleanup that deletes nothing would read
    as a clean database. Then assert that no OTHER `_strand` row from this file is still there: every
    stranded test above this one runs before it (a shuffled file keeps its own order), so one whose
    row was not removed fails here.
    """
    inst = 11_173
    _install(db, inst, "allowed")
    delivery = _strand(db, inst, _closed(inst, number=7, sha="feed0007", merged=True))

    reader = another_connection()
    assert reader.execute(
        "SELECT count(*) FROM webhook_deliveries WHERE delivery_id = %s", (delivery,)
    ).fetchone()[0] == 1, "the commit is the premise: with no committed row, nothing needs cleaning"
    assert reader.execute(
        "SELECT count(*) FROM webhook_deliveries WHERE delivery_id LIKE %s AND delivery_id <> %s",
        ("stranded-%", delivery),
    ).fetchone()[0] == 0, (
        "a stranded test above left its committed row behind; `test_reconcile.py` reads "
        "rows like it as its own faults, which is six failures under a shuffled file order"
    )


# --------------------------------------------------------------------------- the gate
#
# IDS IN THEIR OWN RANGE, because the front door COMMITS. A row these tests write outlives
# the test, and a test that inserted 5101 uncommitted and expected the key free (the dial's,
# retired on 2026-11-06) failed nine times under one shuffle seed, green in file order. The
# memory this repository keeps of the same trap names the seed.


def _sender_row(conn, installation_id):
    return conn.execute("SELECT sender_id, sender_login FROM installations "
                        "WHERE installation_id = %s", (installation_id,)).fetchone()


def test_an_installation_records_WHO_installed_it(db):
    """`sender` is the human who clicked Install; the signup credit is keyed on them
    (`records.grant_signup_credit`), so a payload that carries them must not lose them."""
    _post(_client(db), _installation(5190001, login="gate-5190001", account_id=5190001),
          event="installation")
    assert _sender_row(db, 5190001) == (4242, "gate-5190001")


def test_with_signup_CLOSED_a_new_installation_is_recorded_and_nothing_is_queued(db):
    client = _client(db, settings=_settings(open_signup=False))
    delivery, _ = _post(client, _installation(5190002, login="gate-5190002", account_id=5190002),
                        event="installation")
    row = _delivery_row(db, delivery)
    assert (row["state"], row["kind"]) == (webhook.STATE_INSTALLATION_RECORDED, None)
    assert _installation_row(db, 5190002)["status"] == "pending"


def test_with_signup_OPEN_a_new_installation_is_queued_for_the_admit_job(db):
    """The front door still runs nothing and calls nobody: admission needs GitHub (the
    sender's account age) and a token, both of which are the worker's. The row stays
    `pending` until that job answers — an open door is not an open gate.

    `open_signup=True` IS SPELT OUT even though it is now the default, because what this
    test names is the OPEN case and a default that moves again must not quietly turn it
    into the other one."""
    client = _client(db, settings=_settings(open_signup=True))
    delivery, _ = _post(client, _installation(5190003, login="gate-5190003", account_id=5190003),
                        event="installation")
    row = _delivery_row(db, delivery)
    assert (row["state"], row["kind"]) == (webhook.STATE_PENDING, webhook.KIND_ADMIT)
    assert _installation_row(db, 5190003)["status"] == "pending"


def test_with_signup_OPEN_a_returning_BLOCKED_account_is_not_queued_for_admission(db):
    """`remember_installation` carries `blocked` onto the new id; the gate must read the
    row it wrote and not the payload, or a blocked account gets a second hearing."""
    _install(db, 5190004, "blocked")
    client = _client(db, settings=_settings(open_signup=True))
    _post(client, _installation(5190004, action="deleted", login="acct-5190004", account_id=5190004),
          event="installation")
    delivery, _ = _post(client, _installation(5190005, login="acct-5190004", account_id=5190004),
                        event="installation")
    assert _installation_row(db, 5190005)["status"] == "blocked"
    assert _delivery_row(db, delivery)["state"] == webhook.STATE_INSTALLATION_RECORDED
