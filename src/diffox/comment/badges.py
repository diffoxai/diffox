"""The line that labels a finding — its severity and its agent — on both surfaces that
show one, and the roster of agent names it is drawn from.

ONE RENDERER FOR THE SUMMARY AND FOR THE INLINE COMMENT. Two would drift, and the
drift would be a reader meeting one finding described two ways in one pull request.
"""
from __future__ import annotations

from typing import Any, Callable

from diffox.comment.i18n import t
from diffox.comment.untrusted import md_text
from diffox.models import Severity
from diffox.lens_roster import ROSTER, failure_label
from diffox.look.labels import LENS_PREFIX, is_unit_label

#: The two facts a reader sorts by, as TEXT. Both were already on this surface — the
#: severity as an emoji, the lens as `<code>` inside the fold title — so the label RENDERS
#: them and does not add them.
#:
#: THE WORD IS THE CLASS AND THE MARK IS THE GRADATION. The label says the class the verdict
#: heading and the merge box count — Critical, Warning, Suggestion since 2026-10-23 (`x.sev_*`,
#: one word per class on every surface); the mark keeps the distinction the class marks make (`summary._SEVERITY_MARK`,
#: which also keeps their history).
#: A label with a word of its own would put a second severity language on one comment about
#: one finding.
#: THE LENS ENGINE'S LENS TITLES, GIVEN NAMES A READER CAN USE. The stored rows' `lens_yields` and
#: `lens_skipped` keyed on `lens.title or lens.key` (`hunt/ensemble.py`, until the engine went on
#: 2026-11-24), so the titles below are the join key itself and not a paraphrase of one.
#: `lens_failures` keyed on `lenses.failure_label` (now `lens_roster.failure_label`) — the title
#: WITH the key, because a key names several lenses — and `agent_of` is what reads that back to a
#: title; a reader of this table joins through it rather than on the recorded string.
#:
#: WHY RENAME AT ALL. "14 mercek" is engine vocabulary on a customer surface — the class
#: this comment has already deleted four times (the benchmark figures, `review_id`, the
#: model name, the signature). It tells a reader nothing about what was examined, which is
#: the one question this section exists to answer.
#:
#: X SAYS THE JOB, not the category. The memorable ones name the MECHANISM — `Blast Radius`
#: is "where else does this break", `Hot Path` is "what got expensive where it matters",
#: `Safety Net` is "do the tests still hold", `Broken Promise` is "the prose claims what the
#: code does not do". A category label is safe and forgettable.
#:
#: NOT TRANSLATED, in any language. A brand that changes with the locale is not a brand,
#: and keeping the names out of the i18n tables halves that surface. Each agent's description
#: (`a.*`) was the translated half, for the placeholder's roster, until that roster went with the
#: lens engine (2026-11-25); the tuple lost its key with it.
#:
#: 🔴 ONE VOCABULARY, 2026-09-05. This table lived in `summary.py` and fed the
#: placeholder's roster and the console's Settings list, while the shield on every
#: inline comment said the lens TITLE (`Cross-File Contracts`) — or, on a Turkish
#: installation, a translated title. So a customer met `Blast Radius Agent` in the
#: roster, `Cross-File Contracts` on the finding, and had to work out for themselves
#: that the switch in Settings for the one was the other. The table moved here, where
#: the shield is drawn, so the three surfaces read one name.
#: THE SECOND ELEMENT IS THE MARK, and it is in the tuple rather than in a second
#: dictionary because a tuple cannot be written without one: a parallel `{name: mark}`
#: map could be missing an entry and would need a test to notice. The roster is the
#: product's own claim about itself, so the seventeen lines stay and the marks make
#: them scannable.
#:
#: 🔴 CHOSEN AGAINST THE SIZE THEY ARE USED AT, 16px in a list item, which is the reading
#: this project has already paid for once on its own logo. The first draft collided in
#: five places: `📏`/`📐` are both a straight-edge, `📄`/`📜` both a sheet, `🗄️`/`🗑️`
#: share a silhouette, `🕳️` renders as a dark blot and `🫙` reads as nothing. Each mark
#: here names the DEFECT and not a mood — `➗` is the wrong operator, `⭕` is the value
#: that is not there, `🐛` is the bug that came back.
#:
#: NOT TRANSLATED, like the names: a mark is part of the brand, not part of the
#: description.
AGENTS: dict[str, tuple[str, str]] = {
    "Logic & Correctness":        ("Logic Agent", "➗"),
    "Nullability":                ("Null Path Agent", "⭕"),
    "Concurrency":                ("Race Agent", "🔀"),
    "Silent Failure Hunter":      ("Silent Failure Agent", "🔇"),
    "Data Integrity & Migration": ("Data Integrity Agent", "💾"),
    "Security":                   ("Security Agent", "🔓"),
    "Cross-File Contracts":       ("Blast Radius Agent", "💥"),
    "Historical Regression":      ("Regression Agent", "🐛"),
    "Test Adequacy":              ("Safety Net Agent", "🥅"),
    "Performance":                ("Hot Path Agent", "🔥"),
    "Convention":                 ("Naming Agent", "🏷️"),
    "Prose vs Code":              ("Broken Promise Agent", "💬"),
    "Dead & Redundant":           ("Dead Code Agent", "🪦"),
    "Stale Contract":             ("Stale Contract Agent", "📜"),
    "Removed Behaviour":          ("Lost Behaviour Agent", "🗑️"),
    "Vacuous Test":               ("Empty Test Agent", "📭"),
    "Spec Compliance":            ("House Rules Agent", "📐"),
}

