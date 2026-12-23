"""The operator's door, for a test that is about a page behind it: one operator, one session, one form token.

`/admin` opens to a console session whose GitHub id `Settings.operator_ids` names (`panel._guard`) and to nothing else,
so a test that reads an operator page needs three things that agree: a box that names an operator (`SETTINGS`), that
person's session row (`opened`), and the cookie that carries it (`auth` for one request, `sign_in` for a whole client).
`FORM` is the token that session's forms carry. The door itself is tested in
`test_the_operator_is_a_github_user_id.py`, which builds its own.

THE OPERATOR IS NOBODY ELSE IN THE SUITE (`OPERATOR`): the Growth and Traffic pages leave the operators' own accounts out
of their counts, so an id a seed also gives a customer would change what those pages say.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from diffox.service import login as login_mod
from diffox.service import records

OPERATOR = 990001
LOGIN = "op-person"
SECRET = "s" * 32
SESSION = "the-operators-session"

#: The `Settings` fields that mount the panel and let `OPERATOR` in.
SETTINGS: "dict[str, Any]" = {"github_client_id": "Iv1.client", "github_client_secret": "cs", "session_secret": SECRET,
                              "operator_ids": (OPERATOR,)}

#: What a form posted from a page this session opened carries.
FORM = login_mod.form_token(SECRET, login_mod._hash(SESSION))

#: Past every clock a test hands the panel: a session is measured against the page's own `now`.
_NEVER = dt.datetime(2999, 1, 1, tzinfo=dt.timezone.utc)


def opened(conn: Any, *, who: int = OPERATOR) -> None:
    """The operator's session row on `conn`, replaced when it is there: one test may open the door twice."""
    conn.execute("DELETE FROM user_sessions WHERE token_id_hash = %s", (login_mod._hash(SESSION),))
    records.open_session(conn, token_id_hash=login_mod._hash(SESSION), github_user_id=who, login=LOGIN,
                         token="ghu_tok", expires_at=_NEVER)


def auth() -> "dict[str, str]":
    """The session cookie as one request's headers. A client's own cookies are not sent beside it."""
    return {"Cookie": f"{login_mod.SESSION_COOKIE}={SESSION}"}


def sign_in(client: Any, conn: Any, *, who: int = OPERATOR) -> Any:
    """`client`, signed in as the operator for every request it makes."""
    opened(conn, who=who)
    client.cookies.set(login_mod.SESSION_COOKIE, SESSION)
    return client
