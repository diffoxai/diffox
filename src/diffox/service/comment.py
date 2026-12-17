"""Posting the review comment from a worker, with an installation token.

THE THIRD SIDE OF A TRIANGLE THAT ALREADY EXISTED. `diffox.comment.render` turns the
review's artifacts into markdown; `service.github.request` speaks to the API with a
bearer token; `service.appjwt.TokenCache` produces the one an installation is entitled
to. None of them knew about the others. This module is the join, and it is deliberately
thin — everything hard is in the three pieces it calls.

WHY NOT THE OLD CI SCRIPT. A script in an Actions workflow posted too, until it retired: it read
`GITHUB_TOKEN`, `GITHUB_REPOSITORY` and `PR_NUMBER` out of the ENVIRONMENT, which is what
an Actions job has and what a worker does not. A worker holds a `ReviewTarget` and a
token it minted seconds ago for one installation. Same render, two transports, and the
transport was the half that differed — which is the seam the renderer was moved out on.

🔴 WHAT THIS DOES NOT DO: decide whether to post. The freshness check (`pulls.moved`) and
the daily cap live outside, because a caller that already knows the head moved should not
spend a request to be told again — and because a POST that happened is not undoable, so
the decision belongs where the record of it is written.
"""
from __future__ import annotations

import sys
import time
from typing import NamedTuple, Optional

from diffox.comment import MARKER, render
from diffox.comment import page as _page
from diffox.comment.page import Page
from diffox.comment.badges import is_blocking, is_suggestion
from diffox.comment.summary import PENDING_MARKER, head_sha_of, read_since, settings_held, upgrade_of
from diffox.service.github import GitHubError
from diffox.service.identity import ReviewTarget


class CommentNotPosted(RuntimeError):
    """GitHub accepted the request and the answer named no comment.

    Distinct from `github.GitHubError` for `TokenExchangeFailed`'s reason: "the call
    failed" is worth retrying and "the call succeeded and gave us nothing to record" is
    a different problem. It matters here because a worker must record the comment ID —
    the old CI script exited 0 on every failure it could have, which in a hosted
    worker reads as "the comment was written" when nothing was.
    """


def post_review(
    target: ReviewTarget,
    *,
    token: str,
    report: dict,
    diagnostics: Optional[list] = None,
    touch: Optional[dict] = None,
    diagram: Optional[dict] = None,
    lang: Optional[str],
    inline_placed: Optional[set] = None,
    edit_id: Optional[int] = None,
    fallback_id: Optional[int] = None,
    mention: Optional[str] = None,
    settings_url: Optional[str] = None,
    titles: Optional[dict] = None,
    previous: Optional[dict] = None,
    request=None,
    details_url: Optional[str] = None,
    change: Optional[dict] = None,
    carried: Optional[list] = None,
    first_round: Optional[bool] = None,
    changed_under: Optional[int] = None,
    page: Optional[Page] = None,
    fixed: Optional[list] = None,
    closed: Optional[list] = None,
    closed_again: Optional[dict] = None,
    inline_on_file: Optional[set] = None,
) -> int:
    """Render the review and post it as one comment. Returns the comment id.

    🔴 `inline_placed` WAS MISSING AND IT TOOK PRODUCTION DOWN. `render` has taken it
    since inline comments shipped, and `handler` has passed it since the same commit —
    this function, the link between them, was never widened. Every hosted review after
    the 2026-08-29 deploy RAN, was paid for, and died here with `TypeError:
    post_review() got an unexpected keyword argument`. The delivery returned to
    `pending`, ran again, died again, and the third attempt hit the already-paid guard:
    nothing was ever posted and the commit status sat at "reviewing…" for half an hour.

    The suite was green because `test_handler.py` injects
    `post=lambda *a, **k`, a fake that accepts any keyword — so the test asserting the
    handler PASSES this parameter never touched the signature that had to RECEIVE it.
    `test_the_publisher_accepts_what_the_handler_sends.py` is what
    replaces that fixture'"'"'s word.

    THE ID IS RETURNED AND NOT LOGGED, because the caller has a row to put it in and a
    log line does not survive the process. Design §6.4: "worker dönüş kodunu değil,
    yorumun gerçekten postalandığını doğrular" — the exit code of a poster is not
    evidence that a comment exists, and this returns the only thing that is.

    `lang` HAS NO DEFAULT, DELIBERATELY. It is `Optional[str]` because an installation
    that has chosen nothing passes `None` and means it — but the ARGUMENT is required,
    so a caller cannot omit it. Every path into this function comes from a hosted review,
    and a hosted review always knows which installation it is for; the CLI renders
    through `render` directly. A default here would let tomorrow's caller fall back to
    the worker's own environment without saying so, which is the defect this signature
    was changed to fix — English findings under Turkish headings, and no error anywhere.
    A client must refuse to serve what it cannot know rather than accept it on trust.

    `inline_on_file` IS THE SUBSET OF `inline_placed` WHOSE THREAD STANDS ON ITS FILE (`handler._inline_comments`): a
    finding on a line no hunk prints, or with no line at all. Its row links to the file on the Files tab and not to a
    line that tab does not draw.

    `change` is the settled change line (`comment/change_line.settle`), `None` for a review that shows none.
    `carried` is the earlier findings still open (`addressed.judge`), `None` when that could not be told; the table
    lists them beside this round's. `changed_under` is how many earlier findings this head changed the lines of
    (`handler._changed_under`), `None` when that could not be told, for the line under the table.
    `first_round` is the handler's resolved round (`comment/change_line.this_round`). Its default is `None`, an
    unknown round, which folds the line and puts the picture after the findings rather than both open under the
    verdict: unlike `render`'s, whose callers have no rounds, every caller of this function is a hosted review
    that does, and one that does not say is not drawn open on trust.
    """
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    body = summary_markdown(
        target, report=report, diagnostics=diagnostics, touch=touch, diagram=diagram, lang=lang,
        inline_placed=inline_placed, mention=mention, settings_url=settings_url, titles=titles, previous=previous,
        details_url=details_url, change=change, carried=carried,
        first_round=first_round, changed_under=changed_under, page=page, fixed=fixed, closed=closed,
        closed_again=closed_again, inline_on_file=inline_on_file)
    owner, name = target.split()
    # 🔴 ONE RENDER, UP TO THREE TRANSPORTS, IN ORDER. `edit_id` is where the result belongs — the
    # pull request's living summary, or on a first round the placeholder this review posted.
    # `fallback_id` is that placeholder when `edit_id` is the living summary: a write the living
    # comment refuses lands in the comment this round already has on the page, which is the page
    # every round left before there was a living summary. A new comment is the last resort, for
    # the reason below. The same id named twice is tried once.
    for where in (edit_id, fallback_id if fallback_id != edit_id else None):
        if where is None:
            continue
        try:
            request("PATCH", f"/repos/{owner}/{name}/issues/comments/{where}",
                    token=token, body={"body": body})
            return where
        except Exception as exc:  # noqa: BLE001 - see below; the review outranks the id
            # 🔴 AND THIS FALLS THROUGH TO A POST RATHER THAN RAISING. `edit_id` names a
            # comment that existed a minute ago and can be gone — deleted by a
            # maintainer, or by anything else that touches a thread — and a PATCH to a
            # deleted comment is a 404.
            #
            # Raising here would abandon the WHOLE review: the delivery returns to
            # `pending`, the retry finds the same recorded id, tries the same dead PATCH,
            # and the third attempt hits the already-paid guard. Nothing is ever
            # published — which is exactly the outage this repository lived through on
            # 2026-08-29, arriving a second time through a feature added to make the
            # surface friendlier.
            #
            # A second comment is noise; a review nobody ever sees is the product not
            # working.
            print(f"diffox: could not edit comment {where}, trying the next place "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)
    status, payload = request(
        "POST",
        f"/repos/{owner}/{name}/issues/{target.pr}/comments",
        token=token,
        body={"body": body},
    )
    comment_id = payload.get("id")
    # `type(...) is int` AND NOT `isinstance`, because `bool` is a subclass of `int` in
    # Python: a JSON `true` would otherwise be stored as comment id 1 and every later
    # attempt to resolve that comment would find somebody else's. `identity.target_of`
    # excludes `bool` for the same reason and this module did not, which is the same
    # rule applied twice and learned once.
    if type(comment_id) is not int:
        raise CommentNotPosted(
            f"{target.repo}#{target.pr} answered {status} without a comment id; a review "
            "whose comment cannot be named is one nothing can later resolve to a finding"
        )
    return comment_id


def summary_markdown(
    target: ReviewTarget,
    *,
    report: dict,
    diagnostics: Optional[list] = None,
    touch: Optional[dict] = None,
    diagram: Optional[dict] = None,
    lang: Optional[str],
    inline_placed: Optional[set] = None,
    mention: Optional[str] = None,
    settings_url: Optional[str] = None,
    titles: Optional[dict] = None,
    previous: Optional[dict] = None,
    details_url: Optional[str] = None,
    change: Optional[dict] = None,
    carried: Optional[list] = None,
    first_round: Optional[bool] = None,
    changed_under: Optional[int] = None,
    changed: Optional[list] = None,
    page: Optional[Page] = None,
    fixed: Optional[list] = None,
    closed: Optional[list] = None,
    closed_again: Optional[dict] = None,
    inline_on_file: Optional[set] = None,
) -> str:
    """The review's summary as `post_review` posts it, and nothing sent: ONE RENDER FOR BOTH SURFACES. The summary
    comment is one; the body of the pull request's review block is the other (`service/block`, one-review-block B1),
    and the same arguments must draw the same text on both. Every argument is `post_review`'s, which says what each
    is — but `changed`, the findings whose lines this round changed (`summary.render`): only the block's body draws
    them (B1 item 4), so `post_review` does not take it and the summary comment is drawn as it always was."""
    # THE REDRAWN COMMENT (`settings.comment_v2`, spec 2026-11-02): `page` is its style, `fixed` the findings the
    # round's check called fixed (R4), `closed` the ones somebody closed by hand that it did not, `closed_again` the
    # positions of this round's findings somebody had closed by hand (`handler._closed_again`). `changed` is the block's
    # and is not drawn: this page has no block.
    if page is not None:
        return _page.render(
            report, len(diagnostics or []), root=page.root, lang=lang, diagnostics=diagnostics or [],
            repo=target.repo, sha=target.head_sha, touch=touch, diagram=diagram, inline_placed=inline_placed,
            mention=mention, pr=target.pr, titles=titles, previous=previous, details_url=details_url,
            change=change, carried=carried, first_round=first_round,
            changed_under=changed_under, fixed=fixed, closed=closed, closed_again=closed_again,
            inline_on_file=inline_on_file)
    return render(
        report,
        n_comments=len(diagnostics or []),
        diagnostics=diagnostics or [],
        repo=target.repo,
        sha=target.head_sha,
        touch=touch,
        diagram=diagram,
        lang=lang,
        inline_placed=inline_placed,
        mention=mention,
        settings_url=settings_url,
        pr=target.pr,
        titles=titles,
        previous=previous,
        details_url=details_url,
        change=change,
        carried=carried,
        first_round=first_round,
        changed_under=changed_under,
        changed=changed,
        inline_on_file=inline_on_file,
    )


def post_pending(target: ReviewTarget, *, token: str, lang: "str | None",
                 # 🔴 REQUIRED, NO DEFAULT, and that is the whole fix. A default here
                 # is the language defect again: `engine_env` took `lang=None`,
                 # `handler` passed a field `Settings` does not have, and every
                 # review came out in the wrong language with nothing reporting an
                 # error. A caller that forgets this now fails at the call.
                 # `None` is still a VALUE — "this installation chose nothing" —
                 # and has to be passed on purpose.
                 request=None, page: Optional[Page] = None) -> int:
    """Say we are working, before anything that takes a minute. Returns the comment id.

    🔴 THE SURFACE WAS SILENT FOR THE WHOLE REVIEW. `_label_pending` writes a commit
    status, which a reader sees only by opening the Checks tab — so the comment thread
    said nothing for the whole review, and silence there reads as "the bot is not
    installed" rather than as "the bot is working". Every mature competitor posts an
    acknowledgement from the first second.

    THIS COMMENT IS EDITED INTO THE RESULT, not replaced by it — ON A FIRST ROUND. From the
    second round on the result goes into the pull request's one summary and this comment is
    removed (`handler._standing_summary`, `retire_placeholder`). One id from the first
    second keeps the thread at one comment per review, and it is the id the thumb loop
    already knows how to ask about.

    THE BODY CARRIES `PENDING_MARKER` AND NEVER `MARKER` — see that constant for what
    happens if the two are confusable: the worker declines the review it just announced.
    """
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    from diffox.comment.summary import pending_body  # noqa: PLC0415

    owner, name = target.split()
    status, payload = request(
        "POST",
        f"/repos/{owner}/{name}/issues/{target.pr}/comments",
        token=token,
        # THE REDRAWN COMMENT'S FIRST SECOND (`page`, spec 2026-11-02 R1): the fox looking around and the commit, and
        # nothing else — the comment the pull request keeps for its whole life starts here.
        body={"body": (_pending_page(target, lang, page) if page is not None else
                       pending_body(lang=lang, sha=target.head_sha,
                                    files=target.changed_files,
                                    additions=target.additions,
                                    deletions=target.deletions))},
    )
    comment_id = payload.get("id") if isinstance(payload, dict) else None
    # `type(...) is int`, for `post_review`'s reason: `bool` is a subclass of `int`, so a
    # JSON `true` would be stored as comment id 1 and every later edit would rewrite
    # somebody else's comment.
    if type(comment_id) is not int:
        raise CommentNotPosted(
            f"{target.repo}#{target.pr} answered {status} without a comment id for the "
            "placeholder; a comment that cannot be named cannot be edited into a review"
        )
    return comment_id


