# src/diffox/govern/provenance.py
"""Governance G3 — AI provenance detection + reviewer-independence attestation.

Maps to OWASP AISVS App. C AC.4.1/AC.8 ("AI-generated code passes an independent
review; the AI agent itself cannot be the reviewer") and AC.9-10 (provenance /
attestation metadata).

Deliberate epistemics: `Provenance.ai_authored` is `True` only on positive
evidence and `None` otherwise. We NEVER set it to `False`, because the absence
of an AI commit trailer is not evidence of human authorship — trailers are
opt-in, strippable, and rebase-lossy. Unknown is not the same as human.
"""
from __future__ import annotations

import re

from diffox.config import Config
from diffox.govern.manifest import _JUDGE_FIELDS
from diffox.models import IndependenceAttestation, Provenance, ReviewInput

# (regex, canonical author-model name). Matched case-insensitively, multiline.
# Ordered most-specific first; the first hit (in source order, then this order)
# wins as `author_model`.
AI_AUTHOR_PATTERNS: list[tuple[str, str]] = [
    (r"co-?authored-by:\s*claude", "claude"),
    (r"generated with \[?claude code\]?", "claude"),
    (r"\bclaude-(?:opus|sonnet|haiku)-[0-9a-z][0-9a-z.\-]*", "claude"),
    (r"co-?authored-by:\s*cursor(?:\s*agent)?", "cursor"),
    (r"generated with \[?cursor\]?", "cursor"),
    (r"co-?authored-by:\s*(?:github[\s\-])?copilot", "github-copilot"),
    (r"\bgithub copilot\b", "github-copilot"),
    (r"co-?authored-by:\s*aider", "aider"),
    (r"^\s*aider:", "aider"),
    (r"co-?authored-by:\s*devin", "devin"),
    (r"\bdevin-ai-integration\b", "devin"),
    (r"co-?authored-by:\s*(?:openai[\s\-])?codex", "codex"),
    (r"generated with \[?(?:openai )?codex\]?", "codex"),
]

_COMPILED: list[tuple[re.Pattern[str], str]] = [
    (re.compile(rx, re.IGNORECASE | re.MULTILINE), name) for rx, name in AI_AUTHOR_PATTERNS
]


def _sources(review_input: ReviewInput) -> list[tuple[str, list[str]]]:
    """Fixed scan order — determinism of `author_model` and `signals`."""
    return [
        ("commit_trailers", list(review_input.commit_trailers)),
        ("commit_messages", list(review_input.commit_messages)),
        ("pr_description", [review_input.pr_description]),
    ]


def detect_provenance(review_input: ReviewInput) -> Provenance:
    """Scan commit trailers, commit messages and the PR description for AI-author markers."""
    author_model: str | None = None
    signals: list[str] = []
    seen: set[str] = set()  # membership only, never iterated -> order stays deterministic

    for label, texts in _sources(review_input):
        for text in texts:
            if not text:
                continue
            for pattern, name in _COMPILED:
                match = pattern.search(text)
                if match is None:
                    continue
                signal = f"{label}: {match.group(0).strip()}"
                if signal not in seen:
                    seen.add(signal)
                    signals.append(signal)
                if author_model is None:
                    author_model = name

    if author_model is None:
        # No evidence either way. Unknown != human.
        return Provenance(ai_authored=None, author_model=None, signals=[])
    return Provenance(ai_authored=True, author_model=author_model, signals=signals)


#: Config fields naming a model, in the order `review()` calls the stages. The
#: judge fields are deliberately absent AND filtered below, so adding one back by
#: hand does not quietly put a judge into the reviewer set.
#:
#: THE THREE SEATS `Config` STILL HOLDS. The union's second finder, the semantic dedup's
#: model and the judgment seat stood here, each adding nothing while `None`, until they
#: left `Config` with the lens engine's settings on 2026-11-25 (step 6b-5); `verify_model`
#: and `mechanical_model` go with the clients that read them (step 7).
_STAGE_MODEL_FIELDS: tuple[str, ...] = (
    "finder_model",
    "verify_model",
    "mechanical_model",
)


