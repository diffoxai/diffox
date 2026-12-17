"""What a re-review says about the findings of the reviews before it.

A re-review APPENDS ONE LINE to every earlier finding whose lines changed AND whose thread has not
already been told: the finding's own comment keeps its whole text, where it was, and gains "✅ These
lines changed in `abc1234`." as its last line (`noted_body`). A finding that has already been told is
counted as `already_noticed` and left exactly as it is (counted as `refound`, and `refound_noted`, when
this round found it again). That exception is the whole subject of the ONCE paragraph below,
and it is named here because a caller reading only this line would expect a line per
changed finding on every push, which is the behaviour this module had (as a reply) and the
one it was changed to stop.

🔴 EVERY EARLIER FINDING STAYED OPEN FOREVER. A pull request reviewed three times carried
three reviews' inline comments, none of them resolved, and a reader could not tell which
still applied. Other review bots reply `✅ Addressed in <sha>`, resolve the thread, or say
"no unresolved comments". Ours said nothing, on the argument — a right one —
that a comment once written is never edited, and then said it in a REPLY in the thread,
which put a second comment under every finding that changed. It IS an edit now, and what
the old rule protected is kept: the finding's text is not taken back or reworded, it is
all still there, above the line, and the fingerprint marker that finds the comment again
is still the last one in the body (`noted_body`). THE ONE EXCEPTION is a body that would
pass GitHub's size limit with the line after it: that one keeps the line and the markers
and drops the copy, which stays in the comment's edit history. The reader gets one comment
per finding instead of two.

🔴 IT WAS A FOLD UNTIL 2026-10-14, AND THE READER COULD NOT FOLLOW IT. The edit turned the comment
into one line ("⏪ Earlier round · these lines changed in `abc1234`") over its whole text inside a
closed `<details>`, and on a pull request reviewed three times a reader could not say which comment
had been written after which. What another review bot does was read off real pull requests rather than its
documentation: the comment keeps its text and one line is appended at its end ("✅ Addressed in
commit a5fbb37"), and nothing is deleted. That is the shape here (K2a), with this module's own words
in the line. A comment folded before that day is left as it is — `is_folded` still recognises the old
form, so it is neither folded again nor given a second line — and the record is not rewritten.

WHAT IS CLAIMED, AND WHAT IS NOT. "The code this pointed at changed" is the whole claim,
derived the way the merge check derives it (`merged.classify`, over the file at the head
the finding was posted for and the file at the head now under review): a replacement or a
deletion overlapping the finding's lines, or an insertion inside them. It never says
"fixed" — a rewrite can keep a defect — and a finding whose lines are untouched is left
exactly as it was, because absence from the new review is not evidence (the engine has
real draw variance). A reader who disagrees says so in the thread. The line promises
nothing about a resolve: GitHub refuses that mutation to this App (below). Another review bot can
write "Addressed" because it checks the fix again; this module checks nothing but the lines.

ONCE, AND THE KEY IS OURS. 🔴 It used to be the thread's own `isResolved`, on the
argument that a thread we resolved is a thread we have already spoken in. GitHub refuses
the mutation for this App — `resolveReviewThread` answers `Resource not accessible by
integration`, and another review bot prints the same sentence on the same repository, so it is a
property of the platform and not of this module — so the key was never set and the notice
went out again on EVERY push. Measured over the round of 2026-09-07: 224 findings against
211 automatic notices, 49% of the review surface; on one pull request, 39 findings against 106
notices, 0 of 43 threads resolved, one thread carrying 11.

So a notice is recorded against the finding (`records.record_addressed_notice`) and a
thread that has one is never told twice, whatever GitHub does with the resolve.
`isResolved` is still read and still skips — a human who resolved a thread has settled
it — and both are read before any file is fetched, so neither kind costs a request.

THE BODY'S OWN MARKER IS A SECOND KEY. The row's `addressed_notice_at` is written after
the edit and can be lost; the line carries `NOTE_MARKER` in the comment itself (`is_noted`
reads WHERE it stands, not whether the text contains it), `note` reads the body before it
writes, and a body that already says it was told — in either form — is left alone. So the
edit is idempotent even when the record is not. A write that reports zero rows costs a
journal line and the next round reads the body's word and writes the row again; a write
that RAISES is not absorbed here — it propagates to the caller, which journals it.

RAISES NOTHING A POSTED REVIEW SHOULD PAY FOR. This runs after the summary and the
inline comments are up; a failure here is a journal line and a finding left as it was,
which is what the thread was yesterday.
"""
from __future__ import annotations

import html
import re
import sys
import time
from typing import Any, Callable, NamedTuple, Optional

from diffox.comment import fingerprint as _fingerprint
from diffox.comment.i18n import t
from diffox.comment.summary import _EVERY_SEVERITY_MARK, BODY_LIMIT
from diffox.comment.untrusted import md_code
from diffox.service import github, merged, records
from diffox.service.github import GitHubError, RateLimited

#: How a finding comment says a later round told it its lines changed. Invisible when rendered, and NOT the
#: fingerprint's pattern: `comment.existing_inline` reads the LAST `diffox:f=` in a body and nothing else, and it
#: must still find it. A different word from `FOLD_MARKER`'s, so neither form can be read as the other.
NOTE_MARKER = "<!-- diffox:noted -->"

#: How a finding comment said it had been folded, the form before 2026-10-14 (the module header). Nothing writes it
#: any more; it is kept so that a comment folded then is recognised as already told and left as it is.
FOLD_MARKER = "<!-- diffox:folded -->"

#: Marks a file GitHub refused to serve — `merged._REFUSED`'s twin, and distinct from
#: `None`, which is GitHub saying the file is not there.
_REFUSED = object()

#: The first line of a comment on a FILE (`inline.where_link`): `path:line` in a code span, linked to the blob or bare.
_LINE_LINK = re.compile(r"\[`[^`\n]+:\d+`\]\(\S+\)|`[^`\n]+:\d+`")

_THREAD_PAGES = 5

_THREADS_QUERY = """
query($owner: String!, $name: String!, $pr: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $pr) {
      reviewThreads(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { id isResolved comments(first: 1) { nodes { databaseId } } }
      }
    }
  }
}
"""

