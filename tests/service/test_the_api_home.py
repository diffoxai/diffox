"""The API's opening page (`api_home`): the first day's states and steps, the question box, and the repository a visit would
ask the diary to read, end to end against the real schema and a fake GitHub (`tests/service/api_console.py`).

The person administers `acme` (21), its owner, and is a member of `beta` (22). GitHub shows them `acme/api` and `acme/web`,
and of `beta` only `site`; `acme/infra` is hidden from them. The scan switch names every repository, the code switch
`acme/api` alone, and the question box asks about every repository.
"""
from __future__ import annotations

import datetime as dt

import pytest

from diffox.security import agentcfg, deps, report, secrets
from diffox.service import (ask_store, console_home, diary_access, diary_store, github, scan_store)
from diffox.service.identity import console_scan_id
from tests.service import diary_seed, proto_seed
from tests.service.api_console import NOW, Console, refused, settings_for
from tests.service.test_the_api_reviews import _review
from tests.service.test_the_api_security import _check
from tests.service.security_page_seeds import _stripe, _tree

pytestmark = pytest.mark.usefixtures("_database_gate")

REPOS = ("acme/api", "acme/web", "acme/infra", "beta/site")


def _settings():
    return settings_for(scan_repos=REPOS, code_scan_repos=("acme/api",), ask_repos=("*",))


@pytest.fixture
def world(db):
    the = Console(db, settings=_settings())
    the.github.install(21, "acme", role="admin")
    the.github.install(22, "beta", role="member")
    for iid, login in ((21, "acme"), (22, "beta")):
        db.execute("INSERT INTO installations (installation_id, account_login, status, installed_at) "
                   "VALUES (%s, %s, 'allowed', now() - interval '2 days')", (iid, login))
    for iid, repo, person in ((21, "acme/api", True), (21, "acme/web", True), (21, "acme/infra", False),
                              (22, "beta/site", True)):
        the.github.repository(iid, proto_seed.repo_id(repo), repo, person=person)
    the.token = the.tokens()["access_token"]
    return the


def _home(the: Console, iid: int, **query):
    return the.get(f"/api/v1/installations/{iid}/home", headers={"Authorization": f"Bearer {the.token}"}, params=query)


def _key(db, iid: int) -> None:
    db.execute("INSERT INTO provider_keys (installation_id, provider, sealed, tail) VALUES (%s, 'anthropic', "
               "'v1.sealed.home-test', 'Q7xa')", (iid,))


def _steps(body: dict) -> list:
    return [(s["code"], s["state"]) for s in body["first_day"]["steps"]]


# ---- the first day -------------------------------------------------------------------------------------------------


def test_the_first_day_says_its_states_and_steps(world, db, tmp_path):
    _check(db, tmp_path, 21, "acme/api")
    answer = _home(world, 21)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["state"] == "ok" and body["ever_reviewed"] is False and body["window"] == {"days": 30}
    day = body["first_day"]
    assert day["repositories"] == 2 and day["installed_at"].endswith("Z")
    assert (day["first_review"], day["waits_for"]) == ("waiting", "pull_request")
    assert day["security"] == {"done": 1, "of": 2, "running": False}, "one of the two repositories it reads is checked"
    assert day["automatic"]["of"] == 2
    assert _steps(body)[:3] == [("add_key", "next"), ("open_pull_request", "waiting"), ("first_security_check", "waiting")]
    assert ("scan_code", "optional") in _steps(body), "the code switch names a repository the reader sees"
    assert _steps(body)[-1] == ("which_repositories", "optional")


def test_a_key_moves_the_pull_request_up_and_a_member_is_never_asked_for_one(world, db):
    assert ("add_key", "next") not in _steps(_home(world, 22).json()), "a member may not store the key"
    assert ("open_pull_request", "waiting") in _steps(_home(world, 22).json()), "and the account still waits for one"
    assert all(code != "scan_code" for code, _state in _steps(_home(world, 22).json())), \
        "the code switch names none of the member's repositories, so no scan is offered"
    _key(db, 21)
    steps = _steps(_home(world, 21).json())
    assert steps[0] == ("open_pull_request", "next") and all(code != "add_key" for code, _state in steps)


