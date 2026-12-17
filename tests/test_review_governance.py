# tests/test_review_governance.py
"""What every review records beside its findings: the manifest, its provenance and tags, a deterministic id, the capture,
and the grammars its stages met as missing.

THROUGH THE LOOK since the lens engine was deleted on 2026-11-24 (step 6b-3 of the one-engine removal): the claims here
are the record's, which every engine is assembled into (`review._assemble`), and they ran through a lens review until
that day. The look's own fake answers the intent call and the tool loop (`tests/look/review_fixtures.Looker`), on
a repository at a real head (`pr_on_a_head`). The lens engine's own record tests — kills folded into the audit record,
the attention budget, a detector among the raw candidates, the redraw — went with it.
"""
import pytest
import json
from pathlib import Path

from diffox.config import Config
from diffox.govern.provenance import attest_independence, detect_provenance
from diffox.govern.taxonomy import TAXONOMY_MAP
from diffox.models import Category, ReviewInput, Severity, TaxonomyTags
from diffox.govern.manifest import MANIFEST_VERSION
from diffox.review import review, review_id_for
from tests.look.review_fixtures import Looker, comment, pr_on_a_head

DIFF = """diff --git a/app/pay.py b/app/pay.py
index 1111111..2222222 100644
--- a/app/pay.py
+++ b/app/pay.py
@@ -1,2 +1,4 @@
 def charge(amount):
-    return gateway.charge(amount)
+    if amount < 0:
+        amount = 0
+    return gateway.charge(amount)
"""

HEAD = (
    "def charge(amount):\n"
    "    if amount < 0:\n"
    "        amount = 0\n"
    "    return gateway.charge(amount)\n"
)
BASE = "def charge(amount):\n    return gateway.charge(amount)\n"

#: The one comment the look publishes on `pr_on_a_head`'s change: `reliability`, which the look files as a silent
#: failure (`look/findings.CATEGORY_OF`), so its tags are that category's own.
COMMENT = comment("src/a.py", 1, "renamed total, caller.py:1 still imports it", severity="medium",
                  category="reliability")


def _review_input() -> ReviewInput:
    return ReviewInput(
        diff=DIFF,
        pr_description="Guard against negative charge amounts",
        file_context={"app/pay.py": HEAD},
        base_file_context={"app/pay.py": BASE},
        commit_trailers=["Co-Authored-By: Claude <noreply@anthropic.com>"],
    )


@pytest.fixture
def pr(tmp_path):
    """A look-runnable input — a repository at its head — with a Claude co-author trailer, so provenance has a fact."""
    found = pr_on_a_head(tmp_path)
    found.commit_trailers = ["Co-Authored-By: Claude <noreply@anthropic.com>"]
    return found


def _looker() -> Looker:
    return Looker({"comments": [dict(COMMENT)]})


def test_review_populates_manifest_provenance_and_tags(pr):
    config = Config()

    out = review(pr, _looker(), config)

    assert len(out.findings) == 1
    published = out.findings[0]
    assert published.file == "src/a.py"
    assert published.severity == Severity.MEDIUM

    # (a) every finding carries taxonomy tags from the deterministic map
    expected_tags = TAXONOMY_MAP[Category.SILENT_FAILURE.value]
    assert isinstance(published.tags, TaxonomyTags)
    assert published.tags == expected_tags
    for f in out.all_findings:
        assert isinstance(f.tags, TaxonomyTags)

    # (b) provenance detected from the review input, not invented here
    assert out.provenance is not None
    assert out.provenance == detect_provenance(pr)

    # (c) + (d) manifest built with independence attestation and content hash
    manifest = out.manifest
    assert manifest is not None
    # Derived from the constant so the NEXT schema change is a deliberate edit here rather than a surprise.
    assert manifest.manifest_version == MANIFEST_VERSION
    assert manifest.review_id == review_id_for(pr, config)
    assert manifest.provenance == out.provenance
    assert manifest.independence == attest_independence(out.provenance, config)
    assert manifest.models["finder"] == config.finder_model
    assert manifest.content_hash != ""
    assert len(manifest.findings) == len(out.all_findings)
    assert "tags" in manifest.findings[0]

    # v1 output contract untouched
    assert "1 medium" in out.summary
    assert 0.0 <= out.risk_score <= 1.0
    assert published in out.all_findings


