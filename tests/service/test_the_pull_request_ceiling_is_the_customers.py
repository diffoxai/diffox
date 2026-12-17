"""How many commits of ONE pull request are reviewed automatically, per installation.

The number was `records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS`, one integer for every
customer at once, and this is the column that lets one of them choose. Three claims, and
the third is the one the feature is FOR:

  - a NULL column is the deployment's number, and an installation's own beats it;
  - the pause fires at that number, wherever it came from;
  - `0` means nothing is reviewed automatically — and a mention still reviews, which is
    the exit the surface promises at every other ceiling.

The fixtures are `test_handler`'s: one installation (7) with one pull request
(`acme/widgets` pull request 12), because the ceiling is per installation and the count is per pull
request, and a second installation would test neither.
"""
from __future__ import annotations

import re

import pytest

from diffox.service import records

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from tests.service import test_handler as th  # noqa: E402 - after the importorskip

_USAGE = th._USAGE
#: `seeded` is `test_handler`'s fixture and `admin`/`another_connection` under it are the
#: package conftest's, which pytest resolves without help.
seeded = th.seeded


def _cap(conn, value: "int | None") -> None:
    """Installation 7 with this ceiling — and the row is CREATED here.

    `seeded` files `reviews` rows only, so an `UPDATE installations` under it changes
    nothing and every assertion below reads the fallback. That is the shape this suite
    calls a fixture agreeing with the code and nothing else: the first draft of this
    helper was an UPDATE and the resolution test passed the default three times.
    """
    conn.execute(
        "INSERT INTO installations (installation_id, account_login, status, pr_review_cap)"
        " VALUES (7, 'acme', 'allowed', %s) ON CONFLICT (installation_id)"
        " DO UPDATE SET pr_review_cap = EXCLUDED.pr_review_cap", (value,))
    assert conn.execute(
        "SELECT count(*) FROM installations WHERE installation_id = 7"
        "   AND pr_review_cap IS NOT DISTINCT FROM %s", (value,)).fetchone()[0] == 1


def _ran(conn, work, monkeypatch, **kw) -> "tuple[bool, list]":
    """Did the engine run, and what did the status rows say."""
    ran, rows = [], []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        ran.append(cmd)
        return th._runner(work, usage=_USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                              timeout=timeout)

    th._review(conn, work, monkeypatch=monkeypatch, usage=_USAGE,
               posted=lambda *a, **k: 1, run_override=_run,
               status=lambda *a, **k: rows.append((k.get("state"), k.get("description"))),
               **kw)
    return bool(ran), rows


def test_a_null_column_is_the_deployment_number_and_a_choice_beats_it(seeded):
    """The absent-key rule on the axis that decides spending: NULL is "nobody chose",
    and `0` is a choice — read as the same thing they would be opposite policies."""
    default = records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS
    _cap(seeded, None)
    assert records.per_pr_cap(seeded, 7) == default
    _cap(seeded, 2)
    assert records.per_pr_cap(seeded, 7) == 2
    _cap(seeded, 0)
    assert records.per_pr_cap(seeded, 7) == 0, "zero is the customer's choice, not an absence"
    assert records.per_pr_cap(seeded, 999_777) == default, \
        "an installation with no row falls back, as every other reader of it does"


def test_the_pause_fires_at_the_installations_own_number(seeded, tmp_path, monkeypatch,
                                                         capsys):
    """Two reviewed commits and a ceiling of two: the third push is not reviewed. The
    control is the same world under a ceiling of five, which IS reviewed — so the test
    fails if the gate reads the deployment default instead of the column."""
    th._completed(seeded, head="sha-0")
    th._completed(seeded, head="sha-1")
    _cap(seeded, 2)
    ran, rows = _ran(seeded, tmp_path, monkeypatch)
    assert not ran, "the engine ran past the installation's own ceiling"
    assert rows[-1][0] == "success" and "paused after 2 commits" in rows[-1][1]
    assert "paused after 2 reviewed commits" in capsys.readouterr().err

    _cap(seeded, 5)
    ran, _ = _ran(seeded, tmp_path, monkeypatch)
    assert ran, "CONTROL: two reviews are under a ceiling of five and must be reviewed"


