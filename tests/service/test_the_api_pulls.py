"""The API's reviewed pull requests (`api_pulls`, `reviewed_pulls`): one row a pull request where `…/reviews` has one a review,
its ending decided once, the tabs, the days and the figures above the list — end to end against the real schema and a fake
GitHub, in the world of `test_the_api_reviews.py`: the person owns `acme` (21) and is a member of `beta` (22).

`acme` gets a pull request for every ending (`ENDS`). `acme/api#11` was pushed to three times: its oldest round was partial
and posted a critical comment, both later rounds re-found it, and it merged as it was. `acme/web#15` has three rounds too: a
whole one, a partial one, and a newest that stopped before running; it is still open, and it shares its number with
`acme/api#15`, which is another pull request. `acme/api#17` was never read (the account was paused) and merged. A pull request is closed through `records.record_merge`, the writer the webhook uses.
"""
from __future__ import annotations

import collections
import datetime as dt
import re

import pytest

from diffox.service import api_dashboard, github, merged, records, reviewed_pulls
from tests.service.api_console import refused
from tests.service.test_the_api_reviews import _as, _finding, _list, _review, _world
from tests.service.test_the_api_reviews import _summary as _account_summary

pytestmark = pytest.mark.usefixtures("_database_gate")

HOUR = 3600
#: Every pull request of `acme` in the fixture and how it ended, newest review first: the order the list gives them in.
ENDS = {("acme/api", 11): "critical", ("acme/web", 12): "open", ("acme/vault", 13): "clean", ("acme/web", 15): "open",
        ("acme/api", 14): "fixed", ("acme/api", 15): "unchanged", ("acme/api", 16): "closed",
        ("acme/api", 17): "not_run", ("acme/api", 18): "unread"}
MERGED = [key for key, ending in ENDS.items() if ending not in ("open", "closed")]


def _pulls(the, token, iid: int, **query):
    return the.get(f"/api/v1/installations/{iid}/pulls", headers=_as(token), params=query)


def _summary(the, token, iid: int, **query):
    return the.get(f"/api/v1/installations/{iid}/pulls/summary", headers=_as(token), params=query)


def _dashboard(the, token, iid: int, **query):
    return the.get(f"/api/v1/installations/{iid}/dashboard", headers=_as(token), params=query)


def _ended(db, repo: str, pr: int, *, was_merged: bool = True, minutes_ago: int = 0, installation_id: int = 21) -> None:
    (at,) = db.execute("SELECT now() - make_interval(mins => %s)", (minutes_ago,)).fetchone()
    reached = records.record_merge(db, installation_id, repo, pr, merged_at=at if was_merged else None, closed_at=at)
    assert reached > 0, (repo, pr)


def _keys(response) -> list:
    assert response.status_code == 200, response.text
    return [(item["repository"]["full_name"], item["pr"]) for item in response.json()["items"]]


def _row(response, repo: str, pr: int) -> dict:
    assert response.status_code == 200, response.text
    (one,) = [i for i in response.json()["items"] if (i["repository"]["full_name"], i["pr"]) == (repo, pr)]
    return one


def _made(db, review_id: str) -> dt.datetime:
    (at,) = db.execute("SELECT created_at FROM reviews WHERE review_id = %s", (review_id,)).fetchone()
    return at


def _same_instant(said: str, at: dt.datetime) -> bool:
    return abs((dt.datetime.fromisoformat(said.replace("Z", "+00:00")) - at).total_seconds()) < 1


