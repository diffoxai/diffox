"""The `Suggested fix:` block: one answer to "what should I do?", typeset as what it is.

MEASURED OVER THE 73 FINDINGS THIS REVIEWER PUBLISHED ON ITS OWN PULL REQUESTS. Every one
of them carried the block; 49 ALSO carried a clickable ```suggestion patch, and in 23 of
those 49 the block repeated the patch's own text. So the reader was answered twice, and
half the time with the same words — while the other 24, which had no button and for which
the block was the only remedy, got a single sentence of PROSE set in a code fence.

The rule this file holds is the one that came out of that: a SINGLE-LINE fix is prose
and is rendered as prose. A multi-line one keeps its fence — not because it is guessed
to be code, but because GFM drops leading whitespace outside a fence. Verified against
GitHub's own renderer: an indented `    return 1` came back as `return 1`, while the line
breaks themselves survived as `<br>`. So the fence is protecting INDENTATION, and only a
multi-line block has any.
"""
from diffox.comment import assemble
from diffox.comment.assemble import FIX_LABEL, fix_as_prose, message
from diffox.comment import inline
from diffox.comment.untrusted import md_block


def test_the_assembled_message_fences_at_every_length():
    """THE FENCE STAYS WHERE THE CONSUMER CANNOT ESCAPE. `rdjson` and `martian` hand this
    string to a renderer with nothing in between, and `_fenced_if_multiline` was removed
    from here once for exactly that. This test is the ratchet on the revert."""
    for fix in ("# rename the flag", "- drop it", "> see the RFC", "1. rename it",
                "| a | b |", "Update the docstring."):
        assert f"{FIX_LABEL}\n```\n{fix}\n```" in message(claim="c", fix=fix)


def test_a_one_line_fix_is_prose_ON_A_SURFACE_THAT_ESCAPES():
    blocks = fix_as_prose([f"{FIX_LABEL}\n```\nUpdate the docstring to name `markers`.\n```"])

    assert blocks == [FIX_LABEL, "Update the docstring to name `markers`."]


def test_a_multi_line_fix_keeps_its_fence_on_every_surface():
    """Its indentation is what the fence is for, and GFM drops leading whitespace."""
    block = f"{FIX_LABEL}\n```\ndef f():\n    return 1\n```"

    assert fix_as_prose([block]) == [block]
    assert "```\ndef f():\n    return 1\n```" in message(claim="c", fix="def f():\n    return 1")


def test_the_line_start_a_fence_used_to_cover_is_still_neutralised():
    """🔴 THE REASON `_fenced_if_multiline` WAS REVERTED, checked on the path that
    replaces it. Un-fencing is only safe because `md_block` routes prose to `md_text`,
    whose line-start guards put a zero-width space in front of `#`, `-`, `>` and `1.`.
    If that stops being true, this fires — and the answer is to stop un-fencing, not to
    weaken the assertion.
    """
    for fix in ("# rename the flag", "- drop the branch", "> see the RFC", "1. rename it"):
        rendered = "\n".join(md_block(b)
                             for b in fix_as_prose([f"{FIX_LABEL}\n```\n{fix}\n```"]))
        opener = fix.split()[0]
        assert not any(ln.startswith(opener) for ln in rendered.split("\n")), rendered


def test_the_label_and_the_field_keep_SEPARATE_budgets():
    """🔴 WHY `fix_as_prose` RETURNS TWO BLOCKS. `md_block` caps each part it renders, so
    an un-fenced label and field sharing one part means the label spends the field's
    budget — and a `fix` of exactly `MAX_FIX_CHARS` came back truncated."""
    from diffox.llm.schemas import MAX_FIX_CHARS

    fix = "x" * MAX_FIX_CHARS
    blocks = fix_as_prose([f"{FIX_LABEL}\n```\n{fix}\n```"])

    assert blocks == [FIX_LABEL, fix]
    assert "…" not in "".join(md_block(b, limit=MAX_FIX_CHARS) for b in blocks)


def test_every_spelling_of_the_label_is_matched():
    """A finding is rendered in the installation's language, so matching one spelling
    would drop the block in English and keep it in Turkish — the defect
    `_every_quote_label` was written for, one label over."""
    from diffox.comment.i18n import TABLES

    labels = assemble._every_fix_label()

    for table in TABLES.values():
        assert table["x.fix_label"] in labels
    assert FIX_LABEL in labels


# ── The inline surface, which is where the reader actually is ────────────────────
# A mutation that removed `fix_as_prose` from `inline.body` survived the whole suite
# until these two existed: every other assertion in this file reaches the function
# directly, and the summary surface had its own. The wiring is the thing that ships.


def _row(**kw):
    row = {"severity": "ERROR", "lens": "Logic", "claim": "c", "detail": [], "id": None}
    row.update(kw)
    return row


def test_the_INLINE_body_renders_a_one_line_fix_as_prose():
    body = inline.finding_comment(_row(detail=[f"{FIX_LABEL}\n```\nRead it with `in`, not `.get()`.\n```"]))

    # ABOVE THE PROMPT FOLD: the fold is a fence by construction and is the model's.
    human = body.split("<details>", 1)[0]
    assert "```" not in human
    assert "`in`" in human and "`.get()`" in human


def test_the_INLINE_body_keeps_a_multi_line_fix_fenced():
    fix = "def f():\n    return 1"
    body = inline.finding_comment(_row(detail=[f"{FIX_LABEL}\n```\n{fix}\n```"]))

    assert f"```\n{fix}\n```" in body


# ── The outer fence is the only one that belongs to us ───────────────────────────
# Found on the pull request that introduced `_fix_body`, by BOTH review tools
# independently, before it reached `main`. `_fenced` deliberately grows its fence to one
# backtick longer than the longest run inside the field, exactly so a fix MAY contain a
# fenced block of its own — and the first draft of `_fix_body` dropped every line that
# started with a fence rather than the pair it wrote.


def test_a_fence_INSIDE_the_fix_survives_the_unwrapping():
    fix = "```python\nresult = compute()\n```"
    block = message(claim="c", fix=fix).split("\n\n")[1]

    assert block == f"{FIX_LABEL}\n````\n{fix}\n````"
    # Multi-line, so it keeps its fence — the defect turned it into one line of prose.
    assert fix_as_prose([block]) == [block]
