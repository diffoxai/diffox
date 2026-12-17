# tests/harness/test_cli_usage_report.py
"""What a run cost, and how much of the diff it actually saw.

The fields under test were chosen for what goes missing SILENTLY rather than for what
is interesting: a wrong number gets noticed, a loss does not. So the assertions here are
mostly about absences being visible — an unpriceable vendor, a truncated file list, a
dead lens — and only incidentally about arithmetic.
"""
from __future__ import annotations

import json

import pytest

from diffox.config import Config
from diffox.context.elide import elide
from diffox.harness import cli
from diffox.models import AuditManifest, ReviewInput, ReviewOutput

_DIFF = (
    "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x = 0\n+x = 1\n"
    "diff --git a/b.py b/b.py\n--- a/b.py\n+++ b/b.py\n@@ -1 +1 @@\n-y = 0\n+y = 1\n"
)


class _Metered:
    """A client that meters, with two stages and a tier fallback's shape."""

    def __init__(self):
        self.usage = [
            {"stage": "lens", "cost": 0.10, "thoughts": 1000, "seconds": 7.2},
            {"stage": "lens", "cost": 0.05, "thoughts": 500, "seconds": 6.1},
            {"stage": "k1", "cost": 0.01, "thoughts": 20, "seconds": 1.5},
        ]

    def usage_rows(self):
        return self.usage

    def dollars(self):
        return 0.16


class _MeteredWithStorage:
    """Like `_Metered`, but `dollars()` — the run total — includes Gemini cache
    STORAGE on top of the calls, the shape `GeminiClient.dollars()` has had since
    `d8c29ff`. `by_stage`'s per-row sum can never see storage: it has no stage,
    only calls do. So `dollars` and `call_dollars` must differ here — the exact case
    `test_gemini_pricing.py::test_the_per_row_cost_sums_to_the_run_total` used to
    hide by fixing `cache_events = []`.
    """

    def __init__(self):
        self.usage = [
            {"stage": "lens", "cost": 0.10, "thoughts": 1000, "seconds": 7.2},
            {"stage": "k1", "cost": 0.01, "thoughts": 20, "seconds": 1.5},
        ]

    def usage_rows(self):
        return self.usage

    def dollars(self):
        return 0.15  # 0.11 from the two calls above, plus 0.04 of cache storage


class _Unpriceable:
    """Meters nothing and says so — `RoutingClient.dollars()`'s raise, in miniature."""

    def usage_rows(self):
        return []

    def dollars(self):
        raise NotImplementedError("the client(s) behind ['claude-'] do not meter")


class _CacheUnpriceable:
    """Meters its calls fine but comes back with no total — `GeminiClient.dollars()`'s
    shape since 2026-08-16, when a context-cache entry never reported a token count.
    This does NOT raise; it returns `None`, which is the second way `dollars()` can
    come back empty."""

    def usage_rows(self):
        return [{"stage": "lens", "cost": 0.05, "thoughts": 10, "seconds": 1.0}]

    def dollars(self):
        return None


def _out(**kw):
    return ReviewOutput(
        findings=[], summary="s", risk_score=0.0,
        manifest=AuditManifest(manifest_version="3", review_id="r-42",
                              funnel={"lenses_run": 15, "published": 0}),
        **kw,
    )


def _input(file_context):
    return ReviewInput(diff=_DIFF, pr_description="", file_context=file_context)


def test_the_report_carries_cost_model_and_duration():
    """The three the operator asked for, and the per-stage split that explains them."""
    report = cli.usage_report(_out(), _Metered(), Config(), seconds=123.45, lang=None,
                              review_input=_input({"a.py": "x = 1\n", "b.py": "y = 1\n"}))

    assert report["dollars"] == pytest.approx(0.16)
    assert report["dollars_note"] is None
    assert report["seconds"] == 123.5          # rounded, not truncated
    assert report["models"]["finder"] == Config().finder_model
    assert report["calls"] == 3
    # WHOLE-DICT EQUALITY, deliberately: a new key in `by_stage` is a change to what the
    # record's readers read, so it should break here and be looked at rather than
    # arrive unannounced. `unpriced: 0` is the measured statement that every row of this
    # fixture carried a price — not the absence of the question.
    assert report["by_stage"]["lens"] == {
        "calls": 2, "thoughts": 1500, "dollars": pytest.approx(0.15),
        "seconds": pytest.approx(13.3), "unpriced": 0,
    }
    # `_Metered.dollars()` happens to equal the sum of `cost` across its own rows, so
    # this case alone cannot tell `call_dollars` apart from `dollars` — see
    # `test_call_dollars_is_the_by_stage_sum_and_can_differ_from_the_run_total` below
    # for the case that can.
    assert report["call_dollars"] == pytest.approx(0.16)
    assert report["review_id"] == "r-42"


