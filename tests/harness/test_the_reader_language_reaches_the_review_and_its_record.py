"""The reader's language reaches the review from one channel, and the usage record says what was asked.

The lens engine's finder wrote the reader's language in the call it already paid for, beside the English fields its
corridor judged, because the final comments, where the customer reads them, are written in the customer's chosen
language in a single pass. That finder went with the lens engine on 2026-11-24 (step 6b-3 of the one-engine removal),
and its tests with it. What stays here is the harness's half, which every engine is handed: the worker's one channel
for the language, the call form `review()` is given, and the usage record that separates an English review from a
language stage that came back empty.
"""
from __future__ import annotations

import json

from diffox import naming
from diffox.comment import i18n
from diffox.config import Config
from tests.fakes import FakeLLMClient


# --- the language's route from a setting to the review ---------------------------------
#
# THE HOSTED PATH IS A SUBPROCESS. `service/engine.review_command` builds `diffox review`
# and the worker runs it, so the language cannot travel as a Python argument the way
# `capture_path` does inside one process — it has to be a FLAG, forwarded by the harness
# into `review()`. Before this, the language never entered the reviewer at all: the
# service applied it AFTERWARDS, from the capture file, which is the stage this design
# removes.


def test_the_worker_needs_no_flag_because_the_language_is_already_in_its_environment(
        monkeypatch):
    """🔴 ONE CHANNEL FOR ONE FACT. The first version of this work built `--lang` into
    `engine.review_command`, which would have been a SECOND way to tell the subprocess
    the reader's language: `engine_env` already exports `<PREFIX>_LANG` into it, and
    `comment/i18n.speaking` reads that variable. Two channels agree until one is edited,
    which is the duplication CLAUDE.md names as the defect itself. So the argv is
    unchanged and the flag DEFAULTS to that variable.

    🔴 AND THE POSITIVE CONTROL USED TO BE `"LANG" in naming.name("LANG")`, which asserts
    NOTHING — a substring of a name, true by construction, standing in for the claim that
    the channel exists. The claim has two ends and this now reads both: the worker
    EXPORTS that key, and the engine READS it.
    """
    from diffox.service.engine import engine_env, review_command

    assert "--lang" not in review_command(capture="c", manifest="m", usage="u",
                                          calls="l")

    key = naming.name("LANG")
    env = engine_env(google_api_key="AIza-x", service_tier="standard", lang="tr")
    assert env.get(key) == "tr", f"the worker does not export {key}"
    # The other end: with that key in the environment, the engine RESOLVES it — which is
    # what makes the flag's fallback a channel rather than a coincidence. `i18n.resolve`
    # is the reader (`speaking` is the context manager around it), and two values are
    # read rather than one so the assertion cannot pass against a constant.
    monkeypatch.setenv(key, "tr")
    assert i18n.resolve(None) == "tr"
    monkeypatch.setenv(key, "de")
    assert i18n.resolve(None) == "de", "the value is read, not a constant"


def test_the_harness_keeps_the_three_argument_call_form_when_no_language_is_asked_for():
    """`review_fn` is injected and the fakes in this suite and in the repository's
    scripts accept exactly `(review_input, llm, config)`. `capture_path` is documented
    as conditional for that reason and `lang` joins it under the same rule — asserted by
    the KWARGS a fake received, not by reading the module."""
    from diffox.harness.cli import run_review

    seen: list[dict] = []

    def _fake(review_input, llm, config, **kw):
        seen.append(dict(kw))
        from diffox.models import ReviewOutput
        return ReviewOutput(findings=[], summary="s", risk_score=0.0)

    obj = {"diff": "d", "pr_description": "p", "file_context": {}}
    run_review(obj, review_fn=_fake, llm=FakeLLMClient(Config()), config=Config())
    assert seen[-1] == {}, "no language asked for, no fourth argument"
    run_review(obj, review_fn=_fake, llm=FakeLLMClient(Config()), config=Config(),
               lang="tr")
    assert seen[-1] == {"lang": "tr"}
    for lang in ("en", "", None):
        run_review(obj, review_fn=_fake, llm=FakeLLMClient(Config()), config=Config(),
                   lang=lang)
        assert seen[-1] == {}, f"lang={lang!r} must not reach review()"


