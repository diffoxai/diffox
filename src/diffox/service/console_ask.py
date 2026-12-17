"""WHAT IS LEFT HERE (2026-12-11). The pages this module drew for the customer left with the console this server drew; the
console is the build `console_files` serves. An answer's blocks, citations and excerpt as the API words them
(`answer_blocks`, `cited_sources`, `excerpt`), and a question's failure codes. The paragraphs below were written for the
pages, and describe what those decisions were made for.

The console's questions on the page (build plan part 1, "Sor"; the design of 2026-11-14 for the box): the box a
question is typed in — on the opening page (`console_home.hero`), over a person's list of conversations and under a
conversation as its follow-up — a conversation's page, the list, and an answer drawn from its Markdown with its citations as
numbered marks.

WHAT AN ANSWER LINKS IS WHAT THE JOB FOUND IN THE TREE (`look.ask.cited`, stored as `console_questions.cited`): a code span
is a numbered mark only when it is a citation the job confirmed, and a commit is a link only when it is one of the change
list's. Everything else of the answer is text, escaped where it stands, with the little Markdown the system prompt allows
(inline code, bold, short lists).

THE PAGE NAMES NO PRICE AND NO BALANCE: a question draws from the account's balance, which the
opening page and Ödeme show. A question that could not be answered says so, in words that do not blame the reader, and asks
them to ask again.

A LEAF: it imports `kit`, `fmt`, `language`, `sprite` and `ask_store`'s rows; every value arrives as an argument.
"""
from __future__ import annotations

import re
import urllib.parse
from typing import Optional

from diffox.look.ask import SHA_WORD
from diffox.service.ask_store import FAILED, Question
from diffox.service.own_key import KEY_MISSING_WORD, KEY_NO_CREDIT_WORD, KEY_REFUSED_WORD


_ITEM = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)])\s+")
_ORDERED = re.compile(r"^\s*\d{1,2}[.)]\s+")
_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
#: A parenthesis that holds only numbered marks (and the separators between them) loses its brackets: "(1, 2)" reads "1, 2".
#: Read on the line's spans as tokens (`_MARKS_ONLY_TOKENS`), the rule this was on the drawn markup.


def _blob(repo: str, sha: str, source: dict) -> str:
    """The source's lines on GitHub at the commit the answer read."""
    path = urllib.parse.quote(source["path"])
    lines = (f"#L{source['start']}" if source["start"] == source["end"]
             else f"#L{source['start']}-L{source['end']}")
    return f"https://github.com/{repo}/blob/{sha}/{path}{lines}"


#: A citation's place in a line while `_unbracketed` reads it, and every other span's: `\x00`, which `answer_blocks` takes out
#: of the text first, so no text can spell one.
_TOKEN = re.compile(r"\x00([co])(\d+)\x00")
_MARKS_ONLY_TOKENS = re.compile(r"\((\s*(?:\x00c\d+\x00[\s,;]*)+)\)")


def _unbracketed(spans: list) -> list:
    """`spans` with every parenthesis that holds only citation marks and the separators between them unbracketed, as
    the page's rule read the drawn line: "(1, 2)" reads "1, 2". Read on a string in which each span but text is a token, so
    the rule is the regular expression it always was, and a bold span's own spans are read on their own (a parenthesis does
    not open in one and close in the other)."""
    line = "".join(span["text"] if span["t"] == "text" else f"\x00{'c' if span['t'] == 'cite' else 'o'}{i}\x00"
                   for i, span in enumerate(spans))
    line = _MARKS_ONLY_TOKENS.sub(lambda m: m.group(1).strip(" ,;"), line)
    out: list = []
    pos = 0
    for m in _TOKEN.finditer(line):
        if m.start() > pos:
            out.append({"t": "text", "text": line[pos:m.start()]})
        out.append(spans[int(m.group(2))])
        pos = m.end()
    if pos < len(line):
        out.append({"t": "text", "text": line[pos:]})
    return out


