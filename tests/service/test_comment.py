"""Posting a review from a worker: what is sent, and what a missing id means.

No network and no `service` extra beyond what `render` needs: `request` is injected.
What is under test is the JOIN — that the renderer's output reaches the right endpoint
under the right identity, and that a POST GitHub accepted but did not name is refused
rather than reported as success.

THE PLACEHOLDER-TO-SUMMARY HALF ("the placeholder, and editing it into the result") IS D1 OF 2026-10-12, WHICH THE ONE-REVIEW-BLOCK DESIGN REVERSES
INSIDE `DIFFOX_ONE_BLOCK_REPOS` ONLY (spec 2026-10-20: B1 and B2 — the placeholder is taken off the page when the block
is up, and B3 posts none on a later round). `post_pending`, `edit_comment` and `post_review` are unchanged and still do
what that section asserts for every repository outside the switch, and inside it for a round with no block to write
into (B1, and the fallbacks of B3 and B4). What the switch changes is what the handler asks of them: the placeholder
deleted once the block is up (B2) is `tests/service/test_one_block_on_the_page.py`, and the banner that replaces
the placeholder on a later round (B3) is `tests/service/test_the_block_says_what_is_happening.py`.
"""
from __future__ import annotations

import pytest

from diffox.comment import MARKER
from diffox.comment import summary
from diffox.comment.summary import PENDING_MARKER
from diffox.service.comment import (
    CommentListingTruncated,
    CommentNotPosted,
    edit_comment,
    existing_comment,
    is_ours,
    nothing_to_say,
    our_bot_id,
    post_pending,
    post_review,
)
from diffox.service.github import GitHubError
from diffox.service.identity import ReviewTarget


def _target(head="abc1234"):
    return ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha=head)


def _report():
    return {
        "funnel": {"lens_yields": {"Bugs": 1}, "published": 1, "after_corridor": 1},
        "models": {"finder": "gemini-3.7-flash"},
        "coverage": {},
    }


def _answering(payload, record=None, status=201):
    def _request(method, path, *, token, body=None, accept=None):
        if record is not None:
            record.append({"method": method, "path": path, "token": token, "body": body})
        return status, payload
    return _request


def test_the_comment_goes_to_the_pull_requests_issue_endpoint_under_the_given_token():
    calls = []
    target = _target()
    answer = {"id": 998877}
    got = post_review(
        target, token="ghs_install", report=_report(), lang="en",
        request=_answering(answer, calls),
    )
    # Derived from the fixtures, not restated: a changed target or answer would
    # otherwise make these asserts a coincidence rather than a check.
    assert got == answer["id"]
    assert calls[0]["method"] == "POST"
    assert calls[0]["path"] == f"/repos/{target.repo}/issues/{target.pr}/comments"
    assert calls[0]["token"] == "ghs_install"


def test_the_body_is_the_RENDERERS_output_and_carries_its_marker():
    """Not a second rendering: this module calls `diffox.comment.render`, which is
    the same function the CI job's summary script called while there were two transports."""
    calls = []
    post_review(_target(), token="t", report=_report(), lang=None,
                request=_answering({"id": 1}, calls))
    body = calls[0]["body"]["body"]
    assert MARKER in body
    assert is_ours(body)


def test_an_answer_with_NO_comment_id_is_refused_rather_than_reported_as_success():
    """🔴 The CI job's summary script exited 0 on every failure it could have — right for an
    Actions job, and in a worker it would read as "the comment was written" when nothing was.
    Design §6.4: the worker verifies that the comment was actually posted, not the exit
    code. The id is the only thing that proves it."""
    with pytest.raises(CommentNotPosted):
        post_review(_target(), token="t", report=_report(), lang="en",
                    request=_answering({}))


@pytest.mark.parametrize(
    "payload",
    [{}, {"id": None}, {"id": "998877"}, {"id": 1.5}, {"id": True}, {"id": False}],
)
def test_an_id_that_is_not_an_INT_is_not_an_id(payload):
    """A string id would be stored and then never match the integer GitHub returns
    later, so the outcome loop would silently stop resolving that comment."""
    with pytest.raises(CommentNotPosted):
        post_review(_target(), token="t", report=_report(), lang="en",
                    request=_answering(payload))


#: A diagnostic complete enough that `_link` builds a permalink: it needs a path and a
#: line, and the renderer needs a repo and a sha from the target.
_LINKABLE = [{
    "message": "something is wrong here",
    "location": {"path": "src/app.py", "range": {"start": {"line": 42}}},
}]


