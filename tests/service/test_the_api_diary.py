"""The API's repository diary (`api_diary`): Genel bakış and Analiz's five views, end to end against the real schema and a
fake GitHub (`tests/service/api_console.py`), read through today's own `console_diary.read`.

The person administers `acme` (21), its owner, and is a member of `beta` (22). `acme`'s diary is `diary_seed`'s real merged
pull requests in `acme/web` and `acme/api`, both read in full; `acme/infra` holds one change GitHub does not show the person.
`beta/site` holds one live change and was never read; `beta/secret`, hidden from the person, holds one.
"""
from __future__ import annotations

import dataclasses
import datetime as dt

import pytest

from diffox.service import (api_diary, console_diary, console_diary_parts as parts, console_insights, diary_access,
                            diary_analysis, diary_store, diary_views, github, records)
from diffox.service.diary_access import Repo, Visible
from diffox.service.diary_analysis import ReviewFacts, Share
from tests.service import diary_seed, proto_seed
from tests.service.api_console import NOW, Console, refused
from tests.service.test_the_api_reviews import _finding as _review_finding
from tests.service.test_the_api_reviews import _review

pytestmark = pytest.mark.usefixtures("_database_gate")

SEEDED = ("acme/web", "acme/api")
HIDDEN_TITLE = "hidden-2b7e-change"
KEPT = "kept-off-the-pull-request-5d1c"
VIEWS = ("health", "files", "people", "areas", "hours")


def _change(db, iid: int, repo: str, *, title: str, ago: dt.timedelta, n: int, review_id=None) -> str:
    """One merged pull request, written by the recorder's own writer; its sha."""
    diary_store.write_change(db, diary_store.Change(
        installation_id=iid, repository_id=proto_seed.repo_id(repo), repo=repo, sha=f"{n:040x}", branch="main", kind="pr",
        state="final", source="live", pr_number=n, pending_pr=None, title=title, author_login="someone", author_name=None,
        author_is_bot=False, merged_by_login=None, occurred_at=NOW - ago, utc_offset=None, files_changed=1, additions=3,
        deletions=1, paths=("src/app.py",), change_kind="feat", review_id=review_id))
    return f"{n:040x}"


@pytest.fixture
def world(db):
    the = Console(db)
    the.github.install(21, "acme", role="admin")
    the.github.install(22, "beta", role="member")
    for iid, login in ((21, "acme"), (22, "beta")):
        db.execute("INSERT INTO installations (installation_id, account_login, status, installed_at) "
                   "VALUES (%s, %s, 'allowed', now() - interval '60 days')", (iid, login))
    for iid, repo, person in ((21, "acme/api", True), (21, "acme/web", True), (21, "acme/infra", False),
                              (22, "beta/site", True), (22, "beta/secret", False)):
        the.github.repository(iid, proto_seed.repo_id(repo), repo, person=person)
    diary_seed.seed(db, installation_id=21, repos=[(proto_seed.repo_id(n), n) for n in SEEDED], now=NOW)
    _change(db, 21, "acme/infra", title=HIDDEN_TITLE, ago=dt.timedelta(hours=2), n=0xA1)
    _change(db, 22, "beta/site", title="a live change", ago=dt.timedelta(hours=3), n=0xB1)
    _change(db, 22, "beta/secret", title=HIDDEN_TITLE, ago=dt.timedelta(hours=3), n=0xB2)
    the.token = the.tokens()["access_token"]
    return the


def _get(the: Console, where: str, /, **query):
    return the.get(f"/api/v1/installations/{where}", headers={"Authorization": f"Bearer {the.token}"}, params=query)


def _visible(*names: str) -> Visible:
    repos = tuple(sorted((Repo(proto_seed.repo_id(n), n, "main") for n in names), key=lambda r: (r.full_name.casefold(), r.id)))
    return Visible(frozenset(r.id for r in repos), False, repos)


def _today(db, iid: int, names: tuple, *, tab: str, days: int, view: str = "", repo: str = "", asked=None) -> parts.Read:
    """Today's console's `Read` of the same account, period and repositories."""
    return console_diary.read(db, installation_id=iid, tab=tab, ask=parts.Ask(days=days, repo=repo, view=view),
                              visible=_visible(*names), status="allowed", now=NOW, request_backfill=asked)


