"""The repo diary's reads of GitHub (spec §5.3): what each helper asks, what it makes of the answer, and what it raises.

WHERE THE FIXTURES CAME FROM. Every `diary_*.json` beside this file is MADE UP IN THE SHAPE OF A REAL ANSWER. Each was
read once, read-only, on 2026-10-31 from public repositories with `gh api` (REST) or `gh api graphql` (the query text is
the helper's own: the answers were produced by calling the helpers with a `request` that shelled out, so the fixture and
the query cannot differ), and then every login, name, title, sha, id and project word in it was replaced by a made-up
one: the same recorded value by the same made-up value in every file, so what one answer says of another still holds.
Counts, times, flags and the structure GitHub answered in were kept. The repository names below are the made-up ones.

  diary_gql_pulls.json          `pell/notebark`, `merged_pull_requests` (first=100), cut to three nodes in the order
                                GitHub listed them: pull requests 1369 (a person, commits at +01:00), 1362 (a
                                Dependabot PR) and 1259 (121 files, of which the listing carries 100). `pageInfo` is
                                GitHub's, from the 100-node page the nodes were cut from.
  diary_gql_pull_bases.json     NOT AN ANSWER OF ITS OWN: `diary_gql_pulls.json` above with each node cut to the four
                                fields `merged_pull_bases` asks for (`number baseRefName mergedAt updatedAt`) and its
                                `pageInfo` kept, so the slim count reads exactly the nodes the full listing read.
  diary_gql_pr_files.json       `pell/notebark` pull request 1259, `pull_request_paths`: both pages, 100 and 21 paths.
  diary_gql_history.json        `pell/notebark`, `branch_commits("main", since=2026-10-21, first=100)`, cut to three
                                commits: a Dependabot commit with an associated pull request, a commit with none, and a
                                commit of pull request 1369 authored at +01:00.
  diary_gql_commit_pulls.json   `pell/notebark`, `commit_pulls` for three shas: the merge commit of pull request 1345
                                (two parents), the commit of 1369 above, and the all-zero id, which GitHub answers with
                                `null`.
  diary_gql_tags.json           `vexa-project/vexa-go`, `repository_tags(first=5)`, cut to three: an annotated tag, a
                                lightweight tag, an annotated tag. (`pell/notebark` has one tag, and a lightweight one.)
  diary_rest_commit.json        `GET /repos/pell/notebark/commits/e8a8cefe…`, cut to `sha`, `stats` and each file's
                                name and counts: the patches were someone's code.
  diary_gql_changed_files.json  `changedFilesIfAvailable` of that same commit.
  diary_rest_compare.json       `GET /repos/pell/notebark/compare/main...e8a8cefe…`, cut to `status`, `ahead_by`, `behind_by`.
  diary_rest_pull_user.json     `GET /repos/pell/notebark/pulls/1362`, cut to `user.login` and `user.type`: how REST and
                                webhooks spell the bot whose GraphQL login is `dependabot`.
  diary_gql_missing_pull.json   `pell/notebark`, `merged_pull_request(999999)`: `pullRequest: null` PLUS a NOT_FOUND error on
                                `["repository", "pullRequest"]`. GitHub never answers "not there" with the null alone.
  diary_gql_missing_repository.json
                                `pell/no-such-repo-diary-probe` (does not exist), the same query: `repository: null` PLUS a
                                NOT_FOUND error on `["repository"]`. The `tags`, `branch_commits` and `commit_pulls` queries
                                were read against it too: the answer differs only in `locations`.
  diary_rest_rate_limit.json    `GET /rate_limit`, read on 2026-11-01 with a user token (an installation token's answer
                                has the same shape), whole: it holds limits and epoch resets and nothing else. Its
                                `resources.core` carries `limit`, `remaining`, `reset` and `used` and NO `resource` key,
                                unlike GitHub's documentation of the endpoint.
  diary_rest_installation_repositories.json
                                THE ONE PART THAT IS NOT A WHOLE ANSWER. `GET /installation/repositories` needs an
                                installation token this checkout cannot hold, so the two items are `GET /repos/{o}/{r}`
                                of `pell/notebark` and `K9-Meadow/k9-meadow` cut to the fields the helper reads, which
                                are the same repository object that listing returns, in a `total_count` / `repositories`
                                envelope written by hand from GitHub's documentation.

No expected value below is typed from the fixtures: they are read out of them. Two things are not even shaped after an
answer, and are named where they are made: `_rest_commit_with(files=300)` pads the commit to GitHub's file cap (the cap
is what is tested and no sample commit is known to pass it), and `_one_pull_answer` wraps a node in the single-pull
envelope.
Other hand-typed envelopes stay where a test only needs an answer's SHAPE (`{"data": {"repository": {"ref": None}}}` for a
branch that does not exist was checked against GitHub on 2026-10-31 and is exactly what it answers, with no `errors`).
"""
from __future__ import annotations

