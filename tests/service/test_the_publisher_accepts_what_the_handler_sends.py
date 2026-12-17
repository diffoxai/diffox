# tests/service/test_the_publisher_accepts_what_the_handler_sends.py
"""The handler's call and the publisher's signature, checked against each other.

🔴 THE PRODUCTION OUTAGE OF 2026-08-29. `handler` published with
`post(..., inline_placed=placed_ids)`; `comment.post_review` never grew that parameter.
`render` had it — the value was threaded all the way to the renderer and the middle link
was skipped — so every hosted review after the deploy RAN, was paid for, and died with
`TypeError: post_review() got an unexpected keyword argument 'inline_placed'` at the
moment of publishing. The delivery returned to `pending`, ran again, died again, and the
third attempt hit the already-paid guard. Nothing was ever posted and the commit status
sat at "reviewing…" for half an hour.

WHY THE SUITE WAS GREEN. `tests/service/test_handler.py` injects `post=lambda *a, **k: …`
— a fake that accepts ANY keyword. So the test that asserts the handler passes
`inline_placed` was green against a publisher that could not receive it: a fixture that
agrees with the code and with nothing else, which CLAUDE.md names and which mutation
testing cannot catch.

WHAT THIS FILE DOES INSTEAD is bind the handler's ACTUAL keyword set against the REAL
signature. It is deliberately not another end-to-end run: the defect is a contract
between two functions, and that is what is asserted.
"""
from __future__ import annotations

import inspect

from diffox.service import handler
from diffox.service.comment import post_review, summary_markdown

#: EVERY KEYWORD `_review_in` PUBLISHES WITH, MAINTAINED BY HAND — and the test below is
#: what keeps that honest. An earlier version of this comment claimed the list was "read
#: from the source", which it is not; the SECOND test reads the source and compares, so a
#: handler that starts publishing a seventh keyword fails there rather than leaving this
#: file quietly stale. That is not theory: `edit_id` was added on 2026-08-30 and the
#: comparison went red the same minute.
_PUBLISH_KWARGS = ("token", "report", "diagnostics", "lang", "diagram",
                   "inline_placed", "edit_id", "fallback_id", "mention", "settings_url",
                   "titles", "previous", "details_url", "change", "touch",
                   "carried", "first_round", "changed_under",
                   # THE REDRAWN COMMENT'S STYLE (`handler._page_for`, spec 2026-11-02), `None` outside its switch, and
                   # what it lists as fixed (`handler._fixed_rows`, R4), and as closed by hand (`handler._closed_rows`),
                   # this round's own findings among them (`handler._closed_again`).
                   "page", "fixed", "closed", "closed_again", "inline_on_file")


def test_the_publisher_accepts_every_keyword_the_handler_sends():
    parameters = inspect.signature(post_review).parameters
    missing = [name for name in _PUBLISH_KWARGS if name not in parameters]
    assert not missing, (
        f"handler publishes with {missing} and post_review does not take them; every "
        f"hosted review would raise TypeError at the moment of publishing")


def test_the_keyword_list_is_the_one_the_handler_really_uses():
    """Positive control, and the half that keeps the list above honest.

    Without it, a handler that started passing a seventh keyword would leave this file
    green while production raised — the same drift, one file over. The handler's source
    is the authority, so it is read.
    """
    source = inspect.getsource(handler._review_in)
    # THE SUMMARY'S KEYWORDS ARE ONE DICT AND THE CALL ADDS ITS TRANSPORT'S (one-review-block, Task 5): the same
    # `published` is rendered into the review block's body by `summary_markdown`, so the set is the dict's keys and
    # the call's own, and `**published` itself is not a keyword.
    sent = _keywords(source, "published = dict(") | _keywords(source, "posted = post(") - {"**published"}
    assert sent == set(_PUBLISH_KWARGS), sent
    rendered = inspect.signature(summary_markdown).parameters
    assert not [k for k in _keywords(source, "published = dict(") if k not in rendered], (
        "the block's body is rendered from the same keywords, and `summary_markdown` must take every one")


