"""What a delivery is about, read from a body the front door already routed.

TWO HALVES, AND THE SECOND IS THE ONE THAT MATTERS. The first half pins the parse
against the payload shapes `test_webhook.py` drives the real handler with — the same
fixtures, so this file cannot pass against a payload the front door would reject. The
second half asserts that `identity.target_of` and the FRONT DOOR agree about the same
delivery, by comparing against the `reviews` row `webhook.handle` actually wrote. Two
hand-written derivations of one fact is the duplication CLAUDE.md calls the defect;
`route_of` cannot be reused here because it lives behind `fastapi` and `psycopg`, so what
stops the two drifting is this comparison rather than a shared call.
"""
from __future__ import annotations

import json
import pathlib
from datetime import datetime, timezone

import pytest

from diffox.service.identity import (
    ReviewTarget,
    diary_backfill_id,
    diary_pr_id,
    diary_settle_id,
    diary_start_id,
    follow_up_id,
    followed_head,
    hand_on_id,
    handed_on_head,
    push_from_body,
    push_of,
    target_from_body,
    target_of,
)

# The payload shapes are copied from `test_webhook.py`'s `_pr` and `_comment` on purpose:
# a fixture the author imagined proves the author's idea of the schema, and these two are
# the ones the real handler is driven with all through that file.


def _pr(installation_id=99_501, *, repo="acme/widgets", number=7, sha="0123456789abcdef",
        base="main"):
    return {
        "action": "opened",
        "installation": {"id": installation_id},
        "repository": {"full_name": repo},
        "pull_request": {"number": number, "draft": False, "head": {"sha": sha},
                         "base": {"ref": base}},
        "sender": {"id": 4242, "login": "a-human"},
    }


def _comment(installation_id=99_501, *, repo="acme/widgets", number=7):
    return {
        "action": "created",
        "installation": {"id": installation_id},
        "repository": {"full_name": repo},
        "issue": {"number": number, "pull_request": {"url": "https://example.invalid"}},
        "comment": {"id": 1, "body": "@vipuna please review", "user": {"type": "User"}},
        "sender": {"id": 4242, "login": "someone"},
    }


def _expected(payload, *, head_sha_from):
    """The target `payload` describes, read out of the payload itself.

    Restating `_pr()`'s defaults as literals is a second hand-written copy of the same
    fixture, and the failure mode is the quiet one: change a default and these either go
    stale or keep passing against a value that now means something else. Derived here so
    a fixture change fails loudly at the fixture.
    """
    return ReviewTarget(
        installation_id=payload["installation"]["id"],
        repo=payload["repository"]["full_name"],
        pr=payload[head_sha_from]["number"],
        head_sha=(
            payload["pull_request"]["head"]["sha"]
            if head_sha_from == "pull_request"
            else None
        ),
        base_ref=(
            payload["pull_request"]["base"]["ref"]
            if head_sha_from == "pull_request"
            else None
        ),
    )


def test_a_pull_request_names_a_commit():
    payload = _pr()
    assert target_of("pull_request", payload) == _expected(
        payload, head_sha_from="pull_request"
    )


def test_a_mention_names_a_pull_request_and_NO_commit():
    """🔴 `None` means "the payload does not know", never "there is no head".

    An `issue_comment` body carries no head SHA — `webhook.py` says so three times and
    its mention branch returns a route with no identity at all. A caller must resolve it
    with a GitHub call; what it must not do is review whatever HEAD happens to be.
    """
    payload = _comment()
    got = target_of("issue_comment", payload)
    assert got == _expected(payload, head_sha_from="issue")
    assert got.head_sha is None


def test_an_event_this_module_does_not_know_is_None_rather_than_a_guess():
    assert target_of("push", _pr()) is None


