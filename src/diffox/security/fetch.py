"""One repository's default branch at its head, without its files over 1 MB: what the three checks read (D4b).

MEASURED BEFORE IT WAS WRITTEN (`EXPERIMENTS.md`, D4 and D4b): a full shallow clone took 178.6 s at the 95th
percentile over 200 repositories, and nine stopped at a 300 s limit. Without the large files the 95th percentile was
35.4 s, every one of the nine finished, and the 183 repositories whose tip had not moved read exactly the same items,
hits and files as with a full clone.

THE STEPS, each a plain git command and none of them running anything from the repository:
1. `clone --depth 1 --single-branch --no-tags --filter=blob:limit=1m --no-checkout`;
2. the blobs the filter left out (`rev-list --objects --missing=print`) mapped to their paths (`ls-tree -r`);
3. a non-cone sparse checkout that leaves those paths out, EXCEPT lockfiles and manifests, which `deps` reads at any
   size and git fetches on demand;
4. `checkout`. `.git` stays: osv-scanner reads submodule commits from it (its GIT ecosystem).

Symlinks are checked out as plain files and LFS filters are off, so a tree cannot point outside itself or run a filter.
The token travels in `env` (the service's `engine.clone_env`), never in an argument.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import Optional

#: Where every clone of a reviewed repository goes, and the only place `service.engine.clone_env` sends the token's
#: header. Here and not in the engine because this module is the lowest one that clones: the engine, the ask job and
#: this fetch all build their URLs from it, so the header's scope and the clones it covers are one value.
CLONE_ORIGIN = "https://github.com/"
#: The fetch's blob limit, which is `secrets.MAX_FILE`: a file the credential scan would skip is a file not fetched.
BLOB_LIMIT = "1m"
SAFE = ("-c", "core.symlinks=false", "-c", "filter.lfs.required=false", "-c", "filter.lfs.process=",
        "-c", "filter.lfs.smudge=", "-c", "protocol.file.allow=never")
#: Lockfiles and manifests osv-scanner reads, kept at any size (the names its extractors know).
LOCK_NAMES = frozenset({
    "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "deno.lock", "package.json",
    "poetry.lock", "uv.lock", "Pipfile.lock", "pdm.lock", "pylock.toml", "go.mod", "go.sum", "Cargo.lock",
    "Gemfile.lock", "gems.locked", "composer.lock", "pom.xml", "gradle.lockfile", "buildscript-gradle.lockfile",
    "verification-metadata.xml", "packages.lock.json", "packages.config", "pubspec.lock", "mix.lock", "renv.lock",
    "Package.resolved", "conan.lock", "cabal.project.freeze", "stack.yaml.lock", "Podfile.lock", "Manifest.toml",
})
LOCK_PATTERNS = (re.compile(r"^requirements[^/]*\.txt$"), re.compile(r"\.deps\.json$"))


class FetchFailed(RuntimeError):
    """The repository could not be fetched: `word` is `clone` (git failed or timed out) or `empty` (no commit)."""

    def __init__(self, word: str) -> None:
        self.word = word
        super().__init__(word)


@dataclass(frozen=True)
class Fetched:
    """The working tree at `root`, its commit and branch, the large files left out of it (their paths, as `ls-tree`
    names them), and how many large lockfiles were fetched anyway.

    THE PATHS, AND NOT ONLY THEIR COUNT: a file left out is absent from the tree without being absent from the branch, and
    the console's code scan must not read one as deleted (`look.scan.relocate`)."""

    root: str
    commit: str
    branch: str
    left_out_paths: tuple
    large_lockfiles: int

    @property
    def left_out(self) -> int:
        """How many large files were left out."""
        return len(self.left_out_paths)


def is_lockfile(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name in LOCK_NAMES or any(p.search(name) for p in LOCK_PATTERNS)


def pattern(path: str) -> str:
    """`path` as an anchored gitignore pattern that matches it and nothing else."""
    escaped = re.sub(r"([\\*?\[\]!#])", r"\\\1", path)
    if escaped.endswith(" "):
        escaped = escaped[:-1] + "\\ "
    return "/" + escaped


def _git(args: list, *, cwd: Optional[str], env: dict, timeout: int, stdin: Optional[str] = None,
         safe: tuple = SAFE) -> str:
    done = subprocess.run(["git", *safe, *args], cwd=cwd, env=env, input=stdin, capture_output=True, text=True,
                          timeout=timeout)
    if done.returncode != 0:
        raise subprocess.CalledProcessError(done.returncode, args[:2])
    return done.stdout


def fetch(repo: str, into: str, *, env: dict, timeout: int = 300, url: Optional[str] = None,
          safe: tuple = SAFE) -> Fetched:
    """`repo` (`owner/name`) into the new directory `into`; the caller removes it. `FetchFailed` when it cannot.

    `url` and `safe` exist for the tests, which fetch from a local bare repository: `SAFE` refuses the `file` protocol.
    """
    env = {**env, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"}
    try:
        _git(["clone", "-q", "--depth", "1", "--single-branch", "--no-tags", f"--filter=blob:limit={BLOB_LIMIT}",
              "--no-checkout", url or f"{CLONE_ORIGIN}{repo}.git", into], cwd=None, env=env, timeout=timeout, safe=safe)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        raise FetchFailed("clone") from None
    try:
        commit = _git(["rev-parse", "--verify", "HEAD^{commit}"], cwd=into, env=env, timeout=60, safe=safe).strip()
        branch = _git(["symbolic-ref", "--short", "HEAD"], cwd=into, env=env, timeout=60, safe=safe).strip()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        raise FetchFailed("empty") from None
    try:
        missing = {line[1:] for line in _git(["rev-list", "--objects", "--missing=print", "HEAD"], cwd=into, env=env,
                                             timeout=timeout, safe=safe).splitlines() if line.startswith("?")}
        large, large_locks = [], 0
        for entry in _git(["ls-tree", "-r", "-z", "HEAD"], cwd=into, env=env, timeout=timeout, safe=safe).split("\0"):
            if not entry:
                continue
            meta, path = entry.split("\t", 1)
            _mode, kind, oid = meta.split()
            if kind == "blob" and oid in missing:
                if is_lockfile(path):
                    large_locks += 1
                else:
                    large.append(path)
        _git(["sparse-checkout", "set", "--no-cone", "--stdin"], cwd=into, env=env, timeout=timeout,
             stdin="\n".join(["/*", *("!" + pattern(p) for p in large)]) + "\n", safe=safe)
        _git(["checkout", "-q"], cwd=into, env=env, timeout=timeout, safe=safe)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        raise FetchFailed("clone") from None
    return Fetched(root=into, commit=commit, branch=branch, left_out_paths=tuple(large), large_lockfiles=large_locks)