import json
import pathlib
from datetime import datetime, timedelta, timezone

import pytest

from diffox.service import diary, github

_HERE = pathlib.Path(__file__).parent


def _load(name):
    return json.loads((_HERE / name).read_text())


PULLS = _load("diary_gql_pulls.json")
PULL_BASES = _load("diary_gql_pull_bases.json")
PR_FILES = _load("diary_gql_pr_files.json")
HISTORY = _load("diary_gql_history.json")
COMMIT_PULLS = _load("diary_gql_commit_pulls.json")
TAGS = _load("diary_gql_tags.json")
REST_COMMIT = _load("diary_rest_commit.json")
CHANGED_FILES = _load("diary_gql_changed_files.json")
COMPARE = _load("diary_rest_compare.json")
PULL_USER = _load("diary_rest_pull_user.json")
INSTALLED = _load("diary_rest_installation_repositories.json")
MISSING_PULL = _load("diary_gql_missing_pull.json")
MISSING_REPOSITORY = _load("diary_gql_missing_repository.json")
RATE_LIMIT = _load("diary_rest_rate_limit.json")

_PULL_NODES = PULLS["data"]["repository"]["pullRequests"]["nodes"]
_PULL_PAGE = PULLS["data"]["repository"]["pullRequests"]["pageInfo"]
_PR0 = _PULL_NODES[0]
_PR0_DATE = _PR0["commits"]["nodes"][0]["commit"]["author"]["date"]
_BOT_PR = next(n["number"] for n in _PULL_NODES if n["author"]["__typename"] == "Bot")
_BIG_PR = next(n["number"] for n in _PULL_NODES if n["changedFiles"] > 100)


def _when(text):
    return datetime.fromisoformat(text)


_SINCE = min(_when(n["mergedAt"]) for n in _PULL_NODES) - timedelta(days=1)
_AFTER_LAST_UPDATED = _when(_PULL_NODES[-1]["updatedAt"]) + timedelta(seconds=1)

_CP_NODES = COMMIT_PULLS["data"]["repository"]
_CP_SHAS = ["84b5f6744ed2d2339204a407da07b2303c524b3b", "e8a8cefecc5e9d9bb48420ceecc6896bb45c717a", "0" * 40]
_CP_MERGE, _CP_PULLED, _CP_UNKNOWN = _CP_SHAS
_CP_MERGE_PARENTS = _CP_NODES["c0"]["parents"]["totalCount"]
_CP_PULL = _CP_NODES["c1"]["associatedPullRequests"]["nodes"][0]

_CHANGED_FILES = CHANGED_FILES["data"]["repository"]["object"]["changedFilesIfAvailable"]
_HISTORY_NODES = HISTORY["data"]["repository"]["ref"]["target"]["history"]["nodes"]
_TAG_NODES = TAGS["data"]["repository"]["refs"]["nodes"]
_INSTALLED0 = INSTALLED["repositories"][0]


class _Fake:
    """A `request` stand-in. `.answering(*bodies)` answers `(200, body)` in order and repeats the last; a body given as
    `(status, body)` answers that status. It counts `.calls` and keeps each call's `method`, `path` and `body`."""

    def __init__(self):
        self.calls = 0
        self.methods, self.paths, self.bodies = [], [], []

    def answering(self, *bodies):
        def request(method, path, *, token, body=None, **kw):
            answer = bodies[min(self.calls, len(bodies) - 1)]
            self.calls += 1
            self.methods.append(method)
            self.paths.append(path)
            self.bodies.append(body)
            return answer if isinstance(answer, tuple) else (200, answer)
        return request

    def raising(self, exc):
        def request(method, path, *, token, body=None, **kw):
            self.calls += 1
            raise exc
        return request


@pytest.fixture()
def fake():
    return _Fake()


def _pulls(fake, **kw):
    return github.merged_pull_requests("t", "acme/widgets", since=_SINCE, request=fake.answering(PULLS), **kw).items


def _rest_commit_with(*, files):
    """THE COMMIT'S BODY PADDED to `files` entries with numbered paths: GitHub lists at most 300 and no sample
    commit is known to reach it, so the cap is made here."""
    padded = dict(REST_COMMIT)
    padded["files"] = [{"filename": f"pad/{i:03d}.txt"} for i in range(files)]
    return padded


def _one_pull_answer(node):
    """A pull request node of the listing in the envelope `merged_pull_request`'s query is answered in."""
    return {"data": {"repository": {"pullRequest": node}}}


# --- the fixtures are discriminating ------------------------------------------------------------------------------


