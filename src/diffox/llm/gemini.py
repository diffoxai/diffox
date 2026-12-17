"""A Gemini stand-in for `LLMClient`, for two experiments the Anthropic client cannot run.

Duck-typed to `complete_structured(system=, user=, schema=, model=, effort=,
cache_prefix=)`, so every stage of the engine accepts it unchanged.

Two questions this exists to answer, and the first matters more:

1. CAN A CHEAP MODEL QUOTE VERBATIM? Snippet anchoring is the mechanism the whole
   pipeline rests on: the finder returns `existing_code`, and a deterministic
   sliding-window match derives the position. Measured on Sonnet, effort=high gave
   23 of 23 exact and effort=low gave 9 exact / 4 fuzzy / 1 unanchored. If a much
   cheaper model cannot quote, there is a capability FLOOR under the finder and the
   cost model has a hard bottom. If it can, the finder is commoditisable.

2. A CROSS-VENDOR JUDGE. `Config.judge_models` was built for an ensemble and has
   only ever been polled single-vendor, which means the adjudicator and the thing
   being adjudicated come from the same lab. That is a stated DoD item and it cannot
   be closed with one vendor's models.

Context caching IS implemented, because it is the largest single cost lever left.
Measured across 14 PRs, HUNT is 62% of a review's bill, and its context block — 16k
tokens on a median PR — was being billed once per lens, nine times over. Gemini's
explicit cache stores it once and every later call reads it at a tenth of the input
price; storage is $1 per 1M tokens per hour, so 16k tokens held for the two minutes a
review takes costs about $0.0005.

The cache is created lazily on the first call that carries a `cache_prefix` and
reused for every call with the SAME prefix, which is exactly the ensemble's shape:
one byte-stable block, N lenses. A different prefix creates a different cache rather
than silently reusing the wrong one.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Optional

from diffox.config import Config

from diffox.llm.call_stage import current_label, current_stage
from diffox.llm.envfile import require_key

# Gemini's thinking dial, mapped from the engine's effort vocabulary.
#
# 🔴 THIS MAP WRITES THE FIELD 3.7-flash IGNORES, and the reason is a sentence about a
# model this project no longer runs. Gemini 3.6 Flash exposed `thinking_level` with only
# two settings, low and high — no medium, xhigh or max — so the engine's five-step
# vocabulary was mapped onto `thinking_budget` instead, which takes a token count.
# Verified against the API at the time: 32768 accepted, 65536 rejected, so 32768 was the
# ceiling and "max" meant exactly that. All true, all about 3.6, and never re-read when
# the seat moved to 3.7 — where the ladder is a different field, is three rungs deep, and
# BINDS. See the second block under the map.
#
# The budget is a CAP, not a reservation. Asked "2+2", the model spent 111 thinking
# tokens at budget=16384 and 118 at 32768 — raising it costs nothing unless the model
# has something to think about. (Measured on 3.6, where the budget was the dial.)
_THINKING = {"none": 0, "low": 512, "medium": 4096, "high": 16384, "xhigh": 24576,
             "max": 32768}

# 🔴 THE ABOVE WAS VERIFIED ON 3.6 AND DOES NOT HOLD ON 3.7-flash. Probed directly
# 2026-08-13, one prompt, three budgets:
#
#     thinking_budget      thoughts spent
#            512                767      OVER budget
#          16384               4354
#          32768               2116      LESS than the 16384 run
#
# Not binding and not monotonic — the same shape `openrouter._REASONING`'s own comment records for
# DeepSeek, where `low` produced more reasoning than `high`. Two vendors, two
# thinking dials, both measured, both fake.
#
# 🔑 BUT ZERO BINDS, and the note above never tried it. Probed 2026-08-20 on the summary
# call's real prompt, six draws: `thinking_budget=0` returned thoughts=0 every time, and so
# did 128 — while the natural level on the same prompt spent 1,761-1,950. So the dial is not
# uniformly fake: the OFF switch works and the non-zero LEVELS do not bind. That distinction
# is worth money on any call whose input is small, because thinking is billed as output —
# measured on the summary call, $0.00199 -> $0.00054 with a digest-sized prompt (-73%) and
# $0.01378 -> $0.01035 with the whole diff (-25%, the diff's input being a floor).
#
# `none` is for calls that SUMMARISE something already written. It is deliberately not used
# by any lens: a finding is a judgement, and the one measurement this project has on cutting
# deliberation for judgement work says findings fall with it (16 -> 9 across 8 paired calls).
#
# So an arm cannot be described as "run at effort=high" THROUGH THIS FIELD: the label is
# sent and the model spends what it wants (observed on `g37`: median 2,088, mean 5,386,
# max 27,281 across 762 calls). Do not spend an arm trying to raise it here.
#
# 🔑 BUT THE DIAL THAT BINDS IS A DIFFERENT FIELD, AND IT WAS NEVER TRIED UNTIL
# 2026-08-21. `thinking_level` is not gone on 3.7-flash. The SDK offers four levels and
# THIS MODEL ACCEPTS THREE — `MINIMAL` is refused — and across those three it binds and it
# is MONOTONIC, which `thinking_budget` never was:
#
#     thinking_level      thoughts      seconds
#            LOW             1,098          3.3
#         MEDIUM             2,459          7.0
#           HIGH            13,312         24.8
#
# THE REFUSAL IS THE EVIDENCE, not a footnote to it: `MINIMAL` comes back
# `400 INVALID_ARGUMENT ... not supported for this model`, and a dial that REJECTS a value
# is a different kind of thing from one that swallows every value and does as it likes.
# Four in the SDK and three on the wire is also why the count has to name which is which:
# an enum is a claim about the library, not about the seat — the same shape as the 3.6
# sentence above, which was true of a model and read as true of a field.
#
# 🔴 SO THE SHIPPED REVIEW RUNS AT THE TOP RUNG AND NO CONFIGURATION SAYS SO. Three
# control draws on the same payload at what ships (`thinking_budget=16384`, i.e.
# `effort="high"`) spent 12,769 / 10,674 / 13,387 thoughts — `HIGH`'s 13,312. What the
# note above calls the model's NATURAL reasoning is this ladder's top rung: not natural,
# just the default nobody had named. Which makes `Config.effort` INERT for every Gemini
# lens call — "low" and "high" put different numbers into an ignored field and buy the
# same depth at the same price.
#
# WHY THE MAP IS NOT SIMPLY SWITCHED TO `thinking_level`. It would move every lens call
# onto a different request field to reach a depth already measured as the same one, which
# changes the conditions every published F1 and dollar figure was measured under and buys
# nothing at the top rung. The change worth making would be a change of RUNG, and that is
# priced in the next paragraph.
#
# WHAT A LOWER RUNG COSTS, AND IT IS FINDINGS. 15 lenses x 3 depths, one PR, same
# payloads, one variable:
#
#     depth        thoughts   findings
#     control       120,237         12
#     MEDIUM         28,864          4    4.2x fewer thoughts, a third of the findings
#     LOW             5,988          2    8 of the 15 lenses spent ZERO thoughts
#
# This reproduces the prompt-cap probe (16 -> 9) with a cleaner instrument and a worse
# ratio, which is why the conclusion there stands here: the dial is real, and its price is
# findings.
#
# 🔴 THAT MATRIX RAN ON THIS REPOSITORY'S OWN COMMITS, so `CLAUDE.md` forbids reading its
# per-lens structure as a score — all 12 findings came from the 5 discrepancy lenses,
# which is a fact about a docs-heavy diff and not about the roster. What transfers is the
# DIRECTION, and the direction is corroborated by an instrument that did not share the
# corpus. Any per-lens depth policy needs the held-out corpus, and it has a mechanism
# against it before it starts: `agreement_floor=2` means 30.2% of published findings carry
# exactly two lenses, so a lens dropped to a rung where it goes silent costs somebody
# else's second vote, not just its own production.


#: The prefix that means "Google's own API", as opposed to the same model reached
#: through a gateway (`google/gemini-...` on OpenRouter is a different road with its
#: own pricing and its own handling of the thinking budget).
GEMINI_PREFIX = "gemini-"


def gemini_model_in(*candidates: Optional[str]) -> Optional[str]:
    """The first `gemini-` id among `candidates`, in the order given, or None.

    ONE COPY OF A DERIVATION THAT EXISTED IN FOUR PLACES, and the duplication was the
    defect rather than any single line of it. Every caller that builds a Gemini seat has
    to answer two questions — "does this config route anything to Google" (the GATE) and
    "then which id does the seat carry" (the PICKER) — and each site wrote the picker by
    hand over its own tuple. Two of them drifted from their own gate:

        `harness/cli.py`     gate included the judge ids, picker did not
                             -> Gemini named ONLY as judge crashed the CLI at startup
        an eval sweep        gate included `dedup_model`, picker did not
                             -> Gemini named ONLY for dedup would kill the sweep

    One was live and one latent, which is the argument for collapsing them: a rule that
    has to hold in four hand-written places holds in two.

    ORDER IS THE CALLER'S, deliberately, and it is not cosmetic. `self.model` is what
    `_cache_for` binds the context cache to, so the caller must put the model its own
    calls will use FIRST and the incidental ones (judge, dedup) last. Passing a set
    would also make the result depend on iteration order, and this project hashes its
    configuration.
    """
    return next((m for m in candidates if m and m.startswith(GEMINI_PREFIX)), None)


#: What a LENS is allowed to take. See `GeminiClient.__init__` for why it is this long
#: and why it is no longer the only answer.
DEFAULT_TIMEOUT_MS = 600_000


class GeminiClient:
    #: FALSE, and the reason is one line of `_cache_for`: the entry is keyed on
    #: `(prefix, system)` and created with `system_instruction=system`, so the
    #: per-lens prompt is part of the entry's identity. No two lenses of one review
    #: ever name the same entry. Measured: 244 cache entries for 244 lens calls,
    #: 1.000 per call, 0 misses.
    #:
    #: This vendor also bills NO cache-creation charge — see `cache_events`, where
    #: storage is the only term caching adds — so N simultaneous first calls cost
    #: exactly what one does. Both halves of the Anthropic warm-up argument are
    #: therefore absent here, and `run_ensemble` skips the serialised first call.
    #:
    #: NOT FIXABLE BY SHARING ONE ENTRY, which is the tempting reading. The provider
    #: refuses `cached_content` together with `system_instruction` on a request, so
    #: a single entry for all lenses would have to carry the lens prompt in the user
    #: turn — a prompt change, measurable only against a 0.09 F1 noise floor, to
    #: chase the 0.8% of the bill that cache STORAGE now costs. The warm-up call is
    #: 40s of wall clock for free; that is the part worth taking.
    prefix_cache_is_shared = False

    def __init__(self, config: Optional[Config] = None, model: Optional[str] = None,
                 api_key: Optional[str] = None, service_tier: Optional[str] = None,
                 fallback_tier: Optional[str] = None, retries: int = 2,
                 backoff: float = 2.0, cache_ttl: int = 600,
                 timeout_ms: int = DEFAULT_TIMEOUT_MS) -> None:
        # A NON-POSITIVE TIMEOUT IS NOT A BOUND. `0` is the shape an absent setting
        # reaches a constructor as, and what a library does with it — no bound at all, or
        # fail instantly — is a coin toss nobody meant to call.
        if timeout_ms <= 0:
            raise ValueError(
                f"timeout_ms must be positive; {timeout_ms!r} bounds nothing, and a "
                f"caller that meant 'no bound' has to say so with a large number")
        from google import genai

        self.config = config or Config()
        # DERIVED FROM THE CONFIG, never a literal. This defaulted to
        # `"gemini-3.6-flash"`, which was the shipped id when the parameter was written
        # and has been wrong since 2026-08-13 — so any caller that omitted `model` ran a
        # model the config did not name, and every artifact attributed the result to the
        # config. Found 2026-08-15: a tool constructed `GeminiClient(cfg)` for its
        # `--semantic-dedup` replay, whose own comment said it "runs on `mechanical_model`
        # (gemini-3.6-flash)" — a sentence that was true once and described neither the
        # field nor the stage by then (`semantic_dedup` ships OFF as well).
        #
        # RAISES rather than guessing. A Gemini client on a config that names no Gemini
        # model has no defensible id to send, and picking one silently is how a
        # measurement comes to describe a model nobody selected — the defect class this
        # repo pays for most. `self.model` is not merely a fallback either: `_cache_for`
        # creates the context cache with `caches.create(model=self.model)` and Gemini
        # binds cached content to ONE model, so a wrong value here costs the cache too.
        if model is None:
            model = gemini_model_in(self.config.finder_model,
                                    self.config.mechanical_model,
                                    self.config.verify_model)
            if model is None:
                raise ValueError(
                    "GeminiClient needs a model: pass model=..., or configure a "
                    "`gemini-` id in finder_model / mechanical_model / verify_model. "
                    "Defaulting would send a model the configuration does not name."
                )
        # AN EXPLICIT MODEL IS CHECKED TOO, and it was not. The branch above derives an
        # id and refuses to guess; passing one bypassed every word of that reasoning, so
        # `GeminiClient(cfg, model=cfg.mechanical_model)` — the shape three research
        # tools use — built a Gemini client around whatever that field happened to hold.
        # Safe only by coincidence of the current default: the field has named
        # `gemini-3.6-flash`, `claude-` ids and OpenRouter ids at different points this
        # month, and on any of those this client would have sent a model the vendor does
        # not serve, or bound its context cache to one.
        #
        # A WRONG ID HERE IS NOT A CLEAN FAILURE. `_cache_for` calls
        # `caches.create(model=self.model)`; the cache serves 94.6% of input tokens on
        # the shipped arm, so the cheap outcome is a mid-run API error and the expensive
        # one is a run that silently stops caching. Refusing at construction is the only
        # place the mistake is still legible.
        if not str(model).startswith(GEMINI_PREFIX):
            raise ValueError(
                f"GeminiClient was given {model!r}, which is not a `gemini-` id. This "
                "client speaks only to Google's API and binds its context cache to "
                "this exact model, so a foreign id fails at the call or silently costs "
                "the cache. Route it through `RoutingClient` instead of naming a seat."
            )
        self.model = model
        # "flex" is half the standard price in exchange for a relaxed latency SLA.
        # For PR review that trade is almost free: a review that returns in a minute
        # or two is well inside what the CI run around it already costs. None leaves
        # the account default (standard).
        # THE CONFIG IS THE POLICY, the argument is the override. `is None` rather
        # than `or`: `service_tier=None` passed explicitly and "not passed" are the
        # same request here (both mean "use the policy"), but an `or` would also
        # swallow a deliberate empty string and silently consult the config — the
        # shape `CLAUDE.md` names as reading an absent value as a measured one.
        cfg_tier = getattr(config, "service_tier", None) if config else None
        cfg_fallback = getattr(config, "fallback_tier", None) if config else None
        self.service_tier = cfg_tier if service_tier is None else service_tier
        self.fallback_tier = cfg_fallback if fallback_tier is None else fallback_tier
        self.retries = retries
        self.backoff = backoff
        self.tiers_used: list[str] = []
        self._init_cache_ledger(cache_ttl)
        self._cache_min = 1024              # below this the API refuses to cache
        # What each created cache will be billed STORAGE for. Deliberately NOT in
        # `usage`: `dollars()` pairs `usage[i]` with `tiers_used[i]` positionally, so
        # a row with no matching tier would shift every later call onto the wrong
        # price — an instrument added to remove a measurement defect, introducing one.
        #
        # STORAGE IS IN `dollars()` since 2026-08-16 (`CACHE_STORAGE_PER_MTOK_HOUR`).
        # This block used to end by flagging an open question — "whether `caches.create`
        # ALSO bills its contents at the input rate is not documented anywhere this repo
        # has checked" — as a reason to under-bill in the meantime rather than guess.
        # That question is now checked, not guessed: Google's published Gemini API
        # pricing (ai.google.dev/gemini-api/docs/pricing, read 2026-08-17) states context
        # caching as exactly two components — storage per token-hour, and cached tokens
        # read at a discounted rate on the requests that use them — with no third,
        # separate charge for the `caches.create()` call itself. `_row_cost` already
        # applies that discounted rate to every call's `cached_content_token_count`,
        # including the FIRST call after a cache is created (it too passes
        # `cached_content=`, and the provider reports the same field on it). So
        # `CACHE_STORAGE_PER_MTOK_HOUR` plus the existing `cached * 0.10` term in
        # `_row_cost` is the COMPLETE cache cost model — there is no missing "creation"
        # term to add, unlike Anthropic's prompt caching, which bills the WRITE itself at
        # 1.25x (`router.py`'s docstring) and genuinely needs one.
        # The cache ledger itself is opened by `_init_cache_ledger`, called above.
        self._genai = genai
        # A REQUEST TIMEOUT, because without one a hung socket has no bound and
        # the caller has no way to impose one. Measured twice: a 50-PR
        # evaluation run sat at 36/50 for 13h42m with its process alive and
        # healthy in `ps`, and a HUNT-only run stopped producing for over an hour
        # after a DNS outage while its worker threads stayed blocked. The
        # Anthropic client has carried `timeout=180` since 40b625a for exactly
        # this reason; this side never did, so every runner built on top
        # inherited an unbounded call and had to rediscover it.
        #
        # 600s, not 180s: `effort=high` with adaptive thinking legitimately runs
        # for minutes on a large diff, and a bound that cuts real work is worse
        # than none — it would turn slow lenses into silent recall loss.
        #
        # 🔴 AND THAT ARGUMENT IS ABOUT LENSES, WHICH IS WHY THE NUMBER IS NOW THE
        # CALLER'S. Two stages sit between a review FINISHING and its comment being
        # posted — translation and patch synthesis — and a reader is waiting behind
        # both. Each bounds its BATCH with a deadline that only stops STARTING calls,
        # deliberately, because cutting one in flight spends the money and throws the
        # answer away. Composed with a fixed 600s ceiling the real bound was
        # `deadline + 600s`: a call started at 89.9s could run to 689.9s.
        #
        # Measured in production 2026-08-29, on the first hosted review after patch
        # synthesis shipped: the previous six reviews took 29-54s and that one had
        # not posted after 27 minutes. The exposure was reachable from the day
        # translation shipped; the new stage is what made it likely.
        self._client = genai.Client(
            # `os.environ[...]` here raised a bare KeyError out of a constructor, and
            # the operator's real question is why a Gemini client existed at all —
            # `Config.mechanical_model` defaults to one, so this fires on a plain
            # `diffox review` that names no provider anywhere.
            api_key=api_key or require_key(
                "GOOGLE_API_KEY", setting="mechanical_model", provider="Gemini",
            ),
            http_options=genai.types.HttpOptions(timeout=timeout_ms),
        )
        self.usage: list[dict] = []

    # Flex is best-effort capacity, and it says so with a 503. Measured over two
    # eight-call bursts: 3 of 16 large calls came back
    # "503 UNAVAILABLE ... currently experiencing high demand", and wall-clock for
    # the same work was 83s once and 975s the other time. A single large flex call
    # in isolation returns in 9-16s, the same band as standard — so the failures and
    # the latency are queueing under burst, not the tier being slow.
    #
    # That makes flex usable rather than unusable: 503 is retryable, and falling
    # back to standard converts an outage into full price for that one call instead
    # of a lost lens. Half price whenever capacity exists, standard price when it
    # does not.
    _RETRYABLE = ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED")

    @classmethod
    def _reason(cls, exc: Exception) -> str:
        """Which condition this failure is, as a BOUNDED label for the ledger.

        The first `_RETRYABLE` marker present wins, so the order of that tuple is the
        classification order and "503 UNAVAILABLE …" reads as `503` — a numeric code
        is more specific than the word beside it. A failure matching nothing is
        labelled by exception type.

        THE PROVIDER'S MESSAGE IS DELIBERATELY NOT RECORDED. It can echo request
        content, the ledger's rows are quoted into documents, and `CLAUDE.md` is
        unambiguous that no masking of a possibly-sensitive string is acceptable —
        the safe move is to never carry it, the same argument that keeps `.env`
        contents out of every log. A label answers the question the row exists for:
        429 means our own concurrency against a quota and 503 means the provider is
        short of capacity, and those need opposite responses.
        """
        text = str(exc)
        for marker in cls._RETRYABLE:
            if marker in text:
                return marker
        return f"type:{type(exc).__name__}"

    def _call(self, system: str, user: str, schema: Optional[dict], effort: Optional[str],
              _attempt: int = 0, cache_name: Optional[str] = None,
              model: Optional[str] = None):
        from google.genai import types

        # A cached entry already pins the system instruction; sending it again is
        # rejected as a conflict.
        cfg: dict = {} if cache_name else {"system_instruction": system}
        if cache_name:
            cfg["cached_content"] = cache_name
        tier = self.service_tier
        if tier and _attempt >= self.retries and self.fallback_tier:
            tier = self.fallback_tier  # capacity denied often enough; pay full price
        if tier:
            cfg["service_tier"] = tier
        budget = _THINKING.get(effort or self.config.effort, 4096)
        cfg["thinking_config"] = types.ThinkingConfig(thinking_budget=budget)
        # SENT ONLY WHEN ASKED FOR. `None` is the shipped value and must leave the
        # request byte-identical to every arm on disk, so this is a membership test
        # and not `cfg["seed"] = self.config.seed` — a null seed on the wire is a
        # different request from no seed at all, and every arm on disk would stop
        # being comparable for a field nobody set. No count is written here: the
        # number is derivable and a hard-coded one was already wrong once (115
        # against an actual 120) before this line was reviewed. See `Config.seed` for what it does and,
        # more to the point, what it does not do.
        seed = getattr(self.config, "seed", None)
        if seed is not None:
            cfg["seed"] = seed
        if schema is not None:
            cfg["response_mime_type"] = "application/json"
            cfg["response_json_schema"] = schema

        # TIMED PER ATTEMPT, and the failures are recorded too — see `_attempt_row`.
        # Until this existed a Gemini row carried no `seconds` at all, so an arm that
        # spent 473 minutes on 18 PRs could only be diagnosed by INFERENCE from the
        # tier-fallback rate. The OpenRouter client has recorded this since the
        # latency work; this is the same column.
        started = time.monotonic()
        try:
            response = self._client.models.generate_content(
                model=model or self.model, contents=user,
                config=types.GenerateContentConfig(**cfg),
            )
        except Exception as exc:
            elapsed = time.monotonic() - started
            text = str(exc)
            budget = self.retries + (1 if self.fallback_tier else 0)
            # 🔴 A BROKEN CONNECTION MATCHES NO MARKER, AND `_RETRYABLE` IS ALL MARKERS.
            # `google-genai` 2.16.0 sends through `httpx.Client.send` and catches no
            # transport error, so a reset or a dropped chunked body arrives here as a
            # bare `httpx.RemoteProtocolError`/`ConnectError` whose text contains none of
            # `503`, `UNAVAILABLE`, `429`, `RESOURCE_EXHAUSTED` — the same shape measured
            # on the gateway client, where 217 of 1235 recorded `lens_failures` were
            # transport failures and not one of them was ever retried. When this client IS
            # the reader seat, its callers are the suggestion button and the translations,
            # so the stage that dies is one the customer paid for. WHETHER it is that seat
            # is configuration, not something a comment can state: `handler._mechanical_client`
            # dispatches on `Settings.reader_model`, and an id outside
            # `GATEWAY_VENDOR_PREFIXES` is what routes a review here. (This line used to say
            # the seat ran "on every hosted review", which the shipped default — a gateway
            # id — has made false; status written as prose rots when the config moves.)
            #
            # ONE DERIVATION AND NOT TWO. The condition is a fact about httpx, which is
            # what both vendors' transports are; `openrouter.transport_blip` is where the
            # measurement that bought it is recorded, so it is imported rather than
            # retyped here. Imported lazily, on the error path only, like this file's own
            # `types` import — a second hand-written copy is the duplication `CLAUDE.md`
            # calls the defect.
            # AND `is_timeout` IS A VETO IN FRONT OF BOTH CLASSIFIERS, not a third one.
            # This client's markers are status codes, and a gateway that times out
            # upstream really does put one in the message — `503 UNAVAILABLE: upstream
            # timed out` is ONE string — so a timeout matched by TEXT was retried here
            # too while `transport_blip` refused it by TYPE. Imported from the same
            # place for the same reason: one reading of the condition, not two.
            from diffox.llm.openrouter import is_timeout, transport_blip  # noqa: PLC0415

            if _attempt < budget and not is_timeout(exc) and (
                    any(k in text for k in self._RETRYABLE) or transport_blip(exc)):
                slept = self.backoff * (2 ** _attempt)
                # THE FAILED ATTEMPT IS TIME THAT ELAPSED INSIDE THIS PR, so it goes
                # on the record with a real `seconds` and zero tokens. Recorded
                # BEFORE the sleep, so the backoff falls outside the span — the same
                # boundary `openrouter.py` documents, because the gap being measured
                # is supposed to contain it.
                self._attempt_row(model, tier, _attempt, elapsed, "retried",
                                  slept=slept, reason=self._reason(exc))
                time.sleep(slept)
                # `cache_name` MUST be forwarded. `complete_structured` sends the
                # context prefix ONLY through the cache when one exists (`body =
                # user if name else ...`), so dropping it here does not fall back
                # to an inline prefix — it strips the diff, the file context and
                # every derived section from the request. Measured on a 4037-char
                # pack: the retried attempt carried 13 characters and no cached
                # content, nothing raised, and the lens reported on an empty
                # change. A silent recall loss, firing exactly under the 429/503
                # pressure that causes retries in the first place.
                # `model=` FORWARDED THROUGH THE RETRY. Dropping it here would
                # re-create the very defect this parameter exists to close: the
                # first attempt runs the requested model, the retry silently runs
                # the client's default, and the arm becomes a mixture nobody
                # declared. That is exactly the shape that invalidated three
                # OpenRouter arms — a per-call override honoured on the happy path
                # and lost on the one that fires under load.
                return self._call(system, user, schema, effort, _attempt + 1,
                                  cache_name=cache_name, model=model)
            self._attempt_row(model, tier, _attempt, elapsed, "failed",
                              reason=self._reason(exc))
            raise
        elapsed = time.monotonic() - started
        tier_used = tier or "default"
        self.tiers_used.append(tier_used)
        u = getattr(response, "usage_metadata", None)
        row = {
            # THE MODEL SENT, not the client's default. `complete_structured` used to
            # accept `model=` and drop it, so a `--finder-model gemini-3.7-flash`
            # arm would have run 3.6 and recorded 3.6 — the self-confirming shape
            # that cost three arms on the OpenRouter side before it was found.
            "model": model or self.model,
            "input": getattr(u, "prompt_token_count", 0) or 0,
            "output": getattr(u, "candidates_token_count", 0) or 0,
            "thoughts": getattr(u, "thoughts_token_count", 0) or 0,
            "cached": getattr(u, "cached_content_token_count", 0) or 0,
            "finish": str(getattr(response.candidates[0], "finish_reason", None))
            if getattr(response, "candidates", None) else None,
            # WHICH STAGE PAID. `OpenRouterClient` has recorded this since the
            # latency work and this client did not, so the two vendors produced
            # artifacts of different resolution: on 2026-08-15 the shipped stack's
            # cost could be split by stage (lens 97.2%, k1 2.7%, intent 0.1%) only
            # because that arm happened to run on OpenRouter. The same question
            # asked of a Gemini arm returned `{None: 12}`.
            #
            # That gap points the wrong way for how this project actually works:
            # exploration runs on the cheap, fast model — today `gemini-3.7-flash` —
            # so the arms we iterate on most were the ones we could not attribute.
            "stage": current_stage(),
            # WHICH INSTANCE: beside `stage`, not inside it. `stage` names the place
            # in the pipeline and this names the instance at that place
            # (`call_stage.label`). Rows written before it carry no such key, so
            # `None` means "no label" and is NOT `""`: a reader that could not tell an
            # old row from a new row with an empty label would be the opposite of
            # what this key is for.
            "label": current_label(),
            # AN ESTIMATE, AND IT SAYS SO. The OpenRouter row's `cost` is the
            # provider's own figure (`usage: {include: true}`); this one is our
            # arithmetic over `PRICE_BY_MODEL`, which is the exact shape that had
            # this project reporting Opus at three times its real rate for a year
            # because nothing compared the table to an invoice. A consumer summing
            # `cost` across both vendors is mixing an invoice with a guess, and
            # `cost_source` is what lets it notice.
            #
            # Priced at the tier that ACTUALLY served the call, not the one
            # configured: a flex request that fell back bills at standard, and that
            # difference is the number the tier is being evaluated on.
            "cost_source": "table",
            # WALL TIME OF THIS ATTEMPT, not of the call including its retries: the
            # retried attempts are their own rows, so summing the column gives the
            # network time and summing `slept` gives the backoff. Splitting them is
            # the point — a stage that is slow because the provider is slow and one
            # that is slow because it keeps being denied capacity need opposite
            # fixes.
            "seconds": elapsed,
            "attempt": _attempt,
            "slept": 0.0,
            # `"ok"`, and the column's ABSENCE used to mean the same thing. Every
            # Gemini arm already on disk has no `outcome`, and the latency profiler
            # reads a missing `outcome` as work — so adding it here is backward
            # compatible by that reader's own contract.
            "outcome": "ok",
            # Present and `None` on the happy path so the column exists on EVERY row.
            # A key that appears only on failures makes `r["reason"]` a KeyError for
            # the ordinary case, which is how a diagnostic column stops being read.
            "reason": None,
        }
        row["cost"] = self._row_cost(row, tier_used)
        self.usage.append(row)
        return response

    def _attempt_row(self, model, tier, attempt: int, elapsed: float,
                     outcome: str, *, slept: float = 0.0,
                     reason: Optional[str] = None) -> None:
        """Record an attempt that produced NO response.

        Zero on every token and cost field rather than a table lookup: nothing was
        billed, and inventing an invoice for a call that never returned is the
        defect `openrouter.py` records making. What IS real is the time.

        `tiers_used` is appended in lockstep, because `dollars()` pairs it with
        `usage` BY POSITION — a row without its tier would shift every later call
        onto the wrong price. The tier costs nothing to record and a zero-token row
        prices to 0.0 under any of them, but the alignment is load-bearing.
        """
        self.tiers_used.append(tier or "default")
        self.usage.append({
            "model": model or self.model,
            "input": 0, "output": 0, "thoughts": 0, "cached": 0,
            "finish": None,
            "stage": current_stage(),
            # WHICH INSTANCE: beside `stage`, not inside it. `stage` names the place
            # in the pipeline and this names the instance at that place
            # (`call_stage.label`). Rows written before it carry no such key, so
            # `None` means "no label" and is NOT `""`: a reader that could not tell an
            # old row from a new row with an empty label would be the opposite of
            # what this key is for.
            "label": current_label(),
            "cost_source": "table",
            "cost": 0.0,
            "seconds": elapsed,
            "attempt": attempt,
            "slept": slept,
            "outcome": outcome,
            # `None` on a row that succeeded, never "" or "ok": a counter over this
            # column must be able to tell "nothing went wrong" from "something went
            # wrong and was not classified".
            "reason": reason,
        })

    def _init_cache_ledger(self, cache_ttl: int) -> None:
        """Open every piece of cache state in ONE place, ctor and fixture alike.

        `tests/test_llm.py::_gemini_with_fake_caches` builds a client field by field
        because the constructor needs an API key and a `google.genai` install. That
        fixture had to be edited every time this client learned a new cache field,
        and a fixture that drifts from the constructor is the defect `CLAUDE.md`
        names outright — a green test over a schema the author imagined. One
        initialiser means the next field lands in both at once.

        `cache_events` is the PRICED ledger; `cache_misses` is deliberately a second
        list (see `_release_cache` and the fallback in `complete_structured`).
        """
        self.cache_ttl = cache_ttl
        self._caches: dict[str, str] = {}       # prefix hash -> cache resource name
        # HOLDERS, and a lock over all three dicts. `_cache_for` is called from 16
        # lens threads (`ensemble._HUNT_WORKERS`) and `_release_cache` DELETES a
        # provider-side resource: a check-then-delete race would pull the entry out
        # from under a sibling still reading it, which the provider answers with
        # `403 CachedContent not found` — measured, not guessed. Refcounted rather
        # than "delete after the last lens", because nothing here knows which lens
        # is last.
        self._cache_holders: dict[str, int] = {}
        self._cache_keys: dict[str, str] = {}   # resource name -> prefix hash
        self._cache_lock = threading.Lock()
        self.cache_events: list[dict] = []
        #: Calls that named a cache entry the provider no longer had, and therefore
        #: paid full input rate for their prefix. Separate from `cache_events`
        #: because that list is PRICED — appending a miss to it would bill storage
        #: for an entry that was not there.
        self.cache_misses: list[dict] = []

    def _cache_for(self, prefix: str, system: str) -> Optional[str]:
        """Resource name of the cache holding `prefix`, creating it once.

        Keyed on the prefix AND the system prompt, because a cached entry pins both
        — reusing a cache built with lens A's system prompt for lens B would send
        the wrong instructions and the mistake would look like a bad finding, not a
        cache bug. In the ensemble the system prompt varies per lens while the
        prefix does not, so each lens gets its own entry over one shared block; the
        saving comes from the second call onward within a lens is not where it comes
        from — it comes from `cached_content` being billed at a tenth of input on
        every read.

        Returns None when the API declines (block under the minimum, quota, an
        unsupported model). A failure here must cost money, not correctness, so the
        caller falls back to sending the prefix inline.

        A returned name is HELD by the caller: the holder count is incremented here
        and `_release_cache` must be called for every non-None return, or the entry
        bills storage until its TTL expires. `complete_structured` does that in a
        `finally`.

        THE CHECK-THEN-ACT ON `_caches` IS DELIBERATE AND BOUNDED. The lock is released
        before `caches.create`, so two threads asking for the SAME `(prefix, system)` at
        the same time would create two entries. Holding the lock across the create would
        serialise all 16 lens threads' cache creation, which is the wait
        `run_ensemble`'s fan-out exists to remove. It is also unreachable in the
        ensemble: the key includes the system prompt and no two lenses share one, and
        draws are sequential. If it were reached the cost is bounded and self-healing —
        each name gets its own holder count and each is deleted by its own release, and
        `_release_cache` evicts the memo only when it still points at the name being
        released (`self._caches.get(key) == name`), so the loser cannot delete the
        winner's entry. Once raised in review with the consequence of the memo being
        cleaned up under a live entry, which is the case that guard already covers.
        """
        import hashlib

        key = hashlib.sha256(f"{prefix}\x00{system}".encode("utf-8")).hexdigest()[:24]
        with self._cache_lock:
            if key in self._caches:
                name = self._caches[key]
                if not name:
                    # THE NEGATIVE MARKER IS `""` AND THE RETURN TYPE IS `Optional[str]`,
                    # so it is normalised here rather than handed out. NOT a live defect
                    # and it never was: every consumer tests truthiness (`_call` builds
                    # `cached_content` under `if cache_name:`, `complete_structured`
                    # chooses its body under `if name`, `_release_cache` returns early on
                    # a falsy name), and the pre-refcount version returned the marker the
                    # same way. It is a trap being closed, not a bug being fixed — the
                    # next caller to write `if name is not None` would be the one paying.
                    # Once reported in review with the consequence "passes
                    # cached_content='' to the API", which does not happen.
                    return None
                self._cache_holders[name] = self._cache_holders.get(name, 0) + 1
                return name
        if len(prefix) // 4 < self._cache_min:
            return None
        from google.genai import types

        try:
            cached = self._client.caches.create(
                model=self.model,
                config=types.CreateCachedContentConfig(
                    contents=[prefix], system_instruction=system,
                    ttl=f"{self.cache_ttl}s",
                ),
            )
        except Exception:
            with self._cache_lock:
                self._caches[key] = ""  # negative-cached: do not retry per call
            return None
        # TOKENS FIRST, because that is the unit storage is billed in ($1 per 1M
        # tokens per hour) and `caches.create` has just reported the exact count.
        # Persisting only characters would force whoever prices this later to pick a
        # divider — this repo's own precedent is //4, source diffs run nearer 3, CJK
        # and base64 nearer 1-2 — i.e. a 25%-to-4x error inside a record whose stated
        # purpose is to stop anyone guessing. `chars` stays as a fallback for a
        # response that omits usage metadata, and `expire_time` is the entry's real
        # lifetime rather than the ttl we asked for.
        #
        # Both halves of `chars`, because the entry holds both: leaving the system
        # instruction out understates every entry by the size of a lens prompt.
        _usage = getattr(cached, "usage_metadata", None)
        with self._cache_lock:
            self._caches[key] = cached.name
            self._cache_keys[cached.name] = key
            self._cache_holders[cached.name] = 1
            self.cache_events.append({
                "name": cached.name,
                "tokens": getattr(_usage, "total_token_count", None),
                "chars": len(prefix) + len(system),
                "expire_time": str(getattr(cached, "expire_time", "")) or None,
                "ttl_seconds": self.cache_ttl,
                # STORAGE IS BILLED BY DURATION, so the duration is recorded rather
                # than assumed. `None` and not 0.0 until the entry is released:
                # "never released" and "released instantly" are different facts and
                # `dollars()` prices them differently — the first falls back to the
                # full TTL, which is what the provider will bill for an entry left
                # to expire.
                "created_monotonic": time.monotonic(),
                "released": False,
                "lifetime_seconds": None,
            })
        return cached.name

    #: WHAT THE PROVIDER ACTUALLY BILLS, and the reason `_release_cache` exists.
    #: Probed directly 2026-08-19, one prompt, `gemini-3.7-flash`:
    #:
    #:   * `ttl="60s"` is ACCEPTED — the 600s this client asked for was never a
    #:     provider floor.
    #:   * `caches.delete(name=...)` succeeds and the entry is gone immediately: a
    #:     later call naming it returns `403 PERMISSION_DENIED / CachedContent not
    #:     found (or permission denied)`, which is NOT in `_RETRYABLE` and therefore
    #:     used to arrive at the caller as a dead lens.
    #:   * `cached_content` CANNOT be combined with `system_instruction` on the same
    #:     request (`400 INVALID_ARGUMENT`), so the entry has to pin the lens prompt
    #:     and one entry per lens is a provider constraint, not a choice. The
    #:     "one write and N-1 reads" design `ensemble.run_ensemble` still cites is
    #:     unreachable on this vendor.
    #:
    #: So the only dial over storage is HOW LONG the entry exists, and the entry is
    #: read exactly once: measured on `holdout_g37`, 252 entries against 274,446
    #: cached tokens per PR over 260,638 entry tokens — 1.05 reads per entry, each
    #: entry paying 600s of storage for one call's worth of use. That is $0.04345 of
    #: the arm's $0.34309 per PR.
    _CACHE_GONE = ("PERMISSION_DENIED", "CachedContent not found", "NOT_FOUND")

    @classmethod
    def _cache_is_gone(cls, exc: Exception) -> bool:
        """Is this failure "the entry named by `cached_content` is not there"?

        Matched on the provider's own words, taken from the probe above rather than
        from a guess: `403 PERMISSION_DENIED. {... 'message': 'CachedContent not
        found (or permission denied)' ...}`. The message is TESTED against, not
        recorded — `_reason` states why a provider string never enters the ledger.
        """
        text = str(exc)
        return any(marker in text for marker in cls._CACHE_GONE)

    def _release_cache(self, name: Optional[str]) -> None:
        """Drop one hold, and DELETE the entry when the last holder lets go.

        Storage is billed by duration, and this client used to hold every entry for
        the full TTL because nothing ever ended one: a lens call reads its entry
        once, in under two minutes, and then the entry sat billing for the rest of
        the 600s. Deleting at the end of the call is the whole saving — no prompt
        byte changes, so no arm on disk moves for a quality reason.

        THE TTL IS DELIBERATELY LEFT ALONE. Shortening it would be the other route
        to the same money and it introduces a failure mode this one does not: a long
        lens call whose entry expires mid-generation, which the provider answers with
        the 403 above. An entry that is deleted after its own call has returned
        cannot expire under anyone.

        A FAILED DELETE IS NOT A SILENT ONE. `released` stays False and `dollars()`
        then prices that entry at the full TTL — the pessimistic branch, which is
        what the provider will bill for an entry left to expire on its own.
        """
        if not name:
            return
        with self._cache_lock:
            remaining = self._cache_holders.get(name, 1) - 1
            if remaining > 0:
                self._cache_holders[name] = remaining
                return
            self._cache_holders.pop(name, None)
            key = self._cache_keys.pop(name, None)
            # Evicted from the memo too, so a later call with the same prefix and
            # system prompt CREATES a fresh entry instead of naming a deleted one.
            # `review._hunt_with_redraw` re-runs the whole ensemble when a lens died and
            # the pool came back empty, which is exactly that case.
            if key is not None and self._caches.get(key) == name:
                del self._caches[key]
        try:
            self._client.caches.delete(name=name)
        except Exception:
            deleted = False
        else:
            deleted = True
        if not deleted:
            return
        with self._cache_lock:
            for event in self.cache_events:
                if event.get("name") == name and not event.get("released"):
                    event["released"] = True
                    created = event.get("created_monotonic")
                    if created is not None:
                        event["lifetime_seconds"] = time.monotonic() - created
                    break

    def complete_structured(self, *, system: str, user: str, schema: dict,
                            model: Optional[str] = None, effort: Optional[str] = None,
                            cache_prefix: Optional[str] = None,
                            cache_user: bool = False) -> dict:
        # Accepted and ignored: this vendor takes no `cache_control`
        # breakpoint. Every client here is strict-keyword with no **kwargs, so a
        # signature that omits this raises TypeError the moment a K2 seat runs on
        # a non-Anthropic verify model — an arm this repo has actually measured.
        name = self._cache_for(cache_prefix, system) if cache_prefix else None
        try:
            body = user if name else (f"{cache_prefix}\n\n{user}"
                                      if cache_prefix else user)
            try:
                response = self._call(system, body, schema, effort, cache_name=name,
                                      model=model)
            except Exception as exc:
                # AN ENTRY THAT IS GONE MUST COST MONEY, NOT A LENS. `403
                # PERMISSION_DENIED` is not in `_RETRYABLE`, so before this branch a
                # cache that had expired or been deleted arrived at `run_ensemble` as
                # a dead lens — recall loss priced as a saving. The retry sends the
                # prefix inline at full input rate (~$0.007 on a lens-sized block) and
                # the miss is RECORDED: an unrecorded fallback is a cost with no
                # cause, and this is the one path that can silently un-cache a run.
                if not (name and self._cache_is_gone(exc)):
                    raise
                self.cache_misses.append({
                    "name": name, "stage": current_stage(),
                    "label": current_label(),
                    "model": model or self.model,
                })
                response = self._call(
                    system, f"{cache_prefix}\n\n{user}", schema, effort,
                    cache_name=None, model=model)
        finally:
            self._release_cache(name)
        text = (response.text or "").strip()
        if not text:
            # Same failure the Anthropic path hit on its first real call: the budget
            # can be spent before the answer starts. Loud, not an empty finding list.
            raise RuntimeError(
                f"empty response (finish={self.usage[-1]['finish']}, "
                f"thoughts={self.usage[-1]['thoughts']} tokens)"
            )
        return json.loads(text)

    def complete_text(self, *, system: str, user: str, model: Optional[str] = None,
                      effort: Optional[str] = None, cache_prefix: Optional[str] = None,
                      cache_user: bool = False) -> str:
        # Accepted and ignored: this vendor takes no `cache_control`
        # breakpoint. Every client here is strict-keyword with no **kwargs, so a
        # signature that omits this raises TypeError the moment a K2 seat runs on
        # a non-Anthropic verify model — an arm this repo has actually measured.
        body = f"{cache_prefix}\n\n{user}" if cache_prefix else user
        return self._call(system, body, None, effort, model=model).text or ""

    def flush(self) -> int:
        """Zero pending, always.

        The oracle protocol converges by RECORDING prompts it cannot answer and
        replaying them next round; a real model answers on the spot, so there is
        never a backlog. Present so the harnesses built around the oracle accept
        this client unchanged.
        """
        return 0

    def merge_answers(self, answers: dict) -> None:  # oracle protocol, no-op here
        return None

    # $/1M tokens for gemini-3.6-flash, STANDARD tier, from the published pricing.
    # Output covers thinking tokens, as it does on the Anthropic side.
    #
    # An earlier version of this file guessed (0.30, 2.50) and understated every
    # Flash figure by 5x on input and 3x on output. The numbers here are read off
    # the pricing page, not inferred.
    #
    # Flex and Batch are both HALF of standard — (0.75, 3.75) — in exchange for
    # relaxed latency. For PR review that is close to free money: a review that
    # returns in a minute or two is well inside what CI already costs a developer.
    PRICE = (1.50, 7.50)
    PRICE_FLEX = (0.75, 3.75)

    #: PER MODEL, because `PRICE` is a class constant and the client now honours a
    #: per-call `model=`. Without this a `gemini-3.7-flash` arm is billed at 3.6's
    #: rate and reads 4x its real cost — the same shape as the Opus row that sat 3x
    #: wrong for a year, except pointing the other way, which is worse: an arm that
    #: looks expensive gets killed and never re-measured.
    #:
    #: 🔴🔴 CORRECTED 2026-08-26 AGAINST THE VENDOR'S OWN PAGE, and BOTH rows were
    #: wrong — by 2x, in OPPOSITE directions, which is why no ratio between an arm and
    #: its baseline could ever have shown it.
    #:
    #: https://ai.google.dev/gemini-api/docs/pricing, page stamped "Last updated
    #: 2026-08-26 UTC", for gemini-3.7-flash AND gemini-3.6-flash, which it prices
    #: IDENTICALLY:
    #:
    #:     standard   $0.75  in / $3.75  out   through 2026-12-31, then $1.50 / $7.50
    #:     flex       $0.375 in / $1.875 out   through 2026-12-31, then $0.75 / $3.75
    #:     batch      $0.375 in / $1.875 out   through 2026-12-31
    #:     priority   $1.35  in / $6.75  out   through 2026-12-31
    #:
    #: Corroborated the same day by a SECOND independent source, which is the
    #: discipline the price audit asks for and the one this table never had:
    #: OpenRouter's per-endpoint listing for `google/gemini-3.7-flash` gives
    #: `google-ai-studio` 0.750/3.750 and `google-ai-studio/flex` 0.375/1.875.
    #:
    #: WHAT THE OLD ROW GOT WRONG, because the reasoning is the reusable part. It read
    #: "list is $0.75/$3.75 under a 50% campaign that runs through the end of 2026, so
    #: the invoice is $0.375/$1.875" — but $0.75/$3.75 IS the campaign-discounted
    #: STANDARD rate on that page, so the 50% was applied TWICE and the standard column
    #: ended up holding the FLEX rate. `GeminiClient` builds `genai.Client(api_key=...)`
    #: — AI Studio, not Vertex — and `harness/cli.py` defaults the tier to "standard",
    #: so every shipped review was billed at half. CLAUDE.md names this exact failure:
    #: "measured under `flex` while the CLI paid `standard`", and this is its third
    #: instance in this repository.
    #:
    #: The 3.6 row was wrong the other way: (1.50, 7.50) is the POST-2026 standard
    #: rate, so it read 2x high today — "an arm that looks expensive gets killed and
    #: never re-measured", which is the failure the row's own old comment warned about.
    #:
    #: 🔴 EVERY gemini-3.7-flash DOLLAR FIGURE PUBLISHED BEFORE THIS COMMIT IS HALF THE
    #: TRUE COST. A reader of an older commit should double any 3.7 number in it.
    #:
    #: 🔴 AND ON 2027-01-01 BOTH TIERS DOUBLE AGAIN. Do not encode that here before it
    #: happens — a constant that prices the future bills today's calls wrong — but the
    #: date is on the vendor's page and the price audit is the place to catch it.
    PRICE_BY_MODEL = {
        "gemini-3.6-flash": ((0.75, 3.75), (0.375, 1.875)),
        "gemini-3.7-flash": ((0.75, 3.75), (0.375, 1.875)),
    }

    #: Context-cache STORAGE, $1 per 1M tokens per hour, billed on the entry's tokens
    #: for its whole TTL whether or not it is read again. Stated in `_cache_for`'s own
    #: comment since the cache shipped and billed nowhere until 2026-08-16: measured on
    #: `holdout_g37`, 252 entries / 4,953,250 tokens / 600s TTL = $0.0435 per PR, which
    #: is +26.7% on the $0.163 every published figure quotes.
    #:
    #: 🔴 THE CAMPAIGN CAVEAT ABOVE APPLIES HERE TOO: this is Google's list rate, not
    #: verified against an invoice the way the per-token prices were reasoned about.
    #: Record first, and correct this constant the day a bill is actually read, rather
    #: than let a guess sit uncompared for a year the way the Opus rate did.
    #:
    #: THIS IS THE ONLY TERM CACHING ADDS — there is no separate "cache creation"
    #: charge to add alongside it. See the long comment on `self.cache_events` in
    #: `__init__` for the check (Google's published pricing, read 2026-08-17): context
    #: caching bills storage-per-hour (this constant) and a discounted per-token rate on
    #: reads (`_row_cost`'s existing `cached * 0.10`), and nothing else. Unlike
    #: Anthropic's prompt caching, which bills the WRITE itself at 1.25x, Gemini's
    #: `caches.create()` call has no token-based charge of its own.
    CACHE_STORAGE_PER_MTOK_HOUR = 1.00

    def dollars(self) -> Optional[float]:
        """Priced per call by the tier that actually served it, plus cache storage.

        `None`, NOT 0.0, when any cache entry did not report a token count. `_cache_for`
        stores `total_token_count` with a None default and this file's own comment
        refuses to divide `chars` by a guessed divider — so an unpriced entry means the
        run's bill is unknown. Returning a number that omits it would under-bill
        silently, which is the shape of defect `CLAUDE.md` names twice: an absent
        measurement read as a value, and a cost figure published without checking what
        produced it. `harness/cli.py` already renders a null dollars with a reason.

        A fallback call is billed at standard even though the client was configured
        for flex, so a single rate over the whole run would understate the bill by
        exactly the amount the fallbacks cost — which is the number the tier is
        being evaluated on.
        """
        total = 0.0
        for i, u in enumerate(self.usage):
            tier = self.tiers_used[i] if i < len(self.tiers_used) else self.service_tier
            total += self._row_cost(u, tier)

        for event in self.cache_events:
            # `in` then an explicit None check, never `.get(...) or 0`: a missing key and
            # a reported zero are different facts and only one of them is priceable.
            #
            # BOTH `tokens` AND `ttl_seconds` get this treatment, not just the first.
            # `.get("ttl_seconds") or 0` used to sit on the very next line below this
            # comment: a missing or `None` TTL divided to zero hours and priced that
            # entry's storage at exactly $0.00 — silent, complete-looking, and the
            # identical under-billing shape the `tokens` guard above exists to stop.
            # An entry that genuinely reports `ttl_seconds: 0` still prices to $0 for
            # that entry, correctly — the guard is against ABSENCE read as zero, not
            # against a real zero.
            tokens = event["tokens"] if "tokens" in event else None
            if tokens is None:
                return None
            ttl_seconds = event["ttl_seconds"] if "ttl_seconds" in event else None
            if ttl_seconds is None:
                return None
            # BILLED FOR AS LONG AS IT EXISTED, which is the TTL only for an entry
            # nobody ended. `_release_cache` deletes an entry when its call returns
            # and records the measured lifetime; a delete that FAILED leaves
            # `released` False and falls back to the TTL, the pessimistic branch.
            #
            # Read with `in` and an explicit None check, never `.get(...) or ttl`:
            # a released entry whose lifetime rounded to 0.0 is a real measurement
            # and must not silently reprice itself at ten minutes.
            #
            # 🔴 SAME UNVERIFIED-INVOICE CAVEAT as `CACHE_STORAGE_PER_MTOK_HOUR` and
            # the `0.10` cached-read multiplier: Google's published model is "tokens
            # cached x duration of storage", and deleting the entry is what ends that
            # duration. Nobody here has read a bill that separates the two. The
            # direction of the assumption is stated so a later reader can check it:
            # if storage is in fact billed on the TTL as ASKED, the run costs what
            # the `released: False` branch says, and this term is understated by
            # exactly the difference.
            billed = ttl_seconds
            if event.get("released") and "lifetime_seconds" in event:
                lifetime = event["lifetime_seconds"]
                if lifetime is None:
                    return None
                billed = min(lifetime, ttl_seconds)
            hours = billed / 3600.0
            total += (tokens / 1e6) * self.CACHE_STORAGE_PER_MTOK_HOUR * hours

        return total

    def _row_cost(self, row: dict, tier: str) -> float:
        """Dollars for ONE recorded call; `dollars()` is the sum of this over the run.

        ONE implementation, two readers — the per-row `cost` field written at record
        time and the run total computed later. Two copies of this arithmetic is how
        an artifact comes to state a per-stage breakdown that does not add up to the
        run's own bill, and a reader has no way to tell which of the two is wrong.

        Takes the tier explicitly rather than reading `self.tiers_used`, because the
        two callers know it by different routes: `_call` has just appended it,
        `dollars()` recovers it by position.
        """
        std, flex = self.PRICE_BY_MODEL.get(
            row.get("model") or self.model, (self.PRICE, self.PRICE_FLEX))
        ci, co = flex if tier == "flex" else std
        # `prompt_token_count` INCLUDES the cached tokens, so billing it whole
        # would price the cache at full rate and report no saving at all.
        cached = row.get("cached", 0)
        fresh = max(row["input"] - cached, 0)
        # 🔴 THE `0.10` IS UNVERIFIED AGAINST AN INVOICE — same caveat as
        # `CACHE_STORAGE_PER_MTOK_HOUR` above, and the rule it answers to is the same
        # one: "a cost figure must never be published without checking which tier and
        # which vendor produced it" (`CLAUDE.md`). It is Google's published cached-
        # content discount (a tenth of the input rate), read off the pricing page, not
        # reasoned against a bill anyone here has actually paid. The corrected
        # $0.20604/PR figure rides on this multiplier being right. Record first, and
        # correct it the day someone reads an invoice and compares it to what this line
        # predicted — the check the Opus rate went a year without.
        cost = (fresh + cached * 0.10) * ci / 1e6
        cost += (row["output"] + row["thoughts"]) * co / 1e6
        return cost
