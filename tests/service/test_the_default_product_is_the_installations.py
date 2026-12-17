"""The default product is the installation's: a column that says so, a reader, a writer that refuses
what no product is, and a review that runs as it.

The fixtures are `test_handler`'s — installation 7, pull request 12 of `acme/widgets` — because the setting is per
installation, and the proof that it reaches the engine is the environment the engine was started with.
"""
from __future__ import annotations

import pytest

from diffox.service import products, records

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from tests.service import test_handler as th  # noqa: E402 - after the importorskip

#: `seeded` is `test_handler`'s fixture; `admin`/`another_connection` under it are the package
#: conftest's, which pytest resolves without help.
seeded = th.seeded


def _product(conn, value) -> None:
    """Installation 7 with this default product — the row is CREATED here (`seeded` files `reviews`
    rows only, and an UPDATE under it would change nothing and test the fallback)."""
    conn.execute(
        "INSERT INTO installations (installation_id, account_login, status, default_product)"
        " VALUES (7, 'acme', 'allowed', %s) ON CONFLICT (installation_id)"
        " DO UPDATE SET default_product = EXCLUDED.default_product", (value,))
    assert conn.execute("SELECT count(*) FROM installations WHERE installation_id = 7"
                        "   AND default_product IS NOT DISTINCT FROM %s", (value,)).fetchone()[0] == 1


def test_null_is_the_boxes_own_and_ultra_is_read_back(seeded):
    _product(seeded, None)
    assert records.default_product(seeded, 7) is None
    _product(seeded, "ultra")
    assert records.default_product(seeded, 7) == "ultra"
    assert records.default_product(seeded, 999_777) is None, "no row has chosen nothing"


def test_the_column_refuses_what_no_product_is(seeded):
    """`diffox` among them: the box's own is NULL, never a second spelling of it."""
    with pytest.raises(psycopg.errors.CheckViolation):
        _product(seeded, "diffox")


def test_the_column_takes_every_product_an_installation_can_choose(seeded):
    """THE ONE COPY SQL CANNOT IMPORT, pinned: a product added to `products.ARM_OF` and not to the
    CHECK fails here as a refused INSERT, not as a 500 on the first customer who picks it."""
    assert products.ARM_OF, "POSITIVE CONTROL: there is a product to insert"
    for product in products.ARM_OF:
        _product(seeded, product)
        assert records.default_product(seeded, 7) == product


def test_the_writer_sets_clears_strips_and_refuses(seeded):
    _product(seeded, None)
    assert records.update_installation_settings(seeded, 7, default_product=" ultra ")
    assert records.default_product(seeded, 7) == "ultra"
    assert records.update_installation_settings(seeded, 7, default_product="   ")
    assert records.default_product(seeded, 7) is None, "an empty field clears it, and is not stored as ''"
    with pytest.raises(ValueError, match="not a product"):
        records.update_installation_settings(seeded, 7, default_product="pro")
    # `None` IS "LEAVE IT": a POST that never showed the field must not clear it.
    records.update_installation_settings(seeded, 7, default_product="ultra")
    records.update_installation_settings(seeded, 7, lang="en")
    assert records.default_product(seeded, 7) == "ultra"


# --- a review runs as it -------------------------------------------------------------------

from diffox import arms, naming, pricing  # noqa: E402
from diffox.service.records import _ReviewKey, review_id_for_delivery  # noqa: E402

ARM = naming.name("ARM")
KEY = "sk-ant-not-a-real-key"
#: THE BOX'S DEFAULT ARM, diffox's own (`arms.DEFAULT`), and the book that prices it. `sonnet-5.5-board`, priced by
#: `pricing.NORMAL`, stood here until the lens arms were deleted on 2026-11-24.
BOX = arms.DEFAULT
BOX_BOOK = pricing.book_for_arm(BOX)
#: AN ARM A REPOSITORY IS MAPPED TO, registered by the test that maps one: diffox's own recipe under a name of its own, so
#: the mapping's answer is told apart from the box's default and from the edition's arm (`sonnet-5.5` stood here until
#: the lens arms were deleted on 2026-11-24).
MAPPED = "look-mapped-by-the-operator"


