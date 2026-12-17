"""The touch picture is drawn from the pull request's HEAD — with real git, the service's own clone-and-fetch
sequence, and the product's real commands from end to end.

🔴 THE TEST THAT WOULD HAVE CAUGHT IT. `engine.clone_command` checks out the repository's DEFAULT branch and
`engine.fetch_head_command` brings the pull request's head as a ref that nobody checks out — `prepare` reads git
objects and never needed a file. `diffox touch` reads FILES, and it was pointed at the clone: every picture was
drawn from the default branch. A pull request that added or renamed a source file got none, and every test and
every measurement of the picture had been run on an archive of the head or on a fake `run` that wrote the answer.

So nothing here is a fake. The "origin" is a real repository on this disk (no network), the clone is made by
`engine.clone_command`'s own argv with the one element that names GitHub replaced by that path, the head is
fetched by `engine.fetch_head_command` verbatim, the payload is `diffox prepare`'s, and the step is the handler's
own `_start_touch` over the handler's own `_run` — which starts a real `git` and a real `diffox touch`.

THE TESTS THAT ONLY READ A PULL REQUEST SHARE ONE: its origin, its clone and its payload are built once per module
(`pull_request`, `two_pushes`), and each test's step runs in a workspace of its own beside that clone. The step writes
nothing into the clone — the first test holds exactly that — and a test that changes an origin changes a copy.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import pathlib
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from diffox.harness import cli
from diffox.service import engine, handler
from diffox.service.identity import ReviewTarget

_PR = 7
_TARGET = ReviewTarget(installation_id=7, repo="acme/widgets", pr=_PR, head_sha=None)

_FRESH = "def fresh(x):\n    return x + 1\n"
_CALLS_FRESH = "from lib.added import fresh\n\n\ndef {name}():\n    return fresh(1)\n"
_HELPER = "def helper(x):\n    return x * 2\n"


def _git(root, *args) -> str:
    # The committer as `-c` and not as two `git config` calls per origin: every git process is a measurable share here.
    done = subprocess.run(["git", "-C", str(root), "-c", "user.email=t@example.com", "-c", "user.name=T", *args],
                          check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _write(root, files: dict) -> None:
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")


def _origin(tmp_path, base_extra=None) -> pathlib.Path:
    """A repository with a default branch `main` and a pull request's head beside it.

    THE HEAD ADDS A SOURCE FILE (`lib/added.py`) WHOSE CALLER IS ALREADY THERE, on both branches and unchanged
    (`app/caller.py` imports it — the pull request restores a module the default branch is missing), AND
    RENAMES ANOTHER (`lib/old_name.py` -> `lib/new_name.py`, with an edit). On the default branch the first file
    does not exist and the second has its old name: a walk of that tree cannot draw this pull request."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _write(origin, {"app/caller.py": _CALLS_FRESH.format(name="run"), "lib/old_name.py": _HELPER,
                    "lib/steady.py": "def steady():\n    return 0\n", "README.md": "widgets\n",
                    "assets/logo.png": "not really a picture\n", "package-lock.json": "{}\n"})
    _git(origin, "add", "-A")
    if base_extra is not None:
        base_extra(origin)      # after the `add -A`, which would take an index entry with no file back out
    _git(origin, "commit", "-q", "-m", "base")
    _git(origin, "checkout", "-q", "-b", "feature")
    _write(origin, {"lib/added.py": _FRESH})
    _git(origin, "mv", "lib/old_name.py", "lib/new_name.py")
    _write(origin, {"lib/new_name.py": _HELPER + "\n\ndef more(x):\n    return helper(x)\n"})
    # BY NAME, not `add -A`: an index entry with no file under it (the submodule's) would be staged as removed.
    _git(origin, "add", "lib/added.py", "lib/new_name.py")
    _git(origin, "commit", "-q", "-m", "head")
    # WHERE GITHUB KEEPS A PULL REQUEST'S HEAD on the base repository, and what `fetch_head_command` asks for.
    _git(origin, "update-ref", f"refs/pull/{_PR}/head", "refs/heads/feature")
    _git(origin, "checkout", "-q", "main")
    return origin


def _cloned(tmp_path, origin) -> tuple[pathlib.Path, pathlib.Path, str]:
    """The workspace, the clone in it and the head's sha, by the service's own two git commands.

    `clone_command`'S ARGV WITH ONE ELEMENT REPLACED: it names `https://github.com/<repo>.git`, which a test may
    not reach, so that element is the origin's path. Every flag is the product's — asserted, so a flag the
    product gains (a `--branch`, a `--no-checkout`) changes this clone with it. The fetch is run as built."""
    work = tmp_path / "work"
    work.mkdir()
    clone = work / "repo"
    argv = engine.clone_command(_TARGET, str(clone))
    assert argv[:3] == ["git", "clone", "--no-tags"] and argv[3].startswith("https://github.com/") and len(argv) == 5
    argv[3] = str(origin)
    subprocess.run(argv, check=True, capture_output=True)
    subprocess.run(engine.fetch_head_command(_TARGET), cwd=str(clone), check=True, capture_output=True)
    return work, clone, _git(clone, "rev-parse", engine.pull_head_ref(_PR))


