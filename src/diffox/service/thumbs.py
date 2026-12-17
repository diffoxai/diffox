"""The scan that answers the question the review comment asks.

🔴 IT EXISTS BECAUSE GITHUB HAS NO REACTION EVENT. Every other signal this service
collects arrives as a webhook: a push, a comment, an installation. A reaction sends
nothing — there is no `reaction` event for an App to subscribe to — so the only way to
learn that somebody clicked 👍 is to go and ask, and the only moment to ask is later.
That makes this the same shape as `reconcile`: a periodic pull of state GitHub will not
push, run by a systemd timer rather than from inside the worker.

WHAT IT IS NOT. It is not the verdict loop. The verdict commands are retired — a marker
typed in a thread is recorded by the front door and not acted on (`webhook.py` says so) —
and a reaction is never minted into an `Outcome` (`learn/reaction` says why). This scan
writes two integers onto the row, and on the second reading the moment it read them.

ONE REQUEST PER COMMENT PER READING, and no batch endpoint exists — GitHub exposes
reactions per comment. So every slice is bounded and a comment is asked about AT MOST
TWICE: once at the first tick after it exists (the columns go from NULL to integers and
the partial index stops returning the row), and once more after its pull request closes
(`reaction_reread_at`). The second reading was absent on purpose until a measurement said
it was worth it: a scan that re-read every comment forever would spend its whole budget on
comments nobody is looking at. Measured 2026-09-21: a third of the human thumbs on this repository's own comments
arrived after the first tick and were never read. The second pass is the fix this
paragraph named before there was a number — its own window, keyed on the close, and not a
wider filter on the first.

🔴 A FAILED READ LEAVES THE ROW ALONE. `learn.reaction.thumbs` returns `None` counts for
an unreadable listing and `records.record_reaction` REFUSES them, so a rate limit leaves the
row awaiting a reaction rather than recording that nobody reacted. The distinction is the
whole reason the columns are nullable. (A 404 is the one exception, below: a comment that is
gone has nothing more to say.)

A COMMENT A MOVING REVIEW BLOCK DELETED IS ASKED NOTHING MORE, and a re-post's counts are
not the finding's alone (one-review-block, spec R1). The round that deletes an inline
comment reads it first and keeps that reading on the finding's rows, stamped as read for
the last time (`records.retire_comment`), so neither finding pass lists it again; a re-post
takes the rows over (`records.repost`), and the writers below add what it carries from the
comment it replaced to every reading of it. The queries and the writers are `records`'.
What this module adds is the one case the move cannot cover: the reading it keeps is
committed with the review, after the DELETE, so a process that dies in between leaves a
row naming a comment that is gone. A 404 on a FINDING's comment is therefore final — the
row keeps what it holds and is asked nothing more (`records.record_finding_gone`). And the
same for the SUMMARY's issue comment: a round that publishes into a review block deletes the
summary comment earlier rounds wrote into (`handler._off_the_page`, which settles their rows
itself), and a 404 on one is final for the same reason (`records.record_review_gone`).
"""
from __future__ import annotations

import argparse
import sys
from typing import Any, Optional

from diffox.learn.reaction import count_contents, thumbs
from diffox.service import records
from diffox.service.github import GitHubError, RateLimited

#: IMPORTED, NOT DECLARED. The number bounds a QUERY, so it lives beside the query in
#: `records` — see `records.REVIEW_SLICE` for the policy and `records.FINDING_SLICE` for
#: what it is derived from. A copy here is what let the findings default drift to 200
#: while this file said 300.
SLICE = records.REVIEW_SLICE


#: The two resources a comment id can belong to. THEY ARE NOT INTERCHANGEABLE and the
#: column names cannot say so: `reviews.comment_id` is an ISSUE comment,
#: `findings.comment_id` is a PULL REVIEW comment. Separate id spaces — an id handed to
#: the other's path answers 404, which this module turns into "unreadable", forever, on
#: every row, with nothing in the record able to say why.
_ISSUE = "issues/comments"
_PULL = "pulls/comments"

#: What `read_finding_or_gone` and `_read_summary` answer for a comment GitHub says is not there (404): asked
#: nothing more (`records.record_finding_gone`, `records.record_review_gone`). Not `None`, which is a read that failed
#: and is asked again.
GONE = object()


