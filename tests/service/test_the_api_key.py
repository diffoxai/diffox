"""The account's own Anthropic key through the API (`GET`, `PUT` and `DELETE …/key`, `api_settings`) and the path both
consoles take to keep and remove one (`key_writes`), end to end against the real schema, a fake GitHub
(`tests/service/api_console.py`) and a fake Anthropic that records every key it was handed.

The fake GitHub signs in user 7, `mert`, who administers `acme` (21) and is a member of `beta` (22). The vault is the
pair `key_card_seeds` makes; nothing reads a real one.
"""
from __future__ import annotations

import datetime as dt
import logging
from contextlib import contextmanager, nullcontext

import psycopg
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from diffox.service import api_auth, key_writes, own_key, records, settings_writes, vault
from tests.service.api_console import refused, settings_for
from tests.service.test_the_api_settings import ME, _actions, _signed_in
from tests.service.key_card_seeds import _a_key, _Anthropic, _tables_holding

pytestmark = pytest.mark.usefixtures("_database_gate")


@pytest.fixture(scope="module")
def pair(tmp_path_factory) -> tuple:
    """The vault's two halves for this module, as files, in the shape the console's key tests use:
    `(private, public path, private path)`."""
    private = rsa.generate_private_key(public_exponent=65537, key_size=vault.MIN_BITS)
    folder = tmp_path_factory.mktemp("vault")
    public_path, private_path = folder / "public.pem", folder / "private.pem"
    public_path.write_bytes(private.public_key().public_bytes(serialization.Encoding.PEM,
                                                              serialization.PublicFormat.SubjectPublicKeyInfo))
    private_path.write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                   serialization.NoEncryption()))
    return private, public_path, private_path


def _keyed(db, pair, anthropic=None, **settings_over):
    """The signed-in console of `_signed_in`, with the vault's public half and `anthropic` (a fresh fake by default)."""
    return _signed_in(db, confirm_key=anthropic if anthropic is not None else _Anthropic(),
                      key_vault_public_key_path=str(pair[1]), **settings_over)


def _keys(db, installation_id: int) -> list:
    return db.execute("SELECT sealed, tail, set_by_id, set_by_login FROM provider_keys WHERE installation_id = %s",
                      (installation_id,)).fetchall()


def _store(db, pair, installation_id: int, key: str) -> None:
    """A key stored for an account without the API, as an owner's earlier save would have left it."""
    sealed = vault.seal(vault.public_key(settings_for(key_vault_public_key_path=str(pair[1]))), key,
                        provider="anthropic", installation_id=installation_id)
    assert records.keep_provider_key(db, installation_id, provider="anthropic", sealed=sealed, tail=key[-4:], by_id=8,
                                     by_login="mina")


# ---- keep -----------------------------------------------------------------------------------------------------------


def test_an_owner_keeps_a_key_anthropic_takes_and_the_history_files_its_tail(db, pair, capsys):
    """PASTE, CHECK, SEAL, STORE, as today's card: Anthropic is asked once with exactly the key, the row holds a seal the
    private half opens to it, and the answer is the state read back, with the tail, who and when. The settings history
    files the tail, and the tail it replaced."""
    first, second, anthropic = _a_key(), _a_key(), _Anthropic()
    the, token = _keyed(db, pair, anthropic)
    saved = the.keep_key(token, 21, {"key": f"  {first} "})
    assert saved.status_code == 200, saved.text
    [(sealed, tail, by_id, by_login)] = _keys(db, 21)
    assert anthropic.asked == [first] and (tail, by_id, by_login) == (first[-4:], 7, ME)
    assert vault.open_sealed(pair[0], sealed, provider="anthropic", installation_id=21) == first
    set_at = db.execute("SELECT set_at FROM provider_keys WHERE installation_id = 21").fetchone()[0]
    assert saved.json() == {"provider": "anthropic", "present": True, "tail": first[-4:],
                            "set_at": api_auth._instant(set_at), "set_by": {"login": ME}, "released_held_work": 0}
    assert "installation 21 stored its own Anthropic key (set by mert)" in capsys.readouterr().err
    read = the.key(token, 21)
    assert read.json() == {**{k: v for k, v in saved.json().items() if k != "released_held_work"}, "vault_ready": True}
    assert read.headers["etag"] == saved.headers["etag"]
    assert the.keep_key(token, 21, {"key": second}).status_code == 200
    assert [row[1] for row in _keys(db, 21)] == [second[-4:]]
    assert _actions(db, 21) == [
        (ME, 7, "key_saved", "anthropic", None, {"provider": "anthropic", "tail": first[-4:]}),
        (ME, 7, "key_saved", "anthropic", {"tail": first[-4:]}, {"provider": "anthropic", "tail": second[-4:]})]


