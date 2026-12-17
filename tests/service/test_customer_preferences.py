"""Persisted choices exercised against the real handler, reaction rows and console auth."""
from __future__ import annotations


import pytest

from diffox import arms, pricing
from diffox.service import preferences, products, records
from tests.service import analytics_seeds as ca
from tests.service import test_handler as th
from tests.service import test_the_default_product_is_the_installations as product_test
from tests.service import test_status_follows_the_account as status_test

pytestmark = pytest.mark.usefixtures("_database_gate")
seeded = th.seeded


def test_repo_overrides_follow_a_reinstall_and_the_agents_columns_stay_behind(db):
    """A reinstall of the same account carries its repository overrides. The agents' two columns left the carry with the
    dial on 2026-11-06: a row that still holds them (written before) hands neither to the new installation."""
    status_test._install(db, 701, login="acme", account_id=33)
    records.set_status(db, 701, "allowed")
    db.execute("UPDATE installations SET agent_preferences = '{\"Security\": \"on\"}'::jsonb, "
               "quiet_agents = '[{\"agent\": \"Convention\", \"by\": \"customer\"}]'::jsonb "
               "WHERE installation_id = 701")
    preferences.set_repository(db, 701, "acme/widgets", {"mode": "manual", "product": "ultra"})
    status_test._install(db, 702, login="acme", account_id=33)
    assert preferences.resolve(db, 702, "acme/widgets").per_pr_cap == 0
    assert preferences.resolve(db, 702, "acme/widgets").product == "ultra"
    assert db.execute("SELECT agent_preferences IS NOT NULL, quiet_agents IS NOT NULL FROM installations "
                      "WHERE installation_id = 701").fetchone() == (True, True), "control: the old row held both"
    assert db.execute("SELECT agent_preferences IS NULL, quiet_agents IS NULL FROM installations "
                      "WHERE installation_id = 702").fetchone() == (True, True)


def test_a_reinstall_carries_no_choice_as_sql_null_never_as_a_json_null(db):
    """An account that never chose repository settings holds SQL NULL there. The carry must leave the new row at SQL
    NULL — `json.dumps(None)` is the text `null`, stored as a JSON null, a value where nothing was chosen. The control: a
    carried choice still arrives as the object it was."""
    status_test._install(db, 711, login="acme", account_id=34)
    records.set_status(db, 711, "allowed")
    status_test._install(db, 712, login="acme", account_id=34)
    carried = db.execute("SELECT repository_settings IS NULL, jsonb_typeof(repository_settings) "
                         "FROM installations WHERE installation_id = 712").fetchone()
    assert carried == (True, None), carried
    assert db.execute("SELECT repository_settings IS NULL FROM installations WHERE installation_id = 711"
                      ).fetchone() == (True,), "control: the source row held SQL NULL"
    status_test._install(db, 721, login="globex", account_id=35)
    records.set_status(db, 721, "allowed")
    preferences.set_repository(db, 721, "globex/api", {"mode": "manual", "product": "inherit"})
    status_test._install(db, 722, login="globex", account_id=35)
    assert db.execute("SELECT jsonb_typeof(repository_settings) FROM installations "
                      "WHERE installation_id = 722").fetchone() == ("object",)


def test_inheritance_tracks_account_changes_and_overrides_are_repo_scoped(db):
    ca._seed(db)
    records.update_installation_settings(db, 42, default_product="ultra", pr_review_cap="0")
    preferences.set_repository(db, 42, "ACME/API", {"mode": "automatic", "product": "diffox"})
    api = preferences.resolve(db, 42, "Acme/Api")
    web = preferences.resolve(db, 42, "acme/web")
    assert (api.product, api.per_pr_cap) == (None, records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS)
    assert (web.product, web.per_pr_cap) == ("ultra", 0)
    preferences.set_repository(db, 42, "acme/api", {k: "inherit" for k in ("mode", "product")})
    assert preferences.resolve(db, 42, "acme/api") == web


