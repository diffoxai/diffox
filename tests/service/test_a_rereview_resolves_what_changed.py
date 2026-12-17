"""A re-review tells, and tries to resolve, the earlier findings whose lines changed.

Every earlier inline finding stayed open forever: three reviews, three sets of open
threads, and no way to tell which still applied. The claim made here is the merge
check's — "the code this pointed at changed" — never "fixed"; a thread already resolved
is skipped before any file is read; a finding whose lines are untouched is left alone.
A finding is told about by EDITING its own comment (`addressed.note`: its text stays and one line is
appended at its end, 2026-10-14), never by a reply.
"""
from __future__ import annotations

import base64

import pytest

from diffox.comment import i18n
from diffox.service import addressed, records
from diffox.service.github import GitHubError
from tests.service.test_handler import (  # noqa: F401 - `seeded` is a fixture, found by name
    _USAGE, _completed, _review, seeded,
)

pytestmark = pytest.mark.usefixtures("_database_gate")

_THREADS = {
    "data": {"repository": {"pullRequest": {"reviewThreads": {
        "pageInfo": {"hasNextPage": False, "endCursor": None},
        "nodes": [
            {"id": "T_open", "isResolved": False, "comments": {"nodes": [{"databaseId": 501}]}},
            {"id": "T_done", "isResolved": True, "comments": {"nodes": [{"databaseId": 502}]}},
            {"id": "T_kept", "isResolved": False, "comments": {"nodes": [{"databaseId": 503}]}},
        ]}}}}}


#: What a finding's inline comment says before anything is done to it. The marker is the
#: fingerprint one, which the appended line must leave as the LAST marker in the body.
_BODY = "body <!-- diffox:f=0123456789ab -->"


def _noted(body, sha="new", key="x.changed_since"):
    """True when `body` is a finding told about `sha`: its whole text first, then the line, then the marker."""
    return body == f"{_BODY}\n\n✅ {i18n.t(key, 'en', sha=sha)}\n\n{addressed.NOTE_MARKER}"


def _nothing_said_on_the_comments(gh):
    """No reply, and no review comment read or edited either."""
    return not any(c[1].endswith("/replies") or "/pulls/comments/" in c[1] for c in gh.calls)


def _contents(lines):
    return {"encoding": "base64",
            "content": base64.b64encode("\n".join(lines).encode()).decode()}


class _GitHub:
    """A fake `request`: threads by GraphQL, files by ref, replies and resolves recorded."""

    def __init__(self, files):
        self.files, self.calls = files, []
        #: review comments by id (`/pulls/comments/<id>`), and the (method, id) pairs GitHub refuses.
        self.comments, self.refuse = {}, set()

    def __call__(self, method, path, *, token=None, body=None):
        self.calls.append((method, path, body))
        if path == "/graphql" and "reviewThreads" in body["query"]:
            return 200, _THREADS
        if path == "/graphql":
            return 200, {"data": {"resolveReviewThread": {"thread": {"isResolved": True}}}}
        if "/contents/" in path:
            key = (path.split("/contents/", 1)[1].split("?ref=")[0], path.split("?ref=")[1])
            if key not in self.files:
                raise GitHubError("GET failed (404)", status=404)
            return 200, _contents(self.files[key])
        if "/pulls/comments/" in path:
            comment_id = int(path.rsplit("/", 1)[1])
            if (method, comment_id) in self.refuse or comment_id not in self.comments:
                raise GitHubError(f"{method} failed (404)", status=404)
            if method == "GET":
                return 200, {"id": comment_id, "body": self.comments[comment_id]}
            if method == "PATCH":
                self.comments[comment_id] = body["body"]
                return 200, {"id": comment_id}
        if path.endswith("/replies"):
            return 201, {"id": 900}
        raise AssertionError(path)


def _seed_earlier_review(conn, *, head, comment_ids):
    """Three inline findings at `head`: one whose lines will change, one already
    resolved, one whose lines stay."""
    _completed(conn, head=head)
    rid = conn.execute("SELECT review_id FROM reviews WHERE head_sha = %s", (head,)).fetchone()[0]
    for i, (path, line, cid) in enumerate(comment_ids):
        conn.execute(
            "INSERT INTO findings (review_id, fingerprint, file, line, anchor_end_line, "
            "category, lens, severity, published, comment_id) "
            "VALUES (%s, %s, %s, %s, %s, 'correctness', 'correctness', 'error', true, %s)",
            (rid, f"fp{i:010d}", path, line, line + 1, cid))
    return rid


def test_a_changed_finding_is_told_and_resolved_and_the_others_are_left(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[
        ("a.py", 2, 501), ("a.py", 2, 502), ("b.py", 1, 503)])
    gh = _GitHub({("a.py", "old"): ["x", "y", "z"], ("a.py", "new"): ["x", "Y2", "z"],
                  ("b.py", "old"): ["k", "l"], ("b.py", "new"): ["k", "l"]})
    gh.comments = {501: _BODY, 502: _BODY, 503: _BODY}

    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="new", token="t", lang="en", request=gh)

    assert counts["changed"] == 1 and counts["resolved"] == 1
    assert counts["unchanged"] == 1 and counts["skipped"] == 1 and counts["noted"] == 1
    edits = [c for c in gh.calls if c[0] == "PATCH"]
    assert [c[1] for c in edits] == ["/repos/acme/widgets/pulls/comments/501"]
    assert _noted(gh.comments[501])
    # EXACTLY THAT ONE: the resolved thread's comment and the unchanged one are as they were.
    assert (gh.comments[502], gh.comments[503]) == (_BODY, _BODY)
    assert not any(c[1].endswith("/replies") for c in gh.calls), "and nothing is replied"
    resolves = [c for c in gh.calls if c[1] == "/graphql" and "resolveReviewThread" in c[2]["query"]]
    assert [c[2]["variables"]["id"] for c in resolves] == ["T_open"]
    # THE RESOLVED THREAD COST NOTHING: no file was read for comment 502's finding beyond
    # what 501 (same file, same refs) already fetched — two files, two refs, four reads.
    assert sum(1 for c in gh.calls if "/contents/" in c[1]) == 4


def test_a_file_that_is_gone_at_the_new_head_is_told_with_its_own_sentence(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])
    gh = _GitHub({("a.py", "old"): ["x", "y", "z"]})
    gh.comments = {501: _BODY}
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="new", token="t", lang="en", request=gh)
    assert counts["file_gone"] == 1 and counts["resolved"] == 1
    assert _noted(gh.comments[501], key="x.gone_since")
    assert not any(c[1].endswith("/replies") for c in gh.calls)


