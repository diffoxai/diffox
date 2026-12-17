# tests/service/test_status_follows_the_account.py
"""A status belongs to the ACCOUNT, not to one installation of the App.

🔴 THE CODE CLAIMED THE PROPERTY AND THE MECHANISM DEFEATED IT. `webhook`'s own comment
says the allowlist is safe to reach early because *"a BLOCKED account cannot clear itself
by reinstalling"*, and `remember_installation` earns that by never writing `status`: a
returning row keeps what it had.

But GitHub does not preserve an installation id across uninstall→reinstall. It deletes the
installation and issues a NEW one. So `ON CONFLICT (installation_id)` matches nothing, the
INSERT takes the column's `pending` default, and both directions break:

  - a BLOCKED account comes back as a fresh `pending` row with nothing on it saying it was
    ever blocked, and an operator working the pending list admits them again — which is
    exactly the failure the comment claims to prevent
  - an ADMITTED, paying customer who reinstalls (the ordinary fix when reviews stop, or
    when repository selection is changed by removing and re-adding) silently drops to
    `pending`, every delivery answers `not_allowed`, and they read it as the product being
    broken

`account_id` was already stored for this and read by no query in the tree.

THE RULE IS ASYMMETRIC, AND DELIBERATELY:

  - `blocked` inherits LIBERALLY — by account id OR by login. A login can be renamed, so
    matching only the id would miss a return; missing one re-admits somebody who was shut
    off. A false match costs a wrongly-refused new account, which an operator clears in
    the panel.
  - `allowed` inherits STRICTLY — by account id only. GitHub frees a login when an account
    is deleted, and inheriting `allowed` through a reused login would admit a stranger to
    somebody else's paid seat.

The restrictive status inherits liberally; the permissive one inherits strictly.
"""
from __future__ import annotations

import pytest

from diffox.service import records
from diffox.service.records import _ReviewKey  # noqa: F401  (kept: same module surface)
from tests.service import ledger_before  # noqa: E402


def _install(conn, installation_id, *, login, account_id=None):
    return records.remember_installation(
        conn, installation_id, account_login=login, account_id=account_id)


def _status(conn, installation_id):
    with conn.cursor() as cur:
        cur.execute("SELECT status FROM installations WHERE installation_id = %s",
                    (installation_id,))
        return cur.fetchone()[0]


def _set(conn, installation_id, status, *, minutes_old=0):
    """Set a row's status, and optionally how long ago it was installed.

    🔴 `installed_at` IS SET EXPLICITLY WHEN IT MATTERS, and the default is why: `now()` in
    PostgreSQL is the TRANSACTION timestamp, so every row this fixture writes shares one.
    A tie-break ordered by recency then has nothing to order by, and a test meaning to
    prove the refusal wins a tie passes on a coin flip instead. The same trap cost a
    fixture in `test_admission_releases_what_waited` the same day.
    """
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE installations SET status = %s, "
            "       installed_at = now() - make_interval(mins => %s) "
            "WHERE installation_id = %s", (status, minutes_old, installation_id))


def test_a_BLOCKED_account_stays_blocked_under_a_new_installation_id(db):
    """🔴 THE ONE THE COMMENT PROMISED. Uninstalling is free and needs no credentials."""
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "blocked")

    status = _install(db, 200, login="acme", account_id=777)

    assert status == "blocked", "a blocked account cleared itself by reinstalling"
    assert _status(db, 200) == "blocked"


def test_a_BLOCKED_account_with_NO_ACCOUNT_ID_is_caught_by_its_login(db):
    """The liberal half, and the reason it is not the id alone: `account_id` is optional
    in the payload, so for some installations the login is the only handle there is.

    ⚠️ WHAT THIS DOES NOT CLAIM. An account that renames itself AND has no stored id is
    undetectable — there is nothing left to match on. That is a limit, written down rather
    than papered over, and it is why an id is stored at all.
    """
    _install(db, 100, login="acme", account_id=None)
    _set(db, 100, "blocked")

    assert _install(db, 200, login="acme", account_id=None) == "blocked"