def _prepared(clone, head, base="origin/main") -> str:
    """`diffox prepare` as the handler asks for it (`engine.prepare_command`), run in this process. Its stdout is taken
    here rather than through `capsys`, so a module's fixture can prepare a payload once."""
    argv = engine.prepare_command(str(clone.resolve()), base, head)
    assert argv[:2] == ["diffox", "prepare"]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cli.main(argv[1:]) == 0
    return out.getvalue()


def _workspace(tmp_path) -> pathlib.Path:
    """A test's own workspace, beside a clone a module's fixture made."""
    work = tmp_path / "work"
    work.mkdir()
    return work


@pytest.fixture(scope="module")
def pull_request(tmp_path_factory):
    """`_origin`'s pull request, cloned and prepared once: the origin, the clone, the head and the payload.

    THE ORIGIN ALSO HOLDS `unrelated`, a branch with no history in common with `main`, for the test of a base like
    that. To every other test the clone is the same with one more remote branch: nothing here reads the list."""
    base = tmp_path_factory.mktemp("pull-request")
    origin = _origin(base)
    _git(origin, "checkout", "-q", "--orphan", "unrelated")
    _git(origin, "rm", "-rq", "--cached", ".")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "another history")
    _git(origin, "checkout", "-q", "-f", "main")
    _work, clone, head = _cloned(base, origin)
    return SimpleNamespace(origin=origin, clone=clone, head=head, payload=_prepared(clone, head))


def _copy_of(origin, tmp_path) -> pathlib.Path:
    """A test's own copy of a module's origin, to commit to."""
    return pathlib.Path(shutil.copytree(origin, tmp_path / "origin", symlinks=True))


def _state_of(clone) -> dict:
    """Everything of the clone a checkout could move: `HEAD`, the index (its bytes and its mtime), every file
    under `.git` by size and mtime, the worktree by content, and what git says of it — asked with
    `GIT_OPTIONAL_LOCKS=0`, because a plain `git status` REFRESHES the index and would be the thing that
    moved it."""
    dot = clone / ".git"
    index = dot / "index"
    quiet = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    return {
        "HEAD": (dot / "HEAD").read_text(),
        "index": (hashlib.sha256(index.read_bytes()).hexdigest(), index.stat().st_mtime_ns),
        "git files": {str(p.relative_to(dot)): (p.stat().st_size, p.stat().st_mtime_ns)
                      for p in sorted(dot.rglob("*")) if p.is_file()},
        "worktree": {str(p.relative_to(clone)): hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in sorted(clone.rglob("*")) if p.is_file() and ".git" not in p.relative_to(clone).parts},
        "status": subprocess.run(["git", "-C", str(clone), "status", "--porcelain", "--branch"], env=quiet,
                                 capture_output=True, text=True, check=True).stdout,
    }


def _step(work, clone, head, payload, base="origin/main", run=None):
    """The handler's own step over the handler's own `_run`: real git for what the pull request changes and for
    the tree, then a real `diffox touch`. `base` is the pull request's base as the handler names it."""
    out = work / "touch.json"
    handle, unstarted = handler._start_touch(run or handler._run, clone=clone, tree=work / "touch-tree", rev=head,
                                             base=base, out=out, cwd=str(work), payload=payload)
    assert unstarted is None
    handle._thread.join(timeout=120)
    assert not handle._thread.is_alive()
    return handler._settled_touch(handle, out)


def _callers_of(picture, target) -> list:
    return sorted({row["file"] for row in picture["callers"][target]}) if target in picture["callers"] else []


