# tests/service/test_the_living_block_is_found_from_github.py
"""The review block can be found again from GitHub alone (R5), and what asks for it is behind a switch.

NO COLUMN HOLDS A REVIEW ID, and none is added: the block is the newest review of ours whose body carries
the summary's marker, read from `GET /pulls/{n}/reviews`. That is what survives the process that posted it.

THE SWITCH (`DIFFOX_ONE_BLOCK_REPOS`) IS THE FIRST HALF OF EVERY HANDLER TEST HERE. A repository outside it
must not be asked anything: the duplicate guard, the status link and the lookup are all inert there, and the
tests that say so hand the handler a lookup that fails the test if it is called.
"""
from __future__ import annotations

import pytest

from diffox import arms, naming
from diffox.comment import summary
from diffox.service import comment as C
from diffox.service import handler, records
from diffox.service.handler import review
from diffox.service.github import GitHubError
from diffox.service.identity import ReviewTarget
from diffox.service.settings import ConfigurationError, _one_block_repos, load, one_block
from tests.service.test_a_paid_review_refused_by_a_gate_is_refunded import (  # noqa: F401 - fixtures by name
    _credit, _rid, _World, seeded,
)
from diffox.service.states import KIND_MENTION_ULTRA
from tests.service.test_handler import (
    keyed, _Delivery, _Settings, _mention_body, _quiet_addressed, _quiet_judge, _quiet_notice, _quiet_react, _quiet_react_comment,
    _quiet_supersede, _quiet_unreact,
)

BOT = 99
H1 = "1" * 40
H2 = "2" * 40
_TARGET = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha=H2, base_ref="main")
_REVIEWS = "/repos/acme/widgets/pulls/12/reviews"


def _body(sha=H1, upgrade=None, banner=None, extra=""):
    """A block's body the way the renderer writes it: the summary, under a banner while something happens."""
    md = summary.MARKER + summary.sha_marker(sha) + summary.upgrade_marker(upgrade) + extra + "\n### findings"
    return summary.block_body(md, banner=banner)


def _review(review_id, body, *, user=BOT, state="COMMENTED", node=None):
    return {"id": review_id, "node_id": node or f"PRR_{review_id}", "user": {"id": user},
            "body": body, "state": state}


class _GitHub:
    """A pull request's reviews and the comments under each, served as GitHub serves them: lists come back
    through `github.request` wrapped as `{"items": [...]}`, a page at a time."""

    def __init__(self, reviews, comments=None):
        self.reviews, self.comments, self.calls = list(reviews), dict(comments or {}), []
        self.fail: dict = {}

    def __call__(self, method, path, *, token=None, body=None):
        self.calls.append((method, path))
        assert method == "GET", f"reading the block must write nothing, got {method} {path}"
        base, _, query = path.partition("?")
        page = int(dict(p.split("=") for p in query.split("&"))["page"])
        per = int(dict(p.split("=") for p in query.split("&"))["per_page"])
        for fragment, error in self.fail.items():
            if fragment in base:
                raise error
        if base == _REVIEWS:
            rows = self.reviews
        else:
            review_id = int(base.removeprefix(_REVIEWS + "/").removesuffix("/comments"))
            rows = [{"id": c, "body": "finding"} for c in self.comments.get(review_id, [])]
        return 200, {"items": rows[(page - 1) * per: page * per]}

    def reads(self):
        return [path.partition("?")[0] for _m, path in self.calls]


def _found(github, *, bot_id=BOT):
    return C.living_block(_TARGET, token="t", bot_id=bot_id, request=github)


# --- finding the block -------------------------------------------------------------------------

def test_the_newest_marked_review_of_ours_is_the_living_block():
    github = _GitHub([_review(10, _body(H1)), _review(20, _body(H2)), _review(15, _body(H1))],
                     comments={20: [201, 202], 10: [101]})

    block = _found(github)

    assert block == C.LivingBlock(20, "PRR_20", H2, [201, 202])
    assert block.id == 20 and block.node_id == "PRR_20" and block.sha == H2 and block.comment_ids == [201, 202]
    assert f"{_REVIEWS}/20/comments" in github.reads(), "the block's own comments are what is read"
    assert all(f"/reviews/{other}/" not in path for other in (10, 15) for path in github.reads()), (
        "and the older blocks' are not")


