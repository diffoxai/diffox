"""WHAT IS LEFT HERE (2026-12-11). The pages this module drew for the customer left with the console this server drew; the
console is the build `console_files` serves. What both consoles decided and the console's API still reads: who may read
and manage an account (`accessible_installations`, `readable`, `can_manage`), its repositories (`repository_facts`), the
first day (`first_day`), the question box (`ask_context`) and the security reads the opening page's notes come from
(`problem_facts`). The paragraphs below were written for the pages, and describe what those decisions were made for.

The customer's console: what they can see, what it costs, and the knobs they own.

WHAT IT IS (customer-panel spec 2026-09-02 §3, grown on 2026-09-03; the design of 2026-11-14 for its opening page):
sign-in, a list of the installations GitHub says the person can access, and the pages of one installation — the opening
page (`console_home`: four figures, the question box, diffox's notes), the repository's diary, Reviews (every review,
filterable by repository and ending), Findings, Güvenlik and Ayarlar
(`console_settings`, one page opened from the account menu: the repositories, the review and its limits — written by the
account's owner or an org admin, read by everyone else — and the reader's own language and theme).

🔴 OWNERSHIP IS ASKED, NEVER STORED (identity spec §3). Every request calls
`GET /user/installations` with the customer's own token; an installation that list does
not carry is a 404 here, whatever our table says. The RIGHT TO WRITE settings
is GitHub's answer too (`can_manage`): the account's own user, or an org admin.

EVERY NUMBER NAMES ITS WINDOW (`?days=7|30|90`) and its denominator, and a measurement
over nothing prints as "—". The figures come from `metrics.py`; the tables and charts
from `ui.py` and the panel's own render pieces, so the customer reads what the
operator reads, built by the same code.

`def` ROUTES except where a form is read (`async def` + `run_in_threadpool`, the
panel's pattern): a blocking call on the event loop stalls every webhook delivery
sharing the process.
"""
from __future__ import annotations

import datetime as dt
import re
import sys
from typing import Any, Callable, NamedTuple, Optional


from diffox.service import (code_scan_store, console_home, console_scan,
                            console_settings, github, products, scan_store)
from diffox.service.language import tx
# THE REVIEW PAGE'S DETAILS, NOTICE AND DURUM ARE BOTH PANELS' (premium panels S4, Task 14): they moved to `panel`, which the
# operator's review page reads them in, and keep their names here, where the console's page and its tests read them.
from diffox.service.records import REVIEW_FINDING_WHERE, REVIEW_STATUSES
# THE ALLOWLIST'S OWN CONSTANT: this file must not keep a second list of which statuses are
# allowed. `panel` above already imports `webhook`, so this adds no dependency.
from diffox.service.webhook import ALLOWED_STATUS
from diffox import pricing
from diffox.service import preferences
from diffox.service.settings import Settings, asks, code_scans, mapped_arm, scans


def _customer(session) -> dict:
    """A console session as an `actions` row's actor columns. A customer is always a
    person — `actions_customer_is_named` would refuse the row otherwise — and the stable
    `github_user_id` travels with the renamable login."""
    return {"actor_kind": "customer", "actor_login": session.login,
            "actor_github_id": int(session.github_user_id)}


#: A commit id as git writes one: forty hex digits, or sixty-four in a SHA-256 repository. Anything else is no change's address.
_CHANGE_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
#: Genel bakış's window, whatever the address says (premium panels S2; design-spec §6.5): it names "son 30 gün".
OVERVIEW_DAYS = 30


# THE ENDINGS A READER FILTERS THE REVIEWS BY, AND THE PREDICATE BEHIND THE TABLE AND ITS
# CSV, LIVE IN `records` (`REVIEW_STATUSES`, `REVIEW_STATUS_WHERE`, `reviews_where`):
# `records.review_counts_by_status` counts what each ending holds through the same
# predicate, and `records` cannot import this module. One definition, read from both sides.
#: THE ENDINGS A CUSTOMER'S LIST AND ITS SHEET ARE FILTERED BY: `REVIEW_STATUSES` without `held` and without `clean`. A finding
#: diffox kept off the pull request is not a thing the customer's pages name (2026-11-01), so no chip, no count and no address
#: selects the reviews that hold one; and `clean` reads the engine's `published`, which can disagree with the row's Posted figure
#: (`SHOWN_ON_PR`), with no chip to draw it. An old `?status=held` or `?status=clean` bookmark is a value outside this set,
#: which both routes read as no filter: the whole list, as `reviews_where` widens on any ending it does not know. ONE SET for
#: the page and the CSV. THE MARKS OF `records.REVIEW_FINDING_WHERE` JOIN THEM (the design of 2026-11-14): İncelemeler's
#: "Kritik bulgulu" and "Değişmeden birleşen" tabs, each over the findings shown on the pull request alone.
CUSTOMER_STATUSES: tuple = (tuple(s for s in REVIEW_STATUSES if s not in ("held", "clean"))
                            + tuple(REVIEW_FINDING_WHERE))


