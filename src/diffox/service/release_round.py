"""A review round that is a release, what the release brings, and what the round does about it.

A RELEASE IS THE DIARY'S OWN WORD FOR IT: a pull request whose head is the repository's diary branch and whose base is
another branch, from inside the repository (`diary.is_release`, over the branches `diary_store` stored). Its diff is
code its own pull requests already brought to the diary branch, and whichever of those was reviewed was paid for then.

WHAT IT BRINGS is every change the diary recorded on the diary branch after the last release pull request merged: the
pull requests, each with its diary sentence and whether a review of it completed, and a count of the direct commits,
which no review read. A TAG NEVER MOVES THAT CUTOFF: a tag names a commit and says nothing about which commits came
with it, so a repository that only tags has no cutoff here at all.

UNKNOWN IS TODAY'S BEHAVIOUR. `of` answers `None`, and `decide` then charges, for a round it cannot place: no repository
id, head or base; a head whose repository the payload does not name; no stored branches; no release pull request merged
yet; a head the diary has not recorded on the diary branch yet. The cutoff matters most: a repository's first ninety
days arrive as one backfill (`diary.BACKFILL_DAYS`), and with nothing to bound them all of it would read as brought. The
head matters next: a release opened the minute its last pull request merged would otherwise be judged without it.

`reviewed` is keyed by `(repository_id, pr)`, where the diary's own `changes.review_id` came from `latest_review_id`,
keyed by `(installation_id, repo, pr)`: a rename changes the name that key reads and a reinstall its installation, the
repository id changes with neither, and a completed review this key cannot match (a row with no `repository_id`, which
the handler stamps only from a delivery that named one) reads as not reviewed, which errs toward charge.

Nothing here writes, commits or calls GitHub of its own: `placed`, `of` and `reviewed_at` read on the caller's connection,
`decide` is a function of what it is given, the caller's two questions included, and `listed` — what the release page
lists — of the `Brought` alone.

WHY A ROUND DECIDED AS IT DID IS A WORD OF `WHY`, kept on the review's row (`records.record_release_why`) so that how
far the gate reaches can be counted from the rows alone, at no cost: a gate that never fires is told apart from one the
diary has not caught up with, and both from one GitHub did not answer.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, NamedTuple, Optional

from diffox.comment.change_line import type_of_code_kind
from diffox.service import diary, diary_store
from diffox.service.identity import ReviewTarget

SKIP = "skip"
FREE = "free"
CHARGE = "charge"

# WHY A RELEASE ROUND DECIDED AS IT DID. The round asks in one order — whether the diary can place the release, whether
# it brings a pull request, whether its repository is on the redrawn page (`handler._release_round`), then `decide`'s
# own — and the first answer that charges it is the one written. A round that is no release has no reason: it is the
# common case, and its row says nothing of releases.
#: The diary's rows could not be read, so whether the round is a release is not known (the handler's own reading).
DIARY_UNREADABLE = "diary_unreadable"
#: No release pull request merged yet, or the head this round reviews not yet recorded (`of` is `None`).
DIARY_NOT_READY = "diary_not_ready"
#: Nothing came after the cutoff: the diary recorded the head this round reviews before the last release merged.
NOTHING_BROUGHT = "nothing_brought"
#: A repository outside the redrawn page, whose summary has no list to draw (the handler's own reading).
OUTSIDE_PAGE = "outside_page"
#: Somebody asked (a mention or a ticked box): a round asked for runs and is charged, whatever it brings.
ASKED = "asked"
#: A commit pushed straight to the diary branch came with the release, and nobody's review read it. Alone, it answers
#: whether the release brings a pull request (none, so the page lists nothing); beside pull requests, it is `decide`'s.
DIRECT_COMMITS = "direct_commits"
#: A brought pull request no review of which ran to its end.
UNREVIEWED_PULL = "unreviewed_pull"
#: A brought pull request pushed after its last review: GitHub names a head no review of it read.
FINAL_HEAD_UNREVIEWED = "final_head_unreviewed"
#: The release's own commits are not the brought pull requests' (`covered`), as GitHub lists them.
NOT_COVERED = "not_covered"
#: A question GitHub had to answer raised (`decide` passes it on; the handler charges the round as any).
GITHUB_UNREADABLE = "github_unreadable"
#: Every word a release round's row may say, each once; `SKIP` and `FREE` are their own reasons.
WHY = (DIARY_UNREADABLE, DIARY_NOT_READY, NOTHING_BROUGHT, OUTSIDE_PAGE, ASKED, DIRECT_COMMITS, UNREVIEWED_PULL,
       FINAL_HEAD_UNREVIEWED, NOT_COVERED, GITHUB_UNREADABLE, SKIP, FREE)


@dataclass(frozen=True)
class BroughtPull:
    """One pull request a release brings: its number, the commit the diary recorded it at (`changes.sha`), the diary's
    `change_kind` and sentence (`None` until the summary job wrote one) with the sentence's language, its title, and
    whether a review of it ran to the end."""

    number: int
    sha: str
    kind: Optional[str]
    summary: Optional[str]
    summary_lang: Optional[str]
    title: Optional[str]
    reviewed: bool


@dataclass(frozen=True)
class Brought:
    """What a release brings, oldest first, and how many direct commits came with it."""

    pulls: tuple[BroughtPull, ...]
    direct_commits: int


#: When the last release pull request merged: its merge is what decides whether a commit came with it (`releases` in
#: schema.sql). A tag-only marker has neither a pull request nor a merge time, and is never the cutoff.
_CUTOFF = ("SELECT max(merged_at) FROM releases "
           "WHERE repository_id = %(r)s AND pr_number IS NOT NULL AND merged_at IS NOT NULL")

#: The head this round reviews, recorded on the diary branch of this repository: until it is, the newest of what the
#: release brings may be missing below. A fork shares its commits' shas, so the repository is part of the question.
_HEAD_RECORDED = "SELECT EXISTS (SELECT 1 FROM changes WHERE repository_id = %(r)s AND sha = %(sha)s AND branch = %(b)s)"

#: A review of one pull request whose summary is ON THE PULL REQUEST at one head (`reviewed_at`), keyed as `reviewed`
#: is below: by the repository id and the pull request's number, so a rename or a reinstall between the two is still the
#: same pull request. `{published}` is `records._PUBLISHED`, the one definition of a review the pull request shows:
#: completed, its summary named and marked posted, and an ending that publishes. It is filled in where the query runs
#: because `records` imports this module. `completed` alone also counted `abandoned` and `already_paid`, which publish
#: nothing, and a run whose summary never reached GitHub: code nobody was shown a review of.
_REVIEWED_AT = ("SELECT EXISTS (SELECT 1 FROM reviews WHERE repository_id = %(r)s AND pr = %(pr)s "
                "AND head_sha = %(sha)s AND {published})")

#: Both states count: a final change, and a pending commit the diary has not yet given to a pull request or kept as one.
#: `reviewed` asks what `_REVIEWED_AT` asks, at any head: `{published}` likewise, its names `r`'s, the nearest scope.
_SINCE = (
    "SELECT c.kind, c.pr_number, c.sha, c.change_kind, c.summary, c.summary_lang, c.title, "
    "       EXISTS (SELECT 1 FROM reviews r WHERE r.repository_id = c.repository_id AND r.pr = c.pr_number "
    "               AND {published}) "
    "FROM changes c "
    "WHERE c.repository_id = %(r)s AND c.branch = %(b)s AND c.occurred_at > %(at)s "
    "ORDER BY c.occurred_at, c.change_id"
)


def _published(sql: str) -> str:
    """`sql` with `records._PUBLISHED` in its `{published}` slot. Imported here, at call time, because `records`
    imports this module at its top."""
    from diffox.service import records  # noqa: PLC0415 - records imports this module

    return sql.format(published=records._PUBLISHED)


def _diary_of(conn, target: ReviewTarget) -> Optional[str]:
    """The diary branch, when `target` is a release by the diary's predicate over its stored branches; else `None`.

    `cross_repository` must be exactly `False`: `None` is a head whose repository the payload does not name (a deleted
    fork's `head.repo` is `null`), which the front door reads as another repository's too (`webhook.route_of`).
    """
    if (target.repository_id is None or target.base_ref is None or target.head_ref is None
            or target.head_sha is None):
        return None
    branches = diary_store.stored_branches(conn, target.repository_id)
    if branches is None:
        return None
    if not diary.is_release(base_ref=target.base_ref, head_ref=target.head_ref,
                            cross_repository=target.cross_repository is not False, diary=branches.diary):
        return None
    return branches.diary


def placed(conn, target: ReviewTarget) -> "tuple[bool, Optional[Brought]]":
    """Whether `target` is a release, and what it brings: `(False, None)` for a round that is no release, `(True, None)`
    for a release the diary cannot place yet (no release pull request merged, the head not recorded), and `(True,
    Brought)` otherwise. ONE CALL FOR BOTH ANSWERS, so the stored branches are read once: the handler's journal tells a
    release the diary cannot place from a round that is none, and `of` alone cannot."""
    branch = _diary_of(conn, target)
    return (False, None) if branch is None else (True, _brought(conn, target, branch))


def of(conn, target: ReviewTarget) -> Optional[Brought]:
    """What the release `target` names brings, or `None` when the round is not a release or cannot be placed as one."""
    return placed(conn, target)[1]


def _brought(conn, target: ReviewTarget, branch: str) -> Optional[Brought]:
    where = {"r": target.repository_id, "b": branch, "sha": target.head_sha}
    cutoff = conn.execute(_CUTOFF, where).fetchone()[0]
    if cutoff is None:
        return None
    if not conn.execute(_HEAD_RECORDED, where).fetchone()[0]:
        return None
    rows = conn.execute(_published(_SINCE), {**where, "at": cutoff}).fetchall()
    return Brought(
        pulls=tuple(BroughtPull(number=row[1], sha=row[2], kind=row[3], summary=row[4], summary_lang=row[5],
                                title=row[6], reviewed=row[7]) for row in rows if row[0] == "pr"),
        direct_commits=sum(1 for row in rows if row[0] == "commit"),
    )


def reviewed_at(conn, target: ReviewTarget, number: int, sha: str) -> bool:
    """Whether a review of pull request `number` of `target`'s repository ran at `sha` and is on the pull request — what
    `decide`'s `final_head_reviewed` asks of the rows, once the caller has read from GitHub which head that is. No
    repository id or no head is `False`: a review this key cannot match reads as not reviewed, which errs toward charge."""
    if target.repository_id is None or not sha:
        return False
    return conn.execute(_published(_REVIEWED_AT),
                        {"r": target.repository_id, "pr": number, "sha": sha}).fetchone()[0] is True


class Decided(NamedTuple):
    """What `decide` answers: what the round does (`SKIP`, `FREE` or `CHARGE`), and why (a word of `WHY`)."""

    decision: str
    why: str


def unlisted(brought: Brought) -> Optional[str]:
    """Why a release the diary placed lists nothing — it brings no pull request, so no review read any of it and the
    round is today's, its change line included: `DIRECT_COMMITS` for direct commits alone, `NOTHING_BROUGHT` for nothing
    since the cutoff — or `None` for a release that lists what it brings."""
    if brought.pulls:
        return None
    return DIRECT_COMMITS if brought.direct_commits else NOTHING_BROUGHT


def decide(brought: Optional[Brought], *, asked_for: bool, final_head_reviewed: Callable[[int], bool],
           covered: Callable[[Brought], bool]) -> Decided:
    """`SKIP` (not reviewed again), `FREE` (reviewed, not charged) or `CHARGE` (reviewed and charged, as today), and
    why (`Decided`).

    EVERY BROUGHT PULL REQUEST IS ASKED ABOUT AT ITS FINAL HEAD (`final_head_reviewed(number)`), in the release's order:
    a push after its last review — one the automatic pause held, say — is code nobody read, and the rule is that a
    release with an unreviewed pull request or commit inside it is reviewed as today. ONE PULL REQUEST, REVIEWED THERE,
    IS SKIPPED: the release is the code that review read. SEVERAL ARE REVIEWED TOGETHER WITHOUT A CHARGE: how they meet
    is new, their code is not. BOTH ALSO NEED `covered(brought)`: every commit of the release pull request is a commit
    of one of the brought pull requests, or one of their `sha`s, which the cutoff cannot know by itself (one diary
    branch released into two bases has one cutoff for both). Everything else is charged: an unreviewed pull request or a
    direct commit is code nobody paid to have read, and an unplaced release or one that brings no pull request is
    today's behaviour (`unlisted`).

    CHEAP FIRST, AND EACH QUESTION ONLY WHEN THE ANSWER TURNS ON IT, because each may be a GitHub read: the final heads
    once every pull request is known reviewed and no direct commit came with them, no further than the first no review
    read, and `covered` last, where the answer would otherwise be `SKIP` or `FREE`. An exception from either reaches the
    caller. A ROUND SOMEBODY ASKED FOR (`asked_for`: a mention or a ticked box) RUNS AND IS CHARGED, whatever it brings.
    """
    if brought is None:
        return Decided(CHARGE, DIARY_NOT_READY)
    why = unlisted(brought)
    if why is not None:
        return Decided(CHARGE, why)
    if asked_for:
        return Decided(CHARGE, ASKED)
    if brought.direct_commits:
        return Decided(CHARGE, DIRECT_COMMITS)
    if not all(pull.reviewed for pull in brought.pulls):
        return Decided(CHARGE, UNREVIEWED_PULL)
    if not all(final_head_reviewed(pull.number) for pull in brought.pulls):
        return Decided(CHARGE, FINAL_HEAD_UNREVIEWED)
    if not covered(brought):
        return Decided(CHARGE, NOT_COVERED)
    return Decided(SKIP, SKIP) if len(brought.pulls) == 1 else Decided(FREE, FREE)


#: The most pull requests a release page lists; `listed` counts the rest.
LISTED = 12


def listed(brought: Brought, *, lang: str) -> dict:
    """What a release page lists (`report["release"]`): `{"pulls": [{"number", "type", "text"}], "more": int}`, the first
    `LISTED` in `brought`'s order and a count of the rest.

    `type` is the line's type-word key for the diary's kind (`change_line.type_of_code_kind`), `None` where the kind has no
    word. `text` is the diary's sentence when it is in `lang`, the page's language, and the pull request's title
    otherwise — never a sentence in another language, and nothing a model is asked for (`""` when the diary has neither).
    """
    shown = brought.pulls[:LISTED]
    return {"pulls": [{"number": pull.number, "type": type_of_code_kind(pull.kind),
                       "text": (pull.summary if pull.summary and pull.summary_lang == lang else pull.title) or ""}
                      for pull in shown],
            "more": len(brought.pulls) - len(shown)}
