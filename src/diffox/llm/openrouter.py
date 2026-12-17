"""An OpenRouter stand-in for `LLMClient`, and the vendor the `flash` tier runs on.

Duck-typed to `complete_structured(system=, user=, schema=, model=, effort=,
cache_prefix=, cache_user=)`, so every stage of the engine accepts it unchanged —
the same contract `GeminiClient` satisfies.

WHY A THIRD VENDOR. Measured on the arm run today, 92% of the Gemini side's billed
output was thinking tokens, and that term alone was 81% of the whole bill. So the
finder's price is set by how much it reasons, not by its sticker rate — and
`deepseek/deepseek-v4-flash-0731` is an order of magnitude under Flash whichever
day you read the catalogue. On the measured token load (250,245 in, 178,375 out),
priced 2026-08-29 off `PRICE_BY_MODEL` below and `GeminiClient.PRICE_BY_MODEL`:
$0.0273 against $0.8566 at AI-Studio STANDARD, which is the tier the shipped path
actually pays — 31x. It survives being wrong: at FIVE TIMES the thinking volume it
is still 9x cheaper.

🔴 THE RATES ARE NOT RESTATED HERE, AND THE PARAGRAPH THIS REPLACED IS WHY. It read
"$0.252 per 1M output against Flash's $3.75 flex", which was wrong twice over by the
time anyone checked: $0.252 was two catalogue revisions old (the row below has since
been corrected on 2026-08-18 and again on 2026-08-29), and $3.75 is Flash's STANDARD
rate, not its flex — flex is half of it. A prose copy of a number two tables already
hold is the duplication `CLAUDE.md` calls the defect; the ratio above is arithmetic
over those two tables and the price audit is what keeps them honest.

TWO GATES WERE MEASURED BEFORE ANY OF THIS WAS WRITTEN, for $0.000244, because
neither is measured by any public index and either would have killed the design:

    strict json_schema output   parsed cleanly, 2 findings
    verbatim quoting            both spans EXACT, 0 unanchored
    reasoning share             85% of completion (Gemini: 92%)

The second is the one that matters. The whole pipeline rests on snippet anchoring —
the finder returns `existing_code` and a deterministic sliding-window match derives
the position — so a model that paraphrases the line it quotes produces findings K0
kills as unanchored however good its reasoning was.

WHAT THIS FILE DELIBERATELY REPEATS FROM `gemini.py`, because that file paid for it:
a request timeout (a 50-PR run once sat at 36/50 for 13h42m with its process alive
and healthy in `ps`), a retry that forwards the same body (the Gemini retry once
dropped the context and the lens reported on an empty change — silently, under
exactly the pressure that causes retries), and a loud raise on an empty answer
rather than an empty finding list.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
import datetime
from typing import Optional

from diffox import naming
from diffox.config import Config
from diffox.llm.call_stage import current_label, current_stage
from diffox.llm.envfile import require_key

URL = "https://openrouter.ai/api/v1/chat/completions"

# The engine speaks five effort levels; this provider's reasoning dial takes three.
# `xhigh` and `max` SATURATE rather than erroring: a stage asking for more thinking
# than the vendor sells should get the most it has, not a 400 in the middle of a
# review that has already paid for HUNT.
#
# THE MAPPING IS ACCEPTED. ITS EFFECT IS UNMEASURED — and on the one draw taken so
# far it did not point the way the names do:
#
#     reasoning param      completion   reasoning   share
#     (omitted)                   805         497     62%
#     {"effort": "low"}         1,019         754     74%
#     {"effort": "high"}          877         380     43%
#     {"enabled": False}          324           0      0%
#
# `low` produced MORE reasoning than `high`. One draw of a stochastic model is not
# evidence that the dial is inverted; it is evidence that whatever the dial does is
# smaller than the noise at this sample size. Read this table as "the level names
# have not been shown to do anything", not as "they work".
#
# Contrast `gemini.py`, where the equivalent knob is a hard token budget (low 512,
# high 16384) and the effect is arithmetic. There is no such lever here.
#
# `{"enabled": False}` IS decisive: reasoning goes to exactly zero and completion
# drops 60%. Since 85% of this model's billed output is reasoning, that is the
# largest cost lever the vendor exposes — and deliberately NOT wired to an effort
# level, because turning thinking off is a quality decision that needs its own
# measurement, not a mapping choice smuggled into a lookup table.
_REASONING = {"low": "low", "medium": "medium", "high": "high",
              "xhigh": "high", "max": "high"}
#: What a caller who asked for reasoning OFF gets from a seat that refuses to turn it off:
#: the least the vendor sells, and NOT the engine's own dial (`Config.effort`, `high` in
#: production), which the first fallback reached for. The caller's intent was "none",
#: and the nearest honest substitute is the minimum. Measured on the translation call
#: (two findings, two draws per level, in parallel, 2026-09-06): low 23.3/26.8 s at
#: $0.00051/$0.00055, medium 28.1/21.5 s, high 30.5/34.6 s at $0.00078/$0.00085 — inside
#: the noise for latency, a third cheaper on the bill, and never slower.
_LEAST_REASONING = {"effort": "low"}

# Retryable in the OpenAI-compatible dialect. Capacity and rate limits are transient;
# a 400 is a request this client built wrong and retrying it only spends latency.
#
# 402 IS DELIBERATELY ABSENT. It means the balance is gone or a per-key cap is
# exhausted — a condition that cannot clear by waiting, and in a 50-way sweep
# retrying it multiplies one billing problem by fifty.
_RETRYABLE = ("429", "500", "502", "503", "504", "overloaded", "rate limit",
              "timeout", "temporarily unavailable",
              # A 200 whose body will not parse. Kept as a phrase rather than a
              # sentinel type because this list is matched against the message text,
              # and `_parse` is the only thing that emits it.
              "not json from openrouter")


def is_timeout(exc: BaseException) -> bool:
    """A clock that ran out — the one condition no classifier may put back in a retry.

    🔴 IT GATES THE WHOLE RETRY DECISION AND NOT ONE HALF OF IT. `transport_blip` already
    refuses a timeout, and that decided NOTHING: both clients asked
    `any(marker in text) or transport_blip(exc)`, so a timeout whose MESSAGE carried a
    retryable marker was retried anyway. Measured with httpx 0.28.1 —
    `ReadTimeout("timeout")` matches `_RETRYABLE`'s `"timeout"`, and `PoolTimeout`'s own
    wording is `timeout waiting for a connection`, so EVERY connection-pool timeout took
    the retry branch. The negative control that exists to catch this passed only because
    it happened to raise httpx's `timed out`, which misses `timeout` by one space: the
    fixture that agrees with the code and nothing else, which `CLAUDE.md` says mutation
    testing does not catch.

    WHY NEVER, AND IT IS THE EXPENSIVE HALF: a lens `ReadTimeout` has already spent this
    client's whole 600 s read gap out of `engine.TIMEOUT_S`'s 900 s. A retry cannot
    rescue the lens — it spends what is left of the review's wall clock and kills the run
    instead of one lens.
    """
    import httpx  # noqa: PLC0415 - lazily, like `_post`'s own import

    return isinstance(exc, httpx.TimeoutException)


def transport_blip(exc: BaseException) -> bool:
    """A connection that broke, as opposed to a request the gateway answered badly.

    🔴 NOT AN ENTRY IN `_RETRYABLE`, AND IT CANNOT BE ONE. That list is matched against
    the message TEXT and no httpx transport error's text contains any of its keys:
    `ReadTimeout` says `timed out` against a key of `timeout`, `ReadError` says
    `Connection reset by peer`, `RemoteProtocolError` says `peer closed connection
    without sending complete message body`. Measured over 2851 stored runs: of 1235
    recorded `lens_failures`, 217 were transport failures (RemoteProtocolError 156,
    ReadTimeout 60, ConnectError 1) and ZERO matched the rule — so a gateway that
    dropped the connection killed a lens on attempt 0 while a 503 BODY, which is text,
    was tried twice more. Classified by TYPE because that is what the condition is; the
    text belongs to the vendor and may say anything.

    A TIMEOUT IS NOT A BLIP — definitionally, since the connection worked and the clock
    is what ran out — and `is_timeout` is the ONE reading of that condition in this file.
    It is asked again as a gate in front of the whole retry decision, because being
    excluded here excludes it from this classifier only.

    `Throttled` is a `GatewayError` and is untouched by this: a 429 classifies by the
    status it was constructed with, and still reads the provider's own window.

    SHARED WITH `llm/gemini.py`, which imports it rather than retyping the condition:
    `google-genai` sends through `httpx.Client.send` and catches no transport error, so
    the same exceptions escape its client too.
    """
    import httpx  # noqa: PLC0415 - lazily, like `_post`'s own import

    return isinstance(exc, httpx.TransportError) and not is_timeout(exc)


#: Anthropic's own endpoint on the gateway, by the name `only` accepts, for the pin in `_VENDOR_PIN` below. It
#: was the one company the reader seat's fallback could reach, and that fallback's factory passed it explicitly
#: so that `DIFFOX_PROVIDER` could not override it; the fallback is gone since 2026-10-23 (`llm/reader_seat`),
#: and no customer review reaches the gateway. Read off the endpoint listing on 2026-10-06.
GATEWAY_ANTHROPIC_PROVIDER = "Anthropic"

#: Vendor prefix -> the host every published measurement for that vendor ran on.
#:
#: A gateway id names a MODEL, not a seller. `openai/gpt-5.6-luna` is served by
#: OpenAI at $0.10/$0.60 per 1M (the 50%-off campaign rate, three endpoint tiers)
#: AND by Azure at $0.20/$1.20 with `discount: 0`, AND by Amazon Bedrock. Unpinned,
#: the gateway picks; the shipped configuration would then cost up to twice what was
#: measured, decided per call by a router nobody asked — the same uncontrolled
#: variable `--finder-provider` was built for on the DeepSeek tier, where 43-57% of
#: an arm ran on fp4 weights.
#:
#: DEFAULTED PER VENDOR RATHER THAN GLOBALLY, because a global default is wrong for
#: every other prefix this client answers for: `deepseek/` has one upstream and
#: `x-ai/` another, so pinning them to "OpenAI" would 404 mid-review. An explicit
#: `provider=` still wins, so `--finder-provider Morph` is unaffected.
#:
#: This is a SHIPPING control, not a benchmark one: every luna arm measured on
#: 2026-08-14 ran with `PROOFREAD_PROVIDER=OpenAI` in the operator's environment,
#: and an environment variable nobody sets in production is not a configuration —
#: it is a number that happened to be true while someone was watching.
_VENDOR_PIN = {
    # ONLY ANTHROPIC MAY ANSWER A CLAUDE ID. The gateway serves Claude from more than one company, and any
    # other would be a processor the privacy page does not name. The pin was the reader seat's fallback's
    # until 2026-10-23, when that fallback was removed (`llm/reader_seat`); it stays for whatever asks the
    # gateway for Claude.
    "anthropic/": GATEWAY_ANTHROPIC_PROVIDER,
    # 🔵 THE SHIPPED FINDER SINCE 2026-09-27, AND ABOVE `openai/` BECAUSE `_vendor_pin` TAKES
    # THE FIRST PREFIX THAT MATCHES. Under that row this id would go to `OpenAI`, whose
    # endpoint for it is not zero-retention: asked for `zdr` there, the gateway answers 404
    # "no endpoints found matching your data policy" (probed 2026-09-27). Azure serves it on
    # three ZDR endpoints, named here by TAG — `only` takes tags, and a tag names one
    # endpoint where the company name would name all three: `azure`, and the regional
    # `azure/us` and `azure/eu`. WHAT EACH CHARGES IS NOT REPEATED HERE: it moved once already
    # (`PRICE_BY_MODEL`'s note on this id). The corpus arms that decided the seat ran this exact
    # list (`Config.finder_model` has their table).
    #
    # A PREFIX, AND IT SPEAKS FOR `-pro` ON PURPOSE: on 2026-09-27 the same listing carried
    # the same three Azure endpoints for `openai/gpt-6-luna-pro`, at the same prices.
    "openai/gpt-6-luna": "azure,azure/us,azure/eu",
    "openai/": "OpenAI",
    # 🔵 THE SHIPPED SEAT, AND THE PIN IS THE SEAT'S WHOLE REASON. Two companies serve
    # this id through the gateway — `Google` (Vertex) and `Google AI Studio` — and only
    # the first answers under the no-training/no-retention policy this seat was chosen
    # for. Unpinned, 16 of 264 lens calls on 2026-09-22 went to AI Studio; pinned, 264
    # of 264 went to `Google`. A review that lands on the other company is not a slower
    # review, it is the promise broken silently.
    #
    # HERE AND NOT IN `Config.provider_only`: that field is global and this is a property
    # of ONE id's roster. As a default it made every call to a differently-pinned id
    # (`deepseek/...` -> `Baidu`) raise on an empty intersection.
    #
    # THE COST IS LATENCY AND IT IS RECORDED: the same 19 PRs ran 42s per review unpinned
    # and 68s pinned, with 429s in the pinned draw's rows — one company cannot shed a rate
    # limit onto the other. One draw each, so read the sign and the mechanism.
    "google/gemini-3.8-flash": "Google",
    # 🔴 `deepseek/deepseek-v4-flash-0731` HAD A ROW HERE AND HAS NONE NOW. It named `Baidu`,
    # the one endpoint the measured arm ran on, and on 2026-12-10 the vendor's listing of
    # this id stopped carrying Baidu at all — so every call under the pin was a request for
    # an endpoint nobody serves, and the price audit failed every pull request over a
    # route that no longer exists. No other company was measured, and a pin is the name of a
    # measurement: writing another one here would have claimed a result nobody has.
    #
    # WHAT THE PIN WAS FOR STILL HOLDS, and it is why this id is not a seat. One measurement
    # put 21 calls across TEN endpoints of it and FIVE RETURNED ZERO THINKING TOKENS, at a
    # 10x price spread and a 15x latency spread — half the roster serves this model as a
    # different product, and nothing in the answer says which one arrived. Unpinned, a call
    # lands wherever the gateway sends it, so a number measured on this id today does not
    # continue the Baidu arms. Whether it carries a row is configuration, so it is asserted
    # and not only said: `tests/llm/test_openrouter_provider_policy.py`.
    # FOUR NAMES, NOT ONE, AND THAT IS THE MEASUREMENT. Every other row here pins a
    # single company because a single company was what got measured. This id was
    # measured differently: on 2026-08-31 Baseten answered 429 for a solid hour while
    # its own listing read 114 tps and 99.09% uptime, and Novita went 429 -> healthy
    # inside the same hour. A one-name pin on this model is a bet on which hour the
    # review runs.
    #
    # THE FOUR ARE NOT INTERCHANGEABLE ON PRICE ALONE — they are the four that PASSED.
    # One call per endpoint per mode, $0.000499: Z.AI and Relace answer a strict
    # `json_schema` with 200 and PROSE, which in a lens call is a dead lens no error
    # surfaces. These four parse under `json_object` (the mode `_NO_STRICT_JSON_SCHEMA`
    # selects for this id) and all four are fp8 at $0.075/$0.25 — so the pin buys
    # resilience without buying a price tier, and cannot drift onto the fp4 endpoint
    # sitting one row above them in the catalogue.
    #
    # A SATURATED ENDPOINT LEAVES ON ITS OWN. `allow_fallbacks` is off under any pin,
    # so the pool is the whole world; `_COLD` is what moves a call inside it when one
    # of the four starts refusing, which is the condition this list was written for.
    #
    # 🔴 THE ROW ABOVE WAS RETIRED 2026-09-01 AND ITS THREE GUARANTEES MOVED, each to a
    # place that keeps it more completely than the pin did. The pin was
    # `"z-ai/glm-5.3-flash": "DeepInfra,Novita,Z.AI,GMICloud"`; what replaced it is
    # `Config.provider_sort="throughput"` + `provider_quantizations="fp8,unknown"` +
    # `provider_require_parameters=True`, which is configuration and not a constant.
    #
    #   1. "cannot drift onto the fp4 endpoint" -> the quantizations ALLOWLIST, which
    #      excludes all four 4-bit names the vendor uses (int4/fp4/mxfp4/nvfp4) and any
    #      fifth one added later, where a pin excluded only the endpoints it did not
    #      name. Measured 2026-09-01: this id serves exactly two precisions, fp8 (13
    #      endpoints) and unknown (9), and a `quantizations: ["fp4"]` request answers
    #      404 — there is no fp4 endpoint left to drift onto today.
    #   2. "the four that PASSED under json_object" -> `require_parameters`, plus the
    #      same one-call-per-endpoint check run again on the fast half: Friendli, Makora
    #      and Modal each answered `json_object` with parseable JSON. `require_parameters`
    #      is what removes BaseTen, which declares NEITHER `response_format` NOR
    #      `structured_outputs` and is the fastest endpoint on the board (tp50 100).
    #   3. "a saturated endpoint leaves on its own" -> `allow_fallbacks`, which stays ON
    #      here precisely because there is no `only`. THAT is why the pin had to go
    #      rather than be widened: fallbacks are off under any pin, and on 2026-09-01
    #      the fast endpoints refused 5 of 8 real-body calls (Makora 0/2, Wafer 0/2,
    #      Friendli 1/2) while 8 of 8 filtered requests succeeded by falling through.
    #      The comment two paragraphs up predicted this — "a dead review the first time
    #      one endpoint is busy" — about the filter; it is true of the pin instead.
    #
    # WHAT THE PIN COST, and why speed was worth this trade: under it every one of a
    # measured run's 304 calls landed on Z.AI, the slowest endpoint in the pin (tp50 23
    # against Makora 72 and Friendli 59), because `allow_fallbacks=False` plus four
    # equal prices makes the choice deterministic. Production ran 772.3s per review on
    # 2026-09-01 where the same seat on gemini-3.7-flash ran ~60s.
}


#: Every model-id prefix that routes to THIS client, and the one place it is written.
#:
#: THE GATEWAY'S OWN KNOWLEDGE, so it lives with the gateway. It had two readers —
#: `harness/cli.py::build_client` decides which prefixes to REGISTER, and an evaluation
#: tool, since deleted, decided both whether to build the client and what it RECEIVED —
#: and each of them used to carry a hand-written copy. Measured 2026-08-14: `openai/`
#: and `x-ai/` were in the eval tool's copy and not the CLI's, so every arm this
#: project ran on those vendors went around the shipped entry point. `openrouter/` then
#: repeated it on 2026-08-18.
#:
#: HERE RATHER THAN IN THE RESEARCH HARNESS, which is the direction the dependency has
#: to run: the product may not import from it. A parity test over two literals was the
#: previous answer and it is strictly weaker — it proves the copies agree TODAY while
#: leaving two places to edit, and the pull request that introduced it claimed both
#: already derived from one constant when neither did.
#:
#: The alias seams `deepseek-fast/` and `pinned/` are deliberately NOT here: they
#: name no vendor, they are a routing fiction, and each has its own client built
#: with different settings.
#: `stealth/` added 2026-08-21 for `stealth/ox-alpha`. A cloaked id names no vendor by
#: design, which changes nothing here — this tuple answers "does THIS client speak that
#: prefix", not "who makes the weights" — but it does mean `_VENDOR_PIN` deliberately
#: has no entry: there is one endpoint, so there is nothing for a default pin to choose
#: between, and a pin naming a company the id refuses to name would be a fiction.
#:
#: WHAT IS NOT NEUTRAL ABOUT IT: a cloaked endpoint is cloaked because the vendor is
#: collecting the traffic. That is acceptable for a benchmark whose corpus is public
#: GitHub pull requests and is NOT a shipping decision.
#: `z-ai/` added 2026-08-31, and the way it was missing is the argument for this
#: constant restated. The finder seat took `z-ai/glm-5.3-flash` and ran nine calls on
#: it; the corridor seat asked the router for the same id and got "no client for
#: model". So the run PAID for the finder and published nothing — a gate and the value
#: it selects searching different sets, which is the failure this file's rules name
#: first. It is not loud at startup, and the money is spent before it is visible.
#: `meta/` added 2026-09-02 for the seat `Config.finder_model` then took, and it is the
#: `z-ai/` paragraph above spent rather than re-argued: without this entry the finder
#: seat would have run and been billed while the corridor seat asked the router for the
#: same id and got "no client for model" — a paid run publishing nothing, not loud at
#: startup. Found before the first arm by reading this constant rather than by a run.
#:
#: NO `_VENDOR_PIN` AND NO `_VENDOR_POLICY` ENTRY, for `stealth/`'s reason exactly: the
#: id has ONE endpoint (the vendor's own, read live from `/api/v1/models/{id}/endpoints`),
#: so there is nothing for a pin to choose between and nothing for `sort` to order.
#: `quantizations` would be actively WRONG here — that field is an allowlist and the
#: paragraph above refuses `unknown` on measurement, but this endpoint's declared
#: precision IS `unknown` and it is the only one, so the allowlist that protects the GLM
#: seat would leave this id with no endpoint at all. `require_parameters` is moot for the
#: same reason: the single endpoint declares `structured_outputs`, measured honouring a
#: strict schema 3/3 on real bodies.
#: `google/` STAYS FOR A RELATIONSHIP, not for a dial this module no longer reads:
#: `gemini_model_in` matches the bare `gemini-` id, so without this entry a config
#: naming the vendor-prefixed id built no client at all — quietly, after argument
#: parsing. That failure mode survives the dials that used to be the reason written here.
GATEWAY_VENDOR_PREFIXES = ("deepseek/", "x-ai/", "openai/", "openrouter/", "stealth/",
                           "z-ai/", "meta/", "google/")

#: Anthropic model id -> the gateway's own id for THE SAME model. It served the reader seat's one fallback
#: attempt until 2026-10-23, when the fallback was removed (`llm/reader_seat`): no product path reads it
#: since, and `reader_seat.route` no longer asks for a row here. A MAP AND NOT A DERIVATION, for
#: the judgment seat's `GATEWAY_MODEL`'s reason (deleted with that seat on 2026-11-23): the gateway spells models its own way, and an id built by
#: string surgery is a guess sent on trust. Read off the catalogue on 2026-10-06.
#:
#: `anthropic/` IS NOT A GATEWAY PREFIX ABOVE, and that is deliberate: the tuple names the ids that are
#: a seat of the gateway's own, and a reader seat spelt `anthropic/...` is refused (`reader_seat.route`).
#:
#: `claude-haiku-5-5` IS THE LITE ARM'S READER SEAT (`arms.READER_SEATS`), read off the same public catalogue on
#: 2026-10-21 with no key and no call: the id is listed and one of its endpoints is Anthropic's own, the one the
#: pin below names. No call through it has been made.
GATEWAY_ANTHROPIC_MODEL: dict[str, str] = {
    "claude-sonnet-5-5": "anthropic/claude-sonnet-5.5",
    "claude-haiku-5-5": "anthropic/claude-haiku-5.5",
}

#: WHOSE PRICE A ROW OF THIS CLIENT CARRIES: the two words it writes into `cost_source`
#: (`_record_attempt`), and what a reader of the call ledger recognises a GATEWAY row by. A
#: direct client prices its calls itself and says "table" or "missing"; only this one answers
#: to an invoice. The hosted service reads this tuple (the spend's gateway share), so the
#: writer and the reader of that column cannot come to spell it two ways.
COST_SOURCE_INVOICE, COST_SOURCE_BYOK = "invoice", "byok"
GATEWAY_COST_SOURCES = (COST_SOURCE_INVOICE, COST_SOURCE_BYOK)


#: Router slug -> the plugin id that slug reads its own settings from.
#:
#: TWO IDS FOR ONE FEATURE, and getting it wrong fails silently. The vendor's page:
#: "Each slug only reads settings sent under its own plugin id. Settings sent under
#: the other slug's plugin id are accepted but silently ignored" — `cost_tier`,
#: `allowed_models` and `excluded_models` alike. So a request that names
#: `openrouter/auto-beta` while sending `{"id": "auto-router", "cost_tier": "medium"}`
#: gets a 200, gets an answer, gets billed, and runs in the UNSET band while the
#: operator reads `medium` off their own config. That is this repository's most
#: expensive defect class arriving from outside: a record that cannot distinguish the
#: band it asked for from the band it got.
#:
#: A dict rather than a suffix rule, because the mapping is the vendor's and has no
#: pattern to derive: `openrouter/auto` -> `auto-router` is not `<slug>-router` any
#: more than `openrouter/auto-beta` -> `auto-beta-router` is.
_ROUTER_PLUGIN = {
    "openrouter/auto": "auto-router",
    "openrouter/auto-beta": "auto-beta-router",
}


#: WHICH ENDPOINTS ARE CURRENTLY TOO BUSY TO ASK, process-wide and thread-safe.
#:
#: MEASURED 2026-08-31, and this registry is what that measurement asked for. A
#: 50-worker arm pinned to `only: [DeepInfra, GMICloud]` put 64 of 116 calls into a
#: 429 — and every one of them, success and failure alike, was DeepInfra. GMICloud was
#: never asked, not once. The gateway picks inside `only` on its own preference, and
#: the retry below re-sends the SAME body, so a saturated endpoint gets asked again
#: while an idle sibling in the same allowlist sits unused.
#:
#: The attribution was already on the wire and simply not being read: the 429's
#: `metadata.provider_name` names the endpoint that refused. `_record_attempt` writes
#: `provider: "unknown"` for a failed call because there is no response to read it
#: from, which is why the usage rows could not answer "who throttled us".
_MAX_COOLDOWN = 120.0

#: The most a provider-named window (`Retry-After`, `X-RateLimit-Reset`) is honoured
#: for. `Retry-After: 3600` is a real answer from a rate-limited endpoint, and sleeping
#: it whole holds the lens thread past the hosted worker's timeout: the worker kills
#: the engine, every billed lens is discarded, and the one permitted re-run can meet
#: the same window. This cap is longer than any backoff this client computes and
#: shorter than the engine's patience by an order of magnitude; the test that pins it
#: names the number so that moving it is a decision rather than a drift.
_MAX_RETRY_WAIT = 60.0
_COLD: dict = {}
_COLD_LOCK = threading.Lock()


def _cooldown_seconds(provider: str, consecutive: int) -> float:
    """How long to stop asking an endpoint that just returned 429.

    TEN SECONDS IS A MEASUREMENT, NOT A GUESS, and the guess it replaced was 30s.
    Derived for $0 by replaying the 64 refusals already on disk from the arm that fell
    over at 50 workers, rather than by buying a new experiment: from the moment a
    refusal ended, the next call that endpoint ACCEPTED began after p50 4s, p90 10s,
    max 11s. So the bucket refills in seconds, and a 30s bench would have exiled the
    cheapest endpoint for three times longer than the condition lasted.

    WHAT THE SAME REPLAY SAYS ABOUT WHY IT REFUSED, which is why this window is short
    rather than adaptive: peak in-flight in that arm was 12 calls, and 12 workers on a
    different endpoint the same evening drew zero refusals. We did not saturate it —
    we arrived at a shared upstream bucket that was already near its limit. That is
    what "temporarily rate-limited upstream" says, and it is not a condition our own
    pacing can prevent. The vendor's answer is BYOK; this window only routes around it.

    IT IS A BLUNT INSTRUMENT AND THE RECORD SAYS SO. Across that same window 52 calls
    SUCCEEDED on the endpoint while 64 were refused — it was half-open, not closed, so
    benching it wholesale gives up throughput we could have had. It still beats the
    alternative the replay measured: 48 retries sent back to the same endpoint while a
    sibling in the same allowlist was never once tried.

    DOUBLING, CAPPED AT TWO MINUTES. A bucket that refills in seconds and refuses
    again, and again, is not a busy endpoint — it is a dead one, and doubling walks it
    out of rotation without a second mechanism to decide that. The cap is set below the
    hour-scale flips measured on 2026-08-31 (Novita 429 -> OK, Baseten OK -> 429): no
    endpoint should stay benched long enough to outlive the condition that benched it.
    Emptying the pool is not a risk this function has to carry — `_without_cold`
    declines to bench the last endpoint standing.
    """
    return min(10.0 * (2 ** (consecutive - 1)), 120.0)


def _cold_now() -> set:
    """The endpoints whose cooldown has not yet expired.

    An empty registry answers without reading the clock. That is the common case —
    nothing has been benched — and it keeps `_body` free of a clock call on the path
    every request takes, which two tests noticed by running out of mocked ticks.
    """
    if not _COLD:
        return set()
    now = time.monotonic()
    with _COLD_LOCK:
        return {name for name, (until, _, _last) in _COLD.items() if until > now}


def _mark_cold(provider: str) -> float:
    """Put one endpoint on the bench and answer how long for."""
    now = time.monotonic()
    with _COLD_LOCK:
        until, consecutive, last = _COLD.get(provider, (0.0, 0, 0.0))
        # A refusal that lands while the endpoint is ALREADY cold is the same
        # incident, not a new one: several in-flight workers hit the same wall within
        # milliseconds and counting each would multiply one event by the worker count.
        #
        # AND A STRIKE DECAYS, because without this the counter only ever climbs: an
        # endpoint that refused once at 10:00 and once at 15:00 would be served the
        # second-offence window for a first offence, and a long run would inflate every
        # endpoint's penalty until the pool ran on its cap. `_MAX_COOLDOWN` of warmth
        # is the same span this function would have benched a repeat offender for, so
        # surviving it is the evidence that it is not one.
        if now - last > _MAX_COOLDOWN:
            consecutive = 0
        consecutive = consecutive + 1 if until <= now else consecutive
        seconds = _cooldown_seconds(provider, consecutive)
        if seconds > 0:
            _COLD[provider] = (now + seconds, consecutive, now)
        return seconds


def _provider_named_in(text: str) -> Optional[str]:
    """The endpoint a gateway error blames, or None when it blames nobody.

    READ FROM THE ERROR BODY rather than from the usage row, because the usage row
    cannot know: a call that never got a response records `provider: "unknown"`.
    Verified against 15 stored 429s, every one of which carried
    `"provider_name": "DeepInfra"`. The same field is `null` on at least one other error
    shape (the reasoning-off 400), so None is a real answer and not an error path.
    """
    match = re.search(r'"provider_name"\s*:\s*"([^"]+)"', text)
    return match.group(1) if match else None


def _vendor_pin(model: str) -> Optional[str]:
    for prefix, provider in _VENDOR_PIN.items():
        if model.startswith(prefix):
            return provider
    return None


#: How a MODEL must be reached, where `_VENDOR_PIN` says WHICH endpoint may answer.
#: Keyed by model-id prefix, same matching rule as the pin above.
#:
#: A CONSTANT AND NOT A `Config` FIELD, for the pin's reason and stated there: this
#: describes a property of the MODEL, not a choice the arm made, and `_arm_fingerprint`
#: stamps `vars(config)` — so a new field would refuse to resume every arm on disk. The
#: three `Config.provider_*` fields still exist and still WIN when an arm asks for them,
#: which is what keeps a deliberate experiment expressible and stamped.
#:
#: WHY `z-ai/glm-5.3-flash` NEEDS ONE, measured 2026-09-01. Under the retired pin every
#: one of a measured run's 304 calls landed on Z.AI — the SLOWEST endpoint the
#: pin named (catalogue tp50 23 against Makora 72 and Friendli 59) — because
#: `allow_fallbacks` is off under any pin and four equal prices make the choice
#: deterministic. Production ran 772.3s per review that day where the same seat
#: on `gemini-3.7-flash` ran ~60s.
#:
#: WHAT EACH KEY DOES, and none of them is a preference:
#:   * `sort: throughput` — take the fastest endpoint that survives the other two. The
#:     catalogue now publishes a figure for all 22 endpoints of this id (it reported
#:     `null` when `Config.provider_sort` was written, which is why that docstring says
#:     the dial cannot be read off — checked again rather than inherited), and the
#:     published number tracks measurement: catalogue tp50 29 for Z.AI against 31.5
#:     output-tok/s over 304 real calls.
#:   * `quantizations` — an ALLOWLIST naming every precision admitted, which is how the
#:     four 4-bit names the vendor uses (int4/fp4/mxfp4/nvfp4) and the fifth one added
#:     next quarter are excluded without naming any of them. `bf16` is listed even
#:     though this id serves none, because the same shape will be wanted for
#:     `deepseek-v4-flash-0731`, which Morph serves at bf16.
#:
#:     `unknown` IS NOT ADMITTED, and that decision was reversed by measurement rather
#:     than argued. Admitting it looked necessary because the catalogue puts the fast
#:     half there (Makora tp50 72, Friendli 59, Wafer 57) against Modal's 47 — but on
#:     real-body calls, two draws each, the declared-precision endpoint won on both
#:     axes that matter:
#:
#:         endpoint    ok/n   measured tok/s   json   quantization
#:         Modal       2/2    74.2             ok ok  fp8
#:         Friendli    1/2    122.2            ok     unknown
#:         Makora      0/2    —                       unknown
#:         Wafer       0/2    —                       unknown
#:         DeepInfra   2/2    23.9             ok ok  fp8
#:
#:     So the catalogue UNDERSTATES Modal by 1.6x (47 against 74.2 measured) and the
#:     endpoints `unknown` was going to buy refused 4 of 6 calls. In expectation a 429
#:     costs a retry, so 74.2 at 2/2 beats 122.2 at 1/2 — and this way the seat keeps
#:     the promise this field was written for, that an undeclared precision cannot
#:     promise it is not 4-bit.
#:   * `require_parameters` — refuse an endpoint that does not DECLARE
#:     `response_format`. It removes BaseTen, the fastest endpoint on the board (tp50
#:     100) and one that declares neither `response_format` nor `structured_outputs`, so
#:     the `json_object` request this id sends would be ignored and answered with prose.
#:     Its 429s are not a substitute for this gate: measured 2026-09-01 it refused 3 of 3
#:     real-body calls while its own listing read 99.84% uptime.
#:
#: AND NO `only`, WHICH IS THE POINT. Fallbacks stay on, so a busy endpoint costs a
#: retry instead of the review: on 2026-09-01 the fast endpoints refused 5 of 8 real-body
#: calls (Makora 0/2, Wafer 0/2, Friendli 1/2) while 8 of 8 filtered requests succeeded
#: by falling through.
_VENDOR_POLICY: dict[str, dict] = {
    # THE SAME PROMISE AS THE FINDER'S, for a Claude id on the gateway (the reader seat's fallback's until
    # 2026-10-23): refuse an endpoint that may train on the prompt. Only the keys the endpoint answered under:
    # asked for `zdr` as well, the gateway answered 404 "No endpoints found matching your data policy".
    "anthropic/": {"data_collection": "deny"},
    # THE SHIPPED FINDER'S PROMISE, ON EVERY CALL. The pin names three endpoints; this holds
    # the gateway to the promise they were picked for — `zdr` refuses an endpoint that keeps
    # the prompt, `data_collection: deny` one that may train on it — so a listing that moved
    # one of them off the policy fails the call instead of quietly breaking the promise.
    # `sort: throughput` takes the fastest of the three. NO `quantizations`: Azure declares
    # `unknown` for this id, so an allowlist without it would leave no endpoint at all, and
    # these are the vendor's own weights on its cloud partner, not a re-quantised copy.
    "openai/gpt-6-luna": {"data_collection": "deny", "zdr": True, "sort": "throughput"},
    "z-ai/glm-5.3-flash": {
        "sort": "throughput",
        "quantizations": ["fp8", "bf16"],
        "require_parameters": True,
    },
}


def _vendor_policy(model: str) -> dict:
    for prefix, policy in _VENDOR_POLICY.items():
        if model.startswith(prefix):
            return policy
    return {}


#: A pinned id's endpoints IN THE ORDER THEY ARE ASKED: the first attempt goes to the first
#: tier alone, and each retry moves to the next without waiting, because a different
#: endpoint is not a busy one. The pin (`_VENDOR_PIN`) still names the pool — the price
#: audit bills against it — and this says who in it is asked first.
#:
#: FOR THE SHIPPED FINDER, THIS ORDER: `azure/eu` first; on a rate limit or any other
#: failure, Azure's own endpoint; `azure/us` only as the last resort. MEASURED THE NIGHT OF
#: 2026-09-27, and the measurement is what put EU ahead of the endpoint first proposed for
#: that place. The product-path corpus arm ran 21 of its 62 finder calls under 60 tok/s —
#: the whole of its tail past four minutes — and the same real finder call, sent to one
#: tier alone at the same moment, came back:
#:
#:     tier        calls   under 60 tok/s   tok/s                 source
#:     azure/eu      8          0            150-196               ab_hunt_by_endpoint, default_vs_eu
#:     azure         8          4            25-33 when slow       tier-0 probe, default_vs_eu
#:     azure/us      4          1            28 when slow          ab_hunt_by_endpoint
#:
#: The gateway's own P50 for this id reads 30 tok/s on `azure/us` against 73 on the other
#: two, and 94.9% uptime on `azure/eu` against 100% on Azure's own — which is the cost this
#: order accepts: an EU refusal moves to the next tier at once, while a slow call on the
#: endpoint first proposed would have held a review for minutes. ONE NIGHT'S READING: the
#: box is where the order is checked across the day.
#:
#: A BASE SLUG TIER IS NARROWED WITH `ignore`: `azure` in `only` matches every Azure region
#: (the gateway's own routing rule), so "Azure's own endpoint" is `azure` minus the regional
#: tiers named after it.
_TIERS: dict[str, tuple[str, ...]] = {
    "openai/gpt-6-luna": ("azure/eu", "azure", "azure/us"),
}

#: What the gateway answers when a request's filters leave no endpoint to route to — cured
#: by the next tier, at once. TWO WORDINGS, both read live on 2026-09-27: a policy that
#: matches nothing ("No endpoints found matching your data policy") and an `ignore` that
#: covers every name in `only` ("All providers have been ignored").
_NO_ENDPOINTS = ("no endpoints found", "all providers have been ignored")


def _tiers(model: str) -> tuple:
    for prefix, tiers in _TIERS.items():
        if model.startswith(prefix):
            return tiers
    return ()


def _tier_filter(tiers: tuple, k: int, ignore: list) -> dict:
    """`only`/`ignore` that send a request to tier `k` alone, keeping the arm's own `ignore`."""
    tier = tiers[min(k, len(tiers) - 1)]
    regional = [t for t in tiers if "/" not in tier and t.startswith(tier + "/")]
    names = list(ignore) + [t for t in regional if t not in ignore]
    return {"only": [tier], **({"ignore": names} if names else {})}


