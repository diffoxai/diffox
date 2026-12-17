"""The API's search and what it reads live from GitHub (`api_search`), end to end against the real schema and a fake
GitHub (`tests/service/api_console.py`, its GraphQL read by `tests.service.proto_seed`'s readers).

The person administers `acme` (21), which makes them its owner, and is a member of `beta` (22). `acme` has `api`, which
their own token lists, and `vault`, which only the App reaches; `beta` has `site`, which GitHub shows them, and `secret`,
which it does not.
"""
from __future__ import annotations

import json

import pytest

from diffox.service import api_search, diary_access, github, metrics, records
from tests.service import proto_seed
from tests.service.api_console import Console, refused, settings_for

pytestmark = pytest.mark.usefixtures("_database_gate")

TITLES = {("acme/api", 11): "Fix the sign-in", ("acme/vault", 13): "Seal the vault", ("beta/site", 21): "New landing",
          ("beta/secret", 23): "Rotate the keys"}


def _comment(sentence: str) -> str:
    """A finding's comment as `inline.finding_comment` writes it: its badge line, then its title in bold."""
    return f"🔴 **Critical** · security\n**{sentence}**\n\nThe claim."


COMMENTS = {("acme/api", 11): {7030: _comment("The token is never checked"), 7031: _comment("A held sentence")},
            ("beta/site", 21): {7040: _comment("The page has no title")},
            ("beta/secret", 23): {7041: _comment("The key is in the code")}}


#: The files GitHub holds, by repository, commit and path: what the lines of a finding are read from.
FILES = {("acme/api", "head-a-api", "api/auth.py"): "\n".join(f"auth line {n}" for n in range(1, 21)),
         ("acme/api", "head-a-api", "api/held.py"): "a held file",
         ("beta/site", "head-b-site", "site/app.py"): "\n".join(f"site line {n}" for n in range(1, 13)),
         ("beta/secret", "head-b-secret", "secret/keys.py"): "\n".join(f"KEY {n}" for n in range(1, 13))}
#: What GitHub says of a file besides its text, by path: a binary one, one too long to hand over whole.
BLOBS: dict = {}


def _files_answer(variables: dict, asked: list) -> dict:
    """GitHub's answer to the lines read (`github.finding_lines`): each `$e{i}_{j}` is `<sha>:<path>` of repository `i`."""
    data: dict = {}
    for key, expression in variables.items():
        if not key.startswith("e"):
            continue
        i = key[1:].partition("_")[0]
        repo = f"{variables['o' + i]}/{variables['n' + i]}"
        sha, _, path = expression.partition(":")
        asked.append((repo, sha, path))
        text = FILES.get((repo, sha, path))
        data.setdefault(f"r{i}", {})[f"f{key[1:]}"] = None if text is None else {
            "text": text, "isBinary": False, "isTruncated": False, **BLOBS.get(path, {})}
    return data


def _graphql(down: list, asked: list):
    """GitHub's GraphQL for the titles, the sentences and the files above; while `down` holds anything, a 502. `asked`
    takes every file a lines read asks for."""
    def answer(body):
        if down:
            raise github.GitHubError("GitHub is down", status=502)
        if "object(expression" in body["query"]:
            return 200, {"data": _files_answer(body["variables"], asked)}
        if proto_seed.is_sentence_query(body):
            return 200, proto_seed.threads_answer(body, COMMENTS)
        data: dict = {}
        for r, p, repo, pr in proto_seed.graphql_pulls(body):
            data.setdefault(r, {})[p] = {"title": TITLES[(repo, pr)]} if (repo, pr) in TITLES else None
        return 200, {"data": data}
    return answer


def _review(db, iid: int, rid: str, repo: str, repository_id, pr: int, *, hours_ago: int = 1) -> None:
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, repository_id, pr, head_sha, funnel, completed, "
               "created_at) VALUES (%s, %s, %s, %s, %s, %s, '{}'::jsonb, true, now() - make_interval(hours => %s))",
               (rid, iid, repo, repository_id, pr, f"head-{rid}", hours_ago))


