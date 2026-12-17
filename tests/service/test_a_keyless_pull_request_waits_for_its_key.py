"""A pull request of an account with no Anthropic key of its own waits for the key, and is reviewed by itself once it is stored.

It was built behind `DIFFOX_KEY_REQUIRED` until a later cleanup deleted the flag, so all of this is simply how an
account with no key of its own is treated:

* THE FRONT DOOR HOLDS IT (`webhook._decide`, step 4b): an allowed account's review work settles `no_key` with its body kept,
  writes no `reviews` row, and queues ONE note job per pull request, ever (`records.queue_no_key_notice`). A draft, a label and
  a retarget are not review work and are neither held nor told; the hold comes before the daily cap.
* A WORKER SAYS IT (`handler._say_no_key`): the status row `d.no_key` in state `success`, with the key card as its Details, and
  the note once per pull request (`comment.post_notice`'s marker). No clone, no model, no `reviews` row. An account that stored
  its key before the job ran is told nothing.
* STORING THE KEY RELEASES IT (`records.release_onto_own_key` → `release_waiting`, which reads `no_key` beside `not_allowed`): one
  per pull request at its newest routable head; a pull request made a draft or closed while it waited is not released.
* THE WORKER IS THE BACKSTOP (`handler._refuse_if_capped`'s key arm): a key removed between the door and the run ends the
  review `no_key` with no clone, no engine and no `llm_calls` row, whatever the account's ledger says — an unmetered one
  included (the map's R1).
* THE WAITING LIST'S GREETING ends on the key (`p.hello_key`).

The positive control of each case is the same account storing a key: its delivery is queued and reviewed.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import hmac
import json

import pytest

pytest.importorskip("psycopg", reason="the `service` extra is not installed")
pytest.importorskip("anthropic")

from diffox.comment import i18n  # noqa: E402 - after the importorskip, on purpose
from diffox.service import comment as comment_mod  # noqa: E402
from diffox.service import deliveries, handler, records, webhook  # noqa: E402
from diffox.service.identity import ReviewTarget  # noqa: E402
from diffox.service.settings import Settings  # noqa: E402
from diffox.service.states import (KIND_NO_KEY_NOTICE, STATE_CAPPED, STATE_NO_KEY, STATE_NO_TRIGGER,  # noqa: E402
                                   STATE_NOT_ALLOWED, STATE_PENDING)
from tests.service import test_handler as _h  # noqa: E402
from tests.service import test_work_on_an_own_key_is_free as _free  # noqa: E402
from tests.service.proto_seed import Uncommitted  # noqa: E402

#: `test_handler`'s database fixture, resolved through the package conftest.
seeded = _h.seeded
pytestmark = pytest.mark.usefixtures("_database_gate")

SECRET = "keyless-door"
MENTION = "@keybot"
#: This file's own installations: a block no other test file names.
DOOR, KEYED, CAPPED, RELEASED, MENTIONED = 96_401, 96_402, 96_403, 96_404, 96_405
#: When the held deliveries arrived, one second apart, so "the newest" is a fact and not a tie in one transaction's `now()`.
T0 = dt.datetime(2026, 11, 27, 9, 0, tzinfo=dt.timezone.utc)


def _door(**over) -> Settings:
    return Settings(database_url="postgresql://unused/unused", webhook_secret=SECRET, app_id="1", **over)


def _pr(iid: int, *, action="opened", number=7, sha="0123456789abcdef", draft=False, repo="acme/widgets") -> dict:
    return {"action": action, "installation": {"id": iid}, "repository": {"full_name": repo},
            "pull_request": {"number": number, "draft": draft, "head": {"sha": sha, "repo": {"full_name": repo}}},
            "sender": {"id": 4242, "login": "a-human"}}


def _mention(iid: int, *, number=7, repo="acme/widgets") -> dict:
    return {"action": "created", "installation": {"id": iid}, "repository": {"full_name": repo},
            "issue": {"number": number, "pull_request": {"url": "https://example.invalid"}},
            "comment": {"id": 1, "body": f"{MENTION} review", "user": {"type": "User"}, "author_association": "OWNER"},
            "sender": {"id": 4242, "login": "someone"}}


def _deliver(db, payload: dict, *, settings: Settings, guid: str, event="pull_request", at: "float | None" = None):
    """One signed delivery through the real front door, its commits withheld so the fixture's rollback takes it back.
    `at` is its arrival in seconds after `T0`."""
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    decision = webhook.handle(Uncommitted(db), settings, delivery_id=guid, event=event, signature=signature, body=body,
                              our_bot_id=1, our_mention=MENTION)
    if at is not None:
        db.execute("UPDATE webhook_deliveries SET received_at = %s WHERE delivery_id = %s",
                   (T0 + dt.timedelta(seconds=at), guid))
    return decision


def _allowed(db, iid: int) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, %s, 'allowed')",
               (iid, f"acct-{iid}"))


def _state(db, guid: str) -> str:
    return db.execute("SELECT state FROM webhook_deliveries WHERE delivery_id = %s", (guid,)).fetchone()[0]


def _notes(db, iid: int) -> list:
    """`(delivery_id, kind, state, body)` of the installation's note jobs."""
    return db.execute("SELECT delivery_id, kind, state, body FROM webhook_deliveries WHERE delivery_id LIKE %s "
                      "ORDER BY delivery_id", (f"no_key:{iid}:%",)).fetchall()


