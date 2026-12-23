"""Cloning a customer's repository and driving `prepare | review` over it.

WHAT IS PURE HERE AND WHY. `clone_command` and `engine_env` decide; only
`clone` and `run` do. The decisions are where every hazard in design §6.2/§6.3 lives —
where the token goes, what the working directory is, which variables are exported, what
an exit code means — and a decision that needs a network to test is a decision nobody
tests. `serve._uvicorn_kwargs` is split the same way for the same reason.

🔴 THE TOKEN GOES IN A HEADER, NEVER IN THE URL. A URL with credentials in it lands in
`.git/config`, in the reflog, in `git remote -v`, and in the text of any error git
prints — none of which the worker controls or can scrub afterwards. `GIT_CONFIG_COUNT`
carries `http.extraHeader` into the child instead, so the secret exists in one process's
environment and nowhere on disk.

🔴 THE WORKING DIRECTORY IS OUTSIDE THE CLONE. `envfile.load_env()` reads `.env`
RELATIVE TO CWD, so a CWD inside the clone would read a file the customer wrote. Today
that is survivable — it only sets `PROVIDER_KEYS` and uses `setdefault`, so a real
exported variable wins — which means the safety depends entirely on the worker exporting
`GOOGLE_API_KEY` BEFORE the spawn. That is a rule here, not a coincidence, and
`engine_env` is where it is kept.

🔴 `--repo-root` IS ABSOLUTE. `prepare` writes it into the payload verbatim and its
default is `"."`; every downstream consumer then runs `git -C "."`. If `prepare` and
`review` run from different directories, every git read returns `None` and is skipped —
`git_context` raises nothing — so the Historical Regression lens quietly does not run and
the review comes out well-formed with no error at all.
"""
from __future__ import annotations

import os
import pathlib
import re
import signal
import sys
from typing import Collection, Mapping, Optional

from diffox import naming
from diffox.context.touch import DEFAULT_BUDGET_S
from diffox.security.credentials import PASSWORD_MASK, masked_text
from diffox.security.fetch import CLONE_ORIGIN
from diffox.llm.envfile import ANTHROPIC_KEYS
from diffox.service.identity import ReviewTarget

#: NO "INCOMPLETE" SENTINEL IS READ SINCE 2026-11-25. Exit 2 with `diffox: N lens(es) did not run` (or `N verify
#: stage(s) did not finish`) on stderr was a review that WAS published with a lens or a verification stage lost, and it
#: was matched here because exit 2 is also argparse's usage error and a refusal, which publish nothing. Only the lens
#: engine could print either line; the look records no lens and no verification stage (`look/pipeline.run_look`) and
#: raises when its one pass answers nothing, so a review it publishes exits 0 and every other exit published nothing.
#: The handler reads the code alone (`handler._review_in`).

#: A review that has not finished by now is not going to.
#:
#: 🔴 THE SENTENCE THIS REPLACES WAS FALSIFIED BY THE MODEL MOVE. It read "well past the
#: ~50s a shipped review takes", which described the gemini seat; the shipped seat is
#: `deepseek/deepseek-v4-flash-0731`, measured at 9.4x that.
#:
#: CHOSEN AGAINST THE DISTRIBUTION AND NOT THE MEAN, which is the whole point of taking
#: one. Over the 50 PRs of its corpus arm:
#:
#:     mean 509s · median 495s · p90 751s · p95 832s · MAX 842s · over 900s: 0 of 50
#:
#: So 900 was not wrong — it was 7% above the largest review anyone had seen, which is a
#: margin no bigger diff would survive. 1800 was 2.1x that maximum and still half the hour
#: an installation token lives, which is the constraint on the other side.
#:
#: 🔴 1800 -> 3600 WHEN THE SEAT MOVED AGAIN, AND THE DERIVATION IS WHY THIS COMMENT
#: EXISTS. The paragraph above ties the number to ONE arm's distribution; the seat is now
#: `z-ai/glm-5.3-flash` and that arm's distribution is a different shape. Over the 50 PRs
#: of its corpus arm:
#:
#:     median 1047s · p90 1984s · MAX 3066s · over 1800s: 7 of 50
#:
#: So the inherited 1800 would have SIGKILLed one review in seven — after paying for it,
#: and after the customer waited half an hour to be told nothing. Not a regression this
#: file could have caught by reading: the constant was correct for the arm it was derived
#: from and was falsified by an edit in `config.py`.
#:
#:
#: 3300 IS WHAT THE OTHER CONSTRAINT LEAVES, AND THE TWO NO LONGER BOTH FIT. The rule
#: that produced every earlier value was "at least twice the observed maximum"; on this
#: seat that asks for 6133s, and the ceiling — the installation token's hour, because a
#: review that outlives its token cannot post what it found — allows less than 3600. The
#: doubling margin and the token's life are now in conflict, which is itself the finding:
#: the seat's tail has grown into the same order of magnitude as the credential's life.
#:
#: So the margin gave way rather than the ceiling, and 3300 is chosen against the
#: distribution instead of a factor: it clears the measured maximum of 3066s and leaves
#: 300s to actually post. Over that arm it cuts 0 of 50 reviews, where the
#: inherited 1800 cut 7.
#:
#: WHAT THIS NUMBER IS NOT IS A SOLUTION. ~15% of real PRs merge inside ten minutes
#: (cal.com, grafana, sentry), so a review still running at 55 minutes has very likely
#: lost its reader; and the next model whose tail grows will not have 300s of room to
#: borrow. The honest fix is a shorter tail, not a longer rope — this only stops the
#: engine from throwing away work it has already paid for.
#:
#: AND THAT SHORTER TAIL ARRIVED ON 2026-09-03 — THE NUMBER STILL DOES NOT MOVE.
#: `Config` now names a different seat (`Config.finder_model`); its paired arm
#: (19 corpus PRs) runs mean 162s, p90 266s, max 317s,
#: against the 1047s/1984s/3066s of `glm50b` that 3300 was chosen against. So 3300 is
#: no longer DERIVED from the seat it guards — it is conservative by an order, and the
#: conflict the paragraph above records (a doubling margin asking 6133s against a
#: token that allows less) has stopped being live: twice this arm's maximum is 634s.
#:
#: IT WAS LEFT AT 3300 UNTIL THE BOX HAD SPOKEN, AND THAT WAS A CHOICE. The arm was 19
#: corpus PRs while this constant guards hosted diffs of unknown size, and the file's
#: own history is three rounds of a number derived from one distribution being
#: falsified by an edit in `config.py`. So the re-derivation waited for the BOX's own
#: distribution, the way 1800 -> 3300 was, and not for a corpus arm.
#:
#: 3300 -> 900, FROM THE BOX (2026-09-05, a production read of the live database over
#: completed reviews whose finder is muse-spark-1.3-contributor): the last seven days read
#: p50 141.9s / p90 220.0s / max 290.8s, the last 24 hours p50 134.8s / p90 218.5s / max
#: 289.7s, and the day before (2026-09-04) p50 142.8s / p90 218.3s — three reads, one
#: shape. 900 is three times the worst review the box has
#: seen and four times its p90, so the ceiling is still a rope for a diff larger than any
#: of those and no longer 55 minutes of a worker held by a review that lost its reader at
#: ten. `TimeoutStopSec` in the worker unit moved with it, as the deploy's unit test
#: requires; the token margin in `appjwt` reads this constant and needs no edit. WHEN THE
#: SEAT CHANGES, READ THE BOX AGAIN BEFORE THIS NUMBER MOVES — not a corpus arm, and not
#: this paragraph.
#:
#: 🔵 THE SEAT CHANGED ON 2026-09-22 AND THIS NUMBER DID NOT MOVE, WHICH IS THE LINE
#: ABOVE BEING OBEYED RATHER THAN AN OVERSIGHT. `google/gemini-3.8-flash` at `effort=low`
#: runs the 19-PR corpus arm at mean 68s, p90 98s, max 162s pinned to Vertex
#: — a fifth of the tail 900 was derived against. That
#: is a CORPUS arm, and this paragraph's own rule says a corpus arm may not move this
#: constant. 900 therefore stands as conservative-by-an-order until the box has served
#: this seat, and the first read after the release is the same production read over
#: reviews whose finder is `google/gemini-3.8-flash`. Until that read exists, the box
#: figure for this seat is ABSENT and is recorded as absent, here and in
#: `test_the_gateway_seat_is_reachable.py`.
#:
#: 🔵 AND AGAIN ON 2026-09-27, TO `openai/gpt-6-luna` FOLDED AT `effort=high`, AND THE
#: NUMBER STILL DOES NOT MOVE, for the same rule. Its two 31-PR corpus draws run mean
#: 61s / 64s, p90 93s / 93s, max 182s / 177s
#: — a fifth of 900 again, and again a corpus arm. The box figure for this seat is
#: ABSENT until the first read after the release, the same production read over reviews whose finder
#: is `openai/gpt-6-luna`.
TIMEOUT_S = 900

