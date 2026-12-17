# tests/service/test_a_finding_with_no_line_gets_a_comment_on_its_file.py
"""A finding no line can carry still gets a thread of its own — on its file.

🔴 THE REVIEW BLOCK SAID "2 FINDINGS" OVER ONE COMMENT (2026-10-11). The engine
publishes findings with no line, GitHub's review batch takes comments on lines only, and
the one that could not be placed lived in the summary comment alone: nothing to answer,
nothing to resolve, and no comment for a 👍/👎 to land on, so `findings.comment_id` stayed
NULL and the outcome loop never heard of it.

EVERY RESPONSE BELOW IS ONE GITHUB ACTUALLY GAVE, trimmed to the fields this code reads.
They were recorded on 2026-10-12 against a merged pull request of this repository, with a
pending review that was deleted afterwards (a trial whose record is not in git — hence the
copies here):

- the REST batch refuses a file comment outright (`subject_type` is "not defined on
  DraftPullRequestReviewComment"), which is why there are three steps and not one;
- a pending review nobody submitted answers the NEXT review with a 422, for a draft and
  for a finished `event: COMMENT` review alike;
- a file the pull request does not carry is declined with `thread: null` and NO error;
- a file comment comes back from the listing with `line: 1` and `original_line: 1`.
"""
from __future__ import annotations

import hashlib
import json

import pytest

from diffox.comment import placement as P
from diffox.comment import summary as comment_summary
from diffox.service import comment as C
from diffox.service import handler
from diffox.service.github import GitHubError
from diffox.service.identity import ReviewTarget

_TARGET = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12,
                       head_sha="abc123", base_ref="main")
_REVIEWS = "/repos/acme/widgets/pulls/12/reviews"

#: `POST …/reviews` with no `event` (t7-pending.json).
_PENDING = {"id": 5487205101, "node_id": "PRR_kwDOTjheGM8AAAABRxAa7Q", "state": "PENDING"}
#: `addPullRequestReviewThread` with `subjectType: FILE` (t7-thread.json).
_THREAD = {"data": {"addPullRequestReviewThread": {"thread": {
    "id": "PRRT_kwDOTjheGM6rWcGp", "subjectType": "FILE",
    "comments": {"nodes": [{"databaseId": 4245242677}]}}}}}
#: The same mutation for a path the pull request does not carry — a 200 with no `errors`.
_DECLINED = {"data": {"addPullRequestReviewThread": {"thread": None}}}
#: `POST …/reviews/{id}/events` (t7-submit.json).
_SUBMITTED = {"id": 5487205101, "node_id": "PRR_kwDOTjheGM8AAAABRxAa7Q", "state": "COMMENTED"}
#: The file comment as `/pulls/{n}/comments` lists it (t7-listing-row.json).
_LISTED = {"id": 4245242677, "pull_request_review_id": 5487205101,
           "path": "src/diffox/service/ui.css", "line": 1, "original_line": 1,
           "start_line": None, "position": 1, "original_position": 1, "side": "RIGHT",
           "subject_type": "file", "user": {"id": 1000001},
           "body": "a finding <!-- diffox:f=964d66aaaaaa -->"}

#: What `post_inline_review` answers with when it posts the `_PENDING` review: its number AND
#: its node id (`minimize` takes the second). Built out of the fixture, not typed a second time.
_POSTED = (_PENDING["id"], _PENDING["node_id"])

_ON_LINE = {"path": "a.py", "line": 4, "side": "RIGHT", "body": "on a line"}
_ON_FILE = {"path": "b.css", "subject_type": "file", "body": "on a file"}