def test_review_id_is_deterministic_across_identical_runs(pr):
    config = Config()

    out1 = review(pr, _looker(), config)
    out2 = review(pr, _looker(), config)

    assert out1.manifest.review_id == out2.manifest.review_id
    assert out1.manifest.review_id == review_id_for(pr, config)
    assert len(out1.manifest.review_id) == 64  # sha256 hex, no uuid/timestamp
    assert out1.manifest.content_hash == out2.manifest.content_hash


def test_review_id_changes_when_the_diff_changes():
    config = Config()
    other = _review_input()
    other.diff = DIFF.replace("amount = 0", "amount = 1")
    assert review_id_for(_review_input(), config) != review_id_for(other, config)


def test_an_unwritable_capture_path_does_not_throw_away_the_review(pr, tmp_path: Path, capsys):
    """🔴 THE WIRING, THROUGH `review()` ITSELF. `capture_review` is called inside
    `review()` after every paid stage has finished, and an `OSError` out of it used to
    escape and take the findings and the manifest with it. `tests/learn/test_capture.py`
    pins the helper alone; this pins that `review()` goes through it — reverting the call
    site to a bare `capture_review` keeps that test green and brings the loss back.
    """
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("", encoding="utf-8")

    out = review(pr, _looker(), Config(), capture_path=str(blocker / "capture.jsonl"))

    assert out.manifest is not None and out.all_findings, "the review itself was lost"
    err = capsys.readouterr().err
    assert "capture" in err and "not-a-directory" in err and "Traceback" not in err


def test_review_captures_run_when_capture_path_is_configured(pr, tmp_path: Path):
    capture_path = tmp_path / "capture.jsonl"

    out = review(pr, _looker(), Config(), capture_path=str(capture_path))

    lines = [ln for ln in capture_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == len(out.all_findings) == 1
    record = json.loads(lines[0])
    assert record["review_id"] == out.manifest.review_id


def test_review_without_capture_path_does_not_capture(pr, tmp_path: Path, monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("capture_review must not run without capture_path")

    monkeypatch.setattr("diffox.review.capture_review", _boom)
    before = sorted(tmp_path.iterdir())
    out = review(pr, _looker(), Config())

    assert out.manifest is not None
    assert sorted(tmp_path.iterdir()) == before


def test_git_derived_context_reaches_the_review_id(tmp_path):
    """`render_prefix` emits a `## GIT` section into the cache prefix sent to every
    lens, so two repos with identical worktrees but different history produced
    different prompts and — before this — the same review_id. An immutable log keyed
    on that id would have treated a different repo state as a replay."""
    import os
    import subprocess

    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
           "PATH": os.environ["PATH"]}

    def make(name: str, commits: int) -> str:
        repo = tmp_path / name
        repo.mkdir()
        def g(*a):
            subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, env=env)
        g("init"); g("config", "user.email", "t@e.c"); g("config", "user.name", "T")
        for i in range(commits):
            (repo / "f.py").write_text(f"x = {i}\n"); g("add", "-A"); g("commit", "-m", f"c{i}")
        (repo / "f.py").write_text("x = 1\n")  # identical FINAL worktree
        g("add", "-A"); g("commit", "-m", "final")
        return str(repo)

    diff = "diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n@@ -1,1 +1,2 @@\n x = 1\n+y = 2\n"
    def rid(repo_root: str) -> str:
        return review_id_for(
            ReviewInput(diff=diff, file_context={"f.py": "x = 1\ny = 2\n"}, repo_root=repo_root),
            Config(),
        )

    assert rid(make("short", 1)) != rid(make("long", 3))


