"""Who reaches the changed files from outside the pull request, drawn beside the change line.

The picture is the old `_touch_section`, which had no producer from September until `diffox touch` (2026-10-12)
and printed a `###` heading of its own, a sentence when it found nothing and one when the index was cut. What
changed is its RULES: no heading, nothing at all when there is nothing to draw or the index was cut, and a count
for the boxes the producer left out (`more`). It is ALWAYS OPEN and always named by its bold line: beside the change
line under the verdict on a clean first review, and right after the findings on every other review, in front of the
closed fold that keeps the line alone. It used to share that fold with the line, under a title naming both, and a
reader once did not find it there.

Every test names a POSITION and asserts it on exact lines, with a control beside it that proves the thing it
looks for is there when it should be.
"""
from __future__ import annotations

import pytest

from diffox.comment import i18n
from diffox.comment import summary as comment_summary
from tests.comment.test_the_footer_is_the_particulars import _render, _report
from tests.comment.test_the_summary_says_what_the_change_is import _CHANGE, _LINE

#: The picture's bold title and the line's fold title, in Turkish, the language these tests speak — and the two fold
#: titles the picture stood under until 2026-10-14, looked for only to be found absent.
_TITLE = "**Neye dokunuyor**"
_FOLD_LINE = "<summary>Ne değişiyor</summary>"
_FOLD_BOTH = "<summary>Ne değişiyor, neye dokunuyor</summary>"
_FOLD_TOUCH = "<summary>Neye dokunuyor</summary>"
_PROMPT = "<summary>Bunları bir yapay zekâ asistanıyla düzelt</summary>"

#: One changed file, reached by a call and by an import. The producer's own shape, `diffox.context.touch.edges`:
#: `more` and `truncated` ride beside `changed` and `callers`.
_TOUCH = {"changed": ["src/pay.py"],
          "callers": {"src/pay.py": [
              {"file": "api/charge.py", "line": 7, "symbol": "charge", "kind": "call"},
              {"file": "jobs/nightly.py", "line": 3, "symbol": "charge", "kind": "import"}]},
          "more": 0, "truncated": False}

#: The block those two hits draw, line for line: a rectangle for the changed file, rounded boxes for its callers, a
#: solid arrow for the call and a dashed one for the import no direct call was found for.
_BLOCK = ["```mermaid", "flowchart LR",
          '  n0["src<br/>pay.py"]:::changed',
          '  n1("api<br/>charge.py")',
          '  n2("jobs<br/>nightly.py")',
          '  n1 -->|"charge"| n0',
          '  n2 -.->|"charge"| n0',
          "  classDef changed stroke:#3a6b8b,stroke-width:2px",
          "```"]
_REACHES = ("Bu PR'ın değiştirdiği 1 dosyayı PR dışındaki 2 dosya kullanıyor (2 yerde). "
            "Oklar kullanan dosyadan kullanılana gidiyor; üzerlerindeki adlar kullanılan fonksiyonlar.")
_DASHED = "Kesikli ok: dosya içe aktarılıyor ama doğrudan çağrısı bulunamadı (2 okun 1 tanesi)."


def _clean(touch=None, **kw):
    return _render(_report(), n=0, diagnostics=[], touch=touch, **kw)


def _with_finding(touch=None, **kw):
    return _render(_report(), touch=touch, **kw)


def _headings(body):
    return [ln for ln in body.splitlines() if ln.startswith("#")]


def test_a_clean_review_draws_the_picture_open_right_after_the_line_under_a_bold_title():
    body = _clean(_TOUCH, change=_CHANGE)
    lines = body.splitlines()

    at = lines.index(_LINE)
    assert lines[at + 1:at + 4] == ["", _TITLE, ""], "the line, then the bold title, each in its own paragraph"
    assert lines[at + 4:at + 4 + len(_BLOCK)] == _BLOCK, "then the whole block, once"
    after = at + 4 + len(_BLOCK)
    assert lines[after:after + 4] == ["", _REACHES, "", _DASHED], "then what it counts, then the dashed note"
    assert body.count("```mermaid") == 1
    assert "<details>" not in body.split("<sub>")[0], "open: a clean review has nothing else to read"
    assert next(i for i, ln in enumerate(lines) if ln.startswith("### ")) < at, "under the verdict"


