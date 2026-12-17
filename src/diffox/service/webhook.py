"""The front door: write first, decide second, answer fast, run nothing here.

🔴 THE ORDER IS THE DESIGN AND IT IS NOT NEGOTIABLE (§5.1). GitHub retries NOTHING. A
response slower than ten seconds is a delivery counted as failed, manual re-delivery
reaches three days back, and after that the review is lost for good. NOTHING IN THIS
MODULE BOUNDS THE REQUEST TO THOSE TEN SECONDS — the §5.1 UNMET block below `STATEMENT_TIMEOUT_MS`
is the record of that, and it is the first thing to read before adding a statement here. Two consequences
shape every line below:

  1. **The raw body of a signed delivery reaches Postgres before anything else can
     reject it.** A delivery we go on to refuse is still a delivery that happened, and
     Task 6's reconciliation scan reads this table — it is the only thing that can
     answer "what arrived" once the answer stops being derivable from anything else. A
     request that fails the HMAC is answered 401 by the route and reaches nothing;
     `handle()`'s own step 2 below is the second door for callers that reach it
     without the route.
  2. **Every deliberate drop answers 202.** A drop is not an error. A non-2XX teaches
     GitHub the delivery failed, and with no retry that is how a drop becomes a loss.
     `handle()`'s own step 2 still answers 401 for a caller that reaches it directly
     with a forged signature, over a row item 1 above already committed — a refusal of
     something that was never GitHub's — and the THREE request shapes the route
     refuses before recording anything at all: a request carrying no
     `X-GitHub-Delivery` (400), which has no primary key to be written under; a body
     over `MAX_BODY_BYTES` (413), which is larger than any payload GitHub sends; and a
     signature that fails the HMAC (401), for item 1's own reason. None of the three is
     a lost delivery, because none of them could have been one.

THE WRITE IS COMMITTED ON ITS OWN, BEFORE THE DECISION. `db.connect` commits on a clean
exit and rolls back on a raise, which is right for a unit of work and wrong for this
one: rule 1 above says the row must survive the handler's OWN later failure, and a row
that is rolled back by the exception it was written to outlive is not a record. So this
module commits explicitly, once per step that has decided something — this sentence read
"three times at most" until step 8 grew the promotion that closes the claim window, and a
count of commits written in prose is a number the next edit falsifies — and
`db.connect`'s docstring names that as the visible way to ask for it.

NOTHING HERE RUNS A REVIEW OR CLONES ANYTHING, AND THE ONE GITHUB CALL LEFT IS THE APP
ASKING WHO IT IS. This sentence used to end "OR CALLS GITHUB" flatly, and the exception is
worth naming rather than hiding: `mount_webhook`'s `identity` resolver may make up to
three calls when the App's own handle and bot id are still unknown, bounded to once per
`app.IDENTITY_RETRY_S` and never again once both are learned. Nothing on this path calls
GitHub ABOUT THE DELIVERY, which is what the sentence was protecting — no token is minted
for the installation, nothing is posted, and a customer's repository is not touched.

THE DELIVERY ROW IS THE QUEUE (§5.1, §7.1) — a delivery with work left to do is PROMOTED
to `state = 'pending'` by the last of the steps below, having been born `received` where
nothing claims it, and a worker claims it later. A second queue component would be a
second record of the same fact, and two records of one fact are two records that can
disagree.

WHY THE STATE VOCABULARY IS FLAT AND EVERY VALUE NAMES A DECISION. The schema gives a
delivery `state`, `processed_at` and `last_error`, and a deliberate drop is not an
error — putting the reason in `last_error` would make every capped installation read as
a fault. So the reason lives in `state`, one value per decision, and `last_error` stays
what it says it is. Task 5 claims `pending` and nothing else.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import sys

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, ContextManager, Optional

import psycopg
import psycopg.errors
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb
from starlette.concurrency import run_in_threadpool

from diffox.service.publish import _own_words, asks_for_ultra, asks_to_resolve, parse_command
from diffox.service import api_store, diary, diary_store, records, scan_store
from diffox.service.db import connect as default_connect
from diffox.service.settings import Settings, scans
from diffox.service.states import (  # noqa: F401  (re-export; see below)
    KIND_ADMIT,
    KIND_BASE_CHANGED,
    KIND_CAPPED_NOTICE,
    KIND_DIARY_PR,
    KIND_DIARY_PUSH,
    KIND_GREET,
    KIND_MENTION,
    KIND_MENTION_ULTRA,
    KIND_MERGE,
    KIND_NO_KEY_NOTICE,
    KIND_PUBLISH,
    KIND_REDRAW,
    KIND_RESOLVE,
    KIND_REVIEW,
    STATE_BOT_LOOP,
    STATE_CAPPED,
    STATE_DB_TIMEOUT,
    STATE_DB_UNAVAILABLE,
    STATE_DUPLICATE,
    STATE_FORGED,
    STATE_INSTALLATION_RECORDED,
    STATE_MERGE_RECORDED,
    STATE_NO_KEY,
    STATE_NO_TRIGGER,
    STATE_NOT_ALLOWED,
    STATE_OUTSIDER,
    STATE_PENDING,
    STATE_RECEIVED,
    STATE_REPLAY,
    STATE_UNKNOWN_INSTALLATION,
)
from diffox.service.records import (
    _ReviewKey,
    forget_installation,
    remember_installation,
    review_id_for_delivery,
)
from diffox.service.identity import diary_pr_id, push_of, target_of
from diffox.service.pulls import is_draft
from diffox.service.verify import _field, is_our_own_comment, verify_signature

#: The three headers a delivery is addressed by. Named here rather than at four call
#: sites: where the same derivation is written by hand in several places, the
#: duplication is the defect.
HEADER_DELIVERY = "X-GitHub-Delivery"
HEADER_EVENT = "X-GitHub-Event"
HEADER_SIGNATURE = "X-Hub-Signature-256"

#: The largest body this route will read. GitHub's own documented maximum webhook payload
#: is 25 MB, so anything above it is not a delivery this service could ever have to
#: accept — which is what makes a refusal safe rather than a policy that might drop one.
#:
#: 🔴 THERE WAS NO BOUND ANYWHERE. `await request.body()` buffers whatever arrives;
#: uvicorn, starlette and h11 impose no limit, `serve._uvicorn_kwargs` sets none, and this
#: repository holds no Caddy configuration. Measured: a 64 MiB body with a bogus signature
#: was read whole into the API process, INSERTED as `received` and committed, and only
#: then flipped to `forged` — one durable row and one stranger's 64 MiB per request, on
#: the box that also holds production Postgres, at the sender's own bandwidth.
#:
#: A PROXY IN FRONT MAY STOP AN OVERSIZED BODY SOONER (Caddy's `request_body max_size`),
#: and nothing here relies on one: this constant and the two below are what make the
#: service safe on its own, which is the half a reader of this file can check.
MAX_BODY_BYTES = 25 * 1024 * 1024

#: 🔴 THE MOST UNVERIFIED BODY THIS PROCESS HOLDS AT ONCE, over every request still being
#: read. `MAX_BODY_BYTES` bounds one request and nothing bounded how many are read
#: together: `serve` sets no `limit_concurrency`, so a hundred connections each sending
#: just under the cap held 2.5 GB of a stranger's bytes in the process, before any of them
#: was checked. Past this a request is answered 503 with nothing recorded, and a real
#: delivery refused here is one `reconcile` finds unrecorded and asks GitHub to send
#: again. Four of the largest payloads GitHub sends fit at once.
UNVERIFIED_BYTES_AT_ONCE = 4 * MAX_BODY_BYTES

#: How long a body may take to arrive. GitHub counts a delivery as failed after ten
#: seconds (§5.1), so a body still arriving after that is not one GitHub is waiting on,
#: and without a limit a connection that sends one byte a minute held its share of
#: `UNVERIFIED_BYTES_AT_ONCE` for as long as it liked.
BODY_READ_SECONDS = 10.0

#: The events GitHub sends about the installation ITSELF (§4.2's fourth row). They are
#: not subscribed to and cannot be: GitHub delivers them to every App that has a webhook,
#: which is why §4.2 lists them with "hepsi" where the other rows name actions.
INSTALLATION_EVENTS = ("installation", "installation_repositories")

#: The `installation` actions after which we can do nothing for this installation. A
#: suspended App mints no token, so `suspend` belongs beside `deleted` — and `unsuspend`
#: deliberately does NOT, so it takes the remember path and clears `uninstalled_at`
#: exactly the way a reinstall does.
INSTALLATION_ENDED = ("deleted", "suspend")
#: The `installation` actions that can put an account in a person's console list: a new install, a permission accepted
#: (an organization is read through its "Members" grant, `console.readable`), and a suspension lifted.
INSTALLATION_GAINED = ("created", "new_permissions_accepted", "unsuspend")

# --------------------------------------------------------------------------------
# THE DELIVERY STATES USED TO BE WRITTEN DOWN HERE. They are defined in `states.py` now
# and imported at the top of this file, which re-exports them: `webhook.STATE_PENDING`
# and `from ...webhook import STATE_FORGED` both still resolve. What moved is the place
# the string is written, and the reason is in `states.py`'s own docstring — `reconcile`
# needed three of these and had to import THIS module, which put `import psycopg` on the
# import path of a test module CI collects without the `service` extra.
# --------------------------------------------------------------------------------

#: The status an installation must carry before anything runs. §4.4:
#: `status ∈ {pending, allowed, blocked}`, default `pending`, and the beta's order is
#: reversed — the login is made `allowed` first and the person installs second.
#:
#: 🔴 `schema.sql`'s comment on this column USED TO name the three states as 'pending',
#: 'active' and 'blocked', and this constant used to name that disagreement and decline
#: to fix it — "reconciling it means editing a schema comment that belongs to another
#: task". That was the wrong call, and naming a defect is not closing one: nothing on
#: this branch writes an `installations` row, so a human sets the column by hand and the
#: schema comment IS the operating instruction. An operator following it wrote 'active',
#: the column had no CHECK and took it, and a customer who was on the allowlist got 202
#: `not_allowed` on every delivery with their reviews silently never running.
#:
#: Reconciled to §4.4's three values, and the column now carries
#: `installations_status_is_one_of_the_three` so the typo is invalid by construction
#: rather than silently non-spending.
ALLOWED_STATUS = "allowed"

#: §4.2 said `synchronize` was deliberately NOT here — recorded for the `ALREADY_FIXED`
#: signal and triggering nothing. IT IS HERE NOW, and the reason the spec is overridden
#: rather than followed is that the other half of this repository always disagreed with
#: it: `review-pr.yml` reviewed every push, and its own comment argued why — "a PR's
#: later commits are the ones least likely to have been read carefully". Two parts of one
#: product held opposite positions on one question, and turning the Actions path off on
#: 2026-08-27 resolved it by accident, in the direction nobody had argued for.
#:
#: Settled against what the market does, measured rather than assumed: the leading review
#: products re-review on every push by default, or bill per review past a cap, or bill usage
#: on top of a seat. Nobody reviews only the opening commit.
#:
#: The bill is bounded by the two mechanisms that come with it and not by refusing the
#: event: the review is INCREMENTAL (based at the last reviewed head, not the branch
#: point) and it stops after this installation's own ceiling — `preferences.resolve`'s
#: `per_pr_cap`, which is the `pr_review_cap` column where the customer set one,
#: `AUTO_PAUSE_AFTER_REVIEWED_COMMITS` where they did not, and zero for a repository
#: the customer put in Manual mode.
#:
#: 🔴 A RETARGET IS NOT HERE, AND THAT WAS DECIDED (2026-10-25). `edited` with `changes.base`
#: brings no commit: its head is one a push already brought, and where that push was reviewed
#: its `reviews` row makes this delivery a duplicate at section 7 (`reviews_one_per_head_sha`)
#: — the machinery reviews a head once. Reviewing it again against the new base would need the
#: base in the review's identity — a second row, a second charge and a second summary for one
#: commit — and an author flipping the base back and forth would buy one review per flip, the
#: loop `reopened` was closed against. So a retarget is seen by the next push, which is reviewed
#: whole from the new base and under its rules (`records.reviewed_heads`' `base_ref`), and a
#: mention reviews nothing new on a head that is already reviewed.
#: `test_a_retarget_alone_queues_no_review` holds the event out.
#:
#: WHAT A RETARGET DOES QUEUE IS A JOB THAT REVIEWS NOTHING (`KIND_BASE_CHANGED`): until
#: that push, the head's `diffox` row says its review was made against the
#: previous base — and is the review's own again when the base comes back. `route_of` routes it.
TRIGGERING_PR_ACTIONS = ("opened", "reopened", "ready_for_review", "synchronize")

#: THE ACCOUNTS WHOSE PULL REQUESTS ARE VERSION BUMPS, and which are therefore not
#: reviewed on their own. Both push their branches INTO the repository, so the fork test
#: in `route_of` never saw them: every one was reviewed and paid for like a person's, and
#: so was each rebase the bot did afterwards, up to the per-pull-request ceiling.
#: Dependabot opens up to five at once by default — enough to spend a new account's
#: credit before anybody on the team has opened a pull request of their own.
#:
#: BY LOGIN, AND NOT BY `user.type == "Bot"`. That type is also what GitHub gives a
#: coding agent's account (`devin-ai-integration[bot]`, for one), and a pull request an agent
#: wrote is the one a team most wants read — the broad rule would have switched the
#: product off exactly there. Two names, because two are what the evidence covers; a
#: third is a line here and a case in the test, not a setting.
#:
#: A login ending in `[bot]` belongs to a GitHub App: a username cannot carry brackets,
#: so nobody can take one of these names to hide a pull request from review. A Renovate
#: somebody hosts under an ordinary user account is not on this list and is reviewed.
#:
#: NOT A REFUSAL — A MAINTAINER'S MENTION REVIEWS IT, because that path asks who is
#: asking and never who opened the pull request.
#: `test_a_dependency_bot_waits_for_a_mention.py` holds both halves, on
#: author records read from GitHub.
DEPENDENCY_BOTS = frozenset({"dependabot[bot]", "renovate[bot]"})


def is_a_dependency_bot(login: object) -> bool:
    """Did one of `DEPENDENCY_BOTS` open this pull request — `login` is its `user.login`, from a webhook's
    `pull_request` or from the API's answer, which are one shape.

    `isinstance` BEFORE `in`: a login that is not text reads as "not one of them" — `draft`'s direction, the one
    that reviews by mistake — and a list in that field is unhashable, which against a frozenset is a `TypeError`
    and a 500 GitHub would redeliver. ONE READING FOR BOTH PLACES THAT ASK: the router, which leaves such a pull
    request's push unreviewed (`route_of`), and a retarget's row, which promises the next push a review only where
    it gets one (`handler._base_changed_line`)."""
    return isinstance(login, str) and login in DEPENDENCY_BOTS

#: The server-side ceiling on any one statement, in milliseconds. SERVER-SIDE and not a
#: Python timer, because a Python timer cannot interrupt a blocked socket read and this
#: is the one bound the handler cannot talk itself out of. Ten seconds is the whole
#: budget (§5.1) and the write is the first thing in it, so the ceiling has to leave
#: room for the rest of the request plus the response itself.
#:
#: 🔴 "THE ONE BOUND" IS TRUE OF STATEMENTS AND WAS READ AS TRUE OF THE REQUEST, which is
#: how the connect shipped unbounded. A server-side timeout binds only once a statement
#: has been SENT; while libpq is still opening the socket there is no statement and this
#: ceiling cannot fire at all. `db.CONNECT_TIMEOUT_S` is the other bound on that half.
#:
#: 🔴 AND IT WAS READ AS TRUE OF THE REQUEST A SECOND TIME. The comment here, `db.py`'s
#: and a GREEN TEST all called these two "consecutive halves of the same ten seconds",
#: which is arithmetic about a model the handler does not have: `statement_timeout` is
#: PER STATEMENT, and one accepted `pull_request` delivery issues MANY — the count is not
#: written down here because it is a number this file's own edits move, and it has been
#: wrong in three comments already;
#: `test_webhook.py::test_the_statement_ceiling_is_applied_ONCE_PER_TRANSACTION_and_not_before_every_statement`
#: derives it instead. The worst case is a 5s connect plus that count times five seconds
#: behind §5.1's ten-second promise, with every bound in the code respected and GitHub
#: counting every one of those deliveries failed. THAT WORST CASE IS STILL OPEN — see the
#: block below, which is where this file records it rather than claiming a bound.
STATEMENT_TIMEOUT_MS = 5_000

# --------------------------------------------------------------------------------
# 🔴 §5.1'S TEN-SECOND **REQUEST** BUDGET IS UNMET, AND THIS BLOCK IS THE RECORD.
#
# It replaces a constant (`REQUEST_BUDGET_S`), a deadline object, a per-transaction
# ceiling derived from it and a `threading.Timer` watchdog — a mechanism that was built,
# measured and REFUTED three times.
#
# WHAT EXISTS. `STATEMENT_TIMEOUT_MS` above, installed by `_apply_statement_ceiling` as a
# `SET LOCAL`: the bound is PER STATEMENT, and because `LOCAL` is transaction-scoped it is
# re-installed once PER TRANSACTION. `db.CONNECT_TIMEOUT_S` bounds the socket open, which
# is the one leg no server-side timeout can reach. Those two are the whole of it.
#
# WHAT DOES NOT EXIST: ANY BOUND ON THE REQUEST. One accepted `pull_request` delivery
# sends many statements across several transactions — the count is derived by
# `test_webhook.py` and deliberately written down nowhere, because it stood
# as "eleven" in three comments and was ten when somebody counted — each bounded
# independently, with unbounded Python time between them. A REQUEST CAN THEREFORE TAKE
# LONGER THAN TEN SECONDS; GitHub then counts that delivery failed and retries nothing.
# This is an open, measured cost of this branch and not a defect somebody has yet to
# notice.
#
# MEASURED ON THIS CODE, at the SHIPPED `STATEMENT_TIMEOUT_MS` with nothing monkeypatched,
# driving the ASGI app against a real PostgreSQL 16: an accept path whose first four
# statements are cheap and whose remainder sleeps 4.9s each answered at 29.56s and 29.49s
# — 2.96x §5.1's ten seconds — with statements still being sent at t = 14.77, 19.71 and
# 24.64. THE ANSWER WAS 202/`pending`, not a 503: the delivery is queued and durable, and
# GitHub gave up on it twenty seconds earlier. Every one of those statements was inside
# its own 5000ms ceiling, which is the whole point — this is not a bound being violated,
# it is a bound that does not exist.
#
# 🔴 AND AN OVERRUN IS INVISIBLE IN THE RECORD, WHICH IS THE HALF THAT COSTS AN OPERATOR.
# Nothing bounds the request, so nothing raises, so the ONLY thing that could say a
# delivery blew §5.1's ten seconds is the row it left behind — and it cannot. Measured on
# this code against a real PostgreSQL 16, same app, same database:
#
#     QUEUED review, overran        wall 29.56s   202/pending      state=pending
#                                   record says:  NOT DERIVABLE (`processed_at` IS NULL)
#     QUEUED review, normal         wall  0.03s   202/pending      state=pending
#                                   record says:  NOT DERIVABLE (`processed_at` IS NULL)
#     SETTLED no_trigger, overran   wall 24.67s   202/no_trigger   state=no_trigger
#                                   record says:  9.87s
#
# The two `pending` rows are IDENTICAL in every column a reader can use — a 29.56s
# request and a 0.03s one leave the same record — and `pending` is the money path, the
# one that becomes a review. `processed_at` is deliberately NULL there ("queued is not
# processed", see `_queue`), which is right on its own terms and leaves the queued
# delivery with no duration at all.
#
# For a SETTLED row the derivable span is not merely coarse, it is wrong by 2.5x, and the
# reason is mechanical rather than a rounding: `received_at DEFAULT now()` and `_settle`'s
# `processed_at = now()` both take Postgres's `now()`, which is FROZEN AT TRANSACTION
# START. Verified on this server inside one transaction across a 2.0s statement: `now()`
# moved 0.00s while `clock_timestamp()` moved 2.01s. So every second a request spends
# inside its final transaction is invisible to the subtraction.
#
# `reconcile.scan_stranded` does not close it either: at its shipped `STRANDED_AFTER` it
# reported `stranded=0, by_state={}` for both overrun rows above — correctly, by its own
# thirty-minute contract — and it still has no caller anywhere on this branch.
#
# WHAT WOULD CLOSE IT, named and NOT done here because it is a behaviour change and this
# block is a record: a duration written by the handler from a monotonic clock it takes
# itself — a `duration_ms` column on `webhook_deliveries`, or `clock_timestamp()` in place
# of `now()` for `processed_at` (which fixes the settled row's 2.5x but still leaves
# `pending` with nothing). Either is a schema or a write-path decision and belongs to
# whoever picks up C-B, together with the question of what an overrunning request should
# ANSWER. Until one of them lands, "did this delivery blow §5.1?" is answerable from the
# record: NO.
#
# WHY NO CONSTANT IS NAMED FOR THE BUDGET ANY MORE. A `REQUEST_BUDGET_S` that nothing
# enforces is a site asserting a bound, and sites asserting this particular bound are
# what three review rounds kept finding: round 1 shipped four of them plus a green test,
# round 3 shipped six plus a green test, and both mechanisms underneath were refuted by
# measurement. The number is §5.1's and it belongs in the design and in the deferral
# file; it does not belong in a symbol that reads as enforcement.
#
# WHAT A FIX WOULD TAKE, from the two measured holes:
#   (a) SOMETHING ARMED BEFORE EVERY TRANSACTION'S FIRST STATEMENT. A fresh
#       `db.connect()` session reports `statement_timeout = '0'`, which is Postgres for
#       no bound at all, and the statement that installs the ceiling is itself sent
#       under that.
#
#       🔴 AND THIS SAID "THAT ONE STATEMENT", WHICH UNDERSTATED THE HOLE BY 4x. It is
#       FOUR of the ten statements of an accept path, not one: positions 1, 3, 5 and 10,
#       which are exactly the four `SET LOCAL` ceiling-installers. `LOCAL` is
#       transaction-scoped, so every commit returns the session to `statement_timeout =
#       0` — and the next statement sent after a commit is the installer itself, sent
#       under the 0 it is about to replace. The mechanism was already written down twice
#       in the same commit that got the count wrong (`_apply_statement_ceiling`'s
#       docstring, and
#       `test_webhook.py::test_the_statement_ceiling_is_applied_ONCE_PER_TRANSACTION_and_not_before_every_statement`,
#       which counts those four); the conclusion was not drawn. So the per-statement
#       ceiling — the ONLY bound this module retains — covers 6 of 10 statements and not
#       9 of 10.
#
#       MEASURED TWICE, INDEPENDENTLY, against a real PostgreSQL 16 through the ASGI app
#       over the production opener with nothing monkeypatched. (1) READ: the session's
#       live `SHOW statement_timeout` immediately before each statement the handler
#       sends — `0, 5s, 0, 5s, 0, 5s, 5s, 5s, 5s, 0`. (2) FUNCTIONAL, which asks
#       Postgres what it will actually DO rather than what a setting says: a
#       `SELECT pg_sleep(7)` sent on the same session before statement k, 7s being past
#       the shipped 5000ms ceiling — it RETURNED after 7.01s at k = 1, 3, 5 and 10 and
#       was CANCELLED at 5.00-5.01s at every other k. Both measurements name the same
#       four positions. The same 4-of-10 holds at `a08479f`, so round 3's "one
#       statement" was wrong about round 3's own code too.
#
#       NOT COSMETIC. A 12s server-side stall (`pg_sleep`, exactly the time the ceiling
#       CAN see) placed in the unbounded window before statement 5 answered
#       202/`pending` at 12.04s and 12.04s, and before statement 3 at 12.06s — 1.20x and
#       1.21x §5.1 — with the 5000ms ceiling never firing.
#
#       `psycopg.connect(options="-c statement_timeout=...")` in `db.connect` closes all
#       four, because a connection-level default is not thrown away by a commit. So the
#       named fix survives the correction; the SIZE of what it closes does not.
#   (b) SOMETHING THAT SURVIVES A CANCEL LANDING ON AN IDLE BACKEND. Postgres DISCARDS a
#       cancel request sent to a backend that is not running a statement, so a one-shot
#       timer that fires between two statements is spent for the rest of the request.
#       Measured at a 10s budget with the same total slowness moved BETWEEN statements
#       rather than inside them: 19.68s and 19.67s (1.97x), with four statements sent
#       after the budget was already gone. Out-of-statement time on a real accept path
#       with NOTHING injected is 29-37% of the request and 49-55% with four deliveries in
#       flight, so the window is not hypothetical. This needs a re-arming watchdog.
#   (c) A TEST THAT CAN FAIL FOR THE RIGHT REASON. Both doubles the last attempt shipped
#       injected their delay as `pg_sleep`, which is exactly the time a cancel and
#       `statement_timeout` CAN see; the distribution that breaks the bound is a Python
#       sleep between two statements, and a slow FIRST statement. Neither was expressible
#       in either double, which is why both tests were green while the claim was false.
# --------------------------------------------------------------------------------

#: What "the database did not answer" looks like from the driver, and the list is SHORT
#: on purpose — everything outside it is a bug in this module and must reach the caller
#: as a 500 rather than being dressed as a timeout.
#:
#: `psycopg.OperationalError` is the availability family (`QueryCanceled`, which is what
#: `statement_timeout` raises, is one of its subclasses) and `psycopg.InterfaceError` is
#: a connection object that is already unusable. `ProgrammingError` (a wrong column),
#: `IntegrityError` (an unexpected constraint) and `InternalError`
#: (`InFailedSqlTransaction`) are deliberately NOT here: each is our own SQL being wrong,
#: and answering 503 to it points the operator at their database.
_UNAVAILABLE = (psycopg.OperationalError, psycopg.InterfaceError)


class _Superseded(Exception):
    """Another pass over this delivery decided it while this one was still working.

    🔴 THE RECOVERY RE-ENTRY CREATED THIS, AND WITHOUT IT THE RE-ENTRY LOSES DELIVERIES
    THE WAY THE BUG IT FIXED DID. Step 1 re-enters §5.1 whenever the row reads
    `received`, and that is what BOTH passes see when one delivery arrives twice — which
    is §5.1's own named recovery, Redeliver clicked twice or clicked while the request
    GitHub already timed out at ten seconds is still running. With unconditional writes
    the LAST pass to commit won: measured against a real PostgreSQL 16, pass B settled
    `duplicate` over pass A's `pending` (its step-7 insert conflicting with A's own
    `reviews` row), `claim_next` then handed out nothing, and `duplicate` is a decision
    so `reconcile.scan_stranded` is blind to it. On the mention path, where no `reviews`
    row is written at all, a delivery a worker had already released `done` went back to
    `pending` and was claimed a SECOND time.

    NOT ONE OF `_UNAVAILABLE` AND NEVER SEEN BY A CALLER: `handle` catches it, rolls the
    transaction back and answers `replay` — the same answer step 1 gives a row that was
    already decided, reached one step later because the decision landed under us.
    """


#: TWO `logging` call sites in this module, and each exists for a fact the TABLE does not
#: durably carry. Every other reason a delivery ends up where it does lives in
#: `webhook_deliveries.state`, which is the record that outlives the process — a log line
#: is not a governance record, and these two are exceptions only because the record they
#: would otherwise go in is exactly what is missing:
#:
#:   * `_run`'s `except _UNAVAILABLE` — the database itself could not be written to.
#:   * `_record_body_mismatch` — a redelivery under a live delivery id carried different
#:     bytes. That went in `last_error`, and `_settle`/`_queue` now clear that column on
#:     a later success, so the row stops carrying it. See that function's docstring.
#:
#: 🔴 THIS SAID "ONE CALL SITE" AND WAS A COUNT WRITTEN IN PROSE, which is the shape this
#: file has already been wrong about three times over the statement count. It is kept as
#: an enumeration rather than a number so that the next call site has to be named here to
#: make the sentence true, and `grep -n 'logger\.' src/diffox/service/webhook.py` is
#: the check.
logger = logging.getLogger(__name__)


def _unavailable_state(exc: BaseException) -> str:
    """Which of the two availability failures this is.

    `QueryCanceled` is what `SET LOCAL statement_timeout` produces, so it is the bound
    binding rather than the database being gone; the connect timing out, the server
    refusing the socket and a dead connection are all the other thing. Two answers and
    never one, because "too slow" and "not there" send an operator to two different
    places.

    THE ONLY BOUND THAT PRODUCES `db_timeout` IS THE PER-STATEMENT ONE. There is no
    request-level bound to produce it — see the §5.1 UNMET block at the top of this
    module — so a request that overran ten seconds and finished answers 202, and GitHub
    has already counted it failed.
    """
    if isinstance(exc, psycopg.errors.QueryCanceled):
        return STATE_DB_TIMEOUT
    return STATE_DB_UNAVAILABLE


@dataclass(frozen=True)
class Decision:
    """What the handler decided, and what it will answer.

    Two fields and no message: the response body carries the state so a delivery is
    legible from GitHub's own delivery log, and every other reason lives in the row.
    """

    http_status: int
    state: str






@dataclass(frozen=True)
class _Route:
    """What this delivery is for.

    `queue` says the delivery row stays claimable; `review` is the row the UNIQUE has to
    refuse before anything is queued. A mention and a verdict both queue with no review
    key, because neither carries a head SHA — the payload of an `issue_comment` simply
    does not have one, and this handler may not ask GitHub for it.

    `kind` IS WHAT MAKES THE QUEUED ROW LEGIBLE, AND IT IS A COLUMN — written by `_queue`
    in the same statement as `pending`, so "there is work" and "this is the work" are one
    fact.

    🔴 IT WAS NOT, AND THE ARGUMENT FOR THAT WAS FALSE IN ITS FIRST CLAUSE. This
    paragraph read: "it is not a column … the kind is instead RECOMPUTED by whoever
    claims the row: `route_of` is a pure function of the stored body and the event, both
    of which `webhook_deliveries` already holds, so the worker asks the same question of
    the same bytes and cannot get a different answer." `route_of` takes a THIRD input —
    `our_mention`, the App's handle — which the front door reads from `mount_webhook`'s
    `identity` resolver, per delivery, and stores
    in no column, so the same row answers `mention` to a caller holding the handle and
    `verdict`, or "no work at all", to one without it. Both directions spend: a review
    request that vanishes behind a `done` row, or a full review the front door never
    authorised and no daily cap counted.

    The bootstrap objection to a column was real and is not a reason to keep a false
    claim: `CREATE TABLE IF NOT EXISTS` applies nothing to a table that already exists,
    so this column reaches only databases created from `schema.sql` forward — which is
    all of them, because §4 has not registered the App and no deployment holds this table
    yet. That is a fact with a date on it, and it is written beside the column.
    """

    queue: bool
    kind: Optional[str] = None
    review: Optional[_ReviewKey] = None
    #: What a delivery that queues nothing settles as: `no_trigger` unless the route
    #: names another. `outsider` is the one that does.
    state: str = STATE_NO_TRIGGER


_NO_TRIGGER = _Route(queue=False)
_OUTSIDER = _Route(queue=False, state=STATE_OUTSIDER)
#: A retarget: work, and no review key — it files no `reviews` row (`KIND_BASE_CHANGED`).
_BASE_CHANGED = _Route(queue=True, kind=KIND_BASE_CHANGED)

#: THE KINDS THE DAILY CAP DOES NOT REFUSE, because none is review work. The retired publish
#: command is answered with one line; the resolve command closes the App's own threads and answers
#: with one line; a base change puts one status on a head that already has a review; a thread a person
#: resolved or opened again redraws the summary from what the page carries (`KIND_REDRAW`). None clones,
#: pays a model or files a `reviews` row, so there is no spend for the cap to bound — and a refusal
#: would queue a `capped_notice`, telling the pull request about a review nobody asked for. The key
#: hold at step 4b reads the same tuple, for the same reason: no key is spent. A MENTION IS NOT HERE:
#: it writes no `reviews` row either, which is exactly why the cap is the only thing bounding it
#: (step 5 of `_decide`).
_NOT_REVIEW_WORK = (KIND_PUBLISH, KIND_RESOLVE, KIND_BASE_CHANGED, KIND_REDRAW)


def _apply_statement_ceiling(conn: Any) -> None:
    """`SET LOCAL statement_timeout`, re-applied after every commit.

    `LOCAL` is transaction-scoped, so a commit throws it away — which is why this is a
    function called after every one rather than a line at the top. The value is read at
    call time and not captured, so a test can lower it and see the bound actually bind
    instead of asserting that a setting is spelled correctly.

    🔴 IT WAS CALLED `_apply_budget` AND IT APPLIES NO BUDGET. The name outlived a
    deadline object that lowered this ceiling towards §5.1's ten seconds, and a name that
    says "budget" is the cheapest possible site for the claim this module has now
    withdrawn three times. What it installs is a CEILING on one statement, per
    transaction, and nothing else — the §5.1 block at the top of this module is the
    record of what that does not cover.

    The interval is formatted rather than parameterised because `SET` takes no
    parameters in Postgres; the value is an int from this module and never from a
    request, so there is nothing here for a caller to inject.
    """
    conn.execute(f"SET LOCAL statement_timeout = {int(STATEMENT_TIMEOUT_MS)}")


def _commit(conn: Any) -> None:
    """Land the decision, then re-install the ceiling the commit just threw away.

    🔴 THE SECOND HALF IS A ROUND TRIP SENT AFTER THE DECISION IS DURABLE, AND THAT IS AN
    OPEN, MEASURED DISAGREEMENT. If the connection dies between `conn.commit()` and
    `_apply_statement_ceiling(conn)`, the write has landed and `_run` still answers 503 —
    the row says one thing and GitHub's delivery log says the other, which is this
    repository's most expensive defect class. Round 3 met this route on every request
    whose budget expired across a commit boundary; the budget is gone, so it now needs a
    driver failure in a window one round trip wide, and it still fires. MEASURED against
    a real PostgreSQL 16 by terminating the handler's own backend from a second
    connection the instant each commit returned:

        killed after commit 1  ->  503/db_unavailable   row ('received', None)
        killed after commit 2  ->  503/db_unavailable   row ('received', None)
        killed after commit 3  ->  503/db_unavailable   row ('pending','review'),
                                   reviews=1, claim_next -> review

    The third is the sharp one: a delivery that succeeded, is queued and is claimable,
    answered as a failure GitHub will never retry.

    NOT CLOSED HERE, DELIBERATELY. Closing it means changing what the handler does —
    installing the ceiling lazily at the next statement instead of eagerly after the
    commit, or catching the failure at the call site that has just committed and
    answering with the state it wrote — and either is a behaviour change that belongs to
    whoever picks up the §5.1 request bound, alongside the question of what an
    overrunning request should answer at all. What this docstring is, is the record that
    it exists; `_run`'s `except _UNAVAILABLE` carries the log line's half of it.

    Also note the fourth call: after the LAST commit of a request this installs a ceiling
    on a transaction the request never uses, which is where statement 10 of the ten comes
    from and why the unbounded count is 4 and not 3.
    """
    conn.commit()
    _apply_statement_ceiling(conn)


def _undecided(cursor: Any) -> None:
    """Raise unless the statement just sent actually matched the row.

    THE ROWCOUNT IS THE WHOLE GUARD, and reading it is the half that is easy to leave
    out: `UPDATE ... WHERE state = 'received'` against a row another pass has already
    decided SUCCEEDS — it matches nothing, reports success, and the caller goes on
    believing it settled a delivery it did not touch. That is the same shape as
    `queue.UnknownDelivery`, one table over.
    """
    if cursor.rowcount == 0:
        raise _Superseded(
            "another pass decided this delivery while this one was working; this pass "
            "wrote nothing"
        )


#: What `last_error` says when a redelivery under a stranded guid carried other bytes.
#: NEITHER BODY IS IN IT. The column is read by an operator and by nothing else, and a
#: webhook payload names a repository, a branch and a person; a record that quotes the
#: document it is refusing to act on is a leak wearing a diagnostic.
_BODY_MISMATCH = (
    "a redelivery under this delivery id carried different bytes from the stored body; "
    "§5.1's recovery re-entry declined to act on them, because the stored bytes are "
    "what was signed and are what a worker would be handed"
)


def _record_body_mismatch(conn: Any, delivery_id: str) -> None:
    """Write down that one recovery attempt declined, and leave the row where it is.

    NOT GUARDED AND THE ROWCOUNT IS NOT READ, unlike `_settle`: this writes no `state`,
    so there is no decision here for a concurrent pass to lose. If the row has been
    decided under us the UPDATE matches nothing and the answer is `replay` either way —
    which is what the caller returns next.

    🔴 AND `last_error` IS NO LONGER A DURABLE RECORD OF THIS EVENT, WHICH IS WHY THERE
    IS A LOG LINE HERE. `_settle` and `_queue` write `last_error = NULL` in the same
    statement as the state, on the argument that "what was decided" and "the account of
    why an earlier attempt did not" are one fact. That argument holds for a decline this
    delivery superseded — and it does NOT hold for this one, because what this column is
    carrying is not a fact about THIS delivery at all: it is the fact that SOMEBODY ELSE
    pushed a different document under a live `X-GitHub-Delivery`, which the delivery's own
    later success does not supersede in the slightest. MEASURED end to end against a real
    PostgreSQL 16: a `received` row declines different bytes and carries the text; the
    ORIGINAL bytes then recover it to `pending`/`review`/claimable with `last_error =
    None`; `SELECT count(*) FROM webhook_deliveries WHERE last_error IS NOT NULL` is then
    0, and no log line was emitted at any point in the sequence. The exact substitution
    this function exists to refuse left the tree without a trace.

    THE CLAUSE IS KEPT AND THE EVENT IS LOGGED, which is the half of the choice that
    changes no behaviour: scoping the `NULL` would change what three statements write, and
    the column would still be overwritten by the next decline under the same guid. A log
    line is a weaker record than a row — it dies with the process, which is `last_error`'s
    own docstring's objection to one — but a weak record of a real event beats a strong
    record of nothing, and the alternative on offer was silence.

    THE BODIES ARE NOT IN IT, for `_BODY_MISMATCH`'s reason one constant up: a webhook
    payload names a repository, a branch and a person, and a log line that quotes the
    document it is refusing is a leak wearing a diagnostic. The delivery id is the whole
    of what a reader needs to find the stored row.
    """
    conn.execute(
        "UPDATE webhook_deliveries SET last_error = %s "
        "WHERE delivery_id = %s AND state = %s",
        (_BODY_MISMATCH, delivery_id, STATE_RECEIVED),
    )
    _commit(conn)
    logger.warning(
        "webhook delivery %s: a redelivery under this live delivery id carried "
        "DIFFERENT bytes from the stored body; the recovery re-entry declined them and "
        "the row is left where it was. This log line is the only record that survives a "
        "later successful recovery of this delivery, which clears last_error.",
        delivery_id,
    )



def _describe_refusal(status: "str | None", *, installation_id: int,
                      account: "str | None") -> str:
    """The journal line for a delivery the gate refused. Three facts, three sentences.

    🔴 THEY ALL SETTLED AS `not_allowed` AND SAID NOTHING. A delivery is refused when the
    installation is `pending` — somebody new arrived and nobody has approved them — when
    it is `blocked`, which is a decision we already made, and when there is no row at all,
    which is a fact about OUR record rather than about a customer. An operator scanning
    for "who is waiting" had to read a table on a hunch to tell them apart.

    WHY IT MATTERS MORE THAN IT LOOKS. The gate itself is right: it protects the budget,
    and `diffox-installations` exists so an operator can move a row without composing SQL
    against production. But it is a PULL, and nobody pulls on a hunch — so a stranger who
    installs the App opens a pull request, watches nothing happen, and leaves. This
    product's measured binding constraint is that it has ONE installation; this is the
    path a second one arrives through.

    A LOGIN IS NEVER INVENTED. A delivery can arrive before one is recorded, and an
    operator reading a name that was made up here would go looking for an account that
    does not answer to it.
    """
    who = f"installation {installation_id}"
    if account:
        who += f" ({account})"
    if status is None:
        return (f"diffox: {who} sent a delivery and this service has no row for it — "
                f"nothing was reviewed")
    if status == "pending":
        # 🔴 THE COMMAND IS THE REAL ONE AND THE STATUS IS THE CONSTANT. A first draft
        # printed `--allow`, which `admin.py` does not have — an operator would have
        # pasted a command that fails, from a line written to help them. The status word
        # is `ALLOWED_STATUS` rather than a literal for the reason §4.4 records: an
        # operator once typed `active`, the column took it, and a customer on the
        # allowlist got `not_allowed` on every delivery.
        return (f"diffox: {who} is WAITING at the gate; nothing will be reviewed until "
                f"`diffox-installations --set {installation_id} {ALLOWED_STATUS}`")
    return f"diffox: {who} is {status}; the delivery was refused as decided"


def _moment(value: Any) -> Optional[dt.datetime]:
    """GitHub's ISO 8601 (`2026-09-03T08:41:36Z`) as an aware datetime; `None` for
    anything else, and never a guess."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=dt.timezone.utc)