def _reviews(db, iid: int) -> int:
    return db.execute("SELECT count(*) FROM reviews WHERE installation_id = %s", (iid,)).fetchone()[0]


# --- the front door holds it ------------------------------------------------------------------------------------------

def test_the_door_holds_a_keyless_accounts_pull_request_and_queues_one_note(db):
    _allowed(db, DOOR)
    settings = _door()
    first = _deliver(db, _pr(DOOR, sha="1111aaaa"), settings=settings, guid="keyless-1")
    second = _deliver(db, _pr(DOOR, action="synchronize", sha="2222bbbb"), settings=settings, guid="keyless-2")
    assert (first.state, second.state) == (STATE_NO_KEY, STATE_NO_KEY)
    assert (_state(db, "keyless-1"), _state(db, "keyless-2")) == (STATE_NO_KEY, STATE_NO_KEY)
    assert _reviews(db, DOOR) == 0, "a held pull request is not work accepted"
    notes = _notes(db, DOOR)
    assert [(n[0], n[1], n[2]) for n in notes] == [(f"no_key:{DOOR}:acme/widgets:7", KIND_NO_KEY_NOTICE, STATE_PENDING)]
    assert json.loads(bytes(notes[0][3]))["pull_request"]["head"]["sha"] == "1111aaaa", "the first held head is told"
    kept = db.execute("SELECT body FROM webhook_deliveries WHERE delivery_id = 'keyless-2'").fetchone()[0]
    assert json.loads(bytes(kept))["action"] == "synchronize", "the held body is kept whole"
    assert db.execute("SELECT installation_id FROM webhook_deliveries WHERE delivery_id = 'keyless-1'").fetchone()[0] \
        == DOOR, "the held row names its installation, which the hourly release reads"


def test_an_account_that_stores_its_key_is_not_held(db):
    _allowed(db, KEYED)
    _free._hold_a_key(db, KEYED)
    assert _deliver(db, _pr(KEYED), settings=_door(), guid="keyed-1").state == STATE_PENDING
    assert _reviews(db, KEYED) == 1 and _notes(db, KEYED) == []


def test_what_is_not_review_work_is_neither_held_nor_told(db):
    """A draft queues no review at any key, so it is not held and no note is queued for it: the door's `route.queue`."""
    _allowed(db, DOOR)
    decision = _deliver(db, _pr(DOOR, draft=True), settings=_door(), guid="keyless-draft")
    assert decision.state == STATE_NO_TRIGGER and _notes(db, DOOR) == []
    # THE CONTROL: the same pull request out of draft is held and told.
    assert _deliver(db, _pr(DOOR, action="ready_for_review"), settings=_door(),
                    guid="keyless-ready").state == STATE_NO_KEY
    assert len(_notes(db, DOOR)) == 1


