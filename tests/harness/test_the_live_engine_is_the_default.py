"""The engine that runs live is the one a review runs when nothing names another.

Earlier, a bare `diffox review` ran `Config()` untouched — the lens pipeline on other vendors' models — while the
README, the site and the docs described the look, and a stranger copying their command ran an engine no box serves.
`arms.DEFAULT` and `arms.ULTRA_DEFAULT` are now the code's answer in every place that asks: the command line and the
service's two products. And `--dry-run` describes what the look would send, since that is what runs.

SINCE 2026-11-24 THE DEFAULT IS `Config()` ITSELF (step 6b-3 of the one-engine removal): the lens engine was deleted, its
defaults became the look's, and the default arm sets nothing. A model flag or an agent command configures the same engine
now, and the look refuses before any call what it cannot run: a finder that is not Claude's, an agent with no tool loop.
"""
import json
import subprocess
from argparse import Namespace

import pytest

from diffox import arms
from diffox.harness import cli, prepare
from diffox.look import pipeline
from diffox.config import Config
from diffox.service import products


def _args(**kw) -> Namespace:
    return cli.build_parser().parse_args(["review", *kw.pop("argv", [])])


@pytest.fixture
def no_arm_in_the_environment(monkeypatch):
    for spelling in ("DIFFOX_ARM", "PROOFREAD_ARM", "VIPUNA_ARM"):
        monkeypatch.delenv(spelling, raising=False)


def test_a_bare_review_runs_the_live_engine(no_arm_in_the_environment):
    config = cli.config_for(_args())
    assert config == arms.apply_arm(Config(), arms.DEFAULT) == Config(), "the default arm is `Config()` itself"


def test_the_environment_and_the_flag_still_choose(monkeypatch, no_arm_in_the_environment):
    monkeypatch.setenv("DIFFOX_ARM", "look-ultra")
    ultra = arms.apply_arm(Config(), "look-ultra")
    assert ultra.finder_model != Config().finder_model, "the control: the ultra arm names another finder"
    assert cli.config_for(_args()) == ultra
    # the flag beats the environment
    assert cli.config_for(_args(argv=["--arm", "look"])) == Config()


def test_a_model_seat_configures_the_live_engine(monkeypatch, no_arm_in_the_environment):
    """A model seat is the default arm with the flag on it, since `Config()` became the look on 2026-11-24 — until then it
    kept `Config()`, the lens engine, rather than a hybrid of the default arm. An arm that names the same seat still
    refuses the flag as a hybrid, naming where the arm came from. The sensitivity, the publishing floor,
    `--second-opinion` and `--gemini` were the other ways to configure by hand; their flags went the same day."""
    from dataclasses import replace

    config = cli.config_for(_args(argv=["--finder-model", "claude-sonnet-5-5"]))
    assert config == replace(Config(), finder_model="claude-sonnet-5-5")
    monkeypatch.setenv("DIFFOX_ARM", "look-ultra")
    with pytest.raises(SystemExit, match="DIFFOX_ARM=look-ultra sets effort, finder_model; --finder-model would make"):
        cli.config_for(_args(argv=["--finder-model", "claude-sonnet-5-5"]))


def test_the_services_products_read_the_same_two_names():
    """One derivation: the box's fallback and the command line's cannot name different engines."""
    assert products.DIFFOX_ARM == arms.DEFAULT
    assert products.ARM_OF[products.ULTRA] == arms.ULTRA_DEFAULT


