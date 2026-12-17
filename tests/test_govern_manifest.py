# tests/test_govern_manifest.py
import hashlib
import json
from dataclasses import asdict

import pytest

from diffox.config import Config
from diffox.models import (
    Anchor,
    AuditManifest,
    Category,
    CorridorStep,
    Finding,
    IndependenceAttestation,
    Provenance,
    ReviewInput,
    Severity,
    TaxonomyTags,
    Verdict,
)
from diffox.govern.manifest import MANIFEST_VERSION, build_manifest, canonical_json
from diffox.spec.ledger import (
    LEDGER_NOTE_PREFIX,
    MAX_RULE_CHARS,
    MAX_RULES,
    load_spec_ledger,
)


def make_input(diff: str = "@@ -1,2 +1,3 @@\n-a\n+b\n+c") -> ReviewInput:
    return ReviewInput(
        diff=diff,
        pr_description="fix the null deref",
        file_context={"m.py": "def f(x):\n    return x.y\n", "z.py": "Z = 1\n"},
        agents_md="# Rules\n- no bare except\n",
        commit_trailers=["Co-Authored-By: Claude <noreply@anthropic.com>"],
    )


def make_findings(severity: Severity = Severity.HIGH) -> list[Finding]:
    f1 = Finding(
        file="m.py",
        line=2,
        claim="x may be None",
        failure_scenario="f(None) -> AttributeError",
        severity=severity,
        category=Category.CORRECTNESS,
        verdict=Verdict.CONFIRMED,
        confidence=0.82,
        lens="logic",
        id="F1",
        tags=TaxonomyTags(cwe=["CWE-476"], owasp=["A03:2021"], aisvs=["AC.4.1"]),
        trace=[
            CorridorStep(stage="K0", passed=True, reason="in changed range"),
            CorridorStep(
                stage="K1",
                passed=True,
                reason="grounded in AST",
                evidence=["m.py:2 return x.y"],
            ),
        ],
    )
    f2 = Finding(
        file="z.py",
        line=1,
        claim="constant shadows import",
        failure_scenario="import z; z.Z -> wrong value",
        severity=Severity.LOW,
        category=Category.CORRECTNESS,
        verdict=Verdict.PLAUSIBLE,
        id="F2",
    )
    return [f1, f2]


def make_prov() -> Provenance:
    return Provenance(
        ai_authored=True,
        author_model="claude",
        signals=["commit_trailers: Co-Authored-By: Claude"],
    )


def make_att() -> IndependenceAttestation:
    return IndependenceAttestation(
        author_model="claude",
        reviewer_models=["claude-sonnet-5", "claude-opus-4-8", "claude-haiku-4-5"],
        independent=False,
        basis="AISVS AC.4.1/AC.8: author model matches reviewer model.",
    )


def build(**overrides) -> AuditManifest:
    kwargs = dict(
        review_id="r-001",
        review_input=make_input(),
        findings=make_findings(),
        config=Config(),
        prov=make_prov(),
        att=make_att(),
    )
    kwargs.update(overrides)
    return build_manifest(**kwargs)


def recompute(manifest: AuditManifest) -> str:
    payload = asdict(manifest)
    payload.pop("content_hash")
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


# ---- canonical_json ----

def test_a_twenty_two_record_names_no_engine_and_the_three_seats_config_holds():
    """"22" (`MANIFEST_VERSION`'s own comment): `Config.pipeline` and the lens engine's other settings left `Config` on
    2026-11-25 (step 6b-5), so the `policy` block names no engine — the look is the one — and `models` names the finder,
    mechanical and verify seats, where a twenty-one record also named a second finder, a dedup model, a judgment seat and
    the repository check's two models. LITERAL ON PURPOSE, as the version in the test below is: a record's schema moving
    is a conscious edit here. POSITIVE CONTROL: the policy records a setting the look reads, so the absence is not an
    empty block's."""
    m = build()
    assert m.policy["finder_model"] == Config().finder_model, "POSITIVE CONTROL: the policy is recorded"
    assert "pipeline" not in m.policy
    assert set(m.models) == {"finder", "mechanical", "verify"}


def test_a_twenty_four_record_holds_no_rendering_budget():
    """"24" (`MANIFEST_VERSION`'s own comment): `max_context_chars`, `max_dependency_chars`, `file_window_radius` and
    `max_graph_callers` sized the lens engine's rendered prefix, nothing read them after 2026-11-25, and they left `Config`
    on 2026-12-03. `policy` is `vars(config)`, so it holds none of them. POSITIVE CONTROL: a setting `Config` still holds
    beside them in the source, `use_repo_graph`, is recorded, so the absence is not an empty block's."""
    m = build()
    assert m.policy["use_repo_graph"] is Config().use_repo_graph, "POSITIVE CONTROL: the policy is recorded"
    gone = {"max_context_chars", "max_dependency_chars", "file_window_radius", "max_graph_callers"}
    assert not gone & set(m.policy), sorted(gone & set(m.policy))
    assert not any(hasattr(Config(), name) for name in gone)

