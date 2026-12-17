"""The service's own way of talking to GitHub, and why it is not the benchmark harness's.

The benchmark harness's own GitHub client already speaks to the GitHub API and it IS in the wheel
(`include = ["diffox*", "eval*"]`), so reusing it was the first thing to check rather
than assume. Four measurements say no, and each is a property of the benchmark harness
being right for a benchmark:

  * IT IS GET-ONLY. `grep` for `method=`, `data=` or `POST` across the module returns
    nothing. The service's first two calls are both POSTs — the installation-token
    exchange and the review comment.
  * IT CACHES TO DISK, keyed on the URL. Correct for replaying a frozen corpus; for a
    token exchange it would write a live bearer credential to a file and hand it back
    after it had expired.
  * IT HAS NO RATE-LIMIT HANDLING. No `X-RateLimit`, no `Retry-After`, no 429 branch —
    every call is one attempt. A benchmark run that trips a limit is re-run by hand; a
    hosted worker is not.
  * NOTHING IN `src/diffox/` IMPORTS `eval` TODAY, and making the service the first
    thing to do it would point the product at the benchmark harness.

🔴 THIS CLIENT NEVER SLEEPS, AND THAT IS THE ONE DESIGN RULE HERE. `queue.claim_next`
states that the transaction IS the claim — it holds a row lock and a PostgreSQL snapshot
for as long as the worker works. A client that waited out a rate limit inside a request
would hold both for the length of the wait, so a limit that costs GitHub nothing would
cost this service an open transaction. `RateLimited` carries WHEN the limit lifts and the
caller decides; `worker.run_once` settles the delivery and it is claimed again later.

STDLIB, NO NEW DEPENDENCY. `urllib.request` is what the harness's client uses and what this
needs: four verbs, JSON in and out. `httpx` would buy connection pooling for a process
that makes a handful of calls per review.
"""
from __future__ import annotations

import http.client
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Generic, Optional, Sequence, TypeVar

from diffox.service import diary

_API = "https://api.github.com"
_ACCEPT = "application/vnd.github+json"
_API_VERSION = "2022-11-28"
_UA = "diffox-service"

#: Every request carries one. `urllib` defaults to NO timeout, and a socket that never
#: answers would hold a claim — and therefore a row lock and a snapshot — until the
#: process was killed. Thirty seconds is well past any of these calls' normal latency and
#: well under the time a stuck review is worth.
TIMEOUT_S = 30

#: A PAGE'S READ OF GITHUB WAITS THIS LONG PER SOCKET OPERATION, AND IT IS NOT `TIMEOUT_S`.
#: That one is sized for a worker holding a claim, where giving up means a review not done.
#: This one is for a read a page makes on every view, from a route that holds a threadpool
#: thread while it waits, and `pull_title` has an answer that needs nothing from GitHub: `None`.
#:
#: IT SHORTENS A SLOW GITHUB'S COST, IT DOES NOT CAP IT. `urllib` applies a timeout to the
#: connection attempt and to each read — not to the call as a whole — so an answer that
#: trickles in can take longer in total, and resolving the host name is not bounded by it at
#: all. Passed per call (`request(..., timeout=)`), so no other call's wait moves.
PULL_TITLE_TIMEOUT_S = 3

#: HOW MANY PULL REQUESTS ONE TITLE READ ASKS FOR (`pull_titles`; premium panels S2, D1): at least a page of the
#: console's reviews (`console.PAGE`), so a page asks GitHub ONCE. A key past it is not asked, and its row stands on
#: its number, as a row whose title GitHub did not give does.
TITLES_PER_CALL = 50

#: HOW MANY PULL REQUESTS ONE SENTENCE READ ASKS ABOUT (`finding_sentences`; the panels' design of 2026-11-14, decision 1): a
#: page of Bulgular's findings (`kit.PAGE_ROWS`) can name as many pull requests as it has rows, and asks GitHub ONCE. A pull
#: request past it is not asked, and its findings keep their file and line, as one GitHub did not answer for does.
SENTENCE_PULLS_PER_CALL = 25

#: HOW MANY REVIEW THREADS OF ONE PULL REQUEST THE SENTENCE READ LISTS: one page of GitHub's connection, and no second. A
#: finding whose comment heads a thread past it is one GitHub did not answer for, and keeps its file and line.
SENTENCE_THREADS = 100

#: HOW MANY PAGES OF AN ACCOUNT'S REPOSITORY LIST THE CONSOLE READS (`installation_repositories`; premium panels S3, Task 9): a
#: hundred repositories each, so the settings page shows at most `REPO_PAGES * REPO_PER_PAGE` and SAYS how many it shows when
#: the list goes on. A call and not a measurement: the box read that would bound it (distinct reviewed repositories per
#: installation) was not run (S3's plan, "Box reads"), and the page says what it did not read either way.
REPO_PAGES = 10
REPO_PER_PAGE = 100

#: THE WAIT FOR ONE PAGE OF THE LIST, per socket operation (`PULL_TITLE_TIMEOUT_S`'s argument: a read a page makes of GitHub on
#: every view), and THE BUDGET FOR THE WHOLE LIST, asked up to `REPO_PAGES` times in turn: each page waits the smaller of the
#: two — its own wait, or what the budget has left — and no page is asked once the budget is spent, so the page says the first
#: N are shown rather than holding the reader's request for ten slow pages. A socket operation is a connection or one read,
#: so a page that trickles in can still take more than its wait; the budget bounds each operation, not the bytes.
REPO_PAGE_TIMEOUT_S = 5
REPO_LIST_BUDGET_S = 12