def _record_merge(conn: Any, delivery_id: str, payload: dict) -> "Decision":
    """`pull_request.closed`: stamp `merged_at` and `closed_at` on every review of that
    pull request, and settle the delivery as `merge_recorded`.

    THE FRONT DOOR DOES THIS AND NOT A WORKER, for `_record_installation`'s reason: the
    whole operation is one UPDATE against a connection already open in a transaction
    that is going to commit, and it costs no token, no clone and no model.

    WHAT IT BUYS is in `metrics.totals`: time to merge, and the count of reviews that
    finished AFTER the merge — whether a review was fast enough to matter.

    THE TIMESTAMPS ARE GITHUB'S, read from the payload. The review row's own
    `created_at` is this service's clock, so a gap between the two is exact only to the
    drift between the clocks — minutes are honest, seconds are not. A `merged: true`
    whose `merged_at` cannot be read is stamped with the close, which is GitHub's clock
    too, and said on stderr; a close with no readable time is stamped with this
    delivery's arrival, a measurement of ours rather than an invention.
    """
    target = target_of("pull_request", payload)
    if target is None:
        _settle(conn, delivery_id, STATE_NO_TRIGGER)
        return Decision(202, STATE_NO_TRIGGER)
    merged = _field(payload, "pull_request", "merged") is True
    closed_at = _moment(_field(payload, "pull_request", "closed_at"))
    if closed_at is None:
        closed_at = dt.datetime.now(dt.timezone.utc)
    merged_at = None
    if merged:
        merged_at = _moment(_field(payload, "pull_request", "merged_at"))
        if merged_at is None:
            merged_at = closed_at
            print(f"diffox: {target.repo}#{target.pr} was merged and the delivery carried "
                  "no readable merged_at; stamped with the close", file=sys.stderr)
    reached = records.record_merge(conn, target.installation_id, target.repo, target.pr,
                                   merged_at=merged_at, closed_at=closed_at)
    if reached == 0:
        _settle(conn, delivery_id, STATE_NO_TRIGGER)
        return Decision(202, STATE_NO_TRIGGER)
    if merged and _merge_check_wanted(conn, target):
        # STAMPED FIRST, QUEUED SECOND: the timestamps are on the rows whether or not a
        # worker ever reads a file. The worker's half is `handler._check_merge`.
        _queue(conn, delivery_id, KIND_MERGE, target.installation_id)
        print(f"diffox: {target.repo}#{target.pr} merged; {reached} review row(s) stamped "
              "and the findings queued for the merge check", file=sys.stderr)
        return Decision(202, STATE_PENDING)
    _settle(conn, delivery_id, STATE_MERGE_RECORDED)
    print(f"diffox: {target.repo}#{target.pr} "
          f"{'merged' if merged else 'closed without merging'}; {reached} review row(s) "
          "stamped", file=sys.stderr)
    return Decision(202, STATE_MERGE_RECORDED)


