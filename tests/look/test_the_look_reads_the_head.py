"""The look's view of the repository (`look.tree`): the head commit exported on its own, and four read-only tools that never
leave it. A real git repository is built in a temporary directory; no network, no model."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

import pytest

from diffox.look import tree


def _git(repo: pathlib.Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                               "GIT_COMMITTER_EMAIL": "t@t"}).stdout.strip()


@pytest.fixture(scope="module")
def repo(tmp_path_factory) -> tuple[pathlib.Path, str, str]:
    """A repository with two commits: the first says `old`, the second `new`; the working tree then says `dirty`. Built
    once: the tests that take it only export from it or write objects nothing names. A test that commits or names a
    branch takes `own_repo`, a copy of its own."""
    r = tmp_path_factory.mktemp("look-head") / "repo"
    r.mkdir()
    _git(r, "init", "-q")
    (r / "src").mkdir()
    (r / "src" / "a.py").write_text("value = 'old'\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "one")
    first = _git(r, "rev-parse", "HEAD")
    (r / "src" / "a.py").write_text("value = 'new'\n")
    _git(r, "commit", "-q", "-am", "two")
    second = _git(r, "rev-parse", "HEAD")
    (r / "src" / "a.py").write_text("value = 'dirty'\n")
    return r, first, second


@pytest.fixture
def own_repo(repo, tmp_path) -> tuple[pathlib.Path, str, str]:
    """`repo`, copied for a test that changes it (a commit, a branch): a file copy, not a second `git init`."""
    r, first, second = repo
    shutil.copytree(r, tmp_path / "repo", symlinks=True)
    return tmp_path / "repo", first, second


def test_the_export_is_the_named_commit_and_not_the_working_tree(repo):
    """The service's clone sits on another commit than the head: the look reads the commit it is told, nothing else."""
    r, first, second = repo
    for sha, word in ((first, "old"), (second, "new")):
        out = tree.export_head(str(r), sha)
        try:
            assert (out / "src" / "a.py").read_text() == f"value = '{word}'\n"
            assert not (out / ".git").exists()
        finally:
            shutil.rmtree(out)


def test_an_unknown_commit_is_refused_before_any_directory_is_made(repo, monkeypatch):
    r, _, _ = repo
    monkeypatch.setattr(tree.tempfile, "mkdtemp", lambda **kw: pytest.fail("a directory was made"))
    with pytest.raises(RuntimeError, match="no commit of that id"):
        tree.export_head(str(r), "0" * 40)


def test_an_export_that_fails_leaves_no_directory_behind(repo, monkeypatch, tmp_path):
    """The entries are listed, the blobs do not arrive (`git cat-file` is handed a repository that is not one): the error
    is raised and the directory the export was writing into is gone. POSITIVE CONTROL: with the real command the same
    head exports, so it is the failure this test meets and not a head that cannot be exported."""
    r, _, second = repo
    made, real_mkdtemp, real_popen = [], tree.tempfile.mkdtemp, tree.subprocess.Popen
    monkeypatch.setattr(tree.tempfile, "mkdtemp", lambda **kw: made.append(real_mkdtemp(dir=tmp_path, **kw)) or made[-1])
    # ONLY THE BLOB READER IS SENT ASTRAY: `subprocess.run` is built on `Popen` too, and the commit check and the listing
    # have to succeed for the export to get as far as making its directory.
    monkeypatch.setattr(tree.subprocess, "Popen", lambda cmd, *a, **kw: real_popen(
        ["git", "-C", str(tmp_path / "no-such-repo"), *cmd[3:]] if "cat-file" in cmd else cmd, *a, **kw))
    with pytest.raises(RuntimeError, match="export of [0-9a-f]{40} failed"):
        tree.export_head(str(r), second)
    assert len(made) == 1 and not pathlib.Path(made[0]).exists()
    monkeypatch.setattr(tree.subprocess, "Popen", real_popen)
    out = pathlib.Path(tree.export_head(str(r), second))
    assert (out / "src" / "a.py").read_text() == "value = 'new'\n" and len(made) == 2


def _commit(r: pathlib.Path, files: dict[str, bytes]) -> str:
    """One more commit on `r` holding `files` (path -> bytes) beside what is there, and its full id."""
    for name, data in files.items():
        (r / name).parent.mkdir(parents=True, exist_ok=True)
        (r / name).write_bytes(data)
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "more")
    return _git(r, "rev-parse", "HEAD")


def _exported(out: pathlib.Path) -> dict[str, bytes]:
    return {p.relative_to(out).as_posix(): p.read_bytes() for p in sorted(out.rglob("*")) if p.is_file()}


def test_a_pull_request_cannot_hide_its_files_from_the_review(own_repo):
    """THE DEFECT (found 2026-11-18): the export was `git archive`, which obeys the `.gitattributes` of the commit it
    exports, so a head that says `src/** export-ignore` exported without `src/` and the look's tools answered that the
    code the diff called did not exist. Every file the commit holds is exported now, attributes or not. POSITIVE CONTROL:
    the `.gitattributes` that asked for the hiding is itself in the export, so the head under test really carried it."""
    r, _, _ = own_repo
    (r / "src" / "a.py").write_text("value = 'new'\n")
    held = {".gitattributes": b"src/** export-ignore\ntests export-ignore\n", "src/hidden.py": b"SECRET = 1\n",
            "tests/test_a.py": b"def test(): pass\n", "README.md": b"kept\n"}
    head = _commit(r, held)
    out = tree.export_head(str(r), head)
    try:
        assert _exported(out) == {**held, "src/a.py": b"value = 'new'\n"}
        assert "src/hidden.py:1:SECRET = 1" in tree.tool_runner(out)("grep", {"pattern": "SECRET"})
    finally:
        shutil.rmtree(out)