def _backfills(db, iid: int) -> int:
    return db.execute("SELECT count(*) FROM diary_backfills WHERE installation_id = %s", (iid,)).fetchone()[0]


# ---- Genel bakış -----------------------------------------------------------------------------------------------------


def test_the_summary_counts_what_the_diary_holds_for_the_period(world, db):
    answer = _get(world, "21/diary/summary", days="30")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["state"] == "ok" and body["scope"] == {"kind": "visible", "state": "ok"}
    assert body["repositories_offered"] == ["acme/api", "acme/web"] and body["repository"] is None
    cur = diary_analysis.periods(NOW, 30, 0)[0]
    assert body["window"] == {"days": 30, "from": (NOW.date() - dt.timedelta(days=29)).isoformat(),
                              "to": NOW.date().isoformat(), "utc_offset_minutes": 0}
    ids = [proto_seed.repo_id(n) for n in SEEDED]
    changes, = db.execute(
        "SELECT count(*) FROM changes WHERE installation_id = 21 AND repository_id = ANY(%s) AND state = 'final' "
        "AND change_kind <> 'auto' AND occurred_at >= %s AND occurred_at < %s", (ids, cur.start, cur.end)).fetchone()
    releases, = db.execute(
        "SELECT count(*) FROM releases WHERE installation_id = 21 AND repository_id = ANY(%s) AND released_at >= %s "
        "AND released_at < %s", (ids, cur.start, cur.end)).fetchone()
    assert changes > 0 and body["status"]["changes"] == changes, (changes, body["status"])
    assert body["status"]["releases"] == releases
    assert body["history"]["read"] == [{"repository_id": proto_seed.repo_id(n), "full_name": n} for n in ("acme/api", "acme/web")]
    assert body["history"]["never_read"] == [] and body["history"]["reading"] is False
    assert body["history"]["recorded"] is None and body["backfill"] == {"suggested": None}
    # THE READ IS THE LONGER OF TWO PERIODS AND SAĞLIK'S WEEKS, two days' margin each way (`console_diary._rows_of`).
    span = max(2 * 30, 7 * diary_analysis.HEALTH_WEEKS) + 2
    held, = db.execute(
        "SELECT count(*) FROM changes WHERE installation_id = 21 AND repository_id = ANY(%s) AND state = 'final' "
        "AND occurred_at >= %s AND occurred_at < %s", (ids, NOW - dt.timedelta(days=span), NOW + dt.timedelta(days=2))).fetchone()
    assert body["rows"] == {"read": held, "most": diary_views.READ_MOST, "cut": False}


def test_the_summary_answers_today_s_page_s_decisions(world, db):
    body = _get(world, "21/diary/summary", days="90").json()
    seen = console_diary.overview(_today(db, 21, ("acme/api", "acme/web"), tab="overview", days=90))
    assert seen.items and seen.highlights and seen.hots, "the fixture has something in each section"
    assert [(i["rule"], i["severity"], i["changes"]["count"]) for i in body["attention"]] == [
        (i.rule, i.severity, len(i.evidence)) for i in seen.items]
    assert body["status"]["needs_attention"] == seen.needs
    assert [c["sha"] for c in body["highlights"]] == [r.sha for r in seen.highlights]
    assert [(h["path"], h["changes"], h["fixes"]) for h in body["risky_files"]] == [(h.path, h.changes, h.fixes) for h in seen.hots]
    assert body["deeper"]["records"] == seen.deeper.records and body["deeper"]["accounts"] == seen.deeper.accounts
    assert body["deeper"]["top_areas"] == list(seen.deeper.top_areas)
    people = _get(world, "21/diary/insights/people", days="90").json()["people"]["accounts"]
    assert body["deeper"]["accounts"] == len(people) > 1, "Genel bakış and Analiz count the accounts that made a change alike"
    health = body["health"]
    assert health["over"] == "scope" and len(health["fix_share"]["weeks"]) == diary_analysis.HEALTH_WEEKS
    assert health["fix_share"]["current"] == {"part": seen.health.fix.part, "whole": seen.health.fix.whole}
    assert health["warnings_fixed"] is None, "no finding was judged: under the floor, no figure"
    for it in body["attention"]:
        assert len(it["changes"]["newest"]) == min(3, it["changes"]["count"]), it
        assert it["see"] is not None, "every item of a scope read in full is listed by its See"


