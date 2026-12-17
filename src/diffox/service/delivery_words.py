"""A delivery's state, event, target and failure in the operator's words (premium panels S4, Task 2).

ONE VOCABULARY FOR THREE PAGES. İş kuyruğu, Teslimatlar and the records search each name a delivery's state, say what
event queued it and why it failed; read from three places they would say it three ways. Everything here is TEXT: the page
that draws it escapes it, and a pill's tone and screen-reader sentence come from here so a table and a detail agree.

A STATE OR AN EVENT THE TABLES DO NOT KNOW PRINTS AS ITSELF, never as a guess: a state added to the schema before its word
is written reads as the raw key, which is wrong in a way an operator can see, where a plausible neighbour's word would
be wrong in a way nobody can.

A LEAF MODULE: it imports `language` and `states` and nothing of `ui`, `console` or `panel`.
"""
from __future__ import annotations

import re
from typing import Optional

from diffox.service import states
from diffox.service.language import tx

#: A delivery's state in English, one word for each state the schema admits (`webhook_deliveries_state_is_known`, and
#: `states.STATE_*`); `state_text` says the same in the reader's language and a test holds the two to each other.
STATE_WORDS = {
    "received": "Awaiting a decision", "pending": "Waiting", "claimed": "Processing",
    "done": "Done", "failed": "Delivery failed", "forged": "Bad signature", "bot_loop": "Our own comment",
    "not_allowed": "Waiting for approval", "no_key": "Waiting for the Anthropic key", "unknown_installation": "No installation",
    "installation_recorded": "Installation recorded", "merge_recorded": "Merge recorded",
    "capped": "At the daily review limit", "no_trigger": "No action", "outsider": "Fork from outside",
    "duplicate": "Duplicate", "db_timeout": "database timed out", "db_unavailable": "database unreachable",
    "replay": "a replay",
}


def state_text(raw: str) -> str:
    """`STATE_WORDS`' word for a state, in the reader's language. One `tx` a state and written out, because the extractor
    that keeps every language in step reads literals. A state the table does not know prints as itself."""
    words = {
        "received": tx("Awaiting a decision"), "pending": tx("Waiting"), "claimed": tx("Processing"),
        "done": tx("Done"), "failed": tx("Delivery failed"), "forged": tx("Bad signature"),
        "bot_loop": tx("Our own comment"), "not_allowed": tx("Waiting for approval"),
        "no_key": tx("Waiting for the Anthropic key"),
        "unknown_installation": tx("No installation"), "installation_recorded": tx("Installation recorded"),
        "merge_recorded": tx("Merge recorded"), "capped": tx("At the daily review limit"),
        "no_trigger": tx("No action"), "outsider": tx("Fork from outside"), "duplicate": tx("Duplicate"),
        # the three the operator's older pages already worded, kept as they were
        "db_timeout": tx("database timed out"), "db_unavailable": tx("database unreachable"),
        "replay": tx("a replay"),
    }
    return words.get(raw, raw)


def state_tone(raw: str) -> str:
    """A pill's tone for a state: red for a delivery that failed and none for any other. Orange is reserved for what
    wants a hand (design spec §4.6), and a state that is only happening wants none."""
    return "crit" if raw == states.STATE_FAILED else ""


def state_sr(raw: str) -> str:
    """The sentence a screen reader hears after the word (`kit.pill(sr=)` puts the colon before it), for the one state whose
    word does not say what became of the delivery: a `duplicate` is a head that already has a review (`states.py`), so
    nothing was done, on purpose. Any other state says it in its word."""
    return tx("this commit was already reviewed, so it was skipped") if raw == states.STATE_DUPLICATE else ""


def stalled_text() -> str:
    """The word for a delivery nothing has finished deciding for longer than `reconcile.STRANDED_AFTER`."""
    return tx("stalled")


