"""Whether an earlier finding is fixed, asked of the reader seat at a later round (spec 2026-11-02, R4).

THE RULE: "fixed" is said when the next round CHECKS, not when the lines change. A finding whose
lines this head changed (`Earlier.owed_line`: `CHANGED` or `FILE_GONE`) is one question to Haiku 5.5 at effort `low`:
the finding as posted, the code it pointed at then, the file's diff to now, the file now, and the people's replies in
its thread. The answer is `fixed`, `still_present` or `unsure`; only `fixed` closes the thread.

THE PROMPT AND THE SCHEMA ARE THE MEASURED ONES
("v2"): evidence before verdict, the replies in the input. On the 35 hardest findings (file changed, problem still
there) it closed none, and it called 17 of 25 fixed findings fixed; v1, verdict before evidence and no replies, closed 4
of the same 35. Read as optimistic — v2 was written after reading v1's misses on those findings, and this repository
answers every finding where customers seldom do — so a thread a person reopens is a wrong close, and is watched.

ONE FIELD WAS ADDED, AFTER THE VERDICT: `reason`, one sentence in the review's language for the line the closed thread
gets. It is generated after the verdict and cannot move it; it was not in the measurement and is said so here. The
system prompt is the measured text, byte for byte (`test_the_fixed_check.py` holds it to the file's
hash), and the reason's instruction rides at the end of the user message.

RAISES NOTHING to its caller about the model: a dead or late call is `unsure`, which closes nothing.
"""
from __future__ import annotations

import difflib
import re
from typing import Callable, NamedTuple, Optional

from diffox.comment.i18n import LANGUAGE_IN_ENGLISH

#: The measured input's bounds (`m2_check_v2.py`): lines of the old code around the finding, the diff's length, the
#: whole file now up to this many characters and a window around the line past it.
AROUND_THEN, MAX_DIFF, MAX_NOW, AROUND_NOW = 30, 15_000, 30_000, 80
#: A reply's length, as the measurement kept it.
MAX_REPLY = 1_500
#: How long the round waits for every answer together; a late one is `unsure`. Inside `EARLIER_BUDGET_S`'s spirit: an
#: answer about an earlier finding is never worth the review it rides on.
DEADLINE_S = 40.0
FIXED, STILL, UNSURE = "fixed", "still_present", "unsure"

SYSTEM = """You check whether an earlier code-review finding still applies to the latest version of a pull request.

You are given the finding as it was posted, the code it pointed at when it was written (with line numbers), the diff
of that file between then and now, the file as it is now, and the replies people wrote under the finding.

FIRST write the evidence, THEN the verdict that follows from it.
- The evidence names what the current code does about the exact problem the finding describes, quoting the current
  code. If the problem is still there, say so plainly.
- Replies are what people said. A reply that explains why the code is left as it is means the problem is still there
  as far as the code goes. A reply that says something was fixed is a claim: check it against the current code.

Then one verdict, which must agree with your evidence:
- "fixed": the specific problem the finding describes is no longer present in the current code — the code was changed
  so that what the finding says would happen can no longer happen, or the code the finding is about no longer exists.
- "still_present": the code still does what the finding describes. If the lines the finding points at are unchanged,
  or only moved, renamed or reformatted, or the author chose to keep them, the answer is still_present.
- "unsure": you cannot tell from what you are given.

Be strict. A change NEAR the finding is not a fix of the finding. A change that addresses a different concern is not a
fix. Only say "fixed" when your evidence points at the current code that makes the finding no longer true. Closing a
finding that is still true hides a bug from the reviewer; leaving a fixed one open only costs a click. Write in English."""

SCHEMA = {"type": "object", "additionalProperties": False,
          "properties": {"evidence": {"type": "string"},
                         "verdict": {"type": "string", "enum": [FIXED, STILL, UNSURE]},
                         "reason": {"type": "string"}},
          "required": ["evidence", "verdict", "reason"]}


class Question(NamedTuple):
    """One earlier finding, as the check is asked about it."""

    comment_id: int
    path: str
    line: int
    finding: str
    then: str
    diff: str
    now: str
    now_note: str
    replies: tuple


class Answer(NamedTuple):
    comment_id: int
    verdict: str
    evidence: Optional[str]
    reason: Optional[str]
    #: Whether the reader seat answered at all. `False` for a call that raised, came late or answered out of shape — its
    #: `unsure` is ours, not the model's, and a round that records what it was asked (`handler._check_fixed`) must not
    #: record that as an answer, or the finding would never be asked again.
    answered: bool = True
    #: Whether its call was still running when the deadline passed (`fanout.UNFINISHED`). A call in flight is not cut, so it
    #: is billed when it ends, after the stage's price was read: the caller marks the review's bill a floor
    #: (`handler._ask_fixed`). `False` for a call that answered, raised or never started.
    late: bool = False
    #: Not the reader seat's answer at all: the pull request no longer changes the finding's file, so what it says is about
    #: code this pull request does not touch (`handler._check_fixed`). Closed without a question, and its line says so
    #: rather than "fixed in" (`g.left_line`).
    left: bool = False


