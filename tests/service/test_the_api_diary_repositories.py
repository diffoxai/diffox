"""`GET …/diary/repositories` (`api_diary.by_repository`): Genel bakış's figures repository by repository, end to end against
the real schema and a fake GitHub, in `test_the_api_diary.py`'s world: `diary_seed`'s real merged pull requests in
`acme/web` and `acme/api`, both read in full, and `beta/site`, which holds one live change and was never read.

The claim is one set: a repository's row says what that repository's OWN scope says. So every figure is compared with the
answer the same repository gives when it is asked alone (`diary/summary`, `diary/timeline`), or with the database.
"""
from __future__ import annotations

import collections
import dataclasses
import datetime as dt

import pytest

from diffox.service import console_diary, diary, diary_access, diary_analysis, diary_store, diary_views, github
from tests.service import proto_seed
from tests.service.api_console import NOW, refused
from tests.service.test_the_api_diary import HIDDEN_TITLE, SEEDED, _change, _get, _today, _visible, world  # noqa: F401 - the fixture

pytestmark = pytest.mark.usefixtures("_database_gate")

WINDOWS = (7, 30, 90)


def _listed(the, iid: int = 21, **query) -> dict:
    answer = _get(the, f"{iid}/diary/repositories", **query)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _rows(body: dict) -> dict:
    return {row["repository"]["full_name"]: row for row in body["repositories"]}


def _count(db, iid: int, repo: str, period, *, where: str = "") -> int:
    return db.execute(
        "SELECT count(*) FROM changes WHERE installation_id = %s AND repository_id = %s AND state = 'final' "
        f"AND occurred_at >= %s AND occurred_at < %s {where}", (iid, proto_seed.repo_id(repo), period.start, period.end),
    ).fetchone()[0]


def test_each_repository_says_what_its_own_scope_s_summary_says(world):  # noqa: F811
    compared = {}
    for days in WINDOWS:
        body = _listed(world, days=str(days))
        rows = _rows(body)
        assert set(rows) == set(SEEDED) and body["quiet"] == 0, (days, list(rows))
        for name, row in rows.items():
            alone = _get(world, "21/diary/summary", days=str(days), repository=name).json()
            assert row["changes"] == alone["status"]["changes"], (days, name)
            assert row["records"]["current"] == alone["deeper"]["records"], (days, name)
            assert row["accounts"] == alone["deeper"]["accounts"], (days, name)
            assert row["fix_share"] == alone["health"]["fix_share"]["current"], (days, name)
            assert row["test_share"] == alone["health"]["test_share"]["current"], (days, name)
            assert row["releases"]["count"] == alone["status"]["releases"], (days, name)
            assert (row["records"]["previous"] is None) == (alone["health"]["fix_share"]["previous"] is None), (days, name)
            assert row["history"] == {"read": True, "since": alone["history"]["read_since"]}, (days, name)
            assert row["automatic"] == row["records"]["current"] - row["changes"], (days, name)
            compared[days, name] = row["records"]["previous"] is not None
        assert any(row["fix_share"]["whole"] and row["test_share"]["whole"] for row in rows.values()), "control: shares over something"
        assert any(row["automatic"] for row in rows.values()), "control: the seed holds automatic changes"
    assert all(compared[7, name] for name in SEEDED), "control: a previous period on record is a count"
    assert not any(compared[90, name] for name in SEEDED), "the seed reads ninety days back: the period before is not held"


