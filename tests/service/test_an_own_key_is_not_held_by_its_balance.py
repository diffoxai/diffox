"""An account that stores its own Anthropic key is not held back by its balance anywhere, and is told what to do about the key.

The last step before the key card opens (2026-11-26). Step 4 made work on an own key free and let it past the balance gate of
a review, a question and a scan. Four other places still asked the bare balance, and the console still said it:

* ADMISSION. An account admitted on an empty meter kept what waited until a top-up landed, so its first pull requests were
  not spent against nothing (no admission starts a meter since cleanup 8b). With a key of its own, nothing waits on money. Each hand that admits (`records.set_status`,
  `panel`'s approval, the gate's `handler._admitted`) asks `records.held_back` — the payment that released too left with
  Paddle in cleanup 8c — and storing the key releases what an allowed account's empty meter held
  (`records.release_onto_own_key`).
* THE CONSOLE'S BALANCE WARNINGS — the page's notice and the account menu's line — are drawn for no account (cleanup 8a of
  the own-key program; for an account with a key since 2026-11-26): what holds an account's reviews is the key alone.
* A QUESTION OR A SCAN ANTHROPIC REFUSED ON THE ACCOUNT'S OWN KEY carries a word of its own (`own_key.refusal_word`), and
  its page says what to do about the key instead of "ask again in a moment", in the approved wording.
"""
from __future__ import annotations


import pytest

pytest.importorskip("psycopg")
pytest.importorskip("anthropic")

from diffox.config import Config  # noqa: E402 - after the importorskip, on purpose
from diffox.llm.client import LLMClient  # noqa: E402
from diffox.service import (ask_job, ask_store, code_scan_job, handler, own_key, records)
from diffox.service.states import STATE_NOT_ALLOWED, STATE_PENDING  # noqa: E402

from tests.llm.test_a_refused_key_hands_the_call_to_the_backup import NOT_REFUSALS, REFUSALS  # noqa: E402
from tests.service import test_a_console_question_is_answered as _questions  # noqa: E402
from tests.service import test_approval_before_money as _money  # noqa: E402
from tests.service import test_the_code_scan_job as _scans  # noqa: E402
from tests.service import test_the_gate_admits_a_person_not_an_org as _gate  # noqa: E402
from tests.service.test_a_console_question_is_answered import checkout, origin  # noqa: E402, F401 - fixtures
from tests.service.test_the_code_scan_job import local_fetch  # noqa: E402, F401 - a fixture
from tests.service.key_card_seeds import pair  # noqa: E402, F401 - a fixture
from tests.service.test_the_security_report import served  # noqa: E402, F401 - a fixture `local_fetch` asks for

#: An own key as the worker would open it: the value matters to no assertion here.
OWN = "sk-ant-" + "Gt4e" * 12


def _hold_a_key(conn, installation_id: int) -> None:
    """A stored key, as `keep_provider_key` stores one. The gates read whether the row exists and open nothing."""
    assert records.keep_provider_key(conn, installation_id, provider=records.OWN_KEY_PROVIDER,
                                     sealed="v1.sealed.for-this-test", tail=OWN[-4:])


# --- admission -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("keyed", [True, False], ids=["own key", "no key"])
def test_an_allow_releases_what_waited_only_onto_a_key(db, keyed):
    """`set_status` (the panel's Allow): what waited stays waiting — unless the account stores a key of its own, whose
    reviews run on it and are charged nothing. (It was an allow on an empty meter until cleanup 8b of the own-key program
    took the meter out of admission.)"""
    _money._install(db)
    _money._waiting(db)
    if keyed:
        _hold_a_key(db, 42)
    _money._client(db).post("/admin/i/42/status", data={"token": _money.FORM, "status": "allowed"},
                            headers=_money._auth(), follow_redirects=False)
    assert _money._status(db) == "allowed", "fixture: allowed"
    assert _money._delivery_state(db) == (STATE_PENDING if keyed else STATE_NOT_ALLOWED)


@pytest.mark.parametrize("keyed", [True, False], ids=["own key", "no key"])
def test_an_approval_with_no_credit_releases_what_waited_only_onto_a_key(db, keyed):
    """The panel's Onayla, which grants nothing: the same rule."""
    _money._install(db)
    _money._waiting(db)
    if keyed:
        _hold_a_key(db, 42)
    r = _money._client(db).post("/admin/i/42/approve", data={"token": _money.FORM, "amount": "0"},
                                headers=_money._auth(), follow_redirects=False)
    assert r.status_code == 303 and _money._status(db) == "allowed", "fixture: approved"
    assert _money._delivery_state(db) == (STATE_PENDING if keyed else STATE_NOT_ALLOWED)