#: How long the first try of a review's clone, or of its head's fetch, gets before it is dropped and started once more on
#: a new connection (`handler._from_github`). FROM THE BOX, 2026-12-22, over 30 days of reviews, 3,951 of them: from the claim
#: to the first model call, with everything `prepare` does in it, p50 13s, p99 48s, and all but one inside 99s. A connection
#: to GitHub that stalls does not come back: that day one held a clone for ten minutes and then broke, while the same box
#: cloned for four other pull requests, and the next try was done inside a minute.
#:
#: A CLOCK AND NOT GIT'S OWN `http.lowSpeedLimit`: while GitHub counts the objects of a large repository next to nothing
#: is sent, so a speed limit would end that clone on every try, and the repository would never be reviewed.
FIRST_TRY_S = 180


#: How much of what a failed engine said is journalled: enough for an exception and its message, and one line of the
#: journal however long the message the engine was handed.
WHY_CHARS = 300

_TRACEBACK = "Traceback (most recent call last):"

#: How a line the engine itself prints begins (`harness/cli.main`, `review`), as against a line Python prints for it.
_OWN_LINE = "diffox: "

#: A variable of an engine's environment whose value is a credential: `engine_env`'s `…_API_KEY`s and the backup's
#: `…_API_KEY2` (`llm/envfile.ANTHROPIC_KEYS`). READ OFF THE ENVIRONMENT BY NAME and not listed, so a key `engine_env`
#: gains tomorrow is masked without anybody remembering this line.
_KEY_NAME = re.compile(r"_KEY\d*$")
#: Shorter than this a value is a word a message may hold for its own sake, and no vendor's key is.
_KEY_MIN_CHARS = 8


def keys_in(env: Mapping[str, str]) -> list[str]:
    """The credentials an engine's environment carries (`engine_env`), longest first so a key that holds another is
    masked whole: what `stopped_because` masks by VALUE, because Google's and OpenRouter's keys have no shape
    `security.credentials` knows (Google's is left out of it by design)."""
    found = {value for name, value in env.items() if _KEY_NAME.search(name) and len(value or "") >= _KEY_MIN_CHARS}
    return sorted(found, key=len, reverse=True)