def _read(repo: str, comment_id: int, resource: str, *, token: str,
          request=None, gone=None) -> "dict | None":
    """`{"up": int, "down": int}` for one comment, or None when it could not be read.

    🔴 `resource` IS A PATH SEGMENT AND NOT A FLAG, deliberately. A boolean here would be
    a place where the wrong pairing is one typo away and both branches type-check; a path
    that travels with the id makes each caller name the resource it is asking about, and
    the two public readers below are the only two names that exist.
    """
    if request is None:  # pragma: no cover - exercised through the injected fake
        from diffox.service.github import request as request

    owner, _, name = repo.partition("/")
    try:
        _status, body = request(
            "GET", f"/repos/{owner}/{name}/{resource}/{comment_id}/reactions"
            f"?per_page=100",
            token=token,
        )
    except (RateLimited, GitHubError) as exc:
        # NOT RE-RAISED, and not silent either: the caller counts it. One unreadable
        # comment must not stop the scan reaching the next review, and `github.request`
        # never sleeps — a wait here would be a wait inside a timer unit.
        #
        # `gone` IS WHAT A 404 ANSWERS WHEN THE CALLER HAS A WORD FOR IT (`read_finding_or_gone`, `_read_summary`),
        # and only then: `read_one` and `read_one_finding` keep `None` for it.
        if gone is not None and not isinstance(exc, RateLimited) and exc.status == 404:
            return gone
        return None
    # `request` wraps a JSON list as `{"items": [...]}`; anything else is a shape this
    # function does not know how to read, which is not the same as an empty listing.
    listing = body.get("items") if isinstance(body, dict) else None
    counted = count_contents(listing)
    if counted is None:
        return None
    return thumbs(counted)


def read_one(repo: str, comment_id: int, *, token: str, request=None) -> "dict | None":
    """The SUMMARY comment's reactions. `comment.post_review` posts to
    `/issues/{pr}/comments`, so they live under `/issues/comments/{id}/reactions`."""
    return _read(repo, comment_id, _ISSUE, token=token, request=request)


def read_one_finding(repo: str, comment_id: int, *, token: str,
                     request=None) -> "dict | None":
    """ONE FINDING's reactions. `comment.post_inline_review` posts a review whose
    comments live under `/pulls/comments/{id}/reactions` — a different resource from the
    one above, and the reason neither reader takes a flag."""
    return _read(repo, comment_id, _PULL, token=token, request=request)


def read_finding_or_gone(repo: str, comment_id: int, *, token: str, request=None) -> "dict | object | None":
    """`read_one_finding`, with a 404 answered `GONE` — for the two finding passes, which stop asking (ruling 3 of
    one-review-block's Task 5, `records.record_finding_gone`), and for a moving review block, which retires a comment
    already gone on what the record holds and keeps one whose read FAILED (`block.publish`). `read_one_finding` keeps
    `None` for it: its callers judge a finding by its row when GitHub does not answer, and a 404 is one more way of
    not answering."""
    return _read(repo, comment_id, _PULL, token=token, request=request, gone=GONE)


def _read_summary(repo: str, comment_id: int, *, token: str, request=None) -> "dict | object | None":
    """`read_one`, with a 404 answered `GONE`, for the summary's two passes (`records.record_review_gone`)."""
    return _read(repo, comment_id, _ISSUE, token=token, request=request, gone=GONE)


def scan(conn: Any, *, token_for, request=None, limit: int = SLICE) -> dict:
    """Ask about every review awaiting a reaction. Returns what happened, by count.

    `token_for(repo)` mints the installation token — passed in because minting is the
    caller's business and this module must be testable without one.

    THE RETURN IS A RECORD, not a log line. `read` and `unreadable` are different
    outcomes and a scan that reported only a total could not tell a quiet hour from a
    throttled one.
    """
    return _drain(conn, records.reviews_awaiting_reaction(conn, limit=limit),
                  _read_summary, records.record_reaction, token_for=token_for, request=request,
                  gone=records.record_review_gone)