def test_a_review_a_person_wrote_with_our_marker_text_is_not_ours():
    """The marker is public, in every block we post (`_written_by`'s reason). Read as the living block, a
    pasted one would make a stranger's review the thing this bot edits and moves."""
    forged = _review(30, _body(H2), user=4242)
    ours = _review(20, _body(H1))

    assert _found(_GitHub([ours, forged], comments={20: [1]})).id == 20
    assert _found(_GitHub([forged])) is None
    assert _found(_GitHub([_review(30, _body(H2))], comments={30: [1]})).id == 30, "POSITIVE CONTROL"


def test_an_unknown_identity_finds_nothing_and_asks_nothing():
    github = _GitHub([_review(20, _body(H1))])

    assert _found(github, bot_id=None) is None
    assert github.calls == [], "there is no author to compare the answer with"


def test_a_review_emptied_by_a_move_is_skipped():
    """A move empties the old block's body before its comments go (`remove_review`), and a body that was
    emptied and could not be removed further stays on the page as an empty review."""
    emptied = _review(30, "")
    github = _GitHub([_review(20, _body(H1)), emptied], comments={20: [5]})

    assert _found(github).id == 20, "the newest review is empty, so the newest MARKED one is"
    assert _found(_GitHub([emptied])) is None


def test_a_block_posted_before_the_switch_is_not_the_living_block():
    """B8: those reviews are headed by "`sha` · N bulgu yazıldı" and carry no marker. They are left as they
    are, and a lookup that found one would edit a heading nobody meant to rewrite."""
    old = _review(10, handler._review_body(3, H1, "tr"))
    assert summary.MARKER not in old["body"], "the fixture is a real pre-switch heading"

    assert _found(_GitHub([old])) is None
    assert _found(_GitHub([old, _review(20, _body(H2))], comments={20: [1]})).id == 20, "POSITIVE CONTROL"


def test_a_pointer_a_folded_block_and_a_pending_review_are_not_the_living_block():
    pointer = _review(10, summary.pointer_body("tr"))
    folded = _review(11, summary.superseded_body(_body(H1), lang="en", url=None))
    pending = _review(12, _body(H2), state="PENDING")

    assert _found(_GitHub([pointer, folded, pending])) is None, (
        "the pointer has no marker, the fold says a newer one replaced it, and a pending review is on no page")
    assert _found(_GitHub([pointer, folded, pending, _review(13, _body(H2))], comments={13: [1]})).id == 13


def test_a_banner_over_the_summary_does_not_hide_the_block():
    banner = summary.banner_reviewing(H2, H1, "tr")

    block = _found(_GitHub([_review(20, _body(H1, banner=banner))], comments={20: [7]}))

    assert block is not None and block.sha == H1, "the stamp is the summary's, and the banner names the NEW commit"


def test_a_block_whose_body_lost_its_sha_marker_is_still_found_with_no_sha():
    """`None` is a third state and not another commit (`head_sha_of`): the caller decides what to do with it."""
    stripped = summary.MARKER + "\n### findings"

    block = _found(_GitHub([_review(20, stripped)], comments={20: [7]}))

    assert block == C.LivingBlock(20, "PRR_20", None, [7])


def test_a_command_s_block_says_which_review_it_is():
    block = _found(_GitHub([_review(20, _body(H2, upgrade="ultra"))], comments={20: [7]}))

    assert block.upgrade == "ultra"
    assert _found(_GitHub([_review(20, _body(H2))], comments={20: [7]})).upgrade is None


def test_every_page_of_reviews_and_of_comments_is_read(monkeypatch):
    """The newest review is on the LAST page, so a scan that stopped at a match would hand back an old block."""
    monkeypatch.setattr(C, "_PAGE", 2)
    reviews = [_review(i, _body(H1)) for i in (10, 11)] + [_review(20, _body(H2))]
    github = _GitHub(reviews, comments={20: [1, 2, 3]})

    block = _found(github)

    assert block.id == 20 and block.comment_ids == [1, 2, 3]
    assert [p for p in github.reads() if p == _REVIEWS] == [_REVIEWS, _REVIEWS], "two pages of reviews"