def _finding(db, rid: str, comment_id: int, file: str, *, held_by=None) -> int:
    return int(db.execute(
        "INSERT INTO findings (review_id, fingerprint, file, line, category, lens, severity, confidence, published, "
        "comment_id, held_by, claim) VALUES (%s, %s, %s, 10, 'x', 'lite:security', 'critical', 0.9, true, %s, %s, "
        "'held text') RETURNING seq", (rid, f"{rid}-{comment_id}", file, comment_id, held_by)).fetchone()[0])


@pytest.fixture
def world(db):
    the = Console(db, settings=settings_for())
    the.down = []
    the.asked = []
    the.github.graphql = _graphql(the.down, the.asked)
    the.github.install(21, "acme", role="admin")
    the.github.install(22, "beta", role="member")
    for iid, login in ((21, "acme"), (22, "beta")):
        db.execute("INSERT INTO installations (installation_id, account_login, status, installed_at) "
                   "VALUES (%s, %s, 'allowed', now() - interval '60 days')", (iid, login))
    the.github.repository(21, 501, "acme/api")
    the.github.repository(21, 503, "acme/vault", person=False)
    the.github.repository(22, 601, "beta/site")
    the.github.repository(22, 602, "beta/secret", person=False)
    _review(db, 21, "a-api", "acme/api", 501, 11)
    _review(db, 21, "a-vault", "acme/vault", 503, 13, hours_ago=2)
    _review(db, 22, "b-site", "beta/site", 601, 21)
    _review(db, 22, "b-secret", "beta/secret", 602, 23, hours_ago=2)
    the.seq = {"shown": _finding(db, "a-api", 7030, "api/auth.py"),
               "held": _finding(db, "a-api", 7031, "api/held.py", held_by=records.DECLINED),
               "site": _finding(db, "b-site", 7040, "site/app.py"),
               "secret": _finding(db, "b-secret", 7041, "secret/keys.py")}
    the.token = the.tokens()["access_token"]
    return the


def _search(the: Console, **query):
    return the.get("/api/v1/search", headers={"Authorization": f"Bearer {the.token}"}, params=query)


def _titles(the: Console, iid: int, prs: list):
    return the.get(f"/api/v1/installations/{iid}/github/pull-titles", headers={"Authorization": f"Bearer {the.token}"},
                   params=[("pr", pr) for pr in prs])


def _sentences(the: Console, iid: int, refs: list):
    return the.get(f"/api/v1/installations/{iid}/github/finding-sentences",
                   headers={"Authorization": f"Bearer {the.token}"}, params=[("finding", ref) for ref in refs])


def _lines(the: Console, iid: int, refs: list):
    return the.get(f"/api/v1/installations/{iid}/github/finding-lines",
                   headers={"Authorization": f"Bearer {the.token}"}, params=[("finding", ref) for ref in refs])


@pytest.fixture(autouse=True)
def _record_pulls(monkeypatch):
    """Record every pull request the GraphQL reads name, through the stub's own readers."""
    real = proto_seed.graphql_pulls
    seen: list = []

    def recording(body):
        found = real(body)
        seen.extend((repo, pr) for _r, _p, repo, pr in found)
        return found

    real_threads = proto_seed.graphql_threads

    def recording_threads(body):
        found = real_threads(body)
        seen.extend((repo, pr) for _r, _p, repo, pr in found)
        return found

    monkeypatch.setattr(proto_seed, "graphql_pulls", recording)
    monkeypatch.setattr(proto_seed, "graphql_threads", recording_threads)
    return seen


# ---- the search ----------------------------------------------------------------------------------------------------