_RESOLVE_MUTATION = """
mutation($id: ID!) {
  resolveReviewThread(input: {threadId: $id}) { thread { isResolved } }
}
"""


def _mapping(value: Any) -> dict:
    """`value` if it is a mapping, else `{}` — one step of a GraphQL walk.

    🔴 `X or {}` IS NOT THIS. It falls through on a FALSY non-mapping and hands back the
    value itself on a TRUTHY one, so `("gone" or {}).get("pullRequest")` raises
    `AttributeError` — which is not a `GitHubError` and therefore walks straight PAST
    `settle`'s journal line instead of into it, aborting the settlement with nothing said.
    The shapes first guarded against were all falsy, so every one of them missed it.

    One function because the knowledge is one fact. Written by hand at each level it
    would be the duplication that is itself the defect.
    """
    return value if isinstance(value, dict) else {}


def _required(value: Any, kind: type, field: str, *, non_empty: bool = False) -> Any:
    """`value` when its type is exactly `kind`, else a `GitHubError` naming both.

    🔴 EVERY LEAF OF THIS ANSWER IS REQUIRED, AND WRITING THE CHECK AT EACH LEAF IS THE
    DUPLICATION THAT IS ITSELF THE DEFECT — measured on this branch, twice. One round
    made the inner `comments.nodes` strict and left the outer `reviewThreads.nodes` on
    `or []`, so a string there was iterated one CHARACTER at a time, every character
    skipped as "not a thread", and the listing still answered `complete`. The same round
    required `type(has_next) is bool` two lines below a `bool(node["isResolved"])` — and
    `bool("false")` is `True`, which read a thread as ALREADY RESOLVED and made `settle`
    skip a finding it should have answered. One function, so a field cannot be read with
    a weaker check than its neighbours.

    `type(...) is` and not `isinstance`, because `isinstance(True, int)` is `True` and a
    `databaseId` of `True` is not a comment id — which is why the two `type(x) is int`
    reads in this module were already written that way.

    ABSENT IS NOT WRONG, and this does not decide which is which: a field whose absence
    is an ANSWER (`databaseId: null` on a thread whose first comment was deleted) is
    checked for `None` by its caller BEFORE coming here. What arrives here is a field
    the answer had to carry.

    `non_empty` IS HERE RATHER THAN AT ITS CALLER because the message shape is the
    thing being promised. An empty thread id was refused beside this function in its
    own wording — `a thread's id is empty` — while every neighbouring refusal read
    `<field> is <what came back>`, so the module made one promise and kept two shapes,
    and two journal tests were bound to the suffix of only one of them.

    ONE REFUSAL IN THIS MODULE IS DELIBERATELY NOT OF THIS SHAPE: an `endCursor` missing
    beside `hasNextPage: true`. That is not a field's shape being wrong, it is two
    fields CONTRADICTING each other, and its message says so because no rendering of
    one field's type can.
    """
    if type(value) is not kind:
        raise GitHubError(f"POST /graphql: {field} is {type(value).__name__}, "
                          f"not {kind.__name__}")
    if non_empty and not value:
        raise GitHubError(f"POST /graphql: {field} is an empty {kind.__name__}")
    return value


def _graphql(query: str, variables: dict, *, token: str,
             request: Callable[..., tuple[int, dict]]) -> dict:
    """The `data` MAPPING of one GraphQL call, raising `GitHubError` on anything else.

    Two guarantees, and only the ones every GraphQL call shares: no `errors`, and a
    `data` that is a mapping. WHAT WAS ASKED FOR IS THE CALLER'S KNOWLEDGE, so each call
    site checks its own shape below — writing `repository.pullRequest.reviewThreads`
    here as well would put one derivation in two places, which is the defect rather than
    the safeguard.

    🔴 A GRAPHQL REFUSAL IS AN HTTP 200 CARRYING AN `errors` ARRAY. `github.request`
    raises on STATUS, so a refusal arrived here as a successful call with an empty
    `data`, and both call sites read that as an answer: `resolve` returned `False` —
    byte-identical to a thread nobody had resolved — and `review_threads` returned an
    empty map with `complete=True`, which claims the pull request has no threads at all.
    Neither wrote a journal line, so `settle`'s two `except GitHubError` branches never
    fired. Measured over the round of 2026-09-07: 0 of one pull request's 43 threads
    resolved, one thread carrying 11 repeated notices, and no record of a cause.

    The message is GitHub's own `errors[].message`, because the reason — a permission, a
    node id — cannot be asked for after the fact; only the `message` and `type` fields
    are quoted, since `GitHubError`'s contract is to carry nothing that needs redacting
    before it is logged and an error object also carries the query's own locations.

    PARTIAL DATA IS A REFUSAL TOO. Nothing here wants half an answer: a body carrying
    `errors` beside a half-built `data` would make `complete` a lie and settle findings
    against a listing that is missing threads. This lives at the GraphQL call site
    rather than in `github.request`, which every REST call in this package shares — and
    where a 200 body carrying a field named `errors` would mean nothing of the kind. The
    count of those callers is deliberately not written here: it moves whenever one is
    added, and a number in a comment cannot be told that it has.

    AND A BODY THAT SAYS NOTHING IS NOT AN ANSWER EITHER. A 200 with no `errors` to name
    a reason and no `data` mapping to answer with — a truncated body, a proxy that
    rewrote the payload, a schema move — used to fall through the `errors` gate and be
    read as a negative answer, which is the same defect one door along. It raises with
    what came back instead: the TYPE, never the body, because `GitHubError`'s contract is
    to carry nothing that needs redacting before it is logged.
    """
    _status, body = request("POST", "/graphql", token=token,
                            body={"query": query, "variables": variables})
    errors = (body or {}).get("errors")
    if errors:
        said = "; ".join(
            str(e.get("message") or e.get("type") or "?")[:200]
            for e in (errors if isinstance(errors, list) else [errors])
            if isinstance(e, dict))
        raise GitHubError(f"POST /graphql refused ({said or 'no message'})")
    data = (body or {}).get("data")
    if not isinstance(data, dict):
        raise GitHubError("POST /graphql answered 200 with no data and no errors "
                          f"(data is {type(data).__name__})")
    return data


