# tests/context/test_git_context_is_derived_once_and_blamed_per_file.py
"""`git_context` is paid for ONCE per review, and blame is one process per FILE.

Two costs, both wall clock and both bought nothing:

  * The same derivation ran THREE times per review from the same inputs — in
    `packer.build_context_pack`, in `review.review_id_for` and in
    `manifest.build_manifest` — each one a fresh `git log` per file and a fresh
    `git blame` per changed range. `CLAUDE.md`: "two halves of one operation must be
    derived from one resolved value".
  * Blame ran one subprocess PER RANGE. Measured on a real 32k-commit clone:
    110 / 562 / 3,431 ranges cost 21.8s / 71.8s / 343.9s. `git blame` takes `-L`
    more than once, so a file's ranges are one process, and the porcelain output is
    the same records in the same order.

Byte-identical output is the contract of both changes: the tests below compare the
derived `GitContext` against the per-range derivation, not against a fixture.
"""
import subprocess

from diffox.config import Config
from diffox.context import git_context as gc
from diffox.models import ChangedRange, ReviewInput
from diffox.llm.client import ToolRun
from diffox.review import review
from tests.look.review_fixtures import Looker


_BODY = "\n".join(f"line {i}" for i in range(1, 41)) + "\n"


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, text=True)


def _repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "app" / "pay.py").write_text(_BODY)
    _git(repo, "init", "-q")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t",
         "commit", "-q", "-m", "seed")
    return repo


def _counting(monkeypatch):
    """Every git subprocess `git_context` starts, by its first argument."""
    calls: list[list[str]] = []
    real = gc._run_git

    def spy(repo_root, args):
        calls.append(list(args))
        return real(repo_root, args)

    monkeypatch.setattr(gc, "_run_git", spy)
    return calls


def _per_range(repo_root, ranges):
    """The derivation this change replaces: one blame per range, read directly."""
    blame = {}
    for r in ranges:
        out = gc._run_git(repo_root, ["blame", "-L", f"{r.start_line},{r.end_line}",
                                     "--porcelain", "--", r.file])
        for sha, final_line in gc._parse_porcelain_blame(out or ""):
            blame[f"{r.file}:{final_line}"] = sha
    return blame


def test_two_ranges_in_one_file_are_one_blame_process(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    calls = _counting(monkeypatch)
    ranges = [ChangedRange(file="app/pay.py", start_line=3, end_line=5),
              ChangedRange(file="app/pay.py", start_line=30, end_line=32)]
    got = gc.git_context(ReviewInput(diff="", repo_root=str(repo)), ranges)

    assert [c[0] for c in calls].count("blame") == 1
    # Positive control: the one process covered BOTH ranges, and the result is the
    # per-range derivation byte for byte.
    assert set(got.blame) == {f"app/pay.py:{n}" for n in (3, 4, 5, 30, 31, 32)}
    assert got.blame == _per_range(str(repo), ranges)


def test_a_range_past_the_end_of_the_file_still_blames_the_others(tmp_path,
                                                                  monkeypatch):
    """`-L` past EOF fails the WHOLE invocation, and the per-range path skipped only
    that range. Reachable: ranges carry PR-head line numbers and the clone's working
    tree is the default branch."""
    repo = _repo(tmp_path)
    _counting(monkeypatch)
    ranges = [ChangedRange(file="app/pay.py", start_line=3, end_line=5),
              ChangedRange(file="app/pay.py", start_line=90, end_line=95)]
    got = gc.git_context(ReviewInput(diff="", repo_root=str(repo)), ranges)

    assert set(got.blame) == {f"app/pay.py:{n}" for n in (3, 4, 5)}
    assert got.blame == _per_range(str(repo), ranges)


_DIFF = """diff --git a/app/pay.py b/app/pay.py
index 1111111..2222222 100644
--- a/app/pay.py
+++ b/app/pay.py
@@ -3,1 +3,2 @@
 line 3
+        amount = 0
@@ -30,1 +31,2 @@
 line 30
+        amount = 1
"""


class _Quiet(Looker):
    """`Looker` without its read of `src/caller.py`, a file this repository does not have."""

    def __init__(self):
        super().__init__({"comments": []})

    def run_tools(self, **kw):
        return ToolRun(self.verdict, [], 1, self.stop)


def test_a_review_derives_git_context_once(tmp_path, monkeypatch):
    """One file with two ranges: ONE `git log` and ONE `git blame` for the whole
    review. The old code ran 3 x (1 log + 2 blames) = 9.

    THROUGH THE LOOK since the lens engine was deleted on 2026-11-24 (step 6b-3): its pack,
    the review id and the manifest are the three readers, and the look's own fake answers
    the intent (`tests/look/review_fixtures.Looker`), its tool loop with no comment."""
    repo = _repo(tmp_path)
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()
    calls = _counting(monkeypatch)
    review_input = ReviewInput(
        diff=_DIFF, pr_description="clamp", repo_root=str(repo), head_sha=head,
        file_context={"app/pay.py": _BODY}, base_file_context={"app/pay.py": _BODY},
    )
    review(review_input, _Quiet(), Config())

    heads = [c[0] for c in calls]
    assert heads.count("log") == 1, heads
    assert heads.count("blame") == 1, heads
