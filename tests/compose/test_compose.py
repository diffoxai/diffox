# tests/compose/test_compose.py
"""Grouping findings into comments, and rendering a group as one comment.

Why this module exists: on this benchmark `fp` counts CANDIDATES that match no
golden, so a comment whose group contains one match costs nothing for the members
that miss. Measured on the frozen martian50_pro2 pool, grouping per (PR, file)
moves the raw pool from F1 0.4744 to 0.6007 and the shipped published set from
0.4834 to 0.5681 without touching the engine. All of it rests on whether a merged
comment still matches the golden its member matched — which is what a
merge-retention measurement measures and what these primitives have to render
faithfully for that measurement to mean anything.

The load-bearing test in here is
`test_single_member_group_is_byte_identical_to_the_shipped_contract`:
grouping must be a no-op when it groups nothing, or every number the project has
already published stops being comparable.
"""
from __future__ import annotations

from diffox.compose import group_findings, merged_finding, render_group
from diffox.harness.contract import review_output_to_json
from diffox.models import Category, Finding, ReviewOutput, Severity


def f(file="src/a.py", line=1, claim="c", scenario="s", sev=Severity.MEDIUM, lens="correctness"):
    return Finding(
        file=file,
        line=line,
        claim=claim,
        failure_scenario=scenario,
        severity=sev,
        category=Category.CORRECTNESS,
        lens=lens,
    )


# --- grouping ---------------------------------------------------------------


def test_none_strategy_gives_one_group_per_finding() -> None:
    xs = [f(claim="a"), f(claim="b")]
    assert group_findings(xs, "none") == [[xs[0]], [xs[1]]]


def test_file_strategy_groups_by_file() -> None:
    a, b, c = f(file="x.py", claim="a"), f(file="y.py", claim="b"), f(file="x.py", claim="c")
    assert group_findings([a, b, c], "file") == [[a, c], [b]]


def test_file_lens_strategy_keeps_lenses_apart() -> None:
    a = f(file="x.py", lens="correctness")
    b = f(file="x.py", lens="security")
    c = f(file="x.py", lens="correctness")
    assert group_findings([a, b, c], "file_lens") == [[a, c], [b]]


def test_region_strategy_groups_nearby_lines_in_one_file() -> None:
    a, b, c = f(line=10), f(line=14), f(line=90)
    groups = group_findings([a, b, c], "region:10")
    assert groups == [[a, b], [c]]


def test_region_strategy_does_not_cross_files() -> None:
    a, b = f(file="x.py", line=10), f(file="y.py", line=10)
    assert group_findings([a, b], "region:10") == [[a], [b]]


def test_group_order_follows_first_appearance() -> None:
    """Determinism: dict insertion order, never set iteration. A grouping whose
    order moved between processes would reorder published comments and the
    attention budget would cut a different finding each run."""
    a, b, c = f(file="z.py", claim="a"), f(file="a.py", claim="b"), f(file="z.py", claim="c")
    assert group_findings([a, b, c], "file") == [[a, c], [b]]


def test_empty_input_gives_no_groups() -> None:
    assert group_findings([], "file") == []


def test_unknown_strategy_is_an_error_not_a_silent_fallback() -> None:
    """A typo in a config value must not silently publish ungrouped comments and
    report them as a grouped arm."""
    try:
        group_findings([f()], "per-file")
    except ValueError as exc:
        assert "per-file" in str(exc)
    else:
        raise AssertionError("expected ValueError")


# --- rendering --------------------------------------------------------------


def test_single_member_group_is_byte_identical_to_the_shipped_contract() -> None:
    """The regression guard. `review_output_to_json` joins claim and scenario with
    one blank line; a one-member group must produce that exact string, so turning
    grouping on with strategy `none` cannot move any published number."""
    one = f(claim="x is null", scenario="call f(None)")
    shipped = review_output_to_json(ReviewOutput(findings=[one], summary="", risk_score=0.0))
    assert render_group([one], "blocks") == shipped["comments"][0]["description"]
    assert render_group([one], "split") == shipped["comments"][0]["description"]


