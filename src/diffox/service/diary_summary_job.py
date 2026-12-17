"""The repo diary's summary job: read one change, ask a model for one sentence, store the sentence (P2 plan, Task 6).

PLAIN CALLS, AT MOST `SUMMARY_CALLS` PER CHANGE, FREE FOR EVERY ACCOUNT. `diary_summary` holds what is sent and how a reply is
judged, `diary_store` holds the ledger and the one UPDATE; this module is the order they run in. Every GitHub read comes before
the first write, and no step commits: the queue claim that runs the job owns the transaction (`diary_store`'s header).

THE LEDGER IS WHAT SAYS A CHANGE WAS TRIED. An `invalid` row is written as soon as its reply is parsed, so a second call that
fails afterwards leaves the paid first one on record. An accepted reply is STORED FIRST and its `ok` row written after it,
because the sentence's cost is the sum of everything the ledger holds for the change plus this call, and a store that wrote
nothing (the row became another kind, or left `final`, while GitHub and the model were being read without a lock) is said in
that row's `reason` (`row_changed`) rather than lost.

WHAT A FAILED CALL IS DEPENDS ON WHO IS REFUSING. The organisation's own refusal (a spent balance, a spend cap, a rate limit) is
not this change's fault and lasts: `queue.Later` for an hour, nothing recorded, so a day of changes does not each burn an
attempt and a ledger row on the same lapse. A transient failure BEFORE the stream opened waits a few retry spacings, also
unrecorded; one AFTER it opened may already have been billed, so it is a call (`invalid`, reason the exception's class name) and
counts against `SUMMARY_CALLS`, which bounds the money per change. Only a 400 that is neither is the REQUEST's own fault, and
that is recorded `refused` and not tried again. `queue.Later` does not roll the
transaction back (`worker.run_once` rolls back only an aborted one, before it releases the row), so a first reply recorded
`invalid` survives a second call that waits. The one thing that can be lost is a row written in a transaction that was already
aborted, which no row of this job is.

NOTHING BUT THE SENTENCE IS KEPT. The pull request's description, the diff and the reply's own text are read, sent and dropped:
the ledger holds counts, a dollar figure and a reason word from a fixed vocabulary, and so does the journal line.
"""
from __future__ import annotations

import collections
import json
import math
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Iterator, Optional

from diffox.llm import client as llm
from diffox.service import diary, diary_jobs, diary_store, github, preferences, queue, records
from diffox.service import diary_summary as ds
from diffox.service.diary_store import Target
from diffox.service.identity import diary_summary_id
from diffox.service.states import KIND_DIARY_SUMMARY, STATE_PENDING
from diffox.service.worker import WorkerError

#: How long an organisation-level refusal waits before the change is tried again: a lapse (a balance, a cap, a limit) that is
#: not over in minutes, so a shorter wait would only come back to the same answer. A POLICY AND NOT A MEASUREMENT.
ORGANISATION_REFUSAL_WAIT_S = 3600
#: How long a transient failure waits, in retry spacings (`queue.RETRY_SPACING_S`).
TRANSIENT_WAIT_SPACINGS = 5
#: How long a summary job waits when its account stores no Anthropic key while the deployment requires one (`ds.WAITS_FOR_KEY`,
#: step 6 of the own-key program): the hourly catch-up's own rhythm, so a key stored now is a sentence within the hour. Only a job
#: queued before the hold began meets it — the queue queues nothing for such an account — and it waits rather than ending,
#: because an ended job's delivery would keep the catch-up from ever offering the change again (`diary_store.unsummarised`).
#: A POLICY AND NOT A MEASUREMENT.
NO_KEY_WAIT_S = 3600

#: The statuses GitHub answers when a change is not there to read: not found, gone and unavailable for legal reasons. The same
#: answer comes on every attempt, so the job records it and stops instead of spending the queue's attempts on it.
_NOT_READABLE = (404, 410, 451)


#: How many installations' own seats a process keeps at once (`Summariser.seat`). A seat is a client and what was learned
#: about its key's organisation; the least recently used one is dropped, and an installation whose seat was dropped gets a
#: new one, and pays one refused call again to learn what the old one knew. A bound and not a measurement: a process
#: must not grow by a client for every customer it ever summarised for.
OWN_SEATS_KEPT = 64


