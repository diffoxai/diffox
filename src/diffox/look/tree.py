"""The look's view of the repository: the pull request's head commit exported into a directory of its own, and the four
read-only tools the look explores it with — the tools the look was measured with (H26d's `tool_runner`).

THE HEAD, NOT THE CHECKOUT. The hosted service's clone sits on the default branch and only fetches the head as a ref,
so a tool reading the clone would read the wrong commit. The head is written out blob by blob into a fresh directory
(`export_head`): every file the commit holds, with the bytes it holds.

THE PULL REQUEST DOES NOT CHOOSE WHAT THE REVIEW CAN READ. Until 2026-11-18 the export was `git archive | tar -x`, and
`git archive` obeys the `.gitattributes` OF THE COMMIT IT EXPORTS: one line, `src/** export-ignore`, took those files
out of the tree, and the look's tools then answered that code the diff called did not exist. Found by reading, then
confirmed on a head of four files that exported two. The same file could rewrite content on the way out (`export-subst`,
`eol`, `working-tree-encoding`). No attribute is consulted now. The glob never walks through a link either (`_glob`).

WHAT DIFFERS FROM THE MEASUREMENT, said here so it is never mistaken for it: the measured trees were `git archive`
exports, so a path the repository marks `export-ignore` (many packages mark their tests) was absent from them and is
present here, and a text file a repository converts on checkout is read here as committed. The measured grep was BSD grep on the
measuring Mac; this one is the machine's grep under the C locale (so a file that is not UTF-8 is still searched, as BSD
grep did), in its own file order. The rows a model sees can come in another order when a search finds more than
`GREP_MAX_LINES` of them; nothing else in a tool's answer depends on the machine, and the one thing that did is mended:
a text file holding a stray NUL byte. GNU grep under the measured `-I` answers such a file's matches up to the NUL and none
after, saying nothing; the measuring Mac's BSD grep reads past a NUL deep in a file, so the measurement could not meet it.
`_grep` searches such a file a second time, as text.

FOUND 2026-11-04 IN PRODUCTION: a customer's 15,000-line `app.js` carries one NUL (a `'\\x00…'` string literal) near line
4,400. The look was told a function defined at line 9,090 and a handler at line 13,034 did not exist, and wrote "never
called" and "no handler" as critical findings — 73.7% of the comments the customer marked 👎 on later rounds.
"""
from __future__ import annotations

import fnmatch
import functools
import os
import pathlib
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from typing import Callable, Iterator

#: H26d's tool limits, as measured: a read is the whole file up to 2,000 lines, each line cut at 2,000 characters and a
#: call at 80,000; a search answers 200 rows; a glob 200 paths; a listing 300 entries.
READ_MAX_LINES, READ_MAX_CHARS, LINE_MAX = 2000, 80_000, 2000
GREP_MAX_LINES, GLOB_MAX, LIST_MAX = 200, 200, 300
#: H26d's soft budget: from call `WARN_FROM` on, every answer says how many of `BUDGET_CALLS` are spent. The hard stop is
#: `LLMClient.run_tools`'s own `max_tool_calls`, handed the same `BUDGET_CALLS` (`look.pipeline`).
BUDGET_CALLS, WARN_FROM = 40, 32
#: H05's and H26d's grep timeout, in seconds.
GREP_TIMEOUT_S = 30
#: Directories no search descends into, as measured.
SKIP_DIRS = ("node_modules", ".git")
#: A full commit id, as `export_head` accepts one: SHA-1 or SHA-256.
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
#: The C locale: a file that is not valid UTF-8 is searched as bytes, not skipped as binary.
_GREP_ENV = dict(os.environ, LC_ALL="C")
#: WHEN A FILE WITH A NUL IN IT IS TEXT: at most one NUL in every `NUL_SPACING` bytes and at most one control byte in a
#: hundred. Compressed data — an image, an archive, a font — has a NUL about every 256 bytes and control bytes throughout;
#: UTF-16 has one every other byte. Those stay skipped, as measured; a source file with a stray NUL is searched as text.
NUL_SPACING, CONTROL_SPACING = 1000, 100
#: A file larger than this is not scanned for a stray NUL: it is data, not code a review reads, and grep skips it as before.
STRAY_SCAN_MAX_BYTES = 20_000_000
#: The bytes counted as control: C0 without tab, the line and page breaks and escape, and DEL.
_CONTROL = bytes(c for c in range(32) if c not in (9, 10, 11, 12, 13, 27)) + b"\x7f"


