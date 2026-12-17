"""The summary opens with a `###` heading whose first character is the mark, and no GitHub alert box.

🔴 THE BOX'S TITLE WAS ENGLISH ON EVERY LANGUAGE. GitHub writes an alert's title itself — "Warning",
"Caution", "Note", "Tip" — and it cannot be translated, so on a Turkish, German or French review the
boldest word on the page was English, and "bloklayan bir şey yok" sat inside a yellow WARNING box: the
colour raised an alarm the sentence took back. The comment from scratch (K5) moved
the colour to the heading's first character (`summary._SEVERITY_MARK` keeps the marks' history), which every language
keeps.

WHAT THE BOX WAS FOR STILL HOLDS: the verdict is the loudest line on the page (a heading now, the largest
type the comment carries) and a review whose reading was not recorded still says so before anything else.

THE VERDICT NAMES NO FILE (K6). It named up to three since 2026-08-31, when a minor-only verdict that only
COUNTED its files looked plain; the index table that answers "where" one line below arrived four days
later, so the names had become the table's first column said twice.
"""
from __future__ import annotations

import pytest

from diffox.comment import i18n
from diffox.comment import summary as comment_summary
from diffox.comment.summary import verdict_head

_LANGS = tuple(i18n.TABLES)

FUNNEL = {"lenses_run": 14, "raw_candidates": 4, "after_corridor": 4, "published": 4, "sensitivity": "medium"}


def _row(severity, path="src/diffox/review.py", line=3, lens="Logic & Correctness"):
    return {"path": path, "line": line, "severity": severity, "lens": lens, "claim": "c", "detail": [], "id": None}


def _diag(path="app/pay.py", line=42, severity="INFO", lens="Logic & Correctness", fingerprint="9fbe35916507"):
    return {"message": f"A claim\n\nA scenario\n\n<!-- diffox:f={fingerprint} -->", "severity": severity,
            "code": {"value": lens}, "location": {"path": path, "range": {"start": {"line": line}}}}


def _report(**kw):
    base = {"seconds": 70.0, "dollars": 0.5, "calls": 3, "funnel": dict(FUNNEL),
            "coverage": {"files_in_diff": 3, "files_with_context": 3, "files_without_context": []},
            "lens_failures": []}
    base.update(kw)
    return base


def _head(rows, n, lang="tr", **kw):
    with i18n.speaking(lang):
        return verdict_head(rows, n, kw.pop("funnel", FUNNEL), **kw)


# ── the heading ──────────────────────────────────────────────────────────────────────────────────


def test_a_review_that_blocks_nothing_is_a_blue_or_amber_heading_that_names_no_file():
    # `INFO` IS A SUGGESTION since 2026-10-21: its rows are counted as `öneri`, and a review of warnings alone keeps the
    # heading it always had, in the class words of 2026-10-23.
    assert _head([_row("INFO")] * 4, 4) == ("🔵", "4 öneri · kritik yok", [])
    assert _head([_row("WARNING")] * 4, 4) == ("🟠", "4 uyarı · kritik yok", [])


def test_the_worst_row_decides_the_mark_not_a_fixed_amber():
    """`_BANNER_MARK["minor"]` painted every minor review 🟠 while its rows were 🟡."""
    assert _head([_row("INFO"), _row("WARNING")], 2)[0] == "🟠"
    assert _head([_row("INFO"), _row("INFO")], 2)[0] == "🔵"


def test_a_blocking_review_is_red_and_its_advice_is_the_line_under_it():
    mark, title, lines = _head([_row("ERROR"), _row("INFO"), _row("WARNING")], 3)
    assert (mark, title) == ("🔴", "1 kritik · 1 uyarı · 1 öneri")
    assert lines == ["Merge etmeden önce okumaya değer."]


def test_a_review_whose_findings_all_block_says_so_in_one_noun():
    assert _head([_row("ERROR"), _row("ERROR")], 2)[:2] == ("🔴", "2 kritik bulgu")
    assert _head([_row("ERROR")], 1, lang="en")[:2] == ("🔴", "1 critical finding")