class _GitHub:
    """A scripted GitHub: answers by `(method, path suffix)`, and remembers every call.

    An answer that is an exception is raised; a list is consumed one call at a time, so
    "refused once, accepted the second time" is two entries.
    """

    def __init__(self, **answers):
        self.answers = {"create": [_PENDING], "graphql": [_THREAD], "submit": [_SUBMITTED],
                        "list": [{"items": []}], "delete": [{}], **answers}
        self.calls: list = []

    def _kind(self, method, path):
        if path == "/graphql":
            return "graphql"
        if method == "GET":
            return "list"
        if method == "DELETE":
            return "delete"
        return "submit" if path.endswith("/events") else "create"

    def __call__(self, method, path, *, token=None, body=None):
        kind = self._kind(method, path)
        self.calls.append((kind, method, path, body))
        queue = self.answers[kind]
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        return 200, answer

    def kinds(self):
        return [c[0] for c in self.calls]

    def body_of(self, kind, nth=0):
        return [c[3] for c in self.calls if c[0] == kind][nth]

    def path_of(self, kind, nth=0):
        return [c[2] for c in self.calls if c[0] == kind][nth]


def _post(github, comments, body="🟡 **2 minör bulgu · bloklayan yok**"):
    return C.post_inline_review(_TARGET, token="t", commit_id="abc123",
                                comments=comments, body=body, request=github)


# --- the transport -----------------------------------------------------------------

def test_a_file_comment_goes_up_inside_the_SAME_review_as_the_line_comments():
    """One block and one notification: a pending review carrying the line comments, the
    file comment added to it, then the submit that puts the heading on all of it."""
    github = _GitHub()

    got = _post(github, [_ON_LINE, _ON_FILE])

    assert got == _POSTED  # the number and the node id, not the number alone
    assert github.kinds() == ["create", "graphql", "submit"]
    draft = github.body_of("create")
    assert "event" not in draft, "no `event` is what makes the review pending"
    assert draft["comments"] == [_ON_LINE], (
        "the batch refuses `subject_type` for every comment in it, so the file comment "
        "must not be among them")
    assert draft["commit_id"] == "abc123"
    sent = github.body_of("graphql")["variables"]
    assert sent == {"review": "PRR_kwDOTjheGM8AAAABRxAa7Q", "path": "b.css",
                    "body": "on a file"}
    assert "subjectType: FILE" in github.body_of("graphql")["query"]
    assert github.path_of("submit") == f"{_REVIEWS}/5487205101/events"
    assert github.body_of("submit") == {"event": "COMMENT",
                                        "body": "🟡 **2 minör bulgu · bloklayan yok**"}


def test_a_review_with_no_file_comment_is_still_ONE_call():
    """POSITIVE CONTROL for the test above, and the path nearly every review takes: it
    must not grow a pending step it has no use for."""
    github = _GitHub(create=[{"id": 555}])

    # `(id, None)`: the one-call answer here carries no node id, and a missing one is None.
    assert _post(github, [_ON_LINE]) == (555, None)
    assert github.kinds() == ["create"]
    assert github.body_of("create")["event"] == "COMMENT"
    assert github.body_of("create")["comments"] == [_ON_LINE]


def test_a_review_of_file_comments_ALONE_is_posted_too():
    """An empty pending review is accepted (tried), so a review whose only finding has no
    line still gets its thread."""
    github = _GitHub()

    assert _post(github, [_ON_FILE]) == _POSTED  # the pair, see `_POSTED`
    assert github.kinds() == ["create", "graphql", "submit"]
    assert github.body_of("create")["comments"] == []


def test_a_file_GitHub_DECLINES_is_said_and_the_rest_still_goes_up(capsys):
    """🔴 DECLINED IS A 200 WITH NO ERROR. Believing the status would count the finding
    as posted while it is on no surface at all; the thread's own id is what is read."""
    github = _GitHub(graphql=[_DECLINED])

    assert _post(github, [_ON_LINE, _ON_FILE]) == _POSTED  # the pair, see `_POSTED`
    assert github.kinds() == ["create", "graphql", "submit"], "the line comment still ships"
    journal = capsys.readouterr().err
    assert "declined a file comment" in journal
    assert "0 of 1 file comment(s) posted" in journal


