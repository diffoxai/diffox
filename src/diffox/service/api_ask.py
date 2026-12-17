"""The question box through the API (2026-12-08, the eighth slice), under `/installations/{installation_id}`:
`GET …/conversations`, the person's own, and `GET …/conversations/{conversation_id}`, one of them whole, which read; and
`POST …/questions`, which asks; and `PUT` and `DELETE …/questions/{question_id}/feedback`, the asker's thumb on an answer.

ASKING IS `ask_writes.ask`, the copy today's console's door calls too: today's checks in today's order, a follow-up refused
while an answer of its conversation is coming, and a row in the settings history without the question's text.
Every role may ask, as today; the answer runs on the account's own key. A question that is only the
command to scan starts the code scan instead (`ask_writes.is_scan`), as today's box does.

A CONVERSATION IS ITS ASKER'S ALONE, as today's console's: no role reads another person's, not even an owner. One
that is not this person's, in another account, about a repository GitHub no longer shows them or the ask switch no
longer names, and one that does not exist all answer the same `404`. The repository is matched by its id, which a
rename keeps (`ask_store.conversations`, `console.askable`), on both consoles.

AN ANSWER IS DATA, NEVER MARKUP (`console_ask.answer_blocks`): paragraphs and lists of spans — text, bold, code, a citation
of the lines it read, a commit — which today's page draws with the same rules (`answer_html`), so the two consoles mark one
citation and link one commit. A console draws each span as text; nothing in an answer is HTML. The cited lines it quotes
are the ones the job masked. What a question cost is in no answer, as on today's page.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, ContextManager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from starlette.concurrency import run_in_threadpool

from diffox.service import (ask_store, ask_writes, console, console_ask, diary_access, github, language, records,
                            scan_writes)
from diffox.service.api import Problem
from diffox.service.api_accounts import account_of, role_now
from diffox.service.api_auth import GITHUB_RETRY_S, _instant, authenticated, json_of, presented
from diffox.service.api_security import BUSY_RETRY_S
from diffox.service.api_diary import NO_REPOSITORY, OK, UNREADABLE, repository
from diffox.service.api_home import ask
from diffox.service.api_reviews import _whole_number
from diffox.service.settings import Settings
from diffox.service.webhook import ALLOWED_STATUS

_NO_STORE = {"Cache-Control": "no-store"}
_FEEDBACK = {1: "up", -1: "down"}


def listed(row: ask_store.Conversation, name: str) -> dict:
    """One conversation of the list: its repository under the name GitHub gives it now, its first question (`null` once that
    question was forgotten: questions are kept `ask_store.KEPT_DAYS` days each), when its last question was asked, how many
    it holds, and what the last one shows: `pending` (being answered), `answered` or `failed`."""
    return {"conversation_id": row.conversation_id, "repository": {"repository_id": row.repository_id, "full_name": name},
            "first_question": row.first or None, "last_asked_at": _instant(row.last_asked_at), "questions": row.questions,
            "state": row.shown}


def question(q: ask_store.Question, *, repo: str) -> dict:
    """One question and what came of it: its text and language, when it was asked, what it shows, why it was not answered
    (`console_ask.failure_code`), the commit it read, the answer as data with its sources and its masked excerpt, how much
    it read, and the asker's thumb. An answer is there only for a question that shows `answered`."""
    answered = q.shown == ask_store.ANSWERED and q.answer is not None
    return {
        "question_id": q.question_id, "text": q.question, "lang": q.lang, "asked_at": _instant(q.asked_at),
        "state": q.shown, "failure": console_ask.failure_code(q),
        "commit": {"branch": q.branch, "head_sha": q.head_sha} if q.head_sha else None,
        "answer": None if not answered else {
            "blocks": console_ask.answer_blocks(q.answer, q.cited, repo=repo, head_sha=q.head_sha),
            "sources": console_ask.cited_sources(q.cited, repo=repo, head_sha=q.head_sha),
            "excerpt": console_ask.excerpt(q.cited)},
        "read": {"searches": q.searches, "files": q.files_read, "changes": q.changes_read},
        "feedback": _FEEDBACK[q.feedback] if q.feedback in _FEEDBACK else None,
    }


