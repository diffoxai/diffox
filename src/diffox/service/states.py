"""The vocabulary of `webhook_deliveries.state`: one value per decision, in one module.

WHY IT IS A MODULE OF ITS OWN AND NOT A BLOCK IN `webhook.py`. Three modules read these
strings — the front door writes them, `queue` claims on one of them, `reconcile` counts
the ones that mean "unfinished" — and a string retyped in three modules is three strings
that drift. They lived in `webhook.py` and `queue.py`, and `reconcile.py` reached back
for them across two modules.

🔴 AND THAT REACH TOOK THE WHOLE TEST SUITE OFF CI. `webhook.py` imports psycopg,
fastapi and starlette at module scope; CI installs `--extra dev` and NOT `--extra
service`. So `from diffox.service.webhook import STATE_PENDING` inside `reconcile.py`
turned `test_reconcile.py` — the one module in that package that
deliberately carries no `importorskip`, because its fake-client half is exactly what
should run on a machine with no database — into a COLLECTION ERROR, and pytest aborts
the entire run on one of those. Measured in an environment built the way both CI test
jobs build one (`uv sync --locked --extra dev --no-editable`, no `service` extra):
`pytest --collect-only tests` answered `3111 tests collected, 1 error` and
`Interrupted: 1 error during collection`, so NONE of them ran. The constants are three
strings; the dependency they created was a web server.

SO THIS MODULE IMPORTS NOTHING, and that is the property, not an accident of
its current contents.

WHAT IT IS NOT: a state MACHINE. There is no transition table here and no validator,
because the transitions are the eight steps of §5.1 and they live where they run. What
this file owns is the vocabulary — and `schema.sql` owns the column's CHECK, which is
what actually refuses a value outside it.
"""
from __future__ import annotations


#: 🔴 THE STATE A ROW IS BORN IN, AND NO WORKER MAY CLAIM IT. Step 1 writes the raw body
#: and COMMITS it before a single check has run, so between that commit and the decision
#: eight steps later there is a committed, unlocked row that nothing has verified. While
#: that row was born `pending`, `queue.claim_next` — which verifies nothing about a row
#: and takes any `pending` one — handed exactly it to a worker: a delivery about to be marked `forged`, `not_allowed`,
#: `capped`, `bot_loop` or `duplicate`, reviewed on our bill before the front door had
#: said no. And the refusal could then not be written: the settling UPDATE below queues
#: behind the worker's row lock, a claim is held for the length of a review and
#: `STATEMENT_TIMEOUT_MS` is five seconds, so the handler answered 503 — which teaches
#: GitHub the delivery failed — and logged the delivery as left UNRECORDED while a worker
#: was reviewing it. Reproduced against a real PostgreSQL 16 before it was closed. (That
#: log line no longer says UNRECORDED — measured false five times in six; `webhook._run`
#: carries the correction. What is described here is unchanged.)
#:
#: So a row is born here and steps 6 and 8 PROMOTE it to `pending`; every other exit
#: settles it into a decided state.
#:
#: 🔴 "A HANDLER THAT DIES MID-WAY LEAVES `received`, WHICH IS RECORDED AND NOT LOST:
#: TASK 6'S RECONCILIATION SCAN READS IT AS WHAT IT IS" STOOD HERE AND WAS FALSE OF BOTH
#: HALVES. `reconcile` asked guid PRESENCE and never state, so the row was read as
#: recorded and reported nowhere; `queue.claim_next` walks `pending`, so no worker could
#: take it; and step 1's replay short-circuit answered `replay` to the manual
#: re-delivery that is §5.1's only recovery. Recorded, unreachable and invisible at once.
#: Two things now make the sentence true rather than aspirational: step 1 RE-ENTERS §5.1
#: when a replay finds `received`, and `reconcile.scan_stranded` counts these rows by
#: state with an age beside them.
STATE_RECEIVED = "received"

