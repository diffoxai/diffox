"""`@diffoxai resolve`: every open review thread diffox started on a pull request, resolved in one go (2026-12-04).

A person types the command; a worker lists the pull request's review threads, resolves each unresolved one whose
FIRST comment the App wrote, and answers with one line (`reply`). No model, no clone, no review, no charge, and the
customer's key is not touched — which is why the front door lets it past the key hold and the daily cap
(`webhook._NOT_REVIEW_WORK`) and why it is answered before the worker reads a single provider key
(`handler.review_delivery`).

OURS IS THE THREAD'S FIRST COMMENT, BY LOGIN. A thread a person started is never touched, whoever replied in it since,
and a thread we started is ours even when a person replied under it — the finding is still the thread's subject. The
login is the App's bot user, `<handle>[bot]`, the name `webhook._box_route` reads our own comment by; GraphQL spells a
bot's login without the suffix, so it is read through `github._login`, which puts it back for a `Bot` and only for one.
A person's login cannot carry brackets, so nobody can name an account into this set.

WHETHER GITHUB LETS THE APP RESOLVE A THREAD IS THE INSTALLATION'S PERMISSIONS, WHICH ARE CONFIGURATION AND NOT CODE.
Where they fall short, `resolveReviewThread` answers GitHub's own sentence (`PERMISSION_REFUSED`), and the reader is told
where to accept them (`x.resolve_permission`). `viewerCanResolve` is NOT ASKED: it read `false` where the mutation worked
(`addressed`'s header), so the mutation is made and its answer read.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Callable, Optional

from diffox.comment.i18n import t
from diffox.comment.untrusted import md_code
from diffox.service import github
from diffox.service.addressed import _graphql, _mapping, _required, resolve
from diffox.service.github import ABSORBED_EXCEPTIONS, GitHubError, RateLimited

#: One page of the pull request's review threads, 100 at a time (GitHub's largest page), with what this command reads of
#: each: its id, whether it is resolved, and who wrote its first comment.
_THREADS = """
query($owner: String!, $name: String!, $pr: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $pr) {
      reviewThreads(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { id isResolved comments(first: 1) { nodes { author { __typename login } } } }
      }
    }
  }
}
"""

#: GitHub's own words when the installation has not granted what `resolveReviewThread` needs — quoted by `_graphql` into
#: the `GitHubError` it raises, and read case-blind, as GitHub's sentence and not as our wording of it.
PERMISSION_REFUSED = "Resource not accessible by integration"


def bot_login(mention: Optional[str]) -> Optional[str]:
    """`<handle>[bot]` for the App's handle (`@diffoxai` → `diffoxai[bot]`), or `None` when there is no handle — and
    with no handle nothing is ours, the direction that touches nothing (`webhook._mentions_us` fails closed alike)."""
    handle = (mention or "").strip().lstrip("@")
    return f"{handle}[bot]" if handle else None


def open_threads(repo: str, pr: int, *, login: str, token: str,
                 request: Optional[Callable[..., tuple[int, dict]]] = None) -> list[str]:
    """The node ids of the pull request's UNRESOLVED review threads whose first comment `login` wrote, every page read.

    EVERY PAGE, 100 A PAGE, AND THE END IS READ FROM THE ANSWER: a listing that stopped early would answer "all closed"
    over threads it never saw. A `pageInfo` that says more follows and names no cursor, or names the cursor it named
    before, is a refusal, not a shorter list. RAISES `GitHubError` on GitHub's refusal and on an answer that is not the
    shape asked for (`addressed._required`, leaf by leaf), and lets the wire's failures out as themselves: nothing has
    been resolved yet, so the caller may try again. A thread whose first comment is gone, or whose author GitHub no
    longer names (a deleted account), is nobody's — GitHub answered, and it is not ours."""
    request = request or github.request
    owner, name = repo.split("/", 1)
    ours: list[str] = []
    after: Optional[str] = None
    seen: set[str] = set()
    want = login.lower()
    while True:
        data = _graphql(_THREADS, {"owner": owner, "name": name, "pr": int(pr), "after": after},
                        token=token, request=request)
        threads = _required(_mapping(_mapping(data.get("repository")).get("pullRequest")).get("reviewThreads"),
                            dict, "repository.pullRequest.reviewThreads")
        for node in _required(threads.get("nodes"), list, "reviewThreads.nodes"):
            _required(node, dict, "a reviewThreads node")
            thread_id = _required(node.get("id"), str, "a thread's id", non_empty=True)
            if _required(node.get("isResolved"), bool, "a thread's isResolved"):
                continue
            comments = _required(_required(node.get("comments"), dict, "a thread's comments").get("nodes"),
                                 list, "a thread's comments.nodes")
            if not comments:
                continue
            first = _required(comments[0], dict, "a thread's first comment")
            author = github._login(first.get("author"))
            if author is not None and author.lower() == want:
                ours.append(thread_id)
        page = _required(threads.get("pageInfo"), dict, "reviewThreads.pageInfo")
        if not _required(page.get("hasNextPage"), bool, "reviewThreads.pageInfo.hasNextPage"):
            return ours
        cursor = page.get("endCursor")
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            raise GitHubError("POST /graphql said review threads continue past this page and named no new cursor "
                              "to fetch the next one with")
        seen.add(cursor)
        after = cursor


