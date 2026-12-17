# tests/harness/test_cli_report_flags.py
"""`--format` and `--fail-level` reach the process, not just the module.

`diffox.harness.report` is unit-tested on its own, and that is exactly the gap
this repo has been bitten by twice: a capability that exists and is connected to
nothing. `Config(judge_model=...)` was constructed and never read; the Gemini client
lived outside the installed package while the default config named a Gemini model.
Both were invisible to a passing suite because nothing exercised the entry point.

So these tests run `main()` — with the engine faked, because the wiring under test is
argument parsing, format dispatch and the exit code, none of which needs a model.
"""
from __future__ import annotations

#: The key of the finder the configuration ships today. The tests used to write
#: it as a constant ("GOOGLE_API_KEY") and broke when `Config` moved to
#: `openai/gpt-5.6-luna` on 2026-08-14, although the property they test ("the
#: operator hears the key of the stage that would fail FIRST") had not changed;
#: only that stage's vendor had. It is derived from the configuration so that the
#: next move does not make it be rewritten.
def _finder_key(config=None) -> str:
    from diffox.config import Config

    model = (config or Config()).finder_model
    if model.startswith("gemini-"):
        return "GOOGLE_API_KEY"
    if "/" in model:
        return "OPENROUTER_API_KEY"
    return "ANTHROPIC_API_KEY"


import functools
import json

import pytest

from diffox.config import Config as _Config
from diffox.harness import cli
from diffox.models import Anchor, Category, Finding, ReviewOutput, Severity


def _finding(sev=Severity.HIGH):
    return Finding(
        file="src/a.py",
        line=7,
        claim="Null deref",
        failure_scenario="items=[] -> IndexError",
        severity=sev,
        category=Category.CORRECTNESS,
        lens="Nullability",
        anchor=Anchor(existing_code="x = items[0]", start_line=7, end_line=7, method="exact"),
    )


@pytest.fixture
def run(monkeypatch, tmp_path, capsys):
    """Drive `main()` over a minimal PR object with the engine replaced."""

    def _run(argv, findings):
        def fake_review(review_input, llm, config):
            return ReviewOutput(
                findings=list(findings),
                summary="s",
                risk_score=0.5,
            )

        monkeypatch.setattr("diffox.review.review", fake_review)
        monkeypatch.setattr(cli, "build_client", lambda config: object())

        path = tmp_path / "pr.json"
        path.write_text(json.dumps({
            "diff": "--- a/src/a.py\n+++ b/src/a.py\n@@ -7 +7 @@\n-a\n+b\n",
        }), encoding="utf-8")

        code = cli.main([*argv, str(path)])
        return code, capsys.readouterr().out

    return _run


def test_the_default_stdout_is_unchanged(run):
    """Every published number describes this shape; a new flag must not move it."""
    code, out = run(["review"], [_finding()])
    assert code == 0
    assert set(json.loads(out)) == {"comments", "summary", "risk_score"}


def test_format_rdjson_emits_the_reviewdog_envelope(run):
    code, out = run(["review", "--format", "rdjson"], [_finding()])
    payload = json.loads(out)
    assert code == 0
    assert payload["source"]["name"] == "diffox"
    assert payload["diagnostics"][0]["location"]["range"]["start"]["line"] == 7


def test_format_sarif_emits_a_sarif_log(run):
    _, out = run(["review", "--format", "sarif"], [_finding()])
    assert json.loads(out)["version"] == "2.1.0"


def test_fail_level_error_gates_on_a_high_finding(run):
    code, _ = run(["review", "--fail-level", "error"], [_finding(Severity.HIGH)])
    assert code == 3


def test_fail_level_error_passes_a_medium_finding(run):
    code, _ = run(["review", "--fail-level", "error"], [_finding(Severity.MEDIUM)])
    assert code == 0