def test_the_head_sha_reaches_the_renderer_so_findings_can_carry_permalinks():
    """🔴 THIS ASSERTION USED TO END IN `or True`, so it passed whatever the code did —
    a test that asserts nothing, which is the defect CLAUDE.md names two green tests for.
    It now uses a diagnostic complete enough for `_link` to build a permalink, and
    asserts the sha is IN it.

    `render` prints a plain `L42` instead of a permalink when it has no sha, which is a
    silent loss the design doc names — so this is the test that would catch the sha not
    being forwarded.
    """
    calls = []
    target = _target(head="deadbeef1234")
    post_review(target, token="t", report=_report(), diagnostics=_LINKABLE, lang="en",
                request=_answering({"id": 1}, calls))
    body = calls[0]["body"]["body"]
    assert target.head_sha in body
    assert f"blob/{target.head_sha}/src/app.py" in body


def test_a_target_with_NO_sha_still_renders_rather_than_raising():
    """A mention that could not be resolved must not cost the comment as well."""
    calls = []
    post_review(_target(head=None), token="t", report=_report(), diagnostics=_LINKABLE,
                lang="en", request=_answering({"id": 2}, calls))
    body = calls[0]["body"]["body"]
    assert "blob/" not in body, "a permalink with no commit would be a fabricated URL"


def test_the_report_has_no_default() -> None:
    """A caller that does not know what the review held must not be handed "nothing".

    `report` carries what the installation's own choices kept off the pull request (`summary.settings_held`), and a default
    would read an unmeasured report as an empty one — the `.get(x) or default` shape a release round found in the
    two arguments that stood beside it, `dead_lenses` and `incomplete`, until they went with the lens engine's sentinels
    (2026-11-25). POSITIVE CONTROL: `lang`, which may default, does — so the instrument reads defaults at all.
    """
    import inspect

    from diffox.service.comment import review_description as described

    for fn in (nothing_to_say, described):
        assert inspect.signature(fn).parameters["report"].default is inspect.Parameter.empty, fn.__name__
    assert inspect.signature(described).parameters["lang"].default is None


@pytest.mark.parametrize("diagnostics,clean", [
    ([], True),                          # read the diff, found nothing
    ([{"severity": "ERROR"}], False),    # something to say
    (None, False),                       # NOBODY READ THEM — not a clean bill
])
def test_nothing_to_say_keeps_the_states_apart(diagnostics, clean):
    """🔴 `None` IS NOT AN EMPTY LIST, and this predicate decides whether a 👍 goes on a
    pull request. `review_description` has drawn that line since it was written ("a
    missing artifact is not zero findings... `None` means nobody read them; an empty list
    means the review read them and there were none"), and a thumb is a stronger claim
    than a label: it says the change is fine.

    Agents that died and a verification that did not finish were two more states this table kept apart, read off the lens
    engine's sentinels (`dead_lenses`, `incomplete`), until that engine was deleted and they went on 2026-11-25.
    """
    # `{}`: a report that says nothing was held — what the settings held is the NEXT file's question
    # (`test_the_settings_held_is_not_clean.py`), and this table is about the run's own states.
    assert nothing_to_say(diagnostics, {}) is clean


def test_is_ours_reads_the_marker_from_the_RENDERER_and_not_a_retyped_string():
    assert is_ours(f"blah {MARKER} blah")
    assert not is_ours("somebody else's comment")
    assert not is_ours("")
    assert not is_ours(None)


# --- never twice for the same commit -------------------------------------------


#: The id our App posts as. Derived in production by `our_bot_id`; a literal here so the
#: tests can say what "ours" means.
_BOT = 424242


def _ours(body, ident=2):
    return {"id": ident, "body": body, "user": {"id": _BOT, "type": "Bot"}}


def _theirs(body, ident=9):
    return {"id": ident, "body": body, "user": {"id": 7, "type": "User"}}


def _listing(*pages, record=None):
    """Answer successive comment pages. `&page=`, not `page=`: the path carries
    `per_page=100` first and the shorter needle matches that."""
    def _request(method, path, *, token, body=None, accept=None):
        if record is not None:
            record.append(path)
        page = int(path.split("&page=")[1]) if "&page=" in path else 1
        return 200, {"items": list(pages[page - 1]) if page <= len(pages) else []}
    return _request


#: Two real 40-character heads, because the guard compares against one. A short
#: hand-written stand-in would let a body that carries only `sha[:7]` satisfy the test
#: by accident, which is the defect this fixture exists to expose.
_HEAD = "9f2c41ab07d3e5b6c8a10e4d2b7f60395c81ea47"
_ANOTHER_HEAD = "0b3d5f7a91c2e4681d0a3b5c7e9f10234a6b8c0d"


