"""An account that stores its own Anthropic key reads no money words — the wiring's half.

Step 6 of the own-key program, part 1. Since step 4 such an
account is charged nothing, and it still read leftover money sentences: on its pull request (a cap, a pause, a failed or a
given-up review, a head that moved before its review started, a release not reviewed again) and in the console (the code
scan's sentences, Ayarlar's two feet, İncelemeler's Ücret column, figure and stat, the review page's Ücret card,
Hesaplarım's sum). Each surface here is drawn twice through the real path — for an account that stores a key, and for one
that does not — and each "not said" is scoped to the surface that would have said it, with a floor: the surface was drawn
and carries its other words. The account with no key read every money word it read before, the positive control, until
nothing was charged (cleanup 8d of the own-key program): neither reads one now, and the control that the scan can see a
money word is the renderers' (`n.no_key_why`, `tests/comment/test_an_own_key_note_says_no_money.py`).

WHO IS AN OWN-KEY ACCOUNT, BY WHEN IT IS ASKED: before the review's key is resolved, an account that stores one and a worker
that reads own keys (`handler._keyed`, the read the balance gate asks, so the two search one set — a stored key with no reader
is today's account); once a run has resolved its key, that key (`surface["own_key"]`, `records.ran_on_own_key`); in the
console, `records.holds_own_key`, which every tab reads.

The renderers' half is `tests/comment/test_an_own_key_note_says_no_money.py`, whose money stems this file reads.
"""
from __future__ import annotations

import subprocess

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.comment import i18n, summary  # noqa: E402 - after the importorskip, on purpose
from diffox.service import block, handler, records  # noqa: E402
from diffox.service.handler import ReviewTarget  # noqa: E402
from diffox.service.states import KIND_CAPPED_NOTICE  # noqa: E402
from diffox.service.worker import WorkerError  # noqa: E402

from tests.comment.test_an_own_key_note_says_no_money import STEMS  # noqa: E402
from tests.service import test_a_single_pr_release_is_not_reviewed_again as _release  # noqa: E402
from tests.service import test_handler as _h  # noqa: E402

#: `test_handler`'s database fixture, resolved through the package conftest.
seeded = _h.seeded
pytestmark = pytest.mark.usefixtures("_database_gate")

#: The installation `seeded` files its reviews under, and the console's (`test_console`'s account 42).
ACME, CONSOLE = 7, 42
#: The shape of a customer's key and not one.
OWN = "sk-ant-" + "Mw3k" * 12
#: Each account, as the parametrised tests below name it: does it store a key, and does this worker read own keys.
KINDS = {"own key": (True, True), "no key": (False, True)}


def _own(conn, inst):
    return OWN


def _none(conn, inst):
    return None


def _hold_a_key(conn, installation_id: int) -> None:
    """A stored key, as `keep_provider_key` stores one. Every read asked here reads whether the row exists; none opens it."""
    assert records.keep_provider_key(conn, installation_id, provider=records.OWN_KEY_PROVIDER,
                                     sealed="v1.sealed.for-this-test", tail=OWN[-4:])


def _account(conn, *, key: bool) -> None:
    """ACME, allowed and Turkish, with a balance to review on — and its own key where `key` says so."""
    conn.execute("INSERT INTO installations (installation_id, account_login, status, lang) VALUES (%s, 'acme', "
                 "'allowed', 'tr') ON CONFLICT (installation_id) DO UPDATE SET status = 'allowed', lang = 'tr', "
                 "uninstalled_at = NULL", (ACME,))
    conn.execute("INSERT INTO balance_events (installation_id, amount_usd, kind) VALUES (%s, 5, 'credit')", (ACME,))
    if key:
        _hold_a_key(conn, ACME)


def _money(text: str, lang: str = "tr") -> bool:
    return STEMS[lang] in text.lower()