def test_the_picture_of_a_pull_request_is_drawn_from_its_head_and_the_clone_is_left_as_it_was(tmp_path, pull_request):
    clone, head, payload = pull_request.clone, pull_request.head, pull_request.payload
    work = _workspace(tmp_path)
    # POSITIVE CONTROLS: the clone is what the service's clone is — the default branch checked out, the head a
    # ref — and that worktree is NOT the pull request's: no added file, and the renamed one under its old name.
    assert _git(clone, "branch", "--show-current") == "main" and head != _git(clone, "rev-parse", "HEAD")
    assert not (clone / "lib" / "added.py").exists() and (clone / "lib" / "old_name.py").is_file()
    before = _state_of(clone)

    picture, record = _step(work, clone, head, payload)

    assert record["drawn"] is True and record["why_not"] is None, record
    # THE HEAD'S: the file it adds is a target and is read, its caller — a file nobody changed — is drawn, and
    # the renamed file is known by its new name.
    assert picture["truncated"] is False and picture["unread"] == []
    assert picture["changed"] == ["lib/added.py", "lib/new_name.py"] == picture["asked"]
    assert _callers_of(picture, "lib/added.py") == ["app/caller.py"]
    assert "lib/old_name.py" not in json.dumps(picture), "a path the head does not have"
    # AND THE CLONE IS UNTOUCHED: its `HEAD`, its index, every file under its `.git`, its worktree, its status.
    after = _state_of(clone)
    for part in before:
        assert after[part] == before[part], f"the step moved the clone's {part}"
    # THE STEP'S OWN TREE: the head's code files, in the workspace, and nothing that is not code.
    tree = work / "touch-tree"
    written = sorted(str(p.relative_to(tree)) for p in tree.rglob("*") if p.is_file())
    assert written == ["app/caller.py", "lib/added.py", "lib/new_name.py", "lib/steady.py"]
    assert (work / "touch-tree.git" / "index").is_file(), "the index it wrote is its own"


def test_a_link_out_of_the_tree_and_a_submodule_entry_are_written_as_what_they_are_and_never_followed(tmp_path):
    """A git tree can hold a symbolic link and a gitlink (a submodule's commit). The head here has both, from
    its base and unchanged: a link named like a source file that points OUTSIDE the tree, at a file which calls
    the changed code, and a submodule entry. The tree command exits 0 and writes the link as a link; the walk
    refuses a link by `lstat`, so the file outside is neither read nor drawn; nothing is written for the
    submodule; and the picture is drawn from the regular files. A caller whose suffix is upper-case is one.

    (A link the pull request itself ADDS under a source file's name is another matter and not this test's: it is
    a changed file that cannot be read, and the picture is not whole — `cut: unread`, as for any such file.)"""
    outside = tmp_path / "outside.py"
    outside.write_text(_CALLS_FRESH.format(name="outsider"), encoding="utf-8")

    def odd_entries(origin):
        os.symlink(str(outside), origin / "app" / "linked.py")
        _write(origin, {"app/Shout.PY": _CALLS_FRESH.format(name="shout")})
        _git(origin, "add", "app/linked.py", "app/Shout.PY")
        _git(origin, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},vendor/submodule")

    origin = _origin(tmp_path, base_extra=odd_entries)
    work, clone, head = _cloned(tmp_path, origin)
    listed = _git(clone, "ls-tree", "-r", head)
    assert "120000 blob" in listed and "app/linked.py" in listed, "positive control: the head holds the link"
    assert "160000 commit" in listed and "vendor/submodule" in listed, "positive control: and the gitlink"
    payload = _prepared(clone, head)
    seen = (outside.read_text(), outside.stat().st_mtime_ns)

    picture, record = _step(work, clone, head, payload)

    assert record["drawn"] is True, record
    tree = work / "touch-tree"
    assert (tree / "app" / "linked.py").is_symlink(), "the link is written as a link"
    assert os.readlink(tree / "app" / "linked.py") == str(outside)
    assert not (tree / "vendor" / "submodule").exists() or not any((tree / "vendor" / "submodule").iterdir())
    assert (outside.read_text(), outside.stat().st_mtime_ns) == seen, "the file outside the tree was written to"
    assert (tree / "app" / "Shout.PY").is_file()
    assert _callers_of(picture, "lib/added.py") == ["app/Shout.PY", "app/caller.py"], (
        "the regular files, and not the link: what it points at calls the changed code and is outside the tree")
    inside = sorted(p.name for p in work.iterdir())
    assert inside == ["repo", "touch-changed.json", "touch-tree", "touch-tree.git", "touch.json"], (
        "everything the step wrote is here")


def test_a_head_git_cannot_find_is_the_changed_files_command_dying_and_says_so(tmp_path, capsys, pull_request):
    """Through the real git: a revision the clone's object store does not hold. The first command that names it
    is the one that lists what the pull request changes, so that is the one the row names — no tree is written
    and no walk is started. (The tree command's own death is the fake world's test: with real git nothing can
    reach it with a revision the list accepted.)"""
    work = _workspace(tmp_path)

    picture, record = _step(work, pull_request.clone, "0" * 40, pull_request.payload)

    assert picture is None
    assert (record["drawn"], record["why_not"], record["error"]) == (False, "died", "ChangedExit128")
    assert not (work / "touch.json").exists(), "a walk was started over a list that was not read"
    assert not (work / "touch-tree").exists() or not any((work / "touch-tree").iterdir()), "and no tree was written"
    assert "its changed-files command exited 128" in capsys.readouterr().err


