"""Where a round's summary and findings go on a pull request kept as ONE review block (B1, B2, B4, B5).

THE BLOCK IS A REVIEW whose body is the summary and whose inline comments are the findings. A first round with
findings posts one; a later round with nothing new edits it where it stands (B4); a later round with a new finding
moves it to the bottom (B5), because GitHub adds no comment to a submitted review. A round with no findings and no
block posts none: a review without an inline comment can never be removed (`remove_review`), so its summary goes into
the placeholder issue comment as it always did (B1) — `fell_back`, which the handler answers with today's path.

THE MOVE IS ORDERED SO THAT A FAILURE HALF-WAY LEAVES TWO BLOCKS AND NEVER NONE, and the record is ordered around it
(spec R1): the new block is posted and read back first; its comments are named in the record; each old comment's
reactions are read; the old block's body is written ONCE — emptied while its comments still stand (the one order
GitHub accepts), or the pointer over what has to stay — and only then is each reading kept and its comment deleted.
What cannot be confirmed — a re-post GitHub did not list, a thread a person replied to, a comment the record cannot
name, a reaction that could not be read — stays where it is, under one line pointing down; a reading the record
refused is known only after the write, and over an emptied body its comment stays under no line at all.

WHAT THIS MODULE DOES NOT DECIDE: whether the repository is inside the switch, what is open and what is not (the
handler judges that before the post, `addressed.judge`, and `plan` only sorts the answer), and the summary's text.

THE BANNER (B3, B6, B7) IS WRITTEN HERE TOO, over whichever summary the pull request has (`Where`): `put_banner` while
a later round runs or a push is paused, `end_banner` when the round ends. Which banner, and when, is the handler's.
"""
from __future__ import annotations

import re
import sys
from typing import Callable, NamedTuple, Optional

from diffox.comment.fingerprint import last_match, short_id
from diffox.comment.placement import FILE_SUBJECT
from diffox.comment.summary import (
    MARKER, SUPERSEDED_MARKER, _seen_before, banner_failed, banner_of, block_body, head_sha_of, is_reviewing,
    pointer_body, sha_marker, strip_banner, upgrade_marker,
)
from diffox.service import merged
from diffox.service.comment import (
    CommentListingTruncated,
    InlineReviewNotPosted,
    LivingBlock,
    _every_row,
    _reviews_path,
    _written_by,
    delete_review_comment,
    edit_comment,
    minimize,
    post_inline_review,
    remove_review,
    update_review_body,
)
from diffox.service.github import ABSORBED_EXCEPTIONS, GitHubError
from diffox.service.identity import ReviewTarget
from diffox.service.thumbs import GONE, read_finding_or_gone

# `block_body` is re-exported for the caller that renders a block's body without importing the summary module.
__all__ = ["BlockResult", "Keep", "LINKED", "Leaving", "NO_REPOST", "Plan", "REACTED", "REPLIED", "Repost", "Threads",
           "UNREAD", "Where", "block_body", "end_banner", "fresh", "leaving", "plan", "publish", "put_banner",
           "read_reactions", "read_threads", "repost_of", "table_news"]

#: What the GitHub calls of a round may raise and leave the round standing: GitHub's refusal and the wire's failure,
#: never a mistake of this code's own (`github.pull_title` carries the rule that sorts the two).
_REFUSED = (GitHubError, *ABSORBED_EXCEPTIONS)


class Repost(NamedTuple):
    """One open finding of the old block, as the new block re-posts it."""

    #: The comment it replaces.
    old_id: int
    #: The inline comment as `post_inline_review` sends it: where it stands now, and the same text and marker.
    comment: dict


class Keep(NamedTuple):
    """The record's half of a move, handed in by the caller that holds the claim's connection (`handler._block_keep`).

    THE ORDER IS THIS MODULE'S AND THE WRITES ARE THE CALLER'S: the reading must be in the claim before the comment is
    deleted (spec R1), and only the code that issues the DELETE can put the two in that order."""

    #: Name the new block's comments in the record — before any old one is retired, so a row this round hung on an
    #: old comment is still there for `records.repost` to move.
    posted: Callable[[], None]
    #: `(old comment id, 👍, 👎, re-post id or None) -> kept?` — `records.retire_comment` and, for a re-post,
    #: `records.repost`. `False` keeps the comment on the page: a reading that did not reach the record is a reaction
    #: lost for good once the comment goes.
    retire: Callable[[int, Optional[int], Optional[int], Optional[int]], bool]