def review_threads(repo: str, pr: int, *, token: str,
                   request: Callable[..., tuple[int, dict]] = github.request
                   ) -> "tuple[dict, bool]":
    """`({first comment's database id: (thread node id, is_resolved)}, complete)`.

    `complete` is FALSE when the pull request has more threads than `_THREAD_PAGES`
    pages hold; the caller then knows a finding it cannot map may simply be past the
    window, and says so instead of reporting a settlement that looked at everything.
    `complete` is only ever built out of a `pageInfo` that SAID the list ends here —
    never out of a field this could not read, because that is the same claim made from
    silence.

    GraphQL, because REST has no notion of a review THREAD — a comment's node id is not
    the thread's, and `resolveReviewThread` wants the thread's. The first comment of a
    thread is the finding's own inline comment, which is the id `findings.comment_id`
    holds. Raises `GitHubError` on a refusal so the caller can decide — including a
    GraphQL refusal, which arrives as a 200 and is `_graphql`'s whole subject, and
    including a body whose thread connection, comment list or `pageInfo` is not the
    shape this asked for, none of which is a listing this pass can stand behind. An
    EMPTY connection is a different thing and is an answer: no threads, `complete`.

    This paragraph promised the opposite until the reviewer's second round — "a
    malformed answer is an empty map, which resolves nothing" — which had been true
    before the raise and was left standing after it, an unresolved-thread record's
    docstring making exactly the claim this module exists to stop.
    """
    owner, name = repo.split("/", 1)
    found: dict = {}
    after: Optional[str] = None
    for _page in range(_THREAD_PAGES):
        data = _graphql(
            _THREADS_QUERY,
            {"owner": owner, "name": name, "pr": int(pr), "after": after},
            token=token, request=request)
        # WHAT THIS CALL ASKED FOR, LEAF BY LEAF — named here because only here knows
        # what was asked, and checked through `_required`, which is where the exact-type
        # semantics and the message shape live. A leaf this cannot read is NOT a thread
        # that is not there:
        # each of these used to be dropped, the listing then answered `({}, True)` —
        # "this pull request has no review threads and I saw all of them" — and `settle`
        # counted the finding `unmapped`, the number that means GitHub could not name
        # THIS comment's thread. They were found
        # one leaf at a time, which is the argument for `_required` over a check here.
        threads = _required(
            _mapping(_mapping(data.get("repository")).get("pullRequest")).get(
                "reviewThreads"),
            dict, "repository.pullRequest.reviewThreads")
        for node in _required(threads.get("nodes"), list, "reviewThreads.nodes"):
            _required(node, dict, "a reviewThreads node")
            # `non_empty` BECAUSE AN EMPTY ID IS NEITHER A TYPE ERROR NOR A SKIP: the
            # code this replaced dropped it (`not node.get("id")`) and collapsing that
            # skip into a type gate lost it, so `""` was stored as a real mapping and
            # `settle` would have posted a resolve for the thread `""`. A regression
            # this branch introduced two rounds before it was found — and refusing it
            # in wording of its own was the round after that.
            thread_id = _required(node.get("id"), str, "a thread's id", non_empty=True)
            # `_required` AND NOT `_mapping` FOR `comments` TOO: coercing it to `{}`
            # made an ABSENT `comments` and a wrong-typed one produce the identical
            # line about a missing `comments.nodes`, so the true type was unobservable
            # on the box — the `pageInfo` misattribution, one walk above it.
            comments = _required(
                _required(node.get("comments"), dict, "a thread's comments").get("nodes"),
                list, "a thread's comments.nodes")
            if not comments:
                # GitHub SAYS this thread has no first comment. That is the same fact
                # as `databaseId: null` arriving by another route — nobody's finding —
                # and it is an ANSWER, so the listing stays whole. Handled before the
                # key check below rather than by the `or [{}]` this replaces: that
                # fabricated an empty dict GitHub never sent and then judged it for a
                # missing key, which would refuse the listing over an answered thread.
                continue
            first = _required(comments[0], dict, "a thread's first comment")
            if "databaseId" not in first:
                # 🔴 READ WITH `in`, NOT `.get`. The skip below spends `None`, so a
                # comment object that never carried the key at all — a trimmed field, a
                # proxy's abbreviation — bought the skip meant for a DELETED comment,
                # and the listing still answered `complete`. `.get` folded absent and
                # null together inside the guard whose whole job was to keep them apart.
                raise GitHubError("POST /graphql: a comment's databaseId is absent")
            database_id = first["databaseId"]
            if database_id is None:
                # THE ONE LEGITIMATE SKIP, AND THE ONLY ONE. A thread whose first
                # comment has been deleted carries the key with `null` in it; it is
                # nobody's finding, GitHub answered, and the listing is still whole. A
                # `databaseId` of the wrong TYPE is a different fact and is refused
                # below — dropping that one would leave a real finding counted
                # `unmapped` out of a listing calling itself complete.
                continue
            found[_required(database_id, int, "a comment's databaseId")] = (
                thread_id,
                _required(node.get("isResolved"), bool, "a thread's isResolved"))
        # THE END OF THE LIST IS READ FROM THE ANSWER, NEVER FROM SILENCE. `complete`
        # claims every thread was seen, so it may only be built out of a `pageInfo` that
        # said so. `bool("false")` is `True`, so a non-boolean `hasNextPage` does not
        # even fail safe; and a `hasNextPage: True` whose cursor is missing is a listing
        # that cannot be continued, which is a refusal and not a shorter list.
        # `_required` AND NOT `_mapping` HERE: coercing a wrong-type `pageInfo` to `{}`
        # made it raise one line down about a MISSING `hasNextPage`, which is the line
        # an absent `pageInfo` produces. Both refused, so the outcome was right and the
        # record was not — and the readable reason is this branch's whole deliverable.
        page = _required(threads.get("pageInfo"), dict, "reviewThreads.pageInfo")
        if not _required(page.get("hasNextPage"), bool,
                         "reviewThreads.pageInfo.hasNextPage"):
            return found, True
        cursor = page.get("endCursor")
        if not isinstance(cursor, str) or not cursor:
            raise GitHubError("POST /graphql said review threads continue past this "
                              "page and named no cursor to fetch the next one with")
        after = cursor
    return found, False


