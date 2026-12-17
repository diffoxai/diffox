# tests/service/proto_seed.py
"""The approved prototype's cast, written through the product's own writers.

`proto_sample` reads the frozen prototype's world out of its files; this module WRITES it, on a connection whose
every commit is withheld (`Uncommitted`), so the rollback of the fixture that holds it — `db` for one test, or
`_proto_cast` for a whole module (`tests/service/conftest.py`) — takes the whole cast back and the shared scratch
database keeps nothing of it. What is written, and by which writer (spec §7.4 as amended — "deliveries through
the webhook intake with the GitHub payloads the test suite already records, traffic through `traffic`'s own counting
path, settings through their own writers"):

- every installation as an `installation` `created` event through `webhook.handle`, with `test_webhook`'s own payload
  builders (verified against a real delivery); the waiting ones stay `pending`, the rest are approved by the two calls
  the operator's approve route makes (`records.approve`, then `records.record_action`);
- acme's settings by the console's own writers, each with the audit row the console route writes beside it;
- every review settled through `tests/service/priced.py` (`records.complete`, `records.settle_price`), at the cost the
  prototype's charge was eight times of (`_PROTOTYPE_MULTIPLE`) — nothing is charged since cleanup 8d of the own-key program;
- acme's findings through `records.record_findings` from the REAL capture-row shape (`capture_rows.json`'s `published`
  entry), their comments, reactions, merges and merge checks through the records writers that file them;
- one delivery of each ending through `webhook.handle`, `queue.claim_next` (always bounded to the account's own id)
  and `queue.release`, and one `not_allowed` pull request from a waiting account (`proto-waiting`);
- each account's sample balance as one Paddle top-up — written by hand as the webhook left one
  (`tests/service/paid_before.py`), since cleanup 8c of the own-key program took Paddle's writers away;
- the traffic through `traffic.Tally` (`proto_traffic.seed_traffic`).

TWO WRITES ARE NOT THE PRODUCT'S WRITERS, as `preview_seed`'s are not (`tests/service/preview_seed.py:243-257`): a
`reviews` row is INSERTed with exactly `records.file_review`'s columns under the seed's own id, because `file_review`
derives the id from a delivery key and the screens address a review by `pv-1`; and a timestamp a writer stamped
`now()` is moved back by an `UPDATE` of that one column — a row `d` days back sits at
`now() - make_interval(days => d, secs => k)`, `k` its 1-based order within its day, so it keeps its UTC day and a
14-day window cuts between days 13 and 14. The plan lists both under "Where S0 departs".

THE SHARED DATABASE KEEPS OTHER FILES' COMMITTED ROWS, so every writer that would pick "the oldest" row is given the
cast's own key: every claim is `queue.claim_next(..., installation=<that account's id>)`, and the seed asserts the
delivery it claimed is the one it just queued.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import hmac
import json
import pathlib
import re
import urllib.parse
import zlib
from collections import Counter
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from typing import Any, Optional

from psycopg import sql

from diffox.comment import inline
from diffox.comment.badges import BLOCKING, MINOR, SUGGESTION, severity_word
from diffox.look.findings import LENS_PREFIX
from diffox.models import Severity
from diffox.service import metrics, preferences, queue, reconcile, records, tier_words, webhook
from diffox.service.settings import Settings
from tests.service import diary_seed, paid_before, preview_seed, proto_sample, proto_traffic
from tests.stored_roster import unit_label
from tests.service.priced import priced
from tests.service.test_webhook import _comment, _installation, _pr

ACME = preview_seed.IID
BETA = preview_seed.BETA_IID
MINA = 4120553
#: The seal and the tail of the key every approved account of the cast stores (`_Seeder.installations`): a seal's shape,
#: which no test opens, and the four characters the key card and the opening page show.
CAST_KEY_SEAL = "v1.sealed.proto-cast"
CAST_KEY_TAIL = "Q7xa"
#: The first id of the roster's other accounts, given in roster order.
_ROSTER_IDS_FROM = 4120600
PERSON = "mina"
PERSON_ID = 7
MENTION = "@diffoxai"
WEBHOOK_SECRET = "proto-seed"
#: The id the App posts as: no seeded comment is ours, so nothing settles `bot_loop`.
_BOT_ID = 909_090

#: acme's published findings per category (call: the published-only top differs from the all-findings top, §7.1.3;
#: security's fourteenth is the held pay.py:120 example).
PUBLISHED_CATEGORIES = {"security": 13, "correctness": 11, "reliability": 8, "performance": 5, "api": 4}

#: The other accounts' reviews, the delivery's pull request and the three mentions are all on this one repository.
_REPO_OF = "{name}/web"
#: acme's reviews beyond the seven examples are numbered from here, clear of every example's pull request.
_ACME_PR_FROM = 2000
_CENT = Decimal("0.01")
#: Top-ups sit before the 30-day window, so no 30-day figure moves (the plan's contract); the 90-day window holds
#: them, which that contract allows.
_TOP_UP_BACK = 31
_REAL_ROWS = pathlib.Path(__file__).parent / "capture_rows.json"

#: The engine's own word for each customer class, the first `models.Severity` value `severity_word` reads as it, as
#: `records.finding_row` stores the capture's `finding.severity` — never a table typed here.
_ENGINE_WORD = {cls: next(s.value for s in Severity if severity_word(s.value) == cls) for cls in (BLOCKING, MINOR,
                                                                                                  SUGGESTION)}

#: The trace of a held finding per reason, each checked against `records.held_reason` before it is written.
_HELD_TRACE = {
    "sensitivity": [{"stage": "DEDUP", "passed": True}, {"stage": "K0", "passed": True},
                    {"stage": "SENSITIVITY", "passed": False}],
    # Nothing failed and the path ended after the scope check: the review's budget ran out before it.
    "budget": [{"stage": "DEDUP", "passed": True}, {"stage": "K0", "passed": True}],
    "duplicate": [{"stage": "DEDUP", "passed": False}],
}

# -- the history states (§7.1.3) ---------------------------------------------------------------------------------

#: acme's one review that ran agents: in its history, outside every 30-day window and inside the 90-day one.
THRESHOLD_REVIEW = "pv-threshold"
_THRESHOLD_BACK = 45
#: Another account's repository mapped to an arm (`Settings.arm_repos`), with a stored setting there: `look-ultra`, diffox
#: ultra's own arm, so Depolar's mapped line names an arm a box can map today. It was `sonnet-5.5-board`, the f2 single
#: selector on the lenses pipeline, so that the line drew §4.6 (b)'s level word beside the arm, until the lens arms and that
#: word were deleted on 2026-11-24; and `shipped` before Task 19b. The §4.6 (a) audit rows below keep the threshold family
#: they were written in: they are history, not the arm's answer.
ARM_REPO = ("northstar/web", "look-ultra")
#: The families of acme's three settings rows on the day of `THRESHOLD_REVIEW` (`tier_words.FAMILY_KEY`): S0's row, which
#: records none, then a customer's on a units arm and an operator's on a threshold one (premium panels S1, Task 9).
HISTORY_FAMILIES = (None, "units", "threshold")
#: The one review whose held findings were held for three reasons: r3, pull request 1466 of acme/api.
THREE_REASONS = "pv-3"
#: Why each of its held findings was held: its two waiting examples first (in `waiting()` order), then the rest.
_THREE_REASON_HOLDS = {"waiting": ("sensitivity", "budget"), "others": ("sensitivity", "duplicate")}


#: THE CAST'S CALL LEDGER (premium panels S5, Task 5): `(review, stage, model, cost, hours old, outcome)`, over three of
#: the cast's reviews. It is what Model maliyetleri reads (`metrics.models_usage`, `models_last_day`) and it is read by NO
#: bill page — Kârlılık, Genel bakış' "Model maliyeti" and `metrics.daily` read `reviews`, not `llm_calls`. Each row is
#: placed against a boundary a reader draws: three inside the last day (`metrics.LAST_DAY_HOURS`), one 30 hours old
#: (inside the 30-day window, outside the last day), one failed call, one 40 days old (outside the window, inside the one
#: before it), and ONE UNPRICED CALL 20 DAYS OLD — outside the 14 days Genel bakış' "fiyatlanmamış" row reads
#: (`metrics.RUNWAY_WINDOW_DAYS`) and inside the 30 Model maliyetleri reads, so the page has an unpriced count to
#: say and the overview's row stays dark on the cast.
LEDGER_WINDOW_DAYS = 30
_LEDGER: tuple[tuple[str, str, str, Optional[float], int, str], ...] = (
    ("pv-1", "look", "claude-haiku-5-5", 0.18, 2, "ok"),
    ("pv-1", "look", "claude-sonnet-5-5", 0.52, 3, "ok"),
    ("pv-1", "translation", "claude-haiku-5-5", 0.02, 3, "ok"),
    ("pv-1", "titles", "claude-haiku-5-5", 0.01, 3, "ok"),
    ("pv-2", "look", "claude-haiku-5-5", 0.03, 5 * 24, "error"),
    ("pv-3", "look", "claude-haiku-5-5", 0.34, 30, "ok"),
    ("pv-3", "look", "claude-sonnet-5-5", 0.40, 40 * 24, "ok"),
    ("pv-3", "look", "claude-haiku-5-5", None, 20 * 24, "ok"),
)
_LEDGER_IN_WINDOW = [row for row in _LEDGER if row[3] is not None and row[4] < LEDGER_WINDOW_DAYS * 24]
#: What the rows above add up to, derived from them: the reviews with a priced call in the window, those calls' dollars,
#: and the dollars of the priced calls inside the last day.
LEDGER_REVIEWS = len({row[0] for row in _LEDGER_IN_WINDOW})
LEDGER_SPEND = sum(row[3] for row in _LEDGER_IN_WINDOW)
LEDGER_LAST_DAY = sum(row[3] for row in _LEDGER_IN_WINDOW if row[4] < metrics.LAST_DAY_HOURS)


@dataclass(frozen=True)
class _Slot:
    """One review the seed writes: whose, under which id, on which pull request, how many days back and in which
    order within its day, and what it is charged."""
    account: str
    review_id: str
    repo: str
    pr: int
    back: int
    k: int
    charge: Decimal
    partial: bool = False
    example: Optional[str] = None


def _split(total: Decimal, n: int) -> list[Decimal]:
    """`total` over `n` reviews, evenly in cents, the last taking the remainder."""
    if n == 0:
        assert total == 0, f"{total} to split over no review"
        return []
    base = (total / n).quantize(_CENT, rounding=ROUND_DOWN)
    return [base] * (n - 1) + [total - base * (n - 1)]


def _example_id(key: str) -> str:
    """`r1` -> `pv-1`: the screens address the review page by `pv-1`."""
    return "pv-" + key.removeprefix("r")


def _acme_slots() -> list[_Slot]:
    """acme's month, oldest day first: `daily()` exactly; each day's examples keep their charges and the rest of the
    day's spend is split over its other reviews; repositories dealt round-robin until `repo_counts()`."""
    reviews, spend = proto_sample.daily()
    examples = proto_sample.examples()
    left = Counter(proto_sample.repo_counts())
    left.subtract(Counter(e.repo for e in examples))
    order = list(proto_sample.repo_counts())
    turn = 0
    slots: list[_Slot] = []
    n = 0
    for back in range(len(reviews) - 1, -1, -1):
        today_examples = [e for e in examples if e.back == back]
        others = reviews[-1 - back] - len(today_examples)
        assert others >= 0, back
        k = 0
        for e in today_examples:
            k += 1
            slots.append(_Slot("acme", _example_id(e.key), e.repo, e.pr, back, k, e.charge, e.partial, e.key))
        for charge in _split(spend[-1 - back] - sum((e.charge for e in today_examples), Decimal("0")), others):
            while left[order[turn % len(order)]] <= 0:
                turn += 1
            repo = order[turn % len(order)]
            turn += 1
            left[repo] -= 1
            k += 1
            n += 1
            slots.append(_Slot("acme", f"pa-{n}", repo, _ACME_PR_FROM + n, back, k, charge))
    assert not +left and not -left, left
    return slots


