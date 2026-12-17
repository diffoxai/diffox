"""The summary lists what the review found, not just how many.

Measured on this repository's own reviews on 2026-09-03: of 131 published findings, 116
were placed inline — so the one surface a reader opens first said nothing about 89% of
what the review found. It said "6 findings are on their own lines in the diff below",
which is true and useless: learning what was found meant scrolling a diff and opening six
boxes.
"""
from __future__ import annotations

from diffox.comment import summary


def _diag(fid, path, line, severity, message):
    # The marker `harness/report._message` appends: twelve hex characters, and the first
    # six are the short id every reader joins on.
    return {"message": f"{message}\n\nthe scenario\n\n<!-- diffox:f={fid}ffffff -->",
            "severity": severity, "code": {"value": "Logic & Correctness"},
            "location": {"path": path, "range": {"start": {"line": line}}}}


def _render(diagnostics, placed):
    """`placed` NAMES POSITIONS in `diagnostics`, not short ids — see
    `test_TWO_FINDINGS_SHARING_ONE_ID_are_told_apart_by_position` for what the id could
    not carry."""
    return summary.render({"funnel": {"lenses_run": 14, "raw_candidates": 25,
                                      "after_corridor": 17, "published": len(diagnostics)},
                           "coverage": {"files_in_diff": 3, "files_with_context": 3}},
                          n_comments=len(diagnostics), diagnostics=diagnostics,
                          repo="acme/api", sha="abc123", inline_placed=placed,
                          lang="en")


def test_every_finding_that_went_inline_is_named_in_one_scannable_table():
    diags = [_diag("aaa111", "src/api/handlers.py", 114, "ERROR", "the count includes attempts"),
             _diag("bbb222", "src/api/util.py", 8, "WARNING", "the default hides a rename"),
             _diag("ccc333", "tests/test_api.py", 40, "INFO", "the test asserts nothing")]
    body = _render(diags, {0, 1, 2})
    # THE SENTENCE IS GONE (2026-09-05); the table is the note, and its rows are links.
    assert "on their own lines" not in body
    assert "| where | what |" in body, "named headers"
    index = body.split("| where | what |", 1)[1]
    assert "| | |" not in index, "no empty strip"
    # PLAIN CELLS: this fixture renders with no pull request number, which is the CLI's
    # shape, so no Files-tab link is invented. The linked form, with a number, is pinned
    # by the summary renderer's own tests.
    assert "| 🔴&nbsp;`handlers.py:114` | the count includes attempts |" in index
    assert "| 🟠&nbsp;`util.py:8` | the default hides a rename |" in index
    assert "| 🔵&nbsp;`test_api.py:40` | the test asserts nothing |" in index
    assert index.index("handlers.py") < index.index("util.py") < index.index("test_api.py"), \
        "worst first; and, this input being already sorted, the engine's order"


def test_the_index_puts_the_worst_first_whatever_order_the_engine_ranked():
    diags = [_diag("aaa111", "minor.py", 1, "INFO", "a nit"),
             _diag("bbb222", "warn.py", 2, "WARNING", "a caution"),
             _diag("ccc333", "block.py", 3, "ERROR", "a blocker"),
             _diag("ddd444", "block2.py", 4, "ERROR", "another blocker")]
    body = _render(diags, {0, 1, 2, 3})
    index = body.split("| where | what |", 1)[1].split("</details>", 1)[0]
    assert index.index("block.py") < index.index("block2.py") < index.index("warn.py") < index.index("minor.py"), \
        "🔴 before 🟠 before 🔵, and the ranker's order kept between the two blockers"


