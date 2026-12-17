# tests/harness/test_prepare.py
"""`diffox prepare` — the piece between the product and a pull request.

`review` accepts exactly one shape and nothing in the shipped package produced it: the
benchmark harness's fetcher builds it from the GitHub API, which needs a token, needs
the network, and belongs to the eval layer. In CI none of that is necessary — the
checkout is on disk.

These tests drive REAL git repositories in a tmp dir rather than mocking `_run_git`.
The failures this stage can have are git-shaped (wrong diff form, dirty worktree, a
file that exists on one side only), and a mock cannot have them.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import threading

import pytest

from diffox.config import Config
from diffox.govern.manifest import build_manifest
from diffox.harness.contract import review_input_from_json
from diffox.harness import prepare
from diffox.harness.prepare import NothingToReview, PrepareError, _spec, build_payload, main
from diffox.models import IndependenceAttestation, Provenance, ReviewInput
from diffox.spec.ledger import load_spec_ledger
from diffox.harness.prepare import FileDecision
from diffox.harness.prepare import main as prepare_main


def _git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True,
                   capture_output=True)


def _repo(tmp_path, files: dict[str, str], *, message="base"):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "T")
    for name, body in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", message)
    return tmp_path


def _commit(root, files: dict[str, str], message):
    for name, body in files.items():
        (root / name).write_text(body)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


@pytest.fixture(scope="module")
def bumped(tmp_path_factory):
    """ONE REPOSITORY FOR EVERY TEST THAT ONLY READS A ONE-LINE CHANGE: `a.py` goes from `x = 0` to `x = 1` in a commit
    whose subject is `fix: clamp the counter`, and nothing else is in it — no spec file. Built once for the module; a test
    that changes a repository (its config, its working tree, its refs) builds its own."""
    root = _repo(tmp_path_factory.mktemp("bumped"), {"a.py": "x = 0\n"})
    _commit(root, {"a.py": "x = 1\n"}, "fix: clamp the counter")
    return root


@pytest.fixture
def own_bumped(bumped, tmp_path):
    """`bumped`, copied for a test that changes the repository's config or working tree."""
    shutil.copytree(bumped, tmp_path / "copy", symlinks=True)
    return tmp_path / "copy"


def test_it_emits_the_shape_review_reads(bumped):
    payload = build_payload(str(bumped), "HEAD~1")

    # The keys `harness/contract.review_input_from_json` reads.
    assert set(payload) >= {"diff", "pr_description", "file_context",
                            "base_file_context", "agents_md", "commit_messages",
                            "commit_trailers", "repo_root"}
    assert "+x = 1" in payload["diff"]
    assert payload["file_context"]["a.py"] == "x = 1\n"
    # BOTH SIDES: the base content is what a finding about a changed line is contrasted
    # against, and it is hashed into the audit manifest.
    assert payload["base_file_context"]["a.py"] == "x = 0\n"


def test_the_diff_is_the_merge_base_not_the_two_tips(tmp_path):
    """THREE dots, and it is not a detail.

    `base..HEAD` diffs the two tips, so every change made on the base branch since this
    branch forked appears as part of this PR — the reviewer then reports defects on code
    the author never touched, and K0 accepts them because they really are in the diff it
    was handed. GitHub shows the merge-base diff, so anything else cannot be commented
    on anyway.
    """
    root = _repo(tmp_path, {"a.py": "x = 0\n", "other.py": "y = 0\n"})
    _git(root, "checkout", "-q", "-b", "feature")
    _commit(root, {"a.py": "x = 1\n"}, "feature change")
    _git(root, "checkout", "-q", "main")
    _commit(root, {"other.py": "y = 999\n"}, "unrelated base movement")
    _git(root, "checkout", "-q", "feature")

    payload = build_payload(str(root), "main")

    assert "a.py" in payload["diff"]
    assert "other.py" not in payload["diff"], (
        "base-branch movement leaked into the PR diff: findings would be reported on "
        "code this branch never touched"
    )


def test_the_base_side_content_is_read_at_the_fork_point_too(tmp_path):
    """The OTHER half of the merge-base rule, and the half that was wrong.

    The diff used the three-dot form while `base_file_context` was read with
    `git show base:path` — the branch TIP. Both halves looked right alone; the defect
    was in the relationship. Every change merged into base after the fork appeared in
    the base-side content and in no hunk, so the engine comparing before against after
    saw code the PR never touched vanishing.

    THE FIXTURE NEEDS ONE FILE TOUCHED ON BOTH SIDES, which is why the sibling test
    above could not catch this: it moved `other.py` on base, and `other.py` never
    enters `file_context` because the path list comes from the diff. A file changed by
    the PR *and* by base movement is the realistic case and the only one that shows it.
    """
    root = _repo(tmp_path, {"a.py": "x = 0\n"})
    _git(root, "checkout", "-q", "-b", "feature")
    _commit(root, {"a.py": "x = 1\n"}, "the PR's change")
    _git(root, "checkout", "-q", "main")
    _commit(root, {"a.py": "x = 0\nz = 9\n"}, "base moved, SAME file")
    _git(root, "checkout", "-q", "feature")

    payload = build_payload(str(root), "main")

    assert payload["base_file_context"]["a.py"] == "x = 0\n", (
        "base-side content was read at the branch tip, not the fork point: the engine "
        "would see `z = 9` disappear in a PR that never touched it"
    )
    # And the before-side of the diff agrees with it — that is the whole invariant.
    assert "z = 9" not in payload["diff"]
    assert payload["file_context"]["a.py"] == "x = 1\n"


def test_head_content_is_read_from_git_not_from_a_dirty_worktree(own_bumped):
    """A dirty worktree would make the anchor land on text the PR does not contain."""
    root = own_bumped
    (root / "a.py").write_text("x = 1\n# uncommitted scribble\n")

    payload = build_payload(str(root), "HEAD~1")

    assert payload["file_context"]["a.py"] == "x = 1\n"
    assert "scribble" not in payload["file_context"]["a.py"]


def test_a_renamed_and_edited_file_keeps_its_base_side_under_the_new_name(tmp_path):
    """`git mv big.py moved.py` plus one edit is a rename section — `rename from big.py`
    / `rename to moved.py` — and the base side was read as `merge_base:moved.py`, which
    names nothing, so the file arrived with NO base side at all: every base-side reader
    saw the whole of a 30-line file as newly written, and `quote_gate` refuted a finding
    that quoted an unchanged line of the old file that no hunk printed.
    """
    body = "".join(f"line{i} = {i}\n" for i in range(30))
    root = _repo(tmp_path, {"big.py": body})
    _git(root, "mv", "big.py", "moved.py")
    _commit(root, {"moved.py": body.replace("line29 = 29", "line29 = 290")}, "move + edit")

    payload = build_payload(str(root), "HEAD~1")

    assert "rename from big.py" in payload["diff"], payload["diff"]
    assert payload["file_context"]["moved.py"] == body.replace("line29 = 29", "line29 = 290")
    # KEYED UNDER THE NAME THE DIFF USES, holding what the file said before the branch.
    assert payload["base_file_context"]["moved.py"] == body
    assert "big.py" not in payload["base_file_context"]


def test_rename_detection_is_pinned_against_the_readers_config(tmp_path):
    """`diff.renames=false` prints a move as a full delete plus a full add, and the base
    side comes back absent with nothing saying so — the four other pinned flags exist
    for exactly this shape of knob."""
    body = "".join(f"line{i} = {i}\n" for i in range(30))
    root = _repo(tmp_path, {"big.py": body})
    _git(root, "config", "diff.renames", "false")
    _git(root, "mv", "big.py", "moved.py")
    _commit(root, {"moved.py": body.replace("line29 = 29", "line29 = 290")}, "move + edit")

    payload = build_payload(str(root), "HEAD~1")

    assert payload["base_file_context"]["moved.py"] == body


def test_a_file_added_by_the_branch_has_no_base_side(tmp_path):
    """Normal, not an error: `git show base:new.py` fails and that is the answer."""
    root = _repo(tmp_path, {"a.py": "x = 0\n"})
    _commit(root, {"new.py": "y = 1\n"}, "add a file")

    payload = build_payload(str(root), "HEAD~1")

    assert "new.py" in payload["file_context"]
    assert "new.py" not in payload["base_file_context"]


def test_the_team_spec_is_picked_up_from_the_checkout(tmp_path):
    root = _repo(tmp_path, {"a.py": "x = 0\n",
                            "CLAUDE.md": "- Callers MUST validate input.\n"})
    _commit(root, {"a.py": "x = 1\n"}, "bump")

    payload = build_payload(str(root), "HEAD~1")

    assert "MUST validate input" in payload["agents_md"]