def test_a_file_is_exported_with_the_bytes_the_commit_holds(own_repo):
    """The same `.gitattributes` could rewrite what the review reads instead of hiding it: `export-subst` expands a
    placeholder, `eol=crlf` rewrites every line ending. Neither takes part: the export is the committed bytes."""
    r, _, _ = own_repo
    held = {".gitattributes": b"stamp.txt export-subst\n*.txt text eol=crlf\n",
            "stamp.txt": b"built from $Format:%H$\n", "notes.txt": b"one\ntwo\n"}
    head = _commit(r, held)
    out = tree.export_head(str(r), head)
    try:
        got = _exported(out)
        assert got["stamp.txt"] == held["stamp.txt"] and got["notes.txt"] == held["notes.txt"]
    finally:
        shutil.rmtree(out)


def test_a_link_an_executable_and_an_empty_file_are_exported_as_they_are(own_repo):
    """What `git archive | tar` wrote and a blob-by-blob export has to write itself: a link stays a link with its
    target, the executable bit survives, an empty file is there and empty."""
    r, _, _ = own_repo
    (r / "run.sh").write_bytes(b"#!/bin/sh\n")
    (r / "run.sh").chmod(0o755)
    (r / "alias.py").symlink_to("src/a.py")
    head = _commit(r, {"empty.txt": b""})
    out = tree.export_head(str(r), head)
    try:
        assert os.readlink(out / "alias.py") == "src/a.py" and (out / "alias.py").is_symlink()
        assert os.access(out / "run.sh", os.X_OK) and not os.access(out / "empty.txt", os.X_OK)
        assert (out / "empty.txt").read_bytes() == b"" and (out / "run.sh").read_bytes() == b"#!/bin/sh\n"
    finally:
        shutil.rmtree(out)


def _hand_built(r: pathlib.Path, entries: list[tuple[str, bytes, str]]) -> tuple[str, list[tuple[str, str]]]:
    """A commit on `r` whose tree is written by hand from `entries` (mode, blob bytes, name), so it can hold what `git
    add` never would: one name twice. Returns its id and the tree as git itself lists it, (mode, name) in order."""
    lines = b""
    for mode, data, name in entries:
        oid = subprocess.run(["git", "-C", str(r), "hash-object", "-w", "--stdin"], input=data, check=True,
                             capture_output=True).stdout.decode().strip()
        lines += f"{mode} blob {oid}\t{name}\n".encode()
    tree_id = subprocess.run(["git", "-C", str(r), "mktree"], input=lines, check=True,
                             capture_output=True).stdout.decode().strip()
    listed = [(row.split()[0], row.split("\t")[1]) for row in _git(r, "ls-tree", "-r", tree_id).splitlines()]
    return _git(r, "commit-tree", "-m", "by hand", tree_id), listed


@pytest.mark.parametrize("first, second", [("120000", "100644"), ("100644", "120000"), ("100644", "100644")])
def test_a_name_listed_twice_keeps_its_last_entry_and_nothing_is_written_through_a_link(repo, tmp_path, first, second):
    """A tree can list one name twice, here as a link out of the export and as a file. Whichever comes last is what the
    export holds, and the file's bytes never land where the link points. Refusing the second entry instead ended the
    whole review (the reviewer's finding on the pull request that introduced this export). POSITIVE CONTROL: the tree
    as git lists it really holds the name twice, and the file beside it is exported."""
    r, _, _ = repo
    target = tmp_path / "outside.txt"
    target.write_text("outside\n")
    body = {"120000": str(target).encode(), "100644": b"from the tree\n"}
    head, listed = _hand_built(r, [(first, body[first], "x"), (second, body[second], "x"), ("100644", b"kept\n", "y")])
    assert [name for _, name in listed] == ["x", "x", "y"]
    last = [mode for mode, name in listed if name == "x"][-1]
    out = tree.export_head(str(r), head)
    try:
        assert target.read_text() == "outside\n" and (out / "y").read_bytes() == b"kept\n"
        if last == "120000":
            assert (out / "x").is_symlink() and os.readlink(out / "x") == str(target)
        else:
            assert not (out / "x").is_symlink() and (out / "x").read_bytes() == b"from the tree\n"
    finally:
        shutil.rmtree(out)


def test_two_names_that_differ_only_in_case_do_not_end_the_export(repo, tmp_path):
    """`README` and `readme` are two files on Linux and one name on a disk that ignores case. The export succeeds on
    both: where the disk keeps them apart both are there, where it does not the later entry is."""
    r, _, _ = repo
    head, listed = _hand_built(r, [("100644", b"upper\n", "README"), ("100644", b"lower\n", "readme")])
    assert sorted(name for _, name in listed) == ["README", "readme"]
    (tmp_path / "probe").write_text("")
    folds = (tmp_path / "PROBE").exists()
    out = tree.export_head(str(r), head)
    try:
        held = {p.name: p.read_bytes() for p in out.iterdir()}
        if folds:
            assert list(held.values()) == [{"README": b"upper\n", "readme": b"lower\n"}[listed[-1][1]]]
        else:
            assert held == {"README": b"upper\n", "readme": b"lower\n"}
    finally:
        shutil.rmtree(out)


def test_a_name_that_is_a_directory_is_never_removed_to_make_room_for_a_file(tmp_path):
    """`_cleared` removes a file or a link an earlier entry left; a directory it refuses, as a bad tree. POSITIVE
    CONTROL: a file and a link at the name are removed, and what the link pointed at is untouched."""
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "kept.txt").write_text("k\n")
    with pytest.raises(ValueError, match="both a file and a directory"):
        tree._cleared(tmp_path / "d")
    assert (tmp_path / "d" / "kept.txt").read_text() == "k\n"
    (tmp_path / "f").write_text("f\n")
    (tmp_path / "l").symlink_to(tmp_path / "d" / "kept.txt")
    for name in ("f", "l", "never-there"):
        tree._cleared(tmp_path / name)
        assert not os.path.lexists(tmp_path / name)
    assert (tmp_path / "d" / "kept.txt").read_text() == "k\n"