class Repository(NamedTuple):
    """One repository of an account as both consoles list it (`repository_facts`): its `name` as GitHub spells it now (the last
    review's spelling for one GitHub no longer lists), its GitHub `repository_id` (`None` for one only a review under an old
    name ever named), its `last` review, whether GitHub's list held it (`listed`) and whether that list was read whole
    (`complete`), its settings as the review acts on them (`resolved`, `preferences.resolve_row`'s), its own product as stored
    (`own_product`: `inherit`, `diffox` or `ultra`), the product a review there runs (`runs`: `products.NAMES`' key, `""` for
    diffox), the `choice` that decided it (`products.choose`'s), whether the DEPLOYMENT decides it (`mapped`) and whether the
    code switch names the repository (`scan_offered`)."""
    name: str
    repository_id: Optional[int]
    last: Optional[dt.datetime]
    listed: bool
    complete: bool
    resolved: preferences.ReviewPreferences
    own_product: str
    runs: str
    choice: Any
    mapped: bool
    scan_offered: bool


def runs_as(choice: Any) -> str:
    """What a review on `choice` (`products.choose`'s) runs as, by `products.NAMES`' key: `ultra`, or `""` for diffox."""
    return products.ULTRA if pricing.book_for_arm(choice.arm).mode == products.ULTRA else ""


def repository_facts(listed: "tuple | None", reviewed: list, stored_row: tuple, settings: Settings) -> list:
    """DEPOLAR'S REPOSITORIES (premium panels S3, Task 9; spec §5.1), as `Repository`s: GitHub's list of what the reader may
    reach, joined with what was reviewed and what the account stored — MATCHED BY GITHUB'S ID, which survives a rename — and
    the repositories only a review or a stored choice names, newest review first. Today's console draws them
    (`repository_rows`) and the API answers them (`api_settings`), so the two cannot list one account differently.

    `listed` is `github.installation_repositories`' answer: `None` when the list was not read, else `(repositories, cut)`.
    `reviewed` is `metrics.reviewed_repositories`' (name, id, reviews, last) and `stored_row` `preferences.account_row`'s.

    A repository GitHub lists is the SAME REPOSITORY as a review recorded under its id, or — for a review from before ids were
    recorded — under its name, or under the name its settings were stored with before it was renamed; its last review is the
    newest of those. One GitHub does not list (the list failed, or no longer holds it) is joined the same way by the id its
    reviews or its stored choice carry, so a review from before ids and one after are one row and not two of one name. One
    only a review or a stored choice names is "not accessible any more" only when the list was read WHOLE (`complete`) and
    does not hold it — a list that failed or was cut does not say a repository is gone. What each repository carries is `preferences.resolve_row`'s, the one derivation the review itself acts on:
    its switch is whether its pull-request ceiling is above zero, its own product what the stored choice names, and its
    effective line what `products.choose` runs it as, with whose setting decided it."""
    repositories, cut = listed if listed is not None else ([], False)
    complete = listed is not None and not cut
    stored = (stored_row[2] or {}) if stored_row else {}
    found: dict = {}          # key -> {"name", "id", "last", "listed"}
    by_name: dict = {}        # a lower-cased name -> the key of the repository it names
    for item in repositories:
        found[item["id"]] = {"name": item["full_name"], "id": item["id"], "last": None, "listed": True}
        by_name[item["full_name"].lower()] = item["id"]
    # THE NAME A STORED CHOICE WAS MADE UNDER NAMES THE SAME REPOSITORY AFTER A RENAME: its id says which.
    for key, own in stored.items():
        rid = own.get("repository_id")
        if rid in found:
            by_name.setdefault(str(own.get("repository", key)).lower(), rid)

    def place(name: str, rid: "int | None"):
        """The row a repository (a name and maybe an id) belongs to, made when none yet names it. A row placed BY ITS ID
        ANSWERS TO ITS NAME TOO, listed or not, so a review from before ids were recorded — or a choice stored under the name
        alone — joins it instead of drawing a second row of the same name."""
        if rid is not None:
            by_name.setdefault(name.lower(), rid)
            return found.setdefault(rid, {"name": name, "id": rid, "last": None, "listed": False})
        if name.lower() in by_name:
            return found[by_name[name.lower()]]
        return found.setdefault(name.lower(), {"name": name, "id": None, "last": None, "listed": False})

    def _rid(value) -> "int | None":
        return value if isinstance(value, int) and value > 0 else None

    # EVERY ID BEFORE ANY NAME (a stable sort: the reviews newest first, then the stored choices): a name-only entry is placed
    # once every repository it could be is, whichever of the two was reviewed last.
    entries = ([(str(name), _rid(rid), last) for name, rid, _n, last in reviewed]
               + [(str(own.get("repository", key)), _rid(own.get("repository_id")), None) for key, own in stored.items()])
    for name, rid, last in sorted(entries, key=lambda entry: entry[1] is None):
        row = place(name, rid)
        if last is not None:
            row["last"] = last if row["last"] is None or last > row["last"] else row["last"]
    out = []
    for row in found.values():
        try:
            resolved = preferences.resolve_row(stored_row, row["name"], repository_id=row["id"])
        except ValueError:
            # A NAME NO REPOSITORY CAN HAVE (`preferences.repository_name`), which a review or a stored choice was recorded
            # under, has no settings to draw: the row is left out, and the journal says which, so it is not lost silently.
            print(f"diffox: Depolar left out {row['name']!r}, which is not an owner/name repository", file=sys.stderr)
            continue
        own_product = ("inherit" if resolved.sources["product"] != "repository"
                       else "diffox" if resolved.explicit_diffox else (resolved.product or "inherit"))
        choice = preferences.choose(resolved, settings, row["name"])
        out.append(Repository(
            name=row["name"], repository_id=row["id"], last=row["last"], listed=row["listed"], complete=complete,
            resolved=resolved, own_product=own_product,
            runs=runs_as(choice), choice=choice,
            mapped=mapped_arm(settings, row["name"]) is not None, scan_offered=code_scans(settings, row["name"])))
    return sorted(out, key=lambda r: (r.last is None, -r.last.timestamp() if r.last is not None else 0.0, r.name.lower()))