@pytest.mark.parametrize(
    "mutate, why",
    [
        (lambda p: p.pop("installation"), "no installation id"),
        (lambda p: p["installation"].update(id="7"), "installation id as a string"),
        (lambda p: p["installation"].update(id=True), "JSON true is an int in Python"),
        (lambda p: p["installation"].update(id=0), "installation id zero"),
        (lambda p: p["installation"].update(id=-1), "installation id negative"),
        (lambda p: p["repository"].update(full_name="widgets"), "no owner"),
        (lambda p: p["repository"].update(full_name="a/b/c"), "two slashes"),
        (lambda p: p["repository"].update(full_name="/widgets"), "empty owner"),
        (lambda p: p["repository"].update(full_name=""), "empty repo"),
        (lambda p: p["pull_request"].update(number="7"), "pr number as a string"),
        (lambda p: p["pull_request"].update(number=0), "pr number zero"),
        (lambda p: p["pull_request"].update(head={}), "no head sha"),
        (lambda p: p["pull_request"].update(head={"sha": ""}), "empty head sha"),
    ],
)
def test_a_payload_missing_or_mistyping_any_part_is_REFUSED_not_patched(mutate, why):
    """Three of the four fields are enough to build a plausible path into somebody
    else's repository, so a partial target is worse than none. `a/b/c` and `/widgets`
    are the sharp ones: both are strings, both are truthy, and both produce a URL that
    means something other than an error."""
    payload = _pr()
    mutate(payload)
    assert target_of("pull_request", payload) is None, why


def test_a_body_that_is_not_JSON_answers_None_rather_than_raising():
    """The body is bytes from the internet, stored before anything was checked. A
    traceback out of a worker's handler for a body the front door already decided about
    is a delivery that fails for the wrong reason."""
    assert target_from_body("pull_request", b"{not json") is None
    assert target_from_body("pull_request", b"\xff\xfe") is None
    payload = _pr()
    assert target_from_body(
        "pull_request", json.dumps(payload).encode()
    ) == _expected(payload, head_sha_from="pull_request")


def test_owner_and_name_split_the_full_name():
    got = target_of("pull_request", _pr(repo="octo/hello-world"))
    assert (got.owner, got.name) == ("octo", "hello-world")


def test_the_base_ref_travels_with_the_pull_request():
    """🔴 `prepare --base` takes a ref, and defaulting it to the clone's HEAD diffs
    against the DEFAULT branch — so every commit on the pull request's real base reads as
    part of the change."""
    assert target_of("pull_request", _pr(base="dev")).base_ref == "dev"


def test_a_mention_carries_NO_base_ref():
    """The payload does not know, the same as the head sha. `pulls.resolved` fills both
    from one call."""
    assert target_of("issue_comment", _comment()).base_ref is None


def test_a_pull_request_with_a_MISSING_base_still_parses():
    """Not fatal here: `pulls.resolved` can fill it. What must never happen is
    DEFAULTING it, which is the wrong diff rather than a missing one."""
    payload = _pr()
    payload["pull_request"].pop("base")
    got = target_of("pull_request", payload)
    assert got is not None and got.base_ref is None



# --- the size of the change --------------------------------------------------------------


def test_a_pull_request_carries_its_size_and_a_mention_does_not():
    """GitHub counts the change in the payload that queues the review, so the placeholder
    can say `4 files · +212 −38` without cloning anything. A mention names a pull request
    and no counts, and an absent count is `None` — not a zero-file change."""
    payload = _pr()
    payload["pull_request"].update({"changed_files": 4, "additions": 212, "deletions": 38})
    target = target_of("pull_request", payload)
    assert (target.changed_files, target.additions, target.deletions) == (4, 212, 38)

    bare = target_of("pull_request", _pr())
    assert (bare.changed_files, bare.additions, bare.deletions) == (None, None, None)
    assert bare is not None, "a payload without counts still parses"

    mention = target_of("issue_comment", _comment())
    assert (mention.changed_files, mention.additions, mention.deletions) == (None, None, None)


