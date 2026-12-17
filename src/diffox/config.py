# src/diffox/config.py
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

#: THE WORDS A REVIEW'S RECORD NAMES AS ITS TIER, loosest first (`reviews.sensitivity`, whose CHECK holds this list).
#: `Config.sensitivity` took them until 2026-11-25, when it went with the lens engine's other settings (step 6b-5 of the
#: one-engine removal); the service sent none since 2026-10-27, and the CLI's `--sensitivity` went on 2026-11-24. Kept
#: here, where the field was, so a reader of a stored row reads the words it may hold.
SENSITIVITY_TIERS: tuple[str, ...] = ("high", "medium", "low")

#: THE SCORES A SELECTOR DECIDED BY, the word a review's record names beside its tier (`funnel.selector`, stored in
#: `reviews.selector`): one finder's. Here, beside the tiers and for their reason. The column's CHECK also admits `union`,
#: the word reviews of the two-finder union stored until it was deleted on 2026-11-23.
SELECTOR_SCORES: tuple[str, ...] = ("single",)


class Refused(ValueError):
    """A review the engine refuses by name before any model call: a finder no seat can run the look on
    (`look/pipeline.refuse_unrunnable`), a look with no checkout (`look/pipeline.refuse_without_checkout`). A
    `ValueError`, as every refusal of a configuration here is, so a caller that catches one still does; a class of its
    own so the command line can answer it with the sentence and exit 2 (`harness/cli.main`) without catching the
    `ValueError` a bug raises."""


