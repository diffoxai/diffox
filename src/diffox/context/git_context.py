"""Git-derived context (blame + file history) for a review.

Everything here is best-effort: git is an *optional* enrichment source. Any
failure — no repo root, no `git` binary, a path that is not tracked, an unborn
HEAD, a non-zero exit, unparseable porcelain output — degrades to *skipping that
datum* so the rest of the review still runs. Nothing in this module raises: every
`subprocess` call is wrapped, and the parsing below is total over arbitrary bytes
(bounded digit runs, so `int()` cannot hit its 4300-digit conversion limit).

Trust boundary: git's stdout is NOT a trusted channel. `blame --porcelain` echoes
raw file bytes and `log --format=%s` echoes raw commit subjects, so the *reviewed
content* reaches these parsers. Both are split on `"\\n"` only — never
`str.splitlines()` and never universal-newline decoding — because git terminates
its records with LF alone, while Python additionally breaks on CR, VT, FF, FS, GS,
RS, U+0085, U+2028 and U+2029. Any of those inside a content line would restart a
"line" at column 0, where an attacker-chosen string can match an anchored record
pattern and dictate the sha recorded for its own lines.

Determinism: the resulting `GitContext` feeds a content-hashed ContextPack, so
for a fixed repo state the output must be byte-identical run to run — and across
machines. Files are iterated in sorted order, ranges in ascending start-line
order, and blame lines come back from git in ascending line order. No timestamps,
no uuids. Ambient configuration is neutralised explicitly rather than trusted:
see `_LOG_ARGS` and the environment scrub in `_run_git`.
"""

from __future__ import annotations

import os
import re
import subprocess
from typing import Optional

from diffox.models import ReviewInput, ChangedRange, GitContext

# Porcelain blame header: "<40-hex sha> <orig-line> <final-line> [<num-lines>]".
# Content lines are written as TAB + raw file bytes + LF, so a *correctly split*
# content line always starts with TAB and can never match this anchored pattern.
# That holds only because we split on LF alone (see the module docstring): git
# writes no bare LF inside a content line, but it happily writes CR, FF, VT, ...
# Digit runs are bounded: `int()` raises ValueError above 4300 digits, and this
# parse runs outside `_run_git`'s try, so an unbounded `\d+` let a hostile source
# file abort the entire review rather than degrade one datum.
_BLAME_HDR = re.compile(r"^([0-9a-f]{40}) \d{1,9} (\d{1,9})(?: |$)")

# `log --format=%H %s`: a real record always starts with the full sha + a space
# (git emits the separator even when the subject is empty). Anything else is
# ambient noise — `log.showSignature` gpg/ssh verification text today, whatever
# a future git or config adds tomorrow — and must not be presented as history.
_LOG_LINE = re.compile(r"^[0-9a-f]{40} ")

_GIT_TIMEOUT_SECONDS = 30

# Environment variables that redirect git at a *different* repository, overriding
# the `-C <repo_root>` we pass. An ambient absolute GIT_DIR (common under hooks,
# `git rebase --exec`, and some CI runners) would otherwise make blame and history
# silently describe another repo, at exit code 0.
#
# Deliberately NOT scrubbed: GIT_CONFIG_GLOBAL / GIT_CONFIG_SYSTEM. Neutralising
# a user's real config would break legitimate `safe.directory`, `core.*` and
# credential settings; the config knobs that actually threaten determinism are
# disabled per-invocation instead (`_LOG_ARGS`) and their output filtered
# (`_LOG_LINE`).
_ENV_REDIRECTS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
)

# --no-follow: `log.follow` is a widely recommended dotfile setting and applies
#   precisely when exactly one pathspec is passed, so it would change the *set of
#   commits* returned from machine to machine for one identical ReviewInput.
# --no-show-signature: `log.showSignature` prepends gpg/ssh verification text to
#   stdout with rc=0. GitHub signs every web-UI commit, so this is easy to hit.
# %H, not %h: the abbreviated sha's width depends on the repo's object count and
#   on core.abbrev, so it is stable on one machine but differs across machines.
# This context feeds the finder prompts and is part of the record a governance
# replay must reproduce, so it must carry no environment-dependent value.
_LOG_ARGS = ["log", "--no-follow", "--no-show-signature", "-n", "10", "--format=%H %s"]


def _git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _ENV_REDIRECTS}
    env["GIT_TERMINAL_PROMPT"] = "0"  # never block on a credential prompt
    return env