def test_at_zero_nothing_is_reviewed_automatically_and_no_commits_are_counted(
        seeded, tmp_path, monkeypatch, capsys):
    """A fresh pull request, no reviewed commit anywhere — and the automatic review does
    not run. The surface must not say "paused after 0 commits": nothing was counted, the
    customer switched the automatic half off, and the sentence has to be that one."""
    _cap(seeded, 0)
    ran, rows = _ran(seeded, tmp_path, monkeypatch)
    assert not ran, "a ceiling of zero reviewed a push anyway"
    said = rows[-1][1]
    assert "0 commits" not in said and "after" not in said, said
    assert "@diffox-ai" in said, "the way back in is the handle the matcher accepts"
    assert "automatic" in said.lower()
    assert "automatic review is off" in capsys.readouterr().err.lower()


def test_a_mention_reviews_when_the_automatic_reviews_are_off(seeded, tmp_path,
                                                              monkeypatch):
    """The whole point of `0` rather than `status = blocked`: the customer keeps the
    product and decides when to spend. A mention is a person asking, and it is never
    paused — the same argument the auto-pause was shipped with."""
    _cap(seeded, 0)
    ran, _ = _ran(seeded, tmp_path, monkeypatch, event="issue_comment",
                  body=th._mention_body())
    assert ran, "a mention was refused by a ceiling that is only for automatic reviews"


def test_a_typed_ceiling_is_bounded_by_what_the_column_holds_and_not_by_its_absolute_value(db):
    """The range `integer` actually has, asserted where the two surfaces share it.

    Both ends are here because the check was `abs(value) > _INT4_MAX` and refused
    `-2147483648`, which the column holds — the value is refused a line later for being
    negative, so no request answered differently and only the comment was wrong. This is
    the one place that difference is observable, which is why the claim is asserted on
    the function rather than through a POST that cannot tell the two refusals apart.

    🔴 POSTGRES IS THE ORACLE. The two ends are still spelled from `_INT4_MAX` — no query
    hands back a type's range without naming it — but each one is CHECKED against the
    column before it is used, in both directions: the column takes `lo` and `hi` and
    refuses the two beyond them. That is what a wrong constant cannot survive, and the
    first version had no such check: it computed both ends from the constant it was
    testing and agreed with the code and nothing else, this suite's own recurring defect.
    Verified by setting `_INT4_MAX` to 9999, which this test fails and the first version
    passed.
    """
    lo, hi = -records._INT4_MAX - 1, records._INT4_MAX
    for value in (lo, hi):
        assert db.execute("SELECT %s::integer", (value,)).fetchone()[0] == value, \
            f"the column does not hold {value}; the constant is not Postgres's"
        assert records.number_of_reviews(str(value)) == value
    for beyond in (lo - 1, hi + 1):
        with pytest.raises(psycopg.errors.NumericValueOutOfRange):
            db.execute("SELECT %s::integer", (beyond,)).fetchone()
        db.execute("ROLLBACK")   # the failed cast poisoned this transaction
        with pytest.raises(ValueError):
            records.number_of_reviews(str(beyond))
    with pytest.raises(ValueError):
        records.number_of_reviews("two")


