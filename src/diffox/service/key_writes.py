"""The account's own Anthropic key, as both consoles keep and remove it (2026-12-07): today's console's key card
(`console._save_key`, `console._remove_key`) and the API (`PUT` and `DELETE …/installations/{installation_id}/key`).

ONE COPY, CALLED FROM BOTH DOORS, as `settings_writes` is for the account's other settings. What is checked, sealed,
stored, released and recorded is this module's alone; each door says each ending in its own shape (a `flash` key and a
303, a problem+json).

🔴 WHAT IS PASTED IS A SECRET SOMEBODY ELSE PAYS FOR, AND THE PROCESS HOLDING IT IS THE ONE THE INTERNET REACHES. So the
key is in `keep`'s arguments and locals and nowhere else: never in the journal, an ending, an error or a row. What is
stored is the SEAL, made with the vault's PUBLIC half (this process is never handed the private one and never asks for
it), beside the last four characters and who pasted it. The settings history (`key_saved`, `key_removed`) records those
four characters and never more.

THE ORDER IS THE POINT: the shape first (`vault.checked`), then the public half (a box that cannot seal sends the key
nowhere), then the one question to Anthropic (`confirm_key`, asked holding no database connection), then the seal, and
then ONE TRANSACTION for the row, the release of what waited for a key (`records.release_onto_own_key`) and the history
row.
"""
from __future__ import annotations

import sys
import threading
import time
from collections import deque
from typing import Any, Callable, ContextManager, NamedTuple, Optional

import psycopg

from diffox.service import own_key, records, settings_writes, vault
from diffox.service.settings import Settings

#: The provider the key is kept for: `records.OWN_KEY_PROVIDER`, the one name the card, the check and the review share.
PROVIDER = records.OWN_KEY_PROVIDER

#: How `keep` ends. Only `SAVED` stored anything. `FAILED` is a check that RAISED: by `own_key.confirm`'s contract a failure
#: it could not name, so a defect on this side and not Anthropic's answer, kept apart from `UNREACHABLE`
#: so no door tells a person to wait for Anthropic over it. `THROTTLED` is a key Anthropic was not asked about, because
#: the account, or the person across their accounts, had used its checks for the hour (`Checks`).
SAVED, EMPTY, SHAPE, VAULT, UNREACHABLE, REFUSED, BUSY, GONE, FAILED, THROTTLED = (
    "saved", "empty", "shape", "vault", "unreachable", "refused", "busy", "gone", "failed", "throttled")

#: How many keys may be checked by Anthropic in `CHECK_WINDOW_S` for one account, and for one person across every account
#: they own, saved and refused alike (`Checks`).
CHECKS_PER_WINDOW_MOST = 10
CHECK_WINDOW_S = 60 * 60