def test_canonical_json_sorted_compact_and_unicode_preserving():
    s = canonical_json({"b": 1, "a": {"d": 2, "c": [1, 2]}, "ü": "ö"})
    assert s == '{"a":{"c":[1,2],"d":2},"b":1,"ü":"ö"}'
    assert json.loads(s)["a"]["d"] == 2


def test_canonical_json_key_order_independent():
    assert canonical_json({"x": 1, "y": 2}) == canonical_json({"y": 2, "x": 1})


# ---- manifest content ----

def test_manifest_structure_and_input_hashes():
    m = build()
    assert isinstance(m, AuditManifest)
    # PINNED TO THE LITERAL on purpose, unlike the governance test's derived check:
    # this is the schema's own test, and a version bump must be a conscious edit here
    # rather than something the constant carries silently. "2" added the `policy` block,
    # "3" the `funnel` one, "4" fixed `after_corridor`'s meaning inside it (see
    # `MANIFEST_VERSION`'s own comment) and added `dedup_absorbed`, "5" added `stages` (per-stage entered/killed),
    # "6" added `coverage` (see `test_the_funnel_records_which_changed_files_got_attention`),
    # "7" fixed four fields inside those two blocks (see `MANIFEST_VERSION`),
    # "8" added `spec_source` and `spec_rules` (see
    # `test_the_funnel_records_the_spec_source_and_rule_count`), "9" added
    # `context_delivery`, "10" added `corridor_failures` (see
    # `test_the_funnel_files_a_corridor_loss_apart_from_the_lens_failures`), "11" added
    # `anchor_methods`, the two spec hashes and `coverage.items` (see
    # `test_the_funnel_records_how_every_finding_was_anchored`,
    # `test_two_specs_with_one_rule_count_and_different_text_hash_differently` and
    # `test_coverage_names_the_changed_file_that_got_nothing`), "12" added
    # `grammar_missing` (see `test_the_funnel_names_a_grammar_the_review_could_not_load`), "13" added `sensitivity` and
    # `selector`, "14" added `intent` (see `tests/test_the_intent_is_in_the_record.py`), "15" added `repo_check` and
    # counts its refutation `rescued`, "16" added `units` and `unread_files` (see
    # `test_the_funnel_says_how_many_units_a_lite_review_read_and_which_files_it_did_not`), "17" added `dead_unit_files`
    # (see `test_the_funnel_names_the_files_of_each_dead_unit`), "18" added `spec_commit`, "19" counts a `REPO_CHECK`
    # refutation `killed`, its finding no longer published, "20" added `review_md_source`, `review_md_sha256` and the
    # `review_md` input hash, "21" writes `rules_sha256` as `None`
    # (see `test_the_rules_hash_is_none_whatever_the_changed_files`), "22" names no engine in
    # `policy` and three seats in `models` (see
    # `test_a_twenty_two_record_names_no_engine_and_the_three_seats_config_holds`), "23" writes `dedup_absorbed` and
    # `stages` as `None` (see `test_the_stages_the_look_never_runs_are_recorded_as_none`), "24" drops the four rendering
    # budgets from `policy` (see `test_a_twenty_four_record_holds_no_rendering_budget`), "25" added `leads` (see
    # `test_the_funnel_says_what_bounded_the_leads`).
    assert m.manifest_version == MANIFEST_VERSION == "25"
    assert m.review_id == "r-001"
    ri = make_input()
    assert m.input_hashes == {
        "diff": hashlib.sha256(ri.diff.encode("utf-8")).hexdigest(),
        "file_context": hashlib.sha256(
            canonical_json(ri.file_context).encode("utf-8")
        ).hexdigest(),
        "base_file_context": hashlib.sha256(
            canonical_json(ri.base_file_context).encode("utf-8")
        ).hexdigest(),
        "spec": hashlib.sha256(ri.agents_md.encode("utf-8")).hexdigest(),
        # The review instructions reach the look's task text as the spec does.
        "review_md": hashlib.sha256(ri.review_md.encode("utf-8")).hexdigest(),
        # The git-derived context reaches every finder prompt via the `## GIT`
        # section of the cache prefix, so it must reach the record too: two repos
        # with identical worktrees but different history produced different prompts
        # and, before this, an identical review_id.
        "git_context": hashlib.sha256(
            canonical_json(
                {"blame": {}, "file_history": {}, "prior_pr_comments": []}
            ).encode("utf-8")
        ).hexdigest(),
        "commit_trailers": hashlib.sha256(
            canonical_json(ri.commit_trailers).encode("utf-8")
        ).hexdigest(),
    }
    # DERIVED from the config, never spelled out: hard-coding the ids made this fail on
    # both model moves for a reason unrelated to it.
    #
    # 🔴 AND THE SET IS DERIVED TOO, WHICH IS WHAT THIS USED TO GET WRONG. The assertion
    # named `finder`, `verify` and `mechanical` — three of the six `*_model` fields
    # `Config` carries — so a run on a different second-opinion model recorded a `models`
    # block that did not mention it, while the `policy` block beside it did. One
    # artifact, disagreeing with itself, on the field that answers "who reviewed".
    #
    # The judge is the one deliberate absence, for `policy`'s reason: it SCORES the arm
    # afterwards and no path from `review()` reaches it, so naming it would claim a
    # participant the run never had.
    cfg = Config()
    from diffox.arms import _SCORES_AFTERWARDS, model_fields
    expected = {n[: -len("_model")]: getattr(cfg, n)
                for n in model_fields(Config) if n not in _SCORES_AFTERWARDS}
    assert m.models == expected
    assert set(m.models) >= {"finder", "verify", "mechanical"}, "a stage stopped being stamped"
    assert "judge" not in m.models
    # The INTERSECTION, not the whole exclusion set: `_SCORES_AFTERWARDS` also names
    # `judge_models` (plural), which is not a `*_model` field at all — so subtracting its
    # length claims a field that was never there. Caught by this assertion on its first
    # run, which is the only reason it is written this way.
    assert len(m.models) == len(set(model_fields(Config)) - _SCORES_AFTERWARDS)
    assert m.provenance == make_prov()
    assert m.independence == make_att()