def _reviewer_models(config: Config) -> list[str]:
    """Every model that actually reads the code.

    `mechanical_model` is in the list because Task 14 (K1 grounding) issued real
    calls against it — an attestation that omits it would understate the reviewer
    set and would contradict `AuditManifest.models` (Task 26), which does record it.
    (`dedup_model` was here for the same reason until it left `Config` on 2026-11-25.)

    THE JUDGE IS NOT A REVIEWER, and the exclusion is filtered through the one list
    that decides which fields are the judge's rather than restated here — the same
    `_JUDGE_FIELDS` `review_id` already excludes. `review()` reaches no path that
    calls a judge; it scores an arm afterwards through a client the eval tools build
    for themselves. Naming it here attested every PR carrying Claude Code's default
    `Co-Authored-By` trailer as NOT independently reviewed, against a model the
    shipped configuration never ran.
    """
    ordered = [
        getattr(config, field)
        for field in _STAGE_MODEL_FIELDS
        if field not in _JUDGE_FIELDS
    ]
    out: list[str] = []
    for model in ordered:
        if model and model not in out:
            out.append(model)
    return out


# Brand -> vendor. Conflict detection must be vendor-level: 'codex' and 'gpt-5.1'
# are different strings but the same provider, and AC.4.1 is about the provider's
# model reviewing its own output, not about the marketing name.
_VENDOR_ALIASES: dict[str, str] = {
    "claude": "anthropic",
    "anthropic": "anthropic",
    "codex": "openai",
    "openai": "openai",
    "gpt": "openai",
    "o1": "openai",
    "o3": "openai",
    "o4": "openai",
    "gemini": "google",
    "google": "google",
}


def _vendor(model: str) -> str:
    """Vendor key: 'claude-opus-4-8' -> 'anthropic', 'gpt-5.1' -> 'openai',
    'vendor/some-model-1.2' -> 'vendor', 'other-vendor/x' -> 'other-vendor'.

    THE EXAMPLES ARE FICTIONAL ON PURPOSE. The first draft of this line named a
    shipped seat and the scrub that removed it put ANOTHER real id in its place —
    the same rot one name over. What this function does is take the text before
    the first `/`; nothing about that needs a real catalogue entry to demonstrate,
    and an invented one cannot go stale.

    A GATEWAY ID NAMES ITS VENDOR BEFORE THE SLASH, so the '/' has to come off
    first. Splitting on '-' first returned 'openai/gpt' and 'z' for the two shapes
    the shipped configs actually carry — neither is in `_VENDOR_ALIASES`, so a
    Codex-authored change reviewed by an OpenAI model was attested INDEPENDENT.

    An unknown prefix is still the vendor, unless the family behind it names one we
    do know: `someone/claude-opus-4-8` answers 'anthropic', because a wider conflict
    set can only turn `independent` True -> False and that is the direction this
    module owes AC.4.1 (see `_conflicting`).
    """
    prefix, sep, rest = model.strip().lower().partition("/")
    if sep:
        if prefix in _VENDOR_ALIASES:
            return _VENDOR_ALIASES[prefix]
        return _VENDOR_ALIASES.get(rest.split("-", 1)[0], prefix)
    family = prefix.split("-", 1)[0]
    return _VENDOR_ALIASES.get(family, family)


def _conflicting(author_model: str, reviewer_models: list[str]) -> list[str]:
    """Reviewer models that are the author model, exactly or by vendor.

    Vendor matching is deliberately conservative: a trailer usually names the
    brand ('Claude', 'Codex') rather than the exact id, and reviewing your own
    vendor's output is precisely what AISVS AC.4.1/AC.8 forbid. When in doubt we
    declare NOT independent.
    """
    author_norm = author_model.strip().lower()
    author_vendor = _vendor(author_model)
    return [
        m
        for m in reviewer_models
        if m.strip().lower() == author_norm or _vendor(m) == author_vendor
    ]


