# src/diffox/llm/router.py
"""Dispatch each call to the vendor that owns the requested model.

The engine has always taken ONE client for the whole review, which quietly assumed
one vendor. The measured architecture is not one vendor:

    HUNT    gemini-3.6-flash    same finding count as Sonnet effort=high, zero
                                unanchored findings, and with context caching the
                                stage costs $0.041 against $1.694
    dedup   gemini-3.6-flash    one call, collapses one defect worded many ways
    K1      gemini-3.6-flash    grounding is a context check, and this keeps the
                                cheap tier on a single client and a single cache
    K2      claude-opus-5       the stage that produces the discrimination. Cheap
                                models fail here in the most expensive direction:
                                on the AACR paired corpus they delete REAL findings
                                (Flash 53%, Haiku 45%) where Sonnet deletes 34%,
                                while catching bad comments no better. The AACR
                                figures are Sonnet's — this row read `claude-sonnet-5`
                                until 3e9601f moved `Config.verify_model` to Opus 5
                                as part of the `pro_disc50` stack

So a review needs both vendors in one pass, and until now it could not have them.
`RoutingClient` reads the model id on each call and forwards to the client that
serves it; a stage that names no model gets the default.

Routing on the ID rather than on a per-stage mapping is deliberate. Stages already
select their tier through `Config.finder_model` / `verify_model` / `mechanical_model`,
so the id is where the decision has always lived — a second, parallel notion of
"which stage runs where" would be one more thing to keep in sync.
"""
from __future__ import annotations

from typing import Optional

from diffox.config import Config


def _runs_tools(seat) -> bool:
    """Whether a seat holds the tool loop (`LLMClient.run_tools`, the Anthropic client's alone): the test behind the gate
    the look asks before its first call (`RoutingClient.can_run_tools`), where the call itself would fail only after the
    change line was paid for."""
    return callable(getattr(seat, "run_tools", None))


