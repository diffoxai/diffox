# tests/service/test_a_pull_request_from_before_the_switch.py
"""A pull request reviewed before the switch keeps what it has, and its first block round folds its summary (one-review-
block, spec B8).

WHAT SUCH A PAGE CARRIES: one summary issue comment at the top, rewritten in place, and one review block per round under
it whose body is `handler._review_body`'s "`sha` · N bulgu yazıldı" — no summary marker, which is why `living_block`
never takes one for THE block (seen on 2026-10-20: one summary and five such blocks).

WHAT THE FIRST ROUND THAT POSTS A BLOCK DOES TO IT: the summary comment is FOLDED to one line pointing down to the block
(`_fold_under_block`, `summary.superseded_body`) and never deleted; the old blocks and their comments are not re-posted,
deleted or minimized; the new table links up to their threads.

HOW THE ROUND TELLS SUCH A PAGE FROM ONE THE SWITCH WROTE (`comment.old_blocks`): by the old blocks themselves. The
summary comment cannot say — a round with no findings inside the switch writes it through the same `post` a round
outside it did, and the switch is configuration with no date in the record — and the old blocks are what the fold is for:
without them the page is B1's, and B1 deletes that comment.

THE PAGE IS `test_the_block_says_what_is_happening._Page` (GitHub's rules as measured on 2026-10-20, with the summary
issue comments), and the handler is the real one: the block is found through the real `comment.living_block`, the old
blocks through the real `comment.old_blocks`, and the fold and the deletes are written onto that page.
"""
from __future__ import annotations

import dataclasses
import functools
import re

import pytest

from diffox.comment import summary
from diffox.service import block, handler
from diffox.service import comment as C
from diffox.service.addressed import Judged
from diffox.service.github import GitHubError
from diffox.service.handler import review
from tests.service.test_a_finding_with_no_line_gets_a_comment_on_its_file import _LISTED
from tests.service.test_handler import (  # noqa: F401 - fixtures by name
    keyed, _PAYLOAD, _PLACEABLE, _USAGE, _Delivery, _Settings, _completed, _quiet_addressed, _quiet_react_comment,
    _quiet_supersede, _quiet_unreact, _runner, seeded,
)
from tests.service.test_one_block_on_the_page import (
    BOT, H1, H2, PERSON, _PR, _R, _REVIEWS, _TARGET, _Keep, _earlier, _finding, _md,
)
from tests.service.test_the_block_says_what_is_happening import EARLIER, SUMMARY_ID, _Page, _Round

#: A review block as every round before the switch posted it (`handler._review_body`, Turkish): which commit, how many.
OLD_BODY = "`1111111` · 1 bulgu yazıldı"
#: The old block and the finding under it, open at this head.
OLD_BLOCK, OLD_COMMENT = 50, 301


class _OldPage(_Page):
    """`_Page`, with the summary issue comments listed and deleted as GitHub does."""

    def __call__(self, method, path, *, token=None, body=None):
        base = path.partition("?")[0]
        if base == f"{_R}/issues/12/comments" and method == "GET":
            self.events.append((method, base, body))
            return 200, {"items": [dict(row) for _c, row in sorted(self.issue_comments.items())]}
        found = re.fullmatch(rf"{_R}/issues/comments/(\d+)", base)
        if found and method == "DELETE":
            self.events.append((method, base, body))
            if (method, base) in self.refuse:
                raise self.refuse[(method, base)]
            if int(found[1]) not in self.issue_comments:
                raise GitHubError(f"DELETE {base} failed (404)", status=404)
            del self.issue_comments[int(found[1])]
            return 204, {}
        return super().__call__(method, path, token=token, body=body)

    def touched(self, review_id: int, comment_id: int) -> list:
        """Every call that wrote to the old block or its comment, or minimized either."""
        return [(m, p) for m, p, b in self.events
                if m in ("PUT", "POST", "DELETE", "PATCH")
                and (p == f"{_REVIEWS}/{review_id}" or p == f"{_R}/pulls/comments/{comment_id}")] + [
            node for node in self.minimized if node in (f"PRR_{review_id}", f"PRRC_{comment_id}")]


