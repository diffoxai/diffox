# tests/learn/test_capture.py
import json

from diffox.learn.capture import CaptureRecord, capture_review
from diffox.models import (
    Anchor,
    Category,
    CorridorStep,
    Finding,
    ReviewOutput,
    Severity,
    TaxonomyTags,
    Verdict,
)


def _finding(fid, line, published_claim="race on shared cache"):
    return Finding(
        file="svc/pay.py",
        line=line,
        claim=published_claim,
        failure_scenario="two concurrent charges read the same balance -> double spend",
        severity=Severity.HIGH,
        category=Category.CONCURRENCY,
        evidence=["svc/pay.py:12 cache[k] = v"],
        verdict=Verdict.CONFIRMED,
        confidence=0.81,
        lens="concurrency",
        id=fid,
        trace=[
            CorridorStep(stage="K0", passed=True, reason="in diff scope"),
            CorridorStep(stage="K1", passed=True, reason="symbol grounded", evidence=["cache"]),
        ],
    )


def _out():
    published = _finding("f-published", 12)
    collapsed = _finding("f-collapsed", 40, published_claim="duplicate of f-published")
    return ReviewOutput(
        findings=[published],
        summary="1 finding",
        risk_score=0.6,
        all_findings=[published, collapsed],
    )


def test_capture_record_field_defaults():
    rec = CaptureRecord(
        review_id="r1", finding_id="f1", finding={}, trace=[], published=True
    )
    assert rec.outcome is None


def test_capture_writes_one_line_per_finding_and_creates_parent_dir(tmp_path):
    path = tmp_path / "nested" / "deep" / "capture.jsonl"
    assert not path.parent.exists()

    n = capture_review("rev-1", _out(), str(path))

    assert n == 2
    assert path.parent.is_dir()
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2


def test_published_flag_distinguishes_published_from_collapsed(tmp_path):
    path = tmp_path / "capture.jsonl"
    capture_review("rev-1", _out(), str(path))

    records = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    by_id = {r["finding_id"]: r for r in records}
    assert by_id["f-published"]["published"] is True
    assert by_id["f-collapsed"]["published"] is False
    assert all(r["review_id"] == "rev-1" for r in records)
    assert all(r["outcome"] is None for r in records)


def test_records_round_trip_with_flattened_enums_and_trace(tmp_path):
    path = tmp_path / "capture.jsonl"
    capture_review("rev-1", _out(), str(path))

    rec = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert rec["finding"]["severity"] == "high"
    assert rec["finding"]["category"] == "concurrency"
    assert rec["finding"]["verdict"] == "confirmed"
    assert rec["finding"]["file"] == "svc/pay.py"
    assert rec["finding"]["failure_scenario"].startswith("two concurrent charges")
    assert rec["trace"] == [
        {"stage": "K0", "passed": True, "reason": "in diff scope", "evidence": []},
        {
            "stage": "K1",
            "passed": True,
            "reason": "symbol grounded",
            "evidence": ["cache"],
        },
    ]


def test_serialization_is_deterministic_sorted_keys(tmp_path):
    path_a = tmp_path / "a.jsonl"
    path_b = tmp_path / "b.jsonl"
    capture_review("rev-1", _out(), str(path_a))
    capture_review("rev-1", _out(), str(path_b))

    text_a = path_a.read_text(encoding="utf-8")
    assert text_a == path_b.read_text(encoding="utf-8")
    for line in text_a.splitlines():
        assert line == json.dumps(json.loads(line), sort_keys=True, ensure_ascii=False)


def test_capture_appends_without_truncating(tmp_path):
    path = tmp_path / "capture.jsonl"
    first = capture_review("rev-1", _out(), str(path))
    second = capture_review("rev-2", _out(), str(path))

    assert (first, second) == (2, 2)
    records = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 4
    assert [r["review_id"] for r in records] == ["rev-1", "rev-1", "rev-2", "rev-2"]