def test_an_account_not_on_waits_for_the_account(world, db):
    db.execute("UPDATE installations SET status = 'pending' WHERE installation_id = 21")
    body = _home(world, 21).json()
    assert body["first_day"]["waits_for"] == "account" and body["first_day"]["security"] is None
    assert body["ask"] is None, "an account that is not on offers no box"


def test_once_a_review_finished_the_first_day_is_gone(world, db):
    _review(db, 21, "rv-home-1", "acme/api", proto_seed.repo_id("acme/api"))
    body = _home(world, 21).json()
    assert body["ever_reviewed"] is True and body["first_day"] is None
    assert body["ask"]["suggestions"] == ["what_changed", "what_it_does", "newcomer"]
    _review(db, 22, "rv-home-2", "beta/site", proto_seed.repo_id("beta/site"), completed=False)
    assert _home(world, 22).json()["first_day"] is not None, "control: a review that has not finished is no first review"


# ---- the box -------------------------------------------------------------------------------------------------------


def test_the_box_offers_what_the_reader_may_ask_the_last_asked_first(world, db):
    box = _home(world, 21).json()["ask"]
    assert [r["full_name"] for r in box["repositories"]] == ["acme/api", "acme/web"], "by name, the hidden one left out"
    assert box["scan_hint"] is False and box["suggestions"] == ["what_it_does", "newcomer"]
    ask_store.ask(db, installation_id=21, repository_id=proto_seed.repo_id("acme/web"), repo="acme/web",
                  asked_by_id=7, asked_by_login="mert", question="what is this?", lang="en")
    assert [r["full_name"] for r in _home(world, 21).json()["ask"]["repositories"]] == ["acme/web", "acme/api"]
    ask_store.ask(db, installation_id=21, repository_id=proto_seed.repo_id("acme/api"), repo="acme/api",
                  asked_by_id=8, asked_by_login="other", question="and this?", lang="en")
    assert _home(world, 21).json()["ask"]["repositories"][0]["full_name"] == "acme/web", \
        "another person's question does not reorder this person's picker"


def test_a_box_whose_every_repository_is_scanned_offers_the_scan(db):
    the = Console(db, settings=settings_for(scan_repos=("*",), code_scan_repos=("*",), ask_repos=("*",)))
    the.github.install(22, "beta", role="member")
    db.execute("INSERT INTO installations (installation_id, account_login, status, installed_at) "
               "VALUES (22, 'beta', 'allowed', now())")
    the.github.repository(22, proto_seed.repo_id("beta/site"), "beta/site")
    the.token = the.tokens()["access_token"]
    box = _home(the, 22).json()["ask"]
    assert box["scan_hint"] is True and box["suggestions"] == ["what_it_does", "newcomer", "scan_code"]


# ---- what a read never does, and what it cannot read ------------------------------------------------------------------


def test_home_names_the_one_repository_a_visit_would_read_and_asks_for_nothing(world, db):
    body = _home(world, 22).json()
    assert body["backfill"] == {"suggested": {"repository_id": proto_seed.repo_id("beta/site"), "full_name": "beta/site"}}
    assert db.execute("SELECT count(*) FROM diary_backfills WHERE installation_id = 22").fetchone()[0] == 0
    assert _home(world, 21).json()["backfill"] == {"suggested": None}, "control: with two, none is the view's"


def test_a_list_github_did_not_give_is_said_and_counted_as_nothing(world):
    world.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    body = _home(world, 21).json()
    assert body["state"] == "unreadable" and body["scope"]["state"] == "unreadable"
    day = body["first_day"]
    assert day["repositories"] is None and day["automatic"] is None and day["security"] is None
    assert body["ask"] is None and body["backfill"] is None
    world.github.listing_refusal = None
    diary_access._CACHE.clear()
    assert _home(world, 21).json()["first_day"]["repositories"] == 2, "control"


def test_the_period_is_asked_never_widened(world):
    refused(_home(world, 21, days="14"), 400, "invalid_window")
    refused(_home(world, 23), 404, "not_found")
    assert _home(world, 21, days="7").json()["window"] == {"days": 7}, "control"


# ---- the notes -----------------------------------------------------------------------------------------------------