#: There is work left to do — a review to run, a verdict to write — and a worker claims
#: it. WRITTEN BY THE HANDLER AND NEVER BY THE INSERT: it is the promotion at the end of
#: §5.1's steps, so a `pending` row is one every check above it has already passed.
#:
#: 🔴 THIS COMMENT READ "The state a row is BORN in, so a handler that decides nothing
#: leaves the row claimable, which is the safe direction: an unhandled delivery is
#: visible work rather than a silent drop" UNTIL THE WINDOW ABOVE WAS MEASURED. The
#: safe-direction argument is true of a handler that decides nothing in one transaction
#: and false of eight steps that decide something a committed round trip at a time — what
#: it actually bought was a claimable row for every delivery, from the moment the body
#: landed until the moment it was refused.
STATE_PENDING = "pending"

#: The signature did not verify. The row keeps `signature_ok = false` beside it, which
#: is a different fact from the NULL it was born with: "we looked and it was forged"
#: against "we have not looked yet".
STATE_FORGED = "forged"

#: Our own comment, arriving back at us (§5.2).
STATE_BOT_LOOP = "bot_loop"

#: The installation is not on the allowlist — `pending`, `blocked`, or no row at all.
STATE_NOT_ALLOWED = "not_allowed"

#: AN ALLOWED ACCOUNT'S REVIEW, HELD AT THE DOOR FOR ITS OWN ANTHROPIC KEY (step 6 of the own-key program): the account stores none (`records.held_back` answers `no_key`), so nothing is queued, cloned or paid for, and
#: the pull request is told once by a worker (`KIND_NO_KEY_NOTICE`). `not_allowed`'s shape and for its reason — the body is
#: kept whole (`records.FORGETTABLE_STATES` leaves it out), and `records.release_waiting` reads both states, so storing the
#: key releases each pull request's newest reviewable head (`records.release_onto_own_key`). Its own state and not
#: `not_allowed`, because "the operator has not let this account in" and "the account has not added its key" are two facts
#: an operator acts on differently, and a count of one must not read as the other.
STATE_NO_KEY = "no_key"

#: A `pull_request` delivery from OUTSIDE the repository's trust boundary: the head lives
#: in another repository (a fork, or a fork that is gone) and the author's
#: `author_association` is not in `webhook._MAY_SPEND`. Recorded, never queued. Not
#: `no_trigger`: "nothing to do" and "somebody who may not spend this customer's money
#: asked for a review" are two facts, and the second is what a customer asking why a pull request
#: was not reviewed needs to read. Before this state existed any GitHub account could
#: drain an installation's balance by opening fork pull requests against a public
#: repository the App is installed on.
STATE_OUTSIDER = "outsider"

#: The payload names no installation, so there is nobody to check against and nobody to
#: bill. Distinct from `not_allowed` on purpose: "we asked and the answer was no" and
#: "there was nothing to ask about" are two facts, and one state for both is the
#: record-of-the-wrong-thing class this repository pays for most often.
STATE_UNKNOWN_INSTALLATION = "unknown_installation"

#: An installation lifecycle event (§4.2's fourth row), applied to the `installations`
#: table BY THE FRONT DOOR and needing no worker.
#:
#: 🔴 NOT `no_trigger`, AND THE DIFFERENCE IS THE WHOLE POINT OF HAVING STATES. Until
#: this state existed, `installation` deliveries settled as `no_trigger` — "recorded, and
#: nothing to do" — which was true of the code and false of the design: `remember_
#: installation` and `forget_installation` had been built and CALLED BY
#: NOTHING. The consequence was circular and only visible in production: a new customer's
#: `installation` event was refused by the allowlist for having no row, and the function
#: that would have written that row never ran. An operator reading `no_trigger` had no
#: way to tell "an event we ignore" from "the moment somebody became a customer".
STATE_INSTALLATION_RECORDED = "installation_recorded"
#: A `pull_request.closed` delivery for a pull request this service HAD reviewed: the
#: front door stamped `reviews.merged_at` / `reviews.closed_at` on every row of that pull
#: request and settled the delivery here. Written by the front door and never by a
#: worker, for `installation_recorded`'s reason — one UPDATE on the connection already
#: open, costing no token, no clone and no model — so it sits BEFORE the allowlist and
#: the daily cap, which would otherwise settle a customer's merges as `capped` on any
#: busy day. A closed pull request this service never reviewed has no row to stamp and
#: is `no_trigger`, exactly as it was before this state existed.
STATE_MERGE_RECORDED = "merge_recorded"