#: WHO THE REPO DIARY RECORDS FOR: an admitted installation, and one still waiting for
#: admission (open sign-up) — the live rows of a pending account are kept so its history is
#: whole on the day it is admitted, while its backfill starts only then (spec §5.4). A blocked
#: installation is owed nothing and an unknown one has no row to ask.
_DIARY_RECORDS_FOR = (ALLOWED_STATUS, "pending")


def _installation_status(conn: Any, installation_id: int) -> Optional[str]:
    """The installation's `status`, or `None` for an installation with no row. THE ONE READER
    of that column at the front door (the allowlist, the merge check and the diary ask it)."""
    row = conn.execute("SELECT status FROM installations WHERE installation_id = %s",
                       (installation_id,)).fetchone()
    return None if row is None else row[0]


def _diary_records_for(conn: Any, installation_id: int) -> bool:
    return _installation_status(conn, installation_id) in _DIARY_RECORDS_FOR


def _queue_diary_merge(conn: Any, payload: dict, body: bytes, action: Any) -> bool:
    """A merged pull request becomes a diary job, beside the merge stamp `_record_merge` writes.

    ONLY `merged: true` (a close without a merge is no change to a history), only for an
    installation the diary records for, and only for a payload that names its repository by
    id — the job's id is built from it. EVERY MERGED BASE IS QUEUED: whether the base is a
    branch the diary tracks is the worker's question, asked against a branch derivation
    this door could only read stale (spec §4.1 re-derives daily), and a stale answer here
    would drop a merge for good while a wrong yes at the worker costs one skipped job.

    THE ROW KEEPS EVENT `pull_request` AND THE DELIVERY'S OWN BYTES: the worker reads the pull
    request from them. That alone would take the pull request's advisory lock in
    `queue.claim_next` and make a mention or a review of the same pull request wait behind a
    history job, so the claim does not take that lock for a diary kind (see there).
    DOES NOT COMMIT: `_record_merge` settles or queues next, and that commits. Answers whether
    a row was written.
    """
    if _field(payload, "pull_request", "merged") is not True:
        return False
    target = target_of("pull_request", payload)
    if target is None or target.repository_id is None:
        return False
    if not _diary_records_for(conn, target.installation_id):
        return False
    return records.queue_diary_job(
        conn, diary_pr_id(target.installation_id, target.repository_id, target.pr),
        event="pull_request", action=action if isinstance(action, str) else None,
        kind=KIND_DIARY_PR, state=STATE_PENDING, body=body,
        installation_id=target.installation_id)


def _record_push(conn: Any, delivery_id: str, payload: dict, *,
                 scans_repo: Any = lambda repo: False) -> Optional["Decision"]:
    """Step 3d: queue the push the diary needs, settle the one it does not, or answer `None`.

    `None` IS "NOT MINE": a push whose identity cannot be read, or whose installation the
    diary does not record for, falls through to the allowlist, which settles it exactly as
    before this step existed. What is answered here is decided:

    * a TAG, pushed or deleted, is queued — checked before `deleted`, because a deleted tag
      has to reach the worker that forgets it. Which tags matter is the worker's question
      (it knows the tracked branches);
    * a deleted BRANCH is `no_trigger`: nothing was added to any history;
    * any other branch is queued when the repository has no stored branches yet (nothing to
      judge it by: the worker derives them) or when it is the diary or the default branch
      (`diary.tracked`, the one rule). The payload's own default branch wins over the stored
      one, which is up to a day old. A feature branch arrives through its pull request.

    A DELETED PUSH CARRIES NO HEAD (`PushTarget.head_sha` is `None`), so no job is keyed on it
    here: the row is keyed by this delivery.
    """
    pushed = push_of(payload)
    if pushed is None or not _diary_records_for(conn, pushed.installation_id):
        return None
    # THE CONSOLE'S SECURITY CHECK OF A NEW DEFAULT-BRANCH HEAD, beside whatever the diary decides below: a scan is its
    # own job (`scan_store.queue_scan`, at most one waiting per repository), for an ALLOWED installation only (a pending
    # one records the diary and gets no report until it is admitted) and a repository the switch names.
    if (pushed.tag is None and not pushed.deleted and pushed.branch is not None and pushed.default_branch
            and pushed.branch == pushed.default_branch and scans_repo(pushed.repo)
            and scan_store.allowed(conn, pushed.installation_id)):
        scan_store.queue_scan(conn, installation_id=pushed.installation_id, repository_id=pushed.repository_id,
                              repo=pushed.repo)
    if pushed.tag is not None:
        _queue(conn, delivery_id, KIND_DIARY_PUSH, pushed.installation_id)
        return Decision(202, STATE_PENDING)
    if pushed.deleted or pushed.branch is None:
        _settle(conn, delivery_id, STATE_NO_TRIGGER)
        return Decision(202, STATE_NO_TRIGGER)
    stored = diary_store.stored_branches(conn, pushed.repository_id)
    if stored is None or diary.tracked(
            pushed.branch, diary=stored.diary, default=pushed.default_branch or stored.default):
        _queue(conn, delivery_id, KIND_DIARY_PUSH, pushed.installation_id)
        return Decision(202, STATE_PENDING)
    _settle(conn, delivery_id, STATE_NO_TRIGGER)
    return Decision(202, STATE_NO_TRIGGER)


def _merge_check_wanted(conn: Any, target: Any) -> bool:
    """Whether a worker should read this pull request's files: only for an ALLOWED
    installation — a read on a stranger's behalf is still spend, and 3c runs before the
    allowlist — and only when a finding is waiting to be judged."""
    if _installation_status(conn, target.installation_id) != ALLOWED_STATUS:
        return False
    return conn.execute(
        "SELECT 1 FROM findings f JOIN reviews r ON r.review_id = f.review_id "
        "WHERE r.installation_id = %s AND r.repo = %s AND r.pr = %s "
        "AND f.file IS NOT NULL AND f.line IS NOT NULL AND f.at_merge IS NULL LIMIT 1",
        (target.installation_id, target.repo, target.pr)).fetchone() is not None


