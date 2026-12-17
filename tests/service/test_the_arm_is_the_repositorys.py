"""The arm is the repository's: a review of a repository `Settings.arm_repos` names carries
that arm and the Anthropic key to the engine, and a review of any other repository carries
neither. The backup Anthropic key (`llm/envfile.ANTHROPIC_KEYS`) rides with the first, under
its gate: where the first goes it goes, when there is one, and nowhere else.

The fixtures are `test_handler`'s — installation 7, `acme/widgets` pull request 12 — and the proof is the
environment the engine was started with.

THE ARM A REPOSITORY IS MAPPED TO is diffox ultra's (`ARM`), and the arms with no Claude seat
or a book of their own are this file's (`PROBES`): `sonnet-5.5` and `luna` stood here until
the lens arms were deleted on 2026-11-24.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from diffox import arms, naming, pricing

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from tests.service import test_handler as th  # noqa: E402 - after the importorskip
from diffox.service.records import _ReviewKey, review_id_for_delivery  # noqa: E402

#: `seeded` is `test_handler`'s fixture, resolved through the package conftest.
seeded = th.seeded
VAR = naming.name("ARM")
#: ON THE OPERATOR'S KEYS, which no review runs on since every account brings its own (cleanup 8a of the own-key program): the
#: arm's road to the engine is the same either way, and the operator's pair, its backup and the arm's book are what 8d deletes.
#: What a review on its account's own key hands the engine is `test_a_review_runs_on_its_installations_own_key`.
pytestmark = pytest.mark.usefixtures("operator_key")

KEY = "sk-ant-not-a-real-key"
BACKUP = "sk-ant-not-a-real-backup"
#: The arm a repository is mapped to: diffox ultra's, whose seats are Anthropic's.
ARM = arms.ULTRA_DEFAULT
#: Arms registered for every test of this file (`_probe_arms`): one with every seat on the gateway, and one with the look's
#: recipe that the book test gives a book of its own.
GATEWAY_ARM, BOOKED_ARM = "probe-every-seat-on-the-gateway", "probe-with-a-book-of-its-own"
PROBES = {GATEWAY_ARM: {"finder_model": "openai/gpt-5.6-luna", "verify_model": "openai/gpt-5.6-luna",
                        "mechanical_model": "openai/gpt-5.6-luna"},
          BOOKED_ARM: dict(arms.ARMS[arms.DEFAULT])}


@pytest.fixture(autouse=True)
def _probe_arms(monkeypatch):
    for name, overrides in PROBES.items():
        monkeypatch.setitem(arms.ARMS, name, overrides)


def _env_of_the_review(conn, work, monkeypatch, *, arm_repos, backup=BACKUP) -> dict:
    envs = []

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        envs.append(env)
        return th._runner(work, usage=th._USAGE)(cmd, cwd=cwd, env=env, stdin=stdin,
                                                 timeout=timeout)

    th._review(conn, work, monkeypatch=monkeypatch, usage=th._USAGE,
               settings=th._Settings(arm_repos=arm_repos), anthropic_api_key=KEY,
               anthropic_backup_key=backup,
               posted=lambda *a, **k: 1, run_override=_run, status=lambda *a, **k: None)
    engine = [e for e in envs if e and "GOOGLE_API_KEY" in e]
    assert engine, "POSITIVE CONTROL: the engine ran with the service's environment"
    return engine[0]


def test_a_repository_on_an_arm_carries_the_arm_and_the_key(seeded, tmp_path, monkeypatch):
    env = _env_of_the_review(seeded, tmp_path, monkeypatch,
                             arm_repos=(("acme/widgets", ARM),))
    assert env[VAR] == ARM
    assert env["ANTHROPIC_API_KEY"] == KEY
    assert env["ANTHROPIC_API_KEY2"] == BACKUP, "the backup rides with the key it backs up"


def test_a_review_handed_no_backup_carries_none(seeded, tmp_path, monkeypatch):
    """A box with no backup is the shipped box: the engine's environment is what it was before
    there was one. The first key is there, so the absence is the backup's own."""
    env = _env_of_the_review(seeded, tmp_path, monkeypatch,
                             arm_repos=(("acme/widgets", ARM),), backup=None)
    assert env["ANTHROPIC_API_KEY"] == KEY, "POSITIVE CONTROL: the first key went"
    assert "ANTHROPIC_API_KEY2" not in env


