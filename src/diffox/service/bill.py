"""What one review spent, stage by stage. Pure: no I/O, no clock, no database.

🔴 THE ROW USED TO HOLD ONE FIFTH OF THE ANSWER. `reviews.dollars` was the engine's
`usage.json` and nothing else, while the handler went on to buy three more reader-facing
model batches after it — the translation, the finding titles, the suggestion patches — and
each of those printed its cost to the journal and reached no record at all. Measured on the
box over 30 days to 2026-09-05: about $0.011 a review against a $0.043 engine, so every
margin figure this project has published was roughly 25% optimistic. This object is what
carries those stages to one place, so the price can be settled once from the total.

WHY A PURE OBJECT AND NOT A COLUMN PER STAGE. The stages run concurrently in a thread pool
and two of them can fail without failing the review; a bill that accumulates in memory and
is written once has a single moment where the total is known, which is what `settle_price`
needs and what a per-stage `UPDATE` could never give — a crash between two updates would
leave a row priced from a total that was never true.

WHY `None` AND NEVER `0`. A stage that ran and could not be priced is not a free stage:
`GeminiClient.dollars()` answers `None` when a cache row reports no token count, and
`fix.publish.Suggestions.dollars` carries that `None` forward on purpose. Summing it as
zero would publish a total that looks complete and is short by exactly one stage — the
defect `CLAUDE.md` names as the most expensive class here. So `total()` is the sum of what
is KNOWN, `unpriced` names what is missing from it, and a bill where nothing at all could
be priced totals `None` rather than `Decimal("0")`.

THE THREE STATES A STAGE CAN BE IN, all readable from `as_usage()` alone:
  absent key            the stage never ran (an English installation asks for no
                        translation; the titles switch can be off)
  `{"dollars": null}`   it ran, and nobody could price it
  `{"dollars": 0.017}`  it ran and this is what it cost
"""
from __future__ import annotations

import threading
from decimal import Decimal
from typing import Callable, Optional, Union

Money = Union[float, int, str, Decimal, None]