def _said(own: bool, text: str, *, floor: str) -> None:
    """The one assertion every pull-request surface here makes: drawn (`floor`, a sentence of its own that is not about
    money), and naming no money whoever's key it is (it named money for an account with no key of its own until cleanup
    8d of the own-key program)."""
    assert floor in text, {"floor": floor, "drawn": text}
    assert not _money(text), {"own key": own, "drawn": text}


def _notices():
    said: list = []

    def notice(target, *, token, kind, body):
        said.append((kind, body))
        return 1

    return said, notice


# --- the pull request: the pause and the cap ------------------------------------------------------------------------

@pytest.mark.parametrize("own", [True, False], ids=["own key", "no key"])
def test_the_pause_note_says_no_money_to_an_own_key_account(seeded, tmp_path, monkeypatch, own):
    _account(seeded, key=own)
    for n in range(records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS):
        _h._completed(seeded, head=f"sha-{n}")
    said, notice = _notices()
    assert _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE, notice=notice,
                      own_key_for=_own if own else _none) is None
    assert [kind for kind, _ in said] == ["paused"], said
    _said(own, said[0][1], floor=i18n.t("n.paused_title", "tr"))


def test_a_key_with_no_reader_is_told_no_money_either(seeded, tmp_path, monkeypatch):
    """THE GATE'S SET, NOT THE TABLE'S: a stored key this worker does not read is a review on the operator's keys
    (`handler._keyed`, `own_key_for is not None`), which was charged and told so until cleanup 8d; its note says no money
    now, as every account's does."""
    _account(seeded, key=True)
    for n in range(records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS):
        _h._completed(seeded, head=f"sha-{n}")
    said, notice = _notices()
    _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE, notice=notice, own_key_for=None)
    _said(False, said[0][1], floor=i18n.t("n.paused_title", "tr"))


@pytest.mark.parametrize("own", [True, False], ids=["own key", "no key"])
def test_the_pause_banner_is_asked_in_place_of_the_note(seeded, tmp_path, monkeypatch, own):
    """Inside the one-block switch the pause is said over the summary (`_Banners.paused`) and not as a note, for either
    account; what the banner then says is the renderer's (`summary.banner_paused`). (It was asked with the account's key
    until the banner had nothing of money left to choose between: cleanup 8d of the own-key program.)"""
    _account(seeded, key=own)
    for n in range(records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS):
        _h._completed(seeded, head=f"sha-{n}")
    asked: list = []

    class _Up:
        def paused(self, token, *, reviewed, mention):
            asked.append(reviewed)
            return True

        def down(self, token, **_kw):
            return None

    monkeypatch.setattr(handler, "_banners_for", lambda *a, **k: _Up())
    said, notice = _notices()
    _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE, notice=notice,
               own_key_for=_own if own else _none)
    assert asked == [records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS] and said == [], (asked, said)


@pytest.mark.parametrize("own", [True, False], ids=["own key", "no key"])
def test_the_pause_banner_says_no_money_to_an_own_key_account(seeded, own):
    """`_Banners.paused`'s banner is what `block.put_banner` writes, and it says no money (it was handed the account's
    `own_key` until cleanup 8d)."""
    written: list = []
    target = ReviewTarget(installation_id=ACME, repo="acme/widgets", pr=12, head_sha="abc123", base_ref="main")
    up = handler._Banners(seeded, target, review_id="r", upgrade=None, bot_id=1, lang="tr", surface={},
                          find=lambda *a, **k: _Found(), living=lambda *a, **k: None)
    sha = "f518" * 10

    def put_banner(target, where, banner_for, *, token):
        written.append(banner_for(sha))
        return True

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(block, "put_banner", put_banner)
        assert up.paused("tok", reviewed=5, mention="@diffoxai")
    _said(own, written[0], floor=i18n.t("n.paused_title", "tr"))


class _Found:
    """A review block as `living_block` finds one: its review's id and the commit its summary is stamped with."""
    id, sha, upgrade = 99, "f518" * 10, None