def test_a_clean_review_with_the_picture_alone_still_names_it():
    body = _clean(_TOUCH)
    lines = body.splitlines()

    assert lines.count(_TITLE) == 1
    title = lines.index(_TITLE)
    assert lines[title + 1:title + 2 + len(_BLOCK)] == [""] + _BLOCK
    assert "<details>" not in body.split("<sub>")[0]
    assert "şöyle anlatıyor" not in body, "the control: no line was handed in, none is drawn"


def test_a_review_with_findings_draws_the_picture_open_after_them_and_folds_the_line_alone():
    """The picture under the findings, open, and the line in the fold behind it."""
    body = _with_finding(_TOUCH, change=_CHANGE)
    lines = body.splitlines()

    title = lines.index(_TITLE)
    assert lines.count(_TITLE) == 1
    assert lines[title:title + 2 + len(_BLOCK)] == [_TITLE, ""] + _BLOCK, "the bold title, then the whole block"
    after = title + 2 + len(_BLOCK)
    assert lines[after:after + 10] == ["", _REACHES, "", _DASHED, "",
                                       "<details>", _FOLD_LINE, "", _LINE, ""], "its sentences, then the line's fold"
    assert lines[after + 10] == "</details>", "and the fold holds the line and nothing else"
    assert body.index("A scenario") < body.index(_TITLE), "the finding is read first"
    assert body.index("```mermaid") < body.index("<details>"), "the picture is in front of every fold, not in one"
    assert body.count("<details") == 2 and body.index("</details>") < body.index(_PROMPT), (
        "the line's fold and the prompt fold, no more, and the first closes before the second opens")
    assert _FOLD_BOTH not in body and _FOLD_TOUCH not in body, "no fold is titled for the picture"


def test_the_picture_alone_stands_open_after_the_findings_and_draws_no_fold_of_its_own():
    body = _with_finding(_TOUCH)

    assert body.splitlines().count(_TITLE) == 1
    assert body.index("A scenario") < body.index(_TITLE) < body.index("```mermaid") < body.index(_PROMPT)
    assert body.count("<details") == 1, "only the prompt fold: there is no line to fold"
    assert _FOLD_LINE not in body and _FOLD_TOUCH not in body and _FOLD_BOTH not in body
    assert _with_finding(_TOUCH, change=_CHANGE).count("<details") == 2, "the control: a line does fold"


def test_the_line_alone_is_a_fold_titled_for_the_line():
    body = _with_finding(None, change=_CHANGE)

    assert body.count(_FOLD_LINE) == 1
    assert _FOLD_BOTH not in body and _FOLD_TOUCH not in body and _TITLE not in body
    assert "```mermaid" not in body
    with_picture = _with_finding(_TOUCH, change=_CHANGE)
    fold = with_picture.index(_FOLD_LINE)
    assert "```mermaid" not in with_picture[fold:with_picture.index("</details>", fold)], (
        "the control: with the picture drawn, the fold's title and contents are the line's still")


def test_neither_draws_no_fold():
    for body in (_with_finding(), _with_finding({}), _with_finding({"changed": ["a.py"], "callers": {}})):
        assert body.count("<details") == 1, "only the prompt fold"
        assert _FOLD_BOTH not in body and _FOLD_LINE not in body and _FOLD_TOUCH not in body
        assert _TITLE not in body
    assert _FOLD_LINE in _with_finding(None, change=_CHANGE), "the control: a line does draw its fold"
    assert _TITLE in _with_finding(_TOUCH), "the control: a picture does draw"


def test_nothing_found_draws_no_section_no_title_and_no_sentence():
    nothing = {"changed": ["src/pay.py"], "callers": {}, "more": 0, "truncated": False}
    for body, name in ((_clean(nothing), "clean"), (_clean(nothing, change=_CHANGE), "clean, line"),
                       (_with_finding(nothing, change=_CHANGE), "findings, line")):
        assert "```mermaid" not in body and _TITLE not in body, name
        assert "çağrı noktası yok" not in body and "PR dışındaki" not in body, name
    assert _TITLE in _clean(_TOUCH), "the control: the same shape with a hit does draw"


def test_a_picture_the_index_cut_short_is_not_drawn():
    cut = dict(_TOUCH, truncated=True)
    for body, name in ((_clean(cut), "clean"), (_clean(cut, change=_CHANGE), "clean, line"),
                       (_with_finding(cut), "findings"), (_with_finding(cut, change=_CHANGE), "findings, line")):
        assert "```mermaid" not in body and _TITLE not in body, name
        assert "YARIDA KESİLDİ" not in body, f"{name}: the old sentence is gone, not moved"
    assert _FOLD_LINE in _with_finding(cut, change=_CHANGE), "the line still stands, alone in its own fold"
    assert _TITLE in _clean(dict(_TOUCH, truncated=False)), "the control: `False` draws"
    assert _TITLE in _with_finding(dict(_TOUCH, truncated=False)), "and draws on a review with findings too"