def _roster_slots(account: proto_sample.Account) -> list[_Slot]:
    """Another account's month: its reviews on days `floor(j * 30 / reviews)`, its charges split evenly in cents."""
    n = account.reviews
    within: Counter = Counter()
    slots = []
    for j, charge in enumerate(_split(account.charged, n)):
        back = j * 30 // n
        within[back] += 1
        slots.append(_Slot(account.name, f"p-{account.name}-{j + 1}", _REPO_OF.format(name=account.name), j + 1,
                           back, within[back], charge))
    return slots


def _slots() -> list[_Slot]:
    out = _acme_slots()
    for account in proto_sample.roster():
        if account.name != "acme":
            out += _roster_slots(account)
    return out


_SLOTS = _slots()
#: northstar's first review is the one the `done` delivery files and the worker prices.
_DELIVERED = next(s for s in _SLOTS if s.account == "northstar" and s.review_id == "p-northstar-1")
#: lumen's three mentions — `failed`, `stranded`, `pending` — each on a pull request of its own after its reviews'.
_MENTION_PRS = {ending: max(s.pr for s in _SLOTS if s.account == "lumen") + 1 + i
                for i, ending in enumerate(("failed", "stranded", "pending"))}
#: The one waiting account whose pull request the gate refused (`_Seeder.waiting_account`), and that pull request's number.
_WAITING_ACCOUNT, _WAITING_PR = "fernway", 7

#: r1–r7 from the sample; every other seeded pull request is `Change <pr>`.
PULL_TITLES: dict[tuple[str, int], str] = {(s.repo, s.pr): f"Change {s.pr}" for s in _SLOTS}
PULL_TITLES.update({(e.repo, e.pr): e.title for e in proto_sample.examples()})
PULL_TITLES.update({(_REPO_OF.format(name="lumen"), pr): f"Change {pr}" for pr in _MENTION_PRS.values()})
#: The threshold review's pull request, clear of every other acme one (those start one above it).
_THRESHOLD_PR = _ACME_PR_FROM
PULL_TITLES[("acme/api", _THRESHOLD_PR)] = f"Change {_THRESHOLD_PR}"


