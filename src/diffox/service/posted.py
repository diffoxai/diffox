"""What the customer is told was posted: every figure counts the findings SHOWN ON THE PULL REQUEST and no others.

THE COORDINATOR'S RULING (2026-11-01, held-findings-leave): a finding diffox found and did not post is not a thing a
customer's page speaks of. `findings.published` is the ENGINE's word -- it stays true for a finding this service kept off the pull
request afterwards: one held before posting because the same fingerprint was 👎'd on an EARLIER comment
(`records.DECLINED`), or one a stood-down round showed nowhere (`records.STOOD_DOWN`) -- so a customer figure that
counted it told a reader their pull request carried a comment it never carried. A finding 👎'd on THIS pull request
stays published, unmarked and shown: its comment is there, and it is counted. Nobody "fixes" the predicate to exclude
`reaction_down`. This module counts `records.SHOWN_ON_PR`
instead, the one definition, and `test_what_the_customer_counts_was_shown.py` holds it to its Python
twin (`records.shown_on_pr`).

`metrics` KEEPS THE ENGINE'S `published` as the measurement (the engine's count, which the fleet's cost and yield figures and
the measurement record read). The operator's figures whose words say "shown" -- Depolar, Kayıt arama, Genel bakış' tile and its
foot's "Changed before the merge", the reviews list's "written" -- read the shown sets instead (`metrics.shown_by_repo`,
`totals["shown"]`, `shown_by_review`, `changed_before_merge`, `records.shown_on_pr`). So this leaf keeps its own copy of the SQL it
needs from `metrics`, each narrowed by `AND {SHOWN_ON_PR}`, and the same test holds every copy equal to its original on a seed
where every row is shown, so the copies cannot drift apart silently.

THE CONSOLE'S PAGES COUNT ONE PER COMMENT (the fold at the end of this module, the design of 2026-11-14): the opening page's
two cells of posted findings, İncelemeler and Bulgular. The four row counts their three old views read (`total`, `by_class`,
`categories`, `by_repo`) left with those views, nothing else calling them.

A LEAF: it imports `records`, `metrics` (private helpers, on purpose -- the clamp, the class CASE, the search reading and
the vote derivation are written once there) and `badges`. It is read by the customer's pages and by the operator's panel
(`panel.py`: Kayıt arama's counts and Etkinlik's foot).
"""
from __future__ import annotations

import datetime as dt
from typing import Any, NamedTuple, Optional

from diffox.comment.badges import BLOCKING, LITE_CATEGORIES, SEVERITY_WORDS, lite_category
from diffox.service import metrics
from diffox.service.merged import CHANGED, UNCHANGED
from diffox.look.labels import LENS_PREFIX
from diffox.service.records import (SEVERITY_WHERE, SHOWN_ON_PR, RepoScope, _like, one_row_per_comment_sql,
                                    pull_request_where, scope_where, search_text)

_WINDOW = " AND r.created_at >= now() - make_interval(days => %s)"


def search_files(conn: Any, installation_ids: list, q: str, limit: int = metrics.SEARCH_ROWS, *,
                 scopes: "Optional[dict[int, Optional[RepoScope]]]" = None) -> "list[tuple[str, int, dt.datetime, str, int]]":
    """`(file, posted, last, review_id, installation_id)`: the files a SHOWN finding named that match `q` (the match
    rule is `metrics.search_files`'), most recent first, one row per account and file as there. A file only held findings
    named is not a hit. `scopes` narrows
    each account to what its reader may read, as `metrics.search_reviews`' does: an account it does not name is read as
    none."""
    q = metrics._search_text(q)
    if not installation_ids or not q:
        return []
    where, args = metrics._accounts([int(iid) for iid in installation_ids], scopes)
    return conn.execute(
        "SELECT f.file, count(*), max(r.created_at), "
        "       (array_agg(r.review_id ORDER BY r.created_at DESC))[1], "
        "       r.installation_id "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        f"WHERE {where} AND f.file ILIKE %s AND {SHOWN_ON_PR} "  # noqa: S608 - built from code
        "GROUP BY r.installation_id, f.file ORDER BY 3 DESC LIMIT %s", (*args, metrics._like(q), limit)).fetchall()


def shown_comments(conn: Any, installation_id: int, refs: list, *,
                   scope: Optional[RepoScope] = None) -> "dict[tuple[str, int], tuple[str, int, Optional[int]]]":
    """`{(review_id, seq): (repo, pr, comment_id)}` for the asked findings (`refs`, `(review_id, seq)`) of
    `installation_id` that were SHOWN on the pull request (`SHOWN_ON_PR`), among the repositories the reader may read
    (`scope`): the comments the API may read a finding's sentence from on GitHub (`api_search`). A finding kept off the
    pull request is not looked up at all, so no sentence is ever read for one."""
    wanted = {(str(rid), int(seq)) for rid, seq in refs}
    if not wanted:
        return {}
    narrowed, among = scope_where(scope)
    rows = conn.execute(
        "SELECT f.review_id, f.seq, r.repo, r.pr, f.comment_id FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        f"WHERE r.installation_id = %s AND f.seq = ANY(%s) AND {SHOWN_ON_PR}" + narrowed,  # noqa: S608 - built from code
        (installation_id, sorted(seq for _rid, seq in wanted), *among)).fetchall()
    return {(str(rid), int(seq)): (str(repo), int(pr), None if cid is None else int(cid))
            for rid, seq, repo, pr, cid in rows if (str(rid), int(seq)) in wanted}