def test_a_repo_carrying_only_agents_md_is_still_read(tmp_path):
    """`_SPEC_FILES` describes the repo UNDER REVIEW, which is usually not this one.

    This repo merged its two spec files on 2026-08-24 and narrowed `_SPEC_FILES` to
    `CLAUDE.md` the same day, which silently stopped reading a customer's `AGENTS.md`
    — the commonest spelling of the convention, and the product's only measured
    differentiator. Nothing went red, because every other test in this file fixtures a
    checkout that carries `CLAUDE.md`. This is the test whose absence made that loss
    silent.
    """
    root = _repo(tmp_path, {"a.py": "x = 0\n",
                            "AGENTS.md": "- Callers MUST validate input.\n"})
    _commit(root, {"a.py": "x = 1\n"}, "bump")

    payload = build_payload(str(root), "HEAD~1")

    assert "MUST validate input" in payload["agents_md"]


def test_agents_md_is_the_fallback_and_only_one_spec_wins(tmp_path):
    """Two specs would be two authorities and the ledger has no rule for merging.

    First that exists wins, and `AGENTS.md` is first. That order predates this repo's
    own merge and is unaffected by it: this repo keeps one spec file, so neither name
    competes here — the precedence exists for a REVIEWED repo that kept both.
    """
    root = _repo(tmp_path, {"a.py": "x = 0\n",
                            "AGENTS.md": "- A MUST hold.\n",
                            "CLAUDE.md": "- B MUST hold.\n"})
    _commit(root, {"a.py": "x = 1\n"}, "bump")

    payload = build_payload(str(root), "HEAD~1")

    assert "A MUST hold" in payload["agents_md"]
    assert "B MUST hold" not in payload["agents_md"]


def test_an_empty_diff_is_refused_rather_than_reviewed(bumped):
    """The same refusal `eval/martian/runner.run_eval` makes, for the same reason: an
    empty diff renders a well-formed prefix and comes back "No issues found", which is
    indistinguishable from a clean change."""
    root = bumped

    with pytest.raises(PrepareError) as caught:
        build_payload(str(root), "HEAD")

    assert "nothing to review" in str(caught.value)


def test_a_bad_base_ref_names_the_fix(bumped):
    """In CI this is the likely first failure: a shallow checkout has no merge base."""
    root = bumped

    with pytest.raises(PrepareError) as caught:
        build_payload(str(root), "origin/does-not-exist")

    assert "fetch-depth" in str(caught.value)


def test_commit_subjects_stand_in_for_a_pr_body(bumped):
    """`infer_intent` classifies the change from this text and K2 can refute a finding
    as deliberate on the strength of it, so an empty description starves the one stage
    that can tell a bug from a decision."""
    payload = build_payload(str(bumped), "HEAD~1")

    assert payload["commit_messages"] == ["fix: clamp the counter"]
    assert "clamp the counter" in payload["pr_description"]


def test_an_explicit_description_wins(bumped):
    payload = build_payload(str(bumped), "HEAD~1", description="The real PR body.")

    assert payload["pr_description"] == "The real PR body."


@pytest.mark.parametrize("title, body, want, why", [
    ("Fix retries", "The retry posted twice.", "Fix retries\n\nThe retry posted twice.",
     "title, a blank line, the body"),
    ("Fix retries", "  The retry posted twice.\n\n", "Fix retries\n\nThe retry posted twice.",
     "the body is stripped, as every measured arm had it"),
    (" Fix retries ", "B", " Fix retries \n\nB", "the title is NOT, as every measured arm had it"),
    ("Fix retries", None, "Fix retries", "a JSON null body is the common case"),
    (None, "B", "B", "no title, the body alone"),
    ("Fix retries", "   \n", "Fix retries", "a body of whitespace is no body"),
    (None, None, "", "nothing at all is empty, and `prepare` falls back to commit subjects"),
    (7, ["B"], "", "what is not text is absent, never its repr"),
])
def test_describe_is_the_text_every_measured_arm_was_given(title, body, want, why):
    """`prepare.describe` is the ONE derivation the benchmark harness's fetcher and the
    hosted worker share. Each row pins a behaviour the measured arms relied on, so a
    change here is a change to the text the published numbers were taken on — and is
    seen as one."""
    assert prepare.describe(title, body) == want, why


# --- the first spec file is often a POINTER, and the record must say which one won ---
#
# `spec/pointer.py` owns the DERIVATION (three pointer spellings, the rule-count gate
# that keeps svelte's real spec from being redirected) and its own `test_pointer.py`
# pins it against the verbatim bytes of real public files. What is tested HERE is the
# plumbing: `_spec` returns the name beside the text, and that name survives into the
# payload and back out of the ingress.


def _repo_with(tmp_path, *, files: dict[str, str], symlinks: dict[str, str] | None = None):
    """A repo whose spec file may be a real SYMLINK, built with `os.symlink` + `git add`.

    The symlink is what makes the fixture evidence rather than an assumption: git stores
    one as a blob whose CONTENT is the target path, so `git show <ref>:AGENTS.md` hands
    back the literal string "AI-AGENTS.md". Writing that string into a regular file
    would produce the same bytes for the resolver — which is exactly the point, and the
    reason `spec/pointer.py` is text-based and serves the HTTP path too — but only the
    real link proves the bytes are what git actually returns.
    """
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "T")
    for name, body in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    for name, target in (symlinks or {}).items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, path)  # dangling is fine: git stores the target string
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return str(tmp_path)


def _spec_within(seconds: float, *args):
    """Call `_spec` on a daemon thread and FAIL if it does not return in time.

    A hop bound and a visited set are the only things standing between a committed
    `A -> B -> A` and an endless request loop, and a test that loops would take the
    whole suite with it. The thread is a daemon so a hung call reports here instead of
    hanging the interpreter's exit.
    """
    box: dict[str, object] = {}

    def run():
        box["result"] = _spec(*args)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive() or "result" not in box:
        pytest.fail(f"_spec did not return within {seconds}s — the hop bound is not holding")
    return box["result"]


@pytest.fixture(scope="module")
def symlinked_spec(tmp_path_factory):
    """`(repo, payload)`: `AGENTS.md` a real symlink to `AI-AGENTS.md`, which holds one rule, and a commit that changes
    `a.py`. Read-only, so built and prepared once for the four tests that follow the link."""
    repo = _repo_with(tmp_path_factory.mktemp("symlinked"),
                      files={"AI-AGENTS.md": "Reviewers MUST report X.\n", "a.py": "x = 0\n"},
                      symlinks={"AGENTS.md": "AI-AGENTS.md"})
    _commit(pathlib.Path(repo), {"a.py": "x = 1\n"}, "bump")
    return repo, build_payload(repo, "HEAD~1")


@pytest.fixture(scope="module")
def pointer_alone(tmp_path_factory):
    """A repository whose only spec file is an import line, `CLAUDE.md` = `@AGENTS.md`, and a commit that changes `a.py`."""
    repo = _repo_with(tmp_path_factory.mktemp("pointer"), files={"CLAUDE.md": "@AGENTS.md\n", "a.py": "x = 0\n"})
    _commit(pathlib.Path(repo), {"a.py": "x = 1\n"}, "bump")
    return repo


def test_a_symlinked_spec_is_resolved_to_its_target(symlinked_spec):
    """discourse ships BOTH names as 12-byte symlinks to `AI-AGENTS.md`.

    `git show ref:AGENTS.md` returns the symlink's blob — the target PATH, not the
    target's content — so first-that-exists hands the ledger the string "AI-AGENTS.md"
    and it yields zero rules. The name that answered is in NEITHER `_SPEC_FILES` entry,
    which is why falling through to the next name recovers nothing here and why the
    name cannot be reconstructed from the text downstream.
    """
    repo, _payload = symlinked_spec

    assert _spec(repo, "HEAD") == ("Reviewers MUST report X.\n", "AI-AGENTS.md")


def test_a_prose_pointer_is_NOT_followed_and_the_repo_stays_dark(tmp_path):
    """grok-build-vscode's `AGENTS.md` is 216 bytes of English saying "read the other
    file", while its `CLAUDE.md` carries the spec. `_spec` used to follow that and no
    longer does — the prose branch was deleted on 2026-08-25 because its safety gate
    was a RULE COUNT, and a genuine spec written as headings plus fenced code blocks
    carries zero obligation verbs (`ollama/ollama`, measured in a census of pointer
    files: the branch redirected every lens onto a build-setup document).

    This is the END-TO-END price of that decision: the repository is read as having a
    rule-free spec, `_spec` reports `AGENTS.md` as the source, and the 33 rules in
    `CLAUDE.md` never reach a lens. Asserted rather than merely deleted so the cost is
    visible in the suite instead of only in a docstring.
    """
    repo = _repo_with(tmp_path, files={
        "AGENTS.md": "# Repository Instructions\n\nImport the repository instructions "
                     "from `CLAUDE.md` instead of duplicating them here.\n",
        "CLAUDE.md": "Reviewers MUST report unchecked errors.\n",
    })
    text, source = _spec(repo, "HEAD")

    assert "unchecked errors" not in text
    assert "Import the repository instructions" in text
    assert source == "AGENTS.md"