def repository_rows(listed: "tuple | None", reviewed: list, stored_row: tuple, settings: Settings, *,
                    listed_only: bool = False) -> list:
    """DEPOLAR'S ROWS, as `console_settings.RepoRow`s: `repository_facts`' repositories in its order, each with the lines the
    page draws. A repository can be set (`accessible`) when GitHub lists it, or when its list was not read whole and so cannot
    say it is gone. `listed_only` keeps the ones GitHub's list holds and no other: a reader who does not manage the account
    is shown only the repositories GitHub shows them (`records.reader_scope`'s rule; the API's list does the same)."""
    out = []
    for repo in repository_facts(listed, reviewed, stored_row, settings):
        if listed_only and not repo.listed:
            continue
        value = products.NAMES[repo.runs]
        source = tx("Repository setting") if repo.resolved.sources["product"] == "repository" else tx("Account setting")
        if repo.mapped:
            # A MAPPED REPOSITORY'S PRODUCT CARRIES NO SOURCE: the operator's policy is not a setting this reader has.
            line = tx("Effective: {value}", value=value)
        elif repo.choice.ultra_off:
            # `ultra_off` IS A BOX DEFAULT NO ULTRA BOOK PRICES, so what runs is diffox.
            line = console_settings.ultra_off_sentence()
        else:
            line = tx("Effective: {value} · {source}", value=value, source=source)
        out.append(console_settings.RepoRow(
            name=repo.name, repository_id=repo.repository_id, last=repo.last, automatic=repo.resolved.per_pr_cap != 0,
            product=repo.own_product, effective=line, mapped=repo.mapped, accessible=repo.listed or not repo.complete,
            code_scan=repo.resolved.code_scan if repo.scan_offered else None,
            skip=preferences.SKIP_BRANCH_SEPARATOR.join(repo.resolved.skip_branches)))
    return out


