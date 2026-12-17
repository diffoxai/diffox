"""An account's own page (`GET …/diary/people/{login}`) and what the people view says for the new console's Ekip, end to end
against the real schema and a fake GitHub, in `test_the_api_diary.py`'s world: the person signed in is `mert`, who
administers `acme` (21) and is a member of `beta` (22).

WHO MAY OPEN A PAGE: whoever manages the account, and the person themself. Everybody
else gets the answer a page that does not exist gets, and nothing is read for them.
"""
from __future__ import annotations

import collections
import datetime as dt

import pytest

from diffox.service import api_diary, diary_access, diary_analysis, diary_store, github
from tests.service import proto_seed
from tests.service.api_console import NOW, refused
from tests.service.test_the_api_diary import SEEDED, _get, _timeline, reviewed, world  # noqa: F401 - the fixtures

pytestmark = pytest.mark.usefixtures("_database_gate")

ME = "mert"


def _by(db, iid: int, repo: str, *, n: int, ago: dt.timedelta, login=None, name=None, kind: str = "feat",
        paths: tuple = ("src/app.py",)) -> None:
    """One merged pull request by the account `login` (or by somebody known only by `name`), by the recorder's own writer."""
    diary_store.write_change(db, diary_store.Change(
        installation_id=iid, repository_id=proto_seed.repo_id(repo), repo=repo, sha=f"{n:040x}", branch="main", kind="pr",
        state="final", source="live", pr_number=n, pending_pr=None, title=f"change {n:x}", author_login=login, author_name=name,
        author_is_bot=False, merged_by_login=None, occurred_at=NOW - ago, utc_offset=None, files_changed=len(paths), additions=3,
        deletions=1, paths=paths, change_kind=kind, review_id=None))


def _page(the, iid: int, login: str, **query) -> dict:
    answer = _get(the, f"{iid}/diary/people/{login}", **query)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _people(the, iid: int, **query) -> dict:
    answer = _get(the, f"{iid}/diary/insights/people", **query)
    assert answer.status_code == 200, answer.text
    return answer.json()["people"]


def _made(db, iid: int, login: str, period, repo=None) -> list:
    """`(sha, repository_id, change_kind, day)` of the changes the account made in the period, newest first, by the database."""
    return db.execute(
        "SELECT sha, repository_id, change_kind, (occurred_at AT TIME ZONE 'UTC')::date FROM changes WHERE installation_id = %s "
        "AND lower(author_login) = lower(%s) AND state = 'final' AND change_kind IS DISTINCT FROM 'auto' AND occurred_at >= %s "
        "AND occurred_at < %s AND repository_id = ANY(%s) ORDER BY occurred_at DESC, change_id DESC",
        (iid, login, period.start, period.end, [proto_seed.repo_id(r) for r in ((repo,) if repo else SEEDED)])).fetchall()


def test_a_page_opens_for_whoever_manages_the_account_and_for_the_person_and_for_nobody_else(reviewed, db, monkeypatch):  # noqa: F811
    _by(db, 22, "beta/site", n=0xE1, ago=dt.timedelta(hours=5), login="Mert")
    asked_github = []
    really = diary_access.visible_repositories
    monkeypatch.setattr(diary_access, "visible_repositories", lambda *a, **kw: asked_github.append(a[1]) or really(*a, **kw))
    # WHOEVER MANAGES `acme` OPENS ANYBODY'S
    theirs = _page(reviewed, 21, "someone")
    assert theirs["person"]["login"] == "someone" and theirs["person"]["changes"]["current"] == 1
    # A MEMBER OF `beta` OPENS THEIR OWN, however the login is cased, and it is spelled as the change spells it
    own = _page(reviewed, 22, ME)
    assert own["person"]["login"] == "Mert" and own["person"]["changes"]["current"] == 1
    assert _page(reviewed, 22, "MERT")["person"] == own["person"]
    # ... AND NOBODY ELSE'S, though the same person's changes are in the timeline every reader of the account reads. THE
    # REFUSAL COMES BEFORE ANYTHING IS READ: GitHub is not asked which repositories they see.
    assert asked_github == [21, 22, 22], "control: each page that opened asked GitHub once"
    refused(_get(reviewed, "22/diary/people/someone"), 404, "not_found")
    assert asked_github == [21, 22, 22], "nothing was asked for a reader who may not open the page"
    assert _timeline(reviewed, 22, days="30", who="someone").json()["matches"] == 1, \
        "control: the account has a change there, so the 404 is the gate and not an account with none"
    # NOTHING IS READ FOR A READER WHO MAY NOT: with GitHub silent the page they may open says so, and the one they may not is
    # the same 404 as before
    reviewed.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    silent = _get(reviewed, f"22/diary/people/{ME}").json()
    assert silent["state"] == "unreadable" and silent["person"] is None and silent["days"] is None
    refused(_get(reviewed, "22/diary/people/someone"), 404, "not_found")


