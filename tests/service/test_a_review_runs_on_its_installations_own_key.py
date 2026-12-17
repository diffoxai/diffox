"""A review runs on its installation's own key where it stored one, and the operator's backup never rides behind it.

An installation that stored a key of its own (`provider_keys`, sealed by `service/vault.py`) pays its
provider for its reviews and nobody else does. Three things have to hold for that to be true, and each
has a test here:

* the key is resolved ONCE, where the review knows its installation, and replaces the operator's first
  key for the engine and for every reader stage (`handler.review`);
* the operator's BACKUP key is not handed on with it. The client sends a refused call again on the
  backup (`llm/client.fails_over`), and a customer can make their own key refuse; with a backup behind
  it the operator would pay, and the worker's switch to the backup is one object for every customer;
* a key that is stored and cannot be opened fails the review. It is never answered by running on the
  operator's key.

Every key and every pair here is made for the test.
"""
from __future__ import annotations

import types

import psycopg
import pytest

anthropic = pytest.importorskip("anthropic")
httpx = pytest.importorskip("httpx")

from cryptography.hazmat.primitives import serialization  # noqa: E402 - after the importorskip
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

from diffox.comment import i18n  # noqa: E402
from diffox.llm import client as llm_client  # noqa: E402
from diffox.service import engine, handler, records, vault  # noqa: E402
from diffox.service.settings import Settings  # noqa: E402
from diffox.service.worker import WorkerError  # noqa: E402

from tests.service import test_handler as _handler_tests  # noqa: E402
from tests.service import test_the_backup_key_travels_with_the_first as _backup_tests  # noqa: E402

#: `test_handler`'s database fixture, resolved through the package conftest.
seeded = _handler_tests.seeded
pytestmark = pytest.mark.usefixtures("_database_gate")

OPERATOR, BACKUP = "sk-ant-" + "not-a-real-first-key", "sk-ant-" + "not-a-real-backup-key"
#: The shape of a customer's key and not one.
OWN = "sk-ant-" + "Zq7w" * 12
#: The installation `seeded` files its review under, and one that has nothing to do with it.
ACME, OTHER = 7, 93501
#: An arm whose every seat is Anthropic's, so its engine spends that key alone.
ANTHROPIC_ARM = "look"


@pytest.fixture(scope="module")
def pair() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=vault.MIN_BITS)


def _settings(tmp_path, pair=None, **more) -> Settings:
    """Real `Settings`, with the vault's private half in a file where `pair` is given."""
    path = None
    if pair is not None:
        path = tmp_path / "vault-private.pem"
        path.write_bytes(pair.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                            serialization.NoEncryption()))
    return Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                    key_vault_private_key_path=str(path) if path else None, **more)


def _store(conn, pair, installation_id, key=OWN, sealed_for=None) -> None:
    """The installation's row, and `key` sealed in it (for `sealed_for`, where a test seals it for somebody else)."""
    records.remember_installation(conn, installation_id, account_login=f"account{installation_id}",
                                  account_id=installation_id + 1000)
    sealed = vault.seal(pair.public_key(), key, provider="anthropic", installation_id=sealed_for or installation_id)
    assert records.keep_provider_key(conn, installation_id, provider="anthropic", sealed=sealed, tail=vault.tail(key))


@pytest.fixture(autouse=True)
def _a_fresh_worker(monkeypatch):
    """`_STATE` is what a worker holds for its life, the opened private half among it: each test is its own worker."""
    monkeypatch.setattr(handler, "_STATE", {})


# --- the key is found, opened, or refused ------------------------------------------------------------

def test_an_installation_with_no_key_of_its_own_answers_none(db, tmp_path, pair):
    records.remember_installation(db, OTHER, account_login="nobody", account_id=1)
    assert handler._own_key(db, OTHER, settings=_settings(tmp_path, pair)) is None


def test_a_stored_key_is_opened_for_its_installation(db, tmp_path, pair):
    _store(db, pair, OTHER)
    opened = handler._own_key(db, OTHER, settings=_settings(tmp_path, pair)) == OWN
    assert opened


def test_the_private_half_is_read_once_for_the_workers_life(db, tmp_path, pair, monkeypatch):
    _store(db, pair, OTHER)
    reads, real = [], vault.private_key
    monkeypatch.setattr(vault, "private_key", lambda settings: reads.append(1) or real(settings))
    given = _settings(tmp_path, pair)
    for _ in range(3):
        handler._own_key(db, OTHER, settings=given)
    assert reads == [1]