@pytest.mark.parametrize("bad", ["4", 4.0, True, -1, None])
def test_a_count_that_is_not_a_non_negative_int_is_None_and_refuses_nothing_else(bad):
    payload = _pr()
    payload["pull_request"].update({"changed_files": bad, "additions": 1, "deletions": 1})
    target = target_of("pull_request", payload)
    assert target is not None and target.changed_files is None
    assert (target.additions, target.deletions) == (1, 1), "the other two are read on their own"


# --- the author's words ------------------------------------------------------------


def _thread_reply():
    return {"installation": {"id": 7}, "repository": {"full_name": "acme/widgets"},
            "pull_request": {"number": 12, "head": {"sha": "abc123"}, "base": {"ref": "main"}},
            "comment": {"id": 501, "body": "@diffox-ai look again", "in_reply_to_id": 400}}


@pytest.mark.parametrize("event, build, holder", [
    ("pull_request", _pr, "pull_request"),
    ("pull_request_review_comment", _thread_reply, "pull_request"),
    ("issue_comment", _comment, "issue"),
])
def test_every_event_that_names_a_pull_request_carries_its_title_and_body(event, build, holder):
    """The words ride on the object that carries the number: `pull_request` on the two pull
    request events, `issue` on a conversation comment — and for a comment on a pull request
    that issue IS the pull request. A mention is a review too, so all three must reach the
    engine; the measured arms were given these words on every pull request."""
    payload = build()
    payload[holder].update({"title": "Stop double-charging retries",
                            "body": "The retry posted a second debit."})
    got = target_of(event, payload)
    assert (got.title, got.body) == ("Stop double-charging retries",
                                     "The retry posted a second debit.")
    # The same bytes through the worker's door, which is the one the handler uses.
    through = target_from_body(event, json.dumps(payload).encode())
    assert (through.title, through.body) == (got.title, got.body)


@pytest.mark.parametrize("bad", [None, 7, ["x"], {"md": "x"}, True])
def test_words_that_are_not_text_are_ABSENT_and_refuse_nothing_else(bad):
    """A JSON `null` body is the common case — an author who wrote nothing — and it must
    read as absent, not as the string "None" handed to every lens. Nothing about the words
    may refuse the delivery: the identity is complete without them."""
    payload = _pr()
    payload["pull_request"].update({"title": bad, "body": bad})
    got = target_of("pull_request", payload)
    assert got is not None and (got.title, got.body) == (None, None)
    assert got.head_sha == _pr()["pull_request"]["head"]["sha"]


@pytest.mark.parametrize("title, body, want", [
    ("Stop double-charging retries", None, ("Stop double-charging retries", None)),
    (None, "The retry posted twice.", (None, "The retry posted twice.")),
    ("Stop double-charging retries", 7, ("Stop double-charging retries", None)),
])
def test_each_word_is_read_on_its_own(title, body, want):
    """The common mixed case — a real title over a JSON `null` body — and its mirror. Each
    field is judged by itself, so one field's absence cannot take the other with it."""
    payload = _pr()
    payload["pull_request"].update({"title": title, "body": body})
    got = target_of("pull_request", payload)
    assert (got.title, got.body) == want


def test_the_body_stays_out_of_repr_and_out_of_equality():
    """A target printed into the journal must not carry up to 65,536 characters of
    someone else's text, and one pull request at one head is one target whatever its
    description said when the event fired."""
    payload = _pr()
    payload["pull_request"].update({"title": "a title", "body": "a body the journal must not carry"})
    worded = target_of("pull_request", payload)
    assert "acme/widgets" in repr(worded), "positive control: repr does print the identity"
    assert "journal must not carry" not in repr(worded)
    assert "a title" not in repr(worded)
    assert worded == target_of("pull_request", _pr())
    assert hash(worded) == hash(target_of("pull_request", _pr()))