# --- WHAT a delivery is, which is a different axis from what STATE it is in ----------
#
# 🔴 THEY LIVE HERE AND NOT IN `webhook.py` BECAUSE THE WORKER HAS TO READ THEM. The
# front door decides the kind and writes it to `webhook_deliveries.kind`; the handler
# dispatches on it, and a handler importing `webhook` would pull fastapi and starlette
# into a worker that serves nothing. `webhook` re-exports them, so its own callers are
# untouched.
#
# Moved on 2026-08-26, when the handler was found not to read `kind` at ALL: every
# verdict delivery was processed as a review — cloned, spawned and PAID FOR — and then
# failed. Three of them, five attempts each, in production.

#: A `pull_request` event that queues a review, with the four identity columns in hand.
KIND_REVIEW = "review"

#: An `@`-mention asking for a review (§5.4's one `issue_comment` that MAY queue one).
#: It carries NO head SHA, so it is not the same thing as `KIND_REVIEW` and must not be
#: rendered as one.
KIND_MENTION = "mention"

#: A mention that NAMES THE PRODUCT — `@diffoxai ultra review` (the design's §3, 2026-10-05). The same job
#: as `KIND_MENTION` with one fact more, and that fact is why it is a kind and not something a worker works
#: out: the front door read the comment with the App's handle in hand, and the handle is in no column
#: (`webhook._Route`), so a worker reading the comment again could answer differently — with no handle it
#: would turn the command into a plain review without a word. A worker that does not know this kind (code
#: from before it, after a rollback) reviews it as a mention: `handler.review_delivery` lets an unknown kind
#: through to `review()`, which runs the lesser product and never the dearer one. Its PRICE is the lesser one
#: too unless an attempt under this code already charged the review — `records.settle_price` does not restate
#: a charge that was taken.
KIND_MENTION_ULTRA = "mention_ultra"

