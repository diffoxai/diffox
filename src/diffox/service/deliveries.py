"""The concrete `DeliveryClient` the lost-delivery scan needs, and the scan's entry point.

`reconcile.DeliveryClient` was a Protocol with two `...` bodies and `reconcile()` took an
instance nobody built. The scan was fully written and fully tested against fakes, and
nothing could run it — so §5.1(b)'s second design rule was true of the library and false
of the deployment.

🔴 THESE TWO CALLS TAKE THE APP JWT AND NOT AN INSTALLATION TOKEN. `/app/hook/deliveries`
is a property of the APP, not of any installation: it lists what GitHub sent US, across
every customer. An installation token is scoped to one account and answers 404 here — the
same shape of silent failure the Protocol's docstring warns about for `guid` versus `id`.
So this client mints a JWT per scan and never touches `TokenCache`.

WHY A TIMER AND NOT THE WORKER LOOP. The worker is already long-lived and already holds a
connection, which is the argument for putting the scan there. Against it: the loop's
connection is a CLAIM — an open transaction for the length of a review — so a scan run
"between deliveries" is a scan whose place in the transaction sequence a reader has to
work out. And a systemd timer's schedule is visible in `systemctl list-timers`, where an
operator can see when it last ran and whether it did; an interval inside a loop is
visible nowhere. The scan is also the thing you want to run BY HAND after an outage.
"""
from __future__ import annotations

import datetime as dt
import sys
import urllib.parse
from typing import Any, Optional, Sequence

# THE CLASS IS `reconcile`'s, beside the Protocol whose contract it belongs to; that
# module imports nothing but `states`, so taking the name here costs no extra.
from diffox.service.reconcile import TruncatedListing

#: How many pages of `PER_PAGE` one scan will walk before it stops and says so.
#:
#: A BOUND ON ONE SCAN'S REQUESTS, NOT A CLAIM ABOUT THE WINDOW. This comment said an
#: invite-only beta does not fill `MAX_PAGES * PER_PAGE` deliveries in GitHub's three
#: days; the service stopped being one, and every row GitHub sends counts here — each
#: inline comment this service posts comes back as a delivery of its own. Past the bound
#: the walk raises `reconcile.TruncatedListing` WITH the pages it read, and the scan
#: compares those: they are the newest, the timer is hourly, so a delivery is on them for
#: as many scans as it takes that many newer ones to arrive.
MAX_PAGES = 5
PER_PAGE = 100


class AppDeliveries:
    """`reconcile.DeliveryClient` over the real API.

    `jwt_for` is injected rather than the settings, because what this needs is one short
    string and the thing that produces it reads a private key off disk — a seam worth
    keeping so this class is testable without one.
    """

    def __init__(self, *, jwt_for, request=None, max_pages: int = MAX_PAGES) -> None:
        self._jwt_for = jwt_for
        self._request = request
        self._max_pages = max_pages

    def _call(self, method: str, path: str) -> tuple[int, dict]:
        request = self._request
        if request is None:
            from diffox.service.github import request  # noqa: PLC0415
        return request(method, path, token=self._jwt_for())

    def list_deliveries(self) -> Sequence[Any]:
        """Every delivery GitHub will still talk about, newest first — or
        `TruncatedListing`, carrying the pages read, when `max_pages` came first.

        Pagination is this class's job — the Protocol says so — and the JWT is minted once
        per PAGE rather than once per scan: a five-page walk can outlive a JWT whose
        lifetime is minutes, and a 401 on page four would read as an empty tail.

        🔴 CURSORS, NOT PAGE NUMBERS, AND THIS ENDPOINT REFUSES THE OTHER ONE. Measured
        against GitHub on 2026-08-26: `?per_page=100` answers **200** and
        `?per_page=100&page=1` answers **422**. The first version of this walk sent
        `&page=1` on its very first request, so the scan had never listed anything since
        the day it shipped — every run reported `COULD NOT ASK GitHub (GitHubError)` and
        `listed=?`, honestly, into a journal nobody read. The record was right and the
        recovery mechanism for the whole queue was dead.

        The cursor comes out of the `Link` header via `github.next_link`; a listing that
        stops handing one out is the last page.
        """
        rows: list[Any] = []
        cursor: Any = None
        for _page in range(self._max_pages):
            path = f"/app/hook/deliveries?per_page={PER_PAGE}"
            if cursor:
                path += f"&cursor={urllib.parse.quote(str(cursor), safe='')}"
            _status, payload = self._call("GET", path)
            rows.extend(payload.get("items") or [])
            cursor = payload.get("next_cursor")
            if not cursor:
                return rows
        raise TruncatedListing(
            f"the delivery listing did not end within {self._max_pages} pages of "
            f"{PER_PAGE}; the {len(rows)} rows read are the newest and travel with this",
            rows,
        )

    def redeliver(self, delivery: Any) -> None:
        """Ask GitHub to send it again.

        `delivery` is the listing's NUMERIC `id`. The Protocol's docstring is the warning
        and it is repeated here because this is the call that pays: the same listed object
        carries `guid`, which is our primary key, and this endpoint answers 404 to it —
        silently, once per lost review.
        """
        if not isinstance(delivery, int) or isinstance(delivery, bool):
            raise TypeError(
                f"redeliver takes the listing's numeric id, not {type(delivery).__name__}"
                " — the guid is a string and this endpoint 404s on it"
            )
        self._call("POST", f"/app/hook/deliveries/{delivery}/attempts")