class GitHubError(RuntimeError):
    """A request that failed. Carries the status; never the response body verbatim.

    A body can echo a request, and this client's requests carry an `Authorization`
    header. What is kept is the status, the method and the PATH — enough to act on and
    to find in a log, with nothing that has to be redacted before it is quoted.
    """

    def __init__(self, message: str, *, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.status = status


class RateLimited(GitHubError):
    """GitHub refused for rate reasons and said when to come back.

    `retry_after_s` is seconds, `None` when the response named no time. It is NOT waited
    out here — see the module docstring: a wait inside a request is a wait inside a
    claim.
    """

    def __init__(self, message: str, *, status: int, retry_after_s: Optional[int]) -> None:
        super().__init__(message, status=status)
        self.retry_after_s = retry_after_s


def next_link(header: Optional[str]) -> Optional[str]:
    """The `cursor` of `rel="next"` in a `Link` header, or `None`.

    RFC 8288 in the shape GitHub sends it:
    `<https://api.github.com/app/hook/deliveries?cursor=v1_123>; rel="next"`. Only the
    cursor is taken, never the URL: following a URL a server handed back is how a
    paginating client ends up requesting a host nobody chose, and `request` refuses
    anything that is not a path for the same reason.
    """
    if not header:
        return None
    for part in header.split(","):
        section, _, rest = part.partition(">")
        if 'rel="next"' not in rest:
            continue
        query = urllib.parse.urlsplit(section.strip().lstrip("<")).query
        cursor = urllib.parse.parse_qs(query).get("cursor")
        return cursor[0] if cursor else None
    return None


def _retry_after(headers: Any) -> Optional[int]:
    """Seconds to wait, from `Retry-After` or from `X-RateLimit-Reset` — the WAIT, once
    `_rate_refused` has said the answer is a refusal. Neither header is evidence of one:
    `X-RateLimit-Reset` is on every authenticated answer. A reset in the past reads as
    `0` rather than a negative wait.
    """
    raw = headers.get("Retry-After")
    if raw is not None:
        try:
            return max(0, int(str(raw).strip()))
        except ValueError:
            return None
    reset = headers.get("X-RateLimit-Reset")
    if reset is None:
        return None
    try:
        import time  # noqa: PLC0415

        return max(0, int(str(reset).strip()) - int(time.time()))
    except ValueError:
        return None


def _rate_refused(status: int, headers: Any, body: bytes) -> bool:
    """Whether a 403/429 is a rate refusal — enumerable on its own, because the rule was
    wrong once and settled by enumerating it.

    🔴 `X-RateLimit-Reset` IS NOT EVIDENCE: GitHub sends the three `X-RateLimit-*`
    headers on EVERY authenticated answer, a plain 403 included ("This API returns blobs
    up to 1 MB", "Resource not accessible by integration"). Reading it made every 403 a
    `RateLimited`, which `merged.check_pull_request` re-raises instead of recording
    `unreadable`, so a >1 MB file failed the merge check five times over. The evidence
    is the three shapes GitHub documents for a secondary limit — `Retry-After`,
    `Remaining: 0`, or a body that says so with neither header ("otherwise, wait at
    least one minute") — and a 429 is a refusal by definition. The body is read because
    the third shape carries nothing else; dropping it turned a sixty-second throttle into
    a permanent `unreadable` verdict on every finding in the file.
    """
    if status == 429:
        return True
    if status != 403:
        return False
    if headers.get("Retry-After") is not None:
        return True
    if str(headers.get("X-RateLimit-Remaining")) == "0":
        return True
    return b"rate limit" in body.lower()


def request(
    method: str,
    path: str,
    *,
    token: str,
    body: Optional[dict] = None,
    accept: str = _ACCEPT,
    timeout: Optional[float] = None,
) -> tuple[int, dict]:
    """One call. Returns `(status, parsed_json)`; raises on anything that is not 2xx.

    `path` is a path and never a full URL, so nothing a payload carries can redirect this
    client at another host: `repository.full_name` is interpolated into paths by callers,
    and `identity.target_of` is what refuses a `full_name` that is not exactly
    `owner/name` for this reason.

    An empty body (204, or a 200 with nothing in it) returns `{}` rather than `None` —
    the two are the same for every caller here and `None` would make each one check.

    `timeout` is seconds for each blocking socket operation of this call (the connection
    attempt, each read); `None` is `TIMEOUT_S`, read when the call is made.
    """
    if not path.startswith("/"):
        # 🔴 THE REJECTED INPUT IS NOT ECHOED. This branch used to interpolate `path`,
        # and the thing most likely to arrive here wrong is a FULL URL — which can carry
        # credentials in its userinfo or query. Refusing it and then printing it is the
        # leak the refusal exists to prevent.
        raise GitHubError("path must be a path beginning with '/', not a URL")
    # WHAT MAY APPEAR IN A MESSAGE. A query string is legitimate here — `?per_page=100`
    # and friends — so it is SENT, but never quoted: `/repos/o/r?access_token=...` passes
    # the check above, and every error below interpolates what it was asked for.
    safe = urllib.parse.urlsplit(path).path or "/"
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{_API}{path}",
        data=data,
        method=method,
        headers={
            "Accept": accept,
            "X-GitHub-Api-Version": _API_VERSION,
            "User-Agent": _UA,
            "Authorization": f"Bearer {token}",
            **({"Content-Type": "application/json"} if data is not None else {}),
        },
    )
    next_cursor = None
    wait = TIMEOUT_S if timeout is None else timeout
    try:
        with urllib.request.urlopen(req, timeout=wait) as response:
            raw = response.read()
            status = response.status
            next_cursor = next_link(response.headers.get("Link"))
    except urllib.error.HTTPError as exc:
        status = exc.code
        headers = exc.headers or {}
        try:
            refused_body = exc.read() if status in (403, 429) else b""
        except Exception:  # noqa: BLE001 - a body that cannot be read decides nothing
            refused_body = b""
        if _rate_refused(status, headers, refused_body):
            raise RateLimited(
                f"{method} {safe} refused for rate reasons ({status})",
                status=status,
                retry_after_s=_retry_after(headers),
            ) from None
        raise GitHubError(f"{method} {safe} failed ({status})", status=status) from None
    except urllib.error.URLError as exc:
        # No status: the request never reached a server. The reason is the CLASS —
        # `str(exc)` on a URLError names the host and can carry a proxy URL.
        raise GitHubError(
            f"{method} {safe} did not reach GitHub ({type(exc.reason).__name__})"
        ) from None

    if not raw:
        return status, {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        raise GitHubError(f"{method} {safe} answered {status} with unreadable JSON",
                          status=status) from None
    body = parsed if isinstance(parsed, dict) else {"items": parsed}
    # 🔴 THE CURSOR TRAVELS WITH THE BODY BECAUSE SOME ENDPOINTS HAVE NO OTHER
    # PAGINATION. `/app/hook/deliveries` refuses `page` outright — measured against GitHub
    # on 2026-08-26: `?per_page=100` answers 200 and `?per_page=100&page=1` answers 422 —
    # and hands the next page's cursor in the `Link` header instead. Without it here, a
    # caller of this function cannot page that endpoint at all, which is why the
    # lost-delivery scan had never listed anything.
    #
    # UNDER A RESERVED KEY AND ONLY WHEN THERE IS ONE, so a body that already carries
    # `next_cursor` is not overwritten and callers that do not paginate see nothing new.
    if next_cursor is not None and "next_cursor" not in body:
        body["next_cursor"] = next_cursor
    return status, body


#: `owner/name` in the characters a GitHub login and repository name are made of — and so
#: without anything that changes what a path means (`?`, `#`, `%`, a second `/`).
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")

#: `pull_title`'s own allowlist, NAMED so a test can read it rather than copy it (fifth
#: round — the behavioural tests exercised two members of the
#: `http.client` family and a regression dropping a THIRD, untested member would have
#: passed; `test_the_design_e_readers.py`'s structural test enumerates
#: `http.client`'s own exception family and classifies every member against THIS tuple,
#: so the two are never able to drift apart). See `pull_title`'s own docstring and the
#: matching `except` clause for the rule that sorts the `http.client` family into this
#: tuple's transport half and the client-misuse half it deliberately excludes.
ABSORBED_EXCEPTIONS = (
    OSError, json.JSONDecodeError, http.client.IncompleteRead, http.client.BadStatusLine,
    http.client.LineTooLong, http.client.UnknownProtocol, http.client.UnknownTransferEncoding,
)

#: GitHub's answers that say "not now" rather than "no": its own failure, or the gateway's in front of it.
TRANSIENT_STATUSES = frozenset({500, 502, 503, 504})


def transient(exc: BaseException) -> bool:
    """Whether a call that failed with `exc` may succeed if it is made again: a 5xx from GitHub, or the wire's failure
    (`ABSORBED_EXCEPTIONS`). NOT A RATE LIMIT — `RateLimited` names its own wait, and the module docstring says who waits
    it out — and not a 4xx, which says the request itself is wrong. This client still never sleeps; a caller that may
    repeat its call decides how long to wait (`comment.POST_RETRY_WAITS_S`)."""
    if isinstance(exc, RateLimited):
        return False
    if isinstance(exc, GitHubError):
        return exc.status in TRANSIENT_STATUSES
    return isinstance(exc, ABSORBED_EXCEPTIONS)


def installation_settings_url(account_type: object, account_login: object, installation_id: int) -> str:
    """The installation's own page on GitHub — where the account's owner accepts a permission the App asked for and
    changes or removes its repositories: a personal account's page for a `User`, the organisation's for every other kind.

    ONE DERIVATION FOR BOTH PLACES THAT LINK IT: the console's Settings ("GitHub'da depo ekle", from GitHub's own list of
    the reader's installations) and the resolve command's permission line (`resolving.reply`, from the delivery's
    `repository.owner` — an installation reaches only its own account's repositories, so that owner IS the account). The
    login is quoted whole, so nothing it carries can change which page the link opens."""
    if account_type == "User":
        return f"https://github.com/settings/installations/{installation_id}"
    return (f"https://github.com/organizations/{urllib.parse.quote(str(account_login), safe='')}"
            f"/settings/installations/{installation_id}")


def _page_read(token: str, call: Callable[[], tuple], *, what: str, then: str) -> Optional[tuple]:
    """`call()`'s `(status, body)` — one read a PAGE makes of GitHub as the person reading it — or `None` when GitHub
    or the wire failed. `pull_title`'s classification of failures, written once for every such read (`pull_title`,
    `pull_titles`), so a page's two reads of GitHub cannot sort one failure two ways: `pull_title`'s docstring is
    where the rule is argued, and this is where it runs.

    `what` and `then` are the journal line's words — what was not read, and what the page does instead
    ("diffox: a pull request's title was not read (…); the review's heading falls back to its number")."""
    try:
        return call()
    except AssertionError:
        raise
    except GitHubError as exc:
        if exc.status is None or exc.status >= 500:
            said = str(exc)
            if isinstance(token, str) and token:
                said = said.replace(token, "<token>")
            print(f"diffox: {what} ({said}); {then}", file=sys.stderr)
        return None
    except ABSORBED_EXCEPTIONS as exc:
        # `ABSORBED_EXCEPTIONS`, NAMED, NEVER THE BASE `http.client.HTTPException` (fourth
        # round — the third round's own fix caught the whole
        # base class, re-hiding exactly the "this code's own bug" half the second round
        # exists to surface: catching one base class is still a selector list of one,
        # and just as partial as a hand-picked few). Bound to a module-level name (fifth
        # round) so `test_the_design_e_readers.py`'s structural test reads
        # THIS tuple instead of copying it — a regression that drops one member from it
        # (say `http.client.BadStatusLine`) now fails a test even though nothing directly
        # exercises that member, because the test enumerates `http.client`'s own family
        # and classifies every one of it against this tuple. THE RULE THAT SORTS THE
        # FAMILY, so a member added to it tomorrow is sorted by the sentence and not by
        # extending this list:
        # did the SERVER OR THE WIRE misbehave (a fact about what came back — absorbed
        # here), or did THIS CODE drive `http.client` wrong (a fact about how it was
        # called — left to raise)?
        #
        # THE SERVER OR THE WIRE, ABSORBED: `IncompleteRead` (`HTTPResponse.read()`,
        # fewer bytes than the response's own `Content-Length` promised); `BadStatusLine`
        # / `LineTooLong` (`_read_status()`, a status or header line that does not parse
        # or exceeds `http.client._MAXLINE` — `RemoteDisconnected` inherits
        # `BadStatusLine` AND `ConnectionResetError`, so it was already an `OSError`
        # above before this line existed and is not named again here);
        # `UnknownProtocol`/`UnknownTransferEncoding` (also read while parsing the
        # response: an HTTP version or a transfer-encoding token the SERVER sent that
        # this client does not recognise — still a fact about the server's own words,
        # however malformed, never about this code, so absorbed by the same rule).
        #
        # THIS CODE, NOT CAUGHT, reaches the caller the same as `TypeError`: `InvalidURL`
        # (a URL only this code could have built wrong), `NotConnected` (a response read
        # before a request was sent), `ImproperConnectionState` and its
        # `CannotSendRequest`/`CannotSendHeader`/`ResponseNotReady` (`http.client`'s own
        # call sequence violated), and `UnimplementedFileMode` (a `file://` handler's
        # exception, unreachable through an `https://api.github.com` call at all — its
        # only cause here would be a bug). Everything else not named anywhere in this
        # function — a bare `ValueError`, `KeyError`, `IndexError`, `ZeroDivisionError`,
        # any other programming error — is NOT caught here either and reaches the
        # caller.
        print(f"diffox: {what} ({type(exc).__name__}); {then}", file=sys.stderr)
        return None


def pull_title(token: str, repo: str, pr: int, *, request=request) -> Optional[str]:
    """The pull request's title as GitHub states it now, or `None`.

    A single review's heading is the
    pull request's own title, read live and stored nowhere. The token is THE SIGNED-IN
    PERSON'S, never the App's, so a page names only what GitHub would show that person.
    Every GITHUB OR NETWORK outcome but a 200 carrying a non-blank string title is `None`:
    a refusal, a failure to reach GitHub, a timeout, an answer without a title — none of
    those is worth a broken page. A bug in THIS CODE is a different outcome and is not
    covered by that sentence — see below for which is which and why. The wait is
    `PULL_TITLE_TIMEOUT_S` per socket operation — see that constant for what it does not
    bound.

    JOURNALLED — one line each, and only these:
      * a `GitHubError` WITHOUT A STATUS (GitHub was never reached: refused, DNS, TLS, a
        proxy, the timeout while connecting) or WITH A 5xx — quoting its message, which
        `request` builds to be quotable, with the token taken out all the same;
      * an `OSError`, a `json.JSONDecodeError`, or one of the transport-side
        `http.client` exceptions named in the matching `except` clause of `_page_read` (never the
        base `HTTPException` — that clause carries the rule for which members of that
        family belong here at all) — by its CLASS alone, because the message can carry a
        URL.
    SILENT: a 404, any other 4xx and a `RateLimited` — GitHub answering about this person and
    this pull request, which on every read would bury the lines that are faults.

    EVERY OTHER EXCEPTION IS RAISED, NOT SWALLOWED, AND NOT CAUGHT BY THE CALLER EITHER:
    `console.py`'s only caller of this function has no `try` around the call, so one of
    these turns the review page into a 500 — ON PURPOSE, not by oversight.
    An `AssertionError` is how a test's guard speaks, and a reader that absorbed
    one would let a test reach GitHub and still pass
    (`test_the_design_e_readers.py`,
    `test_a_tests_tripwire_is_not_swallowed_by_pull_title`). A `TypeError`,
    `AttributeError`, `NameError`, or anything else not named above is a bug in THIS
    CODE, never a GitHub or network failure — task 16's own shape: a stub that did not
    take the `timeout=` this call passes raised a `TypeError` a broad `except Exception`
    here used to fold into the same silent fallback a real network failure gets, and
    every review's heading dropped to its number with nothing said until a human
    noticed. A broken page is the correct outcome for OUR OWN bug: a fallback heading
    would only have hidden it again. That broad `except Exception` was itself replaced by
    a blacklist of three programming-error types over everything else (first
    round) — still partial, so still wrong: `ValueError`, `KeyError`,
    `ZeroDivisionError`, `IndexError` and any other bug this function does not anticipate
    were still swallowed. The allowlist that replaced it (second round) was ITSELF
    still partial: `http.client.HTTPException` (`IncompleteRead`, `BadStatusLine`,
    `LineTooLong`, …) is not an `OSError` — only `RemoteDisconnected` is, by inheriting
    from `ConnectionResetError` too — so a truncated or malformed response used to raise
    uncaught. Catching that WHOLE base class (also
    third round) went too wide the other way: `http.client.HTTPException` also covers
    `InvalidURL`, `NotConnected`, `ImproperConnectionState` (and its
    `CannotSendRequest`/`CannotSendHeader`/`ResponseNotReady`), and
    `UnimplementedFileMode` — none of them GitHub or the wire misbehaving, all of them
    this code driving `http.client`'s own state machine wrong, so the base-class catch
    re-hid exactly the class of our-own-bug the second round exists to surface (fourth
    round). The matching `except` clause in `_page_read` names the
    transport-side members individually instead, with the rule that tells the two
    families apart written beside them.

    ASKS NOTHING for a `repo` that is not `owner/name` in `[A-Za-z0-9_.-]` with no half made
    only of dots, or a `pr` that is not a positive whole number: both go into the path, and
    this function checks them itself.
    """
    if (not isinstance(repo, str) or not _REPOSITORY.fullmatch(repo)
            or not all(part.strip(".") for part in repo.split("/"))
            or isinstance(pr, bool) or not isinstance(pr, int) or pr <= 0):
        return None
    got = _page_read(token, lambda: request("GET", f"/repos/{repo}/pulls/{pr}", token=token,
                                            timeout=PULL_TITLE_TIMEOUT_S),
                     what="a pull request's title was not read",
                     then="the review's heading falls back to its number")
    if got is None:
        return None
    status, body = got
    title = body.get("title") if status == 200 and isinstance(body, dict) else None
    return title if isinstance(title, str) and title.strip() else None


def _askable(key: Any) -> bool:
    """A `(repo, pr)` a title read can ask about: `owner/name` with both halves present, and a positive whole number.
    The halves travel as GraphQL VARIABLES (`pull_titles`), so their characters cannot change the query; the number is
    written into it, so it must be an `int` and nothing that only looks like one."""
    if not (isinstance(key, tuple) and len(key) == 2):
        return False
    repo, pr = key
    owner, slash, name = repo.partition("/") if isinstance(repo, str) else ("", "", "")
    return bool(slash and owner and name) and isinstance(pr, int) and not isinstance(pr, bool) and pr > 0


def _answered(got: tuple, alias: dict) -> Optional[list]:
    """What one batched GraphQL read answered, alias by alias (`pull_titles`, `finding_sentences`, `finding_lines`):
    `[(key, node)]` for every `(repository alias, field alias)` of `alias`, `node` the object GitHub put under it and
    `None` where it put none (a `null` repository or field) — LEAVING OUT whatever an `errors` entry names, by its
    repository or by its field — or `None` for an answer with no `data` at all (a GraphQL error about the query itself,
    the rate limit, a status that is not 200). Written once, so three reads of one answer shape cannot sort one failure
    three ways."""
    status, answer = got
    data = answer.get("data") if status == 200 and isinstance(answer, dict) else None
    if not isinstance(data, dict):
        return None
    errors = answer.get("errors")
    named = {tuple(str(step) for step in err["path"][:2]) for err in (errors if isinstance(errors, list) else [])
             if isinstance(err, dict) and isinstance(err.get("path"), list) and err["path"]}
    rows = []
    for (r, f), key in alias.items():
        if (r,) in named or (r, f) in named:
            continue
        repository = data.get(r)
        rows.append((key, repository.get(f) if isinstance(repository, dict) else None))
    return rows


def pull_titles(token: str, keys: Sequence[tuple[str, int]], *, request=request) -> Optional[dict]:
    """The titles of a page's pull requests as GitHub states them now, `{(repo, pr): title}` — read in ONE call.

    THE SAME RULE, FOR A LIST: `pull_title` reads one review's heading;
    a list of reviews asks for all of its rows at once — one `POST /graphql`, each pull request under its
    repository's alias (`r{i}: repository(owner: $o{i}, name: $n{i}) { p{j}: pullRequest(number: N) { title } }`),
    as THE PERSON READING (their token, never the App's), read for this render and stored nowhere. The `owner` and the
    name are GraphQL VARIABLES and never query text, so a repository called `x"){…}` asks about itself and nothing
    else. Keys are asked once each, in order; past `TITLES_PER_CALL` a key is not asked; no key is `{}` and no call.

    WHAT GITHUB ANSWERED, ROW BY ROW: a pull request it gives no title for — a `null` repository or pull request
    (deleted, renamed, out of this reader's reach), or one an `errors` entry names — is ABSENT, and only that row
    stands on its number. `None` is the whole read failing: `pull_title`'s own classification (`_page_read`) — a
    refusal, a 5xx, the wire — or an answer with no `data` at all (a GraphQL error about the query, or the rate
    limit). A programming error, a test's tripwire included, is raised, as there."""
    wanted = [key for key in dict.fromkeys(keys) if _askable(key)][:TITLES_PER_CALL]
    if not wanted:
        return {}
    by_repo: dict[str, list[int]] = {}
    for repo, pr in wanted:
        by_repo.setdefault(repo, []).append(pr)
    variables: dict[str, str] = {}
    parts, alias = [], {}
    for i, (repo, prs) in enumerate(by_repo.items()):
        owner, _, name = repo.partition("/")
        variables[f"o{i}"], variables[f"n{i}"] = owner, name
        pulls = " ".join(f"p{j}: pullRequest(number: {int(pr)}) {{ title }}" for j, pr in enumerate(prs))
        parts.append(f"r{i}: repository(owner: $o{i}, name: $n{i}) {{ {pulls} }}")
        alias.update({(f"r{i}", f"p{j}"): (repo, pr) for j, pr in enumerate(prs)})
    declared = ", ".join(f"$o{i}: String!, $n{i}: String!" for i in range(len(by_repo)))
    query = f"query({declared}) {{ {' '.join(parts)} }}"
    got = _page_read(token, lambda: request("POST", "/graphql", token=token,
                                            body={"query": query, "variables": variables},
                                            timeout=PULL_TITLE_TIMEOUT_S),
                     what="a page's pull request titles were not read",
                     then="its rows fall back to their numbers")
    if got is None:
        return None
    rows = _answered(got, alias)
    if rows is None:
        return None
    titles: dict = {}
    for key, pull in rows:
        title = pull.get("title") if isinstance(pull, dict) else None
        if isinstance(title, str) and title.strip():
            titles[key] = title
    return titles


#: HOW MANY FILES ONE LINES READ ASKS FOR (`finding_lines`, 2026-12-09): a page of findings, as `SENTENCE_PULLS_PER_CALL`.
LINES_FILES_PER_CALL = 25
#: WHAT OF A FILE AN ANSWER CARRIES (`finding_excerpt`): this many lines above and below a finding's own, never more than
#: `LINES_MOST` in all, each cut at `LINE_CHARS` characters. The file itself is never handed on.
LINES_AROUND = 2
LINES_MOST = 12
LINE_CHARS = 240


def finding_lines(token: str, places: Sequence[tuple[str, str, str]], *, request=request) -> Optional[dict]:
    """The text of the files a page's findings point at, `{(repo, sha, path): text}`, each AS IT STOOD AT THE COMMIT ITS
    FINDING WAS MADE ON — read in ONE call, as `pull_titles` reads a page's titles (by design:
    the new console's finding block shows the lines a finding is about, read live and kept nowhere).

    `places` is `(repo, sha, path)` per file: ONE `POST /graphql`, each file under its repository's alias
    (`r{i}: repository(owner: $o{i}, name: $n{i}) { f{i}_{j}: object(expression: $e{i}_{j}) { ... on Blob { text
    isBinary isTruncated } } }`). `owner`, `name` AND THE EXPRESSION (`<sha>:<path>`) are GraphQL VARIABLES and never
    query text, so a path called `x"){…}` asks about itself and nothing else. AS THE PERSON READING (their token, never
    the App's), so a page shows only what GitHub would show that person, and NOTHING READ HERE IS KEPT: not in the
    database, not on disk, not in a log line — `_page_read`'s line on a failure names the request and never a body.
    Places are asked once each, in order; past `LINES_FILES_PER_CALL` one is not asked; a place whose commit carries a
    `:` cannot be told from its path and is not asked; none is `{}` and no call.

    WHAT GITHUB ANSWERED, FILE BY FILE: one it gives no text for — a `null` repository or object (deleted, out of this
    reader's reach, a commit GitHub no longer holds), a binary file, one too long for GitHub to hand over whole
    (`isTruncated`), or one an `errors` entry names — is ABSENT. `None` is the whole read failing, by `pull_titles`' own
    classification (`_page_read`), or an answer with no `data` at all."""
    wanted = [place for place in dict.fromkeys(places)
              if isinstance(place, tuple) and len(place) == 3 and all(isinstance(part, str) and part for part in place)
              and _askable((place[0], 1)) and ":" not in place[1]][:LINES_FILES_PER_CALL]
    if not wanted:
        return {}
    by_repo: dict[str, list[tuple[str, str]]] = {}
    for repo, sha, path in wanted:
        by_repo.setdefault(repo, []).append((sha, path))
    variables: dict[str, str] = {}
    parts, alias, declared = [], {}, []
    for i, (repo, files) in enumerate(by_repo.items()):
        owner, _, name = repo.partition("/")
        variables[f"o{i}"], variables[f"n{i}"] = owner, name
        declared.append(f"$o{i}: String!, $n{i}: String!")
        objects = []
        for j, (sha, path) in enumerate(files):
            variables[f"e{i}_{j}"] = f"{sha}:{path}"
            declared.append(f"$e{i}_{j}: String!")
            objects.append(f"f{i}_{j}: object(expression: $e{i}_{j}) {{ ... on Blob {{ text isBinary isTruncated }} }}")
            alias[(f"r{i}", f"f{i}_{j}")] = (repo, sha, path)
        parts.append(f"r{i}: repository(owner: $o{i}, name: $n{i}) {{ {' '.join(objects)} }}")
    query = f"query({', '.join(declared)}) {{ {' '.join(parts)} }}"
    got = _page_read(token, lambda: request("POST", "/graphql", token=token,
                                            body={"query": query, "variables": variables},
                                            timeout=PULL_TITLE_TIMEOUT_S),
                     what="the lines a page's findings point at were not read",
                     then="its findings are drawn without their lines")
    if got is None:
        return None
    rows = _answered(got, alias)
    if rows is None:
        return None
    texts: dict = {}
    for place, blob in rows:
        text = blob.get("text") if isinstance(blob, dict) else None
        if isinstance(text, str) and blob.get("isBinary") is not True and blob.get("isTruncated") is not True:
            texts[place] = text
    return texts


def finding_excerpt(text: str, line: Any, end_line: Any) -> Optional[dict]:
    """The lines of `text` a finding is about, as an answer carries them: its own (`line` through `end_line`, counted from
    1) with `LINES_AROUND` above and below, at most `LINES_MOST`, each cut at `LINE_CHARS` — `start` (the first line's
    number), `lines`, and `flagged` (the finding's own lines among them, `from` and `to`). `None` where the file has no such
    line: it is not the file the finding was made on, and lines that only happen to carry its numbers are not shown.

    A LINE ENDS AT `\\n` AND NOWHERE ELSE, as git and GitHub count them and as the finding's `line` was counted:
    `str.splitlines()` also ends one at a form feed, a vertical tab, U+0085, U+2028 and U+2029, so one such
    character above a finding would move every number after it and put the wrong lines beside the finding without an
    error. A `\\r` before the `\\n` is the line's ending and is not shown; the last `\\n` of a file ends its last line
    and begins no new one."""
    rows = [row[:-1] if row.endswith("\r") else row for row in text.split("\n")]
    if rows and rows[-1] == "" and text.endswith("\n"):
        rows.pop()
    if not isinstance(line, int) or isinstance(line, bool) or not 1 <= line <= len(rows):
        return None
    last = end_line if isinstance(end_line, int) and not isinstance(end_line, bool) and end_line >= line else line
    first = max(1, line - LINES_AROUND)
    until = min(len(rows), last + LINES_AROUND, first + LINES_MOST - 1)
    return {"start": first, "lines": [row[:LINE_CHARS] for row in rows[first - 1:until]],
            "flagged": {"from": line, "to": min(last, until)}}


def finding_sentences(token: str, wanted: Sequence[tuple[str, int, int]], *,
                      read: Callable[[Optional[str]], Optional[str]], request=request) -> Optional[dict]:
    """The sentences of a page's findings as their comments on GitHub say them now, `{comment_id: sentence}` — read in ONE
    call, as `pull_titles` reads a page's titles (the panels' design of 2026-11-14, decision 1).

    `wanted` is `(repo, pr, comment_id)` per finding the page is about to draw: `findings.comment_id` is the pull-review
    comment the finding was posted as, and `read` turns that comment's body into the finding's sentence
    (`addressed.finding_text`, handed in because that module imports this one). ONE `POST /graphql` lists each pull request's
    review threads once — the first comment of a thread is the one a finding was posted as — so a page of findings from ten
    pull requests is one request, not ten; each repository's owner and name are GraphQL VARIABLES, as there. AS THE PERSON
    READING (their token, never the App's), so a page shows only what GitHub would show that person, and NOTHING READ HERE IS
    KEPT: not in the database, not on disk, not in a log line — `_page_read`'s line on a failure names the request and never
    a body.

    WHAT GITHUB ANSWERED, FINDING BY FINDING: a comment it did not list (deleted, past `SENTENCE_THREADS`, on a pull request
    out of this reader's reach or one an `errors` entry names), and a body `read` cannot read, are ABSENT, and only those
    findings keep their file and line as their first line. `None` is the whole read failing, `pull_titles`' own
    classification: a refusal, a 5xx, the wire, or an answer with no `data`. No asking key is `{}` and no call. A
    programming error, a test's tripwire included, is raised, as there."""
    keys = [(repo, pr, cid) for repo, pr, cid in dict.fromkeys(tuple(k) for k in wanted)
            if _askable((repo, pr)) and type(cid) is int and cid > 0]
    pulls = list(dict.fromkeys((repo, pr) for repo, pr, _cid in keys))[:SENTENCE_PULLS_PER_CALL]
    if not pulls:
        return {}
    by_repo: dict[str, list[int]] = {}
    for repo, pr in pulls:
        by_repo.setdefault(repo, []).append(pr)
    variables: dict[str, str] = {}
    parts, alias = [], {}
    threads = (f"reviewThreads(first: {SENTENCE_THREADS}) {{ nodes {{ comments(first: 1) "
               f"{{ nodes {{ databaseId body }} }} }} }}")
    for i, (repo, prs) in enumerate(by_repo.items()):
        owner, _, name = repo.partition("/")
        variables[f"o{i}"], variables[f"n{i}"] = owner, name
        asked = " ".join(f"p{j}: pullRequest(number: {int(pr)}) {{ {threads} }}" for j, pr in enumerate(prs))
        parts.append(f"r{i}: repository(owner: $o{i}, name: $n{i}) {{ {asked} }}")
        alias.update({(f"r{i}", f"p{j}"): (repo, pr) for j, pr in enumerate(prs)})
    declared = ", ".join(f"$o{i}: String!, $n{i}: String!" for i in range(len(by_repo)))
    query = f"query({declared}) {{ {' '.join(parts)} }}"
    got = _page_read(token, lambda: request("POST", "/graphql", token=token,
                                            body={"query": query, "variables": variables},
                                            timeout=PULL_TITLE_TIMEOUT_S),
                     what="a page's finding sentences were not read",
                     then="its findings fall back to their file and line")
    if got is None:
        return None
    rows = _answered(got, alias)
    if rows is None:
        return None
    bodies: dict[tuple[str, int], dict[int, Any]] = {}
    for key, pull in rows:
        listed = pull.get("reviewThreads") if isinstance(pull, dict) else None
        nodes = listed.get("nodes") if isinstance(listed, dict) else None
        found: dict[int, Any] = {}
        for thread in nodes if isinstance(nodes, list) else []:
            comments = thread.get("comments") if isinstance(thread, dict) else None
            first = comments.get("nodes") if isinstance(comments, dict) else None
            head = first[0] if isinstance(first, list) and first and isinstance(first[0], dict) else None
            if head is not None and type(head.get("databaseId")) is int:
                found[head["databaseId"]] = head.get("body")
        bodies[key] = found
    sentences: dict = {}
    for repo, pr, cid in keys:
        if (repo, pr) in bodies and cid in bodies[(repo, pr)]:
            said = read(bodies[(repo, pr)][cid])
            if isinstance(said, str) and said.strip():
                sentences[cid] = said
    return sentences


def installation_repositories(token: str, installation_id: int, *, request=request,
                              clock=time.monotonic) -> Optional[tuple[list[dict], bool]]:
    """The repositories of one installation that THE PERSON READING may reach, as GitHub states them now — `(repositories, cut)` —
    or `None` when the read failed (premium panels S3, Task 9; spec §5.1).

    `GET /user/installations/{id}/repositories` with THEIR token, never the App's: what GitHub would show that person, read for
    this render and stored nowhere. Each repository is `{"id", "full_name", "private"}` and, when GitHub states one as a string, `"default_branch"` (the diary's
    backfill request needs it; a missing or non-string one is left out, never guessed), the id GitHub's own — a repository
    renamed since its last review is the same id under another name, which is how the page matches it to its settings. A hundred
    to a page, at most `REPO_PAGES` pages, and `cut` says the list went on past what was read: the page then shows the first N
    and says so. THE LIST STOPS ASKING once `REPO_LIST_BUDGET_S` has gone, `cut` true — a slow GitHub costs the reader that much
    and not ten times a page's wait: each page waits `REPO_PAGE_TIMEOUT_S` or what the budget has left, the smaller, and a page
    that was given only what was left and did not answer in it is where the list stopped (`cut` true, the pages before it kept).

    `None` IS THE WHOLE READ FAILING, `pull_title`'s own classification (`_page_read`): a refusal, a 5xx, a timeout, the wire, an
    answer that is not a list of repositories — on any page but one asked on the budget's remainder, because a list cut short
    by an error is not a list the page may call complete, and "not accessible any more" is said only of what a COMPLETE list
    does not hold (a cut list is not complete either). A programming error, a test's tripwire included, is raised. An entry
    GitHub gives with no usable id or name is left out, and each id is kept once.
    """
    if isinstance(installation_id, bool) or not isinstance(installation_id, int) or installation_id <= 0:
        return None
    started = clock()
    found: dict[int, dict] = {}
    seen_total: Optional[int] = None
    for number in range(1, REPO_PAGES + 1):
        left = REPO_LIST_BUDGET_S if number == 1 else REPO_LIST_BUDGET_S - (clock() - started)
        if left <= 0:
            return list(found.values()), True
        wait = min(REPO_PAGE_TIMEOUT_S, left)
        # A PAGE ASKED ON WHAT THE BUDGET HAD LEFT AND NOT ANSWERED IN IT IS WHERE THE LIST STOPPED, not a list that failed:
        # the pages before it were read, and the reader is shown them and told the list went on.
        on_the_rest = number > 1 and wait < REPO_PAGE_TIMEOUT_S
        got = _page_read(token, lambda: request("GET", f"/user/installations/{installation_id}/repositories"
                                                       f"?per_page={REPO_PER_PAGE}&page={number}", token=token,
                                                timeout=wait),
                         what=(f"page {number} of an installation's repository list was not read in the time left"
                               if on_the_rest else "an installation's repository list was not read"),
                         then=("the page shows the pages read before it and says the list went on" if on_the_rest
                               else "the page shows the repositories reviewed so far"))
        if got is None:
            return (list(found.values()), True) if on_the_rest else None
        status, body = got
        listed = body.get("repositories") if status == 200 and isinstance(body, dict) else None
        if not isinstance(listed, list):
            return None
        for item in listed:
            rid = item.get("id") if isinstance(item, dict) else None
            name = item.get("full_name") if isinstance(item, dict) else None
            if (isinstance(rid, int) and not isinstance(rid, bool) and rid > 0 and isinstance(name, str)
                    and _REPOSITORY.fullmatch(name) and all(part.strip(".") for part in name.split("/"))):
                kept = {"id": rid, "full_name": name, "private": bool(item.get("private"))}
                if isinstance(item.get("default_branch"), str):
                    kept["default_branch"] = item["default_branch"]
                found.setdefault(rid, kept)
        total = body.get("total_count")
        seen_total = total if isinstance(total, int) and not isinstance(total, bool) else seen_total
        if len(listed) < REPO_PER_PAGE:
            return list(found.values()), False
    # EVERY PAGE THE BUDGET ALLOWS WAS FULL: the list went on unless GitHub's own count says it did not.
    return list(found.values()), seen_total is None or seen_total > REPO_PAGES * REPO_PER_PAGE


# ---------------------------------------------------------------------------------------------------------------------
# THE REPO DIARY'S READS (spec §5.3). Every helper below returns a typed result, raises `RateLimited` or `GitHubError`
# and NEVER SLEEPS — the module docstring's one rule. A page of results carries the cursor of the next one and the
# caller (a queue job) decides when to ask for it.
#
# WHAT A MISSING VALUE IS: `None`, never `0` and never an empty string. A pull request GitHub gives no `additions` for
# reads `additions=None`; an empty `paths` tuple is "no files listed", and `paths_complete` says whether that is all
# of them. WHAT A FAILURE IS: raised. A repository GitHub will not show (`repository: null` + a `NOT_FOUND` error) is
# a `GitHubError`, not an empty page — a result that cannot tell "nothing merged" from "could not read" is the
# defect class `CLAUDE.md` names first.
#
# THE `owner` AND `name` TRAVEL AS GRAPHQL VARIABLES, never as query text (`pull_titles`' rule), and so does every
# branch name and sha: a branch called `x") {…}` asks about itself and nothing else.
# ---------------------------------------------------------------------------------------------------------------------

T = TypeVar("T")

#: How many commits `commit_pulls` asks about in one GraphQL document — one alias each.
COMMIT_PULLS_PER_CALL = 50

#: GitHub lists at most this many files in `GET /repos/{o}/{r}/commits/{sha}`; a list this long is a cut list, and the
#: true count is then one more read away (`commit_stats`). GitHub's number, not the diary's `PATHS_KEPT`.
_COMMIT_FILES_LISTED = 300


@dataclass(frozen=True)
class Page(Generic[T]):
    """One page of a listing. `next_cursor` is `None` when there is nothing further to ask for — the end of the
    listing, or the point where the caller's `since` was passed."""

    items: tuple[T, ...]
    next_cursor: Optional[str]


@dataclass(frozen=True)
class MergedPull:
    number: int
    title: str
    author_login: Optional[str]
    merged_by_login: Optional[str]
    merged_at: datetime
    updated_at: datetime
    base_ref: str
    head_ref: str
    cross_repository: bool
    merge_commit_sha: Optional[str]
    changed_files: Optional[int]
    additions: Optional[int]
    deletions: Optional[int]
    paths: tuple[str, ...]
    paths_complete: bool
    utc_offset: Optional[int]


@dataclass(frozen=True)
class PullBase:
    """A merged pull request as a branch count reads it (`merged_pull_bases`)."""

    number: int
    base_ref: str
    merged_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class BranchCommit:
    sha: str
    subject: Optional[str]
    author_login: Optional[str]
    author_name: Optional[str]
    committed_at: datetime
    utc_offset: Optional[int]
    pulls: tuple[diary.AssociatedPull, ...]


@dataclass(frozen=True)
class CommitStats:
    additions: Optional[int]
    deletions: Optional[int]
    files_changed: Optional[int]
    paths: tuple[str, ...]


@dataclass(frozen=True)
class CommitLinks:
    pulls: tuple[diary.AssociatedPull, ...]
    parents: Optional[int]


@dataclass(frozen=True)
class CommitText:
    """What the summary reads of a commit: its message and the files it changed, patches included."""

    message: str
    files: tuple[diary.ChangedFile, ...]


@dataclass(frozen=True)
class Tag:
    name: str
    sha: str
    tagged_at: Optional[datetime]


@dataclass(frozen=True)
class Budget:
    """An installation's REST core budget as `GET /rate_limit` states it: `reset` is epoch seconds."""

    limit: int
    remaining: int
    reset: int


@dataclass(frozen=True)
class InstalledRepository:
    id: int
    full_name: str
    default_branch: str
    pushed_at: Optional[datetime]


def _owner_and_name(repo: str) -> tuple[str, str]:
    """`owner/name` split for GraphQL variables. A `repo` that is not that is OUR bug (it came from `identity.target_of`
    or a row we wrote), so it raises `ValueError` and not `GitHubError` — a caller that absorbs GitHub's failures must
    not absorb this one."""
    if (not isinstance(repo, str) or not _REPOSITORY.fullmatch(repo)
            or not all(part.strip(".") for part in repo.split("/"))):
        raise ValueError("repo must be owner/name")
    owner, _, name = repo.partition("/")
    return owner, name


def graphql_rate_limited(body: Any) -> bool:
    """Whether a GraphQL answer is GitHub's PRIMARY rate limit: an HTTP 200 whose `errors` carry the type `RATE_LIMITED`.
    `request` cannot see it as a refusal, so every reader of a GraphQL body that must stop on it asks HERE (`_graphql`,
    and `resolving`'s read of the resolve mutation) and nobody writes the rule a second time."""
    errors = body.get("errors") if isinstance(body, dict) else None
    return isinstance(errors, list) and any(isinstance(e, dict) and e.get("type") == "RATE_LIMITED" for e in errors)


def _graphql(token: str, query: str, variables: dict, *, absent: tuple[tuple[str, ...], ...] = (),
             request=request) -> dict:
    """One GraphQL read; its `data`.

    GraphQL's PRIMARY rate limit is an HTTP 200 whose `errors` say `RATE_LIMITED`, which `request` cannot see as a
    refusal — so it is read here and raised as `RateLimited` with no time to come back (`retry_after_s=None`; the
    caller picks its own fallback). The secondary limit is a 403/429 and `request` has already raised it.

    A NOT_FOUND IS ANSWERED BY GITHUB WITH `null` PLUS AN `errors` ENTRY, never with `null` alone (read 2026-10-31,
    `diary_gql_missing_*.json`): an unknown repository is `repository: null` with `path: ["repository"]`, a pull request
    number that does not exist is `pullRequest: null` with `path: ["repository", "pullRequest"]`. So an entry that is
    NOT_FOUND AND whose `path` is one of the caller's `absent` paths is "the thing asked for is not there" — it is dropped
    and the caller reads the `null` it left. Every other NOT_FOUND raises `GitHubError(status=404)`, and so does any other
    `errors` entry (with the answer's own status), `data` present or not: a partial answer is a list with holes in it,
    and a caller cannot tell a hole from "nothing there". Only the error TYPES are quoted, never the message."""
    status, body = request("POST", "/graphql", token=token, body={"query": query, "variables": variables})
    errors = body.get("errors") if isinstance(body, dict) else None
    if graphql_rate_limited(body):
        raise RateLimited("POST /graphql refused for rate reasons (RATE_LIMITED)", status=200, retry_after_s=None)
    if errors:
        entries = errors if isinstance(errors, list) else [None]
        left = [e for e in entries if not (isinstance(e, dict) and e.get("type") == "NOT_FOUND"
                                           and isinstance(e.get("path"), list) and tuple(e["path"]) in absent)]
        if left:
            kinds = ",".join(sorted({str(e.get("type", "unknown")) if isinstance(e, dict) else "unreadable" for e in left}))
            missing = all(isinstance(e, dict) and e.get("type") == "NOT_FOUND" for e in left)
            raise GitHubError(f"POST /graphql answered with errors ({kinds})", status=404 if missing else status)
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        raise GitHubError("POST /graphql answered without data", status=status)
    return data


def _stamp(value: Any) -> Optional[datetime]:
    """An ISO-8601 stamp with a zone as an aware `datetime`; `None` when absent, unparseable or naive."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _required_stamp(value: Any, what: str) -> datetime:
    stamp = _stamp(value)
    if stamp is None:
        raise GitHubError(f"GitHub answered a {what} that is not a time")
    return stamp


def _count(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _text(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise GitHubError(f"GitHub answered a {what} that is not text")
    return value


def _login(actor: Any) -> Optional[str]:
    """An actor's login SPELT AS A WEBHOOK SPELLS IT. GraphQL gives a bot `dependabot` where the REST API and every
    webhook say `dependabot[bot]`; `diary.is_bot` reads the suffix, so the same account must wear it from every
    source or a backfilled change and a live one would be told apart."""
    if not isinstance(actor, dict):
        return None
    login = actor.get("login")
    if not isinstance(login, str) or not login:
        return None
    if actor.get("__typename") == "Bot" and not login.endswith("[bot]"):
        return f"{login}[bot]"
    return login


def _page_info(connection: Any) -> tuple[Optional[str], list]:
    """`(cursor of the next page or None, nodes)` of a GraphQL connection read with `pageInfo{hasNextPage endCursor}`."""
    if not isinstance(connection, dict):
        raise GitHubError("GitHub answered a listing that is not a connection")
    nodes = connection.get("nodes")
    if not isinstance(nodes, list):
        raise GitHubError("GitHub answered a listing without nodes")
    info = connection.get("pageInfo")
    info = info if isinstance(info, dict) else {}
    cursor = info.get("endCursor")
    return (cursor if info.get("hasNextPage") is True and isinstance(cursor, str) and cursor else None), nodes


def _pulls_of(node: Any) -> tuple[diary.AssociatedPull, ...]:
    connection = node.get("associatedPullRequests") if isinstance(node, dict) else None
    nodes = connection.get("nodes") if isinstance(connection, dict) else None
    out = []
    for pull in nodes if isinstance(nodes, list) else []:
        if not isinstance(pull, dict) or isinstance(pull.get("number"), bool) or not isinstance(pull.get("number"), int):
            raise GitHubError("GitHub answered an associated pull request without a number")
        out.append(diary.AssociatedPull(
            number=pull["number"], merged=pull.get("merged") is True,
            base_ref=_text(pull.get("baseRefName"), "base branch"), head_ref=_text(pull.get("headRefName"), "head branch"),
            cross_repository=pull.get("isCrossRepository") is True))
    return tuple(out)


_ASSOCIATED = "associatedPullRequests(first: 5) { nodes { number merged baseRefName headRefName isCrossRepository } }"

_PULL_FIELDS = """number title updatedAt mergedAt baseRefName headRefName isCrossRepository
  author { __typename login } mergedBy { __typename login } mergeCommit { oid }
  changedFiles additions deletions
  files(first: 100) { totalCount nodes { path } }
  commits(last: 1) { nodes { commit { author { date } } } }"""

_MERGED_LISTING = """query($owner: String!, $name: String!, $first: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(states: MERGED, first: $first, after: $after, orderBy: {field: UPDATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes { %s }
    }
  }
}"""

_MERGED_PULLS = _MERGED_LISTING % _PULL_FIELDS

#: What a branch count reads of a merged pull request, and nothing else: the full listing's `files(first: 100)` and
#: `commits(last: 1)` are a hundred paths and a commit per pull request that a count of `baseRefName` throws away.
_PULL_BASES = _MERGED_LISTING % "number baseRefName mergedAt updatedAt"

_ONE_PULL = """query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) { %s } }
}""" % _PULL_FIELDS

_PULL_FILES = """query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) { files(first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes { path } } }
  }
}"""

_HISTORY = """query($owner: String!, $name: String!, $ref: String!, $since: GitTimestamp!, $first: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    ref(qualifiedName: $ref) {
      target {
        ... on Commit {
          history(since: $since, first: $first, after: $after) {
            pageInfo { hasNextPage endCursor }
            nodes { oid messageHeadline committedDate author { name date user { login } } %s }
          }
        }
      }
    }
  }
}""" % _ASSOCIATED

_TAGS = """query($owner: String!, $name: String!, $first: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    refs(refPrefix: "refs/tags/", first: $first, after: $after, orderBy: {field: TAG_COMMIT_DATE, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        name
        target { ... on Commit { oid committedDate } ... on Tag { target { ... on Commit { oid committedDate } } } }
      }
    }
  }
}"""

_CHANGED_FILES = """query($owner: String!, $name: String!, $sha: GitObjectID!) {
  repository(owner: $owner, name: $name) { object(oid: $sha) { ... on Commit { changedFilesIfAvailable } } }
}"""


def _repository(data: dict, what: str) -> dict:
    """The `repository` of an answer. `null` is a repository this token cannot see (or that no longer exists), and that
    is a failure to read and not an empty repository. GitHub's own answer for it carries a NOT_FOUND error, which
    `_graphql` raises (404) before this is reached; this is the same refusal for a bare `null`."""
    repository = data.get("repository")
    if not isinstance(repository, dict):
        raise GitHubError(f"GitHub did not show the repository ({what})", status=404)
    return repository


def _merged_pull(node: Any) -> MergedPull:
    if not isinstance(node, dict) or isinstance(node.get("number"), bool) or not isinstance(node.get("number"), int):
        raise GitHubError("GitHub answered a pull request without a number")
    files = node.get("files") if isinstance(node.get("files"), dict) else {}
    listed = files.get("nodes") if isinstance(files.get("nodes"), list) else []
    paths = tuple(f["path"] for f in listed if isinstance(f, dict) and isinstance(f.get("path"), str))
    total = _count(files.get("totalCount"))
    commits = node.get("commits") if isinstance(node.get("commits"), dict) else {}
    last = next(iter(commits.get("nodes") or []), None)
    authored = ((last or {}).get("commit") or {}).get("author") or {}
    merge_commit = node.get("mergeCommit")
    oid = merge_commit.get("oid") if isinstance(merge_commit, dict) else None
    return MergedPull(
        number=node["number"],
        title=_text(node.get("title"), "pull request title"),
        author_login=_login(node.get("author")),
        merged_by_login=_login(node.get("mergedBy")),
        merged_at=_required_stamp(node.get("mergedAt"), "merge time"),
        updated_at=_required_stamp(node.get("updatedAt"), "update time"),
        base_ref=_text(node.get("baseRefName"), "base branch"),
        head_ref=_text(node.get("headRefName"), "head branch"),
        cross_repository=node.get("isCrossRepository") is True,
        merge_commit_sha=oid if isinstance(oid, str) and oid else None,
        changed_files=_count(node.get("changedFiles")),
        additions=_count(node.get("additions")),
        deletions=_count(node.get("deletions")),
        paths=paths,
        # Complete only when GitHub's own count of the files equals what the listing carried: an absent count is not
        # evidence that the list is whole.
        paths_complete=total is not None and total == len(paths),
        utc_offset=diary.utc_offset_minutes(authored.get("date") if isinstance(authored, dict) else None),
    )


def _merged_since(token: str, repo: str, query: str, read: Callable[[Any], Any], *, since: datetime,
                  after: Optional[str], first: int, request) -> Page:
    """One page of THE MERGED LISTING (`_MERGED_LISTING`), each node read by `read`, cut at `since` — the one stop rule
    `merged_pull_requests` and `merged_pull_bases` share, so a count and the backfill cannot disagree about which pull
    requests the window holds. `read`'s answer carries `updated_at` and `merged_at`."""
    owner, name = _owner_and_name(repo)
    data = _graphql(token, query, {"owner": owner, "name": name, "first": first, "after": after}, request=request)
    cursor, nodes = _page_info(_repository(data, "pull requests").get("pullRequests"))
    items = []
    for node in nodes:
        item = read(node)
        if item.updated_at < since:
            return Page(tuple(items), None)
        if item.merged_at >= since:
            items.append(item)
    return Page(tuple(items), cursor)