def stopped_because(stderr: "str | None", *, keys: Collection[str] = (),
                    exit_code: Optional[int] = None) -> Optional[str]:
    """The engine's own account of why it stopped: the exception its last traceback ends with, every line of it joined
    by " | " — unless the engine printed a line of its own after it — else the last line it printed; `None` when it
    printed nothing. An engine a signal ended (`exit_code` below 0, as `subprocess` reports it) is said as that signal,
    and what it printed only as what it last said. At most `WHY_CHARS` characters, masked: each of
    `keys` by its value (`keys_in`, the engine's own environment), then as a code scan's excerpt is
    (`security.credentials.masked_text`: every key whose shape it knows, and a URL's password).

    MASKED BECAUSE IT IS JOURNALLED: an exception's message is unvetted, and the engine's environment carries the model
    keys. Masked BEFORE it is cut, so a key the cut would split is still a key the mask can see.

    THE END AND NOT THE FIRST LINE, which `handler._first_line` reads for `prepare`: `prepare` writes one sentence, while
    a review that crashes writes a traceback, whose first line says only that it is one.

    🔴 WHY THIS EXISTS: the handler captures the engine's stderr and read it only for the INCOMPLETE sentinel (until
    2026-11-25, when that sentinel went with the engine that printed it), so a
    review that crashed left "review published nothing … (exit 1)" in the journal and nothing else. On 2026-11-13 one
    push was given up on after two such exits and the cause could not be read anywhere.

    🔴 THE SIGNAL BEFORE THE WORDS: a traceback the engine lived on from (a union finder's, until 2026-11-23) and then a
    kill (OOM's -9, a stop's -15) leave that traceback last, and it is no reason at all for an engine that never got to say one."""
    lines = [line.rstrip() for line in (stderr or "").splitlines()]
    starts = [i for i, line in enumerate(lines) if line.startswith(_TRACEBACK)]
    said: list[str] = []
    if starts:
        rest = lines[starts[-1] + 1:]
        # The frames are indented; the exception is the first line that is not, and whatever follows it (a message
        # that runs over several lines, a note) is still its own.
        first = next((i for i, line in enumerate(rest) if line and not line[0].isspace()), len(rest))
        block = [line.strip() for line in rest[first:] if line.strip()]
        # 🔴 UNLESS THE ENGINE SPOKE AGAIN AFTER IT: a traceback it printed and lived on from — a union finder's was one,
        # journalled while the other finder's review went on, until the union was deleted on 2026-11-23 — is followed by
        # its own `diffox:` lines,
        # and the reason it stopped is then the last of those, not that traceback's exception.
        if not any(line.startswith(_OWN_LINE) for line in block[1:]):
            said = block
    if not said:
        said = [line.strip() for line in lines if line.strip()][-1:]
    text = " | ".join(said)
    if exit_code is not None and exit_code < 0:
        killed = f"killed by {_signal_name(-exit_code)}"
        text = f"{killed}; it last said: {text}" if text else killed
    for key in keys:
        text = text.replace(key, PASSWORD_MASK)
    text = masked_text(text)
    if not text:
        return None
    return text if len(text) <= WHY_CHARS else text[:WHY_CHARS - 1] + "…"


def _signal_name(number: int) -> str:
    """`SIGKILL` for 9, and the number itself for one this platform does not name."""
    try:
        return signal.Signals(number).name
    except ValueError:
        return f"signal {number}"


def clone_command(target: ReviewTarget, into: str) -> list[str]:
    """The `git clone` argv. The token is NOT in here — see `clone_env`."""
    return [
        "git",
        "clone",
        # No tags: a review needs commits, and a repository with thousands of release
        # tags pays for them on every job.
        "--no-tags",
        f"{CLONE_ORIGIN}{target.repo}.git",
        into,
    ]


def fetch_head_command(target: ReviewTarget) -> list[str]:
    """`git fetch` of the pull request's own head ref, run inside the clone.

    🔴 A PLAIN CLONE DOES NOT CONTAIN THE COMMIT WE WERE ASKED TO REVIEW, AND THE COMMON
    CASE IS NOT THE ODD ONE. `clone_command` clones the BASE repository, so it holds that
    repository's branches and nothing else — and a pull request from a FORK has its head
    in a different repository entirely. On a public repo that is most outside
    contributions, which is to say most of what a reviewer is for.

    GitHub keeps every pull request's head on the BASE repository at `refs/pull/{n}/head`,
    fork or not. Measured on 2026-08-26 against this repository: the head refs of two
    pull requests both still resolved to their exact head SHAs after those pull
    requests had been merged AND their branches deleted, while `refs/heads/<branch>`
    resolved to nothing. So this ref is both wider and longer-lived than the branch.

    `+` on the refspec: a force-push moves the ref, and a fetch that refuses to move with
    it would leave a stale head silently in place — the substitution `pulls.moved` exists
    to refuse loudly instead.

    🔴 AND THE `+` IS WHY THE DESTINATION IS A NAMESPACE OF OUR OWN (`pull_head_ref`). It was
    `refs/remotes/origin/pr/{n}` — where the clone keeps the BASE repository's branches, so a
    branch called `pr/{n}` was that ref already, and this fetch forced the pull request's head
    over it: `origin/pr/{n}` then named the pull request's own commit, and a pull request into
    that branch had its rules read at its own head (`prepare --spec-base` reads them at the base
    branch's tip). A branch called exactly `pr` was worse: git keeps refs as paths, so
    `refs/remotes/origin/pr` left no room for `refs/remotes/origin/pr/{n}`, and the fetch failed
    for every pull request of that repository. The clone fills `refs/remotes/origin/`, writes
    the default branch under `refs/heads/` — so a default branch called `diffox` would have done
    the same to `refs/heads/diffox/…` — and `--no-tags` keeps `refs/tags/` empty; nothing a
    repository names reaches `refs/diffox/`.

    `--no-tags` for `clone_command`'s reason.
    """
    return [
        "git", "fetch", "--no-tags", "origin",
        f"+refs/pull/{target.pr}/head:{pull_head_ref(target.pr)}",
    ]


def fetch_head_by_commit_command(target: ReviewTarget) -> list[str]:
    """`git fetch` of the same head by its COMMIT, into the same ref: what is asked when `fetch_head_command` found no
    `refs/pull/{n}/head`.

    GITHUB WRITES THAT REF AFTER IT SENDS THE WEBHOOK, and not always before a worker asks. On 2026-12-22 14 of the 85
    pull requests opened by early afternoon were asked about three to six seconds after they were opened and had none
    ("couldn't find remote ref"); of the 794 opened in the eight days before, none was. The commit is there already:
    GitHub serves a full object id whether or not a ref of the repository names it, a fork's included (tried the same
    day on three commits of forks that no pull request named). So nothing is waited for.

    SECOND AND NOT FIRST, because the ref is the pull request's CURRENT head and this is the one the webhook named: a
    force-push in between leaves a commit GitHub still serves and nobody wants reviewed, and it is the ref that shows
    it is gone (`has_commit_command`'s question, after the fetch). Fetched this way the commit is always there, so the
    handler asks GitHub whether the pull request still names it (`handler._review_in`)."""
    return [
        "git", "fetch", "--no-tags", "origin",
        f"+{target.head_sha}:{pull_head_ref(target.pr)}",
    ]