#: `verdict` WAS A KIND AND IS NOT ONE ANY MORE. The `/fp`, `/wontfix` and `/fixed`
#: grammar left the product on 2026-09-05: it was advertised under every finding in five
#: languages and nobody was going to use it. Rows already filed under `'verdict'`
#: stay in `webhook_deliveries` — the column is plain `text` with no constraint, so they
#: read back unharmed — and the `outcomes` they wrote (from 2026-08-26) stay too.
#: Nothing here names the value because nothing routes it any more.
#: A `pull_request.closed` delivery whose pull request MERGED and had findings this
#: service anchored: a worker fetches each anchored file at the review's head and at
#: the merge commit and records, per finding, whether the flagged lines changed
#: (`findings.at_merge`, `service/merged.py`). Two reads per file with the
#: installation's token and no model; queued only for an allowed installation, because
#: even a read on a stranger's behalf is spend. Stamped first, queued second: the
#: timestamps are written by the front door whether or not a worker ever looks.
KIND_MERGE = "merge"
#: THE GATE SAYS HELLO, ONCE. A pull request that arrives for a `pending` installation is
#: refused at the front door and nothing on GitHub says why — the first thing a new
#: customer sees of the product is silence. So the front door queues ONE row of this
#: kind per installation (`greet:<installation id>`, the refused delivery's own bytes as
#: its body) and a worker posts a single comment on that pull request: installed, not
#: started, sign in to top up. Once per installation, ever — `installations.greeted_at`
#: and the row's id both say so — because a comment on every waiting pull request is the
#: flooding CLAUDE.md refuses.
KIND_GREET = "greet"
#: THE GATE DECIDES, ONCE, AWAY FROM THE FRONT DOOR. With `Settings.open_signup` on, a
#: stranger's `installation.created` is not settled but queued as one row of this kind
#: — the delivery's own bytes — and a worker asks GitHub how old the installer's
#: account is, then either admits the installation (`records.approve`: the signup
#: credit once per person, a zero meter otherwise) or leaves it `pending` for the
#: operator with `installations.gate_verdict` saying why. Its own kind because the
#: question needs a token and a GitHub call, which the front door's ten seconds do not
#: allow, and because a lookup that fails must fail like work — retried, then `failed`
#: — and never like a verdict.
KIND_ADMIT = "admit"
#: THE CAP SAYS SO, ONCE A DAY PER PULL REQUEST. A delivery refused at the front door
#: for the daily cap is settled `capped` and — until 2026-09-05 — nothing on GitHub said
#: so: the status and the notice that name the cap live on the WORKER's path, which a
#: front-door refusal never reaches. Measured on this repository's own day: 100 `reviews`
#: rows, 77 engine runs, 22 refusals in three hours and a thread that simply went quiet.
#: So the front door queues ONE row of this kind per pull request per day
#: (`capped:<installation>:<repo>:<pr>:<day>`, the refused delivery's own bytes as its
#: body), and a worker writes the status row and the notice comment. The front door
#: itself may not: it has ten seconds and no token.
KIND_CAPPED_NOTICE = "capped_notice"
#: THE KEY SAYS SO, ONCE PER PULL REQUEST. A review the front door held for the account's own key (`STATE_NO_KEY`) is told on
#: its pull request by a worker, `KIND_CAPPED_NOTICE`'s reason: the door has ten seconds and no token. One row per pull
#: request, ever (`no_key:<installation>:<repo>:<pr>`, the held delivery's own bytes as its body, `records.queue_no_key_notice`),
#: and the note's own marker keeps it to one comment (`comment.post_notice`): a status row on that head in state `success`
#: (`d.no_key`) and the note (`notice_body("no_key")`). No clone and no model: the job writes no `reviews` row.
KIND_NO_KEY_NOTICE = "no_key_notice"
#: A COMMENT THAT ASKS TO PUBLISH A HELD FINDING — `@diffox publish all` / `@diffox publish
#: 2 5`. The command retired on 2026-09-23 with the fold whose rows it numbered; a worker
#: answers it with the console's address and publishes nothing. Its own kind still, and
#: still routed BEFORE the mention rule: summaries posted before that day teach it, and the
#: same comment read as a mention would buy a paid review.
KIND_PUBLISH = "publish"
#: A COMMENT THAT ASKS DIFFOX TO RESOLVE ITS OWN OPEN THREADS — `@diffoxai resolve` (2026-12-04). A worker lists the pull
#: request's review threads, resolves every unresolved one whose first comment is the App's own, and answers with one line
#: (`handler._resolve_command`, `service/resolving.py`). No clone, no model, no `reviews` row, no charge; so the key hold
#: and the daily cap do not refuse it (`webhook._NOT_REVIEW_WORK`) and the pull request's ceiling never sees it. Routed
#: after the retired publish command and BEFORE the mention rule: until it existed, the same comment was a mention and
#: bought a full review — a customer typed it in the first week of December 2026.
KIND_RESOLVE = "resolve"
#: A THREAD OF OURS SOMEBODY RESOLVED OR OPENED AGAIN (2026-12-16): the redrawn comment moves its finding to the closed
#: fold or back (`page.regroup`, `handler._redraw_page`). A summary is otherwise rewritten only by a round, and a reader
#: who closed a finding they judged out of scope read "1 open finding" until the next push. No clone, no model, no
#: `reviews` row and no charge, so the key hold and the daily cap do not refuse it (`webhook._NOT_REVIEW_WORK`). Our own
#: resolves queue nothing at the front door: a round's fixed check is drawn by that round, and the resolve command queues
#: a redraw of its own (`records.queue_redraw`).
KIND_REDRAW = "redraw"
#: THE HEAD THAT REPLACED A MOVED ONE, IN TWO JOBS. A review whose head a force-push took
#: away ends without a comment, and until 2026-09-14 that ending ASSUMED the replacing head
#: had a delivery of its own. Once it had none that reviewed anything: the
#: `ready_for_review` carried the head the force-push removed in the same second, and the
#: new head got no status, no comment and no review.
#:
#: So the ending asks nothing and queues a `hand_on` row (`identity.hand_on_id`, naming the
#: head that was left; the moved delivery's own bytes as its body). A worker takes it and
#: asks GitHub where the pull request stands; for an open, non-draft pull request whose head
#: no delivery has filed, it files that head and queues a `follow_head` row
#: (`identity.follow_up_id`), which reviews it as any automatic review. The question is a job for `KIND_ADMIT`'s reason: it needs a
#: token and a GitHub call, and a lookup that fails must fail like work — retried, then
#: `failed` — and never like a verdict.
#: `test_a_head_that_replaced_a_moved_one_is_reviewed.py` holds both.
KIND_HAND_ON = "hand_on"
KIND_FOLLOW_HEAD = "follow_head"
#: THE BASE BRANCH CHANGED UNDER A REVIEWED HEAD, AND THE CHECK SAYS SO — REVIEWING NOTHING. A
#: `pull_request.edited` whose `changes` names `base` brings no commit (`webhook.TRIGGERING_PR_ACTIONS` says why it is
#: no review), so until the next push the review made against the OLD base stood as the pull request's `diffox` check:
#: an author could open a pull request into a branch whose rules they wrote, take its clean review there, and retarget
#: to `main` without pushing. The front door queues the delivery itself as a row of this kind — no `reviews` row, no
#: cap, nothing charged — and a worker reads where the pull request stands now: a head whose published review was made
#: against another base gets the approved sentence on its `diffox` row (`d.base_changed`), still `success`, and a base
#: changed back to the one the review was made against gets the review's own row back (`handler._base_changed`). Since
#: 2026-10-26: the sentence promises the next push a review only where one is not known to be refused
#: (`handler._base_changed_line`), and a review a command bought of the head has its own row marked the same way, by
#: its own base.
#: A HEAD WHOSE REVIEW HAS NOT PUBLISHED YET IS THAT REVIEW'S TO MARK: it reads the base beside its freshness check and
#: says the same sentence itself (`handler._review_in`), so the order the two are handled in decides nothing.
#:
#: 🔴 A WORKER THAT DOES NOT KNOW THIS KIND REVIEWS IT, AND PAYS FOR IT. Code from before it — after a rollback — lets
#: an unknown kind through `handler.review_delivery` to `review()`, whose refusals did not name it then: the head the
#: retarget's body names is cloned, reviewed and charged unless it already carries a published review, and the front
#: door queued every retarget — a draft's, a dependency bot's, a stranger's fork's. So a rollback past the release that
#: added it settles these rows first (the deploy runbook, "Sürümler ve geri dönüş"); and from that release on,
#: `review()` reviews only `REVIEWED_KINDS` below, so the next kind added is refused by a rolled-back worker instead.
KIND_BASE_CHANGED = "base_changed"

