from __future__ import annotations

import re

from diffox.models import ReviewInput, SpecLedger

# --- line classification --------------------------------------------------
# A fence opener is 3+ backticks or 3+ tildes indented at most 3 spaces (4+
# spaces is an indented code block). ``info`` is the info string; for backtick
# fences it may not contain a backtick, and a *closing* fence must carry no
# info string and be at least as long as its opener.
_FENCE_RE = re.compile(r"^ {0,3}(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
#: 🔴 `^ {0,3}` AND NOT `^\s*`, AND THE BOUND IS COMMONMARK'S. An ATX heading may carry at
#: most three leading spaces; a fourth — or a tab — makes the line an INDENTED CODE BLOCK.
#: With `\s*` the heading branch above `_INDENTED_CODE_RE` swallowed `#` comments inside
#: those blocks, so a customer's `    # Every request must carry a token` became an
#: authoritative spec rule handed to every lens. Measured on this branch: two
#: rules from one indented block, one from a tab-indented line, zero from the same text in
#: a FENCED block — which is why this repository's own CLAUDE.md could not see it.
_HEADING_RE = re.compile(r"^ {0,3}#{1,6}\s+")
_QUOTE_RE = re.compile(r"^\s*>\s?")
_TASK_RE = re.compile(r"^\[[ xX]\]\s+")
# Thematic breaks and setext underlines: ---, ===, ***, ___, * * *, - - -.
_BREAK_RE = re.compile(r"^\s*([-*_=])(?:[ \t]*\1){2,}[ \t]*$")
# A bare marker with no content: -, *, +, 1., 1), #, >.
_MARKER_ONLY_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)]|#{1,6}|>)\s*$")
_INDENTED_CODE_RE = re.compile(r"^(?: {4}|\t)")
_WORD_RE = re.compile(r"\w")
_FRONTMATTER_OPEN = "---"
_FRONTMATTER_CLOSE_RE = re.compile(r"^(?:---|\.\.\.)\s*$")
_SENTENCE_END = (".", "!", "?")

# --- caps -----------------------------------------------------------------
# ledger.rules is injected into the finder *system* prompt, so its size is
# fixed cost on every call and dilutes the rest of the prompt. Caps chosen so
# the worst case stays around 25k chars (~6k tokens): real AGENTS.md files sit
# well under 50 rules, and a single "rule" longer than 500 chars (~125 tokens)
# is prose, not a policy statement. Anything the caps drop is reported in the
# rendered conditions rather than disappearing silently.
MAX_RULES = 50
MAX_RULE_CHARS = 500
TRUNCATION_SUFFIX = " […truncated]"
LEDGER_NOTE_PREFIX = "[diffox ledger]"

#: `DEFAULT_CONDITIONS` and `spec_conditions`, which rendered the ledger as the lens prompts' spec-conditioning block
#: (the numbered rules, or a default bug definition when there were none), went on 2026-11-25 (step 8 of the one-engine
#: removal): the lens engine was their one reader, and the look puts the spec in its own text (`look.pipeline.rules_sections`).


def load_spec_ledger(review_input: ReviewInput) -> SpecLedger:
    """Parse AGENTS.md/CLAUDE.md text into a list of imperative rules.

    Rules are the document's non-empty prose lines with their markdown markers
    stripped. Skipped: fenced code blocks (backtick or tilde), 4-space/tab
    indented code blocks, headings, thematic breaks and setext underlines,
    bare markers, punctuation-only lines, and a leading YAML frontmatter block.

    Hard-wrapped text is rejoined: a non-blank line that opens no new structure
    and directly follows a rule line continues that rule, joined with a single
    space, when it is indented or when the rule so far does not yet end in
    sentence-final punctuation. An unindented line after a rule that already
    ended in "." / "!" / "?" starts a new rule instead — that shape is a
    one-rule-per-line list, not a wrapped paragraph.

    An unterminated fence or frontmatter block is treated as if it were never
    opened, so one stray delimiter cannot discard the rest of the file. Rules
    are then deduplicated on a casefolded, whitespace-collapsed key (first
    occurrence wins, document order preserved) and capped; see MAX_RULES and
    MAX_RULE_CHARS. The raw text is preserved verbatim.
    """
    raw = review_input.agents_md or ""
    # THE CANDIDATE LINES COME FROM `candidate_lines` AND NOT FROM A SECOND COPY OF
    # ITS THREE STEPS. `understand/risk` read the same function until its test-mandate
    # limb went on 2026-11-25, and when the split/frontmatter/parse chain was written out
    # here and again there, the two readers disagreed on a leading frontmatter block —
    # the ledger stripped it, the risk limb did not — which is the defect class this
    # file's own rules name.
    #
    # NORMATIVE FILTER BETWEEN PARSING AND CAPPING, and the order matters: filtering
    # first means the cap of 50 is spent on obligations rather than on whichever
    # orientation lines happened to come early in the file. See `_NORMATIVE`.
    return SpecLedger(rules=_dedupe_and_cap(_normative_only(candidate_lines(raw))),
                      raw=raw)