def test_a_previous_period_the_diary_does_not_hold_is_null_never_a_share(world, db):
    """`diary_seed` reads ninety days back: a 90-day period's previous one is not on record, a 7-day one's is."""
    long = _get(world, "21/diary/summary", days="90").json()["health"]
    assert long["fix_share"]["previous"] is None and long["test_share"]["previous"] is None
    short = _get(world, "21/diary/summary", days="7").json()["health"]
    assert short["fix_share"]["previous"] is not None, "control: a previous period on record is a share"


# ---- what a read never does ------------------------------------------------------------------------------------------


def test_a_read_names_the_repository_a_visit_would_read_and_never_asks_for_it(world, db):
    for path in ["22/diary/summary", *(f"22/diary/insights/{v}" for v in VIEWS)]:
        for query in ({}, {"repository": "beta/site"}):
            body = _get(world, path, **query).json()
            assert body["backfill"] == {"suggested": {"repository_id": proto_seed.repo_id("beta/site"),
                                                      "full_name": "beta/site"}}, (path, query, body)
            assert [r["full_name"] for r in body["history"]["never_read"]] == ["beta/site"]
    assert _backfills(db, 22) == 0, "no read asked the diary for anything"
    asked = []
    today = _today(db, 22, ("beta/site",), tab="overview", days=30,
                   asked=lambda conn, **kw: asked.append(kw["repo"]) or True)
    assert asked == ["beta/site"] and today.requested.full_name == "beta/site" and today.suggested is None, \
        "control: today's page asks for exactly the repository the API names"


def test_an_account_not_on_and_a_repository_without_a_branch_are_suggested_nothing(world, db):
    db.execute("UPDATE installations SET status = 'pending' WHERE installation_id = 22")
    body = _get(world, "22/diary/summary").json()
    assert body["backfill"] == {"suggested": None} and body["history"]["waits_for_account"] is True
    db.execute("UPDATE installations SET status = 'allowed' WHERE installation_id = 22")
    world.github.reachable[22][0].pop("default_branch")
    diary_access._CACHE.clear()
    assert _get(world, "22/diary/summary").json()["backfill"] == {"suggested": None}
    world.github.reachable[22][0]["default_branch"] = "main"
    diary_access._CACHE.clear()
    assert _get(world, "22/diary/summary").json()["backfill"]["suggested"] is not None, "control"


def test_with_no_history_read_health_is_null_and_says_so(world):
    body = _get(world, "22/diary/summary").json()
    assert body["state"] == "ok" and body["status"]["changes"] == 1, body
    assert body["health"] is None and body["history"]["read"] == []
    assert _get(world, "22/diary/insights/health").json()["health"] is None
    assert _get(world, "21/diary/summary").json()["health"] is not None, "control: an account whose history is read"


# ---- who reads what --------------------------------------------------------------------------------------------------


def test_a_reader_reads_only_the_repositories_github_shows_them(world, db):
    for path in ["21/diary/summary", "22/diary/summary", *(f"{i}/diary/insights/{v}" for i in (21, 22) for v in VIEWS)]:
        answer = _get(world, path, days="7")
        assert answer.status_code == 200, (path, answer.text)
        assert HIDDEN_TITLE not in answer.text and "acme/infra" not in answer.text and "beta/secret" not in answer.text, path
    assert "a live change" in _get(world, "22/diary/summary", days="7").text, "control: a change the member sees is named"
    refused(_get(world, "21/diary/summary", repository="acme/infra"), 400, "validation_failed")
    world.github.reachable[21].append(world.github.app_repositories[21][2])
    diary_access._CACHE.clear()
    shown = _get(world, "21/diary/summary", repository="acme/infra", days="7").json()
    assert shown["status"]["changes"] == 1 and shown["highlights"][0]["headline"] == HIDDEN_TITLE, \
        "control: once GitHub shows it, the same repository is read"