def test_an_account_the_diary_holds_no_change_of_has_no_page(reviewed, db):  # noqa: F811
    bots = db.execute("SELECT DISTINCT author_login FROM changes WHERE installation_id = 21 AND change_kind = 'auto' "
                      "AND author_login IS NOT NULL").fetchall()
    assert bots, "control: the seed holds automatic accounts"
    _by(db, 21, "acme/api", n=0xE2, ago=dt.timedelta(hours=6), name="A Name")
    for login in ("nobody-at-all", bots[0][0], "A Name", "x" * 101):
        refused(_get(reviewed, f"21/diary/people/{login}"), 404, "not_found")
    refused(_get(reviewed, "23/diary/people/someone"), 404, "not_found")
    refused(_get(reviewed, "21/diary/people/someone", days="14"), 400, "invalid_window")
    refused(reviewed.get("/api/v1/installations/21/diary/people/someone"), 401, "unauthenticated")
    assert _page(reviewed, 21, "someone")["person"]["login"] == "someone", "control: an account with a change has one"


def test_a_page_counts_that_account_s_changes_of_the_period_and_where_they_are(world, db):  # noqa: F811
    # THE BUSIEST ACCOUNT WHOSE WORK IS OF MORE THAN ONE KIND, and one change of theirs in the other repository as well
    busiest = next(a["login"] for a in _people(world, 21, days="30")["accounts"] if a["kinds"]["fix"] and a["kinds"]["feat"])
    _by(db, 21, "acme/api", n=0xE4, ago=dt.timedelta(hours=2), login=busiest, kind="fix", paths=("app/models/post.rb",))
    for days in (7, 30, 90):
        cur, prev = diary_analysis.periods(NOW, days, 0)
        made = _made(db, 21, busiest, cur)
        body = _page(world, 21, busiest, days=str(days))
        person = body["person"]
        assert person["changes"]["current"] == len(made) > 0, days
        assert person["changes"]["previous"] == (None if days == 90 else len(_made(db, 21, busiest, prev))), days
        work = collections.Counter(k if k in ("fix", "feat") else "rest" for _sha, _rid, k, _day in made)
        assert person["kinds"] == {kind: work[kind] for kind in api_diary.WORK}, days
        assert [c["sha"] for c in person["newest"]] == [sha for sha, *_rest in made[:api_diary.PERSON_NAMED]], days
        by_repo = collections.Counter(rid for _sha, rid, _k, _day in made)
        assert [(r["repository"]["repository_id"], r["changes"]) for r in person["repositories"]] == sorted(
            by_repo.items(), key=lambda kv: -kv[1]), days
        for repo in person["repositories"]:
            on = collections.Counter(day.isoformat() for _sha, rid, _k, day in made if rid == repo["repository"]["repository_id"])
            assert repo["by_day"] == [on[day] for day in body["days"]], (days, repo["repository"])
            assert sum(repo["by_day"]) == repo["changes"] and len(repo["by_day"]) == days == len(body["days"])
    month = _page(world, 21, busiest, days="30")["person"]
    assert len(month["newest"]) == api_diary.PERSON_NAMED < month["changes"]["current"], "control: more changes than it names"
    assert [r["repository"]["full_name"] for r in month["repositories"]] == ["acme/web", "acme/api"], "busiest first, of two"
    assert sum(1 for kind in api_diary.WORK if month["kinds"][kind]) > 1, "control: more than one kind of work"
    # THE AREAS ARE THE ACCOUNT'S OWN, busiest first, as the people view names them; a fix is counted in each area it touched
    listed = next(a for a in _people(world, 21, days="30")["accounts"] if a["login"] == busiest)
    assert [a["area"] for a in month["areas"]][:len(listed["areas"])] == listed["areas"] and len(month["areas"]) > len(listed["areas"])
    assert all(0 <= a["fixes"] <= a["changes"] <= month["changes"]["current"] for a in month["areas"])
    assert any(a["fixes"] for a in month["areas"]) and any(a["fixes"] < a["changes"] for a in month["areas"])
    # ASKED OF ONE REPOSITORY, it is that repository's changes alone
    web = _page(world, 21, busiest, days="30", repository="acme/web")["person"]
    assert web["changes"]["current"] == len(_made(db, 21, busiest, diary_analysis.periods(NOW, 30, 0)[0], repo="acme/web"))
    assert [r["repository"]["full_name"] for r in web["repositories"]] == ["acme/web"]