def mount(api: FastAPI, settings: Settings, *, connect: Callable[[], ContextManager[Any]],
          now: Callable[[], dt.datetime], github_request: Callable[..., tuple[int, dict]]) -> None:
    """Add the requests the module's docstring names to the API's application."""

    def _reader(request: Request, installation_id: int) -> tuple:
        """`(family, status, visible)`: the sign-in, its account's status, and the repositories GitHub shows the person here
        (`None` when it did not say)."""
        raw = presented(request)
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, _account, row = account_of(conn, family.family_id, installation_id)
        visible = diary_access.visible_repositories(
            family.token, installation_id,
            read=lambda token, iid: github.installation_repositories(token, iid, request=github_request))
        return family, None if row is None else row[0], visible

    @api.get("/installations/{installation_id}/conversations")
    def _conversations(request: Request, installation_id: int):
        """The person's conversations here, the one asked in last first, `limit` of them (at most
        `ask_store.CONVERSATIONS_MOST`), of the repositories they may still ask about; and the question box to start another
        (`api_home.ask`, `null` where they may ask about nothing).

        `limited` SAYS WHETHER THERE WERE MORE THAN WERE ANSWERED, as `/search` says of its own lists: a console that
        narrows this list in the browser, or calls it all of a person's conversations, would otherwise cut it in silence.
        ONE MORE THAN ASKED FOR IS READ, and never answered."""
        family, status, visible = _reader(request, installation_id)
        most = _whole_number(request, "limit", ask_store.CONVERSATIONS_MOST, 1, ask_store.CONVERSATIONS_MOST)
        offered = console.askable(settings, visible)
        state = UNREADABLE if visible is None else NO_REPOSITORY if not visible.repos else OK
        scope = {"kind": "visible", "state": records.SCOPE_UNREADABLE if visible is None
                 else records.SCOPE_CUT if visible.cut else records.SCOPE_OK}
        if offered is None:
            return JSONResponse({"scope": scope, "state": state, "items": None, "limited": None, "ask": None},
                                headers=_NO_STORE)
        names = {r.id: r.full_name for r in offered}
        with connect() as conn:
            rows = ask_store.conversations(conn, installation_id=installation_id, asked_by_id=int(family.github_user_id),
                                           repository_ids=set(names), most=most + 1)
            ever = console._ever_reviewed(conn, installation_id) > 0
            box = console.ask_context(settings, visible, status=status, ever=ever, last_asked=lambda: ask_store.last_asked(
                conn, installation_id=installation_id, asked_by_id=int(family.github_user_id)))
        return JSONResponse({"scope": scope, "state": state,
                             "items": [listed(row, names[row.repository_id]) for row in rows[:most]],
                             "limited": len(rows) > most,
                             "ask": None if box is None else ask(box)}, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/conversations/{conversation_id}")
    def _conversation(request: Request, installation_id: int, conversation_id: int):
        """One of the person's conversations, every question in the order asked (`question`), and whether another may be
        asked in it now (`can_follow_up`: the account is on and none of its questions is still being answered). A list
        GitHub did not give is `503`."""
        family, status, visible = _reader(request, installation_id)
        offered = console.askable(settings, visible)
        if offered is None:
            raise Problem(503, "github_unavailable", detail="GitHub did not say which repositories you can see",
                          retry_after_s=GITHUB_RETRY_S)
        with connect() as conn:
            questions = ask_store.conversation(conn, installation_id=installation_id, conversation_id=conversation_id,
                                               asked_by_id=int(family.github_user_id))
        names = {r.id: r.full_name for r in offered}
        if not questions or questions[0].repository_id not in names:
            raise Problem(404, "not_found")
        repo = names[questions[0].repository_id]
        pending = any(q.shown == ask_store.PENDING for q in questions)
        return JSONResponse({
            "conversation_id": conversation_id,
            "repository": repository(next(r for r in offered if r.id == questions[0].repository_id)),
            "can_follow_up": status == ALLOWED_STATUS and not pending,
            "questions": [question(q, repo=repo) for q in questions],
        }, headers=_NO_STORE)

    def _bad(name: str, code: str) -> Problem:
        return Problem(400, "validation_failed", fields=[{"name": name, "code": code}])

    def _body(sent: tuple) -> tuple:
        """`(repository_id, text, conversation_id, lang)` of a question's body: a repository's id and the question's text,
        a conversation to follow up (`null` or absent for a new one), and the language its answer is written in (one of
        `language.AVAILABLE`, English when absent). Nothing else is read."""
        body = json_of(*sent)
        if not isinstance(body, dict):
            raise Problem(400, "validation_failed", detail="the body is a JSON object")
        unknown = set(body) - {"repository_id", "text", "conversation_id", "lang"}
        if unknown:
            raise _bad(sorted(unknown)[0], "unknown")
        rid, text = body.get("repository_id"), body.get("text")
        if not isinstance(rid, int) or isinstance(rid, bool):
            raise _bad("repository_id", "invalid")
        if not isinstance(text, str):
            raise _bad("text", "invalid")
        conversation = body.get("conversation_id")
        if conversation is not None and (not isinstance(conversation, int) or isinstance(conversation, bool)):
            raise _bad("conversation_id", "invalid")
        lang = body.get("lang", "en")
        if lang not in language.AVAILABLE:
            raise _bad("lang", "not_offered")
        return rid, text, conversation, lang

    @api.post("/installations/{installation_id}/questions")
    async def _questions(request: Request, installation_id: int):
        """Ask a question about one repository: `202` with the question and its conversation, which the console reads
        until it is answered; or, for the command to scan, `202` with the code scan it queued. The refusals are named
        (`_ask`)."""
        raw, sent = presented(request), (await request.body(), request.headers.get("content-type", ""))
        return await run_in_threadpool(_ask, raw, installation_id, sent)

    def _ask(raw: str, installation_id: int, sent: tuple) -> JSONResponse:
        """IN ORDER: an account that is not on (`409 account_not_allowed`, said before GitHub is asked); the body's shape
        (`400`); the person still reading the account as GitHub answers NOW (`role_now`); the repository by its id among
        the ones they may ask about (`console.askable`: `404` otherwise, `503` when GitHub did not give the list); then
        the question's own refusals, today's (`ask_writes.ask`)."""
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, _account, row = account_of(conn, family.family_id, installation_id)
        if row is None or row[0] != ALLOWED_STATUS:
            raise Problem(409, "account_not_allowed", detail="questions are asked once the account is on")
        rid, text, conversation, lang = _body(sent)
        role_now(connect, now, family, installation_id, github_request)
        visible = diary_access.visible_repositories(
            family.token, installation_id,
            read=lambda token, iid: github.installation_repositories(token, iid, request=github_request))
        offered = console.askable(settings, visible)
        if offered is None:
            raise Problem(503, "github_unavailable", detail="GitHub did not say which repositories you can see",
                          retry_after_s=GITHUB_RETRY_S)
        repo = next((r for r in offered if r.id == rid), None)
        if repo is None:
            raise Problem(404, "not_found")
        actor = console._customer(family)
        with connect() as conn:
            if ask_writes.is_scan(settings, repo, text):
                started = scan_writes.request_code_scan(conn, settings, installation_id=installation_id, repo=repo,
                                                        actor=actor, lang=lang, trigger="ask")
                if started.outcome == scan_writes.NOT_ALLOWED:
                    raise Problem(409, "account_not_allowed", detail="code scans are started once the account is on")
                if started.outcome == scan_writes.NO_KEY:
                    raise Problem(409, "key_missing",
                                  detail="the account stores no Anthropic key of its own; a code scan runs on it")
                if started.outcome == scan_writes.BUSY:
                    raise Problem(503, "busy", detail="another request is starting this repository's scan",
                                  retry_after_s=BUSY_RETRY_S)
                return JSONResponse({"kind": "code_scan", "created": started.outcome == scan_writes.REQUESTED,
                                     "scan_id": started.scan_id}, status_code=202, headers=_NO_STORE)
            asked = ask_writes.ask(conn, installation_id=installation_id, repo=repo, text=text, lang=lang,
                                   conversation_id=conversation, actor=actor)
        if asked.outcome == ask_writes.EMPTY:
            raise Problem(400, "question_empty", detail="write a question first")
        if asked.outcome == ask_writes.TOO_LONG:
            raise Problem(400, "question_too_long", detail="a question is too long", most=ask_store.QUESTION_MOST)
        if asked.outcome == ask_writes.NO_KEY:
            raise Problem(409, "key_missing", detail="the account stores no Anthropic key of its own; questions run on it")
        if asked.outcome == ask_writes.MANY:
            # AT MOST AN HOUR: the count is of the last hour's questions, so the oldest of them leaves it within one.
            raise Problem(429, "ask_rate_limited", detail="many questions were asked in the last hour",
                          retry_after_s=60 * 60, most=ask_store.ASKED_PER_HOUR_MOST)
        if asked.outcome == ask_writes.PENDING:
            raise Problem(409, "answer_pending", detail="a question in this conversation is still being answered")
        if asked.outcome == ask_writes.NOT_FOUND:
            raise Problem(404, "not_found")
        return JSONResponse({"kind": "question", "question_id": asked.question_id,
                             "conversation_id": asked.conversation_id}, status_code=202, headers=_NO_STORE)

    def _thumb(request: Request, installation_id: int, question_id: int, value: Any) -> JSONResponse:
        """The thumb's write once its value is read: GitHub asked now whether the person still reads the account
        (`role_now`), the repositories they may ask about (`console.askable`; `503` when GitHub did not give the list), and
        `ask_writes.thumb`, `404` where it takes none."""
        with connect() as conn:
            family = authenticated(presented(request), conn, now()).family
            account_of(conn, family.family_id, installation_id)
        role_now(connect, now, family, installation_id, github_request)
        visible = diary_access.visible_repositories(
            family.token, installation_id,
            read=lambda token, iid: github.installation_repositories(token, iid, request=github_request))
        offered = console.askable(settings, visible)
        if offered is None:
            raise Problem(503, "github_unavailable", detail="GitHub did not say which repositories you can see",
                          retry_after_s=GITHUB_RETRY_S)
        with connect() as conn:
            question = ask_writes.thumb(conn, installation_id=installation_id, question_id=question_id,
                                        asker=int(family.github_user_id), value=value,
                                        repository_ids={r.id for r in offered})
        if question is None:
            raise Problem(404, "not_found")
        return JSONResponse({"question_id": question_id, "feedback": _FEEDBACK[value] if value in _FEEDBACK else None},
                            headers=_NO_STORE)

    @api.put("/installations/{installation_id}/questions/{question_id}/feedback")
    async def _feedback(request: Request, installation_id: int, question_id: int):
        """The asker's thumb on an answered question: `{"value": "up"}` or `{"value": "down"}`, a second press replacing the
        first. Only the asker, only on an answer, only about a repository they may still ask about (`404` otherwise)."""
        presented(request)
        body = json_of(await request.body(), request.headers.get("content-type", ""))
        if not isinstance(body, dict) or set(body) != {"value"} or body["value"] not in ("up", "down"):
            raise Problem(400, "validation_failed", fields=[{"name": "value", "code": "not_offered"}],
                          offered=["up", "down"])
        value = 1 if body["value"] == "up" else -1
        return await run_in_threadpool(_thumb, request, installation_id, question_id, value)

    @api.delete("/installations/{installation_id}/questions/{question_id}/feedback")
    def _feedback_gone(request: Request, installation_id: int, question_id: int):
        """The asker's thumb taken back, on the same terms as `PUT`'s."""
        return _thumb(request, installation_id, question_id, None)