def test_manifest_findings_are_compact_dicts_with_tags():
    m = build()
    assert m.findings[0] == {
        "id": "F1",
        "file": "m.py",
        "line": 2,
        "severity": "high",
        "category": "correctness",
        "verdict": "confirmed",
        # The attention-budget disposition. Absent, one diff reviewed at budget 5,
        # 1 and 0 emitted byte-identical manifests while publishing 3, 1 and 0
        # findings — the record could not say whether anything reached a human.
        "published": False,
        # WHICH STANDARD applied. Two rows reading verdict "confirmed" can now mean
        # a defect K3 walked an execution for, or a discrepancy KQ verified the
        # second span of; a record that cannot tell them apart claims a uniformity
        # the corridor stopped providing.
        "evidence_class": "defect",
        "tags": {
            "cwe": ["CWE-476"],
            "owasp": ["A03:2021"],
            "owasp_llm": [],
            "aisvs": ["AC.4.1"],
            "eu_ai_act": [],
        },
    }
    assert m.findings[1]["verdict"] == "plausible"
    assert m.findings[1]["tags"]["cwe"] == []


def test_manifest_corridor_holds_every_step():
    m = build()
    assert set(m.corridor) == {"F1", "F2"}
    assert m.corridor["F1"] == [
        {"stage": "K0", "passed": True, "reason": "in changed range", "evidence": []},
        {
            "stage": "K1",
            "passed": True,
            "reason": "grounded in AST",
            "evidence": ["m.py:2 return x.y"],
        },
    ]
    assert m.corridor["F2"] == []


# ---- integrity preconditions ----

def test_duplicate_finding_ids_are_rejected():
    # The corridor map is keyed by id; a collision would silently discard a trace.
    dupes = make_findings()
    dupes[1].id = "F1"
    with pytest.raises(ValueError, match="duplicate finding id"):
        build(findings=dupes)


def test_empty_finding_id_is_rejected():
    bad = make_findings()
    bad[1].id = ""
    with pytest.raises(ValueError, match="empty finding id"):
        build(findings=bad)


# ---- determinism ----

def test_content_hash_is_byte_stable_across_separate_calls():
    a = build()
    b = build()
    assert a.content_hash == b.content_hash
    assert len(a.content_hash) == 64


def test_content_hash_excludes_itself():
    m = build()
    assert m.content_hash == recompute(m)
    # no self-reference paradox: the hashed payload must not contain content_hash
    payload = asdict(m)
    payload.pop("content_hash")
    assert "content_hash" not in canonical_json(payload)


def test_changing_a_finding_severity_changes_the_hash():
    base = build()
    changed = build(findings=make_findings(severity=Severity.CRITICAL))
    assert changed.content_hash != base.content_hash


def test_changing_the_diff_changes_the_hash():
    base = build()
    changed = build(review_input=make_input(diff="@@ -1 +1 @@\n-a\n+z"))
    assert changed.content_hash != base.content_hash


def test_changing_a_model_id_changes_the_hash():
    base = build()
    changed = build(config=Config(finder_model="claude-haiku-4-5"))
    assert changed.content_hash != base.content_hash


def test_changing_review_id_or_provenance_changes_the_hash():
    base = build()
    assert build(review_id="r-002").content_hash != base.content_hash
    other_prov = Provenance(ai_authored=None, author_model=None, signals=[])
    assert build(prov=other_prov).content_hash != base.content_hash


def test_no_timestamp_leaks_into_hashed_content():
    m = build()
    payload = asdict(m)
    payload.pop("content_hash")
    blob = canonical_json(payload)
    for token in ("2026-", "timestamp", "generated_at", "created_at"):
        assert token not in blob


# --- the hash must cover everything the manifest reports ----------------------
#
# A manifest that hashes a SUBSET of what it reports is worse than one with no
# hash at all: it certifies a record it did not actually cover, so a reader who
# verifies the hash is misled about exactly the fields an attacker would target.
# `independence` is the sharpest of them — it is the machine-checkable AISVS
# AC.4.1 claim a buyer's compliance function may rely on.


