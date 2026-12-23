"""What the service refuses to start without, and what it refuses to say about it.

TWO DEFAULTS HERE DIFFER FROM THE CLI'S ON PURPOSE, and each one carries its
reason rather than a preference. They are not the same KIND of reason, and saying
so is the point: the tier is a measurement, the language is a product decision that
a measurement would not have settled.

* **`default_lang` is `en`, and the CLI's is `tr`** (`comment/i18n.py::DEFAULT`).
  That default was asked for by this repository's own reader and is documented in
  its own module as a placeholder for a per-installation setting. Carried into a
  hosted service unchanged it would send a stranger's pull request a Turkish
  review and report no error at all — the silent-fallback shape `CLAUDE.md` calls
  a record of the wrong thing. `en` is the beta default and the `installations`
  table's `lang` column is what overrides it (design §7.1). The PROCESS
  ENVIRONMENT is not an override: one shell variable cannot be right for two
  tenants served by one worker, and `PROOFREAD_LANG` reaching this dataclass
  would make a per-installation column decorative. Nothing here reads it.

* **`service_tier` is `None`, i.e. standard, and never `flex`.** Flex is half
  price when the capacity exists and on 2026-08-18 it did not: a retry probe
  recorded 14 of 14 lens calls served by standard after two refused
  flex attempts, ~100% `503 UNAVAILABLE`. Turning it off measured 1.90x faster at
  unchanged cost, the refused calls having produced no tokens to pay for. The
  second reason is the one that outlives that outage: an unstamped tier is why
  every dollar figure in this project's history was wrong twice over — the shipped
  arm read $0.20604/PR measured under flex against $0.29964 repriced at standard,
  1.67x apart, for a policy nobody had chosen. A hosted price needs a tier that
  was decided rather than inherited.

WHAT THE ERROR MAY SAY. `ConfigurationError` names variables and never values.
`CLAUDE.md`: `.env` must never be printed, and no masking is acceptable — a
`sed`-based mask leaked a live token because not every line is `KEY=value`. A
configuration error that echoes the value it rejected is that same leak with
better manners, and it lands somewhere worse: a startup crash goes to a log
aggregator, so the secret outlives the process that held it. This module reads
`os.environ` and asks it whether a name is present; it never reads a file for its
contents.

AND THE ERROR IS NOT THE PRINTING PATH THAT MATTERS MOST — `Settings` IS. The
paragraph above hardened the one object that carries no secret and left printable
the one that holds all of them: a dataclass generates `__repr__` over its fields,
`str()` falls through to it, and every route named there ends at that repr rather
than at `ConfigurationError`. So the two secret-bearing fields are `repr=False`,
and `_usable` refuses a present-but-empty variable, because the deployment
mistake that exports a name with nothing behind it is the one this gate exists
for.
"""
from __future__ import annotations

import os
import re
import sys
import urllib.parse
from dataclasses import dataclass, field
from typing import Optional

from diffox import naming
from diffox.service import products

#: The three the service cannot invent, in the order a deployment sets them.
#: Named here rather than inline so the error and the reader see one list — where
#: the same derivation is written by hand in several places, the duplication is
#: the defect.
_REQUIRED = ("DATABASE_URL", "GITHUB_WEBHOOK_SECRET", "GITHUB_APP_ID")

#: What an operator types to mean OFF. Anything else — including a typo — means ON.
_OFF = frozenset({"0", "false", "no", "off"})
#: The words that OPEN a door, for a switch whose safe reading is closed — see
#: `Settings.open_signup` for why it cannot share `_OFF`'s polarity.
_ON = frozenset({"1", "true", "yes", "on"})

#: The default reason, and it names BOTH states the required gate rejects. A
#: name absent from the environment and a name exported empty — `docker run -e
#: DATABASE_URL`, a compose file interpolating an unset outer variable, an empty
#: Secret Manager value — are two states with one fix, so they share one sentence
#: rather than splitting the single raise this class exists to keep single. What
#: the message may never do is claim only ONE of them: "not set" said of a name
#: an operator can see in `env` sends them looking for the wrong thing.
_NOT_USABLE = "not set, or set to an empty value"


class ConfigurationError(Exception):
    """A required variable is absent. Carries names; carries no values, ever.

    Takes one or more names, so `ConfigurationError("DATABASE_URL")` reads as it
    does at every call site, and `load()` can still report EVERY missing variable
    in one raise. Reporting only the first turns a three-variable deployment
    mistake into three restarts, and the whole point of failing at startup is to
    fail once with the answer in it.

    `reason` exists so a variable that IS set and cannot be USED — a cap that is
    not a number — arrives as this exception rather than as whatever the parser
    raised. It is a fixed sentence chosen at the call site and never a formatted
    one: the moment a reason can carry an argument, the argument is the value,
    and the rule above becomes a convention instead of a property.
    """

    def __init__(self, *names: str, reason: str = _NOT_USABLE) -> None:
        self.names: tuple[str, ...] = tuple(names)
        self.reason = reason
        # Parenthesised deliberately. Without them this is still correct — `+`
        # binds tighter than a conditional expression — but a reader has to know
        # that to see it, and the one thing this message must never do is become
        # accidentally interesting.
        super().__init__(
            (reason + ": " + ", ".join(names))
            if names
            else "a required environment variable is not set"
        )