def test_a_listing_that_runs_past_the_cap_raises_and_is_not_none(monkeypatch):
    """`None` is "there is no block"; a page cap read as that posts a second block on the pull request that
    most needs one (`CommentListingTruncated`'s reason)."""
    monkeypatch.setattr(C, "_PAGE", 1)
    github = _GitHub([_review(i, _body(H1)) for i in range(1, 6)])

    with pytest.raises(C.CommentListingTruncated):
        C.living_block(_TARGET, token="t", bot_id=BOT, request=github, max_pages=3)


@pytest.mark.parametrize("which", ["reviews", "comments"])
def test_a_read_that_does_not_answer_raises_and_is_not_none(which):
    """An absorbed error must reach the caller: "could not read" and "no block" are two different states,
    and the second posts a block."""
    class Refusing(_GitHub):
        def __call__(self, method, path, **kw):
            if path.partition("?")[0].endswith("/comments") == (which == "comments"):
                raise GitHubError("GET failed (502)", status=502)
            return super().__call__(method, path, **kw)

    with pytest.raises(GitHubError):
        _found(Refusing([_review(20, _body(H1))], comments={20: [1]}))
    assert _found(_GitHub([_review(20, _body(H1))], comments={20: [1]})).id == 20, "POSITIVE CONTROL"


def test_a_listing_with_no_list_is_not_an_empty_page():
    with pytest.raises(GitHubError):
        C.living_block(_TARGET, token="t", bot_id=BOT, request=lambda *a, **k: (200, {"message": "odd"}))


def test_a_marked_review_the_listing_cannot_name_a_node_for_raises():
    odd = {"id": 20, "user": {"id": BOT}, "body": _body(H1), "state": "COMMENTED"}

    with pytest.raises(GitHubError):
        _found(_GitHub([odd], comments={20: [1]}))


# --- what a block covers (the duplicate guard) ------------------------------------------------------

def _block(sha=H2, upgrade=None):
    return C.LivingBlock(20, "PRR_20", sha, [1], upgrade)


def test_a_block_covers_the_commit_its_summary_is_stamped_with():
    assert C.block_covers(_block(H2), H2) is True
    assert C.block_covers(_block(H1), H2) is False, "another commit's block is not this one's duplicate"


def test_a_block_with_no_sha_covers_nothing():
    """The direction that posts: a block that cannot say which commit it is about is no proof of one."""
    assert C.block_covers(_block(None), H2) is False
    assert C.block_covers(_block(H2), "") is False and C.block_covers(_block(H2), None) is False
    assert C.block_covers(_block(None), None) is False, "two absences are not a match"


def test_a_command_s_review_and_the_heads_own_are_each_others_strangers():
    """`_covers`' reason: without the difference a command's review ends at this check — charged, and nothing
    posted — or a head's own review believes ultra's summary is its own."""
    assert C.block_covers(_block(H2, "ultra"), H2, "ultra") is True
    assert C.block_covers(_block(H2, "ultra"), H2, None) is False
    assert C.block_covers(_block(H2, None), H2, "ultra") is False


# --- the switch ---------------------------------------------------------------------------------------

OURS = "octo-lab/code-review"


def test_unset_or_blank_names_no_repository():
    assert _one_block_repos(None) == () and _one_block_repos("") == () and _one_block_repos(" , ,") == ()


def test_repositories_are_read_lower_cased_trimmed_and_blank_free():
    assert _one_block_repos(" octo-lab/code-review ,, acme/api ") == (OURS, "acme/api")
    assert _one_block_repos("my-org/My_Repo.v2") == ("my-org/my_repo.v2",), "every character GitHub allows"


@pytest.mark.parametrize("raw", ["acme", "acme/", "/api", "acme/ api", "-acme/api", "acme/api=look",
                                 "acme/api/extra", "acme/api,acme/api", "acme/api,ACME/API"])