@pytest.fixture
def found(db):
    the, token = _world(db)
    _review(db, 21, "a-api-first", "acme/api", 501, pr=11, hours_ago=50, partial=True)
    _review(db, 21, "a-api-second", "acme/api", 501, pr=11, hours_ago=30)
    for round_ in ("a-api-first", "a-api-second", "a-api"):
        _finding(db, round_, 1, file="src/pay.py", severity="critical")
    _finding(db, "a-web", 2, file="app/cart.py", severity="medium")
    _review(db, 21, "a-14", "acme/api", 501, pr=14, hours_ago=5)
    _finding(db, "a-14", 3, file="src/a.py")
    _finding(db, "a-14", 4, file="src/b.py", severity="low")
    _finding(db, "a-14", 10, file="src/gone.py", severity="low")
    _review(db, 21, "a-15", "acme/api", 501, pr=15, hours_ago=6)
    _finding(db, "a-15", 5, file="src/c.py", severity="medium")
    _finding(db, "a-15", 6, file="src/d.py")
    _review(db, 21, "a-16", "acme/api", 501, pr=16, hours_ago=7)
    _finding(db, "a-16", 7, file="src/e.py")
    _review(db, 21, "a-17", "acme/api", 501, pr=17, hours_ago=8, completed=False, funnel='{"settled": "paused"}')
    _review(db, 21, "a-18", "acme/api", 501, pr=18, hours_ago=9)
    _finding(db, "a-18", 8, file="src/f.py", severity="medium")
    _finding(db, "a-18", 9, file="src/kept.py", published=False)
    _review(db, 21, "a-19-whole", "acme/web", 502, pr=15, hours_ago=26)
    _review(db, 21, "a-19", "acme/web", 502, pr=15, hours_ago=10, partial=True)
    _review(db, 21, "a-19-stopped", "acme/web", 502, pr=15, hours_ago=4, completed=False, funnel='{"settled": "moved"}')
    db.execute("UPDATE findings SET at_merge = %s WHERE fingerprint = ANY(%s)",
               (merged.UNCHANGED, ["a-api-first-1", "a-api-second-1", "a-api-1", "a-15-5"]))
    db.execute("UPDATE findings SET at_merge = %s WHERE fingerprint = ANY(%s)", (merged.CHANGED, ["a-14-3", "a-14-4", "a-15-6"]))
    for repo, pr in MERGED:
        _ended(db, repo, pr)
    _ended(db, "acme/api", 16, was_merged=False)
    return the, token


def test_a_pull_request_is_one_row_whatever_its_pushes(found, db):
    the, token = found
    listed = _pulls(the, token, 21, days="30")
    assert _keys(listed) == list(ENDS), "one row a pull request, the one reviewed last first"
    body = listed.json()
    assert body["total"] == len(ENDS) == _account_summary(the, token, 21, days="30").json()["pull_requests_reviewed"]["current"]
    (written,) = db.execute("SELECT count(*) FROM reviews WHERE installation_id = 21").fetchone()
    assert len(_list(the, token, 21, days="30").json()["items"]) == written > len(ENDS), \
        "control: the reviews list has a row a review, so the same pull requests are more rows there"
    pushed = _row(listed, "acme/api", 11)
    assert (pushed["reviews"], pushed["review_id"]) == (3, "a-api"), "its rounds counted, and the newest named"
    assert _same_instant(pushed["first_review_at"], _made(db, "a-api-first"))
    assert _same_instant(pushed["last_review_at"], _made(db, "a-api"))
    assert pushed["repository"] == {"repository_id": 501, "full_name": "acme/api"}
    assert pushed["merged_at"] is not None and pushed["closed_at"] is not None
    still = _row(listed, "acme/web", 12)
    assert (still["merged_at"], still["closed_at"]) == (None, None)
    shut = _row(listed, "acme/api", 16)
    assert shut["merged_at"] is None and shut["closed_at"] is not None