@dataclass(frozen=True)
class Settings:
    """Frozen: a worker serves many installations from one process, and a settings
    object that can be mutated mid-request is a tenant's configuration leaking into
    the next tenant's review. Per-installation values are columns, not fields here.
    """

    #: `repr=False` on the two fields that hold a secret, and on the path below.
    #: A dataclass generates `__repr__` over its fields and `str()` falls through
    #: to it, so EVERY printing path this module's docstring warns about ends
    #: here and not at `ConfigurationError`: a `logger.info("settings=%s", s)`, an
    #: f-string in a handler, a failing pytest assertion comparing two `Settings`
    #: (pytest prints both reprs into CI output), an error tracker capturing frame
    #: locals. `compare` is deliberately untouched — equality still reads every
    #: field, and only the DISPLAY drops them.
    database_url: str = field(repr=False)
    webhook_secret: str = field(repr=False)
    #: NOT hidden, and the exception is the point: an App id is the `iss` claim of
    #: a JWT and appears in GitHub's own URLs. It is also what keeps the repr worth
    #: printing at all, and it is what stops
    #: `test_the_repr_of_the_settings_carries_no_secret` passing for the wrong
    #: reason: a repr with nothing in it contains no secret either.
    app_id: str
    #: `Optional`, because the three above are what the service cannot start
    #: without and this one is what a REVIEW cannot run without — a different
    #: moment, and a different failure. Absent it is `None` and never `""`: an
    #: empty string is a path that exists as a value and fails as a file, which is
    #: the absent-key-read-as-value class `CLAUDE.md` names.
    app_private_key_path: Optional[str] = field(default=None, repr=False)
    default_lang: str = "en"
    service_tier: Optional[str] = None
    #: An INT with a default and deliberately not `None`. The rule that a missing
    #: measurement is `None` and never `0` is about things somebody measured; a cap
    #: is a policy, and `None` here would mean "no ceiling" — which is precisely the
    #: door design §5.4 closes, where a fork PR author with no credentials at all
    #: can reopen their own pull request to spend an allowlisted customer's budget.
    #: It is per installation per day.
    #:
    #: 🔴 IT WAS 50, A CHOSEN BETA FIGURE, AND IT WAS CUTTING REAL WORK. Read on the
    #: box 2026-09-08: dozens of deliveries had ended in `capped`, and this service's own
    #: busiest days had gone past 50 reviews — so the ceiling that exists to bound
    #: ABUSE was bounding use. A shield that stops the customer is not a shield.
    #: The figure is now above the measured peak by enough that no legitimate use meets
    #: it, which is what makes it a shield again rather than a quota.
    #:
    #: WHAT IT BOUNDS IS EXPOSURE, AND THE ARITHMETIC IS THE POINT. The bound is on
    #: reviews, not dollars, so what it costs depends on the price book and on what a
    #: review costs to run — both of which move, and both of which `metrics` already
    #: answers. That is why no dollar figure is written here: it would be a second copy
    #: of something computed elsewhere, and the copy is the one that rots.
    #:
    #: 🔴 THE DEPLOYMENT MAY OVERRIDE THIS, AND AN OVERRIDE MADE THIS NUMBER A GHOST.
    #: Until 2026-09-08 the box carried one and production ran a different ceiling from
    #: the one written here — read by BOTH spellings (`naming.PREFIXES`), recorded in no
    #: file, and invisible to the drift check, which compares unit files and cannot
    #: read an environment file (`CLAUDE.md`: never ask the file for its contents). So
    #: nothing could see the divergence.
    #:
    #: THE FIX IS NOT ONE AUTHORITY, AND SAYING SO WAS THIS COMMENT'S OWN OVERCLAIM —
    #: caught on review. `load()` still honours the override, because it is the
    #: break-glass that moves a ceiling without a release; an operator who read "this line
    #: governs", edited it and restarted would have kept running the old ceiling,
    #: silently, which is the very ghost this change set out to end. So this line governs
    #: UNLESS the box overrides it, and `_announced_cap` is what makes an override say so
    #: in the journal every time the service starts. The deploy runbook asks the
    #: box to carry none, and that announcement is how an operator checks that it does
    #: not — without reading the file.
    daily_review_cap: int = 500
    #: How many reviews ONE installation may have in flight at once.
    #:
    #: 🔴 ONE BY DEFAULT, AND THE DEFAULT IS THE SAFE HALF OF A TRADE-OFF THIS FIELD
    #: CANNOT SEE. With N workers and K here, one installation can hold K of N — so
    #: K >= N voids fairness entirely and one customer's burst takes the whole fleet.
    #: N lives on the box (`systemctl enable diffox-worker@1 @2 …`) and nothing here can
    #: read it, so the rule K < N is written in the deploy runbook and
    #: `worker.main` prints the K it is running with so an operator sees one half beside
    #: the other.
    #:
    #: 🔴 ZERO MEANS NO CEILING, AND THAT REVERSES WHAT THIS COMMENT SAID. It read "an
    #: operator who wants no fairness can set K to the fleet size deliberately rather than
    #: by typing 0" — and setting K to the fleet size is exactly what breaks when the fleet
    #: changes: N went 3 -> 6 on 2026-09-01 and a K left at 3 would have RESERVED three
    #: workers again, the reservation returning without anyone deciding it. Zero cannot
    #: drift with N, which is the whole reason it is now a legal value.
    #:
    #: The operator chose it against a measurement rather than a preference: ONE
    #: installation, 351 reviews, so every reserved slot protected a customer who does not
    #: exist.
    #:
    #: A DEPLOYMENT FIGURE AND NOT A TENANT PREFERENCE, the same line `suggest_fixes`
    #: draws below: one worker serves many installations, so a per-tenant allowance is a
    #: COLUMN and a billing decision, not an environment variable. That column is the
    #: next step and is deliberately not this one.
    reviews_in_flight_per_installation: int = 1
    #: Whether a published finding may carry a ```suggestion``` block.
    #:
    #: A DEPLOYMENT KILL SWITCH AND NOT A TENANT PREFERENCE — the same line this file
    #: draws for `PROOFREAD_LANG`, which it ignores on purpose because one worker serves
    #: many installations and a per-tenant choice is a COLUMN. What this is instead is
    #: the lever that turns the feature off for everyone without shipping code, which a
    #: stage that puts CODE in front of a reader had better have on day one.
    #:
    #: ON by default: a finding whose fix can be applied by clicking is the product, and
    #: what it costs when it goes wrong is one refused patch and no button.
    suggest_fixes: bool = True
    #: Whether a stranger's installation is admitted by the automatic gate (the `admit`
    #: job) or waits for the operator's hand in the panel, which is the closed beta.
    #:
    #: 🔴 ON, since 2026-09-13, and that is the product opening rather than a default
    #: nobody chose: a decision taken with the gate's own arithmetic in
    #: view. What a stranger gets automatically is an ADMISSION, and the free credit
    #: only when `handler._admit`'s conditions hold — everyone else arrives with a meter
    #: at zero and reviews nothing until they pay.
    #:
    #: THE POLARITY DID NOT MOVE WITH THE DEFAULT, and that is the half that matters:
    #: WHEN THE VARIABLE IS SET, only a word meaning open keeps it open, so a typo in a
    #: unit file CLOSES the gate rather than opening one somebody meant to shut. (Unset is
    #: not a word and falls to this line — the reviewer read the sentence without that
    #: qualifier as promising a gate that no word could open.) `suggest_fixes` reads the
    #: other way round because it is a kill switch and a typo there must not disable the
    #: product; here the costly mistake is the door, not the dark.
    #:
    #: CLOSING IT IS THE ROLLBACK for a wave of farmed installations — one variable, one
    #: restart, no code — and `_announced_signup` names the gate IN FORCE on every start,
    #: open or closed, so that an empty journal means the announcement never ran rather
    #: than "open". The deploy runbook says which line to type.
    open_signup: bool = True
    #: Whether each published finding gets a three-to-six-word TITLE from the reader
    #: seat — one short call per review, after the engine and beside the translator.
    #: The same kind of switch as `suggest_fixes` and for the same reason: a stage that
    #: puts a model's words above every finding had better be switchable without a
    #: release. `DIFFOX_FINDING_TITLES`; ON by default, and the same words turn it off.
    finding_titles: bool = True
    #: Whether a review's summary carries the CHANGE LINE — one sentence about what the change
    #: is, written from the pull request's code (`service/change_sentence`) or, when that could
    #: not be written, the engine's own from the author's words (`comment/change_line`). The same
    #: kind of switch as `finding_titles`, and for a sharper form of its reason: the line puts a
    #: model's sentence about the change on every first review. This is the deployment's
    #: switch, for every installation at once and without a rollback; an installation has its
    #: own in its console (`installations.change_notes`, recorded as `turned_off`). Off, the
    #: handler decides nothing, counts no earlier round, reads no installation's switch, starts
    #: no reader call and records `why_not: "off"` (`handler._review_in`). `DIFFOX_CHANGE_LINE`;
    #: ON by default, and the same words turn it off.
    change_line: bool = True
    #: THE READER SEAT: the model behind the two stages a reader is waiting for — the
    #: suggestion button (`fix/publish`) and the translation (`translate/publish`). Both
    #: run between the engine and `post` under a 45-60 s batch deadline with `retries=0`,
    #: which is a latency contract the engine's seats never signed. It is NOT
    #: `Config.mechanical_model`: that seat also serves K1 grounding, reanchor and
    #: dedup INSIDE the engine, so moving it moves the measured review. Measured on the
    #: box, 2026-09-02, with the two stages on the engine's `z-ai/glm-5.3-flash`: of the
    #: hosted reviews read, 4.8% lost every button to a 429 (`Throttled`, Novita upstream),
    #: 14.3% lost one to the 45 s deadline, 4.8% one to a `TypeError` (str for a dict); when
    #: it answered quickly it was fine — 7 of 7 in 3.2 s. On `gemini-3.7-flash` the same
    #: stage was measured at 3.87 s per finding and 78.6% of findings carrying a button
    #: (2026-08-30). A deployment figure, like `suggest_fixes`.
    #:
    #: 🔴 THAT MEASUREMENT NAMES A SEAT THIS PRODUCT NO LONGER RUNS, and the default it
    #: chose outlived it. It was taken against `z-ai/glm-5.3-flash`; the engine moved to
    #: another seat (`reader_model` below) and that seat's p90 went 956 s → 266 s, so the
    #: throttling and the deadlines the note describes are a property of a model nobody
    #: calls any more. Meanwhile the split had a price nobody had read: measured on the
    #: box 2026-09-06, an engine call cost $0.0020 and a reader call $0.0058 — the same
    #: work, two seats, and the box sets neither variable, so every reader stage has been
    #: running on the more expensive one by default.
    #:
    #: ONE SEAT. `DIFFOX_READER_MODEL` still moves it,
    #: and what the old note was right about stands: this is the stage a reader waits
    #: behind, so if the button rate or `x.untranslated` climbs, that variable is the way
    #: back and the funnel is where it will show.
    #: 🔵 MOVED WITH THE ENGINE ON 2026-09-22, and this seat had its own reason as well as
    #: the shared one. The shared one: it carries a finding's text — the customer's code,
    #: quoted — to the vendor, so leaving it on a seat that may train on the prompt would
    #: have kept half the privacy move unmade.
    #:
    #: ITS OWN REASON IS THE DEADLINE THIS SEAT SIGNED. Measured 2026-09-22 on 30 published
    #: findings, Turkish, the same rows through both seats:
    #:
    #:     seat                          translated  errors        $   batch  per call (median/max)
    #:     muse-spark-1.3-contributor         28/30  2 (429)  0.0141   173 s        62.6 s / 107.6 s
    #:     google/gemini-3.8-flash @low       29/30        0  0.0447    39 s        10.1 s /  35.7 s
    #:
    #: ONE BATCH PER SEAT, SO READ THE SHAPE AND NOT THE DIGITS. 30 findings is not a rate:
    #: a second pass moves the 28/30 and the 62.6 s with the hour's throttling, and the one
    #: refusal the new seat's translation gate returned is a count and not a refusal rate.
    #: What the batch shows is an order IN THIS BATCH — the old seat's MEDIAN call sat above
    #: the 45-60 s deadline this stage runs under, and the new one's MAXIMUM sat under it.
    #: Whether that order holds across hours is what the first live readings will say; it
    #: is not something one batch can promise. Billed per finding, from the gateway's own
    #: invoices — the old seat through its single `Meta` endpoint, the new one pinned to
    #: Vertex at the standard tier — $0.0005 -> $0.0015, 3x and small either way.
    #:
    #: `x.untranslated` in the funnel is where a real rate will show, and the first live
    #: reading after the release is the one to compare against this batch.
    #:
    #: 🔵 IT DID NOT MOVE WITH THE FINDER ON 2026-09-27, AND THAT IS THIS TABLE BEING READ.
    #: The engine split into two seats that day — the folded finder on `openai/gpt-6-luna`,
    #: the corridor where it was — and the reader stays with the corridor, at the effort
    #: the table above was measured at (`handler.READER_EFFORT`): the finder's arms never
    #: ran a reader stage, so nothing measured this stage on that seat or at `high`.
    #:
    #: 🔵 MOVED TO ANTHROPIC ON 2026-10-06, AND THE PRIVACY PAGE SAYS SO. `claude-sonnet-5-5` at
    #: `handler.READER_EFFORT`, on the vendor's own API. Measured before the switch on the inline comments of
    #: 2026-10-03…06 — title/body mismatches 4 of 50 → 1 of 50, no mangled title, title p95 3.6 s,
    #: about $0.008 a review against $0.005 — then switched on the
    #: box and read off `llm_calls`. The page's
    #: AI line names Anthropic for this seat, so the DEFAULT is the switch and not a line the box has
    #: to remember: `test_the_privacy_page_names_the_ai_providers.py` holds the two
    #: together.
    #:
    #: 🔵 AND ANTHROPIC ALONE SINCE 2026-10-23.
    #: Until then a raised call was followed by one through the gateway, pinned to Anthropic, and a
    #: gateway or a Gemini id could be named here; the fallback is gone, and `DIFFOX_READER_MODEL`
    #: moves the seat among Anthropic's priced models only (`_reader_model`, `llm/reader_seat.route`).
    #:
    #: 🔵 SONNET 5.6 SINCE 2026-12-22, the successor at the same prices; the figures above are Sonnet 5.5's.
    reader_model: str = "claude-sonnet-5-6"
    #: Which repositories review on a NAMED ARM (`diffox.arms.ARMS`) instead of the shipped
    #: seats: `DIFFOX_ARM_REPOS`, comma-separated `owner/repo=arm` pairs, none by default.
    #:
    #: A DEPLOYMENT SETTING: an arm is a property of
    #: this box's keys and budget, so it is configured where the box is, and it reaches the
    #: review through `engine.engine_env` as `DIFFOX_ARM`. Per repository rather than per
    #: installation, because the first one is this product's own repository — where a seat is
    #: watched before anybody else pays for it. Names are kept lower-case and matched that
    #: way (`mapped_arm`), as GitHub matches them.
    arm_repos: tuple[tuple[str, str], ...] = ()
    #: Which repositories keep ONE review block on a pull request, edited in place: `DIFFOX_ONE_BLOCK_REPOS`,
    #: comma-separated `owner/repo`, or `*` for every repository, none by default.
    #:
    #: A DEPLOYMENT SETTING AND A ROLLOUT, `arm_repos`' reason: the first repository is this product's own,
    #: where the App's own token is confirmed on the three calls the design depends on before anybody else's
    #: pull request meets them. EVERYTHING THE DESIGN CHANGES IS GATED BY `one_block`, so a repository
    #: outside the list is reviewed exactly as it was; emptying the list is the rollback. Names are kept
    #: lower-case and matched that way, as GitHub matches them.
    #:
    #: `*` IS HELD AS THE ONE ENTRY `("*",)` (`EVERY_REPOSITORY`), and no repository name can be it: every name
    #: has an owner and a slash (`_github_repo`). It is the whole list or it is refused, so a tuple is never both.
    one_block_repos: tuple[str, ...] = ()
    #: Which repositories get the REDRAWN pull-request comment: `DIFFOX_COMMENT_V2_REPOS`, read as
    #: `one_block_repos` is and for its reasons. One summary comment for the pull request's whole life, a small review
    #: per round with new findings, the fox. EVERYTHING THE DESIGN CHANGES IS GATED BY `comment_v2`, and a repository
    #: on both lists is drawn by this design: it replaces the one-block page rather than sitting beside it.
    comment_v2_repos: tuple[str, ...] = ()
    #: Which repositories the console's question box asks about (build plan part 1, "Sor"; `service/ask_job.py`):
    #: `DIFFOX_ASK_REPOS`, read as `one_block_repos` is and for its reasons — a rollout: our own
    #: repositories first, a few days watched live, then `*`. EVERY DOOR OF THE FEATURE ASKS `asks` (the box on the
    #: overview, the page of a conversation, the form that queues a question), and emptying the list is the rollback.
    ask_repos: tuple[str, ...] = ()
    #: Which repositories the console's security checks read (build plan part 2; `service/scan_job.py`):
    #: `DIFFOX_SCAN_REPOS`, read as `ask_repos` is and for its reasons — a rollout of the same shape, our own repositories
    #: first and then `*`. EVERY DOOR ASKS `scans` (the webhooks that queue a scan, the hourly errand, the overview's
    #: section and the report page), and emptying the list is the rollback.
    scan_repos: tuple[str, ...] = ()
    #: Which repositories the console's code scan reads (build plan part 3; `service/code_scan_job.py`):
    #: `DIFFOX_CODE_SCAN_REPOS`, read as `scan_repos` is and for its reasons — our own repositories first, then `*`. A
    #: repository it names gets the scan only where the security checks read it too (`scans`): the scan's column and
    #: section live on their report. EVERY DOOR ASKS `code_scans` (the overview's Kod column, the report page's button and
    #: section, the form that queues a scan), and emptying the list is the rollback.
    code_scan_repos: tuple[str, ...] = ()
    #: The osv-scanner the dependency check runs (`security/deps.py`): `DIFFOX_OSV_SCANNER`, a path or a name on PATH. The
    #: box installs it pinned (the deploy runbook, "Konsolun güvenlik kontrolleri").
    osv_scanner: str = "osv-scanner"
    #: Where osv-scanner's local databases live: `DIFFOX_OSV_DB_DIR`. The daily refresh writes them and a scan only reads
    #: them. `None` is osv-scanner's own cache directory, which is a developer's machine.
    osv_db_dir: Optional[str] = None
    #: The arm a repository reviews on when nothing else decides it (`diffox.arms.ARMS`), or `None`
    #: for `Config()` untouched, which is the look since 2026-11-24: `DIFFOX_DEFAULT_ARM`. The box's own
    #: product, diffox, so it is configured where the box's keys are, for `arm_repos`'s reason. What decides before it is
    #: `products.choose`'s to say: a repository `arm_repos` names keeps its own arm, and an
    #: installation that chose a product this box serves reviews on that product's
    #: (`ultra_selectable`). Refused at startup when it names no arm (`_default_arm`).
    #:
    #: 🔴 `load()` NEVER YIELDS `None` SINCE 2026-10-23: an unset variable is diffox's own arm (`products.DIFFOX_ARM`), because
    #: the shipped seats were on the gateway and the privacy page names Anthropic alone. The field's own default stays `None`
    #: for a settings object made BY HAND, which only a test or a tool makes, and nothing in production constructs `Settings`
    #: but `load()`. (The suite modelled the lens product through it — agents and the previews — until the lens engine was
    #: deleted; `None` reads as the look since 2026-11-24, and is priced by the default arm's book since 2026-11-25.)
    default_arm: Optional[str] = None
    #: Whether THIS BOX SERVES DIFFOX ULTRA to an installation that chooses it
    #: (`installations.default_product`, resolved by `products.choose`): `DIFFOX_ULTRA_SELECTABLE`.
    #: One switch, read by every half — the settings forms offer the choice under it, a review
    #: honours the choice under it, and startup demands the ultra arm's keys under it
    #: (`handler._arms_served`). A deployment setting for `arm_repos`' reason: the keys
    #: and the budget are this box's. `in _ON`, `open_signup`'s polarity for its reason — a typo in
    #: a unit file must not switch on a product nobody checked the keys and the spend for. Turning
    #: it OFF is the rollback: an installation that chose ultra is then reviewed on the box's
    #: default, and its review says so (`products.Choice.ultra_off`).
    ultra_selectable: bool = False
    #: THE ARM DIFFOX ULTRA REVIEWS ON (`diffox.arms.ARMS`): `DIFFOX_ULTRA_ARM`, read wherever a product becomes an arm
    #: (`products.product_arms`) — the command, an installation that chose ultra, the product line, both startup gates.
    #: UNSET IT IS `products.ARM_OF`'s — the look's ultra arm (`arms.ULTRA_DEFAULT`). A deployment setting for `arm_repos`'
    #: reason. Refused, by name, when it names no arm or an arm diffox ultra's books do not price (`_refuse_an_ultra_arm`) —
    #: at startup and in every `Settings` made (`__post_init__`). A set value leaves a journal line (`_ultra_arm`).
    ultra_arm: str = products.ARM_OF[products.ULTRA]
    #: Where the product is reached from outside — the console link a comment on GitHub
    #: carries, which no request object is at hand to derive. `DIFFOX_PUBLIC_URL`; the
    #: default is the shipped domain, without a trailing slash.
    public_url: str = "https://diffox.ai"
    #: The GitHub numeric user ids that may open `/admin` with their console session —
    #: the operator as a person, and the only way in. `DIFFOX_OPERATORS`,
    #: comma-separated. A login is renameable and re-registrable — an operator who
    #: renames or deletes their account frees a name anybody can take — so the id is
    #: what is compared, never the login: GitHub never reuses it. EMPTY MEANS NO
    #: PANEL: `panel.mount_panel` mounts nothing without an operator and a sign-in, so an
    #: unconfigured deployment — which is the DEFAULT one — answers 404 rather than
    #: advertising a surface anyone can reach.
    operator_ids: tuple[int, ...] = ()
    #: THE ORIGINS A CONSOLE MAY CALL THE API FROM (`api`), and the only ones its sign-in sends a code back to.
    #: `DIFFOX_CONSOLE_ORIGINS`, comma-separated, each `https://host[:port]` (`http://` only for a loopback host, a
    #: console run on the developer's own machine). ONE SET FOR BOTH GATES: the browser's CORS answer and the sign-in's
    #: `redirect_uri` read this field and nothing else, so a console that may call the API is exactly a console a sign-in
    #: may return to. UNSET, IT IS THIS SERVER'S OWN ADDRESS (`public_url`, `_console_origins`): the package carries the
    #: console and serves it beside the API, so the console a server has without being told of one is its own.
    console_origins: tuple[str, ...] = ("https://diffox.ai",)
    #: THE SIGN-IN, in three parts (customer-panel spec 2026-09-02 §3, identity spec §2).
    #: The App's client id and client secret talk to GitHub; the session secret signs the
    #: state cookie. All three optional: the front door starts without a login, and
    #: `login.mount_login` mounts nothing unless all three are usable — the same rule
    #: `operator_ids` follows, because a page that appears when nobody configured it is
    #: the shape of an accidental exposure.
    github_client_id: Optional[str] = None
    github_client_secret: Optional[str] = field(default=None, repr=False)
    session_secret: Optional[str] = field(default=None, repr=False)
    #: THE KEY VAULT (`service/vault.py`): the two halves of the pair a customer's own provider
    #: key is sealed under, each a PATH and each optional. The front door is given the public
    #: half alone, so it can seal a key and cannot open one; a worker is given the private half,
    #: as a file only it can read. WHICH PROCESS HOLDS WHICH IS THE DEPLOYMENT'S TO GET RIGHT
    #: and not this field's: a front door handed the private path would read it without
    #: complaint, which is why `python -m diffox.service.vault` says what a process can do.
    #: Absent is `None`, and nothing that needs a half starts without it (`vault.NotConfigured`).
    #: The private path is `repr=False` like the App key's: it names where a secret lives.
    key_vault_public_key_path: Optional[str] = None
    key_vault_private_key_path: Optional[str] = field(default=None, repr=False)

    def __post_init__(self) -> None:
        """THE ULTRA ARM'S RULE IS HELD WHERE EVERY `Settings` IS MADE, and not only in `load()`. The summary names a review
        "diffox ultra" by the book this arm is priced by (`handler`), so a `Settings(ultra_arm="lite")` built by hand — a
        test, a tool, a later caller — would name every normal review that: the invariant "an ultra arm prices as an ultra
        book" was true of what `load()` returned and of nothing else. One reader, `_refuse_an_ultra_arm`, serves this and
        `load()`'s, so the two cannot accept different sets. `dataclasses.replace` constructs, so it is held too."""
        _refuse_an_ultra_arm(self.ultra_arm)