#: THE INLINE COMMENTS GITHUB HOLDS FOR THE CAST (`github.finding_sentences`, the panels' design of 2026-11-14): every published
#: finding of acme's, `{(repo, pr): {comment id: body}}`, each body WRITTEN BY THE PRODUCT'S OWN WRITER (`inline.finding_comment`)
#: over the finding's class, with a sentence of its own as its title (`sentence_of`). Filled by `seed`, from the rows it wrote.
COMMENTS: dict[tuple[str, int], dict[int, str]] = {}

#: A finding's sentence on the cast, by its category — the line it is about after it, so two findings never read alike.
_SAID = {"security": "Kimlik doğrulanmadan gelen istek kabul ediliyor", "correctness": "Sıfır adet kabul ediliyor",
         "reliability": "Hata yutuluyor ve istek yeniden denenmiyor", "performance": "Her istekte aynı sorgu yeniden çalışıyor",
         "api": "Yanıtın alan adı habersiz değişti"}


def sentence_of(category: str, line: int) -> str:
    """The sentence the cast's comment on a finding of `category` at `line` opens with (`COMMENTS`)."""
    return f"{_SAID[category] if category in _SAID else 'Bir bulgu'} (satır {int(line)})"


#: One repository of a title query (`github.pull_titles`): its alias, its two variables, and its pull requests.
_GQL_REPOSITORY = re.compile(r"(r\d+): repository\(owner: \$(o\d+), name: \$(n\d+)\) \{((?:\s*p\d+: pullRequest\(number: "
                             r"\d+\) \{ title \})+)\s*\}")
_GQL_PULL = re.compile(r"(p\d+): pullRequest\(number: (\d+)\)")


def graphql_pulls(body: Any) -> list[tuple[str, str, str, int]]:
    """Every pull request one title query asks for, `(repository alias, pull request alias, repo, pr)`, read off its
    text and its variables — the stub's reading, and the one a test's wrapper uses to find an answer's place. A query
    whose every `pullRequest(` is not read here is refused, so a change of the query's shape cannot pass as "no rows"."""
    body = json.loads(body) if isinstance(body, (str, bytes)) else body
    query, variables = body["query"], body["variables"]
    found = [(r, p, f"{variables[o]}/{variables[n]}", int(number))
             for r, o, n, pulls in _GQL_REPOSITORY.findall(query) for p, number in _GQL_PULL.findall(pulls)]
    assert len(found) == query.count("pullRequest("), ("a title query this stub cannot read", query)
    return found


#: THE REPOSITORIES GITHUB LISTS FOR EACH INSTALLATION OF THE CAST (`GET /user/installations/{id}/repositories`, premium panels S3,
#: Task 9): acme's are the four the prototype names (`proto_sample.repo_counts`), every other account's its own `{name}/web` —
#: the repository its reviews, mentions and mapped arm are on. Filled by `seed`, since an installation's id is the database's.
REPOSITORIES: dict[int, list[str]] = {}


#: One repository of a sentence query (`github.finding_sentences`): its alias and its two variables, read in order; the pull
#: requests between one and the next are that repository's.
_GQL_THREADED = re.compile(r"(r\d+): repository\(owner: \$(o\d+), name: \$(n\d+)\)")


def is_sentence_query(body: Any) -> bool:
    """Whether a `POST /graphql` body is `github.finding_sentences`' (it lists review threads) and not a title query."""
    body = json.loads(body) if isinstance(body, (str, bytes)) else body
    return "reviewThreads(" in body["query"]


def graphql_threads(body: Any) -> list[tuple[str, str, str, int]]:
    """Every pull request one sentence query asks for, `(repository alias, pull request alias, repo, pr)`: the stub's
    reading of `github.finding_sentences`, refused when a `pullRequest(` of the query is not read here."""
    body = json.loads(body) if isinstance(body, (str, bytes)) else body
    query, variables = body["query"], body["variables"]
    marks = list(_GQL_THREADED.finditer(query))
    found = []
    for i, m in enumerate(marks):
        segment = query[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(query)]
        found += [(m.group(1), p, f"{variables[m.group(2)]}/{variables[m.group(3)]}", int(n))
                  for p, n in _GQL_PULL.findall(segment)]
    assert len(found) == query.count("pullRequest("), ("a sentence query this stub cannot read", query)
    return found


def threads_answer(body: Any, comments: dict) -> dict:
    """The answer GitHub gives a sentence query, from `comments` (`COMMENTS`' shape): each pull request asked for lists one
    thread per comment it holds, that comment first — a pull request with none lists no thread."""
    data: dict = {}
    for r, p, repo, pr in graphql_threads(body):
        held = comments[(repo, pr)] if (repo, pr) in comments else {}
        data.setdefault(r, {})[p] = {"reviewThreads": {"nodes": [
            {"comments": {"nodes": [{"databaseId": cid, "body": text}]}} for cid, text in held.items()]}}
    return {"data": data}


def repo_id(full_name: str) -> int:
    """The GitHub id the stub gives a repository: stable for a name, distinct across the cast's, and never one of the
    installation ids. A test renames a repository by answering the SAME id under another name."""
    return 7_000_000 + zlib.crc32(full_name.lower().encode("utf-8")) % 1_000_000


