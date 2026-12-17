"""The API sign-in's rows: `api_sessions`, `api_tokens`, `oauth_codes`, `auth_events` and `api_accounts` (`schema.sql`
says why each exists). `api_auth` is the only writer.

NOTHING HERE COMMITS, for `records.open_session`'s reason: the caller's `with opener() as conn` is the transaction,
so a family, its code and the event that records them land together or not at all.

EVERY TOKEN AND CODE ARRIVES HERE ALREADY HASHED (`api_auth.digest`). This module never sees one in the clear, so
nothing it writes or logs can carry one.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, NamedTuple, Optional

#: Why a family stopped, as `api_sessions.revoked_reason` spells it.
SIGNED_OUT = "signed_out"
GITHUB_REVOKED = "github_revoked"
REFRESH_REUSED = "refresh_reused"
CODE_REUSED = "code_reused"
CODE_REFUSED = "code_refused"
#: What `auth_events` records beyond the reasons above.
SIGNED_IN = "signed_in"
REFRESHED = "refreshed"


class Family(NamedTuple):
    """One sign-in: who, from which console, until when, and the GitHub token while it is live."""
    family_id: int
    github_user_id: int
    login: str
    token: Optional[str]
    origin: str
    expires_at: dt.datetime
    revoked_at: Optional[dt.datetime]


class Code(NamedTuple):
    """A one-time code and the family it opens. `used_at` is the use BEFORE the one that read it: `None` the first
    time, set when the code comes back."""
    family: Family
    redirect_uri: str
    code_challenge: str
    expires_at: dt.datetime
    used_at: Optional[dt.datetime]


class Pair(NamedTuple):
    """A token pair and its family. `rotated_at` set means its refresh token is spent."""
    family: Family
    refresh_hash: str
    access_expires_at: dt.datetime
    rotated_at: Optional[dt.datetime]


class Account(NamedTuple):
    """An account a sign-in may read, and the person's role in it (`api_roles`), as GitHub answered at the sign-in or
    its last refresh."""
    installation_id: int
    login: str
    type: str
    role: str


_FAMILY = "f.family_id, f.github_user_id, f.login, f.token, f.origin, f.expires_at, f.revoked_at"


def _family(row) -> Family:
    return Family(*row[:7])


def open_family(conn: Any, *, github_user_id: int, login: str, token: str, origin: str,
                at: dt.datetime, expires_at: dt.datetime) -> Family:
    row = conn.execute(
        "INSERT INTO api_sessions (github_user_id, login, token, origin, created_at, expires_at) "
        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING family_id",
        (github_user_id, login, token, origin, at, expires_at)).fetchone()
    return Family(row[0], github_user_id, login, token, origin, expires_at, None)


def issue_code(conn: Any, *, code_hash: str, family_id: int, redirect_uri: str, code_challenge: str,
               expires_at: dt.datetime) -> None:
    conn.execute(
        "INSERT INTO oauth_codes (code_hash, family_id, redirect_uri, code_challenge, expires_at) "
        "VALUES (%s, %s, %s, %s, %s)",
        (code_hash, family_id, redirect_uri, code_challenge, expires_at))


def spend_code(conn: Any, code_hash: str, *, at: dt.datetime) -> Optional[Code]:
    """The code and its family, marked used — or `None` for a code nobody issued.

    LOCKED, THEN MARKED, IN THE CALLER'S TRANSACTION: two exchanges of one code at once queue on the row, and the
    second reads the first's `used_at`. ANY PRESENTATION SPENDS IT, a refused one included, so a stolen code gets one
    guess at the verifier and not a stream of them. The first use's time is kept on a second presentation.
    """
    row = conn.execute(
        f"SELECT {_FAMILY}, c.redirect_uri, c.code_challenge, c.expires_at, c.used_at "
        "FROM oauth_codes c JOIN api_sessions f ON f.family_id = c.family_id "
        "WHERE c.code_hash = %s FOR UPDATE OF c", (code_hash,)).fetchone()
    if row is None:
        return None
    if row[10] is None:
        conn.execute("UPDATE oauth_codes SET used_at = %s WHERE code_hash = %s", (at, code_hash))
    return Code(_family(row), row[7], row[8], row[9], row[10])


def issue_pair(conn: Any, *, family_id: int, access_hash: str, refresh_hash: str, at: dt.datetime,
               access_expires_at: dt.datetime) -> None:
    conn.execute(
        "INSERT INTO api_tokens (refresh_hash, access_hash, family_id, issued_at, access_expires_at) "
        "VALUES (%s, %s, %s, %s, %s)",
        (refresh_hash, access_hash, family_id, at, access_expires_at))


def pair_by_refresh(conn: Any, refresh_hash: str, *, lock: bool = False) -> Optional[Pair]:
    """The pair a refresh token belongs to, or `None` for one nobody issued. `lock` holds the pair's row until the
    caller's transaction ends, for the rotation that must see whether another request spent it first."""
    row = conn.execute(
        f"SELECT {_FAMILY}, t.refresh_hash, t.access_expires_at, t.rotated_at "
        "FROM api_tokens t JOIN api_sessions f ON f.family_id = t.family_id "
        "WHERE t.refresh_hash = %s" + (" FOR UPDATE OF t" if lock else ""), (refresh_hash,)).fetchone()
    return None if row is None else Pair(_family(row), row[7], row[8], row[9])


def pair_by_access(conn: Any, access_hash: str) -> Optional[Pair]:
    """The pair an access token belongs to, expired or not, or `None` for one nobody issued. The caller tells an
    expired token from a revoked one, because the console answers them differently: it refreshes the first and signs
    in again after the second."""
    row = conn.execute(
        f"SELECT {_FAMILY}, t.refresh_hash, t.access_expires_at, t.rotated_at "
        "FROM api_tokens t JOIN api_sessions f ON f.family_id = t.family_id "
        "WHERE t.access_hash = %s", (access_hash,)).fetchone()
    return None if row is None else Pair(_family(row), row[7], row[8], row[9])