def accessible_installations(token: str, github_request=github.request) -> dict[int, dict]:
    """`{installation_id: {"login", "type", "members"}}` for what GitHub lets this token see.

    `members` IS WHAT THE INSTALLATION'S OWNER ACCEPTED of the App's "Members" permission —
    its level (`"read"`) once accepted, `""` while `permissions` arrive without it. An
    installation's `permissions` are its own grant, not the App's request: a permission the
    App adds reaches an installation only when its owner accepts it, and GitHub leaves a
    permission it did not grant out rather than sending it empty. `readable` checks
    membership for every organization, regardless of this grant.

    `None` WHEN WHAT WAS ACCEPTED IS UNKNOWN: `permissions` that did not arrive as an
    object (absent, `null`, anything else), or a "members" entry that is not a level
    (`null`, empty, not a string). GitHub's schema requires the object and gives the level
    as `read` or `write`, so none of these says "not accepted". The grant is metadata;
    it never establishes that this person is a member.

    One page of 100: an account with more installations than that is not a customer
    this console has met, and a second page is a `next_cursor` the caller may follow
    when one appears.
    """
    _, body = github_request("GET", "/user/installations?per_page=100", token=token)
    out: dict[int, dict] = {}
    for item in body.get("installations") or []:
        account = item.get("account") or {}
        granted = item.get("permissions")
        if not isinstance(granted, dict):
            members = None
        elif "members" not in granted:
            members = ""
        else:
            level = granted["members"]
            members = level if isinstance(level, str) and level else None
        try:
            out[int(item["id"])] = {"login": str(account.get("login") or ""),
                                    "type": str(account.get("type") or ""),
                                    "members": members}
        except (KeyError, TypeError, ValueError):
            continue
    return out


#: The kinds of account this console reads and manages: a person's, and an organization's.
#: `readable` and `can_manage` both refuse every other kind from this one list — an
#: enterprise installation, or one whose type did not arrive, is not a third rule to guess at.
_KINDS = ("User", "Organization")

#: The organization roles that READ: its members, admins among them. GitHub's third role,
#: `billing_manager`, manages the organization's bill, is not a member and needs no
#: repository access — one who is also an outside collaborator on a single repository is
#: listed the installation, and must not read every repository's reviews through it.
_READERS = ("admin", "member")


def _org_role(session, org: str, github_request) -> "str | None":
    """This person's role in `org` while their membership is active, else `None`.

    `GET /user/memberships/orgs/{org}`, which GitHub serves a GitHub App's user token only
    where the organization's installation accepted the "Members" permission. `readable`
    asks it once per organization per request; `can_manage` reads what it resolved.

    `None` IS GITHUB'S ANSWER, NEVER THE LACK OF ONE: a 404 is "not a member" (an outside
    collaborator), a 403 that is not a rate limit is GitHub refusing to vouch for this
    person there (a policy such as SAML or an IP allow list), and a membership whose
    `state` is not `active` (`pending` is an invitation) is not one. A question that got
    no answer RAISES: a 5xx, a dropped connection, a rate limit (a 403 too, told apart by
    `github.RateLimited`) — and a 200 whose `state` or `role` is not a value (absent,
    `null`, empty). GitHub's schema (`org-membership`) requires both, as strings, on every
    membership, pending included, so such a 200 says no more than one the client cannot
    read and raises on. Each used to read as "not a member", the 404 a stranger gets.

    A VALUE IS AN ANSWER EVEN WHEN IT IS NEW: a `state` other than `active` is not a
    membership, and a `role` `readable` does not name (`_READERS`) does not read."""
    try:
        status, body = github_request("GET", f"/user/memberships/orgs/{org}",
                                      token=session.token)
    except github.GitHubError as exc:
        if exc.status in (403, 404) and not isinstance(exc, github.RateLimited):
            return None
        raise
    state, role = body.get("state"), body.get("role")
    if not (isinstance(state, str) and state and isinstance(role, str) and role):
        raise github.GitHubError(f"GET /user/memberships/orgs/{org} answered {status} "
                                 "without its state or role", status=status)
    return role if state == "active" else None


def can_manage(session, installation_id: int, accessible: dict) -> bool:
    """May this person change this installation's settings. A
    user-account installation belongs to that user; an organization's is managed by its
    admins. Members read.

    THE ROLE `readable` RESOLVED, AND NOTHING ELSE: `accessible` is `readable`'s answer,
    and an organization it asked and kept carries the role GitHub gave — one of
    `_READERS`, since any other is not kept at all. So this asks GitHub nothing
    — one question per request, two halves reading its one answer. An organization that
    carries no role (one that has not accepted "Members", where GitHub refuses the
    question) is `False`, as it has been all along: nobody pays on a guess."""
    meta = accessible.get(installation_id)
    if meta is None or meta["type"] not in _KINDS:
        return False
    if meta["type"] == "User":
        return meta["login"] == session.login
    return "role" in meta and meta["role"] == "admin"


