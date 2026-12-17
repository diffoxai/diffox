"""The control surface: admit an installation, read the practice back, set the two knobs.

🔴 WHY IT EXISTS. Admitting an installation was `ssh` plus
`diffox-installations --set <id> allowed` — fine for the one installation this service
has ever had, and the literal blocker to the second. A customer cannot be let in by a
command that only runs on the operator's laptop.

WHAT IT IS NOT. The review is consumed in the pull request and always will be; nobody
opens a dashboard to read a code review. So the pages here are a CONTROL surface — admit,
observe, configure — and every finding stays where it is delivered. The nearest published
comparison writes the same line into its own product record: *"The app is the control
surface, never the delivery surface."*

NO OAUTH IN THIS ROUND, DELIBERATELY. A customer login means sessions, a callback, state
and cookies: the largest new piece in the whole idea, and a new attack surface on a box
that today accepts nothing but a signed webhook. The customer VIEW is built now and
rendered under the operator's own credentials, so the operator can see exactly what a
customer would. When a second reader arrives a login goes in FRONT of the same page and
nothing built here is thrown away.

WHAT GUARDS IT, and why two things rather than one:

- **Basic auth** on every route, compared with `compare_digest`. It is what a browser
  can hold without this module growing a session.
- **The token again, in the form**, on every write. A browser attaches stored
  credentials to a cross-site form submission, so Basic auth ALONE would let any page
  anywhere blocklist a paying customer with one hidden form. The field is knowable only
  to the page that rendered it, which is the page that already authenticated.
"""
from __future__ import annotations

import base64
import datetime as dt
import binascii
import hashlib
import hmac
import html
import itertools
import re
import secrets
import sys
import threading
import time
from collections import Counter, deque
from typing import Any, Callable, ContextManager, Mapping, NamedTuple, Optional
from urllib.parse import parse_qsl, quote, urlencode

import psycopg
from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

# THE AGENT'S NAME FOR A LENS, the one function both consoles and the shield on GitHub read
# (plan 2, PF4). Beside the roster it resolves through, which imports no service module.
# AND THE CUSTOMER'S WORD FOR A STORED SEVERITY, beside the shield that draws the same word (task
# 8b): it was defined here, where `records` and `metrics` — which count by it — could not reach it.
from diffox.comment import i18n
from diffox.comment.badges import (AGENTS, BLOCKING, SUGGESTION, agent_of, lost_reading, named_list,
                                   review_has_agents, severity_word)
from diffox.comment.badges import category_word as badge_category_word
from diffox.service.bill import Bill
# A SETTLED REVIEW'S WORDS ARE THE LEAF'S (premium panels S4, Task 9): the operator's records search words one too, and a
# leaf may not import this module; bound here under the name the console and the tests read.
from diffox.service.console_reviews import ReviewRow, settled_word
from diffox.service.db import connect as default_connect
from diffox.service.records import (AUTO_PAUSE_AFTER_REVIEWED_COMMITS,
                                    approve, findings_for,
                                    held_back, payments_for, release_waiting, review_ending, review_for,
                                    runs_in_window)
from diffox.service.records import STATUSES
from diffox.service import records as _records
from diffox.service.settings import Settings, mapped_arm
from diffox.service import (account_menu, admin_account, admin_audit, admin_crashes, admin_customers, admin_feedback,
                            admin_growth, admin_models, admin_overview, admin_queue, admin_reviews,
                            admin_search, admin_traffic, console_reviews, console_settings, crash_reports, delivery_words,
                            hold_words, flash, fmt, growth, kit, language, metrics, posted, preferences, products,
                            reconcile, site_plugin, traffic_page, ui)
from diffox.service import queue as _queue
from diffox.service import states as _states
from diffox.service.language import tx
from diffox.look.labels import is_unit_label

#: 🔴 THE BROWSER SHOWS THIS, so it is the shipped name and not the internal one. It read
#: `vipuna` until 2026-08-31 — the App had been renamed a day earlier and the password
#: box went on naming the old product to every operator who opened it.
_REALM = 'Basic realm="diffox"'


#: 🔴 THE SET IS IMPORTED AND NOT RETYPED. `records.STATUSES` is what the rest of the
#: service means by an installation status, and `webhook` decides whether to review at
#: all by comparing against `ALLOWED_STATUS` from that same vocabulary. A second list
#: here would be a gate searching a different set from the value it selects — the defect
#: `CLAUDE.md` records as found four times in one file family.
_SETTABLE = STATUSES
#: `_set_status`'s third outcome, beside 0 (no such installation) and 1 (written): the
#: block was refused because the confirmation did not name the account. A sentinel and not
#: an exception because the write runs in a threadpool and the route maps outcomes to
#: status codes in one place.
_UNNAMED = -1
#: `_set_status`'s fourth: `allowed` was asked of an installation GitHub uninstalled, which the writer refuses
#: (`records.InstallationGone`, premium panels S4, Task 18, defect 2).
_GONE = -2
#: `_set_status`'s fifth: the form carried the standing it was drawn from (`expect`) and the row is in another now, so the writer
#: moved nothing (`records.StandingChanged`, premium panels S4, final review M4).
_CHANGED = -3


def _e(value: Any) -> str:
    """Anything, as text that is text and not markup.

    🔴 AN ACCOUNT LOGIN AND A REPOSITORY NAME ARE CHOSEN BY THEIR OWNER. They arrive here
    from the database, which got them from GitHub, and they go into HTML — the one place
    a name someone else picked becomes a program. `quote=True` because these also land in
    attribute position.
    """
    return html.escape("" if value is None else str(value), quote=True)


#: The rail's pages that title themselves by `language`'s keys, resolved when a page renders (`_view_label`).
_VIEWS = {"installations": "nav.installations", "queue": "nav.queue"}

#: THE INSTALLATION OVERVIEW'S OLD SECOND-LEVEL VIEWS WHOSE CONTENT IS DEPOLAR'S (premium panels S4, Task 16): the
#: repositories' table and "What the agents found", whose quality figures are its card's foot. Each address is a 303 to
#: `?tab=repos` (`_one`), as `?view=stages` is to Özet's own card (Task 13); any other `?view=` is Özet.
_DEPOLAR_VIEWS = ("repos", "breakdown")


#: THE OVERVIEW'S ADDRESSES (Derli Toplu, 2026-09-24; premium panels S4, Tasks 8 and 9): Genel bakış, Etkinlik — and
#: `accounts`, an old address whose figures and columns are Etkinlik's now, which `_fleet_page` answers with a 303 there. First
#: entry is the default, so an unknown `?view=` lands on a real page rather than a blank one.
_FLEET_VIEWS = ("summary", "accounts", "activity")


def _fleet_view(asked: str) -> str:
    return asked if asked in _FLEET_VIEWS else _FLEET_VIEWS[0]


def _view_label(view: str) -> str:
    return language.t(_VIEWS[view])


def _nav(base: str, current: str, waiting: Optional[int] = None, days: int = 30,
         attention: Optional[int] = None) -> list:
    """The operator's sidebar, one run with no group headings (the design of 2026-11-14 draws none): Genel bakış,
    the two that carry work (İş kuyruğu, Müşteriler), the business views, then Feedback and Audit — under the rows'
    own names ("Customers", "Profitability", "Model costs", "Feedback", "Audit"). The rows' names are `tx`, NOT the `nav.*` keys where those are also each page's own title
    ("What came back", "Models"): the design names a page in the sidebar differently from the heading it opens on.
    Growth keeps its own twelve-week scope and Müşteriler reads its own thirty days (`admin_customers.DAYS`, premium panels
    S4, Task 10); the other business views carry `days`. No search row here: the frame draws the one above the
    sections (`ui.page`).

    THE SAME SIDEBAR INSIDE AN ACCOUNT (panels-2026-10-08): the account's own tabs are its page's tab row
    (`admin_account.tabs`), with "Customers" lit here.

    TRAFFIC HAS ITS OWN ADDRESS (premium panels S6, D27): its row links `/admin/traffic` on the period the reader chose
    (`days`, as the other business pages that read one), and is lit there (`current == "traffic"`); Growth is lit on its
    own views alone.

    COUNTS (call: a count and its list search the same set), each read by `_shell` on every operator page. Customers
    counts the installations waiting for approval (`waiting`, `records.waiting_installations`), the set the customers page's
    own Onay bekleyen chip counts: both read `records.is_waiting`, the one derivation. İş kuyruğu counts what needs a hand (`attention`, `metrics.attention_count`), the set its
    first tab, El atılacak, lists — the stranded deliveries included, which the `failed_week` it once carried left out
    (premium panels S4). `None` is a count nobody could read, and draws "—" with the sentence that says so: never a 0 in its place, and never the
    nothing of an empty queue.

    KÂRLILIK IS NO ROW (step 6 of the own-key program, PR 4): work on an own key is billed nothing, so what it weighs —
    billing against cost — is history. Its address still answers, for that history."""
    return [
        # "ANA SAYFA", NOT THE PAGE'S OWN NAME (the design of 2026-11-14): the row is the way home from every page, and the
        # page it opens is titled for what it holds, "Özet".
        {"label": tx("Home"), "href": f"{base}/admin?days={days}", "on": current == "fleet",
         "icon": "house"},
        {"label": language.t("nav.queue"), "href": f"{base}/admin/queue",
         "on": current == "queue", "count": attention, "attention": bool(attention), "icon": "inbox",
         "count_label": _attention_words(attention) if attention else "",
         "unread": tx("The queue's count could not be read") if attention is None else ""},
        {"label": tx("Customers"), "href": f"{base}/admin/installations",
         "on": current == "installations", "count": waiting, "attention": bool(waiting), "icon": "users",
         "count_label": _waiting_words(waiting) if waiting else ""},
        {"label": tx("Model costs"), "href": f"{base}/admin/models",
         "on": current == "models", "icon": "cpu"},
        {"label": language.t("nav.growth"), "href": f"{base}/admin/growth",
         "on": current == "growth", "icon": "trending-up"},
        {"label": language.t("view.traffic"), "href": f"{base}/admin/traffic?days={days}",
         "on": current == "traffic", "icon": "activity"},
        {"label": tx("Feedback"), "href": f"{base}/admin/back",
         "on": current == "back", "icon": "thumbs-up"},
        {"label": tx("Audit"), "href": f"{base}/admin/actions",
         "on": current == "actions", "icon": "scroll-text"},
    ]


def _waiting_words(n: int) -> str:
    """Müşteriler's count in words, "4 müşteri onay bekliyor" — the rail's label and what a screen reader hears beside
    the digits (`ui._nav_row`); one customer is its own sentence."""
    return (tx("1 customer awaiting approval") if n == 1
            else tx("{n} customers awaiting approval", n=fmt.number(n)))


def _attention_words(n: int) -> str:
    """İş kuyruğu's count in words, "3 teslimat el bekliyor" — the rail's label and what a screen reader hears beside the
    digits (`ui._nav_row`); one delivery is its own sentence."""
    return (tx("1 delivery needs a hand") if n == 1
            else tx("{n} deliveries need a hand", n=fmt.number(n)))


def _attention_read(conn) -> "tuple[Optional[int], Optional[str]]":
    """İş kuyruğu's count (`metrics.attention_count`) on `conn`, and why it could not be read: `(n, None)`, or
    `(None, the error's type name)`.

    UNDER A SAVEPOINT OF ITS OWN: the count runs on every operator page, often on the connection the page itself still
    reads on, so a statement Postgres refused would abort the request's transaction and take the page down with it. A
    database error is rolled back to the savepoint, said on stderr, and drawn as no count — never a 0 nobody counted;
    the overview draws the reason as a row of its own (`admin_overview`), from this same read. Anything that is not the
    database's is not absorbed."""
    conn.execute("SAVEPOINT nav_count")
    try:
        n = metrics.attention_count(conn)
    except psycopg.Error as exc:
        conn.execute("ROLLBACK TO SAVEPOINT nav_count")
        conn.execute("RELEASE SAVEPOINT nav_count")
        print(f"diffox: the queue's count could not be read ({type(exc).__name__}); the sidebar draws none",
              file=sys.stderr)
        return None, type(exc).__name__
    conn.execute("RELEASE SAVEPOINT nav_count")
    return n, None


def _attention_or_none(conn) -> Optional[int]:
    """İş kuyruğu's count, or `None` when it could not be read (`_attention_read`)."""
    return _attention_read(conn)[0]


#: The query keys that carry a list's batch (`n_days`, `n_pages`, `n_posts`): Trafik's route keeps every one of them in every
#: list's "Show more" link, so a batch opened in one list survives the next list being opened. A list names its own `n_<letters>`.
_BATCH_KEY = re.compile(r"n_[a-z]{1,16}")

#: `_shell`'s "read İş kuyruğu's count yourself": a page that read it already hands in what it read, `None` included.
_UNREAD = object()


#: The operator's own preferences page (`_preferences`), which the operator's account menu links.
PREFERENCES = "/admin/preferences"


class _Identity:
    """Who is at the door, and the token their forms must carry.

    TWO DOORS, ONE GUARD. The password (Basic auth) is the break-glass door: it needs no
    GitHub and no session, and its forms carry a token derived from the password. The
    GitHub door is the operator as a person: a console session whose GitHub id is in
    `Settings.operator_ids`,
    and its forms carry the session-derived `login.form_token` — the console's own CSRF
    argument, because a browser attaches the session cookie to a cross-site form and the
    token is what that form cannot carry. Every write compares against THIS identity's
    token, so the two doors cannot vouch for each other's forms.
    """

    __slots__ = ("who", "note", "form_token", "sign_out", "github_user_id")

    def __init__(self, who: str, note: str, form_token: str, sign_out: Optional[str] = None,
                 github_user_id: Optional[int] = None):
        self.who, self.note, self.form_token, self.sign_out = who, note, form_token, sign_out
        # THE STABLE HALF, kept for `actions`. The GitHub door had it in hand and dropped it,
        # keeping only the login — which can be renamed, and an audit trail keyed on a
        # renamable name hands one person's history to whoever takes the name next. The
        # password door has none, and that absence IS the door: see `_actor`.
        self.github_user_id = github_user_id

    def actor(self) -> dict:
        """This identity as an `actions` row's three actor columns.

        🔴 THE DOOR IS TOLD BY THE ID, NOT BY THE NAME. The password door is built as
        `_Identity("admin", ...)`, and a check on `who == "admin"` would file a GitHub user
        whose login really is `admin` as the unnamed password — erasing exactly the person
        the table exists to name. Only the GitHub door carries a `github_user_id`.
        """
        if self.github_user_id is None:
            return {"actor_kind": "operator", "actor_login": None, "actor_github_id": None}
        return {"actor_kind": "operator", "actor_login": self.who,
                "actor_github_id": int(self.github_user_id)}


def _page(title: str, body: str, base: str = "", *, who: "Optional[_Identity]", nav: list, status_code: int = 200,
          install_url: Optional[str] = None, next_path: str = "/admin", q: str = "",
          said: "Optional[flash.Flash]" = None, site_pages: frozenset[str] = frozenset()) -> HTMLResponse:
    """The operator's page in the frame (`ui.page`), with the account menu of the door it came through.

    THE DOOR IS TOLD BY THE ID, NOT BY THE NAME (`_Identity.actor` says why). The GitHub door — an identity
    carrying a `github_user_id` — gets a GitHub identity's menu: the way back to its own accounts, the install row
    when there is a link, Yetki ticked on the operator surface, the personal preferences and the sign-out. Every
    other identity is the password's holder, who has no GitHub identity, and gets `account_menu.password_door`:
    the six languages back to `next_path`, Yardım, Yasal and diffox.ai, and nothing else.

    `q` IS WHAT THE FRAME'S SEARCH BOX SAYS (the phone drawer's): the query on the search page, as the console's box
    does, and nothing on every other page.

    `said` IS THE PAGE'S FLASH (`flash.message`), or `None`: drawn as the page's first child, from `flash`'s fixed table.

    `site_pages` ARE THE SITE'S PAGES THE MENU MAY LINK (`site_plugin.menu_pages`): Yardım and Yasal's rows are drawn for
    the pages this server's site serves and for no other, so a server with no site links none.

    REMEMBERED FOR THE NEXT SIGN-IN, for the GitHub door alone: this browser last wore the operator's hat. A local
    import, like every other `login` name this module uses: `login` imports `_base` from here, so the top of the
    file cannot. Called by the `_shell` closure `mount_panel` builds, and by nothing else.
    """
    github_door = who is not None and who.github_user_id is not None
    if github_door:
        menu = account_menu.build(base=base, login=who.who, accounts=[], current_id=None, install_url=install_url,
                                  operator=True, surface="admin", prefs_href=f"{base}{PREFERENCES}",
                                  site_pages=site_pages)
    else:
        menu = account_menu.password_door(base=base, next_path=next_path, site_pages=site_pages)
    response = ui.page(title, body, base=base, section="admin", home="/admin", status_code=status_code, nav=nav,
                       menu=menu, search={"action": f"{base}/admin/search", "keep": {}, "q": q},
                       flash=flash.render(said) if said else "")
    if github_door:
        from diffox.service.login import remember_hat  # noqa: PLC0415

        remember_hat(response, "admin")
    return response


def _money(value: Any) -> str:
    """A dollar figure as a person reads it — cents — or `—` when nothing measured it.

    `None` IS NOT `$0.00`. A review whose price could not be read is not a free review.

    CENTS ON EVERY PAGE A PERSON SCANS: `$0.5395` beside `$23.74` reads as two different
    units, and the fourth place is noise everywhere but one field — the cost to the tenth
    of a cent, for the operator pricing the product off one review's cost.
    """
    return fmt.usd(value)


#: MOVED TO `ui`, WHERE THE CONSOLE CAN READ IT TOO. The customer's analysis page prints
#: the same spans as the operator's pages, and a second spelling of "6m 32s" is a second
#: answer to how long something took. The name stays bound here so this module's callers
#: read unchanged.
_duration = ui.duration


async def _fields(request: Request) -> dict[str, str]:
    """The submitted form, without a multipart parser in this process.

    🔴 `Form(...)` WOULD HAVE COST A DEPENDENCY AND AN ATTACK SURFACE. FastAPI needs
    `python-multipart` for any form binding, file upload or not — a parser for a format
    this panel never sends, running in the same process the webhook deliveries arrive on.
    The two forms here are plain `application/x-www-form-urlencoded` with two text fields,
    which the standard library reads in one call.

    A body that is not a form yields `{}`, and every caller treats a missing field as a
    refusal rather than as a default.
    """
    raw = await request.body()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {}
    return dict(parse_qsl(text, keep_blank_values=True))


def _base(request: Request) -> str:
    """The path prefix a reverse proxy removed before this app saw the request.

    🔴 EVERY LINK ON THIS PAGE DEPENDS ON IT, AND ONLY THE PROXY KNOWS IT. The deployment
    serves this service under a Caddy `handle_path`, which STRIPS the prefix: the app sees
    `/admin` while the browser may be at `/<prefix>/admin`. An absolute
    `href="/admin/i/42"` therefore leaves the handler entirely and lands on whatever else
    that domain serves — every link and every form dead, with a green suite and a page
    that renders perfectly.

    So the proxy says what it removed and this reads it. Absent, the answer is `""` and
    the links are exactly what they were, which is the direct-request case and every test
    that does not ask for a prefix.

    A CLIENT-SUPPLIED VALUE CANNOT DO ANYTHING HERE: it is escaped into same-origin paths
    only, so the worst a forged header achieves is breaking the page for the sender.
    Caddy sets the header unconditionally, so it is not forgeable through the proxy at all.
    """
    return (request.headers.get("x-forwarded-prefix") or "").rstrip("/")


def _presented(request: Request) -> Optional[str]:
    """The password out of an `Authorization: Basic` header, or `None`.

    Every malformed shape answers `None` — no header, another scheme, base64 that is not
    base64, bytes that are not UTF-8, a value with no colon. A parser that raised here
    would turn a stray request into a 500 on the same process the webhook runs in.
    """
    header = request.headers.get("authorization") or ""
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic" or not encoded:
        return None
    try:
        decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None
    _, sep, password = decoded.partition(":")
    return password if sep else None


def _authenticate(presented: str, token: str) -> bool:
    """Whether `presented` is the operator's password: the door's ONE comparison, and `_PasswordBrake.judge` is its only
    caller, under the brake's lock.

    `compare_digest` and not `==`: the comparison is against a secret, and the obvious
    operator returns as soon as two bytes differ.

    ON BYTES, NOT ON `str`: `compare_digest` raises `TypeError` for a `str` holding any non-ASCII character, so a
    guess of "şifre" was a 500 the brake never counted — and an operator password with one such character could never be typed.
    """
    return secrets.compare_digest(presented.encode("utf-8"), token.encode("utf-8"))


#: THE PASSWORD DOOR'S BRAKE (the rule for limits: usage limits are generous and the customer may tighten
#: them, the fraud and attack doors are the strict ones). This door was the one attack door with no limit: every guess was
#: compared, as fast as a client could send it. Now the miss that brings the count inside `PASSWORD_MISS_WINDOW_S` to
#: `PASSWORD_MISSES_BEFORE_CLOSE` closes the PASSWORD door for `PASSWORD_DOOR_CLOSED_S`, and while it is closed no password is
#: compared at all — not even the right one, or a guess could still learn it. The GitHub door stays open throughout.
PASSWORD_MISSES_BEFORE_CLOSE = 10
PASSWORD_MISS_WINDOW_S = 600
PASSWORD_DOOR_CLOSED_S = 600


#: What `_PasswordBrake.judge` answers: the right password, a wrong one, the wrong one that closed the door, or nothing compared.
RIGHT, WRONG, CLOSING, CLOSED = "right", "wrong", "closing", "closed"


class Verdict(NamedTuple):
    """One judgement at the door: `word` is one of the four above, and `wait` the seconds until the door opens again — read in
    the SAME locked step as the word, for `CLOSING` and `CLOSED` (a second read could find the door just reopened and
    answer a closed door with the password prompt)."""

    word: str
    wait: "int | None" = None