def github(method, path, *, token, body=None, accept=None, timeout=None):
    """GitHub as the person `mina` sees it: acme and beta (organizations), mina's own account, an admin membership of
    acme and a member's of beta, and the title of every pull request the seed reviewed. An unseeded pull request
    raises `AssertionError`, the harness's tripwire (`screens._github`'s reason).

    AND THE APP'S TWO WRITES ON A SEEDED PULL REQUEST (premium panels S2, Task 4): the inline review and the plain
    comment, each taken — a test that wants GitHub to refuse wraps this stub. A write on a pull request the cast never
    seeded is the same tripwire.

    AND THE CONSOLE'S TITLE READ (premium panels S2, Task 5): `POST /graphql` answers every pull request it asks for
    from `PULL_TITLES`, under the query's own aliases; one the cast never seeded is the tripwire again."""
    if (method, path) == ("POST", "/graphql") and is_sentence_query(body):
        # THE FINDINGS' SENTENCES (`github.finding_sentences`): every pull request asked is one the cast reviewed — one it
        # never seeded is the tripwire — and its threads are the comments `COMMENTS` holds for it.
        for _r, _p, repo, pr in graphql_threads(body):
            assert (repo, pr) in PULL_TITLES, (method, path, repo, pr, "no seeded pull request")
        return 200, threads_answer(body, COMMENTS)
    if (method, path) == ("POST", "/graphql"):
        data: dict = {}
        for r, p, repo, pr in graphql_pulls(body):
            title = PULL_TITLES.get((repo, pr))
            assert title, (method, path, repo, pr, "no seeded pull request")
            data.setdefault(r, {})[p] = {"title": title}
        return 200, {"data": data}
    if method == "POST" and path.startswith("/repos/"):
        repo, _, rest = path.removeprefix("/repos/").partition("/pulls/")
        if not rest:
            repo, _, rest = path.removeprefix("/repos/").partition("/issues/")
        number, _, what = rest.partition("/")
        assert what in ("reviews", "comments") and (repo, int(number)) in PULL_TITLES, (method, path, "no seeded pull")
        return (200, {"id": 9001}) if what == "reviews" else (201, {"id": 7007})
    listing = re.fullmatch(r"/user/installations/(\d+)/repositories", path.split("?")[0])
    if method == "GET" and listing:
        # THE REPOSITORIES OF ONE INSTALLATION THE READER MAY REACH, a hundred to a page as GitHub pages them, `total_count` the
        # whole list's: an installation the cast never seeded is the tripwire.
        names = REPOSITORIES.get(int(listing.group(1)))
        assert names is not None, (method, path, "no seeded installation")
        query = urllib.parse.parse_qs(path.partition("?")[2])
        per, number = int(query.get("per_page", ["30"])[0]), int(query.get("page", ["1"])[0])
        items = [{"id": repo_id(n), "full_name": n, "private": False, "default_branch": "main"} for n in names]
        return 200, {"total_count": len(items), "repositories": items[(number - 1) * per:number * per]}
    if (method, path.split("?")[0]) == ("GET", "/installation/repositories"):
        # THE SAME LIST AS THE APP SEES IT (the repository form's own access check): the installation token the test harness
        # mints is `ghs_app_<installation id>`, so the answer is that installation's.
        names = REPOSITORIES.get(int(token.removeprefix("ghs_app_"))) if token.startswith("ghs_app_") else None
        assert names is not None, (method, path, "no seeded installation")
        query = urllib.parse.parse_qs(path.partition("?")[2])
        per, number = int(query.get("per_page", ["30"])[0]), int(query.get("page", ["1"])[0])
        items = [{"id": repo_id(n), "full_name": n, "private": False, "default_branch": "main"} for n in names]
        return 200, {"total_count": len(items), "repositories": items[(number - 1) * per:number * per]}
    if (method, path.split("?")[0]) == ("GET", "/user/installations"):
        installations = [
            {"id": ACME, "account": {"login": "acme", "type": "Organization"}},
            {"id": BETA, "account": {"login": "beta", "type": "Organization"}},
            {"id": MINA, "account": {"login": PERSON, "type": "User"}}]
        return 200, {"total_count": len(installations), "installations": installations}
    if method == "GET" and path.startswith("/user/memberships/orgs/"):
        org = path.split("?")[0].removeprefix("/user/memberships/orgs/")
        roles = {"acme": "admin", "beta": "member"}
        assert org in roles, (method, path, "no seeded membership")
        return 200, {"role": roles[org], "state": "active"}
    if method == "GET" and "/pulls/" in path:
        repo, _, number = path.removeprefix("/repos/").partition("/pulls/")
        title = PULL_TITLES.get((repo, int(number)))
        assert title, (method, path, "no seeded pull request")
        return 200, {"title": title}
    raise AssertionError((method, path))


class Uncommitted:
    """A connection whose commit is withheld, so a writer that commits (`webhook.handle`, `queue.release`) writes into
    the test's own transaction and the fixture's rollback takes it back. Every other attribute is the connection's.

    A ROLLBACK IS REFUSED, not passed on: it would take back everything the seed wrote before it, and the seed would go
    on writing into a world that is half gone."""

    def __init__(self, conn) -> None:
        self._conn = conn

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        raise AssertionError("a writer rolled back while seeding")


@dataclass(frozen=True)
class Cast:
    now: dt.datetime
    today: dt.date
    ids: dict[str, int]
    arm_repos: tuple[tuple[str, str], ...] = ()
    paths: dict[str, str] = field(default_factory=dict)
    deliveries: dict[str, str] = field(default_factory=dict)


#: The credit an approval put on an account's meter in the prototype: $5,00. Nothing writes it since cleanup 8b of the own-key
#: program; the approval's audit row still carries the amount, as the approvals of that time left it.
_WELCOME = Decimal("5.00")

#: WHAT THE PROTOTYPE'S CHARGE WAS A MULTIPLE OF: its reviews were priced at eight times their cost (the lite book), so a
#: review's cost is its sample charge over this — the same costs the cast settled before nothing was charged (cleanup 8d of
#: the own-key program), so every cost figure the operator's pages draw from the cast stands as it did.
_PROTOTYPE_MULTIPLE = Decimal("8")


def _approval_amounts() -> dict[str, Decimal]:
    """{every account that is approved: the amount its approval's audit row carries}, in roster order, `mina` last.

    $5,00, the prototype's welcome credit — EXCEPT for an account whose sample balance plus its own 30-day charges is
    below $5,00: a $5,00 approval would leave it holding more than the sample says, and no top-up can take that back,
    because a top-up only adds. There the approval is that sum, the amount that leaves the sample's balance after the
    charges, written beside the approval as Onayla's amount once was (no admission takes an amount since cleanup 8b of
    the own-key program). Which accounts these are is the roster's to say, not this docstring's."""
    out = {}
    for account in proto_sample.roster():
        if not account.waiting:
            out[account.name] = min(_WELCOME, account.balance + account.charged)
    out["mina"] = min(_WELCOME, proto_sample.balances()["mina"])
    return out


def _ids() -> dict[str, int]:
    out = {"acme": ACME, "beta": BETA, "mina": MINA}
    n = 0
    for account in proto_sample.roster():
        if account.name not in out:
            out[account.name] = _ROSTER_IDS_FROM + n
            n += 1
    return out