def test_a_comment_three_rounds_found_is_one_finding_of_its_pull_request(found):
    the, token = found
    pushed = _row(_pulls(the, token, 21), "acme/api", 11)
    assert pushed["findings"] == {"blocking": 1, "minor": 0, "suggestion": 0, "total": 1}
    assert pushed["at_merge"] == {"judged": 1, "changed": 0, "unchanged": 1, "unchanged_blocking": 1}
    rounds = [r["findings"]["total"] for r in _list(the, token, 21).json()["items"] if r["pr"] == 11]
    assert rounds == [1, 1, 1], "control: each of its three reviews counts the comment, so a sum of rows would say three"
    mixed = _row(_pulls(the, token, 21), "acme/api", 15)
    assert mixed["findings"] == {"blocking": 1, "minor": 1, "suggestion": 0, "total": 2}
    assert mixed["at_merge"] == {"judged": 2, "changed": 1, "unchanged": 1, "unchanged_blocking": 0}
    kept = _row(_pulls(the, token, 21), "acme/api", 18)
    assert kept["findings"]["total"] == 1, "a finding kept off the pull request is in no count"


def test_each_ending_is_decided_once_and_every_one_is_reached(found):
    the, token = found
    listed = _pulls(the, token, 21)
    assert {key: _row(listed, *key)["ending"] for key in ENDS} == ENDS
    assert set(ENDS.values()) == set(reviewed_pulls.ENDINGS), "the fixture reaches every ending there is"
    assert tuple(re.findall(r"'(\w+)'", reviewed_pulls._ENDING)) == reviewed_pulls.ENDINGS, \
        "the decision names the endings the module offers, in its order, and no other"
    unread = _row(listed, "acme/api", 17)
    assert unread["findings"] is None, "nobody read it: nothing found is not said of it"
    assert _row(listed, "acme/vault", 13)["findings"] == {"blocking": 0, "minor": 0, "suggestion": 0, "total": 0}, \
        "control: a pull request a review read and found nothing in has a measured zero"


def test_the_merge_check_s_silence_is_not_a_count_of_zero(found):
    the, token = found
    listed = _pulls(the, token, 21)
    said = {key: _row(listed, *key)["at_merge"] for key in ENDS}
    silent = [key for key, ending in ENDS.items() if ending in ("open", "closed", "clean", "not_run", "unread")]
    assert len(silent) == 6 and all(said[key] is None for key in silent), \
        "open, closed without merging, nothing posted, never read, merged and not checked: no word, so no count"
    assert _row(listed, "acme/api", 18)["findings"]["total"] == 1, \
        "control: the unread one HAS a finding on it, and nothing says it merged changed or unchanged"
    # one of acme/api#14's three has no word from the check: the two it read are counted, and the third is what is left
    partly = _row(listed, "acme/api", 14)
    assert partly["at_merge"] == {"judged": 2, "changed": 2, "unchanged": 0, "unchanged_blocking": 0}
    assert partly["findings"]["total"] == 3 and partly["ending"] == "fixed"


def test_partial_is_the_newest_review_that_ran(found):
    the, token = found
    listed = _pulls(the, token, 21)
    stopped = _row(listed, "acme/web", 15)
    assert (stopped["review_id"], stopped["reviews"], stopped["partial"]) == ("a-19-stopped", 3, True), \
        "its newest review stopped before running, and the newest that ran could not read every file"
    assert _row(listed, "acme/api", 11)["partial"] is False, "an old partial round says nothing once a later one ran whole"


def test_a_tab_counts_what_it_lists(found):
    the, token = found
    holds = {"all": list(ENDS), "open": [("acme/web", 12), ("acme/web", 15)],
             "critical": [("acme/api", 11), ("acme/api", 14), ("acme/api", 15), ("acme/api", 16)],
             "unchanged": [("acme/api", 11), ("acme/api", 15)], "partial": [("acme/web", 15)]}
    assert set(holds) == set(reviewed_pulls.TABS)
    for tab, keys in holds.items():
        listed = _pulls(the, token, 21, tab=tab)
        body = listed.json()
        assert _keys(listed) == keys, tab
        assert body["total"] == len(keys) == body["tabs"][tab], tab
        assert body["tabs"] == {name: len(rows) for name, rows in holds.items()}, "every tab's count rides with any tab"
    assert _keys(_pulls(the, token, 21)) == holds["all"], "no tab asked is every one"