class Bill:
    """Every model call one review triggered, keyed by the stage that made it."""

    #: THE STAGES THE RECORD KNOWS, and a name outside them is refused rather than
    #: written. `metrics.cost_by_stage` and the panel's breakdown read these keys back out
    #: of `usage->'stages'`, so a stage invented at a call site would be money that lands
    #: in the row and appears in no table — the same silence this whole object exists to
    #: end. `summary` is the hosted handler's change-line calls, OF TWO KINDS that `llm_calls.label` tells apart and that add
    #: up in this one stage. The reader's translation of the engine's sentence (`handler._change_sentence`, 2026-10-12: one
    #: short reader-seat call that puts the engine's sentence about the change into the installation's language, made only
    #: for a review that shows the line and an installation that does not read English) carries no label. The sentence written
    #: from the pull request's code (`handler._change_from_code`, `service/change_sentence`: the diary's summary call, made
    #: on a first review over the size rule in any language, at most `diary.SUMMARY_CALLS` times) carries
    #: `change_sentence.LABEL`. The hosted comment's other model
    #: call IS the translation batch (`summary._render` reads `diagram["dollars"]`, and `diagram` is `_translations`'
    #: payload); the Actions path bought a separate diagram through a CI script under this name until it
    #: retired on 2026-09-13. An absent key means the stage did not run, which is exactly the true statement.
    #: `fixed` is the redrawn comment's check of the earlier findings whose lines changed (`service/fixed`, spec
    #: 2026-11-02 R4): a model call a review makes, so a stage of the price like every other.
    STAGES = ("engine", "translation", "titles", "suggestions", "summary", "fixed")

    def __init__(self) -> None:
        self._dollars: dict[str, Optional[Decimal]] = {}
        self._calls: dict[str, Optional[int]] = {}
        #: Set by the handler's `finally` when the review died before it could settle,
        #: and by `_take_stage_calls` when a stage's rows could not be taken. Not always
        #: ALL of them: `LateLedger.take` arms the ledger before it copies, so when the
        #: copy fails the rows that land afterwards still reach `llm_calls` and the ones
        #: before it do not. `CallLog.extend` itself is all or nothing.
        #: The total is then a FLOOR rather than a sum, and the row has to say so, or an
        #: operator reading a margin cannot tell a cheap review from a truncated one.
        self.partial = False
        # THE STAGES RUN ON THEIR OWN THREADS. The translator and the titler are started
        # by `fanout.detach` and answer in either order, so two `add` calls can land at
        # once. Dict assignment is atomic under the GIL but `_dollars[stage] + amount` is
        # a read-modify-write, and a lost update here is money that vanishes silently.
        self._lock = threading.Lock()

    def add(self, stage: str, dollars: Money, calls: Optional[int]) -> None:
        """Record what one stage cost. Called where the stage prints its journal line.

        BESIDE THE `print`, DELIBERATELY, and from the same variables. The journal line
        and the record are two readings of one fact, and the way they drift apart is a
        second derivation appearing at the call site — which is how the cost of these
        stages came to exist in the journal and nowhere else in the first place.

        Adding the same stage twice ADDS UP: a stage may be paid for in more than one
        batch, and the last writer replacing the first would under-bill by everything
        before it. An unpriced contribution does not erase a priced one — the stage keeps
        the floor it has, and `None` only survives when nothing about the stage was ever
        priced.
        """
        if stage not in self.STAGES:
            raise ValueError(
                f"{stage!r} is not a stage this record knows; they are "
                f"{', '.join(self.STAGES)}. Money filed under a name no table reads is "
                "money that leaves no record at all")
        # `Decimal(str(x))` AND NOT `Decimal(x)`: 0.1 + 0.2 in binary floating point is
        # 0.30000000000000004, and this total reaches a `numeric` column and a price
        # rounded to the cent.
        amount = None if dollars is None else Decimal(str(dollars))
        with self._lock:
            if amount is not None:
                have = self._dollars.get(stage)
                self._dollars[stage] = amount if have is None else have + amount
            else:
                self._dollars.setdefault(stage, None)
            if calls is not None:
                seen = self._calls.get(stage)
                self._calls[stage] = int(calls) if seen is None else seen + int(calls)
            else:
                self._calls.setdefault(stage, None)

    def total(self) -> Optional[Decimal]:
        """What the review cost, or `None` when not one stage could be priced.

        `None` rather than `Decimal("0")`, and `pricing.charge(None, book)` is what turns
        that into the book's typical price (its floor, for a book that names none) with an
        `/unmeasured` tag: "it ran and nobody could price it" is a different row from "it
        cost nothing".

        🔴 READ UNDER THE LOCK, FOR THE SAME REASON `add` TAKES IT. The handler's crash
        path settles from a `finally` that joins nothing — the reader stages are daemon
        threads — so the translator can still be inside `add` while this iterates, and
        iterating a
        dict another thread writes raises `RuntimeError: dictionary changed size during
        iteration`, INSIDE the `finally`, which loses the settlement and replaces the
        real cause. A snapshot under the lock costs one dict copy of at most five keys.
        """
        with self._lock:
            values = list(self._dollars.values())
        known = [d for d in values if d is not None]
        return sum(known, Decimal("0")) if known else None

    @property
    def unpriced(self) -> tuple[str, ...]:
        """The stages that ran and whose cost is unknown, in the order they were added.

        Snapshotted under the lock, for `total()`'s reason."""
        with self._lock:
            pairs = list(self._dollars.items())
        return tuple(name for name, d in pairs if d is None)

    def as_usage(self) -> dict:
        """The `usage` patch this bill contributes: `{"stages": {...}}`.

        MERGED INTO THE ENGINE'S OWN ARTIFACT rather than over it — `settle_price` uses
        `||` — because `usage` is where the whole `usage.json` is kept and it is the only
        copy a hosted review has.

        `stages_partial` IS ABSENT UNLESS IT IS TRUE. A key that is always there and
        usually `false` makes the crash path invisible to a query that filters on
        existence, and a `false` written by a writer that predates the flag would be a
        claim nobody measured.

        🔴 BOTH DICTS ARE SNAPSHOTTED UNDER THE LOCK, IN ONE ACQUISITION, for `total()`'s
        reason and one more: taken separately, a stage added between the two reads would
        appear in `stages` with a `calls` count from before it existed. One lock, one
        moment, one pair of readings.
        """
        with self._lock:
            dollars = list(self._dollars.items())
            calls = dict(self._calls)
        out: dict = {
            "stages": {
                name: {"dollars": None if d is None else float(d),
                       "calls": calls.get(name)}
                for name, d in dollars
            },
        }
        if self.partial:
            out["stages_partial"] = True
        return out