class _Seeder:
    """The cast's writes, in the order the contract asks for (top-ups last)."""

    def __init__(self, db) -> None:
        self.db = db
        #: The inline comments the cast's published findings got, `COMMENTS`' shape (`findings`).
        self.comments: dict[tuple[str, int], dict[int, str]] = {}
        self.ids = _ids()
        self.settings = Settings(database_url="postgresql://unused/unused", webhook_secret=WEBHOOK_SECRET, app_id="1",
                                 open_signup=False)
        # `webhook.handle` re-installs its statement ceiling with `SET LOCAL` after each commit it makes; the seed puts
        # the transaction's own value back, so the ceiling never outlives the delivery it was set for.
        self.timeout = db.execute("SHOW statement_timeout").fetchone()[0]
        self.dated: list[tuple[str, int, int]] = []
        self.deliveries: dict[str, str] = {}

    # -- dates ------------------------------------------------------------------------------------------------------

    def date(self) -> None:
        """Move every review written so far, and its ledger line, back to its own day."""
        with self.db.cursor() as cur:
            cur.executemany("UPDATE reviews SET created_at = now() - make_interval(days => %s, secs => %s) "
                            "WHERE review_id = %s", [(d, k, rid) for rid, d, k in self.dated])
            cur.executemany("UPDATE balance_events SET at = now() - make_interval(days => %s, secs => %s) "
                            "WHERE review_id = %s", [(d, k, rid) for rid, d, k in self.dated])
        self.dated = []

    # -- deliveries -------------------------------------------------------------------------------------------------

    def deliver(self, delivery_id: str, event: str, payload: dict) -> webhook.Decision:
        body = json.dumps(payload).encode("utf-8")
        signature = "sha256=" + hmac.new(WEBHOOK_SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()
        decision = webhook.handle(Uncommitted(self.db), self.settings, delivery_id=delivery_id, event=event,
                                  signature=signature, body=body, our_bot_id=_BOT_ID, our_mention=MENTION)
        self.db.execute(f"SET LOCAL statement_timeout = '{self.timeout}'")
        return decision

    def claim(self, name: str, delivery_id: str) -> queue.Delivery:
        claimed = queue.claim_next(self.db, worker="proto-seed", installation=self.ids[name])
        assert claimed is not None and claimed.delivery_id == delivery_id, (name, delivery_id, claimed)
        return claimed

    # -- the steps --------------------------------------------------------------------------------------------------

    def installations(self) -> None:
        accounts = list(proto_sample.roster())
        for account in accounts:
            decision = self.deliver(f"proto-install-{account.name}", "installation",
                                    _installation(self.ids[account.name], login=account.name,
                                                  account_id=9_000_000 + self.ids[account.name] % 100_000))
            assert decision.state == webhook.STATE_INSTALLATION_RECORDED, (account.name, decision)
        decision = self.deliver("proto-install-mina", "installation",
                                _installation(MINA, login=PERSON, account_id=9_000_000 + MINA % 100_000))
        assert decision.state == webhook.STATE_INSTALLATION_RECORDED, decision
        for name, amount in _approval_amounts().items():
            iid = self.ids[name]
            assert records.approve(self.db, iid) == 1, name
            # THE AUDIT ROW IS THE SHAPE THOSE APPROVALS LEFT, the amount Onayla once credited beside it. No admission puts
            # anything on the ledger since cleanup 8b of the own-key program, and nothing reads a balance since 8d.
            records.record_action(self.db, actor_kind="operator", actor_login=PERSON, actor_github_id=PERSON_ID,
                                  installation_id=iid, action="approve",
                                  after={"status": "allowed", "amount_usd": str(amount), "signup_grant_usd": None})
            # EVERY APPROVED ACCOUNT STORES ITS OWN ANTHROPIC KEY, as every account that is reviewed must (step 6 of the
            # own-key program: `records.held_back` holds the work of one that stores none). The row the key card leaves: a
            # seal's shape and its tail; nothing in the cast opens it. A test of a keyless account removes its row. WRITTEN
            # STRAIGHT INTO THE TABLE, not through `records.keep_provider_key`, whose `FOR SHARE` on the installation's row
            # would last as long as the cast's transaction (the module) and stall any other connection that moves the row.
            self.db.execute("INSERT INTO provider_keys (installation_id, provider, sealed, tail, set_by_id, set_by_login) "
                            "VALUES (%s, %s, %s, %s, %s, %s)",
                            (iid, records.OWN_KEY_PROVIDER, CAST_KEY_SEAL, CAST_KEY_TAIL, PERSON_ID, PERSON))

    def acme_settings(self) -> None:
        """acme at Medium and its held-warnings repository at Low, each with the audit row the console wrote then.

        HISTORY: the level left the product (the "one setting" design),
        so no route writes these any more. The columns and the audit rows stay — unread by the engine, kept as history — and
        the cast still carries both, written as the console wrote them while the level existed."""
        customer = {"actor_kind": "customer", "actor_login": PERSON, "actor_github_id": PERSON_ID}
        was = self.db.execute("SELECT sensitivity FROM installations WHERE installation_id = %s", (ACME,)).fetchone()[0]
        self.db.execute("UPDATE installations SET sensitivity = 'medium' WHERE installation_id = %s", (ACME,))
        assert was != "medium", "the sensitivity did not move"
        records.record_action(self.db, **customer, installation_id=ACME, action="settings",
                              before={"sensitivity": was}, after={"sensitivity": "medium"})
        repo, _n = proto_sample.held_by_setting_repo()
        self.repository_low("acme", repo)

    def repository_low(self, name: str, repo: str) -> None:
        """`repo` of `name` set to write less (Low), with the audit row the console's repository route wrote then —
        history since 2026-10-27, as `acme_settings` says: the stored choice stays, unread."""
        iid = self.ids[name]
        stored = preferences.repository_settings(self.db, iid)
        was = stored.get(repo, {})
        after = {**was, "repository": repo, "sensitivity": "low"}
        self.db.execute("UPDATE installations SET repository_settings = %s::jsonb WHERE installation_id = %s",
                        (json.dumps({**{k: v for k, v in stored.items() if k != repo}, repo: after}), iid))
        records.record_action(self.db, actor_kind="customer", actor_login=PERSON, actor_github_id=PERSON_ID,
                              installation_id=iid, action="settings", target=repo,
                              before={"repository": was}, after={"repository": after})

    def history(self) -> None:
        """The history states (§7.1.3), BEFORE the top-ups so the ledger they are sized from has every charge:
        acme's threshold review 45 days back, charged as every completed review is, with the one settings row in
        today's shape that day; and a stored setting on northstar's mapped repository."""
        r1 = next(e for e in proto_sample.examples() if e.key == "r1")
        self.db.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
            "VALUES (%s, %s, %s, %s, %s, %s::jsonb)",
            (THRESHOLD_REVIEW, ACME, "acme/api", _THRESHOLD_PR, "sha-" + THRESHOLD_REVIEW, json.dumps({"queued": True})))
        cost = r1.charge / _PROTOTYPE_MULTIPLE
        # A LENS REVIEW'S FUNNEL: `units` None, which `badges.review_has_agents` reads as a review that ran agents.
        artifact = {"funnel": {"units": None, "sensitivity": "high"}, "lens_failures": []}
        priced(self.db, THRESHOLD_REVIEW, cost, stages=preview_seed._stage_bill(cost), **records.completion(artifact))
        self.dated.append((THRESHOLD_REVIEW, _THRESHOLD_BACK, 1))
        self.date()
        seq = records.record_action(self.db, actor_kind="customer", actor_login=PERSON, actor_github_id=PERSON_ID,
                                    installation_id=ACME, action="settings", before={"sensitivity": "medium"},
                                    after={"sensitivity": "high"})
        self.db.execute("UPDATE actions SET at = now() - make_interval(days => %s, secs => 2) WHERE seq = %s",
                        (_THRESHOLD_BACK, seq))
        # THE TWO ROWS THAT RECORD A FAMILY, beside S0's that records none (`HISTORY_FAMILIES`): a customer's on a units
        # arm and an operator's on a threshold one, the family beside the setting under `tier_words.FAMILY_KEY`, each dated
        # as S0's row is. Audit rows only: neither moves acme's current setting. NO ROUTE WRITES A LEVEL SINCE IT LEFT THE
        # PRODUCT (2026-10-27), so no live row carries a family; the feed still reads one, and the cast holds one of each for
        # it. WRITTEN AS STORED ROWS, NOT ASKED OF AN ARM: `tier_words.recorded` asked the family of an arm until the lens
        # arms, and with them every threshold arm, were deleted on 2026-11-24.
        for kind, family in (("customer", "units"), ("operator", "threshold")):
            seq = records.record_action(self.db, actor_kind=kind, actor_login=PERSON, actor_github_id=PERSON_ID,
                                        installation_id=ACME, action="settings", before={"sensitivity": "medium"},
                                        after={"sensitivity": "high", tier_words.FAMILY_KEY: family})
            self.db.execute("UPDATE actions SET at = now() - make_interval(days => %s, secs => 2) WHERE seq = %s",
                            (_THRESHOLD_BACK, seq))
        repo, _arm = ARM_REPO
        self.repository_low("northstar", repo)

    def review(self, slot: _Slot, *, file: bool = True) -> None:
        """One review, filed (unless the front door already filed it) and settled at its cost."""
        if file:
            self.db.execute(
                "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
                "VALUES (%s, %s, %s, %s, %s, %s::jsonb)",
                (slot.review_id, self.ids[slot.account], slot.repo, slot.pr, "sha-" + slot.review_id,
                 json.dumps({"queued": True})))
        cost = slot.charge / _PROTOTYPE_MULTIPLE
        # THE ENGINE'S ARTIFACT, READ BY THE WORKER'S OWN DERIVATION (`records.completion`): the lite pipeline's
        # funnel — `units` a number, so the review reads as one that ran no agents — and its dead units, whose list
        # decides `partial` and `lens_failures` exactly as a hosted review's does.
        artifact: dict = {"funnel": {"units": 2, "dead_unit_files": {}}, "lens_failures": []}
        if slot.partial:
            dead = unit_label(2)
            artifact = {"funnel": {"units": 3, "dead_unit_files": {dead: [f"src/{slot.repo.split('/')[1]}/lost.py"]}},
                        "lens_failures": [[dead, "503 from the vendor"]]}
        priced(self.db, slot.review_id, cost, stages=preview_seed._stage_bill(cost), **records.completion(artifact))
        self.dated.append((slot.review_id, slot.back, slot.k))

    def reviews(self) -> None:
        for slot in _SLOTS:
            if slot is not _DELIVERED:
                self.review(slot)
        self.date()

    def calls(self) -> None:
        """The cast's call ledger (`_LEDGER`), through `records.record_calls` in the real Anthropic row's shape, each row
        started `hours` before the database's `now()`."""
        now = self.db.execute("SELECT now()").fetchone()[0].timestamp()
        for review_id in dict.fromkeys(row[0] for row in _LEDGER):
            rows = [preview_seed.anthropic_call(stage=stage, model=model, cost=cost, outcome=outcome,
                                                started_at=now - hours * 3600)
                    for rid, stage, model, cost, hours, outcome in _LEDGER if rid == review_id]
            assert records.record_calls(self.db, review_id, rows) == len(rows)

    def findings(self) -> None:
        """acme's findings, their comments, reactions, merges and merge checks."""
        acme = [s for s in _SLOTS if s.account == "acme"]
        deal = _deal_findings(acme)
        written_seqs: list[tuple[int, int]] = []        # (seq, comment id), insertion order
        merged_seqs: list[tuple[int, bool]] = []         # (seq, published) of every merged review's findings
        real = json.loads(_REAL_ROWS.read_text(encoding="utf-8"))["published"]
        n = 0
        for slot in acme:
            specs = deal[slot.review_id]
            rows = []
            for spec in specs:
                n += 1
                rows.append(_capture_row(real, spec, fingerprint=f"pf-{n}"))
            records.record_findings(self.db, slot.review_id, rows)
            seqs = self.db.execute("SELECT seq, fingerprint, published FROM findings WHERE review_id = %s "
                                   "ORDER BY seq", (slot.review_id,)).fetchall()
            ids = {fp: 3_000_000_000 + seq for seq, fp, published in seqs if published}
            assert records.record_finding_comment_ids(self.db, slot.review_id, ids) == len(ids)
            # EACH COMMENT AS THE PRODUCT WRITES ONE (`inline.finding_comment`), over the row the seed wrote for it.
            for spec, row, (_seq, fp, published) in zip(specs, rows, seqs, strict=True):
                assert row["fingerprint"] == fp, (slot.review_id, fp)
                if published:
                    said = sentence_of(spec["category"], row["finding"]["line"])
                    self.comments.setdefault((slot.repo, slot.pr), {})[ids[fp]] = inline.finding_comment(
                        {"severity": row["finding"]["severity"], "title": said, "claim": said,
                         "category": spec["category"], "lens": row["finding"]["lens"]}, marker=fp)
            written_seqs += [(seq, ids[fp]) for seq, fp, published in seqs if published]
            if slot.back > 0:
                merged_at = self.db.execute("SELECT created_at + interval '1 day' FROM reviews WHERE review_id = %s",
                                            (slot.review_id,)).fetchone()[0]
                assert records.record_merge(self.db, ACME, slot.repo, slot.pr, merged_at=merged_at,
                                            closed_at=merged_at) == 1
                merged_seqs += [(seq, published) for seq, _fp, published in seqs]
        up, down = proto_sample.reactions()
        assert len(written_seqs) >= max(up, down)
        for i, (seq, comment_id) in enumerate(written_seqs):
            assert records.record_finding_reaction(self.db, seq, comment_id=comment_id, up=int(i < up),
                                                   down=int(i < down))
        changed_left = proto_sample.changed_before_merge()
        for seq, published in merged_seqs:
            verdict = "changed" if published and changed_left > 0 else "unchanged"
            if verdict == "changed":
                changed_left -= 1
            assert records.record_at_merge(self.db, seq, verdict)
        assert changed_left == 0, "fewer merged written findings than changed before merge"

    def queue_endings(self) -> None:
        """One delivery of each ending: done, duplicate, failed, stranded, pending."""
        north = _DELIVERED
        payload = _pr(self.ids["northstar"], repo=north.repo, number=north.pr, sha="5eed" + "0" * 12)
        done = self.deliver("proto-done", "pull_request", payload)
        assert done.state == webhook.STATE_PENDING, done
        self.claim("northstar", "proto-done")
        filed = self.db.execute("SELECT review_id FROM reviews WHERE installation_id = %s AND repo = %s AND pr = %s",
                                (self.ids["northstar"], north.repo, north.pr)).fetchall()
        assert len(filed) == 1, filed
        delivered = _Slot(north.account, filed[0][0], north.repo, north.pr, north.back, north.k, north.charge)
        self.review(delivered, file=False)
        self.date()
        assert queue.release(Uncommitted(self.db), "proto-done", queue.Outcome.done()) == queue.STATE_DONE
        duplicate = self.deliver("proto-duplicate", "pull_request", payload)
        assert duplicate.state == webhook.STATE_DUPLICATE, duplicate
        lumen = self.ids["lumen"]
        repo = _REPO_OF.format(name="lumen")
        for ending in ("failed", "stranded", "pending"):
            decision = self.deliver(f"proto-{ending}", "issue_comment",
                                    _comment(lumen, body_text=f"{MENTION} review", repo=repo,
                                             number=_MENTION_PRS[ending]))
            assert decision.state == webhook.STATE_PENDING, (ending, decision)
            if ending == "failed":
                self.fail_until_given_up()
        self.db.execute("UPDATE webhook_deliveries SET received_at = now() - %s - interval '1 minute' "
                        "WHERE delivery_id = 'proto-stranded'", (reconcile.STRANDED_AFTER,))
        self.db.execute("UPDATE webhook_deliveries SET received_at = now() - interval '6 minutes' "
                        "WHERE delivery_id = 'proto-pending'")
        self.waiting_account()
        self.deliveries = {ending: f"proto-{ending}" for ending in ("done", "duplicate", "failed", "stranded",
                                                                    "pending", "waiting")}

    def waiting_account(self) -> None:
        """One pull request from an account still waiting for its approval: the gate refuses it (`not_allowed`) and queues
        the account's one `greet:{installation_id}` job, which stays `pending`. Without it no waiting account has sent
        anything, and Bekleyen's foot ("Onay bekleyen N müşterinin pull request'leri de sırada") counts accounts with a
        refused delivery, so it would never be drawn on the cast. The greeting row is a real pending job, so Bekleyen and
        Servis durumu's pending count gain a "Karşılama" row (premium panels S4, Task 5)."""
        waiting = self.ids[_WAITING_ACCOUNT]
        decision = self.deliver("proto-waiting", "pull_request",
                                _pr(waiting, repo=_REPO_OF.format(name=_WAITING_ACCOUNT), number=_WAITING_PR,
                                    sha="9a17" + "0" * 12))
        assert decision.state == webhook.STATE_NOT_ALLOWED, decision

    def fail_until_given_up(self) -> None:
        """Claim and fail `proto-failed` until the queue gives up on it. Each retry waits `RETRY_SPACING_S` per attempt
        after its last claim, and `now()` stands still inside one transaction, so the claim's stamp is moved back by
        that spacing before the next claim — the seed's one moved timestamp in the queue."""
        for _attempt in range(queue.MAX_ATTEMPTS):
            self.claim("lumen", "proto-failed")
            state = queue.release(Uncommitted(self.db), "proto-failed", queue.Outcome.failed("503 from the vendor"))
            if state == queue.STATE_FAILED:
                return
            self.db.execute("UPDATE webhook_deliveries SET claimed_at = claimed_at - make_interval(secs => %s * attempts) "
                            "WHERE delivery_id = 'proto-failed'", (queue.RETRY_SPACING_S,))
        raise AssertionError("proto-failed was never given up on")

    def top_ups(self) -> None:
        """Each account's sample balance as one Paddle top-up dated before the 30-day window — Ödemeler's history. Zero is
        no top-up. (It closed each balance on the sample's, sized from the ledger after every charge, until nothing was
        charged and no page read a balance: cleanup 8d of the own-key program.)"""
        targets = {a.name: a.balance for a in proto_sample.roster() if not a.waiting}
        targets["mina"] = proto_sample.balances()["mina"]
        for name, target in targets.items():
            iid = self.ids[name]
            top_up = target.quantize(_CENT)
            if top_up == 0:
                continue
            txn = f"txn_proto_{name}"
            paid_before.paid(self.db, transaction_id=txn, installation_id=iid, amount_usd=top_up,
                             github_user_id=PERSON_ID, login=PERSON)
            self.db.execute("UPDATE payments SET created_at = now() - make_interval(days => %s), "
                            "completed_at = now() - make_interval(days => %s) WHERE transaction_id = %s",
                            (_TOP_UP_BACK, _TOP_UP_BACK, txn))
            self.db.execute("UPDATE balance_events SET at = now() - make_interval(days => %s) "
                            "WHERE reference = %s AND kind = 'top_up'", (_TOP_UP_BACK, txn))


