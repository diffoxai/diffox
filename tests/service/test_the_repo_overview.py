"""The repository's diary's first page, Özet — "Genel bakış" until the design of 2026-11-14 (repo diary P3, Task 4; spec
§6.1–§6.2, E4), read at its own address, `?tab=overview`.

WHAT IS LEFT HERE IS PURE: the address the page reads and the links it builds, the repository select that offers only the
viewer's own list, and the rules that keep the page from claiming what it has not read. What a viewer reaches is swept page
by page in `test_the_depo_pages_show_only_what_the_viewer_reaches.py`, and a failed read of the visible list is
`console_diary.read`'s one answer for every tab (held on the timeline, `test_the_timeline.py`).

The helpers below the imports are shared: the timeline, Analiz, the change page and the viewer sweep read the seeded
diary and build a `Read` through them.
"""
from __future__ import annotations

import itertools
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from diffox.service import (console_diary_parts as parts, diary_analysis, diary_views)
from diffox.service.diary_access import Repo, Visible
from diffox.service.diary_analysis import ReviewFacts, Row
from tests.service import proto_seed
from tests.service.proto_seed import ACME
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)


def _visible(names) -> Visible:
    repos = tuple(sorted((Repo(proto_seed.repo_id(n), n, "main") for n in names), key=lambda r: (r.full_name.casefold(), r.id)))
    return Visible(frozenset(r.id for r in repos), False, repos)


def analysis_over_seed(proto, *, days: int, repo: str = ""):
    """The same functions the page calls, over `diary_views.read_rows` of acme's seeded diary."""
    scope = diary_views.scope_of(_visible(proto_seed.REPOSITORIES[ACME]), repo)
    now = proto.cast.now
    rows, _cut = diary_views.read_rows(proto.db, ACME, scope, since=now - timedelta(days=400), until=now + timedelta(days=2),
                                       most=diary_views.READ_MOST)
    offset = diary_analysis.working_offset(rows)
    cur, prev = diary_analysis.periods(now, days, offset)
    inside = diary_analysis.within(rows, cur)
    return SimpleNamespace(rows=rows, cur=cur, prev=prev, offset=offset, inside=inside,
                           real=[r for r in inside if not diary_analysis.automatic(r)])


def test_a_week_starting_at_the_oldest_loaded_row_of_a_cut_read_is_not_on_record():
    """A row lost to the cut could tie with the oldest one loaded, so a week that STARTS at it may have lost rows too."""
    base = _got([])
    week = diary_analysis.weekly([], NOW, 0, covered=NOW - timedelta(days=200))[-3]        # a whole week, long on record
    row = _row(occurred_at=week.start, pr_number=1)

    def held(got) -> list:
        return [w.start for w in diary_analysis.weekly(got.rows, NOW, 0, covered=parts.health_from(got))
                if w.share is not None]

    whole = replace(base, rows=(row,))
    assert week.start in held(whole), "control: an uncut read holds the week that starts at its oldest row"
    assert week.start not in held(replace(whole, cut=True))


def _row(**kw) -> Row:
    values = dict(repository_id=1, repo="o/r", sha=f"{next(_SHAS):040x}", kind="pr", pr_number=None, title="t", summary=None,
                  author_login="dev", author_name=None, author_is_bot=False, occurred_at=NOW - timedelta(days=1),
                  utc_offset=0, files_changed=1, additions=1, deletions=1, paths=("src/a.py",), areas=None,
                  change_kind="other", review_id=None, posted=None)
    values.update(kw)
    return Row(**values)


_SHAS = itertools.count(1)


def _got(rows, *, facts=None, compared=True, status="allowed", repos=("o/r",), days=30, one=None) -> parts.Read:
    repo_list = tuple(Repo(i + 1, n, "main") for i, n in enumerate(repos))
    scope = diary_views.Scope(repo_list, one, False)
    cur, prev = diary_analysis.periods(NOW, days, 0)
    return parts.Read(
        tab="overview", ask=parts.Ask(days=days), now=NOW, status=status, visible=Visible(frozenset(r.id for r in repo_list),
        False, repo_list), scope=scope, rows=tuple(rows), offset=0, cur=cur, prev=prev, compared=compared, releases=(),
        facts=facts or ReviewFacts((), 0, 0, None, None, 0),
        coverage=diary_views.Coverage(NOW - timedelta(days=90), False, 0, False, (), tuple(r.id for r in repo_list),
                                      NOW - timedelta(days=90)))


# --- the pieces -------------------------------------------------------------------------------------------------------


def test_an_address_drops_what_it_cannot_understand_and_says_so():
    ask = parts.Ask.of({"kind": "fix,bogus", "rule": "nope", "day": "2026-13-40", "page": "-4", "q": " \x00#12 "},
                       days=30, view="")
    assert ask.kinds == frozenset({"fix"}) and ask.rule == "" and ask.day is None and ask.page == 1 and ask.q == "#12"
    assert ask.dropped is True
    for alone in ({"kind": "bogus"}, {"rule": "nope"}, {"day": "2026-13-40"}):       # each one, by itself, is said
        assert parts.Ask.of(alone, days=30, view="").dropped is True, alone
    clean = parts.Ask.of({"kind": "fix", "rule": "schema", "day": "2026-11-01", "all": "1", "page": "3"}, days=7, view="people")
    assert (clean.dropped, clean.rule, clean.all, clean.page, str(clean.day)) == (False, "schema", True, 3, "2026-11-01")
    assert parts.Ask.of({}, days=30, view="") == parts.Ask(days=30)