def readable(session, accessible: dict, github_request=github.request) -> dict:
    """The installations this person may READ: what GitHub lists, less the personal
    accounts that are not theirs and the organizations GitHub does not vouch for them in.

    🔴 GITHUB'S LIST IS "YOU REACH ONE OF ITS REPOSITORIES", NOT "IT IS YOURS".
    `GET /user/installations` answers every installation in which the token has explicit
    access to ANY repository — a collaborator on one repository of somebody's personal
    account included — and this console read the list as the right to see all of it: the
    account's reviews, findings, file paths and balance, across repositories GitHub
    itself would refuse that person (2026-09-21 audit). A personal account has no members,
    so its reader is its owner — `can_manage`'s rule for its money, one line up, applied
    to its reading.

    AN ORGANIZATION IS READ BY ITS MEMBERS — the identity spec's rule, "a member reads" —
    where its installation accepted the App's "Members" permission: `_org_role` answers
    whether this person is one (`_READERS`: a member or an admin, not a billing manager),
    and an outside collaborator on one repository is not read at all. The role rides with
    the installation, and `can_manage` reads it: it has no way to ask GitHub again. A
    question GitHub did not answer raises out of here rather than reading as "not a
    member" — `_who_and_what` turns it into the 503 a failed list gets.

    AN ORGANIZATION THAT HAS NOT ACCEPTED MEMBERS MUST ACCEPT IT BEFORE THIS DOOR OPENS.
    GitHub's refusal to establish membership cannot authorize an account-wide read: an
    outside collaborator on one repository would otherwise see every repository's source
    and findings indefinitely while the permission remained unaccepted.

    AND ONLY `_KINDS` ARE READ: "not personal, therefore open" showed an account of any
    other kind to whoever GitHub listed it to.
    """
    out: dict = {}
    for iid, meta in accessible.items():
        if meta["type"] not in _KINDS:
            continue
        if meta["type"] == "User":
            if meta["login"] == session.login:
                out[iid] = meta
            continue
        role = _org_role(session, meta["login"], github_request)
        if role in _READERS:
            out[iid] = dict(meta, role=role)
    return out


def _ever_reviewed(conn, installation_id: int) -> int:
    """How many reviews this installation has EVER FINISHED — not the window's count. The
    window says what happened lately; this says whether the dashboard has anything to
    stand on at all, which is the question a new account's first page has to answer.

    🔴 `completed`, AND AN ATTEMPT IS NOT HISTORY. This counted every row, so one review
    that crashed or is still running flipped a brand-new account off its state page and
    onto a dashboard of empty figures — the exact page the state card exists to replace,
    reached by the exact event most likely on a first pull request. A row is written when
    the review is QUEUED, so the unfinished state is the ordinary one for a minute or two
    rather than an edge case.

    A PARTIAL REVIEW STILL COUNTS: an agent did not run, but a summary reached the pull
    request and the figures have something to describe.
    """
    return int(conn.execute(
        "SELECT count(*) FROM reviews WHERE installation_id = %s AND completed",
        (installation_id,)).fetchone()[0])


def _reviewing_now(conn, installation_id: int) -> bool:
    """Whether a review of this installation is under way: a row that has neither completed nor been settled without one —
    `metrics.totals`' own `running`, and the ending İncelemeler's row words "running" (`records.review_ending`). The
    opening page's first day reads it: before the first review has FINISHED (`_ever_reviewed`), is one being read."""
    return bool(conn.execute(
        "SELECT EXISTS (SELECT 1 FROM reviews WHERE installation_id = %s AND NOT completed "
        "AND funnel->>'settled' IS NULL)", (installation_id,)).fetchone()[0])


def _window_before_on_record(installed_at: Any, now: dt.datetime, days: int) -> bool:
    """Whether the `days` before the page's window are a period the account was here for IN FULL, so a count over them is a
    reading and not the absence of one: it was installed on or before the day that window began. The diary's own rule for a
    comparison (`console_diary`: "against a period the diary does not hold in full … is not made"), asked of the account.
    A count over a time the account was not installed is not zero pull requests reviewed; it is no measurement, and the
    opening page then draws no change. An installation date that cannot be read is not an old one."""
    return isinstance(installed_at, dt.datetime) and installed_at <= now - dt.timedelta(days=2 * int(days))


