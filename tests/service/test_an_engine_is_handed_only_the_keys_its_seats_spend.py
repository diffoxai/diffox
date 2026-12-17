"""A review's engine is handed a provider key only where that review's own seats spend it (2026-10-23).

The worker holds every key its box serves anything with — the gateway's, Google's, Anthropic's — and handed all of them
to every review's engine, though only the Anthropic key was gated by the review's seats (`handler._seats_reach_anthropic`,
read off the one derivation below from 2026-10-23 until 2026-11-25, when it was deleted for want of a caller).
The privacy page names Anthropic alone, and no call goes through OpenRouter any more, so a review's engine on
the look — diffox's arm or diffox ultra's — carries Anthropic's key and no other: nothing in it can reach the gateway or
Google, whatever it is asked. A benchmark's arm keeps the keys its seats spend.

THE ARMS OFF THE LOOK ARE THIS FILE'S OWN SINCE 2026-11-24 (`PROBES`, `_probe_arms`): the lens arms that stood here —
`sonnet-5.5-board` on Anthropic, `luna` on the gateway, `strongfinder` with one seat on each — were deleted that day, and
each probe names every seat it moves, so `Config()`'s defaults do not decide what it spends.

`handler._engine_keys` is the one derivation: the keys `provider_keys_needed` names for the review's own configuration —
the derivation the worker's startup gate demands them by. It added the judgment seat's pair (TypeSafe's key or the
gateway's) where that seat was on the wire, until the seat was deleted on 2026-11-23: a worker that still holds
`TYPESAFE_API_KEY` hands it to no engine.
"""
from __future__ import annotations

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.service import handler  # noqa: E402 - after the importorskip
from tests.service import test_handler as th  # noqa: E402

ANTHROPIC, GATEWAY, TYPESAFE = "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "TYPESAFE_API_KEY"

#: Arms registered for every test of this file (`_probe_arms`), each naming every seat it moves. (The Anthropic probe also
#: named the lens engine, `pipeline`, until that field left `Config` on 2026-11-25; an arm naming it is refused now.)
PROBES = {
    "probe-every-seat-on-anthropic": {"finder_model": "claude-sonnet-5-5", "verify_model": "claude-sonnet-5-5",
                                      "mechanical_model": "claude-sonnet-5-5"},
    "probe-every-seat-on-the-gateway": {"finder_model": "openai/gpt-5.6-luna", "verify_model": "openai/gpt-5.6-luna",
                                        "mechanical_model": "openai/gpt-5.6-luna"},
    "probe-one-seat-on-each": {"finder_model": "claude-sonnet-5-5", "verify_model": "openai/gpt-5.6-luna",
                               "mechanical_model": "openai/gpt-5.6-luna"},
}


@pytest.fixture(autouse=True)
def _probe_arms(monkeypatch):
    from diffox import arms

    for name, overrides in PROBES.items():
        monkeypatch.setitem(arms.ARMS, name, overrides)


@pytest.mark.parametrize("arm, keys", [
    pytest.param("look", {ANTHROPIC}, id="look"),
    pytest.param("look-ultra", {ANTHROPIC}, id="look-ultra"),
    pytest.param("probe-every-seat-on-anthropic", {ANTHROPIC}, id="every seat on Anthropic"),
    pytest.param("probe-every-seat-on-the-gateway", {GATEWAY}, id="every seat on the gateway"),
    pytest.param("probe-one-seat-on-each", {ANTHROPIC, GATEWAY}, id="one seat on each"),
    # `Config()` UNTOUCHED: the look since 2026-11-24 (step 6b-3), on Anthropic; the lens engine's gateway seats until then.
    pytest.param(None, {ANTHROPIC}, id="config untouched"),
])
def test_an_engine_is_handed_the_keys_its_seats_spend_and_no_other(arm, keys):
    """Google's key is in no set: no arm in the registry names a `gemini-` seat, which is the only one it serves (the
    gateway serves `google/`). TypeSafe's is in none either: no seat spends it since the judgment seat was deleted."""
    assert handler._engine_keys(arm) == keys


# --- through the review, to the engine's own environment ---------------------------------------------------------------

seeded = th.seeded
#: The operator's, which the tests below run on (`operator_key`): a review on its account's own key spends that one key,
#: and an arm that spends another is refused (`test_a_review_runs_on_its_installations_own_key`).
KEY = "sk-ant-not-a-real-key"


def _engine_env(conn, work, monkeypatch, settings) -> dict:
    """The environment the engine of one review of acme/widgets pull request 12 was started with, by a worker that
    holds EVERY key."""
    envs = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        envs.append(env)
        return th._runner(work, usage=th._USAGE)(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    th._review(conn, work, monkeypatch=monkeypatch, usage=th._USAGE, settings=settings, anthropic_api_key=KEY,
               openrouter_api_key="or-key", run_override=_run, status=lambda *a, **k: None)
    engine = [env for env in envs if env and "GOOGLE_API_KEY" in env]
    assert engine, "POSITIVE CONTROL: the engine ran"
    return engine[0]


@pytest.mark.usefixtures("operator_key")
def test_a_look_review_s_engine_carries_anthropic_s_key_and_no_other(seeded, tmp_path, monkeypatch):
    """Google's name is still exported, EMPTY: a real variable wins over a customer's `.env` in the clone
    (`engine.engine_env`), so the empty one keeps theirs out, and it is not ours."""
    env = _engine_env(seeded, tmp_path, monkeypatch, th._Settings(default_arm="look"))
    assert env[ANTHROPIC] == KEY
    assert GATEWAY not in env and TYPESAFE not in env, sorted(name for name in env if name.endswith("_API_KEY"))
    assert env["GOOGLE_API_KEY"] == "", "Google's name holds nothing of ours"


@pytest.mark.usefixtures("operator_key")
def test_the_control_is_a_review_whose_seats_spend_the_others(seeded, tmp_path, monkeypatch):
    """POSITIVE CONTROL, by the same worker and the same keys: an arm with one seat on each spends Anthropic's key and the
    gateway's, and a repository on the gateway spends the gateway's and not Anthropic's — each is handed what it spends.
    Settings made by hand, since neither is one a box may set any more. (A lens arm beside the deployment's judgment seat
    was this control, handed TypeSafe's key too, until the seat was deleted on 2026-11-23.)"""
    both = _engine_env(seeded, tmp_path, monkeypatch, th._Settings(default_arm="probe-one-seat-on-each"))
    assert (both[ANTHROPIC], both[GATEWAY]) == (KEY, "or-key") and TYPESAFE not in both


@pytest.mark.usefixtures("operator_key")
def test_a_repository_on_the_gateway_is_handed_the_gateway_s_key_and_not_anthropic_s(seeded, tmp_path, monkeypatch):
    env = _engine_env(seeded, tmp_path, monkeypatch,
                      th._Settings(arm_repos=(("acme/widgets", "probe-every-seat-on-the-gateway"),)))
    assert env[GATEWAY] == "or-key" and ANTHROPIC not in env and TYPESAFE not in env


def test_a_look_review_on_its_account_s_own_key_carries_it_and_no_other(seeded, tmp_path, monkeypatch):
    """THE REVIEW EVERY ACCOUNT RUNS: the worker holds every key of the operator's, and the engine is handed the account's
    Anthropic key alone — not the operator's, and nothing of the gateway's."""
    env = _engine_env(seeded, tmp_path, monkeypatch, th._Settings(default_arm="look"))
    assert env[ANTHROPIC] == th.HELD_KEY != KEY
    assert GATEWAY not in env and TYPESAFE not in env and env["GOOGLE_API_KEY"] == ""