def test_a_list_that_is_not_owner_slash_name_is_refused_and_not_skipped(raw):
    """A repository misread as "not on the list" would leave the operator believing a rollout was running."""
    with pytest.raises(ConfigurationError) as refused:
        _one_block_repos(raw)
    assert naming.name("ONE_BLOCK_REPOS") in str(refused.value)


# `*` IS EVERY REPOSITORY, and it stands alone: beside names it would read as "these, and everything", which is a list
# somebody should look at again, so it is refused as a repeated or malformed name is.
def _every():
    """What the settings parser reads `*` as — asked when a test runs, so a parser that refuses it fails that test and not
    the collection of this file."""
    return _one_block_repos("*")


@pytest.mark.parametrize("repo", [OURS, "acme/api", "Some-Org/Any_Repo.v2", "a/b"])
def test_a_star_turns_the_block_on_for_every_repository(repo):
    assert one_block(_Settings(one_block_repos=_every()), repo) is True


def test_with_the_star_on_an_event_with_no_repository_is_still_no_repository():
    """`one_block`'s own answer for a repository nobody named, kept: with the star on, an event with no repository is not
    a pull request to keep a block on."""
    on = _Settings(one_block_repos=_every())

    assert one_block(on, None) is False and one_block(on, "") is False and one_block(on, "  ") is False


def test_an_empty_switch_is_off_for_every_repository():
    for raw in (None, "", " , ,"):
        off = _Settings(one_block_repos=_one_block_repos(raw))
        assert [one_block(off, repo) for repo in (OURS, "acme/api", "*", None)] == [False] * 4, raw


def test_a_star_is_read_with_the_blanks_a_list_is_read_with():
    assert _one_block_repos(" * ") == _every() and _one_block_repos(" , * ,") == _every()


def test_the_star_is_not_a_repository_name_so_it_can_never_collide_with_one():
    assert "*" not in _one_block_repos("acme/api,acme/widgets"), "a list of names never carries it"
    with pytest.raises(ConfigurationError):
        _one_block_repos("*/api")
    with pytest.raises(ConfigurationError):
        _one_block_repos("acme/*")


@pytest.mark.parametrize("raw", ["*,acme/api", "acme/api,*", "acme/api,*,acme/widgets", "*, acme/api", "*,*", "* ,*"])
def test_a_star_beside_anything_else_is_refused_naming_the_variable(raw):
    with pytest.raises(ConfigurationError) as refused:
        _one_block_repos(raw)
    assert naming.name("ONE_BLOCK_REPOS") in str(refused.value)
    assert "acme" not in str(refused.value), "a refusal carries names, never values"


def test_a_star_leaves_a_line_in_the_journal_that_says_every_repository(capsys):
    _one_block_repos("*")

    err = capsys.readouterr().err
    assert naming.name("ONE_BLOCK_REPOS") in err and "every repository" in err, "an operator is owed what the service read"
    assert "these repositories" not in err, "and it is not the line a list of names leaves"


def test_a_list_still_leaves_the_line_that_names_its_repositories(capsys):
    _one_block_repos(f"{OURS},acme/api")

    err = capsys.readouterr().err
    assert "these repositories" in err and OURS in err and "acme/api" in err and "every repository" not in err


def test_load_reads_a_star_under_either_spelling_and_refuses_a_star_beside_a_name(monkeypatch, _min_env):
    for prefix in naming.PREFIXES:
        for other in naming.PREFIXES:
            monkeypatch.delenv(other + "ONE_BLOCK_REPOS", raising=False)
        monkeypatch.setenv(prefix + "ONE_BLOCK_REPOS", "*")
        assert one_block(load(), "any/repository") is True and one_block(load(), None) is False
        monkeypatch.setenv(prefix + "ONE_BLOCK_REPOS", f"*,{OURS}")
        with pytest.raises(ConfigurationError) as refused:
            load()
        assert prefix + "ONE_BLOCK_REPOS" in str(refused.value)
        monkeypatch.setenv(prefix + "ONE_BLOCK_REPOS", "")
        assert one_block(load(), OURS) is False, "emptied is the rollback"


