"""A review carries its installation's sensitivity to the engine — except to an arm with no publish rule, where the
engine would refuse it. (A bench arm, whose run had to stay the measured arm, was the other exception until the bench
arms were deleted on 2026-11-23.) The floor's channel is gone: a
`publish_floor` the column still holds reaches no engine. And the setting is read before the engine is paid for, and
never failed open.

`test_handler`'s fixtures, because the proof that a setting reaches the engine is the environment the engine was
started with. On the look's two arms: the board arm and `sonnet-5.5`, one with a publish rule and one without, stood
here until the lens arms were deleted on 2026-11-24.
"""
from __future__ import annotations

import pytest

from diffox import naming

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from tests.service import test_handler as th  # noqa: E402 - after the importorskip

seeded = th.seeded
VAR = naming.name("SENSITIVITY")


def _installation(conn, *, sensitivity=None, floor=None) -> None:
    conn.execute("INSERT INTO installations (installation_id, account_login, status, sensitivity, publish_floor)"
                 " VALUES (7, 'acme', 'allowed', %s, %s) ON CONFLICT (installation_id)"
                 " DO UPDATE SET sensitivity = EXCLUDED.sensitivity, publish_floor = EXCLUDED.publish_floor",
                 (sensitivity, floor))


def _env_of_the_review(conn, work, monkeypatch, *, arm) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    envs = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        envs.append(env)
        return th._runner(work, usage=th._USAGE)(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    th._review(conn, work, monkeypatch=monkeypatch, usage=th._USAGE, posted=lambda *a, **k: 1,
               run_override=_run, status=lambda *a, **k: None,
               settings=th._Settings(arm_repos=(("acme/widgets", arm),)))
    engine = [e for e in envs if e and "GOOGLE_API_KEY" in e]
    assert engine, "POSITIVE CONTROL: the engine ran with the service's environment"
    return engine[0]


def test_an_installation_at_high_exports_nothing(seeded, tmp_path, monkeypatch):
    _installation(seeded, sensitivity=None)
    assert VAR not in _env_of_the_review(seeded, tmp_path, monkeypatch, arm="look-ultra")


def test_an_arm_with_no_publish_rule_carries_no_tier(seeded, tmp_path, monkeypatch):
    _installation(seeded, sensitivity="low")
    assert VAR not in _env_of_the_review(seeded, tmp_path, monkeypatch, arm="look")


def test_the_retired_floor_reaches_no_engine(seeded, tmp_path, monkeypatch):
    _installation(seeded, floor="blocking")
    assert naming.name("PUBLISH_FLOOR") not in _env_of_the_review(seeded, tmp_path, monkeypatch, arm="look-ultra")


def test_an_unreadable_setting_stops_the_attempt_before_the_engine(seeded, tmp_path, monkeypatch):
    """Never failed open: the read raises, and the engine is never started."""
    from diffox.service import preferences

    def broken(conn, installation_id, repo, **kwargs):
        raise psycopg.errors.UndefinedColumn("column \"sensitivity\" does not exist")

    monkeypatch.setattr(preferences, "resolve", broken)
    started = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        started.append(list(cmd))
        return th._runner(tmp_path, usage=th._USAGE)(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    with pytest.raises(psycopg.errors.UndefinedColumn):
        th._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=th._USAGE, posted=lambda *a, **k: 1,
                   run_override=_run, status=lambda *a, **k: None)
    assert not any("review" in cmd[:2] for cmd in started), "the engine was paid for anyway"