@pytest.mark.parametrize("fault", ["no private half", "another pair", "sealed for another installation"])
def test_a_stored_key_that_cannot_be_opened_is_an_error_and_never_no_key(db, tmp_path, pair, fault):
    """`None` means "run on the operator's keys". Answered for a key that would not open, it would bill the
    operator for a review its owner set up to pay for, and say nothing."""
    _store(db, pair, OTHER, sealed_for=OTHER + 1 if fault == "sealed for another installation" else None)
    given = {"no private half": lambda: _settings(tmp_path),
             "another pair": lambda: _settings(tmp_path, rsa.generate_private_key(public_exponent=65537,
                                                                                  key_size=vault.MIN_BITS)),
             "sealed for another installation": lambda: _settings(tmp_path, pair)}[fault]()
    with pytest.raises(WorkerError, match=f"installation {OTHER} stored a key of its own") as refused:
        handler._own_key(db, OTHER, settings=given)
    said = f"{refused.value} {refused.value!r}"
    assert OWN not in said and not any(OWN[i:i + 8] in said for i in range(len(OWN) - 7))
    assert refused.value.__cause__ is None and refused.value.__suppress_context__


# --- the review runs on that key and no backup ---------------------------------------------------------

def _key_owner(conn):
    return conn.execute("SELECT key_owner FROM reviews WHERE installation_id = %s AND head_sha = 'abc123'",
                        (ACME,)).fetchone()


def _on_anthropic():
    """Settings whose arm spends the one key, with the control that it does."""
    assert handler._engine_keys(ANTHROPIC_ARM) == handler._OWN_KEY_SPENDS
    return _handler_tests._Settings(default_arm=ANTHROPIC_ARM)


def _recording(tmp_path, started: list):
    """The suite's runner, noting each engine start."""
    inner = _handler_tests._runner(tmp_path)

    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[1:2] == ["review"]:
            started.append(argv[:2])
        return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    return run


def _keys_of(given: dict) -> tuple:
    return given.get("anthropic_api_key"), given.get("anthropic_backup_key")


#: Every call inside a review that hands a reader stage its keys (`handler._review_in`). The first is made by
#: every review that is not a release round; the others when the review has something for them to do.
_READER_STAGES = ("_start_change_sentence", "_titles", "_change_sentence", "_suggester", "_check_fixed")


def _spent_on(seeded, tmp_path, monkeypatch, **kw) -> dict:
    """The pairs a review of ACME, given the operator's pair, spends: the one the engine's environment is built from
    (`engine`), and the one each reader stage it reached was handed (`readers`). Every stage is called through."""
    seen: dict = {"engine": [], "readers": []}
    real_env = engine.engine_env

    def env(**given):
        seen["engine"].append(_keys_of(given))
        return real_env(**given)

    monkeypatch.setattr(engine, "engine_env", env)
    for name in _READER_STAGES:
        def stage(*a, _real=getattr(handler, name), **given):
            seen["readers"].append(_keys_of(given))
            return _real(*a, **given)

        monkeypatch.setattr(handler, name, stage)
    _handler_tests._review(seeded, tmp_path, monkeypatch=monkeypatch, settings=_on_anthropic(),
                           anthropic_api_key=OPERATOR, anthropic_backup_key=BACKUP, **{"keyed": True, **kw})
    return seen


def test_a_review_of_an_installation_with_its_own_key_runs_on_it_and_no_backup(seeded, tmp_path, monkeypatch):
    asked = []
    seen = _spent_on(seeded, tmp_path, monkeypatch, own_key_for=lambda conn, inst: asked.append(inst) or OWN)
    assert asked == [ACME], "asked once, of the installation the review resolved"
    assert seen["engine"] == [(OWN, None)], "the engine runs on the installation's key, with no backup behind it"
    assert seen["readers"] and set(seen["readers"]) == {(OWN, None)}, "and so does every reader stage"
    assert _key_owner(seeded) == (records.KEY_OWNER_CUSTOMER,)


@pytest.mark.parametrize("stored, opener", [(False, lambda conn, inst: None), (True, lambda conn, inst: None), (True, None)],
                         ids=["no key stored", "a stored key that resolves to none", "a worker that reads no own key"])
