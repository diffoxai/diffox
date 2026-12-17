# src/diffox/llm/call_stage.py
"""Which stage made a call: per thread, although the client is shared.

WHY A CONTEXT VARIABLE AND NOT A FIELD ON THE CLIENT. One client object serves
every thread that calls it at once, and this repository has paid for per-call
state on a shared object before: `_call_and_read` took its retry decision from
`self.usage[-1]`, so the decision was often ANOTHER call's. A context variable is
the one safe place to write per-call state on a shared object.

A NEW THREAD STARTS WITH AN EMPTY CONTEXT. A stage the caller opened is invisible
to a thread it starts, unless that thread runs inside a copy of the caller's
context, which is what `fanout` does for its workers. Anywhere else the stage is
opened INSIDE the worker that does the work, not around it.

THE STAGES THE ENGINE OPENS. A stage is the argument of `decorate(...)` or
`stage(...)` where it is opened, so the source is the list. This table is held to
it by `test_the_docstring_lists_every_stage_the_engine_opens`
(`tests/llm/test_call_stage.py`), which reads every stage the engine's modules
open and fails on one the table does not name, or on a name the source no
longer opens:

    intent     `understand/intent.py:infer_intent`       one call per review
    look       `look/pipeline.py:run_look`               one tool loop per review:
               one row per request, the turns capped by `LLMClient.run_tools`
               at `look.tree.BUDGET_CALLS` + 3; label `look`

The hosted service is not the engine, and opens stages of its own around the
calls it makes after a review (its titles, summaries, suggestions and
translations among them).

Stored usage rows also carry the stages of engines since deleted, and keep
those words:

    lens, dedup, corridor, k1, k2, k3, reanchor
               the lens engine's stages, until 2026-11-24
    lite, ultra-lean-first, ultra-lean-second
               the single reads of the lite and ultra-lean pipelines, until
               2026-11-23
    judge      the judge seat's three stages, until 2026-11-23 (one root per
               finding, the severity ceiling, the lens router); the label says
               which one asked: `dedup`, `severity_ceiling`, `lens_router`

`"unknown"` MEANS THAT NOTHING AROUND THE CALL OPENED A STAGE, whoever made it.
Whether that is a hole depends on the caller: a script that opens no stage
writes it legitimately, and a call on a path that does open one, a review's or
the hosted service's, writing `unknown` is a missing wrapper.
"""
from __future__ import annotations

import contextlib
import contextvars
import functools
from typing import Callable, Iterator, Optional, TypeVar

_STAGE: contextvars.ContextVar[str] = contextvars.ContextVar(
    "diffox_call_stage", default="unknown")

#: WHICH INSTANCE: beside `_STAGE`, not inside it.
#:
#: WHY A SEPARATE VARIABLE. Setting the stage to `"lens:Convention"` would have
#: been one line, and it would have broken every reader of the stored rows, which
#: filter on the stage's word (`stage == "lens"`). The stage names a PLACE in the
#: pipeline and the label names the INSTANCE at that place; joining the two in one
#: field turns the column that exists to tell them apart into a string to parse.
#:
#: WHY IT WAS NEEDED. A review of the lens engine wrote 12 to 14 lens calls whose
#: rows could not be told apart, so which lens spent the thinking tokens (91.7% of
#: the bill) could not be read off any stored run: the record that named the lens
#: carried no cost, and the record that carried the cost named no lens.
#:
#: `None` IS THE DEFAULT, NOT `""`. Rows written before the label existed carry no
#: such column, and a measurement that was not taken is recorded as `None`, never
#: as `0` or `""`. Otherwise "a call with no label" and "a call whose label is
#: empty" would read as the same thing.
_LABEL: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "diffox_call_label", default=None)


def current_stage() -> str:
    return _STAGE.get()


def current_label() -> Optional[str]:
    """The name of the instance within the stage, or `None` when there is none."""
    return _LABEL.get()


@contextlib.contextmanager
def label(name: Optional[str]) -> Iterator[None]:
    """Writes the label `name` on the calls made in this block.

    A manager SEPARATE from `stage`, because the two have different scopes: a stage
    is the whole wrapped function, and a label is a function of one of that
    function's arguments. A helper that joined both in one `with` would turn
    `decorate`'s fixed-name contract into one callable per instance.
    """
    token = _LABEL.set(name)
    try:
        yield
    finally:
        _LABEL.reset(token)


@contextlib.contextmanager
def stage(name: str) -> Iterator[None]:
    token = _STAGE.set(name)
    try:
        yield
    finally:
        _STAGE.reset(token)


_F = TypeVar("_F", bound=Callable)


def decorate(name: str) -> Callable[[_F], _F]:
    """Wraps the WHOLE function in a stage.

    Use this rather than a `with` at the call site: wrapping the definition covers
    every call site, a later one included, and a call site left unwrapped silently
    writes mislabelled rows. Which stages the engine opens, and what `unknown`
    means, is in the module docstring.

    FOR PLAIN FUNCTIONS. In a generator or a coroutine the body runs AFTER the
    decorator's `with` block has exited, so this silently does nothing. Every
    function wrapped with it is a plain function.
    """
    def wrap(fn: _F) -> _F:
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            with stage(name):
                return fn(*args, **kwargs)
        return inner  # type: ignore[return-value]
    return wrap