def test_a_day_the_diary_does_not_hold_of_a_repository_is_no_day_without_a_change(reviewed, db):  # noqa: F811
    """`beta/site` was never read: the diary holds it from the first change it saw of it, three hours ago."""
    _by(db, 22, "beta/site", n=0xE1, ago=dt.timedelta(hours=1), login=ME)
    body = _page(reviewed, 22, ME, days="7")
    site, = body["person"]["repositories"]
    assert site["by_day"] == [None] * 6 + [1] and body["person"]["changes"] == {"current": 1, "previous": None}
    # THE BOUND IS THE REPOSITORY'S, NOT THE ACCOUNT'S: once the diary holds a change of somebody else's from two days ago, the
    # days since are days this account made no change on
    _by(db, 22, "beta/site", n=0xE5, ago=dt.timedelta(days=2), login="someone")
    assert _page(reviewed, 22, ME, days="7")["person"]["repositories"][0]["by_day"] == [None] * 4 + [0, 0, 1]
    # ... AND AN ACCOUNT WHOSE CHANGES ARE ALL OLDER THAN THE PERIOD AND THE ONE BEFORE STILL HAS A PAGE, with none in it
    _by(db, 21, "acme/api", n=0xE3, ago=dt.timedelta(days=20), login="earlier")
    earlier = _page(reviewed, 21, "earlier", days="7")["person"]
    assert earlier == {"login": "earlier", "changes": {"current": 0, "previous": 0}, "kinds": {"fix": 0, "feat": 0, "rest": 0},
                       "repositories": [], "areas": [], "newest": []}
    assert _page(reviewed, 21, "earlier", days="30")["person"]["changes"]["current"] == 1, "control: a longer period holds it"


def test_the_people_view_says_the_kind_of_work_what_is_automatic_and_how_much_three_accounts_made(world, db):  # noqa: F811
    cur = diary_analysis.periods(NOW, 30, 0)[0]
    people = _people(world, 21, days="30")
    assert len(people["accounts"]) > api_diary.CONCENTRATION_OF
    for account in people["accounts"]:
        made = _made(db, 21, account["login"], cur)
        work = collections.Counter(k if k in ("fix", "feat") else "rest" for _sha, _rid, k, _day in made)
        assert account["kinds"] == {kind: work[kind] for kind in api_diary.WORK}, account["login"]
        assert sum(account["kinds"].values()) == account["changes"] == len(made), account["login"]
    assert sum(1 for a in people["accounts"] if a["kinds"]["fix"]) > 1 and sum(1 for a in people["accounts"] if a["kinds"]["feat"]) > 1
    automatic, = db.execute(
        "SELECT count(*) FROM changes WHERE installation_id = 21 AND repository_id = ANY(%s) AND state = 'final' "
        "AND change_kind = 'auto' AND occurred_at >= %s AND occurred_at < %s",
        ([proto_seed.repo_id(n) for n in SEEDED], cur.start, cur.end)).fetchone()
    assert people["automatic"] == automatic > 0
    top = sorted((a["changes"] for a in people["accounts"]), reverse=True)[:3]
    assert people["concentration"] == {"accounts": 3, "share": {"part": sum(top), "whole": people["over"]}}
    assert sum(top) < people["over"], "control: more than three accounts made the work"
    # WHERE NO MORE THAN THREE ACCOUNTS MADE ANY, a share of everything says nothing, and none is said
    few = _people(world, 21, days="30", repository="acme/api")
    assert 0 < len(few["accounts"]) <= 3 and few["concentration"] is None


def test_the_people_view_says_whose_page_this_reader_may_open(reviewed, db):  # noqa: F811
    _by(db, 21, "acme/api", n=0xE2, ago=dt.timedelta(hours=6), name="A Name")
    _by(db, 22, "beta/site", n=0xE1, ago=dt.timedelta(hours=5), login="Mert")
    owner = {a["login"]: a["page"] for a in _people(reviewed, 21, days="30")["accounts"]}
    assert owner.pop("A Name") is False, "known only by a name: nobody's page, an owner's included"
    assert len(owner) > 3 and all(owner.values()), "whoever manages the account opens every account's page"
    member = {a["login"]: a["page"] for a in _people(reviewed, 22, days="30")["accounts"]}
    assert member == {"Mert": True, "someone": False}, "a member opens their own, and nobody else's"
    for login, opens in member.items():
        assert (_get(reviewed, f"22/diary/people/{login}").status_code == 200) is opens, "the flag is the page's own gate"