def test_NOTHING_accepted_into_an_empty_review_discards_it_instead_of_posting_a_heading(capsys):
    """A heading over no comments is the empty notification `post_inline_review` has
    always refused to send — and a pending review left behind locks the pull request."""
    github = _GitHub(graphql=[_DECLINED])

    with pytest.raises(C.InlineReviewNotPosted):
        _post(github, [_ON_FILE])

    assert github.kinds() == ["create", "graphql", "delete"], "discarded, never submitted"
    assert github.path_of("delete") == f"{_REVIEWS}/5487205101"


def test_a_refused_file_comment_does_not_cost_the_review(capsys):
    """A GraphQL refusal is a `GitHubError` (`addressed._graphql`). It is one finding's
    thread, and the review it was going into is still worth posting."""
    github = _GitHub(graphql=[{"errors": [{"message": "Resource not accessible"}]}])

    assert _post(github, [_ON_LINE, _ON_FILE]) == _POSTED  # the pair, see `_POSTED`
    assert github.kinds() == ["create", "graphql", "submit"]
    assert "a file comment was refused" in capsys.readouterr().err


def test_a_refused_SUBMIT_discards_the_pending_review():
    """What stays pending is invisible to every reader and refuses the next review of
    the pull request, so a review that cannot be submitted is taken back down."""
    github = _GitHub(submit=[GitHubError("POST …/events: 502", status=502)])

    with pytest.raises(C.InlineReviewNotPosted) as raised:
        _post(github, [_ON_LINE, _ON_FILE])

    assert github.kinds() == ["create", "graphql", "submit", "delete"]
    assert github.path_of("delete") == f"{_REVIEWS}/5487205101"
    assert "2 inline comment(s)" in str(raised.value)


@pytest.mark.parametrize("broken, then", [
    ("graphql", ["create", "graphql", "delete"]),
    ("submit", ["create", "graphql", "submit", "delete"]),
], ids=["while a file comment is added", "while the review is submitted"])
def test_the_WIRE_failing_once_the_pending_review_exists_discards_it(broken, then):
    """🔴 NOT ONLY A `GitHubError`. `github.request` wraps a status and an unreachable
    host; a read that times out comes out as itself (`github.ABSORBED_EXCEPTIONS`). The
    handler catches `InlineReviewNotPosted` alone, so left as it came it would buy the
    review a second time and leave the pull request locked behind a pending review."""
    github = _GitHub(**{broken: [TimeoutError("the read timed out")]})

    with pytest.raises(C.InlineReviewNotPosted) as raised:
        _post(github, [_ON_LINE, _ON_FILE])

    assert github.kinds() == then
    assert github.path_of("delete") == f"{_REVIEWS}/5487205101"
    assert "TimeoutError" in str(raised.value)
    assert "could not be completed" in str(raised.value), (
        "the same sentence for both steps, so it must not name one of them")
    assert "the read timed out" not in str(raised.value), (
        "a foreign exception is named by its type; its text is not ours to vouch for")


@pytest.mark.parametrize("broken, then", [
    ("graphql", ["create", "graphql", "delete"]),
    ("submit", ["create", "graphql", "submit", "delete"]),
], ids=["while a file comment is added", "while the review is submitted"])
def test_a_MISTAKE_OF_OUR_OWN_is_discarded_after_too_and_raised_as_what_it_is(broken, then):
    """The rule `github.pull_title` carries: the wire's failures are absorbed, this
    code's own are not — a `TypeError` dressed as "the review was not posted" is a bug
    nobody goes looking for. What it may NOT do is leave the pending review behind."""
    github = _GitHub(**{broken: [TypeError("a bug of ours")]})

    with pytest.raises(TypeError):
        _post(github, [_ON_LINE, _ON_FILE])

    assert github.kinds() == then
    assert github.path_of("delete") == f"{_REVIEWS}/5487205101"


