"""Which repositories review on a named arm: `DIFFOX_ARM_REPOS`, read once at startup, refused
rather than skipped when it cannot be read, and matched the way GitHub matches names.

The arm's way from here to the review subprocess is `test_the_arm_reaches_the_engine.py`, and
what a review of a listed repository carries, the key with it, is
`test_the_arm_is_the_repositorys.py`.
"""
from __future__ import annotations

import pytest

from diffox import arms, naming
from diffox.service.settings import ConfigurationError, Settings, _arm_repos, load, mapped_arm

OURS = "octo-lab/code-review"
#: THE ARM A REPOSITORY IS MAPPED TO in these examples: diffox ultra's, an arm the box can map today. `sonnet-5.5` stood
#: here until the lens arms were deleted on 2026-11-24.
ARM = arms.ULTRA_DEFAULT
#: Every arm deleted with the lens engine's arms on 2026-11-24, and the three deleted with the union and the board the day
#: before: a mapping to one is refused as a misspelt one is. Written out, never derived from the registry.
DELETED = ("shipped", "v4flash", "v4pro", "luna", "strongfinder", "sonnet-5.5", "sonnet-5.5-board",
           "ultra", "ultra-bench", "sonnet-5.5-board-bench")
def test_unset_or_blank_is_no_arm_anywhere():
    assert _arm_repos(None) == () and _arm_repos("") == () and _arm_repos(" , ,") == ()


def test_pairs_are_read_lower_cased_trimmed_and_blank_free():
    assert _arm_repos(f" octo-lab/code-review = {ARM} ,, acme/api=look ") == (
        (OURS, ARM), ("acme/api", "look"))


def test_every_character_github_allows_in_a_repository_name_is_read():
    """POSITIVE CONTROL for the refusals below: a repository name may carry `_` and `.`, and
    an account name hyphens, so the character check refuses only what GitHub would."""
    assert _arm_repos("my-org/My_Repo.v2=look") == (("my-org/my_repo.v2", "look"),)


def test_the_arm_keeps_its_own_spelling():
    """Lower-casing is for the repository, which GitHub matches that way; an arm is a key of
    `diffox.arms.ARMS`, and a case-folded one would name an arm that does not exist."""
    with pytest.raises(ConfigurationError):
        _arm_repos(f"{OURS}={ARM.upper()}")


@pytest.mark.parametrize("raw", [
    OURS,                      # no arm at all
    f"{OURS}=",                # an empty arm
    "octo-lab=look-ultra",  # an owner with no repository
    "/code-review=look-ultra",  # a repository with no owner
    "octo-lab/=look-ultra",
    "a/b/c=look-ultra",        # a path, not a repository
    "=look-ultra",
    # Characters GitHub allows in neither half — the first check passed all four, and each
    # was stored as a name no repository has, so the arm was silently not applied.
    "octo-lab/ code-review=look-ultra",
    "octo-lab /code-review=look-ultra",
    "octo-lab/code review=look-ultra",
    "octo_lab/code-review=look-ultra",
    # An account name never starts or ends with a hyphen, nor carries two in a row.
    "-acme/api=look-ultra",
    "acme-/api=look-ultra",
    "ac--me/api=look-ultra",
    # Non-ASCII letters that `str.lower` folds onto ASCII ones: the Kelvin sign is `k` once
    # lowered, so a check of the lowered text would pass it.
    "\u212a/api=look-ultra",
    "acme/\u212api=look-ultra",
])
def test_an_entry_that_is_not_owner_repo_eq_arm_is_refused(raw):
    with pytest.raises(ConfigurationError) as refused:
        _arm_repos(raw)
    assert refused.value.reason == "not a list of owner/repo=arm pairs"


def test_an_arm_the_registry_does_not_have_is_refused_and_never_read_as_the_shipped_seats():
    """A misspelt arm read as "no arm" would review the repository on the shipped seats while
    the operator believed it ran the arm — the absorbed error `CLAUDE.md` names."""
    with pytest.raises(ConfigurationError) as refused:
        _arm_repos(f"{OURS}=sonnet")
    assert refused.value.reason == "names an arm diffox.arms does not have"