#: THE REVIEWS NOBODY ASKED FOR BY NAME — a push, an opened or ready pull request, and the
#: follow-up a moved head hands on — and so the only ones a newer push may stand in for
#: (`queue.newer_push`, `handler._superseded`: the running round is waited for, and then only
#: the newest push is reviewed). A mention is a person asking about the
#: pull request as it stands, and is never on this list: it waits its turn like any delivery
#: and is then reviewed. ONE TUPLE FOR THE GATE AND THE QUERY, because the handler asks "is
#: this one automatic" and the queue asks "is a newer automatic one waiting", and two lists
#: for one question are a gate and its value searching two sets.
AUTOMATIC_REVIEW_KINDS = (KIND_REVIEW, KIND_FOLLOW_HEAD)

#: THE KINDS `handler.review` REVIEWS, AND NO OTHER: the automatic two, the two mentions, and a row with no kind —
#: `records.release_waiting` promotes a refused `pull_request` delivery without writing one. AN ALLOWLIST, and since
#: 2026-10-26 (`KIND_BASE_CHANGED`'s note says why): `review_delivery` hands `review()` every kind it does not route,
#: and a list of the kinds to REFUSE names only the kinds its code knew — so under one, a row of a kind added later and
#: met after a rollback is cloned, reviewed and charged. Read against this list it is refused before anything is
#: spent, on every attempt, and the queue ends it `failed` with that refusal as its error.
REVIEWED_KINDS = (None, *AUTOMATIC_REVIEW_KINDS, KIND_MENTION, KIND_MENTION_ULTRA)