def test_the_fixtures_can_tell_the_cases_apart():
    assert diary.utc_offset_minutes(_PR0_DATE) not in (None, 0)                  # an offset worth reading
    assert len(_PULL_NODES) == 3 and _BOT_PR != _PR0["number"] != _BIG_PR
    assert _AFTER_LAST_UPDATED <= _when(_PR0["mergedAt"])                        # the first node survives the stop test
    assert [n["updatedAt"] for n in _PULL_NODES] == sorted((n["updatedAt"] for n in _PULL_NODES), reverse=True)
    assert _PULL_PAGE["hasNextPage"] is True and _PULL_PAGE["endCursor"]
    kinds = {("oid" in n["target"], "target" in n["target"]) for n in _TAG_NODES}
    assert kinds == {(True, False), (False, True)}                              # lightweight and annotated both
    assert _CP_MERGE_PARENTS == 2 and _CP_NODES["c2"] is None


# --- merged pull requests -----------------------------------------------------------------------------------------


def test_merged_pull_requests_read_the_pull_request_s_own_totals(fake):
    page = github.merged_pull_requests("t", "acme/widgets", since=_SINCE, first=50, request=fake.answering(PULLS))
    p = page.items[0]
    assert (p.changed_files, p.additions, p.deletions) == (_PR0["changedFiles"], _PR0["additions"], _PR0["deletions"])
    assert p.merge_commit_sha == _PR0["mergeCommit"]["oid"] and p.utc_offset == diary.utc_offset_minutes(_PR0_DATE)
    assert (p.number, p.title, p.base_ref, p.head_ref, p.cross_repository) == (
        _PR0["number"], _PR0["title"], _PR0["baseRefName"], _PR0["headRefName"], _PR0["isCrossRepository"])
    assert (p.author_login, p.merged_by_login) == (_PR0["author"]["login"], _PR0["mergedBy"]["login"])
    assert (p.merged_at, p.updated_at) == (_when(_PR0["mergedAt"]), _when(_PR0["updatedAt"]))
    assert p.paths == tuple(f["path"] for f in _PR0["files"]["nodes"]) and p.paths_complete is True
    assert [i.number for i in page.items] == [n["number"] for n in _PULL_NODES]
    assert page.next_cursor == _PULL_PAGE["endCursor"]                          # GitHub said there is more


def test_a_bot_author_reads_with_its_bot_suffix(fake):                          # Review Focus 2
    bot = next(p for p in _pulls(fake) if p.number == _BOT_PR)
    raw = next(n for n in _PULL_NODES if n["number"] == _BOT_PR)["author"]["login"]
    assert not raw.endswith("[bot]")                                             # GraphQL spells it without
    assert bot.author_login == raw + "[bot]" and diary.is_bot(bot.author_login)
    person = next(p for p in _pulls(fake) if p.number == _PR0["number"])
    assert not diary.is_bot(person.author_login) and person.author_login == _PR0["author"]["login"]


def test_graphql_and_rest_spell_the_same_bot_one_way(fake):
    """The claim behind the suffix: REST (and so a webhook) says `dependabot[bot]` where GraphQL says `dependabot`."""
    bot = next(p for p in _pulls(fake) if p.number == _BOT_PR)
    assert PULL_USER["number"] == _BOT_PR and PULL_USER["user"]["type"] == "Bot"
    assert bot.author_login == PULL_USER["user"]["login"]


def test_a_pull_request_with_more_files_than_the_listing_says_its_paths_are_incomplete(fake):
    big = next(p for p in _pulls(fake) if p.number == _BIG_PR)
    assert len(big.paths) == 100 and big.paths_complete is False
    assert big.changed_files == next(n for n in _PULL_NODES if n["number"] == _BIG_PR)["changedFiles"] > 100


def test_the_listing_stops_at_the_first_pull_request_older_than_since(fake):
    page = github.merged_pull_requests("t", "acme/widgets", since=_AFTER_LAST_UPDATED, request=fake.answering(PULLS))
    assert page.items                                                            # a floor: `all` over nothing is True
    assert page.next_cursor is None and all(p.merged_at >= _AFTER_LAST_UPDATED for p in page.items)
    assert len(page.items) < len(_PULL_NODES)                                    # and it did stop short of the page


def test_a_pull_request_updated_since_but_merged_before_is_skipped_and_the_listing_goes_on(fake):
    last = _PULL_NODES[-1]
    page = github.merged_pull_requests("t", "acme/widgets", since=_when(last["updatedAt"]), request=fake.answering(PULLS))
    assert _when(last["mergedAt"]) < _when(last["updatedAt"])                    # the case exists in the fixture
    assert [p.number for p in page.items] == [n["number"] for n in _PULL_NODES[:-1]]
    assert page.next_cursor == _PULL_PAGE["endCursor"]                          # no node was older than since: not stopped


