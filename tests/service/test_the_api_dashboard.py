"""The API's dashboard (`api_dashboard`): the summary's four figures, how long a fix took, the repositories, thirteen weeks and
the folders, end to end against the real schema and a fake GitHub — the world of `test_the_api_reviews.py`: the person owns `acme` (21) and
is a member of `beta` (22); GitHub shows them `acme/api`, `acme/web` and `beta/site`, not `acme/vault` or `beta/secret`.

`acme/api`'s review gets twelve findings on the pull request, seven whose lines changed before the merge and five that merged
unchanged, ten of them seen fixed by a later round one to ten hours after they were written: six in `src/billing`, four in
`src/billing/tax`, two low ones at the root. `acme/web`'s two medium ones are in `app`, and `acme/vault`'s critical one in
`vault`; one is kept off the pull request, which no figure counts. `acme`'s three reviews are moved to last
week's Friday (UTC), so the week they fall in does not depend on the hour the test runs: this week is a measured zero.
"""
from __future__ import annotations

import datetime as dt

import pytest

from diffox.service import api_dashboard, diary_analysis, github, posted
from tests.service.api_console import refused
from tests.service.test_the_api_reviews import _as, _finding, _review, _summary, _world

pytestmark = pytest.mark.usefixtures("_database_gate")

HOUR = 3600
#: The findings whose lines changed before the merge, of `acme/api`'s twelve; the other five merged unchanged.
CHANGED = tuple(f"a-api-{n}" for n in range(10, 17))


def _dashboard(the, token, iid: int, **query):
    return the.get(f"/api/v1/installations/{iid}/dashboard", headers=_as(token), params=query)


def _folders(the, token, iid: int, **query):
    return the.get(f"/api/v1/installations/{iid}/dashboard/folders", headers=_as(token), params=query)


@pytest.fixture
def found(db):
    the, token = _world(db)
    db.execute("UPDATE reviews SET created_at = (date_trunc('week', now() AT TIME ZONE 'UTC') - interval '3 days') "
               "AT TIME ZONE 'UTC' - (now() - created_at) WHERE installation_id = 21")
    for n in range(10, 22):
        file = f"src/billing/f{n}.py" if n < 16 else f"src/billing/tax/f{n}.py" if n < 20 else f"notes{n}.md"
        _finding(db, "a-api", n, file=file, severity="low" if n >= 20 else "high")
    for n in (30, 31):
        _finding(db, "a-web", n, file="app/auth.py", severity="medium")
    _finding(db, "a-vault", 40, file="vault/keys.py", severity="critical")
    _finding(db, "a-api", 50, file="src/kept.py", published=False)
    db.execute("UPDATE findings SET at_merge = CASE WHEN fingerprint = ANY(%s) THEN 'changed' ELSE 'unchanged' END "
               "WHERE review_id = 'a-api' AND published", (list(CHANGED),))
    for k, n in enumerate(range(10, 20), start=1):
        db.execute("UPDATE findings f SET fixed_at = r.created_at + make_interval(hours => %s) FROM reviews r "
                   "WHERE r.review_id = f.review_id AND f.fingerprint = %s", (k, f"a-api-{n}"))
    return the, token


def test_the_four_figures_are_the_summary_s(found):
    the, token = found
    board = _dashboard(the, token, 21, days="30")
    assert board.status_code == 200, board.text
    body, summary = board.json(), _summary(the, token, 21, days="30").json()
    for key in ("scope", "pull_requests_reviewed", "findings_on_prs", "by_class", "critical_merged_unchanged",
                "fixed_before_merge", "fixed_before_merge_previous"):
        assert body[key] == summary[key], key
    assert body["findings_on_prs"]["current"] == 15, "twelve, two and one: the kept one is in no figure"
    assert body["fixed_before_merge"] == {"numerator": len(CHANGED), "denominator": 12}
    assert "positive_reaction" in summary and "positive_reaction" not in body, \
        "no figure says how often a finding was liked or wrong; the summary, the control, still says it"