def noted_body(body: str, *, line: str) -> str:
    """`body` with one line at its end that says a later commit changed what it pointed at.

    THE WHOLE TEXT STAYS WHERE IT WAS, OPEN (K2a; the module header has the record): the rule
    this module was written under ("a comment once written is never edited") protected the finding's text, and it is
    all still there, byte for byte, above the line. THE FINGERPRINT MARKER STAYS THE LAST `diffox:f=`: nothing
    appended carries one, and `comment.existing_inline` reads the last match and nothing else. `NOTE_MARKER` ends the
    body on a line of its own after a blank line, where an HTML comment interrupts no paragraph, and that is the
    position `is_noted` reads.

    A BODY THAT WOULD PASS GITHUB'S LIMIT WITH THE LINE AFTER IT keeps the line and both markers and drops the copy —
    the rule the fold had before it, and `summary.superseded_body`'s argument: the line is what a reader needs, and the
    copy is in the comment's own edit history. Cutting the body instead could stop inside a suggestion fence and leave
    the line and both markers in an unclosed code block, printed as text."""
    tail = f"\n\n✅ {line}\n\n{NOTE_MARKER}"
    if len(body) + len(tail) <= BODY_LIMIT:
        return body + tail
    marker = _fingerprint.last_match(body)
    return (f"<!-- diffox:f={marker} -->" if marker else "") + tail


def is_noted(body: str) -> bool:
    """Is `body` one this module told — by WHERE the marker stands, not by whether the text contains it.

    A FINDING'S BODY QUOTES THE REPOSITORY IT REVIEWED: the suggestion fence and the prompt fold carry code verbatim,
    so a body can contain `NOTE_MARKER` because the diff did (this module's own pull request does). `noted_body`
    writes the line, a blank line, then the marker alone as the LAST line; a body the engine wrote ends with the
    fingerprint marker (`inline._foot`), never with ours.

    A BODY A PERSON EDITED IN GITHUB'S WEB UI CAN COME BACK WITH `\\r\\n` and a trailing newline; unnormalised, a
    told comment would not be recognised and would be given a second line."""
    lines = body.replace("\r\n", "\n").rstrip().split("\n")
    return len(lines) >= 3 and lines[-1] == NOTE_MARKER and lines[-2] == "" and lines[-3].startswith("✅ ")


def is_folded(body: str) -> bool:
    """Is `body` one this module folded in the form it wrote until 2026-10-14 — by WHERE the marker stands.

    NOTHING WRITES THIS FORM ANY MORE, AND IT IS STILL READ: a comment folded before that day was already told, and
    `note` leaves it exactly as it is — rewriting it into the new form would rewrite the record, and a line under a
    fold would tell the reader twice. The fold wrote its line, a blank line, then the marker alone on the third line;
    that position was ours, and nothing the engine writes about a diff starts a comment with it.

    A BODY A PERSON EDITED IN GITHUB'S WEB UI CAN COME BACK WITH `\\r\\n`; unnormalised, a folded comment would
    not be recognised."""
    body = body.replace("\r\n", "\n")
    lines = body.split("\n", 3)
    return len(lines) >= 3 and lines[0].startswith("⏪ ") and lines[1] == "" and lines[2] == FOLD_MARKER


def note(repo: str, comment_id: int, *, line: str, token: str,
         request: Callable[..., tuple[int, dict]] = github.request, replace: bool = False) -> bool:
    """Append the line to one finding's own inline comment. `True` when it was told now, `False` when it already
    was — in this form (`is_noted`) or in the fold before it (`is_folded`).

    `replace` IS THE REDRAWN COMMENT'S FIXED LINE (spec 2026-11-02, R4): a later, truer line in place of the one the
    comment carries — "fixed in `sha`" over "these lines changed in `sha`" — so a finding the check closed never shows
    only the older notice. `True` when the comment carries `line` after the call, the same line
    already there included; a fold before 2026-10-14 is still left as it is, and still `False`.

    READ FIRST, because the body is not kept anywhere but on GitHub (`schema.sql`: the record stores no model
    prose), and because the body is the second key that says "already told": the row's `addressed_notice_at`
    is written after the edit and can be lost. Raises `GitHubError` on a refusal or a comment with no body."""
    path = f"/repos/{repo}/pulls/comments/{int(comment_id)}"
    _status, row = request("GET", path, token=token)
    body = row.get("body") if isinstance(row, dict) else None
    if not isinstance(body, str) or not body:
        raise GitHubError(f"GET {path} carried no body to add the line to")
    if is_folded(body) or (is_noted(body) and not replace):
        return False
    if is_noted(body):
        # THE OLD LINE, ITS BLANK AND THE MARKER COME OFF, and the new line goes on the way `noted_body` puts one on.
        body_only = "\n".join(body.replace("\r\n", "\n").rstrip().split("\n")[:-3]).rstrip()
        wanted = noted_body(body_only, line=line)
        if wanted != body.replace("\r\n", "\n").rstrip():
            request("PATCH", path, token=token, body={"body": wanted})
        return True
    request("PATCH", path, token=token, body={"body": noted_body(body, line=line)})
    return True


