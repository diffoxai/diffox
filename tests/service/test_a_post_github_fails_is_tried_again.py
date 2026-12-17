"""A post GitHub fails for a moment is tried again.

Measured 2026-11-04 on a live run: GitHub answered 500 to a paid review's inline batch and to its
status row, and both were one attempt. Every call here goes to a scripted `github.request`, in order, and nothing reaches
the network."""
from __future__ import annotations

import http.client

import pytest

from diffox.service import comment as C
from diffox.service.github import GitHubError, RateLimited, transient
from diffox.service.identity import ReviewTarget

_T = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123", base_ref="main")
_REVIEWS = "/repos/acme/widgets/pulls/12/reviews"
_A = {"path": "a.py", "line": 4, "side": "RIGHT", "body": "first <!-- diffox:f=aaa -->"}


def _github(*steps):
    """A `github.request` that must be called exactly as `steps` say, in order: `(method, path or path prefix, answer)`,
    where an answer is returned or, if it is an exception, raised. The calls are kept on `.calls`."""
    queue = list(steps)
    calls = []

    def request(method, path, *, token, body=None, **kw):
        calls.append((method, path, body))
        assert queue, f"a call nobody scripted: {method} {path}"
        want_method, want_path, answer = queue.pop(0)
        assert (method, path.split("?")[0]) == (want_method, want_path), f"wanted {want_method} {want_path}, got " \
                                                                       f"{method} {path}"
        if isinstance(answer, BaseException):
            raise answer
        return answer

    request.calls = calls
    request.left = queue
    return request


def _waits(monkeypatch) -> list:
    slept: list = []
    monkeypatch.setattr(C, "_sleep", slept.append)
    return slept


def _e(status: int) -> GitHubError:
    return GitHubError(f"POST {_REVIEWS} failed ({status})", status=status)


def _listing(*rows):
    return 200, {"items": list(rows)}


def _ours(review_id, body, *, kind="Bot", state="COMMENTED", commit="abc123"):
    return {"id": review_id, "node_id": f"N{review_id}", "user": {"type": kind}, "state": state, "commit_id": commit,
            "body": body}


# --- which failures may pass on a second try ----------------------------------------------------------------------

@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_githubs_own_failures_are_transient(status):
    assert transient(GitHubError("x", status=status))


@pytest.mark.parametrize("status", [None, 400, 401, 403, 404, 409, 422])
def test_a_refusal_of_the_request_itself_is_not(status):
    assert not transient(GitHubError("x", status=status))


def test_a_rate_limit_is_not_transient_whatever_its_status():
    """`RateLimited` names its own wait and the module docstring says who waits it out — never `_again`."""
    assert not transient(RateLimited("x", status=429, retry_after_s=3))
    assert not transient(RateLimited("x", status=503, retry_after_s=3))


@pytest.mark.parametrize("lost", [TimeoutError("t"), ConnectionResetError(54, "reset"),
                                  http.client.IncompleteRead(b"{", 3), http.client.RemoteDisconnected("gone")])
def test_the_wires_failure_is_transient(lost):
    assert transient(lost)


@pytest.mark.parametrize("bug", [TypeError("x"), KeyError("x"), AssertionError("x")])
def test_a_mistake_of_this_code_is_not(bug):
    assert not transient(bug)


# --- the review's POST ------------------------------------------------------------------------------------------------

def test_a_500_is_tried_again_after_asking_whether_the_review_landed(monkeypatch):
    slept = _waits(monkeypatch)
    gh = _github(("POST", _REVIEWS, _e(500)), ("GET", _REVIEWS, _listing()),
                 ("POST", _REVIEWS, (200, {"id": 9, "node_id": "N9"})))
    got = C.post_inline_review(_T, token="t", commit_id="abc123", comments=[_A], body="summary", request=gh)
    assert got == (9, "N9")
    assert slept == [C.POST_RETRY_WAITS_S[0]] and not gh.left


def test_a_review_github_made_behind_its_500_is_not_posted_twice(monkeypatch):
    """The listing shows our review on this commit with this body: it is the answer, and no second review goes up."""
    _waits(monkeypatch)
    gh = _github(("POST", _REVIEWS, _e(502)), ("GET", _REVIEWS, _listing(_ours(7, "summary"))))
    assert C.post_inline_review(_T, token="t", commit_id="abc123", comments=[_A], body="summary",
                                request=gh) == (7, "N7")
    assert [c[0] for c in gh.calls] == ["POST", "GET"]