def test_a_finding_whose_thread_github_cannot_name_is_counted_not_absorbed(seeded, capsys):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 999)])
    gh = _GitHub({("a.py", "old"): ["x"], ("a.py", "new"): ["y"]})
    gh.comments = {999: _BODY}
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="new", token="t", request=gh)
    assert counts["unmapped"] == 1 and counts["resolved"] == 0
    assert "no review thread" in capsys.readouterr().err
    assert _nothing_said_on_the_comments(gh) and gh.comments == {999: _BODY}


def test_a_refused_read_is_UNREADABLE_and_never_resolves_as_a_gone_file(seeded, capsys):  # noqa: F811
    """🔴 A transient 5xx on the `after` fetch was stored as `None`, which one line down
    means "the file is gone" — and resolved the thread."""
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])

    class _Flaky(_GitHub):
        def __call__(self, method, path, *, token=None, body=None):
            if "/contents/" in path and "?ref=new" in path:
                raise GitHubError("GET failed (502)", status=502)
            return super().__call__(method, path, token=token, body=body)

    gh = _Flaky({("a.py", "old"): ["x", "y", "z"]})
    gh.comments = {501: _BODY}
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="new", token="t", request=gh)
    assert counts["unreadable"] == 1 and counts["file_gone"] == 0 and counts["resolved"] == 0
    assert counts["noted"] == 0
    assert _nothing_said_on_the_comments(gh) and gh.comments == {501: _BODY}
    assert "could not be read" in capsys.readouterr().err


def test_a_line_github_refused_leaves_the_thread_as_it_was(seeded, capsys):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])
    gh = _GitHub({("a.py", "old"): ["x", "y", "z"], ("a.py", "new"): ["x", "Y", "z"]})
    gh.comments = {501: _BODY}
    gh.refuse = {("PATCH", 501)}
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="new", token="t", request=gh)
    assert counts["changed"] == 1 and counts["resolved"] == 0 and counts["noted"] == 0
    assert gh.comments[501] == _BODY, "the comment is exactly as it was"
    assert any(c[0] == "PATCH" for c in gh.calls), "POSITIVE CONTROL: the edit was tried and refused"
    assert not any("resolveReviewThread" in (c[2] or {}).get("query", "") for c in gh.calls
                   if c[1] == "/graphql")
    assert seeded.execute("SELECT count(*) FROM findings WHERE addressed_notice_at IS NOT NULL"
                          ).fetchone()[0] == 0, "no notice is recorded for a line that never went up"
    err = capsys.readouterr().err
    assert "comment 501 was NOT told and stays as it was" in err, err
    assert "is told; its thread stays open" not in err, err


def test_the_same_head_reviewed_again_judges_nothing(seeded):  # noqa: F811
    _seed_earlier_review(seeded, head="same", comment_ids=[("a.py", 2, 501)])
    gh = _GitHub({})
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="same", token="t", request=gh)
    assert counts["resolved"] == 0 and gh.calls == []


def test_threads_that_cannot_be_read_resolve_nothing_and_say_so(seeded, capsys):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])

    def refuse(*a, **k):
        raise GitHubError("POST /graphql failed (502)", status=502)

    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="new", token="t", request=refuse)
    assert counts["resolved"] == 0
    assert "nothing resolved" in capsys.readouterr().err


def test_a_comment_recorded_at_the_requested_head_is_not_before_it(seeded):  # noqa: F811
    """`first → second → first`: the comment stands at both heads, and a query for
    `first` that only dropped `first`'s own rows would hand back `second`'s and judge a
    finding present at `first` by the engine's own word."""
    _seed_earlier_review(seeded, head="first", comment_ids=[("a.py", 2, 501)])
    _seed_earlier_review(seeded, head="second", comment_ids=[("a.py", 2, 501)])
    assert records.inline_findings_before(seeded, 7, "acme/widgets", 12, "first") == []
    # POSITIVE CONTROL: a head that never recorded the comment still gets it.
    assert [r[1] for r in records.inline_findings_before(seeded, 7, "acme/widgets", 12, "third")] == [501]


def test_a_thread_listing_that_ran_out_of_pages_is_said_and_counted(seeded, capsys):  # noqa: F811
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 999)])

    class _Endless(_GitHub):
        def __call__(self, method, path, *, token=None, body=None):
            if path == "/graphql" and "reviewThreads" in body["query"]:
                page = {"data": {"repository": {"pullRequest": {"reviewThreads": {
                    "pageInfo": {"hasNextPage": True, "endCursor": "c"}, "nodes": []}}}}}
                self.calls.append((method, path, body))
                return 200, page
            return super().__call__(method, path, token=token, body=body)

    gh = _Endless({})
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="new", token="t", request=gh)
    assert counts["truncated"] == 1 and counts["unmapped"] == 1
    assert sum(1 for c in gh.calls if c[1] == "/graphql") == addressed._THREAD_PAGES
    assert "more review threads" in capsys.readouterr().err


#: What a GraphQL refusal actually looks like on the wire: HTTP 200, `data` null or
#: half-built, and the reason in `errors`. `github.request` raises on STATUS, so this
#: body reached both call sites here as a successful call.
_GRAPHQL_REFUSAL = {
    "data": {"resolveReviewThread": None},
    "errors": [{"type": "FORBIDDEN",
                "message": "Resource not accessible by integration",
                "path": ["resolveReviewThread"]}],
}


def test_a_refused_resolve_is_journalled_and_the_thread_it_did_not_refuse_still_resolves(
        seeded, capsys):  # noqa: F811
    """🔴 A REFUSED MUTATION AND AN UNRESOLVED THREAD WERE BYTE-IDENTICAL IN THE RECORD.
    `resolve()` read `isResolved` out of a body GitHub had refused, got `False`, and
    `settle`'s `except GitHubError` never fired — so the notice was posted again on every
    push with nothing anywhere saying why the resolve had not taken. Measured over the
    round of 2026-09-07: 224 findings against 211 automatic notices, and on one pull
    request 0 of 43 threads resolved with one thread carrying 11 notices.
    """
    _seed_earlier_review(seeded, head="old",
                         comment_ids=[("a.py", 2, 501), ("b.py", 1, 503)])

    class _RefusesOne(_GitHub):
        """Refuses `T_open` the way GitHub does — 200 with `errors` — and resolves
        `T_kept` normally."""

        def __call__(self, method, path, *, token=None, body=None):
            if path == "/graphql" and "resolveReviewThread" in body["query"]:
                self.calls.append((method, path, body))
                if body["variables"]["id"] == "T_open":
                    return 200, _GRAPHQL_REFUSAL
                return 200, {"data": {"resolveReviewThread": {"thread": {"isResolved": True}}}}
            return super().__call__(method, path, token=token, body=body)

    gh = _RefusesOne({("a.py", "old"): ["x", "y", "z"], ("a.py", "new"): ["x", "Y2", "z"],
                      ("b.py", "old"): ["k", "l"], ("b.py", "new"): ["K2", "l"]})
    gh.comments = {501: _BODY, 503: _BODY}
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="new", token="t", request=gh)

    assert counts["changed"] == 2
    err = capsys.readouterr().err
    assert "comment 501 is told; its thread stays open" in err, err
    assert "was NOT told" not in err, err
    assert counts["noted"] == 2, "both comments were told; only one thread's resolve was refused"
    # GITHUB'S OWN REASON, which is the only place the box can learn it from.
    assert "Resource not accessible by integration" in err, err
    # POSITIVE CONTROL, in the same run and over the same fake: the thread GitHub did
    # NOT refuse is still resolved and is NOT journalled. A fix that raised for every
    # GraphQL body, or a fake that refused every mutation, fails here.
    assert counts["resolved"] == 1
    assert "comment 501" in err and "comment 503" not in err, err