def _picker_order(repos: list, last_asked: dict) -> list:
    """The question box's repositories in the order its picker offers them (the design's decision 6), as names: the one
    this person asked about last first, then the others they asked about by their last question, then the ones they never
    asked about, by name. `repos` are the ones they may ask about (`diary_access.Repo`), `last_asked`
    `ask_store.last_asked`'s answer, by repository id. THE FIRST IS THE ONE THE BOX OPENS ON."""
    asked = sorted((r for r in repos if r.id in last_asked), key=lambda r: last_asked[r.id], reverse=True)
    never = sorted((r for r in repos if r.id not in last_asked), key=lambda r: (r.full_name.casefold(), r.id))
    return [r.full_name for r in asked + never]


def scannable(settings: Settings, visible: Any, repository_id: int) -> Any:
    """The repository whose security report a reader may see (`diary_access.Repo`): one GitHub shows them (`visible`) that the
    scan switch names — or `None`, for a list GitHub did not give as for any other. Both consoles' reports and writes ask it."""
    if visible is None:
        return None
    return next((r for r in visible.repos if r.id == repository_id and scans(settings, r.full_name)), None)


def _security_read(conn, settings: Settings, installation_id: int, visible: Any, status: Any) -> tuple:
    """`(rows, code)`: what the security checks say of the repositories this reader sees, read ONCE for the two pages that
    draw it — Güvenlik and the opening page's notes — so they cannot count two sets.

    `rows` are `(repository_id, full_name, scan_store.Latest)` for the repositories the scan switch names
    (`settings.scans`), in an allowed account, by name; `code` is `code_scan_store.latest` for those among them the code
    scan's switch names (`settings.code_scans`, which asks `scans` too, so a subset), keyed by repository id. A finding a
    rule flagged at its place is the rules' to draw, so the code scan's count leaves it out as the report's section does
    (`scan_store.agent_places`). Nothing for a list GitHub did not give, and nothing for an account that is not allowed."""
    scannable = ([r for r in visible.repos if scans(settings, r.full_name)]
                 if visible is not None and status == ALLOWED_STATUS else [])
    if not scannable:
        return [], {}
    latest = scan_store.latest(conn, installation_id, [r.id for r in scannable])
    rows = [(r.id, r.full_name, latest[r.id]) for r in sorted(scannable, key=lambda r: r.full_name.lower())]
    coded = [r for r in scannable if code_scans(settings, r.full_name)]
    if not coded:
        return rows, {}
    checked = {r.id: latest[r.id].done.scan_id for r in coded if latest[r.id].done is not None}
    flagged = scan_store.agent_places(conn, list(checked.values()))
    return rows, code_scan_store.latest(conn, installation_id, [r.id for r in coded],
                                        twins={rid: flagged.get(sid, ()) for rid, sid in checked.items()})


def problem_facts(conn, installation_id: int, rows: list, code: dict) -> list:
    """The opening page's security notes as facts (`console_scan.ProblemFact`): one per repository whose latest checks left a
    problem open, the heaviest repository first (`console_scan.worst_open`, read from the rows already in hand), each read
    from that repository's own report (`console_scan.problem_fact`). AT MOST `console_home.NOTES_MOST` REPORTS ARE OPENED:
    the page draws no more cards than that, whatever the account's size. The page words them (`console_scan.problem_note`)
    and the API answers them (`api_home`)."""
    found = [(console_scan.worst_open(latest, code[rid] if rid in code else None), name, rid) for rid, name, latest in rows]
    # A STABLE SORT: at one weight the repositories keep the order of `rows`, by name.
    worst_first = sorted((row for row in found if row[0] is not None),
                         key=lambda row: console_scan.severities().index(row[0]))
    out = []
    for _worst, name, rid in worst_first[:console_home.NOTES_MOST]:
        scan, items = scan_store.report(conn, installation_id, rid)
        code_scan, findings = code_scan_store.report(conn, installation_id, rid) if rid in code else (None, [])
        fact = console_scan.problem_fact(name, rid, scan=scan, items=items, code_scan=code_scan, findings=findings)
        if fact is not None:
            out.append(fact)
    return out


#: `band_for(private)` USED TO LIVE HERE AND IS REMOVED BY DECISION, not an oversight
#: (one mode, never stored). There was one price
#: quoted per book, and since 2026-10-05 no customer surface quotes one at all: the customer
#: is told what they pay, never the rule (`test_no_console_string_carries_the_price_rule`).


