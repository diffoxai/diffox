"""The attention path rules, pinned per ecosystem.

The case lists are the paths the P0 measurement (a repository-diary corpus run, 2026-11-01)
shaped the rules around, one list per ecosystem the spec names. This file never reads the run
records; a replay script kept outside this tree is what compares the module with the measured set.
"""
import pytest

from diffox.service import diary_rules

CASES = {  # ecosystem -> [(paths, fired)]
    "python": [
        (["alembic/versions/3f_add.py"], ("schema",)),
        (["src/billing/invoice.py"], ("money",)),
        (["doc/billing.md"], ()),
        (["tests/test_billing.py"], ()),
        (["uv.lock"], ("deps",)),
        (["uv.lock", "src/app.py"], ()),
        (["CLAUDE.md"], ("agent",)),
        (["doc/CLAUDE.md"], ()),
        ([".claude/settings.json"], ("agent",)),
        ([".claude/skills/x/SKILL.md"], ()),
    ],
    "js_ts": [
        (["prisma/schema.prisma"], ("schema",)),
        (["app/checkout/page.tsx"], ("money",)),
        (["pnpm-lock.yaml", "package.json"], ("deps",)),
        ([".cursor/rules/a.mdc"], ("agent",)),
        (["Dockerfile"], ("deploy",)),
        ([".github/workflows/ci.yml"], ()),
    ],
    "go": [
        (["db/migrate/0001_init.sql"], ("schema",)),
        (["internal/payments/stripe.go"], ("money",)),
        (["go.sum", "go.mod"], ("deps",)),
        (["deploy/k8s/app.yaml"], ("deploy",)),
        (["pkg/x_test.go"], ()),
    ],
    "ruby": [
        (["db/migrate/20260101_add.rb"], ("schema",)),
        (["app/models/subscription.rb"], ("money",)),
        (["Gemfile.lock"], ("deps",)),
        (["test/models/subscription_test.rb"], ()),
    ],
    "jvm": [
        (["src/main/resources/db/migration/V1__init.sql"], ("schema",)),
        (["src/main/kotlin/billing/Invoice.kt"], ("money",)),
        (["pom.xml"], ("deps",)),
        (["build.gradle.kts"], ()),
        (["src/test/kotlin/billing/InvoiceTest.kt"], ()),
    ],
}


@pytest.mark.parametrize("eco", CASES)
def test_the_rules_fire_as_measured_in(eco):
    assert len(CASES[eco]) >= 4  # a floor: an emptied list would pass vacuously
    for paths, want in CASES[eco]:
        assert diary_rules.fired(paths) == want, (eco, paths)


def test_a_dependency_file_beside_a_test_file_is_not_a_bump():
    assert diary_rules.fired(["uv.lock", "tests/test_app.py"]) == ()
    assert diary_rules.fired(["uv.lock", "doc/notes.md"]) == ("deps",)  # a document is neither code nor test


def test_the_money_vocabulary_is_the_measured_one():
    # The words are the measurement's, not derivable from anything else: P0 read the matched
    # paths of six repositories to settle them (README, "Pattern false positives").
    assert set(diary_rules.MONEY_TOKENS) == {
        "billing", "payment", "payments", "pricing", "invoice", "invoices", "checkout", "stripe", "paddle",
        "paypal", "subscription", "subscriptions", "payout", "payouts", "refund", "refunds",
    }


def test_every_money_word_fires_as_a_directory_and_as_a_file_stem():
    assert diary_rules.MONEY_TOKENS  # a floor: an emptied tuple would pass vacuously
    for token in diary_rules.MONEY_TOKENS:
        assert diary_rules.fired([f"src/{token}/x.py"]) == ("money",), token
        assert diary_rules.fired([f"src/{token}.py"]) == ("money",), token
    assert diary_rules.fired(["src/billingual/x.py"]) == ()  # whole words only


def test_every_rule_is_exercised_by_some_case():
    seen = {rule for cases in CASES.values() for _, want in cases for rule in want}
    assert seen == set(diary_rules.RULES)


def test_code_and_test_are_the_measurement_s_classes():
    assert diary_rules.is_code("src/app/cart.py") and not diary_rules.is_code("tests/test_cart.py")
    assert diary_rules.is_test("tests/test_cart.py") and not diary_rules.is_code("dist/app.min.js")
    assert diary_rules.hotspot_candidate("src/app/cart.py") and not diary_rules.hotspot_candidate("pnpm-lock.yaml")


def test_the_hotspot_candidate_drops_noise_docs_lockfiles_and_config():
    assert diary_rules.hotspot_candidate("src/app/cart.py")
    for path in ("dist/app.min.js", "README.md", "docs/guide.txt", "uv.lock", "config/app.yaml", "CHANGELOG"):
        assert not diary_rules.hotspot_candidate(path), path


def test_unknown_paths_fire_nothing():
    assert diary_rules.fired(None) == () == diary_rules.fired([])
    assert diary_rules.fired(["src/billing/invoice.py"]) == ("money",)  # positive control


def test_fired_comes_back_in_rules_order():
    every = ["CLAUDE.md", "alembic/versions/1.py", "src/billing/x.py", "Dockerfile"]
    assert diary_rules.fired(every) == ("agent", "schema", "money", "deploy")
    assert diary_rules.fired(list(reversed(every))) == diary_rules.fired(every)
    # deps is the one rule that needs the change to carry no code or test file
    assert diary_rules.fired(["uv.lock", "Dockerfile"]) == ("deploy", "deps")


def test_rule_paths_names_the_evidence_of_a_rule():
    paths = ["src/billing/a.py", "doc/billing.md", "README.md", "src/stripe/b.py", "src/billing/a.py"]
    assert diary_rules.rule_paths("money", paths) == ("src/billing/a.py", "src/stripe/b.py")
    assert diary_rules.rule_paths("schema", paths) == ()


def test_deps_evidence_exists_only_for_a_dependency_only_change():
    assert diary_rules.rule_paths("deps", ["uv.lock", "pyproject.toml"]) == ("uv.lock", "pyproject.toml")
    assert diary_rules.rule_paths("deps", ["uv.lock", "src/app.py"]) == ()


def test_a_test_or_a_content_path_is_not_evidence_for_money_schema_or_deploy():
    assert diary_rules.rule_paths("money", ["tests/billing/test_x.py", "blog/pricing-notes.html"]) == ()
    assert diary_rules.rule_paths("schema", ["docs/schema.sql", "tests/migrations/t.py"]) == ()
    assert diary_rules.rule_paths("deploy", ["tests/deploy/x.py", "doc/deploy/a.md"]) == ()


def test_an_unknown_rule_is_an_error_not_an_empty_answer():
    with pytest.raises(KeyError):
        diary_rules.rule_paths("nope", ["a.py"])