# Models that answer a strict `response_format: json_schema` with a 400. Probed live
# 2026-08-11 against `deepseek/deepseek-v4-pro-0813` — the sole model behind
# `review-lite` — which came back "This response_format type is unavailable now" on
# every attempt.
#
# 🔴 THE SECOND HALF OF THAT ARGUMENT HAS EXPIRED, AND THE ENTRY OUTLIVES IT. It read:
# "Its only upstream provider is DeepSeek itself and OpenRouter's own endpoint metadata
# says `structured_outputs: False`, so no `provider=` pin routes around it: the request
# this client BUILDS has to change, not where it is sent." Fetched live 2026-08-21 from
# `/api/v1/models/deepseek/deepseek-v4-pro-0813/endpoints`: TWELVE endpoints, five of
# which declare `structured_outputs: True` — Alibaba, Together, Parasail, Cloudflare,
# Fireworks. DeepSeek itself still declares `False`. So a pin CAN now route around it,
# and the blanket entry sends `json_object` to five endpoints that never refused.
#
# THE ENTRY STAYS ANYWAY, on the evidence this file already paid for: `-0731` below
# fails DIFFERENTLY per provider and two of its three failures are SILENT, so
# "the endpoint declares it" is not "the endpoint honours it" — the same distinction
# `provider_probe.py` exists to measure rather than read off the catalogue. What is
# wrong is the REASON, not the behaviour, and a reason nobody can check is how a
# blanket outlives its evidence. Removing the entry is a measurement
# (`--providers Alibaba,Together,Parasail,Cloudflare,Fireworks`, strict schema, one
# draw each), not an edit.
#
# The vendor is the moving part here, which is why this is stated as a date and a
# fetch rather than as a property of the model. Measured on Alibaba 2026-08-21 under
# `json_object`: 3/3 calls parsed, quotes 3/3 verbatim.
#
# AN EXPLICIT SET, NOT A CATCH-AND-RETRY. Both were considered. Self-healing on the
# 400 (catch it, rebuild the body as `json_object`, resend) needs no maintenance and
# would also cover a model added here later without a code change — but it means the
# first call to any newly-broken model silently spends a wasted attempt on every
# single request, forever, and it risks mistaking some OTHER 400 (a malformed
# schema, a genuinely bad request) for this one and quietly downgrading a request
# that should have failed loud. An explicit, greppable set costs a one-line edit per
# model and fails a DIFFERENT way when it is out of date — see `_call`'s handling of
# an unlisted model below, which was written because a bare provider 400 cost
# someone a two-hour detour today.
#
# Keyed on the id actually put on the wire (`_resolve_model`'s output), because the
# capability belongs to the MODEL, not to any one client instance — `RoutingClient`
# sends both `deepseek/` and `x-ai/` ids to the same `OpenRouterClient`, and the
# per-call `model=` argument is what decides which model a given call is for.
_NO_STRICT_JSON_SCHEMA = {
    "deepseek/deepseek-v4-pro-0813",
    # ADDED 2026-08-13 after the strict path was measured against this model's
    # providers one at a time. `-0813` refuses strict schema outright; this one is
    # worse than a refusal — it fails DIFFERENTLY per provider, and two of the three
    # failures are silent:
    #
    #     provider     strict json_schema            json_object
    #     CoreWeave    answers 1-6 chars of non-JSON  reasons + valid JSON
    #     GMICloud     400 "Provider returned error"  reasons + valid JSON
    #     DeepSeek     400 "Provider returned error"  reasons + valid JSON
    #     StreamLake   —                              reasons + valid JSON
    #     Morph        reasoning silently DISABLED    (bf16, the only one)
    #
    # Measured end to end on one pull request with CoreWeave pinned: 3 of 14 lenses
    # died with "answered with 6 chars that are not JSON", a 21% finder loss that
    # no error surfaced anywhere except `lens_failures`. Under `json_object` all
    # four fp8 providers answer, which is also what makes a MULTI-provider pin
    # possible — and a single-name pin is a single point of failure at 99.07%
    # uptime.
    "deepseek/deepseek-v4-flash-0731",
    # ADDED 2026-08-21, first call ever made to it. `stealth/ox-alpha` declares
    # `response_format` in `supported_parameters` but NOT `structured_outputs`, and the
    # difference is the whole entry: sent a strict `json_schema` it returns 200 with
    # 1,639 characters of MARKDOWN — "**Finding 1 — Silent exception swallowing hides
    # write failures**" — rather than a 400. Same silent shape as CoreWeave on `-0731`
    # above, and it is only loud here because `_parse` refuses a non-JSON 200; a reader
    # of the endpoint catalogue alone would have shipped it.
    #
    # THE MODEL IS NOT THE PROBLEM AND THAT IS WHY THIS IS AN ENTRY RATHER THAN A
    # REJECTION: the prose it returned names the real defect in the probe diff (the
    # `except Exception: pass` that hides failed writes). It ignores the envelope, not
    # the task.
    "stealth/ox-alpha",
    # ADDED 2026-08-31, measured the same way `-0731` above was: one call per
    # provider per mode, $0.000499 for the whole table. The model is NOT incapable
    # of strict schema — it is capable on SOME endpoints, which is worse, because
    # the two that fail return PROSE with a 200 rather than a 400:
    #
    #     provider     strict json_schema   json_object
    #     Novita       429                  429           (rate-limited upstream)
    #     Z.AI         PROSE, 79 chars      parses
    #     DeepInfra    429                  parses
    #     GMICloud     parses               parses
    #     Relace       PROSE, 48 chars      parses        (fp4)
    #     Modal        parses               parses
    #
    # A prose 200 in a LENS call is a dead lens that no error surfaces except
    # `lens_failures` — the 21% finder loss `-0731` cost on CoreWeave, in the same
    # shape. `json_object` answered on every endpoint that answered at all, which
    # is also what makes a MULTI-provider pin possible here; a single name is a
    # single point of failure, and the endpoint this project would have picked on
    # price alone is the one currently returning 429.
    "z-ai/glm-5.3-flash",
}

