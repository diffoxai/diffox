"""The admin password door closes for a while after a run of wrong passwords, and the GitHub door stays open.

WHY IT EXISTS. The rule for limits: usage limits are generous and the customer may tighten them; the strict
ones are the fraud and attack doors. The password door was the one attack door with no limit at all — every guess was compared,
as fast as a client could send them, and nothing counted the misses.

WHY A DOOR-WIDE COUNT AND NOT ONE PER ADDRESS. Every request reaches this process through the proxy in front of it, so the peer
address is the proxy's for everybody: a per-address count would be one count anyway, under a name that promised more.

These tests need no database: a refusal is decided before any page is drawn, and the deployment here names no operator, so the
session door answers without a read.
"""
from __future__ import annotations

import base64
import datetime as dt
import threading
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from diffox.service import panel as panel_mod
from diffox.service.settings import Settings

PASSWORD = "the-operator-password"
N = panel_mod.PASSWORD_MISSES_BEFORE_CLOSE
SHUT = panel_mod.PASSWORD_DOOR_CLOSED_S


class _Clock:
    """A clock the test moves by hand — or, with `step` set, one that moves `step` seconds every time it is read."""

    def __init__(self) -> None:
        self.now = dt.datetime(2026, 10, 23, 12, 0, tzinfo=dt.timezone.utc)
        self.step = 0.0

    def __call__(self) -> dt.datetime:
        read = self.now
        self.now += dt.timedelta(seconds=self.step)
        return read

    def advance(self, seconds: float) -> None:
        self.now += dt.timedelta(seconds=seconds)


def _brake(clock: _Clock) -> "panel_mod._PasswordBrake":
    """The brake a panel mounted with `clock` would use."""
    return panel_mod._brake_for(clock)


def _client(clock: _Clock, opened: "list | None" = None) -> TestClient:
    """The panel alone, on an app whose database opener records that it was reached and then fails: a refusal must be decided
    before any database is opened, and a request that reaches the opener got past the door."""
    settings = Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1", admin_token=PASSWORD)

    def _opener():
        if opened is not None:
            opened.append(True)
        raise RuntimeError("no database in this test")

    app = FastAPI()
    panel_mod.mount_panel(app, settings, connect=_opener, now=clock)
    return TestClient(app, base_url="https://testserver", raise_server_exceptions=False)


def _basic(password: str) -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"op:{password}".encode("utf-8")).decode()}


def _close(brake: "panel_mod._PasswordBrake") -> None:
    for i in range(N):
        brake.judge(f"guess-{i}", PASSWORD)


def test_the_door_closes_on_the_last_allowed_miss_and_says_how_long():
    brake = _brake(_Clock())
    for i in range(N - 1):
        assert brake.judge(f"guess-{i}", PASSWORD) == (panel_mod.WRONG, None)
        assert brake.closed_for() is None
    assert brake.judge("the-last-guess", PASSWORD) == (panel_mod.CLOSING, SHUT)
    assert brake.closed_for() == SHUT
    assert brake.judge(PASSWORD, PASSWORD) == (panel_mod.CLOSED, SHUT), "closed even for the right password"


def test_misses_older_than_the_window_are_forgotten():
    clock = _Clock()
    brake = _brake(clock)
    for i in range(N - 1):
        brake.judge(f"guess-{i}", PASSWORD)
    clock.advance(panel_mod.PASSWORD_MISS_WINDOW_S + 1)
    assert brake.judge("a-later-guess", PASSWORD).word == panel_mod.WRONG
    assert brake.closed_for() is None


def test_the_right_password_forgets_the_misses():
    brake = _brake(_Clock())
    for i in range(N - 1):
        brake.judge(f"guess-{i}", PASSWORD)
    assert brake.judge(PASSWORD, PASSWORD) == (panel_mod.RIGHT, None)
    assert brake.judge("one-more-guess", PASSWORD).word == panel_mod.WRONG, "the count started again at the right password"


def test_the_same_wrong_password_counts_once():
    """A browser resends the credential it holds with every request, so a stale password in the operator's own browser must
    not close the door in a few page loads. A guesser sends a new one each time and still closes it."""
    brake = _brake(_Clock())
    for _ in range(3 * N):
        assert brake.judge("the-old-password", PASSWORD).word == panel_mod.WRONG
    assert brake.closed_for() is None
    for i in range(N - 2):
        assert brake.judge(f"guess-{i}", PASSWORD).word == panel_mod.WRONG
    assert brake.judge("the-last-guess", PASSWORD).word == panel_mod.CLOSING, "POSITIVE CONTROL: distinct guesses close it"


def test_the_door_opens_again_when_the_time_is_up():
    clock = _Clock()
    brake = _brake(clock)
    _close(brake)
    clock.advance(SHUT - 1)
    assert brake.closed_for() == 1
    clock.advance(1)
    assert brake.closed_for() is None
    assert brake.judge(PASSWORD, PASSWORD).word == panel_mod.RIGHT


def test_a_password_outside_ascii_is_compared_and_counted():
    """`compare_digest` refuses a `str` holding a non-ASCII character, so such a guess was a 500 the brake never
    counted. Compared as UTF-8 bytes it is a miss like any other — and such a password can be the right one."""
    brake = _brake(_Clock())
    for i in range(N - 1):
        assert brake.judge(f"şifre-{i}", PASSWORD).word == panel_mod.WRONG
    assert brake.judge("şifre-son", PASSWORD).word == panel_mod.CLOSING
    assert _brake(_Clock()).judge("çok-gizli-şifre", "çok-gizli-şifre").word == panel_mod.RIGHT