def test_the_switch_matches_the_repository_as_github_does_and_answers_false_elsewhere():
    s = _Settings(one_block_repos=(OURS,))

    assert one_block(s, OURS) is True and one_block(s, "octo-lab/code-review") is True
    assert one_block(s, "acme/api") is False and one_block(s, None) is False
    assert one_block(_Settings(), OURS) is False, "no setting, no block"


def test_load_reads_the_variable_under_either_spelling_and_refuses_naming_the_one_set(monkeypatch, _min_env):
    assert load().one_block_repos == ()
    for prefix in naming.PREFIXES:
        for other in naming.PREFIXES:
            monkeypatch.delenv(other + "ONE_BLOCK_REPOS", raising=False)
        monkeypatch.setenv(prefix + "ONE_BLOCK_REPOS", f"{OURS},acme/api")
        assert load().one_block_repos == (OURS, "acme/api")
        monkeypatch.setenv(prefix + "ONE_BLOCK_REPOS", "no-slash")
        with pytest.raises(ConfigurationError) as refused:
            load()
        assert prefix + "ONE_BLOCK_REPOS" in str(refused.value)
        assert "no-slash" not in str(refused.value), "a refusal carries names, never values"


def test_a_value_that_was_set_leaves_a_line_in_the_journal(capsys):
    _one_block_repos(f"{OURS},acme/api")

    err = capsys.readouterr().err
    assert OURS in err and "acme/api" in err, "an operator is owed what the service read"
    _one_block_repos(None)
    assert capsys.readouterr().err == "", "and an unset switch says nothing, as an unset arm list does"


# --- the handler's lookup ------------------------------------------------------------------------------

def _must_not_be_asked(*_a, **_k):
    pytest.fail("a repository outside the switch must not be asked about a block")


def test_a_repository_outside_the_switch_is_not_asked(capsys):
    got = handler._block_for_the_guard(_Settings(), _TARGET, token="t", bot_id=BOT, find=_must_not_be_asked)

    assert got is None
    got = handler._block_for_the_guard(_Settings(one_block_repos=("other/repo",)), _TARGET, token="t",
                                       bot_id=BOT, find=_must_not_be_asked)
    assert got is None


def test_a_repository_inside_the_switch_gets_the_block_the_page_confirms():
    asked = []

    def find(target, *, token, bot_id):
        asked.append((target, token, bot_id))
        return _block()

    got = handler._block_for_the_guard(_Settings(one_block_repos=("acme/widgets",)), _TARGET, token="tok",
                                       bot_id=BOT, find=find)

    assert got == _block() and asked == [(_TARGET, "tok", BOT)]


def test_a_lookup_that_fails_is_journalled_and_the_duplicate_check_goes_on_without_a_block(capsys):
    """THE GUARD'S CHOICE, and only its: a read that failed is the direction that posts. A caller deciding where
    to publish must not be handed that `None` — it calls `comment.living_block`, which raises (see above)."""
    def find(*_a, **_k):
        raise GitHubError("GET failed (502)", status=502)

    got = handler._block_for_the_guard(_Settings(one_block_repos=("acme/widgets",)), _TARGET, token="t",
                                       bot_id=BOT, find=find)

    assert got is None
    err = capsys.readouterr().err
    assert "acme/widgets#12" in err and "502" in err, "said, so 'no block' and 'could not read' differ in the journal"


# --- the status link --------------------------------------------------------------------------------------

def _labelled(**how):
    seen = []
    handler._label(_TARGET, token="t", diagnostics=[], report={}, status=lambda *a, **k: seen.append(k),
                   **how)
    return seen[0]["target_url"]


def test_the_status_links_the_block_when_the_round_published_one():
    assert _labelled(posted=77, block=True) == "https://github.com/acme/widgets/pull/12#pullrequestreview-77"


def test_the_status_links_the_summary_comment_otherwise_as_it_always_did():
    assert _labelled(posted=77) == "https://github.com/acme/widgets/pull/12#issuecomment-77"
    assert _labelled(posted=77, block=False) == "https://github.com/acme/widgets/pull/12#issuecomment-77"