def test_a_refused_thread_listing_is_not_a_pull_request_without_threads(seeded, capsys):  # noqa: F811
    """The same 200-with-`errors` in the QUERY read as "no threads, and I saw all of
    them": `complete` came back `True`, and every earlier finding was counted `unmapped`
    — the count that means "GitHub could not name THIS comment's thread". A refusal of
    the whole listing is a stage that never ran, and the two must not share a number.
    """
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])

    class _RefusesListing(_GitHub):
        def __call__(self, method, path, *, token=None, body=None):
            if path == "/graphql" and "reviewThreads" in body["query"]:
                self.calls.append((method, path, body))
                return 200, {"data": None,
                             "errors": [{"message": "Could not resolve to a node"}]}
            return super().__call__(method, path, token=token, body=body)

    gh = _RefusesListing({})
    gh.comments = {501: _BODY}
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="new", token="t", request=gh)

    assert counts["resolved"] == 0
    assert counts["unmapped"] == 0 and counts["truncated"] == 0, counts
    err = capsys.readouterr().err
    assert "nothing resolved" in err and "Could not resolve to a node" in err, err
    # NAMES THE LINE, not a substring several lines share: `settle`'s `unmapped` line is
    # the one that says GitHub could not NAME a thread, and it must not have fired.
    assert "GitHub could name" not in err, err
    assert _nothing_said_on_the_comments(gh) and gh.comments == {501: _BODY}
    # POSITIVE CONTROL: the healthy body over the same reader maps all three threads, so
    # this cannot pass on a `review_threads` that refuses whatever it is handed.
    assert addressed.review_threads("acme/widgets", 12, token="t", request=_GitHub({})) == (
        {501: ("T_open", False), 502: ("T_done", True), 503: ("T_kept", False)}, True)


@pytest.mark.parametrize("body", [{"data": None}, {}, {"data": []}, {"data": "gone"}],
                         ids=["null", "absent", "list", "string"])
def test_graphql_hands_back_a_data_mapping_or_raises_saying_it_could_not(body):
    """`_graphql`'s whole contract, and why its callers may read the result with `.get`.

    Asserted here on its own because the two call sites' own shape checks would MASK it:
    with this guarantee removed each of these bodies still reaches a raise one frame
    down, just under the wrong reason — and the reason is the deliverable of this
    branch. A 200 carrying neither `errors` nor a `data` mapping is a refusal with no
    reason attached, and the journal line has to be able to say that.
    """
    with pytest.raises(GitHubError) as exc:
        addressed._graphql("query{x}", {}, token="t",
                           request=lambda *a, **k: (200, body))
    assert "no data and no errors" in str(exc.value)
    # POSITIVE CONTROL: a `data` mapping is handed straight back, so this cannot pass on
    # a `_graphql` that raises whatever it is given.
    assert addressed._graphql(
        "query{x}", {}, token="t",
        request=lambda *a, **k: (200, {"data": {"x": 1}})) == {"x": 1}


#: A 200 that is not a refusal and not an answer either: no `errors` to name a reason,
#: and nothing under `data` that answers what was asked. A truncated body, a proxy that
#: rewrote the payload, a schema move. Reading one of these as a NEGATIVE ANSWER is the
#: same defect as reading a refusal that way, one door along: the first fix shut the
#: `errors` door and left this one open.
_MUTATION_SAID_NOTHING = [
    {"data": None},                                        # no `data` at all
    {},                                                    # not even a `data` key
    {"data": {"resolveReviewThread": None}},               # the mutation named nothing
    {"data": {"resolveReviewThread": {"thread": None}}},   # named a null thread
    {"data": {"resolveReviewThread": {"thread": {}}}},     # a thread without `isResolved`
    # 🔴 `isResolved: null` IS NOT `isResolved: false`. `bool(None)` folded a missing
    # measurement into the value `False`, which is this file's own `None`-never-`0` rule
    # broken by the very guard that was meant to keep it: the first defect, wearing a key.
    {"data": {"resolveReviewThread": {"thread": {"isResolved": None}}}},
    {"data": {"resolveReviewThread": {"thread": {"isResolved": "true"}}}},
    # A truthy non-mapping where an object belonged: `("gone" or {}).get(…)` raises
    # `AttributeError`, which is NOT a `GitHubError`, so it walks straight past
    # `settle`'s journal line instead of into it.
    {"data": {"resolveReviewThread": "gone"}},
]


@pytest.mark.parametrize("answer", _MUTATION_SAID_NOTHING,
                         ids=["no-data", "no-key", "null-mutation", "null-thread",
                              "no-field", "null-field", "string-field", "string-mutation"])
def test_a_mutation_that_named_no_resolved_thread_is_journalled_not_read_as_still_open(
        seeded, capsys, answer):  # noqa: F811
    """`isResolved` absent is not `isResolved: false`. Each of these bodies carries no
    `errors`, so the `errors` gate lets it through, and `resolve()` used to fold every
    one of them into the same `False` a thread nobody had resolved returns — which is the
    exact conflation this branch exists to end, one door along.
    """
    _seed_earlier_review(seeded, head="old",
                         comment_ids=[("a.py", 2, 501), ("b.py", 1, 503)])

    class _SaysNothing(_GitHub):
        """Answers `T_open` with `answer` and `T_kept` the way GitHub does."""

        def __call__(self, method, path, *, token=None, body=None):
            if path == "/graphql" and "resolveReviewThread" in body["query"]:
                self.calls.append((method, path, body))
                if body["variables"]["id"] == "T_open":
                    return 200, answer
                return 200, {"data": {"resolveReviewThread": {"thread": {"isResolved": True}}}}
            return super().__call__(method, path, token=token, body=body)

    gh = _SaysNothing({("a.py", "old"): ["x", "y", "z"], ("a.py", "new"): ["x", "Y2", "z"],
                       ("b.py", "old"): ["k", "l"], ("b.py", "new"): ["K2", "l"]})
    gh.comments = {501: _BODY, 503: _BODY}
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="new", token="t", request=gh)

    assert counts["changed"] == 2
    err = capsys.readouterr().err
    assert "comment 501 is told; its thread stays open" in err, err
    assert "was NOT told" not in err, err
    # POSITIVE CONTROL, in the same run and over the same fake: the thread GitHub DID
    # answer for is still resolved and is not journalled, so this cannot pass on a
    # `resolve` that raises whatever it is handed.
    assert counts["resolved"] == 1
    assert "comment 503" not in err, err