# --- parsing helpers ------------------------------------------------------


def _split_lines(text: str) -> list[str]:
    """Split on newlines only.

    ``str.splitlines`` also breaks on form feed, NEL, line/paragraph separator
    and vertical tab, which would split a single rule into two.
    """
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _flatten(text: str) -> str:
    """Collapse every run of whitespace (including newlines) to one space."""
    return " ".join(text.split())


def _strip_frontmatter(lines: list[str]) -> list[str]:
    """Drop a leading YAML frontmatter block, if it is closed."""
    if not lines or lines[0].strip() != _FRONTMATTER_OPEN:
        return lines
    for i in range(1, len(lines)):
        if _FRONTMATTER_CLOSE_RE.match(lines[i]):
            return lines[i + 1 :]
    return lines  # unterminated: not frontmatter after all


def _fence_open(line: str) -> tuple[str, int] | None:
    """Return (fence char, length) if the line opens a fenced code block."""
    m = _FENCE_RE.match(line)
    if m is None:
        return None
    fence = m.group("fence")
    if fence[0] == "`" and "`" in m.group("info"):
        return None  # inline code, not a fence
    return fence[0], len(fence)


def _fence_closes(line: str, char: str, length: int) -> bool:
    m = _FENCE_RE.match(line)
    if m is None:
        return False
    fence = m.group("fence")
    return fence[0] == char and len(fence) >= length and not m.group("info").strip()


def _fenced_line_indices(lines: list[str]) -> set[int]:
    """Indices covered by *closed* fenced code blocks, delimiters included.

    An opener with no matching closer is not a fence at all: the scan resumes
    on the following line so the rest of the document is still parsed.
    """
    fenced: set[int] = set()
    i = 0
    while i < len(lines):
        opener = _fence_open(lines[i])
        if opener is None:
            i += 1
            continue
        char, length = opener
        close = -1
        for j in range(i + 1, len(lines)):
            if _fence_closes(lines[j], char, length):
                close = j
                break
        if close < 0:
            i += 1
            continue
        fenced.update(range(i, close + 1))
        i = close + 1
    return fenced


def _strip_markers(text: str) -> str:
    """Strip list, ordered, task-checkbox and blockquote markers, repeatedly."""
    out = text.strip()
    prev = ""
    while out != prev:
        prev = out
        out = _QUOTE_RE.sub("", out, count=1)
        out = _BULLET_RE.sub("", out, count=1)
        out = _TASK_RE.sub("", out, count=1)
        out = out.strip()
    return out