def test_the_flag_beats_the_environment_and_the_environment_is_the_default(
        monkeypatch, tmp_path):
    """🔴 THIS TEST RE-IMPLEMENTED THE CALL SITE AND SURVIVED ITS OWN MUTATION.

    The first version asserted `args.lang or naming.usable("LANG")` — the expression
    from `main`, retyped in the test — so deleting the fallback FROM `main` left it
    green. A search over a module standing in for a claim about a LINE, and the exact
    shape CLAUDE.md names: "one test re-computed `dollars()`'s own loop instead of
    reading the recorded field".

    It now drives `main` and reads what `review()` was actually handed.
    """
    seen: list[dict] = []

    def _fake_review(review_input, llm, config, **kw):
        seen.append(dict(kw))
        from diffox.models import ReviewOutput
        return ReviewOutput(findings=[], summary="s", risk_score=0.0)

    from diffox.harness import cli

    monkeypatch.setattr("diffox.review.review", _fake_review)
    # chdir for the reason the sibling CLI tests do: `main` loads a `.env`, and a real
    # one in the checkout must not hand this process a key behind the test's back.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-not-a-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-a-key")
    monkeypatch.setenv("GOOGLE_API_KEY", "AIza-test-not-a-key")
    path = tmp_path / "pr.json"
    path.write_text(json.dumps({
        "diff": "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-a\n+b\n"}),
        encoding="utf-8")

    def _lang_handed(argv: list[str]) -> "str | None":
        seen.clear()
        assert cli.main(["review", *argv, str(path)]) in (0, 2), "the review ran"
        assert seen, "review() was never called"
        return seen[-1].get("lang")

    monkeypatch.setenv(naming.name("LANG"), "tr")
    assert _lang_handed([]) == "tr", "the worker's variable is the default"
    assert _lang_handed(["--lang", "de"]) == "de", "an explicit flag wins"
    monkeypatch.delenv(naming.name("LANG"), raising=False)
    assert _lang_handed([]) is None, "nothing set anywhere is an English review"


# --- one derivation of "is there a second language" -----------------------------------


def test_a_whitespace_language_is_no_language_at_the_harness():
    """🔴 A WHITESPACE-ONLY CODE PASSED FOR A SECOND LANGUAGE.

    `not lang or lang.strip().lower() == "en"` lets `" "` through: a whitespace-only code
    is TRUTHY, so the first clause is False, and `"".lower()` is not `"en"`, so the
    second is too. The schema then declared three reader fields and the user turn asked
    for them in a language it named as the empty string — "this installation reads ." —
    so the model was told to write every finding twice, in nothing.

    THE FIX IS NOT A THIRD CLAUSE. That guard was written by hand in THREE places
    (`llm/schemas`, `hunt/ensemble`, `harness/cli`), which is the duplication CLAUDE.md
    calls the defect itself; `i18n.reader_language` is the one derivation now. The schema's
    and the finder's doors went with the lens engine on 2026-11-24, and the harness's is
    the one left, driven here with the same inputs that drove all three.
    """
    from diffox.harness.cli import run_review

    NOT_A_LANGUAGE = ("", " ", "\t", "\n ", "en", " en ", "EN", "En")

    seen: list[dict] = []

    def _fake(review_input, llm, config, **kw):
        seen.append(dict(kw))
        from diffox.models import ReviewOutput
        return ReviewOutput(findings=[], summary="s", risk_score=0.0)

    obj = {"diff": "d", "pr_description": "p", "file_context": {}}
    for lang in (*NOT_A_LANGUAGE, None):
        run_review(obj, review_fn=_fake, llm=FakeLLMClient(Config()), config=Config(),
                   lang=lang)
        assert seen[-1] == {}, f"the harness forwarded {lang!r}"

    # THE POSITIVE CONTROL, and it is what makes the loop above an assertion rather than
    # a way of proving the feature is switched off: a real language is still forwarded,
    # and surrounding whitespace is TRIMMED rather than treated as a different language.
    for lang in ("tr", " tr ", "TR", "\ttr\n"):
        run_review(obj, review_fn=_fake, llm=FakeLLMClient(Config()), config=Config(),
                   lang=lang)
        assert seen[-1] == {"lang": "tr"}, f"{lang!r} normalised to {seen[-1]!r}"