def test_a_list_github_did_not_give_is_said_and_nothing_is_counted(world):
    world.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    body = _get(world, "21/diary/summary").json()
    assert body["state"] == "unreadable" and body["scope"]["state"] == "unreadable"
    assert all(body[k] is None for k in ("window", "history", "rows", "backfill", "status", "attention", "health",
                                         "deeper")), body
    for view in VIEWS:
        assert _get(world, f"21/diary/insights/{view}").json()[view] is None, view
    world.github.listing_refusal = None
    diary_access._CACHE.clear()
    assert _get(world, "21/diary/summary").json()["state"] == "ok", "control"


def test_the_period_the_repository_and_the_view_are_asked_never_widened(world):
    refused(_get(world, "21/diary/summary", days="14"), 400, "invalid_window")
    refused(_get(world, "21/diary/insights/files", days="all"), 400, "invalid_window")
    refused(_get(world, "21/diary/summary", repository="acme/nope"), 400, "validation_failed")
    refused(_get(world, "21/diary/insights/money"), 404, "not_found")
    refused(_get(world, "23/diary/summary"), 404, "not_found")
    assert _get(world, "21/diary/insights/files", days="7", repository="acme/api").status_code == 200, "control"


def test_a_read_that_stops_at_its_bound_says_so_and_compares_nothing(world, monkeypatch):
    whole = _get(world, "21/diary/summary", days="7").json()
    assert whole["rows"]["cut"] is False and whole["health"]["fix_share"]["previous"] is not None
    monkeypatch.setattr(diary_views, "READ_MOST", 5)
    cut = _get(world, "21/diary/summary", days="7").json()
    assert cut["rows"] == {"read": 5, "most": 5, "cut": True}
    assert cut["health"]["fix_share"]["previous"] is None and cut["health"]["test_share"]["previous"] is None


# ---- Analiz ----------------------------------------------------------------------------------------------------------


def test_each_view_says_what_it_counts_over(world, db):
    today = _today(db, 21, ("acme/api", "acme/web"), tab="insights", days=30, view="people")
    over = len(console_insights.period_human(today))
    assert over > 0
    hours = _get(world, "21/diary/insights/hours").json()["hours"]
    assert hours["over"] == over and sum(map(sum, hours["grid"])) == over, "each change counted once, in one hour"
    assert len(hours["grid"]) == 7 and {len(day) for day in hours["grid"]} == {24}
    people = _get(world, "21/diary/insights/people").json()["people"]
    assert people["over"] == over and sum(p["changes"] for p in people["accounts"]) == over
    daily = people["daily"]
    assert sum(sum(a["by_day"]) for a in daily["accounts"]) == sum(
        1 for r in console_insights.period_human(today) if dt.date.fromisoformat(daily["days"][0]) <= r.occurred_at.date())
    assert {len(a["by_day"]) for a in daily["accounts"]} == {len(daily["days"])}
    areas = _get(world, "21/diary/insights/areas").json()["areas"]
    assert areas["over"] == over and areas["areas"] and all(a["changes"] <= over for a in areas["areas"])
    files = _get(world, "21/diary/insights/files").json()["files"]
    assert [(f["path"], f["changes"], f["fixes"]) for f in files["items"]] == [
        (h.path, h.changes, h.fixes) for h in console_insights.risky(today)]


def test_health_pools_exactly_the_weeks_that_have_a_bar(world):
    health = _get(world, "21/diary/insights/health").json()["health"]
    assert health["over"] == "scope"
    for name in ("fix_share", "test_share", "warnings_fixed"):
        measure = health[name]
        assert len(measure["weeks"]) == diary_analysis.HEALTH_WEEKS, name
        bars = [w["share"] for w in measure["weeks"] if w["share"] is not None]
        assert measure["pooled"] == {"part": sum(b["part"] for b in bars), "whole": sum(b["whole"] for b in bars)}, name
    assert any(w["share"] for w in health["fix_share"]["weeks"]), "the fixture draws fix bars"


def test_the_daily_chart_starts_where_the_diary_does(world, db):
    whole = _get(world, "21/diary/insights/people", days="30").json()["people"]["daily"]
    assert len(whole["days"]) == 30, "control: a diary that holds the whole period draws every day of it"
    db.execute("UPDATE diary_backfills SET since = %s WHERE installation_id = 21", (NOW - dt.timedelta(days=10),))
    daily = _get(world, "21/diary/insights/people", days="30").json()["people"]["daily"]
    # The record starts at noon ten days ago, so that day is not held whole and the chart starts the day after.
    assert daily["days"][0] == (NOW.date() - dt.timedelta(days=9)).isoformat() and len(daily["days"]) == 10
    assert {len(a["by_day"]) for a in daily["accounts"]} == {10}, "each account's stack covers exactly the days drawn"