class RoutingClient:
    """LLMClient-shaped facade over one client per vendor.

    `clients` maps a prefix of the model id to a client. The longest matching prefix
    wins, so "claude-haiku" can be routed differently from "claude" if it ever needs
    to be.
    """

    def __init__(self, config: Config, clients: dict[str, object],
                 default: Optional[object] = None) -> None:
        if not clients:
            raise ValueError("RoutingClient needs at least one backing client")
        self.config = config
        self._clients = dict(clients)
        # An unroutable model must not silently fall through to whichever client
        # happens to be first: it would be sent to a vendor that does not have that
        # model, and the error would name the model rather than the routing.
        self._default = default
        self.routed: list[tuple[str, str]] = []   # (model, prefix) per call, for audit

    def _resolve(self, model: Optional[str]) -> str:
        """The model this call is FOR, whether or not the caller named one.

        An unnamed call means `config.finder_model` — that is already how routing
        reads it below, and the two must not disagree. They did: `_client_for`
        resolved the name to pick a client and then the wrappers forwarded the
        caller's `None`, leaving the chosen client to fall back to ITS OWN default.

        MEASURED 2026-08-13, `thinkfind2`: a `--flash --finder-model
        deepseek/deepseek-v4-pro-0813` arm routed every lens call to the plain
        OpenRouter client on the `deepseek/` prefix, which was constructed with the
        default flash id — 66 lens calls to `deepseek-v4-flash-0731` while k1 and k2,
        which DO name their model, went to `-0813`. 24 minutes and $0.66 to measure a
        configuration nobody asked for. The split arm hid this: its finder routes
        through an alias client whose own default IS the intended model, so the
        fallback happened to land on the right id.

        Resolving once, here, makes routing and dispatch read the same field.
        """
        return model or self.config.finder_model

    def _lookup(self, model: Optional[str]) -> tuple[object, str]:
        """(client, prefix) for a model, RECORDING NOTHING.

        Split out of `_client_for` so a capability question can be asked without
        writing a row into `routed`. That list is an audit of calls actually made,
        and answering "does this vendor share a cache prefix?" is not a call.
        Appending to it would put a route in the record for a request that never
        left the process.
        """
        name = self._resolve(model)
        best = ""
        for prefix in self._clients:
            if name.startswith(prefix) and len(prefix) > len(best):
                best = prefix
        if best:
            return self._clients[best], best
        if self._default is not None:
            return self._default, "*"
        raise ValueError(
            f"no client for model {name!r}; known prefixes: {sorted(self._clients)}"
        )

    def _client_for(self, model: Optional[str]):
        client, prefix = self._lookup(model)
        self.routed.append((self._resolve(model), prefix))
        return client

    @property
    def prefix_cache_is_shared(self) -> bool:
        """Delegated to the client that would serve the LENS stage.

        `hunt/ensemble.run_finder` (the lens engine's reader of this, deleted on 2026-11-24)
        called `complete_structured` naming no model, so the lens stage resolved through
        `_resolve(None)` to `config.finder_model`. This asks the SAME question of the SAME
        derivation — `CLAUDE.md`: a gate and
        the value it selects must search the same set. Keying it on any other field
        would let a config whose judge is Gemini and whose finder is Anthropic lose
        the warm-up the finder's vendor actually pays for.

        An unroutable finder model answers True rather than raising. The review is
        already doomed in that case and `_client_for` will say so with the model in
        the message on the first real call; a capability probe is the wrong place to
        surface it, and True is the status quo.
        """
        try:
            client, _ = self._lookup(None)
        except ValueError:
            return True
        return bool(getattr(client, "prefix_cache_is_shared", True))

    def complete_structured(self, *, system: str, user: str, schema: dict,
                            model: Optional[str] = None, effort: Optional[str] = None,
                            cache_prefix: Optional[str] = None,
                            cache_user: bool = False) -> dict:
        return self._client_for(model).complete_structured(
            system=system, user=user, schema=schema, model=self._resolve(model),
            effort=effort, cache_prefix=cache_prefix, cache_user=cache_user,
        )

    def run_tools(self, *, system: str, user: str, tools: list, final_tool: str, run_tool,
                  model: Optional[str] = None, effort: Optional[str] = None,
                  max_tool_calls: int = 8, max_tokens: Optional[int] = None, nudges: int = 0,
                  nudge: Optional[str] = None, text_answer: Optional[str] = None):
        """`LLMClient.run_tools` on the seat that serves `model`. A seat with no tool loop (every
        non-Anthropic client today) raises `AttributeError`, which the calling stage records.
        `nudges`, `nudge` and `text_answer` are passed ONLY WHEN ASKED FOR, so every caller that does not ask (the
        repository check, the look) sends the seat exactly the call it sent before the next one added them."""
        extra = {k: v for k, v in (("nudges", nudges), ("nudge", nudge), ("text_answer", text_answer)) if v}
        return self._client_for(model).run_tools(
            system=system, user=user, tools=tools, final_tool=final_tool, run_tool=run_tool,
            model=self._resolve(model), effort=effort, max_tool_calls=max_tool_calls,
            max_tokens=max_tokens, **extra,
        )

    def can_serve(self, model: Optional[str]) -> bool:
        """Whether any seat serves `model` — the lookup every call makes (`_client_for`), recording nothing in `routed`
        (a question is not a call). What a gate asks before the first call of a review that names a model only one stage
        sends to: unanswered, that model's first call would be the one to find no seat, after the calls before it were paid
        for."""
        try:
            self._lookup(model)
        except ValueError:
            return False
        return True

    def can_run_tools(self, model: Optional[str]) -> bool:
        """Whether the seat `run_tools` would send `model` to holds a tool loop — the same lookup, recording nothing in
        `routed`. A model no seat serves raises as `_lookup` does."""
        seat, _ = self._lookup(model)
        return _runs_tools(seat)

    def complete_text(self, *, system: str, user: str, model: Optional[str] = None,
                      effort: Optional[str] = None,
                      cache_prefix: Optional[str] = None,
                      cache_user: bool = False) -> str:
        return self._client_for(model).complete_text(
            system=system, user=user, model=self._resolve(model), effort=effort,
            cache_prefix=cache_prefix, cache_user=cache_user,
        )

    def dollars(self) -> Optional[float]:
        """What the whole review cost, across vendors.

        `None`, NOT 0.0, when a metered route cannot price ITSELF — as opposed to the
        NotImplementedError below, which fires when a route cannot meter AT ALL.
        `GeminiClient.dollars()` returns `None` when a cache entry never reported a
        token count, and summing `None` into a running total would raise a bare
        `TypeError` here, or worse, be caught somewhere and turned into a silent 0.0 —
        exactly the absent-key-as-value defect this file's docstring already argues
        against for the unmetered case. Propagating `None` keeps ONE convention for
        "this review's cost is not knowable" instead of two.

        Each client prices its own calls — Gemini has to subtract cached tokens
        before applying the cache rate, Anthropic bills cache writes at 1.25x — so
        summing here rather than re-deriving keeps each vendor's arithmetic where it
        is already correct.

        ONE CLIENT CAN HOLD SEVERAL PREFIXES, so the sum is over distinct clients,
        not over routes. OpenRouter is a gateway rather than a vendor — `deepseek/`
        and `x-ai/` both resolve to the SAME client object — and iterating
        `_clients.values()` billed it once per route.

        MEASURED 2026-08-13 under `hybrid`, on one pull request:
        `dollars_openrouter` $0.276 + `dollars_anthropic` $0.048 = $0.324, while
        this method returned $0.600 — exactly $0.276 twice. Every arm run after the
        `x-ai/` route was added reported an inflated bill, and the inflation grows
        with the share of the review that runs on the gateway, i.e. it is largest on
        precisely the cheap single-vendor arms whose whole point is being cheap.

        Identity, not equality: two clients of the same vendor with different
        settings (the reasoning-off alias seat) are separate objects with separate
        ledgers and must both be counted.

        AN UNMETERED CLIENT RAISES RATHER THAN CONTRIBUTING ZERO. The filter used to
        be `if hasattr(c, "dollars")`, which silently dropped any vendor that cannot
        price itself — and `diffox.llm.client.LLMClient`, the Anthropic client the
        PRODUCT builds, had no `dollars()` at all until 2026-10-01, so a `claude-` seat
        made every total come back missing a vendor while looking exactly like a correct
        one — the argument `verify/corridor.py::_answered` made about an empty result.

        IT PRICES ITSELF NOW, from a table in `src/` that was refused here for a year for
        a reason that still holds: this project reported Opus at THREE TIMES its real rate
        because a constant was wrong and nothing compared it to an invoice. The raise
        stays for a client written later; `tests/llm/test_router.py` pins that no client
        `cli.build_client` constructs today would trip it.
        """
        # `_default` IS A ROUTE AND MUST BE PRICED LIKE ONE. It was omitted from both
        # the capability check and the sum, which reopened the exact hole the raise
        # above exists to close: `_client_for` dispatches to it whenever no prefix
        # matches (recording the route as `"*"`), so an unmetered default contributed
        # nothing without raising, and a metered one had its spend dropped.
        #
        # Latent today, like the rest of this method: no production caller passes
        # `default=`. Latent is not the same as harmless, and the argument is the
        # method's own — a total missing a vendor looks exactly like a correct one.
        routes = self._routes()
        unmetered = sorted(
            prefix for prefix, client in routes.items()
            if not hasattr(client, "dollars")
        )
        if unmetered:
            raise NotImplementedError(
                "cannot price this review: the client(s) behind "
                f"{unmetered} do not meter their calls, so any total would be "
                "missing a vendor while looking complete. Build those seats with a "
                "client that has `dollars()` — every one `cli.build_client` constructs "
                "does — or do not ask for a total. (`*` is the fallback client passed "
                "as `default=`.)"
            )
        per_client = [c.dollars() for c in self._metered(routes)]
        if any(d is None for d in per_client):
            return None
        return sum(per_client)

    def _metered(self, routes: dict) -> list:
        """`_distinct(routes)`: the ONE enumeration `dollars()`, `tiers_used` and `usage_rows()` fan out over.

        Three hand-written enumerations of the routes is how `_default` fell out of the pricing path once. It also
        carried the judgment seat, which rode beside the routes, until that seat was deleted on 2026-11-23.
        """
        return self._distinct(routes)

    def _routes(self) -> dict:
        """Every prefix that can receive a call, INCLUDING the fallback as `"*"`.

        Shared by `dollars()` and `usage_rows()` rather than written twice. The
        duplication is what let `_default` fall out of the pricing path once already,
        and a second reader that enumerated routes by hand would be free to drift the
        same way — the defect this repository fixed four copies of on 2026-08-16.
        """
        routes = dict(self._clients)
        if self._default is not None:
            routes["*"] = self._default
        return routes

    @staticmethod
    def _distinct(routes: dict) -> list:
        """The route targets, deduplicated BY IDENTITY.

        One client answers for several prefixes — OpenRouter is a gateway, so
        `deepseek/` and `x-ai/` are the same object — and iterating `routes.values()`
        counted it once per route. Measured 2026-08-13: `dollars()` returned $0.600
        against a true $0.324, exactly $0.276 twice. Equality would not do either: two
        clients of the same vendor with different settings are separate ledgers.
        """
        return list({id(c): c for c in routes.values()}.values())

    @property
    def tiers_used(self) -> list[str]:
        """Which service tier answered each call, across vendors.

        🔴 THIS PROPERTY IS WHY `tiers_used` WAS EVER RECORDED, AND FOR ONE PR IT DID NOT
        EXIST. `harness/cli.usage_report` reads the attribute off the client it was handed,
        and that client is ALWAYS a `RoutingClient` — which had no such attribute and no
        `__getattr__`, so `getattr(llm, "tiers_used", None)` answered `None` on every run.
        Driven end to end, the backing `GeminiClient` held `['standard','standard','flex']`
        and the artifact recorded `tiers_used: null`. The commit that added the field said
        the record now says which tier answered; it never did.

        The distinction that made it worse: `null` is DOCUMENTED to mean "this vendor has
        no tier concept", so a flex→standard fallback and a tierless vendor collapsed to
        one value — and the hosted service writes that null into every review's
        `reviews.usage`.

        FANNED OUT OVER `_distinct(_routes())`, the same set `dollars()` and `usage_rows()`
        search. A gate and the value it selects must search the same set; three hand-written
        enumerations of the routes is how `_default` fell out of the pricing path once.

        A client with no tiers contributes nothing, which is `usage_rows()`'s convention
        rather than `dollars()`'s: a per-call listing has no failure mode a missing vendor
        can hide, so it is forgiving on purpose.
        """
        tiers: list[str] = []
        for client in self._metered(self._routes()):
            tiers.extend(getattr(client, "tiers_used", None) or [])
        return tiers

    def usage_rows(self) -> list[dict]:
        """Every per-call usage row, across vendors, for reporting a run's cost.

        SEPARATE FROM `dollars()` AND DELIBERATELY FORGIVING. That method refuses to
        answer when a vendor cannot price itself, because a total missing a vendor is
        indistinguishable from a correct one. A per-call listing has no such failure
        mode: a client with no `usage` contributes no rows, and the caller can see
        exactly which stages are represented. So this returns what it has instead of
        raising, and the CALLER decides whether the coverage is enough.

        NOT recorded in the audit manifest, and that is a hard constraint rather than a
        preference: the manifest is content-addressed, so anything that varies between
        two runs of the same input would break `content_hash` as a replay key. Cost is
        the most obviously run-varying fact there is — retries, tier fallbacks and cache
        hits all move it — so it travels on its own channel.
        """
        rows: list[dict] = []
        for client in self._metered(self._routes()):
            rows.extend(getattr(client, "usage", None) or [])
        return rows
