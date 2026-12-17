"""The API's reviews (`api_reviews`): the list, its CSV, one review and its findings, end to end against the real schema and
a fake GitHub (`tests/service/api_console.py`).

The fake GitHub signs in user 7, `mert`, who administers `acme` (21), which makes them its owner, and is a member of
`beta` (22). `acme` has `api` and `web`, which the person reaches, and `vault`, which only the App does. `beta` has `site`,
which the person reaches, and `secret`, which they do not; each of the two also has a review recorded before repository
ids were (`repository_id` NULL), found by its name.
"""
from __future__ import annotations

import csv
import io
import json

import pytest

from diffox import pricing
from diffox.service import api, api_reviews, console, console_reviews, github, metrics, posted, products, records
from tests.service.api_console import Console, refused, settings_for

pytestmark = pytest.mark.usefixtures("_database_gate")

ME = "mert"
#: Written into a finding kept off the pull request, its file and its text: no answer may carry it.
HELD = "held-9f3c1e-marker"
#: Written into the shown finding's file beside it: the positive control that a search of the answers can see one.
SHOWN = "shown-4b7d2a-marker"
#: The file of the finding on the repository GitHub keeps from the member.
SECRET_FILE = "secret/keys.py"


def _account(db, installation_id: int, login: str) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status, installed_at) "
               "VALUES (%s, %s, 'allowed', now() - interval '60 days')", (installation_id, login))


def _review(db, installation_id: int, review_id: str, repo: str, repository_id, *, pr: int = 1, hours_ago: int = 1,
            completed: bool = True, partial: bool = False, funnel: str = "{}", usage=None, price_version=None,
            seconds=None) -> None:
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, repository_id, pr, head_sha, funnel, usage, "
               "completed, partial, price_version, seconds, dollars, created_at) "
               "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s, 0.4321, "
               "now() - make_interval(hours => %s))",
               (review_id, installation_id, repo, repository_id, pr, f"head-{review_id}", funnel,
                None if usage is None else json.dumps(usage), completed, partial, price_version, seconds, hours_ago))


def _finding(db, review_id: str, n: int, *, file: str, severity: str = "high", published: bool = True, held_by=None,
             claim: str = "a claim", line: int = 10, lens: str = "lite:security") -> None:
    db.execute("INSERT INTO findings (review_id, fingerprint, file, line, category, lens, severity, confidence, published, "
               "comment_id, held_by, claim) VALUES (%s, %s, %s, %s, 'x', %s, %s, 0.9, %s, %s, %s, %s)",
               (review_id, f"{review_id}-{n}", file, line, lens, severity, published,
                7000 + n if published else None, held_by, claim))


def _world(db, **settings_over) -> tuple[Console, str]:
    the = Console(db, settings=settings_for(**settings_over))
    the.github.install(21, "acme", role="admin")
    the.github.install(22, "beta", role="member")
    for iid, login in ((21, "acme"), (22, "beta")):
        _account(db, iid, login)
    the.github.repository(21, 501, "acme/api")
    the.github.repository(21, 502, "acme/web")
    the.github.repository(21, 503, "acme/vault", person=False)
    the.github.repository(22, 601, "beta/site")
    the.github.repository(22, 602, "beta/secret", person=False)
    _review(db, 21, "a-api", "acme/api", 501, pr=11, hours_ago=1)
    _review(db, 21, "a-web", "acme/web", 502, pr=12, hours_ago=2)
    _review(db, 21, "a-vault", "acme/vault", 503, pr=13, hours_ago=3)
    _review(db, 22, "b-site", "beta/site", 601, pr=21, hours_ago=1)
    _review(db, 22, "b-site-old", "beta/site", None, pr=22, hours_ago=2)
    _review(db, 22, "b-secret", "beta/secret", 602, pr=23, hours_ago=3, partial=True)
    _review(db, 22, "b-secret-old", "Beta/Secret", None, pr=24, hours_ago=4)
    _finding(db, "b-secret", 1, file="secret/keys.py", severity="critical")
    _finding(db, "b-site", 2, file="site/app.py", severity="medium")
    return the, the.tokens()["access_token"]