def test_the_counts_are_the_database_s_own_rows_of_that_repository(world, db):  # noqa: F811
    cur, prev = diary_analysis.periods(NOW, 7, 0)
    rows = _rows(_listed(world, days="7"))
    for name in SEEDED:
        row = rows[name]
        assert row["records"] == {"current": _count(db, 21, name, cur), "previous": _count(db, 21, name, prev)}, name
        assert row["changes"] == _count(db, 21, name, cur, where="AND change_kind <> 'auto'"), name
        kinds = dict(db.execute(
            "SELECT change_kind, count(*) FROM changes WHERE installation_id = 21 AND repository_id = %s AND state = 'final' "
            "AND occurred_at >= %s AND occurred_at < %s GROUP BY change_kind", (proto_seed.repo_id(name), cur.start, cur.end)).fetchall())
        assert row["kinds"] == {**{kind: kinds.get(kind, 0) for kind in diary.CHANGE_KINDS}, "unclassified": kinds.get(None, 0)}, name
        assert sum(row["kinds"].values()) == row["records"]["current"] > 0, name
    assert rows["acme/web"]["records"]["current"] != rows["acme/api"]["records"]["current"], \
        "control: the two repositories hold different counts, so neither row is the other's or the scope's"
    assert [r["repository"]["full_name"] for r in _listed(world, days="7")["repositories"]] == sorted(
        SEEDED, key=lambda name: -rows[name]["records"]["current"]), "busiest first"


def test_a_repository_s_days_are_the_days_its_own_timeline_draws(world):  # noqa: F811
    for days in (30, 90):
        body = _listed(world, days=str(days))
        assert len(body["days"]) == days and body["days"][-1] == NOW.date().isoformat() == body["window"]["to"]
        assert body["days"][0] == body["window"]["from"]
        for name, row in _rows(body).items():
            drawn = _get(world, "21/diary/timeline", days="90", repository=name, page_size="1").json()
            first = drawn["days_drawn"]["from"]
            on = collections.Counter(dot["day"] for dot in drawn["dots"])
            assert first is not None and len(row["by_day"]) == days, (days, name)
            for day, n in zip(body["days"], row["by_day"]):
                assert n == (None if day < first else on[day]), (days, name, day)
            assert sum(n or 0 for n in row["by_day"]) == row["records"]["current"] > 0, (days, name)
            assert max(n or 0 for n in row["by_day"]) > 1, "control: a day holds more than one change"


def test_a_repository_never_read_says_what_the_diary_holds_of_it_and_compares_nothing(world):  # noqa: F811
    body = _listed(world, 22, days="30")
    row, = body["repositories"]
    assert row["repository"] == {"repository_id": proto_seed.repo_id("beta/site"), "full_name": "beta/site"}
    assert row["records"] == {"current": 1, "previous": None} and row["changes"] == 1 and row["accounts"] == 1
    assert row["history"] == {"read": False, "since": None}
    assert row["fix_share"] == {"part": 0, "whole": 1} and row["releases"] == {"count": 0, "newest": None}
    landed = (NOW - dt.timedelta(hours=3)).date().isoformat()
    at = body["days"].index(landed)
    assert at > 0 and row["by_day"] == [None] * at + [1] + [0] * (len(body["days"]) - at - 1), \
        "a day before the first change the diary holds of an unread repository is not a day with none"
    assert body["total"] == {"records": {"current": 1, "previous": None}, "automatic": 0, "changes": 1, "accounts": 1}
    assert body["quiet"] == 0 and HIDDEN_TITLE not in str(body) and "beta/secret" not in str(body)


def test_a_repository_with_nothing_to_say_is_counted_and_one_that_went_quiet_is_listed(world, db):  # noqa: F811
    assert _listed(world, days="7")["quiet"] == 0, "control"
    world.github.repository(21, proto_seed.repo_id("acme/docs"), "acme/docs")
    diary_access._CACHE.clear()
    body = _listed(world, days="7")
    assert body["quiet"] == 1 and "acme/docs" in body["repositories_offered"] and "acme/docs" not in _rows(body)
    _change(db, 21, "acme/docs", title="ten days ago", ago=dt.timedelta(days=10), n=0xD1)
    body = _listed(world, days="7")
    quiet = _rows(body)["acme/docs"]
    assert body["quiet"] == 0 and quiet["records"] == {"current": 0, "previous": None}, \
        "its one change is the period before's, which the diary does not hold of an unread repository: listed, and no count"
    assert quiet["by_day"] == [None] * 7 and quiet["fix_share"] == {"part": 0, "whole": 0}
    assert [r["repository"]["full_name"] for r in body["repositories"]][-1] == "acme/docs" and len(body["repositories"]) == 3, \
        "the busiest first, so the one with none is last"
    assert body["total"]["records"]["previous"] is None, "one repository in scope is unread: the scope compares nothing"