def _entry_parts(path: str) -> tuple[str, ...]:
    """The components of one tree entry's path, refused unless every one is a plain name. Git itself never writes `..`,
    an empty component or `.git` into a tree and a host that checks objects never accepts one; a tree built by hand can
    hold any of them, and this function is what stands between such a name and a write outside the export."""
    parts = tuple(path.split("/"))
    if not path or any(part in ("", ".", "..") or part.lower() == ".git" for part in parts) or "\x00" in path:
        raise ValueError(f"tree entry {path!r} is not a path inside a repository")
    return parts


def _real_dir(dest: pathlib.Path, parts: tuple[str, ...], made: set[tuple[str, ...]]) -> pathlib.Path:
    """`dest/parts` as a directory this export created, each level made once (`made`).

    A LEVEL THAT IS ALREADY A FILE OR A LINK GIVES WAY TO THE DIRECTORY, AND IS NEVER WALKED THROUGH. It is there because
    an earlier entry wrote it under the same name: `DOCS` beside `docs/a.md` on a disk that ignores case, or a tree
    built by hand that lists `a` as a link out and `a/b` as a file. It is removed (`unlink`, which removes a link and
    never follows one) and a real directory is made in its place, as `tar` did. `os.makedirs(exist_ok=True)` would have
    gone through the link, and the next file would have landed where it points. Refusing the level instead ended the
    whole review of such a head (the reviewer's third finding on the pull request that introduced this export); the old
    export read it."""
    here = dest
    for i, part in enumerate(parts, 1):
        here = here / part
        if parts[:i] in made:
            continue
        try:
            os.mkdir(here)
        except FileExistsError:
            if not stat.S_ISDIR(os.lstat(here).st_mode):
                os.unlink(here)
                os.mkdir(here)
        made.add(parts[:i])
    return here