def _usable(name: str) -> Optional[str]:
    """The value of `name`, or `None` when it is absent OR blank — one derivation.

    PRESENCE IS NOT SUFFICIENCY, and the gap is the commonest deployment mistake
    there is: `docker run -e DATABASE_URL` with nothing behind it, a compose file
    writing `DATABASE_URL=${DATABASE_URL}` where the outer variable is unset, an
    empty value in Secret Manager — all three EXPORT the name. A gate asking only
    `name in os.environ` passes all three, the service starts, and it fails later
    somewhere else with a message about a connection rather than about a config,
    which is the failure `test_a_missing_required_variable_names_itself` says this
    module exists to prevent. An empty `GITHUB_WEBHOOK_SECRET` is worse than
    useless: an HMAC keyed on nothing verifies anything an attacker computes with
    the same nothing.

    Read with `in` and never `.get(name) or default`, because those two say
    different things about an absent key and this is the one place the
    distinction is drawn. The value comes back UNSTRIPPED: `strip()` decides
    whether a variable is blank, it does not get to rewrite what the operator
    set — a password may legally end in a space.
    """
    if name not in os.environ:
        return None
    value = os.environ[name]
    return None if not value.strip() else value


def _which_spelling(suffix: str) -> str:
    """The environment variable name the operator ACTUALLY set, for a message about it.

    🔴 A REFUSAL THAT NAMES A VARIABLE NOBODY SET SENDS THEM LOOKING FOR THE WRONG THING —
    this module's own rule, and both `_cap` and `_slots` broke it. They hard-coded the
    `PROOFREAD_` spelling while `load()` reads the value through `naming.usable`, whose
    first spelling is `DIFFOX_`. So an operator who set `DIFFOX_IN_FLIGHT_PER_INSTALLATION`
    to something unparseable got a startup crash naming
    `PROOFREAD_IN_FLIGHT_PER_INSTALLATION`, which is not in their environment at all.

    THE ENVIRONMENT IS ASKED, NOT GUESSED. The value reached the caller through one of
    these names; the same order `usable` searches is the order that answers here, so the
    message names the same variable the value came from.

    THE NEITHER-IS-SET BRANCH IS REACHED, and until 2026-09-13 this said no caller could:
    a parse only happens after a value was found, which was true of every caller then.
    `_announced_signup` broke that assumption on purpose — it names the gate in force on
    EVERY start, and on a default start there is no variable to name, so the canonical
    spelling is what its "is not set" line carries. That line is what
    the deploy runbook tells an operator to grep for, so this branch is load
    bearing rather than defensive; the reviewer found the docstring still calling it
    unreachable.
    """
    for spelling in naming.spellings(suffix):
        got = os.environ.get(spelling)
        if got is not None and got.strip():
            return spelling
    return naming.name(suffix)