def _pending_page(target: ReviewTarget, lang: "str | None", page: Page) -> str:
    return _page.pending(lang=lang, root=page.root)


#: The two reactions this service leaves on a pull request, and no other: 👀 while a
#: review runs, 👍 when one finished with nothing to say. Other review bots do exactly
#: this, and it is the one signal that reaches a reader who never opens the thread.
REACTIONS = ("eyes", "+1")


def react(target: ReviewTarget, content: str, *, token: str, request=None) -> Optional[int]:
    """Leave `content` on the pull request itself. Returns the reaction id, or `None`.

    RAISES NOTHING THAT A REVIEW COULD PAY FOR: a reaction is the smallest thing on the
    surface, and the two places it is asked for sit in front of the post and after it.
    `None` is "not left", whatever the reason, and the reason goes to the journal.

    A REACTION EVENT DOES NOT EXIST in GitHub's webhook catalogue (`thumbs` has to poll
    for the same reason), so there is no loop to guard against here.
    """
    if content not in REACTIONS:
        raise ValueError(f"{content!r} is not a reaction this service leaves; one of "
                         f"{', '.join(REACTIONS)}")
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415
    owner, name = target.split()
    try:
        _status, payload = request(
            "POST", f"/repos/{owner}/{name}/issues/{target.pr}/reactions",
            token=token, body={"content": content})
    except (GitHubError, OSError) as exc:
        print(f"diffox: no {content} reaction on {target.repo}#{target.pr} — {exc}",
              file=sys.stderr)
        return None
    reaction_id = payload.get("id") if isinstance(payload, dict) else None
    return reaction_id if type(reaction_id) is int else None


def react_to_comment(target: ReviewTarget, comment_id: int, content: str, *,
                     review_comment: bool, token: str, request=None) -> Optional[int]:
    """Leave `content` on ONE comment — the one that asked, rather than on the pull
    request. `react`'s contract otherwise: the id, or `None` and a journal line, and
    nothing raised that a review could pay for.

    TWO ENDPOINTS FOR ONE GESTURE, because GitHub keeps a thread reply
    (`pull_request_review_comment`, under `/pulls/comments/`) and a conversation comment
    (`issue_comment`, under `/issues/comments/`) in two tables. `review_comment` HAS NO
    DEFAULT on purpose: every caller knows which event delivered the comment, and the
    wrong table answers 404 — which this function absorbs into a journal line, so a
    defaulted guess would go missing rather than fail. Never inferred from the id.
    """
    if content not in REACTIONS:
        raise ValueError(f"{content!r} is not a reaction this service leaves; one of "
                         f"{', '.join(REACTIONS)}")
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415
    owner, name = target.split()
    # NO `int()` HERE, and that is this function's contract rather than a preference:
    # it promises nothing raised that a review could pay for, and `int()` raises
    # `TypeError`/`ValueError` — neither of which the `except` below catches — straight
    # past it. The signature says `int` and both callers hold to it.
    table = "pulls/comments" if review_comment else "issues/comments"
    try:
        _status, payload = request(
            "POST", f"/repos/{owner}/{name}/{table}/{comment_id}/reactions",
            token=token, body={"content": content})
    except (GitHubError, OSError) as exc:
        print(f"diffox: no {content} reaction on comment {comment_id} of {target.repo}#{target.pr}"
              f" — {exc}", file=sys.stderr)
        return None
    reaction_id = payload.get("id") if isinstance(payload, dict) else None
    return reaction_id if type(reaction_id) is int else None


def unreact(target: ReviewTarget, reaction_id: int, *, token: str, request=None) -> bool:
    """Take a reaction this service left back off. `False` and a journal line if not."""
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415
    owner, name = target.split()
    try:
        request("DELETE",
                f"/repos/{owner}/{name}/issues/{target.pr}/reactions/{int(reaction_id)}",
                token=token)
    except (GitHubError, OSError) as exc:
        print(f"diffox: reaction {reaction_id} left on {target.repo}#{target.pr} — {exc}",
              file=sys.stderr)
        return False
    return True


def notice_marker(kind: str) -> str:
    """How a refusal notice finds itself again. Invisible when rendered, and distinct
    from `MARKER` and `PENDING_MARKER` in both directions — see the latter for why a
    marker that contained the summary's would make the worker decline its own review."""
    return f"<!-- diffox:notice:{kind} -->"


#: One page of a comment listing, asked for and tested against as ONE value in every
#: scan below: a size changed in the query and not in the stop condition ends a scan a
#: page early and reads the rest of the pull request as absent.
_PAGE = 100


_NOTICE_PAGES = 3


def post_notice(target: ReviewTarget, *, token: str, kind: str, body: str,
                request=None) -> Optional[int]:
    """Say why a review was refused, ONCE per pull request per kind. Returns the id of
    the notice — the one posted, or the one already there. `None` is "could not confirm
    it is there": a thread the scan could not finish, or a found row GitHub gave no
    integer id (never observed). A strict caller treats both as not said, which errs
    towards a loud failure and never towards a quiet one.

    A paused pull request stays paused on every push and a capped installation stays
    capped all day; a notice posted on each delivery would be the flood `CLAUDE.md` says
    gets a tool muted. So the thread is read for the marker first, and a kind already
    said is not said again — its id comes back, which used to be a `None` that the
    cap-notice job could not tell from "could not scan".

    GITHUB'S REFUSAL (`GitHubError`, `OSError`) PROPAGATES. It used to be caught here
    and returned as `None`, which made "already said" and "could not say" one value —
    fine for the callers that run after a settled delivery, and exactly the silent
    success the cap-notice job must not have. `handler._say_why` is where the two
    callers part: it absorbs for the settled ones and lets the cap job hear it.
    """
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415
    marker = notice_marker(kind)
    owner, name = target.split()
    rows: list = []
    for page in range(1, _NOTICE_PAGES + 1):
        _status, payload = request(
            "GET",
            f"/repos/{owner}/{name}/issues/{target.pr}/comments"
            f"?per_page={_PAGE}&page={page}",
            token=token,
        )
        # 🔴 A LISTING WITH NO LIST IS "COULD NOT TELL", NOT "NOT THERE" — the truncated
        # scan's answer below, and for its reason: the direction that posts is the one
        # that floods. It read `or []`, ended the scan and posted the notice again.
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            print(f"diffox: {target.repo}#{target.pr} comment listing carried no list; "
                  f"not posting the {kind} notice rather than repeating it", file=sys.stderr)
            return None
        rows = payload["items"]
        if not rows:
            break
        found = next((r for r in rows
                      if isinstance(r, dict) and marker in (r.get("body") or "")), None)
        if found is not None:
            print(f"diffox: {target.repo}#{target.pr} already carries the {kind} "
                  f"notice", file=sys.stderr)
            existing = found.get("id")
            return existing if type(existing) is int else None
    else:
        if len(rows) >= _PAGE:
            # THE SCAN RAN OUT OF PAGES WITH THE LAST ONE FULL: the marker may sit on
            # a page nobody read. "Could not tell" is not "not there", and the
            # direction that posts is the one that floods — so nothing is posted.
            print(f"diffox: {target.repo}#{target.pr} has more comments than the "
                  f"{kind} notice scan reads; not posting rather than repeating",
                  file=sys.stderr)
            return None
    _status, payload = request(
        "POST", f"/repos/{owner}/{name}/issues/{target.pr}/comments",
        token=token, body={"body": f"{body}\n\n{marker}"})
    comment_id = payload.get("id") if isinstance(payload, dict) else None
    return comment_id if type(comment_id) is int else None


def post_hello(target: ReviewTarget, *, token: str, lang: "str | None", product: str,
               console_url: str, request=None) -> int:
    """The one comment a pending installation's first pull request gets: installed, not
    started, and the reviews run on the account's own Anthropic key, added at the same address (`p.hello_key`). Returns the
    comment id.

    ONCE PER INSTALLATION AND NOT PER PULL REQUEST — the caller (`handler._greet`) owns
    that rule through `installations.greeted_at`; this function only posts. Short, for
    `pending_body`'s reason, and it carries no marker: nothing edits it later.
    """
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415
    from diffox.comment.i18n import for_tenant, t  # noqa: PLC0415
    owner, name = target.split()
    status, payload = request(
        "POST",
        f"/repos/{owner}/{name}/issues/{target.pr}/comments",
        token=token,
        body={"body": t("p.hello_key", for_tenant(lang), product=product, url=console_url)},
    )
    comment_id = payload.get("id") if isinstance(payload, dict) else None
    if type(comment_id) is not int:
        raise CommentNotPosted(
            f"{target.repo}#{target.pr} answered {status} without a comment id for the "
            "greeting"
        )
    return comment_id


def rewrite_comment(target: ReviewTarget, comment_id: int, transform, *, token: str, request=None) -> bool:
    """Write `transform(body, sha)` over issue comment `comment_id` — `body` what it carries NOW, read straight before
    the write, and `sha` the commit its summary is stamped for (`head_sha_of`, `None` for none). `True` when the
    comment carries the answer (written, or already equal); `False` when `transform` answered `None`, which is the
    caller's "nothing for this body". RAISES what the read or the write raised: the redrawn comment's head
    (`page.searching_over` and its siblings, spec 2026-11-02) is said where a banner was, and the caller decides what
    a refusal costs, as `block.put_banner`'s callers do."""
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    owner, name = target.split()
    _status, row = request("GET", f"/repos/{owner}/{name}/issues/comments/{int(comment_id)}", token=token)
    body = row.get("body") if isinstance(row, dict) else None
    if not isinstance(body, str):
        raise GitHubError(f"{target.repo}#{target.pr}: comment {comment_id} answered no body")
    wanted = transform(body, head_sha_of(body))
    if wanted is None:
        return False
    if wanted != body:
        edit_comment(target, comment_id, wanted, token=token, request=request)
    return True


def edit_comment(target: ReviewTarget, comment_id: int, body: str, *, token: str,
                 request=None) -> None:
    """Rewrite one issue comment. Raises what GitHub said.

    NOT SWALLOWED HERE, because what a lost edit costs is the CALLER's to decide: on the
    publish path it means falling back to posting the summary as a new comment, and on
    the abandoned paths it means a placeholder left saying a review is still running.
    Those are different answers and this function does not know which one it is serving.
    """
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    owner, name = target.split()
    request(
        "PATCH",
        f"/repos/{owner}/{name}/issues/comments/{comment_id}",
        token=token,
        body={"body": body},
    )


class Living(NamedTuple):
    """The pull request's summary comment, read and confirmed, and whether this review may write into it."""

    id: int
    #: `True` for a commit's OWN review that found the review a command bought of the SAME commit
    #: already standing there: it writes no summary (`supersede_summaries` used to fold it instead).
    stand_down: bool


def living_summary(target: ReviewTarget, comment_id: Optional[int], *, token: str,
                   bot_id: Optional[int], upgrade: Optional[str] = None,
                   request=None) -> Optional[Living]:
    """Confirm `comment_id` is this pull request's summary by READING it, or answer `None`.

    THE RECORD NAMES IT AND THE PAGE CONFIRMS IT (`records.living_comment`). A comment a maintainer
    deleted, one that is not ours by author id (`_written_by`'s reason: the markers are public), one
    already folded, a placeholder, a failure note — none of these is a summary to write into, and
    `None` sends the caller to the placeholder it posted, which is the page every round left before
    this existed. `bot_id` of `None` asks nothing: there is no author to compare the answer with.

    AND THE SAME READ DECIDES WHO STANDS. The stamps say which commit and which review of it the
    comment holds now, including what another review wrote seconds ago in a transaction this one
    cannot see. Only one pairing does not write: this commit's own review, over the one a command
    bought of this same commit.

    A READ THAT DOES NOT ANSWER IS `None` — refused, rate-limited, timed out mid-body, anything: this runs on the path of a paid review, and `github.request` wraps only what `urlopen` itself raises."""
    if comment_id is None or bot_id is None:
        return None
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415
    from diffox.comment.summary import SUPERSEDED_MARKER  # noqa: PLC0415

    owner, name = target.split()
    try:
        _status, row = request("GET", f"/repos/{owner}/{name}/issues/comments/{int(comment_id)}",
                               token=token)
    except Exception as exc:  # noqa: BLE001 - a read that is optional never costs a paid review
        print(f"diffox: {target.repo}#{target.pr}: the summary comment {comment_id} could not be "
              f"read ({type(exc).__name__}: {exc}); this round keeps its own comment", file=sys.stderr)
        return None
    if not isinstance(row, dict) or not _written_by(row, bot_id) or row["id"] != int(comment_id):
        return None
    body = row.get("body") or ""
    if not is_ours(body) or is_pending(body) or SUPERSEDED_MARKER in body:
        return None
    commanded_here = (bool(target.head_sha) and head_sha_of(body) == target.head_sha
                      and upgrade_of(body) is not None)
    return Living(int(comment_id), stand_down=upgrade is None and commanded_here)


