"""The API's security checks (`api_security`): Güvenlik's figures, problems and repositories, and one problem whole, end to
end against the real schema and a fake GitHub (`tests/service/api_console.py`).

THE FIXTURE IS THE PRODUCT'S OWN WRITERS' OUTPUT (`security_page_seeds`): a tree on disk read by the real secret
scanner (a live-format key built at run time), the real agent and CI checks and the real osv answer, assembled by
`security.report.assemble` and written by `scan_store.finish`; code findings settled by `code_scan_store.settle`.

The person administers `acme` (21), its owner, and is a member of `beta` (22). The scan switch names every repository below
and the code switch `acme/api`, `beta/site` and `beta/secret`. GitHub shows the person `acme/api` and `acme/web`, and of
`beta` only `site`.
"""
from __future__ import annotations

import dataclasses
import json
import secrets as stdlib_secrets

import pytest

from diffox.security import agentcfg, deps, report, secrets
from diffox.service import code_scan_store, console_scan, diary_access, github, scan_store
from diffox.service.identity import console_code_scan_id, console_scan_id
from tests.service import proto_seed
from tests.service.api_console import Console, refused, settings_for
from tests.service.security_page_seeds import AI_WORKFLOW, OSV, _finding, _stripe, _tree

pytestmark = pytest.mark.usefixtures("_database_gate")

REPOS = ("acme/api", "acme/web", "beta/site", "beta/secret")
CODE = ("acme/api", "beta/site", "beta/secret")
HIDDEN_TITLE = "hidden-6c1d-finding"


def _check(db, tmp_path, iid: int, repo: str, *, key=None, workflow: bool = True) -> int:
    """A finished rule check of `repo` over a real tree, as Güvenlik's page tests wrote one, for account `iid`."""
    files = {"README.md": "a repository\n"}
    if key is not None:
        files["src/pay.py"] = f'x = 1\nSTRIPE = "{key}"\n'
    if workflow:
        files[".github/workflows/claude.yml"] = AI_WORKFLOW
    root = _tree(tmp_path / repo.replace("/", "_") / f"t{stdlib_secrets.token_hex(4)}", files)
    assembled = report.assemble(secrets.scan(root), deps.summarise(OSV.read_text(encoding="utf-8"), root="/tmp/repo"),
                                *agentcfg.scan(root))
    sid = scan_store.queue_scan(db, installation_id=iid, repository_id=proto_seed.repo_id(repo), repo=repo)
    scan_store.finish(db, sid, branch="main", head_sha="a" * 40, left_out=0, report=assembled, seconds=3.0)
    db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE delivery_id = %s", (console_scan_id(sid),))
    return sid


def _code(db, iid: int, repo: str, *findings) -> int:
    sid = code_scan_store.queue_code_scan(db, installation_id=iid, repository_id=proto_seed.repo_id(repo), repo=repo,
                                          product="normal", lang="en", trigger="manual", requested_by=7)
    code_scan_store.settle(db, code_scan_store.get(db, sid), findings=list(findings), dropped=0, branch="main",
                           head_sha="c" * 40, model="a-model", calls=3, cost_usd=0.1, seconds=2.0)
    db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE delivery_id = %s", (console_code_scan_id(sid),))
    return sid


@pytest.fixture
def world(db, tmp_path):
    the = Console(db, settings=settings_for(scan_repos=REPOS, code_scan_repos=CODE))
    the.github.install(21, "acme", role="admin")
    the.github.install(22, "beta", role="member")
    for iid, login in ((21, "acme"), (22, "beta")):
        db.execute("INSERT INTO installations (installation_id, account_login, status, installed_at) "
                   "VALUES (%s, %s, 'allowed', now() - interval '60 days')", (iid, login))
    for iid, repo, person in ((21, "acme/api", True), (21, "acme/web", True), (22, "beta/site", True),
                              (22, "beta/secret", False)):
        the.github.repository(iid, proto_seed.repo_id(repo), repo, person=person)
    the.keys = {repo: _stripe() for repo in ("acme/api", "beta/site", "beta/secret")}
    _check(db, tmp_path, 21, "acme/api", key=the.keys["acme/api"])
    _check(db, tmp_path, 21, "acme/web")
    _check(db, tmp_path, 22, "beta/site", key=the.keys["beta/site"])
    _check(db, tmp_path, 22, "beta/secret", key=the.keys["beta/secret"])
    _code(db, 21, "acme/api", _finding(title="SQL built from input"))
    _code(db, 22, "beta/secret", _finding(title=HIDDEN_TITLE, path="secret/vault.py"))
    the.token = the.tokens()["access_token"]
    return the