def _announced_signup(value: Optional[str]) -> bool:
    """Whether the deployment opens the gate, and a journal line naming the one IN FORCE.

    🔴 EVERY START, OPEN OR CLOSED, and the first version announced only the closure. The
    asymmetry read well — the open door is what the code declares, so repeating it is not
    news — and it built the exact ambiguity `CLAUDE.md` puts first: an empty journal then
    meant either "open, as the code says" or "the operator typed `DIFFOX_OPEN_SINGUP=0`,
    the NAME is wrong, and the gate they meant to shut is open and silent". A record that
    cannot tell those apart is a record of the wrong thing, and the grep in
    the deploy runbook was reading it. The reviewer found it.

    `None` IS THE ABSENT CASE AND ALSO THE BLANK ONE: `naming.usable` answers `None` for a
    variable that is set to nothing, so a blank never reaches the `_ON` test below and the
    code governs it — which is why the line says which of the two spoke. Reading that from
    the function alone used to give the opposite answer to `load()`'s, because the `_ON`
    test looked as though it decided the blank; it never saw one.
    """
    if value is None:
        open_now, where = Settings.open_signup, f"{_which_spelling('OPEN_SIGNUP')} is not set"
    else:
        open_now = value.strip().lower() in _ON
        where = f"{_which_spelling('OPEN_SIGNUP')} is set to {value.strip()!r}"
    print(f"diffox: {where}, so signup is {'open' if open_now else 'closed'}"
          + ("" if open_now else
             " and a stranger's installation waits for the operator"),
          file=sys.stderr)
    return open_now


def _ultra_selectable(value: Optional[str]) -> bool:
    """Whether the box serves diffox ultra, and a journal line whenever the operator SAID something.

    SILENT WHEN UNSET, where `_announced_signup` speaks on every start, and the difference is which
    state is the dangerous one. There a misspelt NAME left a gate OPEN and an empty journal could not
    say so. Here a misspelt name leaves ultra OFF — the shipped state, and visible where it matters:
    the console offers no choice. So a line on every boot would be a line nobody reads
    (`test_no_override_says_NOTHING_about_the_cap`), and a value that WAS typed always gets one, on or
    off, because that is an operator who is owed what the service read.

    `None` is absent or blank (`naming.usable`), and the field's own default governs it.
    """
    if value is None:
        return Settings.ultra_selectable
    on = value.strip().lower() in _ON
    print(f"diffox: {_which_spelling('ULTRA_SELECTABLE')} is set to {value!r}, so diffox ultra "
          + ("is selectable" if on else
             f"is NOT selectable — only {', '.join(sorted(_ON))} turn it on"),
          file=sys.stderr)
    return on