def test_a_pending_review_whose_ANSWER_NEVER_ARRIVED_is_looked_for_and_discarded(capsys):
    """Whether GitHub took the draft is not known, and if it did there is a pending
    review with no id to discard it by — so the listing is asked before every further
    try (`comment._again`) and before this leaves, and no try leaves a draft behind."""
    github = _GitHub(create=[TimeoutError()], list=[_LEFT_BEHIND])

    with pytest.raises(C.InlineReviewNotPosted) as raised:
        _post(github, [_ON_LINE, _ON_FILE])

    assert github.kinds() == ["create", "list", "delete"] * (1 + len(C.POST_RETRY_WAITS_S)) + ["list", "delete"]
    assert {c[2] for c in github.calls if c[0] == "delete"} == {f"{_REVIEWS}/5487196403"}
    assert "the answer never arrived (TimeoutError)" in str(raised.value)


def test_a_discard_that_ITSELF_breaks_still_leaves_as_the_one_known_type(capsys):
    github = _GitHub(submit=[TimeoutError()], delete=[TimeoutError()])

    with pytest.raises(C.InlineReviewNotPosted):
        _post(github, [_ON_LINE, _ON_FILE])

    assert "could not be discarded (TimeoutError)" in capsys.readouterr().err


# --- a half-built review left behind ------------------------------------------------

_LOCKED = GitHubError("POST …/reviews: 422", status=422)
#: `GET …/reviews` as its AUTHOR sees a pending one (recorded beside the 422).
_LEFT_BEHIND = {"items": [{"id": 111, "state": "COMMENTED"},
                          {"id": 5487196403, "state": "PENDING"}]}


@pytest.mark.parametrize("comments, then", [
    ([_ON_LINE], ["create", "list", "delete", "create"]),
    ([_ON_LINE, _ON_FILE], ["create", "list", "delete", "create", "graphql", "submit"]),
], ids=["the one-call review", "the review with a file comment"])
def test_a_pending_review_left_behind_is_discarded_and_the_review_posted(comments, then, capsys):
    """🔴 BOTH DOORS. A pending review nobody submitted answers every later `POST` with
    422 "User can only have one pending review per pull request" — the ordinary one-call
    review included, which never creates a pending review itself."""
    github = _GitHub(create=[_LOCKED, _PENDING], list=[_LEFT_BEHIND])

    # The pair, see `_POSTED`: the one-call door answers the `_PENDING` fixture's own node id too.
    assert _post(github, comments) == _POSTED
    assert github.kinds() == then
    assert github.path_of("delete") == f"{_REVIEWS}/5487196403", (
        "the PENDING one, and not the submitted review listed beside it")
    assert "discarded 1 half-built pending review(s)" in capsys.readouterr().err


def test_a_422_with_NO_pending_review_behind_it_is_raised_as_it_came():
    """POSITIVE CONTROL: a 422 about the comments themselves is not retried — a second
    identical call is a second identical refusal."""
    github = _GitHub(create=[_LOCKED], list=[{"items": [{"id": 111, "state": "COMMENTED"}]}])

    with pytest.raises(C.InlineReviewNotPosted):
        _post(github, [_ON_LINE])

    assert github.kinds() == ["create", "list"]


def test_a_refusal_that_is_not_a_422_asks_nothing():
    """A refusal, and not a 5xx: GitHub's own failure is tried again
    (`tests/service/test_a_post_github_fails_is_tried_again.py`)."""
    github = _GitHub(create=[GitHubError("POST …/reviews: 403", status=403)])

    with pytest.raises(C.InlineReviewNotPosted):
        _post(github, [_ON_LINE])

    assert github.kinds() == ["create"]


# --- the listing: a file comment is a standing comment like any other ---------------

def test_a_file_comment_is_read_back_as_LIVE_and_by_its_marker():
    """`_record_inline_ids` names the comment from this listing, and the dedupe skips a
    finding whose marker is in it — so the row GitHub returns for a file comment has to
    come back as a standing comment, and not as one whose anchor a push took."""
    def request(method, path, **kw):
        return 200, {"items": [_LISTED]}

    got = C.existing_inline(_TARGET, token="t", request=request, bot_id=1000001)

    assert got == {"964d66aaaaaa": C.Standing(4245242677, False)}