def test_a_retarget_is_not_review_work_and_is_neither_held_nor_told(db):
    """A retarget reviews nothing (`KIND_BASE_CHANGED`): it is queued as before, with no key too."""
    _allowed(db, DOOR)
    retarget = _pr(DOOR, action="edited")
    retarget["pull_request"]["base"] = {"ref": "release"}
    retarget["changes"] = {"base": {"ref": {"from": "main"}, "sha": {"from": "0" * 40}}}
    assert _deliver(db, retarget, settings=_door(), guid="keyless-retarget").state == STATE_PENDING
    assert _notes(db, DOOR) == [] and _reviews(db, DOOR) == 0


def test_a_mention_is_held_too_and_names_its_pull_request(db):
    _allowed(db, MENTIONED)
    decision = _deliver(db, _mention(MENTIONED), settings=_door(), guid="keyless-mention",
                        event="issue_comment")
    assert decision.state == STATE_NO_KEY
    assert [n[0] for n in _notes(db, MENTIONED)] == [f"no_key:{MENTIONED}:acme/widgets:7"]


@pytest.mark.parametrize("key", [False, True], ids=["no key stored", "key stored"])
def test_the_key_is_asked_before_the_daily_cap(db, key):
    """A capped day must not tell a keyless account "the cap opens again tomorrow": nothing would be reviewed then either.
    The control is the same capped day for an account that stores a key: the cap answers."""
    _allowed(db, CAPPED)
    if key:
        _free._hold_a_key(db, CAPPED)
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
               "VALUES ('keyless-capped-today', %s, 'acme/widgets', 1, 'c0ffee', '{}'::jsonb)", (CAPPED,))
    decision = _deliver(db, _pr(CAPPED), settings=_door(daily_review_cap=1), guid="keyless-capped")
    assert decision.state == (STATE_CAPPED if key else STATE_NO_KEY)


# --- a worker says it, once ---------------------------------------------------------------------------------------------

class _Tokens:
    def get(self, installation_id):
        return type("T", (), {"token": f"ghs_for_{installation_id}"})()


def _wire(monkeypatch):
    said: list = []
    monkeypatch.setattr(handler, "_deps", lambda: {"settings": _h._Settings(), "key": "k",
                                                   "tokens": _Tokens()})
    monkeypatch.setattr(handler, "_our_mention", lambda deps: "@diffox-ai")
    monkeypatch.setattr(handler, "resolved", lambda t, **_: dataclasses.replace(t, head_sha=t.head_sha or "f" * 40))
    monkeypatch.setattr(handler, "post_status",
                        lambda target, *, token, description, state="success", target_url=None:
                        said.append(("status", state, description, target_url)))
    monkeypatch.setattr(handler, "post_refusal_notice",
                        lambda target, *, token, kind, body: said.append(("notice", kind, body)) or 1)
    monkeypatch.setattr(handler, "review", lambda *a, **k: pytest.fail("a note job reached review()"))
    return said


def _keyless(conn, *, lang="tr") -> None:
    conn.execute("INSERT INTO installations (installation_id, account_login, status, lang) VALUES (7, 'acme', 'allowed', %s) "
                 "ON CONFLICT (installation_id) DO UPDATE SET status = 'allowed', lang = EXCLUDED.lang, uninstalled_at = NULL",
                 (lang,))


def test_the_note_job_writes_a_success_row_and_the_note_with_the_key_card(seeded, monkeypatch):  # noqa: F811
    said = _wire(monkeypatch)
    _keyless(seeded)
    reviews_before = _reviews(seeded, 7)
    assert handler.review_delivery(seeded, _h._Delivery(kind=KIND_NO_KEY_NOTICE)) is None
    key_url = handler.key_url_for(_h._Settings().public_url, 7)
    assert [e[0] for e in said] == ["status", "notice"], said
    assert said[0][1:] == ("success", i18n.t("d.no_key", "tr"), key_url), "never a failure, and the key card is its Details"
    assert said[1][1] == "no_key"
    assert i18n.t("n.no_key_title", "tr") in said[1][2] and key_url.replace("&", "&amp;") in said[1][2]
    assert _reviews(seeded, 7) == reviews_before, "a note is not work accepted"