class BlockResult(NamedTuple):
    """Where the round's summary went."""

    #: The block that carries the summary now, or `None` when it is not in a block (`fell_back`).
    review_id: Optional[int]
    #: A new block was posted below an old one (B5).
    moved: bool
    #: A move was owed and the old block still stands — whole, or reduced to the pointer over what had to stay.
    kept_old: bool
    #: `None`, or why the summary is NOT in a block and goes into the issue comment as today: `"no_findings"` (B1),
    #: `"refused"` (GitHub refused or never answered the block's post or edit).
    fell_back: Optional[str]
    #: The old comments this round retired and deleted: the ones nothing should be asked about or told again.
    deleted: tuple = ()
    #: The round wrote nothing: the block is the review a command bought of this commit, and this is the commit's own
    #: (`comment.block_stands_down`, B9). Set by the caller that read the block (`handler._publish_in_block`) and never
    #: by `publish`, which this round does not reach; `review_id` is that block, which carries the commit's summary.
    stood_down: bool = False


class Threads(NamedTuple):
    """The pull request's inline comments as GitHub lists them now (`GET /pulls/{n}/comments`)."""

    #: Ours, by id: where each stands now (`line`, `side`, `start_line`, `subject_type`) and its text.
    rows: dict
    #: The comments a reply hangs under that is not ours: a thread somebody answered, which cannot be moved.
    replied: frozenset


class Plan(NamedTuple):
    """`publish`'s inputs, sorted from what the handler judged before the post."""

    #: This round's findings that are on no comment yet: what makes a later round move the block (B5).
    new_comments: list
    #: The old block's open findings, each as its re-post (`Repost`).
    open_comments: list
    #: The old block's comments whose lines changed this round (`Earlier.owed_line`).
    changed: list
    #: The old block's threads somebody replied to.
    replied: frozenset
    #: The old block's comments that are neither known open nor known closed: they stay where they are.
    unsure: frozenset
    #: Whether every earlier finding could be judged; `False` moves nothing out of the old block.
    earlier_judged: bool
    #: This round's new findings that stand on no line — in the table only (`table_news`). New all the same: they
    #: move the block too (B5).
    table_news: int = 0


def read_threads(target: ReviewTarget, *, token: str, bot_id: int, request=None, max_pages: int = 10) -> Threads:
    """Every inline comment of the pull request, as `Threads`. RAISES on a listing that is not whole
    (`comment._every_row`): a reply on a page nobody read would be a thread deleted from under it."""
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    owner, name = target.split()
    rows = _every_row(target, f"/repos/{owner}/{name}/pulls/{target.pr}/comments", token=token, request=request,
                      max_pages=max_pages, what="review comment listing")
    return Threads({row["id"]: row for row in rows if _written_by(row, bot_id)},
                   frozenset(row["in_reply_to_id"] for row in rows
                             if type(row.get("in_reply_to_id")) is int and not _written_by(row, bot_id)))


# --- which of an old block's comments may go ----------------------------------------------------------------------

#: Why one of an old block's comments stays where it is (`leaving`), one rule each, in the order they are asked.
#: Ruling 5: a person replied under it, and a thread cannot be moved.
REPLIED = "replied"
#: Its finding stands on only as a re-post, and no re-post on the new block is left to pair it with.
NO_REPOST = "no_repost"
#: R4: the new block's body links it, and a link must point at a comment that exists.
LINKED = "linked"
#: R1: its reactions could not be read, and a reaction given since the last reading would go with it.
UNREAD = "unread"
#: R1: it has a 👍 or a 👎 and nothing keeps the reading before it goes (`leaving`'s `kept`).
REACTED = "reacted"


class Leaving(NamedTuple):
    """An old block's comments, sorted by the move's rules (`leaving`)."""

    #: `{old comment: its re-post}`, one to one.
    paired: dict
    #: `{old comment: why it stays}` — `REPLIED`, `NO_REPOST`, `LINKED`, `UNREAD` or `REACTED` — in the order given.
    stay: dict
    #: The rest, in the order given: the comments every rule asked lets go.
    go: list


