# src/diffox/understand/intent.py
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional

from diffox.llm import call_stage
from diffox.llm.client import LLMClient
from diffox.llm.schemas import INTENT_SCHEMA
from diffox.models import ContextPack, Intent

# Ordered by dominance for the prompt; VALID_CHANGE_TYPES is derived from it so
# the two can never drift apart.
_CHANGE_TYPE_ORDER: tuple[str, ...] = (
    "bugfix", "feature", "refactor", "migration",
    "performance", "security", "docs", "test", "chore",
)
VALID_CHANGE_TYPES: set[str] = set(_CHANGE_TYPE_ORDER)

# Fallback when the model gives us nothing usable. `chore` is the least
# assertive type: it must never be read as "the author deliberately did this".
FALLBACK_CHANGE_TYPE = "chore"

_SYSTEM = (
    "You classify the intent of a code change for a code-review engine. "
    "Read the PR description, commit messages, and diff summary, then produce a "
    "one-sentence neutral summary of what the change is trying to accomplish and a "
    "single change_type from this exact set: "
    f"{', '.join(_CHANGE_TYPE_ORDER)}. "
    "Choose the dominant intent. Do not invent details not present in the inputs."
)


def _as_str(value: Any) -> str:
    """Model output is untrusted: accept strings, drop everything else.

    Never `str(value)` — that turns a null into the literal "None", which would
    flow into a field typed `str` and be read downstream as a real summary.
    """
    return value.strip() if isinstance(value, str) else ""


def _diff_summary(pack: ContextPack) -> str:
    files: dict[str, tuple[int, int]] = {}
    for h in pack.hunks:
        added = sum(1 for ln in h.lines if isinstance(ln, str) and ln.startswith("+"))
        removed = sum(1 for ln in h.lines if isinstance(ln, str) and ln.startswith("-"))
        cur_add, cur_rem = files.get(h.file, (0, 0))
        files[h.file] = (cur_add + added, cur_rem + removed)
    lines = [f"Changed files ({len(files)}):"]
    for path in sorted(files):  # sorted => cache-stable, byte-identical prompt
        add, rem = files[path]
        lines.append(f"  {path} (+{add}/-{rem})")
    return "\n".join(lines)


def _build_user_prompt(pack: ContextPack) -> str:
    ri = pack.review_input
    desc = _as_str(ri.pr_description) or "(none)"
    commit_lines = [f"- {m}" for m in (_as_str(c) for c in ri.commit_messages or ()) if m]
    commits = "\n".join(commit_lines) if commit_lines else "(none)"
    return (
        f"PR description:\n{desc}\n\n"
        f"Commit messages:\n{commits}\n\n"
        f"Diff summary:\n{_diff_summary(pack)}"
    )


@call_stage.decorate("intent")
def infer_intent(pack: ContextPack, llm: LLMClient, model: Optional[str] = None) -> Intent:
    """One structured LLM call per review -> the change's intent.

    Wrapped in its stage at the DEFINITION, not at its call site in `review`: the usage
    row this call writes used to record no stage of its own, and
    `latency_profile.infer_stage` forced it into `lens` or `corridor` from
    thoughts+input. It is neither, and a phase-serial latency bound built from
    mislabelled rows understates the serial cost.

    Load-bearing: `change_type` gates lens activation and lets K2 refute a
    finding as "deliberate", so an unrecognised value degrades to
    `chore` rather than being trusted.

    `model` NAMES THE SEAT, and `None` leaves it to the client (`config.finder_model`), which
    is every review since 2026-11-23: until then ultra-lean wrote its change line on its second
    seat (E9) and named it here. A `None` is not passed on, so every caller's request is the one
    it always was.
    """
    user = _build_user_prompt(pack)
    result = llm.complete_structured(
        system=_SYSTEM,
        user=user,
        schema=INTENT_SCHEMA,
        effort="low",
        **({} if model is None else {"model": model}),
    )
    if not isinstance(result, Mapping):
        result = {}
    change_type = _as_str(result.get("change_type")).lower()
    if change_type not in VALID_CHANGE_TYPES:
        change_type = FALLBACK_CHANGE_TYPE
    return Intent(summary=_as_str(result.get("summary")), change_type=change_type)