class LivingBlock(NamedTuple):
    """The pull request's review block, read back from GitHub: the review whose body is the summary and whose
    comments are the findings."""

    #: The review's number — what `update_review_body` and `remove_review` take over REST.
    id: int
    #: Its node id — what `minimize` takes over GraphQL, and which is not derivable from `id`.
    node_id: str
    #: The commit the summary is stamped with, or `None` for a block whose body lost its stamp
    #: (`head_sha_of`'s third state: not "another commit"). What to do with that is the caller's.
    sha: Optional[str]
    #: The inline comments under it, as GitHub lists them.
    comment_ids: list
    #: Which review of that commit the summary is (`upgrade_of`): `None` for a head's own, a product's
    #: name for the one a command bought. The duplicate guard needs it (`block_covers`), and the block's
    #: body is where it is written.
    upgrade: Optional[str] = None


def living_block(target: ReviewTarget, *, token: str, bot_id: Optional[int], request=None,
                 max_pages: int = 10) -> Optional[LivingBlock]:
    """The newest review of ours whose body carries the summary's marker, or `None` when there is none.

    NO COLUMN HOLDS A REVIEW ID AND NONE IS ASKED TO (R5): the block is found by what it says, which is
    what survives the process that posted it. That is also why a review posted before the one-block
    design is NOT found (B8) — its body is "`sha` · N bulgu yazıldı" and carries no marker — and why a
    block reduced to the pointer is not either: the pointer is a line with no markers.

    WHAT IS SKIPPED, each for a reason this repository has met:
    - a review that is not ours BY AUTHOR ID (`_written_by`): the marker is public, and a person who pastes
      it must not become the thing this bot edits and moves;
    - an empty body: a move empties the old block's body before its comments go (`remove_review`), and
      one that could not go further stays on the page as a heading with nothing under it;
    - a folded body, and a PENDING review (visible to its author alone, so on no page). A placeholder needs no
      line of its own: `PENDING_MARKER` is not `MARKER`, and `is_ours` asks for the second.

    THE NEWEST IS THE HIGHEST ID, `supersede_summaries`' answer for comments and for the same reason — the
    listing's order is documented and is not asked to be — AND SO EVERY PAGE IS READ before one is chosen:
    unlike `existing_comment`, a match early in the listing is the OLDEST candidate.

    NOTHING IS ABSORBED HERE, where `living_summary` absorbs everything. That read is optional and its
    `None` sends the round to a placeholder it already holds; this one's `None` means "post a block", and a
    read that failed must not be spelt the same way as a pull request that has none
    (`CommentListingTruncated`'s argument). A listing that ran past `max_pages`, one with no list in it, a
    marked review the listing could not name a node for, and every refusal from GitHub RAISE, and the caller
    decides which direction a round goes in. `bot_id` of `None` asks nothing: there is no author to compare
    the answer with.
    """
    from diffox.comment.summary import SUPERSEDED_MARKER  # noqa: PLC0415

    if bot_id is None:
        return None
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    path = _reviews_path(target)
    newest = None
    for row in _every_row(target, path, token=token, request=request, max_pages=max_pages,
                          what="review listing"):
        if not _written_by(row, bot_id) or row.get("state") == "PENDING":
            continue
        body = row.get("body") or ""
        if not is_ours(body) or SUPERSEDED_MARKER in body:
            continue
        if newest is None or row["id"] > newest["id"]:
            newest = row
    if newest is None:
        return None
    node_id = newest.get("node_id")
    if not isinstance(node_id, str) or not node_id:
        raise GitHubError(f"{target.repo}#{target.pr}: review {newest['id']} is ours and marked and the "
                          "listing named no node id for it, which a minimize cannot be sent without")
    comments = _every_row(target, f"{path}/{newest['id']}/comments", token=token, request=request,
                          max_pages=max_pages, what=f"comment listing of review {newest['id']}")
    body = newest["body"]
    return LivingBlock(newest["id"], node_id, head_sha_of(body),
                       [row["id"] for row in comments if type(row.get("id")) is int], upgrade_of(body))


def _every_row(target: ReviewTarget, path: str, *, token: str, request, max_pages: int, what: str) -> list:
    """Every row of a paged GitHub listing, or a raise: a list that is not whole is not read as one."""
    rows: list = []
    for page in range(1, max_pages + 1):
        _status, payload = request("GET", f"{path}?per_page={_PAGE}&page={page}", token=token)
        # 🔴 A LISTING WITH NO LIST IS NOT AN EMPTY PAGE (`supersede_summaries`' argument, which this repeats
        # rather than shares because it raises a different error for the same malformed answer).
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            raise GitHubError(f"{target.repo}#{target.pr}: the {what} carried no list on page {page}")
        got = [row for row in payload["items"] if isinstance(row, dict)]
        rows += got
        if len(payload["items"]) < _PAGE:
            return rows
    raise CommentListingTruncated(
        f"{target.repo}#{target.pr}: the {what} has more than {max_pages * _PAGE} rows, so whether it "
        "carries our block could not be answered by reading them")


def block_covers(block: LivingBlock, head_sha: Optional[str], upgrade: Optional[str] = None) -> bool:
    """Is `block` our review of THIS commit — and THIS REVIEW of it? `_covers`' question, asked of a block.

    `upgrade` IS WHICH REVIEW IS ASKING, `_covers`' reason: without the difference a command's review ends
    at the duplicate guard — charged, and nothing posted — or a head's own review believes the summary a
    command bought is its own.

    NO FALLBACK TO A SUBSTRING, where `_covers` has one: every body that carried no stamp was written before
    the stamp existed, and no block was. A block with no sha, and a caller with none, cover nothing — the
    direction that posts."""
    return bool(head_sha) and block.sha == head_sha and block.upgrade == upgrade


def block_stands_down(block: LivingBlock, head_sha: Optional[str], upgrade: Optional[str] = None) -> bool:
    """Does a round of `head_sha` — the commit's own review when `upgrade` is `None` — write nothing over `block`?
    `Living.stand_down`'s question, asked of a block (one-review-block, B9).

    ONE PAIRING STANDS DOWN, `living_summary`'s: the commit's own review, over the review a command bought of the SAME
    commit. A person asked and paid more for that one, and the cheaper review landing after it must not edit or move
    it away. Every other pairing writes: a later push is a new review of a new commit, and a command over the commit's
    own review is the round B9 is for."""
    return upgrade is None and block.upgrade is not None and block_covers(block, head_sha, block.upgrade)


def old_blocks(target: ReviewTarget, *, token: str, bot_id: Optional[int], request=None,
               max_pages: int = 10) -> list:
    """Our review blocks from before the one-review-block switch, by id: a submitted review of ours with no summary
    marker whose body has text, or whose body has none and which one of our findings stands under (B8). `[]` when there
    is none, and with no identity to tell ours by.

    WHAT ONE SAYS: "`sha` · N bulgu yazıldı" (`handler._review_body`), or what a round before 2026-10-14 rewrote it to
    ("⏪ `sha` için önceki inceleme"). Neither carries `MARKER`, which is why `living_block` never takes one for THE
    block — and why one is the mark of a pull request reviewed before the switch, where the summary comment itself is
    not: a round with no findings inside the switch writes that comment through the same `post` a round outside it
    did. NOT one: a block (`MARKER`, banner and pointer included), a PENDING review (on no page but its author's), and
    a person's review that quotes ours (`_written_by`).

    A REVIEW WITH NO BODY IS OLD WHEN ITS FINDING STILL STANDS. Before 2026-10-14 a round's review had no body at all
    (`_review_body` came later), so a pull request open since then carries blocks that are told from nothing but what is
    under them; read as "not one", it reads as inside the switch and B1 deletes its summary where B8 folds it. What a
    MOVE leaves of the block it replaced has no body either — and no comment, `block.publish` having deleted them — so
    it stays out: that is the pair this tells apart. The finding is one of OURS (`_written_by`, a marker is public) and
    carries the marker of any vintage (`fingerprint.carries`), and belongs to the review by the review id GitHub lists
    it under (`pull_request_review_id`).

    THE COMMENTS ARE LISTED ONCE, AND ONLY WHEN A REVIEW OF OURS HAS NO BODY: with none, the listing has nothing to
    settle, and a pull request's comments run to pages.

    RAISES what the listings raise (`_every_row`): "could not tell" is the caller's to decide, and the caller folds."""
    from diffox.comment.fingerprint import carries  # noqa: PLC0415

    if bot_id is None:
        return []
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    reviews = [row for row in _every_row(target, _reviews_path(target), token=token, request=request,
                                         max_pages=max_pages, what="review listing")
               if _written_by(row, bot_id) and row.get("state") != "PENDING" and not is_ours(row.get("body") or "")]
    has_text = {row["id"]: bool((row.get("body") or "").strip()) for row in reviews}
    under_a_finding: set = set()
    if not all(has_text.values()):
        owner, name = target.split()
        under_a_finding = {
            row["pull_request_review_id"]
            for row in _every_row(target, f"/repos/{owner}/{name}/pulls/{target.pr}/comments", token=token,
                                  request=request, max_pages=max_pages, what="review comment listing")
            if _written_by(row, bot_id) and type(row.get("pull_request_review_id")) is int
            and carries(row.get("body") or "")}
    return [review_id for review_id, text in has_text.items() if text or review_id in under_a_finding]


def folded_under_block(target: ReviewTarget, block_id: int, *, lang: "str | None") -> str:
    """One of our summary issue comments as it reads once the pull request's summary is review block `block_id`: one
    line pointing down to it (`summary.superseded_body`). ONE BODY FOR EVERY FOLD UNDER A BLOCK — a placeholder or a
    summary whose delete was refused, the summary of a pull request from before the switch, and every older one the
    block round's fold finds (`supersede_summaries`' `block_id`).

    OVER NOTHING, so it carries no commit's stamp: under the switch the duplicate guard asks the issue comments first
    and the block second, and a fold stamped with a head would be taken for that head's summary before the block that
    is."""
    from diffox.comment.summary import superseded_body  # noqa: PLC0415

    return superseded_body("", lang=lang,
                           url=f"https://github.com/{target.repo}/pull/{int(target.pr)}"
                               f"#pullrequestreview-{int(block_id)}")


def delete_comment(target: ReviewTarget, comment_id: int, *, token: str, request=None) -> None:
    """Remove one issue comment. A comment already gone is removed; anything else GitHub says raises.

    THE FIRST COMMENT THIS SERVICE DELETES, and only ever its own placeholder: the summary it stood
    for is written somewhere else by then (`retire_placeholder`)."""
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    owner, name = target.split()
    try:
        request("DELETE", f"/repos/{owner}/{name}/issues/comments/{int(comment_id)}", token=token)
    except GitHubError as exc:
        if exc.status != 404:
            raise


def retire_placeholder(target: ReviewTarget, placeholder_id: int, living_id: int, *, token: str,
                       request=None) -> int:
    """The round's summary is in `living_id`; take its placeholder off the page. Answers the id of
    the comment the summary stands in afterwards.

    RAISES NOTHING: it runs after the post, where a raise buys the whole review a second time.

    A REFUSED DELETE MUST NOT LEAVE "REVIEWING…" STANDING (`is_pending`'s docstring: a permanent lie
    above the answer). So the summary is copied into the placeholder and that id is answered — the
    caller's fold then reduces the older copy, and the page is the one every round left before there
    was a living summary. Only when that is refused as well is the placeholder left, and said so."""
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    if placeholder_id == living_id:
        # THE SUMMARY IS IN THE PLACEHOLDER — the write into the living comment was refused and
        # `post_review` fell back. Deleting "the placeholder" here would delete the review.
        return living_id
    try:
        delete_comment(target, placeholder_id, token=token, request=request)
        return living_id
    except Exception as exc:  # noqa: BLE001 - see above
        print(f"diffox: {target.repo}#{target.pr}: placeholder {placeholder_id} could not be "
              f"deleted ({type(exc).__name__}: {exc}); moving the summary into it", file=sys.stderr)
    owner, name = target.split()
    try:
        _status, row = request("GET", f"/repos/{owner}/{name}/issues/comments/{int(living_id)}",
                               token=token)
        edit_comment(target, placeholder_id, row["body"], token=token, request=request)
        return placeholder_id
    except Exception as exc:  # noqa: BLE001 - see above
        print(f"diffox: {target.repo}#{target.pr}: placeholder {placeholder_id} is left saying a "
              f"review is running ({type(exc).__name__}: {exc}); the summary is in {living_id}",
              file=sys.stderr)
        return living_id


