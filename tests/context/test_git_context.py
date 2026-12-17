import re
import subprocess

from diffox.models import ReviewInput, ChangedRange, GitContext
from diffox.context.git_context import git_context


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True, text=True)


def test_git_context_empty_without_repo_root():
    ri = ReviewInput(diff="", repo_root=None)
    gc = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=2)])
    assert isinstance(gc, GitContext)
    assert gc.blame == {}
    assert gc.file_history == {}
    assert gc.prior_pr_comments == []


def test_git_context_from_real_repo(plain):
    ri = ReviewInput(diff="", repo_root=str(plain))
    gc = git_context(ri, [ChangedRange(file="three.py", start_line=1, end_line=3)])

    assert set(gc.blame) == {"three.py:1", "three.py:2", "three.py:3"}
    for sha in gc.blame.values():
        assert re.fullmatch(r"[0-9a-f]{40}", sha)
    assert "three.py" in gc.file_history
    assert any("add foo" in line for line in gc.file_history["three.py"])
    # Full 40-hex sha, not the abbreviated %h: %h's length varies with repo object
    # count and core.abbrev, so the same logical input would produce different
    # history text on different machines and a governance replay could not reproduce
    # the prompt this context feeds.
    for line in gc.file_history["three.py"]:
        assert re.fullmatch(r"[0-9a-f]{40} .*", line), line
    assert gc.prior_pr_comments == []


# --- degradation / hardening tests -------------------------------------------------
# git is an optional enrichment source: every failure must skip that datum and
# never raise. The helpers below build a repo that does not depend on the
# developer's global/system git config.

import pytest  # noqa: E402

from diffox.context import git_context as gcmod  # noqa: E402