# --- placement ----------------------------------------------------------------------

_DIFF = ("diff --git a/src/a.py b/src/a.py\n"
         "--- a/src/a.py\n+++ b/src/a.py\n"
         "@@ -8,2 +8,4 @@\n context\n context\n+    for i in range(3):\n+        call()\n")


def _diag(path="src/a.py", line=None, fingerprint="964d66aaaaaa", marker=True):
    location = {"path": path}
    if line:
        location["range"] = {"start": {"line": line}, "end": {"line": line}}
    tail = f"\n\n<!-- diffox:f={fingerprint} -->" if marker else ""
    return {"message": f"The comment promises what the code does not do{tail}",
            "severity": "INFO", "location": location, "code": {"value": "Prose vs Code"}}


def _place(diagnostics, monkeypatch, already=None):
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: already or {})
    return handler._inline_comments(diagnostics, json.dumps({"diff": _DIFF}), object(),
                                    token="t")


def test_a_file_the_diff_carries_takes_a_file_comment_and_one_it_does_not_takes_none():
    spans = {"src/a.py": [(8, 11)]}

    assert P.file_placement("src/a.py", spans) == {"path": "src/a.py", "subject_type": "file"}
    assert P.file_placement("src/elsewhere.py", spans) is None
    assert P.file_placement("", spans) is None
    assert P.is_file_level(P.file_placement("src/a.py", spans))
    assert not P.is_file_level(P.placement("src/a.py", 10, 10, spans)), (
        "POSITIVE CONTROL: a comment on a line is not a comment on a file")


def test_a_finding_with_NO_LINE_is_placed_on_its_file(monkeypatch):
    comments, placed = _place([_diag(line=10, fingerprint="aaaaaaaaaaaa"), _diag()],
                              monkeypatch)

    assert placed == {0, 1}, "both leave the summary's prose — each has a thread now"
    on_line, on_file = comments
    assert on_line["line"] == 10 and "subject_type" not in on_line
    assert on_file["path"] == "src/a.py" and on_file["subject_type"] == "file"
    assert "line" not in on_file and "side" not in on_file
    assert "<!-- diffox:f=964d66aaaaaa -->" in on_file["body"], (
        "the marker is how the next review recognises it and how a reaction is recorded")
    assert "The comment promises what the code does not do" in on_file["body"]


def test_a_file_the_diff_does_NOT_carry_stays_in_the_summary(monkeypatch):
    comments, placed = _place([_diag(path="src/elsewhere.py")], monkeypatch)

    assert comments == [] and placed == set()


def test_a_finding_with_a_line_NO_HUNK_PRINTS_is_placed_on_its_file_too(monkeypatch):
    """Placed as a comment on the file, reversing this test's first reasoning (a comment on the
    file trades the line away): the line comes back as the comment's first line, a link to it at the reviewed commit.
    The whole contract of that rung is in `test_a_finding_outside_the_hunks_gets_a_comment_on_its_file.py`."""
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    on_file: set = set()

    comments, placed = handler._inline_comments(
        [_diag(line=400)], json.dumps({"diff": _DIFF}), _TARGET, token="t", on_file_at=on_file)

    assert placed == {0} and on_file == {0}
    assert len(comments) == 1 and comments[0]["subject_type"] == "file" and "line" not in comments[0]


def test_a_finding_NO_MARKER_can_name_is_not_posted_on_its_file(monkeypatch):
    """The marker is the whole dedupe key: without one every review of the pull request
    would post the comment again."""
    comments, placed = _place([_diag(marker=False)], monkeypatch)

    assert comments == [] and placed == set()