def test_an_absent_truncated_is_not_recorded_and_is_not_a_cut():
    absent = {k: v for k, v in _TOUCH.items() if k != "truncated"}

    assert "truncated" not in absent, "premise"
    assert _TITLE in _clean(absent)


def test_the_boxes_left_out_are_counted_and_only_when_there_are_some():
    more = "Dışarıdan 3 dosya daha var; resimde yok."
    lines = _clean(dict(_TOUCH, more=3)).splitlines()

    at = lines.index(_REACHES)
    assert lines[at:at + 4] == [_REACHES, "", more, ""], "after what it counts"
    assert lines[at + 4] == _DASHED, "and before the dashed note"
    for absent in (0, -1, True, False, None, 2.0, "3", [3]):
        body = _clean(dict(_TOUCH, more=absent))
        assert "dosya daha" not in body, absent
        assert _REACHES in body, f"{absent!r}: the picture itself still draws"
    no_key = {k: v for k, v in _TOUCH.items() if k != "more"}
    assert "dosya daha" not in _clean(no_key), "absent is not recorded, and prints nothing"
    assert "1 dosya daha" not in _clean(dict(_TOUCH, more=True)), "a bool is not a count"


def test_the_count_stands_with_the_open_picture_and_not_in_the_fold():
    body = _with_finding(dict(_TOUCH, more=3), change=_CHANGE)

    assert body.index(_TITLE) < body.index("Dışarıdan 3 dosya daha var; resimde yok.") < body.index(_FOLD_LINE)


def test_the_line_and_the_picture_have_two_different_titles_in_every_language():
    """`c.fold` titles the line's fold and `c.fold_touch` is the picture's bold line; `c.fold_both`, the title of the
    fold that held both until 2026-10-14, left every table with it."""
    for code, table in i18n.TABLES.items():
        titles = [table["c.fold"], table["c.fold_touch"]]
        assert all(titles), code
        assert len(set(titles)) == 2, (code, titles)
        assert "c.fold_both" not in table, code
    en = i18n.TABLES["en"]
    assert (en["c.fold"], en["c.fold_touch"]) == ("What changes", "What this touches")
    tr = i18n.TABLES["tr"]
    assert (tr["c.fold"], tr["c.fold_touch"]) == ("Ne değişiyor", "Neye dokunuyor")


def test_every_language_says_the_count_with_its_number():
    for code, table in i18n.TABLES.items():
        assert "{n}" in table["t.more"], code
        assert "7" in i18n.t("t.more", code, n=7), code


def test_the_picture_adds_no_heading():
    for build, name in ((_clean, "clean"), (_with_finding, "findings")):
        without = _headings(build(None, change=_CHANGE))
        drawn = _headings(build(_TOUCH, change=_CHANGE))
        assert drawn == without, (name, drawn, without)
        assert not [h for h in drawn if "🕸" in h or "dokunuyor" in h], (name, drawn)
    assert "```mermaid" in _clean(_TOUCH), "the control: the picture is there to have added one"