def _security(the: Console, iid: int, **query):
    return the.get(f"/api/v1/installations/{iid}/security", headers={"Authorization": f"Bearer {the.token}"},
                   params=query)


def _problem(the: Console, iid: int, problem_id: str):
    return the.get(f"/api/v1/installations/{iid}/security/problems/{problem_id}",
                   headers={"Authorization": f"Bearer {the.token}"})


def _every_problem(the: Console, iid: int) -> list:
    body = _security(the, iid, page_size="100").json()
    return [_problem(the, iid, p["problem_id"]) for p in body["problems"]["items"]]


# ---- what is read --------------------------------------------------------------------------------------------------


def test_the_figures_count_what_the_list_beneath_them_lists(world):
    answer = _security(world, 21)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["state"] == "ok" and body["scope"] == {"kind": "visible", "state": "ok"}
    assert body["repositories_offered"] == ["acme/api", "acme/web"]
    items = body["problems"]["items"]
    assert body["tabs"]["all"] == len(items) == body["problems"]["total"]
    for kind in ("code", "secret", "dependency", "agent"):
        assert body["tabs"][kind] == sum(1 for p in items if p["kind"] == kind), kind
        assert body["figures"][kind]["state"] == "done" and body["figures"][kind]["open"] == body["tabs"][kind], kind
    assert body["tabs"]["secret"] == 1 and body["figures"]["secret"]["repositories_with_open"] == ["acme/api"]
    assert body["figures"]["code"]["last"]["full_name"] == "acme/api"
    assert body["figures"]["code"]["repositories_with_open"] == ["acme/api"], \
        "the code figure names the repositories that hold its findings, as every figure does"
    secret = [p for p in items if p["kind"] == "secret"][0]
    assert secret["title"] == {"code": "secret", "params": {"rule": secret["title"]["params"]["rule"], "issuer": "Stripe"}}
    assert secret["place"] == {"path": "src/pay.py", "line": 2, "end_line": None}
    assert [p["title"] for p in items if p["kind"] == "code"] == [{"text": "SQL built from input", "lang": "en"}]


def test_each_repository_says_its_own_checks(world, db):
    rows = {r["repository"]["full_name"]: r for r in _security(world, 21).json()["repositories"]}
    assert rows["acme/web"]["code"] is None, "the code switch does not name it"
    assert rows["acme/api"]["code"] == {"state": "open", "open": 1, "worst": "high"}
    assert rows["acme/web"]["rules"]["secret"] == {"state": "clean"}
    assert rows["acme/api"]["rules"]["secret"]["state"] == "open" and rows["acme/api"]["last_checked_at"]
    # BEFORE THE FIRST FINISHED CHECK, ONE CELL PER KIND ALL THE SAME: one shape for `rules`.
    db.execute("DELETE FROM repo_scans WHERE repository_id = %s", (proto_seed.repo_id("acme/web"),))
    web = {r["repository"]["full_name"]: r for r in _security(world, 21).json()["repositories"]}["acme/web"]
    assert web["rules"] == {"secret": {"state": "never"}, "dependency": {"state": "never"}, "agent": {"state": "never"}}
    assert web["last_checked_at"] is None


