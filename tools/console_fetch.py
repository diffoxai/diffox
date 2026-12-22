"""Fetch the console's build that `deploy/console.pin` names, and put it where the package carries it.

The console lives in another repository, https://github.com/diffoxai/console. Its CI commits every build of its `main`
to a `builds` branch. This repository names ONE of those commits by its id, in `deploy/console.pin`, and this runs
before the wheel is built: the commit is fetched, checked, and written as one archive,
`src/diffox/service/console_app.zip`, which `pyproject.toml` packages and `diffox.service.console_files` serves at
`/console`. Git ignores the archive: it is another repository's output and is never committed here.

SO THE CONSOLE CHANGES BY A LINE OF THIS REPOSITORY, through the same pull request, checks and approval as any other
change, and an older release ships the console it pinned. Nothing the console's repository does reaches a package by
itself.

WHAT IS FETCHED IS EXACTLY WHAT IS PINNED: a commit is asked for by its id, which is the hash of its content, and the
id of what came back is compared again. The repository is public, so this holds no key, and it offers none: git is told
to use no stored credential and to ask nobody for one.

A PIN THAT CANNOT BE HONOURED FAILS THE BUILD, BEFORE THE WHEEL EXISTS: no route to GitHub, a commit that is not a
build, a pin that names none. A wheel that quietly shipped without its console would leave a record that reads like one
that has it, and its server would have no console at all. Any archive left from an earlier run is removed when the pin
names none, so it cannot ride along into a wheel built by hand.

THE ARCHIVE IS THE SAME BYTES FOR THE SAME PIN (names sorted, one fixed time, one compression), so its sha256, printed
here, is what a later reader compares.

🔴 NOTHING OF THE COMMIT IS EVER WRITTEN TO DISK AND READ BACK. A checkout packed by the files it holds follows a
symbolic link wherever it points: a build holding `assets/x.js -> /proc/self/environ` would put this process's
environment into an archive the service hands to anybody. So the files are read out of git's own objects, by the
tree's listing, and an entry that is not a plain file (a link, a submodule, an executable) is refused by its mode
before anything is read. No path of the commit is ever opened on this machine.

AND `--served` ASKS A RUNNING SERVER. A wheel can carry the archive and the service still not serve it (a damaged file
is said on the service's error stream and is then no console, so that reviews go on): this asks the server for the page
and for `build.json` and compares them with the archive built here.

    python3 tools/console_fetch.py                                  # before the wheel is built
    python3 tools/console_fetch.py --check                          # fetch and check, write nothing
    python3 tools/console_fetch.py --served http://127.0.0.1:8000   # the server there serves this build
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from typing import Callable, Optional

REPO = pathlib.Path(__file__).resolve().parents[1]
PIN = REPO / "deploy" / "console.pin"
OUT = REPO / "src" / "diffox" / "service" / "console_app.zip"
#: The console's repository. Public, so reading it takes no key.
REMOTE = "https://github.com/diffoxai/console.git"
#: What a build must carry to be one: the page, and the file that names its source.
PAGE, BUILD = "index.html", "build.json"
_COMMIT = re.compile(r"[0-9a-f]{40}")
#: A file of the build as the service will be asked for it: plain segments, no way out of the build.
_NAME = re.compile(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*")
#: The one time every entry of the archive carries, so the same build is the same bytes.
_EPOCH = (1980, 1, 1, 0, 0, 0)
#: How long the fetch may take.
FETCH_SECONDS = 120
#: What git calls a plain file that is not executable: the one kind of entry a build is made of.
PLAIN_FILE = ("100644", "blob")
#: Where the service serves the build (`console_files.PREFIX`).
PREFIX = "/console"


class Refused(Exception):
    """Why the pin cannot be honoured, in a sentence for the log."""


def pinned(text: str) -> Optional[str]:
    """The commit a pin file names, or `None` for a file that names none. Blank lines and `#` lines are not the pin;
    anything else must be ONE commit id, whole: a pin that is half a line or two lines is refused, never guessed at."""
    lines = [line.strip() for line in text.splitlines()]
    named = [line for line in lines if line and not line.startswith("#")]
    if not named:
        return None
    if len(named) != 1 or _COMMIT.fullmatch(named[0]) is None:
        raise Refused(f"the pin must be one commit id of 40 hex digits, and it reads {named!r}")
    return named[0]


def _git(cwd: pathlib.Path, *args: str, env: Optional[dict] = None, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)


def _fetched(work: pathlib.Path, commit: str, remote: str) -> None:
    """Fetch `commit` from `remote` into the repository at `work`, with no credential offered and nobody asked for one:
    an empty `credential.helper` drops the ones the machine is configured with."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        got = _git(work, "-c", "credential.helper=", "fetch", "--quiet", "--depth=1", remote, commit, env=env,
                   timeout=FETCH_SECONDS)
    except subprocess.TimeoutExpired:
        raise Refused(f"the pinned commit could not be fetched: {remote}: no answer in {FETCH_SECONDS}s") from None
    if got.returncode != 0:
        said = (" ".join((got.stderr or got.stdout).split()) or "failed")[-300:]
        raise Refused(f"the pinned commit could not be fetched: {remote}: {said}")