#: THE TEN CATEGORIES A LITE FINDING NAMES, each with the key of its word in the reader's language (E7). Literal keys and not
#: `"c." + category`, so that the i18n table's unused-key scan can see that each is read; the set is the measured schema's own
#: (`look/tools.SCHEMA`), and the two must move together: a category the schema gains without a word reaches a reader unnamed.
LITE_CATEGORIES: dict[str, str] = {
    "correctness": "c.correctness", "reliability": "c.reliability", "security": "c.security",
    "performance": "c.performance", "api": "c.api", "tests": "c.tests", "documentation": "c.documentation",
    "maintainability": "c.maintainability", "dependencies": "c.dependencies", "accessibility": "c.accessibility",
}


def lite_category(lens: Any) -> "str | None":
    """The category a lite finding's `lens` names — `security` for `lite:security`, whatever follows the prefix — or `None` for a
    lens that is not a lite one. The category may be one `LITE_CATEGORIES` does not know: that is a finding with a working-name
    lens and no word of ours for it, which no surface may print (`badges`, `agent_of`).

    THE PREFIX IS `look/labels.LENS_PREFIX`, read from where it is written and not copied, so the gate that recognises a lite
    lens and the writer that makes one search the same set."""

    if isinstance(lens, str) and lens.startswith(LENS_PREFIX):
        return lens[len(LENS_PREFIX):]
    return None


def category_word(category: str, lang: "str | None") -> "str | None":
    """The word of ours for a lite category in `lang`, or `None` for one nobody named. THE ONE PLACE A CATEGORY BECOMES A WORD:
    the badge on a pull request (`badges`) and the name every console and operator page gives the finding (`agent_of`) both read
    it, where each used to write `t(LITE_CATEGORIES[c], …) if c in LITE_CATEGORIES else …` by hand and one of them spoke English
    to a Turkish reader. `None` is not a word to print: no surface prints the raw category, which is the engine's value and, in
    the lens it came from, the pipeline's working name. `lang` is a code, or `None` for the language the render in progress
    speaks (`i18n.t`'s own rule)."""
    key = LITE_CATEGORIES.get(category)
    return None if key is None else t(key, lang)


