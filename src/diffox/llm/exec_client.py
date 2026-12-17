# src/diffox/llm/exec_client.py
"""Run the engine's completions on an installed coding agent instead of on an API key.

## Why

The engine does not have to call AI models directly: it can drive an external agent
harness — Codex CLI, Claude Code, an ACPX-compatible agent — and inherit that agent's
authentication, configuration and repository context, so usage counts against the
operator's existing subscription rather than an API key.

For this project the consequence is a cost line, not a convenience. The shipped Pro
arm bills roughly $2.00/PR of API spend, most of it the verification corridor, and
that number is what puts the Pro tier under pressure. A review delegated to the
operator's own agent bills none of it here.

The seam already exists: `RoutingClient` fans out to per-vendor clients behind exactly
two methods, so delegation is one more implementation of that pair and the engine
above it is untouched.

## THE MEASUREMENT WARNING, WHICH IS NOT A FOOTNOTE

A delegated review runs on whatever model the operator's agent is configured with, at
whatever reasoning effort, with whatever system prompt that harness injects. **No score
in this repository describes that configuration.** Delegation is a cost mechanism and a
distribution mechanism; it is not a measured arm and must never be reported as one.

## Every failure raises. None returns an empty result.

A delegating client that answers `{}` when the agent dies produces a review with no
findings, and a review with no findings is byte-identical to a clean pull request.
That is the failure mode `harness/contract.py` refuses for a missing diff ("never a
silent empty list, which would masquerade as a legitimate 0.0 F1") and the one
`ReviewOutput.lens_failures` was added to surface after 37 of 488 recorded runs
finished with a dead lens and a well-formed document. Refusing agents, apologies,
timeouts, missing binaries and JSON arrays all raise here for that reason.
"""
from __future__ import annotations

import json
import subprocess
from typing import Optional, Sequence

from diffox.config import Config

#: Long enough for an agent that is actually thinking, short enough that a hung
#: socket does not hold a 50-PR sweep. The eval runners already impose their own
#: per-PR wall clock on top of this.
DEFAULT_TIMEOUT = 900


class DelegationError(RuntimeError):
    """The delegated agent did not return a usable answer.

    Deliberately not a subclass of anything the engine already swallows: a lens that
    catches this reports a lens failure, which is the visible outcome. What must not
    happen is a caller reading a delegation failure as "no findings".
    """


class ExecClient:
    """An `LLMClient`-shaped facade over a subprocess.

    The contract with the agent is one JSON object in on stdin, one answer out on
    stdout. `schema` is passed through rather than enforced here — the engine's
    parsers were written against constrained generation, and an agent that cannot see
    the schema cannot honour it.
    """

    def __init__(
        self,
        config: Config,
        command: Sequence[str],
        *,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> None:
        self.config = config
        self.command = list(command)
        self.timeout = timeout

    # -- the two methods RoutingClient calls ------------------------------------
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
        # Accepted and ignored: this vendor takes no `cache_control`
        # breakpoint. Every client here is strict-keyword with no **kwargs, so a
        # signature that omits this raises TypeError the moment a K2 seat runs on
        # a non-Anthropic verify model — an arm this repo has actually measured.
        text = self._run({
            "system": system,
            "user": user,
            # THE PR TRAVELS IN HERE, and until 2026-08-09 this dict dropped it.
            # `ensemble.run_finder` (the lens engine's, deleted on 2026-11-24) put
            # `pack.rendered_prefix` — "the part that grows with the PR", i.e. the diff
            # and its file context — plus the rule docs in `cache_prefix`, and sent only "apply your review lens to the
            # change described in the shared context above" as `user`. Accepting the
            # parameter and omitting it from the request asked every delegated lens
            # to review a change it was never shown. That much is certain from the
            # code: every delegated run before 2026-08-09 went out with no diff in
            # it. What those lenses then RETURNED was never measured — INFERRED, NOT
            # OBSERVED: an agent handed no diff answers with an empty finding list,
            # which is byte-identical to a clean pull request. The one symptom that
            # is on record is the opposite shape, and it is in `agent_adapter`'s
            # 2026-08-07 block: a lens narrating files that were never in its
            # prompt. See this module's docstring.
            "cache_prefix": cache_prefix,
            "schema": schema,
            "model": model,
            "effort": effort,
        })
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            raise DelegationError(
                f"delegated agent did not return JSON: {_head(text)!r}"
            ) from exc
        if not isinstance(parsed, dict):
            # Every caller of this method does `.get(...)`. A list parses and then
            # fails somewhere far from here, where the cause is unrecoverable.
            raise DelegationError(
                f"delegated agent returned {type(parsed).__name__}, expected an "
                f"object: {_head(text)!r}"
            )
        return parsed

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
        # Accepted and ignored: this vendor takes no `cache_control`
        # breakpoint. Every client here is strict-keyword with no **kwargs, so a
        # signature that omits this raises TypeError the moment a K2 seat runs on
        # a non-Anthropic verify model — an arm this repo has actually measured.
        return self._run({
            "system": system,
            "user": user,
            # Same drop, same fix as in `complete_structured`. This is the summary
            # path, where the loss is quieter: a summary of a diff the agent never
            # saw is a fluent paragraph that reads exactly like a real one.
            "cache_prefix": cache_prefix,
            "schema": None,
            "model": model,
            "effort": effort,
        })

    def dollars(self) -> float:
        """Always 0.0 — the spend was DELEGATED, not avoided.

        True about this process and false about the review: the tokens were bought by
        whoever authenticated the agent. Cost reporting that sums `dollars()` across
        clients will read a delegated run as free, so the zero is documented here
        rather than discovered downstream.
        """
        return 0.0

    # -- the process boundary ----------------------------------------------------
    def _run(self, request: dict) -> str:
        try:
            completed = subprocess.run(
                self.command,
                input=json.dumps(request),
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise DelegationError(
                f"delegated agent {self.command[0]!r} timed out after "
                f"{self.timeout}s"
            ) from exc
        except OSError as exc:
            raise DelegationError(
                f"could not run delegated agent {self.command[0]!r}: {exc}"
            ) from exc

        if completed.returncode != 0:
            raise DelegationError(
                f"delegated agent {self.command[0]!r} exited {completed.returncode}: "
                f"{_head(completed.stderr)}"
            )

        answer = (completed.stdout or "").strip()
        if not answer:
            # A blank summary and a silent zero-finding review look the same as a
            # successful clean review. See this module's docstring.
            raise DelegationError(
                f"delegated agent {self.command[0]!r} exited 0 and wrote nothing"
            )
        return answer


def _head(text: Optional[str], limit: int = 300) -> str:
    """Enough of the agent's output to diagnose it, bounded so a 5 MB apology does
    not become the exception message."""
    body = (text or "").strip()
    return body if len(body) <= limit else body[:limit] + "..."