def merged_pull_requests(token: str, repo: str, *, since: datetime, after: Optional[str] = None, first: int = 100,
                         request=request) -> Page[MergedPull]:
    """Merged pull requests, most recently UPDATED first, from `after`; those merged at or after `since`.

    The listing is ordered by `updatedAt` (GitHub offers no order by merge time), and a pull request is never updated
    before it is merged. So the first node UPDATED before `since` ends the listing — nothing after it can have been
    merged at or after `since` — and `next_cursor` is `None` there. Before that point a node merged earlier than
    `since` (updated since by a comment) is skipped, not returned."""
    return _merged_since(token, repo, _MERGED_PULLS, _merged_pull, since=since, after=after, first=first,
                         request=request)


def _pull_base(node: Any) -> PullBase:
    if not isinstance(node, dict) or isinstance(node.get("number"), bool) or not isinstance(node.get("number"), int):
        raise GitHubError("GitHub answered a pull request without a number")
    return PullBase(number=node["number"], base_ref=_text(node.get("baseRefName"), "base branch"),
                    merged_at=_required_stamp(node.get("mergedAt"), "merge time"),
                    updated_at=_required_stamp(node.get("updatedAt"), "update time"))


def merged_pull_bases(token: str, repo: str, *, since: datetime, after: Optional[str] = None, first: int = 100,
                      request=request) -> Page[PullBase]:
    """The merged pull requests `merged_pull_requests` lists, by the same order and the same stop at `since`, each
    read as its number, base and two times only: what the diary-branch count needs (`diary_jobs.ensure_branches`)."""
    return _merged_since(token, repo, _PULL_BASES, _pull_base, since=since, after=after, first=first, request=request)


