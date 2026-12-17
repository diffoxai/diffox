"""The look and the repository's own rules (`look.pipeline.rules_sections`, `system_for`, `SYSTEM_WITH_RULES`): a review that
carries the rules file or a `REVIEW.md` sends them to the model that writes the comments, with the measured prompt; a review
that carries neither sends what it sent before, byte for byte. No network, no model."""
from __future__ import annotations

import dataclasses
import hashlib
import re

import pytest

from diffox.look import pipeline as look
from tests.look.review_fixtures import Looker, _config, _input, pr_on_a_head

#: The prompt every measured rules look was sent: the `system_sha256` all 166 arm-c reviews of the 2026-12-05
#: process-rule runs recorded. The prompt before the process-rule sentences, `c42a5d8d…`, is every arm-b review of those
#: runs and of the 2026-11-07 rules runs.
MEASURED_RULES_SYSTEM_SHA = "fa47a948b8f0b8aa4bf0539479e4c131cb5e5e0193e39053a51eb73c89f40fe5"
FILES = "\n\n## Every file this pull request changes ("
#: A rules file holding a code block, so the section's fence has to be longer than the file's own.
RULES = "# Rules\n\n## 1. Statements end with a semicolon\n\n```js\nconst a = 1;\n```\n"
REVIEW = "Skip generated files under gen/.\nTreat a missing tenant check as high.\n"
LEADS = "- [lead] one"


def _plain():
    return _input({"src/a.ts": ["const a = 1"]})


@pytest.fixture
def head_pr(tmp_path):
    """`pr_on_a_head`'s repository and input: a head that adds `src/a.py`, with a caller the change did not touch."""
    return pr_on_a_head(tmp_path)


def test_the_rules_prompt_is_the_measured_one_byte_for_byte():
    assert hashlib.sha256(look.SYSTEM_WITH_RULES.encode()).hexdigest() == MEASURED_RULES_SYSTEM_SHA
    assert look.SYSTEM_WITH_RULES != look.SYSTEM, "control: the two prompts are two"


def test_the_rules_prompt_is_the_live_one_and_the_two_passages_and_nothing_else():
    """DERIVED, so nothing but the two passages can differ: undo them and the live prompt comes back whole."""
    assert look.SYSTEM.count(look._ITEM3_END) == 1 and look.SYSTEM.count(look._REPORT_LIVE) == 1, "both anchors, once"
    assert look.SYSTEM_WITH_RULES.count(look._RULES_ITEM) == 1
    assert look.SYSTEM_WITH_RULES.count(look._REPORT_WITH_RULES) == 1
    undone = look.SYSTEM_WITH_RULES.replace(look._RULES_ITEM, "", 1).replace(look._REPORT_WITH_RULES, look._REPORT_LIVE, 1)
    assert undone == look.SYSTEM


def test_a_review_without_rules_gets_the_live_look_byte_for_byte():
    """No rules file and no `REVIEW.md` — and text that is only whitespace counts as none: `SYSTEM` itself and a task text
    with no rules section, the same text the plain input gets."""
    plain = _plain()
    blank = dataclasses.replace(plain, agents_md=" \n\t\n", agents_md_source="CLAUDE.md", review_md="\n")
    for ri in (plain, blank):
        assert look.system_for(ri) is look.SYSTEM
        assert look.rules_sections(ri) == []
        assert look.task_text(ri, LEADS) == look.task_text(plain, LEADS)
    assert "## The repository's" not in look.task_text(plain, LEADS)
    ruled = dataclasses.replace(plain, agents_md=RULES, agents_md_source="CLAUDE.md")
    assert look.task_text(ruled, LEADS) != look.task_text(plain, LEADS), "control: rules do change the text"