def test_a_thread_reply_names_the_pull_request_WITH_its_head_and_base():
    """`pull_request_review_comment` — a reply under a finding — carries the pull
    request object, so a mention typed there resolves with no GitHub call."""
    payload = {"installation": {"id": 7}, "repository": {"full_name": "acme/widgets"},
               "pull_request": {"number": 12, "head": {"sha": "abc123"}, "base": {"ref": "main"}},
               "comment": {"id": 501, "body": "@diffox-ai look again", "in_reply_to_id": 400}}
    got = target_of("pull_request_review_comment", payload)
    assert (got.installation_id, got.repo, got.pr, got.head_sha, got.base_ref) == \
        (7, "acme/widgets", 12, "abc123", "main")
    assert target_from_body("pull_request_review_comment", json.dumps(payload).encode()) == got


# --- a follow-up's head, carried in its id -----------------------------------------


def _followed(pr=12, head="17d3ae23b8e2dca4f2437213937bc9f818b3ecfa"):
    return ReviewTarget(installation_id=7, repo="acme/widgets", pr=pr, head_sha=head)


def test_a_follow_up_id_reads_back_the_head_it_was_written_for():
    now = _followed()
    body_names = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="gone")
    assert followed_head(follow_up_id(now), body_names) == now.head_sha


@pytest.mark.parametrize("body_names, why", [
    (ReviewTarget(installation_id=8, repo="acme/widgets", pr=12, head_sha="gone"),
     "another installation"),
    (ReviewTarget(installation_id=7, repo="acme/gadgets", pr=12, head_sha="gone"),
     "another repository"),
    (ReviewTarget(installation_id=7, repo="acme/widgets", pr=1, head_sha="gone"),
     "a pull request whose number PREFIXES this one's"),
])
def test_a_follow_up_id_of_ANOTHER_pull_request_reads_back_nothing(body_names, why):
    """The id and the body are two halves of one job; a pair that disagrees is not a head to
    review. The last case is the one a bare `startswith` on the number would get wrong."""
    assert followed_head(follow_up_id(_followed()), body_names) is None, why


@pytest.mark.parametrize("delivery_id", [
    "0f6c1b2e-7a8d-11ef-9c1b-3f0e5b6a7c8d",   # a GitHub delivery guid
    "follow:7:acme/widgets:12:",               # the prefix with no head after it
])
def test_an_id_that_names_no_head_reads_back_nothing(delivery_id):
    assert followed_head(delivery_id, _followed()) is None


def test_a_target_with_no_head_has_no_follow_up_id():
    """An id spelling `None` would queue a review of a commit that does not exist."""
    with pytest.raises(ValueError):
        follow_up_id(_followed(head=None))


def test_a_questions_id_reads_back_the_head_that_was_LEFT_and_only_for_its_own_kind():
    """The question and the follow-up name heads of the same pull request in the same shape;
    each reader answers only for its own prefix, so one kind's row can never be read as the
    other's."""
    left = _followed(head="b28603c1cc9ac06f73c2e1ca791f2bad64647f94")
    body_names = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha="x")
    assert handed_on_head(hand_on_id(left), body_names) == left.head_sha
    assert followed_head(hand_on_id(left), body_names) is None
    assert handed_on_head(follow_up_id(left), body_names) is None
    assert handed_on_head(hand_on_id(left), ReviewTarget(
        installation_id=7, repo="acme/widgets", pr=1, head_sha="x")) is None