def agent_of(lens: str, lang: str = "en") -> tuple[str, str]:
    """`(agent name, lens title)` for what a finding's `lens` holds — a lens KEY on an older
    row, a lens TITLE on one `records.finding_row` wrote since titles existed — or for what
    `usage.lens_failures` holds, the label a lens that raised is recorded under.

    A LITE LENS IS ASKED FIRST (`lite_category`): its category, never its raw value, in `lang`. NOTHING ELSE HERE IS
    TRANSLATED: an agent's name is a brand (`AGENTS`), so `lang` is read only for a category, and a surface that knows its
    reader's language passes it (`panel.lens_name`) where one that does not gets English.

    THREE SOURCES, IN ORDER, AND THE LAST ONE NEVER GUESSES:
    1. the roster's own `title` for a lens `key`, or for the `failure_label` of one of
       its lenses — `lens_roster.ROSTER`, the lens engine's roster as the stored rows name it:
       `report` emitted the key and the ensemble recorded the label;
    2. the agent NAME for that title, from `AGENTS`;
    3. the raw value, when no lens and no agent claims it. A lens added since the roster
       was written still renders its classification rather than a blank.
    Nothing at all reads `—`, the way a page prints a cell nobody filled.

    ONE FUNCTION FOR EVERY SURFACE THAT NAMES AN AGENT (plan 2, PF4, 2026-09-14): the shield
    on GitHub (`lens_label`), the customer's console and the operator's review page. It lived
    in `console.py` as `_agent_of`, where `panel.py` could not reach it (`console` imports
    `panel`), so the operator's review page printed the raw lens and Task 7 had to pass the
    function into the operator's review table (`panel.render_reviews`, retired 2026-11-01) by
    hand. This module imports nothing from the hosted service.

    Several lenses share the key `correctness` (`models.Finding.lens_title` says why), so one
    key stands for several agents and names the first roster title.
    """
    category = lite_category(lens)
    if category is not None:
        # A LITE FINDING HAS NO AGENT (E13) AND ITS LENS IS A WORKING NAME, which the raw-value source below would print as
        # `lite:security`. It is named by its category, in `lang` — the reader's, where a page knows it (`panel.lens_name`
        # hands it the panel's), English where nothing here does — and a category lite has no word for reads as nothing,
        # like an empty lens. The lens stays the title, which is the key the callers look `AGENTS` up by.
        return (category_word(category, lang) or "—"), lens
    title = next((title for key, title in ROSTER if key == lens), None)
    if title is None:
        # A DEAD LENS'S LABEL NAMES ITS OWN TITLE, and it is the only value that does when
        # several lenses share the key: read back through the function that wrote it.
        title = next((title for key, title in ROSTER if failure_label(key, title) == lens), lens or "—")
    named = AGENTS.get(title)
    return (named[0] if named else title), title


def lens_label(key: str) -> str:
    """The AGENT'S NAME for a lens, the same word the placeholder roster and the console
    Settings use — `Data Integrity Agent`, never `data_integrity` and never a category.

    🔴 THE BADGE SAID `correctness` AND `cross_file` TO A TURKISH INSTALLATION on
    2026-08-29, and the repair then was a per-language table of translated lens TITLES.
    That gave the finding a third name: the roster said `Blast Radius Agent`, the console
    said the same, and the shield said `dosyalar arası sözleşme`. A customer who wanted to
    quiet the agent behind a finding had nothing to match on. The translated table is
    gone (2026-09-05) and the shield says what the roster says.

    NOT TRANSLATED — see `AGENTS`. The severity shield beside it still is, because
    `blocking` is a word and `Race Agent` is a name.

    `agent_of`'s resolution, and nothing of its own: these three steps were written out here
    a second time until the consoles' copy moved in beside them. An empty key is no shield
    at all — `badges` draws the severity alone — where a page's cell reads `—`.
    """
    return agent_of(key)[0] if key else ""


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def review_has_agents(funnel: Any) -> bool:
    """Did the review this funnel records run agents? ASKED OF ITS OWN RECORD AND NOTHING ELSE — the one question every surface
    that speaks of ONE review on the console asks (the controller's ruling, round 2 of the agent-less words): its page's
    pill, notice, cards, details, and the operator's figures, findings and breakdown. Such a page
    names a review, not an arm, and the record keeps no arm: a lite repository on a today-arm account — this repository's own
    first lite reviews — and a command's ultra review on a lite account each read their own words.

    TWO ANSWERS (fix round 2): `units` a number is a review that read the change in units, the
    look (`look/pipeline.run_look`; the lite and ultra-lean pipelines until 2026-11-23, manifest v16) — no agents; anything else has them: `units: None`, as a lens review
    records it, and a record with no `units` at all, which is a review from before the key — and every review before manifest
    v16 ran on today's arms, because lite did not exist. The rare lite row whose `usage.json` could not be read reads today's
    words: the accepted cost of one reading. The pull request asked `arms.has_agents` of the review's arm instead, while the
    review ran, until 2026-11-25; it asks nothing now, because no review it writes has agents."""
    return not (isinstance(funnel, dict) and "units" in funnel and _is_number(funnel["units"]))