class _Standing:
    """What a process has learned about ONE organisation's standing with the vendor, and nothing about any other.

    AN ORGANISATION-LEVEL REFUSAL IS REMEMBERED FOR THE PROCESS (`refused_until`, on `clock`): while the vendor refuses the key, a
    queued job that read GitHub first would spend a token mint and the change's reads of the customer's own budget only to
    learn what the last job learned. `wait_s()` answers how long the next job must wait, `None` when it may go on. A restart
    forgets it, and then one job pays the reads again.

    ONE OF THESE PER KEY'S OWNER. The operator's is the `Summariser` itself; an installation that spends its own key has an
    `OwnSeat`. Kept in one place for both, a customer's revoked key stopped every installation's summaries for an hour,
    and the operator's spent credit stopped the customers who pay for their own."""

    clock: Callable[[], float]
    refused_until: Optional[float]

    def refused(self) -> None:
        """The vendor has refused the organisation: no job asks before `ORGANISATION_REFUSAL_WAIT_S` has passed."""
        self.refused_until = self.clock() + ORGANISATION_REFUSAL_WAIT_S

    def wait_s(self) -> Optional[int]:
        """Whole seconds still to wait, at least 1, or `None` when no refusal is being waited out. A refusal that has run its
        time is forgotten here, so a call made after it is a call made with nothing remembered: that is the memory's only clearing,
        because a call is made only when this answers `None`."""
        if self.refused_until is None:
            return None
        remaining = self.refused_until - self.clock()
        if remaining <= 0:
            self.refused_until = None
            return None
        return max(1, math.ceil(remaining))


class OwnSeat(_Standing):
    """One installation's summaries on its own key: the client built on that key, with no backup behind it, and what the
    process has learned about THAT key's organisation. Kept by `Summariser.seat` for as long as the installation's key is
    the one it was built on."""

    key_owner = records.KEY_OWNER_CUSTOMER

    def __init__(self, key: str, client: Any, clock: Callable[[], float]) -> None:
        self.key = key
        self._client = client
        self.clock = clock
        self.refused_until: Optional[float] = None

    def client(self) -> Any:
        return self._client


class Summariser(_Standing):
    """What a worker process holds to make summary calls: a way to build the model client, the box's default language and what
    the process has learned about the organisation's standing.

    `client_for()` is called when a call is about to be made and never before, and the client it builds is kept for the process:
    the seat's builder makes two SDK clients and an `httpx` pool each time, and a worker that summarised a thousand changes would
    make a thousand of them. A builder that raises (no key) raises out of the first call, so the failure is this job's and the
    other diary jobs, which never ask, are not touched.

    THE SUMMARISER IS ITSELF THE OPERATOR'S SEAT (`key_owner` None): its client and its standing are the worker's own key's.
    `seat()` answers whose key one installation's summaries spend: this object, or an `OwnSeat` for an installation that
    stored a key of its own (`own_key_for`, `handler._own_key_of`; built by `own_client_for`, which hands that key no backup).
    An own seat is kept (`OWN_SEATS_KEPT`) so a backfill of a thousand changes builds one client and learns a refusal once; a
    key typed again is another key and gets another seat, and an installation that removed its key is forgotten here."""

    key_owner: Optional[str] = None

    def __init__(self, client_for: Callable[[], Any], default_lang: str, clock: Callable[[], float] = time.monotonic, *,
                 own_key_for: "Callable[[Any, int], Optional[str]] | None" = None,
                 own_client_for: "Callable[[str], Any] | None" = None) -> None:
        self.client_for = client_for
        self.default_lang = default_lang
        self.clock = clock
        self.refused_until: Optional[float] = None
        self._client: Any = None
        self.own_key_for = own_key_for
        self.own_client_for = own_client_for
        self._own: "collections.OrderedDict[int, OwnSeat]" = collections.OrderedDict()

    def client(self) -> Any:
        """The process's one client, built by `client_for` on the first call that needs it."""
        if self._client is None:
            self._client = self.client_for()
        return self._client

    def seat(self, conn: Any, installation_id: int) -> "Summariser | OwnSeat":
        """Whose key this installation's summary calls go out on: its own seat where it stored a key, this object otherwise.

        A stored key that cannot be opened raises out of `own_key_for` (`WorkerError`, in the vault's own words): the job
        fails with that reason, and the change is never summarised on the worker's key instead."""
        key = self.own_key_for(conn, installation_id) if self.own_key_for is not None else None
        if key is None:
            self._own.pop(installation_id, None)
            return self
        if self.own_client_for is None:
            raise WorkerError(f"installation {installation_id} stored a key of its own and this worker was given no way "
                              "to build a summary client on one")
        held = self._own.get(installation_id)
        if held is None or held.key != key:
            held = OwnSeat(key, self.own_client_for(key), self.clock)
        self._own[installation_id] = held
        self._own.move_to_end(installation_id)
        while len(self._own) > OWN_SEATS_KEPT:
            self._own.popitem(last=False)
        return held