# --- the record has to say what was ASKED, not only what came back --------------------


def test_the_usage_record_separates_an_english_review_from_a_dead_language_stage():
    """🔴 `claim_reader=None` MEANT TWO THINGS AND THE ARTIFACT COULD NOT TELL THEM APART.

    It broke a rule this repository holds its own code to: "a record
    that cannot distinguish 'nothing was wrong' from 'the stage never ran' is a record of
    the wrong thing". Two findings with `claim_reader=None` — one from an English review
    where the finder was never asked, one from a `tr` review where nothing came back —
    were byte-identical in the capture, so a dead language stage read exactly like a
    clean English run.

    THE ANSWER IS WHAT WAS ASKED, and it belongs in `usage_report` rather than the
    manifest: the manifest is content-addressed and this is a per-run fact. `asked` is
    the language the finder was told to write, and the counts are what came back — so
    `asked="tr"` with `with_claim=0` is a dead stage and `asked=None` is English, and
    neither can be mistaken for the other.
    """
    from diffox.harness.cli import usage_report
    from diffox.models import Finding, ReviewOutput, Severity, Category

    def _out(*findings) -> ReviewOutput:
        return ReviewOutput(findings=list(findings), summary="s", risk_score=0.0)

    def _f(**kw) -> Finding:
        return Finding(file="a.py", line=1, claim="c", failure_scenario="s",
                       severity=Severity.MEDIUM, category=Category.CORRECTNESS, **kw)

    llm = FakeLLMClient(Config())

    english = usage_report(_out(_f(), _f()), llm, Config(), seconds=1.0,
                           lang=None)["reader_language"]
    assert english == {"asked": None, "inconsistent": False, "counted": "published",
                       "findings": 2, "with_claim": 0, "with_scenario": 0, "with_fix": 0}

    dead = usage_report(_out(_f(), _f()), llm, Config(), seconds=1.0,
                        lang="tr")["reader_language"]
    assert dead["asked"] == "tr" and dead["with_claim"] == 0, (
        "a language that was asked for and never arrived must not read as English")
    assert dead != english, "the two states are the defect if they are one record"

    live = usage_report(
        _out(_f(claim_reader="iddia", failure_scenario_reader="senaryo"),
             _f(claim_reader="iddia", failure_scenario_reader="senaryo",
                fix_reader="düzeltme")),
        llm, Config(), seconds=1.0, lang="tr")["reader_language"]
    assert live == {"asked": "tr", "inconsistent": False, "counted": "published",
                    "findings": 2, "with_claim": 2, "with_scenario": 2, "with_fix": 1}
    # PARTIAL IS ITS OWN READING, which is the whole point of counting each field: one
    # finding carrying a fix and one not is not a failure, because `fix` is optional in
    # the domain — but `with_claim` short of `findings` is.
    assert live["with_fix"] < live["findings"]


def test_the_usage_file_a_run_writes_carries_the_language_that_run_asked_for(tmp_path):
    """🔴 THE BLOCK WAS TESTED AND THE WIRING WAS NOT, AND A MUTATION PROVED IT: deleting
    `lang=extra.get("lang")` from the `usage_report(...)` call left every test green while
    every hosted run recorded `asked: None` — the exact ambiguity the block exists to
    remove, reintroduced one layer above the fix.

    So this reads the FILE a run writes, which is what the worker later prices and
    explains a review from, rather than the function's return value.
    """
    from diffox.harness.cli import run_review
    from diffox.models import Category, Finding, ReviewOutput, Severity

    def _fake(review_input, llm, config, **kw):
        asked = kw.get("lang")
        return ReviewOutput(
            findings=[Finding(file="a.py", line=1, claim="c", failure_scenario="s",
                              severity=Severity.MEDIUM, category=Category.CORRECTNESS,
                              claim_reader="iddia" if asked else None)],
            summary="s", risk_score=0.0)

    obj = {"diff": "d", "pr_description": "p", "file_context": {}}

    def _written(**kw) -> dict:
        path = tmp_path / f"usage-{kw.get('lang') or 'none'}.json"
        run_review(obj, review_fn=_fake, llm=FakeLLMClient(Config()), config=Config(),
                   usage_path=str(path), **kw)
        return json.loads(path.read_text())["reader_language"]

    turkish = _written(lang="tr")
    assert turkish["asked"] == "tr", "the run recorded no language it demonstrably asked for"
    assert turkish["with_claim"] == 1

    english = _written()
    assert english["asked"] is None and english["with_claim"] == 0
    assert english != turkish