def _rendered(head, *, diagnostics=None, inline_placed=None):
    """A body the RENDERER actually produced, taken through `post_review`'s own call.

    🔴 THE FIXTURE THIS REPLACES WAS HAND-WRITTEN — `f"{MARKER} about deadbeef"` — and it
    agreed with the guard and with nothing else. `summary.render` prints `sha[:7]` in the
    footer and the 40-character sha only inside the permalinks it builds for findings NOT
    placed inline, so a clean review and an all-inline one carry no full sha anywhere and
    `_covers`'s `head_sha in body` could never match one. CLAUDE.md: "A fixture must be
    verified against a real artifact. A green test over a fixture the author imagined
    proves the author's idea of the schema, not the data."
    """
    calls = []
    post_review(_target(head=head), token="t", report=_report(),
                diagnostics=diagnostics or [], inline_placed=inline_placed, lang="en",
                request=_answering({"id": 1}, calls))
    return calls[0]["body"]["body"]


@pytest.mark.parametrize("shape", ("clean", "every finding placed inline"))
def test_our_own_comment_for_THIS_head_is_found(shape):
    """🔴 A POST cannot be undone and the transaction commits after it, so a process that
    dies in between rolls the claim back — the delivery is claimed again and posts a
    SECOND comment about the same commit.

    🔴 AND THE TWO SHAPES THAT CARRY NO FULL SHA ARE THE POINT. A review that found
    nothing, and one whose every finding went inline, print the head only as `sha[:7]` —
    so the guard read a body it could never match and the flood it exists to stop was
    open on exactly the reviews most likely to be re-claimed.
    """
    listed = None if shape == "clean" else _LINKABLE
    placed = (None if shape == "clean"
              else {r["id"] for r in summary._finding_rows(_LINKABLE)})
    body = _rendered(_HEAD, diagnostics=listed, inline_placed=placed)
    rows = [_theirs("somebody else's comment", 1), _ours(body)]

    assert existing_comment(_target(head=_HEAD), token="t", bot_id=_BOT,
                            request=_listing(rows)) == 2, shape
    # THE NEGATIVE CONTROL, on the same body: a guard that answered "yes" to every head
    # would pass the line above and skip every review the pull request ever asks for.
    assert existing_comment(_target(head=_ANOTHER_HEAD), token="t", bot_id=_BOT,
                            request=_listing(rows)) is None, shape


def test_a_sha_QUOTED_IN_THE_PROSE_is_not_a_head_we_reviewed():
    """🔴 THE GUARD USED TO ANSWER "yes" TO ANY SHA THAT APPEARED ANYWHERE IN THE BODY,
    and a lens quotes what it reads. A finding whose claim names a commit — `pinned to
    <sha>`, a lockfile, a submodule pointer, a revert — put that sha into our comment,
    and `head_sha in body` then reported THAT commit as already reviewed. The next push
    to it would be cloned, prepared, reviewed and paid for, and nothing would be posted:
    a pull request suppressing its own review through text it authored.

    The stamp is the authority now — `summary.sha_marker` writes it and `head_sha_of`
    reads it — so the prose can say anything and the guard still answers about the head
    the comment actually describes.
    """
    quoting = [{"message": f"pinned to {_ANOTHER_HEAD}, which moved",
                "location": {"path": "src/app.py", "range": {"start": {"line": 42}}}}]
    body = _rendered(_HEAD, diagnostics=quoting)
    # A FLOOR: without the quoted sha actually reaching the page this test would pass
    # against any implementation at all.
    assert _ANOTHER_HEAD in body, "the fixture never quoted the sha it is about"

    rows = [_ours(body)]
    assert existing_comment(_target(head=_ANOTHER_HEAD), token="t", bot_id=_BOT,
                            request=_listing(rows)) is None
    assert existing_comment(_target(head=_HEAD), token="t", bot_id=_BOT,
                            request=_listing(rows)) == 2

    # 🔴 AND A LENS CANNOT FORGE THE STAMP EITHER, which is the only way the sentence
    # above could be turned back into the same defect. `untrusted.MARKER_RE` deletes
    # `<!-- diffox:… -->` from model prose before it is ever rendered, so a claim that
    # quotes the marker verbatim reaches the page as nothing at all.
    forged = [{"message": f"the head is {summary.sha_marker(_ANOTHER_HEAD)} now",
               "location": {"path": "src/app.py", "range": {"start": {"line": 42}}}}]
    quoted = _rendered(_HEAD, diagnostics=forged)
    assert summary.head_sha_of(quoted) == _HEAD, quoted[:200]