def merged_pull_request(token: str, repo: str, number: int, *, request=request) -> Optional[MergedPull]:
    """One pull request, read the way the listing reads it; `None` when it does not exist — GitHub's `pullRequest: null`
    with a NOT_FOUND error on `["repository", "pullRequest"]` (`_graphql` says why that error is not raised). A
    repository GitHub does not show is `GitHubError(status=404)`, and so is a pull request that exists and is not merged:
    this reads the merged ones and answering `None` for it would say it was not there."""
    owner, name = _owner_and_name(repo)
    if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
        raise ValueError("number must be a positive whole number")
    data = _graphql(token, _ONE_PULL, {"owner": owner, "name": name, "number": number},
                    absent=(("repository", "pullRequest"),), request=request)
    node = _repository(data, "a pull request").get("pullRequest")
    if node is None:
        return None
    if not isinstance(node, dict) or node.get("mergedAt") is None:
        raise GitHubError("GitHub answered a pull request that is not merged")
    return _merged_pull(node)


def pull_request_paths(token: str, repo: str, number: int, *, limit: int = 300, request=request) -> tuple[str, ...]:
    """The first `limit` file paths of a pull request, a hundred to a read. A pull request GitHub does not show is
    `GitHubError` — an empty tuple would say "no files"."""
    owner, name = _owner_and_name(repo)
    if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
        raise ValueError("number must be a positive whole number")
    paths: list[str] = []
    cursor: Optional[str] = None
    while len(paths) < limit:
        data = _graphql(token, _PULL_FILES, {"owner": owner, "name": name, "number": number, "after": cursor},
                        request=request)
        pull = _repository(data, "a pull request's files").get("pullRequest")
        if not isinstance(pull, dict):
            raise GitHubError("GitHub did not show the pull request", status=404)
        cursor, nodes = _page_info(pull.get("files"))
        paths.extend(f["path"] for f in nodes if isinstance(f, dict) and isinstance(f.get("path"), str))
        if cursor is None:
            break
    return tuple(paths[:limit])