# --- the scan as a process ------------------------------------------------------


def _report_lines(report, stranded) -> list[str]:
    """What one scan says about itself, with `None` never printed as `0`.

    🔴 THE WHOLE POINT OF `ReconcileReport` IS THAT ITS COUNTS ARE `Optional[int]`, and a
    printer that renders `None` as `0` throws that away at the last step — an operator
    reading "0 missing" would see the same line whether GitHub answered or the scan could
    not ask at all. `?` is not decoration; it is the difference the report exists to keep.

    🔴 AND THE FIRST VERSION KEPT THE `?` AND THREW AWAY THE REASON. It reached for
    `getattr(report, "could_not_ask", None)` and `getattr(stranded, "total", None)` —
    neither of which is a field on either dataclass. The real names are `listing_error`
    and `stranded`, so every count printed `?` with NO explanation beside it, which is
    the exact half-record this function exists to prevent. Found by deploying it: the
    first real scan on the box printed six question marks and said nothing about why.

    The tests could not have caught it. They used stub classes carrying the names the
    PRINTER used, so the doubles agreed with the printer and neither agreed with the
    code — CLAUDE.md's "a fixture must be verified against a real artifact", arriving as
    a fixture verified against the wrong object.

    SO THE FIELDS ARE READ BY ATTRIBUTE AND NEVER THROUGH `getattr` WITH A DEFAULT. A
    rename now breaks this function loudly instead of blanking its output, and
    `test_the_printer_names_every_field_the_REPORTS_actually_have` derives the names from
    `dataclasses.fields` so the break arrives in CI rather than on the box.
    """
    def n(value):
        return "?" if value is None else str(value)

    lines = [
        f"reconcile: listed={n(report.listed)} missing={n(report.missing)} "
        f"expired={n(report.expired)} requested={n(report.requested)} "
        f"refused={n(report.refused)} unusable={n(report.unusable)}"
    ]
    if report.listing_error:
        lines.append(f"reconcile: COULD NOT ASK GitHub ({report.listing_error})")
    if report.truncated:
        # ITS OWN LINE, because the counts above are then over the newest pages only and
        # "missing=0" beside "listed=500" would otherwise read as a whole window.
        lines.append(f"reconcile: THE LISTING WAS CUT at {n(report.listed)} rows — the "
                     "newest were compared, anything older was not asked about")
    lines.append(
        # `grace` is printed beside the count because the count means nothing without
        # it: "3 stranded" is a different fact at a five-minute threshold than at an
        # hour. The test that derives these names from the dataclass is what noticed it
        # was missing.
        f"stranded: rows={n(stranded.stranded)} after={stranded.grace} "
        f"by_state={stranded.by_state} oldest={stranded.oldest} since={stranded.since}"
    )
    if stranded.scan_error:
        lines.append(f"stranded: COULD NOT SCAN ({stranded.scan_error})")
    return lines