#: The same door on the QUERY side. `complete` is a claim about having seen every
#: thread, and none of these bodies entitles anyone to make it.
_LISTING_SAID_NOTHING = [
    {"data": None},                                   # no `data` at all
    {},                                               # not even a `data` key
    {"data": {}},                                     # `data`, but nothing under it
    {"data": {"repository": None}},                   # no repository
    {"data": {"repository": {"pullRequest": None}}},  # no pull request
    {"data": {"repository": {"pullRequest": {}}}},    # no `reviewThreads` connection
    # 🔴 A TRUTHY NON-MAPPING AT EVERY LEVEL OF THE WALK. `("gone" or {})` is `"gone"`,
    # and `.get` on it raises `AttributeError` — not a `GitHubError`, so `settle`'s
    # `except` does not catch it and the whole settlement aborts without the line that
    # would have said why. The first version's cases were all FALSY, which is why they
    # missed this.
    {"data": {"repository": "gone"}},
    {"data": {"repository": {"pullRequest": "gone"}}},
    {"data": {"repository": {"pullRequest": {"reviewThreads": "gone"}}}},
    {"data": {"repository": []}},
]


@pytest.mark.parametrize("answer", _LISTING_SAID_NOTHING,
                         ids=["no-data", "no-key", "empty-data", "no-repo", "no-pr",
                              "no-conn", "string-repo", "string-pr", "string-conn",
                              "list-repo"])
def test_a_listing_that_named_no_thread_connection_never_claims_it_saw_them_all(
        seeded, capsys, answer):  # noqa: F811
    """🔴 `complete=True` OVER AN EMPTY BODY. Every one of these read as "this pull
    request has no review threads and I saw all of them", and `settle` then counted each
    earlier finding `unmapped` — the number that means "GitHub could not name THIS
    comment's thread". A body that answers nothing is a stage that never ran.
    """
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])

    class _SaysNothing(_GitHub):
        def __call__(self, method, path, *, token=None, body=None):
            if path == "/graphql" and "reviewThreads" in body["query"]:
                self.calls.append((method, path, body))
                return 200, answer
            return super().__call__(method, path, token=token, body=body)

    gh = _SaysNothing({})
    gh.comments = {501: _BODY}
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="new", token="t", request=gh)

    assert counts["resolved"] == 0
    assert counts["unmapped"] == 0 and counts["truncated"] == 0, counts
    err = capsys.readouterr().err
    assert "nothing resolved" in err, err
    # The `unmapped` line — "…have no review thread GitHub could name" — is the one that
    # must NOT have fired; it is asserted by the words only it carries.
    assert "GitHub could name" not in err, err
    assert _nothing_said_on_the_comments(gh) and gh.comments == {501: _BODY}
    # POSITIVE CONTROL: an EMPTY connection — a pull request that genuinely has no
    # threads — is still an answer, and still `complete`. A fix that raised on any short
    # listing would fail here, and so would a fake that refused everything.
    assert addressed.review_threads(
        "acme/widgets", 12, token="t",
        request=_listing()) == ({}, True)


#: "Not given", so that a shape under test may legitimately be `None`.
_UNSET = object()


def _listing(nodes=_UNSET, page_info=_UNSET, **kw):
    """A `request` answering one listing whose CONNECTION exists, inside verbatim.

    🔴 THE FIXTURE MUST NOT NORMALISE THE THING UNDER TEST. The first draft built the
    body with `list(nodes)`, which raises on `None` and — worse — would have turned the
    string `"gone"` into `["g", "o", "n", "e"]`, so the case written to prove a non-list
    `nodes` is refused would have handed the code a perfectly good list. Both arguments
    are passed through untouched, and `_UNSET` is what keeps "not given" apart from a
    deliberate `None`.
    """
    inside: dict = {}
    inside["nodes"] = [] if nodes is _UNSET else nodes
    if page_info is _UNSET:
        inside["pageInfo"] = {"hasNextPage": False, "endCursor": None}
    elif page_info is not None:
        inside["pageInfo"] = page_info[0]
    inside.update(kw)
    body = {"data": {"repository": {"pullRequest": {"reviewThreads": inside}}}}
    return lambda *a, **k: (200, body)


#: One thread GitHub can name, for the shapes whose defect is NOT the thread.
_ONE_THREAD = [{"id": "T1", "isResolved": False,
                "comments": {"nodes": [{"databaseId": 501}]}}]

#: 🔴 THE CONNECTION IS WELL FORMED AND ITS INSIDE IS NOT — and every one of these
#: answered `complete=True`, measured on this branch before the fix:
#:   a truthy non-list comment list → `({}, True)`, the thread silently DROPPED, so the
#:     finding read as `unmapped` — "GitHub could not name this comment's thread";
#:   a malformed `pageInfo` → `({501: …}, True)`, so a listing that may have said
#:     `hasNextPage: True` was reported as the whole of it, `truncated` 0, no line;
#:   `hasNextPage: True` with no cursor → the same claim, out of an answer that had
#:     just said there was more.
#: `complete` is a claim about having seen every thread. It sat on the lines the previous
#: fix's `_mapping` had just touched: turning a crash into a false claim of completeness
#: is not a fix, it is the louder half made quiet.
def _thread(**kw):
    """One thread node, with any field replaced. Every one of these is a leaf of the
    answer, and a leaf that cannot be read must not be dropped out of a listing that
    then calls itself complete."""
    node = {"id": "T1", "isResolved": False,
            "comments": {"nodes": [{"databaseId": 501}]}}
    node.update(kw)
    return [node]