@pytest.mark.parametrize("path", ["../outside.py", "src/../../outside.py", "/etc/passwd", "a//b", "src/./a.py", "",
                                  ".git/hooks/pre-commit", "src/.GIT/config"])
def test_a_tree_entry_that_is_not_a_plain_path_is_refused(path):
    """A tree built by hand can name anything; one that would be written outside the export, or into a `.git`, is
    refused before a byte is written. POSITIVE CONTROL: an ordinary nested path is taken apart as it is."""
    with pytest.raises(ValueError, match="is not a path inside a repository"):
        tree._entry_parts(path)
    assert tree._entry_parts("src/pkg/.github-notes/a.py") == ("src", "pkg", ".github-notes", "a.py")


def test_a_level_that_is_a_link_gives_way_to_the_directory_and_nothing_is_written_through_it(tmp_path):
    """A hand-built tree can list `a` as a link out and `a/b` as a file. `os.makedirs(exist_ok=True)` would have walked
    through the link; `_real_dir` removes the link and makes a real directory in its place. POSITIVE CONTROL: the place
    the link pointed at exists, is a directory, and stays empty — so "nothing written through" is not vacuous."""
    dest, outside = tmp_path / "export", tmp_path / "outside"
    dest.mkdir()
    outside.mkdir()
    (dest / "a").symlink_to(outside)
    (dest / "f").write_text("an earlier entry\n")
    assert tree._real_dir(dest, ("a", "deep"), set()) == dest / "a" / "deep"
    assert (dest / "a" / "deep").is_dir() and not (dest / "a").is_symlink()
    assert tree._real_dir(dest, ("f",), set()) == dest / "f" and (dest / "f").is_dir()
    assert outside.is_dir() and not list(outside.iterdir())


@pytest.mark.parametrize("mode", ["120000", "100644"])
def test_a_name_that_is_a_file_or_a_link_and_also_a_directory_exports_the_directory(repo, tmp_path, mode):
    """A tree that lists `a` as a file (or as a link out of the export) AND as a directory holding `b`. Git lists the
    file first, so the directory's turn comes with the name already taken. The export holds `a/b`, `a` is a real
    directory, and where the link pointed is untouched. Refusing here ended the whole review, where the old `tar`
    replaced the file with the directory. POSITIVE CONTROL: the tree as git lists it holds both `a` and `a/b`."""
    r, _, _ = repo
    outside = tmp_path / "outside"
    outside.mkdir()
    inner = subprocess.run(["git", "-C", str(r), "hash-object", "-w", "--stdin"], input=b"inside the directory\n",
                           check=True, capture_output=True).stdout.decode().strip()
    sub = subprocess.run(["git", "-C", str(r), "mktree"], input=f"100644 blob {inner}\tb\n".encode(), check=True,
                         capture_output=True).stdout.decode().strip()
    first = subprocess.run(["git", "-C", str(r), "hash-object", "-w", "--stdin"],
                           input=str(outside).encode() if mode == "120000" else b"the file\n", check=True,
                           capture_output=True).stdout.decode().strip()
    top = subprocess.run(["git", "-C", str(r), "mktree"],
                         input=f"{mode} blob {first}\ta\n040000 tree {sub}\ta\n".encode(), check=True,
                         capture_output=True).stdout.decode().strip()
    assert _git(r, "ls-tree", "-r", "--name-only", top).splitlines() == ["a", "a/b"]
    out = tree.export_head(str(r), _git(r, "commit-tree", "-m", "by hand", top))
    try:
        assert (out / "a").is_dir() and not (out / "a").is_symlink()
        assert (out / "a" / "b").read_bytes() == b"inside the directory\n"
        assert outside.is_dir() and not list(outside.iterdir())
    finally:
        shutil.rmtree(out)


def test_a_directory_and_a_file_that_differ_only_in_case_on_a_disk_that_ignores_case(repo, tmp_path):
    """The two orders are not one rule. `DOCS` then `docs/a.md`: the directory takes the name and the export succeeds, as
    the old one did. `Docs/a.md` then `docs`: the export ends, as the old one did. On a disk that keeps case apart both
    heads export whole, and that is what this test checks there."""
    r, _, _ = repo
    (tmp_path / "probe").write_text("")
    folds = (tmp_path / "PROBE").exists()
    blob = lambda data: subprocess.run(["git", "-C", str(r), "hash-object", "-w", "--stdin"], input=data, check=True,  # noqa: E731
                                       capture_output=True).stdout.decode().strip()
    sub = subprocess.run(["git", "-C", str(r), "mktree"], input=f"100644 blob {blob(b'in the directory' + bytes([10]))}\ta.md\n".encode(),
                         check=True, capture_output=True).stdout.decode().strip()
    heads = {}
    for file_name, dir_name in (("DOCS", "docs"), ("docs", "Docs")):
        top = subprocess.run(["git", "-C", str(r), "mktree"], check=True, capture_output=True,
                             input=f"100644 blob {blob(b'the file' + bytes([10]))}\t{file_name}\n040000 tree {sub}\t{dir_name}\n".encode()
                             ).stdout.decode().strip()
        heads[file_name] = _git(r, "commit-tree", "-m", "by hand", top)
    out = tree.export_head(str(r), heads["DOCS"])                      # the file is listed first: the directory wins
    try:
        assert (out / "docs" / "a.md").read_bytes() == b"in the directory\n"
        assert (out / "DOCS").is_dir() if folds else (out / "DOCS").read_bytes() == b"the file\n"
    finally:
        shutil.rmtree(out)
    if folds:                                                          # the directory is listed first: refused, as before
        with pytest.raises(RuntimeError, match="both a file and a directory"):
            tree.export_head(str(r), heads["docs"])
    else:
        out = tree.export_head(str(r), heads["docs"])
        try:
            assert (out / "Docs" / "a.md").exists() and (out / "docs").read_bytes() == b"the file\n"
        finally:
            shutil.rmtree(out)