def test_the_time_to_fix_is_said_over_what_was_measured(found, db):
    the, token = found
    took = _dashboard(the, token, 21).json()["time_to_fix"]
    # ONE TO TEN HOURS: the median of ten is halfway between the fifth and the sixth, the 90th percentile 0.1 past the ninth.
    assert took == {"measured": 10, "median_s": pytest.approx(5.5 * HOUR), "p90_s": pytest.approx(9.1 * HOUR)}
    db.execute("UPDATE findings SET fixed_at = NULL WHERE fingerprint = 'a-api-19'")
    fewer = _dashboard(the, token, 21).json()["time_to_fix"]
    assert fewer == {"measured": api_dashboard.FIX_FLOOR - 1, "median_s": None, "p90_s": None}, \
        "under the floor it says how many it measured and no time"


def test_a_fix_is_timed_from_its_comment_s_first_round_whatever_the_window(found, db):
    the, token = found
    # `acme/api`'s ten fixed comments were first posted forty days ago, and the review moved to last week, inside the 30
    # days, re-found them: `_finding` hangs the same `n` on the same comment.
    _review(db, 21, "a-api-first", "acme/api", 501, pr=11, hours_ago=40 * 24)
    for n in range(10, 20):
        _finding(db, "a-api-first", n, file=f"src/billing/f{n}.py")
    db.execute("UPDATE findings f SET fixed_at = g.fixed_at FROM findings g "
               "WHERE f.review_id = 'a-api-first' AND g.review_id = 'a-api' AND g.comment_id = f.comment_id")
    (gap,) = db.execute("SELECT extract(epoch FROM a.created_at - b.created_at)::float FROM reviews a, reviews b "
                        "WHERE a.review_id = 'a-api' AND b.review_id = 'a-api-first'").fetchone()
    for days in ("30", "90"):
        took = _dashboard(the, token, 21, days=days).json()["time_to_fix"]
        assert took == {"measured": 10, "median_s": pytest.approx(gap + 5.5 * HOUR),
                        "p90_s": pytest.approx(gap + 9.1 * HOUR)}, (days, "never from the round that re-found it")


def test_a_comment_fixed_before_a_round_re_found_it_is_timed_the_same_in_every_window(found, db):
    the, token = found
    # The ten were posted forty days ago and fixed one to ten hours later, and the review moved to last week re-found them
    # after: its rows were written after the fix, so they carry none (`records.record_fixed` writes the rows there are).
    _review(db, 21, "a-api-first", "acme/api", 501, pr=11, hours_ago=40 * 24)
    for k, n in enumerate(range(10, 20), start=1):
        _finding(db, "a-api-first", n, file=f"src/billing/f{n}.py")
        db.execute("UPDATE findings f SET fixed_at = r.created_at + make_interval(hours => %s) FROM reviews r "
                   "WHERE r.review_id = f.review_id AND f.fingerprint = %s", (k, f"a-api-first-{n}"))
    db.execute("UPDATE findings SET fixed_at = NULL WHERE review_id = 'a-api'")
    for days in ("30", "90"):
        took = _dashboard(the, token, 21, days=days).json()["time_to_fix"]
        assert took == {"measured": 10, "median_s": pytest.approx(5.5 * HOUR), "p90_s": pytest.approx(9.1 * HOUR)}, \
            (days, "a fix is the comment's, whichever of its rows carries it")


def test_the_repositories_and_the_weeks_add_up_to_the_findings_posted(found, db):
    the, token = found
    body = _dashboard(the, token, 21, days="90").json()
    repositories = body["by_repository"]
    assert [(r["repository"], r["caught"]) for r in repositories] == [
        ({"repository_id": 501, "full_name": "acme/api"}, 12), ({"repository_id": 502, "full_name": "acme/web"}, 2),
        ({"repository_id": 503, "full_name": "acme/vault"}, 1)], "most first; an owner counts the whole account"
    assert repositories[0]["fixed_before_merge"] == {"numerator": len(CHANGED), "denominator": 12}
    assert repositories[1]["fixed_before_merge"] is None, "no finding the merge check read, no share"
    weeks = body["trend"]
    (monday,) = db.execute("SELECT date_trunc('week', now() AT TIME ZONE 'UTC')::date").fetchone()
    assert len(weeks) == 13 and weeks[-1]["week_start"] == monday.isoformat()
    assert [dt.date.fromisoformat(w["week_start"]) for w in weeks] == [monday - dt.timedelta(weeks=12 - i)
                                                                       for i in range(13)]
    assert sum(w["caught"] for w in weeks) == body["findings_on_prs"]["current"] == 15
    assert weeks[-2] == {"week_start": (monday - dt.timedelta(weeks=1)).isoformat(), "caught": 15,
                         "fixed_before_merge": {"numerator": len(CHANGED), "denominator": 12}}
    assert all(w["caught"] == 0 and w["fixed_before_merge"] is None for w in weeks[:-2] + weeks[-1:]), \
        "an empty week is a measured zero, drawn"


