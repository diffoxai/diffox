"""Resolving a head, and refusing to publish against one that moved.

No network: `request` is injected. What is under test is which call is made, when it is
SKIPPED, and what the two refusals say.
"""
from __future__ import annotations

import pytest

from diffox.service.identity import ReviewTarget
from diffox.service.pulls import HeadUnreadable, head_sha, moved, resolved, reviewable_now, words_now


def _target(head_sha_value=None, base_ref=None):
    return ReviewTarget(
        installation_id=7, repo="acme/widgets", pr=12, head_sha=head_sha_value,
        base_ref=base_ref,
    )


def _answering(payload, record=None):
    def _request(method, path, *, token, body=None, accept=None):
        if record is not None:
            record.append({"method": method, "path": path, "token": token})
        return 200, payload
    return _request


def test_the_head_is_read_from_the_pull_request_endpoint():
    calls = []
    got = head_sha(
        _target(), token="ghs_x", request=_answering({"head": {"sha": "abc"}}, calls)
    )
    assert got == "abc"
    assert calls[0]["method"] == "GET"
    assert calls[0]["path"] == "/repos/acme/widgets/pulls/12"
    assert calls[0]["token"] == "ghs_x"


@pytest.mark.parametrize(
    "payload, why",
    [
        ({}, "no head at all"),
        ({"head": {}}, "head without a sha"),
        ({"head": {"sha": ""}}, "empty sha"),
        ({"head": {"sha": 12345}}, "sha is not a string"),
        ({"head": None}, "head is null"),
    ],
)
def test_an_answer_with_no_usable_head_is_REFUSED(payload, why):
    """A review with no commit to anchor to would publish against whatever HEAD happens
    to be — which is exactly what the `reviews_one_per_head_sha` constraint exists to
    make impossible."""
    with pytest.raises(HeadUnreadable):
        head_sha(_target(), token="t", request=_answering(payload))


def test_a_mention_gets_its_head_AND_its_base_resolved():
    """ONE CALL FILLS BOTH. A mention names neither a commit nor a base, and asking twice
    for one object is two chances for them to disagree about which revision they
    describe."""
    calls = []
    before = _target(None)
    got = resolved(
        before, token="t",
        request=_answering({"head": {"sha": "deadbee"}, "base": {"ref": "dev"}}, calls),
    )
    assert got.head_sha == "deadbee"
    assert got.base_ref == "dev"
    # The count AND what was asked. A duplicated count assertion stood here — the same
    # line twice, which is one assertion and one decoration — and it could not tell one
    # call for the right object from one call for the wrong one.
    assert [(c["method"], c["path"]) for c in calls] == [
        ("GET", "/repos/acme/widgets/pulls/12")
    ], calls
    # Everything else survives the fill-in — read from the INPUT rather than restated,
    # so a change to `_target`'s values cannot make this assert a coincidence.
    assert (got.installation_id, got.repo, got.pr) == (
        before.installation_id, before.repo, before.pr
    )


def test_a_pull_request_that_ALREADY_named_a_commit_is_not_re_read():
    """🔴 NOT AN OPTIMISATION. A `pull_request` delivery names the head the EVENT was
    about. Re-reading it here would review a NEWER commit than the one that triggered the
    delivery, and `reviews_one_per_head_sha` would then let one push be reviewed twice
    under two SHAs. A moved head is supposed to be noticed by `moved()`, as a refusal.
    """
    calls = []
    got = resolved(
        _target("original", base_ref="dev"), token="t",
        request=_answering({"head": {"sha": "newer"}, "base": {"ref": "main"}}, calls),
    )
    assert got.head_sha == "original"
    assert got.base_ref == "dev"
    assert calls == [], "the payload already named a commit and GitHub was asked anyway"


def test_an_unchanged_head_answers_None():
    assert moved(
        _target("same"), token="t", request=_answering({"head": {"sha": "same"}})
    ) is None


def test_a_moved_head_answers_WHICH_commit_overtook_it():
    """A bool would leave "cancelled, head moved" with no second half — a record that
    cannot say what overtook the review it threw away."""
    assert moved(
        _target("old"), token="t", request=_answering({"head": {"sha": "new"}})
    ) == "new"