def _queue_diary_start_for_added(conn: Any, delivery_id: str, installation_id: int,
                                 payload: dict) -> None:
    """`installation_repositories.added`: queue the start of exactly the repositories it names.

    The ids are read as `int` and not `bool` (`"id": true` would be repository 1). An EMPTY
    list names nothing and queues nothing. A list that cannot be read as ids — absent, not a
    list, an entry without an integer `id` — is not read as "nothing added": the start is
    queued for every repository the installation reaches (`everything=True`, uncapped), the
    superset that cannot lose a repository, and the fallback is said on stderr so it is not silent.
    """
    added = _field(payload, "repositories_added")
    ids = None
    if isinstance(added, list):
        found = [_field(entry, "id") for entry in added]
        if all(type(one) is int for one in found):
            if not found:
                return
            ids = found
    if ids is None:
        print(f"diffox: installation {installation_id} added repositories the delivery does "
              "not list readably; the diary starts all of them", file=sys.stderr)
    records.queue_diary_start(conn, installation_id, repository_ids=ids, key=delivery_id, everything=ids is None)


def _record_installation(
    conn: Any, delivery_id: str, payload: dict, action: Any, *, open_signup: bool, scans_on: bool = False
) -> "Decision":
    """§4.2's fourth row: apply an installation lifecycle event to `installations`.

    THE FRONT DOOR DOES THIS AND NOT A WORKER, for the same reason it writes the delivery
    body itself: the whole operation is one UPSERT against a connection that is already
    open inside a transaction that is already going to commit. Queuing it would buy a
    second failure mode and no isolation.

    `remember_installation` NEVER WRITES `status`, which is what makes this safe to reach
    before the allowlist: a new row takes the column's `pending` default and a returning
    one keeps whatever it had, so a BLOCKED account cannot clear itself by reinstalling.
    That property lives in `records.remember_installation` and is tested there; this
    function depends on it rather than restating it.

    AN INSTALLATION WE CANNOT NAME IS `unknown_installation` AND NOT A FAILURE. The two
    fields this needs are the id and the account login — `account_login` is NOT NULL, and
    an installation with no name is one an operator could not act on even if it were
    stored. Recorded, 202, and nothing runs: the body is in the table either way.
    """
    installation_id = _field(payload, "installation", "id")
    # `type(...) is not int` AND NOT `isinstance`, because `bool` is a subclass of `int`
    # in Python: a payload carrying `"id": true` would otherwise be read as installation
    # number 1 and write a row against somebody else's account.
    if type(installation_id) is not int:
        _settle(conn, delivery_id, STATE_UNKNOWN_INSTALLATION)
        return Decision(202, STATE_UNKNOWN_INSTALLATION)

    if action in INSTALLATION_ENDED:
        # 🔴 THE RETURN VALUE IS THE RECORD. `forget_installation` answers whether a row
        # was there to mark, and for an installation we never saw the answer is False —
        # nothing changed. Settling `installation_recorded` on that would put a durable
        # claim in the delivery row that an installation record was applied while
        # `installations` holds none, which is precisely the defect class CLAUDE.md calls
        # the most expensive in this repository. `no_trigger` is the honest word for it:
        # recorded, and nothing to do.
        if not forget_installation(conn, installation_id):
            _settle(conn, delivery_id, STATE_NO_TRIGGER)
            return Decision(202, STATE_NO_TRIGGER)
    else:
        login = _field(payload, "installation", "account", "login")
        if not isinstance(login, str) or not login:
            _settle(conn, delivery_id, STATE_UNKNOWN_INSTALLATION)
            return Decision(202, STATE_UNKNOWN_INSTALLATION)
        account_id = _field(payload, "installation", "account", "id")
        # WHO CLICKED INSTALL. `sender` is the human; `installation.account` may be an
        # organisation they created a minute ago. The automatic gate looks the human up
        # (`handler._admit`), and the signup credit was keyed on them while there was one,
        # so the front door writes them down here, the one place the payload is in hand.
        # The id is read with the same `type(...) is`
        # discipline as the ids above and the login the way `account.login` is, and both
        # are absent rather than guessed when the payload omits or mistypes them.
        sender_id = _field(payload, "sender", "id")
        sender_login = _field(payload, "sender", "login")
        status = remember_installation(
            conn,
            installation_id,
            account_login=login,
            account_id=account_id if type(account_id) is int else None,
            sender_id=sender_id if type(sender_id) is int else None,
            sender_login=sender_login if isinstance(sender_login, str) and sender_login
            else None,
        )
        # THE INSTALLER'S CONSOLE READS ITS ACCOUNTS AGAIN (`api_store.ask_accounts_again`): GitHub sends them from here to
        # the new account's home, and the list their sign-in keeps was read before the account existed. Before `_settle`,
        # which commits.
        if action in INSTALLATION_GAINED and type(sender_id) is int:
            api_store.ask_accounts_again(conn, sender_id)
        # THE DIARY'S START, for an installation that is ALLOWED now and nobody else: a
        # pending one records live rows but starts no backfill until it is admitted, and a
        # blocked one gets nothing (spec §5.4). `created` starts the whole account and
        # `added` only the repositories this delivery names, keyed by the delivery so two
        # additions are two jobs. Queued, not run: a start reads GitHub, and this door does not.
        # Before `_settle`, which commits.
        if status == ALLOWED_STATUS and action in ("created", "added"):
            if action == "created":
                records.queue_diary_start(conn, installation_id)
            else:
                _queue_diary_start_for_added(conn, delivery_id, installation_id, payload)
            # THE FIRST SECURITY REPORT (build plan part 2), for the same allowed installations and the same moment: one
            # start job per delivery, which lists the repositories itself and asks the switch per repository. `added`
            # names its repositories; one the delivery does not list readably scans every repository, the superset.
            if scans_on:
                added = _field(payload, "repositories_added") if action == "added" else None
                ids = [_field(e, "id") for e in added] if isinstance(added, list) else None
                if ids is not None and not all(type(one) is int for one in ids):
                    ids = None
                if ids != []:
                    scan_store.queue_start(conn, installation_id, key=delivery_id, repository_ids=ids)
        # THE GATE, WHEN THE DOOR IS OPEN — and only for a row that is still `pending`
        # AFTER `remember_installation` had its say: a blocked account carried its
        # status onto this id and is owed no second hearing, and an allowed one is
        # already in. Queued and not decided, because the decision needs GitHub and a
        # token (see `KIND_ADMIT`); the row stays `pending` until the worker answers.
        if open_signup and action == "created" and status == "pending":
            _queue(conn, delivery_id, KIND_ADMIT, installation_id)
            print(f"diffox: installation {installation_id} ({login}) is queued for "
                  "admission", file=sys.stderr)
            return Decision(202, STATE_PENDING)

    _settle(conn, delivery_id, STATE_INSTALLATION_RECORDED)
    return Decision(202, STATE_INSTALLATION_RECORDED)


def _settle(conn: Any, delivery_id: str, state: str) -> None:
    """Close the delivery: it has been decided and no worker should claim it.

    `last_error = NULL` IN THE SAME STATEMENT AS THE STATE, for `kind`'s reason one
    function down: "what was decided" and "the account of why an earlier attempt did not"
    are two halves of one fact, and a row that carries both is a row that disagrees with
    itself. Measured before this clause existed: a `received` row that declined a
    different-bytes redelivery through `_record_body_mismatch` and was then recovered by
    the ORIGINAL bytes ended up `pending`/`review`/claimable and still carrying the
    decline text, which nothing ever cleared — so an operator reading a `done` row went
    looking for a decline that had been superseded minutes earlier.

    🔴 THE ARGUMENT HOLDS FOR WHAT THIS DELIVERY SUPERSEDES AND NOT FOR EVERYTHING THE
    COLUMN CAN HOLD. One thing `_record_body_mismatch` writes there is not a fact about
    this delivery's own earlier attempt at all — it is the fact that a DIFFERENT document
    arrived under a live delivery id — and this delivery later succeeding supersedes none
    of it. The clause is kept anyway and that event is logged instead; the reasoning, the
    measurement and the cost of the alternative are in `_record_body_mismatch`.

    `AND state = %s` IS A COMPARE-AND-SET AND `_Superseded` EXPLAINS WHY. `received` is
    the state every write of steps 2-8 is valid under — a pass changes it exactly once,
    here or in `_queue` — so a row that no longer reads `received` is one a concurrent
    pass has decided, and this pass may not write over it.
    """
    _undecided(
        conn.execute(
            "UPDATE webhook_deliveries "
            "SET state = %s, processed_at = now(), last_error = NULL "
            "WHERE delivery_id = %s AND state = %s",
            (state, delivery_id, STATE_RECEIVED),
        )
    )
    _commit(conn)


def _queue(conn: Any, delivery_id: str, kind: Optional[str],
           installation_id: Optional[int]) -> None:
    """Open the delivery: every check has passed and a worker may now claim it.

    `_settle`'s opposite, and the ONLY place this module ever writes `pending`. Between
    the two, a row that is neither is a delivery the front door has not finished with —
    which is what makes `queue.claim_next`'s one-column predicate a decided fact rather
    than a race (see `STATE_RECEIVED`).

    `kind` AND `last_error = NULL` ARE WRITTEN IN THE SAME STATEMENT AS `pending`, so
    "there is work here", "this is what the work is" and "no earlier attempt is still
    being explained" are one fact and cannot disagree. `_settle` carries the measurement
    behind the third of those, and the 🔴 on its scope: the one thing the column can hold
    that this delivery's success does NOT supersede is a different-bytes redelivery, which
    `_record_body_mismatch` therefore also logs. It is the front door's
    answer and the worker's only source of it — see `_Route.kind` for why the worker is
    not allowed to recompute it.

    `processed_at` IS LEFT NULL HERE: a row the front door queues has been work since it
    arrived, and `reconcile.IN_QUEUE_SINCE` reads that NULL as `received_at`. On an unfinished
    row the column means "back in the queue since" — the two writers that put a delivery back
    (`queue.requeue`, `records.release_waiting`) stamp it with the moment they did — and
    settling the row overwrites it with the moment it came to rest.
    """
    _undecided(
        conn.execute(
            # `installation_id` IS WRITTEN IN THE SAME STATEMENT AS `pending`, on the
            # argument the paragraph above makes for `kind`: "there is work here" and "who
            # it belongs to" are one fact and must not be able to disagree. The worker's
            # fairness lock reads this column instead of parsing `body` a second time.
            "UPDATE webhook_deliveries SET state = %s, kind = %s, last_error = NULL, "
            "installation_id = %s WHERE delivery_id = %s AND state = %s",
            (STATE_PENDING, kind, installation_id, delivery_id, STATE_RECEIVED),
        )
    )
    _commit(conn)


#: Who may spend a repository's owner's money by asking for a review again.
#:
#: 🔴 THE ROUTE USED TO ASK WHAT THE COMMENT SAID AND NEVER WHO SAID IT. On a customer's
#: PUBLIC repository that is every GitHub account: a drive-by comments the handle on fifty
#: pull requests, each queues a paid review, each SKIPS the per-pull-request auto-pause
#: because a mention is an explicit request, and the only ceiling is one deployment-wide
#: integer. Ours is `daily_review_cap` reviews a day; theirs is worse — once an outsider
#: has spent it, the customer's own pushes meet the cap and get "the day's cap is spent"
#: instead of a review. A stranger can deny a paying tenant the product.
#:
#: EVERYONE STILL GETS AUTOMATIC REVIEW. A pull request opened by an outside contributor
#: fires on the `pull_request` event and is reviewed like any other. What needs to be
#: INSIDE is asking for it AGAIN — the manual, unpaused, repeatable path.
#:
#: 🔑 THIS IS NOT WRITE ACCESS AND MUST NOT BE CALLED THAT. `author_association` carries
#: no permission at all: `MEMBER` is membership of the owning organization at whatever the
#: org's base permission happens to be — `read` included — and `COLLABORATOR` is anybody
#: invited to the repository, `read` and `triage` collaborators among them. So what the
#: three values below actually name is the repository's TRUST BOUNDARY: its owner, a
#: member of the owning org, or somebody invited by name. That is the set, and every one
#: of them got there by an invitation or a membership somebody granted.
#:
#: ADMITTING READ-ONLY MEMBERS IS THE ACCEPTED DECISION, with its cost written down: a
#: member with base permission `read` can spend the org's daily cap and balance by typing
#: the handle. It is accepted because the alternative is worse in both directions —
#: `author_association` is all the payload carries, and the only way to ask for real
#: permission is `GET /repos/{o}/{r}/collaborators/{login}/permission`, which this App has
#: no `Administration` permission for and which can answer 403 for an installation token.
#: A gate that fails closed on a 403 stops every maintainer's mention, which is the
#: feature. The abuse this list was built for in 2026-08-31 is the DRIVE-BY, and an
#: outsider cannot reach any of these three values.
#:
#: `console.can_manage` ANSWERS A DIFFERENT QUESTION and its "members read" is not a
#: contradiction of this. That gate guards the console — changing settings, topping up
#: the balance — and asks GitHub for the org ROLE (`role == "admin"`), so a member is a
#: reader there. This one guards asking the product to do the thing it is for, inside a
#: repository somebody already installed it on and against a cap that repository's owner
#: set. Two different questions, two different bars, and neither is `author_association`
#: meaning "write".
#:
#: `CONTRIBUTOR` IS NOT ON THIS LIST and that is the judgement: it means a pull request of
#: theirs was merged once, which is not permission to spend today, and it is exactly what
#: a drive-by earns by getting one typo fixed.
_MAY_SPEND = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})


def _may_spend(payload: dict) -> bool:
    """Is the comment's author inside the repository's trust boundary?

    NOT "does the author have write access" — this said that for a week and it was never
    what the field means. `author_association` reports a RELATIONSHIP, not a permission:
    owner, org member (at any base permission), invited collaborator (`read` and `triage`
    included). The constant above carries the whole argument, including why a read-only
    member is admitted on purpose and why `console.can_manage` answers differently.

    GitHub sends `author_association` on every issue comment, so this costs no round trip.

    AN ABSENT FIELD IS A REFUSAL, never an assumption: a payload this service does not
    understand must not be the one that opens the door, and defaulting to "allowed" would
    make every future change to GitHub's payload a spending permission.
    """
    return _inside(_field(payload, "comment", "author_association"))


def _inside(association: object) -> bool:
    """Is this `author_association` one of `_MAY_SPEND`? ONE reading for both doors — the
    mention above and the fork test in `route_of`.

    🔴 `isinstance` BEFORE `in`. Both doors wrote `value in _MAY_SPEND` (and `not in`), and
    a value that is not text is not merely "not one of us": a list or a dict is
    UNHASHABLE, and membership in a frozenset raises `TypeError` for it. That turned a
    body this service does not understand into a 500 — which GitHub redelivers — where
    `_may_spend`'s docstring, directly above, says an unreadable field is a REFUSAL. It
    was reachable from a pending installation's refused delivery the day the greeting
    began asking the router, which is how it was found.
    """
    return isinstance(association, str) and association in _MAY_SPEND


def _mentions_us(payload: dict, our_mention: Optional[str]) -> bool:
    """Does this comment `@`-mention the App, §5.4's one `issue_comment` that queues work.

    FAILS CLOSED, exactly as `_is_a_comment_we_wrote` does and for the same shape of
    reason. The handle is a per-deployment fact about a GitHub App that does not exist
    yet, so it is `None` on every deployment there is today — and with it absent NOTHING
    is a mention. The two directions are not symmetric: an unconfigured service that
    recognised no mention gives up a feature nobody can use yet, while one that treated
    an unset handle as "matches" would turn every comment on every allowlisted
    repository into a review at our expense. That is the "absent key read as a value"
    class arriving where it spends money.

    WHOLE-TOKEN AND CASE-INSENSITIVE. GitHub logins are alphanumerics and hyphens, so
    `@diffox-ai` must not fire on `@diffox-ai-staging` or on `email@diffox-ai.test`; the handle
    is `re.escape`d because it comes from a deployment's configuration and a login is
    not a pattern.

    🔴 IN THE COMMENTER'S OWN WORDS (`publish._own_words`), AND QUOTING OUR SUMMARY IS WHY. Every summary
    ends with the command that buys another review (`summary._footer`), and GitHub's "Quote reply" copies it —
    as does an e-mail reply to the summary's notification — so a reader who quoted it to say "thanks, fixed"
    asked for a paid review without typing one. A block quote is somebody else's comment and a code span is a
    command being talked about; the command that buys the dearer review was already read this way, and the
    cheaper request is held to the same rule. (`test_a_quoted_mention_asks_for_nothing.py`.)
    """
    if not our_mention:
        return False
    text = _field(payload, "comment", "body")
    if not isinstance(text, str):
        return False
    text = _own_words(text)
    handle = our_mention.lstrip("@")
    if not handle:
        return False
    pattern = r"(?<![A-Za-z0-9_-])@" + re.escape(handle) + r"(?![A-Za-z0-9_-])"
    return re.search(pattern, text, re.I) is not None