_LISTING_INSIDE_IS_BROKEN = [
    _listing(nodes=[{"id": "T1", "isResolved": False, "comments": {"nodes": "gone"}}]),
    _listing(nodes=_ONE_THREAD, page_info=("gone",)),
    _listing(nodes=_ONE_THREAD, page_info=None),
    _listing(nodes=_ONE_THREAD, page_info=({"hasNextPage": "false", "endCursor": None},)),
    _listing(nodes=_ONE_THREAD, page_info=({"hasNextPage": True, "endCursor": None},)),
    _listing(nodes=_ONE_THREAD, page_info=({"hasNextPage": True, "endCursor": ""},)),
    # 🔴 THE OUTER `nodes` WAS STILL COERCED WITH `or []` WHILE THE INNER ONE HAD BEEN
    # MADE STRICT — the drift a per-site check invites, and it iterated `"gone"` one
    # CHARACTER at a time, skipped each as "not a thread", and returned `({}, True)`.
    _listing(nodes="gone"),
    _listing(nodes={"T1": {}}),
    _listing(nodes=None),
    # A leaf inside a list that IS a list: the element, the id, the comment id, the
    # flag. Each was silently dropped and the listing still called itself whole.
    _listing(nodes=[42]),
    _listing(nodes=_thread(comments={"nodes": ["gone"]})),
    _listing(nodes=_thread(comments={"nodes": [{"databaseId": "501"}]})),
    # `bool("false")` is `True`: this one did not drop the thread, it read it as ALREADY
    # RESOLVED, so `settle` counted it `skipped` and never replied — GitHub having said
    # no such thing. The same diff required `type(has_next) is bool` two lines below.
    _listing(nodes=_thread(isResolved="false")),
    _listing(nodes=_thread(isResolved=None)),
    _listing(nodes=_thread(id=501)),
    # 🔴 THE KEY IS NOT THERE AT ALL — a trimmed field, a proxy's abbreviation. Read
    # with `.get`, that is `None`, which this code SPENDS on the one legitimate skip
    # ("the first comment was deleted"), so a malformed body bought a skip and the
    # listing still answered `complete`. Absent and null are the two facts this whole
    # branch is about, and `.get` had folded them together inside the guard that
    # claimed to keep them apart.
    _listing(nodes=_thread(comments={"nodes": [{}]})),
    # An EMPTY thread id passed a type gate and was stored as a real mapping, so
    # `settle` would post a resolve for the thread `""`. The code this replaced dropped
    # it (`not node.get("id")`); collapsing that skip into a type check lost it — a
    # regression this pull request introduced two rounds before it was found.
    _listing(nodes=_thread(id="")),
]


@pytest.mark.parametrize("answer", _LISTING_INSIDE_IS_BROKEN,
                         ids=["string-comment-nodes", "string-pageinfo", "no-pageinfo",
                              "string-hasnextpage", "next-page-no-cursor",
                              "next-page-empty-cursor", "string-nodes", "dict-nodes",
                              "null-nodes", "int-node", "string-comment-node",
                              "string-database-id", "string-isresolved",
                              "null-isresolved", "int-thread-id",
                              "no-database-id-key", "empty-thread-id"])
def test_a_listing_broken_inside_a_good_connection_never_claims_it_saw_them_all(
        seeded, capsys, answer):  # noqa: F811
    """The connection gate is not enough: a listing can pass it and still be partial.

    `bool("false")` is `True`, so a non-boolean `hasNextPage` does not even fail safe —
    it would page on a body that said there was nothing more, or stop on one that said
    there was. Each of these is a listing this pass cannot stand behind, so it is a
    refusal with `settle`'s journal line, not a shorter list quietly called whole.
    """
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])

    class _Broken(_GitHub):
        def __call__(self, method, path, *, token=None, body=None):
            if path == "/graphql" and "reviewThreads" in body["query"]:
                self.calls.append((method, path, body))
                return answer(method, path)
            return super().__call__(method, path, token=token, body=body)

    gh = _Broken({("a.py", "old"): ["x", "y", "z"], ("a.py", "new"): ["x", "Y2", "z"]})
    gh.comments = {501: _BODY}
    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="new", token="t", request=gh)

    assert counts["resolved"] == 0
    assert counts["unmapped"] == 0 and counts["truncated"] == 0, counts
    err = capsys.readouterr().err
    assert "nothing resolved" in err, err
    assert "GitHub could name" not in err, err
    assert _nothing_said_on_the_comments(gh) and gh.comments == {501: _BODY}
    # POSITIVE CONTROL: the same listing with nothing broken inside it maps its thread
    # and IS complete, so a fix that raised on any listing fails here.
    assert addressed.review_threads(
        "acme/widgets", 12, token="t",
        request=_listing(nodes=_ONE_THREAD)) == ({501: ("T1", False)}, True)


def test_a_thread_whose_first_comment_is_gone_is_skipped_and_the_listing_is_still_whole():
    """The ONE legitimate skip, and the line between it and every refusal above.

    A thread whose first comment was deleted carries `databaseId: null`. It is nobody's
    finding, so it is dropped and the listing is still `complete` — GitHub answered, and
    the answer was "no comment id here". A `databaseId` of the WRONG TYPE is a different
    fact and is refused, because dropping it would leave a real finding counted
    `unmapped` out of a listing that called itself whole. Absent is not wrong.
    """
    gone = _thread(comments={"nodes": [{"databaseId": None}]})
    assert addressed.review_threads(
        "acme/widgets", 12, token="t", request=_listing(nodes=gone)) == ({}, True)
    # An empty comment list is the same fact by another route, and also an answer.
    assert addressed.review_threads(
        "acme/widgets", 12, token="t",
        request=_listing(nodes=_thread(comments={"nodes": []}))) == ({}, True)
    # POSITIVE CONTROL: the same listing with a comment id present maps it, so this
    # cannot pass on a `review_threads` that drops everything.
    assert addressed.review_threads(
        "acme/widgets", 12, token="t",
        request=_listing(nodes=_thread())) == ({501: ("T1", False)}, True)
    # AND THE WRONG TYPE IS NOT THIS: the same shape with a string id is a refusal.
    with pytest.raises(GitHubError):
        addressed.review_threads(
            "acme/widgets", 12, token="t",
            request=_listing(nodes=_thread(comments={"nodes": [{"databaseId": "501"}]})))


def test_the_journal_says_whether_a_field_was_absent_or_the_wrong_type():
    """A message that reads "is absent" over a `reviewThreads` that was PRESENT and a
    string misleads the one triage this branch exists to serve: a truncated body and a
    schema move need different answers on the box, and the line is all anyone will have.
    """
    with pytest.raises(GitHubError) as absent:
        addressed.review_threads("acme/widgets", 12, token="t", request=lambda *a, **k: (
            200, {"data": {"repository": {"pullRequest": {}}}}))
    with pytest.raises(GitHubError) as wrong:
        addressed.review_threads("acme/widgets", 12, token="t", request=lambda *a, **k: (
            200, {"data": {"repository": {"pullRequest": {"reviewThreads": "gone"}}}}))
    # THE WHOLE PHRASE, ANCHORED. `"str" in message` was a SEARCH standing in for the
    # claim: it is satisfied by "string", "restructured", "constructed" — by any message
    # that names no type at all — so the property the test names could be false while
    # the test stayed green. `in` with a longer needle was the next version's flaw: it
    # still only searches, and the comment claimed a
    # boundary it did not check. `endswith` is that boundary.
    assert str(absent.value).endswith("reviewThreads is NoneType, not dict"), absent.value
    assert str(wrong.value).endswith("reviewThreads is str, not dict"), wrong.value
    # POSITIVE CONTROL: the two lines are not the same line.
    assert str(absent.value) != str(wrong.value)