def test_a_file_comment_already_on_screen_is_not_posted_twice(monkeypatch):
    comments, placed = _place(
        [_diag()], monkeypatch,
        already={"964d66aaaaaa": C.Standing(4245242677, False)})

    assert comments == [], "nothing is reposted"
    assert placed == {0}, "and it is still not listed in the summary a second time"


def test_two_findings_sharing_one_id_are_LISTED_when_a_comment_already_carries_it(monkeypatch):
    """The comment on screen is about ONE of them and the marker cannot say which, so
    neither is subtracted from the summary — `_inline_comments`' rule for line comments,
    kept on this rung."""
    twins = [_diag(), _diag()]

    comments, placed = _place(twins, monkeypatch,
                              already={"964d66aaaaaa": C.Standing(4245242677, False)})

    assert comments == [] and placed == set()
    # POSITIVE CONTROL: one finding with that id IS read as already on screen.
    assert _place(twins[:1], monkeypatch,
                  already={"964d66aaaaaa": C.Standing(4245242677, False)})[1] == {0}


def test_no_suggestion_is_bought_for_a_file_comment(monkeypatch):
    """A file has no lines for a ```suggestion``` to replace, so the synthesiser is not
    asked — and not paid — about it."""
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    asked = []

    comments, _ = handler._inline_comments(
        [_diag()], json.dumps({"diff": _DIFF}), object(), token="t",
        suggest=lambda ids: asked.append(set(ids)) or {})

    assert asked == []
    assert len(comments) == 1 and "```suggestion" not in comments[0]["body"]


# --- the two surfaces that count ----------------------------------------------------

def test_the_review_heading_stays_ONE_LINE_and_has_no_way_to_point_at_the_summary():
    """The decision: the review block's heading has nothing after it — no pointer back to the
    summary. The change that added the file comments appended "· N in the summary" for a finding that stays there,
    and it was taken out again (`handler._review_body` says what it cost). Since 2026-10-14 (K2a) the heading is a
    fact about the block — its commit and how many comments it carries — so a count of findings left in the summary
    has no way in: the function takes the block's own count, a commit and a language, and that is all."""
    import inspect

    assert handler._review_body(2, "abc1234def", "tr") == "`abc1234` · 2 bulgu yazıldı"
    assert handler._review_body(2, "abc1234def", "en") == "`abc1234` · 2 findings posted"
    assert list(inspect.signature(handler._review_body).parameters) == ["posted", "sha", "lang"]


def test_the_summary_row_of_a_file_comment_lands_on_the_FILE_in_the_diff():
    """The row of a placed finding links into the Files tab, and with no line it links
    to the file's own anchor — which is where GitHub draws a comment on a file. Its
    prose leaves the summary, as every placed finding's does."""
    report = {"seconds": 30.0, "dollars": 0.2,
              "funnel": {"lenses_run": 14, "raw_candidates": 2, "after_corridor": 2,
                         "published": 2},
              "coverage": {"files_in_diff": 1, "files_with_context": 1,
                           "files_without_context": []}}
    diagnostics = [_diag(line=10, fingerprint="aaaaaaaaaaaa"), _diag()]

    def render(placed):
        return comment_summary.render(report, 2, diagnostics=diagnostics, lang="tr",
                                      repo="o/r", pr=950, sha="b00b87b8", inline_placed=placed)

    anchor = f"/pull/950/files#diff-{hashlib.sha256(b'src/a.py').hexdigest()}"
    body = render({0, 1})
    rows = [ln for ln in body.splitlines() if ln.startswith("| 🔵")]
    assert len(rows) == 2
    assert f'{anchor}R10"' in rows[0], "POSITIVE CONTROL: the line comment's row"
    assert f'{anchor}"' in rows[1], rows[1]
    assert "/blob/" not in body
    # ITS PROSE IS GONE FROM THE SUMMARY — and it was there while the finding had no
    # thread, which is the control that makes the absence mean something.
    prose = "🔵 **Öneri** · "
    assert prose not in body
    assert prose in render({0})