def test_the_repository_and_the_page_travel_as_variables_not_query_text(fake):
    github.merged_pull_requests("t", "acme/widgets", since=_SINCE, after="CUR", first=7, request=fake.answering(PULLS))
    sent = fake.bodies[0]
    assert sent["variables"] == {"owner": "acme", "name": "widgets", "first": 7, "after": "CUR"}
    assert "acme" not in sent["query"] and "widgets" not in sent["query"] and "CUR" not in sent["query"]
    assert fake.methods == ["POST"] and fake.paths == ["/graphql"]


# --- the branch count's slim listing ----------------------------------------------------------------------------


def test_the_slim_fixture_is_the_full_answer_cut_to_four_fields():
    """The provenance, asserted: same nodes, same order, same page, and nothing a count does not read."""
    slim = PULL_BASES["data"]["repository"]["pullRequests"]
    assert slim["pageInfo"] == _PULL_PAGE
    assert slim["nodes"] == [{k: n[k] for k in ("number", "baseRefName", "mergedAt", "updatedAt")} for n in _PULL_NODES]


def test_merged_pull_bases_read_each_pull_request_s_base_and_times(fake):
    page = github.merged_pull_bases("t", "acme/widgets", since=_SINCE, request=fake.answering(PULL_BASES))
    assert [(b.number, b.base_ref, b.merged_at, b.updated_at) for b in page.items] == [
        (n["number"], n["baseRefName"], _when(n["mergedAt"]), _when(n["updatedAt"])) for n in _PULL_NODES]
    assert page.next_cursor == _PULL_PAGE["endCursor"]


def test_the_slim_listing_asks_for_no_files_and_no_commits_and_sends_its_page_as_variables(fake):
    github.merged_pull_bases("t", "acme/widgets", since=_SINCE, after="CUR", first=100, request=fake.answering(PULL_BASES))
    sent = fake.bodies[0]
    assert sent["variables"] == {"owner": "acme", "name": "widgets", "first": 100, "after": "CUR"}
    assert "files" not in sent["query"] and "commits" not in sent["query"] and "title" not in sent["query"]
    assert "baseRefName" in sent["query"] and "pageInfo" in sent["query"]  # the control: it is the listing
    github.merged_pull_requests("t", "acme/widgets", since=_SINCE, request=fake.answering(PULLS))
    assert "files" in fake.bodies[1]["query"]  # the control: the full listing does ask for them


def test_the_slim_listing_stops_where_the_full_one_stops(fake):
    for since in (_AFTER_LAST_UPDATED, _when(_PULL_NODES[-1]["updatedAt"])):
        full = github.merged_pull_requests("t", "acme/widgets", since=since, request=fake.answering(PULLS))
        slim = github.merged_pull_bases("t", "acme/widgets", since=since, request=fake.answering(PULL_BASES))
        assert [b.number for b in slim.items] == [p.number for p in full.items]
        assert slim.next_cursor == full.next_cursor
    assert len(slim.items) < len(_PULL_NODES)  # the control: the second `since` did skip one


def test_a_slim_node_without_a_base_or_a_time_is_refused(fake):
    for broken in ({"baseRefName": None}, {"mergedAt": None}, {"number": True}):
        node = dict(PULL_BASES["data"]["repository"]["pullRequests"]["nodes"][0], **broken)
        answer = {"data": {"repository": {"pullRequests": {"pageInfo": _PULL_PAGE, "nodes": [node]}}}}
        with pytest.raises(github.GitHubError):
            github.merged_pull_bases("t", "acme/widgets", since=_SINCE, request=_Fake().answering(answer))


def test_an_answer_with_nothing_to_count_reads_none_never_zero(fake):
    node = {k: v for k, v in _PR0.items() if k not in ("changedFiles", "additions", "deletions", "mergeCommit", "commits",
                                                      "author", "files")}
    bare = {"data": {"repository": {"pullRequests": {"pageInfo": {"hasNextPage": False, "endCursor": "x"}, "nodes": [node]}}}}
    page = github.merged_pull_requests("t", "acme/widgets", since=_SINCE, request=fake.answering(bare))
    p = page.items[0]
    assert (p.changed_files, p.additions, p.deletions, p.merge_commit_sha, p.utc_offset, p.author_login) == (None,) * 6
    assert p.paths == () and p.paths_complete is False and page.next_cursor is None


def test_a_repository_github_will_not_show_is_an_error_not_an_empty_page(fake):
    with pytest.raises(github.GitHubError) as e:
        github.merged_pull_requests("t", "acme/widgets", since=_SINCE, request=fake.answering(MISSING_REPOSITORY))
    assert e.value.status == 404