def test_a_finding_that_stayed_in_the_summary_has_ONE_row_and_keeps_its_prose():
    """K8 (2026-10-08, the comment from scratch): the index lists EVERY finding, so a finding that stayed in the
    summary is in the table AND rendered in full below it.

    🔴 THE OLD CLAIM HERE WAS "NOT INDEXED, RENDERED IN FULL BELOW" — the rule that put "1 blocking · 2 minor" over
    two rows on one pull request — AND IT HAD STOPPED MEANING ANYTHING BEFORE IT WAS REVERSED. It looked for the cell as
    `<code>b.py:2</code>`, which only the LINKED form carries, and this fixture renders with no pull request
    number, so the cell was plain backticks and the assertion held whether or not the finding was indexed. It
    went red the day the unplaced row learned to link to its blob (the final review of this branch), which is the
    day it was read. What must still never happen is one finding as two rows, and that is asserted by COUNTING
    the rows, not by searching for a form of one of them.
    """
    diags = [_diag("aaa111", "a.py", 1, "ERROR", "the moved one"),
             _diag("bbb222", "b.py", 2, "ERROR", "the one that stayed")]
    body = _render(diags, {0})
    index = body.split("| where | what |", 1)[1].split("### ", 1)[0]
    rows = [ln for ln in index.splitlines() if ln.startswith("| ")]
    assert len(rows) == 2, rows
    assert sum("a.py:1" in r and "the moved one" in r for r in rows) == 1, rows
    stayed = [r for r in rows if "b.py:2" in r]
    assert len(stayed) == 1 and "the one that stayed" in stayed[0], rows
    # ITS ROW LINKS TO ITS FILE AT THE REVIEWED COMMIT: no hunk carries the line, so the Files tab has no anchor.
    assert 'href="https://github.com/acme/api/blob/abc123/b.py#L2"' in stayed[0], stayed[0]
    # AND ITS PROSE IS STILL BELOW, while the placed finding's is not (it lives on its own line in the diff).
    section = body.split("### 🔎 Findings", 1)[1].split("<details", 1)[0]
    assert "the one that stayed" in section and "the moved one" not in section, section


def test_TWO_FINDINGS_SHARING_ONE_ID_are_told_apart_by_position():
    """🔴 THE SET SUBTRACTS BY IDENTITY AND THE IDENTITY IS NOT UNIQUE.

    `learn/outcome.finding_fingerprint` hashes file + the FIRST content line of the anchor
    + category, so two findings on two `@Test` methods in one file share twelve hex
    characters — 89 of 2200 stored reviews, 4.05%. When only one of them got an inline
    comment, `r.get("id") not in inline_placed` dropped BOTH from the findings section:
    the twin left the diff, left the list, and stayed in the verdict count.

    So what went inline is named by POSITION in `diagnostics`. `_finding_rows` emits one
    row per diagnostic, in order, and skips none — the index IS the row, and two rows can
    never share one.
    """
    diags = [_diag("dddd11", "a.py", 1, "ERROR", "the one that got a comment"),
             _diag("dddd11", "a.py", 9, "ERROR", "the twin nobody could see")]
    body = _render(diags, {0})
    # THE FINDINGS SECTION, not the whole comment: the index table above it and the AI
    # prompt fold below it both legitimately name every finding, so a bare `in body`
    # would pass on a section that is empty.
    section = body.split("### 🔎 Findings", 1)[1].split("<details", 1)[0]
    assert "the twin nobody could see" in section, (
        "the un-placed twin vanished from the summary as well as from the diff")
    # AND THE ONE THAT DID GO INLINE IS STILL SUBTRACTED, or the fix trades one duplicate
    # for another: it is named in the index table above and not rendered in full below.
    assert "the one that got a comment" not in section, section


def test_nothing_moved_means_no_table_at_all():
    diags = [_diag("aaa111", "a.py", 1, "ERROR", "stayed here")]
    body = _render(diags, set())
    assert "| where | what |" not in body and "|:--|:--|" not in body