#: HOW MANY NAMES A LINE SPELLS OUT before it counts the rest (`named_list`).
NAMED_AT_MOST = 6


def named_list(names: "list[str]") -> str:
    """Names as a line says them: the first `NAMED_AT_MOST`, then how many more — `a, b, c, d, e, f +2`. The console's lists of
    files that could not be read; the pull request's incomplete line said it the same way until 2026-11-25."""
    shown = names[:NAMED_AT_MOST]
    return ", ".join(shown) + (f" +{len(names) - len(shown)}" if len(names) > len(shown) else "")


def lost_reading(failures: Any, funnel: Any, *, agents: bool,
                 name: "Callable[[str], str | None]" = lambda label: agent_of(label)[0]) -> "tuple[int, list[str]]":
    """What a review lost, `(how many, the names a reader is shown)`: THE ONE READING OF `lens_failures` for every surface that
    says it — the console's review pages (`panel.review_missed`, the reviews list, the review's details), over the records the
    lens engine and lite wrote. (The pull request's summary and the merge box said it of the review being published too, until
    2026-11-25: the look records nothing lost, and publishes whole or not at all.)

    A DEAD LITE UNIT IS ITS FILES, NEVER ITS LABEL. `lite unit <i>` is a working name; the funnel names the files each dead unit
    held under that label (`dead_unit_files`, written by a units pipeline), and those are what a reader is told. Any other entry
    with a label is an agent, named by `name` — `agent_of`'s name, which the console prints, unless the caller names agents its
    own way. An entry that is no `[label, reason]` pair is a failure nobody can name, and a truthy record that is no list is one
    such failure: counted, never printed, never "nothing failed".

    A UNIT'S LABEL IS NEVER A NAME, whatever `agents` says: a dead unit the record names no files for (`look/labels.
    is_unit_label`, the pipeline's own definition) is counted and not printed (fix round 1).

    COUNTED IN THE UNIT OF THE WORDS AROUND IT. `agents` is the surface's answer to "does this reader read of agents" —
    `review_has_agents` of the review's record. With
    agents, each entry counts once and a dead unit is still named by its files ("1 agent did not run" stays the entries the
    engine recorded). Without, the count is FILES ("{n} files could not be read") and an entry
    that is not a dead unit counts as one and is not named — its name is an agent's, which these words do not say. A dead unit
    whose record holds no file is still one thing lost, never zero."""
    if failures and not isinstance(failures, (list, tuple)):
        failures = [failures]
    record = funnel["dead_unit_files"] if isinstance(funnel, dict) and "dead_unit_files" in funnel else None
    record = record if isinstance(record, dict) else {}
    count, names = 0, []
    for item in failures or ():
        label = item[0] if isinstance(item, (list, tuple)) and len(item) == 2 and isinstance(item[0], str) else None
        files = record[label] if label in record and isinstance(record[label], list) else None
        if files is not None:
            files = [str(path) for path in files]
            names += files
            count += 1 if agents else (len(files) or 1)
            continue
        count += 1
        named = name(label) if agents and label is not None and not is_unit_label(label) else None
        if named:
            names.append(named)
    return count, names


#: THE CUSTOMER'S THREE SEVERITY KEYS, in the order a filter offers them: the stored and URL spelling of the three classes,
#: never printed. A reader meets each as its class word in their language — Critical, Warning, Suggestion since 2026-10-23
#: (`x.sev_blocking`, `x.sev_minor`, `x.sev_suggestion`: `INFO` is a suggestion on every arm since 2026-10-21) — on the shield, in
#: the consoles' chips, pills and counts (`kit.class_word`) and in the merge box's count. The keys kept their spelling when
#: the words changed, because a reader's `?severity=` and the rows already stored are spelled this way.
BLOCKING, MINOR, SUGGESTION = "blocking", "minor", "suggestion"
SEVERITY_WORDS = (BLOCKING, MINOR, SUGGESTION)