def summary_body(*, installation_id: int, repository_id: int, repo: str, sha: str, row_kind: str) -> bytes:
    """THE ONE SHAPE of a summary job's body, which `summary_ids` reads back: the ids that name the change, and nothing of it."""
    return json.dumps({"installation": {"id": installation_id}, "repository": {"id": repository_id, "full_name": repo},
                       "sha": sha, "row_kind": row_kind}, separators=(",", ":")).encode()


def summary_ids(delivery: Any) -> tuple[int, int, str, str, str]:
    """`(installation_id, repository_id, repo, sha, row_kind)` of a summary job's body; a body that is not one is `WorkerError`."""
    try:
        body = json.loads(delivery.body)
        found = (body["installation"]["id"], body["repository"]["id"], body["repository"]["full_name"], body["sha"],
                 body["row_kind"])
    except (ValueError, KeyError, TypeError):
        raise WorkerError(f"delivery {delivery.delivery_id} was queued as a diary summary and its body is not one") from None
    if not (isinstance(found[0], int) and isinstance(found[1], int) and all(isinstance(x, str) for x in found[2:])):
        raise WorkerError(f"delivery {delivery.delivery_id} was queued as a diary summary and its body is not one")
    return found


def facts_of(conn, installation_id: int, repository_id: int, repo: str) -> ds.Facts:
    """What `ds.decide` reads, from the database: the installation's status, whether reviews are off for THIS repository (the
    account's ceiling and the repository's own mode, as `preferences.resolve` combines them), what a backfill has already sent,
    and whether the account's work waits for its own Anthropic key — the one gate's answer (`records.held_back`, step 6 of
    the own-key program)."""
    in_repository, in_installation = diary_store.backfill_calls(conn, installation_id, repository_id)
    return ds.Facts(
        status=diary_store.installation_state(conn, installation_id),
        reviews_off=preferences.resolve(conn, installation_id, repo, repository_id=repository_id).per_pr_cap == 0,
        backfill_in_repository=in_repository, backfill_in_installation=in_installation,
        keyless=records.held_back(conn, installation_id) == records.HELD_NO_KEY)


def language_of(conn, installation_id: int, default_lang: str) -> str:
    """The language the summary is written in: the installation's own, else the box's default; a code outside `records.LANGS` (in
    the column or in the default) reads as the next one down, and the last is English."""
    for code in (records.installation_lang(conn, installation_id), default_lang):
        if code in records.LANGS:
            return code
    return "en"


def _sum(costs: list) -> Optional[Decimal]:
    """Their sum, `None` when any is `None`: a total over a figure nobody measured is not a smaller total, it is no total."""
    if any(cost is None for cost in costs):
        return None
    return sum((cost if isinstance(cost, Decimal) else Decimal(str(cost)) for cost in costs), Decimal(0))


def _status_of(exc: BaseException) -> Optional[int]:
    status = getattr(exc, "status_code", None)
    return status if isinstance(status, int) and not isinstance(status, bool) else None


def classify(exc: BaseException) -> Optional[str]:
    """What a failed call means: `"opened"` (it failed AFTER the stream opened: the request was accepted and may have been billed,
    so it is a call that was made, recorded and counted), `"organisation"` (the key's organisation refuses: wait long, record
    nothing), `"transient"` (it failed BEFORE the stream opened: wait a little, record nothing), `"refused"` (a 400 that is the
    request's own fault: record it, stop) or `None` (anything else, which propagates). By `llm.client`'s own predicates, and not by
    status alone: the vendor sends a spent balance and a spend limit as a 400, the same status as a malformed request."""
    try:
        import anthropic  # noqa: PLC0415 - lazily, as the client does
    except ImportError:
        return None
    if llm.stream_opened(exc):
        return "opened"
    status = _status_of(exc)
    if llm.refuses_organisation(exc):
        return "organisation"
    if isinstance(exc, (anthropic.APIConnectionError, anthropic.APITimeoutError)):
        return "transient"
    if status is not None and (status in (408, 409) or status >= 500):
        return "transient"
    if isinstance(exc, anthropic.APIStatusError) and status == 400:
        return "refused"
    return None