def _author_models(prov: Provenance) -> list[str]:
    """Every AI author named by the evidence, not just the first one.

    `Provenance` records a single `author_model` — the first hit in scan order —
    but one change can carry trailers from two agents. Attesting against only the
    first lets a co-authoring model review its own output and still be reported as
    independent, which is a false AISVS AC.4.1 claim in a compliance artifact. The
    `signals` are verbatim slices of the matched evidence, so re-scanning them
    recovers every named author deterministically (ordered list, no set iteration).

    This only ever widens the conflict set: it can turn `independent` True -> False,
    never False -> True, so it cannot manufacture an independence claim.
    """
    out: list[str] = []
    if prov.author_model:
        out.append(prov.author_model)
    for signal in prov.signals:
        for pattern, name in _COMPILED:
            if name not in out and pattern.search(signal):
                out.append(name)
    return out


def _quoted(models: list[str]) -> str:
    """"a", "b" -> "'a', 'b'" — one quoting style for every basis string."""
    return ", ".join("'" + m + "'" for m in models)


def attest_independence(prov: Provenance, config: Config) -> IndependenceAttestation:
    """Machine-checkable reviewer-independence claim (OWASP AISVS AC.4.1/AC.8)."""
    reviewer_models = _reviewer_models(config)
    reviewers_text = ", ".join(reviewer_models)

    author_models = _author_models(prov)

    if not author_models:
        basis = (
            "No AI author model was detected from commit trailers, commit messages or the "
            f"PR description, so no conflict with the reviewer models ({reviewers_text}) can be "
            "established. Independence under OWASP AISVS AC.4.1/AC.8 is asserted on the absence "
            "of evidence only; authorship remains unknown, not human-confirmed."
        )
        return IndependenceAttestation(
            author_model=None,
            reviewer_models=reviewer_models,
            independent=True,
            basis=basis,
        )

    # Check EVERY named author, not just `prov.author_model` — see `_author_models`.
    conflicts: list[tuple[str, str]] = []
    for author in author_models:
        for reviewer in _conflicting(author, reviewer_models):
            if (author, reviewer) not in conflicts:
                conflicts.append((author, reviewer))

    if conflicts:
        # Ordered dedup throughout — never a set, so the basis string is byte-stable.
        conflicting_authors: list[str] = []
        conflicting_reviewers: list[str] = []
        for author, reviewer in conflicts:
            if author not in conflicting_authors:
                conflicting_authors.append(author)
            if reviewer not in conflicting_reviewers:
                conflicting_reviewers.append(reviewer)
        pairs = "; ".join(f"author '{a}' vs reviewer '{r}'" for a, r in conflicts)
        basis = (
            f"Author model(s) {_quoted(conflicting_authors)} match reviewer "
            f"model(s) {', '.join(conflicting_reviewers)} ({pairs}). OWASP AISVS AC.4.1/AC.8 "
            "require AI-generated code to be reviewed independently of the model that produced "
            "it; reviewer independence is NOT satisfied for this review."
        )
        return IndependenceAttestation(
            author_model=prov.author_model,
            reviewer_models=reviewer_models,
            independent=False,
            basis=basis,
        )

    authors_text = _quoted(author_models)
    basis = (
        f"Author model(s) {authors_text} are not among the reviewer models "
        f"({reviewers_text}) nor from their vendor; the change was reviewed by models "
        "independent of its author, as required by OWASP AISVS AC.4.1/AC.8. This compares "
        "declared model identities and cannot see through agent harnesses that wrap a "
        "third-party model."
    )
    return IndependenceAttestation(
        author_model=prov.author_model,
        reviewer_models=reviewer_models,
        independent=True,
        basis=basis,
    )