def leaving(old: list, *, reposts: list, listed: list, replied: "set | frozenset" = frozenset(),
            body: Optional[str] = None, readings: Optional[dict] = None, kept: bool = False) -> Leaving:
    """Which of an old block's comments `old` may go, and why each other one stays. THE ONE PLACE the move's rules
    are written: `_move` asks it, and so does the operator tool that takes away what a broken move left,
    so the two cannot come to disagree. It reads nothing and writes nothing.

    A FACT NOT IN YET IS `None`, AND ITS RULE IS NOT ASKED, so a caller asks again as each one arrives: the move pairs
    once the new block is listed, asks R4 once that block's body is written, and R1 once the readings are in.

    - `reposts`: `(old comment, marker)` for each comment whose finding stands on only as a re-post, in the order they
      are paired; a comment not named here goes without one, as a closed finding goes with its block. `listed`: the
      comments of the block the re-posts are on, as GitHub lists them. They pair ONE TO ONE by fingerprint marker,
      each side in its own order, so two old copies of one finding and one re-post let one go at most.
    - `replied`: the comments a person's reply hangs under (`Threads.replied`).
    - `body`: the body of the block the re-posts are on, as it stands now.
    - `readings`: `{old comment: reading}` (`read_reactions`: a reading, `GONE`, or `None` for a read that failed). A
      comment it does not name was not read. `GONE` is a comment somebody deleted first, and it goes: its DELETE
      answers 404, which is done. `kept` is whether the caller keeps each reading in the record before the DELETE
      (`Keep.retire`); without that, a comment with a 👍 or a 👎 stays, since its reaction would go with it."""
    pool: dict = {}
    for row in listed:
        marker = last_match(row.get("body") or "")
        if marker and type(row.get("id")) is int:
            pool.setdefault(marker, []).append(row["id"])
    paired: dict = {}
    for comment_id, marker in reposts:
        ids = pool.get(marker or "")
        if ids:
            paired[comment_id] = ids.pop(0)
    owed = {comment_id for comment_id, _marker in reposts}
    stay: dict = {}
    for comment_id in old:
        if comment_id in replied:
            stay[comment_id] = REPLIED
        elif comment_id in owed and comment_id not in paired:
            stay[comment_id] = NO_REPOST
        elif body is not None and _links(body, comment_id):
            stay[comment_id] = LINKED
        elif readings is not None:
            reading = readings.get(comment_id)
            if reading is None:
                stay[comment_id] = UNREAD
            elif reading is not GONE and not kept and (reading["up"] or reading["down"]):
                stay[comment_id] = REACTED
    return Leaving(paired, stay, [comment_id for comment_id in old if comment_id not in stay])


def repost_of(row: dict) -> Optional[dict]:
    """A listed comment of ours as the new block re-posts it — where GitHub anchors it NOW, with its own text — or
    `None` when it cannot be re-posted where it stands.

    `line` IS GITHUB'S ANSWER FOR THE CURRENT DIFF; `None` there is an outdated comment (`comment._stale`), and posting
    it at its `original_line` would put the finding on whatever that line holds now — or be refused, and a refusal
    takes the whole batch (`placement`'s header). A comment on a FILE has no line and is re-posted on its file."""
    body, path = row.get("body"), row.get("path")
    if not isinstance(body, str) or not body or not isinstance(path, str) or not path:
        return None
    if row.get("subject_type") == FILE_SUBJECT:
        return {"path": path, "subject_type": FILE_SUBJECT, "body": body}
    line = row.get("line")
    if type(line) is not int:
        return None
    where = {"path": path, "line": line, "side": row.get("side") or "RIGHT"}
    start = row.get("start_line")
    if type(start) is int and start < line:
        where.update(start_line=start, start_side=row.get("start_side") or where["side"])
    return {**where, "body": body}


def fresh(inline: list, restored: list, shown: "set | frozenset" = frozenset()) -> list:
    """This round's comments that carry a finding on no comment yet — what makes a later round move the block (B5).

    NOT ONE THAT ONLY RESTORES A BUTTON (`handler._inline_comments`' `restored`, the very dicts): an old finding's
    comment posted again on a fresh anchor. AND NOT ONE A PERSON DELETED (ruling 4): `_inline_comments` dedupes
    against the page, so a finding whose comment a maintainer removed comes back as if new; `shown` is the record's
    word that a comment of this pull request showed the fingerprint and no move took it
    (`records.comments_shown_on`), and such a comment is not posted again."""
    return [c for c in inline
            if not any(c is r for r in restored) and (last_match(c.get("body") or "") or "") not in shown]


def table_news(diagnostics: list, placed: "set | None", previous: "dict | None") -> int:
    """How many of this round's findings are NEW and stand on no line: not placed inline (`placed`, the positions
    `_inline_comments` answered) and not published by an earlier round — the summary's own "new"
    (`summary._seen_before` over `previous`, the same value the table is rendered with), so the tag a reader sees and
    the move that notifies cannot disagree. What the repository check refuted is not among `diagnostics` at all
    (`review._assemble`)."""
    seen = _seen_before(previous)
    return sum(1 for index, diag in enumerate(diagnostics or [])
               if index not in (placed or ()) and short_id(diag.get("message") or "") not in seen)