class _Page:
    """The redrawn comment's style (`handler._page_for`), as much of it as the pause reads: where its images are."""
    root = "https://diffox.example"


@pytest.mark.parametrize("own", [True, False], ids=["own key", "no key"])
def test_the_pause_head_of_the_redrawn_comment_says_no_money_to_an_own_key_account(monkeypatch, own):
    """The redrawn comment's half of `_Banners.paused`: the pause is drawn into the summary's head (`page.paused_over`)
    from the same banner, so it says no money either."""
    drawn: list = []
    target = ReviewTarget(installation_id=ACME, repo="acme/widgets", pr=12, head_sha="abc123", base_ref="main")
    up = handler._Banners(None, target, review_id="r", upgrade=None, bot_id=1, lang="tr", surface={},
                          find=lambda *a, **k: None, living=lambda *a, **k: None, page=_Page())
    monkeypatch.setattr(up, "where", lambda token: block.Where(99, review=False))
    monkeypatch.setattr(handler, "rewrite_comment",
                        lambda target, cid, transform, *, token: transform("body", "f518" * 10) is not None)
    monkeypatch.setattr(handler._page, "paused_over",
                        lambda body, *, banner, lang, root: drawn.append(banner) or body)
    assert up.paused("tok", reviewed=5, mention="@diffoxai")
    _said(own, drawn[0], floor=i18n.t("n.paused_title", "tr"))


def test_the_cap_note_says_no_money_to_an_own_key_account(seeded, tmp_path, monkeypatch):
    """Own key only: an account with none is held for its key before any cap is asked (`handler._refuse_if_capped`'s key
    arm, step 6 of the own-key program), so it is never told a cap."""
    own = True
    _account(seeded, key=own)
    _h._spend(seeded, 1, installation_id=ACME)
    said, notice = _notices()
    assert _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE, notice=notice,
                      settings=_h._Settings(daily_review_cap=1), own_key_for=_own) is None
    assert _h._settled(seeded) == "capped" and [kind for kind, _ in said] == ["capped_day"], said
    _said(own, said[0][1], floor=i18n.t("n.capped_day_title", "tr", n=1))


class _Tokens:
    def get(self, installation_id):
        return type("T", (), {"token": f"ghs_for_{installation_id}"})()


@pytest.mark.parametrize("own", [True, False], ids=["own key", "no key"])
def test_the_front_doors_cap_note_says_no_money_to_an_own_key_account(seeded, monkeypatch, own):
    """The note a worker writes for a delivery the front door refused at the day's cap (`_say_capped`), through the job's
    own door (`review_delivery`), which hands it the worker's reader of own keys."""
    _account(seeded, key=own)
    said, notice = _notices()
    monkeypatch.setattr(handler, "_deps", lambda: {"settings": _h._Settings(), "key": "k", "tokens": _Tokens()})
    monkeypatch.setattr(handler, "_our_mention", lambda deps: "@diffoxai")
    monkeypatch.setattr(handler, "post_status", lambda *a, **k: None)
    monkeypatch.setattr(handler, "post_refusal_notice", notice)
    assert handler.review_delivery(seeded, _h._Delivery(kind=KIND_CAPPED_NOTICE)) is None
    assert [kind for kind, _ in said] == ["capped_day"], said
    _said(own, said[0][1], floor=i18n.t("n.capped_next_own_key", "tr"))


# --- the pull request: a review that did not finish, or was not published --------------------------------------------

def _placeholder(monkeypatch) -> list:
    edited: list = []
    monkeypatch.setattr(handler, "post_pending", lambda *a, **k: 7788)
    monkeypatch.setattr(handler, "edit_comment", lambda target, cid, body, *, token: edited.append((cid, body)))
    return edited