def _announced_cap(value: str) -> int:
    """The overridden cap, and a journal line saying an override is in force.

    🔴 THE OVERRIDE STAYS AND THE SILENCE GOES. Until 2026-09-08 the box carried one and
    production ran a different ceiling from the one `Settings.daily_review_cap` declares —
    recorded in no file, invisible to the drift check (which compares unit files and
    must not read an environment file), so nothing could see the divergence and the number
    in the code was a ghost.

    Removing the override was the other option and it is the wrong one: it is the
    break-glass that moves a ceiling without waiting for a release. What was actually
    wrong is that it was SILENT — `box_drift`'s own argument, that divergence may be
    manual but may not be invisible.

    THE NAME ONLY, AND ASKED OF THE ENVIRONMENT. `CLAUDE.md`: ask the environment for a
    key's presence, never the file for its contents. `_which_spelling` names the variable
    the operator actually set, because both prefixes are still read. The value is not
    printed: that this one is a cap and not a secret is luck, and the shape is the leak.

    IT WRITES TO `stderr` AND NOT TO A JOURNAL API, and the difference matters because
    the deploy runbook tells an operator to run `journalctl`. What puts one in the
    other is the UNIT, not this function. On a host without systemd the line is still on
    stderr and there is simply no journal, which is the honest reading rather than a
    promise this function cannot keep.
    """
    print(f"diffox: {_which_spelling('DAILY_REVIEW_CAP')} is set, so the deployment's "
          "daily review cap overrides the one in the code", file=sys.stderr)
    return _cap(value)


def _announced_backup_key(value: Optional[str]) -> None:
    """A journal line on a start whose environment carries the backup Anthropic key
    (`llm/envfile.ANTHROPIC_KEYS`), naming the VARIABLE and never its value.

    SILENT WHEN UNSET OR BLANK (`value` is `_usable`'s answer), `_ultra_selectable`'s rule:
    no backup is the shipped state, and every call then behaves as it did before there was
    one. A key that IS set changes where a refused call goes (`llm/client.fails_over`), and
    the journal is where an operator checks that the box read it. `_announced_cap`'s
    argument for the name alone: ask the environment for a key's presence, never print the
    key. NOT A FIELD OF `Settings`, for `handler.MissingProviderKey`'s reason: the worker
    reads its keys from the environment itself (`handler._deps`); this says what it finds."""
    if value is None:
        return
    from diffox.llm.envfile import ANTHROPIC_KEYS  # noqa: PLC0415

    primary, backup = ANTHROPIC_KEYS
    print(f"diffox: {backup} is set, so a call {primary}'s organization refuses is sent again "
          "on this backup key, and the process that sent it stays on the backup", file=sys.stderr)


def _cap(value: str) -> int:
    """The daily cap as an int, or a `ConfigurationError` naming the variable the
    operator actually set.

    THE SPELLING IS NOT WRITTEN HERE. `_which_spelling` answers it, because both
    prefixes are still read (`naming.PREFIXES`) and a summary line naming one of them
    sends a reader to the wrong `env` — which is the failure that docstring records,
    and which this line was the leftover of.

    `int()` alone answers a typo with `ValueError: invalid literal for int() with
    base 10: 'fifty'` — a message about base 10 instead of about the variable,
    which is the failure the `app_id` comment inside `load()` below rejects for
    that field, and one that INTERPOLATES THE REJECTED VALUE into an uncaught startup
    exception. That this particular value is a cap and not a secret is luck; the
    SHAPE is the leak the module docstring is about.

    `from None` is load-bearing for that reason. Implicit chaining would keep the
    `ValueError` as `__context__`, and a printed traceback then carries "During
    handling of the above exception" and the rejected value with it — the leak
    outliving the `except` that was supposed to end it.
    """
    try:
        return int(value)
    except ValueError:
        raise ConfigurationError(
            _which_spelling("DAILY_REVIEW_CAP"), reason="not a whole number"
        ) from None


def _slots(value: str) -> int:
    """The in-flight ceiling as an int, or a `ConfigurationError` naming the variable
    the operator actually set — see `_cap` for why the spelling is not written here.

    REFUSED AND NEVER CLAMPED, for `queue.claim_next_fairly`'s reason: a deployment that
    asks for 300 and silently gets 255 is a fleet behaving differently from the way it is
    configured. The ceiling is `queue.MAX_SLOTS` and it is IMPORTED rather than repeated —
    it is derived from how many bits the slot number gets, and a copy here would drift
    from the arithmetic that makes it true.

    `from None` and no interpolation of the rejected value, exactly as `_cap` does and for
    the same reason: an uncaught startup exception must not carry what the operator typed.
    """
    from diffox.service.queue import MAX_SLOTS  # noqa: PLC0415 - only this path needs it

    try:
        slots = int(value)
    except ValueError:
        raise ConfigurationError(
            _which_spelling("IN_FLIGHT_PER_INSTALLATION"), reason="not a whole number"
        ) from None
    if not 0 <= slots <= MAX_SLOTS:
        raise ConfigurationError(
            _which_spelling("IN_FLIGHT_PER_INSTALLATION"),
            reason=f"outside 0..{MAX_SLOTS}",
        ) from None
    return slots


#: The two halves of `owner/repo` as GitHub spells them: an account name is ASCII letters and
#: digits joined by single hyphens, never one at either end; a repository name is ASCII
#: letters, digits, `-`, `_` and `.`. Explicit ASCII ranges and no `re.IGNORECASE`, which
#: would fold a non-ASCII letter onto an ASCII one.
#:
#: 🔴 "SOMETHING ON BOTH SIDES OF THE SLASH" WAS THE FIRST CHECK, and `owner/ repo` passed it:
#: stored with its space, it matched no repository GitHub can name, and the lookup answered
#: `None` for the one the operator meant — the arm silently not applied.
_GITHUB_OWNER = re.compile(r"[A-Za-z0-9](?:-?[A-Za-z0-9])*")
_GITHUB_REPO = re.compile(r"[A-Za-z0-9_.-]+")


def _github_repo(name: str) -> Optional[str]:
    """`name` as GitHub matches it — lower-case — when it is `owner/repo` with each half in the characters
    GitHub allows it, or `None`. ONE CHECK for every setting that lists repositories.

    CHECKED BEFORE IT IS LOWER-CASED, because `str.lower` maps some non-ASCII letters onto
    ASCII ones — the Kelvin sign `K` becomes `k` — and a check of the lowered text would
    pass a name GitHub never spells.
    """
    owner, slash, repo = name.partition("/")
    if slash and _GITHUB_OWNER.fullmatch(owner) and _GITHUB_REPO.fullmatch(repo):
        return name.lower()
    return None


def _arm_repos(raw: Optional[str]) -> tuple[tuple[str, str], ...]:
    """`DIFFOX_ARM_REPOS` as `(owner/repo, arm)` pairs, or a `ConfigurationError` naming the
    variable the operator actually set.

    REFUSED AT STARTUP, NOT SKIPPED: an entry that is not `owner/repo=arm` with each half in
    the characters GitHub allows it (`_GITHUB_OWNER`, `_GITHUB_REPO`), an arm
    `diffox.arms.ARMS` does not have, and a repository named twice. A misspelt arm read as
    "no arm" would review that repository on the shipped seats while the box's operator
    believed it ran Sonnet — the absorbed error `CLAUDE.md` names — and the worker refuses to
    start rather than serve a misread configuration.

    AN ARM NAMED HERE THAT NO LONGER EXISTS is refused like any misspelt one. An arm with a seat that is not Anthropic's was
    refused here too, from 2026-10-23 (the privacy page names Anthropic alone), until 2026-11-25: every arm the registry has
    left is the look's, on Anthropic at every seat, so the refusal could not be reached — and that every arm stays so is
    asserted where the privacy page is (`test_the_privacy_page_names_the_ai_providers.py`).
    """
    if not raw:
        return ()
    from diffox.arms import ARMS  # noqa: PLC0415

    pairs: list[tuple[str, str]] = []
    for part in raw.split(","):
        entry = part.strip()
        if not entry:
            continue
        repo, sep, arm = entry.partition("=")
        repo, arm = repo.strip(), arm.strip()
        repo = _github_repo(repo)
        if not (sep and arm and repo):
            raise ConfigurationError(_which_spelling("ARM_REPOS"),
                                     reason="not a list of owner/repo=arm pairs")
        if arm not in ARMS:
            raise ConfigurationError(_which_spelling("ARM_REPOS"),
                                     reason="names an arm diffox.arms does not have")
        if any(repo == known for known, _ in pairs):
            raise ConfigurationError(_which_spelling("ARM_REPOS"),
                                     reason="names one repository twice")
        pairs.append((repo, arm))
    return tuple(pairs)