def test_a_repository_names_its_newest_release_of_the_period_and_one_with_only_a_release_is_listed(world, db):  # noqa: F811
    cur = diary_analysis.periods(NOW, 90, 0)[0]
    body = _listed(world, days="90")
    counts = []
    for name, row in _rows(body).items():
        held = db.execute(
            "SELECT tag, released_at FROM releases WHERE installation_id = 21 AND repository_id = %s AND released_at >= %s "
            "AND released_at < %s ORDER BY released_at DESC, release_id DESC", (proto_seed.repo_id(name), cur.start, cur.end)).fetchall()
        counts.append(len(held))
        assert row["releases"] == {"count": len(held), "newest": None if not held else {
            "tag": held[0][0], "at": held[0][1].strftime("%Y-%m-%dT%H:%M:%SZ")}}, name
    assert max(counts) > 1, "control: a repository shipped more than once, so the newest is not the only one"
    world.github.repository(21, proto_seed.repo_id("acme/docs"), "acme/docs")
    diary_access._CACHE.clear()
    assert _listed(world, days="90")["quiet"] == 1, "control: with nothing, it is counted and not listed"
    diary_store.write_release(db, installation_id=21, repository_id=proto_seed.repo_id("acme/docs"), sha="d" * 40,
                              released_at=NOW - dt.timedelta(days=2), tag="v9.9")
    shipped = _listed(world, days="90")
    row = _rows(shipped)["acme/docs"]
    assert shipped["quiet"] == 0 and row["records"] == {"current": 0, "previous": None}
    assert row["releases"] == {"count": 1, "newest": {"tag": "v9.9", "at": "2026-12-04T12:00:00Z"}}
    assert sum(r["releases"]["count"] for r in shipped["repositories"]) == _get(
        world, "21/diary/summary", days="90").json()["status"]["releases"], "every release the summary counts is on a row"


def test_a_change_not_classified_yet_is_counted_under_no_kind(world, db):  # noqa: F811
    db.execute("UPDATE changes SET change_kind = NULL WHERE installation_id = 22 AND repository_id = %s",
               (proto_seed.repo_id("beta/site"),))
    row, = _listed(world, 22, days="30")["repositories"]
    assert row["kinds"] == {**dict.fromkeys(diary.CHANGE_KINDS, 0), "unclassified": 1}
    assert row["records"]["current"] == 1 and row["changes"] == 1 and row["automatic"] == 0, \
        "a person's change that is not classified yet is still theirs"
    assert row["fix_share"] == {"part": 0, "whole": 0}, "and is in neither number of the share (`diary_analysis.fix_share`)"


def test_the_total_is_the_scope_s_own_summary_and_compares_only_a_scope_held_whole(world, db):  # noqa: F811
    for days in WINDOWS:
        body = _listed(world, days=str(days))
        whole = _get(world, "21/diary/summary", days=str(days)).json()
        total = body["total"]
        assert total["records"]["current"] == whole["deeper"]["records"] == sum(
            r["records"]["current"] for r in body["repositories"]), days
        assert total["changes"] == whole["status"]["changes"] and total["accounts"] == whole["deeper"]["accounts"], days
        assert total["automatic"] == total["records"]["current"] - total["changes"] > 0, days
    cur, prev = diary_analysis.periods(NOW, 7, 0)
    week = _listed(world, days="7")["total"]["records"]
    assert week["previous"] == sum(_count(db, 21, name, prev) for name in SEEDED) > 0
    assert _listed(world, days="90")["total"]["records"]["previous"] is None