def test_the_failed_placeholder_says_no_money_for_an_own_key_review(seeded, tmp_path, monkeypatch):
    """The engine fails on a key nobody refused: `_end_the_surface` reads whose key the round resolved off `surface`. Own
    key only: no engine runs for an account with none (step 6 of the own-key program)."""
    own = True
    _account(seeded, key=own)
    edited = _placeholder(monkeypatch)
    with pytest.raises(WorkerError):
        _h._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_h._USAGE, review_exit=1, own_key_for=_own)
    (cid, body), = [e for e in edited if e[0] == 7788]
    _said(own, body, floor=i18n.t("d.failed_title", "tr"))


def test_the_gave_up_placeholder_says_no_money_for_an_own_key_review(seeded, tmp_path, monkeypatch):
    """The engine times out after the spend: `_give_up` asks the row whose key that run spent (`records.ran_on_own_key`).
    Own key only: no engine runs for an account with none (step 6 of the own-key program)."""
    own = True
    _account(seeded, key=own)
    edited = _placeholder(monkeypatch)
    engine = _h._runner(tmp_path, usage=_h._USAGE)

    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[:2] == ["diffox", "review"]:
            raise subprocess.TimeoutExpired(argv, timeout or 900)
        return engine(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    assert _h._review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=run, own_key_for=_own) is None
    assert _h._settled(seeded) == "already_paid"
    assert records.ran_on_own_key(seeded, records.review_id_for_delivery(records._ReviewKey(
        installation_id=ACME, repo="acme/widgets", pr=12, head_sha="abc123"))) is own
    (cid, body), = [e for e in edited if e[0] == 7788]
    _said(own, body, floor=i18n.t("d.gave_up_title", "tr"))


def test_a_row_that_ran_on_nobodys_key_is_not_an_own_key_run(db):
    """`records.ran_on_own_key`'s two negatives: the operator's NULL and a row that is not there."""
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, key_owner) "
               "VALUES ('rk-own', 93901, 'a/b', 1, 'h1', '{}'::jsonb, 'customer'), "
               "       ('rk-ours', 93901, 'a/b', 1, 'h2', '{}'::jsonb, NULL)")
    assert records.ran_on_own_key(db, "rk-own") is True, "control: the customer's key"
    assert records.ran_on_own_key(db, "rk-ours") is False
    assert records.ran_on_own_key(db, "rk-no-such-row") is False


def _summary_under_a_reviewing_banner() -> tuple[str, str]:
    """A review block's body while a later round reads it: the reviewing banner over a summary stamped with its commit."""
    sha, newer = "f518" * 10, "e417" * 10
    summary_md = summary.MARKER + summary.sha_marker(sha) + "\n\n### Bulgular"
    return sha, summary.block_body(summary_md, banner=summary.banner_reviewing(newer, sha, "tr"))


@pytest.mark.parametrize("own", [True, False], ids=["own key", "no key"])
def test_the_failed_banner_says_no_money_for_an_own_key_round(own, monkeypatch):
    """`_end_the_surface` takes the round's reviewing banner down with the failure's, which reads `surface["own_key"]`."""
    sha, body = _summary_under_a_reviewing_banner()
    written: list = []
    monkeypatch.setattr(block, "_body_now", lambda target, where, *, token, request: body)
    monkeypatch.setattr(block, "_write", lambda target, where, wanted, *, token, request: written.append(wanted))
    target = ReviewTarget(installation_id=ACME, repo="acme/widgets", pr=12, head_sha="e417" * 10, base_ref="main")
    surface = {"lang": "tr", "own_key": own, "banner": block.Where(99, review=True, sha=sha)}
    handler._end_the_surface(target, surface, token="tok", unreact=lambda *a, **k: True)
    (wanted,) = written
    banner = summary.banner_of(wanted)
    _said(own, banner, floor=i18n.t("d.failed_title", "tr"))