#: What `DIFFOX_ONE_BLOCK_REPOS=*` is held as in `Settings.one_block_repos`: not a repository name, so it cannot be
#: mistaken for one, and not a flag beside the tuple, so the setting is one value that `one_block` reads in one place.
EVERY_REPOSITORY = "*"


def _one_block_repos(raw: Optional[str]) -> tuple[str, ...]:
    """`DIFFOX_ONE_BLOCK_REPOS` as lower-case `owner/repo` names, `(EVERY_REPOSITORY,)` for `*`, or a
    `ConfigurationError` naming the variable the operator actually set.

    REFUSED AT STARTUP, NOT SKIPPED, `_arm_repos`' reason: an entry read as "not on the list" leaves a
    rollout the operator believes is running switched off for that repository, with nothing to say so.
    A repository named twice is refused as well, for the same reason: a list that is not what its author
    typed is a list somebody should look at again.

    `*` STANDS ALONE, for that reason too: `*,acme/api` is either "everything" or "these two", and a service that
    picked one would be a rollout the other reading did not expect. Written twice it is refused like a name.

    A VALUE THAT WAS SET LEAVES A LINE (`_ultra_selectable`'s argument): the switch is off in the shipped
    state and an unset one is that state, so silence is the right answer there — but a typed list is an
    operator owed what the service read, and the first round's journal is where the rollout is checked.
    """
    return _repo_list(raw, "ONE_BLOCK_REPOS", "keep one review block per pull request",
                      "keeps one review block per pull request")


def _comment_v2_repos(raw: Optional[str]) -> tuple[str, ...]:
    """`DIFFOX_COMMENT_V2_REPOS`, read exactly as `DIFFOX_ONE_BLOCK_REPOS` is and for its reasons
    (`_one_block_repos`): the redrawn pull-request comment is a rollout of the same shape, one switch whose
    emptying is the rollback."""
    return _repo_list(raw, "COMMENT_V2_REPOS", "get the redrawn pull-request comment",
                      "gets the redrawn pull-request comment")


def _ask_repos(raw: Optional[str]) -> tuple[str, ...]:
    """`DIFFOX_ASK_REPOS`, read exactly as `DIFFOX_ONE_BLOCK_REPOS` is and for its reasons (`_one_block_repos`): the
    console's questions are a rollout of the same shape, one switch whose emptying is the rollback."""
    return _repo_list(raw, "ASK_REPOS", "take questions in the console", "takes questions in the console")


def _code_scan_repos(raw: Optional[str]) -> tuple[str, ...]:
    """`DIFFOX_CODE_SCAN_REPOS`, read exactly as `DIFFOX_SCAN_REPOS` is and for its reasons (`_scan_repos`)."""
    return _repo_list(raw, "CODE_SCAN_REPOS", "get the console's code scan", "gets the console's code scan")


def _scan_repos(raw: Optional[str]) -> tuple[str, ...]:
    """`DIFFOX_SCAN_REPOS`, read exactly as `DIFFOX_ASK_REPOS` is and for its reasons (`_ask_repos`)."""
    return _repo_list(raw, "SCAN_REPOS", "get the console's security checks", "gets the console's security checks")


def _repo_list(raw: Optional[str], variable: str, these: str, every: str) -> tuple[str, ...]:
    """A rollout list of `owner/repo` names, the one derivation `_one_block_repos`, `_comment_v2_repos` and `_ask_repos`
    share: written out twice, two would drift apart the first time one learnt a rule the other did not (`CLAUDE.md`,
    the duplication is the defect). `these` and `every` finish the journal line — "these repositories <these>",
    "every repository <every>" — two phrases because the verb agrees with its subject."""
    if not raw:
        return ()
    entries = [entry for entry in (part.strip() for part in raw.split(",")) if entry]
    if EVERY_REPOSITORY in entries:
        if entries != [EVERY_REPOSITORY]:
            raise ConfigurationError(_which_spelling(variable),
                                     reason="names * beside other entries, and * stands alone")
        print(f"diffox: {_which_spelling(variable)} is *, so every repository {every}", file=sys.stderr)
        return (EVERY_REPOSITORY,)
    repos: list[str] = []
    for entry in entries:
        repo = _github_repo(entry)
        if repo is None:
            raise ConfigurationError(_which_spelling(variable),
                                     reason="not a list of owner/repo names")
        if repo in repos:
            raise ConfigurationError(_which_spelling(variable),
                                     reason="names one repository twice")
        repos.append(repo)
    if repos:
        print(f"diffox: {_which_spelling(variable)} is set, so these repositories {these}: {', '.join(repos)}",
              file=sys.stderr)
    return tuple(repos)


def _default_arm(raw: Optional[str]) -> str:
    """`DIFFOX_DEFAULT_ARM` as an arm name, diffox's own (`products.DIFFOX_ARM`) when unset or blank, or a
    `ConfigurationError` naming the variable — refused, not skipped, for `_arm_repos`'s reason: a misspelt arm read
    as "no arm" would put every review on the default while the operator believed the product ran the arm.

    UNSET IS DIFFOX'S OWN ARM (2026-10-23). Unset meant the shipped seats, which are on the gateway, and every repository
    nobody mapped reviews on this arm; the privacy page names Anthropic alone. So an unset variable is the arm every
    installation, ours and the customers', was moved to on 2026-10-22. An arm with a seat that is not Anthropic's was
    refused here as well until 2026-11-25, when no arm left could be one (`_arm_repos` says where that is asserted).

    A VALUE THAT WAS SET LEAVES A LINE (`_ultra_selectable`'s argument), AFTER IT IS KNOWN TO BE USABLE: it moves what every
    review of a box without a mapping or a chosen product runs on, and the first round's journal is where the rollout is
    checked. The line names the variable the operator set and the arm, nothing else; unset or blank says nothing."""
    name = (raw or "").strip()
    if not name:
        return products.DIFFOX_ARM
    from diffox import arms  # noqa: PLC0415

    if name not in arms.ARMS:
        raise ConfigurationError(_which_spelling("DEFAULT_ARM"),
                                 reason="names an arm diffox.arms does not have")
    print(f"diffox: {_which_spelling('DEFAULT_ARM')} is set, so the box's default arm is {name}", file=sys.stderr)
    return name


def _refuse_an_ultra_arm(name: str) -> None:
    """A `ConfigurationError` naming the variable unless `name` is an arm diffox ultra can run on. ONE READER for the two doors
    an arm reaches `Settings.ultra_arm` through: `load()` (`_ultra_arm`) and the construction itself (`__post_init__`).

    AN ARM THAT IS NOT PRICED AS DIFFOX ULTRA IS REFUSED: every review the edition runs would be charged by another product's
    book while its comment named ultra, and an installation that chose ultra would be told nothing. Asked of the book's MODE
    (`pricing.book_for_arm`), the one list of which arms are a product.

    AN ARM WITH A SEAT THAT IS NOT ANTHROPIC'S was refused here too, from 2026-10-23
    until 2026-11-25, when no arm left could be one (`_arm_repos` says where that is asserted). An
    arm that posted as a benchmark's board (`ultra-bench`) was refused here too, until that arm and the board were deleted on
    2026-11-23; `ultra` and `ultra-bench` are refused now as arms `diffox.arms` does not have."""
    from diffox import arms, pricing  # noqa: PLC0415

    if name not in arms.ARMS:
        raise ConfigurationError(_which_spelling("ULTRA_ARM"),
                                 reason="names an arm diffox.arms does not have")
    if pricing.book_for_arm(name).mode != pricing.ULTRA.mode:
        raise ConfigurationError(_which_spelling("ULTRA_ARM"),
                                 reason="names an arm that is not priced as diffox ultra")


def _ultra_arm(raw: Optional[str]) -> str:
    """`DIFFOX_ULTRA_ARM` as an arm name, the field's own default (`products.ARM_OF`) when unset or blank, or a
    `ConfigurationError` naming the variable — refused, not skipped, for `_default_arm`'s reason: a misspelt arm read as
    the default would leave the edition where it was while the operator believed it had moved. What is refused is
    `_refuse_an_ultra_arm`'s, which `Settings` asks of every arm it is made with.

    A VALUE THAT WAS SET LEAVES A LINE, as `_default_arm`'s does and for its reason: the edition's arm is the setting a
    rollout moves, and the line is what the journal check reads. Unset or blank says nothing."""
    name = (raw or "").strip()
    if not name:
        return Settings.ultra_arm
    _refuse_an_ultra_arm(name)
    print(f"diffox: {_which_spelling('ULTRA_ARM')} is set, so the arm diffox ultra runs on is {name}", file=sys.stderr)
    return name


