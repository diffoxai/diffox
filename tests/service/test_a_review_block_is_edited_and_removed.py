# tests/service/test_a_review_block_is_edited_and_removed.py
"""The four GitHub calls that let ONE review block be edited in place and taken away.

EVERY STATUS BELOW IS ONE GITHUB ACTUALLY ANSWERED, from the trial of 2026-10-20 on a
pull request of this repository (its two logs, `trial-log.json` and `trial2-log.json`,
are not in git — hence the copies here):

- `PUT .../reviews/{id}` rewrites a SUBMITTED review's body (200);
- deleting a submitted review is refused, REST and GraphQL alike ("Can not delete a
  non-pending pull request review"), so a block can only go the way these tests pin;
- `PUT` with an empty body is refused (422) once the review has no inline comment left,
  and accepted while one stands (200);
- emptied body first, then the comment deleted: `GET` on the review answers 404.

The order is what the removal test asserts: the other order leaves a review that has a
body, no comment, and no way to be emptied or deleted.
"""
from __future__ import annotations

import pytest

from diffox.service import comment as C
from diffox.service.github import GitHubError
from diffox.service.identity import ReviewTarget

_TARGET = ReviewTarget(installation_id=1, repo="o/r", pr=7, head_sha="abc123", base_ref="main")
_REVIEW = "/repos/o/r/pulls/7/reviews/9"

#: `GET .../reviews/{id}` after the last comment went (trial-log.json, "F review after").
_GONE = GitHubError("GET /repos/o/r/pulls/7/reviews/9 failed (404)", status=404)
#: `PUT` with an empty body on a review with no comment standing (trial2-log.json).
_EMPTY_REFUSED = GitHubError("PUT /repos/o/r/pulls/7/reviews/9 failed (422)", status=422)
_STILL_THERE = {"id": 9, "state": "COMMENTED", "body": ""}


class _GitHub:
    """A scripted GitHub: answers by `(method, path)`, remembers every call in order.

    An answer that is an exception is raised. A call nobody scripted answers an empty 200,
    so a test names only the answers it is about.
    """

    def __init__(self, **answers):
        self.answers = {tuple(key.split(" ", 1)): value for key, value in answers.items()}
        self.calls: list = []

    def __call__(self, method, path, *, token=None, body=None):
        self.calls.append((method, path, body))
        answer = self.answers.get((method, path), {})
        if isinstance(answer, Exception):
            raise answer
        return 200, answer

    def sent(self):
        return [c[:2] for c in self.calls]


def _removal(github, comment_ids=(1, 2)):
    return C.remove_review(_TARGET, 9, list(comment_ids), token="t", request=github)


# --- removing a block --------------------------------------------------------------

def test_remove_empties_the_body_before_it_deletes_a_comment():
    github = _GitHub(**{f"GET {_REVIEW}": _GONE})

    assert _removal(github) is True

    assert github.sent() == [("PUT", _REVIEW),
                             ("DELETE", "/repos/o/r/pulls/comments/1"),
                             ("DELETE", "/repos/o/r/pulls/comments/2"),
                             ("GET", _REVIEW)]
    assert github.calls[0][2] == {"body": ""}, (
        "the body is what is emptied; a review keeps its body for as long as it has one, "
        "and an empty body is refused once no comment is left to hold the review up")


def test_remove_is_true_only_when_github_says_the_review_is_gone(capsys):
    """THE ANSWER IS READ BACK, never inferred from the calls that were made. A `PUT` and
    two `DELETE`s that all succeeded say nothing about whether the review is still on the
    page: GitHub keeps a review whose body or a comment survived."""
    assert _removal(_GitHub(**{f"GET {_REVIEW}": _GONE})) is True

    # POSITIVE CONTROL for the three below: every write succeeded in each of them, so a
    # return value computed from the writes would say True here as well.
    standing = _GitHub(**{f"GET {_REVIEW}": _STILL_THERE})
    assert _removal(standing) is False
    assert "review 9 on o/r#7 still stands" in capsys.readouterr().err

    for unknown in (GitHubError("GET failed (502)", status=502), TimeoutError("timed out")):
        assert _removal(_GitHub(**{f"GET {_REVIEW}": unknown})) is False, (
            "an answer that is neither 'there' nor 'gone' is not 'gone'")
        assert "o/r#7" in capsys.readouterr().err


