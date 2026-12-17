"""The change line's sentence, written from the code: the repo diary's measured summary method, run on a review's pull request.

THIS MODULE IS A SECOND CALLER OF A MEASUREMENT, NOT A SECOND METHOD. `diary_summary` holds what is sent (E3's prompt v2, its
excerpt, its user message) and how a reply is judged (`parse`), and `diary_summary_job.attempts` is the ask, the one retry and
the parse; the review sends exactly what the diary sends. The system prompt says "a merged pull request" and is NOT edited
for an open one: that would be a prompt nobody measured, and the open-pull-request measurement that preceded this module
ran the same text. `test_the_change_sentence_from_the_code.py` holds the request to `diary_summary`'s own
functions rather than to a copy of their output.

WHAT IT READS. The pull request's title as the webhook carried it — read live, never stored — and NEVER ITS DESCRIPTION: the
description is the author's own framing, and a sentence that opened with it said the author's claim as diffox's finding (a
customer's pull request, 2026-11-05: "yapay zekâ yapımı izler kaldırıldı"). Measured blind on 25 open pull requests in two
languages (147 judged sentences): title, description
and code gave 45 of 48 true with 9 author claims, title and code 45 of 50 with 4, and the code alone missed the main point 9
times in 49. So `user_text` is handed `body=""`, and that text is the diary's own for an empty description. THE DIARY'S OWN
SUMMARIES (`diary_summary_job`) keep reading both. The WHOLE pull request's files from GitHub (`pull_request_files`, up to
`FILES_READ`), not the push this round reviews: the engine's `prepare` payload holds the last push on a later round, and a
sentence about a fix-up is what the change line exists to stop writing (`change_line.follow`). The counts the prompt states
are the payload's own where it has them and the read's where it has none, as the diary job resolves them.

WHAT IT RETURNS. A `change_line.FromCode`: the sentence and its type word, or why there is none, and the counts that make
the call a measurement — how many calls were made, what they cost (`None` when any could not be priced, never a zero), how
long the stage took. NEVER A REPLY'S OR A PULL REQUEST'S TEXT beyond the sentence itself: `why_not` and `reasons` are words
from this module's own vocabulary or an exception's class name, and the journal and the funnel print nothing else.

NOTHING HERE RAISES FOR A MODEL OR GITHUB FAILING. A refusal, a transient failure, an unreadable pull request and two unusable
replies are each a `FromCode` with its reason, and the line then draws the engine's sentence as it always did. What is not
GitHub's or the vendor's (`classify` answers `None`) is also a `FromCode`, `died`, with the class name: the caller is
a review, where a raise buys the review twice (`handler._change_sentence`).
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from diffox.comment import change_line
from diffox.service import diary_summary as ds
from diffox.service import diary_summary_job as job
from diffox.service import github as _github

#: The words `FromCode.why_not` is written in, apart from `github_<status>` (the status GitHub answered, or `github_error` when it
#: answered none). A FIXED VOCABULARY, because the record and the journal carry it and a free text would carry a pull request's
#: or a reply's words with it. WHO WRITES WHICH is held by tests and not stated here, because it is a fact about the code:
#: `test_the_change_sentence_from_the_code.py` runs every ending of `write` and `inputs_of` against this tuple, both
#: ways, and `test_the_handler_writes_the_change_line_from_the_code.py` holds the handler's own words to it.
WHY_NOT = ("no_title", "no_client", "no_files", "no_patch", "organisation", "transient", "refused", "invalid", "unusable",
           "late", "died")

#: The `label` the rows of this stage's calls carry in `llm_calls` (`call_stage.label`), beside the stage `summary` they are billed
#: under. Two kinds of call are the bill's `summary` — this one, and the reader's translation of the engine's sentence
#: (`handler._change_sentence`), whose rows carry no label — and the label is what tells them apart in the table.
#: `handler._change_from_code` opens it around the call, on the stage's own thread, where it opens the stage.
LABEL = "change_sentence"


@dataclass(frozen=True)
class Stage:
    """What `write` ends with: the `FromCode` the line decides from, and the usage rows the handler takes into the review's
    `llm_calls` (`bill.CallLog`) where it settles the stage's price.

    ROWS EXIST FOR EACH ATTEMPT THE CLIENT WROTE A ROW FOR, in the order made (`diary_summary_job.Attempt.row`: the last row the
    attempt left, so a call that failed over to the backup key leaves its answering row and not the refusal before it). That is
    a row for every call that was billed or may have been, AND for an attempt that was refused or failed before its stream
    opened: a row at cost 0.0 that is no call, which `written.calls` does not count. There are none when the stage asked nothing
    (`no_files`, `no_patch`, a GitHub refusal, which end before any call) and none from a client that wrote none. A stage that
    raised out of `write` has no `Stage` of its own — `handler._change_from_code` builds an empty one — so the calls it made are
    on no row, and the handler marks the bill a floor for it (`written.attempted` is then `None`)."""

    written: change_line.FromCode
    rows: "tuple[dict, ...]" = ()


def inputs_of(target) -> "tuple[Optional[str], Optional[str]]":
    """`(title, why_not)` of a review's pull request: what the sentence is written about, or why it is not.

    THE WEBHOOK'S OWN WORDS (`ReviewTarget.title`). A title that is absent or empty is `no_title`: GitHub gives every pull
    request one, so either is a payload whose shape moved, and a sentence about a pull request with no name is not asked for.
    The description is not read at all (see the module's header), so a payload that carries none, or carries something that is
    no text, is no reason to keep the engine's sentence.
    """
    title = target.title
    if not isinstance(title, str) or not title.strip():
        return None, "no_title"
    return title, None


def _resolved_counts(target, files) -> "tuple[int, int, int]":
    """`(files, additions, deletions)` the prompt states: the payload's own count where it has one, the read's where it has
    none (`ReviewTarget` leaves a count `None` that the payload did not carry — a follow-up's, a mention's). A missing count is
    `None` upstream and is never read as zero here."""
    return (target.changed_files if target.changed_files is not None else len(files),
            target.additions if target.additions is not None else sum(f.additions for f in files),
            target.deletions if target.deletions is not None else sum(f.deletions for f in files))


def _why_github(exc: BaseException) -> str:
    status = getattr(exc, "status", None)
    return f"github_{status}" if isinstance(status, int) and not isinstance(status, bool) else "github_error"


def write(client: Any, *, token: str, target, lang: str, title: str, gh: Any = _github,
          _now: Callable[[], float] = time.monotonic) -> Stage:
    """The pull request's one sentence in `lang`, from its code: read the files, ask, retry once on an unusable reply.

    `title` is `inputs_of`'s. `client` is anything with `complete_text` and a `usage` list — the seat's client the
    handler builds — and is asked through `diary_summary_job.attempts`, so the call is the diary's own: model
    `diary.SUMMARY_MODEL`, no thinking, `ds.MAX_TOKENS`, `ds.system_text(lang)`, one retry. A call that failed BEFORE its stream
    opened is not waited out and not retried (`diary_summary_job` waits for it, and a reader is waiting here): the line falls
    back, and the vendor was never billed. One that failed AFTER it opened may have been, so it counts as a call and is retried
    like an unusable reply, which bounds the money at `SUMMARY_CALLS` calls however the stream dies.

    NO CALL WHEN THERE IS NOTHING TO READ: a pull request GitHub lists no files for (`no_files`), or none with a patch
    (`no_patch`: binary files, renames, a diff too large to show) — the diary's own `skipped` reasons. A GitHub refusal is
    `github_<status>`; a rate refusal is one too, and is not waited out.
    """
    began = _now()
    rows: list[dict] = []

    def ended(**more) -> Stage:
        return Stage(change_line.FromCode(seconds=round(_now() - began, 3), **more), tuple(rows))

    try:
        files = tuple(gh.pull_request_files(token, target.repo, target.pr, limit=ds.FILES_READ))
    except _github.GitHubError as exc:
        return ended(why_not=_why_github(exc))
    if not files:
        return ended(why_not="no_files")
    if not any(f.patch for f in files):
        return ended(why_not="no_patch")
    n_files, additions, deletions = _resolved_counts(target, files)
    user = ds.user_text(lang=lang, title=title, body="", files=files, n_files=n_files, additions=additions,
                        deletions=deletions)

    costs: list = []
    reasons: list[str] = []

    def made(why_not: Optional[str], *, text: Optional[str] = None, kind: Optional[str] = None) -> Stage:
        # NO CALL IS `None` IN COUNT AND PRICE ALIKE; a call that was made and could not be priced has its count and a `None`
        # price (`job._sum`), and a stage that made none says neither (a missing measurement is not a zero).
        calls = len(costs) or None
        dollars = None if not costs else job._sum(costs)
        return ended(text=text, kind=kind, why_not=why_not, attempted=bool(costs), calls=calls,
                     dollars=None if dollars is None else float(dollars), reasons=tuple(reasons[:2]))

    for call in job.attempts(client, lang, user):
        if call.row is not None:
            rows.append(call.row)
        if call.error is not None:
            if call.kind == "opened":
                costs.append(call.figures["cost_usd"])
                reasons.append(type(call.error).__name__)
                continue
            # BEFORE THE STREAM OPENED (or not the vendor's at all): nothing was billed, so no call is counted and the rows
            # of the failed attempt are the only trace; not retried, because the reader is waiting.
            if call.kind in ("organisation", "transient", "refused"):
                return made(call.kind)
            reasons.append(type(call.error).__name__)
            return made("died")
        costs.append(call.figures["cost_usd"])
        if call.usable:
            text = " ".join(call.reply.summary.split())
            if change_line.sentence_of(text) is None or len(text) > change_line.CHANGE_SENTENCE_MAX:
                reasons.append("unusable")
                return made("unusable")
            return made(None, text=text, kind=change_line.type_of_code_kind(call.reply.kind))
        reasons.append(call.reply.violation)
    return made("invalid")