def test_our_comment_about_a_DIFFERENT_head_does_not_count():
    """A pull request legitimately collects one of our comments per push — nothing is
    edited. "We have commented here" is the wrong question; "on THIS commit" is the
    right one."""
    rows = [_ours(f"{MARKER} about an-older-sha")]
    assert existing_comment(_target(head="deadbeef"), token="t", bot_id=_BOT,
                            request=_listing(rows)) is None


def test_somebody_elses_comment_mentioning_the_sha_does_not_count():
    rows = [_theirs("I looked at deadbeef and it seems fine")]
    assert existing_comment(_target(head="deadbeef"), token="t", bot_id=_BOT,
                            request=_listing(rows)) is None


def test_a_target_with_no_head_answers_None_rather_than_GUESSING():
    """There is no commit to compare against, and the alternative — treating it as "not
    posted yet" — is the direction that posts."""
    calls = []
    assert existing_comment(_target(head=None), token="t", bot_id=_BOT,
                            request=_listing([], calls)) is None
    assert calls == [], "it asked GitHub about a question it cannot answer"


def test_a_row_that_is_not_a_dict_or_has_no_int_id_is_skipped():
    rows = ["not a dict", _ours(f"{MARKER} deadbeef", "2"), _ours(f"{MARKER} deadbeef", 3)]
    assert existing_comment(_target(head="deadbeef"), token="t", bot_id=_BOT,
                            request=_listing(rows)) == 3


def test_ANOTHER_USER_copying_the_marker_and_the_sha_cannot_silence_the_reviewer():
    """🔴 THE MARKER AND THE SHA ARE BOTH PUBLIC — they are in every comment we post. A
    user with nothing but comment permission could paste both into a comment of their own,
    and without an author check `existing_comment` would report the review as already
    posted and the worker would skip it. A pull request could suppress its own review.

    🔴 AND THE STAMP IS PUBLIC TOO, SO THE IMPOSTOR COPIES THE WHOLE BODY. This test used
    to hand-write `f"{MARKER} deadbeef …"`, which carries no `<!-- diffox:sha= -->` at
    all — so an implementation that trusted the stamp BEFORE asking who wrote it would
    still have passed here while handing the worker an impostor's comment id and skipping
    the review. The forgery is now the real artifact, byte for byte. Found by this
    project's own product on the pull request that added the stamp.
    """
    body = _rendered(_HEAD)
    assert summary.head_sha_of(body) == _HEAD, "the forgery copies nothing forgeable"

    assert existing_comment(_target(head=_HEAD), token="t", bot_id=_BOT,
                            request=_listing([_theirs(body)])) is None
    # THE POSITIVE CONTROL: the very same body under OUR id is found, so the `None` above
    # is the author check firing and not a body the guard could never match.
    assert existing_comment(_target(head=_HEAD), token="t", bot_id=_BOT,
                            request=_listing([_ours(body)])) == 2


def test_a_match_on_the_SECOND_page_is_found():
    """A busy pull request carries more than 100 comments, and a match read as "none"
    lets the worker post a duplicate — the whole failure this function prevents."""
    page1 = [_theirs(f"filler {i}", i) for i in range(100)]
    page2 = [_ours(f"{MARKER} deadbeef", 555)]
    assert existing_comment(_target(head="deadbeef"), token="t", bot_id=_BOT,
                            request=_listing(page1, page2)) == 555


def test_no_bot_id_means_CANNOT_TELL_and_therefore_POST():
    """"Cannot tell" is not "not ours". Declining to post because we could not check is a
    review that silently never arrives; a duplicate is only noise."""
    calls = []
    assert existing_comment(_target(head="deadbeef"), token="t", bot_id=None,
                            request=_listing([_ours(f"{MARKER} deadbeef")], record=calls)) is None
    assert calls == [], "it spent a request on a question it could not answer"


def test_the_bot_id_is_DERIVED_from_the_app_and_never_configured():
    """A configured id can be wrong; a derived one cannot. `GET /app` names the slug and
    the bot user is `{slug}[bot]`."""
    seen = []

    def _request(method, path, *, token, body=None, accept=None):
        seen.append(path)
        if path == "/app":
            return 200, {"slug": "vipuna"}
        return 200, {"id": 424242}

    assert our_bot_id(app_jwt="jwt", token="ghs_x", request=_request) == 424242
    assert seen == ["/app", "/users/vipuna[bot]"]


