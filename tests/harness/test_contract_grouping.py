# tests/harness/test_contract_grouping.py
"""The output contract's comment granularity, as a setting.

`review_output_to_json` emitted one comment per finding. Measured on the frozen
martian50_pro2 pool with real judge verdicts, grouping the SAME 164 published
findings per file instead scores F1 0.5625 against 0.4834 — precision 0.440 ->
0.600 at unchanged recall, on 105 comments instead of 164 (2.1/PR against 3.3).
Paired PR-clustered
bootstrap: +0.0791, 95% CI [+0.0482, +0.1102], p < 0.0001, three times the 0.026
MDE. Nothing in the engine moves; only how findings are packaged.

THE DEFAULT IS NOW "file". It was held at "none" until the pre-registered
second-judge gate reported, because the offset between our judge and the board's
lives in the duplicate-match channel a merge relies on. The gate came back the
other way: on claude-opus-4-8, the stricter instrument, a merged comment keeps
EVERY match its members had (q = 1.0000, 68/68) and dF1 is +0.0872
CI [+0.060, +0.117] — a LARGER effect than on our own judge.

"none" stays reachable and byte-identical, because every number published before
the flip describes it.
"""
from __future__ import annotations

from diffox.config import Config
from diffox.harness.contract import review_output_to_json
from diffox.models import Category, Finding, ReviewOutput, Severity


def _f(file="src/a.py", line=1, claim="c", scenario="s", sev=Severity.MEDIUM, lens="correctness"):
    return Finding(
        file=file,
        line=line,
        claim=claim,
        failure_scenario=scenario,
        severity=sev,
        category=Category.CORRECTNESS,
        lens=lens,
    )


def _out(findings):
    return ReviewOutput(findings=findings, summary="s", risk_score=0.5)


def test_the_shipped_default_groups_by_file() -> None:
    """"file" -> "none" -> "file", and the third move is a PRODUCT decision, not a new
    measurement of the board.

    The board's harm is real and unretracted: through its verbatim steps 2, 2.5 and 3,
    merging scores -0.0205, CI [-0.0381, -0.0059], P(<=0)=1.000, because its extractor
    splits a longer comment into MORE candidates (105 merged comments became 190 where 164
    unmerged became 182). What changed on 2026-08-20 is that the board is not the customer:
    the primary surface is a hosted reviewer and no extractor sits in that path, and first
    place there was separately measured as unreachable (a perfect selector is still 8
    goldens short; zero noise does not take the slot).

    And grouping cannot move a published number, which is why the flip is cheap: it runs
    AFTER publication, so both rulers score the same findings either way. Replayed on the
    shipped arm (`narrow19`, 19 PRs): 3.58 comment boxes per PR -> 2.11, wrong boxes 26 ->
    14, and RECALL IDENTICAL at 32 goldens.

    Pinned so the default cannot drift a fourth time without someone reading all
    three reasons."""
    assert Config().comment_grouping == "file"
    findings = [_f(file="a.py", claim="one"), _f(file="a.py", claim="two")]
    assert len(review_output_to_json(_out(findings), config=Config())["comments"]) == 1
    # Two files stay two comments: the unit is the FILE, not the pull request.
    two_files = [_f(file="a.py", claim="one"), _f(file="b.py", claim="two")]
    assert len(review_output_to_json(_out(two_files), config=Config())["comments"]) == 2


def test_grouping_by_file_is_still_reachable() -> None:
    """It stays a supported setting: 2.1 comment boxes per PR instead of 3.3 is a
    real reader-facing improvement, and nothing measured on the board bears on it.
    Only the DEFAULT moved."""
    findings = [_f(file="a.py", claim="one"), _f(file="a.py", claim="two")]
    out = review_output_to_json(_out(findings), config=Config(comment_grouping="file"))
    assert len(out["comments"]) == 1