def _sensitivity_fixture():
    from diffox.govern.provenance import attest_independence, detect_provenance
    from diffox.govern.taxonomy import tag_finding

    review_input = ReviewInput(
        diff="@@ -1 +1 @@\n-a\n+b",
        pr_description="p",
        agents_md="RULES",
        file_context={"m.py": "x\n"},
        base_file_context={"m.py": "y\n"},
        commit_trailers=["Co-Authored-By: Claude <noreply@anthropic.com>"],
    )
    finding = tag_finding(
        Finding(
            file="m.py", line=3, claim="c", failure_scenario="s",
            severity=Severity.HIGH, category=Category.SILENT_FAILURE,
            verdict=Verdict.PLAUSIBLE, lens="silent_failure", id="f1",
            anchor=Anchor(existing_code="+b", start_line=3, end_line=3, method="exact"),
            trace=[CorridorStep(stage="K0", passed=True, reason="overlaps m.py:1-4")],
        )
    )
    # The FINDER is Claude here, not the judge: the judge does not read the code and
    # is excluded from the reviewer set, so `Config()` on the shipped seat attests
    # this Claude-authored input as INDEPENDENT — and the `att.independent` row below
    # needs a fixture whose real value is False for its mutation to be a mutation.
    config = Config(finder_model="claude-opus-4-8")
    prov = detect_provenance(review_input)
    att = attest_independence(prov, config)
    return review_input, [finding], config, prov, att


@pytest.mark.parametrize(
    "target,attr,value",
    [
        ("config", "finder_model", "other-model"),
        ("config", "verify_model", "other-model"),
        ("config", "mechanical_model", "other-model"),
        ("finding", "severity", Severity.LOW),
        ("finding", "verdict", Verdict.REFUTED),
        ("finding", "line", 99),
        ("prov", "ai_authored", None),
        ("prov", "author_model", "gpt"),
        ("prov", "signals", ["forged"]),
        # `independent` must flip AWAY from the fixture's real value; the fixture
        # names Claude as author and Claude models as reviewers, so it starts False.
        ("att", "independent", True),
        ("att", "basis", "TAMPERED"),
        ("att", "author_model", "someone-else"),
        ("att", "reviewer_models", ["only-one"]),
    ],
)
def test_mutating_any_reported_field_changes_the_content_hash(target, attr, value):
    baseline = build_manifest("r-1", *_sensitivity_fixture()).content_hash

    review_input, findings, config, prov, att = _sensitivity_fixture()
    obj = {"config": config, "finding": findings[0], "prov": prov, "att": att}[target]
    assert getattr(obj, attr) != value, "fixture must actually change for this to test anything"
    setattr(obj, attr, value)

    assert build_manifest("r-1", review_input, findings, config, prov, att).content_hash != baseline


@pytest.mark.parametrize("attr,value", [("diff", "@@ -1 +1 @@\n-a\n+c"), ("agents_md", "OTHER")])
def test_mutating_a_hashed_input_changes_the_content_hash(attr, value):
    baseline = build_manifest("r-1", *_sensitivity_fixture()).content_hash
    review_input, findings, config, prov, att = _sensitivity_fixture()
    setattr(review_input, attr, value)
    assert build_manifest("r-1", review_input, findings, config, prov, att).content_hash != baseline


def test_file_context_insertion_order_does_not_change_the_hash():
    a_ri, a_f, a_c, a_p, a_a = _sensitivity_fixture()
    a_ri.file_context = {"z.py": "1\n", "m.py": "x\n"}
    b_ri, b_f, b_c, b_p, b_a = _sensitivity_fixture()
    b_ri.file_context = {"m.py": "x\n", "z.py": "1\n"}
    assert (
        build_manifest("r", a_ri, a_f, a_c, a_p, a_a).content_hash
        == build_manifest("r", b_ri, b_f, b_c, b_p, b_a).content_hash
    )


# ---- funnel: an empty review must say WHICH empty it was ----

def test_funnel_separates_a_clean_review_from_a_dead_pipeline():
    """The whole point of the block: `findings: []` has two opposite causes.

    Before the funnel these two manifests were byte-identical apart from their ids —
    same empty `findings`, same empty `corridor`, same `policy`. One is a diff with no
    defects; the other is thirteen lens calls that all raised. A governance record that
    cannot separate them is what let three of this repo's own dogfood commits report
    "0 findings" with no way to check.
    """
    lenses = [f"lens{i}" for i in range(13)]

    clean = build(findings=[], published=[],
                  lens_yields={k: 0 for k in lenses}, lens_failures=[])
    dead = build(findings=[], published=[],
                 lens_yields={}, lens_failures=[(k, "429 exhausted") for k in lenses])

    # Identical where it used to matter...
    assert clean.findings == dead.findings == []
    assert clean.corridor == dead.corridor == {}
    # ...and different where it now does.
    assert clean.funnel["lenses_run"] == 13
    assert clean.funnel["raw_candidates"] == 0
    assert clean.funnel["lens_failures"] == []
    assert dead.funnel["lenses_run"] == 0
    assert len(dead.funnel["lens_failures"]) == 13
    # The failure REASON survives, not just a count: "which lens and what did it say"
    # is what turns a zero into a diagnosis.
    assert dead.funnel["lens_failures"][0] == ["lens0", "429 exhausted"]
    # And the difference reaches the content hash, so the two runs are not one record.
    assert clean.content_hash != dead.content_hash