def test_a_repository_named_twice_is_refused_whatever_the_case():
    """Two arms for one repository leave the answer to the order the pairs were typed in."""
    with pytest.raises(ConfigurationError) as refused:
        _arm_repos(f"{OURS}=look,octo-lab/code-review={ARM}")
    assert refused.value.reason == "names one repository twice"


@pytest.mark.parametrize("arm", DELETED)
def test_a_deleted_arm_is_refused_like_a_misspelt_one_wherever_the_repository_lives(arm):
    """THE BENCHMARK'S EXCEPTION WENT WITH ITS ARMS (2026-11-23). A board-posted arm (`ultra-bench`,
    `sonnet-5.5-board-bench`) mapped to a repository of the benchmark's own organization (`diffox-bench`) was taken whatever
    its seats, so a benchmark's fork could review on `ultra-bench` beside TypeSafe's judgment seat; the board, the union and
    the seat were deleted that day, and so were the three arms. A mapping to one now names no arm, in the benchmark's
    organization as anywhere else, and the box empties those lines first (they were emptied on 2026-11-23). THE LENS ARMS
    WENT THE SAME WAY ON 2026-11-24, `sonnet-5.5-board` among them, and are refused alike."""
    for repo in ("diffox-bench/fork", "acme/api"):
        with pytest.raises(ConfigurationError) as refused:
            _arm_repos(f"{repo}={arm}")
        assert refused.value.reason == "names an arm diffox.arms does not have", repo
    assert _arm_repos(f"diffox-bench/fork={ARM}") == (("diffox-bench/fork", ARM),), \
        "POSITIVE CONTROL: the benchmark's organization maps a surviving arm as any other does"


def _settings(**over):
    # THE READER SEAT IS HELD ON THE GATEWAY HERE. These tests are about what an ARM makes a worker
    # demand, and the shipped reader seat has been Anthropic's since 2026-10-06: left at its default it
    # demands the same key for the same model, so "the arm demands it" would pass on the reader's
    # account and "no arm, no demand" could not pass at all (`CLAUDE.md`: a test isolates one variable).
    over.setdefault("reader_model", "google/gemini-3.8-flash")
    return Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1", **over)


def test_the_mapping_matches_the_repository_as_github_does_and_answers_none_elsewhere():
    s = _settings(arm_repos=((OURS, ARM),))
    assert mapped_arm(s, OURS) == ARM
    assert mapped_arm(s, "octo-lab/code-review") == ARM
    assert mapped_arm(s, "acme/api") is None and mapped_arm(s, None) is None
    assert mapped_arm(_settings(), OURS) is None, "no setting, no arm"


def test_the_mapping_is_the_mapping_alone_and_never_the_boxes_default():
    """It was `arm_for` and fell back to `default_arm`. An installation's own choice sits BETWEEN the
    mapping and that default now (`products.choose`), so a lookup that answered the default for an
    unmapped repository would read as "the operator mapped it" and overrule the installation."""
    s = _settings(arm_repos=((OURS, ARM),), default_arm=arms.DEFAULT)
    assert mapped_arm(s, "acme/api") is None
    assert mapped_arm(s, OURS) == ARM, "POSITIVE CONTROL: a mapped repository is still found"


def test_load_reads_the_variable_and_refuses_naming_the_spelling_the_operator_set(
        monkeypatch, _min_env):
    assert load().arm_repos == ()
    for prefix in naming.PREFIXES:
        for other in naming.PREFIXES:
            monkeypatch.delenv(other + "ARM_REPOS", raising=False)
        monkeypatch.setenv(prefix + "ARM_REPOS", f"{OURS}={ARM}")
        assert load().arm_repos == ((OURS, ARM),)
        monkeypatch.setenv(prefix + "ARM_REPOS", f"{OURS}=no-such-arm")
        with pytest.raises(ConfigurationError) as refused:
            load()
        assert prefix + "ARM_REPOS" in str(refused.value)
        assert "no-such-arm" not in str(refused.value), "a refusal carries names, never values"