def test_no_published_id_means_no_link_for_a_block_either():
    assert _labelled(posted=None, block=True) is None and _labelled(posted=None) is None


# --- the duplicate guard, through the real handler ------------------------------------------------------

class _BlockWorld(_World):
    """`_World`, with the lookup of the living block injected and the status's link kept."""

    def __init__(self, conn, tmp_path, monkeypatch, **k):
        super().__init__(conn, tmp_path, monkeypatch, **k)
        self.targets: list = []
        self.posts: list = []
        self.deleted: list = []
        #: What the round handed `block.publish` (one-review-block Task 5): inside the switch a round the guard does
        #: not end publishes into the block it was handed, and this fake answers with that block.
        self.published: list = []
        # THE RETRY'S PLACEHOLDER is deleted when the guard ends the round; the real call reaches GitHub.
        monkeypatch.setattr("diffox.service.handler.delete_comment",
                            lambda target, comment_id, *, token: self.deleted.append(comment_id))
        # THE BANNER (one-review-block Task 6) IS NOT THIS FILE'S SUBJECT, and its real calls reach GitHub: answered
        # "not put up", the round posts the placeholder these tests delete. Its own file is
        # `test_the_block_says_what_is_happening.py`.
        monkeypatch.setattr("diffox.service.block.put_banner", lambda *a, **k: False)
        monkeypatch.setattr("diffox.service.block.end_banner", lambda *a, **k: False)

    def _label(self, *_a, **k):
        super()._label(*_a, **k)
        # EVERY ROW THE ROUND WRITES, and the last is its ending: the first is the "reviewing" row, which links nothing.
        self.targets.append(k.get("target_url"))

    def round(self, *, found_block, existing=None, post=None, settings=None, delivery_id="delivery-A",
              command=False):
        """One handout. `command` makes it `@diffox-ai ultra review` typed in the conversation, which is
        the review of the commit that carries `reviews.upgrade` (`_World.once`'s own reading of it)."""
        self.spawned.clear()

        def _post(*a, **k):
            self.posts.append(a)
            return 4242 if post is None else post(*a, **k)

        delivery = (_Delivery("issue_comment", body=_mention_body(), attempts=1, delivery_id=delivery_id,
                              kind=KIND_MENTION_ULTRA)
                    if command else _Delivery(attempts=1, delivery_id=delivery_id))
        return review(self.conn, delivery, settings=settings or self.settings, google_api_key="k",
                      own_key_for=keyed(self.conn), token_for=lambda i: "t",
                      anthropic_api_key="sk-ant-not-a-real-key" if command else None,
                      mention_for=(lambda: "@diffox-ai") if command else None,
                      workspace=str(self.tmp_path), run=self.run, post=_post, status=self._label,
                      existing=existing or (lambda *a, **k: None),
                      react=_quiet_react, unreact=_quiet_unreact, react_comment=_quiet_react_comment,
                      notice=_quiet_notice, addressed=_quiet_addressed, supersede=_quiet_supersede,
                      living=lambda *a, **k: None, judge=_quiet_judge, found_block=found_block,
                      publish_block=self._publish, bot_id_for=lambda installation: BOT)

    def _publish(self, *_a, **k):
        from diffox.service.block import BlockResult  # noqa: PLC0415

        self.published.append(k)
        return BlockResult(k["living"].id, False, False, None) if k["living"] else BlockResult(None, False, False,
                                                                                                 "no_findings")


_ON = {"one_block_repos": ("acme/widgets",)}
_HEAD = "abc123"


def _covering(head=_HEAD, upgrade=None, review_id=88):
    return lambda *a, **k: C.LivingBlock(review_id, f"PRR_{review_id}", head, [1, 2], upgrade)