def pull_head_ref(pr: int) -> str:
    """Where `fetch_head_command` keeps pull request `pr`'s head in the clone: a namespace the
    clone's own refspec never writes, so no branch of the reviewed repository can be there first
    (`fetch_head_command` says what sharing `refs/remotes/origin/` cost). One spelling, for the
    fetch and for anything that reads the head back by name."""
    return f"refs/diffox/pull/{pr}/head"


#: The PATH every child gets, and it is DERIVED rather than inherited or configured.
#:
#: 🔴 `subprocess.run(argv, env=env)` REPLACES THE CHILD'S ENVIRONMENT, IT DOES NOT ADD TO
#: IT. Both builders below start from `base_env or {}`, so a child was handed a two-key
#: environment with no PATH at all, and `subprocess` then fell back to `os.defpath` —
#: `:/bin:/usr/bin`. That is why `git` worked and `diffox` did not: one is in
#: `/usr/bin` and the other is in a virtualenv. Three real deliveries died on it.
#:
#: FROM `sys.executable` AND NOT FROM `os.environ`: the engine that reviews for this
#: worker must be the one installed BESIDE it, not whichever one a PATH happens to name.
#: The same derivation works under systemd, under a hand-run worker, and in a test, with
#: nothing to configure and nothing to keep in step.
_ENGINE_PATH = os.pathsep.join([str(pathlib.Path(sys.executable).parent), os.defpath])


def clone_env(token: str, base_env: Optional[dict] = None) -> dict:
    """`GIT_CONFIG_*` carrying the token as a header, plus the prompt gate.

    🔴 `Basic base64("x-access-token:<token>")`, NOT `Bearer <token>` — MEASURED, not
    reasoned about. The API accepts `Bearer` and git over HTTPS does not: the first
    version of this function sent `Bearer` and every clone died with `could not read
    Username for 'https://github.com': terminal prompts disabled`, which reads like a
    missing credential rather than a rejected one. Both forms were run against the real
    endpoint on the deployment box with a live installation token:

        Authorization: Bearer <token>                        -> FAILED
        Authorization: Basic base64(x-access-token:<token>)   -> cloned

    NO UNIT TEST COULD HAVE CAUGHT IT. The test asserted the header this function BUILDS,
    which is a statement about this function and not about git — the two agreed with each
    other and neither agreed with the server. `actions/checkout` has always used the
    `basic` form; the precedent was in this repository's own workflows and this code did
    not follow it.

    `GIT_TERMINAL_PROMPT=0` because a clone that cannot authenticate must FAIL rather
    than block a worker on a prompt nobody will ever answer — and it is what turned the
    wrong header into a clean failure instead of a hung claim.

    🔴 THE HEADER IS SCOPED TO `https://github.com/`, AND NO CONFIGURATION BUT THIS ONE IS
    READ. Unscoped, `http.extraHeader` goes with EVERY request this git makes, and the
    repository being cloned is a stranger's: its `.gitattributes` and `.lfsconfig` can
    point an lfs filter at a host of their choosing, and the token is installation-wide.
    That needs an lfs filter defined in the system or user configuration, and
    `GIT_CONFIG_NOSYSTEM` and `GIT_CONFIG_GLOBAL=/dev/null` make the clone not depend on
    whether one is; `GIT_LFS_SKIP_SMUDGE` says the same to an lfs that is found anyway, as
    `touch_tree_env` and `security.fetch` already did. Every clone and
    fetch this builds for goes to `https://github.com/`, so the scope takes nothing away.
    """
    import base64  # noqa: PLC0415

    # The username is the literal `x-access-token`; the token is the password. That is
    # what GitHub documents for an installation token over HTTPS.
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    env = dict(base_env or {})
    env.setdefault("PATH", _ENGINE_PATH)
    env.update({
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_LFS_SKIP_SMUDGE": "1",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": f"http.{CLONE_ORIGIN}.extraHeader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
    })
    return env


def has_commit_command(sha: str) -> list[str]:
    """Does this clone actually have `sha`? A command, so the caller can `run` it.

    🔴 `^{commit}` IS NOT DECORATION. `git rev-parse --verify <sha>` succeeds on any object
    the repository can name — including one it knows only as a tag or a tree — and it also
    succeeds on an ABBREVIATION that resolves. The suffix demands a commit object, which
    is what `prepare` will try to diff from.

    `--quiet` because the caller reads the exit code and the hash on stdout is noise; a
    missing commit is an ANSWER here, not an error to report.
    """
    return ["git", "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"]


def fork_point_command(base: str, ref: str) -> list[str]:
    """Where `ref` forks from `base`. A command, so the caller can `run` it in the clone.

    🔴 WHAT THIS EXISTS TO COMPARE. The incremental base is the last head this pull
    request was reviewed at, and an ancestor is not automatically the right base: GitHub's
    "Update branch" button merges the BASE BRANCH into the pull request, so the new head's
    parents are the old head and `main`'s tip. The old head is still an ancestor — every
    existence check passes — and `merge-base(old, new)` is the old head itself, so the
    reviewed range becomes exactly `main`'s own commits since the fork.

    The fork point is what tells the two apart: an ordinary push leaves it where it was, a
    merge FROM the base branch drags it forward. `git rev-list --merges` is the gate this
    is deliberately not — measured over four scenarios, it also fires when the author
    merges a SIBLING feature branch, whose code IS in the pull request's diff.

    `merge-base` and not `merge-base --fork-point`: the latter reads the REFLOG of a local
    branch, which a fresh clone made by `clone_command` does not have, and answers nothing
    when it cannot.
    """
    return ["git", "merge-base", base, ref]


def is_ancestor_command(ancestor: str, ref: str) -> list[str]:
    """Is `ancestor` reachable from `ref` — asked the way git answers it: exit 0 for yes, 1 for no, and
    anything else when git could not say (a name it cannot resolve, a clone that is not one).

    THE QUESTION ITSELF, NOT A COMPARISON OF TWO PRINTED NAMES. `handler` first asked `merge-base` and
    compared its output with the commit it held — right for the forty characters GitHub sends, and a
    different set from the one every other question here accepts: `has_commit_command` and `prepare` take
    whatever git resolves, an abbreviation included, and an equality of strings does not (`CLAUDE.md`, a
    gate and the value it selects search the same set). `prepare` diffs from `merge-base(base, head)`, which is `base`
    exactly when this answers yes.
    """
    return ["git", "merge-base", "--is-ancestor", ancestor, ref]