#: THE REPO DIARY'S JOBS (`diary.py`): a push, a pull request, a settle, a start, a backfill chunk and a summary. They ride the
#: delivery queue beside the reviews. A free worker takes a waiting review before a waiting diary job, inside one
#: installation (`queue._CLAIM`'s order) and across installations (`queue._PENDING_TIERS`); a job that is
#: already running is not pre-empted. Pinned by `test_queue.py::test_review_work_is_claimed_before_older_diary_work`
#: and `::test_an_installation_with_review_work_is_offered_before_an_older_diary_only_one`. NONE OF THEM IS IN `REVIEWED_KINDS`, which is the point of that being an
#: allowlist: a worker from before the diary that meets one refuses it before anything is spent.
KIND_DIARY_PUSH = "diary_push"
KIND_DIARY_PR = "diary_pr"
KIND_DIARY_SETTLE = "diary_settle"
KIND_DIARY_START = "diary_start"
KIND_DIARY_BACKFILL = "diary_backfill"
KIND_DIARY_SUMMARY = "diary_summary"
DIARY_KINDS = (
    KIND_DIARY_PUSH,
    KIND_DIARY_PR,
    KIND_DIARY_SETTLE,
    KIND_DIARY_START,
    KIND_DIARY_BACKFILL,
    KIND_DIARY_SUMMARY,
)

#: "IS THIS ROW A DIARY JOB", WRITTEN ONCE (a SQL fragment over `webhook_deliveries.kind`; it needs `%(diary)s`, bound to
#: `list(DIARY_KINDS)`). `kind IS NOT NULL AND` matters: a NULL kind is a review (`REVIEWED_KINDS`) and `NULL = ANY(...)`
#: is NULL, which is neither true nor false. Its readers: `queue._CLAIM`'s order and the fairness walk (review work
#: first), `records.set_status`'s block (`NOT IS_DIARY`: what a block refuses) and `metrics.deliveries` (review lateness
#: apart from the diary's). It lives here, which imports nothing, for `NOT_WAITING`'s reason below.
IS_DIARY = "(kind IS NOT NULL AND kind = ANY(%(diary)s::text[]))"

#: THE CONSOLE'S JOBS (`ask_job.py`): a question somebody typed into the console and is waiting on. They ride the delivery
#: queue BEHIND THE REVIEWS AND AHEAD OF THE DIARY — the build plan's promise (2026-11-05: "bir PR incelemesini asla
#: bekletmez"), and a person watching the page is not a backfill. A RUNNING one holds seats of its own: its
#: installation's (`queue.CONSOLE_SLOT`) and one of the fleet's (`queue.CONSOLE_FLEET_SEATS`). So it never holds a seat a
#: review asks for, and the fleet runs only that many questions at once. NOT IN `REVIEWED_KINDS`, for the diary's reason
#: above.
KIND_CONSOLE_ASK = "console_ask"
CONSOLE_KINDS = (KIND_CONSOLE_ASK,)

