"""The product's one seat: `DIFFOX_DEFAULT_ARM`, the arm every repository reviews on unless
`DIFFOX_ARM_REPOS` names one of its own — read once at startup, refused rather than skipped when it
names no arm, and counted by the worker's key gate like any arm a repository is mapped to.

What each test would catch: the default ignored (`preferences.choose` answering `None` for a repository
nobody mapped), the default overriding a repository's own arm, a misspelt default read as "no
arm" — every review on the shipped seats while the operator believes the product runs the arm,
the absorbed error `CLAUDE.md` names — and a worker that starts without the key the default arm
spends on its first call.

UNSET IS DIFFOX'S OWN ARM (2026-10-23). The privacy page names Anthropic alone,
and an unset variable meant the shipped seats, which are on the gateway. It means diffox's own arm now
(`products.DIFFOX_ARM`, which reads `arms.DEFAULT`): lite from 2026-10-23, and the engine that runs live since 2026-11-20,
when one engine came to run everywhere. A default with a seat that is not Anthropic's was refused at startup from
2026-10-23 until 2026-11-25, when no arm left could be one; every arm the registry has is held on Anthropic in
`test_the_privacy_page_names_the_ai_providers.py`. A settings object made BY HAND still defaults to `None`,
`Config()` untouched, and nothing in production makes one but `load()`.
"""
from __future__ import annotations

import pytest

from diffox import arms, naming, pricing
from diffox.config import Config
from diffox.service import products
from diffox.service.settings import ConfigurationError, Settings, _default_arm, load

OURS = "octo-lab/code-review"
#: A DEFAULT THE OPERATOR SET, other than the unset one (`products.DIFFOX_ARM`), so a reader that answered the unset arm in
#: place of the setting fails: diffox ultra's arm, the one other arm the registry has. `sonnet-5.5-board` stood here until
#: the lens arms were deleted on 2026-11-24.
SET = arms.ULTRA_DEFAULT


def _settings(**over):
    return Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1", **over)


def _arm_of(settings, repo):
    """The arm a repository reviews on when neither its installation nor the repository chose anything —
    the review's own answer (`preferences.choose`, which `handler._review_in` asks), where the mapping and
    the box's default are put together since a customer's choice came to sit between them."""
    from diffox.service import preferences, records

    nothing = preferences.ReviewPreferences(product=None,
                                            per_pr_cap=records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS,
                                            sources={"mode": "account", "product": "account"})
    return preferences.choose(nothing, settings, repo).arm


def test_unset_or_blank_is_the_code_s_default_arm():
    """The box's unset default is the code's own (`arms.DEFAULT`), so the box and the code cannot name two engines for
    diffox (one engine everywhere)."""
    assert _default_arm(None) == _default_arm("") == _default_arm("  ") == products.DIFFOX_ARM == arms.DEFAULT


def test_a_default_the_registry_does_not_have_is_refused():
    with pytest.raises(ConfigurationError) as refused:
        _default_arm("sonnet")
    assert refused.value.reason == "names an arm diffox.arms does not have"
    assert _default_arm(f" {SET} ") == SET, "POSITIVE CONTROL: a real arm, trimmed, is read"


def test_every_repository_nobody_mapped_reviews_on_the_default():
    s = _settings(default_arm=SET)
    assert _arm_of(s, "acme/api") == SET
    assert _arm_of(s, None) == SET
    assert _arm_of(_settings(), "acme/api") is None, "no default, the shipped seats as before"


def test_a_repository_s_own_arm_still_wins_over_the_default():
    mapped, default = arms.DEFAULT, SET
    assert mapped != default, "the fixture: two arms, so the answer says which one won"
    s = _settings(arm_repos=((OURS, mapped),), default_arm=default)
    assert _arm_of(s, "octo-lab/code-review") == mapped
    assert _arm_of(s, "acme/api") == default


def test_load_reads_the_variable_and_refuses_naming_the_spelling_the_operator_set(
        monkeypatch, _min_env):
    assert load().default_arm == products.DIFFOX_ARM, "unset: diffox's own arm, and never the shipped seats"
    assert SET != products.DIFFOX_ARM, "the fixture: the value set is not the unset one"
    for prefix in naming.PREFIXES:
        for other in naming.PREFIXES:
            monkeypatch.delenv(other + "DEFAULT_ARM", raising=False)
        monkeypatch.setenv(prefix + "DEFAULT_ARM", SET)
        assert load().default_arm == SET
        for wrong in ("no-such-arm",):
            monkeypatch.setenv(prefix + "DEFAULT_ARM", wrong)
            with pytest.raises(ConfigurationError) as refused:
                load()
            assert prefix + "DEFAULT_ARM" in str(refused.value)
            assert wrong not in str(refused.value), "a refusal carries names, never values"


def test_the_product_s_arm_is_priced_by_the_product_s_book():
    """One product, one book: the box's unset default, diffox's own arm, is priced, quoted and counted on the front door
    under diffox's mode (`NORMAL`'s) — never under a mode a reader would read as a second product. (The board arm that
    stood here until 2026-11-24 had no book of its own and was priced by `NORMAL` itself; the look's arm has its own book,
    `pricing.LOOK`, in the same mode.)"""
    assert pricing.book_for_arm(products.DIFFOX_ARM).mode == pricing.NORMAL.mode


# --- the worker's startup gate (`handler._deps`), as for a mapped repository --------------

def _boot(monkeypatch, settings, *, anthropic_key=None):
    from diffox.service import handler

    monkeypatch.setattr(handler, "_STATE", {})
    monkeypatch.setattr("diffox.service.settings.load", lambda: settings)
    monkeypatch.setattr("diffox.service.appjwt.TokenCache",
                        lambda settings, *, request=None, margin_s=None: object())
    monkeypatch.setenv("GOOGLE_API_KEY", "g")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    if anthropic_key is None:
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    else:
        monkeypatch.setenv("ANTHROPIC_API_KEY", anthropic_key)
    return handler._deps()


def test_the_gate_demands_the_key_the_default_arm_spends(monkeypatch):
    from diffox.service import handler

    with pytest.raises(handler.MissingProviderKey) as refused:
        _boot(monkeypatch, _settings(default_arm=SET))
    assert "ANTHROPIC_API_KEY" in str(refused.value)
    assert arms.apply_arm(Config(), SET).finder_model in str(refused.value), "the refusal names the seat that needs it"
    assert _boot(monkeypatch, _settings(default_arm=SET),
                 anthropic_key="sk-ant-x")["anthropic_key"] == "sk-ant-x", \
        "POSITIVE CONTROL: with the key the worker starts and holds it"