def test_tests_fell_over_an_unread_repository_is_listed_by_nothing():
    """"Tests fell" counts the repositories whose history is read, and the timeline lists every row in scope: with one unread,
    no list holds exactly what it counted, so it has no "See" (`console_diary.see`), which is what the API answers."""
    from tests.service.test_the_repo_overview import _got, _row
    item = diary_analysis.Item("untested", "quality", (_row(),), (), NOW,
                               (("prev_pct", 80.0), ("cur_pct", 50.0), ("prev_code", 10), ("cur_code", 10)))
    whole = _got([], repos=("o/r", "o/s"))
    assert console_diary.see(item, whole) == console_diary.See(rule="untested"), "control: both read, the timeline lists it"
    part = dataclasses.replace(whole, coverage=whole.coverage._replace(read=(1,)))
    assert console_diary.see(item, part) is None


def test_the_warnings_figure_waits_for_enough_judged_findings():
    from tests.service.test_the_repo_overview import _got
    floor = diary_analysis.JUDGED_FLOOR
    enough = console_diary.overview(_got([], facts=ReviewFacts((), floor, floor - 2, floor, floor - 1, 0)))
    assert enough.health.warnings == Share(floor - 2, floor) and enough.health.warnings_prev == Share(floor - 1, floor)
    assert api_diary.summary(_got([], facts=ReviewFacts((), floor, floor - 2, None, None, 0)))["health"]["warnings_fixed"] == {
        "current": {"part": floor - 2, "whole": floor}, "previous": None}
    few = console_diary.overview(_got([], facts=ReviewFacts((), floor - 1, floor - 3, None, None, 0)))
    assert few.health.warnings is None and few.health.warnings_prev is None


def test_one_repository_not_yet_read_draws_what_it_holds_as_today_s_page_does(world, db):
    """A single repository's scope is never "nothing read" (`parts.nothing_read`): today's page draws its Sağlık over the
    changes the diary holds of it — recorded live while its history waits — with no previous period and no weekly bar,
    and the API answers the same, its `history` saying nothing is read. "All repositories" with none read is `null`."""
    body = _get(world, "22/diary/summary", repository="beta/site").json()
    assert body["history"]["read"] == [] and body["history"]["since"] is None
    health = body["health"]
    assert health["fix_share"]["current"] == {"part": 0, "whole": 1}, "the one live change, a feature, is counted"
    assert health["fix_share"]["previous"] is None and health["test_share"]["previous"] is None
    assert all(w["share"] is None for w in health["fix_share"]["weeks"]), "no week is on record"
    today = console_diary.overview(_today(db, 22, ("beta/site",), tab="overview", days=30, repo="beta/site"))
    assert today.health is not None and today.health.fix == diary_analysis.Share(0, 1), "today's page draws the same"
    assert _get(world, "22/diary/summary").json()["health"] is None, "control: every repository, none read"



# ---- Zaman çizelgesi, the release notes and one change ------------------------------------------------------------------


@pytest.fixture
def reviewed(world, db):
    """`world`, and in `acme/api` a change an hour old whose review showed three findings on the pull request on TWO comments
    (a re-review hung its row on the standing comment) and kept one off it, with its text."""
    _review(db, 21, "rv-diary-1", "acme/api", proto_seed.repo_id("acme/api"), pr=0xC1)
    for n in (1, 2, 3):
        _review_finding(db, "rv-diary-1", n, file="src/app.py", line=n)
    _review_finding(db, "rv-diary-1", 4, file="src/app.py", published=False, claim=KEPT)
    db.execute("UPDATE findings SET comment_id = 7001 WHERE review_id = 'rv-diary-1' AND fingerprint = 'rv-diary-1-3'")
    world.reviewed = _change(db, 21, "acme/api", title="a reviewed change", ago=dt.timedelta(minutes=30), n=0xC1,
                             review_id="rv-diary-1")
    return world


