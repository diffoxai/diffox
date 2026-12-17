"""Zaman çizelgesi, the diary's records page (repo diary P3, Task 5; spec §6.3).

The filters the page lists its rows through, on rows built by hand, and the one page test: the timeline draws only the
repositories its viewer reaches, on the prototype world's acme.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from diffox.service import console_diary_parts as parts, console_timeline as tl, diary, diary_analysis
from diffox.service.diary_analysis import Filters, matches
from tests.service.test_the_repo_overview import _got, _row

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)


def _timeline_got(rows, *, releases=(), days: int = 30, ask=None, facts=None, repos=("o/r",), cut: bool = False):
    """A `Read` of the timeline tab built by hand: the span, and the first day it draws."""
    base = _got(rows, days=days, repos=repos, facts=facts)
    span = diary_analysis.periods(NOW, diary.BACKFILL_DAYS, 0)[0]
    return replace(base, tab="timeline", ask=ask or parts.Ask(days=days), cur=span, prev=None, compared=False, cut=cut,
                   releases=tuple(releases), facts=facts,
                   first_day=diary_analysis.day_of(span.end - timedelta(microseconds=1), 0) - timedelta(days=diary.BACKFILL_DAYS - 1))


# --- search -------------------------------------------------------------------------------------------------------------


def _typed(**kw):
    values = dict(sha="abcdef0123456789" * 2 + "abcdef01", title="Invoice export", pr_number=123,
                  paths=("guide/100%_done.md",), author_login="dev")
    values.update(kw)
    return _row(**values)


@pytest.mark.parametrize("q", ["#{pr}", "{pr}", "{sha7}", "{sha4}", "İNVOİCE", "invoıce", "100%_done", "DEV"])
def test_search_matches_what_a_person_means(q):
    row = _typed()
    word = q.format(pr=row.pr_number, sha7=row.sha[:7], sha4=row.sha[:4])
    other = _typed(sha="1234567890" * 4, title="Something else", pr_number=9, paths=("src/x.py",), author_login="ops")
    assert matches(row, Filters(q=word)) and not matches(other, Filters(q=word)), word


@pytest.mark.parametrize("q", ["#124", "abc", "100x_done", "100%xdone", "zzz"])
def test_search_does_not_match_what_a_person_did_not_mean(q):
    assert not matches(_typed(), Filters(q=q)), "% and _ are characters, three hex digits are no sha, a number is the whole number"


def test_a_search_reads_the_summary_the_title_the_areas_and_the_account():
    row = _typed(summary="Teach it to round", areas=("billing",), author_login=None, author_name="Ada Lovelace")
    for word in ("round", "export", "billing", "lovelace"):
        assert matches(row, Filters(q=word)), word


def test_a_rule_filter_ignores_automatic_rows_and_a_path_filter_matches_whole():
    human = _row(paths=("db/schema.sql",), change_kind="feat")
    auto = _row(paths=("db/schema.sql",), change_kind="auto", author_login="renovate[bot]", author_is_bot=True)
    assert matches(human, Filters(rule="schema")) and not matches(auto, Filters(rule="schema"))
    assert matches(auto, Filters()), "control: with no rule an automatic row passes, so it is the rule that leaves it out"
    exact, bak, nested = (_row(paths=(p,)) for p in ("src/a.py", "src/a.py.bak", "lib/src/a.py"))
    f = Filters(rule="hotspot", path="src/a.py")
    assert matches(exact, f) and not matches(bak, f) and not matches(nested, f)
    assert not matches(exact, Filters(rule="hotspot")), "a hotspot without a file lists nothing"
    tested = _row(paths=("src/a.py", "tests/test_a.py"))
    docs = _row(paths=("readme.md",))
    assert matches(exact, Filters(rule="untested")) and not matches(tested, Filters(rule="untested"))
    assert not matches(docs, Filters(rule="untested")) and not matches(auto, Filters(rule="untested"))
    shown = _row(sha="c" * 40)
    marked = Filters(rule="critical", critical=frozenset({diary_analysis.change_key(shown)}))
    assert matches(shown, marked) and not matches(exact, Filters(rule="critical"))
    assert not matches(replace(shown, repository_id=shown.repository_id + 1), marked), \
        "the same sha in another repository is another change: a fork beside its source shares every sha"


def test_each_filter_narrows_and_unclassified_rows_have_no_kind():
    a = _row(change_kind="fix", author_login="ada", areas=("billing",))
    b = _row(change_kind=None, author_login="bob", areas=None)
    assert [matches(r, Filters(kinds=frozenset({"fix"}))) for r in (a, b)] == [True, False]
    assert [matches(r, Filters(who="ADA")) for r in (a, b)] == [True, False]
    assert [matches(r, Filters(area="billing")) for r in (a, b)] == [True, False]
    assert [matches(r, Filters()) for r in (a, b)] == [True, True]


def test_an_area_filter_leaves_automatic_rows_out_as_the_areas_ranking_does():
    human = _row(areas=("docs",), change_kind="docs")
    auto = _row(areas=("docs",), change_kind="auto", author_login="renovate[bot]", author_is_bot=True)
    assert matches(human, Filters(area="docs")) and not matches(auto, Filters(area="docs"))
    assert matches(auto, Filters()) and matches(auto, Filters(who="renovate[bot]")), \
        "control: it is the area that leaves an automatic row out; no other filter does"


def test_every_address_lists_the_period_it_names_filtered_or_not():
    rows = [_row(occurred_at=NOW - timedelta(days=d), author_login="ada", change_kind="fix", areas=("billing",),
                 pr_number=d + 1, title=f"invoice {d}") for d in (1, 5, 20, 60)]
    base = _timeline_got(rows, days=7)

    def listed(days: int = 7, **ask) -> int:
        return len(tl.filtered(replace(base, ask=parts.Ask(days=days, **ask)), parts.Ask(days=days, **ask)))

    assert listed(days=90) == 4, "control: the span holds four, and an address that names it lists them"
    assert listed(days=30) == 3 and listed(days=7) == 2, "no filter: the period the address names, not the span"
    for one in ({"who": "ada"}, {"area": "billing"}, {"kinds": frozenset({"fix"})}, {"q": "invoice"}):
        assert listed(**one) == 2, one                                      # the 1 and 5 days old: the seven days named


# --- lanes and notes ----------------------------------------------------------------------------------------------------


def test_lanes_go_busiest_first_ties_by_login_and_fold_the_rest():
    rows = [_row(author_login=n, occurred_at=NOW - timedelta(hours=i)) for i, n in enumerate(
        ["zed"] * 3 + ["ada"] * 3 + ["bob"] * 2 + [f"u{k}" for k in range(8)])]
    out = diary_analysis.lanes(rows)
    assert [lane.who for lane in out] == ["ada", "zed", "bob", "u0", "u1", "u2", None]
    folded = out[-1]
    assert len(folded.rows) == 5 and [r.occurred_at for r in folded.rows] == sorted((r.occurred_at for r in folded.rows), reverse=True)
    assert sum(len(lane.rows) for lane in out) == len(rows)
    assert [lane.who for lane in diary_analysis.lanes(rows[:6])] == ["ada", "zed"], "control: few accounts fold nothing"
    assert [lane.who for lane in diary_analysis.lanes(rows, most=2)][-1] is None


def test_recorded_from_bounds_a_cut_read_by_its_oldest_row_even_with_no_backfill_start():
    """The bound of a cut read is the oldest loaded row plus a tick, whether or not the diary knows where it begins; with no
    row there is none to give, and a read that was not cut gives the diary's own start (or none)."""
    rows = [_row(pr_number=1, occurred_at=NOW - timedelta(days=1)), _row(pr_number=2, occurred_at=NOW - timedelta(days=2))]
    base = _timeline_got(rows, cut=True)
    unknown = base.coverage._replace(since=None)
    assert parts.recorded_from(replace(base, coverage=unknown)) == rows[-1].occurred_at + timedelta(microseconds=1)
    assert parts.recorded_from(replace(base, coverage=unknown, rows=())) is None
    assert parts.recorded_from(replace(base, coverage=unknown, cut=False)) is None
    assert parts.recorded_from(base) == max(base.coverage.since, rows[-1].occurred_at + timedelta(microseconds=1))
    assert parts.recorded_from(replace(base, cut=False)) == base.coverage.since