@pytest.mark.parametrize("ask", [
    lambda f: github.merged_pull_request("t", "acme/widgets", 3, request=f),
    lambda f: github.pull_request_paths("t", "acme/widgets", 3, request=f),
    lambda f: github.branch_commits("t", "acme/widgets", "main", since=_SINCE, request=f),
    lambda f: github.commit_pulls("t", "acme/widgets", ["c1"], request=f),
    lambda f: github.repository_tags("t", "acme/widgets", request=f),
], ids=["pull", "paths", "history", "commit_pulls", "tags"])
def test_no_helper_reads_a_repository_github_will_not_show_as_nothing_there(fake, ask):
    with pytest.raises(github.GitHubError) as e:
        ask(fake.answering(MISSING_REPOSITORY))
    assert e.value.status == 404


def test_a_cut_commit_listing_whose_repository_vanishes_is_an_error_too(fake):
    with pytest.raises(github.GitHubError):
        github.commit_stats("t", "acme/widgets", "c1",
                            request=fake.answering(_rest_commit_with(files=300), MISSING_REPOSITORY))


def test_one_merged_pull_request_reads_as_the_listing_reads_it(fake):
    one = github.merged_pull_request("t", "acme/widgets", _PR0["number"], request=fake.answering(_one_pull_answer(_PR0)))
    assert one == _pulls(_Fake())[0]
    assert fake.bodies[0]["variables"] == {"owner": "acme", "name": "widgets", "number": _PR0["number"]}


def test_a_pull_request_that_does_not_exist_is_none_as_github_answers_it(fake):
    assert MISSING_PULL["data"]["repository"]["pullRequest"] is None and MISSING_PULL["errors"][0]["type"] == "NOT_FOUND"
    assert github.merged_pull_request("t", "acme/widgets", 999999, request=fake.answering(MISSING_PULL)) is None


def test_a_pull_request_in_a_repository_that_does_not_exist_is_not_none_but_a_404(fake):
    with pytest.raises(github.GitHubError) as e:
        github.merged_pull_request("t", "acme/widgets", 1, request=fake.answering(MISSING_REPOSITORY))
    assert e.value.status == 404


def test_only_the_not_found_on_the_pull_request_is_forgiven(fake):
    other = {**MISSING_PULL, "errors": [{**MISSING_PULL["errors"][0], "type": "FORBIDDEN"}]}
    with pytest.raises(github.GitHubError) as e:
        github.merged_pull_request("t", "acme/widgets", 1, request=fake.answering(other))
    assert e.value.status == 200                                                  # not a NOT_FOUND: keeps the answer's status
    two = {**MISSING_PULL, "errors": MISSING_PULL["errors"] + [{"type": "SERVICE_UNAVAILABLE", "path": ["repository"]}]}
    with pytest.raises(github.GitHubError):
        github.merged_pull_request("t", "acme/widgets", 1, request=fake.answering(two))


def test_the_paths_of_a_pull_request_number_that_does_not_exist_are_a_404_not_an_empty_tuple(fake):
    with pytest.raises(github.GitHubError) as e:
        github.pull_request_paths("t", "acme/widgets", 999999, request=fake.answering(MISSING_PULL))
    assert e.value.status == 404


def test_a_pull_request_that_exists_and_is_not_merged_is_an_error(fake):
    open_node = dict(_PR0, mergedAt=None)
    with pytest.raises(github.GitHubError):
        github.merged_pull_request("t", "acme/widgets", 9, request=fake.answering(_one_pull_answer(open_node)))


def test_pull_request_paths_follow_the_cursor_up_to_the_limit(fake):
    first, second = (page["data"]["repository"]["pullRequest"]["files"] for page in PR_FILES)
    every = tuple(f["path"] for f in first["nodes"] + second["nodes"])
    assert first["pageInfo"]["hasNextPage"] and not second["pageInfo"]["hasNextPage"] and len(every) > 100
    got = github.pull_request_paths("t", "acme/widgets", _BIG_PR, request=fake.answering(*PR_FILES))
    assert got == every and fake.calls == 2
    assert fake.bodies[1]["variables"]["after"] == first["pageInfo"]["endCursor"]
    cut = _Fake()
    assert github.pull_request_paths("t", "acme/widgets", _BIG_PR, limit=100, request=cut.answering(*PR_FILES)) == every[:100]
    assert cut.calls == 1                                                        # the limit was met: no second read
    short = _Fake()
    assert github.pull_request_paths("t", "acme/widgets", _BIG_PR, limit=105, request=short.answering(*PR_FILES)) == every[:105]


# --- rate limits and other failures -------------------------------------------------------------------------------


def test_a_graphql_rate_limit_is_RateLimited(fake):
    with pytest.raises(github.RateLimited) as e:
        github.commit_pulls("t", "acme/widgets", ["c1"],
                            request=fake.answering({"errors": [{"type": "RATE_LIMITED", "message": "x"}]}))
    assert e.value.retry_after_s is None