def test_call_dollars_is_the_by_stage_sum_and_can_differ_from_the_run_total():
    """The defect this key exists to fix: `dollars` (the run total) includes Gemini
    context-cache STORAGE since `d8c29ff`, but `by_stage`'s per-row sum never can —
    storage is billed per cache entry over its TTL, not per call, so it has no stage
    to land under. Two dollar figures on one artifact, +26.72% apart on the shipped
    arm, and nothing named which one the per-stage percentages in `CLAUDE.md` sum to.
    `call_dollars` is that name, and it must equal `by_stage`'s own sum exactly rather
    than approximately — same arithmetic, not a second copy of it.
    """
    report = cli.usage_report(_out(), _MeteredWithStorage(), Config(), seconds=1.0, lang=None)

    assert report["dollars"] == pytest.approx(0.15)
    assert report["call_dollars"] == pytest.approx(0.11)
    assert report["call_dollars"] != report["dollars"]
    assert report["call_dollars"] == sum(s["dollars"] for s in report["by_stage"].values())


def test_an_unpriceable_vendor_reports_null_and_the_reason_never_zero():
    """The defect class this repository pays for most, in its costliest location.

    `RoutingClient.dollars()` REFUSES when a vendor cannot price itself, because a total
    missing a vendor is indistinguishable from a correct one. Catching that refusal and
    writing `0.0` would convert the refusal into a measurement — and `$0.00` on a pull
    request reads as "this was free", which is the most misleading number available.
    """
    report = cli.usage_report(_out(), _Unpriceable(), Config(), seconds=1.0, lang=None)

    assert report["dollars"] is None
    assert report["dollars"] != 0.0
    assert "do not meter" in report["dollars_note"]


def test_a_client_without_metering_at_all_is_still_reported_honestly():
    report = cli.usage_report(_out(), object(), Config(), seconds=1.0, lang=None)

    assert report["dollars"] is None
    assert "does not meter" in report["dollars_note"]
    # 🔴 `None`, AND THIS LINE USED TO SAY `== 0`. The test's own name promises an honest
    # report, and its first half keeps that promise for money — unknown, with a note — while
    # this half recorded the same unmetered client as having MEASURED zero calls. One record,
    # two answers to "was anything counted". `_usage_rows` now answers `None` for a client
    # that keeps no ledger (`ExecClient`, `--agent-command`).
    assert report["calls"] is None


def test_an_unpriced_cache_entry_reports_null_with_its_own_reason_not_silence():
    """A SECOND way `dollars()` comes back empty, alongside the `NotImplementedError`
    case above. `GeminiClient.dollars()` returns `None` — it does not raise — when a
    context-cache entry never reported a token count, because the run's storage bill
    is genuinely unknown rather than the client being incapable of metering at all.

    Without this branch that `None` would reach the report with `dollars_note: null`
    too: a caller could not tell "this vendor cannot meter" from "one fact this run
    needed was missing", and the whole argument the vendor case makes — that a gap
    must carry its own reason, never look like an ordinary absence — would not hold
    for the case this repository actually measured occurring."""
    report = cli.usage_report(_out(), _CacheUnpriceable(), Config(), seconds=1.0, lang=None)

    assert report["dollars"] is None
    assert report["dollars_note"] is not None
    assert "token count" in report["dollars_note"]
    # The per-call rows the client DID meter must still reach the report: an
    # unknown TOTAL is not the same fact as no calls having happened.
    assert report["calls"] == 1