# ---------------------------------------------------------------------------------------------
# WHAT A PUSH NAMES. The fixture is a REAL `push` delivery body, not an imagined one.
#
# PROVENANCE. `diary_push_payload.json` was taken on 2026-10-31 from the production
# `webhook_deliveries` table: delivery `0088d740-d573-11f1-8c6e-2ee6e74f2cc6`, received
# 21:35:34Z, the push that created branch `feat/repo-diary-p1` of octo-lab/widgets
# (`created: true`, 18 commits). SANITIZED: the author, committer and pusher names and emails
# and the repository owner's email were replaced by placeholders (`Diary Fixture Author`,
# `author@example.invalid`, `owner@example.invalid`), and the account and repository by
# synthetic ones (`octo-lab/widgets`, user id 1000001, with the logins, URLs and node id that
# follow from them), and the first commit's added design document is named `DIARY.md`;
# nothing else was edited. TRIMMED: the
# `commits` list keeps 3 of the 18 (the first, a middle one, and the last, whose id is
# `after` and `head_commit.id`, as on every real branch push); every other key is the
# delivery's own.
#
# WHAT THE REAL BODY SHOWS, checked on the file and pinned below: every commit carries
# `distinct` and no commit (nor `head_commit`) carries `parents`, so a head's parent count
# cannot come from here; `repository.pushed_at` is a JSON number (epoch seconds), unlike the
# ISO string other events carry; `pusher` holds only `name` and `email`, so the pusher's login
# is `sender.login`; every commit author carries `name`, `email`, `date`, `username`.
#
# DERIVED SHAPES. A test that needs another shape changes the named fields of this body and
# says which; it adds no key the real body lacks.
_PUSH_FIXTURE = pathlib.Path(__file__).with_name("diary_push_payload.json")


def _push_fixture(**top):
    """A fresh copy of the real push body with each given top-level key replaced."""
    payload = json.loads(_PUSH_FIXTURE.read_text(encoding="utf-8"))
    payload.update(top)
    return payload


def test_the_push_fixture_has_the_shape_the_real_delivery_had():
    """The fixture is pinned to the facts read off the real delivery, so a fixture edited
    toward what the code wants fails here instead of passing everywhere."""
    p = _push_fixture()
    assert all("distinct" in c for c in p["commits"])
    assert not any("parents" in c for c in p["commits"]) and "parents" not in p["head_commit"]
    assert type(p["repository"]["pushed_at"]) is int
    assert set(p["pusher"]) == {"name", "email"}
    assert all(set(c["author"]) == {"name", "email", "date", "username"} for c in p["commits"])
    assert p["head_commit"]["id"] == p["after"] == p["commits"][-1]["id"]
    assert len(p["commits"]) >= 2


def test_a_push_names_its_repository_branch_and_commits():
    p = _push_fixture()
    t = push_of(p)
    assert (t.installation_id, t.repository_id) == (p["installation"]["id"], p["repository"]["id"])
    assert (t.repo, t.ref, t.branch, t.tag) == (
        "octo-lab/widgets", "refs/heads/feat/repo-diary-p1", "feat/repo-diary-p1", None)
    assert (t.default_branch, t.deleted, t.after) == ("dev", False, p["after"])
    assert [c.sha for c in t.commits] == [c["id"] for c in p["commits"]]
    first = t.commits[0]
    assert (first.message, first.timestamp) == (p["commits"][0]["message"], p["commits"][0]["timestamp"])
    assert (first.author_name, first.author_login) == ("Diary Fixture Author", "octo-lab")
    assert (t.head_sha, t.head_timestamp) == (p["head_commit"]["id"], p["head_commit"]["timestamp"])


def test_the_pusher_is_the_sender_and_the_push_time_is_the_repositorys_epoch():
    """`pusher` holds a name and an email and no login; `sender.login` is the login.
    `repository.pushed_at` is epoch seconds, read as an aware UTC instant."""
    p = _push_fixture()
    p["sender"]["login"] = "someone-else"
    t = push_of(p)
    assert t.pusher_login == "someone-else" and t.pusher_login != p["pusher"]["name"]
    assert t.pushed_at == datetime.fromtimestamp(p["repository"]["pushed_at"], timezone.utc)
    assert t.pushed_at.isoformat() == "2026-10-31T21:35:32+00:00"


