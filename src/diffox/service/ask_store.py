"""The console's questions, stored (build plan part 1, "Sor"; `schema.sql`'s `console_questions`): asking, what the job reads
and writes (`ask_job`), what a page shows (`console_ask`), and the hourly forgetting (`deliveries.main`).

EVERY FUNCTION TAKES THE CALLER'S CONNECTION AND NONE OF THEM COMMITS. A question and the job that answers it are written in
the one transaction of the request that asked (`ask`), so there is no question without a job and no job without a
question; the answer, its figures and its charge are written in the one transaction of the claim that ran the job
(`settle`), which its release commits.

WHAT A PAGE SHOWS IS DERIVED, NOT STORED TWICE. A question is `pending` until its job writes `answered` or `failed`; a job
that never ran — a block refused it, the queue gave up on it before it could write — writes nothing, so a page reads the
job's own row beside the question (`Question.shown`) and says "not answered" instead of "still reading" for ever.
"""
from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from collections.abc import Collection
from typing import Any, NamedTuple, Optional

from diffox import pricing
from diffox.look import ask as engine
from diffox.service import records, work_costs
from diffox.service.identity import console_ask_id
from diffox.service.states import KIND_CONSOLE_ASK, STATE_CLAIMED, STATE_PENDING

#: The build plan's retention: a question and its answer are deleted 30 days after they were asked (`forget_old`).
KEPT_DAYS = 30
#: The longest question the form takes, in characters: a question, not a file pasted in. A POLICY, not a measurement.
QUESTION_MOST = 2000
#: The most questions one person may ask in one installation in an hour (`asked_lately`). A POLICY against a script
#: holding the box's workers, far above a person typing: the measured median answer takes 15-20 s.
ASKED_PER_HOUR_MOST = 60
#: How many conversations a person's list shows.
CONVERSATIONS_MOST = 50

PENDING, ANSWERED, FAILED = "pending", "answered", "failed"
#: The job's states that still lead to an answer: waiting for a worker, or held by one.
_JOB_ALIVE = (STATE_PENDING, STATE_CLAIMED)

_COLUMNS = ("q.question_id, q.conversation_id, q.installation_id, q.repository_id, q.repo, q.asked_by_id, q.asked_by_login, "
            "q.question, q.lang, q.state, q.answer, q.source, q.translated, q.revised, q.cited, q.branch, q.head_sha, q.tool_calls, "
            "q.searches, q.files_read, q.changes_read, q.cost_usd, q.charged_usd, q.seconds, q.error, q.feedback, "
            "q.asked_at, q.answered_at, d.state")
_FROM = "console_questions q LEFT JOIN webhook_deliveries d ON d.delivery_id = q.delivery_id"


class Question(NamedTuple):
    """One row of `console_questions`, and `job_state`, its job's row's state (None when there is no such row)."""

    question_id: int
    conversation_id: int
    installation_id: int
    repository_id: int
    repo: str
    asked_by_id: int
    asked_by_login: str
    question: str
    lang: str
    state: str
    answer: Optional[str]
    source: Optional[str]
    translated: Optional[bool]
    revised: Optional[bool]
    cited: Optional[dict]
    branch: Optional[str]
    head_sha: Optional[str]
    tool_calls: Optional[int]
    searches: Optional[int]
    files_read: Optional[int]
    changes_read: Optional[int]
    cost_usd: Optional[Decimal]
    charged_usd: Optional[Decimal]
    seconds: Optional[Decimal]
    error: Optional[str]
    feedback: Optional[int]
    asked_at: datetime
    answered_at: Optional[datetime]
    job_state: Optional[str]

    @property
    def shown(self) -> str:
        """What a page shows: `answered` and `failed` as the job wrote them, `pending` while the job can still run, and
        `failed` for a pending question whose job the queue settled without it, or whose job row is gone."""
        if self.state != PENDING:
            return self.state
        return PENDING if self.job_state in _JOB_ALIVE else FAILED