def test_the_note_job_says_nothing_to_an_account_that_stored_its_key_meanwhile(seeded, monkeypatch):  # noqa: F811
    said = _wire(monkeypatch)
    _keyless(seeded)
    _free._hold_a_key(seeded, 7)
    assert handler.review_delivery(seeded, _h._Delivery(kind=KIND_NO_KEY_NOTICE)) is None
    assert said == []


def test_the_note_is_posted_once_per_pull_request(seeded, monkeypatch):  # noqa: F811
    """THROUGH THE REAL `comment.post_notice` over a GitHub that keeps what it was given: the second job finds the note's marker
    in the thread and posts no second comment; only the commit's row is written again."""
    _wire(monkeypatch)
    monkeypatch.setattr(handler, "post_refusal_notice", comment_mod.post_notice)
    monkeypatch.setattr(handler, "post_status", lambda *a, **k: None)
    thread: list = []
    posts: list = []

    def _github(method, path, *, token=None, body=None, accept=None):
        if method == "GET" and "/issues/12/comments" in path:
            return 200, {"items": list(thread)} if "page=1" in path else {"items": []}
        if method == "POST" and path.endswith("/issues/12/comments"):
            posts.append(body["body"])
            thread.append({"id": len(thread) + 1, "body": body["body"]})
            return 201, {"id": len(thread)}
        raise AssertionError((method, path))

    monkeypatch.setattr("diffox.service.github.request", _github)
    _keyless(seeded)
    for _ in range(2):
        handler.review_delivery(seeded, _h._Delivery(kind=KIND_NO_KEY_NOTICE))
    assert len(posts) == 1, posts
    assert comment_mod.notice_marker("no_key") in posts[0]


def test_one_note_job_per_pull_request_ever(db):
    _allowed(db, DOOR)
    for n in range(3):
        records.queue_no_key_notice(db, DOOR, event="pull_request", body=b"{}", action="synchronize", repo="acme/widgets",
                                    pr=7, kind=KIND_NO_KEY_NOTICE, state=STATE_PENDING)
    records.queue_no_key_notice(db, DOOR, event="pull_request", body=b"{}", action="opened", repo="acme/widgets", pr=8,
                                kind=KIND_NO_KEY_NOTICE, state=STATE_PENDING)
    assert [n[0] for n in _notes(db, DOOR)] == [f"no_key:{DOOR}:acme/widgets:7", f"no_key:{DOOR}:acme/widgets:8"]


# --- storing the key releases it ----------------------------------------------------------------------------------------

def test_storing_the_key_releases_the_newest_head_and_not_a_draft_or_a_closed_pull_request(db, capsys):
    _allowed(db, RELEASED)
    on = _door()
    # #1: opened, then a newer push — the newer is released, the older stays held.
    _deliver(db, _pr(RELEASED, number=1, sha="a1" * 8), settings=on, guid="rel-1-opened", at=1)
    _deliver(db, _pr(RELEASED, number=1, action="synchronize", sha="a2" * 8), settings=on, guid="rel-1-push", at=2)
    # #2: opened, pushed, then made a draft while it waited — not released, and neither held head is settled.
    _deliver(db, _pr(RELEASED, number=2, sha="b1" * 8), settings=on, guid="rel-2-opened", at=3)
    _deliver(db, _pr(RELEASED, number=2, action="synchronize", sha="b2" * 8), settings=on, guid="rel-2-push", at=3.5)
    _deliver(db, _pr(RELEASED, number=2, action="converted_to_draft", sha="b2" * 8, draft=True), settings=on,
             guid="rel-2-draft", at=4)
    # #3: opened, then closed while it waited — not released.
    _deliver(db, _pr(RELEASED, number=3, sha="c1" * 8), settings=on, guid="rel-3-opened", at=5)
    _deliver(db, _pr(RELEASED, number=3, action="closed", sha="c1" * 8), settings=on, guid="rel-3-closed", at=6)
    held = ("rel-1-opened", "rel-1-push", "rel-2-opened", "rel-2-push", "rel-3-opened")
    assert {_state(db, g) for g in held} == {STATE_NO_KEY}, "fixture: all five held at the door"
    assert records.held_back(db, RELEASED) == records.HELD_NO_KEY, "fixture: no key stored yet"

    _free._hold_a_key(db, RELEASED)
    assert records.release_onto_own_key(db, RELEASED) == 1
    assert _state(db, "rel-1-push") == STATE_PENDING, "the newest head of the open pull request is released"
    # THE OLDER HEAD IT SUPERSEDES IS SETTLED, and the draft's and the closed one's stay held.
    assert _state(db, "rel-1-opened") == STATE_NO_TRIGGER, "an older head left held is released by the next call"
    assert [_state(db, g) for g in ("rel-2-opened", "rel-2-push", "rel-3-opened")] == [STATE_NO_KEY] * 3, \
        "a pull request held for its draft keeps every row it had"
    err = capsys.readouterr().err
    assert "held 2 of 3 owed pull request(s)" in err and "settled 1 older held head(s)" in err
    assert records.release_onto_own_key(db, RELEASED) == 0, "a second key save released an older commit"
    assert _state(db, "rel-1-opened") == STATE_NO_TRIGGER