@pytest.mark.parametrize("own", [True, False], ids=["own key", "no key"])
def test_the_failed_head_of_the_redrawn_comment_says_no_money_for_an_own_key_round(own, monkeypatch):
    """The redrawn comment's half of `_take_down`: the summary's own head comes back with the failure's line under it."""
    lines: list = []
    monkeypatch.setattr(handler, "rewrite_comment", lambda target, cid, transform, *, token: transform("body", "f518" * 10))
    monkeypatch.setattr(handler._page, "searching_down", lambda body, ending_line=None: lines.append(ending_line) or body)
    target = ReviewTarget(installation_id=ACME, repo="acme/widgets", pr=12, head_sha="e417" * 10, base_ref="main")
    surface = {"lang": "tr", "own_key": own, "banner": block.Where(99, review=False), "page_head": True}
    handler._end_the_surface(target, surface, token="tok", unreact=lambda *a, **k: True)
    _said(own, lines[0], floor=i18n.t("d.failed_title", "tr"))


# --- the pull request: a head that moved before its review started ------------------------------------------------------

def _moved(own: bool) -> str:
    """The row of a head that moved before its review started: one sentence for every account since its charged sibling,
    `d.moved_free`, left the tables (cleanup 8d of the own-key program)."""
    return i18n.t("d.moved_free_own_key", "tr")


def test_a_head_a_force_push_took_away_says_no_money_to_an_own_key_account(seeded, tmp_path, monkeypatch):
    """Own key only, for the cap note's reason: an account with none is held for its key before the clone that would meet
    the missing head."""
    own = True
    _account(seeded, key=own)
    labels: list = []
    engine = _h._runner(tmp_path, usage=_h._USAGE)

    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[:2] == ["git", "rev-parse"] and "abc123" in argv[-1]:
            return subprocess.CompletedProcess(argv, 1, "", "")
        return engine(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    _h._review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=run, own_key_for=_own,
               status=lambda *a, **k: labels.append(k["description"]))
    assert labels[-1] == _moved(own), labels
    _said(own, labels[-1], floor="yeni commit geldi")


@pytest.mark.parametrize("kind", sorted(KINDS) + ["key, no reader"])
def test_a_push_a_newer_one_stands_in_for_says_no_money_to_an_own_key_account(seeded, tmp_path, monkeypatch, kind):
    """`_superseded`, through `review`: a newer push waits and GitHub names another head, so this one ends before the clone."""
    key, reader = KINDS.get(kind, (True, False))
    own = key and reader
    _account(seeded, key=key)
    monkeypatch.setattr(handler, "newer_push", lambda conn, delivery_id, target: "d-newer")
    labels, order = [], []
    assert _h._review(seeded, tmp_path, monkeypatch=monkeypatch, moved_to="f" * 40, order=order,
                      own_key_for=(_own if key else _none) if reader else None,
                      status=lambda target, **k: labels.append(k["description"])) is None
    assert order == [] and _h._settled(seeded) == "moved", (order, _h._settled(seeded))
    assert labels == [_moved(own)], labels


# --- the pull request: a release that is not reviewed again ------------------------------------------------------------

@pytest.mark.parametrize("own", [True, False], ids=["own key", "no key"])
def test_the_release_page_says_no_money_to_an_own_key_account(seeded, tmp_path, monkeypatch, own):
    _release._installed(seeded)
    _release._diary(seeded)
    if own:
        _hold_a_key(seeded, ACME)
    watch = _release._Watch(monkeypatch)
    assert _release._round(seeded, tmp_path, monkeypatch, watch, own_key_for=_own if own else _none) == 4242
    _said(own, watch.page(), floor="### Daha önce incelendi")


@pytest.mark.parametrize("own", [True, False], ids=["own key", "no key"])
def test_a_release_whose_head_moved_says_no_money_to_an_own_key_account(seeded, tmp_path, monkeypatch, own):
    _release._installed(seeded)
    _release._diary(seeded)
    if own:
        _hold_a_key(seeded, ACME)
    watch = _release._Watch(monkeypatch)
    assert _release._round(seeded, tmp_path, monkeypatch, watch, moved_to="f" * 40,
                           own_key_for=_own if own else _none) is None
    assert watch.posted == [] and watch.statuses[-1]["description"] == _moved(own), watch.statuses