def test_hostile_names_stay_inside_their_labels_and_in_front_of_the_folds():
    evil = '"] --> %%{init: {"theme":"dark"}}%% ```'
    touch = {"changed": ["src/app.py"],
             "callers": {"src/app.py": [
                 {"file": f"pkg/{evil}.py", "line": 1, "symbol": f"sym{evil}", "kind": "call"},
                 {"file": "lib/ok.py", "line": 2, "symbol": "fine", "kind": "call"}]},
             "more": 0, "truncated": False}
    # What `_mermaid_text` makes of it, read off a render before it was written down: `"` becomes `'` and `>` becomes
    # `)`, so no `"` closes the label and no `-->` is an arrow; `%` becomes a full-width `％` and a backtick the
    # modifier letter `ˋ` (the one `md_text` uses), so no `%%{init}%%` directive is left for mermaid to apply and no
    # backtick opens a markdown string. The rest is text inside a quoted label.
    escaped = "'] --) ％％{init: {'theme':'dark'}}％％ ˋˋˋ"
    box = f'  n1("pkg<br/>{escaped}.py")'
    edge = f'  n1 -->|"sym{escaped}"| n0'

    clean = _clean(touch)
    block = clean.splitlines()
    assert box in block and edge in block and '  n2("lib<br/>ok.py")' in block
    assert [ln for ln in block if ln.startswith("```")] == ["```mermaid", "```"], (
        "one opening and one closing fence: no backtick of the names reaches the block")
    assert [ln for ln in block if ln.lstrip().startswith("```")] == ["```mermaid", "```"]
    drawn = "\n".join(block[block.index("```mermaid"):block.index("```")])
    assert "%%" not in drawn and "%" not in drawn, "no directive and no comment marker is left in the block"
    assert "init" in drawn, "positive control: the name is there, neutralised and not dropped"
    assert block.index("```") > block.index(edge) > block.index(box) > block.index("```mermaid")

    body = _with_finding(touch, change=_CHANGE)
    title = body.index(_TITLE)
    fold = body.index(_FOLD_LINE)
    shut = body.index("</details>", fold)
    assert body.count("</details>") == 2, "ours: the line's fold and the prompt fold"
    assert title < body.index(edge) < fold < shut < body.index(_PROMPT), (
        "the picture ends before the line's fold opens, and the fold still closes where we closed it")
    assert body.count("```mermaid") == 1
    drawn = body[title:fold].splitlines()
    assert [ln for ln in drawn if ln.startswith("```")] == ["```mermaid", "```"], (
        "the open picture: its two fences and no third (the prompt fold has fences of its own, after it)")


def test_a_picture_with_no_hits_in_any_list_draws_nothing():
    empty_lists = {"changed": ["a.py", "b.py"], "callers": {"a.py": [], "b.py": []}, "more": 2}
    for body in (_clean(empty_lists), _clean(empty_lists, change=_CHANGE), _with_finding(empty_lists, change=_CHANGE)):
        assert "```mermaid" not in body and _TITLE not in body
        assert "Ve 2" not in body, "the count belongs to a picture"
    mixed = {"changed": ["a.py", "b.py"], "callers": {"a.py": [], "b.py": _TOUCH["callers"]["src/pay.py"]}}
    drawn = _clean(mixed).splitlines()
    assert drawn.count("```mermaid") == 1
    assert not [ln for ln in drawn if ln.startswith("  n") and "a.py" in ln], "an empty list draws no box of its own"


@pytest.mark.parametrize("junk", [None, [], ["src/pay.py"], "src/pay.py", 7, {"callers": None}, {"callers": []},
                                  {"callers": "x", "changed": ["a.py"]},
                                  {"changed": ["a.py"], "callers": {"a.py": "not a list"}},
                                  {"changed": ["a.py"], "callers": {"a.py": [None, 3, "x"]}},
                                  {"changed": ["a.py"], "callers": {7: [{"file": "u.py"}]}}])
def test_a_touch_of_the_wrong_shape_draws_nothing_and_raises_nothing(junk):
    for build in (_clean, _with_finding):
        body = build(junk, change=_CHANGE)
        assert "```mermaid" not in body and _TITLE not in body
        assert "şöyle anlatıyor" in body, "the line is none of the picture's business"


def test_the_section_names_the_picture_itself_wherever_it_stands():
    """ONE FORM SINCE 2026-10-14: the picture is always open, so the section always opens on its bold title — the
    title is the section's, not something `_render` adds in one place and leaves out in another."""
    rows: list = []
    with i18n.speaking("tr"):
        drawn = comment_summary._touch_section(_TOUCH, rows)
        cut = comment_summary._touch_section(dict(_TOUCH, truncated=True), rows)
    assert drawn[:2 + len(_BLOCK)] == [_TITLE, ""] + _BLOCK
    assert cut == [], "the control: a picture that is not drawn carries no title either"


def test_a_symbol_with_brackets_or_a_generic_draws_in_a_quoted_label():
    """`-->|label|` is unquoted mermaid: `( ) [ ] { }` in the label is a parse error, and `_mermaid_text` itself
    writes `(` and `)` for `<` and `>`, so `Map<K,V>` breaks the picture with nobody hostile. Quoted, they are text."""
    for symbol, label in (("Map<K,V>", "Map(K,V)"), ("operator<", "operator("), ("f(x)[0]{}", "f(x)[0]{}"),
                          ("`code`", "ˋcodeˋ")):
        touch = {"changed": ["src/pay.py"], "callers": {"src/pay.py": [
            {"file": "api/charge.py", "line": 7, "symbol": symbol, "kind": "call"}]}}
        block = _clean(touch).splitlines()
        assert f'  n1 -->|"{label}"| n0' in block, (symbol, [ln for ln in block if "-->" in ln])
    assert '  n1 -->|"charge"| n0' in _clean(_TOUCH).splitlines(), "the control: an ordinary name is unchanged"