@pytest.mark.parametrize("released", [3, None])
def test_a_save_answers_what_it_released_onto_the_key_and_null_where_nothing_was_asked(db, pair, monkeypatch, capsys,
                                                                                      released):
    """`records.release_onto_own_key` answers `None` for an account that is not allowed yet, whose admission releases
    what waits: the release did not run, so the answer says `null` and not a 0 that would say it ran and found nothing."""
    the, token = _keyed(db, pair)
    monkeypatch.setattr(records, "release_onto_own_key", lambda conn, installation_id: released)
    saved = the.keep_key(token, 21, {"key": _a_key()})
    assert saved.status_code == 200 and saved.json()["released_held_work"] == released
    assert ("; 3 waiting delivery(s) released onto it" in capsys.readouterr().err) is (released == 3)


def test_a_member_reads_whether_a_key_is_stored_and_its_tail_alone(db, pair):
    """WHAT TODAY'S CARD SHOWS A READER WHO MAY NOT WRITE: whether a key is stored and its tail, not who stored it or
    when. THE CONTROL is what an owner reads of a key stored the same way."""
    the, token = _keyed(db, pair)
    assert the.key(token, 22).json() == {"provider": "anthropic", "present": False, "tail": None, "set_at": None,
                                         "set_by": None, "vault_ready": True}
    member_key, owner_key = _a_key(), _a_key()
    _store(db, pair, 22, member_key)
    _store(db, pair, 21, owner_key)
    read = the.key(token, 22)
    member = read.json()
    assert member["present"] is True and member["tail"] == member_key[-4:]
    assert member["set_at"] is None and member["set_by"] is None
    # NOR IN THE TAG: it hashes the tail with the when and the who, so a member could test
    # guesses of both against it. A member has no write for it to guard.
    assert "etag" not in read.headers, read.headers
    owned = the.key(token, 21)
    owner = owned.json()
    assert owner["set_by"] == {"login": "mina"} and owner["set_at"] is not None, "control: an owner reads who and when"
    assert owned.headers["etag"] == key_writes.tag(key_writes.shown(db, 21)), \
        "control: a read by an owner carries the tag it writes with"


def test_only_an_owner_keeps_or_removes_a_key_and_github_is_asked_at_the_write(db, pair):
    held, anthropic = _a_key(), _Anthropic()
    the, token = _keyed(db, pair, anthropic)
    _store(db, pair, 22, held)
    for answer in (the.keep_key(token, 22, {"key": _a_key()}), the.remove_key(token, 22)):
        refused(answer, 403, "forbidden")
        assert answer.json()["permission"] == "key.manage"
    # THE PERSON STOPPED ADMINISTERING `acme` AFTER THEY SIGNED IN: GitHub, asked at the write, says so.
    the.github.memberships["acme"] = ("active", "member")
    refused(the.keep_key(token, 21, {"key": _a_key()}), 403, "forbidden")
    refused(the.remove_key(token, 21), 403, "forbidden")
    assert anthropic.asked == [] and [row[1] for row in _keys(db, 22)] == [held[-4:]] and _keys(db, 21) == []
    assert _actions(db, 21) == [] and _actions(db, 22) == []
    the.github.memberships["acme"] = ("active", "admin")
    assert the.keep_key(token, 21, {"key": _a_key()}).status_code == 200, "control: an owner's write is taken"


# ---- every refusal ----------------------------------------------------------------------------------------------------

