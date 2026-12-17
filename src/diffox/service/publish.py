"""Reading the publish command — and nothing is published from anywhere.

THE PULL REQUEST'S DOOR RETIRED ON 2026-09-23, AND THE CONSOLE'S BUTTON WITH THE HELD FINDINGS' LEAVING THE CUSTOMER'S
PAGES. `parse_command` stays, because `webhook.route_of` must still recognise the command a summary posted before that
day teaches — unrecognised, the same words are a mention, and a mention buys a paid review. `handler._publish_command`
answers it and publishes nothing; the function that once put a held finding on the pull request is deleted, so no
caller is left that could.

THE SECOND WORD A MENTION CAN CARRY IS A PRODUCT, NOT A VERB: `asks_for_ultra` reads
`@diffoxai ultra review` with the publish command's own normalisation, so the two cannot
disagree about what "follows the mention". AND ONE VERB THAT SPENDS NOTHING: `asks_to_resolve`
reads `@diffoxai resolve` the same way (2026-12-04).
"""
from __future__ import annotations

import re
from typing import Optional

#: THE COMMAND IS ONE WORD, IN ENGLISH, in every language the site speaks. A bot command
#: is an identifier and not prose: this product does
#: not translate code, file names or its agents' names ("a brand that changes with the
#: locale is not a brand", `comment/badges.py`), the ecosystem around it is English to a
#: word (`@dependabot rebase`, `@renovate recreate`), and a mixed team must not end up
#: with two vocabularies for one action on one pull request. The SENTENCE that taught it —
#: the fold's, until it left the pull request on 2026-09-23 — was in the reader's
#: language; the command inside its code span was not.
#:
#: THE OTHER SPELLINGS ARE STILL ACCEPTED AND NO LONGER ADVERTISED. Dropping them would
#: not make `@diffox yayınla 2` an error — it would make it a MENTION, which buys a paid
#: review for a comment that asked to publish. Tolerated, so nobody pays for a word.
_VERBS = ("publish", "publish-all", "yayınla", "yayinla", "veröffentlichen",
          "veroeffentlichen", "publier", "publicar", "pubblica")
#: 🔴 AND `all` MUST BE THE FIRST WORD AFTER THE VERB. It used to be enough for one of
#: these to appear ANYWHERE in the line, so `@diffox publish 2 — tout de suite` and
#: `@diffox publish 1, 2  # todos below` both published EVERY held finding instead of the
#: ones named — more comments on the pull request than were asked for, and a comment
#: cannot be taken back. `todo` is the most common word in a code comment there is.
_ALL = ("all", "hepsi", "tümü", "tumu", "alle", "tout", "tous", "todo", "todos", "tutti", "tutto")

#: `publish`, `/publish`, `publish-all`, `/publish-all` — a slash is optional because the
#: verdict grammar (`/fp`, `/fixed`) taught readers to type one, as in
#: `@diffox /publish-all`.
_COMMAND = re.compile(
    r"(?<![\w/])/?(" + "|".join(sorted(_VERBS, key=len, reverse=True)) + r")\b(?![\w-])",
    re.I | re.UNICODE)
#: What follows the verb, up to the end of the line: numbers, separators, or a word for
#: "all". Bounded to one line so a comment that quotes the fold under its command does not
#: read the table's own digits as a request.
_ARGS = re.compile(r"[^\n\r]*")

#: WHAT MAY STAND BETWEEN THE HANDLE AND THE WORD THAT FOLLOWS IT WITHOUT BEING PROSE. Anything else
#: between them is a sentence, and a sentence around a mention is a review request: `@diffox review
#: this before I publish it`.
#:
#: 🔴 A NEWLINE AND AN ASTERISK ARE NOT PROSE, AND EACH BOUGHT A PAID REVIEW. `@diffox`, Enter,
#: `publish 2 5` is how a reader writes a command they thought about — GitHub's textarea sends `\r\n` —
#: and `@diffox **publish** 2` is Markdown emphasis, not a sentence. Both parsed as `None` while
#: `_mentions_us` stayed true, so `route_of` fell through to `KIND_MENTION` and cloned the repository for
#: a comment asking to publish findings already paid for. `_` is deliberately NOT in this set: `_publish`
#: is refused by `_COMMAND`'s own `(?<![\w/])` lookbehind, where an underscore is a word character.
_BETWEEN = " \t\r\n:,-–—*"