def test_the_days_add_up_to_the_findings_posted_each_by_how_it_ended(found, db):
    the, token = found
    body = _dashboard(the, token, 21, days="30").json()
    days = body["by_day"]
    today, first, thursday = db.execute(
        "SELECT (now() AT TIME ZONE 'UTC')::date, ((now() - interval '30 days') AT TIME ZONE 'UTC')::date, "
        "(date_trunc('week', now() AT TIME ZONE 'UTC') - interval '4 days')::date").fetchone()
    assert [dt.date.fromisoformat(d["day"]) for d in days] == [first + dt.timedelta(days=i)
                                                               for i in range((today - first).days + 1)], \
        "every day of the window, oldest first, the last one today"
    # the fixture's three reviews were all made late on the Thursday of last week
    (that,) = [d for d in days if d["caught"]]
    judged = body["fixed_before_merge"]
    assert that == {"day": thursday.isoformat(), "caught": body["findings_on_prs"]["current"], "changed": judged["numerator"],
                    "unchanged": judged["denominator"] - judged["numerator"],
                    "unchanged_blocking": body["critical_merged_unchanged"], "open": 3}, \
        "the days add up to the four figures; acme/web's two and acme/vault's one sit on pull requests still open"
    assert that["caught"] == 15 and that["changed"] == len(CHANGED) and 0 < that["unchanged_blocking"] < that["unchanged"], \
        "control: the figures it is held to are the fixture's own, and the blocking ones are some of the unchanged"
    assert all(d == {"day": d["day"], "caught": 0, "changed": 0, "unchanged": 0, "unchanged_blocking": 0, "open": 0}
               for d in days if d is not that), "a day with nothing is a measured zero, drawn"
    week = _dashboard(the, token, 21, days="7").json()
    assert sum(d["caught"] for d in week["by_day"]) == week["findings_on_prs"]["current"], \
        "a shorter window draws its own days and adds up to its own figure"
    assert len(week["by_day"]) == 8, "seven days back from now touches eight dates"


def test_a_day_before_the_account_was_here_is_not_on_record(found, db):
    the, token = found
    empty = {"caught": 0, "changed": 0, "unchanged": 0, "unchanged_blocking": 0, "open": 0}
    unread = dict.fromkeys(empty)
    db.execute("UPDATE installations SET installed_at = now() - interval '12 days' WHERE installation_id = 21")
    (here,) = db.execute("SELECT ((now() - interval '12 days') AT TIME ZONE 'UTC')::date").fetchone()
    days = _dashboard(the, token, 21, days="30").json()["by_day"]
    before = [d for d in days if dt.date.fromisoformat(d["day"]) < here]
    since = [d for d in days if dt.date.fromisoformat(d["day"]) >= here]
    assert len(before) > 10 and all(d == {"day": d["day"], **unread} for d in before), \
        "nobody was looking on a day before the installation: every count is null, never a zero"
    assert since[0] == {"day": here.isoformat(), **empty}, "the day it was installed is on record, and nothing was posted in it"
    assert all(d["caught"] is not None for d in since) and sum(d["caught"] for d in since) == 15, \
        "control: the days it was here for are measured, and hold the fixture's findings"
    # installed again after it had posted: what it posted is still drawn, so the days go on adding up to the figures
    db.execute("UPDATE installations SET installed_at = now() - interval '1 day' WHERE installation_id = 21")
    body = _dashboard(the, token, 21, days="30").json()
    posted_on = [d for d in body["by_day"] if d["caught"]]
    assert [d["caught"] for d in posted_on] == [body["findings_on_prs"]["current"]] == [15]
    assert sum(d["caught"] is None for d in body["by_day"]) == len(body["by_day"]) - 3, \
        "every other day before yesterday is off the record; yesterday and today are measured"
    # an account with no row yet (it is arriving) was never looked at: only what it posted is drawn
    unknown = posted.by_day(db, posted.Population(21, 30), None)
    assert [d.caught for d in unknown if d.caught is not None] == [15]
    assert sum(d.caught is None for d in unknown) == len(unknown) - 1