def test_an_absent_comments_object_is_not_reported_as_a_wrong_typed_one():
    """The `pageInfo` misattribution, one walk above it and still there.

    `comments` went through `_mapping`, which turns BOTH a wrong-type value and an
    absent one into `{}` — so `.get("nodes")` was `None` either way and the journal said
    `comments.nodes is NoneType, not list` for both. The true type became unobservable
    on the box, which is the whole thing this branch delivers.
    """
    absent_node = {"id": "T1", "isResolved": False}
    wrong_node = {"id": "T1", "isResolved": False, "comments": "gone"}
    with pytest.raises(GitHubError) as absent:
        addressed.review_threads("acme/widgets", 12, token="t",
                                 request=_listing(nodes=[absent_node]))
    with pytest.raises(GitHubError) as wrong:
        addressed.review_threads("acme/widgets", 12, token="t",
                                 request=_listing(nodes=[wrong_node]))
    assert str(absent.value).endswith(
        "a thread's comments is NoneType, not dict"), absent.value
    assert str(wrong.value).endswith("a thread's comments is str, not dict"), wrong.value
    # POSITIVE CONTROL: the two lines differ, they name `comments` and not its `nodes`,
    # and a well-formed `comments` raises nothing at all.
    assert str(absent.value) != str(wrong.value)
    assert "comments.nodes" not in str(wrong.value), wrong.value
    assert addressed.review_threads(
        "acme/widgets", 12, token="t",
        request=_listing(nodes=_thread())) == ({501: ("T1", False)}, True)


def test_every_field_refusal_from_a_listing_carries_the_one_promised_shape():
    """`_required`'s docstring promises ONE message shape and two journal tests bind to
    its suffix — so a field refusal written by hand beside it is a second shape nobody
    is holding. The empty thread id was exactly that: `a thread's id is empty`, outside
    the family, while every neighbouring refusal read `<field> is <type>, not <kind>`.
    """
    broken = {
        "a thread's id": _listing(nodes=_thread(id="")),
        "reviewThreads.nodes": _listing(nodes="gone"),
        "a thread's comments": _listing(nodes=[{"id": "T1", "isResolved": False}]),
    }
    for field, request in broken.items():
        with pytest.raises(GitHubError) as exc:
            addressed.review_threads("acme/widgets", 12, token="t", request=request)
        said = str(exc.value)
        assert said.startswith(f"POST /graphql: {field} is "), said
        # THE SHAPE, not merely the prefix: what follows names what came back.
        assert said != f"POST /graphql: {field} is ", said
    # POSITIVE CONTROL: a listing with nothing wrong raises nothing, so this cannot pass
    # on a `review_threads` that refuses whatever it is handed.
    assert addressed.review_threads(
        "acme/widgets", 12, token="t",
        request=_listing(nodes=_thread())) == ({501: ("T1", False)}, True)


def test_a_pageinfo_of_the_wrong_type_is_not_reported_as_an_absent_one():
    """The deliverable of this branch is that the REASON is readable on the box, and a
    wrong-type `pageInfo` was being reported as a missing `hasNextPage` — the same line
    an absent `pageInfo` produces. Both refuse, so the outcome was right and the record
    was not, which is this repository's most expensive defect class wearing a fix.
    """
    with pytest.raises(GitHubError) as absent:
        addressed.review_threads("acme/widgets", 12, token="t",
                                 request=_listing(nodes=_ONE_THREAD, page_info=None))
    with pytest.raises(GitHubError) as wrong:
        addressed.review_threads("acme/widgets", 12, token="t",
                                 request=_listing(nodes=_ONE_THREAD, page_info=("gone",)))
    assert str(wrong.value).endswith("reviewThreads.pageInfo is str, not dict"), wrong.value
    assert str(absent.value).endswith(
        "reviewThreads.pageInfo is NoneType, not dict"), absent.value
    # POSITIVE CONTROL: the two lines are not the same line, and a good `pageInfo`
    # raises nothing at all.
    assert str(absent.value) != str(wrong.value)
    assert addressed.review_threads(
        "acme/widgets", 12, token="t",
        request=_listing(nodes=_ONE_THREAD)) == ({501: ("T1", False)}, True)


def test_the_query_takes_the_latest_head_that_still_carried_the_comment(seeded):  # noqa: F811
    """Two reviews recorded one comment (the re-review found the same defect and the
    dedupe kept the standing comment). The head to diff FROM is the newer one: the
    defect was still there at that head, by the engine's own word."""
    _seed_earlier_review(seeded, head="first", comment_ids=[("a.py", 2, 501)])
    _seed_earlier_review(seeded, head="second", comment_ids=[("a.py", 2, 501)])
    rows = records.inline_findings_before(seeded, 7, "acme/widgets", 12, "third")
    assert [(r[1], r[5]) for r in rows] == [(501, "second")]


def test_the_query_carries_what_a_reader_is_told_about_an_earlier_finding(seeded):  # noqa: F811
    rid = _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501), ("b.py", 1, 503)])
    seeded.execute("UPDATE findings SET severity = 'info', published = false WHERE review_id = %s"
                   " AND comment_id = 503", (rid,))
    rows = {r[1]: r for r in records.inline_findings_before(seeded, 7, "acme/widgets", 12, "new")}
    assert rows[501][7:10] == ("error", "fp0000000000", True)
    assert rows[503][7:10] == ("info", "fp0000000001", False)
    assert len(rows[501]) == 12 and rows[501][10:] == (None, None), "no reaction was ever read: None, never 0"


