"""The index table has a row for every finding the verdict counts, and every row names its file whole.

🔴 THE VERDICT COUNTED WHAT THE TABLE DID NOT SHOW. A published summary opened "1 blocking · 2 minor" over a
table of two rows: the third finding could not be placed on a line and lived only in the prose section under
it, whose link read "file" — in English, on a Turkish review. A reader comparing the count with the rows found one
missing (2026-10-08, the comment from scratch, K8). Every finding is a row now; the one no line could carry
links to its file in the Files tab, and keeps its prose below.

A FILE NAME IS NEVER CUT. `…e_live_snapshot_the_front_door_reads.py:108` was a link to something the reader
could not name, which `INDEX_WHERE`'s own note called the reason to widen it once already. GitHub scrolls a
table that outgrows the comment; it does not scroll a name that was cut.
"""
from __future__ import annotations

from diffox.comment import summary as comment_summary


def _diag(path, line, severity="INFO", fingerprint="9fbe35916507", claim="A claim"):
    location = {"path": path}
    if line:
        location["range"] = {"start": {"line": line}}
    return {"message": f"{claim}\n\nA scenario\n\n<!-- diffox:f={fingerprint} -->", "severity": severity,
            "code": {"value": "Logic & Correctness"}, "location": location}


REPORT = {"seconds": 30.0, "dollars": 0.2, "funnel": {"lenses_run": 14, "raw_candidates": 3, "after_corridor": 3,
                                                      "published": 2},
          "coverage": {"files_in_diff": 2, "files_with_context": 2, "files_without_context": []}}
SHA = "b00b87b80f9aa54200a13cfe8bbc5492922221d0"


def _render(diagnostics, placed):
    return comment_summary.render(REPORT, len(diagnostics), diagnostics=diagnostics, lang="tr", repo="o/r",
                                  pr=950, sha=SHA, inline_placed=placed)


def _rows(body):
    return [ln for ln in body.splitlines() if ln.startswith("| ") and not ln.startswith("| konum")]


def test_a_finding_no_line_could_carry_still_has_its_row():
    body = _render([_diag("src/diffox/comment/titles.py", 259, fingerprint="aaaaaaaaaaaa"),
                    _diag("src/diffox/service/handler.py", None, fingerprint="bbbbbbbbbbbb", claim="Unplaced")],
                   placed={0})
    rows = _rows(body)
    assert len(rows) == 2, rows
    unplaced = next(r for r in rows if "handler.py" in r)
    # ITS FILE AT THE REVIEWED COMMIT, as the plan's Task 4 says and the prose link below already does.
    assert f'href="https://github.com/o/r/blob/{SHA}/src/diffox/service/handler.py"' in unplaced, unplaced
    assert "Unplaced" in body.split(unplaced)[1], "its prose still follows the table"


def test_an_unplaced_row_links_to_its_line_in_the_file_and_a_placed_row_to_its_comment():
    """🔴 A LINE NO HUNK CARRIES HAS NO ANCHOR IN THE FILES TAB (the final review of this branch, 2026-10-08).
    A finding that could not be placed inline mostly sits outside every hunk, and its row linked to
    `files#diff-…R999` anyway — a line the Files tab does not draw. The file at the reviewed commit draws
    every line; a PLACED finding's row still lands on its own comment in the diff."""
    body = _render([_diag("src/diffox/comment/titles.py", 259, fingerprint="aaaaaaaaaaaa"),
                    _diag("src/diffox/comment/badges.py", 999, fingerprint="bbbbbbbbbbbb")], placed={0})
    rows = _rows(body)
    placed = next(r for r in rows if "titles.py" in r)
    unplaced = next(r for r in rows if "badges.py" in r)
    assert "/pull/950/files#diff-" in placed and "R259" in placed, "POSITIVE CONTROL: a placed row lands on its comment"
    assert f'href="https://github.com/o/r/blob/{SHA}/src/diffox/comment/badges.py#L999"' in unplaced, unplaced
    assert "files#diff-" not in unplaced, unplaced


def test_a_file_name_the_renderer_cannot_link_is_escaped_not_trusted():
    """🔴 THE LEAF IS THE REPOSITORY'S TEXT (the final review of this branch, 2026-10-08). A finding with no line
    is named by its file now, not by the word "file", so `_link`'s plain fallback — no repo or sha to build a
    permalink from — interpolated a name git allows to carry `<`. A name with no `/` reaches it whole."""
    hostile = "<img src=x onerror=1>.py"
    assert comment_summary._link({"path": hostile, "line": None}, None, None) == \
        "<code>&lt;img src=x onerror=1&gt;.py</code>"
    body = comment_summary.render(REPORT, 1, diagnostics=[_diag(hostile, None)], lang="tr")
    assert "<code>&lt;img src=x onerror=1&gt;.py</code>" in body, "POSITIVE CONTROL: the name is printed, escaped"
    assert "<code><img" not in body, body


def test_the_prose_link_of_a_finding_without_a_line_is_its_file_name():
    body = _render([_diag("src/diffox/comment/titles.py", 259, fingerprint="aaaaaaaaaaaa"),
                    _diag("src/diffox/service/handler.py", None, fingerprint="bbbbbbbbbbbb", claim="Unplaced")],
                   placed={0})
    assert ">handler.py</a> — " in body, body
    assert ">file</a>" not in body, body


def test_a_long_file_name_is_shown_whole():
    leaf = "test_the_live_snapshot_the_front_door_reads.py"
    body = _render([_diag(f"tests/service/{leaf}", 108)], placed={0})
    assert f"<code>{leaf}:108</code>" in body, body
    assert "…e_live" not in body, body


def test_a_cli_render_with_nothing_placed_keeps_its_prose_and_draws_no_table():
    body = comment_summary.render(REPORT, 1, diagnostics=[_diag("app/pay.py", 42)], lang="tr")
    assert not _rows(body), body
    assert "A claim" in body, body
