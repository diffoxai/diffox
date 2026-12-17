# tests/test_harness.py
import json

import pytest

from diffox.models import (
    AuditManifest,
    Category,
    Finding,
    IndependenceAttestation,
    Provenance,
    ReviewInput,
    ReviewOutput,
    Severity,
)
from diffox.harness.contract import (
    manifest_to_json,
    review_input_from_json,
    review_output_to_json,
)
from diffox.harness.cli import build_parser, run_review


def _manifest() -> AuditManifest:
    """A fully-populated manifest fixture (shape per Task 26's build_manifest)."""
    return AuditManifest(
        manifest_version="1",
        review_id="r-001",
        input_hashes={"diff": "d0", "file_context": "f0", "spec": "s0"},
        models={
            "finder": "claude-sonnet-5",
            "verify": "claude-opus-4-8",
            "mechanical": "gemini-3.6-flash",
        },
        findings=[
            {
                "id": "F1",
                "file": "m.py",
                "line": 2,
                "severity": "high",
                "category": "correctness",
                "verdict": "plausible",
                "tags": {
                    "cwe": ["CWE-476"],
                    "owasp": [],
                    "owasp_llm": [],
                    "aisvs": [],
                    "eu_ai_act": [],
                },
            }
        ],
        corridor={
            "F1": [
                {
                    "stage": "K0",
                    "passed": True,
                    "reason": "anchor overlaps changed range m.py:1-10",
                    "evidence": [],
                }
            ]
        },
        provenance=Provenance(
            ai_authored=True,
            author_model="claude",
            signals=["commit_trailers: Co-Authored-By: Claude"],
        ),
        independence=IndependenceAttestation(
            author_model="claude",
            reviewer_models=["claude-opus-4-8"],
            independent=False,
            basis="AISVS AC.4.1",
        ),
        content_hash="0" * 64,
    )


def test_review_input_from_json_maps_and_defaults():
    obj = {
        "diff": "@@ -1 +1 @@\n-a\n+b",
        "pr_description": "fix the bug",
        "file_context": {"m.py": "def f(): ..."},
        "commit_messages": ["fix crash"],
        "commit_trailers": ["Co-Authored-By: Claude <noreply@anthropic.com>"],
        "issue_links": ["ISSUE-1"],
        "extra_unknown_key": "ignored",
    }
    ri = review_input_from_json(obj)
    assert isinstance(ri, ReviewInput)
    assert ri.diff == "@@ -1 +1 @@\n-a\n+b"
    assert ri.pr_description == "fix the bug"
    assert ri.file_context == {"m.py": "def f(): ..."}
    assert ri.commit_messages == ["fix crash"]
    assert ri.issue_links == ["ISSUE-1"]
    # G3 ingress: detect_provenance (Task 25) can only ever see trailers via this key.
    assert ri.commit_trailers == ["Co-Authored-By: Claude <noreply@anthropic.com>"]
    # defaults for absent keys
    assert ri.base_file_context == {}
    assert ri.repo_context == {}
    assert ri.agents_md == ""
    assert ri.repo_root is None


def test_review_input_from_json_accepts_alias_keys():
    ri = review_input_from_json({"diff": "d", "description": "alt", "agents": "RULES"})
    assert ri.pr_description == "alt"
    assert ri.agents_md == "RULES"


def test_review_input_from_json_defaults_null_containers():
    # explicit nulls in the JSON must not override defaults with None
    ri = review_input_from_json(
        {"diff": "d", "file_context": None, "commit_messages": None, "commit_trailers": None}
    )
    assert ri.file_context == {}
    assert ri.commit_messages == []
    assert ri.commit_trailers == []


def test_review_input_from_json_rejects_missing_diff():
    # A malformed record must NOT become diff="" -> exit 0, three valid keys, a
    # plausible risk_score and a silent 0-recall PR on the eval path.
    for obj in (
        {},
        {"diff": None, "pr_description": "no diff at all"},
        {"diff": ""},
        {"diff": "   \n  "},
        {"diff": 42},
    ):
        with pytest.raises(ValueError, match="refusing to review an empty change"):
            review_input_from_json(obj)


