"""The repository diary's summary calls go out on their installation's own key where it stored one.

The third job that spends a model in the worker, after the review and the console's two
(`tests/service/test_a_review_runs_on_its_installations_own_key.py`, and the console's own-key tests). Its difference from them is that it KEEPS
things for the process: one client, and what the vendor last said about the key's organisation. Both were the
worker's own, so for an installation on its own key each had to become that installation's:

* its calls go out on a client built on its key, and the row of each call says whose key it was;
* that client is built once and kept, and built again when the key is typed again;
* a refusal of ITS organisation makes ITS summaries wait and nobody else's, and the operator's refusal does not hold it;
* a stored key that cannot be opened fails the job with its reason and is never answered on the worker's key;
* the worker's summariser is handed the reader of own keys, and builds an own client with no backup behind it.

The fakes, the fixtures and the change are the summary job's own (`test_the_diary_summary_job.py`).
"""
from __future__ import annotations

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.llm.envfile import ANTHROPIC_KEYS  # noqa: E402 - after the importorskip, on purpose
from diffox.service import diary_summary_job, handler, queue, records  # noqa: E402
from diffox.service.diary_summary_job import OwnSeat, Summariser  # noqa: E402
from diffox.service.worker import WorkerError  # noqa: E402

from tests.service import test_the_diary_summary_job as _summaries  # noqa: E402
from tests.service.diary_e3 import e3  # noqa: E402
from tests.service.diary_fakes import _Model  # noqa: E402
from tests.service.test_a_review_runs_on_its_installations_own_key import _settings, pair  # noqa: E402, F401

pytestmark = pytest.mark.usefixtures("_database_gate")

I, R = _summaries.I, _summaries.R
#: Another installation and its repository, with no key of its own unless a test gives it one.
I2, R2 = 93_701, 93_702
OWN, OWN_AGAIN = "sk-ant-" + "Zq7w" * 12, "sk-ant-" + "Rt5y" * 12
CUSTOMER = records.KEY_OWNER_CUSTOMER


class _World:
    """A summariser, the worker's client behind it, and the clients it built on installations' own keys."""

    def __init__(self, worker: _Model, keys: dict, own: dict, clock=None) -> None:
        self.worker, self.keys, self.own = worker, keys, own
        self.asked: list = []
        self.built: list = []
        self.summariser = Summariser(client_for=lambda: worker, default_lang="en",
                                     own_key_for=self._key, own_client_for=self._client,
                                     **({} if clock is None else {"clock": clock}))

    def _key(self, conn, installation_id):
        self.asked.append(installation_id)
        return self.keys.get(installation_id)

    def _client(self, key):
        self.built.append(key)
        return self.own[key]


def _good():
    return e3("c16", "en")


def _owners(db, sha, repository_id=R):
    return [row[0] for row in db.execute(
        "SELECT key_owner FROM summary_calls WHERE repository_id = %s AND sha = %s ORDER BY call_id", (repository_id, sha))]


def _run(db, gh, world: _World, sha="s1", **job):
    return _summaries._run(db, gh, None, sha=sha, summariser=world.summariser, **job)


def _other(db, sha):
    """A change of the other installation, and the job that summarises it."""
    _summaries._write(db, sha, installation_id=I2, repository_id=R2, repo="acme/other")
    return dict(installation=I2, repository=R2, repo="acme/other")


# --- whose client, and what the row says ----------------------------------------------------------------

def test_a_summary_of_an_installation_with_its_own_key_is_called_on_its_client_and_the_row_says_so(db, gh):
    _summaries._write(db)
    _summaries._read_it(gh)
    world = _World(_Model(), {I: OWN}, {OWN: _Model(_good())})
    _run(db, gh, world)
    assert world.asked == [I] and world.built == [OWN]
    assert len(world.own[OWN].calls) == 1 and world.worker.calls == [], "the call went out on the worker's key"
    assert _summaries._outcomes(db) == [(1, "ok", None)] and _owners(db, "s1") == [CUSTOMER]
    assert _summaries._stored(db)["summary"]