def event_text(event: Optional[str], action: Optional[str], kind: Optional[str]) -> str:
    """What queued a delivery, in words. A job's KIND is worded first, every `states.KIND_*` but `review` (a review is
    the event that queued it, and a pending account's pull request also queues a `greet:{iid}` job, so those rows are
    met); then the `(event, action)` of the webhook for a review; and an event this does not word is
    `"{event} · {action}"` as GitHub sent it, or the event alone when it came with no action."""
    kinds = {
        states.KIND_MENTION: tx("Requested with @"), states.KIND_MENTION_ULTRA: tx("Requested with @ ultra"),
        states.KIND_PUBLISH: tx("Finding posted"), states.KIND_GREET: tx("Welcome"),
        # the resolve command (`resolving.py`): the App's own open threads closed, no model and no review
        states.KIND_RESOLVE: tx("Resolve requested with @"),
        # a thread of ours resolved or opened again by a person (`handler._redraw_page`): the summary redrawn, no review
        states.KIND_REDRAW: tx("Thread resolved or reopened"),
        states.KIND_ADMIT: tx("Admission check"), states.KIND_MERGE: tx("Merge record"),
        states.KIND_CAPPED_NOTICE: tx("Daily limit notice"), states.KIND_HAND_ON: tx("Handover"),
        states.KIND_NO_KEY_NOTICE: tx("Anthropic key notice"),
        states.KIND_FOLLOW_HEAD: tx("New-commit follow-up"), states.KIND_BASE_CHANGED: tx("Target branch changed"),
        # the repo diary's jobs (v0.110, `diary_jobs.py`): each records into the diary and none reviews anything; only the summary calls a model
        states.KIND_DIARY_PUSH: tx("Diary: push"), states.KIND_DIARY_PR: tx("Diary: merged PR"),
        states.KIND_DIARY_SETTLE: tx("Diary: second look"), states.KIND_DIARY_START: tx("Diary: start"),
        states.KIND_DIARY_BACKFILL: tx("Diary: history"), states.KIND_DIARY_SUMMARY: tx("Diary: summary"),
        # the console's job (`ask_job.py`): a question somebody asked about a repository
        states.KIND_CONSOLE_ASK: tx("Console question"),
        # the console's security checks (`scan_job.py`): one repository read, and the job that queues one per repository
        states.KIND_CONSOLE_SCAN: tx("Security check"), states.KIND_CONSOLE_SCAN_START: tx("Security checks: start"),
        # the console's code scan (`code_scan_job.py`): a model reading one repository; the ledger's word for its charge too
        states.KIND_CONSOLE_CODE_SCAN: tx("AI scan of the code"),
    }
    if kind in kinds:
        return kinds[kind]
    if not event:
        return tx("unknown")
    if event == "pull_request":
        pull_request = {
            "opened": tx("PR opened"), "reopened": tx("PR reopened"), "ready_for_review": tx("PR ready for review"),
            "synchronize": tx("New commit"), "closed": tx("PR closed"), "edited": tx("PR edited"),
        }
        if action in pull_request:
            return pull_request[action]
    else:
        others = {
            "installation": tx("Installation event"), "installation_repositories": tx("Repositories changed"),
            "pull_request_review_comment": tx("Line comment"),
        }
        if event in others:
            return others[event]
    return f"{event} · {action}" if action else event


def target_text(repo: Optional[str], pr: Optional[int], login: Optional[str]) -> str:
    """Where a delivery points: `"repo · #pr"`, the repository alone, the account's login for an event that names no
    repository (an `installation`), or `"—"`. Never the word "None" and never a pull request without its repository."""
    if repo:
        return f"{repo} · #{pr}" if pr is not None else repo
    return login or "—"


#: How much of an error nobody has worded is shown. A `WorkerError`'s text may run to `worker.MAX_ERROR_CHARS`, and a
#: row of a table is not the place for it.
REASON_CHARS = 120

#: `(pattern, the sentence in English)` for what `worker._describe` writes to `last_error`: a `WorkerError`'s text, else the
#: class name of whatever else escaped the handler, tried in this order. THE PATTERNS ARE THE TEXTS `handler.py` RAISES, and
#: the text ones are anchored at the start because a longer sentence that merely quotes a phrase is not that error.
#:   `could not (clone|fetch the head of) …`   the repository could not be downloaded;
#:   `could not run \`git …`                   git is not runnable on THIS worker (no such working directory, or no such
#:                                            executable on its PATH): a setup fault, not a download that failed;
#:   `{installation|delivery} … was queued for admission and …`
#:                                            the installation to admit has no row, or the delivery names none;
#:   `GitHub answered with no profile` / `named no …`
#:                                            the installer's GitHub profile could not be read;
#:   class names: `TimeoutError`, `TimeoutExpired`, httpx's `ReadTimeout`; psycopg's `OperationalError` and `InterfaceError`;
#:   `GitHubError`. A status code is not read: `GitHubError` carries it as `.status` and `_describe` stores the class alone.
#: `last_error` has two writers outside the worker, `webhook._BODY_MISMATCH` and `redecide: {class} ({state})`; neither is
#: worded, so both print as their first characters. §7.4's read of `last_error` by class, which would say which failures
#: are common, was not run (a session is refused production reads), so the table is a call. `_sentences` says each one in
#: the reader's language.
REASONS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"^\w*Timeout\w*$"), "timed out"),
    (re.compile(r"^(OperationalError|InterfaceError)$"), "could not reach the database"),
    (re.compile(r"^GitHubError$"), "the GitHub request failed"),
    (re.compile(r"^could not (clone|fetch the head of) "), "could not download the repository"),
    (re.compile(r"^could not run `git"), "git could not be run on this worker"),
    (re.compile(r"^(installation|delivery) \S+ was queued for admission and "), "the installation record was not found"),
    (re.compile(r"^GitHub (answered with no profile|named no) "), "could not read the installer's GitHub profile"),
)


def _sentences() -> dict[str, str]:
    """`REASONS`' sentences in the reader's language, keyed by the English. One `tx` a sentence and written out, for the
    extractor's sake."""
    return {
        "timed out": tx("timed out"),
        "could not reach the database": tx("could not reach the database"),
        "the GitHub request failed": tx("the GitHub request failed"),
        "could not download the repository": tx("could not download the repository"),
        "git could not be run on this worker": tx("git could not be run on this worker"),
        "the installation record was not found": tx("the installation record was not found"),
        "could not read the installer's GitHub profile": tx("could not read the installer's GitHub profile"),
    }


def reason(last_error: Optional[str]) -> str:
    """Why a delivery failed, as a sentence when `REASONS` knows the error and as its first `REASON_CHARS` characters
    when it does not; `""` for no error at all. TEXT, not markup: an error may carry anything a vendor or a pull request
    put in it, and whoever draws it escapes it."""
    text = (last_error or "").strip()
    for pattern, english in REASONS:
        if pattern.search(text):
            return _sentences()[english]
    return text[:REASON_CHARS]
