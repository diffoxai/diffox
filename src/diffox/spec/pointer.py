# src/diffox/spec/pointer.py
"""Is this spec file the spec, or a symlink blob saying where the spec is?

`_SPEC_FILES` names two files and takes the first that EXISTS. Existence turned out
to be the wrong test: the widespread convention is to keep one real spec and leave the
other name behind as a POINTER, and a pointer exists. `SpecLedger` then parses a
9-byte file into zero normative rules and `spec_conditions` returned its "No explicit
team spec provided" fallback (until it went with the lens prompts on 2026-11-25) — the product's only measured differentiator, off, with
nothing in any artifact able to tell that apart from a repo that simply has no spec.

MEASURED 2026-08-25 by running the real ledger over every candidate file across a
written-down population of 67 repositories (`$0`, no model calls). Four of the
repositories the design named read the wrong file:

    repo                        first name   points at        rules lost   this file
    pytorch/pytorch             AGENTS.md    CLAUDE.md            39       repaired
    huggingface/transformers    AGENTS.md    .ai/AGENTS.md        12       repaired
    discourse/discourse         AGENTS.md    AI-AGENTS.md         10       repaired
    phuryn/grok-build-vscode    AGENTS.md    CLAUDE.md            33       NOT repaired

WHAT THIS COSTS, first, because a change that only lists its gains is not a record.
`phuryn/grok-build-vscode` spells its pointer as an English sentence — 216 bytes of
"Import the repository instructions from `CLAUDE.md`" — and this file no longer
follows that. Its 33 rules stay lost, and so do two more of the same shape found in
the census population. A prose branch shipped in the first draft of this file and was
DELETED on measurement: it repaired 2 repositories and broke 1 (`ollama/ollama`, whose
`AGENTS.md` is 358 bytes of real agent instructions that happen to carry no obligation
verb, so the branch redirected every lens onto a build-setup document and handed them
"Building for Vulkan requires VULKAN_SDK environment variable" as an authoritative
definition of a defect), with 45 more false positives of the same shape in an
adversarial draw. The gate that was supposed to make it safe counted RULES, and a
genuine spec written as headings plus fenced code blocks has zero. Deleting the branch
kept 5 of the 6 real repairs; that is what is left here.

WHY THE REMAINING FORMS CANNOT REGRESS, and this is the whole argument. Both are the
same shape: the file's ENTIRE content is one path. A git symlink is a blob whose
content is the target path, so `git show <ref>:AGENTS.md` hands back the literal
string "CLAUDE.md" — which is why this is a text problem and not a filesystem one, and
why it reproduces identically through the GitHub API. `@AGENTS.md` (Claude Code's
import directive) is the same thing with a sigil; grafana and sentry spell it that
way, though on those two the pointer is the file the rule does NOT read, so they were
never broken. A file whose entire content is one path CANNOT ALSO BE A SPEC — there is
nowhere in it for a rule to live. That is a property of the shape, not a rate observed
in a sample, which is why no rule-count gate is needed here and why one must not be
added: the census measured `_PATH_ONLY` at zero false positives over 126 repositories,
and the reason it can say more than "zero so far" is the sentence above. The earlier
draft claimed "zero regressions, structural rather than lucky" for all three forms;
for the prose form that claim was a tautology (the comparison it rested on could not
produce a negative number) and it is gone with the branch.

WHY FALLING THROUGH TO THE NEXT NAME IS NOT THE FIX, and this is the whole reason the
change is a resolver: it repairs only the repos whose pointer happens to name the
other file in the list. discourse and transformers point at a THIRD file that
`_SPEC_FILES` does not contain, and both of their names are the same pointer — falling
through reads a second pointer and still yields zero rules. Measured, both give 0.

WHAT THIS DELIBERATELY DOES NOT DO. It does not widen `_SPEC_FILES`, it does not merge
two specs (two authorities, no merge rule — the reason the list has always been
first-wins), and it does not go hunting for spec files in other directories: expo/expo
keeps its spec at `docs/AGENTS.md` with neither top-level name present, and that is a
DISCOVERY problem, not a pointer problem. Left alone on purpose. It also does not read
a redirect spelled as a markdown link (microsoft/vscode) — that is the prose branch by
another name and it is closed for the same measured reason.
"""
from __future__ import annotations

import re
from typing import Optional

#: The whole file is one path. Covers a git symlink's blob (`CLAUDE.md`,
#: `AI-AGENTS.md`, `.ai/AGENTS.md`) and Claude Code's import directive (`@AGENTS.md`).
#: Anchored at both ends and with no whitespace inside the class: a file with a second
#: line of any content, or a sentence, is not this. That anchoring is the whole safety
#: argument — see the docstring — and it is why there is no size bound here. The
#: predecessor `_MAX_POINTER_BYTES = 600` was measured INERT across the 67-repository
#: census (removing it changed no classification in 96 candidate files) and its own
#: comment justified it as "what makes the prose form safe to look for at all"; the
#: prose form is gone, so the constant went with it rather than staying as a comment
#: pretending to be a guard.
_PATH_ONLY = re.compile(r"\A\s*@?([\w./-]+\.md)\s*\Z")


def _is_confined(target: str) -> bool:
    """Does `target` stay inside the repository, as a matter of THIS module's rule?

    `_PATH_ONLY`'s character class admits `.` and `/`, so `../../../etc/passwd.md` and
    `/etc/shadow.md` both match it and were both returned verbatim to the caller. There
    is no exploit today and there never was: `harness/prepare` runs `git show`, which
    refuses a path outside the tree, and the other reader builds a URL against a
    hardcoded host so no scheme can be injected. But that is TWO ACCIDENTS IN THE
    READERS and not a rule here, and this module is deliberately shared by both of them
    — the next caller inherits the string, not the accidents. The target is untrusted
    text from the repository under review; a resolver that hands it on unchecked is
    relying on someone else's confinement.
    """
    return not target.startswith("/") and ".." not in target


def pointer_target(text: Optional[str]) -> Optional[str]:
    """The file `text` points at, or None when `text` is a spec in its own right.

    No fetching: the caller does that, because the two callers fetch differently —
    `harness/prepare` runs `git show` against a local checkout and the other calls the
    GitHub API. Collapsing the DERIVATION here and leaving the fetch to each is what
    keeps this one rule instead of two that drift.
    """
    if not text:
        return None
    stripped = text.strip()
    if not stripped:
        return None

    whole = _PATH_ONLY.match(stripped)
    if whole and _is_confined(whole.group(1)):
        return whole.group(1)
    return None


def resolve_spec(
    first_name: str,
    first_text: str,
    fetch,
    *,
    max_hops: int = 2,
) -> tuple[str, str]:
    """Follow `first_text`'s pointer chain and return `(winning_name, text)`.

    `fetch(name)` returns the file's text or None. Returns the ORIGINAL pair unchanged
    when nothing is a pointer, when the target does not exist, or when the chain loops
    — every failure keeps today's behaviour rather than inventing a new one.

    `max_hops` is 2 because a chain longer than that has never been observed and an
    unbounded follow is a request loop pointed at whatever a repository says. The
    visited set is what stops `A -> B -> A`, which a hop count alone would still walk.
    """
    name, text = first_name, first_text
    seen = {first_name}
    for _ in range(max_hops):
        target = pointer_target(text)
        if target is None or target in seen:
            break
        fetched = fetch(target)
        if fetched is None or not fetched.strip():
            break
        seen.add(target)
        name, text = target, fetched
    return name, text