def shown_places(conn: Any, installation_id: int, refs: list, *,
                 scope: Optional[RepoScope] = None) -> "dict[tuple[str, int], tuple[str, str, str, int, Optional[int]]]":
    """`{(review_id, seq): (repo, head_sha, file, line, end_line)}` for the asked findings of `installation_id` that were
    SHOWN on the pull request, among the repositories the reader may read — `shown_comments`' rule, for the place a finding
    points at instead of its comment: the file as it stood at the commit the finding's round reviewed. A finding kept off
    the pull request, or one with no file, line or commit on record, is not looked up at all, so no line of code is ever
    read for one."""
    wanted = {(str(rid), int(seq)) for rid, seq in refs}
    if not wanted:
        return {}
    narrowed, among = scope_where(scope)
    rows = conn.execute(
        "SELECT f.review_id, f.seq, r.repo, r.head_sha, f.file, f.line, f.anchor_end_line "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        f"WHERE r.installation_id = %s AND f.seq = ANY(%s) AND {SHOWN_ON_PR} "  # noqa: S608 - built from code
        "AND f.file IS NOT NULL AND f.line IS NOT NULL AND r.head_sha IS NOT NULL" + narrowed,
        (installation_id, sorted(seq for _rid, seq in wanted), *among)).fetchall()
    return {(str(rid), int(seq)): (str(repo), str(sha), str(file), int(line), None if end is None else int(end))
            for rid, seq, repo, sha, file, line, end in rows if (str(rid), int(seq)) in wanted}


def shown_by_review(conn: Any, review_ids: list) -> "dict[str, int]":
    """`{review_id: how many of its findings were shown on the pull request}` for every id asked, `0` for a review
    that showed none (a review nothing was posted on is a measured zero here: the rows were counted and none was
    shown). Ara reads it for the reviews a search matched."""
    ids = [str(rid) for rid in review_ids]
    counts = {rid: 0 for rid in ids}
    if not ids:
        return counts
    for rid, n in conn.execute(
            f"SELECT f.review_id, count(*) FROM findings f WHERE f.review_id = ANY(%s) AND {SHOWN_ON_PR} "
            "GROUP BY f.review_id", (ids,)).fetchall():
        counts[str(rid)] = int(n)
    return counts


