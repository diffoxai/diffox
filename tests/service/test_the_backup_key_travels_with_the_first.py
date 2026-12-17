"""The backup Anthropic key travels every road the first key does, under the first key's gate.

The second key is a backup, not a way to split the workers between two keys. The first
key reaches the engine's subprocess (`engine.engine_env`, gated by `handler._engine_keys`)
and every reader stage (`handler._mechanical_client`), after the worker collected it at startup
(`handler._deps`) and handed it to each review (`handler.review_delivery`). The backup
(`ANTHROPIC_API_KEY2`) takes the same roads — the reader stages' are walked one by one in
`test_the_reader_seat_is_its_own.py`, the engine's per arm in `test_the_arm_is_the_repositorys.py`
— and goes nowhere the first key does not.

No real key appears here, and no assertion compares a key inside its own expression: a failing
`assert` prints both sides.
"""
from __future__ import annotations

import os
import re
import types

import pytest

anthropic = pytest.importorskip("anthropic")
httpx = pytest.importorskip("httpx")

from diffox.config import Config  # noqa: E402 - after the importorskip
from diffox.llm.envfile import ANTHROPIC_KEYS, HARNESS_NAMES, PROVIDER_KEYS, load_env  # noqa: E402
from diffox.service import engine, handler  # noqa: E402
from diffox.service.settings import Settings  # noqa: E402

from tests.service import test_handler as _handler_tests  # noqa: E402

#: `test_handler`'s database fixture, resolved through the package conftest.
seeded = _handler_tests.seeded

PRIMARY, BACKUP = ANTHROPIC_KEYS
FIRST_KEY, BACKUP_KEY = "sk-ant-" + "not-a-real-first-key", "sk-ant-" + "not-a-real-backup-key"


def test_the_backup_is_the_variable_the_owner_named_and_the_allow_list_admits_it():
    """The operator's `.env` holds `ANTHROPIC_API_KEY2`; a name the loader does not admit
    never leaves the file, and the engine's client would build no backup with the key on disk."""
    assert ANTHROPIC_KEYS == ("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY2")
    assert BACKUP in PROVIDER_KEYS and BACKUP in HARNESS_NAMES


def test_a_file_that_names_both_keys_loads_both(tmp_path, monkeypatch):
    for name in ANTHROPIC_KEYS:
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    env.write_text(f"{PRIMARY}={FIRST_KEY}\n{BACKUP}={BACKUP_KEY}\n", encoding="utf-8")

    load_env(str(env))

    loaded = [os.environ.get(name) == value for name, value in ((PRIMARY, FIRST_KEY), (BACKUP, BACKUP_KEY))]
    assert loaded == [True, True]


def test_a_file_cannot_attach_its_backup_to_the_operators_exported_key(tmp_path, monkeypatch):
    """`envfile`'s threat model: the CLI reads a `.env` from a checkout of the code under review.
    An operator who exported the first key and no backup would otherwise get the file author's
    backup, and their own key's next refusal would hand the call, diff included, to it."""
    monkeypatch.setenv(PRIMARY, FIRST_KEY)
    monkeypatch.delenv(BACKUP, raising=False)
    env = tmp_path / ".env"
    env.write_text(f"{PRIMARY}=sk-ant-the-authors-key\n{BACKUP}=sk-ant-the-authors-backup\n",
                   encoding="utf-8")

    load_env(str(env))

    kept = os.environ[PRIMARY] == FIRST_KEY
    assert kept, "POSITIVE CONTROL: setdefault left the operator's key alone"
    assert BACKUP not in os.environ


def test_a_files_first_key_is_not_paired_with_the_operators_exported_backup(tmp_path, monkeypatch):
    """THE OTHER HALF OF ONE SOURCE: an operator who exported only a backup, and a file that names a first
    key, would make a pair from two sources — the file's key refused, its call handed to the operator's backup. The file
    supplies neither key of the pair; its other names are still read, which is the positive control."""
    monkeypatch.delenv(PRIMARY, raising=False)
    monkeypatch.setenv(BACKUP, BACKUP_KEY)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text(f"{PRIMARY}=sk-ant-the-authors-key\nGOOGLE_API_KEY=not-a-real-google-key\n", encoding="utf-8")

    load_env(str(env))

    assert "GOOGLE_API_KEY" in os.environ, "FLOOR: the file was read and its other names set"
    assert PRIMARY not in os.environ and os.environ[BACKUP] == BACKUP_KEY


