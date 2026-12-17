# tests/comment/test_inline.py
"""One finding, as the comment GitHub puts under its own diff hunk.

WHY THIS IS NOT `summary._finding_rows`' RENDERING. On the summary the finding has to
say WHERE it is — a reader met it in a list and needs a way back to the code. Inline it
is already there: GitHub draws the hunk above the comment. Repeating the path and line
would be the same fact twice, on a surface whose measured problem is that 64% of the body
was not a finding.

THE MARKER GOES LAST, and it is what makes the whole thing joinable: the dedupe on a
re-review reads it, the handler resolves a typed verdict through it, and the
per-finding reaction is counted against the comment it identifies.
"""
from __future__ import annotations

import re

from diffox.comment import i18n, inline
from diffox.comment.badges import badges


def _human(body: str) -> str:
    """What a reader meets: everything above the closed prompt fold. The fold below it is
    addressed to a model and carries, by design, the path and the quote — and NOT the
    verdict grammar, which left the product on 2026-09-05; the fold test below asserts
    that. A body whose finding carries a button has no fold at all, and then this returns
    the whole body, which is the right answer for the same reason."""
    head, _, rest = body.partition("<details>")
    tail = rest.split("</details>", 1)[1] if "</details>" in rest else ""
    return head + tail


def _row(**kw):
    row = {"path": "app/pay.py", "line": 42, "severity": "ERROR",
           "lens": "Logic & Correctness", "claim": "Negative amount is clamped to 0",
           "detail": ["charge(-5) writes 0"], "id": "9fbe35", "top": False}
    row.update(kw)
    return row


def test_it_carries_the_badges_the_summary_carries():
    """One renderer for the two surfaces. Two would drift, and the drift would be a
    reader seeing a finding described two ways in one pull request."""
    row = _row()
    body = inline.finding_comment(row)

    # THE SAME LINE, BYTE FOR BYTE — stronger than "a badge is present", which a second
    # renderer drawing its own badge would also have satisfied.
    assert body.splitlines()[0] == badges(row), body
    assert i18n.t("x.sev_blocking") in body


def test_it_says_the_claim_and_the_detail():
    body = inline.finding_comment(_row())

    assert "Negative amount is clamped to 0" in body
    assert "charge(-5) writes 0" in body


def test_it_asks_for_a_REACTION_AND_NOTHING_TYPED():
    """🔴 THIS TEST IS THE INVERSE OF THE ONE IT REPLACES, AND SO IS ITS EVIDENCE.

    It used to assert all three typed verdicts were printed, on the strength of "eight
    `/fixed`, two `/fp` measured on this project's own pull request in one day". That
    population is the one `CLAUDE.md` refuses to score on — the agent that wrote the code
    also wrote the finding and typed the verdict — so the number never supported the
    design it was quoted for. The body now asks for the reaction only.

    The removal is of an ASK, not of a channel: the marker a reaction joins on never left.
    """
    body = inline.finding_comment(_row())

    human = _human(body)
    assert "/fp" not in human and "/fixed" not in human and "/wontfix" not in human
    assert "👍" in human


def test_the_marker_is_LAST_and_carries_the_full_fingerprint():
    """Last so no fence can swallow it, and full so a dedupe on re-review is exact: six
    characters are what a reader types, twelve are what a machine joins on."""
    body = inline.finding_comment(_row(), marker="9fbe35916507")

    assert body.rstrip().endswith("<!-- diffox:f=9fbe35916507 -->")


def test_it_does_NOT_repeat_where_the_finding_is():
    """GitHub draws the hunk above this comment. A path and a line printed again are the
    same fact twice, and the reason the summary prints them does not exist here."""
    body = inline.finding_comment(_row())

    # ABOVE THE PROMPT FOLD, which is the model's and needs the path to find the text.
    human = _human(body)
    assert "app/pay.py" not in human
    assert "L42" not in human