def test_a_caller_cannot_forget_to_say_which_language_the_run_asked_for():
    """🔴 `lang=None` AS A DEFAULT RECORDED ENGLISH FOR A CALLER THAT FORGOT.

    A `tr` review whose findings carry `claim_reader` recorded `asked=None` beside
    `with_claim=1` when the argument was left off — a record that contradicts itself,
    and the English-vs-dead-stage ambiguity the block exists to remove, back through the
    door of an optional parameter.

    THE ARGUMENT IS REQUIRED AND THE FUNCTION BODY STILL CONTAINS NO RUNTIME GUARD —
    which is not the same as "does not raise", and an earlier version of this
    docstring claimed the second while the test below asserts a `TypeError`. The
    distinction is WHERE: a missing keyword fails at CALL BINDING, before any of this
    function runs, which is a development-time failure. A guard INSIDE the body would
    fail during a review, and `usage_report` sits inside `run_review` in front of the
    post, where an exception returns the delivery to `pending` and buys the review a
    second time. `None` stays sayable, but only by a caller that said it.
    """
    import pytest

    from diffox.harness.cli import usage_report
    from diffox.models import Category, Finding, ReviewOutput, Severity

    out = ReviewOutput(
        findings=[Finding(file="a.py", line=1, claim="c", failure_scenario="s",
                          severity=Severity.MEDIUM, category=Category.CORRECTNESS,
                          claim_reader="iddia")],
        summary="s", risk_score=0.0)
    with pytest.raises(TypeError):
        usage_report(out, FakeLLMClient(Config()), Config(), seconds=1.0)
    # And saying it explicitly still works, in both directions.
    assert usage_report(out, FakeLLMClient(Config()), Config(), seconds=1.0,
                        lang="tr")["reader_language"]["asked"] == "tr"
    assert usage_report(out, FakeLLMClient(Config()), Config(), seconds=1.0,
                        lang=None)["reader_language"]["asked"] is None


def test_the_reader_language_block_names_the_denominator_it_counted():
    """🔴 HALF A FINDING, AND THE REASON THE OTHER HALF WAS DECLINED.

    The finding said `out.all_findings or out.findings` merges "an explicit zero
    total" with "no total recorded", and asked for `is not None`. That branch is wrong for
    this type: `ReviewOutput.all_findings` is `field(default_factory=list)`, so `[]` is
    what a caller that set nothing gets — an explicit zero is not expressible, and
    `is not None` reported 0 for every ordinary construction (this test caught exactly
    that when it was written the finding's way).

    The half that stands is its last sentence: a reader could not tell whether `findings`
    counted the whole pool or only the published set. `counted` says which, so the number
    carries the denominator it was computed over rather than leaving it to be guessed.
    """
    from diffox.harness.cli import usage_report
    from diffox.models import Category, Finding, ReviewOutput, Severity

    def _f() -> Finding:
        return Finding(file="a.py", line=1, claim="c", failure_scenario="s",
                       severity=Severity.MEDIUM, category=Category.CORRECTNESS)

    llm, cfg = FakeLLMClient(Config()), Config()

    # A pool that was recorded: the total is what is counted, and it is larger than the
    # published list — which is the case where the two answers actually differ.
    pooled = ReviewOutput(findings=[_f()], summary="s", risk_score=0.0,
                          all_findings=[_f(), _f(), _f()])
    block = usage_report(pooled, llm, cfg, seconds=1.0, lang="tr")["reader_language"]
    assert block == {"asked": "tr", "inconsistent": False, "counted": "all",
                     "findings": 3, "with_claim": 0, "with_scenario": 0, "with_fix": 0}

    # No pool recorded — the default `[]` — so the published list is the best answer
    # available AND the record says that is what it counted.
    plain = ReviewOutput(findings=[_f(), _f()], summary="s", risk_score=0.0)
    assert plain.all_findings == [], "the default is a list, which is why `or` is right"
    block = usage_report(plain, llm, cfg, seconds=1.0, lang="tr")["reader_language"]
    assert block["counted"] == "published" and block["findings"] == 2