def test_coverage_names_the_changed_files_the_engine_never_saw():
    """`prepare` caps context at 25 files, so a large PR is reviewed on part of itself.

    Counted only, this reads as a footnote; NAMED, the reader knows which findings could
    not have been made. The count alone sends them hunting.
    """
    report = cli.usage_report(_out(), _Metered(), Config(), seconds=1.0, lang=None,
                              review_input=_input({"a.py": "x = 1\n"}))

    assert report["coverage"] == {
        "files_in_diff": 2,
        "files_with_context": 1,
        "files_without_context": ["b.py"],
        "files_elided": [],
    }


def test_a_deleted_file_is_not_a_changed_file_without_context():
    """A file the diff removes (`+++ /dev/null`) is not a changed file without context —
    there is nowhere to anchor in a file that no longer exists. This record counted it:
    `files_in_diff: 2, files_without_context: ["old.py"]` for a PR that deleted `old.py`,
    so the summary raised the missing-context alert on every deletion, about a gap "no
    engine change could ever close".

    THIS ASSERTS THE USAGE RECORD'S HALF ONLY — it runs `usage_report` and no
    `ContextPack`. That the manifest's half answers the same is now a property of the
    one derivation both call (`diff.changed_files`), pinned on the manifest side by
    `tests/test_review.py::test_a_fully_deleted_file_is_not_in_the_coverage_denominator`
    and on the rule itself by
    `tests/context/test_diff.py::test_a_deletion_is_read_off_the_dev_null_header_and_an_emptied_file_is_not_one`."""
    # 🔴 THE EMPTIED-BUT-KEPT FILE IS WHAT MAKES THIS TEST DISCRIMINATING, and without it
    # the fixture passed under the rule it replaced: `old.py` and `empty.py` print the
    # SAME `+0,0` hunk header, and only the `+++` line tells them apart. Without this
    # file the test cannot tell the two rules apart.
    diff = (
        "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x = 0\n+x = 1\n"
        "diff --git a/old.py b/old.py\n--- a/old.py\n+++ /dev/null\n@@ -1,2 +0,0 @@\n"
        "-gone = 1\n-gone = 2\n"
        "diff --git a/empty.py b/empty.py\n--- a/empty.py\n+++ b/empty.py\n"
        "@@ -1,2 +0,0 @@\n-kept = 1\n-kept = 2\n"
    )
    report = cli.usage_report(_out(), _Metered(), Config(), seconds=1.0, lang=None,
                              review_input=ReviewInput(diff=diff, pr_description="",
                                                       file_context={"a.py": "x = 1\n"}))

    assert report["coverage"] == {
        "files_in_diff": 2,
        "files_with_context": 1,
        # The emptied file still exists at head and still has no context: it is named,
        # where the deleted one is not counted at all.
        "files_without_context": ["empty.py"],
        "files_elided": [],
    }


def _real_elided_body() -> str:
    """A body carrying an ACTUAL `elide()`-written marker, never a hand-typed one.

    A pasted `"[payload elided: ...]"` string would test this file's typing against
    `carries_marker`'s pattern, not the derivation this task added — which reads
    whatever the real elider actually writes. The payload is long enough that
    eliding it pays for itself (`elide()` only substitutes when the marker is
    shorter than the payload it replaces).
    """
    payload = "A" * 100
    raw = f"before\ndata:image/png;base64,{payload}\nafter\n"
    elided = elide(raw)
    assert "chars, sha1" in elided, "the fixture did not actually elide anything"
    return elided


def test_an_elided_body_is_named_by_the_derivation_that_reads_it():
    """INTEGRATION coverage for `harness/cli.py`'s `"files_elided"` derivation.

    Nothing else in this suite drives a real `carries_marker`-recognisable body
    through `usage_report` — every other fixture here is plain text. This is the
    one seam "derive, don't transport" rests on: the bodies already sitting in
    `file_context`, read by the same predicate the elider itself exposes.
    """
    report = cli.usage_report(
        _out(), _Metered(), Config(), seconds=1.0, lang=None,
        review_input=_input({"a.py": _real_elided_body(), "b.py": "y = 1\n"}),
    )

    assert report["coverage"]["files_elided"] == ["a.py"]
    assert report["coverage"]["files_in_diff"] == 2
    assert report["coverage"]["files_with_context"] == 2
    assert report["coverage"]["files_without_context"] == []