def test_an_admission_settles_the_older_waiting_heads_too(db):
    """THE SAME RULE FOR THE ALLOWLIST'S WAITING ROWS (`not_allowed`): an account that pushed twice while it waited is
    reviewed at its newest head when it is let through, and a later release (a payment, a key) finds no older head to
    queue. `release_waiting` is one function for both held states."""
    iid = 96_406
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'waiting', 'pending')",
               (iid,))
    door = _door()
    _deliver(db, _pr(iid, number=4, sha="d1" * 8), settings=door, guid="wait-opened", at=1)
    _deliver(db, _pr(iid, number=4, action="synchronize", sha="d2" * 8), settings=door, guid="wait-push", at=2)
    assert {_state(db, g) for g in ("wait-opened", "wait-push")} == {STATE_NOT_ALLOWED}, "fixture: both waited"
    _free._hold_a_key(db, iid)
    records.set_status(db, iid, "allowed")
    assert (_state(db, "wait-push"), _state(db, "wait-opened")) == (STATE_PENDING, STATE_NO_TRIGGER)
    assert records.release_waiting(db, iid) == 0, "a later release queued the older head"


def test_the_hourly_release_frees_a_hold_written_after_the_key_s_save_and_keeps_a_keyless_one(db):
    """A KEY'S SAVE RELEASES WHAT WAITED ITSELF (`records.release_onto_own_key`), and the hourly errand
    (`records.release_what_the_key_held`) is the backstop for a hold the save could not see: the door asked the gate, found
    no key and wrote `no_key` while the key was being saved. Drawn here as a key stored with no release beside it. The
    account that still stores no key keeps what waited — the errand asks the one gate."""
    keyed, keyless = 93_951, 93_952
    for iid in (keyed, keyless):
        _allowed(db, iid)
        _deliver(db, _pr(iid, sha="f1" * 8), settings=_door(), guid=f"late-{iid}", at=1)
        assert _state(db, f"late-{iid}") == STATE_NO_KEY, "fixture: held at the door"
    assert records.release_what_the_key_held(db) == 0, "nobody stores a key yet: nothing is released"
    _free._hold_a_key(db, keyed)
    assert records.release_what_the_key_held(db) == 1
    assert (_state(db, f"late-{keyed}"), _state(db, f"late-{keyless}")) == (STATE_PENDING, STATE_NO_KEY)


def test_the_hourly_release_asks_only_accounts_that_hold_a_row_now(db, monkeypatch):
    """`release_waiting` reads every held row of the table, so the hourly release asks it only of an account
    with a row held for the key now — not of one told before whose rows were released or settled."""
    told, holding = 96_407, 96_408
    for iid in (told, holding):
        _allowed(db, iid)
        _deliver(db, _pr(iid, sha="e1" * 8), settings=_door(), guid=f"hourly-{iid}", at=1)
        _free._hold_a_key(db, iid)
    db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE delivery_id = %s", (f"hourly-{told}",))
    asked: list = []
    monkeypatch.setattr(records, "release_waiting", lambda conn, iid: asked.append(iid) or 0)
    records.release_what_the_key_held(db)
    assert holding in asked and told not in asked, asked


