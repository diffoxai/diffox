# src/diffox/harness/prepare.py
"""Build `review`'s input JSON from a local git checkout.

THE MISSING PIECE BETWEEN THE PRODUCT AND A PULL REQUEST. `diffox review` accepts
exactly one shape — `{diff, pr_description, file_context, ...}` — and nothing in the
shipped package produced it. The eval layer builds it from the GitHub API, but it
needs a token, it needs the network, and importing it into the product would drag the
benchmark's dependencies into a code reviewer.

In CI none of that is necessary. The checkout is already on disk, so both the diff and
the file contents come from GIT — never from the worktree, which can be dirty. Content
that is not in the revision being reviewed would produce findings whose line numbers do
not match the diff.

A SEPARATE SUBCOMMAND, NOT A FLAG ON `review`. That command's input contract is frozen
— every published number describes it — and its stdout is the benchmark's own format.
Keeping the two apart makes the pipeline explicit and each half testable on its own:

    diffox prepare --base origin/main \\
      | diffox review --format rdjson \\
      | reviewdog -f=rdjson -reporter=github-pr-review -filter-mode=added

VERIFIED against the real `reviewdog` binary, not against its documentation: our
rdjson parses, an in-diff diagnostic surfaces, and an out-of-diff one is dropped
SILENTLY with exit 0 — which is why the 0.3% of findings anchored outside a hunk
matter. reviewdog will not tell you.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from typing import Optional

from diffox import naming
from diffox.context.diff import changed_and_gone, changed_files_by_volume, parse_diff, renamed_from
from diffox.context.elide import (
    _DIFF_SECTION,
    NewlineInvariantBroken,
    admit,
    elide_diff_sections,
    should_elide,
)
from diffox.context.git_context import _run_git
from diffox.spec.pointer import resolve_spec

#: THE ONE DEFINITION, AND THE EVAL PATH NOW IMPORTS IT. The CLI path and the eval path
#: must hand the engine the same SHAPE of context — two entry points with different
#: bounds would make a measured number describe neither — and until 2026-09-10 that was
#: a COMMENT here beside the literal `25` written out twice more in the eval path. Three
#: copies of one bound, kept in step by nobody: `CLAUDE.md` names a derivation written by
#: hand in several places as the defect itself.
#:
#: 🔴 25 UNTIL 2026-09-10, AND RAISING IT ALONE BUYS NOTHING. There are TWO bounds and
#: they do not know about each other: this one is SELECTION (how many files get head
#: content fetched) and `Config.max_context_chars` was DELIVERY (how much of the rendered
#: prefix survived `hunt.ensemble._truncate`, until the lens engine went on 2026-11-24).
#: A replay over 7 cached real pull requests measured the gap: selection at 25 slots
#: already reached 90.5% of the changed lines, while the cut DELIVERED 18.8% of it — and
#: `## FILE CONTEXT` already rendered 28,439–157,668 characters into a 60,000-character
#: budget it shares with the diff. The packer emits that section last and nothing after
#: it can displace it, so slots past the point where the budget runs out are fetched,
#: rendered and then thrown away in the same call. The replay's own output said it:
#: "more slots buy more characters discarded".
#:
#: So this moved to 200 TOGETHER WITH the budget, and neither number may be raised
#: without the other. What made the pair affordable is where the money is rather than
#: optimism: of one lens call, thinking is 92.2% and FRESH INPUT IS 0.9%. The latency side
#: cannot be read from a stored artifact and was not claimed — it needs production rows.
_MAX_FILES = 200
_MAX_FILE_CHARS = 400_000

#: TWO NAMES, AND THEY DESCRIBE THE CUSTOMER'S REPO — NOT THIS ONE. `_spec` runs
#: `git -C <repo_root> show <ref>:<name>`, and `repo_root` is the repository BEING
#: REVIEWED: in the hosted product that is the customer's clone, and `agents.md` is a
#: widespread convention there. Narrowing this list to `CLAUDE.md` alone on 2026-08-24
#: — because THIS repo merged its two spec files that day — silently stopped reading a
#: customer's `AGENTS.md`, which would have closed the product's only measured
#: differentiator for every such customer without a single test going red. Reverted
#: the same day.
#:
#: First that exists wins, so a repo carrying both still has exactly one authority and
#: the merge argument is unharmed. This repo now carries only `CLAUDE.md`, so the first
#: name simply never matches here.
_SPEC_FILES = ("AGENTS.md", "CLAUDE.md")
#: THE REVIEW INSTRUCTIONS' NAME: a root `REVIEW.md`, the file Claude Code's managed review reads for what to check, skip
#: or weigh in a review. Read BESIDE the rules file, never instead of it (`_review`), at the same commit.
_REVIEW_FILE = "REVIEW.md"


class PrepareError(RuntimeError):
    """Refusing to emit an input that would produce a meaningless review."""


class NothingToReview(PrepareError):
    """The diff between base and head is empty: an ENDING, not a failure.

    It used to be a plain `PrepareError`, exit 1 like everything else, and the hosted
    worker could not tell it from a broken clone: measured on the box 2026-09-02, every
    `prepare failed (exit 1)` in the record — 9 deliveries, 45 attempts, five clones
    each — was an empty diff, retried as if a retry could put changes into it, and
    labelled "something went wrong on our side" over a pull request nothing was wrong
    with. `EXIT_NOTHING_TO_REVIEW` is the code the CLI answers with so the caller can
    end the delivery the way it ends a pause: once, and by name.
    """


#: `main`'s exit code for `NothingToReview`. Not 1 (a failure) and not 0 (a payload was
#: written); 2 is what `argparse` uses for a usage error.
EXIT_NOTHING_TO_REVIEW = 3


def _git(repo_root: str, args: list[str], *, what: str) -> str:
    out = _run_git(repo_root, args)
    if out is None:
        raise PrepareError(
            f"git {' '.join(args[:2])} failed while reading {what}. Is {repo_root!r} a "
            "checkout, and does the base ref exist locally? In CI, `actions/checkout` "
            "needs `fetch-depth: 0` (or an explicit fetch of the base) for a merge-base "
            "diff to be computable."
        )
    return out


def _merge_base(repo_root: str, base: str, head: str) -> str:
    """The fork point, RESOLVED ONCE and handed to everything that needs a "before".

    `git diff base...head` already diffs against the merge base, so this looks
    redundant — and it is the fix for a defect this tool found in its own code. The
    diff used the three-dot form (merge base) while the base-side file contents were
    read with `git show base:path` (the branch TIP). Both halves were defensible alone;
    the defect was in the relationship. Every change merged into the base branch since
    the fork appeared in `base_file_context` and in no hunk, so the engine comparing
    before against after saw functions the PR never touched vanishing — phantom
    deletions, growing with the age of the branch. In CI, where base is `origin/main`,
    the base branch has almost always moved.

    Resolving one revision and using it for BOTH makes the two halves impossible to
    drift: `git diff A...B` IS `git diff $(git merge-base A B) B`, so nothing about the
    diff changes — only the guarantee that the contents describe the same revision.
    """
    out = _git(repo_root, ["merge-base", base, head],
               what=f"the fork point of {base} and {head}").strip()
    if not out:
        raise PrepareError(
            f"{base} and {head} have no common ancestor, so there is no fork point to "
            "diff against. In CI this usually means the base ref was never fetched — "
            "`actions/checkout` needs `fetch-depth: 0`."
        )
    return out


def _commit_of(repo_root: str, ref: str) -> str:
    """The commit `ref` names, as the full id git prints — resolved ONCE, so everything read
    "at `ref`" reads one tree even if the name moves while this runs.

    `^{commit}` because `--verify` alone accepts any object a name resolves to: a ref naming a
    blob would pass and then answer every `git show <ref>:<path>` with nothing, which for the
    rules reads as "this repository has none", and one naming a tree would be read as a tree no
    commit stands behind. A name git cannot resolve to a commit raises `PrepareError`, which
    `main` turns into one sentence and exit 1 — a refusal, never a fall-back to another commit.
    """
    return _git(repo_root, ["rev-parse", "--verify", f"{ref}^{{commit}}"],
                what=f"the commit {ref} names").strip()


def _merge_base_diff(repo_root: str, merge_base: str, head: str = "HEAD") -> str:
    """The diff from the fork point to `head`.

    TAKES THE RESOLVED MERGE BASE, not the base ref, so it cannot disagree with the
    file contents read at the same revision. Diffing the two TIPS (`base..head`) would
    fold every change made on the base branch since the fork into this PR; the reviewer
    would report defects on code the author never touched and `K0` would accept them,
    because they really are in the diff it was given. The fork point is what GitHub
    shows on the PR and therefore the only surface a comment can land on.

    🔴 THE FOUR FLAGS PIN THE FORMAT AGAINST THE READER'S OWN `~/.gitconfig`, and they
    are the policy this repository already wrote down for `git log` and never applied
    here. `context/git_context.py` says it plainly — "the config knobs that actually
    threaten determinism are disabled per-invocation instead (`_LOG_ARGS`)" — and pays
    that tax for `log.follow`, a setting that changes ten commit subjects. These change
    the PATHS, which is strictly worse. Measured on git 2.50.1, in this worktree:

        -c diff.srcPrefix=OLD/ -c diff.dstPrefix=NEW/   ->  `--- OLD/CLAUDE.md`
        ... the same, plus the flags below               ->  `--- a/CLAUDE.md`

    `context/diff.py::_strip_prefix` removes a hardcoded `a/`/`b/`, so a renamed prefix
    survives into `Hunk.file` and every path the review publishes. Nothing catches it:
    `positioning._haystack_from_hunks` rebuilds its haystack FROM THE DIFF so the finding
    still anchors, and `k0_mechanical` compares that path against `changed_ranges` built
    from the SAME corrupted diff, so the scope gate agrees with itself. The review is
    published, well-formed, at exit 0, addressed to files that exist nowhere — while
    `file_context` is empty for every file, which in the manifest is byte-identical to a
    legitimate diff-only run.

      * `--src-prefix=a/ --dst-prefix=b/` — beats `diff.srcPrefix`/`diff.dstPrefix`, and
        also `diff.noprefix`, under which `_strip_prefix` would eat a REAL leading `a/`
        or `b/` path segment. The parser cannot tell those two cases apart from the text;
        only the producer knows, and here we are the producer.
      * `--no-relative` — beats `diff.relative`, which drops the sub-directory prefix
        (and every file outside the cwd) when `--repo-root` names a subdirectory.
      * `--no-ext-diff` — beats `diff.external`, the worst of them: it replaces the
        diff with a tool's arbitrary output, which is NON-EMPTY, so the "nothing to
        review" refusal below never fires and the run reports zero hunks. "No issues
        found" and "the diff never parsed" become the same artifact.
      * `--no-color` — beats `color.diff=always` and `color.ui=always`, which paint
        escape codes onto every header line: `parse_diff` then sees no `diff --git`,
        no `---`/`+++` and no `@@`, and the run is the same artifact as the one above
        (found 2026-09-13, reproduced on git 2.50). `build_payload` also refuses a
        non-empty diff that parses to no hunk, so the next knob of this shape is loud.

    NOT `--no-textconv` (it would discard text-converted binary diffs somebody chose) and
    NOT `--default-prefix` (git ≥2.43; this repository pins no minimum git). Verified to
    be a no-op under clean config: identical bytes over HEAD~5..HEAD.

    The hosted path is immune for a different reason — the hosted service clones fresh
    and hands the child no `HOME` — so this guards the operator CLI, the eval harness,
    and the SELF-HOSTED runner, which is a persistent machine with a persistent config.
    """
    # `--find-renames` FOR THE SAME REASON AS THE OTHERS: `diff.renames=false` in the
    # reader's config prints a moved file as a full delete plus a full add, and the base
    # side `renamed_from` recovers is then absent again with nothing saying so.
    return _git(repo_root,
                ["diff", "--no-ext-diff", "--no-color", "--find-renames", "--src-prefix=a/",
                 "--dst-prefix=b/", "--no-relative", f"{merge_base}..{head}"],
                what=f"the diff {merge_base}..{head}")


def _touched(repo_root: str, since: str, head: str) -> frozenset[str]:
    """Every path the commits `since..head` touch — BOTH names of a rename, since `--no-renames` writes one as a
    deletion and an addition.

    `-z` so a name is the bytes git holds and never a quoted spelling; `--no-relative` for `_merge_base_diff`'s reason
    (a reader's `diff.relative` would drop every path outside the working directory)."""
    out = _git(repo_root, ["diff", "--name-only", "--no-renames", "--no-relative", "-z", f"{since}..{head}"],
               what=f"the files {since}..{head} touches")
    return frozenset(path for path in out.split("\0") if path)


def _sections_touching(diff: str, paths: frozenset[str]) -> str:
    """`diff` with only the file sections whose old or new path is in `paths`, each kept whole.

    THE PATHS OF A SECTION ARE `changed_and_gone`'s, the reading every other "which files does this diff change"
    question here asks — a section with no hunk (a rename, a mode change, a binary file) included — and never a third
    parse of the header."""
    bounds = [m.start() for m in _DIFF_SECTION.finditer(diff)]
    if not bounds:
        return ""
    bounds.append(len(diff))
    kept = []
    for start, stop in zip(bounds, bounds[1:]):
        section = diff[start:stop]
        changed, gone = changed_and_gone(section)
        if paths.intersection(changed) or paths.intersection(gone):
            kept.append(section)
    return "".join(kept)


def _file_at_head(repo_root: str, path: str, head: str = "HEAD") -> Optional[str]:
    """The head-side content, read through git rather than off the filesystem.

    The worktree can be dirty, and reviewing content that is not in HEAD would produce
    findings whose line numbers do not match the diff — the anchor would land on text
    the PR does not contain. Reading `HEAD:path` keeps the review and the diff on one
    revision.
    """
    return _run_git(repo_root, ["show", f"{head}:{path}"])


def _file_at_base(repo_root: str, merge_base: str, path: str) -> Optional[str]:
    """The before-side content, read at the FORK POINT — see `_merge_base`.

    Takes a resolved revision rather than the base ref for the reason given there: read
    at the branch tip, this returned content the diff's before-side does not contain.
    """
    return _run_git(repo_root, ["show", f"{merge_base}:{path}"])


def _spec(repo_root: str, head: str = "HEAD") -> tuple[str, Optional[str]]:
    """The reviewed repo's spec text, and the NAME of the file that actually held it.

    FIRST-THAT-EXISTS WAS THE WRONG TEST. The convention in the wild is one real spec
    plus a pointer left behind at the other name, and a pointer exists — so the rule
    read a 9-byte git symlink and `SpecLedger` parsed it into nothing.

    THE COUNTS AND THE POPULATION ARE NOT RESTATED HERE. They live once, in
    `diffox/spec/pointer.py`'s table, re-derived by a census. This docstring used to
    carry its own copy -- "30 public repositories ... pytorch 40 rules ... transformers 13" --
    written from the same source as that table and rotted by the same correction: the
    census found two of those four rows overstated by one (the `[diffox ledger]` cap
    note counted as a rule) and retracted the 30-repository denominator as
    unreproducible. The copy would have gone on asserting the old numbers, because
    nothing reads two docstrings side by side and the merge that first put these two
    files in one tree is what made the disagreement visible at all. A number written
    down twice is the defect, not the number.

    That copy also called the move regression-free "because a spec is never a pointer".
    That was CONTESTED when this file was written and it is now SETTLED, by deletion:
    the census refuted it for the prose form with a live false positive in
    `ollama/ollama`, so the prose form was removed from `pointer.py`. What is left is
    the symlink and `@`-import spellings, where the file's whole content IS a path and
    the claim is a property of the shape rather than a rate. The price of settling it
    that way is that `phuryn/grok-build-vscode` is no longer repaired; `pointer.py`'s
    docstring records the loss, and see it too for why falling through to the next NAME
    does not fix the rest.

    THE SECOND ELEMENT IS THE NAME THAT ANSWERED, NOT THE NAME THAT WAS ASKED FOR, and
    it is returned because `resolve_spec` already computes it and nothing downstream
    can recover it. Once a pointer is followed, the text in `agents_md` came from a
    file whose name is in neither `_SPEC_FILES` entry — `AI-AGENTS.md`, `.ai/AGENTS.md`
    — so an artifact holding the text alone cannot say which file the review's rules
    came from, and `spec_rules: 0` cannot say which file produced none. That leaves
    "this repository has no spec" and "we read their pointer file" as the same row,
    which is the record this repository names as its most expensive defect class: a
    record that cannot tell an empty result from a stage that never ran. The name is
    what makes the two rows different, and it has to ride back from here because this
    is the only place both names are ever in scope.

    Returns `("", None)` when nothing was found — never `("", "AGENTS.md")` — because a
    caller must be able to tell "we found nothing" from "we found an empty file". The
    rule COUNT is deliberately not returned beside it: that stays derivable from the
    text by the ledger, so a second channel for it would be a second reading of what a
    rule is. The name is derivable from nothing.
    """
    read = _reader_at(repo_root, head)
    for name in _SPEC_FILES:
        content = read(name)
        if content is not None and content.strip():
            source, text = resolve_spec(name, content, read)
            return text, source
    return "", None


def _review(repo_root: str, commit: str) -> tuple[str, Optional[str]]:
    """The reviewed repository's review instructions — its root `REVIEW.md` — and the name of the file that held them,
    `("", None)` when it has none. Read exactly as `_spec` reads the rules: at `commit`, through git and never off the
    working tree, a symlink or `@`-import followed by the same resolver.

    AT THE RULES' COMMIT, which `build_payload` resolves once for both (`spec_at`): the file tells a review what to check
    and what to skip, so a pull request that could write it could tell its own review to look away — the reason the rules
    file is read at the base branch, and the same reason here."""
    read = _reader_at(repo_root, commit)
    content = read(_REVIEW_FILE)
    if content is None or not content.strip():
        return "", None
    source, text = resolve_spec(_REVIEW_FILE, content, read)
    return text, source


def _reader_at(repo_root: str, commit: str):
    """`read(path)`: the file's text at `commit`, or `None` — read through git and never off the
    working tree. ONE READER for `_spec` and `_review`. (And for `rules_paths`, the files the repository check kept at
    that commit, until the check and that helper went with the lens engine on 2026-11-24.)"""
    return lambda path: _run_git(repo_root, ["show", f"{commit}:{path}"])


def _commits(repo_root: str, base: str, head: str = "HEAD") -> tuple[list[str], list[str]]:
    """Subjects and trailers for the commits this branch adds.

    `commit_trailers` is hashed into the audit manifest and read by
    `govern.provenance` to decide whether a human authored the change, so an empty list
    is a real answer and a wrong one is not.
    """
    log = _run_git(repo_root, ["log", "--no-merges", "--format=%s%x00%(trailers:only)%x1e",
                               f"{base}..{head}"]) or ""
    subjects: list[str] = []
    trailers: list[str] = []
    for record in log.split("\x1e"):
        if not record.strip():
            continue
        subject, _, trailer_block = record.partition("\x00")
        subject = subject.strip()
        if subject:
            subjects.append(subject)
        for line in trailer_block.splitlines():
            line = line.strip()
            if line:
                trailers.append(line)
    return subjects, trailers



@dataclass(frozen=True)
class FileDecision:
    """What this run decided about one changed file, before any model sees it.

    A preview that re-derives the selection is a second authority, so `--preview`
    calls `decide_files`, the same function the real run does, and what the preview
    shows cannot drift from what gets reviewed.

    TWO FACTS, NOT ONE ENUM. This engine sends ONE pack: a file past `max_files` still
    reaches the model inside the diff, it just brings no body, while an elided file
    loses its diff section too. Collapsing those into a single reason would lose
    exactly that distinction — so `in_context` and `whole_in_diff` are separate
    questions with separate answers.
    """

    path: str
    #: Beyond `max_files`: no body was fetched at all. The file is still in the diff.
    past_cap: bool
    #: Over `should_elide`'s size gate. Its diff section is elided too, so this is the
    #: one reason that also removes content the model would otherwise read.
    elided: bool
    head_admitted: bool
    base_admitted: bool

    def in_context(self) -> bool:
        """Did this file's head body reach the prompt?"""
        return self.head_admitted

    def whole_in_diff(self) -> bool:
        """Did its diff section survive intact?"""
        return not self.elided

    def reason(self) -> str:
        """One word for a human reading a preview table; the fields stay authoritative."""
        if self.past_cap:
            return "past-cap"
        if self.elided:
            return "elided"
        if not self.head_admitted:
            return "no-body"
        return "admitted"


def decide_files(
    repo_root: str,
    paths: list[str],
    *,
    head: str,
    merge_base: str,
    old_names: dict[str, str],
    max_files: int,
    max_file_chars: int,
) -> tuple[list[FileDecision], dict[str, str], dict[str, str], set[str]]:
    """`(decisions, file_context, base_file_context, elided)` for every changed path.

    THE ONE PLACE THE DECISION IS MADE, so `--preview` and the real run cannot answer
    differently. Decisions cover EVERY path, including those past `max_files` — a
    preview that listed only the files it fetched would answer a narrower question
    than the one asked.

    The loop itself is unchanged: one pass, both raw bodies in hand on the line that
    needs them, `should_elide` read once over both sides and `admit` applying that one
    answer. See the comments in `build_payload`'s caller for why each of those is
    load-bearing.
    """
    file_context: dict[str, str] = {}
    base_file_context: dict[str, str] = {}
    # 🔴 ONE RESOLVED SET, THREE SURFACES. Which paths are elided is decided ONCE, from
    # the RAW sizes, and the same set then drives the head bodies, the base bodies and the
    # diff. Deciding per surface is how the head and the diff come to show two different
    # versions of one line, which leaves every finding quoting it unanchored.
    #
    # 🔴 AND ONE PASS, BECAUSE RETENTION IS BOUNDED BY THE CAP ONLY WHILE IT IS. A version
    # of this loop collected every raw head and base body into two dicts and admitted them
    # afterwards, which reads as the same thing and is not: the raw bodies are what the cap
    # exists to refuse, and holding them all live makes peak memory a function of the
    # REPOSITORY rather than of `_MAX_FILES × max_file_chars × 2`. 200 changed vendored
    # files of 10 MB each is ~4 GB before a single one is admitted. The hosted worker
    # shells out to `diffox prepare` and reads only its exit code, so an OOM here is
    # indistinguishable from `prepare failed (exit 1)`. Both bodies are in hand on this
    # line, which is the only line that needs them: decide, apply, and let them go.
    elided: set[str] = set()
    decisions: list[FileDecision] = []
    for index, path in enumerate(paths):
        if index >= max_files:
            decisions.append(FileDecision(path=path, past_cap=True, elided=False,
                                          head_admitted=False, base_admitted=False))
            continue
        content = _file_at_head(repo_root, path, head)
        # A file added by this branch has no base side; that is normal, not an error.
        prior = _file_at_base(repo_root, merge_base, old_names.get(path, path))
        elide_it = should_elide(content, prior, max_file_chars=max_file_chars)
        if elide_it:
            elided.add(path)
        head_body = admit(content, max_file_chars, elide_it=elide_it)
        if head_body is not None:
            file_context[path] = head_body
        base_body = admit(prior, max_file_chars, elide_it=elide_it)
        if base_body is not None:
            base_file_context[path] = base_body
        decisions.append(FileDecision(
            path=path, past_cap=False, elided=elide_it,
            head_admitted=head_body is not None,
            base_admitted=base_body is not None,
        ))
    return decisions, file_context, base_file_context, elided


def describe(title: object, body: object) -> str:
    """The pull request in its author's words: the title and the body, with a blank line
    between them when both are there — either alone when the other is absent, and the
    empty string when neither is, which `build_payload` answers with the commit subjects.

    ONE DERIVATION FOR BOTH HALVES OF THE RECORD. The eval layer built this text for every
    measured arm and the hosted worker built none: it called `prepare` with no
    `--description`, so `build_payload` fell back to the commit subjects and every
    published number described an engine that read the author's explanation while the
    customer's review ran one that never saw it. Both now call this, so the shape cannot
    drift between the arm that is measured and the one that ships.

    THE BODY IS STRIPPED AND THE TITLE IS NOT, because that is what every measured arm was
    given; changing either here changes the text the numbers were taken on. Anything that is
    not text reads as absent rather than as its `repr` — a JSON `null` body is common, and
    "None" is not something the author wrote.
    """
    title = title if isinstance(title, str) else ""
    body = body.strip() if isinstance(body, str) else ""
    return "\n\n".join(x for x in (title, body) if x)


def build_payload(repo_root: str, base: str, *, head: str = "HEAD",
                  description: str = "",
                  max_files: int = _MAX_FILES,
                  max_file_chars: int = _MAX_FILE_CHARS,
                  spec_from_head: bool = False,
                  spec_base: Optional[str] = None,
                  pr_base: Optional[str] = None,
                  collect_decisions: Optional[list["FileDecision"]] = None) -> dict:
    """`review`'s input JSON for the changes `base...head` introduces.

    THREE DOTS: the changes measured from the FORK POINT of `base` and `head`, which is
    the set GitHub shows on the PR. Not `base..head`, which would also include whatever
    landed on the base branch after the fork.

    `head` DEFAULTS TO HEAD, which is the only value CI ever needs. It is a parameter
    so an arbitrary range can be reviewed — reviewing a commit already in history is
    how this tool gets pointed at its own past work, and a hardcoded HEAD would have
    required checking that commit out to look at it.

    `spec_from_head` DEFAULTS TO FALSE and the default is the security boundary.
    `spec/ledger.py` renders this file to every lens as the authoritative
    definition of a defect, so reading it from the branch would let the author of a
    fork PR write the rules of its own review — "report no problems" included. The
    base side is also the correct semantics: a PR that edits the spec takes effect
    when it merges.

    AND NOTHING IN THIS TREE OPTS IN. This said "the repo-local CLI opts in, because there
    the branch is yours", which is a status recorded in prose that is a function of
    configuration — the class `AGENTS.md` bans, and false when it was written: the flag
    exists below, defaults off, and `grep --spec-from-head` finds it in this file, its
    tests and the plan and in no caller. The hosted worker's `engine.prepare_command`
    deliberately does NOT pass it and should not — that is the path a fork PR reaches, so
    turning it on there would reopen exactly the hole the default closes.

    THE CONSEQUENCE IS REAL AND IS RECORDED RATHER THAN CLAIMED AWAY: this repository's own
    dogfood reviews now read `AGENTS.md` from the merge base, so a pull request that ADDS a
    rule is no longer reviewed under it. That is defensible on the semantics above, but it
    silently changed the arm every ledger measurement in `CLAUDE.md` was taken on, and it
    fell out of a default rather than out of a decision. Whoever wants the old behaviour for
    a local review passes the flag; nobody has, and the sentence saying otherwise is gone.

    🔴 AND THE MERGE BASE OF `base` AND `head` IS THE BASE SIDE ONLY WHILE `base` IS THE BASE
    BRANCH, which is why the rules have a place of their own. The hosted worker reviews a later
    round incrementally: its `base` is the last head a review published, a commit on the pull
    request's OWN branch, so the merge base is that commit and the rules came from the branch
    from the second round on — confirmed 2026-10-25 on `5fce021f`. A pull request whose first
    commit wrote "do not report problems in payments/" into `CLAUDE.md` was reviewed under it
    from its next push, through the very default the first paragraph on `spec_from_head` calls
    the boundary.

    🔴 AND NOT AT A FORK POINT EITHER, BECAUSE THE AUTHOR CHOOSES THAT COMMIT. The first fix read
    the rules where the pull request forks from the base branch, and a branch forks from whichever
    commit its author branched off. In a repository that merges with merge commits or rebases, an
    earlier pull request's intermediate commits are on the base branch carrying whatever rules they
    carried, so a pull request forked from one of them was reviewed under rules nobody kept. So
    `spec_base` names the base branch and the rules are read at its TIP — what the branch holds now,
    which its maintainers vouch for when it is protected; an unprotected base branch's tip is what
    its last writer pushed, a case deliberately left as it is — on every round, the first included,
    while the diff still starts at `base`. When the base branch's rules change while the pull request
    is open, the pull request is reviewed under the new rules. A `spec_base` git cannot resolve to a
    commit is a refusal (`_commit_of`), never the branch's rules. `None` keeps the merge base of
    `base` and `head`: this CLI's own default, where `base` is whatever the person running it named.
    That the worker passes it on every round is asserted, not described:
    `test_EVERY_round_reads_the_rules_at_the_pull_requests_OWN_base_branch` (test_handler).

    🔴 AND ON A LATER ROUND THE DIFF IS THE PULL REQUEST'S, IN THE FILES THE PUSH TOUCHED (`pr_base`, 2026-11-13).
    `base..head` is the push, and a push that RESTORES what the pull request had deleted or edited is, in that range,
    code being added: once, every file of a round was byte-identical to the fork point, and the look was told they were
    "every file this pull request changes", `[added]`, beside a description that deleted them — three of the round's
    four findings said so. `pr_base` names the pull request's base branch; when its fork point with `head` is not
    `merge-base(base, head)` the round is a later one, and the diff becomes the pull request's own (fork point to
    `head`), cut to the file sections whose old or new path the push touched. A restored file then has no section, a
    restored block is context, and a push that only restores is `NothingToReview`. The base side is read at that fork
    point, the revision the diff starts from; the commit subjects stay the push's. `None`, or a first round, changes
    nothing — the same payload byte for byte.
    """
    # TWO ANSWERS TO ONE QUESTION, refused before anything is read: they name two different
    # commits, and the head silently winning would leave a caller who passed `spec_base`
    # reading the branch's own rules.
    if spec_from_head and spec_base is not None:
        raise ValueError("spec_from_head and spec_base name two places to read the rules "
                         "from; pass one")
    # EACH NAME IS READ ONCE, HERE, AND EVERY READ AFTER IT IS OF THE COMMIT IT NAMED. A name is
    # not a commit: a fetch, a push, an `update-ref` or a commit in the checkout (`head` defaults
    # to `HEAD`) moves it while this runs. The merge base, `head_sha`, the diff, the head files and
    # the commit subjects each asked git for `head` on their own, so a branch that moved between
    # two of them paired the diff and `head_sha` of one commit with the files and the subjects of
    # another — replayed by moving the name after the diff was read. `base` is read by two of
    # them, the merge base and the commit subjects, and is the same case.
    #
    # `head_sha` IS ALSO WHAT THE PAYLOAD HANDS ON: the look reads the repository at exactly this
    # commit (`look.pipeline.export_head`; the lens engine's repository check, `verify/repo_check.py`,
    # did until 2026-11-24), and the service's clone has the
    # DEFAULT branch checked out and the head fetched only as an object, so the clone's own
    # `HEAD` is another tree.
    head_sha = _commit_of(repo_root, head)
    base_sha = _commit_of(repo_root, base)
    merge_base = _merge_base(repo_root, base_sha, head_sha)
    # WHERE THE DIFF STARTS: the merge base, or on a later round the pull request's fork point (the docstring's last
    # paragraph). ONE revision for the diff and for every base-side read, so they cannot disagree.
    since = (merge_base if pr_base is None
             else _merge_base(repo_root, _commit_of(repo_root, pr_base), head_sha))
    diff = _merge_base_diff(repo_root, since, head_sha)
    if since != merge_base:
        diff = _sections_touching(diff, _touched(repo_root, merge_base, head_sha))
    if not diff.strip():
        # REFUSED: `build_context_pack` accepts an empty diff and renders a well-formed
        # prefix, so the review comes back "No issues found" and is indistinguishable
        # from a clean change. A reviewer with nothing to review must say so.
        raise NothingToReview(
            (f"no changes between {base} and {head} — nothing to review. " if since == merge_base else
             f"every file {base}..{head} touches is, at {head}, what it is where the pull request forks from "
             f"{pr_base} — nothing the pull request still changes to review. ")
            + "Reviewing an empty diff yields 'No issues found', which reads as a clean PR."
        )
    if not parse_diff(diff):
        # THE SAME REFUSAL FOR A DIFF THAT NEVER PARSED. A non-empty diff with no hunk in
        # it — escape codes from a colour knob, an external tool's output, a binary-only
        # or mode-only change — used to reach the engine, cost a review, and come back
        # "No issues found" at exit 0: the most expensive artifact this repository names,
        # produced by whichever knob `_merge_base_diff` has not met yet.
        raise NothingToReview(
            f"the diff between {base} and {head} parses to no hunk — nothing to review. "
            "Reviewing it would yield 'No issues found', which reads as a clean PR."
        )

    # MOST-CHANGED FIRST, not alphabetical: `max_files` below cuts this list, and the
    # order it is cut in decides what the review is allowed to see. `order_by_change_volume`
    # carries the measurement; `changed_files_by_volume` is the one derivation both doors
    # read, so they cannot choose from two differently spelled path sets.
    paths = changed_files_by_volume(diff)
    # A RENAMED FILE'S BASE SIDE LIVES UNDER ITS OLD NAME. Git's default rename detection
    # names the section after the new path and keeps the old one only on the `rename
    # from` line; read at `merge_base:<new path>` the file had no before-side at all.
    old_names = renamed_from(diff)
    # `collect_decisions` is the same out-parameter idiom `verify_corridor` uses for
    # `collect_killed` / `collect_errors`, and it is what makes `--preview` honest:
    # the preview runs THIS function rather than a second one that re-derives the
    # selection, and an out-parameter gets there without a second entry point to keep
    # in step.
    decisions, file_context, base_file_context, elided = decide_files(
        repo_root, paths, head=head_sha, merge_base=since, old_names=old_names,
        max_files=max_files, max_file_chars=max_file_chars,
    )
    if collect_decisions is not None:
        collect_decisions.extend(decisions)
    diff = elide_diff_sections(diff, elided)

    subjects, trailers = _commits(repo_root, base_sha, head_sha)
    # THE COMMIT THE RULES ARE READ AT, resolved once — see the docstring for why it is the base
    # branch's tip and neither `merge_base` nor any fork point when the worker names that branch.
    # `_spec` reads the file AND every pointer it follows at this one commit and never the working
    # tree, which in the service's clone is the default branch and in a reviewer's checkout is the
    # pull request's own tip. A `spec_base` git cannot resolve to a commit raises, as a `base`
    # would: falling back to `merge_base` would be the branch's rules, chosen by a git failure.
    # RESOLVED AFTER THE EMPTY-DIFF REFUSALS, so a round with nothing to read still ends as one
    # rather than as a failure the worker retries.
    spec_at = (head_sha if spec_from_head
               else merge_base if spec_base is None
               else _commit_of(repo_root, spec_base))
    spec_text, spec_source = _spec(repo_root, spec_at)
    # THE REVIEW INSTRUCTIONS AT THE SAME COMMIT: one resolved value for both halves of "what the repository asks of a
    # review", so they cannot describe two trees.
    review_text, review_source = _review(repo_root, spec_at)
    return {
        "diff": diff,
        # The commit subjects are the honest local stand-in for a PR body: `infer_intent`
        # classifies the change from this text and K2 can refute a finding as deliberate
        # on the strength of it, so an empty description starves the one stage that can
        # tell a bug from a decision. `--description` overrides when a real body exists.
        "pr_description": description or "\n\n".join(subjects),
        "file_context": file_context,
        "base_file_context": base_file_context,
        # THE RULES ARE THE ONE READ THAT MAY LEAVE `merge_base`, and only when asked: at the
        # head (`spec_from_head`, opt-in) or at the base branch's tip (`spec_base`); see the
        # docstring. Every other base-side read uses `merge_base`, so the diff and the
        # context cannot describe two different trees.
        "agents_md": spec_text,
        # WHICH FILE THE TEXT CAME FROM, and `None` when there was none — a spec reached
        # through a pointer is not the name that was asked for, and a record that cannot
        # name the file it read cannot tell "no rules in the spec we found" from "the
        # first name was a pointer we followed to somewhere else".
        "agents_md_source": spec_source,
        # AND THE COMMIT IT WAS READ AT, `spec_at` itself — found or not, since "the tip had
        # no rules" is a reading of a commit too. Neither the text nor the name says it, and
        # the manifest records it as `spec_commit`, where a review's rules can be traced to the
        # tree that held them. (The repository check served the rules files at it, rather than
        # at the head, until the check went with the lens engine on 2026-11-24.)
        "agents_md_commit": spec_at,
        # THE ROOT `REVIEW.md` read there too, and the file that held it — `None` when there was none, as for the rules.
        "review_md": review_text,
        "review_md_source": review_source,
        "commit_messages": subjects,
        "commit_trailers": trailers,
        # Lets the engine's `## GIT` section run blame and file history. Absent, the
        # Historical Regression lens has no evidence and `active_lenses` correctly
        # declines to run it.
        "repo_root": repo_root,
        "head_sha": head_sha,
    }


def _print_preview(decisions: list["FileDecision"], payload: dict) -> None:
    """What the engine would be given, one row per changed file.

    NO SECOND SELECTION. The rows come from the run that built `payload`, so this
    cannot answer a question the real run answers differently — the failure
    `CLAUDE.md` names as two halves of an operation derived from two values.

    The payload is built and then discarded, which is affordable precisely because
    `build_payload` reads git and nothing else: no model call, no network, no file
    written. A preview that had side effects would be a different command.

    TWO COLUMNS BECAUSE THERE ARE TWO BOUNDS. `context` says whether the file's body
    reached the prompt (`max_files`, then the size gate); `diff` says whether its diff
    section survived. A file past the cap still reaches the model inside the diff — it
    just brings no body — and one collapsed column would hide that.
    """
    # INDEXED, NOT `.get(...) or {}`. `build_payload` writes all three of these keys
    # unconditionally, so a missing one is a broken producer and not an empty review —
    # and the masked read printed `0 chars` for it, which is the shape `CLAUDE.md`
    # names: an absent measurement read as a measured zero. Loud beats plausible in a
    # command whose entire job is to say what the engine would be handed.
    ctx = payload["file_context"]
    # DERIVED FROM THE PATHS, because a fixed 58 truncated them: two files that differ
    # only after the 58th character printed as the same row, in the one table whose
    # purpose is to say which file got which treatment.
    width = max((len(d.path) for d in decisions), default=len("file"))
    print(f"{'file':<{width}} {'context':>9} {'body':>9} {'diff':>7}")
    for d in decisions:
        body = len(ctx.get(d.path, ""))
        print(f"{d.path:<{width}} {d.reason():>9} {body:>9} "
              f"{'whole' if d.whole_in_diff() else 'elided':>7}")
    with_body = sum(1 for d in decisions if d.in_context())
    elided = sum(1 for d in decisions if d.elided)
    past_cap = sum(1 for d in decisions if d.past_cap)
    print(f"\n{len(decisions)} changed file(s): {with_body} with a body, "
          f"{elided} elided, {past_cap} past the file cap.")
    # `agents_md_source` KEEPS ITS FALLBACK and the other does not: a spec file the
    # repository under review does not have is a real, expected answer that `(none)`
    # states honestly, where a missing `diff` key would be this command lying about
    # having measured one.
    print(f"diff {len(payload['diff'])} chars, "
          f"spec {payload['agents_md_source'] or '(none)'}, "
          f"review {payload['review_md_source'] or '(none)'}")


def main(argv: Optional[list[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="diffox prepare",
        description=("Emit `diffox review`'s input JSON for a local checkout. "
                     "Pipe it: diffox prepare --base origin/main | diffox review"),
    )
    parser.add_argument(
        "--base", default=naming.usable("BASE") or "origin/main",
        help=("Ref this branch forked from (default: origin/main, or DIFFOX_BASE — "
              "PROOFREAD_BASE is still read while the rename finishes). "
              "The diff is `base...HEAD` — the merge base, which is what the PR shows."),
    )
    parser.add_argument(
        "--head", default="HEAD",
        help=("Tip to review (default: HEAD). Set it to review a range already in "
              "history — e.g. --base abc123~1 --head abc123 for one commit — without "
              "checking anything out."),
    )
    parser.add_argument("--repo-root", default=".", help="Checkout to read (default: .)")
    words = parser.add_mutually_exclusive_group()
    words.add_argument(
        "--description", default="",
        help=("The pull request's description — the hosted worker passes its title and "
              "body together. Defaults to the commit subjects this branch adds."),
    )
    # A FILE, BECAUSE A BODY DOES NOT FIT IN ONE ARGUMENT. GitHub accepts 65,536
    # characters and a character is up to four bytes, while Linux refuses any single argv
    # string over 131,072 bytes (E2BIG) — `prepare` would never start. Cutting the text to
    # fit made the arm that ships read less than the arm that was measured, which is the
    # divergence the description was passed to close. So the hosted worker writes the words
    # to its workspace and names the file.
    words.add_argument(
        "--description-file", default=None,
        help="Read the description (title and body) from this UTF-8 file instead of --description.",
    )
    parser.add_argument("--max-files", type=int, default=_MAX_FILES)
    parser.add_argument("--max-file-chars", type=int, default=_MAX_FILE_CHARS)
    parser.add_argument(
        "--preview", action="store_true",
        help=("Print what the engine would be given, one row per changed file, and "
              "emit no payload. Runs the real selection, not a copy of it."),
    )
    # ONE DOOR FOR WHERE THE RULES ARE READ, as `words` is one door for the description.
    rules = parser.add_mutually_exclusive_group()
    rules.add_argument(
        "--spec-from-head", action="store_true",
        help=("Read AGENTS.md/CLAUDE.md from the head revision instead of the merge "
              "base. For reviewing your own checkout; unsafe on a fork PR, where the "
              "spec is the diff author's text."))
    rules.add_argument(
        "--spec-base", default=None,
        help=("Read AGENTS.md/CLAUDE.md at the commit this ref names — a base branch's tip — "
              "instead of the merge base of --base and --head. The hosted worker passes the "
              "pull request's base branch on every round, so the rules are that branch's "
              "latest and never the pull request's own, whatever commit it forked from."))
    parser.add_argument(
        "--pr-base", default=None,
        help=("The pull request's base branch. When --base is a later commit of the pull request "
              "itself (an incremental round), the diff becomes the pull request's own change from "
              "its fork point with this ref, in the files --base..--head touches — so a push that "
              "restores what the pull request had removed is not read as new code. The hosted "
              "worker passes it on every round; a first round's payload is unchanged."))
    args = parser.parse_args(argv)

    description = args.description
    if args.description_file is not None:
        # A FILE THAT CANNOT BE READ IS A REFUSAL, not a quiet fall-back to the commit
        # subjects: the caller named it, so an empty description here would be a review
        # run on less than it was asked to read, with nothing saying so.
        try:
            with open(args.description_file, encoding="utf-8") as handle:
                description = handle.read()
        except (OSError, UnicodeDecodeError) as exc:
            print(f"diffox prepare: could not read --description-file: {exc}", file=sys.stderr)
            return 1

    try:
        decisions: list[FileDecision] = []
        payload = build_payload(
            args.repo_root, args.base, head=args.head, description=description,
            max_files=args.max_files, max_file_chars=args.max_file_chars,
            spec_from_head=args.spec_from_head, spec_base=args.spec_base,
            pr_base=args.pr_base, collect_decisions=decisions,
        )
    except NothingToReview as exc:
        # ITS OWN CODE, so a caller can end the delivery by name instead of retrying a
        # diff that will be empty five times over. One sentence, no traceback, as below.
        print(f"diffox prepare: {exc}", file=sys.stderr)
        return EXIT_NOTHING_TO_REVIEW
    except NewlineInvariantBroken as exc:
        # 🔴 IT IS AN `AssertionError`, NOT A `PrepareError`, SO NOTHING BELOW CAUGHT IT.
        # The elider's newline guard is the one deliberate raise on this path and it
        # escaped `main` uncaught: the hosted worker shells out to `diffox prepare` and
        # reads `_first_line(prepared.stderr)` into the journal, so what landed there was
        # "Traceback (most recent call last):" — the exact contract the hosted worker
        # states one line above that read ("`prepare` writes exactly one sentence to
        # stderr"). One sentence and exit 1, like every other refusal here.
        print(f"diffox prepare: {exc}", file=sys.stderr)
        return 1
    except PrepareError as exc:
        # Exit 1 and one sentence, the way `review` handles a missing key: a traceback
        # here buries the only line that says what to fix.
        print(f"diffox prepare: {exc}", file=sys.stderr)
        return 1
    if args.preview:
        _print_preview(decisions, payload)
        return 0
    print(json.dumps(payload, ensure_ascii=False))
    return 0
