# src/diffox/llm/agent_adapter.py
"""Make `--agent-command` talk to an agent that actually exists.

    diffox review --agent-command "diffox-agent claude -p" pr.json

`ExecClient` defines a clean protocol — one JSON request on stdin, one answer on
stdout — and NO installed coding agent speaks it. `claude -p` and `codex exec` take a
prompt and reply the way a model replies: a sentence, a fenced block, another
sentence. Shipping the flag without this adapter would have been precisely the defect
this repository keeps finding in itself: a capability wired to nothing, discovered
only on the first real invocation.

This sits between them. It reads our request, composes a prompt, runs the agent, and
turns one prose reply into either a JSON object or a hard failure.

## The extraction rules, in order, and why

1. A FENCED BLOCK WINS. When a model shows its work the prose around the answer can
   itself contain braces — "the call passes `{timeout: 5}`" — and the fence is the
   model's own statement of which span is the answer.
2. BRACE MATCHING, NOT A REGEX. A regex cannot balance nested objects and every
   schema in this engine nests.
3. NOTHING PARSEABLE IS AN ERROR, LOUDLY. Refusals, rate-limit notices, truncated
   streams and empty answers all arrive here. The tempting implementation returns
   `{}` on failure; `{}` is a review with no findings, which is byte-identical to a
   clean pull request. `harness/contract.py` refuses that shape for a missing diff
   and `ReviewOutput.lens_failures` exists because 37 of 488 recorded runs finished
   with a dead lens and a well-formed document.

## What this does NOT do

Enforce the schema. The agent is asked for it and the engine's parsers validate what
comes back; an adapter that silently repaired shapes would hide exactly the quality
difference an operator needs to see when they choose delegation. And no score in this
repository describes a delegated run — see `exec_client` for that warning in full.

## MEASURED 2026-08-07: the host's configuration leaks into the review, in layers

A delegated review is NOT "the same engine on a different model". The agent arrives
carrying its operator's entire configuration, and each layer was observed separately:

  OUTPUT STYLE — DIRECTLY OBSERVED, both arms of a two-arm probe (same request, one
  run inside this repository and one in an empty directory). Both replies carried the
  host session's "explanatory" style, decorative separators and all. An output style
  that mandates prose is in direct conflict with a prompt demanding "ONLY a JSON
  object", and it is the most likely cause of the one lens that failed extraction on
  the first full delegated run.

  SKILLS AND PLUGINS — OBSERVED ONCE. With `--system-prompt` set (which does remove
  the style leak), the agent instead opened by declining an installed review plugin's
  command line, and reported severities in that plugin's vocabulary rather than the
  one this engine's schema defines. Suppressing the system prompt does not suppress
  the skill surface.

  TOOLS AND WORKING DIRECTORY — STRONGLY EVIDENCED, NOT REPRODUCED. On the first full
  delegated review, which was handed a ONE-FILE diff, the failing lens narrated a pass
  over "the two new src/diffox/llm/ clients, harness/report.py and its CLI wiring, […]
  the meta_selector* edits, and all five new test modules" — files that were not in its
  prompt and could only have come from reading the repository. A minimal one-line-diff
  probe did NOT reproduce it, which is consistent with the agent investigating only when
  the prompt invites it. Treat this as likely rather than established.

Why each of these mattered more here than it would elsewhere: the lens engine's design
assumed the finder saw EXACTLY the context pack it was given. `hunt/preconditions.py`
gated lenses on what was in the pack, the scope gate dropped findings outside the diff,
and the positioning step anchored on verbatim spans from it (all three went with that
engine on 2026-11-24). An agent that reads the repository was answering a different
question than the one the pipeline asked, and the result was not reproducible from the
recorded input.

The best isolation measured so far, and it is partial:

    --agent-command "diffox-agent claude -p \\
        --system-prompt 'You are a code review engine. Answer exactly what is asked.' \\
        --disallowedTools 'Bash,Read,Glob,Grep,Edit,Write,WebFetch,WebSearch,Task'"

This is documented rather than hardcoded because the adapter must stay
harness-agnostic — `codex exec` and ACPX agents spell all of it differently, and a
wrong flag is a silently ignored one.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from typing import Optional

from diffox.llm.exec_client import DEFAULT_TIMEOUT

_FENCE = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL)

#: Wall clock for the agent this adapter runs, held BELOW `ExecClient`'s so that the
#: process which knows the agent's name is the one that reports a stall. When the
#: outer timeout wins instead, it SIGKILLs this adapter and the operator is told only
#: that "diffox-agent" timed out — never which harness underneath it hung.
AGENT_TIMEOUT = DEFAULT_TIMEOUT - 30

_JSON_INSTRUCTION = (
    "Reply with ONLY a single JSON object matching the schema below. No prose "
    "before or after it, no explanation, no markdown fence.\n\nSCHEMA:\n"
)


class AdapterError(RuntimeError):
    """The agent's reply could not be turned into the answer that was asked for."""


def _balanced_object(text: str) -> Optional[str]:
    """The first brace-balanced `{...}` span, ignoring braces inside strings.

    String-awareness is not fussiness: a claim like `"expected {timeoutMs}"` is
    ordinary output from this engine's own lenses, and counting its braces would
    close the object early and yield a prefix that parses into the WRONG finding.
    """
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    return None