def test_a_branch_named_like_a_hash_is_never_taken_for_the_commit(own_repo):
    """A full id is read as the object it names, never as a branch of the same name — the reason only a full id is taken
    (git reads a SHORT id as a branch first)."""
    r, first, second = own_repo
    _git(r, "branch", second, first)               # a branch named exactly like the head's id, pointing at the first commit
    out = tree.export_head(str(r), second)
    try:
        assert (out / "src" / "a.py").read_text() == "value = 'new'\n"
    finally:
        shutil.rmtree(out)


@pytest.mark.parametrize("sha", ["--output=/tmp/x", "HEAD", "main", "", "0" * 6, "G" * 40, "short"])
def test_only_a_full_commit_id_reaches_git(repo, sha):
    """An option, a ref name, or a SHORT id is refused before git runs. POSITIVE CONTROL, once, beside the short id it is
    the full form of: the repository's own full head is exported."""
    r, _, second = repo
    with pytest.raises(ValueError, match="is not a commit id"):
        tree.export_head(str(r), second[:12] if sha == "short" else sha)
    if sha == "short":
        shutil.rmtree(tree.export_head(str(r), second))


@pytest.fixture
def head(tmp_path) -> pathlib.Path:
    root = tmp_path / "head"
    (root / "src").mkdir(parents=True)
    (root / "node_modules" / "dep").mkdir(parents=True)
    (root / "src" / "app.ts").write_text("export const KEY = 'alpha';\nexport function run() { return KEY; }\n")
    (root / "src" / "big.txt").write_text("".join(f"line {i}\n" for i in range(1, 3001)))
    (root / "node_modules" / "dep" / "index.js").write_text("const KEY = 'alpha';\n")
    (root / "config.yaml").write_text("key: alpha\n")
    (tmp_path / "secret.txt").write_text("outside\n")
    (root / "src" / "escape").symlink_to(tmp_path / "secret.txt")
    return root


@pytest.mark.parametrize("tool", ["read_file", "list_dir", "grep"])
@pytest.mark.parametrize("path", ["../secret.txt", "src/../../secret.txt", "src/escape"])
def test_no_tool_reads_outside_the_head(head, tool, path):
    """`..` at the start or inside a path, and a link pointing out, are refused by every tool that takes a path —
    answered to the model as a bad input."""
    args = {"path": path, "pattern": "outside"} if tool == "grep" else {"path": path}
    with pytest.raises(ValueError, match="outside the repository"):
        tree.tool_runner(head)(tool, args)


def test_read_file_numbers_lines_and_honours_offset_and_limit(head):
    run = tree.tool_runner(head)
    out = run("read_file", {"path": "src/big.txt", "offset": 10, "limit": 3})
    assert out.splitlines()[:3] == ["10\tline 10", "11\tline 11", "12\tline 12"]
    assert out.endswith("[3001 lines in file]")
    whole = run("read_file", {"path": "src/big.txt"})
    assert "2000\tline 2000" in whole and "2001\tline 2001" not in whole


def test_grep_searches_the_head_and_skips_vendored_code(head):
    run = tree.tool_runner(head)
    out = run("grep", {"pattern": "KEY", "path": "."})
    assert "src/app.ts:1:export const KEY = 'alpha';" in out
    assert "node_modules" not in out and str(head) not in out
    assert run("grep", {"pattern": "alpha", "glob": "*.yaml"}) == "config.yaml:1:key: alpha"
    assert run("grep", {"pattern": "nothing-like-this"}) == "(no matches)"


def test_glob_finds_files_and_refuses_to_climb_out(head):
    run = tree.tool_runner(head)
    assert run("glob", {"pattern": "**/*.ts"}) == "src/app.ts"
    listed = run("glob", {"pattern": "src/*"}).splitlines()
    assert listed == ["src/app.ts", "src/big.txt"], "POSITIVE CONTROL: the real files are listed, the link out is not"
    with pytest.raises(ValueError, match="outside"):
        run("glob", {"pattern": "../*"})


def test_an_absolute_path_is_read_from_the_head_root(head):
    """`/src/app.ts` is the head's `src/app.ts`, as measured: a leading slash names the repository root, never the disk's."""
    assert "1\texport const KEY" in tree.tool_runner(head)("read_file", {"path": "/src/app.ts"})


def test_a_dotted_directory_is_globbed(head):
    """`.github/**` finds the workflows; the measured glob lost the dot and found nothing (see `tree._glob`)."""
    (head / ".github" / "workflows").mkdir(parents=True)
    (head / ".github" / "workflows" / "ci.yml").write_text("on: push\n")
    assert tree.tool_runner(head)("glob", {"pattern": ".github/**/*.yml"}) == ".github/workflows/ci.yml"


#: Patterns a model writes, and the odd ones: each must mean what `pathlib.Path.glob` made it mean on a head without links.
_PATTERNS = ["**/*.ts", "src/*", "*", "**/*", "src/**/*.txt", "**/app.ts", "*/app.ts", "s?c/*.t[sx]", "src/[!a]*",
             ".github/**/*.yml", "./src/*.ts", "/src/*.ts", "src//app.ts", "src/./app.ts", "**/**/app.ts", "config.yaml",
             "nope/*", "src/**", "src/", "**", "node_modules/**/*.js", "*.yaml", ".*", "**/.*"]