def test_the_days_are_the_reader_s_as_every_figure_is(found):
    the, token = found
    body = _dashboard(the, token, 22, days="30").json()
    assert body["scope"] == {"kind": "visible", "state": "ok"}
    counted = {key: sum(d[key] for d in body["by_day"]) for key in ("caught", "unchanged_blocking", "open")}
    assert counted["caught"] == body["findings_on_prs"]["current"] > 0
    assert counted["unchanged_blocking"] == 0 and counted["open"] == counted["caught"], \
        "beta/secret's critical finding is out of the member's sight, in the days as in the figures"
    owner = _dashboard(the, token, 21, days="30").json()
    assert sum(d["caught"] for d in owner["by_day"]) > counted["caught"], "control: the days are not the same for every reader"


def test_the_weeks_begin_at_the_thirteenth_monday_back_in_utc(found, db):
    the, token = found
    # One review an hour before the first Monday's midnight (UTC) and one an hour after: a window of 91 days would take both.
    _review(db, 21, "w-before", "acme/api", 501, pr=40)
    _review(db, 21, "w-after", "acme/api", 501, pr=41)
    db.execute("UPDATE reviews SET created_at = (date_trunc('week', now() AT TIME ZONE 'UTC') - interval '12 weeks') "
               "AT TIME ZONE 'UTC' + CASE review_id WHEN 'w-before' THEN interval '-1 hour' ELSE interval '1 hour' END "
               "WHERE review_id IN ('w-before', 'w-after')")
    _finding(db, "w-before", 96, file="a.py")
    _finding(db, "w-after", 97, file="b.py")
    weeks = _dashboard(the, token, 21).json()["trend"]
    assert weeks[0]["caught"] == 1 and sum(w["caught"] for w in weeks) == 15 + 1, "the first Monday's midnight is the start"


def test_a_repository_is_one_row_under_any_name_and_before_its_id_was_kept(found, db, monkeypatch):
    the, token = found
    # `acme/api` was `acme/legacy-api` once: one review under that name carries its id, an older one predates ids. `acme/gone`
    # was reviewed only before ids were, and no review with an id carries its name. ALL OLDER THAN `acme`'s moved reviews on
    # any day of the week (those are three to ten days old, under 250 hours), inside the 30 days asked.
    _review(db, 21, "a-legacy", "acme/legacy-api", 501, pr=7, hours_ago=500)
    _review(db, 21, "a-legacy-old", "acme/legacy-api", None, pr=6, hours_ago=600)
    _review(db, 21, "a-gone", "acme/gone", None, pr=5, hours_ago=400)
    for n, review_id in enumerate(("a-legacy", "a-legacy-old", "a-gone"), start=60):
        _finding(db, review_id, n, file="x.py")  # a comment of its own each: one comment is one finding
    repositories = _dashboard(the, token, 21).json()["by_repository"]
    assert [(r["repository"], r["caught"]) for r in repositories] == [
        ({"repository_id": 501, "full_name": "acme/api"}, 14), ({"repository_id": 502, "full_name": "acme/web"}, 2),
        ({"repository_id": None, "full_name": "acme/gone"}, 1), ({"repository_id": 503, "full_name": "acme/vault"}, 1)], \
        "the old name's two reviews are acme/api's, named as now; a tie is by name"
    assert sum(r["caught"] for r in repositories) == _dashboard(the, token, 21).json()["findings_on_prs"]["current"]
    monkeypatch.setattr(api_dashboard, "REPOSITORIES_MOST", 2)
    assert [r["repository"]["full_name"] for r in _dashboard(the, token, 21).json()["by_repository"]] == [
        "acme/api", "acme/web"], "it names the most, and no more"
    folders = _folders(the, token, 21).json()["folders"]
    assert [(f["repository"], f["folder"], f["caught"]) for f in folders][1:4] == [
        ({"repository_id": 501, "full_name": "acme/api"}, "", 4), ({"repository_id": 502, "full_name": "acme/web"}, "app", 2),
        ({"repository_id": None, "full_name": "acme/gone"}, "", 1)], "a folder is its repository's, under any name"