def finding_text(body: "str | None") -> Optional[str]:
    """What a finding's own comment opens with: its title, or — for a finding nobody titled — its claim. `None` for
    a body this cannot read that way.

    READ OFF THE PAGE BECAUSE IT IS KEPT NOWHERE ELSE. A published finding stores no prose (`schema.sql`: its text is
    on GitHub), and its title is written after the review by the reader seat and held only for that render
    (`comment/titles`, `handler._titles`) — so a later round's table has the comment and nothing else to name an
    earlier finding by. `inline.finding_comment` writes the badge line first, then the title in bold when there is
    one, then the claim: the second line is the answer either way, and the claim is the fallback the table already
    takes for a row nobody titled (`summary._inline_index`).

    UNESCAPED, because `md_text` escaped it on the way out and the table escapes it again on the way in
    (`summary._cell`): `&#x27;` would otherwise reach the reader as text. A FOLDED BODY (the form before 2026-10-14)
    opens with its line and not with a badge, and so does anything this renderer did not write: both answer `None`,
    and the table falls back to `_cell`'s own `—`.

    THE BADGE IS KNOWN BY EVERY MARK IT HAS WORN (`summary._EVERY_SEVERITY_MARK`), not only by today's: a comment posted
    under a mark its class has since left still opens with it, and is still an open thread a later round's table names.

    🔴 A COMMENT ON THE FILE OPENS WITH THE LINE IT IS ABOUT (`inline.where_link`), then a blank line, then the badge —
    and this read only the badge's place, so every such comment answered `None` and its row read `—`. A customer pull
    request's page (2026-11-04) drew three that way, two of them findings with titles of their own. The link and its
    blank line are read past, in that shape and no other. A fixed row keeps the text it was fixed with
    (`records.record_fixed`), so a row recorded `—` before this stays `—`."""
    if not isinstance(body, str):
        return None
    lines = body.replace("\r\n", "\n").split("\n", 4)
    if len(lines) > 3 and lines[1] == "" and _LINE_LINK.fullmatch(lines[0]):
        lines = lines[2:]
    if len(lines) < 2 or not lines[0].startswith(_EVERY_SEVERITY_MARK):
        return None
    second = lines[1].strip()
    if len(second) > 4 and second.startswith("**") and second.endswith("**"):
        second = second[2:-2].strip()
    return html.unescape(second) or None


def resolve(thread_id: str, *, token: str,
            request: Callable[..., tuple[int, dict]] = github.request) -> bool:
    """Resolve one review thread. `True` only when GitHub says it is resolved now.

    A refusal RAISES `GitHubError` naming GitHub's reason (see `_graphql`) rather than
    returning `False`, which `settle` cannot tell from a thread that is simply still
    open — and which is what made the notice repeat on every push in silence.

    So does an answer whose `isResolved` is not a BOOLEAN — absent, `null`, or a string.
    The field is what this call asked for, so anything but a boolean means the mutation
    did not happen, and it is raised rather than folded into the same `False` an open
    thread returns. `_required` is why it is a boolean and not `bool(x)`: `bool(None)`
    is `False`, which is the file's own "a missing measurement is `None`, never `0`"
    rule, and reading the key by presence alone still broke it — `{"isResolved": None}`
    has the key. That was one door inside the guard added first, and the listing's copy of the
    same read had it too — which is what put the check in one function instead of two.
    """
    data = _graphql(_RESOLVE_MUTATION, {"id": thread_id}, token=token, request=request)
    return _required(
        _mapping(_mapping(data.get("resolveReviewThread")).get("thread")).get(
            "isResolved"),
        bool, "resolveReviewThread.thread.isResolved")


#: How long the read of a pull request's earlier findings may take before a review is posted. It runs on the
#: path of a paid review (`handler._earlier_findings`), two file reads per distinct path and head, each with
#: `github.request`'s own socket timeout; past this the rest are left unclassified and the list says so.
#: This is the bound that caller PASSES as `judge(budget_s=...)`, not a default: `judge` is unbounded unless asked.
EARLIER_BUDGET_S = 20.0


class Earlier(NamedTuple):
    """One earlier inline finding of the pull request, and what a round at a later head can say about it."""

    comment_id: int
    path: str
    line: int
    severity: Optional[str]
    fingerprint: Optional[str]
    published: bool
    #: The reactions the thumbs timer wrote last on the comment; `None` twice when it has not read it.
    up: Optional[int]
    down: Optional[int]
    #: One of `merged.VERDICTS`, or `None` when the finding was not classified — resolved, already told,
    #: found again this round, without a thread, or past the budget. `None` is never "unchanged".
    verdict: Optional[str]
    #: The review thread's node id, or `None` when GitHub named no thread for the comment.
    thread_id: Optional[str]
    resolved: bool
    told: bool
    refound: bool
    #: What the finding's own comment opens with (`finding_text`): read only for a finding still open, only when the
    #: caller asked (`judge(texts=True)`), and `None` when it was not read — never an invented title.
    text: Optional[str] = None
    #: The commit the finding was written against, and the last line of its range — what the redrawn comment's fixed
    #: check reads the old code at (`service/fixed`, spec 2026-11-02 R4). `None` from a caller that built one by hand.
    at: Optional[str] = None
    end: Optional[int] = None

    @property
    def standing(self) -> bool:
        """Shown, in a thread GitHub named and nobody resolved, never told, not found again — a finding a later round
        may still call open, before what its lines did is asked. ONE PREDICATE FOR THE TWO PLACES THAT ASK IT, the
        summary's open rows (`handler._still_open`) and the text read for them (`judge`), so the read cannot search
        a set the rows do not (`CLAUDE.md`: a gate and the value it selects must search the same set)."""
        return (self.published and self.thread_id is not None and not self.resolved and not self.told
                and not self.refound)

    @property
    def closed_by_hand(self) -> bool:
        """Shown, in a thread GitHub named and SOMEBODY ELSE resolved — never told, not found again. A close of ours is
        always told first (`handler._settle_fixed` records the fix, and `settle` the notice, before either resolves),
        so a resolved thread nobody told is the author's, or their coding agent's.

        NEITHER OPEN NOR FIXED, AND IT USED TO BE NEITHER ON THE PAGE: the redrawn comment said "Açık bulgu yok" over
        a pull request whose findings had all been closed by hand, and named none of them. Measured over the round of
        2026-11-03..10 on a customer repository inside that switch: 24.2% of earlier findings, in 34.1% of
        its pull requests, were in neither list. The page now asks the fixed
        check about it when its file changed, and lists what that check does not call fixed in a quiet fold at its
        foot (`page._closed_fold`)."""
        return (self.published and self.thread_id is not None and self.resolved and not self.told
                and not self.refound)

    @property
    def closed_by_hand_found_again(self) -> bool:
        """`closed_by_hand`, but this round found it again. NOT A FIXED-CHECK QUESTION, so it stays out of
        `closed_by_hand`: a defect the model has just found again was not fixed, and asking would only spend. The page
        draws this round's own row for it in the closed fold, under this thread (`handler._closed_again`)."""
        return (self.published and self.thread_id is not None and self.resolved and not self.told
                and self.refound)

    @property
    def owed_line(self) -> bool:
        """The line is owed: its lines changed or its file is gone at this head, in a thread nobody resolved, never
        told and not found again. `settle` appends it to exactly these, and the summary counts exactly these in its
        last-round line (`handler._changed_under`) — one set, read by both."""
        return (self.thread_id is not None and not self.resolved and not self.told and not self.refound
                and self.verdict in (merged.CHANGED, merged.FILE_GONE))