def test_review_output_to_json_martian_shape_with_fix():
    f = Finding(
        file="m.py",
        line=3,
        claim="off-by-one on loop bound",
        failure_scenario="input=[] -> IndexError",
        severity=Severity.HIGH,
        category=Category.CORRECTNESS,
        fix="--- a/m.py\n+++ b/m.py\n",
    )
    out = ReviewOutput(findings=[f], summary="1 issue found", risk_score=0.6)
    assert review_output_to_json(out) == {
        "comments": [
            {
                "file": "m.py",
                "line": 3,
                # claim AND failure_scenario — see
                # test_description_carries_the_failure_scenario for why.
                "description": "off-by-one on loop bound\n\ninput=[] -> IndexError",
                "severity": "high",
                "fix": "--- a/m.py\n+++ b/m.py\n",
            }
        ],
        "summary": "1 issue found",
        "risk_score": 0.6,
    }


def test_description_carries_the_failure_scenario():
    """The published comment must contain the text the benchmark scored.

    The benchmark's judge shows the adjudicator BOTH fields:

        claim: {finding.claim}
        failure_scenario: {finding.failure_scenario}

    while this serializer used to publish `f.claim` alone. Every number this
    project has reported was therefore computed on strictly more text than the
    product emitted — the measurement was of a comment nobody would have received.

    Closing it in this direction is free: the judge's view does not change, so the
    cached `(claim, golden)` match matrix stays valid. The other direction —
    narrowing the judge to `claim` — would have invalidated every cached verdict
    this project has paid for.

    It is also what the finder is already required to produce: `hunt/lenses.py`
    rejects any finding whose `failure_scenario` is empty, and a measurement of
    unmatched comments located their reviewable value in exactly that field.
    """
    f = Finding(
        file="m.py",
        line=3,
        claim="the retry loop never terminates",
        failure_scenario="a 500 from the upstream keeps `attempts` at 0 forever",
        severity=Severity.HIGH,
        category=Category.CORRECTNESS,
    )

    comment = review_output_to_json(ReviewOutput(findings=[f], summary="", risk_score=0.0))["comments"][0]

    assert comment["description"] == (
        "the retry loop never terminates\n\n"
        "a 500 from the upstream keeps `attempts` at 0 forever"
    )


def test_description_is_the_claim_alone_when_no_scenario_survives():
    """A directly-constructed Finding can carry an empty scenario; the serializer
    must not emit a dangling separator for it."""
    f = Finding(
        file="m.py",
        line=1,
        claim="c",
        failure_scenario="   ",
        severity=Severity.LOW,
        category=Category.PERFORMANCE,
    )

    comment = review_output_to_json(ReviewOutput(findings=[f], summary="", risk_score=0.0))["comments"][0]

    assert comment["description"] == "c"


def test_review_output_omits_fix_when_none():
    f = Finding(
        file="m.py",
        line=1,
        claim="c",
        failure_scenario="s",
        severity=Severity.LOW,
        category=Category.PERFORMANCE,
    )
    out = ReviewOutput(findings=[f], summary="", risk_score=0.0)
    comment = review_output_to_json(out)["comments"][0]
    assert "fix" not in comment
    assert comment == {
        "file": "m.py",
        "line": 1,
        "description": "c\n\ns",
        "severity": "low",
    }


def test_review_output_to_json_ignores_governance_payload():
    # The Martian stdout contract is exactly three keys, manifest or not.
    out = ReviewOutput(
        findings=[],
        summary="s",
        risk_score=0.2,
        manifest=_manifest(),
        provenance=Provenance(ai_authored=True),
    )
    assert review_output_to_json(out) == {"comments": [], "summary": "s", "risk_score": 0.2}


def test_manifest_to_json_returns_none_when_absent():
    assert manifest_to_json(ReviewOutput(findings=[], summary="", risk_score=0.0)) is None