# The exact phrase OpenRouter returns for this failure, lower-cased for matching
# against `str(exc).lower()` the same way `_RETRYABLE` is. Deliberately NOT added to
# `_RETRYABLE`: retrying an unsupported-schema 400 verbatim just spends latency
# repeating the same rejection — the fix is a different request, not another attempt
# at this one.
_SCHEMA_UNSUPPORTED = "response_format type is unavailable"


def _reason_for(exc: BaseException) -> str:
    """A short, stable token naming WHY an attempt was lost.

    ONE VOCABULARY FOR TWO CLIENTS. `GeminiClient._attempt_row` already writes `"429"`,
    `"503"` and `"type:RemoteProtocolError"`; a histogram that must know which vendor
    wrote a row before it can read the reason is not a histogram.

    THE STATUS IS ASKED BEFORE THE NUMERIC TEXT SCAN AND AFTER TWO PHRASES, and the
    order is the whole subject. `GatewayError`'s docstring carries the measurement that
    bought the structural read; what sits ABOVE it is `_SCHEMA_UNSUPPORTED` and
    `unparseable_200`, because each names a CONDITION no status can — a schema refusal
    and a malformed request are both 400s, and the first is fixed by building a
    different request. The numeric scan BELOW is the fallback for an exception carrying
    no status at all: Gemini's `ClientError`, whose status is inside its message and
    nowhere else.

    This paragraph said "before it is looked for in the message" until 2026-09-16, which
    was true when it was written and false one commit later, when the two phrases moved
    above the status to close a regression. A reader trusting it would have moved them
    back. `CLAUDE.md` names the class: a claim about order belongs beside the order.

    `type:` IS STILL THE LAST WORD AND IS STILL NOT `"unknown"`. What reaches it now is
    an exception with neither a status nor a phrase, which is what `transport_blip`
    describes: errors that say nothing in their text because the connection broke
    before there was a body to say it in.

    🔴 `is_timeout` IS ASKED FIRST AND THAT IS THE CLASSIFIER'S ORDER, NOT A STYLE.
    `_RETRYABLE` matches the message TEXT and carries the word "timeout", so a
    `ReadTimeout("timeout")` or a `PoolTimeout("timeout waiting for a connection")`
    answers to both — and the TYPE is the one that is true. `_call` puts the same veto in
    front of the whole retry decision for the same reason, and the file records what it
    cost to learn it there.
    """
    if is_timeout(exc):
        return "timeout"
    text = str(exc).lower()
    # 🔴 THESE TWO COME BEFORE THE STATUS, AND THE FIRST DRAFT PUT THEM AFTER IT.
    # Both name a CONDITION that a status cannot: `response_format type is unavailable`
    # is a 400, and so is a malformed request — recording both as `400` loses the one
    # distinction a reader acts on, because the schema refusal is fixed by BUILDING A
    # DIFFERENT REQUEST and the other by not sending it. `unparseable_200` is the same
    # shape from the other end: a 200 whose body broke is not a status failure at all.
    # The regression was one commit old.
    if _SCHEMA_UNSUPPORTED in text:
        return "schema_unsupported"
    if "not json from openrouter" in text:
        return "unparseable_200"
    # ASKED BEFORE THE NUMERIC SCAN, AND AGAINST THAT SCAN ONLY — it is the only
    # reading of a status that cannot be wrong. `GatewayError` was told the status by
    # the response object; the scan below is looking for the same number inside a
    # string that also carries 400 characters of the vendor's body. Where both can
    # answer they agree, and where only one can the structural one is true — a 402 or
    # a 520 has no entry in the list at all and used to leave as `type:RuntimeError`.
    #
    # `isinstance(status, int)` AND NOT `is not None`: `google.genai.errors.APIError`
    # sets `.status` to a STRING (`PERMISSION_DENIED`) beside its integer `.code`, and
    # this classifier is shared with the client that raises it.
    status = getattr(exc, "status", None)
    if isinstance(status, int):
        return str(status)
    for code in ("429", "500", "502", "503", "504"):
        if code in text:
            return code
    for phrase in ("overloaded", "rate limit", "temporarily unavailable"):
        if phrase in text:
            return phrase.replace(" ", "_")
    # NOT "unknown": the type is an answer and "unknown" is the absence of one.
    # `transport_blip`'s whole subject is that these errors say nothing in their text.
    return f"type:{type(exc).__name__}"


def _loads(text: str) -> dict:
    """`json.loads` that tolerates RAW CONTROL CHARACTERS inside string values.

    THE DEFECT IT RECOVERS. A finder is required to return `existing_code` as a verbatim
    substring of the diff, and a multi-line quote contains literal newlines. Python's
    `json.loads` rejects those inside a string by default (`Invalid control character`),
    so a model that does not escape them produces a body that is CORRECT in content and
    invalid as JSON. Measured on `stealth/ox-alpha` 2026-08-21: **34 of 142 lens calls
    (24%) died this way**, every one of them a 200 whose text began `{"findings": [...`.
    Forced multi-line quoting on four draws: three carried raw control characters,
    `strict=False` recovered 3 of 3, and 0 were unrecoverable.

    WHY THIS CANNOT CHANGE A PUBLISHED NUMBER. `strict=False` relaxes exactly one rule
    and relaxes it in one direction: every body that parses under the default parses
    IDENTICALLY here, because the default is a strict subset. So no arm whose responses
    were already well-formed can move — only calls that previously raised can now return,
    which is the whole point. `tests/llm/test_openrouter_lenient_parse.py` pins both
    halves, the recovery and the identity.

    IT IS DELIBERATELY NOT A REPAIR. Nothing is rewritten, re-prompted or re-asked: the
    bytes the model sent are parsed with one rule relaxed. A repair instruction would
    change the question every published F1 was measured under, which is the reason the
    second-draw comment below gives for not rewording either.

    ONE FUNCTION, TWO CALL SITES. Both parses in `complete_structured` used to spell
    `json.loads(text)` by hand — `CLAUDE.md`: where the same derivation is written by
    hand in several places, the duplication IS the defect. Leniency on the FIRST parse
    also retires the wasted second draw for this failure shape, which on the measured arm
    was a whole extra model call per affected lens.
    """
    return json.loads(text, strict=False)


def _json_object_instruction(schema: dict) -> str:
    """The schema text `json_object` mode cannot enforce, but the model still needs.

    `response_format: json_object` guarantees only that the reply PARSES as JSON —
    not that it matches any particular shape. That second guarantee lived entirely in
    `json_schema`'s `strict: true`, and dropping to `json_object` drops it too. So for
    a model that cannot take the strict block, the schema has to move from something
    the API enforced to something the PROMPT asks for — the model can still ignore it,
    but the alternative (stating no shape anywhere) is strictly worse, and every stage
    of the engine still does `json.loads` on the answer either way.
    """
    return (
        "\n\nRespond with a single JSON object and nothing else — no prose, no "
        "markdown code fences, no text before or after it. The object MUST conform "
        "exactly to this JSON Schema:\n" + json.dumps(schema)
    )