def _as(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _list(the: Console, token: str, installation_id: int, **query):
    return the.get(f"/api/v1/installations/{installation_id}/reviews", headers=_as(token), params=query)


def _csv(the: Console, token: str, installation_id: int, **query):
    return the.get(f"/api/v1/installations/{installation_id}/reviews.csv", headers=_as(token), params=query)


def _one(the: Console, token: str, installation_id: int, review_id: str, tail: str = ""):
    return the.get(f"/api/v1/installations/{installation_id}/reviews/{review_id}{tail}", headers=_as(token))


def _findings(the: Console, token: str, installation_id: int, **query):
    return the.get(f"/api/v1/installations/{installation_id}/findings", headers=_as(token), params=query)


def _summary(the: Console, token: str, installation_id: int, **query):
    return the.get(f"/api/v1/installations/{installation_id}/summary", headers=_as(token), params=query)


def _ids(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["review_id"] for item in response.json()["items"]]


def _sheet_ids(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [line["review_id"] for line in csv.DictReader(io.StringIO(response.text))]


def _person_list_asked(the: Console, installation_id: int) -> list[str]:
    return [path for path in the.github.requested if path.startswith(f"/user/installations/{installation_id}/")]


# ---- who reads what ----------------------------------------------------------------------------------------------


def test_an_owner_reads_every_review_and_a_member_only_what_github_shows_them(db):
    the, token = _world(db)
    owner = _list(the, token, 21)
    assert _ids(owner) == ["a-api", "a-web", "a-vault"], "an owner reads every repository, the App's alone included"
    assert owner.json()["scope"] == {"kind": "account", "state": "ok"}
    assert owner.json()["repositories"] == ["acme/api", "acme/vault", "acme/web"]
    assert _person_list_asked(the, 21) == [], "a read by an owner asks GitHub nothing"

    # A REVIEW RECORDED BEFORE IDS WERE, UNDER ANOTHER SPELLING OF THE NAME, is the same repository (GitHub's names are
    # case-insensitive); one whose id is ANOTHER repository's is not, whatever name it was recorded under.
    _review(db, 22, "b-site-case", "Beta/Site", None, pr=26, hours_ago=5)
    _review(db, 22, "b-site-other", "beta/site", 604, pr=27, hours_ago=6)
    member = _list(the, token, 22)
    assert _ids(member) == ["b-site", "b-site-old", "b-site-case"], \
        "a member reads the repository GitHub shows them, by its id and, before ids were recorded, by its name"
    body = member.json()
    assert body["scope"] == {"kind": "visible", "state": "ok"}
    assert body["total"] == 3 and body["tabs"] == {"all": 3, "critical": 0, "unchanged": 0, "partial": 0}, \
        "a count says no more than the list beneath it: the hidden repository's partial, critical review is in none"
    assert body["repositories"] == ["Beta/Site", "beta/site"]
    assert [item["repository"] for item in body["items"]] == [
        {"repository_id": 601, "full_name": "beta/site"}, {"repository_id": None, "full_name": "beta/site"},
        {"repository_id": None, "full_name": "Beta/Site"}]
    assert "secret" not in member.text.lower()
    assert _person_list_asked(the, 22), "control: the member's list was asked of GitHub with their own token"
    assert member.headers["cache-control"] == "no-store"


def test_a_hidden_repository_answers_as_one_that_does_not_exist(db):
    the, token = _world(db)
    for asked in ("beta/secret", "beta/no-such-repository"):
        filtered = _list(the, token, 22, repository=asked)
        assert _ids(filtered) == [] and filtered.json()["total"] == 0, asked
        assert filtered.json()["repositories"] == ["beta/site"], "the name asked is not echoed among the choices"
    assert _ids(_list(the, token, 22, repository="beta/site")) == ["b-site", "b-site-old"], "control: the filter selects"
    for rid in ("b-secret", "b-secret-old", "no-such-review"):
        refused(_one(the, token, 22, rid), 404, "not_found")
        refused(_one(the, token, 22, rid, "/findings"), 404, "not_found")
    assert _one(the, token, 22, "b-site").status_code == 200, "control: a visible review is read"
    assert _one(the, token, 21, "a-vault").status_code == 200, "control: an owner reads the App's repository too"
    refused(_one(the, token, 21, "b-site"), 404, "not_found")
    assert _sheet_ids(_csv(the, token, 22)) == ["b-site", "b-site-old"]
    assert _sheet_ids(_csv(the, token, 21)) == ["a-api", "a-web", "a-vault"]
    assert _csv(the, token, 22).headers[api.SCOPE_HEADER] == "ok", "a member's list read whole says so beside the sheet"


def test_a_list_github_did_not_give_is_said_and_never_counted_as_zero(db):
    the, token = _world(db)
    the.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    member = _list(the, token, 22)
    assert member.status_code == 200, member.text
    body = member.json()
    assert body["scope"] == {"kind": "visible", "state": "unreadable"}
    assert body["items"] == [] and body["total"] is None and body["tabs"] is None and body["repositories"] is None, \
        "nothing is listed, and nothing is counted: an unknown list is not a list of none"
    sheet = _csv(the, token, 22)
    refused(sheet, 503, "github_unavailable")
    assert sheet.headers["retry-after"] == str(api_reviews.GITHUB_RETRY_S)
    refused(_one(the, token, 22, "b-site"), 503, "github_unavailable")
    refused(_one(the, token, 22, "b-site", "/findings"), 503, "github_unavailable")
    assert _ids(_list(the, token, 21)) == ["a-api", "a-web", "a-vault"], \
        "control: a read by an owner asks GitHub nothing"


def test_a_list_github_went_on_past_is_read_as_far_as_it_was_read(db, monkeypatch):
    the, token = _world(db)
    the.github.repository(22, 603, "beta/docs")
    _review(db, 22, "b-docs", "beta/docs", 603, pr=25, hours_ago=1)
    monkeypatch.setattr(github, "REPO_PAGES", 1)
    monkeypatch.setattr(github, "REPO_PER_PAGE", 1)
    member = _list(the, token, 22)
    assert member.json()["scope"] == {"kind": "visible", "state": "cut"}
    assert _ids(member) == ["b-site", "b-site-old"], "what GitHub did not list is not read, never widened to everything"
    # THE SHEET SAYS SO TOO, beside its file: it holds the same reviews and no more, and a sheet has no body to say it in
    sheet = _csv(the, token, 22)
    assert sheet.status_code == 200 and _sheet_ids(sheet) == ["b-site", "b-site-old"]
    assert sheet.headers[api.SCOPE_HEADER] == "cut"
    assert _csv(the, token, 21).headers[api.SCOPE_HEADER] == "ok", "control: an owner's sheet is of the whole account"


#: What a browser lets a page on another origin read of an answer without being told it may (the CORS-safelisted
#: response headers of the Fetch standard): everything else an answer says in a header must be named in
#: `Access-Control-Expose-Headers`.
_SAFELISTED = {"cache-control", "content-language", "content-length", "content-type", "expires", "last-modified", "pragma"}
#: The headers of an answer that say nothing a console reads: the connection's own, and the CORS answer itself.
_NOT_SAID = {"vary", "access-control-allow-origin", "access-control-expose-headers"}


def test_everything_the_sheet_says_in_a_header_reaches_a_console_on_another_origin(db):
    """A console is a page on another origin, and a browser hands it `null` for a header the answer did not expose. The
    sheet says its name and its scope in headers, so each must be exposed: DERIVED FROM THE ANSWER'S OWN HEADERS, so a header
    added to the sheet later is held to the same."""
    the, token = _world(db)
    origin = settings_for().console_origins[0]
    sheet = the.get("/api/v1/installations/21/reviews.csv", headers={**_as(token), "Origin": origin})
    assert sheet.status_code == 200 and sheet.headers["access-control-allow-origin"] == origin, "control: a console's origin"
    exposed = {name.strip().lower() for name in sheet.headers["access-control-expose-headers"].split(",")}
    said = {name.lower() for name in sheet.headers} - _SAFELISTED - _NOT_SAID
    assert {api.SCOPE_HEADER.lower(), "content-disposition"} <= said, "control: the sheet says both in headers"
    assert said <= exposed, f"a console on another origin cannot read {sorted(said - exposed)}"

def test_the_console_s_reads_take_the_same_scope(db):
    """`records.review_list` is today's İncelemeler's read as well as the API's: its repositories, rows and counts all
    narrow under one scope, and with none it reads what it always read."""
    _world(db)
    scope = records.RepoScope.of([github_repo(601, "beta/site")])
    listed = records.review_list(db, 22, days=30, size=25, scope=scope)
    assert [row[14] for row in listed.rows] == ["b-site", "b-site-old"] and listed.total == 2
    assert listed.repos == ["beta/site"] and listed.chips[""] == 2 and listed.chips["partial"] == 0
    whole = records.review_list(db, 22, days=30, size=25)
    assert whole.total == 4 and whole.repos == ["Beta/Secret", "beta/secret", "beta/site"], "control: unscoped, all of it"
    assert records.review_for(db, 22, "b-secret", scope=scope) is None
    assert records.review_for(db, 22, "b-secret") is not None, "control: the review is there"


def test_the_scope_reads_nothing_for_no_repository_and_everything_for_none():
    assert records.scope_where(None) == ("", [])
    assert records.scope_where(records.NO_REPOSITORIES) == (" AND FALSE", [])
    clause, args = records.scope_where(records.RepoScope.of([github_repo(601, "Beta/Site")]))
    assert "ANY" in clause and args == [[601], ["beta/site"]], "names are matched lower-cased, as the column is read"


def github_repo(repository_id: int, full_name: str):
    from diffox.service.diary_access import Repo  # noqa: PLC0415
    return Repo(repository_id, full_name, None)


def test_an_account_the_sign_in_does_not_hold_and_a_missing_token_are_refused(db):
    the, token = _world(db)
    refused(_list(the, token, 99), 404, "not_found")
    refused(_one(the, token, 99, "a-api"), 404, "not_found")
    refused(the.get("/api/v1/installations/21/reviews"), 401, "unauthenticated")
    refused(the.get("/api/v1/installations/21/reviews.csv"), 401, "unauthenticated")


# ---- what is never said -------------------------------------------------------------------------------------------


def test_a_finding_kept_off_the_pull_request_is_neither_said_nor_counted(db):
    the, token = _world(db)
    _review(db, 21, "a-held", "acme/api", 501, pr=14, hours_ago=0)
    _finding(db, "a-held", 10, file=f"src/{SHOWN}.py", severity="critical")
    _finding(db, "a-held", 11, file=f"src/{HELD}-declined.py", held_by=records.DECLINED, claim=f"text {HELD}")
    _finding(db, "a-held", 12, file=f"src/{HELD}-waiting.py", published=False, claim=f"text {HELD}")
    answers = [_list(the, token, 21), _csv(the, token, 21), _one(the, token, 21, "a-held"),
               _one(the, token, 21, "a-held", "/findings"), _findings(the, token, 21), _summary(the, token, 21)]
    for answer in answers:
        assert answer.status_code == 200, answer.text
        assert HELD not in answer.text, answer.request.url
    assert SHOWN in answers[3].text, "positive control: the shown finding's file is found where it belongs"
    assert SHOWN in answers[4].text, "positive control: and in Bulgular's list"
    assert answers[4].json()["total"] == 1 and answers[4].json()["counts"]["classes"]["all"] == 1
    assert answers[5].json()["findings_on_prs"]["current"] == 1 and answers[5].json()["by_class"]["blocking"] == 1

    row = [item for item in answers[0].json()["items"] if item["review_id"] == "a-held"][0]
    assert row["findings"] == {"blocking": 1, "minor": 0, "suggestion": 0, "total": 1}
    assert answers[2].json()["posted"]["count"] == 1
    assert [f["finding_ref"].split(":")[0] for f in answers[3].json()["items"]] == ["a-held"]
    sheet = [line for line in csv.DictReader(io.StringIO(answers[1].text)) if line["review_id"] == "a-held"][0]
    assert sheet["published"] == "1" and "found" not in sheet and "dollars" not in sheet, sheet
    assert answers[0].json()["tabs"]["critical"] == 1, "the critical tab counts the shown critical finding alone"


def test_a_review_says_how_it_ran_in_counts_and_never_what_it_cost(db):
    the, token = _world(db)
    ultra = pricing.book_for_arm(products.ARM_OF[products.ULTRA])
    _review(db, 21, "a-ran", "acme/web", 502, pr=15, hours_ago=0, seconds=93.6, price_version=ultra.tag,
            funnel=json.dumps({"lenses_run": 14, "raw_candidates": 5, "after_corridor": 4, "spec_source": "CLAUDE.md",
                               "spec_rules": 0, "settled": None,
                               "context_delivery": {"files_delivered": ["a.py"], "files_lost": ["c.py"]}}),
            usage={"lens_failures": [["security", "timeout"]], "coverage": {"files_in_diff": 4, "files_with_context": 4,
                                                                            "files_without_context": ["d.py"]},
                   "corridor_failures": [], "stages": {"engine": {"dollars": 0.2, "calls": 20}}})
    _finding(db, "a-ran", 20, file="web/a.py", severity="medium", line=7)
    answer = _one(the, token, 21, "a-ran")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["product"] == products.ULTRA and body["took_s"] == 94 and body["state"] == "finished"
    assert body["repository"] == {"repository_id": 502, "full_name": "acme/web"}
    assert body["notice"] == {"code": "partial"}, "a review that lost an agent says part of it was not completed"
    assert body["details"]["agents"] == {"ran": 14, "did_not_run": 1} and body["details"]["files_not_read"] is None
    assert "security" not in json.dumps(body["details"]) and "timeout" not in answer.text, "never which agent"
    assert body["details"]["files_read"] == {"read": 2, "of": 4}, "d.py never collected, c.py cut"
    assert body["details"]["model_calls"] == {"count": 20, "at_least": False}
    assert body["details"]["verification"] == "completed"
    assert body["details"]["rules_file"] == {"state": "found", "path": "CLAUDE.md", "rules_read": 0}
    assert body["posted"] == {"count": 1, "positive_reactions": None}, "no reaction scan read it: nobody was asked"
    assert "0.4321" not in answer.text and "dollars" not in answer.text and "price" not in answer.text
    findings = _one(the, token, 21, "a-ran", "/findings").json()["items"]
    assert findings == [{"finding_ref": findings[0]["finding_ref"], "severity": "minor", "category": "security",
                         "file": "web/a.py", "line": 7, "end_line": None,
                         "comment_url": "https://github.com/acme/web/pull/15#discussion_r7020", "outcome": "open",
                         "reactions": {"up": None, "down": None}}]


def test_a_review_with_no_agents_names_the_files_it_could_not_read(db):
    the, token = _world(db)
    _review(db, 21, "a-units", "acme/api", 501, pr=16, hours_ago=0,
            funnel=json.dumps({"units": 2, "dead_unit_files": {"lite unit 1": ["api/slow.py"]}}),
            usage={"lens_failures": [["lite unit 1", "timeout"]]})
    body = _one(the, token, 21, "a-units").json()
    assert body["notice"] == {"code": "files_not_read", "files": ["api/slow.py"]}
    assert body["details"]["agents"] is None and body["details"]["files_not_read"] == 1
    assert "lite unit" not in json.dumps(body)


# ---- the console's own numbers ------------------------------------------------------------------------------------


def test_an_owner_reads_the_numbers_todays_console_reads(db):
    the, token = _world(db)
    _review(db, 21, "a-partial", "acme/api", 501, pr=17, hours_ago=5, partial=True)
    _finding(db, "a-partial", 30, file="api/x.py", severity="critical")
    for query in ({}, {"status": "partial"}, {"repository": "acme/api"}, {"q": "#17"}, {"days": "7"}):
        answer = _list(the, token, 21, **query).json()
        days = int(query["days"]) if "days" in query else api_reviews.DEFAULT_DAYS
        listed = records.review_list(db, 21, days=days, repo=query.get("repository", ""),
                                     status=query.get("status", ""), q=query.get("q", ""), size=25)
        rows = [console_reviews.ReviewRow.of(found) for found in listed.rows]
        found = posted.by_review(db, [r.review_id for r in rows])
        assert answer["total"] == listed.total and answer["pages"] == listed.pages, query
        assert answer["tabs"] == {"all": listed.chips[""], "critical": listed.chips["critical"],
                                  "unchanged": listed.chips["unchanged"], "partial": listed.chips["partial"]}, query
        assert [(i["review_id"], i["findings"]["total"] if i["findings"] else None) for i in answer["items"]] == \
            [(r.review_id, found[r.review_id].shown if r.completed else None) for r in rows], query
    assert _ids(_list(the, token, 21, status="partial")) == ["a-partial"], "control: the filters narrow"
    assert _ids(_list(the, token, 21, q="#17")) == ["a-partial"]


def test_a_filter_the_list_does_not_offer_is_refused_and_never_widened(db):
    the, token = _world(db)
    refused(_list(the, token, 21, days="14"), 400, "invalid_window")
    refused(_list(the, token, 21, days="thirty"), 400, "invalid_window")
    refused(_list(the, token, 21, status="held"), 400, "validation_failed")
    refused(_csv(the, token, 21, status="clean"), 400, "validation_failed")
    for bad in ({"page": "0"}, {"page": "x"}, {"page_size": "0"}, {"page_size": "101"}):
        refused(_list(the, token, 21, **bad), 400, "validation_failed")
    # A SEARCH LONGER THAN A SEARCH BOX TAKES, OR WITH A NUL, IS REFUSED, NEVER CUT: a search cut short finds more than the one
    # asked (`api_reviews.search`).
    for door in (_list, _csv, _findings):
        for q in ("x" * (records.SEARCH_MAX + 1), "vault\x00"):
            answer = door(the, token, 21, q=q)
            refused(answer, 400, "validation_failed")
            assert answer.json()["fields"] == [{"name": "q", "code": "invalid"}], (door.__name__, q)
        assert door(the, token, 21, q="x" * records.SEARCH_MAX).status_code == 200, \
            ("control: a search as long as a search box takes is searched whole", door.__name__)
    paged = _list(the, token, 21, page_size="2", page="9").json()
    assert (paged["page"], paged["pages"], [i["review_id"] for i in paged["items"]]) == (2, 2, ["a-vault"]), \
        "a page past the last answers the last, and says which"


def test_a_review_that_ended_without_running_says_why_in_the_apis_words(db):
    assert set(api_reviews._STOPPED) == set(records.SETTLEMENTS) | {"abandoned"}, \
        "every ending a writer stores has a word, as `console_reviews.settled_word` has"
    assert api_reviews.state_of("capped", False, None) == ("stopped", "limit_reached")
    assert api_reviews.state_of("no-writer-knows-this", False, None) == ("stopped", api_reviews.NOTHING_POSTED)
    assert api_reviews.state_of(None, False, None) == ("running", None)
    assert api_reviews.state_of(None, True, True) == ("partial", None)
    assert api_reviews.state_of(None, True, False) == ("finished", None)
    the, token = _world(db)
    _review(db, 21, "a-capped", "acme/api", 501, pr=18, hours_ago=0, completed=False,
            funnel=json.dumps({"settled": "capped"}))
    row = [i for i in _list(the, token, 21).json()["items"] if i["review_id"] == "a-capped"][0]
    assert (row["state"], row["stopped_because"], row["findings"]) == ("stopped", "limit_reached", None)


# ---- Bulgular and the figures -------------------------------------------------------------------------------------


def _findings_world(db):
    """`_world`, with findings on `acme`'s reviews of every class, two categories, and outcomes of each kind: `a-web`'s pull
    request merged, one of its findings changed before the merge and one unchanged."""
    the, token = _world(db)
    _finding(db, "a-api", 30, file="api/auth.py", severity="critical")
    _finding(db, "a-api", 31, file="api/views.py", severity="low", lens="lite:tests")
    _finding(db, "a-web", 32, file="web/page.py", severity="medium")
    _finding(db, "a-web", 33, file="web/form.py", severity="critical")
    db.execute("UPDATE reviews SET merged_at = now() WHERE review_id = 'a-web'")
    db.execute("UPDATE findings SET at_merge = 'changed' WHERE fingerprint = 'a-web-32'")
    db.execute("UPDATE findings SET at_merge = 'unchanged' WHERE fingerprint = 'a-web-33'")
    return the, token


def test_an_owner_reads_bulgular_as_todays_console_reads_it(db):
    the, token = _findings_world(db)
    for query in ({}, {"class": "blocking"}, {"outcome": "open"}, {"outcome": "unchanged"}, {"category": "tests"},
                  {"q": "api/"}, {"repository": "acme/web"}, {"page_size": "1", "page": "2"}):
        answer = _findings(the, token, 21, **query)
        assert answer.status_code == 200, (query, answer.text)
        body = answer.json()
        chosen = {"cls": query.get("class", ""), "outcome_": query.get("outcome", ""), "cat": query.get("category", ""),
                  "q": query.get("q", "")}
        pop = posted.Population(21, 30, query.get("repository", ""))
        tally = posted.tally(db, pop, **chosen)
        size = int(query.get("page_size", api_reviews.PAGE_SIZE))
        page = min(int(query.get("page", 1)), max(1, -(-tally.shown // size)))
        rows = posted.listed(db, pop, **chosen, limit=size, offset=(page - 1) * size)
        assert body["total"] == tally.shown and body["page"] == page, query
        assert [i["finding_ref"] for i in body["items"]] == [f"{f.review_id}:{f.seq}" for f in rows], query
        assert body["counts"]["classes"] == {"all": tally.classes[""], **{w: tally.classes[w] for w in
                                                                           ("blocking", "minor", "suggestion")}}, query
        assert body["counts"]["outcomes"] == {"all": tally.outcomes[""], **{o: tally.outcomes[o] for o in
                                                                             posted.OUTCOMES}}, query
        assert body["counts"]["categories"] == [{"category": k, "count": n} for k, n in tally.categories], query
    first = _findings(the, token, 21).json()["items"][0]
    assert set(first) == {"finding_ref", "severity", "category", "file", "line", "end_line", "comment_url", "outcome",
                          "reactions", "review_id", "repository", "pr", "created_at"}
    assert first["repository"]["repository_id"] in (501, 502), "each finding names its repository by its id too"
    assert _findings(the, token, 21, **{"class": "blocking"}).json()["total"] == 2, "control: the filters narrow"
    assert _findings(the, token, 21, outcome="unchanged").json()["items"][0]["file"] == "web/form.py"


def test_a_member_s_findings_and_figures_hold_only_what_github_shows_them(db):
    the, token = _world(db)
    body = _findings(the, token, 22).json()
    assert [i["file"] for i in body["items"]] == ["site/app.py"] and SECRET_FILE not in json.dumps(body)
    assert body["counts"]["classes"] == {"all": 1, "blocking": 0, "minor": 1, "suggestion": 0}
    assert body["repositories"] == ["beta/site"]
    figures = _summary(the, token, 22).json()
    assert figures["pull_requests_reviewed"]["current"] == 2 and figures["findings_on_prs"]["current"] == 1
    assert figures["by_class"] == {"blocking": 0, "minor": 1, "suggestion": 0}, "the hidden critical finding is in none"
    assert figures["scope"] == {"kind": "visible", "state": "ok"}


def test_an_unread_list_counts_nothing_in_bulgular_and_the_figures(db):
    the, token = _world(db)
    the.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    body = _findings(the, token, 22).json()
    assert body["scope"]["state"] == "unreadable"
    assert body["items"] == [] and body["total"] is None and body["counts"] is None and body["repositories"] is None
    figures = _summary(the, token, 22).json()
    assert figures["scope"]["state"] == "unreadable"
    assert all(figures[name] is None for name in ("pull_requests_reviewed", "findings_on_prs", "by_class",
                                                  "critical_merged_unchanged", "fixed_before_merge",
                                                  "fixed_before_merge_previous", "positive_reaction")), figures
    assert _summary(the, token, 21).json()["pull_requests_reviewed"]["current"] == 3, "control: an owner is not asked"


def test_the_figures_are_todays_console_s_and_say_what_each_share_is_of(db):
    the, token = _findings_world(db)
    for days, repository in ((30, ""), (7, "acme/web"), (90, "")):
        figures = _summary(the, token, 21, days=str(days), repository=repository).json()
        pop = posted.Population(21, days, repository)
        tally = posted.tally(db, pop)
        reviewed = metrics.pull_requests_reviewed(db, installation_id=21, days=days, repo=repository)
        assert figures["pull_requests_reviewed"]["current"] == reviewed, (days, repository)
        assert figures["findings_on_prs"]["current"] == tally.classes[""], (days, repository)
        assert figures["critical_merged_unchanged"] == tally.critical_unchanged
        changed, judged = tally.fixed
        assert figures["fixed_before_merge"] == ({"numerator": changed, "denominator": judged} if judged else None)
    whole = _summary(the, token, 21).json()
    assert whole["fixed_before_merge"] == {"numerator": 1, "denominator": 2}, "one of the two the merge check read"
    assert whole["positive_reaction"] is None, "no reaction scan read any: nobody was asked, never 0 of N"
    assert whole["critical_merged_unchanged"] == 1


def test_the_window_before_is_counted_only_where_the_account_was_here_for_all_of_it(db):
    the, token = _world(db)
    installed = db.execute("SELECT installed_at FROM installations WHERE installation_id = 21").fetchone()[0]
    for days in (7, 30, 90):
        figures = _summary(the, token, 21, days=str(days)).json()
        on_record = console._window_before_on_record(installed, the.clock(), days)
        assert (figures["pull_requests_reviewed"]["previous"] is not None) is on_record, days
        assert (figures["findings_on_prs"]["previous"] is not None) is on_record, days
    assert _summary(the, token, 21, days="7").json()["pull_requests_reviewed"]["previous"] == 0, \
        "control: a window on record is counted, and nothing was reviewed in it"
    assert _summary(the, token, 21, days="90").json()["pull_requests_reviewed"]["previous"] is None


def test_the_share_fixed_before_the_merge_is_said_for_the_window_before_too(db):
    the, token = _world(db)
    # in the seven days before the last seven: three findings the merge check read, two of them fixed before the merge
    _review(db, 21, "a-earlier-1", "acme/api", 501, pr=41, hours_ago=24 * 9)
    _review(db, 21, "a-earlier-2", "acme/api", 501, pr=42, hours_ago=24 * 10)
    # and one from before the account was installed, in the ninety days before the last ninety
    _review(db, 21, "a-long-ago", "acme/api", 501, pr=43, hours_ago=24 * 100)
    for review, n, at_merge in (("a-earlier-1", 61, "changed"), ("a-earlier-1", 62, "unchanged"),
                                ("a-earlier-2", 63, "changed"), ("a-long-ago", 64, "changed")):
        _finding(db, review, n, file="src/earlier.py")
        db.execute("UPDATE findings SET at_merge = %s WHERE fingerprint = %s", (at_merge, f"{review}-{n}"))
    week = _summary(the, token, 21, days="7").json()
    assert week["fixed_before_merge_previous"] == {"numerator": 2, "denominator": 3}
    assert week["fixed_before_merge"] is None, "control: it is the window before's share, and this window has none"
    quarter = _summary(the, token, 21, days="90").json()
    assert quarter["fixed_before_merge_previous"] is None, "a window the account was not here for is not counted"
    db.execute("UPDATE installations SET installed_at = now() - interval '200 days' WHERE installation_id = 21")
    assert _summary(the, token, 21, days="90").json()["fixed_before_merge_previous"] == {"numerator": 1, "denominator": 1}, \
        "control: the same findings are counted once that window is on record"
    db.execute("UPDATE findings SET at_merge = NULL WHERE review_id IN ('a-earlier-1', 'a-earlier-2')")
    assert _summary(the, token, 21, days="7").json()["fixed_before_merge_previous"] is None, \
        "a window in which the merge check read nothing has no share, never 0 of 0"


def test_bulgular_refuses_a_control_it_does_not_offer(db):
    the, token = _world(db)
    for bad in ({"class": "held"}, {"outcome": "merged"}, {"category": "style"}, {"days": "14"}, {"page_size": "101"}):
        answer = _findings(the, token, 21, **bad)
        assert answer.status_code == 400, (bad, answer.text)
    refused(_summary(the, token, 21, days="14"), 400, "invalid_window")
    assert _findings(the, token, 21, category="uncategorised").status_code == 200, "control: a category it offers"