@dataclass
class Config:
    # 🟢 `Config()` IS THE LOOK SINCE 2026-11-24 (step 6b-3 of the one-engine removal: the engine that runs live is the
    # only engine), AND SINCE 2026-11-25 IT HOLDS WHAT THE LIVE CODE READS (step 6b-5): the look and the stages around it
    # (the comment, the translation, the fixes, the reader seats), the context pack (`pipeline_run.pack_of`), the clients
    # that are not Anthropic's (kept for a later program that gives the look a tool loop on other providers), and the
    # eval's judge. The lens engine's settings went that day — its stages, gates, floors and seats, its `sensitivity`,
    # and `pipeline`, which chose between engines while there was more than one — with the notes that measured them,
    # which are in the history at `286e1e45`, as is this seat's history before the look. A removed setting is refused at
    # construction (a `TypeError`), and by name by `arms.apply_arm` and the command line. Why the look reads on Claude
    # Haiku is on `arms.ARMS["look"]`.
    #
    # THE LOOK'S SINCE 2026-11-24 (the note at the top of the class): the look reads the change with this one model, through
    # a tool loop only the Anthropic client runs (`look.pipeline.refuse_unrunnable` refuses any other before the first call).
    finder_model: str = "claude-haiku-5-5"
    # THE LOOK'S SINCE 2026-11-24 (the note at the top of the class): no stage of the look calls it, and it is recorded in
    # the manifest's `models`; it stays a field while the Gemini client reads it (`llm/gemini.py`).
    verify_model: str = "claude-haiku-5-5"
    # THE LOOK'S SINCE 2026-11-24, for `verify_model`'s reasons above.
    mechanical_model: str = "claude-haiku-5-5"
    judge_model: str = "claude-opus-4-8"
    # THE LOOK'S EFFORT (`look/pipeline`), and the default for every call that does not pass its own; the intent passes
    # `low` (`understand.intent`). Why `high`, and why ultra's arm moves it: `arms.ARMS`.
    effort: str = "high"  # low|medium|high|xhigh|max
    judge_models: list[str] = field(default_factory=list)  # empty => [judge_model]; cross-vendor ensemble
    # THE FOUR RENDERING BUDGETS LEFT ON 2026-12-03 (manifest "24"): `max_context_chars`, `max_dependency_chars`,
    # `file_window_radius` and `max_graph_callers` sized the prefix the context packer rendered for every lens call, and
    # nothing read them after the packer stopped rendering on 2026-11-25 (`context/packer`). Every review's policy holds
    # `vars(config)` and its id hashes it (`review.review_id_for`), so a review from that day has a new id and a policy
    # without the four. What each one bounded, and how the first grew from 60,000 to 750,000, is in the history at
    # `b738e4430db134e40c4e56e5abeccb5fa58e961c`.
    # A queryable code graph. Off by default: building it walks the repo
    # (or indexes file_context ∪ dependency_context) and the failed bulk-import
    # A/B showed that *how* context is injected matters more than volume. When
    # on, callers/callees outside the changed files enrich the pack's blast radius
    # as thin refs — never whole files.
    use_repo_graph: bool = False
    max_graph_files: int = 400  # repo-walk cap
    # Whether the pack collects the repository's HISTORY (blame and the file's commit log) into its git context, which the
    # manifest's git payload and the review id hash (`manifest._git_payload`). On by default: the hosted service clones the
    # repository and always sets `repo_root`. It was the only input of the lens engine's regression lens until that engine
    # was deleted on 2026-11-24. (The repo graph, when `use_repo_graph` is on, reads the checkout for its own reasons and
    # is not governed by this.)
    use_git_context: bool = True
    #: Gemini service tier, and it lives HERE because the shipped policy names it.
    #: It was set in a script outside the package as `None if no_flex else "flex"`,
    #: which made flex the default while that script's own comment said "FLEX IS
    #: OPT-IN NOW" and while the shipped configuration is documented as `--no-flex`.
    #: Three consequences, all measured on 2026-08-18:
    #:
    #:  * `--shipped` measures `Config()` exactly and refuses flags it would ignore,
    #:    so it could not express the shipped tier — every `--shipped` arm ran
    #:    flex-first, i.e. NOT the shipped policy;
    #:  * `_arm.json` stamps `vars(Config())`, so none of the 172 arms on disk says
    #:    which tier it ran (recoverable only from the `tiers_used` column);
    #:  * flex refuses under load rather than queueing. That day it returned 503 on
    #:    ~100% of attempts, so 775 of `ship_fresh31`'s 1,201 lens attempts were
    #:    refused flex calls — 43% of the arm's lens wall clock for zero output.
    #:
    #: `None` is standard/default. Flex is HALF PRICE and remains available by asking
    #: for it explicitly, which is the only way it should ever be on: `holdout_g37`'s
    #: published $0.16259/PR was 94% flex-served and the same rows at standard are
    #: $0.29964, so the discount is real when the capacity is — and it is not ours to
    #: assume. Pair it with `fallback_tier="standard"` or a refusal is a lost call.
    service_tier: Optional[str] = None
    fallback_tier: Optional[str] = None
    #: OpenRouter Auto Router cost band, and it lives HERE for the reason the two
    #: fields above it do: a policy the shipped configuration names must be a field
    #: the shipped configuration can express and `_arm.json` can stamp.
    #:
    #: `openrouter/auto-beta` is not a model. It classifies each request and forwards
    #: it to whatever the market spends on for that task inside the chosen band, so
    #: the band IS the arm. Four probe calls on 2026-08-18, one prompt, effort=high:
    #:
    #:     (unset)   deepseek/deepseek-v4-flash   $0.000425   ~$0.28/1M out
    #:     low       deepseek/deepseek-v4-flash   $0.000382   ~$0.28/1M out
    #:     medium    deepseek/deepseek-v4-pro     $0.006768   ~$3.84/1M out
    #:     high      z-ai/glm-5.2                 $0.007919   ~$4.52/1M out
    #:
    #: Three models across four calls, and a 17x spread in what a call costs. A run
    #: that does not record which band it asked for records nothing about its own
    #: price — the `service_tier` defect exactly, and this field exists so it is not
    #: repeated on a second vendor.
    #:
    #: `None` IS NOT A DEFAULT HERE, it is a refusal: `OpenRouterClient._body` raises
    #: rather than sending a router id with no band. The vendor documents an unset
    #: request as routing "as if you had asked for roughly the low band", AND that a
    #: workspace's saved Routing preferences apply to every Auto Router request — with
    #: a "prevent overrides" toggle that can beat the request itself. So an unstamped
    #: band is a number that was true while someone was watching an account page.
    router_cost_tier: Optional[str] = None
    #: Which weight precisions a gateway call may be answered on, as a COMMA-JOINED
    #: STRING (e.g. "fp8,bf16"), or `None` for the vendor's default (all of them).
    #:
    #: WHY THIS IS A POLICY AND NOT A PREFERENCE. One gateway model id is served by 28
    #: endpoints whose quantization ranges over fp4, fp8, bf16 and `unknown`, at a 8.4x
    #: spread in output price, and routing is automatic with fallbacks on. Two runs of
    #: one arm can therefore be answered by different WEIGHTS and nothing in the
    #: artifact would say so. Measured on this repository's own wire checks: an arm
    #: pinned to an fp8 provider still took a call on Sail Research, which is fp4,
    #: because `--finder-provider` pins the FINDER SEAT and the corridor, dedup and K1
    #: seats route themselves.
    #:
    #: AN ALLOWLIST, NEVER A DENYLIST. The vendor names four separate 4-bit levels —
    #: `int4`, `fp4`, `mxfp4`, `nvfp4` — so "exclude fp4" excludes one of four, and the
    #: fifth name added next quarter would silently pass a denylist. `unknown` is
    #: excluded by construction for the same reason: an undeclared precision cannot
    #: promise it is not 4-bit.
    #:
    #: A STRING RATHER THAN A LIST, DELIBERATELY. `_arm_fingerprint` stamps
    #: `vars(config)` filtered to non-container values, so a `list` field would run and
    #: NOT be recorded — the third instance this session of a policy that moves the
    #: result and leaves no trace (`service_tier`, `router_cost_tier`). A string is
    #: stamped, greppable, and diffable between two arms.
    #:
    #: "fp8,bf16,unknown" AND NOT "exclude fp4", because this is an allowlist and the
    #: paragraph above it explains why. Measured 2026-09-01: this id serves exactly two
    #: precisions — fp8 on 13 endpoints, `unknown` on 9 — and `quantizations: ["fp4"]`
    #: answers 404, so naming the admitted values excludes every 4-bit level the vendor
    #: has AND the fifth one it adds next quarter. `bf16` is named even though this id
    #: serves none, because THIS FIELD APPLIES TO EVERY SEAT and the other gateway model
    #: does: `deepseek-v4-flash-0731` is served at bf16 by Morph. An allowlist derived
    #: from one model's endpoint set would have silently benched an endpoint of another
    #: at a precision STRICTLY WIDER than the one it admits — found by
    #: `tests/llm/test_openrouter.py::test_an_UNPINNED_model_sends_no_provider_block`
    #: going red, which is the test noticing that this field is global and the reasoning
    #: behind it was not. Admitting `unknown` is a deliberate
    #: choice against this field's own original stance ("an undeclared precision cannot
    #: promise it is not 4-bit"): the fast half of the board is `unknown`, and excluding
    #: it caps the seat at Modal's tp50 47 — measured, `quantizations: ["fp8"]` with
    #: `sort: "throughput"` routes to Modal on 4 of 4 probes.
    provider_quantizations: Optional[str] = None
    #: How the gateway orders the surviving endpoints: "price", "throughput" or
    #: "latency". `None` is the vendor default (price-based load balancing).
    #:
    #: Stamped for the same reason as the field above: it selects WHICH endpoint of a
    #: model answers, so two arms that differ only here are two different measurements
    #: — and the endpoint catalogue reports `throughput_last_30m: null` for all 28
    #: endpoints of the shipped flash id, so this dial cannot be evaluated from the
    #: catalogue and has to be measured through it.
    provider_sort: Optional[str] = None
    #: Comma-joined provider names the gateway must NOT route to, fallbacks left ON among
    #: the rest — the knob for the TAIL, where `provider_sort` is the knob for the mean.
    #: Measured 2026-09-02 on 19 PRs: `sort=throughput` moved the mean 584s -> 390s and
    #: the p90 993s -> 956s, because a lens wave ends with its slowest call and the
    #: fallback chain still lands one call per slow PR on DeepInfra (14 tok/s) or Novita
    #: (35). `only` would remove them too, but with fallbacks off, and a busy endpoint
    #: then costs the review instead of a slow answer. A NAME LIST ROTS — endpoint
    #: availability flips within the hour — so this is a measurement dial first; whether a
    #: list belongs in `_VENDOR_POLICY` is decided by the arm that runs through it.
    #:
    #: 🔴 AND THE ARM SAID NO. The same 19 PRs under `--shipped --provider-ignore
    #: DeepInfra,Novita,Z.AI`, against the shipped arm: the three names never answered,
    #: and the tail did not move — max 1005s -> 1065s, median 280s -> 402s, mean 390s ->
    #: 411s, bill +9%. The slowest calls now sat on Parasail at 12.6-25 tok/s (it had
    #: served the same lenses at 68 tok/s an hour earlier) and on Reka, which the earlier
    #: arm never saw; two lens calls died on a closed connection. The tail is not a slow
    #: ENDPOINT, it is endpoint VARIANCE, and a name list cannot subtract variance. Left
    #: in place as the instrument that measured this; NOT in `_VENDOR_POLICY`.
    provider_ignore: Optional[str] = None
    #: Refuse an endpoint that does not support every parameter the request carries,
    #: rather than letting it silently ignore them.
    #:
    #: The engine's entire anchoring contract rests on strict `json_schema` output, and
    #: `structured_outputs` support is a property of the ENDPOINT, not of the model:
    #: the two cheapest fp8 endpoints of the shipped flash id (StreamLake $0.157/1M,
    #: GMICloud $0.168) do not declare it. Without this, such an endpoint can be picked
    #: and will ignore the schema — which surfaces as a parse failure or, worse, as
    #: prose that parses into nothing, mid-arm.
    provider_require_parameters: bool = False
    #: The ONLY endpoints any seat may be answered on, comma-joined provider names,
    #: fallbacks off. `None` = the gateway picks.
    #:
    #: AN ALLOWLIST BECAUSE THE PROMISE IS ABOUT WHAT MUST NOT HAPPEN. `provider_ignore`
    #: above is the denylist and it cannot carry this: a name absent from it is admitted,
    #: so the day a vendor adds an endpoint the review lands on it and nothing says so.
    #: The same argument `provider_probe.py` makes for precisions — an allowlist of four
    #: 4-bit spellings rather than "not fp4" — one layer up.
    #:
    #: MEASURED, WHICH IS WHY IT IS HERE. `google/gemini-3.7-flash` and
    #: `google/gemini-3.8-flash` are served by two companies through this gateway:
    #: `Google` (Vertex) and `Google AI Studio`, and only the first answers under the
    #: no-retention policy. Unpinned, 16 of 264 lens calls on 2026-09-22 went to AI
    #: Studio — 6% of a customer's diff on the endpoint the privacy claim excludes, with
    #: nothing in the record objecting. Pinned, 264 of 264 went to `Google`.
    #:
    #: THE COST IS LATENCY. ONE DRAW EACH, SO A DIRECTION AND NOT A RESULT: the same 19
    #: PRs came back at 42s per review unpinned and 68s pinned, and the recorded 429s
    #: name the mechanism — a pinned pool cannot shed a rate limit onto the other
    #: company. Two draws of the unpinned arm differ by 26s themselves, so read the sign
    #: and the mechanism, not the 26s. That is the trade this field makes deliberately.
    #: 🔴 THE SHIPPED SEAT'S PIN DOES NOT LIVE HERE, AND THE ATTEMPT TO PUT IT HERE IS THE
    #: REASON THIS NOTE EXISTS. Setting this to `"Google"` as a default made every call to
    #: any OTHER id raise: the field is global, `_VENDOR_PIN` is per model, and the two
    #: intersect to nothing for `deepseek/...` pinned to `Baidu` (53 tests said so at
    #: once). A company allowlist is a property of ONE model's endpoint roster, so the
    #: seat's Vertex pin is a `_VENDOR_PIN` row and this field stays the deployment-level
    #: override it was added as.
    provider_only: Optional[str] = None
    # Shared between reasoning and the answer. The cap is a ceiling, not a reservation — raising it costs nothing unless
    # the tokens are generated, while leaving it low turns a long deliberation into a parse crash. The lens engine's
    # measurements that set it are in the history at `286e1e45`.
    max_tokens: int = 64000
    #: Sampler seed for the Gemini path. `None` ships, which is what every arm on disk
    #: ran and what makes an official run an uncontrolled draw.
    #:
    #: IT IS NOT A DETERMINISM SWITCH, measured 2026-08-23 before the field existed:
    #: over four lenses on one PR, three draws each, a pinned seed made ONE lens
    #: byte-identical and left the other three at two-of-three. Distinct outputs fell
    #: 12 -> 7. The mechanism is that the seed pins the SAMPLER and not the SERVER —
    #: batch composition moves the floating-point reduction order — which is why
    #: Gemini documents it as best-effort.
    #:
    #: `temperature` is deliberately absent. It was probed the same day and binds the
    #: wrong layer: on a thinking model it samples the OUTPUT tokens while the
    #: reasoning chain, which is what decides the finding, keeps sampling. Four draws
    #: at `temperature=0.0` returned three different findings. Anthropic refuses the
    #: parameter outright (400 on Sonnet 5 / Opus 4.7+), so a field here would be
    #: unusable on half the seats as well.
    #:
    #: `top_p` is absent for a stronger reason: setting it to 1.0 alongside a seed
    #: made the same probe LESS repeatable (one distinct output became two).
    seed: int | None = None
    # How published findings are packaged into COMMENTS. Until this existed the
    # answer was one comment per finding, which is a decision nobody had named.
    #
    # The benchmark counts `fp` per CANDIDATE, and only candidates matching NO golden,
    # so F1 = 2G/(G+N+gold) and a comment whose group contains one match costs no fp
    # for the members that miss. Measured on the frozen martian50_pro2 pool with REAL
    # judge verdicts, grouping the same 164 published findings per file:
    #
    #   shipped (one per finding)  G=73 N=93  164 comments (3.3/PR)  F1 0.4834
    #   comment_grouping="file"    G=72 N=48  105 comments (2.1/PR)  F1 0.5625
    #
    # precision 0.440 -> 0.600 at unchanged recall, on FEWER comments. Paired
    # PR-clustered bootstrap B=10000:
    # +0.0791, 95% CI [+0.0482, +0.1102], P(delta<=0) < 0.0001 — three times the
    # 0.026 MDE. Nothing in the engine moves; only the packaging.
    #
    # Retention was measured rather than assumed: a merged comment keeps 72 of the
    # 73 matches its members had (q = 0.9863), and the two render variants come back
    # digit-identical, so the loss is the merge itself and not how it is written.
    #
    # DEFAULT FLIPPED "none" -> "file" once the pre-registered second-judge gate
    # reported. It was held at "none" because the measured offset between our judge
    # and the board's lives entirely in the duplicate-match channel, and a merged
    # comment is exactly the bigger, vaguer target that channel rewards — so a
    # result that only held on our own judge was not worth shipping.
    #
    # The gate said the opposite of what was feared. On claude-opus-4-8, the
    # stricter instrument, a merged comment keeps EVERY match its members had
    # (q = 1.0000, 68/68, zero lost) and picks up one golden no member matched. Both
    # arms, both judges, PR-clustered paired bootstrap B=10000:
    #
    #   judge      arm             G   N   P      R      F1      dF1     95% CI
    #   sonnet-5   shipped         73  93  0.440  0.537  0.4834
    #   sonnet-5   grouping=file   72  48  0.600  0.529  0.5625  +0.0791 [+.048,+.110]
    #   opus-4-8   shipped         68  97  0.412  0.500  0.4518
    #   opus-4-8   grouping=file   69  51  0.575  0.507  0.5391  +0.0872 [+.060,+.117]
    #
    # The effect is LARGER on the stricter judge. p < 0.0001 on both.
    #
    # It also moves the product's own headline pair the right way, which is why this
    # is a default and not a benchmark flag: precision 0.440 -> 0.600, found defects
    # essentially unchanged (73 -> 72 on one judge, 68 -> 69 on the other), and
    # comments per PR 3.3 -> 2.1.
    #
    # "none" remains available and is still byte-identical to the old output, pinned
    # by a test, because every number this project published before today describes
    # it.
    #
    # Honest accounting, recorded where the switch is: of the 93 wrong claims in
    # the published set, 45 stop being COUNTED as errors under "file" because they
    # share a file with a right one. The reader still sees all 93. What genuinely
    # improves for the reader is the comment count, not the error count.
    #
    # ===================================================================
    # DEFAULT REVERTED "file" -> "none" (2026-08-05). EVERY NUMBER ABOVE IS
    # MEASURED WITH THE WRONG INSTRUMENT, AND THE BOARD PENALISES THIS SETTING.
    # ===================================================================
    #
    # Our judge scores the comments WE emit — one `fp` per emitted comment matching no
    # golden — so merging 164 comments into 105 made `N` fall 93 -> 48 and F1 rise.
    # The benchmark does not score what we emit. Its `step2_extract_comments.py`
    # concatenates every comment we posted on a PR into one blob and asks an LLM to
    # "Extract each separate issue as a standalone item", and it is those extracted
    # issues that are counted.
    #
    # Run end to end through the benchmark's own steps 2, 2.5 and 3 with its
    # verbatim prompts and its judge (validated by reproducing a published entry's
    # per-PR tp/fp on 10 of 10 PRs):
    #
    #   grouping   comments   candidates   split   G    N     F1       our judge said
    #   none            164          182   1.11x   72   103   0.4615   0.4818
    #   file            105          190   1.81x   71   114   0.4410   0.5412
    #
    #   paired PR-clustered bootstrap, B=10000: -0.0205
    #   CI [-0.0381, -0.0059]  P(<=0)=1.000  ESTABLISHED HARM
    #
    # Merging does not reduce the candidate count. It RAISES it: a longer comment
    # gives the extractor more to split, so 105 comments became MORE candidates
    # than 164 did, and one golden was lost as well. The board's own data shows the
    # same shape: one entry posted 49 comments and was split into 554, while two
    # others (282 comments and 50) both landed on exactly 237 candidates.
    #
    # "file" is KEPT as a setting, because the reader-facing case is untouched by
    # any of this: 2.1 comment boxes per PR instead of 3.3 is a real improvement in
    # how the review reads. But it is no longer the default, because the precision
    # figure that justified it (0.440 -> 0.600) is an artifact of counting `fp` per
    # emitted comment, and the board says the underlying claims are all still there.
    #
    # ===================================================================
    # DEFAULT FLIPPED BACK "none" -> "file" (2026-08-20), AND THE REASON IS NOT A NEW
    # MEASUREMENT OF THE BOARD — IT IS THAT THE BOARD IS NO LONGER THE CUSTOMER.
    # ===================================================================
    #
    # The 2026-08-05 reversal above is still correct on its own terms: run through the
    # benchmark's own steps 2, 2.5 and 3, merging RAISES the candidate count and costs
    # -0.0205 F1 [-0.0381, -0.0059]. That harm lands entirely on the leaderboard's
    # extractor. Two things changed:
    #
    #   * the product's primary surface is a hosted reviewer on `gemini-3.7-flash`, and a
    #     leaderboard extractor is not in that path at all;
    #   * first place on that board was measured and CLOSED — no installable selector
    #     exists (AUC 0.6188), a perfect one is still 8 goldens short, and ZERO noise does
    #     not take the top slot.
    #
    # AND GROUPING DOES NOT TOUCH ANY NUMBER THIS PROJECT PUBLISHES. It runs AFTER
    # publication (`compose.group_comments` packages `published` findings into comments),
    # so every F1, precision and recall figure on both rulers is computed over the same
    # findings either way. What changes is what a reader sees.
    #
    # REPLAYED ON THE SHIPPED ARM rather than inherited from the `martian50_pro2` pool the
    # numbers above come from — deterministic packaging over findings already on disk,
    # `narrow19`, 19 PRs, 54 goldens, $0:
    #
    #   grouping   comments   per PR   right   wrong   per-comment   goldens   recall
    #   none             68     3.58      42      26         0.618        32    0.593
    #   file             40     2.11      26      14         0.650        32    0.593
    #
    # RECALL IS IDENTICAL — 32 goldens covered either way, so merging loses nothing — and
    # the reader gets 2.11 comment boxes instead of 3.58 with 14 wrong ones instead of 26.
    # The per-comment gain is +0.032 here, NOT the +0.16 the older pool showed; the reason
    # to ship it is the count, not the ratio. `CLAUDE.md` requires that a tool not flood a
    # pull request, because a muted tool's recall is worth nothing.
    #
    # "none" REMAINS byte-identical to the old output and test-pinned, and every published
    # number describes it. An arm that wants the board's instrument sets it explicitly.
    comment_grouping: str = "file"  # none | file | file_lens | region:<n>
    # HOW EACH COMMENT IS WRITTEN, which grouping above does not decide: `blocks` is today's
    # claim-blank-line-scenario, `numbered` writes every member as one numbered paragraph with
    # its scenario attached (`compose.render_group`). Only the contract's text moves; the
    # findings, and so every number on either ruler of OUR judge, do not.
    #
    # WHAT IT IS FOR IS THE BOARD'S EXTRACTOR, which splits what reads as two issues: the
    # same 186 findings of the shipped Sonnet arm became 279 candidates as `blocks` and
    # 232 as `numbered`, and on the board's own steps 2, 2.5 and 3 (Opus 4.5) tp 85 -> 84,
    # fp 149 -> 122, core F2 49.08 -> 50.12. One paragraph without the numbers made 260,
    # and one comment per finding (`comment_grouping="none"`) 261 and 49.53, so the gain
    # is the pair, not either half. A fresh extraction of the unchanged `blocks` text made
    # 284, which is the extractor's own noise. NOT THE DEFAULT: a reader on GitHub never
    # sees this text (`comment/inline.py` renders findings itself). The board arm set it
    # until it was deleted on 2026-11-24.
    description_shape: str = "blocks"  # blocks | numbered