def _parse_rules(lines: list[str]) -> list[str]:
    fenced = _fenced_line_indices(lines)  # membership only; never iterated
    rules: list[str] = []
    # ``open_rule``: the previous line produced a rule that a wrapped line may
    # continue; reset by every blank or structural line. ``unfinished``: that
    # rule does not yet end in sentence-final punctuation.
    open_rule = False
    unfinished = False
    for idx, line in enumerate(lines):
        if idx in fenced or not line.strip():
            open_rule = False
            continue
        # A dangling fence delimiter is still never policy text, but it no
        # longer hides what follows it.
        if _fence_open(line) is not None:
            open_rule = False
            continue
        if _HEADING_RE.match(line):
            open_rule = False
            # A HEADING IS DROPPED UNLESS IT CARRIES THE OBLIGATION ITSELF. Section
            # titles are the reason headings are dropped at all, and `_NORMATIVE` is
            # the only thing that separates "## Style" from "## 1. All Source Files
            # Must Include Tri-License Header". MEASURED on the `AGENTS.md` that
            # `agentic-review-benchmarks/redis` carries at every one of its 100
            # benchmark heads -- the shape a machine-generated compliance spec has:
            # eight numbered rules, EVERY obligation in the heading, every body line
            # declarative ("Every .c and .h file ... contains a copyright header").
            # Before this branch the file yielded 25 parsed lines, the gate kept TWO,
            # and both were `**Objective:**` prose that happened to contain "Ensure".
            heading = _flatten(_strip_markers(_HEADING_RE.sub("", line, count=1)))
            if heading and _WORD_RE.search(heading) and _NORMATIVE.search(heading):
                rules.append(heading)
            continue
        if _BREAK_RE.match(line) or _MARKER_ONLY_RE.match(line):
            open_rule = False
            continue
        marked = bool(_BULLET_RE.match(line) or _QUOTE_RE.match(line))
        indented = line[:1].isspace()
        if open_rule and not marked and (indented or unfinished):
            rules[-1] = _flatten(f"{rules[-1]} {line}")
            unfinished = not rules[-1].endswith(_SENTENCE_END)
            continue
        if not marked and not open_rule and _INDENTED_CODE_RE.match(line):
            continue  # indented code block (it cannot interrupt a paragraph)
        rule = _flatten(_strip_markers(line))
        if not rule or not _WORD_RE.search(rule):
            open_rule = False
            continue
        rules.append(rule)
        open_rule = True
        unfinished = not rule.endswith(_SENTENCE_END)
    return rules