class Checks:
    """How many keys were checked by Anthropic lately, for each account and for each person, so neither can have many more.

    WHY THERE IS A BOUND AT ALL (the pre-publication security review of 2026-12-14): a save asks Anthropic whether the
    pasted key works, from this server's address, and says what Anthropic answered. With no bound, anybody who installs
    the App on an account of their own could test a list of stolen keys through it, and Anthropic would see those tries
    coming from us. The bound is far above what a person pasting their own key needs, mistakes included.

    TWO COUNTS, AND A CHECK NEEDS ROOM IN BOTH (`keep` passes both keys). The account's alone was the first version, and
    the review of it was right that it bounds nothing for one person: an organisation is free to create, the App installs
    on each, and every one came with its own checks. So the person who signed in is counted too, across every account
    they own; the account's count still bounds an organisation whose owners are many sign-ins.

    ONLY A KEY ANTHROPIC IS ASKED ABOUT COUNTS: an empty paste, a wrong shape and a server that cannot seal are answered
    here and cost nothing, so `keep` takes a check just before the question. Saved and refused keys count alike, since a
    check is what is being bounded, and a refused take counts in neither.

    IN THIS PROCESS'S MEMORY, AND NOT A TABLE: a refused key leaves no row today, and a schema change for an abuse bound
    would stop the workers at the deploy. One `Checks` per application (`api_settings.mount`), so a restart starts every
    count afresh, and each worker process `serve`'s `--workers` starts keeps counts of its own, which multiplies the
    bound by their number. A count is dropped once its newest time is older than the window, when `SWEEP_AFTER` counts
    are held, so the memory follows the people who tried lately and not everybody who ever did."""

    #: How many counts may be held before a take also drops every count whose times have all left the window.
    SWEEP_AFTER = 4096

    def __init__(self, most: int = CHECKS_PER_WINDOW_MOST, window_s: float = CHECK_WINDOW_S,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.most, self.window_s, self._clock = most, window_s, clock
        self._at: dict[tuple, deque] = {}
        self._lock = threading.Lock()

    def take(self, *keys: tuple) -> bool:
        """Count one check against every key in `keys` and say True; or, when any of them has had `most` checks in the
        window, say False and count nothing against any of them."""
        now = self._clock()
        with self._lock:
            if len(self._at) >= self.SWEEP_AFTER:
                for key in [key for key, times in self._at.items() if not times or now - times[-1] >= self.window_s]:
                    del self._at[key]
            counts = [self._at.setdefault(key, deque()) for key in keys]
            for times in counts:
                while times and now - times[0] >= self.window_s:
                    times.popleft()
            if any(len(times) >= self.most for times in counts):
                return False
            for times in counts:
                times.append(now)
            return True

    def held(self) -> int:
        """How many counts are kept: one per account and per person that had a check in the window, and those not yet
        swept."""
        with self._lock:
            return len(self._at)


#: How `forget` ends, beside `BUSY`. Only `REMOVED` deleted anything.
REMOVED, ABSENT = "removed", "absent"

#: THE NAMESPACE OF THE LOCK THAT MAKES ONE ACCOUNT'S KEY WRITES TAKE TURNS ("KEYS"), in `pg_advisory_xact_lock`'s two-int form
#: as `records`' and `code_scan_store`'s locks name theirs. The second int is `hashtext` of the installation, so a collision
#: costs two accounts a wait of a few milliseconds and can never let two writes of one account through together.
KEY_LOCK = 0x4B455953


class Kept(NamedTuple):
    """How a `keep` ended (`outcome`), and for `SAVED` what was stored and released by it."""
    outcome: str
    #: The stored key as `shown` reads it, read back in the transaction that stored it; `None` unless `SAVED`.
    stored: Optional[tuple] = None
    #: What an empty meter held back and now runs on the key (`records.release_onto_own_key`): a count, and `None` for an
    #: account that is not allowed, whose admission releases instead.
    freed: Optional[int] = None


def shown(conn: Any, installation_id: int) -> Optional[tuple]:
    """`(tail, set_at, set_by_login)` of the account's stored key, `None` for none (`records.provider_key_shown`). The
    seal is not read."""
    return records.provider_key_shown(conn, installation_id, provider=PROVIDER)


def tag(stored: Optional[tuple]) -> str:
    """The `ETag` of the key's state (`settings_writes.tag`): of its tail, when it was stored and by whom, so a key saved
    again moves it, even the same key."""
    return settings_writes.tag(None if stored is None else [stored[0], stored[1].isoformat(), stored[2]])


def _one_at_a_time(conn: Any, installation_id: int) -> None:
    """THE ACCOUNT'S KEY WRITES, ONE AT A TIME, for the rest of the transaction, so the key a save or a removal reads as
    `before` (and checks `If-Match` against) is the one it replaces, and not one another write replaced in between.

    AN ADVISORY LOCK AND NOT THE ACCOUNT'S ROW: only another key write of the account ever waits on
    it, never a review, a payment or an uninstall holding the row, so a key write touches the row no more than it did
    before this lock (`keep_provider_key`'s own `FOR SHARE`). The wait is bounded as `keep_provider_key`'s is
    (`records.RESERVE_LOCK_TIMEOUT_MS`), and past it this RAISES `psycopg.errors.LockNotAvailable`."""
    conn.execute(f"SET LOCAL lock_timeout = {int(records.RESERVE_LOCK_TIMEOUT_MS)}")
    conn.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s))", (KEY_LOCK, str(installation_id)))