def plan(living: Optional[LivingBlock], threads: Optional[Threads], *, judged, carried: "list | None", inline: list,
         restored: list, shown: "set | frozenset" = frozenset(), table_news: int = 0) -> Plan:
    """Sort what the round judged (`judged`, `addressed.Judged`; `carried`, `handler._still_open`) and placed
    (`inline`, `restored`, `handler._inline_comments`) into `publish`'s inputs.

    NEW IS WHAT IS ON NO COMMENT YET. A restored suggestion button is an old finding's comment posted again on a fresh
    anchor, and it moves nothing (ruling 4): a move re-anchors every open finding anyway, so a restore waits for one —
    and stands in for its finding's re-post when that move comes, because its anchor is the fresh one.

    EACH OF THE OLD BLOCK'S COMMENTS IS ONE OF FOUR, and only the record's answer puts it in one: OPEN (shown on lines
    this head did not change and not turned down — `carried` — or found again, in a thread nobody resolved) and
    re-posted; CLOSED (its lines changed, a person resolved its thread, it was already told, or it stands and was
    turned down) and gone with the block; REPLIED and left where it is (ruling 5); or UNSURE — no row, no thread GitHub
    named, an anchor GitHub no longer holds — and left where it is too. "Not known to be open" is not "closed".

    `earlier_judged` IS FALSE when the judgement or the thread listing was not whole: nothing moves out then."""
    new = fresh(inline, restored, shown)
    if living is None:
        return Plan(new, [], [], frozenset(), frozenset(), True, table_news)
    ours = set(living.comment_ids)
    findings = {f.comment_id: f for f in (judged.findings if judged is not None else ())}
    opened = {row["comment_id"] for row in carried or ()} | {
        c for c, f in findings.items() if f.refound and f.thread_id is not None and not f.resolved}
    closed = {c for c, f in findings.items() if c not in opened and (
        f.resolved or f.told or f.owed_line or (f.standing and f.verdict == merged.UNCHANGED))}
    replied = frozenset(threads.replied & ours) if threads is not None else frozenset()
    unsure = {c for c in ours if c not in opened and c not in closed}
    restores: dict = {}
    for comment in restored:
        restores.setdefault(last_match(comment.get("body") or ""), comment)
    restores.pop(None, None)
    reposts = []
    for old in sorted(ours & opened - replied):
        row = threads.rows.get(old) if threads is not None else None
        comment = None
        if row is not None:
            comment = restores.get(last_match(row.get("body") or "") or "") or repost_of(row)
        if comment is None:
            unsure.add(old)
        else:
            reposts.append(Repost(old, comment))
    return Plan(new, reposts, sorted(c for c in ours if c in findings and findings[c].owed_line), replied,
                frozenset(unsure),
                judged is not None and judged.complete and carried is not None and threads is not None, table_news)


def publish(target: ReviewTarget, *, token: str, living: Optional[LivingBlock], summary_md: str, new_comments: list,
            open_comments: list, earlier_judged: bool, changed: list, replied: set, lang: str, keep: Keep,
            unsure: "set | frozenset" = frozenset(), table_news: int = 0, unplaced_md: Optional[str] = None,
            request=None) -> BlockResult:
    """Put the round's summary `summary_md` and its findings on the pull request as one block. RAISES NOTHING GitHub or
    the wire can cause: each refusal is a journal line and an answer (`BlockResult`).

    `living` is the block the page carries now (`comment.living_block`, read by the caller, whose raise the caller
    handles — "could not read" is not "no block"). `new_comments` are this round's findings on no comment yet, and
    `table_news` how many new ones stand on no line; `open_comments`, `changed`, `replied` and `unsure` are about
    `living`'s comments (`plan`). `unplaced_md` is the summary as it reads when `new_comments` are on no line — the
    body a move GitHub refuses rewrites the old block with — and `None` is `summary_md`."""
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    body = block_body(summary_md)
    if living is None:
        if not new_comments:
            return BlockResult(None, False, False, "no_findings")
        posted = _post(target, body, new_comments, token=token, request=request)
        return BlockResult(None, False, False, "refused") if posted is None else BlockResult(posted, False, False, None)
    if not new_comments and not table_news:
        return _edit(target, living, body, changed, token=token, request=request)
    return _move(target, living, body, new_comments, open_comments, earlier_judged=earlier_judged, changed=changed,
                 stay=set(unsure) & set(living.comment_ids), replied=set(replied) & set(living.comment_ids),
                 lang=lang, keep=keep, token=token,
                 unplaced=block_body(unplaced_md) if unplaced_md is not None else body, request=request)


def _post(target: ReviewTarget, body: str, comments: list, *, token: str, request) -> Optional[int]:
    """The block's `POST /reviews`, or `None` when GitHub refused it or its answer never came — all or nothing, so
    `None` is "no block of this round's on the page" as far as anything here can know."""
    try:
        posted = post_inline_review(target, token=token, commit_id=target.head_sha, comments=comments, body=body,
                                    request=request)
    except InlineReviewNotPosted as exc:
        print(f"diffox: {target.repo}#{target.pr}: the review block was not posted ({exc})", file=sys.stderr)
        return None
    if posted is None:
        print(f"diffox: {target.repo}#{target.pr}: the review block's post named no review", file=sys.stderr)
        return None
    return posted[0]


def _edit(target: ReviewTarget, living: LivingBlock, body: str, changed: list, *, token: str,
          request) -> BlockResult:
    """B4: the block is rewritten where it stands — no review posted, nobody notified — and a finding whose lines
    changed is folded as resolved. ONLY THE BLOCK'S OWN COMMENTS: an older block's are left as they are (B8)."""
    try:
        update_review_body(target, living.id, body, token=token, request=request)
    except _REFUSED as exc:
        print(f"diffox: {target.repo}#{target.pr}: review block {living.id} did not take this round's summary "
              f"({type(exc).__name__}: {exc}); it goes into the issue comment as before the switch", file=sys.stderr)
        return BlockResult(None, False, False, "refused")
    ours = set(living.comment_ids)
    _resolve(target, [c for c in changed if c in ours], token=token, request=request)
    return BlockResult(living.id, False, False, None)