#: (the body, what Anthropic answers or raises, the status and code, whether Anthropic is asked, the Retry-After).
REFUSALS = [
    ({"key": ""}, own_key.LIVE, 400, "key_empty", False, None),
    ({"key": "   "}, own_key.LIVE, 400, "key_empty", False, None),
    ({}, own_key.LIVE, 400, "key_empty", False, None),
    ({"key": "too-short"}, own_key.LIVE, 400, "key_shape", False, None),
    ({"key": "sk-ant-test-has a space-" + "x" * 20}, own_key.LIVE, 400, "key_shape", False, None),
    ({"key": 12345}, own_key.LIVE, 400, "key_shape", False, None),
    ({"key": None}, own_key.LIVE, 400, "key_shape", False, None),
    (None, own_key.REFUSED, 422, "key_refused", True, None),
    (None, own_key.UNREACHABLE, 503, "key_unreachable", True, "30"),
    # A CHECK THAT RAISED IS A DEFECT OF OURS (`own_key.confirm` names Anthropic's silence without raising), so it is the
    # API's 500 and nobody is told to wait for Anthropic.
    (None, RuntimeError("boom"), 500, "internal_error", True, None),
]


@pytest.mark.parametrize("body, answer, status, code, asked, retry", REFUSALS)
def test_every_refusal_is_its_problem_and_stores_nothing(db, pair, body, answer, status, code, asked, retry):
    key = _a_key()
    body = {"key": key} if body is None else body
    anthropic = _Anthropic(raises=answer) if isinstance(answer, BaseException) else _Anthropic(answer)
    the, token = _keyed(db, pair, anthropic)
    response = the.keep_key(token, 21, body)
    refused(response, status, code)
    assert anthropic.asked == ([key] if asked else [])
    assert response.headers.get("retry-after") == retry
    assert ("retry_after_s" in response.json()) is (retry is not None)
    assert _keys(db, 21) == [] and _actions(db, 21) == []


def test_a_body_naming_anything_but_the_key_is_refused_before_anthropic_is_asked(db, pair):
    anthropic = _Anthropic()
    the, token = _keyed(db, pair, anthropic)
    refused(the.keep_key(token, 21, {"key": _a_key(), "provider": "anthropic"}), 400, "unknown_field")
    refused(the.keep_key(token, 21, [_a_key()]), 400, "validation_failed")
    assert anthropic.asked == [] and _keys(db, 21) == []


def test_a_server_that_cannot_seal_says_so_before_and_at_a_save(db, pair, tmp_path, capsys):
    """THE PUBLIC HALF IS READ BEFORE ANTHROPIC IS ASKED, and its absence is said before anybody pastes a key
    (`vault_ready`). Waiting will not fix it, so the refusal carries no time to come back."""
    anthropic = _Anthropic()
    the, token = _signed_in(db, confirm_key=anthropic, key_vault_public_key_path=str(tmp_path / "not-there.pem"))
    assert the.key(token, 21).json()["vault_ready"] is False
    answer = the.keep_key(token, 21, {"key": _a_key()})
    refused(answer, 503, "vault_unavailable")
    assert "retry-after" not in answer.headers and "retry_after_s" not in answer.json()
    assert anthropic.asked == [] and _keys(db, 21) == []
    assert "this front door cannot seal: DIFFOX_KEY_VAULT_PUBLIC_KEY_PATH points at" in capsys.readouterr().err


def test_a_save_that_waits_past_its_lock_is_busy_and_stores_nothing(db, pair, monkeypatch):
    def _held(*_args, **_kw):
        raise psycopg.errors.LockNotAvailable("lock timeout")
    the, token = _keyed(db, pair)
    monkeypatch.setattr(records, "keep_provider_key", _held)
    refused(the.keep_key(token, 21, {"key": _a_key()}), 409, "key_busy")
    assert _keys(db, 21) == [] and _actions(db, 21) == []


def test_an_account_that_removed_the_app_during_the_save_is_stored_nothing(db, pair):
    """THE APP REMOVED WHILE ANTHROPIC WAS ASKED, after the sign-in's read found the account: nothing is stored for an
    account that left, and the answer is the `404` every other request gives it."""
    class _Meanwhile(_Anthropic):
        def __call__(self, key: str) -> own_key.Answer:
            records.forget_installation(db, 21)
            return super().__call__(key)
    the, token = _keyed(db, pair, _Meanwhile())
    refused(the.keep_key(token, 21, {"key": _a_key()}), 404, "not_found")
    assert _keys(db, 21) == [] and _actions(db, 21) == []


# ---- remove -----------------------------------------------------------------------------------------------------------