@pytest.mark.parametrize("pattern", _PATTERNS)
def test_a_pattern_means_what_it_meant_on_a_head_without_links(head, pattern):
    """The glob's walk is this module's own since 2026-11-18. On a head with no link in it the answer is the one
    `pathlib.Path.glob` gave, pattern for pattern. The expectation is computed HERE, from pathlib, not copied from the
    module. A FLOOR keeps the comparison from passing on two empty answers: the patterns together name several files."""
    (head / "src" / "escape").unlink()
    (head / ".github" / "workflows").mkdir(parents=True)
    (head / ".github" / "workflows" / "ci.yml").write_text("on: push\n")
    (head / ".env").write_text("A=1\n")
    (head / "src" / "deep" / "er").mkdir(parents=True)
    (head / "src" / "deep" / "er" / "app.ts").write_text("export {};\n")
    (head / "src" / "deep" / "notes.txt").write_text("n\n")
    asked = pattern.lstrip("/")
    while asked.startswith("./"):
        asked = asked[2:]
    want = sorted(x.relative_to(head).as_posix() for x in head.glob(asked)
                  if x.is_file() and "node_modules" not in x.parts)
    assert tree.tool_runner(head)("glob", {"pattern": pattern}) == ("\n".join(want) or "(no files)")
    every = {x for p in _PATTERNS for x in tree.tool_runner(head)("glob", {"pattern": p}).splitlines()} - {"(no files)"}
    assert len(every) >= 6, every


@pytest.mark.parametrize("pattern", ["link/**/*", "link/*", "*/**/*", "**/*", "*/*", "link/**/marker.txt", "l?nk/*"])
def test_the_glob_never_walks_through_a_link(head, tmp_path, monkeypatch, pattern):
    """THE DEFECT (found 2026-11-18): `pathlib.Path.glob` enters a directory through a link, so a head holding
    `link -> /` and the pattern `link/**/*` listed the reviewing machine's whole disk. Nothing outside was ever answered,
    but nothing bounded the time either. No directory outside the head is listed now, whichever component names the link.
    POSITIVE CONTROL: the head's own directories are listed and its real files answered."""
    outside = tmp_path / "outside"
    (outside / "deep").mkdir(parents=True)
    (outside / "marker.txt").write_text("m\n")
    (outside / "deep" / "marker.txt").write_text("m\n")
    (head / "link").symlink_to(outside)
    listed, real_scandir = [], os.scandir
    monkeypatch.setattr(os, "scandir", lambda p=".": listed.append(pathlib.Path(p).resolve()) or real_scandir(p))
    out = tree.tool_runner(head)("glob", {"pattern": pattern})
    assert "marker" not in out
    assert listed and all(p == head.resolve() or head.resolve() in p.parents for p in listed), listed
    if pattern in ("**/*", "*/*"):
        assert "src/app.ts" in out.splitlines()


def test_a_glob_that_runs_past_the_time_limit_is_answered_as_a_bad_input(head, monkeypatch):
    """The glob had no time limit at all; it has grep's, and says the same sentence. POSITIVE CONTROL: with the limit as
    it is, the same pattern answers."""
    run = tree.tool_runner(head)
    assert run("glob", {"pattern": "**/*.ts"}) == "src/app.ts"
    monkeypatch.setattr(tree, "GREP_TIMEOUT_S", -1)
    with pytest.raises(ValueError, match="the search took longer than -1 s; narrow it with a path"):
        run("glob", {"pattern": "**/*.ts"})


@pytest.mark.parametrize("pattern, said", [("src/a**", "can only be an entire path component"), ("/", "Unacceptable pattern"),
                                           ("./", "Unacceptable pattern"), ("src/../x", "outside the repository")])
def test_a_pattern_the_glob_cannot_read_is_answered_as_a_bad_input(head, pattern, said):
    with pytest.raises(ValueError, match=said):
        tree.tool_runner(head)("glob", {"pattern": pattern})


def test_list_dir_lists_one_directory(head):
    assert tree.tool_runner(head)("list_dir", {"path": "src"}).splitlines() == ["app.ts", "big.txt", "escape"]


def test_a_link_out_of_the_head_is_listed_without_saying_what_it_points_at(head, tmp_path):
    """`is_dir` follows a link, so the slash after a name told the model whether a path of the reviewing machine is a
    directory. A link that stays in the head keeps its slash; the three below, which leave it, are listed as plain names."""
    (tmp_path / "elsewhere").mkdir()
    (head / "src" / "out_dir").symlink_to(tmp_path / "elsewhere")
    (head / "src" / "to_root").symlink_to("/")
    (head / "src" / "up").symlink_to("../..")
    (head / "src" / "inner").mkdir()
    (head / "src" / "in_dir").symlink_to("inner")
    run = tree.tool_runner(head)
    assert run("list_dir", {"path": "src"}).splitlines() == [
        "app.ts", "big.txt", "escape", "in_dir/", "inner/", "out_dir", "to_root", "up"]
    assert run("list_dir", {"path": "src/in_dir"}) == "", "control: a link to a directory of the head is still listed through"
    for out in ("src/out_dir", "src/to_root", "src/up"):
        with pytest.raises(ValueError, match="outside the repository"):
            run("list_dir", {"path": out})


def test_a_link_out_of_the_head_is_never_followed_to_see_what_is_there(head, tmp_path, monkeypatch):
    """Following it is what failed: `is_dir` on a link into a folder this process may not enter raises
    `PermissionError`, which stood where the whole listing should be and said, by being an error, what the slash no
    longer says. So where a link points is asked first, and neither tool asks what is there. The folder below really is
    closed (to anyone but root); the two records are what hold on every machine."""
    closed = tmp_path / "closed"
    (closed / "k").mkdir(parents=True)
    (head / "src" / "to_closed").symlink_to(closed / "k")
    (head / "src" / "round1").symlink_to("round2")
    (head / "src" / "round2").symlink_to("round1")
    asked = {"is_dir": [], "is_file": []}
    for name in asked:
        real = getattr(pathlib.Path, name)
        monkeypatch.setattr(pathlib.Path, name, lambda self, *a, _n=name, _real=real, **kw: (
            asked[_n].append(self.name), _real(self, *a, **kw))[1])
    os.chmod(closed, 0)
    try:
        run = tree.tool_runner(head)
        assert run("list_dir", {"path": "src"}).splitlines() == [
            "app.ts", "big.txt", "escape", "round1", "round2", "to_closed"]
        assert run("glob", {"pattern": "src/*"}).splitlines() == ["src/app.ts", "src/big.txt"]
    finally:
        os.chmod(closed, 0o700)
    for name, names in asked.items():
        assert "app.ts" in names, f"control: {name} was asked of a file of the head"
        assert not {"escape", "to_closed", "round1", "round2"} & set(names), f"{name} followed a link out of the head"