class Judged(NamedTuple):
    """Every earlier inline finding, judged against one head."""

    findings: tuple
    #: `False` when the thread listing ran past its pages or the time budget ran out: what is here is true,
    #: and "nothing else is open" cannot be said from it.
    complete: bool
    #: `{(path, ref): lines}` — every file `judge` read, when the caller asked to keep them (`keep_files`): the fixed
    #: check reads the same two versions of each file, and a second read would be a second answer from GitHub to the
    #: same question. A refused read is not here; a 404 is `None`.
    files: Optional[dict] = None


def judge(conn: Any, *, installation_id: int, repo: str, pr: int, head_sha: str, token: str,
          found=(), budget_s: Optional[float] = None, texts: bool = False, changed_texts: bool = False,
          at_head: bool = False, request: Callable[..., tuple[int, dict]] = github.request,
          clock: Callable[[], float] = time.monotonic, keep_files: bool = False, closed: bool = False) -> Judged:
    """Read every earlier inline finding of the pull request and say what `head_sha` did to its lines.
    WRITES NOTHING: no line appended, no resolve, no row.

    ONE READ FOR TWO READERS. The summary lists the earlier findings still open, before it is posted;
    `settle` appends the line to the ones whose lines changed, after. Classified twice they could disagree — a file
    read at two moments, a thread resolved in between — so both are handed this one answer (`CLAUDE.md`: two
    halves of one operation are derived from one resolved value).

    `texts` ASKS FOR WHAT EACH STILL-OPEN FINDING SAYS (`Earlier.text`, `finding_text`): the summary's table names
    every open finding by its title, and an earlier finding's title is on its comment
    and nowhere else. One `GET` per finding that is still open after classification and none for any other, AFTER
    every finding is classified and inside what is left of the budget, so a slow read can cost a title and never a
    classification. A text that could not be read is `None` and the answer stays whole: a missing title is not a
    missing finding. `settle`, judging for itself, asks for none.

    `changed_texts` ASKS THE SAME OF A FINDING WHOSE LINES CHANGED (`owed_line`), with `texts`: a review block's table
    gives it one struck row, named by its title (one-review-block, B1 item 4). Only a repository inside the switch
    asks — no other surface draws that row — so every other review reads exactly what it read before.

    `found` IS THIS ROUND'S OWN FINGERPRINTS. A finding the round found again is current, not earlier; after
    the post `inline_findings_before` leaves it out because the round's row names its comment, and before the
    post that row has no comment yet.

    `at_head` JUDGES THE COMMENTS ANOTHER ROUND RECORDED AT `head_sha` TOO (`inline_findings_before`'s `at_head`, asked
    only inside the one-review-block switch): their lines are this head's, so each is `UNCHANGED` without a file read
    or a second of the budget, and is open or closed by its thread, its notice and this round's fingerprints alone.

    `closed` IS THE REDRAWN COMMENT'S (spec 2026-11-02): a finding somebody closed by hand (`Earlier.closed_by_hand`)
    gets its two files read, after everything else, for the fixed check, and its title read, for the page's fold of
    closed findings. It is still never classified: its verdict stays `None`.

    WHAT IS SETTLED IS SKIPPED BEFORE ANY FILE IS READ, as `settle` always did: no thread, resolved, told,
    found again. `clock` AND `budget_s` bound the rest; a finding past the budget keeps `verdict=None`
    and the answer is marked incomplete.

    `budget_s` IS NO BOUND UNLESS ONE IS GIVEN. The caller that runs before a paid review is posted passes
    `EARLIER_BUDGET_S`; `settle`, judging for itself after the post, passes none, as it never had one — a tail
    left unclassified there is a finding nobody is told about this round. IT IS A TOTAL: the clock starts
    before the thread listing.

    RAISES what the thread listing raises (`review_threads`), `RateLimited` included: the caller decides what
    an unreadable pull request costs."""
    rows = records.inline_findings_before(conn, installation_id, repo, pr, head_sha, at_head=at_head)
    if not rows:
        return Judged((), True)
    deadline = None if budget_s is None else clock() + budget_s
    threads, complete = review_threads(repo, pr, token=token, request=request)
    if not complete:
        print(f"diffox: {repo}#{pr}: more review threads than {_THREAD_PAGES * 100}; "
              f"findings past that window are not judged", file=sys.stderr)
    again = {str(f) for f in found if f}
    spent = False
    cache: dict = {}

    def lines(path: str, ref: str) -> Any:
        """The file's lines, `None` when GitHub says it is not there (404), or
        `_REFUSED` when GitHub would not say — and the two must stay apart: a refused
        read stored as `None` would read as "the file is gone" one line down and resolve
        a thread over a transient 5xx."""
        key = (path, ref)
        if key not in cache:
            try:
                cache[key] = merged.file_at(repo, path, ref, token=token, request=request)
            except RateLimited:
                raise
            except GitHubError as exc:
                print(f"diffox: {repo}#{pr}: {path} at {ref[:10]} could not be read for "
                      f"the addressed check ({exc})", file=sys.stderr)
                cache[key] = _REFUSED
        return cache[key]

    out = []
    for _seq, comment_id, path, line, end, old_head, told, severity, fingerprint, published, up, down in rows:
        thread = threads.get(int(comment_id))
        thread_id, resolved = thread if thread is not None else (None, False)
        refound = fingerprint is not None and str(fingerprint) in again
        verdict = None
        if thread is not None and not resolved and not told and not refound:
            if old_head == head_sha:
                # RECORDED AT THIS VERY HEAD (`at_head`): nothing changes within one commit.
                verdict = merged.UNCHANGED
            elif deadline is not None and clock() > deadline:
                spent = True
            else:
                before = lines(path, old_head)
                after = lines(path, head_sha) if before not in (None, _REFUSED) else _REFUSED
                verdict = (merged.UNREADABLE if before is _REFUSED or after is _REFUSED
                           else merged.classify(before, after, int(line), end))
        out.append(Earlier(int(comment_id), path, int(line), severity, fingerprint, bool(published), up, down,
                           verdict, thread_id, bool(resolved), bool(told), refound,
                           at=old_head, end=int(end) if end is not None else None))
    if spent:
        left = sum(1 for f in out if f.verdict is None and f.thread_id and not f.resolved
                   and not f.told and not f.refound)
        print(f"diffox: {repo}#{pr}: the budget of {budget_s:.0f}s for judging earlier findings ran "
              f"out; {left} left unclassified", file=sys.stderr)
    if closed:
        # A FINDING SOMEBODY CLOSED BY HAND (`Earlier.closed_by_hand`) IS READ TOO, for the fixed check: its two files,
        # AFTER every open finding is classified and inside what is left of the budget, so a slow read costs a closed
        # finding's question and never an open one's verdict. Past the budget it is simply not read — it is listed as
        # closed, not fixed, and the answer stays whole: nothing about what is OPEN depends on it.
        for f in out:
            if not f.closed_by_hand or not f.at or f.at == head_sha:
                continue
            if deadline is not None and clock() > deadline:
                break
            # 🔴 AND A RATE LIMIT STOPS THESE READS INSTEAD OF LEAVING `judge`: `lines` re-raises it,
            # and out of here it would cost every verdict above — the caller draws no earlier finding at all.
            try:
                if lines(f.path, f.at) not in (None, _REFUSED):
                    lines(f.path, head_sha)
            except RateLimited as exc:
                print(f"diffox: {repo}#{pr}: rate limited reading a closed finding's files ({exc}); the rest are "
                      "listed as closed without being asked", file=sys.stderr)
                break
    if texts:
        out = _with_texts(out, repo=repo, pr=pr, token=token, request=request, clock=clock, deadline=deadline,
                          changed=changed_texts, closed=closed)
    kept = {key: value for key, value in cache.items() if value is not _REFUSED} if keep_files else None
    return Judged(tuple(out), complete and not spent, kept)


