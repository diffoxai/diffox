"""The repo diary's rules, as pure functions.

Standard library only, on purpose: the tests for these rules run on CI without the
`service` extra. Nothing here reads a database, the network or a setting; the numbers
below are constants, not configuration (spec §4.1, §4.2, §7.3).
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Mapping, Optional, Sequence

BACKFILL_DAYS = 90
BACKFILL_CHUNK = 50
BACKFILL_AT_INSTALL = 10
BACKFILL_CEILING = 2000
PENDING_FOLD_S = 600
BRANCH_TTL_S = 86_400
PATHS_KEPT = 300
TITLE_KEPT = 500
KEPT_AFTER_UNINSTALL_DAYS = 30
VISIBLE_TTL_S = 600
VISIBLE_CACHE_MAX = 512
RATE_LIMIT_FALLBACK_S = 300
#: Pages of 100 merged pull requests one derivation reads: a busy branch merges more than
#: one page of them in 90 days, so a single page would undercount it (spec §4.1; a constant, not a setting).
BRANCH_PAGES = 20
#: The share of an installation's GitHub core budget a backfill leaves for reviews: a chunk that finds less than this
#: left waits for the budget's reset. Reviews use the same installation token, and GitHub does not put them first.
#: A policy and not a measurement; live diary jobs are not held by it.
DIARY_BUDGET_RESERVE = 0.25
#: The model that writes a change's one-sentence summary (spec §5; E3 measured its calls).
SUMMARY_MODEL = "claude-haiku-5-5"
#: Summary calls one repository and one installation may spend (spec §5.4): policy, not measurement.
SUMMARY_CEILING_PER_REPOSITORY = 300
SUMMARY_CEILING_PER_INSTALLATION = 1500
#: Changes one catch-up pass queues: it paces a burst so other installations' diary recording and live reviews' Haiku quota are not
#: queued behind 1,500 jobs; the ceilings still bound the total.
SUMMARY_CATCH_UP_PER_PASS = 200
#: Calls per change: one, plus one retry.
SUMMARY_CALLS = 2
CHANGE_KINDS = ("feat", "fix", "docs", "other", "auto")


@dataclass(frozen=True)
class AssociatedPull:
    number: int
    merged: bool
    base_ref: str
    head_ref: str
    cross_repository: bool = False


@dataclass(frozen=True)
class ChangedFile:
    """One file of a change as GitHub's REST lists it. `patch` is `None` when GitHub sent none (a binary file, a pure
    rename, a diff too large to show): a file with no patch is not a file with an empty one."""

    filename: str
    status: str
    additions: int
    deletions: int
    patch: Optional[str]


# --- which branch (spec §4.1) -------------------------------------------------------


def diary_branch(counts: Mapping[str, int], default_branch: str) -> str:
    """The base with the most merged pull requests; the default branch on none or any tie at the top."""
    top = max(counts.values(), default=0)
    if top <= 0:
        return default_branch
    leaders = [b for b, n in counts.items() if n == top]
    return leaders[0] if len(leaders) == 1 else default_branch


def tracked(branch: Optional[str], *, diary: str, default: str) -> bool:
    return branch is not None and branch in (diary, default)


def is_release(*, base_ref: str, head_ref: str, cross_repository: bool, diary: str) -> bool:
    """The one release predicate: the head is our diary branch and the base is another branch."""
    return head_ref == diary and base_ref != diary and not cross_repository


def pull_request_role(*, base_ref: str, head_ref: str, cross_repository: bool, diary: str, default: str) -> str:
    if is_release(base_ref=base_ref, head_ref=head_ref, cross_repository=cross_repository, diary=diary):
        return "release"
    if base_ref == diary:
        return "change"
    if base_ref == default:  # a hotfix: the default branch is not the diary branch here
        return "change"
    return "ignore"


# --- which commit is a change (spec §4.2) -------------------------------------------


def _is_release_pull(pull: AssociatedPull, diary: str) -> bool:
    return is_release(
        base_ref=pull.base_ref,
        head_ref=pull.head_ref,
        cross_repository=pull.cross_repository,
        diary=diary,
    )


def belongs_to_a_merged_pull(
    pulls: Iterable[AssociatedPull], *, diary: str, default: str, branch: str
) -> bool:
    """True when a merged pull request owns the commit that arrived on `branch`.

    A merged pull request into any branch that is not a release owns it. A merged release
    owns it only on the default branch when that is not the diary branch.
    """
    for pull in pulls:
        if not pull.merged:
            continue
        if not _is_release_pull(pull, diary):
            return True
        if branch == default != diary:
            return True
    return False


def open_pull_into(pulls: Iterable[AssociatedPull], *, diary: str, default: str) -> Optional[int]:
    """The lowest-numbered open, non-release pull request into a tracked branch."""
    numbers = [
        p.number
        for p in pulls
        if not p.merged
        and tracked(p.base_ref, diary=diary, default=default)
        and not _is_release_pull(p, diary)
    ]
    return min(numbers) if numbers else None


# --- who (spec §4.2) ----------------------------------------------------------------


def is_bot(login: Optional[str], name: Optional[str] = None) -> bool:
    return any(v is not None and v.endswith("[bot]") for v in (login, name))


def is_automatic(*, author_login: Optional[str], author_name: Optional[str], files_changed: Optional[int]) -> bool:
    """A bot, or a change of zero files. An unknown count is not zero."""
    return is_bot(author_login, author_name) or (files_changed is not None and files_changed == 0)


# --- areas (spec §7.3) --------------------------------------------------------------

#: Test directories at any depth. `spec`, `specs` and `e2e` count only as the FIRST segment:
#: this repository's own `src/diffox/spec/` is code that happens to be named spec.
_TEST_DIRS = {"tests", "test", "__tests__", "testdata"}
_TEST_DIRS_AT_TOP = {"spec", "specs", "e2e"}
_TEST_NAMES = (
    "test_*.py", "*_test.py", "*_test.go",
    "*.test.js", "*.test.jsx", "*.test.ts", "*.test.tsx",
    "*.spec.js", "*.spec.jsx", "*.spec.ts", "*.spec.tsx",
    "*Test.java", "*Test.kt", "*_spec.rb",
)
_DOC_DIRS = {"docs", "doc", "documentation"}
_DOC_SUFFIXES = (".md", ".mdx", ".rst", ".adoc")
_DOC_NAMES = ("LICENSE*", "CHANGELOG*")
_CONFIG_NAMES = (
    "pyproject.toml", "setup.cfg", "setup.py", "package.json", "tsconfig.json", "Dockerfile",
    "Makefile", "go.mod", "go.sum", "Gemfile", "Cargo.toml", "*.lock", "*-lock.json", "requirements*.txt",
)
_CONFIG_TOP_SUFFIXES = (".toml", ".yaml", ".yml", ".ini", ".cfg", ".json")
_ROOTS = {"src", "app", "apps", "lib", "libs", "packages", "pkg", "internal", "cmd", "services"}


def _matches(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)


def path_class(path: str) -> str:
    """`tests`, `docs`, `config` or `code`; the first that matches wins."""
    parts = path.split("/")
    dirs, base = parts[:-1], parts[-1]
    if (
        any(d in _TEST_DIRS for d in dirs)
        or (dirs and dirs[0] in _TEST_DIRS_AT_TOP)
        or _matches(base, _TEST_NAMES)
    ):
        return "tests"
    if (dirs and dirs[0] in _DOC_DIRS) or base.endswith(_DOC_SUFFIXES) or _matches(base, _DOC_NAMES):
        return "docs"
    if (
        (dirs and dirs[0].startswith("."))
        or _matches(base, _CONFIG_NAMES)
        or (not dirs and base.endswith(_CONFIG_TOP_SUFFIXES))
    ):
        return "config"
    return "code"


def area_of(path: str) -> str:
    kind = path_class(path)
    if kind != "code":
        return kind
    dirs = path.split("/")[:-1]
    if not dirs:
        return "/"
    if dirs[0] == "src" and len(dirs) >= 3:
        return dirs[2]
    if dirs[0] in _ROOTS and len(dirs) >= 2:
        return dirs[1]
    return dirs[0]


def areas_of(paths: Iterable[str]) -> tuple[str, ...]:
    """Distinct areas, the one with most paths first, ties by first appearance."""
    counts: dict[str, int] = {}
    for path in paths:
        area = area_of(path)
        counts[area] = counts.get(area, 0) + 1
    return tuple(sorted(counts, key=lambda a: -counts[a]))  # stable: ties keep insertion order


def kept_paths(paths: Iterable[str]) -> tuple[str, ...]:
    """The first `PATHS_KEPT` distinct paths, in order."""
    out: dict[str, None] = {}
    for path in paths:
        if path not in out:
            out[path] = None
            if len(out) == PATHS_KEPT:
                break
    return tuple(out)


# --- kind without a model call (spec §4.2) ------------------------------------------

_CONVENTIONAL = re.compile(r"^\s*([A-Za-z]+)(\([^)]*\))?!?:\s")
_PREFIX_KIND = {
    "feat": "feat", "feature": "feat",
    "fix": "fix", "bugfix": "fix", "hotfix": "fix", "revert": "fix",
    "docs": "docs", "doc": "docs",
    "chore": "other", "refactor": "other", "perf": "other", "test": "other", "tests": "other",
    "ci": "other", "build": "other", "style": "other", "release": "other", "deps": "other",
}
_FIX_WORDS = {"fix", "fixes", "fixed", "fixing", "bug", "bugs", "bugfix", "hotfix", "revert", "reverts", "reverted"}


def fallback_kind(title: Optional[str], paths: Sequence[str]) -> str:
    if title:
        prefix = _CONVENTIONAL.match(title)
        if prefix and prefix.group(1).lower() in _PREFIX_KIND:
            return _PREFIX_KIND[prefix.group(1).lower()]
        words = title.split()
        if words:
            first = re.sub(r"[^\w]", "", words[0]).casefold()
            if first in _FIX_WORDS or first.startswith("düzelt"):
                return "fix"
    if paths and all(path_class(p) == "docs" for p in paths):
        return "docs"
    return "other"


def change_kind(title: Optional[str], paths: Sequence[str], *, automatic: bool) -> str:
    return "auto" if automatic else fallback_kind(title, paths)


# --- time and text ------------------------------------------------------------------


def utc_offset_minutes(stamp: Optional[str]) -> Optional[int]:
    """The UTC offset of an ISO-8601 stamp in minutes (`Z` is read natively from Python 3.11); None when absent, unparseable or naive."""
    if not stamp:
        return None
    try:
        parsed = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    offset = parsed.utcoffset()
    return None if offset is None else int(offset.total_seconds() // 60)


def subject_of(message: Optional[str]) -> Optional[str]:
    """The first line of a commit message, kept to `TITLE_KEPT` characters; None when empty."""
    if not message:
        return None
    lines = message.strip().splitlines()
    first = lines[0].strip() if lines else ""
    return first[:TITLE_KEPT] or None