def test_the_search_reads_each_account_as_its_reader_may(world):
    found = _search(world, q="api")
    assert found.status_code == 200, found.text
    body = found.json()
    assert body["scope"] == {"state": "ok"} and body["searched_accounts"] == 2
    assert [r["review_id"] for r in body["reviews"]] == ["a-api"]
    review = body["reviews"][0]
    assert review == {"installation_id": 21, "account": "acme", "review_id": "a-api",
                      "repository": {"repository_id": 501, "full_name": "acme/api"}, "pr": 11,
                      "created_at": review["created_at"], "state": "finished", "stopped_because": None, "shown": 1}, \
        "the held finding is not counted among what the review showed"
    assert [f["path"] for f in body["files"]] == ["api/auth.py"], "a file only a held finding named is no match"
    assert [r["review_id"] for r in _search(world, q="vault").json()["reviews"]] == ["a-vault"], \
        "an owner's account is searched whole"
    hidden = _search(world, q="secret").json()
    assert hidden["reviews"] == [] and hidden["files"] == [], "a repository GitHub keeps from a member is no match"
    assert "secret" not in json.dumps(_search(world, q="keys").json()["files"])
    assert [r["review_id"] for r in _search(world, q="beta/site").json()["reviews"]] == ["b-site"], "control"


def test_a_path_two_accounts_name_is_a_row_for_each(world, db):
    """ONE ROW PER ACCOUNT AND FILE: a path both accounts' findings name is counted in each account
    under that account's name and latest review, never summed under the newer one's."""
    _finding(db, "b-site", 7042, "api/auth.py")
    _finding(db, "b-site", 7043, "api/auth.py")
    rows = {(f["installation_id"], f["path"]): f for f in _search(world, q="auth.py").json()["files"]}
    assert set(rows) == {(21, "api/auth.py"), (22, "api/auth.py")}
    assert (rows[(21, "api/auth.py")]["shown"], rows[(21, "api/auth.py")]["latest_review_id"]) == (1, "a-api")
    assert (rows[(22, "api/auth.py")]["shown"], rows[(22, "api/auth.py")]["latest_review_id"]) == (2, "b-site")
    assert rows[(22, "api/auth.py")]["account"] == "beta"
    operator = {(int(r[5]), r[0]): (int(r[1]), r[4]) for r in metrics.search_files(db, [21, 22], "auth.py")}
    assert operator == {(21, "api/auth.py"): (1, "a-api"), (22, "api/auth.py"): (2, "b-site")}, \
        "the operator's search, which the customer's copy is held equal to, splits the path the same way"


def test_a_search_with_an_unread_account_says_so_and_finds_nothing(world):
    world.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    body = _search(world, q="api").json()
    assert body["scope"] == {"state": "unreadable"} and body["reviews"] == [] and body["files"] == []
    assert body["limited"] is None
    one = _search(world, q="api", installation_id="21").json()
    assert one["searched_accounts"] == 1 and [r["review_id"] for r in one["reviews"]] == ["a-api"], \
        "control: searched alone, an owner's account asks GitHub nothing and is read"


def test_a_search_is_refused_what_it_cannot_read_and_says_when_it_stopped(world, db):
    refused(_search(world, q="a"), 400, "query_too_short")
    # A NUL OR A SEARCH LONGER THAN A SEARCH BOX TAKES IS REFUSED, NEVER CUT OR CLEANED INTO ANOTHER SEARCH
    # (`api_reviews.search`).
    for q in (" \x00a ", "x" * (records.SEARCH_MAX + 1)):
        answer = _search(world, q=q)
        refused(answer, 400, "validation_failed")
        assert answer.json()["fields"] == [{"name": "q", "code": "invalid"}], q
    assert _search(world, q="x" * records.SEARCH_MAX).status_code == 200, "control: as long as a search box takes"
    refused(_search(world, q="api", installation_id="99"), 404, "not_found")
    assert _search(world, q="api").json()["limited"] == {"reviews": False, "files": False}
    for n in range(api_search.REVIEWS_MOST):
        _review(db, 21, f"many-{n}", "acme/api", 501, 100 + n, hours_ago=3)
    many = _search(world, q="acme/api").json()
    assert len(many["reviews"]) == api_search.REVIEWS_MOST and many["limited"]["reviews"] is True
    refused(world.get("/api/v1/search", params={"q": "api"}), 401, "unauthenticated")