def extract_json(reply: str) -> dict:
    """One JSON object out of an agent's reply, or `AdapterError`."""
    body = (reply or "").strip()
    if not body:
        raise AdapterError("agent returned nothing")

    candidates = [block.strip() for block in _FENCE.findall(body)]
    candidates.append(body)

    for candidate in candidates:
        # Brace-match ALWAYS, including when the candidate already begins with `{`.
        # The fast path that used to skip `_balanced_object` for those handed the
        # whole candidate to `json.loads`, so the single reply shape this adapter's
        # own prompt asks for — a bare object, "no prose before or after it" — broke
        # on "Extra data" the moment the agent added one closing sentence. Prose
        # BEFORE the object already brace-matched; only the bare-object-with-a-tail
        # shape was lost. INFERRED, NOT OBSERVED — graded that way because the block
        # at the top of this module grades everything else, and no reply it records
        # has a sentence AFTER the object. What that block does record is a host
        # output style that put prose on BOTH arms of a two-arm probe, "decorative
        # separators and all", which cannot honour "ONLY a JSON object". A style
        # leaks agent-wide, so if that prose ever lands after the object it lands
        # after every lens's at once: `run_ensemble` raises "every lens failed" and
        # the CLI, which catches only DelegationError and MissingKeyError, exits on
        # a traceback.
        span = _balanced_object(candidate)
        if span is None:
            continue
        try:
            parsed = json.loads(span)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed

    raise AdapterError(
        f"agent reply contained no JSON object: {_head(body)!r}"
    )


def build_prompt(request: dict) -> str:
    """One prompt from our request.

    System and user are concatenated rather than passed through an agent-specific
    system-prompt flag, because every harness spells that differently and a wrong
    flag is a silently ignored system prompt — the review would run with the agent's
    default persona and look like it worked.
    """
    parts = [
        # AHEAD of system and user. `cache_prefix` is the shared context block — the
        # lens engine sent `pack.rendered_prefix` there, the diff and its file context,
        # plus the rule docs, until it went on 2026-11-24 — and the user turn is written
        # to point back at it ("the change described in
        # the shared context above"). Placed after the instruction, that reference
        # would name text the agent has not read yet; dropped, as it was here until
        # 2026-08-09, the lens reviews nothing at all.
        request.get("cache_prefix") or "",
        request.get("system") or "",
        request.get("user") or "",
    ]
    schema = request.get("schema")
    if schema:
        parts.append(_JSON_INSTRUCTION + json.dumps(schema, indent=2))
    return "\n\n".join(part for part in parts if part)


def _head(text: Optional[str], limit: int = 300) -> str:
    body = (text or "").strip()
    return body if len(body) <= limit else body[:limit] + "..."


def main(argv: Optional[list[str]] = None) -> int:
    """Read one request on stdin, run the agent named in argv, write the answer.

    Usage: `diffox-agent <agent command...>` — everything after the program name
    is the command to run, so the operator names their own harness and its flags.
    """
    command = list(argv if argv is not None else sys.argv[1:])
    if not command:
        print("usage: diffox-agent <agent command...>  "
              "(e.g. diffox-agent claude -p)", file=sys.stderr)
        return 2

    try:
        request = json.load(sys.stdin)
    except ValueError as exc:
        print(f"diffox-agent: stdin was not a JSON request: {exc}", file=sys.stderr)
        return 1

    try:
        completed = subprocess.run(
            command, input=build_prompt(request), capture_output=True, text=True,
            timeout=AGENT_TIMEOUT,
        )
    except OSError as exc:
        # A typo in `--agent-command` is the likeliest first experience of
        # delegation. Unguarded, the FileNotFoundError leaves a console script as a
        # traceback, and what the operator actually reads is that traceback cut to
        # 300 characters by `ExecClient._head` — the tail, which is the only part
        # naming the binary, is what gets cut. One line instead, in the shape
        # `harness/cli.py` prints MissingKeyError in, and it says which name failed
        # and where that name came from.
        print(f"diffox-agent: could not run {command[0]!r}: {exc}. Everything "
              f"after `diffox-agent` is run as-is, so it must name an installed "
              f"agent binary on PATH.", file=sys.stderr)
        return 1
    except subprocess.TimeoutExpired:
        # Before this the middle process had no bound of its own: a stalled `claude`
        # was held until `ExecClient`'s 900s kill landed on THIS process, whose
        # message cannot name the agent because it never knew it.
        print(f"diffox-agent: {command[0]!r} timed out after {AGENT_TIMEOUT}s",
              file=sys.stderr)
        return 1
    if completed.returncode != 0:
        print(f"diffox-agent: {command[0]!r} exited {completed.returncode}: "
              f"{_head(completed.stderr)}", file=sys.stderr)
        return completed.returncode

    reply = completed.stdout or ""
    if not request.get("schema"):
        # A text completion: the agent's words ARE the answer.
        sys.stdout.write(reply.strip())
        return 0

    try:
        sys.stdout.write(json.dumps(extract_json(reply)))
    except AdapterError as exc:
        # Non-zero, and the reason on stderr. `ExecClient` turns a non-zero exit into
        # a DelegationError, so the failure reaches the review as a dead lens rather
        # than as an empty finding list.
        print(f"diffox-agent: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
