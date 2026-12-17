import pytest

from diffox.config import Config
from diffox.models import IndependenceAttestation, Provenance, ReviewInput
from diffox.govern import provenance
from diffox.govern.manifest import _JUDGE_FIELDS
from diffox.govern.provenance import (
    AI_AUTHOR_PATTERNS,
    _vendor,
    attest_independence,
    detect_provenance,
)


def test_patterns_are_regex_model_pairs():
    assert isinstance(AI_AUTHOR_PATTERNS, list)
    assert AI_AUTHOR_PATTERNS, "pattern table must not be empty"
    for entry in AI_AUTHOR_PATTERNS:
        assert isinstance(entry, tuple) and len(entry) == 2
        regex, model = entry
        assert isinstance(regex, str) and regex
        assert isinstance(model, str) and model == model.lower()


def test_detect_from_commit_trailer_claude():
    ri = ReviewInput(
        diff="d",
        commit_trailers=["Co-Authored-By: Claude <noreply@anthropic.com>"],
    )
    prov = detect_provenance(ri)
    assert isinstance(prov, Provenance)
    assert prov.ai_authored is True
    assert prov.author_model == "claude"
    assert prov.signals == ["commit_trailers: Co-Authored-By: Claude"]


def test_detect_from_commit_message_generated_with_claude_code():
    ri = ReviewInput(
        diff="d",
        commit_messages=["fix: null guard\n\n🤖 Generated with [Claude Code]"],
    )
    prov = detect_provenance(ri)
    assert prov.ai_authored is True
    assert prov.author_model == "claude"
    assert prov.signals == ["commit_messages: Generated with [Claude Code]"]


def test_detect_from_pr_description_explicit_model_id():
    ri = ReviewInput(diff="d", pr_description="Drafted by claude-opus-4-8 then edited.")
    prov = detect_provenance(ri)
    assert prov.ai_authored is True
    assert prov.author_model == "claude"
    assert prov.signals == ["pr_description: claude-opus-4-8"]


@pytest.mark.parametrize(
    "trailer,expected",
    [
        ("Co-authored-by: Cursor Agent <agent@cursor.com>", "cursor"),
        ("Co-authored-by: Copilot <198982749+Copilot@users.noreply.github.com>", "github-copilot"),
        ("Co-authored-by: aider (gpt-4o) <noreply@aider.chat>", "aider"),
        ("Co-Authored-By: Devin AI <devin-ai-integration[bot]@users.noreply.github.com>", "devin"),
        ("Co-authored-by: openai-codex[bot] <codex@openai.com>", "codex"),
    ],
)
def test_detect_covers_real_world_agent_trailers(trailer, expected):
    prov = detect_provenance(ReviewInput(diff="d", commit_trailers=[trailer]))
    assert prov.ai_authored is True
    assert prov.author_model == expected
    assert prov.signals


def test_no_evidence_is_unknown_never_false():
    ri = ReviewInput(
        diff="d",
        pr_description="Refactor the retry loop.",
        commit_messages=["refactor: extract helper"],
        commit_trailers=["Signed-off-by: Ada Lovelace <ada@example.com>"],
    )
    prov = detect_provenance(ri)
    # unknown is NOT the same as human-authored
    assert prov.ai_authored is None
    assert prov.ai_authored is not False
    assert prov.author_model is None
    assert prov.signals == []


def test_signals_are_deduped_and_source_ordered():
    ri = ReviewInput(
        diff="d",
        pr_description="Co-Authored-By: Claude",
        commit_messages=["Co-Authored-By: Claude", "Co-Authored-By: Claude"],
        commit_trailers=["Co-Authored-By: Claude"],
    )
    prov = detect_provenance(ri)
    assert prov.signals == [
        "commit_trailers: Co-Authored-By: Claude",
        "commit_messages: Co-Authored-By: Claude",
        "pr_description: Co-Authored-By: Claude",
    ]


def test_reviewer_models_are_the_configured_review_models_deduped():
    config = Config()
    att = attest_independence(Provenance(), config)
    assert isinstance(att, IndependenceAttestation)
    # finder + verify + mechanical, order-preserving dedup (a dedup model was the fourth
    # until it left `Config` on 2026-11-25). THE JUDGE IS NOT HERE — see the test below.
    #
    # ONE REVIEWER since 2026-08-13: the shipped stack runs every stage on ONE model,
    # so the dedup collapses finder, verify and mechanical into a single entry. That
    # is the honest count and it is the whole point of the dedup — a manifest naming
    # three reviewers when one model makes every call would be exactly the drift this
    # attestation prevents.
    #
    # It also means this test cannot show that the ORDER is the stage order;
    # `test_reviewer_models_preserve_order_when_every_stage_differs` below carries
    # that, which is why it uses three distinct ids.
    #
    # TWO REVIEWERS from 2026-09-27, when the finder moved to its own seat and the corridor's
    # stages stayed on theirs — and ONE AGAIN since 2026-11-24, when `Config()` became the look
    # (step 6b-3), whose three seats are one model. The ids are read off the config, never
    # written here.
    assert config.finder_model == config.verify_model == config.mechanical_model
    assert att.reviewer_models == [config.finder_model]