def _with_texts(out: list, *, repo: str, pr: int, token: str, request: Callable[..., tuple[int, dict]],
                clock: Callable[[], float], deadline: Optional[float], changed: bool = False,
                closed: bool = False) -> list:
    """`out`, with `text` read for every finding still open on lines that stand — `judge(texts=True)`'s half — and,
    with `changed`, for every one whose lines changed (`owed_line`, `judge(changed_texts=True)`), and with `closed`, for
    every one somebody closed by hand (`closed_by_hand`, `judge(closed=True)`) — THOSE LAST, after every other read,
    so a slow read costs a closed finding's title and never an open one's.

    A REFUSED READ COSTS ITS OWN TITLE AND IS COUNTED; A RATE LIMIT STOPS THE READS AND IS SAID. Neither raises: the
    classification above is whole by now, and a title is not worth it (the table falls back to `—`). The post that
    follows meets a rate limit on its own call, where it is that call's to raise."""
    # COUNTED APART, because the journal says which: an open finding is listed without its text, a changed one drawn,
    # a closed one folded.
    unread = {"open": 0, "changed": 0, "closed": 0}
    limited = False
    kept = list(out)

    def which(finding) -> Optional[str]:
        return ("open" if finding.standing and finding.verdict == merged.UNCHANGED
                else "changed" if changed and finding.owed_line
                else "closed" if closed and finding.closed_by_hand else None)

    asked = [(i, which(f)) for i, f in enumerate(out) if which(f) is not None]
    for i, kind in [pair for pair in asked if pair[1] != "closed"] + [pair for pair in asked if pair[1] == "closed"]:
        finding = out[i]
        if limited or (deadline is not None and clock() > deadline):
            unread[kind] += 1
            continue
        path = f"/repos/{repo}/pulls/comments/{int(finding.comment_id)}"
        try:
            _status, row = request("GET", path, token=token)
        except RateLimited as exc:
            limited = True
            unread[kind] += 1
            print(f"diffox: {repo}#{pr}: rate limited reading an earlier finding's text ({exc}); the rest are "
                  "listed without one", file=sys.stderr)
            continue
        except (GitHubError, OSError) as exc:
            unread[kind] += 1
            print(f"diffox: {repo}#{pr}: comment {finding.comment_id}'s text could not be read ({exc})",
                  file=sys.stderr)
            continue
        body = row.get("body") if isinstance(row, dict) else None
        text = finding_text(body)
        if text is None:
            unread[kind] += 1
        kept[i] = finding._replace(text=text)
    if unread["open"]:
        print(f"diffox: {repo}#{pr}: {unread['open']} still-open earlier finding(s) listed without their text",
              file=sys.stderr)
    if unread["changed"]:
        print(f"diffox: {repo}#{pr}: {unread['changed']} earlier finding(s) whose lines changed drawn without their "
              "text", file=sys.stderr)
    if unread["closed"]:
        print(f"diffox: {repo}#{pr}: {unread['closed']} earlier finding(s) closed by hand folded without their text",
              file=sys.stderr)
    return kept