#: A rule has NORMATIVE FORCE or it is not a rule.
#:
#: WHY THIS FILTER EXISTS. `_parse_rules` keeps every bullet, quote and wrapped line,
#: which is right for a document written AS review rules and wrong for the documents
#: that actually exist. MEASURED 2026-08-15 against Sentry's real `AGENTS.md` (17 KB,
#: fetched for the first time that day): the parser produced 51 "rules" and they were
#:
#:     "Sentry is a developer-first error tracking and performance monitoring platform"
#:     "**Language**: Python 3.13+"
#:     "**Framework**: Django 5.2+"
#:     "OpenAPI spec generation: `make build-api-docs`"
#:
#: — orientation and build commands, handed to all 13 lenses under the header "treat
#: these as authoritative when judging what counts as a defect", at 2,775 characters
#: per lens. With 118 further rules dropped at the cap, so WHICH trivia survived was
#: decided by line order.
#:
#: Filtered, the same file yields 17 of 416 candidate lines (4%) and they are real:
#: "ALWAYS use TypeScript", "ALWAYS colocate tests", "ALWAYS write test in same
#: directory with `.spec.tsx`".
#:
#: KEYWORDS, NOT IMPERATIVE-VERB DETECTION. An allowlist of leading verbs ("Use",
#: "Keep", "Write") re-admits "Language: Python 3.13+" the moment someone writes
#: "Uses Django" and cannot be bounded by reading. Normative modals are what a rule
#: has and a description does not. The cost is a rule phrased "Use the module logger"
#: with no modal, which is dropped — acceptable, because the fallback for an empty
#: ledger is the default bug definition rather than silence.
#:
#: 🔴 ONE VOCABULARY PER SHIPPED LANGUAGE, AND IT IS ONE TABLE BECAUSE THE PRODUCT
#: SHIPS SIX. English-only modals meant a German, Turkish, French, Spanish or Italian
#: spec file yielded `rules=[]`, which is not a quiet degradation: `has_spec_rules`
#: went False so the Spec Compliance lens never ran, and `spec_conditions` rendered
#: "No explicit team spec provided" into every lens's system prompt — beside the
#: customer's raw rules, which `context/packer.py` put in the SAME prompt and asked
#: nothing of their language (the lens engine's prompts, until 2026-11-24). MEASURED 2026-09-06 through the shipped `review()` with
#: a German `CLAUDE.md`: 20 of 20 finder calls carried the rule text and the denial
#: together; the English control, 0 of 22.
#:
#: PRECISION OVER RECALL, on purpose and in that order. A false rule here is a
#: sentence handed to every lens under "treat these as authoritative when judging
#: what counts as a defect" — the exact failure this filter was bought to prevent —
#: while a missed rule falls back to the default bug definition. So each entry is a
#: MODAL OR A PROHIBITION and never a bare verb, and four short tokens the first
#: candidate carried were dropped for being ambiguous rather than merely rare:
#:
#:   - German bare `darf`/`dürfen` is PERMISSION ("darf geloggt werden" = may be
#:     logged), so only the negated forms are listed.
#:   - German `nie` reads as a measured fact at least as often as a prohibition
#:     ("Die Integrationstests laufen nie länger als zehn Minuten"); `niemals` and
#:     `darf nie` carry the same rules unambiguously.
#:   - Italian `mai` is also French for the month of May, so a dated French line
#:     ("la dernière migration date du 3 mai 2026") became a rule. Every real
#:     Italian prohibition is `non deve mai …`, which `deve` already catches.
#:   - `notwendig`, `gerekir`, `sollen` and Turkish `zorunda\w*` are absent for the
#:     narrower reason that they were not in the measured candidate — and `zorunda`
#:     also forms the PAST tense a narrative uses ("yeniden yazmak zorunda kaldık" =
#:     "we had to rewrite it"), which is the `nie` shape again.
#:
#: `immer`/`toujours`/`siempre`/`sempre` DO carry the measured-duration exposure the
#: bullets above reject `nie` for, and they are in anyway: English `ALWAYS` has
#: carried exactly that exposure since this filter shipped and was measured with it,
#: so dropping the translations would make the five languages narrower than the
#: language they were added to match. The asymmetry with `nie` is that `niemals`
#: replaces it at no cost, and nothing replaces "always".
#:
#: Turkish carries its obligation in a SUFFIX rather than a separate word, which is
#: why two entries are `\w*`-prefixed: `doğrulamalıdır`, `loglanmamalıdır`. The
#: leading `\b` still pins the match to a word start, so the prefix cannot float.
#: The table is written in caps and matched under `re.I`, which is enough for
#: Turkish's two i's — VERIFIED rather than assumed: `re.IGNORECASE` folds `I`↔`ı`
#: and `İ`↔`i`, so `DAIMA` matches `daima` and `\w*MALIDIR` matches `malıdır`.
_OBLIGATION_WORDS: dict[str, str] = {
    "en": r"MUST(?:\s+NOT)?|SHALL(?:\s+NOT)?|SHOULD(?:\s+NOT)?|NEVER|ALWAYS"
          r"|DO\s+NOT|DON'T|DOESN'T|REQUIRED?|REQUIRES|FORBIDDEN|PROHIBITED"
          r"|DISALLOWED|AVOID|ENSURE|PREFER(?:RED)?|MANDATORY"
          r"|ONLY\s+(?:use|when|if)",
    "de": r"MUSS|MÜSSEN|D[AÜ]RF(?:EN|ST)?\s+(?:NICHT|NIE(?:MALS)?)|NIEMALS|IMMER"
          r"|SOLL(?:TE|TEN)?|ERFORDERLICH|VERBOTEN",
    "tr": r"ZORUNLU\w*|GEREKLI\w*|ASLA|DAIMA|HER\s+ZAMAN|\w*MALIDIR|\w*MELIDIR"
          r"|YASAK\w*",
    "fr": r"DOIT|DOIVENT|DEVEZ|JAMAIS|TOUJOURS|OBLIGATOIRES?|INTERDITS?|REQUIS",
    "es": r"DEBE(?:N|RÁ|RÁN)?|NUNCA|SIEMPRE|OBLIGATORI[OA]S?|PROHIBID[OA]S?",
    "it": r"DEVE|DEVONO|SEMPRE|OBBLIGATORI[OA]?|VIETAT[OA]?",
}