@pytest.fixture
def noted(world, db, tmp_path):
    """`world` once `acme` has finished a review: its diary is `diary_seed`'s real changes in `acme/web` and `acme/api`, and
    a live key sits in `acme/api` and in `acme/infra`, which GitHub does not show the person."""
    _review(db, 21, "rv-notes-1", "acme/api", proto_seed.repo_id("acme/api"))
    diary_seed.seed(db, installation_id=21, repos=[(proto_seed.repo_id(n), n) for n in ("acme/web", "acme/api")], now=NOW)
    for repo in ("acme/api", "acme/infra"):
        _keyed(db, tmp_path, 21, repo)
    return world


def _keyed(db, tmp_path, iid: int, repo: str) -> None:
    """A finished rule check of `repo` whose one open problem is a live key, read by the real scanners over a real tree."""
    root = _tree(tmp_path / repo.replace("/", "_"), {"README.md": "a repository\n",
                                                    "src/pay.py": f'x = 1\nSTRIPE = "{_stripe()}"\n'})
    sid = scan_store.queue_scan(db, installation_id=iid, repository_id=proto_seed.repo_id(repo), repo=repo)
    scan_store.finish(db, sid, branch="main", head_sha="a" * 40, left_out=0, seconds=3.0,
                      report=report.assemble(secrets.scan(root), deps.summarise(""), *agentcfg.scan(root)))
    db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE delivery_id = %s", (console_scan_id(sid),))


def test_the_notes_are_today_s_in_today_s_order(noted, db):
    body = _home(noted, 21, days="90").json()
    items = body["notes"]["items"]
    assert 0 < len(items) <= console_home.NOTES_MOST and body["notes"]["reading"] is False
    security = [n for n in items if n["source"] == "security"]
    assert [(n["repository"]["full_name"], n["live_key"], n["issuer"], n["section"]) for n in security] == [
        ("acme/api", True, "Stripe", "rules")]
    assert security[0]["place"] == "src/pay.py:2" and security[0]["tone"] == "crit"
    assert any(n["source"] == "diary" for n in items), "the fixture's diary asks for an eye too"
    weights = {"crit": 0, "attn": 1, "warn": 1, "info": 2, "ok": 3, "": 3}
    assert [weights[n["tone"]] for n in items] == sorted(weights[n["tone"]] for n in items), "the heaviest dot first"


def test_a_problem_in_a_repository_out_of_sight_is_no_note(noted):
    names = [n["repository"]["full_name"] for n in _home(noted, 21, days="90").json()["notes"]["items"]
             if n["source"] == "security"]
    assert names == ["acme/api"]
    noted.github.reachable[21].append(noted.github.app_repositories[21][2])
    diary_access._CACHE.clear()
    shown = [n["repository"]["full_name"] for n in _home(noted, 21, days="90").json()["notes"]["items"]
             if n["source"] == "security"]
    assert shown == ["acme/api", "acme/infra"], "control: once GitHub shows it, its problem is a note"


def test_there_are_no_notes_before_the_first_review_or_without_the_list(world, noted):
    assert _home(noted, 22).json()["notes"] is None, "beta has finished no review"
    noted.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    assert _home(noted, 21).json()["notes"] is None, "nothing was looked at, and nothing is claimed"


def test_a_history_a_visit_would_read_is_said_still_being_read(world, db):
    """The one repository a member sees was never read: today's page asks for its history on this visit and says the notes fill
    in, so the API, which asks for nothing and names it, says the history is still being read — an empty list then is not
    "nothing needs your attention"."""
    rid = proto_seed.repo_id("beta/site")
    _review(db, 22, "rv-notes-2", "beta/site", rid)
    body = _home(world, 22).json()
    assert body["backfill"]["suggested"]["full_name"] == "beta/site" and body["notes"]["items"] == []
    assert body["notes"]["reading"] is True
    diary_store.open_backfill(db, installation_id=22, repository_id=rid, repo="beta/site", since=NOW - dt.timedelta(days=90))
    diary_store.finish_backfill(db, 22, rid, state="done", recorded=0)
    read = _home(world, 22).json()
    assert read["backfill"] == {"suggested": None} and read["notes"] == {"items": [], "reading": False}, \
        "control: once its history is read, an empty list is nothing needing attention"