@pytest.mark.parametrize("stranger", [_ours(7, "summary", kind="User"), _ours(7, "summary", state="PENDING"),
                                      _ours(7, "summary", commit="def456"), _ours(7, "another summary")],
                         ids=["a-person", "pending", "another-commit", "another-body"])
def test_only_a_bots_finished_review_of_this_commit_with_this_body_is_taken_for_ours(monkeypatch, stranger):
    """POSITIVE CONTROL for the test above: change any one of the four and the review is posted again."""
    _waits(monkeypatch)
    gh = _github(("POST", _REVIEWS, _e(500)), ("GET", _REVIEWS, _listing(stranger)),
                 ("POST", _REVIEWS, (200, {"id": 9, "node_id": "N9"})))
    assert C.post_inline_review(_T, token="t", commit_id="abc123", comments=[_A], body="summary",
                                request=gh) == (9, "N9")


def test_when_the_listing_cannot_be_read_nothing_is_tried_again(monkeypatch):
    """Cannot tell whether the first post landed, so a second could be a duplicate: the first failure stands."""
    _waits(monkeypatch)
    gh = _github(("POST", _REVIEWS, _e(503)), ("GET", _REVIEWS, _e(500)))
    with pytest.raises(C.InlineReviewNotPosted, match=r"\(503\)"):
        C.post_inline_review(_T, token="t", commit_id="abc123", comments=[_A], body="summary", request=gh)
    assert not gh.left


def test_a_review_with_no_body_is_not_tried_again(monkeypatch):
    """With no body there is nothing that tells this review from an earlier one of the same commit."""
    slept = _waits(monkeypatch)
    gh = _github(("POST", _REVIEWS, _e(500)))
    with pytest.raises(C.InlineReviewNotPosted):
        C.post_inline_review(_T, token="t", commit_id="abc123", comments=[_A], request=gh)
    assert len(gh.calls) == 1 and slept == [C.POST_RETRY_WAITS_S[0]]


def test_three_failures_in_a_row_are_raised_after_the_waits(monkeypatch):
    """The listing is asked after the last failure too, and with nothing there the failure stands — no wait after it."""
    slept = _waits(monkeypatch)
    gh = _github(("POST", _REVIEWS, _e(503)), ("GET", _REVIEWS, _listing()), ("POST", _REVIEWS, _e(503)),
                 ("GET", _REVIEWS, _listing()), ("POST", _REVIEWS, _e(503)), ("GET", _REVIEWS, _listing()))
    with pytest.raises(C.InlineReviewNotPosted, match=r"\(503\)"):
        C.post_inline_review(_T, token="t", commit_id="abc123", comments=[_A], body="summary", request=gh)
    assert slept == list(C.POST_RETRY_WAITS_S) and not gh.left


def test_a_review_github_made_behind_its_LAST_500_is_found_and_not_reported_lost(monkeypatch):
    """Asked after the last failure as after the others: the review GitHub made is the answer."""
    _waits(monkeypatch)
    gh = _github(("POST", _REVIEWS, _e(500)), ("GET", _REVIEWS, _listing()), ("POST", _REVIEWS, _e(500)),
                 ("GET", _REVIEWS, _listing()), ("POST", _REVIEWS, _e(500)),
                 ("GET", _REVIEWS, _listing(_ours(8, "summary"))))
    assert C.post_inline_review(_T, token="t", commit_id="abc123", comments=[_A], body="summary",
                                request=gh) == (8, "N8")
    assert not gh.left


def test_a_draft_left_by_a_5xx_is_discarded_after_every_try_the_last_included(monkeypatch):
    """The three-step door's draft: after each failed try — the last too — what it left is discarded, so nothing is left
    to lock the pull request."""
    _waits(monkeypatch)
    on_file = {"path": "b.py", "subject_type": "file", "body": "about the file"}
    left = _listing(_ours(5, "", state="PENDING"))
    gh = _github(("POST", _REVIEWS, _e(500)), ("GET", _REVIEWS, left), ("DELETE", f"{_REVIEWS}/5", (204, {})),
                 ("POST", _REVIEWS, _e(500)), ("GET", _REVIEWS, left), ("DELETE", f"{_REVIEWS}/5", (204, {})),
                 ("POST", _REVIEWS, _e(500)), ("GET", _REVIEWS, left), ("DELETE", f"{_REVIEWS}/5", (204, {})),
                 ("GET", _REVIEWS, _listing()))
    with pytest.raises(C.InlineReviewNotPosted):
        C.post_inline_review(_T, token="t", commit_id="abc123", comments=[_A, on_file], body="summary", request=gh)
    assert not gh.left


