"""A screen of the new console that broke, said to the server (2026-12-11): `POST /api/v1/console-errors`, which keeps it
(`crash_reports`, whose docstring says what is kept and what never is) for the operator's overview.

ONLY A SIGN-IN SENDS ONE, so the table is not open to the world; and the account a report names is kept only if the sign-in
reads it, so a report cannot file a break under somebody else's account. Answers `202 {"kept": …}` whether or not it was
counted: a console that broke does not retry, and has no use for a refusal beyond its word.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, ContextManager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from diffox.service import crash_reports
from diffox.service.api import Problem
from diffox.service.api_accounts import account_of
from diffox.service.api_auth import authenticated, json_of, presented
from diffox.service.settings import Settings


def _account(conn: Any, family_id: int, sent: Any) -> "int | None":
    """The account a report names, if it is a whole number the sign-in reads; `None` for anything else."""
    if not isinstance(sent, int) or isinstance(sent, bool) or sent <= 0:
        return None
    try:
        account_of(conn, family_id, sent)
    except Problem:
        return None
    return sent


def mount(api: FastAPI, settings: Settings, *, connect: Callable[[], ContextManager[Any]],
          now: Callable[[], dt.datetime]) -> None:
    """Add `POST …/console-errors` to the API's application."""

    @api.post("/console-errors")
    async def _report(request: Request):
        """Keep one break the console said (`crash_reports.report_of`'s fields, and `installation_id`): `400` naming a
        field that is not one, `202` otherwise."""
        raw, sent = presented(request), (await request.body(), request.headers.get("content-type", ""))
        return await run_in_threadpool(_take, raw, sent)

    def _take(raw: str, sent: tuple) -> JSONResponse:
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            body = json_of(*sent)
            try:
                report = crash_reports.report_of(body)
            except ValueError as wrong:
                raise Problem(400, "validation_failed", fields=[{"name": str(wrong), "code": "invalid"}]) from None
            kept = crash_reports.record(conn, report, _account(conn, family.family_id, body.get("installation_id")))
        return JSONResponse({"kept": kept}, status_code=202)