def test_a_repository_off_the_list_carries_no_arm_and_the_key_config_spends(seeded, tmp_path, monkeypatch):
    """A repository nobody mapped, on a box with no default arm, runs no arm: `Config()`, the look since 2026-11-24,
    whose seats are Anthropic's — so it carries no arm and does carry the key, with its backup. (Until that day `Config()`
    was on the gateway and this review carried neither; a review that cannot spend the key is `GATEWAY_ARM`'s, below.)"""
    env = _env_of_the_review(seeded, tmp_path, monkeypatch,
                             arm_repos=(("acme/other", ARM),))
    assert VAR not in env
    assert env["ANTHROPIC_API_KEY"] == KEY
    assert env["ANTHROPIC_API_KEY2"] == BACKUP, "the backup rides with the key it backs up"


def test_an_arm_with_no_claude_seat_carries_the_arm_and_not_the_key(seeded, tmp_path, monkeypatch):
    """An arm is not a reason to carry the key; a seat that spends it is. `GATEWAY_ARM` is on the
    gateway, so its review gets its arm and no Anthropic credential, first or backup."""
    env = _env_of_the_review(seeded, tmp_path, monkeypatch, arm_repos=(("acme/widgets", GATEWAY_ARM),))
    assert env[VAR] == GATEWAY_ARM
    assert "ANTHROPIC_API_KEY" not in env
    assert "ANTHROPIC_API_KEY2" not in env


# --- the book the review is tagged by (`pricing.book_for_arm`) ----------------------------

def _priced(conn):
    """The row `th._review` files for acme/widgets pull request 12 at its stub head, settled."""
    rid = review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))
    dollars, charged, version = conn.execute(
        "SELECT dollars, charged_usd, price_version FROM reviews WHERE review_id = %s",
        (rid,)).fetchone()
    return Decimal(str(dollars)), Decimal(str(charged)), version


#: An arm's own book, for the mechanism: the test gives an arm a book of its own, so the tag the row carries says which book
#: the review ran under. (Its floor and slope differed from the shipped book's, so the two charges disagreed, until nothing
#: was charged: cleanup 8d of the own-key program.)
_OWN = pricing.PriceBook(mode="armtest", version="t1")


def test_a_review_on_an_arm_with_a_book_of_its_own_is_tagged_by_it(seeded, tmp_path, monkeypatch):
    monkeypatch.setitem(pricing.BOOKS, "armtest", _OWN)
    monkeypatch.setitem(pricing.ARM_BOOKS, BOOKED_ARM, "armtest")
    _env_of_the_review(seeded, tmp_path, monkeypatch, arm_repos=(("acme/widgets", BOOKED_ARM),))
    dollars, charged, version = _priced(seeded)
    assert version == _OWN.tag and charged == 0 and dollars > 0, (version, charged, dollars)
    assert version != pricing.book_for_arm(None).tag, "POSITIVE CONTROL: the arm's tag is not the default's"


@pytest.mark.parametrize("arm_repos, book", [((), pricing.book_for_arm(arms.DEFAULT)),
                                              ((("acme/widgets", GATEWAY_ARM),), pricing.NORMAL)],
                         ids=["no arm", "an arm with no book"])
def test_a_review_on_no_arm_or_on_an_arm_with_no_book_is_tagged_by_the_default_or_the_normal_book(
        seeded, tmp_path, monkeypatch, arm_repos, book):
    """No arm is `Config()` untouched, the look since 2026-11-24, tagged by the default arm's book since 2026-11-25
    (`pricing.book_for_arm(None)`; the shipped `NORMAL` until then). An arm with no book of its own: the shipped book."""
    _env_of_the_review(seeded, tmp_path, monkeypatch, arm_repos=arm_repos)
    dollars, charged, version = _priced(seeded)
    assert version == book.tag and charged == 0 and dollars > 0, (version, charged, dollars)