def test_funnel_reports_none_not_zero_when_the_caller_stays_silent():
    """An unreported count must not read as a measured zero.

    This is the defect class the repo has paid for most often — an absent key read as a
    value. `build_manifest`'s funnel arguments are all optional so existing callers keep
    working, which makes the honest default load-bearing: a tool that never passed
    `lens_yields` must not produce a record claiming the finder ran zero lenses.
    """
    m = build()  # no funnel arguments at all
    # EVERY KEY IS CLASSIFIED, so a field added to the funnel cannot slip past this
    # test by simply not being listed. The first version named six keys by hand and
    # `anchor_methods` was added beside them without a word — the same shape as the
    # test that named a claim about a LINE with a search over a FILE.
    always_measured = {
        # Derived from `findings`, which `build_manifest` requires. A silent caller
        # still measured these, so `None` here would be the lie, not the zero.
        "published", "redrew", "anchor_methods",
    }
    # `after_corridor`, `dedup_absorbed` and `stages` fall to the last branch below: `None` on every review since
    # manifest "23", the stages they counted having gone with the lens engine. Their presence is asserted at the end.
    from_review_input = {
        # Derived from the required `review_input`: `None` means "this review had no
        # spec", never "nobody said". Their own tests below pin what they carry.
        "spec_source", "spec_rules", "spec_sha256", "rules_sha256",
    }
    for key, value in m.funnel.items():
        if key in always_measured:
            assert value is not None, f"{key} is derived and must not be None"
        elif key in from_review_input:
            continue
        else:
            assert value is None, f"{key}: an unreported count read as {value!r}"
    assert always_measured | from_review_input | {"after_corridor", "dedup_absorbed", "stages"} <= set(m.funnel), \
        "a key was renamed"
    # The counts derivable from arguments that WERE passed stay real numbers.
    assert m.funnel["published"] == 0  # `published=None` -> nothing reached a human
    assert m.funnel["redrew"] is False


def test_the_funnel_names_a_grammar_the_review_could_not_load():
    """Three values, because two collapse the one distinction this field exists for.

    `None` is a caller that never asked (the silent-caller test above pins it), `[]` is
    every grammar this review needed having loaded, and a name is a language whose files
    went through CHANGED SYMBOLS, BLAST RADIUS and the detectors as if they had nothing
    in them. The hosted worker wrote records in which the last two were one value from
    2026-08-31 to 2026-09-21 (`tests/context/test_a_missing_grammar_is_named.py`).
    """
    assert build(grammar_missing=["python"]).funnel["grammar_missing"] == ["python"]
    assert build(grammar_missing=[]).funnel["grammar_missing"] == []


def test_the_funnel_says_how_many_units_a_lite_review_read_and_which_files_it_did_not():
    """The lite pipeline reads the change in units, at most a ceiling of them (`lite/units.py`), and the files past it
    are NAMED: a review that says it read a change must be able to say which files it did not. `None` on both for a
    review that read no units — every lens review — which the silent-caller test above holds."""
    m = build(units=24, unread_files=["z/a.py", "z/b.py"])
    assert (m.funnel["units"], m.funnel["unread_files"]) == (24, ["z/a.py", "z/b.py"])
    assert build(units=3, unread_files=[]).funnel["unread_files"] == [], "every file read is a measured empty list"
    assert m.content_hash != build(units=24, unread_files=[]).content_hash, "and it reaches the record's hash"


def test_the_funnel_names_the_files_of_each_dead_unit():
    """A dead lite unit is in `lens_failures` under its working name, `lite unit <i>`; what a reader is told is which
    FILES could not be read, so the record keeps them, keyed by that label. `{}` is a lite review that lost no unit —
    measured — and `None` a review that reads no units, which the silent-caller test above holds."""
    m = build(lens_failures=[("lite unit 1", "ValueError: boom")], dead_unit_files={"lite unit 1": ["a.py", "b.py"]})
    assert m.funnel["dead_unit_files"] == {"lite unit 1": ["a.py", "b.py"]}
    assert build(dead_unit_files={}).funnel["dead_unit_files"] == {}, "no unit lost is a measured empty record"
    assert m.content_hash != build(lens_failures=[("lite unit 1", "ValueError: boom")],
                                   dead_unit_files={"lite unit 1": ["a.py"]}).content_hash, "and it reaches the hash"

def test_the_funnel_says_what_bounded_the_leads():
    """A look sent no leads reads `items` 0 whether none were found, its names were too many to search, or the stage's
    deadline cut it (manifest "25"): the record keeps which, and each reaches the hash. `None` is a silent caller, which
    the silent-caller test above holds."""
    found_none = {"items": 0, "unsearched": [], "cut": False}
    cut = {"items": 0, "unsearched": [], "cut": True}
    too_many = {"items": 0, "unsearched": ["R1"], "cut": False}
    built = [build(leads=x) for x in (found_none, cut, too_many)]
    assert [m.funnel["leads"] for m in built] == [found_none, cut, too_many]
    assert len({m.content_hash for m in built}) == 3, "and each reaches the hash"