def _from_before_the_switch(page: _OldPage, conn) -> None:
    """The page a pull request reviewed before the switch carries: the summary comment the record names, and one old
    review block with one finding under it."""
    page.summary_comment(SUMMARY_ID, _md(H1))
    _completed(conn, head=EARLIER, published=True)
    page.block(OLD_BLOCK, {OLD_COMMENT: _finding(3, 30)}, body=OLD_BODY)


def _still_open(title="the old finding"):
    """The old block's finding, judged before the post: shown, on lines this head did not change — a row of the table."""
    return Judged((_earlier(OLD_COMMENT)._replace(line=30, text=title),), True)


class _World(_Round):
    """`_Round`, writing the round's deletes and folds onto the page and keeping its fold of older summaries."""

    def __init__(self, conn, work, monkeypatch, page: _OldPage):
        super().__init__(conn, work, monkeypatch, page)
        self.folds: list = []
        monkeypatch.setattr("diffox.service.handler.delete_comment", functools.partial(C.delete_comment, request=page))
        monkeypatch.setattr("diffox.service.handler.edit_comment", functools.partial(C.edit_comment, request=page))
        monkeypatch.setattr("diffox.service.handler.old_blocks", functools.partial(C.old_blocks, request=page))

    def round(self, **k):
        return review(self.conn, _Delivery(), settings=_Settings(one_block_repos=("acme/widgets",)),
                      own_key_for=keyed(self.conn), google_api_key="k", token_for=lambda i: "t", workspace=str(self.work),
                      run=_runner(self.work, usage=_USAGE, diagnostics=list(k.pop("diagnostics", ())),
                                  payload=_PAYLOAD),
                      post=functools.partial(C.post_review, request=self.page),
                      status=lambda *a, **kw: self.statuses.append(kw.get("target_url")),
                      existing=lambda *a, **kw: None, bot_id_for=lambda i: BOT, mention_for=lambda: None,
                      react=lambda target, content, *, token: self.reacted.append(content),
                      unreact=_quiet_unreact, react_comment=_quiet_react_comment,
                      notice=lambda *a, **kw: 1, addressed=_quiet_addressed,
                      supersede=k.pop("supersede", lambda *a, **kw: self.folds.append(kw) or 0),
                      living=functools.partial(C.living_summary, request=self.page),
                      judge=k.pop("judge", lambda conn, **kw: _still_open()),
                      found_block=functools.partial(C.living_block, request=self.page),
                      publish_block=functools.partial(block.publish, request=self.page))


def _reread_at(conn):
    """Whether the earlier round's row, which names the summary comment, was asked for the last time."""
    rid = conn.execute("SELECT review_id FROM reviews WHERE head_sha = %s AND repo = 'acme/widgets'",
                       (EARLIER,)).fetchone()[0]
    return conn.execute("SELECT comment_id, reaction_reread_at IS NOT NULL FROM reviews WHERE review_id = %s",
                        (rid,)).fetchone()


# --- the first round under the switch ------------------------------------------------------------------------------

