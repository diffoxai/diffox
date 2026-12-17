# tests/service/test_inline_review.py
"""Posting the findings as one review, and not posting the same one twice.

🔴 ONE CALL, ONE 422. `POST /pulls/{n}/reviews` carries every inline comment together and
refuses the BATCH if any comment names a line the diff does not contain — which is why
`comment/placement` decides placement first and why this module never invents a line.

AND IT MUST NOT COST THE SUMMARY. The summary comment is posted BEFORE this, so a failure
here loses the inline copy and nothing else; the delivery is already past the point where
it could be safely retried.
"""
from __future__ import annotations

import pytest

from diffox.service import comment as C
from diffox.service.identity import ReviewTarget

_TARGET = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12,
                       head_sha="abc123", base_ref="main")


def _row(cid, body):
    return {"id": cid, "body": body}


def test_the_fingerprints_already_commented_are_read_back():
    """The dedupe key is the marker the inline body ends with, so a re-review of the same
    finding is recognised however the model reworded it — which is the whole reason the
    marker is a fingerprint and not a hash of the text."""
    def request(method, path, **kw):
        assert method == "GET" and "/pulls/12/comments" in path, path
        return 200, {"items": [
            _row(1, "something <!-- diffox:f=abcdef123456 -->"),
            _row(2, "a human talking about the weather"),
            _row(3, "another <!-- diffox:f=999999000000 -->")]}

    got = C.existing_inline(_TARGET, token="t", request=request)

    assert got == {"abcdef123456": C.Standing(1, None),
                   "999999000000": C.Standing(3, None)}


def test_a_strangers_comment_carrying_our_marker_is_NOT_ours_when_our_identity_is_known():
    """The marker is public — it is in every inline comment we post — so a participant
    with comment permission can paste one onto a diff line. Read as "already on screen",
    the finding would leave the diff and the findings section and its row would hang on
    the stranger's comment. `existing_comment` checks the author."""
    ours = {"id": 320895844}
    def request(method, path, **kw):
        return 200, {"items": [
            {"id": 1, "body": "x <!-- diffox:f=abcdef123456 -->", "user": {"id": 999}},
            {"id": 2, "body": "y <!-- diffox:f=999999000000 -->", "user": ours},
            {"id": 3, "body": "z <!-- diffox:f=111111000000 -->"}]}

    got = C.existing_inline(_TARGET, token="t", request=request, bot_id=320895844)
    assert got == {"999999000000": C.Standing(2, None)}
    # positive control: with no identity to check against, the listing reads as before
    got = C.existing_inline(_TARGET, token="t", request=request)
    assert set(got) == {"abcdef123456", "999999000000", "111111000000"}


def _anchored(cid, body, line=12):
    """A row as the listing returns one whose comment GitHub can still place."""
    return {"id": cid, "body": body, "line": line, "original_line": line}


def _outdated(cid, body, original_line=89):
    """And one whose anchor a later push took.

    THE SHAPE IS FROM A REAL ARTIFACT rather than from an idea of the schema: review comment
    `r3986169553`, posted against `5bac8b3` at line 89 and read back fifty-five minutes
    later with no current line at all, because the commit in between rewrote that line.
    An outcome collector, since retired, read the same endpoint and built `comment_lines`
    out of the same field pair.
    """
    return {"id": cid, "body": body, "line": None, "original_line": original_line}


def test_a_comment_whose_ANCHOR_WAS_DROPPED_is_marked_stale():
    """The ```suggestion``` block goes on rendering as a "Suggested change" diff after the
    button is gone — it is markdown — so this listing is the only thing that can tell a
    standing comment from a standing button.

    THE LIVE ROW IN THE SAME LISTING IS THE POSITIVE CONTROL. Without it a predicate that
    answered `True` to everything, and so reposted every finding on every round, passes.
    """
    def request(method, path, **kw):
        assert method == "GET" and "/pulls/12/comments" in path, path
        return 200, {"items": [
            _outdated(1, "anchor gone <!-- diffox:f=aaaaaaaaaaaa -->"),
            _anchored(2, "still placed <!-- diffox:f=bbbbbbbbbbbb -->")]}

    got = C.existing_inline(_TARGET, token="t", request=request)

    assert got["aaaaaaaaaaaa"] == C.Standing(1, True)
    assert got["bbbbbbbbbbbb"] == C.Standing(2, False)