def test_a_refused_body_edit_leaves_every_comment_standing(capsys):
    """🔴 THE ORDER IS THE WHOLE CALL. With the body not emptied, deleting the comments
    would leave a review that has a body and nothing under it — and an empty body is
    refused once no comment is left (trial2-log.json), so that review could never be
    removed. A block that could not be emptied stays whole, and the caller is told."""
    for refused in (_EMPTY_REFUSED, TimeoutError("timed out")):
        github = _GitHub(**{f"PUT {_REVIEW}": refused})

        assert _removal(github) is False

        assert github.sent() == [("PUT", _REVIEW)], "no comment was deleted, no read was spent"
        said = capsys.readouterr().err
        assert "review 9 on o/r#7" in said and "not emptied" in said


def test_a_review_that_is_already_gone_is_removed(capsys):
    """A retry after a round that got half way, or a maintainer who got there first: the
    `PUT` is a 404, and the answer is the same as for a removal that just worked."""
    gone = GitHubError("PUT failed (404)", status=404)
    github = _GitHub(**{f"PUT {_REVIEW}": gone, f"GET {_REVIEW}": _GONE})

    assert _removal(github) is True


def test_a_comment_that_cannot_be_deleted_is_said_and_the_rest_still_go(capsys):
    github = _GitHub(**{"DELETE /repos/o/r/pulls/comments/1":
                        GitHubError("DELETE failed (403)", status=403),
                        f"GET {_REVIEW}": _STILL_THERE})

    assert _removal(github) is False

    assert ("DELETE", "/repos/o/r/pulls/comments/2") in github.sent(), (
        "one refusal must not strand the comments after it")
    assert "comment 1" in capsys.readouterr().err


def test_a_body_the_caller_already_emptied_is_not_written_again(capsys):
    """🔴 A body already emptied takes NO edit (measured on 2026-10-22) — a second `PUT ""` answers 422 "Could not edit a
    review with a missing body." — and that 422 stopped the removal before its first DELETE. A caller whose own write
    emptied it (`block._move`) says so, and the call is the deletes and the read alone; the read still decides."""
    github = _GitHub(**{f"GET {_REVIEW}": _GONE})

    assert C.remove_review(_TARGET, 9, [1, 2], token="t", request=github, emptied=True) is True

    assert github.sent() == [("DELETE", "/repos/o/r/pulls/comments/1"),
                             ("DELETE", "/repos/o/r/pulls/comments/2"),
                             ("GET", _REVIEW)], "no PUT: the body is not written again"

    standing = _GitHub(**{f"GET {_REVIEW}": _STILL_THERE})
    assert C.remove_review(_TARGET, 9, [1, 2], token="t", request=standing, emptied=True) is False
    assert "review 9 on o/r#7 still stands" in capsys.readouterr().err

    nothing = _GitHub()
    assert C.remove_review(_TARGET, 9, [], token="t", request=nothing, emptied=True) is False
    assert nothing.sent() == [] and "no comment was named" in capsys.readouterr().err


def test_an_empty_comment_list_is_refused_before_anything_is_sent(capsys):
    """🔴 `False` MUST MEAN THE BLOCK WAS LEFT AS IT WAS. A caller that passes `[]` for a
    review that does have comments would otherwise get its body erased by the `PUT` while
    every comment stands, and an answer of `False` for a page it had just changed."""
    github = _GitHub()

    assert _removal(github, comment_ids=()) is False

    assert github.sent() == [], "not a PUT, not a read: nothing may leave this function"
    assert "no comment was named" in capsys.readouterr().err


# --- deleting one comment ----------------------------------------------------------

def test_a_comment_already_deleted_is_not_an_error():
    gone = _GitHub(**{"DELETE /repos/o/r/pulls/comments/5":
                      GitHubError("DELETE failed (404)", status=404)})

    assert C.delete_review_comment(_TARGET, 5, token="t", request=gone) is None
    assert gone.sent() == [("DELETE", "/repos/o/r/pulls/comments/5")], (
        "a REVIEW comment lives under /pulls/comments/, not /issues/comments/")


@pytest.mark.parametrize("status", [403, 422, 500])
def test_any_other_refusal_of_a_comment_delete_reaches_the_caller(status):
    refused = _GitHub(**{"DELETE /repos/o/r/pulls/comments/5":
                         GitHubError(f"DELETE failed ({status})", status=status)})

    with pytest.raises(GitHubError):
        C.delete_review_comment(_TARGET, 5, token="t", request=refused)


# --- editing a block's body --------------------------------------------------------

def test_a_review_body_is_rewritten_in_place():
    github = _GitHub()

    assert C.update_review_body(_TARGET, 9, "the new heading", token="t",
                                request=github) is None

    assert github.calls == [("PUT", _REVIEW, {"body": "the new heading"})]