@pytest.mark.usefixtures("_database_gate")
def test_the_first_block_folds_the_summary_from_before_the_switch_and_leaves_the_old_block_alone(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    page = _OldPage()
    _from_before_the_switch(page, seeded)
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(diagnostics=[_PLACEABLE])

    assert got in page.reviews and got != OLD_BLOCK, "the round's own block"
    assert [page.comments[c]["line"] for c in page.of(got)] == [12], (
        "one comment, the new finding: the old block's finding is not posted again")
    assert re.search(rf"#discussion_r{OLD_COMMENT}(?!\d)", page.reviews[got]["body"]), (
        "the new table links up to the old finding's thread")
    folded = page.issue_comments.get(SUMMARY_ID)
    assert folded is not None, "the summary from before the switch is FOLDED, never deleted (B8)"
    assert summary.SUPERSEDED_MARKER in folded["body"] and f"#pullrequestreview-{got}" in folded["body"], folded
    assert folded["body"].count("\n") == 1, "one line under its markers, pointing down to the block"
    assert page.reviews[OLD_BLOCK]["body"] == OLD_BODY and page.of(OLD_BLOCK) == [OLD_COMMENT]
    assert page.touched(OLD_BLOCK, OLD_COMMENT) == [], "the old block and its finding are not written, nor minimized"
    assert _reread_at(seeded) == (SUMMARY_ID, False), (
        "a folded comment stands, and the rows naming it are still asked about its reactions")
    assert world.statuses[-1].endswith(f"#pullrequestreview-{got}")


@pytest.mark.usefixtures("_database_gate")
def test_a_block_from_before_2026_10_14_has_no_body_and_its_pull_request_is_still_folded(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """THE REVIEW A ROUND POSTED BEFORE `_review_body` EXISTED HAD NO BODY, and a pull request open since then carries
    only such blocks. The same page as the first test, the old block's body taken off: its finding is what says the block
    is old, and the summary is FOLDED and not deleted (B8)."""
    page = _OldPage()
    _from_before_the_switch(page, seeded)
    page.reviews[OLD_BLOCK]["body"] = ""
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(diagnostics=[_PLACEABLE])

    folded = page.issue_comments.get(SUMMARY_ID)
    assert folded is not None and summary.SUPERSEDED_MARKER in folded["body"], "folded, never deleted (B8)"
    assert f"#pullrequestreview-{got}" in folded["body"]
    assert page.reviews[OLD_BLOCK]["body"] == "" and page.of(OLD_BLOCK) == [OLD_COMMENT]
    assert page.touched(OLD_BLOCK, OLD_COMMENT) == [], "the old block and its finding are not written, nor minimized"


@pytest.mark.usefixtures("_database_gate")
def test_a_block_a_move_emptied_leaves_a_page_that_is_the_switchs_own_and_its_summary_is_deleted(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """POSITIVE CONTROL for the one above, the other way: a review of ours with no body and NO comment under it is what
    a move leaves of the block it replaced, and a page with only that is one the switch wrote (B1)."""
    page = _OldPage()
    page.summary_comment(SUMMARY_ID, _md(H1))
    _completed(seeded, head=EARLIER, published=True)
    page.reviews[62] = {"body": ""}
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(diagnostics=[_PLACEABLE], judge=lambda conn, **kw: Judged((), True))

    assert got in page.reviews and SUMMARY_ID not in page.issue_comments


@pytest.mark.usefixtures("_database_gate")
def test_without_an_old_block_the_summary_comment_is_deleted_as_b1_says(seeded, tmp_path, monkeypatch):  # noqa: F811
    """POSITIVE CONTROL: the same page with no review block from before the switch is the page the switch wrote (B1) —
    a summary comment rounds with no findings wrote into — and the first block deletes it and settles its rows."""
    page = _OldPage()
    page.summary_comment(SUMMARY_ID, _md(H1))
    _completed(seeded, head=EARLIER, published=True)
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(diagnostics=[_PLACEABLE], judge=lambda conn, **kw: Judged((), True))

    assert got in page.reviews and SUMMARY_ID not in page.issue_comments
    assert _reread_at(seeded) == (SUMMARY_ID, True)


@pytest.mark.usefixtures("_database_gate")
def test_an_old_block_listing_that_cannot_be_read_folds_rather_than_deletes(seeded, tmp_path, monkeypatch,  # noqa: F811
                                                                           capsys):
    """"Could not tell" goes the way that keeps the comment: a fold leaves one line, a delete leaves nothing to undo."""
    page = _OldPage()
    page.summary_comment(SUMMARY_ID, _md(H1))
    _completed(seeded, head=EARLIER, published=True)
    world = _World(seeded, tmp_path, monkeypatch, page)

    def _unreadable(*_a, **_k):
        raise GitHubError("GET failed (502)", status=502)

    monkeypatch.setattr("diffox.service.handler.old_blocks", _unreadable)

    got = world.round(diagnostics=[_PLACEABLE], judge=lambda conn, **kw: Judged((), True))

    assert summary.SUPERSEDED_MARKER in page.issue_comments[SUMMARY_ID]["body"]
    assert f"#pullrequestreview-{got}" in page.issue_comments[SUMMARY_ID]["body"]
    assert "502" in capsys.readouterr().err


@pytest.mark.usefixtures("_database_gate")
def test_a_round_with_nothing_new_writes_the_summary_comment_as_today_and_folds_nothing(seeded, tmp_path,  # noqa: F811
                                                                                     monkeypatch):
    """No block to point down to: a round with no new finding on a page with no block writes its summary into the
    summary comment (B1), the old finding a row of its table, and the old block is left as it is."""
    page = _OldPage()
    _from_before_the_switch(page, seeded)
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(diagnostics=[])

    assert got == SUMMARY_ID and summary.SUPERSEDED_MARKER not in page.issue_comments[SUMMARY_ID]["body"]
    assert re.search(rf"#discussion_r{OLD_COMMENT}(?!\d)", page.issue_comments[SUMMARY_ID]["body"])
    assert list(page.reviews) == [OLD_BLOCK] and page.touched(OLD_BLOCK, OLD_COMMENT) == []


# --- a later round: the block moves, the old one from before the switch does not ------------------------------------

def test_a_move_never_takes_a_comment_of_a_block_from_before_the_switch():
    """B5 moves THE block — `living.comment_ids` — and nothing else. An open finding in a block from before the switch is
    carried in the table (its link kept) and is neither re-posted nor deleted with the block that moves."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})
    pr.block(OLD_BLOCK, {OLD_COMMENT: _finding(3, 30)}, body=OLD_BODY)
    judged = Judged((_earlier(101), _earlier(OLD_COMMENT)), True)
    carried = [{"comment_id": 101}, {"comment_id": OLD_COMMENT}]
    threads = block.read_threads(_TARGET, token="t", bot_id=BOT, request=pr)
    sorted_out = block.plan(living, threads, judged=judged, carried=carried, inline=[_finding(9, 20)], restored=[])
    md = _md(H2, links=[101, OLD_COMMENT])

    got = block.publish(_TARGET, token="t", living=living, summary_md=md, new_comments=sorted_out.new_comments,
                        open_comments=sorted_out.open_comments, earlier_judged=sorted_out.earlier_judged,
                        changed=sorted_out.changed, replied=sorted_out.replied, unsure=sorted_out.unsure, lang="tr",
                        keep=_Keep(pr).keep(), request=pr)

    assert got.moved and pr.gone(77), "POSITIVE CONTROL: the block moved, and the old one went"
    assert [r.old_id for r in sorted_out.open_comments] == [101]
    assert sorted(pr.comments[c]["body"] for c in pr.of(got.review_id)) == sorted(
        [_finding(1, 12)["body"], _finding(9, 20)["body"]]), "re-posted: the block's own open finding, and the new one"
    assert pr.reviews[OLD_BLOCK]["body"] == OLD_BODY and pr.of(OLD_BLOCK) == [OLD_COMMENT]
    assert re.search(rf"#discussion_r{OLD_COMMENT}(?!\d)", pr.reviews[got.review_id]["body"]), "and still linked"


# --- what tells the two pages apart --------------------------------------------------------------------------------

_COMMENTS = f"{_R}/pulls/12/comments"


def _listing(rows, comments=()):
    """The reviews and the inline comments of a pull request, each as `GET` lists it; `.calls` is every path asked."""
    calls: list = []

    def request(method, path, **_kw):
        base = path.partition("?")[0]
        calls.append(path)
        assert method == "GET" and base in (_REVIEWS, _COMMENTS), (method, path)
        return 200, {"items": list(rows if base == _REVIEWS else comments)}

    request.calls = calls
    return request


def _review(review_id, body, *, by=BOT, state="COMMENTED"):
    return {"id": review_id, "node_id": f"PRR_{review_id}", "user": {"id": by}, "state": state, "body": body}


def _inline(comment_id, review_id, *, by=BOT, body=None):
    """An inline comment as `/pulls/{n}/comments` lists it — the row `_LISTED` copies from GitHub — under review
    `review_id`, ending in a finding's marker unless told otherwise."""
    return {**_LISTED, "id": comment_id, "pull_request_review_id": review_id, "user": {"id": by},
            "body": _finding(comment_id, 30)["body"] if body is None else body}


def test_old_blocks_are_our_reviews_with_text_and_no_summary_marker():
    rows = [_review(50, OLD_BODY),
            _review(51, "⏪ Earlier review of `1111111`"),                   # rewritten before 2026-10-14: still old
            _review(60, block.block_body(_md(H1))),                          # a block: carries the marker
            _review(61, block._pointer(C.LivingBlock(61, "PRR_61", H1, []), "tr")),  # a block that could not go
            _review(62, ""),                                                 # a moved block, emptied
            _review(63, OLD_BODY, state="PENDING"),                          # visible to its author alone
            _review(64, OLD_BODY, by=4242)]                                  # a person's, quoting ours

    assert C.old_blocks(_TARGET, token="t", bot_id=BOT, request=_listing(rows)) == [50, 51]


# --- a review with no body: the shape every round before 2026-10-14 posted, told by what stands under it ----------------

def test_a_review_of_ours_with_no_body_and_a_finding_of_ours_under_it_is_an_old_block():
    """BEFORE 2026-10-14 A ROUND'S REVIEW HAD NO BODY (`handler._review_body` came later), so the only thing that says one
    is ours is the finding under it. Without this, a pull request reviewed before that date is read as one the switch
    wrote, and B1 deletes its summary comment where B8 folds it."""
    rows = [_review(50, ""), _review(51, OLD_BODY)]
    request = _listing(rows, [_inline(301, 50)])

    assert C.old_blocks(_TARGET, token="t", bot_id=BOT, request=request) == [50, 51]


def test_a_block_a_move_emptied_stays_out_because_its_comments_went_with_it():
    """POSITIVE CONTROL: review 50 has no body and a finding of ours under it, and is old. Review 62 has no body and
    NOTHING under it — what a move leaves (`block.publish` deletes the comments of the block it empties) — and is not,
    though the finding under 50 is on the same listing and carries the same marker."""
    rows = [_review(50, ""), _review(62, "")]
    request = _listing(rows, [_inline(301, 50)])

    assert C.old_blocks(_TARGET, token="t", bot_id=BOT, request=request) == [50]


def test_a_finding_under_one_review_does_not_make_another_review_old():
    rows = [_review(60, block.block_body(_md(H1))), _review(62, "")]
    request = _listing(rows, [_inline(301, 60)])     # the live block's own finding, and 62 is the emptied one

    assert C.old_blocks(_TARGET, token="t", bot_id=BOT, request=request) == []


def test_a_review_with_no_body_is_not_old_unless_what_stands_under_it_is_ours_and_a_finding():
    rows = [_review(50, ""), _review(51, ""), _review(52, ""), _review(53, "", by=PERSON), _review(54, "", state="PENDING")]
    comments = [
        _inline(301, 50, by=PERSON),                                   # a person pasted our marker under our review
        _inline(302, 51, body="a reply with no marker"),               # ours, but not a finding
        _inline(303, 53, by=PERSON),                                   # a person's review, and a person's comment
        _inline(304, 54),                                              # a PENDING review is visible to its author alone
    ]

    assert C.old_blocks(_TARGET, token="t", bot_id=BOT, request=_listing(rows, comments)) == []
    assert C.old_blocks(_TARGET, token="t", bot_id=BOT, request=_listing(rows, [*comments, _inline(305, 52)])) == [52], (
        "POSITIVE CONTROL: the same listing with one finding of ours under review 52 reads exactly that review as old")


def test_a_finding_marked_under_the_old_name_is_a_finding_too():
    """`fingerprint.carries`: 198 findings were published as `proofread:f=` and GitHub still serves them."""
    old_spelling = "an old finding\n\n<!-- proofread:f=964d66aaaaaa -->"

    assert C.old_blocks(_TARGET, token="t", bot_id=BOT,
                        request=_listing([_review(50, "")], [_inline(301, 50, body=old_spelling)])) == [50]


def test_the_comments_are_read_once_for_every_review_that_has_no_body_and_not_at_all_when_none_does():
    rows = [_review(50, ""), _review(51, ""), _review(52, "")]
    many = _listing(rows, [_inline(301, 50), _inline(302, 52)])

    assert C.old_blocks(_TARGET, token="t", bot_id=BOT, request=many) == [50, 52]
    assert [c.partition("?")[0] for c in many.calls] == [_REVIEWS, _COMMENTS], "one listing of each, however many reviews"

    bodied = _listing([_review(50, OLD_BODY), _review(60, block.block_body(_md(H1))), _review(61, "", by=PERSON)])
    assert C.old_blocks(_TARGET, token="t", bot_id=BOT, request=bodied) == [50]
    assert [c.partition("?")[0] for c in bodied.calls] == [_REVIEWS], (
        "no review of ours with no body, so nothing for the comments to settle: they are not listed")


def test_the_comments_are_read_page_by_page_as_the_reviews_are():
    """A pull request's inline comments run to pages; the finding that makes review 50 old is on the second."""
    page_one = [_inline(1000 + n, 777) for n in range(C._PAGE)]       # a full page, none of them under review 50
    pages: list = []

    def request(method, path, **_kw):
        base, _, query = path.partition("?")
        if base == _REVIEWS:
            return 200, {"items": [_review(50, "")]}
        pages.append(query)
        return 200, {"items": page_one if query.endswith("&page=1") else [_inline(301, 50)]}

    assert C.old_blocks(_TARGET, token="t", bot_id=BOT, request=request) == [50]
    assert [q.rpartition("&")[2] for q in pages] == ["page=1", "page=2"]


def test_a_comment_listing_that_cannot_be_read_raises_as_the_review_listing_does():
    """"Could not tell" is the caller's, and it folds (`handler._from_before_the_switch`): never read as "no old block"."""
    rows = [_review(50, "")]

    def refused(method, path, **_kw):
        if path.partition("?")[0] == _REVIEWS:
            return 200, {"items": rows}
        raise GitHubError("GET failed (502)", status=502)

    with pytest.raises(GitHubError):
        C.old_blocks(_TARGET, token="t", bot_id=BOT, request=refused)

    def no_list(method, path, **_kw):
        return (200, {"items": rows}) if path.partition("?")[0] == _REVIEWS else (200, {"message": "nope"})

    with pytest.raises(GitHubError):
        C.old_blocks(_TARGET, token="t", bot_id=BOT, request=no_list)

    with pytest.raises(C.CommentListingTruncated):
        C.old_blocks(_TARGET, token="t", bot_id=BOT, request=_listing(rows, [_inline(n, 777) for n in range(C._PAGE)]),
                     max_pages=1)


def test_no_identity_asks_nothing_and_finds_no_old_block():
    assert C.old_blocks(_TARGET, token="t", bot_id=None, request=lambda *a, **k: pytest.fail("asked")) == []


def test_a_listing_with_no_list_raises_rather_than_reads_as_none():
    with pytest.raises(GitHubError):
        C.old_blocks(_TARGET, token="t", bot_id=BOT, request=lambda *a, **k: (200, {"message": "nope"}))


# --- the summary comments' fold on a block round (the ledger's note for Task 7, b) ----------------------------------

@pytest.mark.usefixtures("_database_gate")
def test_a_block_round_folds_the_older_summary_comments_under_the_block(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The net under the summary that today's rounds carry (`supersede_summaries`), on a block round too: a summary
    comment the record no longer names — one a round could not write into, or could not read — is folded under the
    block, as the one it names is."""
    page = _OldPage()
    _from_before_the_switch(page, seeded)
    page.summary_comment(4100, _md("4" * 40))                       # older, and named by no row
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(diagnostics=[_PLACEABLE],
                      supersede=functools.partial(C.supersede_summaries, request=page))

    for comment_id in (4100, SUMMARY_ID):
        body = page.issue_comments[comment_id]["body"]
        assert summary.SUPERSEDED_MARKER in body and f"#pullrequestreview-{got}" in body, (comment_id, body)


@pytest.mark.usefixtures("_database_gate")
def test_a_block_round_asks_the_fold_for_the_block_and_no_issue_comment(seeded, tmp_path, monkeypatch):  # noqa: F811
    page = _OldPage()
    _from_before_the_switch(page, seeded)
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(diagnostics=[_PLACEABLE])

    assert [(k.get("keep_id"), k.get("block_id")) for k in world.folds] == [(None, got)]


def _issue(comment_id, body, *, by=BOT):
    return {"id": comment_id, "user": {"id": by}, "body": body}


def _comments(rows):
    patched: dict = {}

    def request(method, path, *, token=None, body=None):
        if method == "GET":
            return 200, {"items": rows}
        patched[int(path.rsplit("/", 1)[1])] = body["body"]
        return 200, {}
    return request, patched


def test_the_fold_under_a_block_points_every_live_summary_at_it_and_skips_the_rest():
    rows = [_issue(1, _md("a" * 40)), _issue(2, _md("b" * 40)),
            _issue(3, summary.PENDING_MARKER + "\nreviewing"),                 # a placeholder: not a summary
            _issue(4, summary.superseded_body(_md("c" * 40), lang="en")),     # folded already
            _issue(5, _md("d" * 40), by=4242)]                                 # somebody else's
    request, patched = _comments(rows)

    assert C.supersede_summaries(_TARGET, token="t", bot_id=BOT, keep_id=None, block_id=9001, lang="en",
                                 request=request) == 2

    assert sorted(patched) == [1, 2]
    assert all(body == C.folded_under_block(_TARGET, 9001, lang="en") for body in patched.values())
    assert "#pullrequestreview-9001" in patched[1] and summary.head_sha_of(patched[1]) is None, (
        "the fold under a block carries no commit's stamp (`_fold_under_block`'s reason): the duplicate guard asks "
        "the block about this head")


def test_under_a_block_the_commands_summary_of_this_commit_still_stands():
    """`supersede_summaries`' own rule, kept: the commit's own review never folds the review a command bought of the
    same commit; the rest fold under THAT comment, as they always did."""
    head = "3" * 40                                                    # stampable: seven characters or more
    commanded = (summary.MARKER + summary.sha_marker(head) + summary.upgrade_marker("ultra") + "\n### 0 findings")
    request, patched = _comments([_issue(1, _md("a" * 40)), _issue(7, commanded)])

    assert C.supersede_summaries(dataclasses.replace(_TARGET, head_sha=head), token="t", bot_id=BOT, keep_id=None,
                                 block_id=9001, lang="en", request=request) == 1

    assert list(patched) == [1] and "#issuecomment-7" in patched[1]


def test_no_block_and_no_comment_to_keep_folds_nothing():
    assert C.supersede_summaries(_TARGET, token="t", bot_id=BOT, keep_id=None, lang="en",
                                 request=lambda *a, **k: pytest.fail("asked")) == 0


@pytest.mark.usefixtures("_database_gate")
def test_off_the_page_folds_when_told_and_deletes_nothing_but_the_placeholder(seeded, monkeypatch):  # noqa: F811
    deleted, folded = [], []
    monkeypatch.setattr("diffox.service.handler.delete_comment", lambda target, cid, *, token: deleted.append(cid))
    monkeypatch.setattr("diffox.service.handler.edit_comment",
                        lambda target, cid, body, *, token: folded.append((cid, body)))

    handler._off_the_page(seeded, _TARGET, placeholder=7788, summary=5151, block_id=9001, token="t", lang="tr",
                          fold=True)

    assert deleted == [7788] and [cid for cid, _b in folded] == [5151]
    assert folded[0][1] == C.folded_under_block(_TARGET, 9001, lang="tr")