def _resolve(target: ReviewTarget, comment_ids: list, *, token: str, request) -> None:
    """Minimize each comment as RESOLVED. Its node id is read from the comment itself: the record keeps database ids,
    and a node id is not derivable from one. A comment that cannot be read or folded is a journal line."""
    owner, name = target.split()
    for comment_id in comment_ids:
        try:
            _status, row = request("GET", f"/repos/{owner}/{name}/pulls/comments/{int(comment_id)}", token=token)
        except _REFUSED as exc:
            print(f"diffox: {target.repo}#{target.pr}: comment {comment_id} could not be read to fold it "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)
            continue
        node = row.get("node_id") if isinstance(row, dict) else None
        if isinstance(node, str) and node:
            minimize(target, node, token=token, classifier="RESOLVED", request=request)


def _move(target: ReviewTarget, living: LivingBlock, body: str, new_comments: list, open_comments: list, *,
          earlier_judged: bool, changed: list, stay: set, replied: set, lang: str, keep: Keep, token: str,
          unplaced: str, request) -> BlockResult:
    """B5: a new block at the bottom with every open finding re-posted, then the old one taken away. `stay` is what
    stays whatever is read (`plan`'s unsure); which of the rest may go is `leaving`'s, asked as each fact arrives."""
    ours = list(living.comment_ids)
    if not earlier_judged:
        stay = set(ours)
    # A THREAD A PERSON REPLIED TO IS NOT RE-POSTED (ruling 5): it stays, and `leaving` says so.
    reposts = [r for r in open_comments if r.old_id in set(ours) and r.old_id not in stay and r.old_id not in replied]
    batch = [*(r.comment for r in reposts), *new_comments]
    if not batch:
        # A NEW FINDING ONLY IN THE TABLE AND NOTHING TO CARRY: a block without an inline comment could never be
        # removed (B1), so the one that stands is edited and the new finding is in its table.
        print(f"diffox: {target.repo}#{target.pr}: a new finding with no line and nothing to re-post — review block "
              f"{living.id} is edited where it stands", file=sys.stderr)
        return _edit(target, living, body, changed, token=token, request=request)
    # THE RE-POSTS FIRST IN THE BATCH, so that if one of this round's new findings shares a marker with one of them
    # (`_inline_comments` places none such, and a twin is still possible) the listing pairs the re-post first.
    new_id = _post(target, body, batch, token=token, request=request)
    if new_id is None:
        # RULING 1: NOT A BLOCK WITHOUT COMMENTS, which could never be removed. B4 on the old block instead, and
        # nothing is deleted. ITS BODY IS NOT `body`: that summary was drawn for comments that never went up, and
        # it would row this round's new findings as links to lines no comment stands on, their text nowhere. It is
        # `unplaced` — the summary drawn with those findings on no line: a row each in the table, linked to the file
        # at the reviewed commit and not to a thread, and their text in the section under it.
        edited = _edit(target, living, unplaced, changed, token=token, request=request)
        return edited._replace(kept_old=True)
    # EVERY RULE BELOW IS `leaving`'s, asked again as each fact arrives; the reads and writes between are this move's.
    # A re-post the new block's listing does not show is not one, and the comment it would replace stays.
    listed = _listed(target, new_id, token=token, request=request)
    wanted = [(r.old_id, last_match(r.comment.get("body") or "")) for r in reposts]
    left = [c for c in ours if c not in stay]
    confirmed = leaving(left, reposts=wanted, listed=listed, replied=replied).paired
    final = _relink(body, confirmed)
    if final != body:
        try:
            update_review_body(target, new_id, final, token=token, request=request)
        except _REFUSED as exc:
            print(f"diffox: {target.repo}#{target.pr}: review block {new_id}'s links could not be pointed at the "
                  f"re-posts ({type(exc).__name__}: {exc})", file=sys.stderr)
            final = body
    # R4: A COMMENT THE BLOCK'S BODY STILL LINKS STAYS — a re-post whose link could not be pointed at it, and a 👎'd
    # comment the held line links as the way back (`summary._declined_line`), whose finding goes with the old block.
    sorted_out = leaving(left, reposts=wanted, listed=listed, replied=replied, body=final)
    linked = [c for c, why in sorted_out.stay.items() if why == LINKED]
    if linked:
        print(f"diffox: {target.repo}#{target.pr}: {len(linked)} comment(s) of review block {living.id} stay: the new "
              "block's body links them", file=sys.stderr)
    stay |= set(sorted_out.stay)
    keep.posted()
    go = sorted_out.go
    if not go:
        _point(target, living, lang, token=token, request=request)
        _once(target, new_id, body, final, confirmed, stay, token=token, request=request)
        return BlockResult(new_id, True, True, None)
    # R1: EVERY READING IS TAKEN BEFORE THE OLD BLOCK'S BODY IS WRITTEN — reads, and nothing on the page changes. A read
    # that failed twice is not a reading: the timer's last one may be an hour old, and a reaction given since would go
    # with the comment, so the comment stays where it is. NOTHING ASKS AGAIN LATER: it is under the pointer, which no
    # move reads (`living_block` skips a folded body). So its finding is left on the page ONCE, as this old comment with
    # its reactions: the re-post is taken back off the new block, and the new table links up to it, as it does a
    # thread somebody replied to (`_once`). Known HERE, before the write, so that the write is the pointer over it.
    readings = {old: read_reactions(target, old, token=token, request=request) for old in go}
    # R1 OVER WHAT EVERY OTHER RULE LET GO: whatever it keeps stays. `kept`: each reading reaches the record before its
    # comment goes (`keep.retire` below), so a 👍 or 👎 keeps none, and what it keeps is a read that failed.
    read = leaving(left, reposts=wanted, listed=listed, replied=replied, body=final, readings=readings, kept=True)
    unread = {old for old in go if old in read.stay}
    if unread:
        print(f"diffox: {target.repo}#{target.pr}: {len(unread)} comment(s) of review block {living.id} kept: their "
              "reactions could not be read", file=sys.stderr)
        stay |= unread
    # 🔴 THE OLD BLOCK'S BODY IS WRITTEN ONCE: the pointer over what has to stay, or "" when nothing does — emptied
    # while every comment still stands, the order GitHub accepts (`remove_review`). NEVER A SECOND WRITE: a body
    # already emptied takes no edit at all, "" or pointer, and
    # the second "" that `remove_review` used to send here is what left a move's findings on the page twice. Before any
    # record is retired, so that a block the App cannot write to is left whole with its record whole.
    emptied = not stay
    try:
        update_review_body(target, living.id, "" if emptied else _pointer(living, lang), token=token, request=request)
    except _REFUSED as exc:
        print(f"diffox: {target.repo}#{target.pr}: review block {living.id} could not be "
              + ("emptied" if emptied else "pointed at the new one")
              + f" ({type(exc).__name__}: {exc}); it stays whole beside {new_id}", file=sys.stderr)
        _once(target, new_id, body, final, confirmed, set(ours), token=token, request=request)
        return BlockResult(new_id, True, True, None)
    retired = []
    for old in go:
        if old in unread:
            continue
        # A 404: somebody deleted it first, nothing can ever be read from it again, and the record keeps what the
        # timer last wrote (`None` twice, `retire_comment`). Its delete answers 404 too, which is done.
        reading = readings[old]
        up, down = (None, None) if reading is GONE else (reading["up"], reading["down"])
        if keep.retire(old, up, down, confirmed.get(old)):
            retired.append(old)
    held = set(go) - unread - set(retired)
    if held:
        # A READING THE RECORD REFUSED KEEPS ITS COMMENT, and it is known only now, after the write. Over an emptied
        # body that comment stays under no pointer: GitHub refuses any edit of a body already emptied, so none is
        # asked for. `_once` still leaves its finding on the page once, linked from the new table.
        print(f"diffox: {target.repo}#{target.pr}: {len(held)} comment(s) of review block {living.id} kept: their "
              "reading did not reach the record"
              + ("; they stand under its emptied body, which GitHub refuses to write again, so no pointer is put over "
                 "them" if emptied else ""), file=sys.stderr)
        stay |= held
    if not stay:
        gone = remove_review(target, living.id, retired, token=token, request=request, emptied=True)
    else:
        for old in retired:
            try:
                delete_review_comment(target, old, token=token, request=request)
            except _REFUSED as exc:
                print(f"diffox: {target.repo}#{target.pr}: comment {old} of review block {living.id} could not be "
                      f"deleted ({type(exc).__name__}: {exc})", file=sys.stderr)
        gone = False
    _once(target, new_id, body, final, confirmed, stay, token=token, request=request)
    _resolve(target, [c for c in changed if c in stay], token=token, request=request)
    print(f"diffox: {target.repo}#{target.pr}: review block moved {living.id} → {new_id}: {len(confirmed)} re-posted, "
          f"{len(retired)} retired, {len(stay)} left under the old block"
          + ("" if stay or gone else ", and the old block did not go"), file=sys.stderr)
    return BlockResult(new_id, True, not gone, None, tuple(retired))