def test_asked_of_one_repository_it_answers_that_row_and_nothing_else(world):  # noqa: F811
    whole = _listed(world, days="30")
    one = _listed(world, days="30", repository="acme/api")
    assert one["repository"] == {"repository_id": proto_seed.repo_id("acme/api"), "full_name": "acme/api"}
    assert one["repositories"] == [_rows(whole)["acme/api"]], "the row of the read of several IS the row of the read of one"
    assert one["quiet"] == 0 and one["total"]["records"] == one["repositories"][0]["records"]
    assert one["total"]["records"]["current"] < whole["total"]["records"]["current"], "control: the other repository holds some"
    refused(_get(world, "21/diary/repositories", days="14"), 400, "invalid_window")
    refused(_get(world, "21/diary/repositories", repository="acme/nope"), 400, "validation_failed")
    refused(_get(world, "21/diary/repositories", repository="acme/infra"), 400, "validation_failed")
    refused(_get(world, "23/diary/repositories"), 404, "not_found")


def test_a_reader_is_told_only_of_the_repositories_github_shows_them(world):  # noqa: F811
    for iid in (21, 22):
        text = _get(world, f"{iid}/diary/repositories", days="7").text
        assert HIDDEN_TITLE not in text and "acme/infra" not in text and "beta/secret" not in text, iid
    before = _listed(world, days="7")["total"]["records"]["current"]
    world.github.reachable[21].append(world.github.app_repositories[21][2])
    diary_access._CACHE.clear()
    shown = _listed(world, days="7")
    assert _rows(shown)["acme/infra"]["records"]["current"] == 1 and shown["total"]["records"]["current"] == before + 1, \
        "control: once GitHub shows it, the same repository is listed and counted"


def test_a_list_github_did_not_give_is_said_and_nothing_is_listed(world):  # noqa: F811
    world.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    body = _get(world, "21/diary/repositories").json()
    assert body["state"] == "unreadable" and body["scope"]["state"] == "unreadable"
    assert all(body[key] is None for key in ("window", "rows", "days", "repositories", "quiet", "total")), body
    world.github.listing_refusal = None
    diary_access._CACHE.clear()
    assert _listed(world)["repositories"], "control"


