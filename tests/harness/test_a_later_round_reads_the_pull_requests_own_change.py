"""A later round shows the pull request's own change, in the files its push touched (`prepare.build_payload`'s
`pr_base`).

THE DEFECT, ON TWO ROUNDS OF THIS REPOSITORY (2026-11-13). A later round's diff was `<last reviewed head>..<head>`, the
push. A push that RESTORES what the pull request had deleted or edited is, in that range, code being added: on one, the
whole round was three files byte-identical to the fork point, read as `[added]` beside a description that deleted
them; on the other, a whole file and a 132-line block came back the same way. Both rounds were replayed against the fix.

Four representative rounds, each on real git in `tmp_path`, because the question is what git's two ranges say: a restore
beside a real change, a partial restore, a first round, and the flag as the worker writes it.
"""
from __future__ import annotations

import json
import subprocess

from diffox.harness.prepare import EXIT_NOTHING_TO_REVIEW, build_payload, main
from diffox.look.leads import diff_files

_A = "def a():\n    return 1\n"
_TEST = "".join(f"def test_{i}():\n    assert {i} == {i}\n\n" for i in range(6))
_BLOCKS = ("".join(f"KEEP_{i} = {i}\n" for i in range(5))
           + "".join(f"BLOCK_X_{i} = {i}\n" for i in range(6))
           + "".join(f"MIDDLE_{i} = {i}\n" for i in range(5))
           + "".join(f"BLOCK_Y_{i} = {i}\n" for i in range(6))
           + "".join(f"TAIL_{i} = {i}\n" for i in range(5)))


def _git(root, *args) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True).stdout


def _write(root, files: dict) -> None:
    for name, body in files.items():
        path = root / name
        if body is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)


def _commit(root, files: dict, message: str) -> str:
    """Apply `files` (`None` deletes one) and commit; the new commit's id."""
    _write(root, files)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)
    return _git(root, "rev-parse", "HEAD").strip()


def _pull_request(tmp_path, base: dict, first: dict):
    """`(root, a)`: `main` holding `base`, and a branch `pr` whose first push `a` applied `first` — the head a first
    round reviewed and published, and so the later round's `--base`."""
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "T")
    _commit(tmp_path, base, "base")
    _git(tmp_path, "checkout", "-q", "-b", "pr")
    return str(tmp_path), _commit(tmp_path, first, "first push")


def _sections(payload: dict) -> dict:
    return diff_files(payload["diff"])


def test_a_restored_file_beside_a_real_change_is_not_in_the_round(tmp_path):
    """The whole-file restore, beside a real change. The restored file has no section, no head body and no base side;
    the file the push really changed is shown as the pull request changes it — its first push's edit included, since
    that is the change against `main` — with its base side read at the fork point, the revision the diff starts from.
    The commit subjects stay the push's. And `c.py`, which only the FIRST push changed, stays out: the round is the pull
    request's own change in the files THIS push touched, and the first round already read `c.py`."""
    root, a = _pull_request(tmp_path, {"a.py": _A, "c.py": _A, "tests/test_t.py": _TEST},
                            {"a.py": _A + "X = 1\n", "c.py": _A + "C = 1\n", "tests/test_t.py": None})
    b = _commit(tmp_path, {"tests/test_t.py": _TEST, "a.py": _A + "X = 1\nY = 2\n"}, "the test stays, and Y")

    payload = build_payload(root, a, head=b, pr_base="main")

    assert list(_sections(payload)) == ["a.py"], payload["diff"]
    assert "test_t.py" not in payload["diff"] and "c.py" not in payload["file_context"]
    assert "tests/test_t.py" not in payload["file_context"]
    assert "tests/test_t.py" not in payload["base_file_context"]
    assert {text for _, text in _sections(payload)["a.py"]["added"]} == {"X = 1", "Y = 2"}
    assert payload["base_file_context"]["a.py"] == _A, "the base side is read where the diff starts"
    assert payload["commit_messages"] == ["the test stays, and Y"], "the subjects are still the push's"


def test_a_PARTIAL_restore_is_context_and_never_an_addition(tmp_path):
    """The partial restore: the first push deleted blocks X and Y of one file, the next one put X back. The file is
    still changed (Y is gone), so it stays in the round — as Y's deletion, with X nowhere among the added lines."""
    root, a = _pull_request(tmp_path, {"f.py": _BLOCKS},
                            {"f.py": "".join(line + "\n" for line in _BLOCKS.splitlines()
                                             if not line.startswith(("BLOCK_X", "BLOCK_Y")))})
    restored = "".join(line + "\n" for line in _BLOCKS.splitlines() if not line.startswith("BLOCK_Y"))
    b = _commit(tmp_path, {"f.py": restored}, "X stays")

    shown = _sections(build_payload(root, a, head=b, pr_base="main"))["f.py"]

    assert shown["added"] == [], shown
    assert shown["removed"] == [f"BLOCK_Y_{i} = {i}" for i in range(6)]


def test_a_FIRST_round_is_byte_identical_with_or_without_pr_base(tmp_path):
    """On a first round `--base` is the base branch, whose fork point is the merge base: nothing moves."""
    root, _a = _pull_request(tmp_path, {"a.py": _A, "tests/test_t.py": _TEST},
                             {"a.py": _A + "X = 1\n", "tests/test_t.py": None})
    b = _commit(tmp_path, {"tests/test_t.py": _TEST, "b.py": "B = 1\n"}, "second push")

    without = build_payload(root, "main", head=b)

    assert json.dumps(build_payload(root, "main", head=b, pr_base="main"), sort_keys=True) == json.dumps(
        without, sort_keys=True)
    assert "tests/test_t.py" not in without["diff"], "control: a first round never showed the restored file"


def test_the_flag_the_worker_writes_is_the_flag_prepare_reads(tmp_path, capsys):
    """`engine.prepare_command(..., pr_base=...)` handed to this module's `main`, as the worker's subprocess would:
    a restore-only push ends by name (`EXIT_NOTHING_TO_REVIEW`), with no payload."""
    from diffox.service import engine

    root, a = _pull_request(tmp_path, {"a.py": _A, "tests/test_t.py": _TEST}, {"tests/test_t.py": None})
    b = _commit(tmp_path, {"tests/test_t.py": _TEST}, "the test stays")

    assert main(engine.prepare_command(root, a, b, spec_base="main")[2:]) == 0, "control: without the flag"
    capsys.readouterr()

    assert main(engine.prepare_command(root, a, b, spec_base="main", pr_base="main")[2:]) == EXIT_NOTHING_TO_REVIEW
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "nothing the pull request still changes" in captured.err