@pytest.mark.parametrize("app_answer, user_answer", [
    ({}, {"id": 1}), ({"slug": ""}, {"id": 1}), ({"slug": "x"}, {}),
    ({"slug": "x"}, {"id": "1"}), ({"slug": "x"}, {"id": True}),
])
def test_an_unusable_answer_gives_None_rather_than_a_wrong_identity(app_answer, user_answer):
    def _request(method, path, *, token, body=None, accept=None):
        return 200, (app_answer if path == "/app" else user_answer)

    assert our_bot_id(app_jwt="jwt", token="ghs_x", request=_request) is None


def test_running_OFF_THE_END_of_the_pages_is_a_STATE_and_not_an_answer():
    """🔴 `None` means "we have not commented on this head". A page cap read as that
    answer posts a duplicate on exactly the pull request that already carries the most
    comments — the one where flooding is least welcome.

    The cap stays, because the alternative is an unbounded loop against a page count
    somebody else controls. What changed is that reaching it is said out loud.
    """
    full = [_theirs("x", i) for i in range(100)]
    with pytest.raises(CommentListingTruncated) as caught:
        existing_comment(_target(head="deadbeef"), token="t", bot_id=_BOT,
                         request=_listing(*[full] * 3), max_pages=3)
    # The number in the message is DERIVED from the cap it was called with, so a change
    # to `max_pages` cannot leave the operator reading a stale figure.
    assert str(3 * 100) in str(caught.value)


def test_a_SHORT_page_still_ends_the_search_with_a_real_answer():
    """The truncation state must not swallow the ordinary end of the list: a page with
    fewer than 100 rows is the last one, and "not found" there is a measurement."""
    full = [_theirs("x", i) for i in range(100)]
    assert existing_comment(_target(head="deadbeef"), token="t", bot_id=_BOT,
                            request=_listing(full, [_theirs("last", 999)]),
                            max_pages=5) is None


def test_the_TWO_CALLS_carry_TWO_DIFFERENT_CREDENTIALS():
    """🔴 THE DEFECT THIS EXISTS FOR RAN IN PRODUCTION FROM THE DAY IT SHIPPED. An App
    JWT is accepted by the `/app` family and by NOTHING else: `GET /users/{slug}[bot]`
    answers **401** to it, measured against GitHub on 2026-08-26. The caller wrapped the
    whole function in `except Exception: bot = None`, so the duplicate-comment check was
    never once armed and no record anywhere said so.

    🔴 AND THE FIRST TEST WRITTEN FOR THIS FIX DID NOT CATCH IT. That one patched
    `our_bot_id` itself and asserted what reached the stub, so putting the defect back —
    the user lookup handed the JWT again — left the whole suite green. A test that
    replaces the function under test asserts the author's idea of it. This one calls the
    real function and reads what each REQUEST was given.
    """
    seen = []

    def _recording(method, path, *, token, body=None, accept=None):
        seen.append((path, token))
        return (200, {"slug": "vipuna"}) if path == "/app" else (200, {"id": 320895844})

    assert our_bot_id(app_jwt="the-jwt", token="ghs_install",
                      request=_recording) == 320895844

    # The WHOLE sequence, not a dict of it: `dict(seen)` would hide a repeated request
    # for either path, and this function's own docstring says it makes two calls.
    assert seen == [
        ("/app", "the-jwt"),
        ("/users/vipuna[bot]", "ghs_install"),
    ], seen


# ------------------------------------------------------- the row's own description


def test_a_MISSING_findings_artifact_is_not_ZERO_findings():
    """🔴 THE EXACT MISTAKE THE ACTIONS PATH MADE ONCE. It printed "0 findings" when the
    artifact was absent — which is what a CLEAN review says — so the row sat beside a
    missing comment claiming everything was fine. `CLAUDE.md` calls that the most
    expensive defect class in this repository.
    """
    from diffox.service.comment import review_description

    absent = review_description(None, {})
    clean = review_description([], {})
    assert absent == "review produced no findings artifact"
    assert clean == "no findings"
    # THE RULE, not the two strings: whatever they say, they may never say it the same
    # way. An assertion on the literals alone goes green the day somebody makes them
    # match while "fixing" the wording.
    assert absent != clean


def _diag(severity="WARNING", path="src/a.py"):
    return {"severity": severity, "location": {"path": path}, "message": "x"}


def test_the_description_says_HOW_MUCH_IS_WAITING_AND_WHERE():
    """🔴 IT USED TO SAY `8 findings · $0.42 · 91s`, and two of those three are ours
    rather than the reader's. This line sits inside the MERGE BOX — above the comment,
    before any click — so it is the first thing anybody reads about a review and often the
    only thing. The price and the wall clock change nothing a reader does.
    """
    from diffox.service.comment import review_description

    assert review_description(
        [_diag("ERROR"), _diag("ERROR"), _diag(), _diag(path="src/b.py")], {}
    ) == "2 critical · 2 warnings · 2 files"
    assert review_description([_diag("ERROR")], {}) == "1 critical · 1 file"
    assert review_description([_diag(), _diag()], {}) == "2 warnings · 1 file"
    assert review_description([_diag()], {}) == "1 warning · 1 file", (
        "a warning takes a real plural: its count is `{n}`, which the plural slot follows")