def _usage_of(client: Any, before: int) -> Optional[dict]:
    """The row of the call just made: the LAST one the client appended (a call that failed over left a cost-0.0 row first),
    `None` when it appended none, which a measurement can then say."""
    usage = client.usage
    return usage[-1] if len(usage) > before else None


def _measured(row: Optional[dict]) -> dict:
    """The ledger's figures of a usage row: `None` for each it does not have, never 0."""
    if row is None:
        return dict(input_tokens=None, output_tokens=None, cost_usd=None, stop_reason=None, seconds=None)
    return dict(input_tokens=row.get("input"), output_tokens=row.get("output"), cost_usd=row.get("cost"),
                stop_reason=row.get("stop_reason"), seconds=row.get("seconds"))


def _ask(client: Any, lang: str, user: str) -> tuple:
    """One call: `(text, error, usage row)`. The row is read, and then every row this call appended is dropped, so a client kept for
    the life of the process does not keep a dict per call it ever made. A reply the model cut off before any text
    (`llm.TruncatedResponse`, raised after a call that was billed) is the empty reply, which `ds.parse` refuses as `not_json`: the
    call was made and is recorded like any other unusable one. Any other exception is handed back, not raised, so the caller can
    classify it after the row has been read."""
    before = len(client.usage)
    try:
        try:
            text, error = client.complete_text(system=ds.system_text(lang), user=user, model=diary.SUMMARY_MODEL, think=False,
                                               max_tokens=ds.MAX_TOKENS), None
        except llm.TruncatedResponse:
            text, error = "", None
        except Exception as exc:  # noqa: BLE001 - classified by the caller; what is not the vendor's answer propagates unchanged
            text, error = None, exc
        return text, error, _usage_of(client, before)
    finally:
        del client.usage[before:]


@dataclass(frozen=True)
class Attempt:
    """One model call and what came of it, for whoever is asking for a sentence: the diary's job here, and the review's change
    line (`service/change_sentence`). `number` is the call's place in the change's `SUMMARY_CALLS`.

    `figures` are `_measured`'s, `row` is the client's own usage row for the call (`None` when it appended none) and `error` the
    exception a failed call raised, with `kind` its `classify`. `reply` is `ds.parse`'s verdict on the text and is `None` for a
    call that failed: a reply that broke a rule has `violation` set and a usable one has it `None`."""

    number: int
    figures: dict
    row: Optional[dict]
    error: Optional[BaseException]
    kind: Optional[str]
    reply: Optional[ds.Reply]

    @property
    def usable(self) -> bool:
        return self.reply is not None and self.reply.violation is None


def attempts(client: Any, lang: str, user: str, *, sent: int = 0) -> Iterator[Attempt]:
    """THE ASK, THE RETRY AND THE PARSE, ONCE: the calls a change may be given, in order, one `Attempt` each.

    `sent` is how many the change already had (the ledger's), so the loop is `SUMMARY_CALLS` less those. It ENDS ITSELF after the
    first usable reply, and it is lazy: no call is made until the caller asks for the next one, so a caller that stops (an
    error it will not retry, a ledger row that was already there) stops the spending. What each outcome means is the caller's to
    say — the job records and waits, the review's line falls back to the engine's sentence — and that is why the loop is here
    and the consequences are not: two copies of the loop are two answers to "how many times is a change asked".

    `_ask` TRIMS THE CLIENT'S USAGE (a client kept for the life of a process would otherwise keep a dict per call), so the
    call's own row travels on the `Attempt` for the caller that wants it in a table of its own."""
    for number in range(sent + 1, diary.SUMMARY_CALLS + 1):
        text, error, row = _ask(client, lang, user)
        kind = None if error is None else classify(error)
        attempt = Attempt(number=number, figures=_measured(row), row=row, error=error, kind=kind,
                          reply=None if error is not None else ds.parse(text, lang))
        yield attempt
        if attempt.usable:
            return


def _decide(conn, target: Target) -> ds.Decision:
    """THE ONE ASK of `ds.decide` for a change, which the queue and the job both make: the row's own source, and a bot's change or
    one classified `auto` as automatic. Two copies of it would be two answers to "does this change get a call"."""
    return ds.decide(facts_of(conn, target.installation_id, target.repository_id, target.repo),
                     source=target.source, automatic=target.author_is_bot or target.change_kind == "auto")