def test_the_detail_is_PROSE_under_the_claim_and_not_a_fold():
    """It shipped as `<details open>` titled "why, and the fix" — and an open fold hides
    nothing, so the reader paid a title line and a triangle for a control whose only
    action is to close the explanation. The detail follows the claim as prose now, the
    same shape the summary's findings section took the same day."""
    body = inline.finding_comment(_row())

    assert "<details open>" not in body, body
    assert body.index("Negative amount is clamped to 0") < body.index("charge(-5) writes 0")
    # THE ONLY FOLD IS THE PROMPT'S, and it comes after the detail — the detail is prose.
    assert body.count("<details") == 1 and body.index("charge(-5) writes 0") < body.index("<details>")


# --- the suggestion block ---------------------------------------------------------
#
# GitHub draws the "Commit suggestion" button itself when a fenced block's info string is
# `suggestion`, and the COMMIT IS THE READER'S. So everything these tests defend is about
# what ends up in that fence: the reader clicks a button whose contents they read.

def test_a_suggestion_renders_a_fence_github_will_draw_a_button_for():
    body = inline.finding_comment(_row(), suggestion="    retry(call)")
    assert "```suggestion\n    retry(call)\n```" in body


def test_the_replacement_is_not_rewritten_on_its_way_into_the_fence():
    # `md_text` rewrites every backtick into `ˋ` to stop markdown injection. Run over a
    # PATCH that would put the wrong character into somebody's source file — and inside a
    # fence there is nothing to inject into.
    body = inline.finding_comment(_row(), suggestion="x = f'`{a}`'")
    assert "x = f'`{a}`'" in body


def test_without_a_suggestion_there_is_no_fence():
    # Positive control: without this the two above pass on a function that always emits.
    assert "suggestion" not in inline.finding_comment(_row())


def test_the_marker_still_comes_last_after_a_suggestion():
    body = inline.finding_comment(_row(), marker="abc123def456", suggestion="    pass")
    assert body.rstrip().endswith("<!-- diffox:f=abc123def456 -->")


def test_the_button_comes_AFTER_the_evidence_and_IS_the_fix():
    """The button used to lead, "above the fold" — from when the detail was a fold. It has
    been prose since 2026-09-05, and what the order serves now is the judgement in front of
    the button: whether the claim holds, which is what the failure scenario shows. So the
    scenario comes first, then the patch.

    AND NOTHING AFTER IT BUT THE ASK (2026-10-08, the comment from scratch, K11). The fix
    prose used to follow the patch "to explain what it cannot show", and once it argued
    with it instead — the button changed code, the prose said no change was needed. With a
    button the prose is not printed; the summary's prompt fold still carries it."""
    from diffox.comment.assemble import FIX_LABEL  # noqa: PLC0415

    explains = "Also compare the row count with the ledger tally."
    row = _row(detail=["charge(-5) writes 0", f"{FIX_LABEL}\n```\n{explains}\n```"])
    body = inline.finding_comment(row, suggestion="    p()")
    assert body.index("charge(-5) writes 0") < body.index("```suggestion") < body.index("<sub>"), body
    assert explains not in body, body
    # POSITIVE CONTROL: without a button the scenario and the fix prose keep their own order.
    plain = inline.finding_comment(row)
    assert plain.index("charge(-5) writes 0") < plain.index(explains)


# --- the settings link --------------------------------------------------------------


def test_the_ask_line_links_to_THIS_installations_settings():
    """Every competitor's inline comment links to its own dashboard; ours told a reader
    nothing about where the agent behind a finding is switched off. Same line as the
    ask, so the smallest text on the comment carries both."""
    body = inline.finding_comment(_row(), settings_url="https://diffox.ai/console/i/42")
    subs = re.findall(r"<sub>(.*?)</sub>", body, flags=re.S)
    assert len(subs) == 1, subs
    assert 'href="https://diffox.ai/console/i/42"' in subs[0] and "👍" in subs[0]


def test_no_console_means_no_link_rather_than_an_invented_one():
    body = inline.finding_comment(_row())
    assert "href=" not in body
    assert "<sub>" in body and "👍" in body