def keep(connect: Callable[[], ContextManager[Any]], settings: Settings, installation_id: int, pasted: str, *,
         confirm_key: Callable[[str], own_key.Answer], checks: Checks, actor: dict,
         expect: Optional[str] = None) -> Kept:
    """Check, seal and store `pasted` for `installation_id`, release what waited for a key, and file it in the settings
    history (`key_saved`: the tail it replaced, if any, and the new one). `actor` is an `actions` row's actor columns,
    the person's login and GitHub id among them, which are also stored as who pasted it. `checks` bounds how many keys
    the account may have Anthropic check (`Checks`); it has no default, so a door that forgot it cannot run unbounded.

    RAISES `settings_writes.Moved` when `expect` is given and is not the stored key's `tag`; nothing is stored then."""
    if not pasted:
        return Kept(EMPTY)
    try:
        vault.checked(pasted)
    except vault.Refused:
        return Kept(SHAPE)
    try:
        public = vault.public_key(settings)
    except vault.VaultError as exc:
        # THE VAULT'S OWN SENTENCE, which names a variable and a path and never key material (`vault._read`).
        print(f"diffox: installation {installation_id}'s Anthropic key was not saved — this front door cannot seal: "
              f"{exc}", file=sys.stderr)
        return Kept(VAULT)
    if not checks.take(("installation", installation_id), ("person", actor["actor_github_id"])):
        print(f"diffox: installation {installation_id}'s Anthropic key was not checked — {checks.most} keys were checked "
              f"for this account, or by {actor['actor_login']} across their accounts, in the last "
              f"{int(checks.window_s) // 60} minutes", file=sys.stderr)
        return Kept(THROTTLED)
    try:
        answer = confirm_key(pasted)
    except Exception as exc:  # noqa: BLE001 — see below
        # 🔴 THE ONE TRACEBACK THIS PATH MUST NOT PRINT: a failure raised while a customer's key is in hand can carry it in
        # a library's message, and a frame of this function holds it. So nothing is re-raised: the class reaches the
        # journal, and the ending is `FAILED` and not `UNREACHABLE`, because `own_key.confirm` answers every failure it can
        # name (Anthropic's silence among them) without raising, and what it raises is ours.
        print(f"diffox: installation {installation_id}'s Anthropic key was not saved — the check failed "
              f"({type(exc).__name__}), a defect on this side and not Anthropic's answer", file=sys.stderr)
        return Kept(FAILED)
    if answer.outcome != own_key.LIVE:
        print(f"diffox: installation {installation_id}'s Anthropic key was not saved — Anthropic answered "
              f"{answer.why}", file=sys.stderr)
        return Kept(REFUSED if answer.outcome == own_key.REFUSED else UNREACHABLE)
    sealed, tail = vault.seal(public, pasted, provider=PROVIDER, installation_id=installation_id), vault.tail(pasted)
    try:
        with connect() as conn:
            _one_at_a_time(conn, installation_id)
            was = shown(conn, installation_id)
            if expect is not None and tag(was) != expect:
                raise settings_writes.Moved()
            if not records.keep_provider_key(conn, installation_id, provider=PROVIDER, sealed=sealed, tail=tail,
                                             by_id=actor["actor_github_id"], by_login=actor["actor_login"]):
                # THE ACCOUNT REMOVED THE APP between the page and the save: nothing is stored for an account that left.
                return Kept(GONE)
            # WHAT AN EMPTY METER HELD BACK RUNS ON THE KEY NOW (2026-11-26): on the transaction that stored it.
            freed = records.release_onto_own_key(conn, installation_id)
            records.record_action(conn, **actor, installation_id=installation_id, action="key_saved", target=PROVIDER,
                                  before=None if was is None else {"tail": was[0]},
                                  after={"provider": PROVIDER, "tail": tail})
            stored = shown(conn, installation_id)
    except psycopg.errors.LockNotAvailable:
        # ANOTHER KEY WRITE, OR AN UNINSTALL HOLDING THE ROW, PAST THE BOUND (`keep_provider_key`'s note): nothing was written.
        return Kept(BUSY)
    print(f"diffox: installation {installation_id} stored its own Anthropic key (set by {actor['actor_login']})"
          + ("" if not freed else f"; {freed} waiting delivery(s) released onto it"), file=sys.stderr)
    return Kept(SAVED, stored, freed)


def forget(connect: Callable[[], ContextManager[Any]], installation_id: int, *, actor: dict,
           expect: Optional[str] = None) -> str:
    """Delete the account's stored key and file it in the settings history (`key_removed`, with the tail removed).
    Answers `REMOVED`; `ABSENT` when none was stored, which writes and files nothing, and which both doors answer as a
    removal, so a second press finds the state it asked for; or `BUSY` when another key write held the account past the
    bound, which removes nothing.

    RAISES `settings_writes.Moved` when `expect` is given and is not the stored key's `tag`; nothing is deleted then."""
    try:
        with connect() as conn:
            _one_at_a_time(conn, installation_id)
            was = shown(conn, installation_id)
            if expect is not None and tag(was) != expect:
                raise settings_writes.Moved()
            if was is None:
                return ABSENT
            records.forget_provider_key(conn, installation_id, provider=PROVIDER)
            records.record_action(conn, **actor, installation_id=installation_id, action="key_removed",
                                  target=PROVIDER, before={"provider": PROVIDER, "tail": was[0]})
    except psycopg.errors.LockNotAvailable:
        return BUSY
    print(f"diffox: installation {installation_id} removed its own Anthropic key (by {actor['actor_login']})",
          file=sys.stderr)
    return REMOVED