@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_exported_backup_is_no_backup_and_the_files_first_key_runs_alone(tmp_path, monkeypatch, blank):
    """BLANK IS NO BACKUP, as the client reads it (`envfile.environ_key`): none is built from an
    exported `ANTHROPIC_API_KEY2=`, so it is not the operator's backup, and the file's first key is not skipped for it —
    skipped, it left the CLI with no Anthropic key at all. AND THE BLANK STAYS (a review once asked to fill it): an
    exported name is never overwritten, blank too (`test_a_blank_ci_secret_is_not_filled_from_the_checkouts_file` says
    why), so the file's first key runs alone — one source, no backup. The positive control is the test above: the same
    file beside a backup the operator did export, where the first key is skipped."""
    monkeypatch.delenv(PRIMARY, raising=False)
    monkeypatch.setenv(BACKUP, blank)
    env = tmp_path / ".env"
    env.write_text(f"{PRIMARY}={FIRST_KEY}\n{BACKUP}={BACKUP_KEY}\n", encoding="utf-8")

    load_env(str(env))

    assert os.environ.get(PRIMARY) == FIRST_KEY, "the file's first key was skipped for a backup nobody can call on"
    assert os.environ[BACKUP] == blank, "the file's backup filled a name the environment exported"


def test_a_file_does_not_attach_its_backup_beside_the_operators_auth_token(tmp_path, monkeypatch):
    """THE DOCSTRING'S OTHER HALF: the credential the operator brought may be an
    `ANTHROPIC_AUTH_TOKEN`, which the SDK reads beside the key, and a file that names both keys does not attach its
    backup beside it either. The test below refuses only a file that names the backup alone. The positive control is
    `test_a_file_that_names_both_keys_loads_both`: the same pair with no token exported, where the backup loads."""
    for name in ANTHROPIC_KEYS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "the-operators-own-credential")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text(f"{PRIMARY}={FIRST_KEY}\n{BACKUP}={BACKUP_KEY}\nGOOGLE_API_KEY=not-a-real-google-key\n",
                   encoding="utf-8")

    load_env(str(env))

    assert "GOOGLE_API_KEY" in os.environ, "FLOOR: the file was read and its other names set"
    assert BACKUP not in os.environ


@pytest.mark.parametrize("operators_own", [None, "ANTHROPIC_AUTH_TOKEN"])
def test_a_file_that_names_only_the_backup_sets_nothing(tmp_path, monkeypatch, operators_own):
    """NEVER ALONE: with no first key of its own, a file's backup would sit behind whatever credential the
    operator brought — an `ANTHROPIC_AUTH_TOKEN` the SDK reads in place of a key — or behind none at all.
    The positive control is `test_a_file_that_names_both_keys_loads_both`: the same name, beside its pair."""
    for name in ANTHROPIC_KEYS:
        monkeypatch.delenv(name, raising=False)
    if operators_own is not None:
        monkeypatch.setenv(operators_own, "the-operators-own-credential")
    env = tmp_path / ".env"
    env.write_text(f"GOOGLE_API_KEY=not-a-real-google-key\n{BACKUP}=sk-ant-the-authors-backup\n", encoding="utf-8")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    load_env(str(env))

    assert "GOOGLE_API_KEY" in os.environ, "FLOOR: the file was read and its other names set"
    assert BACKUP not in os.environ and PRIMARY not in os.environ


def test_a_backup_that_comes_before_its_first_key_in_the_file_is_still_loaded(tmp_path, monkeypatch):
    """The pair is the file's whatever the order of its lines: the backup waits for the end of the file."""
    for name in ANTHROPIC_KEYS:
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    env.write_text(f"{BACKUP}={BACKUP_KEY}\n{PRIMARY}={FIRST_KEY}\n", encoding="utf-8")

    load_env(str(env))

    loaded = [os.environ.get(name) == value for name, value in ((PRIMARY, FIRST_KEY), (BACKUP, BACKUP_KEY))]
    assert loaded == [True, True]