def _keywords(source: str, opener: str) -> set:
    """The keyword names of the one call in `source` that opens with `opener`."""
    # AFTER the opening paren, not from the assignment: slicing from `posted = post(`
    # puts `posted` itself in the keyword set, which is the parser agreeing with nothing.
    assert source.count(opener) == 1, f"{opener!r} is not one call in the handler's source"
    published = source[source.index(opener) + len(opener):]
    # 🔴 THE CALL'S CLOSING PAREN IS FOUND BY MATCHING, NOT BY ITS INDENTATION. This read
    # `published.index("\n    )")` — the paren at exactly one level of nesting — and the
    # day `post` moved inside the `try` that settles the bill, the slice ran past the end
    # of the call and swept the rest of the function into the keyword set. The depth is
    # not a fact about the call; the parens are.
    depth, cut = 1, None
    for i, ch in enumerate(published):
        depth += (ch == "(") - (ch == ")")
        if depth == 0:
            cut = i
            break
    assert cut is not None, f"the call {opener!r} is not closed in the handler's source"
    published = published[:cut]
    return {line.split("=")[0].strip().rstrip(",") for line in published.splitlines()
            if ("=" in line or line.strip().startswith("**")) and not line.strip().startswith("#")}


def test_a_real_publish_call_with_the_handler_s_keywords_reaches_github():
    """And the signature is not only inspected — it is CALLED.

    An inspection passes on a function that takes `**kwargs` and ignores them; this
    catches that, and it is what would have failed on the outage commit.
    """
    from diffox.service.identity import ReviewTarget

    seen = {}

    def request(method, path, *, token=None, body=None):
        seen["body"] = body["body"]
        return 201, {"id": 4242}

    got = post_review(
        ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc1234"),
        token="t", report={}, diagnostics=[], lang="en", diagram=None,
        inline_placed={0}, edit_id=None, request=request)
    assert got == 4242
    assert seen["body"]


def test_the_placed_ids_actually_change_the_body():
    """🔴 AND THE VALUE IS USED, NOT SWALLOWED. A parameter added to make a TypeError go
    away — accepted and dropped — is the same outage with a green suite: the summary would
    list findings that are already sitting on their own diff hunks."""
    from diffox.service.identity import ReviewTarget

    bodies = {}

    def _post(placed):
        def request(method, path, *, token=None, body=None):
            bodies["none" if placed is None else "placed"] = body["body"]
            return 201, {"id": 1}

        post_review(
            ReviewTarget(installation_id=7, repo="a/b", pr=1, head_sha="abc1234"),
            token="t", report=_REPORT, diagnostics=[_DIAG], lang="en", diagram=None,
            inline_placed=placed, request=request)

    _post(None)
    # THE POSITION OF THE DIAGNOSTIC, not its short id: the fingerprint is not unique
    # within a review (`handler._inline_comments`), so the set that says what went inline
    # names positions. The key above is chosen by `is None` rather than by truthiness,
    # because "nobody asked" and "an empty set" are two different states and this fixture
    # must not be able to file one under the other.
    _post({0})
    assert bodies["none"] != bodies["placed"]


_DIAG = {
    "message": "a claim\n\n<!-- diffox:f=9fbe35aa77bc -->",
    "severity": "ERROR",
    "location": {"path": "src/a.py", "range": {"start": {"line": 10}}},
    "code": {"value": "Logic & Correctness"},
}
_REPORT = {"funnel": {"published": 1, "after_corridor": 1, "lens_yields": {"Bugs": 1}},
           "models": {"finder": "gemini-3.7-flash"}, "coverage": {}}


