"""WHAT AN ACCOUNT'S WORK COST ON ITS OWN ANTHROPIC KEY (2026-12-11, the console's Maliyet; `api_costs` answers it).

FOUR KINDS OF WORK, EACH FROM ITS OWN RECORD, the record the rest of the product already reads it from:
  - a review: `reviews.dollars`, THE FIGURE ITS PULL REQUEST'S COMMENT PRINTS (`records.settle_price`, `summary._money`), so
    the page and the comment say one number. A review whose bill missed a stage, or that the crash path closed early,
    keeps the stages it knows as its figure (`usage.stages`, `stages_partial`); the comment prints nothing for it, and
    this page counts it as a floor (`at_least`);
  - a question and a code scan: `work_costs`, which their endings write and which outlives their rows;
  - a change's one sentence in the diary: `summary_calls.cost_usd`, every call it took, and `work_costs` for the calls of
    a change the diary has since deleted.
ONLY WORK THAT RAN ON THE ACCOUNT'S OWN KEY (`key_owner = 'customer'`): a review, a question or a scan that ran on the
operator's key, before the account stored one, is on no bill of the account's, and the page is about the account's bill.

A JOB NOBODY COULD PRICE IS COUNTED AND NOT ADDED: it is in `n`, its cost is in no sum, and every sum it belongs to says
`at_least`, and a day of the chart names the kinds whose figure is a floor. A SUM OF JOBS NOT ONE OF WHICH WAS PRICED IS
`None`, never a zero, on a day of the chart too, where `at_least` names the kind: the same `None` a day before the key
has, and the list tells the two apart. A DAY BEFORE THE ACCOUNT'S WORK FIRST RAN ON ITS KEY (`on_key_since`) IS NOT A DAY OF NO COST: its figures are
`None`. The period before is answered only when the account's work ran on its key through all of it, for the same reason.

WHOSE WORK (people by name, in the order of their names, never ranked by cost): a
review is its pull request's author's, read from the diary's record of the merged pull request (`changes.author_login`),
else from the login the review filed as it spent (`reviews.author_login`); one with neither — reviewed before that column,
of a pull request that has not merged — has no author this page could read (`UNNAMED`), and one an automatic account
wrote is `AUTOMATIC`'s. A question is its asker's, a code scan its requester's,
and a scheduled scan and a change's sentence are the account's own work (`ACCOUNT`). Days are UTC days.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Optional

from diffox.service import products
from diffox.service.api_auth import _instant
from diffox.service.records import RepoScope

#: The kinds of work, by the name the answer gives each, in the order the page draws them.
KINDS = ("reviews", "questions", "scans", "summaries")
#: Whose work a job is: a person's, by name; an automatic account's; the account's own; or a review with no author read.
PERSON, AUTOMATIC, ACCOUNT, UNNAMED = "person", "automatic", "account", "unnamed"
#: The lines of the people's table that are nobody's by name, in the order the page draws them under the people.
OTHERS = (AUTOMATIC, ACCOUNT, UNNAMED)
#: How many of the period's dearest reviews are named.
DEAREST = 5

#: WHAT MAKES A ROW A JOB, one test a kind, read by the jobs (`_JOBS`) and by the first day on the key (`_FIRST`) alike, so
#: the first day is the first JOB's. A REVIEW once it has a cost, or ran and could not be priced: one that ended without
#: running (the key refused, out of credit, nothing to review: `funnel.settled`, `records.settle`) spent nothing, and one
#: still running has no ending yet. A QUESTION OR A SCAN once it cost something or ran (`work_costs.ran`): one that failed
#: on a refused key had its key written before it spent anything. A SENTENCE'S CALL once it cost something or came back
#: with a reply. Any of those, counted, would be a job with no price, and every sum it is in a floor.
REVIEW_IS_JOB = "(r.dollars IS NOT NULL OR (r.completed AND r.funnel->>'settled' IS NULL))"
WORK_IS_JOB = "coalesce(w.cost_usd > 0 OR w.ran, false)"
CALL_IS_JOB = "coalesce(s.cost_usd > 0 OR s.outcome IN ('ok', 'invalid'), false)"

#: EVERY JOB OF ONE ACCOUNT THAT RAN ON ITS OWN KEY, one row each (a change's sentence: one row a call), as `j`. A review's
#: author is the newest merged pull request of its number in its repository that the diary recorded.
_JOBS = (
    "WITH authors AS ("
    "SELECT DISTINCT ON (c.repository_id, c.pr_number) c.repository_id, lower(c.repo) AS repo, c.pr_number, "
    "c.author_login, c.author_is_bot, c.additions, c.deletions, c.files_changed "
    "FROM changes c WHERE c.installation_id = %(iid)s AND c.kind = 'pr' AND c.pr_number IS NOT NULL "
    "ORDER BY c.repository_id, c.pr_number, c.occurred_at DESC), "
    "jobs AS ("
    "SELECT 'reviews' AS kind, r.review_id AS ref, r.repo, r.repository_id, r.created_at AS at, r.dollars AS usd, "
    # A FLOOR, AS THE SETTLEMENT DECIDES ONE (`records.settle_price`'s `whole`): the bill closed early, or a stage of it
    # has no price — OR NO BILL WAS EVER SETTLED: `records.complete` writes the engine's share to `dollars` before the
    # settlement does, and a worker that died between the two left that share and no `stages` to say what is missing.
    "(r.dollars IS NOT NULL AND (r.usage ? 'stages_partial' OR NOT coalesce(r.usage ? 'stages', false) OR EXISTS ("
    "SELECT 1 FROM jsonb_each(CASE WHEN jsonb_typeof(r.usage->'stages') = 'object' THEN r.usage->'stages' "
    "ELSE '{}'::jsonb END) e WHERE jsonb_typeof(e.value->'dollars') IS DISTINCT FROM 'number'))) AS floor, "
    # THE AUTHOR THE DIARY READ AT THE MERGE, else the one the review filed (`reviews.author_login`); an automatic
    # account by the diary's word, or by GitHub's `[bot]` in a login only the review filed.
    "CASE WHEN coalesce(a.author_login, r.author_login) IS NULL THEN 'unnamed' "
    "WHEN a.author_login IS NOT NULL AND a.author_is_bot THEN 'automatic' "
    "WHEN a.author_login IS NULL AND r.author_login LIKE '%%[bot]' THEN 'automatic' ELSE 'person' END AS who, "
    "coalesce(a.author_login, r.author_login) AS login, r.price_version, r.pr, a.additions + a.deletions AS lines, "
    "a.files_changed AS files "
    "FROM reviews r LEFT JOIN authors a ON a.pr_number = r.pr "
    "AND (a.repository_id = r.repository_id OR (r.repository_id IS NULL AND a.repo = lower(r.repo))) "
    "WHERE r.installation_id = %(iid)s AND r.key_owner = 'customer' AND " + REVIEW_IS_JOB + " "
    "UNION ALL "
    "SELECT CASE w.kind WHEN 'question' THEN 'questions' ELSE 'scans' END, w.kind || ':' || w.job_id, w.repo, "
    "w.repository_id, w.at, w.cost_usd, false, CASE WHEN w.login IS NULL THEN 'account' ELSE 'person' END, w.login, "
    "NULL, NULL, NULL, NULL "
    "FROM work_costs w WHERE w.installation_id = %(iid)s AND w.key_owner = 'customer' AND w.kind IN ('question', 'scan') "
    "AND " + WORK_IS_JOB + " "
    "UNION ALL "
    # A CHANGE'S SENTENCE IS ONE JOB, whatever its calls (`ref`), ON THE DAY OF ITS FIRST CALL: its calls are folded into
    # one row before anything is grouped, so a retry after midnight is not a second sentence on the next day. Read from
    # the ledger while the change stands, and from `work_costs` once the diary deleted it with its change
    # (`diary_store._delete_changes`); a call is in one or the other, never both, because the statement that deletes it
    # is the one that keeps it. Its cost is its priced calls', and a floor where one of them had no price.
    "SELECT 'summaries', x.ref, min(x.repo), min(x.repository_id), min(x.at), sum(x.usd), bool_or(x.usd IS NULL), "
    "'account', NULL, NULL, NULL, NULL, NULL FROM ("
    "SELECT s.repository_id || ':' || s.sha AS ref, c.repo, s.repository_id, s.created_at AS at, s.cost_usd AS usd "
    "FROM summary_calls s JOIN changes c ON c.repository_id = s.repository_id AND c.sha = s.sha "
    "WHERE s.installation_id = %(iid)s AND s.key_owner = 'customer' AND " + CALL_IS_JOB + " "
    "UNION ALL "
    "SELECT w.repository_id || ':' || w.change_sha, w.repo, w.repository_id, w.at, w.cost_usd "
    "FROM work_costs w WHERE w.installation_id = %(iid)s AND w.key_owner = 'customer' AND w.kind = 'summary' "
    "AND " + WORK_IS_JOB + ") x GROUP BY x.ref) ")
#: THE FIRST MOMENT THE ACCOUNT'S WORK RAN ON ITS OWN KEY, in any repository: whose work it was and which repository the
#: reader sees do not move it, because it says what a day with nothing means for the account.
_FIRST = ("SELECT least("
          "(SELECT min(r.created_at) FROM reviews r WHERE r.installation_id = %(iid)s AND r.key_owner = 'customer' "
          "AND " + REVIEW_IS_JOB + "), "
          "(SELECT min(w.at) FROM work_costs w WHERE w.installation_id = %(iid)s AND w.key_owner = 'customer' "
          "AND " + WORK_IS_JOB + "), "
          "(SELECT min(s.created_at) FROM summary_calls s WHERE s.installation_id = %(iid)s AND s.key_owner = 'customer' "
          "AND " + CALL_IS_JOB + "))")


def _where(scope: Optional[RepoScope], repo: str, login: Optional[str]) -> tuple[str, dict]:
    """The jobs a reader reads, as one `WHERE` over `j`: the repositories they may read (`records.scope_where`'s rule, by
    GitHub's id and by name for a row with none), the one repository asked, and the one person asked."""
    where, args = "WHERE TRUE", {}
    if scope is not None:
        if not scope.ids and not scope.names:
            where += " AND FALSE"
        else:
            where += (" AND (j.repository_id = ANY(%(ids)s) OR (j.repository_id IS NULL AND lower(j.repo) = ANY(%(names)s)))")
            args.update(ids=sorted(scope.ids), names=sorted(scope.names))
    if repo:
        where += " AND j.repo = %(repo)s"
        args["repo"] = repo
    if login is not None:
        where += " AND j.who = 'person' AND lower(j.login) = lower(%(login)s)"
        args["login"] = login
    return where, args


class _Sum:
    """A sum of jobs: their known cost, how many, how many of them have no whole cost, and how many have no cost at all."""
    __slots__ = ("usd", "n", "short", "blank")

    def __init__(self) -> None:
        self.usd, self.n, self.short, self.blank = Decimal(0), 0, 0, 0

    def add(self, usd: Any, n: int, short: int, blank: int) -> None:
        self.usd += Decimal(0) if usd is None else Decimal(str(usd))
        self.n += int(n)
        self.short += int(short)
        self.blank += int(blank)

    def known(self) -> Optional[float]:
        """Dollars to the hundredth of a cent; `None` WHERE NOT ONE JOB IN IT WAS PRICED, because the sum of nothing known
        is not a measured zero. A sum of no jobs at all is: nothing ran."""
        return None if self.n and self.blank == self.n else round(float(self.usd), 4)

    def said(self) -> dict:
        """`{usd, n, at_least}`: `known`'s dollars, and whether a job in it has no whole cost."""
        return {"usd": self.known(), "n": self.n, "at_least": self.short > 0}


def _row(sums: dict) -> dict:
    """One line of a table: each kind's sum and the line's whole."""
    whole = _Sum()
    for kind in KINDS:
        whole.add(sums[kind].usd, sums[kind].n, sums[kind].short, sums[kind].blank)
    return {**{kind: sums[kind].said() for kind in KINDS}, "total": whole.said()}


def _kinds() -> dict:
    return {kind: _Sum() for kind in KINDS}


def _product(price_version: Any) -> str:
    """A review's product by the name a customer chooses between (`api_reviews.review`'s reading of its price tag)."""
    return products.ULTRA if products.review_product(price_version) == products.NAMES[products.ULTRA] else "diffox"


def read(conn: Any, installation_id: int, *, days: int, repo: str = "", scope: Optional[RepoScope] = None,
         login: Optional[str] = None) -> dict:
    """The period's costs (`days`, UTC days, the last one today), for the repositories `scope` reads (`None`: every one),
    the one `repo` names, and the one person `login` names (`None`: everybody's work). The module says what each figure is."""
    where, args = _where(scope, repo, login)
    args.update(iid=installation_id, days=days)
    first = conn.execute(_FIRST, {"iid": installation_id}).fetchone()[0]
    since, until = conn.execute(
        "SELECT ((now() - make_interval(days => %(days)s)) AT TIME ZONE 'UTC')::date, (now() AT TIME ZONE 'UTC')::date",
        {"days": days}).fetchone()
    rows = conn.execute(
        _JOBS + "SELECT (j.at AT TIME ZONE 'UTC')::date, j.kind, j.repo, j.repository_id, j.who, lower(j.login), "
        "min(j.login), j.price_version, sum(j.usd), count(DISTINCT j.ref), "
        "count(DISTINCT j.ref) FILTER (WHERE j.usd IS NULL OR j.floor), count(DISTINCT j.ref) FILTER (WHERE j.usd IS NULL) "
        "FROM jobs j " + where + " AND j.at >= now() - make_interval(days => %(days)s) "
        "GROUP BY 1, 2, 3, 4, 5, 6, 8", args).fetchall()  # noqa: S608 - built from code
    total, kinds = _Sum(), _kinds()
    by_day: dict = {}
    by_repo: dict = {}
    names: dict = {}
    logins: dict = {}
    people: dict = {}
    others = {word: _kinds() for word in OTHERS}
    made = {"diffox": _Sum(), products.ULTRA: _Sum()}
    for day, kind, name, repository_id, who, folded, shown, price_version, usd, n, short, blank in rows:
        total.add(usd, n, short, blank)
        kinds[kind].add(usd, n, short, blank)
        by_day.setdefault(day, _kinds())[kind].add(usd, n, short, blank)
        by_repo.setdefault(name, _kinds())[kind].add(usd, n, short, blank)
        if repository_id is not None:
            names[name] = int(repository_id)
        if who == PERSON:
            logins.setdefault(folded, shown)
            people.setdefault(folded, _kinds())[kind].add(usd, n, short, blank)
        else:
            others[who][kind].add(usd, n, short, blank)
        if kind == "reviews":
            made[_product(price_version)].add(usd, n, short, blank)
    here = None if first is None else first.astimezone(dt.timezone.utc).date()
    days_drawn = []
    for i in range((until - since).days + 1):
        day = since + dt.timedelta(days=i)
        on_key = here is not None and day >= here
        found = by_day.get(day)
        # A DAY'S FIGURE IS WHAT WAS PRICED IN IT, and each kind whose figure that day is at least that is named
        # (`at_least`): without the word, a day whose one review had no price would read as a day of no cost.
        days_drawn.append({"day": day.isoformat(), **{
            kind: (found[kind].known() if found is not None else 0.0) if on_key or found is not None else None
            for kind in KINDS}, "at_least": [kind for kind in KINDS if found is not None and found[kind].short]})
    before = None
    if first is not None and conn.execute(
            "SELECT %(first)s <= now() - make_interval(days => %(twice)s)",
            {"first": first, "twice": 2 * days}).fetchone()[0]:
        usd, n, short, blank = conn.execute(
            _JOBS + "SELECT sum(j.usd), count(DISTINCT j.ref), count(DISTINCT j.ref) FILTER (WHERE j.usd IS NULL OR j.floor), "
            "count(DISTINCT j.ref) FILTER (WHERE j.usd IS NULL) "
            "FROM jobs j " + where + " AND j.at >= now() - make_interval(days => %(twice)s) "
            "AND j.at < now() - make_interval(days => %(days)s)", {**args, "twice": 2 * days}).fetchone()
        previous = _Sum()
        previous.add(usd, n, short, blank)
        before = previous.said()
    dear = conn.execute(
        _JOBS + "SELECT j.ref, j.repo, j.repository_id, j.pr, j.at, j.usd, (j.usd IS NULL OR j.floor), j.price_version, "
        "j.lines, j.files FROM jobs j " + where + " AND j.kind = 'reviews' AND j.usd IS NOT NULL "
        "AND j.at >= now() - make_interval(days => %(days)s) ORDER BY j.usd DESC, j.at DESC, j.ref LIMIT %(most)s",
        {**args, "most": DEAREST}).fetchall()  # noqa: S608 - built from code
    return {
        "since": since.isoformat(),
        "until": until.isoformat(),
        "on_key_since": None if first is None else _instant(first),
        "total": total.said(),
        "kinds": {kind: kinds[kind].said() for kind in KINDS},
        "by_day": days_drawn,
        "repositories": [
            {"repository": {"repository_id": names.get(name), "full_name": name}, **_row(sums)}
            for name, sums in sorted(by_repo.items(), key=lambda item: (-sum(s.usd for s in item[1].values()), item[0]))],
        "people": [{"login": logins[folded], **_row(sums)}
                   for folded, sums in sorted(people.items(), key=lambda item: item[0])],
        **{word: _row(sums) if any(s.n for s in sums.values()) else None for word, sums in others.items()},
        "products": {name: made[name].said() for name in ("diffox", products.ULTRA)},
        "dearest": [{"review_id": ref, "repository": {"repository_id": None if rid is None else int(rid), "full_name": name},
                     "pr": int(pr), "created_at": _instant(at),
                     "product": _product(version), "usd": round(float(usd), 4), "at_least": bool(short),
                     "lines": None if lines is None else int(lines), "files": None if files is None else int(files)}
                    for ref, name, rid, pr, at, usd, short, version, lines, files in dear],
        "before": before,
    }