def test_the_funnel_files_a_corridor_loss_apart_from_the_lens_failures():
    """A dead K1 CALL is not a dead lens, and the record must not merge them.

    These pairs used to ride in `lens_failures`, so a review whose every lens ran and
    whose corridor lost a wave to a 502 left an artifact claiming a lens casualty
    nobody could name — and the artifact is the only thing that outlives the run.
    Two columns, so a reader can tell which half of the pipeline went down.
    """
    m = build(lens_failures=[],
              corridor_failures=[("verify_corridor", "RuntimeError: HTTP 502")])

    assert m.funnel["lens_failures"] == [], "no lens died on this run"
    assert m.funnel["corridor_failures"] == [["verify_corridor",
                                              "RuntimeError: HTTP 502"]]


def test_the_funnel_records_the_spec_source_and_rule_count():
    """"we read their pointer file" and "the customer has no spec" are two rows.

    The first spec name a repository carries is often a POINTER at the real spec, so
    the ledger was handed a path string and parsed nothing out of it — and from the
    artifact alone that was indistinguishable from a repo carrying no spec at all. The
    name is what the count cannot say: `spec_rules: 0` does not name the file that
    produced none, and once a pointer has been followed the name is in neither entry of
    `_SPEC_FILES` and is recoverable from nothing downstream.
    """
    pointer = make_input()
    pointer.agents_md = "@AI-RULES.md\n"
    pointer.agents_md_source = "CLAUDE.md"
    m = build(review_input=pointer)
    assert m.funnel["spec_source"] == "CLAUDE.md"
    # A MEASURED zero, not an absent one: the ledger read this text and found no
    # obligation in it, which is exactly what a one-line pointer looks like.
    assert m.funnel["spec_rules"] == 0

    followed = make_input()
    followed.agents_md = "Reviewers MUST report unchecked errors.\n"
    followed.agents_md_source = "AI-RULES.md"
    real = build(review_input=followed)
    assert real.funnel["spec_source"] == "AI-RULES.md"
    assert real.funnel["spec_rules"] == 1


def test_the_funnel_does_not_count_the_ledgers_cap_note_as_a_rule():
    """The `[diffox ledger] …` line is a parser note, not one of the customer's rules.

    `_dedupe_and_cap` appends it INTO the list the ledger returns whenever `MAX_RULES`
    or `MAX_RULE_CHARS` fires, and `spec_conditions` pops it before numbering — so a
    funnel counting the raw length would be the one reader in the tree that calls the
    note a rule, and would over-report by one for exactly the big specs where the count
    is worth having.

    Both caps are exercised, because they are two independent doors to the same note.
    """
    over_long = make_input()
    over_long.agents_md = "Reviewers MUST " + "x" * (MAX_RULE_CHARS + 1) + ".\n"
    over_long.agents_md_source = "CLAUDE.md"
    # The note IS present, so this fixture really trips the cap it claims to.
    assert load_spec_ledger(over_long).rules[-1].startswith(LEDGER_NOTE_PREFIX)
    assert build(review_input=over_long).funnel["spec_rules"] == 1

    too_many = make_input()
    too_many.agents_md = "\n".join(
        f"- Rule {i} MUST hold." for i in range(MAX_RULES + 10)
    )
    # Both fixtures name the same file on purpose: WHICH name the source carries is not
    # what this test is about.
    too_many.agents_md_source = "CLAUDE.md"
    assert load_spec_ledger(too_many).rules[-1].startswith(LEDGER_NOTE_PREFIX)
    # What the lenses are handed is MAX_RULES rules and a note about the rest.
    assert build(review_input=too_many).funnel["spec_rules"] == MAX_RULES


def test_the_funnel_says_None_and_not_zero_when_no_spec_was_sought():
    """`0` would claim the ledger read the customer's rules and found none.

    The pair the record must keep apart is "asked and got nothing" from "never asked",
    and this repository has paid for that substitution more than for any other.
    """
    silent = make_input()
    silent.agents_md = ""
    silent.agents_md_source = None
    m = build(review_input=silent)
    assert m.funnel["spec_source"] is None
    assert m.funnel["spec_rules"] is None


def test_funnel_counts_the_three_stages_of_the_real_funnel():
    """raw -> published, the shape every cost table in this repo uses: `raw_candidates` sums the per-lens yields, what
    the finder emitted. `after_corridor` stood between them, the set the corridor ruled on, until the corridor went with
    the lens engine (manifest "23": `None`, `test_the_stages_the_look_never_runs_are_recorded_as_none`)."""
    findings = make_findings()
    m = build(findings=findings, published=findings[:1],
              lens_yields={"logic": 5, "concurrency": 4, "api": 3},
              lens_failures=[], finder_drops=[("logic", "schema", 2)], redrew=True)
    assert m.funnel["lenses_run"] == 3
    assert m.funnel["raw_candidates"] == 12          # 5 + 4 + 3, pre-dedup
    assert m.funnel["published"] == 1
    assert m.funnel["finder_drops"] == [["logic", "schema", 2]]
    assert m.funnel["redrew"] is True