def _skip(conn, target: Target, reason: str) -> dict:
    diary_store.record_call(conn, target, attempt=0, outcome="skipped", reason=reason)
    return {"result": "skipped", "reason": reason}


def _read(target: Target, token: str, gh: Any) -> tuple[str, str, tuple]:
    """`(title, description, files)` of the change, from GitHub as it is now. A commit's title is the subject the diary stored and its
    description is the message after the first line."""
    if target.row_kind == "pr":
        if target.pr_number is None:
            raise WorkerError(f"diary summary {target.repo}@{target.sha[:7]}: a pull request row names no number")
        body = gh.pull_request_body(token, target.repo, target.pr_number)
        files = gh.pull_request_files(token, target.repo, target.pr_number, limit=ds.FILES_READ)
        return target.title or "", body, tuple(files)
    commit = gh.commit_text(token, target.repo, target.sha)
    return target.title or "", commit.message.partition("\n")[2].strip(), tuple(commit.files)


def summarise_change(conn, *, target: Target, token_for: Callable[[], str], gh: Any, summariser: Summariser, lang: str) -> dict:
    """Summarise one change: the counts the journal line names, as a dict with a `result`.

    The order is the one the module header gives: a change with nothing to do answers at once; `decide` is the single status
    gate and mints no token on a no; only then is the token minted (`token_for`, which is how a blocked installation costs no
    GitHub call), a backfill's budget kept, the change read, the call made and the sentence stored.

    A CHANGE THAT WAITS FOR ITS ACCOUNT'S KEY (`ds.WAITS_FOR_KEY`) IS NOT SKIPPED:
    a skip would settle it for good, so the job waits (`queue.Later`, `NO_KEY_WAIT_S`) with nothing read, minted, written or
    spent, and runs on the account's own key once one is stored. The operator's key never runs for it."""
    if target.state != "final":
        return {"result": "not_final"}
    if target.has_summary:
        return {"result": "has_summary"}
    calls = diary_store.calls_of(conn, target.repository_id, target.sha, target.row_kind)
    if ds.settled(calls):
        return {"result": "settled"}
    decision = _decide(conn, target)
    if decision.reason == ds.WAITS_FOR_KEY:
        raise queue.Later(NO_KEY_WAIT_S, "the account stores no Anthropic key of its own: waiting, nothing read")
    if not decision.summarise:
        return _skip(conn, target, decision.reason)

    # WHOSE KEY THIS CHANGE'S CALLS SPEND, asked after the gates above and before anything is minted or read: a change
    # that is settled or skipped asks for no key, and the wait below is that key's organisation's and nobody else's.
    seat = summariser.seat(conn, target.installation_id)
    waiting = seat.wait_s()
    if waiting is not None:  # the organisation was refused a moment ago: nothing is read, written or spent while it is
        raise queue.Later(waiting, "Anthropic refused the organisation: waiting, nothing read")
    token = token_for()
    out: dict[str, Any] = {"budget_unread": None}
    if target.source == "backfill":
        out["budget_unread"] = diary_jobs._keep_budget(token, gh)  # raises queue.Later; nothing is written before it
    try:
        title, body, files = _read(target, token, gh)
    except github.GitHubError as exc:
        # A rate limit is a `GitHubError` too and carries 403 or 429, which are not in `_NOT_READABLE`: it propagates, and
        # `diary_jobs.run` turns it into the wait GitHub named.
        if exc.status not in _NOT_READABLE:
            raise
        diary_store.record_call(conn, target, attempt=-1, outcome="error", reason=f"github_{exc.status}")
        return {**out, "result": "error", "reason": f"github_{exc.status}"}
    if not files:
        return {**out, **_skip(conn, target, "no_files")}
    if not any(f.patch for f in files):
        return {**out, **_skip(conn, target, "no_patch")}
    user = ds.user_text(
        lang=lang, title=title, body=body, files=files,
        n_files=target.files_changed if target.files_changed is not None else len(files),
        additions=target.additions if target.additions is not None else sum(f.additions for f in files),
        deletions=target.deletions if target.deletions is not None else sum(f.deletions for f in files))

    sent = sum(1 for call in calls if call.attempt >= 1)
    run_costs: list = []
    invalid: list[str] = []

    def result(kind: str, **more) -> dict:
        return {**out, "result": kind, "calls": len(run_costs), "costs": run_costs, **more}

    for call in attempts(seat.client(), lang, user, sent=sent):
        attempt, figures, error, reply = call.number, call.figures, call.error, call.reply
        # EVERY ROW OF A CALL THAT WAS SENT SAYS WHOSE KEY IT WENT OUT ON (`summary_calls.key_owner`); a skip and the
        # `error` row sent nothing and say nothing of a key.
        sent_call = dict(model=diary.SUMMARY_MODEL, lang=lang, key_owner=seat.key_owner)
        if error is not None:
            kind = call.kind
            status = _status_of(error)
            if kind == "organisation":
                seat.refused()
                raise queue.Later(ORGANISATION_REFUSAL_WAIT_S, f"Anthropic refused the organisation: status {status}") from None
            if kind == "transient":
                raise queue.Later(queue.RETRY_SPACING_S * TRANSIENT_WAIT_SPACINGS,
                                  f"Anthropic did not answer: {'status ' + str(status) if status else type(error).__name__}") from None
            if kind == "refused":
                diary_store.record_call(conn, target, attempt=attempt, outcome="refused", reason="status_400", **sent_call,
                                        **{**figures, "input_tokens": None, "output_tokens": None})
                return result("refused", reason="status_400")
            if kind != "opened":
                raise error
            # AN ERROR AFTER THE STREAM OPENED may already have been billed, so it is one of the change's calls: recorded with
            # what the client measured (NULL where it measured nothing), counted against `SUMMARY_CALLS`, and followed by the next
            # attempt if one is left. That bounds the money at `SUMMARY_CALLS` calls however the stream dies.
            run_costs.append(figures["cost_usd"])
            invalid.append(type(error).__name__)
            if not diary_store.record_call(conn, target, attempt=attempt, outcome="invalid", reason=type(error).__name__,
                                           **sent_call, **figures):
                return result("raced")
            continue
        run_costs.append(figures["cost_usd"])
        if reply.violation is not None:
            invalid.append(reply.violation)
            if not diary_store.record_call(conn, target, attempt=attempt, outcome="invalid", reason=reply.violation,
                                           **sent_call, **figures):
                return result("raced")
            continue
        total = _sum([*diary_store.recorded_costs(conn, target), figures["cost_usd"]])
        written = diary_store.write_summary(conn, target, summary=reply.summary, kind=reply.kind, lang=lang,
                                            model=diary.SUMMARY_MODEL, cost_usd=total)
        if not diary_store.record_call(conn, target, attempt=attempt, outcome="ok", reason=None if written else "row_changed",
                                       **sent_call, **figures):
            return result("raced")
        return result("ok", stored=bool(written))
    return result("invalid", reasons=invalid)