class LateLedger(list):
    """A stage client's `usage`, which keeps the rows that land AFTER the stage was taken.

    🔴 A CALL THE BATCH DEADLINE ABANDONED NEVER REACHED `llm_calls`. `fix.publish` stops
    waiting at `DEADLINE_S` and never cuts a call in flight — the gateway bills it — so the
    call ends later and appends its row to the client's own list, and `_take_stage_calls`
    had copied that list the moment the batch returned. Measured over 2026-09-12 … 09-21,
    while `DEADLINE_S` stood where it stands: 0 `suggestions` rows past it, against 130
    findings lost to it. The durations that decide whether it should move were the rows
    thrown away.

    INSTALLED BEFORE THE STAGE RUNS, and holding what the client already had: nothing is
    in flight yet, so no row can fall between the old list and this one.

    `take` IS THE COPY AND THE ARMING IN ONE ACT, under the lock `append` takes. A row that
    lands before it is in the copy and is not written; one that lands after is written and
    is not in the copy — every row exactly once, which a copy followed by a separate
    "start watching" could not promise: a call ending between the two would be neither.

    `append` IS WHAT EVERY CLIENT CALLS (`llm/openrouter._record_attempt`, `llm/gemini`, and the
    judgment seat's until 2026-11-23), and `extend` and `+=` route through it, so a client that batches its
    rows one day does not store them past the writer unread.

    🔴 `append` KEEPS THE CLIENT'S OWN DICT, NOT A COPY — and a copy was asked for. OpenRouter's
    `_call` puts ONE dict into both `self.usage` and `_call_and_read`'s `own`, which relabels
    it `discarded` in place; a stored copy would keep `ok` for a call that produced nothing,
    the exact defect that relabel exists for. The copies happen at the edges: `__init__`,
    `take`, and the row handed to `write`.

    `write` IS CALLED OUTSIDE THE LOCK: it opens a connection and may wait minutes for a
    review row to become visible, and a lock held across that would queue every other late
    row behind one slow write.
    """

    def __init__(self, rows=()) -> None:
        super().__init__(dict(row) for row in rows)
        self._lock = threading.Lock()
        self._write: "Callable[[dict], None] | None" = None

    def append(self, row) -> None:  # type: ignore[override]
        with self._lock:
            super().append(row)
            write = self._write
        if write is not None:
            write(dict(row))

    def extend(self, rows) -> None:  # type: ignore[override]
        # A SNAPSHOT FIRST, as `list.extend` behaves: iterating `rows` while appending to it
        # never ends when `rows` is this ledger (`ledger.extend(ledger)`).
        for row in list(rows):
            self.append(row)

    def __iadd__(self, rows):  # type: ignore[override]
        self.extend(rows)
        return self

    def take(self, write: "Callable[[dict], None]") -> "list[dict]":
        """Everything so far, as copies — and from now on, every row that lands is handed to
        `write` instead of waiting to be taken."""
        with self._lock:
            self._write = write
            return [dict(row) for row in self]


class CallLog:
    """The attempt rows the handler's OWN stages produced, collected for one review.

    🔴 THE TWIN OF `Bill`, AND FOR ITS REASON. `titles` and `translation` run on their
    own detached threads (`fanout.detach`); `suggestions` does not — it answers
    synchronously inside `_inline_comments`, on whichever thread calls that. Each of the
    three still builds its own client, and the rows live on that client and die with it
    when the helper returns. A thread cannot write them itself — psycopg's connection
    belongs to the claim and is not safe for concurrent use — so they are collected here
    under a lock and inserted once, by the thread that holds the claim. The lock is not
    only for the two that detach: `extend` can be called from any of the three threads,
    and nothing here assumes which.

    IT DOES NOT NAME THE STAGE. The row is born carrying it, because `_record_attempt`
    reads `call_stage.current_stage()` and the caller opens that context around its own
    client call. Stamping it here as well would be the same answer written in two places,
    and the copy a reader trusts least is the one that rots.

    WHAT THESE ROWS ARE NOT: a retry record. The handler's seats are built with
    `retries=0` (`handler._mechanical_client`), so they do not retry at all. What they
    carry is COST ATTRIBUTION — the part of a review's bill no per-call row ever described —
    and the `discarded` mark, which fires at a different level and is not gated on
    `retries`.
    """

    def __init__(self, late: "Callable[[dict], None] | None" = None) -> None:
        self._rows: list[dict] = []
        self._lock = threading.Lock()
        #: WHERE A ROW THAT LANDS AFTER ITS STAGE WAS TAKEN GOES — `handler._late_calls`,
        #: which writes it on a connection of its own. `None` for the CLI and for every
        #: caller that never arms a `LateLedger`, which then takes exactly as before.
        self.late = late

    def extend(self, rows) -> None:
        """Take a client's ledger, as a COPY.

        The client's own list is what `dollars()` prices; holding a reference to it
        would hand a reader the input of the object that produces `Bill`'s number, and
        every later append by that client would silently join this review's record.
        """
        taken = [dict(row) for row in rows]
        with self._lock:
            self._rows.extend(taken)

    def rows(self) -> list[dict]:
        """Everything collected so far, as a copy the caller may iterate safely."""
        with self._lock:
            return list(self._rows)
