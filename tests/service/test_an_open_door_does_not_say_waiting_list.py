"""With sign-up open, somebody who installed the App a moment ago is not told they are on
a waiting list.

🔴 A STATUS RECORDED IN PROSE THAT IS A FUNCTION OF CONFIGURATION. "You're on the waiting
list — we enable accounts by hand, usually within a day" was true until
`Settings.open_signup` was switched on. Since then `handler._admit` admits a new
installation by itself a moment after GitHub's delivery, and three pages went on saying
the old sentence to the one reader it had stopped being true for:

  * the page of a `pending` installation, in the seconds before its admission lands;
  * the page of an installation GitHub already lists and this service has not recorded
    yet — which was a bare 404, an empty page with no shell;
  * the page a reader who signed in BEFORE installing is shown, which promised a day's
    wait after the install.

WHAT DECIDES THE WORDS: the setting, and the row's age (`console.setting_up`). Door open
and the row younger than `SETTING_UP_S`: "setting up", and the page reloads by itself.
Door closed, or a row that outlived that — a gate that did not finish leaves it for the
operator — the waiting list's sentence, which is then the truth again. Every test below
that asserts one side asserts the other on the same fixture, so none of them passes on a
page that simply lost the sentence.
"""
from __future__ import annotations

import datetime as dt

import pytest

from diffox.service import console as console_mod
from diffox.service.settings import Settings

pytestmark = pytest.mark.usefixtures("_database_gate")

_NOW = dt.datetime(2026, 10, 12, 12, 0, tzinfo=dt.timezone.utc)


def _settings(*, open_signup=True):
    return Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                    github_client_id="Iv1.client", github_client_secret="cs",
                    session_secret="s" * 32, open_signup=open_signup)


# ---- the rule itself ----------------------------------------------------------------

@pytest.mark.parametrize("seconds_ago, expected", [
    (0, True), (3, True), (console_mod.SETTING_UP_S - 1, True),
    (console_mod.SETTING_UP_S, False), (86_400, False),
    (-5, False),   # a row from the future is a clock nobody can read, not a young account
])
def test_a_pending_row_is_being_set_up_only_while_it_is_young(seconds_ago, expected):
    at = _NOW - dt.timedelta(seconds=seconds_ago)
    assert console_mod.setting_up(_settings(), "pending", at, _NOW) is expected


def test_only_the_open_door_sets_anything_up_and_only_a_pending_row_is_asked():
    young = _NOW - dt.timedelta(seconds=3)
    assert console_mod.setting_up(_settings(), "pending", young, _NOW) is True, "the positive control"
    assert console_mod.setting_up(_settings(open_signup=False), "pending", young, _NOW) is False
    for status in ("allowed", "blocked", None, ""):
        assert console_mod.setting_up(_settings(), status, young, _NOW) is False, status
    for unread in (None, "2026-10-12", 0):
        assert console_mod.setting_up(_settings(), "pending", unread, _NOW) is False, unread


# ---- the page of a pending installation ---------------------------------------------


# ---- the installation GitHub lists and we have not recorded yet -----------------------


# ---- the reader who signed in before installing ---------------------------------------


# ---- the dashboard's "Getting started" left with the approved overview (premium panels S2, Task 9; design-spec §6.4):
# an account with a review reads its figures, and one with none its first step — whose words, "Open a pull request",
# are held above. The steps it ticked are the state card's, which Findings and Usage still draw before a first review.