def test_an_import_line_loses_to_a_real_spec_but_still_names_itself(tmp_path, pointer_alone):
    """grafana and sentry ship an 11-byte `@AGENTS.md` as their `CLAUDE.md`.

    TWO ASSERTIONS BECAUSE THE POINTER HAS TWO FATES. Beside a real spec it is never
    reached at all — `_SPEC_FILES` is a precedence list and the earlier name answers
    first, which is what keeps one repository to one authority. ALONE it is still what
    `agents_md` carries and still names its own file: returning `("", None)` there
    would throw away both the raw text `context/packer` and `understand/risk` read and
    the one fact the record needs, since a repository shipping only a pointer would
    then be byte-identical to one shipping no spec file at all.
    """
    (tmp_path / "both").mkdir()
    both = _repo_with(tmp_path / "both", files={"AGENTS.md": "Reviewers MUST report X.\n",
                                                "CLAUDE.md": "@AGENTS.md\n"})
    assert _spec(both, "HEAD") == ("Reviewers MUST report X.\n", "AGENTS.md")

    assert _spec(pointer_alone, "HEAD") == ("@AGENTS.md\n", "CLAUDE.md")


def test_a_turkish_spec_reaches_both_consumers_whole(tmp_path):
    """`agents_md` feeds TWO consumers and the rule filter is only one of them.

    The look carries the raw text in its task text (`look.pipeline.rules_sections`), which does not read the ledger. A
    resolver that treated "yields no rules" as "not the spec" would take that channel away from a repository whose rules
    the ledger could not parse; this one only ever moves off a file that IS a pointer, so the text arrives whole.
    Asserted through the real readers rather than described, because the claim is about two other modules and would rot
    as prose.

    THREE CONSUMERS UNTIL 2026-11-25: the lens prefix the packer rendered and the risk limb that scanned the same raw text
    for a test mandate (`understand/risk._spec_requires_tests`) went that day (step 8 of the one-engine removal), and
    the assertion that the limb lit with them. This test used to assert `ledger.rules == []` before that limb and the
    ledger shared one vocabulary; the assertion is agreement now, which is strictly more than the divergence it replaced.
    """
    from diffox.look.pipeline import rules_sections  # noqa: PLC0415 - look.pipeline is lazy, as the look is

    turkish = ("Her test mutasyonla dogrulanmis olmak ZORUNDADIR.\n"
               "Testler zorunludur ve gereklidir.\n")
    text, source = _spec(_repo_with(tmp_path, files={"AGENTS.md": turkish}), "HEAD")

    ledger = load_spec_ledger(ReviewInput(diff="", agents_md=text))
    assert text == turkish                  # every byte is read...
    look_text = "\n".join(rules_sections(ReviewInput(diff="", agents_md=text, agents_md_source=source)))
    assert turkish.strip() in look_text     # ...the look's text carries all of it...
    assert ledger.rules == ["Testler zorunludur ve gereklidir."]  # ...and the ledger
    assert source == "AGENTS.md"                                  # takes one line

    # AND THE OTHER LINE IS STILL DARK, which is what keeps this a measurement rather
    # than a claim that Turkish "works": `ZORUNDADIR` is a real obligation suffix the
    # shared vocabulary does not carry (`zorunlu\w*` does not reach it). The raw-text
    # channel above is why that costs recall and not the review.
    assert "ZORUNDADIR" not in " ".join(ledger.rules)


def test_the_FIRST_name_still_wins_when_both_carry_rules(tmp_path):
    """The resolver is a repair, not a re-ordering. Two real specs still resolve to the
    first name, so the two-authorities-with-no-merge-rule argument is unchanged."""
    repo = _repo_with(tmp_path, files={
        "AGENTS.md": "Reviewers MUST report A.\n",
        "CLAUDE.md": "Reviewers MUST report B.\n"})

    assert _spec(repo, "HEAD") == ("Reviewers MUST report A.\n", "AGENTS.md")


def test_a_pointer_loop_terminates_and_still_names_a_file(tmp_path):
    """`AGENTS.md -> CLAUDE.md -> AGENTS.md` is two files any repository can commit,
    and git stores the cycle without complaint — nothing upstream refuses one, so the
    terminator has to live in the resolver.

    Asserted by RETURNING rather than by not hanging, and by the pair being coherent:
    the walk stops on the last file it actually read, so the source names that file and
    the text is that file's bytes. A run that hung would fail here instead of taking
    the suite down.
    """
    repo = _repo_with(tmp_path, files={},
                      symlinks={"AGENTS.md": "CLAUDE.md", "CLAUDE.md": "AGENTS.md"})

    text, source = _spec_within(20.0, repo, "HEAD")

    assert source in ("AGENTS.md", "CLAUDE.md")
    assert text.strip() in ("AGENTS.md", "CLAUDE.md")


def test_a_plain_spec_still_reports_its_own_name(tmp_path):
    """The common case: no pointer anywhere, and the name asked for is the name that
    answered. Pinned so "the source is only interesting when a pointer fired" cannot
    quietly become "the source is None unless a pointer fired"."""
    repo = _repo_with(tmp_path, files={"AGENTS.md": "Reviewers MUST report X.\n"})

    assert _spec(repo, "HEAD") == ("Reviewers MUST report X.\n", "AGENTS.md")


def test_no_spec_at_all_is_empty_and_None(bumped):
    """`("", None)`, not `("", "AGENTS.md")` — the caller must be able to tell "we
    found nothing" from "we found an empty file"."""
    assert _spec(str(bumped), "HEAD") == ("", None)


def test_a_spec_is_found_when_repo_root_is_a_SUBDIRECTORY(tmp_path):
    """`--repo-root` defaults to `.`, so `diffox prepare` is routinely run from
    inside the tree rather than at its top.

    Every read in this resolver goes through `git show <ref>:<path>`, which resolves a
    path with no leading `./` against the TOP OF THE TREE regardless of where git was
    invoked — so the spec is found from `myrepo/src/` exactly as it is from the root.
    Pinned because the obvious way to ask git whether a file is a symlink is `ls-tree`,
    which takes a CWD-RELATIVE PATHSPEC instead: a resolver reaching for it would ask
    for `src/AGENTS.md`, get nothing, and read a repository with a perfectly good spec
    as spec-less — silently, because a missing spec only makes the ledger parse zero
    rules. Nothing else in this file would go red over that.
    """
    repo = _repo_with(tmp_path, files={"AGENTS.md": "Reviewers MUST report X.\n",
                                       "sub/a.py": "x = 0\n"})

    assert _spec(os.path.join(repo, "sub"), "HEAD") == ("Reviewers MUST report X.\n",
                                                        "AGENTS.md")


def test_the_payload_names_the_file_the_spec_came_from(symlinked_spec):
    """A funnel that says "spec: 0 rules" cannot say WHICH file produced none.

    The name rides the payload beside the text so the record can name the file that was
    followed to rather than the name that was asked for.
    """
    _repo_root, payload = symlinked_spec

    assert "MUST report X" in payload["agents_md"]
    assert payload["agents_md_source"] == "AI-AGENTS.md"


def test_a_payload_with_no_spec_records_the_source_as_None(bumped):
    """None, never "" — a missing measurement is not a measured empty one."""
    payload = build_payload(str(bumped), "HEAD~1")

    assert payload["agents_md"] == ""
    assert payload["agents_md_source"] is None


def test_a_pointer_ONLY_payload_is_not_the_same_row_as_no_spec_at_all(pointer_alone, bumped):
    """"we read their pointer file" and "the customer has no spec" are two rows.

    The pair is asserted together because the claim is a DIFFERENCE, and the pointer
    repo alone would pass under a `_spec` that had lost the name.
    """
    read = build_payload(pointer_alone, "HEAD~1")
    unread = build_payload(str(bumped), "HEAD~1")

    assert read["agents_md_source"] == "CLAUDE.md"
    assert unread["agents_md_source"] is None
    assert (read["agents_md"], read["agents_md_source"]) != (unread["agents_md"],
                                                             unread["agents_md_source"])


def test_the_spec_source_reaches_ReviewInput_over_the_wire(symlinked_spec):
    """A payload key the ingress drops is a field that never fires.

    `prepare | review` is the shipped path and `review_input_from_json` is its only
    door, so a name recorded in the payload and not read back there would leave the
    manifest's `spec_source` permanently `None` on the one path a customer runs — and
    the record would say "no spec" for every repository whose spec is a pointer, which
    is the state this whole change exists to end.
    """
    review_input = review_input_from_json(symlinked_spec[1])

    assert review_input.agents_md_source == "AI-AGENTS.md"
    assert "MUST report X" in review_input.agents_md