def _repo(tmp_path, *, rules: bool) -> str:
    root = tmp_path / "repo"
    root.mkdir()

    def git(*a):
        subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    if rules:
        (root / "CLAUDE.md").write_text("# Rules\n- Money is never a float.\n")
    git("add", ".")
    git("commit", "-qm", "base")
    git("checkout", "-qb", "feat")
    (root / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    git("commit", "-qam", "change")
    return str(root)


@pytest.fixture(scope="module")
def payloads(tmp_path_factory) -> dict:
    """`prepare`'s payload of one small change, keyed by whether the repository carries a rules file. Read-only, so each
    is built once for the module rather than once per test."""
    return {rules: prepare.build_payload(_repo(tmp_path_factory.mktemp(f"rules-{rules}"), rules=rules), "main")
            for rules in (True, False)}


@pytest.mark.parametrize("rules", [True, False])
def test_a_dry_run_prints_what_the_look_would_send_without_a_key(tmp_path, monkeypatch, capsys, rules, payloads,
                                                                    no_arm_in_the_environment):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY2"):
        monkeypatch.delenv(name, raising=False)
    payload = payloads[rules]
    path = tmp_path / "in.json"
    path.write_text(json.dumps(payload))
    assert cli.main(["review", "--dry-run", str(path)]) == 0
    out = capsys.readouterr().out
    review_input = cli.review_input_from_json(payload)
    # the same derivations the look runs, not a description of them
    assert pipeline.system_for(review_input).rstrip() in out
    assert ("with the repository rules" in out) is rules
    assert "calc.py" in out.split("== changed files ==")[1]
    assert "== task text ==" in out and "No model was called" in out


def test_a_dry_run_with_no_checkout_says_why(tmp_path, capsys, no_arm_in_the_environment):
    path = tmp_path / "in.json"
    path.write_text(json.dumps({"diff": "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n",
                                "repo_root": "", "head_sha": ""}))
    assert cli.main(["review", "--dry-run", str(path)]) == 2
    assert "diffox prepare" in capsys.readouterr().err


class _AnswersOnlyTheSeatCheck:
    """A client that says it serves the model and can run the look's tool loop (`look.refuse_unrunnable` asks both, and
    neither is a call) and fails the test on anything else: the refusal comes before any call."""

    def can_serve(self, model):
        return True

    def can_run_tools(self, model):
        return True

    def __getattr__(self, name):
        raise AssertionError(f"the review reached the client ({name}) before refusing")


@pytest.fixture
def no_call(monkeypatch):
    monkeypatch.setattr(cli, "build_client", lambda *a, **k: _AnswersOnlyTheSeatCheck())


def test_a_review_the_look_refuses_says_why_and_exits_2(tmp_path, capsys, no_call, no_arm_in_the_environment):
    """The default engine's refusals (`config.Refused`) reach the reader who typed the command as a sentence and exit 2,
    as argparse and a dry run answer, not as a traceback. A payload with no checkout is the one a bare `diffox review`
    answered with the lens engine before the look was the default."""
    path = tmp_path / "in.json"
    path.write_text(json.dumps({"diff": "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n",
                                "repo_root": "", "head_sha": ""}))
    assert cli.main(["review", str(path)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("diffox: ") and "diffox prepare" in err and "Traceback" not in err


@pytest.mark.parametrize("dry", [True, False], ids=["dry run", "review"])
def test_a_bare_value_error_is_a_bug_and_keeps_its_traceback(tmp_path, monkeypatch, dry, payloads,
                                                             no_arm_in_the_environment):
    """The other half of the refusals' contract: `main` catches `config.Refused` only. A bare `ValueError` raised while
    the look is described or run is a bug, and answering it with a sentence and exit 2 would file it as the reader's
    mistake."""
    from diffox.look import pipeline as look

    def bug(*a, **k):
        raise ValueError("a bug, not a refusal")

    monkeypatch.setattr(look, "dry_run_text", bug)
    monkeypatch.setattr(cli, "run_review", bug)
    monkeypatch.setattr(cli, "build_client", lambda *a, **k: _AnswersOnlyTheSeatCheck())
    payload = payloads[False]
    path = tmp_path / "in.json"
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="a bug, not a refusal"):
        cli.main(["review", *(["--dry-run"] if dry else []), str(path)])


class _NoCall:
    """A vendor's seat that fails the test on any call, and holds no tool loop — as no client here but Anthropic's does
    (`llm/client.LLMClient.run_tools`). Built in place of the real one, so no real client is constructed."""

    def __init__(self, *a, **k):
        pass

    def complete_structured(self, **kw):
        raise AssertionError("a call was made before the look refused")

    def complete_text(self, **kw):
        raise AssertionError("a call was made before the look refused")


class _NoCallWithTools(_NoCall):
    """Anthropic's seat, in the same shape: it holds a tool loop, and fails the test if the loop is run."""

    def run_tools(self, **kw):
        raise AssertionError("a call was made before the look refused")


@pytest.mark.parametrize("finder", ["gemini-3.7-flash", "openai/gpt-6-luna"], ids=["a Gemini finder", "a gateway finder"])
def test_a_finder_that_is_not_claudes_is_refused_by_the_look_before_any_call(tmp_path, capsys, monkeypatch, finder, payloads,
                                                                             no_arm_in_the_environment):
    """`--finder-model` configures the look since 2026-11-24, and the look reads the repository through a tool loop that
    only the Anthropic client runs: a finder on any other seat is refused by name before the intent call
    (`look.pipeline.refuse_unrunnable`, which asks the seat). Every vendor's client is replaced by one that fails on a
    call, so the sentence and exit 2 are the refusal's, and no real client is constructed. POSITIVE CONTROL: the client
    the same command line builds for the look's own finder passes the same refusal."""
    from diffox.review import refuse_before_any_call

    monkeypatch.setattr("diffox.llm.client.LLMClient", _NoCallWithTools)
    monkeypatch.setattr("diffox.llm.gemini.GeminiClient", _NoCall)
    monkeypatch.setattr("diffox.llm.openrouter.OpenRouterClient", _NoCall)
    for key in ("ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(key, "not-a-real-key")
    payload = payloads[False]
    path = tmp_path / "in.json"
    path.write_text(json.dumps(payload))
    refuse_before_any_call(Config(), cli.build_client(cli.config_for(_args())))  # the control: refuses nothing

    assert cli.main(["review", "--finder-model", finder, str(path)]) == 2
    err = capsys.readouterr().err
    assert err.startswith(f"diffox: Config.finder_model={finder!r}") and "runs a tool loop" in err, err
    assert "Traceback" not in err


def test_an_agent_command_is_refused_by_the_look_before_the_agent_runs(tmp_path, capsys, payloads,
                                                                       no_arm_in_the_environment):
    """An agent command delegates every completion to an installed agent (`llm/exec_client.ExecClient`), which speaks one
    request and one answer and holds no tool loop — so since `Config()` became the look on 2026-11-24 the look refuses it
    before any call, and the agent is never started. The command below would leave a file behind if it ran; its absence
    is what "never started" means. (Until that day a delegated run reviewed on the lens engine, and an agent that failed
    exited 1 with its own sentence.)"""
    payload = payloads[False]
    path = tmp_path / "in.json"
    path.write_text(json.dumps(payload))
    ran = tmp_path / "the-agent-ran"

    assert cli.main(["review", "--agent-command", f"touch {ran}", str(path)]) == 2
    err = capsys.readouterr().err
    assert "diffox: Config.finder_model=" in err and "no seat of ExecClient runs a tool loop" in err, err
    assert "Traceback" not in err
    assert not ran.exists(), "the agent was started"


@pytest.mark.parametrize("argv, expected", [
    (["--finder-model", "gemini-3.7-flash"], "Config.finder_model='gemini-3.7-flash': no seat this command builds runs a "
                                            "tool loop"),
    (["--agent-command", "touch {ran}"], "--agent-command delegates every call to an agent, which runs no tool loop"),
], ids=["a Gemini finder", "an agent command"])
def test_a_dry_run_refuses_what_the_look_cannot_run_without_building_a_client(tmp_path, capsys, monkeypatch, argv,
                                                                            expected, payloads, no_arm_in_the_environment):
    """A dry run refuses what the review refuses: the review asks the seat it built, and a dry run builds none, so it
    asks what `build_client` would build (`cli._dry_run_refusal`). Without that, a dry run printed "what the look would
    send" and exited 0 for an invocation the review refuses with exit 2. No client is built and the agent never starts.
    POSITIVE CONTROL: the bare dry run of the same payload prints the look's text."""
    def no_client(*a, **k):
        raise AssertionError("a dry run built a client")

    monkeypatch.setattr(cli, "build_client", no_client)
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY2"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "in.json"
    path.write_text(json.dumps(payloads[False]))
    ran = tmp_path / "the-agent-ran"
    assert cli.main(["review", "--dry-run", str(path)]) == 0
    assert "No model was called" in capsys.readouterr().out
    assert cli.main(["review", "--dry-run", *[part.format(ran=ran) for part in argv], str(path)]) == 2
    out = capsys.readouterr()
    assert out.out == "" and out.err.startswith("diffox: ") and expected in out.err, out.err
    assert "Traceback" not in out.err and not ran.exists()
