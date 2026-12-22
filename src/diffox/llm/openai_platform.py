"""OpenAI's own platform (api.openai.com), on a key OpenAI issued: the seat a `gpt-` model id routes to.

NOT THE GATEWAY. `openrouter.py` reaches OpenAI's models as `openai/...` through OpenRouter, on OpenRouter's key and
OpenRouter's bill. This client is for a key from platform.openai.com: an operator's `OPENAI_API_KEY`, or a key an account
brings of its own, and its calls are billed by OpenAI to whoever owns that key.

IT HOLDS A TOOL LOOP (`run_tools`), the one thing the look needs from a seat beyond a structured answer: the look reads the
repository through tools before it answers (`look.pipeline`), and until this client existed only Anthropic's
(`llm.client.LLMClient`) could. The method signatures and the ledger row are `LLMClient`'s, so `RoutingClient`, the look and
the usage report read this client's calls exactly as they read Anthropic's.

THE RESPONSES API (`POST /v1/responses`), stateless: `store` is `false`, so OpenAI keeps no copy of the conversation, and
every turn of the loop sends the whole transcript again — the request's own input, then each turn's output items exactly as
they came (reasoning items carry their `encrypted_content` back, which is how a reasoning model keeps its thread between
turns without the vendor storing it), then the tool results. Prompt caching is the vendor's own and automatic: a repeated
prefix is read from the cache and billed at the cache rate, which is why the growing transcript is cheap to resend.
"""
from __future__ import annotations

import json
import random
import time
from typing import Callable, NamedTuple, Optional

import httpx

from diffox.config import Config, Refused
from diffox.llm.call_stage import current_label, current_stage
from diffox.llm.client import KEY_NO_CREDIT, KEY_REFUSED, ToolRun, TruncatedResponse
from diffox.llm.envfile import require_key

#: The prefix `harness/cli.build_client` routes to this client: OpenAI's own ids (`gpt-6-luna`), never the gateway's
#: (`openai/gpt-6-luna`, `GATEWAY_VENDOR_PREFIXES`), so the two seats cannot answer for one id.
OPENAI_PREFIX = "gpt-"

#: What this client writes in a ledger row's `provider` column, and the name of the variable its key is read from.
OPENAI_PROVIDER = "openai"
OPENAI_KEY = "OPENAI_API_KEY"

RESPONSES_URL = "https://api.openai.com/v1/responses"

#: THE TIER EVERY REQUEST ASKS FOR, AND THE ONLY ONE THE TABLE PRICES. The API's own default is `auto`, which serves a request
#: on whatever tier the project is set to — flex at half the rate, fast at twice it — so a request that left it out could be
#: billed at a rate this table does not hold. A response that says it was served on another tier is left unpriced (`_row`).
SERVICE_TIER = "default"

#: How many times a request the vendor asked us to wait on (a rate limit, an overload, a 5xx) is sent again, the Anthropic
#: SDK's budget (`client.MAX_RETRIES`), so the two seats ride out the same weather.
MAX_RETRIES = 6

#: One request's ceiling. Not streamed, so nothing arrives until the answer is whole, and a long reasoning turn at xhigh takes
#: minutes; the gateway client's ceiling (`openrouter.OpenRouterClient`'s 600 s), for the same reason.
TIMEOUT_S = 600.0

#: The effort levels the vendor accepts on every model this client prices, sent as they are named (`Config.effort` uses the
#: same words). Anything else is refused before a request is made, rather than answered by the vendor with a 400.
EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max"})

#: What `think=False` sends: the least reasoning each model takes. Luna accepts `none`; Sol refuses it and Astra does not
#: list it, so they get `low`, their least.
_LEAST_REASONING = {"gpt-6-luna": "none"}


class OpenAIRate(NamedTuple):
    """One model's list prices, $ per million tokens, on the standard tier (`SERVICE_TIER`).

    FOUR RATES, AS ANTHROPIC'S: OpenAI bills a cache write (the default 30-minute one, which is the only one this client
    asks for) above the input rate and a cache read below it, and the ratio is not the same on every model (a read is 0.1x
    input on Luna and 0.05x on Sol and Astra)."""

    input: float
    cache_write: float
    cache_read: float
    output: float

    def cost(self, *, uncached: int, cache_write: int, cache_read: int, output: int) -> float:
        return (uncached * self.input + cache_write * self.cache_write
                + cache_read * self.cache_read + output * self.output) / 1e6