def engine_env(
    *,
    google_api_key: str,
    openrouter_api_key: Optional[str] = None,
    anthropic_api_key: Optional[str] = None,
    anthropic_backup_key: Optional[str] = None,
    service_tier: str,
    arm: Optional[str] = None,
    lang: Optional[str] = None,
    base_env: Optional[dict] = None,
) -> dict:
    """Everything the engine reads, EXPORTED rather than inherited.

    🔴 `GOOGLE_API_KEY` IS THE ONE THAT MUST BE HERE. `load_env()` reads a `.env` from
    the process's CWD with `os.environ.setdefault`, so a real exported variable wins over
    the file — and that is the ONLY reason a customer's `.env` cannot substitute their
    key for ours. Exporting it is the safety property, not a convenience.

    🔴 `PROOFREAD_SERVICE_TIER` IS PINNED, NEVER DEFAULTED. Every dollar figure this
    project has ever published was wrong at least once because the tier that produced it
    was not stamped. The CLI's default has already moved once (flex → standard) and
    can move again; a hosted run that inherits it records a price for a tier nobody chose.
    """
    env = dict(base_env or {})
    env.setdefault("PATH", _ENGINE_PATH)
    env["GOOGLE_API_KEY"] = google_api_key
    # 🔴 THE GATEWAY KEY, AND ITS ABSENCE WAS INVISIBLE UNTIL A SEAT NEEDED IT. This
    # function builds the child's environment FROM SCRATCH — `subprocess.run(env=...)`
    # REPLACES the parent's rather than extending it, which is the safety property the
    # docstring above argues for — so a key not named here does not exist for the engine.
    # `envfile.load_env()` cannot rescue it either: the engine runs with `cwd` inside the
    # reviewed clone, where there is no `.env` of ours, and reading one there would mean
    # reading a file the customer wrote.
    #
    # ABSENT, NOT EMPTY, when there is no key: an exported `OPENROUTER_API_KEY=` passes
    # every presence check and fails at the vendor, which is the shape
    # `service.settings._usable` exists to refuse.
    if openrouter_api_key:
        env["OPENROUTER_API_KEY"] = openrouter_api_key
    # NO JUDGMENT SEAT'S KEY SINCE 2026-11-23: `TYPESAFE_API_KEY` reached the engine here until the seat was deleted, and
    # a worker that still holds one hands it to nothing.
    # THE ANTHROPIC SEATS' KEY, on the same terms — and the caller passes it only to a review
    # whose seats reach Anthropic (`handler._engine_keys`), so a review that cannot
    # spend it does not carry it.
    if anthropic_api_key:
        env["ANTHROPIC_API_KEY"] = anthropic_api_key
        # AND THE BACKUP KEY BESIDE IT, ONLY BESIDE IT, absent when there is none
        # (`llm/envfile.ANTHROPIC_KEYS`): the engine's client sends a call there only after
        # the first key's organization refused it (`llm/client.fails_over`), so a review
        # that is not handed the first key has nothing to hand on.
        if anthropic_backup_key:
            env[ANTHROPIC_KEYS[1]] = anthropic_backup_key
    # THE ARM, `--arm`'s environment default in `harness/cli`: the subprocess builds `Config()` from defaults, so an arm
    # not exported here does not exist for it. Blank is absent, settled at the sender: the receiver strips and reads a
    # blank as no arm, so exporting `" "` would have the two ends disagree about the same value. (The judgment seat's
    # `DIFFOX_JUDGMENT_MODEL` travelled the same way until the seat was deleted on 2026-11-23.)
    if (arm or "").strip():
        env[naming.name("ARM")] = arm.strip()
    # THE SPELLING THIS PROJECT WRITES. Readers take every spelling and writers produce
    # one (`diffox.naming`); this writer was still producing the retired one.
    env[naming.name("SERVICE_TIER")] = service_tier
    if lang is not None:
        env[naming.name("LANG")] = lang
    # NO LEVEL SINCE 2026-10-27: the service exports no
    # `DIFFOX_SENSITIVITY`, so a lite review resolved nothing to Orta (`calibrate/sensitivity.lite_tier`) and a selector arm
    # ran at its own threshold, until both engines went (2026-11-23, 2026-11-24). The CLI's `--sensitivity` and its reader
    # of the variable went on 2026-11-24.
    return env


def prepare_command(repo_root: str, base: str, head: str, *,
                    description_file: "str | None" = None,
                    spec_base: "str | None" = None,
                    pr_base: "str | None" = None) -> list[str]:
    """`diffox prepare`, with `--repo-root` ABSOLUTE — see the module docstring.

    THE AUTHOR'S WORDS ARRIVE AS A FILE AND NEVER AS AN ARGUMENT. A pull request body can
    be longer than Linux lets one argv string be (131,072 bytes, E2BIG), and cutting it to
    fit made the arm that ships read less than the arm that was measured — the divergence
    passing the words was meant to close — while leaving a cut text indistinguishable from
    a whole one. A file has no such limit, keeps the body out of `ps`, and cannot be read as
    a flag whatever the author typed. ABSOLUTE for `--repo-root`'s reason. `None` passes no
    words, and `prepare` falls back to the commit subjects.

    🔴 `spec_base` NAMES WHERE THE RULES ARE READ — at the commit it names, the base branch's tip
    — AND IT IS NEVER `base`'s MERGE BASE. On a later round `base` is the last reviewed head, on
    the pull request's own branch, and the rules read at its merge base with `head` are the
    branch's; on any round a fork point is a commit the author chose (`prepare.build_payload`'s
    docstring). `None` passes no flag, and `prepare` reads them at the merge base of `base` and
    `head`.

    `pr_base` NAMES THE PULL REQUEST'S BASE BRANCH FOR THE DIFF, a separate flag from the rules' one though the worker
    passes the same branch to both: on a later round `prepare` shows the pull request's own change from where it forks
    from that branch, in the files the push touched (`prepare.build_payload`'s docstring, its last paragraph). `None`
    passes no flag.
    """
    if not repo_root.startswith("/"):
        raise ValueError(
            f"--repo-root must be absolute, not {repo_root!r}: `prepare` writes it into "
            "the payload verbatim and every downstream consumer runs `git -C` on it"
        )
    argv = [
        "diffox", "prepare",
        "--repo-root", repo_root,
        "--base", base,
        "--head", head,
    ]
    if description_file is not None:
        if not description_file.startswith("/"):
            raise ValueError(
                f"--description-file must be absolute, not {description_file!r}: "
                "`prepare` resolves a relative one against its own working directory"
            )
        argv += ["--description-file", description_file]
    if spec_base is not None:
        argv += ["--spec-base", spec_base]
    if pr_base is not None:
        argv += ["--pr-base", pr_base]
    return argv