def test_without_fail_level_a_critical_finding_still_exits_zero(run):
    """Opt-in, like reviewdog's default. A reporter that blocks by surprise gets
    removed from the pipeline rather than obeyed."""
    code, _ = run(["review"], [_finding(Severity.CRITICAL)])
    assert code == 0


def test_agent_command_builds_a_delegating_client(capsys):
    """Delegation replaces the vendor clients outright — there is no model id to
    route on once the agent owns the call."""
    from diffox.config import Config
    from diffox.llm.exec_client import ExecClient

    client = cli.build_client(Config(), agent_command=["claude", "-p"])
    assert isinstance(client, ExecClient)
    assert client.command == ["claude", "-p"]


def test_delegation_warns_that_no_published_number_describes_it(capsys):
    """Loud, on stderr, from `build_client` so every entry point gets it — not only
    the CLI. `22a8e1c` in this tree is a fix for exactly this confusion: a flag that
    measured a stack the product does not ship."""
    from diffox.config import Config

    cli.build_client(Config(), agent_command=["claude", "-p"])
    err = capsys.readouterr().err
    assert "delegat" in err.lower()
    assert "not a measured" in err.lower()


def test_no_agent_command_leaves_the_shipped_client_alone(monkeypatch):
    from diffox.config import Config
    from diffox.llm.router import RoutingClient

    # `**kw` on the Gemini stub: `build_client` now names the service tier explicitly
    # (it was leaving it at the account default while every published dollar figure
    # described flex), and a double pinned to today's positional call turns the next
    # constructor argument into a fake regression here.
    monkeypatch.setattr("diffox.llm.client.LLMClient.__init__", lambda self, c: None)
    monkeypatch.setattr("diffox.llm.gemini.GeminiClient.__init__",
                        lambda self, c, **kw: None)
    # THE GATEWAY CONSTRUCTOR TOO, and its absence was not cosmetic: this test
    # stubbed the two vendors the shipped config named when it was written, and
    # `Config.finder_model` moved to `openai/gpt-5.6-luna` on 2026-08-14 without it
    # following. `OpenRouterClient.__init__` calls `require_key`, so the assertion
    # below only passed while OPENROUTER_API_KEY happened to be in `os.environ` —
    # which it is, in a full-suite run, because an earlier test calls `load_env()`.
    #
    # Run on its own the test failed outright, at HEAD, before any change today. A
    # green suite that depends on file ordering and on an ambient credential is not
    # evidence, and this repo's whole method rests on the instrument being trusted.
    monkeypatch.setattr("diffox.llm.openrouter.OpenRouterClient.__init__",
                        lambda self, c=None, **kw: None)
    assert isinstance(cli.build_client(Config()), RoutingClient)


# --- rdjsonl on a clean PR -------------------------------------------------------


def test_rdjsonl_on_a_clean_pr_emits_nothing_not_a_blank_line(run):
    """A blank line is a parse error to reviewdog, not an empty stream.

    `report.to_rdjsonl` returns "" for zero findings for exactly this reason — its
    docstring says a lone newline is a blank record — and `print()` was putting the
    newline back on the way out, so every clean PR shipped the one byte the format
    cannot accept."""
    code, out = run(["review", "--format", "rdjsonl"], [])
    assert code == 0
    assert out == ""


def test_rdjsonl_still_emits_one_record_per_finding(run):
    """The other half of the gate above: suppressing the empty stream must not
    suppress a real one."""
    _, out = run(["review", "--format", "rdjsonl"], [_finding(), _finding()])
    lines = out.splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["location"]["path"] == "src/a.py"


# --- provider keys, before the first paid call -----------------------------------


class _FakeGemini:
    """Stands in for `GeminiClient`, whose constructor is where GOOGLE_API_KEY is
    checked — these tests are about the OTHER vendor's key."""

    def __init__(self, config=None, model=None, **kw):
        pass