def _isolate_git_config(monkeypatch):
    """Neuter global/system git config for this test *and* for the git children
    that `git_context` itself spawns (they inherit os.environ)."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")


def _make_repo(tmp_path, name="repo"):
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "commit.gpgsign", "false")
    return repo


def _commit(repo, path, text, message):
    (repo / path).write_text(text)
    _git(repo, "add", path)
    _git(repo, "commit", "-m", message)


@pytest.fixture(scope="module")
def plain(tmp_path_factory):
    """ONE repository for the read-only edge cases below, built once: a commit `add foo` holding `foo.py` (one line),
    `two.py`, `three.py` and `dirty.py`; then `dirty.py` edited and `untracked.py` written without committing, and
    `outside.txt` beside the repository. No test writes to it: a test that changes the repository builds its own."""
    with pytest.MonkeyPatch.context() as mp:
        _isolate_git_config(mp)
        repo = _make_repo(tmp_path_factory.mktemp("plain"))
        for name, text in (("foo.py", "a = 1\n"), ("two.py", "a = 1\nb = 2\n"),
                           ("three.py", "a = 1\nb = 2\nc = 3\n"), ("dirty.py", "a = 1\n")):
            (repo / name).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-m", "add foo")
    (repo / "dirty.py").write_text("a = 1\nb = 2\n")
    (repo / "untracked.py").write_text("z = 0\n")
    (repo.parent / "outside.txt").write_text("secret\n")
    return repo


def test_missing_repo_root_directory_degrades_to_empty(tmp_path, monkeypatch):
    _isolate_git_config(monkeypatch)
    ri = ReviewInput(diff="", repo_root=str(tmp_path / "does-not-exist"))
    gc = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=3)])
    assert gc.blame == {}
    assert gc.file_history == {}


def test_directory_that_is_not_a_repo_degrades_to_empty(tmp_path, monkeypatch):
    _isolate_git_config(monkeypatch)
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "foo.py").write_text("a = 1\n")
    ri = ReviewInput(diff="", repo_root=str(plain))
    gc = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=1)])
    assert gc.blame == {}
    assert gc.file_history == {}


def test_repo_with_no_commits_degrades_to_empty(tmp_path, monkeypatch):
    _isolate_git_config(monkeypatch)
    repo = _make_repo(tmp_path)
    (repo / "foo.py").write_text("a = 1\n")
    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=1)])
    assert gc.blame == {}
    assert gc.file_history == {}


def test_untracked_file_is_skipped_but_tracked_file_survives(plain, monkeypatch):
    _isolate_git_config(monkeypatch)
    assert (plain / "untracked.py").exists(), "POSITIVE CONTROL: the untracked file is on disk"

    ri = ReviewInput(diff="", repo_root=str(plain))
    gc = git_context(
        ri,
        [
            ChangedRange(file="untracked.py", start_line=1, end_line=1),
            ChangedRange(file="foo.py", start_line=1, end_line=1),
        ],
    )
    assert set(gc.blame) == {"foo.py:1"}
    assert set(gc.file_history) == {"foo.py"}


def test_nonexistent_path_in_repo_is_skipped(plain, monkeypatch):
    _isolate_git_config(monkeypatch)
    repo = plain

    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="ghost.py", start_line=1, end_line=4)])
    assert gc.blame == {}
    assert gc.file_history == {}


def test_path_escaping_the_repo_is_skipped(plain, monkeypatch):
    """A path from the diff must not be able to read outside the work tree."""
    _isolate_git_config(monkeypatch)
    assert (plain / ".." / "outside.txt").exists(), "POSITIVE CONTROL: the path resolves to a real file"

    ri = ReviewInput(diff="", repo_root=str(plain))
    gc = git_context(ri, [ChangedRange(file="../outside.txt", start_line=1, end_line=1)])
    assert gc.blame == {}
    assert gc.file_history == {}


def test_path_that_looks_like_an_option_is_not_parsed_as_a_flag(plain, monkeypatch):
    """`--all` is the payload precisely because it *succeeds* when `--` is missing.

    The previous payload (`--output=/tmp/pwned`) was vacuous: with `--` present it
    is an absent path, and with `--` removed `git log --output=FILE` exits 0 having
    written the log to FILE and printed nothing — so `blame == {} and
    file_history == {}` held either way, and the assertion was in fact the
    observable signature of a successful arbitrary file write. `--all` instead
    makes git print real history when the separator is gone.
    """
    _isolate_git_config(monkeypatch)
    repo = plain

    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="--all", start_line=1, end_line=1)])
    assert gc.blame == {}
    assert gc.file_history == {}


def test_detached_head_still_produces_blame(tmp_path, monkeypatch):
    _isolate_git_config(monkeypatch)
    repo = _make_repo(tmp_path)
    _commit(repo, "foo.py", "a = 1\nb = 2\n", "add foo")
    _commit(repo, "foo.py", "a = 1\nb = 22\n", "edit foo")
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    _git(repo, "checkout", "--detach", head)

    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=2)])
    assert set(gc.blame) == {"foo.py:1", "foo.py:2"}
    assert len(gc.file_history["foo.py"]) == 2


def test_end_line_past_eof_never_raises(plain, monkeypatch):
    """git clamps `-L 1,99` on a 2-line file (>=2.50); older gits error and we skip.

    Either way: no exception, and no blame key for a line that does not exist.
    """
    _isolate_git_config(monkeypatch)

    ri = ReviewInput(diff="", repo_root=str(plain))
    gc = git_context(ri, [ChangedRange(file="two.py", start_line=1, end_line=99)])
    assert set(gc.blame) <= {"two.py:1", "two.py:2"}
    assert "two.py" in gc.file_history


def test_start_line_past_eof_skips_that_range_only(plain, monkeypatch):
    """git refuses `-L 50,99` on a 2-line file; drop the range, keep the history."""
    _isolate_git_config(monkeypatch)

    ri = ReviewInput(diff="", repo_root=str(plain))
    gc = git_context(
        ri,
        [
            ChangedRange(file="two.py", start_line=50, end_line=99),
            ChangedRange(file="two.py", start_line=1, end_line=1),
        ],
    )
    assert set(gc.blame) == {"two.py:1"}
    assert "two.py" in gc.file_history


def test_missing_git_binary_degrades_to_empty(plain, monkeypatch):
    _isolate_git_config(monkeypatch)
    repo = plain

    def _boom(*args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory: 'git'")

    monkeypatch.setattr(gcmod.subprocess, "run", _boom)
    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=1)])
    assert gc.blame == {}
    assert gc.file_history == {}


def test_subprocess_timeout_degrades_to_empty(plain, monkeypatch):
    _isolate_git_config(monkeypatch)
    repo = plain

    def _hang(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=["git"], timeout=kwargs.get("timeout", 30))

    monkeypatch.setattr(gcmod.subprocess, "run", _hang)
    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=1)])
    assert gc.blame == {}
    assert gc.file_history == {}


def test_every_git_invocation_passes_a_timeout(plain, monkeypatch):
    """No subprocess may block forever."""
    _isolate_git_config(monkeypatch)
    repo = plain

    real_run = gcmod.subprocess.run
    seen: list[object] = []

    def _spy(*args, **kwargs):
        seen.append(kwargs.get("timeout"))
        return real_run(*args, **kwargs)

    monkeypatch.setattr(gcmod.subprocess, "run", _spy)
    ri = ReviewInput(diff="", repo_root=str(repo))
    git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=1)])
    assert seen
    assert all(isinstance(t, (int, float)) and t > 0 for t in seen)


def test_no_shell_is_used(plain, monkeypatch):
    """argv must be a list with shell=False — diff-supplied paths are untrusted."""
    _isolate_git_config(monkeypatch)
    repo = plain

    real_run = gcmod.subprocess.run
    calls: list[tuple] = []

    def _spy(cmd, *args, **kwargs):
        calls.append((cmd, kwargs.get("shell", False)))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(gcmod.subprocess, "run", _spy)
    ri = ReviewInput(diff="", repo_root=str(repo))
    git_context(ri, [ChangedRange(file="foo.py; rm -rf /", start_line=1, end_line=1)])
    assert calls
    for cmd, shell in calls:
        assert isinstance(cmd, list)
        assert shell is False
        assert "--" in cmd  # path is always after a `--` separator


def test_malformed_porcelain_output_yields_no_blame(plain, monkeypatch):
    _isolate_git_config(monkeypatch)
    repo = plain

    monkeypatch.setattr(gcmod, "_run_git", lambda root, args: "not porcelain at all\n\x00\n")
    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=1)])
    assert gc.blame == {}
    # Output that is not a `<40-hex sha> <subject>` record is not history. This
    # previously surfaced verbatim (`["not porcelain at all", "\x00"]`) — the same
    # hole that let `log.showSignature`'s gpg text be presented to the finders.
    assert gc.file_history == {}


def test_non_utf8_file_content_does_not_raise(tmp_path, monkeypatch):
    """`blame --porcelain` echoes raw file bytes, so git's stdout is not valid UTF-8.

    `_run_git` decodes with `errors="replace"`, so no UnicodeDecodeError is ever
    raised here — the undecodable bytes land in the porcelain *content* lines,
    which are discarded, and the header lines (pure ASCII) still parse. This test
    pins that the blame survives intact rather than the file being skipped.
    (The `ValueError` arm of `_run_git`'s except clause is exercised by
    `test_nul_byte_in_path_degrades_to_empty`, not by this test.)
    """
    _isolate_git_config(monkeypatch)
    repo = _make_repo(tmp_path)
    (repo / "foo.py").write_bytes(b'a = 1\nb = "caf\xe9 \xff"\n')
    _git(repo, "add", "foo.py")
    _git(repo, "commit", "-m", "latin1 content")

    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=2)])
    assert set(gc.blame) == {"foo.py:1", "foo.py:2"}
    assert gc.file_history["foo.py"]


def test_non_utf8_commit_message_does_not_raise(tmp_path, monkeypatch):
    _isolate_git_config(monkeypatch)
    repo = _make_repo(tmp_path)
    (repo / "foo.py").write_text("a = 1\n")
    _git(repo, "add", "foo.py")
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-F", "-"],
        input=b"add \xff\xfe foo\n", check=True, capture_output=True,
    )

    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=1)])
    assert set(gc.blame) == {"foo.py:1"}
    assert gc.file_history["foo.py"]  # decoded lossily rather than crashing


def test_output_is_deterministic_and_ordered(tmp_path, monkeypatch):
    """Identical repo state + identical input -> byte-identical structure and key order."""
    _isolate_git_config(monkeypatch)
    repo = _make_repo(tmp_path)
    _commit(repo, "b.py", "x = 1\nx = 2\n", "add b")
    _commit(repo, "a.py", "y = 1\ny = 2\n", "add a")

    ranges = [
        ChangedRange(file="b.py", start_line=2, end_line=2),
        ChangedRange(file="a.py", start_line=2, end_line=2),
        ChangedRange(file="b.py", start_line=1, end_line=1),
    ]
    ri = ReviewInput(diff="", repo_root=str(repo))
    first = git_context(ri, ranges)
    second = git_context(ri, list(reversed(ranges)))

    assert list(first.blame.items()) == list(second.blame.items())
    assert list(first.file_history.items()) == list(second.file_history.items())
    # files sorted, then ranges by ascending start line
    assert list(first.blame) == ["a.py:2", "b.py:1", "b.py:2"]
    assert list(first.file_history) == ["a.py", "b.py"]


def test_uncommitted_lines_report_the_all_zero_sha(plain, monkeypatch):
    """Documents current behaviour: working-tree lines blame to 000...0."""
    _isolate_git_config(monkeypatch)

    ri = ReviewInput(diff="", repo_root=str(plain))
    gc = git_context(ri, [ChangedRange(file="dirty.py", start_line=1, end_line=2)])
    assert gc.blame["dirty.py:2"] == "0" * 40
    assert gc.blame["dirty.py:1"] != "0" * 40


def test_empty_changed_list_returns_empty_context(plain, monkeypatch):
    _isolate_git_config(monkeypatch)
    gc = git_context(ReviewInput(diff="", repo_root=str(plain)), [])
    assert gc.blame == {}
    assert gc.file_history == {}
    assert gc.prior_pr_comments == []


@pytest.mark.parametrize(
    "start,end,expected",
    [
        # start clamped up to 1  -> -L 1,2
        (0, 2, {"three.py:1", "three.py:2"}),
        # start clamped up to 1, end clamped up to start -> -L 1,1
        (-5, 1, {"three.py:1"}),
        # inverted range: end clamped up to start -> -L 3,3
        (3, 1, {"three.py:3"}),
    ],
)
def test_degenerate_line_numbers_are_clamped_not_dropped(
    plain, monkeypatch, start, end, expected
):
    """Pin the exact keys each clamp produces.

    Asserting only `all(... for sha in gc.blame.values())` was vacuous over an
    empty dict: both `max()` clamps in `git_context` could be deleted (making git
    reject every range and yield no blame at all) and the test stayed green.
    """
    _isolate_git_config(monkeypatch)

    ri = ReviewInput(diff="", repo_root=str(plain))
    gc = git_context(ri, [ChangedRange(file="three.py", start_line=start, end_line=end)])
    assert set(gc.blame) == expected
    assert all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in gc.blame.values())
    assert "three.py" in gc.file_history


# --- content/config forgery: git output is not a trusted channel ------------------
# `blame --porcelain` echoes raw file bytes and `log --format=%s` echoes raw commit
# subjects, so *reviewed content* reaches the parser. It must never be able to
# invent a sha, invent a line number, crash the run, or add a history entry.


def _head(repo):
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


_FORGERIES = {
    "carriage-return": b"\r",      # rewritten to \n by universal-newline decoding
    "vertical-tab": b"\x0b",       # str.splitlines() only
    "form-feed": b"\x0c",          # str.splitlines() only
    "file-separator": b"\x1c",     # str.splitlines() only
    "u0085-nel": b"\xc2\x85",      # str.splitlines() only
    "u2028-ls": b"\xe2\x80\xa8",   # str.splitlines() only
}


@pytest.fixture(scope="module")
def forged(tmp_path_factory):
    """`(repo, head)`: ONE commit holding every forging file below, so every line of each blames to `head`. Read-only."""
    repo = _make_repo(tmp_path_factory.mktemp("forged"))
    for name, sep in _FORGERIES.items():
        (repo / f"{name}.py").write_bytes(b"HASH = 'x" + sep + b"c" * 40 + b" 1 1 1'\n")
    (repo / "line.py").write_bytes(b"HASH = 'x\r" + b"c" * 40 + b" 1 99999 1'\n")
    (repo / "huge.py").write_bytes(b"HASH = 'x\r" + b"e" * 40 + b" 1 " + b"9" * 5000 + b" 1'\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "add foo")
    return repo, _head(repo)


@pytest.mark.parametrize("name", list(_FORGERIES))
def test_file_content_cannot_forge_a_blame_sha(forged, name):
    """None of these bytes terminate a line for git, but Python treats them as one.

    `blame --porcelain` writes content lines as TAB + raw bytes + LF. If the raw
    bytes contain any of these, a Python-level split restarts a "line" at column 0
    where the anchored `_BLAME_HDR` can match — letting the reviewed file dictate
    the sha recorded for its own lines.
    """
    repo, head = forged

    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file=f"{name}.py", start_line=1, end_line=1)])
    assert gc.blame == {f"{name}.py:1": head}


def test_file_content_cannot_fabricate_a_blame_line_number(forged):
    """A forged header can also name a line the file does not have."""
    repo, head = forged

    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="line.py", start_line=1, end_line=1)])
    assert set(gc.blame) == {"line.py:1"}
    assert gc.blame["line.py:1"] == head


def test_huge_line_number_in_file_content_does_not_raise(forged):
    """`int()` refuses >4300-digit strings, and the blame parse runs outside the
    only try/except — so an unbounded `(\\d+)` let reviewed content abort the whole
    review, not just this datum."""
    repo, head = forged

    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="huge.py", start_line=1, end_line=1)])
    assert gc.blame == {"huge.py:1": head}


def test_commit_subject_cannot_forge_a_history_line(tmp_path, monkeypatch):
    """`%s` passes control bytes through verbatim; only LF separates history lines."""
    repo = _make_repo(tmp_path)
    (repo / "foo.py").write_text("a = 1\n")
    _git(repo, "add", "foo.py")
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-F", "-"],
        input=b"chore: bump\x0c" + b"b" * 40 + b" forged history line\n",
        check=True, capture_output=True,
    )

    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=1)])
    hist = gc.file_history["foo.py"]
    assert len(hist) == 1, hist
    assert hist[0].startswith(_head(repo) + " ")
    assert not any(ln.startswith("b" * 40) for ln in hist)


# --- pathspecs are wildmatch patterns unless told otherwise -----------------------


def test_bracketed_path_history_is_not_glob_matched(tmp_path, monkeypatch):
    """`app/[id]/page.ts` is a Next.js/Remix dynamic route, and `[id]` is a
    character class to git's default wildmatch pathspec. Without
    `--literal-pathspecs` the history is that of `app/i/page.ts` while the blame
    is that of the real file: one GitContext describing two different files,
    exit code 0, silent."""
    repo = _make_repo(tmp_path)
    (repo / "app" / "[id]").mkdir(parents=True)
    (repo / "app" / "i").mkdir(parents=True)
    (repo / "app" / "[id]" / "page.ts").write_text("bracket1\nbracket2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "add the bracket route")
    real_sha = _head(repo)
    for i in range(13):
        (repo / "app" / "i" / "page.ts").write_text(f"decoy {i}\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-m", f"decoy {i}")

    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="app/[id]/page.ts", start_line=1, end_line=2)])

    assert gc.file_history["app/[id]/page.ts"] == [f"{real_sha} add the bracket route"]
    assert set(gc.blame) == {"app/[id]/page.ts:1", "app/[id]/page.ts:2"}
    assert set(gc.blame.values()) == {real_sha}


# --- ambient git configuration must not change the output -------------------------


def _hostile_global_config(tmp_path, monkeypatch, body: str):
    cfg = tmp_path / "hostile.gitconfig"
    cfg.write_text(body)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))


def test_history_is_unaffected_by_global_log_follow(tmp_path, monkeypatch):
    """`log.follow` is a common dotfile setting and applies exactly when one
    pathspec is passed, so the same ReviewInput yields a different *set of commits*
    — and a different rendered_prefix hash — on two machines."""
    repo = _make_repo(tmp_path)
    _commit(repo, "old.py", "a = 1\n", "c1 add old")
    _commit(repo, "old.py", "a = 2\n", "c2 edit old")
    _git(repo, "mv", "old.py", "new.py")
    _git(repo, "commit", "-m", "c3 rename")

    ri = ReviewInput(diff="", repo_root=str(repo))
    clean = git_context(ri, [ChangedRange(file="new.py", start_line=1, end_line=1)])

    _hostile_global_config(tmp_path, monkeypatch, "[log]\n\tfollow = true\n")
    hostile = git_context(ri, [ChangedRange(file="new.py", start_line=1, end_line=1)])

    assert clean.file_history == hostile.file_history
    assert len(clean.file_history["new.py"]) == 1


def test_history_is_unaffected_by_global_log_show_signature(tmp_path, monkeypatch):
    """`log.showSignature` prepends gpg/ssh verification text to stdout with rc=0.
    GitHub signs every web-UI commit, so this is easy to hit."""
    key = tmp_path / "id_ed25519"
    try:
        subprocess.run(
            ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key), "-C", "t@example.com"],
            check=True, capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError):  # pragma: no cover
        pytest.skip("ssh-keygen unavailable")
    allowed = tmp_path / "allowed_signers"
    allowed.write_text(f"t@example.com {(tmp_path / 'id_ed25519.pub').read_text().strip()}\n")

    repo = _make_repo(tmp_path)
    _git(repo, "config", "gpg.format", "ssh")
    _git(repo, "config", "user.signingkey", str(key) + ".pub")
    _git(repo, "config", "gpg.ssh.allowedSignersFile", str(allowed))
    (repo / "foo.py").write_text("a = 1\n")
    _git(repo, "add", "foo.py")
    try:
        _git(repo, "commit", "-S", "-m", "signed commit")
    except subprocess.CalledProcessError:  # pragma: no cover
        pytest.skip("git build cannot ssh-sign commits")

    ri = ReviewInput(diff="", repo_root=str(repo))
    clean = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=1)])

    _hostile_global_config(tmp_path, monkeypatch, "[log]\n\tshowSignature = true\n")
    hostile = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=1)])

    assert clean.file_history == hostile.file_history
    assert hostile.file_history["foo.py"] == [f"{_head(repo)} signed commit"]


def test_non_commit_lines_are_dropped_from_history(plain, monkeypatch):
    """Belt and braces for future config noise: only `<40-hex> ...` is history."""
    repo = plain

    noise = (
        "gpg: Signature made Mon 21 Jul 2025 11:02:31 CEST\n"
        "gpg: Good signature from \"Test <t@example.com>\" [ultimate]\n"
        + "a" * 40 + " real commit subject\n"
        "warning: something else entirely\n"
    )
    monkeypatch.setattr(gcmod, "_run_git", lambda root, args: noise)
    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=1)])
    assert gc.file_history["foo.py"] == ["a" * 40 + " real commit subject"]


def test_ambient_git_dir_cannot_redirect_the_repo(tmp_path, monkeypatch):
    """An absolute `GIT_DIR` in the environment overrides `-C <repo_root>`, so
    blame and history would silently describe a different repository."""
    other = _make_repo(tmp_path, name="other")
    _commit(other, "foo.py", "OTHER REPO\n", "commit in the OTHER repo")
    real = _make_repo(tmp_path, name="real")
    _commit(real, "foo.py", "REAL REPO\n", "commit in the REAL repo")

    # Resolve before poisoning the environment: `_head` shells out too, and an
    # ambient GIT_DIR redirects it exactly the way it used to redirect the code.
    real_sha = _head(real)

    ri = ReviewInput(diff="", repo_root=str(real))
    clean = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=1)])

    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    hijacked = git_context(ri, [ChangedRange(file="foo.py", start_line=1, end_line=1)])

    assert clean.file_history == hijacked.file_history
    assert clean.blame == hijacked.blame
    assert hijacked.file_history["foo.py"] == [f"{real_sha} commit in the REAL repo"]


# --- porcelain field semantics ----------------------------------------------------


def test_blame_keys_use_the_final_file_line_not_the_original(tmp_path, monkeypatch):
    """`<sha> <orig-line> <final-line> [<n>]`: ChangedRange coordinates are new-file
    line numbers, so field 3 is the one that must key `blame`.

    Every other repo the suite builds happens to blame ranges where orig == final,
    so capturing field 2 instead left the whole suite green while producing keys
    that point at the wrong lines and the wrong commits.
    """
    repo = _make_repo(tmp_path)
    _commit(repo, "g.py", "old1\nold2\nold3\n", "base")
    base_sha = _head(repo)
    _commit(repo, "g.py", "new1\nnew2\nold1\nold2\nold3\n", "prepend two lines")
    head_sha = _head(repo)
    assert base_sha != head_sha

    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="g.py", start_line=1, end_line=5)])

    assert set(gc.blame) == {f"g.py:{i}" for i in range(1, 6)}
    assert gc.blame["g.py:1"] == head_sha
    assert gc.blame["g.py:2"] == head_sha
    assert gc.blame["g.py:3"] == base_sha
    assert gc.blame["g.py:4"] == base_sha
    assert gc.blame["g.py:5"] == base_sha


def test_nul_byte_in_path_degrades_to_empty(plain, monkeypatch):
    """A NUL in a diff-supplied path reaches `subprocess.run`, which raises
    `ValueError: embedded null byte` — the live use of the `ValueError` arm."""
    repo = plain

    ri = ReviewInput(diff="", repo_root=str(repo))
    gc = git_context(ri, [ChangedRange(file="fo\x00o.py", start_line=1, end_line=1)])
    assert gc.blame == {}
    assert gc.file_history == {}