def test_a_rest_rate_refusal_passes_through_unchanged(fake):
    with pytest.raises(github.RateLimited) as e:
        github.commit_stats("t", "acme/widgets", "c1", request=fake.raising(github.RateLimited("r", status=403, retry_after_s=12)))
    assert e.value.retry_after_s == 12


def test_a_graphql_error_that_is_not_a_rate_limit_is_a_GitHubError_that_is_not_RateLimited(fake):
    with pytest.raises(github.GitHubError) as e:
        github.repository_tags("t", "acme/widgets", request=fake.answering({"errors": [{"type": "NOT_FOUND", "message": "m"}]}))
    assert not isinstance(e.value, github.RateLimited) and "NOT_FOUND" in str(e.value)


def test_a_partial_answer_is_an_error_too(fake):
    partial = dict(TAGS, errors=[{"type": "SERVICE_UNAVAILABLE", "message": "m"}])
    with pytest.raises(github.GitHubError):
        github.repository_tags("t", "acme/widgets", request=fake.answering(partial))


def test_no_helper_waits_out_a_limit(fake, monkeypatch):
    import time
    monkeypatch.setattr(time, "sleep", lambda s: pytest.fail("a helper slept"))
    with pytest.raises(github.RateLimited):
        github.merged_pull_requests("t", "acme/widgets", since=_SINCE,
                                    request=fake.answering({"errors": [{"type": "RATE_LIMITED"}]}))


def test_a_repository_that_is_not_owner_slash_name_is_refused_before_anything_is_asked(fake):
    for bad in ("acme", "acme/widgets/x", "a b/c", "../x", ""):
        with pytest.raises(ValueError):
            github.repository_tags("t", bad, request=fake.answering(TAGS))
    assert fake.calls == 0


# --- branch history -----------------------------------------------------------------------------------------------


def test_branch_commits_read_author_time_offset_and_the_pulls_of_each_commit(fake):
    since = datetime(2026, 10, 21, tzinfo=timezone(timedelta(hours=2)))
    page = github.branch_commits("t", "acme/widgets", "release/x", since=since, first=100, request=fake.answering(HISTORY))
    assert [c.sha for c in page.items] == [n["oid"] for n in _HISTORY_NODES]
    bot, plain, pulled = page.items
    raw_bot = _HISTORY_NODES[0]
    assert bot.subject == raw_bot["messageHeadline"] and bot.author_name == raw_bot["author"]["name"]
    assert bot.author_login == raw_bot["author"]["user"]["login"] and diary.is_bot(bot.author_login, bot.author_name)
    assert plain.pulls == () and plain.author_login == _HISTORY_NODES[1]["author"]["user"]["login"]
    node = _HISTORY_NODES[2]
    assert pulled.committed_at == _when(node["committedDate"]) and pulled.committed_at.utcoffset() == timedelta(0)
    assert pulled.utc_offset == diary.utc_offset_minutes(node["author"]["date"]) not in (None, 0)
    want = node["associatedPullRequests"]["nodes"][0]
    assert pulled.pulls == (diary.AssociatedPull(want["number"], want["merged"], want["baseRefName"], want["headRefName"],
                                                 want["isCrossRepository"]),)
    assert page.next_cursor == HISTORY["data"]["repository"]["ref"]["target"]["history"]["pageInfo"]["endCursor"]
    sent = fake.bodies[0]["variables"]
    assert sent["ref"] == "refs/heads/release/x" and sent["since"] == "2026-10-20T22:00:00Z" and sent["first"] == 100
    assert "release/x" not in fake.bodies[0]["query"]


def test_a_branch_github_does_not_have_reads_as_an_empty_page(fake):
    page = github.branch_commits("t", "acme/widgets", "gone", since=_SINCE,
                                 request=fake.answering({"data": {"repository": {"ref": None}}}))
    assert page.items == () and page.next_cursor is None


def test_a_since_without_a_zone_is_refused(fake):
    with pytest.raises(ValueError):
        github.branch_commits("t", "acme/widgets", "main", since=datetime(2026, 10, 21), request=fake.answering(HISTORY))


# --- commit pulls -------------------------------------------------------------------------------------------------


def test_commit_pulls_asks_fifty_at_a_time(fake):
    github.commit_pulls("t", "acme/widgets", [f"s{i}" for i in range(120)], request=fake.answering(COMMIT_PULLS))
    assert fake.calls == 3
    assert [len([k for k in b["variables"] if k.startswith("s")]) for b in fake.bodies] == [50, 50, 20]