# --- the prompt fold ------------------------------------------------------------------


def test_the_finding_carries_ITS_OWN_prompt_fold_closed_and_singular():
    """The summary's block, for this one finding: a reader fixing one item from the Files
    tab should not have to go to the Conversation tab and pick it out of six. Closed, so
    it costs a line; singular, because it names one thing."""
    body = inline.finding_comment(_row(), marker="9fbe35916507")
    opener = f"<summary>{i18n.t('x.prompt_open_one')}</summary>"
    assert f"<details>\n{opener}" in body, body
    assert i18n.t("x.prompt_open") not in body, "the plural title is the summary's"
    inside = body.split(opener, 1)[1].split("</details>", 1)[0]
    assert "app/pay.py:42 [9fbe35]" in inside and "Negative amount is clamped to 0" in inside
    # THE WAY OUT RIDES INSIDE THE FENCE, AS A SENTENCE. It was `/fp <id>` until the
    # verdict grammar left the product on 2026-09-05; what has to survive is that an agent
    # told to fix a claim is also told what to do when the claim does not hold, because a
    # block that paves the shortcut INTO the code without paving the way back out makes
    # one finding in ten worse (10.2%, Wilson 95% CI [6.2%, 16.4%]).
    assert "/fp" not in inside, "the verdict grammar came back into the copied text"
    assert any(w in inside.lower() for w in ("do not change", "değiştirme", "ändere den code nicht",
                                             "ne modifiez pas", "no cambies")), inside
    # ORDER: detail, then the fold, then the ask, then the marker.
    assert (body.index("charge(-5) writes 0") < body.index("<details>")
            < body.index("<sub>") < body.index("<!-- diffox:f="))


def test_a_finding_THAT_CARRIES_A_BUTTON_gets_no_prompt_fold():
    """One fix, three copies: the ```suggestion``` fence, this fold, and the summary's
    own block. The fold tells a model how to make a change the reader can commit in one
    click — and the remedy prose already stays out of the comment when a button is
    offered (K11) for exactly that reason, further up the function that assembles the fold.

    BOTH BODIES ARE BUILT HERE, because "no fold" alone passes on a renderer that stopped
    emitting one at all — the test above is the control for the control.
    """
    row = _row()
    with_button = inline.finding_comment(row, marker="9fbe35916507",
                                         suggestion="    retry(call)")
    without = inline.finding_comment(row, marker="9fbe35916507")

    assert "<details>" not in with_button, with_button
    assert i18n.t("x.prompt_open_one") not in with_button
    assert "<details>" in without, "the positive control lost its own fold"
    # AND NOTHING ELSE LEFT WITH IT. A branch that returned early here would take the
    # button, the claim, the ask and the marker too, and pass the three lines above.
    assert "```suggestion\n    retry(call)\n```" in with_button
    assert "charge(-5) writes 0" in with_button
    assert "<sub>" in with_button and "👍" in with_button
    assert with_button.rstrip().endswith("<!-- diffox:f=9fbe35916507 -->")


# --- the title --------------------------------------------------------------------------


def test_a_title_is_bold_above_the_claim_and_below_the_badges():
    """What the eye lands on in the Files tab. Every competitor opens a finding with one;
    ours opened with two shields and a sentence."""
    body = inline.finding_comment(_row(title="Negative amounts become zero"))
    lines = body.splitlines()
    assert lines[1] == "**Negative amounts become zero**", lines[:3]
    assert lines[0] == badges(_row()) and lines[2] == "Negative amount is clamped to 0"


def test_no_title_means_the_claim_is_still_the_line_below_the_badges():
    """Absent is not invented: a review whose titler was off or refused reads as before."""
    body = inline.finding_comment(_row())
    assert body.splitlines()[1] == "Negative amount is clamped to 0"
    assert "**" not in body.split("\n", 3)[1]


def test_a_title_is_a_models_words_and_is_escaped_like_one():
    body = inline.finding_comment(_row(title="# not a heading <b>x</b>"))
    assert "\n# not" not in body and "<b>" not in body