def test_a_hold_lapses_after_the_bodies_window_and_its_body_is_then_forgotten(db, capsys):
    """`no_key` is not a forgettable state, so a held pull request's title and description stayed as GitHub
    sent them for as long as its account stored no key. The hourly errand lapses a hold older than `BODY_KEPT_DAYS` to
    `no_trigger` and says how many, the body sweep then forgets it, and a younger one stays held whole for a key's save."""
    iid = 96_409
    _allowed(db, iid)
    on = _door()
    _deliver(db, _pr(iid, number=1, sha="e1" * 8), settings=on, guid="lapse-old")
    _deliver(db, _pr(iid, number=2, sha="e2" * 8), settings=on, guid="lapse-young")
    for guid, days in (("lapse-old", records.BODY_KEPT_DAYS + 1), ("lapse-young", records.BODY_KEPT_DAYS - 1)):
        db.execute("UPDATE webhook_deliveries SET received_at = now() - make_interval(days => %s) WHERE delivery_id = %s",
                   (days, guid))
    assert {_state(db, g) for g in ("lapse-old", "lapse-young")} == {STATE_NO_KEY}, "fixture: both held at the door"
    assert records.forget_old_bodies(db) >= 0 and _forgotten(db, "lapse-old") is False, "fixture: a hold is never forgotten"

    capsys.readouterr()
    assert deliveries._key_held_errand(db) == 0, "no key is stored: the errand releases nothing"
    assert "diffox: held for a key, lapsed: " in capsys.readouterr().out
    assert (_state(db, "lapse-old"), _state(db, "lapse-young")) == (STATE_NO_TRIGGER, STATE_NO_KEY)
    records.forget_old_bodies(db)
    assert (_forgotten(db, "lapse-old"), _forgotten(db, "lapse-young")) == (True, False)
    _free._hold_a_key(db, iid)
    assert records.release_onto_own_key(db, iid) == 1
    assert (_state(db, "lapse-old"), _state(db, "lapse-young")) == (STATE_NO_TRIGGER, STATE_PENDING)


def _forgotten(db, guid: str) -> bool:
    return db.execute("SELECT body_forgotten_at IS NOT NULL FROM webhook_deliveries WHERE delivery_id = %s",
                      (guid,)).fetchone()[0]


# --- the worker's backstop ---------------------------------------------------------------------------------------------

def _review_on(seeded, tmp_path, monkeypatch, *, own_key_for=_free._own):  # noqa: F811
    """A review through the handler with the account's key as each test stored it (`keyed=False`: `_h._review` stores none
    of its own here)."""
    started, order, statuses, notes = [], [], [], []
    _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE, anthropic_api_key="sk-ant-operator",
               settings=_h._Settings(), own_key_for=own_key_for, keyed=False,
               run_override=_free._engines(tmp_path, started, order=order),
               status=lambda target, **said: statuses.append(said),
               notice=lambda target, *, token, kind, body: notes.append((kind, body)) or 1)
    return started, order, statuses, notes


def _llm_calls(conn) -> int:
    return conn.execute("SELECT count(*) FROM llm_calls WHERE review_id IN "
                        "(SELECT review_id FROM reviews WHERE installation_id = 7)").fetchone()[0]


@pytest.mark.parametrize("ledger", ["unmetered", "empty", "funded"])
def test_a_keyless_review_spends_nothing_whatever_its_balance(seeded, tmp_path, monkeypatch, ledger):  # noqa: F811
    """UNMETERED IS THE CASE THE GATE'S ORDER WAS FOR (the map's R1): no ledger row read as "not metered" once let a keyless
    account through on the operator's key. The positive control is `test_an_account_with_its_key_is_reviewed_on_it`."""
    _free._allowed(seeded)
    if ledger == "empty":
        seeded.execute("INSERT INTO balance_events (installation_id, amount_usd, kind) VALUES (7, 1, 'credit'), "
                       "(7, -1, 'review')")
    elif ledger == "funded":
        _free._credit(seeded, "5.00")
    balance = _h._balance(seeded)
    started, order, statuses, notes = _review_on(seeded, tmp_path, monkeypatch, own_key_for=_free._none)
    assert "clone" not in order and started == [], (order, started)
    assert _h._settled(seeded) == "no_key"
    assert _llm_calls(seeded) == 0 and _h._balance(seeded) == balance, "a keyless account spent something"
    assert statuses[-1]["state"] == "success" and statuses[-1]["description"] == i18n.t("d.no_key", "en")
    assert statuses[-1]["target_url"].endswith("?tab=settings&view=key")
    assert [kind for kind, _ in notes] == ["no_key"]