def test_a_guess_outside_ascii_is_asked_again_and_is_not_a_server_error():
    assert _client(_Clock()).get("/admin", headers=_basic("şifre"), follow_redirects=False).status_code == 401


def test_a_closed_door_compares_nothing(monkeypatch):
    """Not even the right password is compared while the door is shut (the 429 alone could not tell)."""
    calls = []
    real = panel_mod._authenticate
    monkeypatch.setattr(panel_mod, "_authenticate", lambda presented, token: calls.append(presented) or real(presented, token))
    brake = _brake(_Clock())
    _close(brake)
    assert len(calls) == N, "POSITIVE CONTROL: every miss before the door closed was compared"
    calls.clear()
    assert brake.judge(PASSWORD, PASSWORD).word == panel_mod.CLOSED
    assert brake.judge("another-guess", PASSWORD).word == panel_mod.CLOSED
    assert calls == []


def test_a_burst_of_concurrent_guesses_is_counted_to_the_allowance_and_no_further(monkeypatch):
    """The check, the comparison and the count are one step. Every comparison here is slow and every thread starts
    together, so a brake that checked the door outside its lock would let the whole burst through before the count closed it."""
    real = panel_mod._authenticate

    def _slow(presented, token):
        time.sleep(0.005)
        return real(presented, token)

    monkeypatch.setattr(panel_mod, "_authenticate", _slow)
    brake = _brake(_Clock())
    threads, start, words = 4 * N, threading.Barrier(4 * N), []

    def _guess(i):
        start.wait()
        words.append(brake.judge(f"burst-{i}", PASSWORD).word)

    workers = [threading.Thread(target=_guess, args=(i,)) for i in range(threads)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    assert words.count(panel_mod.WRONG) == N - 1
    assert words.count(panel_mod.CLOSING) == 1
    assert words.count(panel_mod.CLOSED) == threads - N


def test_the_door_runs_on_elapsed_time_not_the_wall_clock():
    """A wall clock stepped back would hold the door shut far past its time, and stepped forward would open it early.
    A panel mounted without a clock gets `time.monotonic`; one mounted by a test reads the test's clock."""
    assert panel_mod._brake_for(None)._clock is time.monotonic
    clock = _Clock()
    assert _brake(clock)._clock() == clock().timestamp()


def test_after_the_allowance_even_the_right_password_waits_and_is_not_compared(capsys):
    clock = _Clock()
    c = _client(clock)
    for i in range(N - 1):
        r = c.get("/admin", headers=_basic(f"guess-{i}"), follow_redirects=False)
        assert r.status_code == 401, (i, r.status_code)
    r = c.get("/admin", headers=_basic("the-guess-that-closes-it"), follow_redirects=False)
    assert r.status_code == 429, "the miss that closes the door is told to wait, not asked again"
    r = c.get("/admin", headers=_basic(PASSWORD), follow_redirects=False)
    assert r.status_code == 429
    assert r.headers.get("Retry-After") == str(SHUT)
    assert r.text == "" and "WWW-Authenticate" not in r.headers
    journal = capsys.readouterr().err
    assert journal.count("password door is closed") == 1, journal
    assert PASSWORD not in journal and "guess-" not in journal, "the journal names no password, right or wrong"


def test_a_closed_door_is_answered_from_the_judgement_itself():
    """The wait comes back with the verdict, from the same locked step. From here on every read of the clock moves it
    a whole closed period on, so a SECOND read after the judgement would find the door open and answer with the password prompt."""
    clock = _Clock()
    c = _client(clock)
    for i in range(N):
        c.get("/admin", headers=_basic(f"guess-{i}"), follow_redirects=False)
    clock.step = SHUT
    r = c.get("/admin", headers=_basic(PASSWORD), follow_redirects=False)
    assert r.status_code == 429 and r.headers.get("Retry-After") == str(SHUT), (r.status_code, r.headers)


def test_a_request_with_no_password_is_not_counted():
    """The session door's visitors bring no `Authorization` header, and none of them is a miss: after a hundred, the allowance
    is still whole — the first N-1 guesses are asked again and the Nth closes the door. Counting them even ONCE would close it a
    guess early, which is why the allowance and not merely 'still open' is what is read here."""
    clock = _Clock()
    c = _client(clock)
    for _ in range(100):
        assert c.get("/admin", follow_redirects=False).status_code == 401
    for i in range(N - 1):
        assert c.get("/admin", headers=_basic(f"guess-{i}"), follow_redirects=False).status_code == 401, i
    r = c.get("/admin", headers=_basic("the-guess-that-closes-it"), follow_redirects=False)
    assert r.status_code == 429, "POSITIVE CONTROL: the Nth guess does close it"


def test_the_door_reopens_for_the_right_password_when_the_time_is_up():
    """When the time is up the right password gets past the door: the request reaches the page's database opener, which only a
    request the door let in can reach ('not 401 or 429' alone would also pass a 500 from anywhere)."""
    clock, opened = _Clock(), []
    c = _client(clock, opened)
    for i in range(N):
        c.get("/admin", headers=_basic(f"guess-{i}"), follow_redirects=False)
    assert opened == [], "POSITIVE CONTROL: no refused request reached the opener"
    clock.advance(SHUT)
    c.get("/admin", headers=_basic(PASSWORD), follow_redirects=False)
    assert opened, "the right password got past the door and the page went to read the database"