def _cleared(path: pathlib.Path) -> None:
    """Whatever an earlier entry of this export left at `path` is removed, so the entry about to be written lands on a
    name that holds nothing: never ON what is there, and never THROUGH it when what is there is a link.

    A NAME CAN COME TWICE. On a disk that ignores case (the default on macOS) `README` and `readme` are
    one name, and git on Linux commits both; a tree built by hand can list one name twice outright.
    `git archive | tar -x` let the later entry replace the earlier one, and so does this. Refusing
    instead (`O_EXCL` alone) ended the whole review of such a head.

    A DIRECTORY IS THE ONE THING NEVER REMOVED: a file that comes after a directory of its own name (`Docs/a.md`, then
    `docs`) is refused as a bad tree, which ends the export — as it ended the old one, where `tar` says "Can't replace
    existing directory with non-directory". The other order is `_real_dir`'s, and there the directory wins."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        return
    except (IsADirectoryError, PermissionError) as exc:        # Linux says the first, macOS the second, of a directory
        raise ValueError(f"tree entry {path.name!r} is both a file and a directory") from exc


#: 🔴 THE MOST A HEAD'S EXPORT HOLDS, IN ENTRIES AND IN BYTES. A pull request's head is a stranger's tree, a fork's for
#: most outside contributions, and git stores a tree that names one blob a hundred thousand times as one blob, so a small
#: push can describe a tree larger than the disk this export shares. Nothing bounded it: `git ls-tree`'s whole answer was
#: held in memory before the first file was written, and every blob was then written out. Past either bound the export
#: fails, as an unreadable head always has. Chosen, not measured: each is set far above a tree this service is meant to
#: review, and the entries bound also caps what the listing holds in memory.
EXPORT_MAX_ENTRIES = 300_000
EXPORT_MAX_BYTES = 4 << 30


def _listed(repo_root: str, head_sha: str) -> list:
    """The entries of the commit's tree, `(mode, kind, oid, parts)` in `git ls-tree` order, read as git writes them and
    refused past `EXPORT_MAX_ENTRIES` (a `ValueError`), so a tree with no end is never held whole."""
    entries: list = []
    with tempfile.TemporaryFile() as git_err:
        git = subprocess.Popen(["git", "-C", repo_root, "ls-tree", "-r", "-z", "--full-tree", head_sha],
                               stdout=subprocess.PIPE, stderr=git_err)
        try:
            rest = b""
            for piece in iter(lambda: git.stdout.read(1 << 16), b""):
                *records, rest = (rest + piece).split(b"\x00")
                for record in records:
                    if not record:
                        continue
                    if len(entries) == EXPORT_MAX_ENTRIES:
                        raise ValueError(f"the head's tree holds more than {EXPORT_MAX_ENTRIES} entries")
                    meta, _, raw = record.partition(b"\t")
                    mode, kind, oid = meta.decode("ascii").split(" ")
                    entries.append((mode, kind, oid, _entry_parts(os.fsdecode(raw))))
        finally:
            git.stdout.close()
            if git.poll() is None:
                git.kill()
            status = git.wait()
        if status != 0:
            git_err.seek(0)
            raise RuntimeError(f"git ls-tree failed ({status}): {git_err.read().decode('utf-8', 'replace').strip()[:300]}")
    return entries


def _write_head(repo_root: str, head_sha: str, dest: pathlib.Path) -> None:
    """Every entry of the commit's tree written under `dest`: a regular file with its committed bytes, a link as a link,
    a submodule as an empty directory. `git ls-tree` names the entries and ONE `git cat-file --batch` hands over the
    blobs in that order, each copied in pieces so a large file costs a piece of memory. No attribute, filter or
    conversion takes part, so a pointer file stays the pointer it is. A name that comes twice keeps its last entry
    (`_cleared`). A tree past `EXPORT_MAX_ENTRIES` entries or `EXPORT_MAX_BYTES` bytes is refused (a `ValueError`): the
    entries as they are listed, the bytes before the blob that would cross the bound is written."""
    entries = _listed(repo_root, head_sha)
    made: set[tuple[str, ...]] = set()
    written = 0
    with tempfile.TemporaryFile() as wanted, tempfile.TemporaryFile() as git_err:
        wanted.write("".join(f"{oid}\n" for _, kind, oid, _ in entries if kind == "blob").encode("ascii"))
        wanted.seek(0)
        git = subprocess.Popen(["git", "-C", repo_root, "cat-file", "--batch"], stdin=wanted, stdout=subprocess.PIPE,
                               stderr=git_err)
        try:
            for mode, kind, oid, parts in entries:
                parent = _real_dir(dest, parts[:-1], made)
                if kind != "blob":                              # a submodule: the directory, as an archive wrote it
                    _real_dir(dest, parts, made)
                    continue
                header = git.stdout.readline().split()
                if len(header) != 3 or header[0].decode("ascii") != oid or header[1] != b"blob":
                    raise RuntimeError(f"git cat-file answered {b' '.join(header)[:80]!r} for {oid}")
                left = int(header[2])
                written += left
                if written > EXPORT_MAX_BYTES:
                    raise ValueError(f"the head's tree holds more than {EXPORT_MAX_BYTES} bytes")
                path = parent / parts[-1]
                _cleared(path)
                if mode == "120000":
                    os.symlink(os.fsdecode(git.stdout.read(left)), path)
                    left = 0
                else:
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                    with os.fdopen(os.open(path, flags, 0o755 if mode == "100755" else 0o644), "wb") as out:
                        while left:
                            piece = git.stdout.read(min(left, 1 << 20))
                            if not piece:
                                raise RuntimeError(f"git cat-file ended inside {oid}")
                            out.write(piece)
                            left -= len(piece)
                git.stdout.read(1)                                 # the newline `--batch` puts after every object
        finally:
            git.stdout.close()
            status = git.wait()
        if status != 0:
            git_err.seek(0)
            raise RuntimeError(f"git cat-file failed ({status}): {git_err.read().decode('utf-8', 'replace').strip()[:300]}")


def export_head(repo_root: str, head_sha: str) -> pathlib.Path:
    """The commit `head_sha` of the clone at `repo_root`, written into a new temporary directory, which the caller
    removes. Every file the commit holds is there with the bytes it holds (`_write_head`; the module docstring says why
    this is no longer `git archive`). A failure is raised, never a partial tree, and the directory it was writing into is
    removed first.

    THE SHA IS A FULL COMMIT ID OR NOTHING: 40 (SHA-1) or 64 (SHA-256) hexadecimal characters, refused otherwise — so no
    value, whatever wrote it into the payload, reaches git as an option (`--output=...`), and none is a SHORT id, which
    git resolves as a branch first when a branch of that name exists (a full id it always reads as the object). It is
    then checked to name a commit (`git rev-parse --verify --end-of-options <sha>^{commit}`), and that full id is what
    the export is handed. `diffox prepare` writes the full id (`git rev-parse`)."""
    if not _SHA.fullmatch(head_sha or ""):
        raise ValueError(f"head_sha {head_sha!r} is not a commit id")
    resolved = subprocess.run(["git", "-C", repo_root, "rev-parse", "--verify", "--quiet", "--end-of-options",
                               f"{head_sha}^{{commit}}"], capture_output=True, text=True)
    if resolved.returncode != 0 or not _SHA.fullmatch(resolved.stdout.strip()):
        raise RuntimeError(f"export of {head_sha}: no commit of that id in {repo_root}")
    head_sha = resolved.stdout.strip()
    dest = pathlib.Path(tempfile.mkdtemp(prefix="diffox-look-"))
    try:
        _write_head(repo_root, head_sha, dest)
    except (OSError, ValueError, RuntimeError) as exc:
        shutil.rmtree(dest, ignore_errors=True)
        raise RuntimeError(f"export of {head_sha} failed: {exc}") from exc
    return dest


def inside(root: pathlib.Path, path: str) -> pathlib.Path:
    """`path` resolved under `root`; one that leaves it — `..`, an absolute path, a link pointing out — is refused, and so is
    a symlink loop: Python 3.12's `resolve` raises `RuntimeError` for one, which no runner answered as a bad input, so a model
    that read `a` in a head holding `a -> b -> a` ended the whole review or question.

    A PATH THAT IS NOT TEXT IS A BAD INPUT TOO, and for the same reason it is said here: a model that sent a number or a
    list where a path goes met `.lstrip` on it, an `AttributeError`, which no runner answers either. `None` is no path
    given, and means the head itself."""
    if path is not None and not isinstance(path, str):
        raise TypeError(f"path must be a string, not {type(path).__name__}")
    root = root.resolve()
    try:
        p = (root / (path or ".").lstrip("/")).resolve()
    except RuntimeError as exc:
        raise ValueError("path is a symlink loop") from exc
    if p != root and root not in p.parents:
        raise ValueError("path is outside the repository")
    return p


def _list_dir(root: pathlib.Path, args: dict) -> str:
    """One directory's names, a directory marked with a slash.

    A LINK IS MARKED ONLY WHEN IT STAYS INSIDE THE HEAD. `is_dir` follows a link, so a head that committed `x -> /etc/app`
    was answered `x/` or `x` by whether that path of the REVIEWING MACHINE is a directory: one bit about a disk the model
    has no business asking about, and text in a pull request can ask the model to repeat a listing. Nothing could be read
    through such a link (`inside` refuses it); now it is not described either. A link to a directory of the head keeps
    its slash, and `list_dir` on it lists that directory as before.

    WHERE IT POINTS IS ASKED FIRST, AND WHAT IS THERE ONLY IF IT IS IN THE HEAD. Asked the other way round the link was
    still followed out: `is_dir` on a link into a folder this process may not enter raises `PermissionError`, which put
    an error where the whole listing should be (and ended a question or a scan, whose first message is this listing
    with no runner around it), and the error itself said what the slash no longer does."""
    p = inside(root, args.get("path", "."))
    base = root.resolve()
    names = sorted(x.name + ("/" if _within(base, x) and x.is_dir() else "") for x in p.iterdir())
    more = f"\n... {len(names) - LIST_MAX} more" if len(names) > LIST_MAX else ""
    return "\n".join(names[:LIST_MAX]) + more


def _lines(f) -> "Iterator[tuple[str, bool]]":
    """Each line of the text file `f` as (at most its first `LINE_MAX` characters, whether a newline ended it), read in
    bounded pieces — `readline(LINE_MAX)` — so a 1 GB file with no newline costs a line's worth of memory, not a gigabyte.
    `f` is opened in text mode as `Path.read_text` opens a file (UTF-8, errors replaced, universal newlines), so `\\r\\n`
    and a lone `\\r` end a line exactly as they did in the measured reader."""
    while True:
        head = f.readline(LINE_MAX)
        if not head:
            return
        ended = head.endswith("\n")
        while not ended:
            more = f.readline(LINE_MAX)
            if not more:
                break
            ended = more.endswith("\n")
        yield (head[:-1] if head.endswith("\n") else head), ended


def _read_file(root: pathlib.Path, args: dict) -> str:
    """H26d's `read_file`, answer for answer — the file split on `\\n` exactly as `str.split("\\n")` splits it (a final
    newline leaves one more, empty, line, and the count says so) — but read line by line in bounded pieces rather than
    whole, so the size of a file the pull request added cannot exhaust the reviewing machine's memory."""
    p = inside(root, args["path"])
    a = max(1, int(args.get("offset") or 1))
    last = a + min(int(args.get("limit") or READ_MAX_LINES), READ_MAX_LINES) - 1
    out, size, n, ended, cut = [], 0, 0, True, False

    def take(i: int, raw: str) -> None:
        nonlocal size, cut
        if cut or not a <= i <= last:
            return
        row = f"{i}\t{raw[:LINE_MAX]}"
        size += len(row) + 1
        if size > READ_MAX_CHARS:
            out.append(f"[cut at {READ_MAX_CHARS} characters; read on from offset {i}]")
            cut = True
            return
        out.append(row)

    with open(p, encoding="utf-8", errors="replace") as f:
        for n, (raw, ended) in enumerate(_lines(f), 1):
            take(n, raw)
    total = n + 1 if ended else n
    if ended:
        take(total, "")
    return "\n".join(out) + f"\n[{total} lines in file]"