def _dollars(costs: list) -> str:
    total = _sum(costs)
    return "cost unmeasured" if total is None else f"${total:.5f}"


def _plural(n: int) -> str:
    return f"{n} call" if n == 1 else f"{n} calls"


def summary_line(repo: str, label: str, out: dict) -> str:
    """The journal line of a summary job: counts, a reason word and a dollar figure, never text of the change or of the reply."""
    head = f"diary summary {repo}{label}"
    result = out["result"]
    if result == "ok":
        tail = _plural(out["calls"]) + (", " + _dollars(out["costs"]) if out["stored"] else ", not stored: row changed")
        line = f"{head}: ok, {tail}"
    elif result == "invalid":
        line = f"{head}: no usable reply after {_plural(out['calls'])} ({', '.join(out['reasons'])}), {_dollars(out['costs'])}"
    elif result == "raced":
        line = f"{head}: ledger row already present, no further call after {_plural(out['calls'])}"
    elif result == "refused":
        line = f"{head}: refused ({out['reason']}), not tried again"
    elif result == "skipped":
        line = f"{head}: skipped ({out['reason']}), no call made"
    elif result == "error":
        line = f"{head}: could not be read ({out['reason']}), recorded; a requeue tries again"
    else:
        line = f"{head}: {result.replace('_', ' ')}, nothing to do"
    if out.get("budget_unread"):
        line += f", GitHub budget unreadable ({out['budget_unread']}), read on"
    return line


def label_of(sha: str, pr_number: Optional[int]) -> str:
    """`#7` for a pull request change, else `@abc1234`."""
    return f"#{pr_number}" if pr_number is not None else f"@{sha[:7]}"