#: OpenAI's standard-tier prices, read 2026-12-18 from the vendor's pricing page and its `openai` endpoint row in OpenRouter's
#: per-endpoint listing, which agree. A price constant is held to its vendor by an audit, not by this comment.
PRICE_BY_MODEL: dict[str, OpenAIRate] = {
    "gpt-6-luna": OpenAIRate(0.10, 0.125, 0.01, 0.50),
    "gpt-6.2-sol": OpenAIRate(2.0, 2.5, 0.10, 10.0),
    "gpt-6.3-astra": OpenAIRate(8.0, 10.0, 0.40, 40.0),
}

#: A request whose prompt is longer than this many tokens pays the long rates below for ALL of its input and output.
LONG_PROMPT_TOKENS = 272_000
LONG_PROMPT_RATE: dict[str, OpenAIRate] = {
    "gpt-6-luna": OpenAIRate(0.20, 0.25, 0.02, 0.75),
    "gpt-6.2-sol": OpenAIRate(4.0, 5.0, 0.20, 15.0),
    "gpt-6.3-astra": OpenAIRate(16.0, 20.0, 0.80, 60.0),
}


def serves(model: Optional[str]) -> bool:
    """Whether this client serves `model`: an id this table prices. An id it cannot price is refused, never sent on trust —
    a call nobody can bill is a review billed at the floor."""
    return bool(model) and model in PRICE_BY_MODEL


def call_cost(model: str, *, uncached: int, cache_write: int, cache_read: int, output: int) -> Optional[float]:
    """One call's dollars, or `None` when `model` has no row. The long rates when the prompt is past `LONG_PROMPT_TOKENS`."""
    if model not in PRICE_BY_MODEL:
        return None
    prompt = uncached + cache_write + cache_read
    rate = LONG_PROMPT_RATE[model] if prompt > LONG_PROMPT_TOKENS and model in LONG_PROMPT_RATE else PRICE_BY_MODEL[model]
    return rate.cost(uncached=uncached, cache_write=cache_write, cache_read=cache_read, output=output)


class UnservedModel(Refused):
    """A `gpt-` id this client has no price for. Raised before any request is sent, and a `config.Refused`, so the command
    line answers it with the sentence and exit 2."""


#: The 429 codes that are the KEY'S ACCOUNT out of money or past a cap somebody set: waiting does not clear them, so they are
#: not retried, and a reader is told to add credit (`KEY_NO_CREDIT`). Every other 429 is a rate limit and is waited out.
_NO_CREDIT_CODES = frozenset({
    "credit_balance_exhausted", "insufficient_quota", "project_spend_limit_exceeded",
    "organization_spend_limit_exceeded", "api_key_spend_limit_exceeded", "organization_usage_limit_exceeded",
})

#: What a journal line may repeat of the vendor's `error.code`, `error.type` and `error.param`: the shape of an identifier.
_IDENT_MAX = 64


def _ident(value) -> Optional[str]:
    if not isinstance(value, str) or not value or len(value) > _IDENT_MAX:
        return None
    return value if all(c.isalnum() or c in "_.-" for c in value) else None


class OpenAIError(RuntimeError):
    """The vendor refused a request: its status, and the identifiers its body named.

    THE STATUS AND THE CODES, NEVER THE MESSAGE, in what `str()` says: the message is the vendor's text, which this codebase
    journals nowhere (`client._refusal`'s rule). It is kept as `vendor_message` for a person debugging a request by hand.

    `diffox_key_refusal` is `client.KEY_REFUSED` or `client.KEY_NO_CREDIT` when the vendor refused the KEY itself, else
    `None`: the one attribute `client.key_refusal` reads of an error that is not Anthropic's, so the command's exit code and
    the hosted worker's sentence come from one predicate whichever vendor refused."""

    def __init__(self, status_code: int, *, code: Optional[str], kind: Optional[str], param: Optional[str],
                 request_id: Optional[str], retry_after: Optional[float], vendor_message: Optional[str]) -> None:
        said = ", ".join(x for x in (f"HTTP {status_code}", code, kind, param and f"param {param}",
                                     request_id and f"request {request_id}") if x)
        super().__init__(f"OpenAI refused the request ({said})")
        self.status_code = status_code
        self.code, self.type, self.param, self.request_id = code, kind, param, request_id
        self.retry_after = retry_after
        self.vendor_message = vendor_message
        if status_code in (401, 403):
            self.diffox_key_refusal: Optional[str] = KEY_REFUSED
        elif status_code == 429 and (code in _NO_CREDIT_CODES or kind == "insufficient_quota"):
            self.diffox_key_refusal = KEY_NO_CREDIT
        else:
            self.diffox_key_refusal = None

    @property
    def retryable(self) -> bool:
        """A wait might clear it: a rate limit that is not the account's money, an overload, a server error."""
        if self.status_code == 429:
            return self.diffox_key_refusal is None
        return self.status_code in (408, 409) or self.status_code >= 500