def test_a_review_with_no_key_of_its_account_starts_no_engine_and_is_held_for_the_key(seeded, tmp_path, monkeypatch, stored,
                                                                                    opener):
    """It ran on the operator's pair until cleanup 8a of the own-key program made the key every account's own to bring: the
    engine is not started on anybody's key, and the row says what it waits for. THE CONTROL is the test above: the same
    review on its account's key runs."""
    started: list = []
    seen = _spent_on(seeded, tmp_path, monkeypatch, own_key_for=opener, keyed=stored,
                     run_override=_recording(tmp_path, started))
    assert started == [] and seen["readers"] == [], "the review spent on the operator's keys"
    assert _key_owner(seeded) == (None,) and _handler_tests._settled(seeded) == records.HELD_NO_KEY


def _refuse(conn, inst):
    raise WorkerError("installation 7 stored a key of its own and this worker cannot open it")


def _labelling(labels: list):
    return lambda target, **said: labels.append((said["state"], said["description"]))


def test_a_key_that_cannot_be_opened_ends_the_review_before_the_engine_and_the_pull_request_is_told(
        seeded, tmp_path, monkeypatch):
    failed = ("success", i18n.t("d.failed", "en"))
    started, labels = [], []
    with pytest.raises(WorkerError, match="cannot open it"):
        _handler_tests._review(seeded, tmp_path, monkeypatch=monkeypatch, settings=_on_anthropic(),
                               anthropic_api_key=OPERATOR, anthropic_backup_key=BACKUP, own_key_for=_refuse, keyed=True,
                               status=_labelling(labels), run_override=_recording(tmp_path, started))
    assert started == [], "the review went on, on the operator's key"
    # AND THE PULL REQUEST IS TOLD, as for any review that died: the raise happens under the `try` that ends a
    # failed review's surface. Outside it, this left the pull request with nothing at all on every attempt.
    assert labels and labels[-1] == failed, labels
    # The control: the label is this failure's. The same review with a key it can resolve starts its engine
    # and is never labelled so.
    seeded.rollback()
    labels.clear()
    _handler_tests._review(seeded, tmp_path, monkeypatch=monkeypatch, settings=_on_anthropic(),
                           anthropic_api_key=OPERATOR, anthropic_backup_key=BACKUP, own_key_for=lambda conn, inst: OWN,
                           keyed=True, status=_labelling(labels), run_override=_recording(tmp_path, started))
    assert len(started) == 1 and failed not in labels, labels


def test_a_delivery_that_ends_before_it_needs_a_key_asks_for_none_and_cannot_fail_on_one(seeded, tmp_path, monkeypatch):
    """A second delivery on a head that already carries its published review returns without spending. Asked for
    its key at the top, it raised on a stored key this worker could not open, and the ending of a failed review
    then wrote "not reviewed" over a commit that had been reviewed."""
    failed = ("success", i18n.t("d.failed", "en"))
    started, labels = [], []
    settings = _on_anthropic()
    _handler_tests._review(seeded, tmp_path, monkeypatch=monkeypatch, settings=settings, anthropic_api_key=OPERATOR,
                           own_key_for=lambda conn, inst: OWN, keyed=True, run_override=_recording(tmp_path, started))
    assert len(started) == 1                                                    # the control: the head was reviewed
    asked = []

    def refuse(conn, inst):
        asked.append(inst)
        return _refuse(conn, inst)

    _handler_tests._review(seeded, tmp_path, monkeypatch=monkeypatch, settings=settings, anthropic_api_key=OPERATOR,
                           delivery_id="d2", own_key_for=refuse, status=_labelling(labels),
                           run_override=_recording(tmp_path, started))
    assert asked == [] and len(started) == 1, "a delivery that started no engine asked for a key"
    assert failed not in labels, "a reviewed commit was labelled not reviewed"


def test_the_worker_hands_each_review_the_reader_of_its_installations_key(db, tmp_path, pair, monkeypatch):
    """THE CALL SITE: what `review_delivery` passes is `_own_key` over the worker's own settings."""
    _store(db, pair, OTHER)
    passed: dict = {}
    monkeypatch.setattr(handler, "_deps", lambda: {
        "settings": _settings(tmp_path, pair), "key": "g", "anthropic_key": OPERATOR, "anthropic_backup_key": BACKUP,
        "tokens": object(), "bot": None})
    monkeypatch.setattr(handler, "review", lambda *a, **kw: passed.update(kw) or 1)
    handler.review_delivery(object(), types.SimpleNamespace(
        kind="pull_request", event="pull_request", body=b"{}", delivery_id="d-1"))
    opened = passed["own_key_for"](db, OTHER) == OWN
    assert opened and passed["own_key_for"](db, OTHER + 1) is None