def test_the_base_comes_from_the_same_answer_as_the_head():
    """`seen` is how a caller about to publish learns the base the pull request names NOW
    (`handler._review_in`, `states.KIND_BASE_CHANGED`) — from the read the freshness check
    makes anyway, so one request answers both and the two cannot describe two revisions."""
    calls, seen = [], {}
    got = moved(_target("same"), token="t", seen=seen,
                request=_answering({"head": {"sha": "same"}, "base": {"ref": "release"}}, calls))
    assert got is None
    assert seen == {"base_ref": "release"}
    assert [(c["method"], c["path"]) for c in calls] == [("GET", "/repos/acme/widgets/pulls/12")]


@pytest.mark.parametrize("payload", [{"head": {"sha": "same"}},
                                     {"head": {"sha": "same"}, "base": {"ref": ""}},
                                     {"head": {"sha": "same"}, "base": None}])
def test_an_answer_that_names_no_base_leaves_seen_without_one(payload):
    """ABSENT, NOT A VALUE: a caller reads `seen` with `in`, and a base nobody named must not
    read as a base the pull request moved to — `None` or `""` written here would."""
    seen = {}
    assert moved(_target("same"), token="t", seen=seen, request=_answering(payload)) is None
    assert seen == {}


@pytest.mark.parametrize("flag, draft", [(True, True), (False, False), ("true", False), (None, False)])
def test_the_draft_flag_comes_from_the_same_answer_by_the_routers_reading(flag, draft):
    """`seen["draft"]` is how a row that promises the next push a review learns that a push to this pull request
    would not be reviewed (`handler._base_changed_line`): from the answer the freshness check reads anyway, and by
    the reading the router refuses a draft's push with (`is_draft`) — `true` and nothing truthy in its place."""
    calls, seen = [], {}
    assert moved(_target("same"), token="t", seen=seen, request=_answering(
        {"head": {"sha": "same"}, "base": {"ref": "release"}, "draft": flag}, calls)) is None
    assert seen == {"base_ref": "release", "draft": draft}
    assert len(calls) == 1, "one read for the head, the base and the flag"


@pytest.mark.parametrize("user, seen_as", [({"login": "dependabot[bot]", "type": "Bot"}, "dependabot[bot]"),
                                           ({"login": None}, None), ({"type": "User"}, "absent"), (None, "absent")])
def test_the_author_comes_from_the_same_answer_as_the_login_the_router_reads(user, seen_as):
    """`seen["opened_by"]` is the `user.login` the router's dependency-bot predicate reads
    (`webhook.is_a_dependency_bot`), handed on AS THE ANSWER SPELLS IT so that predicate is the
    one that judges it — and written only where the answer names a login, so an answer that
    does not is "not named", never somebody."""
    calls, seen = [], {}
    payload = {"head": {"sha": "same"}, **({} if user is None else {"user": user})}
    assert moved(_target("same"), token="t", seen=seen, request=_answering(payload, calls)) is None
    assert seen == ({} if seen_as == "absent" else {"opened_by": seen_as})
    assert len(calls) == 1, "one read for the head and the author"


def test_the_retargets_read_gives_the_draft_flag_too_and_only_when_it_asks():
    """`resolved` asks only when a field is missing — the retarget's job blanks both so that it does — and what it
    read lands in `seen`. A target that named both asks nothing, and `seen` is left empty: an absent key, never a
    value nobody read."""
    calls, seen = [], {}
    got = resolved(_target(), token="t", seen=seen, request=_answering(
        {"head": {"sha": "now"}, "base": {"ref": "release"}, "draft": True}, calls))
    assert (got.head_sha, got.base_ref) == ("now", "release")
    assert seen == {"base_ref": "release", "draft": True} and len(calls) == 1
    untouched: dict = {}
    resolved(_target("named", "main"), token="t", seen=untouched, request=_answering({"draft": True}, calls))
    assert untouched == {} and len(calls) == 1, "named both: no read, nothing seen"


def test_asking_whether_an_UNRESOLVED_target_moved_is_an_ERROR_and_not_False():
    """🔴 The falsy default would report every unresolved mention as FRESH — an absent
    value read as a measured one, which is this repository's recurring defect class."""
    calls = []
    with pytest.raises(HeadUnreadable):
        moved(_target(None), token="t", request=_answering({"head": {"sha": "x"}}, calls))
    assert calls == [], "it must refuse before spending a request"


def test_a_pull_request_with_no_BASE_is_refused_rather_than_defaulted():
    """🔴 Diffing against the clone's default branch instead would review the BASE
    BRANCH'S OWN COMMITS as if this author had written them — measured on this
    repository, `dev` was twenty-four commits ahead of `main`."""
    with pytest.raises(HeadUnreadable) as caught:
        resolved(_target(None), token="t", request=_answering({"head": {"sha": "abc"}}))
    assert "base ref" in str(caught.value)