def test_the_search_and_the_repository_narrow_the_list_and_its_tabs_alike(found):
    the, token = found
    one = _pulls(the, token, 21, q="acme/api#11")
    assert _keys(one) == [("acme/api", 11)]
    assert one.json()["tabs"] == {"all": 1, "open": 0, "critical": 1, "unchanged": 1, "partial": 0}
    web = _pulls(the, token, 21, repository="acme/web")
    assert _keys(web) == [("acme/web", 12), ("acme/web", 15)]
    assert web.json()["tabs"]["open"] == 2 and web.json()["total"] == 2
    assert web.json()["repositories"] == ["acme/api", "acme/vault", "acme/web"], "the repositories offered are the window's"
    assert _keys(_pulls(the, token, 21, repository="acme/web", tab="partial")) == [("acme/web", 15)]
    assert _keys(_pulls(the, token, 21, q="#15")) == [("acme/web", 15), ("acme/api", 15)], \
        "a number alone finds it in every repository, and each is its own row with its own findings"


def test_a_page_and_the_next_share_no_row(found):
    the, token = found
    pages = [_pulls(the, token, 21, page_size="4", page=str(n)) for n in (1, 2, 3)]
    assert [key for page in pages for key in _keys(page)] == list(ENDS)
    assert [len(_keys(page)) for page in pages] == [4, 4, 1]
    assert pages[0].json()["pages"] == 3 and pages[1].json()["page"] == 2
    past = _pulls(the, token, 21, page_size="4", page="9")
    assert past.json()["page"] == 3 and _keys(past) == [("acme/api", 18)], "a page past the last is the last"


def test_the_days_add_up_to_the_pull_requests_reviewed_each_by_its_ending(found, db):
    the, token = found
    body = _summary(the, token, 21, days="30").json()
    assert body["pull_requests_reviewed"] == _account_summary(the, token, 21, days="30").json()["pull_requests_reviewed"]
    today, first, newest, oldest = db.execute(
        "SELECT (now() AT TIME ZONE 'UTC')::date, ((now() - interval '30 days') AT TIME ZONE 'UTC')::date, "
        "((now() - interval '1 hour') AT TIME ZONE 'UTC')::date, ((now() - interval '50 hours') AT TIME ZONE 'UTC')::date"
    ).fetchone()
    days = body["by_day"]
    assert [dt.date.fromisoformat(d["day"]) for d in days] == [first + dt.timedelta(days=i)
                                                               for i in range((today - first).days + 1)], \
        "every day of the window, oldest first, the last one today"
    assert all(set(d["by_ending"]) == set(reviewed_pulls.ENDINGS) for d in days), "every ending is said on every day"
    counted = collections.Counter()
    for d in days:
        counted.update(d["by_ending"])
    assert +counted == collections.Counter(ENDS.values()), "each pull request once, by its ending"
    assert sum(counted.values()) == body["pull_requests_reviewed"]["current"] == len(ENDS)
    by_date = {dt.date.fromisoformat(d["day"]): d["by_ending"] for d in days}
    assert by_date[newest]["critical"] == 1, "acme/api#11 is in the day of its newest review"
    assert not any(by_date[oldest].values()), "and not in the day of its first, fifty hours back, where nothing else is"
    web = _summary(the, token, 21, days="30", repository="acme/web").json()
    assert sum(sum(d["by_ending"].values()) for d in web["by_day"]) == web["pull_requests_reviewed"]["current"] == 2
    api = _summary(the, token, 21, days="30", repository="acme/api").json()
    assert (api["open"]["count"], api["first_review_to_merge"]["measured"]) == (0, len(MERGED) - 1), \
        "the figures are the repository's too: both open ones are acme/web's, and acme/vault's merge is not acme/api's"
    week = _summary(the, token, 21, days="7").json()
    assert len(week["by_day"]) == 8, "seven days back from now touches eight dates"