def our_bot_id(
    *, app_jwt: str, token: str, request=None, slug: Optional[str] = None
) -> Optional[int]:
    """The numeric id of the user our App posts as, DERIVED and never configured.

    🔴 IT IS DERIVED BECAUSE A CONFIGURED ID CAN BE WRONG. `verify.is_our_own_comment`
    already takes an `our_bot_id` from its caller and states the rule this follows: "the
    comparison is on the ID and never on the login. A login is renamed by its owner at
    any time, and `sender` comes back as `ghost` for a deleted account." Two calls:
    `GET /app` names the slug, and the bot user is `{slug}[bot]`.

    🔴 TWO CALLS AND TWO DIFFERENT CREDENTIALS, WHICH IS NOT A CHOICE. An App JWT is
    accepted by the `/app` family and by nothing else: `GET /users/{slug}[bot]` answers
    **401** to it. Measured on the deployment box on 2026-08-26, where this function had
    been failing since it shipped — the caller wrapped it in `except Exception: bot =
    None`, so the duplicate-comment check was never once armed in production and nothing
    said so. An installation token answers 200, and so does no credential at all; the
    installation token is taken because an unauthenticated call spends the box's shared
    sixty-per-hour and a crash-looping worker would exhaust it.

    The bot id was cross-checked against a second source before this was written: GitHub
    reports the author of our own posted comments as the same id.

    `None` when either call answers without a usable value, and the CALLER must treat
    that as "cannot tell" rather than "not ours" — see `existing_comment`, which then
    declines to reuse anything.
    """
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415
    # `slug` IS AN ARGUMENT SO A CALLER HOLDING ONE DOES NOT BUY IT TWICE. `app.
    # derived_identity` reads the handle and the id off ONE `GET /app`; without this it
    # asked again in here, and two answers about one App are two chances to disagree
    # about which App. Absent, this is still the authority and fetches its own.
    if slug is None:
        _status, app = request("GET", "/app", token=app_jwt)
        slug = app.get("slug")
    if not isinstance(slug, str) or not slug:
        return None
    _status, user = request("GET", f"/users/{slug}[bot]", token=token)
    identifier = user.get("id")
    return identifier if type(identifier) is int else None


class CommentListingTruncated(RuntimeError):
    """The comment list ran past `max_pages` without an answer either way.

    🔴 NOT `None`. `None` from `existing_comment` means "we have not commented on this
    head", and a page cap read as that answer posts a duplicate on exactly the pull
    request that already has the most comments on it. CLAUDE.md: a missing measurement
    must be recorded as `None`, never as `0` — this is the same rule one level up, where
    "could not tell" must not be spelled the same way as "no".

    The cap itself stays, because the alternative is an unbounded loop against a page
    count somebody else controls. What changes is that reaching it is a STATE the caller
    is told about and decides on.
    """


def existing_comment(
    target: ReviewTarget, *, token: str, bot_id: Optional[int], request=None,
    max_pages: int = 10, upgrade: Optional[str] = None
) -> Optional[int]:
    """The id of a comment WE already posted for this head, or `None`.

    🔴 WHY THIS EXISTS: A POST CANNOT BE UNDONE AND THE TRANSACTION COMMITS AFTER IT.
    `worker.run_once` settles the delivery when the handler returns, so a process that
    dies between GitHub accepting the comment and that commit rolls the claim back — the
    delivery goes to `pending`, is claimed again, and posts a SECOND comment describing
    the same commit. Flooding a pull request is the one thing CLAUDE.md says costs the
    tool its audience: "a tool that floods a pull request gets muted, and a muted tool's
    recall is worth nothing."

    THE HEAD SHA IS PART OF THE TEST, not just the marker. A pull request carries ONE summary
    of ours, rewritten by each round, and its stamp names the newest commit; so the question
    stays "have we commented on THIS commit" — "we have commented here before" is the wrong
    one — and `summary.sha_marker` is what puts an answer to it in the body.

    ⚠️ THIS PARAGRAPH USED TO END "the rendered body carries the sha in every permalink
    it builds", AND THAT WAS THE DEFECT WRITTEN DOWN AS A GUARANTEE. It is true only of
    findings kept in the summary: a clean review builds no permalink at all, and an
    all-inline one builds none either, so the two shapes this guard most needs to
    recognise carried no sha and were never recognised. `_covers` reads the stamp now.

    A target with no `head_sha` answers `None` rather than guessing: there is no commit to
    compare against, and treating that as "not posted yet" is the direction that posts
    rather than the one that goes silent.

    `upgrade` NAMES THE REVIEW A COMMAND BOUGHT OF THE COMMIT when that is the one asking (`_covers`): a
    commit can carry two summaries of ours, and each review's duplicate is its own.
    """
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415
    if not target.head_sha:
        return None
    if bot_id is None:
        # 🔴 "CANNOT TELL" IS NOT "NOT OURS". Without an identity to compare, the only
        # safe answer is to post: a duplicate comment is noise, and declining to post
        # because we could not check is a review that silently never arrives.
        return None
    owner, name = target.split()
    # EVERY PAGE, NOT THE FIRST 100. A busy pull request carries more comments than that,
    # and a match on page two read as "none" lets the worker post a duplicate — which is
    # the whole failure this function exists to prevent.
    for page in range(1, max_pages + 1):
        _status, payload = request(
            "GET",
            f"/repos/{owner}/{name}/issues/{target.pr}/comments"
            f"?per_page={_PAGE}&page={page}",
            token=token,
        )
        rows = payload.get("items") or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if _written_by(row, bot_id) and _covers(row, target.head_sha, upgrade):
                return row["id"]
        if len(rows) < _PAGE:
            return None
    raise CommentListingTruncated(
        f"{target.repo}#{target.pr} has more than {max_pages * _PAGE} comments, so whether "
        "we already commented on this head could not be answered by reading them"
    )


def supersede_summaries(target: ReviewTarget, *, token: str, bot_id: Optional[int],
                        keep_id: Optional[int], lang: "str | None", upgrade: Optional[str] = None,
                        block_id: Optional[int] = None, request=None, max_pages: int = 10) -> int:
    """Reduce every other summary we posted on this pull request to one line that links to the
    one left standing — `keep_id`, or the review a command bought of this same commit when one is live.
    Returns how many were reduced.

    THE NET UNDER THE LIVING SUMMARY. On a healthy round there is nothing to reduce; what this
    still catches is a round that could not write into the living comment and kept its own, and
    a page the previous version wrote.

    `upgrade` IS WHICH REVIEW OF THE COMMIT `keep_id` IS — `None` for the head's own, `existing_comment`'s
    meaning of the same word — and it comes from the caller, which rendered that summary's stamp from the
    same value. It is not read back from the listing: a listing need not show the comment just posted yet
    (the PATCH that turned the placeholder into it, read straight after), nor at all past `max_pages`.

    ONLY OURS, BY AUTHOR — `_written_by`'s reason: the markers are public, and a comment of
    somebody else's carrying them is not ours to rewrite. `bot_id` of `None` folds nothing,
    which is the direction that leaves a page as it was rather than editing a stranger's.
    A placeholder is not a summary and is skipped, and so is a summary already folded, so
    running this twice is running it once.

    `block_id` IS A ROUND WHOSE SUMMARY IS A REVIEW BLOCK (one-review-block, B8), in place of `keep_id`: no issue
    comment is that round's, so every live summary folds — under the block, one body for every fold under it
    (`folded_under_block`). The net under the one the record names, as it is under the living summary: a summary comment
    a round could not read or write into stays on top of the page otherwise, the newest-published round being a block
    from then on and no record naming it again. The command's rule below still holds: its summary of this commit stands
    over the commit's own review, and the rest fold under it as they always did.
    """
    from diffox.comment.summary import SUPERSEDED_MARKER, superseded_body  # noqa: PLC0415

    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415
    if bot_id is None or (keep_id is None and block_id is None):
        return 0
    if block_id is not None:
        keep_id = None
    owner, name = target.split()
    stands, live = keep_id, []
    for page in range(1, max_pages + 1):
        _status, payload = request(
            "GET",
            f"/repos/{owner}/{name}/issues/{target.pr}/comments?per_page={_PAGE}&page={page}",
            token=token)
        # 🔴 A LISTING WITH NO LIST IS NOT AN EMPTY PAGE. `github.request` wraps a JSON
        # array as `{"items": …}`; a body without it read through `or []` would stop the
        # scan and report "nothing to fold" — the same answer as a pull request with no
        # earlier summary. The caller journals a raise; it cannot journal a silence.
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            raise GitHubError(f"{target.repo}#{target.pr}: the comment listing carried no "
                              f"list on page {page}")
        rows = payload["items"]
        for row in rows:
            if not isinstance(row, dict) or not _written_by(row, bot_id):
                continue
            body = row.get("body") or ""
            if not is_ours(body) or is_pending(body) or SUPERSEDED_MARKER in body:
                continue
            live.append((row["id"], body))
        if len(rows) < _PAGE:
            break

    def the_commands(body: str) -> bool:
        """Is this the summary of the review a command bought of THIS commit."""
        return bool(target.head_sha and upgrade_of(body) and head_sha_of(body) == target.head_sha)

    # 🔴 THE ONE THAT STANDS IS THE REVIEW A COMMAND BOUGHT OF THE COMMIT, WHEN IT HAS ONE — whichever of the
    # two was posted last. A command typed while the automatic review of the same commit is still running
    # usually lands after it and folds it, which is the common case; when the automatic one lands LAST
    # instead, "fold everything but the comment I just posted" would fold the review a person asked and paid
    # more for under the one it was replacing. So that summary folds itself. ONLY THIS COMMIT'S: a later push
    # is a new review of a new commit, and everything before it is history.
    #
    # DECIDED ONCE THE PAGE HAS BEEN READ, AND NOT ROW BY ROW: when the comment just posted IS the command's
    # summary (`upgrade`, the caller's word for it), it stands — over an older copy of itself too. Decided
    # inside the scan, any earlier one took its place, and the summary the row names was folded under a
    # duplicate (this repository's reviewer, on the pull request that wrote the rule). Two live copies are
    # what the duplicate check exists to prevent; a POST that lands without its answer still leaves them.
    #
    # AND "THE NEWEST" IS THE HIGHEST ID, which is what newer means for a comment; the listing's own order is
    # documented as the same and is not asked to be (the same reviewer, one round later).
    if upgrade is None:
        stands = max((comment_id for comment_id, body in live
                      if comment_id != keep_id and the_commands(body)), default=keep_id)
    # THE SUMMARY THAT REPLACED THEM, DERIVED FROM THE ID THIS SCAN LEAVES STANDING — not fetched, so the
    # line's link and the comment left standing are one resolved value and cannot name two different
    # comments (`CLAUDE.md`, two halves of one operation). NO COMMENT STANDS ON A BLOCK ROUND, and the block is it.
    if stands is None:
        under = folded_under_block(target, block_id, lang=lang)

        def fold(_body: str) -> str:
            return under
    else:
        now = f"https://github.com/{target.repo}/pull/{int(target.pr)}#issuecomment-{int(stands)}"

        def fold(body: str) -> str:
            return superseded_body(body, lang=lang, url=now)
    folded = 0
    for comment_id, body in live:
        if comment_id == stands:
            continue
        request("PATCH", f"/repos/{owner}/{name}/issues/comments/{comment_id}",
                token=token, body={"body": fold(body)})
        folded += 1
    return folded


def _written_by(row: dict, bot_id: int) -> bool:
    """🔴 THE AUTHOR IS CHECKED, AND WITHOUT THIS ANYONE CAN SILENCE THE REVIEWER.

    The marker and the head SHA are both PUBLIC — they are in every comment we post. So
    a user with nothing but comment permission could paste both into a comment of their
    own, and `existing_comment` would report the review as already posted and the worker
    would skip it. A pull request could suppress its own review.

    On the numeric id and never the login, for `verify.is_our_own_comment`'s reason: a
    login is renamed by its owner at any time and a deleted account comes back as
    `ghost`, so a guard keyed on either unlatches without anything failing.
    """
    user = row.get("user")
    if not isinstance(user, dict):
        return False
    return type(user.get("id")) is int and user["id"] == bot_id and type(row.get("id")) is int


def _covers(row: dict, head_sha: str, upgrade: Optional[str] = None) -> bool:
    """Is `row` our comment about THIS commit — and THIS REVIEW of it?

    `upgrade` IS WHICH REVIEW IS ASKING: `None` for a head's own, and then only a summary with no such
    stamp is its own — which every summary posted before the stamp existed is.

    🔴 IT ASKED THE PROSE AND THE PROSE DOES NOT SAY. `head_sha in body` needed the
    40-character sha, and `summary.render` prints `sha[:7]` in the footer — the full sha
    reaches the page only inside the permalinks `_link` builds for findings NOT placed
    inline. So a review that found nothing, and one whose every finding went inline,
    could never be recognised as already posted: the guard was open on exactly the
    reviews a re-claimed delivery is most likely to duplicate. Measured through the real
    renderer: clean → False, all-inline → False, one finding kept in the summary → True.

    THE STAMP IS THE ANSWER WHEN THERE IS ONE. `summary.sha_marker` writes what
    `head_sha_of` reads, so this test and the body it reads are one derivation.

    AND THE SUBSTRING STAYS AS THE FALLBACK, for `_EVERY_MARKER`'s reason: every comment
    posted before the stamp existed carries no stamp, and treating those as somebody
    else's commit would post a second summary beside each of them. An unstamped body is
    read exactly as it was before this function learned to look.
    """
    body = row.get("body") or ""
    if not is_ours(body):
        return False
    # WHICH REVIEW OF THE COMMIT, AS WELL AS WHICH COMMIT. A commit can carry two summaries of ours now —
    # its own, and the one `@diffoxai ultra review` bought on top of it (`summary.upgrade_marker`) — and
    # "we already commented on this commit" asked without the difference ends the command's review at this
    # check: charged, its row marked published with the commit's OWN review's comment, and nothing posted.
    # The other way round would leave a head's own review believing ultra's summary was its own.
    if upgrade_of(body) != upgrade:
        return False
    stamped = head_sha_of(body)
    return stamped == head_sha if stamped is not None else head_sha in body