def _refusing_python(real):
    def get_parser(lang):
        if lang == "python":
            raise RuntimeError("create cache dir: Permission denied (os error 13)")
        return real(lang)
    return get_parser


def test_a_review_whose_grammar_will_not_load_says_so_in_its_record(pr, monkeypatch):
    """The hosted worker's failure, reproduced at the one call that failed: `get_parser`.
    The review still runs — a missing grammar degrades symbols, it does not stop a
    review — and the record now names the language it degraded for."""
    import tree_sitter_language_pack

    monkeypatch.setattr(tree_sitter_language_pack, "get_parser",
                        _refusing_python(tree_sitter_language_pack.get_parser))
    out = review(pr, _looker(), Config())
    assert out.manifest.funnel["grammar_missing"] == ["python"]
    assert len(out.findings) == 1


def test_a_review_whose_grammar_loads_records_an_empty_list_not_none(pr):
    out = review(pr, _looker(), Config())
    assert out.manifest.funnel["grammar_missing"] == []


def test_the_record_is_what_the_stage_met_not_a_second_look(pr, monkeypatch):
    """A grammar whose first load fails and whose second succeeds — a download another
    worker finished in between — left the symbol stage without it. A record made by asking
    `get_parser` again afterwards would say `[]` about that review; the record is the
    failure the stage itself met."""
    import tree_sitter_language_pack

    real = tree_sitter_language_pack.get_parser
    python_calls = []

    def first_python_load_fails(lang):
        if lang == "python":
            python_calls.append(lang)
            if len(python_calls) == 1:
                raise RuntimeError("another worker holds the download lock")
        return real(lang)
    monkeypatch.setattr(tree_sitter_language_pack, "get_parser", first_python_load_fails)
    out = review(pr, _looker(), Config())
    # THE SECOND LOOK, ASKED HERE: the look meets the grammar once, so the chance a record made afterwards would have
    # taken is given after the review, and it loads.
    assert tree_sitter_language_pack.get_parser("python") is not None
    assert len(python_calls) >= 2, "the fixture never gave the grammar a second chance"
    assert out.manifest.funnel["grammar_missing"] == ["python"]


def test_the_collector_closes_with_the_review(pr, monkeypatch):
    """A failure met AFTER a review is nobody's: it must not land in the finished review's set
    (which the next reader of a long-lived process would take for that review's). The review
    below meets a missing grammar, so the record proves the collector WAS open — without
    that, `None` afterwards would also be what a collector that never opened looks like."""
    import tree_sitter_language_pack
    from diffox.context import symbols

    monkeypatch.setattr(tree_sitter_language_pack, "get_parser",
                        _refusing_python(tree_sitter_language_pack.get_parser))
    out = review(pr, _looker(), Config())
    assert out.manifest.funnel["grammar_missing"] == ["python"]
    symbols.note_grammar_failure("go")
    assert symbols._GRAMMAR_FAILURES.get() is None


def test_a_review_that_raises_still_closes_the_collector(pr, monkeypatch):
    """The failure path too: a review that dies after opening its collector must not leave it
    collecting for whatever runs next in the same context."""
    from diffox.context import symbols

    open_when_it_raised = []

    def boom(*args, **kwargs):
        # The positive control: the collector WAS open when the body died, so `None`
        # afterwards is the `finally` closing it and not a collector that never opened.
        open_when_it_raised.append(symbols._GRAMMAR_FAILURES.get() is not None)
        raise RuntimeError("the pack could not be built")
    monkeypatch.setattr("diffox.pipeline_run.build_context_pack", boom)
    with pytest.raises(RuntimeError, match="could not be built"):
        review(pr, _looker(), Config())
    assert open_when_it_raised == [True]
    assert symbols._GRAMMAR_FAILURES.get() is None