class GatewayError(RuntimeError):
    """A non-200 from the gateway, CARRYING THE STATUS RATHER THAN SPELLING IT.

    🔴 THE STATUS WAS IN HAND AT `_post` AND WAS RECOVERED 500 LINES LATER BY
    SUBSTRING SEARCH. `_post` had the response object; what it raised was a
    `RuntimeError(f"{status} from OpenRouter: ...")`, and `_reason_for` then looked
    for one of five codes ANYWHERE in that string — a string whose tail is up to 400
    characters of the vendor's own body. Every status the list does not name fell
    through to `type:RuntimeError`, which is the name of a Python class and not of a
    condition.

    MEASURED over the 2851 stored runs on this box: of the recorded `lens_failures`, 99
    carried a gateway status — 400 (54, a model id the gateway does not serve), 402 (43,
    the credit balance gone), 520 (2, Cloudflare's upstream giving up) — and
    `_reason_for` answered `type:RuntimeError` for ALL 99. Three conditions calling for
    three different human responses, in one bucket, in the one record that outlives the
    run. `CLAUDE.md`: a record that cannot distinguish "nothing was wrong" from "the
    stage never ran" is a record of the wrong thing — here it could not distinguish "we
    are out of money" from "that model does not exist".

    IT IS STILL A `RuntimeError`, DELIBERATELY. Every `except RuntimeError` and the
    whole `_RETRYABLE` text match behave exactly as before, so this change moves the
    RECORD and not one retry decision. Whether a 402 or a 520 should be retried is a
    separate question with a separate answer, and answering it here would have hidden
    a behaviour change inside an observability fix.
    """

    def __init__(self, message: str, *, status: int) -> None:
        super().__init__(message)
        self.status = status


class Throttled(GatewayError):
    """A 429 that came with the provider's own window.

    Paid models carry no platform-level request cap here — the documented 20/minute
    applies to `:free` variants only — so a 429 on this path comes from the UPSTREAM
    provider, and its `Retry-After` / `X-RateLimit-Reset` header is the only thing
    that knows how long the window actually is. A fixed exponential backoff burns
    both attempts inside six seconds; against a 30-second provider window that is a
    lost PR rather than a retried call.
    """

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        # 429 IS NOT PASSED IN: this class exists for exactly one status, and a
        # caller free to name a different one could file a 503 as a throttle.
        super().__init__(message, status=429)
        self.retry_after = retry_after


def _window(headers) -> float | None:
    """Seconds the provider asked us to wait, from whichever header carries it.

    `Retry-After` is seconds; `X-RateLimit-Reset` is a millisecond epoch. Both are
    documented on the 429, neither is guaranteed, and a malformed value must fall
    back to the caller's backoff rather than raise inside an error path.
    """
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if raw:
        try:
            return max(0.0, float(raw))
        except (TypeError, ValueError):
            pass
    reset = headers.get("X-RateLimit-Reset") or headers.get("x-ratelimit-reset")
    if reset:
        try:
            return max(0.0, float(reset) / 1000.0 - time.time())
        except (TypeError, ValueError):
            pass
    return None


#: BYOK prices the provider's charge at LIST. `upstream_inference_cost` on a BYOK answer is
#: what the model costs before the gateway's campaign, while the same call on the gateway's
#: own capacity is invoiced at the campaign rate. Measured 2026-09-23 on one request sent
#: twice, identical but for the key: invoice 8.25e-06, BYOK upstream 1.65e-05 — and on
#: 23,355-token cache hits 0.00273225 against 0.0054645. Each entry is `(discount, until)`:
#: what the catalogue's campaign takes off this model, and when that campaign ends.
BYOK_CAMPAIGN = {
    "google/gemini-3.8-flash": (0.5, "2027-01-01T00:00:00Z"),
}


def _is_byok(usage: dict) -> bool:
    """True when the gateway answered on the ACCOUNT'S OWN provider key.

    The only switch, and one predicate for both readers — the price `_billed_cost`
    derives and the `cost_source` the row carries — so the two cannot disagree.
    """
    return "is_byok" in usage and usage["is_byok"] is True


def _billed_cost(usage: dict, model: str,
                 now: Optional[datetime.datetime] = None) -> Optional[float]:
    """What one call cost AS THE GATEWAY WOULD INVOICE IT, or None when that is unknown.

    THE RULE: prices and margins are computed as though every call were bought from the
    gateway; a provider credit that paid for a BYOK call is outside the product. On the
    gateway's own key the answer is `usage["cost"]`. On BYOK the gateway bills only its
    fee and the provider bills the key's owner, so the row takes
    `upstream_inference_cost` — priced at list — times what the campaign takes off
    (`BYOK_CAMPAIGN`), which is the invoice the gateway would have written.

    `is_byok` IS THE ONLY SWITCH. The usage-accounting page says the upstream figure is
    "0 or null" off BYOK; a real ordinary answer carries it, equal to `cost`, so a rule
    that read a non-zero upstream figure as BYOK recorded every ordinary call twice.

    A BYOK answer WITHOUT the upstream figure is None, never the fee alone: the fee is
    $0 inside the monthly allowance, and a recorded $0 is what the price band would
    charge the customer from. None is what `dollars()` prices from the table instead.
    """
    if now is not None and now.tzinfo is None:
        # A naive `now` (the `datetime.utcnow()` idiom) would die as a bare TypeError
        # against the aware campaign end, or — coerced — be read as local time.
        raise ValueError("now must be timezone-aware (UTC); a naive datetime is "
                         "either compared by accident or read as local time")
    if not _is_byok(usage):
        return None if "cost" not in usage or usage["cost"] is None else float(usage["cost"])
    details = usage["cost_details"] if "cost_details" in usage \
        and isinstance(usage["cost_details"], dict) else {}
    if "upstream_inference_cost" not in details or details["upstream_inference_cost"] is None:
        return None
    factor = 1.0
    if model in BYOK_CAMPAIGN:
        discount, until = BYOK_CAMPAIGN[model]
        when = now or datetime.datetime.now(datetime.timezone.utc)
        if when < datetime.datetime.fromisoformat(until.replace("Z", "+00:00")):
            factor = 1.0 - discount
    return float(details["upstream_inference_cost"]) * factor