def test_a_base_the_clone_does_not_have_draws_nothing_and_names_the_base(tmp_path, capsys, pull_request):
    """A BASE BRANCH THAT IS GONE. The pull request's base is a name, and the clone no longer has it: git says so
    by exit code, the row says `BaseExit1`, and NOTHING is drawn — the payload still names files (it is the
    whole pull request here, and on a later round it would be the last push), and a picture from it would be a
    picture of something the sentence under it does not say."""
    clone, head, payload = pull_request.clone, pull_request.head, pull_request.payload
    work = _workspace(tmp_path)
    before = _state_of(clone)

    picture, record = _step(work, clone, head, payload, base="origin/a-branch-that-is-gone")

    assert picture is None
    assert (record["drawn"], record["why_not"], record["error"]) == (False, "died", "BaseExit1")
    assert not (work / "touch.json").exists() and not (work / "touch-changed.json").exists()
    assert "the pull request's base did not resolve (exit 1)" in capsys.readouterr().err
    assert _state_of(clone) == before, "the question moved something in the clone"


def test_a_base_with_no_history_in_common_draws_nothing(tmp_path, pull_request):
    """THE BASE RESOLVES AND THERE IS NO MERGE BASE — a base branch force-pushed to an unrelated history (the
    module's origin holds one, `unrelated`). Three dots have nothing to diff from, the list's command exits
    non-zero, and the row names it."""
    work = _workspace(tmp_path)

    picture, record = _step(work, pull_request.clone, pull_request.head, pull_request.payload, base="origin/unrelated")

    assert picture is None and (record["why_not"], record["error"][:11]) == ("died", "ChangedExit")
    assert not (work / "touch.json").exists()


@pytest.mark.parametrize("name", ["GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"])
def test_nowhere_the_tree_command_may_write_is_inside_the_clone(tmp_path, name):
    work = tmp_path / "work"
    env = engine.touch_tree_env(str(work / "touch-tree"))
    assert pathlib.Path(env[name]).is_relative_to(work) and not pathlib.Path(env[name]).is_relative_to(work / "repo")


def test_a_head_with_no_code_file_writes_an_empty_tree_and_the_walk_says_nothing_was_asked(tmp_path):
    """The tree command exits 0 over a head that has nothing the index reads, the tree stays empty, and the walk
    still runs and answers as it does for any change of documents: nothing was asked — `no_code`, not a death."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _write(origin, {"README.md": "widgets\n", "data/table.csv": "a,b\n"})
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "base")
    _git(origin, "checkout", "-q", "-b", "feature")
    _write(origin, {"README.md": "widgets, explained\n"})
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "head")
    _git(origin, "update-ref", f"refs/pull/{_PR}/head", "refs/heads/feature")
    _git(origin, "checkout", "-q", "main")
    work, clone, head = _cloned(tmp_path, origin)
    payload = _prepared(clone, head)

    picture, record = _step(work, clone, head, payload)

    tree = work / "touch-tree"
    assert tree.is_dir() and list(tree.iterdir()) == [], "positive control: git wrote nothing, and exited 0"
    assert picture is None and (record["drawn"], record["why_not"]) == (False, "no_code")
    assert "error" not in record and isinstance(record["seconds"], float)


# --- the commonest case: a pull request into a branch that is not the default one --------------------------

_SHARED = "def shared(x):\n    return x + 1\n"
_CALLS_SHARED = "from lib.shared import shared\n\n\ndef {name}():\n    return shared(1)\n"


def _origin_with_a_dev_branch(tmp_path) -> pathlib.Path:
    """`main` is the default branch; work happens on `dev`, and the pull request goes into `dev`.

    THE TWO BRANCHES DISAGREE ABOUT WHO CALLS `lib/shared.py`, as two branches of a living repository do: `main`
    still has `app/main_only.py`, which `dev` deleted, and `dev` has `app/dev_only.py`, which `main` has not
    got yet. The pull request edits `lib/shared.py` and nothing else — an existing file, so nothing is missing
    from either tree and the old wiring has nothing to stumble on."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _write(origin, {"lib/shared.py": _SHARED, "app/main_only.py": _CALLS_SHARED.format(name="on_main")})
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "main")
    _git(origin, "checkout", "-q", "-b", "dev")
    _git(origin, "rm", "-q", "app/main_only.py")
    _write(origin, {"app/dev_only.py": _CALLS_SHARED.format(name="on_dev")})
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "dev moves on")
    _git(origin, "checkout", "-q", "-b", "feature")
    _write(origin, {"lib/shared.py": _SHARED.replace("x + 1", "x + 2")})
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "head")
    _git(origin, "update-ref", f"refs/pull/{_PR}/head", "refs/heads/feature")
    _git(origin, "checkout", "-q", "main")
    return origin