def test_manifest_to_json_is_json_safe_and_lossless():
    out = ReviewOutput(findings=[], summary="", risk_score=0.0, manifest=_manifest())
    payload = manifest_to_json(out)
    assert payload["manifest_version"] == "1"
    assert payload["review_id"] == "r-001"
    assert payload["independence"]["independent"] is False
    assert payload["provenance"]["ai_authored"] is True
    assert payload["findings"][0]["tags"]["cwe"] == ["CWE-476"]
    assert payload["corridor"]["F1"][0]["stage"] == "K0"
    json.dumps(payload)  # no dataclasses / enums survive asdict


def test_manifest_to_json_survives_a_real_build_manifest_payload():
    """The fixture above is hand-built plain JSON, so it cannot prove asdict is
    enough. This pushes a REAL Task 26 manifest — real TaxonomyTags, real
    CorridorStep list, real Provenance/IndependenceAttestation dataclasses —
    through manifest_to_json + json.dumps."""
    from diffox.config import Config
    from diffox.govern.manifest import build_manifest
    from diffox.govern.provenance import attest_independence, detect_provenance
    from diffox.govern.taxonomy import tag_finding
    from diffox.models import Anchor, CorridorStep, Verdict

    config = Config()
    review_input = review_input_from_json(
        {
            "diff": "@@ -1 +1 @@\n-a\n+b",
            "agents_md": "RULES",
            "commit_trailers": ["Co-Authored-By: Claude <noreply@anthropic.com>"],
        }
    )
    finding = tag_finding(
        Finding(
            file="m.py",
            line=3,
            claim="silently swallows the write error",
            failure_scenario="disk full -> success returned",
            severity=Severity.HIGH,
            category=Category.SILENT_FAILURE,
            verdict=Verdict.PLAUSIBLE,
            confidence=0.53,
            lens="silent_failure",
            id="f1",
            anchor=Anchor(existing_code="+b", start_line=3, end_line=3, method="exact"),
            trace=[
                CorridorStep(
                    stage="DEDUP",
                    passed=True,
                    reason="representative of 2 clustered finding(s)",
                    evidence=["dedup: merged f2 (correctness, medium)"],
                ),
                CorridorStep(
                    stage="K0", passed=True, reason="anchor overlaps changed range m.py:1-4"
                ),
            ],
        )
    )
    prov = detect_provenance(review_input)
    att = attest_independence(prov, config)
    manifest = build_manifest("r-real", review_input, [finding], config, prov, att)

    payload = manifest_to_json(
        ReviewOutput(findings=[finding], summary="s", risk_score=0.4, manifest=manifest)
    )
    text = json.dumps(payload, sort_keys=True)

    assert payload["review_id"] == "r-real"
    assert payload["content_hash"] == manifest.content_hash
    assert isinstance(payload["findings"][0]["tags"], dict)
    assert payload["findings"][0]["tags"]["cwe"] == ["CWE-390", "CWE-703"]
    assert payload["findings"][0]["verdict"] == "plausible"
    assert payload["corridor"]["f1"][0]["stage"] == "DEDUP"
    assert payload["corridor"]["f1"][0]["evidence"] == ["dedup: merged f2 (correctness, medium)"]
    assert payload["provenance"]["ai_authored"] is True
    assert isinstance(payload["independence"]["independent"], bool)
    for leaked in ("TaxonomyTags(", "CorridorStep(", "Provenance(", "Severity.", "Verdict."):
        assert leaked not in text


def test_run_review_wires_input_through_review_fn_to_output():
    captured = {}

    def fake_review(review_input, llm, config):
        captured["review_input"] = review_input
        captured["llm"] = llm
        captured["config"] = config
        f = Finding(
            file="x.py",
            line=9,
            claim="race",
            failure_scenario="two writers -> lost update",
            severity=Severity.CRITICAL,
            category=Category.CONCURRENCY,
        )
        return ReviewOutput(findings=[f], summary="ok", risk_score=0.9)

    result = run_review(
        {"diff": "d", "pr_description": "p"},
        review_fn=fake_review,
        llm="LLM_SENTINEL",
        config="CFG_SENTINEL",
    )
    assert captured["review_input"].diff == "d"
    assert captured["review_input"].pr_description == "p"
    assert captured["llm"] == "LLM_SENTINEL"
    assert captured["config"] == "CFG_SENTINEL"
    assert result == {
        "comments": [
            {
                "file": "x.py",
                "line": 9,
                "description": "race\n\ntwo writers -> lost update",
                "severity": "critical",
            }
        ],
        "summary": "ok",
        "risk_score": 0.9,
    }