#: Every spelling of the finished-comment marker, newest first. `MARKER` is what is
#: WRITTEN; the rest are only ever read, and come out when no live comment carries them.
_EVERY_MARKER = (MARKER, "<!-- proofread:summary -->")

#: The same, for the placeholder. Kept apart from `_EVERY_MARKER` for the reason
#: `summary.PENDING_MARKER` records: neither may be a substring of the other, in either
#: direction, or a placeholder reads as a finished comment.
_EVERY_PENDING = (PENDING_MARKER, "<!-- proofread:working -->")


def is_pending(body: str) -> bool:
    """Is `body` a placeholder this review may replace, of any vintage?

    A missed placeholder is worse than a missed summary: the review posts its result as a
    new comment and leaves the `working…` one standing forever, so the pull request ends
    with a permanent lie above the answer.
    """
    return any(m in (body or "") for m in _EVERY_PENDING)


def is_ours(body: str) -> bool:
    """Was `body` written by this renderer?

    ONE MARKER, READ FROM THE RENDERER. `MARKER` is what `render` embeds, so a caller
    scanning a pull request for our own comments asks the renderer rather than retyping
    the string — the duplication that `comment/__init__.py` exports it to prevent.

    🔴 AND EVERY MARKER THIS RENDERER HAS EVER EMBEDDED. The rename to `diffox` changed
    the spelling, and summary comments on the live installation still carry the old
    one. Unrecognised, each is a comment we cannot edit — so the next review of that pull
    request posts a SECOND summary beside the first, which is the duplicate a reader sees.
    """
    return any(m in (body or "") for m in _EVERY_MARKER)


def nothing_to_say(diagnostics, report) -> bool:
    """Did this review read the diff and find it clean?

    🔴 ONE RULE, TWO SURFACES, AND THEY USED TO DISAGREE WITH THE COMMENT AND WITH EACH
    OTHER. The merge-box label read `not diagnostics` through `review_description` and
    the 👍 read `not diagnostics` at its call site, so a review whose agents had died and
    whose survivor raised nothing was labelled "no findings" and thumbed clean — beside a
    comment carrying a CAUTION band that says in words that no agent ran and this is not
    a clean bill of health. CLAUDE.md, twice over: an empty result and a dead pipeline
    must be separable, and "a gate and the value it selects must search the same set".

    NO DEAD LENS AND NO UNFINISHED VERIFICATION SINCE 2026-11-25: only the lens engine said either, on stderr, and they
    were read here as `dead_lenses` and `incomplete`; the look publishes whole or not at all (`service/engine`'s note on
    the sentinel). What stays is the rule: a clean review is one that read the diff, found nothing, and is hiding nothing
    the installation held.

    🔴 AND `report` CARRIES THE THING A CLEAN REVIEW MUST NOT BE HIDING: what the installation's own settings
    kept off the pull request (`summary.settings_held` — what its own 👎 held, and once its sensitivity's). At Medium most
    of what a review raises is held, so "nothing was posted" stopped meaning "nothing was found": on 2026-10-08 ten
    pull requests were labelled `no findings` and thumbed while the settings held one to three verified findings on
    each, under a comment whose heading said so in blue. Only the CUSTOMER'S holds count — what the product's own
    bar held (`confidence`) is held at High too, and is how it normally behaves — because that is the number the
    customer can change. `report` MAY BE `None` (an artifact `_read_usage` could not read): no count was taken, and
    none is claimed.

    AND `None` DIAGNOSTICS ARE NOT AN EMPTY LIST, the same three states
    `review_description` keeps apart one screen down: `None` says nobody could read them.
    A thumb is a stronger claim than a label — it says the change is fine — so an
    unreadable artifact must not earn one.

    🔴 `report` HAS NO DEFAULT, AND THAT IS THE POINT: a default would read an unmeasured run as a finished one — the
    `.get(x) or default` shape, which was found in the arguments that stood beside it.
    """
    if diagnostics is None:
        return False
    # A REVIEW WHOSE EVERY FINDING THE REPOSITORY CHECK REFUTED arrives here with none (`review._assemble`): it
    # posted nothing, and it is answered as a review that found nothing is.
    return not diagnostics and not settings_held(report)


def review_description(diagnostics, report, *, lang: "str | None" = None) -> str:
    """The one-line label beside the review: WHAT WAS FOUND, and nothing else.

    🔴 IT USED TO SAY `8 findings · $0.42 · 91s`, and two of those three are ours rather
    than the reader's. This line sits INSIDE THE MERGE BOX, above the comment and before
    any click — it is the first thing anybody reads about a review and the only thing many
    will read. What a reader decides with is how much is waiting and where; the price and
    the wall clock change nothing they do, and they are already in the comment for the
    times somebody wants them.

    THE CLASS'S OWN WORD, AND NEVER ONE THAT GATES. `_STATES` below refuses `failure` by
    construction because `CLAUDE.md` forbids this bot gating a merge, so a word that implies
    it may not appear on the surface that could be made required. That rule is why this line
    said "serious" while the badge said "blocking". The classes are Critical · Warning ·
    Suggestion since 2026-10-23 (`x.sev_*`), and none of them says a merge is stopped, so the
    line counts in the badge's words and a reader meets one word per class (so
    "kritik", not "ciddi"). The first count is `ERROR` — which
    `harness/report._RD_SEVERITY` maps CRITICAL and HIGH onto — so it is the engine's own
    line between "read this before merging" and the rest, not a second one drawn here.

    🔴 IT WAS ENGLISH DELIBERATELY, AND THAT ARGUMENT HAS EXPIRED. It said: "the service
    composes this string itself, OUTSIDE the engine that knows the installation's
    language… following the installation's language belongs with the plumbing that
    carries it, not with a hardcoded word." True when written — and the plumbing now
    exists. `_review_in` resolves `review_lang` from `installation_lang` and hands
    it to the comment, so the precondition that docstring named has been met.

    Reported from a live pull request on 2026-08-30: a Turkish installation read
    `vipuna — no findings` in its merge box beside a comment that was entirely Turkish.
    `lang=None` still renders English, which is what every caller that genuinely does not
    know means.

    🔴 A MISSING ARTIFACT IS NOT ZERO FINDINGS, and this is the exact place the Actions
    path got it wrong once: it printed "0 findings" when the artifact was absent — which
    is what a CLEAN review says — so the row sat beside a missing comment claiming
    everything was fine. `CLAUDE.md` calls that the most expensive defect class here.
    `None` for `diagnostics` means nobody read them; an empty list means the review read
    them and there were none.

    Derived from the same values the comment is rendered from, so the two cannot disagree.
    """
    from diffox.comment.i18n import for_tenant, t  # noqa: PLC0415

    # 🔴 NEVER THE AMBIENT LANGUAGE, AND THAT RULE LIVES IN ONE PLACE. `t(key, None)`
    # falls back to a context variable the LAST render set; `resolve` falls back to
    # `PROOFREAD_LANG` in the environment. Both are the WORKER's, and one worker serves
    # many installations — so a caller that genuinely does not know the language would
    # inherit somebody else's. `for_tenant` also treats a blank-but-truthy `"   "` as
    # absent, which is the door the first version of this line left open and the reason
    # it is a function rather than an expression repeated in two files.
    lang = for_tenant(lang)
    if diagnostics is None:
        return t("d.no_artifact", lang)
    if not diagnostics:
        # NOTHING PUBLISHED IS TWO DIFFERENT SENTENCES, and `nothing_to_say` is the one place that tells a clean one
        # apart — the 👍 asks it the same question one file over. The other is findings the installation's own choices
        # kept off the pull request (`summary.settings_held`), which the heading marks (`summary._HELD_MARK`) and this
        # line answers as "none posted" where a clean read is "no findings". (Agents that did not run and a
        # verification that did not finish were two more, until the engine that could lose either was deleted.)
        if nothing_to_say(diagnostics, report):
            # A CLEAN READ OF A RANGE IS "NO NEW FINDINGS" HERE TOO: the row sits in the merge box, where
            # "no findings" reads as the pull request's answer (`summary.read_since`, one value for the
            # heading, the footer and this line).
            return t("d.no_new_findings" if read_since(report) else "d.no_findings", lang)
        return t("d.none_posted", lang)
    # EACH SEVERITY READ ONCE, AS THE COMMENT'S ROWS READ IT (`summary._finding_rows`): absent is `INFO`, upper-cased — so a
    # diagnostic is one of the three counts here exactly when it is in the comment. Both counts read this one list: the
    # blocking count read the raw word and the suggestion count the normalised one, so a lower-case `error` was neither
    # and fell into minor.
    severities = [(d.get("severity") or "INFO").upper() if isinstance(d, dict) else "INFO" for d in diagnostics]
    # `badges.is_blocking`, the rule the comment's shield and verdict read: `serious` counts their
    # critical class, in their word (`d.serious`), and it used to spell the rule out by hand.
    serious = sum(1 for severity in severities if is_blocking(severity))
    files = {(d.get("location") or {}).get("path") for d in diagnostics
             if isinstance(d, dict)}
    files.discard(None)
    # A SUGGESTION IS COUNTED APART FROM A MINOR FINDING, by the rule the badge and the heading read (`badges.is_suggestion`):
    # `INFO` is `öneri` on the finding, in the heading and here (2026-10-21).
    suggestions = sum(1 for severity in severities if is_suggestion(severity))
    parts = []
    if serious:
        parts.append(t("d.serious", lang, n=serious))
    minor = len(diagnostics) - serious - suggestions
    if minor:
        parts.append(t("d.minor", lang, n=minor))
    if suggestions:
        parts.append(t("d.suggestion", lang, n=suggestions))
    if files:
        # THE PLURAL `s` IS A SLOT AND NOT A CONCATENATION, because a language whose
        # plural is not an `s` cannot express it any other way. Turkish's is not, so the
        # Turkish string DROPS the slot — `{n} dosya` — which `str.format` accepts and
        # the string tables' own test allows: it refuses an INVENTED slot in either
        # direction and permits exactly one dropped one, the plural marker. This comment
        # said the test "asserts the slot sets match", which is stronger than what it
        # does and would have sent a reader looking for a guarantee that is not there.
        # 🔴 AND THE `s` IS NOT PASSED. It used to be, as `"" if n == 1 else "s"` — the
        # ENGLISH suffix, on a slot whose whole reason is that a language's plural is not
        # an `s`. `PLURAL_S["de"]` is `en`, so a German merge box read `2 Dateis` on every
        # review touching two files. `t()` fills the slot from `n` exactly when the caller
        # does not; the other counted call sites hand it over as `plural(n, lang)`. Either
        # form reads `PLURAL_S`, and neither is ever a literal `"s"` — which is the whole
        # contract, and the one this line broke.
        parts.append(t("d.files", lang, n=len(files)))
    return " · ".join(parts)[:140]


#: The only two states this project will ever put on a commit.
#:
#: 🔴 `failure` IS ABSENT BY CONSTRUCTION AND NOT BY CONVENTION. `CLAUDE.md`: "The
#: reviewer bot must never gate a merge. Precision (~0.547) measures agreement with a
#: human reviewer, not correctness." A commit status sits in the same list as the CI gates
#: and CAN be made required by branch protection, so a `failure` would turn a ~1-in-10
#: wrong finding into a blocked merge. A rule kept in a docstring rots; this one is a
#: `ValueError`.
#:
#: `pending` is NOT the same assertion. It says the review is running, not that anything
#: is wrong, and it resolves within a review's length. A `pending` row left behind by a
#: worker that died says "diffox started and never finished" — which is precisely the
#: distinction this repository refuses to collapse, on the surface the customer reads.
_STATES = ("pending", "success")

#: THE ONE SPELLING, extracted rather than left as two hand-written literals with
#: nothing comparing them. `review-pr.yml`'s hand-run path wrote this same context
#: through `gh api ... -f context=...`, and for about a week around this rename's
#: third step the two disagreed — this module said `diffox` while the workflow still
#: said `vipuna` — because nothing read one against the other. The workflow retired on
#: 2026-09-13, so this module is the one writer and nothing is left to compare it
#: against. A second writer spelling the context as a literal instead of importing this
#: constant is exactly the shape that drifted before.
STATUS_CONTEXT = "diffox"


def status_context(upgrade: Optional[str] = None) -> str:
    """The row a review writes in the checks list: `diffox` for a head's own review, and A ROW OF ITS
    OWN for the review a command bought of the same commit (`diffox ultra`).

    BECAUSE STATUSES SHARING A CONTEXT REPLACE EACH OTHER (`post_status`). Under one context the command's
    review's "reviewing…" would replace the commit's own review's result, and its failure — an engine error,
    a cap, an empty balance — would leave "not reviewed" on a commit whose review is published: the defect
    `handler._review_in` ends a second delivery early to prevent, arriving by the one path that must not
    end early."""
    return STATUS_CONTEXT if upgrade is None else f"{STATUS_CONTEXT} {upgrade}"