#: THE PRODUCT A MENTION CAN NAME: `@diffoxai ultra review` (the design's §3, 2026-10-05). One word, the
#: product's own name, and the same word in every language for `_VERBS`' reason. A slash is optional for
#: `_COMMAND`'s; `ultra-fast`, `ultrasound` and `ultra_review` are other words, and `ultra?` is a question
#: about the product rather than a request for it.
_ULTRA = re.compile(r"(?<![\w/])/?ultra\b(?![\w-])(?!\s*\?)", re.I)

#: THE COMMAND THAT CLOSES DIFFOX'S OWN THREADS: `@diffoxai resolve` (2026-12-04). One word, in English, for
#: `_VERBS`' reason; a slash is optional for `_COMMAND`'s. `resolved`, `resolve-all` and `_resolve` are other words, and
#: stay what they were before the command existed: a mention. NO `?` EXCEPTION, unlike `_ULTRA`'s: a question there is
#: answered with the cheaper review, and here the reading that is not the command is the one that buys a review.
_RESOLVE = re.compile(r"(?<![\w/])/?resolve\b(?![\w-])", re.I)

#: A line that opens or closes a fenced code block, and a line of a block quote (CommonMark: up to three
#: spaces of indentation before either mark) — and a line indented PAST that, by four columns or a tab:
#: the indentation an indented code block has, and one a continuation line may have too. `_own_words` says
#: which is which.
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_QUOTE = re.compile(r" {0,3}>")
_INDENTED = re.compile(r" {4}| {0,3}\t")
#: An ATX heading (up to three spaces, one to six `#`, then a space, a tab or the line's end): after one, an
#: indented line starts a code block rather than continuing a paragraph.
_HEADING = re.compile(r" {0,3}#{1,6}(?:[ \t]|$)")
_TICKS = re.compile(r"`+")


#: What a reader types AROUND the word they mean: a sentence's full stop, the backticks
#: and quotes a Markdown habit adds, the `#` in front of a row number.
_AROUND = "`'\"#.!?()[]:,;"


def _typed(word: str) -> str:
    """One word as the reader meant it, with the punctuation around it taken off.

    🔴 ONE NORMALISATION FOR BOTH PATHS, and the two were different for one release. The
    word for "all" had its full stop stripped and a NUMBER did not, so `@diffox publish 2.`
    — a reader ending a sentence — parsed as no numbers at all and answered with the usage
    line, and `@diffox publish 2 5.` published #2 and dropped #5 SILENTLY, because a
    command that published everything it recognised says nothing.
    """
    return word.strip(_AROUND)


class Command:
    """What a comment asked for: `all`, or a list of numbers — the fold's, while there was
    one.

    NOTHING ACTS ON EITHER since the door retired (2026-09-23): `webhook.route_of` asks
    only whether a command was typed, and `handler._publish_command` answers every one
    with the same line. `numbers` is still ordered and deduplicated in the order typed, as
    the reply that named each one back needed.
    """

    __slots__ = ("everything", "numbers")

    def __init__(self, *, everything: bool = False, numbers: Optional[list] = None):
        self.everything = everything
        self.numbers = list(numbers or [])

    def __eq__(self, other):
        return (isinstance(other, Command) and other.everything == self.everything
                and other.numbers == self.numbers)

    def __repr__(self):
        return f"Command(everything={self.everything!r}, numbers={self.numbers!r})"