def test_a_pull_request_the_worker_refused_for_the_key_is_released_by_its_save(seeded, tmp_path, monkeypatch):  # noqa: F811
    """THE NOTE SAYS A KEY'S SAVE REVIEWS THE PULL REQUEST BY ITSELF, and a delivery the worker refused —
    its key removed after the door — ended `done`, where no release reads. It is held now, as the
    door holds its own (`records.hold_for_key`), and the save releases it. `queue.release` keeping the hold is
    `test_queue`'s."""
    _free._allowed(seeded)
    seeded.execute("INSERT INTO webhook_deliveries (delivery_id, event, action, body, signature_ok, state, attempts, "
                   "installation_id, kind, claimed_by, claimed_at) VALUES ('d1', 'pull_request', 'opened', %s, true, "
                   "'claimed', 1, %s, 'review', 'w1', now())",
                   (json.dumps(_pr(_free.ACME, number=12, sha="abc123")).encode(), _free.ACME))
    started, _order, _statuses, notes = _review_on(seeded, tmp_path, monkeypatch, own_key_for=_free._none)
    assert started == [] and _h._settled(seeded) == "no_key" and [kind for kind, _ in notes] == ["no_key"]
    assert _state(seeded, "d1") == STATE_NO_KEY, "the worker's refusal left the delivery where no key's save reads"
    _free._hold_a_key(seeded, _free.ACME)
    assert records.release_onto_own_key(seeded, _free.ACME) == 1
    assert _state(seeded, "d1") == STATE_PENDING


def test_an_account_with_its_key_is_reviewed_on_it(seeded, tmp_path, monkeypatch):  # noqa: F811
    _free._allowed(seeded, key=True)
    started, order, _statuses, notes = _review_on(seeded, tmp_path, monkeypatch)
    assert started == [_free.OWN] and _h._settled(seeded) is None and notes == []


def test_a_key_the_run_does_not_resolve_is_refused_where_the_spend_is_reserved(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The seal says a key is stored, so the first gate lets the review past; the run resolves none (removed in between), and
    the second gate — the one the spend leaves from — refuses it for the key, before any engine runs."""
    _free._allowed(seeded, key=True)
    started, order, _statuses, notes = _review_on(seeded, tmp_path, monkeypatch, own_key_for=_free._none)
    assert "clone" in order and started == [] and _h._settled(seeded) == "no_key"
    assert [kind for kind, _ in notes] == ["no_key"]


# --- the waiting list's greeting -----------------------------------------------------------------------------------------

def test_the_greeting_ends_on_the_key(db):
    db.execute("INSERT INTO installations (installation_id, account_login, status, lang) "
               "VALUES (%s, 'acme', 'pending', 'tr')", (DOOR,))
    posted: list = []

    def _github(method, path, *, token=None, body=None, accept=None):
        posted.append(body["body"])
        return 201, {"id": 1}

    handler._greet(db, None, ReviewTarget(installation_id=DOOR, repo="acme/widgets", pr=7, head_sha="abc"),
                   token="t", console_url="https://diffox.ai/console", default_lang="en", request=_github)
    (body,) = posted
    keyed = i18n.TABLES["tr"]["p.hello_key"].replace("{product}", "diffox").replace("{url}", "https://diffox.ai/console")
    assert body == keyed
    assert "p.hello" not in i18n.TABLES["tr"] and "p.hello_key" in i18n.TABLES["tr"], "one greeting, the key's"
