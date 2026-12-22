from __future__ import annotations

import traceback
from dataclasses import replace

import pytest

from diffox import naming
from diffox.service.settings import ConfigurationError, Settings, load

_PASSWORD = "SUPERSECRET"  # invented, kept apart from its URL so no line of the file holds a credential's shape


def test_a_missing_required_variable_names_itself(monkeypatch):
    """A service that starts without its database is a service that fails later,
    somewhere else, with a message about a connection rather than about a config."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "x")
    monkeypatch.setenv("GITHUB_APP_ID", "1")
    with pytest.raises(ConfigurationError) as e:
        load()
    assert "DATABASE_URL" in str(e.value)


def test_the_error_never_carries_a_value(monkeypatch):
    """The message says WHICH variable, never WHAT it holds.

    `.env` must never be printed and no masking is acceptable; a config error that
    echoes the value it rejected is the same leak with better manners.
    """
    monkeypatch.setenv("DATABASE_URL", f"postgresql://u:{_PASSWORD}@localhost/x")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "s3cr3t")
    monkeypatch.delenv("GITHUB_APP_ID", raising=False)
    with pytest.raises(ConfigurationError) as e:
        load()
    assert "SUPERSECRET" not in str(e.value)
    assert "s3cr3t" not in str(e.value)


def test_the_language_default_is_en_and_not_tr(monkeypatch, _min_env):
    """`PROOFREAD_LANG` defaults to `tr` in the CLI. Unset here it would send every
    customer a Turkish review with no error — the beta default is `en`, and it is
    the installation column that overrides it, never the process environment."""
    monkeypatch.delenv("PROOFREAD_LANG", raising=False)
    assert load().default_lang == "en"


def test_the_service_tier_is_pinned_and_not_flex(monkeypatch, _min_env):
    """Flex returned ~100% 503 on 2026-08-18 and the CLI default is flex. An
    unstamped tier is why every dollar figure in this project's history was wrong."""
    assert load().service_tier is None


def test_the_process_environment_cannot_override_a_per_installation_default(
    monkeypatch, _min_env
):
    """The test above states a rule its own assertion cannot see: the language is
    overridden by the installation COLUMN, never by the process environment. Unset,
    `PROOFREAD_LANG` proves nothing about where it is read from — so it is set here to
    the value the CLI would honour, and the settings must ignore it.

    `CLAUDE.md`: status must not be recorded in prose when it is a function of
    configuration. This is that rule applied to a docstring in the same file.
    """
    monkeypatch.setenv("PROOFREAD_LANG", "tr")
    settings = load()
    assert settings.default_lang == "en"


def test_the_repr_of_the_settings_carries_no_secret(monkeypatch):
    """The module's own docstring argues a secret must not reach a log aggregator.
    `ConfigurationError` was the only thing hardened for it, and `Settings` is the
    object that actually holds the secrets: a dataclass generates `__repr__` over
    its fields, `str()` falls through to that repr, and `logger.info("%s", s)`, an
    f-string, a failing assertion comparing two `Settings` and an error tracker
    capturing frame locals all end there rather than at the exception.

    The `app_id` assertion is not decoration: without it a `Settings` whose repr
    printed nothing at all would pass, and this test would be measuring emptiness
    instead of hiding.
    """
    monkeypatch.setenv("DATABASE_URL", f"postgresql://u:{_PASSWORD}@h/db")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "whsec_TOPSECRET")
    monkeypatch.setenv("GITHUB_APP_ID", "42")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY_PATH", "/run/secrets/PRIVATEPATH")
    settings = load()

    for printed in (repr(settings), str(settings), f"{settings}", "%s" % (settings,)):
        assert "SUPERSECRET" not in printed
        assert "whsec_TOPSECRET" not in printed
        assert "PRIVATEPATH" not in printed
        assert "42" in printed

    # Hiding is a DISPLAY decision and must not become a comparison one: two
    # settings differing only in a hidden field are not the same settings.
    assert settings != replace(settings, webhook_secret="other")