def test_files_elided_positive_control_no_marker_stays_empty():
    """THE CONTROL for the test above. Without it, a derivation that named every
    path regardless of content — or one that never actually looked — would pass
    the assertion above for the wrong reason. Plain bodies, no marker anywhere,
    must leave `files_elided` empty while the other two counts are untouched."""
    report = cli.usage_report(
        _out(), _Metered(), Config(), seconds=1.0, lang=None,
        review_input=_input({"a.py": "x = 1\n", "b.py": "y = 1\n"}),
    )

    assert report["coverage"]["files_elided"] == []
    assert report["coverage"]["files_in_diff"] == 2
    assert report["coverage"]["files_with_context"] == 2


def test_a_dead_lens_reaches_the_report():
    """7.6% of 488 recorded runs finished with a lens gone and said nothing."""
    report = cli.usage_report(_out(lens_failures=[("Security", "429 exhausted")]),
                              _Metered(), Config(), seconds=1.0, lang=None)

    assert report["lens_failures"] == [["Security", "429 exhausted"]]


def test_the_funnel_travels_with_the_cost():
    """`published: 0` has two opposite causes; the cost report must not hide which."""
    report = cli.usage_report(_out(), _Metered(), Config(), seconds=1.0, lang=None)

    assert report["funnel"]["lenses_run"] == 15


class _PartlyPriced:
    """OpenRouter's real shape: one call came back with no `usage.cost` field.

    `OpenRouterClient` records `"cost": None` for that row DELIBERATELY — its own
    `dollars()` applies a per-row table fallback the aggregate here cannot — so this is
    not a malformed row, it is the recorded ABSENCE of a measurement. Every other client
    fixture in this file writes a number on every row, which is why the shape below had
    no test and the defect it carries survived.
    """

    def usage_rows(self):
        return [
            {"stage": "lens", "cost": 0.10, "thoughts": 1000, "seconds": 7.2},
            {"stage": "lens", "cost": None, "thoughts": 900, "seconds": 6.8},
            {"stage": "k1", "cost": 0.01, "thoughts": 20, "seconds": 1.5},
        ]

    def dollars(self):
        return 0.19  # the row-wise table fallback prices the unpriced call at 0.08


def test_an_unpriced_call_is_counted_as_unknown_not_as_free():
    """A cost that was never measured must not be summed as a measured zero.

    AND THE GUARD FOR THIS ALREADY EXISTED, one layer out and unable to fire: a
    since-retired tool outside the package counted `unpriced` when a `by_stage` row's
    `dollars` was `None`, but `usage_report` is the ONLY producer of `by_stage` and it
    seeds `dollars` at `0.0` and adds — so the key it watches can never be `None`.
    `CLAUDE.md`: a gate and the value it selects must search the same set.
    """
    report = cli.usage_report(_out(), _PartlyPriced(), Config(), seconds=1.0, lang=None)
    lens = report["by_stage"]["lens"]

    assert lens["unpriced"] == 1, "the record's counter reads this key"
    assert lens["dollars"] == pytest.approx(0.10), "the priced row, and only it"
    assert lens["calls"] == 2, "the call still happened and is still counted"
    assert report["by_stage"]["k1"]["unpriced"] == 0, (
        "a stage that priced fine must not be tarred by one that did not"
    )


# ---- the flag ----

def test_the_usage_flag_writes_the_report(tmp_path, monkeypatch, capsys):
    def fake_review(review_input, llm, config):
        return _out()

    monkeypatch.setattr("diffox.review.review", fake_review)
    monkeypatch.setattr(cli, "build_client", lambda config: _Metered())
    pr = tmp_path / "pr.json"
    pr.write_text(json.dumps({"diff": _DIFF,
                              "file_context": {"a.py": "x = 1\n", "b.py": "y = 1\n"}}),
                  encoding="utf-8")
    target = tmp_path / "usage.json"

    code = cli.main(["review", "--usage", str(target), str(pr)])

    assert code == 0
    report = json.loads(target.read_text(encoding="utf-8"))
    assert report["dollars"] == pytest.approx(0.16)
    assert report["coverage"]["files_without_context"] == []
    # stdout stays the frozen contract.
    assert set(json.loads(capsys.readouterr().out)) == {
        "comments", "summary", "risk_score"}