def test_a_row_that_CANNOT_ANSWER_is_recorded_as_UNKNOWN_and_not_as_live():
    """`not row.get("line")` is what `collect_outcomes` asked of these same rows, and it is
    the wrong question here: that answer LABELLED a row, this one authorises a write. A
    listing that carries no `line` key would read as entirely stale under it and repost
    every standing comment — the flood that gets this bot muted.

    🔴 AND `False` IS THE OTHER WRONG ANSWER, which is what this shipped as until the
    reviewer caught it on this pull request. `False` says the listing placed the comment;
    an absent key says nothing at all, and writing the missing measurement down as a value
    is what leaves a listing that stopped carrying `line` reading as entirely live —
    nothing restored, silently, with no journal line to say so. `is None`, not falsiness:
    an assertion that only asked `not ...stale` passes on both.
    """
    def request(method, path, **kw):
        return 200, {"items": [
            {"id": 7, "body": "no coordinates <!-- diffox:f=cccccccccccc -->"},
            {"id": 8, "body": "never anchored <!-- diffox:f=dddddddddddd -->",
             "line": None, "original_line": None},
            # ONE KEY EACH, because a fixture that drops BOTH passes on `and` as happily
            # as on `or` — the guard's two limbs need a row that exercises one at a time.
            {"id": 10, "body": "half a row <!-- diffox:f=ffff11111111 -->", "line": 12},
            {"id": 11, "body": "other half <!-- diffox:f=ffff22222222 -->",
             "original_line": 12},
            _anchored(9, "placed <!-- diffox:f=eeee00000000 -->")]}

    got = C.existing_inline(_TARGET, token="t", request=request)

    assert got["cccccccccccc"].stale is None
    assert got["dddddddddddd"].stale is None
    assert got["ffff11111111"].stale is None
    assert got["ffff22222222"].stale is None
    # THE POSITIVE CONTROL: a row that CAN answer still says so, or "always None" passes.
    assert got["eeee00000000"].stale is False


def test_the_LIVE_comment_wins_a_shared_marker():
    """A restored button puts two comments under one fingerprint, and this listing returns
    them oldest first — so `setdefault` kept the DEAD one, `_record_inline_ids` hung the
    finding's row on a comment nobody can react to, and every 👍/👎 on the live one went
    unharvested. THE ORDER IS THE TEST: the stale row comes first.
    """
    def request(method, path, **kw):
        return 200, {"items": [
            _outdated(11, "the dead one <!-- diffox:f=eeeeeeeeeeee -->"),
            _anchored(12, "the live one <!-- diffox:f=eeeeeeeeeeee -->")]}

    got = C.existing_inline(_TARGET, token="t", request=request)

    assert got == {"eeeeeeeeeeee": C.Standing(12, False)}


def test_among_two_stale_comments_the_FIRST_still_wins():
    """The floor under the rank: equal states keep the row already there. Two comments the
    listing answered the same way make the same claim, so there is nothing to choose
    between them — and without this, "the last one wins" would satisfy the ordering test
    above exactly as well as `_STANDING_RANK` does.
    """
    def request(method, path, **kw):
        return 200, {"items": [
            _outdated(21, "first <!-- diffox:f=ffffffffffff -->"),
            _outdated(22, "second <!-- diffox:f=ffffffffffff -->")]}

    got = C.existing_inline(_TARGET, token="t", request=request)

    assert got == {"ffffffffffff": C.Standing(21, True)}