def test_the_word_is_the_CLASS_WORD_and_never_BLOCKING():
    """`_STATES` refuses `failure` by construction because `CLAUDE.md` forbids this bot
    gating a merge. A word that implies it may not appear on the surface that CAN be made
    required by branch protection — the rule and the vocabulary have to agree.

    THE WORD IS THE CLASS'S, the badge's own (in Turkish "kritik", not "ciddi": one word
    for a class everywhere). It said "serious" while the badge said
    "blocking", which this rule could not let into the merge box; "critical" says how much a
    finding matters and nothing about stopping a merge."""
    from diffox.comment import i18n
    from diffox.service import comment

    body = comment.review_description([_diag("ERROR")], {})
    # 🔴 THE POSITIVE CONTROL, WITHOUT WHICH THE REST PROVES NOTHING. CLAUDE.md: "an
    # `assert not found` carries a positive control and a floor." The first version of
    # this test had only the refusals below, so a line reading `1 error · 1 file` — or an
    # empty string — would have satisfied a test whose NAME is about the class word.
    assert "critical" in body.lower(), (
        f"the status line does not use the word this test is named for: {body!r}")
    assert i18n.t("x.sev_blocking", "en").lower() in body.lower(), (
        f"the status line's word is not the badge's: {body!r}")
    for forbidden in ("blocking", "blocked", "must fix", "fails"):
        assert forbidden not in body.lower(), (
            f"the status line implies it gates a merge: {body!r}")


def test_the_PRICE_no_longer_reaches_the_status_line_at_all():
    """The mutation for the change above is re-adding money, and it would be invisible to
    the assertions on counts. `report` is now ignored entirely, so the strongest thing to
    assert is that NOTHING in it can move the string.

    ⚠️ This replaces a test that existed because `bool` is a subclass of `int` and a JSON
    `true` was stored as an id here once. Its subject left this function with the money;
    the lesson lives on wherever a number is still read from an artifact, and this function
    no longer reads one.
    """
    from diffox.service.comment import review_description

    plain = review_description([_diag("ERROR"), _diag()], {})
    for report in ({"dollars": 0.42, "seconds": 91},
                   {"dollars": True, "seconds": False},
                   {"dollars": None}, {"anything": "at all"}):
        assert review_description([_diag("ERROR"), _diag()], report) == plain


def test_the_state_is_ALWAYS_success_because_the_bot_MUST_NOT_GATE_A_MERGE():
    """`CLAUDE.md`: precision (~0.547) measures agreement with a human reviewer, not
    correctness. A commit status can be made required by branch protection, so a
    `failure` here would turn a ~1-in-10 wrong finding into a blocked merge.
    """
    from diffox.service.comment import post_status
    from diffox.service.identity import ReviewTarget

    sent = {}

    def _request(method, path, *, token, body=None, accept=None):
        sent.update(method=method, path=path, body=body)
        return 201, {}

    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12,
                          head_sha="deadbeef", base_ref="main")
    post_status(target, token="t", description="2 findings · $0.20",
                target_url="https://example.invalid/c", request=_request)
    assert sent["method"] == "POST"
    assert sent["path"] == "/repos/acme/widgets/statuses/deadbeef"
    assert sent["body"]["state"] == "success"
    assert sent["body"]["context"] == "diffox"
    assert sent["body"]["description"] == "2 findings · $0.20"


def test_FAILURE_is_refused_BY_CONSTRUCTION_and_not_by_convention():
    """🔴 `CLAUDE.md`: "The reviewer bot must never gate a merge." A commit status sits in
    the same list as the CI gates and can be made required by branch protection, so a
    `failure` would turn a ~1-in-10 wrong finding into a blocked merge.

    The rule used to live in a docstring. A rule in a docstring rots — this repository
    rewrote one such note five times in sixteen days and every version was correct when
    written. This one is a `ValueError`.
    """
    import pytest

    from diffox.service.comment import _STATES, post_status
    from diffox.service.identity import ReviewTarget

    assert "failure" not in _STATES and "error" not in _STATES
    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12,
                          head_sha="deadbeef", base_ref="main")

    def _never(*_a, **_k):
        raise AssertionError("a refused state must not reach GitHub")

    for state in ("failure", "error", "Success", ""):
        with pytest.raises(ValueError, match="not a state this project writes"):
            post_status(target, token="t", description="x", state=state,
                        request=_never)