def test_a_BLOCKED_account_that_RENAMED_is_caught_by_its_ID(db):
    """The other half of the same clause: the login moved, the id did not."""
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "blocked")

    assert _install(db, 200, login="acme-renamed", account_id=777) == "blocked"


def test_an_ALLOWED_customer_who_reinstalls_is_not_shut_off(db):
    """The other direction, and the one a paying customer meets. Reinstalling is what
    somebody tries when reviews stop, or when they change which repositories are
    selected."""
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "allowed")

    assert _install(db, 200, login="acme", account_id=777) == "allowed"


def test_ALLOWED_is_NOT_inherited_through_a_REUSED_LOGIN(db):
    """The strict half, and the asymmetry's whole point. GitHub frees a login when an
    account is deleted; inheriting `allowed` through one would hand a stranger somebody
    else's paid seat."""
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "allowed")

    assert _install(db, 200, login="acme", account_id=999) == "pending"


def test_BLOCKED_is_inherited_through_a_reused_login_and_that_is_the_trade(db):
    """The same reuse, the other status. A wrongly-refused new account is a click in the
    panel; a wrongly-admitted blocked one is the gate not existing."""
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "blocked")

    assert _install(db, 200, login="acme", account_id=999) == "blocked"


def test_a_BRAND_NEW_account_is_still_pending(db):
    """The floor. A rule that inherited from nothing would admit or refuse everyone."""
    assert _install(db, 100, login="stranger", account_id=1) == "pending"


def test_the_SAME_installation_returning_still_keeps_its_status(db):
    """The original property, unchanged: an id that comes back is the same installation
    and `status` is still never written on conflict."""
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "allowed")

    assert _install(db, 100, login="acme", account_id=777) == "allowed"


def test_when_an_account_matches_BOTH_ways_the_REFUSAL_wins(db):
    """🔴 THE TIE THE ORDER BY EXISTS FOR, and mutation found it missing. An account can
    leave more than one row behind — installed, admitted, blocked later, reinstalled —
    and both an `allowed` and a `blocked` row can match the same new installation.

    Ordering by recency alone would let whichever row happens to be newer decide, so an
    account blocked and then reinstalled twice could come back `allowed`. The refusal wins
    the tie, because the cost of the two mistakes is not symmetric: a wrongly-refused
    account is a click in the panel, a wrongly-admitted blocked one is the gate not
    existing.
    """
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "blocked", minutes_old=60)
    _install(db, 150, login="acme", account_id=777)
    # NEWER than the block, so ordering by recency alone would choose it — which is
    # exactly the ordering this test exists to refuse.
    _set(db, 150, "allowed", minutes_old=0)

    assert _install(db, 200, login="acme", account_id=777) == "blocked"


# --- AND SO DOES WHAT THE ACCOUNT CHOSE ----------------------------------------------
#
# 🔴 THE STATUS FOLLOWED THE ACCOUNT AND NOTHING ELSE DID. `remember_installation` named
# four columns on its INSERT and inherited one value, so an `allowed`, private customer
# who reinstalled came back `allowed` — on the standard seat, in the deployment's
# language, under the deployment's ceiling.
#
# THE MONEY FOLLOWED IT TOO, as a transfer pair on the ledger (a debit of the old id and
# an equal credit of the new one, both marked `reinstall`), until nothing was charged and
# no page read a balance (cleanup 8d of the own-key program): a reinstall writes no
# ledger row now, and the rows written before stay.


def _ledger(conn, installation_id):
    with conn.cursor() as cur:
        cur.execute("SELECT amount_usd, kind, reference FROM balance_events "
                    "WHERE installation_id = %s ORDER BY seq", (installation_id,))
        return [(float(a), k, r) for a, k, r in cur.fetchall()]


def _choose(conn, installation_id, **columns):
    """The knobs a customer sets, written the way the panel writes them — a direct UPDATE
    on the columns, because `update_installation_settings` does not write
    `weekly_review_cap`, which arrives by the panel's own statement."""
    sets = ", ".join(f"{name} = %s" for name in columns)
    with conn.cursor() as cur:
        cur.execute(f"UPDATE installations SET {sets} WHERE installation_id = %s",  # noqa: S608
                    (*columns.values(), installation_id))