def is_blocking(severity: "str | None") -> bool:
    """Whether an rdjson severity reads as `blocking`: `ERROR`, and nothing else.

    THE LINE IS DRAWN HERE AND READ EVERYWHERE (plan 2, task 8b, 2026-09-15). The engine's four
    words reach rdjson's three through `harness/report._RD_SEVERITY` — `critical` and `high`
    both become `ERROR`, what `-fail-level=error` stops a merge for — and this is the one place
    that says which of the three blocks. The shield below, the verdict (`summary.verdict_head`,
    the summary's heading), the merge box's `serious` in the hosted service and the consoles'
    `blocking` (`severity_word`) all read it. Each of them used to write it out by hand,
    `panel.severity_word` included.
    """
    return severity == "ERROR"


def is_suggestion(severity: Any) -> bool:
    """Whether an rdjson severity reads as `suggestion`: neither `ERROR` nor `WARNING`, which is `INFO` and every value no mark
    names — `badges` has always drawn those with `INFO`'s mark (`summary._SEVERITY_MARK`), and the word follows the mark or one
    finding wears the suggestion's mark and is called minor.

    ONE RULE FOR THE SHIELD AND THE HEADING (`summary.verdict_head`): the three counts it prints are `is_blocking`, this, and
    what is left, so a finding is in exactly one of them and the heading cannot count a suggestion the badge called minor."""
    return not is_blocking(severity) and severity != "WARNING"


def severity_key(severity: Any) -> str:
    """A stored severity normalised the way the SQL normalises the column,
    `lower(btrim(f.severity))`: spaces trimmed — only spaces, which is all `btrim` trims — and
    lower-cased. `severity_word` reads this and `records.SEVERITY_WHERE` compares it, so the pill
    and the count cannot come to accept two different spellings of one value (fix round 1, M1)."""
    return "" if severity is None else str(severity).strip(" ").lower()


def _severity_domain() -> tuple[str, ...]:
    """Every key `severity_word` reads, in one order: the engine's words (`models.Severity`),
    rdjson's — the marks `summary.held_severity` passes through — lower-cased, and the customer's
    two. A key outside it reads as nothing, so `held_severity`'s own wider trim cannot let in a
    spelling (`high\\n`) that the SQL's `btrim` would never match."""
    from diffox.comment.summary import _SEVERITY_MARK  # noqa: PLC0415 - summary imports this module

    return tuple(dict.fromkeys((*(severity.value for severity in Severity),
                                *(mark.lower() for mark in _SEVERITY_MARK), *SEVERITY_WORDS)))


def severity_word(severity: Any) -> str:
    """A stored severity as one of the customer's three keys — `blocking`, `minor` or `suggestion`, each printed as its class
    word in the reader's language (`kit.class_word`) — or `""` for a value nothing maps, which draws no pill.

    TWO VOCABULARIES REACH `findings.severity`. `records.finding_row` writes the capture's
    `finding.severity`, the ENGINE's word (`critical`, `high`, `medium`, `low`, as a real
    capture spells them), while older rows and fixtures hold the customer's own words, which
    pass through. The engine's word goes through `summary.held_severity` — `_RD_SEVERITY`,
    the table every published finding already went through — and then through `is_blocking`,
    so no page keeps a third table of its own.

    WHAT IT READS IS `severity_key`'s spelling of a key in `_severity_domain`, and nothing wider:
    `HIGH`, ` High `, `ERROR` and `Blocking` read as their words here and are counted by the SQL
    under the same words; `high\\n` is neither drawn nor counted.

    MOVED HERE FROM `panel.py` (task 8b), so that `records` and `metrics`, which `panel` imports,
    can build their SQL from the same function the pages read: `stored_severities` runs it to
    get the SQL's value sets. This module still imports nothing from the hosted service.
    """
    from diffox.comment.summary import held_severity  # noqa: PLC0415 - summary imports this module

    key = severity_key(severity)
    if key not in _severity_domain():
        return ""
    if key in SEVERITY_WORDS:
        return key
    rd = held_severity(key)
    return "" if rd is None else (BLOCKING if is_blocking(rd) else SUGGESTION if is_suggestion(rd) else MINOR)


