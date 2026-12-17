# tests/understand/test_intent.py
from diffox.llm.schemas import INTENT_SCHEMA
from diffox.models import (
    ChangedRange, ContextPack, GitContext, Hunk, Intent, ReviewInput,
)
from diffox.understand.intent import infer_intent, VALID_CHANGE_TYPES
from tests.fakes import FakeLLMClient


def _pack() -> ContextPack:
    ri = ReviewInput(
        diff="",
        pr_description="Fix off-by-one in pagination offset",
        commit_messages=["fix: correct offset calc", "test: add pagination test"],
    )
    hunk = Hunk(
        file="src/paginate.py",
        old_start=10, old_lines=3, new_start=10, new_lines=4,
        header="@@ -10,3 +10,4 @@ def page(",
        lines=[" def page(items, n):", "-    return items[n:]", "+    return items[n - 1:]", "+    # fixed"],
    )
    return ContextPack(
        review_input=ri,
        hunks=[hunk],
        changed_ranges=[ChangedRange(file="src/paginate.py", start_line=10, end_line=13)],
        changed_symbols=[],
        blast=[],
        git=GitContext(),
    )


def test_infer_intent_maps_llm_output_to_intent():
    llm = FakeLLMClient(structured_responses=[
        {"summary": "Fix off-by-one in pagination offset", "change_type": "bugfix"},
    ])
    intent = infer_intent(_pack(), llm)
    assert isinstance(intent, Intent)
    assert intent.summary == "Fix off-by-one in pagination offset"
    assert intent.change_type == "bugfix"


def test_infer_intent_passes_description_commits_and_diff_summary_to_llm():
    llm = FakeLLMClient(structured_responses=[
        {"summary": "s", "change_type": "feature"},
    ])
    infer_intent(_pack(), llm)
    call = llm.calls[-1]
    assert "Fix off-by-one in pagination offset" in call.user  # pr_description
    assert "fix: correct offset calc" in call.user              # commit message
    assert "src/paginate.py" in call.user                       # diff summary file
    assert "+2/-1" in call.user                                 # add/remove counts (2 added, 1 removed)


def test_infer_intent_falls_back_to_chore_on_invalid_change_type():
    llm = FakeLLMClient(structured_responses=[
        {"summary": "weird", "change_type": "banana"},
    ])
    intent = infer_intent(_pack(), llm)
    assert intent.change_type == "chore"
    assert "banana" not in VALID_CHANGE_TYPES


# --- call discipline -------------------------------------------------------


def test_infer_intent_makes_exactly_one_structured_call():
    """Intent runs once per review: no retry, no second opinion."""
    llm = FakeLLMClient(structured_responses=[
        {"summary": "s", "change_type": "refactor"},
    ])
    infer_intent(_pack(), llm)
    assert len(llm.calls) == 1
    assert llm.calls[0].method == "complete_structured"


def test_infer_intent_requests_intent_schema_and_default_tier():
    """Model is left to the client (=> config.finder_model, never hardcoded);
    effort is pinned low because this is a one-shot classification.
    cache_prefix is deliberately not sent: the intent call does not join the
    finders' shared-prefix cache."""
    llm = FakeLLMClient(structured_responses=[
        {"summary": "s", "change_type": "docs"},
    ])
    infer_intent(_pack(), llm)
    call = llm.calls[0]
    assert call.schema is INTENT_SCHEMA
    assert call.model is None
    assert call.effort == "low"
    assert call.cache_prefix is None
    assert isinstance(call.system, str) and call.system


def test_infer_intent_prompt_is_deterministic():
    """Same pack -> byte-identical prompt (no timestamps, no set iteration)."""
    users = []
    for _ in range(2):
        llm = FakeLLMClient(structured_responses=[
            {"summary": "s", "change_type": "chore"},
        ])
        infer_intent(_pack(), llm)
        users.append(llm.calls[0].user)
    assert users[0] == users[1]


# --- change_type is a kill path: every valid type must survive ------------