def test_remove_deletes_the_key_and_files_its_tail_once(db, pair, capsys):
    key = _a_key()
    the, token = _keyed(db, pair)
    assert the.keep_key(token, 21, {"key": key}).status_code == 200
    removed = the.remove_key(token, 21)
    assert removed.status_code == 200, removed.text
    assert removed.json() == {"provider": "anthropic", "present": False, "tail": None, "set_at": None, "set_by": None}
    assert _keys(db, 21) == []
    assert "installation 21 removed its own Anthropic key (by mert)" in capsys.readouterr().err
    again = the.remove_key(token, 21)
    assert again.status_code == 200 and again.json() == removed.json(), "a second press finds the state it asked for"
    assert [row[2:] for row in _actions(db, 21)] == [
        ("key_saved", "anthropic", None, {"provider": "anthropic", "tail": key[-4:]}),
        ("key_removed", "anthropic", {"provider": "anthropic", "tail": key[-4:]}, None)], \
        "removing no key files nothing"


def test_a_removal_another_key_write_held_up_is_busy_and_removes_nothing(db, pair, monkeypatch):
    """PAST THE BOUND `keep` WAITS UNDER (`key_writes._one_at_a_time`): `409 key_busy`, as a save gets, and the key is still
    stored and nothing is filed. THE CONTROL is the same removal once nothing holds it up."""
    key = _a_key()
    the, token = _keyed(db, pair)
    assert the.keep_key(token, 21, {"key": key}).status_code == 200

    def _held(*_args, **_kw):
        raise psycopg.errors.LockNotAvailable("lock timeout")
    with monkeypatch.context() as patch:
        patch.setattr(records, "forget_provider_key", _held)
        refused(the.remove_key(token, 21), 409, "key_busy")
    assert [row[1] for row in _keys(db, 21)] == [key[-4:]] and [row[2] for row in _actions(db, 21)] == ["key_saved"]
    assert the.remove_key(token, 21).status_code == 200 and _keys(db, 21) == []


def test_a_key_write_takes_turns_on_the_keys_own_lock(db, pair, another_connection, monkeypatch):
    """`key_writes._one_at_a_time` IS AN ADVISORY LOCK OF ITS OWN (`KEY_LOCK`): another session holding it for an account
    holds up a save and a removal of that account past the bound, `BUSY` with nothing written, and holds up no other
    account. THE BOUND IS SHORTENED HERE rather than waited out, and each write runs in a savepoint, because a lock that
    times out aborts the transaction it was asked in, as the real door's connection is rolled back."""
    _keyed(db, pair)
    monkeypatch.setattr(records, "RESERVE_LOCK_TIMEOUT_MS", 200)
    actor = {"actor_kind": "customer", "actor_login": ME, "actor_github_id": 7}
    settings = settings_for(key_vault_public_key_path=str(pair[1]))

    @contextmanager
    def _savepoint():
        with db.transaction():
            yield db

    def _keep(installation_id: int) -> str:
        return key_writes.keep(_savepoint, settings, installation_id, _a_key(), confirm_key=_Anthropic(),
                               checks=key_writes.Checks(), actor=actor).outcome
    other = another_connection()
    other.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s))", (key_writes.KEY_LOCK, "21"))
    assert _keep(21) == key_writes.BUSY and key_writes.forget(_savepoint, 21, actor=actor) == key_writes.BUSY
    assert _keys(db, 21) == [] and _actions(db, 21) == []
    assert _keep(22) == key_writes.SAVED, "control: the lock held for one account holds up no other"
    other.rollback()
    assert _keep(21) == key_writes.SAVED, "control: released, the same save goes through"



# ---- how many keys an account may have checked ------------------------------------------------------------------------

def test_a_key_past_the_hours_checks_is_not_sent_to_anthropic_for_the_account_or_the_person(db, pair, capsys):
    """THE BOUND ON THE ONE QUESTION THIS SERVER ASKS ANTHROPIC FOR A STRANGER (`key_writes.Checks`): without it, anybody
    who installs the App could test stolen keys through a save, from this server's address. Past the hour's checks a key
    is answered `429 key_rate_limited` without Anthropic being asked, and so is the same person's key for ANOTHER account
    they own (11): an organisation is free to create, so a bound per account alone bounds nothing for one person."""
    anthropic = _Anthropic(own_key.REFUSED)
    the, token = _keyed(db, pair, anthropic)
    sent = [_a_key() for _ in range(key_writes.CHECKS_PER_WINDOW_MOST + 1)]
    for key in sent[:-1]:
        refused(the.keep_key(token, 21, {"key": key}), 422, "key_refused")
    answer = the.keep_key(token, 21, {"key": sent[-1]})
    refused(answer, 429, "key_rate_limited")
    assert answer.headers.get("retry-after") == str(key_writes.CHECK_WINDOW_S)
    refused(the.keep_key(token, 11, {"key": sent[-1]}), 429, "key_rate_limited")
    assert anthropic.asked == sent[:-1], "no key past the bound reached Anthropic, for either account"
    assert _keys(db, 21) == [] and _keys(db, 11) == [] and _actions(db, 21) == []
    assert (f"installation 21's Anthropic key was not checked — {key_writes.CHECKS_PER_WINDOW_MOST} keys were checked "
            f"for this account, or by {ME} across their accounts, in the last {key_writes.CHECK_WINDOW_S // 60} "
            f"minutes") in capsys.readouterr().err