def test_a_problem_whole_says_what_its_kind_has_and_never_a_secret_s_value(world):
    answers = [_security(world, 21)] + _every_problem(world, 21)
    for answer in answers:
        assert answer.status_code == 200, answer.text
        assert world.keys["acme/api"] not in answer.text, "a secret's value is in no answer"
    by_kind = {a.json()["kind"]: a.json() for a in answers[1:]}
    masked = by_kind["secret"]["rule"]["masked_line"]
    assert masked and world.keys["acme/api"][:8] in masked and "…#" in masked, \
        "positive control: the masked line is answered where it belongs"
    code = by_kind["code"]["code"]
    assert code["cwe"] == "CWE-89" and code["model"]["fix"] == "what to change, in words"
    assert [line["hit"] for line in code["excerpt"]] == [False, True, True]
    assert code["fingerprint"] == code_scan_store.fingerprint(
        "src/app.py", ((9, "before"), (10, "first line"), (11, "second line")), lines=(10, 11), cwe="CWE-89")
    assert by_kind["code"]["blob_url"] == f"https://github.com/acme/api/blob/{'c' * 40}/src/app.py#L10-L11"
    assert by_kind["dependency"]["rule"]["remedy"]["code"] == "dependency"


# ---- who reads what ------------------------------------------------------------------------------------------------


def test_a_member_reads_only_the_repositories_github_shows_them(world, db):
    body = _security(world, 22).json()
    assert body["repositories_offered"] == ["beta/site"]
    assert [r["repository"]["full_name"] for r in body["repositories"]] == ["beta/site"]
    everything = json.dumps(body) + "".join(a.text for a in _every_problem(world, 22))
    assert "beta/secret" not in everything and HIDDEN_TITLE not in everything
    assert world.keys["beta/secret"] not in everything and world.keys["beta/site"] not in everything
    hidden = console_scan.problem_key(proto_seed.repo_id("beta/secret"), "code", code_scan_store.fingerprint(
        "secret/vault.py", ((9, "before"), (10, "first line"), (11, "second line")), lines=(10, 11), cwe="CWE-89"))
    refused(_problem(world, 22, hidden), 404, "not_found")
    refused(_problem(world, 22, "no-such-problem"), 404, "not_found")
    # THE POSITIVE CONTROL: the same key names the problem once GitHub shows the member its repository,
    # so the 404 above was the scope's and not a key that names nothing.
    world.github.reachable[22] = [{"id": proto_seed.repo_id(r), "full_name": r, "private": True}
                                  for r in ("beta/site", "beta/secret")]
    diary_access._CACHE.clear()
    shown = _problem(world, 22, hidden)
    assert shown.status_code == 200 and shown.json()["title"]["text"] == HIDDEN_TITLE


def test_an_owner_reads_what_github_shows_them_too_as_today(world):
    world.github.reachable[21] = [e for e in world.github.reachable[21] if e["full_name"] == "acme/web"]
    body = _security(world, 21).json()
    assert body["repositories_offered"] == ["acme/web"], "Güvenlik reads the repositories that stand, as GitHub lists them"


def test_a_list_github_did_not_give_is_said_and_never_counted(world):
    world.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    body = _security(world, 22, repository="beta/site").json()
    assert body["state"] == "unreadable" and body["scope"]["state"] == "unreadable"
    assert body["figures"] is None and body["problems"] is None and body["repositories"] == []
    refused(_problem(world, 22, "anything"), 503, "github_unavailable")


def test_each_state_with_nothing_to_draw_says_which(world, db):
    world.github.reachable[22] = []
    diary_access._CACHE.clear()
    assert _security(world, 22).json()["state"] == "no_repository"
    db.execute("UPDATE installations SET status = 'pending' WHERE installation_id = 21")
    assert _security(world, 21).json()["state"] == "account_off"
    db.execute("UPDATE installations SET status = 'allowed' WHERE installation_id = 21")
    world.github.repository(21, 999, "acme/unswitched")
    world.github.reachable[21] = [e for e in world.github.reachable[21] if e["full_name"] == "acme/unswitched"]
    diary_access._CACHE.clear()
    assert _security(world, 21).json()["state"] == "not_on"