def post_status(target, *, token, description: str, target_url: Optional[str] = None,
                state: str = "success", request=None, context: str = STATUS_CONTEXT) -> None:
    """Our own row in the checks list, beside the CI gates.

    🔴 THE STATE IS ALWAYS `success`, AND THAT IS A RULE RATHER THAN A DEFAULT.
    `CLAUDE.md`: "The reviewer bot must never gate a merge. Precision (~0.547) measures
    agreement with a human reviewer, not correctness." A commit status appears in the same
    list as the CI gates and CAN be made required by branch protection, so a `failure`
    here would turn a ~1-in-10 wrong finding into a blocked merge. The row is a LABEL.

    🔴 AND IT LIVES HERE RATHER THAN IN A WORKFLOW. `review-pr.yml` wrote this row while
    it also reviewed every push — so when that duplicate review was turned off on
    2026-08-27 the row went with it, and a pull request showed a comment with no status
    beside it. The row belongs to whatever actually performs the review; the workflow's
    own comment saying the App lacks `statuses: write` was stale, measured against
    `GET /app`: the App has held it since it was created.
    """
    if state not in _STATES:
        raise ValueError(
            f"{state!r} is not a state this project writes; it is one of "
            f"{', '.join(_STATES)}. `failure` is refused here on purpose — see `_STATES`."
        )
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    owner, name = target.split()
    # THE NAME A READER SEES BESIDE THE MERGE BOX, and it comes from here rather than
    # from the App. It said `vipuna` for a day after the rename — spotted by eye in the
    # checks list, not by a test.
    #
    # A `context` is also an IDENTIFIER: statuses sharing one replace each other, so a
    # changed context leaves any status already posted under the old one unresolvable.
    # Checked before this moved: the one open pull request's `vipuna` status was already
    # terminal, so nothing was left hanging.
    body = {"state": state, "context": context, "description": description}
    if target_url is not None:
        body["target_url"] = target_url
    # TRIED AGAIN AFTER A 5xx OR A LOST ANSWER (`_again`), with nothing to look for first: a status under the same
    # context replaces the one before it, so a second post of the same row is the same row.
    _again(lambda: request("POST", f"/repos/{owner}/{name}/statuses/{target.head_sha}", token=token, body=body),
           what=f"{target.repo}#{target.pr}: the status row's POST")


class InlineReviewNotPosted(RuntimeError):
    """The inline half of a review did not reach GitHub.

    SEPARATE FROM `CommentNotPosted`, because the two lose different things. Without the
    summary a review has no surface at all; without this one the findings are still in
    the summary's prompt block and the reader is still told a review happened. The
    caller catches this and carries on — which is only defensible because the summary
    goes first.
    """


#: WAITS BEFORE EACH FURTHER TRY of a post GitHub failed `transient`ly (`_again`): two more tries, the last five seconds
#: after the first answer. Read when the call is made, so a test sets it.
POST_RETRY_WAITS_S = (1.0, 4.0)
_sleep = time.sleep


def _again(call, *, what: str, left_behind=None):
    """`call()`, made again after each of `POST_RETRY_WAITS_S` while it fails `github.transient`ly; the last failure is
    raised as it came.

    🔴 ONE 500 COST A PAID REVIEW ITS COMMENTS. Measured 2026-11-04: GitHub
    answered 500 to a review's inline batch and, a second later, to its status row; both were one attempt, so two
    findings and the merge-box row never reached a pull request whose review was charged in full.

    THE WAIT IS HERE AND NOT IN `github.request`, whose one rule is that it never sleeps inside a claim. This does, at
    most `sum(POST_RETRY_WAITS_S)` seconds and only after a transient failure, inside a claim the review has held for its
    whole run already; a rate limit is not transient (`github.transient`) and is never waited out here.

    `left_behind`, when given, is asked after EVERY transient failure — before the next try and after the last one —
    because a POST may have done its work behind a 5xx or a lost answer: a second one would do it twice, and after the
    last one the work would stand unreported (a review taken for lost, a draft left to lock the pull request). A
    non-`None` answer is returned in place of the failure. When it cannot tell — it raises GitHub's or the wire's failure
    — the failure in hand is raised and nothing is tried again. Asking after the last failure was this repository's own
    reviewer's catch, on the pull request that added this."""
    from diffox.service.github import ABSORBED_EXCEPTIONS, transient  # noqa: PLC0415

    waits = tuple(POST_RETRY_WAITS_S)
    for attempt in range(len(waits) + 1):
        try:
            return call()
        except BaseException as exc:
            if not transient(exc):
                raise
            last = attempt == len(waits)
            if not last:
                why = str(exc) if isinstance(exc, GitHubError) else type(exc).__name__
                print(f"diffox: {what} failed ({why}); trying again in {waits[attempt]:g}s", file=sys.stderr)
                _sleep(waits[attempt])
            if left_behind is not None:
                try:
                    found = left_behind()
                except (GitHubError, *ABSORBED_EXCEPTIONS):
                    raise exc
                if found is not None:
                    return found
            if last:
                raise


#: How many pages of existing review comments the dedupe reads. A pull request with more
#: than this many is one where an extra duplicate comment is the smaller problem, and an
#: unbounded loop on a customer's pull request is a rate limit we inflicted on ourselves.
_DEDUPE_PAGES = 5


class Standing(NamedTuple):
    """One inline comment this bot has already left, and whether it still carries a button.

    TWO FACTS OFF ONE ROW, RESOLVED ONCE. "A comment is on screen" and "an action is on
    screen" are different questions, and the dedupe used to answer the second with the
    first. They travel together because they come from the same listing row.
    """

    id: int
    #: `True`: GitHub has dropped this comment's anchor. The ```suggestion``` block still
    #: renders as a "Suggested change" diff — it is markdown — and nothing can be
    #: committed from it. `False`: the listing placed it, so its button works.
    #:
    #: 🔴 `None` IS THE THIRD STATE AND IT IS NOT `False`. A row that carries no
    #: coordinates cannot answer the question, and recording that as "live" is the
    #: missing measurement written down as a value — the defect `CLAUDE.md` names twice,
    #: once for `None` versus `0` and once for a record that cannot tell "nothing was
    #: wrong" from "the stage never ran". The two behave alike HERE, because only `True`
    #: moves a button, but a listing that stopped carrying `line` would then read as
    #: entirely live and nothing would ever restore, silently and with no journal line
    #: to say so. Reported by this reviewer on its own pull request.
    stale: "bool | None"


#: Which `Standing` wins a marker two comments share, as a rank rather than a
#: comparison: a comment the listing PLACED beats a dead one, and a dead one beats a row
#: the listing could not answer for. The order matters in that direction because of what
#: each is worth — a live comment is where a reaction can still be read, a dead one is a
#: button this review can move, and an unanswerable one is neither.
#:
#: `setdefault` ordered them by the LISTING instead, and the first repair ordered only two
#: of the three. Both are the same defect: a result that depends on which page a row
#: landed on.
_STANDING_RANK: dict = {False: 2, True: 1, None: 0}


def _stale(row: dict) -> "bool | None":
    """Whether a push has taken this comment's anchor, and its button with it.

    `None` WHEN THE LISTING CANNOT SAY — no coordinates on the row, or an
    `original_line` showing the comment was never anchored at all. Not `False`: see
    `Standing.stale`.

    MEASURED: a comment posted against `5bac8b3` at line 89 came back from this
    listing with `line: null` and `original_line: 89` fifty-five minutes later, because
    the commit in between rewrote that line. Same endpoint the old outcome collector read, and
    the same field pair `comment_lines` is built out of.

    🔴 "CANNOT TELL" IS ITS OWN ANSWER, and that is the whole difference from
    the retired outcome collector, which asked this of the same rows as
    `not root.get("line")`. That one LABELLED a row it already held; this one authorises a
    WRITE, and a listing that simply does not carry `line` would read every standing
    comment as stale and repost the lot — and a tool that floods a pull request gets
    muted. So staleness has to be shown positively: the key present, its value `None`, and
    an `original_line` to prove the comment was anchored at all. Everything short of that
    is `None` rather than `False` — an unanswerable row is not a live one, and this
    paragraph said it was until the reviewer read the two halves of the same change
    against each other. Read with `in`, because an absent key is not a `None` value.
    """
    if "line" not in row or "original_line" not in row:
        return None
    if row["original_line"] is None:
        return None
    return row["line"] is None


def existing_inline(target: ReviewTarget, *, token: str, request=None,
                    bot_id: Optional[int] = None) -> dict:
    """`{fingerprint: Standing}` for the inline comments this bot already left.

    🔴 THE AUTHOR IS CHECKED WHEN `bot_id` IS KNOWN, for `_written_by`'s reason: the
    marker is public, so anyone with comment permission could paste one onto a diff line
    and the next review would read the finding as "already on screen" — off the diff, out
    of the findings section, its row hung on the stranger's comment and the stranger's
    reactions recorded as the finding's. `existing_comment` already refused that;
    this listing did not ask who wrote the row. With no `bot_id` the listing is
    read as before, which is the direction that dedupes rather than floods.

    THE DEDUPE KEY IS THE MARKER, not the text. A re-review phrases the same defect
    differently — the engine has real draw variance — so matching on the body would post
    a second comment for a finding the reader has already seen. The fingerprint is
    derived from file, snippet and category, so it survives a rewording.

    NOTHING IS DELETED, ever. `review-pr.yml` recorded what reconciliation cost: reviewdog
    removed the comment of a finding that stopped applying and took ten unharvested
    adjudications with it. Skipping a repost is the same outcome without the loss.

    🔴 THE LIVE COMMENT WINS A SHARED MARKER — BY RANK, NOT BY A SWAP. Once
    a stale anchor can be given a fresh one, two comments carry one fingerprint — the dead
    one and the one that replaced it — and this listing returns them oldest first, so the
    first seen is the DEAD one. `_record_inline_ids` would hang the finding's row on a
    comment nobody can react to any more, and every 👍/👎 on the live one would go
    unharvested: the button back and the outcome loop cut, which is a worse trade than the
    dead button was. `_STANDING_RANK` is the whole rule, and it is a rank because the
    listing's order is not ours to choose: a pairwise "a stale one is displaced by a live
    one" left `[unknown, live]` keeping the unknown and `[unknown, stale]` hiding a
    movable dead button, which is the same coin-flip one ordering further out. Among
    equals the first still wins.
    """
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    from diffox.comment.fingerprint import last_match  # noqa: PLC0415

    owner, name = target.split()
    found: dict[str, Standing] = {}
    foreign = 0
    for page in range(1, _DEDUPE_PAGES + 1):
        _status, body = request(
            "GET",
            f"/repos/{owner}/{name}/pulls/{target.pr}/comments"
            f"?per_page={_PAGE}&page={page}",
            token=token,
        )
        rows = body.get("items") if isinstance(body, dict) else None
        if not rows:
            break
        for row in rows:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            marker = last_match(row.get("body") or "")
            if not marker:
                continue
            if bot_id is not None and not _written_by(row, bot_id):
                # 🔴 COUNTED AND SAID, NOT DROPPED IN SILENCE. A marker is public, so a
                # row carrying one that is not ours is either a paste (the hole this
                # check closes) or a shape we cannot attribute — a `user` the API did not
                # send. Both end the same way here, and a run of them is the signal that
                # this filter, rather than the readers, is what emptied the listing.
                foreign += 1
                continue
            standing = Standing(row["id"], _stale(row))
            # ONE RANK, NOT A PAIRWISE SWAP — see `_STANDING_RANK`. Written as
            # `found.stale is True and standing.stale is False` this handled exactly one
            # of the six orderings and put the coin-flip back in the other five.
            if (marker not in found
                    or _STANDING_RANK[standing.stale] > _STANDING_RANK[found[marker].stale]):
                found[marker] = standing
        if len(rows) < _PAGE:
            break
    if foreign:
        print(f"diffox: {foreign} marker comment(s) on {target.repo}#{target.pr} are not "
              f"ours and were not read as a finding already on screen", file=sys.stderr)
    return found