def read_reactions(target: ReviewTarget, comment_id: int, *, token: str, request):
    """The comment's reactions (`thumbs.read_finding_or_gone`: a reading, `GONE`, or `None`), asked ONCE MORE straight
    away when the first ask failed: a comment that stays for a failed read stays for good, and a transient refusal or
    timeout is the common reason for one. `thumbs._read` absorbs GitHub's refusals and not the wire's, so a read that
    timed out is caught here and is a failed read all the same. Reads, and writes nothing: what `leaving`'s
    `readings` hold."""
    for _attempt in range(2):
        try:
            reading = read_finding_or_gone(target.repo, comment_id, token=token, request=request)
        except ABSORBED_EXCEPTIONS:
            reading = None
        if reading is not None:
            return reading
    return None


def _once(target: ReviewTarget, new_id: int, body: str, final: str, confirmed: dict, stay: set, *, token: str,
          request) -> None:
    """Every finding on the page ONCE: an old comment that stays where it is — a read that failed, a reading the record
    refused, a link the new table kept, a block that could not be emptied — while its re-post went up on the new block,
    takes the re-post back off. The old one is the copy with the reactions and the replies.

    THE NEW TABLE IS POINTED BACK AT THE OLD COMMENT FIRST (R4), and only then is the re-post deleted: a refused body
    leaves both copies standing, each link pointing at one that exists, and never a link to a comment that is gone.
    The re-post is our own comment, seconds old, and nothing has been recorded against it alone (`keep.posted` hung
    this round's rows by fingerprint, and the handler names them again after the round)."""
    doubled = {old: new for old, new in confirmed.items() if old in stay}
    if not doubled:
        return
    wanted = _relink(body, {old: new for old, new in confirmed.items() if old not in doubled})
    if wanted != final:
        try:
            update_review_body(target, new_id, wanted, token=token, request=request)
        except _REFUSED as exc:
            print(f"diffox: {target.repo}#{target.pr}: review block {new_id}'s links could not be pointed back at the "
                  f"{len(doubled)} comment(s) that stay ({type(exc).__name__}: {exc}); their findings are on the page "
                  "twice", file=sys.stderr)
            return
    for new in doubled.values():
        try:
            delete_review_comment(target, new, token=token, request=request)
        except _REFUSED as exc:
            print(f"diffox: {target.repo}#{target.pr}: the re-post {new} of a comment that stays could not be taken "
                  f"back ({type(exc).__name__}: {exc}); its finding is on the page twice", file=sys.stderr)