_HIDDEN = re.compile(r"<!--.*?-->", re.S)
_FOLDS = re.compile(r"<details>.*?</details>", re.S)
_SMALL = re.compile(r"<sub>.*?</sub>", re.S)


def clean(body: str) -> str:
    """The finding as its reader first saw it: no hidden markers, no later notices, no feedback foot, no agent prompt —
    the measured input's `clean`, line for line."""
    body = _HIDDEN.sub("", body or "")
    body = _FOLDS.sub("", body)
    body = _SMALL.sub("", body)
    body = "\n".join(line for line in body.splitlines() if not line.lstrip().startswith("✅"))
    return re.sub(r"\n{3,}", "\n\n", body).strip()


def _numbered(lines: "list[str]", lo: int, hi: int) -> str:
    lo, hi = max(1, lo), min(len(lines), hi)
    return "\n".join(f"{i:5d}  {lines[i - 1]}" for i in range(lo, hi + 1))


def question(*, comment_id: int, path: str, line: int, start: Optional[int], body: str, then: "list[str]",
             now: "Optional[list[str]]", replies: "list[str]") -> Question:
    """The check's input for one finding, shaped as the measurement shaped it. `then` is the file at the commit the
    finding was written against, `now` the file at this head (`None`: gone). The diff is drawn here from the two —
    the measurement read `git diff --unified=5`, and `difflib` draws the same hunks with the same context."""
    after = now or []
    diff = "".join(difflib.unified_diff([f"{x}\n" for x in then], [f"{x}\n" for x in after],
                                        fromfile=f"a/{path}", tofile=f"b/{path}", n=5))
    text_now = "\n".join(after)
    if now is None:
        shown, note = "(this file does not exist at the current head)", "it is gone"
    elif len(text_now) <= MAX_NOW:
        shown, note = _numbered(after, 1, 10 ** 9), "the whole file"
    else:
        shown, note = _numbered(after, line - AROUND_NOW, line + AROUND_NOW), f"lines around {line}"
    return Question(comment_id, path, line, clean(body), _numbered(then, (start or line) - AROUND_THEN,
                                                                     line + AROUND_THEN),
                    diff[:MAX_DIFF] or "(no change to this file)", shown, note,
                    tuple(reply[:MAX_REPLY] for reply in replies if reply))


def user_text(q: Question, lang: str) -> str:
    """The measured user message, and after it the one instruction that is not measured: `reason`."""
    language = LANGUAGE_IN_ENGLISH.get(lang, "English")
    return (f"File: {q.path}\n\nThe finding, as posted against line {q.line}:\n<finding>\n{q.finding}\n</finding>\n\n"
            f"The code then (around the finding):\n<then>\n{q.then}\n</then>\n\n"
            f"The diff of this file from then to now:\n<diff>\n{q.diff}\n</diff>\n\n"
            f"The file now ({q.now_note}):\n<now>\n{q.now}\n</now>\n\n"
            "Replies under the finding:\n<replies>\n" + ("\n---\n".join(q.replies) or "(none)") + "\n</replies>"
            f"\n\nAfter the verdict, `reason`: when the verdict is fixed, one short sentence in {language} saying what "
            "the current code does that makes the finding no longer true, with no markdown; otherwise an empty "
            "string.")


def ask(questions: "list[Question]", *, client, lang: str,
        fan_out: Optional[Callable] = None, deadline_s: float = DEADLINE_S) -> "list[Answer]":
    """One call per question, all at once under one deadline. Every question gets an answer: a call that raised,
    answered out of shape or came late is `unsure`, and a late one says so (`Answer.late`)."""
    from diffox.fanout import UNFINISHED  # noqa: PLC0415

    if fan_out is None:
        from diffox.fanout import fan_out  # noqa: PLC0415

    def _one(q: Question) -> dict:
        return client.complete_structured(system=SYSTEM, user=user_text(q, lang), schema=SCHEMA)

    out = []
    for q, ran in zip(questions, fan_out(questions, _one, deadline_s=deadline_s)):
        got = getattr(ran, "value", None)
        verdict = got.get("verdict") if isinstance(got, dict) else None
        if verdict not in (FIXED, STILL, UNSURE):
            out.append(Answer(q.comment_id, UNSURE, None, None, answered=False,
                              late=getattr(ran, "state", None) == UNFINISHED))
            continue
        reason = got.get("reason") if isinstance(got.get("reason"), str) else None
        out.append(Answer(q.comment_id, verdict, got.get("evidence") if isinstance(got.get("evidence"), str) else None,
                          (reason or "").strip() or None))
    return out