@pytest.mark.parametrize("credited", [True, False], ids=["an account with a ledger", "an account with none"])
def test_a_reinstall_writes_no_ledger_row(db, credited):
    """The balance moved to the new id as a transfer pair until nothing was charged (cleanup 8d of the own-key program).
    Now a reinstall writes no ledger row — the old id keeps what it held, the new one holds nothing — and an account
    nobody metered gets none either. CONTROL: the ledger read sees the credit this test wrote."""
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "allowed")
    if credited:
        ledger_before.credit(db, 100, "10.00")

    assert _install(db, 200, login="acme", account_id=777) == "allowed"

    assert _ledger(db, 100) == ([(10.0, "credit", None)] if credited else [])
    assert _ledger(db, 200) == [] and ledger_before.balance(db, 200) is None


def test_the_SETTINGS_follow_an_ALLOWED_account_to_its_new_installation_id(db):
    """The language is the one that costs a silent regression: a customer who chose `de`
    and reinstalled onto a dropped setting would read reviews in the deployment's
    language instead of their own — asked for, silently not done."""
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "allowed")
    _choose(db, 100, lang="de", daily_review_cap=5, weekly_review_cap=20)
    # A ROW THE RETIRED AGENTS DIAL LEFT (it wrote them until 2026-11-06): it is no setting, and stays behind.
    db.execute("UPDATE installations SET quiet_agents = '[{\"agent\": \"security\", \"by\": \"customer\"}]'::jsonb "
               "WHERE installation_id = 100")

    _install(db, 200, login="acme", account_id=777)

    assert records.installation_lang(db, 200) == "de"
    caps = records.caps_for(db, 200, deployment_daily=50)
    assert (caps.daily, caps.weekly, caps.daily_is_chosen) == (5, 20, True)
    assert db.execute("SELECT quiet_agents IS NULL FROM installations WHERE installation_id = 200").fetchone() == (True,)


def test_the_PER_PULL_REQUEST_ceiling_follows_the_account_too(db):
    """🔴 `pr_review_cap` LANDED AFTER THIS CARRY WAS WRITTEN AND ZERO IS ITS WHOLE
    POINT. `per_pr_cap` reads NULL as "has not chosen" and resolves it to
    `AUTO_PAUSE_AFTER_REVIEWED_COMMITS`, while `0` is the customer saying "review nothing
    automatically, I will ask". Those are OPPOSITE policies through one column, so a
    reinstall that dropped the value would not fall back to a default — it would turn the
    dial that says "spend nothing" into one that spends on five commits of every pull
    request, silently, on the axis that decides spending.

    A SEPARATE TEST FROM THE OTHER SIX, because it is the case where losing the setting
    costs money rather than fidelity, and because a column added to this table later is
    exactly what this carry has to keep up with.
    """
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "allowed")
    _choose(db, 100, pr_review_cap=0)

    _install(db, 200, login="acme", account_id=777)

    assert records.per_pr_cap(db, 200) == 0, (
        "the customer's 'only when I ask' became 'review five commits of every pull "
        "request' by reinstalling")


def test_the_DEFAULT_PRODUCT_follows_the_account_too(db):
    """The column joined the table after the carry was written, which is the case the paragraph above
    `remember_installation`'s SELECT names — and `publish_floor`, one test up, is the one that did
    not join it, for a week. A customer who chose diffox ultra and reinstalled — which GitHub forces
    on an org that moves the App — would be reviewed with diffox from then on, with nothing on the
    Settings page to say the choice had been dropped."""
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "allowed")
    _choose(db, 100, default_product="ultra")

    _install(db, 200, login="acme", account_id=777)

    assert records.default_product(db, 200) == "ultra"
    assert records.default_product(db, 100) == "ultra", "POSITIVE CONTROL: the old row had it to give"


