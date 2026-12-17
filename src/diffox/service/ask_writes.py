"""Asking a question of the question box, written once for both consoles (2026-12-08, the API's Ask): today's console's door
(`console._ask`) and the API's (`api_ask`) both call `ask`, after deciding who may and which repository (`console.askable`,
an account that is on), and both start a code scan instead where the question is only the command for one (`is_scan`).

THE CHECKS, IN THE ORDER A REFUSAL IS READ, are today's: a question that is empty, one too long (`ask_store.QUESTION_MOST`),
an account that stores no key of its own (`records.held_back`: a question runs on the account's key or not at all), a person
who asked too many in the last hour (`ask_store.ASKED_PER_HOUR_MOST`), and a follow-up to a conversation that is not theirs.
ONE IS NEW: a follow-up while a question of the same conversation is still being
answered is refused on both consoles (`PENDING`). Today's page hid its box then, and a second tab, a stale page or a second
press still put a question behind the first.

EACH QUESTION ASKED LEAVES A ROW IN THE SETTINGS HISTORY: `question_asked`, naming the
repository, the question and its conversation, and NEVER THE QUESTION'S TEXT, which the question's own row keeps for
`ask_store.KEPT_DAYS` days and nothing else keeps. The row is written on the caller's connection, so it commits with the
question and its job.
"""
from __future__ import annotations

from typing import Any, NamedTuple, Optional

from diffox.service import ask_store, records, scan_request
from diffox.service.settings import Settings, code_scans

#: THE NAMESPACE OF THE LOCK THAT MAKES A CONVERSATION'S FOLLOW-UPS TAKE TURNS ("ASKS"), in `pg_advisory_xact_lock`'s two-int
#: form beside `key_writes.KEY_LOCK` and `code_scan_store.SCAN_LOCK`: a check that reads before it writes holds only for one
#: request at a time, so two follow-ups pressed together each found no answer coming and both were
#: written.
ASK_LOCK = 0x41534B53

#: What asking came to: `ASKED` wrote the question and queued its job; `EMPTY`, `TOO_LONG`, `NO_KEY`, `MANY` (the hour's
#: count reached) and `PENDING` (an answer in the same conversation is still coming) refused it and wrote nothing;
#: `NOT_FOUND` is a follow-up to a conversation that is not this person's, here, about this repository.
ASKED, EMPTY, TOO_LONG, NO_KEY, MANY, PENDING, NOT_FOUND = (
    "asked", "empty", "too_long", "no_key", "many", "pending", "not_found")


class Asked(NamedTuple):
    """A question's outcome and, for `ASKED`, the question and its conversation."""
    outcome: str
    question_id: Optional[int] = None
    conversation_id: Optional[int] = None


def is_scan(settings: Settings, repo: Any, text: str) -> bool:
    """Whether `text` is only the command to scan (`scan_request.asks_for_a_scan`) of a repository the code switch names: then
    it starts the code scan the button starts, with the scan's own refusals, and is never put to the model.
    For any other repository it is a question like the rest."""
    return scan_request.asks_for_a_scan(text.strip()) and code_scans(settings, repo.full_name)


def ask(conn: Any, *, installation_id: int, repo: Any, text: str, lang: str, conversation_id: Optional[int],
        actor: dict) -> Asked:
    """Ask `text` about `repo` (`diary_access.Repo`), in `lang`, for the person `actor` names (an `actions` row's actor
    columns), as a new conversation or a follow-up to `conversation_id`."""
    text = text.strip()
    if not text:
        return Asked(EMPTY)
    if len(text) > ask_store.QUESTION_MOST:
        return Asked(TOO_LONG)
    if records.held_back(conn, installation_id) == records.HELD_NO_KEY:
        return Asked(NO_KEY)
    asker = int(actor["actor_github_id"])
    if ask_store.asked_lately(conn, installation_id=installation_id, asked_by_id=asker) >= ask_store.ASKED_PER_HOUR_MOST:
        return Asked(MANY)
    if conversation_id is not None:
        # ONE FOLLOW-UP OF A CONVERSATION AT A TIME, held to this transaction's end, so the second of two reads the first's
        # question as the answer coming. A new conversation has nothing to wait behind.
        conn.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s))", (ASK_LOCK, f"{installation_id}:{conversation_id}"))
        if any(q.shown == ask_store.PENDING for q in ask_store.conversation(
                conn, installation_id=installation_id, conversation_id=conversation_id, asked_by_id=asker)):
            return Asked(PENDING)
    try:
        question_id, conversation = ask_store.ask(
            conn, installation_id=installation_id, repository_id=repo.id, repo=repo.full_name, asked_by_id=asker,
            asked_by_login=actor["actor_login"], question=text, lang=lang, conversation_id=conversation_id)
    except LookupError:
        return Asked(NOT_FOUND)
    records.record_action(conn, **actor, installation_id=installation_id, action="question_asked", target=repo.full_name,
                          after={"repository_id": int(repo.id), "question_id": question_id,
                                 "conversation_id": conversation})
    return Asked(ASKED, question_id, conversation)


def thumb(conn: Any, *, installation_id: int, question_id: int, asker: int, value: Optional[int],
          repository_ids: Any) -> Optional[ask_store.Question]:
    """The asker's thumb on an answer (`ask_store.set_feedback`: 1, -1, or `None` to take it back), written for both
    consoles; the question it was put on, or `None` where it was not: a question that is not this person's here, one not
    answered, or ONE ABOUT A REPOSITORY THEY MAY NO LONGER ASK ABOUT (`repository_ids`, `console.askable`'s: the switch
    names it and GitHub shows it to them), which today's page let a thumb reach until 2026-12-08, the box's own rules being
    asked of everything else it does."""
    question = ask_store.one(conn, question_id)
    if question is None or question.installation_id != installation_id or question.repository_id not in repository_ids:
        return None
    if not ask_store.set_feedback(conn, installation_id=installation_id, question_id=question_id, asked_by_id=asker,
                                  value=value):
        return None
    return question