# --- `reviewable_now`: where a pull request stands for a follow-up of a moved head ---
#
# The answers are shaped like a real pull request's, read with `gh api` on 2026-09-14:
# `state` a string, `draft` a boolean, the head and base nested, the size three integers.


def _standing(**overrides):
    answer = {"number": 12, "state": "open", "draft": False, "head": {"sha": "new"},
              "base": {"ref": "dev"}, "changed_files": 16, "additions": 771, "deletions": 72}
    answer.update(overrides)
    return answer


def test_an_open_pull_request_answers_its_CURRENT_head_base_and_size_from_ONE_call():
    calls = []
    before = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="old",
                          base_ref="main", changed_files=1, additions=2, deletions=3)
    got = reviewable_now(before, token="t", request=_answering(_standing(), calls))
    assert (got.head_sha, got.base_ref) == ("new", "dev")
    assert (got.changed_files, got.additions, got.deletions) == (16, 771, 72)
    assert (got.installation_id, got.repo, got.pr) == (before.installation_id, before.repo,
                                                      before.pr)
    assert [(c["method"], c["path"]) for c in calls] == [("GET", "/repos/acme/widgets/pulls/12")]


@pytest.mark.parametrize("answer, why", [
    (_standing(draft=True), "a draft"),
    (_standing(state="closed"), "closed"),
    ({k: v for k, v in _standing().items() if k != "state"}, "no state at all"),
])
def test_a_pull_request_an_automatic_review_may_not_look_at_answers_None(answer, why):
    """`None` and not a target: what would be reviewed there is a draft, a closed pull
    request, or an answer that does not say it is open — and saying nothing spends nothing."""
    assert reviewable_now(_target("old"), token="t", request=_answering(answer)) is None, why


def test_an_ABSENT_draft_is_not_a_draft_as_the_front_door_reads_it():
    """`webhook.route_of` skips only `draft is True`. Two places deciding about drafts must
    not disagree about an absent field, so the positive control is the same answer with the
    field present and true."""
    absent = {k: v for k, v in _standing().items() if k != "draft"}
    assert reviewable_now(_target("old"), token="t", request=_answering(absent)) is not None
    assert reviewable_now(_target("old"), token="t",
                          request=_answering(_standing(draft=True))) is None


@pytest.mark.parametrize("answer, says", [
    (_standing(head={}), "head sha"),
    (_standing(head={"sha": ""}), "head sha"),
    (_standing(base={}), "base ref"),
])
def test_an_open_pull_request_with_no_usable_head_or_base_is_REFUSED(answer, says):
    with pytest.raises(HeadUnreadable) as caught:
        reviewable_now(_target("old"), token="t", request=_answering(answer))
    assert says in str(caught.value)


def test_an_answer_naming_ANOTHER_pull_request_still_describes_the_one_asked_for():
    """The path named the pull request; a `number` in the body that disagrees is not a
    reason to review some other one."""
    got = reviewable_now(_target("old"), token="t", request=_answering(_standing(number=99)))
    assert got.pr == 12


@pytest.mark.parametrize("body, read", [("These tests stay.", "These tests stay."), (None, None), (7, None)],
                         ids=["text", "null", "not-text"])
def test_the_words_are_the_title_and_body_of_the_pull_request_endpoint(body, read):
    """`handler._words_now`'s read: one GET of the pull request, with the token it is handed; a body GitHub answers
    `null` (an author who wrote nothing) reads as absent, as a payload's does."""
    calls = []
    got = words_now(_target(), token="ghs_x",
                    request=_answering({"title": "Keep two tests", "body": body}, calls))
    assert got == ("Keep two tests", read)
    assert calls == [{"method": "GET", "path": "/repos/acme/widgets/pulls/12", "token": "ghs_x"}]


@pytest.mark.parametrize("payload", [{}, {"title": None, "body": "x"}, {"title": 3}], ids=["none", "null", "number"])
def test_an_answer_without_a_TITLE_is_refused_so_the_caller_keeps_its_copy(payload):
    """GitHub gives every pull request a title, so an answer without one is an answer whose shape moved — refused,
    never read as "the author removed the title"."""
    with pytest.raises(HeadUnreadable, match="without a title"):
        words_now(_target(), token="t", request=_answering(payload))