# --- the record, and the one provider ------------------------------------------------------------------

def test_the_review_row_says_whose_key_the_run_that_spent_was_on(seeded, tmp_path, monkeypatch):
    assert _key_owner(seeded) == (None,)
    _handler_tests._review(seeded, tmp_path, monkeypatch=monkeypatch, settings=_on_anthropic(),
                           anthropic_api_key=OPERATOR, own_key_for=lambda conn, inst: OWN, keyed=True)
    assert _key_owner(seeded) == (records.KEY_OWNER_CUSTOMER,)


@pytest.mark.usefixtures("operator_key")
def test_a_run_on_the_operators_keys_says_so_over_what_an_earlier_unpublished_run_left(seeded, tmp_path, monkeypatch):
    """BOTH VALUES ARE WRITTEN. A run can spend and end without publishing (a head that moved under it), and the next
    run of that row, after its installation removed its key, is on the operator's: the row describes that one."""
    seeded.execute("UPDATE reviews SET key_owner = 'customer' WHERE installation_id = %s", (ACME,))
    _handler_tests._review(seeded, tmp_path, monkeypatch=monkeypatch, settings=_on_anthropic(),
                           anthropic_api_key=OPERATOR, own_key_for=lambda conn, inst: None)
    assert _key_owner(seeded) == (None,)


@pytest.mark.usefixtures("operator_key")
@pytest.mark.parametrize("first,later", [(OWN, None), (None, OWN)], ids=["own key then none", "none then own key"])
def test_a_delivery_that_spends_nothing_leaves_the_row_as_the_run_that_spent_left_it(seeded, tmp_path, monkeypatch,
                                                                                     first, later):
    """A second delivery on a head that already carries its published review returns before it spends anything.
    Written where the row is filed, `key_owner` was rewritten by that delivery: a review the operator paid for read
    'customer' once its installation stored a key, and the other way round after one was removed."""
    started: list = []
    settings = _on_anthropic()
    _handler_tests._review(seeded, tmp_path, monkeypatch=monkeypatch, settings=settings, anthropic_api_key=OPERATOR,
                           own_key_for=lambda conn, inst: first, run_override=_recording(tmp_path, started))
    spent, recorded = len(started), _key_owner(seeded)
    assert spent == 1 and recorded == ((records.KEY_OWNER_CUSTOMER,) if first else (None,))     # the control: it ran
    _handler_tests._review(seeded, tmp_path, monkeypatch=monkeypatch, settings=settings, anthropic_api_key=OPERATOR,
                           delivery_id="d2", own_key_for=lambda conn, inst: later,
                           run_override=_recording(tmp_path, started))
    assert len(started) == spent, "control: the second delivery started no engine"
    assert _key_owner(seeded) == recorded


def test_an_arm_that_spends_another_providers_key_is_refused_on_an_own_key(seeded, tmp_path, monkeypatch):
    """The operator would pay for part of a review whose owner was told it runs on their key. The arm is this test's own,
    with a seat on the gateway: the suite's default, `Config()`, was such an arm until it became the look on 2026-11-24,
    whose seats are all Anthropic's. The same review on an arm that spends the one key runs."""
    from diffox import arms

    monkeypatch.setitem(arms.ARMS, "probe-on-the-gateway", {"verify_model": "openai/gpt-5.6-luna"})
    on_the_gateway = _handler_tests._Settings(default_arm="probe-on-the-gateway")
    spends = handler._engine_keys("probe-on-the-gateway")
    assert spends != handler._OWN_KEY_SPENDS, "control: this arm spends more than the one key"
    assert handler._engine_keys(None) == handler._OWN_KEY_SPENDS, "and `Config()` spends the one key alone"
    engine_ran = []
    inner = _handler_tests._runner(tmp_path)

    def run(argv, *, cwd, env, stdin=None, timeout=None):
        engine_ran.append(argv[:2])
        return inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    with pytest.raises(WorkerError, match="a review on an own key spends ANTHROPIC_API_KEY alone"):
        _handler_tests._review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=run, settings=on_the_gateway,
                               anthropic_api_key=OPERATOR, own_key_for=lambda conn, inst: OWN, keyed=True)
    assert not any(argv[1:2] == ["review"] for argv in engine_ran), "the engine started before the refusal"
    seeded.rollback()
    _handler_tests._review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=run, settings=_on_anthropic(),
                           anthropic_api_key=OPERATOR, own_key_for=lambda conn, inst: OWN, keyed=True)
    assert any(argv[1:2] == ["review"] for argv in engine_ran), "control: on an arm of the one key the same review runs"