def test_a_pull_request_into_a_branch_that_is_not_the_default_one_is_drawn_from_its_own_head(tmp_path):
    """THE COMMONEST CASE, AND THE ONE WHERE THE OLD WIRING FAILED IN SILENCE. Every feature pull request of a
    repository that works on `dev` goes into `dev`, and the clone's worktree is `main`. The changed file exists
    on both, so the walk of the clone found nothing missing and drew a WHOLE picture — of `main`. The step's
    own tree is the head: its caller is the one `dev` has, and the one only `main` has is not in it."""
    origin = _origin_with_a_dev_branch(tmp_path)
    work, clone, head = _cloned(tmp_path, origin)
    assert _git(clone, "branch", "--show-current") == "main", "positive control: the clone is on the default branch"
    assert (clone / "app" / "main_only.py").is_file() and not (clone / "app" / "dev_only.py").exists()
    payload = _prepared(clone, head, base="origin/dev")
    before = _state_of(clone)

    picture, record = _step(work, clone, head, payload, base="origin/dev")

    assert record["drawn"] is True and picture["changed"] == ["lib/shared.py"] and picture["truncated"] is False
    assert _callers_of(picture, "lib/shared.py") == ["app/dev_only.py"]
    assert "main_only" not in json.dumps(picture), "a caller the head does not have"
    assert _state_of(clone) == before


# --- what the pull request changes is asked of git, and a later round is a round of the same pull request --------

def _changed_handed_over(work) -> "tuple[list, list]":
    """What the step wrote for `diffox touch --changed`, from git's own list."""
    handed = json.loads((work / "touch-changed.json").read_text(encoding="utf-8"))
    return handed["changed"], handed["gone"]