def _comment_route(payload: dict, our_mention: Optional[str]) -> _Route:
    """What a comment on a pull request asks for — ONE RULE FOR BOTH DOORS, the conversation
    (`issue_comment`) and a reply under a finding (`pull_request_review_comment`).

    IT WAS WRITTEN TWICE, and the second copy recorded how that went: the two doors "landed within an
    hour of each other from different branches, which is exactly how a rule gets applied on one of
    them and not the other". A third answer joined on 2026-10-05, so the copy became the defect it
    described.

    THE ORDER IS THE WHOLE POINT, cheapest answer first. Every one of these mentions us, so a test
    that ran out of order would buy the dearer thing for a comment that asked for the cheaper:

    1. the retired publish command (`parse_command`) — answered with one line and no model at all.
       `@diffox publish all` mentions us, so a mention test that ran first would buy a REVIEW for it,
       and a comment that quotes one above its own `ultra review` satisfies the next test as well;
    2. the resolve command (`asks_to_resolve`) — the App's own open threads resolved and one line, no
       model at all. Until it was a command (2026-12-04), `@diffoxai resolve` fell to 4 and bought a
       full review;
    3. a mention that names the product (`asks_for_ultra`) — a review, with diffox ultra;
    4. any other mention — a review.

    2, 3 and 4 read the commenter's OWN WORDS only (`publish._own_words`): a comment that only quotes or shows the
    handle asks for nothing. 1 reads the whole comment, and a quoted publish command still gets the retired
    door's one line — no model, no charge; the retired command is not read more finely than that.

    ONE TRUST GATE FOR ALL FOUR (`_may_spend`): each makes this App write under its own name or
    spend, and somebody from outside the repository may do neither."""
    if not _may_spend(payload):
        return _NO_TRIGGER
    body = _field(payload, "comment", "body")
    if parse_command(body, mention=our_mention) is not None:
        return _Route(queue=True, kind=KIND_PUBLISH)
    if asks_to_resolve(body, mention=our_mention):
        return _Route(queue=True, kind=KIND_RESOLVE)
    if asks_for_ultra(body, mention=our_mention):
        return _Route(queue=True, kind=KIND_MENTION_ULTRA)
    if _mentions_us(payload, our_mention):
        return _Route(queue=True, kind=KIND_MENTION)
    return _NO_TRIGGER


def _box_route(payload: dict, our_mention: Optional[str]) -> _Route:
    """A person ticked a command box on the redrawn comment (spec 2026-11-02, R6) — the mention it stands for — or
    nothing.

    OUR COMMENT, BY OUR NAME: the edited comment is a Bot's and its login is the App's own (`<handle>[bot]`, the handle
    `our_mention` names), it is a summary (`MARKER`), and the box went from empty in `changes.body.from` to ticked in
    the new body (`page.ticked`). A Bot's edit is no ask — ours redraws the boxes empty on every round.

    THE TRUST GATE IS GITHUB'S OWN, and that is why `_may_spend` is not asked: in this payload `author_association` is
    the App's, on its own comment, and says nothing about who ticked. Who can tick a box in somebody else's comment is
    who can edit it — a person with write access to the repository — which is a narrower door than the mention's
    (`_MAY_SPEND` admits an organisation's members). An ask by box is a mention in every other way: the same kinds,
    the same gates after this one, never paused by the pull request's ceiling (`MENTION_EVENTS`)."""
    from diffox.comment import page  # noqa: PLC0415 - the comment package is a client of nothing here
    from diffox.comment.summary import MARKER  # noqa: PLC0415

    handle = (our_mention or "").strip().lstrip("@").lower()
    login = _field(payload, "comment", "user", "login")
    if (not handle or _field(payload, "comment", "user", "type") != "Bot" or not isinstance(login, str)
            or login.lower() != f"{handle}[bot]" or _field(payload, "sender", "type") == "Bot"):
        return _NO_TRIGGER
    body, before = _field(payload, "comment", "body"), _field(payload, "changes", "body", "from")
    if not isinstance(body, str) or not isinstance(before, str) or MARKER not in body:
        return _NO_TRIGGER
    asked = page.ticked(before, body)
    if asked is None:
        return _NO_TRIGGER
    return _Route(queue=True, kind=KIND_MENTION_ULTRA if asked == "ultra" else KIND_MENTION)


def _thread_route(payload: dict, action: Optional[str], our_mention: Optional[str]) -> _Route:
    """A review thread somebody resolved or opened again: a redraw of the summary when the thread is OURS and the
    somebody is a person (`KIND_REDRAW`), or nothing.

    OURS IS THE THREAD'S FIRST COMMENT, BY LOGIN, `resolving`'s rule: the App's bot user, `<handle>[bot]`, by the handle
    `our_mention` names, and a person's login cannot carry brackets. THE FIRST IS THE OLDEST: the payload lists the
    thread's comments, and the lowest id is the one that opened it, whatever order the list is in.

    A BOT'S RESOLVE QUEUES NOTHING. Ours are a round's fixed check, which that round draws, and the resolve command, which
    queues a redraw of its own (`handler._resolve_command`); another App's would buy a redraw nobody asked for.

    NO TRUST GATE (`_may_spend`): the job spends nothing and writes only our own comment, from GitHub's own answer about
    the pull request's threads, read again by the worker — GitHub decides who may resolve a thread, and this payload
    decides nothing but that a redraw is worth asking for."""
    if action not in ("resolved", "unresolved"):
        return _NO_TRIGGER
    handle = (our_mention or "").strip().lstrip("@").lower()
    comments = _field(payload, "thread", "comments")
    if not handle or not isinstance(comments, list):
        return _NO_TRIGGER
    ids = [c for c in comments if isinstance(c, dict) and type(c.get("id")) is int]
    if not ids:
        return _NO_TRIGGER
    first = min(ids, key=lambda c: c["id"])
    login = _field(first, "user", "login")
    if (_field(first, "user", "type") != "Bot" or not isinstance(login, str) or login.lower() != f"{handle}[bot]"
            or _field(payload, "sender", "type") != "User"):
        return _NO_TRIGGER
    return _Route(queue=True, kind=KIND_REDRAW)


def route_of(payload: dict, event: Optional[str], *, our_mention: Optional[str]) -> _Route:
    """Which of §4.2's rows this delivery is, read from the payload alone.

    Returns `_NO_TRIGGER` for everything unrecognised, which is the direction that
    spends nothing: an event we do not act on is recorded in full and acted on never.

    🔴 NOT PURE IN THE BYTES, AND THE THIRD ARGUMENT IS THE WHOLE OF WHY THERE IS A
    `kind` COLUMN. `our_mention` is a deployment fact about a GitHub App, not a property
    of the delivery, so two callers holding different handles get two different answers
    from one stored row. This function is therefore the FRONT DOOR'S router and nobody
    else's: it is called once, at §5.1 step 6, and what it decided is written to
    `webhook_deliveries.kind` by the promotion. A worker reads the column.

    EXPORTED UNDER A PUBLIC NAME ANYWAY, because §6's runner will want to ask the same
    question of a delivery it did not receive — a dry run, a replay from a fixture, a
    test. What the public name is NOT is a licence to re-derive the kind of a row that
    already carries one; that is two authorities on one fact, which is the shape this
    module refuses everywhere else.
    """
    action = _field(payload, "action")

    if event == "pull_request":
        # A RETARGET QUEUES WORK THAT REVIEWS NOTHING (`KIND_BASE_CHANGED`): `changes.base`, read
        # with `in`, is the whole difference between it and a title or a body edited, which queue
        # nothing. NO DRAFT, BOT OR FORK TEST, unlike the review below: any of those can carry a
        # review a mention bought, and the job spends no model — what it may touch is a status on a
        # head with a published review, which the worker finds before anything else is asked.
        if action == "edited" and isinstance(_field(payload, "changes", "base"), dict):
            return _BASE_CHANGED if target_of("pull_request", payload) is not None else _NO_TRIGGER
        if action not in TRIGGERING_PR_ACTIONS:
            # `synchronize` lands here, and so does every other action. Both are
            # RECORDED — the body is in the table — and neither runs anything.
            return _NO_TRIGGER
        # `is True` and not a truthiness test: §4.2 says "`pull_request.draft == true`
        # ise atlanır". An absent `draft` therefore reads as "not a draft", which is the
        # direction that reviews a draft by mistake rather than reviewing nothing at
        # all — and `ready_for_review` is what brings a real draft back. ONE READING OF IT
        # (`pulls.is_draft`), which a retarget's row asks too before it promises the next
        # push a review.
        if is_draft(_field(payload, "pull_request")):
            return _NO_TRIGGER
        # A DEPENDENCY BOT'S VERSION BUMP, by the login and nothing else (`is_a_dependency_bot`
        # says why a login that is not text reads as "not one of them").
        if is_a_dependency_bot(_field(payload, "pull_request", "user", "login")):
            return _NO_TRIGGER
        repo = _field(payload, "repository", "full_name")
        number = _field(payload, "pull_request", "number")
        head_sha = _field(payload, "pull_request", "head", "sha")
        if not isinstance(repo, str) or not isinstance(number, int):
            return _NO_TRIGGER
        if not isinstance(head_sha, str) or not head_sha:
            return _NO_TRIGGER
        # THE HEAD'S HOME AND THE AUTHOR'S RELATIONSHIP, BEFORE THE KEY IS BUILT. A branch
        # inside the repository was pushed by somebody who can push there; a branch in
        # another repository was pushed by anybody. For the second the same bar a mention
        # meets applies — `_MAY_SPEND`, one set for both doors — and an absent field is a
        # refusal, for `_may_spend`'s reason. `head.repo` is `null` for a deleted fork,
        # which reads as "not this repository".
        #
        # 🔴 AFTER THE TYPE CHECK ABOVE, AND NOT BEFORE IT (2026-09-14). `repo` used to be
        # read here before it was confirmed to be a string, so a payload with no
        # `repository.full_name` at all compared `head_repo != None`, found them unequal
        # whenever `head.repo` was present, and settled `outsider` for a delivery that
        # never named a repository — `no_trigger`'s own case, not a stranger's fork.
        head_repo = _field(payload, "pull_request", "head", "repo", "full_name")
        if head_repo != repo and \
                not _inside(_field(payload, "pull_request", "author_association")):
            return _OUTSIDER
        installation_id = _field(payload, "installation", "id")
        if not isinstance(installation_id, int):
            return _NO_TRIGGER
        return _Route(
            queue=True,
            kind=KIND_REVIEW,
            review=_ReviewKey(
                installation_id=installation_id, repo=repo, pr=number, head_sha=head_sha
            ),
        )

    if event == "issue_comment":
        if action not in ("created", "edited"):
            return _NO_TRIGGER
        # §4.2: "`issue_comment` issue'lar için de düşer → `payload.issue.pull_request`
        # varlığıyla ayrılır." An absent key is the whole distinction, so it is read
        # with `in` (through `_field`) and never as a value.
        if _field(payload, "issue", "pull_request") is None:
            return _NO_TRIGGER
        # AN EDIT IS A TICK OR NOTHING (`_box_route`): the redrawn comment's command boxes, and no other edit of any
        # comment asks for anything — an edited mention was never a second ask, and is not one now.
        if action == "edited":
            return _box_route(payload, our_mention)
        # §5.4: "`issue_comment` olayları `/run` görevi yaratmaz — `@vipuna` talebi
        # hariç. Bir `/fixed` cevabı bir veritabanı yazımıdır, inceleme değil."
        #
        # THREE ANSWERS AND NOT TWO, and the third is the one that had to be added.
        # An earlier draft returned "claimable" for EVERY comment on a pull request, on
        # the argument that separating a mention from a verdict needed the verdict
        # grammar and that grammar lived in a tool the service's wheel does not carry.
        # The argument was right about not retyping the grammar and wrong about the
        # conclusion: the grammar MOVED to `diffox.learn.outcome`, where both readers
        # import one definition, and the cost of not asking was that every "lgtm" on
        # every pull request in every allowlisted repository became a `pending` row a
        # worker claims and releases with nothing to do — and Task 6's scan then walks.
        #
        # A mention is asked for FIRST, so a comment that both mentions us and carries a
        # marker is a review request: the mention is the expensive intent and the verdict
        # write is recoverable from the same body either way.
        # WHICH OF OUR THREE ANSWERS A MENTION GETS, AND IN WHAT ORDER, is `_comment_route`'s — one
        # rule for this door and the one below.
        route = _comment_route(payload, our_mention)
        if route.queue:
            return route
        # A `/fp`, `/fixed` or `/wontfix` IS AN ORDINARY COMMENT NOW. The grammar left the
        # product on 2026-09-05 — it was advertised under every finding in five languages
        # and was never going to be used — so nothing here reads a marker any more. The
        # measurement side was never on this path either: an outcome collector read
        # the comment TEXT from GitHub and wrote files, and it retired
        # on 2026-09-13 — so a verdict typed now reaches no corpus at all, and the 👍/👎
        # `service/thumbs.py` reads is the signal that is kept.
        #
        # An ordinary comment. RECORDED — the body is in the table — and claimable by
        # nobody, which is the same treatment `synchronize` gets and for the same reason.
        return _NO_TRIGGER

    if event == "pull_request_review_thread":
        return _thread_route(payload, action, our_mention)

    if event == "pull_request_review_comment":
        # A REPLY IN A FINDING'S THREAD — where a customer actually stands when they
        # disagree with a finding: under it. The decision: no reply
        # grammar and no model answer; a `@`-mention there asks for a review, the worker
        # marks the comment 👀 as soon as it holds the job, and the review runs. A verdict
        # marker typed in a thread is recorded and not acted on, as it was before.
        if action != "created":
            return _NO_TRIGGER
        # THE SAME RULE AS THE CONVERSATION'S DOOR, AND NOT A SECOND COPY OF IT (`_comment_route` says
        # what the copy cost).
        return _comment_route(payload, our_mention)

    return _NO_TRIGGER


def queues_a_review(payload: dict, event: Optional[str], *, our_mention: Optional[str]) -> bool:
    """Would `route_of` queue a REVIEW for this delivery — the one question a pending installation's
    greeting (its promise) and an admission's release (`records._routes_to_a_review`) both ask.

    🔴 THE RELEASE ASKED `route_of(...).queue`, WHICH STOPPED BEING THIS QUESTION ON 2026-10-25, when
    a retarget began to queue work that reviews nothing (`KIND_BASE_CHANGED`). Read as "queues
    anything", a retarget refused while its installation waited is a candidate, and
    `release_waiting` promotes a row without writing a kind — a row with no kind is reviewed. The
    greeting asked for the kind; the two doors asked two questions of one router, which is the shape
    that let them disagree, so the question is asked here, once."""
    route = route_of(payload, event, our_mention=our_mention)
    return route.queue and route.kind == KIND_REVIEW


def _is_a_comment_we_wrote(payload: dict, our_bot_id: Optional[int]) -> bool:
    """§5.2, with the unconfigured case failing CLOSED rather than open.

    With an id, this is `verify.is_our_own_comment` and nothing else. Without one the
    guard cannot be evaluated, and the two failure directions are not symmetric:
    dropping another bot's `@`-mention costs one review, while accepting our own costs
    an unbounded loop that pays for a review on every turn and leaves its findings behind, because
    a finding is never deleted. So an unconfigured service
    drops every bot comment — and an absent id is treated as "cannot tell", never as a
    value that happens to match nobody.
    """
    if our_bot_id is not None:
        return is_our_own_comment(payload, our_bot_id)
    return _field(payload, "comment", "user", "type") == "Bot"