def test_a_missing_anthropic_key_is_caught_before_the_finder_spends(
    tmp_path, monkeypatch, capsys
):
    """The asymmetry that cost real money: `GeminiClient.__init__` calls
    `require_key`, so GOOGLE_API_KEY fails at build time — while
    `anthropic.Anthropic()` constructs happily with no credential and refuses only
    when a request is issued. A Gemini finder with a Claude verifier therefore
    surfaced a missing ANTHROPIC_API_KEY as a mid-run exception AFTER the whole HUNT
    stage had been billed.

    The assertion that matters is `reviewed == []`: not "a nicer error" but "no paid
    call happened".

    THE CONFIG IS NOW NAMED RATHER THAN INHERITED, and that is the fix to a hole this
    test had rather than a weakening of it. It used to run on `Config()` and passed
    for the wrong reason: the shipped defaults reach Claude in NO stage, and what
    actually raised was `judge_model` — the offline scorer, which `review()` never
    calls. So the test was green while the product refused to start for an operator
    who had only bought the cheap stack. `verify_model` + `k2_adversarial` was a
    configuration that genuinely put a Claude call on the wire after HUNT, which is
    the failure this test is about; since K2's flag went with the lens engine's
    settings on 2026-11-25 the Claude seat a Gemini finder dispatches beside it is
    `mechanical_model` (`cli._dispatched_model_settings`)."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setattr("diffox.llm.gemini.GeminiClient", _FakeGemini)
    monkeypatch.setattr(
        "diffox.config.Config",
        functools.partial(_Config, finder_model="gemini-3.7-flash",
                          mechanical_model="claude-opus-4-8",
                          verify_model="gemini-3.7-flash"),
    )

    reviewed = []

    def fake_review(review_input, llm, config):
        reviewed.append(review_input)
        raise AssertionError("the review must not start without the verifier's key")

    monkeypatch.setattr("diffox.review.review", fake_review)
    # chdir so a real `.env` in the working directory cannot hand the key back to the
    # process behind the test's back — `main` loads one.
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "pr.json"
    path.write_text(json.dumps({
        "diff": "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-a\n+b\n",
    }), encoding="utf-8")

    code = cli.main(["review", str(path)])
    err = capsys.readouterr().err

    assert reviewed == [], "the finder ran before the missing key was noticed"
    assert code == 1
    assert "ANTHROPIC_API_KEY" in err
    assert "Traceback" not in err


@pytest.fixture
def unset_key(monkeypatch):
    """Unset a name so a `.env` loaded during the test cannot escape the test.

    `monkeypatch.delenv(name, raising=False)` records NOTHING when the name is
    already absent, and `load_env` writes straight into `os.environ` — so a test that
    lets the loader set a real provider key name would leave it set for every test
    collected after it. Setting first and deleting second puts the pre-test value (or
    its absence) on monkeypatch's undo stack either way.
    """
    def _unset(name: str) -> None:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    return _unset


def test_the_gemini_key_check_fires_before_a_dot_env_key_can_reach_a_client(
    tmp_path, monkeypatch, unset_key, capsys
):
    """An ORDERING inside `build_client`, and nothing else in the suite pins it.

    `main` loads `.env` from the CURRENT WORKING DIRECTORY, and `diffox review` is
    run from inside a checkout of the code under review — that is what `--format
    rdjson` is for — so the file is attacker-authored. A key it supplies is a
    perfectly well-formed credential as far as the SDK is concerned: `LLMClient`
    builds an `anthropic.Anthropic` that picks it up, and the Anthropic preflight
    accepts it and never fires. What actually stops the run today is
    `GeminiClient(config)` raising on the unset GOOGLE_API_KEY while the clients are
    still being BUILT, before `build_client` can hand back anything that issues a
    request.

    So the run's safety rests on a construction order, not on a check. Make the Gemini
    client lazy, or move its construction below the `return`, and this run reaches
    `review()` holding the file's key. The assertion that matters is `reviewed == []`.

    ON A GEMINI FINDER, NAMED BY ITS FLAGS: the ordering is a gateway seat's, and since 2026-11-24 no arm and no default
    names one (`Config()` is the look, step 6b-3 — it was the lens engine's `Config()` until then, and an arm that
    named nothing after the lens arms went that day). The look spends one Anthropic key, so a working-directory `.env`
    that supplies it reaches the client when the environment names none — the threat `llm/envfile.py`'s docstring
    already states, bounded by its allow-list and by a blank CI secret never being filled from the checkout
    (`test_a_blank_ci_secret_is_not_filled_from_the_checkouts_file`). Both stages the flags name are Gemini's, so no
    Claude seat is dispatched and no Anthropic client is built either: the Gemini constructor's refusal is the first
    and only thing that runs.
    """
    unset_key("ANTHROPIC_API_KEY")
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        "ANTHROPIC_API_KEY=key-from-the-repo-under-review\n", encoding="utf-8"
    )

    reviewed = []

    def fake_review(review_input, llm, config):
        reviewed.append(review_input)
        return ReviewOutput(findings=[], summary="s", risk_score=0.0)

    monkeypatch.setattr("diffox.review.review", fake_review)
    path = tmp_path / "pr.json"
    path.write_text(json.dumps({
        "diff": "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-a\n+b\n",
    }), encoding="utf-8")

    gemini = ["--finder-model", "gemini-3.7-flash", "--mechanical-model", "gemini-3.7-flash"]
    code = cli.main(["review", *gemini, str(path)])
    err = capsys.readouterr().err

    assert reviewed == [], "a client holding the file's key reached the review"
    assert code == 1
    named = _finder_key(cli.config_for(cli.build_parser().parse_args(["review", *gemini])))
    assert named == "GOOGLE_API_KEY", "the flags put the finder on Gemini"
    assert named in err


def test_with_both_keys_missing_the_finder_is_the_provider_named(monkeypatch):
    """The other half of that order, as the operator experiences it.

    `_require_anthropic_credential` is called AFTER the Gemini client is constructed
    on purpose: with the finder on Gemini and another stage on Claude, an operator with
    nothing configured should hear about the stage that would have failed FIRST.
    Hoisting the preflight above the constructor changes nothing about exit codes or
    output — it silently swaps which provider the one-line error names, and sends the
    reader to the wrong key. THE FINDER IS NAMED HERE, not inherited: it was the shipped
    defaults' until `Config()` became the look on 2026-11-24, whose seats are all Claude's."""
    from diffox.config import Config
    from diffox.llm.envfile import MissingKeyError

    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GOOGLE_API_KEY",
                 "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    config = Config(finder_model="gemini-3.7-flash")
    assert cli._dispatched_claude_setting(config) is not None, "the control: a Claude stage is dispatched too"

    with pytest.raises(MissingKeyError) as caught:
        cli.build_client(config)

    message = str(caught.value)
    assert _finder_key(config) == "GOOGLE_API_KEY" and _finder_key(config) in message
    assert "ANTHROPIC_API_KEY" not in message


def test_a_gemini_only_config_is_not_asked_for_an_anthropic_key(monkeypatch):
    """The preflight reads the CONFIG, not the client table. `build_client` always
    carries a `claude-` entry, but a config that names no Claude model never routes a
    call to it, and demanding a key for a client nobody calls is a false gate."""
    from diffox.config import Config

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setattr("diffox.llm.gemini.GeminiClient", _FakeGemini)

    config = Config(
        finder_model="gemini-3.6-flash",
        verify_model="gemini-3.6-flash",
        mechanical_model="gemini-3.6-flash",
        judge_model="gemini-3.6-flash",
    )
    assert cli.build_client(config) is not None


# --- the manifest is a side file, not the review ---------------------------------


def test_an_unwritable_manifest_path_does_not_throw_away_the_review(
    tmp_path, monkeypatch, capsys
):
    """`--manifest` is an opt-in export written after the paid review has finished.
    An OSError out of it (read-only mount, a path whose parent is a file, a full
    disk) propagated uncaught and discarded a completed review — the operator paid
    the finder and the verifier and got a traceback instead of their findings."""
    from diffox.models import AuditManifest

    def fake_review(review_input, llm, config):
        return ReviewOutput(
            findings=[],
            summary="s",
            risk_score=0.1,
            manifest=AuditManifest(manifest_version="1", review_id="r-1"),
        )

    monkeypatch.setattr("diffox.review.review", fake_review)
    monkeypatch.setattr(cli, "build_client", lambda config: object())

    blocker = tmp_path / "not-a-directory"
    blocker.write_text("", encoding="utf-8")
    pr = tmp_path / "pr.json"
    pr.write_text(json.dumps({
        "diff": "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-a\n+b\n",
    }), encoding="utf-8")

    code = cli.main(["review", "--manifest", str(blocker / "m.json"), str(pr)])
    captured = capsys.readouterr()

    assert code == 0
    assert set(json.loads(captured.out)) == {"comments", "summary", "risk_score"}
    assert "manifest" in captured.err
    assert "Traceback" not in captured.err


# ---- `--capture`: the join key an outcome is later attached to ----

def test_capture_is_off_by_default_and_the_three_argument_call_form_survives(
    tmp_path, monkeypatch, capsys
):
    """The frozen call shape is the point, not a nicety.

    `review_fn` is injected, and every fake in this suite accepts exactly
    `(review_input, llm, config)`. Passing `capture_path` unconditionally would
    break all of them for a feature they never asked for — so it is passed only when
    the flag is set. This test is what makes that conditional load-bearing: the fake
    below takes THREE arguments and would raise TypeError if the rule were dropped.
    """
    def fake_review(review_input, llm, config):     # exactly three, on purpose
        return ReviewOutput(findings=[], summary="s", risk_score=0.0)

    monkeypatch.setattr("diffox.review.review", fake_review)
    monkeypatch.setattr(cli, "build_client", lambda config: object())
    pr = tmp_path / "pr.json"
    pr.write_text(json.dumps({
        "diff": "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-a\n+b\n",
    }), encoding="utf-8")

    # `code == 0` IS THE ASSERTION. A three-argument fake raises TypeError the moment a
    # fourth argument is passed, so the exit code is what proves the call form survived.
    #
    # An `assert not list(tmp_path.glob("*.jsonl"))` line stood here and was DECORATION:
    # `fake_review` writes nothing under any configuration, so that assertion could not
    # fail — the vacuous-assertion class this suite spent the same day removing from
    # `test_gemini_pricing.py`.
    code = cli.main(["review", str(pr)])

    assert code == 0
    assert set(json.loads(capsys.readouterr().out)) == {
        "comments", "summary", "risk_score"}


def test_the_capture_flag_reaches_the_review(tmp_path, monkeypatch, capsys):
    """`--capture PATH` must arrive as `capture_path`, or the loop silently collects
    nothing: the CLI is the ONLY entry point the CI workflow uses, and `review()` has
    carried this parameter since the distillation moat was built while no flag exposed
    it. A wiring gap here looks exactly like a repo whose findings are never judged."""
    seen = {}

    def fake_review(review_input, llm, config, capture_path=None):
        seen["capture_path"] = capture_path
        return ReviewOutput(findings=[], summary="s", risk_score=0.0)

    monkeypatch.setattr("diffox.review.review", fake_review)
    monkeypatch.setattr(cli, "build_client", lambda config: object())
    pr = tmp_path / "pr.json"
    pr.write_text(json.dumps({
        "diff": "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-a\n+b\n",
    }), encoding="utf-8")
    target = tmp_path / "cap.jsonl"

    code = cli.main(["review", "--capture", str(target), str(pr)])

    assert code == 0
    assert seen["capture_path"] == str(target)
    # stdout stays the frozen contract; capture is a side file.
    assert set(json.loads(capsys.readouterr().out)) == {
        "comments", "summary", "risk_score"}