def test_a_commit_without_a_username_has_no_login_and_timestamps_stay_as_written():
    """DERIVED: `commits[1].author.username` deleted, `head_commit.timestamp` set to a `Z`
    instant. The offsets are kept verbatim because `utc_offset_minutes` reads them later."""
    p = _push_fixture()
    del p["commits"][1]["author"]["username"]
    p["head_commit"]["timestamp"] = "2026-10-31T21:35:34Z"
    t = push_of(p)
    assert t.commits[1].author_login is None and t.commits[1].author_name == "Diary Fixture Author"
    assert t.commits[0].author_login == "octo-lab"
    assert t.head_timestamp == "2026-10-31T21:35:34Z"
    assert t.commits[0].timestamp.endswith("+03:00")


def test_a_tag_push_names_its_tag_and_the_tagged_commit():
    """DERIVED: `ref`, `after` (an annotated tag: the tag OBJECT's id, not a commit's) and
    `commits` (a tag push lists none) changed; `head_commit` stays the tagged commit."""
    p = _push_fixture(ref="refs/tags/v0.107", after="a" * 40, commits=[])
    t = push_of(p)
    assert (t.branch, t.tag, t.commits) == (None, "v0.107", ())
    assert t.head_sha == p["head_commit"]["id"] != t.after


def test_a_deleted_ref_is_marked_deleted_and_carries_no_commits():
    """DERIVED: `deleted` true, `after` the zero id, `head_commit` null, `commits` empty
    (and `before` a made-up sha, as on a real deletion, `created` false)."""
    kept = dict(ref="refs/tags/v0.107", deleted=True, after="0" * 40, head_commit=None,
                commits=[], before="b" * 40, created=False)
    t = push_of(_push_fixture(**kept))
    assert t.deleted is True and t.tag == "v0.107" and t.commits == ()
    assert t.head_timestamp is None and t.before == "b" * 40
    # the zero id is no commit: a deletion has no head, branch or tag
    assert t.head_sha is None
    assert push_of(_push_fixture(**{**kept, "ref": "refs/heads/dev"})).head_sha is None


def test_a_deletion_that_still_carries_a_head_commit_has_no_head():
    """DERIVED: only `deleted` set true; `after` and `head_commit` stay the fixture's, a real
    sha. The flag decides on its own, apart from the zero-id and missing-field cases."""
    t = push_of(_push_fixture(deleted=True))
    assert t.deleted is True and t.head_sha is None


def test_a_tag_push_takes_its_head_only_from_head_commit():
    """DERIVED: an annotated tag push with `head_commit` null. `after` is the tag object's
    id, which is no commit, so there is no head to name."""
    t = push_of(_push_fixture(ref="refs/tags/v0.107", after="a" * 40, commits=[], head_commit=None))
    assert t.tag == "v0.107" and t.after == "a" * 40 and t.head_sha is None


def test_a_branch_push_without_head_commit_heads_at_after_unless_after_is_no_object():
    """DERIVED: `head_commit` null. A real `after` is the head; the zero id is none."""
    assert push_of(_push_fixture(head_commit=None)).head_sha == _push_fixture()["after"]
    assert push_of(_push_fixture(head_commit=None, after="0" * 40)).head_sha is None


def test_a_push_says_what_it_replaced_and_whether_it_created_or_forced():
    """The real delivery created its branch: `before` is the zero id (read as None),
    `created` true, `forced` false."""
    real = _push_fixture()
    assert (real["before"], real["created"], real["forced"]) == ("0" * 40, True, False)
    t = push_of(real)
    assert (t.before, t.created, t.forced) == (None, True, False)


def test_a_force_push_names_the_head_it_replaced():
    """DERIVED: `forced` true, `created` false, `before` a made-up sha."""
    t = push_of(_push_fixture(forced=True, created=False, before="f" * 40))
    assert (t.before, t.created, t.forced) == ("f" * 40, False, True)


def test_a_commit_with_an_empty_message_has_no_message():
    """DERIVED: `commits[0].message` set to the empty string."""
    p = _push_fixture()
    p["commits"][0]["message"] = ""
    assert push_of(p).commits[0].message is None


