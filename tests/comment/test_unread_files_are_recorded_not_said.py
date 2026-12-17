"""A review that left files unread records them, by name, and says nothing about them on the pull request.

THE SENTENCE STOOD FROM THE LITE ENGINE'S TASK 5 UNTIL 2026-11-03: "**N dosya** okunmadı: değişiklik tek incelemede
okunabilecek boyutu aşıyor." Shown beside a rewrite and beside nothing, it came off: in either wording it confused the
reader more than it told them. It was also not quite true of the look, which sees every changed file's name and
can open it, and misses only the diff its first message could not carry.

WHAT STAYS IS THE RECORD. `funnel.unread_files` names the files — for the look, every changed file whose diff its first message
could not carry (lite, until it was deleted on 2026-11-23, named the files of the units past its ceiling and a file whose own
diff was over its cap). `CLAUDE.md`'s rule about a record that cannot tell "nothing was wrong" from "the stage never ran" is
about the record, and the record keeps it.

THE ASSERTIONS COMPARE WHOLE BODIES: the same review with and without unread files renders the same comment, in every language
and whatever it found. A search for the old words would pass on a body that said the same thing in new ones.
"""
from __future__ import annotations

import pytest

from diffox.comment import i18n
from diffox.comment import summary as comment_summary

_LANGS = tuple(i18n.TABLES)
_ABSENT = object()
FUNNEL = {"lenses_run": 24, "raw_candidates": 4, "after_corridor": 4, "published": 4, "sensitivity": "medium",
          "units": 24}
COVERAGE = {"files_in_diff": 200, "files_with_context": 200, "files_without_context": []}
NAMES = [f"src/m{i:03d}.py" for i in range(1, 8)]


def _diag(n=1, severity="WARNING"):
    return {"message": f"claim {n}\n\nscenario\n\n<!-- diffox:f={n:012x} -->", "severity": severity,
            "code": {"value": "lite:correctness"}, "location": {"path": "app/pay.py", "range": {"start": {"line": n}}}}


def _body(unread, lang="tr", *, findings=0, **funnel):
    """The comment a reader meets, for a review whose funnel carries `unread` (no such key at all when it is `_ABSENT`)."""
    fu = dict(FUNNEL, **funnel)
    if unread is not _ABSENT:
        fu["unread_files"] = unread
    diagnostics = [_diag(n) for n in range(1, findings + 1)]
    report = {"seconds": 70.0, "dollars": 0.5, "calls": 3, "funnel": fu, "coverage": dict(COVERAGE), "lens_failures": []}
    return comment_summary.render(report, len(diagnostics), diagnostics=diagnostics, lang=lang)


@pytest.mark.parametrize("lang", _LANGS)
def test_unread_files_change_nothing_on_the_pull_request(lang):
    for findings in (0, 2):
        said = _body(NAMES[:3], lang, findings=findings)
        assert said == _body([], lang, findings=findings) == _body(_ABSENT, lang, findings=findings), (lang, findings)
        assert not any(name in said for name in NAMES), "no file is named either"
    # POSITIVE CONTROL: the renderer reads this funnel — a pipeline that ran no agent draws another comment
    assert _body(NAMES[:3], lang, lenses_run=0, raw_candidates=0, after_corridor=0, published=0) != _body(NAMES[:3], lang)


#: The changed file whose diff is past the look's cut, beside the one the head of `pr_on_a_head` adds.
_BIG = "src/big.py"


@pytest.fixture(scope="module")
def look_funnel(tmp_path_factory) -> dict:
    """The funnel a real look review records — `review()` on an exported head with the look's own scripted model
    (`tests/look/review_fixtures.py`'s `pr_on_a_head`, `Looker`, `_config`), as the manifest holds it — over a change
    that also adds `_BIG`, one block longer than the look's cut (`look.DIFF_CHARS`), built as that file builds its own.
    Run once for the module: every test reads it, and none writes to it."""
    import dataclasses

    from diffox.look import pipeline as look
    from diffox.review import review
    from tests.look.review_fixtures import Looker, _config, _diff, pr_on_a_head

    pr = pr_on_a_head(tmp_path_factory.mktemp("look"))
    big = [f"line {i:05d} " + "x" * 78 for i in range(look.DIFF_CHARS // 90 * 6 // 5)]
    assert len(_diff(_BIG, big)) > look.DIFF_CHARS, "the block is past the cut"
    pr = dataclasses.replace(pr, diff=pr.diff + _diff(_BIG, big),
                             file_context={**pr.file_context, _BIG: "".join(f"{x}\n" for x in big)})
    return review(pr, Looker({"comments": []}), _config()).manifest.funnel


def _clean_report(funnel: dict) -> dict:
    return {"seconds": 70.0, "dollars": 0.5, "calls": 3, "funnel": funnel, "coverage": dict(COVERAGE), "lens_failures": []}


@pytest.mark.parametrize("lang", _LANGS)
def test_a_real_look_review_records_the_file_past_its_cut_and_the_comment_does_not_say_it(lang, look_funnel):
    """The producer's half and the reader's, run together: a two-file change with one file whose diff is past the look's
    cut reaches the funnel as `unread_files == [that file]`, and the comment is the comment of a review that read every
    file."""
    funnel = look_funnel
    assert funnel["unread_files"] == [_BIG], "POSITIVE CONTROL: the record names the file"
    said = comment_summary.render(_clean_report(funnel), 0, diagnostics=[], lang=lang)
    assert said == comment_summary.render(_clean_report(dict(funnel, unread_files=[])), 0, diagnostics=[], lang=lang), lang


def test_a_look_review_records_its_unread_file_and_the_console_counts_nothing(look_funnel):
    """RECORDED, AND SHOWN NOWHERE (2026-11-03: the record keeps it, and nothing says it). A review that reads in units — the look,
    which records one unit, as lite did until it was deleted — sends no prefix, so it records no `context_delivery`, and the
    console's "N of M" (`files_read`) has no answer for it; nothing else reads `unread_files`. The docstrings here once said
    the console still showed these files."""
    funnel = look_funnel
    assert funnel["unread_files"] == [_BIG], "the record names the file"
    assert "context_delivery" in funnel and funnel["context_delivery"] is None
    assert comment_summary.files_read(dict(COVERAGE), funnel) is None
    # POSITIVE CONTROL: the same coverage over a recorded delivery is counted, so the `None` is the missing delivery's
    delivered = dict(funnel, context_delivery={"files_delivered": [], "files_lost": [], "files_partial": None})
    assert comment_summary.files_read(dict(COVERAGE), delivered) == (COVERAGE["files_in_diff"], COVERAGE["files_in_diff"])


def test_a_lens_review_draws_the_same_body_whether_its_funnel_lacks_the_unit_keys_or_holds_none():
    """No `units` and no `unread_files` in the funnel — every lens review that exists — draws the same body as a funnel that
    says outright that nothing was read in units."""
    lens_funnel = {"lenses_run": 14, "raw_candidates": 4, "after_corridor": 4, "published": 4, "sensitivity": "medium"}
    for lang in _LANGS:
        bodies = []
        for funnel in (lens_funnel, dict(lens_funnel, units=None, unread_files=None)):
            report = {"seconds": 70.0, "dollars": 0.5, "calls": 3, "funnel": funnel, "coverage": dict(COVERAGE),
                      "lens_failures": []}
            bodies.append(comment_summary.render(report, 1, diagnostics=[_diag()], lang=lang))
        assert bodies[0] == bodies[1], lang