def answer_blocks(text: str, cited: Optional[dict], *, repo: str, head_sha: Optional[str]) -> list:
    """THE ANSWER AS DATA, which today's page draws (`answer_html`) and the API answers: paragraphs (`lines`, each a list of
    spans) and lists (`ordered`, `items`), from its lines; each code span either a citation (`cite`, numbered, linking the
    lines it cites: `cited["sources"]`, by the text the answer wrote, and only at a known commit), a commit (`commit`,
    linking GitHub: `cited["commits"]`, the one a hex word begins) or code; `**bold**` as a `bold` span that holds its own;
    and every other character as text, never markup. A parenthesis of citation marks alone loses its brackets.

    THE RULES ARE THE PAGE'S, line for line: a blank line closes a paragraph or a list; an item (`-`, `*`, `•` or `1.`)
    closes a paragraph, and the first one says whether the list is numbered; an indented line under an item continues it;
    any other line closes a list and joins the paragraph, its lines kept apart."""
    cited = cited or {}
    sources = cited.get("sources") or []
    # A BARE `:12` IS NOT MARKED: it names the file cited before it, so one spelling can mean two files in one answer.
    written = {w: n for n, s in enumerate(sources, 1) for w in s.get("written") or () if not w.startswith(":")}
    commits = cited.get("commits") or []

    def span(code: str) -> dict:
        n = written.get(code.strip())
        if n is not None and head_sha:
            source = sources[n - 1]
            return {"t": "cite", "n": n, "path": source["path"], "start": source["start"], "end": source["end"],
                    "url": _blob(repo, head_sha, source)}
        word = code.strip().lower()
        if SHA_WORD.fullmatch(word):
            hits = [c for c in commits if c.startswith(word)]
            if len(hits) == 1:
                return {"t": "commit", "text": code, "sha": hits[0], "url": f"https://github.com/{repo}/commit/{hits[0]}"}
        return {"t": "code", "text": code}

    def expand(held: str, codes: list) -> list:
        out: list = []
        pos = 0
        for m in re.finditer(r"\x00(\d+)\x00", held):
            if m.start() > pos:
                out.append({"t": "text", "text": held[pos:m.start()]})
            out.append(codes[int(m.group(1))])
            pos = m.end()
        if pos < len(held):
            out.append({"t": "text", "text": held[pos:]})
        return out

    def inline(line: str) -> list:
        codes: list = []

        def hold(m: re.Match) -> str:
            codes.append(span(m.group(1)))
            return f"\x00{len(codes) - 1}\x00"

        held = _CODE.sub(hold, line.replace("\x00", ""))
        out: list = []
        pos = 0
        for m in _BOLD.finditer(held):
            out.extend(expand(held[pos:m.start()], codes))
            out.append({"t": "bold", "spans": _unbracketed(expand(m.group(1), codes))})
            pos = m.end()
        out.extend(expand(held[pos:], codes))
        return _unbracketed(out)

    blocks: list = []
    para: list = []
    items: list = []
    ordered = False

    def close() -> None:
        nonlocal ordered
        if para:
            blocks.append({"type": "paragraph", "lines": [inline(x) for x in para]})
            para.clear()
        if items:
            blocks.append({"type": "list", "ordered": ordered, "items": [inline(x) for x in items]})
            items.clear()
            ordered = False

    for raw in (text or "").splitlines():
        line = raw.rstrip()
        if not line.strip():
            close()
        elif _ITEM.match(line):
            if para:
                close()
            if not items:
                ordered = bool(_ORDERED.match(line))
            items.append(_ITEM.sub("", line, count=1))
        elif items and raw[:1] in (" ", "\t"):
            items[-1] += " " + line.strip()
        else:
            if items:
                close()
            para.append(line.strip())
    close()
    return blocks


def cited_sources(cited: Optional[dict], *, repo: str, head_sha: Optional[str]) -> list:
    """The numbered sources under an answer, each `{n, path, start, end, url}` linking its lines at the commit read; none
    when it cites none, or when the commit it read is not known (a link needs one)."""
    sources = (cited or {}).get("sources") or []
    if not head_sha:
        return []
    return [{"n": n, "path": s["path"], "start": s["start"], "end": s["end"], "url": _blob(repo, head_sha, s)}
            for n, s in enumerate(sources, 1)]


def excerpt(cited: Optional[dict]) -> Optional[dict]:
    """The first source's lines as the job kept them (masked), `{path, start, end, lines: [{n, text, cited}]}`, a line
    `cited` where the first source names it; `None` when there are none."""
    cited = cited or {}
    code, sources = cited.get("code"), cited.get("sources") or []
    if not code or not code.get("lines") or not sources:
        return None
    first = sources[0]
    return {"path": code["path"], "start": code["start"], "end": code["end"],
            "lines": [{"n": n, "text": t, "cited": first["start"] <= n <= first["end"]} for n, t in code["lines"]]}


#: Why a question was not answered, as both consoles name it (`failure_code`): Anthropic refused the account's key, its
#: account is out of credit, the account stored no key when it ran, the repository could not be read, or anything else.
KEY_REFUSED, KEY_NO_CREDIT, KEY_MISSING, REPOSITORY_UNREADABLE, OTHER = (
    "key_refused", "key_no_credit", "key_missing", "repository_unreadable", "other")


def failure_of(error: Optional[str]) -> str:
    """The reason a stored code word (`Question.error`) names: the decision `_not_answered` words and the API answers. A
    question that shows not answered with no word at all (its job ended without writing one) is `OTHER`."""
    return {KEY_REFUSED_WORD: KEY_REFUSED, KEY_NO_CREDIT_WORD: KEY_NO_CREDIT, KEY_MISSING_WORD: KEY_MISSING,
            "clone": REPOSITORY_UNREADABLE, "empty": REPOSITORY_UNREADABLE}.get(error or "", OTHER)


def failure_code(q: Question) -> Optional[str]:
    """Why a question shows not answered (`FAILED`, `failure_of`), `None` for one that was answered or is still being
    answered."""
    return failure_of(q.error) if q.shown == FAILED else None