def _deal_findings(acme: list[_Slot]) -> dict[str, list[dict]]:
    """acme's findings per review: `classes()` and `categories()` exactly, the published ones by
    `PUBLISHED_CATEGORIES`; the five waiting examples on their own reviews; every held warning on the repository set to
    hold them; the examples' counts as listed and the rest dealt round-robin over acme's other reviews."""
    classes = proto_sample.classes()
    waiting = proto_sample.waiting()
    examples = {e.key: e for e in proto_sample.examples()}
    written_classes = [cls for cls in (BLOCKING, MINOR, SUGGESTION) for _ in range(classes[cls][0])]
    written_categories = [c for c, n in PUBLISHED_CATEGORIES.items() for _ in range(n)]
    assert len(written_classes) == len(written_categories), "the published categories are not the written count"
    written = [{"cls": cls, "category": c, "published": True} for cls, c in zip(written_classes, written_categories)]
    held_categories = Counter(proto_sample.categories())
    held_categories.subtract(Counter(PUBLISHED_CATEGORIES))
    held_categories.subtract(Counter(w.category for w in waiting))
    assert not -held_categories, held_categories
    held_classes = Counter({cls: classes[cls][1] for cls in classes})
    held_classes.subtract(Counter(w.severity for w in waiting))
    assert not -held_classes, held_classes
    category_pool = [c for c in proto_sample.categories() for _ in range(held_categories[c])]
    held_repo, held_minor = proto_sample.held_by_setting_repo()
    assert held_minor == held_classes[MINOR] and not held_classes[BLOCKING], held_classes

    out: dict[str, list[dict]] = {s.review_id: [] for s in acme}
    held_room = {s.review_id: examples[s.example].held for s in acme if s.example}
    written_room = {s.review_id: examples[s.example].written for s in acme if s.example}
    others = [s.review_id for s in acme if not s.example]

    def put(rid: str, spec: dict) -> None:
        out[rid].append(spec)
        if rid in held_room and not spec["published"]:
            held_room[rid] -= 1
            assert held_room[rid] >= 0, rid
        if rid in written_room and spec["published"]:
            written_room[rid] -= 1
            assert written_room[rid] >= 0, rid

    for w in waiting:
        put(_example_id(w.example), {"cls": w.severity, "category": w.category, "published": False, "file": w.file,
                                     "line": w.line, "claim": w.text})
    # THE HELD WARNINGS, ON THE REPOSITORY SET TO HOLD THEM: its example reviews' room first, then its other reviews.
    minor_targets = [s.review_id for s in acme if s.repo == held_repo]
    turn = 0
    for _ in range(held_classes[MINOR]):
        while minor_targets[turn % len(minor_targets)] in held_room and not held_room[minor_targets[turn % len(minor_targets)]]:
            turn += 1
        put(minor_targets[turn % len(minor_targets)], {"cls": MINOR, "category": category_pool.pop(0), "published": False})
        turn += 1
    suggestions = [{"cls": SUGGESTION, "category": c, "published": False} for c in category_pool]
    assert len(suggestions) == held_classes[SUGGESTION], (len(suggestions), held_classes)
    for rid, room in list(held_room.items()):
        for _ in range(room):
            put(rid, suggestions.pop(0))
    for rid, room in list(written_room.items()):
        for _ in range(room):
            put(rid, written.pop(0))
    for i, spec in enumerate(written):
        put(others[i % len(others)], spec)
    for i, spec in enumerate(suggestions):
        put(others[i % len(others)], spec)
    assert not any(held_room.values()) and not any(written_room.values())
    # THE THREE-REASON HOLD (§7.1.3): r3's held findings by the setting, the budget and a duplicate — replacing the
    # setting on two of them only, so every count above stands.
    texts = {w.text for w in waiting if _example_id(w.example) == THREE_REASONS}
    held = [spec for spec in out[THREE_REASONS] if not spec["published"]]
    examples_held = [spec for spec in held if "claim" in spec and spec["claim"] in texts]
    others_held = [spec for spec in held if spec not in examples_held]
    assert len(examples_held) == len(_THREE_REASON_HOLDS["waiting"]), examples_held
    assert len(others_held) == len(_THREE_REASON_HOLDS["others"]), others_held
    for spec, reason in zip(examples_held, _THREE_REASON_HOLDS["waiting"]):
        spec["held_by"] = reason
    for spec, reason in zip(others_held, _THREE_REASON_HOLDS["others"]):
        spec["held_by"] = reason
    return out


