"""The input of the repo diary's one-sentence summary: the system prompt and the bounded diff excerpt (P2 plan, Task 3).

This module is a PORT, and the thing it ports is a measurement. Its experiment, E3, fixed prompt
v2 and the way the excerpt is built before anything was paid for, so the product must send what E3 sent, byte for byte:
`SYSTEM_TEMPLATE` is `prompt-v2.md`'s system block, `excerpt_of` is `scripts/s2_select_and_fetch.py` (a change of at most 60
files) and `scripts/s6_rebuild_large.py` (a larger one), and `user_text` is `scripts/final_run.py::user_text`.

One departure, on purpose: E3's sampler raises on a change with no patched file (an all-binary change), and this one returns
an empty excerpt. The job decides what to do with a change that has nothing to read; the prompt itself is still valid.

The other half is the OUTPUT (Task 4): `parse` is E3's `scripts/final_run.py::validate` ported, plus the language rule E3 did
not have (its own validate passed a Turkish request answered in Indonesian), and `language_ok` is that rule.
`test_the_diary_summary_output.py` holds the split E3 found over its 50 real replies.

Standard library and `diary` only, so the tests for it collect on CI without the `service` extra. Nothing here reads the
network or a setting.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional, Sequence

from diffox.service import diary

#: The excerpt's whole budget, in characters (the prompt's own header line says the same number).
EXCERPT_CHARS = 12_000
#: A pull request's description is cut here before it is sent; it is read live and never stored.
BODY_CHARS = 2_000
#: The file list is cut to this many lines; a last line says how many more.
FILE_LINES = 100
#: A change's files are read up to this many (GitHub's commit endpoint lists no more).
FILES_READ = 300
#: A change of MORE files than this is sampled across its directories instead of taken largest-first.
SAMPLE_FROM_FILES = 60
#: While one directory group holds more than this share of the patched files, the grouping descends one level.
DOMINANT_SHARE = 0.7
#: ...but never past this many path segments.
SAMPLE_DEPTH = 4
#: A sampled chunk is cut to `max(CHUNK_FLOOR, EXCERPT_CHARS // groups)`: the floor keeps a many-group sample readable.
CHUNK_FLOOR = 500
#: No further file is started with less room than this left in the budget.
ROOM_FLOOR = 200
#: The reply's ceiling (used by the call, not by this module).
MAX_TOKENS = 200

_MARKER = "\n[truncated]\n"


def _whole_count(n_files: object) -> int:
    """`n_files` is a whole count or the call is refused. A missing count is `None` and never `0`: reading it as 0 would send
    a prompt that says "0 files" about a change that has some. The caller resolves it first (the row's own count, else the
    read's), because GitHub's `changed_files` is optional."""
    if isinstance(n_files, bool) or not isinstance(n_files, int) or n_files < 0:
        raise ValueError(f"n_files must be a whole number of files, not {n_files!r}")
    return n_files

#: Prompt v2's system block, verbatim. `{lang_name}` is filled by `str.replace` and never by `str.format`: the block's JSON
#: example is full of braces.
SYSTEM_TEMPLATE = """You write one line of a repository's change diary. You are given a merged pull request: its title, its description, the list of changed files with lines added/removed, and an excerpt of the diff (the files with the most changed lines; for changes of more than 60 files, a sample spread across the directories; the excerpt may be cut off).

Reply with ONLY a JSON object, no other text:
{"summary": "<one sentence>", "kind": "<feat|fix|docs|other>"}

Rules for "summary":
1. Write it in {lang_name}.
2. One sentence, at most 30 words.
3. Say only what the diff and file list show. The title and description are hints: if they claim something the diff does not show, leave it out. Never speculate about why the change was made or what it is "meant" to do.
4. If the change has an effect a user of the software would notice, name that effect. Otherwise say plainly what was changed (for example, "Renames internal helpers in the billing module").
5. If the excerpt was cut off or the change is too large to summarise fully, describe only the part you can see and the dominant theme of the file list. Do not guess at the rest.
6. No marketing or evaluative words (improve, enhance, robust, seamless, powerful, better, cleaner, streamline, ...). State the change, not an opinion of it.
7. Do not repeat the title word for word; do not mention the author, the pull request number, or the file list verbatim.
8. When writing Turkish, use these terms: backend -> "arka uç", crawler -> "tarama botu", footer -> "alt bilgi", UI control -> "arayüz öğesi". Keep a technical term in English when Turkish has no settled word for it.

Rules for "kind":
- feat: adds user-visible capability.
- fix: corrects behaviour that was wrong (bug, crash, wrong output, security fix).
- docs: changes only documentation, comments or examples.
- other: everything else (refactor, tests only, CI, dependencies, build, formatting, version bumps).
A conventional-commit prefix in the title (feat:, fix:, ...) is a hint, not the answer; decide from the diff."""

#: The language the model is told to write in, by the console's language code. The codes are the ones `records.LANGS`
#: accepts (a test holds the two sets equal), and the names are English because the instruction around them is.
LANGUAGE_IN_ENGLISH = {
    "en": "English",
    "tr": "Turkish",
    "de": "German",
    "es": "Spanish",
    "fr": "French",
    "it": "Italian",
}


def system_text(lang: str) -> str:
    """The system prompt in the installation's language; a code this table does not know reads as English."""
    return SYSTEM_TEMPLATE.replace("{lang_name}", LANGUAGE_IN_ENGLISH.get(lang, LANGUAGE_IN_ENGLISH["en"]))


def _group_key(path: str, depth: int) -> str:
    parts = path.split("/")
    return "." if len(parts) == 1 else "/".join(parts[: min(depth, len(parts) - 1)])


def _by_changed_lines(patched: Sequence[diary.ChangedFile]) -> str:
    """Largest-changed file first, each whole (`--- {name}\\n{patch}\\n`), until the budget has under `ROOM_FLOOR` left."""
    out: list[str] = []
    used = 0
    for f in sorted(patched, key=lambda f: -(f.additions + f.deletions)):
        chunk = f"--- {f.filename}\n{f.patch}\n"
        room = EXCERPT_CHARS - used
        if room < ROOM_FLOOR:
            break
        if len(chunk) > room:
            chunk = chunk[:room] + _MARKER
        out.append(chunk)
        used += len(chunk)
    return "".join(out)


def _spread(patched: Sequence[diary.ChangedFile]) -> str:
    """A sample across the directories: the grouping descends a level while one group holds over `DOMINANT_SHARE` of the
    patched files (to `SAMPLE_DEPTH`), the groups go by total changed lines, and the files go round-robin, one per group
    per round, each chunk cut to its share of the budget."""
    depth = 1
    while True:
        groups: dict[str, list[diary.ChangedFile]] = {}
        for f in patched:
            groups.setdefault(_group_key(f.filename, depth), []).append(f)
        if max(len(g) for g in groups.values()) <= DOMINANT_SHARE * len(patched) or depth >= SAMPLE_DEPTH:
            break
        depth += 1
    for g in groups.values():
        g.sort(key=lambda f: -(f.additions + f.deletions))
    order = sorted(groups, key=lambda d: -sum(f.additions + f.deletions for f in groups[d]))
    cap = max(CHUNK_FLOOR, EXCERPT_CHARS // len(order))
    out: list[str] = []
    used = 0
    rank = 0
    while True:
        progressed = False
        for d in order:
            if rank >= len(groups[d]):
                continue
            progressed = True
            f = groups[d][rank]
            chunk = f"--- {f.filename}\n{f.patch}\n"
            if len(chunk) > cap:
                chunk = chunk[:cap] + _MARKER
            room = EXCERPT_CHARS - used
            if room < ROOM_FLOOR:
                return "".join(out)
            if len(chunk) > room:
                chunk = chunk[:room] + _MARKER
            out.append(chunk)
            used += len(chunk)
        if not progressed:
            break
        rank += 1
    return "".join(out)


def excerpt_of(files: Sequence[diary.ChangedFile], n_files: int) -> str:
    """The diff excerpt, at most `EXCERPT_CHARS` characters (plus one cut marker). `n_files` is the change's OWN count and
    decides the branch (largest-first up to `SAMPLE_FROM_FILES`, a sample over it); `files` is what was read of it, at most
    `FILES_READ`. A file with no patch, or an empty one, is not excerpted, and a change with none gives `""`.

    `n_files` must be a whole number: `None` or a negative one is `ValueError`, never read as 0 (the caller resolves a
    missing count before it asks, the row's own else the read's)."""
    _whole_count(n_files)
    patched = [f for f in files if f.patch]
    if not patched:
        return ""
    return _spread(patched) if n_files > SAMPLE_FROM_FILES else _by_changed_lines(patched)


def user_text(*, lang: str, title: str, body: str, files: Sequence[diary.ChangedFile], n_files: int, additions: int,
              deletions: int) -> str:
    """The user message: title, description (cut), the file list (cut), and the excerpt, in E3's layout and wording.

    `n_files` must be a whole number: `None` or a negative one is `ValueError`, never read as 0 (the caller resolves a
    missing count before it asks, the row's own else the read's)."""
    _whole_count(n_files)
    listed = [f"{f.filename} +{f.additions} -{f.deletions}" for f in files[:FILE_LINES]]
    if n_files > len(listed):
        listed.append(f"... and {n_files - len(listed)} more files")
    cut = f"cut at {EXCERPT_CHARS:,} characters; \"[truncated]\" marks a cut"
    head = (f"Diff excerpt (a sample spread across the directories, most-changed files first within each, {cut}):"
            if n_files > SAMPLE_FROM_FILES else f"Diff excerpt (largest-changed files first, {cut}):")
    return (f"Language: {LANGUAGE_IN_ENGLISH.get(lang, LANGUAGE_IN_ENGLISH['en'])}\n\nTitle: {title}\n\n"
            f"Description (may be empty, may be cut at {BODY_CHARS:,} characters):\n{body[:BODY_CHARS]}\n\n"
            f"Files changed ({n_files} files, +{additions} -{deletions}):\n" + "\n".join(listed) + "\n\n"
            + head + "\n" + excerpt_of(files, n_files))


# --- the output: validation and language (Task 4) ----------------------------------------------------------------------

#: Where a reply can be wrong, in the order `parse` looks; the first one found is the one it names.
VIOLATIONS = ("not_json", "keys", "summary", "words", "sentences", "kind", "language")
#: A summary is at most this many whitespace-separated words (the prompt's own rule 2).
MAX_WORDS = 30
#: The kinds a reply may carry: the diary's own, minus `auto` (that one is the reader's to leave unset, never the model's).
_KINDS = tuple(k for k in diary.CHANGE_KINDS if k != "auto")
#: E3's terminator: sentence punctuation (and closing quotes or brackets) followed by whitespace and more text.
_TERMINATOR = re.compile(r"[.!?…。]+[\"')\]]*\s+\S")


@dataclass(frozen=True)
class Reply:
    """`parse`'s answer. `violation` is `None` when the reply is accepted, and then `summary` and `kind` are set; otherwise
    one of `VIOLATIONS` and both are `None`, because a reply that broke a rule is never partly used."""

    summary: Optional[str]
    kind: Optional[str]
    violation: Optional[str]


def _refused(violation: str) -> Reply:
    return Reply(None, None, violation)


def parse(text: str, lang: str) -> Reply:
    """Validate one model reply by E3's rules (`final_run.validate`) and by its language. NEVER repairs: a code fence, trailing
    prose or a cut-off reply is a violation and not something to strip, trim or truncate.

    Whitespace around the object is JSON whitespace, which `json.loads` accepts, and so did E3's validate; a summary that merely
    begins or ends with a newline is likewise accepted, because E3 looked for a newline after `strip()`. Where E3's rule and the
    plan's wording differed, E3's rule was kept."""
    try:
        obj = json.loads(text)
    except Exception:           # any text at all, including one that is not a string: the answer is the same
        return _refused("not_json")
    if not isinstance(obj, dict):
        return _refused("not_json")
    if set(obj) != {"summary", "kind"}:
        return _refused("keys")
    summary, kind = obj["summary"], obj["kind"]
    if not isinstance(summary, str) or not summary.strip():
        return _refused("summary")
    if len(summary.split()) > MAX_WORDS:
        return _refused("words")
    if _TERMINATOR.search(summary) or "\n" in summary.strip():
        return _refused("sentences")
    if not isinstance(kind, str) or kind not in _KINDS:
        return _refused("kind")
    if not language_ok(summary, lang):
        return _refused("language")
    return Reply(summary.strip(), kind, None)


#: Function words that belong to ONE of the six languages (`LANGUAGE_IN_ENGLISH`), compared whole and in lower case. A word
#: another of the six also spells is left out, which is why English "the" is here and "for"/"per"/"die"/"mit" are not;
#: `test_the_diary_summary_output.py` holds the lists disjoint. The few that stay although another of the six
#: spells them are in `KNOWN_OVERLAPS`, each with its reason.
FUNCTION_WORDS = {
    "en": frozenset("the and with from that this which when only also into its are have been instead than each".split()),
    "tr": frozenset("ve bir için ile bu olarak daha gibi kadar veya sonra önce yeni ancak olan tüm içinde".split()),
    "de": frozenset("der und nicht für wird werden wurde wurden ein eine einen einem einer auf bei nach dass sich auch nur noch "
                    "zum zur vom beim jetzt wenn aus über ohne von dem oder sind ist wie".split()),
    "es": frozenset("por como también cuando desde hasta ahora después antes pero esta este esto estos "
                    "estas unos unas donde mientras nuevo nueva".split()),
    "fr": frozenset("une dans avec sont été cette ces leur leurs après depuis comme afin chaque aussi ainsi lorsque "
                    "désormais maintenant nouveau nouvelle tous toutes sous donc mais".split()),
    "it": frozenset("gli che della delle dei degli nel nella nelle sul sulla sulle alla allo dalla dalle sono viene "
                    "vengono anche più dopo senza ogni questo questa questi queste tutti tutte nuovo nuova quando "
                    "mentre perché".split()),
}

#: Words kept in a list although another of the six also spells them, by word: (the other language, why it is kept anyway).
#: Kept because each is among the most frequent words of its own language and rare in a one-line change summary in the other.
KNOWN_OVERLAPS = {
    "ve": ("es", "Spanish 've' (sees) is rare in a change line; the Turkish conjunction is the commonest Turkish word there"),
    "der": ("tr", "Turkish 'der' (a verb form, 'says') is rare in a change line; the German article is among its commonest words"),
    "dem": ("tr", "Turkish 'dem' (a noun, 'brew') is rare in a change line; the German dative article is frequent"),
    "nur": ("tr", "Turkish 'nur' (radiance) is rare in a change line; German 'only' is frequent"),
    "pero": ("it", "Italian 'pero' (a pear tree) is rare in a change line; Spanish 'but' is frequent"),
    "are": ("it", "Italian 'are' (the unit of area) is rare in a change line; English 'are' is frequent"),
}

#: Letters that point at one language. Turkish `ö ü ç` are shared with German, French and others and never decide alone, and
#: neither does `è` (French and Italian); French `ç` and `è` count only beside another French letter (see `_letter_score`).
_LETTERS = {
    "tr": "şğıİ",
    "de": "ßä",
    "es": "ñ¿¡",
    "fr": "œê",
    "it": "òì",
}
_FRENCH_COMPANIONS = "œèê"

#: More than this share of a reply's letters outside the Latin script is not any of the six languages, whatever its words.
_MAX_FOREIGN_SCRIPT = 0.10
#: Code and paths are not language: a span in backticks, a token with a slash, a file name with a short lower-case extension, and
#: an identifier written outside backticks (a token with `_` in it, or a hyphenated one with no space around the hyphen).
_CODE = re.compile(r"`[^`]*`|[\w.~\-]*(?:/[\w.~*\-]*)+|[\w\-]+\.[a-z][a-z0-9]{0,5}\b|\S*_\S*|\S*\w-\w\S*")
_WORD = re.compile(r"[^\W\d_]+")


def _share_outside_latin(text: str) -> float:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if not unicodedata.name(c, "").startswith("LATIN")) / len(letters)


def _count(text: str, letters: str) -> int:
    """How many characters of `text` are one of `letters`, in either case (`İ` has no one-character lower case, so it is
    listed as it is)."""
    return sum(1 for c in text if c in letters or c.lower() in letters)


def _letter_score(lang: str, text: str) -> int:
    if lang == "fr":
        n = _count(text, _LETTERS["fr"])
        if _count(text, "ç") and _count(text, _FRENCH_COMPANIONS):
            n += _count(text, "çè")
        return n
    return _count(text, _LETTERS.get(lang, ""))


def language_scores(text: str) -> dict[str, int]:
    """Each of the six languages' score for `text`: its function words plus its own letters, counted in the text with code and
    paths removed (the NFC form, so a letter written as a base plus a combining mark counts as the letter)."""
    plain = _CODE.sub(" ", unicodedata.normalize("NFC", text))
    tokens = _WORD.findall(plain.replace("İ", "i").lower())
    return {code: sum(1 for t in tokens if t in words) + _letter_score(code, plain) for code, words in FUNCTION_WORDS.items()}


def language_ok(text: str, lang: str) -> bool:
    """Is `text` written in `lang`? At most `_MAX_FOREIGN_SCRIPT` of its letters may be outside the Latin script (a locale-file
    change legitimately names one CJK string); that share is computed over the WHOLE text, backtick spans included. Then each
    language is scored by `language_scores`, and the target is accepted when it scores at least every other language, and, for
    a target other than English, at least 1.

    A short line in Turkish with neither a listed word nor a Turkish letter is therefore refused; the caller asks again and at
    worst shows the title, which is the cost of not guessing. English has NO minimum, on purpose: a minimum would refuse short
    valid English with none of its listed words ("Bumps version to 1.2.3"), and real replies sit as low as one point. The price
    is that a Latin-script reply in a language outside the six (or one that scores nothing) asked for in English is not caught.
    A code the table does not know reads as English, as `system_text` does."""
    lang = lang if lang in FUNCTION_WORDS else "en"
    text = unicodedata.normalize("NFC", text)
    if _share_outside_latin(text) > _MAX_FOREIGN_SCRIPT:
        return False
    score = language_scores(text)
    return score[lang] >= max(score.values()) and (lang == "en" or score[lang] >= 1)


# --- the ledger's pure half: what was tried, and whether to try (Task 5) -----------------------------------------------

#: Why a change was not summarised, in the order `decide` looks, then the two the job finds after it has read the change.
#: A skip is a ledger row with this word in `reason`, so the words are the schema's vocabulary and are never reworded.
SKIP_REASONS = ("automatic", "not_installed", "pending", "blocked", "reviews_off", "ceiling_repository",
                "ceiling_installation", "no_files", "no_patch")
#: WHY A CHANGE WAITS AND IS NOT SKIPPED: every account's work runs on its own Anthropic key (step 6 of the own-key
#: program) and this account stores none. NOT IN `SKIP_REASONS` AND NEVER A LEDGER ROW, which is the
#: whole point: a skip settles a change for good (`settled`), and this change is owed its sentence the day the key is
#: stored. The queue writes nothing for it (`diary_summary_job.queue_summary`), so the hourly catch-up offers it again once
#: the key exists; a job already queued waits rather than spend the operator's key (`diary_summary_job.summarise_change`).
WAITS_FOR_KEY = "no_key"
#: The outcomes that end a change's story: a sentence was written, the reply could not be used on the second try, or the
#: change was skipped for a reason. `error` is a record and never settles, so a requeue tries again.
_SETTLING = ("ok", "refused", "skipped")


@dataclass(frozen=True)
class Call:
    """One ledger row, as `settled` reads it. `attempt` is 1..N for a model call, 0 for a skip and -1 for the `error` row."""

    attempt: int
    outcome: str
    reason: Optional[str]


def settled(calls: Sequence[Call]) -> bool:
    """Is there nothing left to try for this change? True when any call is `ok`, `refused` or `skipped`, or the model calls
    (attempt 1 and up) reach `diary.SUMMARY_CALLS`. The `error` row (attempt -1) is ignored: a requeue re-reads the ledger,
    finds no settlement and tries again."""
    if any(c.outcome in _SETTLING for c in calls):
        return True
    return sum(1 for c in calls if c.attempt >= 1) >= diary.SUMMARY_CALLS


@dataclass(frozen=True)
class Facts:
    """What `decide` reads. `status` is the installation's stored status, `None` for no live installation;
    `backfill_in_*` are `diary_store.backfill_calls`' two counts."""

    status: Optional[str]
    reviews_off: bool
    backfill_in_repository: int
    backfill_in_installation: int
    #: The one gate's answer for this account (`records.held_back` is `no_key`): it stores no Anthropic key of its own.
    keyless: bool = False


@dataclass(frozen=True)
class Decision:
    summarise: bool
    reason: Optional[str]


def decide(facts: Facts, *, source: str, automatic: bool) -> Decision:
    """The single gate before a call. Precedence is `SKIP_REASONS`' order over its first seven entries.

    THE STATUS GATE IS ONE EXPRESSION: `None` is `not_installed`, `pending` and `blocked` are themselves, and any other status
    than `allowed` (an unknown or future one) reads as `blocked`, so a status added later fails closed. The ceilings apply to a
    backfill only; a live change is never refused for what a backfill spent. `no_files` and `no_patch` are not decided here:
    the job writes them after it has read the change."""
    if automatic:
        return Decision(False, "automatic")
    if facts.status is None:
        return Decision(False, "not_installed")
    if facts.status == "pending":
        return Decision(False, "pending")
    if facts.status != "allowed":
        return Decision(False, "blocked")
    # AFTER THE STATUS AND BEFORE EVERY CEILING: a keyless account is owed every change's sentence once it stores a key, so nothing about this change or its repository is decided yet (`WAITS_FOR_KEY`).
    if facts.keyless:
        return Decision(False, WAITS_FOR_KEY)
    if facts.reviews_off:
        return Decision(False, "reviews_off")
    if source == "backfill":
        if facts.backfill_in_repository >= diary.SUMMARY_CEILING_PER_REPOSITORY:
            return Decision(False, "ceiling_repository")
        if facts.backfill_in_installation >= diary.SUMMARY_CEILING_PER_INSTALLATION:
            return Decision(False, "ceiling_installation")
    return Decision(True, None)