def test_a_day_before_the_account_was_here_is_not_on_record(found, db):
    the, token = found
    db.execute("UPDATE installations SET installed_at = now() - interval '12 days' WHERE installation_id = 21")
    (here,) = db.execute("SELECT ((now() - interval '12 days') AT TIME ZONE 'UTC')::date").fetchone()
    days = _summary(the, token, 21, days="30").json()["by_day"]
    before = [d for d in days if dt.date.fromisoformat(d["day"]) < here]
    since = [d for d in days if dt.date.fromisoformat(d["day"]) >= here]
    assert len(before) > 10 and all(d["by_ending"] is None for d in before), \
        "nobody was looking on a day before the installation: no count at all, never zeros"
    assert since[0] == {"day": here.isoformat(), "by_ending": dict.fromkeys(reviewed_pulls.ENDINGS, 0)}, \
        "the day it was installed is on record, and nothing was reviewed in it"
    assert sum(sum(d["by_ending"].values()) for d in since) == len(ENDS), "control: the days it was here for hold them all"
    # installed again after it had reviewed: what it reviewed is still drawn, so the days go on adding up
    db.execute("UPDATE installations SET installed_at = now() WHERE installation_id = 21")
    again = _summary(the, token, 21, days="30").json()
    drawn = [d for d in again["by_day"] if d["by_ending"] is not None]
    assert sum(sum(d["by_ending"].values()) for d in drawn) == again["pull_requests_reviewed"]["current"] == len(ENDS)
    assert any(d["by_ending"] is None for d in again["by_day"])


def test_a_merge_is_timed_from_the_first_review_ever_and_said_over_a_floor(found, db, monkeypatch):
    the, token = found
    # `acme/api#14` was first reviewed forty days ago, before the thirty days asked for
    _review(db, 21, "a-14-first", "acme/api", 501, pr=14, hours_ago=40 * 24)
    # and another repository's pull request of the same number sixty days ago, which is not this one's first review
    _review(db, 21, "w-14", "acme/web", 502, pr=14, hours_ago=60 * 24)
    early = _row(_pulls(the, token, 21, days="30"), "acme/api", 14)
    assert early["reviews"] == 1 and _same_instant(early["first_review_at"], _made(db, "a-14-first")), \
        "the window holds one review of it, and it was first reviewed before the window"
    # merged just now, first reviewed 50, 3, 960, 6, 8 and 9 hours ago: the median of six is halfway between 8 and 9
    took = _summary(the, token, 21, days="30").json()["first_review_to_merge"]
    assert took == {"measured": len(MERGED), "median_s": None}, "under the floor it says how many it measured and no time"
    assert len(MERGED) == 6 < api_dashboard.FIX_FLOOR, "control: the floor is the dashboard's, and six is under it"
    monkeypatch.setattr(api_dashboard, "FIX_FLOOR", len(MERGED))
    took = _summary(the, token, 21, days="30").json()["first_review_to_merge"]
    assert took == {"measured": 6, "median_s": pytest.approx(8.5 * HOUR, abs=5)}
    monkeypatch.setattr(api_dashboard, "FIX_FLOOR", len(MERGED) + 1)
    assert _summary(the, token, 21, days="30").json()["first_review_to_merge"]["median_s"] is None
    # a pull request reviewed only after it merged has no time, and is in neither count
    monkeypatch.setattr(api_dashboard, "FIX_FLOOR", len(MERGED))
    _review(db, 21, "a-late", "acme/api", 501, pr=20, hours_ago=1)
    _ended(db, "acme/api", 20, minutes_ago=120)
    assert _row(_pulls(the, token, 21), "acme/api", 20)["ending"] == "clean", "control: it is listed, merged"
    assert _summary(the, token, 21, days="30").json()["first_review_to_merge"] == \
        {"measured": 6, "median_s": pytest.approx(8.5 * HOUR, abs=5)}