def _capture_row(real: dict, spec: dict, *, fingerprint: str) -> dict:
    """One capture row in the real row's shape (`capture_rows.json`'s `published` entry), as a lite finding: lens
    `lite:<category>`, the engine's word for its class, and — held — the claim it keeps and a trace whose reason
    `records.held_reason` reads as the one asked for."""
    row = copy.deepcopy(real)
    finding = row["finding"]
    finding.pop("lens_title", None)
    line = spec["line"] if "line" in spec else 10 + int(fingerprint.removeprefix("pf-"))
    finding.update(category=spec["category"], lens=LENS_PREFIX + spec["category"],
                   severity=_ENGINE_WORD[spec["cls"]], line=line,
                   file=spec["file"] if "file" in spec else f"src/{spec['category']}.py")
    finding["anchor"]["end_line"] = line
    row.update(fingerprint=fingerprint, finding_id="f" + fingerprint, published=spec["published"])
    if not spec["published"]:
        finding["claim"] = spec["claim"] if "claim" in spec else (
            f"A {spec['category']} finding held on line {line}.")
        reason = spec["held_by"] if "held_by" in spec else "sensitivity"
        row["trace"] = copy.deepcopy(_HELD_TRACE[reason])
        assert records.held_reason(row) == reason, (reason, row["trace"])
    return row