def stored_severities(word: str) -> tuple[str, ...]:
    """Every key `severity_word` reads as `word` — the set a SQL count or filter compares
    `lower(btrim(f.severity))` against (`records.SEVERITY_WHERE`), so a chip counts the rows its
    pill names.

    BUILT, NEVER TYPED: `severity_word` run over `_severity_domain` — the engine's words, which
    `records.finding_row` writes from the capture; rdjson's, which no writer stores but the word
    function reads; and the customer's own words, so a row written in them still counts.

    A WORD THAT IS NOT A CUSTOMER WORD RAISES. `severity="high"` is how the records API was
    called before the words were translated, and an empty set would answer "0 held", which reads
    exactly like an account holding nothing.
    """
    if word not in SEVERITY_WORDS:
        raise ValueError(f"not a severity word: {word!r} — a filter takes one of {SEVERITY_WORDS}")
    return tuple(key for key in _severity_domain() if severity_word(key) == word)


def badges(row: dict, lang: "str | None" = None) -> str:
    """The severity and the agent for one finding, as one line of plain markdown.

    🔴 IT WAS TWO SHIELDS.IO IMAGES UNTIL 2026-09-21, and the summary had already given its
    own up for every reason that applies here: an image through GitHub's camo proxy is
    absent for a reader who blocks images or reads by mail, and the day shields.io is down
    it is a broken-image icon on every finding (`summary._summary_section`, 2026-09-05).
    Here it was also two requests per finding to a third party and 7.0% of the inline
    bytes, measured over six pull requests.

    AND THE COLOUR HAD DRIFTED FROM THE SUMMARY IT SAT UNDER. `INFO` was a blue shield on
    the finding and 🟡 in the summary's table — one finding, two colours, one pull request,
    which is the drift this module's header exists to prevent. The mark is `summary`'s
    own, so the two surfaces now read one table.

    THREE WORDS FOR THREE MARKS (2026-10-21): Critical, Warning, Suggestion (the words since 2026-10-23), one under each of
    `summary._SEVERITY_MARK`'s marks — on every arm,
    because `INFO` is the engine's `low` whichever pipeline wrote it, and one word under two marks was the drift above again. A
    finding no mark names is drawn with `INFO`'s, and so is called what `INFO` is called (`is_suggestion`).

    A LITE FINDING NAMES ITS CATEGORY WHERE A LENS FINDING NAMES ITS AGENT (E7), in the reader's language and in plain words; its
    lens is a working name (`lite:<category>`) and no part of it but the category is ever printed.

    THE AGENT KEEPS ITS NAME, AND ONLY ITS NAME (2026-10-08, the comment from scratch,
    K11). The name is a brand and is not translated (`AGENTS`), and it is what a reader
    needs: a 👎 here turns that agent down, and the switch in Settings carries the same
    name. The roster's description (`a.*`) rode beside it from 2026-09-21 and said what the
    AGENT looks for on every finding it wrote — four times on one pull request — which the
    placeholder's roster and Settings already said once each.
    """
    from diffox.comment.summary import _SEVERITY_MARK  # noqa: PLC0415 - summary imports this module

    word = (t("x.sev_blocking", lang) if is_blocking(row["severity"])
            else t("x.sev_suggestion", lang) if is_suggestion(row["severity"]) else t("x.sev_minor", lang))
    out = f"{_SEVERITY_MARK.get(row['severity'], _SEVERITY_MARK['INFO'])} **{word}**"
    category = lite_category(row["lens"])
    if category is not None:
        # A LITE FINDING NAMES ITS CATEGORY WHERE A LENS FINDING NAMES ITS AGENT (E7), in the reader's language and in plain
        # words. A category outside the ten has no word, and is NOT rendered raw — raw is the engine's value, and here also
        # the pipeline's working name: the badge is the severity alone, as a finding with no lens always was.
        word = category_word(category, lang)
        return out if word is None else f"{out} · {word}"
    label = lens_label(row["lens"])
    if not label:
        return out
    named = AGENTS.get(agent_of(row["lens"])[1])
    if named is None:
        # A LENS NOBODY NAMED renders its raw value, which is the engine's and not ours —
        # so it goes through `md_text` like every other string this surface did not write.
        return f"{out} · {md_text(label)}"
    name, mark = named
    return f"{out} · {mark} {name}"