def _decide(
    conn: Any,
    settings: Settings,
    *,
    delivery_id: str,
    event: Optional[str],
    signature: Optional[str],
    body: bytes,
    our_bot_id: Optional[int],
    our_mention: Optional[str],
    verified: bool = False,
) -> Decision:
    """Steps 2-8: everything that decides something, over a row that reads `received`.

    `verified=True` SKIPS STEP 2 AND IS FOR `redecide` ONLY: the row already carries
    `signature_ok = true` from the pass that stored it, the signature itself is not
    stored, and the bytes decided over are the stored ones — the same bytes that were
    verified. No request path passes it.

    SPLIT OUT OF `handle` FOR ONE REASON — every write in here is a compare-and-set
    against `received`, and `_Superseded` has to be answered in exactly ONE place. A
    `try` wrapped around eight steps inside `handle` would have said the same thing and
    hidden which statements are inside it; a function boundary says it once.

    THE CALLER OWNS THE ROLLBACK, and it is not tidiness. Step 7 writes the `reviews`
    row and deliberately does NOT commit — it lands with step 8's promotion or not at
    all — so a pass that discovers at step 8 that it lost the race is holding an
    uncommitted `reviews` row. Returning normally from `handle` would hand that open
    transaction to `db.connect`, which COMMITS on a clean exit, and the losing pass would
    leave an orphan review behind while answering `replay`. `handle` rolls back first.
    """
    # ---- 2. THE SIGNATURE --------------------------------------------------------
    if not verified and not verify_signature(settings.webhook_secret, body, signature):
        _undecided(
            conn.execute(
                "UPDATE webhook_deliveries SET signature_ok = false, state = %s, "
                "processed_at = now(), last_error = NULL "
                "WHERE delivery_id = %s AND state = %s",
                (STATE_FORGED, delivery_id, STATE_RECEIVED),
            )
        )
        _commit(conn)
        # The ONE non-2XX for a real delivery, and it is not a drop: a request that
        # fails the HMAC was never GitHub's, so there is no review to lose.
        return Decision(401, STATE_FORGED)

    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError, RecursionError):
        # 🔴 `RecursionError` IS HERE BECAUSE IT WAS THE NAMED TRIGGER OF THE CRITICAL
        # THIS MODULE'S RECOVERY PATH EXISTS FOR, AND IT WAS THE ONE CASE THE RECOVERY
        # COULD NOT ANSWER. `json.loads` raises it — not a `ValueError` — on a body
        # nested past the interpreter's limit, so it escaped `handle`, the request was a
        # 500, and the row stayed `received`. §5.1's only recovery is a redelivery of the
        # SAME BYTES, which re-runs this same `json.loads` and fails identically: the
        # delivery was reportable by `reconcile.scan_stranded` and processable by
        # nothing, forever. Measured against a real PostgreSQL 16 with a signed body of
        # 60,000 nested arrays: before, both the first delivery and the redelivery raised
        # out of `handle` and the row read `received`; after, the first delivery settles
        # `no_trigger` and the redelivery answers `replay`.
        #
        # A DECISION AND NOT A RETRY, deliberately. The bytes are stored and will parse
        # the same way on every future attempt, so "cannot be parsed" IS the terminal
        # fact about this delivery — the same fact `b'not json at all'` produces one line
        # down. What would be wrong is leaving it in a state that invites an attempt that
        # cannot succeed.
        payload = None
    if not isinstance(payload, dict):
        # Signed by us and not JSON. Recorded, and nothing else to say about it.
        conn.execute(
            "UPDATE webhook_deliveries SET signature_ok = true WHERE delivery_id = %s",
            (delivery_id,),
        )
        _settle(conn, delivery_id, STATE_NO_TRIGGER)
        return Decision(202, STATE_NO_TRIGGER)

    action = _field(payload, "action")
    # 🔴 DELIBERATELY NOT COMPARE-AND-SET, AND THE REASON IS A DEPENDENCY ON STEP 1
    # RATHER THAN AN OMISSION. `_settle` and `_queue` are guarded because they write
    # `state` and can therefore lose a delivery. This one writes neither, and the two
    # values it does write are functions of the BODY — which step 1 has already refused
    # to re-enter on unless the arriving bytes equal the stored ones. So a second pass
    # reaching this line writes exactly what the first pass wrote, and a guard here would
    # be a claim with nothing behind it: removing it changes no assertion in the suite,
    # which is how it was checked rather than argued.
    conn.execute(
        "UPDATE webhook_deliveries SET signature_ok = true, action = %s "
        "WHERE delivery_id = %s",
        (action if isinstance(action, str) else None, delivery_id),
    )
    _commit(conn)

    # ---- 3. THE BOT LOOP GUARD (§5.2) --------------------------------------------
    if _is_a_comment_we_wrote(payload, our_bot_id):
        _settle(conn, delivery_id, STATE_BOT_LOOP)
        return Decision(202, STATE_BOT_LOOP)

    # ---- 3b. WHO IS INSTALLED (§4.2's fourth row) --------------------------------
    #
    # 🔴 BEFORE THE ALLOWLIST, AND THE ORDER IS THE ENTIRE FIX. Step 4 refuses a delivery
    # whose installation has no row — INCLUDING the `installation` delivery that exists to
    # write that row. Behind the gate the two rules are circular: nobody can become known,
    # `remember_installation` is never reached, and an operator has no row to move to
    # `allowed`. Found in production on 2026-08-26, an hour after the webhook went live,
    # by reading the two deliveries GitHub had actually sent.
    #
    # WHAT IT JUMPS IS A COST GATE. §4.4 exists so an unexpected installation cannot spend
    # money; writing down who installed us spends none. Nothing below mints a token or
    # clones anything — it is one UPSERT on the connection already open, plus at most a
    # queued row for a worker (the admission question, or the diary's start for an
    # installation that is already `allowed`); the work itself runs there.
    if event in INSTALLATION_EVENTS:
        return _record_installation(conn, delivery_id, payload, action,
                                    open_signup=settings.open_signup, scans_on=bool(settings.scan_repos))

    # ---- 3c. THE MERGE (`pull_request.closed`) -----------------------------------
    #
    # BEFORE THE ALLOWLIST AND THE CAP, for 3b's reason: stamping when a pull request we
    # reviewed was merged or closed spends nothing — one UPDATE on rows this service
    # already owns — and the cap at step 5 would otherwise settle a customer's merges as
    # `capped` on any busy day. A closed pull request this service never reviewed has no
    # row to stamp and is `no_trigger`, exactly as before this step existed.
    if event == "pull_request" and action == "closed":
        _queue_diary_merge(conn, payload, body, action)
        return _record_merge(conn, delivery_id, payload)

    # ---- 3d. A PUSH (the repo diary) -----------------------------------------------
    #
    # BEFORE THE ALLOWLIST AND THE CAP, for 3c's reason: recording what a repository
    # received spends no model, no clone and no token — a queued row is all that happens
    # here — and a cap that refused it would leave a hole in a history on exactly the busy
    # days. A PUSH THE DIARY TOOK NEVER REACHES THE BALANCE CHECK: its jobs are not reviews and
    # nothing below this line has anything to say about them. `None` is "the diary has no
    # opinion", and the allowlist answers as it always has: a blocked installation and an
    # unknown one settle `not_allowed`.
    if event == "push":
        decided = _record_push(conn, delivery_id, payload, scans_repo=lambda repo: scans(settings, repo))
        if decided is not None:
            return decided

    # ---- 4. THE ALLOWLIST (§4.4) -------------------------------------------------
    installation_id = _field(payload, "installation", "id")
    if type(installation_id) is not int:
        _settle(conn, delivery_id, STATE_UNKNOWN_INSTALLATION)
        return Decision(202, STATE_UNKNOWN_INSTALLATION)

    status = _installation_status(conn, installation_id)
    # NO ROW IS NOT ALLOWED. A webhook can arrive for an installation this service never
    # recorded, and the absent row has to read as "no" — the other reading turns a
    # missing record into the one state that spends money.
    if status != ALLOWED_STATUS:
        # THE GATE SAYS HELLO, ONCE (see `KIND_GREET`). Only a PENDING installation — a
        # blocked one was refused on purpose and is owed nothing — and only for the
        # delivery that would have been a review, so a comment or a label does not
        # produce a greeting. One INSERT on the open connection, no network: the worker
        # posts. The refused delivery itself stays `not_allowed`, which is what
        # `release_waiting` reviews once the installation is admitted.
        #
        # 🔴 "WOULD HAVE BEEN A REVIEW" IS ASKED OF THE ROUTER, NOT SPELLED AGAIN HERE. This
        # read `event == "pull_request" and action in TRIGGERING_PR_ACTIONS and not draft`,
        # a second copy of `route_of`'s table kept by hand — and the greeting it gates
        # says "this pull request is queued and will be reviewed". So an outside
        # contributor's fork, which `release_waiting` (the same router, by way of
        # `records._routes_to_a_review`) will never release, was promised a review; and a
        # dependency bot's version bump would have been promised one the day
        # `DEPENDENCY_BOTS` was written. One authority, so the promise and the release
        # cannot name two sets — and one question of it (`queues_a_review`), asked by both.
        #
        # ASKED ONLY OF A PENDING ROW, in that order: a blocked installation and one with
        # no row are owed no greeting, so their deliveries settle below exactly as they
        # did before the router was asked anything — a body it cannot read included.
        if (status == "pending"
                and queues_a_review(payload, event, our_mention=our_mention)):
            if records.queue_greeting(conn, installation_id, body=body, action=action,
                                      kind=KIND_GREET, state=STATE_PENDING):
                print(f"diffox: installation {installation_id} is pending; a greeting is "
                      "queued for its first pull request", file=sys.stderr)
        _settle(conn, delivery_id, STATE_NOT_ALLOWED)
        # RECORDED, NOT RUN. The front door's own rule is "answer fast, run nothing here"
        # and a print is neither a network call nor work — it is this function saying what
        # it decided, in the one place the fact is known. The state it settles on is
        # unchanged: every count downstream still reads `not_allowed`.
        print(_describe_refusal(status,
                                installation_id=installation_id,
                                account=_field(payload, "installation", "account",
                                               "login")),
              file=sys.stderr)
        return Decision(202, STATE_NOT_ALLOWED)

    # ---- 4b. THE ACCOUNT'S OWN KEY (step 6 of the own-key program) -----------------------
    #
    # BEFORE THE CAP: an account that stores no key gets no review at any cap, so a capped day must not tell it "the cap
    # opens again tomorrow". REVIEW WORK ONLY, the cap's own test (`route.queue`, and neither the retired publish command,
    # the resolve command nor a retarget, `_NOT_REVIEW_WORK`): a label or a stranger's comment would have queued nothing,
    # and the other three spend no key. The one gate decides (`records.held_back`).
    #
    # HELD, NOT REFUSED: the delivery settles `no_key` with its body kept, and storing the key releases each pull
    # request's newest reviewable head (`records.release_onto_own_key` → `release_waiting`, which reads this state), for
    # as long as a body is kept (`records.lapse_key_holds`, `BODY_KEPT_DAYS`). A mention is held too and is never released — `release_waiting` replays no request made at a moment. The pull request
    # is told ONCE, by a worker: this door has ten seconds and no token, so it queues one label-only job per pull request,
    # ever (`records.queue_no_key_notice`). No `reviews` row is written, so nothing here is counted as work accepted.
    #
    # ONE `route_of` CALL FOR EVERY USE, reused at steps 4b and 6 rather than asked again: two
    # calls are two answers to one question with nothing comparing them, which is the
    # shape `_Route.kind` exists to refuse one level down.
    route = route_of(payload, event, our_mention=our_mention)
    if (route.queue and route.kind not in _NOT_REVIEW_WORK
            and records.held_back(conn, installation_id) == records.HELD_NO_KEY):
        told = target_of(event, payload)
        if told is None:
            print(f"diffox: delivery {delivery_id} held for installation {installation_id}'s own key names no pull "
                  f"request; no note queued", file=sys.stderr)
        elif records.queue_no_key_notice(
                conn, installation_id, event=event, body=body, action=action,
                repo=told.repo, pr=told.pr, kind=KIND_NO_KEY_NOTICE, state=STATE_PENDING):
            print(f"diffox: {told.repo}#{told.pr} held until installation {installation_id} stores its own Anthropic "
                  f"key; a note is queued", file=sys.stderr)
        _settle(conn, delivery_id, STATE_NO_KEY)
        # THE INSTALLATION IS WRITTEN ON THE HELD ROW, so the hourly release asks the accounts that hold
        # something by one indexed read (`records.release_what_the_key_held`) instead of every body.
        conn.execute("UPDATE webhook_deliveries SET installation_id = %s WHERE delivery_id = %s",
                     (installation_id, delivery_id))
        return Decision(202, STATE_NO_KEY)

    # ---- 5. THE DAILY CAP, BEFORE ANY WORK IS QUEUED (§5.4) ----------------------
    #
    # THE REFUSAL is still asked BEFORE the trigger is known, which is the brief's order
    # and not an optimisation left undone: a `synchronize` from a capped installation
    # therefore records `capped` rather than `no_trigger`. The cheaper question is not
    # allowed to reorder the guard, and the body is stored either way.
    #
    # 🔴 WHAT THE ROUTE IS NOW ASKED FOR IS THE ANNOUNCEMENT, AND THAT DISTINCTION WAS
    # MISSING FOR AS LONG AS THERE WAS SOMETHING TO ANNOUNCE. The paragraph above argued
    # the order for `synchronize` and the notice job (2026-09-05) inherited it, so on a
    # capped day a LABEL, a review request, an edited description, a push to a draft or a
    # stranger's "LGTM" queued a `capped_notice` — which puts a status under the one
    # `STATUS_CONTEXT` on that head, REPLACING a real "reviewed" one, plus a refusal
    # comment about a review nobody asked for. Bounded to one wrong notice per pull
    # request per day (`records.queue_capped_notice` dedupes) and to the day's FIRST
    # capped delivery for that pull request, which is what makes it a record defect
    # rather than a flood. The state is unchanged; only the notice is guarded.
    #
    # AND A PUBLISH COMMAND IS NOT REVIEW WORK. Retired on 2026-09-23, `@diffox publish 2`
    # is answered with one line pointing at the console: it clones nothing, pays no model
    # and publishes nothing, so there is no spend for this gate to bound — and a capped
    # day would answer an old summary's instruction with a refusal about a review nobody
    # asked for. A MENTION IS DELIBERATELY NOT EXEMPT: it writes no `reviews` row (§6
    # below), so this gate is the only thing bounding it. NOR IS A RETARGET REVIEW WORK
    # (2026-10-25), for the publish command's reason, nor the resolve command (2026-12-04), which
    # closes the App's own threads and spends nothing: `_NOT_REVIEW_WORK` holds the three. The
    # route is the one step 4b read above.

    # THE DAY IS THE UTC DAY (`records.UTC_DAY_START`), not the database session's: the figure Ayarlar prints beside this
    # ceiling ("accepted today") counts over the same instant. One installation is one customer in one place, so a
    # per-installation timezone is a column somebody will want and not a thing to invent here.
    # THIS GATE IS THE BURST GUARD AND COUNTS ROWS ON PURPOSE. It runs BEFORE the queue,
    # so what it can see is work ACCEPTED rather than work performed — sixty pushes in a
    # minute are sixty rows here and nothing has run yet. Counting invocations instead
    # would let the whole burst through, because none of them has cost anything at the
    # moment it is asked about.
    #
    # It is HALF the ceiling. The other half is in the worker, immediately before the
    # engine is invoked, and it counts `engine_runs`: a second mention on a head already
    # reviewed creates no row here (`ON CONFLICT DO NOTHING`, keyed on the head) and so
    # passes this gate untouched however many times it is sent. Two gates, two questions —
    # "how much new work has been accepted today" and "how much has actually been spent".
    spent = conn.execute(
        f"SELECT count(*) FROM reviews WHERE installation_id = %s AND created_at >= {records.UTC_DAY_START}",
        (installation_id,),
    ).fetchone()[0]
    # 🔴 THE INSTALLATION'S OWN CEILING, AND THIS GATE USED THE DEPLOYMENT'S. `caps_for`
    # landed with a docstring saying "ONE DERIVATION FOR BOTH GATES ... the resolution of
    # NULL-against-default happens here and nowhere else", and only the worker gate was
    # rewired. So an installation raised to 200 was still refused at 50 HERE — by the
    # gate that fires FIRST, before the worker's is ever reached — while the panel showed
    # it 200 and the operator believed it. The reverse was as wrong: one lowered to 2 had
    # up to 50 deliveries accepted, cloned and resolved before the worker refused them.
    # CLAUDE.md names the shape: a gate and the value it selects must search the same set.
    #
    # THE COUNTERS STAY DIFFERENT AND THAT IS THE POINT. This one counts work ACCEPTED
    # (`reviews` rows) and the worker's counts work SPENT (`engine_runs`) — two questions,
    # one ceiling.
    #
    # THE WEEKLY CEILING IS DELIBERATELY NOT ASKED HERE. A week is a spend window, and
    # this gate's counter has a known hole: a mention is checked against a counter it
    # never increments (§6 below). Inheriting that hole for a second ceiling would be
    # adding a gate that cannot do its job.
    if route.kind not in _NOT_REVIEW_WORK and spent >= records.caps_for(
            conn, installation_id,
            deployment_daily=settings.daily_review_cap).daily:
        # AND THE PULL REQUEST IS TOLD, by a worker: this door has ten seconds and no
        # token, so it queues one label-only job per pull request per day
        # (`KIND_CAPPED_NOTICE`) before it settles. The refusal itself is unchanged —
        # the delivery still reads `capped` and the counters still count it.
        told = target_of(event, payload)
        if told is None:
            # A refusal with nowhere to say it. Rare — a body that reached the cap gate
            # without naming a pull request — and said in the journal, because a
            # `capped` row with no notice job beside it must not read as the job's fault.
            print(f"diffox: delivery {delivery_id} refused by the daily cap names no pull "
                  f"request; no notice queued", file=sys.stderr)
        elif not route.queue:
            # NOT ANNOUNCED, AND NOT A GAP EITHER: a label or a stranger's comment would
            # have queued no review at any cap, so there is nothing to refuse and nobody
            # to tell. The row still reads `capped` — the refusal is a fact about the day
            # and this branch is only about what the pull request is told.
            pass
        elif records.queue_capped_notice(
                conn, installation_id, event=event, body=body, action=action,
                repo=told.repo, pr=told.pr, kind=KIND_CAPPED_NOTICE, state=STATE_PENDING):
            print(f"diffox: {told.repo}#{told.pr} refused by the daily cap; a notice is "
                  f"queued", file=sys.stderr)
        _settle(conn, delivery_id, STATE_CAPPED)
        return Decision(202, STATE_CAPPED)

    # ---- 6. WHAT THIS DELIVERY IS (§4.2) -----------------------------------------
    #
    # DECIDED ABOVE, at step 5, because the cap needs the same answer. This is the value
    # that call returned and not a second one.
    if not route.queue:
        _settle(conn, delivery_id, route.state)
        return Decision(202, route.state)

    if route.review is None:
        # A mention or a verdict: the delivery row itself is the work, and it stays
        # `pending` for the worker. No `reviews` row, because the payload carries no
        # head SHA and this handler may not ask GitHub for one. A RETARGET LANDS HERE
        # TOO, and its payload does carry a head: it files no `reviews` row because it
        # reviews nothing (`KIND_BASE_CHANGED`), and the row is the work.
        #
        # 🔴 SO THE MENTION PATH DOES NOT PASS THROUGH `reviews_one_per_head_sha`, AND
        # THAT IS A DECISION RATHER THAN AN OVERSIGHT. §5.4 says that one constraint does
        # three jobs, and none of the three can be done from here: an `issue_comment`
        # payload has no head SHA at all, and resolving one means asking GitHub, which
        # §5.1's ten seconds and this module's "calls nothing" rule both forbid.
        #
        # 🔴 AND NOTHING BOUNDS THIS PATH. THE SENTENCE HERE SAID THE OPPOSITE — "what
        # bounds the path meanwhile is the DAILY CAP ... so a mention loop costs at most
        # `Settings.daily_review_cap` reviews a day for one installation rather than
        # being unbounded" — and it is false in the one direction that costs money. The
        # cap at step 5 is `SELECT count(*) FROM reviews`, and this branch RETURNS two
        # lines below without ever reaching section 7, which holds the only
        # `INSERT INTO reviews` in the package — `queue.claim_next` does not write one
        # either, and one grep answers that for the whole service. So a mention is
        # CHECKED against a counter it never INCREMENTS: the cap stays spent at whatever
        # the `pull_request` path put there, and mention deliveries queue past it for as
        # long as somebody keeps typing. Confirmed by counting the writers rather than by
        # reading this comment.
        #
        # THE COMMENT IS CORRECTED AND THE BOUND IS NOT ADDED, deliberately. What should
        # bound a mention — a second counter, a per-PR ceiling, or writing the `reviews`
        # row earlier — is a §5 design question, and nothing starts this service yet
        # (the deferred record's §6(ii)), so the cost is latent rather than live.
        # Choosing the design inside a comment fix is how a sentence like the one above
        # gets written in the first place. Carried as an open cost instead.
        #
        # The worker that resolves the SHA owns the review-identity constraint, and
        # `review_id_for_delivery` is exported so that it computes the same id from the
        # same four columns instead of inventing a second identity.
        #
        # PROMOTED HERE AND NOT BORN THIS WAY: the guards above — the signature, the loop
        # guard, the allowlist and the cap — have all answered by this line, and until
        # they had, `STATE_RECEIVED` kept the row out of every worker's reach.
        _queue(conn, delivery_id, route.kind, installation_id)
        return Decision(202, STATE_PENDING)

    # ---- 7. THE REVIEWS ROW — THE `UNIQUE` IS THE IDEMPOTENCY (§5.4) -------------
    #
    # `ON CONFLICT DO NOTHING` with NO arbiter named, deliberately. `review_id` is
    # derived from exactly the four columns the unique key covers, so the same review
    # violates the PRIMARY KEY and `reviews_one_per_head_sha` at the same moment;
    # naming one of them would let the other raise instead of being handled.
    #
    # `funnel` is NOT NULL (§7.2 rule 4) and no review has run, so the row is born
    # saying so POSITIVELY rather than with an empty object: `{}` would be an absence
    # that a reader has to interpret, and `{"queued": true}` is a fact the runner
    # overwrites with the engine's own funnel. A review that was queued and never ran is
    # then legible as itself, which is the distinction rule 4 exists for.
    key = route.review
    queued = conn.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (
            review_id_for_delivery(key),
            key.installation_id,
            key.repo,
            key.pr,
            key.head_sha,
            Jsonb({"queued": True}),
        ),
    )
    # 🔴 NOT COMMITTED HERE, AND THE MISSING COMMIT IS THE POINT. This insert and the
    # promotion below are two halves of one operation — "this review is claimed" and
    # "this delivery is the work" — and a commit between them opened a window in which a
    # crash left a `reviews` row with no claimable delivery behind it. The recovery
    # above cannot reach that shape either: a re-delivery would find `received`, re-enter,
    # and be refused by its OWN earlier `reviews` row as a duplicate. Landing them in one
    # transaction removes the window instead of adding a rule about it; `_settle` and
    # `_queue` below each end with a commit, so both exits still commit exactly once.
    if queued.rowcount == 0:
        # §5.4(1): the same SHA is the same review. A fork pull request's author can
        # close and reopen their own PR with no credentials at all, and this is where
        # that loop stops — at a constraint, not at a check.
        _settle(conn, delivery_id, STATE_DUPLICATE)
        return Decision(202, STATE_DUPLICATE)

    # ---- 8. 202, and THIS is where the row becomes claimable ---------------------
    #
    # The heading used to say "with the row left claimable", which described a row that
    # had been claimable since step 1 — including for the whole of every delivery this
    # handler went on to refuse. The promotion is the last write of the eight steps, so
    # "a worker may take this" and "the front door said yes" are one fact.
    _queue(conn, delivery_id, route.kind, installation_id)
    return Decision(202, STATE_PENDING)