def test_an_exported_but_empty_required_variable_is_not_a_set_one(monkeypatch):
    """`docker run -e DATABASE_URL`, a compose file interpolating an unset outer
    variable and an empty Secret Manager value all EXPORT the name with nothing
    behind it. A gate reading presence alone starts the service and defers the
    failure to a connection error somewhere else — the exact outcome
    `test_a_missing_required_variable_names_itself` exists to prevent. An empty
    `GITHUB_WEBHOOK_SECRET` is additionally an HMAC key of nothing, which verifies
    anything an attacker computes with the same nothing.
    """
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "   ")
    monkeypatch.setenv("GITHUB_APP_ID", "1")
    with pytest.raises(ConfigurationError) as e:
        load()
    assert e.value.names == ("DATABASE_URL", "GITHUB_WEBHOOK_SECRET")
    assert "GITHUB_APP_ID" not in str(e.value)


def test_the_message_does_not_claim_a_variable_is_unset_when_it_is_exported_empty(
    monkeypatch,
):
    """Two states, one fix, one sentence — but the sentence may not pick one of
    them. "not set" said of a name an operator can read back out of `env` sends
    them looking for the wrong thing, which is the record-that-cannot-distinguish
    class in a startup message.
    """
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "s")
    monkeypatch.setenv("GITHUB_APP_ID", "1")
    with pytest.raises(ConfigurationError) as e:
        load()
    assert "empty" in str(e.value)


def test_the_private_key_path_is_read_and_is_None_when_absent_or_blank(
    monkeypatch, _min_env
):
    """`load()` reads `GITHUB_APP_PRIVATE_KEY_PATH` and nothing asserted it, so
    half of this function's environment reads were invisible to the suite —
    replacing them with constants left it green. The blank case is the field
    comment's own claim (`None` and never `""`, because an empty string is a path
    that exists as a value and fails as a file) made checkable.
    """
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY_PATH", "/run/secrets/app.pem")
    assert load().app_private_key_path == "/run/secrets/app.pem"

    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY_PATH", "")
    assert load().app_private_key_path is None

    monkeypatch.delenv("GITHUB_APP_PRIVATE_KEY_PATH", raising=False)
    assert load().app_private_key_path is None


def test_the_daily_cap_is_read_from_the_environment_and_defaults_when_absent(
    monkeypatch, _min_env
):
    """The other unasserted read. The default is the CHOSEN beta figure and is
    asserted through the field rather than as a literal: a number must not be
    hard-coded into an assertion when it can be derived, or the next change to the
    policy breaks a test for a reason unrelated to what it tests.
    """
    monkeypatch.setenv("PROOFREAD_DAILY_REVIEW_CAP", "7")
    assert load().daily_review_cap == 7

    monkeypatch.delenv("PROOFREAD_DAILY_REVIEW_CAP", raising=False)
    assert load().daily_review_cap == Settings.daily_review_cap


def test_a_cap_that_is_not_a_number_names_the_variable_and_never_the_value(
    monkeypatch, _min_env
):
    """`int(cap)` answered a typo with `ValueError: invalid literal for int() with
    base 10: 'fifty'` — a message about base 10 rather than about the variable,
    which is the failure this module's `app_id` comment rejects three lines above
    the line that committed it, and it interpolated the rejected value into an
    uncaught startup exception.

    The traceback is what is asserted, not the message: `raise ... from None` is
    the half that keeps the original `ValueError` out of `__context__`, and
    without it the printed traceback carries "During handling of the above
    exception" and the value with it — a leak that outlives the `except`.
    """
    monkeypatch.setenv("PROOFREAD_DAILY_REVIEW_CAP", "fifty")
    with pytest.raises(ConfigurationError) as e:
        load()
    assert "PROOFREAD_DAILY_REVIEW_CAP" in str(e.value)

    printed = "".join(
        traceback.format_exception(type(e.value), e.value, e.value.__traceback__)
    )
    assert "fifty" not in printed