def test_a_name_without_percent_or_backtick_reads_as_it_was_written():
    for name in ("charge", "Map(K,V)", "snake_case.name", "a-b", "x #1"):
        assert comment_summary._mermaid_text(name) == name
    assert comment_summary._mermaid_text("100%") == "100％"


def test_a_hit_that_is_not_made_of_strings_is_dropped_and_the_good_one_still_draws():
    good = {"file": "api/charge.py", "line": 7, "symbol": "charge", "kind": "call"}
    for bad in ({"file": 7, "line": 1, "symbol": "x", "kind": "call"},
                {"file": None, "line": 1, "symbol": "x", "kind": "call"},
                {"file": ["a.py"], "line": 1, "symbol": "x", "kind": "call"},
                {"file": "jobs/nightly.py", "line": 1, "symbol": 42, "kind": "call"},
                {"file": "jobs/nightly.py", "line": 1, "symbol": ["x"], "kind": "call"},
                # a `kind` that cannot be put in a set raised `TypeError` inside the render of a paid review
                {"file": "jobs/nightly.py", "line": 1, "symbol": "x", "kind": ["call"]},
                {"file": "jobs/nightly.py", "line": 1, "symbol": "x", "kind": {"is": "call"}},
                {"file": "jobs/nightly.py", "line": 1, "symbol": "x", "kind": 7},
                # and a caller with no name drew a box labelled `?`
                {"file": "", "line": 1, "symbol": "x", "kind": "call"}):
        touch = {"changed": ["src/pay.py"], "callers": {"src/pay.py": [bad, good]}}
        for build in (_clean, _with_finding):
            body = build(touch)
            assert '  n1 -->|"charge"| n0' in body.splitlines(), bad
            assert body.count("```mermaid") == 1, bad
        assert "n2" not in _clean(touch), f"{bad}: the bad row drew no box"
        assert '"?"' not in _clean(touch) and "(?)" not in _clean(touch), f"{bad}: and no box with no name"
    only_bad = {"changed": ["src/pay.py"], "callers": {"src/pay.py": [
        {"file": 7, "line": 1, "symbol": "x", "kind": "call"}]}}
    assert "```mermaid" not in _clean(only_bad), "a target left with no good row is not a target"


def test_a_hit_with_no_symbol_still_draws_an_arrow():
    """`symbol` is optional in the producer's row (`hit.get("symbol")`); an absent one is not a wrong type."""
    touch = {"changed": ["src/pay.py"], "callers": {"src/pay.py": [
        {"file": "api/charge.py", "line": 7, "kind": "call"}]}}
    assert "```mermaid" in _clean(touch)


def test_the_producers_whole_result_draws_with_or_without_the_keys_it_gained():
    """`diffox.context.touch.edges` now also returns `asked` and `unread`, and `more` is `None` when the picture is
    not whole or was not computed. None of that changes the picture, and none of it prints a line."""
    whole = dict(_TOUCH, asked=["charge"], unread=[], indexed=12, more=None, truncated=False)
    body = _clean(whole)
    assert body.count("```mermaid") == 1 and _REACHES in body
    assert "dosya daha" not in body, "`None` is not a count"
    for key in ("asked", "unread", "indexed"):
        assert "```mermaid" in _clean({k: v for k, v in whole.items() if k != key}), key


# --- a clean round with something still open: its rows first, then the picture and the fold -----------------

#: Two earlier findings nobody has touched, as the hosted service hands them.
_CARRIED = [{"severity": "error", "path": "src/app/legal.py", "line": 244, "comment_id": 501, "title": None},
            {"severity": "info", "path": "src/app/pricing.html", "line": 21, "comment_id": 503, "title": None}]
#: Where the earlier findings stand on the page: their rows in the summary's table, each linked to its thread
#: (K1a). The row of their own — "Önceki turdan açık:" — is gone; the first row's link stands for the earlier
#: findings in every order asserted below.
_OPEN_ROW = "#discussion_r501"