def test_the_round_actually_chooses_the_form_of_the_body():
    """AND `first_round` IS USED, NOT SWALLOWED — the argument of the placed ids above, for the keyword that
    decides where the change line stands. A clean review with a line to show draws it OPEN on a first round and in
    the closed fold on a later one and on a round nobody could count; a keyword accepted and dropped would draw
    every hosted round open, which is the page before 2026-10-13 with a green suite.

    AND A CALLER THAT DOES NOT SAY IS AN UNKNOWN ROUND, NOT A FIRST ONE: this function's callers are hosted
    reviews, which have rounds, so the default folds (`render`'s own default is the CLI's, and is a first round).
    """
    from diffox.service.identity import ReviewTarget

    change = {"type": "feature", "text": "Adds a configurable limit on the number of anonymous devices."}

    def _post(**said):
        bodies = []

        def request(method, path, *, token=None, body=None):
            bodies.append(body["body"])
            return 201, {"id": 1}

        post_review(
            ReviewTarget(installation_id=7, repo="a/b", pr=1, head_sha="abc1234"),
            token="t", report={}, diagnostics=[], lang="en", diagram=None, change=change, request=request, **said)
        (body,) = bodies
        return body

    first, later, unknown, unsaid = (_post(first_round=True), _post(first_round=False), _post(first_round=None),
                                     _post())
    assert change["text"] in first and "<details>" not in first, "a clean first review: the line stands open"
    for body in (later, unknown, unsaid):
        fold = body.index("<details>")
        assert fold < body.index(change["text"]) < body.index("</details>", fold), "the line, inside the closed fold"
    assert later == unknown == unsaid
    assert inspect.signature(post_review).parameters["first_round"].default is None


def test_a_finding_somebody_closed_by_hand_reaches_the_page_s_closed_fold_through_the_publisher():
    """`closed_again` IS USED, NOT SWALLOWED, on both roads to the page: the summary comment (`post_review`) and the body
    the review block would carry (`summary_markdown`). The control is the same publish without it."""
    from diffox.comment.page import CLOSED_MARK, Page
    from diffox.service.identity import ReviewTarget

    target = ReviewTarget(installation_id=7, repo="a/b", pr=1, head_sha="abc1234")
    said = dict(report={}, diagnostics=[_DIAG], lang="en", diagram=None, inline_placed={0}, first_round=False,
                page=Page(root="https://diffox.example"))

    def _post(**more):
        bodies = []

        def request(method, path, *, token=None, body=None):
            bodies.append(body["body"])
            return 201, {"id": 1}

        post_review(target, token="t", request=request, **said, **more)
        (body,) = bodies
        return body

    plain, folded = _post(), _post(closed_again={0: 777})
    assert CLOSED_MARK not in plain and "#discussion_r777" not in plain, "positive control: open, no fold"
    assert CLOSED_MARK in folded and "#discussion_r777" in folded[folded.index(CLOSED_MARK):]
    assert summary_markdown(target, **said, closed_again={0: 777}) == folded


def test_a_later_round_written_into_the_living_comment_carries_the_fold():
    """THE TRANSPORT A LATER ROUND REALLY TAKES. The test above posts a NEW comment; a later round is a rewrite of
    the pull request's one summary (`edit_id`, a PATCH of that comment). The body that goes into it is the later
    round's: the line inside the closed fold. The control is the same edit said to be a first round."""
    from diffox.service.identity import ReviewTarget

    change = {"type": "feature", "text": "Adds a configurable limit on the number of anonymous devices."}
    sent: list = []

    def request(method, path, *, token=None, body=None):
        sent.append((method, path, body["body"]))
        return 200, {"id": 4242}

    def _edit(first_round):
        got = post_review(
            ReviewTarget(installation_id=7, repo="a/b", pr=1, head_sha="abc1234"),
            token="t", report={}, diagnostics=[], lang="en", diagram=None, change=change, request=request,
            edit_id=4242, first_round=first_round)
        assert got == 4242
        method, path, body = sent[-1]
        assert method == "PATCH" and path.endswith("/issues/comments/4242"), "positive control: an edit in place"
        return body

    later, first = _edit(False), _edit(True)
    fold = later.index("<details>")
    assert fold < later.index(change["text"]) < later.index("</details>", fold)
    assert change["text"] in first and "<details>" not in first