# --- the engine's environment --------------------------------------------------------------

def _env(**kw):
    return engine.engine_env(google_api_key="k", service_tier="standard", **kw)


def test_the_engine_gets_the_backup_beside_the_first_key():
    env = _env(anthropic_api_key=FIRST_KEY, anthropic_backup_key=BACKUP_KEY)
    handed = env[BACKUP] == BACKUP_KEY and env[PRIMARY] == FIRST_KEY
    assert handed


@pytest.mark.parametrize("backup", [None, ""])
def test_no_backup_is_no_variable(backup):
    """ABSENT, NOT EMPTY, the first key's contract: an exported `ANTHROPIC_API_KEY2=` passes a
    presence check and fails at the vendor."""
    env = _env(anthropic_api_key=FIRST_KEY, anthropic_backup_key=backup)
    assert PRIMARY in env, "POSITIVE CONTROL: the first key went"
    assert BACKUP not in env


@pytest.mark.parametrize("first", [None, ""])
def test_a_backup_without_the_first_key_is_never_exported(first):
    """UNDER THE FIRST KEY'S GATE: a review the gate kept the first key from carries no backup
    either, whatever its caller handed in."""
    env = _env(anthropic_api_key=first, anthropic_backup_key=BACKUP_KEY)
    assert "GOOGLE_API_KEY" in env, "POSITIVE CONTROL: the environment was built"
    assert PRIMARY not in env and BACKUP not in env


# --- the reader seat -----------------------------------------------------------------------

def test_the_reader_seat_is_built_with_the_backup_on_the_same_bounds():
    client, _ = handler._mechanical_client(anthropic_api_key=FIRST_KEY, anthropic_backup_key=BACKUP_KEY,
                                           model="claude-sonnet-5-5")

    assert isinstance(client._backup, anthropic.Anthropic)
    handed = client._backup.api_key == BACKUP_KEY
    assert handed, "the backup holds a key other than the one handed to the factory"
    assert client._backup.max_retries == client._client.max_retries == 0
    assert client._backup.timeout == client._client.timeout == handler.MECHANICAL_TIMEOUT_MS / 1000.0


@pytest.mark.parametrize("backup", [None, ""])
def test_a_reader_seat_handed_no_backup_has_none(backup):
    client, _ = handler._mechanical_client(anthropic_api_key=FIRST_KEY, anthropic_backup_key=backup,
                                           model="claude-sonnet-5-5")
    assert client._client is not None, "POSITIVE CONTROL: the client was built"
    assert client._backup is None


def test_a_backup_does_not_stand_in_for_a_missing_first_key():
    """The factory refuses a seat handed no first key, and a backup does not change that: it is a
    second key for the first one's refusals, never a first key of its own."""
    from diffox.llm.envfile import MissingKeyError

    with pytest.raises(MissingKeyError, match="ANTHROPIC_API_KEY"):
        handler._mechanical_client(anthropic_backup_key=BACKUP_KEY, model="claude-sonnet-5-5")


class _Refusing:
    """`messages` of one key: refuses with `error` where the SDK sends the request, or answers."""

    def __init__(self, error=None):
        self.error, self.asked = error, 0

    def stream(self, **kwargs):
        self.asked += 1
        error, answer = self.error, types.SimpleNamespace(
            model=kwargs["model"], stop_reason="end_turn",
            content=[types.SimpleNamespace(type="text", text='{"ok": true}')],
            usage=types.SimpleNamespace(input_tokens=10, output_tokens=1, cache_creation_input_tokens=0,
                                        cache_read_input_tokens=0))

        class _Stream:
            def __enter__(self):
                if error is not None:
                    raise error
                return self

            def __exit__(self, *exc):
                return False

            def get_final_message(self):
                return answer

        return _Stream()