#: "IS THIS ROW A CONSOLE JOB", `IS_DIARY`'s twin: needs `%(console)s`, bound to `list(CONSOLE_KINDS)`.
IS_CONSOLE = "(kind IS NOT NULL AND kind = ANY(%(console)s::text[]))"

#: THE CONSOLE'S SECURITY SCANS (`scan_job.py`, build plan part 2): one repository's commit read by three deterministic
#: checks, and the job that queues one per repository of an installation. BEHIND THE QUESTIONS AND AHEAD OF THE DIARY,
#: and one at a time across the fleet
#: (`queue.SCAN_FLEET_SEATS`): a scan takes seconds to minutes and osv-scanner reached 924 MB on one repository (D4b).
#: NOT IN `REVIEWED_KINDS`, for the diary's reason above.
KIND_CONSOLE_SCAN = "console_scan"
KIND_CONSOLE_SCAN_START = "console_scan_start"
#: THE CONSOLE'S CODE SCAN (`code_scan_job.py`, build plan part 3): a model reading one repository's commit for exploitable
#: flaws, two or three minutes measured. A SCAN, so it waits in the scans' tier and takes the fleet's one scan seat:
#: the rule "one scan at a time on the box" is about scans, and this is one.
KIND_CONSOLE_CODE_SCAN = "console_code_scan"
SCAN_KINDS = (KIND_CONSOLE_SCAN, KIND_CONSOLE_SCAN_START, KIND_CONSOLE_CODE_SCAN)

#: "IS THIS ROW A SCAN JOB", with the kinds written into the SQL rather than bound: they are this module's own constants
#: (lower case and `_` only, asserted below), and a literal leaves every statement that reads `CLAIM_TIER` with the
#: parameters it already binds.
IS_SCAN = "(kind IS NOT NULL AND kind IN (" + ", ".join(f"'{k}'" for k in SCAN_KINDS) + "))"
assert all(k.replace("_", "").isalpha() and k.islower() for k in SCAN_KINDS), "a scan kind must be safe as a SQL literal"

#: THE CLAIM'S TIERS AS VALUES, lowest first: review work (a NULL kind included, `IS_DIARY` says why), the console's
#: questions, the console's scans, the diary's. `CLAIM_TIER` below is written from them and `queue.claim_next_fairly`
#: walks `CLAIM_TIERS` in this order.
TIER_REVIEW, TIER_CONSOLE, TIER_SCAN, TIER_DIARY = 0, 1, 2, 3
CLAIM_TIERS = (TIER_REVIEW, TIER_CONSOLE, TIER_SCAN, TIER_DIARY)

#: WHERE A ROW STANDS IN THE CLAIM'S ORDER, WRITTEN ONCE (one of `CLAIM_TIERS`). Needs `%(diary)s` and `%(console)s`. Its
#: readers: `queue._CLAIM`'s order, the fairness walk's candidates (`queue._PENDING_TIERS`, one per installation and tier,
#: every installation's tier before the next tier) and `metrics` (review lateness is tier 0's alone, so a question waiting
#: behind a review is not read as a late review). Pinned by
#: `test_queue.py::test_a_console_question_waits_behind_reviews_and_ahead_of_the_diary`.
CLAIM_TIER = (f"(CASE WHEN {IS_DIARY} THEN {TIER_DIARY} WHEN {IS_CONSOLE} THEN {TIER_CONSOLE} "
              f"WHEN {IS_SCAN} THEN {TIER_SCAN} ELSE {TIER_REVIEW} END)")