def _reader_model(raw: Optional[str]) -> str:
    """`DIFFOX_READER_MODEL`, or the shipped seat when unset or blank — refused, naming the variable, when it
    is not a priced Anthropic model (`llm/reader_seat.route`, the predicate `handler._mechanical_client` builds
    by). Refused and not skipped, for `_default_arm`'s reason: four reader stages would each fail quietly, and
    the review would publish without titles, buttons or translation.

    ANTHROPIC'S AND NOTHING ELSE (since 2026-10-23). The
    reader seat carries a finding's text — the customer's code, quoted — and the privacy page names Anthropic
    alone, so a gateway or a Gemini id, which this accepted until that day, is refused with the rest."""
    name = (raw or "").strip()
    if not name:
        return Settings.reader_model
    from diffox.llm import reader_seat  # noqa: PLC0415

    if reader_seat.route(name) != reader_seat.ANTHROPIC:
        raise ConfigurationError(_which_spelling("READER_MODEL"),
                                 reason="names a reader model that is not a priced Anthropic model")
    return name


def mapped_arm(settings: "Settings", repo: Optional[str]) -> Optional[str]:
    """The arm the OPERATOR mapped `repo` to (`arm_repos`), or `None` when it is not on the list.
    Matched lower-case, as `_arm_repos` stores the names and as GitHub matches them.

    THE MAPPING ALONE. This was `arm_for` and fell back to `default_arm` — right while a box's default
    was the only other answer. An installation can choose a product now, and that choice sits BETWEEN
    the two, so the whole precedence is `products.choose`'s and this is its first input
    (`preferences.choose` puts them together): a lookup that still answered the default would read as
    "the operator mapped it" and overrule the installation."""
    wanted = (repo or "").strip().lower()
    for name, arm in settings.arm_repos:
        if name == wanted:
            return arm
    return None


def one_block(settings: "Settings", repo: Optional[str]) -> bool:
    """Whether `repo` keeps ONE review block (`one_block_repos`), matched lower-case as GitHub matches names.

    THE QUESTION EVERY CHANGE OF THE ONE-BLOCK DESIGN ASKS BEFORE IT ACTS, and the only place the list is
    read: a gate written out by hand at each call site is a gate that disagrees with itself the first time
    one of them is edited (`CLAUDE.md`, a gate and the value it selects). `None` is no repository, and no
    repository is not on the list — nor is it under `*`, which is every repository there IS, and an event
    that names none is not one of them."""
    wanted = (repo or "").strip().lower()
    if not wanted:
        return False
    return EVERY_REPOSITORY in settings.one_block_repos or wanted in settings.one_block_repos


def comment_v2(settings: "Settings", repo: Optional[str]) -> bool:
    """Whether `repo` gets the redrawn pull-request comment (`comment_v2_repos`), asked exactly as `one_block` asks
    and for its reasons: the only place the list is read, `None` is no repository, and `*` is every repository there
    is. A repository it answers yes for is not given the one-block page as well — every `one_block` question about
    the PAGE is asked as `one_block(...) and not comment_v2(...)`."""
    wanted = (repo or "").strip().lower()
    if not wanted:
        return False
    return EVERY_REPOSITORY in settings.comment_v2_repos or wanted in settings.comment_v2_repos


def code_scans(settings: "Settings", repo: Optional[str]) -> bool:
    """Whether the console's code scan reads `repo`: `code_scan_repos` names it, asked exactly as `scans` asks, AND the
    security checks read it (`scans`), since the scan's column and section are drawn on their report. One derivation, so
    a door that shows the button and the form that queues the scan cannot disagree about a repository."""
    wanted = (repo or "").strip().lower()
    if not wanted or not scans(settings, repo):
        return False
    return EVERY_REPOSITORY in settings.code_scan_repos or wanted in settings.code_scan_repos


def scans(settings: "Settings", repo: Optional[str]) -> bool:
    """Whether the console's security checks read `repo` (`scan_repos`), asked exactly as `asks` asks."""
    wanted = (repo or "").strip().lower()
    if not wanted:
        return False
    return EVERY_REPOSITORY in settings.scan_repos or wanted in settings.scan_repos


def asks(settings: "Settings", repo: Optional[str]) -> bool:
    """Whether the console takes questions about `repo` (`ask_repos`), asked exactly as `one_block` asks and for its
    reasons: the only place the list is read, `None` is no repository, and `*` is every repository there is."""
    wanted = (repo or "").strip().lower()
    if not wanted:
        return False
    return EVERY_REPOSITORY in settings.ask_repos or wanted in settings.ask_repos


def _announce_a_retired_password(password: Optional[str], operators: Optional[str]) -> None:
    """One journal line for a box that still sets the control panel's password, which nothing reads any more.

    SAID, BECAUSE THE FAILURE IS SILENT: a server that had the password and names no operator loses its panel to a 404,
    and the setting its operator would look at still looks right. The value is never printed.
    """
    if password is None:
        return
    then = ("the panel opens with the GitHub accounts it names, where the sign-in is set up" if operators is not None else
            "there is no panel until it names one, as a numeric GitHub user id")
    print(f"diffox: {_which_spelling('ADMIN_TOKEN')} is set and opens nothing any more: the control panel has no "
          f"password. It reads {naming.name('OPERATORS')}, and {then}", file=sys.stderr)


def _operators(raw: Optional[str]) -> tuple[int, ...]:
    """`DIFFOX_OPERATORS` as GitHub numeric user ids, blanks dropped and deduplicated, or
    a `ConfigurationError` naming the variable the operator actually set.

    IDS, NEVER LOGINS. A GitHub login is renameable and re-registrable: an operator who
    renames or deletes their account frees a name anybody can take, and that name opened
    `/admin` for whoever took it next (dev @ adf67234, before this field existed). The id
    is the identity GitHub never reuses, so a non-numeric entry is refused here rather
    than silently kept as a string that could never match anything `is_operator` reads.
    """
    if not raw:
        return ()
    ids: list[int] = []
    for part in raw.split(","):
        stripped = part.strip()
        if not stripped:
            continue
        if not stripped.isdigit():
            raise ConfigurationError(_which_spelling("OPERATORS"), reason="not a GitHub user id")
        # `isdigit()` ALONE IS NOT ENOUGH: it is true for characters `int()` still
        # refuses — "²" (superscript two) is `isdigit()` but not `isdecimal()`, so
        # `int("²")` raised a bare `ValueError` here and broke `load()`'s
        # `ConfigurationError` contract. Same reason, same message either way.
        try:
            ids.append(int(stripped))
        except ValueError:
            raise ConfigurationError(
                _which_spelling("OPERATORS"), reason="not a GitHub user id"
            ) from None
    return tuple(dict.fromkeys(ids))


#: A console origin as a browser writes it in `Origin`: a scheme, a host, an optional port, and nothing else. Lowercase,
#: because a browser lowercases both before it sends the header, and the comparison is a string comparison.
_ORIGIN = re.compile(r"(?:https://[a-z0-9.-]+|http://(?:localhost|127\.0\.0\.1|\[::1\]))(?::\d{1,5})?")


def _console_origins(raw: Optional[str], public_url: str = Settings.public_url) -> tuple[str, ...]:
    """`DIFFOX_CONSOLE_ORIGINS` as origins, blanks dropped and deduplicated, or the origin of `public_url` when unset; a
    `ConfigurationError` naming the variable for an entry that is not an origin.

    REFUSED AT START, NOT SKIPPED. An entry with a path, a typo'd scheme or a trailing word would otherwise sit in the
    list matching nothing, and the console it was meant for would meet a CORS refusal with no line anywhere saying why.
    PLAIN HTTP ONLY ON A LOOPBACK HOST: a public origin over HTTP is a sign-in code sent in the clear. One trailing `/`
    is forgiven, because a browser's address bar shows one and the origin it sends does not.

    UNSET, AND THE SERVER'S OWN ADDRESS IS NOT ONE EITHER (plain HTTP on a host that is not this machine): no origin at
    all, and never the shipped address, which would be another server's console. Whether that is a mistake is not known
    here: a server whose sign-in is not set up needs no origin, and one whose sign-in is refuses to start without one
    (`console_origins_required`).
    """
    origins: list[str] = []
    for part in (raw or "").split(","):
        written = part.strip().lower().removesuffix("/")
        if not written:
            continue
        origin = _as_a_browser_writes_it(written)
        if origin is None:
            raise ConfigurationError(_which_spelling("CONSOLE_ORIGINS"),
                                     reason="not an https origin (scheme://host[:port])")
        origins.append(origin)
    if origins:
        return tuple(dict.fromkeys(origins))
    own = _origin_of(public_url)
    return () if own is None else (own,)


def console_origins_required(settings: "Settings") -> tuple[str, ...]:
    """The console origins of a server that signs people in, or a `ConfigurationError` naming the public address when
    there are none. ASKED WHERE THE SIGN-IN IS MOUNTED (`api_auth.mount`), so a server that signs nobody in starts with
    any address, and one that would refuse every sign-in it was set up for says so before the first person meets it."""
    if not settings.console_origins:
        raise ConfigurationError(_which_spelling("PUBLIC_URL"),
                                 reason="not an https address, so no sign-in could return to this server's console")
    return settings.console_origins