def test_the_stages_the_look_never_runs_are_recorded_as_none():
    """`after_corridor`, `dedup_absorbed` and `stages` counted what the corridor ruled on and the trace steps dedup and the
    corridor stamped, and both went with the lens engine on 2026-11-24: a count, a `0` and a `[]` said "the stage ran"
    about a stage that never ran (`MANIFEST_VERSION` "23"). DISCRIMINATING: the findings carry traces of the stored
    shape, a dedup loser among them, so a record that still counted them would write `1`, `1` and a stage list here,
    not `None`. POSITIVE CONTROL: the look's own yield, which the stage row on a pull request reads, is recorded."""
    loser, kept = make_findings()
    loser.trace = [CorridorStep(stage="DEDUP", passed=False, reason="absorbed by F2")]
    kept.trace = [CorridorStep(stage="DEDUP", passed=True, reason=""), CorridorStep(stage="K0", passed=True, reason="")]
    m = build_manifest("r-1", make_input(), [loser, kept], Config(), make_prov(), make_att(), [kept],
                       lens_yields={"look": 2})
    assert kept.trace and loser.trace, "control: both findings carry trace steps a counter could have read"
    assert m.funnel["dedup_absorbed"] is None
    assert m.funnel["stages"] is None
    assert m.funnel["after_corridor"] is None
    assert m.funnel["raw_candidates"] == 2, "POSITIVE CONTROL: the look's own yield is still recorded"


def test_the_funnel_records_which_changed_files_got_attention():
    """83.8% of changed files receive zero anchored findings and 9 of 16 resolvable
    never-produced goldens live in one of them. That is the metric Layer 2 is judged on
    and no artifact records it."""
    f = make_findings()[0]
    f.file = "a.py"
    f.anchor = Anchor(existing_code="x = 1", start_line=3, end_line=3)

    m = build_manifest("r-1", make_input(), [f], Config(), make_prov(),
                       make_att(), [f],
                       changed_files=["a.py", "b.py", "c.py"])

    cov = m.funnel["coverage"]
    assert cov["changed_files"] == 3
    assert cov["files_with_findings"] == 1


def test_an_unanchored_finding_does_not_count_as_coverage():
    """`anchor.start_line == 0` is the sentinel for never-positioned (report.py:110). A
    finding that names a file without finding a place in it is precisely the case the
    coverage sweep exists to convert, so counting it as covered would hide the gap the
    metric is for."""
    f = make_findings()[0]
    f.file = "a.py"
    f.anchor = Anchor(existing_code="x = 1", start_line=0, end_line=0)

    m = build_manifest("r-1", make_input(), [f], Config(), make_prov(),
                       make_att(), [f], changed_files=["a.py"])

    assert m.funnel["coverage"]["changed_files"] == 1
    assert m.funnel["coverage"]["files_with_findings"] == 0


def test_coverage_is_None_when_the_caller_did_not_say_what_changed():
    """Zero covered files out of a known N is a measurement; out of an unknown N it is
    not. Writing 0/0 would turn a missing measurement into a measured value."""
    m = build_manifest("r-1", make_input(), [], Config(), make_prov(),
                       make_att(), [])

    assert m.funnel["coverage"] is None


def test_an_unanchored_finding_still_does_not_cover_its_file():
    """The rule that survives from the old exclusion: coverage means ANCHORED. A finding
    that names a file without finding a position in it is not attention on that file,
    absorbed or not — otherwise `files_with_findings` would count the finder's guesses."""
    unanchored = Finding(
        file="a.py", line=1, claim="off-by-one reads past the end",
        failure_scenario="loop reads one element past the array",
        severity=Severity.HIGH, category=Category.CORRECTNESS, id="W1",
    )
    m = build_manifest("r-1", make_input(), [unanchored], Config(), make_prov(),
                       make_att(), [unanchored], changed_files=["a.py"])

    assert m.funnel["coverage"]["files_with_findings"] == 0






# --- what reached a lens, as opposed to what was collected ---------------------


def test_a_review_whose_context_was_never_measured_records_None_and_not_an_empty_answer():
    """The funnel's own rule, applied to the newest field: a caller that stayed silent
    has not told us the whole prefix was delivered. `{}` would be a measurement."""
    m = build_manifest("r-silent", make_input(), [], Config(), make_prov(), make_att())
    assert m.funnel["context_delivery"] is None


# ---- v11: how a finding got its position, and what the rules said ------------


def test_the_funnel_records_how_every_finding_was_anchored():
    """`Anchor.method` existed for months and only an eval tool recorded it.

    Counted 2026-09-15: the field was present on 108 of 2851 stored runs, so "how
    often does the deterministic ladder fail on the shipped finder seat" could not be
    answered without buying an arm — while an unanchored finding is killed by K0, i.e.
    a recall loss nobody could size.
    """
    findings = make_findings()
    findings[0].anchor = Anchor(existing_code="x", start_line=2, end_line=2,
                                method="exact")
    findings[1].anchor = Anchor(existing_code="y", start_line=0, end_line=0,
                                method="unanchored")
    m = build(findings=findings)
    assert m.funnel["anchor_methods"]["methods"] == {"exact": 1, "unanchored": 1}
    assert m.funnel["anchor_methods"]["relocated"] == 0