def _drain(conn: Any, pending, read, write, *, token_for, request, gone=None) -> dict:
    """Ask about every `(key, repo, comment_id)` in `pending` with `read`, and `write` what
    came back. Returns what happened, by count.

    ONE LOOP FOR THE FOUR PASSES, AND EACH CALLER STILL NAMES ALL THREE PARTS. The
    passes differ in their query, their endpoint and their writer — `scan_findings` says
    why those must never be a flag on one function — and they were the same loop four
    times over, which is the duplication `CLAUDE.md` calls the defect. The query, the
    reader and the writer arrive together from the caller, so no pass can be handed a
    neighbour's endpoint by a default.

    `gone` IS THE WRITER FOR A COMMENT `read` ANSWERED `GONE` (all four passes since one-review-block's Task 5),
    counted under its own key: "asked nothing more" is neither a reading nor a read that failed. A pass without one
    has no such key and no such answer.

    🔴 EVERY WRITER IS HANDED THE COMMENT IT READ (`comment_id`), and writes only while the row still names it. The
    queue is listed once, at the start of one long transaction, and a review block's move can commit before a row is
    reached: it deletes the listed comment and points the row at the re-post. Written by key alone, the old comment's
    404 stamped the re-post read for the last time, and its counts landed on the re-post's row twice over
    (one-review-block, the final review's I1). Such a row answers False and is counted `not_written`.
    """
    counts = {"considered": len(pending), "read": 0, "unreadable": 0, "no_token": 0,
              "not_written": 0, **({"gone": 0} if gone is not None else {})}
    for key, repo, comment_id in pending:
        token: Optional[str] = token_for(repo)
        if not token:
            # An installation removed since the review ran. Counted rather than skipped
            # silently: it is the difference between "nobody reacted" and "we are no
            # longer allowed to ask".
            counts["no_token"] += 1
            continue
        found = read(repo, comment_id, token=token, request=request)
        if found is GONE:
            if gone(conn, key, comment_id=comment_id):
                counts["gone"] += 1
            else:
                counts["not_written"] += 1
            continue
        if found is None or found["up"] is None:
            counts["unreadable"] += 1
            continue
        # A READING IS COUNTED WHEN IT IS WRITTEN, not when GitHub answered. The writers say
        # whether a row took it — a row deleted since it was listed, or one a concurrent run
        # stamped first, answers False — and `not_written` is what keeps "read" from
        # reporting a reading the record never holds.
        if write(conn, key, comment_id=comment_id, up=found["up"], down=found["down"]):
            counts["read"] += 1
        else:
            counts["not_written"] += 1
    return counts



#: Also imported; `records.FINDING_SLICE` carries the derivation.
FINDING_SLICE = records.FINDING_SLICE


def scan_findings(conn: Any, *, token_for, request=None,
                  limit: int = FINDING_SLICE) -> dict:
    """Ask about every FINDING awaiting a reaction. Returns what happened, by count.

    THE SAME SHAPE AS `scan` AND A DIFFERENT QUERY, DIFFERENT ENDPOINT, DIFFERENT WRITER —
    which is why it is a second function and not a parameter on the first. A gate and the
    value it selects must search the same set: a findings scan reading
    `reviews_awaiting_reaction` would hand ISSUE comment ids to the PULL endpoint and
    record 404 on every row, forever, as "unreadable".

    WHAT IT BUYS. A thumb on the summary says "this review was worth reading"; a thumb
    here says "THIS FINDING was right", and only the second can be joined to a lens, a
    severity or a confidence. Signal is this project's measured bottleneck — about
    thirteen published findings to each typed verdict in production — and a reaction is
    the only cheap signal that scales with the number of findings rather than with the
    reader's willingness to write a sentence.

    A FAILED READ LEAVES THE ROW ALONE, for `scan`'s reason: the columns are nullable so a
    rate limit leaves the finding AWAITING a reaction rather than recording that nobody
    reacted.
    """
    return _drain(conn, records.findings_awaiting_reaction(conn, limit=limit),
                  read_finding_or_gone, records.record_finding_reaction,
                  token_for=token_for, request=request, gone=records.record_finding_gone)


def scan_second_reading(conn: Any, *, token_for, request=None, limit: int = SLICE,
                        pending: "list | None" = None) -> dict:
    """Ask once more about every review read once whose pull request has since closed.

    The same comment, the same endpoint and a different writer: the counts overwrite the
    first reading's and the row is stamped, so it is asked at most twice in its life. A
    failed read leaves the stamp NULL, for `scan`'s reason — the row keeps its chance.

    `pending` IS THE QUEUE AS IT STOOD BEFORE THIS RUN'S FIRST READINGS, when the caller
    has it — see `main` for why the order is the whole point. Without it the queue is
    asked now, which is right for a caller that runs no first pass.
    """
    if pending is None:
        pending = records.reviews_awaiting_second_reading(conn, limit=limit)
    return _drain(conn, pending, _read_summary, records.record_second_reading,
                  token_for=token_for, request=request, gone=records.record_review_gone)


def scan_findings_second_reading(conn: Any, *, token_for, request=None,
                                 limit: int = FINDING_SLICE,
                                 pending: "list | None" = None) -> dict:
    """`scan_second_reading` one level down: the PULL endpoint, `scan_findings`' reason."""
    if pending is None:
        pending = records.findings_awaiting_second_reading(conn, limit=limit)
    return _drain(conn, pending, read_finding_or_gone, records.record_finding_second_reading,
                  token_for=token_for, request=request, gone=records.record_finding_gone)