def test_PENDING_says_the_review_is_RUNNING_and_nothing_more():
    from diffox.service.comment import post_status
    from diffox.service.identity import ReviewTarget

    sent = {}

    def _request(method, path, *, token, body=None, accept=None):
        sent.update(body=body)
        return 201, {}

    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12,
                          head_sha="deadbeef", base_ref="main")
    post_status(target, token="t", description="reviewing…", state="pending",
                request=_request)
    assert sent["body"]["state"] == "pending"
    assert sent["body"]["context"] == "diffox"
    # No `target_url` yet: there is no comment to link to.
    assert "target_url" not in sent["body"]


def test_the_POSTER_REFUSES_TO_RENDER_WITHOUT_KNOWING_THE_LANGUAGE():
    """`lang` is REQUIRED, and `None` is a value rather than an omission.

    An installation that has chosen nothing passes `None` and means it — the service
    default answers. What must not be possible is FORGETTING the argument: this function
    is reached only from a hosted review, which always knows its installation, and a
    default would silently hand the render the WORKER's environment instead. That is the
    defect this whole change exists to close, so it is closed at the signature and not
    only in a test of the one caller that exists today.
    """
    import inspect

    sig = inspect.signature(post_review)
    lang = sig.parameters["lang"]
    assert lang.default is inspect.Parameter.empty, (
        "`lang` grew a default, so a caller can omit it and fall back to the worker's "
        "own environment without saying so")
    assert lang.kind is inspect.Parameter.KEYWORD_ONLY, (
        "`lang` must be keyword-only: positionally it could be filled by accident")


# --- the placeholder, and editing it into the result --------------------------------

def test_the_placeholder_is_posted_and_its_id_returned():
    seen = []

    def request(method, path, *, token=None, body=None):
        seen.append((method, path, body))
        return 201, {"id": 7788}

    got = post_pending(_target(), token="t", lang="en", request=request)
    assert got == 7788
    method, path, body = seen[0]
    assert method == "POST" and path.endswith("/issues/12/comments")
    assert PENDING_MARKER in body["body"]


def test_a_placeholder_without_an_id_is_refused_like_a_review_comment_is():
    # `type(...) is int` and not `isinstance`: a JSON `true` would be stored as comment id
    # 1, and every later attempt to edit that comment would rewrite somebody else's.
    def request(*a, **k):
        return 201, {"id": True}

    with pytest.raises(CommentNotPosted):
        post_pending(_target(), token="t", lang="en", request=request)


def test_editing_a_comment_uses_PATCH_on_the_comment_itself():
    seen = []

    def request(method, path, *, token=None, body=None):
        seen.append((method, path, body))
        return 200, {"id": 7788}

    edit_comment(_target(), 7788, "the result", token="t", request=request)
    assert seen == [("PATCH", "/repos/acme/widgets/issues/comments/7788",
                     {"body": "the result"})]


def test_an_edit_that_fails_is_raised_and_never_swallowed():
    # The caller decides what a lost edit costs — here it is a placeholder left saying a
    # review is still running, which is a lie the caller can answer by posting instead.
    def request(*a, **k):
        raise GitHubError("gone", status=404)

    with pytest.raises(GitHubError):
        edit_comment(_target(), 7788, "x", token="t", request=request)


def test_post_review_EDITS_when_it_is_given_a_comment_to_edit():
    # ONE RENDER, TWO TRANSPORTS. The placeholder is turned into the result rather than
    # replaced by it, and a second function that built the same body would be the
    # duplication CLAUDE.md calls the defect.
    seen = []

    def request(method, path, *, token=None, body=None):
        seen.append((method, path))
        return 200, {"id": 7788}

    got = post_review(_target(), token="t", report=_report(), lang="en", edit_id=7788,
                      request=request)
    assert got == 7788
    assert seen == [("PATCH", "/repos/acme/widgets/issues/comments/7788")]


def test_post_review_still_POSTS_when_there_is_nothing_to_edit():
    # Positive control: without it the test above passes on a function that always edits.
    seen = []

    def request(method, path, *, token=None, body=None):
        seen.append(method)
        return 201, {"id": 99}

    assert post_review(_target(), token="t", report=_report(), lang="en",
                       request=request) == 99
    assert seen == ["POST"]