def test_a_finding_with_no_anchor_at_all_is_named_rather_than_dropped():
    """`no-anchor` and `unanchored` are two different failures: one never produced an
    anchor object, the other produced one the ladder could not place."""
    m = build()  # the fixture's findings carry no anchor
    assert m.funnel["anchor_methods"]["methods"] == {"no-anchor": len(make_findings())}


def test_the_funnel_counts_an_anchor_that_had_to_be_re_filed():
    """`relocate_across_files` saves a finding that would otherwise be unanchored, so
    without this count the arm's whole yield is invisible: the findings it rescues
    appear in every other number as if they had always been fine."""
    findings = make_findings()
    findings[0].anchor = Anchor(existing_code="x", start_line=2, end_line=2,
                                method="exact", relocated_from="other.py")
    m = build(findings=findings)
    assert m.funnel["anchor_methods"]["relocated"] == 1


def test_two_specs_with_one_rule_count_and_different_text_hash_differently():
    """`spec_rules` counts and `spec_source` names; neither sees the TEXT.

    The rules are input to every lens, so this is the configuration most able to move
    a result while looking unchanged in the record.
    """
    a = build(review_input=make_input()).funnel["spec_sha256"]
    other = make_input()
    other.agents_md = "# Rules\n- always bare except\n"   # same shape, opposite rule
    b = build(review_input=other).funnel["spec_sha256"]
    assert a and b and a != b


def test_a_review_with_no_spec_hashes_to_None_not_to_the_empty_string():
    """An absent spec and an empty one are two different claims."""
    ri = make_input()
    ri.agents_md = ""
    assert build(review_input=ri).funnel["spec_sha256"] is None


def test_an_unnamed_spec_source_does_not_hash_like_an_empty_one():
    """The same argument as the test above, one field over — and the field where the
    paragraph in `_spec_hashes` was written and then broken two lines below it.

    `agents_md_source or ""` sent an ABSENT source and an EMPTY one into the same
    digest, so the record could no longer separate "this text came from no file" from
    "this text came from a file with no name", while `_spec_record` kept reporting the
    two differently.
    """
    absent = make_input()
    absent.agents_md_source = None
    named_empty = make_input()
    named_empty.agents_md_source = ""
    assert absent.agents_md == named_empty.agents_md, "only the SOURCE may differ here"

    a = build(review_input=absent).funnel["spec_sha256"]
    b = build(review_input=named_empty).funnel["spec_sha256"]
    assert a and b, "both carry spec text, so both must hash to something"
    assert a != b


def test_the_rules_hash_is_none_whatever_the_changed_files():
    """Manifest "21": the field hashed the lens engine's per-language rule documents,
    chosen by the changed files, and the look sends none of them — so it is `None`, the
    field's own rule for a text the review had none of, whichever files changed. THE KEY
    STAYS, so the funnel keeps the shape every stored record has."""
    for files in (["a.py"], ["a.go"], ["a.py", "b.ts"]):
        funnel = build(changed_files=files).funnel
        assert "rules_sha256" in funnel and funnel["rules_sha256"] is None, files
        # POSITIVE CONTROL: the same record still hashes the spec it was sent, so the
        # `None` above is this field's and not a funnel that dropped its hashes.
        assert funnel["spec_sha256"] and len(funnel["spec_sha256"]) == 64, files


def test_no_changed_files_leaves_the_rules_hash_unreported():
    assert build().funnel["rules_sha256"] is None


def test_coverage_names_the_changed_file_that_got_nothing():
    """`files_with_findings` is a count, so "which file got no attention" needed a
    second source. The rows follow the diff's own order."""
    # The fixture files one finding on `m.py` and one on `z.py`; `z.py` is left out
    # of the changed set here so the row for `untouched.py` is a real zero and not an
    # artefact of every finding happening to land on one file.
    m = build(changed_files=["m.py", "untouched.py"])
    assert m.funnel["coverage"]["items"] == [
        {"file": "m.py", "findings": 1, "anchored": 0},
        {"file": "untouched.py", "findings": 0, "anchored": 0},
    ]


def test_a_finding_filed_off_the_diff_is_counted_not_silently_intersected_away():
    """`files_with_findings` intersects such a finding away without a trace. A lens
    can name a blast-radius or graph file, and a record that only intersects cannot
    distinguish "no lens said anything" from "a lens said something about a file the
    change never touched"."""
    findings = make_findings()               # F1 on m.py, F2 on z.py
    findings[0].file = "graph_only.py"       # now BOTH sit outside the changed set
    m = build(findings=findings, changed_files=["m.py"])
    assert m.funnel["coverage"]["findings_off_diff"] == 2
    assert m.funnel["coverage"]["items"] == [{"file": "m.py", "findings": 0,
                                              "anchored": 0}]
    # And the count this field exists to disambiguate still reads zero, which is the
    # whole point: without `findings_off_diff` those two rows are indistinguishable
    # from a review in which no lens said anything at all.
    assert m.funnel["coverage"]["files_with_findings"] == 0