def test_a_missing_scenario_never_becomes_a_trailing_separator() -> None:
    assert render_group([f(claim="x", scenario="")], "blocks") == "x"


def test_blocks_variant_renders_each_member_as_the_contract_would() -> None:
    a = f(claim="claim A", scenario="scenario A")
    b = f(claim="claim B", scenario="scenario B")
    assert render_group([a, b], "blocks") == (
        "claim A\n\nscenario A\n\nclaim B\n\nscenario B"
    )


def test_split_variant_keeps_claims_and_scenarios_in_their_own_fields() -> None:
    """`split` exists to hold the JUDGE PROMPT's shape fixed while the content
    grows: `_judge_user` renders claim and failure_scenario separately, so a
    variant that folds everything into `claim` changes two things at once and the
    measurement cannot say which one moved the verdict."""
    a = f(claim="claim A", scenario="scenario A")
    b = f(claim="claim B", scenario="scenario B")
    m = merged_finding([a, b], "split")
    assert m.claim == "claim A\n\nclaim B"
    assert m.failure_scenario == "scenario A\n\nscenario B"


def test_blocks_variant_puts_everything_in_the_claim() -> None:
    """...because that is the single `description` string the product actually
    emits, so this is the variant whose q generalises to production."""
    a = f(claim="claim A", scenario="scenario A")
    b = f(claim="claim B", scenario="scenario B")
    m = merged_finding([a, b], "blocks")
    assert m.claim == "claim A\n\nscenario A\n\nclaim B\n\nscenario B"
    assert m.failure_scenario == ""


def test_merged_finding_of_one_returns_that_finding_unchanged() -> None:
    """Not a copy with equal fields — the same object. Anything else risks a
    prompt that differs by a whitespace nobody intended."""
    one = f()
    assert merged_finding([one], "blocks") is one


# --- location and severity election ----------------------------------------


def test_merged_comment_carries_the_worst_severity() -> None:
    a = f(claim="a", sev=Severity.LOW)
    b = f(claim="b", sev=Severity.CRITICAL)
    c = f(claim="c", sev=Severity.MEDIUM)
    assert merged_finding([a, b, c], "blocks").severity is Severity.CRITICAL


def test_merged_comment_anchors_on_the_worst_severity_member() -> None:
    """The reader's eye lands where the comment is anchored, so it should land on
    the worst thing in the bundle. Martian scores no location at all (goldens
    carry file="" and line=0), so this rule is a PRODUCT choice, not a scoring one."""
    a = f(line=10, sev=Severity.LOW)
    b = f(line=42, sev=Severity.HIGH)
    assert merged_finding([a, b], "blocks").line == 42


def test_severity_ties_anchor_on_the_earliest_line() -> None:
    """Deterministic tie-break, and the earliest line is the one a reader reaches
    first when scrolling the diff."""
    a = f(line=42, sev=Severity.HIGH)
    b = f(line=10, sev=Severity.HIGH)
    assert merged_finding([a, b], "blocks").line == 10


def test_merged_comment_keeps_the_group_file() -> None:
    a, b = f(file="x.py", line=1), f(file="x.py", line=2)
    assert merged_finding([a, b], "blocks").file == "x.py"


def test_merged_comment_drops_fixes_rather_than_picking_one() -> None:
    """A `fix` is a unified diff for ONE defect. Attaching one member's patch to a
    comment that describes three would offer a fix that does not fix what the
    comment says."""
    a = f(claim="a")
    a.fix = "--- patch"
    b = f(claim="b")
    assert merged_finding([a, b], "blocks").fix is None
    assert merged_finding([a], "blocks").fix == "--- patch"


def test_merging_an_empty_group_is_an_error() -> None:
    try:
        merged_finding([], "blocks")
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")