def test_repo_product_reaches_the_engine_and_billing(seeded, tmp_path, monkeypatch):
    product_test._product(seeded, None)
    preferences.set_repository(seeded, 7, "acme/widgets", {"mode": "automatic", "product": "ultra"})
    env, report = product_test._reviewed(seeded, tmp_path, monkeypatch, ultra_selectable=True)
    # THE EDITION'S ARM AND BOOK, read and not typed: ultra-lean's since 2026-10-23, when it stopped running `ultra`.
    assert env[product_test.ARM] == products.ARM_OF[products.ULTRA]
    assert product_test._price_version(seeded) == pricing.book_for_arm(products.ARM_OF[products.ULTRA]).tag
    assert report["product"] == "diffox ultra"


def test_manual_repo_blocks_automatic_review_before_the_engine(seeded, tmp_path, monkeypatch):
    product_test._product(seeded, None)
    preferences.set_repository(seeded, 7, "acme/widgets", {"mode": "manual", "product": "inherit"})
    def forbid(*args, **kwargs):
        raise AssertionError("a manual repository bought an automatic review")
    th._review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=forbid, status=lambda *a, **k: None)
    assert seeded.execute("SELECT funnel->>'settled' FROM reviews WHERE installation_id = 7 AND repo = 'acme/widgets'").fetchone() == ("paused",)


def _changed_during_the_wait(monkeypatch, conn, choices):
    """`records.hold_review` as the worker meets it when another delivery holds the row: it returns after a wait,
    and what the customer saved meanwhile is committed by then. Written on the review's own connection right after
    the real hold, which is the first moment a statement of this review can see it."""
    real = records.hold_review
    seen = []

    def hold(conn_, review_id):
        real(conn_, review_id)
        assert preferences.set_repository(conn, 7, "acme/widgets", choices), "the installation row is missing"
        seen.append(review_id)

    monkeypatch.setattr(records, "hold_review", hold)
    return seen


def test_settings_changed_while_the_review_waits_are_the_ones_it_uses(seeded, tmp_path, monkeypatch):
    """The hold can wait the whole of another delivery's review. A repository switched to Manual meanwhile must not
    be charged an automatic review on what the settings said before the wait: the ceiling is read after it."""
    product_test._product(seeded, None)
    seen = _changed_during_the_wait(monkeypatch, seeded, {"mode": "manual", "product": "inherit"})

    def forbid(*args, **kwargs):
        raise AssertionError("an automatic review ran on the ceiling read before the wait")
    th._review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=forbid, status=lambda *a, **k: None)
    assert seen, "control: the review reached the hold"
    assert seeded.execute("SELECT funnel->>'settled' FROM reviews WHERE installation_id = 7 AND repo = 'acme/widgets'"
                          ).fetchone() == ("paused",)


def test_renamed_repository_keeps_manual_mode_and_old_name_reuse_does_not(db):
    ca._seed(db)
    own = {"mode": "manual", "product": "ultra"}
    preferences.set_repository(db, 42, "acme/before", own, repository_id=191)
    renamed = preferences.resolve(db, 42, "acme/after", repository_id=191)
    assert (renamed.per_pr_cap, renamed.product) == (0, "ultra")
    replacement = preferences.resolve(db, 42, "acme/before", repository_id=192)
    assert replacement.per_pr_cap == records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS
    assert replacement.product is None
    preferences.set_repository(db, 42, "acme/after", own, repository_id=191)
    assert set(preferences.repository_settings(db, 42)) == {"acme/after"}


def test_signed_delivery_id_preserves_renamed_manual_policy_in_handler(seeded, tmp_path, monkeypatch):
    import json
    product_test._product(seeded, None)
    preferences.set_repository(seeded, 7, "acme/before", {"mode": "manual", "product": "inherit"},
                               repository_id=191)
    body = json.loads(th._Delivery("pull_request").body)
    body["repository"]["id"] = 191
    def forbid(*args, **kwargs):
        raise AssertionError("renaming a manual repository started the engine")
    th._review(seeded, tmp_path, monkeypatch=monkeypatch, body=json.dumps(body).encode(), run_override=forbid,
               status=lambda *a, **k: None)
    assert seeded.execute("SELECT funnel->>'settled', repository_id FROM reviews WHERE installation_id = 7 "
                          "AND head_sha = 'abc123'").fetchone() == ("paused", 191)
    assert preferences.repository_names(seeded, 7) == {191: "acme/widgets"}