def test_a_read_that_stops_at_its_bound_compares_for_none_and_draws_no_day_it_may_have_lost(world, db, monkeypatch):  # noqa: F811
    """THE READ LOSES ITS OLDEST ROWS WHICHEVER REPOSITORY THEY WERE OF, so the one moment it stopped at bounds every repository's
    days: a repository whose own oldest loaded row is newer than that moment still draws the days between, as days with none."""
    whole = _listed(world, days="7")
    assert whole["rows"]["cut"] is False and all(r["records"]["previous"] is not None for r in whole["repositories"])
    # A THIRD REPOSITORY WHOSE ONE CHANGE IS IN THE PERIOD AND OLDER THAN WHERE THE CUT READ WILL STOP: the row the cut loses.
    # AND A FOURTH, NEVER READ, WHOSE ONE CHANGE IS TWO HOURS OLD (`acme/infra`, shown to the person from here on): the cut
    # read still loads it, and the diary holds nothing of it before that change.
    # AND A FIFTH, NEVER READ, THAT ONLY SHIPPED: listed for its release, with no change for a day to begin at.
    world.github.repository(21, proto_seed.repo_id("acme/docs"), "acme/docs")
    world.github.repository(21, proto_seed.repo_id("acme/mobile"), "acme/mobile")
    world.github.reachable[21].append(world.github.app_repositories[21][2])
    diary_access._CACHE.clear()
    _change(db, 21, "acme/docs", title="five days ago", ago=dt.timedelta(days=5), n=0xD5)
    diary_store.write_release(db, installation_id=21, repository_id=proto_seed.repo_id("acme/mobile"), sha="e" * 40,
                              released_at=NOW - dt.timedelta(days=1), tag="v9.9")
    seen = _listed(world, days="7")
    assert _rows(seen)["acme/docs"]["records"]["current"] == 1 and seen["quiet"] == 0, "control: the whole read lists it"
    unread = [None] * 6 + [1]
    assert _rows(seen)["acme/infra"]["by_day"] == unread, "control: unread, it begins at the first change the diary holds of it"
    ids = [proto_seed.repo_id(n) for n in (*SEEDED, "acme/infra")]
    kept, = db.execute(
        "SELECT count(*) FROM changes WHERE installation_id = 21 AND repository_id = ANY(%s) AND state = 'final' "
        "AND occurred_at >= %s", (ids, NOW - dt.timedelta(days=3))).fetchone()
    oldest = db.execute(
        "SELECT occurred_at FROM changes WHERE installation_id = 21 AND repository_id = ANY(%s) AND state = 'final' "
        "ORDER BY occurred_at DESC, change_id DESC LIMIT 1 OFFSET %s", (ids, kept - 1)).fetchone()[0]
    lost_day = oldest.date().isoformat()
    monkeypatch.setattr(diary_views, "READ_MOST", kept)
    cut = _listed(world, days="7")
    assert cut["rows"] == {"read": kept, "most": kept, "cut": True} and set(_rows(cut)) == {*SEEDED, "acme/infra", "acme/mobile"}
    assert cut["total"]["records"]["previous"] is None
    assert cut["quiet"] is None, \
        "`acme/docs` has no row loaded because its row was the one lost: nobody counted the repositories with nothing"
    assert cut["days"][0] < lost_day < cut["days"][-1], "control: the read stopped inside the period, with days on both sides"
    read = [_rows(cut)[name] for name in SEEDED]
    for row in cut["repositories"]:
        assert row["records"]["previous"] is None, row["repository"]
    for row in read:
        for day, n in zip(cut["days"], row["by_day"]):
            assert (n is None) == (day <= lost_day), (row["repository"], day, n, lost_day)
    after = [n for r in read for day, n in zip(cut["days"], r["by_day"]) if day > lost_day]
    assert 0 in after and any(after), "control: after the bound a day with no change is 0, beside days that hold some"
    # THE UNREAD REPOSITORY IS BOUNDED BY BOTH: the cut, and its own first change. The days between the two are days the diary
    # holds nothing of, as its own answer says them, and never days with no change.
    assert _rows(cut)["acme/infra"]["by_day"] == unread, "the cut alone would draw the days after it as 0"
    assert _listed(world, days="7", repository="acme/infra")["repositories"][0]["by_day"] == unread, "its own answer, under the same bound"
    assert _rows(cut)["acme/mobile"]["by_day"] == [None] * 7, "no change of it is held: no day begins, under either bound"
    own_first = {r["repository"]["full_name"]: next(day for day, n in zip(cut["days"], r["by_day"]) if n) for r in read}
    assert any(cut["days"][cut["days"].index(lost_day) + 1] < first for first in own_first.values()), \
        "control: one repository's own oldest loaded change is days past the bound, and the days between are still drawn"
    assert any(n is not None for r in whole["repositories"] for day, n in zip(whole["days"], r["by_day"]) if day <= lost_day), \
        "control: the whole read draws the days this one lost"


def _zoned(db, repo: str, *, at: dt.datetime, offset: int, n: int) -> None:
    """One merged pull request of `beta`'s whose author's clock read `offset` minutes from UTC."""
    diary_store.write_change(db, diary_store.Change(
        installation_id=22, repository_id=proto_seed.repo_id(repo), repo=repo, sha=f"{n:040x}", branch="main", kind="pr",
        state="final", source="live", pr_number=n, pending_pr=None, title="zoned", author_login="someone", author_name=None,
        author_is_bot=False, merged_by_login=None, occurred_at=at, utc_offset=offset, files_changed=1, additions=3,
        deletions=1, paths=("src/app.py",), change_kind="feat", review_id=None))


