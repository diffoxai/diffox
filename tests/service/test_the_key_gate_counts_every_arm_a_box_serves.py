"""The worker's startup key gate counts every seat of every arm the box serves, and the refusal names the key.

`provider_keys_needed` is the derivation the gate demands each key by, and `_engine_keys` is read off it to decide
which keys a review's engine may carry, the Anthropic key among them. A seat the gate did not count would let a worker
start, pass the gate and fail every review on the arm at that seat's first call.

Until 2026-11-25 this file's first tests held the second finder of a union arm — and ultra-lean's second seat — to the
gate (`handler._second_seats`). Both left `Config` with the lens engine's settings that day (step 6b-5), so no arm can
name one, and those tests went with them; the judgment seat's own gate, over its pair of keys, went on 2026-11-23 with
that seat.
"""
from __future__ import annotations

import pytest

from diffox import arms as arms_mod
from diffox.config import Config
from diffox.service.handler import provider_keys_needed
from diffox.service.settings import Settings


def _settings(**over):
    return Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                    **{"reader_model": "claude-sonnet-5-5", **over})


# --- the worker's start ------------------------------------------------------------------

def _boot(monkeypatch, settings):
    from diffox.service import handler

    monkeypatch.setattr(handler, "_STATE", {})
    monkeypatch.setattr("diffox.service.settings.load", lambda: settings)
    monkeypatch.setattr("diffox.service.appjwt.TokenCache",
                        lambda settings, *, request=None, margin_s=None: object())
    return handler