def test_findings_whose_severities_never_arrived_are_not_painted_clean():
    # ⚠️: a summary that could not tell.
    mark, title, lines = _head([], 2)
    assert (mark, title) == ("⚠️", "2 bulgu yayımlandı")
    assert lines == ["Önem dereceleri bu çıktıda yoktu, o yüzden sıralanmadı."]


@pytest.mark.parametrize("lang", _LANGS)
def test_the_heading_is_the_first_line_and_no_alert_box_is_drawn_in_any_language(lang):
    body = comment_summary.render(_report(), 1, diagnostics=[_diag()], lang=lang)
    lines = body.splitlines()
    assert lines[1].startswith("### 🔵 "), lines[:3]
    assert "[!" not in body, body


# ── a clean review, and the zeros that are not clean ─────────────────────────────────────────────


def test_a_clean_review_says_so_in_one_sentence():
    funnel = dict(FUNNEL, raw_candidates=2, after_corridor=0, published=0)
    assert _head([], 0, funnel=funnel) == ("🟢", "Bulgu yok", ["Bu değişiklikte yorum gerektiren bir şey çıkmadı."])


def test_findings_verification_refuted_are_not_mentioned():
    """The old sentence said "2 passed verification but none was published" over a corridor that had
    refuted them — a reader read it as two verified bugs withheld. Refuted is not held."""
    funnel = dict(FUNNEL, raw_candidates=2, after_corridor=2, published=0)
    assert _head([], 0, funnel=funnel) == ("🟢", "Bulgu yok", ["Bu değişiklikte yorum gerektiren bir şey çıkmadı."])


def test_a_review_whose_record_counts_no_pass_is_not_clean():
    """A zero is never read as "nothing was wrong" (`summary._nothing_ran`). No review the look writes counts zero — it
    records its one pass — so the sentence under the heading is the one for a record nobody can read; it said "no agent ran"
    until the lens engine, which could, went on 2026-11-25. CONTROL: the same funnel with its pass counted is clean."""
    funnel = dict(FUNNEL, lenses_run=0, raw_candidates=0, after_corridor=0, published=0)
    mark, title, lines = _head([], 0, funnel=funnel)
    assert (mark, title) == ("⚠️", "Bulgu yok")
    assert lines == ["Okumaya dair kayıt yok; bu sonuç, hiç bakılmamış bir incelemeyle aynı görünüyor."]
    assert _head([], 0, funnel=dict(funnel, lenses_run=1))[0] == "🟢", "CONTROL: one pass and nothing found is clean"


def test_a_review_without_a_funnel_cannot_be_told_from_one_that_never_looked():
    mark, title, lines = _head([], 0, funnel=None)
    assert (mark, title) == ("⚠️", "Bulgu yok")
    assert lines == ["Okumaya dair kayıt yok; bu sonuç, hiç bakılmamış bir incelemeyle aynı görünüyor."]
    # THE SURFACE NO LONGER DRAWS A FUNNEL, so no language names one when it says the record is missing.
    for code in _LANGS:
        sentence = i18n.t("s.nf_unknown_no_agents", code).lower()
        assert not any(word in sentence for word in ("funnel", "trichter", "embudo", "huni", "entonnoir")), code


# ── what the installation's own settings held ────────────────────────────────────────────────────


def test_a_review_held_only_by_the_band_is_green_and_says_nothing_of_it():
    """SINCE 2026-10-27 what the band, its ceiling and the highs' guard hold is the product's cut, not the customer's (the
    level left the product), so a review that posted nothing and held only those reads as the clean one it is — even from a
    report that still carries the old count (`held_by_you`, which nothing writes any more)."""
    funnel = dict(FUNNEL, after_corridor=2, published=0)
    mark, title, lines = _head([], 0, funnel=funnel)
    assert (mark, title) == ("🟢", "Bulgu yok"), (mark, title)
    body = comment_summary.render(_report(funnel=funnel, held_by_you=2), 0, diagnostics=[], lang="tr")
    assert body.splitlines()[1] == "### 🟢 Bulgu yok", body
    assert "bekletildi" not in body, body