@pytest.mark.parametrize("field", sorted(_JUDGE_FIELDS))
def test_the_judge_is_not_a_reviewer_however_it_is_configured(field):
    """`review()` never calls the judge — `manifest._JUDGE_FIELDS` is the one list
    that says so, and `review_id` already excludes exactly these fields.

    Attesting against a model that never read the code is wrong in the direction
    that matters: every PR carrying Claude Code's default `Co-Authored-By` trailer
    was recorded "reviewer independence is NOT satisfied" against `claude-opus-4-8`,
    a judge the shipped configuration does not run. Parametrised over the field
    list rather than over two hard-coded names so a third judge field cannot be
    added on one side only.
    """
    other = ["judge/only"] if field == "judge_models" else "judge/only"
    att = attest_independence(Provenance(), Config(**{field: other}))
    assert att.reviewer_models == attest_independence(Provenance(), Config()).reviewer_models
    assert "judge/only" not in att.reviewer_models


@pytest.mark.parametrize("field", sorted(_JUDGE_FIELDS))
def test_a_judge_field_named_in_the_stage_list_is_still_filtered_out(field, monkeypatch):
    """What makes `_reviewer_models`' `_JUDGE_FIELDS` filter load-bearing rather
    than decoration: the stage tuple and the judge list are two hand-written
    lists, and the filter is what keeps a name added to the wrong one from
    putting a judge back into a compliance artifact. Drop the filter and this
    goes red; the test above cannot see it, because the tuple is correct today.
    """
    expected = attest_independence(Provenance(), Config()).reviewer_models
    monkeypatch.setattr(
        provenance, "_STAGE_MODEL_FIELDS", provenance._STAGE_MODEL_FIELDS + (field,)
    )
    other = ["judge/only"] if field == "judge_models" else "judge/only"
    att = attest_independence(Provenance(), Config(**{field: other}))
    assert "judge/only" not in att.reviewer_models
    assert att.reviewer_models == expected


def test_a_claude_authored_pr_is_independent_of_a_seat_off_anthropic():
    """The whole point of the exclusion, end to end: a seat that is not an Anthropic
    model reviews a PR written by Claude Code independently — and used to be attested
    otherwise against a judge that never ran. THE SEATS ARE NAMED HERE: they were the
    shipped ones until `Config()` became the look on 2026-11-24, whose seats are Claude's
    (`test_author_model_matching_a_reviewer_model_is_not_independent` is that case)."""
    prov = detect_provenance(
        ReviewInput(diff="d", commit_trailers=["Co-Authored-By: Claude <noreply@anthropic.com>"])
    )
    off = "openai/gpt-6-luna"
    att = attest_independence(prov, Config(finder_model=off, verify_model=off, mechanical_model=off))
    assert att.author_model == "claude"
    assert att.independent is True
    assert Config().judge_model not in att.basis


def test_reviewer_models_preserve_order_when_every_stage_differs():
    """The dedup above collapses three, so on defaults it cannot show that the
    order is the stage order rather than, say, sorted. Three distinct models can:
    the stage order is neither sorted nor its reverse."""
    att = attest_independence(Provenance(), Config(
        finder_model="claude-sonnet-5",
        verify_model="openai/gpt-5.6-luna",
        mechanical_model="claude-opus-4-8",
    ))
    assert att.reviewer_models == [
        "claude-sonnet-5",
        "openai/gpt-5.6-luna",
        "claude-opus-4-8",
    ]


def test_unknown_author_is_independent_but_basis_says_no_evidence():
    att = attest_independence(Provenance(), Config())
    assert att.author_model is None
    assert att.independent is True
    assert "AISVS AC.4.1" in att.basis and "AC.8" in att.basis
    assert "no ai author model" in att.basis.lower()


def test_author_model_matching_a_reviewer_model_is_not_independent():
    # EDGE CASE: the same Claude family wrote the code and would review it. The
    # conflicting model has to be a REVIEWER (the finder here) — a judge does not
    # read the code, so naming one would prove nothing about AC.4.1.
    prov = detect_provenance(
        ReviewInput(diff="d", commit_trailers=["Co-Authored-By: Claude <noreply@anthropic.com>"])
    )
    att = attest_independence(prov, Config(finder_model="claude-sonnet-5"))
    assert att.author_model == "claude"
    assert att.independent is False
    assert "claude-sonnet-5" in att.basis
    assert "AISVS AC.4.1" in att.basis and "AC.8" in att.basis