class Conversation(NamedTuple):
    """A row of a person's list: the conversation, its repository (by id, which a rename keeps, and by the name it was asked
    under), its first question, when its last question was asked, how many it holds, and what its last question shows
    (`Question.shown`)."""

    conversation_id: int
    repository_id: int
    repo: str
    first: str
    last_asked_at: datetime
    questions: int
    shown: str


def _question(row) -> Question:
    return Question(*row)


def job_body(installation_id: int, question_id: int) -> bytes:
    """The job's body: the two ids and nothing else — the question's text is the table's, and the queue forgets bodies
    on its own clock (`records.forget_old_bodies`)."""
    return json.dumps({"installation": {"id": int(installation_id)}, "question": {"id": int(question_id)}},
                      separators=(",", ":")).encode()


def job_ids(body: bytes) -> tuple[int, int]:
    """`(installation_id, question_id)` from a job's body; a `ValueError` for a body `job_body` did not write."""
    try:
        payload = json.loads(body)
        return int(payload["installation"]["id"]), int(payload["question"]["id"])
    except (ValueError, TypeError, KeyError, UnicodeDecodeError) as exc:
        raise ValueError(f"not a console question's job body ({type(exc).__name__})") from None


def ask(conn: Any, *, installation_id: int, repository_id: int, repo: str, asked_by_id: int, asked_by_login: str,
        question: str, lang: str, conversation_id: Optional[int] = None) -> tuple[int, int]:
    """Write a question and queue its job, in the caller's transaction; `(question_id, conversation_id)`.

    A BLANK QUESTION OR ONE LONGER THAN `QUESTION_MOST` IS A `ValueError`, and a follow-up to a conversation that is not
    this person's, in this installation, about this repository, is a `LookupError` — the page asks for neither, so a form
    that does is not ours. The caller has already asked the rest: who may ask about the repository, the switch, the
    balance and `asked_lately`."""
    text = (question or "").strip()
    if not text:
        raise ValueError("a question needs words")
    if len(text) > QUESTION_MOST:
        raise ValueError(f"a question is at most {QUESTION_MOST} characters")
    if conversation_id is not None:
        owner = conn.execute(
            "SELECT 1 FROM console_questions WHERE conversation_id = %s AND installation_id = %s AND asked_by_id = %s "
            "AND repository_id = %s LIMIT 1",
            (conversation_id, installation_id, asked_by_id, repository_id)).fetchone()
        if owner is None:
            raise LookupError(f"no conversation {conversation_id} of this person about {repo}")
    question_id = int(conn.execute(
        "SELECT nextval(pg_get_serial_sequence('console_questions', 'question_id'))").fetchone()[0])
    conversation = question_id if conversation_id is None else int(conversation_id)
    delivery_id = console_ask_id(question_id)
    conn.execute(
        "INSERT INTO console_questions (question_id, conversation_id, delivery_id, installation_id, repository_id, repo, "
        "asked_by_id, asked_by_login, question, lang, state) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (question_id, conversation, delivery_id, installation_id, repository_id, repo, asked_by_id, asked_by_login, text,
         lang, PENDING))
    if not records.queue_console_job(conn, delivery_id, event=KIND_CONSOLE_ASK, kind=KIND_CONSOLE_ASK,
                                     body=job_body(installation_id, question_id), installation_id=installation_id):
        raise RuntimeError(f"the job {delivery_id} was already queued: a question id was used twice")
    return question_id, conversation


def asked_lately(conn: Any, *, installation_id: int, asked_by_id: int, minutes: int = 60) -> int:
    """How many questions this person asked in this installation in the last `minutes`."""
    return int(conn.execute(
        "SELECT count(*) FROM console_questions WHERE installation_id = %s AND asked_by_id = %s "
        "AND asked_at >= now() - make_interval(mins => %s)", (installation_id, asked_by_id, minutes)).fetchone()[0])


def one(conn: Any, question_id: int) -> Optional[Question]:
    """One question by its id, or None when there is none (never asked, or forgotten)."""
    row = conn.execute(f"SELECT {_COLUMNS} FROM {_FROM} WHERE q.question_id = %s", (question_id,)).fetchone()
    return None if row is None else _question(row)