def post_inline_review(target: ReviewTarget, *, token: str, commit_id: str,
                       comments: list, body: "str | None" = None,
                       request=None) -> "tuple[int, str | None] | None":
    """Post the findings as ONE review. Returns `(review id, node id)`, or None if there is none.

    BOTH IDS, BECAUSE A LATER ROUND NEEDS EACH: the number is what `update_review_body` and
    `remove_review` take over REST, and the node id is what `minimize` takes over GraphQL —
    a review's node id is not derivable from its number, so the post is the moment both are
    in hand. `None` is "no review to name" (no comments, or a 2xx that named none), and the
    node id inside the pair is `None` when GitHub's answer carried none.

    `event: COMMENT`, and the other two are not options. `APPROVE` and `REQUEST_CHANGES`
    are verdicts on the pull request itself, and `CLAUDE.md` is explicit that this bot
    must never gate a merge: precision measures agreement with a human reviewer, not
    correctness, and measured user-facing wrongness is 10.2%.

    🔴 `body` IS WHAT KEEPS THE BLOCK FROM BEING HEADLESS. The summary is a TIMELINE
    comment and these are a REVIEW, and GitHub orders the timeline by time — so anything
    posted in the ~100 seconds between them slides in between. On this repository
    another review bot does, every time, and the second block arrived with no heading at all: a
    bare "diffox reviewed" above a list of diff comments. A review's body renders as that
    block's own opening line, and nothing can slide INSIDE a review.

    THE SUMMARY DOES NOT MOVE HERE, and that is a decision rather than timidity.
    `existing_comment` scans TIMELINE comments for the marker and this head's sha to
    refuse a second post — the duplicate guard —
    and `thumbs` reads reactions from `/issues/comments/{id}`, which a review body does
    not have in the REST API at all. Moving the summary would take both with it, for a
    change whose whole purpose is how one block LOOKS. (Inside `DIFFOX_ONE_BLOCK_REPOS` the
    summary IS the body — `service/block` passes it here — and those two readers are told:
    the duplicate guard asks the block, `handler._block_for_the_guard`, and the summary's
    reaction scan skips a round published into one, `records.record_published_in_block`.)

    `commit_id` IS REQUIRED BY US even though GitHub defaults it. The default is whatever
    the head is at the moment of the call, and a push that landed while the review ran
    would anchor every comment to code the engine never read.
    """
    if not comments:
        return None
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    from diffox.comment.placement import is_file_level  # noqa: PLC0415
    from diffox.service.github import ABSORBED_EXCEPTIONS, GitHubError  # noqa: PLC0415

    # 🔴 A COMMENT ON A FILE CANNOT RIDE IN THE BATCH, and it was tried rather than read:
    # `subject_type` beside `path` in `comments[]` is a 422 for the whole call — "Field is
    # not defined on DraftPullRequestReviewComment".
    # So a review that carries one is built in three steps instead (`_with_file_threads`),
    # and a review that carries none is the ONE call it has always been.
    on_files = [c for c in comments if is_file_level(c)]
    if on_files:
        return _with_file_threads(
            target, token=token, commit_id=commit_id, body=body, request=request,
            on_lines=[c for c in comments if not is_file_level(c)], on_files=on_files)

    # `body` OMITTED WHEN THERE IS NONE, not sent as `""`. An empty body renders as an
    # empty paragraph above the comments, which is the headless block again with an extra
    # blank line.
    sent = {"commit_id": commit_id, "event": "COMMENT", "comments": comments,
            **({"body": body} if body else {})}
    try:
        _status, payload = _create_review(target, sent, token=token, request=request)
    except GitHubError as exc:
        # THE COUNT IS IN THE MESSAGE. The batch is all-or-nothing, so a 422 with no size
        # beside it reads as one bad comment when it may be twenty.
        raise InlineReviewNotPosted(
            f"{target.repo}#{target.pr}: {len(comments)} inline comment(s) were refused "
            f"as one batch ({exc})") from exc
    except ABSORBED_EXCEPTIONS as exc:
        # 🔴 A CONNECTION LOST AFTER THE REQUEST WAS SENT IS NOT A `GitHubError`.
        # `github.request` wraps a status and an unreachable host; a read that times out,
        # a reset and an answer cut short come out as themselves, which is why its other
        # callers catch `(GitHubError, OSError)`. This one caught `GitHubError` alone and
        # its caller catches `InlineReviewNotPosted` alone, so a timeout on the slowest
        # endpoint of the review escaped a delivery whose summary was already published
        # and charged. `ABSORBED_EXCEPTIONS` is the wire's half of that family and not
        # this code's own mistakes — `pull_title` carries the rule that sorts them.
        #
        # WHETHER GITHUB TOOK THE BATCH IS NOT KNOWN HERE, and the message does not
        # pretend to: `_record_inline_ids` reads back what is standing either way. BY
        # CLASS AND NOT BY TEXT, because a socket error's message can name a host.
        raise InlineReviewNotPosted(
            f"{target.repo}#{target.pr}: {len(comments)} inline comment(s) were sent as "
            f"one batch and the answer never arrived ({type(exc).__name__})") from exc
    return _named(payload)


def _named(payload) -> "tuple[int, str | None] | None":
    """A review's `(id, node_id)` out of what GitHub answered a post with, or `None`."""
    review_id = payload.get("id") if isinstance(payload, dict) else None
    if not review_id:
        return None
    node = payload.get("node_id")
    return review_id, node if isinstance(node, str) and node else None


def _reviews_path(target: ReviewTarget) -> str:
    owner, name = target.split()
    return f"/repos/{owner}/{name}/pulls/{target.pr}/reviews"


#: THREE READ-ONLY HELPERS UNDER PUBLIC NAMES, for a caller outside this module that reads a pull request the way this
#: module does (a cleanup script): one function each, so the two names cannot come to answer differently.
every_row, written_by, reviews_path = _every_row, _written_by, _reviews_path


def _create_review(target: ReviewTarget, sent: dict, *, token: str, request) -> tuple:
    """`POST …/reviews` once — and once more if a review of ours was left half-built.

    🔴 A PENDING REVIEW NOBODY SUBMITTED LOCKS THE PULL REQUEST AGAINST EVERY LATER ONE.
    GitHub allows an author one pending review per pull request and answers the next
    `POST` with 422 "User can only have one pending review per pull request" — for a
    draft and for a finished `event: COMMENT` review alike. `_with_file_threads` opens a
    pending review and submits it two calls later, and a worker restarted between the two
    is a supported situation (the deploy runbook); what it leaves is invisible to
    every reader and would turn every later review of that pull request into a summary
    with no inline comments, with a journal line that reads like one bad line number.

    SO A 422 IS ASKED ABOUT BEFORE IT IS BELIEVED. `GitHubError` carries the status and
    never the body, so the sentence above cannot be read here; what can be read is
    whether a pending review of ours exists. One is discarded and the call is made again,
    once. None found means the 422 was about the comments, and it is raised as it came.

    BOTH DOORS GO THROUGH HERE, the one-call review as well: it never creates a pending
    review and is locked out by one all the same.

    AND A 5xx OR A LOST ANSWER IS TRIED AGAIN (`_again`), after asking what the failed call
    left behind: the door with no `event` may have left a PENDING review, which is discarded
    as the 422 below discards one; the one-call door may have posted the review after all,
    which is looked for (`_posted_anyway`) and answered rather than posted twice. Neither is
    tried again when what it left cannot be told: a draft still standing would meet the
    retry as the lock above.
    """
    from diffox.service.github import GitHubError, RateLimited  # noqa: PLC0415

    path = _reviews_path(target)

    def left_behind():
        if "event" not in sent:
            # RAISING IS `_again`'S "CANNOT TELL", and the failure in hand leaves without another try.
            if _discard_pending(target, token=token, request=request) is None:
                raise GitHubError(f"{target.repo}#{target.pr}: whether the failed draft left a pending review "
                                  "is not known")
            return None
        return _posted_anyway(target, sent, token=token, request=request)

    def post():
        return _again(lambda: request("POST", path, token=token, body=sent),
                      what=f"{target.repo}#{target.pr}: the review's POST", left_behind=left_behind)

    try:
        return post()
    except RateLimited:
        raise
    except GitHubError as exc:
        if exc.status != 422 or not _discard_pending(target, token=token, request=request):
            raise
    return post()


def _posted_anyway(target: ReviewTarget, sent: dict, *, token: str, request) -> "tuple | None":
    """The review a failed one-call POST may have made all the same, as `(200, row)`, or `None` when none is listed.

    BY WHAT WAS SENT, BECAUSE THE AUTHOR'S ID IS NOT IN HAND HERE (`our_bot_id` needs the App's JWT): a review by a Bot
    account, not pending, on the commit sent, with the body sent byte for byte. A person cannot post as a Bot, and the
    body is this round's own; a match is this call's review. A POST WITH NO BODY IS NOT MATCHED — an earlier review of
    the same commit would pass for it — and neither is a listing that cannot be read whole: both raise, which `_again`
    reads as "cannot tell" and answers by trying nothing again."""
    body = sent.get("body")
    if not body:
        raise GitHubError(f"{target.repo}#{target.pr}: a review with no body cannot be told from an earlier one")
    try:
        rows = _every_row(target, _reviews_path(target), token=token, request=request, max_pages=_DEDUPE_PAGES,
                          what="review listing")
    except CommentListingTruncated as exc:
        raise GitHubError(str(exc)) from exc
    for row in reversed(rows):
        user = row.get("user") if isinstance(row.get("user"), dict) else {}
        if (user.get("type") == "Bot" and row.get("state") != "PENDING" and row.get("id")
                and row.get("commit_id") == sent.get("commit_id") and row.get("body") == body):
            return 200, row
    return None


def _discard_pending(target: ReviewTarget, *, token: str, request) -> "int | None":
    """Delete the pending reviews this token can see on the pull request. Answers how many, or `None` when it could not
    tell and discarded nothing: the listing could not be read, or the review it named could not be deleted.

    WHATEVER IS LISTED AS `PENDING` IS OURS: GitHub shows a pending review to its author
    and to nobody else, so the listing under an installation token cannot name a
    reader's draft. Nothing a reader can see is removed — a pending review has never been
    on screen.

    RAISES NOTHING. It runs inside a refusal that is already being handled, and what it
    cannot do is said in the journal: zero is "there was nothing to discard", `None` is
    "whether there was is not known", and the caller raises the refusal it already holds.
    THE TWO ANSWERS USED TO BE ONE, zero, and a retry cannot do without telling them apart:
    a draft still standing meets it as the one-pending-review lock (`_create_review`).
    """
    from diffox.service.github import ABSORBED_EXCEPTIONS, GitHubError  # noqa: PLC0415

    path = _reviews_path(target)
    discarded = 0
    try:
        for page in range(1, _DEDUPE_PAGES + 1):
            _status, listed = request("GET", f"{path}?per_page={_PAGE}&page={page}",
                                      token=token)
            rows = listed.get("items") if isinstance(listed, dict) else None
            if not rows:
                break
            for row in rows:
                if (isinstance(row, dict) and row.get("state") == "PENDING"
                        and row.get("id")):
                    request("DELETE", f"{path}/{int(row['id'])}", token=token)
                    discarded += 1
            if len(rows) < _PAGE:
                break
    except (GitHubError, *ABSORBED_EXCEPTIONS) as exc:
        why = str(exc) if isinstance(exc, GitHubError) else type(exc).__name__
        print(f"diffox: a pending review on {target.repo}#{target.pr} could not be "
              f"discarded ({why})", file=sys.stderr)
        if not discarded:
            return None
    if discarded:
        print(f"diffox: discarded {discarded} half-built pending review(s) on "
              f"{target.repo}#{target.pr}", file=sys.stderr)
    return discarded


_ADD_FILE_THREAD = """
mutation($review: ID!, $path: String!, $body: String!) {
  addPullRequestReviewThread(input: {pullRequestReviewId: $review, path: $path,
                                     subjectType: FILE, body: $body}) {
    thread { id }
  }
}
"""


def _add_file_thread(review_node: str, path: str, body: str, *, token: str,
                     request) -> bool:
    """Add one comment about a FILE to a pending review. `False` when GitHub declined it.

    GRAPHQL, BECAUSE REST HAS NO DOOR FOR THIS INSIDE A REVIEW (`post_inline_review`).
    `addressed._graphql` is the one place this package turns a GraphQL refusal — an HTTP
    200 carrying `errors` — into a `GitHubError`, so it is called rather than rewritten.

    🔴 A FILE THE PULL REQUEST DOES NOT CARRY IS DECLINED WITHOUT AN ERROR: the answer is
    `{"addPullRequestReviewThread": {"thread": null}}`, a 200 with no `errors` at all
    (tried with a path outside the diff, 2026-10-12). Read as success, the finding would
    be on no surface and counted as placed. So the thread's own id is what is believed.
    """
    from diffox.service.addressed import _graphql  # noqa: PLC0415

    data = _graphql(_ADD_FILE_THREAD, {"review": review_node, "path": path, "body": body},
                    token=token, request=request)
    added = data.get("addPullRequestReviewThread")
    thread = added.get("thread") if isinstance(added, dict) else None
    return isinstance(thread, dict) and bool(thread.get("id"))