def _listed(target: ReviewTarget, new_id: int, *, token: str, request) -> list:
    """The new block's comments as its own listing shows them — what `leaving` pairs the re-posts with. `[]` when the
    listing could not be read: nothing is confirmed, and nothing is removed for it."""
    try:
        return _every_row(target, f"{_reviews_path(target)}/{int(new_id)}/comments", token=token, request=request,
                          max_pages=10, what=f"comment listing of review {new_id}")
    except (*_REFUSED, CommentListingTruncated) as exc:
        print(f"diffox: {target.repo}#{target.pr}: review block {new_id}'s comments could not be read back "
              f"({type(exc).__name__}: {exc}); no re-post is confirmed", file=sys.stderr)
        return []


def _link(comment_id: int) -> "re.Pattern":
    """A link to one comment's thread in a body (`summary._discussion_url`, as the table and the held line draw it).
    Not followed by a digit, so comment 12 is never read inside comment 123."""
    return re.compile(rf"#discussion_r{int(comment_id)}(?!\d)")


def _links(body: str, comment_id: int) -> bool:
    return _link(comment_id).search(body) is not None


def _relink(body: str, confirmed: dict) -> str:
    """`body` with every link to a re-posted comment pointing at its re-post (R4)."""
    for old, new in confirmed.items():
        body = _link(old).sub(f"#discussion_r{int(new)}", body)
    return body


def _pointer(living: LivingBlock, lang: str) -> str:
    """What an old block that cannot go is reduced to: the pointer line, under the markers a folded summary keeps
    (`summary.superseded_body`'s head). `SUPERSEDED_MARKER` is what `living_block` skips it by; `MARKER` and the stamps
    say it is ours and which commit it was."""
    return (MARKER + sha_marker(living.sha) + upgrade_marker(living.upgrade) + SUPERSEDED_MARKER + "\n"
            + pointer_body(lang))


def _point(target: ReviewTarget, living: LivingBlock, lang: str, *, token: str, request) -> None:
    """The pointer onto the old block, best effort: a refusal leaves it as it was, and says so."""
    try:
        update_review_body(target, living.id, _pointer(living, lang), token=token, request=request)
    except _REFUSED as exc:
        print(f"diffox: {target.repo}#{target.pr}: review block {living.id} could not be pointed at the new one "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)


# --- the banner (B3, B6, B7) ---------------------------------------------------------------------------------------

class Where(NamedTuple):
    """The summary a banner stands over: the pull request's review block (`review`), or — until it has one — the
    summary issue comment earlier rounds with no findings wrote into (B1: B3, B6 and B7 apply to it as to a block)."""

    #: The review's number, or the issue comment's id.
    id: int
    review: bool
    #: The commit the summary was stamped with when the listing that found it was read, or `None` when nothing was
    #: read yet — an issue comment is found by its id. The caller's hint and no more: `put_banner` and `end_banner`
    #: read the stamp again from the body they write over.
    sha: Optional[str] = None
    #: Which review of that commit the summary is (`LivingBlock.upgrade`), by the same listing and as much a hint.
    upgrade: Optional[str] = None


