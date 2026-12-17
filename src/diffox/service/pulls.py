"""One GitHub call, asked for different reasons: what is the head, has it moved, and — once
a head has moved — where the pull request stands now (`reviewable_now`).

TWO DESIGN RULES, ONE REQUEST. Design §6.3 needs a head SHA for a MENTION, whose payload
carries none. Design §6.4 needs a freshness check immediately before publishing, because
the head may have moved while the review ran. Both are `GET /repos/{owner}/{repo}/pulls/
{number}` reading `head.sha`, so they are one function asked at two moments rather than
two functions that would drift about what "the head" means.

WHY THE FRESHNESS CHECK EXISTS AT ALL, AND WHY IT IS THIS SERVICE'S PROBLEM AND NOT
GITHUB'S. In Actions this came free: `concurrency: cancel-in-progress` killed the older
run. A queue worker has no cancellation — a claimed delivery runs to the end — and since
a finding comment is never deleted, N
fast pushes would otherwise leave N sets of findings describing N stale commits. That
is the flooding CLAUDE.md refuses: "a tool that floods a pull request gets muted, and a
muted tool's recall is worth nothing."

A SEPARATE MODULE FROM `identity`, ON PURPOSE. `identity` imports nothing but the
standard library and `verify._field`. Reading a pull request is a network call; putting
it in the same file would make the pure parser the thing that reaches the internet.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

from diffox.service.identity import ReviewTarget, head_of, target_of


class HeadUnreadable(RuntimeError):
    """GitHub answered, and the answer had no usable `head.sha`.

    Distinct from `github.GitHubError` for `TokenExchangeFailed`'s reason: "the call
    failed" is worth retrying and "the answer is not one we can use" is not.
    """


def _pull(target: ReviewTarget, *, token: str, request=None) -> dict:
    """The pull request as GitHub reports it right now. One call, two answers."""
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415
    owner, name = target.split()
    _status, payload = request(
        "GET", f"/repos/{owner}/{name}/pulls/{target.pr}", token=token
    )
    return payload


def _head_in(target: ReviewTarget, payload: dict) -> str:
    """The head SHA one answer names, or `HeadUnreadable` — read once here for `head_sha` and `moved`, which ask it
    of the same object for two reasons."""
    sha = (payload.get("head") or {}).get("sha")
    if not isinstance(sha, str) or not sha:
        raise HeadUnreadable(
            f"{target.repo}#{target.pr} answered without a head sha; a review with no "
            "commit to anchor to would publish against whatever HEAD happens to be"
        )
    return sha


def is_draft(pull: object) -> bool:
    """Is this pull request — a webhook's `pull_request` or the API's answer, one shape — a draft: `draft` is `true`.

    `is True` AND NOT TRUTHINESS, AND AN ABSENT FLAG IS "NOT A DRAFT": §4.2 says "`pull_request.draft == true` ise
    atlanır", and that direction reviews a draft by mistake rather than reviewing nothing at all. ONE READING FOR
    EVERY PLACE THAT DECIDES ABOUT DRAFTS — the router that leaves a draft's push unreviewed (`webhook.route_of`),
    `reviewable_now`, and the retarget's row that says whether the next push is reviewed (`handler._base_changed_line`)
    — because a draft one of them reviews and another calls unreviewed is two answers to one question."""
    return isinstance(pull, dict) and "draft" in pull and pull["draft"] is True


def _saw(seen: Optional[dict], payload: dict) -> None:
    """What one answer says besides its head, for a caller that hands `seen` in: `seen["base_ref"]`, the base branch it
    names, `seen["draft"]`, whether it is a draft (`is_draft`), and `seen["opened_by"]`, the `user.login` of the
    account that opened it, AS THE ANSWER SPELLS IT — the router's predicate reads it (`webhook.is_a_dependency_bot`),
    and this module does not import the front door. Each is written only when the answer names it, so a caller reads
    them with `in` and an absent key is "not named", never a value."""
    if seen is None:
        return
    base = (payload.get("base") or {}).get("ref")
    if isinstance(base, str) and base:
        seen["base_ref"] = base
    if "draft" in payload:
        seen["draft"] = is_draft(payload)
    user = payload.get("user")
    if isinstance(user, dict) and "login" in user:
        seen["opened_by"] = user["login"]


def words_now(target: ReviewTarget, *, token: str, request=None) -> "tuple[str, Optional[str]]":
    """`(title, body)` as GitHub shows them RIGHT NOW — `body` `None` for one the author left empty, the way a payload's
    `null` reads (`identity.target_of`). An answer with no title is `HeadUnreadable`: GitHub gives every pull request
    one, so its absence is an answer whose shape moved, and a caller reading the words keeps the copy it had."""
    payload = _pull(target, token=token, request=request)
    title = payload.get("title") if isinstance(payload, dict) else None
    if not isinstance(title, str):
        raise HeadUnreadable(f"{target.repo}#{target.pr} answered without a title")
    body = payload.get("body")
    return title, body if isinstance(body, str) else None


def head_sha(target: ReviewTarget, *, token: str, request=None) -> str:
    """The pull request's head SHA as GitHub reports it RIGHT NOW.

    `request` is injected so this is testable without a network; the default is
    `github.request`, imported inside the function because it is behind the `service`
    extra and this module is imported by things that may not have it.
    """
    return _head_in(target, _pull(target, token=token, request=request))


def resolved(target: ReviewTarget, *, token: str, request=None,
             seen: Optional[dict] = None) -> ReviewTarget:
    """`target` with `head_sha` AND `base_ref` filled in, asking GitHub only if either is
    missing — and, when it asks, `head_ref` and `cross_repository` from the same answer
    (`identity.head_of`), each only where the target had none, as the base is.

    THE CALL IS SKIPPED ONLY WHEN THE PAYLOAD ALREADY NAMED BOTH, and skipping is not
    just an optimisation. A `pull_request` delivery names the head the EVENT was about;
    re-reading it here would silently review a newer commit than the one that triggered
    the delivery, and `reviews_one_per_head_sha` would then let the same push be reviewed
    twice under two different SHAs. The freshness check below is the place where a moved
    head is supposed to be noticed — as a REFUSAL, not as a quiet substitution.

    A `pull_request` payload carries both fields, so that delivery reaches GitHub not at
    all. A mention carries neither, and ONE call fills both: asking twice for one object
    is two chances for the answers to disagree about which revision they describe.

    AND WHAT THE SAME ANSWER SAYS BESIDES, for a caller that hands `seen` in (`_saw`): written
    only when this function asks, so a caller that blanked both fields to make it ask — a
    retarget's job (`handler._base_changed`), which reads the draft flag and the author there —
    gets them from the one read.
    """
    if target.head_sha is not None and target.base_ref is not None:
        return target
    # ONE CALL FILLS BOTH. A mention names neither a commit nor a base, and asking twice
    # for one object is two chances for them to disagree about which revision they
    # describe.
    payload = _pull(target, token=token, request=request)
    _saw(seen, payload)
    sha = (payload.get("head") or {}).get("sha")
    base = (payload.get("base") or {}).get("ref")
    if target.head_sha is None and (not isinstance(sha, str) or not sha):
        raise HeadUnreadable(
            f"{target.repo}#{target.pr} answered without a head sha; a review with no "
            "commit to anchor to would publish against whatever HEAD happens to be"
        )
    if target.base_ref is None and (not isinstance(base, str) or not base):
        raise HeadUnreadable(
            f"{target.repo}#{target.pr} answered without a base ref; diffing against the "
            "clone's default branch instead would review the base branch's own commits "
            "as if this author had written them"
        )
    head_ref, cross_repository = head_of(payload, target.repo)
    return replace(
        target,
        head_sha=target.head_sha or sha,
        base_ref=target.base_ref or base,
        head_ref=target.head_ref or head_ref,
        cross_repository=(cross_repository if target.cross_repository is None
                          else target.cross_repository),
    )


def reviewable_now(target: ReviewTarget, *, token: str, request=None) -> Optional[ReviewTarget]:
    """The pull request as an automatic review may see it RIGHT NOW: `target` at its current
    head, base and size — or `None` when the answer does not say it is open, or says it is a
    draft.

    ONE CALL FOR ALL OF IT, for `resolved`'s reason: open, draft and head are three answers
    about one revision only when they come from one read.

    THE TWO ABSENCES READ IN OPPOSITE DIRECTIONS, AND BOTH DIRECTIONS ARE ALREADY THIS
    SERVICE'S. A `state` that does not say `open` is not open, which spends nothing. A
    `draft` that does not say `true` is not a draft, which is `webhook.route_of`'s reading of
    the same field — the two places that decide about drafts must not disagree about an
    absent one.

    The identity is read by `identity.target_of`, so the head and the size are validated the
    way a delivery's are; `number` is the TARGET's, because an answer naming some other pull
    request is no reason to review that one.
    """
    payload = _pull(target, token=token, request=request)
    if payload.get("state") != "open" or is_draft(payload):
        return None
    now = target_of("pull_request", {
        "installation": {"id": target.installation_id},
        "repository": {"full_name": target.repo},
        "pull_request": {**payload, "number": target.pr},
    })
    if now is None:
        raise HeadUnreadable(
            f"{target.repo}#{target.pr} answered without a head sha; a review with no "
            "commit to anchor to would publish against whatever HEAD happens to be"
        )
    if now.base_ref is None:
        raise HeadUnreadable(
            f"{target.repo}#{target.pr} answered without a base ref; diffing against the "
            "clone's default branch instead would review the base branch's own commits "
            "as if this author had written them"
        )
    return now


def moved(target: ReviewTarget, *, token: str, request=None,
          seen: Optional[dict] = None) -> Optional[str]:
    """The current head SHA if it is NOT `target.head_sha`, else `None`.

    Returns the NEW sha rather than a bool, because a caller that is about to abandon a
    finished review wants to say which commit overtook it — "cancelled, head moved" with
    no second half is the kind of record this repository keeps paying to fix.

    🔴 A TARGET WITH NO `head_sha` IS AN ERROR HERE, NOT "UNCHANGED". Asking whether an
    unresolved mention has moved is a question with no answer, and the falsy default
    would report every one of them as fresh — an absent value read as a measured one,
    which CLAUDE.md names as this repository's recurring defect class. Resolve first.

    AND THE BASE, FROM THE SAME ANSWER, for a caller that hands `seen` in: `seen["base_ref"]`
    is the base branch GitHub names now, written only when the answer names one — so it is
    read with `in`, and an absent key is "not named", never "unchanged". One read for both,
    for `resolved`'s reason. `handler._review_in` asks it right before it publishes: a review
    made against a base its pull request has left since says so on its own row
    (`states.KIND_BASE_CHANGED`), whichever of the two was handled first — and `seen["draft"]`
    and `seen["opened_by"]` beside it (`_saw`), which decide whether that row promises the next
    push a review.
    """
    if target.head_sha is None:
        raise HeadUnreadable(
            "cannot ask whether the head moved for a target that never named one; call "
            "`resolved()` first"
        )
    payload = _pull(target, token=token, request=request)
    current = _head_in(target, payload)
    _saw(seen, payload)
    return None if current == target.head_sha else current