def _after_mention(text: Optional[str], mention: Optional[str]) -> Optional[str]:
    """What a comment says after its FIRST mention of the App, or `None` when it carries none.

    FAILS CLOSED ON AN UNKNOWN HANDLE, exactly as `webhook._mentions_us` does and for the same reason:
    with no handle configured nothing is a mention, so nothing is a command either."""
    if not text or not isinstance(text, str) or not mention:
        return None
    handle = mention.lstrip("@")
    if not handle:
        return None
    at = re.search(r"(?<![A-Za-z0-9_-])@" + re.escape(handle) + r"(?![A-Za-z0-9_-])",
                   text, re.I)
    return None if at is None else text[at.end():]


def _leading(pattern: "re.Pattern[str]", rest: str) -> "Optional[re.Match[str]]":
    """`pattern`'s first match in what follows the mention, when nothing but `_BETWEEN` stands before it."""
    found = pattern.search(rest)
    if found is None or rest[:found.start()].strip(_BETWEEN):
        return None
    return found


def _without_code_spans(line: str) -> str:
    """One line with its inline code spans taken out. A span opens at a run of backticks and closes at the
    next run of the SAME length (CommonMark), so a run with no partner is ordinary text and stays."""
    runs = [found.span() for found in _TICKS.finditer(line)]
    kept, at, opener = [], 0, 0
    while opener < len(runs):
        start, end = runs[opener]
        closer = next((n for n in range(opener + 1, len(runs)) if runs[n][1] - runs[n][0] == end - start),
                      None)
        if closer is None:
            opener += 1
            continue
        kept += [line[at:start], " "]
        at, opener = runs[closer][1], closer + 1
    return "".join(kept) + line[at:]


def _own_words(text: str) -> str:
    """A comment without what it QUOTES and what it SHOWS AS CODE: block-quote lines, fenced code blocks and
    inline code spans. What is left is what the commenter said themselves.

    BY LINE, AND ONLY WHAT IS MARKED. A line is a quote when it starts with `>`; the unmarked line that
    Markdown would fold into the quote above it is read as the commenter's, because a command typed under a
    quote without a blank line is still somebody typing a command. A fence closes on a run of its own mark
    at least as long as the one that opened it, and one that never closes runs to the end.

    A LINE INDENTED BY FOUR COLUMNS OR A TAB IS CODE WHERE MARKDOWN WOULD START A CODE BLOCK THERE: at the
    start of the comment, after a blank line, after a heading or a closed fence, and on the block's own next
    lines. Right under a line of text it continues that paragraph or list item — an indented code block
    cannot interrupt a paragraph — so GitHub shows it as text and a mention typed there is typed. (The first
    version took every indented line for code, and a mention typed right under a "Thanks!" asked for nothing.)
    Under a quote line it continues the quote in Markdown and is read as the commenter's, as an unindented
    line there is (above).

    What is left unread is what Markdown alone would decide: an indented line after a thematic break or an
    HTML block, and a paragraph indented under a list item after a blank line (which Markdown continues the item
    with), are read as code; a command typed that way asks for nothing, and typed again it does."""
    kept, fence, opens_code = [], None, True
    for line in text.splitlines():
        mark = _FENCE.match(line)
        if fence is not None:
            if (mark is not None and mark.group(1)[0] == fence[0] and len(mark.group(1)) >= len(fence)
                    and not line[mark.end():].strip()):
                fence = None
            # Every line inside a fence sets this and none of them is kept, so the value read is the one the CLOSING
            # line leaves: an indented line after a closed fence starts a code block.
            opens_code = True
        elif mark is not None:
            fence = mark.group(1)
        elif _QUOTE.match(line):
            # Not kept, and the line under it is read as the commenter's even when indented: Markdown continues the
            # quote there, and a command typed under a quote is still somebody typing one (the docstring's choice).
            opens_code = False
        elif _INDENTED.match(line) and opens_code:
            # Code, and `opens_code` is left as it is: the block's next indented line is code too.
            pass
        else:
            kept.append(_without_code_spans(line))
            opens_code = not line.strip() or bool(_HEADING.match(line))
    return "\n".join(kept)