def main(argv=None) -> int:
    """`diffox-thumbs`: the timer's entry point.

    🔴 THIS FUNCTION SHIPPED TO PRODUCTION WITH THREE ARGUMENT ERRORS AND ITS ONLY
    DEFENCE WAS `# pragma: no cover - the entry point, exercised by hand`. Nobody
    exercised it. The first run on the box died on `TokenCache.__init__() missing 1
    required positional argument: 'settings'`, and two more were queued behind it:
    `connect` takes `Settings` too, and the cache's method is `get`, which answers an
    `InstallationToken` rather than a string. A pragma is a CLAIM about who runs a line;
    this one was not true, and the test below is what replaces it.
    """
    ap = argparse.ArgumentParser(
        prog="diffox-thumbs",
        description="Read the 👍/👎 on the review comments and the inline finding "
                    "comments this service posted.",
    )
    ap.add_argument("--limit", type=int, default=SLICE,
                    help=f"how many reviews to ask about (default {SLICE})")
    ap.add_argument("--finding-limit", type=int, default=FINDING_SLICE,
                    help=f"how many findings to ask about (default {FINDING_SLICE})")
    args = ap.parse_args(argv)

    from diffox.service.appjwt import TokenCache, TokenExchangeFailed
    from diffox.service.db import connect
    from diffox.service.github import request as gh_request
    from diffox.service.settings import load

    settings = load()
    cache = TokenCache(settings)
    with connect(settings) as conn:
        def token_for(repo: str):
            row = conn.execute(
                "SELECT installation_id FROM reviews WHERE repo = %s "
                "ORDER BY created_at DESC LIMIT 1", (repo,)).fetchone()
            if row is None:
                return None
            try:
                return cache.get(row[0]).token
            except (GitHubError, RateLimited, TokenExchangeFailed):
                # `scan` COUNTS THIS AND COULD NOT REACH IT. Its `no_token` branch is
                # written for "an installation removed since the review ran" — and a
                # `token_for` that raises instead of answering `None` made that branch
                # unreachable while killing the whole scan, in a unit whose own file says
                # it exits 0 when GitHub refuses. The gate and the value it selects have
                # to search the same set.
                return None

        # 🔴 THE SECOND READING'S QUEUE IS TAKEN BEFORE THE FIRST READING RUNS. A comment the
        # first pass reads in this very run is "read once" the moment it is written, and on
        # a pull request that has already closed the queue would hand it straight on: two
        # requests seconds apart, the one second chance spent before any late vote could
        # arrive. Asked first, the queue
        # cannot see this run's first readings; they become eligible at the next tick.
        closed_pending = records.reviews_awaiting_second_reading(conn, limit=args.limit)
        closed_finding_pending = records.findings_awaiting_second_reading(
            conn, limit=args.finding_limit)

        counts = scan(conn, token_for=token_for, request=gh_request, limit=args.limit)
        # 🔴 BOTH HALVES, ONE TIMER, AND THE SECOND MAY NOT BE SKIPPED WHEN THE FIRST
        # FINDS NOTHING. A quiet hour for summaries says nothing about findings: the two
        # queries read different tables and drain at different rates.
        finding_counts = scan_findings(conn, token_for=token_for, request=gh_request,
                                       limit=args.finding_limit)
        # THE SECOND READING, each with its own slice — a busy hour of new comments must not
        # starve the closes.
        closed_counts = scan_second_reading(conn, token_for=token_for, request=gh_request,
                                            pending=closed_pending)
        closed_finding_counts = scan_findings_second_reading(
            conn, token_for=token_for, request=gh_request, pending=closed_finding_pending)
        conn.commit()
    # NAMED, because two records of the same shape on one line are two records nobody can
    # tell apart. `reviews=` and `findings=` is what makes the journal readable a month
    # later, when the only question is which half went quiet.
    print("reviews " + " ".join(f"{k}={v}" for k, v in counts.items()), file=sys.stderr)
    print("findings " + " ".join(f"{k}={v}" for k, v in finding_counts.items()),
          file=sys.stderr)
    print("reviews-at-close " + " ".join(f"{k}={v}" for k, v in closed_counts.items()),
          file=sys.stderr)
    print("findings-at-close " + " ".join(f"{k}={v}" for k, v in closed_finding_counts.items()),
          file=sys.stderr)
    return 0