def test_a_report_that_still_names_quiet_agents_holds_nothing_since_the_dial_left():
    """The agents dial left on 2026-11-06, and with it the hold that wrote `held_by_settings`: no review writes the key and
    the heading reads it no more, so a record that carries one — a report is a dict anything can have written — renders as
    the rest of it says. Until that day a review whose every finding came from a quiet agent wore ⚪ here. The control is the
    hold that stays, over the same funnel."""
    funnel = dict(FUNNEL, after_corridor=1, published=1)
    body = comment_summary.render(_report(funnel=funnel, held_by_settings={"count": 2, "agents": ["Nullability"]}), 0,
                                  diagnostics=[], lang="tr")
    heads = [ln for ln in body.splitlines() if ln.startswith("### ")]
    assert heads[0].startswith("### 🟢 "), body
    assert "Nullability" not in body and "bekletildi" not in body, body
    held = comment_summary.render(_report(funnel=funnel, held_by_reactions={"count": 1}), 0, diagnostics=[], lang="tr")
    assert held.splitlines()[1].startswith("### ⚪ "), ("POSITIVE CONTROL: the hold that stays whitens the heading", held)


def test_a_review_whose_only_finding_the_repository_had_turned_down_before_is_white_and_never_says_clean():
    """The same argument, for the hold that came after: a finding this repository answered with a 👎 on an earlier
    pull request is held after the engine too (`handler._hold_declined_before`), in its own record. A review it
    emptied is not a clean one, and its line says what was held and why."""
    funnel = dict(FUNNEL, after_corridor=1, published=1)
    body = comment_summary.render(_report(funnel=funnel, held_by_reactions={"count": 1}), 0, diagnostics=[], lang="tr")
    heads = [ln for ln in body.splitlines() if ln.startswith("### ")]
    assert heads[0].startswith("### ⚪ "), body
    assert i18n.t("s.clean", "tr") not in body, body
    assert i18n.t("w.declined", "tr", n=1) in body, "POSITIVE CONTROL: the held finding's own line is printed"
    mark, _title, lines = _head([], 0, funnel=funnel, quieted=1)
    assert mark == "⚪" and not lines, ("the heading's own reading of the count", mark, lines)


@pytest.mark.parametrize("record", ["1", ["count"], {"count": True}, {"count": "1"}, {"count": 0}, {}])
def test_a_declined_count_that_cannot_be_read_turns_nothing_white_and_costs_no_comment(record):
    body = comment_summary.render(_report(held_by_reactions=record), 0, diagnostics=[], lang="tr")
    heads = [ln for ln in body.splitlines() if ln.startswith("### ")]
    assert heads[0].startswith("### 🟢 "), (record, body)
    assert "👎" not in body, "and no count is printed that nobody took"


# ── coverage is not said on the pull request ───────────────────────────────────────────────────────

_GAP = {"files_in_diff": 70, "files_with_context": 1, "files_without_context": [f"f{i}.py" for i in range(69)]}
_WHOLE = {"files_in_diff": 70, "files_with_context": 70, "files_without_context": []}


def _body_tr(n_comments=0, diagnostics=(), **report):
    return comment_summary.render(_report(**report), n_comments, diagnostics=list(diagnostics), lang="tr")


def test_a_clean_review_that_read_some_files_by_their_diff_says_nothing_about_them():
    """"Bazı dosyaların yalnızca değişen satırları okundu" stood here until it was taken off as confusing.
    The record still has the gap (positive control); the comment is the comment of a review that read every file."""
    funnel = dict(FUNNEL, raw_candidates=0, after_corridor=0, published=0)
    assert comment_summary._files_unread(_GAP, funnel), "POSITIVE CONTROL: the record names unread files"
    gap, whole = _body_tr(funnel=funnel, coverage=_GAP), _body_tr(funnel=funnel, coverage=_WHOLE)
    assert gap == whole, gap
    assert "69" not in gap and "70" not in gap, "no file counts on the pull request"