def _origin_with_every_kind_of_change(tmp_path) -> pathlib.Path:
    """A pull request that adds a file, edits one, deletes one, renames one without an edit and one with, and
    edits a file too large for `prepare` to admit — every way a file can be part of a change.

    AND THE BASE BRANCH MOVES ON AFTER THE FORK: `main` gains a commit of its own (an edit and a new file). Those
    are not the pull request's, and only a diff from the MERGE BASE leaves them out — two dots from the base's
    tip would list them, backwards, as this pull request's changes."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    big = "".join(f"def big_{n}(x):\n    return x + {n}\n\n\n" for n in range(60))
    _write(origin, {"lib/edited.py": _HELPER, "lib/removed.py": "def removed():\n    return 0\n",
                    "lib/moved_from.py": "def moved():\n    return 1\n" * 6,
                    "lib/old_name.py": _HELPER + "\n\ndef also(x):\n    return x\n" * 4, "lib/big.py": big,
                    "lib/steady.py": "def steady():\n    return 0\n", "guide/notes.md": "notes\n"})
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "base")
    _git(origin, "checkout", "-q", "-b", "feature")
    _write(origin, {"lib/added.py": _FRESH, "lib/edited.py": _HELPER.replace("x * 2", "x * 3"),
                    "lib/big.py": big.replace("x + 7\n", "x + 70\n"), "guide/notes.md": "notes, edited\n"})
    _git(origin, "rm", "-q", "lib/removed.py")
    _git(origin, "mv", "lib/moved_from.py", "lib/moved_to.py")
    _git(origin, "mv", "lib/old_name.py", "lib/new_name.py")
    _write(origin, {"lib/new_name.py": (origin / "lib/new_name.py").read_text() + "\n\ndef more(x):\n    return x\n"})
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "head")
    _git(origin, "update-ref", f"refs/pull/{_PR}/head", "refs/heads/feature")
    _git(origin, "checkout", "-q", "main")
    _write(origin, {"lib/steady.py": "def steady():\n    return 1\n", "lib/on_main.py": "def on_main():\n    return 0\n"})
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "main moves on after the fork")
    return origin


def test_on_a_first_round_gits_list_is_the_payloads_own(tmp_path, capsys):
    """🔴 ONE DERIVATION, HELD TO THE OTHER WHERE THE TWO MUST AGREE. The picture's changed files were read from
    the prepared payload's diff (`context.diff.changed_and_gone`); they are asked of git now
    (`engine.touch_changed_command`, read by `context.diff.name_status_changed_and_gone`), because on a later
    round the payload is the last push. On a FIRST round both inputs are the whole pull request, so the two
    answers are one answer — over an added file, an edited one, a deleted one, a rename with and without an
    edit, a document, and a file `prepare` did not admit. If they drift, a first review's picture changes
    under a test nobody edited."""
    from diffox.context.diff import changed_and_gone  # noqa: PLC0415

    origin = _origin_with_every_kind_of_change(tmp_path)
    work, clone, head = _cloned(tmp_path, origin)
    argv = engine.prepare_command(str(clone.resolve()), "origin/main", head) + ["--max-file-chars", "600"]
    capsys.readouterr()
    assert cli.main(argv[1:]) == 0
    payload = capsys.readouterr().out
    prepared = json.loads(payload)

    picture, record = _step(work, clone, head, payload)

    by_the_payload = changed_and_gone(prepared["diff"])
    assert _changed_handed_over(work) == (by_the_payload[0], by_the_payload[1])
    assert by_the_payload == (
        ["guide/notes.md", "lib/added.py", "lib/big.py", "lib/edited.py", "lib/moved_to.py", "lib/new_name.py"],
        ["lib/moved_from.py", "lib/old_name.py", "lib/removed.py"]), "positive control: every kind is in it"
    assert "lib/big.py" not in prepared["file_context"], "positive control: `prepare` did not admit the big file"
    # THE BASE MOVED AFTER THE FORK, and its own commit is in neither list: from the base's TIP the same diff
    # names both of its files.
    moved_on = _git(clone, "diff", "--name-only", f"origin/main..{head}").split("\n")
    assert "lib/steady.py" in moved_on and "lib/on_main.py" in moved_on, "positive control: two dots would list them"
    assert not {"lib/steady.py", "lib/on_main.py"} & set(by_the_payload[0] + by_the_payload[1])
    assert "rename from lib/moved_from.py" in prepared["diff"], "positive control: the payload's diff has renames"
    assert (picture, record["why_not"]) == (None, "no_callers"), "the walk ran over that list and found nobody"


_A = "def a_fn(x):\n    return x + 1\n"
_B = "def b_fn(x):\n    return x - 1\n"
_USES_A = "from lib.a import a_fn\n\n\ndef {name}():\n    return a_fn(1)\n"
_USES_B = "from lib.b import b_fn\n\n\ndef {name}():\n    return b_fn(1)\n"


def _origin_with_two_pushes(tmp_path) -> "tuple[pathlib.Path, str]":
    """A pull request of two pushes, and the sha of the first — the head a first review was made at.

    THE FIRST PUSH changes `lib/a.py`, which `app/outside.py` calls and no push touches, and two files that call
    into the pull request's own code: `app/caller_in_pr.py` (calls `lib/a.py`) and `app/helper_in_pr.py`
    (calls `lib/b.py`). THE SECOND PUSH changes `lib/b.py` and edits `app/caller_in_pr.py` again. So the pull
    request changes four source files, and the second push names two of them."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _write(origin, {"lib/a.py": _A, "lib/b.py": _B, "app/outside.py": _USES_A.format(name="outside"),
                    "app/caller_in_pr.py": _USES_A.format(name="inside"),
                    "app/helper_in_pr.py": _USES_B.format(name="helper")})
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "base")
    _git(origin, "checkout", "-q", "-b", "feature")
    _write(origin, {"lib/a.py": _A.replace("x + 1", "x + 2"),
                    "app/caller_in_pr.py": _USES_A.format(name="inside") + "\n\nONE = 1\n",
                    "app/helper_in_pr.py": _USES_B.format(name="helper") + "\n\nONE = 1\n"})
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "the first push")
    first = _git(origin, "rev-parse", "HEAD")
    _write(origin, {"lib/b.py": _B.replace("x - 1", "x - 2"),
                    "app/caller_in_pr.py": _USES_A.format(name="inside") + "\n\nTWO = 2\n"})
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "the second push")
    _git(origin, "update-ref", f"refs/pull/{_PR}/head", "refs/heads/feature")
    _git(origin, "checkout", "-q", "main")
    return origin, first


_PULL_REQUEST = ["app/caller_in_pr.py", "app/helper_in_pr.py", "lib/a.py", "lib/b.py"]
_SECOND_PUSH = ["app/caller_in_pr.py", "lib/b.py"]


@pytest.fixture(scope="module")
def two_pushes(tmp_path_factory):
    """`_origin_with_two_pushes`, cloned once: the clone, the head and the first push's sha."""
    base = tmp_path_factory.mktemp("two-pushes")
    origin, first = _origin_with_two_pushes(base)
    _work, clone, head = _cloned(base, origin)
    return SimpleNamespace(clone=clone, head=head, first=first)


def _a_later_round(two_pushes):
    """The clone, the head and the payload of the SECOND round: `prepare` based at the first push, which is where
    the handler bases a later round (the last reviewed head)."""
    from diffox.context.diff import changed_and_gone  # noqa: PLC0415

    clone, head, first = two_pushes.clone, two_pushes.head, two_pushes.first
    assert first != head and _git(clone, "merge-base", "--is-ancestor", first, head) == ""
    payload = _prepared(clone, head, base=first)
    assert changed_and_gone(json.loads(payload)["diff"])[0] == _SECOND_PUSH, (
        "positive control: a later round's payload names the files of the last push and no others")
    return clone, head, payload