def conversation(conn: Any, *, installation_id: int, conversation_id: int, asked_by_id: int) -> list[Question]:
    """A conversation's questions in the order they were asked; empty when it is not this person's in this installation."""
    return [_question(row) for row in conn.execute(
        f"SELECT {_COLUMNS} FROM {_FROM} WHERE q.conversation_id = %s AND q.installation_id = %s AND q.asked_by_id = %s "
        "ORDER BY q.question_id", (conversation_id, installation_id, asked_by_id)).fetchall()]


def conversations(conn: Any, *, installation_id: int, asked_by_id: int,
                  most: int = CONVERSATIONS_MOST, repository_ids: Optional[Collection[int]] = None) -> list[Conversation]:
    """This person's conversations in this installation, the one asked in last first, at most `most` — of those about
    `repository_ids` alone when it is given. BY THE REPOSITORY'S ID, which a rename keeps (2026-12-08, the API's Ask): by
    its name, a renamed repository's conversations fell out of the list while the box still offered it. THE FILTER COMES
    BEFORE THE CUT: a list asked for what the reader may still open counts `most` of those, never `most` of all and then
    the ones left."""
    rows = conn.execute(
        "SELECT DISTINCT ON (q.conversation_id) q.conversation_id, q.repository_id, q.repo, "
        "  (SELECT f.question FROM console_questions f WHERE f.question_id = q.conversation_id), "
        "  q.asked_at, count(*) OVER (PARTITION BY q.conversation_id), q.state, d.state "
        f"FROM {_FROM} WHERE q.installation_id = %s AND q.asked_by_id = %s "
        "ORDER BY q.conversation_id, q.question_id DESC", (installation_id, asked_by_id)).fetchall()
    out = []
    for conversation_id, repository_id, repo, first, asked_at, n, state, job_state in rows:
        shown = state if state != PENDING else (PENDING if job_state in _JOB_ALIVE else FAILED)
        out.append(Conversation(int(conversation_id), int(repository_id), repo, first or "", asked_at, int(n), shown))
    if repository_ids is not None:
        out = [c for c in out if c.repository_id in repository_ids]
    out.sort(key=lambda c: c.last_asked_at, reverse=True)
    return out[:most]


def last_asked(conn: Any, *, installation_id: int, asked_by_id: int) -> dict[int, datetime]:
    """`{repository_id: when this person last asked about it}` in this installation: what the question box's repository
    picker is ordered by (the design of 2026-11-14, decision 6: the repository asked about last comes first). BY THE
    REPOSITORY'S ID, which a rename keeps, so a repository asked about under its old name is still the one asked about. A
    repository this person never asked about has no entry; and a question is forgotten after `KEPT_DAYS`, so "never"
    means "not in what is kept"."""
    return {int(repository_id): at for repository_id, at in conn.execute(
        "SELECT repository_id, max(asked_at) FROM console_questions WHERE installation_id = %s AND asked_by_id = %s "
        "GROUP BY repository_id", (installation_id, asked_by_id)).fetchall()}


def earlier(conn: Any, question: Question, *, most: int = engine.EARLIER_MOST) -> list[tuple[str, str]]:
    """The answered turns of `question`'s conversation before it, `(question, answer)` oldest first, the last `most`."""
    rows = conn.execute(
        "SELECT question, answer FROM console_questions WHERE conversation_id = %s AND question_id < %s "
        "AND state = %s AND answer IS NOT NULL ORDER BY question_id DESC LIMIT %s",
        (question.conversation_id, question.question_id, ANSWERED, most)).fetchall()
    return [(q, a) for q, a in reversed(rows)]