def asks_for_ultra(text: Optional[str], *, mention: Optional[str]) -> bool:
    """Does this comment ask for a diffox ULTRA review: is `ultra` the first word after the first mention the
    commenter typed themselves.

    WHAT FOLLOWS THE WORD IS NOT READ, so `@diffoxai ultra` asks too; `@diffoxai ultra review` is the form
    the design writes down (§3).

    THE STRICT RULE, BECAUSE THIS IS THE DEARER REVIEW. The word must LEAD: `@diffoxai review this, not
    ultra-urgent`, `@diffoxai is ultra any good?` and `@diffoxai review ultra` are review requests that
    use the word, and each is answered with the review a plain mention buys — the cheaper reading of a
    comment that could be read two ways.

    AND IT MUST BE THE COMMENTER'S (`_own_words`). GitHub's "Quote reply" puts `> @diffoxai ultra review`
    above a "thanks", and a comment explaining the command shows it in a code span; neither is somebody
    asking, and each bought the dearer review while the whole comment was read. Neither is a MENTION either:
    `webhook._mentions_us` reads the same own words, so they ask for nothing. `parse_command` reads the whole
    comment, and is asked first.

    `webhook._comment_route` is this function's one caller, and what it decides is written to the job's
    `kind`; nobody downstream reads the comment again."""
    rest = _after_mention(_own_words(text) if isinstance(text, str) else None, mention)
    return rest is not None and _leading(_ULTRA, rest) is not None


def asks_to_resolve(text: Optional[str], *, mention: Optional[str]) -> bool:
    """Does this comment ask diffox to resolve its own open threads: is `resolve` the first word after the first
    mention the commenter typed themselves.

    `asks_for_ultra`'s rule, word for word: WHAT FOLLOWS THE WORD IS NOT READ (`@diffoxai resolve, thanks!` asks), the
    word must LEAD (`@diffoxai please resolve these` is a review request that uses it), and only the commenter's OWN
    WORDS count (`_own_words`) — a "Quote reply" of a comment that showed the command, or the command in a code span,
    asks for nothing.

    `webhook._comment_route` is this function's one caller, and what it decides is written to the job's `kind`
    (`states.KIND_RESOLVE`); nobody downstream reads the comment again."""
    rest = _after_mention(_own_words(text) if isinstance(text, str) else None, mention)
    return rest is not None and _leading(_RESOLVE, rest) is not None


def parse_command(text: Optional[str], *, mention: Optional[str]) -> Optional[Command]:
    """The publish command a comment carries, or `None`.

    FAILS CLOSED ON AN UNKNOWN HANDLE, exactly as `webhook._mentions_us` does and for the
    same reason: with no handle configured nothing is a mention, so nothing is a command
    either (`_after_mention`). The mention must be present AND the verb must follow it — `@diffox please
    publish` is a review request that happens to use the word, and answering it by
    publishing would post findings nobody asked for.

    `publish` WITH NOTHING AFTER IT IS A COMMAND, and an empty one — never a guess that a
    bare verb means "all", which was the direction that posts. It stays a command so that
    it reaches the retired door and not the mention rule.
    """
    rest = _after_mention(text, mention)
    if rest is None:
        return None
    # THE VERB MUST FOLLOW THE MENTION CLOSELY (`_BETWEEN` says what may stand between them, and what
    # each exception cost).
    verb = _leading(_COMMAND, rest)
    if verb is None:
        return None
    tail = (_ARGS.match(rest[verb.end():]) or [""])[0]
    if verb.group(1).lower() in ("publish-all",):
        return Command(everything=True)
    words = [_typed(w) for w in re.findall(r"[^\s,;]+", tail)]
    if words and words[0].lower() in _ALL:
        return Command(everything=True)
    numbers: list[int] = []
    for w in words:
        # `isdecimal`, NOT `isdigit`: `"²".isdigit()` is True and `int("²")` raises, and
        # this runs inside the webhook's route decision — one character in a comment
        # was a 500 that GitHub redelivered.
        if not w.isdecimal():
            continue
        n = int(w)
        if n > 0 and n not in numbers:
            numbers.append(n)
    return Command(numbers=numbers)
