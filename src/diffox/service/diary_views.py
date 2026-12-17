"""The repo diary's reads: every query the diary pages make, each scoped to the repositories the viewer reaches.

THE SCOPE IS THE ONLY DOOR. Every query below carries `installation_id = %s AND repository_id = ANY(%s)` with a
`Scope`'s ids, so a hidden repository's titles, authors, paths, releases and review findings reach no figure, list,
count or page (spec section 6.1). A `Scope` is built from a visible list that was READ (`diary_access.Visible`); when that
read failed the caller never gets here: it shows the retry state and calls nothing in this module.

AN UNKNOWN NAME AND AN INVISIBLE ONE ARE THE SAME ANSWER. `scope_of` widens both to every visible repository and sets
`dropped`, and the scope never holds the asked text, so nothing downstream can echo it or learn that the repository exists.

What a page reads is a `diary_analysis.Row`, made here and nowhere else; the figures are computed over rows by
`diary_analysis`. A review figure counts what the pull request SHOWED (`records.SHOWN_ON_PR`), never what the engine
published: a finding kept off the pull request afterwards is in neither number a customer sees.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple, Optional

from diffox.comment.badges import BLOCKING
from diffox.service import diary_analysis, posted, records
from diffox.service.diary_access import Repo, Visible
from diffox.service.diary_analysis import Period, ReviewFacts, Row, Share, Week

READ_MOST = 5000  # rows one page reads in a call; a page that hit it says so

_BACKFILL_STATES_AT_WORK = ("queued", "running")

_COLUMNS = (
    "c.repository_id, c.sha, c.kind, c.pr_number, c.title, c.summary, c.author_login, c.author_name, "
    "c.author_is_bot, c.occurred_at, c.utc_offset, c.files_changed, c.additions, c.deletions, c.paths, c.areas, "
    "c.change_kind, c.review_id"
)


# --- scope --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Scope:
    """What a page may read. `repos` is every repository the viewer reaches (the select's options, sorted by name);
    `one` is the one a valid `?repo=` named; `dropped` says the ask named something that is not among them, which looks
    the same for a repository that exists and one that does not. The reads cover `one` when it is set and `repos`
    otherwise: `covered`, `ids` and `names` are that set."""

    repos: tuple
    one: Optional[Repo]
    dropped: bool

    @property
    def covered(self) -> tuple:
        return self.repos if self.one is None else (self.one,)

    @property
    def ids(self) -> tuple:
        return tuple(r.id for r in self.covered)

    @property
    def names(self) -> tuple:
        return tuple(r.full_name for r in self.covered)


def scope_of(visible: Visible, asked: str) -> Scope:
    """The scope for a `?repo=` value over a list that was READ. An empty ask is every repository; a name among the
    visible ones (GitHub's names are case-insensitive) is that one; anything else is every repository, `dropped`."""
    text = (asked or "").strip()
    if not text:
        return Scope(visible.repos, None, False)
    for repo in visible.repos:
        if repo.full_name.casefold() == text.casefold():
            return Scope(visible.repos, repo, False)
    return Scope(visible.repos, None, True)


# --- rows ---------------------------------------------------------------------------------------------------------


def _rows(conn, raw: list, scope: Scope) -> list:
    """`Row`s of fetched `changes` tuples (in `_COLUMNS` order): the repository's CURRENT name from the scope, and how
    many findings each row's review showed on its pull request (`None` where the row has no review).

    COUNTED ONE PER COMMENT, as İncelemeler counts a review's findings and its page lists them (`posted.by_review`):
    a re-review that found a finding again hangs its row on the standing comment, and a
    count of rows counted that comment twice, so a change said more findings than its review page lists."""
    names = {r.id: r.full_name for r in scope.repos}
    shown = {rid: found.shown for rid, found in
             posted.by_review(conn, sorted({t[17] for t in raw if t[17] is not None})).items()}
    return [
        Row(
            repository_id=t[0], repo=names[t[0]], sha=t[1], kind=t[2], pr_number=t[3], title=t[4], summary=t[5],
            author_login=t[6], author_name=t[7], author_is_bot=t[8], occurred_at=t[9], utc_offset=t[10],
            files_changed=t[11], additions=t[12], deletions=t[13],
            paths=None if t[14] is None else tuple(t[14]), areas=None if t[15] is None else tuple(t[15]),
            change_kind=t[16], review_id=t[17], posted=None if t[17] is None else shown[str(t[17])],
        )
        for t in raw
    ]


def read_rows(conn, installation_id: int, scope: Scope, *, since: datetime, until: datetime,
              most: int = READ_MOST) -> tuple:
    """`(rows, cut)`: the final changes in scope with `since <= occurred_at < until`, newest first. `cut` says there were
    more than `most` and the oldest were left out. A pending commit is not a change yet and is never read."""
    if not scope.ids:
        return [], False
    raw = conn.execute(
        f"SELECT {_COLUMNS} FROM changes c WHERE c.installation_id = %s AND c.repository_id = ANY(%s) "
        "AND c.state = 'final' AND c.occurred_at >= %s AND c.occurred_at < %s "
        "ORDER BY c.occurred_at DESC, c.change_id DESC LIMIT %s",
        (installation_id, list(scope.ids), since, until, most + 1),
    ).fetchall()
    return _rows(conn, raw[:most], scope), len(raw) > most


def read_change(conn, installation_id: int, scope: Scope, sha: str) -> Optional[Row]:
    """The newest final change with this exact sha among the repositories the scope covers, else `None`."""
    if not scope.ids:
        return None
    raw = conn.execute(
        f"SELECT {_COLUMNS} FROM changes c WHERE c.installation_id = %s AND c.repository_id = ANY(%s) "
        "AND c.state = 'final' AND c.sha = %s ORDER BY c.occurred_at DESC, c.change_id DESC LIMIT 1",
        (installation_id, list(scope.ids), sha),
    ).fetchall()
    return _rows(conn, raw, scope)[0] if raw else None


# --- releases -----------------------------------------------------------------------------------------------------


class Release(NamedTuple):
    repository_id: int
    sha: str
    tag: Optional[str]
    pr_number: Optional[int]
    released_at: datetime


def read_releases(conn, installation_id: int, scope: Scope, *, since: datetime, until: datetime) -> list:
    """The release markers in scope with `since <= released_at < until`, newest first."""
    if not scope.ids:
        return []
    return [
        Release(*t) for t in conn.execute(
            "SELECT repository_id, sha, tag, pr_number, released_at FROM releases "
            "WHERE installation_id = %s AND repository_id = ANY(%s) AND released_at >= %s AND released_at < %s "
            "ORDER BY released_at DESC, release_id DESC",
            (installation_id, list(scope.ids), since, until),
        ).fetchall()
    ]


def release_of(conn, installation_id: int, row: Row) -> Optional[Release]:
    """The first release of the row's repository at or after the row's time: the one that carried it out, if any.
    The row came from a scope, so its repository is one the viewer reaches."""
    got = conn.execute(
        "SELECT repository_id, sha, tag, pr_number, released_at FROM releases "
        "WHERE installation_id = %s AND repository_id = %s AND released_at >= %s "
        "ORDER BY released_at, release_id LIMIT 1",
        (installation_id, row.repository_id, row.occurred_at),
    ).fetchone()
    return None if got is None else Release(*got)


# --- review facts -------------------------------------------------------------------------------------------------


def _reviewed(conn, installation_id: int, scope: Scope, period: Period) -> list:
    """The NON-AUTOMATIC final changes of the period in scope that have a review. `diary_analysis.automatic` is the one
    test for it, so a row not yet classified is judged by the rule its classification comes from."""
    if not scope.ids:
        return []
    raw = conn.execute(
        f"SELECT {_COLUMNS} FROM changes c WHERE c.installation_id = %s AND c.repository_id = ANY(%s) "
        "AND c.state = 'final' AND c.review_id IS NOT NULL AND c.occurred_at >= %s AND c.occurred_at < %s "
        "ORDER BY c.occurred_at DESC, c.change_id DESC",
        (installation_id, list(scope.ids), period.start, period.end),
    ).fetchall()
    return [r for r in _rows(conn, raw, scope) if not diary_analysis.automatic(r)]


def _verdicts(conn, installation_id: int, review_ids: list) -> dict:
    """`{review_id: (addressed, judged, critical)}` over the findings SHOWN on the pull request. `addressed` and `judged`
    are `posted.changed_before_merge`'s two counts, limited to these reviews. `critical` is a shown finding under the
    blocking word whose line the merge left alone."""
    if not review_ids:
        return {}
    return {
        str(rid): (int(addressed), int(judged), int(critical))
        for rid, addressed, judged, critical in conn.execute(
            "SELECT f.review_id, count(*) FILTER (WHERE f.at_merge = 'changed'), "
            "       count(*) FILTER (WHERE f.at_merge IN ('changed', 'unchanged')), "
            f"       count(*) FILTER (WHERE {records.SEVERITY_WHERE[BLOCKING]} AND f.at_merge = 'unchanged') "
            "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
            f"WHERE r.installation_id = %s AND f.review_id = ANY(%s) AND {records.SHOWN_ON_PR} "
            "GROUP BY f.review_id",
            (installation_id, review_ids),
        ).fetchall()
    }


def _counted(rows: list, verdicts: dict) -> tuple:
    """`(addressed, judged)` over the rows' reviews, each review once."""
    seen = {r.review_id for r in rows}
    got = [verdicts.get(str(rid), (0, 0, 0)) for rid in seen]
    return sum(g[0] for g in got), sum(g[1] for g in got)


def review_facts(conn, installation_id: int, scope: Scope, *, cur: Period, prev: Optional[Period],
                 counted: Optional[Scope] = None) -> ReviewFacts:
    """What the reviews of the period's non-automatic changes in scope say, as the pull requests showed it.

    `*_prev` are `None` when `prev` is: a previous period the diary does not fully hold has no number, not a zero.

    `counted` is the scope the SHARES are over (`read_basis`: the repositories whose history is read, a subset of `scope`).
    The critical findings compare nothing and stay every change in `scope`; `judged`, `addressed` and their previous-period
    pair come from `counted` alone, so one card never mixes the two sets. `None` is `scope`."""
    current = _reviewed(conn, installation_id, scope, cur)
    basis = scope if counted is None else counted
    counted_ids = None if counted is None else set(counted.ids)
    held = current if counted_ids is None else [r for r in current if r.repository_id in counted_ids]
    before = None if prev is None else _reviewed(conn, installation_id, basis, prev)
    verdicts = _verdicts(
        conn, installation_id, sorted({str(r.review_id) for r in current + (before or [])}))
    addressed, judged = _counted(held, verdicts)
    critical = tuple(r for r in current if verdicts.get(str(r.review_id), (0, 0, 0))[2] > 0)
    findings = sum(verdicts[str(rid)][2] for rid in {str(r.review_id) for r in critical})
    if before is None:
        return ReviewFacts(critical, judged, addressed, None, None, findings)
    addressed_prev, judged_prev = _counted(before, verdicts)
    return ReviewFacts(critical, judged, addressed, judged_prev, addressed_prev, findings)


def d7_weekly(conn, installation_id: int, scope: Scope, *, now: datetime, offset: int,
              covered: Optional[datetime]) -> list:
    """Sağlık's third measure by week: of the findings SHOWN on the pull request whose merge verdict was read, how many had their
    line changed before the merge, for each of `diary_analysis.HEALTH_WEEKS` weeks (the weeks `diary_analysis.weekly` draws).

    A week is the week of the CHANGE the review belongs to, and counts the non-automatic changes in scope only. THE COUNTS ARE
    `_verdicts`' (one grouped query over `records.SHOWN_ON_PR`, `posted.changed_before_merge`'s two FILTERs), never
    `metrics.totals`', which counts what the engine published. A week with fewer than `JUDGED_FLOOR` judged findings has no
    share (None), as has a week before `covered` (what the diary holds from): a bar over too few findings, or over a week the
    diary did not hold, is not a figure."""
    reviewed = _reviewed(conn, installation_id, scope, diary_analysis.health_span(now, offset))
    verdicts = _verdicts(conn, installation_id, sorted({str(r.review_id) for r in reviewed}))
    weeks = diary_analysis.weekly(reviewed, now, offset, covered=covered,
                                  share=lambda held: Share(*_counted(held, verdicts)))
    return [w if w.share is not None and w.share.whole >= diary_analysis.JUDGED_FLOOR
            else Week(w.start, None, thin=0 if w.share is None else w.share.whole) for w in weeks]


# --- coverage -----------------------------------------------------------------------------------------------------


class Coverage(NamedTuple):
    """How much of the past the diary holds for the repositories in scope.

    `since` is the moment from which EVERY repository in scope is held, or `None` while any of them has no `done`
    backfill (one with no backfill row at all included). `running` says a backfill is queued or running and `recorded`
    is how many changes those have read so far. `cut` says some backfill stopped at its bound with history left.
    `failed` are the repositories whose backfill failed.

    THE READ SET IS THIS TUPLE'S OWN, derived in one pass with `since`: `read` are the ids of the repositories in scope whose
    history is READ (a `done` backfill whose start is known), and `read_since` is the latest start among them, so it is the
    moment from which every one of THEM is held. `since` is `read_since` exactly when `read` is the whole scope. `read` is `None`
    where nobody measured it (a `Coverage` built without it): that is not "no repository is read", which is `()`. A figure that
    compares with a previous period or draws weekly bars is computed over `read` and bounded by `read_since` (`read_basis`
    names the scope of those rows); a figure that compares nothing reads every row in scope.

    `starts` is where each of `read` begins, as `(repository_id, start)` in `read`'s order: the pass `read` and `read_since`
    come out of, kept for the one answer that says each repository by itself (`api_diary.by_repository`). `None` where
    nobody measured it, as `read` is."""

    since: Optional[datetime]
    running: bool
    recorded: int
    cut: bool
    failed: tuple
    read: Optional[tuple] = None
    read_since: Optional[datetime] = None
    starts: Optional[tuple] = None


def _backfills(conn, installation_id: int, scope: Scope) -> dict:
    return {
        t[0]: t for t in conn.execute(
            "SELECT repository_id, state, since, recorded, cut FROM diary_backfills "
            "WHERE installation_id = %s AND repository_id = ANY(%s)",
            (installation_id, list(scope.ids)),
        ).fetchall()
    }


def missing_backfills(conn, installation_id: int, scope: Scope) -> tuple:
    """The repositories the scope covers that have no backfill row at all: the diary has not been asked to read them."""
    if not scope.ids:
        return ()
    held = _backfills(conn, installation_id, scope)
    return tuple(r for r in scope.covered if r.id not in held)


def cut_backfills(conn, installation_id: int, scope: Scope) -> tuple:
    """The repositories the scope covers whose backfill stopped at its bound with history left (`Coverage.cut` says one
    did; this says which, so a page can name it)."""
    if not scope.ids:
        return ()
    held = _backfills(conn, installation_id, scope)
    return tuple(r for r in scope.covered if r.id in held and held[r.id][4])


def coverage(conn, installation_id: int, scope: Scope) -> Coverage:
    if not scope.ids:
        return Coverage(None, False, 0, False, (), (), None, ())
    held = _backfills(conn, installation_id, scope)
    at_work = [t for t in held.values() if t[1] in _BACKFILL_STATES_AT_WORK]
    failed = tuple(r for r in scope.covered if r.id in held and held[r.id][1] == "failed")
    cut = [t for t in held.values() if t[4]]
    oldest = dict(conn.execute(
        "SELECT repository_id, min(occurred_at) FROM changes WHERE installation_id = %s AND repository_id = ANY(%s) "
        "AND state = 'final' GROUP BY repository_id",
        (installation_id, [t[0] for t in cut]),
    ).fetchall()) if cut else {}
    starts = {}
    for repo in scope.covered:
        t = held.get(repo.id)
        if t is None or t[1] != "done":
            continue
        if not t[4]:
            starts[repo.id] = t[2]
        elif repo.id in oldest:
            # A CUT BACKFILL HOLDS ONLY WHAT IT READ: it starts at its oldest row.
            starts[repo.id] = max(t[2], oldest[repo.id])
        # ... and a cut one with no row at all says nothing about where it starts: it is not read.
    read = tuple(i for i in scope.ids if i in starts)
    read_since = max(starts.values()) if starts else None
    return Coverage(read_since if len(read) == len(scope.ids) else None, bool(at_work), sum(t[3] for t in at_work),
                    bool(cut), failed, read, read_since, tuple((i, starts[i]) for i in read))


def read_basis(scope: Scope, cover: Coverage) -> Optional[Scope]:
    """THE SCOPE EVERY FIGURE THAT COMPARES WITH A PREVIOUS PERIOD OR DRAWS WEEKLY BARS IS COMPUTED OVER: in the all-repositories
    scope, the repositories whose history is READ (`Coverage.read`); `None` in a single repository's scope, which keeps every
    row it has, and where the read set was not measured (`Coverage.read` is `None`). The result is a scope of its own (no `one`),
    so `review_facts` and `d7_weekly` take it as they take any other."""
    if scope.one is not None or cover.read is None:
        return None
    read = set(cover.read)
    return Scope(tuple(r for r in scope.repos if r.id in read), None, scope.dropped)