def test_a_paste_answered_without_asking_anthropic_does_not_use_a_check(db, pair):
    """Only a key Anthropic is asked about counts: empty pastes and wrong shapes, many more than the bound, leave every
    check in place for the real key that follows."""
    anthropic = _Anthropic()
    the, token = _keyed(db, pair, anthropic)
    for _ in range(key_writes.CHECKS_PER_WINDOW_MOST + 2):
        refused(the.keep_key(token, 21, {"key": ""}), 400, "key_empty")
        refused(the.keep_key(token, 21, {"key": "too-short"}), 400, "key_shape")
    key = _a_key()
    assert the.keep_key(token, 21, {"key": key}).status_code == 200
    assert anthropic.asked == [key]


def test_a_check_is_given_back_once_it_is_older_than_the_window():
    """The window slides: each check leaves the count when it is `window_s` old, the first first."""
    clock = [0.0]
    checks = key_writes.Checks(most=2, window_s=100, clock=lambda: clock[0])
    assert checks.take(("installation", 21))
    clock[0] = 50.0
    assert checks.take(("installation", 21))
    assert not checks.take(("installation", 21)), "the third inside the window"
    clock[0] = 99.9
    assert not checks.take(("installation", 21)), "the first check is not yet a window old"
    clock[0] = 100.0
    assert checks.take(("installation", 21)), "the first check left the count"
    assert not checks.take(("installation", 21)), "and only the first: the second is still inside the window"


def test_a_check_needs_room_in_the_accounts_count_and_the_persons_and_a_refused_one_counts_in_neither():
    """`keep` passes two keys: the account and the person. A full count on either refuses the check, and a refused
    check is charged to neither, so one full count cannot eat into the other."""
    clock = [0.0]
    checks = key_writes.Checks(most=2, window_s=100, clock=lambda: clock[0])
    acme, home, mert, mina = ("installation", 21), ("installation", 11), ("person", 7), ("person", 8)
    assert checks.take(acme, mert) and checks.take(acme, mert)
    assert not checks.take(home, mert), "the person's count is full: another account of theirs is refused"
    assert not checks.take(acme, mina), "the account's count is full: another owner of it is refused"
    assert checks.take(home, mina) and checks.take(home, mina), "neither refusal was charged to `home` or `mina`"
    assert not checks.take(home, mina)


def test_counts_that_left_the_window_are_dropped_once_many_are_held(monkeypatch):
    """The memory follows who tried lately: past `SWEEP_AFTER` counts, a take drops every count whose newest check is a
    window old, and keeps the ones still inside it."""
    monkeypatch.setattr(key_writes.Checks, "SWEEP_AFTER", 3)
    clock = [0.0]
    checks = key_writes.Checks(most=2, window_s=100, clock=lambda: clock[0])
    assert checks.take(("person", 1)) and checks.take(("person", 2))
    clock[0] = 60.0
    assert checks.take(("person", 3))
    assert checks.held() == 3
    clock[0] = 120.0
    assert checks.take(("person", 4))
    assert checks.held() == 2, "persons 1 and 2 left the window and were dropped; 3 is still inside it, 4 is new"
    # PERSON 3'S COUNT WAS KEPT, NOT RESET: it holds its check from 60, so one more fits and the next does not.
    assert checks.take(("person", 3))
    assert not checks.take(("person", 3))

# ---- If-Match -----------------------------------------------------------------------------------------------------------