def test_a_record_that_says_no_language_beside_a_translated_claim_says_so():
    """🔴 THE CONTRADICTION IS NAMED, NOT LEFT FOR A READER TO SPOT.

    Two facts meet here: `asked=None` beside `with_claim=1` is a
    record contradicting itself, and a required-but-nullable `lang` still permits it. It
    is not reachable through `run_review` — that function builds `extra` and reads its
    own `lang` two lines apart, so the finder and the record are handed the same value —
    but `usage_report` is callable directly, and "a reader would notice" is not a record.

    A reader field exists ONLY because the finder was asked, so `asked is None` with any
    of them present is a caller error. `inconsistent` is always present, never absent,
    so it cannot become the absent-key-read-as-a-value defect it exists to close.
    """
    from diffox.harness.cli import usage_report
    from diffox.models import Category, Finding, ReviewOutput, Severity

    def _f(**kw) -> Finding:
        return Finding(file="a.py", line=1, claim="c", failure_scenario="s",
                       severity=Severity.MEDIUM, category=Category.CORRECTNESS, **kw)

    llm, cfg = FakeLLMClient(Config()), Config()

    def _block(out, lang):
        return usage_report(out, llm, cfg, seconds=1.0, lang=lang)["reader_language"]

    lying = ReviewOutput(findings=[_f(claim_reader="iddia")], summary="s", risk_score=0.0)
    assert _block(lying, None)["inconsistent"] is True, (
        "a translated claim under `asked: None` reads as an English review")

    # THE THREE HONEST SHAPES ARE ALL `False`, which is what stops the flag from being
    # a decoration that is always on: a real English review, a language that was asked
    # and answered, and a language that was asked and lost.
    plain = ReviewOutput(findings=[_f()], summary="s", risk_score=0.0)
    assert _block(plain, None)["inconsistent"] is False
    assert _block(lying, "tr")["inconsistent"] is False
    assert _block(plain, "tr")["inconsistent"] is False


def test_the_contradiction_is_looked_for_in_BOTH_lists_not_only_the_counted_one():
    """🔴 THE FLAG REUSED THE COUNTED DENOMINATOR AND THEREFORE MISSED ITS OWN SUBJECT.

    `inconsistent` was computed from `_with_claim`, a sum over `_reader_rows` — and
    `_reader_rows` is the POOL when a pool was recorded. So a translated claim sitting
    in `findings` while the pool carries none produced `inconsistent: False`: exactly the
    self-contradiction the flag was added to name, in the one shape it could not see.

    `counted` and `inconsistent` answer different questions and must not share a
    population. The denominator is a choice about what to COUNT; the flag is about
    whether the record can be TRUSTED, so it looks everywhere a reader field can hide.
    """
    from diffox.harness.cli import usage_report
    from diffox.models import Category, Finding, ReviewOutput, Severity

    def _f(**kw) -> Finding:
        return Finding(file="a.py", line=1, claim="c", failure_scenario="s",
                       severity=Severity.MEDIUM, category=Category.CORRECTNESS, **kw)

    llm, cfg = FakeLLMClient(Config()), Config()

    def _block(out):
        return usage_report(out, llm, cfg, seconds=1.0, lang=None)["reader_language"]

    # The published list carries the translation; the recorded pool does not.
    hidden_in_published = ReviewOutput(
        findings=[_f(claim_reader="iddia")], summary="s", risk_score=0.0,
        all_findings=[_f(), _f()])
    block = _block(hidden_in_published)
    assert block["counted"] == "all" and block["with_claim"] == 0, (
        "the fixture must reproduce the shape: counted over the pool, translation outside it")
    assert block["inconsistent"] is True, (
        "a translated claim under `asked: None` was reported as a consistent record")

    # And the mirror: the pool carries it, the published list does not.
    hidden_in_pool = ReviewOutput(
        findings=[_f()], summary="s", risk_score=0.0,
        all_findings=[_f(fix_reader="düzeltme")])
    assert _block(hidden_in_pool)["inconsistent"] is True

    # The honest shape is still False, so the flag has not become always-on.
    assert _block(ReviewOutput(findings=[_f()], summary="s", risk_score=0.0,
                               all_findings=[_f()]))["inconsistent"] is False