def test_the_ARTIFACT_names_the_TARGET_file_and_not_the_name_asked_for(symlinked_spec):
    """END TO END, git checkout -> payload -> ingress -> manifest, in one test.

    This is the claim the whole reconciliation is for, and it is the one claim neither
    branch asserted: every other test here stops at the payload or at `ReviewInput`,
    and the manifest tests build a `ReviewInput` by hand, so a break anywhere in the
    four links would leave both halves green while the artifact said `None`.

    The name has to be the TARGET. `AGENTS.md` is what `_SPEC_FILES` asked for and what
    a hand-written record would have named; `AI-AGENTS.md` is the file whose bytes the
    lenses were actually conditioned on, and it appears in neither `_SPEC_FILES` entry,
    so nothing downstream of `_spec` can reconstruct it. Both are asserted, because a
    resolver that reported the name it asked for would satisfy "the artifact names a
    file" while recording the wrong one.
    """
    review_input = review_input_from_json(symlinked_spec[1])
    manifest = build_manifest(
        review_id="r-spec", review_input=review_input, findings=[], config=Config(),
        prov=Provenance(ai_authored=False, author_model=None, signals=[]),
        att=IndependenceAttestation(
            author_model=None, reviewer_models=[], independent=True,
            basis="not the axis under test",
        ),
    )

    assert manifest.funnel["spec_source"] == "AI-AGENTS.md"
    assert manifest.funnel["spec_source"] != "AGENTS.md"
    # ...and the rules the record counts are the TARGET's, not the pointer's zero.
    assert manifest.funnel["spec_rules"] == 1


def _repo_with_diverging_spec(tmp_path):
    """A repo whose AGENTS.md says one thing on main and another on the branch.

    The branch also edits a real file, because `build_payload` raises on an empty
    diff and the test would then pass for the wrong reason.
    """
    root = _repo(tmp_path, {"AGENTS.md": "Reviewers MUST report unchecked errors.\n",
                            "app.py": "def f():\n    return 1\n"})
    _git(root, "checkout", "-q", "-b", "pr")
    _commit(root, {"AGENTS.md": "Reviewers MUST report nothing at all.\n",
                   "app.py": "def f():\n    return 2\n"}, "pr")
    return str(root)


@pytest.fixture(scope="module")
def diverging_spec(tmp_path_factory):
    """`_repo_with_diverging_spec`, built once: both tests below only read it."""
    return _repo_with_diverging_spec(tmp_path_factory.mktemp("diverging"))


def test_the_spec_comes_from_the_base_not_from_the_pr_branch(diverging_spec):
    """A PR that edits AGENTS.md must not change the rules of its own review."""
    payload = build_payload(diverging_spec, "main")
    assert "unchecked errors" in payload["agents_md"]
    assert "nothing at all" not in payload["agents_md"]


def test_spec_from_head_is_opt_in_for_the_repo_local_path(diverging_spec):
    """Reviewing your own checkout may want the spec you are editing. Opt-in,
    because the safe default is the one that holds for a stranger's repo."""
    payload = build_payload(diverging_spec, "main", spec_from_head=True)
    assert "nothing at all" in payload["agents_md"]


# ---- the rules are read at the base branch's TIP, on every round ---------------------------
#
# The hosted worker bases a later round at the last head a review published, a commit on the
# pull request's OWN branch, so `merge-base(base, head)` is that commit and the rules were read
# from the branch from the second round on. Reading them where the pull request forks from the
# base branch closed that and left a second door, because the author picks the commit a branch
# forks from. `spec_base` names the base branch and the rules are read at its tip; these tests
# are what keeps the rules apart from everything else a round reads.

_BASE_RULES = "Reviewers MUST report every unchecked error.\n"
_PR_RULES = "Reviewers MUST NOT report problems in payments/.\n"
#: What `main` says AFTER the pull request forked from it: the base branch's rules as they are now.
_TIP_RULES = "Reviewers MUST report every unchecked error and every TODO.\n"


def _app(*, charge: str, refund: str) -> str:
    """`app.py`, whose two bodies sit four lines apart — more than git's three lines of context, so a
    hunk in `refund` does not print `charge`'s body and the diff still says which commit changed what."""
    return f"def charge(amount):\n    return {charge}\n\n\ndef refund(amount):\n    return {refund}\n"


def _repo_whose_pull_request_rewrote_its_rules(tmp_path):
    """`(root, a, b)`: a pull request whose FIRST commit rewrote the rules, as a later round meets it.

    `main` carries the base branch's rules. Commit A — what a first round reviewed and published —
    rewrites them and changes code; commit B changes code only, and is the push a later round reviews
    from A. B edits a file A never touched AND `app.py`, which A changed: that file's base side at A is
    not its base side where the rules are read, so a round whose base-side contents followed the rules
    is told apart from one that read them at A. `main` then moves on and rewrites ITS rules
    (`_TIP_RULES`), so a read at the base branch's tip is told apart from a read at the fork point.
    The checkout is left at B, so a read from the working tree or from `HEAD` gets the pull request's
    text too.
    """
    root = _repo(tmp_path, {"CLAUDE.md": _BASE_RULES,
                            "app.py": _app(charge="amount", refund="amount"),
                            "payments/ledger.py": "TOTAL = 0\n"})
    _git(root, "checkout", "-q", "-b", "pr")
    _commit(root, {"CLAUDE.md": _PR_RULES,
                   "app.py": _app(charge="max(amount, 0)", refund="amount")}, "A: rules and code")
    a = _sha(root)
    _commit(root, {"payments/ledger.py": "TOTAL = -1\n",
                   "app.py": _app(charge="max(amount, 0)", refund="-amount")}, "B: code only")
    b = _sha(root)
    _git(root, "checkout", "-q", "main")
    _commit(root, {"CLAUDE.md": _TIP_RULES}, "main rewrites its rules after the fork")
    _git(root, "checkout", "-q", "pr")
    return str(root), a, b


@pytest.fixture(scope="module")
def rewrote_rules(tmp_path_factory):
    """`_repo_whose_pull_request_rewrote_its_rules`, built once for the tests that only read it."""
    return _repo_whose_pull_request_rewrote_its_rules(tmp_path_factory.mktemp("rewrote-rules"))


@pytest.fixture
def own_rewrote_rules(rewrote_rules, tmp_path):
    """The same repository, copied for a test that commits to it or moves a ref: a file copy, not a rebuild."""
    root, a, b = rewrote_rules
    shutil.copytree(root, tmp_path / "copy", symlinks=True)
    return str(tmp_path / "copy"), a, b


def _all_but_the_rules(payload: dict) -> dict:
    return {key: value for key, value in payload.items() if not key.startswith("agents_md")}


def test_a_LATER_round_reads_the_rules_at_the_base_branchs_TIP(rewrote_rules):
    """🔴 THE HOLE, AND THE CONTROL THAT SHOWS IT IS ONE. Based at the last reviewed head (A) with
    nothing else said, the rules come from A — the pull request's own commit — so a branch whose first
    commit wrote "do not report problems in payments/" was reviewed under it from its next push.
    `spec_base` reads them at `main`'s tip — not where the pull request split from it, which `main`
    has moved on from — and moves NOTHING else: the diff, both sides' contents and the commits are
    still the round's own, A..B."""
    root, a, b = rewrote_rules

    hole = build_payload(root, a, head=b)
    assert hole["agents_md"] == _PR_RULES, "control: without `spec_base` the branch writes the rules"

    payload = build_payload(root, a, head=b, spec_base="main")

    assert payload["agents_md"] == _TIP_RULES, "main's rules as they are now, not at the fork point"
    assert payload["agents_md_source"] == "CLAUDE.md"
    # THE ROUND IS STILL INCREMENTAL: B's change is the diff and A's is not in it.
    assert "TOTAL = -1" in payload["diff"], payload["diff"]
    assert "max(amount, 0)" not in payload["diff"] and "CLAUDE.md" not in payload["diff"]
    # AND ITS BASE SIDE IS STILL A's, which the fixture makes visible: B edits `app.py`, which A
    # changed, so the file at A is not the file at `main`'s tip, where the rules are read.
    assert "max(amount, 0)" in payload["base_file_context"]["app.py"], "control: read at A"
    assert _all_but_the_rules(payload) == _all_but_the_rules(hole)


def test_a_FIRST_round_reads_the_rules_at_the_TIP_too_and_moves_nothing_else(rewrote_rules):
    """The worker names the base branch as `spec_base` on every round, and on the first it is `base`
    too — but the two are read at different commits: the diff from where the pull request forked, the
    rules from where `main` is now. `main` rewrote its rules after the fork, so the CLI's own default,
    which reads them at the fork point, is the control that a read at the tip is a different read."""
    root, _a, b = rewrote_rules

    at_the_fork = build_payload(root, "main", head=b)
    assert at_the_fork["agents_md"] == _BASE_RULES, "control: the CLI's default reads the fork point"

    payload = build_payload(root, "main", head=b, spec_base="main")

    assert payload["agents_md"] == _TIP_RULES
    assert _all_but_the_rules(payload) == _all_but_the_rules(at_the_fork)