def test_the_reactions_are_the_ones_the_timer_wrote_last_on_any_row_of_the_comment(seeded):  # noqa: F811
    """A standing comment hangs on a row per re-review; the timer writes its counts on whichever it read last —
    by the time it OBSERVED them, or failing that the time it re-read them."""
    a = _seed_earlier_review(seeded, head="first", comment_ids=[("a.py", 2, 501)])
    b = _seed_earlier_review(seeded, head="second", comment_ids=[("a.py", 2, 501)])
    c = _seed_earlier_review(seeded, head="third", comment_ids=[("a.py", 2, 501)])
    seeded.execute("UPDATE findings SET reaction_up = 1, reaction_down = 1,"
                   " reaction_observed_at = now() - interval '2 hours' WHERE review_id = %s", (a,))
    seeded.execute("UPDATE findings SET reaction_up = 0, reaction_down = 2,"
                   " reaction_observed_at = now() - interval '1 hour' WHERE review_id = %s", (b,))
    seeded.execute("UPDATE findings SET reaction_up = 5, reaction_down = 0, reaction_reread_at = now()"
                   " WHERE review_id = %s", (c,))
    (row,) = records.inline_findings_before(seeded, 7, "acme/widgets", 12, "fourth")
    assert row[5] == "third", "POSITIVE CONTROL: the row judged is the newest head's"
    assert row[10:] == (5, 0), "re-read most recently, though never 'observed': the coalesce decides"

    seeded.execute("UPDATE findings SET reaction_observed_at = now() + interval '1 hour' WHERE review_id = %s", (a,))
    (row,) = records.inline_findings_before(seeded, 7, "acme/widgets", 12, "fourth")
    assert row[10:] == (1, 1), "and the latest observation wins over a higher seq and a newer head"


def test_a_row_the_timer_never_read_does_not_hide_the_one_it_did(seeded):  # noqa: F811
    """The common shape: an older row carries a 👎 the timer read, and this round's predecessor left a newer row
    nobody has read yet — NULL counts, NULL timestamps, the highest seq."""
    read = _seed_earlier_review(seeded, head="first", comment_ids=[("a.py", 2, 501)])
    _seed_earlier_review(seeded, head="second", comment_ids=[("a.py", 2, 501)])
    seeded.execute("UPDATE findings SET reaction_up = 0, reaction_down = 1, reaction_observed_at = now()"
                   " WHERE review_id = %s", (read,))
    (row,) = records.inline_findings_before(seeded, 7, "acme/widgets", 12, "third")
    assert row[5] == "second", "POSITIVE CONTROL: the row judged is the unread, newer one"
    assert row[10:] == (0, 1), "and the reactions are the read row's, not the unread row's NULLs"


def test_a_comment_is_shown_if_any_round_published_it(seeded):  # noqa: F811
    first = _seed_earlier_review(seeded, head="first", comment_ids=[("a.py", 2, 501), ("b.py", 1, 503)])
    second = _seed_earlier_review(seeded, head="second", comment_ids=[("a.py", 2, 501), ("b.py", 1, 503)])
    seeded.execute("UPDATE findings SET published = false WHERE review_id = %s AND comment_id = 501", (second,))
    seeded.execute("UPDATE findings SET published = false WHERE review_id IN (%s, %s) AND comment_id = 503",
                   (first, second))
    rows = {r[1]: r for r in records.inline_findings_before(seeded, 7, "acme/widgets", 12, "third")}
    assert rows[501][9] is True, "the comment is on the page: the first round put it there"
    assert rows[503][9] is False, "POSITIVE CONTROL: a comment no round published is not shown"


def test_the_handler_settles_the_earlier_findings_after_it_has_posted(seeded, tmp_path,  # noqa: F811
                                                                    monkeypatch):
    from diffox.service import handler
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    order: list = []

    def settle(conn, **kw):
        order.append(("settle", kw["head_sha"], kw["repo"], kw["pr"]))
        return {"changed": 1, "resolved": 1}

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
            posted=lambda *a, **k: order.append(("post",)) or 4242, addressed=settle)
    assert order == [("post",), ("settle", "abc123", "acme/widgets", 12)], order


def test_a_settlement_that_raises_does_not_lose_the_posted_review(seeded, tmp_path,  # noqa: F811
                                                                  monkeypatch, capsys):
    from diffox.service import handler
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)

    def boom(*a, **k):
        raise RuntimeError("graphql exploded")

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE,
                  posted=lambda *a, **k: 4242, addressed=boom)
    assert got == 4242
    assert "earlier findings not settled" in capsys.readouterr().err


def test_the_notice_is_sent_ONCE_even_when_the_resolve_is_refused(seeded, capsys):  # noqa: F811
    """🔴 THE IDEMPOTENCE KEY WAS GITHUB'S AND GITHUB WOULD NOT SET IT. This module's
    header promises the notice is sent ONCE and names the thread's own `isResolved` as
    the key. `resolveReviewThread` comes back `Resource not accessible by integration`
    for this App — another review product's App gets the same sentence on the same
    repository, so it is a property of the platform and not of this code — so the key is
    never set and every push posted the notice again.

    Measured over the round of 2026-09-07: 224 findings against 211 automatic notices,
    49% of the review surface; on one pull request, 39 findings against 106 notices, 0 of
    43 threads resolved, one thread carrying 11. A notice repeated on every push reads as
    spam.

    So the key is OURS: the notice is recorded against the finding when it is posted, and
    a thread that has one is never told twice — whatever GitHub does with the resolve.
    """
    # TWO ROWS ON ONE COMMENT, which is the ordinary shape: a re-review that finds the
    # same defect records the standing comment a second time
    # (`record_finding_comment_ids`). It does NOT tell a per-ROW key from a per-THREAD
    # one — the pass selects the same row both times, so the sibling is never read, and
    # a per-row mutant survives this test. What tells them apart is a row written AFTER
    # the notice: `test_a_row_recorded_AFTER_the_notice_does_not_ask_again`. This comment
    # once claimed the opposite, next to the test that refutes it.
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])
    _seed_earlier_review(seeded, head="older", comment_ids=[("a.py", 2, 501)])
    assert seeded.execute(
        "SELECT count(*) FROM findings WHERE comment_id = 501").fetchone()[0] == 2

    class _RefusesEveryResolve(_GitHub):
        def __call__(self, method, path, *, token=None, body=None):
            if path == "/graphql" and "resolveReviewThread" in body["query"]:
                self.calls.append((method, path, body))
                return 200, _GRAPHQL_REFUSAL
            return super().__call__(method, path, token=token, body=body)

    # BOTH EARLIER HEADS, because the query takes the LATEST head that still carried the
    # comment and the second seed above is now that head — a file missing for it would
    # make this an UNREADABLE test instead of a CHANGED one.
    files = {("a.py", "old"): ["x", "y", "z"], ("a.py", "older"): ["x", "y", "z"],
             ("a.py", "new"): ["x", "Y2", "z"], ("a.py", "newer"): ["x", "Y3", "z"]}

    gh1 = _RefusesEveryResolve(files)
    gh1.comments = {501: _BODY}
    first = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                             head_sha="new", token="t", lang="en", request=gh1)
    assert first["changed"] == 1 and first["resolved"] == 0 and first["noted"] == 1, first
    assert len([c for c in gh1.calls if c[0] == "PATCH"]) == 1
    assert _noted(gh1.comments[501])

    # THE SECOND PUSH GETS THE COMMENT AS THE FIRST LEFT IT, so the line's own marker would let a
    # second line pass quietly: what must stop it is the ROW, and it is asserted by the comment never
    # being so much as read.
    gh2 = _RefusesEveryResolve(files)
    gh2.comments = {501: gh1.comments[501]}
    second = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="newer", token="t", lang="en", request=gh2)

    assert [c for c in gh2.calls if "/pulls/comments/" in c[1] or c[1].endswith("/replies")] == [], (
        "the second push touched the finding's comment again")
    assert gh2.comments[501] == gh1.comments[501]
    # AND IT COST NOTHING. The skip is read before any file is fetched — the same
    # promise `isResolved` carries — and a version that judged first and skipped after
    # would pass every assertion above while paying two reads per told thread.
    #
    # THE FLOOR IS ON `gh2` ITSELF, because `gh1` is a DIFFERENT fake: that the first
    # pass read files says nothing about whether the second one was even called, and a
    # `settle` that did nothing at all would pass an empty list. The floor asserts the
    # LISTING and not merely a call: a mutant that skipped the thread query and made one
    # unrelated request would satisfy "the fake was reached" while never getting far
    # enough to read a file, which is the reason the empty list is supposed to carry. `gh1` stays as corroboration that this fixture
    # does cause reads at all.
    assert any(c[1] == "/graphql" and "reviewThreads" in (c[2] or {}).get("query", "")
               for c in gh2.calls), "the second pass never listed the threads"
    assert [c for c in gh1.calls if "/contents/" in c[1]] != [], (
        "this fixture reads no file on any pass, so reading none proves nothing")
    assert [c for c in gh2.calls if "/contents/" in c[1]] == [], (
        "a thread already told about was judged anyway")
    # AND IT IS A COUNT, NOT A DISAPPEARANCE. A finding dropped from the pass entirely
    # would make "we already said this" byte-identical to "there were no earlier
    # findings" — the record this repository names as its most expensive defect.
    assert second["already_noticed"] == 1, second
    assert second["changed"] == 0, "a finding already told about is not judged again"