def test_a_repository_is_named_and_matched_by_its_newest_review_not_by_its_comments_first(found, db):
    the, token = found
    # `acme/docs` (504) was `acme/old-docs` when its one comment was posted, and a later round re-found it under the new name.
    _review(db, 21, "d-old", "acme/old-docs", 504, pr=8, hours_ago=400)
    _review(db, 21, "d-new", "acme/docs", 504, pr=8, hours_ago=300)
    _finding(db, "d-old", 70, file="x.py")
    _finding(db, "d-new", 70, file="x.py")  # the same comment, re-found
    # `acme/shared` was two repositories (505, then 506, recreated under the name). 506's newest round only re-found a
    # comment it first posted before 505's, so by the comments' first rounds 505 looks newer; by the reviews, 506 is. 505's
    # first review, which posted nothing, is the oldest of all: the oldest review would name 505 too.
    _review(db, 21, "s-505-first", "acme/shared", 505, pr=10, hours_ago=710)
    _review(db, 21, "s-506-first", "acme/shared", 506, pr=9, hours_ago=690)
    _review(db, 21, "s-505", "acme/shared", 505, pr=10, hours_ago=600)
    _review(db, 21, "s-null", "acme/shared", None, pr=11, hours_ago=650)
    _review(db, 21, "s-506", "acme/shared", 506, pr=9, hours_ago=300)
    for review_id, n in (("s-506-first", 80), ("s-505", 81), ("s-null", 82), ("s-506", 80)):
        _finding(db, review_id, n, file="y.py")
    # A comment a review from before ids posted, under a name no review with an id carries, and a round of `acme/api`
    # re-found: the comment's later row says whose it is.
    _review(db, 21, "a-before", "acme/before-rename", None, pr=11, hours_ago=650)
    _finding(db, "a-before", 95, file="z.py")
    _finding(db, "a-api", 95, file="z.py")
    repositories = _dashboard(the, token, 21, days="90").json()["by_repository"]
    assert [(r["repository"]["repository_id"], r["repository"]["full_name"], r["caught"]) for r in repositories] == [
        (501, "acme/api", 13), (506, "acme/shared", 2), (502, "acme/web", 2), (504, "acme/docs", 1),
        (505, "acme/shared", 1), (503, "acme/vault", 1)], \
        "named as the newest review spells it, and a review before ids is the newest review's repository of its name"


def test_a_week_on_too_few_merged_findings_draws_no_share(found, db):
    the, token = found
    unread = 12 - diary_analysis.JUDGED_FLOOR + 1
    db.execute("UPDATE findings SET at_merge = NULL WHERE fingerprint = ANY(%s)", (list(CHANGED[:unread]),))
    body = _dashboard(the, token, 21).json()
    week = body["trend"][-2]
    assert week["caught"] == 15 and week["fixed_before_merge"] is None, "one under the diary's floor"
    assert body["by_repository"][0]["fixed_before_merge"] == {"numerator": len(CHANGED) - unread,
                                                              "denominator": 12 - unread}, \
        "control: the repository's share has no floor, and the same findings still draw it"


def test_a_member_counts_only_what_github_shows_them(found, db):
    the, token = found
    # `beta/site` once named another repository (699), which GitHub shows nobody, and its review is the name's newest: the
    # member's review from before ids is still `beta/site`'s as GitHub shows it to them (601), never the hidden one's.
    _review(db, 22, "b-site-gone", "beta/site", 699, pr=30, hours_ago=0)
    _finding(db, "b-site-old", 90, file="site/old.py", severity="low")
    body = _dashboard(the, token, 22).json()
    assert body["scope"] == {"kind": "visible", "state": "ok"}
    assert [(r["repository"]["repository_id"], r["repository"]["full_name"], r["caught"]) for r in body["by_repository"]] \
        == [(601, "beta/site", 2)]
    assert body["findings_on_prs"]["current"] == 2 and sum(w["caught"] for w in body["trend"]) == 2
    assert body["by_class"]["blocking"] == 0, "beta/secret's critical finding is out of the member's sight"