class _PasswordBrake:
    """The count of wrong passwords at the door, and whether it is closed.

    ONE COUNT FOR THE DOOR, NOT ONE PER ADDRESS: every request reaches this process through the proxy in front of it, so the peer
    address is the proxy's for everybody, and a per-address count would be this count under a name that promised more. So a
    stranger can keep the password door shut by guessing, and the GitHub door is the operator's way in meanwhile.

    A WRONG PASSWORD COUNTS ONCE PER WINDOW: a browser sends the credential it holds with every request, so a stale
    one in the operator's own browser would otherwise close the door in a few page loads while the session door let them in. A
    guesser sends a new password each time, so this costs a guesser nothing. What is kept is a keyed digest, never the password,
    under a salt this process draws and never writes down, and it is forgotten with the window.

    THE CHECK, THE COMPARISON AND THE COUNT ARE ONE STEP under one lock: with the open check and the count apart, a
    burst of concurrent guesses on the thread pool could all pass an open door before the tenth miss was counted.

    IN THIS PROCESS'S MEMORY: the service runs one uvicorn process (`serve.py`), and a restart forgets the count, which only ever
    opens the door early.

    `clock` ANSWERS SECONDS, AND BY DEFAULT IT IS `time.monotonic`: a wall clock stepped back would keep the door shut
    far past `PASSWORD_DOOR_CLOSED_S`, and stepped forward would open it early. Only a test hands in another (`_brake_for`)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._salt = secrets.token_bytes(16)
        self._misses: "deque[tuple[float, bytes]]" = deque()
        self._seen: set[bytes] = set()
        self._closed_until: Optional[float] = None

    def _still_closed(self, now: float) -> bool:
        if self._closed_until is not None and now < self._closed_until:
            return True
        self._closed_until = None
        return False

    def _wait(self, now: float) -> int:
        return max(1, int(self._closed_until - now + 0.999))

    def closed_for(self) -> "int | None":
        """Seconds until the door opens again (at least 1), or `None` when it is open."""
        with self._lock:
            now = self._clock()
            return self._wait(now) if self._still_closed(now) else None

    def judge(self, presented: str, token: str) -> Verdict:
        """`presented` at the door: `CLOSED` when the door is shut (nothing is compared), `RIGHT` for the operator's password
        (the misses before it are forgotten), `WRONG` for a miss, and `CLOSING` for the miss that closed the door — the last two
        with the seconds to wait."""
        with self._lock:
            now = self._clock()
            if self._still_closed(now):
                return Verdict(CLOSED, self._wait(now))
            if _authenticate(presented, token):
                self._misses.clear()
                self._seen.clear()
                return Verdict(RIGHT)
            while self._misses and self._misses[0][0] <= now - PASSWORD_MISS_WINDOW_S:
                self._seen.discard(self._misses.popleft()[1])
            key = hmac.new(self._salt, presented.encode("utf-8"), hashlib.sha256).digest()
            if key in self._seen:
                return Verdict(WRONG)
            self._misses.append((now, key))
            self._seen.add(key)
            if len(self._misses) < PASSWORD_MISSES_BEFORE_CLOSE:
                return Verdict(WRONG)
            self._misses.clear()
            self._seen.clear()
            self._closed_until = now + PASSWORD_DOOR_CLOSED_S
            return Verdict(CLOSING, self._wait(now))


def _brake_for(now: Optional[Callable[[], dt.datetime]]) -> _PasswordBrake:
    """The brake a mounted panel uses: on `time.monotonic`, unless a test handed the panel its own clock — then on that one, so a
    test can move the door's time the way it moves the page's."""
    return _PasswordBrake() if now is None else _PasswordBrake(lambda: now().timestamp())


def _closed(seconds: int) -> Response:
    """429 with nothing in it and how long to wait. No `WWW-Authenticate`: this is not a request for a password."""
    return Response(status_code=429, headers={"Retry-After": str(seconds)})


def _refused() -> Response:
    """401 with nothing in it.

    THE BODY IS EMPTY ON PURPOSE. A refusal that renders the page it is refusing has
    refused nothing, and `WWW-Authenticate` is what makes a browser ask rather than show
    a blank screen.
    """
    return Response(status_code=401, headers={"WWW-Authenticate": _REALM})


def admin_form_token(admin_token: str) -> str:
    """What the password door's forms carry: derived from the password, not the password.
    One-way, so a page, a saved copy or a proxy log yields nothing that opens `/admin`;
    `_writable` compares what a form sent to this and never to the password."""
    return hmac.new(admin_token.encode("utf-8"), b"diffox-admin-form",
                    hashlib.sha256).hexdigest()


def _read_ledger(conn, name: str, reads: Callable[[], Any]) -> "tuple[Any, Optional[str]]":
    """Run `reads` — a page's reads of the call ledger — under one savepoint, `(its result, None)`; or `(None, the error's name)`
    when the ledger could not be read.

    ONE GUARD SET FOR EVERY LEDGER READ (`metrics.LEDGER_ERRORS`): a table that is gone and a column that is gone take the same
    path, the transaction the page is still reading on survives the refused statement (the rollback is to THIS savepoint), the
    journal names the error and the page `name`d here, and the caller draws dashes and one notice. Nothing `reads` returned
    before the failure is kept: half a ledger beside a notice that says it was unreadable would be a figure and a denial of it."""
    conn.execute(f"SAVEPOINT {name}_read")
    try:
        result = reads()
    except metrics.LEDGER_ERRORS as exc:
        conn.execute(f"ROLLBACK TO SAVEPOINT {name}_read")
        conn.execute(f"RELEASE SAVEPOINT {name}_read")
        print(f"diffox: the call ledger could not be read ({type(exc).__name__}: {exc}); the {name} page says so", file=sys.stderr)
        return None, type(exc).__name__
    conn.execute(f"RELEASE SAVEPOINT {name}_read")
    return result, None


def mount_panel(
    app,
    settings: Settings,
    *,
    connect: Optional[Callable[[], ContextManager[Any]]] = None,
    app_public: Optional[Callable[[], Optional[bool]]] = None,
    now: Optional[Callable[[], dt.datetime]] = None,
    install_url: "Optional[str | Callable[[], Optional[str]]]" = None,
) -> None:
    """Mount the control surface — or nothing at all, when no password is configured.

    🔴 THE EARLY RETURN IS THE SECURITY PROPERTY. Without `admin_token` the routes do not
    exist, so an unconfigured deployment — the DEFAULT one — answers 404 instead of
    advertising a surface. A page that appears whenever nobody set a password is the
    shape of every accidental exposure there has ever been, and `Settings` reads the
    variable through `_usable`, so a blank one is absent too. The GitHub door
    (`_Identity`) opens BESIDE the password, never instead of it: a deployment with
    operator ids and no password still mounts nothing.

    `now`, THE SAME SEAM `mount_login` ALREADY CARRIES (found 2026-09-16,
    coordinator review): the GitHub door's session read used to call `current_session`
    with no clock at all, which defaults to real wall-clock time three calls down in
    `records.session_by_token_id` — so a caller who fixed `now` for the PAGE's own
    rendering (`test_the_book_page.py`, `test_what_came_back_page.py`, both dated
    2026-09-15) got a page dated yesterday sitting behind a session read that measured
    the session's age against TODAY. Both tests passed the day they were written and
    failed the day after, against a session given an 8-hour life from a `_NOW` already
    hours old by the time the real clock caught up to it. The console this server drew
    threaded its own `now` into the identical `current_session` call; this mount had no seam
    to thread one through at all.
    """
    token = settings.admin_token
    if not token:
        return

    opener = connect if connect is not None else (lambda: default_connect(settings))
    clock = now if now is not None else (lambda: dt.datetime.now(dt.timezone.utc))
    brake = _brake_for(now)

    def _by_session(request: Request) -> "Optional[_Identity | RedirectResponse]":
        """The GitHub door: a valid console session whose GitHub id is an operator's — or
        where a browser without one goes instead: the sign-in when it has no session at
        all, its own console when the session is somebody else's.

        Reached only when no password was presented, and only when the deployment names
        operators AND has the sign-in secrets — `form_token` needs the session secret.
        One database read, on a connection the request would open anyway.

        NO SESSION IS THE CONSOLE'S ANSWER, NOT THE PASSWORD'S (2026-10-12). An operator
        who signs in with GitHub has no password to type, and a session that ran out used
        to leave them at the browser's own username-and-password box. They go to the
        sign-in instead and come back to the page they asked for (`login.asked_for`). It
        hangs off the predicate two lines down, which is also what mounts `/login`: a
        deployment without this door keeps the prompt rather than being sent to a 404.

        SOMEBODY ELSE'S SESSION GOES TO THE CONSOLE, NOT ROUND THE SIGN-IN. GitHub would
        hand the same person back, so that redirect is a loop; and the password prompt it
        used to get is no better an answer for them than for the operator — the person
        most likely to stand here IS the operator, on their other account. The console
        says whose session this is and carries the sign-out. It is mounted by the same
        predicate as `/login`, and it shows that session nothing of this panel.

        `None` IS STILL THE REFUSAL, for a request that brought an `Authorization` header:
        that one is at the password door with the wrong password, whoever its cookie
        belongs to, and a browser asks again only when it is challenged again.
        """
        # IMPORTED HERE: `login` imports this module's `_base`, so the module-level
        # import would be a cycle. The names are the console's own.
        from diffox.service.login import (SESSION_COOKIE, asked_for,  # noqa: PLC0415
                                          current_session, form_token, is_operator,
                                          login_url, sign_in_available)
        if not settings.operator_ids or not sign_in_available(settings):
            return None
        session = None
        if request.cookies.get(SESSION_COOKIE):
            with opener() as conn:
                session = current_session(request, conn, now=clock())
        if session is not None and is_operator(settings, session.github_user_id):
            return _Identity(session.login, language.t("shell.operator_via_github"),
                             form_token(settings.session_secret, session.token_id_hash),
                             sign_out=f"{_base(request)}/logout",
                             github_user_id=session.github_user_id)
        if request.headers.get("authorization"):
            return None
        if session is None:
            return RedirectResponse(login_url(_base(request), asked_for(request)), status_code=302)
        return RedirectResponse(f"{_base(request)}/console", status_code=302)

    def _guard(request: Request) -> "Response | _Identity":
        """Who is at the door, or the response that ends the request instead. The password
        first — it needs no database — then the session. What a request with neither gets
        is `_by_session`'s to say: the sign-in or the console where there is one to send
        a browser to, and the browser's password prompt everywhere else, exactly as
        before."""
        # A PASSWORD IS COMPARED ONLY WHILE THE DOOR IS OPEN, and only a request that brought one is judged at all: the session
        # door's visitors bring none (`_PasswordBrake`). A closed door still lets the session door answer below, so the operator's
        # GitHub sign-in opens the page whatever a guesser has done to the password door.
        presented = _presented(request)
        verdict = brake.judge(presented, token) if presented is not None else None
        if verdict is not None and verdict.word == RIGHT:
            return _Identity("admin", language.t("shell.basic_auth"), admin_form_token(token))
        if verdict is not None and verdict.word == CLOSING:
            print(f"diffox: the admin password door is closed for {PASSWORD_DOOR_CLOSED_S} s after "
                  f"{PASSWORD_MISSES_BEFORE_CLOSE} wrong passwords; the GitHub door stays open", file=sys.stderr)
        who = _by_session(request)
        if who is not None:
            return who
        return _closed(verdict.wait) if verdict is not None and verdict.wait is not None else _refused()

    def _writable(request: Request, form_token_sent: Optional[str]) -> "Response | _Identity":
        """Both halves, in the order that leaks least: who, then whether this page asked.

        The 403 is DISTINCT from the 401 above. A missing form token is not a failure to
        authenticate — the operator did authenticate, in a request their browser sent on
        somebody else's behalf. The token is THIS identity's: the password door's forms
        carry a token derived from the password, the session door's carry the session's
        token, and neither is accepted at the other.
        """
        who = _guard(request)
        if isinstance(who, Response):
            return who
        if form_token_sent is None or not secrets.compare_digest(form_token_sent, who.form_token):
            return Response(status_code=403)
        return who

    #: THE INSTALL LINK, per request: `install_url` may
    #: be a callable — the App's handle can be learned late — or a value; `None` draws no install row.
    resolve_install = install_url if callable(install_url) else (lambda: install_url)

    def _shell(request: Request, who: _Identity, title: str, body: str, *, current: str, days: int = 30,
               status_code: int = 200, conn=None, account: Optional[str] = None, value: Optional[str] = None,
               said: "Optional[flash.Flash]" = None, attention: Any = _UNREAD) -> HTMLResponse:
        """Every operator page in the frame: the sidebar (`_nav`), the menu of the door `who` came through, and the
        page's own address as where the password door's language rows come back to. `_page`'s only caller.

        THE SIDEBAR'S TWO COUNTS ARE READ HERE, FOR EVERY PAGE — Müşteriler's (`records.waiting_installations`) and İş
        kuyruğu's (`_attention_or_none`, under a savepoint of its own) — so no page can draw the sidebar without them;
        three of eleven used to hand in a count of their own. On `conn` when the page hands the connection it is still
        reading on (a route that draws its frame inside its own `with opener() as conn:`, so one request never holds
        two), else on a connection of the shell's own. A page that read İş kuyruğu's count itself — the overview, whose row
        says why it could not be read — hands in `attention`, so the sidebar and that row are one read.

        A FLASH IS DRAWN ONLY WHEN IT IS A TOAST (premium panels S4, defect 6): a `bad`, `field` or `dialog` key is the
        page body's — its one notice, the line under the control it refused — and a toast of it here said it twice.
        `said` is a flash the page computed from a record and wins over the address; otherwise the address's key is
        read with the `account` and `value` the page hands in. `switched` never: an operator page stands in no
        customer's account."""
        base = _base(request)
        here = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        if conn is None:
            with opener() as own:
                waiting = _records.waiting_installations(own)
                attention = _attention_or_none(own) if attention is _UNREAD else attention
        else:
            waiting = _records.waiting_installations(conn)
            attention = _attention_or_none(conn) if attention is _UNREAD else attention
        key = flash.read(request)
        if said is None and key != "switched":
            said = flash.message(key, account=account, value=value, operator=True)
        return _page(title, body, base, who=who, nav=_nav(base, current, waiting, days, attention),
                     status_code=status_code, install_url=resolve_install(), next_path=here,
                     q=(request.query_params.get("q") or "") if current == "search" else "",
                     said=said if said is not None and said.kind == "toast" else None,
                     site_pages=site_plugin.menu_pages(app))

    def _back(request: Request,
              installation_id: Optional[int] = None) -> RedirectResponse:
        """303 after a write, so a reload does not repeat it.

        THROUGH THE PROXY TOO: a `Location` is a URL the browser follows, so it needs the
        stripped prefix as much as any link does.
        """
        base = _base(request)
        where = (f"{base}/admin" if installation_id is None
                 else f"{base}/admin/i/{installation_id}")
        return RedirectResponse(where, status_code=303)

    def _to_settings(request: Request, installation_id: int, form: Mapping[str, str], done: str, *,
                     bad: tuple = (), typed: Optional[str] = None) -> RedirectResponse:
        """A settings writer's answer to a form that named `back=settings` (premium panels S4, Task 18): a 303 to the account's
        Ayarlar with the period the form carried and `done`, a key of `flash.TABLE`. `bad` names the ceiling boxes a refused
        post got wrong (`limits-invalid`, `console_settings.CEILINGS`' tokens); `typed` is what a refused stop's field held
        (`stop-unnamed`), cut at `flash.TYPED_CHARS` and escaped where it is drawn, and its address opens the dialog (`#stop`)."""
        tail = ([("tab", "settings"), ("days", str(_days_in(form))), ("done", done)]
                + ([("bad", ",".join(bad))] if bad else [])
                + ([("confirm", typed[:flash.TYPED_CHARS])] if typed is not None else []))
        mark = "#stop" if typed is not None else ""
        return RedirectResponse(f"{_base(request)}/admin/i/{installation_id}?{urlencode(tail, quote_via=quote, safe=',')}{mark}",
                                status_code=303)

    def _fleet_page(request: Request):
        """Genel bakış and Etkinlik share one loader: the same accounts, figures and queue, and the overview's own `?view=`
        — `_fleet_view`'s answer — says which page of them to draw. Müşteriler has a loader of its own
        (`_installations_page`, premium panels S4, Task 10), and the overview's Müşteriler are its rows, read by the same
        function (`_customers`)."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        view = "fleet"
        # THE OVERVIEW'S SECOND PAGE (premium panels S4, Task 9): `?view=activity` is Etkinlik, `?view=accounts` an old
        # address whose figures and columns are Etkinlik's now — answered with a 303 there, behind the same door — and
        # any other value Genel bakış (`_fleet_view`), never a blank page.
        fleet_view = _fleet_view((request.query_params.get("view") or "").strip())
        if fleet_view == "accounts":
            return RedirectResponse(f"{_base(request)}/admin?view=activity", status_code=303)
        activity_view = fleet_view == "activity"
        # 🔴 WHETHER ANYONE CAN INSTALL AT ALL. The App was private for its first nine days
        # and nothing on this page said so; the customer path was walked by its owner
        # alone, for whom a private App installs fine. `app_public` is the process-wide
        # answer `app.py` learns and re-learns; asked here, never fetched here.
        visibility = app_public() if app_public is not None else None
        with opener() as conn, conn.cursor() as cur:
            # EVERY ACCOUNT, AS MÜŞTERİLER READS IT (premium panels S4, Task 10; `_customers`): its standing, its window's
            # figures, its balance's one state — the ledger read ONCE, so the overview's balance rows and Etkinlik's
            # balance column draw one resolved value — and the pull requests the gate holds for it. Özet's cards and its
            # priority rows count over these rows by Müşteriler's own lists and chips, so a card or a row and the list it
            # opens are one set.
            now = clock()
            customers = _customers(conn, now=now)
            # 🔴 THE STRANDED SCAN GETS A READER. `reconcile` counted one `received` row
            # every hour for five hours on 2026-09-03 — a front door that timed out while
            # settling — and wrote it to a journal nobody opens. A report with a writer and
            # no reader is the class this repository keeps paying for; this page is where
            # the operator already looks.
            #
            # 🔴 UNDER A SAVEPOINT OF ITS OWN (premium panels S4, defect 4). The scan ABSORBS its failure into
            # `scan_error`, and an absorbed SQL error still aborts the transaction it ran in: every read after it on
            # this connection then failed with `InFailedSqlTransaction` and the page answered 500 instead of drawing
            # the scan's own "could not ask". Rolled back to on that error, so the request reads on.
            cur.execute("SAVEPOINT stranded_scan")
            stranded = reconcile.scan_stranded(conn)
            if stranded.scan_error:
                cur.execute("ROLLBACK TO SAVEPOINT stranded_scan")
            cur.execute("RELEASE SAVEPOINT stranded_scan")
            # İŞ KUYRUĞU'S COUNT, READ ONCE HERE (premium panels S4, Task 7): the sidebar draws it and the overview says,
            # in a row of its own, why it could not be read — one read for both, so "no count" and "the count could not
            # ask" are the same fact. A failed count is never an empty queue.
            attention, count_error = _attention_read(conn)
            # THE OVERVIEW'S WINDOW IS ITS OWN (premium panels S4, Task 8): thirty days, named in its lede and its cards,
            # whatever `?days=` an old bookmark carries — read and ignored.
            summary = fleet_view == "summary"
            # ETKİNLİK READS THE OVERVIEW'S THIRTY DAYS TOO (Task 9, `admin_overview.ACTIVITY_DAYS`): it is where the
            # overview's service card goes, and it draws no period control either.
            days = admin_overview.OVERVIEW_DAYS if summary else admin_overview.ACTIVITY_DAYS
            totals = metrics.totals(conn, days=days)
            # ÖZET'S KULLANIM CARD ALONE DRAWS THE DAYS: the last `admin_overview.USAGE_DAYS` of these thirty points
            # (`metrics._days` reads a fortnight as thirty, so the fortnight is cut from the month here and nowhere asked for).
            series = metrics.daily(conn, days=days) if summary else None
            queue = metrics.deliveries(conn, days=days)
            # ONLY THE VIEW THAT DRAWS IT, the same reason `runway` is narrowed below: a GROUP BY
            # aggregate, drawn as the fleet's dead-agents card and its own attention tile. The queue
            # drew a second copy of it ("Agents that did not run") under `_engine_boxes` until task 12
            # (ONE HOME PER SUBJECT: it is a fleet question, not a per-delivery one) — deleted along
            # with that function, its only caller. The ledger never asked either. `models_mix` used to
            # be gated here too, for the seat card beside it; both left the fleet this task (Derli
            # Toplu, task 17, 2026-09-24), waiting for the Models page (task 22).
            #
            # ONLY REVIEWS THAT RAN AGENTS OR UNITS (Task 9; v0.109's look runs neither): the overview's "an agent did not run"
            # row and Etkinlik's section it opens read this one population, `metrics.reviews_running_parts`'.
            engine = view == "fleet"
            failures = metrics.lens_failures(conn, days=days, parts_only=True) if engine else None
            part_reviews = metrics.reviews_running_parts(conn, days=days) if activity_view else None
            # ETKİNLİK'S OWN CALENDAR, NOT THE WINDOW (its heading says so): a year regardless of `days`, so only it asks.
            activity = metrics.activity_days(conn) if activity_view else None
            # WHAT THE MODELS WERE PAID (`metrics.model_spend`): a fleet-wide aggregate over the ledger, narrowed to this view
            # alone, the same reason `failures` is — the queue and installations pages never draw the strip.
            #
            # 🔴 A MISSING `llm_calls` MUST NOT TAKE THIS PAGE DOWN (release review, v0.15 candidate, finding 1). The table
            # can be absent — a fresh wheel ahead of `diffox-migrate`, or a restore that lost it — and THIS connection has
            # many more statements still to run in the same transaction below (`fleet_rows`, `accounts`, `prev`, …), so an
            # uncaught driver error here would abort all of them, not just this line. Guarded with a SAVEPOINT around the
            # read, the two errors of a ledger older than this code named rather than a bare `except` (`UndefinedTable`, and
            # `UndefinedColumn`: older by a column is the same state as older by the table, which the guard that named the
            # table alone answered with a 500), and logged loudly rather than
            # swallowed (CLAUDE.md: an absorbed error must reach the caller). An unread spend's tile is NOT DRAWN at all —
            # its every sentence is a claim about rows nobody could read. Nothing else is absorbed — any other database
            # error is this page's to fail on. (The fuel gauge's burn was read in the same guard until it left with the
            # signup credit's brake, cleanup 8b of the own-key program.)
            paid_models = ledger_error = None
            if summary:
                try:
                    cur.execute("SAVEPOINT burn_read")
                    paid_models = metrics.model_spend(conn)
                except metrics.LEDGER_ERRORS as exc:
                    cur.execute("ROLLBACK TO SAVEPOINT burn_read")
                    # AND THE OVERVIEW SAYS SO, in a row (premium panels S4, Task 7): a spend nobody could read is not a
                    # spend of nothing, and a journal line nobody opens was the only place it was said.
                    ledger_error = type(exc).__name__
                    print(f"diffox: the burn ledger could not be read "
                          f"({type(exc).__name__}: {exc}); "
                          "the model spend tile is not drawn, rather than take the page down",
                          file=sys.stderr)
                else:
                    cur.execute("RELEASE SAVEPOINT burn_read")
            # ETKİNLİK'S "CHANGED BEFORE THE MERGE" COUNTS THE SHOWN FINDINGS (`posted`, the customer's rule, whole fleet).
            merged = posted.changed_before_merge(conn, installation_id=None, days=days) if activity_view else None
            held = posted.held_changed_before_merge(conn, installation_id=None, days=days) if activity_view else None
            fleet_rows = metrics.fleet(conn, days=days) if activity_view else []
            # ETKİNLİK'S ACCOUNTS TABLE (Task 9): every installed account, busiest first (`metrics.fleet`'s own order, which
            # the table's caption says), with its key — Müşteriler's one read (`_customers`) — and its newest review EVER: the
            # window's newest would read "never" for an account whose last review fell before it.
            live = {c.iid: c for c in customers if not c.gone}
            accounts = []
            for f in fleet_rows:
                if int(f[0]) not in live:
                    continue
                c = live[int(f[0])]
                accounts.append(admin_overview.ActivityAccount(
                    int(f[0]), f[1], f[2], int(f[3]), None if f[6] is None else int(f[6]),
                    None if f[7] is None else int(f[7]), c.last_review, c.key_set_at))
            # WHAT NEEDS A HAND, AS FACTS (premium panels S4, Task 7): every diagnostic the overview prints, read on this
            # connection, for `admin_overview.priorities` to word.
            # THE QUEUE'S FIGURES ARE İŞ KUYRUĞU'S OWN (Task 8), on this connection under a savepoint of theirs — read
            # before the facts, because a read that failed is a card of "El bekleyenler". Özet's İnceleme line reads them.
            # ETKİNLİK'S "BEKLEYEN" IS THE SAME COUNT (final review M2): the figure opens İş kuyruğu's Bekleyen tab, so it reads
            # the tab's own number rather than the table's `pending` rows (`admin_overview.queue_brief`).
            service = _service_counts(conn) if (summary or activity_view) else None
            facts = (_overview_facts(conn, customers, stranded=stranded, count_error=count_error, queue=queue,
                                     failures=failures, spend=paid_models, legal_unfilled=site_plugin.legal_unfilled(app),
                                     ledger_error=ledger_error, app_public=visibility, days=days,
                                     service_error=service[1], totals=totals,
                                     votes=metrics.votes_by_lens_fleet(conn, days))
                     if summary else None)
            # THE BODY AND THE FRAME ARE DRAWN ON THIS CONNECTION (premium panels S4, Task 7): `_shell(conn=conn)`, so the
            # request holds one, and the sidebar's queue count is the one read above (`attention`). NEITHER PAGE HAS A
            # WINDOW CONTROL (Tasks 8 and 9): each names its thirty days.
            base = _base(request)
            if summary:
                # TODAY'S REVIEWS (`_reviews_today`, Müşteriler's own head line) AND THE SITE'S PEOPLE, the two reads only
                # Özet's figures ask for. THE PEOPLE ARE TRAFIK'S OWN READ at `admin_overview.PEOPLE_DAYS`
                # (`traffic_page.load`, then `page`): one statement and one derivation for both pages, so Özet's figure
                # is the one Trafik prints at that period. Under a savepoint, as every read this page can lose: a
                # counter's table Postgres refused is a dash with its reason, never a page that answers 500.
                people = _people(conn, now=now, operator_ids=settings.operator_ids)
                body = _overview_body(base, facts=facts, totals=totals, series=series,
                                      customers=customers, service=service, spend=paid_models,
                                      today=_reviews_today(conn), people=people, now=now,
                                      every=request.query_params.get(admin_overview.HANDS_KEY) == admin_overview.HANDS_ALL)
            else:
                body = _activity_body(base, totals=totals, merged=merged, held=held, queue=queue, failures=failures,
                                      waiting=None if service[0] is None else int(service[0]["pending"]),
                                      oldest_s=None if service[0] is None else service[0]["oldest_s"],
                                      part_reviews=part_reviews, accounts=accounts, activity=activity, now=now,
                                      shown=admin_overview.accounts_shown(request.query_params.get("n"), len(accounts)))
            here = language.t("view.activity") if activity_view else tx("Summary")
            return _shell(request, who, f"diffox · {here}", body, current=view, days=days, conn=conn,
                          attention=attention)

    @app.get("/admin", response_class=HTMLResponse)
    def _installations(request: Request):
        return _fleet_page(request)

    @app.get(PREFERENCES, response_class=HTMLResponse)
    def _preferences(request: Request):
        """The operator's own preferences: the panel's language and who is signed in (`console_settings.prefs_view`).
        THE PANEL'S OWN PAGE SINCE THE NEW CONSOLE BECAME THE CONSOLE (2026-12-10): the menu linked the old console's
        `/console/preferences`, which a server serving the new console no longer draws, and an operator who pressed it
        landed in a customer's console."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        body = console_settings.prefs_view(base=_base(request), next_path=PREFERENCES, login=who.who,
                                           current_lang=language.current(), route=console_settings.OWN_PREFS_ROUTE)
        return _shell(request, who, f"diffox · {language.t('view.preferences')}", body, current="preferences")

    @app.get("/admin/search", response_class=HTMLResponse)
    def _search(request: Request):
        """Kayıt arama (premium panels S4, Task 9; `admin_search`): one box for what an operator pastes — an account login
        or id, a repository or a pull request (`#7`, `acme/api#7`), a delivery guid from the journal."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        # ONE READING OF A SEARCH (`records.search_text`): a NUL is the search without it, never a 500.
        q = _records.search_text(request.query_params.get("q"))
        base = _base(request)
        # AN EMPTY BOX IS A PAGE; A ONE-LETTER QUERY IS NOT A QUERY — `console._search` says why: the rail's Search row
        # lands here with no `q`, and bouncing it home left search unreachable (final review, 2026-09-14).
        if q and len(q) < 2:
            return RedirectResponse(f"{base}/admin", status_code=302)
        with opener() as conn:
            # `None` FROM `search_deliveries` IS "NOT ASKED" (under `DELIVERY_SEARCH_MIN`), never an empty list: the page
            # says the first in its one notice and the second as the group's "no match".
            reviews = metrics.search_reviews(conn, None, q, limit=metrics.SEARCH_ROWS) if q else []
            # HANDED WHAT WAS SHOWN AS `published`, as the customer's search is (`console._search`): the ending, the pill and
            # "{pub} of {found} shown" all read the pull request's count, and `review_flag("", published=0)` raises for a
            # review whose published findings were all kept off it. The engine's count stays in the rows it came from.
            shown_in = posted.shown_by_review(conn, [row[1] for row in reviews])
            reviews = [(*row[:9], shown_in[str(row[1])], *row[10:]) for row in reviews]
            body = admin_search.search_page(
                q=q, reading=admin_search.reading(q) if q else "",
                accounts=metrics.search_accounts(conn, q, limit=metrics.SEARCH_ROWS) if q else [],
                reviews=reviews,
                deliveries=metrics.search_deliveries(conn, q, limit=metrics.SEARCH_ROWS) if q else None,
                takes=admin_search.takes(), base=base, now=clock())
            return _shell(request, who, f"diffox · {tx('Search records')}", body, current="search", conn=conn)

    @app.get("/admin/book", response_class=HTMLResponse)
    def _book(request: Request):
        """Kârlılık and Fiyat ayrıntısı's old address. Both pages weighed what reviews were charged against what they cost,
        and nothing is charged (cleanup 8d of the own-key program: every revenue view goes), so the
        address — and every `?view=` it answered — leads to Özet, as the other old operator addresses lead to where their
        content went. `_guard` first, as every operator page."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        return RedirectResponse(f"{_base(request)}/admin", status_code=303)

    @app.get("/admin/models", response_class=HTMLResponse)
    def _models_page(request: Request):
        """Model maliyetleri: what the models cost, from the call ledger (premium panels S5, Task 9; Derli Toplu, 2026-09-24).
        OPERATOR ONLY, the fleet's own door: this page prints cost, model and stage.

        FIXED THIRTY DAYS (`admin_models.MODELS_DAYS`), whatever `?days=` an old bookmark carries; `?view=stages` is a 303 to the
        stage section, and every other value, an unknown one included, is this page. ONE CONNECTION, the frame included.

        A LEDGER NOBODY COULD READ IS ONE STATE FOR ALL THREE READS (`metrics.LEDGER_ERRORS`): the usage, the spend pace and the
        last day sit in one savepoint, so a table that is gone and a column that is gone take the same path — the page draws
        dashes and one notice, and the journal says which error it was. Nothing read before the failure is kept: half a ledger
        beside a notice that says it was unreadable would be a figure and a denial of it."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        base = _base(request)
        if (request.query_params.get("view") or "").strip() == "stages":
            return RedirectResponse(f"{base}/admin/models#{admin_models.STAGE_ID}", status_code=303)
        if (request.query_params.get("view") or "").strip() == "calls":
            return _calls_page(request, who, base)
        usage = last_day = pace = None
        with opener() as conn:
            def reads():
                usage_ = metrics.models_usage(conn, days=admin_models.MODELS_DAYS)
                spend_ = metrics.model_spend(conn)
                split_ = metrics.models_last_day(conn)
                return usage_, spend_, split_
            got, ledger_error = _read_ledger(conn, "models", reads)
            if got is not None:
                usage, spend, split = got
                last_day = {"total": spend["last_day"], "by_model": split}
                pace = {"per_day": spend["per_day"], "over_days": spend["over_days"]}
            body = admin_models.models_page(
                admin_models.ModelFacts(usage=usage, ledger_error=ledger_error, last_day=last_day, pace=pace), base=base)
            return _shell(request, who, f"diffox · {tx('Model costs')}", body, current="models", conn=conn)

    def _calls_page(request: Request, who, base: str):
        """Çağrılar, `/admin/models?view=calls` (premium panels S5, Task 10): the call ledger by model, provider, outcome and
        account, and — named as the reviews' bill, from another table — the bill by stage and the reading seat. The caller has
        already passed `_guard`. THE SAME FIXED THIRTY DAYS as Model maliyetleri, whatever `?days=` is asked.

        ONE CONNECTION, the frame included. The ledger is read in one savepoint under `metrics.LEDGER_ERRORS` (a table that is
        gone and a column that is gone are one state: dashes and one notice, the journal naming the error); THE BILL IS READ ONLY
        HERE, after it, and outside the guard — it is another table, and it draws whatever the ledger did."""
        with opener() as conn:
            usage, ledger_error = _read_ledger(conn, "calls", lambda: metrics.models_usage(conn, days=admin_models.MODELS_DAYS))
            stages = metrics.cost_by_stage(conn, days=admin_models.MODELS_DAYS)
            mix = metrics.models_mix(conn, days=admin_models.MODELS_DAYS)
            body = admin_models.calls_page(
                admin_models.CallsFacts(usage=usage, ledger_error=ledger_error, stages=stages, mix=mix), base=base)
            return _shell(request, who, f"diffox · {tx('Calls')}", body, current="models", conn=conn)

    @app.get("/admin/actions", response_class=HTMLResponse)
    def _actions_page(request: Request):
        """İşlem geçmişi (premium panels S5, Task 15; `admin_audit`): the changes the operator and the customers made, the whole fleet's
        `actions` table over the fixed `admin_audit.AUDIT_DAYS` — a bookmarked `?days=` answers and is ignored, the window being named in
        the page's lede. EVERYTHING IS READ ON ONE CONNECTION and the shell is drawn on it. `?kind=` and `?by=password` are the chips
        (an unknown kind reads as all), `?n=` is how many rows are shown (`admin_audit.shown_of`).

        OPERATOR ONLY, THE SAME DOOR AS EVERY OTHER FLEET PAGE: `_guard` first, exactly as `/admin/book` refuses a customer session. No
        customer page links here."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        days = admin_audit.AUDIT_DAYS
        asked = request.query_params
        with opener() as conn:
            counts = _records.action_counts(conn, since_days=days)
            kind, no_name = admin_audit.resolve((asked.get("kind") or "").strip(), (asked.get("by") or "").strip(), counts)
            shown = admin_audit.shown_of((asked.get("n") or "").strip(), admin_audit.total_of(counts, kind, no_name))
            feed = (_records.actions_page(conn, since_days=days, kind=kind or None, no_name=no_name, limit=shown) if shown else [])
            # THE NAMES FOR THE IDS THIS PAGE ALREADY HOLDS, `_book`'s own pattern: the feed answers with installation ids, and the scope
            # column names accounts.
            ids = sorted({int(r["installation_id"]) for r in feed})
            logins = ({int(i): login for i, login in conn.execute(
                "SELECT installation_id, account_login FROM installations WHERE installation_id = ANY(%s)", (ids,)).fetchall()}
                if ids else {})
            # ONE BATCHED LOOKUP FOR EACH KIND OF TARGET A SENTENCE NAMES, never a query per row: a `publish` row's target is
            # `"{review_id}#{seq}"` and the repository and pull request live on `reviews`; a `top_up` row's is the checkout's transaction,
            # and whether it landed is its payment's status.
            review_ids = sorted({r["target"].rpartition("#")[0] for r in feed if r["action"] == "publish" and r["target"]})
            reviews = ({rid: (repo, pr) for rid, repo, pr in conn.execute(
                "SELECT review_id, repo, pr FROM reviews WHERE review_id = ANY(%s)", (review_ids,)).fetchall()} if review_ids else {})
            txns = sorted({r["target"] for r in feed if r["action"] == "top_up" and r["target"]})
            payments = ({txn: status for txn, status in conn.execute(
                "SELECT transaction_id, status FROM payments WHERE transaction_id = ANY(%s)", (txns,)).fetchall()} if txns else {})
            now = clock()
            body = admin_audit.audit_page(rows=feed, logins=logins, ctx=admin_audit.Ctx(reviews=reviews, payments=payments, now=now),
                                          counts=counts, kind=kind, no_name=no_name, shown=shown, now=now, base=_base(request))
            return _shell(request, who, f"diffox · {tx('Audit history')}", body, current="actions", conn=conn)

    @app.get(admin_crashes.ROUTE, response_class=HTMLResponse)
    def _console_breaks_page(request: Request):
        """Konsol kırılmaları (`admin_crashes`): what the new console said when one of its screens broke, the last seen
        first. OPERATOR ONLY, THE SAME DOOR: `_guard` first."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        with opener() as conn:
            body = admin_crashes.page(crash_reports.recent(conn), now=clock())
            return _shell(request, who, f"diffox · {tx('Console breaks')}", body, current="console-errors", conn=conn)

    @app.get("/admin/back", response_class=HTMLResponse)
    def _back_page(request: Request):
        """Geri bildirim (premium panels S5, Task 13; `admin_feedback`): what readers said about the findings the pull requests
        showed, the whole fleet over the fixed `admin_feedback.DAYS` — a bookmarked `?days=` answers and is ignored, the window
        being named in the page's lede. EVERYTHING IS READ ON ONE CONNECTION and the shell is drawn on it. `?n=` is how many of
        the feed's rows are shown (`admin_feedback.shown_of`), one more being read to know whether there are more.

        OPERATOR ONLY, THE SAME DOOR: `_guard` first, as `/admin/book` and `/admin/actions` refuse a customer session."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        shown = admin_feedback.shown_of((request.query_params.get("n") or "").strip())
        days = admin_feedback.DAYS
        with opener() as conn:
            this = metrics.reactions_fleet(conn, days=days)
            before = metrics.reactions_fleet(conn, days=days, before=days)
            recent = metrics.recent_reactions(conn, days=days, limit=shown + 1)
            totals = metrics.totals(conn, days=days)
            votes = metrics.votes_by_lens_fleet(conn, days)
            failed = _agent_failures_or_none(conn, days)
            foot = admin_feedback.Foot(shown=totals["shown"], addressed=totals["addressed"], judged=totals["judged"],
                                       agent_failures=failed)
            body = admin_feedback.feedback_page(now=clock(), base=_base(request), this=this, before=before, recent=recent,
                                                shown=shown, foot=foot, categories=votes)
            return _shell(request, who, f"diffox · {tx('Feedback')}", body, current="back", conn=conn)

    def _hesaplar(request: Request, who, *, internal: bool, show: str, now, base: str):
        """Hesaplar (premium panels S5, Task 12; `admin_growth`), on ONE connection the shell is drawn on: `growth.load` once and
        every section a pure function of `growth.page`. The scope a reader came with is kept in every link (`accounts_href`)."""
        def to(*, internal: bool) -> str:
            return admin_growth.accounts_href(base, internal=internal, show=show)

        with opener() as conn:
            accounts = growth.load(conn, operator_ids=settings.operator_ids, since=growth.window_start(now))
            p = growth.page(accounts, now=now, internal=internal, show=show)
            switch = admin_growth.scope_switch(internal=internal, customers_href=to(internal=False),
                                               internal_href=to(internal=True))
            back = f"{base}/admin/growth" + ("?internal=1" if internal else "")
            if p["total"]:
                scope = admin_growth.scope_words(internal)
                w = p["weekly"]

                def list_href(wanted: str) -> str:
                    return admin_growth.accounts_href(base, internal=internal, show=wanted, anchor="#accounts")
                parts = [kit.metrics(admin_growth.strip(p["tiles"], internal=internal, base=base)),
                         admin_growth.path(p["path"], scope=scope),
                         admin_growth.weekly(w, names=admin_growth.week_names(w["weeks"]), scope=scope),
                         admin_growth.cohort_table(p["cohorts"], scope=scope),
                         admin_growth.speed(p["speed"], duration=ui.duration, scope=scope),
                         admin_growth.accounts_table(
                             p["listed"], now=now, base=base, scope=scope, internal=internal,
                             chips=admin_growth.chip_items(p["counts"], show, base=base, internal=internal))]
                body = admin_growth.accounts_page(switch=switch, back_href=back, internal=internal, parts=parts)
            else:
                body = admin_growth.accounts_page(
                    switch=switch, back_href=back, internal=internal, parts=[],
                    empty=admin_growth.empty_scope(left_out=p["left_out"], internal=internal,
                                                   include_href=to(internal=True)))
            return _shell(request, who, f"diffox · {language.t('view.accounts')}", body, current="growth", conn=conn)

    @app.get("/admin/growth", response_class=HTMLResponse)
    def _growth_page(request: Request):
        """Who installed, who stayed, who paid (spec 2026-09-21).

        OPERATOR ONLY, THE SAME DOOR as every fleet page: `_guard` first. `?internal=1` counts
        the internal accounts too; `?show=` narrows the list, and a value outside `growth.SHOWS`
        is the whole list rather than an empty one — an empty list would read as "nobody".
        The clock is the mount's, so the page and its tests read one `now`.

        GROWTH'S OWN SECOND LEVEL (Derli Toplu, task 19): `?view=` is the page's own
        resolution, the fleet's `_fleet_view` pattern — an unknown value lands on the first
        entry rather than a blank page. THE OLD FOURTH VIEW, `?view=traffic`, IS TRAFIK'S OWN PAGE NOW (premium panels S6):
        it is answered with a 303 to `/admin/traffic` BEFORE anything else reads the view, carrying `days` as `_days_in`
        reads it and nothing else, since `internal` and `show` are this page's.

        BÜYÜME IS THE BARE ADDRESS (premium panels S5, Task 11; `admin_growth`): any `?view=` the old page does not answer to
        is Büyüme, so a mistyped value lands on the page and not on a blank one. HESAPLAR IS `?view=accounts` (Task 12;
        `_hesaplar`), and the old `path` and `cash` views are 303s to where their content went.
        """
        who = _guard(request)
        if isinstance(who, Response):
            return who
        if (request.query_params.get("view") or "").strip() == "traffic":
            return RedirectResponse(
                f"{_base(request)}/admin/traffic"
                + (f"?days={_days_of(request)}" if "days" in request.query_params else ""), status_code=303)
        internal = request.query_params.get("internal") == "1"
        show = request.query_params.get("show") or "all"
        if show not in growth.SHOWS:
            show = "all"
        asked = (request.query_params.get("view") or "").strip()
        now = clock()
        base = _base(request)
        if asked in ("path", "cash"):
            # THE OLD VIEWS' CONTENT MOVED (premium panels S5, Task 12, map-growth D8): the path's strip, hands, path and weeks
            # are Hesaplar's, the cash view's chart is Büyüme's. A bookmark lands there with its scope; `show` goes where a list
            # is and is dropped where none is (`?view=cash` is the bare Büyüme).
            if asked == "path":
                return RedirectResponse(admin_growth.accounts_href(base, internal=internal, show=show), status_code=303)
            return RedirectResponse(f"{base}/admin/growth" + ("?internal=1" if internal else ""), status_code=303)
        if asked == "accounts":
            return _hesaplar(request, who, internal=internal, show=show, now=now, base=base)
        # BÜYÜME (premium panels S5, Task 11): a bare address and a value no view answers to are the new
        # page, read on ONE connection that the shell is drawn on. `?show=` and the old views' scope links are not its
        # concern; `?internal=1` widens its one population (`growth.scoped`).
        def to(*, internal: bool) -> str:
            return f"{base}/admin/growth" + ("?internal=1" if internal else "")

        with opener() as conn:
            accounts = growth.load(conn, operator_ids=settings.operator_ids, since=growth.window_start(now))
            p = growth.page(accounts, now=now, internal=internal, show="all")
            switch = admin_growth.scope_switch(internal=internal, customers_href=to(internal=False),
                                               internal_href=to(internal=True))
            hesaplar = admin_growth.accounts_href(base, internal=internal)
            if p["total"]:
                b = p["business"]
                body = admin_growth.growth_page(
                    switch=switch, internal=internal, figures=admin_growth.figures(b, internal=internal),
                    accounts=hesaplar)
            else:
                body = admin_growth.growth_page(
                    switch=switch, internal=internal, figures=[], accounts=hesaplar,
                    empty=admin_growth.empty_scope(left_out=p["left_out"], internal=internal,
                                                   include_href=to(internal=True)))
            return _shell(request, who, f"diffox · {language.t('nav.growth')}", body, current="growth", conn=conn)

    @app.get("/admin/traffic", response_class=HTMLResponse)
    def _traffic_page(request: Request):
        """Trafik (premium panels S6; `admin_traffic`), the site's counter as its own operator page. OPERATOR ONLY, THE
        SAME DOOR as every fleet page: `_guard` first. `?days=` is the period the other business pages read
        (`_days_of`); the body is drawn over ONE connection, which the shell is handed too.

        A HAND-TYPED ADDRESS NEVER FAILS: `?sort=` and `?dir=` are read by `traffic_page.sort_of` (an unknown key is the
        default sort, an unknown direction the one every key opens with), and each list's batch (`n_days`, `n_pages`,
        `n_posts`) by `admin_queue.shown_of` (the list's batch for anything that is not a positive number in ASCII digits,
        and never more than the list holds). Every batch key the address carries rides along in every list's "Show more"
        link; the sort rides along there unless it is the default (`admin_traffic.page`)."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        days = _days_of(request)
        base = _base(request)
        now = clock()
        # THE SITE'S POSTS AND TOPICS, FROM THE SITE (`site_plugin`): `None` when this server serves none, which the page
        # says rather than drawing an empty blog. The post files are parsed BEFORE the connection is taken.
        posts = site_plugin.posts(app, now)
        topics = site_plugin.topics(app)
        with opener() as conn:
            raw = traffic_page.load(conn, now=now, days=days, operator_ids=settings.operator_ids, posts=posts,
                                    topics=topics)
            t = traffic_page.page(raw)
            shown = admin_queue.shown_of(request.query_params.get("n_days", ""), len(admin_traffic.listed(t)),
                                         batch=traffic_page.DAYS_SHOWN)
            shown_pages = admin_queue.shown_of(request.query_params.get("n_pages", ""), len(t.pages),
                                               batch=traffic_page.PAGES_SHOWN)
            shown_posts = admin_queue.shown_of(request.query_params.get("n_posts", ""),
                                               len(t.posts) if t.posts is not None else 0,
                                               batch=traffic_page.POSTS_SHOWN)
            sort = traffic_page.sort_of(request.query_params.get("sort", ""), request.query_params.get("dir", ""))
            kept = {k: v for k, v in request.query_params.items() if _BATCH_KEY.fullmatch(k)
                    and v.isascii() and v.isdigit() and len(v) <= 9}   # every list's batch rides along (as long as `shown_of` reads it); each list drops its own
            body = admin_traffic.page(t, days=days, base=base, now=now, shown_days=shown, shown_pages=shown_pages,
                                      shown_posts=shown_posts, keep=kept, sort=sort)
            return _shell(request, who, f"diffox · {language.t('view.traffic')}", body, current="traffic", days=days,
                          conn=conn)

    @app.get("/admin/installations", response_class=HTMLResponse)
    def _installations_page(request: Request):
        """Müşteriler (premium panels S4, Task 10; `admin_customers`), on a loader of its own: every account as
        `_customers` reads it — a fixed four statements whatever the fleet's size, never a read per row — today's
        reviews across every account, and the accounts a search names (`metrics.matching_account_ids`, `/admin/search`'s
        one predicate). The chips count over every account and the search narrows the lit chip's rows; `?status=` names
        the chip (`admin_customers.chip_of`: an unknown one, or one that emptied, is Tümü), `?page=` the page of
        `kit.PAGE_ROWS` (past the last is the last). `?days=` from an old bookmark is read and ignored: the page reads its
        own thirty days. Everything is read on ONE connection, and the shell is drawn on it.

        EACH WAITING ROW SHOWN OPENS ITS ONAYLA DIALOG (Task 11, `admin_customers.approve_dialog`). A write that came back
        here names its account (`?i=`): Onayla's toast is worded from the `approve` row it left, and its refusals name the
        account.

        THE PAGE IS A KEY-ONLY FLEET'S (step 6 of the own-key program, PR 4): Anahtarsız among the chips, an Anahtar column,
        Anahtarsız as the third figure, and Onayla with no amount."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        base = _base(request)
        q = _records.search_text(request.query_params.get("q"))
        asked = (request.query_params.get("status") or "").strip()
        with opener() as conn:
            now = clock()
            customers = _customers(conn, now=now)
            counted = admin_customers.counts(customers)
            chip = admin_customers.chip_of(asked, counted)
            rows = admin_customers.listed(customers, chip, metrics.matching_account_ids(conn, q) if q else None)
            today = _reviews_today(conn)
            pages = max(1, -(-len(rows) // kit.PAGE_ROWS))
            page_no = min(_page_of(request), pages)
            first = (page_no - 1) * kit.PAGE_ROWS
            shown = rows[first:first + kit.PAGE_ROWS]

            def href(*, status: str = chip, query: str = q, page: int = 1) -> str:
                parts = ([("status", status)] if status != "all" else []) + ([("q", query)] if query else []) + (
                    [("page", str(page))] if page > 1 else [])
                return f"{base}/admin/installations" + (f"?{urlencode(parts, quote_via=quote)}" if parts else "")

            hidden = _hidden(who.form_token)
            lines = [admin_customers.row(c, base=base, opener=admin_customers.action(c, base=base, hidden=hidden), now=now)
                     for c in shown]
            pager = (kit.pager(first + 1, first + len(shown), len(rows),
                               prev=href(page=page_no - 1) if page_no > 1 else None,
                               next=href(page=page_no + 1) if page_no < pages else None) if rows else "")
            # WHAT A WRITE CAME BACK TO SAY, ABOUT THE ACCOUNT `i` NAMES (premium panels S4, Task 11): Onayla's toast is
            # worded from the `approve` row the write left, never from the address; its refusals name the account too.
            key = flash.read(request)
            named = _named_customer(request, customers)
            said = None if named is None else (_approved_said(conn, key, named.iid, named.login)
                                               or admin_account.standing_said(key, named.status, named.gone, named.login))
            # ONE DIALOG PER WAITING ACCOUNT THE PAGE DRAWS AN ONAYLA FOR — the note cards' and the shown rows', each account
            # once.
            noted = admin_customers.listed(customers, "pending", None)[:admin_customers.NOTES_SHOWN]
            waits = list({c.iid: c for c in [*noted, *shown] if _records.is_waiting(c.status, c.gone)}.values())
            # ONE NOTICE (§4.1): a write the page was sent back from that did not happen, else Ayrılan's own sentence.
            notice = (kit.bad_notice(flash.message(key, account=None if named is None else named.login, operator=True))
                      or kit.bad_notice(said)          # `status-gone`: the standing writer's, worded from the record
                      or (admin_customers.gone_notice() if chip == "gone" else ""))
            kept = hidden + admin_customers.list_fields(status=chip, q=q, page=page_no)
            dialogs = "".join(admin_customers.approve_dialog(
                iid=c.iid, login=c.login, installer_html=c.installer_html, waiting_prs=c.waiting_prs,
                action=f"{base}/admin/i/{int(c.iid)}/approve", hidden=kept) for c in waits)
            body = admin_customers.customers_page(
                figures=admin_customers.figures(customers, counted, now=now),
                waiting=admin_customers.pending_notes(customers, now=now, base=base),
                chips=admin_customers.chip_row(counted, chip, href=lambda key: href(status=key)),
                q=q, status=chip,
                table=admin_customers.table(lines, empty=admin_customers.empty(counted, q=q, clear=href(query="")),
                                            caption=admin_customers.list_caption()),
                pager=pager,
                today=admin_customers.today_line(today, cap=settings.daily_review_cap), dialogs=dialogs, notice=notice)
            return _shell(request, who, f"diffox · {tx('Customers')}", body, current="installations", conn=conn,
                          said=said)

    @app.get("/admin/queue", response_class=HTMLResponse)
    def _queue_page(request: Request):
        """İş kuyruğu (premium panels S4, Task 5): the last day's deliveries and the three tabs that list them, on a loader
        of its own — it used to ride the fleet's, which read the whole fleet to draw none of it.

        EVERYTHING IS READ ON ONE CONNECTION, and the shell is drawn on it (`conn=conn`): the counts, the view's rows and its
        own count (one statement, `metrics.queue_list`), which of the oldest deliveries a worker could hold it does hold, how many accounts waiting for
        approval have a pull request behind the gate, and the three spans of what the queue gave up on. A view is asked for
        by its address, an unknown one is the first, and `n` is how many rows (`admin_queue.shown_of`).

        THE OLD "IN PROGRESS" TAB IS "BEKLEYEN" NOW (spec §4.5 tail): a worker's claim is invisible to this connection, so a
        tab of `claimed` rows was empty on a live box, and the deliveries a worker holds stand first in Bekleyen under their
        own head. `?view=claimed` answers 302 there, keeping `days` if it was asked."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        base = _base(request)
        asked = (request.query_params.get("view") or "").strip()
        days = _days_of(request)
        if asked == "claimed":
            kept = f"&days={days}" if "days" in request.query_params else ""
            return RedirectResponse(f"{base}/admin/queue?view=pending{kept}", status_code=302)
        view = admin_queue.view_of(asked)
        with opener() as conn:
            counts = metrics.queue_counts(conn)
            whole = {"attention": counts["attention"], "pending": counts["pending"],
                     "latest": sum(counts["settled"].values())}[view]
            shown = admin_queue.shown_of(request.query_params.get("n", ""), whole)
            rows, total = metrics.queue_list(conn, view, limit=shown)
            # WHICH DELIVERIES A WORKER HOLDS is asked of the oldest `IN_FLIGHT_PROBE` that could be held — never of the rows
            # a tab lists: the card above the tabs says "in progress now" on all three and under every `?n=`, so it counts
            # one population, and says "at least" when the queue holds more than the probe reaches (`_in_flight`).
            held, held_partial = _in_flight(conn)
            gave_up = metrics.deliveries(conn, days=days)
            # "SIRADAKİLER" IS BEKLEYEN'S OWN FIRST ROWS (`metrics.queue_list`, the tab's statement and its order), read
            # only under the two tabs that are not Bekleyen: there the table is that list already.
            upcoming = (tuple(metrics.queue_list(conn, "pending", limit=admin_queue.NEXT_SHOWN)[0])
                        if view != "pending" and counts["pending"] else ())
            data = admin_queue.QueueData(
                counts=counts, rows=rows, total=total, in_flight=held,
                waiting_accounts=len(_records.waiting_deliveries(conn)),
                spans=(gave_up["failed_week"], gave_up["failed_recent"], gave_up["by_state"].get(_states.STATE_FAILED, 0)),
                days=days, in_flight_partial=held_partial, next_rows=upcoming)
            body = admin_queue.page(data, view=view, shown=shown, base=base, token_html=_hidden(who.form_token),
                                    now=clock(), notice=kit.bad_notice(flash.message(flash.read(request), operator=True)))
            return _shell(request, who, f"diffox · {_view_label('queue')}", body, current="queue", days=days, conn=conn)

    #: WHAT EACH OF `queue.requeue_outcome`'s ANSWERS IS SAID AS, on the tab the button was pressed on (`flash.TABLE`).
    requeue_said = {"queued": "requeue-queued", "refused": "requeue-refused"}

    @app.post("/admin/deliveries/{guid:path}/requeue")
    async def _requeue(request: Request, guid: str):
        """"Yeniden dene" (premium panels S4, Task 6): a delivery the queue gave up on goes back in it with its tries reset
        (`queue.requeue`, one compare-and-set), and the `requeue` audit row says who and what — written on the same
        connection, in the same transaction, and only when the row moved: a second press, or a stale tab on a row a
        worker has since taken, moves nothing and records nothing. The answer is 303 to the tab the form named, with the
        outcome's flash; an id no row answers to is 404.

        `{guid:path}` BECAUSE A JOB'S ID CARRIES `/` (`follow:{installation}:{repo}:{pr}:{sha}`): the form quotes it
        whole (`admin_queue.requeue_form`), the server hands the route the decoded path, and a plain `{guid}` would
        match none of its segments."""
        form = await _fields(request)
        who = _writable(request, form.get("token"))
        if isinstance(who, Response):
            return who
        view = admin_queue.view_of((form.get("view") or "").strip())

        def _write() -> Optional[str]:
            """The flash key of what happened, or `None` for an id no row answers to."""
            with opener() as conn:
                moved = _queue.requeue(conn, guid)
                if moved is None:
                    outcome = _queue.requeue_outcome(conn, guid)
                    return None if outcome == "missing" else requeue_said[outcome]
                _records.record_action(conn, **who.actor(), installation_id=moved.installation_id, action="requeue",
                                       target=guid, before={"state": _states.STATE_FAILED, "attempts": moved.attempts},
                                       after={"state": _states.STATE_PENDING, "attempts": 0})
                return "requeued"

        # OFF THE EVENT LOOP, for `_set_status`'s reason: a blocking query here stalls every webhook delivery arriving on
        # the same process.
        done = await run_in_threadpool(_write)
        if done is None:
            return Response(status_code=404)
        return RedirectResponse(f"{_base(request)}/admin/queue?view={view}&done={done}", status_code=303)

    @app.post("/admin/i/{installation_id}/status")
    async def _set_status(request: Request, installation_id: int):
        """Move an installation between its three standings — and answer where the form says it was pressed (premium panels
        S4, Task 18). `back=settings` (Müşteri › Ayarlar) comes back to the tab with `done=stopped`, `restarted` or
        `set-pending`, a wrong name `stop-unnamed` (the dialog it was typed in, `#stop`) and a departed account's `allowed`
        `status-gone`; `back=installations` (Müşteriler's "Yeniden başlat") comes back to the list with the same keys and the
        account (`i`). A POST WITHOUT `back` KEEPS TODAY'S ANSWER — the redirect to the fleet, the plain-text 400 for a name
        that did not match, the 404 — except `allowed` for an installation GitHub uninstalled, which the WRITER refuses
        (`records.InstallationGone`) and which is a 409 here; `diffox-installations --set` is refused the same way.

        A FORM THAT NAMES THE STANDING IT WAS DRAWN FROM (`expect`: both "Yeniden başlat" buttons, which can only admit) IS A
        COMPARE-AND-SET (final review M4): the writer moves a row only while it is in that standing, and when it is not, nothing
        is written — no status, no meter, no `actions` row — and the page says the standing changed (`status-changed`; a bare
        POST gets a 409). A POST with no `expect` moves whatever the row is, as it always did."""
        form = await _fields(request)
        who = _writable(request, form.get("token"))
        if isinstance(who, Response):
            return who
        status = form.get("status", "")
        back = form.get("back")
        expect = form.get("expect")
        # 🔴 THE WHITELIST IS THE POINT, AND THE COLUMN HAS NO `CHECK`. `webhook` decides
        # whether to review at all by comparing this value to `ALLOWED_STATUS`; a value
        # outside the three it knows is not a new policy, it is a gate that can no longer
        # fire. Compared against `records.STATUSES` so the set is the service's, not this
        # file's.
        if status not in _SETTABLE:
            return Response(status_code=400)

        # 🔴 ONE CONNECTION, AND THE OLD SHAPE WAS REVIEWING FOR FREE FOREVER. This
        # committed the status UPDATE on one connection and the meter's start +
        # `release_waiting` on a SECOND, so anything failing between them left the
        # installation `allowed` with no ledger row while a balance still gated reviews.
        # `_approve` below already did both halves in one transaction and is the shape
        # this now follows.
        #
        # AND THE UPDATE IS `records.set_status` RATHER THAN A HAND-WRITTEN ONE: it is
        # the service's own writer, it refuses a value outside `STATUSES` by name, and
        # it is where a `blocked` transition stops the deliveries already waiting to be
        # claimed — which a statement written here would not do for the CLI.
        def _write() -> int:
            with opener() as conn:
                # 🔴 STOPPING A PAYING ACCOUNT ASKS FOR ITS NAME, AND ASKS HERE (panel
                # denetimi, 2026-09-18). `Credit` and `Block` sat eight pixels apart in the
                # installation page's title band with the amount pre-filled, and both
                # landed on one click: `grep -c confirm` over this file answered 0. The
                # check is on the ROUTE and not in the browser because these pages carry
                # one `<script>` (ui.py's theme bootstrap) — an `onsubmit` confirm would be
                # the only thing here that stops working with JavaScript off, and it guards
                # nothing against a reloaded POST. The account's OWN name, because a second
                # button is still one click from the first, and because the operator with
                # two installation tabs open is the misclick this is for.
                #
                # ONLY `blocked`: `allowed` and `pending` are recoveries. A confirmation on
                # every status write is a habit an operator learns to type through, which
                # is a gate that has stopped being one.
                if status == "blocked":
                    named = conn.execute(
                        "SELECT account_login FROM installations WHERE installation_id = %s",
                        (installation_id,)).fetchone()
                    # 404 BEFORE 400: an installation that is not there was never the
                    # operator mistyping a name, and `set_status` below answers the same.
                    if named is None:
                        return 0
                    if (form.get("confirm") or "").strip() != named[0]:
                        return _UNNAMED
                try:
                    # THE OLD VALUE IS KEPT, because `set_status` answers it and this route
                    # used to drop it: "allowed them" and "they were already allowed" are
                    # different facts, and `actions` is where the difference is kept.
                    was = _records.set_status(conn, installation_id, status, expect=expect)
                except _records.StandingChanged:
                    # THE FORM WAS DRAWN FOR ANOTHER STANDING (final review M4): the writer raised before anything moved, and
                    # this only says so.
                    return _CHANGED
                except _records.UnknownInstallation:
                    # 404 AND NOT A 500, unchanged: the hand-written UPDATE answered
                    # `rowcount = 0` for a row that is not there and the route turned
                    # that into a 404. `set_status` raises instead, and the operator is
                    # owed the same answer.
                    return 0
                except _records.InstallationGone:
                    # `allowed` FOR AN INSTALLATION GITHUB UNINSTALLED (premium panels S4, Task 18, defect 2): the writer
                    # refused before anything moved — no status, no meter, no row in `actions` — and this only says so.
                    return _GONE
                # 🔴 AND WHAT WAS WAITING FOR IT is `set_status`'s now, on this connection
                # and inside this transaction: `allowed` starts the meter — an "Allow" with
                # no money behind it is counted from its first review, not free — and only
                # an account that stores its key has what the allowlist held released.
                # It moved there from here so `diffox-installations --set` admits the same
                # way; the command line had kept "reviewing for free forever" open.
                # ON THIS CONNECTION, after the change it records and inside the same
                # transaction: a status that did not commit leaves no row saying it did.
                # COMPARED, like the settings route below: "Allow" on an installation that
                # was already allowed moved nothing, and a row saying `allowed → allowed`
                # would be counted as a change by everyone who reads this table.
                moved = _records.changed({"status": was}, {"status": status})
                if moved:
                    _records.record_action(conn, **who.actor(),
                                           installation_id=installation_id, action="status",
                                           before=moved[0], after=moved[1])
                return 1

        # OFF THE EVENT LOOP. This handler is `async` only because reading the body is,
        # and a blocking query on the loop stalls every webhook delivery arriving on the
        # same process — the panel taking down the thing it exists to observe.
        outcome = await run_in_threadpool(_write)
        if outcome == _UNNAMED and back == "settings":
            # FROM AYARLAR'S DIALOG THE REFUSAL COMES BACK TO IT (Task 18): the sentence under the field it was typed in
            # (`stop-unnamed`), what was typed with it, the address opening the dialog again. A redirect here is not the
            # silent refusal the paragraph below warns of — the page says why — and nothing was written.
            return _to_settings(request, installation_id, form, "stop-unnamed", typed=form.get("confirm") or "")
        if outcome == _UNNAMED:
            # PLAIN TEXT AND NOT A REDIRECT: a redirect back to the page would show the
            # account still running with nothing saying why, which is the silent-refusal
            # shape `CLAUDE.md` puts first.
            # THE RENAME IS NAMED because the page and the gate read `account_login` at
            # two different moments ON PURPOSE — the gate cannot trust a name the page
            # handed the browser, or it would be confirming its own output. The window is
            # small and it fails closed, but an operator who typed exactly what the page
            # showed is owed the one explanation that is not "you mistyped".
            return Response("Blocking asks for the account's own name, and the name typed "
                            "did not match. Nothing changed. If the account was renamed "
                            "since this page was drawn, reload it and use the new name.",
                            status_code=400, media_type="text/plain; charset=utf-8")
        if outcome == 0:
            return Response(status_code=404)

        def _list_answer(done: str) -> RedirectResponse:
            """MÜŞTERİLER'S YENİDEN BAŞLAT (`back=installations`, Task 10) comes back to the list it was pressed on, naming the
            account it was pressed for (`i`): the list words the toast from that account's standing."""
            return RedirectResponse(f"{_base(request)}/admin/installations?done={done}&i={installation_id}", status_code=303)

        if outcome == _CHANGED:
            # A STALE FORM IS TOLD SO, where it came from; a bare POST gets the 409 (a conflict with what the row is now).
            if back == "settings":
                return _to_settings(request, installation_id, form, "status-changed")
            if back == "installations":
                return _list_answer("status-changed")
            return Response("The standing of this installation changed since the form was drawn. Nothing changed.",
                            status_code=409, media_type="text/plain; charset=utf-8")
        if outcome == _GONE:
            # THE WRITER REFUSED, so a form that named where it came from is told there and a bare POST gets the 409 it
            # always could have had — "allowed" for a departed row is a conflict with what the row is, not a mistyped name.
            if back == "settings":
                return _to_settings(request, installation_id, form, "status-gone")
            if back == "installations":
                return _list_answer("status-gone")
            return Response("This installation was uninstalled from GitHub, so it cannot be allowed. Nothing changed.",
                            status_code=409, media_type="text/plain; charset=utf-8")
        done = {"blocked": "stopped", "allowed": "restarted", "pending": "set-pending"}[status]
        if back == "settings":
            return _to_settings(request, installation_id, form, done)
        if back == "installations":
            return _list_answer(done)
        return _back(request, installation_id if back == "installation" else None)

    @app.post("/admin/i/{installation_id}/internal")
    async def _set_internal(request: Request, installation_id: int):
        """Count the account as internal on Growth, or as a customer again (spec 2026-09-21).

        THE MARK IS THE ACCOUNT'S: `records.mark_internal` writes every installation of it, so
        the button on any one of its pages moves all of them. The audit row is written on the
        same connection and only when something moved — a second press of the same button is
        not a second decision, and `actions` would count it as one.
        """
        form = await _fields(request)
        who = _writable(request, form.get("token"))
        if isinstance(who, Response):
            return who
        wanted = form.get("internal")
        to_settings = form.get("back") == "settings"
        if wanted not in ("0", "1"):
            # FROM AYARLAR the refusal is the page's one notice (premium panels S4, Task 18); a bare POST keeps its 400.
            return _to_settings(request, installation_id, form, "not-saved") if to_settings else Response(status_code=400)
        on = wanted == "1"

        def _write() -> bool:
            with opener() as conn:
                try:
                    was = _records.mark_internal(conn, installation_id, on)
                except _records.UnknownInstallation:
                    return False
                if was != on:
                    _records.record_action(conn, **who.actor(), installation_id=installation_id,
                                           action="internal", before={"internal": was},
                                           after={"internal": on})
                return True

        # OFF THE EVENT LOOP, for `_set_status`'s reason: a blocking query here stalls every
        # webhook delivery arriving on the same process.
        if not await run_in_threadpool(_write):
            return Response(status_code=404)
        return _to_settings(request, installation_id, form, "saved-internal") if to_settings else _back(request, installation_id)

    @app.post("/admin/i/{installation_id}/approve")
    async def _approve(request: Request, installation_id: int):
        """A waiting account's one hand: admit it, with no credit, and release what waited when it stores its key.

        NO AMOUNT IS READ (step 6 of the own-key program, PR 4): the dialog draws no field, and an amount a stale form or a
        hand-made POST still carries is not credited — the writer takes none (`records.approve`, cleanup 8b). The row says
        `own_key_only` rather than an amount nobody gave.

        ONLY WHAT STILL WAITS IS ADMITTED, and the writer decides (`records.approve`, premium panels S4, defect 1): a stale
        form, a hand-made POST or a second hand finds the row no longer `pending` and installed, writes nothing, and comes
        back with `approve-stale`. The toast is the page's to draw, from the `approve` row written here in the same
        transaction — never from the form or the address (`_approved_said`)."""
        form = await _fields(request)
        who = _writable(request, form.get("token"))
        if isinstance(who, Response):
            return who
        back = form.get("back")
        base = _base(request)

        def _there(done: str) -> RedirectResponse:
            """Where the form came from, with `done` and the account `i` (the list): the list with its chip, search and
            page, or the Müşteri page; a POST without `back`, the list — the bare 303 to `/admin` stays for a success,
            which is today's answer."""
            tail = [("done", done)] + ([("i", str(installation_id))] if back != "installation" else [])
            if back == "installation":
                where, keep = f"{base}/admin/i/{installation_id}", []
            else:
                where = f"{base}/admin/installations"
                keep = [(k, form[k]) for k in ("status", "q", "page") if back == "installations" and form.get(k)]
            return RedirectResponse(f"{where}?{urlencode(keep + tail, quote_via=quote)}", status_code=303)

        answered = back in ("installations", "installation")

        def _admit() -> "int | None":
            """Rows admitted (0 or 1), or `None` for no such installation."""
            with opener() as conn:
                if _records.admission_state(conn, installation_id) is None:
                    return None
                # NO CREDIT AT ALL (step 6 of the own-key program): no signup grant and no amount — none is read from the
                # form, and the writer takes none (cleanup 8b) — so nothing reaches the ledger.
                changed = approve(conn, installation_id)
                if changed:
                    # AN ACCOUNT WITH NO KEY OF ITS OWN HOLDS WHAT WAITED UNTIL IT STORES ONE; one that stores a key has it
                    # released now. The one gate says which (`held_back`).
                    if held_back(conn, installation_id) == _records.HELD_NO_KEY:
                        print(f"diffox: installation {installation_id} approved with no credit; it stores no Anthropic "
                              "key, so what waited stays waiting until it stores one", file=sys.stderr)
                    else:
                        freed = release_waiting(conn, installation_id)
                        print(f"diffox: installation {installation_id} approved with no credit; "
                              f"{freed} waiting delivery(s) released", file=sys.stderr)
                    # `before` IS NOT CAPTURED, as it never was: the compare-and-set admits only a `pending` row
                    # (`records.approve`), so a `before` would repeat the writer's own guard. THE ROW SAYS WHY NO CREDIT
                    # CAME (`own_key_only`), and names no amount: an `amount_usd` of "0" with no grant would read as "had
                    # their credit before" on the toast and the audit, a grant that never happened.
                    _records.record_action(conn, **who.actor(), installation_id=installation_id, action="approve",
                                           after={"status": "allowed", "own_key_only": True})
                return changed

        changed = await run_in_threadpool(_admit)
        if changed is None:
            return Response(status_code=404)
        if changed == 0:
            return _there("approve-stale")
        return _there("approved") if answered else _back(request, None)

    def _reviews_list(request: Request, who: "_Identity", conn, row: dict, *, here: str, days: int) -> Response:
        """The account's reviews (premium panels S4, Task 13; `admin_reviews`): the console's list — its chips, repository
        select, "PR ara", pager and "CSV indir" — with the operator's row, from `records.review_list`'s reads on the
        request's one connection, the shell drawn on it. The filters are the address's (`admin_reviews.filters`), the CSV's
        too, so the sheet is the table."""
        status, repo, q = admin_reviews.filters(request.query_params)
        login = row["account_login"]
        listed = _records.review_list(conn, int(row["installation_id"]), days=days, repo=repo, status=status, q=q,
                                      page_no=_page_of(request), size=admin_reviews.PAGE)
        body = admin_reviews.page(login=login, here=here, days=days, listed=listed, status=status, repo=repo, q=q,
                                  now=clock())
        return _shell(request, who, f"diffox · {login} · {language.t('nav.reviews')}", body, current="installations",
                      days=days, conn=conn)

    @app.get("/admin/i/{installation_id}", response_class=HTMLResponse)
    def _one(request: Request, installation_id: int):
        """Müşteri (premium panels S4, Task 12 onward; `admin_account`): the account's head over the tab its address asks
        for — `admin_account.tab_of`'s answer, an unknown one Özet. An id no installation answers to is a 404, never a
        crash.

        `?tab=reviews` IS A PAGE OF ITS OWN (Task 13): the account's reviews list (`_reviews_list`), drawn under no head —
        Özet's "Tümünü gör". AN OLD ADDRESS LANDS WHERE ITS CONTENT WENT, the period kept: `?view=stages` on Özet is a 303
        to its card, "Aşamaya göre maliyet" (`#mst-h-stages`), `?view=repos` and `?view=breakdown` to Depolar (Task 16:
        its table, and the quality figures in its card's foot), and `?tab=payments` to Bakiye's "Ödemeler" (`#mst-h-pay`,
        Task 15) — its old pager's `page` and `per` page nothing there and are not carried.

        A REPOSITORY THE DEPLOYMENT MAPS names its arm on Depolar (`settings.mapped_arm`, handed to the tab as `mapped`).
        TESLİMATLAR (Task 17) reads one UTC day, `?day=YYYY-MM-DD` (Kayıt arama's link to a delivery's own day) or today's.
        AYARLAR (Task 18) is drawn from the row, how Growth counts the account (the head's own read), the product the box runs
        it on (`preferences.account_choice`: the one resolved arm its book is named by) and its own reads (`_one_reads`).

        EVERYTHING IS READ ON ONE CONNECTION, and the shell is drawn on it (`conn=conn`): the head's reads, on every tab —
        the row, the repositories it was reviewed in, how Growth counts it, what a write came back to say — then only what the asked tab draws
        (`_one_reads`).

        WHAT A WRITE CAME BACK TO SAY: Onayla's toast, drawn from this account's `approve` row (`_approved_said`), never from
        the address; a stale approve as the page's one notice.

        THE ACCOUNT'S WORK RUNS ON ITS OWN KEY OR NOT AT ALL (step 6 of the own-key program, PR 4): no Kredi ekle and no
        dialog for it, Onayla with no amount, Bakiye named "Ödemeler" and holding only them, Özet with no Tahsil edilen or
        Çarpan, and the one notice naming a missing key — asked of the key store (`records.holds_own_key`, the gates' own
        question), never of the meter."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        base = _base(request)
        asked = (request.query_params.get("tab") or "").strip()
        tab = admin_account.tab_of(asked)
        view = (request.query_params.get("view") or "").strip()
        days = _days_of(request)
        here = f"{base}/admin/i/{int(installation_id)}"
        with opener() as conn:
            # BY NAME, FROM THE LIST THE SELECT WAS BUILT FROM (`_ONE_COLUMNS`) — the fleet's rule on the page that names
            # one account.
            found = conn.execute(f"SELECT {', '.join(_ONE_COLUMNS)} FROM installations "  # noqa: S608
                                 "WHERE installation_id = %s", (installation_id,)).fetchone()
            if found is None:
                # A 404 AND NOT A CRASH: an id in a URL is whatever somebody typed.
                return Response(status_code=404)
            row = dict(zip(_ONE_COLUMNS, found))
            if asked == "reviews":
                return _reviews_list(request, who, conn, row, here=here, days=days)
            # AFTER THE 404 (Task 13's review): an id no installation answers to is a 404 at any of its addresses.
            if tab == "overview" and view == "stages":
                return RedirectResponse(f"{here}?tab=overview&days={days}#mst-h-stages", status_code=303)
            if tab == "overview" and view in _DEPOLAR_VIEWS:
                return RedirectResponse(f"{here}?tab=repos&days={days}", status_code=303)
            if asked == "payments":
                return RedirectResponse(f"{here}?tab=balance&days={days}#mst-h-pay", status_code=303)
            login, status, gone = row["account_login"], row["status"], row["uninstalled_at"] is not None
            waiting = _records.is_waiting(status, gone)
            if tab == "deliveries" and request.query_params.get("delivery"):
                # A DELIVERY KAYIT ARAMA OPENED (`admin_search`): the tab grows its batch to hold the row and anchors on it, by
                # an address that carries both (`?n=` and `#d-{place}`), so a reload and "Daha fazla göster" start from there.
                # A delivery this day of this account does not hold is the tab as asked.
                day = fmt.read_day(request.query_params.get("day") or "") or fmt.utc_day(clock())
                place = metrics.delivery_place(conn, installation_id=installation_id, day=day, waiting=waiting,
                                               delivery_id=request.query_params["delivery"])
                if place is not None:
                    # CAPPED AT THE DAY'S ROW COUNT (`delivery_batch_for`): the count alone is one statement, on a path only a
                    # search link takes.
                    day_total = metrics.deliveries_on(conn, installation_id=installation_id, day=day, limit=0,
                                                      waiting=waiting)[1]
                    n = admin_account.delivery_batch_for(place, admin_account.delivery_n(request.query_params.get("n") or ""),
                                                         total=day_total)
                    grown = f"&n={n}" if n > admin_account.DELIVERY_BATCH else ""
                    return RedirectResponse(f"{here}?tab=deliveries&days={days}&day={day.isoformat()}{grown}#d-{place}",
                                            status_code=303)
            repos = metrics.reviewed_repo_counts(conn, [installation_id])
            counted = growth.counted_as(conn, installation_id, operator_ids=settings.operator_ids)
            installer = _installer_facts((row["sender_login"], row["sender_created_at"], row["gate_verdict"]), now=clock())
            key = flash.read(request)
            # AYARLAR' WRITERS TOO (Task 18): a standing's toast is worded only while the account stands as the key claims, and a
            # saved setting names the value this row holds — the address names neither.
            said = (_approved_said(conn, key, installation_id, login)
                    or admin_account.standing_said(key, status, gone, login)
                    or (admin_account.saved_said(key, product=row["default_product"], lang=row["lang"], counted=counted)
                        if tab == "settings" else None))
            hidden = _hidden(who.form_token)
            # NO KREDİ EKLE (step 6 of the own-key program, PR 4): the head draws no hand for it (`admin_account.hands`), so
            # no dialog either. ONAYLA'S DIALOG ONLY WHILE THE ACCOUNT WAITS (R36a, Task 11's), posting back here.
            dialogs = ""
            if waiting:
                waits = _records.waiting_deliveries(conn, installation_id=installation_id)
                dialogs += admin_customers.approve_dialog(
                    iid=installation_id, login=login, installer_html=installer,
                    waiting_prs=waits[installation_id] if installation_id in waits else 0, action=f"{here}/approve",
                    hidden=hidden + '<input type="hidden" name="back" value="installation">')
            # ONE NOTICE (§4.1): a write the page came back from that did not happen, else the account's own standing or
            # its missing key (`admin_account.notice_of`).
            notice = (kit.bad_notice(flash.message(key, account=login, operator=True))
                      or kit.bad_notice(said)          # `status-gone`: the standing writer's, worded from the record
                      or admin_account.notice_of(status, gone, keyed=_records.holds_own_key(conn, installation_id)))

            def period_href(n: int) -> str:
                """The period keeps the tab."""
                return f"{here}?tab={tab}&days={n}"

            head = admin_account.head(
                login=login, standing=admin_account.standing_word(status, gone),
                meta=admin_account.meta(repos=repos[installation_id] if installation_id in repos else 0,
                                        iid=installation_id, installed=row["installed_at"], installer_html=installer,
                                        counted=counted, gone_at=row["uninstalled_at"]),
                back=f"{base}/admin/installations",
                period=kit.period(period_href, days) if tab in admin_account.PERIOD_TABS else "",
                actions=admin_account.hands(iid=installation_id, login=login, waiting=waiting),
                notice=notice, tabs=admin_account.tabs(here, tab, days))
            # ONE CLOCK FOR THE TAB'S READS AND ITS DRAWING: Teslimatlar reads the day it then names "Bugün".
            now = clock()
            body = _render_one(row, token=who.form_token, base=base, tab=tab, days=days, counted=counted,
                               deployment_daily=settings.daily_review_cap, ultra_selectable=settings.ultra_selectable,
                               choice=preferences.account_choice(row["default_product"], settings),
                               now=now, mapped=lambda repo: mapped_arm(settings, repo),
                               **_one_reads(conn, installation_id, tab=tab, days=days, request=request, now=now,
                                            waiting=waiting))
            title = admin_account.tab_label(tab)
            return _shell(request, who, f"diffox · {login} · {title}",
                          admin_account.page(head=head, body=body, dialogs=dialogs),
                          current="installations", days=days, conn=conn, said=said)

    @app.get("/admin/i/{installation_id}/r/{review_id}", response_class=HTMLResponse)
    def _review_page(request: Request, installation_id: int, review_id: str):
        """İnceleme, one review, as the operator reads it (premium panels S4, Task 14; `operator_review`): the console's page
        with what only the operator reads. EVERYTHING IS READ ON ONE CONNECTION and the shell is drawn on it (`conn=conn`);
        the pull request's title is never asked of GitHub (D1). An id this installation holds no review under is a 404."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        here = f"{_base(request)}/admin/i/{installation_id}"
        with opener() as conn:
            review = review_for(conn, installation_id, review_id)
            if review is None:
                return Response(status_code=404)
            rows = findings_for(conn, review_id)
            body = operator_review(review, rows, here=here, now=clock())
            return _shell(request, who, f"diffox · {review[1]} · #{int(review[2])}", body, current="installations",
                          conn=conn)

    @app.get("/admin/i/{installation_id}/reviews.csv")
    def _reviews_csv(request: Request, installation_id: int):
        """The account's reviews as a sheet, under the list's own filters (`admin_reviews.filters`) and predicate
        (`records.reviews_where`), in its order: "CSV indir" downloads the table it stands over (premium panels S4, Task 13).
        The operator's sheet keeps `dollars`, the cost the customer's never carries, and writes its numbers locale-neutral
        (`reviews_csv`)."""
        who = _guard(request)
        if isinstance(who, Response):
            return who
        days = _days_of(request)
        status, repo, q = admin_reviews.filters(request.query_params)
        with opener() as conn:
            where, args = _records.reviews_where(installation_id, days, repo, status, q)
            rows = conn.execute(_records.REVIEW_COLUMNS + where + _records.REVIEW_ORDER, args).fetchall()
        return Response(reviews_csv(rows), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="diffox-reviews-{installation_id}-{days}d.csv"'})

    @app.post("/admin/i/{installation_id}/settings")
    async def _set_settings(request: Request, installation_id: int):
        form = await _fields(request)
        who = _writable(request, form.get("token"))
        if isinstance(who, Response):
            return who
        # 🔴 AUTH RUNS FIRST, LIKE EVERY OTHER CHECK IN THIS HANDLER. This refusal used to
        # sit ABOVE `_writable`, so an anonymous POST — no Authorization header, no session
        # cookie — carrying `privacy=x` answered a bare 400 instead of the 401-with-
        # challenge every other request to this admin-only route gets: proof the field
        # exists, handed out before the caller proved who they are. Every other validation
        # in this handler (the caps below, the unknown-key drops) already ran after
        # `_writable`; this was the one exception, found by review.
        # `test_the_panel_offers_no_privacy_control_and_refuses_one_in_a_post` now pins an
        # anonymous POST at 401, not 400, so the order cannot regress silently again.
        #
        # NORMALISED ONCE, so the gate right below and the two loops further down all read
        # the SAME set — CLAUDE.md: a gate and the value it selects must search the same
        # set. Before this the refusal matched only the literal key "privacy" while the
        # loops below matched "lang"/"summary_mode"/the caps the same exact-case,
        # unstripped way — consistent with each other, but a submitted `Privacy` (or a
        # padded ` privacy `) satisfied none of them: not refused, not stored, just
        # silently dropped. One normalised view fixes every call site instead of giving
        # the gate a private, differently-spelled notion of "is this the privacy key"
        # that the loops below don't share.
        nform = {name.strip().lower(): value for name, value in form.items()}
        # `back=settings` (premium panels S4, Task 18) ANSWERS EVERY OUTCOME WITH A 303 TO THE TAB: what was saved
        # (`saved-<what>`), the ceiling boxes a refused post got wrong (`limits-invalid`, naming each) or the page's one
        # notice (`not-saved`) — the console's own vocabulary (`console_settings.SAVED_WHAT`). A POST without it keeps the
        # bare 400 and the redirect it always had.
        to_settings = nform.get("back") == "settings"

        def _refused() -> Response:
            return _to_settings(request, installation_id, nform, "not-saved") if to_settings else Response(status_code=400)

        # 🔴 REMOVED BY DECISION, NOT LEFT OVER (one mode, never stored). This panel was
        # `installations.privacy`'s only writer. A `<select>` used to offer two values and
        # a POST carries anything a browser did not render, so the key is refused outright
        # — no caller, not even one holding a valid form token, stores a value the child
        # can no longer read.
        # 🔴 AND `summary_mode`, BY THE SAME DECISION'S SHAPE (2026-09-21): it reached the
        # engine as `DIFFOX_SUMMARY` and nothing read it, so a stored value is one no review
        # ever changes on. Refused whole, like `privacy`, rather than dropped from the set:
        # a dropped key would save the language beside it and answer as if all of it had.
        # AND `publish_floor` SINCE 2026-10-08, for the same reason: the sensitivity took its place on every surface, and
        # a stale form must not save the rest around a choice nothing reads any more. AND THE LEVEL'S OWN FIELDS SINCE
        # 2026-10-27 (`preferences.RETIRED_LEVEL_FIELDS`, the set the console's doors refuse): the level left the product.
        if ("privacy" in nform or "summary_mode" in nform or "publish_floor" in nform
                or not preferences.RETIRED_LEVEL_FIELDS.isdisjoint(nform)):
            return _refused()
        # BLANK MEANS "FOLLOW THE DEPLOYMENT DEFAULT", which is a real third state and
        # not a missing answer: the columns are nullable precisely so an installation can
        # decline to choose. It is stored as `None` and never as `""` — an empty string
        # is a value that exists and behaves like an absence, which is the shape this
        # repository names as its recurring defect.
        # REFUSED HERE RATHER THAN BY POSTGRES: the CHECK on these columns would answer a typo with a 500 over a
        # rolled-back transaction, which tells the operator nothing about which box was
        # wrong. Blank is not a typo — it is the third state, and it clears the ceiling.
        #: 🔴 ABSENT AND EMPTY ARE TWO ANSWERS, AND `form.get(name, "")` HAS ONE. A field
        #: the caller never sent means "leave this alone"; a field sent empty means
        #: "clear the ceiling". Collapsing them makes any partial POST — a script, a
        #: `curl`, this repository's own older test, which sends `lang` and nothing else —
        #: silently wipe the customer's plan on its way past. Read with `in`, which is the
        #: rule CLAUDE.md states for exactly this shape.
        #:
        #: The browser never sees the difference: every box is always in the form.
        #:
        #: 🔴 AND THE GUARD ORIGINALLY COVERED ONLY THE TWO NEW FIELDS — in this handler,
        #: eight lines under the paragraph announcing it as fixed. `lang` and
        #: `summary_mode` went on being read with `form.get(name, "")` and appended
        #: unconditionally, and the new ceiling boxes are exactly what makes a
        #: ceiling-only POST the natural shape: `-d 'token=…&daily_review_cap=9'`
        #: answered 303 and left `lang=NULL, summary_mode=NULL`, so every review for that
        #: customer went out in the deployment's language with nothing recorded to say a
        #: setting had been cleared. Confirmed by running it, by this repository's own
        #: audit. The branch's own new test covered only the mirror case.
        columns: list = []
        values: list = []
        # THE KEY LIST IS `_SETTINGS_KEYS`' OWN, never a second tuple typed here: that
        # constant is what the "every knob has a label" test (and the actions feed's
        # own `admin_audit.SETTINGS_LABEL`) reads too, so a knob added to only one of the three
        # would be caught rather than silently under- or over-covered.
        for name, known in zip(_SETTINGS_KEYS[:1], (_records.LANGS,)):
            if name not in nform:
                continue
            columns.append(f"{name} = %s")
            # BLANK MEANS "FOLLOW THE DEPLOYMENT DEFAULT", a real third state: the columns
            # are nullable precisely so an installation can decline to choose. Stored as
            # `None` and never as `""` — an empty string is a value that exists and
            # behaves like an absence, the shape this repository names as its recurring
            # defect.
            typed = nform[name].strip() or None
            # A VALUE THE PRODUCT KNOWS, or nothing. The console goes through
            # `records.update_installation_settings`, which refuses anything else; this
            # door wrote the form raw, and `i18n.for_tenant` resolves an unknown code to
            # the DEFAULT — so `lang=english` sent a customer's reviews out in Turkish.
            if typed is not None and typed not in known:
                return _refused()
            values.append(typed)
        # THE THREE CEILINGS ARE READ BY THE CONSOLE'S OWN READER (`records.read_ceiling`): blank is
        # NULL, anything else a whole number at or above that ceiling's floor (`CEILING_FLOORS` —
        # zero is a BLOCK for the day and the week, which `status` owns, and "only when asked" for a
        # pull request), and `number_of_reviews`' bound, so a value one digit too long is a 400 and
        # not the `UPDATE`'s `NumericValueOutOfRange`. One reader for both doors: this door kept its
        # own `cap < 1` and `per_pr < 0` beside the floors, two derivations of one rule.
        #
        # EVERY CEILING THE POST GOT WRONG IS NAMED (Task 18), as the console's one `CeilingRefused` names them: the form is
        # refused whole and the tab marks each box, so a post with two bad boxes is not fixed one round trip at a time.
        wrong: list = []
        for name in _SETTINGS_KEYS[1:4]:
            if name not in nform:
                continue
            try:
                cap = _records.read_ceiling(name, nform[name])
            except _records.CeilingRefused:
                wrong.append(name)
                continue
            columns.append(f"{name} = %s")
            values.append(cap)
        if wrong:
            if not to_settings:
                return Response(status_code=400)
            return _to_settings(request, installation_id, nform, "limits-invalid", bad=tuple(
                token for token, column, _ident in console_settings.CEILINGS if column in wrong))
        # THE DEFAULT PRODUCT, what this box is serving or nothing — the console's rule, from the one
        # list both doors read (`products.choosable`), so the operator's door is not the way around
        # the switch: an installation preset to ultra on a box not serving it would have every review
        # tell its reader ultra was unavailable, about a choice the customer never made. Behind `in`
        # like every key here, so a POST that never named it leaves it as it was.
        product_key = "default_product"
        if product_key in nform:
            picked = nform[product_key].strip()
            if picked not in products.choosable(settings.ultra_selectable):
                return _refused()
            columns.append(f"{product_key} = %s")
            values.append(picked or None)

        # A POST THAT NAMED NOTHING CHANGES NOTHING, and must not answer 404 for a row
        # that exists. `UPDATE ... SET` with an empty list is a syntax error, so the early
        # return is the honest reading of "leave all of it alone" — and it is reachable
        # now that every column is behind `in`.
        if not columns:
            return _refused() if to_settings else _back(request, installation_id)

        names = [c.split(" = ", 1)[0] for c in columns]

        def _write() -> int:
            with opener() as conn, conn.cursor() as cur:
                # THE COLUMN NAMES ARE THIS FUNCTION'S OWN LITERALS, never the form's:
                # the loop above appends only from a fixed tuple, and every VALUE still
                # travels as a parameter.
                #
                # 🔴 THE OLD VALUES, READ BEFORE THEY ARE OVERWRITTEN AND ON THIS CONNECTION.
                # A cap raised and then lowered back leaves `installations` looking
                # untouched; `actions` is the only place that sequence survives.
                cur.execute(f"SELECT {', '.join(names)} FROM installations "  # noqa: S608
                            "WHERE installation_id = %s FOR UPDATE", (installation_id,))
                was = cur.fetchone()
                if was is None:
                    return 0
                cur.execute(
                    f"UPDATE installations SET {', '.join(columns)} "  # noqa: S608
                    "WHERE installation_id = %s",
                    (*values, installation_id))
                cur.execute(f"SELECT {', '.join(names)} FROM installations "  # noqa: S608
                            "WHERE installation_id = %s", (installation_id,))
                after = cur.fetchone()
                # COMPARED, NOT COUNTED. `rowcount` is 1 for an UPDATE that rewrites a column
                # with the value it already held, so counting filed a row for every repeat.
                moved = _records.changed(dict(zip(names, was)), dict(zip(names, after)))
                if moved:
                    _records.record_action(conn, **who.actor(),
                                           installation_id=installation_id, action="settings",
                                           before=moved[0], after=moved[1])
                return 1

        if await run_in_threadpool(_write) == 0:
            return Response(status_code=404)
        if to_settings:
            # WHAT THE FORM SAVED is read from what it WROTE (`names`, mapped by `console_settings.FIELD_WHAT`): the form's own
            # `what` is believed only when a column it names was among them, so a hand-made post cannot make the tab say it
            # saved a setting it did not touch.
            saved = [word for field, word in console_settings.FIELD_WHAT if field in names]
            declared = (nform.get("what") or "").strip()
            what = declared if declared in saved else (saved[0] if saved else "")
            return _to_settings(request, installation_id, nform, console_settings.SAVED_WHAT[what])
        return _back(request, installation_id)


def _hidden(token: str) -> str:
    return f'<input type="hidden" name="token" value="{_e(token)}">'


def _days_of(request: Request, default: int = 30) -> int:
    """The window this request's address asked for (`_days_in` over its query)."""
    return _days_in(request.query_params, default)


def _days_in(params: "Mapping[str, str]", default: int = 30) -> int:
    """The window `params` names — an address's query or a write's form (its hidden `days`) — or `default` when it names
    none or a span the panels do not offer. ONE READER FOR BOTH, so a write comes back on exactly the window a page would
    open on for the same value.

    `default` IS A PAGE'S OWN WINDOW AND NOT A SECOND CLAMP: the fleet's pages open on 30 days and
    the book on 7 (the design's), and both resolve it HERE, once, so the value every query on a page
    receives is the one the reader chose. An unknown span falls back to the asking page's default
    rather than to a window nobody offered.
    """
    try:
        days = int(params.get("days", str(default)))
    except ValueError:
        days = default
    return days if days in metrics.WINDOWS else default


def _page_of(request: Request) -> int:
    """The page this request asked for, the first when it asked for none or for nonsense."""
    try:
        return max(1, int(request.query_params.get("page", "1")))
    except ValueError:
        return 1


#: THE ONE-INSTALLATION PAGE'S ROW, NAMED ONCE (2026-09-21): `_one` builds its SELECT from this
#: tuple and `_render_one` reads the row by name, so the floor and the gate's three are no
#: longer read at positions an appended column would move.
_ONE_COLUMNS = ("installation_id", "account_login", "status", "lang", "installed_at",
                "uninstalled_at", "daily_review_cap", "weekly_review_cap", "pr_review_cap",
                "sender_login", "sender_created_at", "gate_verdict", "default_product")


def _approved_said(conn, key: Optional[str], installation_id: int, login: str) -> "Optional[flash.Flash]":
    """Onayla's toast for the address's `key` about one account (premium panels S4, Task 11): drawn only when that account
    has an `approve` row — what the write recorded, never what the address or the form says — or `None` when `key` is not
    Onayla's or no approve is recorded. Müşteriler and the Müşteri page read it. IT NAMES NO MONEY: no admission gives a
    credit (cleanup 8b of the own-key program), so the toast that once named one, read from the row, has nothing to read."""
    if key != "approved":
        return None
    found = _records.latest_action_for(conn, installation_id, ("approve",))
    if found is None or found["after"] is None:
        return None
    return flash.message("approved", account=login, operator=True)


def _named_customer(request: Request, rows: "list[admin_customers.Customer]") -> "Optional[admin_customers.Customer]":
    """The account a write came back about (`?i=`, premium panels S4, Task 11), among `rows`; `None` for none, for an id
    that is not one, or for an account the list does not hold."""
    raw = (request.query_params.get("i") or "").strip()
    if not re.fullmatch(r"[0-9]{1,18}", raw):
        return None
    return next((c for c in rows if c.iid == int(raw)), None)


def _customers(conn, *, now: dt.datetime) -> "list[admin_customers.Customer]":
    """Every installation as Müşteriler draws it (premium panels S4, Task 10), IN A FIXED NUMBER OF STATEMENTS however many
    there are (`test_the_customers_page.py::test_forty_more_accounts_read_the_same_statements` holds it): who
    each is and its newest review ever (`records.installation_rows`), its window's reviews and what their models cost
    (`metrics.totals_by_installation` over `admin_customers.DAYS`, absent for an account the window holds no review of), the
    pull requests the gate holds for it (`records.waiting_deliveries`), and when each stored the key its work runs on
    (`records.own_keys_stored`: the key store every gate asks; step 6 of the own-key program, PR 4). `now` is the page's
    clock, which dates the installer's age (`_installer_facts`). Müşteriler, Genel bakış and Etkinlik read their accounts
    here, so one account's figures and key are one reading on all three. (Its balance's state and the days that bought
    were read here too, from every ledger at once, until nothing was charged: cleanup 8d of the own-key program.)"""
    found = _records.installation_rows(conn)
    ids = [r.installation_id for r in found]
    totals = metrics.totals_by_installation(conn, ids, days=admin_customers.DAYS)
    waits = _records.waiting_deliveries(conn)
    keys = _records.own_keys_stored(conn, ids)
    out = []
    for r in found:
        iid = r.installation_id
        window = totals[iid] if iid in totals else None
        out.append(admin_customers.Customer(
            iid=iid, login=r.login, status=r.status, lang=r.lang, gone=r.gone is not None, last_review=r.last_review,
            reviews=None if window is None else window["reviews"],
            cost=None if window is None else window["cost"], waiting_prs=waits[iid] if iid in waits else 0,
            installer_html=_installer_facts((r.sender_login, r.sender_created_at, r.gate_verdict), now=now),
            installed_at=r.installed_at, key_set_at=keys[iid] if iid in keys else None))
    return out


def _reviews_today(conn) -> tuple:
    """Today's reviews across every account — Müşteriler's head line (`admin_customers.today_line`): how many, what their
    models cost, how many were partial and how many are still running, over the UTC calendar day (`records.UTC_DAY_START`, whatever zone the session is in), a different question
    from the list's thirty days and a number that changes hourly.

    🔴 A SETTLED REVIEW IS NOT A RUNNING ONE, and `NOT completed` counts both. A capped, paused, moved or failed row never
    completes, so this line reported every ending as "still running" — and 6.7% of rows on the first hosted day were
    exactly that. `_render_one` reads the same rows (`if settled: … elif not completed: running`); this is that reading,
    applied to the number an operator opens the page for."""
    # WHAT THEIR MODELS COST US (`metrics.OUR_COST`, 2026-11-25): nothing for a review on its account's own key.
    count, cost, partial, running = conn.execute(
        f"SELECT count(*), coalesce(sum({metrics.OUR_COST}), 0), count(*) FILTER (WHERE r.partial), "
        "       count(*) FILTER (WHERE NOT r.completed AND r.funnel->>'settled' IS NULL) "
        f"FROM reviews r WHERE r.created_at >= {_records.UTC_DAY_START}").fetchone()
    return int(count), float(cost), int(partial), int(running)


def _overview_facts(conn, rows: "list[admin_customers.Customer]", *, stranded: "reconcile.StrandedReport",
                    count_error: Optional[str], queue: dict, failures: list, spend: "dict | None",
                    ledger_error: Optional[str], app_public: Optional[bool], days: int,
                    legal_unfilled: Optional[list[str]] = None,
                    service_error: Optional[str] = None, totals: Optional[dict] = None,
                    votes: Optional[list] = None) -> admin_overview.OverviewFacts:
    """Every diagnostic the overview prints, as `admin_overview.OverviewFacts` (premium panels S4, Task 7): what the page
    already read — the accounts as Müşteriler reads them (`rows`, `_customers`), the stalled scan, the queue's count's
    error, the queue, the agents' failures, the spend and its ledger's error, the App's visibility — and
    the two reads only the rows ask for: the newest give-up (`metrics.failed_deliveries`) and the week's partial reviews
    (`metrics.partial_by_account`).

    EVERY ACCOUNT ROW COUNTS WHAT MÜŞTERİLER'S FILTER IT OPENS LISTS (Task 10, `admin_customers.chips_of`): the key's row
    Anahtarsız; the waiting row the sidebar's set, pending and installed, the longest waiting first (Müşteriler's own
    order), with the pull requests the gate holds for them.

    THE OVERDUE ROW STANDS DOWN ONLY FOR A STALLED ROW OF ITS OWN FIGURE (the review of the v0.110 merge): the oldest of
    `metrics.deliveries`' `oldest_pending_s` — the deliveries that are not the repo diary's, counted from
    `reconcile.DUE_SINCE` over what a claim could take — past the grace the scan APPLIED (`stranded.grace`, one value for
    the scan's count and for this comparison; `reconcile.STRANDED_AFTER` only when the scan was not given another), so the
    stalled row is about that very delivery. It read the scan's `pending` count, which holds diary jobs too: a stalled diary job hid a
    fifteen-minute review the overview should have named."""
    asked = stranded.scan_error is None
    oldest = queue["oldest_pending_s"]
    return admin_overview.OverviewFacts(
        app_public=app_public, legal_unfilled=legal_unfilled,
        scan_error=stranded.scan_error, count_error=count_error,
        stranded=stranded.stranded, stranded_by=dict(stranded.by_state or {}), stranded_since=stranded.since,
        failed=metrics.failed_deliveries(conn, limit=1), failed_total=int(queue["failed_week"]),
        overdue_s=admin_overview.overdue(oldest, stalled_pending=asked and oldest is not None
                                         and oldest > stranded.grace.total_seconds()),
        waiting=[c.login for c in admin_customers.listed(rows, "pending", None)],
        waiting_prs=sum(c.waiting_prs for c in rows),
        # THE ACCOUNTS HELD FOR THEIR KEY (step 6, PR 4): Müşteriler's Anahtarsız, by its one derivation.
        keyless=tuple((c.iid, c.login) for c in admin_customers.keyless(rows)),
        partial=metrics.partial_by_account(conn),
        agent_failures=sum(_failures_by_kind(failures or [])[0].values()),
        unpriced=None if spend is None else int(spend["unpriced"]),
        unpriced_days=metrics.RUNWAY_WINDOW_DAYS if spend is None else int(spend["over_days"]),
        ledger_error=ledger_error, days=days,
        service_error=service_error,
        # GERİ BİLDİRİM'S THREE (S5, Task 14), from what the route already read over the overview's window: the thumbs by category
        # (`votes_by_lens_fleet`, the rows `admin_feedback.noisy` and `unread` judge) and the window's totals. A caller that read
        # neither says nothing of them.
        reactions_noisy=tuple(admin_feedback.noisy(votes)) if votes is not None else (),
        reactions_unread=votes is not None and admin_feedback.unread(votes),
        # THE COUNT OF PULL REQUESTS MERGED WHEN FINDINGS REACHED PULL REQUESTS AND NOT ONE WAS JUDGED AT THE MERGE, so nothing merged
        # is 0 and says nothing — and so is a fleet whose diffs were clean: with no finding shown there was nothing to measure.
        merge_unjudged=(int(totals["merged"]) if totals is not None and totals["shown"] > 0 and totals["judged"] == 0 else 0),
        # THE NEW CONSOLE'S BREAKS OVER THE LAST DAY (`crash_reports.lately`): what a customer saw as a crash card.
        console_breaks=crash_reports.lately(conn))


def _in_flight(conn) -> "tuple[set, bool]":
    """Which of the oldest `admin_queue.IN_FLIGHT_PROBE` deliveries a worker could hold it does hold (`queue.in_flight` over
    `metrics.work_ids`), and whether the probe stopped short of the queue: İş kuyruğu's "şu an işlenen" (premium panels S4,
    Task 5), whichever tab is drawn."""
    probe = admin_queue.IN_FLIGHT_PROBE
    ids = metrics.work_ids(conn, limit=probe + 1)
    return _queue.in_flight(conn, ids[:probe]), len(ids) > probe


def _service_counts(conn) -> "tuple[Optional[dict], Optional[str]]":
    """The queue's figures for a page that is not İş kuyruğu (Özet's İnceleme line, Etkinlik's Bekleyen), İş kuyruğu's
    own: `metrics.queue_counts`, and why the read could not ask — `(None, the error's type name)` when it failed, which
    Özet draws as a card of its own and never as an empty queue.

    UNDER A SAVEPOINT OF ITS OWN, as the stalled scan's (defect 4): the counts read the stalled predicate, and a statement
    Postgres refused would abort the request's transaction and the page with it. Rolled back to, said on stderr, and drawn
    as words beside the scan's own card — never a 0 nobody counted. Anything that is not the database's is not absorbed.
    WHICH DELIVERIES A WORKER HOLDS IS NOT ASKED HERE ANY MORE: Servis durumu's "işlenen" left Özet with its queue rows, and
    the probe (`_in_flight`, a row lock a delivery, given back) is İş kuyruğu's alone."""
    conn.execute("SAVEPOINT service_counts")
    try:
        counts = metrics.queue_counts(conn)
    except psycopg.Error as exc:
        conn.execute("ROLLBACK TO SAVEPOINT service_counts")
        conn.execute("RELEASE SAVEPOINT service_counts")
        print(f"diffox: the queue's figures could not be read ({type(exc).__name__}); the page says so",
              file=sys.stderr)
        return None, type(exc).__name__
    conn.execute("RELEASE SAVEPOINT service_counts")
    return counts, None


def _tile_rows(base: str, *, spend: "dict | None") -> list:
    """Servis durumu's rows read off the ledger (premium panels S4, Task 8; D5), in the tile's words: what the models were
    paid over the last day — `_spend_tile`'s label, the one the runbook sends the operator to (the deploy runbook),
    its split by vendor and the pace — when the caller read the spend, and none when it did not. The OpenRouter tank's row
    left with the signup credit's brake (cleanup 8b of the own-key program)."""
    rows = []
    if spend is not None:
        tile = _spend_tile(spend, href=f"{base}/admin/models")
        rows.append(admin_overview.ServiceRow(tile["label"], tile["note"], tile["value"] or "—", tile["href"]))
    return rows


def _people(conn, *, now: dt.datetime, operator_ids) -> "admin_overview.People":
    """The site's people over `admin_overview.PEOPLE_DAYS` (Özet's figure and its Trafik card), from Trafik's own statement
    and derivation (`traffic_page.load` with no post to name, then `traffic_page.page`), or the `People` of a read that
    failed (`admin_overview.people_unread`, the error's type name in it).

    UNDER A SAVEPOINT OF ITS OWN, as the stalled scan's and the service counts' are: the page reads on after this on the
    same connection, and a statement Postgres refused would abort the request's transaction and the page with it. Rolled
    back to, said on stderr, and drawn as "—" with its reason — never a zero nobody counted. Anything that is not the
    database's is not absorbed."""
    conn.execute("SAVEPOINT people_read")
    try:
        raw = traffic_page.load(conn, now=now, days=admin_overview.PEOPLE_DAYS, operator_ids=operator_ids, posts=())
    except psycopg.Error as exc:
        conn.execute("ROLLBACK TO SAVEPOINT people_read")
        conn.execute("RELEASE SAVEPOINT people_read")
        print(f"diffox: the site's traffic could not be read ({type(exc).__name__}); the summary draws it as —",
              file=sys.stderr)
        return admin_overview.people_unread(type(exc).__name__)
    conn.execute("RELEASE SAVEPOINT people_read")
    return admin_overview.people_of(traffic_page.page(raw))


def _overview_body(base: str, *, facts: admin_overview.OverviewFacts, totals: dict, series: list,
                   customers: "list[admin_customers.Customer]", service: tuple, spend: "dict | None", today: tuple,
                   people: "admin_overview.People",
                   now: dt.datetime, every: bool = False) -> str:
    """Özet (the design of 2026-11-14): what the route read, handed to `admin_overview`, which says it.

    EVERY CARD'S ACCOUNTS ARE MÜŞTERİLER'S OWN ROWS (`customers`, `_customers`' one reading of every account): the figure
    is its Tümü, "new this week" its arrivals (`admin_customers.arrived`), the busiest its reviews over its own thirty
    days — so a card and the list its foot opens are one set. THE QUEUE'S HALF OF THE İNCELEME FIGURE IS İŞ KUYRUĞU'S OWN COUNT (`service`, `_service_counts`: `None` when its read
    failed, which a card of "El bekleyenler" says in words). `today` is `_reviews_today`'s. `every` draws every card of
    "El bekleyenler" (`/admin?hands=all`).

    NO BALANCE IS SAID (step 6 of the own-key program, PR 4): "Anahtarlı hesap" — Müşteriler's Etkin less its Anahtarsız,
    over Etkin — where Kalan stood, the key's one row where the balance rows stood (`admin_overview.ROWS`), and no
    Bakiyeler card. The queue's and the ledger's rows stay."""
    hands = admin_overview.priorities(facts, base=base, now=now)
    counts = service[0]
    counted = admin_customers.counts(customers)
    return admin_overview.overview_page(
        figures=admin_overview.figures(
            customers=counted["all"],
            arrived=len(admin_customers.arrived(customers, now=now)), reviews=int(totals["reviews"]),
            partial=int(totals["partial"]), today=int(today[0]), counts=counts, people=people, base=base,
            keys=(counted["allowed"] - counted["keyless"], counted["allowed"])),
        cards=[admin_overview.new_card(admin_customers.arrived(customers, now=now),
                                       installed=counted["all"], now=now, base=base),
               admin_overview.usage_card(series, admin_customers.busiest(customers, admin_overview.BUSIEST), base=base),
               admin_overview.traffic_card(people, base=base)],
        service=admin_overview.service_card(_tile_rows(base, spend=spend), base=base),
        hands=admin_overview.priorities_section(hands, checked=admin_overview.checked(), base=base,
                                                every=every))


def _activity_body(base: str, *, totals: dict, merged: "tuple[int, int]", held: "tuple[int, int]", queue: dict, failures: list, waiting: Optional[int],
                   oldest_s: Optional[float], part_reviews: int, accounts: list, activity: dict, now: dt.datetime,
                   shown: int) -> str:
    """Etkinlik (premium panels S4, Task 9): what the route read, handed to `admin_overview`, which says it. The window's
    failures over the reviews that ran agents or units (`metrics.lens_failures(parts_only=True)`) split three ways: the
    agents (`_failures_by_kind`'s first counter), the units a review reading in units lost (`look/labels.is_unit_label`,
    the pipeline's own definition of its labels), and the stages; beside how many such reviews there were (`part_reviews`).
    The spans are spelled by `ui.duration`, which the leaf may not import; `shown` is how many accounts the table draws;
    `waiting` is İş kuyruğu's Bekleyen count and `oldest_s` the age of Bekleyen's oldest delivery (both `metrics.queue_counts`,
    one population: the tab the card links to), each `None` when the counts could not be read. The card's age is NOT
    `queue["oldest_pending_s"]`, which is the overdue alarm's and counts the stranded rows Bekleyen leaves out."""

    agents, rest = _failures_by_kind(failures or [])
    units = Counter({key: n for key, n in rest.items() if is_unit_label(key)})
    stages = Counter({key: n for key, n in rest.items() if not is_unit_label(key)})
    return admin_overview.activity_page(
        back=f"{base}/admin",
        figures=admin_overview.activity_figures(totals, duration=ui.duration,
                                                useful=(totals["finding_up"], totals["finding_down"])),
        queue=admin_overview.queue_brief(queue["by_state"], waiting=waiting, week=int(queue["failed_week"]),
                                         oldest_s=oldest_s, base=base),
        agents=admin_overview.agents_section(agents, stages, units=units, part_reviews=int(part_reviews),
                                             days=int(totals["days"])),
        accounts=admin_overview.accounts_table(accounts, shown=shown, now=now, base=base),
        calendar=admin_overview.activity_calendar(activity),
        foot=admin_overview.accounts_foot(totals, merged=merged, held=held, duration=ui.duration))


def _standing_provenance(action: "dict | None") -> str:
    """The standing's provenance (task 12, operator §2): "set by X · when", "operator · shared token · when", or "on
    install" — from the newest `status`/`approve` row on this installation (`records.latest_action_for`, `action` its
    answer). ITS ONE CALLER IS AYARLAR' DURUM ROW (`admin_account.durum_row`, premium panels S4, Task 18; spec §6.2): the line
    under the account's standing, read for the one account the page names. Müşteriler' list no longer draws it per row.

    `actor_login` is `None` ONLY THROUGH THE PASSWORD DOOR (`_Identity.actor`): a GitHub-door
    operator is always named by their real login, never by the bare word "operator" — the
    design's own sample data conflates the two (task-12 rulings note), and this reads the
    real rule instead. `action is None` is an installation nobody has touched since GitHub
    recorded the install — an absence, never a guess at who set the default."""
    if action is None:
        return _e(tx("on install"))
    when = ui.rel_time(action["at"])
    if action["actor_login"]:
        return tx("set by {login} · {when}", login=_e(action["actor_login"]), when=when)
    return tx("operator · shared token · {when}", when=when)


# ---- the fleet's overview, design E's `over` (plan 2, task 11) -----------------------------------
#
# ONE WINDOW. The page resolves `days` once (`_days_of`) and every figure below reads it: `totals`
# and its previous window, `daily`, `fleet`, `cost_by_stage`, `models_mix`, `lens_failures`. A figure
# that belongs to another span names it — the queue's all time, the week's failures, today's facts
# under the title.


#: The names the spend tile prints for the two vendors a call's money goes to by name. NAMES, so no language
#: table carries them; the third share is a word, and is translated where it is printed.
_SPEND_NAMES = {"anthropic": "Anthropic", "openrouter": "OpenRouter"}


def _spent(amount: float) -> str:
    """Money that LEFT, as the spend tile prints it: `ui.usd`, except that an amount above zero which two
    places round to nothing is `<$0.01` — `ui.moved`'s rule for a percentage, "rounds to nothing but is still
    a move".

    🔴 `$0.00` BESIDE A VENDOR THAT WAS PAID IS THE PAGE SAYING NOTHING WAS. The judgment seat's calls come to a
    fraction of a cent a day (read on the box, 2026-10-05), so the first tile that printed a
    share read `other $0.00` on any day that seat ran. With this, `$0.00` means one thing: priced calls were made
    and cost nothing."""
    shown = ui.usd(amount)
    return "<$0.01" if amount > 0 and shown == ui.usd(0) else shown


def _spend_tile(spend: dict, *, href: str) -> dict:
    """Everything the fleet paid for model calls (`metrics.model_spend`): the last 24 hours as the figure, where
    that day's money went directly under it, then the window's daily pace. The figure is the DAY because the pace
    cannot show a jump — one day at several times the usual spend barely moves a mean taken over the whole
    window — and a jump is what this tile is watched for now that a product which spends several times as much
    a review can be chosen. THE TOTAL, and not one vendor's share: what was
    spent, wherever it was spent.

    THE SPLIT NAMES EVERY VENDOR A PRICED CALL WENT TO, in the figure's own order (`metrics.SPEND_VENDORS`), and
    three answers stay three. A vendor no priced call went to is not on the page. A vendor whose calls cost
    nothing is `$0.00` — a measurement, and the one worth seeing: a vendor refusing every call is what its
    credit running out looks like. A vendor paid less than a cent is `<$0.01` and never `$0.00` (`_spent`).
    The shares are the figure above them, added up — to the cent each is rounded to, so three of them can
    miss it by one — which is why they come BEFORE the pace: next to a rate per day they read as its parts.

    NEVER A BARE DASH AND NEVER `$0.00` FOR A DAY NOBODY MEASURED (the fuel tile's rule, before it left): no priced row
    in a window is a dash with the sentence that says which window. "No PRICED call", because that is
    what the query knows — an unpriced one may have been made in those hours. Calls that carry no price
    are missing from every figure here, so they are named WITH THE WINDOW THEY WERE COUNTED OVER — the whole
    one, not the day beside it — and the tile turns hot: the sum is short. A model the table has no row
    for is fixed by adding its row; a call lost after its stream opened stays unpriced, and stays on
    the tile until it leaves the window. No runway: this is what left, not what remains, and nothing here
    asks a vendor.
    """
    over = spend["over_days"]
    parts = []
    if not spend["calls"]:
        parts.append(tx("no model call recorded in the last {over} days", over=over))
    else:
        if spend["last_day"] is None:
            parts.append(tx("no priced call in the last 24 hours"))
        for vendor in metrics.SPEND_VENDORS:
            paid = spend["by"][vendor]
            if paid is None:
                continue
            # TWO NAMES AND ONE WORD: every vendor but "other" has a name, and a test holds the two lists to
            # each other so a fourth share cannot be printed as a second "other".
            parts.append(f"{_SPEND_NAMES[vendor]} {_spent(paid)}" if vendor in _SPEND_NAMES
                         else tx("other {usd}", usd=_spent(paid)))
        if spend["per_day"] is not None:
            parts.append(tx("{usd} a day, the pace of the last {over} days",
                            usd=_spent(spend["per_day"]), over=over))
    if spend["unpriced"]:
        parts.append(tx("calls with no price, last {over} days: {n}", over=over, n=spend["unpriced"]))
    return {"value": None if spend["last_day"] is None else _spent(spend["last_day"]),
            "label": tx("Model spend, last 24 hours"), "note": " · ".join(parts),
            "tone": "hot" if spend["unpriced"] else "", "href": href}


def _failures_by_kind(failures: list) -> tuple:
    """`metrics.lens_failures` rows split into `(agents, stages)`, both `Counter`s.

    🔴 NOT EVERY ROW IS AN AGENT. `review()` records a STAGE that died in the same list —
    `semantic_dedup` among them — so a dedup outage was counted as "an agent did not run" and drew
    a tile labelled with the stage's own key in a card that promises agent names. A label the
    roster answers for is an agent, summed under the one name every label of it resolves to;
    anything else is a stage, kept under the name it was recorded with and counted apart. One
    split, so the strip's tile and the card below it cannot count two different things."""
    agents: Counter = Counter()
    stages: Counter = Counter()
    for lens, n in failures:
        name, title = agent_of(str(lens))
        (agents if title in AGENTS else stages)[name] += int(n)
    return agents, stages


def _agent_failures_or_none(conn, days: int) -> "Optional[int]":
    """How many times an AGENT did not run over the last `days` days (`_failures_by_kind`'s first counter — a stage outage such as
    `semantic_dedup` is not an agent), or `None` where the ledger of failures could not be read: Geri bildirim's foot says so rather
    than print a 0 nobody counted. UNDER A SAVEPOINT OF ITS OWN, as `_attention_read`: a statement Postgres refused would otherwise
    abort the transaction the page is still reading on."""
    conn.execute("SAVEPOINT agent_failures")
    try:
        failures = metrics.lens_failures(conn, days=days)
    except psycopg.Error as exc:
        conn.execute("ROLLBACK TO SAVEPOINT agent_failures")
        conn.execute("RELEASE SAVEPOINT agent_failures")
        print(f"agent failures unreadable: {type(exc).__name__}", file=sys.stderr)
        return None
    conn.execute("RELEASE SAVEPOINT agent_failures")
    return sum(_failures_by_kind(failures)[0].values())


# --- the settings an operator can write (the audit page's words are `admin_audit`'s) ---------------

#: Every knob `/admin/i/{id}/settings` (`_set_settings`) can write, in the order its loops
#: handle them: the language validated against a known vocabulary, the pair of caps that
#: refuse zero, the one cap that does not, the floor, and the product. The handler reads them BY INDEX,
#: so a knob added or removed here moves every slice after it — `summary_mode` leaving on
#: 2026-09-21 is what moved them last. `_set_settings` builds its own column lists
#: FROM this tuple rather than a second, hand-typed one, so a knob added to a loop and not
#: to `admin_audit.SETTINGS_LABEL` fails `test_the_audit_page.py`'s coverage test
#: instead of reaching an operator under a word that is not its own (task 14 fix round 2,
#: M2: the test used to compose its expectation by hand from `console._KNOBS`, which the
#: writer itself never reads).
_SETTINGS_KEYS = ("lang", "daily_review_cap", "weekly_review_cap", "pr_review_cap", "default_product")


#: `installations.gate_verdict` in the operator's words. A verdict the words do not know
#: prints as itself, like `STATE_WORDS`.
#: The operator's words for what the gate decided. KEYED ON `records`' OWN CONSTANTS, and
#: a test asserts the two sets are equal: these words and the values `handler._admit`
#: writes were two hand-kept lists, so a rename in one would have left this one falling
#: back to `get(verdict, verdict)` and showing an operator a raw code, with both files'
#: tests green. The reviewer found that; `records.GATE_VERDICTS` is where the vocabulary
#: lives now.
#:
#: THE SIGNUP CREDIT'S FIVE ARE HISTORY (cleanup 8b of the own-key program): nothing writes
#: `admitted`, `already_granted`, `young`, `budget` or `tank_low` any more, and rows the gate
#: wrote before still carry them, so their words stay true of those rows.
#:
#: NO `held:` VALUE, because the gate holds nothing: every lookup that ANSWERS ends in an
#: admission, and a row still `pending` with no verdict is one the gate could not finish
#: — the closed beta, a failed GitHub call, or a decision somebody else made while it was
#: asking. `_installer_facts` says that in those words rather than in a verdict.
_VERDICT_WORDS = {
    _records.VERDICT_ADMITTED: "admitted by the gate, with the signup credit",
    _records.VERDICT_ALREADY_GRANTED: "admitted; this person already had their credit",
    _records.VERDICT_YOUNG: "admitted without credit; the installer account was new",
    _records.VERDICT_NO_SENDER: "admitted without credit; the installer was not named",
    _records.VERDICT_ID_MISMATCH: "admitted without credit; the installer login answers for another account",
    _records.VERDICT_BUDGET: "admitted without credit; the daily signup budget was already spent",
    _records.VERDICT_TANK_LOW: "admitted without credit; the OpenRouter tank could not spare it",
    _records.VERDICT_OWN_KEY_ONLY: "admitted without credit; reviews run on an Anthropic key of its own",
}


def _installer_facts(gate_row, *, now: "dt.datetime | None" = None) -> str:
    """`via alice · on GitHub for 412 days · admitted …` — what the operator needs to
    know about who installed this and what the gate made of them, as HTML with no wrapper.

    An unknown installer and a verdict that was never written are each printed as such,
    because "the gate decided this" and "the gate never ran" are two different facts about
    one row and the column holds NULL for the second. An age the gate never fetched is
    simply omitted: "gate: not run" already says why it is missing.

    NO APOSTROPHE IN `_VERDICT_WORDS`, and this is where the reason belongs: `_e` writes
    one as `&#x27;`, so every assertion about these words would have to know that, and two
    tests in this file were written against the unescaped form before anyone noticed.

    `now` IS THE PAGE'S CLOCK (Müşteriler's waiting rows, premium panels S4, Task 10), so the installer's age is told
    against the instant the page dates everything else by; `None` is the wall clock.
    """
    sender_login, created, verdict = gate_row if gate_row is not None else (None, None, None)
    pieces = [_e(tx("via {login}", login=sender_login)) if sender_login else _e(tx("installer unknown"))]
    if created is not None:
        days = ((now or dt.datetime.now(dt.timezone.utc)) - created.astimezone(dt.timezone.utc)).days
        pieces.append(_e(tx("on GitHub for 1 day") if days == 1 else tx("on GitHub for {n} days", n=days)))
    pieces.append(_e(tx("gate: not run")) if verdict is None else _e(_gate_verdict_word(verdict)))
    return " · ".join(pieces)


def _gate_verdict_word(verdict) -> str:
    """`_VERDICT_WORDS`' sentence in the reader's language: one `tx` a verdict, written out for the extractor.
    A verdict that table does not know prints as itself, exactly as it did when the table was read directly."""
    words = {
        _records.VERDICT_ADMITTED: tx("admitted by the gate, with the signup credit"),
        _records.VERDICT_ALREADY_GRANTED: tx("admitted; this person already had their credit"),
        _records.VERDICT_YOUNG: tx("admitted without credit; the installer account was new"),
        _records.VERDICT_NO_SENDER: tx("admitted without credit; the installer was not named"),
        _records.VERDICT_ID_MISMATCH: tx("admitted without credit; the installer login answers for another account"),
        _records.VERDICT_BUDGET: tx("admitted without credit; the daily signup budget was already spent"),
        _records.VERDICT_TANK_LOW: tx("admitted without credit; the OpenRouter tank could not spare it"),
        _records.VERDICT_OWN_KEY_ONLY: tx("admitted without credit; reviews run on an Anthropic key of its own"),
    }
    return words[verdict] if verdict in _VERDICT_WORDS and verdict in words else str(verdict)


#: A delivery's state in the operator's words lives in `delivery_words` (premium panels S4, Task 2), the leaf İş kuyruğu,
#: Teslimatlar and the records search read as well; `STATE_WORDS` stays reachable here for the callers that named it. The raw
#: value rides beside the word in small type because the journal and the SQL speak the raw one (K9, 2026-09-06). A state
#: the words do not know prints as itself.
STATE_WORDS = delivery_words.STATE_WORDS


def _ending_look(ending: str, *, settled: Any, published: int, found: int, agents: bool) -> tuple:
    """`(word, tone)`: one review's ending in the customer's own words, for the case `records.review_ending`
    resolved. ONE TABLE FOR BOTH REVIEW PAGES' Durum (`_review_state`): the operator's page drew it as its bar's first pill
    (`review_bar`) until premium panels S4, Task 14 drew that page through `console_reviews.detail` too, so a review is not
    called one thing on one page and another on the other. It had a third reader, the customer's Reviews tab row, until
    premium panels S2 drew that list through `console_reviews`.

    NEVER THE RAW KEY for a settled review (`settled_word`'s own contract: a customer does not read
    `timed_out` anywhere). THE LAST CASE IS THE ONE NO CHIP SELECTS — everything found was published and
    nothing is still held. That is not "clean", which requires NOTHING published, so it gets words of its own
    rather than a borrowed tag that would mislead a reader who filtered by it.

    `agents` IS THE REVIEW'S OWN (`badges.review_has_agents` of its record): a review with no agents that lost what it was
    reading finished with FILES that could not be read, never with "an agent dead"."""
    if ending == "settled":
        return settled_word(settled), "dim"
    if ending == "running":
        return tx("still running"), "fox"
    if ending == "partial":
        return (tx("finished with an agent dead") if agents else tx("finished with files that could not be read")), "warn"
    if ending == "held":
        return tx("holding something back"), "dim"
    if ending == "clean":
        return tx("nothing posted"), "dim"
    return tx("posted {shown} of {found}", shown=ui.number(published), found=ui.number(found)), "dim"


def _stages_of(review) -> tuple:
    """`(stages, stages_partial, stages_resettled)` from a `review_for` row, past
    `price_version` — `(None, None, None)` the defensive way every reader of the row's later columns uses
    for a row built by hand before the columns existed."""
    return (review[18], review[19], review[20]) if len(review) > 20 else (None, None, None)


class ReviewDetails(NamedTuple):
    """What a review's own record says about how it ran. EVERY FIELD IS `None` WHEN THE RECORD DOES NOT SAY — never
    a zero (`CLAUDE.md`): a review from before a record has fewer facts, not facts of zero.

    NO TIER SINCE 2026-11-25: the tier the engine recorded beside the selector it ran (`funnel.sensitivity`) was read here
    and drawn nowhere — the level row left the card with the level, on 2026-10-27 — and the look records none. It stays in
    the stored funnel, which is where an old review's level is."""
    agents_ran: Any      # `funnel.lenses_run`
    agents_dead: Any     # what the engine recorded as failed (`usage.lens_failures`), counted by `badges.lost_reading`: the
    #                      entries of a review with agents, the dead units' FILES of one with none
    files_read: Any      # of the diff's files, how many reached a lens whole (`comment.summary.files_read`)
    files_total: Any
    calls: Any           # model calls, summed over the stages the price pays for
    calls_whole: Any     # False when a stage ran uncounted or the bill closed early: `calls` is a floor
    verified: Any        # True: it had candidates and reported its output; False: it did not finish; None: cannot say
    rules_file: Any      # the rules file the review read (`funnel.spec_source`); "" when it looked and found none
    rules: Any           # how many rules the ledger read from that file (`funnel.spec_rules`), zero included


def _is_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _verified(corridor, funnel: dict):
    """`False` when a verification stage did not finish, `True` only with EVIDENCE that it ran, else `None`.

    🔴 AN EMPTY FAILURE LIST IS NOT PROOF THAT ANYTHING RAN (the product's own review of the v0.56 release found it,
    and the final review of the card had set it aside a round earlier). `corridor_failures == []` read as
    "completed" over a corridor that never had a candidate, or whose input and output were never recorded — "nothing
    was wrong" and "the stage never ran" in one answer, which `CLAUDE.md` names the most expensive defect class here.
    Completed needs the funnel to say the corridor had work (`raw_candidates` above zero) and reported what it did
    (`after_corridor` recorded — zero is fine: five candidates in and none out is a verification that did its job).

    A FAILURE NEEDS NO EVIDENCE OF WORK: a recorded failure is a fact on its own, said even when the funnel is silent."""
    if not isinstance(corridor, list):
        return None
    if corridor:
        return False
    raw = funnel["raw_candidates"] if "raw_candidates" in funnel else None
    after = funnel["after_corridor"] if "after_corridor" in funnel else None
    return True if _is_count(raw) and raw > 0 and _is_count(after) else None


def _rules_read(funnel: dict) -> tuple:
    """`(rules_file, rules)` from a review's funnel: which file the house rules came from and how many it gave.

    🔴 THE RECORD HAD THIS SINCE 2026-08-25 AND NO READER A CUSTOMER COULD REACH. `spec_source` and `spec_rules` were
    written into every review's funnel so that "the customer has no rules file" and "we read their file" would not
    be one row — and then nothing drew them: not the comment, not this console. A team that wrote its rules where the
    product does not look, or in sentences the ledger does not take for rules, had no page that said so.

    THREE ANSWERS, AND `None` IN THE RECORD IS ONE OF THEM. A name: the file that was read. `""`: the review looked
    and there was none — the engine writes `spec_source: None` for exactly that. `None`: the funnel carries no such
    key, a review from before the record, about which this card says nothing (`CLAUDE.md`: read a key with `in`).

    A COUNT ONLY BESIDE A FILE, and zero is a count: a file that gave no rule is the one zero this card prints.
    """
    if "spec_source" not in funnel:
        return None, None
    source = funnel["spec_source"]
    if source is None:
        return "", None
    if not isinstance(source, str) or not source.strip():
        return None, None
    count = funnel["spec_rules"] if "spec_rules" in funnel else None
    return source, count if _is_count(count) else None


def review_details(review, *, agents: bool) -> ReviewDetails:
    """The customer's "Review details" card, as typed facts, from a `review_for` row.

    READ DEFENSIVELY AT EVERY POSITION, the way `_stages_of` reads its own: a row built
    before the columns existed answers nothing, and a `funnel`, `coverage` or `stages` that is not the dict the
    engine wrote (a string, a list, a number — a `usage` anything may have written) answers nothing rather than
    raising on a page whose other cards are fine.

    NO DOLLARS, BY CONSTRUCTION: `stages` carries each stage's cost beside its call count, and only the count is
    read — a customer never sees what a review cost us to run (this module's own rule, `render_review_head`).

    `agents` IS THE WORDS THIS REVIEW IS READ IN (`badges.review_has_agents`, resolved once by the page), REQUIRED, and the
    unit `agents_dead` counts in — the entries the engine recorded, or the FILES of the dead units of a review with
    none — read through the one reading of the record (`badges.lost_reading`).
    """
    from diffox.comment.summary import files_read  # noqa: PLC0415 - the comment's own derivation, one copy

    def column(index):
        return review[index] if len(review) > index else None

    funnel, coverage, corridor = column(21), column(22), column(23)
    funnel = funnel if isinstance(funnel, dict) else {}
    ran = funnel["lenses_run"] if "lenses_run" in funnel else None
    dead = column(13)
    read = files_read(coverage, funnel)
    stages, partial, _resettled = _stages_of(review)
    counts = []
    if isinstance(stages, dict):
        for entry in stages.values():
            calls = entry["calls"] if isinstance(entry, dict) and "calls" in entry else None
            counts.append(calls if _is_count(calls) else None)
    known = [n for n in counts if n is not None]
    rules_file, rules = _rules_read(funnel)
    return ReviewDetails(
        agents_ran=ran if _is_count(ran) else None,
        agents_dead=lost_reading(dead, funnel, agents=agents)[0] if isinstance(dead, list) else None,
        files_read=read[0] if read else None, files_total=read[1] if read else None,
        calls=sum(known) if known else None,
        calls_whole=(len(known) == len(counts) and partial is not True) if known else None,
        verified=_verified(corridor, funnel), rules_file=rules_file, rules=rules)


def _review_details(review, *, agents: bool) -> tuple:
    """`(rows, advice)` for "İnceleme ayrıntıları" on BOTH review pages (premium panels S2, Task 12; the operator's since S4,
    Task 14, which moved it here from `console`, which `panel` cannot import): how this review ran, in the numbers the pull
    request comment no longer carries (2026-10-08, the comment from scratch, K13) — each row
    `(label, value markup)` in the catalogue's pills — and the one sentence of advice under them, or `""`. The
    comment's "details" link names this page.

    ONE ROW PER MEASUREMENT THE RECORD CARRIES, AND NO ROW FOR ONE IT DOES NOT: a review from before a record
    shows fewer rows, never a row of zeros — and a review with nothing recorded draws none (`panel.review_details`
    says which is which). Never what the review cost us to run, and never a model's
    name. No level row: the level left the product on 2026-10-27, and what a review ran at stays in its record only.

    IN THE REVIEW'S OWN WORDS (`agents`, `badges.review_has_agents` resolved once by the page), REQUIRED: a review with no agents
    is not told how many ran — a sentence with no meaning for it is not shown — and what it could not read is FILES, counted
    from the record.
    """
    d = review_details(review, agents=agents)
    pairs: list = []
    # THE AGENTS ARE TWO LABELLED COUNTS, NOT ONE SENTENCE WITH A VERB: "14 se ejecutaron · 1 no pudieron
    # ejecutarse" agreed with neither number in the languages that inflect, and the long value crowded its label in
    # this 300px column (the final review of this change). A number under a plural label needs no agreement.
    if d.agents_ran is not None and agents:
        pairs.append((tx("Agents that ran"), _e(fmt.number(d.agents_ran))))
    if d.agents_dead and not agents:
        pairs.append((tx("Files that could not be read"), kit.pill(fmt.number(d.agents_dead), tone="warn")))
    elif d.agents_dead:
        # THE SAME COUNT THE COMMENT SAYS ("1 agent could not run"): every label the engine recorded as failed,
        # stage labels included — one number for one fact, named only where an agent claims the label.
        pairs.append((tx("Agents that did not run"), kit.pill(fmt.number(d.agents_dead), tone="warn")))
    # NO ROW FOR A DIFF WITH NO FILES TO READ: deleted files are not counted in `files_in_diff`, so a pull request
    # that only deletes would draw "0 of 0" — a ratio over nothing.
    if d.files_read is not None and d.files_total:
        said = tx("{read} of {total}", read=fmt.number(d.files_read), total=fmt.number(d.files_total))
        pairs.append((tx("Files read with their content"),
                      _e(said) if d.files_read >= d.files_total else kit.pill(said, tone="warn")))
    if d.calls is not None:
        pairs.append((tx("Model calls"),
                      _e(fmt.number(d.calls)) if d.calls_whole else _e(tx("at least {n}", n=fmt.number(d.calls)))))
    if d.verified is not None:
        # OWN WORDS, NOT THE REVIEW'S ("did not finish" is the ending a timed-out REVIEW has): a row's value is
        # translated for the label above it, and its gender follows that label in French and Italian.
        pairs.append((tx("Verification"),
                      _e(tx("completed")) if d.verified else kit.pill(tx("not completed"), tone="warn")))
    # THE HOUSE RULES THIS REVIEW READ (`panel._rules_read`): which file, how many rules — and, in the two cases a
    # team would otherwise never learn about, one sentence under the rows saying what to do. No file: where the
    # product looks. A file and zero rules: what the ledger takes for a rule. A review whose record does not carry
    # the answer draws neither row and no sentence.
    advice = ""
    if d.rules_file:
        pairs.append((tx("Rules file"), _e(d.rules_file)))
        if d.rules is not None:
            pairs.append((tx("Rules read"), _e(fmt.number(d.rules)) if d.rules else kit.pill(fmt.number(d.rules), tone="warn")))
        if d.rules == 0:
            advice = tx("None of its sentences was taken as a rule. A sentence becomes a rule when it states an "
                        "obligation: must, never, always, should.")
    elif d.rules_file == "":
        from diffox.harness import prepare  # noqa: PLC0415 - the engine's own list of names, one copy

        first, second = prepare._SPEC_FILES
        pairs.append((tx("Rules file"), kit.pill(tx("not found"))))
        advice = tx("Write your team's rules in {first} (or {second}) at the root of the repository; every review "
                    "reads them.", first=first, second=second)
    return pairs, advice


#: `review_notice`'s two answers: the files a dead unit held, named, and that part of the review could not be completed.
FILES_NOT_READ, PARTIAL = "files_not_read", "partial"


def review_notice(review, *, agents: bool) -> Optional[tuple[str, list]]:
    """WHICH notice a review's page carries about the review itself, `(FILES_NOT_READ, names)` or `(PARTIAL, [])`, or
    `None` for a whole review: the one decision `_review_notice` words for both review pages and the API answers as a code
    (`api_reviews`). The files of a dead unit it could not read (`badges.lost_reading`, in the review's own words) — else,
    for a review that lost agents or is otherwise partial, that part of it could not be completed, never which agents."""
    dead = review[13]
    if dead:
        _count, names = lost_reading(dead, review_funnel(review), agents=agents)
        if names and not agents:
            return FILES_NOT_READ, list(names)
        if names:
            # A REVIEW THAT LOST AGENTS SAYS THAT PART OF IT COULD NOT BE COMPLETED, NEVER WHICH: the reader is never told
            # which agents a review skipped (D6: no agent's name on the console). The operator's page
            # names them under the notice (`admin_reviews.dead_agents`).
            return PARTIAL, []
    if review[8]:
        return PARTIAL, []
    return None


def _review_notice(review, *, agents: bool) -> str:
    """İnceleme's one notice about the review itself (§6.1, "Partial notices; lost-files sentence"), on both review pages
    (moved here from `console` in premium panels S4, Task 14), in words: `review_notice`'s decision. `""` for a whole
    review."""
    said = review_notice(review, agents=agents)
    if said is None:
        return ""
    code, names = said
    if code == FILES_NOT_READ:
        return kit.notice("warn", tx("<b>Files that could not be read:</b> {names}. They were not looked at in this "
                                     "review.", names=_e(named_list(names))))
    return kit.notice("warn", _e(tx("Part of the review could not be completed")))


def _review_state(review, rows, *, agents: bool) -> str:
    """A review's Durum on both review pages (moved here from `console` in premium panels S4, Task 14), in today's words — the
    Reviews list's own word for how it ENDED (`_ending_look`, the one table: settled, still running, finished with files
    that could not be read or with an agent dead) and "completed" otherwise — then merged or closed without merging when
    the pull request's close was stamped."""
    completed, partial, settled = review[7], review[8], review[9]
    found, shown = _tally(rows)
    ending = review_ending(settled=settled, completed=completed, partial=partial, held=_kept(rows), published=shown)
    state = (_ending_look(ending, settled=settled, published=shown, found=found, agents=agents)[0]
             if ending in ("settled", "running", "partial") else tx("completed"))
    merged_at = review[14] if len(review) > 14 else None
    closed_at = review[15] if len(review) > 15 else None
    if merged_at is not None:
        return f"{state} · {tx('merged')}"
    if closed_at is not None:
        return f"{state} · {tx('closed without merging')}"
    return state


def _not_shown_why(held_by: Any, severity: Any = None) -> str:
    """Why a finding was not shown, in the OPERATOR'S words (`_why`, every reason its own), and a finding of a round that
    stood down (`hold_words.STOOD_DOWN`, the mark itself, which `console_reviews.not_shown` hands on as it is) in the
    words its pill wears (`_stood_down_words`) — never "reason not recorded", which `held_sentence` answers for a value it
    does not know. The words the operator's review page counts its reasons by and says each finding's reason in (premium
    panels S4, Task 14)."""
    return _stood_down_words() if held_by == hold_words.STOOD_DOWN else _why(held_by, severity)


def _after_review(review, findings: list, *, now: Any) -> list:
    """"İncelemeden sonra" for one review, `(label, value markup)` rows: what became of the pull request against when the
    review finished — merged (A MERGE BEFORE THE REVIEW'S END is a review the author never waited for, and says so in the
    warning tone), closed without merging, or still open: two NULLs read open, and the operator knows a close that never
    reached this service looks the same; then how many of the findings shown the merge check found changed, when it judged
    any; then the summary comment's thumbs — A REACTION NOBODY SCANNED IS NOT A ZERO (`reaction_up/down` are NULL until the
    thumbs scan reached the summary) — and the way to it on GitHub when it was posted; "—" for neither."""
    when, seconds, completed, up, down = review[4], review[6], review[7], review[11], review[12]
    merged_at, closed_at = (review[14], review[15]) if len(review) > 15 else (None, None)
    if merged_at is not None:
        said = _e(tx("merged"))
        if completed and seconds is not None and hasattr(when, "timestamp"):
            gap = merged_at.timestamp() - (when.timestamp() + float(seconds))
            said = (_e(tx("{t} after the review", t=_duration(gap))) if gap >= 0
                    else kit.pill(tx("{t} before the review finished", t=_duration(gap)), tone="warn"))
        merge = f"{fmt.moment(merged_at, now=now)} · {said}"
    elif closed_at is not None:
        merge = _e(f"{tx('closed')} · {tx('without merging · {when}', when=fmt.moment_text(closed_at, now=now))}")
    else:
        merge = _e(f"{tx('open')} · {tx('not merged yet')}")
    rows = [(tx("Pull request"), merge)]
    # "OF N SHOWN": a finding this service kept off the pull request after the engine published it (`declined`, a quiet
    # agent's, a round that stood down) was shown nowhere (`records.shown_on_pr`).
    judged = [f for f in findings
              if _records.shown_on_pr(f.published, f.held_by) and f.at_merge in ("changed", "unchanged")]
    if judged:
        rows.append((tx("Addressed"), tx("<b>{a}</b> of {j} shown addressed before the merge",
                                         a=fmt.number(sum(1 for f in judged if f.at_merge == "changed")),
                                         j=fmt.number(len(judged)))))
    # THE SUMMARY COMMENT'S THUMBS, AND THE WAY TO IT whenever it was posted — a review that posted no finding still wrote its
    # summary, and the posted findings' foot (which links it on the console) is not drawn for it.
    summary = [_e(f"{int(up)} 👍 · {int(down)} 👎")] if up is not None and down is not None else []
    if review[10]:
        summary.append(kit.link(tx("Summary on GitHub"), f"https://github.com/{review[1]}/pull/{int(review[2])}"
                                                          f"#issuecomment-{int(review[10])}", external=True))
    rows.append((tx("Summary comment"), " · ".join(summary) or "—"))
    return rows


def operator_review(review, rows, *, here: str, now: Any) -> str:
    """İnceleme as the operator reads it (premium panels S4, Task 14; map-customer-a D8): THE CONSOLE'S PAGE
    (`console_reviews.detail`) under `admin_reviews.REVIEW_ROUTE`, from a `records.review_for` row and its `findings_for`
    rows, with what only the operator reads after its lists (`admin_reviews.sections`).

    IT ASKS FOR THE HELD HALF (`show_held=True`): the customer's page draws only what reached the pull request (2026-11-01), and
    the operator reads what diffox found and kept off it, with the text where it is still kept. The console's page is the same
    function with the flag off, so neither can lose the other's sections without a test failing
    (`test_the_review_page_keeps_the_held_half_with_the_operator.py`).

    WHAT IT KEEPS OF THE CONSOLE'S: the meta row — the review's PRODUCT, never a book's key (D26) — the four metrics, the
    findings posted and the HELD ONES WITH THEIR TEXT, which the operator reads and never posts (no "PR'a yaz": the page is
    nobody's manager), the proposals not shown and the review's details. WHAT IT SAYS ITS OWN WAY: each finding carries a
    second muted line of what its row records (`admin_reviews.finding_facts`: §6.2, none may go); the heading is
    "repo · #PR" (D1: the panel never asks GitHub for a title); the way back is the account's list; Durum carries the key a
    settled review stored on its tooltip; the meta row ends with the review's id; a finding is named by its agent
    (`lens_name`), where the console names no agent; why a finding was not shown is every reason in its own words
    (`_not_shown_why`), never the console's three. (Its charge card, "Tahsil edilen" over what the models cost, left with
    the charge: cleanup 8d of the own-key program.)

    WHAT ONLY THE OPERATOR READS: the agents that did not run, by name with the vendor's reason on each one's tooltip
    (`admin_reviews.dead_agents`) — drawn only for a review that ran agents and lost one, BY ITS RECORD: the look runs one
    pass and records no part (`lens_failures=[]`, its writer's), and a lite review records only units, whose loss is its
    files, which the page's notice names (`_review_notice`) — and a stage of the review that died, in words; then the bill's
    stages in `Bill.STAGES` order and what came after the review (`_after_review`). Why each finding was not shown is the
    details' tally, one row a reason (`admin_reviews.tally_by_reason`). Bekletilen's (i), which speaks to the customer, is
    not drawn; the engine's severity rides on each class pill's tooltip."""
    agents = review_has_agents(review_funnel(review))
    findings = [_finding(row) for row in rows]
    settled = review[9]
    stages, closed_early, resettled = _stages_of(review)
    entries = [(name, stages[name] if isinstance(stages[name], dict) else {}) for name in Bill.STAGES
               if isinstance(stages, dict) and name in stages]
    bill = [{"stage": name, "dollars": entry["dollars"] if "dollars" in entry else None,
             "calls": entry["calls"] if "calls" in entry else None} for name, entry in entries]
    extra = admin_reviews.sections(
        dead=admin_reviews.dead_agents(review[13]), stages=bill, total=review[5],
        recorded=bool(bill), closed_early=bool(closed_early), resettled=bool(resettled),
        after=_after_review(review, findings, now=now))
    details, advice = _review_details(review, agents=agents)
    return console_reviews.detail(
        review=review, rows=findings, title=None, here=here, now=now, manager=False, publish=lambda _seq: "",
        details=details, advice=advice, notice=_review_notice(review, agents=agents),
        ending=_review_state(review, rows, agents=agents),
        duration=ui.duration(review[6]) if review[6] is not None else "", word=lens_name,
        verdict=_shown_verdict(findings), reader_note="",
        nothing_found=(tx("The agents proposed nothing for this review.") if agents
                       else tx("Nothing was found in this review.")),
        route=admin_reviews.REVIEW_ROUTE, back=(language.t("nav.reviews"), f"{here}?tab=reviews"),
        show_held=True, reason=_not_shown_why,
        tally=lambda held: admin_reviews.tally_by_reason(held, why=_not_shown_why),
        extra=extra,
        empty_action="", status_tip="" if settled is None else str(settled),
        meta_more=((tx("Review ID"), _e(review[0])),), held_info=False, severity_tip=lambda f: str(f.severity or ""),
        facts=lambda f: admin_reviews.finding_facts(f, category_said=_category_said, word=lens_name, why=_not_shown_why))


class _Finding(NamedTuple):
    """One `records.findings_for` row, by name. The columns after `down` were appended over time,
    so a row built by hand before they existed still reads — each as `None`, `has_text` as `False`
    — the way the review page's readers used to read them one index at a time."""
    fingerprint: Any
    file: Any
    line: Any
    end: Any
    category: Any
    lens: Any
    severity: Any
    evidence: Any
    confidence: Any
    published: Any
    comment_id: Any
    up: Any
    down: Any
    at_merge: Any = None
    fix_offered: Any = None
    fix_refused: Any = None
    held_by: Any = None
    seq: Any = None
    has_text: Any = False
    claim: Any = None
    scenario: Any = None
    fix: Any = None


def _finding(row) -> _Finding:
    """`row` by name: the one place a findings row's column order is written down (fix round 1, M1 —
    both readers of one review used to unpack all twenty-two columns by hand)."""
    finding = _Finding(*row[:22])
    return finding._replace(has_text=bool(finding.has_text))


def _tally(rows) -> tuple:
    """`(found, shown)`: how many findings a review's rows carry, and how many of them the gate let
    through — the one count its head, its stage card, its legend and its ladder all draw.

    `shown` IS WHAT REACHED THE PULL REQUEST (`records.shown_on_pr`), so a finding this service kept off it after the engine
    published it (`declined`, a quiet agent's, a round that stood down) is not in it: every count this feeds is labelled
    "shown" or "published" on a page that lists the published findings beside it (the coordinator's ruling, 2026-10-21 —
    `findings.published` stays the engine's; `found` is what the engine proposed)."""
    return len(rows), sum(1 for f in map(_finding, rows) if _records.shown_on_pr(f.published, f.held_by))


def comment_lang() -> str:
    """The panel's language as a code the COMMENT's tables have — the one a word of the comment's (`i18n.t`) is asked in —
    or English where the panel speaks one those tables do not. ONE DERIVATION: the settings roster read it by hand, and so
    does every page that names a lite category (`lens_name`)."""
    said = language.current()
    return said if said in i18n.TABLES else "en"


def lens_name(lens: Any) -> str:
    """The name a customer's page gives the agent behind `lens` — or, for a lite finding, its category — in THE PAGE'S
    LANGUAGE. `badges.agent_of`'s name, and nothing else of its own: an agent's name is a brand and stays itself, while a
    category is a word of ours (`badges.category_word`) and a Turkish reader is told "güvenlik" where the badge on the pull
    request says it, never "security". `None` reads `—`, as an empty lens does (`agent_of("")`): `str(None)` is the word "None",
    which is a lens nobody named and would be printed as one."""
    return agent_of("" if lens is None else str(lens), comment_lang())[0]


def category_word(name: Any) -> str:
    """What a category is called on a page. THE ENGINE'S OWN KEYS (`llm.schemas._CATEGORY_ENUM`) ARE SAID AS
    WORDS, in the reader's language: the customer's categories card and the operator's breakdown printed them
    as written, so a bar read `silent_failure` or `cross_file` in every language (the panel study's
    comparison, 2026-10-11). `uncategorised` is `metrics`' own word for a row with none.

    A VALUE THAT IS NONE OF THOSE IS PRINTED AS IT IS — a row from before the enum, or a key the engine has
    gained since this table was written: its classification still shows, rather than a blank.

    LITERAL `tx` CALLS, one a key: the translation tool extracts literals, and a lookup through a
    variable would be a sentence no file translates."""
    said = {
        "uncategorised": tx("uncategorised"),
        "correctness": tx("Correctness"), "concurrency": tx("Concurrency"),
        "silent_failure": tx("Error handling"), "data_integrity": tx("Data integrity"),
        "security": tx("Security"), "cross_file": tx("Cross-file contracts"),
        "regression": tx("Regression"), "test_coverage": tx("Test coverage"),
        "performance": tx("Performance"),
    }
    return said.get(str(name), str(name))


def _category_said(category: str) -> str:
    """A category as Kategoriler names it: a lite category in the PAGE'S language (`badges.category_word`, the one place
    a category becomes a word, asked in `comment_lang()` as `lens_name` asks it — `None` there is the comment
    renderer's language, which put a Turkish word in an English sentence), and `metrics`' own `uncategorised` in the
    reader's (`category_word`) — which alone would print a lite key such as `reliability` raw. ONE READING for the console's
    Kategoriler and the operator's line under a finding (moved here from `console` in premium panels S4, Task 14's
    review, which `panel` cannot import)."""
    return badge_category_word(category, comment_lang()) or category_word(category)


def review_flag(review) -> str:
    """The review's ending as a pill, in the OPERATOR's vocabulary: settled/running/partial, and
    nothing for the ordinary ending. A settled review wears its key (`timed_out`) — the operator
    greps journals by it — where the customer's page says `settled_word`'s words (`review_bar`)."""
    (_rid, _repo, _pr, _sha, _when, _dollars, _seconds, completed, partial, settled,
     _cid, _up, _down, _dead) = review[:14]
    if settled:
        return ui.pill("dim", settled)
    if not completed:
        return ui.pill("fox", tx("running"))
    if partial:
        return ui.pill("warn", tx("partial"))
    return ""


def _kept(rows) -> int:
    """How many of a review's findings are STILL HELD, WITH TEXT, AND CAN BE POSTED: unpublished, their
    claim not wiped yet, and not refuted — `records.HELD_FINDING_WHERE`'s predicate over rows already
    read (its refutation half is `records.offered_for_publishing`), the count the `held` chip selects a
    review by. The review page's pill, its cards and its summary all read this one; a refuted finding's
    kept text is read on the page and never counted as waiting (the review of premium panels S2's
    Tasks 7–9)."""
    return sum(1 for f in map(_finding, rows)
               if not f.published and f.has_text and _records.offered_for_publishing(f.held_by))


def review_funnel(review) -> Any:
    """A `review_for` row's funnel (`review[21]`), or `None` for a row built before the column was read — THE RECORD every
    review-scoped surface of a page asks whether its review ran agents (`badges.review_has_agents`) and which files its dead
    units held (`badges.lost_reading`)."""
    return review[21] if len(review) > 21 else None


def _stood_down_words() -> str:
    """The label both review pages give such a finding: its pill, and its reason row under "Not shown"."""
    return tx("stood down · the ultra review stands")


def _shown_verdict(findings) -> str:
    """What a COMPLETED review put on the pull request, in one sentence (HTML): how many of the shown
    findings are critical, or that none is, or that nothing reached it.

    THE CUSTOMER'S WORD FOR THE ENGINE'S SEVERITY (`severity_word`), the same one each finding wears on
    both review pages — so the sentence and the rows under it cannot disagree. ONE BUILD: the operator's
    stage card and the customer's "Published findings" card both read it. A FINDING THIS SERVICE KEPT OFF THE PULL REQUEST
    after the engine published it (`declined`, a quiet agent's, a round that stood down) reached none and is not counted:
    the filter is `console_reviews.posted` (`records.shown_on_pr`), the one the customer's route reads, so the two pages
    say one number for one review."""
    shown = console_reviews.posted(findings)
    blocking = sum(1 for f in shown if severity_word(f.severity) == BLOCKING)
    if blocking:
        return tx("<b>{n} critical</b> — worth a read before merging.", n=blocking)
    if len(shown) == 1:
        return tx("<b>1 finding</b> shown, none critical.")
    if shown:
        return tx("<b>{n} findings</b> shown, none critical.", n=len(shown))
    return tx("<b>Clean</b> — nothing reached the pull request.")


def held_sentence(held_by: Any, severity: Any = None) -> str:
    """Why the gate held a finding, in the reader's words — never the gate's names.
    `findings.held_by` carries one of `records.HELD_REASONS` for the engine's, `records.DECLINED` for the reader's own
    👎, and `quiet:<agent>` on a row written while the customer's switch for an agent existed (it left on 2026-11-06).
    Anything else — nothing recorded, as on the rows written before `held_by` existed — says a reason was not recorded
    rather than guess one.

    `severity` IS THE FINDING'S OWN, read only for `sensitivity`: what the band, its ceiling and the highs' guard hold is
    said by the finding's class (`badges.severity_word`), because the level that once made it the customer's choice is gone
    (2026-10-27, the one-setting design)."""
    text = "" if held_by is None else str(held_by)
    if text.startswith("quiet:"):
        return tx("held · agent quiet in Settings")
    if text == _records.DECLINED:
        return tx("held · you gave this a 👎 before")
    if text == "duplicate":
        return tx("held back · repeats another finding")
    if text == "refuted":
        return tx("held back · a second agent refuted it")
    if text == "floor":
        return tx("held back · below your threshold")
    if text == "sensitivity":
        # THE PRODUCT'S CUT, SAID BY THE CLASS (the approved words): a suggestion is never posted on the
        # pull request, and any other class the band, the ceiling or the highs' guard held was held to keep the review short.
        # Old rows read the same way — the level they were held under no longer exists to name. No number is said.
        # `_why` reads what follows the one " · ".
        if severity_word(severity) == SUGGESTION:
            return tx("held back · suggestions are not posted on the pull request")
        return tx("held back · kept the review short")
    if text == "agreement":
        return tx("held back · two agents didn't meet")
    if text == "scope":
        return tx("held back · not on a line this change touched")
    if text == "unverified":
        return tx("held back · the check could not complete")
    if text == "confidence":
        return tx("held back · not sure enough to post")
    if text == "budget":
        return tx("held back · kept the review short")
    return tx("held back · reason not recorded")


def _by_file(rows) -> list:
    """The rows in the order a reader meets them: grouped by file, shown first.

    ONE HEADER PER FILE (2026-09-06): the rows arrive shown-first (`records.findings_for`), so
    a file with a shown and a held finding used to appear twice, once in each half. Files keep
    the order of their first row (the files with something shown lead) and the sort is stable,
    so inside a file the shown rows still come first."""
    first_seen: dict = {}
    for row in rows:
        first_seen.setdefault(row[1], len(first_seen))
    return sorted(rows, key=lambda r: first_seen[r[1]])


def _files(rows) -> list:
    """`[(file, rows)]`: a review's findings, one entry per file they name, in `_by_file`'s order."""
    return [(file, list(group)) for file, group in itertools.groupby(_by_file(rows), key=lambda row: row[1])]


def _why(held_by: Any, severity: Any = None) -> str:
    """Why a finding waits, as a phrase of its own: `held_sentence` without its "held back ·" lead —
    the words the summary card counts the reasons by, and the heading of a waiting card's notice."""
    sentence = held_sentence(held_by, severity)
    return sentence.split(" · ", 1)[1] if " · " in sentence else sentence


def reviews_csv(rows, *, for_customer: bool = False) -> str:
    """The reviews table as CSV — the same 14 columns the page shows, plus the id, `merged_at` last (a test asserts the
    header ENDS with it, `test_the_review_page_and_the_ledger_say_when_the_pull_request_merged`).

    `for_customer=True` DROPS THE `dollars` COLUMN ENTIRELY (Task 4 fix): the console's
    own export is served by this same function, and a spreadsheet is not exempt from the
    console's rule that a customer never sees what a review cost us to run.

    NO `charged_usd` AND NO `price_version` (cleanup 8d of the own-key program): nothing
    is charged, and a book's tag is the record's spelling, which no customer reads. They stood before `merged_at`.
    """
    import csv  # noqa: PLC0415
    import io  # noqa: PLC0415
    buf = io.StringIO()
    w = csv.writer(buf)
    header = ["review_id", "repo", "pr", "created_at"]
    if not for_customer:
        header.append("dollars")
    header += ["seconds", "completed", "partial", "lens_failures", "reaction_up",
               "reaction_down", "settled", "found", "published", "merged_at"]
    w.writerow(header)
    for row in rows:
        (repo, pr, when, dollars, seconds, completed, partial, failures, up, down,
         settled, n_found, n_published, _dead) = row[:14]
        rid = row[14] if len(row) > 14 else ""
        merged_at = row[15] if len(row) > 15 else None
        line = [rid, repo, pr, when.isoformat() if hasattr(when, "isoformat") else when]
        if not for_customer:
            line.append(dollars)
        line += [seconds, completed, partial, failures, up, down, settled,
                 n_found, n_published,
                 merged_at.isoformat() if hasattr(merged_at, "isoformat") else (merged_at or "")]
        w.writerow(line)
    return buf.getvalue()


def _ever_reviewed(conn, installation_id: int) -> bool:
    """Whether a review was ever filed for the account: Özet's empty state tells a period with no review of an account that
    has reviews from one no review ever ran for."""
    return bool(conn.execute("SELECT EXISTS (SELECT 1 FROM reviews WHERE installation_id = %s)",
                             (installation_id,)).fetchone()[0])


def _one_reads(conn, installation_id: int, *, tab: str, days: int, request: Request,
               now: Optional[dt.datetime] = None, waiting: bool = False) -> dict:
    """What the Müşteri page's asked `tab` draws, and only that (premium panels S4, Task 12), as `_render_one`'s keywords:
    each rebuilt tab's reads, and today's for a tab its task has yet to rebuild.

    ÖZET (Task 13; `admin_account.summary`) reads its period: the figures' totals, its days (for today's count), its newest
    `admin_account.RECENT_ROWS` under the list's own predicate and order — so they are the first rows "Tümünü gör" opens —
    its cost by stage, and whether the account was ever reviewed (`_ever_reviewed`), for the empty state.

    DEPOLAR (Task 16; `admin_account.repos_tab`) reads its period: each repository's reviews, cost, charge, findings and
    thumbs (`metrics.by_repo`, the console's Bulgular › Depolar's own call, whose order it leaves alone), and for the card's
    foot the period's totals (`metrics.totals`: the thumbs on its findings, shown and found) and the categories of every
    proposed finding (`metrics.proposed_categories`, Kategoriler' set).

    ÖDEMELER (Task 15, at the balance's address; `admin_account.balance_tab`) reads the account's Paddle transactions — one
    past `admin_account.PAYMENTS_MOST`, so the card can say where it stopped — and Paddle's reported fee over
    `admin_account.FEE_DAYS`. `paddle_fees` READS `payments`, NOT `reviews`.

    TESLİMATLAR (Task 17; `admin_account.deliveries_tab`) reads one UTC day of the account's deliveries
    (`metrics.deliveries_on`: İş kuyruğu's rows, the day's count and the newest delivery of all time) — the address's
    `?day=`, else the day of `now`, the clock the page is drawn at, so the day read and the day the tab names are one. For an
    account still waiting for approval (`waiting`, the head's own, which draws Onayla) the day holds the pull requests the
    gate held for it too, matched as Onayla's count matches them (`records.REFUSED_INSTALLATION`).

    THE COUNTER THE FIRST GATE USES rides Ayarlar' ceilings: `webhook.py` compares `daily_review_cap` against `reviews` rows
    — work ACCEPTED — while `runs_in_window` counts `engine_runs`, work SPENT. They diverge on every path that files a row
    and never invokes the engine, so a page showing only the second understates the number that actually caps the customer."""
    if tab == "overview":
        where, args = _records.reviews_where(installation_id, days)
        series = metrics.daily(conn, installation_id=installation_id, days=days)
        return {"summary": {
            "totals": metrics.totals(conn, installation_id=installation_id, days=days),
            # BUGÜN IS THE CHART'S LAST DAY: the reviews the line's "today" counts, one population for the two.
            "today": series[-1]["reviews"] if series else 0,
            "recent": [ReviewRow.of(r) for r in conn.execute(
                _records.REVIEW_COLUMNS + where + _records.REVIEW_ORDER + " LIMIT %s",
                args + [admin_account.RECENT_ROWS]).fetchall()],
            "stages": metrics.cost_by_stage(conn, installation_id=installation_id, days=days),
            "ever": _ever_reviewed(conn, installation_id)}}
    if tab == "repos":
        return {"repos": {"rows": metrics.by_repo(conn, installation_id=installation_id, days=days),
                          # WHAT THE PULL REQUEST SHOWED, per repository (`metrics.shown_by_repo`): Depolar's "Gösterilen".
                          "shown": metrics.shown_by_repo(conn, installation_id=installation_id, days=days),
                          "totals": metrics.totals(conn, installation_id=installation_id, days=days),
                          "categories": metrics.proposed_categories(conn, installation_id=installation_id, days=days)}}
    if tab == "balance":
        return {"balance": {
            "payments": payments_for(conn, installation_id, admin_account.PAYMENTS_MOST + 1),
            "fee": _records.paddle_fees(conn, installation_id, admin_account.FEE_DAYS)}}
    if tab == "deliveries":
        # TESLİMATLAR (Task 17): ONE UTC DAY, never the fifteen newest of all time — that read dropped yesterday's failure
        # from the account's page. The day is the address's (`?day=`, Kayıt arama's link) or the page clock's own (`now`,
        # the one the tab says "Bugün" by), and `?n=` how many of it (`admin_account.delivery_n`).
        if now is None:
            raise ValueError("the deliveries tab reads the page clock's day, and was handed no clock")
        day = fmt.read_day(request.query_params.get("day") or "") or fmt.utc_day(now)
        shown = admin_account.delivery_n(request.query_params.get("n") or "")
        rows, total, last = metrics.deliveries_on(conn, installation_id=installation_id, day=day, limit=shown,
                                                  waiting=waiting)
        return {"deliveries": {"rows": rows, "total": total, "last": last, "day": day, "shown": shown}}
    if tab == "settings":
        # AYARLAR. THE CEILING IS HALF THE ANSWER AND THE SPEND IS THE OTHER: a page that showed "daily cap 2" without "2
        # spent today" makes the operator open a second window to find out whether that is why nothing is running. And WHO
        # SET THE STANDING AND WHEN, drawn under it (`admin_account.durum_row`): the account's newest `status`/`approve` row.
        # What the address says is read here and nowhere else: the flash key, the name a refused stop was typed with and the
        # ceiling boxes a refused save named.
        key = flash.read(request)
        return {"prefs": {
            "spent": runs_in_window(conn, installation_id),
            "accepted": conn.execute("SELECT count(*) FROM reviews WHERE installation_id = %s "
                                     f"AND created_at >= {_records.UTC_DAY_START}", (installation_id,)).fetchone()[0],
            "provenance": _records.latest_action_for(conn, installation_id, ("status", "approve")),
            "flashed": key, "typed": (request.query_params.get("confirm") or "")[:flash.TYPED_CHARS],
            "bad": console_settings.bad_ceilings(request.query_params.get("bad") or "", key)}}
    # A TAB WITH NO READER IS A DEFECT, NEVER ANOTHER TAB'S READS (Task 12's review): a key added to `admin_account.TABS`
    # without its reader fails here, loudly, instead of drawing Ayarlar' data under its name.
    raise ValueError(f"the Müşteri page has no reads for tab {tab!r}")


def _balance_body(b: dict, *, now: dt.datetime) -> str:
    """Bakiye's body, named "Ödemeler" (premium panels S4, Task 15; step 6 of the own-key program, PR 4;
    `admin_account.balance_tab`) from `_one_reads`' `balance`: the account's payments (`admin_account.payments_card`), which
    stay as history."""
    paid = b["payments"]
    payments_html = admin_account.payments_card(
        paid[:admin_account.PAYMENTS_MOST], fee=b["fee"], fee_days=admin_account.FEE_DAYS, now=now,
        capped=admin_account.PAYMENTS_MOST if len(paid) > admin_account.PAYMENTS_MOST else None)
    return admin_account.balance_tab(payments=payments_html)


def _deliveries_body(d: dict, *, here: str, base: str, days: int, now: dt.datetime) -> str:
    """Teslimatlar's body (premium panels S4, Task 17; `admin_account.deliveries_tab`) from `_one_reads`' `deliveries`: the
    day's rows, its count, the newest delivery of all time, the day and how many were asked for (`shown`).

    "DAHA FAZLA GÖSTER" NAMES ITS DAY, so a batch asked for after midnight is still the day it grew from, and lands on the
    first row it adds (`#d-{shown}`, İş kuyruğu's rule); the period the head was opened on rides along (`days`), as every
    tab's link carries it. "Kuyruğa git" is İş kuyruğu, where a delivery is retried."""
    rows, shown = d["rows"], d["shown"]
    more = (f"{here}?tab=deliveries&days={int(days)}&day={d['day'].isoformat()}"
            f"&n={shown + admin_account.DELIVERY_BATCH}#d-{shown}" if len(rows) < d["total"] else None)
    return admin_account.deliveries_tab(rows, total=d["total"], day=d["day"], last=d["last"], now=now,
                                        queue_href=f"{base}/admin/queue", more_href=more)


def _kept_fields(*, back: str, days: int) -> str:
    """The hidden fields that bring a write pressed on the Müşteri page back to the tab it was pressed on (`back`, a key of
    `admin_account.TABS`) and its period (`days`)."""
    return (f'<input type="hidden" name="back" value="{_e(back)}">'
            f'<input type="hidden" name="days" value="{int(days)}">')


def _settings_body(row, prefs: dict, *, token: str, here: str, days: int, counted: "str | None", daily_default: int,
                   ultra_selectable: bool, choice: "products.Choice") -> str:
    """Ayarlar' body (premium panels S4, Task 18; `admin_account.settings_tab`) from `_one_reads`' `prefs`: the console's
    three ceiling rows with the operator's own count of what was accepted today, the product, the language, how Growth
    counts the account, who set its standing and when, and the stop. (The product's row named the rule of the book the
    account's arm was priced by, until nothing was charged: cleanup 8d of the own-key program.)

    A stored ultra on a box that stopped serving it (`choice.ultra_off`, `preferences.account_choice`) says what it runs as
    instead. EVERY FORM CARRIES `back=settings` AND THE PERIOD (`_kept_fields`), so a write comes back to this tab."""
    login = row["account_login"]
    hidden = _hidden(token) + _kept_fields(back="settings", days=days)
    rows = console_settings.limits_rows(
        manager=True, cap_day=row["daily_review_cap"], cap_week=row["weekly_review_cap"], cap_pr=row["pr_review_cap"],
        daily_default=daily_default, pr_default=AUTO_PAUSE_AFTER_REVIEWED_COMMITS, handle=None,
        today_runs=prefs["spent"][0], week_runs=prefs["spent"][1], bad=prefs["bad"], accepted_today=prefs["accepted"])
    return admin_account.settings_tab(
        action_base=here, hidden=hidden, login=login, status=row["status"], gone=row["uninstalled_at"] is not None,
        product=row["default_product"], ultra_selectable=ultra_selectable, ultra_off=choice.ultra_off,
        lang=row["lang"] or "",
        internal=counted in ("operator", "marked"), counted=counted, provenance=_standing_provenance(prefs["provenance"]),
        limits=admin_account.limits_card(rows, action=f"{here}/settings", hidden=hidden), flashed=prefs["flashed"],
        typed=prefs["typed"])


def _render_one(row, token: str = "", base: str = "",
                deployment_daily: "int | None" = None,
                tab: str = "overview",
                days: int = 30,
                counted: "str | None" = None, ultra_selectable: bool = False,
                choice: "products.Choice | None" = None, prefs: "dict | None" = None,
                deliveries: "dict | None" = None, summary: "dict | None" = None,
                balance: "dict | None" = None, repos: "dict | None" = None,
                mapped: "Callable[[str], Optional[str]] | None" = None, now: "dt.datetime | None" = None) -> str:
    """One tab's body of the Müşteri page under `admin_account.head` (premium panels S4, Task 12): `tab` is `_one`'s answer
    — a key of `admin_account.TABS` — and each later task replaces one tab's body with its rebuilt one. Only the asked tab
    is built, from what `_one_reads` read for it. Özet is rebuilt (Task 13): `summary` is its reads, drawn by
    `admin_account.summary` at `now`. Bakiye is rebuilt (Task 15): `balance` is its reads, drawn by `_balance_body`. Depolar
    is rebuilt (Task 16): `repos` is its reads, drawn by `admin_account.repos_tab`, each repository's arm asked of `mapped`
    (`settings.mapped_arm`). Teslimatlar is rebuilt (Task 17): `deliveries` is its reads, drawn by `_deliveries_body`. Ayarlar
    is rebuilt (Task 18): `prefs` is its reads, `choice` the arm the account's own repositories review on
    (`preferences.account_choice`, whose book names the product's price) and `deployment_daily` the box's own daily ceiling,
    drawn by `_settings_body`. Bakiye and Özet draw no money (step 6 of the own-key program, PR 4)."""
    # THE ROW BY NAME (`_ONE_COLUMNS`), and the floor with it: it used to be `row[12]` behind a
    # length test that read a shorter row as "no floor" — the same `None` an installation that
    # posts everything has, so a caller that lost the column looked like a choice.
    iid = row["installation_id"]
    gone = row["uninstalled_at"]
    login, status = row["account_login"], row["status"]
    here = f"{base}/admin/i/{int(iid)}"

    if tab == "balance":
        # BAKİYE (Task 15): its own body, from its own reads.
        if balance is None or now is None:
            raise ValueError("the balance tab draws what `_one_reads` read for it, and it was handed nothing")
        return _balance_body(balance, now=now)
    if tab == "settings":
        # AYARLAR (Task 18): its own body, from its own reads.
        if prefs is None or choice is None or deployment_daily is None:
            raise ValueError("the settings tab draws what `_one_reads` read for it, and it was handed nothing")
        return _settings_body(row, prefs, token=token, here=here, days=days, counted=counted, daily_default=deployment_daily,
                              ultra_selectable=ultra_selectable, choice=choice)
    if tab == "deliveries":
        # TESLİMATLAR (Task 17): its own body, from its own reads.
        if deliveries is None or now is None:
            raise ValueError("the deliveries tab draws what `_one_reads` read for it, and it was handed nothing")
        return _deliveries_body(deliveries, here=here, base=base, days=days, now=now)
    if tab == "overview":
        # ÖZET (Task 13): its own body, from its own reads.
        if summary is None or now is None:
            raise ValueError("the overview tab draws what `_one_reads` read for it, and it was handed nothing")
        return admin_account.summary(login=login, status=status, gone=gone is not None, here=here, days=days, now=now,
                                     ending=admin_reviews.ending, **summary)
    if tab == "repos":
        # DEPOLAR (Task 16): its own body, from its own reads.
        if repos is None or mapped is None or now is None:
            raise ValueError("the repos tab draws what `_one_reads` read for it, and it was handed nothing")
        return admin_account.repos_tab(admin_account.repo_lines(repos["rows"], mapped=mapped, shown=repos["shown"]), days=days, now=now,
                                       facts=admin_account.repo_facts(repos["totals"], repos["categories"],
                                                                      word=_category_said))
    # A TAB WITH NO BODY IS A DEFECT, NEVER A BLANK PAGE (Task 12's review): `_one_reads` refuses it first, and this refuses
    # a caller that did not go through it.
    raise ValueError(f"the Müşteri page has no body for tab {tab!r}")