def test_the_RANK_decides_a_shared_marker_IN_EITHER_ORDER():
    """live beats stale beats unknown, and the listing's paging order changes nothing.

    🔴 BOTH ORDERINGS OF EVERY PAIR, and that is the test the reviewer asked for after a
    one-sided fixture let a one-sided rule through. Written as
    `found.stale is True and standing.stale is False` the rule handled `[stale, live]` and
    left the other five orderings on the coin-flip it was written to stop — `[unknown,
    live]` kept the unknown row, so `_record_inline_ids` hung the finding on a comment
    nobody can react to, which is the exact loss the paragraph above it promises to
    prevent.
    """
    def listing(*rows):
        def request(method, path, **kw):
            return 200, {"items": list(rows)}
        return C.existing_inline(_TARGET, token="t", request=request)["aaaabbbbcccc"]

    m = "<!-- diffox:f=aaaabbbbcccc -->"

    def dead(cid):
        return _outdated(cid, f"dead {m}")

    def live(cid):
        return _anchored(cid, f"live {m}")

    def mute(cid):
        return {"id": cid, "body": f"cannot say {m}"}

    assert listing(dead(31), live(32)) == C.Standing(32, False)
    assert listing(live(31), dead(32)) == C.Standing(31, False)
    assert listing(mute(31), live(32)) == C.Standing(32, False)
    assert listing(live(31), mute(32)) == C.Standing(31, False)
    assert listing(mute(31), dead(32)) == C.Standing(32, True)
    assert listing(dead(31), mute(32)) == C.Standing(31, True)


def test_a_review_is_posted_as_a_COMMENT_and_never_as_a_verdict():
    """`event: COMMENT`. `APPROVE` and `REQUEST_CHANGES` are verdicts on the pull request
    itself, and `CLAUDE.md` is explicit that the reviewer bot must never gate a merge —
    precision measures agreement with a human, not correctness."""
    seen = {}

    def request(method, path, **kw):
        seen.update(method=method, path=path, body=kw.get("body"))
        return 200, {"id": 555, "node_id": "PRR_kwDOTjheGM8AAAABRxAa7Q"}

    got = C.post_inline_review(
        _TARGET, token="t", commit_id="abc123",
        comments=[{"path": "a.py", "line": 4, "side": "RIGHT", "body": "x"}],
        request=request)

    # `(id, node_id)`, not the id alone: the node id is what a later round minimizes it by.
    assert got == (555, "PRR_kwDOTjheGM8AAAABRxAa7Q")
    assert seen["method"] == "POST" and seen["path"].endswith("/pulls/12/reviews")
    assert seen["body"]["event"] == "COMMENT"
    assert seen["body"]["commit_id"] == "abc123", (
        "without the sha GitHub anchors to whatever the head is NOW, which is not what "
        "was reviewed")


def test_no_comments_means_no_call():
    """An empty review is a notification with nothing in it. GitHub would accept it and
    the reader would get a second entry in the timeline saying nothing."""
    def request(*a, **kw):
        raise AssertionError("a review was posted with no comments")

    assert C.post_inline_review(_TARGET, token="t", commit_id="abc123", comments=[],
                                request=request) is None


def test_a_refused_review_is_raised_with_what_was_sent():
    """The batch is all-or-nothing, so the message has to name the size of what was lost
    — a 422 with no count reads as one bad comment when it may be twenty."""
    def request(*a, **kw):
        from diffox.service.github import GitHubError
        raise GitHubError("422 unprocessable", status=422)

    with pytest.raises(C.InlineReviewNotPosted) as exc:
        C.post_inline_review(_TARGET, token="t", commit_id="abc123",
                             comments=[{"path": "a.py", "line": 4, "body": "x"}],
                             request=request)

    assert "1" in str(exc.value)


