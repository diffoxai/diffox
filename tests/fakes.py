from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional, Callable

# Type-only. `FakeLLMClient.__init__` annotates `config: Optional["Config"]` and
# nothing here ever calls a method on it — the fake stores the value and never
# consults it — so importing `diffox.config` at runtime would make the test
# double depend on the package it is meant to stand in for. Under
# `from __future__ import annotations` the annotation is a string either way; the
# guard is what makes the name resolvable to a type checker (and to
# `typing.get_type_hints`) instead of an undefined reference.
if TYPE_CHECKING:  # pragma: no cover
    from diffox.config import Config


@dataclass
class RecordedCall:
    method: str  # "complete_structured" | "complete_text"
    system: str
    user: str
    model: Optional[str]
    effort: Optional[str]
    cache_prefix: Optional[str]
    schema: Optional[dict] = None
    cache_user: bool = False


class FakeLLMClient:
    """Drop-in test double for LLMClient. Never touches the network.

    ONE authoritative fake supporting every call convention used across the
    plan's tests — the single source of truth. A `complete_structured` /
    `complete_text` return is resolved in this precedence order:

    1. `handler(method, kwargs)` if a handler was given — routes on the full
       kwargs dict (e.g. `kwargs["schema"]`); best for end-to-end tests where
       the number/order of calls is variable (Task 18).
    2. A callable `structured` / `text` — called as `fn(**kwargs)` and its
       return used verbatim (Task 12's `responder(**_)`).
    3. A FIFO queue — seeded by the `structured` / `structured_responses` /
       `text` list constructor args AND/OR by `queue_structured(...)` /
       `queue_text(...)`; each call pops the next value (Tasks 2, 9, 14–16,
       20, 21). NOT ORDER-SAFE ACROSS K2's SEATS: `k2_adversarial` runs seat 0
       alone and seats 1..N-1 on a thread pool, so which seat pops which entry
       is arrival order — a flat `structured=[...]` whose entries DIFFER across
       seats 1..N-1 is nondeterministic. Fine when only the tally matters (the
       panel counts refutations); use `handler=` when a specific seat must get
       a specific verdict.
    4. A single dict/str `structured` / `text` — returned (copied) on every
       call.
    Otherwise raises AssertionError.

    `config` is accepted (positionally or by keyword) and stored but never
    consulted — some tests pass `Config()`, others omit it. Every call appends
    a `RecordedCall` to `.calls` (carries system/user/model/effort/
    cache_prefix/schema) for assertions such as shared-prefix verification.
    """

    def __init__(
        self,
        config: Optional["Config"] = None,
        *,
        structured=None,          # list[dict] | dict | Callable[..., dict] | None
        structured_responses=None,  # alias for `structured` (list form)
        text=None,                # list[str] | str | Callable[..., str] | None
        handler: Optional[Callable[[str, dict], object]] = None,
    ) -> None:
        self.config = config
        self.calls: list[RecordedCall] = []
        self._handler = handler
        # structured
        self._structured_fn: Optional[Callable[..., dict]] = None
        self._structured_single: Optional[dict] = None
        self._structured_q: deque = deque()
        src = structured if structured is not None else structured_responses
        if callable(src):
            self._structured_fn = src
        elif isinstance(src, dict):
            self._structured_single = src
        elif isinstance(src, (list, tuple)):
            self._structured_q.extend(src)
        # text
        self._text_fn: Optional[Callable[..., str]] = None
        self._text_single: Optional[str] = None
        self._text_q: deque = deque()
        if callable(text):
            self._text_fn = text
        elif isinstance(text, str):
            self._text_single = text
        elif isinstance(text, (list, tuple)):
            self._text_q.extend(text)

    def queue_structured(self, response: dict) -> None:
        self._structured_q.append(response)

    def queue_text(self, response: str) -> None:
        self._text_q.append(response)

    def complete_structured(
        self,
        *,
        system: str,
        user: str,
        schema: dict,
        model: Optional[str] = None,
        effort: Optional[str] = None,
        cache_prefix: Optional[str] = None,
        cache_user: bool = False,
    ) -> dict:
        kwargs = dict(
            system=system, user=user, schema=schema,
            model=model, effort=effort, cache_prefix=cache_prefix,
        )
        self.calls.append(
            RecordedCall(
                "complete_structured", system, user, model, effort, cache_prefix, schema,
                cache_user,
            )
        )
        if self._handler is not None:
            return self._handler("complete_structured", kwargs)
        if self._structured_fn is not None:
            return self._structured_fn(**kwargs)
        if self._structured_q:
            return self._structured_q.popleft()
        if self._structured_single is not None:
            return dict(self._structured_single)
        raise AssertionError(
            "FakeLLMClient.complete_structured: no queued response "
            "(pass structured=/structured_responses=/handler= or call queue_structured(...))"
        )

    def complete_text(
        self,
        *,
        system: str,
        user: str,
        model: Optional[str] = None,
        effort: Optional[str] = None,
        cache_prefix: Optional[str] = None,
        cache_user: bool = False,
    ) -> str:
        kwargs = dict(
            system=system, user=user,
            model=model, effort=effort, cache_prefix=cache_prefix,
        )
        self.calls.append(
            RecordedCall("complete_text", system, user, model, effort, cache_prefix,
                         None, cache_user)
        )
        if self._handler is not None:
            return self._handler("complete_text", kwargs)
        if self._text_fn is not None:
            return self._text_fn(**kwargs)
        if self._text_q:
            return self._text_q.popleft()
        if self._text_single is not None:
            return self._text_single
        raise AssertionError(
            "FakeLLMClient.complete_text: no queued response "
            "(pass text=/handler= or call queue_text(...))"
        )