@pytest.fixture
def anthropic_only(monkeypatch):
    """Every seat the gate counts on Anthropic — the deployment's own, the reader's and the arms' — so that the
    only key left to ask about is Anthropic's, and removing it tests that gate and not another's
    (`CLAUDE.md`: a test isolates one variable). Built BEFORE the patch, which would otherwise recurse."""
    from diffox.config import Config

    for name in ("GOOGLE_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    monkeypatch.setenv("GOOGLE_API_KEY", "g")
    seated = Config(finder_model="claude-sonnet-5-5", verify_model="claude-sonnet-5-5",
                    mechanical_model="claude-sonnet-5-5")
    monkeypatch.setattr("diffox.config.Config", lambda *a, **k: seated)


# --- the arm an installation can choose, once the box offers it ---------------------------

@pytest.mark.parametrize("ultra_arm", [None, "look-ultra"])
def test_a_box_that_offers_ultra_demands_the_seats_ultra_spends(ultra_arm):
    """The edition's finder, and nothing else this box serves here reaches it: every shipped seat and the reader
    are on another Anthropic model, so the finder in the list is the switch's doing and nobody else's. Unset, the
    edition is the code's ultra arm (`products.ARM_OF`; one engine everywhere since 2026-11-20), read off the code
    and not typed; named, it is `look-ultra`, the one arm an operator may name since ultra-lean was deleted on
    2026-11-23 — the same arm as unset today, reached through the setting rather than the code."""
    from diffox.service import products

    edition = {} if ultra_arm is None else {"ultra_arm": ultra_arm}
    finder = arms_mod.ARMS[ultra_arm or products.ARM_OF[products.ULTRA]]["finder_model"]
    other = next(model for model in ("claude-sonnet-5-5", "claude-opus-5-5") if model != finder)
    seated = Config(finder_model=other, verify_model=other, mechanical_model=other)
    assert finder not in provider_keys_needed(seated, _settings(reader_model=other, **edition))["ANTHROPIC_API_KEY"], \
        "POSITIVE CONTROL: without the switch nothing here spends the edition's finder"
    assert finder in provider_keys_needed(seated, _settings(reader_model=other, ultra_selectable=True,
                                                            **edition))["ANTHROPIC_API_KEY"]


def test_a_worker_on_a_box_that_offers_ultra_starts_on_anthropics_key_alone(monkeypatch, anthropic_only):
    """NOBODY NEEDS TO HAVE CHOSEN ULTRA YET: the switch is the box saying it serves it, so the worker demands at
    startup every key the edition spends. Until 2026-10-23 that was the judgment seat's pair as well, TypeSafe's or
    the gateway's; the edition runs only an arm whose every seat is Anthropic's now (`settings._refuse_an_ultra_arm`),
    so the worker that offers it holds Anthropic's key and nothing else. THE CONTROL is the same box without that key —
    refused, naming it, so the start is the key's doing and not a gate that cannot fire here."""
    handler = _boot(monkeypatch, _settings(ultra_selectable=True))
    assert handler._deps() is handler._STATE
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    handler = _boot(monkeypatch, _settings(ultra_selectable=True))
    with pytest.raises(handler.MissingProviderKey) as caught:
        handler._deps()
    assert "ANTHROPIC_API_KEY" in str(caught.value)


def test_a_box_that_does_not_offer_ultra_needs_neither_key_for_it(monkeypatch, anthropic_only):
    """The same worker, the same keys, the switch off — it starts."""
    handler = _boot(monkeypatch, _settings())
    assert handler._deps() is handler._STATE


# --- and the refusal reaches the operator's journal BY NAME -------------------------------

def _start(monkeypatch, capsys):
    """The worker's own entry point over the handler `diffox-worker@.service` names, with the loop replaced:
    what comes back is the exit code, whether the loop was entered, and what the journal was told."""
    from diffox.service import worker

    entered = []
    monkeypatch.setattr(worker, "run_forever", lambda *a, **k: entered.append(True))
    monkeypatch.setattr("diffox.service.appjwt.app_jwt", lambda settings: "a.signed.jwt")
    # `main` installs SIGTERM/SIGINT handlers for the loop it is about to enter; this is not that process.
    monkeypatch.setattr("signal.signal", lambda *a, **k: None)
    try:
        code = worker.main(["--handler", "diffox.service.handler:review_delivery"])
    except SystemExit as stopped:
        code = stopped.code
    return code, entered, capsys.readouterr().err


def test_a_worker_that_refuses_to_start_tells_the_journal_WHICH_key(monkeypatch, capsys, anthropic_only):
    """🔴 THE REFUSAL REACHED THE JOURNAL AS A CLASS NAME. `MissingProviderKey` was a `RuntimeError`, and
    `worker._describe` gives an exception that is not a `WorkerError` its class and nothing else — so the worker
    that could not start said `is not ready to run: MissingProviderKey` and left the operator to guess which of
    four names to go and set. `test_worker.py` pins "the message names the setting" with a `WorkerError` it
    raises itself; the gate's REAL exception was never one (`CLAUDE.md`: a fixture is verified against a real
    artifact). Found writing the README step that tells an operator the worker names the key.

    THROUGH `worker.main` and the unit's own handler path, a finder's own key missing. (The judgment seat's gate over its
    pair was the gate's second raise until that seat was deleted on 2026-11-23.) The box's default is diffox's own arm, whose
    every seat is Anthropic's (the board arm was, until the lens arms were deleted on 2026-11-24)."""
    _boot(monkeypatch, _settings(default_arm=arms_mod.DEFAULT))
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    code, entered, journal = _start(monkeypatch, capsys)
    assert (code, entered) == (2, []), "POSITIVE CONTROL: it refused, and before the loop"
    assert "ANTHROPIC_API_KEY" in journal, journal


def test_and_the_same_worker_with_its_keys_enters_the_loop(monkeypatch, capsys, anthropic_only):
    """POSITIVE CONTROL for the one above: the same entry point, the same box, a key for the seat — it starts,
    so the refusal there was the missing key's and not the test's own wiring."""
    _boot(monkeypatch, _settings(default_arm=arms_mod.DEFAULT))
    code, entered, journal = _start(monkeypatch, capsys)
    assert entered == [True], journal
    assert "is not ready to run" not in journal


def test_the_startup_gates_count_EVERY_arm_an_installation_can_choose(monkeypatch):
    """THE GATE AND THE VALUE IT SELECTS SEARCH ONE SET (`CLAUDE.md`). `products.choose` can answer any arm
    in `products.ARM_OF`, so the arms the two startup gates demand keys for are that same mapping's values —
    not the one product there happens to be today. Naming `ARM_OF[ULTRA]` alone would let a second product
    past both gates: selectable, chosen, and failing at its first call."""
    from diffox.service import handler, products

    monkeypatch.setitem(arms_mod.ARMS, "probe-second-product", dict(arms_mod.ARMS[arms_mod.DEFAULT]))
    monkeypatch.setitem(products.ARM_OF, "second", "probe-second-product")
    served = handler._arms_served(_settings(ultra_selectable=True))
    assert set(products.ARM_OF.values()) <= set(served), served
    off = handler._arms_served(_settings())
    assert not set(products.ARM_OF.values()) & set(off), "POSITIVE CONTROL: none of them without the switch"
