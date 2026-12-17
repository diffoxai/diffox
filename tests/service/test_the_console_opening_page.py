"""WHAT IS LEFT HERE (2026-12-11): the tests of the decisions this page made that the console's API still reads. The pages
themselves left with the console this server drew, and the paragraphs below describe what they were tested over.

Konsol's opening page (`console_home`, `console._one`'s default tab; the design of 2026-11-14): four figures in one
card, the question box with its repository picker, diffox's notes, and the first day's state.

THE CONSOLE IS `test_console.py`'s: user 7 (`mert`), installation 42 of `acme`, which GitHub lists with `acme/web` and
`acme/api`. Every row a test reads is one it wrote, by its own ids, and the page is read in English (no language layer
is mounted), so a sentence asserted here is the source's own.

WHAT IS HELD: each figure counts what its name says and draws a dash WITH ITS REASON where nothing was measured — never
0 or 0% — the picker's order, the box's absence where the reader may ask about nothing, the notes' two sources, their
order, their cap and their one quiet line, and the first day. The frame around the page — the sidebar's rows, the diary's
tabs, the recent conversations, the cookie that opens the console on the account used last — is
`test_the_console_frame_after_the_opening_page.py`'s.
"""
from __future__ import annotations

import datetime as dt
import json

import pytest

pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.service import (console, kit, metrics)
from tests.service.priced import priced  # noqa: E402
from tests.service.test_console import _NOW, _install  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

IID = 42
WEB, API = "acme/web", "acme/api"


def _review(db, rid: str, *, repo: str = API, pr: int = 1, days_ago: float = 1, completed: bool = True,
            merged: bool = False) -> None:
    """One review row as the front door files it, and — `completed` — completed and priced as the worker does it
    (`priced`: `records.complete` then `records.settle_price`). `days_ago` moves it and its charge back."""
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
               "VALUES (%s, %s, %s, %s, %s, %s::jsonb)", (rid, IID, repo, pr, "sha-" + rid, json.dumps({"queued": True})))
    if completed:
        priced(db, rid, "0.04")
    db.execute("UPDATE reviews SET created_at = now() - make_interval(secs => %s), merged_at = %s WHERE review_id = %s",
               (days_ago * 86400, None if not merged else _NOW, rid))
    db.execute("UPDATE balance_events SET at = now() - make_interval(secs => %s) WHERE review_id = %s",
               (days_ago * 86400, rid))


# --- the address ---------------------------------------------------------------------------------------------------------


# --- the four figures ---------------------------------------------------------------------------------------------------


def test_pull_requests_reviewed_counts_pull_requests_and_not_pushes(db):
    """THE FIRST FIGURE IS DISTINCT PULL REQUESTS: three reviews of one pull request (three pushes) and one of another
    are two, where `metrics.totals` — a row per pushed commit — says four. A pull request of another repository with the
    same number is another pull request; one of another installation is not this account's."""
    _install(db, IID)
    for n in range(3):
        _review(db, f"r-a{n}", repo=API, pr=7, days_ago=1 + n)
    _review(db, "r-b", repo=API, pr=8)
    assert metrics.pull_requests_reviewed(db, installation_id=IID, days=30) == 2
    assert metrics.totals(db, installation_id=IID, days=30)["reviews"] == 4, "control: the rows are four"
    _review(db, "r-c", repo=WEB, pr=7)
    assert metrics.pull_requests_reviewed(db, installation_id=IID, days=30) == 3
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (43, 'other', 'allowed')")
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) VALUES "
               "('r-o', 43, 'other/x', 1, 's', '{}'::jsonb)")
    assert metrics.pull_requests_reviewed(db, installation_id=IID, days=30) == 3
    assert metrics.pull_requests_reviewed(db, days=30) == 4, "control: the fleet's count sees the other account's"