def test_the_operator_sees_the_same_ceiling_and_may_set_it(db):
    """The operator's own settings form carries every column the customer's does, so a
    support question is answered from one page. `0` is accepted here for the same reason
    and negative is refused, as the day's cap refuses zero."""
    from tests.service import test_the_fleet_inbox_and_the_installation_page_act as fl  # noqa: PLC0415

    fl._install(db, 6210, "northwind")
    c = fl._client(db)
    # The installation's own Settings tab keeps its limits beside its review preferences.
    page = c.get("/admin/i/6210?tab=settings", headers=fl._auth()).text
    assert 'name="pr_review_cap"' in page and "Reviews per pull request" in page
    row = page.split('<label class="frow-label" for="cap-pr">', 1)[1].split("</aside>", 1)[0].split('class="frow"', 1)[0]
    assert "ran today" not in row and "ran this week" not in row, \
        "a per-pull-request ceiling has no fleet-wide spend to print beside it"
    assert re.search(rf'id="cap-pr" value=""[^>]*placeholder="{records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS}"', page), \
        "where an unset ceiling falls back to, said on the page"
    assert f"Blank follows the default ({records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS})" in page
    assert c.post("/admin/i/6210/settings", data={"token": fl.FORM, "pr_review_cap": "0"},
                  headers=fl._auth(), follow_redirects=False).status_code == 303
    assert records.per_pr_cap(db, 6210) == 0
    assert c.post("/admin/i/6210/settings", data={"token": fl.FORM, "pr_review_cap": "-1"},
                  headers=fl._auth(), follow_redirects=False).status_code == 400
    assert records.per_pr_cap(db, 6210) == 0, "a refused value wrote nothing"
    # THE SAME BOUND AS THE CONSOLE'S, because it is the same function: a ceiling wider
    # than the column is a 400 here too and not a database error — and each column is
    # READ BACK, because "refused" and "wrote nothing" are two facts and the loop used to
    # check the second one on `pr_review_cap` alone.
    def _stored(column: str):
        return db.execute(  # noqa: S608 - the name is this test's own literal
            f"SELECT {column} FROM installations WHERE installation_id = 6210").fetchone()[0]

    db.execute("UPDATE installations SET daily_review_cap = 9 WHERE installation_id = 6210")
    for column, before in (("pr_review_cap", 0), ("daily_review_cap", 9)):
        assert c.post("/admin/i/6210/settings",
                      data={"token": fl.FORM, column: str(records._INT4_MAX + 1)},
                      headers=fl._auth(), follow_redirects=False).status_code == 400, column
        assert _stored(column) == before, f"{column}: a refused value wrote something"
    # AND WHITESPACE CLEARS BOTH, which is the operator half of the parity the console
    # test claims. `" "` is what a paste or an autofill leaves behind.
    for column in ("pr_review_cap", "daily_review_cap"):
        assert c.post("/admin/i/6210/settings", data={"token": fl.FORM, column: "  "},
                      headers=fl._auth(), follow_redirects=False).status_code == 303, column
        assert _stored(column) is None, f"{column}: whitespace did not clear it"
    assert c.post("/admin/i/6210/settings", data={"token": fl.FORM, "pr_review_cap": ""},
                  headers=fl._auth(), follow_redirects=False).status_code == 303
    assert records.per_pr_cap(db, 6210) == records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS


def test_the_ceiling_is_written_by_the_form_and_what_is_not_a_ceiling_is_refused(seeded):
    """`0` is accepted here and REFUSED for the day's cap, and the asymmetry is the
    feature: a day of zero reviews is `status`'s job (there is no way to ask for one
    back), while a pull request of zero automatic reviews still has the mention."""
    _cap(seeded, None)
    assert records.update_installation_settings(seeded, 7, pr_review_cap="3")
    assert records.per_pr_cap(seeded, 7) == 3
    assert records.update_installation_settings(seeded, 7, pr_review_cap="0")
    assert records.per_pr_cap(seeded, 7) == 0
    assert records.update_installation_settings(seeded, 7, pr_review_cap="")
    assert records.per_pr_cap(seeded, 7) == records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS
    for bad in ("two", "-1", "1.5"):
        with pytest.raises(ValueError):
            records.update_installation_settings(seeded, 7, pr_review_cap=bad)
    assert records.per_pr_cap(seeded, 7) == records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS, \
        "a refused value wrote nothing"