def test_the_filters_are_the_page_s_and_refused_otherwise(world):
    web = _security(world, 21, repository="acme/web").json()
    assert [r["repository"]["full_name"] for r in web["repositories"]] == ["acme/web"]
    assert web["figures"]["code"] is None and "code" not in web["tabs"], "the code switch names no repository here"
    refused(_security(world, 21, repository="acme/web", kind="code"), 400, "validation_failed")
    refused(_security(world, 21, repository="beta/site"), 400, "validation_failed")
    refused(_security(world, 21, page_size="101"), 400, "validation_failed")
    secret_only = _security(world, 21, kind="secret").json()
    assert {p["kind"] for p in secret_only["problems"]["items"]} == {"secret"} and secret_only["tabs"]["all"] > 1
    paged = _security(world, 21, page_size="1", page="999").json()["problems"]
    assert paged["page"] == paged["pages"] == paged["total"] and len(paged["items"]) == 1


# ---- one repository's report ---------------------------------------------------------------------------------------


def _report(the: Console, iid: int, repo: str):
    return the.get(f"/api/v1/installations/{iid}/repositories/{proto_seed.repo_id(repo)}/scan-report",
                   headers={"Authorization": f"Bearer {the.token}"})


def test_a_report_names_its_open_problems_as_the_list_does(world):
    answer = _report(world, 21, "acme/api")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert world.keys["acme/api"] not in answer.text
    listed = {p["kind"]: p["problem_id"] for p in _security(world, 21, repository="acme/api", page_size="100")
              .json()["problems"]["items"]}
    rules = body["rule_check"]
    assert rules["state"] == "done" and rules["last"]["commit"] == "a" * 40 and rules["newer_running"] is False
    (secret,) = rules["sections"]["secret"]
    assert secret["problem_id"] == listed["secret"] and world.keys["acme/api"][:8] in secret["masked_line"]
    code = body["code_scan"]
    assert code["state"] == "done" and code["failure"] is None and code["branch_moved"] is None
    assert [f["problem_id"] for f in code["open"]] == [listed["code"]], "the report's finding and the list's are one name"
    assert code["closed"] == [] and code["look_fixed"] == []
    assert _report(world, 21, "acme/web").json()["code_scan"] is None, "the code switch does not name it"
    assert rules["read"]["lockfiles"], "control: the check recorded the lockfile it read"


def test_the_state_is_decided_over_the_check_the_report_read(world, monkeypatch):
    """ONE RESOLVED VALUE: a check that finished between the report's read and the state's is
    the report's to say, so the state is `done` exactly when the sections are there."""
    real = scan_store.latest

    def before_it_finished(conn, installation_id, repository_ids):
        return {rid: dataclasses.replace(latest, done=None)
                for rid, latest in real(conn, installation_id, repository_ids).items()}

    monkeypatch.setattr(scan_store, "latest", before_it_finished)
    rules = _report(world, 21, "acme/api").json()["rule_check"]
    assert rules["state"] == "done" and rules["sections"] is not None and rules["last"] is not None


def test_a_lockfile_list_the_check_did_not_record_is_null(world, db):
    """`null`, NEVER `[]`: a list the record does not carry is not a tree with no lockfile."""
    db.execute("UPDATE repo_scans SET lockfiles = NULL WHERE repository_id = %s", (proto_seed.repo_id("acme/api"),))
    assert _report(world, 21, "acme/api").json()["rule_check"]["read"]["lockfiles"] is None


def test_a_closed_finding_is_listed_closed_and_named_no_problem(world, db):
    rid = proto_seed.repo_id("acme/api")
    finding_id = db.execute("SELECT f.finding_id FROM code_findings f JOIN code_scans s ON s.scan_id = f.scan_id "
                            "WHERE s.repository_id = %s", (rid,)).fetchone()[0]
    assert code_scan_store.close(db, 21, rid, finding_id, closed_by=7)
    code = _report(world, 21, "acme/api").json()["code_scan"]
    assert code["open"] == [] and [f["problem_id"] for f in code["closed"]] == [None]
    assert code["closed"][0]["closed_at"] and code["closed"][0]["title"]["text"] == "SQL built from input"