def test_every_valid_change_type_round_trips():
    for ct in sorted(VALID_CHANGE_TYPES):
        llm = FakeLLMClient(structured_responses=[{"summary": "s", "change_type": ct}])
        assert infer_intent(_pack(), llm).change_type == ct


def test_change_type_is_normalized_before_validation():
    llm = FakeLLMClient(structured_responses=[
        {"summary": "s", "change_type": "  BugFix \n"},
    ])
    assert infer_intent(_pack(), llm).change_type == "bugfix"


# --- hostile / malformed model output --------------------------------------


def test_missing_keys_degrade_to_wellformed_intent():
    llm = FakeLLMClient(structured_responses=[{}])
    intent = infer_intent(_pack(), llm)
    assert intent.summary == ""
    assert intent.change_type == "chore"


def test_null_values_never_become_the_string_none():
    llm = FakeLLMClient(structured_responses=[
        {"summary": None, "change_type": None},
    ])
    intent = infer_intent(_pack(), llm)
    assert isinstance(intent.summary, str)
    assert intent.summary == ""          # NOT "None"
    assert intent.change_type == "chore"


def test_wrong_types_degrade_instead_of_crashing():
    llm = FakeLLMClient(structured_responses=[
        {"summary": 42, "change_type": ["bugfix"]},
    ])
    intent = infer_intent(_pack(), llm)
    assert isinstance(intent.summary, str)
    assert intent.summary == ""
    assert intent.change_type == "chore"


def test_non_dict_result_degrades_instead_of_crashing():
    for bad in (None, ["summary"], "bugfix", 7):
        llm = FakeLLMClient(structured_responses=[bad])
        intent = infer_intent(_pack(), llm)
        assert isinstance(intent, Intent)
        assert intent.summary == ""
        assert intent.change_type == "chore"


def test_empty_strings_degrade_to_chore():
    llm = FakeLLMClient(structured_responses=[
        {"summary": "   ", "change_type": "   "},
    ])
    intent = infer_intent(_pack(), llm)
    assert intent.summary == ""
    assert intent.change_type == "chore"


# --- empty / degenerate inputs ---------------------------------------------


def _empty_pack() -> ContextPack:
    return ContextPack(
        review_input=ReviewInput(diff=""),
        hunks=[],
        changed_ranges=[],
        changed_symbols=[],
        blast=[],
        git=GitContext(),
    )


def test_empty_pack_does_not_crash():
    llm = FakeLLMClient(structured_responses=[
        {"summary": "empty change", "change_type": "chore"},
    ])
    intent = infer_intent(_empty_pack(), llm)
    assert intent.change_type == "chore"
    user = llm.calls[0].user
    assert "(none)" in user  # empty pr_description and commit list are labelled
    assert "Changed files (0)" in user


def test_hunk_with_no_lines_does_not_crash():
    pack = _empty_pack()
    pack.hunks = [Hunk(file="a.py", old_start=1, old_lines=0, new_start=1,
                       new_lines=0, header="@@ -1,0 +1,0 @@", lines=[])]
    llm = FakeLLMClient(structured_responses=[{"summary": "s", "change_type": "chore"}])
    infer_intent(pack, llm)
    assert "a.py (+0/-0)" in llm.calls[0].user


def test_multiple_files_and_hunks_are_aggregated_and_sorted():
    pack = _empty_pack()
    pack.hunks = [
        Hunk(file="z.py", old_start=1, old_lines=1, new_start=1, new_lines=1,
             header="", lines=["+z1", "-z0"]),
        Hunk(file="a.py", old_start=1, old_lines=1, new_start=1, new_lines=1,
             header="", lines=["+a1", "+a2", " ctx"]),
        Hunk(file="a.py", old_start=9, old_lines=1, new_start=9, new_lines=1,
             header="", lines=["-a0"]),
    ]
    llm = FakeLLMClient(structured_responses=[{"summary": "s", "change_type": "chore"}])
    infer_intent(pack, llm)
    user = llm.calls[0].user
    assert "Changed files (2)" in user
    assert "a.py (+2/-1)" in user
    assert "z.py (+1/-1)" in user
    assert user.index("a.py") < user.index("z.py")  # deterministic ordering