def _changed_file(item: Any) -> diary.ChangedFile:
    """One REST file entry. A malformed entry is `GitHubError`: a file dropped quietly would be a summary written from
    less than the change. `patch` is read with `in`, so a key GitHub left out is `None` and not an empty string."""
    if not isinstance(item, dict):
        raise GitHubError("GitHub answered a changed file that is not an object")
    counts = (_count(item.get("additions")), _count(item.get("deletions")))
    if None in counts:
        raise GitHubError("GitHub answered a changed file without whole counts")
    patch = item["patch"] if "patch" in item else None
    if patch is not None and not isinstance(patch, str):
        raise GitHubError("GitHub answered a changed file whose patch is not text")
    return diary.ChangedFile(_text(item.get("filename"), "file name"), _text(item.get("status"), "file status"),
                             counts[0], counts[1], patch)


def pull_request_body(token: str, repo: str, number: int, *, request=request) -> str:
    """The pull request's body as GitHub shows it NOW, `GET /repos/{repo}/pulls/{n}`; `""` for a null one. A pull request
    GitHub does not show is `GitHubError` carrying its status, and a rate refusal is `RateLimited` (never waited out)."""
    _owner_and_name(repo)
    if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
        raise ValueError("number must be a positive whole number")
    status, body = request("GET", f"/repos/{repo}/pulls/{number}", token=token)
    if status != 200 or not isinstance(body, dict) or "number" not in body:
        raise GitHubError("GET pull request answered something other than a pull request", status=status)
    text = body.get("body")
    if text is None:
        return ""
    if not isinstance(text, str):
        raise GitHubError("GitHub answered a pull request body that is not text", status=status)
    return text