def _timeline(the: Console, iid: int = 21, **query):
    return _get(the, f"{iid}/diary/timeline", **query)


def test_the_timeline_lists_every_match_a_page_at_a_time(world, db):
    cur = diary_analysis.periods(NOW, 90, 0)[0]
    ids = [proto_seed.repo_id(n) for n in SEEDED]
    every, = db.execute("SELECT count(*) FROM changes WHERE installation_id = 21 AND repository_id = ANY(%s) "
                        "AND state = 'final' AND occurred_at >= %s AND occurred_at < %s", (ids, cur.start, cur.end)).fetchone()
    body = _timeline(world, days="90", all="true", page_size="10").json()
    assert every > 10 and body["matches"] == every == len(body["dots"]) == body["list"]["total"], (every, body["matches"])
    assert body["list"]["of"] == "all" and len(body["list"]["items"]) == 10 and body["list"]["pages"] == -(-every // 10)
    assert {d["lane"] for d in body["dots"]} == set(range(len(body["lanes"])))
    last = _timeline(world, days="90", all="true", page_size="10", page=str(body["list"]["pages"] + 5)).json()["list"]
    assert last["page"] == body["list"]["pages"] and last["items"], "a page past the end is the last one"
    fixes, = db.execute("SELECT count(*) FROM changes WHERE installation_id = 21 AND repository_id = ANY(%s) AND state = "
                        "'final' AND change_kind = 'fix' AND occurred_at >= %s AND occurred_at < %s",
                        (ids, cur.start, cur.end)).fetchone()
    fixed = _timeline(world, days="90", kind="fix").json()
    assert fixes > 0 and fixed["matches"] == fixes and {d["kind"] for d in fixed["dots"]} == {"fix"}
    assert fixed["filters"]["kinds"] == ["fix"]


def test_the_day_listed_is_the_one_asked_else_the_newest_with_a_match(world):
    body = _timeline(world, days="30").json()
    newest = max(d["day"] for d in body["dots"])
    assert body["selected_day"] == newest and body["list"]["of"] == "day"
    assert body["list"]["items"] and {i["at"][:10] for i in body["list"]["items"]} == {newest}
    older = sorted({d["day"] for d in body["dots"]})[0]
    picked = _timeline(world, days="30", day=older).json()
    assert picked["selected_day"] == older and picked["list"]["total"] == sum(1 for d in body["dots"] if d["day"] == older)


def test_a_filter_is_answered_as_asked_and_never_widened(world, db):
    nobody = _timeline(world, days="30", who="nobody-here").json()
    assert nobody["matches"] == 0 and nobody["dots"] == [] and nobody["filters"]["who"] == "nobody-here"
    today = console_diary.read(db, installation_id=21, tab="timeline",
                               ask=parts.Ask(days=30, who="nobody-here"), visible=_visible("acme/api", "acme/web"),
                               status="allowed", now=NOW, request_backfill=None)
    assert today.ask.who == "" and today.ask.dropped, "control: today's page widens it, and says so"
    for query, field in (({"kind": "fix,bogus"}, "kind"), ({"rule": "nope"}, "rule"), ({"path": "src/app.py"}, "path"),
                         ({"rule": "hotspot"}, "path"), ({"day": "2026-13-40"}, "day"), ({"all": "maybe"}, "all"),
                         ({"page_size": "0"}, "page_size"), ({"who": "x" * 501}, "who"),
                         ({"q": "x" * (records.SEARCH_MAX + 1)}, "q"), ({"q": "fix\x00"}, "q")):
        answer = _timeline(world, days="30", **query)
        refused(answer, 400, "validation_failed")
        assert answer.json()["fields"][0]["name"] == field, (query, answer.text)
    before = _timeline(world, days="30", day=(NOW.date() - dt.timedelta(days=200)).isoformat())
    refused(before, 400, "validation_failed")
    assert before.json()["fields"] == [{"name": "day", "code": "not_drawn"}]
    assert _timeline(world, days="30", rule="hotspot", path="src/app.py").status_code == 200, "control"
    assert _timeline(world, days="30", q="x" * records.SEARCH_MAX).json()["filters"]["q"] == "x" * records.SEARCH_MAX, \
        "control: a search as long as a search box takes is searched whole"


def test_release_notes_group_the_changes_people_made(world):
    query = {"days": "30"}
    dots = _timeline(world, **query, all="true", page_size="100").json()
    notes = _get(world, "21/diary/release-notes", **query).json()["notes"]
    listed = {c["sha"]: c["kind"] for group in notes.values() for c in group}
    assert set(notes) == {"feat", "fix", "rest"} and listed
    assert all(c["kind"] == "feat" for c in notes["feat"]) and all(c["kind"] == "fix" for c in notes["fix"])
    assert all(c["kind"] not in ("feat", "fix", "auto") for c in notes["rest"])
    human = {d["sha"] for d in dots["dots"] if d["kind"] != "auto"}
    assert set(listed) == human, "every change people made, and no automatic one"
    for group in notes.values():
        assert [c["at"] for c in group] == sorted((c["at"] for c in group), reverse=True), "newest first"


def test_a_review_counts_what_it_showed_one_per_comment_on_the_timeline_and_the_change(reviewed, db):
    shown, = db.execute("SELECT count(*) FROM findings WHERE review_id = 'rv-diary-1' AND published AND held_by IS NULL"
                        ).fetchone()
    assert shown == 3, "fixture: three rows reached the pull request, on two comments"
    item = next(i for i in _timeline(reviewed, days="7", day=NOW.date().isoformat()).json()["list"]["items"]
                if i["sha"] == reviewed.reviewed)
    assert item["review"] == {"review_id": "rv-diary-1", "finding_count": 2}
    answer = _get(reviewed, f"21/changes/{reviewed.reviewed}")
    assert answer.status_code == 200, answer.text
    review = answer.json()["change"]["review"]
    findings = review["findings"]
    assert [(f["file"], f["line"]) for f in findings] == [("src/app.py", 1), ("src/app.py", 2)]
    assert review["finding_count"] == len(findings) == item["review"]["finding_count"], \
        "one key, one type: the count under `finding_count` on both, the list under `findings` (v0.170's release review)"
    # THE KEPT ONE BY ITS OWN `seq`, which the database numbers across every test (a `bigserial`): a ref written out by hand
    # once named a shown finding when the suite ran in another order.
    kept_seq, = db.execute("SELECT seq FROM findings WHERE review_id = 'rv-diary-1' AND NOT published").fetchone()
    refs = [f["finding_ref"] for f in findings]
    assert KEPT not in answer.text and f"rv-diary-1:{kept_seq}" not in refs, "a finding kept off the pull request is in no answer"
    assert all(ref.startswith("rv-diary-1:") for ref in refs) and len(set(refs)) == 2, "control: the two shown are named"


def test_a_change_says_what_it_touched_and_what_shipped_it(reviewed):
    change = _get(reviewed, f"21/changes/{reviewed.reviewed}").json()["change"]
    assert change["repository"]["full_name"] == "acme/api" and change["pr"] == 0xC1
    assert change["paths"] == ["src/app.py"] and change["rules"] == [] and change["shipped_in"] is None
    assert change["url"].startswith("https://github.com/acme/api/") and change["utc_offset_minutes"] is None


def test_a_change_out_of_sight_answers_as_one_that_does_not_exist(reviewed, db):
    hidden = f"{0xA1:040x}"
    for path in (f"21/changes/{hidden}", f"21/changes/{'0' * 40}", "21/changes/not-a-sha", f"22/changes/{reviewed.reviewed}",
                 f"22/changes/{0xB2:040x}"):
        refused(_get(reviewed, path), 404, "not_found")
    refused(_get(reviewed, f"21/changes/{reviewed.reviewed}", repository="acme/infra"), 400, "validation_failed")
    assert _get(reviewed, f"21/changes/{reviewed.reviewed}", repository="acme/api").status_code == 200, "control"
    reviewed.github.reachable[21].append(reviewed.github.app_repositories[21][2])
    diary_access._CACHE.clear()
    assert _get(reviewed, f"21/changes/{hidden}").json()["change"]["title"] == HIDDEN_TITLE, \
        "control: once GitHub shows its repository, the same sha is found"
    reviewed.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    refused(_get(reviewed, f"21/changes/{reviewed.reviewed}"), 503, "github_unavailable")