#: A ROW'S OWN "NOT YET", WRITTEN ONCE (a SQL fragment over `webhook_deliveries.not_before`). NULL is no wait, which is
#: every review's value; a row stops waiting by itself when the time passes. EVERY READER SEARCHES THE ONE SET IT NAMES:
#: `queue._CLAIMABLE` (what a worker may take), `reconcile.STRANDED_PREDICATE` (what counts as stuck, and so what İş
#: kuyruğu's El atılacak, its Bekleyen and the sidebar's count hold), `metrics.deliveries` (what counts as late),
#: `metrics.queue_list` (the row it draws as waiting its time) and `metrics.work_ids` (what a worker could hold). A row
#: one of them called waiting and another called due is a count beside a list that disagree. It lives here, which
#: imports nothing, because `reconcile` must not import `queue`'s dependants and `metrics` imports neither.
NOT_WAITING = "(not_before IS NULL OR not_before <= now())"

#: THE KINDS "YENİDEN DENE" REFUSES (`queue._REQUEUE`, and `admin_queue.requeue_form` draws no button for them): a repo
#: diary backfill chunk. Put back in the queue, a chunk of a backfill that ended `failed` reads a run that is no longer
#: live, answers `diary_jobs._idle` and is released `done` — the button would settle it without running anything and
#: erase the `last_error` that said why it stopped. A backfill runs again one way, `diary_jobs._rewind_and_queue`,
#: which a diary-branch flip reaches (the hourly resume takes only a `stopped` one); no operator door reaches it. Found
#: in the review of the v0.110 merge into premium panels S4.
NOT_REQUEUED_KINDS = (KIND_DIARY_BACKFILL,)

#: The daily cap for this installation is already spent (§5.4, second layer).
STATE_CAPPED = "capped"

#: Recorded, and nothing to do: `synchronize`, a draft, an action or an event this
#: service does not act on. NOT an error and NOT a failure — the body is stored, which
#: is the entire point of recording a delivery we will not act on: whole for
#: `records.BODY_KEPT_DAYS`, then as the fields an admission still asks of it
#: (`records.forget_old_bodies`), because a close settled here is what keeps a waiting
#: pull request from being released after it merged.
STATE_NO_TRIGGER = "no_trigger"

#: The `reviews` UNIQUE refused the insert: this pull request already has a review at
#: this head SHA (§5.4(1)). The close-and-reopen cost attack ends here.
STATE_DUPLICATE = "duplicate"

#: NEVER STORED, and it is the answer when the database did not answer INSIDE the bound:
#: `statement_timeout` cancelled a statement, or the connect itself timed out. There is
#: no row to put it in — the failure is that the row could not be written — so it exists
#: only in the response and in the log line `_run` emits.
STATE_DB_TIMEOUT = "db_timeout"

#: NEVER STORED. The database could not be reached or the connection died mid-request,
#: which is a DIFFERENT fact from "it was too slow" and is separated for the reason this
#: repository names most often: an operator who cannot tell them apart tunes the wrong
#: thing. A slow database is a capacity problem; an unreachable one is a network or a
#: credential problem.
STATE_DB_UNAVAILABLE = "db_unavailable"

#: NEVER STORED. It is the answer to a delivery whose row already exists, and the
#: existing row keeps whatever state its first pass decided — overwriting it would let a
#: replay rewrite the history of the delivery it is a replay OF.
STATE_REPLAY = "replay"

#: A worker is holding this row RIGHT NOW. It is written inside the claiming transaction
#: and is therefore invisible to every other connection until that transaction commits —
#: which means it is not what keeps a second worker off the row (the lock is). What it is
#: for is the reader: a row that says `claimed` names its holder in `claimed_by`, and
#: `state` never has to be inferred from the absence of something.
STATE_CLAIMED = "claimed"

#: The work is finished and the row is not work any more.
STATE_DONE = "done"

#: 🔴 TERMINAL. The attempt budget is spent and no worker will claim this row again;
#: `last_error` is the only account of why, which is why `Outcome.failed` refuses a
#: reason that says nothing. Distinct from `webhook`'s refusal states on purpose: those
#: are decisions the front door made about a delivery, and this is work that was tried
#: and did not finish. One state for both would make a capped installation and a broken
#: clone read alike.
STATE_FAILED = "failed"
