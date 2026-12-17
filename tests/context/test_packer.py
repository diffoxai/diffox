# tests/context/test_packer.py
"""`build_context_pack` wires the deterministic builders together: hunks, ranges, symbols, the blast radius and the git
context. The prefix it also rendered for every lens call, and the tests of that rendering, went on 2026-11-25 (step 8 of
the one-engine removal; `context/packer`'s docstring)."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from diffox.models import ReviewInput, ContextPack
from diffox.context.packer import build_context_pack

PY = (
    "def helper(x):\n"
    "    return x + 1\n"
    "\n"
    "\n"
    "class Greeter:\n"
    "    def greet(self, name):\n"
    "        return helper(name)\n"
)


DIFF = (
    "diff --git a/a.py b/a.py\n"
    "--- a/a.py\n"
    "+++ b/a.py\n"
    "@@ -1,2 +1,2 @@\n"
    " def helper(x):\n"
    "-    return x\n"
    "+    return x + 1\n"
)


def test_build_context_pack_wires_everything():
    ri = ReviewInput(diff=DIFF, file_context={"a.py": PY})
    pack = build_context_pack(ri)

    assert isinstance(pack, ContextPack)
    assert [h.file for h in pack.hunks] == ["a.py"]
    assert any(r.file == "a.py" for r in pack.changed_ranges)
    assert any(s.name == "helper" for s in pack.changed_symbols)


def test_build_context_pack_wires_blast_radius():
    """pack.blast is really blast_radius(...) output.

    Kills `blast = []`, which silently empties the blast radius the risk score
    reads (`understand/risk.score_risk`).
    """
    helper_py = "def helper(x):\n    return x + 1\n"
    caller_py = "def use(n):\n    return helper(n)\n"
    diff = (
        "diff --git a/helper.py b/helper.py\n"
        "--- a/helper.py\n"
        "+++ b/helper.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def helper(x):\n"
        "-    return x\n"
        "+    return x + 1\n"
    )
    pack = build_context_pack(ReviewInput(
        diff=diff,
        file_context={"caller.py": caller_py, "helper.py": helper_py},
    ))

    by_symbol = {b.symbol: b for b in pack.blast}
    assert "helper.py:helper" in by_symbol, f"blast lost the changed symbol: {pack.blast}"
    assert "caller.py:use" in by_symbol["helper.py:helper"].callers


_GIT_CONFIG_ARGS = [
    "-c", "user.name=Packer Test",
    "-c", "user.email=packer@example.invalid",
    "-c", "commit.gpgsign=false",
    "-c", "init.defaultBranch=main",
]


def _packer_git_env() -> dict[str, str]:
    """Environment that a developer's ~/.gitconfig cannot reach into."""
    env = dict(os.environ)
    env.update({
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "Packer Test",
        "GIT_AUTHOR_EMAIL": "packer@example.invalid",
        "GIT_AUTHOR_DATE": "2020-01-01T00:00:00+0000",
        "GIT_COMMITTER_NAME": "Packer Test",
        "GIT_COMMITTER_EMAIL": "packer@example.invalid",
        "GIT_COMMITTER_DATE": "2020-01-01T00:00:00+0000",
    })
    return env


def _packer_git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *_GIT_CONFIG_ARGS, *args],
        check=True, capture_output=True, text=True, env=_packer_git_env(),
    )


def test_build_context_pack_wires_git_context(tmp_path):
    """pack.git is really git_context(...) output.

    Kills `git = GitContext()`. No fixture anywhere else in the repo sets
    repo_root, so without this the packer -> git_context wire has zero
    discriminating coverage.
    """
    if shutil.which("git") is None:
        pytest.skip("git binary not available")

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text("def calc(x):\n    return x * 2\n", encoding="utf-8")
    _packer_git(repo, "init")
    _packer_git(repo, "add", "mod.py")
    _packer_git(repo, "commit", "-m", "initial")

    diff = (
        "diff --git a/mod.py b/mod.py\n"
        "--- a/mod.py\n"
        "+++ b/mod.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def calc(x):\n"
        "-    return x\n"
        "+    return x * 2\n"
    )
    pack = build_context_pack(ReviewInput(
        diff=diff,
        file_context={"mod.py": (repo / "mod.py").read_text(encoding="utf-8")},
        repo_root=str(repo),
    ))

    assert pack.git.blame, "git_context was not called (or returned an empty GitContext)"
    assert all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in pack.git.blame.values())
    assert any(key.startswith("mod.py:") for key in pack.git.blame)