# ---- what is read live from GitHub ---------------------------------------------------------------------------------


def test_titles_are_asked_only_of_what_the_account_reviewed_and_the_reader_may_read(world, _record_pulls):
    owner = _titles(world, 21, ["acme/api#11", "acme/vault#13", "other/repo#1", "acme/api#99"])
    assert owner.status_code == 200, owner.text
    assert owner.json()["items"] == [
        {"repository": "acme/api", "pr": 11, "title": "Fix the sign-in", "url": "https://github.com/acme/api/pull/11"},
        {"repository": "acme/vault", "pr": 13, "title": "Seal the vault", "url": "https://github.com/acme/vault/pull/13"},
        {"repository": "acme/api", "pr": 99, "title": None, "url": "https://github.com/acme/api/pull/99"}], \
        "a repository the account never reviewed is left out; a pull request GitHub gave nothing for is null"
    member = _titles(world, 22, ["beta/site#21", "beta/secret#23"]).json()
    assert [i["repository"] for i in member["items"]] == ["beta/site"]
    assert ("beta/secret", 23) not in _record_pulls and ("other/repo", 1) not in _record_pulls, \
        "GitHub was never asked about what the account or the reader has no part in"
    assert set(world.github.graphql_tokens) == {"ghu_gh-code"}, "asked with the person's own token, never the App's"


def test_sentences_are_read_only_for_findings_shown_on_a_pull_request_the_reader_may_read(world, _record_pulls):
    refs = [f"a-api:{world.seq['shown']}", f"a-api:{world.seq['held']}", "a-api:999999999"]
    owner = _sentences(world, 21, refs)
    assert owner.status_code == 200, owner.text
    assert owner.json()["items"] == [{"finding_ref": refs[0], "sentence": "The token is never checked"}], \
        "a finding kept off the pull request, and one that does not exist, are left out"
    assert "A held sentence" not in owner.text
    member = _sentences(world, 22, [f"b-site:{world.seq['site']}", f"b-secret:{world.seq['secret']}"]).json()
    assert member["items"] == [{"finding_ref": f"b-site:{world.seq['site']}", "sentence": "The page has no title"}]
    assert ("beta/secret", 23) not in _record_pulls, "the hidden repository's pull request was never asked about"
    other = _sentences(world, 22, [f"a-api:{world.seq['shown']}"]).json()
    assert other["items"] == [], "a finding of another account is not this account's to read"
    across = _sentences(world, 21, [f"b-site:{world.seq['site']}"]).json()
    assert across["items"] == [], "nor from an account the person owns, whose scope is every repository of its own"


def test_lines_are_read_only_for_findings_shown_on_a_pull_request_the_reader_may_read(world):
    refs = [f"a-api:{world.seq['shown']}", f"a-api:{world.seq['held']}", "a-api:999999999"]
    owner = _lines(world, 21, refs)
    assert owner.status_code == 200, owner.text
    assert owner.json()["items"] == [{
        "finding_ref": refs[0], "path": "api/auth.py", "line": 10, "end_line": None,
        "excerpt": {"start": 8, "lines": [f"auth line {n}" for n in range(8, 13)], "flagged": {"from": 10, "to": 10}}}], \
        "a finding kept off the pull request, and one that does not exist, are left out"
    assert world.asked == [("acme/api", "head-a-api", "api/auth.py")], \
        "one file, at the commit the finding's round reviewed; the held finding's file was never asked for"
    assert "auth line 7" not in owner.text and "auth line 13" not in owner.text and "a held file" not in owner.text, \
        "the answer carries the lines around the finding, never the file"
    member = _lines(world, 22, [f"b-site:{world.seq['site']}", f"b-secret:{world.seq['secret']}"])
    assert [item["finding_ref"] for item in member.json()["items"]] == [f"b-site:{world.seq['site']}"]
    assert "KEY" not in member.text and not any(repo == "beta/secret" for repo, _sha, _path in world.asked), \
        "the hidden repository's file was never asked for"
    assert _lines(world, 22, [f"a-api:{world.seq['shown']}"]).json()["items"] == [], \
        "a finding of another account is not this account's to read"
    assert _lines(world, 21, [f"b-site:{world.seq['site']}"]).json()["items"] == [], \
        "nor from an account the person owns, whose scope is every repository of its own"
    assert set(world.github.graphql_tokens) == {"ghu_gh-code"}, "asked with the person's own token, never the App's"