def test_a_refused_body_edit_reaches_the_caller():
    """NOT ABSORBED HERE, `edit_comment`'s reason: what a lost edit costs is the caller's
    to decide — a round with no block to edit falls back to posting one."""
    refused = _GitHub(**{f"PUT {_REVIEW}": GitHubError("PUT failed (403)", status=403)})

    with pytest.raises(GitHubError):
        C.update_review_body(_TARGET, 9, "x", token="t", request=refused)


# --- minimizing --------------------------------------------------------------------

#: `minimizeComment` as GitHub answered it for a comment and for a review
#: (trial-log.json, T3).
_MINIMIZED = {"data": {"minimizeComment": {"minimizedComment": {
    "isMinimized": True, "minimizedReason": "resolved"}}}}


class _Graphql:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def __call__(self, method, path, *, token=None, body=None):
        self.calls.append((method, path, body))
        if isinstance(self.answer, Exception):
            raise self.answer
        return 200, self.answer


def test_a_comment_is_minimized_as_resolved():
    github = _Graphql(_MINIMIZED)

    assert C.minimize(_TARGET, "PRRC_x", token="t", request=github) is True

    (method, path, body), = github.calls
    assert (method, path) == ("POST", "/graphql")
    assert "minimizeComment" in body["query"]
    assert body["variables"] == {"id": "PRRC_x", "classifier": "RESOLVED"}


def test_the_classifier_is_the_callers():
    github = _Graphql(_MINIMIZED)

    assert C.minimize(_TARGET, "PRR_x", classifier="OUTDATED", token="t", request=github)

    assert github.calls[0][2]["variables"]["classifier"] == "OUTDATED"


@pytest.mark.parametrize("answer, said", [
    # A GraphQL refusal is an HTTP 200 carrying `errors` (`addressed._graphql`).
    ({"errors": [{"type": "FORBIDDEN", "message": "Resource not accessible by integration"}],
      "data": {"minimizeComment": None}}, "Resource not accessible by integration"),
    # And a 200 with no `errors` that did not minimize anything is a refusal too: the
    # status is not what is believed, the comment's own `isMinimized` is.
    ({"data": {"minimizeComment": {"minimizedComment": None}}}, "did not minimize"),
    ({"data": {"minimizeComment": {"minimizedComment": {"isMinimized": False}}}},
     "did not minimize"),
    (GitHubError("POST /graphql failed (502)", status=502), "502"),
    (TimeoutError("timed out"), "TimeoutError"),
])
def test_a_refused_minimize_is_false_and_journalled(answer, said, capsys):
    assert C.minimize(_TARGET, "PRRC_x", token="t", request=_Graphql(answer)) is False

    journal = capsys.readouterr().err
    assert journal.count("\n") == 1, "ONE journal line, not none and not a stack"
    assert "minimizeComment" in journal and "PRRC_x" in journal and "o/r#7" in journal
    assert said in journal


def test_a_bug_in_the_call_is_not_folded_into_a_refused_minimize():
    """THE FLOOR UNDER THE TEST ABOVE: only GitHub's refusal and the wire's failure are
    absorbed (`github.ABSORBED_EXCEPTIONS`); this code's own mistake is raised as itself."""
    with pytest.raises(TypeError):
        C.minimize(_TARGET, "PRRC_x", token="t", request=_Graphql(TypeError("bad stub")))


# --- posting one: what a later round needs to edit or minimize it ------------------

#: `POST .../reviews` as GitHub answered it (trial-log.json, "S1 create"), trimmed to
#: the fields this code reads.
_POSTED = {"id": 5589601147, "node_id": "PRR_kwDOTjheGM8AAAABTSqLew", "state": "COMMENTED"}
_ONE_COMMENT = [{"path": "a.py", "line": 4, "side": "RIGHT", "body": "x"}]


def _post(answer):
    return C.post_inline_review(_TARGET, token="t", commit_id="abc123",
                                comments=_ONE_COMMENT, body="heading",
                                request=lambda *a, **k: (200, answer))


def test_post_inline_review_returns_the_review_and_its_node_id():
    """THE NODE ID IS WHAT `minimize` TAKES and the REST id is what `update_review_body`
    takes; a review's GraphQL id is not derivable from its number, so the post is the
    one moment both are in hand."""
    assert _post(_POSTED) == (5589601147, "PRR_kwDOTjheGM8AAAABTSqLew")


def test_a_post_that_names_no_node_id_is_a_review_with_no_node_id_and_not_an_empty_string():
    assert _post({"id": 5589601147}) == (5589601147, None)


@pytest.mark.parametrize("answer", [{}, {"state": "COMMENTED"}, {"items": []}])
def test_a_post_that_names_no_review_is_none(answer):
    """GitHub took a call and named nothing: there is no review to edit or minimize, and
    the caller reads the page (`_record_inline_ids` does) rather than a guessed id."""
    assert _post(answer) is None