# --- the worker's startup gate (`handler._deps`) ------------------------------------------
#
# A repository on diffox ultra's arm spends ANTHROPIC_API_KEY (its finder is Sonnet), so a
# worker that starts without it fails every review of that repository at its first call.
# Every other key is satisfied here, so the one under test is the only one that can refuse.

def _boot(monkeypatch, settings, *, anthropic_key=None):
    from diffox.service import handler

    monkeypatch.setattr(handler, "_STATE", {})
    monkeypatch.setattr("diffox.service.settings.load", lambda: settings)
    # The real signature, for the reason the gateway seat's version of this stub gives.
    monkeypatch.setattr("diffox.service.appjwt.TokenCache",
                        lambda settings, *, request=None, margin_s=None: object())
    monkeypatch.setenv("GOOGLE_API_KEY", "g")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    if anthropic_key is None:
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    else:
        monkeypatch.setenv("ANTHROPIC_API_KEY", anthropic_key)
    return handler._deps()


def test_the_gate_demands_the_anthropic_key_for_a_repository_on_a_sonnet_arm(monkeypatch):
    """THE ARM'S OWN SEAT IS AMONG THE ONES NAMED: since `Config()` became the look on 2026-11-24 its finder demands the
    key with no arm at all (below), so the key alone no longer says the arm was searched; the arm's finder in the
    refusal does."""
    from diffox.config import Config
    from diffox.service import handler

    with pytest.raises(handler.MissingProviderKey) as refused:
        _boot(monkeypatch, _settings(arm_repos=((OURS, ARM),)))
    assert "ANTHROPIC_API_KEY" in str(refused.value)
    finder = arms.apply_arm(Config(), ARM).finder_model
    assert finder != Config().finder_model, "POSITIVE CONTROL: the arm's finder is a seat only the arm brings"
    assert finder in str(refused.value), "the refusal names the seat that needs it"


def test_without_an_arm_the_key_is_demanded_for_the_configurations_own_seats_alone(monkeypatch):
    """The other half. Until 2026-11-24 no arm meant no demand: `Config()` was the lens engine, on the gateway. It is the
    look since (step 6b-3), whose seats are Anthropic's, so the key is demanded with no arm — for `Config()`'s own seats,
    and not for the arm's, which is the half this file is about."""
    from diffox.config import Config
    from diffox.service import handler

    with pytest.raises(handler.MissingProviderKey) as refused:
        _boot(monkeypatch, _settings())
    said = str(refused.value)
    assert "ANTHROPIC_API_KEY" in said and Config().finder_model in said, said
    assert arms.apply_arm(Config(), ARM).finder_model not in said, "no arm is mapped, so its seat is not among them"
    assert _boot(monkeypatch, _settings(), anthropic_key="sk-ant-x")["anthropic_key"] == "sk-ant-x", \
        "POSITIVE CONTROL: a key that is there is read"


def test_with_the_key_a_worker_on_the_arm_starts_and_holds_it(monkeypatch):
    deps = _boot(monkeypatch, _settings(arm_repos=((OURS, ARM),)),
                 anthropic_key="sk-ant-x")
    assert deps["anthropic_key"] == "sk-ant-x"


def test_the_worker_hands_on_the_anthropic_key_it_read(monkeypatch):
    """`review_delivery` is where the worker's environment becomes an argument, the first link
    the engine-side tests walk past (`test_the_gateway_seat_is_reachable.py` says why)."""
    import types

    from diffox.service import handler

    passed = {}
    monkeypatch.setattr(handler, "_deps", lambda: {
        "settings": object(), "key": "g", "openrouter_key": "o", "anthropic_key": "sk-ant-x",
        "tokens": object(), "bot": None})
    monkeypatch.setattr(handler, "review", lambda *a, **kw: passed.update(kw) or 1)

    handler.review_delivery(object(), types.SimpleNamespace(
        kind="pull_request", event="pull_request", body=b"{}", delivery_id="d-1"))

    assert passed["anthropic_api_key"] == "sk-ant-x"