# --- the numbered description shape (`Config.description_shape`) ------------
#
# A SHAPE, NOT A GROUPING. It moves how every comment is written, one-member comments
# included, which is why the byte-identity guard above is scoped to `blocks` and `split`:
# those must be a no-op when they group nothing, and this one is chosen explicitly so that
# it is not. What it is for is the board's extractor, which cut the shipped arm's 186
# findings into 279 candidates when each scenario sat in its own paragraph and into 232
# when each finding was one numbered paragraph. Inside the paragraph the scenario is
# marked as the claim's consequence (`compose.CONSEQUENCE`): joined by a bare space the
# extractor still cut claim and effect into two issues.


def test_numbered_writes_each_member_as_one_numbered_paragraph() -> None:
    a = f(claim="claim A", scenario="scenario A")
    b = f(claim="claim B", scenario="scenario B")
    assert render_group([a, b], "numbered") == (
        "1. claim A — Consequence: scenario A\n\n2. claim B — Consequence: scenario B"
    )


def test_numbered_numbers_a_comment_of_one_as_well() -> None:
    """The arm on the board was measured with this, so a lone finding is item 1 too."""
    assert render_group([f(claim="x is null", scenario="call f(None)")], "numbered") == (
        "1. x is null — Consequence: call f(None)"
    )


def test_numbered_leaves_no_trailing_space_where_a_scenario_is_missing() -> None:
    assert render_group([f(claim="x", scenario="")], "numbered") == "1. x"


def test_numbered_names_no_consequence_where_one_half_is_missing() -> None:
    """The label joins a claim to its effect; with either half absent there is nothing to join, and a dangling
    "Consequence:" would be text the board's extractor reads."""
    assert render_group([f(claim="", scenario="call f(None)")], "numbered") == "1. call f(None)"
    assert render_group([f(claim="x is null", scenario="  ")], "numbered") == "1. x is null"


def test_numbered_merge_of_one_is_a_copy_and_keeps_the_fix() -> None:
    """A copy, because `blocks` hands back the very object and a shape that rewrites the
    claim must not write it into the finding the corridor and the record still hold. The
    fix stays: it fixes the one defect the comment names."""
    one = f(claim="x is null", scenario="call f(None)")
    one.fix = "--- patch"
    m = merged_finding([one], "numbered")
    assert m is not one
    assert (m.claim, m.failure_scenario, m.fix) == ("1. x is null — Consequence: call f(None)", "", "--- patch")
    assert (one.claim, one.failure_scenario) == ("x is null", "call f(None)")


def test_numbered_merge_of_many_keeps_the_election_rules() -> None:
    a = f(claim="a", scenario="sa", line=10, sev=Severity.LOW)
    a.fix = "--- patch"
    b = f(claim="b", scenario="sb", line=42, sev=Severity.HIGH)
    m = merged_finding([a, b], "numbered")
    assert (m.claim, m.failure_scenario) == ("1. a — Consequence: sa\n\n2. b — Consequence: sb", "")
    assert (m.severity, m.line, m.fix) == (Severity.HIGH, 42, None)


def test_the_contract_writes_the_numbered_shape_when_the_config_names_it() -> None:
    from diffox.config import Config

    out = ReviewOutput(findings=[f(file="x.py", line=1, claim="a", scenario="sa"),
                                 f(file="x.py", line=9, claim="b", scenario="sb"),
                                 f(file="y.py", line=3, claim="c", scenario="sc")],
                       summary="", risk_score=0.0)
    shaped = review_output_to_json(out, Config(comment_grouping="file", description_shape="numbered"))
    assert [c["description"] for c in shaped["comments"]] == [
        "1. a — Consequence: sa\n\n2. b — Consequence: sb", "1. c — Consequence: sc"]
    shipped = review_output_to_json(out, Config(comment_grouping="file"))
    assert [c["description"] for c in shipped["comments"]] == ["a\n\nsa\n\nb\n\nsb", "c\n\nsc"], \
        "POSITIVE CONTROL: the default shape is today's"


def test_a_shape_the_contract_does_not_know_is_refused() -> None:
    from diffox.compose import published_findings
    from diffox.config import Config

    try:
        published_findings([f()], Config(description_shape="split"))
    except ValueError:
        pass
    else:
        raise AssertionError("`split` is a judge experiment, not a shape a comment is written in")