def _round(build, **kw):
    return build(_TOUCH, change=_CHANGE, repo="acme/widgets", pr=12, **kw)


def test_a_clean_round_with_a_finding_still_open_says_so_before_the_line_and_the_picture():
    """A FINDING STILL OPEN IS SOMETHING ELSE TO SAY. On a clean review the line and the picture stand open under
    the verdict; with an earlier finding to list they stood ABOVE it — green heading, the change sentence, a
    diagram, and only then "🔴 legal.py:244 is still open", the last thing above the footer. Its row in the table
    comes first (2026-10-14: the earlier findings are the table's rows, not a row of their own), then what every
    review that has something to say carries: the picture open, then the line in its closed fold."""
    body = _round(_clean, carried=_CARRIED)

    row = body.index(_OPEN_ROW)
    fold = body.index(_FOLD_LINE)
    closes = body.index("</details>", fold)
    order = [body.index("### "), row, body.index(_TITLE), body.index("```mermaid"), body.index(_REACHES), fold,
             body.index(_LINE), closes, body.index("<sub>")]
    assert order == sorted(order), "the verdict, the table, the open picture, then the fold that holds the line"
    assert body[:fold].endswith("<details>\n"), "closed"
    assert (body.count(_OPEN_ROW), body.count(_LINE), body.count("```mermaid")) == (1, 1, 1), "each once"
    assert body.splitlines().count(_TITLE) == 1, "the open picture names itself"
    assert body.count("<details") == 1, "the fold, and no assistant-prompt fold on a review with no finding"


@pytest.mark.parametrize("carried", [None, [], [{"severity": "error", "path": "", "line": 1, "comment_id": 5}],
                                     [{"severity": "error", "path": "a.py", "line": 0, "comment_id": 5}]],
                         ids=["could not be told", "none open", "an entry with no path", "an entry with no line"])
def test_a_clean_round_with_no_row_to_draw_is_the_open_form_as_it_was(carried):
    """THE CONTROL, and why the rows are computed once: what moves the line and the picture from under the verdict
    is a row that DRAWS, not a `carried` that was handed in. `None` is "could not be told", `[]` is "none", and an
    entry the table leaves out draws nothing — each is the clean review part 1 drew, byte for byte."""
    assert _round(_clean, carried=carried) == _round(_clean)
    assert _OPEN_ROW not in _round(_clean, carried=carried)
    assert "<details>" not in _round(_clean, carried=carried).split("<sub>")[0]


def test_a_round_with_findings_and_a_finding_still_open_keeps_the_order_it_had():
    """Verdict, the table with the earlier findings' rows, the findings, the open picture, the line's closed fold,
    the prompt fold: unchanged by the rule above, which only chooses between the open form and this one where nothing
    was posted. The findings are found by their section's heading: the table names this round's finding too."""
    body = _round(_with_finding, carried=_CARRIED)

    fold = body.index(_FOLD_LINE)
    order = [body.index("### "), body.index(_OPEN_ROW), body.index(i18n.t("h.findings", "tr")), body.index(_TITLE),
             body.index("```mermaid"), fold, body.index(_LINE), body.index("</details>", fold), body.index(_PROMPT),
             body.index("<sub>")]
    assert order == sorted(order), order
    assert (body.count(_OPEN_ROW), body.count(_LINE), body.count("```mermaid")) == (1, 1, 1)


# --- what the sentences under the picture say ------------------------------------------------------------

def test_the_caption_names_no_denominator_and_asked_only_bounds_the_reached_count():
    """`{total}` was `len(changed)`: every changed file that is not a test, a README and a workflow included —
    "1 of its 3 changed files" under a pull request GitHub lists 25 files for. The caption names the reached files
    and no total at all (2026-11-04), so what the producer asked about cannot print a number the reader cannot find;
    it still bounds `reached`, which a document claiming more files than were asked about does not get to print."""
    touch = {**_TOUCH, "changed": ["src/pay.py", "README.md", ".github/workflows/ci.yml"], "asked": ["src/pay.py"]}

    assert _REACHES in _clean(touch).splitlines()
    assert "Used outside this pull request: 1 of its changed files, by 2 files in 2 places." in _clean(touch, lang="en")
    for text in (_clean(touch), _clean(touch, lang="en")):
        caption = text.split("```")[2].split("<sub>")[0]
        assert "1" in caption and "2" in caption, "POSITIVE CONTROL: the segment holds the caption, with its numbers"
        assert "3" not in caption, "no count of changed files is printed"
    # A PRODUCER THAT WROTE NO `asked` (or wrote something that is not a list) is counted as it was.
    for older in ({k: v for k, v in touch.items() if k != "asked"}, {**touch, "asked": None}, {**touch, "asked": 1}):
        assert _REACHES in _clean(older).splitlines()
    # AND IT BOUNDS: `reached` over the files asked about is read as the files in the picture, so 1 prints, not 2.
    assert _REACHES in _clean({**touch, "reached": 2}).splitlines()