def review_command(*, capture: str, manifest: str, usage: str, calls: str) -> list[str]:
    """`diffox review`, reading the payload on stdin.

    `--format rdjson` because that is what the comment renderer consumes, and
    the four artifact paths because a worker that cannot say what a review recorded has a
    review it cannot price, resolve or explain — and `--calls` is the fourth because
    `--usage` reduces every attempt to a total, so a retry leaves no trace in it.

    NO `--lang` HERE, AND THAT IS THE POINT. The reader's language already reaches this
    subprocess as `<PREFIX>_LANG` in `engine_env` — `comment/i18n.speaking` reads it and
    `harness/cli` defaults `--lang` to it — so a flag built here would be a SECOND
    channel for one fact, which is the duplication CLAUDE.md calls the defect. The flag
    exists for an operator running the CLI by hand.
    """
    argv = [
        "diffox", "review",
        "--format", "rdjson",
        "--capture", capture,
        "--manifest", manifest,
        "--usage", usage,
        "--calls", calls,
    ]
    # NO `--board` SINCE 2026-11-23: the benchmark board's comment was asked for here until the board was deleted.
    return argv


#: Seconds the touch picture's step may take: writing the head's code files into a tree of its own
#: (`touch_tree_command`) and then `diffox touch` walking that tree, ONE budget for the two — the walk gets
#: what the tree left (`handler._start_touch`). The picture is the one optional part of a review, so the
#: figure is a choice about how long a comment may wait for it; a slower repository gets no picture, not a
#: later comment.
#:
#: AND IT IS RECORDED `late`, NOT `truncated`. This figure is handed to the command as its
#: `--budget` AND is the timeout the handler runs it under (`handler._start_touch`), so a walk
#: that reaches the end of its clock is killed at that moment and writes nothing: the row says
#: `late`. `truncated` with `cut: "clock"` is what the same walk writes when it is run by hand,
#: with nobody to kill it. The two are one number on purpose: a shorter `--budget` would let the
#: walk end first, and then the command's own alarm (`cli._TOUCH_GRACE_S` past its budget) would
#: come before this kill and turn a `late` into a death by signal.
#: THE FIGURE ITSELF IS `context.touch.DEFAULT_BUDGET_S`, which a bare `diffox touch` falls
#: back to as well. It was written out here and again in `harness.cli`, with a test holding
#: the two equal — two statements of one fact and a guard on their agreement, where one
#: statement needs no guard.
TOUCH_BUDGET_S = DEFAULT_BUDGET_S


def touch_command(repo_root: str, out: str, *, budget_s: int = TOUCH_BUDGET_S,
                  changed: Optional[str] = None) -> list[str]:
    """`diffox touch`, reading the prepared payload on stdin and writing the picture to `out`.

    `changed` IS THE FILE THAT NAMES THE PULL REQUEST'S CHANGED FILES (`--changed`), which the step writes
    from git's own answer (`touch_changed_command`). The service always passes it: a later round's payload
    names the files of the last push only, and the picture is the pull request's on every round.

    `repo_root` IS THE TREE THE STEP WROTE FOR ITSELF (`prepare_touch_tree`), the pull request's head — not the
    clone, whose worktree is the default branch.

    BOTH PATHS ABSOLUTE, for `prepare_command`'s reason: the child runs with the workspace as
    its working directory, and a relative `--out` would land wherever that is while the worker
    looks for it somewhere else — a picture that was drawn and never found reads exactly like
    a picture that was never drawn. `touch` refuses a relative `--root` on its own side too;
    the check here is so the mistake surfaces in the worker, before a process exists.
    """
    for flag, path in (("--root", repo_root), ("--out", out)) + ((("--changed", changed),) if changed is not None
                                                                 else ()):
        if not path.startswith("/"):
            raise ValueError(
                f"{flag} must be absolute, not {path!r}: `touch` resolves a relative path "
                "against its own working directory, not the worker's"
            )
    return (["diffox", "touch", "--root", repo_root, "--out", out, "--budget", str(budget_s)]
            + (["--changed", changed] if changed is not None else []))


#: The one line of the private git directory's `info/attributes`: every path, no end-of-line conversion, no
#: `$Id$` expansion, no filter, no re-encoding (`prepare_touch_tree` says what it is for).
_RAW_BLOBS = "* -text -ident -filter -working-tree-encoding\n"


def touch_tree_git_dir(into: str) -> str:
    """Where the private git directory of the tree at `into` lives: beside it, never in it (the walk reads
    every directory under `into` that is not a dot directory, and this is not the customer's)."""
    return into + ".git"


def _either_case(suffix: str) -> str:
    """`.py` as `.[pP][yY]`: a sparse pattern is matched case-sensitively and `_lang_for` lower-cases the suffix
    before it looks it up, so `Main.PY` is a file the index reads and has to be a file that is written."""
    return "".join(f"[{c.lower()}{c.upper()}]" if c.isalpha() else c for c in suffix)