def test_an_unwritable_usage_path_does_not_throw_away_the_review(
    tmp_path, monkeypatch, capsys
):
    """Same rule as `--manifest`: the review is finished and already PAID FOR."""
    def fake_review(review_input, llm, config):
        return _out()

    monkeypatch.setattr("diffox.review.review", fake_review)
    monkeypatch.setattr(cli, "build_client", lambda config: _Metered())
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("", encoding="utf-8")
    pr = tmp_path / "pr.json"
    pr.write_text(json.dumps({"diff": _DIFF}), encoding="utf-8")

    code = cli.main(["review", "--usage", str(blocker / "u.json"), str(pr)])
    captured = capsys.readouterr()

    assert code == 0
    assert set(json.loads(captured.out)) == {"comments", "summary", "risk_score"}
    assert "usage" in captured.err
    assert "Traceback" not in captured.err


def test_extra_context_cannot_suppress_the_coverage_warning():
    """Two fields described one thing and were allowed to disagree.

    `files_with_context` counted every key in `file_context`, including files the diff
    never touched. Enough extra context and the count reached `files_in_diff`, which is
    the exact condition the summary uses to decide there is no gap — so extra context
    SUPPRESSED the warning about missing context, while `files_without_context` still
    listed what was missing.
    """
    report = cli.usage_report(
        _out(), _Metered(), Config(), seconds=1.0, lang=None,
        # `b.py` is in the diff and has no context; `extra.py` is not in the diff at all.
        review_input=_input({"a.py": "x = 1\n", "extra.py": "unrelated\n"}),
    )

    assert report["coverage"] == {
        "files_in_diff": 2,
        "files_with_context": 1,          # NOT 2 — `extra.py` is not one of them
        "files_without_context": ["b.py"],
        "files_elided": [],
    }
    # The invariant the two fields owe each other, stated once so neither can drift.
    cov = report["coverage"]
    assert cov["files_with_context"] + len(cov["files_without_context"]) == \
        cov["files_in_diff"]


def test_the_duration_is_measured_rather_than_defaulted(tmp_path, monkeypatch, capsys):
    """A REAL elapsed time, asserted by making the review take a known one.

    THE FOURTH ATTEMPT AT THIS ASSERTION IN ONE DAY, and the first that can fail:

      1. `assert seconds >= 0.0` — elapsed monotonic time cannot be negative.
      2. `assert isinstance(seconds, float)` — true of any float.
      3. `assert seconds == round(seconds, 1)` — `usage_report` already rounds to one
         place, and `round` is idempotent, so this holds for every possible value.
         Verified: `round(99.999, 1)` is `100.0`, and `100.0 == round(100.0, 1)`.

    Each looked like a measurement and was a tautology. This one sleeps a known interval
    inside the review and asserts the report saw it, so hard-coding `_elapsed` fails.
    """
    import time as _time

    def slow_review(review_input, llm, config):
        _time.sleep(0.15)
        return _out()

    monkeypatch.setattr("diffox.review.review", slow_review)
    monkeypatch.setattr(cli, "build_client", lambda config: _Metered())
    pr = tmp_path / "pr.json"
    pr.write_text(json.dumps({"diff": _DIFF}), encoding="utf-8")
    target = tmp_path / "usage.json"

    assert cli.main(["review", "--usage", str(target), str(pr)]) == 0
    capsys.readouterr()

    seconds = json.loads(target.read_text(encoding="utf-8"))["seconds"]
    # 0.15s rounds to 0.1 or 0.2; anything hard-coded to 0.0 fails here.
    assert seconds >= 0.1, f"the review slept 0.15s and the report says {seconds}"


# ---------------------------------------------------------------------------
# WHICH TIER ANSWERED. `GeminiClient.PRICE_BY_MODEL`'s own comment says a wrong tier
# assumption is "visible rather than silent" because "`tiers_used` records which tier
# answered" -- but the field never reached the artifact this CLI writes, so on a
# 100-PR run that cost $18.65 nothing on disk could say it. That is the gap CLAUDE.md
# names: a governance record must outlive the process that wrote it, and data held
# only in a returned object is not a record.
#
# IT IS LOAD-BEARING, not bookkeeping. `google/gemini-3.7-flash` is served at
# $0.375/$1.875 on Vertex-standard and AI-Studio-flex, and at $0.750/$3.750 on
# AI-Studio-standard (OpenRouter's per-endpoint listing, fetched 2026-08-26). We build
# `genai.Client(api_key=...)`, which is AI Studio, and default the tier to "standard"
# -- so the shipped constant is another tier's number unless the 50% campaign is live.
# Whether the published $18.65 is really $37.30 turns on this one string.
# ---------------------------------------------------------------------------