@pytest.mark.parametrize("tool", ["read_file", "list_dir", "grep"])
@pytest.mark.parametrize("path", [5, 1.5, ["src"], {"a": 1}, True])
def test_a_path_that_is_not_text_is_answered_as_a_bad_input_and_never_ends_the_review(head, tool, path):
    """A model that sent a number where a path goes met `.lstrip` on it: an `AttributeError`, which the runner hands
    back to nobody, so the review ended. `TypeError` is one of the three the client answers to the model."""
    args = {"path": path, "pattern": "alpha"} if tool == "grep" else {"path": path}
    with pytest.raises(TypeError, match="path must be a string"):
        tree.tool_runner(head)(tool, args)


def test_no_path_given_means_the_head_itself(head):
    run = tree.tool_runner(head)
    assert run("list_dir", {"path": None}) == run("list_dir", {}) == run("list_dir", {"path": "."})
    assert "config.yaml" in run("list_dir", {})                       # the control: it listed something


def test_a_missing_file_and_an_unknown_tool_are_answered_not_fatal(head):
    run = tree.tool_runner(head)
    with pytest.raises(ValueError, match="FileNotFoundError"):
        run("read_file", {"path": "src/nope.py"})
    with pytest.raises(KeyError, match="unknown tool"):
        run("write_file", {"path": "src/app.ts"})


def test_a_symlink_loop_is_answered_as_a_bad_input_and_never_ends_the_review(tmp_path):
    """Python 3.12's `resolve` raises `RuntimeError` on a loop, and no runner answered it: a model that read a path of a
    head holding `a -> b -> a` ended the whole review. Refused now as a path that leaves the head is."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "src" / "loop1").symlink_to("loop2")
    (tmp_path / "src" / "loop2").symlink_to("loop1")
    run = tree.tool_runner(tmp_path)
    for tool in ("read_file", "list_dir"):
        with pytest.raises(ValueError, match="symlink loop"):
            run(tool, {"path": "src/loop1"})
    assert "1\tx = 1" in run("read_file", {"path": "src/ok.py"}), "control: a file beside the loop is read"


def test_the_budget_sentence_starts_at_the_measured_call(head):
    """H26d's soft budget: calls 1..WARN_FROM-1 answer plainly, every call from WARN_FROM on ends with the sentence."""
    run = tree.tool_runner(head)
    answers = [run("list_dir", {"path": "."}) for _ in range(tree.WARN_FROM + 1)]
    sentence = "tool calls used: start concluding and submit what you have verified]"
    assert not any(sentence in a for a in answers[:tree.WARN_FROM - 1])
    assert answers[tree.WARN_FROM - 1].endswith(f"[{tree.WARN_FROM} of {tree.BUDGET_CALLS} {sentence}")
    assert answers[tree.WARN_FROM].endswith(f"[{tree.WARN_FROM + 1} of {tree.BUDGET_CALLS} {sentence}")
    assert (tree.BUDGET_CALLS, tree.WARN_FROM) == (40, 32)


def test_a_pattern_grep_cannot_read_is_an_error_and_not_no_matches(head):
    """grep's status 2 (a broken pattern) is answered as a bad input; POSITIVE CONTROL: a pattern that matches nothing is
    still "(no matches)"."""
    run = tree.tool_runner(head)
    with pytest.raises(ValueError, match="grep failed"):
        run("grep", {"pattern": "a{2,1}"})
    assert run("grep", {"pattern": "zzz-not-here"}) == "(no matches)"


#: Where `_app_with_a_stray_nul` puts its lines: the NUL's line, and the definition the search is for, after it.
_NUL_LINE, _WANTED_LINE = 8001, 16002
_APP = "depo/public/js/app.js"


def _app_with_a_stray_nul(root: pathlib.Path) -> None:
    """A source file shaped like the one the second pass was found on (2026-11-04): a NUL in a string literal well past
    grep's first read, and the definition a review looks for after it."""
    before = "".join(f"const before{i} = {i};\n" for i in range(_NUL_LINE - 1))
    after = "".join(f"const after{i} = {i};\n" for i in range(_WANTED_LINE - _NUL_LINE - 1))
    path = root / _APP
    path.parent.mkdir(parents=True)
    path.write_bytes((before + "const marker = '\x00yeni';\n" + after + "function wanted() { return before1; }\n").encode())


def _machine_grep(*args: str) -> str:
    return subprocess.run(["grep", *args], capture_output=True, text=True, errors="replace", env=tree._GREP_ENV).stdout


def test_a_text_file_with_a_stray_nul_is_searched_to_its_end(tmp_path):
    """GNU grep under the measured `-I` answers a file's matches up to its first NUL and none after; the look was told a
    function defined past the NUL did not exist. POSITIVE CONTROL, on GNU grep (the box, CI): the measured command alone
    does miss the definition, so the file is the case and not a near miss. BSD grep — the measuring Mac's — reads past a
    NUL deep in a file, which is why the measurement never met this."""
    _app_with_a_stray_nul(tmp_path)
    if "GNU grep" in _machine_grep("--version"):
        assert str(_WANTED_LINE) not in _machine_grep("-rInE", "--", "function wanted", str(tmp_path))
    assert tree.tool_runner(tmp_path)("grep", {"pattern": "function wanted"}) == (
        f"{_APP}:{_WANTED_LINE}:function wanted() {{ return before1; }}")