@pytest.mark.usefixtures("_database_gate")
def test_a_head_whose_block_is_on_the_page_posts_nothing_and_links_the_block(seeded, tmp_path, monkeypatch):  # noqa: F811
    _credit(seeded, 5)
    world = _BlockWorld(seeded, tmp_path, monkeypatch, settings=_Settings(**_ON))

    got = world.round(found_block=_covering())

    assert got == 88, "the round answers with what carries it"
    assert world.posts == [], "the head is covered, so nothing is posted a second time"
    assert world.targets[-1] == "https://github.com/acme/widgets/pull/12#pullrequestreview-88"
    assert world.deleted == [7788], "the round's own placeholder is taken off the page, whatever id the block has"


@pytest.mark.usefixtures("_database_gate")
def test_a_block_hit_marks_the_head_published_and_names_no_comment(seeded, tmp_path, monkeypatch):  # noqa: F811
    """REWRITTEN BY THE PUBLISHED MARK OF A ROUND IN A BLOCK (`records.record_published_in_block`, one-review-block
    Task 4). It asserted that a block hit marked nothing: `reviews.comment_id` is read as an ISSUE comment id by
    `thumbs.scan` (`/issues/comments/{id}/reactions`), by `records.living_comment` and by the console's
    `#issuecomment-` links, and a review's number there answers 404 for ever or shadows the real summary. The mark
    now lives beside that column: `posted` and the block's id in the funnel, and the column cleared of the
    placeholder this round deleted — so the head is published to every reader of the mark, and the column holds
    nothing any of those three would misread."""
    _credit(seeded, 5)
    world = _BlockWorld(seeded, tmp_path, monkeypatch, settings=_Settings(**_ON))

    assert world.round(found_block=_covering()) == 88

    assert records.published_comment(seeded, _rid()) == 88, "the head is not marked published"
    assert records.recorded_comment_id(seeded, _rid()) is None, (
        "the placeholder this round deleted (7788), or a review id, sits where an issue comment id belongs")
    assert world.deleted == [7788]
    assert all(row[0] != _rid() for row in records.reviews_awaiting_reaction(seeded)), (
        "the summary's scan would ask GitHub about an issue comment this row does not have")


@pytest.mark.usefixtures("_database_gate")
def test_a_redelivery_of_a_head_its_block_covers_ends_at_the_published_row(seeded, tmp_path, monkeypatch):  # noqa: F811
    """What the mark buys: the next delivery on the head ends before any engine runs and before the block is
    asked about again (`_review_in`'s published early return)."""
    _credit(seeded, 5)
    world = _BlockWorld(seeded, tmp_path, monkeypatch, settings=_Settings(**_ON))
    assert world.round(found_block=_covering()) == 88
    assert world.spawned, "POSITIVE CONTROL: the first delivery bought its engine run"

    def _asked_again(*_a, **_k):
        pytest.fail("a head marked published asked GitHub for its block again")

    assert world.round(found_block=_asked_again, delivery_id="delivery-B") == 88
    assert world.spawned == [], f"the next delivery bought the engine again: {world.spawned}"
    assert world.posts == []


@pytest.mark.usefixtures("_database_gate")
def test_a_block_numbered_like_the_placeholder_still_takes_the_placeholder_off(seeded, tmp_path, monkeypatch):  # noqa: F811
    """A review number and an issue comment id are two id spaces, so equality between them says nothing: the
    guard's `pending_id != already` would have kept "reviewing…" on the page for a block that happened to be
    numbered like it. 7788 IS `_World`'s placeholder."""
    _credit(seeded, 5)
    world = _BlockWorld(seeded, tmp_path, monkeypatch, settings=_Settings(**_ON))

    assert world.round(found_block=_covering(review_id=7788)) == 7788

    assert world.deleted == [7788]
    assert world.targets[-1] == "https://github.com/acme/widgets/pull/12#pullrequestreview-7788"


@pytest.mark.usefixtures("_database_gate")
def test_a_block_for_another_commit_is_no_duplicate(seeded, tmp_path, monkeypatch):  # noqa: F811
    _credit(seeded, 5)
    world = _BlockWorld(seeded, tmp_path, monkeypatch, settings=_Settings(**_ON))

    got = world.round(found_block=_covering(head="f" * 40))

    # POSITIVE CONTROL for the test above: the round goes on — and, since Task 5, publishes INTO that block (B4) where it
    # used to post a summary comment.
    assert got == 88 and len(world.published) == 1 and world.posts == []
    assert world.targets[-1] == "https://github.com/acme/widgets/pull/12#pullrequestreview-88"