def test_a_list_github_did_not_give_counts_nothing_and_the_period_is_asked(found):
    the, token = found
    refused(_dashboard(the, token, 21, days="14"), 400, "invalid_window")
    the.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    body = _dashboard(the, token, 22).json()
    assert body["scope"]["state"] == "unreadable"
    assert all(body[k] is None for k in ("pull_requests_reviewed", "findings_on_prs", "by_class",
                                         "critical_merged_unchanged", "fixed_before_merge",
                                         "fixed_before_merge_previous", "time_to_fix", "by_repository", "by_day",
                                         "trend")), body
    assert _dashboard(the, token, 21).json()["trend"] is not None, "control: a read by an owner asks GitHub nothing"


# ---- the folders --------------------------------------------------------------------------------------------------


def _rows(answer) -> list:
    assert answer.status_code == 200, answer.text
    return [(f["repository"]["full_name"], f["folder"], f["caught"]) for f in answer.json()["folders"]]


def test_a_folder_is_a_repository_s_first_directories_at_the_depth_asked(found):
    the, token = found
    body = _folders(the, token, 21, days="30").json()
    assert (body["depth"], body["days"]) == (posted.FOLDER_DEPTH, 30)
    assert _rows(_folders(the, token, 21)) == [("acme/api", "src/billing", 10), ("acme/api", "", 2), ("acme/web", "app", 2),
                                               ("acme/vault", "vault", 1)], "most first, a tie by the repository's name"
    assert _rows(_folders(the, token, 21, depth="1")) == [("acme/api", "src", 10), ("acme/api", "", 2),
                                                          ("acme/web", "app", 2), ("acme/vault", "vault", 1)]
    assert _rows(_folders(the, token, 21, depth="3")) == [("acme/api", "src/billing", 6), ("acme/api", "src/billing/tax", 4),
                                                          ("acme/api", "", 2), ("acme/web", "app", 2),
                                                          ("acme/vault", "vault", 1)], "a file higher up keeps its folder"
    billing, root, web, vault = body["folders"]
    assert {k: billing[k] for k in ("blocking", "merged_unchanged", "fixed_before_merge")} == {
        "blocking": 10, "merged_unchanged": 3, "fixed_before_merge": {"numerator": len(CHANGED), "denominator": 10}}
    assert {k: root[k] for k in ("blocking", "merged_unchanged", "fixed_before_merge")} == {
        "blocking": 0, "merged_unchanged": 2, "fixed_before_merge": {"numerator": 0, "denominator": 2}}
    assert (web["blocking"], web["fixed_before_merge"]) == (0, None), "no finding the merge check read, no share"
    assert (vault["blocking"], vault["merged_unchanged"]) == (1, 0)
    assert body["rest"] is None, "nothing past the folders named"
    assert sum(f["caught"] for f in body["folders"]) == _dashboard(the, token, 21).json()["findings_on_prs"]["current"]


def test_the_folders_past_the_most_are_counted_on_one_row(found, monkeypatch):
    the, token = found
    monkeypatch.setattr(api_dashboard, "FOLDERS_MOST", 2)
    body = _folders(the, token, 21).json()
    assert [(f["folder"], f["caught"]) for f in body["folders"]] == [("src/billing", 10), ("", 2)]
    assert body["rest"] == {"folders": 2, "caught": 3, "blocking": 1, "merged_unchanged": 0, "fixed_before_merge": None}
    assert sum(f["caught"] for f in body["folders"]) + body["rest"]["caught"] == 15


def test_the_folders_are_the_reader_s_and_the_depth_is_one_offered(found):
    the, token = found
    assert _rows(_folders(the, token, 22)) == [("beta/site", "site", 1)], "beta/secret's folder is out of the member's sight"
    for bad in ("0", "5", "two", "2.5"):
        refused(_folders(the, token, 21, depth=bad), 400, "validation_failed")
    refused(_folders(the, token, 21, days="14"), 400, "invalid_window")


def test_a_list_github_did_not_give_names_no_folder(found):
    the, token = found
    the.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    unread = _folders(the, token, 22).json()
    assert unread["scope"]["state"] == "unreadable" and unread["folders"] is None and unread["rest"] is None, unread
    assert _rows(_folders(the, token, 21))[0] == ("acme/api", "src/billing", 10), \
        "control: a read by an owner asks GitHub nothing"