def test_an_edited_review_carries_the_SUMMARY_marker_and_not_the_placeholder_one():
    # The edit is what makes the duplicate guard able to see this head as reviewed. A
    # PATCH that left the placeholder's marker in place would leave the review invisible
    # to `existing_comment` — and the next delivery would review the same commit again.
    bodies = []

    def request(method, path, *, token=None, body=None):
        bodies.append(body["body"])
        return 200, {"id": 7788}

    post_review(_target(), token="t", report=_report(), lang="en", edit_id=7788,
                request=request)
    assert MARKER in bodies[0]
    assert PENDING_MARKER not in bodies[0]


def test_a_failed_edit_FALLS_BACK_to_posting_rather_than_losing_the_review():
    """🔴 THE PLACEHOLDER MUST NOT BECOME A NEW WAY TO LOSE A REVIEW.

    `edit_id` names a comment that existed a minute ago. It can be gone — deleted by a
    maintainer, or by anything else that touches a thread — and a PATCH to a deleted
    comment is a 404. Raising here would abandon the whole review: the delivery returns
    to `pending`, the retry finds the SAME recorded id, tries the SAME dead PATCH, and
    the third attempt hits the already-paid guard. Nothing is ever published.

    That is exactly the shape of the outage this repository lived through on 2026-08-29,
    arriving through a feature added to make the surface friendlier, and caught before it
    shipped.

    THE REVIEW IS WORTH MORE THAN THE THREAD BEING TIDY. A second comment is noise; a
    review nobody ever sees is the product not working.
    """
    from diffox.service.github import GitHubError

    calls = []

    def request(method, path, *, token=None, body=None):
        calls.append(method)
        if method == "PATCH":
            raise GitHubError("gone", status=404)
        return 201, {"id": 4242}

    got = post_review(_target(), token="t", report=_report(), lang="en", edit_id=999,
                      request=request)
    assert got == 4242
    assert calls == ["PATCH", "POST"]


# --- reactions ---------------------------------------------------------------------------


def test_a_reaction_is_left_on_the_pull_request_and_its_id_comes_back():
    from diffox.service.comment import react
    seen = {}

    def request(method, path, *, token=None, body=None):
        seen.update(method=method, path=path, body=body)
        return 201, {"id": 555, "content": "eyes"}

    assert react(_target(), "eyes", token="t", request=request) == 555
    assert seen["method"] == "POST" and seen["body"] == {"content": "eyes"}
    assert seen["path"].endswith("/issues/12/reactions") or "/reactions" in seen["path"]


def test_a_reaction_this_service_does_not_leave_is_refused_before_any_call():
    from diffox.service.comment import react
    with pytest.raises(ValueError):
        react(_target(), "rocket", token="t", request=lambda *a, **k: (201, {"id": 1}))


def test_a_reaction_that_github_refuses_is_None_and_a_journal_line_not_an_exception(capsys):
    from diffox.service.comment import react
    from diffox.service.github import GitHubError

    def request(*a, **k):
        raise GitHubError("POST refused (403)", status=403)

    assert react(_target(), "eyes", token="t", request=request) is None
    assert "no eyes reaction" in capsys.readouterr().err


def test_taking_a_reaction_back_deletes_by_id_and_never_raises(capsys):
    from diffox.service.comment import unreact
    from diffox.service.github import GitHubError
    seen = {}

    def request(method, path, *, token=None, body=None):
        seen.update(method=method, path=path)
        return 204, {}

    assert unreact(_target(), 555, token="t", request=request) is True
    assert seen["method"] == "DELETE" and seen["path"].endswith("/reactions/555")

    def refuse(*a, **k):
        raise GitHubError("DELETE refused (404)", status=404)

    assert unreact(_target(), 555, token="t", request=refuse) is False
    assert "reaction 555 left" in capsys.readouterr().err


def test_a_reaction_on_a_comment_hits_the_table_the_event_came_from():
    """A thread reply lives under `/pulls/comments/`, a conversation comment under
    `/issues/comments/`; the caller says which, from the event, and the id never decides."""
    from diffox.service.comment import react_to_comment
    from diffox.service.identity import ReviewTarget
    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc")
    calls = []

    def request(method, path, *, token=None, body=None):
        calls.append((method, path, body))
        return 201, {"id": 4242}

    assert react_to_comment(target, 501, "eyes", review_comment=True, token="t",
                            request=request) == 4242
    assert react_to_comment(target, 77, "eyes", review_comment=False, token="t",
                            request=request) == 4242
    assert [c[1] for c in calls] == ["/repos/acme/widgets/pulls/comments/501/reactions",
                                     "/repos/acme/widgets/issues/comments/77/reactions"]
    assert all(c[0] == "POST" and c[2] == {"content": "eyes"} for c in calls)
    with pytest.raises(ValueError):
        react_to_comment(target, 1, "rocket", review_comment=True, token="t", request=request)