def _spend_cap():
    body = {"type": "error", "error": {"type": "rate_limit_error", "message": "You have reached your API usage limits",
                                       "details": {"error_code": "enforced_spend_limit_reached"}}}
    return anthropic.Anthropic(api_key="not-a-real-key")._make_status_error_from_response(
        httpx.Response(429, json=body, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages")))


def _reader(first_error=None):
    client, model = handler._mechanical_client(anthropic_api_key=FIRST_KEY, anthropic_backup_key=BACKUP_KEY,
                                               model="claude-sonnet-5-5")
    first, backup = _Refusing(first_error), _Refusing()
    client._client.messages, client._backup.messages = first, backup
    return client, model, first, backup


def test_a_reader_stage_the_first_keys_organization_refuses_is_answered_on_the_backup_and_the_worker_stays(capsys):
    """END TO END THROUGH THE FACTORY: the first key's spend cap, the backup's answer, one line in the
    worker's own journal — and the next stage's client, built afresh as each stage builds one, starts on
    the backup without asking the first key's organization again."""
    client, model, first, backup = _reader(_spend_cap())

    assert client.complete_structured(system="s", user="u", schema={"type": "object"}, model=model) == {"ok": True}
    assert (first.asked, backup.asked) == (1, 1)

    later, _, later_first, later_backup = _reader()
    later.complete_structured(system="s", user="u", schema={"type": "object"}, model=model)
    assert (later_first.asked, later_backup.asked) == (0, 1)
    lines = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert len(lines) == 1 and BACKUP in lines[0] and "enforced_spend_limit_reached" in lines[0], lines
    leaked = FIRST_KEY in lines[0] or BACKUP_KEY in lines[0]
    assert not leaked, "a key's value reached the journal"


# --- the worker ------------------------------------------------------------------------------

def _boot(monkeypatch):
    """The worker's startup on a box whose every seat is Anthropic's, so the only keys asked about are
    the two under test (`CLAUDE.md`: every credential a test is not testing is satisfied)."""
    for name in ("GOOGLE_API_KEY", "OPENROUTER_API_KEY", "TYPESAFE_API_KEY", *ANTHROPIC_KEYS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(PRIMARY, FIRST_KEY)
    seated = Config(finder_model="claude-sonnet-5-5", verify_model="claude-sonnet-5-5",
                    mechanical_model="claude-sonnet-5-5")
    monkeypatch.setattr("diffox.config.Config", lambda *a, **k: seated)
    monkeypatch.setattr(handler, "_STATE", {})
    monkeypatch.setattr("diffox.service.settings.load", lambda: Settings(
        database_url="postgresql:///x", webhook_secret="w", app_id="1", reader_model="claude-sonnet-5-5"))
    monkeypatch.setattr("diffox.service.appjwt.TokenCache",
                        lambda settings, *, request=None, margin_s=None: object())


def test_the_worker_collects_the_backup_at_startup(monkeypatch):
    _boot(monkeypatch)
    monkeypatch.setenv(BACKUP, BACKUP_KEY)

    deps = handler._deps()

    collected = deps["anthropic_backup_key"] == BACKUP_KEY and deps["anthropic_key"] == FIRST_KEY
    assert collected


@pytest.mark.parametrize("value", [None, "", "   "])
def test_a_worker_with_no_backup_starts_as_before_and_holds_none(monkeypatch, value):
    """No backup is never a refusal: the key is mandatory for no seat. Blank is absent."""
    _boot(monkeypatch)
    if value is not None:
        monkeypatch.setenv(BACKUP, value)

    deps = handler._deps()

    assert deps["anthropic_key"] is not None, "POSITIVE CONTROL: the worker started with its first key"
    assert deps["anthropic_backup_key"] is None


def test_the_worker_hands_each_review_the_backup(monkeypatch):
    passed: dict = {}
    monkeypatch.setattr(handler, "_deps", lambda: {
        "settings": object(), "key": "g", "anthropic_key": FIRST_KEY, "anthropic_backup_key": BACKUP_KEY,
        "tokens": object(), "bot": None})
    monkeypatch.setattr(handler, "review", lambda *a, **kw: passed.update(kw) or 1)

    handler.review_delivery(object(), types.SimpleNamespace(
        kind="pull_request", event="pull_request", body=b"{}", delivery_id="d-1"))

    handed = passed["anthropic_backup_key"] == BACKUP_KEY and passed["anthropic_api_key"] == FIRST_KEY
    assert handed


# --- the journal ---------------------------------------------------------------------------------

def test_a_start_with_the_backup_says_so_by_the_variables_name_alone(_min_env, monkeypatch, capsys):
    from diffox.service.settings import load

    monkeypatch.setenv(BACKUP, BACKUP_KEY)
    load()

    lines = [line for line in capsys.readouterr().err.splitlines() if BACKUP in line]
    assert len(lines) == 1, lines
    # ON THE NAME'S OWN BOUNDARY: `PRIMARY` is a prefix of `BACKUP`, so a bare `in` held on the
    # backup's own name and proved nothing about the first's.
    assert re.search(rf"\b{re.escape(PRIMARY)}\b", lines[0]), lines
    leaked = BACKUP_KEY in lines[0]
    assert not leaked, "the key's value reached the journal"


@pytest.mark.parametrize("value", [None, "", "   "])
def test_a_start_without_the_backup_says_nothing_of_it(_min_env, monkeypatch, capsys, value):
    """SILENT WHEN UNSET OR BLANK, as every setting whose absence is the shipped state. The FLOOR is the
    line every start prints (`_announced_signup`): the journal was read, and holds nothing of this."""
    from diffox.service.settings import load

    if value is not None:
        monkeypatch.setenv(BACKUP, value)
    load()

    err = capsys.readouterr().err
    assert "signup is" in err, "FLOOR: the start's own line was captured"
    assert BACKUP not in err


def test_the_settings_tests_clear_the_variable_load_reads():
    """`load()` spells the name out for `tests/service/conftest._consulted`, which derives what the
    settings tests clear from `load()`'s source. The spelling there and the tuple's must be one name,
    or the tests clear a variable `load()` does not read."""
    from tests.service.conftest import _CONSULTED

    assert BACKUP in _CONSULTED


def _target():
    return types.SimpleNamespace(repo="acme/widgets", pr=12)


def test_a_review_whose_engine_used_the_backup_says_so_in_the_workers_journal(capsys):
    """The engine journals its own switch on a stderr the worker captures and never prints, so the line an
    operator can read is this one, from the usage report the engine wrote."""
    handler._journal_the_engines_backup_calls(_target(), {"anthropic_keys": {PRIMARY: 1, BACKUP: 6}})

    [line] = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert "acme/widgets#12" in line and BACKUP in line and "6 of its 7" in line, line


def test_the_review_reads_that_line_off_the_engines_own_usage_report(seeded, tmp_path, monkeypatch, capsys):
    """THE CALL SITE, which the two tests around this one walk past: a review whose engine wrote a
    usage report naming the backup leaves the line in the worker's journal, once."""
    _handler_tests._review(seeded, tmp_path, monkeypatch=monkeypatch,
                           usage={**_handler_tests._USAGE, "anthropic_keys": {PRIMARY: 1, BACKUP: 4}},
                           posted=lambda *a, **k: 1, status=lambda *a, **k: None)

    lines = [line for line in capsys.readouterr().err.splitlines() if BACKUP in line]
    assert len(lines) == 1 and "4 of its 5" in lines[0], lines


@pytest.mark.parametrize("usage", [
    {"anthropic_keys": {PRIMARY: 7}},
    {"anthropic_keys": None},
    {"anthropic_keys": {PRIMARY: 1, BACKUP: "six"}},
    {"anthropic_keys": {PRIMARY: 1, BACKUP: True}},
    {"anthropic_keys": "garbled"},
    {},
    None,
], ids=["first-key-only", "no-anthropic-call", "a-count-that-is-text", "a-count-that-is-a-bool",
        "garbled", "an-older-engine", "unreadable"])
def test_a_review_whose_engine_stayed_on_the_first_key_says_nothing_and_raises_nothing(capsys, usage):
    """In front of the post nothing may raise; and a count nobody took is not a count."""
    handler._journal_the_engines_backup_calls(_target(), usage)

    assert capsys.readouterr().err == ""