def pull_request_files(token: str, repo: str, number: int, *, limit: int = 300,
                       request=request) -> tuple[diary.ChangedFile, ...]:
    """The first `limit` files of a pull request with their patches, `GET /repos/{repo}/pulls/{n}/files`, a hundred to a
    page: it stops at a page shorter than a hundred or at `limit`, whichever comes first. A pull request GitHub does not
    show is `GitHubError`, never an empty tuple. A page is cut to the room that is left BEFORE its entries are read, so an entry
    past `limit` is never looked at. Nothing here logs or keeps a patch."""
    _owner_and_name(repo)
    if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
        raise ValueError("number must be a positive whole number")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit must be a positive whole number")
    files: list[diary.ChangedFile] = []
    page = 1
    while len(files) < limit:
        status, body = request("GET", f"/repos/{repo}/pulls/{number}/files?per_page={REPO_PER_PAGE}&page={page}",
                               token=token)
        listed = body.get("items") if status == 200 and isinstance(body, dict) else None
        if not isinstance(listed, list):
            raise GitHubError("GET pull request files answered something other than a list", status=status)
        files.extend(_changed_file(item) for item in listed[:limit - len(files)])
        if len(listed) < REPO_PER_PAGE:
            break
        page += 1
    return tuple(files)


def commit_text(token: str, repo: str, sha: str, *, request=request) -> CommitText:
    """A commit's message and files with patches, one REST call (`GET /repos/{repo}/commits/{sha}`), which lists at most
    300 files; a longer commit is read cut, which is what the summary's excerpt is bounded to anyway."""
    _owner_and_name(repo)
    status, body = request("GET", f"/repos/{repo}/commits/{urllib.parse.quote(sha, safe='')}", token=token)
    if status != 200 or not isinstance(body, dict):
        raise GitHubError("GET commit answered something other than a commit", status=status)
    commit = body.get("commit")
    message = commit.get("message") if isinstance(commit, dict) else None
    files = body.get("files")
    if not isinstance(message, str) or not isinstance(files, list):
        raise GitHubError("GitHub answered a commit without a message and files", status=status)
    return CommitText(message, tuple(_changed_file(item) for item in files))