def _as_a_browser_writes_it(origin: str) -> Optional[str]:
    """`origin` (lowercase) as a browser writes it in `Origin`, or `None` when it is no origin a sign-in may return to
    (`_ORIGIN`). THE PORT ITS SCHEME IMPLIES IS LEFT OUT, because a browser leaves it out: `https://host:443` kept as it
    was typed would match no console, its own included."""
    if not _ORIGIN.fullmatch(origin):
        return None
    return origin.removesuffix(":443" if origin.startswith("https:") else ":80")


def _origin_of(url: str) -> Optional[str]:
    """The origin of an address as a browser writes it, or `None` when it is not one a sign-in may return to. The
    address may carry a path, the prefix a proxy serves this server under; an origin has none."""
    try:
        parts = urllib.parse.urlsplit(url.lower())
    except ValueError:                    # a bracket that opens no IPv6 address
        return None
    return _as_a_browser_writes_it(f"{parts.scheme}://{parts.netloc}")


def _public_url(raw: Optional[str]) -> str:
    """The configured public origin, or the shipped one; never with a trailing slash, so a
    path appended to it is one slash and not two.

    UNSET, THE SHIPPED ADDRESS IS TAKEN AND THE JOURNAL SAYS SO, on every start (`_announced_signup`'s shape). It is the
    right address on one server and another server's on every other, where the links in a review comment lead away and the
    console's sign-in is refused, and nothing in the environment tells the two apart. NOT REFUSED for that reason: the
    server the address belongs to starts without the setting."""
    value = (raw or "").strip().rstrip("/")
    if value:
        return value
    print(f"diffox: {_which_spelling('PUBLIC_URL')} is not set, so this server's address is taken to be "
          f"{Settings.public_url}, for the links in review comments and for the console's sign-in; a server at any other "
          "address has to set it", file=sys.stderr)
    return Settings.public_url


def load_database_url() -> str:
    """`DATABASE_URL` alone, refused the same way `load` refuses it.

    🔴 FOR THE MIGRATION, which used to call `load()` and therefore demanded
    `GITHUB_WEBHOOK_SECRET` and `GITHUB_APP_ID` — credentials a schema change never
    touches. An operator applying one had to hold the App's secrets to do it, and the
    end-to-end job died on exactly that the first time it ever reached the migration.

    It reads through `_usable` and raises `ConfigurationError`, so absent and empty stay
    ONE state with one message here too; a second notion of "missing" living beside the
    first is how the two drift.
    """
    url = _usable("DATABASE_URL")
    if url is None:
        raise ConfigurationError("DATABASE_URL")
    return url


def load() -> Settings:
    """Read the environment once, at startup, and refuse it if it is incomplete.

    Reads `os.environ` and nothing else. No `.env` file: on a hosted worker the
    secrets arrive from Secret Manager as process environment (design §8), and a
    module that also reads a file would make a test's `monkeypatch.delenv` a lie
    about what the service sees.
    """
    required = {name: _usable(name) for name in _REQUIRED}
    missing = [name for name, value in required.items() if value is None]
    if missing:
        raise ConfigurationError(*missing)

    # Blank is absent here too, and that is what makes the field comments true
    # rather than aspirational: `GITHUB_APP_PRIVATE_KEY_PATH=""` would otherwise
    # be a path that exists as a value and fails as a file, which is exactly what
    # `app_private_key_path` says it is never allowed to be.
    # THROUGH `naming`, WHICH TAKES BOTH SPELLINGS. `_usable` still holds the rule for
    # the names this project did not choose (`DATABASE_URL`, the GitHub ones); these
    # three are ours and are mid-rename, so they are read by suffix.
    _announce_a_retired_password(naming.usable("ADMIN_TOKEN"), naming.usable("OPERATORS"))
    cap = naming.usable("DAILY_REVIEW_CAP")
    suggest = naming.usable("SUGGEST_FIXES")
    open_signup = naming.usable("OPEN_SIGNUP")
    titles = naming.usable("FINDING_TITLES")
    line = naming.usable("CHANGE_LINE")
    reader = naming.usable("READER_MODEL")
    in_flight = naming.usable("IN_FLIGHT_PER_INSTALLATION")
    key_path = _usable("GITHUB_APP_PRIVATE_KEY_PATH")
    client_id = _usable("GITHUB_CLIENT_ID")
    client_secret = _usable("GITHUB_CLIENT_SECRET")
    session_secret = naming.usable("SESSION_SECRET")
    public_url = _public_url(naming.usable("PUBLIC_URL"))

    # NO PADDLE SINCE 2026-12-02 (cleanup 8c of the own-key program): no `DIFFOX_PADDLE_*` name is read, so a box that still
    # sets them, an unknown `PADDLE_ENV` included, starts as one that does not (`test_no_paddle_is_left.py`).
    # NO JUDGMENT SEAT SINCE 2026-11-23: `DIFFOX_JUDGMENT_MODEL` is read by nothing, so a box
    # that still sets it starts as one that does not.
    arm_repos = _arm_repos(naming.usable("ARM_REPOS"))
    one_block_repos = _one_block_repos(naming.usable("ONE_BLOCK_REPOS"))
    comment_v2_repos = _comment_v2_repos(naming.usable("COMMENT_V2_REPOS"))
    ask_repos = _ask_repos(naming.usable("ASK_REPOS"))
    scan_repos = _scan_repos(naming.usable("SCAN_REPOS"))
    code_scan_repos = _code_scan_repos(naming.usable("CODE_SCAN_REPOS"))
    osv_scanner = (naming.usable("OSV_SCANNER") or Settings.osv_scanner).strip()
    osv_db_dir = (naming.usable("OSV_DB_DIR") or "").strip() or None
    default_arm = _default_arm(naming.usable("DEFAULT_ARM"))
    ultra = _ultra_selectable(naming.usable("ULTRA_SELECTABLE"))
    ultra_arm = _ultra_arm(naming.usable("ULTRA_ARM"))
    # THE BACKUP ANTHROPIC KEY, read for its journal line and kept nowhere. SPELLED OUT and
    # not `ANTHROPIC_KEYS[1]`: `conftest._consulted` derives every name this
    # function reads from its own source, so a name read through a variable is one no
    # settings test would clear from the developer's shell.
    _announced_backup_key(_usable("ANTHROPIC_API_KEY2"))

    return Settings(
        database_url=required["DATABASE_URL"],
        webhook_secret=required["GITHUB_WEBHOOK_SECRET"],
        # A string, not an int. Nothing does arithmetic on an App id — it is the
        # `iss` claim of the installation JWT — and `int()` here would answer a
        # typo with a `ValueError` about base 10 instead of with the name of the
        # variable, which is the whole job of this function.
        app_id=required["GITHUB_APP_ID"],
        app_private_key_path=key_path,
        daily_review_cap=(Settings.daily_review_cap if cap is None
                          else _announced_cap(cap)),
        reviews_in_flight_per_installation=(
            Settings.reviews_in_flight_per_installation
            if in_flight is None
            else _slots(in_flight)
        ),
        # THE WORDS AN OPERATOR TYPES, not `bool()` of the string — which would read
        # `PROOFREAD_SUGGEST_FIXES=false` as ON. Anything unrecognised stays ON, because
        # a typo in a kill switch must not silently disable the product.
        suggest_fixes=(Settings.suggest_fixes if suggest is None
                       else suggest.strip().lower() not in _OFF),
        finding_titles=(Settings.finding_titles if titles is None
                        else titles.strip().lower() not in _OFF),
        change_line=(Settings.change_line if line is None
                     else line.strip().lower() not in _OFF),
        # `in _ON` and not `not in _OFF`: the field's own comment says which mistake
        # this polarity is paying for.
        open_signup=_announced_signup(open_signup),
        # `usable` already refused a blank; `strip()` here only removes what a unit
        # file's trailing space would otherwise send to the vendor as part of the id.
        reader_model=_reader_model(reader),
        github_client_id=client_id,
        github_client_secret=client_secret,
        session_secret=session_secret,
        key_vault_public_key_path=naming.usable("KEY_VAULT_PUBLIC_KEY_PATH"),
        key_vault_private_key_path=naming.usable("KEY_VAULT_PRIVATE_KEY_PATH"),
        public_url=public_url,
        operator_ids=_operators(naming.usable("OPERATORS")),
        console_origins=_console_origins(naming.usable("CONSOLE_ORIGINS"), public_url),
        arm_repos=arm_repos,
        one_block_repos=one_block_repos,
        comment_v2_repos=comment_v2_repos,
        ask_repos=ask_repos,
        scan_repos=scan_repos,
        code_scan_repos=code_scan_repos,
        osv_scanner=osv_scanner,
        osv_db_dir=osv_db_dir,
        default_arm=default_arm,
        ultra_selectable=ultra,
        ultra_arm=ultra_arm,
    )