def test_a_summary_with_no_own_key_is_called_on_the_workers_client_as_before(db, gh):
    _summaries._write(db)
    _summaries._read_it(gh)
    world = _World(_Model(_good()), {}, {})
    _run(db, gh, world)
    assert world.built == [] and len(world.worker.calls) == 1 and _owners(db, "s1") == [None]
    # And a summariser handed no reader at all, which is every summariser there was before this.
    _summaries._write(db, "s2")
    plain = _Model(_good())
    _summaries._run(db, gh, plain, sha="s2")
    assert len(plain.calls) == 1 and _owners(db, "s2") == [None]


def test_every_call_of_a_change_says_whose_key_it_went_out_on(db, gh):
    """Two replies the job could not use are two calls, and each row is its own call's."""
    _summaries._write(db)
    _summaries._read_it(gh)
    bad = e3("c03", "en")                                  # a reply over the length the job takes, as its own tests use
    world = _World(_Model(), {I: OWN}, {OWN: _Model(bad, bad)})
    _run(db, gh, world)
    assert [o for _, o, _ in _summaries._outcomes(db)] == ["invalid", "invalid"] and _owners(db, "s1") == [CUSTOMER, CUSTOMER]


def test_a_change_with_nothing_to_summarise_asks_for_no_key(db, gh):
    _summaries._write(db, author_is_bot=True)
    _summaries._read_it(gh)
    world = _World(_Model(), {I: OWN}, {OWN: _Model()})
    _run(db, gh, world)
    assert world.asked == [] and world.built == [], "a skipped change opened a customer's key"
    assert [o for _, o, _ in _summaries._outcomes(db)] == ["skipped"] and _owners(db, "s1") == [None]


# --- the seat is kept, and it is that key's ---------------------------------------------------------------

def test_an_own_client_is_built_once_for_a_key_and_again_when_the_key_is_typed_again(db, gh):
    for sha in ("a", "b", "c", "d"):
        _summaries._write(db, sha)
    _summaries._read_it(gh)
    world = _World(_Model(_good()), {I: OWN}, {OWN: _Model(_good(), _good()), OWN_AGAIN: _Model(_good())})
    _run(db, gh, world, "a")
    _run(db, gh, world, "b")
    assert world.built == [OWN] and len(world.own[OWN].calls) == 2, "a client per change, where one is kept"
    world.keys[I] = OWN_AGAIN
    _run(db, gh, world, "c")
    assert world.built == [OWN, OWN_AGAIN] and len(world.own[OWN_AGAIN].calls) == 1 and len(world.own[OWN].calls) == 2
    del world.keys[I]                                    # the installation removed its key
    _run(db, gh, world, "d")
    assert len(world.worker.calls) == 1 and _owners(db, "d") == [None]
    assert world.summariser._own == {}, "a key its installation removed is still held by the process"


def test_only_so_many_own_seats_are_kept_and_the_least_recently_used_goes_first(monkeypatch):
    monkeypatch.setattr(diary_summary_job, "OWN_SEATS_KEPT", 2)
    made: list = []
    keys = {1: "key-one", 2: "key-two", 3: "key-three"}
    summariser = Summariser(client_for=lambda: None, default_lang="en", own_key_for=lambda conn, inst: keys[inst],
                            own_client_for=lambda key: made.append(key) or object())
    first = summariser.seat(None, 1)
    summariser.seat(None, 2)
    assert summariser.seat(None, 1) is first and made == ["key-one", "key-two"]       # the control: kept, and used again
    summariser.seat(None, 3)
    assert list(summariser._own) == [1, 3], "the one used longest ago stayed, or more than the bound are kept"
    assert isinstance(summariser.seat(None, 2), OwnSeat) and made == ["key-one", "key-two", "key-three", "key-two"]


# --- one organisation's refusal is that organisation's ----------------------------------------------------

def test_a_customers_refused_key_makes_its_installation_wait_and_nobody_else(db, gh):
    now = [1000.0]
    _summaries._write(db, "s1")
    _summaries._write(db, "s2")
    other = _other(db, "o1")
    _summaries._read_it(gh)
    refused = _Model(_summaries._refusals()["401"])
    world = _World(_Model(_good()), {I: OWN}, {OWN: refused}, clock=lambda: now[0])
    with pytest.raises(queue.Later) as first:
        _run(db, gh, world, "s1")
    assert first.value.outcome.wait_s == diary_summary_job.ORGANISATION_REFUSAL_WAIT_S and len(refused.calls) == 1
    # ANOTHER INSTALLATION, on the worker's key, is summarised at once: kept in one place, the customer's refusal
    # held it for the hour.
    _run(db, gh, world, "o1", **other)
    assert len(world.worker.calls) == 1 and _summaries._ledger(db, "o1", R2)[0]["outcome"] == "ok"
    assert world.summariser.refused_until is None, "the operator's standing took a customer's refusal"
    # AND ITS OWN NEXT CHANGE WAITS THE TIME THAT IS LEFT, asking nobody.
    now[0] += 600
    reads = list(gh.calls)
    with pytest.raises(queue.Later) as second:
        _run(db, gh, world, "s2")
    assert second.value.outcome.wait_s == diary_summary_job.ORGANISATION_REFUSAL_WAIT_S - 600
    assert len(refused.calls) == 1 and gh.calls == reads and _summaries._ledger(db, "s2") == []