def test_a_finding_s_lines_are_its_own_and_a_few_around_them(world, db, monkeypatch):
    ref = f"a-api:{world.seq['shown']}"
    excerpt = lambda: _lines(world, 21, [ref]).json()["items"][0]["excerpt"]  # noqa: E731
    db.execute("UPDATE findings SET line = 2, anchor_end_line = 4 WHERE seq = %s", (world.seq["shown"],))
    assert excerpt() == {"start": 1, "lines": [f"auth line {n}" for n in range(1, 7)], "flagged": {"from": 2, "to": 4}}, \
        "a finding of several lines near the top: nothing above line 1, two below its last"
    db.execute("UPDATE findings SET line = 3, anchor_end_line = 19 WHERE seq = %s", (world.seq["shown"],))
    cut = excerpt()
    assert cut["start"] == 1 and len(cut["lines"]) == github.LINES_MOST < 19, "a long finding is cut at what an answer carries"
    assert cut["flagged"] == {"from": 3, "to": github.LINES_MOST}, "and its own lines stop where the shown ones do"
    db.execute("UPDATE findings SET line = 20, anchor_end_line = NULL WHERE seq = %s", (world.seq["shown"],))
    assert excerpt() == {"start": 18, "lines": ["auth line 18", "auth line 19", "auth line 20"], "flagged": {"from": 20, "to": 20}}, \
        "the file's last line has nothing below it"
    monkeypatch.setitem(FILES, ("acme/api", "head-a-api", "api/auth.py"), "\n".join(["x" * 5000] * 20))
    assert {len(row) for row in excerpt()["lines"]} == {github.LINE_CHARS}, "a line is cut, however long the file's is"


def test_a_line_is_what_git_counts_as_one(world, db, monkeypatch):
    ref = f"a-api:{world.seq['shown']}"
    excerpt = lambda: _lines(world, 21, [ref]).json()["items"][0]["excerpt"]  # noqa: E731
    key = ("acme/api", "head-a-api", "api/auth.py")
    # the characters `str.splitlines` ends a line at and git does not, each inside a line above the finding's own
    odd = ["a form\x0cfeed", "a vertical\x0btab", "a next\x85line", "a line\u2028separator", "a paragraph\u2029separator",
           "a file\x1cseparator", "plain"]
    monkeypatch.setitem(FILES, key, "\n".join(odd + [f"auth line {n}" for n in range(8, 21)]))
    assert excerpt() == {"start": 8, "lines": [f"auth line {n}" for n in range(8, 13)], "flagged": {"from": 10, "to": 10}}, \
        "nothing but a newline ends a line, so the numbers are the file's own"
    db.execute("UPDATE findings SET line = 2 WHERE seq = %s", (world.seq["shown"],))
    assert excerpt()["lines"][:2] == odd[:2], "and such a line is handed on whole"
    # a carriage return before the newline is the line's ending, and the file's last newline begins no line
    monkeypatch.setitem(FILES, key, "one\r\ntwo\r\nthree\r\n")
    db.execute("UPDATE findings SET line = 3 WHERE seq = %s", (world.seq["shown"],))
    assert excerpt() == {"start": 1, "lines": ["one", "two", "three"], "flagged": {"from": 3, "to": 3}}
    db.execute("UPDATE findings SET line = 4 WHERE seq = %s", (world.seq["shown"],))
    assert _lines(world, 21, [ref]).json()["items"][0]["excerpt"] is None, "a file of three lines has no fourth"
    monkeypatch.setitem(FILES, key, "one\ntwo\n\n")
    db.execute("UPDATE findings SET line = 3 WHERE seq = %s", (world.seq["shown"],))
    assert excerpt()["lines"] == ["one", "two", ""], "an empty line before the end is a line"