def _run_git(repo_root: str, args: list[str]) -> Optional[str]:
    """Run a git subcommand in `repo_root`; return stdout or None on any failure.

    argv is a list and `shell=False` (the default): paths coming from the diff
    are never interpolated into a shell string. Callers additionally pass `--`
    before any path so a path cannot be read as an option.

    `--literal-pathspecs` because git pathspecs are wildmatch patterns by default,
    so `[`, `*` and `?` in a path are metacharacters: without it, the history of
    `app/[id]/page.ts` is really the history of whatever `app/[id]/page.ts` globs
    to. It also disables pathspec magic (`:(glob)`, `:/`, `:!`) from a hostile
    diff header.

    Output is captured as bytes and decoded here. Do NOT pass `text=`/`encoding=`:
    that enables universal-newline translation, which rewrites a bare CR inside
    reviewed file content into LF *before* any splitting can see it.
    """
    try:
        proc = subprocess.run(
            ["git", "--literal-pathspecs", "-C", repo_root, *args],
            capture_output=True,
            env=_git_env(),
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        # OSError covers a missing `git` binary / unreadable cwd;
        # SubprocessError covers TimeoutExpired (child is killed by `run`);
        # ValueError covers a NUL byte in a diff-supplied path ("embedded null
        # byte"), which subprocess rejects before exec.
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", "replace")  # never let non-UTF-8 output raise


def _parse_porcelain_blame(out: str) -> list[tuple[str, int]]:
    """Extract (sha, final_line) pairs from `git blame --porcelain` output.

    Field 3 (`final_line`) is the capture, not field 2: `ChangedRange` carries
    new-file coordinates, so the final-file line number is the one that must key
    `blame`. They coincide only when nothing was inserted above the range.
    """
    res: list[tuple[str, int]] = []
    for line in out.split("\n"):  # LF only — see module docstring
        m = _BLAME_HDR.match(line)
        if m:
            res.append((m.group(1), int(m.group(2))))
    return res


def git_context(review_input: ReviewInput, changed: list[ChangedRange]) -> GitContext:
    """Collect blame + recent file history for the changed ranges.

    `prior_pr_comments` stays empty in Phase 0: the engine runs offline with no
    PR-host access.
    """
    repo_root = review_input.repo_root
    if not repo_root:
        return GitContext()

    blame: dict[str, str] = {}
    file_history: dict[str, list[str]] = {}

    by_file: dict[str, list[ChangedRange]] = {}
    for r in changed:
        by_file.setdefault(r.file, []).append(r)

    for file in sorted(by_file):
        log_out = _run_git(repo_root, [*_LOG_ARGS, "--", file])
        if log_out:
            # LF only, then keep just real commit records: a commit subject can
            # contain FF/CR/U+2028, which `str.splitlines()` would turn into a
            # second "history line" that the reviewed commit message wrote itself.
            hist = [ln for ln in log_out.split("\n") if _LOG_LINE.match(ln)]
            if hist:
                file_history[file] = hist

        spans = []
        for r in sorted(by_file[file], key=lambda x: x.start_line):
            start = max(r.start_line, 1)
            spans.append((start, max(r.end_line, start)))
        for sha, final_line in _blame_spans(repo_root, file, spans):
            blame[f"{file}:{final_line}"] = sha

    return GitContext(blame=blame, file_history=file_history, prior_pr_comments=[])


def _blame_spans(repo_root: str, file: str,
                 spans: list[tuple[int, int]]) -> list[tuple[str, int]]:
    """Blame every span of one file in ONE process, falling back to one per span.

    It used to be one `git blame` per changed range, and that was the whole cost of
    this module: measured on a real 32k-commit clone, 110 / 562 / 3,431 ranges took
    21.8s / 71.8s / 343.9s, sequentially, on the review's critical path. `-L` may be
    given more than once and the porcelain records come back in span order, so a
    file's spans are one process and the parsed pairs are the same pairs.

    THE FALLBACK IS THE CONTRACT, not a courtesy. A span past the end of the file
    fails the WHOLE invocation ("file has only N lines"), where the per-span path
    skipped that one span and kept the rest — and the case is reachable, because
    spans carry PR-head line numbers while the clone's working tree is the default
    branch. So a failed combined call re-derives span by span, and the result is the
    old result byte for byte. `tests/context/
    test_git_context_is_derived_once_and_blamed_per_file.py` asserts the equality
    against the per-span derivation rather than against a fixture.
    """
    if not spans:
        return []
    ranges: list[str] = []
    for start, end in spans:
        ranges += ["-L", f"{start},{end}"]
    out = _run_git(repo_root, ["blame", *ranges, "--porcelain", "--", file])
    # One span has nothing to fall back TO: re-running the same call would be the
    # duplicate this function exists to remove.
    if out or len(spans) == 1:
        return _parse_porcelain_blame(out or "")
    pairs: list[tuple[str, int]] = []
    for start, end in spans:
        out = _run_git(repo_root,
                       ["blame", "-L", f"{start},{end}", "--porcelain", "--", file])
        if out:
            pairs += _parse_porcelain_blame(out)
    return pairs