def test_the_operators_refusal_does_not_hold_an_installation_on_its_own_key(db, gh):
    _summaries._write(db, "s1")
    other = _other(db, "o1")
    _summaries._read_it(gh)
    world = _World(_Model(_summaries._refusals()["credit balance 400"]), {I: OWN}, {OWN: _Model(_good())})
    with pytest.raises(queue.Later):
        _run(db, gh, world, "o1", **other)
    assert world.summariser.refused_until is not None                # the control: the operator's key is being waited out
    _run(db, gh, world, "s1")
    assert len(world.own[OWN].calls) == 1 and _summaries._outcomes(db, "s1") == [(1, "ok", None)]


# --- a key that cannot be opened ---------------------------------------------------------------------------

def test_a_stored_key_that_cannot_be_opened_fails_the_job_with_its_reason_and_no_call_is_made(db, gh):
    _summaries._write(db)
    _summaries._read_it(gh)
    worker = _Model(_good())

    def refuse(conn, inst):
        raise WorkerError(f"installation {inst} stored a key of its own and this worker cannot open it")

    summariser = Summariser(client_for=lambda: worker, default_lang="en", own_key_for=refuse,
                            own_client_for=lambda key: _Model(_good()))
    with pytest.raises(WorkerError, match=f"installation {I} stored a key of its own"):
        _summaries._run(db, gh, None, summariser=summariser)
    assert worker.calls == [] and _summaries._ledger(db) == [] and _summaries._stored(db)["summary"] is None


def test_a_summariser_with_no_way_to_build_an_own_client_says_so_and_does_not_use_the_workers(db, gh):
    _summaries._write(db)
    _summaries._read_it(gh)
    worker = _Model(_good())
    summariser = Summariser(client_for=lambda: worker, default_lang="en", own_key_for=lambda conn, inst: OWN)
    with pytest.raises(WorkerError, match="no way to build a summary client"):
        _summaries._run(db, gh, None, summariser=summariser)
    assert worker.calls == []


# --- the worker's summariser, and the column ---------------------------------------------------------------

def test_the_workers_summariser_reads_own_keys_and_builds_an_own_client_with_no_backup(tmp_path, pair, monkeypatch):  # noqa: F811
    first, backup = "sk-ant-" + "not-a-real-first-key", "sk-ant-" + "not-a-real-backup-key"   # joined: no key-shaped literal
    for name, value in zip(ANTHROPIC_KEYS, (first, backup)):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(handler, "_STATE", {"settings": _settings(tmp_path, pair), "tokens": object()})
    summariser = handler._summariser()
    assert summariser.own_key_for is handler._own_key_of
    own, worker = summariser.own_client_for(OWN), summariser.client()
    keys = lambda c: (c._client.api_key, c._backup.api_key if c._backup is not None else None)  # noqa: E731
    assert keys(worker) == (first, backup)                              # the control: the worker's own client has both
    assert keys(own) == (OWN, None), "the operator's backup rides behind a customer's key"


def test_the_column_takes_customer_or_nothing(db):
    _summaries._write(db)
    insert = ("INSERT INTO summary_calls (installation_id, repository_id, sha, row_kind, source, attempt, outcome, key_owner) "
              "VALUES (%s, %s, 's1', 'pr', 'live', %s, 'ok', %s)")
    for attempt, word in enumerate(("operator", "", "Customer"), start=1):
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute(insert, (I, R, attempt, word))
    for attempt, word in enumerate((CUSTOMER, None), start=1):          # the control: its two values are taken
        db.execute(insert, (I, R, attempt, word))