def _plant_a_refuted_held_finding(db, installation_id: int) -> tuple[str, int]:
    """One more held finding with its text on the account's newest review, refuted by a second check: the real capture
    row's shape (`capture_rows.json`'s `published` entry, as the cast writes every finding), held, its verdict
    `refuted` — the one reason a held finding was never offered for posting (`records.NOT_REFUTED`). Written through
    `records.record_findings`. THE OPERATOR'S PAGES COUNT IT AS NOT WAITING (`panel._kept`), which is what the tests
    that plant it pin; it lives here, with the other writers of the cast, and no test module exports it."""
    rid = db.execute("SELECT review_id FROM reviews WHERE installation_id = %s ORDER BY created_at DESC LIMIT 1",
                     (installation_id,)).fetchone()[0]
    real = json.loads(_REAL_ROWS.read_text(encoding="utf-8"))["published"]
    row = _capture_row(real, {"cls": MINOR, "category": "security", "published": False}, fingerprint="pf-9001")
    row = copy.deepcopy(row)
    row["finding"]["verdict"] = "refuted"
    assert records.held_reason(row) == "refuted", "fixture: the plant reads as refuted"
    assert records.record_findings(db, rid, [row]) == 1
    seq = db.execute("SELECT seq FROM findings WHERE review_id = %s AND fingerprint = %s",
                     (rid, "pf-9001")).fetchone()[0]
    return rid, seq


def _held_seq(db, installation_id: int) -> tuple[str, int]:
    """A held finding of the r1 example whose text is still kept and that was not refuted: its review id and its seq. The
    first such finding of the example's pull request, newest review first (`records.HELD_FINDING_WHERE` is the predicate
    the operator's pages count by). Read straight from the rows, since nothing in `records` lists them for a customer now."""
    ex = next(e for e in proto_sample.examples() if e.key == "r1")
    found = db.execute(
        "SELECT f.review_id, f.seq FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "WHERE r.installation_id = %s AND r.repo = %s AND r.pr = %s AND " + records.HELD_FINDING_WHERE +
        " ORDER BY r.created_at DESC, r.review_id, f.seq LIMIT 1", (installation_id, ex.repo, ex.pr)).fetchone()
    assert found is not None, "fixture: the r1 example holds a finding with its text kept"
    return found[0], found[1]


def seed(db, *, traffic: bool = True) -> Cast:
    """Write the prototype's cast on `db` and answer what a reader needs to find it. `traffic=False` skips the
    ~10^5 tally adds of `proto_traffic.seed_traffic`, for the tests that read none."""
    now = db.execute("SELECT now()").fetchone()[0]
    today = db.execute("SELECT (now() AT TIME ZONE 'UTC')::date").fetchone()[0]
    seeder = _Seeder(db)
    seeder.installations()
    seeder.acme_settings()
    seeder.reviews()
    seeder.calls()
    seeder.findings()
    seeder.queue_endings()
    seeder.history()
    seeder.top_ups()
    if traffic:
        proto_traffic.seed_traffic(db, today)
    COMMENTS.clear()
    COMMENTS.update(seeder.comments)
    REPOSITORIES.clear()
    REPOSITORIES.update({iid: [_REPO_OF.format(name=name)] for name, iid in seeder.ids.items()})
    REPOSITORIES[ACME] = list(proto_sample.repo_counts())
    # ACME'S DIARY (repo diary P3): two of the four repositories it lists hold the fixture's real merged pull requests, and
    # the reviews acme already has on them attach to the newest human changes there, so a change that was reviewed exists.
    assert all(n in REPOSITORIES[ACME] for n in diary_seed.PROTO_REPOS), (diary_seed.PROTO_REPOS, REPOSITORIES[ACME])
    diary_seed.seed(db, installation_id=ACME, repos=[(repo_id(n), n) for n in diary_seed.PROTO_REPOS], now=now,
                    reviews=[(s.repo, s.pr) for s in _SLOTS if s.account == "acme" and s.repo in diary_seed.PROTO_REPOS])
    return Cast(now=now, today=today, ids=dict(seeder.ids), arm_repos=(ARM_REPO,),
                paths={"admin-installation": f"/admin/i/{seeder.ids['northstar']}"},
                deliveries=dict(seeder.deliveries))


def plant_delivery(db, like: str, guid: str, **columns) -> None:
    """A delivery the cast's writers did not write, in the shape of one they did: the cast's row `like` (written by the
    product's own intake and queue, `_Seeder.queue_endings`) copied under the id `guid`, with `columns` moved — so a
    test that needs a delivery received, given up on or left at a moment of its own plants a real row's shape, never an
    imagined one. Every column is copied by the name the table reads back, so a column added later rides along; a name
    in `columns` the table does not have is refused rather than dropped."""
    cur = db.execute("SELECT * FROM webhook_deliveries WHERE delivery_id = %s", (like,))
    row = cur.fetchone()
    assert row is not None, f"no delivery {like!r} to copy"
    values = dict(zip((c.name for c in cur.description), row))
    unknown = set(columns) - set(values)
    assert not unknown, f"webhook_deliveries has no column {sorted(unknown)}"
    values.update(columns, delivery_id=guid)
    db.execute(sql.SQL("INSERT INTO webhook_deliveries ({}) VALUES ({})").format(
        sql.SQL(", ").join(map(sql.Identifier, values)), sql.SQL(", ").join(sql.Placeholder() * len(values))),
        list(values.values()))