def test_the_window_before_is_its_own_window_and_shares_no_review_with_this_one(db):
    _install(db, IID)
    _review(db, "r-now", pr=1, days_ago=3)
    _review(db, "r-then-1", pr=2, days_ago=40)
    _review(db, "r-then-2", pr=3, days_ago=45)
    _review(db, "r-old", pr=4, days_ago=70)
    assert metrics.pull_requests_reviewed(db, installation_id=IID, days=30) == 1
    assert metrics.pull_requests_reviewed(db, installation_id=IID, days=30, before=30) == 2
    assert metrics.pull_requests_reviewed(db, installation_id=IID, days=7, before=7) == 0


# --- the question box ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("lang", ["tr", "de", "fr", "es", "it", "en"])
def test_the_scan_s_suggestion_is_a_command_in_every_language(lang):
    """A chip WRITES its sentence into the box, and the box starts a scan only for a sentence that is wholly a command
    (`scan_request`): in each language the console speaks, the chip's words are one."""
    from diffox.service import language, scan_request

    with language.speaking(lang):
        assert scan_request.asks_for_a_scan(language.tx("Scan the code")), language.tx("Scan the code")
        assert not scan_request.asks_for_a_scan(language.tx("What does this repository do?")), "control: a question is not"


# --- the notes ----------------------------------------------------------------------------------------------------------


# --- the first day ------------------------------------------------------------------------------------------------------


# --- the pieces, by themselves ------------------------------------------------------------------------------------------


def test_a_metric_s_figure_can_carry_a_pair_markup_or_a_word_and_its_label_leads_on():
    """THE THREE THINGS THE OPENING PAGE ASKS OF `kit.metric` beyond what the operator's Özet asked: `beside` on the
    figure's baseline, `sub_html` in place of `sub` (one sub-line, so both is a `ValueError`), and `word`. Its link is the
    kit's one model — the label is the link, stretched over the card — so a linked cell is still a `div` and may hold a
    pill or an (i)."""
    plain = kit.metric("Label", "12", "sub")
    assert plain.startswith('<div class="card metric">') and "m-link" not in plain and "m-beside" not in plain
    linked = kit.metric("Label", "12", "", href="/x?a=1&b=2", beside="3 / 4", sub_html="<b>+2</b> more")
    assert linked.startswith('<div class="card metric">'), "the card is no link: its label is"
    assert '<a class="m-link" href="/x?a=1&amp;b=2"><span class="m-label">Label</span>' in linked
    assert '<span class="m-beside">3 / 4</span>' in linked
    assert '<div class="m-fig m-pair">' in linked and '<div class="sub"><b>+2</b> more</div>' in linked
    assert '<span class="fig fig-word">Waiting</span>' in kit.metric("L", "Waiting", "s", word=True)
    assert '<span class="fig">12</span>' in plain, "control: a figure is a figure unless it is a word"
    with pytest.raises(ValueError):
        kit.metric("L", "1", "s", sub_html="<b>x</b>")


def test_the_picker_s_order_is_by_the_last_question_then_by_name():
    from diffox.service.diary_access import Repo

    repos = [Repo(n, name, "main") for n, name in enumerate(("acme/Zeta", "acme/alpha", "acme/beta", "acme/gamma"), 1)]
    t = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
    asked = {3: t, 1: t + dt.timedelta(hours=1), 99: t + dt.timedelta(hours=9)}        # 99: a repository not offered
    assert console._picker_order(repos, asked) == ["acme/Zeta", "acme/beta", "acme/alpha", "acme/gamma"]
    assert console._picker_order(repos, {}) == ["acme/alpha", "acme/beta", "acme/gamma", "acme/Zeta"], "by name, case set aside"


def test_the_window_before_is_on_record_only_when_the_account_was_here_for_all_of_it():
    now = dt.datetime(2026, 11, 14, 12, tzinfo=dt.timezone.utc)
    on = console._window_before_on_record
    assert on(now - dt.timedelta(days=60), now, 30) and on(now - dt.timedelta(days=400), now, 30)
    assert not on(now - dt.timedelta(days=59, hours=23), now, 30), "a day short of the whole window before"
    assert not on(now - dt.timedelta(days=60), now, 90) and on(now - dt.timedelta(days=14), now, 7)
    assert not on(None, now, 30) and not on("2026-01-01", now, 30), "a date nobody can read is not an old one"