@pytest.mark.parametrize("keyed", [True, False], ids=["own key", "no key"])
def test_the_gate_admitting_with_no_credit_releases_what_waited_only_onto_a_key(db, keyed):
    """`handler._admitted` with no credit to give: the same rule, at the gate."""
    iid = _gate._waiting_install(db)
    if keyed:
        _hold_a_key(db, iid)
    handler._admitted(db, iid, records.VERDICT_OWN_KEY_ONLY)
    assert records.admission_state(db, iid)[0] == "allowed", "fixture: admitted"
    assert ("not_allowed" in _gate._states(db, iid)) is (not keyed), _gate._states(db, iid)


# --- storing the key ----------------------------------------------------------------------------------------------------


def test_a_key_stored_while_the_account_waits_releases_nothing(db):
    """An account still on the waiting list is the admission's to release (`held_back` there), never the key's."""
    _money._install(db)
    _money._waiting(db)
    _hold_a_key(db, 42)
    assert records.release_onto_own_key(db, 42) is None
    assert _money._delivery_state(db) == STATE_NOT_ALLOWED
    db.execute("UPDATE installations SET status = 'allowed' WHERE installation_id = 42")
    assert records.release_onto_own_key(db, 42) == 1, "control: allowed, it releases"


# --- the console says nothing about the balance -------------------------------------------------------------------


# --- a refused key on a question or a scan --------------------------------------------------------------------------

@pytest.mark.parametrize("case, word", [("authentication 401", own_key.KEY_REFUSED_WORD),
                                        ("billing 402", own_key.KEY_NO_CREDIT_WORD),
                                        ("rate limit past the retries", None)])
def test_the_word_is_the_key_s_only_on_an_own_key(case, word):
    made = REFUSALS[case]()
    assert own_key.refusal_word(made, own_key=True) == word
    assert own_key.refusal_word(made, own_key=False) is None, "on our key the refusal is ours to mend"


@pytest.mark.parametrize("case", sorted(NOT_REFUSALS))
def test_a_failure_that_is_not_the_key_s_has_no_key_word(case):
    assert own_key.refusal_word(NOT_REFUSALS[case](), own_key=True) is None


class _RefusingSDK:
    """An SDK whose every call Anthropic refuses as `case`."""

    def __init__(self, case: str) -> None:
        self.case, self.messages = case, self

    def stream(self, **kwargs):
        raise REFUSALS[self.case]()


@pytest.mark.parametrize("own", [True, False], ids=["own key", "no key"])
def test_a_question_anthropic_refused_on_an_own_key_carries_the_key_s_word(db, checkout, own):  # noqa: F811
    _questions._install(db)
    qid, _ = _questions._ask(db)
    llm = LLMClient(Config(), client=_RefusingSDK("authentication 401"))
    ask_job.run(db, _questions._job(db, qid), token_for=lambda i: "tok", checkout=checkout,
                client_for=lambda *key: llm, own_key_for=(lambda conn, inst: OWN) if own else (lambda conn, inst: None))
    q = ask_store.one(db, qid)
    assert q.state == "failed"
    # WITHOUT A KEY OF ITS OWN NOTHING RUNS AT ALL (`records.held_back` at the worker, 2026-12-08), never the operator's.
    assert q.error == (own_key.KEY_REFUSED_WORD if own else own_key.KEY_MISSING_WORD), q.error


@pytest.mark.parametrize("own", [True, False], ids=["own key", "no key"])
def test_a_scan_anthropic_refused_on_an_own_key_carries_the_key_s_word(db, local_fetch, own):  # noqa: F811
    _scans._install(db)
    sid = _scans._queue(db)
    llm = LLMClient(Config(), client=_RefusingSDK("billing 402"))
    code_scan_job.run(db, _scans._job(db, sid), token_for=lambda i: "tok", client_for=lambda *seat: llm,
                      own_key_for=(lambda conn, inst: OWN) if own else (lambda conn, inst: None))
    (error,) = db.execute("SELECT error FROM code_scans WHERE scan_id = %s", (sid,)).fetchone()
    assert error == (own_key.KEY_NO_CREDIT_WORD if own else own_key.KEY_MISSING_WORD), error