def main(argv: "list[str] | None" = None) -> int:
    """`diffox-reconcile`: ask GitHub what it sent, and count what is stuck.

    EXIT 0 EVEN WHEN THE SCAN COULD NOT ASK. A timer unit that goes red on a 502 is a
    timer an operator disables; the reason is on stdout and in `ReconcileReport`, which is
    where `CLAUDE.md`'s "an absorbed error must reach the caller" is satisfied. What this
    must never do is print a clean line it did not measure — see `_report_lines`.
    """
    import argparse  # noqa: PLC0415

    from diffox.service import api_store, diary_jobs, diary_store  # noqa: PLC0415
    from diffox.service.appjwt import app_jwt  # noqa: PLC0415
    from diffox.service.db import connect  # noqa: PLC0415
    from diffox.service.records import (  # noqa: PLC0415
        forget_held_text,
        forget_old_bodies,
        queue_missing_diary_starts,
        sweep_forged,
        sweep_sessions,
    )
    from diffox.service.reconcile import reconcile, scan_stranded  # noqa: PLC0415
    from diffox.service.settings import load  # noqa: PLC0415

    parser = argparse.ArgumentParser(
        prog="diffox-reconcile",
        description="Ask GitHub for deliveries we never recorded, and count stuck rows.",
    )
    parser.add_argument("--max-pages", type=int, default=MAX_PAGES)
    args = parser.parse_args(argv)

    # BY MODULE, NOT BY NAME, so a test patches the seam the code actually uses — the
    # network fence in `conftest.py` is what caught the first version,
    # which imported the names and reached `https://api.github.com/app` from a test.
    from diffox.service import app as app_mod  # noqa: PLC0415
    from diffox.service import webhook as webhook_mod  # noqa: PLC0415

    settings = load()
    client = AppDeliveries(jwt_for=lambda: app_jwt(settings), max_pages=args.max_pages)
    with connect(settings) as conn:
        report = reconcile(conn, client)
        stranded = scan_stranded(conn)
        # THE RETRY THE SCAN REFUSES TO BE (see `webhook.redecide`): a `received` row
        # older than the grace period is decided again over its stored, verified bytes.
        # Measured on the box 2026-09-05: four merge events stranded for two days by a
        # lock the review itself held; an hourly retry closes them once the review ends.
        # The App's identity is asked for once; absent, bot-loop detection falls back
        # to "is the author a Bot", which is the conservative answer.
        mention, bot_id = app_mod.derived_identity(settings)
        redecided = webhook_mod.redecide_stranded(conn, settings, our_bot_id=bot_id, our_mention=mention)
        # A FINDING'S TEXT IS NOT STORED: whatever an earlier version left goes on the first tick.
        forgotten = forget_held_text(conn)
        # THE CUSTOMER'S EXPIRED SESSIONS, on the same timer (customer-panel spec §3):
        # a row past its `expires_at` is already refused on read; this is the sweep that
        # keeps the table from being a list of everyone who ever signed in.
        swept = sweep_sessions(conn)
        # AND THE API'S SIGN-INS (`api_store.sweep`): a family past its end, and one whose sign-in was never finished
        # and still holds a GitHub token nobody can reach.
        api_swept = api_store.sweep(conn)
        # THE STRANGERS' ROWS, on the same timer and after `reconcile` above has already
        # asked GitHub about everything inside the redelivery window: a `forged` row is an
        # unsigned request this service stored before it could know the signature was
        # wrong, and nothing had ever deleted one. The window is `REDELIVERY_WINDOW`, so
        # what goes is only what GitHub itself will no longer re-send.
        forged = sweep_forged(conn)
        # THE BODIES OF SETTLED DELIVERIES, on the same timer: past `BODY_KEPT_DAYS` a body
        # keeps only what an admission still asks of it (`records.forget_old_bodies`), and
        # the title, the description and the comments a person wrote go.
        bodies = forget_old_bodies(conn)
        # THE REPO DIARY'S HOURLY ERRANDS (the first three here; the summaries' catch-up follows), on the same connection. An uninstalled account's diary is forgotten
        # after thirty days (`KEPT_AFTER_UNINSTALL_DAYS`); an installation allowed before the diary existed is started,
        # because it will not be admitted again; and a backfill a block stopped is run again once its installation is
        # `allowed`. Each is idempotent, so a second hour answers 0.
        diary_forgotten = diary_store.forget_uninstalled_diary(conn)
        diary_started = queue_missing_diary_starts(conn)
        diary_resumed = diary_jobs.resume_stopped_backfills(conn)
        # AND THE SUMMARIES' CATCH-UP, the fourth errand: one installation's unsummarised changes per tick, queued as jobs the
        # worker runs. It runs in a savepoint of its own and says a failure in the journal, because the sweeps above and the
        # errands below share this transaction and a pass that raised would roll them all back.
        diary_summaries = diary_jobs.queue_summary_catch_up(conn)
        # WHAT WAS HELD FOR AN ACCOUNT'S OWN KEY: the holds past their window lapse, and a hold written after the key's save
        # had already released is released now (`records.release_what_the_key_held`). In a savepoint of its own, for the
        # summaries' reason above.
        key_held_released = _key_held_errand(conn)
        # THE CONSOLE'S QUESTIONS PAST THEIR THIRTY DAYS (`ask_store.KEPT_DAYS`, the build plan's retention), deleted on the
        # same timer; the charges taken while diffox charged stay in the ledger. Idempotent: a second hour answers 0.
        from diffox.service import ask_store  # noqa: PLC0415
        questions_forgotten = ask_store.forget_old(conn)
        # THE CONSOLE'S SECURITY REPORTS (build plan part 2): scans past their thirty days deleted, and a first report
        # queued for every allowed installation never scanned, once per UTC day at most, while the switch names anything.
        # In a savepoint of its own for the summaries' reason above: a failure here must not roll back the sweeps.
        scans_forgotten, scan_starts = _scan_errands(conn, settings)
        # THE CONSOLE'S CODE SCANS (build plan part 3) past their thirty days, deleted on the same timer and in a savepoint
        # of their own for the same reason; the charges taken while diffox charged stay in the ledger.
        code_scans_forgotten = _code_scan_errand(conn)
        # THE CONSOLE'S SCHEDULED CODE SCANS (build plan part 3c): for the repositories whose own settings switch it on, one
        # scan a week at the most and only when the branch has moved. LAST OF THE ERRANDS THAT WRITE, because it takes each
        # repository's scan lock with a `SET LOCAL lock_timeout` that lasts to the end of this transaction, and in a savepoint
        # of its own for the summaries' reason above.
        code_scans_on_their_own = _code_scan_schedule_errand(conn, settings)
    for line in _report_lines(report, stranded):
        print(line)
    print(f"diffox: stranded re-decided: tried {redecided['tried']}, "
          f"decided {redecided['decided'] or '{}'}, left {redecided['left']}")
    print(f"diffox: sessions swept: {swept}")
    print(f"diffox: api sign-ins swept: {api_swept}")
    print(f"diffox: forged deliveries swept: {forged}")
    print(f"diffox: held finding texts forgotten: {forgotten}")
    print(f"diffox: old delivery bodies forgotten: {bodies}")
    print(f"diffox: diary rows forgotten: {diary_forgotten}")
    print(f"diffox: diary starts queued: {diary_started}")
    print(f"diffox: diary backfills resumed: {diary_resumed}")
    print("diffox: diary summaries queued: " + ("FAILED, see above" if diary_summaries is None else str(diary_summaries)))
    print("diffox: held for a key, released: "
          + ("FAILED, see above" if key_held_released is None else str(key_held_released)))
    print(f"diffox: console questions forgotten: {questions_forgotten}")
    print("diffox: security scans forgotten: " + ("FAILED, see above" if scans_forgotten is None else str(scans_forgotten))
          + "; first reports queued: " + ("FAILED, see above" if scan_starts is None else str(scan_starts)))
    print("diffox: code scans forgotten: "
          + ("FAILED, see above" if code_scans_forgotten is None else str(code_scans_forgotten)))
    print("diffox: code scans on their own: " + _schedule_said(code_scans_on_their_own))
    return 0