def test_a_draft_refused_with_anything_but_a_422_is_looked_for_before_this_leaves():
    """Not transient, so not tried again — but a refusal of the draft may have left one, as a lost answer may, and it is
    discarded."""
    on_file = {"path": "b.py", "subject_type": "file", "body": "about the file"}
    gh = _github(("POST", _REVIEWS, _e(403)), ("GET", _REVIEWS, _listing(_ours(7, "", state="PENDING"))),
                 ("DELETE", f"{_REVIEWS}/7", (204, {})))
    with pytest.raises(C.InlineReviewNotPosted, match=r"\(403\)"):
        C.post_inline_review(_T, token="t", commit_id="abc123", comments=[_A, on_file], body="summary", request=gh)
    assert not gh.left


@pytest.mark.parametrize("cannot_tell", [
    [("GET", _REVIEWS, _e(502))],
    [("GET", _REVIEWS, _listing(_ours(5, "", state="PENDING"))), ("DELETE", f"{_REVIEWS}/5", _e(502))],
], ids=["the-listing-unreadable", "the-draft-undeletable"])
def test_a_draft_whose_leftover_cannot_be_ruled_out_is_not_tried_again(cannot_tell):
    """A second draft would meet one the failed try left standing as the one-pending-review lock; when what it left can
    be neither listed nor deleted, nothing is tried again and the 500 leaves as it came. The same door when it can is
    `test_a_draft_left_by_a_5xx_is_discarded_after_every_try_the_last_included`."""
    on_file = {"path": "b.py", "subject_type": "file", "body": "about the file"}
    gh = _github(("POST", _REVIEWS, _e(500)), *cannot_tell, ("GET", _REVIEWS, _listing()))
    with pytest.raises(C.InlineReviewNotPosted, match=r"\(500\)"):
        C.post_inline_review(_T, token="t", commit_id="abc123", comments=[_A, on_file], body="summary", request=gh)
    assert not gh.left and [c[0] for c in gh.calls].count("POST") == 1


def test_a_rate_limit_is_never_waited_out_here(monkeypatch):
    slept = _waits(monkeypatch)
    gh = _github(("POST", _REVIEWS, RateLimited("limited", status=429, retry_after_s=60)))
    with pytest.raises(C.InlineReviewNotPosted):
        C.post_inline_review(_T, token="t", commit_id="abc123", comments=[_A], body="summary", request=gh)
    assert slept == [] and len(gh.calls) == 1


def test_a_lost_answer_on_a_pending_draft_discards_what_it_left_and_tries_again(monkeypatch):
    """The three-step door's first POST makes a PENDING review; one left behind a lost answer would lock the pull
    request, so it is discarded before the second try."""
    _waits(monkeypatch)
    file_comment = {"path": "b.py", "subject_type": "file", "body": "on the file"}
    gh = _github(("POST", _REVIEWS, TimeoutError("t")),
                 ("GET", _REVIEWS, _listing(_ours(5, "", state="PENDING"))), ("DELETE", f"{_REVIEWS}/5", (204, {})),
                 ("POST", _REVIEWS, (200, {"id": 6, "node_id": "N6"})),
                 ("POST", "/graphql", (200, {"data": {"addPullRequestReviewThread": {"thread": {"id": "T"}}}})),
                 ("POST", f"{_REVIEWS}/6/events", (200, {})))
    assert C.post_inline_review(_T, token="t", commit_id="abc123", comments=[_A, file_comment], body="summary",
                                request=gh) == (6, "N6")
    assert not gh.left


# --- the status row ---------------------------------------------------------------------------------------------------

_STATUS = "/repos/acme/widgets/statuses/abc123"


def test_the_status_row_is_tried_again_after_a_5xx(monkeypatch):
    """A status under the same context replaces the one before it, so the second post is the same row."""
    slept = _waits(monkeypatch)
    gh = _github(("POST", _STATUS, _e(502)), ("POST", _STATUS, (201, {})))
    C.post_status(_T, token="t", description="2 uyarı", request=gh)
    assert [c[2]["description"] for c in gh.calls] == ["2 uyarı", "2 uyarı"] and slept == [C.POST_RETRY_WAITS_S[0]]


def test_a_refused_status_row_is_not_tried_again(monkeypatch):
    slept = _waits(monkeypatch)
    gh = _github(("POST", _STATUS, _e(422)))
    with pytest.raises(GitHubError):
        C.post_status(_T, token="t", description="2 uyarı", request=gh)
    assert slept == [] and len(gh.calls) == 1