def test_a_later_rounds_picture_is_the_pull_requests_and_not_the_last_pushs(tmp_path, two_pushes):
    """🔴 A LATER ROUND IS AN INCREMENTAL REVIEW, AND ITS PICTURE IS STILL THE PULL REQUEST'S. Drawn from the
    payload it showed the last push under a sentence that says "this pull request" and "its changed source
    files": `lib/a.py`, changed in the first push and called from outside, was gone from it, and
    `app/helper_in_pr.py`, which the same pull request changed one push earlier, was drawn as an OUTSIDE caller
    of `lib/b.py`."""
    from diffox.comment import summary  # noqa: PLC0415

    clone, head, payload = _a_later_round(two_pushes)
    work = _workspace(tmp_path)

    picture, record = _step(work, clone, head, payload)

    assert record["drawn"] is True and picture["truncated"] is False
    assert _changed_handed_over(work) == (_PULL_REQUEST, [])
    assert picture["changed"] == _PULL_REQUEST == picture["asked"], "all four, from both pushes"
    assert _callers_of(picture, "lib/a.py") == ["app/outside.py"], "the first push's file, reached from outside"
    assert "lib/b.py" not in picture["callers"], "its one caller is a file of this pull request"
    drawn_as_callers = {row["file"] for rows in picture["callers"].values() for row in rows}
    assert drawn_as_callers == {"app/outside.py"}, "a file of the pull request was drawn as a caller outside it"
    body = summary.render({}, 0, diagnostics=[], touch=picture, lang="en", first_round=False)
    assert ("Used outside this pull request: 1 of its changed files, by 1 file in 1 place. "
            "Arrows point from the user to the used file; their labels name what is used.") in body.splitlines()


def test_the_first_round_of_that_pull_request_and_the_later_one_agree_about_the_first_pushs_file(tmp_path, two_pushes):
    """The first review was made at the first push. What it drew about `lib/a.py` is what the later round still
    draws about it, because nothing about `lib/a.py` or its caller changed in between."""
    clone, first = two_pushes.clone, two_pushes.first
    work = _workspace(tmp_path)
    payload = _prepared(clone, first)

    picture, record = _step(work, clone, first, payload)

    assert record["drawn"] is True
    assert picture["changed"] == ["app/caller_in_pr.py", "app/helper_in_pr.py", "lib/a.py"]
    assert _callers_of(picture, "lib/a.py") == ["app/outside.py"]


# --- a changed file whose name is not UTF-8 ----------------------------------------------------------------------

#: A file name with one Latin-1 byte in it (`café.py` as ISO-8859-1 wrote it): a valid name to git and to
#: Linux, and not UTF-8.
_LATIN_1_NAME = b"lib/caf\xe9.py"


def _origin_with_a_latin_1_name(origin) -> pathlib.Path:
    """The first origin (`origin`, a test's own copy of it), whose head also ADDS a file under `_LATIN_1_NAME`.

    THROUGH THE OBJECT STORE (`hash-object`, `update-index --cacheinfo`), with the name passed to git as bytes:
    macOS refuses to create a file whose name is not UTF-8, and this test has to build the repository there
    too. Nothing here ever needs the file on disk — the default branch does not have it, so the clone checks
    nothing of it out, and the step is expected to end before it writes a tree."""
    _git(origin, "checkout", "-q", "feature")
    blob = subprocess.run(["git", "-C", str(origin), "hash-object", "-w", "--stdin"], input=_FRESH, check=True,
                          capture_output=True, text=True).stdout.strip()
    subprocess.run([b"git", b"-C", str(origin).encode(), b"update-index", b"--add", b"--cacheinfo",
                    b"100644," + blob.encode() + b"," + _LATIN_1_NAME], check=True, capture_output=True)
    _git(origin, "commit", "-q", "-m", "a file whose name is not UTF-8")
    _git(origin, "update-ref", f"refs/pull/{_PR}/head", "refs/heads/feature")
    _git(origin, "checkout", "-q", "-f", "main")
    return origin