@pytest.mark.parametrize("ref, branch, tag", [
    ("refs/heads/dev", "dev", None),
    ("refs/heads/hotfix/a-b", "hotfix/a-b", None),
    ("refs/tags/v1.2", None, "v1.2"),
    ("refs/tags/rel/2", None, "rel/2"),
    ("refs/notes/commits", None, None),
    ("refs/heads/", None, None),
    ("refs/tags/", None, None),
])
def test_branch_and_tag_read_the_ref_and_a_ref_of_neither_kind_names_neither(ref, branch, tag):
    t = push_of(_push_fixture(ref=ref))
    assert (t.branch, t.tag) == (branch, tag)


_BREAKS = [
    pytest.param(lambda p: p["installation"].update(id=True), id="installation-true"),
    pytest.param(lambda p: p["installation"].update(id=0), id="installation-zero"),
    pytest.param(lambda p: p["installation"].update(id="7"), id="installation-string"),
    pytest.param(lambda p: p.pop("installation"), id="no-installation"),
    pytest.param(lambda p: p["repository"].update(full_name="a/b/c"), id="two-slashes"),
    pytest.param(lambda p: p["repository"].update(full_name="/widgets"), id="empty-owner"),
    pytest.param(lambda p: p["repository"].update(full_name=7), id="name-not-text"),
]


@pytest.mark.parametrize("breaks", _BREAKS)
def test_a_push_and_a_pull_request_refuse_the_same_identities(breaks):
    """`push_of` and `target_of` read the installation and the repository name through one
    function, so a payload one refuses the other refuses for the same reason."""
    push, pr = _push_fixture(), _pr()
    breaks(push)
    breaks(pr)
    assert push_of(push) is None and target_of("pull_request", pr) is None


@pytest.mark.parametrize("breaks", [
    pytest.param(lambda p: p["repository"].update(id=0), id="repo-id-zero"),
    pytest.param(lambda p: p["repository"].update(id=True), id="repo-id-true"),
    pytest.param(lambda p: p["repository"].update(id="501"), id="repo-id-string"),
    pytest.param(lambda p: p["repository"].pop("id"), id="repo-id-missing"),
    pytest.param(lambda p: p.pop("ref"), id="no-ref"),
    pytest.param(lambda p: p.update(ref=""), id="empty-ref"),
    pytest.param(lambda p: p.update(ref=3), id="ref-not-text"),
    pytest.param(lambda p: p.pop("after"), id="no-after"),
    pytest.param(lambda p: p.update(after=""), id="empty-after"),
    pytest.param(lambda p: p.pop("deleted"), id="no-deleted-flag"),
    pytest.param(lambda p: p.update(deleted="false"), id="deleted-not-a-bool"),
    pytest.param(lambda p: p.pop("created"), id="no-created-flag"),
    pytest.param(lambda p: p.update(created=1), id="created-not-a-bool"),
    pytest.param(lambda p: p.pop("forced"), id="no-forced-flag"),
    pytest.param(lambda p: p.update(forced="true"), id="forced-not-a-bool"),
    pytest.param(lambda p: p.update(commits=None), id="commits-not-a-list"),
    pytest.param(lambda p: p["commits"][1].pop("id"), id="a-commit-without-an-id"),
    pytest.param(lambda p: p["commits"].append("c3"), id="a-commit-that-is-not-an-object"),
])
def test_a_push_without_a_usable_identity_is_None(breaks):
    payload = _push_fixture()
    breaks(payload)
    assert push_of(payload) is None


def test_a_missing_optional_is_None_and_never_a_value():
    """Everything below is absent on some real delivery, and each reads `None`, not `""`
    or `0`. DERIVED: the named keys deleted."""
    p = _push_fixture()
    del p["repository"]["default_branch"]
    del p["repository"]["pushed_at"]
    del p["sender"]
    del p["head_commit"]
    del p["before"]
    del p["commits"][0]["message"], p["commits"][0]["timestamp"], p["commits"][0]["author"]
    t = push_of(p)
    assert t.default_branch is None and t.pushed_at is None and t.pusher_login is None
    assert t.before is None
    assert (t.head_sha, t.head_timestamp) == (p["after"], None)
    assert (t.commits[0].message, t.commits[0].timestamp) == (None, None)
    assert (t.commits[0].author_name, t.commits[0].author_login) == (None, None)


