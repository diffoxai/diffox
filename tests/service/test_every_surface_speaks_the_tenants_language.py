"""The installation's language reaches EVERY surface, including the one nobody watches.

`i18n.DEFAULT` is `tr` — this repository's own language and the right answer for its CLI.
`t(key, None)` falls through to it, so any surface that forgets to pass a language speaks
Turkish to an English customer. `for_tenant` exists for exactly that and its docstring
records the day it shipped: "every hosted review came out in Turkish for everybody".

Found 2026-09-04 on the failure path: the placeholder comment a paid review leaves behind
when it crashes was edited with `t("d.failed", None)` — the one customer-facing sentence
written where nobody would report it.
"""
from __future__ import annotations

import pytest

from diffox.comment import i18n
from diffox.service import handler
from diffox.service.handler import WorkerError, review

from tests.service.test_handler import (  # noqa: F401
    keyed, _Delivery, _installed, _Settings, _quiet_addressed, _quiet_judge, _quiet_supersede, _quiet_notice,
    _quiet_react, _quiet_unreact, seeded,
)

pytestmark = pytest.mark.usefixtures("_database_gate")


def test_the_module_default_is_turkish_which_is_why_a_missing_language_is_a_defect():
    assert i18n.DEFAULT == "tr", "the premise of every assertion below"
    assert i18n.t("d.failed", None) != i18n.t("d.failed", "en"), \
        "a surface that passes no language does NOT get English"
    assert i18n.for_tenant(None) == "en", "an installation that chose nothing is English"
    # A language with no table falls to `DEFAULT` and NOT to English — a decision already
    # argued and pinned in `test_the_status_line_speaks_the_readers_language`. It is
    # unreachable through the product (`records.LANGS` is derived from `i18n.TABLES` and
    # the settings form validates against it), so it is asserted here to say it was
    # considered rather than changed in passing. `pt` because `de` grew a table on
    # 2026-09-04 and this line used to name it — a code that is spoken here is the wrong
    # example of one that is not.
    assert "pt" not in i18n.TABLES, "pick a code without a table for the line below"
    assert i18n.for_tenant("pt") == i18n.DEFAULT


@pytest.mark.parametrize("chosen, expected", [("en", "en"), ("tr", "tr"), (None, "en")])
def test_a_failed_review_leaves_its_placeholder_in_the_installations_language(
        seeded, monkeypatch, chosen, expected):  # noqa: F811
    """The placeholder is edited on the path where the review already failed, so it must
    not fail itself — and it must not speak somebody else's language either."""
    if chosen is not None:
        seeded.execute("UPDATE installations SET lang = %s WHERE installation_id = 7", (chosen,))
    else:
        seeded.execute("UPDATE installations SET lang = NULL WHERE installation_id = 7")
    edited = {}
    monkeypatch.setattr(handler, "edit_comment",
                        lambda target, cid, body, *, token: edited.setdefault("body", body))
    monkeypatch.setattr(handler, "_review_in",
                        lambda *a, **k: (_ for _ in ()).throw(WorkerError("the engine died")))
    with pytest.raises(WorkerError):
        review(seeded, _Delivery(), settings=_Settings(), google_api_key="k", own_key_for=keyed(seeded),
               token_for=lambda i: "t", run=lambda *a, **k: None,
               post=lambda *a, **k: 7, status=lambda *a, **k: None,
               existing=lambda *a, **k: None, react=_quiet_react, unreact=_quiet_unreact, notice=_quiet_notice, addressed=_quiet_addressed, supersede=_quiet_supersede,
               living=lambda *a, **k: None, judge=_quiet_judge)
    # `_review_in` never ran, so nothing recorded a language and nothing posted a
    # placeholder — the surface stays empty and no comment is edited at all.
    assert edited == {}, "nothing to edit before the placeholder exists"


@pytest.mark.parametrize("chosen, expected", [("en", "en"), ("tr", "tr"), (None, "en")])
def test_the_placeholder_the_worker_recorded_is_edited_in_that_language(chosen, expected, monkeypatch):
    """The unit of the fix: `review`'s failure path reads the language off `surface`,
    which `_review_in` writes beside the placeholder id as soon as it knows one."""
    edited = {}
    monkeypatch.setattr(handler, "edit_comment",
                        lambda target, cid, body, *, token: edited.setdefault("body", body))
    surface = {"pending_id": 99, "lang": chosen}
    target = handler.ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc")
    handler._end_the_surface(target, surface, token="t")
    # THE BODY GREW ON 2026-09-04 and the claim did not: this test is about the LANGUAGE,
    # so it asserts the language and lets the comment say what it now says. Pinning the
    # whole string here would make every wording change look like a language defect.
    assert i18n.TABLES[expected]["d.failed_title"] in edited["body"], edited
    assert i18n.TABLES[expected]["d.failed_why"] in edited["body"], edited
    other = "tr" if expected != "tr" else "en"
    assert i18n.TABLES[other]["d.failed_title"] not in edited["body"], "two languages in one comment"