@pytest.mark.parametrize("code, never", [("en", "never"), ("tr", "hiç"), ("de", "nie"), ("fr", "jamais"),
                                         ("es", "nunca"), ("it", "mai")])
def test_the_dashed_legend_says_what_was_looked_for_and_not_that_the_code_never_calls(code, never):
    """A dashed arrow is an import for which no `name(` was found on a line of code — a call inside an f-string,
    a JSX element, a decorator or a subclass is drawn dashed too. The sentence said such an import "never
    calls the changed code", which is a claim about the code; it states what the search found."""
    said = i18n.t("t.dashed", code, n=1, total=2)

    assert never not in said.lower().split(), said
    assert "1" in said and "2" in said
    assert said != i18n.t("t.dashed", "en", n=1, total=2) or code == "en", "each table has its own sentence"


@pytest.mark.parametrize("code, one, many", [
    ("en", "And 1 more outside file, not drawn.", "And 3 more outside files, not drawn."),
    ("de", "Und 1 weitere Datei außerhalb, nicht gezeichnet.", "Und 3 weitere Dateien außerhalb, nicht gezeichnet."),
    ("fr", "Et 1 fichier extérieur de plus, non dessiné.", "Et 3 fichiers extérieurs de plus, non dessinés."),
    ("es", "Y 1 archivo externo más, sin dibujar.", "Y 3 archivos externos más, sin dibujar."),
    # THE COLON FORM, which the Italian table uses wherever a count would have to agree: "E altri 1 file, non
    # disegnati" was wrong for one.
    ("it", "Altri file esterni non disegnati: 1.", "Altri file esterni non disegnati: 3."),
    ("tr", "Dışarıdan 1 dosya daha var; resimde yok.", "Dışarıdan 3 dosya daha var; resimde yok."),
])
def test_the_count_of_what_was_left_out_says_it_is_files(code, one, many):
    """"And 3 more, not drawn." — more of what? Files, in every language, and one of them is not "files"."""
    assert (i18n.t("t.more", code, n=1), i18n.t("t.more", code, n=3)) == (one, many)


# --- how many changed files are reached, and how many of them the picture shows ----------------------------

def _more_reached_than_drawn() -> dict:
    """A document `context.touch.edges` writes for a change the picture cannot hold: ten changed files, each
    called from one file of its own. Eight boxes is the picture's cap, a changed file and its caller are two, so
    four are drawn — and all ten are reached. Built by the index, not typed: the three numbers are its own."""
    from diffox.context.touch import MAX_BOXES, edges

    texts = {}
    for n in range(10):
        texts[f"pkg/part{n}.py"] = f"def part{n}(x):\n    return x + {n}\n"
        texts[f"app/uses{n}.py"] = f"from pkg.part{n} import part{n}\n\n\ndef go{n}():\n    return part{n}(1)\n"
    document = edges(texts, [f"pkg/part{n}.py" for n in range(10)])
    assert MAX_BOXES == 8, "this fixture's arithmetic is the cap's"
    assert (len(document["asked"]), document["reached"], len(document["callers"]), document["more"]) == (10, 10, 4, 6)
    return document


def test_the_caption_says_who_uses_what_and_then_how_many_of_them_the_picture_shows():
    """🔴 "reach {hit} of its {total}" WAS THE NUMBER OF CHANGED FILES THAT GOT A BOX. On this repository's own
    pull request the comment read "reach 2 of its 10 changed source files" where code outside it reaches 7. Now the
    caption names the files used from outside, and a sentence of its own says how many the picture holds, printed
    only when that is fewer — and the caller files left out, on the line after."""
    document = _more_reached_than_drawn()

    english = _clean(document, lang="en").splitlines()
    at = english.index("Used outside this pull request: 10 of its changed files, by 4 files in 4 places. "
                       "Arrows point from the user to the used file; their labels name what is used.")
    assert english[at:at + 5] == [english[at], "", "The picture shows the 4 most used.", "",
                                  "And 6 more outside files, not drawn."]
    turkish = _clean(document).splitlines()
    at = turkish.index("Bu PR'ın değiştirdiği 10 dosyayı PR dışındaki 4 dosya kullanıyor (4 yerde). "
                       "Oklar kullanan dosyadan kullanılana gidiyor; üzerlerindeki adlar kullanılan fonksiyonlar.")
    assert turkish[at:at + 5] == [turkish[at], "", "Resimde en çok kullanılan 4 tanesi var.", "",
                                  "Dışarıdan 6 dosya daha var; resimde yok."]