def branch_commits(token: str, repo: str, branch: str, *, since: datetime, after: Optional[str] = None, first: int = 50,
                   request=request) -> Page[BranchCommit]:
    """Commits reachable from a branch since `since` (GitHub's `history`), newest first, with the pull requests
    GitHub associates with each. A branch that does not exist reads as an empty page; a repository that
    is not shown is `GitHubError`.

    `associatedPullRequests` is asked for five: a commit in more pull requests than that has the first five."""
    owner, name = _owner_and_name(repo)
    if since.tzinfo is None:
        raise ValueError("since must carry a time zone")
    stamp = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = _graphql(token, _HISTORY, {"owner": owner, "name": name, "ref": f"refs/heads/{branch}", "since": stamp,
                                      "first": first, "after": after}, request=request)
    ref = _repository(data, "a branch's commits").get("ref")
    history = ((ref or {}).get("target") or {}).get("history")
    if history is None:
        return Page((), None)
    cursor, nodes = _page_info(history)
    commits = []
    for node in nodes:
        if not isinstance(node, dict):
            raise GitHubError("GitHub answered a commit that is not an object")
        author = node.get("author") if isinstance(node.get("author"), dict) else {}
        user = author.get("user") if isinstance(author.get("user"), dict) else {}
        login = user.get("login")
        author_name = author.get("name")
        commits.append(BranchCommit(
            sha=_text(node.get("oid"), "commit id"),
            subject=diary.subject_of(node.get("messageHeadline")),
            author_login=login if isinstance(login, str) and login else None,
            author_name=author_name if isinstance(author_name, str) and author_name else None,
            committed_at=_required_stamp(node.get("committedDate"), "commit time"),
            utc_offset=diary.utc_offset_minutes(author.get("date") if isinstance(author.get("date"), str) else None),
            pulls=_pulls_of(node)))
    return Page(tuple(commits), cursor)