def test_a_file_github_hands_no_text_for_has_no_lines(world, db, monkeypatch):
    ref = f"a-api:{world.seq['shown']}"
    item = lambda: _lines(world, 21, [ref]).json()["items"]  # noqa: E731
    assert item()[0]["excerpt"] is not None, "control"
    unread = [{"finding_ref": ref, "path": "api/auth.py", "line": 10, "end_line": None, "excerpt": None}]
    for said in ({"isBinary": True}, {"isTruncated": True}, {"text": None}):
        monkeypatch.setitem(BLOBS, "api/auth.py", said)
        assert item() == unread, said
    monkeypatch.delitem(BLOBS, "api/auth.py")
    db.execute("UPDATE findings SET line = 21 WHERE seq = %s", (world.seq["shown"],))
    assert item() == [{**unread[0], "line": 21}], "the file has no such line: it is not the file the finding was made on"
    db.execute("UPDATE findings SET line = 10 WHERE seq = %s", (world.seq["shown"],))
    monkeypatch.delitem(FILES, ("acme/api", "head-a-api", "api/auth.py"))
    assert item() == unread, "GitHub holds no such file at that commit: the finding is still named, without lines"
    db.execute("UPDATE findings SET line = NULL WHERE seq = %s", (world.seq["shown"],))
    assert item() == [], "a finding with no line on record points at no place, and is not looked up"


def test_a_read_github_did_not_answer_is_said_as_a_whole(world):
    world.down.append(True)
    for answer in (_titles(world, 21, ["acme/api#11"]), _sentences(world, 21, [f"a-api:{world.seq['shown']}"]),
                   _lines(world, 21, [f"a-api:{world.seq['shown']}"])):
        assert answer.status_code == 200 and answer.json()["state"] == "unreadable" and answer.json()["items"] == []
    world.down.clear()
    assert _titles(world, 21, ["acme/api#11"]).json()["state"] == "ok", "control"
    # an answer that is not a 200 is no answer, whatever it carries: every read sorts it the one way (`github._answered`)
    real = world.github.graphql
    world.github.graphql = lambda body: (202, real(body)[1])
    for answer in (_titles(world, 21, ["acme/api#11"]), _sentences(world, 21, [f"a-api:{world.seq['shown']}"]),
                   _lines(world, 21, [f"a-api:{world.seq['shown']}"])):
        assert answer.json()["state"] == "unreadable" and answer.json()["items"] == []
    world.github.graphql = real
    assert _lines(world, 21, [f"a-api:{world.seq['shown']}"]).json()["state"] == "ok", "control"
    world.github.repository_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    member = _titles(world, 22, ["beta/site#21"]).json()
    assert member["scope"]["state"] == "unreadable" and member["state"] == "unreadable" and member["items"] == []


def test_the_live_reads_refuse_what_is_not_a_pull_request_or_a_finding(world, db):
    for bad in (["acme/api"], ["#11"], [], [f"acme/api#{n}" for n in range(1, github.TITLES_PER_CALL + 2)]):
        refused(_titles(world, 21, bad), 400, "validation_failed")
    for bad in (["a-api"], ["a-api:x"], [], [":12"], ["a-api:" + "9" * 19], ["a-api:" + "9" * 5000]):
        refused(_sentences(world, 21, bad), 400, "validation_failed")
        refused(_lines(world, 21, bad), 400, "validation_failed")
    files = [f"a-api:{_finding(db, 'a-api', 8000 + n, f'api/many{n}.py')}" for n in range(github.LINES_FILES_PER_CALL + 1)]
    refused(_lines(world, 21, files), 400, "validation_failed")
    assert _lines(world, 21, files[:-1]).status_code == 200, "control: a page of files is read"
    assert _sentences(world, 21, ["a-api:" + "9" * 18]).json()["items"] == [], "control: 18 digits are read, and match none"
    refused(_search(world, q="api", installation_id="9" * 5000), 404, "not_found")