@pytest.mark.usefixtures("_database_gate")
def test_a_lookup_that_fails_posts_as_it_would_without_a_block(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    """The direction that posts, for `existing_comment`'s reason: a duplicate is noise, and declining
    because the check could not be made is a review that never arrives."""
    _credit(seeded, 5)
    world = _BlockWorld(seeded, tmp_path, monkeypatch, settings=_Settings(**_ON))

    def _unreadable(*_a, **_k):
        raise GitHubError("GET failed (502)", status=502)

    assert world.round(found_block=_unreadable) == 4242
    assert len(world.posts) == 1 and "502" in capsys.readouterr().err


@pytest.mark.usefixtures("_database_gate")
def test_outside_the_switch_nothing_asks_about_a_block_and_the_status_is_unchanged(seeded, tmp_path, monkeypatch):  # noqa: F811
    _credit(seeded, 5)
    world = _BlockWorld(seeded, tmp_path, monkeypatch, settings=_Settings())

    got = world.round(found_block=_must_not_be_asked)

    assert got == 4242 and len(world.posts) == 1
    assert world.targets[-1] == "https://github.com/acme/widgets/pull/12#issuecomment-4242"


@pytest.mark.usefixtures("_database_gate")
def test_a_summary_comment_the_old_guard_finds_still_wins_inside_the_switch(seeded, tmp_path, monkeypatch):  # noqa: F811
    """A round with no findings writes its summary into an issue comment even inside the switch (B1), and
    that comment is what `existing` finds — the block lookup is the second question, not a replacement."""
    _credit(seeded, 5)
    world = _BlockWorld(seeded, tmp_path, monkeypatch, settings=_Settings(**_ON))

    got = world.round(found_block=_covering(), existing=lambda *a, **k: 5151)

    assert got == 5151 and world.posts == []
    assert world.targets[-1] == "https://github.com/acme/widgets/pull/12#issuecomment-5151"
    assert records.published_comment(seeded, _rid()) == 5151, (
        "POSITIVE CONTROL for the block test above: an issue comment IS recorded as published")
    assert world.deleted == [7788]


#: A BOX THAT SERVES ULTRA (`test_a_paid_review_refused_by_a_gate_is_refunded._SERVING`), or the command is refused first.
_SERVES_ULTRA = {**_ON, "default_arm": arms.DEFAULT, "ultra_selectable": True}


@pytest.mark.usefixtures("_database_gate")
def test_a_command_s_review_is_not_ended_by_the_heads_own_block(seeded, tmp_path, monkeypatch):  # noqa: F811
    """`@diffox-ai ultra review` buys a review of a commit the automatic one may already have written up: the
    block says which review it is, and the guard asks for that one. Ended here instead, the command is charged
    and nothing is posted (`_covers`' reason, asked of a block)."""
    _credit(seeded, 5)
    world = _BlockWorld(seeded, tmp_path, monkeypatch, settings=_Settings(**_SERVES_ULTRA))

    # THE ROUND GOES ON, and since Task 5 it publishes into the pull request's one block (B9 is the same block).
    assert world.round(found_block=_covering(upgrade=None), command=True) == 88
    assert len(world.published) == 1, "the head's own block does not stand for the review a command bought"


@pytest.mark.usefixtures("_database_gate")
def test_a_block_stamped_as_the_commands_review_ends_the_commands_round(seeded, tmp_path, monkeypatch):  # noqa: F811
    """POSITIVE CONTROL for the test above: the same round, over a block that IS the command's review."""
    _credit(seeded, 5)
    world = _BlockWorld(seeded, tmp_path, monkeypatch, settings=_Settings(**_SERVES_ULTRA))

    assert world.round(found_block=_covering(upgrade="ultra"), command=True) == 88
    assert world.posts == []
    assert world.targets[-1] == "https://github.com/acme/widgets/pull/12#pullrequestreview-88"