class _Tiered(_Metered):
    """A metering client that also reports which tier each call was served on."""

    def __init__(self, tiers):
        super().__init__()
        self.tiers_used = list(tiers)


def _routed(llm):
    """The client `usage_report` is ACTUALLY handed in production.

    🔴 THE FAKE ABOVE IS NOT WHAT SHIPS, AND FOR ONE PULL REQUEST THAT HID THE WHOLE
    FIELD. `harness/cli.main` builds a `RoutingClient` and passes it to `usage_report`,
    and `RoutingClient` had no `tiers_used` and no `__getattr__` — so the real artifact
    recorded `tiers_used: null` on every run while the three tests below passed against
    an object that answers directly. A test that asks a stand-in a question production
    asks a different object is a test of the stand-in.
    """
    from diffox.config import Config
    from diffox.llm.router import RoutingClient

    return RoutingClient(Config(), {"gemini": llm})


def _report(llm):
    # Reuses this module's own `_out`/`_input` helpers rather than restating the
    # constructors: `AuditManifest` requires `manifest_version`, which a hand-built
    # copy here got wrong on the first run.
    return cli.usage_report(_out(), llm, Config(), seconds=1.0, lang=None,
                            review_input=_input({"a.py": "x = 1\n"}))


def test_the_record_says_which_tier_answered():
    """Not a count: the distinct tiers, so a fallback is readable from the artifact."""
    report = _report(_routed(_Tiered(["standard", "standard", "flex"])))
    assert "tiers_used" in report
    assert report["tiers_used"] == {"standard": 2, "flex": 1}


def test_a_client_that_cannot_report_a_tier_records_None_not_an_empty_dict():
    """`{}` would read as "measured, and nothing was served" -- the absent-key-as-value
    defect this repository has shipped twice. A vendor with no tier concept must be
    distinguishable from a run where every call fell back."""
    report = _report(_routed(_Metered()))  # backing client has no `tiers_used`
    assert "tiers_used" in report
    assert report["tiers_used"] is None


def test_an_empty_tier_list_is_also_None_rather_than_an_empty_dict():
    """A client that tracks tiers but served no call is the same "nothing measured"."""
    report = _report(_routed(_Tiered([])))
    assert report["tiers_used"] is None


def test_ONE_CLIENT_ON_TWO_ROUTES_reports_its_tiers_ONCE():
    """🔴 THE DEFECT `dollars()` ALREADY PAID FOR, ON A NEW FIELD. A gateway answers for
    several prefixes — OpenRouter serves `deepseek/` and `x-ai/` from the SAME object —
    and iterating `routes.values()` counts it once per route. Measured on 2026-08-13:
    `dollars()` returned $0.600 against a true $0.324, exactly $0.276 twice.

    `_distinct` deduplicates BY IDENTITY for that reason, and `tiers_used` fans out over
    the same set. Without this test, dropping `_distinct` from the new property leaves the
    whole suite green while a two-route gateway doubles every tier count.
    """
    from diffox.config import Config
    from diffox.llm.router import RoutingClient

    gateway = _Tiered(["standard", "flex"])
    routed = RoutingClient(Config(), {"deepseek/": gateway, "x-ai/": gateway})
    assert routed.tiers_used == ["standard", "flex"], "the gateway was counted twice"

    # Two DIFFERENT clients are two ledgers, and both must be read.
    both = RoutingClient(Config(), {"a/": _Tiered(["standard"]), "b/": _Tiered(["flex"])})
    assert sorted(both.tiers_used) == ["flex", "standard"]


