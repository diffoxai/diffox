"""The handler `diffox-worker --handler` points at: eight pieces, called in order.

EVERYTHING HARD IS SOMEWHERE ELSE. `identity` reads what a delivery is about, `appjwt`
buys a token, `pulls` resolves a head and asks whether it moved, `engine` decides how to
clone and spawn, `comment` renders and posts, `records` fills in the row. Each of those
was built and tested on its own; this module's whole job is the ORDER, and the order is
where the decisions that cannot live inside any one piece belong.

🔴 THE ORDER IS NOT ARBITRARY, AND TWO STEPS ARE PLACED AGAINST INTUITION:

  * THE FRESHNESS CHECK IS AFTER THE REVIEW AND BEFORE THE COMMENT, not at the start.
    Checking first would answer a question that goes stale during the minutes the review
    takes; checking last is what stops a comment describing a commit nobody is looking at
    any more. Design §6.4, and it is this service's problem rather than GitHub's because
    a queue worker has no `cancel-in-progress`.
  * THE ROW IS COMPLETED BEFORE THE COMMENT IS POSTED. A POST cannot be undone; a row can
    be written again. If the order were reversed, a crash between the two would leave a
    published comment with a row still saying the review never ran — and the outcome loop
    would then never resolve that comment to a finding.

WHY IT TAKES A CONNECTION. `worker.run_once` hands over the claim's OWN connection, so
the review's outcome and the delivery's settlement land in one transaction. A handler
that opened its own would let a crash between them record a review as both finished and
never started.

🔴 EVERY FAILURE HERE IS A `WorkerError`, WHICH IS A STATEMENT ABOUT SECRETS. `worker`
puts a `WorkerError`'s text into `last_error` and contributes only the CLASS NAME of
anything else, because that column is stored, read back and quoted. So a message raised
here has been looked at; it names a repository and a pull request and never a token, a
path inside the clone, or a driver's own words.
"""
from __future__ import annotations

import dataclasses
import functools
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import signal
import sys
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, NamedTuple, Optional

# `psycopg.errors.UndefinedTable` NAMED, the way `db.py`/`webhook.py` already catch a
# specific driver error rather than a bare `except` — `_admit`'s own brake needs this one
# by name (a table the box has not migrated yet, or a restore that lost it).
import psycopg

from diffox import fanout, pricing
from diffox.arms import reader_seat_of
from diffox.harness.prepare import EXIT_NOTHING_TO_REVIEW, describe
from diffox.harness.cli import KEY_REFUSAL_EXITS
from diffox.llm.client import KEY_NO_CREDIT, KEY_REFUSED
from diffox.service import diary, diary_jobs, engine, products, records, release_round, vault
from diffox.service.bill import Bill, CallLog, LateLedger
from diffox.service.settings import comment_v2, mapped_arm, one_block
from diffox.service.app import derived_identity
from diffox.service.comment import (
    CommentListingTruncated,
    delete_comment,
    edit_comment,
    existing_comment,
    nothing_to_say,
    post_pending,
    post_review,
    post_status,
    review_description,
    status_context,
    summary_markdown,
)
from diffox.comment import i18n
from diffox.comment import page as _page
from diffox.comment.summary import banner_failed
from diffox.comment.i18n import for_tenant, plural, t
from diffox.comment.untrusted import md_code, md_text
from diffox.service import github as github_api
from diffox.service.github import GitHubError
from diffox.service.identity import (
    ReviewTarget,
    follow_up_id,
    followed_head,
    hand_on_id,
    handed_on_head,
    target_from_body,
)
from diffox.service.pulls import HeadUnreadable, head_sha, moved, resolved, reviewable_now, words_now
from diffox.service.thumbs import read_one_finding
from diffox.service.verify import _field
from diffox.service.queue import Delivery, newer_push
from diffox.service.states import (
    AUTOMATIC_REVIEW_KINDS,
    DIARY_KINDS,
    KIND_CONSOLE_ASK,
    KIND_CONSOLE_CODE_SCAN,
    KIND_ADMIT,
    KIND_BASE_CHANGED,
    KIND_CAPPED_NOTICE,
    KIND_FOLLOW_HEAD,
    KIND_GREET,
    KIND_HAND_ON,
    KIND_MENTION_ULTRA,
    KIND_DIARY_SUMMARY,
    KIND_MERGE,
    KIND_NO_KEY_NOTICE,
    KIND_PUBLISH,
    KIND_REDRAW,
    KIND_RESOLVE,
    REVIEWED_KINDS,
    SCAN_KINDS,
    STATE_PENDING,
)
# 🔴 THE ALLOWLIST'S OWN CONSTANT AND NEVER A LITERAL. `_refuse_if_capped` re-reads
# `installations.status` to close the window a claim holds open, and a gate comparing
# against a string of its own would be searching a different set from the door that
# admitted the delivery — the defect `CLAUDE.md` records as found four times in one file
# family. No new dependency: `diffox.service.app` above already imports `webhook`.
from diffox.service.webhook import ALLOWED_STATUS, _moment
# THE ROUTER'S OWN PREDICATE for a pull request a dependency bot opened, asked again by a retarget's row before it
# promises the next push a review (`_base_changed_line`) — the same function, so the two cannot disagree.
from diffox.service.webhook import is_a_dependency_bot
from diffox.service.worker import WorkerError
# BOUND AT MODULE LEVEL, not imported inside `_translations`: the wiring is what
# a test has to be able to substitute, and a function-local import cannot be.
from diffox.service.comment import (  # noqa: E402
    InlineReviewNotPosted,
    existing_inline,
    post_inline_review,
)
from diffox.service import addressed as addressed_findings  # noqa: E402
from diffox.service.comment import post_notice as post_refusal_notice  # noqa: E402
from diffox.service.comment import react_to_comment as post_comment_reaction  # noqa: E402
from diffox.service.comment import react as post_reaction  # noqa: E402
from diffox.service.comment import supersede_summaries  # noqa: E402
from diffox.service.comment import minimize  # noqa: E402
from diffox.service.comment import Living, living_summary, retire_placeholder, rewrite_comment  # noqa: E402
from diffox.service.comment import LivingBlock, block_covers, block_stands_down, living_block  # noqa: E402
from diffox.service.comment import folded_under_block, old_blocks  # noqa: E402
from diffox.service import block  # noqa: E402
from diffox.service.comment import unreact as remove_reaction  # noqa: E402
from diffox.comment import reader_language
from diffox.translate.publish import translations_for


#: How long git gets to answer a QUESTION about a clone this process already holds — is this commit an
#: ancestor of that one. A lookup, not work: `_run`'s default below is the engine's own ceiling, and a
#: heading's word is not worth fifteen minutes of a paid review standing still.
_ANCESTRY_TIMEOUT_S = 60


def _run(argv: list[str], *, cwd: str, env: dict, stdin: Optional[str] = None,
         timeout: int = engine.TIMEOUT_S) -> subprocess.CompletedProcess:
    """One child process, with a timeout and no shell.

    NO `shell=True` ANYWHERE. Every argument here is built from a payload GitHub sent —
    a repository name, a branch, a SHA — and a shell would make quoting the only thing
    between that and execution. The argv form has no quoting to get wrong.

    🔴 A BINARY THAT IS NOT THERE IS SAID OUT LOUD. `FileNotFoundError` is not a
    `WorkerError`, so `worker._describe` writes its CLASS NAME to `last_error` and nothing
    else — correct, because an arbitrary exception's text has not been looked at, and
    useless when the arbitrary exception is this one. Two real deliveries died with a
    `last_error` reading exactly `FileNotFoundError` and the cause took half an hour to
    find: the venv's `bin` was not on the worker's PATH and `engine.prepare_command` names
    the engine bare.

    Only the FIRST TWO argv entries are named. They are this module's own constants —
    `git clone`, `diffox prepare` — while everything after them is a clone path or a
    ref out of a payload.
    """
    try:
        # Git and prepare both spawn children. Killing only their parent on a timeout
        # leaves those children downloading or writing into a workspace being removed.
        # The hosted worker is POSIX; one session lets cancellation stop the whole job.
        with subprocess.Popen(
            argv, cwd=cwd, env=env,
            stdin=subprocess.PIPE if stdin is not None else None,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            start_new_session=os.name == "posix",
        ) as child:
            try:
                stdout, stderr = child.communicate(stdin, timeout=timeout)
            except BaseException:
                try:
                    if os.name == "posix":
                        os.killpg(child.pid, signal.SIGKILL)
                    else:
                        child.kill()
                except ProcessLookupError:
                    pass  # it finished while cancellation was being delivered
                child.communicate()
                raise
            return subprocess.CompletedProcess(argv, child.returncode, stdout, stderr)
    except FileNotFoundError:
        # `subprocess` raises the same error for a missing EXECUTABLE and a missing
        # WORKING DIRECTORY, and those are two different operator actions. Which one it
        # was is answerable here and nowhere later, so it is answered here.
        what = "the working directory does not exist" if not pathlib.Path(cwd).is_dir() \
            else "no such executable on this worker's PATH"
        raise WorkerError(f"could not run `{' '.join(argv[:2])}`: {what}") from None


def _from_github(run, argv: list[str], *, target: ReviewTarget, cwd: str, env: dict,
                 afresh: Callable[[], None] = lambda: None) -> subprocess.CompletedProcess:
    """`run(argv)` for a clone or a fetch, and ONCE MORE on a new connection when the first has not finished in
    `engine.FIRST_TRY_S`. `afresh` takes away what the killed try left behind.

    BOTH TRIES TOGETHER GET `engine.TIMEOUT_S`, what one had: a repository that needs longer than the first try is
    cloned by the second, and a second that runs out raises as the only one did."""
    try:
        return run(argv, cwd=cwd, env=env, timeout=engine.FIRST_TRY_S)
    except subprocess.TimeoutExpired:
        print(f"diffox: {target.repo}#{target.pr}: `{' '.join(argv[:2])}` had not finished after "
              f"{engine.FIRST_TRY_S}s and is started again on a new connection", file=sys.stderr)
        afresh()
        return run(argv, cwd=cwd, env=env, timeout=engine.TIMEOUT_S - engine.FIRST_TRY_S)


#: The two events a person types `@diffoxai` into: the pull request's conversation, and a
#: reply under one of our findings. Both are a person ASKING — never paused, and answered
#: first with 👀 on the very comment, so the asker sees "seen" within seconds while the
#: review takes its minutes.
MENTION_EVENTS = ("issue_comment", "pull_request_review_comment")


def _acknowledge_mention(delivery: Delivery, target: ReviewTarget, *, token: str,
                         react_comment) -> Optional[int]:
    """👀 on the comment that asked. Returns the reaction id, or `None`.

    CALL IT ONLY ON A BODY `target_from_body` ACCEPTED — that is the precondition, and
    writing "nothing here raises" without it was an over-promise this function cannot
    keep. `json.loads` is unguarded and `.get` is called on what it returns, both of which
    a caller can break by handing over bytes identity never accepted. Under the
    precondition the promise does hold, and it is the one that matters: an acknowledgement
    is not worth a review, so a comment id the body does not carry, or a GitHub refusal,
    is a journal line and the review goes on.

    THE SECOND ABSORB IS DELIBERATE and it is not the seam's absorb repeated for comfort.
    `react_to_comment` catches the same two classes one layer down, but this call sits IN
    FRONT OF a paid review, before the clone: a raise here is a `WorkerError`, and the
    delivery is handed out again — five times, each time a fresh review nobody asked
    twice for. That is the measured shape of "every new line in front of `post` can buy
    the review twice", and an emoji is not worth one review, let alone five. So the cost
    of the redundancy is one `except` clause and the cost of trusting the seam is paid in
    dollars, which is why the two are not weighed the same.
    """
    # ONE GUARD, AND THE LINE BETWEEN IT AND THE DEAD BRANCH IS MEASURED. The function
    # that read these same bytes is `identity.target_from_body`, at the top of `review` —
    # NOT `resolved`, which takes an already-parsed target and a token and never sees the
    # body, so naming it here would send an auditor to the wrong module. `not json at
    # all`, and `123`, `[]`, `"x"`, `null` and a list of mappings all come back `None`
    # from `target_from_body` and are refused before this function runs — checked by
    # calling it with each, and asserted from the other side by the test below. So neither
    # a `try` around the parse nor an `isinstance` on the payload can be entered, and a
    # guard no input reaches is the `int()` cast this branch already deleted once, in
    # statement form.
    #
    # THE GUARANTEE STOPS AT THE TOP LEVEL, which is the whole reason one guard stays.
    # Identity walks `issue`/`pull_request` and never looks at `comment`, so a body whose
    # `comment` is a string or a list resolves fine and then raises `AttributeError` on a
    # `.get` chain — in front of the clone, which is five paid reviews for one malformed
    # field. Asked as a question rather than caught as an exception: a `comment` that is
    # not a mapping is a shape, not an error.
    comment = json.loads(delivery.body).get("comment")
    comment_id = comment.get("id") if isinstance(comment, dict) else None
    if type(comment_id) is not int:
        print(f"diffox: mention on {target.repo}#{target.pr} carries no comment id; "
              f"nothing to mark seen", file=sys.stderr)
        return None
    try:
        return react_comment(target, comment_id, "eyes",
                             review_comment=(delivery.event == "pull_request_review_comment"),
                             token=token)
    except (GitHubError, OSError) as exc:
        print(f"diffox: mention on {target.repo}#{target.pr} not marked seen — {exc}",
              file=sys.stderr)
        return None


def _untick(delivery: Delivery, target: ReviewTarget, *, token: str) -> None:
    """A ticked box (spec 2026-11-02, R6; `webhook._box_route`) drawn empty again AS THE ROUND IT ASKED FOR STARTS, so a
    tick is an ask once whatever the round does next — a round over the summary's own commit ends at the duplicate
    guard and writes nothing that would redraw it. The only `edited` comment that routes is a tick, so
    the action is the whole test. RAISES NOTHING, `_acknowledge_mention`'s rule and for its reason: this sits in front
    of a paid review, and a box is not worth one."""
    try:
        payload = json.loads(delivery.body)
        comment_id = (payload.get("comment") or {}).get("id")
        if payload.get("action") != "edited" or type(comment_id) is not int:
            return
        rewrite_comment(target, comment_id, lambda body, _sha: _page.unticked(body), token=token)
    except Exception as exc:  # noqa: BLE001 - see above
        print(f"diffox: the ticked box on {target.repo}#{target.pr} is left ticked ({type(exc).__name__}: {exc})",
              file=sys.stderr)


def review(
    conn: Any,
    delivery: Delivery,
    *,
    settings: Any,
    google_api_key: str,
    openrouter_api_key: "str | None" = None,
    anthropic_api_key: "str | None" = None,
    # THE BACKUP ANTHROPIC KEY (`llm/envfile.ANTHROPIC_KEYS`), on every road the key above
    # takes and under its gate; `None` is no backup, and every call behaves as before one.
    anthropic_backup_key: "str | None" = None,
    # THE INSTALLATION'S OWN KEY (`_own_key`), asked by `_review_in` at the first line of a review that
    # needs a key, and so never by a delivery that ends before one. Where it answers a key, that key
    # takes the place of the first key above for every model call of this review, and NO backup rides
    # with it. `None`, the parameter or its answer, is a review on the keys above, as before there
    # was such a thing.
    own_key_for: "Callable[[Any, int], str | None] | None" = None,
    token_for: Callable[[int], str],
    workspace: Optional[str] = None,
    run: Callable[..., subprocess.CompletedProcess] = _run,
    post: Callable[..., int] = post_review,
    # Injected like `post`, and for the same reason: a test must be able to see the row
    # written without reaching GitHub.
    status: Callable[..., None] = post_status,
    existing: Callable[..., Optional[int]] = existing_comment,
    bot_id_for: Optional[Callable[[int], Optional[int]]] = None,
    # The App's own handle, as a CALLABLE for `bot_id_for`'s reason: resolving it is a
    # GitHub round trip, and the paused label is the only caller that needs it.
    mention_for: Optional[Callable[[], Optional[str]]] = None,
    # Injected like `status`, and for the same reason: the 👀 and the 👍 are GitHub
    # calls a test must be able to see without reaching GitHub — and unlike the
    # placeholder they are not wrapped in a catch-all, so the seam has to be here.
    react: Callable[..., Optional[int]] = post_reaction,
    unreact: Callable[..., bool] = remove_reaction,
    # The 👀 on the COMMENT that asked (`MENTION_EVENTS`), left before anything is cloned.
    # Injected for `react`'s reason.
    react_comment: Callable[..., Optional[int]] = post_comment_reaction,
    # The refusal notice — capped, out of money, paused — said in the thread. Injected
    # for the reactions' reason.
    notice: Callable[..., Optional[int]] = post_refusal_notice,
    # The re-review's word on the findings before it (`service/addressed`). Injected for
    # the reactions' reason.
    addressed: Callable[..., dict] = addressed_findings.settle,
    # The earlier summaries folded under the one this review posts. Injected for the
    # reactions' reason.
    supersede: Callable[..., int] = supersede_summaries,
    # Reading the pull request's one summary comment before a later round writes into it. Injected
    # for the reactions' reason.
    living: Callable[..., "Optional[Living]"] = living_summary,
    # Reading the pull request's review block from GitHub for the duplicate guard, and only for a repository inside
    # `DIFFOX_ONE_BLOCK_REPOS` (`_block_for_the_guard`). Injected for the reactions' reason.
    found_block: Callable[..., "Optional[LivingBlock]"] = living_block,
    # Putting the round's summary and findings into the pull request's review block, for a repository inside
    # `DIFFOX_ONE_BLOCK_REPOS` (`_publish_in_block`). Injected for `post`'s reason: it reaches GitHub.
    publish_block: Callable[..., "block.BlockResult"] = block.publish,
    # The read of the pull request's earlier findings, before the post (`service/addressed`). Injected for the
    # reactions' reason. Its twin after the post, which rewrote earlier review blocks' headings, is gone: a block's
    # body is written once as a fact and never rewritten (`_review_body`, 2026-10-14).
    judge: Callable[..., "addressed_findings.Judged"] = addressed_findings.judge,
) -> Optional[int]:
    """Review one delivery. Returns the comment id — for a repository inside `DIFFOX_ONE_BLOCK_REPOS` whose round went
    into the review block, that review's number (`_publish_in_block`) — or `None` when nothing was posted.

    `None` IS AN OUTCOME AND NOT A FAILURE. A head that moved while the review ran is the
    system working: the delivery is done, no comment is owed, and raising would send it
    back to `pending` to be reviewed again against the same moved head.
    """
    target = target_from_body(delivery.event, delivery.body)
    if target is None:
        raise WorkerError(
            f"delivery {delivery.delivery_id} names no reviewable pull request; the "
            "front door queued a body this handler cannot read as one"
        )

    # 🔴 WORK THAT IS NOT A REVIEW MUST NOT REACH THIS FUNCTION, AND REFUSING IS NOT THE
    # SAME AS HANDLING IT. `review_delivery` dispatches on `kind` BEFORE it builds anything
    # the model needs — see there for why that order matters. This is the loud floor under
    # that: a caller that gets it wrong is told, rather than being handed a clone and a
    # bill.
    #
    # BY THE KINDS IT REVIEWS, NOT BY THE ONES IT REFUSES (`states.REVIEWED_KINDS`): a list of
    # refusals names only the kinds this code knows, and `review_delivery` hands this function
    # every kind it does not route — so a kind added after this code, met here after a
    # rollback, would be reviewed and charged (`states.KIND_BASE_CHANGED` was that kind).
    if getattr(delivery, "kind", None) not in REVIEWED_KINDS:
        raise WorkerError(
            f"delivery {delivery.delivery_id} is a {delivery.kind} and `review` reviews; "
            "it is `review_delivery` that routes them, and a kind it does not route is "
            "not a review"
        )

    # A FOLLOW-UP REVIEWS THE HEAD ITS ID NAMES, NOT THE ONE ITS BODY NAMES: the body is the
    # moved delivery's, and what it says about the pull request describes the commit that is
    # gone (`_hand_on`). So the size is dropped — the placeholder says none rather than the
    # wrong one — and so is the base, which `resolved` below reads from GitHub: a head from
    # one read and a base from an older one are two halves of one diff from two values, and a
    # stacked pull request is retargeted in exactly the minutes a rebase is force-pushed.
    if getattr(delivery, "kind", None) == KIND_FOLLOW_HEAD:
        head = followed_head(delivery.delivery_id, target)
        if head is None:
            raise WorkerError(
                f"delivery {delivery.delivery_id} was queued to follow a head and its id does "
                f"not name installation {target.installation_id}'s {target.repo}#{target.pr}, "
                "the pull request its body names"
            )
        target = dataclasses.replace(target, head_sha=head, base_ref=None, changed_files=None,
                                     additions=None, deletions=None)

    token = token_for(target.installation_id)
    # ONLY THE NEWEST PUSH IS REVIEWED — asked before the identity's GitHub call, the 👀
    # and everything `_review_in` files, labels and clones, so a push a newer one stands in for ends having
    # touched its own row and its own commit's status and nothing else (`_superseded`).
    if getattr(delivery, "kind", None) in AUTOMATIC_REVIEW_KINDS and _superseded(
            conn, delivery, target, token=token, settings=settings, status=status):
        return None
    # 🔴 THE IDENTITY IS DERIVED FROM THE TARGET THIS FUNCTION RESOLVED, and that is why
    # it arrives as a CALLABLE rather than a value. The caller needs the installation id
    # to find it, and the only honest source of that id is the target — so a caller
    # holding a value would have had to parse the body a second time to get one, which is
    # two derivations of one fact with nothing comparing them. CLAUDE.md: two halves of
    # one operation must come from one resolved value — even though the second parse
    # would have been pure, which is what an earlier comment here argued made it safe.
    bot_id = bot_id_for(target.installation_id) if bot_id_for is not None else None
    # A mention names a pull request and no commit. Resolving is a GitHub call the front
    # door is forbidden to make inside its ten seconds, so it happens here.
    target = resolved(target, token=token)
    if delivery.event in MENTION_EVENTS:
        _acknowledge_mention(delivery, target, token=token, react_comment=react_comment)
        _untick(delivery, target, token=token)

    # THE PRODUCT THE COMMENT NAMED — `@diffoxai ultra review` — READ FROM THE KIND AND NEVER FROM THE
    # COMMENT. The front door parsed the comment with the App's handle in hand and wrote what it decided
    # (`states.KIND_MENTION_ULTRA`); this process may hold no handle at all (`_our_mention`), and a second
    # reading of the same bytes that came out "plain" would run the lesser product without a word.
    #
    # AND WHERE IT CANNOT BE ASKED FOR, THAT IS SAID BEFORE THIS HANDOUT FILES ANYTHING (`products.refusal`):
    # one reply in the conversation, and no `reviews` row, status, clone or engine run of its own. After the
    # 👀 above, so the asker has seen "seen" either way. What an EARLIER handout of the same delivery left
    # is ended there too — `_refuse_the_command` says which.
    #
    # BEFORE `_review_in`'S OWN GATES AS WELL — the standing, the key, the caps — AND THAT IS A DECISION:
    # each of those lives behind the row `_review_in` files first, and a refusal that filed a row to be asked
    # them would leave one for a review nobody accepted. So an installation that also stores no key hears
    # "ultra is unavailable" here and learns about the key from its next plain mention; and in the moment
    # between an operator blocking an account and this worker noticing, the line is one more thing written to
    # that pull request, as the 👀 above already is.
    command = products.ULTRA if getattr(delivery, "kind", None) == KIND_MENTION_ULTRA else None
    refused = products.refusal(command=command, mapped=mapped_arm(settings, target.repo),
                               ultra_selectable=settings.ultra_selectable)
    if refused is not None:
        return _refuse_the_command(conn, delivery, target, token=token, refused=refused, settings=settings,
                                   status=status, command=command,
                                   mention=mention_for() if mention_for is not None else None,
                                   bot_id=bot_id, find=found_block, living=living)

    root = workspace or tempfile.mkdtemp(prefix="diffox-")
    # SET JUST BEFORE THIS FUNCTION REMOVES `root`, AND ONLY WHEN THE ROOT IS ITS OWN TO REMOVE (the `finally`
    # below says who reads it and why). A workspace that was handed in is the caller's, and nobody here removes
    # it — not this function and not the thread that reads the flag.
    removing = threading.Event() if workspace is None else None
    # WHAT THE REVIEW HAS PUT ON THE PULL REQUEST SO FAR. `_review_in` owns the
    # placeholder and this caller owns the failure path, so the id has to cross that
    # line for the surface to be closed — see the `except` below.
    surface: dict = {}
    try:
        # 🔴 `own_key_for` IS HANDED ON AND NOT CALLED HERE. `_review_in` asks it where the review first needs a
        # key, which is inside this `try` (so a stored key that cannot be opened is a review that died, and the
        # `except` below tells the pull request so) and after every ending that spends nothing (so a delivery on
        # a head that already carries its review asks nobody, and cannot fail on a key it would never have used).
        return _review_in(conn, delivery, target, token=token, settings=settings,
                          google_api_key=google_api_key,
                          openrouter_api_key=openrouter_api_key,
                          anthropic_api_key=anthropic_api_key,
                          anthropic_backup_key=anthropic_backup_key,
                          own_key_for=own_key_for,
                          root=root, run=run, post=post,
                          status=status, existing=existing, bot_id=bot_id,
                          react=react, unreact=unreact, notice=notice,
                          addressed=addressed, supersede=supersede,
                          living=living, found_block=found_block, publish_block=publish_block, judge=judge,
                          surface=surface, token_for=token_for,
                          mention=mention_for() if mention_for is not None else None,
                          command=command, removing=removing)
    except HeadMovedDuringReview:
        # 🔴 A DECISION, NOT A FAILURE, AND THE SUITE CAUGHT ME COLLAPSING THEM. This
        # exception is control flow: its own docstring says `review_delivery` catches it
        # and turns it into a clean finish, and `_label_moved` has ALREADY put the right
        # words on the check by the time it is raised. Labelling it `error` would both
        # lie about what happened and overwrite the true label with the lie — the exact
        # "capped is not broken" distinction the rest of this file exists to hold.
        raise
    except Exception:
        # THE CHECK IS ENDED AND THE EXCEPTION IS RE-RAISED, in that order and both of
        # them. `worker.run_once` is what settles the delivery and writes the traceback,
        # so swallowing here would trade a spinning check for a review the record calls
        # done — a worse ending than the one being fixed.
        #
        # 🔴 THE LANGUAGE COMES OFF `surface`, AND `lang=None` WAS NOT A DECISION. The
        # comment here USED to say `lang=None` meant "the deployment's language"; it does
        # not — `t(key, None)` falls through to `i18n.DEFAULT`, which is Turkish, so every
        # non-Turkish installation whose review crashed read `incelenmedi — bizim
        # tarafımızda bir şey ters gitti` in its merge box. The sentence one line below,
        # on the placeholder, was fixed on 2026-09-04 and the label beside it was not.
        #
        # NOT A QUERY, for the reason that comment gave and that still holds: `conn` is the
        # transaction whose failure may BE the exception being handled, and an error path
        # that depends on the thing that just broke is not an error path. `_review_in`
        # writes the resolved language onto `surface` as soon as it has one, which is what
        # `_end_the_surface` already reads — one value, both halves of the same ending.
        # `for_tenant` and not `resolve`: an absent one is English, never this process's.
        # 🔴 ITS OWN TOKEN, BECAUSE THE ONE IN SCOPE HERE IS THE PRE-ENGINE ONE. The
        # refresh inside `_review_in` rebinds that function's local; this frame still
        # holds what `token_for` answered before the clone — and the incident class this
        # whole path was written for is a 401 twenty minutes into a review. So the two
        # calls that END the surface would fail exactly when they are needed most,
        # leaving the check spinning and the placeholder claiming a review is running.
        if token_for is not None:
            try:
                token = token_for(target.installation_id)
            except Exception as exc:  # noqa: BLE001 - a label may not replace the cause
                print(f"diffox: could not refresh the token to end the surface for "
                      f"{target.repo}#{target.pr} ({type(exc).__name__}: {exc})",
                      file=sys.stderr)
        # AND TO THE ROW THIS REVIEW WAS WRITING: a command's review of a commit that failed must not label
        # the commit's own row `not reviewed` (`_bound_to`; `surface` carries which, for the reason it
        # carries the language).
        _label_failed(target, token=token, status=_bound_to(status, (surface or {}).get("upgrade")),
                      lang=for_tenant((surface or {}).get("lang")))
        # 🔴 AND THE PLACEHOLDER, WHICH IS THE SURFACE A READER ACTUALLY LOOKS AT. The
        # commit status ends here; the comment saying "🔍 Reviewing…" did not, so a failed
        # review left the pull request itself claiming one was still running — forever.
        # The `moved` path resolves both and its comment says why in exactly these words:
        # "without this the ONE outcome that posts nothing is also the one that leaves the
        # surface stuck." This is the other such outcome.
        _end_the_surface(target, surface, token=token, unreact=unreact)
        raise
    finally:
        if workspace is None:
            # The clone holds a customer's source. It is removed whatever happened,
            # including on the signal paths `worker.run_once` re-raises.
            #
            # 🔴 AND THE FLAG FIRST, BECAUSE ONE CHILD CAN STILL BE WRITING INTO IT. The endings that leave
            # before the post do not wait for the touch picture's step (`_start_touch`), so its child may be
            # alive here, and it lands its result in this directory by rename. `rmtree` lists the top level
            # once and then spends its time inside the clone: a file that lands in that window is in no
            # listing, the final `rmdir` fails on a directory that is not empty, `ignore_errors` says nothing,
            # and a `/tmp/diffox-*/touch.json` naming a customer's files and symbols stays on the box. So the
            # step's own thread removes the root AGAIN once its child is gone, if it finds this flag set — and
            # the flag is set BEFORE the listing, so whichever of the two comes second sees the file: the
            # thread first, and the file is in this removal's listing; this removal first, and the thread
            # removes what the child left. No wait and no kill: an ending that owes nothing is not held.
            if removing is not None:
                removing.set()
            shutil.rmtree(root, ignore_errors=True)


def _take_down(target: ReviewTarget, where: "block.Where", *, page_head: bool, ending: "str | None", lang,
               token: str) -> None:
    """The reviewing banner over the summary `where` holds, taken down with `ending`'s sentence (`failed`, `gave_up`) or
    none — `block.end_banner` for the one-block page, and for the redrawn comment (`page_head`, spec 2026-11-02) the
    summary's own head put back with that sentence under its headline (`page.searching_down`). ONE PLACE FOR BOTH
    ENDINGS THAT TAKE IT DOWN, the round's own (`_Banners.down`) and the failure a frame above (`_end_the_surface`):
    written twice, a failed round would take a searching head down one way and a given-up one another. RAISES what
    either raised; both callers absorb it."""
    if page_head:
        rewrite_comment(target, where.id, lambda body, sha: _page.searching_down(
            body, ending_line=banner_failed(sha, ending, lang) if ending and sha else None),
            token=token)
    else:
        block.end_banner(target, where, ending=ending, lang=lang, token=token)


def _end_the_surface(target: ReviewTarget, surface: "dict | None", *, token,
                     unreact: Callable[..., bool] = remove_reaction) -> None:
    """Turn the "🔍 Reviewing…" placeholder into what happened, in the INSTALLATION'S
    language: whose fault it was and what happens next.

    🔴 `t(key, None)` IS NOT ENGLISH. It falls through to `i18n.DEFAULT`, which is Turkish
    — this repository's own language and the right answer for its CLI, and the wrong one
    for a stranger's pull request. So the ONE customer-facing sentence on the path where a
    paid review failed came out in a language nobody chose, for every English
    installation, on the surface least likely to be reported. `for_tenant` is the rule
    (absent, or a language with no table, is English) and `_review_in` records the
    resolved value on `surface` beside the placeholder id, because this path runs one
    frame above and cannot read the installation's row.

    BEST EFFORT, like the label beside it: the review has already failed and a second
    failure here must not replace the cause.

    AND THE BANNER, WHERE THE ROUND PUT ONE UP INSTEAD OF A PLACEHOLDER (one-review-block B3, B7): `surface["banner"]`
    names the summary it stands over, for this function's reason — this runs a frame above `_review_in` — and the
    reviewing banner is replaced by the failure's, which says the findings under it are still for the commit they
    were written for. Read off `surface` and nothing else: `conn` may be what failed.

    NOTHING ABOUT MONEY: nothing is charged (cleanup 8d of the own-key program; `summary.failed_body`).
    """
    # THE EYES COME OFF ON THIS PATH TOO: a 👀 left on a failed review says "working"
    # about a review that stopped. Best effort, like everything else here.
    _settle_reactions(target, surface, token=token, clean=False, react=None,
                      unreact=unreact)
    banner_at = (surface or {}).pop("banner", None)
    page_head = bool((surface or {}).pop("page_head", False))
    if banner_at is not None:
        try:
            _take_down(target, banner_at, page_head=page_head, ending="failed", lang=(surface or {}).get("lang"),
                       token=token)
        except Exception as exc:  # noqa: BLE001 - see the docstring
            print(f"diffox: the banner over {target.repo}#{target.pr}'s summary is left unresolved "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)
    pending_id = (surface or {}).get("pending_id")
    if pending_id is None:
        return
    try:
        from diffox.comment.summary import failed_body  # noqa: PLC0415
        from diffox.service.queue import MAX_ATTEMPTS  # noqa: PLC0415

        edit_comment(target, pending_id,
                     failed_body(lang=(surface or {}).get("lang"), attempts=MAX_ATTEMPTS),
                     token=token)
    except Exception as exc:  # noqa: BLE001 - see the docstring
        print(f"diffox: placeholder left unresolved for {target.repo}#"
              f"{target.pr} ({type(exc).__name__}: {exc})", file=sys.stderr)


def _give_up(conn, target: ReviewTarget, *, review_id: str, token, status,
            lang: "str | None", why: str, paid: bool, retry: "str | None" = None,
            push: bool = True, banner: "Callable[..., None] | None" = None) -> None:
    """End a delivery that will publish nothing, `paid` or not: the check closes and
    the placeholder stops promising a retry either way. `paid` is whether the engine already
    spent on it; nothing is charged either way (cleanup 8d of the own-key program).

    🔴 PAID FOR, NOT FINISHED, AND THIS FILE KEEPS THOSE APART EVERYWHERE ELSE.
    `already_paid_for` reads `completed OR EXISTS(engine_runs)` and its own comment says
    why: "Completed says a review FINISHED; an engine run says the money LEFT. Two
    facts." The engine-timeout caller below reaches this with only the second one true,
    so a docstring and a journal line saying "was reviewed" would tell an operator a
    finished review had been thrown away and send a later auditor looking for an
    artifact that was never written. What every PAID caller shares is the money, so
    that is what is said.

    🔴 `paid=False` IS THE OTHER HALF, AND IT NEVER REACHED THE MONEY AT ALL. A
    `TimeoutExpired` from `git clone` or `git fetch` reaches here before
    `reserve_engine_run` ever ran, so `already_paid_for` is `False` — `records.settle` is told
    `timed_out` rather than `already_paid`. Left uncaught, this is the defect the settlement exists to name: `_run`
    catches only `FileNotFoundError`, so the `TimeoutExpired` reached
    `worker.run_once`, which returned the delivery to `pending`, and `MAX_ATTEMPTS`
    bought `MAX_ATTEMPTS - 1` more full clones of a repository that will time out
    again the same way (dev @ adf67234).

    🔴 ONE ENDING, AND EVERY GATE THAT CAN REFUSE A PAID DELIVERY NEEDS IT. This was
    written once, inline, behind `delivery.attempts > 2` — so an attempt-2 delivery
    refused by the auto-pause, by the gate or by the day's cap `return`ed "done"
    with the row saying an ordinary ending and the placeholder still promising a retry.
    Worse for the pull-request ceiling, whose branch sits ABOVE that guard and therefore
    never reached this ending at ANY attempt number. It is named by
    the branch and not by a line distance: the first version of this said "32 lines
    above", which was already stale in its own diff. Measured causes for the failed first
    attempt: a 401 twenty minutes in (2026-09-01), the NUL byte (2026-09-06), "cost money
    twice in one afternoon" (2026-08-26).

    THE GATES ARE NOT WIDENED, THE ENDING IS. Letting a paid delivery through a gate would
    run the engine a second time, which is the defect the guard above exists to stop —
    `test_A_SECOND_RETRY_DOES_NOT_PAY_FOR_THE_REVIEW_AGAIN`. What changes is what a
    refusal LEAVES BEHIND, and CLAUDE.md's rule about a derivation written by hand in
    several places is why it is a function rather than a copy per gate.

    ON THE PAID PATH, `already_paid` IS THE SETTLEMENT WHATEVER GATE FIRED, because it
    is the one that is true there: the row is being ended by the spend and not by the
    ceiling that noticed. A row reading `paused` beside a completed review told the panel
    that a review nobody ran had been declined. `paid=False` settles `timed_out` instead.

    THE SETTLEMENT FIRST; every step after it is best effort and journaled, because a review
    that already failed must not fail again over its own epitaph. (The money went back first
    on the paid path, `records.refund`, until nothing was charged: cleanup 8d of the own-key
    program.)

    `retry` AND `push` ARE WHAT THE NOTE MAY PROMISE (`summary.gave_up_body`): the command that asks for
    this review again (`_retry_command`), and whether a later push is reviewed. Each caller says what is true
    of ITS ending and the note names nothing else. Which ending says what is not listed here, where a list of
    call sites would be wrong the day one is added.

    `banner` IS THE PLACEHOLDER'S TWIN FOR A REPOSITORY INSIDE THE SWITCH (`_Banners.down`, one-review-block B7): the
    reviewing banner this round put up — or one a round left when its worker died, which the record cannot name and
    the page can — is replaced by the give-up's. `None` is outside the switch, and nothing is asked.

    THE PLACEHOLDER SAYS NOTHING ABOUT MONEY (`summary.gave_up_body`): nothing is charged.
    """
    if paid:
        print(f"diffox: {target.repo}#{target.pr} paid for an engine run that will not "
              f"be published; {why}", file=sys.stderr)
    else:
        print(f"diffox: {target.repo}#{target.pr} never reached the engine; {why}",
              file=sys.stderr)
    records.settle(conn, review_id, "already_paid" if paid else "timed_out")
    _label_failed(target, token=token, status=status, lang=lang)
    pending_id = records.recorded_comment_id(conn, review_id)
    if pending_id is not None:
        try:
            from diffox.comment.summary import gave_up_body  # noqa: PLC0415
            edit_comment(target, pending_id, gave_up_body(lang=lang, retry=retry, push=push), token=token)
        except Exception as exc:  # noqa: BLE001 - see above
            print(f"diffox: placeholder left promising a retry for {target.repo}#"
                  f"{target.pr} ({type(exc).__name__}: {exc})", file=sys.stderr)
    if banner is not None:
        banner(token, ending="gave_up")


def _give_up_paid(conn, target: ReviewTarget, *, review_id: str, token, status,
                  lang: "str | None", why: str, retry: "str | None" = None,
                  push: bool = True, banner: "Callable[..., None] | None" = None) -> None:
    """`_give_up`, pinned to `paid=True` — every existing call site reaches a delivery
    whose engine already spent the money, and this keeps every one of them unchanged."""
    _give_up(conn, target, review_id=review_id, token=token, status=status, lang=lang,
             why=why, paid=True, retry=retry, push=push, banner=banner)


def _retry_command(mention: "str | None", command: "str | None") -> "str | None":
    """The words that ask for THIS review again, or `None` when the App's handle could not be read.

    `command` IS THE PRODUCT A COMMAND NAMED (`products.ULTRA`), `None` for a commit's own review. A review
    `@handle ultra review` bought is not tried again by `@handle review`: that asks for the commit's own
    review, which is another row — published already, so nothing runs, or not, so the lesser product runs.
    The spelling is `x.ultra_hint`'s and `webhook`'s: the handle, the product's word, `review`."""
    if not mention:
        return None
    return f"{mention} {command} review" if command else f"{mention} review"


def _earlier_findings(conn: Any, target: ReviewTarget, diagnostics: "list | None", *, token: str,
                      judge, changed_texts: bool = False, at_head: bool = False,
                      keep_files: bool = False, closed: bool = False) -> "addressed_findings.Judged | None":
    """What this head did to the pull request's earlier inline findings, read BEFORE the summary is posted —
    or `None`, which the summary draws as no earlier rows at all.

    BEFORE THE POST, because the summary is what lists the earlier findings still open, by their titles (`texts`),
    and counts the ones whose lines changed; the line appended to those, which writes, stays after it. UNDER A
    SAVEPOINT, ABSORBED, AND TIME-BUDGETED: this is a paid review's path, and rows about earlier findings are not
    worth the review. The budget (`addressed.EARLIER_BUDGET_S`) is checked between findings and its clock starts
    before the thread listing; a request already in flight is bounded by `github.request`'s own socket timeout and
    not by the budget. `None` AND NOT AN EMPTY ANSWER on failure, for `_rounds_before`'s reason — an empty answer
    says "nothing is open".

    THIS ROUND'S OWN FINGERPRINTS GO WITH IT: a finding found again is current, and the earlier rows and the line
    are both about what is not. A FINDING THE ENGINE FOUND AGAIN AND THIS ROUND HELD is not among `diagnostics`
    here, so it is judged as an earlier one — told if its lines changed, listed if they stand. Both are true of
    the comment a reader was shown.

    `changed_texts` reads the titles of the ones whose lines changed too, for a review block's struck rows
    (`_changed_rows`) — asked only where a block can be published into, so nothing else reads more than it did.

    `at_head` judges the comments another round recorded at this very head too (`addressed.judge`'s `at_head`), behind
    the same gate: a review bought by command of a commit whose own review wrote the block is a round like any other
    (one-review-block B9), and that block's comments are open on this head — listed, kept on an edit, re-posted on a
    move — and not "earlier" findings nobody judged.

    `closed` reads what the redrawn comment needs of a finding somebody closed by hand (`addressed.judge`'s `closed`):
    its files for the fixed check and its title for the page's fold, asked only on that page."""
    from diffox.comment.fingerprint import last_match  # noqa: PLC0415 - as `_hold_declined_before` does

    found = {marker for marker in (last_match(d.get("message") or "") for d in diagnostics or []) if marker}
    try:
        with conn.transaction():
            judged = judge(conn, installation_id=target.installation_id, repo=target.repo, pr=target.pr,
                           head_sha=target.head_sha, token=token, found=found,
                           budget_s=addressed_findings.EARLIER_BUDGET_S, texts=True, changed_texts=changed_texts,
                           at_head=at_head, **({"keep_files": True} if keep_files else {}),
                           **({"closed": True} if closed else {}))
    except Exception as exc:  # noqa: BLE001 - see above; journalled, and the settlement judges for itself
        print(f"diffox: {target.repo}#{target.pr}: earlier findings UNJUDGED before the post "
              f"({type(exc).__name__}: {exc}) — the summary lists no earlier finding", file=sys.stderr)
        return None
    if not judged.complete:
        print(f"diffox: {target.repo}#{target.pr}: earlier findings UNJUDGED in part (threads past the "
              "listing, or the time budget) — the summary lists no earlier finding", file=sys.stderr)
    return judged


def _still_open(judged: "addressed_findings.Judged | None", repo: str, *,
                fixed: "set | None" = None) -> "list | None":
    """The earlier findings a later round's summary lists beside its own: shown, in a thread nobody resolved, on
    lines this head did not change, not found again, and not turned down. `None` when that could not be told whole.

    EACH WITH WHAT ITS COMMENT OPENS WITH (`title`, `addressed.finding_text`): its title, or its claim when nobody
    titled it — `None` when the comment could not be read, and the table draws `—` rather than a title nobody wrote.

    "TURNED DOWN" IS `_turned_down`'S, ASKED OF THE ROW (`ask=False`): one derivation for "the reader said
    no", and no GitHub read on the way to a post. A 👎 the thumbs timer has not read yet leaves its finding
    in the table until the timer's next pass.

    A FINDING THAT COULD NOT BE READ MAKES THE WHOLE LIST "COULD NOT TELL": leaving it out would draw a shorter
    list as if it were the list.

    `fixed` IS THE REDRAWN COMMENT'S (spec 2026-11-02, R4), the comment ids its check called fixed this round: there a
    finding whose lines changed is still open until the check says otherwise — "fixed" is said by the check, never by
    the lines — so it stays in the list unless it is in `fixed`. `None` everywhere else, and the list is as it was."""
    from diffox.service import merged  # noqa: PLC0415

    if judged is None or not judged.complete:
        return None
    if any(f.standing and f.verdict == merged.UNREADABLE for f in judged.findings):
        return None
    still = ((merged.UNCHANGED,) if fixed is None else (merged.UNCHANGED, merged.CHANGED, merged.FILE_GONE))
    return [{"severity": f.severity, "path": f.path, "line": f.line, "comment_id": f.comment_id, "title": f.text}
            for f in judged.findings
            if f.standing and f.verdict in still and f.comment_id not in (fixed or ())
            and not _turned_down(repo, (f.comment_id, f.up, f.down, 0), token="", ask=False)]


class _Checked(NamedTuple):
    """What the fixed check said this round (`_check_fixed`): the answers that closed something, by comment id, and the
    review comments' rows it read them with, for the settlement before the post (`_settle_fixed`)."""

    fixed: dict
    rows: dict


def _asked_digest(path: str, now: "list[str] | None", replies: "list[str]") -> str:
    """What the fixed check is asked over, as one digest (`findings.fixed_asked`): the file at this head and the thread's
    replies — the two inputs a later round can change. The finding's own comment and its old code are the same on every
    round, so they are not in it."""
    import hashlib  # noqa: PLC0415

    payload = json.dumps([path, now, replies], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _pull_request_files(run, *, clone: pathlib.Path, base: str, head: "str | None", env: dict) -> "frozenset | None":
    """Every path the pull request changes from its merge base to `head`, both names of a rename — what
    `_check_fixed` closes a finding by when its file is not among them. `None` when that could not be told.

    THE TOUCH STEP'S QUESTION, ASKED OF THE CLONE: `engine.touch_changed_command` read by
    `name_status_changed_and_gone`, so "the files this pull request changes" has one derivation and not two. The clone
    has the base's name (`origin/<base branch>`), which the command takes only as a commit id, so the name is turned
    into one first (`engine.touch_base_command`), as the step does in its private directory.

    AN EMPTY LIST IS A READ THAT FAILED, NOT A PULL REQUEST THAT CHANGES NOTHING: a round that reaches the fixed check
    reviewed a non-empty diff (`prepare` ends an empty one before it), so every finding closing on an empty answer
    would be a misreading taken for a fact. RAISES NOTHING, for `_check_fixed`'s reason."""
    from diffox.context.diff import name_status_changed_and_gone  # noqa: PLC0415

    try:
        named = run(engine.touch_base_command(base), cwd=str(clone), env=env)
        tip = named.stdout.strip() if named.returncode == 0 and isinstance(named.stdout, str) else ""
        if engine.COMMIT_ID.fullmatch(tip) is None or not head:
            return None
        listed = run(engine.touch_changed_command(tip, head), cwd=str(clone), env=env)
        sets = name_status_changed_and_gone(listed.stdout) if listed.returncode == 0 else None
    except Exception as exc:  # noqa: BLE001 - see above
        print(f"diffox: the pull request's files could not be listed ({type(exc).__name__}: {exc}); no earlier "
              "finding is closed for its file leaving it", file=sys.stderr)
        return None
    paths = frozenset(sets[0]) | frozenset(sets[1]) if sets else frozenset()
    return paths or None


def _check_fixed(conn: Any, judged: "addressed_findings.Judged | None", target: ReviewTarget, *, token: str,
                 bill: Bill, calls: "CallLog | None", settings, lang: str, seat: "str | None",
                 anthropic_api_key: "str | None", anthropic_backup_key: "str | None",
                 request=None, pr_files: "frozenset | None" = None) -> "Optional[_Checked]":
    """The redrawn comment's fixed check (spec 2026-11-02, R4, `service/fixed`): every earlier finding whose lines this
    head changed (`Earlier.owed_line`), or whose FILE it changed anywhere while still open, asked of the reader seat
    whether it is fixed. `None` when nothing was asked.

    🔴 THE FILE AND NOT ONLY THE LINES, because a fix is often not on the lines a finding is anchored to: one customer
    pull request fixed one 22 lines below its anchor and in another file, and it stayed open in the summary. Measured
    over live rounds: of the open customer findings this widening asks about, 39.1% were fixed; this check closed
    two thirds of those and none of the ones that were not. `owed_line` itself is left
    alone — `settle`, the last-round line and the block read it as "these lines changed".

    🔴 AND A FINDING SOMEBODY CLOSED BY HAND, WHEN ITS FILE CHANGED (`Earlier.closed_by_hand`). It was "settled" and
    never asked, so a fix pushed by a coding agent that then resolved the thread itself was neither open nor fixed on
    the page — 24.2% of earlier findings over a week on a customer repository inside the switch.
    The thread's replies are in the input, so a "won't fix" said there
    reaches the reader seat; what it does not call fixed is listed as closed (`_closed_rows`), never as fixed.

    BEFORE THE BILL CLOSES, which is why it is here and not after the post: the check is a model call, and a call made
    after `settle_price` would be money the review spent and the price never saw. Billed as `fixed`.

    ITS INPUT IS THE MEASURED ONE: the finding's comment as posted, the file at the commit it was written against and
    at this head — both already read by `judge`, kept for this (`keep_files`) — and the replies in its thread, read
    with the comment bodies in one listing. A finding whose old file `judge` could not read is not asked.

    🔴 A FINDING ON A FILE THE PULL REQUEST NO LONGER CHANGES IS CLOSED, AND NOT ASKED (`pr_files`, `Answer.left`).
    Its change was taken back out — a revert, a file restored to the base — so what it says is about code this pull
    request does not touch, and the summary went on listing it as open — found on this repository's own pull requests,
    where a reverted change left its findings open on the page. A rule and not a model's call, so nothing is spent on
    it. `None` (the list could not be read) closes nothing.

    RAISES NOTHING: an answer about an earlier finding is never worth the review it rides on, and a check that could
    not run closes nothing — every finding it did not answer stays open."""
    from diffox.service import fixed as fixed_check  # noqa: PLC0415

    files = (judged.files if judged is not None else None) or {}
    left = {f.comment_id: fixed_check.Answer(f.comment_id, fixed_check.FIXED, None, None, left=True)
            for f in (judged.findings if judged is not None and pr_files else ())
            if f.standing and f.at and f.path not in pr_files}

    def moved(f) -> bool:
        """Its file differs between the commit it was written against and this head — both read, so never a guess."""
        then, now = files.get((f.path, f.at)), files.get((f.path, target.head_sha))
        return then is not None and now is not None and then != now

    owed = [f for f in (judged.findings if judged is not None else ()) if f.at and f.comment_id not in left and (
        f.owed_line or ((f.standing or f.closed_by_hand) and moved(f)))]
    if judged is None or not (left or (owed and judged.files is not None)):
        return None
    if judged.files is None:
        owed = []
    try:
        rows = _review_comment_rows(target, token=token, request=request)
    except Exception as exc:  # noqa: BLE001 - see above
        print(f"diffox: {target.repo}#{target.pr}: fixed check skipped — the review comments could not be read "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        # THE CLOSES THAT NEED NO QUESTION STILL CLOSE (`left`): the rows only let `_settle_fixed` hide a comment GitHub
        # will not resolve, and without them it leaves that one open, which is the old behaviour.
        return _Checked(left, {}) if left else None
    replies: dict = {}
    for row in rows.values():
        parent = row.get("in_reply_to_id")
        if isinstance(parent, int) and isinstance(row.get("body"), str):
            replies.setdefault(parent, []).append(row["body"])
    # 🔴 WHAT WAS ALREADY ASKED OVER THE SAME FILE AND THE SAME REPLIES IS NOT ASKED AGAIN (v0.137's release review): `moved`
    # compares the file with the commit the finding was written against, so once it changed it stayed "moved" for the
    # pull request's life, and every round paid for the same question — the answer, when not "fixed", written nowhere.
    # Now that answer's inputs are recorded (`records.record_fixed_asked`) and a round asks only when one of them changed.
    # A record that cannot be read asks everything, as before: a question costs a tenth of a cent, a silent skip a fix.
    try:
        with conn.transaction():
            asked_over = records.fixed_asked_in(conn, target.installation_id, target.repo, target.pr)
    except Exception as exc:  # noqa: BLE001 - see above
        asked_over = {}
        print(f"diffox: {target.repo}#{target.pr}: what the fixed check was asked before could not be read "
              f"({type(exc).__name__}: {exc}); every owed finding is asked", file=sys.stderr)
    questions, digests, again = [], {}, 0
    for f in owed:
        then = judged.files.get((f.path, f.at))
        body = (rows.get(f.comment_id) or {}).get("body")
        if not then or not isinstance(body, str):
            continue
        now = judged.files.get((f.path, target.head_sha))
        digest = _asked_digest(f.path, now, replies.get(f.comment_id, []))
        if asked_over.get(f.comment_id) == digest:
            again += 1
            continue
        digests[f.comment_id] = digest
        questions.append(fixed_check.question(
            comment_id=f.comment_id, path=f.path, line=f.line, start=None, body=body, then=list(then),
            now=now, replies=replies.get(f.comment_id, [])))
    if again:
        print(f"diffox: {target.repo}#{target.pr}: fixed check not asked again about {again} finding(s) — the same "
              "file and the same replies as the question they last answered", file=sys.stderr)
    if left:
        print(f"diffox: {target.repo}#{target.pr}: {len(left)} earlier finding(s) closed without a question — the pull "
              "request no longer changes their files", file=sys.stderr)
    if not questions:
        return _Checked(left, rows) if left else None
    try:
        client, _model = _mechanical_client(anthropic_api_key=anthropic_api_key,
                                            anthropic_backup_key=anthropic_backup_key,
                                            model=seat or settings.reader_model)
    except Exception as exc:  # noqa: BLE001 - see above
        print(f"diffox: {target.repo}#{target.pr}: fixed check skipped — no client ({type(exc).__name__}: {exc})",
              file=sys.stderr)
        # A RULE IS NOT A MODEL'S CALL: the files that left the pull request close whether or not the reader seat could
        # be built, and only the questions wait for a round that can ask them.
        return _Checked(left, rows) if left else None
    answers, dollars = _ask_fixed(questions, client=client, calls=calls, bill=bill, lang=lang)
    said = {**left, **{a.comment_id: a for a in answers if a.verdict == fixed_check.FIXED}}
    counts = {v: sum(1 for a in answers if a.verdict == v)
              for v in (fixed_check.FIXED, fixed_check.STILL, fixed_check.UNSURE)}
    print(f"diffox: {target.repo}#{target.pr}: fixed check asked={len(questions)} "
          + " ".join(f"{k}={v}" for k, v in counts.items()) + f" dollars={dollars}", file=sys.stderr)
    # WHAT IT ANSWERED, WHEN NOT "FIXED", IS RECORDED WITH WHAT IT WAS ASKED OVER. A fixed one is recorded by its close
    # (`_settle_fixed`); a call that never answered (`Answer.answered`) is not recorded at all, so the next round asks it.
    for a in answers:
        if a.verdict == fixed_check.FIXED or not a.answered or a.comment_id not in digests:
            continue
        try:
            with conn.transaction():
                records.record_fixed_asked(conn, target.installation_id, target.repo, target.pr, a.comment_id,
                                           digest=digests[a.comment_id])
        except Exception as exc:  # noqa: BLE001 - see above; the next round asks it again, which is the old behaviour
            print(f"diffox: {target.repo}#{target.pr}: what the fixed check answered for {a.comment_id} could not be "
                  f"recorded ({type(exc).__name__}: {exc}); it is asked again next round", file=sys.stderr)
    return _Checked(said, rows)


def _ask_fixed(questions: list, *, client, calls: "CallLog | None", bill: Bill, lang: str,
               fan_out=None) -> tuple:
    """`(answers, dollars)`: the fixed check's questions asked (`service/fixed.ask`), its calls taken into this review's
    `CallLog` and its price onto the bill as `fixed` — what `_check_fixed` did inline, moved here so the late call is held
    by a test of its own (`test_a_late_fixed_check_call_is_on_the_ledger_and_the_bill_says_floor.py`).

    🔴 A CALL THE DEADLINE ABANDONED WAS MONEY NO RECORD HELD. `fixed.ask` stops waiting at
    `fixed.DEADLINE_S` and does not cut a call in flight, so the call ends later and is billed; its row landed on a client
    nobody read again, and `client.dollars()` had been read without it — `reviews.dollars` and the cost on the pull
    request then a floor that said it was the whole. Two repairs, the suggestion stage's (`_suggester`):
    - THE LEDGER KEEPS LATE ROWS (`LateLedger`), installed before the batch, so the call writes its own row to `llm_calls`
      when it ends;
    - THE BILL SAYS IT IS A FLOOR (`Bill.partial`) when any call came late (`Answer.late`), because its price was read
      before that call's row existed. The comment then prints no cost (`records.settle_price`: only a whole bill's).

    `fan_out` is `fixed.ask`'s, for a test; `None` is the real one. RAISES NOTHING THE INLINE CODE DID NOT: a ledger that
    cannot be replaced costs the late rows and not the review, as in `_suggester`."""
    from diffox.llm.call_stage import stage as _stage  # noqa: PLC0415
    from diffox.service import fixed as fixed_check  # noqa: PLC0415

    try:
        if calls is not None and calls.late is not None:
            # ONE READ: the check and the value are one resolved value (`CLAUDE.md`), `_suggester`'s reason.
            client.usage = LateLedger(client.usage)
    except Exception as exc:  # noqa: BLE001 - a late row is not worth a second review
        print(f"diffox: the fixed check client's ledger cannot keep late rows ({type(exc).__name__}: {exc}); a call the "
              "deadline abandons will not reach llm_calls", file=sys.stderr)
    with _stage("fixed"):
        answers = fixed_check.ask(questions, client=client, lang=lang, fan_out=fan_out)
    _take_stage_calls(calls, client, stage="fixed", bill=bill)
    dollars = client.dollars() if getattr(client, "usage", None) else None
    bill.add("fixed", dollars, len(questions))
    late = sum(1 for a in answers if a.late)
    if late:
        bill.partial = True
        print(f"diffox: fixed check: {late} call(s) still running past {fixed_check.DEADLINE_S:g}s; they write their own "
              "rows when they end, and this review's total is a floor", file=sys.stderr)
    return answers, dollars


def _fixed_rows(conn: Any, target: ReviewTarget, review_id: "str | None" = None) -> list:
    """What the redrawn comment's "Düzeltilenler" fold lists: every finding of the pull request a round's check closed,
    READ FROM THE RECORD ALONE (`records.fixed_in`) — this round's included, because `_settle_fixed` wrote them before
    the post. A finding the check called fixed and nothing could close is not here, so the fold never names a close
    that did not happen. A read that fails lists nothing: the fold is a courtesy, and the post is not
    worth it."""
    try:
        with conn.transaction():
            rows = records.fixed_in(conn, target.installation_id, target.repo, target.pr)
        # THIS ROUND'S CLOSES, MARKED (`now`) FROM THE RECORD — the review that closed each (`fixed_review`): the
        # page's last-round line counts these and nothing else. Not by the head, which an earlier round of the same
        # commit shares, and not by this attempt's memory, which a retry of this round does not have.
        return [{**row, "now": review_id is not None and row.get("review") == review_id} for row in rows]
    except Exception as exc:  # noqa: BLE001 - see above
        print(f"diffox: {target.repo}#{target.pr}: the fixed findings not read ({type(exc).__name__}: {exc})",
              file=sys.stderr)
        return []


def _review_comment_rows(target: ReviewTarget, *, token: str, request=None) -> dict:
    """Every review comment on the pull request, by id — bodies, replies' parents and node ids, from one listing."""
    from diffox.service.comment import _every_row  # noqa: PLC0415

    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415
    owner, name = target.split()
    rows = _every_row(target, f"/repos/{owner}/{name}/pulls/{target.pr}/comments", token=token, request=request,
                      max_pages=10, what="review comments")
    return {row["id"]: row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), int)}


def _settle_fixed(conn: Any, target: ReviewTarget, checked: "Optional[_Checked]",
                  judged: "addressed_findings.Judged | None", *, token: str, lang, request=None,
                  review_id: Optional[str] = None) -> set:
    """Each finding the check called fixed gets its line ("✅ `sha` ile düzeltildi — <why>"), its thread closed — or,
    where GitHub refuses (an installation that has not accepted `contents: write`), its comment hidden as resolved —
    and the record that it is fixed. Answers the comment ids it closed: the line written and the record kept.

    BEFORE THE POST, AND WHATEVER THE HEAD DOES AFTER IT: the summary lists a finding as fixed, and
    drops it from the open list, only once this has closed it — so the page never names a close that did not happen.
    "Fixed in `sha`" stays true of `sha` when a newer commit arrives, and that commit's round asks about the rest.
    RAISES NOTHING, `addressed`'s rule: a line is not worth a second paid review; a finding it could not close stays
    open and is asked about again next round."""
    if checked is None or not checked.fixed or judged is None:
        return set()
    if request is None:
        from diffox.service.github import request as request  # noqa: PLC0415
    by_id = {f.comment_id: f for f in judged.findings}
    sha = md_code((target.head_sha or "")[:7], limit=40)
    closed: set = set()
    for comment_id, answer in checked.fixed.items():
        finding = by_id.get(comment_id)
        if finding is None:
            continue
        # THE REASON IS A MODEL'S SENTENCE, and inert like every model-written string on a comment (`md_text`).
        why = md_text(" ".join((answer.reason or "").split()), limit=280)
        with i18n.speaking(lang):
            line = (t("g.left_line", sha=sha) if answer.left
                    else t("g.fixed_line", sha=sha, why=why) if why else t("g.fixed_line_bare", sha=sha))
        try:
            # IN PLACE OF ANY NOTICE ALREADY THERE (`replace`): a finding closed as fixed carries the fixed line, never
            # only an older "lines changed" one. A comment that cannot carry it is not closed.
            if not addressed_findings.note(target.repo, comment_id, line=line.removeprefix("✅ "), token=token,
                                           request=request, replace=True):
                print(f"diffox: {target.repo}#{target.pr}: fixed finding {comment_id} carries an older fold and no "
                      "fixed line; left open", file=sys.stderr)
                continue
            with conn.transaction():
                if answer.left:
                    # NOT A FIX, AND NOT RECORDED AS ONE: the pull request no longer touches the code, which is not
                    # the code fixed. Told (`record_addressed_notice`), so a later round reads the thread as closed by
                    # us — neither open nor "closed by hand" — and the summary's fixed count and fold never name it.
                    records.record_addressed_notice(conn, target.installation_id, target.repo, target.pr, comment_id)
                else:
                    records.record_fixed(conn, target.installation_id, target.repo, target.pr, comment_id,
                                         sha=target.head_sha, title=finding.text, review_id=review_id)
        except Exception as exc:  # noqa: BLE001 - see above
            print(f"diffox: {target.repo}#{target.pr}: fixed finding {comment_id} not noted "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)
            continue
        if finding.resolved:
            # CLOSED BY HAND ALREADY (`Earlier.closed_by_hand`): the line and the record are this check's to write, the
            # thread is somebody else's and already where a resolve would put it.
            closed.add(comment_id)
            continue
        try:
            addressed_findings.resolve(finding.thread_id, token=token, request=request)
        except Exception as exc:  # noqa: BLE001 - see above
            node = (checked.rows.get(comment_id) or {}).get("node_id")
            hidden = bool(node) and minimize(target, node, token=token, classifier="RESOLVED", request=request)
            print(f"diffox: {target.repo}#{target.pr}: thread of fixed finding {comment_id} not resolved "
                  f"({type(exc).__name__}: {exc}); " + ("hidden as resolved" if hidden else "left open"),
                  file=sys.stderr)
        closed.add(comment_id)
    return closed


def _closed_rows(judged: "addressed_findings.Judged | None", *, fixed: "set | None") -> list:
    """What the redrawn comment folds at its foot as closed: every earlier finding somebody closed by hand
    (`Earlier.closed_by_hand`) that this round's check did not close as fixed (`fixed`, `_settle_fixed`'s answer) — a
    finding it closed is in "Düzeltilenler" instead, read from the record. Each as an open row is drawn, with its title
    where the read found one. NOTHING when the answer is not whole, `_changed_rows`'s rule: the fold names closes, and a
    partial list would read as the list."""
    if judged is None or not judged.complete:
        return []
    return [{"severity": f.severity, "path": f.path, "line": f.line, "comment_id": f.comment_id, "title": f.text}
            for f in judged.findings if f.closed_by_hand and f.comment_id not in (fixed or ())]


def _closed_again(judged: "addressed_findings.Judged | None", diagnostics: "list | None") -> dict:
    """`{position in diagnostics: comment id}` for this round's findings that an earlier thread carries and somebody
    closed by hand (`Earlier.closed_by_hand_found_again`). The page draws each in its closed fold under that thread,
    not as open (`page.render`'s `closed_again`).

    A CLOSE BY HAND OUTLIVES THE NEXT ROUND. The model reads a changed file again and finds the same defect again, and
    the page counted it open over a thread its reader had resolved. The live check of 2026-12-16 did exactly that:
    resolved, pushed, and the count was back. Its comment is not posted again (`_inline_comments` skips a fingerprint
    already commented on), so the page was the one surface that reopened it.

    ONLY WHERE THE FINGERPRINT NAMES ONE FINDING: one of this round's findings carries it, and every earlier thread that
    carries it was closed by hand. Twins (`fingerprint.shared`), or a thread of that fingerprint still open, leave the
    round's rows open as before. The newest thread names the row, since the redraw reopens by its comment. NOTHING
    when the answer is not whole, `_closed_rows`' rule."""
    if judged is None or not judged.complete:
        return {}
    from diffox.comment.fingerprint import last_match  # noqa: PLC0415 - as `_earlier_findings` reads them

    marks = [last_match(d.get("message") or "") for d in diagnostics or []]
    out: dict = {}
    for at, mark in enumerate(marks):
        if not mark or marks.count(mark) != 1:
            continue
        threads = [f for f in judged.findings if f.fingerprint is not None and str(f.fingerprint) == mark
                   and f.published and f.thread_id is not None]
        if threads and all(f.closed_by_hand_found_again for f in threads):
            out[at] = max(f.comment_id for f in threads)
    return out


def _changed_under(judged: "addressed_findings.Judged | None") -> "int | None":
    """How many earlier findings this head changed the lines of (or removed the file of) — the ones the settlement
    appends its line to after the post (`Earlier.owed_line`, one set for both) — or `None` when the answer is not
    whole, which the summary's last-round line says nothing about rather than undercount."""
    if judged is None or not judged.complete:
        return None
    return sum(1 for f in judged.findings if f.owed_line)


def _changed_rows(judged: "addressed_findings.Judged | None") -> "list | None":
    """The earlier findings this head changed the lines of, as a review block's table draws them — one struck row each
    (one-review-block, B1 item 4; `summary._changed_rows`) — or `None` when the answer is not whole.

    `_changed_under`'S SET, `Earlier.owed_line`: the findings the settlement appends its ✅ line to after the post, so
    the rows, the count in the last-round line and the lines on the comments are one answer. A finding told before is
    not in it, which is how the next round drops its row. EACH WITH ITS TITLE when the read asked for one
    (`addressed.judge`'s `changed_texts`), `None` otherwise: the table draws `—` rather than a title nobody wrote."""
    if judged is None or not judged.complete:
        return None
    return [{"severity": f.severity, "path": f.path, "line": f.line, "comment_id": f.comment_id, "title": f.text}
            for f in judged.findings if f.owed_line]


def _standing_summary(conn: Any, target: ReviewTarget, *, review_id: str, upgrade: "str | None",
                      token: str, bot_id: "int | None", living) -> "Optional[Living]":
    """The comment this round's summary belongs in, when the pull request already has one — or `None`,
    and the round's own placeholder becomes it, as on a first round.

    THE HOLD FIRST (`records.hold_pull_request`): once taken, no other review of the pull request reads or
    writes that comment until this claim ends. It waits a bounded time for one that got there first; past
    the bound this round keeps its own comment and the fold decides, and the journal says which of the two
    happened. THE RECORD NAMES IT, THE PAGE CONFIRMS IT, and
    the id that read confirmed is the one written to — one resolved value (`CLAUDE.md`).

    UNDER A SAVEPOINT, AND A FAILURE IS A JOURNAL LINE, for `_rounds_before`'s reason: this is read
    after the bill has settled, and where a summary lands is not worth the review."""
    try:
        with conn.transaction():
            records.hold_pull_request(conn, installation_id=target.installation_id,
                                      repo=target.repo, pr=target.pr)
            named = records.living_comment(conn, installation_id=target.installation_id,
                                           repo=target.repo, pr=target.pr, review_id=review_id)
        if named is None:
            return None
        standing = living(target, named, token=token, bot_id=bot_id, upgrade=upgrade)
        if standing is None:
            # NAMED BY THE RECORD AND NOT CONFIRMED BY THE PAGE — gone, not ours, folded, or an identity
            # that could not be resolved. Said, because without this line "the pull request's summary is
            # never found" reads exactly like "every review is a first round".
            print(f"diffox: {target.repo}#{target.pr}: the record names comment {named} as the pull "
                  f"request's summary and the page did not confirm it"
                  f"{' (no identity to check its author with)' if bot_id is None else ''}; this round "
                  "keeps its own comment", file=sys.stderr)
        return standing
    except Exception as exc:  # noqa: BLE001 - see above
        if isinstance(exc, psycopg.errors.LockNotAvailable):
            print(f"diffox: {target.repo}#{target.pr}: another review of this pull request held its summary "
                  "past the wait, so this round keeps its own comment and the fold decides which stands",
                  file=sys.stderr)
            return None
        print(f"diffox: {target.repo}#{target.pr}: the pull request's summary comment could not be "
              f"resolved, so this round keeps its own — {type(exc).__name__}: {exc}", file=sys.stderr)
        return None


def _one_block_page(settings: Any, repo: "str | None") -> bool:
    """Whether `repo` gets the one-block page (`one_block`) — and not the redrawn comment, which replaces it for a
    repository on both lists (`comment_v2`, spec 2026-11-02). EVERY QUESTION THE ONE-BLOCK DESIGN ASKS ABOUT THE PAGE
    asks this: the block, the duplicate guard's block, the banners over a block. Asked in three places by hand, the
    two switches would disagree about a repository on both the first time one of them was edited."""
    return one_block(settings, repo) and not comment_v2(settings, repo)


def _page_for(settings: Any, repo: "str | None") -> "Optional[_page.Page]":
    """The redrawn comment's style for `repo`, or `None` for every repository outside `DIFFOX_COMMENT_V2_REPOS` —
    one value the placeholder, the banners and the summary all read (`CLAUDE.md`, two halves of one operation)."""
    return _page.Page(root=settings.public_url) if comment_v2(settings, repo) else None


def _block_for_the_guard(settings: Any, target: ReviewTarget, *, token: str, bot_id: "int | None",
                         find: Callable[..., "Optional[LivingBlock]"]) -> "Optional[LivingBlock]":
    """The review block the DUPLICATE GUARD asks about, from GitHub — or `None`. Not a general lookup.

    `None` IS ALSO WHAT A REPOSITORY OUTSIDE THE SWITCH ANSWERS, and without asking (`one_block`): no extra
    call to GitHub and no behaviour it did not have.

    A READ THAT FAILS IS A JOURNAL LINE AND `None`, AND THAT IS THE GUARD'S CHOICE AND NOBODY ELSE'S: it is
    the direction that posts (`existing_comment`'s argument — a duplicate is noise, and a round that declines
    because the check could not be made is a review that never arrives). For a caller deciding WHERE TO
    PUBLISH the same `None` would read "could not read" as "there is no block", and one transient 502 would
    post a second block. THEY CALL `comment.living_block` AND HANDLE ITS RAISE THEMSELVES, asking `one_block`
    first for the switch; the status link does not go through here either, it is told by the caller what it
    was handed (`_label`'s `block`). Nothing is held and no record is read, unlike `_standing_summary`:
    the page is the only authority on its block.
    """
    if not _one_block_page(settings, target.repo):
        return None
    try:
        return find(target, token=token, bot_id=bot_id)
    except Exception as exc:  # noqa: BLE001 - see above
        print(f"diffox: {target.repo}#{target.pr}: the pull request's review block could not be read, so "
              f"the duplicate check goes on as if it had none — {type(exc).__name__}: {exc}", file=sys.stderr)
        return None


def _shown_on(conn: Any, target: ReviewTarget, *, review_id: str) -> set:
    """What a comment of this pull request showed and no move took (`records.comments_shown_on`, ruling 4): a finding
    among them whose comment is not on the page was taken off it by a person, and is not posted again. UNDER A
    SAVEPOINT, and a read that fails is the empty set — the direction that posts, as before the switch."""
    try:
        with conn.transaction():
            return records.comments_shown_on(conn, installation_id=target.installation_id, repo=target.repo,
                                             pr=target.pr, review_id=review_id)
    except Exception as exc:  # noqa: BLE001 - see above
        print(f"diffox: {target.repo}#{target.pr}: the comments this pull request has shown could not be read "
              f"({type(exc).__name__}: {exc}); a finding whose comment is gone is posted again", file=sys.stderr)
        return set()


def _publish_in_block(conn: Any, target: ReviewTarget, *, review_id: str, token: str, bot_id: "int | None", lang,
                      judged, inline: list, restored: list, placed_at: list, shown: set, published: dict,
                      find: Callable[..., "Optional[LivingBlock]"],
                      publish: Callable[..., "block.BlockResult"],
                      upgrade: "str | None" = None) -> "Optional[block.BlockResult]":
    """The round's summary and findings into the pull request's review block (`block.publish`) — or `None`, and the
    round publishes as it did before the switch.

    THE BLOCK IS READ HERE, AND "COULD NOT READ" IS `None` AND NEVER "NO BLOCK": that `None` would post a second
    block beside the first (`_block_for_the_guard` says why its own lookup may not be used for this). So is an
    identity that could not be resolved: a block is found by its author, and one posted under no identity could
    not be found again by the next round, which would post another.

    THE THREADS ARE LISTED ONLY FOR A MOVE — a later round with something new — because only a move asks where each
    old comment stands now and whether somebody answered it. A listing that fails moves nothing out of the old block
    (`block.plan`).

    `published` IS WHAT THE SUMMARY IS RENDERED FROM, and the block reads it rather than a second copy: its body
    (`summary_markdown`), the earlier findings it lists (`carried`), and which of this round's findings are new and on
    no line (`block.table_news` over `diagnostics`, `inline_placed` and `previous` — the table's own "new"). AND ONE
    THING ONLY THE BLOCK'S BODY CARRIES: a struck row for each finding whose lines this round changed (`_changed_rows`,
    B1 item 4) — a round that falls back writes the summary comment exactly as before the switch.

    THE COMMIT'S OWN REVIEW STANDS DOWN OVER THE BLOCK A COMMAND BOUGHT OF THE SAME COMMIT (`upgrade` is which review
    this round is; `comment.block_stands_down`, B9): nothing is rendered or written, and the answer says so
    (`stood_down`), naming that block as where the commit's summary is."""
    if bot_id is None:
        print(f"diffox: {target.repo}#{target.pr}: no identity to find the review block by; this round publishes "
              "as before the switch", file=sys.stderr)
        return None
    try:
        living_now = find(target, token=token, bot_id=bot_id)
    except Exception as exc:  # noqa: BLE001 - see above; the round publishes as before the switch
        print(f"diffox: {target.repo}#{target.pr}: the pull request's review block could not be read "
              f"({type(exc).__name__}: {exc}); this round publishes as before the switch", file=sys.stderr)
        return None
    if living_now is not None and block_stands_down(living_now, target.head_sha, upgrade):
        print(f"diffox: {target.repo}#{target.pr} @ {(target.head_sha or '')[:12]}: the commit's own review writes no "
              f"summary over the one a command bought of it — review block {living_now.id} is left as it is",
              file=sys.stderr)
        return block.BlockResult(living_now.id, False, False, None, stood_down=True)
    news = block.table_news(published["diagnostics"], published["inline_placed"], published["previous"])
    threads = None
    if living_now is not None and (block.fresh(inline, restored, shown) or news):
        try:
            threads = block.read_threads(target, token=token, bot_id=bot_id)
        except Exception as exc:  # noqa: BLE001 - `None` moves nothing out of the old block
            print(f"diffox: {target.repo}#{target.pr}: the review threads could not be listed "
                  f"({type(exc).__name__}: {exc}); nothing moves out of review block {living_now.id}",
                  file=sys.stderr)
    sorted_out = block.plan(living_now, threads, judged=judged, carried=published["carried"], inline=inline,
                            restored=restored, shown=shown, table_news=news)
    # THE SUMMARY AS IT READS WHEN THIS ROUND'S NEW FINDINGS ARE ON NO LINE — what a move GitHub refuses rewrites the
    # old block with (ruling 1): their comments never went up, so the table rows them as findings no line carries
    # (linked to the file, not to a thread) and their text stands under it. Only for a move: nothing else needs it.
    new_at = {index for comment, index in placed_at if any(comment is new for new in sorted_out.new_comments)}
    struck = _changed_rows(judged)
    # `inline_on_file` NEEDS NO SUBTRACTION OF ITS OWN: a row the renderers list as unplaced links to its blob before
    # they ask whether its thread is on its file (`page._item`, `summary._inline_index`), so the one set decides.
    unplaced_md = (summary_markdown(target, **{**published, "inline_placed": set(published["inline_placed"]) - new_at},
                                    changed=struck)
                   if living_now is not None and new_at else None)
    return publish(target, token=token, living=living_now,
                   summary_md=summary_markdown(target, **published, changed=struck),
                   new_comments=sorted_out.new_comments, open_comments=sorted_out.open_comments,
                   earlier_judged=sorted_out.earlier_judged, changed=sorted_out.changed, replied=sorted_out.replied,
                   unsure=sorted_out.unsure, table_news=sorted_out.table_news, unplaced_md=unplaced_md, lang=lang,
                   keep=_block_keep(conn, target, review_id=review_id, token=token, bot_id=bot_id))


def _block_keep(conn: Any, target: ReviewTarget, *, review_id: str, token: str, bot_id: int) -> "block.Keep":
    """The record's half of a block's move, on the claim's own connection (`block.Keep`).

    IN THE CLAIM AND NOT COMMITTED, AND NOT ON A SECOND CONNECTION: committing the claim would hand the row away
    mid-review, and a second connection would wait on the row `complete` locked. So the reading is written here
    before the DELETE and committed with the review; a process that dies in between leaves a comment that is gone
    and no stamp, and the thumbs scan takes a 404 on it as final (`records.record_finding_gone`).

    EACH WRITE UNDER A SAVEPOINT, AND A FAILURE IS `False` AND A JOURNAL LINE: a statement that fails would abort the
    claim's transaction and the published mark and the charge with it, and a comment whose reading did not land is
    one `block.publish` leaves on the page."""
    def posted() -> None:
        try:
            _record_inline_ids(conn, review_id, target, token=token, bot_id=bot_id)
        except Exception as exc:  # noqa: BLE001 - `repost` still moves a row hung on an old comment
            print(f"diffox: {target.repo}#{target.pr}: the new block's comment ids were not recorded "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)

    def retire(old: int, up: "int | None", down: "int | None", new: "int | None") -> bool:
        try:
            with conn.transaction():
                records.retire_comment(conn, comment_id=old, up=up, down=down, review_id=review_id)
                if new is not None:
                    records.repost(conn, old_comment_id=old, new_comment_id=new, review_id=review_id)
        except Exception as exc:  # noqa: BLE001 - see above
            print(f"diffox: {target.repo}#{target.pr}: comment {old}'s reading was not kept "
                  f"({type(exc).__name__}: {exc}); it stays on the page", file=sys.stderr)
            return False
        return True

    return block.Keep(posted=posted, retire=retire)


def _off_the_page(conn: Any, target: ReviewTarget, *, placeholder: "int | None", summary: "int | None",
                  block_id: int, token: str, lang, fold: bool = False) -> None:
    """Take our summary issue comments off a pull request whose summary is now review block `block_id` (B1, B2): this
    round's `placeholder`, and the `summary` comment earlier rounds of it wrote into.

    `fold` IS A PULL REQUEST FROM BEFORE THE SWITCH (B8, `_from_before_the_switch`): its summary comment is folded under
    the block and never deleted — the page keeps its old blocks, and the line at the top points past them to the one
    that is current. Its rows are not settled: the comment stands, and its reactions are read on.

    A DELETED SUMMARY COMMENT IS SETTLED IN THE RECORD AT ONCE: every earlier row names it, and the summary's reaction
    passes would ask a 404 every hour for ever (`records.record_summary_comment_gone`; `thumbs` takes a 404 there as
    final too, for a round that dies before this commits). The placeholder needs none: only this round's row names it,
    and `record_published_in_block` clears that.

    A REFUSED DELETE IS FOLDED UNDER THE BLOCK (`_fold_under_block`, B2), and a comment that stands is read on.
    RAISES NOTHING: it runs after the post."""
    for comment_id, settle in ((placeholder, False), (summary, True)):
        if comment_id is None or (settle and comment_id == placeholder):
            continue
        if settle and fold:
            _fold_under_block(target, comment_id, block_id=block_id, token=token, lang=lang)
            continue
        try:
            delete_comment(target, comment_id, token=token)
        except Exception as exc:  # noqa: BLE001 - see above
            print(f"diffox: {target.repo}#{target.pr}: comment {comment_id} could not be deleted "
                  f"({type(exc).__name__}: {exc}); folding it under review block {block_id}", file=sys.stderr)
            _fold_under_block(target, comment_id, block_id=block_id, token=token, lang=lang)
            continue
        if settle:
            try:
                with conn.transaction():
                    records.record_summary_comment_gone(conn, installation_id=target.installation_id,
                                                        repo=target.repo, pr=target.pr, comment_id=comment_id)
            except Exception as exc:  # noqa: BLE001 - the thumbs scan takes the 404 as final instead
                print(f"diffox: {target.repo}#{target.pr}: summary comment {comment_id} is deleted and its rows "
                      f"were not settled ({type(exc).__name__}: {exc})", file=sys.stderr)


def _fold_under_block(target: ReviewTarget, comment_id: int, *, block_id: int, token: str, lang) -> bool:
    """One of our summary issue comments, reduced to one line pointing down to review block `block_id` — what a refused
    delete leaves (B2), and THE PATH A PULL REQUEST FROM BEFORE THE SWITCH TAKES for its last summary comment, which is
    folded and never deleted (B8, `_off_the_page`'s `fold`). `comment.folded_under_block`'s body, the one every fold
    under a block writes: no commit's stamp, so `existing_comment` never takes it for the summary of a head. The comment
    stands, so its row is read on. `False` and a journal line when GitHub refused that too."""
    try:
        edit_comment(target, comment_id, folded_under_block(target, block_id, lang=lang), token=token)
        return True
    except Exception as exc:  # noqa: BLE001 - it runs after the post
        print(f"diffox: {target.repo}#{target.pr}: comment {comment_id} is left as it was "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        return False


def _from_before_the_switch(target: ReviewTarget, *, token: str, bot_id: "int | None") -> bool:
    """Was this pull request reviewed before the switch — does it carry review blocks of ours that are not one-review
    blocks (`comment.old_blocks`, B8)? Asked of a round that just posted its first block over a summary comment, which
    is then folded and not deleted (`_off_the_page`'s `fold`).

    THE OLD BLOCKS ARE THE TEST, NOT THE SUMMARY COMMENT: a round with no findings inside the switch writes that comment
    through the same `post` a round outside it did, and the switch is configuration with no date, so nothing on the
    page or in the record says which side of it wrote one. And the old blocks are what the fold is FOR: with them on the
    page, the line at the top tells a reader the current review is the one below them; without them the page is B1's,
    and B1 deletes that comment. A round inside the switch that fell back to today's inline review left such a block
    too, and its pull request is then folded like one from before the switch — the page has the same shape.

    "COULD NOT TELL" IS `True`, AND A JOURNAL LINE: a fold leaves one line that points at the block, and a delete
    leaves nothing to put back. RAISES NOTHING: it runs after the post."""
    try:
        found = old_blocks(target, token=token, bot_id=bot_id)
    except Exception as exc:  # noqa: BLE001 - see above
        print(f"diffox: {target.repo}#{target.pr}: whether the pull request carries review blocks from before the "
              f"switch could not be read ({type(exc).__name__}: {exc}); its summary comment is folded, not deleted",
              file=sys.stderr)
        return True
    if found:
        print(f"diffox: {target.repo}#{target.pr}: {len(found)} review block(s) from before the switch stay as they "
              "are; the summary comment is folded under the new block", file=sys.stderr)
    return bool(found)


class _Banners:
    """The pull request's summary says what is happening to it: "being reviewed" while a later round runs (B3),
    "paused" past the pull request's ceiling (B6), and every ending of the round takes the first down (B7) —
    one-review-block, for a repository inside `DIFFOX_ONE_BLOCK_REPOS` with an identity to find its summary by.

    OVER WHICHEVER SUMMARY THE PULL REQUEST HAS (B1): its review block, or — until it has one — the summary issue
    comment earlier rounds with no findings wrote into. With neither, or with one nobody could read or write, nothing
    is written and the round says it as before the switch: the placeholder, the paused notice.

    THE BANNER THIS ROUND PUT UP IS CARRIED ON `surface`, AS THE PLACEHOLDER'S ID IS: `_end_the_surface` runs a frame
    above, in `review`, and reads it there. Every other ending takes it down here (`down`). AN ENDING THAT RUNS BEFORE
    THIS ROUND PUT ONE UP looks at the page instead (`stale`), for the reviewing banner a round left when its worker
    died: the claim's transaction went with the worker, and so would a record of where the banner is — the page is what
    keeps it. Whose round it was does not matter: one round at a time runs on a pull request (`queue.claim_next`), so a
    reviewing banner this round did not put up belongs to a round that is over.
    """

    def __init__(self, conn: Any, target: ReviewTarget, *, review_id: str, upgrade: "str | None", bot_id: int,
                 find: Callable[..., "Optional[LivingBlock]"], living: Callable[..., "Optional[Living]"], lang,
                 surface: "dict | None", page: "Optional[_page.Page]" = None):
        self.conn, self.target, self.review_id, self.upgrade, self.bot_id = conn, target, review_id, upgrade, bot_id
        self.find, self.living, self.lang = find, living, lang
        self.surface = surface if surface is not None else {}
        #: THE REDRAWN COMMENT'S STYLE, or `None` for the one-block page (spec 2026-11-02, R1). Inside it there is no
        #: block to find, the summary is always the issue comment, and what a banner says is the comment's own head:
        #: the fox looking around while a round runs (`page.searching_over`), the pause in its place past the
        #: ceiling, and the summary's own head back when a round ends without publishing (`page.searching_down`).
        self.page = page

    @property
    def up(self) -> "Optional[block.Where]":
        """Where this round's own banner stands, or `None`."""
        return self.surface.get("banner")

    def where(self, token: str) -> "Optional[block.Where]":
        """The summary a banner goes over, the block first (B1) — or `None`. RAISES NOTHING.

        A BLOCK NOBODY COULD READ IS `None` AND NOT "NO BLOCK", for `_publish_in_block`'s reason: read as "no block" it
        would put the banner on a summary comment beside a block the round cannot see."""
        try:
            found = None if self.page is not None else self.find(self.target, token=token, bot_id=self.bot_id)
        except Exception as exc:  # noqa: BLE001 - see above
            print(f"diffox: {self.target.repo}#{self.target.pr}: the review block could not be read for its banner "
                  f"({type(exc).__name__}: {exc}); the round says it as before the switch", file=sys.stderr)
            return None
        if found is not None:
            return block.Where(found.id, review=True, sha=found.sha, upgrade=found.upgrade)
        try:
            with self.conn.transaction():
                named = records.living_comment(self.conn, installation_id=self.target.installation_id,
                                               repo=self.target.repo, pr=self.target.pr, review_id=self.review_id)
            standing = None if named is None else self.living(self.target, named, token=token, bot_id=self.bot_id,
                                                               upgrade=self.upgrade)
        except Exception as exc:  # noqa: BLE001 - see above
            print(f"diffox: {self.target.repo}#{self.target.pr}: the summary comment could not be resolved for its "
                  f"banner ({type(exc).__name__}: {exc})", file=sys.stderr)
            return None
        return None if standing is None else block.Where(standing.id, review=False)

    def reviewing(self, token: str) -> bool:
        """B3: a later round starts — the reviewing banner over the summary, and no placeholder. `False` when it is not
        up, and the caller posts the placeholder.

        OVER A SUMMARY OF THIS SAME COMMIT, ONLY FOR THE REVIEW A COMMAND BUYS (B9): the commit's own review is up and a
        person asked for the other, and the banner names the commit once — "the findings below are for the previous
        commit" would name this one — and, for diffox ultra's, the product (`summary.banner_reviewing`'s `ultra`).
        The commit's own review over a summary of its commit
        gets the placeholder as before the switch: that summary is a redelivery the duplicate guard ends, or the review
        a command bought, which it stands down over (`comment.block_stands_down`) and must not put "being reviewed" on.
        So is the command's own review over its own summary, the guard's case. Declined before anything is read when
        the listing that found the block already says so; a summary comment says it only once its body is read."""
        from diffox.comment.summary import banner_reviewing  # noqa: PLC0415 - as `moved_body` is

        head = self.target.head_sha
        where = self.where(token) if head else None
        if where is None or (where.sha == head and (self.upgrade is None or where.upgrade == self.upgrade)):
            return False
        ultra = self.upgrade == products.ULTRA
        if self.page is not None:
            page, lang = self.page, self.lang
            put = self._rewrite(where, lambda body, old: (
                None if old == head and self.upgrade is None
                else _page.searching_over(body, old=old, lang=lang, root=page.root, ultra=ultra)), token)
        else:
            put = self._put(where, lambda old: (None if old == head and self.upgrade is None
                                                else banner_reviewing(head, old, self.lang, ultra=ultra)), token)
        if not put:
            return False
        self.surface["banner"] = where
        # WHAT KIND OF BANNER IT IS travels beside where it stands, for `_end_the_surface`, which runs a frame above and
        # has no `_Banners` to ask.
        self.surface["page_head"] = self.page is not None
        print(f"diffox: {self.target.repo}#{self.target.pr} @ {head[:12]}: "
              f"{'review block' if where.review else 'summary comment'} {where.id} says it is being reviewed; no "
              "placeholder", file=sys.stderr)
        return True

    def paused(self, token: str, *, reviewed: int, mention: "str | None") -> bool:
        """B6: a push past the ceiling — the pause banner over the summary, in place of the paused notice. `False` when
        it is not up, and the caller posts the notice as today. Built from the notice's own sentences and the commit
        the summary under it is for (`summary.banner_paused`)."""
        from diffox.comment.summary import banner_paused  # noqa: PLC0415 - as `moved_body` is

        where = self.where(token)
        if where is not None and self.page is not None:
            page, lang = self.page, self.lang
            return self._rewrite(where, lambda body, sha: _page.paused_over(
                body, banner=banner_paused(reviewed, sha, mention, lang), lang=lang, root=page.root),
                token)
        return where is not None and self._put(
            where, lambda sha: banner_paused(reviewed, sha, mention, self.lang), token)

    def _put(self, where: "block.Where", banner_for: Callable[[str], "str | None"], token: str) -> bool:
        """`block.put_banner`, and anything it raises is `False` and a journal line: a banner is said where a
        placeholder or a notice was, and those two are never worth the review either."""
        try:
            return block.put_banner(self.target, where, banner_for, token=token)
        except Exception as exc:  # noqa: BLE001 - see above
            print(f"diffox: {self.target.repo}#{self.target.pr}: no banner ({type(exc).__name__}: {exc}); the round "
                  "says it as before the switch", file=sys.stderr)
            return False

    def _rewrite(self, where: "block.Where", transform: Callable[[str, "str | None"], "str | None"],
                 token: str) -> bool:
        """The redrawn comment's banner (`page`): `transform(body, sha)` written over the summary comment, `sha` the
        commit it is for. `False`, and a journal line, when nothing was written — the caller then says it as before
        the switch — and anything raised is that too, `_put`'s rule."""
        try:
            return rewrite_comment(self.target, where.id, transform, token=token)
        except Exception as exc:  # noqa: BLE001 - see `_put`
            print(f"diffox: {self.target.repo}#{self.target.pr}: no head over the summary ({type(exc).__name__}: "
                  f"{exc}); the round says it as before the switch", file=sys.stderr)
            return False

    def forget(self) -> None:
        """This round's banner went with a body its own post wrote over (`_the_post_wrote_over`): nothing to take down,
        and nothing the failure path may take for a round still running."""
        self.surface.pop("banner", None)
        self.surface.pop("page_head", None)

    def down(self, token: str, *, ending: "str | None" = None, stale: bool = False) -> None:
        """B7: the reviewing banner comes down with the round — replaced by `ending`'s (`failed`, `gave_up`), or taken
        down (`None`). This round's own; and with `stale`, when this round put none up, the one an attempt of it left
        on the page (`block.end_banner` leaves every banner but a reviewing one alone). RAISES NOTHING: an ending is
        not replaced by its banner's failure."""
        where = self.surface.pop("banner", None)
        self.surface.pop("page_head", None)
        try:
            if where is None and stale:
                where = self.where(token)
            if where is not None:
                _take_down(self.target, where, page_head=self.page is not None, ending=ending, lang=self.lang,
                           token=token)
        except Exception as exc:  # noqa: BLE001 - see above
            print(f"diffox: {self.target.repo}#{self.target.pr}: the banner over its summary is left unresolved "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)


def _banners_for(conn: Any, target: ReviewTarget, *, settings: Any, review_id: str, upgrade: "str | None",
                 bot_id: "int | None", find: Callable[..., "Optional[LivingBlock]"],
                 living: Callable[..., "Optional[Living]"], lang, surface: "dict | None") -> "Optional[_Banners]":
    """The round's `_Banners` — or `None` for a repository outside `DIFFOX_ONE_BLOCK_REPOS` and
    `DIFFOX_COMMENT_V2_REPOS` and with no identity to find a summary by, where no call is made and every ending says it
    as before the switch. Inside the second, the banners are the redrawn comment's head (`_Banners.page`).

    ONE GATE FOR EVERY ROUND THAT CAN END OVER A BANNER: a round under way (`_review_in`) and a command refused after an
    attempt of it paid and left one (`_refuse_the_command`). Written twice, the two could disagree about which pull
    requests a banner is taken down on (`CLAUDE.md`, a gate and the value it selects)."""
    page = _page_for(settings, target.repo)
    if not (_one_block_page(settings, target.repo) or page is not None) or bot_id is None:
        return None
    return _Banners(conn, target, review_id=review_id, upgrade=upgrade, bot_id=bot_id, find=find, living=living,
                    lang=lang, surface=surface, page=page)


def _the_post_wrote_over(at: "block.Where", into_block: "Optional[block.BlockResult]", *, in_the_block: bool,
                         wrote_living: bool, standing: "Optional[Living]") -> bool:
    """Whether the round's post wrote over the body its banner stood on (B4, B5, B1) — and with it the banner.

    A BLOCK: edited where it stands (B4, the block the banner is on), or moved and the old one gone (B5). An old block
    kept — reduced to the pointer, or left whole when GitHub refused to empty it — is not known to be clean.
    A SUMMARY COMMENT: written into (`wrote_living`), or taken off the page under the first block (`_off_the_page`).
    Anything else — the round wrote its summary somewhere else, or stood down — left the banner where it was."""
    if at.review:
        if not in_the_block:
            return False
        return not into_block.kept_old if into_block.moved else into_block.review_id == at.id
    return standing is not None and standing.id == at.id and (in_the_block or wrote_living)


def _rounds_before(conn: Any, target: ReviewTarget) -> "dict | None":
    """What the earlier rounds of this pull request published, for the summary's recap —
    or `None`, which the summary draws exactly as it drew a review before recaps existed.

    UNDER A SAVEPOINT, AND A FAILURE IS A JOURNAL LINE. This is read after the bill has
    settled and before the comment goes up: a failed statement would leave the review's
    transaction aborted and take the settlement with it, and a recap is not worth a review.
    `conn.transaction()` rolls the one statement back — `_keep_rows`' idiom, for its reason.
    `None` and not `{}` on failure, because `{}` says "earlier rounds ran and published
    nothing", which would print a recap nobody measured.
    """
    try:
        with conn.transaction():
            return records.findings_published_before(
                conn, target.installation_id, target.repo, target.pr, target.head_sha)
    except Exception as exc:  # noqa: BLE001 - a recap never costs a review; journalled below
        print(f"diffox: {target.repo}#{target.pr}: the earlier rounds could not be read, "
              f"so the summary carries no round recap — {exc}", file=sys.stderr)
        return None


def _paid_under(conn: Any, key: "records._ReviewKey", *, command: str,
                delivery_id: str) -> "records._ReviewKey | None":
    """The review of this commit that THIS DELIVERY has already bought an engine run for — the commit's own
    (`key`) or the one the command names under a row of its own — or `None` when it has spent nothing.

    `engine_runs.delivery_id` is the one thing on disk that says which delivery a review's money belongs to
    (`records.delivery_already_paid`), and it is written before the engine is spawned. So it is also the one
    thing that says which of a commit's two reviews a delivery WAS on an earlier attempt, whatever has
    changed since: the switch, a mapping, the installation's default."""
    for review in (key, dataclasses.replace(key, upgrade=command)):
        if records.delivery_already_paid(conn, records.review_id_for_delivery(review), delivery_id):
            return review
    return None


def _upgrade_for(conn: Any, key: "records._ReviewKey", *, command: str,
                 default: products.Choice, settings: Any, delivery_id: str) -> "str | None":
    """WHICH REVIEW OF ITS COMMIT A COMMANDED DELIVERY IS: `None` for the head's own, or the product's word
    for a review of the commit under a row of its own (`reviews.upgrade`). `default` is what this
    installation's reviews run as with no command; `settings` is the box's, whose ultra arm the command's
    product runs on (`products.product_arms`).

    🔴 FIRST, THE ONE IT ALREADY WAS (`_paid_under`). A delivery that has bought an engine run under one of
    the commit's two rows is that review on every later attempt, whatever the two questions below would
    answer NOW. Both of them can change between two handouts of one delivery — the installation's default
    is one save in Settings away, and so is another delivery publishing the commit's own review — and a
    retry that moved to the other row ran the engine again there and was charged again, with the first
    attempt's charge left standing under a row nothing would ever publish. Before an engine run is reserved
    an attempt has spent nothing, so a retry that decides afresh then costs nobody anything.

    THEN TWO QUESTIONS:

    THE HEAD'S OWN REVIEW IS PUBLISHED: by the product the command names — nothing to buy, and the caller's
    published early return says so; by another — A REVIEW UNDER A ROW OF ITS OWN, the commit's second, which
    is the case this exists for.

    IT IS NOT — no row, queued, running, paused, refused or dead, which nothing here can tell apart, because
    a worker's writes to the row are uncommitted until its review ends. If the default flow would itself run
    the product the command names, the two share the head's own identity, so one commit never gets two
    ultra reviews. Otherwise a row of its own, now: the automatic review may still land, and a person who
    asked for the other product must not wait on it or be answered by it. The fold
    (`comment.supersede_summaries`) leaves the right summary standing whichever lands last.

    🔴 NOT "IS THERE A ROW YET". The first version had that question, and answered "none → the command is
    the commit's own review": the first attempt then FILED that row, and a retry — its post having fallen
    over after the engine — read "a row, not published", moved to the commit's other row, ran the engine
    again and charged again. The two questions are about what the installation chose and whether a review is
    PUBLISHED, and neither is answered by what an attempt of this delivery leaves behind.

    SO A COMMIT THE COMMAND REVIEWED FIRST — a draft — HAS THE COMMAND'S ROW AND NO OTHER, and its own
    review is not thereby owed. When one is asked for later (the draft is made ready; somebody types the
    footer's `@diffoxai review`) it is based at the last commit ANOTHER review published, which is this
    commit: nothing is left to read, and it ends so before any model is paid (`_review_in`, at the base).
    Every later delivery for it is a duplicate for free, and that is how.

    BY THE BOOK AND NOT BY THE ARM'S NAME, for `products.choose`'s reason: which arms ARE a product is
    `pricing.book_for_arm`'s one list. BY ITS MODE, NOT THE BOOK ITSELF, both times: diffox ultra has had more than one
    book (`pricing.ULTRA`, `pricing.ULTRA_LOOK`), and a default that runs either ultra arm already runs the product
    the command names — one ultra review per commit, whichever arm the box's setting names."""
    paid = _paid_under(conn, key, command=command, delivery_id=delivery_id)
    if paid is not None:
        return paid.upgrade
    own = records.head_review(conn, key)
    wanted = pricing.book_for_arm(products.product_arms(settings.ultra_arm)[command])
    if own is not None and own.published is not None:
        return None if own.mode == wanted.mode else command
    return None if pricing.book_for_arm(default.arm).mode == wanted.mode else command


def _bound_to(status: Callable[..., None], upgrade: "str | None") -> Callable[..., None]:
    """The status seam, writing to the row in the checks list that belongs to THIS review of the commit
    (`comment.status_context`). The head's own review gets the callable it was given, untouched."""
    return status if upgrade is None else functools.partial(status, context=status_context(upgrade))


def _past_the_ceiling(reviewed: "list[str]", per_pr: int) -> bool:
    """THE AUTOMATIC PAUSE, AS ONE PREDICATE: a pull request whose reviewed heads (`records.reviewed_heads`, every one
    that ran) have reached this installation's ceiling (`preferences.resolve`'s `per_pr_cap`) has no push reviewed
    automatically — past the pause, or from the first at a ceiling of zero: Manual mode, automatic review off.

    TWO PLACES ASK IT AND NEITHER WRITES IT: a push is refused by it (`_review_in`), and a retarget's row asks it of
    the next push before it promises that push a review (`_base_changed_line`) — so the row cannot promise one the
    push path refuses."""
    return len(reviewed) >= per_pr


def _release_commits_covered(target: ReviewTarget, brought: "release_round.Brought", *, token: str,
                             request=None) -> bool:
    """Whether the release this round reviews carries what the diary says it brings, AT THE HEAD THIS ROUND REVIEWS:
    every commit `target.head_sha` has and the base branch does not (`github.compared_commits`) is one of the brought
    pull requests' commits (`github.pull_commits`) or one of their recorded `sha`s, AND every brought pull request's
    `sha` is among those commits — a pull request the diary recorded after this head is not in this release, so a stale
    round is never made free by a newer one. Nothing else is asked once the answer is known: squash merges, whose
    commits are their `sha`s, cost the one comparison.

    `False` FOR WHAT GITHUB ANSWERS AND THE GATE CANNOT TAKE AS COVERED, which charges the round as any other: a
    comparison GitHub does not list whole (250 commits or more), and a rebase merge (its commits are rewritten, so no
    pull request lists them). A READ THAT FAILS RAISES, and `_release_round` charges the round as any and keeps why
    (`release_round.GITHUB_UNREADABLE`): an unread release is not one GitHub said was not covered, and the row tells
    the two apart.
    """
    ask = request or github_api.request
    compared = github_api.compared_commits(token, target.repo, target.base_ref, target.head_sha, request=ask)
    if compared is None:
        return False
    recorded = {pull.sha for pull in brought.pulls}
    if not recorded <= compared:
        return False
    rest = set(compared - recorded)
    for pull in brought.pulls:
        if not rest:
            break
        rest -= github_api.pull_commits(token, target.repo, pull.number, request=ask)
    return not rest


def _final_head_reviewed(conn, target: ReviewTarget, number: int, *, token: str, request=None) -> bool:
    """Whether a review of pull request `number` — one of the pull requests the release this round reviews brings — ran to
    its end at the head GitHub names for it NOW (`release_round.decide`'s `final_head_reviewed`): a push after its last
    review is code nobody read, and the release that carries it is reviewed. The head is read as every other reading of a
    pull request's head is (`pulls.head_sha`, `GET /repos/{repo}/pulls/{number}`), and the rows are asked by the key the
    rest of the release is read by (`release_round.reviewed_at`), under a savepoint, as `_release_round` reads.

    A READ THAT FAILS RAISES — GitHub's, an answer with no head (`pulls.HeadUnreadable`), the rows' — and `_release_round`
    charges the round as any and keeps why (`release_round.GITHUB_UNREADABLE`): a head nobody could read is not one no
    review read, and the row tells the two apart."""
    final = head_sha(dataclasses.replace(target, pr=number), token=token, request=request)
    with conn.transaction():
        return release_round.reviewed_at(conn, target, number, final)


def _the_one_pull(release: "Optional[dict]") -> Optional[int]:
    """The number of the one pull request a release that is not reviewed again brings, as its page lists it
    (`release_round.listed`: one pull request and none more), or `None` for a list of any other shape."""
    pulls = release["pulls"] if isinstance(release, dict) and "pulls" in release else None
    if not isinstance(pulls, list) or len(pulls) != 1 or "more" not in release or release["more"] != 0:
        return None
    number = pulls[0]["number"] if isinstance(pulls[0], dict) and "number" in pulls[0] else None
    return number if type(number) is int and number > 0 else None


def _release_kept(conn, target: ReviewTarget, review_id: str) -> "Optional[dict]":
    """The decision an earlier attempt of this review kept (`records.recorded_release`), whole, or `None`: nothing kept,
    a shape this code does not know, or a read that failed, which is said and decided again. A kept `SKIP` must name the
    one pull request it was made for (`_the_one_pull`): its page says which."""
    try:
        with conn.transaction():
            kept = records.recorded_release(conn, review_id)
    except Exception as exc:  # noqa: BLE001 - an unread decision is made again
        print(f"diffox: {target.repo}#{target.pr}: the release decision this review kept could not be read "
              f"({type(exc).__name__}: {exc}); it is decided again", file=sys.stderr)
        return None
    if (kept is None or kept.get("decision") not in (release_round.SKIP, release_round.FREE, release_round.CHARGE)
            or not isinstance(kept.get("pulls"), list)
            or any(type(kept.get(key)) is not int for key in ("more", "direct", "reviewed"))
            or (kept["decision"] == release_round.SKIP and _the_one_pull(kept) is None)):
        return None
    return kept


def _release_saw(placed: dict) -> str:
    """What a release round saw, as its journal line says it: `brought=N direct=M reviewed=K`."""
    return f"brought={len(placed['pulls']) + placed['more']} direct={placed['direct']} reviewed={placed['reviewed']}"


def _release_said(conn, target: ReviewTarget, review_id: str, *, why: str, said: str) -> None:
    """A release round's one journal line, `said` (which ends on the decision) and why, and why kept on its row
    (`records.record_release_why`) under a savepoint. A reason that could not be kept is said, and costs nothing else."""
    try:
        with conn.transaction():
            records.record_release_why(conn, review_id, why)
    except Exception as exc:  # noqa: BLE001 - the round is decided either way; only the row's record of why is missing
        print(f"diffox: {target.repo}#{target.pr}: why the release was decided ({why}) could not be kept on the review "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
    print(f"{said} (why={why})", file=sys.stderr)


def _release_round(conn, target: ReviewTarget, *, review_id: str, asked_for: bool, settings, token: str, lang: str
                   ) -> "tuple[Optional[dict], str]":
    """What the release this round reviews brings, as its page lists it (`release_round.listed`, in `lang`), and what the
    round does about it (`release_round.decide`): `(listed, decision)`, or `(None, CHARGE)` for a round that is not a
    release this round can list — and that round is today's in every way, its change line included.

    DECIDED ONCE PER REVIEW. The decision is kept on the review's row with the list (`records.record_release`, which
    `complete` carries over), and a later attempt of the same review takes both as they were, so one review records one
    decision (a GitHub read that fails, a pull request the diary recorded since, would decide it differently). Somebody
    asking (`asked_for`) is the exception, decided again; another head is another review, and decides afresh. A release the
    round cannot list keeps no decision, so its retry places it afresh. (The decision said whether the round was charged
    until nothing was: cleanup 8d of the own-key program. Its words stay the record's.)

    ONE JOURNAL LINE FOR EVERY RELEASE, naming the decision, what it saw and why, so a gate that never fires is told apart
    from one that is not reached — and WHY IS KEPT ON THE ROW (`release_round.WHY`, `records.record_release_why`), which
    is what the gate's reach is counted from. In the order the round asks: the diary's rows could not be read
    (`DIARY_UNREADABLE`); the diary cannot place the release yet, no release pull request merged or the head not recorded
    (`DIARY_NOT_READY`); it brings no pull request (`release_round.unlisted`), so nothing is listed and the change line
    stands as on any round; the repository is outside the redrawn page, whose summary has no list to draw
    (`OUTSIDE_PAGE`); then `decide`'s reasons, and `GITHUB_UNREADABLE` for a question of it that raised. A round that is
    no release says and keeps nothing. A READ OR A WRITE THAT FAILS IS SAID AND COSTS NOTHING ELSE: the row and the diary
    are read and written under savepoints, as `_first_round` reads, and a GitHub read that fails is charged as any round.
    An unread release is today's round, an unread decision is made again, and one that could not be kept holds for this
    attempt.

    EVERY BROUGHT PULL REQUEST IS ASKED ABOUT AT ITS FINAL HEAD (`_final_head_reviewed`); one, reviewed there, decides
    `SKIP`, which the caller ends the round on (`_release_seen`), and `FREE` is acted on by the round's settlements.
    """
    kept = None if asked_for else _release_kept(conn, target, review_id)
    if kept is not None:
        print(f"diffox: {target.repo}#{target.pr} is a release ({_release_saw(kept)}): {kept['decision']}, as an earlier "
              "attempt of this review decided", file=sys.stderr)
        return {"pulls": kept["pulls"], "more": kept["more"]}, kept["decision"]
    try:
        with conn.transaction():
            releasing, brought = release_round.placed(conn, target)
    except Exception as exc:  # noqa: BLE001 - a release that cannot be read is charged as any round
        _release_said(conn, target, review_id, why=release_round.DIARY_UNREADABLE,
                      said=f"diffox: {target.repo}#{target.pr}: whether this round is a release could not be read "
                           f"({type(exc).__name__}: {exc}); it is charged as any round")
        return None, release_round.CHARGE
    if not releasing:
        return None, release_round.CHARGE
    if brought is None:
        _release_said(conn, target, review_id, why=release_round.DIARY_NOT_READY,
                      said=f"diffox: {target.repo}#{target.pr} is a release and the diary cannot say yet what it brings: "
                           f"{release_round.CHARGE}")
        return None, release_round.CHARGE
    listed = release_round.listed(brought, lang=lang)
    seen = {"direct": brought.direct_commits, "reviewed": sum(1 for pull in brought.pulls if pull.reviewed)}
    saw = _release_saw({**listed, **seen})
    unlisted = release_round.unlisted(brought)
    if unlisted is not None:
        _release_said(conn, target, review_id, why=unlisted,
                      said=f"diffox: {target.repo}#{target.pr} is a release ({saw}) that brings no pull request: "
                           f"{release_round.CHARGE}")
        return None, release_round.CHARGE
    if _page_for(settings, target.repo) is None:
        _release_said(conn, target, review_id, why=release_round.OUTSIDE_PAGE,
                      said=f"diffox: {target.repo}#{target.pr} is a release ({saw}) on a repository outside the redrawn "
                           f"page: {release_round.CHARGE}")
        return None, release_round.CHARGE
    try:
        decision, why = release_round.decide(
            brought, asked_for=asked_for,
            final_head_reviewed=lambda number: _final_head_reviewed(conn, target, number, token=token),
            covered=lambda b: _release_commits_covered(target, b, token=token))
    except Exception as exc:  # noqa: BLE001 - `decide` passes its questions' failures on; a failure is today's charge
        print(f"diffox: {target.repo}#{target.pr}: the release could not be decided ({type(exc).__name__}: {exc})",
              file=sys.stderr)
        decision, why = release_round.CHARGE, release_round.GITHUB_UNREADABLE
    try:
        with conn.transaction():
            records.record_release(conn, review_id, {"decision": decision, **seen, **listed})
    except Exception as exc:  # noqa: BLE001 - the decision holds for this attempt; a later one makes it again
        print(f"diffox: {target.repo}#{target.pr}: the release decision could not be kept on the review "
              f"({type(exc).__name__}: {exc}); a later attempt decides again", file=sys.stderr)
    _release_said(conn, target, review_id, why=why,
                  said=f"diffox: {target.repo}#{target.pr} is a release ({saw}): {decision}")
    return listed, decision


def _release_seen(conn: Any, delivery, target: ReviewTarget, *, number: int, release: dict, review_id: str,
                  token: str, settings: Any, review_preferences, review_lang: "str | None", label_lang: str,
                  mention: "str | None", bot_id: "int | None", post, status, living, supersede) -> Optional[int]:
    """THE RELEASE IS NOT REVIEWED AGAIN (`release_round.SKIP`): it brings one pull request, `number`, whose own review ran
    to its end at its final head, and nothing beside it, so its code is the code that review read. The round ends here,
    before the caps' gate — it spends nothing — and before anything is cloned: a short page, the status, the settlement
    `already_reviewed`, and no price, because nothing ran and there is no bill to settle.

    ONLY FOR THE HEAD THE PULL REQUEST STILL NAMES (`pulls.moved`, the read a round makes before it writes its summary). A
    delivery of an older head — GitHub's redelivery of an old push, or `reconcile`'s — with nothing newer queued is not
    stopped by `_superseded`, and its page would be written over the newer head's summary. It stands down as a head that
    moved before its review started stands down: `d.moved_free` on its commit, `moved` on its row with the head that
    replaced it, and who reviews that head handed on (`_hand_on_later`). A read that fails raises, as a round's does, and
    the delivery is asked again.

    THE PAGE GOES WHERE A ROUND WRITES ITS SUMMARY, BY THE ROUND'S OWN STEPS: `_standing_summary` names the pull request's
    summary comment and the page confirms it, `post` writes into it, and the summaries before it fold under it
    (`supersede`). A round stands down over the review a command bought of this commit (`Living.stand_down`), and so does
    this one. The page is `post`'s own render (`page.release_seen`, which the redrawn page draws for a report naming the
    pull request seen). Its list obeys the change overview's switches as a round's does (`_undrawn`, `_release_shown`), and
    its commands are every round's (`_name_the_product`): somebody who wants the release reviewed after all ticks a box,
    and a round somebody asks for is never skipped. Never a command's round itself, for that reason, so the product is the
    installation's own.

    ONE SUMMARY FOR THE PULL REQUEST'S LIFE, THE PAGE INCLUDED. On a pull request with no summary the page goes into a
    comment of its own, and its row names that comment beside its decision (`records.record_release_page`), which
    `records.living_comment` reads as the pull request's summary: the next head's round writes into the page, and so do
    this review's own later rounds — a redelivery of the head writes the page again, and a round somebody asks for on the
    commit writes its review into it. Where the summary could not be confirmed on the page, the page this review already
    put up is the one written again (`records.release_page`), as a round's later attempt writes into the placeholder its
    row names.

    THE PAGE NAMES NO COMMIT (`summary.sha_marker`), and `comment_id` stays empty, both for that asked round on this commit:
    stamped, its duplicate guard (`existing_comment`) would take this page for its review already posted — charged, and
    nothing shown; in `comment_id`, the page would be that round's placeholder (`recorded_comment_id`), which a failure of
    the round rewrites, where as the summary it stands under that round's searching head and comes back when it fails.

    SETTLED ONCE THE PAGE IS UP, so an attempt whose post fell over leaves no ending on the row, and its retry takes the kept
    `SKIP` (`_release_round`). Nothing after the settlement raises: the page's record, the status row and the fold each say
    in the journal that they failed, as a round's do.

    NOTHING ABOUT MONEY (cleanup 8d of the own-key program): the page says no charge and the head that moved says it
    without one (`d.moved_free_own_key`).
    """
    from diffox.service.preferences import choose as choose_preferences  # noqa: PLC0415

    head = (target.head_sha or "")[:12]
    overtaken = moved(target, token=token)
    if overtaken is not None:
        _label_moved(target, token=token, status=status, lang=label_lang, ran=False)
        records.settle(conn, review_id, "moved", overtaken_by=overtaken)
        print(f"diffox: {target.repo}#{target.pr} @ {head} is not reviewed again and writes no page — GitHub names "
              f"{overtaken[:12]} as the head now; nothing posted", file=sys.stderr)
        _hand_on_later(conn, delivery, target, asked_for=False)
        return None
    choice = choose_preferences(review_preferences, settings, target.repo)
    report = {"release": _release_shown(release, _undrawn(conn, target, settings=settings)),
              "release_seen": number}
    _name_the_product(report, book=pricing.book_for_arm(choice.arm), settings=settings, repo=target.repo)
    standing = _standing_summary(conn, target, review_id=review_id, upgrade=None, token=token, bot_id=bot_id,
                                 living=living)
    stood_down = standing is not None and standing.stand_down
    posted = standing.id if stood_down else post(
        target, token=token, report=report, lang=review_lang, page=_page_for(settings, target.repo), mention=mention,
        details_url=review_url_for(settings.public_url, target.installation_id, review_id),
        edit_id=standing.id if standing is not None else records.release_page(conn, review_id))
    if not stood_down:
        try:
            with conn.transaction():
                records.record_release_page(conn, review_id, posted)
        except Exception as exc:  # noqa: BLE001 - the page is up; a later round finds it by the record or folds it
            print(f"diffox: {target.repo}#{target.pr}: the page in comment {posted} could not be named on the review "
                  f"({type(exc).__name__}: {exc}); a later round folds it instead of writing into it", file=sys.stderr)
    records.settle(conn, review_id, "already_reviewed")
    try:
        status(target, token=token, state="success", description=t("d.release_seen", label_lang, pr=number),
               target_url=_posted_url(target, posted))
    except (GitHubError, OSError) as exc:
        print(f"diffox: no status row for {target.repo}#{target.pr} — {exc}", file=sys.stderr)
    try:
        folded = supersede(target, token=token, bot_id=bot_id, lang=label_lang, upgrade=None, keep_id=posted)
        if folded:
            print(f"diffox: {target.repo}#{target.pr} folded {folded} earlier summar"
                  f"{'y' if folded == 1 else 'ies'}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - an old comment is not worth a raise after the settlement
        print(f"diffox: earlier summaries not folded for {target.repo}#{target.pr} "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
    where = ("the review a command bought of this commit stands in the pull request's summary comment "
             f"{posted}, and no page is written over it" if stood_down
             else f"the page is in the pull request's summary comment {posted}"
             if standing is not None and posted == standing.id else f"the page is comment {posted}")
    print(f"diffox: {target.repo}#{target.pr} @ {head}: not reviewed again — the release brings "
          f"#{number} alone, reviewed at its final head; {where}", file=sys.stderr)
    return posted


def _words_now(target: ReviewTarget, *, token: str) -> ReviewTarget:
    """`target` with the title and body GitHub shows NOW (`pulls.words_now`), or `target` as it came when that read
    fails — said in one journal line, because the review then reads the words its delivery carried, which may be older
    than the push (`CLAUDE.md`: an absorbed error must reach the caller). Never raises: the words are worth one read,
    not the review."""
    try:
        title, body = words_now(target, token=token)
    except Exception as exc:  # noqa: BLE001 - the delivery's copy is the fallback, and the line below says it was used
        print(f"diffox: could not read {target.repo}#{target.pr}'s title and body from GitHub "
              f"({type(exc).__name__}: {exc}); the review reads the copy its delivery carried", file=sys.stderr)
        return target
    return dataclasses.replace(target, title=title, body=body)


def _review_in(conn, delivery, target: ReviewTarget, *, token, settings,
               google_api_key, root, run, post, status, existing,
               openrouter_api_key=None, anthropic_api_key=None,
               anthropic_backup_key=None,
               own_key_for: "Callable[[Any, int], str | None] | None" = None,
               bot_id, mention: "str | None" = None, command: "str | None" = None,
               surface: "dict | None" = None, token_for=None,
               removing: "threading.Event | None" = None,
               react: Callable[..., Optional[int]] = post_reaction,
               unreact: Callable[..., bool] = remove_reaction,
               notice: Callable[..., Optional[int]] = post_refusal_notice,
               addressed: Callable[..., dict] = addressed_findings.settle,
               supersede: Callable[..., int] = supersede_summaries,
               living: Callable[..., "Optional[Living]"] = living_summary,
               found_block: Callable[..., "Optional[LivingBlock]"] = living_block,
               publish_block: Callable[..., "block.BlockResult"] = block.publish,
               judge: Callable[..., "addressed_findings.Judged"] = addressed_findings.judge) -> Optional[int]:
    work = pathlib.Path(root)
    clone = work / "repo"
    # 🔴 THE WORKING DIRECTORY IS THE WORKSPACE, NEVER THE CLONE. `envfile.load_env()`
    # reads `.env` relative to CWD, so a CWD inside the clone would read a file the
    # customer wrote. `engine.engine_env` exports the real key over it; this is the
    # second half of the same guarantee.
    cwd = str(work)

    key = records._ReviewKey(installation_id=target.installation_id, repo=target.repo,
                             pr=target.pr, head_sha=target.head_sha or "")
    # THE PRODUCT, READ BEFORE THE ROW IS CHOSEN: a command's identity depends on what this installation's
    # reviews run as without one (`_upgrade_for`). Read here for THAT ALONE: everything the review itself
    # uses is resolved again below, once the row is held (`review_preferences`).
    from diffox.service.preferences import (choose as choose_preferences, resolve as resolve_preferences,  # noqa: PLC0415
                                            skipped_by as preferences_skipped_by)
    identity_preferences = resolve_preferences(conn, target.installation_id, target.repo,
                                               repository_id=target.repository_id)
    # WHICH REVIEW OF THIS COMMIT, FOR A DELIVERY THAT NAMED A PRODUCT. Everything below is keyed by the id
    # this picks, so a commanded review of a commit has a row, a placeholder, a charge and an ending of its
    # own, and the published early return under it means "THIS review is up" for either.
    upgrade = None if command is None else _upgrade_for(
        conn, key, command=command, default=choose_preferences(identity_preferences, settings, target.repo),
        settings=settings, delivery_id=delivery.delivery_id)
    if upgrade is not None:
        # ITS OWN ROW IN THE CHECKS LIST AND ITS OWN "ALREADY POSTED", bound once here so no call below can
        # forget which review it is speaking for. ON `surface` BEFORE THE FIRST LABEL, because the caller's
        # failure path writes one too and cannot ask this function which row it was writing to.
        status = _bound_to(status, upgrade)
        existing = functools.partial(existing, upgrade=upgrade)
        if surface is not None:
            surface["upgrade"] = upgrade
        print(f"diffox: {target.repo}#{target.pr} @ {(target.head_sha or '')[:12]} is reviewed with "
              f"{products.NAMES[upgrade]} under a row of its own — delivery {delivery.delivery_id}, "
              "beside whatever review the commit has or gets of its own", file=sys.stderr)

    # 🔴 THE ROW FIRST, BECAUSE A MENTION HAS NONE. The front door files a `reviews` row
    # when it queues a `pull_request`; an `issue_comment` names no head SHA, so this is
    # the first moment the row CAN exist. `remember_review` is an upsert, so a head the
    # front door already filed keeps its row.
    review_id = records.remember_review(conn, dataclasses.replace(key, upgrade=upgrade))
    # 🔴 HELD BEFORE IT IS READ. The gate below could not see a review still running under another delivery's open
    # claim, so a push and a mention two seconds apart both reviewed one head (`records.hold_review`
    # says why the upsert above did not stop it). A second delivery waits here for the first to finish: a published
    # review ends it below, and anything else lets it go on as any later delivery would.
    # `test_a_SECOND_DELIVERY_while_the_first_is_REVIEWING_waits_for_it_and_ends_on_its_published_review`.
    records.hold_review(conn, review_id)
    if target.repository_id is not None:
        conn.execute("UPDATE reviews SET repository_id = %s WHERE review_id = %s",
                     (target.repository_id, review_id))
    # 🔴 THE SETTINGS THIS REVIEW USES ARE READ AFTER THE WAIT, NOT BEFORE IT. The hold above can wait the whole
    # length of another delivery's review, and a customer who switched this repository to Manual or changed its
    # sensitivity meanwhile must not be charged for an automatic review on what the settings said before. Its
    # ceiling, its sensitivity and its product all come from this one resolution; `identity_preferences` above
    # only chose which row this is. A command's product does not depend on it (`products.choose` puts the
    # command before the stored product), so the row and the run cannot disagree about a commanded review.
    # `test_settings_changed_while_the_review_waits_are_the_ones_it_uses`.
    review_preferences = resolve_preferences(conn, target.installation_id, target.repo,
                                             repository_id=target.repository_id)

    # 🔴 A HEAD WHOSE REVIEW IS ALREADY ON THE PULL REQUEST ENDS HERE, BEFORE THE STATUS.
    # That row, its comment id, its ledger line and the commit's status are SHARED by every
    # delivery on this head — a mention, a redelivery — and every ending below acts on the
    # head while `paid` speaks for the delivery. So a second delivery that failed rewrote
    # the first's published comment into a failure note, refunded its legitimate charge and
    # labelled the commit "not reviewed" (engine timeout, engine crash, clone timeout, a
    # moved head: all measured 2026-09-21). And it could publish nothing when it SUCCEEDED
    # either: `existing()` finds this comment and returns it, one comment per commit. Ending
    # here buys no clone and no engine run, and leaves every shared surface as the first
    # delivery left it. `test_a_SECOND_DELIVERY_on_a_PUBLISHED_head_ends_before_it_can_touch_
    # the_first` is the three doors; the two `SECOND_DELIVERY` tests beside it are the gates.
    published = records.published_comment(conn, review_id)
    if published is not None:
        print(f"diffox: {target.repo}#{target.pr} @ {(target.head_sha or '')[:12]} already "
              f"carries its published review (comment {published}); delivery "
              f"{delivery.delivery_id} ends without touching it", file=sys.stderr)
        return published

    # 🔴 THE ROW GOES UP BEFORE THE CLONE, AND THE SILENCE IT REPLACES WAS THE DEFECT.
    # A review takes about 75 seconds, and for all of them a pull request carried nothing
    # from us — so a customer could not tell "diffox has not started" from "diffox is
    # dead", which is the distinction this repository refuses to collapse everywhere
    # except, until now, the surface they actually read.
    #
    # `pending` and never `failure` — `comment._STATES` refuses the third one by
    # construction, and the reason is in that constant.
    # 🔴 THE LANGUAGE IS RESOLVED BEFORE THE FIRST THING A READER SEES. It used to be
    # read a hundred lines below, next to the comment — so every STATUS row this review
    # writes (`reviewing…`, the cap, the pause, the head-moved note, and the result)
    # spoke English at a Turkish installation, in the box above the comment and before
    # any click. One resolved value, every half: the same rule the `engine_env` comment
    # states for the engine and the comment, applied to the surface that comes first.
    chosen_lang = records.installation_lang(conn, target.installation_id)
    # RAW, AND THE NEXT TWO LINES ARE WHY. This is what the ENGINE and the COMMENT get.
    review_lang = chosen_lang or settings.default_lang
    # 🔴 TWO VALUES, AND THE DIFFERENCE IS DELIBERATE. The ENGINE gets the raw choice: a
    # customer who asked for `de` must not have the service quietly downgrade them, and
    # `test_handler.py::test_the_LANGUAGE_REACHES_THE_ENGINE_and_NULL_means_the_service_default`
    # pins that. The LABELS call `t()`, which RAISES on a language this surface has no
    # table for — so an installation set to `de` would have died at the first status row,
    # before the review started. `for_tenant` answers the default instead of raising — and
    # it is `for_tenant` and not `resolve` because one process serves many installations,
    # and `resolve` reaches `PROOFREAD_LANG` in the HOST environment for an absent choice.
    #
    # ⚠️ A STALE COMMENT SAT ABOVE `review_lang` SAYING "RESOLVED, NOT RAW". It was true
    # of a first draft that resolved BOTH values, survived the reversal that split them,
    # and then contradicted the line below it — telling a maintainer that `review_lang`
    # was safe to hand to `t()`.
    label_lang = for_tenant(review_lang)
    # 🔴 HANDED UP HERE, NOT BESIDE THE PLACEHOLDER'S ID THREE HUNDRED LINES DOWN. The
    # caller's failure path cannot read the installation's row, so `surface` is how the
    # resolved language crosses that line — and it used to cross it only inside
    # `if pending_id is not None`, which is reached after the clone, the cap and the
    # engine. A review that died before that (a database error, a token that expired, a
    # clone that would not open) left the caller with an empty dict and put the module
    # default — Turkish — on a German installation's merge box. Written the moment it is
    # known, which is the same moment the FIRST status row uses it.
    if surface is not None:
        surface["lang"] = label_lang
    _label_pending(target, token=token, status=status, lang=label_lang)
    # THE SUMMARY SAYS WHAT IS HAPPENING TO IT, INSIDE THE SWITCH (one-review-block B3, B6, B7): `None` outside it, and
    # with no identity to find a summary by — no call is made and every path below is the one before the switch.
    # `stale_banner` is what the endings that can run before the banner goes up are handed (`_give_up`,
    # `_refuse_if_capped`): it takes down a reviewing banner a round left on the page when its worker died.
    banners = _banners_for(conn, target, settings=settings, review_id=review_id, upgrade=upgrade, bot_id=bot_id,
                           find=found_block, living=living, lang=label_lang, surface=surface)
    stale_banner = functools.partial(banners.down, stale=True) if banners is not None else None

    # 🔴 INCREMENTAL, AND THE PAUSE THAT COMES WITH IT. A push to an open pull request is
    # a review now (`webhook.TRIGGERING_PR_ACTIONS`), which is what every hosted reviewer
    # does — and reviewing the WHOLE branch on every push is what makes that unaffordable.
    # The base is the last head this pull request was reviewed at, so a push pays for its
    # own commits and not for the ones already reported on.
    reviewed = records.reviewed_heads(
        conn, installation_id=target.installation_id, repo=target.repo, pr=target.pr)
    # `reviewed_heads` reads only rows that actually RAN, so the row this delivery just
    # filed — which has no `dollars` yet — is not among them. What is left is the count of
    # reviews performed, which is what the ceiling is a ceiling on.
    #
    # 🔴 AND THE PAUSE IS FOR AUTOMATIC REVIEWS ONLY. A `@diffox-ai` mention is a person
    # ASKING, and the paused row's own text tells them to ask — so pausing the mention
    # closes the exit this feature promises, in the same change that promises it.
    asked_for = delivery.event in MENTION_EVENTS
    # 🔴 WHOSE MONEY, AND THE ATTEMPT NUMBER WAS NEVER ABLE TO SAY. This asks about THIS
    # DELIVERY: did the run it is a retry of already spend. `already_paid_for` answers
    # about the HEAD — `remember_review` is an upsert, so every delivery that ever touched
    # this head reads one row — and a threshold over `attempts` was the proxy that stood in
    # for the difference. Both settings of it are wrong, which is how it was found:
    #
    #   `> 1` refunds at attempt 2 — and a SECOND delivery on a head an earlier one
    #         published and was rightly charged for reads that payment as its own.
    #         Measured here: `refund $0.49` against a review that had posted its comment.
    #   `> 2` never refunds at attempt 2 — so OUR OWN delivery's charged retry, refused by
    #         the ceiling one handout after it paid, ended `done` with the money gone.
    #
    # `engine_runs.delivery_id` records who spent it, so the question is answerable and the
    # attempt number is not consulted. `records.delivery_already_paid` carries the rest of
    # the argument, including what a row too old to be attributed answers. In
    # `test_a_paid_review_refused_by_a_gate_is_refunded.py`,
    # `test_a_SECOND_DELIVERY_meeting_the_CEILING_does_not_end_the_first` is the control
    # and `test_an_UNATTRIBUTABLE_payment_meeting_the_CEILING_is_not_ended_as_ours` is the
    # fallback.
    #
    # READ HERE, ABOVE THE CEILING, because the ceiling branch returns before the
    # re-payment guard below and would otherwise reach no paid ending at all.
    paid = records.delivery_already_paid(conn, review_id, delivery.delivery_id)
    # THE CUSTOMER'S NUMBER, RESOLVED ONCE — an installation that set `pr_review_cap`
    # uses its own, a NULL uses the deployment's, and `0` means nothing is reviewed
    # automatically at all. Read here beside the other per-installation choices, from
    # this connection, for the reason that block gives.
    per_pr = review_preferences.per_pr_cap
    # WHETHER THIS ACCOUNT'S WORK RUNS ON ITS OWN KEY, ASKED ONCE BEFORE THE FIRST ENDING THAT SAYS ANYTHING (`_keyed`): the
    # pause below, the release page, the key's gate before the clone and a head a force-push took away all read it, so
    # the gate that lets a review run for its key and the sentences that stop saying "nothing is charged" search one set
    # (step 6 of the own-key program). Once the key is resolved, the resolved key answers (`key_owner`).
    keyed = _keyed(conn, target.installation_id, own_key_for)
    # THE REPOSITORY'S BRANCHES TO SKIP (`preferences.skipped_by`): a pull request into one
    # of them is not reviewed on its own, and a mention still reviews it — the ceiling's exit, at the ceiling's door. Read
    # from the settings resolved after the wait, for `review_preferences`' reason.
    skipped = None if asked_for else preferences_skipped_by(target.base_ref, review_preferences.skip_branches)
    if not asked_for and (skipped is not None or _past_the_ceiling(reviewed, per_pr)):
        # NOT A FAILURE, and it must not read as one. The delivery is done, the row stays
        # as the front door filed it, and the surface says why rather than going quiet —
        # a customer who cannot tell "paused" from "broken" is the distinction this
        # service refuses to collapse everywhere else.
        #
        # AND A CEILING OF ZERO IS NOT A PAUSE. "paused after 0 commits" describes a
        # count nobody took: nothing was reviewed and nothing was declined for having
        # been reviewed enough. It is the automatic half switched off, which is a
        # different sentence and a different notice, with the same exit — the mention.
        # `<= 0` AND NOT `== 0` — AND NOT BECAUSE A NEGATIVE CAN HAPPEN. The CHECK on the
        # column refuses one and both write paths refuse one before that, so `< 0` is
        # unreachable and this line is not fixing a bug; the first version of this comment
        # claimed a failed-migration window as though it were observable, which is the
        # prose-over-code defect this repository names. What it IS: every non-positive
        # ceiling means one thing here — nothing is reviewed automatically — so the
        # comparison says that rather than naming one member of the set and leaving the
        # rest to the branch that would print "paused after 0 commits".
        off = per_pr <= 0
        # A SKIPPED BRANCH SAYS ITS OWN SENTENCE, unless automatic review is off altogether, which is the wider fact; and it
        # is said OVER a pause, because a setting the customer typed is the reason a reader can act on, and a count is not.
        skip = skipped is not None and not off
        if paid:
            # A RETRY OF A PAID REVIEW IS NOT A PAUSE, and this arm sits above the
            # re-payment guard that used to be the only place holding the ending — so it
            # reached the refund at no attempt number at all. `reviewed` counts this
            # review's own completed head, which is how a first attempt that ran can be
            # what closes the ceiling on the retry.
            #
            # THE REASON READS `off` FOR THE ARGUMENT THE LINES ABOVE MAKE: a ceiling of
            # zero declined nothing for having been reviewed enough, so a journal line
            # naming a count there would be a count nobody took.
            # ONLY THE COMMAND GETS PAST THIS ENDING: a mention is not bounded by the ceiling, and the
            # next push meets it again — so the note does not offer one (`push=False`).
            _give_up_paid(conn, target, review_id=review_id, token=token, status=status,
                          lang=label_lang, retry=_retry_command(mention, command), push=False,
                          why=("automatic review is off for this installation" if off
                               else f"pull requests into {skipped} are skipped in this repository's settings" if skip
                               else f"the pull request's ceiling of {per_pr} reviewed "
                                    "commits refused the retry"), banner=stale_banner)
            return None
        # WHERE THE CEILING WAS SET IS WHERE THE LINK GOES. A repository put in Manual mode on its own row
        # (`preferences.resolve` names the source) is changed on the Repositories view; the account's
        # per-pull-request ceiling is on the Settings tab's first view. The status row and the notice are one
        # refusal, so they carry the one address.
        lifted_at = (repositories_url_for(settings.public_url, target.installation_id)
                     if skip or (off and review_preferences.sources["mode"] == "repository")
                     else limits_url_for(settings.public_url, target.installation_id))
        _label_paused(target, token=token, status=status, reviewed=len(reviewed),
                      lang=label_lang, mention=mention, automatic_off=off,
                      skipped_branch=skipped if skip else None, target_url=lifted_at)
        # B6: INSIDE THE SWITCH THE PAUSE IS SAID OVER THE SUMMARY, and the separate notice is not posted; the status row
        # above is the same either way. A PAUSE ONLY: a ceiling of zero is not one (`notice_body`'s `auto_off`), and the
        # pause banner's sentence would name a count nobody took — so automatic review switched off keeps its notice,
        # and takes down a reviewing banner left standing, as every ending that says something in the thread does.
        on_the_summary = (banners is not None and not off and not skip
                          and banners.paused(token, reviewed=len(reviewed), mention=mention))
        if skip:
            # A SKIPPED BRANCH POSTS NOTHING IN THE CONVERSATION: the team that asked for
            # it asked for less on these pull requests, and the status row above says why and links the setting. A reviewing
            # banner a dead round left standing is still taken down, as every ending here does.
            if banners is not None:
                banners.down(token, stale=True)
        elif not on_the_summary:
            if off and banners is not None:
                banners.down(token, stale=True)
            _say_why(notice, target, token=token, kind="auto_off" if off else "paused",
                     lang=label_lang, settings=settings, mention=mention,
                     reviewed=len(reviewed), settings_url=lifted_at)
        print(f"diffox: {target.repo}#{target.pr} "
              + ("not reviewed — automatic review is off for installation "
                 f"{target.installation_id}" if off else
                 f"not reviewed — pull requests into {skipped} are skipped in the repository's settings" if skip else
                 f"paused after {len(reviewed)} reviewed commits")
              + ("; the summary says so" if on_the_summary else "")
              + "; a mention still reviews", file=sys.stderr)
        # 🔴 THE ROW SAYS WHICH ENDING THIS WAS. The comment above is right that a pause
        # is not a failure and right that the SURFACE says so — and the row said nothing,
        # so 6.7% of production rows sat at `{"queued": true}` forever and every reader
        # of the record saw `running`.
        records.settle(conn, review_id, "paused")
        return None

    # 🔴 THE HEADS BEFORE THIS ONE, AND A RETRY IS WHY THE FILTER IS NOT A CONDITION.
    # This read `reviewed[-1] if target.head_sha not in reviewed else origin/<base>`,
    # whose intent is right — never base a review at its own head, or the diff is empty —
    # and whose shape is wrong on the one path that reaches here twice. On a RETRY,
    # attempt 1 has already stamped THIS head `completed`, so `head_sha in reviewed` is
    # true, the whole expression collapses to the branch point, and the second attempt
    # buys a FULL-branch review: bigger than the one it is replacing, over commits an
    # earlier review already published findings on, and paid for again.
    #
    # Dropping this REVIEW rather than giving up on the list keeps both halves: a retry is
    # incremental against the head before it, and a retry of a FIRST review — nothing
    # earlier to be incremental against — still gets the branch point.
    #
    # 🔴 THIS REVIEW, AND NOT THIS HEAD (`but=review_id`). The two were one thing while a commit
    # had one review. It can have two (`reviews.upgrade`), and the OTHER review of this commit is
    # a review somebody published: based there, this one finds nothing left to read, and that is
    # the right answer rather than an accident. A commit the command reviewed first — a draft —
    # used to buy its own review all over again when the draft was made ready, or when somebody
    # typed the footer's `@diffoxai review` under ultra's summary: the whole pull request, read
    # by the lesser product after the dearer one, a second charge, and a summary that folded
    # itself on arrival. And where ultra is the default, a commit a command had already bought
    # ultra's review of was reviewed by ultra a second time. `prepare` ends both by the name
    # that has always meant it — nothing to review — before any model is paid.
    #
    # 🔴 THE BASE IS THE LAST HEAD THAT PUBLISHED, AND THE CEILING ABOVE COUNTED EVERY
    # HEAD THAT RAN — two questions of one table, deliberately answered apart. An
    # abandoned or given-up review is a paid run (it counts toward the bill's ceiling)
    # whose commits nobody ever saw (it must not be the base); `reviewed_heads` says why.
    #
    # 🔴 A REVIEW A COMMAND ASKED FOR BY PRODUCT READS EVERYTHING THAT PRODUCT HAS NOT. Its base is the
    # last commit a review PRICED BY THAT PRODUCT'S BOOK published, and the base branch when there is
    # none — the whole pull request, the first time the command is typed where diffox has been
    # reviewing push by push. Based at the last head ANYTHING published it would be sold the latest
    # push alone, which is often a typo fix. Every other review keeps the base it always had, an ultra
    # one before it included.
    #
    # 🔴 AND ONLY A REVIEW MADE AGAINST THIS BASE BRANCH IS A BASE (`base_ref`; `records.reviewed_heads` says why
    # and what a row from before the column reads as). A pull request retargeted from `main` to `release` kept
    # its incremental base, and its next push was reviewed as a continuation of a review read against another
    # branch — another diff, another fork point, other rules. Asked of the row because the event is not a
    # trigger (`webhook.TRIGGERING_PR_ACTIONS` says why), so a retarget is seen by the push that follows it.
    question = dict(installation_id=target.installation_id, repo=target.repo, pr=target.pr, published_only=True,
                    mode=None if command is None else pricing.book_for_arm(
                        products.product_arms(settings.ultra_arm)[command]).mode,
                    but=review_id)
    published = records.reviewed_heads(conn, **question, base_ref=target.base_ref)
    # THE PULL REQUEST'S OWN BASE BRANCH, SPELLED ONCE for every place below that hands it on: a first round's
    # base, the fallback of a later round that cannot be incremental, the fork-point question, the touch picture's
    # base — and, on EVERY round, where `prepare` reads the rules: at this branch's tip (`spec_base`, at its call),
    # never at a merge base or a fork point, both of which the pull request's author decides.
    branch_point = f"origin/{target.base_ref}"
    wanted_base = published[-1] if published else branch_point
    # SAID WHEN THE BASE BRANCH IS WHY THE ROUND READS EVERYTHING, which nothing else in the record can say: a first
    # round reads everything too. Asked only when no review of this base qualified, so a round with one pays nothing.
    if not published and records.reviewed_heads(conn, **question):
        print(f"diffox: {target.repo}#{target.pr}'s published reviews were made against another base branch; "
              f"reviewing the whole pull request from {branch_point}", file=sys.stderr)

    # 🔴 AND THE MODEL IS NOT PAID FOR TWICE FOR ONE DELIVERY. `dollars` is non-NULL only
    # after a review has completed, so reaching here on a RETRY with a completed row means
    # the review ran and something after it — the comment, the settlement — did not. The
    # engine's output is gone with its workspace, so re-running is the only way to publish
    # and it costs a full review every time; `queue.MAX_ATTEMPTS` would buy
    # `MAX_ATTEMPTS - 1` more.
    #
    # This was written down as a known exposure and deliberately not guarded.
    # It then cost money twice in one afternoon — 2026-08-26, once on a `pull_request` and
    # once on a mention — which is the measurement that turned "a decision for later" into
    # this. ONE re-run is still allowed: `attempts` counts this handout, so the first
    # retry runs and the rest do not, and a NEW delivery starts over at 1 so a human can
    # always ask again.
    #
    # 🔴 `already_paid_for` AND NOT THE DELIVERY-SCOPED QUESTION THE CEILING ARM ASKS, AND
    # THE TWO ARE NOT INTERCHANGEABLE HERE. This guard's job is to stop the ENGINE running
    # a second time on a head that has already been paid for, by anyone — narrowing it to
    # this delivery would let a second delivery buy a full review of a head it can read the
    # payment for, which is the exposure that cost money twice in one afternoon. The refund
    # is delivery-scoped; the refusal is head-scoped. Asked inline because it is this
    # guard's condition alone.
    if delivery.attempts > 2 and records.already_paid_for(conn, review_id):
        # 🔴 THE SURFACE IS ENDED HERE, BECAUSE NOBODY ELSE WILL. `return None` is "done"
        # to the worker, so the commit status the attempt's own `_label_pending` wrote
        # stays "reviewing…" for good, and the placeholder the previous attempt turned
        # into "it is tried again automatically" is left promising a retry that this
        # branch exists to refuse. Measured on one review: status "inceleniyor…"
        # from 13:23 UTC on, a notice saying "up to 5 times", and a 44¢ charge for a
        # comment that never appeared. `_give_up_paid` is that ending, and it is a
        # function because every other gate that can refuse a paid delivery needs the
        # same one — a count of them is not written here, because the count moved the
        # day one more arm gained the ending and a number in a comment does not.
        if paid:
            _give_up_paid(conn, target, review_id=review_id, token=token, status=status,
                          lang=label_lang, retry=_retry_command(mention, command),
                          why=f"not paying for it again (attempt {delivery.attempts})", banner=stale_banner)
        else:
            # 🔴 SOMEBODY ELSE'S MONEY, AND THE ENDING IS THIS DELIVERY'S. The refusal is
            # head-scoped for the reason above; the ending was not, and `_give_up_paid`
            # gives back whatever charge the review ROW carries, stamps the row
            # `already_paid` and rewrites the comment it names — and that row is shared
            # by every delivery on this head. A mention on a head another delivery had
            # reviewed and published, dying twice before its own engine ran (a token
            # mint, a clone), reached here with nothing of its own to give back: it
            # refunded THAT delivery's price, replaced its published comment with a
            # give-up note and labelled its review failed (found 2026-09-13). `paid` is
            # the delivery-scoped answer the gates ask, read above the ceiling; what is
            # ended here is this delivery's own surface and nothing on the row.
            print(f"diffox: {target.repo}#{target.pr} not paying for it again (attempt "
                  f"{delivery.attempts}); this delivery paid for nothing, so nothing is "
                  "given back", file=sys.stderr)
            _label_failed(target, token=token, status=status, lang=label_lang)
        return None

    # 🔴 THE CEILING, BEFORE A BYTE IS FETCHED. It is asked again below, where the MODEL
    # spend leaves — that is where its own comment argues it belongs, and it stays. But a
    # clone is money too: bandwidth, disk on the box that also holds PostgreSQL, and the
    # whole of the single worker's attention. 111 lines of it used to run before the
    # ceiling was consulted, so anyone able to comment on an allowlisted repository could
    # force unbounded full clones of it AFTER the day's budget was spent — on a public
    # repository, every GitHub account. `clone_command` takes the full history with no
    # `--depth` and no `--filter`, so for a monorepo one refused delivery is gigabytes.
    #
    # A RELEASE IS PLACED BEFORE IT, ONCE PER REVIEW, AND CARRIED THROUGH THE ROUND (`_release_round`): the page lists what
    # it brings in the change line's place, so no sentence is written for it; and a release whose brought pull requests were
    # each reviewed at their final heads is reviewed without a charge (`release_round.FREE`), on every ending that settles a
    # price but the one whose own words say the run was charged (a head that moved). Somebody asking (`asked_for`) is
    # charged as ever, and a release that brings no pull request lists nothing (`release` is `None`), so its round is
    # today's, sentence included. THE LANGUAGE THE SUMMARY SPEAKS (`i18n.speaking`) IS RESOLVED HERE, once, for the list
    # and for everything below that writes in it.
    change_lang = i18n.resolve(review_lang)
    release, release_decision = _release_round(conn, target, review_id=review_id, asked_for=asked_for,
                                               settings=settings, token=token, lang=change_lang)
    # AND A RELEASE THAT BRINGS ONE PULL REQUEST, REVIEWED AT ITS FINAL HEAD, IS NOT REVIEWED AGAIN (`release_round.SKIP`):
    # it ends here, before the gate below — it spends nothing, so a missing key or a cap does not apply — with a page in the
    # summary and no price (`_release_seen`). The gate's first question is not a ceiling and still holds: an account we
    # shut off is written nothing (`_shut_off`), and the gate refuses it as it refuses any round. A KEPT `SKIP` IS ASKED
    # AGAIN WHAT A FRESH ONE WAS ASKED WHEN IT WAS MADE: the page is the redrawn comment's (`_page_for`), so a repository
    # taken off it since is reviewed as any round; and a row whose engine already ran (`records.already_paid_for`) is a
    # review somebody paid for and is owed, never a page that says nothing was charged.
    seen = _the_one_pull(release) if release_decision == release_round.SKIP else None
    if (seen is not None and _page_for(settings, target.repo) is not None and _shut_off(conn, target) is None
            and not records.already_paid_for(conn, review_id)):
        return _release_seen(conn, delivery, target, number=seen, release=release, review_id=review_id, token=token,
                             settings=settings, review_preferences=review_preferences, review_lang=review_lang,
                             label_lang=label_lang, mention=mention, bot_id=bot_id, post=post, status=status,
                             living=living, supersede=supersede)
    # THE KEY'S GATE ASKS WHETHER THE ACCOUNT STORES A KEY OF ITS OWN: asked of the same seal the key is resolved from below
    # (`records.holds_own_key`), and only where a key will be resolved at all (`own_key_for`), so the gate and the work search
    # one set — `keyed`, the one read of both. (A release round's FREE decision waived the charge here, until nothing was
    # charged: cleanup 8d of the own-key program. The decision is still the row's record, `records.record_release`.)
    if _refuse_if_capped(conn, target, review_id=review_id, token=token, status=status,
                         settings=settings, lang=label_lang, notice=notice,
                         mention=mention, delivery_id=delivery.delivery_id, banner=stale_banner,
                         own_key=keyed):
        return None

    by_commit = None
    try:
        # A killed clone leaves its folder, and git clones into no folder that holds anything.
        cloned = _from_github(run, engine.clone_command(target, str(clone)), target=target, cwd=cwd,
                              env=engine.clone_env(token), afresh=lambda: shutil.rmtree(clone, ignore_errors=True))
        if cloned.returncode != 0:
            raise WorkerError(
                f"could not clone {target.repo} for #{target.pr} (git exited "
                f"{cloned.returncode})"
            )

        # 🔴 THE COMMIT WE WERE ASKED TO REVIEW IS NOT NECESSARILY IN THE CLONE. See
        # `engine.fetch_head_command`: a fork's branch lives in another repository, and a
        # merged branch is deleted. `refs/pull/{n}/head` is where GitHub keeps it either
        # way. This runs INSIDE the clone and costs one round trip; without it `prepare`
        # exits 1 and says only that.
        fetched = _from_github(run, engine.fetch_head_command(target), target=target, cwd=str(clone),
                               env=engine.clone_env(token))
        if fetched.returncode != 0:
            # A PULL REQUEST OPENED SECONDS AGO MAY HAVE NO `refs/pull/{n}/head` YET, and its commit is there all the
            # same (`engine.fetch_head_by_commit_command`). Raised here, it was a "not reviewed" on the pull request
            # until the next handout, two minutes later.
            by_commit = _from_github(run, engine.fetch_head_by_commit_command(target), target=target, cwd=str(clone),
                                     env=engine.clone_env(token))
            if by_commit.returncode != 0:
                raise WorkerError(
                    f"could not fetch the head of {target.repo}#{target.pr} (git exited "
                    f"{fetched.returncode}, and {by_commit.returncode} for its commit); GitHub "
                    f"keeps it at refs/pull/{target.pr}/head, so either the pull request is "
                    "gone or the token cannot read this repository"
                )
            print(f"diffox: {target.repo}#{target.pr}: refs/pull/{target.pr}/head could not be fetched (git exited "
                  f"{fetched.returncode}), so the head was fetched by its commit {target.head_sha[:12]}",
                  file=sys.stderr)
    except subprocess.TimeoutExpired as exc:
        # 🔴 A CLONE THAT DID NOT FINISH IN `TIMEOUT_S` WILL NOT FINISH IN `TIMEOUT_S` ON
        # THE NEXT HANDOUT, its second connection included (`_from_github`). Left uncaught, this reached `worker.run_once`, which returned
        # the delivery to `pending`, and `queue.MAX_ATTEMPTS` bought `MAX_ATTEMPTS - 1`
        # more full clones.
        # `WorkerError` (a clone that FAILED) still propagates and is still retried, which
        # `test_a_failed_clone_is_a_vetted_error_naming_the_repo_and_not_the_token` keeps.
        #
        # `paid=paid`, NOT `paid=False`. A first-attempt clone that never ran the engine
        # passed `already_paid_for` every time, and `paid` reads `False` for it exactly
        # like any other untouched delivery — but `paid` is the same delivery-scoped flag
        # the ceiling, key and days-cap gates above already reuse, and a RE-clone (a
        # retry whose earlier attempt already ran the engine) can time out here too.
        # `paid=False` unconditionally would settle `timed_out` instead of `already_paid`
        # over an engine that ran. Found on this catch's own first review round.
        _give_up(conn, target, review_id=review_id, token=token, status=status,
                 lang=label_lang, paid=paid, retry=_retry_command(mention, command),
                 why=f"`{' '.join(str(a) for a in exc.cmd[:2])}` timed out after "
                     f"{engine.TIMEOUT_S}s", banner=stale_banner)
        _settle_reactions(target, surface, token=token, clean=False, react=None,
                          unreact=unreact)
        return None

    # 🔴 AND NEITHER DOES THE HEAD WE WERE ASKED ABOUT, WHICH THE FETCH ABOVE CANNOT SAY.
    # The refspec is `+refs/pull/{n}/head` — the `+` follows a force-push to the CURRENT
    # head — so a head abandoned between the webhook and the claim is simply not in this
    # clone, and the fetch that failed to bring it exits 0. Only the BASE was ever asked
    # for (the block below); the head went to `prepare`, which exited 1 saying only that,
    # which is a `WorkerError`, which is FIVE full clones of a customer's repository over
    # a commit nothing was wrong with — back to back, ahead of the newer delivery for the
    # head that replaced it.
    #
    # ENDED, NOT RAISED, and the sibling of the empty diff fixed 2026-09-02: a head that
    # moved is an ENDING. A retry would clone the same missing commit, so there is nothing
    # here for one to find. `moved()` is not asked — it is a GitHub round trip to confirm
    # what git has already answered, and the answer is the same either way: this commit
    # cannot be reviewed. Whether the head that replaced it gets reviewed is `_hand_on`'s
    # question; this comment used to answer it by assumption, and once it was wrong.
    #
    # NOTHING IS OWED ON THE SURFACE BUT THE PENDING ROW, which `_label_moved` resolves.
    # The placeholder comment goes up AFTER `prepare`, so on this path there is none, and
    # no money has left: the reservation is taken below.
    present = run(engine.has_commit_command(target.head_sha), cwd=str(clone),
                  env=engine.clone_env(token))
    if present.returncode != 0:
        _label_moved(target, token=token, status=status, lang=label_lang, ran=False)
        print(f"diffox: {target.repo}#{target.pr} names {(target.head_sha or '')[:12]} "
              f"and this clone does not have that commit — a force-push abandoned it "
              f"before the review started", file=sys.stderr)
        records.settle(conn, review_id, "moved")
        _hand_on_later(conn, delivery, target, asked_for=asked_for)
        return None

    # A HEAD FETCHED BY ITS COMMIT IS IN THE CLONE WHETHER OR NOT THE PULL REQUEST STILL NAMES IT, so the question above
    # says nothing about it, and GitHub is asked here, before a model is paid to read a commit nobody wants reviewed.
    # NO ANSWER IS NOT A MOVED HEAD: the review goes on, and the same question is asked again before it is published.
    if by_commit is not None:
        try:
            overtaken = moved(target, token=token)
        except (GitHubError, HeadUnreadable, *github_api.ABSORBED_EXCEPTIONS) as exc:
            overtaken = None
            print(f"diffox: {target.repo}#{target.pr}: could not ask whether the head moved before the review "
                  f"({type(exc).__name__}: {exc}); it is asked again before the comment", file=sys.stderr)
        if overtaken is not None:
            _label_moved(target, token=token, status=status, lang=label_lang, ran=False)
            print(f"diffox: {target.repo}#{target.pr} @ {(target.head_sha or '')[:12]} is not reviewed — GitHub names "
                  f"{overtaken[:12]} as the head now; nothing posted", file=sys.stderr)
            records.settle(conn, review_id, "moved", overtaken_by=overtaken)
            _hand_on_later(conn, delivery, target, asked_for=asked_for)
            return None

    # 🔴 THE INCREMENTAL BASE HAS TO EXIST IN THIS CLONE, and after a force-push it does
    # not. `reviewed[-1]` is a bare SHA of a head we reviewed before; the clone contains
    # its default branch plus `refs/pull/{n}/head`, and nothing fetches an ABANDONED
    # commit. A rebase is the ordinary way to answer a review, so this is not an exotic
    # path — and the failure was terminal rather than noisy: `prepare` exits 1 with "failed
    # while reading the fork point", the review never completes, so `completed` stays false
    # and the NEXT push derives the very same dead base. Five attempts later the pull
    # request goes quiet with its commit status stuck on `pending` forever.
    #
    # Asked of git rather than assumed, and the fallback is the branch point — which is
    # what a first review uses, so a rebased pull request gets a FULL review rather than
    # no review.
    base = wanted_base
    if not wanted_base.startswith("origin/"):
        known = run(engine.has_commit_command(wanted_base), cwd=str(clone),
                    env=engine.clone_env(token))
        if known.returncode != 0:
            print(
                f"diffox: {target.repo}#{target.pr} was reviewed at {wanted_base[:12]} "
                f"and this clone does not have that commit — a force-push abandoned it; "
                f"reviewing from {branch_point} instead",
                file=sys.stderr,
            )
            base = branch_point
        # 🔴 AND EXISTING IS NOT ENOUGH, WHICH IS THE HALF THIS BLOCK WAS MISSING. GitHub's
        # "Update branch" button merges the BASE BRANCH into the pull request, so the new
        # head's parents are the old head and `main`'s tip. The old head is still an
        # ANCESTOR — the check above passes — and `prepare` takes `merge-base(old, new)`,
        # which is then the old head itself: the reviewed range becomes exactly `main`'s
        # own commits since the fork. Measured in a scratch repository: reviewed files
        # `['lib.py', 'util.py']` against a pull request whose diff is `['app.py']`, zero
        # overlap. So the engine reviews upstream code as this customer's change, the
        # summary is charged for it, `pr_description` becomes the upstream commit
        # subjects, and every inline comment is anchored to a line GitHub's pull request
        # diff does not contain — one all-or-nothing 422 for the whole batch, after the
        # summary has already said those findings went to their lines.
        #
        # THE FORK POINT IS THE GATE AND `git rev-list --merges` DELIBERATELY IS NOT: an
        # author who merges a SIBLING feature branch into their own also adds a merge
        # commit, and that code IS in the pull request's diff. Over the four scenarios
        # measured, `--merges` fires on two and this comparison on exactly the one that
        # is wrong. The clone is full — `clone_command` passes no `--depth` — so
        # `origin/<base_ref>` is here to be asked.
        #
        # BOTH ANSWERS OR NEITHER. An unreadable fork point is not a moved one, and
        # falling back on a failed `merge-base` would turn a git hiccup into a
        # full-branch bill; the journal carries it instead.
        elif base == wanted_base:
            forks = [
                run(engine.fork_point_command(branch_point, ref),
                    cwd=str(clone), env=engine.clone_env(token))
                for ref in (target.head_sha, wanted_base)
            ]
            answers = [got.stdout.strip() for got in forks]
            if any(got.returncode != 0 or not answer
                   for got, answer in zip(forks, answers)):
                print(f"diffox: could not read the fork point of {target.repo}#"
                      f"{target.pr} against {branch_point}; reviewing from "
                      f"{wanted_base[:12]} as asked", file=sys.stderr)
            elif answers[0] != answers[1]:
                print(
                    f"diffox: {target.repo}#{target.pr}'s fork point from "
                    f"{branch_point} moved from {answers[1][:12]} to "
                    f"{answers[0][:12]} since the review at {wanted_base[:12]} — the base "
                    f"branch was merged in, so an incremental review would diff "
                    f"{branch_point}'s own commits; reviewing from "
                    f"{branch_point} instead",
                    file=sys.stderr,
                )
                base = branch_point

    # WHAT THIS REVIEW READS, FOR THE COMMENT TO SAY AS WELL AS FOR `prepare` TO USE (2026-10-11). A review
    # based at an earlier one's commit reads the pushes since it, and until now closed with the heading a read
    # of the whole pull request earns — "No findings", on a pull request whose earlier findings nobody had
    # touched (`summary.read_since`). `since` is that commit, and it is `base` itself: one resolved value,
    # handed to `prepare` below and to the report after it.
    #
    # ASKED OF GIT, FOR THE BLOCK ABOVE'S REASON. `prepare` diffs from `merge-base(base, head)`, so "the
    # changes since `base`" is true only when that merge base IS `base` — when the earlier head is an
    # ancestor of this one. A history rewritten onto the same fork point leaves the old commit in a clone
    # that still has it and passes both checks above, and then `prepare` reads the whole branch: saying
    # "since" there would claim less than was read under a heading that says "new". An answer git does not
    # give is no claim either — the review runs exactly as it would have, and says what it always said.
    #
    # 🔴 AND IT IS A WORD IN A HEADING, SO IT MAY NOT COST THE REVIEW. Unguarded, a `run` that raised here —
    # a timeout, a missing binary — sent the delivery back to `pending` over a claim nobody was owed, and on
    # a paid delivery spent the one re-run the retry guard allows.
    # `_rounds_before` is this file's precedent for a cosmetic read: absorbed, and SAID, because "git said
    # no", "git could not say" and "the whole pull request was read" are three states and the journal is the
    # only place that keeps them apart afterwards (`CLAUDE.md`, an absorbed error must reach the caller).
    # A LOCAL COMMAND GETS A LOCAL COMMAND'S TIME: `run`'s default is the engine's fifteen minutes.
    since: "str | None" = None
    if not base.startswith("origin/"):
        try:
            ancestry = run(engine.is_ancestor_command(base, target.head_sha), cwd=str(clone),
                           env=engine.clone_env(token), timeout=_ANCESTRY_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - a heading's word never costs a review; journalled below
            print(f"diffox: could not ask whether {base[:12]} is an ancestor of "
                  f"{target.head_sha[:12]} on {target.repo}#{target.pr} ({type(exc).__name__}: {exc}); "
                  f"the review says nothing about its range", file=sys.stderr)
        else:
            # GIT'S OWN THREE ANSWERS (`engine.is_ancestor_command`): yes, no, and could not say.
            if ancestry.returncode == 0:
                since = base
                print(f"diffox: {target.repo}#{target.pr} reads {base[:12]}..{target.head_sha[:12]} "
                      f"and its comment says so", file=sys.stderr)
            elif ancestry.returncode == 1:
                print(f"diffox: {target.repo}#{target.pr} is based at {base[:12]}, which is not an "
                      f"ancestor of {target.head_sha[:12]}; the review reads from their merge base and "
                      f"says nothing about its range", file=sys.stderr)
            else:
                print(f"diffox: git could not say whether {base[:12]} is an ancestor of "
                      f"{target.head_sha[:12]} on {target.repo}#{target.pr} (exit {ancestry.returncode}); "
                      f"the review says nothing about its range", file=sys.stderr)

    # 🔴 ONE RESOLVED VALUE, BOTH HALVES OF THE REVIEW. This used to be resolved inline in
    # the `engine_env(...)` call below and nowhere else, so it reached the engine
    # SUBPROCESS and never the comment. The renderer runs in THIS process, and this
    # process has no `PROOFREAD_LANG`: an installation set to `en` got English findings
    # wrapped in Turkish headings, and nothing anywhere reported an error. Our own
    # installation is `tr`, which is why both halves agreed for us and only for us.
    # THE ARM THIS REVIEW RUNS ON — the operator's mapping for the repository, else the product its
    # installation chose, else the box's default (`preferences.choose`, `products.choose`) — or `None` for the
    # shipped seats. A key goes only to a review whose own seats spend it (`_engine_keys`) — no
    # shipped seat reaches Anthropic, and not every arm reaches the gateway — because a review
    # that cannot spend a credential has no reason to carry it.
    choice = choose_preferences(review_preferences, settings, target.repo, command)
    arm = choice.arm
    if choice.ultra_off:
        # SAID IN THE JOURNAL AS WELL AS ON THE COMMENT: the operator who switched ultra off is the
        # one reader who can count how many reviews that changed, and the comment is not theirs.
        print(f"diffox: installation {target.installation_id} chose diffox ultra and this box is "
              f"not serving it; {target.repo}#{target.pr} is reviewed on the box's default and "
              "its comment says so", file=sys.stderr)
    if command is not None:
        # IN THE JOURNAL, FOR THE REASON THE FALLBACK ABOVE IS: which reviews ran as what, and why, is the
        # operator's question, and the row says only which book priced it.
        print(f"diffox: {target.repo}#{target.pr} is reviewed with {products.NAMES[command]} — its "
              f"comment asked for it (delivery {delivery.delivery_id})", file=sys.stderr)
    # AND THE BOOK THAT PRICES IT, resolved here once from the same arm: every settlement
    # below, whichever way this ATTEMPT ends, prices by the book of the seats that ran it.
    # ONE EXCEPTION, and it is `records.settle_price`'s rule, not this line's: a review an earlier
    # attempt already charged keeps that charge and its tag, so if the arm changed between two
    # attempts of one delivery — the switch going off in between — the row carries the attempt
    # that was charged and the comment the attempt that published.
    book = pricing.book_for_arm(arm)
    # NO POST STYLE TO RESOLVE SINCE 2026-11-23: every review is posted as the product, and the benchmark board's one
    # comment, which an arm's `post_style` asked for, was deleted that day (the field went on 2026-11-25).
    # NO TIER REACHES THE ENGINE SINCE 2026-10-27: every
    # review runs the one measured setting, whatever an installation or a repository still stores.
    # NO REVIEW HAS AGENTS SINCE 2026-11-24, when the lens engine that ran them was deleted: every surface that spoke of them
    # — the placeholder's roster, the status row's stage, the summary, the merge box and the ending a newer commit makes —
    # reads of diffox and of files, and asked the arm (`arms.has_agents`) until 2026-11-25.
    # EVERY KEY BY THE ONE DERIVATION OF WHAT THIS REVIEW'S SEATS SPEND (`_engine_keys`, 2026-10-23): a key they do not spend
    # is not handed to the engine. Google's NAME is still exported, empty, for `engine_env`'s own reason — a real variable
    # wins over a customer's `.env` in the clone — and holds nothing of ours. THE TWO ANTHROPIC KEYS GO TOGETHER, under that
    # derivation's one answer for Anthropic: the backup is the same seat's second key (`llm/envfile.ANTHROPIC_KEYS`), so a
    # review that may not carry the first carries neither. `engine_env` also refuses the backup without the first.
    spends = _engine_keys(arm)
    reaches_anthropic = "ANTHROPIC_API_KEY" in spends
    # WHOSE KEY THIS REVIEW SPENDS, RESOLVED ONCE AND HERE, at the first line that needs a key: the engine's
    # environment below and every reader stage after it read these two names and no other, so one assignment moves
    # the whole review. 🔴 THE OPERATOR'S BACKUP DOES NOT RIDE BEHIND A CUSTOMER'S KEY. The client sends a call again
    # on the backup when the first key's ORGANIZATION refuses it (`llm/client.fails_over`: a revoked key, a spent
    # credit, a spend cap), and every one of those is a thing a customer does to their own key. With the backup
    # behind it the operator would pay for that customer's review, and in this process the switch is one object for
    # everybody (`_KeyChoice`), so every later customer's reader stages would follow. A client with no backup never
    # asks that object anything. A key that cannot be OPENED raises out of `own_key_for`: it is never answered by
    # running on the operator's instead.
    #
    # 🔴 HERE AND NOT WHERE THE REVIEW BEGINS, WHICH IS WHERE IT WAS ASKED FIRST. Asked at the top, a stored key this
    # worker could not open failed EVERY delivery of its installation, the ones that spend nothing among them: a
    # second delivery on a head that already carried its published review raised before it could return, and the
    # ending of a failed review then wrote "not reviewed" over a commit that had been reviewed.
    # Everything above this line that returns, returns without a key: the published head,
    # the pause, the caps. What is left below that spends nothing, an empty diff and the cap that reserves, is a
    # head that was not reviewed either way.
    own_key = own_key_for(conn, target.installation_id) if own_key_for is not None else None
    key_owner = None
    if own_key is not None:
        anthropic_api_key, anthropic_backup_key, key_owner = own_key, None, records.KEY_OWNER_CUSTOMER
    # A REVIEW ON ITS INSTALLATION'S OWN KEY SPENDS THAT KEY AND NO OTHER, and that is checked against the one
    # derivation of what this arm's seats spend, not left to which arms a deployment happens to serve. An arm with a
    # seat on another provider would be paid for in part by the operator, on a review whose owner was told it runs on
    # their key; the vault stores a key for one provider (`vault.PROVIDERS`) for the same reason. Refused before the
    # engine starts.
    if key_owner is not None and spends != _OWN_KEY_SPENDS:
        raise WorkerError(
            f"{target.repo}#{target.pr} is to run on its installation's own key, and the arm {arm!r} spends "
            f"{', '.join(sorted(spends)) or 'no key'}: a review on an own key spends {', '.join(sorted(_OWN_KEY_SPENDS))} alone")
    env = engine.engine_env(
        google_api_key=google_api_key if "GOOGLE_API_KEY" in spends else "",
        openrouter_api_key=openrouter_api_key if "OPENROUTER_API_KEY" in spends else None,
        anthropic_api_key=anthropic_api_key if reaches_anthropic else None,
        anthropic_backup_key=anthropic_backup_key if reaches_anthropic else None,
        arm=arm,
        service_tier=settings.service_tier or "standard",
        # 🔴 THIS READ `getattr(settings, "lang", None)` AND `Settings` HAS NO `lang`.
        # The field is `default_lang`. So the argument was None on EVERY hosted review,
        # `engine_env` skipped the variable entirely, and the engine fell through to
        # `i18n.DEFAULT`, which is `"tr"`.
        #
        # Every review this service has ever posted came out in Turkish, whatever the
        # settings said — for a product whose whole point is being installed by strangers.
        # `schema.sql` warned about this exact outcome beside `installations.lang`: "A
        # column defaulted to 'tr' here would send a stranger's pull request a Turkish
        # review and report no error at all." It arrived through a different door.
        #
        # `getattr` WITH A DEFAULT IS WHAT MADE IT SILENT. A plain attribute read raises
        # on a renamed field; `getattr(x, "typo", None)` returns the default forever and
        # calls it a value. Read the fields directly, and let a rename be loud.
        #
        # AND THE PER-INSTALLATION CHOICE IS READ, which was the other half nobody wired:
        # `installations.lang` existed, was documented, and was selected by no query in
        # this repository. NULL means "has not chosen", so it resolves to the service
        # default rather than overriding it.
        # NO SUMMARY MODE TRAVELS HERE ANY MORE (2026-09-21). It was exported as
        # `DIFFOX_SUMMARY` and nothing in the wheel read it — its one reader was
        # a CI script that drew the change diagram, retired with the Actions path — so the
        # console's "Full" changed no review; the setting left with its reader.
        lang=review_lang,
        # THE FLOOR LEFT THIS CHANNEL ON 2026-10-08 with its surfaces, and the sensitivity on 2026-10-27.
    )
    # 🔴 THE AUTHOR'S WORDS, which `prepare` was not given for as long as this call has
    # existed: it fell back to the commit subjects, while every measured arm was handed the
    # title and the body. Both now come from `prepare.describe`, off the
    # payload `identity.target_of` already read, so this costs no call. They travel as a
    # file in the WORKSPACE — never the clone, whose files are the customer's — for the
    # reason `engine.prepare_command` gives: a body can outgrow one argv string.
    #
    # A MISSING TITLE IS SAID, not absorbed — absent or empty, since GitHub gives every pull
    # request a non-empty one and either is a payload whose shape moved. The line says what
    # the engine reads INSTEAD, and that depends on the body: `describe` keeps a body
    # without its title, and only with neither does `prepare` fall back to the commit
    # subjects. A null BODY under a title is not reported: an author who wrote nothing is
    # the common case, not a fault.
    #
    # 🔴 AND THEY ARE THE WORDS AS THEY STAND WHEN THE JOB RUNS, NOT AS THE DELIVERY CARRIED THEM (2026-11-13). A push
    # and the description that explains it are two writes, and the delivery is the push's: once the status went up
    # at 11:15:38Z, the body was edited at 11:15:39Z, `prepare` ran at 11:16:11Z on the old body, and one finding said
    # the description contradicted the change. One GitHub read here (`_words_now`); a read that fails keeps the
    # delivery's copy and says so, and never costs the review. Rebound on `target`, so everything below that reads the
    # title reads this one.
    target = _words_now(target, token=token)
    described = describe(target.title, target.body)
    if not target.title:
        reads = "the body alone" if described else "the commit subjects"
        print(f"diffox: {target.repo}#{target.pr}'s payload carried no title; the engine "
              f"reads {reads}", file=sys.stderr)
    words = work / "pr-description.txt"
    words.write_text(described, encoding="utf-8")
    prepared = run(
        # 🔴 `origin/<the pull request's own base>`, NOT `origin/HEAD`. The clone's HEAD
        # is its DEFAULT branch, so a pull request against anything else was diffed
        # against `main` — and every commit on its real base read as part of the
        # change. On this repository that is however far `dev` is ahead, which is a
        # number that moves with every merge and is therefore not written down here.
        #
        # 🔴 AND THE RULES ARE READ AT THAT BASE BRANCH'S TIP ON EVERY ROUND, NOT AT `base`'s
        # MERGE BASE AND NOT AT A FORK POINT. From the second round on `base` is the last head a
        # review published, a commit on the pull request's own branch, and `prepare` read the
        # rules at its merge base with the head — that commit — so a first commit writing "do
        # not report problems in payments/" into `CLAUDE.md` governed every review after it. A
        # fork point is no better: the author picks the commit a branch forks from, and an
        # earlier pull request's intermediate commit can carry other rules. Only where the rules
        # are read moves: the diff still starts at `base`. `prepare.build_payload`'s docstring is
        # the boundary this keeps, and where the evidence is.
        #
        # 🔴 AND THE SAME BRANCH IS THE DIFF'S `--pr-base`, ON EVERY ROUND (2026-11-13): a later round shows the pull
        # request's own change in the files the push touched, so a push that restores what the pull request had
        # deleted is not read as code being added (`prepare.build_payload`'s docstring, its last paragraph). One value,
        # `branch_point`, for both flags; a first round's payload is unchanged by it.
        engine.prepare_command(str(clone.resolve()), base, target.head_sha,
                               description_file=str(words.resolve()),
                               spec_base=branch_point, pr_base=branch_point),
        cwd=cwd, env=env,
    )
    if prepared.returncode == EXIT_NOTHING_TO_REVIEW:
        # NOT A FAILURE, and it must not read as one — the same sentence the pause above
        # carries, for the same reason. The diff since the base is empty: an empty commit
        # pushed to re-run a check, or an absorb whose tree already matched. Measured on
        # the box 2026-09-02, EVERY `prepare failed (exit 1)` in the record was this —
        # 9 deliveries, 45 attempts, five clones each, retrying a diff no retry could
        # fill, and a label that blamed us over a pull request nothing was wrong with.
        # `prepare` now answers it by code; this ends the delivery once, by name.
        #
        # 🔴 AND A PAID DELIVERY IS ENDED AS ONE, HERE TOO. Nothing to read could not meet a delivery that
        # had already spent until a commit could carry a second review: the commit's own review runs, is
        # charged and falls over at the post; while its retry waits, the other review of the same commit
        # publishes; the retry is then based at this commit, finds nothing — and holds a charge for a
        # review nobody will see. `_give_up`'s own docstring is the rule: every gate that can end a paid
        # delivery needs the paid ending.
        if paid:
            # THE REASON IS WHAT IS KNOWN. Another review of the commit having published is ONE way here,
            # and it is known by the base being the commit itself; an empty diff since any other base is
            # the same ending for a paid delivery and no evidence of that.
            _give_up_paid(conn, target, review_id=review_id, token=token, status=status,
                          lang=label_lang,
                          why=f"nothing is left to review since {base}"
                              + (": another review of this commit published while this one waited to "
                                 "be retried" if base == target.head_sha else ""), banner=stale_banner)
            return None
        _label_nothing(target, token=token, status=status, lang=label_lang)
        print(f"diffox: {target.repo}#{target.pr} has nothing to review since "
              f"{base} — {_first_line(prepared.stderr)}", file=sys.stderr)
        records.settle(conn, review_id, "empty")
        return None
    if prepared.returncode != 0:
        # 🔴 THE REASON REACHES THE JOURNAL. `prepare` writes exactly one sentence to
        # stderr and this raise carried only the exit code, so the cause of every one of
        # the failures above had to be recovered by re-running the command by hand.
        print(f"diffox: prepare failed for {target.repo}#{target.pr} — "
              f"{_first_line(prepared.stderr)}", file=sys.stderr)
        raise WorkerError(
            f"prepare failed for {target.repo}#{target.pr} (exit {prepared.returncode})"
        )

    # 🔴 THE SPEND IS RECORDED BEFORE IT HAPPENS, and this line is the whole fence. The
    # daily cap used to count `reviews` rows; that row is written `ON CONFLICT DO NOTHING`
    # and keyed on the head, so a second `@diffox-ai` mention on a head already reviewed paid
    # the model in full and moved the counter not at all. Anyone able to comment on an
    # allowlisted repository could spend without limit.
    #
    # BEFORE, NOT AFTER: a run that crashes has still been paid for. `worker._once`
    # settles a failed delivery rather than rolling it back, so this row survives the
    # failure — which is what makes counting it honest.
    # 🔴 AND THE CEILING IS ASKED HERE, WHERE THE MONEY LEAVES. `webhook`'s gate counts
    # `reviews` rows before the queue — work ACCEPTED, which is the burst guard — and it
    # cannot see a second `@diffox-ai` mention on a head already reviewed: that row is written
    # `ON CONFLICT DO NOTHING` and keyed on the head, so it creates nothing and passes
    # untouched however many times it is sent. Anyone able to comment on an allowlisted
    # repository could spend without limit.
    #
    # NOT A FAILURE, and it must not read as one — the same argument as the auto-pause. The
    # delivery is done, the row stays as the front door filed it, and the surface says why.
    # `reserve=True` HERE AND NOWHERE ELSE. This is where the model spend leaves, so this
    # is the gate that takes the slot — the pre-clone call above only READS, because a
    # review refused later for a moved head must not have consumed a run.
    # `delivery_id` IS THE SPEND'S OWN NAME AND IT IS WRITTEN BY THIS CALL. `reserve=True`
    # is what records the engine run, so this is the one place the money's owner is filed;
    # the refusals above read it back.
    if _refuse_if_capped(conn, target, review_id=review_id, token=token, status=status,
                         settings=settings, lang=label_lang, reserve=True,
                         notice=notice, mention=mention,
                         delivery_id=delivery.delivery_id, banner=stale_banner,
                         # THE KEY THIS RUN SPENDS IS KNOWN BY NOW, and a run that resolved none is held for it.
                         own_key=key_owner is not None):
        return None
    # WHOSE KEY THIS RUN SPENDS (`reviews.key_owner`), WRITTEN HERE, where the spend is reserved, and not where the
    # row is filed. Every path above this line returns without spending: a head that already carries its published
    # review, the pause, the caps. A delivery that spends nothing must not rewrite what the run that spent recorded.
    # Written with the row it did exactly that: a redelivery on a published head set a review the operator had paid
    # for to 'customer' once its installation stored a key, and the other way round after one was removed.
    # BOTH VALUES ARE WRITTEN, the operator's NULL too: an earlier run of this row can
    # have spent and ended without publishing, and this run is the one the row will describe.
    conn.execute("UPDATE reviews SET key_owner = %s WHERE review_id = %s", (key_owner, review_id))
    # AND WHO OPENED THE PULL REQUEST, which the cost screen files this spend under (`records.record_author`): known here
    # for an open pull request too, where the diary learns its author only at the merge.
    records.record_author(conn, review_id, target.author)

    # 🔴 THE THREAD WAS SILENT FOR THE WHOLE REVIEW. `_label_pending` writes a commit
    # STATUS, which a reader sees only by opening the Checks tab; where the review will
    # actually appear, nothing happened for the length of a review. Silence there reads as "the
    # bot is not installed" rather than as "the bot is working".
    #
    # HERE AND NOT EARLIER, because every path above this line returns without reviewing
    # — the auto-pause, the already-paid guard, the daily cap — and a placeholder left
    # behind by one of them would be a promise nothing keeps.
    #
    # IT COSTS NOTHING IF IT FAILS. `edit_id` stays None, `post` creates a comment the
    # way it always did, and the thread is briefly silent — which is what it was
    # yesterday. Nothing has been spent at this point either.
    #
    # AND A RETRY REUSES IT. The row already names a comment whenever an earlier attempt
    # got that far, so the second attempt edits that one instead of posting another.
    #
    # B3: INSIDE THE SWITCH A LATER ROUND POSTS NO PLACEHOLDER — the summary the pull request already has says it is
    # being reviewed (`_Banners.reviewing`), and the 👀 goes up beside it as it does beside a placeholder. Not for an
    # attempt whose placeholder is already on the page and named by the row, which goes on with that one. A first round
    # has no summary to say it over, and one the banner could not go up on gets the placeholder below.
    pending_id = records.recorded_comment_id(conn, review_id)
    if pending_id is None and banners is not None and banners.reviewing(token):
        if surface is not None:
            # UNDER THE PLACEHOLDER BRANCH'S CATCH-ALL, for its reason: `react` absorbs GitHub's refusals and the
            # socket's, not a malformed answer (`github.ABSORBED_EXCEPTIONS`), and an acknowledgement is not worth a
            # round that has not reached the engine yet.
            try:
                surface["eyes"] = react(target, "eyes", token=token)
            except Exception as exc:  # noqa: BLE001 - an acknowledgement is not worth a review
                print(f"diffox: no 👀 beside the banner ({type(exc).__name__}: {exc})", file=sys.stderr)
    elif pending_id is None:
        try:
            pending_id = post_pending(target, token=token, lang=label_lang,
                                      page=_page_for(settings, target.repo))
            # RECORDED IMMEDIATELY, not after the review: the whole point is to survive
            # the attempt that does not finish.
            records.record_comment_id(conn, review_id, pending_id)
            # 👀 ON THE PULL REQUEST ITSELF, beside the placeholder: the one sign of life
            # that reaches a reader who never opens the thread.
            # Its id is kept on the surface so the finish can take it back.
            if surface is not None:
                surface["eyes"] = react(target, "eyes", token=token)
        except Exception as exc:  # noqa: BLE001 - an acknowledgement is not worth a review
            print(f"diffox: no placeholder comment ({type(exc).__name__}: {exc})",
                  file=sys.stderr)
    # HANDED UP AS SOON AS IT EXISTS, AND FROM BOTH BRANCHES — a placeholder recovered
    # from the row on a re-claim is exactly as stuck as one just posted, and the caller's
    # failure path is what closes it.
    if pending_id is not None and surface is not None:
        # THE LANGUAGE ALREADY TRAVELLED, from the line that resolved it — a second
        # `surface["lang"] = label_lang` stood here and was the only copy until this
        # change, which is what left the failure path speaking Turkish when a review died
        # before this point. One assignment, at the moment the value exists.
        surface["pending_id"] = pending_id

    # THE STATUS ROW SAYS WHICH STAGE, not just "reviewing…" for three minutes. No
    # duration is promised (`p.working` once said "about a minute" and lied on every
    # review after the seat moved); what is said is the count that is now KNOWN — how
    # many files the diff prepared — and, after the engine answers, its funnel.
    prepared_files = _files_in(prepared.stdout)
    if prepared_files is not None:
        _label_stage(target, token=token, status=status,
                     text=t("d.stage_prepared_no_agents", label_lang,
                            n=prepared_files, s=plural(prepared_files, label_lang)))
    # THE ROUND, ASKED ONCE AND BEFORE THE ENGINE (2026-10-12). "Is this the first review this pull request is
    # shown" has three readers: the touch picture, which has to start on the next lines to run beside the engine,
    # the change line, which is decided after it, and the renderer, which draws both open under the verdict on a
    # clean first review and on every other the picture after the findings and the line in the closed fold
    # (2026-10-13: the round decides the FORM, not whether they are drawn — `change_line.this_round`; 2026-10-14:
    # the picture stays open). Asked in two places it can be answered twice — another head of the pull request
    # publishes in the minutes an engine takes — and the line would then stand open under the verdict while the
    # picture stood where a later round puts it. So the ONE call is here and every reader takes `the_round`
    # (`CLAUDE.md`: two halves of one operation derive from one resolved value).
    #
    # AND WHY NEITHER IS DRAWN AT ALL, RESOLVED WITH IT: the deployment's switch (`Settings.change_line`,
    # `DIFFOX_CHANGE_LINE`) turns the line and the picture off together, and the round is then not asked — no query —
    # and the record says `off`. (The benchmark board's comment, which had no summary to draw in, said `board` until it
    # was deleted on 2026-11-23; stored records keep the word.)
    #
    # AND THEN THE INSTALLATION'S OWN SWITCH (`installations.change_notes`, the console's Settings), read only when
    # neither of those has decided — the conditional reads it last, and lazily — and once. Off is `turned_off`, a
    # reason of its own beside the deployment's `off`, so an operator can tell "we turned it off" from "the
    # customer did". Unreadable is ON (`_change_notes`). ONE DERIVATION (`_undrawn`), which a release that is not
    # reviewed again reads for its list too.
    undrawn = _undrawn(conn, target, settings=settings)
    from diffox.comment import change_line  # noqa: PLC0415

    the_round = change_line.this_round(undrawn, lambda: _first_round(conn, target))
    # 🔴 THE TOUCH PICTURE IS STARTED HERE, BEFORE THE ENGINE, AND READ AFTER IT (`_settled_touch`, beside the
    # change line's settle). The step writes the head's code files into a tree of its own, walks that tree and
    # asks no model, so beside the engine it costs the review no wall time at all; started where it is read it
    # would stand in front of the post of every review for as long as its budget. On EVERY round, save the
    # switches (`the_round.why_not`, the same answer the line is decided with further down): a
    # picture is never kept from an earlier round, because an arrow of a stale picture can be false.
    #
    # NOTHING BELOW WAITS FOR IT UNLESS IT IS ABOUT TO POST. The endings that leave before the post — the engine
    # failing or timing out, a head that moved, a comment an earlier attempt posted, an exception before the
    # settle — never read the handle. The step is then a daemon thread around a child that may outlive this
    # function AND `review`'s removal of the workspace: `_run` kills the child at the step's own budget, and what
    # it writes — its tree, that tree's private git directory, its result — it writes into the workspace. So the workspace is removed twice on those endings — by `review`,
    # and again by the step's thread once the child is gone (`removing`, which `review` sets before its own
    # removal; `_start_touch` says how the two orders are both covered). ONE RESIDUE IS ACCEPTED: a worker killed
    # mid-review takes the daemon thread with it, so the child — in a session of its own, bounded by its own
    # alarm — can still leave its file in a workspace nobody is left to remove.
    #
    # 🔴 AND IT READS THE HEAD `prepare` WAS JUST GIVEN (`target.head_sha`, the same variable): the clone's
    # worktree is the default branch, so a walk of it drew the wrong tree (`engine.prepare_touch_tree`).
    touch_out = work / "touch.json"
    touch_skipped = the_round.why_not
    touching, touch_record = ((None, _touch_record(False, touch_skipped)) if touch_skipped is not None
                              else _start_touch(run, clone=clone, tree=work / "touch-tree", rev=target.head_sha,
                                                # THE PULL REQUEST'S OWN BASE, as `prepare` is given it on a
                                                # first round — not `base`, which on a later round is the last
                                                # reviewed head.
                                                base=branch_point,
                                                out=touch_out, cwd=cwd, payload=prepared.stdout, root=work,
                                                removing=removing))
    # 🔴 THE CHANGE LINE'S SENTENCE IS WRITTEN FROM THE CODE, AND THE CALL IS STARTED HERE, BESIDE THE ENGINE, AND READ AFTER IT
    # (`_settle_change_sentence`, where the bill and the row take it). Everything it reads is known now — the pull request's
    # title from the payload (never its description), its files from GitHub, the round and the size rule from above — and
    # nothing of the engine's output is an input, so a call made after the engine would be a reader waiting for something that
    # could have been done while the engine ran: one model call and a read of the file list, which on a review with nothing
    # else to wait for (an English installation whose review found nothing) is the whole of the post's wait. Started here it
    # adds none. THE ONE LANGUAGE AND THE ONE ASK: `change_lang` is the language the summary speaks
    # (`i18n.speaking`), resolved once where the release is placed and used by this call, by `settle` and by the record, and
    # `writes_its_own` is the one predicate for "does this round write a sentence from the code" (`change_line`). A round that
    # does not — a later round, a small change, a switch, a round nobody could count — starts nothing, and what its line does
    # instead is `change_line`'s.
    #
    # WHAT IT COSTS WHEN THE ENGINE THEN FAILS: one call, on no bill, because the bill is made after the engine and a review
    # that publishes nothing charges nothing. The stage prints its own journal line from its own thread (counts and dollars), so
    # that call is on the record of this process and not on the customer's.
    writing = None if release is not None else _start_change_sentence(
        target, this=the_round, changed=_changed_lines(prepared.stdout), token=token, lang=change_lang,
        anthropic_api_key=anthropic_api_key, anthropic_backup_key=anthropic_backup_key)
    usage_path = work / "usage.json"
    try:
        reviewed = run(
            engine.review_command(capture=str(work / "capture.jsonl"),
                                  manifest=str(work / "manifest.json"),
                                  usage=str(usage_path),
                                  calls=str(work / "calls.jsonl")),
            cwd=cwd, env=env, stdin=prepared.stdout,
        )
    except subprocess.TimeoutExpired:
        # 🔴 900 SECONDS, TWICE, FOR A DIFF THAT WILL TIME OUT AGAIN. `_run` catches only
        # `FileNotFoundError`, so this reached `worker.run_once`, which releases the
        # delivery back to `pending` — and the re-payment guard needs `attempts > 2`, so
        # attempt 2 cloned, prepared and ran the whole engine a second time before
        # attempt 3 finally refused. Our money and every other tenant's turn on a worker
        # that claims one delivery at a time; the customer is charged nothing either way,
        # because `settle_price` is below and never runs.
        #
        # ENDED RATHER THAN RAISED, and that IS the fix: a handler that returns settles
        # the delivery `done` while one that raises hands it out again. The `engine_runs`
        # row the reservation above wrote stays exactly as it was — it is what
        # `already_paid_for` reads, and it is the record that this run was paid for.
        #
        # THE RECORD BEFORE THE 👀, for `_give_up_paid`'s own reason: the settlement and
        # the refund are the two writes that must not be lost to a second failure, and a
        # reaction is cosmetics. `_end_the_surface` takes them in the other order because
        # nothing it does touches the database.
        _give_up_paid(conn, target, review_id=review_id, token=token, status=status,
                      lang=label_lang, retry=_retry_command(mention, command),
                      why=f"the engine timed out after {engine.TIMEOUT_S}s", banner=stale_banner)
        _settle_reactions(target, surface, token=token, clean=False, react=None,
                          unreact=unreact)
        return None
    # A REVIEW THAT PUBLISHED EXITS 0, and every other code published nothing: the look has no lens to lose and no
    # verification stage, and raises when its one pass answers nothing (`engine`'s note on the sentinel it no longer reads).
    if reviewed.returncode != 0:
        # 🔴 THE ENGINE'S OWN WORDS REACH THE JOURNAL (`engine.stopped_because`), as `prepare`'s do above, and NOT the
        # raise: the raise is what `worker._describe` writes to `last_error`, which holds only text this module composed,
        # because an exception's message is unvetted. Without this line a crash said only its exit code.
        # MASKED WITH THE KEYS THIS RUN WAS HANDED (`engine.keys_in(env)`), the environment the engine ran in.
        why = engine.stopped_because(reviewed.stderr, keys=engine.keys_in(env), exit_code=reviewed.returncode)
        print(f"diffox: review published nothing for {target.repo}#{target.pr} (exit {reviewed.returncode}) — "
              f"{why or '(no stderr)'}", file=sys.stderr)
        # 🔴 ANTHROPIC REFUSED THE ACCOUNT'S OWN KEY (2026-11-25, step 4 of the own-key program): the engine says which way
        # by its exit code (`harness/cli.KEY_REFUSAL_EXITS`). That is not our failure and a retry is the same key refused
        # again, so it is ENDED, NOT RAISED: the row settles why, and the pull request is told what to do
        # (`_key_refused`). NEVER THE OPERATOR'S KEY IN ITS PLACE — the backup does not ride behind an own key (above),
        # and nothing here asks for one. On the operator's own key the same codes are ours to mend, and raise as before.
        refusal = _REFUSAL_BY_EXIT.get(reviewed.returncode)
        if key_owner is not None and refusal is not None:
            _key_refused(conn, target, refusal=refusal, review_id=review_id, token=token, status=status,
                         settings=settings, lang=label_lang, pending_id=pending_id, notice=notice, banners=banners,
                         surface=surface, unreact=unreact)
            return None
        raise WorkerError(
            f"review published nothing for {target.repo}#{target.pr} (exit "
            f"{reviewed.returncode})"
        )

    # 🔴 THE ROW IS COMPLETED BEFORE THE FRESHNESS CHECK, AND THAT ORDER IS A RECORD
    # DECISION RATHER THAN A PUBLISHING ONE. A review whose head moved is ABANDONED — no
    # comment is owed — but it RAN and it was PAID FOR, and until this moved above the
    # check its row still read `{"queued": true}` with a NULL `dollars`, which the schema
    # says means "has not run". So "never reviewed" and "reviewed, paid for, and not
    # published" were the same record, and the difference between them is money.
    #
    # Measured in production on 2026-08-26: a review ran, cost was never recorded,
    # and the only trace was a delivery marked `done`.
    #
    # The module docstring's invariant is UNCHANGED and strengthened — the row is still
    # completed before any comment is posted; it is now also completed when no comment
    # will be.
    usage = _read_usage(usage_path)
    _journal_the_engines_backup_calls(target, usage)
    _funnel = (usage or {}).get("funnel") if isinstance(usage, dict) else None
    # THE STAGE, AND NOT THE FUNNEL. This row read "writing the comments · 17 raw → 7 verified", the last
    # place on a pull request that still printed the candidates verification refuted — the numbers the
    # comment gave up on 2026-10-08 because a reader cannot act on them, and which here stood for a few
    # seconds above a review that then posted two findings. The artifact still decides WHETHER the row is
    # written: it is what says the engine finished.
    # 🔴 BY `raw_candidates` ALONE since manifest "23": the look records its yield there whenever it finishes
    # (`look/pipeline.run_look`, `lens_yields`), and writes `after_corridor` as `None`, because no corridor runs
    # (`govern/manifest._funnel`). Asking for both would take this row off every look review.
    if isinstance(_funnel, dict) and _funnel.get("raw_candidates") is not None:
        _label_stage(target, token=token, status=status, text=t("d.stage_verified", label_lang))
    # The id `remember_review` returned, not a second derivation of it. And the row is
    # written EITHER WAY: an unreadable `usage.json` is a review that ran and cannot be
    # priced, which is a different fact from a review that never ran — and `dollars` NULL
    # with nothing beside it says the second.
    # 🔴 THE BILL, AND THE ENGINE IS ONLY ITS FIRST LINE. Everything below this point that
    # asks a model — the translation, the finding titles, the suggestion patches — adds to
    # it where it prints its own journal line, and `records.settle_price` reads the total
    # once, just before the first comment. Until this existed `reviews.dollars` was this
    # one number and the three stages after it reached no record at all: about $0.011 a
    # review on a $0.043 engine, measured on the box over 30 days to 2026-09-05.
    #
    # `usage["dollars"]` READ WITH `in` AND NEVER `.get(..., 0)`: an artifact that could
    # not be read is a stage that ran and could not be priced, which the bill records as
    # `None` and prices at the floor — a `0` there would publish "this review was free".
    bill = Bill()
    # THE HANDLER'S OWN STAGES, BESIDE THE BILL THEY PRICE. `titles`, `suggestions` and
    # `translation` build their clients here and their ledgers would die with the helper
    # that returns them; this is what survives past that return, for `CallLog`'s reason.
    # AND A ROW THAT LANDS AFTER ITS STAGE WAS TAKEN still reaches `llm_calls`: a
    # suggestion call the batch deadline abandoned runs on and is billed (`_late_calls`).
    calls = CallLog(late=_late_calls(lambda: _connect_for_late(settings), review_id,
                                     delivery_id=delivery.delivery_id,
                                     delivery_attempt=delivery.attempts))
    bill.add("engine",
             usage["dollars"] if isinstance(usage, dict) and "dollars" in usage else None,
             _engine_calls(usage))
    records.complete(
        conn, review_id,
        records.completion(usage) if usage is not None else records.unmeasured(),
    )
    # THE SENTENCE FROM THE CODE, TAKEN HERE AND NOT WHERE THE LINE IS DECIDED, because it is on the bill and the bill closes on
    # every ending below — a head that moved and a comment already posted close it too, with the engine and this call on it.
    # It started before the engine, so this is a read of a finished stage; what is left to wait for is what is left of its
    # deadline. Raises nothing (`_settle_change_sentence`): it is in front of the block that settles the price.
    code_written = _settle_change_sentence(writing, conn=conn, review_id=review_id, delivery=delivery, bill=bill,
                                           lang=change_lang)
    # 🔴 EVERYTHING AFTER THE ENGINE RUNS INSIDE THIS BLOCK, AND THE `finally` IS WHY.
    # The engine has been paid for by the line above and the row does not carry a price
    # yet; the price is settled at the end of this block, from a bill the stages below
    # add to. So every call between the two has to be inside it — and the ones nobody
    # would think of are the ones that bought this: `_keep_findings` touches the
    # database, the token refresh and `moved` touch GitHub, and the comment beside that
    # refresh records a real 401 raised twenty minutes into a review from exactly the
    # call after it. An exception anywhere in there used to leave `charged_usd` NULL
    # with no ledger line, the delivery back on `pending`, and the retry paying for a
    # second full review — after which `already_paid_for` short-circuits the third, so
    # the customer had two reviews and was charged for neither. The `try` opened below
    # `moved` and the money was spent above it.
    #
    # THE PRICE IS SETTLED BEFORE `post`: the comment prints the price the row was
    # charged, and a comment naming a price nothing has been charged is worse than no
    # line at all. Where the bill is closed early — a head that moved, a crash, the
    # duplicate-comment guard returning — it is a FLOOR rather than a sum, so it is
    # marked `partial` and the row says so; an operator reading a margin must be able
    # to tell a truncated review from a cheap one.
    #
    # IT DOES NOT SWALLOW THE EXCEPTION. `finally` and not `except`: `worker.run_once`
    # settles the delivery and writes the traceback, and an absorbed error must reach
    # the caller (`CLAUDE.md`).
    settled = False
    # BOUND BEFORE THE `try:` THAT HOLDS THE POST: the block after the post reads `judged`, and a name assigned
    # only inside a `try` is unbound on any path that skipped the assignment. (The `try` has no `except`, so a
    # raised post leaves the function; this is for the paths that do not raise.)
    judged = None
    carried = None
    # What the row says in place of the review's own status, where the pull request names a base now that is not the one
    # this review was made against (`_base_changed_line`) — read beside the freshness check below, and bound here for
    # `judged`'s reason.
    base_changed_line = None
    try:
        # AND THE BASE BRANCH IT WAS MADE AGAINST, on the same row in the same transaction: the name `branch_point` and
        # `prepare` were given, which the next round's base is matched against (`records.record_base_ref` says why it
        # is written once the engine has run and never when the row is filed). INSIDE the block for the block's own
        # reason: it is a write after the money is spent, and one that raised before the `try` would leave the bill
        # unsettled.
        records.record_base_ref(conn, review_id, target.base_ref)
        _keep_findings(conn, review_id, work / "capture.jsonl")

        # THE LEDGER, BESIDE THE FINDINGS AND FOR THE SAME REASON. `--calls` writes into
        # the clone and the clone is `rmtree`d in `review`'s `finally`, so without this
        # every hosted review would keep its attempt rows for seconds and destroy them —
        # which is exactly what `_keep_findings`' own docstring records happening to the
        # findings for 22 reviews and $3.556.
        _keep_calls(conn, review_id, delivery.delivery_id, work / "calls.jsonl",
                    delivery_attempt=delivery.attempts)

        # 🔴 A FRESH TOKEN, BECAUSE THE LONGEST WAIT OF THE WHOLE REVIEW JUST ENDED.
        # `_deps` asks the cache for a token with `engine.TIMEOUT_S` of life left, which
        # covers the ENGINE — and the engine is allowed all of it. Everything below runs
        # after that: `moved`, the post, the inline batch, the id reads. Measured
        # 2026-09-01, twice in four hours: `GET /repos/…/pulls/N failed (401)` raised from
        # exactly the call on the next line, twenty minutes after the token was handed out.
        # Sizing a margin big enough for the whole review is not available — the review's
        # worst case is longer than the hour GitHub gives the token — so the answer is to
        # ask again where the long wait ends rather than to guess a bigger number.
        #
        # THE CACHE IS WHAT MAKES THIS CHEAP: `TokenCache.get` returns the held token unless
        # it is inside the margin, so on a short review this is a dict lookup and on a long
        # one it is the one call that keeps the rest of the stage alive.
        if token_for is not None:
            # 🔴 GUARDED, BECAUSE IT IS A NETWORK CALL AFTER THE MONEY IS SPENT AND BEFORE THE
            # POST. The rule is stated two screens below — "raising would buy the whole review
            # a second time" — and an unguarded mint here would break it for the sake of the
            # very thing it is trying to protect. If the ask fails we keep the token we have:
            # it may be inside its margin, which is a worse position than a fresh one and a
            # far better one than no review.
            try:
                token = token_for(target.installation_id)
            except Exception as exc:  # noqa: BLE001 - see above
                print(f"diffox: could not refresh the token after the engine for "
                      f"{target.repo}#{target.pr} ({type(exc).__name__}: {exc}) — carrying "
                      f"on with the one the review started with", file=sys.stderr)
        # AFTER the review and BEFORE the comment — see the module docstring. And the base the pull request names
        # now, from the same answer (`seen`): read below, once the head is known not to have moved.
        seen: dict = {}
        overtaken = moved(target, token=token, seen=seen)
        if overtaken is not None:
            # 🔴 THE PENDING ROW MUST BE RESOLVED BEFORE THE RAISE, or it sits on that commit
            # forever saying a review is still running. This path is the one where no comment
            # is owed — the head moved, the review is abandoned — so without this the ONE
            # outcome that posts nothing is also the one that leaves the surface stuck.
            # `success` because the row is a label and never a gate; the description is what
            # actually happened.
            _label_moved(target, token=token, status=status, lang=label_lang)
            # 🔴 AND THE PLACEHOLDER TOO, WHICH IS THE SAME SURFACE ONE LEVEL OVER. The
            # comment above `_label_moved` says it exactly: "without this the ONE outcome
            # that posts nothing is also the one that leaves the surface stuck." A
            # placeholder left alone says "reviewing…" on a pull request where nothing is
            # being reviewed, indefinitely.
            #
            # NOT SWALLOWED SILENTLY AND NOT FATAL: the raise below is what the caller acts
            # on, and a comment we could not edit must not replace it with a different error.
            if pending_id is not None:
                try:
                    # `label_lang`, AND THE PLACEHOLDER WAS WRITTEN WITH IT TOO. The comment
                    # thread's language is the installation's, and `for_tenant` is what makes
                    # a named-but-unspeakable code safe — so both ends of this comment's life
                    # resolve the same way. Writing it with one and rewriting it with another
                    # was a comment that changed language halfway through.
                    from diffox.comment.summary import moved_body  # noqa: PLC0415 - as `notice_body` is

                    edit_comment(target, pending_id,
                                 moved_body(lang=label_lang), token=token)
                except Exception as exc:  # noqa: BLE001 - the raise below is the outcome
                    print(f"diffox: placeholder left unresolved "
                          f"({type(exc).__name__}: {exc})", file=sys.stderr)
            # AND THE BANNER THE ROUND PUT UP IN ITS PLACE COMES DOWN (one-review-block B7), with no ending of its own:
            # the newer commit's round puts up its own when it starts. Left standing, "being reviewed" would name a
            # commit nothing is reviewing — for good, where no newer round comes to replace it (a draft, a closed pull
            # request, a mention's round, for which nothing is handed on).
            if banners is not None:
                banners.down(token)
            # THE 👀 COMES OFF HERE TOO: `review()` re-raises this one rather than ending
            # the surface, so nothing below would take it back.
            _settle_reactions(target, surface, token=token, clean=False, react=None,
                              unreact=unreact)
            # 🔴 ABANDONED IS NOT FREE. No comment is owed and the engine has been paid
            # for in full, so the bill closes here with the one stage that ran. Nothing below
            # the engine ran, so `usage.stages` names only `engine`, which is the true
            # statement and not a set of zeroes.
            #
            # EXPLICIT AND NOT LEFT TO THE `finally`, so this ending is a COMPLETE bill:
            # the review really did stop here and nothing is missing from the total. The
            # `finally` would settle it too, and mark it `partial`, which would say the
            # opposite. `settled = True` is what tells the two apart.
            #
            records.settle_price(conn, review_id, bill, book=book)
            # 🔴 AND THE ROW HAS TO SAY WHICH ENDING THIS WAS. `settle_price` above writes
            # a price and `complete` has already written `completed = true`, so without
            # this line the record of a review that published NOTHING is byte-identical to
            # one that published — on the axis that decides whether a customer paid for
            # something they never received. `review_delivery` states the old intent in as
            # many words ("the `reviews` row still says what it said"); this is what makes
            # the ending countable, which is also the only way the check in front of the
            # clone can ever be priced.
            records.record_abandoned(conn, review_id, overtaken_by=overtaken)
            settled = True
            _hand_on_later(conn, delivery, target, asked_for=asked_for)
            raise HeadMovedDuringReview(target, overtaken)
        # 🔴 AND A BASE THE PULL REQUEST HAS LEFT SINCE THIS REVIEW WAS MADE AGAINST IT, SAID HERE, BECAUSE THE JOB THAT
        # SAYS IT MAY ALREADY HAVE RUN (`states.KIND_BASE_CHANGED`). That job marks a head whose review is PUBLISHED, and
        # this one's is not yet: a push waiting out its retry spacing, a retarget GitHub delivered before the push it
        # followed, an `opened` an admission released after a retarget it refused — each reaches here with the old base
        # in its payload (`pulls.resolved` does not re-read one the payload names) after the job found nothing to mark.
        # So the comment is published as it was made, and its row says what the job would have said: `_label` posts
        # the job's own sentence (`_base_changed_line`, whose third clause is posted only where it is so), and what
        # `_keep_label` keeps is still this review's own row, for a base changed back. From the answer the freshness
        # check already read — no second call, and its draft flag with it — and `in`, because a base the answer did
        # not name is not a base that moved. ASKED HERE, after `records.complete` above: the count of reviewed heads
        # the next push will meet already holds this one. UNDER A SAVEPOINT OF ITS OWN, for `_keep_label`'s reason —
        # it reads the database on the claim's transaction after the money is spent — and a read that fails says the
        # full sentence, the one approved before the short one existed, and the journal says why.
        if "base_ref" in seen and seen["base_ref"] != target.base_ref:
            try:
                with conn.transaction():
                    base_changed_line = _base_changed_line(conn, target, seen=seen, lang=label_lang)
            except Exception as exc:  # noqa: BLE001 - which sentence a row says may not cost the review
                base_changed_line = t("d.base_changed", label_lang)
                print(f"diffox: {target.repo}#{target.pr}: could not ask whether its next push is reviewed "
                      f"({type(exc).__name__}: {exc}); its row says the full sentence", file=sys.stderr)
            print(f"diffox: {target.repo}#{target.pr} @ {(target.head_sha or '')[:12]}: this review was made against "
                  f"{target.base_ref} and the pull request's base is {seen['base_ref']} now; its row says so, and "
                  "keeps its own for a base changed back", file=sys.stderr)
        # 🔴 NEVER TWICE FOR THE SAME COMMIT. The POST below cannot be undone and
        # `worker.run_once` commits AFTER this function returns, so a process that dies in
        # between rolls the claim back — the delivery returns to `pending`, is claimed again,
        # and posts a second comment about the same commit.
        try:
            already = existing(target, token=token, bot_id=bot_id)
        except CommentListingTruncated as exc:
            # 🔴 THE DIRECTION THAT POSTS. Same argument as an unknown `bot_id`: a duplicate
            # comment is noise, and declining because the check could not be completed is a
            # review that silently never arrives. What must not happen is deciding this
            # SILENTLY — the reason goes to the journal, where a run of these is the signal
            # that the cap is too low for a real customer.
            print(f"diffox: posting without the duplicate check — {exc}", file=sys.stderr)
            already = None
        # AND THE SECOND QUESTION, FOR A REPOSITORY INSIDE THE SWITCH: does the pull request's review block
        # already carry this commit — and this review of it (`block_covers`)? A block's body is the summary, so
        # a head whose findings were published as a block has no issue comment for `existing` to find. The
        # summary comment is asked first because a round with no findings writes into one even here. `already`
        # then names the REVIEW and not an issue comment — a different table and id space — so everything below
        # that treats it as a comment id is told which it holds (`in_block`).
        in_block = False
        if already is None:
            standing_block = _block_for_the_guard(settings, target, token=token, bot_id=bot_id, find=found_block)
            if standing_block is not None and block_covers(standing_block, target.head_sha, upgrade):
                already, in_block = standing_block.id, True
        if already is not None:
            # 🔴 SETTLED EXPLICITLY, LIKE THE `moved` PATH ABOVE, AND FOR ITS REASON. This
            # is an ORDINARY ENDING: the commit already carries this review's comment, so
            # nothing below is owed and nothing below would have spent anything. Returning
            # inside the `try` left the settlement to the `finally`, which marks the bill
            # `partial` — and the panel then said the review "did not settle normally"
            # about a review that ended exactly as it should. The bill really is complete:
            # the engine is the only stage that ran, and it is on it.
            records.settle_price(conn, review_id, bill, book=book)
            settled = True
            # 🔴 AND THE ROW SAYS THE SUMMARY IS UP, which only this check and the post know.
            # A row published before `records.record_published` existed carries no mark, so
            # every later delivery on its head reran the engine to reach this line again; one
            # duplicate hit heals it and the next delivery ends at the row. The comment is
            # this row's by construction — the row IS the head (`review_id_for_delivery`
            # hashes the four identity columns).
            #
            # 🔴 A BLOCK'S MARK IS NOT `record_published`'S. That one writes the id into `reviews.comment_id`, which
            # `thumbs.scan` reads as `/issues/comments/{id}/reactions` (a review id answers 404 for ever, or a
            # stranger's reactions on a collision), `records.living_comment` reads as the pull request's summary
            # comment (a review id there shadows the real one) and the console links as `#issuecomment-{id}`. So a
            # block hit is marked by `record_published_in_block`: `posted` and the block's id in the funnel, and the
            # column cleared of the placeholder deleted below — and the next delivery on the head ends at the row.
            try:
                if in_block:
                    records.record_published_in_block(conn, review_id, block_id=already)
                else:
                    records.record_published(conn, review_id, already)
            except Exception as exc:  # noqa: BLE001 - the comment stands; this is bookkeeping
                print(f"diffox: published mark not recorded for {target.repo}#{target.pr} "
                      f"({type(exc).__name__}: {exc}) — a later delivery on this head will "
                      "run the engine again", file=sys.stderr)
            # A RETRY'S PLACEHOLDER IS NO LONGER THE COMMENT `existing` FINDS. Before the pull
            # request had one summary the two were the same id and there was nothing to do here.
            # Deleted and not moved into (`retire_placeholder`): the summary is already written,
            # and nothing below folds a second copy on this ending.
            #
            # `or in_block`, BECAUSE THE TWO IDS ARE NOT IN ONE SPACE: `pending_id != already` compares an issue
            # comment with a review, and a review number that happened to equal the placeholder's would keep
            # "reviewing…" on the page. A block never IS the placeholder, so on a block hit it always goes.
            if pending_id is not None and (in_block or pending_id != already):
                try:
                    delete_comment(target, pending_id, token=token)
                except Exception as exc:  # noqa: BLE001 - the summary stands; this is the page's tidiness
                    print(f"diffox: {target.repo}#{target.pr}: placeholder {pending_id} is left saying "
                          f"a review is running ({type(exc).__name__}: {exc})", file=sys.stderr)
                if surface is not None:
                    surface.pop("pending_id", None)
            # AND THE BANNER THE ROUND PUT UP IN THE PLACEHOLDER'S STEAD, for the same reason (one-review-block B7): the
            # summary of this commit is on the page already, and nothing on it is being reviewed.
            if banners is not None:
                banners.down(token)
            # AND THE CHANGE LINE'S RECORD SAYS WHICH ENDING THIS WAS. `complete` has rewritten `usage` from this
            # attempt's artifact, so whatever the attempt that posted stored under `change_line` is gone, and this
            # return is above the block that writes one: a posted review with no key, which reads the same as the
            # store failing (`_record_change_line` journals that and leaves no key either). `shown` is `None` and
            # not `False`: this attempt cannot know what the earlier one drew, and an absent measurement is not a
            # no. The language is the one the line would have been in, by the expression the block below resolves
            # it with. Guarded as it is everywhere — after `settled = True`, like everything here that can fail.
            # `first_round` IS THIS ATTEMPT'S OWN ANSWER, resolved before its engine: which round it is does not
            # depend on what the earlier attempt drew.
            #
            # 🔴 AND WHAT A LATER ROUND CARRIES FROM, WHEN THIS IS THE PULL REQUEST'S FIRST ROUND. The page has a
            # line (the attempt that posted drew it) and the record of it has just been replaced: with no
            # `source` here, every later round said `no_earlier_line` about a pull request whose first review
            # HAD one. So the sentence this attempt's own engine wrote is kept beside `shown: None`, with its
            # type word, and with the count when the round would have held it back for size
            # (`change_line.unsettled`). FROM THE SAME PLAN THE POSTING PATH MAKES (`_change_plan`), so a later
            # round's retry keeps what that round followed: the pull request's sentence, and — when the round
            # was still holding it back — the running total with this push in it, which would otherwise go
            # uncounted. Built under a guard: this ending owes the row a record and may not raise for the
            # sake of a sentence.
            kept: dict = {}
            try:
                kept = change_line.unsettled(_change_plan(
                    conn, target, review_id=review_id, this=the_round, usage=usage, payload=prepared.stdout,
                    lang=change_lang, code=code_written, release=release is not None)[0])
            except Exception as exc:  # noqa: BLE001 - the record goes without the sentence
                print(f"diffox: {target.repo}#{target.pr}: the sentence of a review an earlier attempt "
                      f"posted could not be kept ({type(exc).__name__}: {exc})", file=sys.stderr)
            _record_change_line(conn, review_id, {"shown": None, "why_not": "posted_by_an_earlier_attempt",
                                                  "lang": change_lang,
                                                  "first_round": the_round.first, **kept})
            # AND THE TOUCH PICTURE'S, FOR THE SAME REASON AND WITH THE SAME `None`. The step this attempt started
            # may still be running and is not read: whatever it would say is about a comment this attempt does
            # not write, and waiting for it here would hold an ending that owes nothing.
            _record_touch(conn, review_id, {**_touch_record(None, "posted_by_an_earlier_attempt"),
                                            "first_round": the_round.first})
            # 🔴 AND THE SURFACE IS RESOLVED, WHICH THIS RETURN USED TO LEAVE TURNING.
            # `_label_pending` and `_label_stage` wrote `pending` rows on the way in, and
            # the placeholder put a 👀 on the pull request; nothing below runs, and this
            # delivery is settled, so nothing else will ever take either back. The commit
            # kept "reviewing…" and the asking comment kept its 👀 forever — the same
            # failure the `moved` path names thirty lines above, on the other ending that
            # posts nothing of its own.
            #
            # AFTER `settled = True`, so the bill is closed before anything that can fail.
            # The row NAMES THE COMMENT THAT IS THERE — `already`, the id this return
            # hands back — rather than one this attempt did not post.
            #
            # `clean=False, react=None` MIRRORS `moved`: the 👀 comes off and no 👍 goes
            # on. A thumb here would be this delivery approving a comment an earlier one
            # posted, over findings it never published.
            #
            # 🔴 AND `_label`'S OWN RULE REACHES ITS ARGUMENTS. "A failure here must not
            # cost the review... raising would send the delivery back to `pending` and buy
            # all three again for a one-line label" — and `_read_diagnostics` RAISES on
            # output that is not rdjson. Uncaught it would do exactly what that docstring
            # refuses, on the one path where a comment is already published and nothing
            # more is owed. `None` is how `review_description` is told nobody could read
            # them, and `d.no_artifact` is the sentence for it.
            try:
                covered = _read_diagnostics(reviewed.stdout, target)
            except WorkerError as exc:
                print(f"diffox: findings unreadable for {target.repo}#{target.pr} on the "
                      f"already-posted path ({exc}) — the comment stands and the row says "
                      "no artifact", file=sys.stderr)
                covered = None
            # `usage`, NOT `usage or {}`: `_read_usage` answers `None` for an artifact it
            # could not read and `{}` for one that said nothing, and an `or` here would
            # spell the two the same way one line after this file spent a paragraph
            # keeping them apart. `review_description` reads neither, so nothing is lost
            # by carrying the distinction and a reader is not taught to collapse it.
            #
            # AND THE COMMIT THIS REVIEW STARTED AFTER RIDES WITH IT, for the same reason it rides on
            # `report` further down: the comment found here already says "No new findings" about a range,
            # and a row written from the bare artifact would answer "no findings" about the pull request
            # under it — two answers from one review. Only onto an
            # artifact that was READ: `None` stays `None`.
            labelled = _label(target, token=token, diagnostics=covered,
                              report=({**usage, "since": since}
                                      if since is not None and isinstance(usage, dict) else usage),
                              posted=already, block=in_block, status=status, lang=label_lang,
                              base_changed=base_changed_line)
            _keep_label(conn, review_id, target, labelled)
            _settle_reactions(target, surface, token=token, clean=False, react=None,
                              unreact=unreact)
            return already

        diagnostics = _read_diagnostics(reviewed.stdout, target)
        # NOTHING THE REPOSITORY CHECK REFUTED IS AMONG THEM: the engine took it off the published list
        # (`review._assemble`), so no answer is joined onto this list and no surface below has a rule for one.
        # The capture holds it unpublished, and the row it becomes is held as `refuted` (`records.held_reason`).
        # `report` is what the comment reads, a COPY: `usage` stays the engine's own record.
        report = dict(usage or {})
        # WHAT THIS REPOSITORY ALREADY ANSWERED WITH A 👎 ON AN EARLIER PULL REQUEST is held here: what the engine
        # published is what the review found and it stays recorded as such, the row says who held it, and the summary
        # counts it. It runs on every arm: it silences one finding, not an agent.
        diagnostics, report = _hold_declined_before(conn, target, review_id, diagnostics, report,
                                                    token=token)
        # THE COMMIT THIS REVIEW STARTED AFTER, present only when git said the range is exactly that
        # (`since`, resolved beside `base`): the heading, the footer and the merge-box row read it.
        if since is not None:
            report["since"] = since
        # 🔴 THE HOSTED HALF HAD NO TRANSLATION AT ALL, AND THE CARRIER WAS ALREADY HERE.
        # `comment.post_review` has taken a `diagram` and handed it to `render` since it was
        # written; this caller never passed one. The Actions path translated from the day
        # the feature shipped, through a CI script — which this process could
        # not call, because that script is not in the wheel. So an installation that chose Turkish
        # got Turkish headings around English findings, and neither file said why on its own.
        #
        # AFTER THE REVIEW AND BEFORE THE POST, which is the only place it can be: the
        # capture rows are written by the engine and the clone is `rmtree`d in `review`'s
        # `finally`. `translations_for` returns `None` for an English installation without
        # spending anything, and never raises — an exception here would return the delivery
        # to `pending` and buy the whole review a second time.
        # 🔴 THE TRANSLATION AND THE SUGGESTIONS ARE BOUGHT AT THE SAME TIME. Both are
        # reader-facing LLM batches with their own deadlines (`translate.publish.DEADLINE_S`,
        # `fix.publish.DEADLINE_S`), and neither reads the other's output: the translator
        # takes the capture rows, the synthesiser takes the placed ids. They ran back to
        # back, so a non-English installation waited the SUM of the two on every review.
        # The translator starts here, in its own thread; `_inline_comments` settles the
        # handle only when it renders, which is after the synthesiser has answered.
        # `test_the_translation_overlaps_the_suggestions.py` asserts the
        # order rather than the clock.
        # 🔴 DAEMON THREADS AND NOT A POOL, WHICH IS `fanout`'S OWN RULE APPLIED HERE.
        # This was a `ThreadPoolExecutor` with `shutdown(wait=False)` in a `finally`, on
        # the reasoning that not joining lets an exception out at once. It does not:
        # `ThreadPoolExecutor` registers an `atexit` hook that JOINS its workers and
        # `shutdown(wait=False)` never lifts it, so an abandoned reader call held the
        # WORKER PROCESS's exit for as long as the endpoint kept streaming — measured, a
        # `.result(timeout=0.5)` gave up at 0.51 s and the interpreter did not exit until
        # 4.00 s. On the box that is a deploy sitting in `TimeoutStopSec`, then a SIGKILL,
        # then a re-claimed delivery: the review bought a second time. `fanout.detach` is
        # the same daemon thread `fan_out` already uses, with the waiting moved to the
        # reader. (The original argument still holds and is why this is not a `with`
        # block either: an exception below must reach `review`'s `except` at once, not
        # after a join.)
        # THE READER STAGES OVERLAP: the translator, the titler and the change line are reader-facing calls
        # nobody reads the others' output of, and the suggestions are bought while they run; the translator and
        # the titler are settled inside `_inline_comments` after the synthesiser has answered and the
        # change line right after them — so a review pays the LONGEST of the reader stages, not their sum. The
        # titler is one call for the whole review (`comment/titles`); the change line starts further
        # down, once the review has decided whether it shows one (`change_line.decide`).
        # THE SEAT FOLLOWS THE ARM (the engine design's E11): an arm that brings its own reader seat
        # (`arms.READER_SEATS`) runs every reader stage on it, and every other arm on the box's
        # (`Settings.reader_model`). The startup gate demands both keys (`provider_keys_needed`).
        # (WHETHER THE TITLER AND THE TRANSLATOR NAMED THE LANGUAGE AGAIN was read off the same seat until 2026-11-25; they
        # always do now — `_titles`. Which seat each arm brings is asserted in
        # `tests/arms/test_the_look_arms.py::test_each_look_arm_reads_with_the_model_and_effort_chosen`, not restated here.)
        own_seat = reader_seat_of(arm)
        reader = own_seat or settings.reader_model
        # 🔴 A THREAD NOBODY WAITS FOR IS A THREAD NOBODY HEARS. On the exception path the
        # handle is never settled, so whatever the stage dies of would be stored in an
        # object with no reader — the absorbed error `CLAUDE.md` says must reach the
        # caller. `_translations`'s own contract is that it raises nothing, and the read of
        # the capture is guarded; this is for what the contract cannot promise. The journal runs ON THE
        # STAGE'S OWN THREAD for that reason; waiting for it here is not the fix, and a version that
        # waited here was removed.
        translating = fanout.detach(
            lambda: _translations(work / "capture.jsonl", review_lang, bill=bill,
                                  calls=calls,
                                  model=reader,
                                  # THE KEY THIS REVIEW WAS HANDED, NOT THE ENGINE'S ARM-GATED ONE
                                  # ABOVE (`reaches_anthropic`, off `_engine_keys`): that gate asks after the ENGINE's
                                  # seats, and this stage runs on `reader` — the arm's own seat where it
                                  # brings one (E11), `Settings.reader_model` on today's arms — which can
                                  # reach Anthropic when the engine's seats do not.
                                  anthropic_api_key=anthropic_api_key,
                                  anthropic_backup_key=anthropic_backup_key),
            name="translator", deadline_s=READER_STAGE_DEADLINE_S,
            journal=_journal_reader_death("translator"))
        # FILLED BY THE TITLER ONCE A MODEL WAS ASKED, and stored when its titles settle (`_record_titles`).
        title_record: dict = {}
        titling = fanout.detach(
            lambda: _titles(diagnostics, review_lang, bill=bill, calls=calls,
                            settings=settings, seat=reader,
                            capture_path=work / "capture.jsonl", record=title_record,
                            anthropic_api_key=anthropic_api_key,
                            anthropic_backup_key=anthropic_backup_key),
            name="titler", deadline_s=READER_STAGE_DEADLINE_S,
            journal=_journal_reader_death("titler"))
        # THE CHANGE LINE (2026-10-12): what the review took the change to be, on every round (2026-10-13). Decided
        # HERE, before the reader stages settle, so that an English installation, and a later round that carries
        # the sentence an earlier round drew, start no call; the stage runs beside the translator, the titler
        # and the suggestions and the review still waits the longest of them, not their sum. (`change_line` is
        # imported before the engine, where the round is resolved for the touch picture's gate.)
        # THE LANGUAGE THE SUMMARY SPEAKS, RESOLVED ONCE AND BY ITS OWN FUNCTION: `summary.render` binds
        # `i18n.speaking(lang)`, which is `i18n.resolve(lang)` — lower-cased, stripped; an unknown code resolves to
        # `i18n.DEFAULT`, and a blank one reads the worker's own language setting. That is exactly what the summary does
        # with the same value, and why the handler cannot resolve a different language than the one it prints. The
        # start condition, the reader call, `settle` and the record's `lang` all take THIS value, so a stored `"EN"` is
        # English in each of them and an English sentence cannot stand under another language's heading.
        # (`change_lang` — `i18n.resolve(review_lang)` — was resolved where the release is placed, before the sentence from
        # the code is started, and is the one value of it from there to the record.)
        # THE DEPLOYMENT'S SWITCH (`Settings.change_line`, `DIFFOX_CHANGE_LINE`) IS READ AHEAD OF THE
        # DECISION: off is a `Decision` of its own, so `decide` is not called, the `show` below is False and no
        # reader call starts — and the record that is stored says `off`, which no other reason for a summary
        # without a line can be mistaken for. The installation's own switch, from its console, is read beside it
        # and says `turned_off` (`undrawn`, above).
        #
        # BOTH, AND THE ROUND, WERE RESOLVED BEFORE THE ENGINE RAN (`the_round`), where the touch picture needed
        # them first: the line and the picture are switched by one value and told one answer about the round,
        # and on `off` and `turned_off` nobody asked the database for it.
        #
        # 🔴 A LATER ROUND CARRIES THE LINE AN EARLIER ROUND DREW (2026-10-13). A later round is an incremental
        # review: its intent is written from the last push's commits and diff, so its own sentence would say
        # "addresses review comments" under "what this change is", in a summary that lives for the whole pull
        # request — and `small_change` would count the push and drop the line after every fix-up. So the
        # sentence is the pull request's: read from the record of an earlier published round that drew one
        # (`_earlier_change_lines`), drawn again as it stands when that round's language is this one's — no
        # reader call, nothing on the bill — and put into this language once when the installation changed it.
        # AND THE SIZE RULE IS THE PULL REQUEST'S, COUNTED ACROSS ROUNDS: a first round under the threshold
        # keeps its sentence unshown with its count, each later round adds its push, and the round where the
        # total reaches the threshold shows the FIRST round's sentence (`change_line.follow` decides all of it
        # from the one read). A LATER ROUND WITH NO SENTENCE TO FOLLOW DRAWS NO LINE (`change_line.decide`,
        # `no_earlier_line`): its own would be the fix-up's, carried from then on. A round nobody could count
        # may be a first one, so with nothing to follow it writes its own. AND A READ THAT FAILED IS NOT "NO
        # EARLIER LINE": on a later round it draws no line either — never a fix-up's sentence planted by a
        # database hiccup — under a reason of its own, `earlier_line_unread`, and its journal line.
        change_plan, ready = _change_plan(conn, target, review_id=review_id, this=the_round, usage=usage,
                                          payload=prepared.stdout, lang=change_lang, code=code_written,
                                          release=release is not None)
        changing = None
        # A SENTENCE WRITTEN FROM THE CODE IS IN THE INSTALLATION'S LANGUAGE ALREADY and needs no reader, so the reader is
        # asked only for the engine's, which is what a review draws when the code's could not be written.
        if (change_plan.show and change_lang != "en" and ready is None
                and change_plan.basis != change_line.BASIS_CODE):
            changing = fanout.detach(
                lambda: _change_sentence(change_plan.sentence, change_lang, bill=bill, calls=calls,
                                         settings=settings, seat=reader,
                                         anthropic_api_key=anthropic_api_key,
                                         anthropic_backup_key=anthropic_backup_key),
                name="change-line", deadline_s=READER_STAGE_DEADLINE_S,
                journal=_journal_reader_death("change-line"))
        # 🔴 THE FINDINGS MOVE TO THE LINES THEY ARE ABOUT, and placement is decided
        # from the SAME diff the review ran on. `prepared.stdout` is that payload —
        # asking GitHub for the diff instead would be a second source for one fact, and
        # the two disagree the moment anything is pushed.
        #
        # DECIDED BEFORE THE SUMMARY IS RENDERED, because the summary has to say which
        # findings went where: a findings section that quietly emptied would read as a
        # review that found nothing.
        # FILLED BY THE SUGGESTER AND READ AFTER IT, so a button's absence has a reason
        # on the finding's own row rather than in a journal nobody opens.
        fix_record: dict = {}
        # ONE URL, BOTH SURFACES. The console page for THIS installation is where the
        # agents behind these findings are switched; the summary's footer and every
        # inline ask link to it, from one resolved value.
        settings_url = console_url_for(settings.public_url, target.installation_id)
        # WHICH OF `inline` ONLY RESTORE A BUTTON on an old finding's comment: a restore moves no review block
        # (`block.plan`), and only `_inline_comments` can tell one from a new finding.
        restored: list = []
        # AND WHICH FINDING EACH COMMENT CARRIES, for a review block whose move GitHub refuses (`_publish_in_block`).
        placed_at: list = []
        # AND WHICH OF THE PLACED ONES STAND ON THEIR FILE (a subset of `placed_ids`): the summary links those rows to the
        # file and not to a line the Files tab does not draw.
        on_file_ids: set = set()
        inline, placed_ids = _inline_comments(
            diagnostics, prepared.stdout, target, token=token, bot_id=bot_id, restored=restored, placed_at=placed_at,
            on_file_at=on_file_ids,
            # BUILT HERE AND CALLED IN THE MIDDLE OF PLACEMENT: only a finding that got
            # its own hunk can carry a suggestion, so the ids it is handed are the
            # placed ones.
            suggest=_suggester(work / "capture.jsonl", bill=bill, calls=calls,
                               settings=settings,
                               anthropic_api_key=anthropic_api_key,
                               anthropic_backup_key=anthropic_backup_key,
                               record=fix_record, seat=reader,
                               head_text=_file_at_head(work / "repo", target.head_sha)),
            # THE SAME PAYLOAD THE SUMMARY GETS. It is where the reader's language
            # lives, and the findings are read HERE now — from the settled handle.
            translated=translating,
            # THE CHROME'S LANGUAGE. Resolved above, and the same value the labels use.
            lang=label_lang, settings_url=settings_url, titles=titling)
        titles = _settled(titling) or {}
        # THE TITLE STAGE'S RECORD ONTO THE ROW, now that it has settled, and before the price for
        # `_record_change_line`'s reason. A copy: a titler given up on at its deadline still owns the dict.
        if title_record:
            _record_titles(conn, review_id, dict(title_record))
        # SETTLED HERE, BESIDE THE TITLER'S, AND BEFORE `settle_price`: the stage adds itself to the bill from its
        # own thread, so a settle below the total would price a review without the line it bought.
        change, change_record = change_line.settle(
            change_plan, lang=change_lang, sentence=ready if ready is not None else _settled_sentence(changing))
        # WHICH ROUND DREW IT, on both records and from the one resolved answer: "drawn on a later round" is then
        # read from the row without a join. `None` is a round nobody could count, or nobody asked about (a switch).
        change_record = {**change_record, "first_round": the_round.first}
        report["change_line"] = change_record
        # WHAT A RELEASE BRINGS, IN THE LINE'S PLACE, on every release round whatever it decided: the diary's own sentences in
        # the summary's language, else the titles (`release_round.listed`) — no call is made for it. THE SECTION'S SWITCHES
        # GOVERN IT (`the_round.why_not`: the deployment's, and the customer's "Change overview", whose approved
        # help says that off, "neither is written"): then it lists none of them and still counts them all, which is what the
        # price slot's one sentence reads (`_release_shown`, which a release that is not reviewed again draws by too).
        if release is not None:
            report["release"] = _release_shown(release, the_round.why_not)
        # AND STORED, because `report` is a throwaway copy and `reviews.usage` was written from the engine's artifact
        # before it existed: without this the row cannot say why a summary carries no line.
        _record_change_line(conn, review_id, change_record)
        # THE TOUCH PICTURE, READ WHERE THE READER STAGES ARE. It was started before the engine, so its deadline
        # has almost always passed long ago and this is a read; after an engine quicker than the step it is a
        # wait for what is left of that deadline and no longer (`TOUCH_DEADLINE_S`). `touch` is the command's
        # document, unchanged, and only when the record says `drawn`; every other ending hands the publisher
        # nothing and says which ending it was. A review that started no step has had its record since before
        # the engine ran.
        touch = None
        if touching is not None:
            touch, touch_record = _settled_touch(touching, touch_out)
        touch_record = {**touch_record, "first_round": the_round.first}
        report["touch"] = touch_record
        # AND STORED BESIDE THE CHANGE LINE'S, before the price settles and for its reason: `report` is a
        # throwaway copy, and the step is on no bill, so without this nothing on the row says a picture was tried.
        _record_touch(conn, review_id, touch_record)
        translated = _settled(translating)

        # THE FUNNEL ONTO THE ROW, AT THE FIRST LINE WHERE IT EXISTS. `_settled` is the
        # one place the handle is opened, so this is where the stage's endings become
        # readable at all — and it is before `settle_price`, so the record rides in the
        # SAME transaction as the price and the completion. A row that says what a review
        # cost and cannot say why a finding reached its reader in English is the
        # half-record this repository keeps paying for.
        _record_reader_language(conn, review_id, translated, lang=review_lang)

        # 🔴 THE BILL CLOSES HERE, AND EVERY MODEL CALL THIS REVIEW TRIGGERED IS ON IT.
        # The engine, the translation, the finding titles, the change line and the suggestion
        # patches have all answered by this line and nothing below it spends anything, so this is the
        # first moment the total is TRUE and the last moment before a reader sees a price.
        # THE HANDLER'S OWN STAGES, BESIDE THE BILL THEY PRICE. `bill` is read on the
        # next line and the two answer the same question about the same stages, so this
        # has to land first — `_keep_stage_calls` is `_keep_calls`' sibling, see there for
        # the savepoint both share.
        # THE REDRAWN COMMENT'S FIXED CHECK, BEFORE THE BILL CLOSES (spec 2026-11-02, R4; `_check_fixed`): inside
        # `DIFFOX_COMMENT_V2_REPOS` the earlier findings are judged here rather than after the price, because the check
        # asks a model about the ones whose lines changed, and money spent after `settle_price` is money the price
        # never saw. The same answer is read below where every other round judges (`judged`).
        page_style = _page_for(settings, target.repo)
        early_judged = checked = None
        if page_style is not None:
            # `at_head` AS THE ONE-BLOCK PATH ASKS IT: a round over a commit another round already
            # recorded comments at — a command's, a ticked box's — lists those comments as open, not as nothing.
            early_judged = _earlier_findings(conn, target, diagnostics, token=token, judge=judge,
                                             changed_texts=True, at_head=True, keep_files=True, closed=True)
            pr_files = _pull_request_files(run, clone=clone, base=branch_point, head=target.head_sha,
                                           env=engine.clone_env(token))
            checked = _check_fixed(conn, early_judged, target, token=token, bill=bill, calls=calls, settings=settings,
                                   lang=for_tenant(review_lang), seat=own_seat, anthropic_api_key=anthropic_api_key,
                                   anthropic_backup_key=anthropic_backup_key, pr_files=pr_files)
        _keep_stage_calls(conn, review_id, calls, delivery.delivery_id,
                          delivery.attempts)
        settled_bill = records.settle_price(conn, review_id, bill, book=book)
        settled = True
        # WHAT IT COST, ONTO THE COMMENT, AND FROM THE SETTLEMENT ITSELF RATHER THAN FROM A SECOND DERIVATION: the figure
        # the settlement wrote to the row's `dollars`, which the cost line prints for every review (`summary._money`).
        # `None` unless the settlement knew the whole cost
        # (`Charge.cost`), so the line says nothing rather than a zero or a floor — and the key is always written, which is
        # how the line tells a hosted review from the CLI's. A float because the report is JSON-shaped; the Decimal lives
        # in the row. Nothing is charged (cleanup 8d of the own-key program), so there is no price beside it.
        report["cost_usd"] = None if settled_bill.cost is None else float(settled_bill.cost)
        # THE INSTALLATION ASKED FOR ULTRA AND THIS BOX IS NOT SERVING IT: the review ran on the box's
        # default and was just priced as it, and its own comment says so beside that price
        # (`comment/summary.py`, `c.ultra_off`). Present only when it happened.
        if choice.ultra_off:
            report["ultra_off"] = True
        # WHAT THE SUMMARY SAYS ABOUT WHICH REVIEW THIS IS, each present only when it applies
        # (`comment/summary.py`): the product's name on the cost line when an ultra book priced it — by the book's
        # MODE, so an ultra review on either ultra arm is named as one whichever arm the box's setting names; the
        # stamp that says this summary is the review a command bought; and the command that buys the other product,
        # only where it can be asked for and would change anything — `products.refusal` is the one answer
        # to "can it be asked here", the same call `review` refuses by (`_name_the_product`).
        _name_the_product(report, book=book, settings=settings, repo=target.repo)
        if upgrade is not None:
            report["upgrade"] = upgrade
        previous = _rounds_before(conn, target)
        # THE EARLIER FINDINGS, JUDGED ONCE AND BEFORE THE POST (`_earlier_findings`): the summary lists the
        # ones still open beside this round's and counts the ones whose lines changed, and the settlement below
        # appends its line to those — from this one answer.
        # INSIDE THE SWITCH THE TITLES OF THE ONES WHOSE LINES CHANGED ARE READ TOO, for the block's struck rows
        # (`_changed_rows`) — behind the same gate as every block step (`_banners_for`), so nothing else reads more.
        # AND THE COMMENTS ANOTHER ROUND RECORDED AT THIS VERY HEAD ARE JUDGED, behind the same gate: a command's round
        # over the block of its own commit carries that block's findings, which no other round could call open (B9).
        judged = (early_judged if page_style is not None
                  else _earlier_findings(conn, target, diagnostics, token=token, judge=judge,
                                         changed_texts=banners is not None, at_head=banners is not None))
        # INSIDE THE REDRAWN COMMENT WHAT THE CHECK CALLED FIXED IS CLOSED HERE, BEFORE THE POST (`_settle_fixed`),
        # and the summary below reads what closed — never what was merely called fixed.
        closed: set = set()
        if page_style is not None:
            try:
                closed = _settle_fixed(conn, target, checked, judged, token=token, lang=label_lang,
                                       review_id=review_id)
            except Exception as exc:  # noqa: BLE001 - it promises not to; a line is not worth the review
                print(f"diffox: {target.repo}#{target.pr}: fixed findings not settled ({type(exc).__name__}: {exc})",
                      file=sys.stderr)
            if closed:
                print(f"diffox: {target.repo}#{target.pr} earlier findings: fixed={len(closed)}", file=sys.stderr)
        try:
            # INSIDE THE REDRAWN COMMENT a finding whose lines changed stays open until a check closed it.
            carried = _still_open(judged, target.repo, fixed=closed if page_style is not None else None)
            # NOT ON THE REDRAWN COMMENT: "lines changed" is no fact there — a finding the check closed
            # is counted as fixed (`page`'s last-round line reads the record), and one it did not is still open.
            changed_under = None if page_style is not None else _changed_under(judged)
        except Exception as exc:  # noqa: BLE001 - rows about earlier findings never cost the review
            carried = changed_under = None
            print(f"diffox: {target.repo}#{target.pr}: the earlier rows could not be built "
                  f"({type(exc).__name__}: {exc}); the summary lists none", file=sys.stderr)
        if judged is not None and judged.findings:
            # SAID, so that "two earlier findings were listed", "nothing was open" and "it could not be told"
            # are three different journals and not one silence (`CLAUDE.md`, Records).
            print(f"diffox: {target.repo}#{target.pr}: {len(judged.findings)} earlier finding(s) judged before "
                  f"the post; " + ("could not be told whole, no earlier rows" if carried is None
                                   else f"{len(carried)} still open, {changed_under} with changed lines"),
                  file=sys.stderr)
        # 🔴 THE PULL REQUEST HAS ONE SUMMARY, AND A LATER ROUND WRITES INTO IT (2026-10-12). On a
        # first round `standing` is `None` and the placeholder becomes the result, as it always did.
        #
        # THE LIVING COMMENT'S ID REACHES THIS CALL AND NOTHING ELSE. The row and `surface` go on
        # naming the round's own placeholder, because three endings pick the comment to rewrite from
        # those two places — `_end_the_surface`, `_give_up`, the moved ending — and the living id in
        # either would turn the pull request's summary into "this review did not finish".
        standing = _standing_summary(
            conn, target, review_id=review_id, upgrade=upgrade, token=token, bot_id=bot_id,
            living=living)
        into_block = shown = None
        # WHETHER THIS ROUND STOOD DOWN over the review a command bought of its commit, by either arm below — its summary
        # comment or its review block (B9). Inside the switch such a round shows nothing at all (`silent`, after the post).
        stood_down = False
        if standing is not None and standing.stand_down:
            # THIS COMMIT'S OWN REVIEW, AND THE ONE A COMMAND BOUGHT OF THE SAME COMMIT IS STANDING:
            # no summary of its own (`supersede_summaries` used to fold it on arrival instead).
            stood_down = True
            posted = standing.id
            print(f"diffox: {target.repo}#{target.pr} @ {(target.head_sha or '')[:12]}: the commit's "
                  "own review writes no summary over the one a command bought of it", file=sys.stderr)
            _record_stood_down(conn, review_id, change_record=change_record, touch_record=touch_record)
        else:
            # WHAT THE SUMMARY SAYS, ONCE, FOR EITHER SURFACE: the issue comment `post` writes, and the review block's
            # body (`summary_markdown`, the same render) for a repository inside the switch.
            published = dict(
                report=report,
                diagnostics=diagnostics,
                lang=review_lang,
                diagram=translated,
                inline_placed=placed_ids,
                inline_on_file=on_file_ids,
                mention=mention,
                settings_url=settings_url,
                titles=titles,
                previous=previous,
                change=change,
                # THE PICTURE OF WHAT THE CHANGE TOUCHES, `None` for every review that draws none
                # (`_settled_touch`).
                touch=touch,
                # THE EARLIER FINDINGS STILL OPEN, listed in the table beside this round's, and how many this head
                # changed the lines of, for the line under it. Both `None` when the
                # answer was not whole.
                carried=carried,
                changed_under=changed_under,
                # WHICH ROUND THIS IS, and so which form the line and the picture take: open under the verdict on a
                # clean first review; on every other, an unknown round included, the picture open after the
                # findings and the line folded.
                first_round=the_round.first,
                # THIS REVIEW'S OWN CONSOLE PAGE, for the footer's "details" and the held line's "see them".
                details_url=review_url_for(settings.public_url, target.installation_id, review_id),
                # THE REDRAWN COMMENT, for a repository inside `DIFFOX_COMMENT_V2_REPOS` (spec 2026-11-02): `None`
                # everywhere else, and the summary is drawn as it always was.
                page=page_style,
                # AND WHAT IT LISTS AS FIXED: every finding of the pull request a round's check closed, read from the
                # record (`_fixed_rows`). `None` outside the switch.
                fixed=_fixed_rows(conn, target, review_id) if page_style is not None else None,
                # AND WHAT SOMEBODY CLOSED BY HAND that the check did not call fixed (`_closed_rows`): a quiet fold at
                # the page's foot. `None` outside the switch.
                closed=_closed_rows(judged, fixed=closed) if page_style is not None else None,
                # AND WHAT SOMEBODY CLOSED BY HAND THAT THIS ROUND FOUND AGAIN (`_closed_again`): this round's own row,
                # folded under that thread rather than counted open. `None` outside the switch.
                closed_again=_closed_again(judged, diagnostics) if page_style is not None else None,
            )
            # ONE REVIEW BLOCK, FOR A REPOSITORY INSIDE `DIFFOX_ONE_BLOCK_REPOS` (one-review-block, B1, B4, B5): the
            # summary is the block's body and the findings its comments. `None` is a repository outside it, or a block
            # nobody could read; a `fell_back` is a round the block does not carry (B1: nothing to post and no block;
            # or GitHub refused it). Both write the issue comment below, exactly as before the switch.
            # `shown` IS ALSO WHAT TELLS INSIDE THE SWITCH FROM OUTSIDE IT below, where the inline batch is decided:
            # `None` outside, a set inside (`_shown_on`).
            shown = (_shown_on(conn, target, review_id=review_id)
                     if _one_block_page(settings, target.repo) else None)
            into_block = (_publish_in_block(
                conn, target, review_id=review_id, token=token, bot_id=bot_id, lang=label_lang, judged=judged,
                inline=inline, restored=restored, placed_at=placed_at, shown=shown, published=published,
                find=found_block, publish=publish_block, upgrade=upgrade)
                if shown is not None else None)
            if into_block is not None and into_block.fell_back is None:
                posted = into_block.review_id
                if into_block.stood_down:
                    # THE SAME ENDING AS THE ONE ABOVE, OVER A BLOCK (B9): the command's review of this commit is the
                    # block, and its records say this review printed nothing (`block_stands_down`).
                    stood_down = True
                    _record_stood_down(conn, review_id, change_record=change_record, touch_record=touch_record)
            else:
                posted = post(
                    target,
                    token=token,
                    # THE PLACEHOLDER BECOMES THE RESULT on a first round: one comment per review rather
                    # than two, and the id the thumb loop knows about is the same one from the first
                    # second. On a later round the LIVING SUMMARY becomes the result and the placeholder
                    # is the fallback — `post_review` tries the one, then the other, then a new comment.
                    edit_id=standing.id if standing is not None else pending_id,
                    fallback_id=pending_id if standing is not None else None,
                    **published,
                )
    finally:
        if not settled:
            # A SECOND SETTLEMENT IS HARMLESS AND THIS IS THE FIRST ONE. `settle_price`
            # is idempotent — `one_charge_per_review_and_kind` makes the ledger insert a no-op —
            # so the flag is about the PARTIAL mark rather than about double charging:
            # a bill closed here is missing whatever had not answered yet.
            #
            # THE TRANSLATOR MAY STILL BE RUNNING. The reader stages are daemon threads
            # nothing joins on the way out (`fanout.detach`), so the exception reaches
            # here at once and a late `bill.add` can land while this settles. `Bill` takes ONE lock on both
            # sides — `add` writes under it and `total()`/`as_usage()` SNAPSHOT under it
            # — so the read is of one moment and a late add either made it or did not.
            # (It did not always: the readers iterated the live dict, and a concurrent
            # `add` could raise `RuntimeError: dictionary changed size during iteration`
            # here, INSIDE the `finally`, losing the settlement and replacing the real
            # cause.) What it costs is a stage missing from a bill already marked
            # partial. Waiting instead would hold a failed review open for the length
            # of a translation nobody will read.
            bill.partial = True
            # 🔴 WRAPPED, BECAUSE A FAILING SETTLEMENT MUST NOT REPLACE THE CAUSE. This
            # runs on the exception path, where `conn` may be the transaction that just
            # broke; raising here would substitute a database error for the real one and
            # the journal would name the wrong failure. The loss is recorded loudly.
            try:
                # WAIVED AS THE ROUND IS: a release reviewed without a charge does not become one because it failed.
                records.settle_price(conn, review_id, bill, book=book)
            except Exception as exc:  # noqa: BLE001 - see above
                print(f"diffox: the bill for {target.repo}#{target.pr} could not be "
                      f"settled ({type(exc).__name__}: {exc}) — the review ran and "
                      f"the row carries no price", file=sys.stderr)
    # 🔴 THE ID STOPS BEING A PLACEHOLDER THE MOMENT THE POST USES IT, and the failure
    # path must stop treating it as one. `post` PATCHes `edit_id` into the full review, so
    # from here that comment IS the published review — and the caller's `except` was
    # editing it down to "not reviewed — something went wrong on our side" on any later
    # exception. Two things were lost with it: the review the customer paid for, and the
    # marker `existing_comment` reads, so the retry found nothing, cloned, prepared and
    # reviewed again and BILLED A SECOND TIME. The test that came with the hand-up
    # injected its failure BEFORE the post, so this half had no coverage at all.
    #
    # 🔴 AND IMMEDIATELY AFTER THE POST, NOT AFTER THE INLINE BATCH. The first attempt
    # cleared it further down and the inline batch raises BETWEEN the two — which is
    # the exact call the incident is about, so the fix skipped the case it was for.
    # Its own test caught that.
    if surface is not None:
        surface.pop("pending_id", None)
    # THE ROUND'S SUMMARY IS A REVIEW BLOCK'S BODY, AND `posted` THAT REVIEW'S NUMBER — not an issue comment's id,
    # which is what every step below took it for until the one-review-block switch. Each of them is told.
    in_the_block = into_block is not None and into_block.fell_back is None
    if in_the_block:
        # NO SUMMARY COMMENT OF OURS STAYS ON THE PAGE BESIDE THE BLOCK (B1, B2): this round's placeholder, and the
        # issue comment an earlier round with no findings wrote its summary into — "the first round that has findings
        # posts the block and deletes that comment". ON A PULL REQUEST FROM BEFORE THE SWITCH THAT COMMENT IS FOLDED
        # INSTEAD (B8, `_from_before_the_switch`), asked only when there is one. A round that stood down (B9) takes
        # its own placeholder off and leaves everything else as the command's review left it.
        summary_comment = standing.id if standing is not None and not into_block.stood_down else None
        _off_the_page(conn, target, placeholder=pending_id, summary=summary_comment, block_id=posted, token=token,
                      lang=label_lang,
                      fold=summary_comment is not None and _from_before_the_switch(target, token=token, bot_id=bot_id))
        print(f"diffox: {target.repo}#{target.pr} @ {(target.head_sha or '')[:12]}: this round's summary is the "
              f"body of review block {posted}"
              + (", which a command's review of this commit wrote and this round stood down over"
                 if into_block.stood_down else "")
              + (", posted below the one it replaces" if into_block.moved else "")
              + (", which still stands" if into_block.kept_old else ""), file=sys.stderr)
    # WHERE THE WRITE WENT, decided before the placeholder is touched: `posted` is the living comment's id
    # only when the write into it was acknowledged (a refused one lands in the placeholder or a new comment).
    wrote_living = (not in_the_block and standing is not None and not standing.stand_down
                    and posted == standing.id)
    # THE BANNER THIS ROUND PUT UP IN THE PLACEHOLDER'S STEAD (one-review-block B3, B7), AS THE PLACEHOLDER'S ID ABOVE:
    # from here it is no failure path's to rewrite. Most rounds wrote their summary over the body it stood on, banner
    # and all (`_the_post_wrote_over`); one that wrote it somewhere else — GitHub refused the block, the block could
    # not be read, the round stood down — takes it down here, after the post and raising nothing.
    if banners is not None and banners.up is not None:
        if _the_post_wrote_over(banners.up, into_block, in_the_block=in_the_block, wrote_living=wrote_living,
                                standing=standing):
            banners.forget()
        else:
            banners.down(token)
    # THE PLACEHOLDER COMES OFF THE PAGE once the summary is somewhere else. `retire_placeholder`
    # raises nothing and answers where the summary stands: the living comment, or — when GitHub
    # refuses the delete — the placeholder itself, and the fold below then reduces the older copy.
    if (not in_the_block and standing is not None and posted == standing.id and pending_id is not None
            and pending_id != posted):
        posted = retire_placeholder(target, pending_id, posted, token=token)
    if standing is not None and not standing.stand_down and not in_the_block:
        # 🔴 SAID, BECAUSE SILENCE HERE WAS THREE THINGS AT ONCE: a first round, a record that named no summary,
        # and a write that went exactly where it should. Only the refusals spoke, so "the feature works" could
        # be read from the journal only as an absence — and the first live read of this change, the App's own
        # DELETE of its placeholder included, is made from this line (`CLAUDE.md`, Records).
        where = (f"this round's summary was written into the pull request's summary comment {standing.id}"
                 + ("" if posted == standing.id
                    else f", then moved into this round's own comment {posted} when its placeholder "
                         "could not be deleted")
                 if wrote_living else
                 f"the pull request's summary comment {standing.id} did not take the write, so this "
                 f"round's summary is in its own comment {posted}")
        print(f"diffox: {target.repo}#{target.pr} @ {(target.head_sha or '')[:12]}: {where}", file=sys.stderr)
    # 🔴 THE ID IS RECORDED NOW, AND IT USED TO BE THROWN AWAY. `post_review`'s docstring
    # has said "the caller has a row to put it in" since it was written, and this caller
    # only ever passed it to `_label` to build a URL fragment. That was harmless while the
    # comment said nothing about feedback; it stopped being harmless when `comment/summary`
    # began ending every review with "React with 👍 or 👎 — we read it". A reaction lives
    # on a COMMENT, so a service that cannot name the comment it posted cannot keep that
    # promise — and `service.thumbs` reads the column this line writes.
    #
    # 🔴 DIRECTLY AFTER THE POST, AND IT STOOD BEHIND THE INLINE BATCH. "Published" is true
    # from the line above, and the retry reads it from the row: with the mark written
    # further down, anything that raised in between left a row that named the comment and
    # did not say it was the review. The next handout then took a charged, unpublished
    # review to the gates — and the pull request's ceiling, closed by this review's own
    # completed head, refunded it and edited the published summary into "this review did
    # not finish". `test_a_paid_review_refused_by_a_gate_is_refunded.py::
    # test_a_PUBLISHED_review_is_not_ended_as_paid_when_what_FOLLOWED_the_post_fell_over`.
    #
    # A duplicate-check return above (`already is not None`) exits without reaching here
    # and records the same mark there: the comment it found was posted by an earlier
    # delivery on this head, which is this row.
    #
    # AND THE ROW SAYS THE SUMMARY IS THERE, which the id alone cannot: the placeholder's
    # id was recorded before the engine and the summary is usually that comment edited.
    # `records.published_comment` reads the mark, and a later delivery on this head ends on
    # it before it can touch anything this one published.
    if type(posted) is int:
        try:
            # A BLOCK'S MARK IS `record_published_in_block`'S, for the reason the duplicate guard above gives:
            # `reviews.comment_id` names an issue comment to every one of its readers.
            if in_the_block:
                records.record_published_in_block(conn, review_id, block_id=posted)
            else:
                records.record_published(conn, review_id, posted)
        except Exception as exc:  # noqa: BLE001 - nothing past the post may raise
            print(f"diffox: comment id not recorded for {target.repo}#{target.pr} "
                  f"({type(exc).__name__}: {exc}) — the review is posted, 👍/👎 on it "
                  f"cannot be read back, and the row is not marked published, so the next "
                  f"delivery on this head runs until its duplicate check marks it",
                  file=sys.stderr)
    # 🔴 THE BUTTON'S FUNNEL, ONTO THE FINDINGS THEMSELVES. Everything the suggestion
    # stage knows about ONE finding — offered, or the sentence saying why not — has until
    # now existed only in a journal line on this box. AFTER the post because it decides
    # nothing about the review; wrapped because a record must never cost a review that is
    # already published and already paid for.
    if fix_record:
        try:
            wrote = records.record_fix_outcomes(
                conn, review_id, offered=fix_record.get("offered") or (),
                refused=fix_record.get("reasons") or {})
            print(f"diffox: fix outcomes recorded on {wrote} finding(s)", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 - see above
            print(f"diffox: fix outcomes not recorded ({type(exc).__name__}: {exc})",
                  file=sys.stderr)
    # AFTER THE SUMMARY, ALWAYS. A 422 on this batch loses the inline copy and nothing
    # else — the findings are still in the summary's prompt block — and by here the
    # delivery is past the point where a retry is safe: raising would buy the whole
    # review a second time.
    #
    # NOT FOR A ROUND PUBLISHED INTO THE REVIEW BLOCK: its findings are the block's comments. EVERY OTHER ROUND INSIDE
    # THE SWITCH GETS IT, AS BEFORE THE SWITCH — a block nobody could read, a first block GitHub refused, an edit it
    # refused, a round with no block to post — because its summary has just been rendered as today's, with the placed
    # findings left to their lines, and without this batch they would be on no line at all. ONE THING IS LEFT OUT
    # THERE: a comment a person deleted is not posted again (ruling 4, `block.fresh` over `shown`).
    #
    # AND NOTHING FOR A ROUND THAT STOOD DOWN INSIDE THE SWITCH, BY EITHER ARM (the controller's ruling, B9): the review
    # a command bought of this commit is on the page, and this one shows nothing beside it — no comment, and no review
    # headed by `_review_body` that a later round would take for a block from before the switch (`old_blocks`).
    # Outside the switch the commit's own review posts its batch as it always did.
    silent = stood_down and banners is not None
    batch = inline if shown is None else [*block.fresh(inline, restored, shown), *restored]
    if batch and not in_the_block and not silent:
        try:
            # THE BODY COUNTS WHAT THIS BLOCK CARRIES, one comment per finding (`_inline_comments`), and names the
            # commit the comments are anchored to — the same `head_sha` as `commit_id`, one value for both.
            post_inline_review(target, token=token, commit_id=target.head_sha,
                               comments=batch, body=(_page_review_body(len(batch), label_lang)
                                                     if _page_for(settings, target.repo) is not None
                                                     else _review_body(len(batch), target.head_sha, label_lang)))
        except InlineReviewNotPosted as exc:
            print(f"diffox: {exc}", file=sys.stderr)
    # 🔴 AFTER THE POST AND OUTSIDE ITS `try`, deliberately, and both halves matter.
    # AFTER, because the ids do not exist until the comments do. OUTSIDE, because a
    # refused BATCH does not mean there is nothing to name: comments from an earlier
    # review of the same pull request are still standing, still carry markers, and the
    # findings this review recorded for those defects are entitled to know which comment
    # a reader is looking at. Skipping the read on a 422 would leave those rows saying
    # "never placed inline" about comments that are on screen.
    #
    # ⚠️ AND THE GUARD IS `diagnostics`, NOT `placed_ids`, WHICH IS WHAT IT USED TO BE.
    # A push moves the diff: a defect placed on its own hunk in review A can be
    # UNPLACEABLE in review B, which re-finds it. B's row is real and A's comment is
    # still on screen, so `placed_ids` being empty is not "there is nothing to name" —
    # it is "nothing NEW was placed". The only case that buys nothing is a review with
    # no findings at all. The old guard's stated
    # reasoning named two other scenarios and was wrong about both: a refused batch is
    # decided AFTER `placed_ids` is built, and a re-review whose findings were all
    # commented before still counts each of them as placed — so neither empties the set.
    # 🔴 NOTHING PAST THE POST MAY RAISE, AND TWO STEPS HERE COULD. The paragraph above
    # the inline batch already states the rule — "by here the delivery is past the point
    # where a retry is safe: raising would buy the whole review a second time" — and then
    # this read and the write below sat outside any guard. Both touch the network or the
    # database after ~17-25 minutes of review, which is exactly when a deploy may have
    # restarted the service or dropped the connection; the deploy runbook
    # describes that as a supported situation.
    #
    # What escaped reached `review`'s blanket `except`, which stamped "not reviewed —
    # something went wrong on our side" onto a commit whose review was VISIBLY on the
    # pull request beside it.
    #
    # PRINTED LOUDLY AND NOT SWALLOWED. These rows are what `service.thumbs` and the
    # outcome loop read; losing one is a real gap and the journal is where a gap is
    # allowed to be recorded. What is not allowed is losing the review for it.
    # A ROUND THAT STOOD DOWN SILENT NAMES NO COMMENT, AND ITS FINDINGS ARE MARKED AS SHOWN NOWHERE
    # (`records.record_stood_down`): the comments its fingerprints match are the command's review's, already named by
    # that review's rows, and a finding counts once (R2). Marked, its findings stay out of what a later round reads as shown before
    # (`findings_published_before`), so one found again is new to the move and to the tag alike — and `published` stays
    # the engine's word, which the console reads.
    if diagnostics and silent:
        try:
            with conn.transaction():
                unshown = records.record_stood_down(conn, review_id)
            print(f"diffox: {target.repo}#{target.pr} @ {(target.head_sha or '')[:12]}: {unshown} finding(s) of the "
                  "review that stood down are marked as shown nowhere", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 - see above
            print(f"diffox: {target.repo}#{target.pr}: the findings of the review that stood down are not marked as "
                  f"shown nowhere ({type(exc).__name__}: {exc}) — a later round will not call them new",
                  file=sys.stderr)
    elif diagnostics:
        try:
            _record_inline_ids(conn, review_id, target, token=token, bot_id=bot_id)
        except Exception as exc:  # noqa: BLE001 - see above
            print(f"diffox: inline ids not recorded for {target.repo}#{target.pr} "
                  f"({type(exc).__name__}: {exc}) — the comments are posted and the "
                  f"outcome loop cannot name them", file=sys.stderr)
    labelled = _label(target, token=token, diagnostics=diagnostics, report=report,
                      posted=posted, block=in_the_block, status=status, lang=label_lang,
                      base_changed=base_changed_line)
    _keep_label(conn, review_id, target, labelled)
    # 👀 COMES OFF, AND 👍 GOES ON ONLY WHEN THERE WAS NOTHING TO SAY. A thumb over a
    # review that published findings would read as approval of the change, which is a
    # judgement `CLAUDE.md` forbids this bot to make; over a clean one it is the
    # smallest honest signal there is.
    #
    # 🔴 AND "NOTHING TO SAY" IS NOT `not diagnostics`: `comment.nothing_to_say` is the one place that tells a clean
    # review apart, and the label beside this thumb asks it the same question so the merge box and the reaction cannot
    # disagree. (A review whose agents died and whose survivor raised nothing was the first empty list it kept from a
    # thumb, until the lens engine that could lose an agent was deleted.)
    #
    # 🔴 NOR IS A REVIEW WHOSE SETTINGS HELD ITS FINDINGS. The installation's own holds (`summary.settings_held`) leave
    # an empty list too, under a comment whose heading says the settings held them — ten pull requests were thumbed that
    # way on 2026-10-08. `nothing_to_say` reads the report for that, so this thumb, the label and
    # the heading answer from one count.
    _settle_reactions(target, surface, token=token,
                      clean=nothing_to_say(diagnostics, report),
                      react=react, unreact=unreact)
    # THE FINDINGS BEFORE THIS ONE, told with one line where their lines changed (`service/addressed`), from the
    # answer judged before the post. ONLY A WHOLE ANSWER IS HANDED ON. One the budget cut short listed no earlier
    # finding in the summary, so there is nothing for the settlement to disagree with — and after the post there is
    # no bound, so it reads the rest. AFTER everything this review posts, so a
    # failure here costs a thread its line and nothing the customer paid for — the same
    # ranking `_keep_findings` and `record_fix_outcomes` make one screen up.
    #
    # 🔴 ASKED AGAIN, BECAUSE THE STEP BELOW WRITES ONTO OTHER ROUNDS' COMMENTS. `moved` was asked once, before
    # the post; the reader stages, the read of earlier findings, the post and the inline batch all came after it.
    # A push that landed in that window can have been reviewed by now, and to this round its findings are "on
    # another commit" — it would tell them as earlier. A head that cannot be asked about is treated as moved: what
    # skipping costs is a line one round late.
    #
    # THE STEP THAT CAME AFTER THIS ONE IS GONE (2026-10-14). It rewrote the body of every earlier round's review
    # block of ours to "⏪ Earlier review of `sha`" and journalled "rewrote N earlier review heading(s)"; a block's
    # body is a fact about its own round now, written once (`_review_body`), so no later round has anything to
    # correct in it. A block rewritten before that day keeps the line it was given.
    asked_ok = True
    try:
        still_head = moved(target, token=token) is None
    except Exception as exc:  # noqa: BLE001 - nothing past the post may raise; see above
        still_head = False
        asked_ok = False
        print(f"diffox: {target.repo}#{target.pr}: could not ask whether the head moved after the post "
              f"({type(exc).__name__}: {exc}); earlier findings left for the next round",
              file=sys.stderr)
    if asked_ok and not still_head:
        print(f"diffox: {target.repo}#{target.pr} @ {(target.head_sha or '')[:12]}: the head moved after the post; "
              "earlier findings are left for the round that reviews it", file=sys.stderr)
    if still_head:
        # A COMMENT THE BLOCK'S MOVE DELETED IS TOLD NOTHING: it is not there to take the line, and its reading is kept
        # (`block.publish`). The rest of the answer is handed on as it was judged.
        if judged is not None and into_block is not None and into_block.deleted:
            judged = judged._replace(findings=tuple(f for f in judged.findings
                                                    if f.comment_id not in set(into_block.deleted)))
        try:
            # THE REDRAWN COMMENT CLOSED WHAT ITS CHECK CALLED FIXED BEFORE THE POST, and closes nothing because its
            # lines changed (R4): the lines-changed settlement is not run for it.
            counts = {} if page_style is not None else addressed(
                conn, installation_id=target.installation_id, repo=target.repo,
                pr=target.pr, head_sha=target.head_sha, token=token,
                lang=label_lang,
                judged=judged if judged is not None and judged.complete else None)
            if counts:
                print(f"diffox: {target.repo}#{target.pr} earlier findings: "
                      + " ".join(f"{k}={v}" for k, v in counts.items()), file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 - a line is not worth a second paid review
            print(f"diffox: earlier findings not settled for {target.repo}#{target.pr} "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)
    # THE SUMMARIES BEFORE THIS ONE, folded under a line that points here
    # (`summary.superseded_body`). Once the page opened on an earlier round's "5
    # blocking" three rounds after it stopped being true. LAST, and for `addressed`'s
    # reason: what this costs on failure is an old comment left as it was.
    #
    # OVER A BLOCK NO ISSUE COMMENT STANDS (`block_id`, one-review-block B8): every live summary comment folds under
    # the block, the net under the one `_off_the_page` took off or folded — a summary comment this round could not
    # read or write stays on top of the page otherwise, the newest-published round being a block from now on and
    # nothing naming that comment again.
    try:
        # WHICH REVIEW OF THE COMMIT `posted` IS, from the value its stamp was rendered from — the fold
        # decides which summary stands by it and must not have to read it back off the page.
        folded = supersede(target, token=token, bot_id=bot_id, lang=label_lang, upgrade=upgrade,
                           **({"keep_id": None, "block_id": posted} if in_the_block else {"keep_id": posted}))
        if folded:
            print(f"diffox: {target.repo}#{target.pr} folded {folded} earlier summar"
                  f"{'y' if folded == 1 else 'ies'}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - an old comment is not worth a second paid review
        print(f"diffox: earlier summaries not folded for {target.repo}#{target.pr} "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
    return posted


def _name_the_product(report: dict, *, book: "pricing.PriceBook", settings: Any, repo: str) -> None:
    """Onto `report`, which product the summary names: `product` when an ultra book prices the review — by the book's
    MODE, so either ultra arm is named as one — and otherwise `ultra_hint`, the box that buys the other product, only
    where it can be asked for (`products.refusal`, the one answer to "can it be asked here"). Neither, elsewhere. One
    rule for the round's summary and for the page of a release that is not reviewed again (`_release_seen`), whose
    commands are every round's."""
    if book.mode == pricing.book_for_arm(products.product_arms(settings.ultra_arm)[products.ULTRA]).mode:
        report["product"] = products.NAMES[products.ULTRA]
    elif products.refusal(command=products.ULTRA, mapped=mapped_arm(settings, repo),
                          ultra_selectable=settings.ultra_selectable) is None:
        report["ultra_hint"] = True


def _settle_reactions(target: ReviewTarget, surface: "dict | None", *, token,
                      clean: bool, react, unreact) -> None:
    """Take the 👀 back, and leave a 👍 when the review had nothing to say.

    The 👀's id lives on `surface` from the moment the placeholder went up, so a review
    that ended anywhere — posted, failed, head moved — can take it back from one place.
    A surface with no id (the placeholder never posted, or a caller older than the
    reaction) leaves nothing to remove and removes nothing.
    """
    eyes = surface.pop("eyes", None) if isinstance(surface, dict) else None
    if eyes is not None and unreact is not None:
        unreact(target, eyes, token=token)
    if clean and react is not None:
        react(target, "+1", token=token)


def _files_in(payload: "str | None") -> "int | None":
    """How many files the prepared diff touches, or `None` when the payload cannot say.

    Counted from the SAME payload placement reads (`prepared.stdout`), through the same
    parser, so the status row and the inline comments cannot disagree about the diff.
    `None` — not zero — when there is nothing readable: an unreadable payload is not an
    empty diff, and the empty-diff exit was taken before this is reached anyway.
    """
    from diffox.comment.placement import spans_from_hunks  # noqa: PLC0415
    from diffox.context.diff import parse_diff  # noqa: PLC0415

    try:
        diff = (json.loads(payload or "") or {}).get("diff") or ""
        spans = spans_from_hunks(parse_diff(diff))
    except (ValueError, AttributeError, TypeError):
        return None
    return len(spans) if spans else None


def _label_stage(target: ReviewTarget, *, token, status, text: str) -> None:
    """One more `pending` row saying which stage the review is in — see `_label_pending`
    for why a failure here is a journal line and never a second paid review."""
    try:
        status(target, token=token, description=text, state="pending")
    except (GitHubError, OSError) as exc:
        print(f"diffox: no stage row for {target.repo}#{target.pr} — {exc}",
              file=sys.stderr)


def _label_pending(target: ReviewTarget, *, token, status,
                   lang: "str | None" = None) -> None:
    """Say we started, before anything that can take a minute.

    Fails the same way `_label` does — loudly, and without costing the review. Here the
    argument is even plainer: nothing has been spent yet, and a delivery sent back to
    `pending` because a LABEL could not be written would then spend it twice.
    """
    try:
        status(target, token=token, description=t("d.reviewing", lang),
               state="pending")
    except (GitHubError, OSError) as exc:
        print(f"diffox: no pending row for {target.repo}#{target.pr} — {exc}",
              file=sys.stderr)


#: The engine's exit code for each way Anthropic refuses a key, turned back into the refusal (`harness/cli`'s map, read
#: the other way), and the settlement each ends a review's row with (`records.SETTLEMENTS`).
_REFUSAL_BY_EXIT = {code: refusal for refusal, code in KEY_REFUSAL_EXITS.items()}
_KEY_SETTLEMENTS = {KEY_REFUSED: "key_refused", KEY_NO_CREDIT: "key_no_credit"}


def _key_refused(conn, target: ReviewTarget, *, refusal: str, review_id: str, token, status, settings,
                 lang: "str | None", pending_id: "int | None", notice, banners: "_Banners | None",
                 surface: "dict | None", unreact: Callable[..., bool]) -> None:
    """End a review that ran on its account's own Anthropic key, which Anthropic refused (`refusal`: the key, or its
    credit), and tell the pull request what to do about it, in the reader's language (`summary.key_note_body`;
    2026-11-25, step 4 of the own-key program).

    WHAT A READER SAW BEFORE, AND WHY IT HAD TO GO: an engine that exited non-zero is an ordinary failure — "not reviewed
    — something went wrong on our side" on the commit, the placeholder saying the same and promising a retry, and the
    queue retrying the delivery on the same refused key. All of it was false of a key the customer can mend in a minute.

    THE ROW FIRST (`key_refused` / `key_no_credit`), because it is the write that must not be lost to a second failure;
    then the commit's row, with the note's title and a link to the key card (`key_url_for`); then the note itself: the
    placeholder this round posted becomes it, and a round that put up a banner instead takes the banner down and posts the
    note once on the pull request (`notice`, the cards' marker). The 👀 comes off. Every GitHub step is best effort and
    journalled: the review has already ended, and its note must not replace the row that says why. NOTHING IS CHARGED
    (no price was settled: the engine never answered) and NOTHING IS SAID OF MONEY OR OF THE KEY ITSELF."""
    from diffox.comment.summary import key_note_body, key_note_title  # noqa: PLC0415 - as `moved_body` is

    url = key_url_for(settings.public_url, target.installation_id)
    title, body = key_note_title(refusal, lang=lang), key_note_body(refusal, lang=lang, settings_url=url)
    records.settle(conn, review_id, _KEY_SETTLEMENTS[refusal])
    print(f"diffox: {target.repo}#{target.pr} not reviewed — Anthropic refused installation "
          f"{target.installation_id}'s own key ({refusal}); the pull request is told, and nothing is retried",
          file=sys.stderr)
    try:
        status(target, token=token, state="success", description=title, target_url=url)
    except (GitHubError, OSError) as exc:
        print(f"diffox: no status row for {target.repo}#{target.pr} — {exc}", file=sys.stderr)
    if banners is not None:
        banners.down(token)
    said = False
    if pending_id is not None:
        try:
            edit_comment(target, pending_id, body, token=token)
            said = True
        except Exception as exc:  # noqa: BLE001 - the note may not replace the row
            print(f"diffox: the placeholder on {target.repo}#{target.pr} could not become the key's note "
                  f"({type(exc).__name__}: {exc}); posting it on its own", file=sys.stderr)
    if not said and notice is not None:
        try:
            notice(target, token=token, kind=_KEY_SETTLEMENTS[refusal], body=body)
        except (GitHubError, OSError) as exc:
            print(f"diffox: no key note on {target.repo}#{target.pr} — {exc}", file=sys.stderr)
    _settle_reactions(target, surface, token=token, clean=False, react=None, unreact=unreact)


def _label_moved(target: ReviewTarget, *, token, status,
                 lang: "str | None" = None, ran: bool = True) -> None:
    """Resolve the pending row on the one path that posts no comment.

    `ran` IS THE PATH: the head moved during the review (`d.moved_own_key`) or before it started, a force-push taking it
    away before the clone (`d.moved_free_own_key`). NEITHER SAYS ANYTHING ABOUT MONEY: nothing is charged (cleanup 8d of
    the own-key program), and the sentences without the money clause — an own-key account's — are the only ones
    left."""
    said = "d.moved_own_key" if ran else "d.moved_free_own_key"
    try:
        status(target, token=token, state="success", description=t(said, lang))
    except (GitHubError, OSError) as exc:
        print(f"diffox: no status row for {target.repo}#{target.pr} — {exc}",
              file=sys.stderr)


def _superseded(conn: Any, delivery: Delivery, target: ReviewTarget, *, token: str, settings,
                status: Callable[..., None]) -> bool:
    """End an automatic review a newer push stands in for, before anything is cloned or charged — or answer
    `False`, and the review goes on exactly as it did before this existed.

    THE RULE: a running round is waited for until it ends, and then only the newest push is
    reviewed. The waiting half is `queue.claim_next`'s; this is the other half. Three questions, cheapest
    first, and all three must answer yes:

      1. is a newer automatic delivery of this pull request still waiting (`queue.newer_push`) — one read
         of the queue, which is what keeps a lone push from paying the GitHub call below;
      2. has nothing been paid for or published on this head's row — those endings are `_review_in`'s,
         and they give money back, which this one has none of to give;
      3. does GitHub name another head now (`pulls.moved`) — and this is the one that decides.

    🔴 THE THIRD IS WHY THIS IS NOT THE PREVENTION `records.record_abandoned` SAYS WAS REVERTED ON
    2026-09-10. That one declined a review when a NEWER ROW existed, and a row's time is not branch order: a
    mention on an old commit files that commit's row late. A delivery's arrival is not branch order either —
    GitHub redelivers an old push on request, and `reconcile` asks for the ones it missed — so the first
    question only says the head may have been overtaken. GitHub's current head is what answers it, and a
    head it still names is reviewed whatever arrived after it. A mention is never asked: `newer_push` reads
    automatic kinds only and this is called for automatic kinds only, one tuple for both.

    NOTHING IS SKIPPED. The newer delivery is still `pending`, so it is claimed after this one ends, and its
    base is the last head that PUBLISHED (`_review_in`, `reviewed_heads(published_only=True)`). This head
    never ran: it is neither that base nor a commit the ceiling counts, and the newer review's diff — from
    `prepare`'s fork point with that base to the newer head — runs through its commits.

    THE MOVED-BEFORE-THE-CLONE ENDING'S SURFACE, AND ITS WORDS: `moved` on the row — the panel's "newer commit
    arrived" — and `d.moved_free` on this commit's status, which also ends a "reviewing…" left by an earlier
    handout that was killed before it reserved a run. `overtaken_by` on the row, `record_abandoned`'s key, is
    what tells this ending from a force-push's in the record; the journal line is what a reader counts.
    """
    newer = newer_push(conn, delivery.delivery_id, target)
    if newer is None:
        return False
    review_id = records.remember_review(conn, records._ReviewKey(
        installation_id=target.installation_id, repo=target.repo, pr=target.pr,
        head_sha=target.head_sha or ""))
    # `_review_in`'s hold, for its reason: a delivery of this head still settling on another path is waited
    # out, and the two reads below see what it left.
    records.hold_review(conn, review_id)
    if records.published_comment(conn, review_id) is not None or records.already_paid_for(conn, review_id):
        return False
    overtaken = moved(target, token=token)
    head = (target.head_sha or "")[:12]
    if overtaken is None:
        print(f"diffox: {target.repo}#{target.pr} @ {head} is reviewed although delivery {newer} arrived "
              "after it — GitHub still names it as the head", file=sys.stderr)
        return False
    # The language `_refuse_the_command` resolves, for the status row: the installation's, and the
    # deployment's where it chose none.
    _label_moved(target, token=token, status=status, ran=False,
                 lang=for_tenant(records.installation_lang(conn, target.installation_id)
                                 or settings.default_lang))
    records.settle(conn, review_id, "moved", overtaken_by=overtaken)
    print(f"diffox: {target.repo}#{target.pr} @ {head} is superseded — delivery {delivery.delivery_id} ends "
          f"before the clone: delivery {newer}, a newer push, is waiting and GitHub names {overtaken[:12]} "
          "as the head; nothing posted", file=sys.stderr)
    return True


def _hand_on_later(conn: Any, delivery: Delivery, target: ReviewTarget, *,
                   asked_for: bool) -> None:
    """Queue the question of who reviews the head that replaced `target.head_sha`.

    🔴 BOTH HEAD-MOVED ENDINGS USED TO END ON A SENTENCE — "the head that replaced it has
    its own delivery" — and nothing checked it (`KIND_HAND_ON`). The check
    needs GitHub, and an ending is the wrong place to ask: its label is already written, so a
    failed read there could only be swallowed, or raised into a retry that clones a commit
    that is gone. So the ending asks nothing and queues the question as work (`_hand_on`).

    NOTHING IS QUEUED FOR A MENTION: a person asked for the review that moved, and a
    follow-up is an automatic review obeying a pause the mention skipped.
    """
    if asked_for:
        return
    queued = records.queue_hand_on(conn, target, event=delivery.event, action=delivery.action,
                                   body=delivery.body, kind=KIND_HAND_ON, state=STATE_PENDING)
    print(f"diffox: {target.repo}#{target.pr} — who reviews the head that replaced "
          f"{(target.head_sha or '')[:12]} is "
          + ("queued as " if queued else "already queued as ") + hand_on_id(target),
          file=sys.stderr)


def _hand_on(conn: Any, delivery: Delivery, target: ReviewTarget, *, token: str) -> None:
    """Who reviews the head that replaced `target.head_sha` — asked of GitHub by a worker,
    for the `hand_on` row a moved head's ending queued (`_hand_on_later`). `target` names the
    head that was LEFT, read from the row's id by `review_delivery`.

    A head no delivery has filed is filed HERE, the way the front door files one it queues,
    and a `KIND_FOLLOW_HEAD` job is queued to review it. Filing first is what makes a
    `synchronize` for that head arriving later a duplicate rather than a second review.

    NOTHING IS HANDED ON for a pull request whose answer does not say it is open or says it
    is a draft, for a head GitHub still names, or for a head a delivery of its own has filed.
    That last is the front door's own rule — `reviews_one_per_head_sha` refuses a second
    delivery for a head however the first one ended — and that delivery's ending is its record.

    A MENTION IS REFUSED AS WORK. `_hand_on_later` queues nothing for one, so a row carrying a
    mention's bytes is not one this service writes; handing it on would turn a person's request
    into an automatic review that skips the pause a mention is allowed to skip.

    A FAILED READ RAISES, and that is the point of asking here and not in the ending:
    `worker.run_once` hands the row back and it is asked again, and a read that never
    succeeds ends as a `failed` row carrying its reason — a record, where the ending could only
    have printed a line. `test_a_head_that_replaced_a_moved_one_is_reviewed.py`
    holds every branch.
    """
    if delivery.event in MENTION_EVENTS:
        raise WorkerError(
            f"delivery {delivery.delivery_id} asks to hand on a head for a mention, which this "
            "service never queues; a person's request is not handed to an automatic review"
        )
    left = (target.head_sha or "")[:12]
    now = reviewable_now(target, token=token)
    if now is None:
        print(f"diffox: {target.repo}#{target.pr} is not open or is a draft now; the head "
              f"that replaced {left} is not handed on", file=sys.stderr)
        return None
    if now.head_sha == target.head_sha:
        print(f"diffox: GitHub still names {left} as the head of {target.repo}#{target.pr}; "
              "nothing is handed on", file=sys.stderr)
        return None
    # FILED AND QUEUED TOGETHER OR NOT AT ALL. A head filed with no follow-up queued is one
    # nothing will review and a later `synchronize` is refused for, so the filing is taken
    # back when the queue refuses — which, with both written in one transaction and nothing
    # in this service deleting a `reviews` row, only a hand at the database can cause.
    conn.execute("SAVEPOINT hand_on")
    if not records.file_review(conn, records._ReviewKey(
            installation_id=now.installation_id, repo=now.repo, pr=now.pr,
            head_sha=now.head_sha)):
        conn.execute("RELEASE SAVEPOINT hand_on")
        print(f"diffox: {now.repo}#{now.pr} head {now.head_sha[:12]} is filed by a delivery "
              "of its own; its ending is that delivery's to record", file=sys.stderr)
        return None
    if not records.queue_follow_up(conn, now, event=delivery.event, action=delivery.action,
                                   body=delivery.body, kind=KIND_FOLLOW_HEAD,
                                   state=STATE_PENDING):
        conn.execute("ROLLBACK TO SAVEPOINT hand_on")
        raise WorkerError(
            f"{follow_up_id(now)} already exists while its head had no reviews row; the "
            "filing is taken back rather than leave a head nothing would review"
        )
    conn.execute("RELEASE SAVEPOINT hand_on")
    print(f"diffox: {now.repo}#{now.pr} head {now.head_sha[:12]} had no review of its own; "
          f"handed on as {follow_up_id(now)}", file=sys.stderr)
    return None


def _say_why(notice, target: ReviewTarget, *, token, kind: str, lang: "str | None",
             settings, mention: "str | None" = None, strict: bool = False,
             settings_url: "str | None" = None, **slots) -> Optional[int]:
    """The refusal, said in the thread beside its status row. `notice` of `None` is a
    caller that has no thread to write to (the checks alone), and says nothing.

    GITHUB'S REFUSAL IS ABSORBED HERE AND NOT IN `post_notice`, so that a caller can
    choose. Every caller but `_say_capped` runs after the delivery is settled, where a
    second failure must not replace the row that says why — those get the journal line
    and `None`. `_say_capped` IS the delivery, and a notice that never reached GitHub is
    that job failing, so it passes `strict=True` and hears the exception — and a strict
    caller with no thread at all is told so too, not handed the `None` that reads as done.

    Returns the comment id: the one posted, or the one already carrying the marker. `None`
    is the one case that neither posted nor found — a thread too long to scan
    (`post_notice`) — and a strict caller counts it as not said.

    `settings_url` is where the refusal is lifted when that is not the Settings tab's first view (a
    repository's own Manual mode); `None` is that first view, `limits_url_for`.
    """
    if notice is None:
        if strict:
            raise WorkerError(f"{target.repo}#{target.pr}: no thread to say {kind} in")
        return None
    from diffox.comment.summary import notice_body  # noqa: PLC0415

    body = notice_body(kind, lang=lang, mention=mention,
                       settings_url=(limits_url_for(settings.public_url, target.installation_id)
                                     if settings_url is None else settings_url), **slots)
    try:
        return notice(target, token=token, kind=kind, body=body)
    except (GitHubError, OSError) as exc:
        if strict:
            raise
        print(f"diffox: no {kind} notice on {target.repo}#{target.pr} — {exc}",
              file=sys.stderr)
        return None


def _label_no_key(target: ReviewTarget, *, token, status, lang: "str | None" = None,
                  target_url: "str | None" = None) -> bool:
    """The commit's row for a review held for the account's own Anthropic key (`d.no_key`):
    STATE `success`, as every refusal's row — the bot never gates a merge, and a failing row a
    required check could turn into one is exactly that — with the key card as its Details (`key_url_for`). Answers whether
    the row landed: a refusal is journalled and swallowed, because the worker's caller has already decided the ending, and
    the door's job (`_say_no_key`) counts the half it lost."""
    try:
        status(target, token=token, state="success", description=t("d.no_key", lang), target_url=target_url)
    except (GitHubError, OSError) as exc:
        print(f"diffox: no status row for {target.repo}#{target.pr} — {exc}", file=sys.stderr)
        return False
    return True


def _say_no_key(conn: Any, target: ReviewTarget, *, token: str, settings, mention: "str | None", status,
                notice) -> None:
    """The front door's hold for the account's own key, said on the pull request by a worker (`states.KIND_NO_KEY_NOTICE`,
    step 6 of the own-key program): the status row (`d.no_key`, state `success`) and the note (`notice_body("no_key")`),
    in the installation's language, both linking the key card. `_say_capped`'s shape and for its reasons: the door has ten
    seconds and no token, the row's id makes it one job per pull request (`records.queue_no_key_notice`), the note's marker
    one comment, and a half that does not reach GitHub is this job failing, raised with the half that landed.

    THE GATE IS ASKED AGAIN, FIRST: the account may have stored a key between the door's hold and this job, and then the key's
    save has released the pull request (`records.release_onto_own_key`) — telling it to add a key would be false, so nothing is
    posted and the journal says so. No clone, no model, no `reviews` row."""
    if records.held_back(conn, target.installation_id) != records.HELD_NO_KEY:
        print(f"diffox: {target.repo}#{target.pr} is no longer held for installation {target.installation_id}'s own key; "
              "nothing to say", file=sys.stderr)
        return None
    chosen_lang = records.installation_lang(conn, target.installation_id)
    lang = for_tenant(chosen_lang or settings.default_lang)
    key_url = key_url_for(settings.public_url, target.installation_id)
    landed: list = []
    lost: list = []
    if target.head_sha is None:
        print(f"diffox: no key row for {target.repo}#{target.pr} — the delivery names no commit; the note is the whole "
              f"of it", file=sys.stderr)
    else:
        (landed if _label_no_key(target, token=token, status=status, lang=lang, target_url=key_url)
         else lost).append("status")
    why = ""
    try:
        said = _say_why(notice, target, token=token, kind="no_key", lang=lang, settings=settings, mention=mention,
                        strict=True, settings_url=key_url)
    except WorkerError as exc:
        print(f"diffox: no no_key notice on {target.repo}#{target.pr} — {exc}", file=sys.stderr)
        said, why = None, " (no thread)"
    except (GitHubError, OSError) as exc:
        print(f"diffox: no no_key notice on {target.repo}#{target.pr} — {exc}", file=sys.stderr)
        said = None
    (landed if said is not None else lost).append(f"notice{why}")
    if lost:
        reached = f"; reached GitHub: {', '.join(landed)}" if landed else ""
        raise WorkerError(f"{target.repo}#{target.pr} was not told its review waits for the account's own Anthropic key "
                          f"— lost: {', '.join(lost)}{reached}")
    print(f"diffox: {target.repo}#{target.pr} told its review waits for installation {target.installation_id}'s own "
          f"Anthropic key", file=sys.stderr)
    return None


def _say_capped(conn: Any, target: ReviewTarget, *, token: str, settings,
                mention: "str | None", status, notice) -> None:
    """The front door's refusal, said on the pull request by a worker: the status row
    (`d.capped`) and the notice comment (`notice_body("capped_day")`), in the
    installation's language, with the cap IN FORCE WHEN THE JOB RUNS.

    WHY A WORKER AND NOT THE FRONT DOOR: the door has ten seconds and no token. WHY ONE
    JOB PER DAY: the row's id (`records.queue_capped_notice`). WHY THE CAP IS RESOLVED
    HERE AGAIN, AND NOT COPIED FROM THE REFUSAL: `caps_for` is the one derivation both
    gates read, and a number copied into the queued body would be the second. The two
    differ only when the cap was edited between the refusal and this job, and then the
    current one is the number the customer can act on — the notice links the page that
    edits it.

    🔴 A HALF THAT DOES NOT REACH GITHUB IS THIS JOB FAILING, and it is raised, not
    printed. The other `_label_*` run after a review whose row already says why, and
    swallow so a second failure cannot replace that row; this job IS the row, its whole
    purpose is these two posts, and the day's dedupe (`queue_capped_notice`) means a
    swallowed refusal would settle `done` and leave the thread silent until tomorrow with
    nothing on disk saying so. The `WorkerError` names which half landed. Writes no
    `reviews` row: a notice is not work accepted.

    A HALF THAT WAS NEVER OWED IS NOT A HALF THAT WENT MISSING, and the status is the one
    that can be unowed: it is posted against a COMMIT, and a target with no head names
    none. The caller resolves one; the branch below is what keeps an unresolved target
    from spending five attempts on a URL that cannot exist.

    THE NOTICE IS THE ONE A REVIEW'S OWN CAP SAYS, and says it as that one does: nothing about money (cleanup 8d).
    """
    chosen_lang = records.installation_lang(conn, target.installation_id)
    lang = for_tenant(chosen_lang or settings.default_lang)
    caps = records.caps_for(conn, target.installation_id,
                            deployment_daily=settings.daily_review_cap)
    # THE EXCEPTION'S TEXT GOES TO THE JOURNAL AND NOT INTO THE `WorkerError`: that
    # message becomes `last_error`, which `worker.WorkerError` defines as vetted text, and
    # an `OSError` can carry a path. The row names the half; the journal has the why.
    landed: list = []
    lost: list = []
    # 🔴 A STATUS NEEDS A COMMIT, AND A URL WITH `None` IN IT IS NOT AN ATTEMPT. The
    # caller resolves the head (`review_delivery`), so this is the belt behind that: a
    # target that still names no commit gets no POST rather than one GitHub was always
    # going to refuse — and it is NOT COUNTED LOST, because a half nobody could owe is not
    # a half that went missing. Counting it lost is what sent this job round five times
    # and settled it `failed` while the notice was on the pull request.
    if target.head_sha is None:
        print(f"diffox: no capped row for {target.repo}#{target.pr} — the delivery names "
              f"no commit; the notice is the whole refusal", file=sys.stderr)
    else:
        try:
            status(target, token=token, state="success",
                   description=t("d.capped", lang, n=caps.daily),
                   target_url=limits_url_for(settings.public_url, target.installation_id))
            landed.append("status")
        except (GitHubError, OSError) as exc:
            print(f"diffox: no capped row for {target.repo}#{target.pr} — {exc}", file=sys.stderr)
            lost.append("status")
    why = ""
    try:
        said = _say_why(notice, target, token=token, kind="capped_day", lang=lang,
                        settings=settings, mention=mention, strict=True, cap=caps.daily)
    # A CALLER WITH NO THREAD AT ALL — strict `_say_why` raises `WorkerError` for it —
    # loses this half exactly as a refusal does, and goes through the same accounting so
    # the error that leaves here still names the half that landed. But it is a wiring
    # fault and not GitHub's weather, so the row keeps the difference as a constant
    # token rather than collapsing both into one `None`.
    except WorkerError as exc:
        print(f"diffox: no capped_day notice on {target.repo}#{target.pr} — {exc}",
              file=sys.stderr)
        said, why = None, " (no thread)"
    except (GitHubError, OSError) as exc:
        print(f"diffox: no capped_day notice on {target.repo}#{target.pr} — {exc}",
              file=sys.stderr)
        said = None
    # `None` HERE IS "NEITHER POSTED NOR FOUND", from two sources: `post_notice` over a
    # thread it could not scan to the end (it returns the id it found when the marker is
    # already there), and the two `except` arms above — a refusal keeps the plain `notice`
    # token and a missing thread carries `(no thread)`. Not said is not said, whatever
    # the reason, so both go to `lost`.
    (landed if said is not None else lost).append(f"notice{why}")
    if lost:
        reached = f"; reached GitHub: {', '.join(landed)}" if landed else ""
        raise WorkerError(
            f"{target.repo}#{target.pr} was not told about the daily cap of "
            f"{caps.daily} — lost: {', '.join(lost)}{reached}"
        )
    print(f"diffox: {target.repo}#{target.pr} told about the daily cap of {caps.daily}",
          file=sys.stderr)
    return None


def _left_base(body: bytes) -> "str | None":
    """The base branch a retarget LEFT — `changes.base.ref.from` in its stored body — or `None` when the
    body does not say. Read with `in` (`verify._field`): an absent name is not a name."""
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    left = _field(payload, "changes", "base", "ref", "from")
    return left if isinstance(left, str) and left else None


def _base_changed_line(conn: Any, target: ReviewTarget, *, seen: dict, lang: str) -> str:
    """What a head's row says when its pull request has left the base its review was made against: `d.base_changed`,
    or `d.base_changed_short` — the same words without the third clause, "reviewed again on the next push" — where
    that clause is KNOWN NOW not to be so (the clause is posted only where the next push will be
    reviewed automatically):
      - the pull request is a draft, and a push to a draft is not reviewed (`pulls.is_draft`, the router's own
        reading), read from the answer the caller already holds (`seen["draft"]`) — an answer that did not name the
        flag is not a draft, the router's direction;
      - a dependency bot opened it, and its pushes are not reviewed on their own (`webhook.is_a_dependency_bot`, the
        router's own predicate), over the `user.login` of that same answer (`seen["opened_by"]`) — an answer that
        did not name one is nobody's, the router's direction again;
      - automatic review stops at this pull request (`_past_the_ceiling`): Manual mode, a ceiling of zero, or a pull
        request past its automatic pause — asked of the settings and the count the push path itself reads, now.
    ONE FUNCTION FOR BOTH WRITERS OF THE ROW, the retarget's job (`_base_changed`) and the review that publishes after
    its pull request left its base (`_review_in`), so the two cannot choose differently for one pull request.

    🔴 WHAT CANNOT BE KNOWN NOW KEEPS THE FULL SENTENCE: a key removed before the next push, a day's cap spent
    by then, a push from a stranger's fork (`webhook.route_of`'s outsider). Each is decided by the push when it arrives
    and not before, so here the clause is posted as it was approved.
    """
    if ("draft" in seen and seen["draft"]) or ("opened_by" in seen and is_a_dependency_bot(seen["opened_by"])):
        waits = True
    else:
        from diffox.service.preferences import resolve as resolve_preferences  # noqa: PLC0415 - as `_review_in` does
        per_pr = resolve_preferences(conn, target.installation_id, target.repo,
                                     repository_id=target.repository_id).per_pr_cap
        waits = _past_the_ceiling(records.reviewed_heads(conn, installation_id=target.installation_id,
                                                         repo=target.repo, pr=target.pr), per_pr)
    return t("d.base_changed_short" if waits else "d.base_changed", lang)


def _base_changed(conn: Any, delivery: Delivery, target: ReviewTarget, *, token: str, settings,
                  status: Callable[..., None]) -> None:
    """A retarget, said on the head it leaves standing — and nothing else: no review runs, nothing is
    charged, no comment is posted, and every row it writes stays `success` (`states.KIND_BASE_CHANGED`).
    The next push is reviewed as any push is, and its row replaces this.

    THE PULL REQUEST AS IT STANDS NOW, NOT AS THE EVENT DESCRIBED IT: one read gives its head and its base
    (`pulls.resolved`, both blanked so that it asks), and in `seen` whether it is a draft and the `user.login`
    of the account that opened it — the two things besides the settings that `_base_changed_line` asks before
    it promises the next push a review. A head pushed since is that push's to review, and a base changed again
    since is the one this job answers for — so a retarget handled late, behind the next one or on a retry,
    cannot undo what the later one said.

    THREE QUESTIONS, CHEAPEST FIRST, AND EVERY "NO" IS A JOURNAL LINE AND A FINISHED JOB:
      1. is any review of this pull request published — our own rows, so the retarget of a pull request
         nobody reviewed asks GitHub nothing;
      2. which reviews of the head GitHub names now are published (`records.published_heads`): its OWN,
         whose status is the `diffox` row, and the one a command bought, whose row is its own
         (`comment.status_context`) — a review still to come is its own to mark, against
         the base it reads beside its freshness check (`_review_in`), so neither waits for the other;
      3. for EACH of them, was it made against the base GitHub names now — its own recorded `base_ref`, or
         for a row completed before that column, the base this retarget left (`changes.base.ref.from`). Never
         by the other review's base: the two were bought apart, and may have been made against two branches.
    Not made against it: the approved sentence (`_base_changed_line` chooses whether it promises the next
    push a review), in the installation's language and linked to that review. Made against it — the base
    came back: that review's own row, verbatim (`records.record_status`), and nothing where none was kept.
    Neither is derived here a second time.

    A STATUS THAT DOES NOT REACH GITHUB IS THIS JOB FAILING, raised for `_say_capped`'s reason: the
    status is the whole job, so it is retried like work — after the other row has been tried, so one
    refusal does not leave the other review's row unsaid; posting a row again on the retry changes nothing.
    The read before them is not caught, for `_hand_on`'s.
    """
    if not records.reviewed_heads(conn, installation_id=target.installation_id, repo=target.repo,
                                  pr=target.pr, published_only=True):
        print(f"diffox: {target.repo}#{target.pr}'s base changed and no review of it is published; "
              "nothing to say", file=sys.stderr)
        return None
    seen: dict = {}
    now = resolved(dataclasses.replace(target, head_sha=None, base_ref=None), token=token, seen=seen)
    at = f"{now.repo}#{now.pr} @ {now.head_sha[:12]}"
    heads = records.published_heads(conn, records._ReviewKey(
        installation_id=now.installation_id, repo=now.repo, pr=now.pr, head_sha=now.head_sha))
    if not heads:
        print(f"diffox: {at}: the base changed and this head carries no published review of its own; "
              "nothing to say", file=sys.stderr)
        return None
    made = [(head, head.base_ref if head.base_ref is not None else _left_base(delivery.body)) for head in heads]
    # ASKED ONCE, AND ONLY WHERE A ROW WILL SAY IT: the sentence is about the pull request's next push, which is one
    # push whichever review's row carries it.
    line = (_base_changed_line(conn, now, seen=seen, lang=for_tenant(
                records.installation_lang(conn, target.installation_id) or settings.default_lang))
            if any(against != now.base_ref for _, against in made) else None)
    missed: list = []
    for head, against in made:
        context = status_context(head.upgrade)
        if against != now.base_ref:
            description = line
            said = (f"its review was made against {against or 'a base nothing names'} and the base is "
                    f"{now.base_ref}; the status says so")
        elif head.status_description is not None:
            description = head.status_description
            said = f"the base is {now.base_ref} again, the one its review was made against; its own status is back"
        else:
            print(f"diffox: {at}, {context}: the base is {now.base_ref}, the one its review was made against, and no "
                  "status of its own is kept to put back; left as it stands", file=sys.stderr)
            continue
        try:
            _bound_to(status, head.upgrade)(now, token=token, state="success", description=description,
                                            target_url=head.status_url)
        except (GitHubError, OSError) as exc:
            print(f"diffox: no base-change status on {at}, {context} — {exc}", file=sys.stderr)
            missed.append(context)
            continue
        print(f"diffox: {at}, {context}: {said}", file=sys.stderr)
    if missed:
        raise WorkerError(f"{now.repo}#{now.pr}: the status its base change owes on {', '.join(missed)} did not "
                          "reach GitHub")
    return None


def _label_capped(target: ReviewTarget, *, token, status, cap: int,
                  key: str = "d.capped", lang: "str | None" = None,
                  target_url: "str | None" = None) -> None:
    """The spend for this window is gone. Says so on the surface rather than going quiet.

    A customer who cannot tell "capped" from "broken" is the distinction this service
    refuses to collapse anywhere else, and a silent non-review is exactly that.

    `key` NAMES THE WINDOW, and the default keeps every existing caller's sentence
    byte-identical. It is a key rather than an interpolated noun because the two
    sentences carry different instructions — a spent day says come back tomorrow, a
    spent week says do not bother until Monday — and a customer acting on the wrong one
    is the failure this label exists to prevent.
    """
    try:
        status(target, token=token, state="success",
               description=t(key, lang, n=cap), target_url=target_url)
    except (GitHubError, OSError) as exc:
        print(f"diffox: no capped row for {target.repo}#{target.pr} — {exc}",
              file=sys.stderr)


def _label_failed(target: ReviewTarget, *, token, status,
                  lang: "str | None" = None) -> None:
    """The review died. Ends the check rather than leaving it turning.

    🔴 THE SYMPTOM THIS FILE ALREADY NAMED AND DID NOT FIX. `worker.run_once`'s own
    comment describes a run where "nothing published, the commit status stuck at
    'reviewing…'" — it then made the JOURNAL say why, which is the operator's half. The
    customer's half stayed missing: the worker settles the delivery and holds no token, so
    nothing has ever told GitHub the check is over. Measured 2026-09-01, one pull request's check
    sat on "inceleniyor" for over an hour after a 401 killed its review.

    🔴 `state="success"`, AND `"error"` WAS A `ValueError` THAT NEVER REACHED ANYBODY.
    `comment._STATES` is `("pending", "success")` and `post_status` raises for anything
    else — deliberately, because `CLAUDE.md` forbids this bot gating a merge and a word
    implying it may not appear on a surface that could be made required. So the first
    version of this label raised `ValueError`, which `except (GitHubError, OSError)` does
    not catch, from INSIDE the `except Exception` block in `review` — replacing the
    review's real cause with a misleading one AND leaving the check spinning, which is
    the whole thing this function exists to stop. It did nothing and made the record
    worse.

    WHAT SEPARATES THIS FROM A CAPPED REVIEW IS THE SENTENCE, not the colour. That is the
    same answer `_label_capped` and `_label_paused` already give, and the constraint that
    forces it is a rule this project holds above its own preference for a red mark.

    THE MESSAGE CARRIES NO CAUSE. `worker._describe` stores the exception's class name
    alone because an unvetted message may hold a DSN with a password; a label GitHub
    renders publicly is a weaker place still. The journal has the traceback.

    BEST EFFORT, AND THE ORDER MATTERS. If the review died BECAUSE GitHub refused us —
    which is exactly what happened the day this was written — then this call fails too.
    It must not replace the original exception with its own, so it swallows and prints.
    """
    try:
        status(target, token=token, state="success", description=t("d.failed", lang))
    except (GitHubError, OSError, ValueError) as exc:
        print(f"diffox: no failure label for {target.repo}#{target.pr} — {exc}",
              file=sys.stderr)


def _shut_off(conn, target: ReviewTarget) -> Optional[str]:
    """The installation's status when its row says something other than `ALLOWED_STATUS` — the account we shut off — or
    `None`, an unknown installation included (`_refuse_if_capped` says why). ONE READ FOR THE TWO PLACES THAT WRITE NOTHING
    TO A SHUT-OFF ACCOUNT: the gate, and a release round that would have written its page before it (`_release_seen`)."""
    standing = conn.execute("SELECT status FROM installations WHERE installation_id = %s",
                            (target.installation_id,)).fetchone()
    return standing[0] if standing is not None and standing[0] != ALLOWED_STATUS else None


def _keyed(conn: Any, installation_id: int, own_key_for: "Callable[[Any, int], str | None] | None") -> bool:
    """WHETHER AN ACCOUNT'S WORK RUNS ON ITS OWN KEY, ASKED BEFORE THE KEY IS RESOLVED: it stores one
    (`records.holds_own_key`, the seal the work opens) and this worker reads own keys at all (`own_key_for`). The key's
    gate before the clone asks it (`_refuse_if_capped`'s `own_key`). (The sentences said before the key was resolved — the
    pause, the cap, the release page, a head that moved — asked it too, to leave out "nothing is charged", until nothing
    was charged: cleanup 8d of the own-key program.) The seal is not opened here."""
    return own_key_for is not None and records.holds_own_key(conn, installation_id)


def _refuse_if_capped(conn, target: ReviewTarget, *, review_id: str, token, status,
                      settings, lang: "str | None", reserve: bool = False,
                      notice=None, mention: "str | None" = None,
                      delivery_id: str, banner: "Callable[..., None] | None" = None,
                      own_key: bool = False) -> bool:
    """The day's ceiling, asked once and answered the same way wherever it is asked.

    🔴 TWO PLACES, ONE DERIVATION. The ceiling belongs where the model spend leaves — the
    comment at that call site argues it, and it is right — and it ALSO belongs before the
    clone, because a clone is money the cap did not bound: bandwidth, disk on the box that
    also holds PostgreSQL, and the single worker's whole attention.

    Writing the comparison twice by hand is the shape `CLAUDE.md` names: where the same
    derivation appears in several places, the duplication is the defect. So the refusal —
    the count, the commit status, the settlement and the journal line — is one function
    called twice.

    NOT A FAILURE, the same argument as the auto-pause: the delivery is done, the row says
    which ending this was, and the surface says why.

    🔴 BOTH REFUSALS HERE HAVE A PAID ENDING, AND THE ARGUMENT THAT SAID NEITHER NEEDED ONE
    WAS AN ORDER ARGUMENT WITH A HOLE IN IT. It read: `_review_in`'s re-payment guard sits
    ABOVE both call sites and refunds first, so anything reaching here is a delivery whose
    payment may belong to a DIFFERENT delivery on the same head — which was true only from
    attempt 3, because that guard is what the threshold gates. On ATTEMPT 2 a delivery
    charged on attempt 1 arrived here holding its own charge and left `done` with the money
    gone. `delivery_id` is what tells the two apart, so the question can be asked; the
    controls are the second-delivery and unattributable-payment tests in
    `test_a_paid_review_refused_by_a_gate_is_refunded.py`.

    THE KEY ARM AND THE WINDOW ARM ASK THE SAME QUESTION, and neither is a special case of
    the other and neither may drift: a gate and the value it selects must search the same
    set, and two arms of one function answering "was this paid for" differently is that rule
    broken inside a single body.

    🔴 `delivery_id` HAS NO DEFAULT, AND THAT IS THE POINT RATHER THAN A STYLE. It carried
    `= None` for one round, which meant a caller who forgot it got the OLD money-losing
    ending back with no exception and no journal line — a gate silently disarmed by an
    omission, which is the shape this file names everywhere else. Keyword-only and
    required, so the refusal is unreachable without the delivery it is refusing.

    `banner` IS `_give_up`'S, AND THE REFUSALS THAT SAY SOMETHING IN THE THREAD USE IT TOO (one-review-block B7):
    a round stopped for the account's key takes the reviewing banner down and posts the key's notice, and so does one
    stopped by a cap with the cap's. The paid arms hand it to `_give_up_paid`, whose banner says the review gave up. Not the
    standing: a blocked account is written nothing at all. `None` outside the switch.

    `own_key` IS WHETHER THIS REVIEW RUNS ON ITS ACCOUNT'S OWN KEY (2026-11-25) — the standing and the caps still gate it.
    The caller asks it of the seal the key is resolved from, before the key is resolved (`records.holds_own_key`), and of
    the resolved key after. `False`, the default, is a review held for the key: a caller that does not say is never let
    through on the operator's key. (The cap's notice read it too, to leave out "nothing is charged", until nothing was
    charged: cleanup 8d of the own-key program.)

    🔴 THE KEY ARM (step 6 of the own-key program) is the one gate's answer (`records.held_back`), so a review, a console
    question, a scan and an admission cannot disagree about why work is held: an account that stores no key is refused here
    whatever its balance. THE BACKSTOP AND NOT THE DOOR: the front door holds such a pull request itself (`webhook._decide`,
    `states.STATE_NO_KEY`), so this arm meets a key removed between the door and the run. It settles the review `no_key`, HOLDS THE DELIVERY as the door holds its own (`records.hold_for_key`, so a key's save releases it), writes
    `d.no_key` in state `success` with the key card as its Details, and posts the note once per pull request
    (`notice_body("no_key")`, the cards' marker) — no clone, no model, nothing charged.
    """
    # 🔴 THE STANDING FIRST, BECAUSE IT IS THE ONE ANSWER THAT IS NOT ABOUT A CEILING.
    # A delivery leaves the queue while the account is `allowed` and the operator can
    # block it a second later — an abusive burst, a customer who asked to stop, a payment
    # dispute — and the claim is already out of `queue._CLAIM`'s reach by then
    # (`records.set_status` stops what is still `pending`; a `claimed` row is this
    # worker's). Nothing else on this path asks: `held_back` and `caps_for` read the key
    # and the ceilings, `reserve_engine_run` counts `engine_runs`, and blocking is
    # OUR concept, so GitHub goes on minting the token. So the status is re-read HERE, on
    # the claim's own connection, at both call sites — before the clone and before the
    # engine run is reserved.
    #
    # `= ALLOWED_STATUS` AND NOT `<> 'blocked'`, for the reason the allowlist gives: a
    # value outside the three the service knows is not a new policy, it is a gate that
    # can no longer fire. The constant is `webhook`'s, so this gate and the door that
    # first admitted the delivery search the same set.
    #
    # AN UNKNOWN INSTALLATION IS NOT THIS GATE'S BUSINESS: the allowlist refuses a delivery
    # with no row, and two gates answering one question differently is how a delivery gets
    # refused for the wrong reason. So the refusal needs a row that SAYS something other than `allowed`.
    #
    # NO STATUS ROW AND NO NOTICE. Every other refusal here is a ceiling the customer can
    # act on and is told about; this one is us shutting the account off, and a worker that
    # answered it by writing to their pull request with their own token would be spending
    # on an account we just stopped spending on. The row says which ending this was, and
    # the journal line is the operator's — which leaves the placeholder `_label_pending`
    # wrote still saying "reviewing…" on the in-flight case, named here rather than
    # discovered later.
    standing = _shut_off(conn, target)
    if standing is not None:
        print(f"diffox: {target.repo}#{target.pr} not reviewed — installation "
              f"{target.installation_id} is {standing}, not {ALLOWED_STATUS}",
              file=sys.stderr)
        records.settle(conn, review_id, "not_allowed")
        return True
    # 🔴 THE KEY NEXT (`records.held_back`), before the caps, because an account that stores no key gets no review at any
    # cap, and is told so in its own words.
    if records.held_back(conn, target.installation_id, own_key=own_key) == records.HELD_NO_KEY:
        # 🔴 A RETRY HOLDING ITS OWN CHARGE takes the paid ending in place of this one, which gives the money back
        # (`records.delivery_already_paid` says whose payment it is, asked about THIS delivery).
        if records.delivery_already_paid(conn, review_id, delivery_id):
            _give_up_paid(conn, target, review_id=review_id, token=token, status=status,
                          lang=lang, why="the installation stores no Anthropic key of its own", banner=banner)
            return True
        key_url = key_url_for(settings.public_url, target.installation_id)
        _label_no_key(target, token=token, status=status, lang=lang, target_url=key_url)
        if banner is not None:
            banner(token)
        _say_why(notice, target, token=token, kind="no_key", lang=lang,
                 settings=settings, mention=mention, settings_url=key_url)
        # AND THE DELIVERY IS HELD, NOT ENDED: left `no_key` as the front door leaves the one it holds, so
        # storing the key reviews this pull request by itself, as the note just said (`records.hold_for_key`).
        held_now = records.hold_for_key(conn, delivery_id, target.installation_id)
        print(f"diffox: {target.repo}#{target.pr} not reviewed — installation {target.installation_id} stores no "
              f"Anthropic key of its own; delivery {delivery_id} "
              + ("held until it does" if held_now else "was not this worker's claim, so nothing holds it"),
              file=sys.stderr)
        records.settle(conn, review_id, "no_key")
        return True
    caps = records.caps_for(conn, target.installation_id,
                            deployment_daily=settings.daily_review_cap)
    if reserve:
        # 🔴 A SECOND CONNECTION, AND IT IS THE POINT RATHER THAN AN OPTIMISATION. Counting
        # and recording on `conn` is counting on the CLAIM's transaction, which stays open
        # for the whole review: every other worker reads a ceiling that is missing every
        # run currently in flight. `reserve_engine_run` carries the measurement.
        #
        # IMPORTED HERE AND NOT AT THE TOP because `db` imports `psycopg`, and this module
        # is imported by tests that run without the `service` extra — the same reason
        # `conftest.py` may not import it at module scope.
        from diffox.service.db import connect

        with connect(settings) as spend:
            reserved = records.reserve_engine_run(
                spend, review_id=review_id, installation_id=target.installation_id,
                caps=caps, delivery_id=delivery_id)
        today, this_week, refused = (reserved.today, reserved.this_week,
                                     reserved.refused_by)
    else:
        today, this_week = records.runs_in_window(conn, target.installation_id)
        refused = records.refusing_window(caps, today, this_week)
    if refused is None:
        return False
    window, cap, key = refused
    # 🔴 THE THIRD DOOR, AND IT WAS THE ONE LEFT OPEN WHEN THE OTHER TWO CLOSED. This arm
    # labelled, said why and settled `capped` with no money question in it at all — so a
    # delivery that had already spawned a paid run and then met the day's or the week's
    # ceiling on a retry ended `done` with its charge standing, by exactly the mechanism
    # the ceiling and key arms give back. It was never a narrower defect than those
    # two; it was a shorter list of doors, and a refund that knew whose money it was at two
    # gates out of three is the partial-selector-list class CLAUDE.md names.
    #
    # THE SAME QUESTION AND THE SAME FALLBACK, deliberately: no new mechanism, no second
    # derivation of "was this paid for", and a payment that cannot be attributed is not
    # given back here either. `records.delivery_already_paid` carries the argument for
    # both halves.
    #
    # NOTHING WAS RESERVED ON THIS PATH. `reserve_engine_run` records a run only when the
    # windows admit it, so a refusal here has taken no slot and the refund is giving back
    # an EARLIER attempt's charge rather than this one's.
    if records.delivery_already_paid(conn, review_id, delivery_id):
        # THE PAID ENDING REPLACES THE ORDINARY ONE, as it does at the other two gates:
        # the row is ended by the MONEY and not by the ceiling that noticed it, and a
        # "come back tomorrow" notice beside a refund describes an ending that is not this
        # one. The window and its number travel in the reason, so the journal still says
        # which ceiling fired and at what.
        _give_up_paid(conn, target, review_id=review_id, token=token, status=status,
                      lang=lang,
                      why=f"the {window}'s cap of {cap} engine runs is spent", banner=banner)
        return True
    _label_capped(target, token=token, status=status, cap=cap, key=key, lang=lang,
                  target_url=limits_url_for(settings.public_url, target.installation_id))
    if banner is not None:
        banner(token)
    _say_why(notice, target, token=token,
             kind="capped_week" if key == "d.capped_week" else "capped_day",
             lang=lang, settings=settings, mention=mention, cap=cap)
    # WHERE THE NUMBER CAME FROM, in the same line as the refusal. An operator reading
    # "the day's cap of 50 is spent" cannot tell whether this installation is ON 50 or
    # merely inherited it, and those are the two different fixes — change their plan, or
    # change the deployment. Both counters are printed for the same reason: the ceiling
    # that did NOT fire is what says how close the other one is.
    print(f"diffox: {target.repo}#{target.pr} not reviewed — the {window}'s cap of "
          f"{cap} engine runs is spent · daily={caps.daily}"
          f"{'(chosen)' if caps.daily_is_chosen else '(deployment)'} "
          f"weekly={caps.weekly} spent_today={today} spent_this_week={this_week}",
          file=sys.stderr)
    records.settle(conn, review_id, "capped")
    return True


def _first_line(text: "str | None") -> str:
    """The one line a subprocess wrote for a human, or a statement that it wrote none —
    never an empty string, which would journal as a reason that reads as no reason."""
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return "(no stderr)"


def _label_nothing(target: ReviewTarget, *, token, status,
                   lang: "str | None" = None) -> None:
    """Resolve the pending row when there is nothing to review.

    `success`, like `_label_paused` and `_label_failed`, because the reviewer bot must
    never gate a merge (`CLAUDE.md`) — and here there is not even a review to gate on.
    The placeholder comment is not touched: it is posted AFTER `prepare`, so at this
    ending none exists.
    """
    try:
        status(target, token=token, state="success", description=t("d.nothing", lang))
    except (GitHubError, OSError) as exc:
        print(f"diffox: no status row for {target.repo}#{target.pr} — {exc}",
              file=sys.stderr)


#: The longest description GitHub keeps on a commit status (`POST /repos/{owner}/{repo}/statuses/{sha}` answers 422 past it).
_STATUS_MOST = 140


def _label_paused(target: ReviewTarget, *, token, status, reviewed: int,
                  lang: "str | None" = None, mention: "str | None" = None,
                  automatic_off: bool = False, skipped_branch: "str | None" = None,
                  target_url: "str | None" = None) -> None:
    """Resolve the pending row when the automatic reviews stop for this pull request.

    `automatic_off` is the ceiling of zero: the row must not say "paused after 0
    commits", because nothing was counted and nothing was declined for having been
    reviewed enough — the installation asked for no automatic review at all. Same exit,
    different sentence.

    🔴 THE HANDLE IS PASSED IN, NEVER SPELLED. This label is the ONLY way out of an
    auto-paused pull request, and for a day after the App was renamed it told readers to
    type `@vipuna` while `webhook._mentions_us` matched the handle derived from
    `GET /app`. Two spellings of one fact with nothing comparing them.

    `None` PRINTS NO HANDLE AT ALL rather than a guess: `derived_identity` answers `None`
    when the App cannot be read, and a wrong handle is worse than none.
    """
    if automatic_off:
        key = "d.auto_off" if mention else "d.auto_off_anon"
    elif skipped_branch is not None:
        key = "d.branch_skip" if mention else "d.branch_skip_anon"
    else:
        key = "d.paused" if mention else "d.paused_anon"
    description = t(key, lang, n=reviewed, mention=mention, branch=skipped_branch or "")
    # A BRANCH NAME CAN OUTGROW THE ROW: GitHub refuses a description past `_STATUS_MOST` characters, and a refused row is no
    # row at all, so the name is shortened (`…`) until the sentence fits — the rest of the sentence is what a reader acts on.
    if skipped_branch is not None and len(description) > _STATUS_MOST:
        keep = max(1, len(skipped_branch) - (len(description) - _STATUS_MOST) - 1)
        description = t(key, lang, n=reviewed, mention=mention, branch=skipped_branch[:keep] + "…")
    try:
        status(target, token=token, state="success",
               description=description, target_url=target_url)
    except (GitHubError, OSError) as exc:
        print(f"diffox: no status row for {target.repo}#{target.pr} — {exc}",
              file=sys.stderr)


def _label(target: ReviewTarget, *, token, diagnostics, report: "dict | None", posted,
           status, lang: "str | None" = None,
           block: bool = False,
           base_changed: "str | None" = None) -> "tuple[str, str | None]":
    """Our row in the checks list, written AFTER the comment and never instead of it.

    🔴 A FAILURE HERE MUST NOT COST THE REVIEW, and the order is what guarantees it. By
    the time this runs the engine has been paid for, the row is complete and the comment
    — the thing the customer asked for — is already posted. Raising would send the
    delivery back to `pending` and buy all three again for a one-line label, so the reason
    goes to the journal instead. The status is a convenience; the comment is the product.

    `block` SAYS WHAT `posted` IS: the number of the pull request's review block (`#pullrequestreview-…`), and
    not the id of an issue comment (`#issuecomment-…`) — the two are different tables and a link built for
    the wrong one points at nothing. It is the caller's to say because only the caller knows which it holds.

    The row moved here from `review-pr.yml` on 2026-08-27, when that workflow stopped
    reviewing every push. It wrote the row and the review together, so turning off the
    duplicate review took the row with it: the row belongs to whatever performs the
    review, not to the path that happened to write it first.

    `report` MAY BE `None`, DECLARED AND NOT ACCIDENTAL. `_read_usage` answers `None` for
    an artifact it could not read and `{}` for one that said nothing, and a caller must be
    able to hand this the difference rather than an `or {}` that spells them alike.
    `review_description` hands it on to `nothing_to_say` and to `summary.settings_held` —
    the one count of what the installation's settings held, which the 👍 reads through
    `nothing_to_say` and the comment's heading reads as the same two parts. They read the
    report with `in` and a type check: `None` — like anything that is not a dict — is a
    count nobody took, so the annotation is what says that on purpose instead of by luck.

    IT RETURNS WHAT IT POSTED — the description and the link, whether or not the post landed — and
    `_keep_label` keeps those two values on the review's row, so a pull request retargeted away and
    back gets this row back (`_base_changed`) and never a second derivation of it.

    `base_changed` IS A REVIEW WHOSE PULL REQUEST LEFT THE BASE IT WAS MADE AGAINST BEFORE IT
    PUBLISHED (`_review_in` reads it beside the freshness check): the sentence the row says so in,
    chosen where `_base_changed` chooses its own (`_base_changed_line`), still `success` and still
    linked to the review, and what this returns is still the review's own description — the row a
    base changed back puts back. Only the posted words differ; the derivation is the same one.
    """
    description = review_description(diagnostics, report, lang=lang)
    target_url = _posted_url(target, posted, block=block)
    try:
        status(target, token=token, state="success",
               description=base_changed if base_changed is not None else description,
               target_url=target_url)
    except (GitHubError, OSError) as exc:
        print(f"diffox: no status row for {target.repo}#{target.pr} — {exc}",
              file=sys.stderr)
    return description, target_url


def _posted_url(target: ReviewTarget, posted, *, block: bool = False) -> "str | None":
    """Where a status row sends its reader: the summary `posted` names on the pull request — a review block's number
    (`#pullrequestreview-…`) when `block`, an issue comment's id otherwise (`#issuecomment-…`), two tables whose ids a link
    built for the other points at nothing — or `None` when nothing was posted."""
    return (f"https://github.com/{target.repo}/pull/{target.pr}"
            f"#{'pullrequestreview' if block else 'issuecomment'}-{posted}"
            if type(posted) is int else None)


def _keep_label(conn: Any, review_id: str, target: ReviewTarget,
                label: "tuple[str, str | None]") -> None:
    """Keep the status `_label` posted on `review_id`'s row (`records.record_status`), for
    `_base_changed` to put back when a pull request's base comes back to the one this review was
    made against.

    UNDER A SAVEPOINT OF ITS OWN, AND NEVER A RAISE, for `_label`'s own rule: this runs on the
    claim's transaction after the money is spent, and a write that aborted it would take the
    published mark and the bill down with it. Kept whether or not the post landed — it is this
    review's row either way.
    """
    description, target_url = label
    try:
        with conn.transaction():
            records.record_status(conn, review_id, description=description, target_url=target_url)
    except Exception as exc:  # noqa: BLE001 - a kept copy of the row may not cost the review
        print(f"diffox: the status row of {target.repo}#{target.pr} is not kept on review {review_id} "
              f"({type(exc).__name__}: {exc}); a base changed back cannot put it back",
              file=sys.stderr)


def _journal_reader_death(stage: str):
    """One journal line for a reader stage that died with nobody left to read it.

    Runs ON THE STAGE'S OWN THREAD, which is what makes it independent of whether anybody
    settles the handle: on the exception path `_review_in` has already left through
    `finally`, and the failure would otherwise be stored in an object with no reader —
    the absorbed error `CLAUDE.md` says must reach the caller.

    ONE FUNCTION FOR BOTH STAGES. The translator's and the titler's versions of this were
    byte-identical apart from the noun, which is the duplication `CLAUDE.md` names as the
    defect rather than the symptom.
    """
    def _say(exc: BaseException) -> None:
        print(f"diffox: the {stage} died and the comment goes without it — "
              f"{type(exc).__name__}: {exc}", file=sys.stderr)

    return _say


#: WHEN A LATE WRITE TRIES AGAIN, in seconds, the first immediately. A mention's review
#: row is filed inside the worker's claim and commits when the delivery does, so a call
#: that ends before that meets `llm_calls`' foreign key and the row is not visible yet.
#: The claim commits seconds after the post; the schedule reaches about three and a half
#: minutes so a slow `addressed` round is inside it. POLICY, not a measurement: a write
#: that outlives it says so in the journal, with the row's own seconds.
_LATE_WRITE_WAITS = (0.0, 5.0, 20.0, 60.0, 120.0)


def _late_row(row: dict) -> dict:
    """A row that landed after its stage was taken, in the ledger's own vocabulary.

    A LATE `ok` IS `discarded`: billed, and nothing it produced reached a reader — the
    outcome `llm/openrouter._call_and_read` already writes for a call that answered with
    nothing, because while such a row reads `ok` it is indistinguishable from work. Any
    other outcome stands as the client recorded it: a call that failed late was not
    billed, and is `failed` whether or not anyone was still waiting.
    """
    late = dict(row)
    if late.get("outcome") == "ok":
        late["outcome"] = "discarded"
        late["reason"] = ("abandoned at the stage deadline: the call ran on, was billed, "
                          "and its answer reached nobody")
    return late


def _connect_for_late(settings):
    """A connection of the late writer's own — never the claim's, which is not safe for
    concurrent use and may have moved on to another delivery (`CallLog`)."""
    from diffox.service.db import connect  # noqa: PLC0415 - as the other late readers do

    return connect(settings)


def _late_calls(connect, review_id: str, *, delivery_id: "str | None",
                delivery_attempt: "int | None", _sleep=None) -> "Callable[[dict], None]":
    """The writer a review's `CallLog` hands to a `LateLedger`: one row, and a connection of
    its own for each attempt at it.

    IT RUNS ON AN ABANDONED THREAD AND RAISES NOTHING — nobody is left to catch it, so the
    whole body is guarded, the wait included. What a write that cannot land leaves is a
    journal line carrying the row's own seconds and price, because those are the
    measurement this exists to keep.

    "NOT NOW" IS RETRIED, "NEVER" IS NOT. A review row that is not committed yet
    (`ForeignKeyViolation`) and a connection that dropped (`OperationalError`) are both
    weather, and losing the row to the first of either is the single-attempt loss the
    schedule exists for. Anything else is a bug, journalled at once —
    three and a half minutes of retrying a `TypeError` would dress it as weather.
    """
    if _sleep is None:
        import time  # noqa: PLC0415

        _sleep = time.sleep

    def attempt(late: dict, said: str) -> None:
        import psycopg  # noqa: PLC0415 - the service extra; this only runs on the worker

        weather = (psycopg.errors.ForeignKeyViolation, psycopg.OperationalError)
        last = None
        for wait in _LATE_WRITE_WAITS:
            _sleep(wait)
            try:
                with connect() as conn:
                    records.record_calls(conn, review_id, [late], delivery_id=delivery_id,
                                         delivery_attempt=delivery_attempt)
                return
            except weather as exc:
                last = exc                   # not committed yet, or the line dropped
        print(f"diffox: a late call for {review_id} was not kept after "
              f"{sum(_LATE_WRITE_WAITS):.0f} s of retrying "
              f"({type(last).__name__}: {last}); {said}", file=sys.stderr)

    def write(row: dict) -> None:
        said = "the row could not be read"
        try:
            # EVERY LINE INSIDE THE GUARD, the description of the row included: a row that
            # is not a mapping raised from `said` itself, outside it.
            late = _late_row(row)
            said = (f"stage={late.get('stage')} seconds={late.get('seconds')} "
                    f"cost={late.get('cost')} outcome={late.get('outcome')}")
            attempt(late, said)
        except Exception as exc:  # noqa: BLE001 - see the docstring
            print(f"diffox: a late call for {review_id} was not kept "
                  f"({type(exc).__name__}: {exc}); {said}", file=sys.stderr)

    return write


def _take_stage_calls(calls: "CallLog | None", client, *, stage: str, bill: Bill) -> None:
    """Take one stage client's own attempt ledger into this review's `CallLog`.

    🔴 IT WAS `calls.extend(getattr(client, "usage", []))`, WRITTEN OUT AT THREE CALL
    SITES. Two defects in one line. The `getattr` default is the `.get(x) or default`
    shape `CLAUDE.md` forbids — a client carrying no ledger wrote an EMPTY LIST, which
    the table then reads as "this stage made no call", the exact substitution of an
    absence for a measurement this whole table exists to end. And three hand-written
    copies of one derivation are three things that drift, which is the other rule.

    A CLIENT WITH NO `usage` IS A PROGRAMMING ERROR AND THIS SAYS SO RATHER THAN
    RAISING. Both of today's clients carry the attribute, so the branch is unreachable
    now; it stops being unreachable the day a fourth client is written, and by then
    nobody is watching. Raising is not available here: all three call sites sit in front
    of `post`, where an exception returns the delivery to `pending` and buys the whole
    review a second time — the reason `_titles` and `_translations` promise to raise
    nothing. So the absence goes to the journal, loudly, and the review survives it.

    `client.usage` READ DIRECTLY once the attribute is known to be there: an absent
    ledger and an empty one are different facts and only the first prints.

    `calls is None` RETURNS BEFORE ANY OF THAT, and nothing is lost there: with no
    collector, no row was going to reach `llm_calls` for this stage, so the table is not
    short and the total is not a floor. What that path DOES lose — a price the client
    could not report — is recorded where it happens: the stage's own helper reads the same
    ledger through `client.dollars()` (`comment/titles._dollars`), writes `dollars=None`
    when it cannot, and `Bill.unpriced` carries the stage. The service never takes this
    path — `handler` builds a `CallLog` for every review and hands it to all three stages
    — and two review rounds both asked about it, which is why
    it is written here rather than in a third pull request reply.

    🔴 AND A LOST LEDGER NOW REACHES THE RECORD, not only the journal. Rows that cannot
    be taken are calls that were made and paid for and that `llm_calls` never receives:
    the review's total then reads as a SMALLER bill, which is indistinguishable from a
    stage that never ran — this repository's most expensive defect class. `bill.partial` already means "this total is a
    floor, not a sum" and every reader of `reviews.partial` — console, panel, metrics —
    already says so. A journal line is not a record; this is.
    """
    if calls is None:
        return
    # 🔴 GUARDED WHOLE, BECAUSE THE PARAGRAPH ABOVE PROMISES IT AND THE CODE DID NOT KEEP
    # IT: `hasattr` lets anything but `AttributeError` out, and so does iterating a ledger
    # that is not a list — both in front of `post`, where a raise buys the review twice.
    # A stage whose rows cannot be read costs the rows.
    try:
        # ONE READ, for the check and the value alike (`CLAUDE.md`: two halves of one
        # operation from one resolved value) — `hasattr` and then `client.usage` were two.
        try:
            usage = client.usage
        except AttributeError as exc:
            bill.partial = True
            # TWO CASES, ONE EXCEPTION, AND THE LINE SAYS WHICH. A client that keeps no
            # ledger and a ledger whose property raises both arrive as `AttributeError`;
            # calling the second "keeps no ledger" sends a reader looking for a missing
            # attribute that is right there. The class is what tells them apart.
            kept = hasattr(type(client), "usage")
            what = ("keeps a `usage` ledger that could not be read" if kept
                    else "keeps no `usage` ledger")
            print(f"diffox: the {stage} client ({type(client).__name__}) {what} ({exc}); "
                  f"its call(s) reach no row in llm_calls, and this review's total is a "
                  f"floor", file=sys.stderr)
            return
        # A LEDGER THAT KEEPS LATE ROWS IS TAKEN AND ARMED IN ONE ACT (`LateLedger.take`),
        # so a call still in flight writes its own row when it ends instead of being lost.
        if calls.late is not None and isinstance(usage, LateLedger):
            calls.extend(usage.take(calls.late))
            return
        calls.extend(usage)
    except Exception as exc:  # noqa: BLE001 - see the comment above
        bill.partial = True
        print(f"diffox: the {stage} client's ledger could not be taken "
              f"({type(exc).__name__}: {exc}); its call(s) reach no row in llm_calls, "
              f"and this review's total is a floor", file=sys.stderr)


def _changed_lines(payload: "str | None") -> "int | None":
    """Added plus removed lines in the prepared diff, or `None` when the payload cannot say.

    From the SAME payload `_files_in` and placement read (`prepared.stdout`). `None` and not zero when it is
    unreadable: `change_line.decide` shows the line for an unmeasured change and holds it for a small one.
    """
    from diffox.comment.change_line import changed_lines  # noqa: PLC0415

    try:
        diff = (json.loads(payload or "") or {}).get("diff")
    except (ValueError, AttributeError, TypeError):  # `_files_in`'s three
        return None
    return changed_lines(diff) if isinstance(diff, str) and diff else None


def _first_round(conn: Any, target: ReviewTarget) -> "bool | None":
    """Whether no earlier round of this pull request PUBLISHED — or `None` when that could not be asked.

    PUBLISHED, NOT RAN (`published_only=True`): a review that was abandoned because the head moved under it, or
    given up after a paid run, is `completed` and showed nobody anything, so the review after it is the first
    comment the pull request receives and is the one that carries the line. The recap asks the other question of
    the same function (`records.earlier_round_ran` says why they are two).

    UNDER A SAVEPOINT, AND A FAILURE IS A JOURNAL LINE, by `_rounds_before`'s idiom and for its reason: a change
    line is not worth a review. `None` and not `True` on failure: an unknown round is not a first one, so the line
    is drawn in the closed fold and the picture after the findings (`change_line.this_round`) rather than both
    open under the verdict.
    """
    try:
        with conn.transaction():
            return not records.earlier_round_ran(
                conn, target.installation_id, target.repo, target.pr, target.head_sha, published_only=True)
    except Exception as exc:  # noqa: BLE001 - journalled; the review goes on without the line
        print(f"diffox: {target.repo}#{target.pr}: the earlier rounds could not be counted, "
              f"so the change line is folded and the picture stands after the findings — {exc}",
              file=sys.stderr)
        return None


def _change_plan(conn: Any, target: ReviewTarget, *, review_id: str, this, usage, payload: "str | None",
                 lang: str, code=None, release: bool = False) -> tuple:
    """`(decision, ready)`: what this round does about the change line, and the sentence when one is ready to draw.

    ONE DERIVATION, TWO CALLERS (`CLAUDE.md`: the duplication is the defect). The path that posts settles this
    plan; the ending that finds its comment already posted keeps what the plan says of the sentence
    (`change_line.unsettled`). They were two expressions, and the ending's knew only a first round's — so a
    later round's retry kept no count, and its push was missing from the pull request's running total.

    A round that is not a first one follows what the earlier rounds recorded (`change_line.follow`, from the one
    read); with nothing to follow it gets `decide`'s answer, which for a later round is `no_earlier_line`. A
    read that FAILED on a later round is `earlier_line_unread`, not "no earlier line". `this` is the review's
    `Round`; a switch reads nothing.

    `code` IS WHAT THE CALL THAT WRITES THE SENTENCE FROM THE CODE ENDED WITH (`_settle_change_sentence`), `None` for a round
    that made none, and it reaches `decide` and nowhere else: a round that follows an earlier one draws that one's sentence and
    makes no call (`change_line.writes_its_own`). BOTH CALLERS PASS THE ONE VALUE, so the ending that finds its comment already
    posted keeps the same sentence the posting path would have drawn.

    `release` IS A RELEASE ROUND (`_release_round`), WHICH DRAWS NO LINE: what it brings is listed in the line's place, each
    pull request in the diary's own words, and nothing is read or asked for the release's own sentence. A switch keeps
    its own reason on the record.
    """
    from diffox.comment import change_line  # noqa: PLC0415

    if release:
        return change_line.Decision(False, this.why_not if this.why_not is not None else "release"), None
    changed = _changed_lines(payload)
    earlier, was_read = (_earlier_change_lines(conn, target, review_id=review_id)
                         if this.why_not is None and this.first is not True else ([], True))
    followed = change_line.follow(earlier, lang=lang, changed=changed)
    if followed is not None:
        return followed
    if not was_read and this.first is False:
        return change_line.Decision(False, "earlier_line_unread"), None
    return change_line.decide(usage["intent"] if isinstance(usage, dict) and "intent" in usage else None,
                              this=this, changed=changed, code=code), None


def _earlier_change_lines(conn: Any, target: ReviewTarget, *, review_id: str) -> "tuple[list, bool]":
    """`(records, True)` — the change-line records of this pull request's other published reviews that hold a
    sentence, newest first (`records.earlier_change_lines`); `([], True)` when none does, and `([], False)` when
    that could not be read.

    TWO NOTHINGS, KEPT APART (`CLAUDE.md`, Records): "no earlier round drew a line" and "the read failed" are
    different facts, and the caller records them under different reasons. UNDER A SAVEPOINT, AND A FAILURE IS A
    JOURNAL LINE, by `_first_round`'s idiom: a failed read costs the carried sentence and never the review.
    """
    try:
        with conn.transaction():
            return records.earlier_change_lines(conn, target.installation_id, target.repo, target.pr,
                                                review_id=review_id), True
    except Exception as exc:  # noqa: BLE001 - journalled; the round has no line to carry
        print(f"diffox: {target.repo}#{target.pr}: the change line of the earlier rounds could not be read, so "
              f"there is none to carry — {exc}", file=sys.stderr)
        return [], False


def _undrawn(conn: Any, target: ReviewTarget, *, settings: Any) -> Optional[str]:
    """Why the change overview — the line and the picture, and on a release the list of what it brings — is not drawn:
    `off` (the deployment's switch) or `turned_off` (the customer's), in that order and reading the customer's last and
    only then, or `None` when it is (`change_line.Round.why_not`). `_review_in` says why each. `board`, the benchmark
    board's reason, was first until the board was deleted on 2026-11-23; stored records keep it."""
    return "off" if not settings.change_line else "turned_off" if not _change_notes(conn, target) else None


def _release_shown(release: dict, why_not: Optional[str]) -> dict:
    """What a release's page lists (`report["release"]`): `release` as it stands when the change overview is drawn, and
    no pull request when a switch keeps it off — still counting them all, for a sentence that is not the section's
    (the console's approved help for "Change overview": off, "neither is written")."""
    return release if why_not is None else {"pulls": [], "more": len(release["pulls"]) + release["more"]}


def _change_notes(conn: Any, target: ReviewTarget) -> bool:
    """Whether the installation left its change overview — the line and the picture — on (`records.change_notes`).

    UNDER A SAVEPOINT, AND A FAILURE IS A JOURNAL LINE, by `_first_round`'s idiom and for its reason: a summary
    line is not worth a review. But a failure reads as ON, where `_first_round`'s reads as "not a first round":
    an unreadable switch must not turn off what the customer did not, and what it costs a customer who did is
    the line once, on a review the database misbehaved under.
    """
    try:
        with conn.transaction():
            return records.change_notes(conn, target.installation_id)
    except Exception as exc:  # noqa: BLE001 - journalled; the review goes on, with the overview on
        print(f"diffox: {target.repo}#{target.pr}: the installation's change-overview switch could not be read, "
              f"so it reads as on — {exc}", file=sys.stderr)
        return True


def _change_sentence(sentence: str, lang: str, *, bill: Bill, calls: "CallLog | None" = None, settings,
                     anthropic_api_key: "str | None" = None, anthropic_backup_key: "str | None" = None,
                     seat: "str | None" = None):
    """The engine's sentence about the change, in the installation's language. Raises nothing.

    ONE SHORT CALL ON THE READER SEAT, billed as the `summary` stage — the name `Bill.STAGES` has kept for the
    comment's own model call since the Actions path wrote one. Started only for a review that will show the line,
    an installation that does not read English, and a sentence no earlier round of the pull request drew in that
    language (`_review_in`), so an English review and a later round that carries its line buy nothing.
    """
    from diffox.comment import change_line  # noqa: PLC0415
    from diffox.llm.call_stage import stage as _stage  # noqa: PLC0415

    try:
        client, model = _mechanical_client(
            anthropic_api_key=anthropic_api_key, anthropic_backup_key=anthropic_backup_key,
            model=seat or settings.reader_model)
    except Exception as exc:  # noqa: BLE001 - a change line may not cost a review
        print(f"diffox: no change-line client ({type(exc).__name__}: {exc})", file=sys.stderr)
        return change_line.Sentence(attempted=False, why_not="no_client")
    try:
        with _stage("summary"):
            out = change_line.reader_sentence(sentence, lang, client=client, model=model)
    except Exception as exc:  # noqa: BLE001 - `reader_sentence` raises nothing; this is for what it cannot promise
        # NOT `_titles`' ENDING, AND DELIBERATELY. `_titles` returns `{}` here before taking the ledger or the bill; this
        # falls through to both, so a call that was made and could not be priced is on the bill as
        # `{"dollars": None, "calls": 1}` and its rows reach `llm_calls`. The class is journalled and the exception's
        # message is not: it is the vendor's text (pinned by
        # `test_a_reader_call_that_escapes_the_stage_is_recorded_died_and_the_price_does_not_move`).
        print(f"diffox: the change line died ({type(exc).__name__})", file=sys.stderr)
        out = change_line.Sentence(attempted=True, why_not="died", reasons=[type(exc).__name__])
    _take_stage_calls(calls, client, stage="summary", bill=bill)
    if out.attempted:
        bill.add("summary", out.dollars, 1)
    print(f"diffox: change line lang={lang} shown={bool(out.text)} why_not={out.why_not} "
          f"seconds={out.seconds} dollars={out.dollars} reasons={out.reasons[:2]}", file=sys.stderr)
    return out


def _settled_sentence(stage):
    """What the change-line stage ended with, as something `change_line.settle` can be handed.

    `None` ONLY FOR A STAGE THAT WAS NEVER STARTED (`stage is None`: an English installation, a decision not to show; a carried line never asks).
    `_settled` answers `None` for a stage that never came back AND for one that died, and `settle` reads `None` as
    "never started" (`not_asked`) — which recorded a dead reader as a wiring gap. The handle's own state is read
    after `_settled` has waited and printed its give-up line (`Detached.ran` freezes its first answer, so this is the
    same verdict, not a second wait): RAISED is `died`, UNFINISHED is `late`, and a value that is not a `Sentence`
    is `died` as well, so `settle` is never handed anything else.
    """
    from diffox.comment.change_line import Sentence  # noqa: PLC0415

    if stage is None:
        return None
    value = _settled(stage)
    if isinstance(value, Sentence):
        return value
    ran = stage.ran()
    if ran.state == fanout.UNFINISHED:
        return Sentence(attempted=True, why_not="late", reasons=[f"deadline: {READER_STAGE_DEADLINE_S}s"])
    return Sentence(attempted=True, why_not="died", reasons=[ran.error_type or type(value).__name__])


#: THE WIRE'S GITHUB for the sentence from the code, a module attribute so that a test substitutes it where it substitutes the
#: client (`test_the_handler_writes_the_change_line_from_the_code.py`); `service/change_sentence.write` reads the
#: pull request's files through it.
_CHANGE_SENTENCE_GITHUB = github_api


class _WritingTheSentence(NamedTuple):
    """The call that writes the change line's sentence from the code, as the handler holds it between its start (before the
    engine) and its settlement (after): the handle of the stage on its own thread, or — for a round that was eligible and could
    not start — the `FromCode` that says why, with no handle."""

    handle: "Any | None"
    written: "Any | None" = None


def _start_change_sentence(target: ReviewTarget, *, this, changed: "int | None", token: str, lang: str,
                           anthropic_api_key: "str | None" = None,
                           anthropic_backup_key: "str | None" = None) -> "_WritingTheSentence | None":
    """Start the call that writes the sentence from the code, for a round that writes its own (`change_line.writes_its_own`);
    `None` for every other round, which starts nothing and records nothing here. Raises nothing.

    A ROUND THAT IS ELIGIBLE AND CANNOT START SAYS SO and is not `None`: no title (`no_title`, `change_sentence.inputs_of`), no
    client (`no_client`: the seat is `diary.SUMMARY_MODEL`, the one the diary's measurement used, whatever the review's own
    reader seat is). Each is a `FromCode` with its reason, so the row records why the line is the engine's. The client is built
    HERE and in the handler's thread, so a missing key is known now and not after a thread that cannot say.
    """
    from diffox.comment import change_line  # noqa: PLC0415
    from diffox.service import change_sentence  # noqa: PLC0415

    try:
        if not change_line.writes_its_own(this, changed):
            return None
        title, why = change_sentence.inputs_of(target)
        if why is not None:
            return _WritingTheSentence(None, change_line.FromCode(why_not=why))
        try:
            client, _ = _mechanical_client(anthropic_api_key=anthropic_api_key, anthropic_backup_key=anthropic_backup_key,
                                           model=diary.SUMMARY_MODEL)
        except Exception as exc:  # noqa: BLE001 - a sentence may not cost a review
            print(f"diffox: no change-sentence client ({type(exc).__name__})", file=sys.stderr)
            return _WritingTheSentence(None, change_line.FromCode(why_not="no_client"))
        return _WritingTheSentence(fanout.detach(
            lambda: _change_from_code(client, token=token, target=target, lang=lang, title=title),
            name="change-sentence", deadline_s=READER_STAGE_DEADLINE_S,
            journal=_journal_reader_death("change-sentence")))
    except Exception as exc:  # noqa: BLE001 - belt and braces: this runs in front of the engine
        print(f"diffox: the change sentence could not be started ({type(exc).__name__})", file=sys.stderr)
        return _WritingTheSentence(None, change_line.FromCode(why_not="died", attempted=False, reasons=(type(exc).__name__,)))


def _change_from_code(client, *, token: str, target: ReviewTarget, lang: str, title: str):
    """The stage: one `change_sentence.Stage`. Raises nothing, and prints its own journal line from its own thread.

    ON THE STAGE'S OWN THREAD, which is where `_stage("summary")` has to be opened for the rows to carry the stage, and where
    the journal line is written whether or not anybody settles the handle — a call started before the engine belongs to a review
    that may never reach the settlement. THE LABEL IS OPENED BESIDE THE STAGE: the reader's translation of the engine's sentence
    (`_change_sentence`) is the bill's `summary` too, and its rows carry no label, so `change_sentence.LABEL` is what tells the
    two kinds of row apart in `llm_calls`. THE LINE IS COUNTS AND DOLLARS AND WORDS FROM A FIXED VOCABULARY: nothing the call was
    sent and nothing it answered (`change_sentence`), and an exception's class and never its message, which is the vendor's text.
    """
    from diffox.comment import change_line  # noqa: PLC0415
    from diffox.llm.call_stage import label as _call_label, stage as _stage  # noqa: PLC0415
    from diffox.service import change_sentence  # noqa: PLC0415

    try:
        with _stage("summary"), _call_label(change_sentence.LABEL):
            out = change_sentence.write(client, token=token, target=target, lang=lang, title=title,
                                        gh=_CHANGE_SENTENCE_GITHUB)
    except Exception as exc:  # noqa: BLE001 - `write` raises nothing for a model or GitHub; this is for what it cannot promise
        print(f"diffox: the change sentence died ({type(exc).__name__})", file=sys.stderr)
        out = change_sentence.Stage(change_line.FromCode(why_not="died", attempted=None, reasons=(type(exc).__name__,)))
    w = out.written
    print(f"diffox: change sentence {target.repo}#{target.pr} lang={lang} wrote={w.text is not None} why_not={w.why_not} calls={w.calls} "
          f"seconds={w.seconds} dollars={w.dollars} reasons={list(w.reasons)}", file=sys.stderr)
    return out


def _settle_change_sentence(writing: "_WritingTheSentence | None", *, conn: Any, review_id: str, delivery, bill: Bill,
                            lang: str):
    """What the sentence from the code ended with — a `change_line.FromCode`, or `None` for a round that started none — after
    its calls are on the bill, their rows in `llm_calls` and the stage's record on the review's row. Raises nothing.

    A STAGE THAT CAME BACK is `Stage.written` and its price is added to the `summary` stage of the bill beside the translation's
    (`Bill.add` adds up), only when a call was made: an absent key is how a stage that asked nothing says so. A STAGE THAT DID NOT
    is `late` (its deadline, counted from its start, ran out) or `died`, and then nobody can say whether a call was made or
    billed, so `attempted` is `None` and the bill is marked a floor (`Bill.partial`) rather than priced at nothing.

    A STAGE THAT CAME BACK CAN HAVE DIED, AND SAYS THE SAME THING. `_change_from_code` catches what `change_sentence.write` cannot
    promise and returns it as a `Stage` of `died`, `attempted` `None` and no rows: whatever call it had made left its row on a
    client nobody reads and its price on no bill. So the floor is decided in ONE place, from the settled `written`, for every way
    of getting there: the bill is a floor exactly when `attempted` is `None`.

    THE ROWS ARE KEPT HERE AND NOT WITH THE OTHER STAGES' (`_keep_stage_calls`, which only the posting path reaches), because the
    bill this call is on closes on every ending, and rows in `llm_calls` must be exactly where the bill says a call was made.
    """
    from diffox.comment import change_line  # noqa: PLC0415
    from diffox.service import change_sentence  # noqa: PLC0415

    if writing is None:
        return None
    try:
        if writing.written is not None:
            written = writing.written
        else:
            ran = writing.handle.ran()
            value = ran.value if ran.state == fanout.DONE else None
            if isinstance(value, change_sentence.Stage):
                written = value.written
                if value.rows:
                    _keep_rows(conn, review_id, list(value.rows), delivery.delivery_id, delivery.attempts,
                               what=f"{len(value.rows)} change-sentence call(s)",
                               survives="usage->'stages'->'summary'->'calls' still says how many it made")
                if written.attempted:
                    bill.add("summary", written.dollars, written.calls)
            else:
                # The journal line of a death is the thread's own (`_journal_reader_death`); a stage that never came back says
                # it here, as `_settled` does for the others.
                late = ran.state == fanout.UNFINISHED
                if late:
                    print(f"diffox: the change sentence did not answer within {READER_STAGE_DEADLINE_S}s; the line is the "
                          f"engine's", file=sys.stderr)
                written = change_line.FromCode(why_not="late" if late else "died", attempted=None,
                                               reasons=() if late else (ran.error_type or type(value).__name__,))
    except Exception as exc:  # noqa: BLE001 - in front of the block that settles the price: nothing here may raise
        print(f"diffox: the change sentence could not be settled ({type(exc).__name__})", file=sys.stderr)
        written = change_line.FromCode(why_not="died", attempted=None, reasons=(type(exc).__name__,))
    if written.attempted is None:
        bill.partial = True
    _record_change_sentence(conn, review_id, _change_sentence_record(written, lang=lang))
    return written


def _change_sentence_record(written, *, lang: str) -> dict:
    """`records.record_change_sentence`'s payload for a `change_line.FromCode`: counts, dollars and a reason word, each `None`
    where nobody took it, and never the sentence (it is on `change_line`'s record, where it is printed)."""
    return {"asked": written.attempted, "wrote": written.text is not None, "why_not": written.why_not,
            "calls": written.calls, "dollars": written.dollars, "seconds": written.seconds,
            "reasons": list(written.reasons[:2]), "lang": lang}


def _record_change_sentence(conn: Any, review_id: str, record: dict) -> None:
    """`_record_change_line`'s twin, for the sentence from the code: under a savepoint and journalled, because a record is
    not worth a review."""
    try:
        with conn.transaction():
            records.record_change_sentence(conn, review_id, record)
    except Exception as exc:  # noqa: BLE001 - journalled; the row goes without the record
        print(f"diffox: {review_id}: the change sentence's record could not be stored "
              f"({type(exc).__name__}) — the review goes on without it", file=sys.stderr)


def _record_stood_down(conn: Any, review_id: str, *, change_record: dict, touch_record) -> None:
    """The records of a commit's own review that stood down over the one a command bought of the same commit — over its
    summary comment (`Living.stand_down`) or its review block (`comment.block_stands_down`, B9): one ending, one pair.

    THE CHANGE LINE'S RECORD SAYS SO. `change_record` was settled and stored for a review that was going to post, and
    for the commit's first review it says `shown: True` — about a line this review never printed: the one on the page
    is the command's review's. `False`, with its own reason, in the shape the duplicate ending writes for the same kind
    of case. Guarded as it is everywhere (`_record_change_line`).

    AND THE TOUCH PICTURE'S, settled and stored for the same review: `drawn: True` means "handed to the publisher", and
    on this ending nothing is handed to anybody. `stood_down` over whatever the record said, as the line's is — one
    word for the two records of one ending — and what it replaced is kept beside it (`_stood_down`)."""
    _record_change_line(conn, review_id, {"shown": False, "why_not": "stood_down", "lang": change_record["lang"],
                                          "first_round": change_record["first_round"]})
    _record_touch(conn, review_id, _stood_down(touch_record))


def _record_change_line(conn: Any, review_id: str, record: dict) -> None:
    """Put the change line's record on the review's row. A failure costs the record and never the review.

    UNDER A SAVEPOINT AND JOURNALLED, by `_rounds_before`'s idiom and for its reason — and unlike
    `_record_reader_language`, which lets a missing row raise because `settle_price` raises on the same condition one
    line later. This record is not worth a review: the statement that fails here is rolled back alone and the
    settlement that follows still has a transaction to run in.
    """
    try:
        with conn.transaction():
            records.record_change_line(conn, review_id, record)
    except Exception as exc:  # noqa: BLE001 - journalled; the row goes without the record
        print(f"diffox: {review_id}: the change line's record could not be stored "
              f"({type(exc).__name__}: {exc}) — the review goes on without it", file=sys.stderr)


#: How long the touch step's handle is waited for, counted from the moment the step is STARTED — which is before
#: the engine, so after an ordinary review this is already in the past and the read waits for nothing. The step's
#: own budget and a moment more: `_run` kills the process tree at `engine.TOUCH_BUDGET_S`, and the moment is what
#: that kill needs to come back as a `TimeoutExpired`, so an overrun is recorded by the bound that stopped it and
#: not by a handle given up on an instant earlier. Derived, not written out
#: (`test_the_deadline_is_the_budget_and_a_little_more` holds it between the budget and the reader stages' own).
TOUCH_DEADLINE_S = engine.TOUCH_BUDGET_S + 2.0

#: The longest class name the touch record keeps (`_is_class_name`).
_TOUCH_ERROR_MAX = 60

#: The largest result file the handler reads, in bytes. The caps in `context/touch.py` (boxes, callers per file,
#: names) keep a real document far below it — the ones written over this repository on 2026-10-12 were each under
#: two kilobytes — but those caps are the command's promise about what it writes, and this process parses whatever is
#: at that path, in front of the post. So the bound on what is read is the reader's own. A file over it is a
#: step that died (`TooLarge`), not a picture cut to fit.
_TOUCH_RESULT_MAX_BYTES = 2_000_000


def _is_class_name(name: object) -> bool:
    """Whether `name` may ride in the touch record as the class a dead step named.

    A CLASS NAME AND NEVER A MESSAGE. `diffox touch` promises exactly that about its `error` key, for its own
    reason — an exception's message about a customer's tree can quote the tree — and this does not take its word:
    the record is read on the console. A string, short, and one identifier; anything else is dropped from the
    record, which then says `died` and names no class.
    """
    return isinstance(name, str) and 0 < len(name) <= _TOUCH_ERROR_MAX and name.isidentifier()


def _touch_record(drawn: "bool | None", why_not: "str | None", *, seconds: "float | None" = None,
                  indexed: "int | None" = None, boxes: "int | None" = None, reached: "int | None" = None,
                  error: object = None, cut: object = None) -> dict:
    """The touch picture's record, in the one shape `records.record_touch` stores.

    EVERY MEASUREMENT DEFAULTS TO `None`, so an ending that took none cannot write a zero by leaving an argument
    out (`CLAUDE.md`: a missing measurement is `None`). `boxes` and `reached` are a drawn picture's: the files in
    it, and the changed files a caller was found for — which is more than the ones drawn whenever the picture's
    own caps left some out. `error` is kept only on `died` and only when it is a class
    name (`_is_class_name`): an absent key is how the record says no class is known.

    `cut` IS WHICH BOUND MADE A PICTURE NOT WHOLE, kept only on `truncated` and only when it is one of the
    words the index itself defines (`context.touch.CUTS`, imported and not restated): the document is read
    from a file, and what goes on the row is a word from a closed set or nothing. An absent key is a document
    that named no bound this version knows.
    """
    from diffox.context.touch import CUTS  # noqa: PLC0415 - the producer's own list, as `engine` reads its budget

    record = {"drawn": drawn, "why_not": why_not, "seconds": seconds, "indexed": indexed, "boxes": boxes,
              "reached": reached}
    if why_not == "died" and _is_class_name(error):
        record["error"] = error
    if why_not == "truncated" and isinstance(cut, str) and cut in CUTS:
        record["cut"] = cut
    return record


def _journal_touch_death(exc: BaseException) -> None:
    """One journal line for a touch step that came back by raising, written on the step's own thread.

    `_journal_reader_death`'S JOB, AND NOT ITS SENTENCE. That one says "the comment goes without it", which is
    true of a reader stage — it is started after the engine, on the way to a post. This step is started before
    the engine and outlives endings that post nothing at all (a head that moved, an engine that failed), so its
    line says only what is true on every one of them. The class and the message both: what `_run` raises is its
    own timeout, whose message is the argv this module built, or a `WorkerError` this module worded.
    """
    print(f"diffox: the touch picture's step did not come back with a result — {type(exc).__name__}: {exc}",
          file=sys.stderr)


def _stood_down(settled: dict) -> dict:
    """The touch record of a review that stood down, from the record it had settled. Raises nothing.

    WITH WHAT WAS MEASURED: the step ran, the index was built, the boxes were counted, and only the hand-off did
    not happen — so `seconds`, `indexed`, `boxes` and `reached` stay as the settle left them.

    AND WITH WHAT IT REPLACED, under `was`: the reason the record gave before (`no_callers`, `late`, `died`, …),
    or `None` when it said `drawn: True`. The first version of this ending wrote `stood_down` over the reason
    and kept nothing of it, so a step that had DIED on a review that then stood down left a row with no trace
    of the death — and the review that stands down is the commit's own, which is the one that runs on every
    push. `was_error` is the class that `died` had named, when it had named one. Both are this record's own
    earlier values, already through `_touch_record`'s checks. And `was_cut` is the bound a `truncated` had
    named: the one thing that says WHY a picture was not whole is not worth less on a review that stood down.
    """
    stood = _touch_record(False, "stood_down", seconds=settled["seconds"], indexed=settled["indexed"],
                          boxes=settled["boxes"], reached=settled["reached"])
    stood["was"] = settled["why_not"]
    # AND WHICH ROUND IT WAS, as the settle stamped it: a stand-down does not change the round.
    stood["first_round"] = settled["first_round"] if "first_round" in settled else None
    for key in ("error", "cut"):
        if key in settled:
            stood[f"was_{key}"] = settled[key]
    return stood


#: The least the walk is started with, in seconds. The step has ONE budget for its four commands and the walk
#: gets what the three git commands before it left; with less than this left, a `diffox touch` would spend it starting up (a Python
#: process importing the index is a few tenths of a second) and answer `truncated` at its first directory.
#: So it is not started, and the step is `late` — the budget was spent, which is what `late` says.
TOUCH_FLOOR_S = 1.0

#: The clock the step measures its budget against. A name of its own so a test can stand a clock in for it.
_touch_clock = time.monotonic


class _TouchStep(NamedTuple):
    """How the step's commands ended: the exit code of the git command that wrote the tree, and of
    `diffox touch` — `None` for a walk that was not started. And of the two before them, which say what the
    pull request changes: `base` is the question that turns the base's name into a commit, and `changed` the
    git that lists the changed files — `None` when what it printed could not be read as that list. A command
    that was not reached keeps its 0: the first one that is not 0 is the one the record names."""

    tree: int
    touch: "int | None"
    base: int = 0
    changed: "int | None" = 0



def _start_touch(run, *, clone: pathlib.Path, tree: pathlib.Path, rev: "str | None", base: "str | None",
                 out: pathlib.Path, cwd: str, payload: "str | None", root: "pathlib.Path | None" = None,
                 removing: "threading.Event | None" = None):
    """Start the touch picture's step on a thread of its own: which files the pull request changes, the head's
    code files into `tree`, then `diffox touch` over them. `(handle, None)`, or `(None, record)` when nothing
    started. Raises nothing.

    🔴 THE CHANGED FILES ARE THE PULL REQUEST'S, ASKED OF GIT ON EVERY ROUND (2026-10-13). They were read from the
    prepared payload's diff, which is the pull request on a first round and the LAST PUSH on every later one — a
    later round is an incremental review, `prepare` runs against the last reviewed head. Since the picture is
    drawn on every round, a later round drew the push under a sentence about "this pull request" and called a
    file the same pull request had changed two pushes earlier an outside caller. So the step asks git itself:
    `base` is the pull request's base as `prepare` is given it on a FIRST round (`origin/<base branch>`), turned
    into a commit by one question of the clone (`engine.touch_base_command`, no credential, nothing written),
    and `engine.touch_changed_command` lists what changed from the merge base to `rev` in the private git
    directory. That list goes to `diffox touch` as `--changed`, in a file beside its result. ONE DERIVATION: a
    first round takes the same path, and a test holds git's list equal to the payload's there.

    WHEN GIT CANNOT SAY, NOTHING IS DRAWN — never the push alone. A base that does not resolve, a base commit
    the clone does not have, a list that cannot be read: each is a step that died, with the command's name on
    the record (`_touch_outcome`).

    🔴 THE TREE COMMAND, THEN THE WALK, AND THE FIRST IS WHY THE PICTURE IS THE PULL REQUEST'S HEAD (they are the
    last two of the step's four: the two before them say what the pull request changes, above). The clone's
    worktree is the default
    branch; the head is a ref nobody checked out. So the step writes `rev` — the head `prepare` was given, the
    same variable — into a tree of its own (`engine.prepare_touch_tree`, `engine.touch_tree_command`), from the
    clone's object store and through a git directory of its own, and walks THAT. It never reads the clone's
    worktree and cannot write its index or its `HEAD`: the review's other stages share that directory.

    THE HANDLER'S OWN `run` FOR ALL OF THEM, so the step's bound is `_run`'s timeout and a spent budget kills
    the process tree (`test_a_timeout_stops_the_process_tree.py` is that mechanism's test). ONE
    BUDGET: each git command may take what is left of `engine.TOUCH_BUDGET_S`, and the walk gets what they
    left, as its timeout AND as its `--budget` — with less than `TOUCH_FLOOR_S` left it is not started. The
    command's own alarm fires `harness.cli._TOUCH_GRACE_S` seconds after its budget and so never before this
    kill: in production an overrun is `late`.

    🔴 NO CREDENTIAL IN ANY. `engine.touch_tree_env` for the git in the private directory and
    `engine.touch_base_env` for the one question of the clone — never `clone_env`, which carries the
    installation's token — and `engine.touch_env` for the walk, never the engine's `env`: these children read a
    customer's repository and call nobody, and the worker's environment holds the database DSN, the App's
    private key and every provider key. The working directory is the workspace and never the clone, for
    `cwd`'s own reason at the top of `_review_in`. The payload on stdin is the prepared one: the same bytes
    the review command reads.

    THE ARGVS AND THE ENVIRONMENTS ARE BUILT ON THE STEP'S THREAD, and so is the tree's layout. Each can
    raise — a relative path, a revision that is not one, a directory that cannot be made — and in front of the
    engine that would cost a review its run for the sake of a picture; raised in there it is a step that
    died, with its class on the record. A thread that cannot be started is caught here for the same reason.

    🔴 AND THE THREAD REMOVES THE WORKSPACE A SECOND TIME, WHEN `review` HAS ALREADY LEFT. `removing` is the flag
    `review` sets just before its own `rmtree` of `root`, and it is `None` when the workspace was handed in and
    is not `review`'s to remove — then nothing is removed here either. It is read AFTER the last `run` has
    returned or raised, which is after the child is gone (`_run` waits for it, or kills its process tree), so
    nothing can land in the directory after this removal. The two orders: this thread reads the flag first and
    finds it unset — what the children wrote is already on disk, and `review`'s removal, which sets the flag
    before it lists the directory, takes it; or `review` got there first, and what a child wrote under or
    after that removal is taken here. `ignore_errors`, on a thread that owns no connection: this may not raise
    and cannot touch a transaction.
    """
    def step():
        began = _touch_clock()

        def left() -> float:
            return round(engine.TOUCH_BUDGET_S - (_touch_clock() - began), 3)

        #: The budget spent before the walk could start: no walk, and `_touch_outcome` reads it as `late`.
        spent = _TouchStep(tree=0, touch=None)
        try:
            from diffox.context.diff import name_status_changed_and_gone  # noqa: PLC0415 - on the step's thread

            into = str(tree.resolve())
            engine.prepare_touch_tree(str(clone.resolve()), into)
            git_env = engine.touch_tree_env(into)
            # WHAT THE PULL REQUEST CHANGES, BEFORE ANYTHING IS WRITTEN FOR IT: the base's name into a commit
            # (the clone, a question), then the list (the private directory). A git that cannot answer ends the
            # step here, and no tree is written for a picture that will not be drawn.
            named = run(engine.touch_base_command(base or ""), cwd=cwd,
                        env=engine.touch_base_env(str(clone.resolve())), timeout=engine.TOUCH_BUDGET_S)
            if named.returncode != 0:
                return _TouchStep(tree=0, touch=None, base=named.returncode)
            tip = named.stdout.strip() if isinstance(named.stdout, str) else ""
            if engine.COMMIT_ID.fullmatch(tip) is None:
                return _TouchStep(tree=0, touch=None, changed=None)
            if left() <= 0:
                return spent
            listed = run(engine.touch_changed_command(tip, rev or ""), cwd=cwd, env=git_env, timeout=left())
            if listed.returncode != 0:
                return _TouchStep(tree=0, touch=None, changed=listed.returncode)
            sets = name_status_changed_and_gone(listed.stdout)
            if sets is None:
                return _TouchStep(tree=0, touch=None, changed=None)
            changed_file = out.resolve().with_name("touch-changed.json")
            changed_file.write_text(json.dumps({"changed": sets[0], "gone": sets[1]}), encoding="utf-8")
            if left() <= 0:
                return spent
            grown = run(engine.touch_tree_command(rev or ""), cwd=cwd, env=git_env, timeout=left())
            if grown.returncode != 0:
                return _TouchStep(tree=grown.returncode, touch=None)
            remaining = left()
            if remaining < TOUCH_FLOOR_S:
                return spent
            walked = run(engine.touch_command(into, str(out.resolve()), budget_s=remaining,
                                              changed=str(changed_file)),
                         cwd=cwd, env=engine.touch_env(), stdin=payload, timeout=remaining)
            return _TouchStep(tree=0, touch=walked.returncode)
        finally:
            if removing is not None and root is not None and removing.is_set():
                shutil.rmtree(root, ignore_errors=True)

    try:
        return fanout.detach(step, name="touch picture", deadline_s=TOUCH_DEADLINE_S,
                             journal=_journal_touch_death), None
    except Exception as exc:  # noqa: BLE001 - a picture may not cost a review
        print(f"diffox: the touch picture's step could not be started ({type(exc).__name__}: {exc})",
              file=sys.stderr)
        return None, _touch_record(False, "died", error=type(exc).__name__)


def _encodes(text: str) -> bool:
    """Whether `text` can be sent as UTF-8 at all. A lone surrogate cannot: it is how Python spells a byte of a
    file name that is not UTF-8 (`os.walk`'s `surrogateescape`), and it survives a JSON round trip as an escape."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _read_touch(path: pathlib.Path) -> "tuple[dict | None, str | None]":
    """The document `diffox touch` wrote, or `None` and the name of what was there instead. Raises nothing.

    `NoResult`: no document reached this process — the file is not there, or cannot be opened. The command exits 0
    on every failure it foresees and says why IN the file, so "exit 0" is not "a picture" and a missing file is a
    stage that died without a word. `TooLarge`: the file is over `_TOUCH_RESULT_MAX_BYTES` and was not parsed.
    `MalformedResult`: bytes were read and they are not the document the command writes. All three names are this
    function's, in the vocabulary of the command's own `error` key.

    EVERY KEY IS READ WITH `in` AND BY TYPE, AND THE ROWS ARE HELD TO WHAT THE COMMAND WRITES — not to what the
    renderer tolerates. `summary.render` draws from this document unchanged, in front of the post, and it filters
    most of what it was not promised; a row whose `kind` cannot be hashed raises inside it, which there would be a
    paid review lost to its picture. So a caller list that is empty, a row that is not a dict, a `file` that is
    not a string or is an empty one (it drew a box labelled `?`), a `symbol` or a `kind` that is neither a string
    nor absent, is a document nobody is handed. A
    document that names an `error` is the command saying it did not look, and nothing else of it is drawn from.

    AND EVERY NAME THAT REACHES THE COMMENT HAS TO BE TEXT GITHUB CAN BE SENT. A caller file whose name is not
    UTF-8 comes out of the walk as a `str` with a lone surrogate in it; it is a string by every test above, it
    cannot be encoded, and what the API answers to a body carrying one is not something this project has
    measured — a refusal there is a paid review that cannot post. So the changed files, the keys of `callers`,
    and each row's `file` and `symbol` must encode as UTF-8, and one that does not makes the document malformed:
    the pull request loses its picture, never its review.
    """
    try:
        # ASKED ITS SIZE BEFORE A BYTE OF IT IS READ. The command lands the file whole, by rename, so the size
        # asked about is the size of what is read on the next line.
        if path.stat().st_size > _TOUCH_RESULT_MAX_BYTES:
            return None, "TooLarge"
        raw = path.read_bytes()
    except OSError:
        return None, "NoResult"
    try:
        document = json.loads(raw.decode("utf-8"))
    # `cli._touch_picture`'s list, for its reasons: both decoders raise `ValueError`s, a document nested deep
    # enough raises `RecursionError` in the parser, and one larger than memory raises `MemoryError`.
    except (ValueError, RecursionError, MemoryError):
        return None, "MalformedResult"
    if not isinstance(document, dict):
        return None, "MalformedResult"
    if "error" in document:
        return document, None

    from diffox.comment.summary import reached_count  # noqa: PLC0415 - as `_finding_rows` is, below

    def absent_or_text(row: dict, key: str) -> bool:
        return key not in row or row[key] is None or isinstance(row[key], str)

    whole = ("truncated" in document and isinstance(document["truncated"], bool)
             and "asked" in document and isinstance(document["asked"], list)
             and "changed" in document and isinstance(document["changed"], list)
             and all(isinstance(name, str) and _encodes(name) for name in document["changed"])
             and "callers" in document and isinstance(document["callers"], dict)
             and all(_encodes(target) and isinstance(hits, list) and hits
                     and all(isinstance(hit, dict) and "file" in hit and isinstance(hit["file"], str)
                             and hit["file"] and _encodes(hit["file"])
                             and absent_or_text(hit, "symbol") and absent_or_text(hit, "kind")
                             and _encodes(hit["symbol"] if "symbol" in hit and hit["symbol"] is not None else "")
                             for hit in hits)
                     for target, hits in document["callers"].items())
             # A CALLER IS A CALLER OF A CHANGED FILE: the renderer draws nothing without one, and a record that
             # said `drawn` over a summary with no picture would be a record of the wrong thing.
             and (not document["callers"] or bool(document["changed"]))
             # AND THE FILES REACHED ARE A COUNT THE SENTENCE CAN PRINT: at least the changed files drawn, at most
             # the ones asked about, by the renderer's own test (`summary.reached_count`), so the row and the
             # comment cannot disagree. This held the lower bound by hand and not the upper: 11 over ten asked
             # files was recorded as 11 under a comment that printed the files drawn. The producer cannot write
             # that; this function does not trust the producer. Absent or `None` is a document that did not count.
             and ("reached" not in document or document["reached"] is None
                  or reached_count(document["reached"], drawn=len(document["callers"]),
                                   asked=len(document["asked"])) is not None))
    return (document, None) if whole else (None, "MalformedResult")


def _touch_outcome(ran, out: pathlib.Path) -> "tuple[dict | None, dict]":
    """`(picture, record)` from the step's settled handle and the file it was told to write.

    THE FILE IS WHAT IS READ, NOT THE EXIT CODE: `diffox touch` exits 0 on every failure it foresees. A non-zero
    exit is the two it does not — the usage error, and death by a signal — and then the file is not read at all;
    the record names which, as `Exit<code>` or `Signal<number>`. The git command before it, which writes the
    tree the walk reads, is named apart: `TreeExit<code>`, `TreeSignal<number>`, and no walk was started.

    WHICH NOTHING, IN THE COMMAND'S ORDER. An `error` it named: `NoChangedFiles` is the diff naming no file,
    which is nothing to ask and not a failure; any other class is a stage that did not look. Then `truncated` —
    the picture is not whole, an unreadable changed file and a tree over the caps included, and `cut` says which
    bound it was. Then nothing asked
    (`asked == []`: the changed files are tests, or not code the index reads), which is not "nobody calls it";
    then nobody calling it (`callers == {}`). What is left is drawn, and `boxes` is the files in it: the changed
    files that have a caller and the callers themselves, each once.

    `seconds` IS THIS PROCESS'S OWN CLOCK AROUND THE STEP (`fanout.Ran.seconds`), on every ending where the step
    came back — by returning or by raising, which `fanout` times alike; the file's `seconds` is the walk alone.
    So the two `late`s are two rows: one the service's kill ended carries the seconds it was given, and one
    still running when its handle was read carries `None`, because nobody has measured a step that has not
    ended. `indexed` is the file's own count when it holds one.
    """
    if ran.state == fanout.UNFINISHED:
        return None, _touch_record(False, "late")
    if ran.state != fanout.DONE:
        # `_run`'S OWN TIMEOUT IS THE BUDGET SPENT, and by the time it is raised the process tree is dead: the same
        # ending as a handle still running at its deadline. The class is all `fanout` keeps of an exception, so
        # that is what is compared — against the class's own name, not a spelling of it. Every other raise is a
        # step that died (a `diffox` that is not on the PATH is a `WorkerError`).
        if ran.error_type == subprocess.TimeoutExpired.__name__:
            return None, _touch_record(False, "late", seconds=ran.seconds)
        return None, _touch_record(False, "died", seconds=ran.seconds, error=ran.error_type)
    ended = ran.value
    if not isinstance(ended, _TouchStep) or type(ended.tree) is not int \
            or not (ended.touch is None or type(ended.touch) is int) or type(ended.base) is not int \
            or not (ended.changed is None or type(ended.changed) is int):
        return None, _touch_record(False, "died", seconds=ran.seconds, error=type(ended).__name__)

    def named(code: int) -> str:
        return f"Signal{-code}" if code < 0 else f"Exit{code}"

    # WHAT THE PULL REQUEST CHANGES COULD NOT BE ASKED OF GIT, so nothing is drawn — never a picture of the last
    # push alone, which is all the payload could offer on a later round. Which of the two commands it was, in
    # the shape `error` has: `BaseExit1` is a base name the clone does not have (a base branch that is gone),
    # `ChangedExit128` a base commit it does not have or one with no ancestor in common with the head, and a
    # list that could not be read is `MalformedResult`, the word for every other unreadable answer of the step.
    if ended.base != 0:
        print(f"diffox: the touch picture's step did not come back with a result — the pull request's base "
              f"did not resolve (exit {ended.base})", file=sys.stderr)
        return None, _touch_record(False, "died", seconds=ran.seconds, error="Base" + named(ended.base))
    if ended.changed is None:
        print("diffox: the touch picture's step did not come back with a result — git's list of the changed "
              "files could not be read", file=sys.stderr)
        return None, _touch_record(False, "died", seconds=ran.seconds, error="MalformedResult")
    if ended.changed != 0:
        print(f"diffox: the touch picture's step did not come back with a result — its changed-files command "
              f"exited {ended.changed}", file=sys.stderr)
        return None, _touch_record(False, "died", seconds=ran.seconds, error="Changed" + named(ended.changed))
    if ended.tree != 0:
        # THE GIT COMMAND THAT WRITES THE STEP'S TREE DID NOT EXIT 0, so there is nothing to walk and the walk
        # was not started. `TreeExit128`, `TreeSignal9`: the row says WHICH of the step's four commands died,
        # in the shape `error` has. The code and not the child's stderr, for the reason given below.
        print(f"diffox: the touch picture's step did not come back with a result — its tree command exited "
              f"{ended.tree}", file=sys.stderr)
        return None, _touch_record(False, "died", seconds=ran.seconds, error="Tree" + named(ended.tree))
    if ended.touch is None:
        # THE TREE WAS WRITTEN AND THE BUDGET WAS SPENT WRITING IT: the walk was not started with less than
        # `TOUCH_FLOOR_S` left. The same ending as a walk the kill stopped — the step ran out of time.
        return None, _touch_record(False, "late", seconds=ran.seconds)
    if ended.touch != 0:
        # THE CODE AND NOT THE CHILD'S STDERR, which stays out of the journal: the code already separates the two
        # ways here — negative is a signal, 2 is the usage error — and this child has read a customer's tree.
        print(f"diffox: the touch picture's step exited {ended.touch}; its file is not read", file=sys.stderr)
        # AND ON THE ROW, IN THE ONE SHAPE `error` HAS: `Exit2`, `Signal9`, `Signal14`. This `died` named no
        # class at all, so the usage error, the service's kill and the command's own alarm were one row, told
        # apart only in a journal that rotates. A name built here, from an integer: nothing of the child's.
        return None, _touch_record(False, "died", seconds=ran.seconds, error=named(ended.touch))
    document, instead = _read_touch(out)
    if document is None:
        return None, _touch_record(False, "died", seconds=ran.seconds, error=instead)
    # `type(...) is int`, because `True` is an `int` and a flag is not a count.
    indexed = document["indexed"] if "indexed" in document and type(document["indexed"]) is int else None
    if "error" in document:
        if document["error"] == "NoChangedFiles":
            return None, _touch_record(False, "no_code", seconds=ran.seconds, indexed=indexed)
        return None, _touch_record(False, "died", seconds=ran.seconds, indexed=indexed, error=document["error"])
    if document["truncated"]:
        return None, _touch_record(False, "truncated", seconds=ran.seconds, indexed=indexed,
                                   cut=document["cut"] if "cut" in document else None)
    if not document["asked"]:
        return None, _touch_record(False, "no_code", seconds=ran.seconds, indexed=indexed)
    if not document["callers"]:
        return None, _touch_record(False, "no_callers", seconds=ran.seconds, indexed=indexed)
    boxes = set(document["callers"]) | {hit["file"] for hits in document["callers"].values() for hit in hits}
    # HOW MANY CHANGED FILES ARE REACHED, beside how many are in the picture: `_read_touch` has held it to a
    # number no smaller than the changed files drawn, or to absent — a document from before the key — which
    # is `None` here and never a guess.
    reached = document["reached"] if "reached" in document else None
    return document, _touch_record(True, None, seconds=ran.seconds, indexed=indexed, boxes=len(boxes),
                                   reached=reached)


def _settled_touch(stage, out: pathlib.Path) -> "tuple[dict | None, dict]":
    """What the touch step ended with: the document to hand the publisher, or `None`, and the record either way.

    WAITS FOR WHAT IS LEFT OF THE HANDLE'S DEADLINE AND NO LONGER (`Detached.ran`, counted from the start), which
    after an engine run is nothing. Called only by the ending that is about to post.

    NOTHING HERE MAY RAISE, FOR `_settled`'S PRICED REASON: this sits in front of the post, where an exception
    returns the delivery to `pending` and buys the review a second time. `_touch_outcome` raises nothing by
    construction and `_read_touch` guards the file; the `except` is for what neither foresaw, and it records the
    class so that a hole in them shows on the row.

    ONE JOURNAL LINE PER STEP THAT WAS STARTED AND READ, `_change_sentence`'s kind: the row says what happened to
    one review, and the journal is where a run of `late` is seen across many.
    """
    try:
        picture, record = _touch_outcome(stage.ran(), out)
    except Exception as exc:  # noqa: BLE001 - see above
        picture, record = None, _touch_record(False, "died", error=type(exc).__name__)
    print(f"diffox: touch picture drawn={record['drawn']} why_not={record['why_not']} "
          f"seconds={record['seconds']} indexed={record['indexed']} boxes={record['boxes']} "
          f"error={record['error'] if 'error' in record else '-'}", file=sys.stderr)
    return picture, record


def _record_touch(conn: Any, review_id: str, record: dict) -> None:
    """Put the touch picture's record on the review's row. A failure costs the record and never the review.

    `_record_change_line`'S TWIN, under the same savepoint and for the same reason: the statement that fails here
    is rolled back alone, and the settlement that follows still has a transaction to run in.
    """
    try:
        with conn.transaction():
            records.record_touch(conn, review_id, record)
    except Exception as exc:  # noqa: BLE001 - journalled; the row goes without the record
        print(f"diffox: {review_id}: the touch picture's record could not be stored "
              f"({type(exc).__name__}: {exc}) — the review goes on without it", file=sys.stderr)


def _record_titles(conn: Any, review_id: str, record: dict) -> None:
    """Put the title stage's record on the review's row. A failure costs the record and never the review.

    `_record_change_line`'S TWIN, under the same savepoint and for the same reason.
    """
    try:
        with conn.transaction():
            records.record_titles(conn, review_id, record)
    except Exception as exc:  # noqa: BLE001 - journalled; the row goes without the record
        print(f"diffox: {review_id}: the title stage's record could not be stored "
              f"({type(exc).__name__}: {exc}) — the review goes on without it", file=sys.stderr)


def _titles(diagnostics: list, lang: "str | None", *, bill: Bill,
            calls: "CallLog | None" = None, settings,
            anthropic_api_key: "str | None" = None,
            anthropic_backup_key: "str | None" = None,
            seat: "str | None" = None, capture_path=None,
            record: "dict | None" = None) -> dict:
    """`{short_id: title}` for the published findings, or `{}`. Raises nothing.

    `record`, WHEN GIVEN, IS FILLED WITH THE STAGE'S FUNNEL once a model was asked — the journal line's numbers and
    `stripped`, the labels taken off titles (`records.record_titles` puts it on the row). The return value stays the
    titles alone, because that is what both surfaces read; `fix_record` reaches the row the same way.

    ONE CALL FOR THE REVIEW, on the reader seat, after the engine — so the measured
    review is byte-identical with and without it (`comment/titles` says why the finder's
    schema was not touched). The claims are the ones the reader will see: the finder's own
    reader-language text from the capture where it wrote one, the engine's otherwise; the
    model is asked in the INSTALLATION's, so a Turkish reader gets a Turkish title above a
    Turkish claim without a second translation pass.

    THE LANGUAGE IS ASKED AGAIN AFTER THE FINDINGS ON EVERY REVIEW (`comment/titles.prompt`). It was asked only where the
    review's arm brought its own reader seat (`language_last`, from `arms.reader_seat_of(arm)`), until 2026-11-25: both arms
    left bring one, so the flag had one answer on every live review.

    `{}` IS THREE THINGS and the journal line tells them apart: the switch is off (no
    client built, nothing asked), no client could be built, or the model was asked and
    every title was refused. An empty dict at the call site is the same output for a
    very different amount of money, which is why each path prints.

    RAISES NOTHING, for the priced reason `_translations` records: this sits in front of
    the post, where an exception returns the delivery to `pending` and buys the review
    twice.
    """
    from diffox.comment.summary import _finding_rows  # noqa: PLC0415
    from diffox.comment.titles import titles_for  # noqa: PLC0415
    from diffox.llm.call_stage import stage as _stage  # noqa: PLC0415

    if not settings.finding_titles:
        print("diffox: titles off by the deployment switch; none asked for", file=sys.stderr)
        return {}
    # THE CLAIM THE READER WILL SEE, from the call that decides what the body shows
    # (`reader_language.from_capture`): the finder's own `claim_reader` when it wrote one, the
    # engine's English claim otherwise. A title written from the English while the body is the
    # finder's Turkish is two texts with nothing tying them together — 4 of 50 inline comments
    # described another defect. A row
    # the finder wrote no text for (a detector's) keeps the English here, and that English is
    # what its body is translated FROM (`_translate_what_the_finder_left`): one source, both.
    claims: dict = {}
    if capture_path is not None and lang and lang != "en":
        try:
            capture_rows, _ = _capture_rows(capture_path)
            claims = (reader_language.from_capture(capture_rows, lang) or {}).get("reader_claims") or {}
        except OSError as exc:
            print(f"diffox: titles from the English claims — the capture could not be read "
                  f"({type(exc).__name__})", file=sys.stderr)
    # BY `key` (`fingerprint.join_keys`), WHICH IS `id` WHERE ONE FINDING CARRIES IT: two findings sharing an id are
    # asked about separately and each title comes back to its own row, where the id would have handed both one.
    rows = [{"id": r["key"], "claim": claims.get(r["key"]) or r["claim"]}
            for r in _finding_rows(diagnostics or []) if r.get("key")]
    if not rows:
        return {}
    try:
        client, model = _mechanical_client(
            anthropic_api_key=anthropic_api_key,
            anthropic_backup_key=anthropic_backup_key,
            model=seat or settings.reader_model)
    except Exception as exc:  # noqa: BLE001 - a title may not cost a review
        print(f"diffox: no title client ({type(exc).__name__}: {exc})", file=sys.stderr)
        return {}
    try:
        with _stage("titles"):
            out = titles_for(rows, lang or "en", client=client, model=model)
    except Exception as exc:  # noqa: BLE001 - `titles_for` promises not to; belt and braces
        print(f"diffox: titles failed ({type(exc).__name__}: {exc})", file=sys.stderr)
        return {}
    # THE ROWS, WHETHER OR NOT THE BILL TOOK THE STAGE. `bill.add` is guarded by
    # `out.attempted` because an unpriced stage that never ran must leave no key; a row
    # that EXISTS was a call that was made, and those two are different questions.
    _take_stage_calls(calls, client, stage="titles", bill=bill)
    # BESIDE THE JOURNAL LINE AND FROM THE SAME OBJECT — see `_journal_translation` for
    # why the two readings share a neighbourhood. ONE CALL FOR THE REVIEW (this function's
    # docstring), so the count is 1.
    #
    # 🔴 ONLY WHEN A MODEL WAS ACTUALLY ASKED. `titles_for` sets `attempted` exactly then,
    # and it can come back False from a path that reached here — so an unconditional
    # `bill.add` wrote `{"dollars": null, "calls": 0}`, which the record reads as "the
    # stage ran and nobody could price it". That is the wrong one of the three states: an
    # ABSENT key is how a stage that did not run says so, and it is what the early returns
    # above (the switch was off, no client could be built) already leave behind.
    if out.attempted:
        bill.add("titles", out.dollars, 1)
    print(f"diffox: titles asked={len(rows)} titled={len(out.by_id)} "
          f"refused={len(out.refused)} invented={out.invented} "
          f"error={out.error_type or '-'} seconds={out.seconds} dollars={out.dollars}",
          file=sys.stderr)
    # WHAT WAS TAKEN OFF A TITLE BEFORE IT WAS CHECKED — a label naming a translation
    # (`gate.without_label`), the translation stage's journal line for the same thing.
    for fid, label in out.stripped.items():
        print(f"diffox: titles {fid}: label stripped — {label}", file=sys.stderr)
    # AND THE SAME NUMBERS FOR THE ROW, from the same object, ONLY WHEN A MODEL WAS ASKED: an absent record is
    # how a stage that asked nothing says so, the rule `bill.add` above keeps for the money.
    if record is not None and out.attempted:
        record.update({"asked": len(rows), "titled": len(out.by_id), "refused": len(out.refused),
                       "invented": out.invented, "stripped": dict(out.stripped)})
    return dict(out.by_id)


def _settled(stage):
    """A reader stage's payload, whether it was handed over settled or still in flight.

    `_inline_comments` accepts a payload as a dict, as `None`, or as the handle the
    handler starts before placement, and this is the one place the difference is resolved.

    🔴 AND THE GIVE-UP IS HERE, BECAUSE THIS IS WHAT SITS IN FRONT OF THE POST. This was
    a bare `.result()` with NO timeout at both call sites, so a stage that never came
    back held the customer's comment — and `MECHANICAL_TIMEOUT_MS` is not the bound a
    reader of this line would assume: httpx measures the gap BETWEEN received bytes, and
    recorded runs hold `ok` calls of 2994, 2774 and 2201 s made under a 600 s client. Each
    stage bounds its own batch (`comment/titles`, `translate/publish`, `fix/publish`);
    `READER_STAGE_DEADLINE_S` is the backstop for one whose own deadline did not fire.

    NOTHING ESCAPES A `Detached`, WHICH IS `fanout`'S PROMISE AND NOT A SOFTENING OF
    THIS ONE. Both stages already promise to raise nothing for a priced reason — an
    exception here returns the delivery to `pending` and buys the whole review a second
    time — and the death is on the record either way: `_journal_reader_death` writes it
    on the stage's own thread the moment it happens, naming the stage, the exception type
    and its message, which is what `test_the_reader_seat_is_its_own.py`
    pins. So a `None` from this function is never silent; which of the three endings it
    was is read from the journal, not from the value.

    ⚠️ THE `Future` BRANCH BELOW IS THE EXCEPTION AND SAYS SO. It is a bare `.result()`
    with no timeout and it DOES re-raise, so the paragraph above is about `Detached`
    only. It survives for one caller — `test_the_titles_are_wired.py` hands
    a real `Future` over — and it is unreachable from `review`, which builds only
    `Detached` handles. Claiming the give-up covered it would be the false docstring this
    change is otherwise removing.
    """
    if hasattr(stage, "ran"):
        ran = stage.ran()
        if ran.state == fanout.DONE:
            return ran.value
        if ran.state != fanout.RAISED:
            # 🔴 SAID OUT LOUD, because `None` is what an English installation and a
            # switched-off titler also answer. Without this line the record could not
            # tell "the stage had nothing to say" from "the stage never came back" —
            # the most expensive defect class in this repository. A death has already
            # printed its own line and does not get a second one.
            print(f"diffox: the {stage.name} did not answer within "
                  f"{READER_STAGE_DEADLINE_S}s; the comment goes without it",
                  file=sys.stderr)
        return None
    return stage.result() if hasattr(stage, "result") else stage


def console_url_for(public_url: str, installation_id: int) -> str:
    """The console page for one installation — the settings link both surfaces print.

    Derived here and nowhere else, from the same `public_url` the greeting uses, so the
    places that name the console cannot spell it two ways.
    """
    return f"{str(public_url).rstrip('/')}/console/i/{int(installation_id)}"


def limits_url_for(public_url: str, installation_id: int) -> str:
    """The console's Settings tab for one installation — where the daily and weekly caps and the
    per-pull-request ceiling are set, so what a row or a card about a cap or a pause links to (2026-10-11;
    they linked the console's front page and left the reader to find the tab)."""
    return f"{console_url_for(public_url, installation_id)}?tab=settings"


def key_url_for(public_url: str, installation_id: int) -> str:
    """The Settings tab's Anthropic key card — where an account's own key is checked and replaced, so what the pull
    request's note about a refused own key links to (`_key_refused`, 2026-11-25). Built on `limits_url_for`, as
    `repositories_url_for` is; the console turns `view=key` into the card's anchor (`console_settings.VIEW_ANCHORS`), so
    the worker never spells the card's id."""
    return f"{limits_url_for(public_url, installation_id)}&view=key"


def repositories_url_for(public_url: str, installation_id: int) -> str:
    """The Settings tab's Repositories view — where one repository's own review mode is set, so what the
    "automatic review is off" row of a repository in Manual mode links to. Built on `limits_url_for`, so
    the two cannot name the tab two ways. Ayarlar is one page since slice 7 of the design of 2026-11-14 and
    the console answers this view's address with a redirect to Depolar's card (`console_settings.VIEW_ANCHORS`),
    the address comments posted before then carry too."""
    return f"{limits_url_for(public_url, installation_id)}&view=repos"


def review_url_for(public_url: str, installation_id: int, review_id: str) -> str:
    """The console page for ONE review — the summary's "details" and "see them on the console" links
    (2026-10-08, the comment from scratch): the review's findings, the ones it held and why, what it
    charged and how long it took, and — in its "Review details" box — how it ran: the tier, the agents, the
    files read whole, the model calls, the verification (`console._review_details_card`). Built on
    `console_url_for`, so the two links cannot name the console two ways; the route is `console._review_page`'s."""
    return review_page_at(console_url_for(public_url, installation_id), review_id)


def review_page_at(console_url: str, review_id) -> str:
    """A review's page under an installation's console URL — the one spelling `review_url_for` uses."""
    import urllib.parse  # noqa: PLC0415 - the id is ours (hex); quoted anyway
    return f"{console_url}/r/{urllib.parse.quote(str(review_id), safe='')}"


def _inline_comments(diagnostics: list, payload: str, target, *, token: str,
                     suggest=None, translated=None,
                     lang: "str | None" = None, settings_url: "str | None" = None,
                     titles=None, bot_id: "int | None" = None, restored: "list | None" = None,
                     placed_at: "list | None" = None, on_file_at: "set | None" = None):
    """`(comments, placed_indexes)` — the findings that can live on their own lines, and
    the ones no line can carry, which live on their file (`placement.file_placement`): those with no
    line at all, and those whose line no hunk prints, in a file the diff touches.

    `on_file_at`, WHEN GIVEN, IS FILLED WITH THE POSITIONS OF THE PLACED FINDINGS WHOSE THREAD IS ON ITS FILE — new or
    already standing — a subset of the second element. The summary's row for one links to the FILE on the Files tab,
    where the thread is drawn, and not to a line that tab does not print (`summary._round_rows`).

    `restored`, WHEN GIVEN, IS FILLED WITH THE COMMENTS OF `comments` THAT RESTORE A BUTTON — an old finding's
    comment posted again on a fresh anchor (below) — the very dicts, not copies. A comment's own fields are what
    GitHub is sent, and a key added to tell them apart is a 422 for the whole batch (`subject_type`'s measurement in
    `post_inline_review`); the review block needs to tell them apart, because a restore moves no block
    (`block.plan`). `placed_at`, WHEN GIVEN, IS FILLED WITH `(comment, position in diagnostics)` for every comment of
    `comments`, for the same reason: a review block whose move GitHub refused draws the round's new findings as on no
    line (`handler._publish_in_block`), and only this function knows which position each comment came from.

    NOTHING IS DELETED AND NOTHING IS REPOSTED. `review-pr.yml` recorded what
    reconciliation cost: reviewdog removed the comment of a finding that stopped applying
    and took ten unharvested adjudications with it. A finding already commented on this
    pull request is skipped — and it still counts as PLACED, so the summary does not list
    it again either, unless its marker is one this review cannot resolve (below).

    THE DEDUPE KEY IS THE FINGERPRINT, not the text: the engine has real draw variance, so
    a re-review phrases the same defect differently and a body match would post a second
    comment for a finding the reader has already seen.

    🔴 AND THE SECOND ELEMENT IS A SET OF POSITIONS IN `diagnostics`, NOT OF SHORT IDS,
    BECAUSE THE ID IS NOT UNIQUE WITHIN ONE REVIEW. `learn/outcome.finding_fingerprint`
    hashes file + the FIRST content line of the anchor + category, so two findings on two
    `@Test` methods of one file in one category carry the same twelve hex characters —
    89 of 2200 stored reviews, 4.05%, over five repositories and five languages. The
    summary subtracts this set from its rows (`summary._render`'s `listed`), so a shared
    id subtracted the TWIN as well: the finding left the diff, left the findings section,
    and stayed in the verdict count — visible on no surface a reader reads. Positions are
    unique where ids are not: `_finding_rows` emits one row per diagnostic, in order, and
    skips none, so the index IS the row. The fingerprint itself is untouched — it is the
    cross-run join key the outcome store is addressed by.

    RAISES NOTHING. Every failure here — an unreadable payload, a listing GitHub refused —
    means the findings stay in the summary, which is the surface they had yesterday.

    🔴 `lang` BINDS THE CHROME, AND IT WAS THE OTHER HALF OF THE SAME DEFECT. Wiring
    `translated` below fixed the finding's TEXT; the badge, the suggestion label, the fold
    title and the verdict commands are `t()` calls with no language, which fall through
    `i18n.lang()` to the WORKER's own environment and then to `DEFAULT` — `tr`. An English
    installation read `bloklayan` and `Önerilen değişiklik` around an English sentence,
    and our own installation is `tr`, so both halves agreed FOR US AND ONLY FOR US. The
    coincidence is already recorded a hundred lines above, for the previous instance.

    BOUND AROUND THE RENDER, the way `summary.render` has bound it since that defect was
    first paid for. `PROOFREAD_LANG` is not the fix: one process-wide variable serving
    many tenants is what `i18n.for_tenant` exists to forbid.

    🔴 `translated` IS THE READER'S LANGUAGE AND IT WAS MISSING. The chrome around a
    finding comes from `i18n` and the finding's own text comes from the diagnostics, so
    an inline comment shipped a Turkish badge and a Turkish label around an ENGLISH
    claim. Reported from a live pull request on 2026-08-29.

    IT WAS NOT A COSMETIC SPLIT. Findings moved from the summary to their own diff hunks
    this week, so the translation this service pays about $0.0055 a finding for was being
    applied to the surface that now lists almost nothing, while the surface a reader
    actually reads stayed English. `None` means nobody put the question — every English
    installation — which is a different state from a translation that was attempted and
    failed, and `_finding_rows` keeps them apart.

    `suggest` TAKES THE PLACED IDS AND RETURNS `{short_id: replacement}`. It is called
    once, in the middle, and that position is the whole reason placement is decided in
    two passes: only a finding that got its own hunk can carry a ```suggestion``` block —
    a summary has no lines to apply one to — so handing it the placed ids is what stops a
    review paying to patch findings nobody can click. It is also allowed to fail: a
    synthesiser that raises costs the buttons and not the review, which on this path
    would be the delivery returning to `pending` and the whole review bought twice.
    """
    from diffox.comment.fingerprint import last_match, shared, short_id  # noqa: PLC0415
    from diffox.comment.inline import finding_comment, where_link  # noqa: PLC0415
    from diffox.comment.placement import (  # noqa: PLC0415
        covers, file_placement, placement, spans_from_hunks,
    )
    from diffox.comment.summary import _finding_rows  # noqa: PLC0415
    from diffox.context.diff import parse_diff  # noqa: PLC0415

    try:
        diff = (json.loads(payload) or {}).get("diff") or ""
        spans = spans_from_hunks(parse_diff(diff))
    except (ValueError, AttributeError, TypeError) as exc:
        print(f"diffox: no diff to place comments in ({type(exc).__name__}: {exc})",
              file=sys.stderr)
        return [], set()
    if not spans:
        return [], set()

    try:
        already = existing_inline(target, token=token, bot_id=bot_id)
    except Exception as exc:  # noqa: BLE001 - a failed listing must not cost the review
        print(f"diffox: could not read existing comments ({type(exc).__name__}: {exc})",
              file=sys.stderr)
        return [], set()

    # 🔴 WHICH IDS THIS REVIEW CANNOT TELL APART — ONE COUNT, AND BOTH GATES BELOW READ
    # IT. Two findings sharing a fingerprint are indistinguishable to everything the id
    # reaches: `suggestions_for(only=…)` filters capture rows by `fingerprint[:SHORT]` and
    # `by_id[fid] = replacement` keeps the LAST, so both are synthesised — paid for twice —
    # and one patch is then rendered into BOTH comments. "Commit suggestion" on A writes
    # B's code over A's lines, which is a defect the reader commits themselves.
    #
    # OVER EVERY DIAGNOSTIC AND NOT ONLY THE PLACEABLE ONES, because `only` reaches the
    # WHOLE capture: an unplaceable twin has a published row too, and its patch can be the
    # one `by_id` keeps for the placeable one's button. A gate and the value it selects
    # must search the same set.
    #
    # `None` IS NOT AN ID. A finding whose anchor text was empty carries no marker
    # (`harness/report._fingerprint12`), and counting those together would make every
    # markerless review look like a collision.
    #
    # AND THE TRANSLATION AND THE TITLE READ THE SAME SET (`fingerprint.shared`): `_finding_rows`
    # below gives a shared id neither, so the finding denied its twin's patch here is not
    # handed its twin's words there either.
    dupes = shared(d.get("message") or "" for d in diagnostics or [])
    if dupes:
        # THE JOURNAL IS THE WHOLE RECORD — this process writes no manifest, and a button
        # that is silently absent is byte-identical to a review nobody was eligible in.
        print(f"diffox: {len(dupes)} fingerprint collision(s) in this review "
              f"({', '.join(sorted(dupes))}) — no suggestion button for them",
              file=sys.stderr)

    # FIRST PASS: who gets a hunk. Nothing is rendered yet, because the renderer needs
    # the suggestions and the synthesiser needs to know who is being shown. Placement
    # reads the diagnostic's LOCATION and the marker in its RAW message (`last_match`
    # below), never the TRANSLATED text, which is why the translation is not needed
    # until the render below — and why it may still be in flight here (see `_settled`).
    # (This used to say "never its text", which `last_match` contradicts.)
    placeable: list = []
    placed: set = set()
    #: Findings whose standing comment has lost its anchor — ALL of them, and the
    #: `covers` gate below is deliberately downstream of this. Counting only the ones a
    #: button could be moved to would leave a dead button that no longer has a line to
    #: move to indistinguishable, in the journal, from a review that found nothing stale
    #: — which is the ambiguity the line exists to remove. Reported by this reviewer on
    #: its own pull request.
    stale_seen: set = set()
    #: 🔴 AND THE THIRD STATE IS THE THIRD COUNT. `Standing.stale is None` used to leave
    #: by the same `continue` as a live anchor, so a listing that could not answer for a
    #: single comment produced a journal byte-identical to a review that found nothing
    #: stale — the defect this file cites twice, committed one round after citing it.
    #: The journal line at the end of this function carries three counts — stale,
    #: unknown, moved — and "nothing to do" is that line not printing at all. (It said
    #: "the line below", which is this `set()` and not the journal at all.)
    unknown_seen: set = set()
    #: Findings that go up as a comment on their FILE: `(where, index, marker)`. Apart
    #: from `placeable` because nothing downstream of it applies — a file has no lines
    #: for a suggestion to replace, and no anchor for a push to take.
    on_files: list = []
    for index, diag in enumerate(diagnostics or []):
        loc = diag.get("location") or {}
        rng = (loc.get("range") or {})
        start = ((rng.get("start") or {}).get("line"))
        end = ((rng.get("end") or {}).get("line")) or start
        where = placement(loc.get("path") or "", start, end, spans)
        short = short_id(diag.get("message") or "")
        marker = last_match(diag.get("message") or "")
        if where is None:
            # 🔴 A FINDING WITH NO LINE STILL GETS A THREAD OF ITS OWN, ON ITS FILE. It
            # used to stop here and live in the summary alone: the review block said "2
            # findings" over one comment, and the other had
            # nothing to answer, resolve or react to — `findings.comment_id` stayed NULL,
            # so the outcome loop never heard about it. `placement.file_placement`
            # carries the count that made this worth a second rung.
            #
            # AND A FINDING WITH A LINE NO HUNK PRINTS TAKES THE SAME RUNG, in a file the diff touches.
            # It used to stay in the summary alone, on the reasoning that
            # a comment on the file trades the line away: that left it with no thread, no reaction, no outcome, no
            # place in the round's "N new findings", and — on the redrawn page — a second "Findings" section under
            # the first. The line is not traded away: the comment OPENS WITH A LINK TO IT at the reviewed commit
            # (`inline.where_link`). What it cannot carry is a suggestion — a button needs a line of the diff — so
            # it never reaches `placeable`, and its fix stays prose.
            #
            # AND ONLY ONE THAT CAN BE RECOGNISED NEXT TIME. The marker is the whole
            # dedupe key, so a markerless comment would be posted again by every review
            # of the pull request — and a tool that floods a pull request gets muted.
            on_file = file_placement(loc.get("path") or "", spans)
            if on_file is None or not marker:
                continue
            if marker in already:
                # ITS COMMENT IS ALREADY ON SCREEN — the rule below, and the same
                # exception to it: an id this review cannot resolve is listed instead.
                if short not in dupes:
                    placed.add(index)
                    if on_file_at is not None:
                        on_file_at.add(index)
                continue
            placed.add(index)
            if on_file_at is not None:
                on_file_at.add(index)
            on_files.append((on_file, index, marker))
            continue
        if marker and marker in already:
            # ITS COMMENT IS ALREADY ON SCREEN, so the summary must not list it a second
            # time — the docstring's rule, and it is kept.
            #
            # 🔴 UNLESS THE MARKER IS SHARED, and that is the whole of the second defect.
            # `already` holds MARKERS, so a finding that merely shares one with a
            # previously commented twin reads as "already commented" while the comment on
            # screen is about the OTHER finding. Subtracting it too left it on no surface
            # at all: not on the diff, not in the findings section, and still counted in
            # the verdict line. An id this review cannot resolve is listed instead.
            if short in dupes:
                continue
            placed.add(index)
            # 🔴 A STANDING COMMENT IS NOT A STANDING BUTTON, and this `continue` is what
            # kept the two from ever being told apart. A push that rewrites the anchored
            # line takes the anchor with it: GitHub goes on rendering the ```suggestion```
            # block as a "Suggested change" diff, because it is markdown, and removes
            # "Commit suggestion" — so the dedupe answered "is a comment on screen" for
            # the question "is an action on screen". Measured once: the button lived
            # fifty-five minutes, and nothing was ever going to bring it back.
            #
            # THE COMMENT IS NOT REPOSTED, THE BUTTON IS MOVED. Nothing is deleted and the
            # stale thread keeps its reactions; what goes out is a fresh anchor for a
            # finding THIS review still produces, on a line it still covers — the three
            # conditions, and the third is `covers`. Whether it may actually be posted is
            # settled at the render below, where a restore that has no patch is dropped.
            # `is not True`, NOT falsiness: `Standing.stale` has a third state for a
            # listing that could not answer, and an unknown anchor is not a dead one —
            # but it is not a silent one either.
            if already[marker].stale is None:
                unknown_seen.add(index)
                continue
            if already[marker].stale is not True:
                continue
            stale_seen.add(index)
            if not covers(where, start, end):
                continue
            placeable.append((where, index, marker, short, True, True))
            continue
        placed.add(index)
        placeable.append((where, index, marker, short, covers(where, start, end), False))

    suggestions: dict = {}
    # 🔴 ONE SET ANSWERS BOTH QUESTIONS — who is PAID for, and who is SHOWN a button.
    # They used to be two: `wanted` gated the spend and `fits` gated the render, and
    # `fits` is TRUE for the loser of a range conflict. So a synthesiser that answered
    # for an id nobody asked about put both buttons back on overlapping lines, which is
    # the whole defect the conflict rule exists to close. Declared out here because the
    # render below reads it whether or not a synthesiser ran.
    wanted: set = set()
    if suggest is not None and placeable:
        try:
            # ONLY THE ANCHORS A SUGGESTION CAN BE APPLIED TO. A collapsed
            # range keeps its comment and loses its button — see
            # `placement.covers` — and paying to patch one would be paying
            # for a button that cannot be drawn.
            #
            # 🔴 AND ONLY ONE BUTTON PER RANGE. A suggestion REPLACES the lines it is
            # anchored to, so two on overlapping lines cannot both be pressed: the
            # second is applied to a file the first already rewrote. Measured over the
            # 73 findings this reviewer published on its own pull requests — four
            # anchors carried more than one finding and TWO of them offered two buttons,
            # with neither comment saying the other existed.
            #
            # THE FIRST ONE WINS because `diagnostics` arrives ranked, so first is the
            # finding the ranker decided a reader should act on. The losers keep their
            # comment: they are not duplicates and may well be right, they just lose an
            # action that could not be taken safely. Refusing them also means not paying
            # to synthesise a patch nobody can apply.
            granted: list = []
            for where, _, _, short, fits, _restore in placeable:
                if not fits:
                    continue
                # 🔴 AND NOT AN ID THIS REVIEW CANNOT RESOLVE. Refused BEFORE the overlap
                # rule, because the collision defeats that rule too: the loser `continue`s
                # before `wanted.add`, but the WINNER has already put the shared id in the
                # set, so the one button that survives carries whichever patch `by_id`
                # kept. One button, still the wrong one. Nothing is added, so the
                # synthesiser is never asked about it and the double spend goes too.
                if short in dupes:
                    continue
                end = where.get("line")
                start = where.get("start_line", end)
                if any(path == where.get("path") and not (end < lo or start > hi)
                       for path, lo, hi in granted):
                    continue
                granted.append((where.get("path"), start, end))
                wanted.add(short)
            suggestions = (suggest(wanted) or {}) if wanted else {}
        except Exception as exc:  # noqa: BLE001 - buttons are not worth a second review
            print(f"diffox: no suggestions this review "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)

    # THE TRANSLATION IS NEEDED NOW AND NOT BEFORE: this is the first read of a
    # finding's TEXT. THE SAME THREE ARGUMENTS THE SUMMARY BUILDS ITS ROWS WITH. Two
    # renderers reading one shape is the whole reason `_finding_rows` is shared; two
    # CALLERS passing it different arguments puts the drift back one level down.
    _tr = _settled(translated) or {}
    _attempted = _tr.get("translation_attempted")
    # `titles` IS A DICT, `None`, OR THE FUTURE the handler started beside the
    # translator; settled here, after the synthesiser, for the same reason `translated`
    # is: the three calls overlap and this is where all three are needed.
    _titles = _settled(titles) or {}
    rows = _finding_rows(diagnostics or [], _tr.get("translations"),
                         attempted=set(_attempted) if _attempted is not None else None,
                         titles=_titles)
    comments: list = []
    moved = 0
    with i18n.speaking(lang):
        for where, index, marker, short, _fits, restore in placeable:
            # `short in wanted`, NOT `fits`: `wanted` is already the subset of the
            # fitting anchors that may carry a button, so asking it is asking both
            # questions at once.
            patch = suggestions.get(short) if short in wanted else None
            if restore:
                # 🔴 A RESTORE WITHOUT A PATCH IS A DUPLICATE AND NOTHING ELSE. The
                # finding's text is already on screen in the stale thread, so a second
                # copy of it with no button buys the reader nothing and spends the one
                # budget this bot cannot earn back — `CLAUDE.md`: a tool that floods a
                # pull request gets muted, and a muted tool's recall is worth nothing.
                # Reached three ways, all of them real: the range lost an overlap, the
                # id collided inside this review, or the synthesiser came back empty.
                if not patch:
                    continue
                moved += 1
            comments.append({**where,
                             "body": finding_comment(
                                 rows[index], marker=marker, suggestion=patch,
                                 settings_url=settings_url)})
            if restore and restored is not None:
                restored.append(comments[-1])
            if placed_at is not None:
                placed_at.append((comments[-1], index))
        # THE SAME BODY, WITH NO BUTTON TO OFFER: the fix stays the prose it is wherever
        # there is no button (`finding_comment`'s own rule).
        for where, index, marker in on_files:
            comments.append({**where,
                             "body": finding_comment(
                                 rows[index], marker=marker,
                                 settings_url=settings_url,
                                 # ONLY A FINDING THAT NAMES A LINE HAS ONE TO LINK TO.
                                 line_link=(where_link(rows[index], target.repo, target.head_sha)
                                            if rows[index].get("line") else None))})
            if placed_at is not None:
                placed_at.append((comments[-1], index))
    # THE JOURNAL IS THE WHOLE RECORD — this process writes no manifest, and a button that
    # silently stayed dead is byte-identical to a review that found nothing stale. THREE
    # NUMBERS, because they differ on purpose: how many findings met a dead anchor, how
    # many met one this listing could not answer for — NOT could not PLACE, which is a
    # different mechanism two hundred lines up and the one an operator would go read; every
    # index counted here got its placement — and how many buttons actually moved.
    # A stale anchor nobody could patch is left exactly where it is — and counted anyway.
    # FINDING(S), NOT COMMENT(S): these are indices into `diagnostics`, and two findings
    # sharing one fingerprint share the one standing comment the marker names — so
    # "comments" was a count of something the set does not hold.
    if stale_seen or unknown_seen:
        print(f"diffox: {len(stale_seen)} finding(s) on a stale standing comment, "
              f"{len(unknown_seen)} the listing could not answer for, "
              f"{moved} button(s) moved to a new anchor", file=sys.stderr)
    return comments, placed


#: THE BACKSTOP FOR A READER STAGE WHOSE OWN DEADLINE DID NOT FIRE — the wall clock
#: `_settled` gives up on, and the last thing standing between a stage that never returns
#: and the customer's comment.
#:
#: 🔴 THERE WAS NO SUCH CLOCK AT ALL. `_settled` called `.result()` with no timeout at
#: both sites, in front of the post, and the titler had no batch deadline of its own
#: either. Each stage now bounds its own batch — `translate/publish.DEADLINE_S` 90 s,
#: `fix/publish.DEADLINE_S` 45 s, `comment/titles.DEADLINE_S` 45 s — and this number is
#: strictly larger than every one of them ON PURPOSE: at or below the largest it would
#: stop being a backstop and start cutting a translation that `translate_fields` is
#: entitled to spend its 90 s on. `test_the_reader_stages_have_a_deadline.py` asserts that
#: relationship against the three constants rather than pinning a number here.
#:
#: 120 s, which is a POLICY like `daily_review_cap` and not a measurement: the stage
#: deadlines are what the normal case is sized from, and this is what a broken one costs.
READER_STAGE_DEADLINE_S = 120.0


#: How long ONE READ on the reader-facing path may go without a byte. NOT a wall clock,
#: and the difference is measured: `openrouter.py`'s own comment records that a bare float
#: sets httpx's four timeouts alike and `read` measures the gap BETWEEN received bytes, so
#: a slow-but-streaming answer never trips it — recorded runs hold `ok` calls of 2994, 2774
#: and 2201 s made under a 600 s client. What bounds the wall clock is the stage's batch
#: deadline (`translate/publish.DEADLINE_S`, `fix/publish.DEADLINE_S`,
#: `comment/titles.DEADLINE_S`) and, behind it, `READER_STAGE_DEADLINE_S`.
#:
#: 🔴 THE PRODUCTION REGRESSION OF 2026-08-29. `GeminiClient`'s default is 600 000 ms and
#: its own comment says why: a lens at `effort=high` legitimately runs for minutes on a
#: large diff. The stages THIS client serves are different — translation, titles and patch
#: synthesis sit between a review finishing and its comment being posted, with a reader
#: waiting — and each bounds its BATCH with a deadline that only stops STARTING calls, on
#: the deliberate reasoning that cutting one in flight spends the money and throws the
#: answer away. A composed `deadline + 600s` was the sentence this comment used to carry;
#: it described a ceiling nothing enforced, because 600 s is a gap and not an elapsed
#: budget. The wall clock is bounded where the giving-up happens, and nowhere else.
#:
#: Measured: the six hosted reviews before patch synthesis shipped took 29-54 s. The first
#: one after it had not posted after 27 minutes.
#:
#: 25 s, against a measured 5.13 s per translated finding — five times the observed cost
#: of a call, which is a ceiling on the pathological case and not a budget for the normal
#: one. It is a POLICY like `daily_review_cap`, not a measurement: what it is worth is
#: readable from the funnel's own `elapsed=` in the journal, and it should be revisited
#: from there rather than from taste.
MECHANICAL_TIMEOUT_MS = 25_000

#: The reasoning effort the READER seat runs at — the effort it was measured at
#: (`Settings.reader_model`'s table: `google/gemini-3.8-flash @low`, 10.1 s median and
#: 35.7 s max per call against a 45-60 s deadline), and NOT the engine's dial.
#:
#: 🔴 IT USED TO FOLLOW `Config.effort` WITHOUT SAYING SO. `_mechanical_client` builds its
#: client from `Config()`, and translation, titles and patch synthesis pass no effort of
#: their own, so every reader call ran at whatever the ENGINE ran at. That was harmless
#: while both were `low`; on 2026-09-27 the engine moved to `high` with the folded finder,
#: and the reader stages would have followed it into a thinking budget none of them was
#: measured under, behind a deadline a reader waits on. The engine's arms never ran these
#: stages, so nothing measured that move.
READER_EFFORT = "low"


def _review_body(posted: int, sha: "str | None", lang: "str | None" = None) -> str:
    """The one line the inline review block is headed by: the commit it reviewed and how many findings it carries —
    "`8126e9f` · 2 bulgu yazıldı". WRITTEN ONCE, AND NOTHING EVER REWRITES IT.

    🔴 IT WAS HEADLESS. The summary is a TIMELINE comment and these findings are a
    REVIEW; GitHub orders the timeline by time, so anything posted in the ~100 seconds
    between them slides in between — another review bot's comment does, every time — and
    the second block arrived as a bare "diffox reviewed" above a list of diff comments.

    🔴 A FACT, NOT A VERDICT (2026-10-14). From 2026-10-08 this line
    was the summary's own heading — "🔴 **1 bloklayan · 1 minör** · merge etmeden önce okumaya değer", one derivation
    for two surfaces so that "is there a problem" had one answer. But a verdict is true of its round only: the next
    push made the block's heading the stalest line on the page, so a later round rewrote every earlier block to
    "⏪ `sha` için önceki inceleme" — and a reader three blocks in could not tell which
    comment had been written after which. Another review bot writes a block only
    for a round with findings and never edits an earlier one. So the block says what stays true for good — which
    commit, how many findings were posted — and the summary, the one comment rewritten in place, is where the
    verdict lives. The coupling to `summary.verdict_head` ended with it; blocks rewritten before that day keep the
    line they were given.

    `posted` IS THE COUNT OF COMMENTS THIS BLOCK CARRIES, one per finding (`_inline_comments`), and not this round's
    findings: one already on screen is not posted again, and a block naming it would count a comment it does not
    show. `sha` is the head the comments are anchored to. A POINTER or a button back to the summary stays cut, for
    the reason it always was: a second wording, and a comment id this function is never handed.
    """
    # BOUND, for `_inline_comments`' reason: `t` is bound like every other string on this surface, and an unbound
    # call reads the worker's environment.
    with i18n.speaking(lang):
        return i18n.t("s.review_posted", sha=md_code(str(sha or "")[:7], limit=40), n=int(posted))


def _page_review_body(posted: int, lang: "str | None" = None) -> str:
    """`_review_body` for the redrawn comment (spec 2026-11-02, R3): "**2 yeni bulgu**" — the same fact, in
    `_review_body`'s argument and for its reasons, the count first because the summary above it is where "how many are
    open" is answered. NO COMMIT IN IT: the review itself is anchored to one (`commit_id`) and
    the page's last line names it. A function of its own rather than a flag on that one: its parameters are pinned as the proof
    that a review's heading has no way to point at the summary."""
    with i18n.speaking(lang):
        return i18n.t("g.review_body", n=int(posted))


def _record_inline_ids(conn, review_id: str, target, *, token: str, bot_id: int) -> int:
    """Name the inline comment each finding got. Answers how many rows were written.

    🔴 A REACTION BELONGS TO A COMMENT, so a finding whose comment cannot be named is a
    finding nobody can ever ask about. This is the line that makes per-finding 👍/👎
    possible at all — and it was listed as "structurally impossible" until inline comments
    shipped, because one comment carrying N findings has nothing to count a click against.

    THE IDS ARE READ BACK RATHER THAN RETURNED. `post_inline_review` answers with the
    REVIEW's ids (number and node id); GitHub does not put the individual comment ids in that
    response. So they come from `/pulls/{pr}/comments`, which is the listing the dedupe
    already reads and already handles pages of.

    EVERY MARKER IN THE LISTING IS OFFERED, not only the ones this review posted, and the
    scoping is `record_finding_comment_ids`' `(review_id, fingerprint)` key. A re-review
    that found a defect it had already commented on posts nothing — the dedupe skips it —
    but its finding row is real and the reader's reaction on the STANDING comment is
    feedback about it. Leaving that row NULL would record "never placed inline" about a
    finding that is on screen.

    ⚠️ SO TWO ROWS CAN CARRY ONE `comment_id`, and anything aggregating reactions must
    count distinct comments rather than summing rows. That is a property of the record and
    not a defect in it: one comment received one click, and both reviews are entitled to
    know about it.

    RAISES NOTHING. It runs after the summary is posted, where an exception returns the
    delivery to `pending` and buys the whole review a second time. Ids are worth a journal
    line, never that.
    """
    # 🔴 AT RUNTIME, BECAUSE `bot_id: int` IS NOT A GUARD. An annotation Python does not
    # check is a promise the next caller can break by passing `None` — and `None` here
    # means the listing is read author-blind, so a stranger's comment wearing our public
    # marker becomes a finding's record and every later reaction is filed onto the wrong
    # finding. Raised HERE and not at one call site: this is the invariant of the write,
    # and both callers already turn an exception from it into a journal line rather than
    # a lost review. The type annotation had replaced an earlier runtime guard.
    if bot_id is None:
        raise ValueError(
            "a comment id may not be recorded from a listing we cannot attribute: "
            "`bot_id` is how our own comments are told from a stranger's paste")
    try:
        found = existing_inline(target, token=token, bot_id=bot_id)
    except Exception as exc:  # noqa: BLE001 - ids are not worth a second paid review
        print(f"diffox: inline comment ids not recorded "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        return 0
    if not found:
        # SAID, because with an author check this is now a state the record cannot tell
        # from "no finding got a comment": a listing whose marker rows are all somebody
        # else's leaves every `comment_id` NULL and the thumbs loop blind to the review.
        #
        # NAMED BY `review_id` AND NOT BY THE TARGET, which this path deliberately does
        # not read — `test_nothing_listed_writes_nothing` hands a bare `object()` to say
        # so, and it went red the moment this line asked for `target.repo`.
        print(f"diffox: inline ids: no comment of ours carries a marker for review "
              f"{review_id}", file=sys.stderr)
        return 0
    # 🔴 THE LIVE COMMENT, NOT THE FIRST ONE. A restored button means one fingerprint now
    # has two comments, and a reaction can only be read from the one still on the diff.
    # `existing_inline` is where that choice is made — see `Standing` — and this is where
    # it is unwrapped; hanging the row on the dead comment would restore the button and
    # cut the outcome loop in the same change.
    return records.record_finding_comment_ids(
        conn, review_id, {marker: standing.id for marker, standing in found.items()})


def _mechanical_client(*, anthropic_api_key: "str | None" = None,
                       anthropic_backup_key: "str | None" = None, model: str):
    """`(client, model)` on the seat named, for the two stages a reader waits behind.

    🔴 THE SEAT IS AN ARGUMENT, NOT A DEFAULT. This used to fall back to
    `Config().mechanical_model` when no model was passed, which is the engine's seat: K1
    grounding, reanchor and dedup run on it, so it is chosen for the measured review and
    not for a reader waiting under a 45 s deadline with `retries=0`. The two callers now
    hand over `Settings.reader_model`, and a caller that forgets gets a `TypeError` here
    rather than a quietly different seat — the startup gate in `_deps` demands the key
    for that seat by name, and a fallback would have let the gate and the picker search
    two different sets.

    ONE PLACE, because translation and patch synthesis were building the same client for
    the same reason and a second hand-written derivation is the duplication CLAUDE.md
    calls the defect. Both want `retries=0`: a reader is waiting behind either call, and
    a retry here is the comment arriving later.

    WHICH CLIENT IS `llm/reader_seat.route`'s ANSWER, the predicate the startup gate asks too
    (`_reader_model`, in the settings module), so a seat this builds is a seat the service agreed to start with —
    and it has one answer: Anthropic's own API, direct, with no other company behind it;
    the backup key behind the first is Anthropic's too. A `claude-`
    seat was the vendor's API first and the gateway, pinned to
    Anthropic, once after a raised call, and a gateway or a Gemini id was a seat of its own; the privacy page names
    Anthropic alone, so this builds no other client and holds no other company's key. `route` PICKS THE SEAT AND
    NOTHING ELSE: the key is checked where the client is built — a seat handed no key is refused below — so an
    accepted seat is a seat SOME process can build, not every process.

    RAISES, and the callers are the ones that may not: what a missing key means differs
    between them. A translation that could not be attempted owes the reader
    `x.untranslated`; a patch that could not be attempted owes nothing but a journal
    line.

    🔴 AND ITS READ GAP IS FAR BELOW A LENS'S, WHICH IS NOT THE SAME AS BEING BOUNDED.
    This line used to read "it is bounded far below a lens", and it was false in the one
    way that mattered: `MECHANICAL_TIMEOUT_MS` is httpx's per-read gap and never fires on
    an answer that keeps streaming. What bounds the wall clock is the batch deadline each
    stage carries and `READER_STAGE_DEADLINE_S` behind it. See both constants.
    """
    import anthropic  # noqa: PLC0415

    from diffox.config import Config  # noqa: PLC0415
    from diffox.llm import reader_seat  # noqa: PLC0415
    from diffox.llm.client import LLMClient  # noqa: PLC0415
    from diffox.llm.envfile import MissingKeyError  # noqa: PLC0415

    # THE READER'S OWN EFFORT (`READER_EFFORT`), never the engine's: the client answers
    # every call that names none from its config, and none of the reader stages names one.
    cfg = dataclasses.replace(Config(), effort=READER_EFFORT)
    seat = model
    # 🔴 A SEAT THIS CANNOT SERVE IS REFUSED BY NAME, NOT HANDED TO A CLIENT THAT WOULD
    # REFUSE IT LATER. This named `GeminiClient` outright once, and the moment the seat
    # moved to another vendor it raised on every hosted review while BOTH callers caught
    # and continued: the suggestion button and the translations gone together, one stderr
    # line each. Every caller still reads a raise here as "no client", and the seat is
    # `reader_seat.route`'s to accept — the predicate the startup gate refuses by.
    if reader_seat.route(seat) != reader_seat.ANTHROPIC:
        raise ValueError(f"no client in diffox serves {seat!r} as the reader seat "
                         f"(llm/reader_seat.route): the reader seat is Anthropic's, direct")
    # 🔴 A MISSING KEY IS REFUSED HERE, BECAUSE THE SDK DOES NOT REFUSE IT. `Anthropic(api_key=None)`
    # builds without complaint, then reaches for the host's own credentials — the environment, a
    # profile chain — or fails every call when the request is built. The stage reads this raise as
    # "no client". This comment used to say the SDK refused; the branch's whole review ran it. The
    # startup gate demands `ANTHROPIC_API_KEY` for a `claude-` reader seat, so on a worker this path is
    # closed.
    if not anthropic_api_key:
        raise MissingKeyError(
            f"ANTHROPIC_API_KEY was not handed to the reader seat, and {seat!r} is an Anthropic "
            f"model: the client is not built on whatever credential the host happens to hold")
    # NO RETRY, AND THE READER'S READ GAP: a retry is the reader waiting twice. The stage's deadline
    # bounds the WAIT and not the call — `fanout` never cuts a call in flight — so a call that fails
    # after the stage stopped waiting is paid and unread, as every abandoned reader call already is.
    # The gateway call that used to be the second try is gone with the fallback (2026-10-23).
    #
    # THE SEAT IS THE MODEL A CALL THAT NAMES NONE ASKS FOR: `LLMClient` answers it from
    # `config.finder_model`, and the engine's is a gateway id Anthropic's API does not serve.
    #
    # AND THE BACKUP KEY, ON THE SAME BOUNDS, LOOKED AT ONLY ONCE THE KEY ABOVE IS IN HAND.
    # The one call this client ever
    # sends after a failed one: a call the first key's ORGANIZATION refused, once more on the second
    # key, after which the worker stays there (`llm/client.fails_over`). A refusal generated nothing,
    # so that is not the reader paying twice. Still Anthropic's API and nobody else's, so the privacy
    # page stands. With no `max_retries`, an ordinary 429 reaches the client at once and moves the
    # worker too.
    bounds = dict(timeout=MECHANICAL_TIMEOUT_MS / 1000.0, max_retries=0)
    backup = anthropic.Anthropic(api_key=anthropic_backup_key, **bounds) if anthropic_backup_key else None
    return LLMClient(dataclasses.replace(cfg, finder_model=seat),
                     client=anthropic.Anthropic(api_key=anthropic_api_key, **bounds), backup=backup), seat


def _file_at_head(clone, sha: str):
    """`path -> text` of a file at `sha` in the review's clone, or `None` when git will not give it (gone, too large,
    a timeout): the suggestion gate's reader (`fix.publish.suggestions_for`'s `head_text`). Raises nothing — a file
    nobody can read keeps its button."""
    def read(path: str) -> "str | None":
        try:
            done = subprocess.run(["git", "-C", str(clone), "show", f"{sha}:{path}"], capture_output=True,
                                  timeout=10, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        if done.returncode != 0 or len(done.stdout) > 2_000_000:
            return None
        return done.stdout.decode("utf-8", "replace")
    return read


def _suggester(capture_path, *, bill: Bill, calls: "CallLog | None" = None, settings,
               anthropic_api_key: "str | None" = None,
               anthropic_backup_key: "str | None" = None,
               record: "dict | None" = None, seat: "str | None" = None, head_text=None):
    """A callable `placed_ids -> {short_id: replacement}`, or `None` when switched off.

    `head_text` reads a file at the reviewed head for the gate that withholds a button whose code would not run
    (`fix.publish.suggestions_for`; `_file_at_head` builds it).

    `None` IS NOT AN EMPTY SYNTHESISER. With the kill switch off a review must not read
    the capture, build a client or ask a model, and the call site has to be able to see
    that — an empty dict from a function that did all three is the same output for a very
    different amount of money.

    THE FUNNEL GOES TO THE JOURNAL, because this process writes no manifest and an empty
    result is byte-identical for a review whose findings were all unanchored, a client
    that could not be built, and a gate that refused everything. That ambiguity is the
    most expensive defect class in this repository.

    RAISES NOTHING for the same priced reason as `_translations`: it sits in front of the
    post, where an exception returns the delivery to `pending` and buys the review twice.
    """
    if not settings.suggest_fixes:
        return None

    def _keep(offered, reasons) -> None:
        # THE JOURNAL OUTLIVES NOTHING. `record` is the caller's dict and the caller
        # writes it onto the findings, so "why did this one get no button" survives the
        # process that answered it — which the printed funnel below never did.
        if record is not None:
            record["offered"] = sorted(offered)
            record["reasons"] = dict(reasons)

    def _suggest(placed: set) -> dict:
        from diffox.fix import publish as fix_publish  # noqa: PLC0415
        from diffox.llm.call_stage import stage as _stage  # noqa: PLC0415

        try:
            rows, _ = _capture_rows(capture_path)
        except OSError as exc:
            print(f"diffox: no capture to build suggestions from — {exc}",
                  file=sys.stderr)
            _keep((), {rid: f"the capture could not be read ({type(exc).__name__})"
                       for rid in placed})
            return {}
        try:
            client, model = _mechanical_client(
                anthropic_api_key=anthropic_api_key,
                anthropic_backup_key=anthropic_backup_key,
                model=seat or settings.reader_model)
        except Exception as exc:  # noqa: BLE001 - buttons are not worth a second review
            print(f"diffox: no patch client ({type(exc).__name__}: {exc})",
                  file=sys.stderr)
            _keep((), {rid: f"no patch client could be built ({type(exc).__name__})"
                       for rid in placed})
            return {}
        # BEFORE THE BATCH, so no row can fall between the client's list and this one:
        # a call the deadline abandons appends to it minutes later (`LateLedger`).
        try:
            if calls is not None and calls.late is not None:
                # ONE READ: the check and the value are one resolved value (`CLAUDE.md`).
                # `hasattr` then `client.usage` read it twice, and `hasattr` turned an
                # `AttributeError` raised INSIDE a property into a silent skip.
                client.usage = LateLedger(client.usage)
        except Exception as exc:  # noqa: BLE001 - a late row is not worth a second review
            # IN FRONT OF THE POST, where a raise sends the delivery back to `pending` and
            # buys the whole review again. What is lost is the late rows;
            # the buttons and the review stand.
            print(f"diffox: the suggestion client's ledger cannot keep late rows "
                  f"({type(exc).__name__}: {exc}); a call the deadline abandons will "
                  f"not reach llm_calls", file=sys.stderr)
        with _stage("suggestions"):
            out = fix_publish.suggestions_for(rows, client=client, model=model,
                                              only=placed, head_text=head_text)
        _take_stage_calls(calls, client, stage="suggestions", bill=bill)
        # BESIDE THE JOURNAL LINE AND FROM THE SAME OBJECT — see `_journal_translation`.
        # `attempted` is the number of calls that reached a client, which is the count this
        # funnel already publishes.
        #
        # 🔴 ONLY WHEN ONE WAS ATTEMPTED, for `_titles`' reason. `suggestions_for` answers
        # `attempted=0, dollars=None` for a review where nothing was eligible — every
        # finding unanchored, which is an ordinary outcome — and billing that wrote "ran,
        # unpriceable" about a stage that made no call. The two early returns above (no
        # capture, no client) already leave no key, and this is the third such path.
        if out.attempted:
            bill.add("suggestions", out.dollars, out.attempted)
        # `dollars=None` PRINTS AS `None`, WHICH IS THE POINT. A journal line that showed
        # `0.0` for a run whose price could not be read would put "this was free" in the
        # record for a stage that was paid for — the absent-key-as-value defect, in the
        # one field an operator would use to price the feature.
        print(f"diffox: suggestions eligible={out.eligible} attempted={out.attempted} "
              f"offered={len(out.by_id)} refused={out.refused} "
              # BESIDE `refused` AND NOT INSIDE IT. The two were one number until
              # 2026-09-12, when production showed declines ending nearly a quarter of the
              # findings while no other gate refusal reached the top ten reasons — so the
              # line an operator reads fastest was naming the rarer event. See
              # `publish.Suggestions.declined`.
              f"declined={out.declined} broken={out.broken} errored={out.errored} "
              f"seconds={out.seconds} elapsed={out.elapsed_s} dollars={out.dollars} "
              # THE TYPES, WHICH ARE NOT YET THE CAUSES — see the line below. The comment
              # that stood here claimed this map WAS the causes, and it was written next
              # to the very map that refutes it: `RuntimeError` is raised at three
              # different places in the gateway client alone, so a type name narrows a
              # failure to "one of three" and a dial is still not something to turn on it.
              f"errors={out.errors or '{}'}", file=sys.stderr)
        # 🔴 AND THE MESSAGE, one example per type. Found 2026-08-31, the night the
        # shipped seat moved to `z-ai/glm-5.3-flash`: every hosted review logged
        # `errored=4 ... errors={'RuntimeError': 1}` and quietly published without a
        # single suggestion button. The text of those four failures existed — `Patch.error`
        # holds it — and was dropped HERE, one frame from the journal, so the defect could
        # not be diagnosed from production at all. This process writes no manifest; this
        # line is the whole record.
        for _type, _example in (out.examples or {}).items():
            print(f"diffox: suggestion {_type} — {_example}", file=sys.stderr)
        _keep(out.by_id, out.reasons)
        return out.by_id

    return _suggest


def _translations(capture_path, lang, *, bill: Bill, calls: "CallLog | None" = None,
                  model: str,
                  anthropic_api_key: "str | None" = None,
                  anthropic_backup_key: "str | None" = None) -> "dict | None":
    """The review's findings in the installation's language, or None.

    THE LANGUAGE IS ASKED AGAIN AFTER THE FINDINGS ON EVERY REVIEW (`translate/publish.translations_for`), as the titler
    asks it (`_titles` says why the flag that chose went).

    NOTHING HERE MAY RAISE. It sits directly in front of `post`, where an exception
    returns the delivery to `pending` and the second attempt does not yet hit the
    already-reviewed guard — so the repository is cloned, prepared and reviewed again,
    paid for a second time, and the third attempt posts nothing at all.

    `retries=0` AND THE BATCH DEADLINE, for the reason `translate/publish` records: a
    reader is waiting behind this call, and the client's own timeout is 600s.
    """
    if not lang or lang == "en":
        return None
    try:
        rows, unreadable = _capture_rows(capture_path)
    except OSError as exc:
        print(f"diffox: no capture to translate — {exc}", file=sys.stderr)
        return None
    # 🔴 THE FINDER'S OWN TEXT FIRST, AND IT COSTS NOTHING. When the capture carries
    # reader-language fields the finder wrote them in the call this review already paid
    # for, so there is no wave of calls to make and no deadline for a reader to wait
    # behind — the model path exists for text that does not exist yet. The switch reads
    # the ARTIFACT and not the settings: a review older than the flag, or one whose finder
    # was never asked, carries no such field, and that has to stay distinguishable from a
    # review that asked and got nothing.
    #
    # 🔴 AND THE SWITCH IS PER REVIEW WHILE THE TEXT IS PER ROW. A finding no model wrote
    # (a detector's) carries no reader field on a review whose finder wrote them all, so
    # this path still sends exactly those rows to the model —
    # `_translate_what_the_finder_left`, which has the journal line that bought it.
    #
    # ITS OWN JOURNAL LINE, because its endings are its own. `_journal_translation`
    # prints `errored` by name and that cannot happen here — no call is made — so a
    # shared line would print a number that can only be zero and a set of endings that
    # do not match this path's. See `comment/reader_language` for the whole argument.
    #
    # 🔴 `refused` WAS ON THAT LIST AND THE REASON GIVEN WAS FALSE. "No gate runs over
    # text nobody re-wrote" stood here, and a review published `kontrol\x000fcnden` to a
    # reader: the gate refuses a class of BYTES, which arrive however the text was
    # produced, so `refused` is an ending on this path too. What was actually its own
    # was the vocabulary, not the absence of a gate.
    #
    # 🔴 AND NOTHING PUBLISHED IS THIS PATH'S TO ANSWER, because a `False` from the switch
    # IS a path. The switch asks about published rows, so a review whose floor held every
    # finding — or a clean diff — answered False and went to the model: a client built to
    # translate an empty population, `_journal_translation(None)` silent, and the record's
    # `funnel: None`, the same bytes as a reader stage that died. The held rows kept such a
    # review here until they left the payload with the fold (2026-09-23); the final review
    # of that change ran one through both trees.
    if (not reader_language.has_published(rows)
            or reader_language.carries_reader_language(rows)):
        out = reader_language.from_capture(rows, lang)
        # 🔴 AND WHEN IT ANSWERS `None` THE JOURNAL STILL SPEAKS. `None` is the payload
        # contract — the comment layer does not read a payload of zeros, and the stage
        # this replaces answered the same way — but two different facts reach it: an
        # English installation (handled above) and a Turkish review with no finding in
        # front of this reader. Journalling nothing made those byte-identical in the
        # record, which is this repository's most expensive defect class. The line below
        # is where they separate.
        # `unreadable=` BECAUSE "EMPTY" IS A CLAIM ABOUT THE ROWS THAT PARSED: a capture whose
        # lines did not may not read as a review with nothing to show.
        if out is None:
            print(f"diffox: reader language lang={lang} from=finder "
                  f"population=empty rows={len(rows)} unreadable={unreadable} "
                  f"calls=0 dollars=0.0", file=sys.stderr)
        if out is not None:
            # EVERY ENDING ON THE LINE, because each is a different repair and a funnel
            # whose numbers do not sum is the record nobody can act on.
            #
            # 🔴 DERIVED FROM THE FUNNEL, NOT SPELLED KEY BY KEY. This was a hand-written
            # f-string with a comment making exactly the promise above, and reading by
            # name only caught the HALF that a key disappearing is loud. When `refused`
            # was added to both populations the line kept printing and stopped summing:
            # `held_asked=1` beside `held_written=0 held_missing=0 held_no_id=0`. So the
            # endings come off the payload and a seventh one lands here by construction —
            # `CLAUDE.md`: a number must not be hard-coded when it can be derived.
            endings = " ".join(
                f"{'published_asked' if key == 'asked' else key}={value}"
                for key, value in out["funnel"].items())
            print(f"diffox: reader language lang={out['lang']} from=finder "
                  f"{endings} calls=0 dollars=0.0", file=sys.stderr)
            out = _translate_what_the_finder_left(
                out, rows, lang, bill=bill, calls=calls, model=model,
                anthropic_api_key=anthropic_api_key, anthropic_backup_key=anthropic_backup_key)
        return out
    return _model_translations(rows, lang, only=None, bill=bill, calls=calls, model=model,
                               anthropic_api_key=anthropic_api_key,
                               anthropic_backup_key=anthropic_backup_key)


def _translate_what_the_finder_left(out: dict, rows: list, lang: str, *, bill: Bill,
                                    calls: "CallLog | None", model: str,
                                    anthropic_api_key: "str | None",
                                    anthropic_backup_key: "str | None") -> dict:
    """The finder's payload, with the rows it wrote no reader text for translated by the model.

    🔴 ONE PATH PER REVIEW LEFT EVERY DETECTOR'S FINDING IN ENGLISH. `_translations` takes
    the free path when ANY published row carries the finder's reader text, and a finding
    no model wrote — the lens engine's detectors (`hunt/deterministic`, `hunt/line_rules`,
    deleted on 2026-11-24), the credential scan — never carries any, so each one ended `missing` with no call made
    for it. On a Turkish installation, seven `x-frame-options-invalid` findings:

        reader language lang=tr from=finder published_asked=8 written=1 missing=7 ... calls=0

    `only` HOLDS THOSE ROWS' KEYS AND NOTHING ELSE (`fingerprint.capture_keys`), so the model is neither asked
    about nor paid for a finding already in the reader's words.

    ONE PAYLOAD, TWO FUNNELS. `funnel` stays the free path's and still sums to its own
    `asked`; the model path's endings, in its own vocabulary, ride under `fallback` and
    reach the record beside it (`_FUNNEL_FIELDS`). No `fallback` key is a review that left
    the model nothing; `fallback: None` is one that did and has no measurement of what
    came back — two facts one absent key would have made the same bytes.

    RAISES NOTHING, for `_translations`' priced reason. Whatever fails here leaves those
    rows as they were — English, still in `translation_attempted`, so the reader gets
    `x.untranslated` — and the journal says why.
    """
    try:
        # NOT `refused`: the finder answered there and the gate refused its bytes, a repair
        # upstream (`comment/reader_language`) — paying a second call to cover a mangling
        # draw is a decision nobody has measured.
        # AND NOT A KEY THAT ALREADY CARRIES A MESSAGE: six characters shared with a written
        # row would put that row under `only` too, and translate the finder's text again.
        # `missing_ids` ARE KEYS (`fingerprint.capture_keys`): a detector row sharing an id with a
        # finder's written row has its own, so it is asked about alone and gets its own words,
        # where the id would have shown it its neighbour's.
        wanted = {key for key in out["missing_ids"] if key not in out["translations"]}
        if not wanted:
            return out
        print(f"diffox: reader language lang={lang} from=finder fallback=model "
              f"rows={len(wanted)}: the finder wrote no reader text for them",
              file=sys.stderr)
        fallback = _model_translations(
            rows, lang, only=wanted, bill=bill, calls=calls, model=model,
            anthropic_api_key=anthropic_api_key, anthropic_backup_key=anthropic_backup_key)
        if fallback is None:
            # Unreachable while `wanted` holds keys of published, anchored rows — and a
            # `None` reads downstream as "nobody asked", so it is said instead.
            print(f"diffox: reader language fallback matched no row of {sorted(wanted)}; "
                  f"they stay in English", file=sys.stderr)
            return {**out, "fallback": None}
        return {
            **out,
            # THE FINDER'S MESSAGE WINS A KEY BOTH HOLD, which `wanted` already prevents.
            "translations": {**fallback["translations"], **out["translations"]},
            # ALREADY A SUPERSET: the free list names every anchored row, the missing ones
            # included — that is what gave them their `x.untranslated`, and it still does
            # for any row the model did not answer.
            "translation_attempted": out["translation_attempted"] + [
                fid for fid in fallback["translation_attempted"]
                if fid not in out["translation_attempted"]],
            # THE FREE PATH'S MEASURED ZERO PLUS THE MODEL'S FIGURE, and `None` stays
            # `None`: a total with an unpriced part is not a total.
            "dollars": (None if fallback["dollars"] is None
                        else out["dollars"] + fallback["dollars"]),
            "calls": None if fallback["calls"] is None else out["calls"] + fallback["calls"],
            "fallback": fallback["funnel"],
        }
    except Exception as exc:  # noqa: BLE001 - a translation may not cost a review
        print(f"diffox: reader language fallback failed ({type(exc).__name__}: {exc}); "
              f"the rows the finder left stay in English", file=sys.stderr)
        return {**out, "fallback": None}


def _model_translations(rows: list, lang: str, *, only: "set | None", bill: Bill,
                        calls: "CallLog | None", model: str,
                        anthropic_api_key: "str | None",
                        anthropic_backup_key: "str | None") -> "dict | None":
    """The model path: the reader seat's client, `translations_for` over `rows` (narrowed
    to `only`), and the bill and journal line for what that cost.

    ONE COPY FOR ITS TWO CALLERS — a review whose finder wrote no reader text, and the rows
    a finder's review left without any (`_translate_what_the_finder_left`). Written twice,
    the client, the stage context and the bill are three things to drift.
    RAISES NOTHING, for `_translations`' reason.
    """
    from diffox.llm.call_stage import stage as _stage  # noqa: PLC0415

    try:
        # 🔴 NO THINKING FOR A TRANSLATION was the decision — a translation needs none
        # — and it was a dial only the gateway's
        # clients read: `{"enabled": False}` took this stage's reasoning to exactly zero
        # there (`llm/openrouter.py`'s measured table). The reader seat is Anthropic's alone
        # since 2026-10-23, and the client has an "off" (`think=False` sends
        # `thinking: {"type": "disabled"}`, `llm/client._base_kwargs`) — but this call does
        # not use it, on purpose: the first pass is byte-identical to what it has always been
        # (`test_a_translation_that_fell_short_is_asked_again.py`), because
        # a changed first request made the Turkish measurably more dictionary-like in blind
        # reads. So what this seat holds of that decision is the reader's own effort,
        # `READER_EFFORT` — the dial every reader call runs at, and the one the direct half
        # translated at since 2026-10-06.
        # The work here is not reasoning: the finding has already been argued, and what it
        # must keep is checked afterwards by a gate that does not care how it was produced.
        # `x.untranslated` and the refusal reasons in the funnel are where it will show if
        # this is wrong.
        client, model = _mechanical_client(anthropic_api_key=anthropic_api_key,
                                           anthropic_backup_key=anthropic_backup_key, model=model)
    except Exception as exc:  # noqa: BLE001 - a translation may not cost a review
        # 🔴 NOT `None`, WHICH IS THE STATE THAT MEANS "NOBODY ASKED". A client we could
        # not build is a translation we could not ATTEMPT, and the comment owes the
        # reader `x.untranslated` for it — the distinction an earlier fix exists for, which this
        # function reintroduced one layer above the fix. `translations_for` is handed the
        # `None` so the payload's shape stays derived in ONE place; building it here
        # would be the same derivation written twice.
        print(f"diffox: no translation client ({type(exc).__name__}: {exc})",
              file=sys.stderr)
        return _journal_translation(translations_for(rows, lang, client=None, only=only),
                                    bill, attempted=False)
    with _stage("translation"):
        payload = translations_for(rows, lang, client=client, model=model, only=only)
    _take_stage_calls(calls, client, stage="translation", bill=bill)
    return _journal_translation(payload, bill, attempted=True)


#: The counts a reader-language funnel contributes to the durable record — and NOTHING
#: ELSE off that payload. `translations` carries the reader's finding text, which `records`
#: keeps for no published finding: a copy under `usage` would outlive the text the
#: findings table wipes, so the retention promise would be broken by the observability
#: fix. `dollars` and `calls` are left out for the other rule — the
#: `Bill` is the one author of what a review cost, and a second copy here is the duplicate
#: derivation that comes to disagree.
#:
#: `fallback` IS ITS OWN KEY: the model path's funnel over the rows the finder left without
#: reader text (`_translate_what_the_finder_left`), in that path's vocabulary — so `funnel`
#: still sums to its own `asked`, and "the model was never asked" (absent) stays apart from
#: "it was asked and nothing was measured" (`None`).
_FUNNEL_FIELDS = ("from", "lang", "funnel", "fallback")


def _record_reader_language(conn, review_id: str, out: "dict | None", *,
                            lang: "str | None") -> None:
    """Put the reader-language funnel on the review's row, not just in the journal.

    🔴 THE ONLY COPY USED TO DIE WITH THE UNIT. `_translations` prints every ending it
    counted and nothing else kept them, so the question a reader asks about the `†` on
    their pull request — was the finder's Turkish missing, or did the gate refuse it —
    could not be answered from anything on disk once the journal rotated. `CLAUDE.md`: a
    governance record must outlive the process that wrote it.

    🔴 IT DOES NOT SWALLOW, AND THE SWALLOW IT USED TO DO BOUGHT NOTHING. This caught
    `Exception` and printed, on the priced argument every stage in front of `post` makes:
    an exception returns the delivery to `pending`, the second attempt misses the
    already-reviewed guard, and the review is bought twice. The argument is real and it
    does not apply HERE:
    `records.settle_price` runs on the LINE AFTER this call, in the same transaction, and
    raises `ReviewRowMissing` on exactly the same condition. So a missing row failed the
    delivery one line later anyway, and a database error had already poisoned the
    transaction that `settle_price` needs — the catch delayed the failure by one statement
    and lost the reason for it. `CLAUDE.md`: an absorbed error must reach the caller.

    A narrower catch and a returned flag were the alternatives; the adjacency is what
    makes neither necessary.

    🔴 AND WRITING NOTHING MADE FOUR FACTS ONE ABSENT KEY. This returned early for every
    falsy `out`, so `usage->'reader_language' IS NULL` was true of an ENGLISH installation
    and of a Turkish review whose reader stage died on its deadline alike — the
    record-of-the-wrong-thing class, arriving inside the change that exists to close it.

    THE AXIS THAT IS AVAILABLE HERE IS WHETHER THE QUESTION WAS PUT, and `lang` is what
    answers it. An English installation asked nothing — an absent key is the honest record
    for that, and it is the same third state `summary` already reads as "nobody put the
    question" from `translation_attempted is None`. A reader-language installation DID ask,
    so the row says so even when nothing came back: `funnel: None`, which is `CLAUDE.md`'s
    own spelling of a measurement nobody took.

    ⚠️ WHAT IS STILL NOT SEPARATED, and the reviewer's suggested `unmeasured` /
    `not_applicable` pair would not have separated it either: WHICH of the three non-English
    endings this was — an unreadable capture, a population with no finding in front of this
    reader, or a stage that died. All three arrive here as the same falsy `out`.
    `_translations` tells them apart on its own journal line (`population=empty`); making
    that durable needs the payload to carry the reason, which is a change to the contract
    the summary reads and not to this function.
    """
    if not out or "funnel" not in out:
        if i18n.reader_language(lang) is None:
            return
        records.record_reader_language(
            conn, review_id, {"lang": lang, "funnel": None})
        return
    records.record_reader_language(
        conn, review_id,
        # `in` AND NOT `.get(key)`: a key the producer did not write must be ABSENT
        # from the record rather than present and null, which is the difference
        # between "this stage reported nothing" and "nobody counted them".
        {key: out[key] for key in _FUNNEL_FIELDS if key in out},
    )


def _journal_translation(out: "dict | None", bill: Bill, *,
                         attempted: bool) -> "dict | None":
    """🔴 THE STAGE USED TO PRINT ONLY WHEN IT BROKE.

    Two lines above this one, both on failure. Everywhere else it was silent — so a
    Turkish installation whose findings ALL came back in English (the gate refuses a
    translation that mangled an identifier, and refusing every one is a normal outcome)
    left a journal byte-identical to a run where the reader got perfect Turkish. That is
    the record-of-the-wrong-thing defect, and the sibling stage in this file already
    answers it: `_suggester` prints its whole funnel on one line.

    `None` STAYS SILENT, and it is narrower than it was. An English installation returns
    before any of this, and a review with nothing published is answered on the free path
    with its own `population=empty` line (`_translations`, since 2026-09-23) — so what still
    reaches here as `None` is the model path over published rows none of which carries a
    fingerprint, which `translations_for` cannot key a translation to.
    """
    if out is None:
        return None
    # 🔴 THE GUARD IS FOR WHAT A JOURNAL LINE COSTS HERE, NOT FOR A KEY WE EXPECT TO BE
    # MISSING. Every key below is read BY NAME — a default would turn a rename into a
    # silently-halved bill, which is what this whole change is fixing one file down. But
    # this function sits in front of `post`, where an exception returns the delivery to
    # `pending` and the second attempt does not hit the already-reviewed guard: the
    # repository is cloned, prepared and REVIEWED AGAIN, paid for twice, and the third
    # attempt posts nothing. A line in a log may not be able to buy that.
    #
    # So the read stays strict and the failure stays LOUD — it prints rather than passes.
    # Caught by a test whose stubbed `translations_for` returned the old payload shape,
    # which is exactly the drift this can survive and a review may not.
    #
    # `dollars=None` PRINTS AS `None` FOR THE REASON `_suggester` RECORDS: a `0.0` for a
    # stage that was paid for puts "this was free" in the one field an operator would use
    # to price the feature.
    # THE BILL AND THE JOURNAL LINE, FROM THE SAME TWO KEYS AND IN THE SAME GUARD. The
    # cost of this stage existed in the journal and nowhere else for as long as the stage
    # has: deriving it a second time at the call site is exactly how the two would come to
    # disagree. If the payload is unreadable both are lost together and the failure is
    # loud, which is a better record than a bill quietly filled from a default.
    #
    # 🔴 AND ONLY WHEN A CALL WAS ATTEMPTED, for `_titles`' and `_suggester`' reason. No
    # client could be built means no call was made, and `translations_for` answers that
    # with a MEASURED `{"dollars": 0.0, "calls": 0}` — true of the batch, and false as a
    # record of a stage: an absent key is how a stage that did not run says so. It also
    # made `Bill.total()` non-`None`, so a review whose `usage.json` was unreadable and
    # whose translation client failed priced as `2026-09b/normal` at `dollars = 0`
    # instead of NULL with the `/unmeasured` tag — a measured zero for a review nobody
    # could measure. The JOURNAL LINE STILL PRINTS: the stage was asked for and its
    # funnel is the record of what came back.
    try:
        if attempted:
            bill.add("translation", out["dollars"], out["calls"])
        # 🔴 AND WHY — WHICH THIS LINE ONCE DID NOT SAY. `attempted=6 translated=5` was
        # the whole record of a Turkish installation meeting an English finding: five
        # endings — the gate refused a literal, the model returned no text, the call
        # raised, the batch's deadline was spent before or during it — and one number
        # about all of them. The sibling stage's funnel is the shape being copied, names
        # included, because two funnels with two vocabularies is a second thing to learn
        # before reading a line.
        #
        # 🔴 ONE POPULATION PER LINE, AND EACH LINE'S COUNTS SUM TO ITS OWN DENOMINATOR.
        # The first version printed a funnel over published AND held rows beside an
        # `attempted` that counted only the published ones, so `attempted=1 translated=1
        # refused=1` was a line nobody could reconcile.
        #
        # NO `or` ON A KEY READ BY NAME. An empty dict already prints as `{}`, so the
        # default that stood here bought nothing and read as the banned pattern — and if
        # the key were ever absent, the strict read below is what must fire.
        # 🔴 ALL FOUR NUMBERS FROM THE FUNNEL, so they cannot fail to sum. `attempted`
        # and `translated` were `len(translation_attempted)` and `len(translations)`, and
        # those two count different things: the second is a dict keyed on the SHORT
        # fingerprint, so two findings sharing six characters of hash printed
        # `attempted=2 translated=1 refused=0 errored=0`.
        funnel = out["funnel"]
        # 🔴 AND `translations` IS STILL READ BY NAME. Building the line from the funnel
        # alone took the last strict read off that key, so a payload that renamed or lost
        # it journalled CLEAN and failed later on the comment surface — where
        # `_finding_rows` reads it with `.get` and a missing key is simply no
        # translations. The loud line in front of the post is the thing that was removed.
        #
        # AND THE READ IS AN ASSERTION RATHER THAN A `_ =`. The two counts CAN disagree:
        # `translations` is keyed on the SHORT fingerprint and the funnel counts findings,
        # so two findings sharing six characters of hash are counted twice by the funnel
        # and land in ONE dict entry — one of them about to be shown the other's text.
        # That is a fact worth a line of its own.
        delivered = len(out["translations"])
        # 🔴 THE REPAIR PATH'S COUNTS ARE ON THIS LINE AND NOT A LINE OF THEIR OWN: its calls are in `calls=` and
        # nothing there would say they were repairs, so a review whose bill grew on a first answer that fell short
        # would read the same as one whose first answers were fine — and a second line on every review is what
        # `tests/translate/test_the_repair_path_is_counted_in_the_funnel.py` refuses. FIELDS AND COUNTS ONLY, no
        # model text (`fields/calls`). `None` is a batch that never got an answer to repair, which is not "0 repaired".
        _repair = funnel["repair"]
        _repair_said = ("repair=None" if _repair is None else
                        f"repair=(relocated={_repair['relocated']} "
                        f"repaired={_repair['repaired']}/{_repair['repair_calls']}calls "
                        f"last_resort={_repair['last_resort']}/{_repair['last_resort_calls']}calls "
                        f"still_refused={_repair['still_refused']} errors={_repair['errors']})")
        print(f"diffox: translation lang={out['lang']} "
              f"attempted={funnel['asked']} translated={funnel['translated']} "
              f"refused={funnel['refused']} errored={funnel['errored']} "
              f"calls={out['calls']} dollars={out['dollars']} "
              f"errors={funnel['errors']} {_repair_said}", file=sys.stderr)
        # 🔴 AND THE TWO DIRECTIONS ARE TWO DIFFERENT FACTS. A single `!=` printed the
        # collision diagnosis for both, so a payload carrying MORE messages than findings
        # translated was reported as a shared short id — the mislabelling this funnel
        # just finished removing from the word `refused`, back one line down.
        if delivered < funnel["translated"]:
            print(f"diffox: translation {funnel['translated']} finding(s) translated but "
                  f"the payload carries {delivered} message(s): two findings share a "
                  f"short id and one is about to be shown the other's text",
                  file=sys.stderr)
        elif delivered > funnel["translated"]:
            # NOT A COLLISION AND NOT DIAGNOSED HERE: the payload holds messages the
            # funnel never counted, which is the assembly and the funnel disagreeing.
            # Named rather than explained, because nothing here knows which is right.
            print(f"diffox: translation payload carries {delivered} message(s) for "
                  f"{funnel['translated']} translated finding(s): the assembled messages "
                  f"and the funnel disagree", file=sys.stderr)
        # 🔴 THE TYPES ARE NOT THE CAUSES — `_suggester` records the night that cost it.
        # One example message per type, which is what a type name cannot say on its own.
        for _type, _example in funnel["examples"].items():
            print(f"diffox: translation {_type} — {_example}", file=sys.stderr)
        # AND THE ONE A READER IS ACTUALLY LOOKING AT. A count is a number nobody can
        # act on; the sentence names its KIND and then the field and the literal,
        # which is the difference between loosening a gate and finding out the seat
        # renamed a symbol. Only failed findings get a line, so a clean review still
        # prints one.
        for _fid, _why in funnel["reasons"].items():
            print(f"diffox: translation {_fid}: {_why}", file=sys.stderr)
        # AND WHAT WAS TAKEN OFF AN ANSWER BEFORE IT WAS JUDGED — a label naming the
        # translation ("Türkçe çeviri:", `gate.without_label`), which one review published as the
        # first words of two findings. Read BY NAME like every key above.
        for _fid, _label in funnel["stripped"].items():
            print(f"diffox: translation {_fid}: label stripped — {_label}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - a journal line may not cost a review
        print(f"diffox: translation payload unreadable "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
    return out


def _journal_the_engines_backup_calls(target, usage) -> None:
    """One journal line for a review whose ENGINE sent Anthropic calls on the backup key, read
    off the usage report's `anthropic_keys` (`harness/cli._anthropic_keys`). Silent otherwise.

    🔴 THE ENGINE'S OWN LINE NEVER REACHES THE JOURNAL. `llm/client._KeyChoice` journals the
    switch where it happens, and for the engine that is a subprocess whose stderr `_run`
    captures and reads for its sentinels alone — so on the box an engine that failed over said
    so to nobody. A reader-seat switch happens in THIS process and journals itself. The engine
    is a process per review, so this line comes once per review that used the backup, for as
    long as the first key's organization refuses.

    RAISES NOTHING: it sits in front of the post, where an exception returns the delivery to
    `pending` and buys the review twice. A count that is not a whole number is one nobody took
    and is skipped, `_engine_calls`' rule."""
    from diffox.llm.envfile import ANTHROPIC_KEYS  # noqa: PLC0415

    keys = usage["anthropic_keys"] if isinstance(usage, dict) and "anthropic_keys" in usage else None
    if not isinstance(keys, dict):
        return
    counts = {name: n for name, n in keys.items() if isinstance(n, int) and not isinstance(n, bool)}
    backup = ANTHROPIC_KEYS[1]
    if backup not in counts or not counts[backup]:
        return
    print(f"diffox: {target.repo}#{target.pr}: the engine sent {counts[backup]} of its "
          f"{sum(counts.values())} Anthropic call(s) on {backup}, the backup key — "
          f"{ANTHROPIC_KEYS[0]}'s organization refused", file=sys.stderr)


def _engine_calls(usage) -> "int | None":
    """How many model calls the engine made, or `None` when the artifact does not say.

    `usage["calls"]` is `len(rows)` in `harness/cli.py` — one row per call the engine's
    clients actually made — and `by_stage`'s own per-stage counts sum to the same number.
    The top-level field is the direct reading and the sum is the fallback for an artifact
    written before it existed.

    🔴 `None` AND NEVER `0`. An artifact that names no count is a count nobody took; a
    zero there says the engine made no calls, which is what a dead pipeline looks like and
    is the confusion this repository names as its most expensive defect class. Read with
    `in`, for the same reason.
    """
    if not isinstance(usage, dict):
        return None
    # 🔴 THE TYPE IS CHECKED AND NOT ASSUMED. This artifact is written by a SUBPROCESS and
    # read back from a file, so a truncated or half-written `usage.json` can put a string
    # or a null under `calls` — and `int` on that raises three frames inside the region
    # the `finally` protects, turning an unreadable count into a review that cannot be
    # settled. A value that is not a whole number is a count nobody took, which is `None`.
    # `bool` is excluded because `True` is an `int` in Python and would bill one call.
    if "calls" in usage and isinstance(usage["calls"], int) \
            and not isinstance(usage["calls"], bool):
        return usage["calls"]
    if "by_stage" in usage and isinstance(usage["by_stage"], dict):
        counts = [agg["calls"] for agg in usage["by_stage"].values()
                  if isinstance(agg, dict) and isinstance(agg.get("calls"), int)
                  and not isinstance(agg.get("calls"), bool)]
        return sum(counts) if counts else None
    return None


def _keep_findings(conn, review_id: str, path) -> None:
    """Load the review's capture rows into `findings`.

    🔴 THIS IS THE ONLY DURABLE RECORD OF WHAT A REVIEW SAID. `--capture` writes the
    fingerprinted rows into the clone, and the clone is `rmtree`d in `review`'s `finally`
    — so until this existed, every hosted review wrote its findings to disk and destroyed
    them seconds later. Found on 2026-08-27 by counting rows: 22 reviews, $3.556 paid,
    and `select count(*) from findings` answering 0. The table had been designed, its
    insertion order argued for at length in `schema.sql`, and never once written to.

    What that cost is not the prose — the prose is deliberately not stored — but the JOIN.
    `outcomes` files a verdict against a fingerprint; with no finding carrying that
    fingerprint, a `/fp` says "somebody called something a false positive" and can never
    say WHAT. The outcome loop's left-hand side was missing in production.

    A FAILURE HERE DOES NOT FAIL THE DELIVERY, and that is a deliberate ranking rather
    than an oversight. By the time this runs the review has been paid for, its cost is
    recorded, and the customer's comment is about to post; raising would send the
    delivery back to `pending` to buy all three again for an asset that is OURS. So the
    reason goes to the journal, and the durable record is the disagreement between two
    independently written columns: `reviews.funnel` says how many findings the run
    produced, and `findings` says how many were kept. Zero rows under a non-zero funnel
    is a load that failed; zero under a zero funnel is a clean diff. Neither can be
    mistaken for the other, which is the property `CLAUDE.md` asks of a record.
    """
    try:
        rows = _capture_rows(path)
    except OSError as exc:
        print(f"diffox: no capture for {review_id} — {exc}", file=sys.stderr)
        return
    kept, unparseable = rows
    if unparseable:
        # NOT silent, and not fatal: `learn/capture.py` appends, and a crash mid-write
        # leaves exactly one stump. Dropping the whole file over one bad line would throw
        # away the rows that ARE readable.
        print(f"diffox: {unparseable} unreadable capture line(s) for {review_id}",
              file=sys.stderr)
    carried = sum(1 for row in kept if records.without_nul(row) != row)
    if carried:
        print(f"diffox: {carried} finding(s) for {review_id} carried a NUL byte; stripped "
              f"before the record", file=sys.stderr)
    # 🔴 A SAVEPOINT, AND NOT ONLY A `try`. The docstring above promised that a failure
    # here does not fail the delivery, and the code under it caught `OSError` from the
    # capture file and nothing from the insert — so a NUL byte in one finding's text
    # raised `DataError` out of here, in front of the post,
    # and bought the whole review twice. A bare `except` would not have been enough
    # either: a statement that fails inside a transaction leaves the connection refusing
    # every statement after it ("current transaction is aborted"), and the settlement
    # and the delivery's own row are written on this connection next. The savepoint
    # rolls the failed insert back and leaves the rest of the review's transaction alive.
    try:
        with conn.transaction():
            records.record_findings(conn, review_id, kept)
    except Exception as exc:  # noqa: BLE001 - the docstring's promise, kept
        print(f"diffox: findings for {review_id} not kept ({type(exc).__name__}: {exc}); "
              f"the funnel still says how many there were", file=sys.stderr)


def _keep_rows(conn, review_id: str, rows: list, delivery_id: "str | None",
              delivery_attempt: "int | None", *, what: str, survives: str) -> None:
    """THE SAVEPOINT-AND-SWALLOW CORE `_keep_calls` and `_keep_stage_calls` share.

    🔴 THE SAME OPERATION WAS BEING WRITTEN BY HAND TWICE: read some rows, insert them
    under a savepoint, absorb a failure into the journal, never fail the delivery for it.
    `CLAUDE.md` names that duplication as the defect rather than the symptom — two copies
    of one derivation are two things that can drift, and the one a reader trusts least is
    the one that rots. What differs between the two callers is only WHERE the rows come
    from (a JSONL path the engine wrote versus a `CallLog` the handler's own stages
    filled) and what to call them in the one line an operator reads; both are parameters,
    not the derivation.

    A SAVEPOINT, AND NOT ONLY A `try` — the lesson `_keep_findings` paid for on
    2026-09-06. A statement that fails inside a transaction leaves the connection
    refusing every statement after it, and the settlement and the delivery's own row are
    written on this connection next. `conn.transaction()` rolls the failed insert back
    and leaves the review's transaction alive.

    A FAILURE HERE DOES NOT FAIL THE DELIVERY. Both callers run after the review has been
    paid for and its comment is about to post, so raising would send the delivery back to
    `pending` to buy all of it again for an asset that is OURS.

    `delivery_attempt` IS PASSED BY BOTH CALLERS AND IS WHAT SEPARATES A RE-RUN. The
    permitted second run is a retry of the SAME delivery — `delivery_id` is
    `webhook_deliveries`' primary key and does not move, only `attempts` does — so
    without it two whole sets of rows sit under one `(review_id, delivery_id)` and a
    reader summing them counts both runs as one. `schema.sql` carries the argument beside
    the column.

    `what` NAMES THE SOURCE IN THE JOURNAL LINE, on purpose: an operator reading "not
    kept" has to tell the engine's own ledger (`_keep_calls`, a JSONL path row count)
    apart from the handler's own stages (`_keep_stage_calls`, a `CallLog`) — the two point
    at different causes and different code paths, and one shared sentence would erase
    that distinction the same way a shared function must not erase the insert itself.

    🔴 `survives` NAMES THE DURABLE COUNTER, FOR THE SAME REASON AND ONE MORE. The
    trailing clause used to be hard-coded as `usage->'calls' still says how many there
    were` for BOTH callers — true of `_keep_calls`' rows (the engine's own top-level
    counter, written by `harness/cli.py`) and wrong about `_keep_stage_calls`' (there is
    no such key for a handler stage; the counter that survives a failed insert is the
    PER-STAGE `usage->'stages'->'<stage>'->'calls'`, written by `Bill.as_usage()` through
    `settle_price`). A shared sentence there pointed an operator at a field that does not
    exist for the failure they were reading about — the same defect `what` exists to
    prevent, just one clause further along the same line.
    """
    try:
        with conn.transaction():
            records.record_calls(conn, review_id, rows, delivery_id=delivery_id,
                                 delivery_attempt=delivery_attempt)
    except Exception as exc:  # noqa: BLE001 - the docstring's promise, kept
        print(f"diffox: {what} for {review_id} not kept "
              f"({type(exc).__name__}: {exc}); {survives}", file=sys.stderr)


def _keep_calls(conn, review_id: str, delivery_id: str, path, *,
                delivery_attempt: "int | None" = None) -> None:
    """Load the engine's per-attempt ledger into `llm_calls`.

    THE DISAGREEMENT IS THE RECORD, exactly as it is one function up: `usage->'calls'`
    says how many attempts the engine made and `count(*)` here says how many were kept.
    Zero rows under a non-zero `calls` is a load that failed; zero under zero is a review
    that made no call. Neither can be mistaken for the other, which is the property
    `CLAUDE.md` asks of a record.

    See `_keep_rows` for the savepoint this shares with `_keep_stage_calls`, the
    handler's own sibling of this function.
    """
    try:
        rows, unreadable = _capture_rows(path)
    except OSError as exc:
        print(f"diffox: no call ledger for {review_id} — {exc}", file=sys.stderr)
        return
    if unreadable:
        # NOT silent and not fatal, for `_keep_findings`' reason: a crash mid-write
        # leaves exactly one stump, and dropping the file over one bad line throws away
        # the rows that ARE readable.
        print(f"diffox: {unreadable} unreadable call ledger line(s) for {review_id}",
              file=sys.stderr)
    _keep_rows(conn, review_id, rows, delivery_id, delivery_attempt,
              what=f"{len(rows)} call(s)",
              survives="usage->'calls' still says how many there were")


def _keep_stage_calls(conn, review_id: str, calls: CallLog,
                      delivery_id: "str | None",
                      delivery_attempt: "int | None" = None) -> None:
    """Load the handler's OWN stage rows (`titles`/`suggestions`/`translation`) into
    `llm_calls` — `CallLog`'s twin operation to `_keep_calls`, and for the same reason.

    ONE INSERT, ON THE THREAD THAT HOLDS THE CLAIM. `calls` is filled from detached
    threads (`titles`, `translation`) and from the synchronous `suggestions` call alike —
    `CallLog`'s own lock is what makes reading it here safe regardless of which of the
    three last wrote — and by the time this runs the fan-out has joined, so `calls.rows()`
    is everything those stages produced BY THEN. 🔴 NOT everything they will produce: a
    call the batch deadline abandoned is still running and ends later. For `suggestions`,
    whose client `_suggester` gives a `LateLedger` WHEN THE REVIEW HAS A LATE WRITER AND THE
    INSTALL SUCCEEDS, that row goes through `CallLog.late` on a connection of its own
    (`_late_calls`); where the install failed the journal says so, and the late row is lost.
    `titles` and `translation` keep plain lists, so a call of theirs that outlives its
    stage is still not recorded. This sentence used
    to say "the whole of", and the billed suggestion calls it left out over nine days
    were the difference.

    See `_keep_rows` for the savepoint itself: the settlement (`records.settle_price`) is
    written on this connection right after this call returns, so a statement that fails
    here must not leave the connection refusing that write too.
    """
    rows = calls.rows()
    _keep_rows(conn, review_id, rows, delivery_id, delivery_attempt,
              what=f"{len(rows)} handler stage call(s)",
              survives="each stage's own usage->'stages'->'<stage>'->'calls' still "
                       "says how many it made")


def _capture_rows(path) -> tuple[list[dict], int]:
    """The readable rows of a capture file, IN FILE ORDER, and how many were not.

    File order is load-bearing — see `records.record_findings`. Anything that reordered
    here (sorting, a dict keyed by fingerprint) would decide which review a verdict is
    filed under by accident.

    🔴 READ AS BYTES, DECODED ONE LINE AT A TIME, because a crash cuts at a byte and not
    at a character. The file is read whole — a capture is one review's findings — and
    each line is decoded on its own. `learn/capture.py` writes `ensure_ascii=False`, so a
    stump can end between the two bytes of `ç`; decoding the whole file as text raised
    `UnicodeDecodeError` out of all six callers, each of which catches `OSError` alone. A
    line that does not decode is now counted like one that does not parse, and the rest
    is read; a file that cannot be read at all is still the callers' `OSError`
    (`test_findings_are_kept.py`). `splitlines` on BYTES ends a line at
    `\\n`, `\\r\\n` and a lone `\\r` — where the text mode ended one — and nowhere else.
    """
    kept: list[dict] = []
    unreadable = 0
    with open(path, "rb") as handle:
        for raw in handle.read().splitlines():
            try:
                line = raw.decode("utf-8").strip()
            except UnicodeDecodeError:
                unreadable += 1
                continue
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                unreadable += 1
                continue
            if isinstance(row, dict):
                kept.append(row)
            else:
                unreadable += 1
    return kept, unreadable


class HeadMovedDuringReview(Exception):
    """The head moved while the review ran, so nothing is posted.

    NOT A `WorkerError`. `worker.run_once` settles every exception as a FAILURE, which
    sends the delivery back to `pending` to be reviewed again — against the same moved
    head, forever. This is caught by `review_delivery` and turned into a clean finish:
    the delivery IS done, and no comment is owed.
    """

    def __init__(self, target: ReviewTarget, overtaken_by: str) -> None:
        super().__init__(
            f"{target.repo}#{target.pr}: head moved from {target.head_sha} to "
            f"{overtaken_by} while the review ran; nothing posted"
        )
        self.target = target
        self.overtaken_by = overtaken_by


#: A GitHub login, and nothing that could steer a path: `/users/{login}` is built from
#: a payload field. `app.py._SLUG` refuses the same shape for the App's own slug and
#: says why; GitHub's own rule is alphanumerics and hyphens, at most 39.
_LOGIN = re.compile(r"[A-Za-z0-9-]{1,39}")

def _admit(conn: Any, installation_id: int, *, token: str, request: Any = None) -> None:
    """The automatic gate: ADMIT a pending installation, with no signup credit. See `KIND_ADMIT` for why a worker.

    NO CREDIT, AND THE LOOKUP STAYS (step 6 of the own-key program): every account's work runs on its own Anthropic key, so
    the installer's profile is still asked and its age still written (`sender_created_at`, what spotting a farm reads), and
    once it answers for the person the row names, the admission is `records.VERDICT_OWN_KEY_ONLY` — never a grant. What
    waited stays held until the account stores a key (`_admitted`, asking `records.held_back`).

    🔴 IT NEVER HOLDS. HOLDING is not the same as FINISHING, though: a lookup that fails, and a row that somebody else
    decides while the gate is asking, both leave it `pending` with no verdict. That is the gate not finishing, and the
    retry is what answers it.

    NOBODY IS QUEUED BY THIS, EITHER: a queue nothing triggers is a queue nobody works — worse than no queue.

    THE ROW IS READ ONCE UNLOCKED AND THEN UNDER THE LOCK. The first read, before the
    GitHub call, decides whether a call is owed; the locked one decides whether the row is
    still the gate's to decide, and IT is what every write below is judged on, the
    installer included. The paths that ask GitHub take it here, to compare the installer
    they asked about; `_admitted` takes it again for its own guard, since it is also the
    door for the paths that never got this far — a third read on those paths, free,
    because the lock is held to the end of the transaction and answers with the same row.
    (This said "READ TWICE" and counted only the endings it could see; the reviewer
    counted the credited ones.) Between the two the operator
    may have blocked the account, and `approve`'s UPDATE would have turned that into
    `allowed` under an `admitted` verdict. The lock is not held
    across the call, because that would hold the panel's Block button for as long as
    GitHub takes to answer.

    A LOOKUP THAT FAILS RAISES, and so does a row that disappears under it. `GitHubError`,
    a body that is not an object, one with no `created_at` and one with no `id` all leave
    the row untouched and reach the queue as a failed attempt; the panel shows a failed
    delivery, and a verdict is written only by a lookup that answered.
    """
    from diffox.service import github  # noqa: PLC0415

    state = records.admission_state(conn, installation_id)
    if state is None:
        raise WorkerError(f"installation {installation_id} was queued for admission and "
                          "has no row")
    status, sender_id, sender_login = state
    if status != "pending":
        print(f"diffox: installation {installation_id} is already {status}; the gate "
              "has nothing to decide", file=sys.stderr)
        return None
    if sender_id is None or not isinstance(sender_login, str) or not _LOGIN.fullmatch(sender_login):
        # NOBODY TO LOOK UP, and no question worth a call — but an account is an account whoever clicked Install.
        _admitted(conn, installation_id, records.VERDICT_NO_SENDER)
        return None
    req = request if request is not None else github.request
    _status, user = req("GET", f"/users/{sender_login}", token=token)
    # THE SHAPE IS REFUSED ONCE, HERE, so every read of `user` below shares one resolved
    # value. It used to be guarded one field at a time — `isinstance` inside the
    # `created_at` expression, nothing at the `id` one — which the reviewer read as a
    # crash on a non-dict body. It was not one: the `created_at` line answered None for a
    # non-dict and its raise came first, so the `id` line was unreachable. Two adjacent
    # lines disagreeing about a value's shape is the defect either way, because what makes
    # it safe is the order they happen to sit in.
    if not isinstance(user, dict):
        raise WorkerError(f"GitHub answered with no profile for {sender_login!r}, the "
                          f"installer of installation {installation_id}")
    created = _moment(user.get("created_at"))
    if created is None:
        raise WorkerError(f"GitHub named no creation date for {sender_login!r}, the "
                          f"installer of installation {installation_id}")
    if type(user.get("id")) is not int:
        raise WorkerError(f"GitHub named no id for {sender_login!r}, the installer of "
                          f"installation {installation_id}")
    # THE SECOND READ, LOCKED — see the docstring. Re-read rather than re-used: the first
    # answer is seconds old and the panel writes this row too. `None` RAISES, exactly as
    # it does at the first read: `admission_state` documents an absent row as the caller's
    # error, and one call site subscripting it turned that into a `TypeError` from half
    # the doors.
    fresh = records.admission_state(conn, installation_id, lock=True)
    if fresh is None:
        raise WorkerError(f"installation {installation_id} was queued for admission and "
                          "has no row")
    status, fresh_id, fresh_login = fresh
    if status != "pending":
        print(f"diffox: installation {installation_id} became {status} while GitHub was "
              "answering; the gate has nothing to decide", file=sys.stderr)
        return None
    # 🔴 AND THE INSTALLER ITSELF MAY HAVE MOVED, which is not a verdict at all. The
    # profile in hand describes whoever the row named when the call went out; if the
    # locked row names somebody else now, that profile answers a question nobody is
    # asking, and writing an age from it would put one person's account age beside
    # another person's name — the reviewer found this from three directions. So nothing
    # is written and the job fails like work: the retry asks about whoever the row names
    # then. No verdict, because "the row moved" is not something the operator decides.
    #
    # THE PAIR AND NOT THE ID ALONE, which the reviewer read as disagreeing with
    # `records.remember_installation` — there the same id IS the same person and the login
    # follows it. The two answer different questions: that one asks "is this the same
    # installer", this one asks "is this still the row I asked GitHub about", and the name
    # is what was asked (`/users/{login}`). The divergence it describes — a login
    # completed or renamed under a fixed id — reaches neither question: that upsert is the
    # only writer of these columns; UNDER A FIXED `sender_id` it never replaces a non-NULL
    # login, and a NULL one never gets this far because the guard above it refuses to call
    # GitHub without a usable name. (A non-NULL login IS replaced when the id itself goes
    # from absent to present — `(NULL, 'alice')` + `(55, 'bob')` — and the qualifier is
    # what keeps this sentence true of that case, which a test of its own pins.) Where the two could ever differ, this one costs a retry and
    # the other would credit an account on a profile fetched under a name it no longer
    # carries.
    if (fresh_id, fresh_login) != (sender_id, sender_login):
        raise WorkerError(
            f"installation {installation_id}: the installer changed while GitHub was "
            f"answering about {sender_login!r}; nothing was decided"
        )
    if user.get("id") != sender_id:
        # GitHub frees a login when an account is deleted, so a name can answer for
        # somebody else, and the age in hand is not this installer's.
        _admitted(conn, installation_id, records.VERDICT_ID_MISMATCH, created=created,
                  why=f"{sender_login!r} now answers with id {user.get('id')!r}, "
                      f"not {sender_id}")
        return None
    _admitted(conn, installation_id, records.VERDICT_OWN_KEY_ONLY, created=created,
              why=f"{sender_login!r}; no signup credit while every account's work runs on its own key")
    return None


def _admitted(conn: Any, installation_id: int, verdict: str, *,
              created: "dt.datetime | None" = None, why: str = "") -> None:
    """Admit the installation, write the verdict, release what waited, say so — unless
    the row stopped being the gate's to decide, which is checked here UNDER THE LOCK.

    ONE PLACE, because every ending of `_admit` does these things in this order and four
    copies of them would be four chances to drop one — the duplication `CLAUDE.md` calls
    the defect. 🔴 AND THE GUARD IS WHY IT HAD TO BE ONE PLACE. The `no_sender` ending
    returns before the GitHub call and so never reached `_admit`'s own locked read: while
    it only wrote a verdict that was harmless, and the moment it began writing `status` it
    became a check-then-act race — an operator's Block, landing after the unlocked first
    read, turned back into `allowed` with the held deliveries released. The reviewer found
    it. Put here rather than on that one path, so an ending added later cannot miss it;
    for the paths that already read under the lock this re-read is free, because the lock
    is held until the transaction ends and answers with the same row.

    NO GRANT, AND NOTHING ON THE LEDGER (`records.approve`): every account's work runs on its own key (step 6 of the own-key
    program; cleanup 8b took the credit out of `approve`).
    """
    fresh = records.admission_state(conn, installation_id, lock=True)
    if fresh is None or fresh[0] != "pending":
        print(f"diffox: installation {installation_id} is "
              f"{'gone' if fresh is None else fresh[0]}; the gate writes nothing",
              file=sys.stderr)
        return None
    # 🔴 AND `approve`'S OWN ANSWER IS READ, because `pending` is not all it asks (premium panels S4, defect 1): an
    # installation uninstalled while its admit job waited is still `pending` here, and `approve` admits only one that is
    # installed. Ignoring its `0` recorded a verdict, said "admitted by the gate" and released the waiting pull requests —
    # `release_waiting` asks no status — for an installation nothing admitted. CLAUDE.md's absorbed error, reaching the
    # journal: one line, and nothing written.
    changed = records.approve(conn, installation_id)
    if not changed:
        print(f"diffox: installation {installation_id} left before the gate admitted it; nothing recorded, nothing "
              "released", file=sys.stderr)
        return None
    records.record_gate_verdict(conn, installation_id, verdict, sender_created_at=created)
    # AN ACCOUNT WITH NO KEY HOLDS WHAT WAITED UNTIL IT STORES ONE, whose save releases it (`records.release_onto_own_key`);
    # one that stores a key has it released now. The one gate decides (`records.held_back`).
    if records.held_back(conn, installation_id) == records.HELD_NO_KEY:
        print(f"diffox: installation {installation_id} admitted by the gate"
              f"{' (' + why + ')' if why else ''} with no credit; it stores no Anthropic key, so what waited stays "
              "waiting until it stores one", file=sys.stderr)
        return None
    freed = records.release_waiting(conn, installation_id)
    print(f"diffox: installation {installation_id} admitted by the gate"
          f"{' (' + why + ')' if why else ''} with no credit; "
          f"{freed} waiting delivery(s) released", file=sys.stderr)


def _greet(conn: Any, delivery: Delivery, target: ReviewTarget, *, token: str,
           console_url: str, default_lang: str, request: Any = None) -> None:
    """Post the one "installed, not started" comment for a pending installation, and
    write down that it was said. Its last sentence says the reviews run on the account's own Anthropic key, added at the
    same address (`p.hello_key`).

    THREE ANSWERS. The installation is still pending and never greeted: post, then mark.
    It was admitted before this ran: mark and post nothing — the review itself is the
    greeting. It was greeted already, or is gone: nothing. The mark comes AFTER the post,
    so a post that fails leaves the row unmarked and the delivery is retried; the id
    `greet:<installation id>` means a retry is the same greeting and not a second one.
    """
    from diffox import naming  # noqa: PLC0415
    from diffox.service.comment import post_hello  # noqa: PLC0415

    state = records.greeting_state(conn, target.installation_id)
    if state is None or state[2] is not None:
        return None
    status, lang, _greeted = state
    if status != "pending":
        records.mark_greeted(conn, target.installation_id)
        print(f"diffox: installation {target.installation_id} was admitted before its "
              "greeting; the review speaks instead", file=sys.stderr)
        return None
    extra = {"request": request} if request is not None else {}
    post_hello(target, token=token, lang=lang or default_lang,
               product=naming.PREFIX.rstrip("_").lower(), console_url=console_url, **extra)
    records.mark_greeted(conn, target.installation_id)
    print(f"diffox: {target.repo}#{target.pr} greeted; installation "
          f"{target.installation_id} is pending", file=sys.stderr)
    return None


def _check_merge(conn: Any, delivery: Delivery, target: ReviewTarget, *, token: str,
                 request: Any = None) -> None:
    """Judge the pull request's findings against the merge commit (`merged.py`), and
    post nothing. The record is the answer; one stderr line carries the counts.

    A delivery with no `merge_commit_sha` — GitHub's, for every merged pull request —
    leaves the findings unjudged and says so: NULL is "nobody has looked", and a check
    against a guessed commit would be a measurement of the wrong thing.
    """
    import json  # noqa: PLC0415

    from diffox.service import merged  # noqa: PLC0415

    try:
        payload = json.loads(delivery.body)
        merge_sha = (payload.get("pull_request") or {}).get("merge_commit_sha")
    except (json.JSONDecodeError, AttributeError):
        raise WorkerError(
            f"delivery {delivery.delivery_id} was queued as a merge and its body cannot "
            "be read as one"
        ) from None
    if not isinstance(merge_sha, str) or not merge_sha:
        print(f"diffox: {target.repo}#{target.pr} merged with no merge_commit_sha in the "
              "delivery; its findings stay unjudged", file=sys.stderr)
        return None
    extra = {"request": request} if request is not None else {}
    counts = merged.check_pull_request(
        conn, installation_id=target.installation_id, repo=target.repo, pr=target.pr,
        merge_sha=merge_sha, token=token, **extra)
    print(f"diffox: {target.repo}#{target.pr} at merge: "
          + " ".join(f"{k}={v}" for k, v in counts.items()), file=sys.stderr)
    return None


def _publish_command(conn: Any, delivery: Delivery, target: ReviewTarget, *, token: str) -> None:
    """`@diffox publish …` — RETIRED ON 2026-09-23, AND STILL ROUTED.

    The fold of unpublished findings left the pull request, so the numbers this command named are gone, and so
    is the command. In the product's life no reader typed it and nobody pressed the
    console's button either.

    THE ROUTE STAYS, AND IT IS THE WHOLE REASON THIS FUNCTION DOES. Summaries posted before
    the release still print `@diffox publish 1 2`, and `webhook.route_of` sends that comment
    here BEFORE the mention rule — without this door the same words are a mention, and a
    mention buys a paid review. So the answer is ONE SENTENCE, the same whether the pull
    request has a review or not (`x.pub_retired`: what diffox does, and no page to go to, because
    the customer's surfaces speak of no findings it did not post), with the 👀 `_say` has always
    left; nothing is published and no model is paid.
    """
    import json  # noqa: PLC0415

    try:
        payload = json.loads(delivery.body)
        comment = payload.get("comment") or {}
    except (json.JSONDecodeError, AttributeError):
        raise WorkerError(
            f"delivery {delivery.delivery_id} was queued as a publish command and its "
            "body cannot be read as one"
        ) from None
    comment_id = comment.get("id") if isinstance(comment.get("id"), int) else None
    # THE TABLE THE COMMAND WAS TYPED IN, resolved ONCE: a command under a finding carries
    # a `/pulls/comments/` id, and the wrong table answers 404 (see `_say`).
    in_thread = delivery.event == "pull_request_review_comment"
    lang = for_tenant(records.installation_lang(conn, target.installation_id))
    # WHETHER IT LANDED. The delivery settles `done` either way, so this line is the one
    # record of the retired door: "answered" was once printed after `_say` had already said
    # GitHub refused it.
    landed = _say(target, comment_id, i18n.t("x.pub_retired", lang), token=token, review_comment=in_thread)
    outcome = "answered with x.pub_retired" if landed else "NOT answered (x.pub_retired)"
    print(f"diffox: {target.repo}#{target.pr} publish command {outcome} — retired "
          f"2026-09-23, nothing published", file=sys.stderr)
    return None


def _resolve_command(conn: Any, delivery: Delivery, target: ReviewTarget, *, token: str, mention: "str | None",
                     default_lang: "str | None", redraw: bool = False) -> None:
    """`@diffoxai resolve` (`states.KIND_RESOLVE`): every open review thread the App started on the pull request is
    resolved (`resolving.resolve_ours`), and the command is answered with ONE line in the conversation
    (`resolving.reply`), in the installation's language with the box's as the fallback — `_review_in`'s rule. No model,
    no clone, no `reviews` row and no charge, so nothing here reads a provider key (`review_delivery` answers it before
    `_deps()`).

    IT SETTLES AS `_publish_command` SETTLES: `done` once the line is up, whatever the line says — a permission GitHub
    has not been given, or threads it refused, is told to the person who asked and written to the journal, and a retry
    would only post the same line again. The journal line names the counts (`resolving.Resolved.journal`) and the line
    said, or says it was NOT said.

    WHAT IS NOT ANSWERED IS RAISED, so it reaches `last_error` and is tried again: a handle this worker could not read
    (with no handle no thread is ours, so nothing would be resolved and the line would be a lie), a listing GitHub
    refused or the wire lost (nothing has been resolved yet), and a reply GitHub refused. The last is the one a retry can
    answer differently: the threads this attempt resolved are resolved, so the next attempt reads them closed and says
    there is nothing open — a reply about the pull request as it then stands, which is better than none. Each prints its
    journal line first, with `None` for every count it never learned.

    AND THE SUMMARY IS REDRAWN BY A JOB OF ITS OWN where the repository has the redrawn comment (`redraw`,
    `records.queue_redraw`): GitHub tells nobody about a resolve the App itself made (`webhook._thread_route` queues a
    person's only). QUEUED ONCE THE LISTING HAS ANSWERED AND BEFORE THE LINE, AND WHATEVER WAS RESOLVED: a reply GitHub
    refuses comes after threads this attempt closed, and the attempt after it closes nothing — a redraw that waited for
    the line, or for a count above zero, would never be asked for. A write the handler made survives its raising
    (`worker.run_once`), and the job's id is the command's, so a second attempt queues nothing new. The job runs after
    this delivery, behind the pull request's lock, and what it fails at is its own row's failure, tried again on its
    own — never a line under a command that has been answered."""
    import json  # noqa: PLC0415

    from diffox.service import resolving  # noqa: PLC0415

    try:
        payload = json.loads(delivery.body)
        comment = payload.get("comment") or {}
    except (json.JSONDecodeError, AttributeError):
        raise WorkerError(
            f"delivery {delivery.delivery_id} was queued as a resolve command and its body cannot be read as one"
        ) from None
    comment_id = comment.get("id") if isinstance(comment, dict) and isinstance(comment.get("id"), int) else None
    where = f"diffox: {target.repo}#{target.pr} resolve:"
    login = resolving.bot_login(mention)
    if login is None:
        print(f"{where} {resolving.Resolved().journal()} — this worker could not read the App's own handle",
              file=sys.stderr)
        raise WorkerError(f"{target.repo}#{target.pr}: the App's own handle could not be read, so its review threads "
                          "cannot be told from anybody else's; nothing was resolved")
    try:
        result = resolving.resolve_ours(target.repo, target.pr, login=login, token=token)
    except (GitHubError, *github_api.ABSORBED_EXCEPTIONS) as exc:
        why = str(exc) if isinstance(exc, GitHubError) else type(exc).__name__
        print(f"{where} {resolving.Resolved().journal()} — the review threads could not be listed ({why})",
              file=sys.stderr)
        raise WorkerError(f"{target.repo}#{target.pr}: the review threads could not be listed, so nothing was "
                          f"resolved ({why})") from exc
    if redraw:
        records.queue_redraw(conn, delivery.delivery_id, event=delivery.event, body=delivery.body,
                             installation_id=target.installation_id, kind=KIND_REDRAW, state=STATE_PENDING)
    lang = for_tenant(records.installation_lang(conn, target.installation_id) or default_lang)
    owner = _field(payload, "repository", "owner", "type")
    link = github_api.installation_settings_url(owner, target.split()[0], target.installation_id)
    key, said = resolving.reply(result, lang=lang, mention=mention, settings_url=link)
    # THE TABLE THE COMMAND WAS TYPED IN, for the 👀 (`_say`): a command under a finding carries a `/pulls/comments/` id.
    landed = _say(target, comment_id, said, token=token, review_comment=delivery.event == "pull_request_review_comment")
    print(f"{where} {result.journal()} — " + (f"answered with {key}" if landed else f"NOT answered ({key})"),
          file=sys.stderr)
    if not landed:
        raise WorkerError(f"{target.repo}#{target.pr}: {result.journal()}, and GitHub refused the reply ({key})")
    return None


def _redraw_page(conn: Any, target: ReviewTarget, *, token: str, settings: Any, bot_id: Callable[[], int],
                 threads: Callable[..., tuple] = addressed_findings.review_threads,
                 living: Callable[..., "Optional[Living]"] = living_summary,
                 rewrite: Callable[..., bool] = rewrite_comment) -> str:
    """A thread of ours resolved or opened again (`states.KIND_REDRAW`, queued by the front door or by the resolve command): the
    pull request's summary with its findings moved between the open list and the closed fold (`page.regroup`), from
    GitHub's own answer about every thread — never from the delivery, which only says a redraw is worth asking for.
    Answers what happened, in the word the journal line ends with.

    NO MODEL, NO CLONE, NO `reviews` ROW: the page carries the rows it lists (`page._stamp`), so nothing is rendered from
    findings' prose, and the record is asked only which comment each of the round's own rows became
    (`records.posted_ids`). A row nobody can join stays where the round drew it.

    NOTHING HAPPENS where the repository is not given the redrawn comment (`comment_v2`), where no round has published a
    summary comment (`records.living_comment`: a review block's summary is its body, and no page exists before the
    first round), and where the comment is not a summary of ours any more (`comment.living_summary` — deleted, folded,
    a placeholder). A page `regroup` will not redraw — a round standing over it, a page from before the stamp — is left
    whole for the next round.

    WHAT GITHUB REFUSES IS RAISED AS A `WorkerError`, so the delivery is tried again: the App's own id, the summary's
    read, the thread listing, and the comment's read and write. Every attempt reads the threads afresh, so a retry
    redraws the pull request as it then stands. `living_summary` ABSORBS a failed read into "no summary", which is
    right for a paid round and wrong here: the read is handed a client that keeps what it raised, and a page that is
    `None` BECAUSE a read failed is raised rather than read as a page that is not there."""
    where = f"diffox: {target.repo}#{target.pr} redraw:"
    if not comment_v2(settings, target.repo):
        print(f"{where} not the redrawn comment here; nothing to do", file=sys.stderr)
        return "not v2"
    comment_id = records.living_comment(conn, installation_id=target.installation_id, repo=target.repo, pr=target.pr,
                                        review_id="")
    if comment_id is None:
        print(f"{where} no summary comment of ours (None); nothing to redraw", file=sys.stderr)
        return "no page"
    lost: list = []

    def read(*args: Any, **kwargs: Any) -> tuple:
        # THE CLIENT AT CALL TIME, and one for every call: the listing's default is bound when `addressed` is imported,
        # and the comment's read and write look theirs up when they run — so this is the GitHub a test replaces.
        try:
            return github_api.request(*args, **kwargs)
        except Exception as exc:
            lost.append(exc)
            raise

    try:
        page = living(target, comment_id, token=token, bot_id=bot_id(), request=read)
        if page is None and lost:
            raise lost[-1]
        if page is None:
            print(f"{where} no summary comment of ours ({comment_id}); nothing to redraw", file=sys.stderr)
            return "no page"
        found, complete = threads(target.repo, target.pr, token=token, request=read)
        state = {first: bool(row[1]) for first, row in found.items()}

        def regroup(body: str, sha: "str | None") -> "str | None":
            ids = (records.posted_ids(conn, installation_id=target.installation_id, repo=target.repo, pr=target.pr,
                                      head_sha=sha) if sha else {})
            return _page.regroup(body, resolved=state, ids=ids)

        moved = rewrite(target, page.id, regroup, token=token, request=read)
    except (GitHubError, *github_api.ABSORBED_EXCEPTIONS) as exc:
        why = str(exc) if isinstance(exc, GitHubError) else type(exc).__name__
        print(f"{where} comment {comment_id} NOT redrawn ({why})", file=sys.stderr)
        raise WorkerError(f"{target.repo}#{target.pr}: the summary could not be redrawn ({why})") from exc
    said = "redrawn" if moved else "unchanged"
    print(f"{where} comment {page.id} {said} (threads={len(found)} complete={complete})", file=sys.stderr)
    return said


def _refuse_the_command(conn: Any, delivery: Delivery, target: ReviewTarget, *, token: str,
                        refused: str, settings: Any, mention: "str | None", status,
                        command: str, bot_id: "int | None" = None,
                        find: Callable[..., "Optional[LivingBlock]"] = living_block,
                        living: Callable[..., "Optional[Living]"] = living_summary) -> Optional[int]:
    """`@diffoxai ultra review`, where it cannot be honoured (`products.refusal`): one line in the
    conversation saying why — the design's §7.

    THIS HANDOUT FILES NOTHING OF ITS OWN, the way `_publish_command` files nothing: no new `reviews` row, so
    nothing of its own to settle or leave reading `running`; no status, because it made no review for a commit's
    row to describe; nothing is cloned. The one row it may write is an EARLIER handout's, on the paid path below.

    🔴 BUT AN EARLIER HANDOUT OF THE SAME DELIVERY MAY HAVE, AND THIS DOOR STANDS BEFORE EVERY ENDING
    `_review_in` HOLDS. A box stops serving ultra by an operator's hand (the switch, a new mapping), and
    workers pick that up one restart at a time — so a commanded review that RAN on its first attempt, was
    charged by ultra's book and fell over at the post can come back to a worker that refuses it. Answered with
    the line alone, it ended `done` with the charge standing and the placeholder still promising a retry.
    So the delivery is asked what every gate asks (`records.delivery_already_paid`), in `_review_in`'s order:

      - its review is ON the pull request: the command was honoured when it was asked, and nothing is
        refused. The delivery ends as any delivery on a published head does, touching nothing.
      - it paid for a run that is not published: `_give_up_paid` — the money goes back first, the row says
        `already_paid`, the check and the placeholder stop promising — and THEN the line is said.
      - it paid for nothing: the line, and nothing else. A row on this head is then somebody else's — the
        commit's own review, running or published — or one an unpaid attempt of this delivery left, and
        nothing on disk says which; it is not this function's to end.

    The id is DERIVED, not filed (`review_id_for_delivery`, not `remember_review`): the question is asked of a
    row that may not exist, and asking must not create it. Only the answer "it paid" files it, below.

    🔴 AND WHEN THE ANSWER IS "IT PAID", THE ROW IS FILED AGAIN BEFORE IT IS ENDED, because the spend can
    outlive the row it was for. An engine run is recorded on a connection of its own before the engine starts
    (`records.reserve_engine_run`); the row is written in the claim's transaction, and a worker killed
    mid-review takes it along. `_review_in` never meets that — it files the row before it asks anything —
    and this function did: `records.settle` raised `ReviewRowMissing` on every remaining attempt, the line
    was never said and the check stayed on "reviewing…". Filing here invents nothing: a run was bought under
    this id, and the row is what says how it ended. What a killed attempt put on the pull request is another
    matter — its placeholder's id went with the row, as it does for any retry after a kill.

    OF BOTH REVIEWS THE COMMIT CAN HAVE (`_paid_under`). A commanded delivery is the commit's own review or
    the one a command buys under a row of its own (`_upgrade_for`), and which it was is not asked again
    here — the box that refuses it now is not the box that decided. The one it paid for is the one ended,
    on that review's own row of the checks list (`_bound_to`).

    IN THE INSTALLATION'S LANGUAGE, WITH THE BOX'S AS THE FALLBACK — `_review_in`'s rule for every other
    sentence a reader gets, and not `_publish_command`'s, which has no fallback and answers a Turkish box's
    unset installation in English.

    THE UNAVAILABLE LINE NAMES THE COMMAND THAT WORKS, when this process knows the App's handle; without one
    it names none rather than guessing (`_anon`). The line is itself a mention of us, and our own comments are
    settled `bot_loop` before any route is read.

    AND THE BANNER THE PAID ATTEMPT LEFT, inside the switch (one-review-block B7, B9): that attempt was a round on the
    pull request's block like any other and put "being reviewed" over its summary instead of a placeholder; it died
    with it up, and the give-up takes it down with its own words, as every other paid ending does (`_banners_for`,
    `stale` — the page is what keeps it, `bot_id`, `find` and `living` what read it)."""
    lang = for_tenant(records.installation_lang(conn, target.installation_id) or settings.default_lang)
    paid = _paid_under(conn, records._ReviewKey(
        installation_id=target.installation_id, repo=target.repo, pr=target.pr,
        head_sha=target.head_sha or ""), command=command, delivery_id=delivery.delivery_id)
    if paid is not None:
        review_id = records.review_id_for_delivery(paid)
        published = records.published_comment(conn, review_id)
        if published is not None:
            print(f"diffox: {target.repo}#{target.pr} @ {(target.head_sha or '')[:12]} already carries the "
                  f"review delivery {delivery.delivery_id} asked for (comment {published}); its ultra "
                  f"command is not refused ({refused}) and nothing is touched", file=sys.stderr)
            return published
        # FILED AGAIN HERE AND NOT ABOVE: a published review has its row, and "nothing is touched" is said of
        # that path without a statement that would have to be a no-op to keep it true.
        records.file_review(conn, paid)
        banners = _banners_for(conn, target, settings=settings, review_id=review_id, upgrade=paid.upgrade,
                               bot_id=bot_id, find=find, living=living, lang=lang, surface=None)
        _give_up_paid(conn, target, review_id=review_id, token=token,
                      status=_bound_to(status, paid.upgrade), lang=lang,
                      why=f"its ultra command cannot be honoured here any more ({refused})",
                      banner=functools.partial(banners.down, stale=True) if banners is not None else None)
    if refused == products.REFUSED_MAPPED:
        key, said = "x.ultra_mapped", i18n.t("x.ultra_mapped", lang)
    elif mention:
        key = "x.ultra_unavailable"
        said = i18n.t("x.ultra_unavailable", lang, mention=md_code(mention, limit=80))
    else:
        key, said = "x.ultra_unavailable_anon", i18n.t("x.ultra_unavailable_anon", lang)
    # `None` FOR THE COMMENT: `_say` would mark it seen, and `review` already has.
    landed = _say(target, None, said, token=token,
                  review_comment=delivery.event == "pull_request_review_comment")
    print(f"diffox: {target.repo}#{target.pr} ultra command refused ({refused}) — "
          + (f"answered with {key}" if landed else f"NOT answered ({key})")
          + ("; the run its earlier attempt paid for was given up" if paid is not None
             else "; this delivery had paid for nothing"), file=sys.stderr)
    return None


def _say(target: ReviewTarget, comment_id: "int | None", body: str, *, token: str,
         review_comment: bool) -> bool:
    """The answer under the command, and whether GitHub took it. A reaction goes with it
    when there is a comment to react to, so a reader sees the bot took the command even
    before they read the reply.

    A REFUSED REPLY IS ABSORBED AND REPORTED, NOT RAISED: a retry that posted twice would be
    worse than one reply missing. So the refusal comes back as `False` for the caller's own
    line to say, rather than a journal line here that the caller's could contradict.

    `review_comment` NAMES THE TABLE THE COMMAND WAS TYPED IN, and it HAS NO DEFAULT for
    the reason `react_to_comment` gives for having none: every caller knows which event
    delivered the comment, and the wrong table answers 404 — which that function absorbs
    into a journal line, so a defaulted guess goes missing rather than failing. It was
    defaulted here for one commit, and the call sites that would have kept the old answer
    are early returns nobody looks at twice. What keeps the default from coming back is
    `test_publish_command.py`, in
    `test_neither_door_to_a_reaction_can_default_into_the_wrong_table` — named with the
    path it is under, so it is found from the repository root. The reply is posted in the
    CONVERSATION either way — a thread reply is a different endpoint and a different
    decision, noted and not taken here.
    """
    from diffox.service.github import request as github_request  # noqa: PLC0415

    owner, name = target.split()
    try:
        github_request("POST", f"/repos/{owner}/{name}/issues/{target.pr}/comments",
                       token=token, body={"body": body})
        posted = True
    except (GitHubError, OSError) as exc:
        print(f"diffox: could not answer the command on {target.repo}#{target.pr} "
              f"— {exc}", file=sys.stderr)
        posted = False
    if comment_id is not None:
        # 🔴 THIS PASSED `review_comment=False` UNDER A FALSE REASON: "the publish command
        # is typed in the CONVERSATION, and `_EVENT_PATHS` only routes `issue_comment` to
        # it." It routes `pull_request_review_comment` as well, `route_of` returns
        # `KIND_PUBLISH` for one, and a test pins that second door.
        post_comment_reaction(target, comment_id, "eyes", review_comment=review_comment,
                              token=token)
    return posted


def _read_usage(path: pathlib.Path) -> Optional[dict]:
    import json  # noqa: PLC0415

    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        # `None` and not `{}`: the review published, so a missing artifact is a fact
        # worth keeping distinct from an artifact that said nothing.
        return None


#: How many earlier comments one review asks GitHub about before it judges the rest by their rows. The reads
#: happen before the comment is posted, one request each; this repository's most in ten days was fourteen,
#: across every pull request.
_LIVE_READS = 10


def _turned_down(repo: str, comment: tuple, *, token: str, ask: bool = True,
                 answered: "list | None" = None) -> bool:
    """Did the readers of one earlier comment say no — more 👎 than 👍?

    GITHUB IS ASKED NOW, and the row's counts are the fallback: the thumbs timer reads a comment at the first
    hourly tick after it exists and once more after its pull request closes (`service/thumbs.py`), and a release
    pull request opens minutes after the one it carries merged — the 👎 that matters most is the one the table has
    not read yet. An unreadable listing is not "nobody reacted" (`thumbs._read`), so it falls back to what the
    timer last wrote; with neither, nothing is known and the answer is no. A tie is not a no.

    A READ THAT RAISES IS THAT ONE COMMENT UNREAD, not the hold lost: `thumbs._read` absorbs GitHub's refusals,
    and a timeout is neither. `ask=False` is a comment past the review's bound (`_LIVE_READS`), judged by its row.
    `answered` collects, per comment, whether GitHub's own counts decided it — what the hold's journal line counts.

    `comment` IS A `records.EarlierComment` OR ITS FIRST FOUR FIELDS. A comment a move deleted (`gone`) is never
    asked — it would answer 404 — and is judged by its row, which holds its final reading. A re-post's live counts
    are its own, so what it carries from the comment it replaced is added to them (`carried_up`): a 👎 on the
    first post keeps holding after the move (spec R3)."""
    comment = records.EarlierComment(*comment)
    comment_id, up, down = comment.comment_id, comment.up, comment.down
    live = None
    if ask and not comment.gone:
        try:
            live = read_one_finding(repo, comment_id, token=token)
        except Exception as exc:  # noqa: BLE001 - one unread comment falls back to its row
            print(f"diffox: reactions of comment {comment_id} unreadable ({type(exc).__name__}: {exc}); "
                  f"judged by the row", file=sys.stderr)
    from_github = isinstance(live, dict) and live.get("up") is not None and live.get("down") is not None
    if answered is not None:
        answered.append(from_github)
    if from_github:
        up, down = live["up"] + comment.carried_up, live["down"] + comment.carried_down
    return up is not None and down is not None and down > up


def _hold_declined_before(conn, target: ReviewTarget, review_id: str, diagnostics: list,
                          report: "dict | None", *, token: str) -> "tuple[list, dict]":
    """Keep off this pull request the findings this repository already turned down on an EARLIER one; mark them on
    their rows; say how many in the report.

    WHY. A re-found fingerprint posts nothing inside one pull request (`_record_inline_ids`), and across two it was
    posted again: a finding answered and thumbed down on the pull request into `dev` came back, word for word, on
    the release that carried it. Measured on this repository's own pull requests on 2026-10-12:
    14 of 239 posted findings repeated an earlier
    fingerprint, every one on a release, and 13 drew a 👎 again; the 8 whose earlier comment had drawn more 👎 than
    👍 drew 8 👎 and no 👍.

    ONLY WHERE THE READER SAID NO (`_turned_down`), only in this installation's own repository
    (`records.earlier_comments_by_fingerprint`), and a repository with no earlier comment is asked nothing — which
    is every copy a benchmark reviews. A fingerprint is a hash of a place and a quote, so a line that is edited
    names a new one and the hold ends with the code it was about. THIS pull request's comments count too once a
    move has deleted them (`records.retire_comment`): their standing comment was what kept a re-found fingerprint
    off, and it is gone. A deleted comment is linked from nothing (spec R4), so the summary's line counts it and
    links only the comments that are still on a page.

    FAILS OPEN. A hold that cannot be computed shows everything — the review was paid for and a 👎 is a preference, not
    a permission — and the failure reaches the journal rather than the customer. `report` is a COPY with one key added
    (`held_by_reactions: {count, earlier}`, and `here` — the part of `count` this pull request's own 👎 held — when
    there is one), read by `summary.settings_held` and the lines under it.
    """
    from diffox.comment.fingerprint import last_match  # noqa: PLC0415 - as `_inline_comments` does

    report = dict(report or {})
    markers = [last_match(d.get("message") or "") for d in diagnostics]
    try:
        earlier = records.earlier_comments_by_fingerprint(conn, target.installation_id, target.repo, target.pr,
                                                          [m for m in markers if m])
        # THE NEWEST COMMENTS FIRST: a row is stalest while its comment is young — the timer has read it once
        # or not at all — so the bound on live reads is spent from the newest comment down, never in the order
        # the fingerprints happen to sort.
        said_no: dict = {fingerprint: [] for fingerprint in earlier}
        answered: list = []
        newest_first = sorted(((comment, fingerprint) for fingerprint, comments in earlier.items()
                               for comment in comments), key=lambda pair: pair[0][0], reverse=True)
        # A COMMENT A MOVE DELETED SPENDS NONE OF THE BOUND: it is never read (`_turned_down`), so counting it would
        # judge a live comment by its row for a read that never happened.
        asked = 0
        for comment, fingerprint in newest_first:
            if _turned_down(target.repo, comment, token=token, ask=asked < _LIVE_READS, answered=answered):
                said_no[fingerprint].append(comment)
            asked += not comment.gone
        if answered:
            # WHAT DECIDED, COUNTED: `thumbs._read` answers `None` for a read GitHub refused and says nothing,
            # so without this line a revoked token and a repository nobody thumbed leave the same journal.
            print(f"diffox: {len(answered)} earlier comment(s) for {target.repo}#{target.pr}: {sum(answered)} read "
                  f"from GitHub, {len(answered) - sum(answered)} judged by its row", file=sys.stderr)
        declined = {fingerprint for fingerprint, comments in said_no.items() if comments}
    except Exception as exc:  # noqa: BLE001 - fail open, see the docstring
        print(f"diffox: earlier reactions unreadable for {target.repo}#{target.pr} "
              f"({type(exc).__name__}: {exc}); showing everything", file=sys.stderr)
        return diagnostics, report
    if not declined:
        return diagnostics, report
    shown = [d for d, marker in zip(diagnostics, markers) if marker not in declined]
    try:
        marked = records.record_held_by_reactions(conn, review_id, sorted(declined))
    except Exception as exc:  # noqa: BLE001 - the mark is a record, not the hold
        marked = 0
        print(f"diffox: declined findings not marked ({type(exc).__name__}: {exc})", file=sys.stderr)
    count = len(diagnostics) - len(shown)
    # THE ONES THIS PULL REQUEST'S OWN 👎 HOLDS — a comment of its own that a move deleted — are said as such
    # (`w.declined_here`): "on an earlier pull request" is false of them. A finding a 👎 here
    # AND one elsewhere held is here's: taking the earlier thumb off would not post it again, so it is not linked.
    here = {fingerprint for fingerprint in declined if any(c.pr == target.pr for c in said_no[fingerprint])}
    # THE COMMENTS WHOSE 👎 IS HOLDING THEM, by address: the summary says why a finding was not posted and
    # the way back is the reader's own thumb, so it links the comment the thumb sits on.
    report["held_by_reactions"] = {"count": count, "earlier": [
        f"https://github.com/{target.repo}/pull/{comment.pr}#discussion_r{comment.comment_id}"
        for fingerprint in sorted(declined - here) for comment in said_no[fingerprint] if not comment.gone]}
    n_here = sum(1 for marker in markers if marker in here)
    if n_here:
        report["held_by_reactions"]["here"] = n_here
    print(f"diffox: {count} finding(s) held for {target.repo}#{target.pr} — turned down before, {n_here} of them on "
          f"this pull request; {marked} row(s) marked", file=sys.stderr)
    return shown, report


def _read_diagnostics(payload: str, target: ReviewTarget) -> list:
    """The findings, read from the review's STDOUT.

    🔴 THIS READ A FILE THE ENGINE NEVER WRITES, AND SWALLOWED THE PROOF. `review_command`
    passes `--format rdjson` and no output path, so the document goes to stdout — while
    this opened `<workspace>/findings.rdjson` and returned `[]` for every error, the file
    simply not existing included. The hosted service therefore posted "no findings" on
    EVERY review, with its own funnel in the same comment saying findings were published.
    Measured on the first real hosted review, 2026-08-26: `1 yayınlandı` beside `Bulgu
    yok`.

    Every test passed because the test runner WROTE that file. The fixture agreed with the
    code and with nothing else — the same shape as the two review ids, in the same module,
    found the same day.

    IT RAISES NOW. A review whose findings cannot be read is a review whose whole output
    is lost, and returning `[]` spells that exactly like a clean diff.
    """
    import json  # noqa: PLC0415

    try:
        document = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise WorkerError(
            f"the review of {target.repo}#{target.pr} produced output that is not rdjson "
            f"({exc.msg} at line {exc.lineno}), so its findings cannot be read and "
            "posting would report a clean diff"
        ) from None
    if not isinstance(document, dict):
        raise WorkerError(
            f"the review of {target.repo}#{target.pr} produced rdjson that is not an "
            "object, so it carries no `diagnostics` to publish"
        )
    return document.get("diagnostics") or []


# --- the name `--handler` points at --------------------------------------------


class MissingProviderKey(WorkerError):
    """The worker lacks a key one of its seats spends — the engine's, or the reader's.

    🔴 A `WorkerError`, BECAUSE ITS TEXT IS THE WHOLE POINT. It was a `RuntimeError`, and
    `worker._describe` gives an exception that is not a `WorkerError` its CLASS NAME and nothing
    else — so the worker that refused to start told the journal `MissingProviderKey` and left the
    operator to guess which name to set. Both messages `_deps` raises this with are built from
    variable NAMES and the model ids the seats name — configuration, and never a credential's
    value — which is the statement a `WorkerError` makes about its text.

    🔴 REFUSED AT STARTUP, NOT PER DELIVERY. Without it every review would fail — the
    engine exits 1 on `MissingKeyError` — and each failure would burn one of a delivery's
    `MAX_ATTEMPTS` before marking it terminal. A worker that cannot review anything must
    not consume the queue proving it, which is the same argument `--handler` itself is
    required for.

    It is NOT in `Settings` on purpose: `Settings` is what the FRONT DOOR cannot start
    without, and the front door never calls a model. Design §6.3 puts this in the
    worker's environment.
    """


_STATE: dict = {}


#: Whose key an own key is, and what a review on one may spend: that provider's variable and nothing else
#: (`_review_in` refuses an arm that spends more). BOTH READ OFF THE VAULT'S ONE TABLE (`vault.SPENT_AS`) and neither
#: written out here. The provider is `records.OWN_KEY_PROVIDER`, the one reading the gates ask too,
#: which takes exactly one provider apart and fails at import on any other number: a second provider is a second key
#: to resolve for one review, and that is work this module has not done.
_OWN_KEY_PROVIDER = records.OWN_KEY_PROVIDER
_OWN_KEY_SPENDS = frozenset(vault.SPENT_AS.values())


def _vault_private_key(settings):
    """The half of the key vault's pair that opens (`vault.private_key`), read ONCE per process and kept in `_STATE`
    like the other things a worker holds for its whole life: the file is read at startup where it is configured
    (`check_ready`), and a review does not open a key file per delivery."""
    if "vault_private_key" not in _STATE:
        _STATE["vault_private_key"] = vault.private_key(settings)
    return _STATE["vault_private_key"]


def _own_key(conn, installation_id: int, *, settings) -> "str | None":
    """The installation's own Anthropic key, opened, or `None` when it has stored none (`provider_keys`).

    🔴 A KEY THAT IS STORED AND CANNOT BE OPENED IS AN ERROR AND NEVER `None`. `None` means "run on the operator's
    keys", so answering it for a seal this worker has no private half for, or one that does not open, would bill
    the operator for a review its owner set up to pay for themselves, and say nothing. It raises `WorkerError`
    with the vault's own sentence, which carries no key (`vault.VaultError`), and the review does not run."""
    sealed = records.sealed_provider_key(conn, installation_id, provider=_OWN_KEY_PROVIDER)
    if sealed is None:
        return None
    try:
        return vault.open_sealed(_vault_private_key(settings), sealed, provider=_OWN_KEY_PROVIDER,
                                 installation_id=installation_id)
    except vault.VaultError as exc:
        raise WorkerError(f"installation {installation_id} stored a key of its own and this worker cannot "
                          f"open it: {exc}") from None


def _own_key_of(conn, installation_id: int) -> "str | None":
    """`_own_key` over the settings this worker holds, for the jobs `review_delivery` answers before `_deps()`: the
    console's question and its code scan need an installation token, a key and nothing else, so they are handed a
    reader that asks for the settings the way their token does (`_token_cache`, which is what puts them in `_STATE`)."""
    _token_cache()
    return _own_key(conn, installation_id, settings=_STATE["settings"])


def _engine_keys(arm: Optional[str]) -> frozenset:
    """The provider keys a review's ENGINE may spend, and so the only ones its environment is handed (`engine.engine_env`):
    the keys its own seats need — the arm's seats, or the shipped ones when there is none. (The judgment seat's pair, where
    that seat was on the wire, until it was deleted on 2026-11-23.)

    READ OFF `provider_keys_needed`, the derivation the startup gate demands the keys by, so the worker that must hold a
    key and the review that is handed it search one set.

    🔴 A KEY NO SEAT OF THE REVIEW SPENDS IS NOT HANDED TO IT (2026-10-23). Only Anthropic's was gated this way, and every
    review's engine carried the gateway's, TypeSafe's and Google's whatever it ran on. The privacy page names Anthropic
    alone, so a review on the look's arms carries Anthropic's
    key and no other, and a benchmark's arm keeps the keys its seats spend. A customer's `.env` in the clone can put a
    provider key into that environment (`envfile.load_env` takes them and nothing else), and no seat of the review reads
    one it was not handed."""
    from diffox.arms import apply_arm  # noqa: PLC0415
    from diffox.config import Config  # noqa: PLC0415

    cfg = apply_arm(Config(), arm) if arm else Config()
    return frozenset(name for name, seats in provider_keys_needed(cfg).items() if seats)


def _arms_served(settings) -> list[str]:
    """The arms this box reviews on: every one a repository is mapped to (`Settings.arm_repos`), the
    product's own default (`Settings.default_arm`), which every repository nobody mapped reviews on — and,
    on a box that offers it (`Settings.ultra_selectable`), the arm an installation can choose.

    ONE DERIVATION for the gates that read it — the provider keys, and the judgment seat's until 2026-11-23 — because a
    gate that searched one list while the other searched a second is the defect `CLAUDE.md` names, found four
    times in this file family. The third source is why a box that switches ultra on cannot start without
    what ultra spends: no installation needs to have chosen it yet, and a worker that waited for the first
    one would fail that customer's review instead of the operator's restart."""
    names = [arm for _, arm in settings.arm_repos]
    if settings.default_arm is not None:
        names.append(settings.default_arm)
    if settings.ultra_selectable:
        # EVERY ARM `products.choose` CAN ANSWER, through the one helper it selects by — the box's own ultra arm
        # (`Settings.ultra_arm`) in the product's place — and not the one product it holds today: the gate and the
        # value it selects search one set.
        names.extend(products.product_arms(settings.ultra_arm).values())
    return names


def provider_keys_needed(cfg, settings=None) -> dict[str, list[str]]:
    """`{env var: [the seats this key is MANDATORY for]}`, so the refusal names the seat and
    not the roster (four seats on two vendors read as one list came out "a, a, a, b needs
    it").

    🔴 "MANDATORY FOR", NOT "SPENT BY": the judgment seat reached one model through either of two credentials, so its
    pair could not be a row here and `_deps` gated it itself, until the seat was deleted on 2026-11-23. Its row,
    `TYPESAFE_API_KEY`, went with it: nothing demands that key or hands it on, and a worker whose environment still
    holds one starts as one that does not.

    Every key this worker can spend is a row here, EMPTY when nothing spends it, so the
    caller's `keys[...]` reads never miss.
    """
    from diffox.arms import apply_arm  # noqa: PLC0415
    from diffox.llm.openrouter import GATEWAY_VENDOR_PREFIXES  # noqa: PLC0415

    # THE THREE SEATS `Config` HOLDS. A union's second finder and ultra-lean's second seat were seats of the configuration
    # too, counted the moment they were named, until they left `Config` with the lens engine's settings on 2026-11-25.
    seats = [cfg.finder_model, cfg.verify_model, cfg.mechanical_model]
    if settings is not None:
        seats.append(settings.reader_model)
        # THE ARMS THIS BOX SERVES ARE SEATS TOO (`Settings.arm_repos`): a repository on
        # the Sonnet arm spends ANTHROPIC_API_KEY, so a worker without it would start and
        # fail every review of that repository at its first call. The gate and the seats
        # search the same set.
        # AND THE PRODUCT'S OWN ARM (`Settings.default_arm`), which every other repository reviews
        # on — the same set `preferences.choose` answers from, so the gate cannot pass a worker that fails
        # every review of a repository nobody mapped.
        for arm in _arms_served(settings):
            armed = apply_arm(cfg, arm)
            seats += [armed.finder_model, armed.verify_model, armed.mechanical_model]
            # AND THE READER SEAT THE ARM BRINGS (`arms.READER_SEATS`), which the review's reader stages run on in
            # place of `Settings.reader_model` — the seat `_review_in` picks, so the gate searches the same set.
            if reader_seat_of(arm) is not None:
                seats.append(reader_seat_of(arm))
    from diffox.llm.envfile import ANTHROPIC_KEYS  # noqa: PLC0415

    return {
        "GOOGLE_API_KEY": [m for m in dict.fromkeys(seats) if m.startswith("gemini-")],
        "OPENROUTER_API_KEY": [m for m in dict.fromkeys(seats)
                               if m.startswith(GATEWAY_VENDOR_PREFIXES)],
        "ANTHROPIC_API_KEY": [m for m in dict.fromkeys(seats) if m.startswith("claude-")],
        # THE BACKUP ANTHROPIC KEY IS MANDATORY FOR NO SEAT, EVER: every Anthropic seat runs on
        # the first key alone, and the second only takes a call the first one's organization
        # refused (`llm/client.fails_over`). Its row is here, empty, because `_deps` collects every
        # value from this dict, and an absent row would be a `KeyError` there.
        ANTHROPIC_KEYS[1]: [],
    }


def _token_cache() -> Any:
    """The installation-token cache, built once per process WITHOUT the provider-key gate.

    A job that makes no model call, or whose call checks its own key when it makes it (the repo diary's: only the summary
    job calls a model), needs a token for GitHub and nothing else, so it must not fail because a review's provider key is
    missing. `_deps` takes its `tokens` and `settings` from here, so there is one construction, and `_STATE` keeps both so
    a test that clears it clears this too.
    """
    if "tokens" not in _STATE:
        from diffox.service.appjwt import TokenCache  # noqa: PLC0415
        from diffox.service.settings import load  # noqa: PLC0415

        settings = _STATE["settings"] if "settings" in _STATE else load()
        _STATE.update(settings=settings,
                      # THE MARGIN IS THE REVIEW'S OWN CEILING, DERIVED AND NOT TYPED.
                      # `review` resolves one token and carries it to the end, so a
                      # token handed out with less life than a review may take expires
                      # mid-review and fails a call already paid for. `engine.TIMEOUT_S`
                      # is that ceiling; writing a number here would rot the next time it
                      # moves, which is exactly how `REFRESH_MARGIN_S`'s own comment
                      # became false.
                      tokens=TokenCache(settings, margin_s=engine.TIMEOUT_S))
    return _STATE["tokens"]


def _summariser() -> Any:
    """The summary job's way to a model: the summary seat's client, built when a call is about to be made and kept for the
    process, and the box's default language. Cached in `_STATE`, so every summary delivery of the process gets the same one.

    THE SETTINGS COME FROM `_STATE`, AFTER `_token_cache()` HAS PUT THEM THERE, and not from a second `load()`: that would
    read the environment again on every diary delivery. The key is read from the environment here and checked by
    `_mechanical_client`, which raises `MissingKeyError` when it is absent; that raise happens in the summary job's first
    call, so no other diary job and no review is touched by it.
    """
    from diffox.llm.envfile import ANTHROPIC_KEYS, environ_key  # noqa: PLC0415
    from diffox.service.diary_summary_job import Summariser  # noqa: PLC0415

    _token_cache()
    # ONE PER PROCESS, in `_STATE` like the other seats that live as long as the process: a `Summariser` per delivery would
    # build the client (two SDK clients and an `httpx` pool) for every change it summarised.
    if "summariser" not in _STATE:
        def client_for() -> Any:
            return _mechanical_client(anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY"),
                                      anthropic_backup_key=environ_key(ANTHROPIC_KEYS[1]), model=diary.SUMMARY_MODEL)[0]

        def own_client_for(key: str) -> Any:
            # An installation's own key, and NO backup behind it: the worker's backup is the operator's, and behind
            # a customer's key it would answer, on the operator's bill, what that customer's organization refuses.
            return _mechanical_client(anthropic_api_key=key, anthropic_backup_key=None, model=diary.SUMMARY_MODEL)[0]

        _STATE["summariser"] = Summariser(client_for=client_for, default_lang=_STATE["settings"].default_lang,
                                          own_key_for=_own_key_of, own_client_for=own_client_for)
    return _STATE["summariser"]


def _deps() -> dict:
    """Settings, a token cache and the provider key, built once per process."""
    if "key" not in _STATE:
        import os  # noqa: PLC0415

        # 🔴 THE GATE AND THE SEATS MUST SEARCH THE SAME SET. This demanded
        # `GOOGLE_API_KEY` and nothing else, from a time when one vendor served every
        # seat. With the seats on a gateway id it would demand a key no review spends and
        # never demand the one every review needs — `CLAUDE.md` names this exact shape,
        # and names this exact file family as where it was found four times.
        #
        # Derived from `Config`, so a seat that moves takes its credential with it.
        from diffox.config import Config  # noqa: PLC0415

        # SETTINGS FIRST, because one of the seats lives there: `Settings.reader_model`
        # serves the suggestion button and the translation, and the gate below has to
        # demand ITS key too or a box with only the gateway key would start, review, and
        # publish every review without a button or a translation — two features gone,
        # one stderr line each, exactly the failure the gate exists to make loud.
        _token_cache()
        settings = _STATE["settings"]
        cfg = Config()
        spends = provider_keys_needed(cfg, settings)
        keys = {}
        for name, needing in spends.items():
            # BLANK IS ABSENT, the rule `_usable` in the settings module carries in
            # full: an exported
            # `KEY=` passes every presence check and fails at the vendor.
            got = os.environ.get(name, "").strip()
            if needing and not got:
                raise MissingProviderKey(
                    f"{name} is not set, so this worker can review nothing — "
                    f"{', '.join(needing)} needs it. It is exported to the "
                    "engine rather than read from the clone's `.env`, which is what stops "
                    "a customer's file substituting their key for ours."
                )
            keys[name] = got or None
        from diffox.llm.envfile import ANTHROPIC_KEYS  # noqa: PLC0415

        _STATE.update(settings=settings, key=keys["GOOGLE_API_KEY"] or "",
                      openrouter_key=keys["OPENROUTER_API_KEY"],
                      anthropic_key=keys["ANTHROPIC_API_KEY"],
                      # THE BACKUP, `None` when the box holds none: read by the loop above, blank
                      # being absent, and handed on beside the key it backs up (`review_delivery`).
                      anthropic_backup_key=keys[ANTHROPIC_KEYS[1]])
    return _STATE


#: Filled on the FIRST DELIVERY and not at startup, and the difference is not a detail.
#: See `_bot_id`.
_IDENTITY: dict = {}


#: The App's own handle, resolved once per worker process. A dict rather than a module
#: global so a test can clear it; the key is unused.
_MENTION: dict = {}


def _our_mention(deps: dict) -> "str | None":
    """`@diffox-ai`, or `None` when the App could not be read.

    🔴 WHAT THE PAUSED LABEL TELLS A READER TO TYPE, and it is derived rather than spelled
    because the two must be the same string as `webhook._mentions_us` accepts. The literal
    it replaces went on saying `@vipuna` for a day after the App was renamed.

    UNLIKE `_bot_id`, THIS COULD BE RESOLVED AT STARTUP: `GET /app` answers to an App JWT
    and needs no installation. It is cached on first use anyway, so a worker with nothing
    to do makes no call at all.

    A FAILURE IS `None` AND IS NOT REMEMBERED — it is a label, not the review, and this
    sits in front of `post`, where an exception returns the delivery to `pending` and buys
    the whole review a second time. `None` selects the phrasing that names no handle,
    which is the honest answer to "we could not read our own name".
    """
    if "handle" in _MENTION:
        return _MENTION["handle"]
    try:
        handle, _ = derived_identity(deps["settings"])
    except Exception as exc:  # noqa: BLE001 - a label may not cost a review
        print(f"diffox: could not read our own handle ({type(exc).__name__}: {exc})",
              file=sys.stderr)
        return None
    _MENTION["handle"] = handle
    return handle


def _bot_id(deps: dict, installation_id: int, *, resolve=None) -> int:
    """The id our App posts as, resolved once per process and cached.

    🔴 NOT AT STARTUP, BECAUSE IT CANNOT BE. Deriving it takes an INSTALLATION token —
    `GET /users/{slug}[bot]` answers 401 to an App JWT — and a worker booting before its
    first customer has no installation to mint one from. A gate that demanded it at
    startup would refuse to run the service on the day it has nothing to do yet, which is
    a configuration error reported about something that is not configuration.

    By the time a DELIVERY is being handled there is always an installation, because one
    sent it. So the id is resolved here, from that delivery's own installation, and kept.

    A FAILURE RAISES AND IS NOT REMEMBERED. `existing_comment` reads an unknown identity
    as "cannot tell" and posts, so caching a failure would turn the duplicate check off
    for the rest of the process — which is exactly what the `except Exception: bot =
    None` this replaces did, silently, for as long as the service has been running.
    """
    if "bot" not in _IDENTITY:
        from diffox.service.appjwt import app_jwt  # noqa: PLC0415
        from diffox.service.comment import our_bot_id  # noqa: PLC0415

        if resolve is None:
            resolve = our_bot_id
        found = resolve(
            app_jwt=app_jwt(deps["settings"]),
            token=deps["tokens"].get(installation_id).token,
        )
        if found is None:
            raise WorkerError(
                "GitHub answered without a usable identity for this App, so a comment we "
                "posted could not be told from anyone else's — and the duplicate check "
                "is the only thing standing between a retry and a flooded pull request"
            )
        _IDENTITY["bot"] = found
    return _IDENTITY["bot"]


def check_ready() -> None:
    """Build everything the handler needs, so a misconfigured worker refuses to START.

    🔴 THE DOCSTRING ON `MissingProviderKey` CLAIMED THIS AND THE CODE DID NOT DO IT.
    `_deps()` ran on the first DELIVERY, so a missing key was settled as an ordinary
    handler failure and burned one of that delivery's `MAX_ATTEMPTS` — the very outcome
    the class exists to prevent, described in the present tense above code that allowed
    it.

    `worker.main` calls this after resolving `--handler` and before the loop starts.

    🔴 IT SIGNS A JWT, AND IT MAKES NO NETWORK CALL. `app_jwt` reads the private key on
    every call and never caches it, so signing one here is what proves the PEM is
    present, readable and a real RSA key and that `GITHUB_APP_ID` is set — every
    credential this worker cannot start without, and nothing that depends on GitHub being
    up. It is here because it was here BY ACCIDENT before: `_deps` used to mint a JWT on
    its way to the bot-id lookup, and moving that lookup to the first delivery would have
    quietly taken the key check with it. What a gate proves must be written down, or the
    next refactor removes it without anybody noticing.

    🔴 A SETTING THE SERVICE REFUSES IS PASSED ON WITH ITS SENTENCE. `load()` raises
    `ConfigurationError`, which is not a `WorkerError`, so `worker.main` wrote its class name and
    nothing else: a worker refusing a setting (a deployment-wide judgment seat beside the ultra switch, until that seat
    was deleted on 2026-11-23) said `ConfigurationError` and named neither variable. Its text is variable NAMES and the reason
    chosen where it is raised — what the front door's own uncaught start already puts in this same
    journal — and this is the startup path only, so nothing here reaches `last_error`.
    """
    from diffox.service.settings import ConfigurationError  # noqa: PLC0415

    try:
        deps = _deps()
    except ConfigurationError as exc:
        raise WorkerError(str(exc)) from None
    from diffox.service.appjwt import app_jwt  # noqa: PLC0415

    app_jwt(deps["settings"])
    # THE KEY VAULT'S PRIVATE HALF, WHERE THIS WORKER WAS GIVEN ONE: read now, for the reason the App key is signed
    # with above. A path that is set and does not hold a usable key is a deployment mistake, and found here it stops
    # the worker with the variable's name; found at the first review of an installation with a key of its own it
    # would fail that customer's reviews one by one. A worker given no path starts as it always did, and such a
    # review fails saying this worker cannot open the key (`_own_key`).
    if deps["settings"].key_vault_private_key_path:
        try:
            _vault_private_key(deps["settings"])
        except vault.VaultError as exc:
            raise WorkerError(str(exc)) from None


#: The `kind` this service used to write and no longer routes. NOT imported from
#: `states`, which stopped naming it when the grammar left: the value lives here because
#: the only thing that still needs it is the branch that RETIRES a stored row, and a name
#: in the vocabulary would read as a kind the front door can still decide.
_RETIRED_VERDICT_KIND = "verdict"

def review_delivery(conn: Any, delivery: Delivery) -> Optional[int]:
    """`diffox-worker --handler diffox.service.handler:review_delivery`.

    A head that moved is caught HERE and not raised: `worker.run_once` settles every
    exception as a failure, which would send the delivery back to `pending` to be
    reviewed again against the same moved head, forever. The delivery is done and no
    comment is owed.
    """
    # 🔴 A RETIRED KIND IS ANSWERED BEFORE `_deps()`, AND THE ORDER IS THE WHOLE POINT.
    # `/fp`, `/fixed` and `/wontfix` left the product on 2026-09-05 and the arm that filed
    # them went with the grammar — but a row already queued as `'verdict'` outlives the
    # deploy that removed it, and production holds dozens of them. Without this branch such a
    # row falls past every `if` below and lands in `review()`, which CLONES THE REPOSITORY
    # AND PAYS A MODEL to review a comment nobody asked a review for. It would also reach
    # `_deps()` first and fail on `GOOGLE_API_KEY` — a credential the work never used,
    # which is the reason this dispatch was ordered this way in the first place (for the
    # arm that used to stand here).
    #
    # `None`, not a raise: the delivery is DONE. Raising would settle it as a failure and
    # hand it out again until its attempts are exhausted — the ceiling is the queue's and
    # writing a number here would be one more "13 lenses" — with nothing on the other end
    # to hand it to.
    if delivery.kind == _RETIRED_VERDICT_KIND:
        print(f"diffox: delivery {delivery.delivery_id} is a {_RETIRED_VERDICT_KIND}, a "
              "kind this service no longer files; nothing to do", file=sys.stderr)
        return None

    if delivery.kind == KIND_CONSOLE_ASK:
        # THE CONSOLE'S QUESTION (`ask_job`), answered BEFORE `_deps()` for the diary's reason below: it needs an installation
        # token and the Anthropic key and nothing else, and a review's provider key it never uses must not fail it. A missing
        # Anthropic key fails the question alone, and says so on its row (`ask_job.client_for_questions`).
        from diffox.service import ask_job  # noqa: PLC0415 - the console's job, kept off a review's import path

        return ask_job.run(conn, delivery, token_for=lambda i: _token_cache().get(i).token,
                           client_for=ask_job.client_for_questions, own_key_for=_own_key_of)

    if delivery.kind == KIND_CONSOLE_CODE_SCAN:
        # THE CONSOLE'S CODE SCAN (`code_scan_job`), answered BEFORE `_deps()` and before the security checks' branch it
        # shares a tier with: it needs an installation token and the Anthropic key and nothing else, so a review's provider
        # key it never uses must not fail it, and `scan_job` would refuse a kind it does not run.
        from diffox.service import code_scan_job  # noqa: PLC0415 - the console's job, kept off a review's import path

        return code_scan_job.run(conn, delivery, token_for=lambda i: _token_cache().get(i).token,
                                 client_for=code_scan_job.client_for_scans, own_key_for=_own_key_of)

    if delivery.kind in SCAN_KINDS:
        # THE CONSOLE'S SECURITY CHECKS (`scan_job`), answered BEFORE `_deps()` for the question's reason: they need an
        # installation token and osv-scanner, and no model key at all. `_token_cache()` is what puts the settings in
        # `_STATE`, so it is asked first.
        from diffox.service import scan_job  # noqa: PLC0415 - the console's job, kept off a review's import path
        from diffox.service.settings import scans  # noqa: PLC0415

        tokens = _token_cache()
        settings = _STATE["settings"]
        return scan_job.run(conn, delivery, token_for=lambda i: tokens.get(i).token,
                            wants=lambda repo: scans(settings, repo), osv_binary=settings.osv_scanner,
                            osv_db_dir=settings.osv_db_dir)

    if delivery.kind in DIARY_KINDS:
        # THE REPO DIARY'S JOBS READ GITHUB AND WRITE ROWS; none of them is a review, and falling through would hand
        # one to `review()`, which clones a repository and pays a model. Only the summary job calls a model, and its key
        # is checked when it calls (`Summariser.client_for`), so they are all answered BEFORE `_deps()` for the retired
        # kind's reason above: a missing provider key must not fail work that never used it, and a missing Anthropic key
        # fails the summary job alone, loudly (`MissingKeyError`: an attempt is spent and the delivery ends `failed`
        # with the reason).
        summariser = None
        if delivery.kind == KIND_DIARY_SUMMARY:
            summariser = _summariser()
        # A KEYLESS ACCOUNT'S CHANGES ARE RECORDED AND THEIR SUMMARIES WAIT for its key (step 6 of the own-key program).
        tokens = _token_cache()
        return diary_jobs.run(conn, delivery, token_for=lambda i: tokens.get(i).token, summariser=summariser)

    if delivery.kind == KIND_RESOLVE:
        # THE RESOLVE COMMAND (`_resolve_command`), answered BEFORE `_deps()` for the diary's reason above: it needs an
        # installation token and the App's handle and no model key at all, so a review's missing provider key must not
        # fail it. `_token_cache()` is what puts the settings in `_STATE`, so it is asked first.
        target = target_from_body(delivery.event, delivery.body)
        if target is None:
            raise WorkerError(
                f"delivery {delivery.delivery_id} was queued as a resolve command and names no pull request"
            )
        tokens = _token_cache()
        settings = _STATE["settings"]
        return _resolve_command(conn, delivery, target, token=tokens.get(target.installation_id).token,
                                mention=_our_mention(_STATE), default_lang=settings.default_lang,
                                redraw=comment_v2(settings, target.repo))

    if delivery.kind == KIND_REDRAW:
        # A THREAD OF OURS A PERSON RESOLVED OR OPENED AGAIN, or the resolve command's own (`_redraw_page`), answered
        # BEFORE `_deps()` for the resolve command's reason: a token and the App's id, and no model key.
        target = target_from_body(delivery.event, delivery.body)
        if target is None:
            raise WorkerError(f"delivery {delivery.delivery_id} was queued as a redraw and names no pull request")
        tokens = _token_cache()
        settings = _STATE["settings"]
        _redraw_page(conn, target, token=tokens.get(target.installation_id).token, settings=settings,
                     bot_id=lambda: _bot_id({"settings": settings, "tokens": tokens}, target.installation_id))
        return None

    deps = _deps()
    if delivery.kind == KIND_PUBLISH:
        target = target_from_body(delivery.event, delivery.body)
        if target is None:
            raise WorkerError(
                f"delivery {delivery.delivery_id} was queued as a publish command and "
                "names no pull request"
            )
        # NO IDENTITY AND NO MENTION ARE RESOLVED ANY MORE (retired 2026-09-23): the
        # command publishes nothing, so it records no comment id for `_bot_id`'s two
        # GitHub calls to protect, and the front door already decided the comment is a
        # command. It points at no page either (`x.pub_retired`).
        return _publish_command(conn, delivery, target,
                                token=deps["tokens"].get(target.installation_id).token)
    if delivery.kind == KIND_MERGE:
        target = target_from_body(delivery.event, delivery.body)
        if target is None:
            raise WorkerError(
                f"delivery {delivery.delivery_id} was queued as a merge and names no "
                "pull request"
            )
        return _check_merge(conn, delivery, target,
                            token=deps["tokens"].get(target.installation_id).token)
    if delivery.kind == KIND_CAPPED_NOTICE:
        target = target_from_body(delivery.event, delivery.body)
        if target is None:
            raise WorkerError(
                f"delivery {delivery.delivery_id} was queued as a cap notice and names "
                "no pull request"
            )
        token = deps["tokens"].get(target.installation_id).token
        # 🔴 THE HEAD IS RESOLVED HERE, AS `review()` DOES, AND IT WAS NOT. The queued
        # body is the day's FIRST refused delivery, and on a capped day that is very often
        # an `issue_comment` — a payload with no head SHA at all (`identity._EVENT_PATHS`).
        # So `post_status` built `/repos/o/r/statuses/None`, GitHub refused, `lost` named
        # the status and the `WorkerError` sent the job round five times: a `failed` row
        # for a job whose notice HAD been posted, and no status for the refusal the
        # customer was owed. One call fills head and base; a body that already names them
        # (`pull_request`) reaches GitHub not at all.
        target = resolved(target, token=token)
        return _say_capped(conn, target, token=token,
                           settings=deps["settings"], mention=_our_mention(deps),
                           status=post_status, notice=post_refusal_notice)
    if delivery.kind == KIND_NO_KEY_NOTICE:
        # THE FRONT DOOR'S HOLD FOR THE ACCOUNT'S OWN KEY, said on the pull request (`_say_no_key`): `KIND_CAPPED_NOTICE`'s
        # shape, the head resolved for its reason — the held delivery may be a mention, which names no commit.
        target = target_from_body(delivery.event, delivery.body)
        if target is None:
            raise WorkerError(
                f"delivery {delivery.delivery_id} was queued as a key notice and names no pull request"
            )
        token = deps["tokens"].get(target.installation_id).token
        target = resolved(target, token=token)
        return _say_no_key(conn, target, token=token, settings=deps["settings"], mention=_our_mention(deps),
                           status=post_status, notice=post_refusal_notice)
    if delivery.kind == KIND_BASE_CHANGED:
        # A RETARGET: one status on a reviewed head at most, and never a review (`_base_changed`).
        target = target_from_body(delivery.event, delivery.body)
        if target is None:
            raise WorkerError(
                f"delivery {delivery.delivery_id} was queued as a base change and names no pull "
                "request"
            )
        return _base_changed(conn, delivery, target,
                             token=deps["tokens"].get(target.installation_id).token,
                             settings=deps["settings"], status=post_status)
    if delivery.kind == KIND_ADMIT:
        # THE INSTALLATION ID AND NOTHING ELSE from the body: an `installation` event
        # names no pull request, so `target_from_body` has nothing to say about it. The
        # token is the installation's own — the one thing a stranger's installation has
        # already handed us — and `/users/{login}` is a public profile, which is what an
        # installation token is allowed to read.
        try:
            installation_id = json.loads(delivery.body)["installation"]["id"]
        except (ValueError, KeyError, TypeError):
            installation_id = None
        if type(installation_id) is not int:
            raise WorkerError(
                f"delivery {delivery.delivery_id} was queued for admission and names no "
                "installation"
            )
        return _admit(conn, installation_id,
                      token=deps["tokens"].get(installation_id).token)
    if delivery.kind == KIND_HAND_ON:
        # THE QUESTION A MOVED HEAD'S ENDING DID NOT ASK, and no review: one read and at most
        # two rows. Its errors are not caught, so a read that fails is retried like work.
        target = target_from_body(delivery.event, delivery.body)
        if target is None:
            raise WorkerError(
                f"delivery {delivery.delivery_id} was queued to hand on a moved head and names "
                "no pull request"
            )
        # THE LEFT HEAD FROM THE ID, NOT THE BODY: down a chain, a follow-up's own ending
        # leaves the head it was reviewing while its body still names the first delivery's.
        left = handed_on_head(delivery.delivery_id, target)
        if left is None:
            raise WorkerError(
                f"delivery {delivery.delivery_id} was queued to hand on a moved head and its id "
                f"does not name installation {target.installation_id}'s "
                f"{target.repo}#{target.pr}, the pull request its body names"
            )
        return _hand_on(conn, delivery, dataclasses.replace(target, head_sha=left),
                        token=deps["tokens"].get(target.installation_id).token)
    if delivery.kind == KIND_GREET:
        target = target_from_body(delivery.event, delivery.body)
        if target is None:
            raise WorkerError(
                f"delivery {delivery.delivery_id} was queued as a greeting and names no "
                "pull request"
            )
        return _greet(conn, delivery, target,
                      token=deps["tokens"].get(target.installation_id).token,
                      console_url=f"{deps['settings'].public_url}/console",
                      default_lang=deps["settings"].default_lang)
    try:
        return review(
            conn,
            delivery,
            settings=deps["settings"],
            google_api_key=deps["key"],
            openrouter_api_key=deps.get("openrouter_key"),
            anthropic_api_key=deps.get("anthropic_key"),
            anthropic_backup_key=deps.get("anthropic_backup_key"),
            own_key_for=lambda c, inst: _own_key(c, inst, settings=deps["settings"]),
            token_for=lambda inst: deps["tokens"].get(inst).token,
            bot_id_for=lambda inst: _bot_id(deps, inst),
            mention_for=lambda: _our_mention(deps),
        )
    except HeadMovedDuringReview:
        # Recorded by returning cleanly. The `reviews` row still says what it said, and the
        # new head is a different review by `reviews_one_per_head_sha` — reviewed by its own
        # delivery, or by the follow-up the `hand_on` job the ending queued decides it needs
        # (`_hand_on`), which is what makes this safe to drop.
        return None
    except BaseException:  # noqa: BLE001 - the set `worker.run_once` settles, see below
        _settle_what_the_last_attempt_leaves(conn, delivery)
        raise


def _settle_what_the_last_attempt_leaves(conn: Any, delivery: Delivery) -> None:
    """A delivery failing on its LAST handout says on each review it ran and never showed that it ended there.

    🔴 `_review_in`'S GATES SETTLE A PAID, UNPUBLISHED REVIEW, AND A HANDOUT CAN DIE IN FRONT OF THEM. `review` mints a
    token and, for a mention, reads the pull request before it files anything; a GitHub answer of 502 there raises above
    every gate. So a review whose engine ran and whose post fell over, retried into the same outage, ended `failed` with
    the row saying nothing of it. Nothing asked the question once the delivery had no handouts left. Its row is settled
    `already_paid` here: the engine ran, and nothing was published.

    ONLY ON THE LAST ONE. Before it, the delivery may still publish what it ran, and the gates own the ending on every
    handout that reaches them. (This gave the charge back as well, until nothing was charged: cleanup 8d of the own-key
    program.)

    ASKED ON EVERY EXCEPTION THE WORKER SETTLES, `SystemExit` INCLUDED. `worker.run_once` writes the row's ending under
    `except BaseException`, so a last handout ended by one is as terminal as any other; a settlement asked on a narrower
    set than the `failed` it answers would be a gate and its value searching two sets. A worker KILLED is not in either
    set and needs nothing here: its transaction is rolled back.

    ON THE CLAIM'S OWN CONNECTION, so `queue.release` commits the settlement with the `failed` it is about to write.

    A FAILURE HERE DOES NOT REPLACE THE CAUSE. The caller is on its way out with the exception that ended the handout,
    and that is the one the journal and `last_error` must carry; what could not be settled is said beside it, with the
    delivery. The case that reaches the `except` is a transaction the failure itself aborted, in which no statement can
    run until the worker rolls it back.
    """
    from diffox.service.queue import MAX_ATTEMPTS  # noqa: PLC0415

    if delivery.attempts < MAX_ATTEMPTS:
        return
    try:
        for review_id in records.unpublished_reviews_paid_by(conn, delivery.delivery_id):
            records.settle(conn, review_id, "already_paid")
            print(f"diffox: delivery {delivery.delivery_id} ended on its last attempt with "
                  f"review {review_id} run and not published", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - the ending may not replace the cause
        print(f"diffox: delivery {delivery.delivery_id} ended on its last attempt and its unpublished review "
              f"could NOT be settled ({type(exc).__name__}: {exc})", file=sys.stderr)