def test_under_the_held_heading_a_coverage_gap_changes_nothing_either():
    """The held heading comes from the customer's own holds since 2026-10-27 — here a 👎 given on an earlier pull request."""
    funnel = dict(FUNNEL, after_corridor=2, published=2)
    held = {"count": 2}
    gap = _body_tr(funnel=funnel, held_by_reactions=held, coverage=_GAP)
    assert gap.splitlines()[1].startswith("### ⚪ "), gap
    assert gap == _body_tr(funnel=funnel, held_by_reactions=held, coverage=_WHOLE), gap


@pytest.mark.parametrize("lost", [5, "abc", [1, None], {"a": 1}])
def test_a_malformed_delivery_record_costs_the_comment_nothing_and_invents_no_unread_file(lost):
    """`files_lost=5` raised out of the renderer and `files_lost="abc"` made three unread files out of three letters.
    A list of file names, or nothing — for the console's count, which is what still reads it."""
    funnel = dict(FUNNEL, raw_candidates=0, after_corridor=0, published=0,
                  context_delivery={"files_delivered": ["a.py"], "files_lost": lost, "files_partial": None})
    coverage = {"files_in_diff": 4, "files_without_context": []}
    body = _body_tr(funnel=funnel, coverage=coverage)
    assert "### 🟢 " in body, "POSITIVE CONTROL: the review still renders, clean"
    assert comment_summary._files_unread(coverage, funnel) == [], lost


@pytest.mark.parametrize("named", [[1, None], [{"a": 1}], 5, "abc"])
def test_malformed_entries_in_the_collection_list_invent_no_unread_file_either(named):
    """The collection half of the record (`coverage.files_without_context`) is a list of file names or nothing: an
    entry that is no string is not a path, and the console must not count a file unread because of one."""
    funnel = dict(FUNNEL, raw_candidates=0, after_corridor=0, published=0,
                  context_delivery={"files_delivered": ["a.py"], "files_lost": [], "files_partial": None})
    coverage = {"files_in_diff": 4, "files_without_context": named}
    assert "### 🟢 " in _body_tr(funnel=funnel, coverage=coverage), "the review still renders, clean"
    assert comment_summary._files_unread(coverage, funnel) == [], named
    control = {"files_in_diff": 4, "files_without_context": ["b.py"]}
    assert comment_summary._files_unread(control, funnel) == ["b.py"], "POSITIVE CONTROL: a real unread file is counted"


def test_a_review_WITH_findings_says_nothing_about_coverage():
    gap = _body_tr(1, [_diag()], coverage=_GAP)
    assert gap == _body_tr(1, [_diag()], coverage=_WHOLE), gap
    assert "okundu" not in gap and "İÇERİĞİ" not in gap, gap


def test_the_round_recap_is_gone_and_a_row_found_again_carries_no_mark():
    """K9 took the recap out of the verdict's box; K5a (2026-10-14) took the row's "↻ 2 turda görüldü" with it. On a
    later round a finding an earlier round published stands bare, and the control is the same finding with no
    history, which a later round calls new."""
    seen = comment_summary.render(_report(), 1, diagnostics=[_diag()], lang="tr", repo="o/r", pr=7,
                                  inline_placed={0}, previous={"9fbe35916507": 1}, first_round=False)
    assert "Önceki turlarda" not in seen, seen
    assert "↻" not in seen and "turda görüldü" not in seen and "*yeni*" not in seen, seen
    fresh = comment_summary.render(_report(), 1, diagnostics=[_diag()], lang="tr", repo="o/r", pr=7,
                                   inline_placed={0}, previous={}, first_round=False)
    (row,) = [line for line in fresh.splitlines() if "<code>pay.py:42</code>" in line]
    assert row.endswith(" · *yeni* |"), "POSITIVE CONTROL: " + row
    (bare,) = [line for line in seen.splitlines() if "<code>pay.py:42</code>" in line]
    assert bare == row.replace(" · *yeni*", ""), "the same row, bare"