def prepare_touch_tree(clone: str, into: str) -> None:
    """Lay out the empty tree `into` and its private git directory, ready for `touch_tree_command`.
    Files and directories only; no process is started. Raises `OSError` when it cannot write them.

    🔴 WHY THE STEP NEEDS A TREE OF ITS OWN. `clone_command` checks out the repository's DEFAULT branch, and
    `fetch_head_command` brings the pull request's head as a ref — nothing ever checks it out, because
    `prepare` reads git objects by sha and never needed a file. `diffox touch` reads FILES. Pointed at the
    clone it drew every picture from the default branch: a pull request that added or renamed a source file
    had none (the file was not there to read), and one into any other branch was drawn from a tree that was
    not its base either. Every measurement of the picture had been taken on an archive of the head.

    AND WHY IT IS NOT A CHECKOUT IN THE CLONE. The clone's worktree, its index and its `HEAD` belong to the
    review: the engine reads that directory while this step runs beside it. So the head's files are written
    somewhere else, by a git that is never told the clone is a repository at all. The private directory's
    ONLY link to the clone is `objects/info/alternates`, a path to its object store, which git reads and never
    writes. `HEAD`, the index, the configuration and the sparse patterns are this directory's own — there is
    no flag, no environment variable and no file in it through which this git could move the clone's.

    ONLY WHAT THE INDEX READS IS WRITTEN: one sparse pattern per suffix in `context.touch.CODE_SUFFIXES` (the
    index's own two tables, not a list kept here), in either case. A repository's images, data and lock files
    stay in the object store. SPARSE PATTERNS AND NOT PATHSPECS, which is the shape that was tried first:
    `git checkout <rev> -- ':(glob)**/*.py' ':(glob)**/*.go'` exits 1 and writes NOTHING when any one pathspec
    matches no file (`error: pathspec … did not match any file(s) known to git`, git 2.50, 2026-10-13), and
    hardly any repository has a file of every suffix. A pattern that matches nothing is not an error.

    THE CONFIGURATION IS WRITTEN HERE, IN THE PRIVATE DIRECTORY, rather than passed with `-c` or through
    `GIT_CONFIG_COUNT`: the command then begins `git read-tree`, which a reader of a journal can name, and its
    environment needs no variable with `KEY` in its name.
    """
    from diffox.context.touch import CODE_SUFFIXES  # noqa: PLC0415 - beside the budget it already reads

    for flag, path in (("the clone", clone), ("the tree", into)):
        if not path.startswith("/"):
            raise ValueError(f"{flag} must be an absolute path, not {path!r}")
    git_dir = pathlib.Path(touch_tree_git_dir(into))
    pathlib.Path(into).mkdir(parents=True, exist_ok=True)
    (git_dir / "info").mkdir(parents=True, exist_ok=True)
    (git_dir / "objects" / "info").mkdir(parents=True, exist_ok=True)
    (git_dir / "refs").mkdir(exist_ok=True)
    # A HEAD THAT NAMES A BRANCH NOBODY HAS: what makes this a git directory, and nothing to check out from.
    (git_dir / "HEAD").write_text("ref: refs/heads/none\n", encoding="utf-8")
    (git_dir / "config").write_text(
        "[core]\n\trepositoryformatversion = 0\n\tbare = false\n"
        "\tsparseCheckout = true\n\tsparseCheckoutCone = false\n", encoding="utf-8")
    (git_dir / "objects" / "info" / "alternates").write_text(
        str(pathlib.Path(clone) / ".git" / "objects") + "\n", encoding="utf-8")
    (git_dir / "info" / "sparse-checkout").write_text(
        "".join(f"*{_either_case(suffix)}\n" for suffix in sorted(CODE_SUFFIXES)), encoding="utf-8")
    # 🔴 THE TREE IS THE RAW BLOBS, WHATEVER THE REPOSITORY'S `.gitattributes` SAYS. No filter driver can run
    # (`touch_tree_env`), but git's own conversions need no driver: `working-tree-encoding=UTF-32 eol=crlf ident`
    # on a 22-byte file wrote 100 bytes into this tree (measured 2026-10-13). `prepare` reads blobs
    # (`git show <head>:<path>`), so the walk was reading something the review was not — a caller not drawn, on
    # a file the diff shows plainly. `info/attributes` is read before any `.gitattributes` in the tree, and
    # this one line unsets the four attributes that change a file's bytes on the way out.
    (git_dir / "info" / "attributes").write_text(_RAW_BLOBS, encoding="utf-8")


def touch_tree_command(rev: str) -> list[str]:
    """ONE git command: write the files of `rev` that the sparse patterns name into the tree
    `prepare_touch_tree` laid out. Where — the private git directory, the tree, the index — travels in
    `touch_tree_env`, so the argv is the same three words and a revision for every review.

    `read-tree -m -u` reads the revision's tree into the PRIVATE index and writes the files it selects; it
    moves no `HEAD` and makes no object. Verified on real git and held by a test: after it the clone's `HEAD`,
    its index (bytes and mtime), every file under its `.git` and its worktree are what they were.

    `rev` IS THE HEAD `prepare` WAS GIVEN, a full sha — the private directory has no refs to resolve a name
    with. Anything that is not hexadecimal (`_REVISION`) is refused before a process exists: an option, a range,
    a ref expression.
    """
    if not isinstance(rev, str) or _REVISION.fullmatch(rev) is None:
        raise ValueError(f"the revision must be a commit id, not {rev!r}")
    return ["git", "read-tree", "-m", "-u", rev]


#: A commit id as `git rev-parse` prints one: forty hexadecimal characters, or sixty-four in a SHA-256
#: repository. What the step's base is held to — it is that command's own answer.
COMMIT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")

#: What the step accepts for the revision it is HANDED (the pull request's head): hexadecimal and nothing else,
#: at least the four characters git takes for an abbreviation. GitHub sends the whole id; the bound is on the
#: alphabet, because that is what keeps a value from being an option, a range (`a..b`), a ref expression
#: (`HEAD~1`, `@{u}`) or a path — the private git directory has no refs to resolve any of those with.
_REVISION = re.compile(r"[0-9a-f]{4,64}")