class _Routed:
    """Rows the OpenRouter client writes: each carries the ENDPOINT that answered."""
    def usage_rows(self):
        return [
            {"stage": "lens", "label": "Security", "provider": "Modal", "output": 800,
             "cost": 0.02, "thoughts": 700, "seconds": 10.0, "outcome": "ok"},
            {"stage": "lens", "label": "Stale Contract", "provider": "Parasail",
             "output": 600, "cost": 0.03, "thoughts": 500, "seconds": 60.0,
             "outcome": "ok"},
            {"stage": "lens", "label": "Test Adequacy", "provider": "unknown",
             "output": 0, "cost": None, "thoughts": 0, "seconds": 45.0,
             "outcome": "failed"},
            {"stage": "k1", "provider": "Modal", "output": 200, "cost": 0.01,
             "thoughts": 20, "seconds": 2.0, "outcome": "ok"},
        ]

    def dollars(self):
        return 0.06


def test_the_report_names_the_endpoint_behind_every_call_and_the_one_that_was_slowest():
    """🔴 THE RECORD COULD NOT SAY WHICH ENDPOINT ANSWERED. `openrouter.py` reads the
    provider off every response and the per-call rows carry it, but `usage.json` — the
    document `reviews.usage` stores — kept only `by_stage` and `models`. So a 1,687s
    production review could be timed and priced and not attributed: the whole 2026-09-02
    routing measurement had to be re-run on the benchmark to learn what the box already
    knew. `by_provider` is the per-endpoint aggregate, `slowest_call` is the one call
    that closed the lens wave — which, the wave being `max()`, is the review's duration.
    """
    report = cli.usage_report(_out(), _Routed(), Config(), seconds=61.0, lang=None)

    # WHOLE-DICT EQUALITY, for the reason `by_stage`'s copy of it gives: a new key here
    # changes what the record's readers read. `unpriced` is the denominator beside every
    # `dollars` — `0` says every row of that endpoint carried a price, and the failed
    # `unknown` row's `1` says its `dollars: 0.0` is a lower bound and not a free call.
    assert report["by_provider"] == {
        "Modal": {"calls": 2, "output": 1000, "seconds": 12.0, "tok_s": 83.3,
                  "dollars": 0.03, "failed": 0, "unpriced": 0},
        "Parasail": {"calls": 1, "output": 600, "seconds": 60.0, "tok_s": 10.0,
                     "dollars": 0.03, "failed": 0, "unpriced": 0},
        "unknown": {"calls": 1, "output": 0, "seconds": 45.0, "tok_s": 0.0,
                    "dollars": 0.0, "failed": 1, "unpriced": 1},
    }
    assert report["slowest_call"] == {
        "stage": "lens", "label": "Stale Contract", "provider": "Parasail",
        "seconds": 60.0, "thoughts": 500, "tok_s": 10.0,
    }


def test_rows_without_an_endpoint_do_not_invent_one():
    """`GeminiClient` rows carry no `provider`. Absent is absent: `by_provider` is
    `None`, not `{}` (measured, and nobody answered) and not a made-up name."""
    report = cli.usage_report(_out(), _Metered(), Config(), seconds=1.0, lang=None)
    assert report["by_provider"] is None
    assert report["slowest_call"] == {"stage": "lens", "label": None, "provider": None,
                                      "seconds": 7.2, "thoughts": 1000, "tok_s": None}


class _PartlyPricedEndpoint:
    """ONE endpoint, one priced row and one the gateway answered without a price.

    The shape `_PartlyPriced` gives `by_stage`, aimed at `by_provider` — where the fix
    `by_stage` already carries was never applied. Both rows name the SAME provider on
    purpose: a bucket that swallows the unpriced row is only visible when the priced row
    keeps the bucket alive, so `_Routed`'s "unknown" row above could not show it.
    """

    def usage_rows(self):
        return [
            {"stage": "lens", "provider": "Modal", "output": 100, "cost": None,
             "thoughts": 10, "seconds": 1.0, "outcome": "ok"},
            {"stage": "lens", "provider": "Modal", "output": 100, "cost": 0.001,
             "thoughts": 10, "seconds": 1.0, "outcome": "ok"},
        ]

    def dollars(self):
        return 0.002  # the row-wise table fallback prices the unpriced call too