_NORMATIVE = re.compile(
    r"\b(?:" + "|".join(_OBLIGATION_WORDS.values()) + r")\b",
    re.I,
)

#: `OBLIGATION_RE`, this filter exported under its own name for `understand/risk._spec_requires_tests` so the risk limb
#: and the ledger searched one vocabulary, went on 2026-11-25 with that limb (step 8 of the one-engine removal): it lit
#: the lens engine's test-coverage lens, and nothing else read it.


def candidate_lines(text: str) -> list[str]:
    """The document's logical prose lines, markers stripped and code removed.

    Exactly what `load_spec_ledger` hands `_normative_only`, and it is written as ONE
    expression called from both places rather than two copies of three steps — see
    below for why that distinction matters.

    Fenced blocks, indented code, thematic breaks, bare markers and a closed leading
    frontmatter block are gone. A HEADING IS NOT: `_parse_rules` deliberately keeps a
    heading that carries the obligation itself, because a machine-generated compliance
    spec puts every rule in its `##` line — so "## All tests MUST be
    mutation-verified" arrives here as a candidate, and only `_normative_only` decides
    whether a heading was a rule or a section title. This paragraph replaces a docstring
    that promised "headings gone", a claim its neighbouring code does not keep.

    WHY IT WAS EXPORTED, until 2026-11-25. `understand/risk._spec_requires_tests` wanted
    a test word and an obligation word ON ONE LINE, so "one line" had to mean the same
    thing to both readers or they disagreed again. Sharing the ledger's obligation filter
    made them agree about LANGUAGE and left them disagreeing about LINES, twice, each
    time putting the review back in the contradiction this module exists to close — a
    mandate the risk limb saw and the ledger did not, so `spec_conditions` denied a spec
    whose text the packer had already put in the same prompt:

      1. a `MUST` inside a FENCED example (the shape every spec uses to show a
         command) — `_parse_rules` drops it, `split("\\n")` did not;
      2. a `MUST` inside leading YAML FRONTMATTER — `_strip_frontmatter` drops it and
         `_parse_rules` alone does not, so the first fix reintroduced the same class
         one layer down.

    `CLAUDE.md`: two halves of one operation must be derived from one resolved value,
    and where the same derivation is written by hand in several places the duplication
    is the defect. Note a hard-wrapped paragraph arrives already rejoined, which is
    what that limb wants — a wrapped sentence is one statement, not two.
    """
    return _parse_rules(_strip_frontmatter(_split_lines(text)))


def _normative_only(parsed: list[str]) -> list[str]:
    """Keep the lines that state an obligation. Order preserved."""
    return [rule for rule in parsed if _NORMATIVE.search(rule)]


def _dedupe_and_cap(parsed: list[str]) -> list[str]:
    seen: set[str] = set()  # membership only; order comes from ``parsed``
    kept: list[str] = []
    omitted = 0
    truncated = 0
    for rule in parsed:
        key = _flatten(rule).casefold()
        if not key or key in seen:
            continue
        seen.add(key)
        if len(kept) >= MAX_RULES:
            omitted += 1
            continue
        if len(rule) > MAX_RULE_CHARS:
            keep = MAX_RULE_CHARS - len(TRUNCATION_SUFFIX)
            rule = rule[:keep] + TRUNCATION_SUFFIX
            truncated += 1
        kept.append(rule)
    note = _cap_note(omitted, truncated)
    if note:
        kept.append(note)
    return kept


def _cap_note(omitted: int, truncated: int) -> str:
    """Make cap losses visible instead of dropping rules silently."""
    parts = []
    if omitted:
        parts.append(f"{omitted} rule(s) omitted (cap {MAX_RULES})")
    if truncated:
        parts.append(f"{truncated} rule(s) truncated to {MAX_RULE_CHARS} chars")
    if not parts:
        return ""
    return f"{LEDGER_NOTE_PREFIX} {'; '.join(parts)}."