def test_a_key_save_or_removal_over_a_key_that_moved_is_refused(db, pair):
    first, second = _a_key(), _a_key()
    the, token = _keyed(db, pair)
    none = the.key(token, 21).headers["etag"]
    kept = the.keep_key(token, 21, {"key": first}, if_match=none)
    assert kept.status_code == 200, kept.text
    refused(the.keep_key(token, 21, {"key": second}, if_match=none), 412, "precondition_failed")
    refused(the.remove_key(token, 21, if_match=none), 412, "precondition_failed")
    assert [row[1] for row in _keys(db, 21)] == [first[-4:]] and len(_actions(db, 21)) == 1
    assert the.keep_key(token, 21, {"key": second}, if_match="*").status_code == 200, "`*` matches any stored key"
    current = the.key(token, 21).headers["etag"]
    assert current != kept.headers["etag"], "a save moves the tag"
    assert the.remove_key(token, 21, if_match=current).status_code == 200 and _keys(db, 21) == []


def test_the_tag_moves_when_the_same_key_is_saved_again():
    """A TEST'S WRITES SHARE ONE TRANSACTION, whose `now()` does not move, so the tag is held here on its own: the same
    tail stored at another moment, or by another person, is another state."""
    at = dt.datetime(2026, 12, 7, 9, 0, tzinfo=dt.timezone.utc)
    stored = ("wxyz", at, ME)
    assert key_writes.tag(stored) == key_writes.tag(("wxyz", at, ME))
    assert key_writes.tag(stored) != key_writes.tag(("wxyz", at + dt.timedelta(seconds=1), ME))
    assert key_writes.tag(stored) != key_writes.tag(("wxyz", at, "mina"))
    assert key_writes.tag(stored) != key_writes.tag(None) != key_writes.tag(("abcd", at, ME))


def test_the_shared_remover_refuses_a_stale_tag_before_it_deletes(db, pair):
    key = _a_key()
    _keyed(db, pair)
    _store(db, pair, 21, key)
    actor = {"actor_kind": "customer", "actor_login": ME, "actor_github_id": 7}

    with pytest.raises(settings_writes.Moved):
        key_writes.forget(lambda: nullcontext(db), 21, actor=actor, expect=key_writes.tag(None))
    assert [row[1] for row in _keys(db, 21)] == [key[-4:]] and _actions(db, 21) == []


# ---- the key in nothing but its seal ------------------------------------------------------------------------------------


#: What the fake Anthropic does in the leak test: an answer, or `RAISES`, a check that raises carrying the key in its message.
RAISES = "raises"


@pytest.mark.parametrize("outcome", [own_key.LIVE, own_key.REFUSED, own_key.UNREACHABLE, RAISES])
def test_the_key_is_in_no_answer_journal_log_or_row_but_sealed(db, pair, capsys, caplog, outcome):
    """THE KEY APPEARS NOWHERE BUT IN ITS SEAL: not in any answer the console was given or its headers, not in a journal
    line or a log record at DEBUG, and in no row of any table, even when the check raises with the key in its message.
    Each search has its positive control: the answer shows the tail, the journal says what happened, the table scan finds
    the key when a row is made to hold it."""
    caplog.set_level(logging.DEBUG)
    key = _a_key()
    anthropic = (_Anthropic(raises=RuntimeError(f"boom while holding {key}")) if outcome == RAISES
                 else _Anthropic(outcome))
    the, token = _keyed(db, pair, anthropic)
    the.keep_key(token, 21, {"key": key})
    the.key(token, 21)
    said = " ".join(response.text + " ".join(f"{k}: {v}" for k, v in response.headers.items())
                    for response in the.seen)
    journal = capsys.readouterr()
    logged = " ".join(record.getMessage() for record in caplog.records)
    assert key not in said and key not in journal.out + journal.err and key not in logged
    assert "installation 21" in journal.err, "positive control: the journal line of this save was read"
    if outcome == RAISES:
        assert "the check failed (RuntimeError), a defect on this side" in journal.err, "positive control: the raise was journalled"
    assert _tables_holding(db, key) == []
    if outcome == own_key.LIVE:
        assert f'"tail":"{key[-4:]}"' in said, "positive control: the answer shows what it may of the key"
        assert {"actions", "provider_keys"} <= set(_tables_holding(db, key[-4:])), \
            "positive control: the tail is stored and filed, and the scan reads rows"
    with db.transaction(force_rollback=True):
        db.execute("UPDATE installations SET account_login = %s WHERE installation_id = 21", (key,))
        assert _tables_holding(db, key) == ["installations"], "positive control: the scan finds the key in a row"