def test_none_still_reproduces_the_old_output_exactly() -> None:
    """Every number this project published before the flip describes "none". It has
    to stay reachable and stay byte-identical, or none of them can be re-read."""
    findings = [_f(file="a.py", claim="one"), _f(file="a.py", claim="two")]
    out = review_output_to_json(_out(findings), config=Config(comment_grouping="none"))
    assert [c["description"] for c in out["comments"]] == ["one\n\ns", "two\n\ns"]


def test_omitting_the_config_entirely_still_means_ungrouped() -> None:
    """`review_output_to_json(out)` is the frozen v1 call form, used in tools and a
    dozen tests. A missing config reads as "none" — the DEFAULT moved, the
    no-config behaviour did not, so no existing caller silently changes shape."""
    findings = [_f(file="a.py", claim="one"), _f(file="a.py", claim="two")]
    assert len(review_output_to_json(_out(findings))["comments"]) == 2


def test_file_grouping_emits_one_comment_per_file() -> None:
    findings = [
        _f(file="a.py", claim="one"),
        _f(file="b.py", claim="two"),
        _f(file="a.py", claim="three"),
    ]
    out = review_output_to_json(_out(findings), config=Config(comment_grouping="file"))
    assert len(out["comments"]) == 2
    assert [c["file"] for c in out["comments"]] == ["a.py", "b.py"]


def test_a_grouped_comment_carries_every_member_claim() -> None:
    findings = [
        _f(file="a.py", claim="one", scenario="s1"),
        _f(file="a.py", claim="two", scenario="s2"),
    ]
    out = review_output_to_json(_out(findings), config=Config(comment_grouping="file"))
    desc = out["comments"][0]["description"]
    for part in ("one", "s1", "two", "s2"):
        assert part in desc


def test_grouping_findings_in_different_files_is_byte_identical_to_not_grouping() -> None:
    """Grouping must be a no-op when it groups nothing, or a review that happens
    to touch one file per finding would silently change its output."""
    findings = [_f(file="a.py", claim="one"), _f(file="b.py", claim="two")]
    ungrouped = review_output_to_json(_out(findings))
    grouped = review_output_to_json(_out(findings), config=Config(comment_grouping="file"))
    assert ungrouped == grouped


def test_grouped_comment_takes_the_worst_severity_and_its_line() -> None:
    findings = [
        _f(file="a.py", line=10, claim="low one", sev=Severity.LOW),
        _f(file="a.py", line=42, claim="bad one", sev=Severity.CRITICAL),
    ]
    comment = review_output_to_json(_out(findings), config=Config(comment_grouping="file"))["comments"][0]
    assert comment["severity"] == "critical"
    assert comment["line"] == 42


def test_grouped_comment_drops_fix_rather_than_offering_the_wrong_one() -> None:
    a, b = _f(file="a.py", claim="one"), _f(file="a.py", claim="two")
    a.fix = "--- a patch"
    out = review_output_to_json(_out([a, b]), config=Config(comment_grouping="file"))
    assert "fix" not in out["comments"][0]


def test_ungrouped_comment_still_carries_its_fix() -> None:
    a = _f(file="a.py", claim="one")
    a.fix = "--- a patch"
    assert review_output_to_json(_out([a]))["comments"][0]["fix"] == "--- a patch"


def test_summary_and_risk_score_are_untouched_by_grouping() -> None:
    findings = [_f(file="a.py", claim="one"), _f(file="a.py", claim="two")]
    out = review_output_to_json(_out(findings), config=Config(comment_grouping="file"))
    assert out["summary"] == "s"
    assert out["risk_score"] == 0.5


def test_an_unknown_grouping_value_raises_rather_than_publishing_ungrouped() -> None:
    """A typo in a config value must not silently emit the default arm and let a
    run be reported as a grouped one."""
    findings = [_f(file="a.py", claim="one")]
    try:
        review_output_to_json(_out(findings), config=Config(comment_grouping="per-file"))
    except ValueError as exc:
        assert "per-file" in str(exc)
    else:
        raise AssertionError("expected ValueError")