def _reviewed(conn, work, monkeypatch, **settings) -> tuple[dict, dict]:
    """One review of acme/widgets pull request 12 on a box with these settings: the engine's environment, and the
    report its comment was rendered from."""
    envs, reports = [], []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        envs.append(env)
        return th._runner(work, usage=th._USAGE)(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    def _post(target, *, report, **_kw):
        reports.append(report)
        return 1

    th._review(conn, work, monkeypatch=monkeypatch, usage=th._USAGE,
               settings=th._Settings(default_arm=BOX, **settings), anthropic_api_key=KEY,
               posted=_post, run_override=_run, status=lambda *a, **k: None)
    engine = [e for e in envs if e and "GOOGLE_API_KEY" in e]
    assert engine and reports, "POSITIVE CONTROL: the engine ran and a comment was posted"
    return engine[0], reports[0]


def _price_version(conn) -> str:
    rid = review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))
    return conn.execute("SELECT price_version FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0]


#: What the worker's journal line about a fallback is found by.
_FALLBACK = "is not serving it"


def _fallback_lines(capsys) -> list[str]:
    """The journal's own account of a review that ran as something other than what was chosen."""
    return [line for line in capsys.readouterr().err.splitlines() if _FALLBACK in line]


@pytest.mark.usefixtures("operator_key")
def test_an_installation_that_chose_ultra_is_reviewed_on_the_ultra_arm_and_priced_by_its_book(
        seeded, tmp_path, monkeypatch, capsys):
    _product(seeded, "ultra")
    env, report = _reviewed(seeded, tmp_path, monkeypatch, ultra_selectable=True)
    # THE EDITION'S ARM AND ITS BOOK, read and not typed: ultra-lean's since 2026-10-23, when it stopped running `ultra`.
    edition = products.ARM_OF[products.ULTRA]
    assert env[ARM] == edition and env["ANTHROPIC_API_KEY"] == KEY
    assert _price_version(seeded) == pricing.book_for_arm(edition).tag
    assert "ultra_off" not in report
    assert _fallback_lines(capsys) == [], "and the journal says nothing about a fallback that did not happen"


def test_the_same_installation_on_a_box_not_serving_ultra_gets_the_default_and_is_told(
        seeded, tmp_path, monkeypatch, capsys):
    _product(seeded, "ultra")
    env, report = _reviewed(seeded, tmp_path, monkeypatch, ultra_selectable=False)
    assert env[ARM] == BOX
    assert _price_version(seeded) == BOX_BOOK.tag, "priced as the product that ran"
    assert "ultra_off" in report and report["ultra_off"] is True
    # AND THE OPERATOR IS TOLD, WHERE THE OPERATOR LOOKS. `report` is a dict nothing stores, and the comment is
    # the customer's: the journal line is the one record of the fallback the person who switched ultra off can
    # count. Deleting it left the whole suite green (the final review's mutant).
    said = _fallback_lines(capsys)
    assert len(said) == 1, said
    assert "installation 7" in said[0] and "acme/widgets#12" in said[0], said[0]


def test_an_installation_that_chose_nothing_is_untouched_by_the_switch(seeded, tmp_path, monkeypatch):
    _product(seeded, None)
    env, report = _reviewed(seeded, tmp_path, monkeypatch, ultra_selectable=True)
    assert env[ARM] == BOX and "ultra_off" not in report
    assert _price_version(seeded) == BOX_BOOK.tag


def test_a_mapped_repository_keeps_its_arm_whatever_its_installation_chose(seeded, tmp_path, monkeypatch):
    monkeypatch.setitem(arms.ARMS, MAPPED, dict(arms.ARMS[arms.DEFAULT]))
    assert MAPPED not in (BOX, products.ARM_OF[products.ULTRA]), "the fixture: a third arm"
    _product(seeded, "ultra")
    env, report = _reviewed(seeded, tmp_path, monkeypatch, ultra_selectable=True,
                            arm_repos=(("acme/widgets", MAPPED),))
    assert env[ARM] == MAPPED and "ultra_off" not in report