def test_commit_pulls_read_each_commit_s_pulls_head_and_parent_count(fake):
    links = github.commit_pulls("t", "acme/widgets", _CP_SHAS, request=fake.answering(COMMIT_PULLS))
    assert set(links) == set(_CP_SHAS) and links[_CP_MERGE].parents == _CP_MERGE_PARENTS
    p = links[_CP_PULLED].pulls[0]
    assert (p.number, p.merged, p.base_ref, p.head_ref, p.cross_repository) == (
        _CP_PULL["number"], _CP_PULL["merged"], _CP_PULL["baseRefName"], _CP_PULL["headRefName"], _CP_PULL["isCrossRepository"])
    assert links[_CP_PULLED].parents == _CP_NODES["c1"]["parents"]["totalCount"]


def test_a_commit_github_does_not_answer_is_a_key_with_nothing_known(fake):
    links = github.commit_pulls("t", "acme/widgets", _CP_SHAS, request=fake.answering(COMMIT_PULLS))
    assert links[_CP_UNKNOWN] == github.CommitLinks((), None)                    # no pulls, and parents None, not 0
    assert github.commit_pulls("t", "acme/widgets", [], request=fake.answering(COMMIT_PULLS)) == {}
    assert fake.calls == 1                                                       # the empty ask made no call


def test_the_shas_travel_as_variables(fake):
    github.commit_pulls("t", "acme/widgets", _CP_SHAS, request=fake.answering(COMMIT_PULLS))
    sent = fake.bodies[0]
    assert sent["variables"] == {"owner": "acme", "name": "widgets", **{f"s{i}": s for i, s in enumerate(_CP_SHAS)}}
    assert not any(s in sent["query"] for s in _CP_SHAS)


# --- one commit ---------------------------------------------------------------------------------------------------


def test_commit_stats_keep_three_hundred_paths_and_count_the_rest(fake):
    s = github.commit_stats("t", "acme/widgets", "c1", request=fake.answering(_rest_commit_with(files=300), CHANGED_FILES))
    assert len(s.paths) == 300 and s.files_changed == _CHANGED_FILES
    assert fake.methods == ["GET", "POST"] and fake.bodies[1]["variables"]["sha"] == "c1"


def test_a_commit_listing_under_the_cap_is_its_own_count_and_costs_one_call(fake):
    s = github.commit_stats("t", "acme/widgets", "c1", request=fake.answering(REST_COMMIT))
    assert s.paths == tuple(f["filename"] for f in REST_COMMIT["files"]) and s.files_changed == len(REST_COMMIT["files"])
    assert (s.additions, s.deletions) == (REST_COMMIT["stats"]["additions"], REST_COMMIT["stats"]["deletions"])
    assert fake.calls == 1 and fake.paths == ["/repos/acme/widgets/commits/c1"]


def test_a_cut_listing_with_no_count_from_github_reads_none_not_three_hundred(fake):
    unknown = {"data": {"repository": {"object": {"changedFilesIfAvailable": None}}}}
    s = github.commit_stats("t", "acme/widgets", "c1", request=fake.answering(_rest_commit_with(files=300), unknown))
    assert s.files_changed is None and len(s.paths) == 300


def test_paths_are_kept_to_the_diary_s_limit(fake, monkeypatch):
    monkeypatch.setattr(diary, "PATHS_KEPT", 5)
    s = github.commit_stats("t", "acme/widgets", "c1", request=fake.answering(_rest_commit_with(files=300), CHANGED_FILES))
    assert s.paths == tuple(f"pad/{i:03d}.txt" for i in range(5)) and s.files_changed == _CHANGED_FILES


def test_a_commit_with_nothing_to_measure_reads_none(fake):
    s = github.commit_stats("t", "acme/widgets", "c1", request=fake.answering({"sha": "c1"}))
    assert s == github.CommitStats(None, None, None, ())


@pytest.mark.parametrize("status, on", [("identical", True), ("behind", True), ("ahead", False), ("diverged", False)])
def test_a_commit_is_on_a_branch_when_the_compare_reads_behind_or_identical(fake, status, on):
    assert github.commit_on_branch("t", "acme/widgets", "main", "c1",
                                   request=fake.answering({**COMPARE, "status": status})) is on
    assert fake.paths[-1].endswith("/compare/main...c1")                        # the branch is the base, the commit the head


def test_the_fixture_compare_of_a_default_branch_commit_reads_as_on_the_branch(fake):
    assert github.commit_on_branch("t", "acme/widgets", "main", "c1", request=fake.answering(COMPARE)) is True


def test_a_branch_with_a_slash_is_quoted_into_the_compare_path(fake):
    github.commit_on_branch("t", "acme/widgets", "chore/x y", "c1", request=fake.answering(COMPARE))
    assert fake.paths[-1] == "/repos/acme/widgets/compare/chore%2Fx%20y...c1"


def test_a_compare_that_is_not_a_200_or_names_no_status_raises(fake):
    with pytest.raises(github.GitHubError):
        github.commit_on_branch("t", "acme/widgets", "main", "c1", request=fake.answering((202, COMPARE)))
    with pytest.raises(github.GitHubError):
        github.commit_on_branch("t", "acme/widgets", "main", "c1", request=fake.answering({"ahead_by": 0}))