def test_what_an_own_key_review_spends_is_read_off_the_vaults_table_and_is_what_the_engine_is_handed(monkeypatch):
    """One table says which provider a key is stored for and which variable a review spends it under. The guard's set
    comes from it, and it is the very variable `engine_env` puts the key in: a table that named another would refuse
    every own-key review, or admit an arm whose key the engine was never given."""
    assert handler._OWN_KEY_SPENDS == frozenset(vault.SPENT_AS.values()) and len(vault.PROVIDERS) == 1
    env = engine.engine_env(google_api_key="", anthropic_api_key=OWN, service_tier="standard")
    carried = {name for name, value in env.items() if value == OWN}
    assert carried == handler._OWN_KEY_SPENDS, "the engine is handed the key under another name than the guard checks"


def test_the_column_takes_customer_or_nothing(db):
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
               "VALUES ('own-key-check', %s, 'acme/own', 1, 'h1', '{}')", (OTHER,))
    db.execute("UPDATE reviews SET key_owner = 'customer' WHERE review_id = 'own-key-check'")
    for other in ("operator", "", "CUSTOMER"):
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute("UPDATE reviews SET key_owner = %s WHERE review_id = 'own-key-check'", (other,))


# --- a customer's refused key moves nobody -------------------------------------------------------------

def test_a_refused_own_key_is_raised_and_does_not_move_the_worker_to_the_backup(capsys):
    """THE REASON NO BACKUP RIDES BEHIND IT. The worker's switch to the backup is one object for every client in the
    process (`llm/client._KeyChoice`); a client with no backup never asks it anything, so a customer whose key hit
    its spend cap gets the refusal, and the next review's reader stage still starts on the operator's FIRST key."""
    own, model = handler._mechanical_client(anthropic_api_key=OWN, anthropic_backup_key=None, model="claude-sonnet-5-5")
    assert own._backup is None
    refusing = _backup_tests._Refusing(_backup_tests._spend_cap())
    own._client.messages = refusing
    with pytest.raises(anthropic.RateLimitError):
        own.complete_structured(system="s", user="u", schema={"type": "object"}, model=model)
    assert refusing.asked == 1 and llm_client._KEYS.on_backup is False

    later, later_model, first, backup = _backup_tests._reader()
    later.complete_structured(system="s", user="u", schema={"type": "object"}, model=later_model)
    assert (first.asked, backup.asked) == (1, 0), "the operator's own clients were moved by a customer's refusal"
    assert capsys.readouterr().err.strip() == "", "and nothing was journalled as a switch"


# --- the worker's start ----------------------------------------------------------------------------------

def _boot(monkeypatch, settings) -> None:
    """`check_ready` on a box whose keys are all present, so the vault is the only thing it can trip on."""
    monkeypatch.setattr(handler, "_deps", lambda: {"settings": settings})
    monkeypatch.setattr("diffox.service.appjwt.app_jwt", lambda settings: "a.signed.jwt")


def test_a_worker_given_a_private_half_reads_it_at_start_and_one_given_none_starts_as_before(tmp_path, pair, monkeypatch):
    _boot(monkeypatch, _settings(tmp_path))
    handler.check_ready()
    assert "vault_private_key" not in handler._STATE
    _boot(monkeypatch, _settings(tmp_path, pair))
    handler.check_ready()
    assert isinstance(handler._STATE["vault_private_key"], rsa.RSAPrivateKey)


def test_a_worker_whose_private_half_is_named_and_unusable_does_not_start(tmp_path, monkeypatch):
    broken = tmp_path / "vault-private.pem"
    broken.write_text("-----BEGIN " + "PRIVATE KEY-----\nnot a key\n-----END PRIVATE KEY-----\n", encoding="utf-8")
    _boot(monkeypatch, Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                                key_vault_private_key_path=str(broken)))
    with pytest.raises(WorkerError, match="DIFFOX_KEY_VAULT_PRIVATE_KEY_PATH does not hold"):
        handler.check_ready()