def commit_pulls(token: str, repo: str, shas: Sequence[str], *, request=request) -> dict[str, CommitLinks]:
    """For each commit: its associated pull requests and its parent count — `COMMIT_PULLS_PER_CALL` to one GraphQL
    call. Every sha asked is a key; one GitHub does not answer (no such commit) reads `CommitLinks((), None)`, a count
    GitHub did not give being `None` and not `0`. `parents` is read here so that a push job knows a merge head without
    a second request."""
    owner, name = _owner_and_name(repo)
    wanted = list(dict.fromkeys(shas))
    links: dict[str, CommitLinks] = {}
    for start in range(0, len(wanted), COMMIT_PULLS_PER_CALL):
        batch = wanted[start:start + COMMIT_PULLS_PER_CALL]
        variables: dict[str, str] = {"owner": owner, "name": name}
        variables.update({f"s{i}": sha for i, sha in enumerate(batch)})
        declared = "".join(f", $s{i}: GitObjectID!" for i in range(len(batch)))
        parts = " ".join(
            f"c{i}: object(oid: $s{i}) {{ ... on Commit {{ parents {{ totalCount }} {_ASSOCIATED} }} }}"
            for i in range(len(batch)))
        query = f"query($owner: String!, $name: String!{declared}) {{ repository(owner: $owner, name: $name) {{ {parts} }} }}"
        repository = _repository(_graphql(token, query, variables, request=request), "commits' pull requests")
        for i, sha in enumerate(batch):
            node = repository.get(f"c{i}")
            if not isinstance(node, dict) or not node:
                links[sha] = CommitLinks((), None)
                continue
            parents = node.get("parents")
            links[sha] = CommitLinks(_pulls_of(node), _count(parents.get("totalCount")) if isinstance(parents, dict) else None)
    return links


def commit_on_branch(token: str, repo: str, branch: str, sha: str, *, request=request) -> bool:
    """Whether a commit is in a branch's history: `GET /repos/{repo}/compare/{branch}...{sha}` reads `identical` or
    `behind` — the commit is the branch's tip or an ancestor of it. `ahead` and `diverged` mean it is not. The branch is
    the BASE of the comparison and the commit the HEAD; swapped, the answers invert. Any status but 200 raises, and so
    does a 200 that names no status."""
    _owner_and_name(repo)
    status, body = request("GET", f"/repos/{repo}/compare/{urllib.parse.quote(branch, safe='')}...{urllib.parse.quote(sha, safe='')}",
                           token=token)
    if status != 200:
        raise GitHubError("GET compare answered something other than 200", status=status)
    relation = body.get("status") if isinstance(body, dict) else None
    if relation in ("identical", "behind"):
        return True
    if relation in ("ahead", "diverged"):
        return False
    raise GitHubError("GET compare answered a status this client does not know", status=status)


#: How many commits GitHub lists of a comparison and of a pull request: past it the list is cut.
COMMITS_LISTED = 250


def _shas_of(listed: list, what: str, status: int) -> set:
    shas = {item.get("sha") if isinstance(item, dict) else None for item in listed}
    if not all(isinstance(sha, str) and sha for sha in shas):
        raise GitHubError(f"GET {what} listed a commit without a sha", status=status)
    return shas


def compared_commits(token: str, repo: str, base: str, head: str, *, request=request) -> Optional[frozenset]:
    """The commits `head` has and the branch `base` does not, `GET /repos/{repo}/compare/{base}...{head}` a hundred to a
    page; `None` for a comparison of `COMMITS_LISTED` commits or more, which GitHub does not list whole. Pages that do not
    add up to the total the comparison names raise: a set that is not whole is not read as one."""
    _owner_and_name(repo)
    path = f"/repos/{repo}/compare/{urllib.parse.quote(base, safe='')}...{urllib.parse.quote(head, safe='')}"
    shas: set = set()
    total = status = None
    for page in range(1, COMMITS_LISTED // REPO_PER_PAGE + 2):
        status, body = request("GET", f"{path}?per_page={REPO_PER_PAGE}&page={page}", token=token)
        total = body.get("total_commits") if isinstance(body, dict) else None
        listed = body.get("commits") if isinstance(body, dict) else None
        if status != 200 or isinstance(total, bool) or not isinstance(total, int) or not isinstance(listed, list):
            raise GitHubError("GET compare answered something other than a comparison", status=status)
        if total >= COMMITS_LISTED:
            return None
        shas |= _shas_of(listed, "compare", status)
        if len(listed) < REPO_PER_PAGE or len(shas) >= total:
            break
    if len(shas) != total:
        raise GitHubError(f"GET compare listed {len(shas)} of the {total} commits it names", status=status)
    return frozenset(shas)


def pull_commits(token: str, repo: str, number: int, *, request=request) -> frozenset:
    """A pull request's own commits, `GET /repos/{repo}/pulls/{n}/commits` a hundred to a page, which GitHub lists to
    `COMMITS_LISTED` and no further: a longer pull request's set is cut there, so a commit past it reads as not its own."""
    _owner_and_name(repo)
    if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
        raise ValueError("number must be a positive whole number")
    shas: set = set()
    for page in range(1, COMMITS_LISTED // REPO_PER_PAGE + 2):
        status, body = request("GET", f"/repos/{repo}/pulls/{number}/commits?per_page={REPO_PER_PAGE}&page={page}",
                               token=token)
        listed = body.get("items") if status == 200 and isinstance(body, dict) else None
        if not isinstance(listed, list):
            raise GitHubError("GET pull request commits answered something other than a list", status=status)
        shas |= _shas_of(listed, "pull request commits", status)
        if len(listed) < REPO_PER_PAGE:
            break
    return frozenset(shas)


def commit_stats(token: str, repo: str, sha: str, *, request=request) -> CommitStats:
    """One commit's additions, deletions, files changed and paths — one REST call, which lists at most 300 files. When
    it lists 300 the list is cut, and `files_changed` is then GitHub's own count from one more GraphQL read
    (`changedFilesIfAvailable`), `None` when GitHub has none: the length of a cut list is not a count. Paths are kept to
    `diary.PATHS_KEPT`."""
    owner, name = _owner_and_name(repo)
    status, body = request("GET", f"/repos/{repo}/commits/{urllib.parse.quote(sha, safe='')}", token=token)
    if status != 200 or not isinstance(body, dict):
        raise GitHubError("GET commit answered something other than a commit", status=status)
    stats = body.get("stats") if isinstance(body.get("stats"), dict) else {}
    files = body.get("files")
    if not isinstance(files, list):
        return CommitStats(_count(stats.get("additions")), _count(stats.get("deletions")), None, ())
    paths = tuple(f["filename"] for f in files if isinstance(f, dict) and isinstance(f.get("filename"), str))
    if len(files) >= _COMMIT_FILES_LISTED:
        data = _graphql(token, _CHANGED_FILES, {"owner": owner, "name": name, "sha": sha}, request=request)
        found = _repository(data, "a commit's file count").get("object")
        changed = _count(found.get("changedFilesIfAvailable")) if isinstance(found, dict) else None
    else:
        changed = len(files)
    return CommitStats(_count(stats.get("additions")), _count(stats.get("deletions")), changed,
                       paths[:diary.PATHS_KEPT])


def repository_tags(token: str, repo: str, *, after: Optional[str] = None, first: int = 100,
                    request=request) -> Page[Tag]:
    """Tags, newest commit first. `sha` is the COMMIT a tag points at (an annotated tag is followed to its commit) and
    `tagged_at` that commit's date — an annotated tag's own date is not asked. A tag that points at something other
    than a commit has no commit to date and is left out."""
    owner, name = _owner_and_name(repo)
    data = _graphql(token, _TAGS, {"owner": owner, "name": name, "first": first, "after": after}, request=request)
    cursor, nodes = _page_info(_repository(data, "tags").get("refs"))
    tags = []
    for node in nodes:
        target = node.get("target") if isinstance(node, dict) else None
        if isinstance(target, dict) and "oid" not in target:
            target = target.get("target")
        if not isinstance(target, dict) or not isinstance(target.get("oid"), str) or not target["oid"]:
            continue
        tags.append(Tag(name=_text(node.get("name"), "tag name"), sha=target["oid"], tagged_at=_stamp(target.get("committedDate"))))
    return Page(tuple(tags), cursor)


def installed_repositories(token: str, *, request=request) -> list[InstalledRepository]:
    """Every repository the INSTALLATION token reaches, `GET /installation/repositories`, a hundred to a page. A list
    longer than `REPO_PAGES * REPO_PER_PAGE` is `GitHubError`, never a silent cut: a caller that takes a repository
    missing from the list to be uninstalled would drop one that is only past the cut."""
    found: list[InstalledRepository] = []
    total: Optional[int] = None
    for number in range(1, REPO_PAGES + 1):
        status, body = request("GET", f"/installation/repositories?per_page={REPO_PER_PAGE}&page={number}", token=token)
        listed = body.get("repositories") if status == 200 and isinstance(body, dict) else None
        if not isinstance(listed, list):
            raise GitHubError("GET installation repositories answered something other than a list", status=status)
        total = _count(body.get("total_count"))
        for item in listed:
            if (not isinstance(item, dict) or isinstance(item.get("id"), bool) or not isinstance(item.get("id"), int)):
                raise GitHubError("GitHub answered a repository without an id")
            found.append(InstalledRepository(
                id=item["id"], full_name=_text(item.get("full_name"), "repository name"),
                default_branch=_text(item.get("default_branch"), "default branch"),
                pushed_at=_stamp(item.get("pushed_at"))))
        if len(listed) < REPO_PER_PAGE or (total is not None and len(found) >= total):
            return found
    raise GitHubError(f"the installation lists more repositories than {REPO_PAGES * REPO_PER_PAGE}")


def core_budget(token: str, *, request=request) -> Budget:
    """The token's REST core budget, `GET /rate_limit`'s `resources.core`. That call does not count against the limit
    it reports. An answer without a whole budget (a count that is not a whole number, or one missing) is `GitHubError`:
    a budget read as 0 would hold every backfill for nothing, and one read as plenty would spend what reviews need."""
    status, body = request("GET", "/rate_limit", token=token)
    resources = body.get("resources") if status == 200 and isinstance(body, dict) else None
    core = resources.get("core") if isinstance(resources, dict) else None
    counts = [_count(core.get(key)) for key in ("limit", "remaining", "reset")] if isinstance(core, dict) else [None]
    if any(count is None for count in counts):
        raise GitHubError("GET rate limit answered no core budget", status=status)
    return Budget(*counts)