def _error_of(response: httpx.Response) -> OpenAIError:
    try:
        body = response.json()
    except ValueError:
        body = None
    error = body.get("error") if isinstance(body, dict) else None
    error = error if isinstance(error, dict) else {}
    raw_wait = response.headers.get("retry-after")
    try:
        wait = float(raw_wait) if raw_wait is not None else None
    except ValueError:
        wait = None
    message = error.get("message")
    return OpenAIError(response.status_code, code=_ident(error.get("code")), kind=_ident(error.get("type")),
                       param=_ident(error.get("param")), request_id=_ident(response.headers.get("x-request-id")),
                       retry_after=wait, vendor_message=message if isinstance(message, str) else None)


#: The attribute a transport error raised AFTER the request was sent is marked with: the vendor may have generated and billed
#: it, so it is never sent again, and its row is unmeasured rather than free. `client.stream_opened` reads the same name.
_OPENED = "_diffox_stream_opened"


def strict_ready(schema) -> bool:
    """Whether `schema` meets the vendor's strict mode: every object closed (`additionalProperties: false`) and every one of
    its properties required, all the way down. A schema that is not is sent without `strict`, as the vendor would otherwise
    refuse the request."""
    if isinstance(schema, list):
        return all(strict_ready(s) for s in schema)
    if not isinstance(schema, dict):
        return True
    if schema.get("type") == "object" or "properties" in schema:
        props = schema.get("properties")
        if not isinstance(props, dict) or schema.get("additionalProperties") is not False:
            return False
        if set(schema.get("required") or []) != set(props):
            return False
        if not all(strict_ready(p) for p in props.values()):
            return False
    for key in ("items", "anyOf", "oneOf", "allOf", "$defs", "definitions"):
        if key in schema:
            inner = schema[key]
            if not strict_ready(list(inner.values()) if isinstance(inner, dict) and key in ("$defs", "definitions")
                                else inner):
                return False
    return True


def function_tool(tool: dict) -> dict:
    """One tool as the look declares it (`{name, description, input_schema, strict?}`, Anthropic's shape) in the Responses
    API's shape. `strict` is ALWAYS SENT: left out, the vendor makes a compatible schema strict on its own, and the reading
    tools were measured without it. A tool that asks for strict with a schema strict mode cannot hold is refused here."""
    strict = bool(tool.get("strict", False))
    if strict and not strict_ready(tool["input_schema"]):
        raise ValueError(f"tool {tool['name']!r} asks for strict mode, and its schema does not meet it")
    return {"type": "function", "name": tool["name"], "description": tool.get("description"),
            "parameters": tool["input_schema"], "strict": strict}


def _output_text(response: dict) -> str:
    return "".join(part.get("text") or "" for item in response.get("output") or [] if item.get("type") == "message"
                   for part in item.get("content") or [] if part.get("type") == "output_text")


def _stop(response: dict) -> Optional[str]:
    """Why the turn ended, in the words `LLMClient.run_tools` returns (`ToolRun.stop`), which its callers compare: `max_tokens`
    for a turn the output budget cut, `tool_use` for one that asked for a tool, `end_turn` for one that finished. Any other
    way a response stops comes back as the vendor's own word (`content_filter`, `failed`, …)."""
    status = response.get("status")
    if status == "incomplete":
        reason = (response.get("incomplete_details") or {}).get("reason")
        return "max_tokens" if reason == "max_output_tokens" else (reason or "incomplete")
    if status != "completed":
        return status
    if any(item.get("type") == "function_call" for item in response.get("output") or []):
        return "tool_use"
    return "end_turn"