#: HOW LONG A PENDING ROW IS "BEING SET UP" RATHER THAN "WAITING", in seconds, and how
#: often its page asks again.
#:
#: 🔴 THE WAITING LIST WAS A STATUS RECORDED IN PROSE THAT IS A FUNCTION OF CONFIGURATION
#: (`CLAUDE.md`). Every page below said "you're on the waiting list — we enable accounts
#: by hand, usually within a day", which was the truth until `Settings.open_signup` was
#: turned on: since then `handler._admit` admits a new installation by itself, a moment
#: after GitHub's delivery, and the sentence was read by exactly the person it was no
#: longer true for — somebody who installed the App seconds ago.
#:
#: SO THE WORDS ASK THE SETTING, AND THE ROW'S AGE. Door open and the row younger than
#: this: the account is being set up, and the page reloads until it is. Door closed, OR the
#: row older: the old sentence, which is then true again — a gate that did not finish
#: (`_admit`: "a lookup that fails … leave it `pending`") leaves the row for the
#: operator's hand, and that IS by hand, usually within a day. The bound is generous on
#: purpose: admission is one queued job and one GitHub call, and a row that outlived two
#: minutes of it is not going to be finished by a reload.
SETTING_UP_S = 120


def setting_up(settings: Settings, status: Any, installed_at: Any, now: dt.datetime) -> bool:
    """Is this pending installation one the open door is admitting right now?

    AN AGE THAT CANNOT BE READ IS NOT YOUNG, and neither is one in the future: both fall
    back to the waiting list's sentence, which promises less. A reload loop on a row whose
    clock nobody can read would be a page that never says anything else.
    """
    if not settings.open_signup or status != "pending" or not isinstance(installed_at, dt.datetime):
        return False
    age = (now - installed_at).total_seconds()
    return 0 <= age < SETTING_UP_S


#: `_agent_of` USED TO LIVE HERE and moved to `comment/badges.py` as `agent_of` (plan 2, PF4):
#: the operator's review page names agents too, and `panel` cannot import this module. One
#: function, imported above by both consoles.

#: `_kpis`/`_outcomes` USED TO LIVE HERE and are removed by decision, not an oversight
#: (R4, plan 2 task 5). `_kpis` was the pre-design-E 4-tile strip shared by the overview and this list
#: page; Task 4 replaced its use on the overview with a figures row of its own (the overview's metrics are
#: `console_overview`'s from premium panels S2, Task 9, until it left on 2026-12-11), and this task replaced its last caller, the list
#: page's tops strip — which left in its turn with the list's tiles (premium panels S3, Task 11: one summary line).
#: `_outcomes` drew median time / time to merge / addressed under the list page only — the
#: design's `all` screen has no such block (the per-installation Overview carried the same
#: figures via `_pace_card` then, and its Usage page carries them in its daily card's foot now (`_pace`),
#: Derli Toplu task 12/13), so Outcomes leaves this page rather than moving.


# ---- the overview, design E (plan 2, task 4) ----------------------------------------------------
#
# ONE WINDOW. Every figure these cards print is read over the `days` `_one` resolved, and the
# previous period is `metrics.totals(days=days, before=days)` — the function's own comparison
# window, never a second query. A figure that belongs to another span says which: today's and this
# week's runs (a calendar day and a calendar week).


# KULLANIM LEFT THE CONSOLE AS A PAGE OF ITS OWN (the design of 2026-11-14, slice 7), and the page of money it was folded
# into left with the checkout (cleanup 8c of the own-key program). Reviews and findings have pages of their own.


class FirstDay(NamedTuple):
    """THE FIRST DAY'S STATES, decided once for both consoles (`_home_page` words them, `api_home` answers them), for an
    account none of whose reviews has finished: how many repositories GitHub shows the reader here (`None` when it did not
    say), whether a review is under way, whether the account is on, the security checks done of the repositories they read
    (`(done, of)`, `None` where they read none) and whether one is running, how many of the reader's repositories are
    reviewed on their own (`(own, of)`, `None` without the list), whether a code scan can be started, whether the reader
    must store a key and may (`add_key`), and whether the account is held for its key."""
    repositories: Optional[int]
    reviewing: bool
    allowed: bool
    checked: Optional[tuple]
    checking: bool
    automatic: Optional[tuple]
    scan: bool
    add_key: bool
    waits_for_key: bool