def test_the_capture_helper_says_what_it_could_not_write_and_does_not_raise(tmp_path, capsys):
    """`--capture` is written INSIDE `review()` after every paid stage has finished, and
    the hosted worker always passes it. An `OSError` out of it (a full disk, a read-only
    mount, a path whose parent is a file) escaped `review()` and `run_review`: traceback,
    exit 1, no findings — and no manifest or usage either, because those are written
    after `review_fn` returns. The identical unwritable `--manifest` path is absorbed.

    THE HELPER ALONE. That `review()` actually goes through it is pinned by
    `tests/test_review_governance.py::test_an_unwritable_capture_path_does_not_throw_away_the_review`,
    because a test of the helper stays green when the call site bypasses it.
    """
    from diffox import review as review_mod

    blocker = tmp_path / "not-a-directory"
    blocker.write_text("", encoding="utf-8")
    review_mod._capture_or_say("r-1", _out(), str(blocker / "capture.jsonl"))
    err = capsys.readouterr().err
    assert "capture" in err and "not-a-directory" in err and "Traceback" not in err

    # THE POSITIVE CONTROL: the same call with a writable path writes the rows.
    path = tmp_path / "ok" / "capture.jsonl"
    review_mod._capture_or_say("r-1", _out(), str(path))
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2


def test_capture_with_no_findings_returns_zero_and_does_not_fail(tmp_path):
    path = tmp_path / "missing" / "capture.jsonl"
    n = capture_review("rev-empty", ReviewOutput(findings=[], summary="", risk_score=0.0), str(path))
    assert n == 0
    assert not path.exists()


def test_capture_falls_back_to_published_when_all_findings_unset(tmp_path):
    path = tmp_path / "capture.jsonl"
    out = ReviewOutput(findings=[_finding("f-only", 7)], summary="1", risk_score=0.2)
    assert out.all_findings == []

    n = capture_review("rev-3", out, str(path))

    assert n == 1
    rec = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert rec["finding_id"] == "f-only"
    assert rec["published"] is True


# --------------------------------------------------------------------------
# The distillation set is only worth training on if a negative row says WHY it
# is negative. Everything below pins that, plus the JSONL invariants a corrupt
# line would break silently.
# --------------------------------------------------------------------------


def _killed(fid, stage, verdict):
    """A finding killed at `stage`, traced the way verify_corridor traces it."""
    stages = ["DEDUP", "K0", "K1", "K2"]
    trace = [CorridorStep(stage="DEDUP", passed=True, reason="representative of 1")]
    for s in stages[1 : stages.index(stage) + 1]:
        trace.append(CorridorStep(stage=s, passed=(s != stage), reason=f"{s} decision"))
    f = _finding(fid, 20)
    f.verdict = verdict
    f.trace = trace
    return f


def test_kill_stage_is_recoverable_so_k0_scope_is_not_conflated_with_refutation(tmp_path):
    """A K0 scope kill and a K1/K2 refutation must not produce the same label.

    verify_corridor stamps REFUTED on K1/K2 kills only — a K0 kill says the finding
    is out of scope, not that the claim is false — and records the failing stage in
    the trace. If capture drops the trace, both collapse to `published=False` and the
    distilled model learns "out of scope" and "not a real bug" as the same thing.
    """
    path = tmp_path / "capture.jsonl"
    published = _finding("f-pub", 12)
    k0 = _killed("f-k0", "K0", None)
    k1 = _killed("f-k1", "K1", Verdict.REFUTED)
    k2 = _killed("f-k2", "K2", Verdict.REFUTED)
    # Survived the whole corridor, dropped only by the attention budget: a third,
    # distinct outcome that must not look like a refutation either.
    budget = _finding("f-budget", 30)
    budget.trace = [CorridorStep(stage="K2", passed=True, reason="survived")]

    capture_review(
        "rev-1",
        ReviewOutput(
            findings=[published],
            summary="",
            risk_score=0.0,
            all_findings=[published, k0, k1, k2, budget],
        ),
        str(path),
    )

    by_id = {
        r["finding_id"]: r
        for r in (json.loads(l) for l in path.read_text(encoding="utf-8").splitlines())
    }
    assert len(by_id) == 5

    def failed_stages(fid):
        return [s["stage"] for s in by_id[fid]["trace"] if not s["passed"]]

    assert failed_stages("f-k0") == ["K0"]
    assert failed_stages("f-k1") == ["K1"]
    assert failed_stages("f-k2") == ["K2"]
    assert failed_stages("f-budget") == []
    assert failed_stages("f-pub") == []
    # Second, independent axis: the verdict the corridor stamped.
    assert by_id["f-k0"]["finding"]["verdict"] is None
    assert by_id["f-k1"]["finding"]["verdict"] == "refuted"
    assert by_id["f-k2"]["finding"]["verdict"] == "refuted"
    assert by_id["f-budget"]["finding"]["verdict"] == "confirmed"
    assert [by_id[k]["published"] for k in ("f-pub", "f-k0", "f-k1", "f-k2", "f-budget")] == [
        True,
        False,
        False,
        False,
        False,
    ]