def _with_file_threads(target: ReviewTarget, *, token: str, commit_id: str,
                       on_lines: list, on_files: list, body: "str | None",
                       request) -> "tuple[int, str | None] | None":
    """One review carrying comments on lines AND on files. Returns `(review id, node id)`.

    THREE STEPS WHERE THE ORDINARY REVIEW IS ONE, tried end to end on a merged pull
    request before it was written:
    the line comments go up as a PENDING review (the same batch with no `event`, and an
    empty batch is accepted), each file comment is added to it, and the review is
    submitted with the heading. ONE BLOCK AND ONE NOTIFICATION, which is the reason it is
    not the simpler thing — a file comment posted on its own is a second review block,
    under a first one whose heading counts a finding it does not show.

    WHAT EACH FAILURE COSTS, and none of them may cost more than the ordinary refusal:
    - the pending review is refused: nothing was created, raised as that refusal;
    - a file comment is refused or declined: said in the journal, and the review still
      goes up with the rest. That finding is then in the summary's table and prompt
      block only — where every finding of a refused batch has always been;
    - nothing at all could be added to an empty review: it is discarded rather than
      submitted as a heading over no comments;
    - the submit is refused, or anything at all is raised once the pending review
      exists: it is discarded, so it cannot lock the pull request (`_create_review`).
      GitHub's refusal and the wire's failure leave as `InlineReviewNotPosted`; a
      mistake of this code's own leaves as itself.
    """
    from diffox.service.github import ABSORBED_EXCEPTIONS, GitHubError  # noqa: PLC0415

    path = _reviews_path(target)
    total = len(on_lines) + len(on_files)
    try:
        # NO `event` IS WHAT MAKES IT PENDING. Nothing is on screen and nobody is
        # notified until the submit below.
        _status, draft = _create_review(
            target, {"commit_id": commit_id, "comments": on_lines},
            token=token, request=request)
    except GitHubError as exc:
        # A REFUSAL THAT IS NOT A 422 MAY HAVE LEFT A DRAFT, as a lost answer may (the branch below): asked for and
        # discarded before this leaves. A 422 has been asked about already (`_create_review`).
        if exc.status != 422:
            _discard_pending(target, token=token, request=request)
        raise InlineReviewNotPosted(
            f"{target.repo}#{target.pr}: {total} inline comment(s) were refused "
            f"as one batch ({exc})") from exc
    except ABSORBED_EXCEPTIONS as exc:
        # WHETHER GITHUB TOOK IT IS NOT KNOWN (`post_inline_review` says the same of its
        # one call) — and here the thing it may have taken is a PENDING review, with no
        # id to discard it by. So the listing is asked before this leaves.
        _discard_pending(target, token=token, request=request)
        raise InlineReviewNotPosted(
            f"{target.repo}#{target.pr}: {total} inline comment(s) were sent as a "
            f"pending review and the answer never arrived ({type(exc).__name__})") from exc
    review_id = draft.get("id") if isinstance(draft, dict) else None
    node = draft.get("node_id") if isinstance(draft, dict) else None
    if not review_id or not node:
        # A 2xx THAT DOES NOT NAME WHAT IT CREATED. There may be a pending review behind
        # it and there is no id to submit or discard it by, so the listing is asked.
        _discard_pending(target, token=token, request=request)
        raise InlineReviewNotPosted(
            f"{target.repo}#{target.pr}: {total} inline comment(s) not posted — the "
            f"pending review came back without an id")

    # 🔴 FROM HERE A PENDING REVIEW EXISTS, AND NOTHING MAY LEAVE THIS FUNCTION WITHOUT
    # SUBMITTING OR DISCARDING IT — whatever was raised.
    #
    # WHAT LEAVES AS `InlineReviewNotPosted` IS GITHUB'S REFUSAL AND THE WIRE'S FAILURE,
    # the two `post_inline_review` absorbs at its one-call door: `github.request` wraps a
    # status and an unreachable host, and a read that times out comes out as itself
    # (`github.ABSORBED_EXCEPTIONS`). The caller catches that one type and nothing else,
    # past the point where a retry is safe. A MISTAKE OF THIS CODE'S OWN is discarded
    # after like everything else and then raised as what it is — `pull_title` carries
    # the rule that sorts the two, and hiding it here would be the selector that rule
    # refuses.
    added = 0
    try:
        for comment in on_files:
            try:
                if _add_file_thread(str(node), comment["path"], comment["body"],
                                    token=token, request=request):
                    added += 1
                else:
                    print(f"diffox: {target.repo}#{target.pr}: GitHub declined a file "
                          f"comment on a file it does not carry in this pull request",
                          file=sys.stderr)
            except GitHubError as exc:
                print(f"diffox: {target.repo}#{target.pr}: a file comment was refused "
                      f"({exc})", file=sys.stderr)
        if on_lines or added:
            request("POST", f"{path}/{int(review_id)}/events", token=token,
                    body={"event": "COMMENT", **({"body": body} if body else {})})
    except (GitHubError, *ABSORBED_EXCEPTIONS) as exc:
        _discard_review(target, review_id, token=token, request=request)
        # A `GitHubError` carries nothing that needs redacting; a socket error is named
        # BY CLASS AND NOT BY TEXT, because its message can name a host.
        why = str(exc) if isinstance(exc, GitHubError) else type(exc).__name__
        raise InlineReviewNotPosted(
            f"{target.repo}#{target.pr}: {len(on_lines) + added} inline comment(s) "
            f"were built and the review could not be completed ({why})") from exc
    except BaseException:
        _discard_review(target, review_id, token=token, request=request)
        raise
    if not on_lines and not added:
        _discard_review(target, review_id, token=token, request=request)
        raise InlineReviewNotPosted(
            f"{target.repo}#{target.pr}: {len(on_files)} file comment(s) and none "
            f"accepted — nothing to post")
    if added != len(on_files):
        print(f"diffox: {target.repo}#{target.pr}: {added} of {len(on_files)} file "
              f"comment(s) posted", file=sys.stderr)
    return review_id, str(node)


def _discard_review(target: ReviewTarget, review_id, *, token: str, request) -> bool:
    """Delete one pending review of ours, by id. `False`, and a journal line, if it stays.

    A REVIEW THAT STAYS IS NOT LOST TRACK OF: the next review of the pull request meets
    it as a 422 and `_create_review` discards it then.
    """
    from diffox.service.github import ABSORBED_EXCEPTIONS, GitHubError  # noqa: PLC0415

    try:
        request("DELETE", f"{_reviews_path(target)}/{int(review_id)}", token=token)
    except (GitHubError, *ABSORBED_EXCEPTIONS) as exc:
        why = str(exc) if isinstance(exc, GitHubError) else type(exc).__name__
        print(f"diffox: pending review {review_id} on {target.repo}#{target.pr} could "
              f"not be discarded ({why}) — the next review of it will", file=sys.stderr)
        return False
    return True


def update_review_body(target: ReviewTarget, review_id: int, body: str, *, token: str,
                       request=None) -> None:
    """Rewrite the body of a SUBMITTED review. Raises what GitHub said.

    `PUT …/reviews/{id}` answers 200 on a review that is already on screen and rewrites its
    heading in place (tried rather than read);
    the inline comments under it are untouched.

    NOT SWALLOWED HERE, `edit_comment`'s reason: what a refused edit costs is the caller's to
    decide, and a round with no block it can edit falls back to posting one.
    """
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    request("PUT", f"{_reviews_path(target)}/{int(review_id)}", token=token,
            body={"body": body})


def delete_review_comment(target: ReviewTarget, comment_id: int, *, token: str,
                          request=None) -> None:
    """Remove one inline REVIEW comment. A comment already gone is removed; anything else raises.

    `/pulls/comments/`, which is a different table and id space from `delete_comment`'s
    `/issues/comments/`: the wrong one answers 404, and 404 is success here.
    """
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    owner, name = target.split()
    try:
        request("DELETE", f"/repos/{owner}/{name}/pulls/comments/{int(comment_id)}", token=token)
    except GitHubError as exc:
        if exc.status != 404:
            raise


def remove_review(target: ReviewTarget, review_id: int, comment_ids: list, *, token: str,
                  request=None, emptied: bool = False) -> bool:
    """Take a submitted review off the pull request. `True` only when GitHub says it is gone.

    GITHUB HAS NO DELETE FOR A SUBMITTED REVIEW — REST answers 422 and so does GraphQL ("Can
    not delete a non-pending pull request review") — so a review goes when it has nothing left to
    be: no body and no comment (tried rather than read, step by step). The ORDER is the whole call:

    1. the body is emptied while a comment still stands (200);
    2. each comment is deleted, and the review is gone with the last one;
    3. the review is read back, and 404 is the only answer that means "removed".

    🔴 EMPTYING THE BODY AFTER THE COMMENTS IS REFUSED, and leaves a review that can never go:
    `PUT` with an empty body answers 422 "Body required for pull request reviews that are
    comments or requesting changes" once no comment is left, and the review
    stays on the page with a heading and nothing under it. So a body that could not be emptied
    stops the removal BEFORE it touches a comment — the block stays whole and the caller is told.
    AN EMPTY `comment_ids` ANSWERS `False` BEFORE ANY WRITE: the review may well have comments the
    caller did not list, and a `PUT` that erased the body of a block whose comments all stand would
    change the page in a call that then reports it did nothing. So `False` before the first write —
    this refusal, and a `PUT` GitHub refused — leaves the block as it was; past it, how far the
    removal went is the journal's to say.

    🔴 `emptied` IS A CALLER WHOSE OWN WRITE ALREADY DID STEP 1, and then step 1 is not sent: a body
    already emptied takes NO edit at all — not "" again, not a pointer — GitHub answers 422 "Could not
    edit a review with a missing body."
    That second `PUT` is what stopped a move (2026-10-22) before its first DELETE, and left every
    finding on the page twice. A move empties the body itself, after its readings and before its
    retirements (`block._move`), so the call it makes here is steps 2 and 3 alone.

    NOT INFERRED FROM THE CALLS THAT SUCCEEDED. Every write may have been a 200 or a 204 and the
    review still stand, so the read at the end decides, and an answer that is neither "there" nor
    "gone" is not "gone". RAISES NOTHING THAT A ROUND COULD PAY FOR: each refusal is a journal
    line and the answer is `False`; one comment that cannot be deleted does not strand the ones
    after it.
    """
    from diffox.service.github import ABSORBED_EXCEPTIONS, request as default_request  # noqa: PLC0415

    if request is None:
        request = default_request

    path = f"{_reviews_path(target)}/{int(review_id)}"
    where = f"review {review_id} on {target.repo}#{target.pr}"
    if not comment_ids:
        print(f"diffox: {where} not removed — no comment was named to delete"
              + ("" if emptied else ", and its body cannot be emptied safely with none")
              + "; nothing was sent", file=sys.stderr)
        return False
    if not emptied:
        try:
            request("PUT", path, token=token, body={"body": ""})
        except (GitHubError, *ABSORBED_EXCEPTIONS) as exc:
            # A 404 here is a review somebody removed first, and the read below says so.
            if not (isinstance(exc, GitHubError) and exc.status == 404):
                why = str(exc) if isinstance(exc, GitHubError) else type(exc).__name__
                print(f"diffox: {where} not emptied ({why}) — its {len(comment_ids)} comment(s) stay: "
                      f"a body that cannot be emptied first cannot be emptied after", file=sys.stderr)
                return False
    for comment_id in comment_ids:
        try:
            delete_review_comment(target, comment_id, token=token, request=request)
        except (GitHubError, *ABSORBED_EXCEPTIONS) as exc:
            why = str(exc) if isinstance(exc, GitHubError) else type(exc).__name__
            print(f"diffox: comment {comment_id} of {where} could not be deleted ({why})",
                  file=sys.stderr)
    try:
        request("GET", path, token=token)
    except GitHubError as exc:
        if exc.status == 404:
            return True
        print(f"diffox: {where} could not be read back after its removal ({exc})",
              file=sys.stderr)
        return False
    except ABSORBED_EXCEPTIONS as exc:
        print(f"diffox: {where} could not be read back after its removal "
              f"({type(exc).__name__})", file=sys.stderr)
        return False
    print(f"diffox: {where} still stands after its body was emptied and its "
          f"{len(comment_ids)} named comment(s) were deleted", file=sys.stderr)
    return False


_MINIMIZE = """
mutation($id: ID!, $classifier: ReportedContentClassifiers!) {
  minimizeComment(input: {subjectId: $id, classifier: $classifier}) {
    minimizedComment { isMinimized }
  }
}
"""


def minimize(target: ReviewTarget, node_id: str, *, token: str, classifier: str = "RESOLVED",
             request=None) -> bool:
    """Minimize one inline comment or one review. `False` and a journal line if GitHub did not.

    ONE MUTATION FOR BOTH SUBJECTS: `minimizeComment` took a `PullRequestReviewComment` and a
    `PullRequestReview` alike (tried rather than read), so `node_id` is either.

    🔴 THE COMMENT'S OWN `isMinimized` IS WHAT IS BELIEVED, `_add_file_thread`'s reason: a refusal
    is an HTTP 200 carrying `errors` (`addressed._graphql` turns that into a `GitHubError`), and a
    200 with a null `minimizedComment` and no `errors` at all would otherwise read as a comment
    that is folded. Only GitHub's refusal and the wire's failure are absorbed
    (`github.ABSORBED_EXCEPTIONS`); a mistake of this code's own is raised as itself.
    """
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    from diffox.service.addressed import _graphql  # noqa: PLC0415
    from diffox.service.github import ABSORBED_EXCEPTIONS  # noqa: PLC0415

    call = f"minimizeComment {node_id} ({classifier}) on {target.repo}#{target.pr}"
    try:
        data = _graphql(_MINIMIZE, {"id": node_id, "classifier": classifier}, token=token,
                        request=request)
    except (GitHubError, *ABSORBED_EXCEPTIONS) as exc:
        why = str(exc) if isinstance(exc, GitHubError) else type(exc).__name__
        print(f"diffox: {call} refused ({why})", file=sys.stderr)
        return False
    answered = data.get("minimizeComment")
    folded = answered.get("minimizedComment") if isinstance(answered, dict) else None
    if isinstance(folded, dict) and folded.get("isMinimized") is True:
        return True
    print(f"diffox: {call} did not minimize it (GitHub answered without a minimized comment)",
          file=sys.stderr)
    return False