def settle(conn: Any, question: Question, *, answer: str, source: str, translated: bool, revised: Optional[bool],
           cited: Optional[dict], branch: str,
           head_sha: str, counts: dict, cost_usd: Optional[float], seconds: float,
           book: pricing.PriceBook, key_owner: Optional[str] = None) -> Optional[pricing.Charge]:
    """Write the answer, what reading it took and what it cost — one transaction, the claim's. Answers the settlement
    (`pricing.Charge`: the tag written and the cost), or None when the question was no longer pending (an earlier attempt
    settled it), in which case nothing is written. `cost_usd` None is a run that could not all be priced: the row keeps
    NULL and its tag says `/unmeasured` (`pricing.tag_for`).

    NOTHING IS CHARGED (cleanup 8d of the own-key program): `charged_usd` is 0 — a measured zero, not a missing one — and
    no ledger line is written; `cost_usd` is kept, because what a question cost is a record whoever paid for it."""
    cost = None if cost_usd is None else Decimal(str(cost_usd))
    settled = pricing.Charge(pricing.tag_for(cost, book), cost=cost)
    cursor = conn.execute(
        "UPDATE console_questions SET state = %s, answer = %s, source = %s, translated = %s, revised = %s, cited = %s::jsonb, "
        "branch = %s, "
        "head_sha = %s, tool_calls = %s, searches = %s, files_read = %s, changes_read = %s, cost_usd = %s, "
        "charged_usd = %s, price_version = %s, seconds = %s, key_owner = %s, error = NULL, answered_at = now() "
        "WHERE question_id = %s AND state = %s",
        (ANSWERED, answer, source, translated, revised, None if cited is None else json.dumps(cited), branch, head_sha,
         counts["tool_calls"],
         counts["searches"], counts["files_read"], counts["changes_read"],
         None if cost_usd is None else str(cost_usd), "0", settled.tag, round(seconds, 1), key_owner,
         question.question_id, PENDING))
    if cursor.rowcount != 1:
        return None
    work_costs.keep_question(conn, question.question_id)
    return settled


def fail(conn: Any, question_id: int, *, error: str, seconds: Optional[float] = None, cost_usd: Optional[float] = None,
         branch: Optional[str] = None, head_sha: Optional[str] = None, counts: Optional[dict] = None,
         key_owner: Optional[str] = None) -> bool:
    """Write that a question could not be answered and why (`error`, a code word the page does not print), with whatever
    was measured before it stopped. NOT CHARGED: the asker got nothing. Answers whether a pending question was settled."""
    counts = counts or {}
    ended = conn.execute(
        "UPDATE console_questions SET state = %s, error = %s, seconds = %s, cost_usd = %s, branch = %s, head_sha = %s, "
        "tool_calls = %s, searches = %s, files_read = %s, changes_read = %s, key_owner = %s, answered_at = now() "
        "WHERE question_id = %s AND state = %s",
        (FAILED, error, None if seconds is None else round(seconds, 1), None if cost_usd is None else str(cost_usd),
         branch, head_sha, counts.get("tool_calls"), counts.get("searches"), counts.get("files_read"),
         counts.get("changes_read"), key_owner, question_id, PENDING)).rowcount == 1
    if ended:
        work_costs.keep_question(conn, question_id)
    return ended


def set_feedback(conn: Any, *, installation_id: int, question_id: int, asked_by_id: int, value: Optional[int]) -> bool:
    """The asker's thumb on an answered question, 1 or -1 (pressed again, it replaces the first), or `None`, which takes it
    back (the API's `DELETE`, 2026-12-08). Answers whether it was written: a question that is not this person's in this
    installation, or not answered, takes none."""
    if value not in (1, -1, None):
        raise ValueError(f"a thumb is 1, -1 or None, not {value!r}")
    return conn.execute(
        "UPDATE console_questions SET feedback = %s WHERE question_id = %s AND installation_id = %s AND asked_by_id = %s "
        "AND state = %s", (value, question_id, installation_id, asked_by_id, ANSWERED)).rowcount == 1


def forget_old(conn: Any, *, days: int = KEPT_DAYS) -> int:
    """Delete the questions asked more than `days` days ago; how many. What they cost stays in `work_costs`."""
    return conn.execute("DELETE FROM console_questions WHERE asked_at < now() - make_interval(days => %s)",
                        (days,)).rowcount