def test_the_rows_before_the_nul_are_answered_once_and_in_place(tmp_path):
    """The second pass's rows take the place of the first pass's cut-short ones: a match before the NUL is not answered
    twice, and the file's rows stay together where the first pass put them."""
    _app_with_a_stray_nul(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.js").write_text("import { wanted } from '../depo/public/js/app.js';\n")
    rows = tree.tool_runner(tmp_path)("grep", {"pattern": "before1 =|wanted"}).splitlines()
    app = [f"{_APP}:2:const before1 = 1;", f"{_APP}:{_WANTED_LINE}:function wanted() {{ return before1; }}"]
    assert sorted(rows) == sorted(app + ["src/a.js:1:import { wanted } from '../depo/public/js/app.js';"])
    assert rows[rows.index(app[0]) + 1] == app[1]


def test_the_second_pass_keeps_to_the_search_path_glob_and_context(tmp_path):
    """The file is searched again only where the first pass searched: under the path asked for and through the glob; a
    file named as the path is answered as the first pass spells a lone file; context lines come with its rows."""
    _app_with_a_stray_nul(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "b.py").write_text("wanted = 1\n")
    run = tree.tool_runner(tmp_path)
    assert run("grep", {"pattern": "function wanted", "path": "src"}) == "(no matches)"
    assert run("grep", {"pattern": "function wanted", "glob": "*.py"}) == "(no matches)"
    assert run("grep", {"pattern": "function wanted", "glob": "*.js"}) == (
        f"{_APP}:{_WANTED_LINE}:function wanted() {{ return before1; }}")
    base = str(tmp_path.resolve())
    first = _machine_grep("-rInE", "--", "before1 =", f"{base}/{_APP}").replace(f"{base}/", "").strip()
    assert run("grep", {"pattern": "before1 =|function wanted", "path": _APP}).splitlines() == [
        first, first.replace("2:const before1 = 1;", f"{_WANTED_LINE}:function wanted() {{ return before1; }}")]
    assert run("grep", {"pattern": "function wanted", "context": 1}).splitlines() == [
        f"{_APP}-{_WANTED_LINE - 1}-const after{_WANTED_LINE - _NUL_LINE - 2} = {_WANTED_LINE - _NUL_LINE - 2};",
        f"{_APP}:{_WANTED_LINE}:function wanted() {{ return before1; }}"]


def test_a_file_whose_name_starts_with_the_stray_files_keeps_its_rows(tmp_path):
    """The stray file's cut-short rows are found by equality, not by a name prefix: `app.js-bak` begins with `app.js-`,
    the way `app.js`'s own context rows begin, and its rows are answered beside the stray file's."""
    _app_with_a_stray_nul(tmp_path)
    (tmp_path / f"{_APP}-bak").write_text("function wanted() { return 0; }\n")
    rows = tree.tool_runner(tmp_path)("grep", {"pattern": "function wanted"}).splitlines()
    assert sorted(rows) == sorted([f"{_APP}:{_WANTED_LINE}:function wanted() {{ return before1; }}",
                                   f"{_APP}-bak:1:function wanted() {{ return 0; }}"])


def test_the_first_passs_rows_are_replaced_by_equality_and_kept_in_place():
    """`_merged`: the stray file's rows in the first pass are the head of its whole answer; they are replaced where they
    stood, every other row is kept — `s-bak`'s too, though it starts the way `s`'s context rows do."""
    rows = ["a:1:x", "s:2:p", "s-3-q", "s-bak:1:p", "z:1:w"]
    assert tree._merged(rows, [["s:2:p", "s-3-q", "s:9:r"]]) == ["a:1:x", "s:2:p", "s-3-q", "s:9:r", "s-bak:1:p", "z:1:w"]
    assert tree._merged(rows, []) == rows


def test_rows_the_first_pass_never_answered_go_before_the_cut():
    """`_merged`: a stray file the first pass answered nothing from (every match past the NUL) is put just before the
    `GREP_MAX_LINES` cut, so a broad pattern cannot push the rows this pass exists for out of sight; under the cut it
    goes after every other row."""
    many = [f"f{i}:1:x" for i in range(tree.GREP_MAX_LINES + 50)]
    merged = tree._merged(many, [["s:9:r"], ["t:4:u", "t:5:v"]])
    assert merged[:tree.GREP_MAX_LINES][-3:] == ["s:9:r", "t:4:u", "t:5:v"]
    assert sorted(merged) == sorted(many + ["s:9:r", "t:4:u", "t:5:v"])
    assert tree._merged(["a:1:x"], [["s:9:r"]]) == ["a:1:x", "s:9:r"]


@pytest.mark.parametrize(("content", "stray"), [
    (b"plain text\n" * 100, False),
    (b"a" * 5000 + b"\x00" + b"b\n" * 10, True),
    (b"x\x00\n", True),
    ("metin\n".encode("utf-16-le") * 100, False),
    (bytes(range(256)) * 40, False),
    (b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 64 + b"function wanted\n", False),
    (b"a\x00" * 3 + b"b" * 2900, False),
    (b"\x01\x02\x03" * 1000 + b"\x00" + b"x" * 3000, False),
], ids=["no-nul", "one-nul-in-5kb", "small-file-one-nul", "utf-16", "binary", "image", "three-nuls-in-3kb",
        "control-bytes-throughout"])
def test_which_files_are_text_with_a_stray_nul(tmp_path, content, stray):
    """A NUL no more than once in every `NUL_SPACING` bytes, in a file that is otherwise text, is a stray NUL; an image,
    an archive or UTF-16 stays binary and skipped, as measured."""
    (tmp_path / "f").write_bytes(content)
    assert tree.stray_nul_files(tmp_path.resolve()) == (("f",) if stray else ())


def test_a_binary_file_is_still_skipped(tmp_path):
    """POSITIVE CONTROL for the second pass: an image whose bytes do hold the pattern (`grep -a` finds it) is not taken
    for text, and the look is answered as before."""
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 64 + b"function wanted\n")
    assert "logo.png" in _machine_grep("-rlaE", "--", "function wanted", str(tmp_path))
    assert tree.tool_runner(tmp_path)("grep", {"pattern": "function wanted"}) == "(no matches)"