def handle(
    conn: Any,
    settings: Settings,
    *,
    delivery_id: str,
    event: Optional[str],
    signature: Optional[str],
    body: bytes,
    our_bot_id: Optional[int],
    our_mention: Optional[str] = None,
) -> Decision:
    """The eight steps of §5.1, in order, against an open connection.

    Takes a connection rather than opening one, so the ordering is testable against a
    real Postgres without this function also owning where the database lives.

    🔴 IT TOOK A `deadline` AND §5.1'S TEN SECONDS ARE NO LONGER CARRIED ANYWHERE. What
    bounds a caller of this function — `_run`, §6's runner replaying a delivery, a dry
    run, a fixture, a test — is `STATEMENT_TIMEOUT_MS` on each statement and
    `db.CONNECT_TIMEOUT_S` on the open, and NOTHING on the sum of them. The eight steps
    below can therefore take longer than ten seconds, which for a delivery from GitHub
    means it has already been counted failed. The §5.1 block at the top of this module is
    the record; this parameter is gone because a deadline threaded through eight steps
    read as a request bound while enforcing none.
    """
    # ---- 1. THE RAW BODY OF A SIGNED DELIVERY, BEFORE ANYTHING ELSE CAN REJECT IT -
    #
    # The route verified the signature before calling; step 2 below is the second door
    # for direct callers.
    #
    # `ON CONFLICT DO NOTHING` on the PRIMARY KEY is the replay guard (§5.4), and it is
    # one statement on purpose: a `SELECT` followed by an `INSERT` is two statements
    # with a race between them, and a re-delivery is precisely the moment two of them
    # arrive at once.
    #
    # `action` is NOT written here. It would have to come from parsing a body whose
    # signature has not been checked yet, and there is no reason to read a forged
    # document at all — the bytes are safe in the column either way.
    #
    # 🔴 `state` IS NAMED HERE AND NOT LEFT TO THE COLUMN DEFAULT. This row is COMMITTED
    # before anything has checked it, so what it is born as decides whether a worker may
    # claim a delivery nothing has verified — the window `STATE_RECEIVED` describes, and
    # it was reproduced. Naming it in the statement is also the half that is guaranteed
    # to have landed: `schema.sql` is a bootstrap, `CREATE TABLE IF NOT EXISTS` applies
    # nothing to a table that already exists, so a DEFAULT changed there is a fix that
    # silently does not reach any database that was created before it.
    inserted = conn.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, body, state) "
        "VALUES (%s, %s, %s, %s) ON CONFLICT (delivery_id) DO NOTHING",
        (delivery_id, event, body, STATE_RECEIVED),
    )
    _commit(conn)
    if inserted.rowcount == 0:
        # A delivery we already hold — and WHAT THE ROW SAYS DECIDES WHETHER THIS IS A
        # REPLAY AT ALL.
        #
        # 🔴 THIS RETURNED `replay` UNCONDITIONALLY AND THAT LOST DELIVERIES SILENTLY.
        # Step 1 above commits the row as `received` before anything has checked it, so
        # a handler that then dies at steps 2-8 — the 503 below, a restart mid-request,
        # an uncaught driver error — leaves a committed row in a state NOTHING can act
        # on: `queue.claim_next` walks `pending` only, and `reconcile._recorded` asks
        # guid presence and never state, so the row reads as recorded and is asked
        # about nowhere. The one recovery §5.1 names is manual re-delivery, which
        # arrives under the SAME guid, hit `ON CONFLICT DO NOTHING` here, and answered
        # `replay` without looking — closing the last door. Every record was a green
        # zero. Reproduced against a real PostgreSQL 16 before it was closed, and
        # `reconcile.scan_stranded` is the other half of the fix: the row is now
        # REPORTED as well as recoverable.
        #
        # `received` is the ONE state that means "no pass finished deciding this", so it
        # re-enters §5.1 at step 2 and every other state is left exactly as it is. The
        # re-entry is idempotent where it matters: `reviews_one_per_head_sha` still
        # refuses a second review of the same head SHA, and the promotion at step 8 is
        # an UPDATE to a value the row may already carry.
        #
        # THE STORED BODY IS NOT REWRITTEN — overwriting the column would be the
        # replay-rewrites-history defect this branch exists to avoid, one column over —
        # and the decision below is taken over the bytes that arrived now ONLY WHEN THEY
        # ARE THE BYTES ALREADY STORED. That equality used to be assumed ("GitHub reuses
        # the guid for the same event"); it is checked below instead, because it is a
        # claim about GitHub that this branch's own review records as unverified.
        existing = conn.execute(
            "SELECT state, body FROM webhook_deliveries WHERE delivery_id = %s",
            (delivery_id,),
        ).fetchone()
        if existing is not None and existing[0] == STATE_RECEIVED:
            # 🔴 THE "SAME BYTES" ASSUMPTION IS CHECKED HERE AND IS NO LONGER ASSUMED.
            # The comment above says the stored body is not rewritten because GitHub
            # reuses the guid for the same event — which this branch records as an
            # UNVERIFIED claim about GitHub. Left unchecked it was not a note but a
            # defect: steps 2-8 decide over the bytes that arrived NOW (the signature,
            # the action, `route_of`'s `kind`, the head SHA, the `reviews` row and the
            # daily cap) while `queue.Delivery.body` hands the worker the bytes that were
            # STORED. Measured against a real PostgreSQL 16: a `received` row holding
            # head SHA `1111aaaa` re-entered with a validly signed body for `2222bbbb`
            # was promoted `pending`, spent the cap on `2222bbbb`, and queued `1111aaaa`.
            # Two halves of one operation derived from two values, which is the defect
            # class `prepare`'s merge-base asymmetry bought this repository.
            #
            # SO THE STORED BYTES WIN AND THE RECOVERY DECLINES. They are the ones the
            # `bytea` column exists to hold ("what is stored has to be what was signed")
            # and the ones a worker would be handed; the arriving signature was computed
            # over the OTHER document, so they cannot simply be re-verified here — this
            # module stores `signature_ok` and not the signature itself. Deciding over
            # bytes we cannot re-verify, or acting on bytes we will not queue, are both
            # worse than leaving the row where it is.
            #
            # THE ROW STAYS `received`, WHICH IS THE POINT: it is still stranded, so
            # `reconcile.scan_stranded` still reports it, and a redelivery carrying the
            # ORIGINAL bytes still recovers it. `last_error` is the durable account of
            # why one attempt declined — a record in the table rather than a log line
            # that dies with the process.
            if bytes(existing[1]) != body:
                _record_body_mismatch(conn, delivery_id)
                return Decision(202, STATE_REPLAY)
        else:
            # Its row keeps the state its first pass decided; rewriting it here would let
            # a replay overwrite the history of the delivery it is a replay of. `None` is
            # unreachable under `ON CONFLICT` — the conflicting row is committed by the
            # time `rowcount` is 0 — and is treated as a replay because inventing a
            # recovery for a row we cannot see is worse than declining one.
            return Decision(202, STATE_REPLAY)

    # ---- 2-8, AND WHOEVER DECIDES FIRST DECIDES ----------------------------------
    #
    # 🔴 EVERY WRITE BELOW THIS LINE IS CONDITIONAL ON THE ROW STILL READING `received`,
    # because the re-entry above means two passes over one guid can both be inside these
    # steps at once and the window is the whole of them — not microseconds, and NOT
    # bounded by ten seconds either: this sentence used to say the window was, and the
    # §5.1 block at the top of this module is why it no longer does. Unconditional writes made the LAST pass to
    # commit the winner, which was measured to lose the delivery a second time and to
    # promote a review a worker had already finished back into work. `_Superseded` is
    # what a losing pass raises, and the answer is `replay`: it decided nothing, so it
    # reports nothing.
    try:
        return _decide(
            conn,
            settings,
            delivery_id=delivery_id,
            event=event,
            signature=signature,
            body=body,
            our_bot_id=our_bot_id,
            our_mention=our_mention,
        )
    except _Superseded:
        # Rolled back BEFORE the answer, because a losing pass may be holding an
        # uncommitted `reviews` row from step 7 — see `_decide`.
        conn.rollback()
        return Decision(202, STATE_REPLAY)


def redecide(
    conn: Any,
    settings: Settings,
    *,
    delivery_id: str,
    our_bot_id: Optional[int],
    our_mention: Optional[str] = None,
) -> Optional[Decision]:
    """Decide a stored delivery that a front door never finished deciding.

    🔴 WHY A ROW STAYS `received`, MEASURED ON THE BOX (2026-09-05): four `pull_request
    closed` deliveries, all for pull requests merged WHILE their review was still running.
    `record_close` updates every `reviews` row of the pull request; the worker's claim
    transaction holds the row under review for the whole review, so the front door's
    UPDATE waited, `STATEMENT_TIMEOUT_MS` cancelled it, and the row stayed `received`
    with the journal saying `db_timeout`. `scan_stranded` reported the four for two days
    and nothing retried them — the scan writes nothing, by its own contract.

    THIS IS THE RETRY, and it runs from the reconcile timer over rows older than the
    grace period. It re-enters `_decide` over the STORED bytes with the signature check
    skipped, because `signature_ok = true` is the record that those bytes were verified
    and the signature itself was never stored. A row whose bytes were never verified is
    left alone: deciding over bytes we cannot vouch for is worse than a stranded row.

    `None` when nothing was decided — no such row, not `received` any more, not
    verified, the lock still held (the same timeout, and the next hour's tick tries
    again), or another pass won. A `Decision` otherwise, committed by `_decide` itself.
    """
    row = conn.execute(
        "SELECT event, body, signature_ok FROM webhook_deliveries "
        "WHERE delivery_id = %s AND state = %s",
        (delivery_id, STATE_RECEIVED),
    ).fetchone()
    if row is None or row[2] is not True:
        return None
    event, body = row[0], bytes(row[1])
    _apply_statement_ceiling(conn)
    try:
        return _decide(
            conn,
            settings,
            delivery_id=delivery_id,
            event=event,
            signature=None,
            body=body,
            our_bot_id=our_bot_id,
            our_mention=our_mention,
            verified=True,
        )
    except _Superseded:
        conn.rollback()
        return None
    except (psycopg.OperationalError, psycopg.InterfaceError) as exc:
        # The lock is still held — the review is still running — or the database went
        # away under the scan. Either way the row stays `received` and the next tick
        # tries again; the reason is recorded on the row so the queue page can say it.
        conn.rollback()
        conn.execute(
            "UPDATE webhook_deliveries SET last_error = %s WHERE delivery_id = %s AND state = %s",
            (f"redecide: {type(exc).__name__} ({_unavailable_state(exc)})", delivery_id, STATE_RECEIVED),
        )
        conn.commit()
        return None