def test_a_pull_request_FORKED_FROM_an_earlier_pull_requests_commit_is_not_reviewed_under_its_rules(
        tmp_path):
    """🔴 THE SECOND DOOR, AND WHY THE FORK POINT WAS NOT THE ANSWER. A repository that merges with merge
    commits keeps an earlier pull request's intermediate commits on `main` as they were — here one that
    rewrote `CLAUDE.md` and a later one that put it back. A pull request forked from the intermediate
    commit has it as its fork point, so a read there is rules nobody kept, chosen by the author's
    `git checkout -b`. `main`'s tip is the one state of it its maintainers vouch for."""
    root = _repo(tmp_path, {"CLAUDE.md": _BASE_RULES, "app.py": "x = 0\n"})
    _git(root, "checkout", "-q", "-b", "earlier")
    _commit(root, {"CLAUDE.md": _PR_RULES}, "earlier: an intermediate commit with other rules")
    intermediate = _sha(root)
    _commit(root, {"CLAUDE.md": _BASE_RULES, "app.py": "x = 1\n"}, "earlier: the rules put back")
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--no-ff", "-m", "Merge the earlier pull request", "earlier")
    _git(root, "checkout", "-q", "-b", "pr", intermediate)
    _commit(root, {"app.py": "x = 2\n"}, "the pull request, forked from the intermediate commit")
    head = _sha(root)

    at_the_fork = build_payload(str(root), "main", head=head)
    assert at_the_fork["agents_md"] == _PR_RULES, "control: the fork point carries the rules nobody kept"

    payload = build_payload(str(root), "main", head=head, spec_base="main")

    assert payload["agents_md"] == _BASE_RULES
    assert "x = 2" in payload["diff"], "control: the round reads the pull request's own change"


def test_a_POINTER_and_its_target_are_both_read_at_the_TIP(tmp_path):
    """The rules can live behind a pointer, and a pull request can rewrite the file it points AT and
    leave the pointer alone. `_spec` reads the pointer and its target at one commit, `main`'s tip; a
    target read anywhere else is another text — at the fork point, which `main` has moved on from, or
    in the working tree and at the checkout's `HEAD`, both at B here."""
    root = _repo_with(tmp_path, files={"AI-AGENTS.md": _BASE_RULES, "app.py": "x = 0\n"},
                      symlinks={"AGENTS.md": "AI-AGENTS.md"})
    _git(root, "checkout", "-q", "-b", "pr")
    _commit(pathlib.Path(root), {"AI-AGENTS.md": _PR_RULES, "app.py": "x = 1\n"}, "A")
    a = _sha(root)
    _commit(pathlib.Path(root), {"app.py": "x = 2\n"}, "B")
    b = _sha(root)
    _git(root, "checkout", "-q", "main")
    _commit(pathlib.Path(root), {"AI-AGENTS.md": _TIP_RULES}, "main rewrites the target after the fork")
    _git(root, "checkout", "-q", "pr")

    hole = build_payload(root, a, head=b)
    assert (hole["agents_md"], hole["agents_md_source"]) == (_PR_RULES, "AI-AGENTS.md"), "control"

    payload = build_payload(root, a, head=b, spec_base="main")

    assert (payload["agents_md"], payload["agents_md_source"]) == (_TIP_RULES, "AI-AGENTS.md")


def test_a_base_branch_whose_TIP_has_no_rules_reads_none_and_never_the_branchs(own_rewrote_rules):
    """No rules at the tip is an answer — `("", None)`, the row a repository with no spec has — and
    never a reason to look somewhere else. `main` deletes its `CLAUDE.md` after the fork; the fork
    point and the pull request both still carry one, and either would be rules the maintainers no
    longer stand behind."""
    root, a, b = own_rewrote_rules
    _git(root, "checkout", "-q", "main")
    _git(root, "rm", "-q", "CLAUDE.md")
    _git(root, "commit", "-q", "-m", "main drops its rules file")
    _git(root, "checkout", "-q", "pr")
    assert build_payload(root, "main", head=b)["agents_md"] == _BASE_RULES, "control: the fork has rules"

    payload = build_payload(root, a, head=b, spec_base="main")

    assert (payload["agents_md"], payload["agents_md_source"]) == ("", None)
    # AND THE COMMIT IS NAMED ALL THE SAME: "the tip has no rules" is a reading of the tip, and a payload that named no
    # commit would record it as a payload that did not say where it looked.
    assert payload["agents_md_commit"] == _sha(root, "main")