def _billed_parts(usage) -> Optional[tuple[int, int, int, int]]:
    """(uncached, cache write, cache read, output) as the vendor reported them, or `None` — UNMEASURED, never zero — when it
    did not report all of them. `input_tokens` is the whole prompt and the cache counts are parts of it; a report where
    they add up past the whole is not that, and is unmeasured too rather than a negative count."""
    if not isinstance(usage, dict) or "input_tokens" not in usage or "output_tokens" not in usage:
        return None
    details = usage["input_tokens_details"] if "input_tokens_details" in usage else None
    if not isinstance(details, dict) or "cached_tokens" not in details or "cache_write_tokens" not in details:
        return None
    total, output = usage["input_tokens"], usage["output_tokens"]
    read, write = details["cached_tokens"], details["cache_write_tokens"]
    if not all(isinstance(n, int) and n >= 0 for n in (total, output, read, write)) or read + write > total:
        return None
    return total - read - write, write, read, output


def _reasoning_tokens(usage) -> Optional[int]:
    details = usage.get("output_tokens_details") if isinstance(usage, dict) else None
    count = details.get("reasoning_tokens") if isinstance(details, dict) else None
    return count if isinstance(count, int) else None


class OpenAIClient:
    """`LLMClient`'s interface on OpenAI's own platform: `complete_structured`, `complete_text`, `run_tools`, `usage`,
    `dollars()`. ONE KEY, no backup: a key handed in is somebody's own, and the environment's is the operator's."""

    #: Prefix caching is the vendor's own and serves any request that shares the prefix (`LLMClient`'s answer).
    prefix_cache_is_shared = True

    def __init__(self, config: Config, *, api_key: Optional[str] = None, retries: int = MAX_RETRIES,
                 timeout: float = TIMEOUT_S, transport: Optional[httpx.BaseTransport] = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        # A MODEL IT CANNOT PRICE IS REFUSED BEFORE ANY REQUEST (`_body`), and earlier still, before the review starts, by
        # `harness/cli.build_client`, over the settings it builds this seat for: one set for the seat and the refusal.
        self.config = config
        self._api_key = api_key or require_key(OPENAI_KEY, setting="finder_model", provider="OpenAI platform")
        self.retries, self._timeout, self._transport, self._sleep = retries, timeout, transport, sleep
        #: One row per request, `LLMClient._row`'s columns. PUBLIC, as on every client: `RoutingClient` reads it.
        self.usage: list[dict] = []

    # ---- one request ---------------------------------------------------------------------------------------------------

    def _body(self, *, system: str, user: str, model: Optional[str], effort: Optional[str],
              cache_prefix: Optional[str], think: bool, max_tokens: Optional[int]) -> dict:
        model = model or self.config.finder_model
        if not serves(model):
            raise UnservedModel(f"{model!r}: OpenAI's own platform client has no price for it; "
                                f"it serves {', '.join(sorted(PRICE_BY_MODEL))}")
        if think:
            level = effort or self.config.effort
            if level not in EFFORTS:
                raise ValueError(f"effort {level!r} is not one OpenAI accepts; it is one of {', '.join(sorted(EFFORTS))}")
        else:
            level = _LEAST_REASONING.get(model, "low")
        return {
            "model": model,
            # The cached prefix first, as Anthropic's client puts it first in the system turn: the vendor caches by prefix.
            "instructions": system if cache_prefix is None else f"{cache_prefix}\n\n{system}",
            "input": [{"role": "user", "content": user}],
            "max_output_tokens": max_tokens or getattr(self.config, "max_tokens", 32000),
            "reasoning": {"effort": level},
            # ASKED FOR BY NAME. The reasoning items a stateless turn sends back are only worth sending with their
            # encrypted content; the vendor documents it as returned by default under `store: false`, and an explicit
            # `include` is accepted either way, so the loop does not rest on which of the two a model's API version does.
            "include": ["reasoning.encrypted_content"],
            "store": False,
            "service_tier": SERVICE_TIER,
        }

    def _create(self, body: dict) -> dict:
        """One request, sent again on a wait the vendor asked for, and ONE ROW whatever happened (`_row`)."""
        started, started_at, slept = time.monotonic(), time.time(), 0.0
        attempt = 0
        while True:
            opened = False
            try:
                with httpx.Client(timeout=httpx.Timeout(self._timeout, connect=10.0), transport=self._transport) as http:
                    try:
                        response = http.post(RESPONSES_URL, json=body,
                                             headers={"Authorization": f"Bearer {self._api_key}"})
                    except (httpx.ConnectError, httpx.ConnectTimeout):
                        raise  # never reached the vendor: sent again below
                    except httpx.TransportError:
                        # SENT, AND LOST AFTER: the vendor may have generated it and billed it. Never sent again.
                        opened = True
                        raise
                if response.status_code == 200:
                    # ANSWERED: whatever happens to the body now, the vendor generated it and billed it.
                    opened = True
                    answer = response.json()
                    self.usage.append(self._row(body, started, started_at, response=answer, attempt=attempt, slept=slept))
                    return answer
                error = _error_of(response)
                if not error.retryable or attempt >= self.retries:
                    raise error
                wait = error.retry_after if error.retry_after is not None else _backoff(attempt)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                if attempt >= self.retries:
                    self.usage.append(self._row(body, started, started_at, attempt=attempt, slept=slept,
                                                outcome="error", reason=type(exc).__name__, opened=False))
                    raise
                wait = _backoff(attempt)
            except Exception as exc:
                self.usage.append(self._row(body, started, started_at, attempt=attempt, slept=slept, outcome="error",
                                            reason=type(exc).__name__, opened=opened))
                if opened:
                    try:
                        setattr(exc, _OPENED, True)
                    except AttributeError:
                        pass
                raise
            self._sleep(wait)
            slept += wait
            attempt += 1

    def _row(self, body: dict, started: float, started_at: float, *, response: Optional[dict] = None,
             attempt: int, slept: float, outcome: str = "ok", reason: Optional[str] = None,
             opened: bool = True) -> dict:
        """One ledger row, in `LLMClient._row`'s column set. A request refused before anything was generated cost a known
        zero; one lost after it was sent, or answered without a full usage report, or SERVED ON ANOTHER TIER than the one
        the table prices (`SERVICE_TIER`), is unmeasured (`None`), never free and never guessed."""
        model = body.get("model")
        if response is None and not opened:
            parts: Optional[tuple] = (0, 0, 0, 0)
            cost: Optional[float] = 0.0
        else:
            usage = (response or {}).get("usage")
            parts = None if response is None else _billed_parts(usage)
            tier = (response or {}).get("service_tier")
            cost = None if parts is None or tier != SERVICE_TIER else call_cost(
                model, uncached=parts[0], cache_write=parts[1], cache_read=parts[2], output=parts[3])
        uncached, cache_write, cache_read, output = parts or (None, None, None, None)
        finish = None if response is None else _stop(response)
        return {
            "model": model,
            "provider": OPENAI_PROVIDER,
            "key_name": OPENAI_KEY,
            "served": (response or {}).get("model"),
            "input": None if parts is None else uncached + cache_write + cache_read,
            "output": output,
            "thoughts": None if response is None else _reasoning_tokens(response.get("usage")),
            "cached": cache_read,
            "uncached_input": uncached,
            "cache_write": cache_write,
            "cache_read": cache_read,
            "finish": finish,
            "stop_reason": finish,
            "blocks": [item.get("type") for item in (response or {}).get("output") or []],
            "max_tokens": body.get("max_output_tokens"),
            "effort": (body.get("reasoning") or {}).get("effort"),
            "stage": current_stage(),
            "label": current_label(),
            "cost_source": "table" if cost is not None else "missing",
            "cost": cost,
            "seconds": round(time.monotonic() - started, 3),
            "started_at": started_at,
            "attempt": attempt,
            "slept": round(slept, 3),
            "outcome": outcome,
            "reason": reason,
        }

    def dollars(self) -> Optional[float]:
        """What this client's calls cost, or `None` when any could not be priced (`LLMClient.dollars`'s rule)."""
        costs = [row["cost"] for row in self.usage]
        if any(cost is None for cost in costs):
            return None
        return float(sum(costs))

    # ---- the three calls -----------------------------------------------------------------------------------------------

    def complete_structured(self, *, system: str, user: str, schema: dict, model: Optional[str] = None,
                            effort: Optional[str] = None, cache_prefix: Optional[str] = None, cache_user: bool = False,
                            think: bool = True, max_tokens: Optional[int] = None) -> dict:
        """One answer in `schema`, strict when the schema meets strict mode (`strict_ready`). `cache_user` is accepted for
        `LLMClient`'s signature and changes nothing: the vendor caches every prefix on its own."""
        body = self._body(system=system, user=user, model=model, effort=effort, cache_prefix=cache_prefix, think=think,
                          max_tokens=max_tokens)
        body["text"] = {"format": {"type": "json_schema", "name": "answer", "schema": schema,
                                   "strict": strict_ready(schema)}}
        response = self._create(body)
        text = _output_text(response)
        try:
            return json.loads(text)
        except ValueError as exc:
            if _stop(response) == "max_tokens":
                raise TruncatedResponse(f"answer cut off at max_output_tokens={body['max_output_tokens']} "
                                        f"({len(text)} chars of JSON emitted)") from exc
            raise

    def complete_text(self, *, system: str, user: str, model: Optional[str] = None, effort: Optional[str] = None,
                      cache_prefix: Optional[str] = None, cache_user: bool = False, think: bool = True,
                      max_tokens: Optional[int] = None) -> str:
        """One plain-text answer; `TruncatedResponse` when the budget ran out before any text."""
        body = self._body(system=system, user=user, model=model, effort=effort, cache_prefix=cache_prefix, think=think,
                          max_tokens=max_tokens)
        response = self._create(body)
        text = _output_text(response)
        if not text:
            raise TruncatedResponse(f"response carried no text (stop {_stop(response)!r}) — the output budget was spent "
                                    f"before the answer began")
        return text

    def run_tools(self, *, system: str, user: str, tools: list, final_tool: str,
                  run_tool: "Callable[[str, dict], str]", model: Optional[str] = None, effort: Optional[str] = None,
                  max_tool_calls: int = 8, max_tokens: Optional[int] = None, nudges: int = 0,
                  nudge: Optional[str] = None, text_answer: Optional[str] = None) -> ToolRun:
        """`LLMClient.run_tools` on this vendor: the same loop, the same budget, the same nudge and the same `ToolRun`.

        The transcript is the request's `input`, grown in place: each turn's output items are appended exactly as they came
        (reasoning items with their encrypted content, the function calls), then one `function_call_output` per call. A
        function call whose arguments are not JSON is answered as a bad input, as `LLMClient` answers a tool's
        `ValueError`, and the model asks again."""
        body = self._body(system=system, user=user, model=model, effort=effort, cache_prefix=None, think=True,
                          max_tokens=None)
        if max_tokens is not None:
            body["max_output_tokens"] = min(body["max_output_tokens"], max_tokens)
        body["tools"] = [function_tool(t) for t in tools]
        body["tool_choice"] = "auto"
        transcript = body["input"]
        seen: list = []
        calls = 0
        for _turn in range(max_tool_calls + 3):
            response = self._create(body)
            stop = _stop(response)
            output = list(response.get("output") or [])
            transcript.extend(output)
            if stop == "max_tokens":
                return ToolRun(None, seen, calls, stop)
            uses = [item for item in output if item.get("type") == "function_call"]
            for item in uses:
                if item.get("name") == final_tool:
                    try:
                        verdict = json.loads(item.get("arguments") or "")
                    except ValueError:
                        verdict = None
                    if isinstance(verdict, dict):
                        return ToolRun(verdict, seen, calls, stop)
            if not uses:
                if text_answer is not None:
                    text = _output_text(response).strip()
                    if text:
                        return ToolRun({text_answer: text}, seen, calls, stop)
                if nudges <= 0:
                    return ToolRun(None, seen, calls, stop)
                nudges -= 1
                transcript.append({"role": "user", "content": nudge or (
                    f"(no tool was called — call {final_tool} now with every "
                    "problem you have verified, or with an empty list)")})
                continue
            for item in uses:
                calls += 1
                try:
                    args = json.loads(item.get("arguments") or "{}")
                except ValueError as exc:
                    args, out = {}, f"(bad tool input: arguments are not JSON: {exc})"
                else:
                    args = args if isinstance(args, dict) else {}
                    if calls > max_tool_calls:
                        out = f"(tool budget of {max_tool_calls} calls spent — call {final_tool} now)"
                    elif item.get("name") == final_tool:
                        out = f"(bad tool input: {final_tool} needs an object of the declared shape)"
                    else:
                        try:
                            out = run_tool(item.get("name"), args)
                        except (ValueError, TypeError, KeyError) as exc:
                            out = f"(bad tool input: {type(exc).__name__}: {exc})"
                seen.append({"tool": item.get("name"), "input": args, "output": out})
                transcript.append({"type": "function_call_output", "call_id": item.get("call_id"), "output": out})
        return ToolRun(None, seen, calls, "turn_limit")


def _backoff(attempt: int) -> float:
    """The Anthropic SDK's schedule (0.5, 1, 2, 4, 8, 8 s, less up to a quarter of jitter), for a wait the vendor did not name."""
    base = min(0.5 * (2 ** attempt), 8.0)
    return base * (1 - 0.25 * random.random())