def test_a_changed_file_whose_name_is_not_utf8_costs_the_picture_and_nothing_else(tmp_path, capsys, pull_request):
    """🔴 PINNED, BECAUSE IT CHANGED WHEN THE LIST BECAME GIT'S. `-z` prints a name as the bytes git holds, and
    the handler's `_run` reads a child's output as text: a pull request that changes a file whose name is not
    UTF-8 makes that read raise — on the STEP'S THREAD. So the step ends `died` with the class on the row
    (`UnicodeDecodeError`), no tree is written, no walk is started, and the function the handler calls on its
    own thread (`_settled_touch`) returns a record and raises nothing: the review posts without a picture.

    Not drawn rather than drawn wrong: the alternative is a list with a name the comment could not encode, and
    every other answer of the step that cannot be read ends the same way."""
    origin = _origin_with_a_latin_1_name(_copy_of(pull_request.origin, tmp_path))
    work, clone, head = _cloned(tmp_path, origin)
    listed = subprocess.run(["git", "-C", str(clone), "diff", "--name-status", "-z", "--no-renames",
                             f"origin/main...{head}"], check=True, capture_output=True).stdout
    assert b"A\0" + _LATIN_1_NAME + b"\0" in listed, "positive control: git lists the file, by its raw name"
    with pytest.raises(UnicodeDecodeError):
        listed.decode("utf-8")
    before = _state_of(clone)

    picture, record = _step(work, clone, head, json.dumps({"diff": "x"}))

    assert picture is None
    assert (record["drawn"], record["why_not"], record["error"]) == (False, "died", "UnicodeDecodeError")
    assert isinstance(record["seconds"], float), "the step came back, by raising, and was timed"
    assert not (work / "touch.json").exists() and not (work / "touch-changed.json").exists()
    assert not (work / "touch-tree").exists() or not any((work / "touch-tree").iterdir()), "no tree was written"
    assert "did not come back with a result — UnicodeDecodeError" in capsys.readouterr().err
    assert _state_of(clone) == before


# --- the step's tree is the blobs `prepare` reads, whatever `.gitattributes` says ------------------------------

_STAMPED = "# $Id$\n" + _FRESH


def _origin_with_attributes(origin) -> pathlib.Path:
    """The first origin (`origin`, a test's own copy of it), whose head also carries a `.gitattributes` that changes a file's bytes on the way out
    of git — an encoding, an end of line, an `$Id$` — and a file with something for each to change.

    BOTH GO IN THROUGH THE OBJECT STORE (`hash-object`, `update-index --cacheinfo`), not through `git add`: with
    that attribute in force `add` would try to re-encode the file on the way IN, and what this test needs is a
    blob whose bytes are known."""
    _git(origin, "checkout", "-q", "feature")

    def stored(text: str) -> str:
        done = subprocess.run(["git", "-C", str(origin), "hash-object", "-w", "--stdin"], input=text,
                              check=True, capture_output=True, text=True)
        return done.stdout.strip()

    _git(origin, "update-index", "--add", "--cacheinfo", f"100644,{stored(_STAMPED)},lib/added.py")
    rules = "*.py text eol=crlf ident working-tree-encoding=UTF-32\n"
    _git(origin, "update-index", "--add", "--cacheinfo", f"100644,{stored(rules)},.gitattributes")
    _git(origin, "commit", "-q", "-m", "head, with attributes")
    _git(origin, "update-ref", f"refs/pull/{_PR}/head", "refs/heads/feature")
    _git(origin, "reset", "-q", "--hard")
    _git(origin, "checkout", "-q", "main")
    return origin


def _blob(clone, head, path) -> bytes:
    return subprocess.run(["git", "-C", str(clone), "cat-file", "blob", f"{head}:{path}"], check=True,
                          capture_output=True).stdout


def test_the_steps_tree_holds_the_raw_blobs_whatever_the_repositorys_attributes_say(tmp_path, pull_request):
    """`prepare` reads blobs. The tree the walk reads has to be those bytes, or the picture is drawn from a text
    the review never saw: under `working-tree-encoding=UTF-32 eol=crlf ident` a file comes out of git several
    times its size and unreadable as source.

    THE CONTROL IS THE SAME COMMAND WITHOUT THE ONE LINE: the private git directory's `info/attributes` taken
    away, the same revision written beside it — and those bytes are NOT the blob's."""
    origin = _origin_with_attributes(_copy_of(pull_request.origin, tmp_path))
    work, clone, head = _cloned(tmp_path, origin)
    blob = _blob(clone, head, "lib/added.py")
    assert blob == _STAMPED.encode() and b"$Id$" in blob, "positive control: the blob as it was stored"
    assert b"working-tree-encoding" in _blob(clone, head, ".gitattributes")
    payload = _prepared(clone, head)

    picture, record = _step(work, clone, head, payload)

    assert (work / "touch-tree" / "lib" / "added.py").read_bytes() == blob
    assert record["drawn"] is True and _callers_of(picture, "lib/added.py") == ["app/caller.py"]

    plain = work / "without-the-line"
    engine.prepare_touch_tree(str(clone.resolve()), str(plain))
    (pathlib.Path(engine.touch_tree_git_dir(str(plain))) / "info" / "attributes").unlink()
    done = subprocess.run(engine.touch_tree_command(head), env=engine.touch_tree_env(str(plain)), cwd=str(work),
                          capture_output=True)
    assert done.returncode == 0, done.stderr
    converted = (plain / "lib" / "added.py").read_bytes()
    assert converted != blob and len(converted) > 2 * len(blob), "without the line git rewrites the file"