def touch_base_command(base: str) -> list[str]:
    """The commit a base NAME stands for, asked of the clone: `git rev-parse --verify --quiet <base>^{commit}`.

    THE ONE THING THE STEP ASKS THE CLONE, AND IT IS A QUESTION. The private git directory has objects (through
    its alternates) and no refs, and the pull request's base is a name — `origin/<base branch>`, what the
    handler hands `prepare` on a first round — so the name is turned into a commit id where the name lives.
    `has_commit_command`'s own argv, for its reasons (`^{commit}` demands a commit; `--quiet` because a name
    that does not resolve is an answer); a builder of its own because this one is run without a credential
    (`touch_base_env`) and refuses a name git would read as an option.
    """
    if not base or base.startswith("-"):
        raise ValueError(f"the base must be a revision, not {base!r}")
    return has_commit_command(base)


def touch_base_env(clone: str, base_env: Optional[dict] = None) -> dict:
    """The environment of that question: `touch_env` — no credential — the clone's own git directory, and
    nothing it could write with.

    `GIT_DIR` names the clone, so the working directory stays the workspace like every other command of the
    step. `rev-parse` reads a ref and writes nothing; `GIT_OPTIONAL_LOCKS=0` says so to a git that might
    otherwise refresh something, and there is no system or user configuration and no prompt, as for the
    step's other git. Never `clone_env`: this git reaches no network.
    """
    if not clone.startswith("/"):
        raise ValueError(f"the clone must be an absolute path, not {clone!r}")
    return {**touch_env(base_env), "GIT_DIR": str(pathlib.Path(clone) / ".git"),
            "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_OPTIONAL_LOCKS": "0"}


def touch_changed_command(base: str, rev: str) -> list[str]:
    """ONE git command: which files the pull request changes, from its merge base to its head.

    `git diff --name-status -z --no-renames <base>...<rev>`, run in the step's PRIVATE git directory
    (`touch_tree_env`), which has the clone's objects and none of its refs — so both revisions are commit ids.
    THREE DOTS, WHICH IS WHAT `prepare` MEANS ON A FIRST ROUND: `harness/prepare._merge_base` resolves
    `merge-base(base, head)` and diffs from there, and `git diff A...B` is that diff. So the base branch's own
    commits since the fork are not the pull request's, whatever the base branch has done since.

    🔴 ON EVERY ROUND, AND NOT FROM THE PAYLOAD. A later round is an incremental review: `prepare` runs against
    the last reviewed head, so the payload's diff names the files of the last push. The picture's sentence says
    "this pull request" and "its changed source files", and a file the pull request changed in an earlier push
    is not outside it. One derivation for a first round and a later one.

    `--name-status -z`: one letter and one path per file, NUL-separated, a name never quoted.
    `--no-renames`: a rename is a deletion and an addition (`context.diff.name_status_changed_and_gone` reads
    it). A base commit this clone does not have — a base branch force-pushed away — is this command's own
    non-zero exit, and the step then draws nothing: never a picture of the push alone.
    """
    if not isinstance(base, str) or COMMIT_ID.fullmatch(base) is None:
        raise ValueError(f"the base must be a commit id, not {base!r}")
    if not isinstance(rev, str) or _REVISION.fullmatch(rev) is None:
        raise ValueError(f"the revision must be a commit id, not {rev!r}")
    return ["git", "diff", "--name-status", "-z", "--no-renames", f"{base}...{rev}"]


def touch_tree_env(into: str, base_env: Optional[dict] = None) -> dict:
    """The environment of the git that writes the step's tree: no credential, and no configuration but the
    private directory's own.

    `touch_env` AND EIGHT NAMES — never `clone_env`, which carries the installation's token as an
    `http.extraHeader` (`GIT_CONFIG_COUNT`): this git reaches no network and needs none. `GIT_DIR`,
    `GIT_WORK_TREE` and `GIT_INDEX_FILE` are the three places it may write, all under the workspace.
    `GIT_CONFIG_NOSYSTEM` and `GIT_CONFIG_GLOBAL=/dev/null` leave it no system or user configuration, so no
    filter driver — git-lfs among them — is defined for a customer's `.gitattributes` to invoke;
    `GIT_LFS_SKIP_SMUDGE` says the same to an lfs that is found anyway. `GIT_TERMINAL_PROMPT=0`: nothing here
    can ask a question. `GIT_OPTIONAL_LOCKS=0`: it takes no lock it does not need.
    """
    git_dir = touch_tree_git_dir(into)
    return {**touch_env(base_env),
            "GIT_DIR": git_dir, "GIT_WORK_TREE": into, "GIT_INDEX_FILE": str(pathlib.Path(git_dir) / "index"),
            "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_LFS_SKIP_SMUDGE": "1", "GIT_OPTIONAL_LOCKS": "0"}


#: The only variables `diffox touch` is given besides `PATH`. Locale and a temp directory are
#: what a Python child needs to decode a customer's file names and write a scratch file; a
#: home directory is where tools look for dotfiles they would otherwise not find.
_TOUCH_ENV_KEYS = ("HOME", "LANG", "LC_ALL", "TMPDIR")


def touch_env(base_env: Optional[dict] = None) -> dict:
    """The environment of the one child that reads a customer's files and calls nobody.

    BUILT UP FROM AN ALLOW-LIST, NEVER BY DELETING FROM THE PARENT'S. `engine_env` starts from
    a copy and adds keys; this child's safety is the opposite property, that nothing is
    inherited, and a deny-list passes whichever credential is invented next (the parent of
    this worker holds the database DSN, the App's private key and every provider key). The
    locale keys, a home and a temp directory come from `base_env` (the process's own
    environment when none is given) when it has them.

    🔴 `PATH` IS `_ENGINE_PATH`, ALWAYS — never the base's and never the process's. This
    function first took it from the inherited environment and fell back to `_ENGINE_PATH`
    only when there was none, which is the arrangement `_ENGINE_PATH` exists to end: the
    worker's inherited PATH finds `git` and does not find `diffox`, and three real
    deliveries died of exactly that before the other two builders derived theirs. This is
    the child run by the NAME `diffox`, so it is the one that most needs the directory the
    engine is installed in — and an inherited PATH is also a thing the parent holds that
    nobody here chose.
    """
    base = os.environ if base_env is None else base_env
    env = {"PATH": _ENGINE_PATH}
    for key in _TOUCH_ENV_KEYS:
        if key in base:
            env[key] = base[key]
    return env