def _key_held_errand(conn: Any) -> Optional[int]:
    """How many deliveries held for an account's own key were released (`records.release_what_the_key_held`), or None when
    the errand failed (said on stderr).

    THE HOLDS PAST `records.BODY_KEPT_DAYS` LAPSE FIRST (`records.lapse_key_holds`), and the count is said on
    its own line whatever it is, so a lapse that found nothing reads differently from one that never ran: a held body is
    otherwise kept for as long as its account stores no key. A lapsed hold's body goes with the next tick's
    `forget_old_bodies`, which runs before this errand."""
    from diffox.service.records import lapse_key_holds, release_what_the_key_held  # noqa: PLC0415 - as the tick's other errands import

    try:
        with conn.transaction():
            lapsed = lapse_key_holds(conn)
            print(f"diffox: held for a key, lapsed: {lapsed}")
            return release_what_the_key_held(conn)
    except Exception as exc:  # noqa: BLE001 - one errand's failure is reported, the others are kept
        print(f"diffox: the key-held errand failed: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
        return None


def _code_scan_errand(conn: Any) -> Optional[int]:
    """How many code scans were forgotten (`code_scan_store.forget_old`), or None when the errand failed (said on stderr)."""
    from diffox.service import code_scan_store  # noqa: PLC0415

    try:
        with conn.transaction():
            return code_scan_store.forget_old(conn)
    except Exception as exc:  # noqa: BLE001 - one errand's failure is reported, the others are kept
        print(f"diffox: the code scans' errand failed: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
        return None


#: What the schedule's errand answers when the code switch names nothing: it was not asked, which is not the same record as a run
#: that found nothing due.
_SCHEDULE_NOT_ASKED = "not asked"


def _code_scan_schedule_errand(conn: Any, settings: Any) -> "Any | None":
    """The scheduled code scans' errand (`code_scan_store.queue_due`): its `DueRun`, `_SCHEDULE_NOT_ASKED` while `settings.code_scan_repos`
    names nothing (an empty switch is the rollback and must queue nothing, as the security checks' errand has it), or None when
    the errand failed (said on stderr)."""
    from diffox.service import code_scan_store  # noqa: PLC0415

    try:
        # THE SWITCH IS READ INSIDE THE TRY, as the other errands read theirs: nothing an errand does may take the hourly run down.
        if not settings.code_scan_repos:
            return _SCHEDULE_NOT_ASKED
        with conn.transaction():
            return code_scan_store.queue_due(conn, settings)
    except Exception as exc:  # noqa: BLE001 - one errand's failure is reported, the others are kept
        print(f"diffox: the scheduled code scans' errand failed: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
        return None


def _schedule_said(result: "Any | None") -> str:
    """The journal's line for `_code_scan_schedule_errand`, every figure named: a run that found nothing due, one that left the
    repositories whose accounts store no key, one left over by the hour's ceiling and one that died read differently."""
    if result is None:
        return "FAILED, see above"
    if result == _SCHEDULE_NOT_ASKED:
        return _SCHEDULE_NOT_ASKED + " (the code switch names nothing)"
    return (f"{result.queued} queued; {result.scheduled} switched on, {result.due} due, "
            f"{result.no_key} left for a missing Anthropic key, "
            f"{result.over_limit} left for a later hour, {result.waiting} already waiting, {result.busy} busy")


def _scan_errands(conn: Any, settings: Any) -> "tuple[Optional[int], Optional[int]]":
    """`(scans forgotten, first reports queued)`, or `(None, None)` when the errand failed (said on stderr). The starts are
    queued only while `settings.scan_repos` names anything: an empty switch is the rollback, and must queue nothing."""
    from diffox.service import scan_store  # noqa: PLC0415

    try:
        with conn.transaction():
            forgotten = scan_store.forget_old(conn)
            day = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
            starts = scan_store.queue_missing_starts(conn, day=day) if settings.scan_repos else 0
        return forgotten, starts
    except Exception as exc:  # noqa: BLE001 - one errand's failure is reported, the others are kept
        print(f"diffox: the security scans' errand failed: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
        return None, None