def test_an_unpriced_call_is_counted_as_unknown_in_the_ENDPOINT_split_too():
    """The defect `by_stage` fixed, still standing on the aggregate beside it.

    `by_stage` reads `row.get("cost")` and counts `None` under `unpriced`; `by_provider`
    read `float(row.get("cost") or 0.0)` and summed the absence as a measured zero — so
    one artifact carried the same rows under two arithmetics, and the per-endpoint half
    called a row free while the per-stage half said it could not price it. `CLAUDE.md`:
    a missing measurement must be recorded as `None`, never as `0`; and a gate and the
    value it selects must search the same set.
    """
    report = cli.usage_report(_out(), _PartlyPricedEndpoint(), Config(), seconds=1.0, lang=None)
    modal = report["by_provider"]["Modal"]

    assert modal["dollars"] == pytest.approx(0.001), "the priced row, and only it"
    assert modal["unpriced"] == 1, "and the row that could not be priced is SAID"
    assert modal["calls"] == 2, "the call still happened and is still counted"


class _WithADiscardedRow:
    """One endpoint, one row `_call_and_read` marked `discarded` after billing it, and
    one row that genuinely failed — both on the SAME provider so a bucket that merges
    them is visible without a second endpoint to hide behind."""

    def usage_rows(self):
        return [
            {"stage": "lens", "provider": "Modal", "output": 0, "cost": 0.02,
             "thoughts": 32000, "seconds": 9.0, "outcome": "discarded"},
            {"stage": "lens", "provider": "Modal", "output": 0, "cost": None,
             "thoughts": 0, "seconds": 3.0, "outcome": "failed"},
        ]

    def dollars(self):
        return 0.02


def test_a_discarded_row_is_neither_ok_nor_a_failure_in_the_ENDPOINT_split():
    """`discarded` is a call that was billed and then thrown away by `_call_and_read` —
    not a provider refusal. Folding it into `failed` (as `(row.get("outcome") or "ok")
    not in ("ok", "retried")` did) merges a burned call with a capacity refusal in the
    one column that exists to tell them apart, in the same artifact `reviews.usage`
    stores.

    POSITIVE CONTROL ON THE SAME PROVIDER: a row that genuinely failed is still counted,
    so an implementation that stopped counting `failed` altogether would not pass this
    test either.
    """
    report = cli.usage_report(_out(), _WithADiscardedRow(), Config(), seconds=1.0, lang=None)
    modal = report["by_provider"]["Modal"]

    assert modal["calls"] == 2
    assert modal["failed"] == 1, "the genuine failure only — discarded is not folded in"


# ── the judgment seat's transport: the key stays, `None` ──────────────────────────


class _WithJudge:
    """A metered client still carrying a judgment seat with a handover on it, the shape `RoutingClient` had."""

    class _Judge:
        handovers = [{"from": "typesafe", "to": "openrouter", "status": 402, "detail": "Insufficient credits"}]

    judge = _Judge()

    def usage_rows(self):
        return [{"stage": "lens", "cost": 0.001, "seconds": 1.0}]

    def dollars(self):
        return 0.001


def test_a_run_reports_no_judgment_seat_whatever_its_client_carries():
    """THE KEY STAYS, `None`: "this run carried no seat". The judgment seat was deleted on 2026-11-23, and the usage
    record keeps the shape every stored one has — its readers read `None` as they always did. Until then the key said
    which transport the seat ended on (`[]`, a list of handovers, or `"unknown"`), read off the client's `judge`; a
    client that still carries one is not asked, because no review builds one."""
    report = cli.usage_report(_out(), _WithJudge(), Config(), seconds=1.0, lang=None)

    assert "judge_handovers" in report and report["judge_handovers"] is None
    assert report["calls"] == 1, "POSITIVE CONTROL: the client's own rows were read"


def test_the_report_carries_the_intent_the_manifest_recorded():
    out = _out()
    out.manifest.intent = {"summary": "clamp negative charge amount", "change_type": "bugfix"}

    report = cli.usage_report(out, _Metered(), Config(), seconds=1.0, lang=None,
                              review_input=_input({"a.py": "x = 1\n", "b.py": "y = 1\n"}))

    assert report["intent"] == {"summary": "clamp negative charge amount", "change_type": "bugfix"}


def test_a_review_with_no_recorded_intent_reports_none_under_the_key():
    report = cli.usage_report(_out(), _Metered(), Config(), seconds=1.0, lang=None,
                              review_input=_input({"a.py": "x = 1\n", "b.py": "y = 1\n"}))

    assert "intent" in report and report["intent"] is None