def test_the_rules_file_sits_where_it_was_measured_whole_and_fenced_past_its_own_code_block():
    """Between the commit subjects and the file list, under the name of the file that held it, in a fence one backtick
    longer than the file's own ``` block — the construction every measured rules look was sent."""
    plain = _plain()
    ruled = dataclasses.replace(plain, agents_md=RULES, agents_md_source="CLAUDE.md")
    section = "## The repository's own rules (CLAUDE.md at the base branch)\n````markdown\n" + RULES.strip() + "\n````"
    assert look.task_text(ruled, LEADS) == look.task_text(plain, LEADS).replace(FILES, "\n\n" + section + FILES, 1)
    assert look.system_for(ruled) is look.SYSTEM_WITH_RULES


def test_a_rules_file_past_the_cap_is_cut_at_it_and_the_heading_says_so():
    plain = _plain()
    long = dataclasses.replace(plain, agents_md="x" * (look.RULES_CHARS + 7), agents_md_source="CLAUDE.md")
    [section] = look.rules_sections(long)
    assert section.splitlines()[0] == (f"## The repository's own rules (CLAUDE.md at the base branch, first "
                                       f"{look.RULES_CHARS} characters)")
    assert max(len(run) for run in re.findall("x+", section)) == look.RULES_CHARS
    whole = dataclasses.replace(plain, agents_md="x" * look.RULES_CHARS, agents_md_source="CLAUDE.md")
    assert "first" not in look.rules_sections(whole)[0].splitlines()[0], "control: a file at the cap is whole"


def test_review_md_gets_its_own_section_after_the_rules_file_and_brings_the_rules_prompt_alone():
    plain = _plain()
    both = dataclasses.replace(plain, agents_md=RULES, agents_md_source="CLAUDE.md", review_md=REVIEW,
                               review_md_source="REVIEW.md")
    text = look.task_text(both, LEADS)
    rules_at = text.index("## The repository's own rules (CLAUDE.md at the base branch)")
    review_at = text.index("## The repository's review instructions (REVIEW.md at the base branch)\n```markdown\n"
                           + REVIEW.strip() + "\n```")
    assert text.index("## Commit messages") < rules_at < review_at < text.index(FILES)
    only = dataclasses.replace(plain, review_md=REVIEW, review_md_source="REVIEW.md")
    assert look.system_for(only) is look.SYSTEM_WITH_RULES
    assert [s.splitlines()[0] for s in look.rules_sections(only)] == [
        "## The repository's review instructions (REVIEW.md at the base branch)"]


def test_the_heading_says_the_head_only_when_the_rules_were_read_there():
    plain = _plain()
    at_head = dataclasses.replace(plain, agents_md=RULES, agents_md_source="CLAUDE.md", head_sha="a" * 40,
                                  agents_md_commit="a" * 40)
    at_base = dataclasses.replace(at_head, agents_md_commit="b" * 40)
    assert look.rules_sections(at_head)[0].startswith("## The repository's own rules (CLAUDE.md at the pull request's head)")
    assert look.rules_sections(at_base)[0].startswith("## The repository's own rules (CLAUDE.md at the base branch)")


def test_a_look_on_a_repository_with_rules_sends_them_and_one_without_sends_the_live_look(head_pr, monkeypatch):
    """`run_look` end to end on a real exported head: the prompt and the task text the model is asked with."""
    monkeypatch.setattr(look, "render_leads", lambda items: "- known lead")
    ruled = dataclasses.replace(head_pr, agents_md=RULES, agents_md_source="CLAUDE.md")
    llm = Looker({"comments": []})
    look.run_look(ruled, llm, _config(), None)
    assert llm.asked["system"] is look.SYSTEM_WITH_RULES
    assert llm.asked["user"] == look.task_text(ruled, "- known lead")
    assert "## The repository's own rules (CLAUDE.md at the base branch)" in llm.asked["user"]

    plain = Looker({"comments": []})
    look.run_look(head_pr, plain, _config(), None)
    assert plain.asked["system"] is look.SYSTEM and "## The repository's" not in plain.asked["user"]