def test_published_is_membership_not_a_property_of_the_finding(tmp_path):
    """Two findings with the same claim, one published, one collapsed."""
    path = tmp_path / "capture.jsonl"
    published = _finding("f-A", 12, published_claim="identical claim text")
    collapsed = _finding("f-B", 12, published_claim="identical claim text")
    assert published.claim == collapsed.claim
    assert published.verdict == collapsed.verdict  # nothing on the finding distinguishes them

    capture_review(
        "rev-1",
        ReviewOutput(
            findings=[published],
            summary="",
            risk_score=0.0,
            all_findings=[published, collapsed],
        ),
        str(path),
    )

    flags = {
        r["finding_id"]: r["published"]
        for r in (json.loads(l) for l in path.read_text(encoding="utf-8").splitlines())
    }
    assert flags == {"f-A": True, "f-B": False}


def test_default_empty_id_does_not_mark_every_finding_published(tmp_path):
    """`Finding.id` defaults to "" — an id-equality match on "" would publish everything."""
    path = tmp_path / "capture.jsonl"
    published = _finding("", 12)
    collapsed = _finding("", 40)

    capture_review(
        "rev-1",
        ReviewOutput(
            findings=[published],
            summary="",
            risk_score=0.0,
            all_findings=[published, collapsed],
        ),
        str(path),
    )

    records = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    assert [(r["finding"]["line"], r["published"]) for r in records] == [(12, True), (40, False)]


def test_nothing_leaks_as_a_repr_string(tmp_path):
    """Every nested dataclass/enum must land as JSON, never as `TaxonomyTags(...)`."""
    path = tmp_path / "capture.jsonl"
    rich = _finding("f-rich", 12)
    rich.fix = "--- a\n+++ b\n"
    rich.anchor = Anchor(
        existing_code="cache[k] = v", start_line=12, end_line=13, method="exact"
    )
    rich.tags = TaxonomyTags(
        cwe=["CWE-362"],
        owasp=["A01:2021"],
        owasp_llm=["LLM09"],
        aisvs=["AC.4.1"],
        eu_ai_act=["Art.12"],
    )

    capture_review(
        "rev-1",
        ReviewOutput(findings=[rich], summary="", risk_score=0.0, all_findings=[rich]),
        str(path),
    )

    text = path.read_text(encoding="utf-8")
    for leak in ("TaxonomyTags(", "CorridorStep(", "Anchor(", "Severity.", "Category.", "Verdict."):
        assert leak not in text, f"{leak} leaked as a repr string"
    rec = json.loads(text.splitlines()[0])
    # WHOLE-DICT EQUALITY, so a field added to `Anchor` fails here until the capture
    # contract says what it carries. `relocated_from` was added 2026-09-15 with
    # relocation across files: an outcome attached to a finding later is worth more when
    # the record says the finding was re-filed onto a file the finder did not name.
    assert rec["finding"]["anchor"] == {
        "existing_code": "cache[k] = v",
        "start_line": 12,
        "end_line": 13,
        "method": "exact",
        "relocated_from": None,
    }
    assert rec["finding"]["tags"]["cwe"] == ["CWE-362"]
    assert rec["finding"]["tags"]["eu_ai_act"] == ["Art.12"]