def redecide_stranded(
    conn: Any,
    settings: Settings,
    *,
    our_bot_id: Optional[int],
    our_mention: Optional[str] = None,
    grace=None,
    limit: int = 10,
) -> dict:
    """Retry verified, stranded `received` rows; what became of each, by state.

    `{"tried": n, "decided": {state: count}, "left": m}` — `left` counts attempted
    rows still undecided after this pass. A `claimed` row belongs to a worker, a
    `pending` one to the queue, and unverified bytes cannot be retried here.
    """
    from diffox.service import reconcile  # noqa: PLC0415 - reconcile imports nothing from here

    # Filter before the batch limit: older queue work or unverified bytes otherwise
    # occupy every slot on every scan, preventing later verified deliveries from recovering.
    rows = conn.execute(
        "SELECT delivery_id FROM webhook_deliveries "
        "WHERE state = %s AND signature_ok IS TRUE AND received_at < now() - %s "
        "ORDER BY received_at LIMIT %s",
        (STATE_RECEIVED, grace if grace is not None else reconcile.STRANDED_AFTER, limit),
    ).fetchall()
    decided: dict = {}
    tried = 0
    for (delivery_id,) in rows:
        tried += 1
        decision = redecide(conn, settings, delivery_id=delivery_id,
                            our_bot_id=our_bot_id, our_mention=our_mention)
        if decision is not None:
            decided[decision.state] = decided.get(decision.state, 0) + 1
    return {"tried": tried, "decided": decided, "left": tried - sum(decided.values())}


def _too_large() -> JSONResponse:
    """413, and `recorded: False` because nothing was.

    THE SAME SHAPE AS THE MISSING-DELIVERY-ID 400 one screen down, and for the same
    reason: these are the two answers this route gives without a row behind them, so what
    the caller is told about the record has to be said in both. The state is a sentence
    and not a `states.py` value on purpose — that vocabulary describes rows in
    `webhook_deliveries`, and this request produced none.
    """
    return JSONResponse(status_code=413,
                        content={"state": "body too large", "recorded": False})


def _refused_unread(status: int, state: str) -> JSONResponse:
    """A body this route stopped reading: `_too_large`'s shape, for the same reason."""
    return JSONResponse(status_code=status, content={"state": state, "recorded": False})


class _Unverified:
    """The bytes of every body still being read in this process, against
    `UNVERIFIED_BYTES_AT_ONCE`. One event loop, and no `await` between the check and the
    add, so a plain integer is exact."""

    def __init__(self) -> None:
        self.held = 0


def mount_webhook(
    app: FastAPI,
    settings: Settings,
    *,
    identity: Optional[Callable[[], tuple[Optional[str], Optional[int]]]] = None,
    connect: Optional[Callable[[], ContextManager[Any]]] = None,
) -> None:
    """Register `/webhook` on `app`, over an injectable unit of work.

    REGISTERED ON THE APPLICATION AND NOT HANDED BACK AS AN `APIRouter`, which is the
    idiomatic FastAPI unit and is the wrong one here for a measured reason: FastAPI
    wraps an included router in an opaque object, so `app.routes` stops listing the
    paths a process answers and `test_app.py`'s "one route, listed
    exactly" cannot be written at all. A route list a test can read is worth more than
    a router object nothing else composes.

    `connect` is a factory rather than a connection, because a unit of work is what the
    handler needs and a long-lived connection is what a pool will hand it later. Absent,
    it is `db.connect(settings)` — the one door to Postgres.

    `identity` ANSWERS THE APP'S HANDLE AND THE ID IT POSTS AS, AND IT IS A CALLABLE
    RATHER THAN TWO VALUES. Both are per-deployment facts about a GitHub App, neither
    belongs in `Settings` — whose fields are what the SERVICE cannot start without — and
    both still fail closed: with no handle nothing is a mention, which gives up a feature
    rather than opening a door that spends money, and with no id `_is_a_comment_we_wrote`
    drops every bot comment rather than risking our own.

    🔴 THEY WERE TWO SCALARS AND ONE BLIP AT STARTUP COST THEM FOR THE LIFE OF THE
    PROCESS. `app.derived_identity` answers `(None, None)` on any `GitHubError` or
    `OSError`, so a deploy that caught GitHub badly mounted a front door on which nothing
    was ever a mention and every other bot's comment settled `bot_loop` — and `redecide`
    cannot recover either, because both are decided states. Absent here it is still
    `(None, None)`, which is the same closed direction the scalars had.
    """
    opener = connect if connect is not None else (lambda: default_connect(settings))
    resolve_identity = identity if identity is not None else (lambda: (None, None))
    unverified = _Unverified()

    def _run(delivery_id, event, signature, body) -> Decision:
        # 🔴 THIS FUNCTION HELD THE ONLY ATTEMPT AT A REQUEST BOUND AND IT IS GONE. It
        # started a `_Deadline` before the connect and armed a `threading.Timer` watchdog
        # around `handle`; two independent lenses then measured the watchdog at 2.51x the
        # budget on the first statement (armed one statement too late) and 1.97x with the
        # slowness moved between statements (a cancel to an idle backend is discarded and
        # a one-shot timer is then spent). The §5.1 block at the top of this module
        # records what is left, which is a ceiling per statement and nothing on the sum.
        #
        # THE CEILING IS STILL INSTALLED HERE, before the first statement of the request,
        # because `SET LOCAL` needs a transaction and this is where the connection is
        # opened. Note what that means and what the deferral record names as hole (a):
        # the statement that installs the ceiling is itself sent to a session whose
        # `statement_timeout` is still Postgres's default of 0, i.e. unbounded.
        #
        # 🔴 AND THIS CALL IS THE FIRST OF FOUR SUCH STATEMENTS, NOT THE ONLY ONE — the
        # sentence above described the hole at a quarter of its measured size. `_commit`
        # calls `_apply_statement_ceiling` again after every commit, and a commit has
        # just thrown the `LOCAL` away, so each of those installers is also sent under
        # `statement_timeout = 0`. Measured on an accept path: 4 unbounded of 10,
        # positions 1, 3, 5 and 10. The §5.1 block at the top of this module carries both
        # measurements and the fix that closes all four.
        #
        # THE APP'S IDENTITY, PER DELIVERY, AND BEFORE THE CONNECTION IS OPENED. Read
        # inside this closure and never captured above it: what the resolver knows changes
        # over the life of the process, and a value read once at mount time is the defect
        # this argument exists to close. Past `app.IDENTITY_RETRY_S` with a half still
        # unknown it can make up to three blocking GitHub calls, so it goes BEFORE
        # `opener()` — holding a Postgres connection across a network round trip would put
        # the ceiling above around it. It cannot stall the event loop: the whole of `_run`
        # is handed to `run_in_threadpool` below. It CAN make one delivery per five
        # minutes slower than GitHub's ten-second budget while the identity is unknown,
        # which is the price of that delivery being decided correctly rather than settling
        # `no_trigger` for the life of the process.
        our_mention, our_bot_id = resolve_identity()
        try:
            with opener() as conn:
                _apply_statement_ceiling(conn)
                return handle(
                    conn,
                    settings,
                    delivery_id=delivery_id,
                    event=event,
                    signature=signature,
                    body=body,
                    our_bot_id=our_bot_id,
                    our_mention=our_mention,
                )
        except _UNAVAILABLE as exc:
            # LOUDLY, and not by hanging. A database that will not answer inside
            # `STATEMENT_TIMEOUT_MS` costs the delivery either way — GitHub counts a
            # slow response as failed — so the choice is between losing it in a bounded
            # 503 that a human can see in the delivery log and losing it while a worker
            # is held open. ONE STATEMENT is what "bounded" means here: a request made of
            # many of them has no bound at all, which the §5.1 block at the top of this
            # module records as UNMET.
            #
            # 🔴 THE CAUGHT SET IS `_UNAVAILABLE` AND NOT `psycopg.Error`, AND THAT IS A
            # CORRECTION. This clause used to catch every driver error and claim, on the
            # line below itself, that "a bug in this module still reaches the caller as a
            # 500 rather than being dressed as a timeout". It was false for the bug class
            # most likely here: `UndefinedColumn` is a `ProgrammingError` and
            # `InFailedSqlTransaction` is an `InternalError`, both `psycopg.Error`
            # subclasses and NEITHER an availability failure — so a typo'd column shipped
            # in a later edit would answer 503 on every delivery, and an operator reading
            # GitHub's delivery log would see a timeout shape and go and tune the
            # database. That is the record-of-the-wrong-thing class, arriving through an
            # `except` clause whose own comment asserted the opposite.
            #
            # AND IT IS RECORDED, which the first version also was not. The row cannot
            # carry it — the failure IS that the row could not be written — so the only
            # place left is the log, and it names the delivery, the exception class and
            # the SQLSTATE. NOT the message: a driver message names a host and a user,
            # and this project does not put a connection string in a log line to save a
            # reader one lookup.
            #
            # 🔴 IT SAID `left UNRECORDED` AND THAT WAS FALSE FIVE TIMES IN SIX. The
            # sentence above is true of exactly ONE arrival point — a failure of step 1's
            # `INSERT`, before anything is committed. Everywhere after it the row IS in
            # `webhook_deliveries`, committed, in precisely the stranded shape
            # `reconcile.scan_stranded` and step 1's recovery re-entry exist for, and the
            # one line an operator has said it was never written. MEASURED against a real
            # PostgreSQL 16 by stalling past the 5000ms ceiling before each of the six
            # WORK statements of an accept path in turn, then reading the table on a
            # separate connection:
            #
            #     before stmt 2 (the INSERT)      503  table holds NO ROW          true
            #     before stmt 4 (signature_ok)    503  ('received', None, None)    FALSE
            #     before stmt 6 (installations)   503  ('received', None, True)    FALSE
            #     before stmt 7 (the cap)         503  ('received', None, True)    FALSE
            #     before stmt 8 (reviews INSERT)  503  ('received', None, True)    FALSE
            #     before stmt 9 (the promotion)   503  ('received', None, True)    FALSE
            #
            # AND ONE ARRIVAL IS WORSE THAN FALSE — IT IS THE OPPOSITE. `_commit` is
            # `conn.commit()` followed by `_apply_statement_ceiling`, a round trip sent
            # AFTER the decision is durable, so a connection that dies in that window has
            # already landed the decision. Measured by terminating the handler's own
            # backend from a second connection immediately after each commit returned:
            # after the third (the promotion) the answer was 503/`db_unavailable`, the
            # row read `pending`/`review`, `reviews` held 1, and `queue.claim_next`
            # handed the delivery straight out as a `review` — a queued, claimable,
            # succeeded delivery, logged as unrecorded and answered as failed. That
            # residual route is NOT closed here: closing it means changing what the
            # handler does, and this round changes no behaviour. It is recorded, with the
            # cheapest closures, in the deferred §5.1 record.
            #
            # SO THE LINE SAYS WHAT IS TRUE OF EVERY ARRIVAL: the request did not
            # complete, and where the delivery stands is a question for the table. An
            # operator who needs to know looks the guid up; the log no longer answers it
            # for them, because the answer it was giving was wrong five times in six.
            logger.error(
                "webhook delivery %s did not complete: %s sqlstate=%s state=%s. "
                "Whether it was recorded is NOT decided by this line: nothing exists "
                "before step 1's INSERT commits, everything after it leaves a row in "
                "webhook_deliveries that reconcile.scan_stranded reports, and a failure "
                "in _commit's post-commit round trip leaves a DECIDED row. Look the "
                "delivery id up in webhook_deliveries.",
                delivery_id,
                exc.__class__.__name__,
                getattr(exc, "sqlstate", None),
                _unavailable_state(exc),
            )
            return Decision(503, _unavailable_state(exc))

    @app.post("/webhook")
    async def webhook(request: Request) -> JSONResponse:
        # `async` for the body alone: it must be read from the ASGI receive channel
        # before anything else, and it must be the RAW bytes (§5.3(a)) — a
        # parsed-and-reserialised payload is not what the HMAC was computed over.
        headers = request.headers
        # A DECLARED LENGTH IS A FAST PATH AND NEVER THE GATE. `Transfer-Encoding:
        # chunked` carries no length at all, so a `Content-Length` check on its own is
        # bypassed by anyone who cares to — it saves the honest client a wasted upload and
        # decides nothing.
        declared = headers.get("content-length")
        if declared is not None and declared.isdecimal() and int(declared) > MAX_BODY_BYTES:
            return _too_large()
        # THE COUNTER RUNS OVER THE STREAM, so the refusal lands on the chunk that crosses
        # the line rather than after the whole body is in memory — and it lands BEFORE
        # `_run`, which is the only thing here that opens a connection. Nothing is
        # recorded, deliberately: a row for every unsigned request is the disk this cap
        # exists to protect.
        #
        # THE BYTES ARE COUNTED AGAINST THE PROCESS AS WELL, and released when reading
        # stops. That is early enough only while nothing between the end of this loop and
        # `verify_signature` awaits: no other request runs in between, so no body that has
        # left the count is unverified while another is read. An `await` added there moves
        # the release after the signature check.
        buffered = bytearray()
        try:
            async with asyncio.timeout(BODY_READ_SECONDS):
                async for chunk in request.stream():
                    if unverified.held + len(chunk) > UNVERIFIED_BYTES_AT_ONCE:
                        return _refused_unread(503, "busy reading other deliveries")
                    unverified.held += len(chunk)
                    buffered.extend(chunk)
                    if len(buffered) > MAX_BODY_BYTES:
                        return _too_large()
        except TimeoutError:
            return _refused_unread(408, "body too slow")
        finally:
            unverified.held -= len(buffered)
        body = bytes(buffered)
        delivery_id = headers[HEADER_DELIVERY] if HEADER_DELIVERY in headers else None
        event = headers[HEADER_EVENT] if HEADER_EVENT in headers else None
        signature = headers[HEADER_SIGNATURE] if HEADER_SIGNATURE in headers else None

        if not delivery_id:
            # 400 AND NOT 202, and this is the one place that distinction is not about
            # GitHub's retry behaviour: the delivery id is the primary key and the
            # replay guard both, so a request without one cannot be recorded at all.
            # Filing it under an invented id is §7.2 rule 2's refusal, one table over.
            return JSONResponse(
                status_code=400, content={"state": "no delivery id", "recorded": False}
            )

        # THE SIGNATURE BEFORE THE DISK. §5.1's "ham gövde, başka hiçbir şey yapılmadan
        # önce Postgres'e yazılır" now reads "ham gövde, imzası doğrulandıktan sonra ve
        # başka hiçbir şey yapılmadan önce". A request that fails the HMAC was never
        # GitHub's: GitHub retries nothing about it, `redecide` re-runs only rows with
        # `signature_ok = true`, and `sweep_forged` deleted it after three days — so the
        # row bought nothing and cost `MAX_BODY_BYTES` of disk per invented delivery id,
        # on the volume that holds the ledger, to anyone with `curl`.
        # The HMAC is a pure function over bytes already in memory. `handle()` keeps its
        # own step 2 for the callers that reach it without this route.
        #
        # AND THE JOURNAL LINE BELOW IS THE ONLY RECORD A FORGED REQUEST LEAVES, now that
        # none of the three reaches a row: a `webhook_secret` rotated without updating
        # `.env` turns every REAL GitHub delivery into this same 401, silently, and an
        # operator staring at a quiet panel needs the box's own stderr to tell "nobody is
        # sending" from "everybody is being refused" — nothing else here will say it.
        if not verify_signature(settings.webhook_secret, body, signature):
            print(
                f"diffox: delivery {delivery_id} ({event}) failed signature verification; "
                f"{len(body)} body byte(s) refused, nothing written",
                file=sys.stderr,
            )
            return JSONResponse(
                status_code=401,
                content={"delivery": delivery_id, "state": STATE_FORGED, "recorded": False},
            )

        # The database work runs in a worker thread: `psycopg` is synchronous, and a
        # blocking call on the event loop would stall every other delivery arriving at
        # the same instant — which, on a 10-second budget shared by every tenant, is how
        # one slow statement becomes many lost reviews.
        decision = await run_in_threadpool(
            _run, delivery_id, event, signature, body
        )
        return JSONResponse(
            status_code=decision.http_status,
            content={"delivery": delivery_id, "state": decision.state},
        )