# --- tags and the installation ------------------------------------------------------------------------------------


def test_a_tag_is_its_commit_whether_annotated_or_not(fake):
    page = github.repository_tags("t", "acme/widgets", first=5, after="C", request=fake.answering(TAGS))
    assert [t.name for t in page.items] == [n["name"] for n in _TAG_NODES]
    for tag, node in zip(page.items, _TAG_NODES):
        commit = node["target"] if "oid" in node["target"] else node["target"]["target"]
        assert (tag.sha, tag.tagged_at) == (commit["oid"], _when(commit["committedDate"]))
    assert page.next_cursor == TAGS["data"]["repository"]["refs"]["pageInfo"]["endCursor"]
    assert fake.bodies[0]["variables"] == {"owner": "acme", "name": "widgets", "first": 5, "after": "C"}


def test_a_tag_on_something_that_is_not_a_commit_is_left_out(fake):
    odd = {"data": {"repository": {"refs": {"pageInfo": {"hasNextPage": False, "endCursor": "x"},
                                            "nodes": [{"name": "tree-tag", "target": {}}, _TAG_NODES[1]]}}}}
    page = github.repository_tags("t", "acme/widgets", request=fake.answering(odd))
    assert [t.name for t in page.items] == [_TAG_NODES[1]["name"]] and page.next_cursor is None


def test_installed_repositories_carry_pushed_at_and_default_branch(fake):
    r = github.installed_repositories("t", request=fake.answering(INSTALLED))[0]
    assert r.default_branch == _INSTALLED0["default_branch"] and r.pushed_at is not None
    assert (r.id, r.full_name, r.pushed_at) == (_INSTALLED0["id"], _INSTALLED0["full_name"], _when(_INSTALLED0["pushed_at"]))
    assert len(github.installed_repositories("t", request=_Fake().answering(INSTALLED))) == len(INSTALLED["repositories"])
    assert fake.paths[0].startswith("/installation/repositories?")


def test_a_repository_with_no_push_yet_has_no_pushed_at(fake):
    never = {"total_count": 1, "repositories": [{**_INSTALLED0, "pushed_at": None}]}
    assert github.installed_repositories("t", request=fake.answering(never))[0].pushed_at is None


def test_the_installation_list_goes_on_page_by_page_and_refuses_to_be_cut(fake):
    def page(start):
        return {"total_count": 99999, "repositories": [{**_INSTALLED0, "id": start + i, "full_name": f"o/r{start + i}"}
                                                       for i in range(github.REPO_PER_PAGE)]}
    pages = [page(n * github.REPO_PER_PAGE) for n in range(github.REPO_PAGES)]
    with pytest.raises(github.GitHubError):
        github.installed_repositories("t", request=fake.answering(*pages))
    assert fake.calls == github.REPO_PAGES                                       # it read every page it may, then said so
    two = _Fake()
    last = {"total_count": github.REPO_PER_PAGE + 1, "repositories": [{**_INSTALLED0, "id": 1, "full_name": "o/last"}]}
    got = github.installed_repositories("t", request=two.answering(page(1000), last))
    assert len(got) == github.REPO_PER_PAGE + 1 and two.calls == 2


# --- the installation's budget ------------------------------------------------------------------------------------

_CORE = RATE_LIMIT["resources"]["core"]


def test_the_core_budget_is_read_from_the_rate_limit_answer(fake):
    budget = github.core_budget("t", request=fake.answering(RATE_LIMIT))
    assert (budget.limit, budget.remaining, budget.reset) == (_CORE["limit"], _CORE["remaining"], _CORE["reset"])
    assert fake.methods == ["GET"] and fake.paths == ["/rate_limit"]
    # the fixture can tell `core` from the resources beside it, so a read of the wrong one would not pass
    assert RATE_LIMIT["resources"]["graphql"]["reset"] != _CORE["reset"]
    assert RATE_LIMIT["resources"]["search"]["limit"] != _CORE["limit"]
    assert "resource" not in _CORE  # GitHub's answer, not its documentation's: nothing here reads that key


def test_a_rate_limit_answer_without_a_whole_core_budget_is_refused():
    for broken in ({}, {"resources": {}}, {"resources": {"core": None}},
                   {"resources": {"core": {**_CORE, "remaining": True}}},
                   {"resources": {"core": {**_CORE, "limit": -1}}},
                   {"resources": {"core": {k: v for k, v in _CORE.items() if k != "reset"}}}):
        with pytest.raises(github.GitHubError):
            github.core_budget("t", request=_Fake().answering(broken))
    assert github.core_budget("t", request=_Fake().answering(RATE_LIMIT)).limit == _CORE["limit"]  # the control