# --- where a summary is queued (P2 plan, Task 7) ----------------------------------------------------------------------------------

#: The reasons a change is refused that are about the change or its repository and not about the installation's standing. The queue
#: writes the `skipped` row for these itself, so the catch-up never reads the change again; for the others (`not_installed`,
#: `pending`, `blocked`) it writes nothing, because admission queues what a pending installation recorded and a blocked or
#: gone one has nothing to catch up. A reason `ds.decide` gains later is in neither set and so writes nothing, which is the
#: safe side: the job decides again.
_DECIDED_AT_QUEUE = ("automatic", "reviews_off", "ceiling_repository", "ceiling_installation")


def queue_summary(conn, *, installation_id: int, repository_id: int, sha: str, row_kind: str) -> bool:
    """Queue the summary of one change the diary has recorded, if it is to have one. Answers whether a job was queued.

    DATABASE ONLY: a hook runs inside the transaction of the write it follows and must never make a GitHub call. THE ROW IS THE
    AUTHORITY: its own installation, repository name and `source` are what is decided and queued (the job reads the same row), so
    they are not arguments, and a row that belongs to another installation now (a reinstalled repository) is not this caller's to
    queue. A row that is gone, became the other kind, is not `final`, already has its sentence or has a settled ledger is nothing
    to queue.

    A "no" about the change or its repository is WRITTEN as the ledger's `skipped` row (attempt 0, the row's own source, no
    language), because the catch-up offers only a change without a ledger row. A second decision for the same change writes
    nothing (the ledger's key is `(repository, sha, kind, attempt)`), which is the same answer twice and not a defect. The
    ceilings count calls MADE and not jobs queued, so a queued surplus becomes `skipped(ceiling_…)` rows when its jobs run.

    A CHANGE OF AN ACCOUNT THAT WAITS FOR ITS KEY (`ds.WAITS_FOR_KEY`, step 6 of the own-key program) IS NEITHER QUEUED NOR
    SKIPPED: the reason is not `_DECIDED_AT_QUEUE`'s, so nothing is written and the
    hourly catch-up offers the change again once the key exists. The 90-day backfill an admission starts records every change
    this way and summarises none of them on the operator's key."""
    target = diary_store.summary_target(conn, repository_id, sha, row_kind)
    if target is None or target.installation_id != installation_id or target.state != "final" or target.has_summary:
        return False
    if ds.settled(diary_store.calls_of(conn, repository_id, sha, row_kind)):
        return False
    decision = _decide(conn, target)
    if not decision.summarise:
        if decision.reason in _DECIDED_AT_QUEUE:
            _skip(conn, target, decision.reason)
        return False
    return records.queue_diary_job(
        conn, diary_summary_id(target.installation_id, target.repository_id, target.sha, target.row_kind),
        event="diary_summary", action=None, kind=KIND_DIARY_SUMMARY, state=STATE_PENDING,
        body=summary_body(installation_id=target.installation_id, repository_id=target.repository_id, repo=target.repo,
                          sha=target.sha, row_kind=target.row_kind),
        installation_id=target.installation_id)


def queue_unsummarised(conn, installation_id: int) -> int:
    """Queue what an installation's diary still lacks a summary for, newest first, through `queue_summary`; answers how many jobs
    were queued. At most `SUMMARY_CATCH_UP_PER_PASS` changes are read, so a diary of thousands of old changes is caught up over
    several passes (admission's, then the hourly tick's, which picks the same installation again while it has rows) and not in
    one burst; the ceilings, which the jobs enforce when they run, still bound the total.

    EACH ROW HAS ITS OWN SAVEPOINT. A row that raises is one journal line and the loop goes on, so one poison row cannot starve the
    rows behind it of their catch-up. It is offered again next hour (it has no ledger row and no delivery) and takes a slot of the
    pass each time, which is a cost and not a stall."""
    queued = 0
    for target in diary_store.unsummarised(conn, installation_id, limit=diary.SUMMARY_CATCH_UP_PER_PASS):
        try:
            with conn.transaction():
                queued += queue_summary(conn, installation_id=target.installation_id, repository_id=target.repository_id,
                                        sha=target.sha, row_kind=target.row_kind)
        except Exception as exc:  # noqa: BLE001 - one row's failure is not the pass's
            diary_jobs._queue_failed(exc, target.repo, target.sha)
    return queued
