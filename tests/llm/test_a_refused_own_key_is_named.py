"""The engine names the vendor's refusal of the key itself, so the worker can tell an account what to do about its own key.

Step 4 of the own-key program (2026-11-25). A review on the account's own Anthropic key that Anthropic refuses ran into one
of two things the account mends in its own console: the key is not accepted (401, 403), or its organisation has nothing
left to spend (a billing error, a spent credit balance, a spend limit, the spend cap). `llm.client.key_refusal` says
which, by the same predicates the operator's failover reads (`refuses_organisation`), and `diffox review` exits with a
code of its own for each (`harness/cli.KEY_REFUSAL_EXITS`) — the one thing the worker reads, because the engine's stderr
is a traceback it masks for the journal.

THE REFUSALS ARE THE SDK'S OWN, built the way it builds them (`test_a_refused_key_hands_the_call_to_the_backup._vendor`).
"""
from __future__ import annotations

import json

import pytest

anthropic = pytest.importorskip("anthropic")
httpx = pytest.importorskip("httpx")

from diffox.harness import cli  # noqa: E402 - after the importorskip
from diffox.llm.client import KEY_NO_CREDIT, KEY_REFUSALS, KEY_REFUSED, key_refusal  # noqa: E402

from tests.llm.test_a_refused_key_hands_the_call_to_the_backup import NOT_REFUSALS, REFUSALS, _VENDOR_TEXT  # noqa: E402

#: What each refusal of the key's organisation is to the account that owns the key.
_SAID = {
    "authentication 401": KEY_REFUSED,
    "permission 403": KEY_REFUSED,
    "billing 402": KEY_NO_CREDIT,
    "the credit balance at zero": KEY_NO_CREDIT,
    "a spend limit somebody set": KEY_NO_CREDIT,
    "a workspace's spend limit": KEY_NO_CREDIT,
    "spend cap 429": KEY_NO_CREDIT,
    # A RATE LIMIT IS NOT THE KEY'S: waiting is what fixes it, and the account has nothing to mend.
    "rate limit past the retries": None,
}


def test_every_refusal_the_failover_reads_is_named_here_too():
    """THE ONE SET, SPLIT IN TWO: every case the backup's failover is held to is answered here, so a refusal added
    there cannot reach a customer's pull request as an ordinary failure without this file naming it."""
    assert set(_SAID) == set(REFUSALS), set(_SAID) ^ set(REFUSALS)
    assert set(_SAID.values()) - {None} == set(KEY_REFUSALS)


@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_a_refusal_of_the_key_is_named_by_what_its_owner_does_about_it(case):
    assert key_refusal(REFUSALS[case]()) == _SAID[case]


@pytest.mark.parametrize("case", sorted(NOT_REFUSALS))
def test_a_failure_that_is_not_the_keys_is_not_named(case):
    assert key_refusal(NOT_REFUSALS[case]()) is None


def test_a_refusal_raised_from_inside_another_error_is_still_named():
    """The look's stages are free to wrap what the client raised; the chain is followed, and only the vendor's answer
    decides. With its control: the same wrapper around a failure that is not the key's names nothing."""
    try:
        try:
            raise REFUSALS["authentication 401"]()
        except Exception as inner:
            raise RuntimeError("the look answered no review") from inner
    except RuntimeError as wrapped:
        assert key_refusal(wrapped) == KEY_REFUSED
    try:
        try:
            raise NOT_REFUSALS["api error 500"]()
        except Exception as inner:
            raise RuntimeError("the look answered no review") from inner
    except RuntimeError as wrapped:
        assert key_refusal(wrapped) is None


# --- the engine's exit ------------------------------------------------------------------------------------

def _main(tmp_path, monkeypatch, raised: BaseException) -> int:
    """`diffox review` over a minimal payload, its client stubbed and its review raising `raised`."""
    def review(review_input, llm, config):
        raise raised

    monkeypatch.setattr("diffox.review.review", review)
    monkeypatch.setattr(cli, "build_client", lambda config: object())
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "pr.json"
    path.write_text(json.dumps({"diff": "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n"}), encoding="utf-8")
    return cli.main(["review", str(path)])


@pytest.mark.parametrize("case,code", [("authentication 401", 4), ("permission 403", 4), ("billing 402", 5),
                                       ("the credit balance at zero", 5), ("spend cap 429", 5)])
def test_the_engine_exits_with_the_refusals_own_code_and_never_repeats_the_vendor(tmp_path, monkeypatch, capsys, case,
                                                                                  code):
    assert _main(tmp_path, monkeypatch, REFUSALS[case]()) == code == cli.KEY_REFUSAL_EXITS[_SAID[case]]
    err = capsys.readouterr().err
    assert "the model's vendor refused the key" in err and _VENDOR_TEXT not in err, err
    assert "Traceback" not in err


def test_any_other_failure_keeps_its_traceback_and_no_code_of_its_own(tmp_path, monkeypatch):
    """The control: the catch is for the key's refusal alone. A rate limit and a bug of ours raise as they always did."""
    for case in ("rate limit past the retries",):
        with pytest.raises(anthropic.RateLimitError):
            _main(tmp_path, monkeypatch, REFUSALS[case]())
    with pytest.raises(RuntimeError, match="not the vendor's"):
        _main(tmp_path, monkeypatch, NOT_REFUSALS["a bug of ours"]())


def test_the_two_codes_are_codes_this_command_had_not_spent():
    """1 is every other failure, 2 a refusal before any call, 0 and 3 a review that ran (`report.gate_exit_code`), and
    `prepare`'s 3 is read from the other command — so 4 and 5 mean one thing each to a worker."""
    assert sorted(cli.KEY_REFUSAL_EXITS) == sorted(KEY_REFUSALS)
    assert set(cli.KEY_REFUSAL_EXITS.values()) == {4, 5}
    assert not set(cli.KEY_REFUSAL_EXITS.values()) & {0, 1, 2, 3}