def files_of(work: pathlib.Path, commit: str) -> dict:
    """The files of `commit`, name to bytes, READ FROM GIT'S OBJECTS AND NEVER FROM A CHECKOUT (the module's 🔴). An
    entry that is not a plain, non-executable file is refused by its mode, before any content is read."""
    listed = _git(work, "ls-tree", "-r", "-z", "--full-tree", commit)
    if listed.returncode != 0:
        raise Refused("the fetched commit's files could not be listed")
    files: dict = {}
    for entry in filter(None, listed.stdout.split("\0")):
        meta, name = entry.split("\t", 1)
        mode, kind, blob = meta.split()
        if (mode, kind) != PLAIN_FILE:
            raise Refused(f"the build holds {name!r} as a {mode} {kind}, and a build is plain files alone")
        read = subprocess.run(["git", "cat-file", "blob", blob], cwd=work, capture_output=True, timeout=60)
        if read.returncode != 0:
            raise Refused(f"{name!r} could not be read out of the fetched commit")
        files[name] = read.stdout
    return files


def source_of(files: dict) -> Optional[str]:
    """The commit of the console's source a build says it was made from (`build.json`), or `None`."""
    try:
        source = json.loads(files[BUILD])["source"]
    except (ValueError, KeyError, TypeError):
        return None
    return source if isinstance(source, str) and _COMMIT.fullmatch(source) is not None else None


def archive(files: dict) -> bytes:
    """A build's files as one archive, the same bytes for the same files. Refuses what is not a build: no page, no
    `build.json` naming a source commit, or a file whose name could not be asked for under the prefix."""
    names = sorted(files)
    odd = [name for name in names if _NAME.fullmatch(name) is None or ".." in name.split("/")]
    if odd:
        raise Refused(f"the build carries names it must not: {odd}")
    if PAGE not in names or BUILD not in names:
        raise Refused(f"the commit is not a build: it has no {PAGE} or no {BUILD}")
    if source_of(files) is None:
        raise Refused(f"{BUILD} names no source commit")
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as out:
        for name in names:
            entry = zipfile.ZipInfo(name, date_time=_EPOCH)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            out.writestr(entry, files[name], compresslevel=9)
    return packed.getvalue()


def fetch(commit: str, *, remote: str) -> tuple[bytes, str]:
    """The pinned build as `(archive, source commit)`."""
    with tempfile.TemporaryDirectory(prefix="console-fetch-") as scratch:
        work = pathlib.Path(scratch)
        if _git(work, "init", "--quiet").returncode != 0:
            raise Refused("git could not start a repository to fetch into")
        _fetched(work, commit, remote)
        got = _git(work, "rev-parse", "FETCH_HEAD").stdout.strip()
        if got != commit:
            raise Refused(f"asked for {commit} and was given {got or 'nothing'}")
        files = files_of(work, commit)
        return archive(files), str(source_of(files))


def _get(url: str) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers={"Accept": "*/*"})
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:  # noqa: S310 - the address the caller named
            return answer.status, answer.read()
    except urllib.error.HTTPError as refused:
        return refused.code, refused.read()


def served(base: str, commit: str, out: pathlib.Path, get: Callable[[str], tuple]) -> str:
    """Whether the service at `base` serves the build this commit pins; the sentence for the log, or `Refused`.

    The pinned build is compared with the archive this run built (`out`): the page, which names every hashed file of the
    build, and `build.json`, which names its source. Both byte for byte. A pin that names none never gets here (`main`)."""
    try:
        with zipfile.ZipFile(out) as packed:
            built = {name: packed.read(name) for name in (PAGE, BUILD)}
        for name, path in ((BUILD, PREFIX + "/" + BUILD), (PAGE, PREFIX + "/")):
            status, body = get(base + path)
            if status != 200 or body != built[name]:
                raise Refused(f"{path} answers {status} and is not the {name} of the pinned build {commit}")
    except (OSError, zipfile.BadZipFile, KeyError) as broken:
        raise Refused(f"the pinned build could not be compared with what the server serves: {broken}") from None
    return f"console: the server serves {commit} (source {source_of(built)})"


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pin", type=pathlib.Path, default=PIN)
    parser.add_argument("--out", type=pathlib.Path, default=OUT)
    parser.add_argument("--remote", default=REMOTE, help="fetch from here instead of GitHub (a test's repository)")
    parser.add_argument("--check", action="store_true", help="fetch and check, and write nothing")
    parser.add_argument("--served", metavar="URL", help="ask the service at URL whether it serves the pinned build")
    args = parser.parse_args(argv)
    try:
        commit = pinned(args.pin.read_text(encoding="utf-8"))
        if commit is None:
            if not args.check and args.served is None and args.out.exists():
                args.out.unlink()
            raise Refused(f"no console is pinned in {args.pin}, and the server draws none of its own: "
                          "a release must pin a build")
        if args.served is not None:
            print(served(args.served.rstrip("/"), commit, args.out, _get))
            return 0
        packed, source = fetch(commit, remote=args.remote)
    except (Refused, OSError) as refused:
        print(f"console: REFUSED: {refused}", file=sys.stderr)
        return 1
    with zipfile.ZipFile(io.BytesIO(packed)) as read:
        count = len(read.namelist())
    digest = hashlib.sha256(packed).hexdigest()
    if not args.check:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        partial = args.out.with_suffix(".zip.partial")
        partial.write_bytes(packed)
        partial.replace(args.out)
    print(f"console: {commit} (source {source}), {count} files, {len(packed)} bytes, sha256 {digest}"
          + (" [checked, not written]" if args.check else f" -> {args.out}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