def test_a_hostile_claim_cannot_break_the_table_or_the_page():
    evil = "pipe | here `and a fence` ```\n| --- |\n<img src=x>"
    body = _render([_diag("aaa111", "we|ird/pa|th.py", 3, "ERROR", evil)], {0})
    # `&nbsp;` and not a space: the index joins the mark to the path so the cell cannot
    # break between them (`summary._inline_index`). Matching on the plain space here
    # found nothing and the length assertion below then read `0 == 1`.
    row = [ln for ln in body.splitlines() if ln.startswith("| 🔴&nbsp;")]
    assert len(row) == 1, row
    assert row[0].count("|") == 3, f"two cells and nothing else: {row[0]}"
    assert "<img" not in row[0] and "```" not in row[0]


def test_the_index_trims_at_a_WORD_and_never_inside_a_code_span():
    """Reported from a rendered comment: rows ended `not that fail…`, `only check…`, and
    once `read from \\`$…` — an orphan backtick, which GitHub renders as a literal one.

    `md_text` cuts at exactly its limit because its contract is about how much untrusted
    text can reach the page; that is the wrong rule for a table cell, so `_cell` trims.
    """
    from diffox.comment.summary import INDEX_CLAIM, _cell

    claim = ("Two halves of one operation must be derived from one resolved value — "
             "provenance is read from `$GITHUB_REF` while the diff comes from the merge "
             "base, and the two disagree on a force-push.")
    cell = _cell(claim, INDEX_CLAIM)
    assert cell.endswith("…") and cell.count("…") == 1, cell
    # A CUT INSIDE A CODE SPAN, which is the shape that shipped `read from ˋ$GITHUB…` to a
    # rendered comment. The half-quoted token goes because the WORD TRIM drops it; the
    # backtick itself was never the danger — `md_text` turns an unclosed one into U+02CB
    # before this function sees it, which is why a guard for it here was dead code.
    straddling = ("The provenance check reads the branch name from the event payload and "
                  "the diff from the merge base, so a force-push makes them disagree "
                  "about `$GITHUB_REF_NAME` and nothing compares the two before filing.")
    assert straddling.index("`") < INDEX_CLAIM < straddling.index("`", straddling.index("`") + 1), \
        "the fixture must straddle the limit, or it tests nothing"
    span_cell = _cell(straddling, INDEX_CLAIM)
    assert "$GITHUB" not in span_cell, ("half a quoted token reached the row", span_cell)
    assert span_cell.rstrip("…").endswith("about"), span_cell
    assert "`" not in span_cell and "\u02cb" not in span_cell, span_cell
    assert not cell.rstrip("…").endswith(" "), cell
    # THE LAST WORD IS WHOLE: the character before the ellipsis is the end of a word the
    # model wrote, and the word after the cut is absent rather than halved.
    kept = cell.rstrip("…").rstrip()
    assert claim.startswith(kept.replace("/", "|")) or kept in claim, cell
    assert kept.split()[-1] in claim.split(), ("a word was cut in half", kept.split()[-1])


def test_a_claim_that_FITS_carries_no_ellipsis_at_all():
    from diffox.comment.summary import INDEX_CLAIM, _cell

    short = "The retry counter is never reset after a 403."
    assert _cell(short, INDEX_CLAIM) == short


def test_the_limit_leaves_a_two_line_row_and_is_not_silently_lowered():
    """150 is a judgement about ROW HEIGHT — two lines at the width this column gets — and
    the measurement behind it is that the median published claim is 193 characters, so no
    affordable cap makes most claims fit whole. A test cannot check a row's height; what
    it can refuse is a value that quietly goes back to cutting every claim mid-sentence.
    """
    from diffox.comment.summary import INDEX_CLAIM

    assert 120 <= INDEX_CLAIM <= 160, INDEX_CLAIM


def test_a_claim_with_NO_SPACE_to_trim_to_still_says_something():
    """Trimming to the last space would lose the whole cell for a single long token."""
    from diffox.comment.summary import INDEX_CLAIM, _cell

    cell = _cell("A" * 400, INDEX_CLAIM)
    assert cell.count("…") == 1 and len(cell.rstrip("…")) > INDEX_CLAIM // 2, cell