def _stray_nul(path: pathlib.Path) -> bool:
    """Whether the file at `path` is text with a stray NUL byte in it: at least one NUL, no more than one in every
    `NUL_SPACING` bytes, control bytes no more than one in every `CONTROL_SPACING` (one of each is allowed in a file too
    small to have the spacing). Read in pieces and given up on as binary as soon as the bytes read so far hold too many
    control bytes, so an image or an archive costs one piece."""
    size = nul = control = 0
    try:
        with open(path, "rb") as f:
            while chunk := f.read(1 << 16):
                size += len(chunk)
                if size > STRAY_SCAN_MAX_BYTES:
                    return False
                nul += chunk.count(0)
                control += len(chunk) - len(chunk.translate(None, _CONTROL))
                if control > max(1, size // CONTROL_SPACING):
                    return False
    except OSError:
        return False
    return 0 < nul <= max(1, size // NUL_SPACING)


@functools.lru_cache(maxsize=4)
def stray_nul_files(root: pathlib.Path) -> tuple[str, ...]:
    """Every file under the exported head at `root` (resolved) that is text with a stray NUL (`_stray_nul`), as a path
    relative to `root`, walked as grep's `-r` walks: outside `SKIP_DIRS` and never through a link. ONE WALK PER HEAD,
    cached on `root`: a look's export does not change under it, and a few entries of a few names each are all it keeps."""
    found = []
    for top, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            path = pathlib.Path(top, name)
            if not path.is_symlink() and path.is_file() and _stray_nul(path):
                found.append(path.relative_to(root).as_posix())
    return tuple(found)


def _search(cmd: list[str], prefix: str) -> list[str]:
    """One grep run's rows, each path made relative to the head (`prefix` stripped) and each row cut at 400 characters."""
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=GREP_TIMEOUT_S, errors="replace", env=_GREP_ENV)
    # STATUS 2 IS AN ERROR, NOT "NO MATCH" (1): a pattern grep cannot read must reach the model as one, or a broken search
    # reads as a clean one. An error beside matches (an unreadable file somewhere) still answers the matches.
    if r.returncode == 2 and not r.stdout:
        raise ValueError(f"grep failed: {r.stderr.strip()[:300] or 'no message'}")
    return [x.replace(prefix, "")[:400] for x in r.stdout.splitlines()]


def _merged(rows: list[str], again: list[list[str]]) -> list[str]:
    """The first pass's `rows` with each stray file's whole answer (`again`, one list per file) in place of that file's
    cut-short rows.

    FOUND BY EQUALITY, NEVER BY A NAME PREFIX: the first pass stopped at the NUL, so its rows from the file are the head of
    the file's whole answer, row for row — and a prefix such as `app.js-` is also the start of another file's name
    (`app.js-bak`, `api-v2/`), whose rows a prefix would delete. A file the first pass answered nothing from goes JUST
    BEFORE THE CUT, not after every other row: appended, its rows — the ones past the NUL this pass exists to answer —
    would be the first to fall past `GREP_MAX_LINES` under a broad pattern."""
    late: list[str] = []
    for whole in again:
        at = next((i for i, x in enumerate(rows) if whole and x == whole[0]), None)
        if at is None:
            late += whole
            continue
        k = 0
        while k < len(whole) and at + k < len(rows) and rows[at + k] == whole[k]:
            k += 1
        rows = rows[:at] + whole + rows[at + k:]
    at = min(len(rows), max(0, GREP_MAX_LINES - len(late)))
    return rows[:at] + late + rows[at:]


def _grep(root: pathlib.Path, args: dict) -> str:
    p = inside(root, args.get("path", "."))
    pattern = args["pattern"]
    if not isinstance(pattern, str):
        raise TypeError(f"pattern must be a string, not {type(pattern).__name__}")
    ctx = max(0, min(5, int(args.get("context") or 0)))
    around = [f"-C{ctx}"] if ctx else []
    glob = args.get("glob")
    cmd = ["grep", "-rInE"] + around + ([f"--include={glob}"] if glob else [])
    cmd += [f"--exclude-dir={d}" for d in SKIP_DIRS] + ["--", pattern, str(p)]
    base = root.resolve()
    prefix = str(base) + "/"
    rows = _search(cmd, prefix)
    # THE SECOND PASS (the module docstring says why): each text file with a stray NUL that this search covers is searched
    # again as text, `-a`, and its rows take the place of the ones the first pass cut short at the NUL (`_merged`). A file
    # named as the search's own path is searched as the first pass searched it, so its rows are spelled as they were.
    again = []
    for name in stray_nul_files(base):
        full = base / name
        if not (full == p or p in full.parents) or (glob and not fnmatch.fnmatchcase(full.name, glob)):
            continue
        if full == p:
            rows = _search(["grep", "-rnaE"] + around + ["--", pattern, str(full)], prefix)
            continue
        again.append(_search(["grep", "-naHE"] + around + ["--", pattern, str(full)], prefix))
    rows = _merged(rows, again)
    more = f"\n... {len(rows) - GREP_MAX_LINES} more lines" if len(rows) > GREP_MAX_LINES else ""
    return ("\n".join(rows[:GREP_MAX_LINES]) + more) or "(no matches)"


def _within(base: pathlib.Path, path: pathlib.Path) -> bool:
    """Whether `path`, links followed, is `base` or under it — a glob skips what `inside` would refuse. Asked without
    touching what a link points at: `resolve` reads the links and not their target. A link that goes round in a circle
    is nowhere, so it is not inside; Python 3.12's `resolve` raises for one, and this is asked of every name a listing
    or a glob meets."""
    try:
        real = path.resolve()
    except RuntimeError:
        return False
    return real == base or base in real.parents


#: What a search that ran past `GREP_TIMEOUT_S` answers, grep's and glob's alike.
_TOO_LONG = "the search took longer than {} s; narrow it with a path"


def _matched(here: pathlib.Path, parts: list[str], deadline: float) -> "Iterator[pathlib.Path]":
    """Every path under the real directory `here` that the pattern components `parts` name, one component per level, as
    `pathlib.Path.glob` reads a pattern on Python 3.12 — with one difference that is the point of this function: NO
    DIRECTORY IS ENTERED THROUGH A LINK, whichever component names it. A `**` component stands for `here` and every real
    directory below it; as the LAST component it names directories only, so it answers no file."""
    if time.monotonic() > deadline:
        raise ValueError(_TOO_LONG.format(GREP_TIMEOUT_S))
    part, rest = parts[0], parts[1:]
    if part == "**" and not rest:
        return
    try:
        with os.scandir(here) as listing:
            entries = list(listing)
    except PermissionError:
        return
    # `node_modules` is never entered: no path under one was ever answered (the filter in `_glob`), so nothing is lost.
    below = [e for e in entries if e.name != "node_modules" and e.is_dir(follow_symlinks=False)]
    if part == "**":
        yield from _matched(here, rest, deadline)
        for entry in below:
            yield from _matched(pathlib.Path(entry.path), parts, deadline)
        return
    named = re.compile(fnmatch.translate(part)).match
    if rest:
        for entry in below:
            if named(entry.name):
                yield from _matched(pathlib.Path(entry.path), rest, deadline)
        return
    for entry in entries:
        if named(entry.name):
            yield pathlib.Path(entry.path)


def _glob(root: pathlib.Path, args: dict) -> str:
    """NOT AS MEASURED, in two ways. The measured glob stripped every leading `.` and `/` (`str.lstrip("./")`), so
    `.github/**` searched `github/**` and found nothing; here only a leading `./` or `/` goes, and a pattern climbing out
    with `..` is refused. And the measured glob was `pathlib.Path.glob`, which enters a directory through a link: a head
    holding `link -> /` and the pattern `link/**/*` made it list the reviewing machine's whole disk — answering nothing,
    because no path outside the head is ever returned, but with no end to how long it took. The walk here is this
    module's own (`_matched`), stays inside real directories of the head, and stops at grep's time limit.

    WHAT A PATTERN MEANS IS UNCHANGED for a head without links, and a test compares the two on one: a component is
    matched as `fnmatch` matches a name, `**` is whole components only, and a pattern that ends in `**` or `/` names
    directories and so answers no file."""
    base = root.resolve()
    pattern = str(args["pattern"]).replace("\\", "/")
    while pattern.startswith("./"):
        pattern = pattern[2:]
    pattern = pattern.lstrip("/")
    parts = [part for part in pattern.split("/") if part not in ("", ".")]
    if ".." in parts:
        raise ValueError("path is outside the repository")
    if not parts:
        raise ValueError(f"Unacceptable pattern: {pattern!r}")
    if any("**" in part and part != "**" for part in parts):
        raise ValueError("Invalid pattern: '**' can only be an entire path component")
    found = () if pattern.endswith("/") else _matched(base, parts, time.monotonic() + GREP_TIMEOUT_S)
    # `_within` BEFORE `is_file`, for `_list_dir`'s reason: a matched link that leaves the head is dropped without
    # being followed, where `is_file` on one this process may not reach failed the whole search.
    hits = sorted({x.relative_to(base).as_posix() for x in found
                   if _within(base, x) and x.is_file() and "node_modules" not in x.parts})
    more = f"\n... {len(hits) - GLOB_MAX} more" if len(hits) > GLOB_MAX else ""
    return ("\n".join(hits[:GLOB_MAX]) + more) or "(no files)"


_TOOLS: dict[str, Callable[[pathlib.Path, dict], str]] = {
    "list_dir": _list_dir, "read_file": _read_file, "grep": _grep, "glob": _glob}


def tool_runner(root: pathlib.Path) -> Callable[[str, dict], str]:
    """The look's `run_tool` over the exported head at `root`: each call counted, and from call `WARN_FROM` on its answer
    ends with the budget sentence the look was measured with.

    EVERY FAILURE IS ANSWERED, never absorbed and never fatal: `LLMClient.run_tools` hands a `ValueError`, `TypeError`
    or `KeyError` back to the model as a bad input, so a file the model guessed (`OSError`) or a search past its time is
    turned into one — the model is told and goes on, and the call stays in the ledger as a call."""
    used = [0]
    lock = threading.Lock()

    def run(name: str, args: dict) -> str:
        with lock:
            used[0] += 1
            n = used[0]
        if name not in _TOOLS:
            raise KeyError(f"unknown tool {name}")
        try:
            out = _TOOLS[name](root, args)
        except (ValueError, TypeError, KeyError):
            raise
        except OSError as exc:
            raise ValueError(f"{type(exc).__name__}: {exc.strerror or exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise ValueError(_TOO_LONG.format(GREP_TIMEOUT_S)) from exc
        if n >= WARN_FROM:
            out += f"\n[{n} of {BUDGET_CALLS} tool calls used: start concluding and submit what you have verified]"
        return out

    return run