def first_day(settings: Settings, visible: Any, *, status: Any, rows: list, code: dict, reviewing: bool, stored: Any,
              manager: bool, keyed: bool) -> FirstDay:
    """`FirstDay` from what a page read: `rows` and `code` are `_security_read`'s, `stored` the account's switches
    (`preferences.account_row`), read through `repository_rows`, the one derivation Depolar's switches are drawn from."""
    automatic = None
    if visible is not None and visible.repos:
        listed = ([{"id": r.id, "full_name": r.full_name} for r in visible.repos], visible.cut)
        mine = [r for r in repository_rows(listed, [], stored, settings) if r.repository_id in visible.ids]
        automatic = (sum(1 for r in mine if r.automatic), len(mine))
    checked = (sum(1 for _rid, _name, latest in rows if latest.done is not None), len(rows)) if rows else None
    return FirstDay(repositories=len(visible.repos) if visible is not None else None, reviewing=reviewing,
                    allowed=status == ALLOWED_STATUS, checked=checked,
                    checking=any(latest.waiting for _rid, _name, latest in rows), automatic=automatic, scan=bool(code),
                    add_key=manager and not keyed, waits_for_key=not keyed)


def askable(settings: Settings, visible: Any) -> Optional[list]:
    """THE REPOSITORIES A READER MAY ASK ABOUT HERE, one rule for both consoles: those GitHub shows them (`visible`) that the
    ask switch names (`settings.asks`), or `None` when GitHub did not list theirs. Whether the account is on is the asking's
    to say (`ask_context`, the question's door); a conversation already held stays readable while it is off."""
    if visible is None:
        return None
    return [r for r in visible.repos if asks(settings, r.full_name)]


class AskContext(NamedTuple):
    """THE QUESTION BOX AS BOTH CONSOLES DECIDE IT: the repositories it may ask about in its picker's order
    (`diary_access.Repo`; the first is the one it opens on), whether it starts a code scan (`_scan_hint`), and its
    suggestions as codes (`SUGGESTIONS`), at most `console_home.CHIPS_MOST`."""
    repositories: list
    scan_hint: bool
    suggestions: tuple


def ask_context(settings: Settings, visible: Any, *, status: Any, last_asked: Callable[[], dict],
                ever: bool) -> Optional[AskContext]:
    """The box for the reader of `visible`, or `None` where they may ask about nothing: the repositories they see that the
    switch names (`settings.asks`), in an allowed account, ordered by `last_asked()` (`ask_store.last_asked`, asked only when
    there is a repository to order) — the one they asked about last first (`_picker_order`). An account with no review yet
    is offered what a newcomer asks; the last suggestion is the scan's command where the box starts a scan, else one more
    question."""
    offered = (askable(settings, visible) or []) if status == ALLOWED_STATUS else []
    if not offered:
        return None
    by_name = {r.full_name: r for r in offered}
    names = _picker_order(offered, last_asked())
    hint = _scan_hint(settings, names)
    suggestions = ["what_changed", "what_it_does"] if ever else ["what_it_does", "newcomer"]
    if hint:
        suggestions.append("scan_code")
    elif ever:
        suggestions.append("newcomer")
    return AskContext([by_name[n] for n in names], hint, tuple(suggestions[:console_home.CHIPS_MOST]))


def _scan_hint(settings: Settings, names) -> bool:
    """Whether the question box says it takes the scan command: only where the command
    starts a scan for EVERY REPOSITORY ITS CHOOSER OFFERS (`code_scans`, the test the box's door asks). The placeholder is
    drawn once and does not follow the chooser, so a hint judged by the one repository the page opens on would promise a
    scan for another the reader picks, whose words the door then puts to the model. One rule for
    the overview's box and the conversations page's."""
    return all(code_scans(settings, n) for n in names)


def _sorted_accessible(accessible: "dict | None") -> list:
    """`accessible.items()`, sorted by login (case-insensitively) — the one ordering the
    rail (`_nav`), the account menu (`_shell`) and the search page's scope sentence
    (`_scope_sentence`) all read, hand-copied three times before (fix round 1) and one
    definition since: a customer must not see the same set of accounts in a different
    order on two of this console's own pages. `None` is read as `{}` — the rail's own call
    site can run before `accessible` is resolved."""
    return sorted((accessible or {}).items(), key=lambda kv: str(kv[1].get("login", "")).lower())


# ---- search: which accounts it reads (premium panels S3, Task 12) -----------------------------------------------------