def rotate(conn: Any, refresh_hash: str, *, at: dt.datetime) -> bool:
    """Spend a pair's refresh token; `False` when it was already spent."""
    return conn.execute(
        "UPDATE api_tokens SET rotated_at = %s WHERE refresh_hash = %s AND rotated_at IS NULL",
        (at, refresh_hash)).rowcount == 1


def rename(conn: Any, family_id: int, login: str) -> None:
    """The login GitHub answers today, for a person who renamed their account mid-session. The id is what is
    compared everywhere; the login is only what is shown."""
    conn.execute("UPDATE api_sessions SET login = %s WHERE family_id = %s AND login <> %s",
                 (login, family_id, login))


def revoke(conn: Any, family_id: int, reason: str, *, at: dt.datetime) -> bool:
    """End a family and wipe its GitHub token; `False` when it had already ended, whose first reason is kept."""
    return conn.execute(
        "UPDATE api_sessions SET revoked_at = %s, revoked_reason = %s, token = NULL "
        "WHERE family_id = %s AND revoked_at IS NULL", (at, reason, family_id)).rowcount == 1


def record(conn: Any, family: Family, event: str, *, at: dt.datetime) -> None:
    conn.execute(
        "INSERT INTO auth_events (at, github_user_id, login, event, origin, family_id) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (at, family.github_user_id, family.login, event, family.origin, family.family_id))


def sweep(conn: Any, now: Optional[dt.datetime] = None) -> int:
    """Delete every family past its end, and every family whose sign-in was never finished; answers how many.

    A SIGN-IN NEVER FINISHED is a family with no pair whose codes have all expired or been spent: nobody can ever
    hold a token of it, and it still holds a GitHub token. Its pairs and codes go with it (`ON DELETE CASCADE`), its
    `auth_events` rows stay. For `diffox-reconcile`'s hourly timer, beside `records.sweep_sessions`.
    """
    return conn.execute(
        "DELETE FROM api_sessions f WHERE f.expires_at <= %(now)s OR ("
        " NOT EXISTS (SELECT 1 FROM api_tokens t WHERE t.family_id = f.family_id)"
        " AND NOT EXISTS (SELECT 1 FROM oauth_codes c WHERE c.family_id = f.family_id"
        "                 AND c.used_at IS NULL AND c.expires_at > %(now)s))",
        {"now": now if now is not None else dt.datetime.now(dt.timezone.utc)}).rowcount


def keep_accounts(conn: Any, family_id: int, accounts: list[Account], *, at: dt.datetime) -> None:
    """Replace the accounts `family_id` may read with `accounts`, read from GitHub at `at`. Whole, every time: an
    account GitHub stopped listing goes with the refresh that no longer lists it."""
    conn.execute("DELETE FROM api_accounts WHERE family_id = %s", (family_id,))
    for account in accounts:
        conn.execute(
            "INSERT INTO api_accounts (family_id, installation_id, login, type, role) VALUES (%s, %s, %s, %s, %s)",
            (family_id, account.installation_id, account.login, account.type, account.role))
    conn.execute("UPDATE api_sessions SET accounts_read_at = %s WHERE family_id = %s", (at, family_id))


def ask_accounts_again(conn: Any, github_user_id: int) -> int:
    """Mark every live sign-in of `github_user_id` as one whose accounts nobody has read, and answer how many were marked.
    Each one's next request is then sent to refresh (`api_accounts._accounts`), and the refresh reads the accounts from
    GitHub again (`api_auth._by_refresh`).

    FOR AN ACCOUNT THE PERSON HAS JUST GAINED (`webhook._record_installation`). A sign-in keeps the list it read at the
    sign-in or its last refresh, up to an access token's life ago, so an account installed after that was missing from
    the console until the next refresh, and the address GitHub sends the installer to, that account's home, answered
    `404`. The console answers a `401` with one refresh and the same request again, so the person lands where GitHub
    sent them.

    `NULL` IS THE COLUMN'S "NEVER ASKED", which every reader already answers with a refresh, so nothing new reads it. The
    column's comment in the schema says "never asked" and is left as written: a change to the schema's text sends the
    next release down the schema path."""
    return conn.execute("UPDATE api_sessions SET accounts_read_at = NULL WHERE github_user_id = %s AND revoked_at IS NULL",
                        (github_user_id,)).rowcount


def accounts_read_at(conn: Any, family_id: int) -> Optional[dt.datetime]:
    """When GitHub was last asked for `family_id`'s accounts, `None` when it never was or the person has gained one since
    (`ask_accounts_again`). A refresh reads it before and after asking GitHub (`api_auth._by_refresh`)."""
    row = conn.execute("SELECT accounts_read_at FROM api_sessions WHERE family_id = %s", (family_id,)).fetchone()
    return None if row is None else row[0]


def accounts_of(conn: Any, family_id: int) -> "tuple[dt.datetime, list[Account]] | None":
    """When GitHub was last asked for `family_id`'s accounts, and the accounts it answered; `None` when it never was,
    which is a different answer from an empty list (`schema.sql`, `accounts_read_at`)."""
    read = conn.execute("SELECT accounts_read_at FROM api_sessions WHERE family_id = %s", (family_id,)).fetchone()
    if read is None or read[0] is None:
        return None
    rows = conn.execute("SELECT installation_id, login, type, role FROM api_accounts WHERE family_id = %s",
                        (family_id,)).fetchall()
    return read[0], [Account(*row) for row in rows]