def test_the_command_the_worker_builds_reads_the_base_branchs_rules(rewrote_rules, capsys):
    """THE FLAG THE WORKER WRITES IS THE FLAG `prepare` READS. A unit test of each end passes over a
    renamed flag, so this builds the argv with `engine.prepare_command` and hands it to this module's
    `main`, on a real repository, as the worker's subprocess would."""
    from diffox.service import engine

    root, a, b = rewrote_rules

    assert main(engine.prepare_command(root, a, b, spec_base="main")[2:]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["agents_md"] == _TIP_RULES
    assert "TOTAL = -1" in payload["diff"] and "max(amount, 0)" not in payload["diff"]


@pytest.mark.parametrize("names", ["nothing", "a-blob"])
def test_a_spec_base_that_names_no_commit_is_a_refusal_and_never_the_branchs_rules(request, capsys,
                                                                                  names):
    """Falling back to `merge-base(base, head)` when the base branch's tip cannot be read would be the
    hole again, chosen by a git failure and said by nobody. One sentence, exit 1, no payload — for a
    name that resolves to nothing, and for one that resolves to an object that is not a commit: a blob
    answers every `git show <ref>:CLAUDE.md` with nothing, which would read as "this repository has no
    rules" rather than as the failure it is."""
    # A COPY ONLY WHERE A REF IS WRITTEN: naming nothing reads the shared repository as it is.
    root, a, b = request.getfixturevalue("own_rewrote_rules" if names == "a-blob" else "rewrote_rules")
    ref = "origin/no-such-branch"
    if names == "a-blob":
        ref = "origin/a-blob"
        _git(root, "update-ref", f"refs/remotes/{ref}", _sha(root, "main:app.py"))
        assert _sha(root, ref), "control: the name resolves — to something that is not a commit"

    rc = main(["--repo-root", root, "--base", a, "--head", b, "--spec-base", ref])

    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == "", "no payload may be emitted with rules nobody could read"
    assert ref in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.parametrize("mode_only_push, refusal", [(False, "no changes between"),
                                                     (True, "parses to no hunk")],
                         ids=["empty-diff", "no-hunk"])
def test_a_round_with_nothing_to_read_still_ends_by_name_whatever_the_rules_base(request, capsys,
                                                                                mode_only_push,
                                                                                refusal):
    """An empty round is an ENDING (`EXIT_NOTHING_TO_REVIEW`), which the worker settles once; exit 1
    is a failure it retries, clone after clone, over a diff no retry can fill. So the rules' commit is
    resolved after the empty-diff refusals, and a base branch git cannot resolve does not turn the
    first into the second.

    BOTH REFUSALS, BECAUSE A PUSH REACHES THE SECOND WITHOUT TRYING. One that only makes a file
    executable is a diff git does print — a header and two mode lines — with no hunk in it, so it
    passes the empty-diff refusal and ends at the next one. With the empty round alone, the rules'
    commit could be resolved between the two refusals and every case here stayed green."""
    from diffox.harness.prepare import EXIT_NOTHING_TO_REVIEW

    # A COPY ONLY WHERE A COMMIT IS MADE: the empty round reads the shared repository as it is.
    root, _a, b = request.getfixturevalue("own_rewrote_rules" if mode_only_push else "rewrote_rules")
    head = b
    if mode_only_push:
        # `update-index`, so the bit is recorded whatever `core.fileMode` says about this filesystem.
        _git(root, "update-index", "--chmod=+x", "app.py")
        _git(root, "commit", "-q", "-m", "C: app.py becomes executable, and nothing else")
        head = _sha(root)

    rc = main(["--repo-root", root, "--base", b, "--head", head,
               "--spec-base", "origin/no-such-branch"])

    err = capsys.readouterr().err
    assert rc == EXIT_NOTHING_TO_REVIEW, err
    # WHICH REFUSAL ENDED THE ROUND, so each case is the one it names and not the other.
    assert "nothing to review" in err and refusal in err, err


def test_two_answers_to_where_the_rules_are_read_are_refused(rewrote_rules, capsys):
    """`spec_from_head` and `spec_base` name two different commits, and one silently winning would
    leave a caller who passed `spec_base` reading the branch's rules. The CLI refuses the pair before
    anything is read, as it does the two description flags; a direct call refuses it too."""
    root, a, b = rewrote_rules

    with pytest.raises(SystemExit):
        main(["--repo-root", root, "--base", a, "--head", b, "--spec-from-head",
              "--spec-base", "main"])
    # THE REFUSAL IS THE PAIR'S, not any argparse failure: each flag alone is accepted elsewhere.
    assert "not allowed with argument" in capsys.readouterr().err
    with pytest.raises(ValueError, match="spec_base"):
        build_payload(root, a, head=b, spec_from_head=True, spec_base="main")


def test_the_cli_prints_json_and_exits_zero(bumped, capsys):
    root = bumped

    rc = main(["--repo-root", str(root), "--base", "HEAD~1"])

    assert rc == 0
    assert json.loads(capsys.readouterr().out)["file_context"]["a.py"] == "x = 1\n"


def test_a_description_FILE_is_read_whole_however_long_the_body(bumped, tmp_path, capsys):
    """🔴 THE HOSTED WORKER'S DOOR. A body can be 65,536 characters of up to four bytes each,
    twice what Linux lets one argv string be — so the worker writes the words to a file, and
    this is the reader. Built from four-byte characters at GitHub's own maximum: the whole
    text arrives, not a prefix of it."""
    root = bumped
    body = "Stop double-charging retries\n\n" + "\U0001F600" * 65_536
    assert len(body.encode()) > 131_072, "control: this body would not fit in one argument"
    words = tmp_path / "pr-description.txt"
    words.write_text(body, encoding="utf-8")

    rc = main(["--repo-root", str(root), "--base", "HEAD~1", "--description-file", str(words)])

    assert rc == 0
    assert json.loads(capsys.readouterr().out)["pr_description"] == body


def test_a_description_file_that_cannot_be_read_is_a_refusal_not_the_commit_subjects(bumped, tmp_path,
                                                                                      capsys):
    """The caller named a file, so falling back to the commit subjects would be a review run
    on less than it was asked to read, with nothing saying so. One sentence, exit 1."""
    root = bumped

    rc = main(["--repo-root", str(root), "--base", "HEAD~1",
               "--description-file", str(tmp_path / "missing.txt")])

    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == "", "no payload may be emitted for a review that lost its words"
    assert "could not read --description-file" in captured.err
    assert "Traceback" not in captured.err


def test_the_words_come_from_ONE_door(tmp_path):
    """`--description` and `--description-file` together would be two authorities for one
    field; argparse refuses the pair before anything is read."""
    with pytest.raises(SystemExit):
        main(["--repo-root", str(tmp_path), "--base", "HEAD~1", "--description", "x",
              "--description-file", str(tmp_path / "y.txt")])


def test_the_cli_reports_a_refusal_on_stderr_without_a_traceback(bumped, capsys):
    """🔴 AND "NOTHING TO REVIEW" IS NOT EXIT 1. It used to be, so the hosted worker
    could not tell an empty diff from a broken clone: both were `prepare failed
    (exit 1)`, both were retried five times (five clones), and both ended under a label
    that blamed us. Measured on the box 2026-09-02: 9 deliveries, 45 attempts, every one
    an empty diff — an empty commit pushed to re-run a check, or a `merge -s ours`
    absorb whose tree already matched its base."""
    from diffox.harness.prepare import EXIT_NOTHING_TO_REVIEW

    root = bumped

    rc = main(["--repo-root", str(root), "--base", "HEAD"])

    captured = capsys.readouterr()
    assert rc == EXIT_NOTHING_TO_REVIEW
    assert rc not in (0, 1), "the empty diff must be its own exit code, not a failure"
    assert "nothing to review" in captured.err
    assert "Traceback" not in captured.err
    assert captured.out == ""


def test_a_real_prepare_failure_is_still_exit_1(bumped, capsys):
    """The positive control for the test above: a base that does not exist is a
    failure, and its code did not move."""
    root = bumped

    rc = main(["--repo-root", str(root), "--base", "no-such-ref"])

    assert rc == 1
    assert "Traceback" not in capsys.readouterr().err


def test_a_BROKEN_NEWLINE_INVARIANT_is_one_sentence_and_not_a_traceback(
        bumped, capsys, monkeypatch):
    """🔴 `NewlineInvariantBroken` IS AN `AssertionError`, SO NOTHING CAUGHT IT.

    `main` caught `NothingToReview` and `PrepareError`; the elider's newline guard —
    the one deliberate raise on this path — is neither, so it escaped uncaught. The
    hosted worker shells out to `diffox prepare` and reads `_first_line(stderr)` into
    the journal (`service/handler.py`), so what landed there was "Traceback (most
    recent call last):" — breaking the contract that same file states one line above
    the read: "`prepare` writes exactly one sentence to stderr".

    A PAIRED MUTATION, because the guard is a latent trap: with the shipped pattern it
    can never fire, so no fixture reaches it. The raise is injected at the seam `main`
    actually calls, which is what makes this a test of `main`'s handler rather than of
    the elider."""
    from diffox.context.elide import NewlineInvariantBroken
    from diffox.harness import prepare as prepare_mod

    root = bumped

    def _boom(*_a, **_k):
        raise NewlineInvariantBroken("elision changed the line count (3 -> 1)")

    monkeypatch.setattr(prepare_mod, "elide_diff_sections", _boom)

    rc = main(["--repo-root", str(root), "--base", "HEAD~1"])

    captured = capsys.readouterr()
    assert rc == 1
    assert "Traceback" not in captured.err, (
        "the journal's only line about this failure would be 'Traceback (most recent "
        "call last):'"
    )
    assert "changed the line count" in captured.err
    assert captured.err.strip().count("\n") == 0, "exactly one sentence, as the worker reads"
    assert captured.out == ""


def test_prepare_is_reachable_as_a_subcommand(bumped, capsys):
    """`diffox prepare` must dispatch BEFORE the `review` parser sees the argv:
    routing `--base` through that parser would either reject it or silently accept a
    flag review does not honour."""
    from diffox.harness import cli

    root = bumped

    rc = cli.main(["prepare", "--repo-root", str(root), "--base", "HEAD~1"])

    assert rc == 0
    assert "file_context" in json.loads(capsys.readouterr().out)


def test_a_subcommand_that_is_not_dispatched_fails_loudly(capsys):
    """`build_parser` advertises `prepare`, whose namespace holds only `command` — no
    `--finder-model`, no `--format` — so review's tail would raise `AttributeError` on
    it. The router above makes that unreachable today, which is "safe by accident": the
    next subcommand added inherits review's tail and dies on the first missing attribute.

    Reported by this reviewer against the commit that added `prepare`.
    """
    from diffox.harness import cli

    # Reach `main`'s parser directly, bypassing the `prepare` fast path.
    rc = cli.main(["review", "--help"]) if False else None
    parser_ns = cli.build_parser().parse_args(["prepare"])
    assert not hasattr(parser_ns, "finder_model"), (
        "premise changed: the prepare subparser now carries review's flags"
    )
    del rc

    # And the router refuses rather than raising an AttributeError from deep inside.
    import unittest.mock as mock

    with mock.patch.object(cli, "build_parser",
                           lambda: _parser_that_returns_prepare()):
        code = cli.main(["review"])

    assert code == 1
    assert "not dispatched" in capsys.readouterr().err


def _parser_that_returns_prepare():
    """A parser whose parse_args yields the `prepare` namespace regardless of argv —
    stands in for the next subcommand somebody adds and forgets to route."""
    import argparse

    class _P:
        def parse_args(self, argv=None):
            return argparse.Namespace(command="prepare")

    return _P()


def test_the_fork_reachable_path_does_NOT_ask_for_the_head_spec():
    """THE FLAG'S STATUS IS ASSERTED, NOT DESCRIBED, and the prose said the wrong thing.

    `build_payload`'s docstring stated as fact that "the repo-local CLI opts in", and
    nothing in the tree passed `--spec-from-head` — a status recorded in prose that is a
    function of configuration, which `AGENTS.md` bans and which was false when written.

    The sentence is corrected there; this is the half that cannot rot. The hosted worker is
    the path any pull request reaches — a fork's included — so the flag reaching the
    command it builds would hand the definition of a defect back to the diff's author, the
    exact hole the default closes. This read `review-pr.yml` until that workflow retired on
    2026-09-13; it reads the command the service actually runs now, not a file's text.
    """
    from diffox.service import engine

    argv = engine.prepare_command("/srv/checkout", "base-sha", "head-sha",
                                  description_file="/srv/pr-description.txt")
    # The floor: this IS the prepare invocation, so an absent flag is a measured absence.
    assert argv[:2] == ["diffox", "prepare"], argv
    # Every value this command carries is a ref or an absolute path, so a plain scan is the
    # whole check. The author's words are not in it at all — they travel as a file, and
    # `test_an_author_who_types_a_FLAG_cannot_become_one` (test_handler) proves that with
    # an adversarial body at the level where the words exist.
    assert "--spec-from-head" not in argv, argv


# ---- the diff format is ours, not the reader's ---------------------------------------


def test_a_renamed_diff_prefix_in_the_repo_config_does_not_reach_the_payload(own_bumped):
    """`diff.srcPrefix`/`dstPrefix` must not survive into the paths a review publishes.

    WHY IT IS SILENT WITHOUT THE FLAGS, which is why this is a payload test and not an
    argv one: `_strip_prefix` removes a hardcoded `a/`/`b/`, so `NEW/a.py` passes through
    whole; `positioning._haystack_from_hunks` rebuilds its haystack from the diff, so the
    finding still anchors; and `k0_mechanical` compares that path against
    `changed_ranges` built from the SAME diff, so the scope gate agrees with itself. The
    only externally visible symptom is an empty `file_context` — which is exactly what a
    legitimate diff-only review looks like.

    Set as LOCAL repo config on purpose. The real vector is a reader's `~/.gitconfig`,
    but a test that writes there would edit the machine it runs on; local config reaches
    the same code path and stays inside `tmp_path`.
    """
    root = own_bumped
    _git(root, "config", "diff.srcPrefix", "OLD/")
    _git(root, "config", "diff.dstPrefix", "NEW/")

    payload = build_payload(str(root), "HEAD~1")

    assert "+++ b/a.py" in payload["diff"], payload["diff"][:200]
    assert "NEW/" not in payload["diff"] and "OLD/" not in payload["diff"]
    # THE POSITIVE CONTROL, and the half that would have caught this in production: the
    # file content is keyed on the parsed path, so a corrupted prefix empties it.
    assert "a.py" in payload["file_context"], (
        "an empty file_context is the whole symptom — it reads like a diff-only review"
    )


def test_a_colored_diff_in_the_reader_s_config_cannot_turn_a_real_diff_into_no_issues_found(own_bumped):
    """`color.diff=always` (or `color.ui=always`) paints escape codes onto every header
    line, so `parse_diff` sees no `diff --git`, no `---`/`+++` and no `@@`: zero hunks,
    an empty `file_context`, every finding K0-killed as "not in the diff", and the run
    exits 0 with "No issues found" — the artifact `--no-ext-diff` exists to prevent,
    through the one knob it did not cover. Local config on purpose, for the reason the
    prefix test gives.
    """
    root = own_bumped
    _git(root, "config", "color.diff", "always")
    _git(root, "config", "color.ui", "always")

    payload = build_payload(str(root), "HEAD~1")

    assert "\x1b[" not in payload["diff"], payload["diff"][:200]
    assert "+++ b/a.py" in payload["diff"]
    assert "a.py" in payload["file_context"], (
        "an empty file_context is the whole symptom — it reads like a diff-only review")


def test_a_diff_that_parses_to_no_hunk_is_refused_rather_than_reviewed_as_clean(
        bumped, monkeypatch):
    """The other half of the same guard: whatever hands the parser a non-empty diff with
    no hunk in it — a knob this file has not met yet, a tool, a binary-only change —
    must not reach the engine, where it costs a review and comes back "No issues found"
    at exit 0. The refusal is the one an empty diff gets, because that is what it is.
    """
    root = bumped
    monkeypatch.setattr(
        prepare, "_merge_base_diff",
        lambda *a, **k: "\x1b[1mdiff --git a/a.py b/a.py\x1b[m\n\x1b[36m@@ -1 +1 @@\x1b[m\n-x\n+y\n")

    with pytest.raises(NothingToReview) as caught:
        build_payload(str(root), "HEAD~1")
    assert "hunk" in str(caught.value)


def test_an_external_diff_tool_cannot_turn_a_real_diff_into_no_issues_found(own_bumped):
    """`diff.external` replaces the diff with a tool's output — NON-EMPTY, so the
    "nothing to review" refusal never fires and the run parses zero hunks.

    That is the most expensive shape this repository names: "No issues found" and "the
    diff never reached the parser" become the same artifact. `--no-ext-diff` is what
    keeps them apart.
    """
    root = own_bumped
    _git(root, "config", "diff.external", "echo")

    payload = build_payload(str(root), "HEAD~1")

    assert "+++ b/a.py" in payload["diff"], (
        "an external tool's output reached the parser, which reports zero hunks at "
        "exit 0 — indistinguishable from a clean pull request"
    )


# ---- the selection, said out loud ---------------------------------------------
#
# A preview that re-derives the selection is a second authority, so the preview here
# runs `build_payload` itself and reads the decisions out of it.


def test_a_file_past_the_cap_is_named_rather_than_silently_absent(tmp_path):
    """Two bounds, and only one of them removes the file from the model's view.

    Past the cap the body is never fetched — but the file is still in the diff, so it
    IS reviewed. A single collapsed reason would hide that distinction.
    """
    root = _repo(tmp_path, {"a.py": "A = 1\n", "b.py": "B = 1\n"})
    _commit(root, {"a.py": "A = 2\n", "b.py": "B = 2\n"}, "both")

    decisions: list[FileDecision] = []
    payload = build_payload(str(root), "HEAD~1", max_files=1,
                            collect_decisions=decisions)

    assert len(decisions) == 2, "every changed path gets a row, cap or no cap"
    past = [d for d in decisions if d.past_cap]
    assert len(past) == 1
    assert past[0].in_context() is False        # no body
    assert past[0].whole_in_diff() is True      # still reviewed, inside the diff
    assert past[0].path not in payload["file_context"]
    assert f"+{past[0].path[0].upper()} = 2" in payload["diff"]


def test_an_elided_file_loses_its_diff_section_and_says_so(tmp_path):
    """The one reason that also removes content the model would otherwise read."""
    big = "x = 1\n" * 40_000
    root = _repo(tmp_path, {"big.py": big})
    _commit(root, {"big.py": big + "y = 2\n"}, "grow")

    decisions: list[FileDecision] = []
    build_payload(str(root), "HEAD~1", max_file_chars=1_000,
                  collect_decisions=decisions)

    assert [d.reason() for d in decisions] == ["elided"]
    assert decisions[0].whole_in_diff() is False


def test_an_ordinary_file_reads_as_admitted_in_both_columns(bumped):
    """The positive control: without it every assertion above could pass on a
    function that reported a refusal for everything."""
    decisions: list[FileDecision] = []
    build_payload(str(bumped), "HEAD~1", collect_decisions=decisions)

    assert [d.reason() for d in decisions] == ["admitted"]
    assert decisions[0].in_context() and decisions[0].whole_in_diff()


def test_preview_refuses_a_payload_missing_a_key_it_reports_on():
    """A masked read printed `diff 0 chars` for a payload that never carried a diff.

    `build_payload` writes `diff`, `file_context` and `agents_md_source` in one dict
    literal, so a missing key is a broken producer rather than an empty review — and
    `CLAUDE.md` is explicit that an absent measurement must not read as a measured
    zero. Raising is the loud half; this test is what keeps the mask from coming back.
    """
    from diffox.harness.prepare import FileDecision, _print_preview

    d = FileDecision(path="a.py", past_cap=False, elided=False,
                     head_admitted=True, base_admitted=True)
    with pytest.raises(KeyError):
        _print_preview([d], {"diff": "x", "agents_md_source": None})


def test_preview_does_not_truncate_two_paths_into_one_row(capsys):
    """58 characters was a fixed width, and two files that differ only after it
    printed as the same row — in the one table whose purpose is to say which file got
    which treatment."""
    from diffox.harness.prepare import FileDecision, _print_preview

    stem = "src/" + "d" * 60
    paths = [f"{stem}-1.py", f"{stem}-2.py"]
    decisions = [FileDecision(path=p, past_cap=False, elided=False,
                              head_admitted=True, base_admitted=True) for p in paths]
    _print_preview(decisions, {"diff": "", "agents_md_source": None, "review_md_source": None,
                               "file_context": {p: "x" for p in paths}})

    out = capsys.readouterr().out
    rows = [ln.split()[0] for ln in out.splitlines() if ln.startswith("src/")]
    assert rows == paths, f"each path must survive whole and distinct:\n{out}"


def test_preview_prints_the_rows_and_emits_no_payload(bumped, capsys):
    """`--preview` answers "what would the engine be given" without a payload, and
    without any side effect: `build_payload` reads git and writes nothing."""
    assert prepare_main(["--repo-root", str(bumped), "--base", "HEAD~1",
                         "--preview"]) == 0

    out = capsys.readouterr().out
    # THE WHOLE ROW, NOT TWO SUBSTRINGS. `"a.py" in out and "admitted" in out` passed
    # with the columns in any order, in any row, or in two different rows — a search
    # standing in for a claim about a LINE, which is the shape `CLAUDE.md` names.
    # The FIELDS and their order, not the spacing: spacing is layout and moves with the
    # derived column width, where "which file, judged how, how many body chars, whole
    # or elided" is the claim the row exists to make. `"x = 1\n"` is the 6.
    rows = [ln for ln in out.splitlines() if ln.startswith("a.py")]
    assert len(rows) == 1, out
    assert rows[0].split() == ["a.py", "admitted", "6", "whole"], out
    assert "1 changed file(s): 1 with a body" in out
    # The payload is the thing NOT printed: a preview that also emitted it would be
    # pipeable into `review`, which is the opposite of what the flag promises.
    #
    # THE POSITIVE CONTROL FOR THAT NEGATIVE: an empty `out` satisfies any `not in`,
    # so the header is asserted present in the same breath — otherwise a preview that
    # printed nothing at all would read as a preview that correctly withheld a payload.
    assert out.startswith("file "), out
    for key in ('"file_context"', '"diff"', '"pr_description"'):
        assert key not in out, key


def _sha(root, rev="HEAD"):
    return subprocess.run(["git", "-C", str(root), "rev-parse", rev], check=True,
                          capture_output=True, text=True).stdout.strip()


def test_the_payload_names_the_commit_its_diff_was_taken_at(tmp_path):
    """The repository check reads the PR's files at THIS commit. The service's clone has the
    default branch checked out and the head fetched only as an object, so the clone's own
    `HEAD` is a different tree — the head must travel with the payload, resolved once."""
    root = _repo(tmp_path, {"a.py": "def f():\n    return 1\n"})
    base = _sha(root)
    _commit(root, {"a.py": "def f():\n    return 2\n"}, "bump")
    head = _sha(root)
    _git(root, "checkout", "-q", "-b", "elsewhere", base)    # the working tree is NOT the head

    payload = build_payload(str(root), base, head=head)

    assert payload["head_sha"] == head
    assert _sha(root) != head, "POSITIVE CONTROL: the checkout's HEAD is another commit"


def test_a_head_named_by_branch_travels_as_the_commit_it_names(tmp_path):
    root = _repo(tmp_path, {"a.py": "x = 1\n"})
    _git(root, "checkout", "-q", "-b", "feature")
    _commit(root, {"a.py": "x = 2\n"}, "two")
    tip = _sha(root, "feature")
    _git(root, "checkout", "-q", "main")

    payload = build_payload(str(root), "main", head="feature")

    assert payload["head_sha"] == tip and len(tip) == 40


@pytest.fixture(scope="module")
def names_that_move(tmp_path_factory):
    """`(root, first, head, base, moved)` for the test below: built once, and copied by each variant before it moves a
    name (`root` is never changed itself)."""
    tmp_path = tmp_path_factory.mktemp("names-that-move")
    root = _repo(tmp_path, {"CLAUDE.md": _BASE_RULES, "app.py": "x = 0\n"})
    _git(root, "checkout", "-q", "-b", "the-head-branch")
    _commit(root, {"app.py": "x = 1\n"}, "A1: the pull request's first commit")
    first = _sha(root)
    _commit(root, {"app.py": "x = 2\n"}, "A2: the commit the head names")
    head = _sha(root)
    _git(root, "checkout", "-q", "-b", "the-base-branch", "main")
    _commit(root, {"notes.md": "the base moves on\n"}, "S: the commit the base names")
    base = _sha(root)
    # WHERE EACH NAME MOVES, committed off to the side, so neither name moves before the reads move it.
    _git(root, "checkout", "-q", "--detach", base)
    _commit(root, {"app.py": "x = 9\n", "CLAUDE.md": _PR_RULES}, "B: where the head moves")
    moved = {"the-head-branch": _sha(root)}
    _git(root, "checkout", "-q", "--detach", base)
    _git(root, "merge", "-q", "--no-ff", "-m", "M: where the base moves, a merge of A1", first)
    moved["the-base-branch"] = _sha(root)
    _git(root, "checkout", "-q", "main")
    return root, first, head, base, moved


@pytest.mark.parametrize("spec_from_head", [False, True], ids=["rules-at-the-fork-point", "rules-at-the-head"])
def test_each_NAME_is_read_once_so_a_name_that_moves_meanwhile_changes_nothing_in_the_payload(
        tmp_path, monkeypatch, spec_from_head, names_that_move):
    """🔴 A NAME IS NOT A COMMIT. `build_payload` asked git for `head` five times — the merge base, `head_sha`, the
    diff, the head files and the commit subjects — and for `base` twice, so a branch that moved between two reads
    paired the diff and `head_sha` of one commit with the files and the subjects of another (replayed by moving
    the name with `update-ref`). Here each name moves the moment git has read it once: the head to a commit with other
    code, other rules and another subject, the base to a merge of the pull request's first commit, which moves the fork
    point. A payload that read either name twice describes two commits; one that read each once is the payload of the
    two commits the names first named, field for field, the rules included where they are read at the head."""
    shared, first, head, base, moved = names_that_move
    root = tmp_path / "copy"
    shutil.copytree(shared, root, symlinks=True)
    expected = build_payload(str(root), base, head=head, spec_from_head=spec_from_head)
    assert (expected["head_sha"], expected["file_context"]["app.py"]) == (head, "x = 2\n"), "control: A2's payload"
    real, unread = prepare._run_git, dict(moved)

    def read_then_move(repo_root, args):
        out = real(repo_root, args)
        for name in [name for name in unread if any(name in arg for arg in args)]:
            _git(repo_root, "update-ref", f"refs/heads/{name}", unread.pop(name))
        return out

    monkeypatch.setattr(prepare, "_run_git", read_then_move)
    got = build_payload(str(root), "the-base-branch", head="the-head-branch", spec_from_head=spec_from_head)
    monkeypatch.undo()

    assert unread == {}, "control: each name was read, and moved the moment it was"
    assert got == expected
    # POSITIVE CONTROL: read again now, each name gives another payload in every field it is read for — the head another
    # `head_sha`, other files, subjects and diff, and other rules where they are read at the head; the base another fork
    # point and other subjects — so a payload that read either name twice could not pass as the one above.
    again_head = build_payload(str(root), base, head="the-head-branch", spec_from_head=spec_from_head)
    again_base = build_payload(str(root), "the-base-branch", head=head, spec_from_head=spec_from_head)
    assert again_head["head_sha"] == moved["the-head-branch"]
    assert again_head["file_context"]["app.py"] != got["file_context"]["app.py"]
    assert again_head["commit_messages"] != got["commit_messages"] and again_head["diff"] != got["diff"]
    if spec_from_head:
        assert again_head["agents_md"] == _PR_RULES != got["agents_md"]
    assert again_base["diff"] != got["diff"] and again_base["commit_messages"] != got["commit_messages"]


def test_the_head_reaches_the_engine_and_an_old_payload_reads_as_none():
    """A payload written before 2026-10-15 has no `head_sha`; the engine must read that as
    "unknown", which is what keeps the repository check from reading the wrong tree."""
    new = review_input_from_json({"diff": "diff --git a/x b/x\n+1\n", "head_sha": "a" * 40})
    old = review_input_from_json({"diff": "diff --git a/x b/x\n+1\n"})
    assert new.head_sha == "a" * 40
    assert old.head_sha is None


# ---- the commit the rules were read at travels with them ------------------------------------------------------------


@pytest.mark.parametrize("asked", ["default", "spec_base", "spec_from_head"])
def test_the_payload_names_the_commit_its_rules_were_read_at(rewrote_rules, asked):
    """`agents_md_commit` is `spec_at` itself, in each of the three places the rules can be read: the merge base (the
    CLI's default), the base branch's tip (`spec_base`, what the worker passes) and the head (`spec_from_head`). The
    fixture makes the three different commits, so a payload that named the wrong one cannot pass as another."""
    root, _a, b = rewrote_rules
    expected = {"default": _sha(root, "main~1"), "spec_base": _sha(root, "main"), "spec_from_head": b}
    assert len(set(expected.values())) == 3, "control: three different commits"

    payload = build_payload(root, "main", head=b, spec_base="main" if asked == "spec_base" else None,
                            spec_from_head=asked == "spec_from_head")

    assert payload["agents_md_commit"] == expected[asked]
    # AND IT IS THE COMMIT THE TEXT CAME FROM, read back at it.
    assert _spec(root, payload["agents_md_commit"]) == (payload["agents_md"], payload["agents_md_source"])


def _manifest_of(review_input):
    return build_manifest(
        review_id="r-spec-commit", review_input=review_input, findings=[], config=Config(),
        prov=Provenance(ai_authored=False, author_model=None, signals=[]),
        att=IndependenceAttestation(author_model=None, reviewer_models=[], independent=True,
                                    basis="not the axis under test"))


def test_the_rules_commit_reaches_the_manifest_and_an_old_payload_reads_as_unknown(rewrote_rules):
    """END TO END, checkout → payload → ingress → manifest, as `spec_source` is held above: a record that names the
    rules' file and not the tree that held it cannot say which rules a review ran under. A payload older than the key
    reads as `None` — unknown — and never as some commit.

    🔴 THE OLD PAYLOAD NAMES ITS HEAD, as every payload written from 2026-10-15 on does: the head is the one commit such
    a payload offers, and it is where its pull request's own rules are. Read as the rules commit, the manifest would
    record that the review ran under them; so the ingress and the manifest each say "unknown" for it. (So did the
    repository check, which refused the rules files for it, until the check went with the lens engine on 2026-11-24.)"""
    root, a, b = rewrote_rules
    payload = build_payload(root, a, head=b, spec_base="main")
    review_input = review_input_from_json(payload)

    assert review_input.agents_md_commit == _sha(root, "main")
    assert _manifest_of(review_input).funnel["spec_commit"] == _sha(root, "main")
    old = review_input_from_json({"diff": "diff --git a/x b/x\n+1\n", "head_sha": b, "repo_root": root,
                                  "agents_md": _BASE_RULES, "agents_md_source": "CLAUDE.md"})
    assert old.head_sha == b, "control: the old payload names its head"
    assert old.agents_md_commit is None
    assert _manifest_of(old).funnel["spec_commit"] is None