def test_the_CHANGE_OVERVIEW_switch_follows_the_account_too(db):
    """`change_notes` joined the carry the day it was added (2026-10-13). A customer who switched the change
    overview off and reinstalled would otherwise see it on every first review again, with Settings saying On — the
    column's NULL is on. ONLY THE `false` HALF DISCRIMINATES: the second half shows an account that never touched it
    is still on after a reinstall, but a carried NULL and an uncarried one are the same row, so it cannot tell
    whether the carry ran."""
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "allowed")
    records.update_installation_settings(db, 100, change_notes=False)

    _install(db, 200, login="acme", account_id=777)

    assert records.change_notes(db, 200) is False
    assert records.change_notes(db, 100) is False, "POSITIVE CONTROL: the old row had it to give"

    _install(db, 110, login="old", account_id=778)
    _set(db, 110, "allowed")
    _install(db, 210, login="old", account_id=778)
    assert db.execute("SELECT change_notes FROM installations WHERE installation_id = 210").fetchone() == (None,)


def test_WHO_ELSE_MAY_OPEN_A_PERSONS_PAGE_follows_the_account_too(db):
    """`person_page_viewers` joined the carry one release after the column was added: the reviewer of the release that
    added it found the list left behind. An owner who named a team's lead and reinstalled — which GitHub forces on an
    org that moves the App — would have found nobody named and nothing on Settings saying the list had been dropped,
    and the lead back to opening their own page alone.

    THREE ROWS, AND EACH ANSWERS ONE THING: the list travels; an account that named nobody is born with nobody named,
    NULL and not an empty list (`schema.sql`); and a list is NOT handed on through a `blocked` row, which matches by
    login as well as by id and so may be a stranger's — the rule `test_a_BLOCKED_inheritance_copies_NOTHING` holds
    for every setting, asked again here because this one opens pages."""
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "allowed")
    records.update_installation_settings(db, 100, person_page_viewers=["mona", "Lisa"])

    _install(db, 200, login="acme", account_id=777)

    assert records.who_may_open_person_pages(db, 200) == ("Lisa", "mona")
    assert records.who_may_open_person_pages(db, 100) == ("Lisa", "mona"), "POSITIVE CONTROL: the old row had it to give"

    _install(db, 110, login="old", account_id=778)
    _set(db, 110, "allowed")
    _install(db, 210, login="old", account_id=778)
    assert db.execute("SELECT person_page_viewers FROM installations WHERE installation_id = 210").fetchone() == (None,)

    _install(db, 120, login="freed", account_id=779)
    records.update_installation_settings(db, 120, person_page_viewers=["mona"])
    _set(db, 120, "blocked")
    assert _install(db, 220, login="freed", account_id=999) == "blocked"
    assert records.who_may_open_person_pages(db, 120) == ("mona",), "POSITIVE CONTROL: the blocked row had one to give"
    assert records.who_may_open_person_pages(db, 220) == ()


def test_a_BRAND_NEW_account_still_falls_back_to_the_deployments_ceiling(db):
    """The floor beside it: an account that chose nothing must still resolve to the
    deployment's number, so the carry cannot be a blanket write of zero."""
    _install(db, 100, login="stranger", account_id=1)

    assert records.per_pr_cap(db, 100) == records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS


def test_a_BLOCKED_inheritance_copies_NOTHING(db):
    """🔴 THE ASYMMETRY REACHES THE SETTINGS TOO. `blocked` inherits by account id OR
    LOGIN, and GitHub frees a login when an account is deleted — so a blocked row matched
    by login alone may belong to somebody else, and copying its language and ceilings
    onto a stranger's installation would hand over another account's choices."""
    _install(db, 100, login="acme", account_id=777)
    _set(db, 100, "blocked")
    _choose(db, 100, lang="de", daily_review_cap=5, sensitivity="low", default_product="ultra")
    ledger_before.credit(db, 100, "10.00")

    assert _install(db, 200, login="acme", account_id=999) == "blocked"

    assert records.installation_lang(db, 200) is None
    assert db.execute("SELECT sensitivity FROM installations WHERE installation_id = 200").fetchone()[0] is None, \
        "a new row carries no level, never the blocked row's 'low'"
    assert records.default_product(db, 200) is None
    assert records.caps_for(db, 200, deployment_daily=50).daily == 50
    assert ledger_before.balance(db, 200) is None and ledger_before.balance(db, 100) == 10.0