def settle(conn: Any, *, installation_id: int, repo: str, pr: int, head_sha: str,
           token: str, lang: Optional[str] = None,
           request: Callable[..., tuple[int, dict]] = github.request,
           judged: "Optional[Judged]" = None) -> dict:
    """Append the line to every earlier inline finding whose lines changed by `head_sha`, and try to resolve its
    thread.

    Answers the counts by `merged` verdict plus `noted`, `resolved`, `skipped` (already resolved),
    `already_noticed` (told before — by this line or by the fold before it — or found already told), `refound`
    (found again this round, so current) and `refound_noted` (the part of `refound` that had been told),
    `unmapped` (no thread GitHub could name) and `truncated` (1 when the judged answer was incomplete), so the
    caller can print one line. `folded` and `refound_folded` were these two counts' names while the notice was a
    fold (until 2026-10-14); a journal line before that day says `folded=`. A `RateLimited` propagates for the
    reason `merged.check_pull_request` gives; any other refusal of GitHub is a journal
    line and the rest of the findings are still tried.

    It works from a `Judged` — the one it is handed, or, when none is, the one it reads
    itself through `judge`. A handed one is how the summary and the settlement stay ONE
    answer: the findings the summary listed as open are the findings this leaves, and the ones its last-round
    line counted are the ones this tells, because neither read the files or the threads a second time. When it
    judges for itself it takes no time bound, as it never had one.
    """
    counts: dict = {v: 0 for v in merged.VERDICTS}
    counts.update(noted=0, refound_noted=0, resolved=0, skipped=0, already_noticed=0, unmapped=0,
                  truncated=0, refound=0)
    if judged is None:
        try:
            judged = judge(conn, installation_id=installation_id, repo=repo, pr=pr, head_sha=head_sha,
                           token=token, request=request)
        except RateLimited:
            raise
        except (GitHubError, OSError) as exc:
            print(f"diffox: {repo}#{pr}: review threads could not be read, nothing resolved "
                  f"({exc})", file=sys.stderr)
            return counts
    if not judged.complete:
        counts["truncated"] = 1
    for finding in judged.findings:
        comment_id, thread_id, verdict = finding.comment_id, finding.thread_id, finding.verdict
        if thread_id is None:
            # A COMMENT WITH NO THREAD IS A COUNT, NOT A SKIP: a deleted comment, a
            # thread past the page limit, a node GitHub did not shape as expected —
            # each is a finding this pass could not judge, and "could not judge" must
            # not read as "nothing to judge".
            counts["unmapped"] += 1
            continue
        if finding.resolved:
            counts["skipped"] += 1
            continue
        if finding.refound:
            # FOUND AGAIN THIS ROUND: current, not earlier. AND WHEN IT HAD ALREADY BEEN TOLD, the summary's row
            # links to a comment whose last line says its lines changed — the case the design leaves unbuilt until
            # it is seen, counted here so that it can be.
            counts["refound"] += 1
            if finding.told:
                counts["refound_noted"] += 1
            continue
        # AND THE ONE WE HAVE ALREADY SPOKEN IN. Counted rather than dropped from the
        # pass: a finding that vanished here would make "the reader was already told"
        # byte-identical to "there were no earlier findings", which is the record the
        # repeat itself came from. Read before any file, like `isResolved`, so it costs
        # nothing.
        if finding.told:
            counts["already_noticed"] += 1
            continue
        if verdict is None:
            continue                                    # past the budget: `truncated` says so
        counts[verdict] += 1
        if not finding.owed_line:
            continue
        key = "x.gone_since" if verdict == merged.FILE_GONE else "x.changed_since"
        line = t(key, lang, sha=md_code(str(head_sha)[:7], limit=40))
        try:
            # THE LINE FIRST, AND ONLY A LINE THAT IS THERE EARNS THE RECORD — a notice recorded but never
            # written would be a finding nobody was told about and nothing will tell again.
            if note(repo, comment_id, line=line, token=token, request=request):
                counts["noted"] += 1
            else:
                counts["already_noticed"] += 1
            # THE RECORD IS WRITTEN BEFORE THE RESOLVE IS EVEN ATTEMPTED: the resolve is what GitHub refuses
            # this App, and hanging the record off it is exactly how the notice came to repeat.
            # 🔴 AND THE WRITE IS READ. A line up and NOT durably recorded is the repeat coming back unless
            # the body's own marker stops it, and discarding the row count made that indistinguishable from
            # a recorded one. There is no repair here (the line is already up), so it is a journal line.
            # 🔴 UNDER A SAVEPOINT, BECAUSE THIS IS THE ONE WRITE AFTER THE POST THAT TOUCHES AN EARLIER REVIEW'S
            # ROWS. The reactions timer updates the same rows inside one long transaction, and another review of
            # the pull request can too; the claim carries the ledger's five-second `lock_timeout`, and a statement
            # that fails here would abort the claim's transaction — the published mark and the charge with it —
            # and the delivery would buy the review a second time. The line is already on the page and says so in
            # its own body (`is_noted`), so a row lost here costs a journal line and is written by the next round.
            # (Not the `except (GitHubError, OSError)` below: a database error is neither, and the line stands.)
            try:
                with conn.transaction():
                    recorded = records.record_addressed_notice(conn, installation_id, repo, pr, comment_id)
            except Exception as exc:  # noqa: BLE001 - see above; the line stands
                print(f"diffox: {repo}#{pr}: comment {comment_id} was told and its row could not be written "
                      f"({type(exc).__name__}: {exc}); its body says so and the next round reads that",
                      file=sys.stderr)
            else:
                if not recorded:
                    print(f"diffox: {repo}#{pr}: comment {comment_id} was told and no row recorded it; "
                          f"its body says so and the next round reads that", file=sys.stderr)
        except RateLimited:
            raise
        except (GitHubError, OSError) as exc:
            print(f"diffox: {repo}#{pr}: comment {comment_id} was NOT told and stays as it was ({exc})",
                  file=sys.stderr)
            continue
        try:
            # ITS OWN `try`, BECAUSE GITHUB REFUSES THIS ONE FOR THE APP ON EVERY CALL (the header says why):
            # sharing a sentence with a refused notice made every successful one read as a failure.
            if resolve(thread_id, token=token, request=request):
                counts["resolved"] += 1
        except RateLimited:
            raise
        except (GitHubError, OSError) as exc:
            print(f"diffox: {repo}#{pr}: comment {comment_id} is told; its thread stays open ({exc})",
                  file=sys.stderr)
    if counts["unmapped"]:
        print(f"diffox: {repo}#{pr}: {counts['unmapped']} earlier finding(s) have no "
              f"review thread GitHub could name; left as they were", file=sys.stderr)
    return counts