def test_a_report_says_what_changed_since_its_last_scan(world, db):
    rid = proto_seed.repo_id("acme/api")
    db.execute("UPDATE repo_scans SET scanned_at = now() + interval '1 hour', head_sha = %s WHERE repository_id = %s",
               ("b" * 40, rid))
    assert _report(world, 21, "acme/api").json()["code_scan"]["branch_moved"] == {"commit": "b" * 40}
    failed = code_scan_store.queue_code_scan(db, installation_id=21, repository_id=rid, repo="acme/api", product="normal",
                                             lang="en", trigger="manual", requested_by=7)
    assert code_scan_store.fail(db, failed, "key:refused")
    db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE delivery_id = %s", (console_code_scan_id(failed),))
    code = _report(world, 21, "acme/api").json()["code_scan"]
    assert code["last_try_failed"] == "key_refused" and code["branch_moved"] is None, "a failed try is said before the branch"
    waiting = code_scan_store.queue_code_scan(db, installation_id=21, repository_id=rid, repo="acme/api", product="normal",
                                              lang="en", trigger="manual", requested_by=7)
    assert waiting is not None
    code = _report(world, 21, "acme/api").json()["code_scan"]
    assert code["state"] == "done" and code["newer_running"] is True and code["last_try_failed"] is None


def test_a_repository_never_scanned_and_one_whose_scan_failed_say_so(world, db):
    site = _report(world, 22, "beta/site").json()["code_scan"]
    assert site["state"] == "never" and site["last"] is None
    assert (site["open"], site["closed"], site["look_fixed"]) == (None, None, None), \
        "no finished scan has no lists, never three empty ones"
    rid = proto_seed.repo_id("beta/site")
    failed = code_scan_store.queue_code_scan(db, installation_id=22, repository_id=rid, repo="beta/site", product="normal",
                                             lang="en", trigger="manual", requested_by=7)
    assert code_scan_store.fail(db, failed, "clone")
    db.execute("UPDATE webhook_deliveries SET state = 'done' WHERE delivery_id = %s", (console_code_scan_id(failed),))
    site = _report(world, 22, "beta/site").json()["code_scan"]
    assert (site["state"], site["failure"]) == ("failed", "other")


def test_an_account_that_is_not_on_says_so_for_a_report_and_a_problem(world, db):
    """THE LIST SAYS `account_off`, AND A REPORT OR A PROBLEM OF THE SAME ACCOUNT SAYS WHY IT IS NOT ANSWERED:
    neither answers in full, and neither calls the problem not found."""
    problem_id = _security(world, 21).json()["problems"]["items"][0]["problem_id"]
    assert _report(world, 21, "acme/api").status_code == 200 and _problem(world, 21, problem_id).status_code == 200, \
        "control: both are answered while the account is on"
    db.execute("UPDATE installations SET status = 'pending' WHERE installation_id = 21")
    assert _security(world, 21).json()["state"] == "account_off"
    refused(_report(world, 21, "acme/api"), 409, "account_not_allowed")
    refused(_problem(world, 21, problem_id), 409, "account_not_allowed")
    # SAID BEFORE GITHUB IS ASKED: an unread list, or one that holds nothing, does not turn it into
    # a 503 or a not found.
    world.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    refused(_problem(world, 21, problem_id), 409, "account_not_allowed")
    refused(_report(world, 21, "acme/api"), 409, "account_not_allowed")
    world.github.repository_refusal = None
    world.github.reachable[21] = []
    refused(_problem(world, 21, problem_id), 409, "account_not_allowed")


def test_a_report_is_the_reader_s_to_see_or_not_found(world):
    refused(_report(world, 22, "beta/secret"), 404, "not_found")
    assert _report(world, 22, "beta/site").status_code == 200, "control: a repository GitHub shows them"
    refused(world.get("/api/v1/installations/21/repositories/999/scan-report",
                      headers={"Authorization": f"Bearer {world.token}"}), 404, "not_found")
    world.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    refused(_report(world, 22, "beta/site"), 503, "github_unavailable")