@pytest.mark.parametrize("code, reached, drawn", [
    ("en", "Used outside this pull request: 10 of its changed files, by 4 files in 4 places. "
           "Arrows point from the user to the used file; their labels name what is used.",
     "The picture shows the 4 most used."),
    ("tr", "Bu PR'ın değiştirdiği 10 dosyayı PR dışındaki 4 dosya kullanıyor (4 yerde). "
           "Oklar kullanan dosyadan kullanılana gidiyor; üzerlerindeki adlar kullanılan fonksiyonlar.",
     "Resimde en çok kullanılan 4 tanesi var."),
    ("de", "Außerhalb dieses Pull Requests genutzt: 10 der geänderten Dateien, von 4 Dateien an 4 Orten. "
           "Pfeile zeigen von der nutzenden zur genutzten Datei; ihre Beschriftungen nennen, was genutzt wird.",
     "Das Bild zeigt die meistgenutzten: 4."),
    ("fr", "Utilisation hors de cette pull request : 10 de ses fichiers modifiés, par 4 fichiers à 4 endroits. "
           "Les flèches vont du fichier qui utilise vers le fichier utilisé ; leurs étiquettes nomment ce qui est "
           "utilisé.",
     "Le schéma montre les plus utilisés : 4."),
    ("es", "Uso fuera de este pull request: 10 de sus archivos modificados, por 4 archivos en 4 puntos. "
           "Las flechas van del archivo que usa al archivo usado; sus etiquetas nombran lo que se usa.",
     "La imagen muestra los más usados: 4."),
    ("it", "Uso dall'esterno di questa pull request — file modificati: 10; file esterni che li usano: 4; punti "
           "d'uso: 4. Le frecce vanno dal file che usa al file usato; le etichette indicano cosa viene usato.",
     "Nell'immagine, i più usati: 4."),
])
def test_every_language_says_the_caption_and_the_drawn_count_apart(code, reached, drawn):
    """The whole caption in each table, and the drawn count as the line right after it."""
    lines = _clean(_more_reached_than_drawn(), lang=code).splitlines()

    at = lines.index(reached)
    assert lines[at + 1:at + 3] == ["", drawn], lines[at:at + 4]


def test_a_flag_under_reached_is_not_printed_as_a_count_of_one():
    """`True` equals 1, and over a picture of one changed file it is inside every bound: only its type keeps
    "Used outside this pull request: True of its changed files" off the page. The ten-file document below cannot show it."""
    assert len(_TOUCH["callers"]) == 1, "the fixture: one changed file in the picture"

    for reached in (True, 1):
        body = _clean(dict(_TOUCH, reached=reached))
        assert _REACHES in body.splitlines() and "True" not in body, reached


@pytest.mark.parametrize("reached", ["absent", None, "7", 7.0, True, [7], 3, 11, -1],
                         ids=["absent", "None", "a string", "a float", "a flag", "a list", "fewer than drawn",
                              "more than were asked about", "negative"])
def test_a_document_that_does_not_count_the_reached_files_is_read_as_the_ones_in_the_picture(reached):
    """AN OLDER DOCUMENT HAS NO `reached`, and one that is not a number between the files drawn and the files
    asked about cannot be printed as one: the sentence then says of "reached" the least that is true — the
    changed files the picture shows, which are reached — and never raises."""
    document = {key: value for key, value in _more_reached_than_drawn().items() if key != "reached"}
    if reached != "absent":
        document["reached"] = reached

    body = _clean(document, lang="en")

    assert ("Used outside this pull request: 4 of its changed files, by 4 files in 4 places. "
            "Arrows point from the user to the used file; their labels name what is used.") in body.splitlines()
    assert "The picture shows" not in body, "all of the reached files are drawn, so there is nothing to say"