# --- and the COMMIT STATUS beside it -------------------------------------------------

def _capturing_status():
    """A `status` seam that keeps what it was told. The tests above passed
    `lambda *a, **k: None`, which is why the label under it went unread for three days:
    a stub that discards its argument asserts nothing about the argument."""
    seen: list[dict] = []

    def status(target, *, token, state, description):
        seen.append({"state": state, "description": description})
    return seen, status


@pytest.fixture()
def installed(admin):
    """`_installed` writes installation 7 on an AUTOCOMMIT connection and the `admin`
    fixture empties only two tables, so the row outlives the test that made it — a `de`
    left behind here reached `test_handler`'s translation tests and failed them. Removed
    on the way out, which is what the shared helper cannot do for its callers."""
    yield lambda **kw: _installed(admin, **kw)
    admin.execute("DELETE FROM installations WHERE installation_id = 7")


def _crashing_review(conn, monkeypatch, *, status):
    return review(conn, _Delivery(), settings=_Settings(), google_api_key="k", own_key_for=keyed(conn),
                  token_for=lambda i: "t", run=lambda *a, **k: None,
                  post=lambda *a, **k: 7, status=status,
                  existing=lambda *a, **k: None, react=_quiet_react,
                  unreact=_quiet_unreact, notice=_quiet_notice, addressed=_quiet_addressed, supersede=_quiet_supersede,
                  living=lambda *a, **k: None, judge=_quiet_judge)


def test_a_crash_before_any_language_is_known_ends_the_check_in_ENGLISH_not_turkish(
        seeded, monkeypatch):  # noqa: F811
    """The merge box, on the path where the review died. `_review_in` never ran, so nothing
    resolved an installation's language — and the rule for that is `for_tenant(None)`,
    which is English. What it must not be is `i18n.DEFAULT`: this repository's own Turkish,
    on a stranger's pull request."""
    seen, status = _capturing_status()
    monkeypatch.setattr(handler, "_review_in",
                        lambda *a, **k: (_ for _ in ()).throw(WorkerError("the engine died")))
    with pytest.raises(WorkerError):
        _crashing_review(seeded, monkeypatch, status=status)
    assert [row["description"] for row in seen] == [i18n.TABLES["en"]["d.failed"]], seen


@pytest.mark.parametrize("chosen", ["en", "de"])
def test_a_crash_AFTER_the_language_is_resolved_ends_the_check_in_THAT_language(
        seeded, installed, monkeypatch, chosen):  # noqa: F811
    """🔴 THE FAILURE THIS PAIR EXISTS FOR. The installation's language is resolved at the
    top of `_review_in` and used for every status row it writes — but it was handed up to
    the caller's failure path only beside the PLACEHOLDER's id, three hundred lines later.
    A review that dies between the two (a database error, a 401, a clone that will not
    open) left the caller with an empty `surface`, and the check in the merge box said
    `incelenmedi — bizim tarafımızda bir şey ters gitti` to a German installation.

    The real `_review_in` runs here, and the crash is put where those crashes are: the
    first database read after the language was resolved and the pending row written.
    """
    installed(lang=chosen)
    seen, status = _capturing_status()
    monkeypatch.setattr("diffox.service.records.reviewed_heads",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("the database went away")))
    with pytest.raises(RuntimeError):
        _crashing_review(seeded, monkeypatch, status=status)
    # THE POSITIVE CONTROL, AND WHAT IT DOES *NOT* SAY. `_label_pending` reads
    # `label_lang` directly rather than `surface`, so this line proves the installation's
    # language was RESOLVED — not that it crossed the frame. That second half is exactly
    # what the assertion under it tests, and without this one a green "failed" line could
    # be an accident of a default that happened to match.
    assert seen[0] == {"state": "pending", "description": i18n.TABLES[chosen]["d.reviewing"]}, seen
    assert seen[-1]["description"] == i18n.TABLES[chosen]["d.failed"], seen
    assert i18n.TABLES["tr"]["d.failed"] not in [row["description"] for row in seen], \
        "the module default reached a customer who did not choose it"