def _path(target: ReviewTarget, where: Where) -> str:
    owner, name = target.split()
    return (f"{_reviews_path(target)}/{int(where.id)}" if where.review
            else f"/repos/{owner}/{name}/issues/comments/{int(where.id)}")


def _body_now(target: ReviewTarget, where: Where, *, token: str, request) -> str:
    """The body `where` carries NOW, read straight before it is written: the banner goes over what is there, and the
    read back from the listing that found it may be a round old. RAISES what the read raised."""
    _status, row = request("GET", _path(target, where), token=token)
    body = row.get("body") if isinstance(row, dict) else None
    if not isinstance(body, str):
        raise GitHubError(f"{target.repo}#{target.pr}: {_path(target, where)} answered no body")
    return body


def _write(target: ReviewTarget, where: Where, body: str, *, token: str, request) -> None:
    if where.review:
        update_review_body(target, where.id, body, token=token, request=request)
    else:
        edit_comment(target, where.id, body, token=token, request=request)


def _which(where: Where) -> str:
    return f"review block {where.id}" if where.review else f"summary comment {where.id}"


def put_banner(target: ReviewTarget, where: Where, banner_for: Callable[[str], Optional[str]], *, token: str,
               request=None) -> bool:
    """Write `banner_for(sha)` over the summary `where` holds — `sha` the commit that summary is for, read from its own
    stamp — in place of any banner already there. `True` when the banner stands; `False`, and a journal line, when it
    does not, and the caller then says it as it did before the switch. RAISES NOTHING GitHub or the wire can cause.

    THE OLD BANNER GOES, NEVER UNDER THE NEW ONE (ruling 2): a later round's banner replaces a pause banner or a failure
    banner, and a second push's round the first round's. `banner_for` answering `None` is the caller's "no banner for
    this summary" — a commit it cannot speak of — and nothing is written. A SUMMARY WITH NO STAMP IS NOT WRITTEN OVER:
    every banner names the commit the findings under it are for, and a stamp that is not there names none."""
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    try:
        body = _body_now(target, where, token=token, request=request)
    except _REFUSED as exc:
        print(f"diffox: {target.repo}#{target.pr}: {_which(where)} could not be read for its banner "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        return False
    summary_md = strip_banner(body)
    sha = head_sha_of(summary_md)
    text = banner_for(sha) if sha else None
    if not text:
        print(f"diffox: {target.repo}#{target.pr}: no banner over {_which(where)} — "
              + ("its summary carries no commit stamp" if not sha else f"none fits a summary of {sha[:12]}"),
              file=sys.stderr)
        return False
    wanted = block_body(summary_md, banner=text)
    if wanted == body:
        return True
    try:
        _write(target, where, wanted, token=token, request=request)
    except _REFUSED as exc:
        print(f"diffox: {target.repo}#{target.pr}: {_which(where)} did not take its banner "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        return False
    return True


def end_banner(target: ReviewTarget, where: Where, *, ending: Optional[str], lang: Optional[str], token: str,
               request=None) -> bool:
    """B7: the REVIEWING banner over the summary `where` holds, replaced by `ending`'s (`summary.banner_failed`:
    `failed`, `gave_up`) or, with `ending` of `None`, taken down. `True` when a banner was written or taken down.

    ONLY THE REVIEWING BANNER (`summary.is_reviewing`). It is the one that says a round is running, so it is the one
    that must not outlive the round; a pause banner and a failure banner already say how something ended, and an ending
    that did not put them there leaves them for the next round to replace. A body with no banner is not written.

    RAISES NOTHING GitHub or the wire can cause: an ending runs where a second failure must not replace the first."""
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415

    try:
        body = _body_now(target, where, token=token, request=request)
    except _REFUSED as exc:
        print(f"diffox: {target.repo}#{target.pr}: {_which(where)} could not be read to take its banner down "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        return False
    if not is_reviewing(banner_of(body)):
        return False
    summary_md = strip_banner(body)
    sha = head_sha_of(summary_md)
    # A SUMMARY WITH NO STAMP CANNOT CARRY AN ENDING'S BANNER (`banner_failed` names the commit the findings are still
    # for), and its reviewing banner still comes down: no banner says less, and nothing false.
    wanted = block_body(summary_md,
                        banner=banner_failed(sha, ending, lang) if ending and sha else None)
    try:
        _write(target, where, wanted, token=token, request=request)
    except _REFUSED as exc:
        print(f"diffox: {target.repo}#{target.pr}: {_which(where)} still says a review is running "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        return False
    print(f"diffox: {target.repo}#{target.pr}: the reviewing banner over {_which(where)} is "
          + (f"replaced by the {ending} one" if ending and sha else "taken down"), file=sys.stderr)
    return True