class OpenRouterClient:
    #: See `LLMClient.prefix_cache_is_shared`. True, and MEASURED rather than
    #: assumed: the probe table in `_body` shows this gateway does no automatic
    #: caching at all, and that the only thing that works is the shared block placed
    #: FIRST in the system turn under an explicit `cache_control` breakpoint — which
    #: is exactly the shape `_body` sends. A block behind the per-lens prompt cached
    #: 0 tokens; in front of it, 5,120 of 5,411. Sharing is therefore real here and
    #: the ensemble's warm-up call pays for itself.
    prefix_cache_is_shared = True
    #: ...AND AN ARM COULD DECLINE IT ANYWAY. The class attribute above is the vendor's
    #: capability; `Config.lens_warmup` was whether THIS arm still thought the warm-up
    #: earned its wall clock on the model it ran, until the lens fan-out it served went on
    #: 2026-11-24 and the field on 2026-11-25 (its note and its numbers are in the history
    #: at `286e1e45`).
    #: The default model's id, named once. It was written out three times — here, as
    #: the `PRICE_BY_MODEL` key, and as `__init__`'s default — which is how `PRICE`
    #: and the table came to hold two different prices for one model.
    DEFAULT_MODEL = "deepseek/deepseek-v4-flash-0731"
    #: $/1M (input, output) per model id, for the rows where the gateway did NOT
    #: state a cost. It states one on ~100% of rows (`usage: {include: True}`), so
    #: this is a fallback — but the fallback is what a shipped id falls into, and a
    #: missing entry bills at `_UNKNOWN_MODEL_PRICE` and warns to stderr on a run
    #: that has already spent the money.
    #:
    #: 🔴 THE CAMPAIGN ENDED, AND THIS CONSTANT WAS 2x LOW UNTIL 2026-08-18. The line
    #: this replaces predicted it — "list is $0.20/$1.20 and this constant will
    #: understate the bill the day the campaign ends" — and the day arrived without
    #: anything checking, which is why the price audit now exists rather than another
    #: warning in a comment.
    #:
    #: Confirmed twice, both against a charge rather than a page. `/api/v1/models`
    #: reports `openai/gpt-5.6-luna` at prompt $0.200 / completion $1.200 /
    #: cache-read $0.020 per 1M. And solving the billed `cost` field (OpenRouter's
    #: own charge, `usage: {include: True}`) against recorded tokens by least squares
    #: returns those three numbers exactly on one arm (14 rows, 2026-08-18) and
    #: returns HALF of each on the three arms run under the campaign — 2,207 rows,
    #: $0.125 / $0.600 / $0.010. So every luna dollar figure this project published
    #: describes half of today's price.
    #:
    #: The `:batch` variant is still served at the old rate ($0.100/$0.600/$0.010),
    #: so the 2x is recoverable by an arm that can tolerate batch latency; that is a
    #: policy question and deliberately not a default here.
    #:
    #: `-pro` is the same underlying model at the same rate — it differs in
    #: `reasoning.mode`, not in price.
    #: 🔴 DERIVED, NOT RESTATED. `PRICE` used to be a second hand-written
    #: `(0.08, 0.252)` for the same model this table keys, and when the price audit
    #: corrected the table on 2026-08-18 the two constants disagreed about one model —
    #: the shape `CLAUDE.md` names: *where the same derivation is written by hand in
    #: several places, the duplication is the defect.* Four tests were pinned to the
    #: stale copy and went red, which is the only reason the disagreement was visible
    #: at all.
    #:
    #: Reasoning tokens are counted INSIDE `completion_tokens` by this provider, so
    #: the output rate covers them and adding them again double-counts the term that
    #: dominates the bill.
    PRICE_BY_MODEL = {
        # ⚠️ FOUND STALE TWICE BY THE PRICE AUDIT, WHICH IS THE WHOLE POINT OF THAT
        # TOOL. 2026-08-18, its first run: the table said (0.08, 0.252) and
        # `/api/v1/models` said (0.14, 0.280). 2026-08-29: the same check said
        # (0.045, 0.090) — the row had moved 3.1x in eleven days, and DOWNWARD, which
        # is the direction that makes an arm look expensive and get killed without a
        # re-measurement.
        #
        # 🔴 IT PRICES THE DEFAULT ROUTE AND NOTHING ELSE. Thirty endpoints serve this
        # id and they span 14x — `open-inference/fp4` at (0.030, 0.100) through
        # `cloudflare` at (0.440, 1.320), read the same day.
        # 🔴 AND IT IS NO LONGER THE MODEL-LEVEL ONE, BECAUSE THIS ID IS NOW PINNED.
        # `_VENDOR_PIN` sends every call for it to Baidu, so the rate that is BILLED is
        # that endpoint's and no other.
        #
        # 🔴 BAIDU MOVED AGAIN, AND UPWARD THIS TIME — the FOURTH move of this one row.
        # Read live 2026-09-09 from `/api/v1/models/{id}/endpoints`:
        # `baidu/fp8` is now (0.440, 1.320), against the (0.140, 0.280) read on
        # 2026-08-31. That is 3.14x the prompt rate and 4.71x the completion rate, so
        # every figure this row priced was UNDERSTATED by that much — the direction that
        # makes an arm look cheap and get chosen without a re-measurement, which is the
        # mirror of the 2026-08-29 episode recorded below.
        #
        # THE MOVE IS BAIDU'S AND NOT THE MODEL'S. In the same listing `Together` and
        # `Parasail` still serve (0.140, 0.280) while `Cloudflare`, `Phala`, `AtlasCloud`
        # and now Baidu sit at (0.440, 1.320) — fourteen endpoints spanning 14x. So the
        # pin is what selects the price, and reading a model-level rate for a pinned id
        # would have shown no change at all.
        #
        # THE PREVIOUS VALUE WAS A DISCOUNT WINDOW THAT HAS CLOSED. (0.045, 0.090) was
        # read on 2026-08-29 while Baidu was running one. Every $/PR figure this project
        # published for this model was billed at that rate, which is why the switch's
        # headline had to be re-derived rather than quoted: repricing a measured arm's own
        # tokens at the rate above gives $0.10682/PR against the measured-then $0.04953,
        # and 2.49x cheaper than the gemini seat rather than 5.4x.
        # An arm that pins a provider is billed at that provider's rate and must not
        # read its total off this row.
        #
        # AND A FALLBACK IS ALL IT IS. `dollars()` takes the billed `cost` the gateway
        # returns whenever a row carries one, so this table prices only the rows that
        # came back without it; the arms already on disk recorded the real charge and
        # stay right for the day they ran.
        #
        # 🔴 BAIDU MOVED A FIFTH TIME, AND DOWN AGAIN — read live 2026-09-12 from the
        # endpoint listing itself — `/api/v1/models/deepseek/deepseek-v4-flash-0731/endpoints`,
        # cited as the URL because a reader can re-read a URL and this row has moved five
        # times — after the price audit failed the pull request that changed this line:
        # `baidu` now serves this id at (0.0396, 0.1188) against the
        # (0.440, 1.320) read on 2026-09-09. That is 11.1x both halves, so the row
        # tripped the gate's OTHER arm — not the stale-and-understating case every note
        # above records, but overstating past the ten-fold limit, which makes an arm
        # priced off this row look expensive and get killed without a re-measurement.
        # Five moves on one row in twenty-five days, counted on 2026-09-12, is the
        # measurement this constant carries as well as its value.
        #
        # 🔴 AND A SIXTH, BACK UP — read live 2026-09-14 from the same endpoint listing, after
        # the price audit failed a pull request that touched no price: `baidu/fp8` serves
        # (0.440, 1.320) again, the 2026-09-09 reading exactly.
        # THE ROW HOLDS THE HIGH PRICE AND THE AUDIT KNOWS WHY. Baidu flips between two
        # prices 11.1x apart; a constant that never understates must hold the high one,
        # which on a low day is more than ten times the live rate. `price_audit.SEEN_RANGE`
        # registers both readings, so the audit forgives exactly that band
        # and stays green on either day — while a decimal slip of this value, or Baidu
        # going above it, still turns it red. The pin stays: it is what keeps the thinking
        # tokens (see `_VENDOR_PIN`).
        #
        # 🔴 AND BAIDU LEFT — 2026-12-10, read from the same endpoint listing after the price
        # audit failed a pull request that touched no price: no `baidu` endpoint serves this
        # id any more. The `_VENDOR_PIN` row went with it (its note says why no other name
        # took its place) and so did the band in `price_audit.SEEN_RANGE`, which was Baidu's
        # two readings. So the paragraph above is history, and this row is read at the MODEL
        # level again, as every unpinned row is.
        # THIS VALUE DID NOT MOVE, and what it is now is a ceiling over the whole roster: an
        # unpinned call lands on whichever endpoint the gateway picks, and this row sits at
        # or above every one of them in that day's listing. Which endpoints exist is the
        # vendor's to change, so that is asserted over the listing itself, in the price
        # audit's own tests, and not only said here.
        DEFAULT_MODEL: (0.440, 1.320),
        # 🔴 THE DEAREST RATE THIS PROVIDER OFFERS, NOT THE MIDDLE ONE. `OpenAI` serves
        # both ids at three prices — (0.100, 0.600), (0.200, 1.200) and (0.400, 2.400),
        # read from the endpoint listing — and a pin names a company, not a tier, so a
        # call can land on any of them. A fallback exists to NOT under-report, which is
        # `cost-model.md`'s conservative direction, so it takes the highest. Nothing
        # ships on these seats, so the conservatism costs nothing.
        "openai/gpt-5.6-luna": (0.40, 2.40),
        "openai/gpt-5.6-luna-pro": (0.40, 2.40),
        # 🔵 THE COMMAND LINE'S DEFAULT FINDER, AT THE DEAREST OF THE THREE ENDPOINTS ITS PIN
        # NAMES — the rule the row above follows. WHICH ENDPOINT THAT IS, AND AT WHAT PRICE, IS
        # NOT WRITTEN HERE: it moved once (2026-11-18), and a price in this comment is a second
        # copy that goes stale beside the value. The vendor's listings are stored under
        # `tests/tools/fixtures/openrouter_gpt_6_luna_endpoints_<date>.json`, and the price
        # audit is what reads the live listing. Past 272k prompt tokens every endpoint bills
        # more (each listing carries its own `overrides`); this fallback prices none of that,
        # and `dollars()` takes the gateway's own `cost` whenever a row carries one.
        # `CACHE_READ_RATE`, a tenth of the prompt rate, matches the vendor's cached rate for
        # this model, so it has no row of its own in `CACHE_READ_BY_MODEL`;
        # `price_audit.audit_cache_read_live` checks that too.
        "openai/gpt-6-luna": (0.12, 0.60),
        # Read live from `/api/v1/models` on 2026-08-31, model level — the same
        # convention as the row above, and for the same reason: this is what the
        # gateway charges when nothing is pinned.
        #
        # 🔴 NO `z-ai/glm-5.3-flash` ROW, AND ITS ABSENCE IS THE DECISION. It held the
        # CHEAPEST of the 23 endpoints that serve that id — measured 2026-09-08, rates
        # span $0.075/$0.25 to $0.388/$1.358, a 5.2x band, and NO endpoint bills the
        # model-level headline this row was compared against — so it understated the
        # ceiling 5.2x while its job is to not under-report. The old comment also
        # claimed "twenty-one endpoints span exactly that 2.1x band" with "the TOP of
        # it, $0.15/$0.50": 23, 5.2x, and that figure is what 14 of them bill, the
        # middle.
        #
        # THE ROW IS GONE RATHER THAN RE-PRICED, and the reason is what a missing entry
        # already does: `dollars()` warns by name and bills at `_UNKNOWN_MODEL_PRICE`,
        # (5.0, 25.0) — 12.9x and 18.4x that ceiling, "price high rather than guess
        # low". So deleting the row buys a MORE conservative fallback than any constant
        # could, out loud, with nothing to maintain. Nothing ships on this id (every
        # seat in `Config` names another id), it is reachable only
        # by a hand-run experiment, and a constant kept for that costs a hard CI gate
        # against a vendor route whose rate moved twice in nine days.
        #
        # The first version of this change re-priced the row to the ceiling, which is
        # maintenance for a thing nobody uses.
        # ADDED 2026-09-02, BEFORE the model's first priced call. A model with no row
        # here falls to `_UNKNOWN_MODEL_PRICE` and warns to stderr on a run that has
        # already spent the money, and the direction of that error is the one
        # `gemini.py`'s table calls the worse one: an arm that reads expensive gets
        # killed and never re-measured. The row is the precondition for probing it.
        #
        # TWO READINGS, SAME DAY, as the price audit asks — and they agree:
        #   * `/api/v1/models` model level: prompt 0.100, completion 0.200,
        #     `input_cache_read` 0.002 per 1M.
        #   * `/api/v1/models/{id}/endpoints`: `Meta/unknown`, the SAME three rates,
        #     and `discount: 0`.
        #
        # THE SECOND READING IS WHY THIS ROW NEEDS NO "DO NOT COST A PIN FROM IT"
        # WARNING, unlike the three rows above. This id has exactly ONE endpoint — the
        # vendor's own — where the flash id spans 14x over thirty and the GLM id spans
        # 2.1x over twenty-one. With one endpoint the model-level rate IS the billed
        # rate and a `--finder-provider` pin cannot move it. That is a property of
        # today's roster, not of the id: a second endpoint would restore the warning,
        # which is why `price_audit.py` iterates the table instead of trusting this
        # paragraph.
        #
        # `discount: 0` IS READ, NOT ASSUMED, because the luna rows were half of
        # today's price for a year on an unread campaign flag. It says this is not a
        # campaign rate TODAY; it cannot say the rate is permanent, and nothing here
        # should try to.
        "meta/muse-spark-1.3-contributor": (0.10, 0.20),
        # The AI Studio / Vertex STANDARD rate through the gateway, read 2026-09-04. A
        # PROMOTIONAL rate: the same catalogue row carries `discount: 0.5`, and Google's
        # own page says "$0.75 through December 31, 2026. $1.50 starting January 1, 2027."
        # The row is a fallback only: the gateway reports `usage.cost` on every call.
        "google/gemini-3.7-flash": (0.75, 3.75),
        # THE SEAT AS OF 2026-09-22, and the same three readings as the row above,
        # taken the same day from `/api/v1/models/google/gemini-3.8-flash/endpoints`:
        # `Google` (Vertex) and `Google AI Studio` both post prompt 0.75, completion
        # 3.75, `input_cache_read` 0.075 — and both carry `discount: 0.5`, so this is
        # the PROMOTIONAL rate and `CAMPAIGN_UNTIL` holds the date it ends. The flex and
        # priority tags of the same two companies are half and 1.8x of these; a review
        # under `Config.provider_only="Google"` is answered on the standard Vertex row.
        #
        # 2026-10-15: `Google` grew a second standard route, `google-vertex/us`, at 0.825 /
        # 4.125 (1.1x, `input_cache_read` 0.0825; the `discount: 0.5` is the same). The table
        # is the DEARER of a provider's rates (`price_audit`'s "UNDERSTATES"), so it is that
        # one: a review pinned to `Google` may be answered on either, and the bill is never
        # understated. The cached fraction below is unchanged (0.0825 / 0.825 is still 0.1).
        "google/gemini-3.8-flash": (0.825, 4.125),
    }
    #: The default model's sticker, read from the one table that holds it.
    PRICE = PRICE_BY_MODEL[DEFAULT_MODEL]
    #: Cached prompt tokens bill at a fraction of fresh input, BY ROUTE. The default is
    #: conservative until an invoice says otherwise — the direction `cost-model.md`
    #: requires when a constant is not yet confirmed against an external record.
    #:
    #: 🔴 AND "CONSERVATIVE" STOPPED BEING TRUE THE MOMENT A ROUTE WAS PINNED. Baidu
    #: published `input_cache_read` at $0.028/1M against a $0.140 prompt rate — a ratio
    #: of 0.20, twice this default, so the shipped model's cached tokens were priced at
    #: half what they cost. A single global fraction can only be right for one vendor,
    #: and this project now pins one: the pinned rate is the one in the endpoint
    #: listing the price audit reads.
    #:
    #: 🔴 AND BOTH OF BAIDU'S NUMBERS HAVE SINCE MOVED, IN OPPOSITE DIRECTIONS. Read
    #: 2026-09-09: prompt $0.440 and `input_cache_read` $0.014 — the sticker tripled
    #: while the cache rate HALVED, so the ratio fell from the 0.20 above to whatever
    #: `CACHE_READ_BY_MODEL[DEFAULT_MODEL]` now divides out to. THE QUOTIENT IS NOT
    #: REPEATED HERE: written as a literal it is a third copy of a number the table
    #: already holds, stale the next time either half moves — which is the same defect
    #: one level up from the ratio itself. A ratio is not a property of the vendor; it is
    #: the quotient of two numbers that move independently, and reading it as a habit is
    #: how it goes stale.
    #:
    #: ⚠️ THE GAP THIS NOTE RECORDED IS CLOSED (2026-09-22). It read "nothing gates it":
    #: the audit compared `PRICE_BY_MODEL` against the catalogue and never looked at these
    #: fractions, so drift was invisible until a sticker mismatch made somebody read the
    #: listing. `price_audit.audit_cache_read_live` now reads the vendor's own
    #: `input_cache_read` for every id either table names, and it found two rows already
    #: stale on the day it was added. What it compares is the PRODUCT `sticker x fraction`
    #: wherever there is a sticker to multiply by, and the QUOTIENT for a row that has a
    #: fraction and no sticker — because the product is what `dollars()` bills; see that
    #: function for why a fraction copied from the vendor's own quotient is not the same
    #: check.
    CACHE_READ_RATE = 0.10
    #: The fraction for routes whose vendor publishes one, keyed like `PRICE_BY_MODEL`.
    CACHE_READ_BY_MODEL = {
        # WRITTEN AS THE QUOTIENT OF THE TWO PUBLISHED NUMBERS, not as the number they
        # currently make: the pair says which readings this came from and makes a move in
        # either one visible in the diff. The 2026-09-12 pair was read from the same
        # listing the sticker above cites and stood until 2026-09-14 (below). It was
        # `0.014 / 0.440` on 2026-09-09 and
        # `0.20` before that, from $0.028 over $0.140 — see `CACHE_READ_RATE`'s note.
        #
        # AND THE QUOTIENT DID NOT MOVE THIS TIME, WHICH IS WHY IT IS STILL WRITTEN AS A
        # PAIR. Baidu scaled all three published numbers by the same 11.1x, so prompt,
        # completion and cache read all fell together and 0.00126/0.0396 comes out at the
        # same 0.0318 as 0.014/0.440 did. Written as that decimal the move would have left
        # no trace at all; written as the pair, the diff shows both readings changing.
        # Read again 2026-09-14 with the sticker's sixth move: the pair is back at
        # `0.014 / 0.440`, the 2026-09-09 reading.
        # Read again 2026-09-22: prompt $0.040, `input_cache_read` $0.016.
        #
        # 🔴 THE NUMERATOR IS THE VENDOR'S CACHE RATE AND THE DENOMINATOR IS **OUR TABLE'S**
        # PROMPT RATE, NOT THE VENDOR'S — and the first version of this edit got that
        # wrong. What bills is the PRODUCT `PRICE_BY_MODEL[model][0] * fraction`, so a
        # fraction copied from the vendor's own quotient is only right while the two
        # prompt rates agree. They do not here: this row's sticker stayed at $0.440 while
        # Baidu's fell to $0.040, so the vendor's 0.40 would have priced a cached million
        # at $0.176 against a published $0.016. `0.016 / 0.440` puts the product exactly
        # on the vendor's rate, which is what `tests/llm/test_openrouter.py`'s absolute
        # anchor asserts and what `price_audit.audit_cache_read_live` now gates.
        #
        # 🔴 THE NUMERATOR WAS BAIDU'S, AND BAIDU SERVES THIS ID NO LONGER (2026-12-10; see the
        # sticker's last note). It read `0.016 / 0.440` until that day: a cached million at
        # Baidu's last published $0.016.
        # UNPINNED, THAT NUMBER PASSED THE AUDIT BY THE DAY'S LUCK. The audit reads an unpinned
        # id at the catalogue's model-level row, and that row repeats ONE endpoint's prices,
        # whichever the catalogue names: Relace's on 2026-10-01, with a cache-read rate of
        # $0.0171, and DeepInfra's on 2026-12-10, with $0.015. Baidu's $0.016 sits between the
        # two, so the same constant was green on one reading and red on the other without any
        # price moving, and eighteen of that day's twenty-one endpoints publish a dearer rate
        # than it. The first version of this change kept it and said so in a note; the
        # reviewer of the change asked what the green rested on, and it rested on that.
        # SO THE NUMERATOR IS THE DEAREST CACHE-READ RATE OF THAT DAY'S LISTING, $0.125
        # (`wafer/fast`): the sticker's own rule, a ceiling over whatever endpoint an unpinned
        # call lands on, and a product the audit finds covered whichever endpoint the
        # catalogue names. A fallback that may not understate cannot be the middle of a range.
        DEFAULT_MODEL: 0.125 / 0.440,
        # 🔴 NO `z-ai/glm-5.3-flash` ROW, AS IN `PRICE_BY_MODEL` AND FOR ITS REASON. The
        # product left that id on 2026-09-03 and its sticker was deleted on 2026-09-08, so
        # this fraction had multiplied nothing since: a quotient kept current by hand for
        # a model nobody runs. On 2026-10-12 the vendor stopped listing a cache-read rate
        # for it, the audit read 0.3333 here against 1.0 there, and every pull request
        # went red over a row no bill is computed from. A missing entry already does the
        # conservative thing — the unknown-model price, and `CACHE_READ_RATE` for the
        # cached part. (Its ROUTING rows stay, `_VENDOR_POLICY` and the `json_object`
        # set: they say how the id is reached if an experiment asks for it, and they
        # quote nobody's price.)
        # 0.002 cache-read against a 0.100 prompt rate, both read 2026-09-02 from the
        # endpoint listing quoted beside this model's sticker above. DERIVED THERE AND
        # WRITTEN HERE AS THE QUOTIENT, 0.002/0.100 — a TENTH of the ratio the two rows
        # above carry and a tenth of `CACHE_READ_RATE`.
        #
        # THIS ROW BUYS ACCURACY IN THE DIRECTION THE DEFAULT GETS WRONG FOR A
        # CANDIDATE. `CACHE_READ_RATE`'s 0.10 over-reports this model's cached tokens
        # 5x, and over-reporting is the safe direction for a SHIPPED route — but cache
        # is ~30% of this stack's input bill, so on the arm that is being compared it is
        # the direction that makes a cheap model read expensive and never get a second
        # draw. The comparison is the whole reason the id is here.
        "meta/muse-spark-1.3-contributor": 0.02,
        # `input_cache_read` 0.075 over `prompt` 0.75, same artifact as the price row.
        "google/gemini-3.7-flash": 0.10,
        # 0.075 over 0.75, from this model's own endpoint listing rather than copied
        # from the row above — two models of one vendor agreeing on a ratio is a
        # coincidence until each one's listing says so, and the row that inherits one
        # goes stale silently. Measured on the arm: 96% of lens input was served from
        # cache, so this fraction moves the bill.
        "google/gemini-3.8-flash": 0.075 / 0.75,
    }
    #: The fallback's rate for a row whose model is not `self.model`'s. Before the
    #: per-call model was honoured this could never happen — every call on a client
    #: really was `self.model`. Now `--verify-model deepseek/deepseek-v4-pro` on the
    #: shared client is the intended shape, and pricing a different model at this
    #: model's sticker would understate the exact number a model comparison exists to
    #: measure. No table for the other id — over-report, never under, until an invoice
    #: says otherwise.
    _UNKNOWN_MODEL_PRICE = (5.0, 25.0)

    def __init__(self, config: Optional[Config] = None,
                 model: str = DEFAULT_MODEL,
                 api_key: Optional[str] = None, retries: int = 2,
                 backoff: float = 2.0, timeout: float = 600.0,
                 reasoning: Optional[str] = None,
                 provider: Optional[str] = None,
                 alias: Optional[str] = None) -> None:
        self.config = config or Config()
        # (`Config.lens_warmup` turned `prefix_cache_is_shared` off here for an arm that asked to skip the lens
        # fan-out's warm-up call, until the fan-out went with the lens engine on 2026-11-24 and the field with its
        # settings on 2026-11-25.)
        self.model = model
        # THE SPLIT ARM'S SEAM. `deepseek-fast/...` names no real model — it exists so
        # `RoutingClient`'s longest-prefix match can hand the finder to a
        # reasoning-off client while the corridor stays on the thinking one, both on
        # the SAME wire id. Before this field, `complete_structured`/`complete_text`
        # simply never sent the caller's `model` at all, which is what made that
        # split safe. Once the per-call model became authoritative (below), a caller
        # naming this client's own alias must still resolve to `self.model` — sending
        # the alias literally would ask the vendor for a model that does not exist,
        # and the split arm's first lens call would fail. `None` for every client
        # that has no alias, i.e. every client but the reasoning-off seat.
        self.alias = alias
        self.retries = retries
        self.backoff = backoff
        # THE ARM'S LARGEST VARIABLE, and deliberately not an effort level.
        #
        # 98% of this model's billed output is reasoning and output is 63% of the
        # bill, so thinking is ~62% of everything paid here — and ~62% of the
        # generation time too, which makes the cost lever and the latency lever the
        # same lever. `{"enabled": False}` is the only dial measured to be decisive
        # (reasoning to exactly zero; the effort names ran non-monotonic and
        # `reasoning.max_tokens` measured non-binding).
        #
        # Read from the environment rather than `Config`: `_arm_fingerprint` stamps
        # `vars(config)` into `_arm.json`, so a new field there breaks `--resume` on
        # every arm already on disk. The artifact still says which arm ran without
        # one — `usage[*].thoughts` is zero throughout a reasoning-off run.
        # Models that answered "reasoning is mandatory" to `{"enabled": False}` on THIS
        # client. `complete_structured` sends them the vendor's default straight away:
        # the refusal is a property of the seat and not of the request, and with one
        # translation call per two findings the refused round trip was paid in latency
        # on every call of the review. Per client, not per process, so a test's fake and
        # a review's client each learn it themselves.
        self._reasoning_refused: set[str] = set()
        self.reasoning = reasoning if reasoning is not None else (
            "off" if (naming.usable("REASONING") or "").strip().lower()
            in ("off", "0", "false", "none") else None
        )
        # WHICH WEIGHTS ANSWER, and this is a measurement-integrity control before it
        # is a performance one. Measured on `flash_split11` with the `provider` column
        # added the same day — 283 calls, NINETEEN providers:
        #
        #     fp4      114 calls  40%   DeepInfra 72, Decart 25, Ambient 13, Ionstream 4
        #     unknown   53 calls  19%
        #     fp8      116 calls  41%
        #
        # 40% of an arm ran on aggressively quantized weights and 41% on the model's
        # native precision, decided per call by a router nobody asked. Two identical
        # arms draw different mixtures, so every quality number on this tier is a
        # measurement over an uncontrolled variable.
        #
        # It is also the largest latency lever left. Measured throughput spans 39x —
        # Morph 4 tok/s to Venice 155 — against the 141 this file assumed everywhere;
        # the real median is 40. The fp8 providers are not the slow ones: AtlasCloud
        # 74, SiliconFlow 68, Baidu 65, against DeepInfra's 39 at fp4.
        #
        # Comma-separated, in preference order, because one name is a single point of
        # failure: `uptime_last_30m` on the first-party endpoint is 99.07%, so about
        # one call in a hundred needs somewhere else to go.
        #
        # Unpinned by default. Every arm on disk was measured unpinned and a silent
        # default would make them incomparable. Read from the environment rather than
        # `Config` for the reason `reasoning` is: `_arm_fingerprint` stamps
        # `vars(config)` and a new field refuses to resume every arm already written.
        self.provider = provider or (naming.usable("PROVIDER") or "").strip() or None
        self.usage: list[dict] = []
        #: Every time an endpoint was benched, so a run that quietly moved off its
        #: cheapest endpoint says so. An empty list and a client that never had a pool
        #: to move within are different facts; this is what separates them.
        self.cooldowns: list[dict] = []
        # Rows whose model has already triggered the `dollars()` mismatch warning
        # below — printed once per model per client, not once per call.
        self._warned_models: set[str] = set()
        self._api_key = api_key or require_key(
            "OPENROUTER_API_KEY", setting="finder_model", provider="OpenRouter",
        )
        # 300s, and it guards a HANG rather than a long answer. 60s was the wrong
        # instrument, measured on 258 calls: it killed 36 of 245 productive calls
        # (14.7%) to catch 9 of 13 runaways, and the two populations do not separate
        # by duration at all — the largest productive call generated 30,273 tokens
        # (215s), the smallest empty one generated 279 (2s).
        #
        # A runaway never hangs. It hits `max_tokens` and returns, empty; the ceiling
        # already bounds it and `_call_and_read` recovers it with a reasoning-free
        # retry, which is the instrument that can see the difference — because the
        # difference is reasoning, not seconds.
        #
        # What this number IS for is the failure in this file's header: a 50-PR run
        # that sat at 36/50 for 13h42m with its process alive in `ps`. Longer than the
        # longest response the ceiling permits (32,000 tokens at ~141 tokens/s = 227s),
        # so it can only fire on a request that has stopped being a request.
        # 300 -> 600 BECAUSE THE CEILING MOVED, not because a call was slow. The
        # contract `test_the_timeout_catches_a_hang_and_never_a_long_answer` states
        # is "longer than the longest response the ceiling permits": at
        # `max_tokens` 64000 and this model's measured 128-141 tok/s that is
        # 454-498s, so 300 would have started cutting productive lens calls the day
        # the cap was raised. It is still bounded at 600 by the failure the timeout
        # exists for — a 50-PR run that sat at 36/50 for 13h42m with a live process.
        #
        # 🔴 THAT CONTRACT IS NOT SATISFIED ON EVERY ENDPOINT THIS CLIENT SERVES, and
        # the number is per-CLIENT while its justification is per-MODEL. The "128-141
        # tok/s" is `deepseek-v4-flash-0731`'s. Measured 2026-08-21 on
        # `deepseek-v4-pro-0813` at Alibaba: **63.1 tok/s**, so the longest response
        # the same ceiling permits is 64000/63.1 = 1014s — above this bound, not below
        # it. On that arm 7 of 66 lens calls ran past 600s (median 434.7s, p90 619.4s,
        # max 866.8s) and ZERO failed.
        #
        # THE ONLY REASON NOTHING DIED IS THAT THIS IS NOT A WALL-CLOCK BUDGET. A bare
        # float sets httpx's four timeouts alike, and `read` measures the gap BETWEEN
        # received bytes, not total elapsed — so a slow-but-streaming response never
        # trips it. That is the behaviour the hang case wants and it is NOT what the
        # comment above describes, so a reader deriving "600s is the longest call we
        # tolerate" from this constant would be wrong by 267s of measured evidence.
        # Raising the number would change nothing; what a slow endpoint needs is the
        # tok/s figure in the arm record.
        self._timeout = timeout

    # A seam, not an abstraction: tests drive the client without a network, and the
    # retry/parse logic above it is then exercised for real rather than mocked away.
    def _post(self, body: dict) -> dict:
        import httpx

        with httpx.Client(timeout=self._timeout) as client:
            response = client.post(
                URL,
                headers={"Authorization": f"Bearer {self._api_key}",
                         "Content-Type": "application/json"},
                json=body,
            )
        if response.status_code == 429:
            raise Throttled(
                f"429 from OpenRouter: {response.text[:300]}",
                retry_after=_window(response.headers),
            )
        if response.status_code != 200:
            raise GatewayError(
                f"{response.status_code} from OpenRouter: {response.text[:400]}",
                status=response.status_code,
            )
        data = self._parse(response)
        # 🔴 A 200 CAN CARRY THE ERROR INSTEAD OF AN ANSWER. Probed 2026-09-30: on an
        # Azure global deployment the gateway answers an upstream rate limit with HTTP 200
        # and `{"id": ..., "error": {"code": 429, "message": "... temporarily rate-limited
        # upstream ..."}}` and no `choices`. Read as a success, that body reached `_text`
        # as an answer with no content and died as "empty response" — a fold call lost in
        # 2 s with nothing retried, because a 429 was known here only by its status line.
        # Raised as the classes the status lines above raise, so the retry and the
        # record treat it exactly as the non-200 it is.
        # THE KEY, NOT ITS TRUTH: `{"error": {}}` is falsy and is still no answer. And the
        # code is read so that no exception escapes `_post` unnamed: ASCII digits only,
        # because `"²".isdigit()` is true while `int("²")` raises, and a digit string past
        # `sys.get_int_max_str_digits()` raises too — so the conversion itself is guarded.
        if isinstance(data, dict) and "error" in data and not data.get("choices"):
            err = data["error"]
            code = err.get("code") if isinstance(err, dict) else None
            status = None
            if str(code).isascii() and str(code).isdigit():
                try:
                    status = int(code)
                except ValueError:
                    status = None
            head = str((err.get("message") if isinstance(err, dict) else err) or data)[:300]
            if status == 429:
                raise Throttled(f"429 in a 200 body from OpenRouter: {head}",
                                retry_after=_window(response.headers))
            raise GatewayError(f"{code} in a 200 body from OpenRouter: {head}",
                               status=status if status is not None else 502)
        return data

    @staticmethod
    def _parse(response) -> dict:
        """A 200 whose body is not JSON, said out loud and marked retryable.

        The `flash_v2` run died 24.4 minutes in with nothing but "Expecting value:
        line 1 column 1 (char 0)". That message is what BOTH a gateway error page and
        a model answering in prose produce, the two want opposite fixes, and it named
        neither — so the run cost 24 minutes and bought no information at all.

        Retryable because a 200 carrying HTML is the gateway hiccuping, and the cost
        of not retrying is not one call: every call already made for this PR is
        discarded with it. One retry is worth about $0.001 against a PR that has
        already spent forty times that.
        """
        try:
            return response.json()
        except ValueError as exc:
            body = response.text or ""
            raise RuntimeError(
                f"not JSON from OpenRouter — HTTP {response.status_code}, "
                f"content-type {response.headers.get('content-type', '?')}, "
                f"{len(body)} chars: {body[:300]!r}"
            ) from exc

    def _resolve_model(self, model: Optional[str]) -> str:
        """The id actually put on the wire for a per-call `model` argument.

        THREE CASES, EACH MEASURED AGAINST A REAL CALLER:

          * `None` — no override, e.g. HUNT's `llm.complete_structured(...)` with no
            `model=` at all — behaves exactly as before this field existed:
            `self.model`.
          * The caller named THIS CLIENT'S OWN ALIAS — `RoutingClient` routes on the
            id's prefix, so the alias only ever arrives here because a stage was
            configured to point at the reasoning-off seat, e.g.
            `dedup_model=FLASH_FAST_MODEL`. Its whole purpose is routing, not a
            distinct wire model, so it resolves to `self.model`, the real id both
            clients speak.
          * Anything else — e.g. `--verify-model deepseek/deepseek-v4-pro` — is what
            the caller actually asked for, sent verbatim. This is the case that used
            to be silently dropped: three arms configured for `v4-pro` made zero
            calls to it because every path fell through to `self.model` here.

        `model == ""` is deliberately NOT folded into the `None` case. A caller that
        passes an empty string asked for something (however malformed) rather than
        nothing, and `"" or self.model` would substitute the default on a value that
        is merely falsy — exactly the `x.get(k) or default` shape this codebase
        treats as a defect class.
        """
        if model is None:
            return self.model
        if self.alias is not None and model == self.alias:
            return self.model
        return model

    def _body(self, system: str, user: str, schema: Optional[dict],
              effort: Optional[str], cache_prefix: Optional[str],
              model: Optional[str] = None) -> dict:
        # THE SHARED BLOCK IS MARKED, AND IT GOES FIRST. Measured, in this order,
        # because the first three hypotheses were wrong:
        #
        #     two byte-identical calls, block in the user turn      cached 0
        #     same block, different system prompt                   cached 0
        #     block moved into the system turn, unmarked            cached 0
        #     block in the system turn WITH cache_control           cached 5,120/5,411
        #
        # This provider does no automatic prompt caching for this model at all; the
        # only mechanism is an explicit breakpoint. Worth having: across 107 real
        # calls input was 33% of the bill and 1.9% of it was cached, so a working
        # cache is about 30% of everything.
        #
        # First, because prefix caching only sees what precedes the first varying
        # byte — a block sitting behind the per-lens prompt can never be shared
        # however it is marked. The shape is `LLMClient._build_system`'s, which the
        # Anthropic tiers have always shipped; it does REORDER the prompt relative to
        # what `flash50` measured (block in the user turn), and that is a prompt
        # change rather than a free one.
        #
        # Unmarked when there is no block: a one-off call must not pay a cache write
        # for something no later call can read.
        #
        # THE CAPABILITY BELONGS TO THE MODEL, resolved BEFORE it decides anything
        # below — the same id that ends up in `body["model"]` and in the usage row,
        # never `self.model` directly. One `OpenRouterClient` now answers for several
        # models (`RoutingClient` sends both `deepseek/` and `x-ai/` ids to the same
        # instance), so keying this on client state would apply one model's
        # limitation to every model sharing its client.
        resolved_model = self._resolve_model(model)
        needs_json_object = schema is not None and resolved_model in _NO_STRICT_JSON_SCHEMA
        if needs_json_object:
            # The schema moves into the LENS text, not the shared cache-prefix block:
            # it varies per call site (each stage has its own schema) while the block
            # above is the one thing this file bothers to make cacheable. Appending it
            # to `system` keeps it out of the cached prefix and after the lens's own
            # instructions, matching where `_json_object_instruction`'s docstring says
            # it has to live — the prompt, because the API no longer will.
            system = system + _json_object_instruction(schema)
        if cache_prefix:
            system_content: object = [
                {"type": "text", "text": cache_prefix,
                 "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": system},
            ]
        else:
            system_content = system
        body: dict = {
            "model": resolved_model,
            "messages": [
                {"role": "system", "content": system_content},
                {"role": "user", "content": user},
            ],
            "max_tokens": getattr(self.config, "max_tokens", 32000),
            # ASK WHAT IT CHARGED. With this the response carries `cost` and
            # `cost_details`, so the bill is a fact rather than our arithmetic over a
            # table we maintain. This project reported Opus at three times its real
            # rate for a year because a constant was wrong and nothing compared it to
            # an invoice; where the provider will state the number, keeping a table
            # is choosing to repeat that.
            "usage": {"include": True},
            "reasoning": (
                {"enabled": False} if self.reasoning == "off"
                else {"effort": _REASONING.get(effort or self.config.effort, "medium")}
            ),
        }
        # THE BAND IS THE ARM, so a router id may not go on the wire without one.
        #
        # `openrouter/auto-beta` routed one probe prompt to three different models
        # across four calls, at a 17x spread in price, decided entirely by
        # `cost_tier` (the table on `Config.router_cost_tier`). Sending the slug with
        # no band does not mean "the default": the vendor routes it "as if you had
        # asked for roughly the low band" AND applies whatever the workspace's Routing
        # page has saved, which a "prevent overrides" toggle can make final. Neither is
        # visible from the artifact, and both move every number the run produces.
        #
        # RAISING RATHER THAN DEFAULTING TO "low". A default here would be a policy
        # invented by this file and stamped nowhere — the shape that let every
        # `--shipped` arm run flex-first while the docs said `--no-flex`. The operator
        # names the band or does not run the router.
        tier = getattr(self.config, "router_cost_tier", None)
        if resolved_model in _ROUTER_PLUGIN:
            if tier is None:
                raise ValueError(
                    f"{resolved_model!r} is a router, not a model: it picks a model "
                    "per request from a cost band, and an unset band routes as "
                    "'roughly low' plus whatever your OpenRouter workspace has saved. "
                    "Set Config.router_cost_tier (low|medium|high|xhigh|max) so the "
                    "band is chosen here and stamped in the arm."
                )
            body["plugins"] = [{"id": _ROUTER_PLUGIN[resolved_model],
                                "cost_tier": tier}]
        # A tier set while THIS call names a pinned model is not an error and not
        # silently dropped either: it does not apply. One `OpenRouterClient` answers
        # for several ids (`RoutingClient` shares the instance), so a mixed arm —
        # router finder, pinned verifier — is a legitimate shape, and the pinned call
        # must not inherit a setting that means nothing to it.

        # THE PROVIDER BLOCK IS BUILT FOR EVERY CALL, not only for a pinned seat.
        #
        # It used to exist only when a `--finder-provider` pin was passed, which made
        # the routing policy a property of ONE CLIENT rather than of the review. On one
        # arm that showed up exactly as you would predict: the arm was launched to hold
        # the finder on fp8 weights and 30 of its 34 calls went elsewhere, one of them
        # to Sail Research — fp4. A constraint that covers the finder and not the
        # corridor does not constrain the run.
        #
        # `quantizations` therefore rides on the config, where it applies to every seat
        # this client answers for, and the pin is merged on top rather than replacing
        # it: the two answer different questions ("which company" vs "which weights")
        # and an arm may reasonably ask both.
        provider: dict = {}
        quantizations = getattr(self.config, "provider_quantizations", None)
        if quantizations:
            provider["quantizations"] = [q.strip() for q in quantizations.split(",")
                                         if q.strip()]
        sort = getattr(self.config, "provider_sort", None)
        if sort:
            provider["sort"] = sort
        ignore = getattr(self.config, "provider_ignore", None)
        if ignore:
            # Names leave the pool; fallbacks stay on among the rest. See
            # `Config.provider_ignore` for the tail measurement this exists for.
            provider["ignore"] = [p.strip() for p in ignore.split(",") if p.strip()]
        if getattr(self.config, "provider_require_parameters", False):
            # Endpoint-level capability, not model-level: an endpoint that does not
            # support `response_format` would otherwise be routed to and IGNORE the
            # schema, which surfaces as prose where the engine expects findings.
            provider["require_parameters"] = True
        # THE MODEL'S OWN POLICY, and only where the arm did not already speak. An arm
        # that asked for a sort or a precision set is running an experiment and its
        # answer is stamped in `_arm.json`; this fills the silence for a model that
        # cannot be reached well by the vendor's defaults. `setdefault` and not
        # assignment, so the direction of that precedence is written in the code rather
        # than in a comment about the code.
        for key, value in _vendor_policy(resolved_model).items():
            provider.setdefault(key, value)
        # THE CONFIG ALLOWLIST AND THE CONSTRUCTOR PIN ARE INTERSECTED, NEVER UNIONED.
        # Both narrow, so the caller asking for one of them must not widen the other:
        # a review under `provider_only="Google"` that also carries a seat pin may only
        # be answered by a name both accept. An EMPTY intersection raises here, before
        # the request, rather than falling back to either side — quietly answering on a
        # name the config excluded is the exact failure `Config.provider_only` exists to
        # prevent, and a refusal names the two lists that disagreed.
        allowed = getattr(self.config, "provider_only", None)
        allowed_names = [p.strip() for p in allowed.split(",") if p.strip()] if allowed else []
        if allowed is not None and not allowed_names:
            # A SET-BUT-EMPTY ALLOWLIST RAISES, because the alternative is the failure
            # this field exists to prevent, wearing the shape of the field working:
            # `provider_only=" , , "` is truthy, comprehends to nothing, and would leave
            # the pool WIDE OPEN — a review answered anywhere while the config says it is
            # pinned. `provider_probe._candidates` refuses an empty `--providers` for the
            # same reason and in the same words.
            # `is not None` AND NOT TRUTHINESS: `provider_only=""` is falsy, so the
            # truthiness test skipped it and left the pool open — the same hole one
            # spelling over. An operator who exports an empty variable has made a
            # mistake; `None` is how this field says "open".
            raise ValueError(
                f"Config.provider_only is {allowed!r}, which names no provider at all; "
                f"leave it None to open the pool or name at least one")
        pin = self.provider or _vendor_pin(resolved_model)
        if pin and allowed_names:
            both = [p.strip() for p in pin.split(",")
                    if p.strip() and p.strip() in allowed_names]
            if not both:
                raise ValueError(
                    f"provider pin {pin!r} and Config.provider_only {allowed!r} have no "
                    f"name in common; one of them is wrong for {resolved_model}")
            pin = ",".join(both)
        elif allowed_names:
            pin = ",".join(allowed_names)
        if pin:
            names = [p.strip() for p in pin.split(",") if p.strip()]
            # ASK THE REGISTRY BEFORE THE FIRST REQUEST, not only on the retry. The
            # cooldown is process-wide precisely so one worker's 429 spares the other
            # eleven, and narrowing only inside `_without_cold` threw that away: every
            # concurrent worker still opened with the endpoint that had just refused,
            # learned it again, and paid another round trip to do so.
            #
            # NEVER TO EMPTY, the same rule `_without_cold` follows: when every name is
            # benched the pin stands as written, because asking a busy endpoint beats
            # asking none.
            warm = [p for p in names if p not in _cold_now()]
            provider["only"] = warm or names
            # FALLBACKS OFF, AND ONLY WITH A PIN. Allowing them defeats the point of a
            # pin: the arm would silently finish on whatever weights were free, which
            # is the exact condition being fixed. A refused request is visible; a
            # quietly re-routed one is not.
            #
            # NOT applied to a bare `quantizations` filter, which is a different
            # promise. That filter already removes every endpoint the arm refuses, so
            # a fallback INSIDE it lands on weights the arm has accepted — while
            # turning fallbacks off there would trade a satisfied constraint for a
            # dead review the first time one endpoint is busy.
            provider["allow_fallbacks"] = False
            # THE FIRST TIER ALONE (`_TIERS`), when this id has an order and nobody named
            # a narrower one: a constructor pin or `Config.provider_only` is an arm's own
            # routing, and it wins, as a policy key the arm set does.
            tiers = _tiers(resolved_model)
            if tiers and not self.provider and not allowed_names:
                provider.update(_tier_filter(tiers, 0, provider.get("ignore") or []))
        if provider:
            body["provider"] = provider
        if schema is not None:
            if needs_json_object:
                body["response_format"] = {"type": "json_object"}
            else:
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "response", "strict": True, "schema": schema},
                }
        return body

    def _record_attempt(self, attempt: int, started_at: float, started: float, *,
                        outcome: str, data: Optional[dict], model: str,
                        slept: float = 0.0, reason: Optional[str] = None) -> dict:
        """One ledger row per attempt — success, retried, or failed alike.

        `model` is the id ACTUALLY PUT ON THE WIRE for this attempt (`body["model"]`
        after `_resolve_model`), never `self.model` directly. Recording the
        configured model rather than the sent one is exactly the defect this row
        exists to catch elsewhere in the file: it is why three arms run against
        `--verify-model deepseek/deepseek-v4-pro` made zero calls to it and the
        ledger said otherwise.

        THE FAILED ATTEMPT IS A LEDGER ROW. Measured: 48% of a PR's wall clock
        (median 140s) sat in no recorded call, scaling at ~11s per call with a
        264s run-to-run spread inside one PR — the shape of retries, not of fixed
        setup. It was invisible because `usage.append` ran only on the success
        path and the backoff was a bare `time.sleep`. A row with no token counts
        costs nothing and makes the wait auditable.

        `data is None` on a retried or failed attempt: nothing was billed, so
        every token/cost field is zero rather than inherited from a table lookup
        that would invent an invoice out of nothing.

        READERS OF `self.usage` MUST DECIDE WHAT A NON-`ok` ROW MEANS FOR THEM.
        A `"retried"`/`"failed"` row is not a unit of work — it has `output: 0`,
        a real `seconds`, and `provider: "unknown"` as a PLACEHOLDER (no response
        ever arrived to name one), not an observation of an unknown-provider
        success. The latency profile splits its readers accordingly, and the
        split is the contract:

          * THROUGHPUT statistics filter to `ok` (`work_rows`): `tokens_per_second`
            and the per-stage table. Unfiltered, these rows drag the tok/s median
            toward zero and pool the `unknown` bucket with genuinely-unknown-provider
            successes.
          * WALL-CLOCK LOWER BOUNDS do not filter: `floor_seconds` and
            `phase_serial_seconds`. A failed attempt that ran 300s is time that
            elapsed inside that PR, and attempt₀ → backoff → attempt₁ is serial by
            construction; dropping it understates a bound no worker count can beat.
          * The union (`busy_seconds`) does not filter either: a failed attempt
            occupied real network time. The backoff itself falls OUTSIDE every span,
            because this method runs BEFORE `time.sleep` below — deliberately, since
            the gap being measured is supposed to contain it.

        `reason` IS PRESENT ON EVERY ROW AND `None` ON THE HAPPY PATH, which is
        `GeminiClient._attempt_row`'s rule stated once more: a key that appears only on
        failures makes `row["reason"]` a `KeyError` for the ordinary case, and that is
        how a diagnostic column stops being read.

        IT RETURNS THE ROW IT APPENDED, and `_call_and_read` is why: a caller that has
        to find its own row in `self.usage` can only index the list, and `_thoughts`
        records what that costs — `run_ensemble` fans 16 threads onto this one unlocked
        list, so `usage[-1]` belongs to whichever call landed last.
        """
        if data is None:
            input_tokens = output_tokens = thoughts = cached = 0
            cost = 0
            finish = None
            provider = "unknown"
            served = None
            byok = False
        else:
            usage = data.get("usage") or {}
            byok = _is_byok(usage)
            completion = usage.get("completion_tokens", 0) or 0
            details = usage.get("completion_tokens_details") or {}
            prompt_details = usage.get("prompt_tokens_details") or {}
            input_tokens = usage.get("prompt_tokens", 0) or 0
            output_tokens = completion
            # Reported for the record, NOT added to `output`: this provider counts
            # reasoning inside `completion_tokens`, and on the probe it was 85% of
            # them. Double-counting here would inflate exactly the dominant term.
            thoughts = details.get("reasoning_tokens", 0) or 0
            cached = prompt_details.get("cached_tokens", 0) or 0
            # The provider's own figure. Measured on one live call — prompt 19,
            # completion 1,996, reasoning 424 — our table said $0.000505 and the
            # charge was $0.000562, 11% more. That gap IS the open question about
            # whether reasoning sits inside `completion_tokens`, and recording the
            # answer means never having to settle it.
            cost = _billed_cost(usage, model)
            finish = (data.get("choices") or [{}])[0].get("finish_reason")
            # WHICH OF THE 25 ANSWERED. This model is served by 25 upstream providers
            # whose quantization ranges over fp8, fp4 and unknown and whose output
            # price ranges $0.160-$0.560 per 1M — a 3.5x spread on what is nominally
            # one model. Routing is automatic and `allow_fallbacks` defaults on, so two
            # identical arms can be answered by different weights at different prices
            # and nothing in the artifact would say so.
            #
            # That is this project's recurring defect in its purest form: a variable
            # that moves the result and is not recorded. Two open oddities — prose
            # returned under a strict schema, and reasoning running to the 32,000
            # ceiling — are both candidates for being one provider's behaviour rather
            # than the model's, and neither is answerable without this column.
            #
            # "unknown" rather than absent: a missing key reads as a value downstream.
            # `anchor_method` was absent for one arm, the reader's counter fell to its
            # default, and the run was read as 100% unanchored when it was 84% exact.
            provider = data.get("provider") or "unknown"
            # WHICH MODEL ANSWERED, as opposed to which one was asked for. For every
            # pinned id these two are the same string and this column is redundant;
            # for a ROUTER id they are not, and the difference is the whole result.
            # `openrouter/auto-beta` classifies each request and forwards it to a
            # model it chooses per call, so `model` below reads `openrouter/auto-beta`
            # on all of them and the id that actually produced a finding — or spent
            # the dollars — appears nowhere. That is this repository's most expensive
            # defect class stated exactly: a variable that moves the result and is not
            # recorded. It is the same argument that put `provider` on this row one
            # column up, one level higher: `provider` names who served the weights,
            # `served` names which weights.
            #
            # `None` rather than "unknown" when the field is absent: for a pinned id a
            # response that omits `model` says nothing new (the request already fixed
            # it), whereas "unknown" would read as an observed route. Readers that
            # care about attribution must treat `served is None` as "not stated" and
            # fall back to `model` themselves — deliberately not defaulted here,
            # because a silent fallback is what makes a router's arm look pinned.
            served = data.get("model") or None

        row = {
            "model": model,
            "input": input_tokens,
            "output": output_tokens,
            "thoughts": thoughts,
            "cached": cached,
            "cost": cost,
            # 🔴 WHOSE NUMBER `cost` IS, SAID RATHER THAN LEFT TO BE INFERRED FROM WHICH
            # CLIENT WROTE THE ROW. `cost` above is `usage["cost"]` — the gateway's own
            # billed figure, not arithmetic over a price table — and
            # `GeminiClient._attempt_row` writes `"table"` for the opposite case, where
            # the number is ours. Absent, this column was NULL on every OpenRouter row,
            # so "the gateway invoiced it" and "nobody knows how this was priced" were
            # the same value in the one column that exists to keep an invoice apart from
            # a guess — the NULL rule inverted, in the column written to uphold it.
            #
            # ON EVERY ROW THIS CLIENT WRITES, including a retried or failed attempt
            # whose `cost` is a measured 0: the column names the PRICING AUTHORITY this
            # client answers to, which is a property of the client and not of the
            # attempt. `cost IS NULL` beside it still says the gateway named no figure —
            # the two columns answer two questions and neither stands in for the other.
            #
            # EXCEPT A BYOK ANSWER, whose `cost` is OUR derivation from the gateway's
            # list-priced upstream figure (`_billed_cost`), not an invoice — so it says
            # "byok", and a run's share that fell back to the gateway's own capacity
            # is countable from the ledger alone.
            "cost_source": COST_SOURCE_BYOK if byok else COST_SOURCE_INVOICE,
            "finish": finish,
            "provider": provider,
            "served": served,
            # THE WALL CLOCK, RECORDED RATHER THAN MODELLED. Every latency claim about
            # this tier has been token counts divided by an assumed 141 tokens/s that
            # nothing checked — the same shape of reasoning that produced three wrong
            # conclusions in one day. With `output` and `seconds` on one row the rate
            # is derivable instead of assumed, per call, per provider, per arm.
            #
            # Timed per attempt, not per logical call: a retry's two halves have very
            # different stories, and the reasoning-free retry exists precisely because
            # the first half can run all the way to the ceiling.
            "seconds": time.monotonic() - started,
            # WHICH STAGE, read from the call's context. It used to be INFERRED from
            # thoughts and input: the split was clean on the arm it was read from,
            # but it was a heuristic, and it turns silently wrong the day the
            # reasoning policy changes.
            #
            # WHAT IT COVERS: a call writes the stage its caller opened, and the
            # stages the engine opens are listed in `call_stage`'s module docstring.
            # A call whose caller opened none writes `unknown`: expected from a
            # caller that opens no stage, and a missing wrapper on a path that does.
            "stage": current_stage(),
            # WHICH INSTANCE: beside `stage`, not inside it. `stage` names the place
            # in the pipeline and this names the instance at that place
            # (`call_stage.label`). Rows written before it carry no such key, so
            # `None` means "no label" and is NOT `""`: a reader that could not tell an
            # old row from a new row with an empty label would be the opposite of
            # what this key is for.
            "label": current_label(),
            # ONE LEDGER ROW PER ATTEMPT. `started_at` is the attempt's own epoch
            # moment (to place the gap between retries on the wall clock); `attempt`
            # is the attempt's 0-based index; `outcome` is "ok", "retried", "failed"
            # or "discarded"; `slept` is the backoff waited AFTER this attempt, so it
            # sits on the row of the attempt that waited, not on the next one's.
            #
            # "discarded" IS NEVER WRITTEN BY THIS METHOD. `_call_and_read` turns an
            # answer that thought up to the ceiling and came back empty into
            # "discarded" AFTERWARDS, once this row is already in `self.usage`,
            # through the rows its own call collected. A reader looking for
            # "discarded" in this method's body will not find it here.
            "started_at": started_at,
            "attempt": attempt,
            "outcome": outcome,
            "slept": slept,
            "reason": reason,
        }
        self.usage.append(row)
        return row

    def _without_cold(self, body: dict, error_text: str) -> tuple:
        """Take the endpoint that just refused out of THIS request's allowlist.

        Answers `(body, retargeted)`. `retargeted` is True only when the call is
        genuinely going somewhere new — the caller uses it to skip the backoff, and a
        False that read True would turn a wait-it-out into a hot loop against the same
        busy endpoint.

        THREE WAYS THIS DECLINES, all normal:
          * the error blames nobody (`provider_name: null`) — nothing to bench
          * the request named no `only` list — no alternative to move to
          * benching it would empty the list — asking a busy endpoint beats asking none
        """
        provider = _provider_named_in(error_text)
        if provider is None:
            return body, False
        allowed = ((body.get("provider") or {}).get("only")) or []
        if len(allowed) < 2 or provider not in allowed:
            return body, False
        seconds = _mark_cold(provider)
        cold = _cold_now()
        remaining = [p for p in allowed if p not in cold]
        if not remaining or remaining == allowed:
            return body, False
        self.cooldowns.append({"provider": provider, "seconds": seconds,
                               "remaining": list(remaining),
                               "stage": current_stage(), "label": current_label()})
        return {**body, "provider": {**body["provider"], "only": remaining}}, True

    def _next_tier(self, body: dict, attempt: int) -> tuple:
        """`(body, moved)`: the same body sent to tier `attempt` of this id's order
        (`_TIERS`), or the body itself when it has no order, the order is used up, or an
        arm named its own routing.

        RECORDED in `cooldowns`, the list that already says "the pool this call could use
        changed": a review answered by its second or last tier must not read like one its
        first tier answered.
        """
        tiers = _tiers(body.get("model", self.model))
        provider = body.get("provider") or {}
        if (not tiers or attempt >= len(tiers) or self.provider
                or getattr(self.config, "provider_only", None)):
            return body, False
        arm = [p.strip() for p in (getattr(self.config, "provider_ignore", None) or "").split(",")
               if p.strip()]
        rest = {k: v for k, v in provider.items() if k not in ("only", "ignore")}
        self.cooldowns.append({"tier": tiers[attempt], "stage": current_stage(),
                               "label": current_label()})
        return {**body, "provider": {**rest, **_tier_filter(tiers, attempt, arm)}}, True

    def _call(self, body: dict, _attempt: int = 0,
              _rows: Optional[list] = None) -> dict:
        # `_rows` IS AN OUT-PARAMETER FOR THE SUCCESS ROW ONLY, because `_call_and_read`
        # is the one caller that may later disown its own answer. A shared-list index
        # would be the concurrency defect `_thoughts` records; a list the caller owns
        # cannot be appended to by a neighbour.
        started_at = time.time()
        started = time.monotonic()
        # `body["model"]` is ALREADY the resolved id — `_body` ran `_resolve_model`
        # before this method ever saw the request — so the ledger below records
        # what actually went on the wire, not `self.model`. `.get` rather than
        # indexing is defensive only: every body this class actually builds (via
        # `_body`, and every hand-built test dict in this repo) carries a `model`
        # key, so the default below is not reachable today. It exists so a body
        # built by some future caller that skips `_body` fails soft — recording
        # `self.model`, the least-wrong guess — rather than raising `KeyError` out
        # of a retry path.
        model = body.get("model", self.model)
        try:
            data = self._post(body)
        except Exception as exc:
            text = str(exc).lower()
            # NAME THE FIX, don't just relay the vendor's 400. A model that is not in
            # `_NO_STRICT_JSON_SCHEMA` and turns out to reject strict `json_schema`
            # anyway looks, on the wire, exactly like the request this file already
            # knows how to fix — and a bare "400 from OpenRouter: This response_format
            # type is unavailable now" sent someone down a two-hour detour today,
            # because it names the vendor's complaint and not the one-line remedy.
            # Checked against the BODY that was actually sent (`response_format.type
            # == "json_schema"`), not just the error text, so this cannot mistake some
            # other 400 — a malformed schema, a genuinely bad request — for this one.
            if (_SCHEMA_UNSUPPORTED in text
                    and body.get("response_format", {}).get("type") == "json_schema"):
                self._record_attempt(_attempt, started_at, started, model=model,
                                     outcome="failed", slept=0.0, data=None,
                                     reason=_reason_for(exc))
                raise RuntimeError(
                    f"{model} rejected a strict json_schema response_format "
                    f"({exc}); add it to _NO_STRICT_JSON_SCHEMA in "
                    "diffox/llm/openrouter.py to send response_format=json_object "
                    "with the schema in the prompt instead"
                ) from exc
            # TWO CLASSIFIERS, ONE BUDGET, AND ONE VETO IN FRONT OF BOTH. The text
            # answers "what did the gateway say", `transport_blip` answers "did the
            # gateway say anything at all" — the second question was never asked, which
            # is the defect that helper records. `is_timeout` is a VETO rather than a
            # third classifier and it sits ahead of the `or` deliberately: behind it, a
            # `ReadTimeout("timeout")` or a `PoolTimeout("timeout waiting for a
            # connection")` matched `_RETRYABLE` by TEXT and was retried while
            # `transport_blip` was refusing it by TYPE. See `is_timeout`.
            # NO ENDPOINT LEFT TO ROUTE TO ON THIS TIER: ask the next one, at once.
            # Nothing is busy, so there is nothing to wait out.
            if _attempt < self.retries and any(k in text for k in _NO_ENDPOINTS):
                moved_body, moved = self._next_tier(body, _attempt + 1)
                if moved:
                    self._record_attempt(_attempt, started_at, started, model=model,
                                         outcome="retried", slept=0.0, data=None,
                                         reason=_reason_for(exc))
                    return self._call(moved_body, _attempt + 1, _rows)
            if (_attempt < self.retries and not is_timeout(exc)
                    and (any(k in text for k in _RETRYABLE) or transport_blip(exc))):
                # BENCH THE ENDPOINT THAT REFUSED, THEN RETRY WITHOUT IT. The body is
                # otherwise untouched — "THE SAME BODY" below is a rule about the
                # MESSAGES, and this narrowing changes only which endpoints the
                # gateway may choose among.
                #
                # Without it, `only` is failover in name only: measured 2026-08-31, an
                # arm allowing DeepInfra and GMICloud sent every call to DeepInfra and,
                # on 429, asked DeepInfra again — 48 times — while GMICloud was never
                # once tried.
                #
                # A NARROWED RETRY DOES NOT SLEEP. The backoff waits out ONE busy
                # endpoint; moving to a different one is not waiting, and sleeping
                # first would spend the wall clock the pool exists to save.
                body, retargeted = self._without_cold(body, str(exc))
                # THE NEXT TIER (`_TIERS`), which is a different endpoint and so, like a
                # benched one, is not waited for.
                body, moved = self._next_tier(body, _attempt + 1)
                retargeted = retargeted or moved
                window = getattr(exc, "retry_after", None)
                # CAPPED — `_MAX_RETRY_WAIT` says what an uncapped window costs.
                slept = (0.0 if retargeted
                         else min(window or self.backoff * (2 ** _attempt), _MAX_RETRY_WAIT))
                self._record_attempt(_attempt, started_at, started, model=model,
                                     outcome="retried", slept=slept, data=None,
                                     reason=_reason_for(exc))
                if slept:
                    time.sleep(slept)
                # THE SAME BODY. `gemini.py` records what the alternative costs: its
                # retry once dropped the context prefix, the request carried 13
                # characters, nothing raised, and the lens reported on an empty
                # change — a silent recall loss firing exactly under the 429/503
                # pressure that causes retries in the first place.
                return self._call(body, _attempt + 1, _rows)
            self._record_attempt(_attempt, started_at, started, model=model,
                                 outcome="failed", slept=0.0, data=None,
                                 reason=_reason_for(exc))
            raise

        # AN ANSWER THAT ENDED IN AN ERROR IS A FAILED ATTEMPT, NOT AN EMPTY SUCCESS.
        # HTTP 200 with `finish_reason: "error"` raised nothing here, so it was filed
        # `ok` and the lens died later, outside this loop, as "empty response" — one
        # review lost its Concurrency lens that way (1 of 68 lens calls on 3.8 in 14
        # days). Same budget and backoff as the retryable errors above; the row keeps
        # what the gateway reported (0 there), not a guess.
        finish = (((data.get("choices") or [{}])[0] or {}).get("finish_reason")
                  if isinstance(data, dict) else None)
        if finish == "error":
            if _attempt < self.retries:
                body, moved = self._next_tier(body, _attempt + 1)
                slept = 0.0 if moved else min(self.backoff * (2 ** _attempt), _MAX_RETRY_WAIT)
                self._record_attempt(_attempt, started_at, started, model=model,
                                     outcome="retried", slept=slept, data=data,
                                     reason="finish=error")
                if slept:
                    time.sleep(slept)
                return self._call(body, _attempt + 1, _rows)
            self._record_attempt(_attempt, started_at, started, model=model,
                                 outcome="failed", slept=0.0, data=data,
                                 reason="finish=error")
            raise RuntimeError(
                f"{model} ended the generation with finish_reason=error on all "
                f"{_attempt + 1} attempts")
        row = self._record_attempt(_attempt, started_at, started, model=model,
                                   outcome="ok", data=data)
        if _rows is not None:
            _rows.append(row)
        return data

    @staticmethod
    def _content(data: dict) -> str:
        message = ((data.get("choices") or [{}])[0].get("message") or {})
        return (message.get("content") or "").strip()

    def _call_and_read(self, body: dict) -> str:
        """Call, and give a call that thought itself to death one reasoning-free try.

        Measured on the 11-PR `flash50` arm: 13 of 258 calls returned no content at
        all, five stopping at exactly the 32,000-token ceiling with the entire budget
        spent on reasoning. They were 17.3% of the bill and produced nothing — and a
        HUNT lens that returns nothing is a lens whose findings never exist, so the
        same defect was billing us and quietly costing recall at once.

        The retry turns reasoning OFF rather than down. Both dials were measured and
        neither bounds it: `reasoning.max_tokens: 1500` came back with 8,094 reasoning
        tokens, and the effort names ran non-monotonic (`low` produced more thinking
        than `high`). Retrying with a lower effort retries into the same runaway;
        `{"enabled": False}` took reasoning to exactly zero.

        Only when the dead call actually spent reasoning. An empty answer from a call
        that never thought is a different failure, and thinking less cannot fix it —
        masking it would let a broken provider read as a clean file.

        THE DEAD CALL IS MARKED `discarded` RATHER THAN LEFT `ok`. It was billed and it
        produced nothing; while it reads `ok` it is indistinguishable from work, and the
        17.3% above has no column anywhere that could show it growing again.
        """
        own: list[dict] = []
        data = self._call(body, _rows=own)
        if not self._content(data) and self._thoughts(data):
            # 🔴 THE ROW THIS CALL OWNS, NEVER `self.usage[-1]`. That read is the defect
            # `_thoughts` above records: `run_ensemble` fans lenses over 16 threads and
            # `verify_corridor` fans findings over 8, all appending to one unlocked list,
            # so a neighbour landing in the window would have ITS successful call marked
            # discarded — a billed call reported as waste, and this one reported as work.
            if own:
                own[-1]["outcome"] = "discarded"
            data = self._call({**body, "reasoning": {"enabled": False}})
        return self._text(data, body["model"])

    @staticmethod
    def _thoughts(data: dict) -> int:
        """Reasoning tokens FOR THIS RESPONSE, read out of the response.

        It used to read `self.usage[-1]`, and that was wrong the moment anything ran
        concurrently — which is now everything. `harness/cli.py` and `parallel_eval`
        each build ONE client; `run_ensemble` fans lenses over 16 threads and
        `verify_corridor` fans findings over 8, all appending to the same unlocked
        list. The window is real and small: `_call` appends, then `_content` runs, then
        the read happened. A neighbour landing in it made the decision on its row.

        Both directions were reachable and both are silent. A call that burned 32,000
        tokens is declared un-retryable because the neighbour did no thinking — losing
        exactly the 13-in-258 recovery this retry exists for. And an empty answer that
        never thought fires the retry because the neighbour did — the masking the
        docstring above explicitly forbids.
        """
        usage = data.get("usage") or {}
        details = usage.get("completion_tokens_details") or {}
        return details.get("reasoning_tokens", 0) or 0

    def _text(self, data: dict, model: str) -> str:
        text = self._content(data)
        if not text:
            # The failure both other clients hit on their first real call: the output
            # budget can be spent before the answer starts. Loud, never an empty
            # finding list — a clean file and a truncated one must not read alike.
            # From `data`, not `self.usage[-1]`: the shared list is appended by every
            # concurrent call on this client, and a diagnostic that quotes another
            # call's token count sends the next investigation to the wrong place.
            #
            # `model` is the caller's, i.e. `body["model"]` after `_resolve_model` —
            # NOT `self.model`. Once the per-call model is honoured, a `v4-pro` arm
            # that comes back empty must not report "empty response from
            # deepseek-v4-flash-0731": that is the client's configured id, not the
            # model that actually answered, and a diagnostic naming the wrong one
            # sends the next investigation to the wrong seat.
            raise RuntimeError(
                f"empty response from {model} "
                f"(finish={(data.get('choices') or [{}])[0].get('finish_reason')}, "
                f"reasoning={self._thoughts(data)} tokens)"
            )
        return text

    def complete_structured(self, *, system: str, user: str, schema: dict,
                            model: Optional[str] = None, effort: Optional[str] = None,
                            cache_prefix: Optional[str] = None,
                            cache_user: bool = False) -> dict:
        # `cache_user` accepted and ignored: it marks an Anthropic cache breakpoint,
        # and every client is strict-keyword with no **kwargs, so omitting it here
        # would raise mid-corridor on the first K2 seat — after HUNT and K1 have
        # already been billed.
        body = self._body(system, user, schema, effort, cache_prefix, model)
        # `getattr` with a fresh set, not `self._reasoning_refused`: half the suite builds
        # this client with `__new__` and sets its attributes by hand, and a memo that
        # only `__init__` creates raised `AttributeError` from inside the money path on
        # every one of them.
        refused = getattr(self, "_reasoning_refused", None)
        if refused is None:
            refused = self._reasoning_refused = set()
        if self.reasoning == "off" and body.get("model") in refused:
            body = dict(body, reasoning=_LEAST_REASONING)
        try:
            text = self._call_and_read(body)
        except RuntimeError as exc:
            # 🔴 A SEAT THAT REFUSES REASONING OFF IS ASKED AGAIN THE WAY IT ACCEPTS.
            # `{"enabled": False}` was measured decisive on one seat and is a 400 on
            # another: the shipped reader seat answers "Reasoning is mandatory
            # for this endpoint and cannot be disabled." — and for the three hours after
            # the translation stage shipped with the dial off, every translation in
            # production was that 400: one call per review, $0.0000, and every Turkish
            # review arriving in English with the note saying so. A 400 is not billed,
            # so the second request costs what the first would have. Journaled, because
            # a dial that silently does nothing is the class this repository names.
            if self.reasoning != "off" or "reasoning is mandatory" not in str(exc).lower():
                raise
            print(f"diffox: {body.get('model')} refuses reasoning off; asking again with "
                  f"the vendor's default", file=sys.stderr)
            refused.add(body.get("model"))
            body = dict(body, reasoning=_LEAST_REASONING)
            text = self._call_and_read(body)
        try:
            return _loads(text)
        except ValueError:
            # ONE MORE DRAW, and the same request. Measured on the `flash_on` arm: a
            # K2 skeptic answered "refuted: false\n\nConfidence: 0.95\n\nThe code
            # at line 121 does literally contain..." under `strict: true`. The content
            # was right and the format was wrong, so a bought answer was thrown away
            # and — before the corridor learned to isolate a finding — took the PR
            # with it. Almost certainly the same failure that killed `flash_v2` 24.4
            # minutes in, back when the message named neither of the two parses.
            #
            # NOT a reworded prompt. A repair instruction would answer a different
            # question than the one the arm is measuring, and would make an arm's
            # behaviour depend on how often it happened to slip.
            text = self._call_and_read(body)
        try:
            return _loads(text)
        except ValueError as exc:
            # The other half of the ambiguity `_parse` documents, and the half no
            # gateway retry can fix: the model answered, in prose.
            #
            # 🔴 AND WHAT IT SAID IS NOT RECORDED, WHICH THIS MESSAGE USED TO DO. It
            # carried `text[:300]!r}` on the argument that the quote WAS the diagnosis —
            # written before this string had anywhere to go. It has: `ensemble.py` puts
            # it in `lens_failures`, `harness/cli.py` writes that into `usage.json`,
            # `records.completion` stores `usage` whole into `reviews.usage`, and the
            # operator console renders it. Nothing between the raise and that column
            # bounds it. Measured: 618 recorded reasons across 156 `findings.json`,
            # median 433 characters, 614 carrying code or path markers and 510
            # containing a finder's `existing_code` VERBATIM — the customer's own lines,
            # because that is what the finder is instructed to quote. `legal/data.html`
            # says of their code that there is "no column to put it in", and this was
            # the column. `GeminiClient._reason` has refused to record provider text
            # since it was written; this now agrees with it.
            #
            # WHAT REPLACES IT IS DERIVED, NOT ABSENT: the model, the envelope actually
            # sent, the LENGTH of the answer, and the decoder's own sentence. That is
            # enough to tell "the model wrote prose" from "the model wrote JSON with one
            # broken rule" — which is the distinction the two paragraphs below bought —
            # without putting a line of somebody's repository into Postgres.
            #
            # THE ENVELOPE IS READ OFF THE REQUEST, NOT ASSERTED. This message used to
            # say "was sent a strict json_schema" unconditionally, and it is raised on
            # BOTH paths — so every `json_object` model in `_NO_STRICT_JSON_SCHEMA`
            # failed with a sentence naming a request nobody had made. Not a cosmetic
            # defect: on 2026-08-21 it sent this repository's own operator to re-check
            # an edit that had in fact applied, because the error insisted on the mode
            # it had just been moved off. `CLAUDE.md` names the class — a record that
            # cannot distinguish two states is a record of the wrong thing — and the
            # fix is to derive the state rather than restate it.
            #
            # AND THE DECODER'S OWN SENTENCE IS THE RECORD, now that the quote is gone.
            # `str(exc)` names the rule that was broken and where — "Invalid control
            # character at: line 1 column 83", "Invalid \\escape", "Unterminated string",
            # "Expecting value: line 1 column 1" — and it names the DEFECT rather than the
            # model's output: the position is the model's, the rule is ours. Measured cost
            # of not having it, 2026-08-21: the raw-newline class was diagnosable while
            # the SECOND class was not, because every one of the four failures on one
            # pull request spent its whole quote on a
            # `testsuite/integration-arquillian/tests/base/src/test/java/...` path and
            # named nothing — the quote was already the least informative half of this
            # message before it became the half that could not be stored.
            # `CLAUDE.md`: an absorbed error must reach the caller.
            sent = (body.get("response_format") or {}).get("type") or "no response_format"
            raise RuntimeError(
                f"{body['model']} was sent {sent} and answered with "
                f"{len(text)} chars that are not JSON ({exc})"
            ) from exc

    def complete_text(self, *, system: str, user: str, model: Optional[str] = None,
                      effort: Optional[str] = None, cache_prefix: Optional[str] = None,
                      cache_user: bool = False) -> str:
        return self._call_and_read(
            self._body(system, user, None, effort, cache_prefix, model)
        )

    def flush(self) -> int:
        """Zero pending, always — present so the oracle harnesses accept this client."""
        return 0

    def merge_answers(self, answers: dict) -> None:  # oracle protocol, no-op here
        return None

    def dollars(self) -> float:
        """The provider's own figure per call, falling back to the table per call.

        PER ROW and not per run: a provider that starts or stops reporting mid-sweep
        must not double-count a call or drop one.

        The fallback still exists because a response without `cost` has to price
        somehow — reporting a free run would be the worst possible failure for an
        instrument whose entire job is the bill. It is a fallback, though, and its
        arithmetic is known to be low: on the one call measured against the live API
        it came out 11% under what was charged, which is the unresolved question
        about whether reasoning sits inside `completion_tokens`.

        `prompt_tokens` INCLUDES the cached tokens, so billing it whole would price
        the cache at full rate and report no saving at all — the trap
        `GeminiClient.dollars` documents in the same words.
        """
        total = 0.0
        for u in self.usage:
            reported = u.get("cost")
            if reported is not None:
                total += float(reported)
                continue
            model = u.get("model")
            if model is not None and model in self.PRICE_BY_MODEL:
                # A KNOWN id, whoever's client is holding it. `RoutingClient` sends
                # several vendors to one instance, so "the row's model is not this
                # client's sticker" stopped implying "we cannot price it" the day a
                # second id was routed here.
                price_in, price_out = self.PRICE_BY_MODEL[model]
            elif model in _ROUTER_PLUGIN:
                # A ROUTER ID HAS NO RATE — the vendor's own `/api/v1/models` returns
                # `prompt: "-1"` for it, because you "pay the standard rate for
                # whichever model is selected". So the only true price for this row is
                # the `cost` the gateway reported, and it is not here.
                #
                # THIS BRANCH EXISTS BECAUSE THE FALLBACK BELOW WAS WRONG IN THE WORST
                # DIRECTION. A client built with `model="openrouter/auto-beta"` makes
                # rows whose model IS `self.model`, so an unpriced row skipped every
                # branch and landed on `self.PRICE` — `deepseek-v4-flash`'s $0.14/$0.28
                # — while the band the run actually asked for may have been serving
                # `deepseek-v4-pro` at ~$3.84/1M. A router arm would have reported a
                # bill up to 13x low and looked exactly like a correct one, which is
                # the same failure `RoutingClient.dollars` refuses to commit for a
                # missing vendor.
                if model not in self._warned_models:
                    self._warned_models.add(model)
                    print(
                        f"WARNING: {model!r} is a router and has no published rate; "
                        f"this row carried no billed `cost`, so it is priced at "
                        f"{self._UNKNOWN_MODEL_PRICE} (top tier) rather than at any "
                        "model's sticker. Check `usage: {include: True}` is reaching "
                        "the gateway before believing this total.",
                        file=sys.stderr,
                    )
                price_in, price_out = self._UNKNOWN_MODEL_PRICE
            elif model is not None and model != self.model:
                # The row was sent to a different model than this client's sticker
                # (`--verify-model`/`--mechanical-model` on the shared client) and
                # the provider stayed quiet about the charge. `self.PRICE` is
                # `deepseek-v4-flash-0731`'s rate; silently applying it here is
                # exactly the failure this finding names — understating the number
                # a model comparison exists to measure. Warn once and price high
                # rather than guess low.
                if model not in self._warned_models:
                    self._warned_models.add(model)
                    print(
                        f"WARNING: dollars() has no price for {model!r} (client's "
                        f"sticker is {self.model!r}); billing it at "
                        f"{self._UNKNOWN_MODEL_PRICE} (top tier) instead of "
                        f"silently applying {self.model!r}'s rate.",
                        file=sys.stderr,
                    )
                price_in, price_out = self._UNKNOWN_MODEL_PRICE
            else:
                price_in, price_out = self.PRICE
            cached = u.get("cached", 0)
            fresh = max(u["input"] - cached, 0)
            rate = self.CACHE_READ_BY_MODEL.get(model or "", self.CACHE_READ_RATE)
            total += (fresh + cached * rate) * price_in / 1e6
            total += u["output"] * price_out / 1e6
        return total