def test_exact_model_id_author_is_not_independent():
    prov = Provenance(ai_authored=True, author_model="claude-opus-4-8", signals=["x"])
    att = attest_independence(prov, Config(verify_model="claude-opus-4-8"))
    assert att.independent is False


def test_different_vendor_author_is_independent():
    prov = detect_provenance(
        ReviewInput(diff="d", commit_trailers=["Co-authored-by: Cursor Agent <agent@cursor.com>"])
    )
    att = attest_independence(prov, Config())
    assert att.author_model == "cursor"
    assert att.independent is True
    assert "AISVS AC.4.1" in att.basis


def test_same_vendor_different_brand_is_not_independent():
    # EDGE CASE: OpenAI Codex wrote it, an OpenAI REVIEWER would review it (the
    # mechanical model, which K1 grounding really calls — a judge reads nothing, so
    # naming one here would prove nothing). Different brand strings, same vendor ->
    # AC.4.1 independence must NOT be claimed.
    prov = detect_provenance(
        ReviewInput(
            diff="d",
            commit_trailers=["Co-authored-by: openai-codex[bot] <codex@openai.com>"],
        )
    )
    att = attest_independence(prov, Config(mechanical_model="gpt-5.1"))
    assert att.author_model == "codex"
    assert att.independent is False
    assert "gpt-5.1" in att.basis


def test_a_gateway_prefixed_reviewer_is_still_matched_by_vendor():
    """The same case as above written the way the shipped configs write it. `_vendor`
    used to split on `-` BEFORE `/`, so `openai/gpt-5.6-luna` became `'openai/gpt'`,
    which is in no alias table — and a Codex-authored change reviewed by an OpenAI
    model was attested independent, in a compliance artifact."""
    prov = detect_provenance(
        ReviewInput(
            diff="d",
            commit_trailers=["Co-authored-by: openai-codex[bot] <codex@openai.com>"],
        )
    )
    att = attest_independence(prov, Config(finder_model="openai/gpt-5.6-luna"))
    assert att.author_model == "codex"
    assert att.independent is False
    assert "openai/gpt-5.6-luna" in att.basis


@pytest.mark.parametrize(
    "model,vendor",
    [
        # Gateway ids: the vendor is named BEFORE the slash.
        ("openai/gpt-5.6-luna", "openai"),
        ("google/gemini-3.7-flash", "google"),
        ("meta/muse-spark-1.3-contributor", "meta"),
        ("z-ai/glm-5.3-flash", "z-ai"),
        # An unknown gateway prefix must not hide a family we DO know: the
        # conservative answer is the one AC.4.1 owes.
        ("someone/claude-opus-4-8", "anthropic"),
        # Bare ids: unchanged by the partition.
        ("claude-opus-4-8", "anthropic"),
        ("gemini-3.7-flash", "google"),
        ("gpt-5.1", "openai"),
        ("cursor", "cursor"),
    ],
)
def test_vendor_reads_the_gateway_prefix_before_the_family(model, vendor):
    assert _vendor(model) == vendor


def test_ai_co_author_conflict_is_not_hidden_by_the_first_author():
    # EDGE CASE (false-attestation guard): two agents co-authored the change.
    # `Provenance.author_model` only records the FIRST hit in scan order ("cursor"),
    # but Claude is named in the very same evidence and Claude models do the review.
    # Attesting only against the first author would publish `independent=True` for a
    # change one of its reviewers helped write -- a false AISVS AC.4.1 claim.
    prov = detect_provenance(
        ReviewInput(
            diff="d",
            commit_trailers=[
                "Co-authored-by: Cursor Agent <agent@cursor.com>",
                "Co-Authored-By: Claude <noreply@anthropic.com>",
            ],
        )
    )
    assert prov.author_model == "cursor"  # first-in-scan-order, unchanged
    att = attest_independence(prov, Config(finder_model="claude-sonnet-5"))
    assert att.independent is False
    assert "claude" in att.basis.lower()


def test_attestation_is_deterministic():
    prov = Provenance(ai_authored=True, author_model="claude", signals=["s"])
    a = attest_independence(prov, Config())
    b = attest_independence(prov, Config())
    assert (a.author_model, a.reviewer_models, a.independent, a.basis) == (
        b.author_model,
        b.reviewer_models,
        b.independent,
        b.basis,
    )