def _judged_at_merge(conn: Any, *, installation_id: Optional[int], days: int, shown: bool) -> "tuple[int, int]":
    """`(addressed, judged)` over the findings whose merge verdict was read: those SHOWN on the pull request
    (`shown=True`, `SHOWN_ON_PR`) or the rest of them (`NOT SHOWN_ON_PR`). The two are complements over one set, written
    once here, so a finding judged at a merge is in exactly one."""
    days = metrics._days(days)
    scope, args = ("", []) if installation_id is None else (" AND r.installation_id = %s", [installation_id])
    predicate = SHOWN_ON_PR if shown else f"NOT {SHOWN_ON_PR}"
    addressed, judged = conn.execute(
        "SELECT count(*) FILTER (WHERE f.at_merge = 'changed'), "
        "       count(*) FILTER (WHERE f.at_merge IN ('changed', 'unchanged')) "
        "FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        f"WHERE {predicate}" + scope + _WINDOW, [*args, days]).fetchone()
    return int(addressed), int(judged)


def held_changed_before_merge(conn: Any, *, installation_id: Optional[int], days: int) -> "tuple[int, int]":
    """`changed_before_merge`'s complement: `(addressed, judged)` over the findings judged at a merge that were NOT shown on
    the pull request -- held before posting, declined, quiet, stood down. Shown + this = every finding judged at a merge.
    The operator's Etkinlik foot reads it ("held back: {a} of {j}")."""
    return _judged_at_merge(conn, installation_id=installation_id, days=days, shown=False)


def changed_before_merge(conn: Any, *, installation_id: Optional[int], days: int) -> "tuple[int, int]":
    """`(addressed, judged)` over the findings SHOWN on the pull request: of those whose merge verdict was read
    (`at_merge` is `changed` or `unchanged`), how many had their line changed before the merge. `metrics.totals`'
    `addressed` and `judged` are the same two counts over what the engine published, so a finding kept off the pull
    request afterwards is in their pair and not in this one. The customer's Genel bakış ("Merge öncesi değişen") reads
    this pair for its installation, and the operator's Etkinlik foot reads it for the whole fleet (`installation_id=None`:
    the one predicate, the scope alone dropped, as `metrics._scope` does for `totals`)."""
    return _judged_at_merge(conn, installation_id=installation_id, days=days, shown=True)


# --- the posted findings ONE ROW PER COMMENT: İncelemeler's and Bulgular's lists, tabs and figures (the design of 2026-11-14) --
#
# 🔴 A COUNT OF ROWS IS NOT A COUNT OF FINDINGS POSTED. A re-review that finds a fingerprint already commented on posts nothing
# and hangs its row on the STANDING comment (`handler._record_inline_ids`: "two rows can carry one `comment_id`"), and a moved
# review block re-posts a finding and moves every row of it onto the new comment (`records.repost`) — so one comment on the pull
# request carries a row per round that found it, and every reader above that counts `count(*)` counts that one comment once a
# round. The console's two lists fold the rows to ONE PER COMMENT by the product's rule (`records.one_row_per_comment_sql`, the
# unit a thumb lands on: the first row names the finding), and every count those pages draw — a tab's, a chip's and the figures
# above them — is read off the SAME fold by the SAME predicates (`_folded`, `OUTCOME_WHERE`, `SEVERITY_WHERE`, `_category_where`),
# so a count and the rows under it cannot disagree. The readers above keep counting rows: the operator's Etkinlik and its
# complement (`held_changed_before_merge`), and the equality with `metrics` their test holds, are theirs. The console's opening
# page reads this fold too, so "PR'a yazılan bulgu" and "Birleşmeden düzeltilen bulgu" name one population on every console
# page that draws them.

#: THE FIRST ROW'S COLUMNS a fold carries past `one_row_per_comment_sql`'s own three (`lens`, `reaction_up`, `reaction_down`):
#: what a listed finding is drawn from and filtered by. ONE CONSTANT, the `extra` that function documents, never typed by a
#: request. The review's columns are the first row's review's: where it was posted, when, and the pull request's state.
FOLD_COLUMNS = (", f.seq, f.severity, f.file, f.line, f.anchor_end_line, f.comment_id, f.at_merge, "
                "r.review_id, r.repo, r.pr, r.created_at, r.merged_at, r.closed_at")

#: A posted finding's OUTCOME (design decision 9, one word for one fact), in the order the pages offer them: its lines merged
#: unchanged (the merge check's `unchanged`, the one that wants a look), its lines changed before the merge (`changed`), and its
#: pull request still open as the records know it — not merged, not closed, no verdict. Every other state (a verdict that is
#: neither — `file_gone`, `unreadable` —, a merged pull request the check has not read yet, one closed without merging) is no
#: outcome, draws no tag and is in no outcome tab. The three are disjoint by construction.
OUTCOMES = ("unchanged", "changed", "open")
#: Each outcome as SQL over a fold (`f`, `FOLD_COLUMNS`): the twin of `outcome` below, which a test holds to it row by row.
OUTCOME_WHERE = {
    "unchanged": f"f.at_merge = '{UNCHANGED}'",
    "changed": f"f.at_merge = '{CHANGED}'",
    "open": "(f.at_merge IS NULL AND f.merged_at IS NULL AND f.closed_at IS NULL)",
}


def outcome(at_merge: Any, merged_at: Any, closed_at: Any) -> Optional[str]:
    """A posted finding's outcome (`OUTCOMES`) from a row already read, or `None` for one it has none of — `OUTCOME_WHERE`
    for a row in hand."""
    if at_merge == UNCHANGED:
        return "unchanged"
    if at_merge == CHANGED:
        return "changed"
    if at_merge is None and merged_at is None and closed_at is None:
        return "open"
    return None


#: The class keys a page filters by, `""` for every class: `badges.SEVERITY_WORDS` and nothing else.
CLASSES = ("",) + SEVERITY_WORDS
#: The category a finding with no lite category of ours falls in (`category_of` below).
UNCATEGORISED = "uncategorised"


class Population(NamedTuple):
    """WHAT A PAGE COUNTS: an installation's findings shown on the pull request, of the reviews created in the window (`days`
    through `metrics._days`, `before` shifting it back as `metrics.totals` shifts it), in one repository or all (`repo`, `""`),
    among the repositories the reader may read (`scope`, `records.reader_scope`'s; `None` is every one)."""
    installation_id: int
    days: int
    repo: str = ""
    before: int = 0
    scope: Optional[RepoScope] = None


class Folded(NamedTuple):
    """One posted finding, one per comment: the fold's first row (`FOLD_COLUMNS`), by name. `up` is its 👍 as the thumbs
    scan last read it, `None` where no scan reached it (never 0)."""
    lens: Any
    up: Optional[int]
    down: Optional[int]
    seq: int
    severity: Any
    file: Any
    line: Any
    end: Any
    comment_id: Optional[int]
    at_merge: Any
    review_id: str
    repo: str
    pr: int
    created_at: dt.datetime
    merged_at: Any
    closed_at: Any

    @property
    def outcome(self) -> Optional[str]:
        return outcome(self.at_merge, self.merged_at, self.closed_at)

    @property
    def category(self) -> str:
        """Its category key: a lite category of ours, else `UNCATEGORISED` (`category_of`)."""
        return category_of(self.lens)


def category_of(lens: Any) -> str:
    """A lens as the category key every count here folds it to: `lite:security` is `security`; a lens that names no
    category of ours (`LITE_CATEGORIES`) is `UNCATEGORISED`."""
    category = lite_category(lens)
    return category if category in LITE_CATEGORIES else UNCATEGORISED


def _known_lenses() -> list:

    return [LENS_PREFIX + key for key in LITE_CATEGORIES]


def _category_where(cat: str) -> tuple[str, list]:
    """`cat` as SQL over a fold, with its argument: `category_of`'s twin. A key that is no category is no filter."""
    if cat == UNCATEGORISED:
        return " AND (f.lens IS NULL OR NOT (f.lens = ANY(%s)))", [_known_lenses()]
    if cat in LITE_CATEGORIES:
        return " AND f.lens = %s", [_known_lenses()[list(LITE_CATEGORIES).index(cat)]]
    return "", []


def _search_where(q: str) -> tuple[str, list]:
    """Bulgular's "Dosya ya da PR ara" over what is STORED — the finding's file and its pull request's reference — and never
    its sentence, which is not: a pull request by the three spellings every search box reads (`records.pull_request_where`) —
    a bare number also inside a file's path — else the text inside the file's path or the reference `owner/name#123`, its
    `%`, `_` and `\\` matching themselves."""
    query = search_text(q)
    if not query:
        return "", []
    pattern = _like(query)
    pr = pull_request_where(query)
    if pr is not None and query.isascii() and query.isdigit():
        # A BARE NUMBER NAMES A PULL REQUEST AND MAY BE PART OF A FILE'S NAME: `0007` is #7 and also
        # `migrations/0007_add_index.py`, so both are found. A `#7` or an `owner/name#7` names the pull request alone.
        return " AND (r.pr = %s OR f.file ILIKE %s ESCAPE '\\')", [pr[1][-1], pattern]
    if pr is not None:
        return pr
    return " AND (f.file ILIKE %s ESCAPE '\\' OR (r.repo || '#' || r.pr) ILIKE %s ESCAPE '\\')", [pattern, pattern]


def _folded(pop: Population, q: str = "", extra: str = "", since: Optional[dt.date] = None) -> tuple[str, list]:
    """The population folded to one row per comment, as `(<fold>) f` and its arguments: the scope and the search inside the
    fold (they are the same for every row of one comment), every other filter outside it, over the first row. `extra` is
    more of the first row's columns (`FOLD_COLUMNS` and then these), chosen by a caller from code. `since` starts the
    window at that day's midnight in UTC instead of `pop.days` back from now, and reads no `before`: the trend's calendar
    weeks (`trend`), over the one population every page counts."""
    scope = f" AND r.installation_id = %s AND {SHOWN_ON_PR}"
    args: list = [pop.installation_id]
    if since is not None:
        scope += " AND r.created_at >= (%s::date)::timestamp AT TIME ZONE 'UTC'"
        args.append(since)
    else:
        scope += " AND r.created_at >= now() - make_interval(days => %s)"
        args.append(metrics._days(pop.days) + pop.before)
        if pop.before:
            scope += " AND r.created_at < now() - make_interval(days => %s)"
            args.append(pop.before)
    if pop.repo:
        scope += " AND r.repo = %s"
        args.append(pop.repo)
    narrowed, among = scope_where(pop.scope)
    scope += narrowed
    args += among
    searched, more = _search_where(q)
    return "(" + one_row_per_comment_sql(scope + searched, FOLD_COLUMNS + extra) + ") f", args + more


# --- the dashboard (`api_dashboard`, 2026-12-08) ---------------------------------------------------------------------------
#
# EVERY FIGURE OVER THE ONE FOLD the opening page, İncelemeler and Bulgular count (`_folded`): findings shown on the pull
# request, one per comment, so the dashboard's numbers add up to theirs.

#: The weeks a dashboard's trend draws, the last one this week: as many as Depo günlüğü's Sağlık.
TREND_WEEKS = 13
_CHANGED = OUTCOME_WHERE["changed"]
_JUDGED = f"({OUTCOME_WHERE['changed']} OR {OUTCOME_WHERE['unchanged']})"


class FixTime(NamedTuple):
    """How long the findings a later round saw fixed took (`findings.fixed_at`, from the round that first posted the comment):
    how many were measured, and the median and the 90th percentile in seconds over them. Only a finding a later round
    checked has a time; one fixed and merged with no round after has none, so `measured` is what the figure is over."""
    measured: int
    median_s: Optional[float]
    p90_s: Optional[float]


def time_to_fix(conn: Any, pop: Population) -> FixTime:
    """`FixTime` over the population, ONE PER COMMENT AND READ OFF THE COMMENT'S EVERY ROW, whatever the window:
    from the time it was first posted, its earliest row's review, to the time a round first called it fixed, its
    earliest `fixed_at` (`records.fixed_in`'s). The fold's first row is only the first INSIDE THE WINDOW: a comment posted
    before it and re-found by a round in it would be timed from the re-finding, and a row a round wrote after the fix
    carries no `fixed_at` (`records.record_fixed` writes the rows there are then), so a shorter window would read fewer
    fixes, and shorter ones."""
    source, args = _folded(pop)
    measured, median, p90 = conn.execute(
        f"WITH shown AS (SELECT f.comment_id FROM {source}), "  # noqa: S608 - built from code
        "thread AS (SELECT g.comment_id, min(q.created_at) AS posted_at, min(g.fixed_at) AS fixed_at FROM findings g "
        "JOIN reviews q ON q.review_id = g.review_id WHERE q.installation_id = %s "
        "AND g.comment_id IN (SELECT comment_id FROM shown) GROUP BY g.comment_id) "
        "SELECT count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY s), percentile_cont(0.9) WITHIN GROUP (ORDER BY s) "
        "FROM (SELECT extract(epoch FROM t.fixed_at - t.posted_at) AS s FROM thread t WHERE t.fixed_at IS NOT NULL) y",
        args + [pop.installation_id]).fetchone()
    return FixTime(int(measured), None if median is None else float(median), None if p90 is None else float(p90))


def _identified(pop: Population) -> tuple[str, str, list]:
    """The population folded (`_folded`) as `(head, body, args)` — a `WITH` to put first and `(…) f` to read from — whose rows
    carry `rid`: the first row's `repository_id`, or, where the first row has none, the id another row of THE SAME COMMENT
    carries. One comment is one pull request, so one repository: a comment a review from before ids
    posted, under whatever name, and a round with an id re-found, is that id's. Narrowed to what the reader may read, as
    the fold is."""
    source, args = _folded(pop, extra=", r.repository_id")
    narrowed, among = scope_where(pop.scope)
    head = (f"WITH fold AS (SELECT * FROM {source}), "  # noqa: S608 - built from code
            "ids AS (SELECT g.comment_id, max(r.repository_id) AS rid FROM findings g JOIN reviews r ON r.review_id = g.review_id "
            "WHERE r.installation_id = %s AND r.repository_id IS NOT NULL "
            "AND g.comment_id IN (SELECT comment_id FROM fold WHERE repository_id IS NULL)" + narrowed +
            " GROUP BY g.comment_id) ")
    body = "(SELECT fold.*, coalesce(fold.repository_id, ids.rid) AS rid FROM fold LEFT JOIN ids ON ids.comment_id = fold.comment_id) f"
    return head, body, args + [pop.installation_id, *among]


class RepositoryFound(NamedTuple):
    """One repository's posted findings: its id (`None` for reviews recorded before ids were), its newest name, how many,
    and of those the merge check read, how many had their lines changed before the merge."""
    repository_id: Optional[int]
    repo: str
    caught: int
    changed: int
    judged: int


def by_repository(conn: Any, pop: Population, *, most: int) -> list:
    """The `most` repositories the population's findings were posted in, most first (a tie by name), ONE ROW PER
    REPOSITORY: by its id, which a rename keeps, named as its newest review spelled it (`_repositories`). A comment a review
    from before ids posted is its own later row's repository where one carries an id (`_identified`), and else its name's.
    `metrics.reviewed_repositories` keeps one row per (name, id) instead, for Depolar."""
    head, body, args = _identified(pop)
    rows = conn.execute(
        f"{head}SELECT f.rid, lower(f.repo), min(f.repo), count(*), count(*) FILTER (WHERE {_CHANGED}), "
        f"count(*) FILTER (WHERE {_JUDGED}) FROM {body} GROUP BY 1, 2", args).fetchall()  # noqa: S608 - built from code
    which = _repositories(conn, pop, rows)
    merged: dict = {}
    for rid, lowered, _name, n, c, j in rows:
        key, own, name = which[(rid, lowered)]
        was = merged.setdefault(key, [own, name, 0, 0, 0])
        was[2:] = [was[2] + int(n), was[3] + int(c), was[4] + int(j)]
    ranked = sorted(merged.values(), key=lambda one: (-one[2], one[1].lower(), one[1]))[:most]
    return [RepositoryFound(None if rid is None else int(rid), name, n, c, j) for rid, name, n, c, j in ranked]


#: A review's recency, newest first, as every lookup of `_repositories` orders it: two of one instant by their id.
_NEWEST = " ORDER BY {}, r.created_at DESC, r.review_id DESC"


def _repositories(conn: Any, pop: Population, rows: Any) -> dict:
    """WHICH REPOSITORY EACH (id, lower-cased name) PAIR OF A FOLD'S GROUPS IS, `{(id, lowered): (key, id, name)}`, for rows
    that begin `(repository_id, lower(repo), a name)`. ASKED OF THE ACCOUNT'S REVIEWS AND NOT OF THE FOLD:
    a fold's row is its comment's first, so its name and its date are the round that first posted the comment, and
    a repository renamed after its comments were posted, re-found since under the new name, would read the old one.

    A pair with an id is that id's repository. One without (a review recorded before ids were, `reviews.repository_id`,
    added 2026-10-14 and inside the longest window) is the id the newest review of the same name carries, and only a name no
    review with an id carries is a repository by its name, with no id. Each is named as its newest review spelled it, so a
    repository has one name in every row it is in. Every lookup is narrowed to what the reader may read
    (`records.scope_where`), as the fold is. `by_repository` and `by_folder` both ask this."""
    narrowed, among = scope_where(pop.scope)
    every = " FROM reviews r WHERE r.installation_id = %s"
    pairs = {(rid, lowered): name for rid, lowered, name, *_rest in rows}
    loose = sorted({lowered for rid, lowered in pairs if rid is None})
    named = dict(conn.execute(
        f"SELECT DISTINCT ON (lower(r.repo)) lower(r.repo), r.repository_id{every} AND r.repository_id IS NOT NULL "
        "AND lower(r.repo) = ANY(%s)" + narrowed + _NEWEST.format("lower(r.repo)"),
        [pop.installation_id, loose, *among]).fetchall()) if loose else {}
    own = {pair: pair[0] if pair[0] is not None else named.get(pair[1]) for pair in pairs}
    ids = sorted({int(rid) for rid in own.values() if rid is not None})
    unnamed = sorted({lowered for (_rid, lowered), rid in own.items() if rid is None})
    newest: dict = {}
    if ids:
        newest.update((("id", rid), name) for rid, name in conn.execute(
            f"SELECT DISTINCT ON (r.repository_id) r.repository_id, r.repo{every} AND r.repository_id = ANY(%s)"
            + narrowed + _NEWEST.format("r.repository_id"), [pop.installation_id, ids, *among]).fetchall())
    if unnamed:
        newest.update((("name", lowered), name) for lowered, name in conn.execute(
            f"SELECT DISTINCT ON (lower(r.repo)) lower(r.repo), r.repo{every} AND r.repository_id IS NULL "
            "AND lower(r.repo) = ANY(%s)" + narrowed + _NEWEST.format("lower(r.repo)"),
            [pop.installation_id, unnamed, *among]).fetchall())
    which = {}
    for pair, rid in own.items():
        key = ("id", int(rid)) if rid is not None else ("name", pair[1])
        which[pair] = (key, rid, newest.get(key, pairs[pair]))
    return which


#: The folder depths `by_folder` reads, and the one it reads when none is asked.
FOLDER_DEPTHS = (1, 2, 3, 4)
FOLDER_DEPTH = 2


class FolderFound(NamedTuple):
    """One folder's posted findings, in one repository (`RepositoryFound`'s id and name): how many, how many of the blocking
    class, how many merged unchanged, and of those the merge check read, how many had their lines changed before the merge.
    `folder` is the file's first directories, `""` for the repository's root."""
    repository_id: Optional[int]
    repo: str
    folder: str
    caught: int
    blocking: int
    unchanged: int
    changed: int
    judged: int


class FolderRest(NamedTuple):
    """The folders past the ones named, counted together: how many folders, and `FolderFound`'s counts over all of them."""
    folders: int
    caught: int
    blocking: int
    unchanged: int
    changed: int
    judged: int


def by_folder(conn: Any, pop: Population, *, depth: int, most: int) -> "tuple[list, Optional[FolderRest]]":
    """The `most` folders of a repository the population's findings name, most first (a tie by the repository's name, then
    the folder), and the rest counted on one row (`None` where there is none). A finding's folder is its file's first `depth`
    directories, fewer where the file sits higher, and the root for a file at the top: `src/api/v1/x.py` is `src/api` at 2
    and `src/api/v1` at 3, `src/x.py` is `src` at both. A repository is `by_repository`'s, so a rename is one repository."""
    if depth not in FOLDER_DEPTHS:
        raise ValueError(f"depth {depth!r} is not one of {FOLDER_DEPTHS}")
    head, body, args = _identified(pop)
    parts = "string_to_array(coalesce(f.file, ''), '/')"
    folder = f"array_to_string(({parts})[1:least(%s, cardinality({parts}) - 1)], '/')"
    rows = conn.execute(
        f"{head}SELECT f.rid, lower(f.repo), min(f.repo), {folder}, count(*), "
        f"count(*) FILTER (WHERE {SEVERITY_WHERE[BLOCKING]}), "
        f"count(*) FILTER (WHERE {OUTCOME_WHERE['unchanged']}), count(*) FILTER (WHERE {_CHANGED}), "
        f"count(*) FILTER (WHERE {_JUDGED}) FROM {body} GROUP BY 1, 2, 4",  # noqa: S608 - built from code
        args + [depth]).fetchall()
    which = _repositories(conn, pop, rows)
    merged: dict = {}
    for rid, lowered, _name, path, *counts in rows:
        key, own, name = which[(rid, lowered)]
        was = merged.setdefault((key, path), [own, name, path, 0, 0, 0, 0, 0])
        was[3:] = [a + int(b) for a, b in zip(was[3:], counts)]
    ranked = sorted(merged.values(), key=lambda one: (-one[3], one[1].lower(), one[1], one[2]))
    named = [FolderFound(None if rid is None else int(rid), *rest) for rid, *rest in ranked[:most]]
    past = ranked[most:]
    if not past:
        return named, None
    return named, FolderRest(len(past), *(sum(one[i] for one in past) for i in range(3, 8)))


class WeekFound(NamedTuple):
    """One week of the trend: the Monday it starts (UTC), how many findings were posted, and of those the merge check read,
    how many had their lines changed before the merge."""
    week_start: Any
    caught: int
    changed: int
    judged: int


def trend(conn: Any, installation_id: int, *, scope: Optional[RepoScope], weeks: int = TREND_WEEKS) -> list:
    """`weeks` weeks of posted findings, oldest first, the last one this week, every week drawn — one with none is a
    measured zero. A comment is in the week of its first round INSIDE THE WEEKS, as every page's window counts one: posted
    before them and re-found by a round in them, it is that round's, as `findings_on_prs` counts it."""
    (start,) = conn.execute("SELECT (date_trunc('week', now() AT TIME ZONE 'UTC') - make_interval(weeks => %s))::date",
                            (weeks - 1,)).fetchone()
    source, args = _folded(Population(installation_id, weeks * 7, scope=scope), since=start)
    found = {week: (int(n), int(c), int(j)) for week, n, c, j in conn.execute(
        "SELECT (date_trunc('week', f.created_at AT TIME ZONE 'UTC'))::date, count(*), "
        f"count(*) FILTER (WHERE {_CHANGED}), count(*) FILTER (WHERE {_JUDGED}) "
        f"FROM {source} GROUP BY 1", args).fetchall()}  # noqa: S608 - built from code
    days = [start + dt.timedelta(weeks=i) for i in range(weeks)]
    return [WeekFound(day, *found.get(day, (0, 0, 0))) for day in days]


#: HOW A SET OF POSTED FINDINGS ENDED, as five counts over a fold (`f`): all of them, the ones whose lines changed before the
#: merge, the ones that merged unchanged, the blocking ones among those, and the ones on a pull request still open. What is
#: left of the first has no outcome (`OUTCOMES`). ONE TEXT for every reading that groups them: by day (`by_day`), by
#: category (`by_category`).
_ENDED = ("count(*), "
          f"count(*) FILTER (WHERE {OUTCOME_WHERE['changed']}), count(*) FILTER (WHERE {OUTCOME_WHERE['unchanged']}), "
          f"count(*) FILTER (WHERE {SEVERITY_WHERE[BLOCKING]} AND {OUTCOME_WHERE['unchanged']}), "
          f"count(*) FILTER (WHERE {OUTCOME_WHERE['open']})")


class DayFound(NamedTuple):
    """One day of a period (UTC): how many findings were posted, and of them how many had their lines changed before the
    merge, how many merged unchanged — and of those how many were of the blocking class — and how many sit on a pull
    request still open. What is left of `caught` has no outcome (`OUTCOMES`). EVERY COUNT IS `None` ON A DAY THAT IS NOT ON
    RECORD (`by_day`): nothing was measured in it, which is not a zero."""
    day: Any
    caught: Optional[int]
    changed: Optional[int]
    unchanged: Optional[int]
    unchanged_blocking: Optional[int]
    open: Optional[int]


def window_days(conn: Any, pop: Population, installed_at: Optional[dt.datetime]) -> list:
    """Every day of `pop`'s window (UTC), oldest first, as `(day, on_record)`: the window opens partway through its first
    day, and that day is one of them. THE ONE READING OF WHICH DAYS A PERIOD'S CHART DRAWS AND WHICH OF THEM WERE LOOKED
    AT, for the findings' days (`by_day`) and the pull requests' (`reviewed_pulls.by_day`).

    A DAY WITH NOTHING IS A MEASURED ZERO ONLY WHERE THE ACCOUNT WAS HERE (the rule
    `console._window_before_on_record` follows for the window before): a day before `installed_at`'s own day, or any day of
    an account with no row yet (`None`), had nobody looking, and `on_record` is false for it. What a caller found in a day
    is drawn whenever the day falls — an account installed again keeps what it posted before — so the days still add up
    to the figures; `on_record` only says what a day with nothing means."""
    first, last = conn.execute(
        "SELECT ((now() - make_interval(days => %s)) AT TIME ZONE 'UTC')::date, "
        "((now() - make_interval(days => %s)) AT TIME ZONE 'UTC')::date",
        (metrics._days(pop.days) + pop.before, pop.before)).fetchone()
    here = None if installed_at is None else installed_at.astimezone(dt.timezone.utc).date()
    return [(day, here is not None and day >= here)
            for day in (first + dt.timedelta(days=i) for i in range((last - first).days + 1))]


def by_day(conn: Any, pop: Population, installed_at: Optional[dt.datetime]) -> list:
    """`pop`'s posted findings day by day (UTC), oldest first, EVERY DAY OF THE WINDOW DRAWN (`window_days`). Over the one
    fold and the one window every figure counts (`_folded`), so the days add up to `findings_on_prs`, each outcome's days
    to its tab (`tally`), and the blocking ones merged unchanged to `critical_unchanged`. A comment is in the day of its
    first round inside the window, as `trend` puts it in a week. Every count of a day with nothing that is not on record
    is `None`; a day that HAS findings is drawn with them whenever it falls."""
    source, args = _folded(pop)
    found = {day: tuple(int(n) for n in counts) for day, *counts in conn.execute(
        f"SELECT (f.created_at AT TIME ZONE 'UTC')::date, {_ENDED} FROM {source} GROUP BY 1",  # noqa: S608 - built from code
        args).fetchall()}
    return [DayFound(day, *(found[day] if day in found else (0,) * 5 if on_record else (None,) * 5))
            for day, on_record in window_days(conn, pop, installed_at)]


class CategoryFound(NamedTuple):
    """One category's posted findings (`by_category`): `_ENDED`'s five counts, by name."""
    category: str
    caught: int
    changed: int
    unchanged: int
    unchanged_blocking: int
    open: int


def by_category(conn: Any, pop: Population) -> list:
    """`pop`'s posted findings by category, the one with the most first and a tie by its key. Over the one fold every
    figure counts (`_folded`), so the categories add up to `findings_on_prs` and each outcome's to its tab. Grouped by the
    lens and folded here by `category_of`, as `tally` folds its chips: a lens that names no category of ours is counted,
    under `UNCATEGORISED`, and never dropped."""
    source, args = _folded(pop)
    found: dict = {}
    for lens, *counts in conn.execute(
            f"SELECT f.lens, {_ENDED} FROM {source} GROUP BY f.lens", args).fetchall():  # noqa: S608 - built from code
        key = category_of(lens)
        had = found[key] if key in found else (0,) * len(counts)
        found[key] = tuple(a + int(b) for a, b in zip(had, counts))
    return [CategoryFound(key, *counts) for key, counts in sorted(found.items(), key=lambda kv: (-kv[1][0], kv[0]))]


#: HOW THE TEAM ANSWERED A FINDING ON ITS PULL REQUEST, one word a finding, in the order `_REACTION` decides it: `unread`
#: where no reaction scan has read the comment yet (NOT a finding nobody reacted to: `Tally.reacted`'s rule), `down` where
#: it drew a 👎 whatever else it drew (a 👎 is the one the product acts on: the same finding is not written again in that
#: repository), `up` where it drew a 👍 and no 👎, and `none` where a scan read it and found neither.
REACTIONS = ("unread", "down", "up", "none")
_REACTION = ("CASE WHEN f.reaction_up IS NULL AND f.reaction_down IS NULL THEN 'unread' "
             "WHEN coalesce(f.reaction_down, 0) > 0 THEN 'down' "
             "WHEN coalesce(f.reaction_up, 0) > 0 THEN 'up' ELSE 'none' END")


class ReactionFound(NamedTuple):
    """The findings one reaction holds (`unchanged_by_reaction`), and the blocking ones among them."""
    count: int
    blocking: int


def unchanged_by_reaction(conn: Any, pop: Population) -> dict:
    """The findings of `pop` THAT MERGED UNCHANGED, by the reaction their comment drew: `{reaction: ReactionFound}` over
    every one of `REACTIONS`. A finding that merged as it was written was either wrong, or right and let through, or not
    looked at, and the reaction is the one word the team left about which. They add up to the fold's unchanged ones
    (`Tally.outcomes["unchanged"]`), and their blocking ones to `critical_unchanged`."""
    source, args = _folded(pop)
    found = {key: ReactionFound(0, 0) for key in REACTIONS}
    for key, count, blocking in conn.execute(
            f"SELECT {_REACTION}, count(*), count(*) FILTER (WHERE {SEVERITY_WHERE[BLOCKING]}) "  # noqa: S608
            f"FROM {source} WHERE {OUTCOME_WHERE['unchanged']} GROUP BY 1", args).fetchall():
        found[str(key)] = ReactionFound(int(count), int(blocking))
    return found


def _class_where(cls: str) -> str:
    return f" AND {SEVERITY_WHERE[cls]}" if cls in SEVERITY_WORDS else ""


def _outcome_where(asked: str) -> str:
    return f" AND {OUTCOME_WHERE[asked]}" if asked in OUTCOME_WHERE else ""


class Tally(NamedTuple):
    """EVERY COUNT A PAGE OF POSTED FINDINGS DRAWS, from one statement over one fold (`tally`). Each control's count is what
    choosing it would list under every other filter: `classes` a class tab's (`""` is Tümü) under the outcome and the category
    asked, `outcomes` an outcome tab's (`""` is every outcome) under the class and the category, `categories` each category
    chip's under the class and the outcome, most first. `shown` is what the page lists under all three, `scanned` how many of
    those a reaction scan reached and `positive` how many of those drew a 👍; `critical_unchanged` the critical ones whose lines
    merged unchanged, under the category alone."""
    classes: dict
    outcomes: dict
    categories: list
    shown: int
    scanned: int
    positive: int
    critical_unchanged: int

    @property
    def fixed(self) -> tuple:
        """`(changed, judged)`: of the findings the merge check read (`changed` or `unchanged`), how many had their lines
        changed before the merge — `changed_before_merge`'s two numbers, over the fold, under the class and the category."""
        return self.outcomes["changed"], self.outcomes["changed"] + self.outcomes["unchanged"]

    @property
    def reacted(self) -> Optional[tuple]:
        """`(positive, scanned)`: of the findings a reaction scan reached, how many drew a 👍 — or `None` where it reached none
        (never 0 of N: nobody was asked). THE DENOMINATOR IS WHAT WAS READ, NOT WHAT WAS SHOWN: a finding no
        scan has read yet has no reading, and counting it as "no 👍" would turn a missing measurement into a 0."""
        return (self.positive, self.scanned) if self.scanned else None


def tally(conn: Any, pop: Population, *, cls: str = "", outcome_: str = "", cat: str = "", q: str = "") -> Tally:
    """Every count of `Tally`, in ONE STATEMENT over `_folded`, grouped by the lens so the category — a fold of lenses
    (`category_of`) — is applied here in the same way `listed` applies it in SQL (`_category_where`)."""
    source, args = _folded(pop, q)
    cw, ow = _class_where(cls), _outcome_where(outcome_)
    by_class = ", ".join(f"count(*) FILTER (WHERE TRUE{ow}{_class_where(k)})" for k in CLASSES)
    by_outcome = ", ".join(f"count(*) FILTER (WHERE TRUE{cw}{_outcome_where(k)})" for k in ("",) + OUTCOMES)
    rows = conn.execute(
        f"SELECT f.lens, {by_class}, {by_outcome}, count(*) FILTER (WHERE TRUE{cw}{ow}), "  # noqa: S608 - built from code
        f"       count(*) FILTER (WHERE TRUE{cw}{ow} AND f.reaction_up IS NOT NULL), "
        f"       count(*) FILTER (WHERE TRUE{cw}{ow} AND f.reaction_up > 0), "
        f"       count(*) FILTER (WHERE {SEVERITY_WHERE[BLOCKING]} AND {OUTCOME_WHERE['unchanged']}) "
        f"FROM {source} GROUP BY f.lens", args).fetchall()
    n_class, n_outcome = len(CLASSES), len(OUTCOMES) + 1
    classes = dict.fromkeys(CLASSES, 0)
    outcomes = dict.fromkeys(("",) + OUTCOMES, 0)
    chips: dict = {}
    shown = scanned = positive = critical_unchanged = 0
    for lens, *counts in rows:
        key = category_of(lens)
        chips[key] = (chips[key] if key in chips else 0) + int(counts[n_class + n_outcome])
        if cat and key != cat:
            continue
        for k, n in zip(CLASSES, counts[:n_class]):
            classes[k] += int(n)
        for k, n in zip(("",) + OUTCOMES, counts[n_class:n_class + n_outcome]):
            outcomes[k] += int(n)
        shown += int(counts[n_class + n_outcome])
        scanned += int(counts[n_class + n_outcome + 1])
        positive += int(counts[n_class + n_outcome + 2])
        critical_unchanged += int(counts[n_class + n_outcome + 3])
    categories = sorted(((k, n) for k, n in chips.items() if n), key=lambda kv: (-kv[1], kv[0]))
    return Tally(classes, outcomes, categories, shown, scanned, positive, critical_unchanged)


def listed(conn: Any, pop: Population, *, cls: str = "", outcome_: str = "", cat: str = "", q: str = "",
           limit: int, offset: int = 0) -> list:
    """A page of the posted findings `tally(…).shown` counts, newest review first (its posting order breaking a tie), as
    `Folded` rows: the same fold under the same predicates."""
    source, args = _folded(pop, q)
    where, more = _category_where(cat)
    rows = conn.execute(
        f"SELECT * FROM {source} WHERE TRUE{_class_where(cls)}{_outcome_where(outcome_)}{where} "  # noqa: S608
        "ORDER BY f.created_at DESC, f.seq DESC LIMIT %s OFFSET %s", args + more + [limit, offset]).fetchall()
    return [Folded(*row) for row in rows]


class ReviewFound(NamedTuple):
    """One review's posted findings counted one per comment (`by_review`): `classes` `{word: count}` over
    `badges.SEVERITY_WORDS`, `shown` all of them, `unchanged` the ones whose lines merged unchanged."""
    classes: dict
    shown: int
    unchanged: int


def by_review(conn: Any, review_ids: list) -> "dict[str, ReviewFound]":
    """`{review_id: ReviewFound}` for every id asked — a review that posted nothing is a measured zero, as
    `shown_by_review` reads it — folded one row per comment WITHIN each review (`one_row_per_comment_sql(per=…)`), so a
    review's row on İncelemeler counts exactly what its detail lists (`of_review`)."""
    ids = sorted({str(rid) for rid in review_ids})
    out = {rid: ReviewFound(dict.fromkeys(SEVERITY_WORDS, 0), 0, 0) for rid in ids}
    if not ids:
        return out
    fold = one_row_per_comment_sql(f" AND f.review_id = ANY(%s) AND {SHOWN_ON_PR}", FOLD_COLUMNS, per="f.review_id")
    by_class = ", ".join(f"count(*) FILTER (WHERE {SEVERITY_WHERE[w]})" for w in SEVERITY_WORDS)
    for rid, *counts in conn.execute(
            f"SELECT f.review_id, {by_class}, count(*), count(*) FILTER (WHERE {OUTCOME_WHERE['unchanged']}) "  # noqa: S608
            f"FROM ({fold}) f GROUP BY f.review_id", (ids,)).fetchall():
        out[str(rid)] = ReviewFound(dict(zip(SEVERITY_WORDS, map(int, counts))), int(counts[-2]), int(counts[-1]))
    return out


def of_review(conn: Any, installation_id: int, review_id: str) -> list:
    """One review's posted findings, one per comment (`by_review`'s fold), by file and line — the order its review page
    lists them in — as `Folded` rows. Scoped to the installation that asks: a review of another account is `[]`."""
    fold = one_row_per_comment_sql(f" AND r.installation_id = %s AND f.review_id = %s AND {SHOWN_ON_PR}", FOLD_COLUMNS,
                                   per="f.review_id")
    rows = conn.execute(f"SELECT * FROM ({fold}) f ORDER BY f.file NULLS LAST, f.line NULLS LAST, f.seq",  # noqa: S608
                        (installation_id, str(review_id))).fetchall()
    return [Folded(*row) for row in rows]
