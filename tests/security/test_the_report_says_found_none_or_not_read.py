"""The report: a kind is `found`, `none` or `not_read` by what its check read, and the items keep a reader's order."""
from __future__ import annotations

import pytest

from diffox.security import agentcfg, report
from diffox.security.agentcfg import AgentHit
from diffox.security.deps import DepItem, DepScan
from diffox.security.secrets import SecretHit, SecretScan, in_test_path


def _dep(name: str, score: float) -> DepItem:
    return DepItem(ecosystem="npm", name=name, version="1.0.0", advisories=("A",), fixed="1.0.1", unfixed=(),
                   max_cvss=score, db_severity=(), dev=False, sources=("package-lock.json",))


def test_every_kept_agent_check_has_a_severity_and_only_those():
    assert set(report.AGENT_SEVERITY) == set(agentcfg.CHECKS)
    assert set(report.AGENT_SEVERITY.values()) <= set(report.SEVERITIES)


def test_nothing_to_read_is_not_read_and_read_with_nothing_is_none():
    nothing = report.assemble(SecretScan(hits=(), files=0, lines=0, env_files=()),
                              DepScan(items=(), packages=0, lockfiles=(), ecosystems=()), [], 0)
    assert [nothing.state(k) for k in report.KINDS] == ["not_read", "not_read", "not_read"]
    clean = report.assemble(SecretScan(hits=(), files=12, lines=300, env_files=()),
                            DepScan(items=(), packages=40, lockfiles=("uv.lock",), ecosystems=("PyPI",)), [], 2)
    assert [clean.state(k) for k in report.KINDS] == ["none", "none", "none"]
    assert clean.worst("dependency") is None


def test_items_come_by_kind_heaviest_first_and_dependencies_keep_the_scanners_order():
    secrets = SecretScan(hits=(SecretHit("b.py", 3, ("aws-access-key-id",), False, "K = AKIA…", "d1"),
                               SecretHit("a.py", 9, ("stripe-live-key",), True, "S = sk_live_…", "d2")),
                         files=2, lines=20, env_files=())
    agent = [AgentHit("M2_remote_server", ".mcp.json", 4, "url"), AgentHit("W1_ai_on_pull_request_target", "w.yml", 3, "on")]
    deps = DepScan(items=(_dep("heavy", 9.8), _dep("light", 4.0)), packages=10, lockfiles=("package-lock.json",),
                   ecosystems=("npm",))
    got = report.assemble(secrets, deps, agent, 2)
    assert [(i.kind, i.severity) for i in got.items] == [
        ("secret", "critical"), ("secret", "high"), ("agent", "high"), ("agent", "info"),
        ("dependency", "critical"), ("dependency", "medium")]
    assert [i.package for i in got.of("dependency")] == ["heavy", "light"]
    assert got.worst("secret") == "critical" and got.state("agent") == "found"


@pytest.mark.parametrize("path,test", [
    ("tests/fixtures/aws.json", True), ("test/aws.py", True), ("spec/requests/api_spec.rb", True), ("docs/s3.md", True),
    ("src/__mocks__/client.js", True), ("examples/deploy.yml", True), ("pkg/s3_test.go", True), ("app/test_upload.py", True),
    ("web/upload.test.ts", True), ("testdata/creds.txt", True),
    ("src/contest/score.py", False), ("latest/config.yml", False), ("attestation/config.json", False),
    ("config/aws.php", False), (".env", False), ("src/testing_utils_prod.py", False), ("doctor/app.py", False),
    ("src/latest_config.json", False), ("contest_keys.py", False), ("pytest_plugin.py", False)])
def test_a_test_path_is_a_directory_or_a_file_named_for_tests_and_not_a_word_that_contains_test(path, test):
    # D7's definition, fixed before the measurement; `contest`, `latest` and `attestation` are not tests.
    assert in_test_path(path) is test


@pytest.mark.parametrize("rules,usable,path,expected", [
    (("aws-access-key-id",), False, "tests/fixtures/aws.json", "low"),
    (("aws-access-key-id",), False, "config/aws.php", "high"),
    (("github-token",), True, "tests/fixtures/gh.json", "critical"),
    (("aws-access-key-id", "github-token"), True, "tests/fixtures/both.json", "critical"),
    (("aws-access-key-id", "slack-webhook"), False, "tests/fixtures/both.json", "high")])
def test_only_an_aws_key_id_alone_in_a_test_path_is_low(rules, usable, path, expected):
    hit = SecretHit(path=path, line=3, rules=rules, usable_alone=usable, masked="k = AKIA…#1a2b3c4d", digest="d")
    assert report.secret_severity(hit) == expected
    scan = SecretScan(hits=(hit,), files=1, lines=10, env_files=())
    got = report.assemble(scan, DepScan(items=(), packages=0, lockfiles=(), ecosystems=()), [], 0)
    assert [i.severity for i in got.of("secret")] == [expected]