def test_saving_a_new_repository_at_an_old_name_cannot_erase_the_original_policy(db):
    ca._seed(db)
    preferences.set_repository(db, 42, "acme/before", {"mode": "manual", "product": "ultra"},
                               repository_id=191)
    preferences.set_repository(db, 42, "acme/before", {"mode": "automatic", "product": "diffox"},
                               repository_id=192)
    assert preferences.resolve(db, 42, "acme/renamed", repository_id=191).per_pr_cap == 0
    assert preferences.resolve(db, 42, "acme/before", repository_id=192).per_pr_cap > 0


#: THE ARM DIFFOX ULTRA RUNS ON (`products.ARM_OF`), what "a box whose default is ultra" names: the `ultra` arm, which these
#: tests named until it was deleted on 2026-11-23, had not been the edition since 2026-10-23.
_ULTRA_ARM = products.ARM_OF[products.ULTRA]


@pytest.mark.parametrize("repo_product,expected_mode", [("diffox", "normal"), ("inherit", "ultra")])
def test_explicit_diffox_runs_and_charges_normal_with_an_ultra_box_default(
        seeded, tmp_path, monkeypatch, repo_product, expected_mode):
    product_test._product(seeded, None)
    preferences.set_repository(seeded, 7, "acme/widgets", {"mode": "automatic", "product": repo_product})
    envs = []
    def run(cmd, *, cwd, env, stdin=None, timeout=None):
        if env and "GOOGLE_API_KEY" in env:
            envs.append(env)
        return th._runner(tmp_path, usage=th._USAGE)(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
    th._review(seeded, tmp_path, monkeypatch=monkeypatch, usage=th._USAGE, run_override=run,
               settings=th._Settings(default_arm=_ULTRA_ARM, ultra_selectable=True),
               anthropic_api_key=product_test.KEY, status=lambda *a, **k: None)
    assert envs
    ran = envs[0].get(product_test.ARM)
    # AN EXPLICIT DIFFOX ON AN ULTRA BOX RUNS DIFFOX'S OWN ARM, lite, since 2026-10-23 — the shipped seats it ran before are
    # on the gateway — and is charged by the book of the arm that ran, lite's own of the normal mode.
    assert ran == (products.DIFFOX_ARM if repo_product == "diffox" else _ULTRA_ARM)
    assert pricing.book_for_arm(ran).mode == expected_mode
    assert product_test._price_version(seeded) == pricing.book_for_arm(ran).tag


def test_explicit_diffox_keeps_operator_and_command_precedence(db, monkeypatch):
    """The mapped arm and the normal-priced box default are this test's own (the look's recipe under names of their own,
    priced as diffox), so each answer is told apart from diffox's arm and from ultra's: `sonnet-5.5` and the board arm stood
    there until the lens arms were deleted on 2026-11-24."""
    mapped_arm, normal_default = "look-mapped-by-the-operator", "look-as-another-normal-default"
    for name in (mapped_arm, normal_default):
        monkeypatch.setitem(arms.ARMS, name, dict(arms.ARMS[arms.DEFAULT]))
    assert pricing.book_for_arm(normal_default).mode == pricing.NORMAL.mode, "the fixture: a normal-priced default"
    ca._seed(db)
    preferences.set_repository(db, 42, "acme/new", {"mode": "automatic", "product": "diffox"})
    resolved = preferences.resolve(db, 42, "acme/new")
    settings = ca._settings(default_arm=_ULTRA_ARM, ultra_selectable=True)
    # DIFFOX'S OWN ARM where the box's default is another product's — never the shipped seats, on the gateway (2026-10-23).
    assert preferences.choose(resolved, settings, "acme/new").arm == products.DIFFOX_ARM
    assert preferences.choose(resolved, settings, "acme/new", command="ultra").arm == settings.ultra_arm
    mapped = ca._settings(default_arm=_ULTRA_ARM, ultra_selectable=True, arm_repos=(("acme/new", mapped_arm),))
    assert preferences.choose(resolved, mapped, "acme/new").arm == mapped_arm
    normal = ca._settings(default_arm=normal_default, ultra_selectable=True)
    assert preferences.choose(resolved, normal, "acme/new").arm == normal_default