def test_run_review_writes_manifest_when_path_given(tmp_path):
    out_path = tmp_path / "gov" / "manifest.json"

    def fake_review(review_input, llm, config):
        return ReviewOutput(findings=[], summary="ok", risk_score=0.1, manifest=_manifest())

    result = run_review(
        {"diff": "d"},
        review_fn=fake_review,
        llm=None,
        config=None,
        manifest_path=str(out_path),
    )

    # stdout contract untouched by the opt-in export
    assert set(result) == {"comments", "summary", "risk_score"}

    text = out_path.read_text(encoding="utf-8")
    payload = json.loads(text)
    assert payload["review_id"] == "r-001"
    assert payload["corridor"]["F1"][0]["passed"] is True
    # deterministic serialization: sorted keys, 2-space indent, trailing newline
    assert text == json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    assert text.startswith('{\n  "content_hash"')


def test_run_review_raises_when_manifest_requested_but_missing(tmp_path):
    def fake_review(review_input, llm, config):
        return ReviewOutput(findings=[], summary="", risk_score=0.0)

    with pytest.raises(ValueError, match="no AuditManifest"):
        run_review(
            {"diff": "d"},
            review_fn=fake_review,
            llm=None,
            config=None,
            manifest_path=str(tmp_path / "m.json"),
        )


def test_cli_parser_exposes_optional_manifest_flag():
    parser = build_parser()
    assert parser.parse_args(["review", "pr.json"]).manifest_path is None
    args = parser.parse_args(["review", "pr.json", "--manifest", "out/m.json"])
    assert args.manifest_path == "out/m.json"
    assert args.path == "pr.json"


def test_main_runs_the_cli_end_to_end_with_the_llm_client_patched(tmp_path, monkeypatch, capsys):
    """main() had NO test at all: the lazy import triple (diffox.review,
    diffox.config, diffox.llm.client) was unverified by the suite. Patching
    at the source modules is what proves the lazy imports resolve there."""
    from diffox.harness.cli import main

    pr_path = tmp_path / "pr.json"
    pr_path.write_text(json.dumps({"diff": "@@ -1 +1 @@\n-a\n+b"}), encoding="utf-8")
    manifest_path = tmp_path / "out" / "m.json"

    seen = {}

    class _FakeClient:
        def __init__(self, config):
            seen["config"] = config

    def _fake_review(review_input, llm, config):
        seen["diff"] = review_input.diff
        seen["llm"] = llm
        f = Finding(
            file="m.py",
            line=1,
            claim="c",
            failure_scenario="s",
            severity=Severity.LOW,
            category=Category.PERFORMANCE,
        )
        return ReviewOutput(findings=[f], summary="ok", risk_score=0.25, manifest=_manifest())

    # The CLI builds a RoutingClient over every configured vendor; patch the
    # builder so this test keeps asserting wiring rather than vendor selection.
    monkeypatch.setattr("diffox.harness.cli.build_client", _FakeClient)
    monkeypatch.setattr("diffox.review.review", _fake_review)

    rc = main(["review", str(pr_path), "--manifest", str(manifest_path)])

    assert rc == 0
    assert seen["diff"] == "@@ -1 +1 @@\n-a\n+b"
    assert isinstance(seen["llm"], _FakeClient)
    assert seen["config"].finder_model  # the real Config was constructed by main()

    printed = json.loads(capsys.readouterr().out)
    assert printed == {
        "comments": [{"file": "m.py", "line": 1, "description": "c\n\ns", "severity": "low"}],
        "summary": "ok",
        "risk_score": 0.25,
    }
    assert json.loads(manifest_path.read_text(encoding="utf-8"))["review_id"] == "r-001"