@dataclass(frozen=True)
class Resolved:
    """What one resolve command did. `None` IS "NOT KNOWN", NEVER ZERO: a listing that failed leaves every count unknown,
    and the journal line says `None` where a zero would claim there was nothing to close.

    `failed` is every one of ours LEFT OPEN — refused, answered as still open, or not tried because GitHub had already
    said no in a way the next call would repeat (`PERMISSION_REFUSED`, a rate limit) — so `resolved + failed == open`.
    `refused` is whether GitHub gave the permission refusal."""

    open: Optional[int] = None
    resolved: Optional[int] = None
    failed: Optional[int] = None
    refused: Optional[bool] = None

    def journal(self) -> str:
        return f"open={self.open} resolved={self.resolved} failed={self.failed} refused={self.refused}"


def _rate_limits_raised(request: Callable[..., tuple[int, dict]]) -> Callable[..., tuple[int, dict]]:
    """`request`, with GraphQL's primary rate limit raised as `RateLimited` (`github.graphql_rate_limited`).

    `addressed._graphql`, which the listing and the mutation go through, turns that 200 into a PLAIN `GitHubError`
    quoting GitHub's message and not its type — so the loop below, which stops on `RateLimited`, went on trying every
    thread left, each refused alike. It is read here and not there because `addressed._graphql` serves
    the review's own settling, where a `RateLimited` is re-raised past handlers that absorb a `GitHubError`: changing
    it would change that path too."""
    def read(method: str, path: str, **kw):
        status, body = request(method, path, **kw)
        if path == "/graphql" and github.graphql_rate_limited(body):
            raise RateLimited("POST /graphql refused for rate reasons (RATE_LIMITED)", status=200, retry_after_s=None)
        return status, body
    return read


def resolve_ours(repo: str, pr: int, *, login: str, token: str,
                 request: Optional[Callable[..., tuple[int, dict]]] = None) -> Resolved:
    """Resolve every open thread of ours (`open_threads`) and count what happened.

    THE LISTING'S FAILURE IS RAISED (`open_threads` says why: nothing has been resolved, so trying again is safe). ONE
    THREAD'S FAILURE IS COUNTED AND JOURNALLED, and the rest are still tried — except after the permission refusal or a
    rate limit, which the next call would only repeat. A rate limit is either door's: the 403/429 `github.request`
    raises, and GraphQL's 200 that `_rate_limits_raised` turns into the same `RateLimited`. A mistake of this code's own
    is raised as itself."""
    request = _rate_limits_raised(request or github.request)
    threads = open_threads(repo, pr, login=login, token=token, request=request)
    resolved, refused = 0, False
    for thread_id in threads:
        try:
            if resolve(thread_id, token=token, request=request):
                resolved += 1
                continue
            print(f"diffox: {repo}#{pr} resolve: thread {thread_id} still reads open after the mutation",
                  file=sys.stderr)
        except (GitHubError, *ABSORBED_EXCEPTIONS) as exc:
            why = str(exc) if isinstance(exc, GitHubError) else type(exc).__name__
            print(f"diffox: {repo}#{pr} resolve: thread {thread_id} not resolved ({why})", file=sys.stderr)
            if isinstance(exc, GitHubError) and PERMISSION_REFUSED.lower() in str(exc).lower():
                refused = True
                break
            if isinstance(exc, RateLimited):
                break
    return Resolved(open=len(threads), resolved=resolved, failed=len(threads) - resolved, refused=refused)


def reply(result: Resolved, *, lang: str, mention: str, settings_url: str) -> tuple[str, str]:
    """The one line the command is answered with, as `(key, text)` in `lang` — the key for the journal.

    - nothing of ours was open: `x.resolve_none`;
    - every one closed: `x.resolve_done`;
    - none closed, and GitHub said the installation has not granted the permission: `x.resolve_permission`, linking the
      installation's own page (`settings_url`);
    - none closed for any other reason: `x.resolve_failed` — its own line, because the partial line's "✅ 0 marked" would
      open with a tick over a command that did nothing;
    - some closed and some not: `x.resolve_partial`.

    The last three name the command to type again, in a code span (`md_code`)."""
    if result.open == 0:
        return "x.resolve_none", t("x.resolve_none", lang)
    if result.failed == 0:
        return "x.resolve_done", t("x.resolve_done", lang, n=result.resolved)
    command = f"`{md_code(f'{mention} resolve', limit=80)}`"
    if result.resolved == 0 and result.refused:
        return "x.resolve_permission", t("x.resolve_permission", lang, link=settings_url, command=command)
    if result.resolved == 0:
        return "x.resolve_failed", t("x.resolve_failed", lang, n=result.open, command=command)
    return "x.resolve_partial", t("x.resolve_partial", lang, n=result.resolved, m=result.failed, command=command)