def test_the_open_ones_are_counted_with_the_first_review_of_the_oldest(found, db):
    the, token = found
    still = _summary(the, token, 21).json()["open"]
    assert still["count"] == 2 and _same_instant(still["oldest_first_review_at"], _made(db, "a-19-whole")), \
        "acme/web#15 was first reviewed twenty-six hours ago, before acme/web#12"
    _ended(db, "acme/web", 12)
    _ended(db, "acme/web", 15, was_merged=False)
    assert _summary(the, token, 21).json()["open"] == {"count": 0, "oldest_first_review_at": None}


def test_the_time_to_fix_is_the_dashboard_s(found, db):
    the, token = found
    db.execute("UPDATE findings f SET fixed_at = r.created_at + interval '2 hours' FROM reviews r "
               "WHERE r.review_id = f.review_id AND f.fingerprint = ANY(%s)", (["a-14-3", "a-14-4", "a-15-6"],))
    said = _summary(the, token, 21).json()["time_to_fix"]
    assert said == _dashboard(the, token, 21).json()["time_to_fix"] and said["measured"] == 3
    assert _summary(the, token, 21, repository="acme/web").json()["time_to_fix"]["measured"] == 0, \
        "and the repository's when one is asked: the three fixed ones are acme/api's"


def test_a_member_reads_the_pull_requests_github_shows_them(found):
    the, token = found
    listed = _pulls(the, token, 22)
    assert listed.json()["scope"] == {"kind": "visible", "state": "ok"}
    assert _keys(listed) == [("beta/site", 21), ("beta/site", 22)], "beta/secret's two are out of the member's sight"
    assert listed.json()["tabs"] == {"all": 2, "open": 2, "critical": 0, "unchanged": 0, "partial": 0}, \
        "and so is its partial review and its critical finding"
    assert listed.json()["repositories"] == ["beta/site"]
    summary = _summary(the, token, 22).json()
    assert sum(sum(d["by_ending"].values()) for d in summary["by_day"]) == summary["pull_requests_reviewed"]["current"] == 2
    assert summary["open"]["count"] == 2
    assert ("acme/vault", 13) in _keys(_pulls(the, token, 21)), "control: an owner reads the repositories GitHub hides from them"


def test_a_list_github_did_not_give_lists_nothing_and_counts_nothing(found):
    the, token = found
    the.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    listed = _pulls(the, token, 22).json()
    assert listed["scope"]["state"] == "unreadable"
    assert listed["items"] == [] and all(listed[k] is None for k in ("total", "pages", "tabs", "repositories"))
    summary = _summary(the, token, 22).json()
    assert summary["scope"]["state"] == "unreadable"
    assert all(summary[k] is None for k in ("pull_requests_reviewed", "by_day", "first_review_to_merge", "open",
                                            "time_to_fix")), summary
    assert _pulls(the, token, 21).json()["total"] == len(ENDS), "control: a read by an owner asks GitHub nothing"
    assert _summary(the, token, 21).json()["by_day"] is not None


def test_what_is_asked_is_what_the_lists_offer(found):
    the, token = found
    refused(_pulls(the, token, 21, days="14"), 400, "invalid_window")
    refused(_summary(the, token, 21, days="14"), 400, "invalid_window")
    refused(_pulls(the, token, 21, tab="merged"), 400, "validation_failed")
    refused(_pulls(the, token, 21, page_size="0"), 400, "validation_failed")
    refused(_pulls(the, token, 21, page="0"), 400, "validation_failed")
    assert the.get("/api/v1/installations/21/pulls").status_code == 401
    assert the.get("/api/v1/installations/21/pulls/summary").status_code == 401
    refused(_pulls(the, token, 23), 404, "not_found")