def test_every_row_is_counted_in_the_answer_s_one_zone_and_each_answer_says_its_own(world, db):  # noqa: F811
    """THE WORKING ZONE IS LEARNED OVER THE ROWS A READ HOLDS (`diary_analysis.working_offset`), so a repository asked alone may
    be read in another zone than the scope it is a row of. The rows of one answer stand on ONE calendar, the answer's; a
    repository's own answer says its own zone, and where the two are one zone the row is the same row."""
    world.github.repository(22, proto_seed.repo_id("beta/docs"), "beta/docs")
    diary_access._CACHE.clear()
    late = NOW - dt.timedelta(hours=13, minutes=30)   # 22:30 UTC the day before: the next day at +03:00, the same day at -08:00
    for n in (1, 2, 3):
        _zoned(db, "beta/site", at=late, offset=180, n=0xE0 + n)
    _zoned(db, "beta/docs", at=late, offset=-480, n=0xE9)
    today, yesterday = NOW.date().isoformat(), (NOW.date() - dt.timedelta(days=1)).isoformat()
    both = _listed(world, 22, days="30")
    assert both["window"]["utc_offset_minutes"] == 180 and both["days"][-2:] == [yesterday, today] and len(both["days"]) == 30
    rows = _rows(both)
    assert rows["beta/site"]["by_day"][-2:] == [None, 4], "three at 01:30 of today in the answer's zone, and the live one"
    assert rows["beta/docs"]["by_day"][-2:] == [None, 1], "counted on the answer's calendar, not on its author's"
    assert sum(r["records"]["current"] for r in both["repositories"]) == both["total"]["records"]["current"] == 5
    site = _listed(world, 22, days="30", repository="beta/site")
    assert site["window"]["utc_offset_minutes"] == 180 and site["repositories"] == [rows["beta/site"]], \
        "its own zone is the scope's: asked alone it is the same row"
    docs = _listed(world, 22, days="30", repository="beta/docs")
    assert docs["window"]["utc_offset_minutes"] == -480, "its own zone is another, and its own answer says so"
    assert docs["days"][-2:] == [yesterday, today] and docs["repositories"][0]["by_day"][-2:] == [1, 0], \
        "the same change is yesterday's on its own calendar"
    alone = _get(world, "22/diary/summary", days="30", repository="beta/docs").json()
    assert alone["window"] == docs["window"] and alone["deeper"]["records"] == docs["repositories"][0]["records"]["current"] == 1


def test_a_coverage_that_did_not_measure_the_starts_is_refused_not_read_as_nothing_read(world, db):  # noqa: F811
    """`Coverage.starts` is `None` where nobody measured it (a `Coverage` built by hand): that is not "no repository is read",
    which is `()` and answers every row as unread. Read as that, the answer would be wrong with no sign."""
    got = _today(db, 21, SEEDED, tab="overview", days=7)
    measured = console_diary.by_repository(got)
    assert all(of.read_since is not None and of.previous is not None for of in measured.listed) and measured.listed, "control"
    with pytest.raises(ValueError, match="starts"):
        console_diary.by_repository(dataclasses.replace(got, coverage=got.coverage._replace(starts=None)))
    nobody = console_diary.by_repository(dataclasses.replace(got, coverage=got.coverage._replace(starts=())))
    assert all(of.read_since is None and of.previous is None for of in nobody.listed), "measured, and none is read"


def test_coverage_says_where_each_read_repository_begins(world, db):  # noqa: F811
    scope = diary_views.scope_of(_visible(*SEEDED), "")
    cover = diary_views.coverage(db, 21, scope)
    since = dict(db.execute("SELECT repository_id, since FROM diary_backfills WHERE installation_id = 21 AND state = 'done'").fetchall())
    assert cover.starts == tuple((i, since[i]) for i in cover.read) and len(cover.starts) == len(SEEDED)
    assert cover.read_since == max(start for _id, start in cover.starts)
    unread = diary_views.coverage(db, 22, diary_views.scope_of(_visible("beta/site"), ""))
    assert unread.starts == () and unread.read == (), "read by nobody is an empty set, said"
    assert diary_views.coverage(db, 21, diary_views.scope_of(_visible(), "")).starts == ()