def test_a_MIGRATION_needs_only_the_database(monkeypatch):
    """🔴 IT USED TO NEED THE APP'S PRIVATE KEY. `vipuna-migrate` called `load()`, which
    requires `GITHUB_WEBHOOK_SECRET` and `GITHUB_APP_ID` as well — so an operator applying
    a schema change had to hold the App's secrets to do it, and the end-to-end job died on
    exactly that the first time it ever reached the migration:

        ConfigurationError: not set, or set to an empty value:
            GITHUB_WEBHOOK_SECRET, GITHUB_APP_ID

    The environment here is the one a migration actually runs in: a database and nothing
    else. That is the isolation CLAUDE.md asks of a test — every credential it is NOT
    testing is either satisfied or provably unneeded, and here it is the second.
    """
    from diffox.service.settings import load_database_url

    for credential in ("GITHUB_WEBHOOK_SECRET", "GITHUB_APP_ID",
                       "GITHUB_APP_PRIVATE_KEY_PATH"):
        monkeypatch.delenv(credential, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql:///somewhere")
    assert load_database_url() == "postgresql:///somewhere"


def test_the_migration_still_REFUSES_a_missing_database(monkeypatch):
    """Absent and empty stay one state with one message, the same as `load`'s — a second
    notion of "missing" beside the first is how the two drift apart."""
    from diffox.service.settings import ConfigurationError, load_database_url

    for absent_or_empty in ("", None):
        if absent_or_empty is None:
            monkeypatch.delenv("DATABASE_URL", raising=False)
        else:
            monkeypatch.setenv("DATABASE_URL", absent_or_empty)
        with pytest.raises(ConfigurationError) as raised:
            load_database_url()
        assert "DATABASE_URL" in str(raised.value)


# --- the suggestion switch --------------------------------------------------------
#
# A DEPLOYMENT KILL SWITCH, NOT A TENANT PREFERENCE, and the distinction is the one this
# file already enforces for `PROOFREAD_LANG`: one worker serves many installations, so a
# per-tenant choice is a COLUMN and never the process environment. What this is instead
# is the lever that turns a misbehaving feature off without shipping code.


def _minimum(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/x")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "s")
    monkeypatch.setenv("GITHUB_APP_ID", "1")


def test_suggestions_are_on_unless_the_deployment_says_otherwise(monkeypatch):
    _minimum(monkeypatch)
    monkeypatch.delenv("PROOFREAD_SUGGEST_FIXES", raising=False)
    assert load().suggest_fixes is True


@pytest.mark.parametrize("value,want", [("0", False), ("false", False), ("no", False),
                                        ("off", False), ("FALSE", False), ("1", True),
                                        ("true", True), ("", True)])
def test_the_switch_reads_the_words_an_operator_actually_types(monkeypatch, value, want):
    # `bool(os.environ.get(...))` would read `PROOFREAD_SUGGEST_FIXES=false` as ON: a
    # PRESENT key silently read as the wrong value, which is the absent-key-read-as-value
    # class one step further on. Blank is absent, like every other optional here.
    _minimum(monkeypatch)
    monkeypatch.setenv("PROOFREAD_SUGGEST_FIXES", value)
    assert load().suggest_fixes is want


def test_an_absent_tenant_language_is_the_SERVICE_default_and_not_the_MODULE_one():
    """🔴 TWO DEFAULTS, AND CONFUSING THEM SHIPPED ONCE ALREADY.

    `i18n.DEFAULT` is `tr` — this repository's own language, and the right answer for its
    CLI. `Settings.default_lang` is `en`, because the service is installed by strangers.
    When the engine was handed no language at all it fell through to the MODULE default,
    and every hosted review this service ever posted came out in Turkish.

    `i18n.for_tenant` hardcodes the service default rather than importing `Settings` — a
    renderer may not depend on the service — so the two are pinned here. Without this
    they drift silently: nothing else compares them, and the failure is a customer
    reading a language they never chose.

    A review once read the docstring's "the product's default" as `DEFAULT` and reported
    the mismatch.
    """
    from diffox.comment import i18n

    assert i18n.for_tenant(None) == Settings.default_lang
    assert i18n.DEFAULT != Settings.default_lang, (
        "the two defaults became the same, so this test can no longer tell them apart")


def test_the_in_flight_allowance_is_read_from_the_environment_and_defaults_to_ONE(
    monkeypatch, _min_env
):
    """🔴 THE DEFAULT IS THE HALF THAT MATTERS, and it is asserted through the field
    rather than as a literal for `daily_review_cap`'s reason.

    ONE, because K >= N voids fairness: with N workers and K slots per installation, one
    customer's burst can hold K of N. N is `systemctl enable diffox-worker@…` on the box
    and nothing here can read it, so the SAFE half is the default and raising it is a
    deployment decision made against a fleet size — the deploy runbook carries
    the rule and `worker.main` prints the value beside it.
    """
    monkeypatch.setenv("PROOFREAD_IN_FLIGHT_PER_INSTALLATION", "3")
    assert load().reviews_in_flight_per_installation == 3

    monkeypatch.delenv("PROOFREAD_IN_FLIGHT_PER_INSTALLATION", raising=False)
    assert (load().reviews_in_flight_per_installation
            == Settings.reviews_in_flight_per_installation)


def test_an_in_flight_allowance_OUTSIDE_THE_RANGE_is_refused_and_never_clamped(
    monkeypatch, _min_env
):
    """A clamp would let a deployment ask for 300 and silently get 255 — a fleet behaving
    differently from the way it is configured.

    THE CEILING IS IMPORTED AND NOT REPEATED. `queue.MAX_SLOTS` is derived from how many
    bits the slot number gets in the advisory key; a copy of 255 in this test would drift
    from the arithmetic that makes it true, and a slot number wider than that carries into
    the installation's own bits and locks a DIFFERENT customer out.
    """
    from diffox.service.queue import MAX_SLOTS

    for bad in ("-1", str(MAX_SLOTS + 1)):
        monkeypatch.setenv("PROOFREAD_IN_FLIGHT_PER_INSTALLATION", bad)
        with pytest.raises(ConfigurationError) as e:
            load()
        assert "PROOFREAD_IN_FLIGHT_PER_INSTALLATION" in str(e.value), bad

    # THE FLOOR: the boundaries themselves are accepted, or a `load` that refused every
    # value would satisfy the loop above.
    # ZERO IS LEGAL SINCE 2026-09-01 and means no ceiling; it is asserted here beside the
    # boundaries because the parser is the first gate a deployment meets.
    for good in ("0", "1", str(MAX_SLOTS)):
        monkeypatch.setenv("PROOFREAD_IN_FLIGHT_PER_INSTALLATION", good)
        assert load().reviews_in_flight_per_installation == int(good)


def test_an_in_flight_allowance_that_is_not_a_number_never_prints_the_value(
    monkeypatch, _min_env
):
    """`_cap`'s leak, one field over: an uncaught startup exception must not carry what
    the operator typed, and `raise ... from None` is the half that keeps the original
    `ValueError` out of `__context__`."""
    monkeypatch.setenv("PROOFREAD_IN_FLIGHT_PER_INSTALLATION", "two")
    with pytest.raises(ConfigurationError) as e:
        load()
    assert "PROOFREAD_IN_FLIGHT_PER_INSTALLATION" in str(e.value)

    printed = "".join(
        traceback.format_exception(type(e.value), e.value, e.value.__traceback__)
    )
    assert "two" not in printed


def test_a_refusal_names_the_SPELLING_THE_OPERATOR_SET_and_not_the_other_one(
    monkeypatch, _min_env
):
    """🔴 A REFUSAL THAT NAMES A VARIABLE NOBODY SET SENDS THEM LOOKING FOR THE WRONG
    THING — this module's own rule, broken by both parsers.

    `load()` reads these through `naming.usable`, whose spellings are `DIFFOX_` FIRST and
    `PROOFREAD_` second. Both parsers hard-coded the `PROOFREAD_` name, so an operator who
    set the shipped spelling got a startup crash about a variable that is not in their
    environment. Found by the adversarial audit.

    BOTH PARSERS AND BOTH SPELLINGS, because one of them was pre-existing: fixing only the
    field written today would leave the same message one function up.
    """
    for suffix, bad in (("IN_FLIGHT_PER_INSTALLATION", "two"),
                        ("DAILY_REVIEW_CAP", "fifty")):
        for prefix in ("DIFFOX_", "PROOFREAD_"):
            for other in ("DIFFOX_", "PROOFREAD_"):
                monkeypatch.delenv(other + suffix, raising=False)
            monkeypatch.setenv(prefix + suffix, bad)

            with pytest.raises(ConfigurationError) as e:
                load()

            assert prefix + suffix in str(e.value), (
                f"set {prefix + suffix} and the refusal named something else: {e.value}")
            # AND NOT THE OTHER ONE, which is the half that fails without the fix: naming
            # both would be technically true and still send the reader to an empty name.
            assert (("PROOFREAD_" if prefix == "DIFFOX_" else "DIFFOX_") + suffix
                    not in str(e.value)), str(e.value)


def test_the_reader_seat_is_ONE_SEAT_WITH_EACH_ARMS_CORRIDOR_and_the_box_s_is_anthropics(monkeypatch):
    """🔴 THE SPLIT COST MONEY AND NOBODY HAD READ THE BILL. The reader stages defaulted
    to a second vendor because the engine's seat had been measured throttling them — a
    measurement taken against `z-ai/glm-5.3-flash`, which this product no longer runs.
    Measured on the box 2026-09-06: an engine call cost $0.0020 and a reader call $0.0058,
    for the same work on two seats, and the box sets neither variable. One seat now;
    `DIFFOX_READER_MODEL` is still the way back.

    🔵 AND THE SEAT IT IS ONE WITH MOVED ON 2026-10-06. This test followed the bare
    `Config()`'s corridor, which is a gateway seat no served arm has run since the default
    arm became the Anthropic board arm — so "one seat with the engine" had quietly become
    "a second provider beside the engine", which is what the privacy page could not say.
    The reader is Anthropic's now (Sonnet at low reasoning can do the reader's work),
    the same model as that arm's corridor (verify, mechanical).

    🔵 AND THE ARM WENT ON 2026-11-24, with the lens arms. Every arm left brings its own
    reader seat (`arms.READER_SEATS`, E11), so "one seat" is asked of each arm: its reader
    seat is its own corridor's. The box's seat (`Settings.reader_model`) is what an arm
    naming none would read, and it stays on Anthropic, for the privacy page's reason."""
    _minimum(monkeypatch)
    for spelling in naming.spellings("READER_MODEL"):
        monkeypatch.delenv(spelling, raising=False)
    from diffox import arms
    from diffox.arms import apply_arm, models_of
    from diffox.config import Config
    from diffox.llm import reader_seat

    # DERIVED FROM THE ARM'S OWN SEATS AND FROM THE ROUTE, never a typed id. It was a typed
    # literal once and went red on the 2026-09-22 seat move — a test asserting "one seat" by
    # naming one of the two cannot see the day they part, which is the only failure it
    # exists to catch. AND THE SEATS ARE THE ONES A REVIEW ON THE ARM RESOLVES TO, not the
    # arm's own keys: a seat the arm stopped overriding would still be a seat, and reading
    # the key would have raised `KeyError` for a reason that is not the reader's.
    assert arms.ARMS, "floor: there are arms to ask"
    for name in arms.ARMS:
        corridor = models_of(apply_arm(Config(), name))
        assert arms.reader_seat_of(name) == corridor["verify"] == corridor["mechanical"], name
    assert reader_seat.route(load().reader_model) == reader_seat.ANTHROPIC


def test_an_operator_can_move_the_reader_seat_and_only_within_anthropic(monkeypatch):
    """`DIFFOX_READER_MODEL` still moves the seat — to another of Anthropic's models. Off Anthropic it is refused at
    startup (nothing goes to OpenRouter any more), naming the variable: the seat it moved to before then, a gateway
    id, is the refusal's own example."""
    _minimum(monkeypatch)
    monkeypatch.setenv(naming.name("READER_MODEL"), " claude-haiku-5-5 ")
    assert load().reader_model == "claude-haiku-5-5"
    monkeypatch.setenv(naming.name("READER_MODEL"), " deepseek/deepseek-v4-flash-0731 ")
    with pytest.raises(ConfigurationError) as refused:
        load()
    assert naming.name("READER_MODEL") in str(refused.value)
    assert "deepseek" not in str(refused.value), "a refusal carries names, never values"


def test_a_BLANK_reader_seat_is_the_default_and_not_an_empty_id(monkeypatch):
    """`DIFFOX_READER_MODEL=` in a unit file is absent, like every other optional here;
    an empty id would reach the vendor and be refused on every review."""
    _minimum(monkeypatch)
    for spelling in naming.spellings("READER_MODEL"):
        monkeypatch.delenv(spelling, raising=False)
    monkeypatch.setenv(naming.name("READER_MODEL"), "   ")
    got = load().reader_model
    assert got == Settings.reader_model
    # AND THE DEFAULT IS ITSELF AN ID. Deriving the expectation made the equality true of
    # a blank default too, so the half this test is named for — "not an empty id" — stopped
    # being checked. A blank here reaches the vendor and is refused on every reader stage.
    assert got.strip(), "the reader seat's default is blank; every reader stage would 400"


def test_the_sign_in_is_OFF_unless_all_three_secrets_are_present(monkeypatch):
    """Three variables, one feature: the login needs the App's client id and secret to
    talk to GitHub and a secret of its own to sign the state cookie. Each is optional
    on its own — the front door starts without a login — and `login.mount_login`
    refuses to mount unless all three are usable."""
    _minimum(monkeypatch)
    for name in ("GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    for spelling in naming.spellings("SESSION_SECRET"):
        monkeypatch.delenv(spelling, raising=False)
    got = load()
    assert (got.github_client_id, got.github_client_secret, got.session_secret) == (
        None, None, None)


def test_the_three_sign_in_secrets_are_read_and_a_BLANK_one_is_absent(monkeypatch):
    _minimum(monkeypatch)
    monkeypatch.setenv("GITHUB_CLIENT_ID", "Iv1.abc")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "   ")
    monkeypatch.setenv(naming.name("SESSION_SECRET"), "s" * 32)
    got = load()
    assert got.github_client_id == "Iv1.abc"
    assert got.github_client_secret is None
    assert got.session_secret == "s" * 32


def test_the_secrets_do_not_appear_in_repr(monkeypatch):
    _minimum(monkeypatch)
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "cs-very-secret")
    monkeypatch.setenv(naming.name("SESSION_SECRET"), "ss-very-secret")
    text = repr(load())
    assert "cs-very-secret" not in text and "ss-very-secret" not in text


# --- the title switch -------------------------------------------------------------------


def test_titles_are_on_unless_the_deployment_says_otherwise(monkeypatch):
    _minimum(monkeypatch)
    monkeypatch.delenv("PROOFREAD_FINDING_TITLES", raising=False)
    monkeypatch.delenv("DIFFOX_FINDING_TITLES", raising=False)
    assert load().finding_titles is True


@pytest.mark.parametrize("value,want", [("0", False), ("off", False), ("FALSE", False),
                                        ("1", True), ("", True)])
def test_the_title_switch_reads_the_words_an_operator_actually_types(monkeypatch, value, want):
    _minimum(monkeypatch)
    monkeypatch.setenv("DIFFOX_FINDING_TITLES", value)
    assert load().finding_titles is want


# --- the change-line switch -------------------------------------------------------------


def test_the_change_line_is_on_unless_the_deployment_says_otherwise(monkeypatch):
    _minimum(monkeypatch)
    monkeypatch.delenv("PROOFREAD_CHANGE_LINE", raising=False)
    monkeypatch.delenv("DIFFOX_CHANGE_LINE", raising=False)
    assert load().change_line is True


@pytest.mark.parametrize("value,want", [("0", False), ("off", False), ("FALSE", False), ("no", False),
                                        ("1", True), ("", True), ("of", True)])
def test_the_change_line_switch_reads_the_words_an_operator_actually_types(monkeypatch, value, want):
    """The title switch's rule, for its reason: the words that mean off turn it off, and a blank value or a typo
    leaves the line ON — a typo in a kill switch must not silently take a part of the product away."""
    _minimum(monkeypatch)
    monkeypatch.setenv("DIFFOX_CHANGE_LINE", value)
    assert load().change_line is want


def test_a_DEPLOYMENT_OVERRIDE_of_the_cap_announces_itself(_min_env, monkeypatch, capsys):
    """🔴 THE GHOST, AND THE REVIEWER IS WHY IT CANNOT COME BACK. The comment on
    `daily_review_cap` claimed the code governs; `load()` still honours an environment
    override, so an operator who read that, edited the constant and restarted would keep
    running the old ceiling — silently, which is exactly the divergence the change set out
    to end.

    The box's drift check cannot see it: it compares unit files and MUST NOT read an
    environment file (`CLAUDE.md`). So the override stays — it is the break-glass that
    moves a ceiling without a release — and what changes is that it is no longer SILENT.
    The name is asked of `os.environ`, which is the one thing that rule permits, and only
    the NAME is printed: this value is a cap and not a secret by luck, and the shape is
    the leak.
    """
    monkeypatch.setenv(naming.name("DAILY_REVIEW_CAP"), "137")

    settings = load()

    assert settings.daily_review_cap == 137
    line = capsys.readouterr().err
    assert naming.name("DAILY_REVIEW_CAP") in line, line
    assert "137" not in line, (
        f"the journal printed the value, not just the name: {line!r}"
    )


def test_no_override_says_NOTHING_about_the_cap(_min_env, capsys):
    """A positive control for the line above: the CAP's announcement is about an override
    that exists, not a sentence every start prints. A log line on every boot is a line
    nobody reads, which is how the silence came back the first time.

    🔴 THIS ASSERTED `err == ""` AND HAD TO STOP. That floor was right while the cap was
    the only thing that spoke, and it made this test fail the day `open_signup` began
    naming the gate in force on every start — a gate whose silence had to mean "the
    announcement never ran" (see `_announced_signup`). Two switches now, with opposite
    and deliberate rules about when they speak, so the floor moved from "nothing at all"
    to "every line there is accounted for": nothing about the cap, and nothing this test
    cannot name."""
    settings = load()

    assert settings.daily_review_cap == Settings.daily_review_cap
    said = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    # `all([])` IS TRUE, so without this the silent start that the gate's own test forbids
    # would hide inside this one — the reviewer's finding, and the same empty-set trap as
    # an `assert not found` with no floor.
    assert said, "a start that announces nothing is the regression the gate test forbids"
    # NOT "no cap in it": banning one substring lets every other startup line through
    # while reading as though it did not — the reviewer's finding, and the
    # assert-what-you-name rule. Every line is claimed, so a NEW one fails this test and
    # whoever adds it has to say here why it belongs on a quiet start.
    # ONE GATE SPEAKS ON EVERY START, the signup door (an empty journal must mean the announcement never ran). The key gate
    # spoke too while it was a switch (step 6 of the own-key program) and left with the switch in cleanup 8a.
    # AND THE ADDRESS WHILE IT IS NOT SET, as here: the shipped one is another server's everywhere but on one server
    # (`_public_url`).
    assert all("signup is" in line or "PUBLIC_URL is not set" in line for line in said), said
    assert not any("KEY_REQUIRED" in line for line in said), said
    assert not any("DAILY_REVIEW_CAP" in line for line in said), said


def _unset(monkeypatch):
    monkeypatch.delenv("DIFFOX_OPEN_SIGNUP", raising=False)
    monkeypatch.delenv("PROOFREAD_OPEN_SIGNUP", raising=False)


def test_signup_is_OPEN_unless_the_deployment_closes_it(monkeypatch, capsys):
    """The decision: the product is open. The closed beta was the default
    until this line and is now one word on the box away."""
    _minimum(monkeypatch)
    _unset(monkeypatch)
    assert load().open_signup is True


# A BLANK IS ABSENT AND NOT A WORD: `naming.usable` answers `None` for a variable that is
# set but empty, so the value falls back to the code — which now means OPEN. A unit file
# written before the value moved may still export `DIFFOX_OPEN_SIGNUP=`, and reading that
# as "closed" would be a gate shut by a leftover nobody meant as an instruction.
@pytest.mark.parametrize("value,want", [("0", False), ("false", False), ("no", False),
                                        ("off", False), ("yse", False), ("", True),
                                        ("1", True), ("true", True), ("yes", True),
                                        ("on", True), ("ON", True)])
def test_the_door_stays_open_only_on_a_word_that_means_open(monkeypatch, value, want):
    # THE POLARITY IS UNCHANGED BY THE DEFAULT MOVING, and it is the half that matters:
    # only a word meaning OPEN opens it, so a typo in a unit file — `yse` — CLOSES the
    # gate rather than opening one somebody meant to shut. `suggest_fixes` reads the other
    # way round because it is a kill switch and a typo there must not disable the product;
    # here the costly mistake is the door, not the dark.
    _minimum(monkeypatch)
    monkeypatch.setenv("DIFFOX_OPEN_SIGNUP", value)
    assert load().open_signup is want


@pytest.mark.parametrize("value,state,source", [
    (None, "open", "code"),        # nothing set: the code governs
    ("", "open", "code"),          # set but blank is ABSENT — `naming.usable` drops it
    ("0", "closed", "variable"),
    ("off", "closed", "variable"),
    ("yse", "closed", "variable"),  # a typo in the VALUE closes; see the polarity test
    ("1", "open", "variable"),
])
def test_every_start_SAYS_which_gate_is_in_force(monkeypatch, capsys, value, state, source):
    """🔴 EVERY START, OPEN OR CLOSED — and the first version of this announced only the
    CLOSURE, which is the defect `CLAUDE.md` puts first: an empty journal then meant
    either "open, as the code says" or "the operator typed `DIFFOX_OPEN_SINGUP=0`, the
    NAME is wrong, and the gate they meant to shut is wide open and silent". Those are
    two facts and the grep in the deploy runbook could not tell them apart. The
    reviewer read the two states against that rule.

    The line also names WHERE the answer came from, because "open because nobody said
    otherwise" and "open because somebody wrote a word" are a third pair worth keeping
    apart when a gate is what is being asked about."""
    _minimum(monkeypatch)
    _unset(monkeypatch)
    if value is not None:
        monkeypatch.setenv("DIFFOX_OPEN_SIGNUP", value)

    settings = load()

    assert settings.open_signup is (state == "open")
    # ONE LINE CARRIES ALL OF IT, and the three facts were checked across the whole of
    # stderr until the reviewer split them: `grep OPEN_SIGNUP` returns LINES, so an
    # announcement broken over two of them would answer the operator with the half that
    # names the variable and not the half that names the gate — green here, useless on the
    # box. The deploy runbook runs exactly that grep.
    # THE DOCUMENTED NAME, WRITTEN OUT, and not `_which_spelling("OPEN_SIGNUP")`: filtering
    # with the function the production line calls makes the two agree whatever it returns,
    # so a wrong canonical spelling would pass here while an operator grepping
    # the deploy runbook's name found nothing. The reviewer caught the test
    # re-computing the derivation it exists to check.
    named = [line for line in capsys.readouterr().err.splitlines()
             if "DIFFOX_OPEN_SIGNUP" in line]
    assert len(named) == 1, named
    line = named[0]
    assert f"signup is {state}" in line, line
    if source == "variable":
        assert f"is set to {value.strip()!r}" in line, line
    else:
        assert "is not set" in line, "the code governing is a different fact from a word"