def test_a_notice_that_was_never_posted_is_not_recorded_as_one(seeded, capsys):  # noqa: F811
    """THE FLOOR. A line GitHub refused means the reader was told nothing, so the next
    push must still try — recording a notice nobody posted would silence the finding
    forever, which is worse than the repeat this change removes."""
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])

    files = {("a.py", "old"): ["x", "y", "z"], ("a.py", "new"): ["x", "Y2", "z"],
             ("a.py", "newer"): ["x", "Y3", "z"]}
    refusing = _GitHub(files)
    refusing.comments = {501: _BODY}
    refusing.refuse = {("PATCH", 501)}
    addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                     head_sha="new", token="t", lang="en", request=refusing)
    assert refusing.comments[501] == _BODY and any(c[0] == "PATCH" for c in refusing.calls)

    gh = _GitHub(files)
    gh.comments = {501: _BODY}
    again = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                             head_sha="newer", token="t", lang="en", request=gh)

    assert again["already_noticed"] == 0, again
    assert len([c for c in gh.calls if c[0] == "PATCH"]) == 1 and _noted(gh.comments[501], sha="newer"), (
        "a finding whose notice never reached the reader was silenced")


def test_a_notice_whose_record_wrote_no_row_is_said_out_loud(seeded, capsys, monkeypatch):  # noqa: F811
    """🔴 THE REPEAT COMING BACK, AND NOTHING WOULD HAVE SAID SO. The reader has been
    told; if no row remembers it the next push tells them again — which is the whole
    defect this change removes — and a discarded row count made that byte-identical to a
    recorded notice. There is no repair (the line is already up), so it is a journal
    line: the box is the only place this could be diagnosed from."""
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])
    monkeypatch.setattr(records, "record_addressed_notice", lambda *a, **k: 0)
    gh = _GitHub({("a.py", "old"): ["x", "y", "z"], ("a.py", "new"): ["x", "Y2", "z"]})
    gh.comments = {501: _BODY}

    counts = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                              head_sha="new", token="t", lang="en", request=gh)

    err = capsys.readouterr().err
    assert "no row recorded it" in err, err
    assert "comment 501" in err, err
    # THE POSITIVE CONTROL: the line and the resolve still happened, so this is a journal line
    # about a lost RECORD and not about a notice that failed to go out.
    assert len([c for c in gh.calls if c[0] == "PATCH"]) == 1 and _noted(gh.comments[501])
    assert counts["resolved"] == 1


def test_a_row_recorded_AFTER_the_notice_does_not_ask_again(seeded):  # noqa: F811
    """🔴 THE KEY IS PER THREAD, AND ONLY THIS SHAPE PROVES IT. A re-review that finds
    the same defect records the STANDING comment on a new row
    (`record_finding_comment_ids`), and that row is newer, so the next pass selects IT —
    a key asked per ROW would find it unmarked and tell the reader a second time. Two
    rows seeded up front cannot show this: the pass picks the same row both times, and a
    per-row mutant survives."""
    _seed_earlier_review(seeded, head="old", comment_ids=[("a.py", 2, 501)])
    files = {("a.py", "old"): ["x", "y", "z"], ("a.py", "new"): ["x", "Y2", "z"],
             ("a.py", "newest"): ["x", "Y3", "z"]}

    first_gh = _GitHub(files)
    first_gh.comments = {501: _BODY}
    first = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                             head_sha="new", token="t", lang="en", request=first_gh)
    assert first["changed"] == 1 and _noted(first_gh.comments[501])

    # THE NEW REVIEW'S OWN ROW FOR THE SAME COMMENT, written after the notice and never
    # touched by it — the row a per-row key would read as never told.
    _seed_earlier_review(seeded, head="new", comment_ids=[("a.py", 2, 501)])
    assert seeded.execute("SELECT count(*) FROM findings WHERE comment_id = 501 "
                          "AND addressed_notice_at IS NULL").fetchone()[0] == 1

    gh = _GitHub(files)
    gh.comments = {501: first_gh.comments[501]}
    again = addressed.settle(seeded, installation_id=7, repo="acme/widgets", pr=12,
                             head_sha="newest", token="t", lang="en", request=gh)

    # NEVER READ, not merely never edited: the body's own marker would make a second line a
    # no-op, so only the missing GET proves the ROW was what stopped it.
    assert [c for c in gh.calls if "/pulls/comments/" in c[1] or c[1].endswith("/replies")] == [], (
        "the thread was told a second time through a row written after the first notice")
    assert gh.comments[501] == first_gh.comments[501]
    assert again["already_noticed"] == 1, again