def _measured_read_file(p: pathlib.Path, args: dict) -> str:
    """H26d's `read_file` code as it ran in the measured looks, copied line for line — the whole file read, then
    split — the oracle the bounded reader answers like. It reads the limits from `tree`;
    `test_the_tool_limits_are_the_measured_ones` pins those to H26d's values, so the equivalence is to the measured
    tool and not to whatever the constants become."""
    lines = p.read_text(encoding="utf-8", errors="replace").split("\n")
    a = max(1, int(args.get("offset") or 1))
    b = min(len(lines), a + min(int(args.get("limit") or tree.READ_MAX_LINES), tree.READ_MAX_LINES) - 1)
    out, size = [], 0
    for i in range(a, b + 1):
        row = f"{i}\t{lines[i - 1][:tree.LINE_MAX]}"
        size += len(row) + 1
        if size > tree.READ_MAX_CHARS:
            out.append(f"[cut at {tree.READ_MAX_CHARS} characters; read on from offset {i}]")
            break
        out.append(row)
    return "\n".join(out) + f"\n[{len(lines)} lines in file]"


_FILES = {"empty": b"", "one": b"x", "final-newline": b"x\n", "two": b"a\nb", "crlf": b"a\r\nb\r\n", "lone-cr": b"a\rb\r",
          "mixed": b"a\r\n\rb\n\nc\r", "not-utf8": b"\xff\xfe ok\n\xc3\n", "long-lines": (b"y" * 9000 + b"\n") * 3,
          "many": b"".join(b"l%d\n" % i for i in range(5000)), "wide": b"".join(b"z" * 1500 + b"\n" for _ in range(100)),
          "no-newline-long": b"q" * 20000, "utf8": "çğüş\nİ\n".encode() * 1000, "cr-long": (b"w" * 2500 + b"\r") * 5}


_WINDOWS = {"whole": {}, "from-3": {"offset": 3}, "2-and-3": {"offset": 2, "limit": 2}, "near-the-end": {"offset": 4990},
            "past-2000": {"offset": 1999, "limit": 5}}
#: Every file read whole, and every other window over one file it lands inside: how a file's lines end is the file's
#: question, and where a window starts and stops is the window's.
_READS = [(name, "whole") for name in sorted(_FILES)] + [
    ("mixed", "from-3"), ("mixed", "2-and-3"), ("many", "near-the-end"), ("many", "past-2000")]


@pytest.mark.parametrize("name,window", _READS, ids=[f"{window}-{name}" for name, window in _READS])
def test_read_file_answers_as_the_measured_reader_did(tmp_path, name, window):
    """The reader holds a line at a time instead of the file, and answers byte for byte as the measured one did."""
    args = _WINDOWS[window]
    (tmp_path / name).write_bytes(_FILES[name])
    assert tree.tool_runner(tmp_path)("read_file", {"path": name, **args}) == _measured_read_file(tmp_path / name,
                                                                                                   {"path": name, **args})


def test_the_tool_limits_are_the_measured_ones():
    """H26d's limits (`h26d_claude_code_like.py`): what every measured look's tool answers were cut at."""
    assert (tree.READ_MAX_LINES, tree.READ_MAX_CHARS, tree.LINE_MAX) == (2000, 80_000, 2000)
    assert (tree.GREP_MAX_LINES, tree.GLOB_MAX, tree.LIST_MAX, tree.GREP_TIMEOUT_S) == (200, 200, 300, 30)


def test_a_tree_past_the_entry_bound_is_refused_and_leaves_no_directory(repo, monkeypatch, tmp_path):
    """Git stores a tree that names one blob many times as one blob, and an export writes it that many times, so a small
    push from a fork can describe a head larger than the disk. POSITIVE CONTROL: the same tree one entry shorter exports
    whole, so the bound is what refused the first."""
    r, _, _ = repo
    monkeypatch.setattr(tree, "EXPORT_MAX_ENTRIES", 40)
    made, real_mkdtemp = [], tree.tempfile.mkdtemp
    monkeypatch.setattr(tree.tempfile, "mkdtemp", lambda **kw: made.append(real_mkdtemp(dir=tmp_path, **kw)) or made[-1])
    over, _ = _hand_built(r, [("100644", b"same\n", f"f{i:03}") for i in range(41)])
    at, _ = _hand_built(r, [("100644", b"same\n", f"f{i:03}") for i in range(40)])
    with pytest.raises(RuntimeError, match="more than 40 entries"):
        tree.export_head(str(r), over)
    assert len(made) == 1 and not pathlib.Path(made[0]).exists()
    out = tree.export_head(str(r), at)
    try:
        assert len(_exported(out)) == 40
    finally:
        shutil.rmtree(out)


def test_a_tree_past_the_byte_bound_is_refused_before_the_blob_that_crosses_it(repo, monkeypatch):
    """The bound is checked against the size `git cat-file` announces, before the blob is written. POSITIVE CONTROL: three
    of the same blob fit under the bound and export."""
    r, _, _ = repo
    monkeypatch.setattr(tree, "EXPORT_MAX_BYTES", 1000)
    over, _ = _hand_built(r, [("100644", b"x" * 300, f"f{i}") for i in range(4)])
    at, _ = _hand_built(r, [("100644", b"x" * 300, f"f{i}") for i in range(3)])
    with pytest.raises(RuntimeError, match="more than 1000 bytes"):
        tree.export_head(str(r), over)
    out = tree.export_head(str(r), at)
    try:
        assert sorted(_exported(out)) == ["f0", "f1", "f2"]
    finally:
        shutil.rmtree(out)