@pytest.mark.parametrize("lost", [
    TimeoutError("timed out"),
    ConnectionResetError(54, "Connection reset by peer"),
    __import__("http.client").client.RemoteDisconnected("Remote end closed connection"),
    __import__("http.client").client.IncompleteRead(b"{", 512),
])
def test_a_LOST_CONNECTION_is_a_review_not_posted_and_not_a_stranger_to_the_caller(lost):
    """🔴 THE ONE POST-PUBLISH CALL THAT COULD STILL TAKE THE DELIVERY DOWN. `github.request`
    turns a status or an unreachable host into `GitHubError`, and lets what happens AFTER
    the request was sent — a read that times out, a reset, an answer cut short — out as
    it is (`urlopen` wraps the send and not `getresponse()`). This function caught
    `GitHubError` alone, the handler catches `InlineReviewNotPosted` alone, and this is
    the slowest endpoint the review calls: so a timeout here escaped a review whose
    summary was already on the pull request and already charged.

    BY ITS CLASS, NEVER ITS TEXT: a socket error's message can name a host or a proxy."""
    def request(*a, **kw):
        raise lost

    with pytest.raises(C.InlineReviewNotPosted) as exc:
        C.post_inline_review(_TARGET, token="t", commit_id="abc123",
                             comments=[{"path": "a.py", "line": 4, "body": "x"},
                                       {"path": "a.py", "line": 9, "body": "y"}],
                             request=request)

    said = str(exc.value)
    assert "2 inline comment(s)" in said and type(lost).__name__ in said
    assert str(lost) not in said, "the socket's own words were quoted into the journal"


def test_a_BUG_in_the_call_is_not_folded_into_a_refused_batch():
    """THE FLOOR UNDER THE TEST ABOVE. Catching everything would pass it too, and would
    file this code's own mistakes — a `TypeError` from a stub that takes the wrong
    arguments, an `AssertionError` from a test's tripwire — as "GitHub refused the
    batch". `github.ABSORBED_EXCEPTIONS` is the wire's half and only that half is caught."""
    def request(*a, **kw):
        raise TypeError("request() got an unexpected keyword argument 'body'")

    with pytest.raises(TypeError):
        C.post_inline_review(_TARGET, token="t", commit_id="abc123",
                             comments=[{"path": "a.py", "line": 4, "body": "x"}],
                             request=request)


# --- the review's own body ---------------------------------------------------------

def test_a_review_carries_a_BODY_so_its_block_is_not_headless():
    """🔴 OUR OUTPUT READ AS TWO ORPHANED PIECES. The summary is a TIMELINE comment and
    the findings are a REVIEW, and GitHub orders the timeline by time — so anything posted
    in the ~100 seconds between them slides in between. On this repository another review
    bot's comment does, every time, and the second block arrived with no heading at all: a bare
    "diffox reviewed" above a list of diff comments.

    A review accepts a `body`, and that body renders as the block's own opening line with
    the inline comments grouped under it. Nothing can slide inside a review.

    THE TIMELINE COMMENT STAYS WHERE IT IS, and that is deliberate rather than timid:
    `existing_comment` scans timeline comments for the marker and this head's sha to
    refuse a second post, and `thumbs` reads reactions from `/issues/comments/{id}`.
    Moving the summary into the review body would take both with it — the duplicate guard
    and a shipped signal loop — for a change whose whole purpose is how one block LOOKS.
    """
    seen = {}

    def request(method, path, *, token=None, body=None):
        seen.update(body or {})
        return 200, {"id": 7}

    C.post_inline_review(_TARGET, token="t", commit_id="abc123",
                       comments=[{"path": "a.py", "line": 1, "body": "x"}],
                       body="2 minör · 1 dosyada", request=request)
    assert seen["body"] == "2 minör · 1 dosyada"


def test_a_review_with_no_body_still_posts():
    """Positive control, and the shape every caller had until now: `body` is optional to
    GitHub and must stay optional here, or a caller that has nothing to say posts
    nothing at all."""
    seen = {}

    def request(method, path, *, token=None, body=None):
        seen.update(body or {})
        return 200, {"id": 7}

    C.post_inline_review(_TARGET, token="t", commit_id="abc123",
                       comments=[{"path": "a.py", "line": 1, "body": "x"}],
                       request=request)
    assert "body" not in seen