def test_unanchored_finding_with_no_trace_round_trips(tmp_path):
    path = tmp_path / "capture.jsonl"
    bare = _finding("f-bare", 12)
    bare.anchor = None
    bare.trace = []
    bare.verdict = None
    bare.fix = None

    capture_review(
        "rev-1",
        ReviewOutput(findings=[], summary="", risk_score=0.0, all_findings=[bare]),
        str(path),
    )

    rec = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert rec["finding"]["anchor"] is None
    assert rec["finding"]["verdict"] is None
    assert rec["finding"]["fix"] is None
    assert rec["trace"] == []
    assert rec["published"] is False
    assert rec["finding"]["tags"] == {
        "cwe": [],
        "owasp": [],
        "owasp_llm": [],
        "aisvs": [],
        "eu_ai_act": [],
    }


def test_hostile_claim_never_breaks_the_line_structure(tmp_path):
    r"""A claim can hold anything. One finding must still be exactly one line.

    Covers the two families: control characters (\n, \t, NUL, \r) which json.dumps
    escapes for us, and the non-ASCII line terminators (U+0085, U+2028, U+2029) which
    it leaves raw under ensure_ascii=False even though `str.splitlines()` — and most
    JS/Java line readers — treat them as line breaks.
    """
    path = tmp_path / "capture.jsonl"
    hostile = (
        "line1\nline2\ttab\x00nul\rcr"
        "\u0085nel\u2028ls\u2029ps"  # raw here would break this source file too
        "é 中文 \U0001f600 " + "x" * 50000
    )
    f = _finding("f-hostile", 12, published_claim=hostile)

    n = capture_review(
        "rev-1",
        ReviewOutput(findings=[f], summary="", risk_score=0.0, all_findings=[f]),
        str(path),
    )

    text = path.read_text(encoding="utf-8")
    assert n == 1
    # Both line notions agree: the physical "\n" split AND Python's splitlines().
    assert text.count("\n") == 1
    assert len(text.splitlines()) == 1
    assert json.loads(text.splitlines()[0])["finding"]["claim"] == hostile
    # ensure_ascii=False is what keeps real text readable in the moat.
    assert "中文" in text


def test_append_to_a_file_missing_its_final_newline_starts_a_fresh_line(tmp_path):
    """A crash-truncated log must cost one stump line, not the record appended after it."""
    path = tmp_path / "capture.jsonl"
    path.write_text('{"pre": "unterminated"}', encoding="utf-8")

    n = capture_review(
        "rev-1",
        ReviewOutput(findings=[_finding("f-1", 12)], summary="", risk_score=0.0),
        str(path),
    )

    lines = path.read_text(encoding="utf-8").splitlines()
    assert n == 1
    assert len(lines) == 2
    assert [json.loads(l) for l in lines][0] == {"pre": "unterminated"}
    assert json.loads(lines[1])["finding_id"] == "f-1"


def test_return_value_equals_the_lines_actually_added(tmp_path):
    """Including a re-run against a file that already has unrelated content."""
    path = tmp_path / "capture.jsonl"
    path.write_text('{"pre": "existing"}\n', encoding="utf-8")

    counts = [capture_review(f"rev-{i}", _out(), str(path)) for i in range(3)]

    lines = path.read_text(encoding="utf-8").splitlines()
    assert counts == [2, 2, 2]
    assert len(lines) == 1 + sum(counts)
    assert all(json.loads(l) for l in lines)


def test_a_dedup_absorbed_member_is_captured_as_unpublished(tmp_path):
    """Layer 1 scores dedup's casualties against the already-paid judge matrix; that
    replay needs a row with a file and an anchor, which is exactly what the merge note
    does not carry."""
    absorbed = Finding(
        file="a.py",
        line=11,
        claim="dup",
        failure_scenario="input X -> wrong Y",
        severity=Severity.HIGH,
        category=Category.CORRECTNESS,
        anchor=Anchor(existing_code="snippet", start_line=11, end_line=11, method="exact"),
        trace=[CorridorStep(stage="DEDUP", passed=False, reason="absorbed by x")],
    )
    out = ReviewOutput(findings=[], summary="", risk_score=0.0, all_findings=[absorbed])

    path = tmp_path / "capture.jsonl"
    assert capture_review("r-1", out, str(path)) == 1

    row = json.loads(path.read_text().strip())
    assert row["published"] is False
    assert row["finding"]["file"] == "a.py"
    assert row["finding"]["anchor"]["start_line"] == 11
    assert row["trace"][-1]["stage"] == "DEDUP"