@pytest.mark.parametrize("bad", ["1793482532", 1793482532.5, True, -1, None])
def test_a_push_time_that_is_not_epoch_seconds_is_None_and_refuses_nothing(bad):
    p = _push_fixture()
    p["repository"]["pushed_at"] = bad
    t = push_of(p)
    assert t is not None and t.pushed_at is None


def test_a_push_never_prints_someone_elses_commit_messages():
    t = push_of(_push_fixture())
    assert max(len(c.message) for c in t.commits) > 40
    # two layers, each asserted alone so that removing either one fails here
    assert "commits=" not in repr(t) and not any(c.message in repr(t) for c in t.commits)
    assert not any(c.message in repr(c) or c.author_name in repr(c) for c in t.commits)


def test_a_push_is_still_not_a_pull_request_target():
    """`claim_next` takes a pull request's lock from `target_from_body`; a push names none."""
    assert target_of("push", _push_fixture()) is None
    assert target_from_body("push", json.dumps(_push_fixture()).encode()) is None


def test_a_push_body_reads_like_its_payload():
    p = _push_fixture()
    assert push_from_body(json.dumps(p).encode()) == push_of(p)


@pytest.mark.parametrize("body", [b"not json", b'{"ref": "\xff"}', b"[]", b"null", b""])
def test_an_unreadable_push_body_is_None(body):
    assert push_from_body(body) is None


def test_the_diary_job_ids():
    assert diary_pr_id(7, 501, 12) == "diary-pr:7:501:12"
    assert diary_settle_id(7, 501, "c2") == "diary-settle:7:501:c2"
    assert diary_settle_id(7, 501, "c2", 0) == "diary-settle:7:501:c2"
    assert diary_settle_id(7, 501, "c2", 2) == "diary-settle:7:501:c2:2"
    assert diary_start_id(7) == "diary-start:7" and diary_start_id(7, "d-9") == "diary-start:7:d-9"
    assert diary_backfill_id(7, 501, 0) == "diary-backfill:7:501:0"
    assert diary_backfill_id(7, 501, 3) == "diary-backfill:7:501:3"


def test_the_diary_job_ids_do_not_collide_across_kinds_or_repositories():
    ids = {diary_pr_id(7, 501, 12), diary_pr_id(7, 502, 12), diary_pr_id(8, 501, 12),
           diary_settle_id(7, 501, "c2"), diary_settle_id(7, 501, "c2", 1), diary_settle_id(7, 502, "c2"),
           diary_start_id(7), diary_start_id(7, "k"), diary_backfill_id(7, 501, 0), diary_backfill_id(7, 501, 1)}
    assert len(ids) == 10


def test_a_settle_id_that_names_no_push_is_refused():
    """An id spelling an empty `after` would collide with every other empty one of its
    repository; the module's other job ids refuse an empty head the same way."""
    with pytest.raises(ValueError):
        diary_settle_id(7, 501, "")


def test_the_diary_summary_id_names_the_change_and_the_kind_of_row():
    from diffox.service.identity import diary_summary_id

    assert diary_summary_id(7, 501, "c2", "pr") == "diary-summary:7:501:c2:pr"
    assert diary_summary_id(7, 501, "c2", "commit") == "diary-summary:7:501:c2:commit"
    ids = {diary_summary_id(7, 501, "c2", "pr"), diary_summary_id(7, 501, "c2", "commit"),
           diary_summary_id(7, 502, "c2", "pr"), diary_summary_id(8, 501, "c2", "pr"),
           diary_summary_id(7, 501, "c3", "pr"), diary_pr_id(7, 501, 2), diary_start_id(7)}
    assert len(ids) == 7
