# tests/service/test_one_block_on_the_page.py
"""A round publishes into ONE review block (one-review-block, spec B1, B2, B4, B5).

THE FAKE PULL REQUEST BELOW KEEPS GITHUB'S RULES AS THEY WERE MEASURED on 2026-10-20 (a review-removal trial on a real
pull request, its two logs `trial-log.json` and `trial2-log.json` copied in `test_a_review_block_is_edited_and_removed`)
and 2026-10-22 (a trial of empty review-body edits on a real pull request): a submitted review's body can be rewritten;
an empty body is refused once no comment stands under it; a body already emptied takes no edit at all; a review with no
body and no comment answers 404. So an order this file's code got wrong would leave the fake's page in the state the
real one would be left in, and the assertions read that page.

`block.publish` is asked directly for what it does to the page, and the handler is driven once per ending it has to
tell apart: a block, the placeholder as today, and a repository outside the switch.
"""
from __future__ import annotations

import dataclasses
import functools
import re

import pytest

from diffox.comment import summary
from diffox.service import block, handler, records
from diffox.service import comment as C
from diffox.service import thumbs
from diffox.service.addressed import Earlier, Judged
from diffox.service.github import GitHubError
from diffox.service.handler import review
from diffox.service.identity import ReviewTarget
from tests.service.test_handler import (  # noqa: F401 - fixtures by name
    keyed, _PAYLOAD, _PLACEABLE, _USAGE, _Delivery, _Settings, _quiet_addressed, _quiet_judge, _quiet_notice, _quiet_react,
    _quiet_react_comment, _quiet_supersede, _quiet_unreact, _runner, seeded,
)

BOT = 99
PERSON = 4242
H1 = "1" * 40
H2 = "abc123"
_TARGET = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha=H2, base_ref="main")
_R = "/repos/acme/widgets"
_REVIEWS = f"{_R}/pulls/12/reviews"
_GONE = GitHubError("gone (404)", status=404)


def _marker(n: int) -> str:
    return f"<!-- diffox:f={n:012x} -->"


def _finding(n: int, line: int, *, path="app/pay.py") -> dict:
    """An inline comment as `_inline_comments` builds it: where it stands, and a body ending in its marker."""
    return {"path": path, "line": line, "side": "RIGHT", "body": f"finding {n}\n\n{_marker(n)}"}


def _md(sha=H2, *, links=()) -> str:
    """A summary the way `render` writes one: the markers first, then the table — an earlier finding's row linking the
    thread it has stood in since its round (`summary._discussion_url`, drawn by `_inline_index`)."""
    rows = "".join(f'\n| <a href="{summary._discussion_url("acme/widgets", 12, c)}"><code>app/pay.py</code></a> | x |'
                   for c in links)
    return summary.MARKER + summary.sha_marker(sha) + "\n### 2 findings\n| where | what |\n|:--|:--|" + rows


class _PR:
    """One pull request's reviews and inline comments, kept the way GitHub keeps them and answering what it answers."""

    def __init__(self):
        self.reviews: dict = {}
        self.comments: dict = {}
        self.reactions: dict = {}
        self.minimized: list = []
        #: Every call in order, and — written into the same list by `_Keep` — every write to the record.
        self.events: list = []
        #: `(method, path)` -> the exception GitHub answers it with.
        self.refuse: dict = {}
        #: `(method, path)` -> exceptions GitHub answers the next calls with, one each, then answers as usual.
        self.flaky: dict = {}
        self._ids = iter(range(5000, 6000))

    def block(self, review_id, comments: dict, *, body=None) -> C.LivingBlock:
        """A block of ours already on the page, its comments `{id: inline comment}`; answered as `living_block`
        would read it back."""
        self.reviews[review_id] = {"body": body if body is not None else block.block_body(_md(H1))}
        for cid, comment in comments.items():
            self.comments[cid] = {"id": cid, "review": review_id, "node_id": f"PRRC_{cid}", "user": {"id": BOT},
                                  **comment}
        return C.LivingBlock(review_id, f"PRR_{review_id}", H1, self.of(review_id))

    def reply(self, to: int, *, by=PERSON) -> None:
        cid = next(self._ids)
        self.comments[cid] = {"id": cid, "review": -1, "in_reply_to_id": to, "user": {"id": by}, "body": "why?",
                              "path": self.comments[to]["path"], "line": self.comments[to].get("line")}

    def of(self, review_id) -> list:
        return sorted(c for c, row in self.comments.items() if row["review"] == review_id)

    def writes(self, review_id=None) -> list:
        """The calls that changed the page, `(method, path)`, optionally about one review and its comments only."""
        out = [(m, p) for m, p, *_ in self.events if m in ("POST", "PUT", "DELETE") and p != "/graphql"]
        return out if review_id is None else [w for w in out if f"/reviews/{review_id}" in w[1]]

    def gone(self, review_id) -> bool:
        return review_id not in self.reviews or (not self.reviews[review_id]["body"] and not self.of(review_id))

    def __call__(self, method, path, *, token=None, body=None):
        base = path.partition("?")[0]
        self.events.append((method, base, body))
        if (method, base) in self.refuse:
            raise self.refuse[(method, base)]
        if self.flaky.get((method, base)):
            raise self.flaky[(method, base)].pop(0)
        if method == "POST" and base == _REVIEWS:
            rid = next(self._ids)
            self.reviews[rid] = {"body": body.get("body") or ""}
            for comment in body["comments"]:
                cid = next(self._ids)
                self.comments[cid] = {"id": cid, "review": rid, "node_id": f"PRRC_{cid}", "user": {"id": BOT},
                                      **comment}
            return 200, {"id": rid, "node_id": f"PRR_{rid}"}
        if method == "GET" and base == f"{_R}/pulls/12/comments":
            # EACH ROW NAMES ITS REVIEW AS GITHUB LISTS IT, `pull_request_review_id` (`_LISTED` in
            # `test_a_finding_with_no_line_gets_a_comment_on_its_file`, as GitHub answered), beside the fake's
            # own `review`.
            return 200, {"items": [{**row, "pull_request_review_id": row["review"]}
                                   for _c, row in sorted(self.comments.items())]}
        if method == "GET" and base == _REVIEWS:
            # WHAT `living_block` READS, AND WHAT A REFUSED POST ASKS (`comment._create_review`: a 422 is asked about a
            # pending review of ours before it is believed). None of these is pending.
            return 200, {"items": [{"id": rid, "node_id": f"PRR_{rid}", "user": {"id": BOT}, "state": "COMMENTED",
                                    "body": r["body"]} for rid, r in sorted(self.reviews.items())]}
        found = re.fullmatch(rf"{_REVIEWS}/(\d+)(/comments)?", base)
        if found:
            rid = int(found[1])
            if found[2]:
                return 200, {"items": [dict(self.comments[c]) for c in self.of(rid)]}
            if method == "PUT":
                # 🔴 A BODY ALREADY EMPTIED TAKES NO EDIT AT ALL — not "" again and not a pointer: GitHub answers 422
                # "Could not edit a review with a missing body." (the empty-body trial of 2026-10-22, its second and
                # third PUT). This fake let both through until a change put every
                # finding on the page twice: the move emptied the old body and then asked `remove_review` to empty it
                # again, and no test here could see it.
                if not self.reviews[rid]["body"]:
                    raise GitHubError(f"PUT {base} failed (422)", status=422)
                # "Body required for pull request reviews that are comments…" once no comment stands under it
                # (the review-removal trial of 2026-10-20, `trial2-log.json`, "A empty body").
                if not body["body"] and not self.of(rid):
                    raise GitHubError(f"PUT {base} failed (422)", status=422)
                self.reviews[rid]["body"] = body["body"]
                return 200, {"id": rid}
            if method == "GET":
                if self.gone(rid):
                    raise GitHubError(f"GET {base} failed (404)", status=404)
                return 200, {"id": rid, "body": self.reviews[rid]["body"]}
        found = re.fullmatch(rf"{_R}/pulls/comments/(\d+)(/reactions)?", base)
        if found:
            cid = int(found[1])
            if found[2]:
                return 200, {"items": [{"content": c} for c in self.reactions.get(cid, [])]}
            if cid not in self.comments:
                raise GitHubError(f"{method} {base} failed (404)", status=404)
            if method == "DELETE":
                del self.comments[cid]
                return 204, {}
            return 200, dict(self.comments[cid])
        if method == "POST" and base == "/graphql":
            self.minimized.append(body["variables"]["id"])
            return 200, {"data": {"minimizeComment": {"minimizedComment": {"isMinimized": True}}}}
        raise AssertionError(f"unscripted call: {method} {path}")


class _Keep:
    """The record's half of a move, written into the page's event list so one order covers both."""

    def __init__(self, pr: _PR, *, refuse=()):
        self.pr, self.refuse = pr, set(refuse)

    def posted(self):
        self.pr.events.append(("record", "posted", None))

    def retire(self, old, up, down, new):
        self.pr.events.append(("record", "retire", (old, up, down, new)))
        return old not in self.refuse

    def keep(self) -> block.Keep:
        return block.Keep(posted=self.posted, retire=self.retire)

    def retired(self) -> list:
        return [e[2] for e in self.pr.events if e[:2] == ("record", "retire")]


def _publish(pr: _PR, *, living, new=(), reposts=(), judged=True, changed=(), replied=(), unsure=(), md=None,
             keep=None):
    return block.publish(_TARGET, token="t", living=living, summary_md=md if md is not None else _md(),
                         new_comments=list(new), open_comments=list(reposts), earlier_judged=judged,
                         changed=list(changed), replied=set(replied), unsure=set(unsure), lang="tr",
                         keep=(keep or _Keep(pr)).keep(), request=pr)


def _index(events, wanted) -> int:
    return next(i for i, e in enumerate(events) if wanted(e))


# --- B1 and B2: the first round -----------------------------------------------------------------------------------

def test_a_first_round_with_findings_posts_one_block_and_deletes_the_placeholder_publish_half():
    pr = _PR()

    got = _publish(pr, living=None, new=[_finding(1, 12)])

    assert got.fell_back is None and got.moved is False and got.kept_old is False
    assert pr.writes() == [("POST", _REVIEWS)], "one block, and nothing else written"
    assert pr.reviews[got.review_id]["body"] == _md(), "the block's body IS the summary, byte for byte (B1)"
    assert [pr.comments[c]["line"] for c in pr.of(got.review_id)] == [12], "its finding is its inline comment"


def test_a_first_round_without_findings_writes_nothing_and_says_the_issue_comment_takes_it():
    """B1: a block with no inline comment could never be removed (trial2), so a round with nothing to post and no
    block has nothing to put in one."""
    pr = _PR()

    got = _publish(pr, living=None, new=[])

    assert got == block.BlockResult(None, False, False, "no_findings")
    assert pr.events == []


def test_a_refused_first_block_falls_back_to_the_issue_comment():
    pr = _PR()
    pr.refuse[("POST", _REVIEWS)] = GitHubError("POST failed (422)", status=422)

    got = _publish(pr, living=None, new=[_finding(1, 12)])

    assert got.review_id is None and got.fell_back == "refused"


# --- B4: nothing new ----------------------------------------------------------------------------------------------

def test_a_later_round_with_nothing_new_edits_the_block_and_posts_no_review():
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})

    got = _publish(pr, living=living, new=[], reposts=[block.Repost(101, _finding(1, 12))])

    assert got == block.BlockResult(77, False, False, None)
    assert pr.writes() == [("PUT", f"{_REVIEWS}/77")], "an edit and nothing else: no review posted, nobody notified"
    assert pr.reviews[77]["body"] == _md() and pr.of(77) == [101], "the block stands where it was, rewritten"


def test_a_changed_finding_gets_its_line_and_is_minimized_resolved():
    """B4: the ✅ line is `addressed.settle`'s, after the post (the handler's test below hands it the judged answer);
    the minimize is the block's. Only the block's own comments: an older block's are left as they are (B8)."""
    pr = _PR()
    pr.block(66, {555: _finding(5, 30)}, body="`1111111` · 1 bulgu yazıldı")
    living = pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14)})

    got = _publish(pr, living=living, new=[], changed=[102, 555])

    assert got.review_id == 77
    assert pr.minimized == ["PRRC_102"], "the changed comment is folded as resolved, by its own node id"
    asked = [e for e in pr.events if e[1] == "/graphql"]
    assert asked[0][2]["variables"]["classifier"] == "RESOLVED"
    assert pr.of(77) == [101, 102], "and nothing is deleted on an edit"


def test_a_refused_body_edit_falls_back_to_todays_issue_comment_summary_publish_half():
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})
    before = pr.reviews[77]["body"]
    pr.refuse[("PUT", f"{_REVIEWS}/77")] = GitHubError("PUT failed (403)", status=403)

    got = _publish(pr, living=living, new=[], changed=[101])

    assert got.fell_back == "refused" and got.review_id is None
    assert pr.reviews[77]["body"] == before and pr.minimized == [], "a block the App cannot edit is left as it was"


def test_a_restored_suggestion_button_alone_does_not_move_the_block():
    """Ruling 4: a restore re-posts a comment for an OLD finding (`_inline_comments`' stale anchor) and moves nothing;
    the next move re-anchors every open finding anyway."""
    living = C.LivingBlock(77, "PRR_77", H1, [101])
    restore = _finding(1, 13)
    plan = block.plan(living, None, judged=Judged((), True), carried=[], inline=[restore], restored=[restore])
    pr = _PR()
    pr.block(77, {101: _finding(1, 12)})

    got = _publish(pr, living=living, new=plan.new_comments)

    assert plan.new_comments == []
    assert got.moved is False and pr.writes() == [("PUT", f"{_REVIEWS}/77")]


# --- B5: the move -------------------------------------------------------------------------------------------------

def _old_block(pr):
    """Block 77: 101 open on lines that stand, 102 whose lines changed, 103 found again this round."""
    return pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14), 103: _finding(3, 16)})


def test_a_new_finding_moves_the_block_new_first_then_the_old_emptied_then_its_comments_deleted():
    pr = _PR()
    living = _old_block(pr)
    pr.reactions[102] = ["-1"]
    keep = _Keep(pr)

    got = _publish(pr, living=living, new=[_finding(9, 20)], changed=[102], keep=keep,
                   reposts=[block.Repost(101, _finding(1, 12)), block.Repost(103, _finding(3, 16))])

    assert got.moved is True and got.kept_old is False and got.fell_back is None
    assert pr.gone(77), "the old block is off the page"
    assert sorted(got.deleted) == [101, 102, 103]
    events = pr.events
    post = _index(events, lambda e: e[:2] == ("POST", _REVIEWS))
    emptied = _index(events, lambda e: e[:2] == ("PUT", f"{_REVIEWS}/77"))
    assert post < emptied, "NEW BEFORE OLD: a failure half-way leaves two blocks and never none"
    assert events[emptied][2] == {"body": ""}, "the body is emptied while its comments still stand"
    for old in (101, 102, 103):
        delete = _index(events, lambda e, old=old: e[:2] == ("DELETE", f"{_R}/pulls/comments/{old}"))
        retire = _index(events, lambda e, old=old: e[:2] == ("record", "retire") and e[2][0] == old)
        assert emptied < retire < delete, f"comment {old}: its reading is kept before it is deleted (R1)"
    assert _index(events, lambda e: e[:2] == ("record", "posted")) < _index(
        events, lambda e: e[:2] == ("record", "retire")), "the new block's comment ids are named before any old one goes"
    assert (102, 0, 1, None) in keep.retired(), "a comment that went with the block keeps its 👎, and names no re-post"
    assert pr.reviews[got.review_id]["body"] == _md(), "the new block's body is the summary"


def test_every_open_finding_is_reposted_in_the_move_including_one_found_again():
    pr = _PR()
    living = _old_block(pr)
    keep = _Keep(pr)
    judged = Judged((_earlier(101), _earlier(102, verdict="changed"), _earlier(103, refound=True)), True)
    plan = block.plan(living, block.read_threads(_TARGET, token="t", bot_id=BOT, request=pr), judged=judged,
                      carried=[{"comment_id": 101}], inline=[_finding(9, 20)], restored=[])

    got = _publish(pr, living=living, new=plan.new_comments, reposts=plan.open_comments, changed=plan.changed,
                   keep=keep)

    assert [r.old_id for r in plan.open_comments] == [101, 103], "the carried one and the one found again"
    new_bodies = sorted(pr.comments[c]["body"] for c in pr.of(got.review_id))
    assert new_bodies == sorted([_finding(1, 12)["body"], _finding(3, 16)["body"], _finding(9, 20)["body"]]), (
        "re-posted with the same text and fingerprint marker, beside this round's new one")
    reposted_as = {old: new for old, _up, _down, new in keep.retired()}
    assert reposted_as[102] is None and {reposted_as[101], reposted_as[103]} <= set(pr.of(got.review_id))
    assert pr.comments[reposted_as[101]]["line"] == 12, "where GitHub anchors it now"


def test_a_relinked_table_points_at_the_comments_that_exist():
    """R4: the carried row linked the old comment, which the move deletes; the new block's body names the re-post."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))],
                   md=_md(links=[101]))

    reposted = next(c for c in pr.of(got.review_id) if _marker(1) in pr.comments[c]["body"])
    assert pr.reviews[got.review_id]["body"] == _md(links=[reposted])
    assert "discussion_r101" not in pr.reviews[got.review_id]["body"]


def test_a_thread_a_person_replied_to_stays_and_the_old_block_gets_the_pointer():
    """Ruling 5: the reply cannot be moved or deleted, so its finding is not re-posted, the new table links up to it,
    the old block keeps it under one line, and is not minimized."""
    pr = _PR()
    living = _old_block(pr)
    pr.reply(101)
    judged = Judged((_earlier(101), _earlier(102, verdict="changed"), _earlier(103, refound=True)), True)
    plan = block.plan(living, block.read_threads(_TARGET, token="t", bot_id=BOT, request=pr), judged=judged,
                      carried=[{"comment_id": 101}], inline=[_finding(9, 20)], restored=[])

    got = _publish(pr, living=living, new=plan.new_comments, reposts=plan.open_comments, changed=plan.changed,
                   replied=plan.replied, md=_md(links=[101]))

    assert plan.replied == {101} and [r.old_id for r in plan.open_comments] == [103]
    assert got.moved is True and got.kept_old is True
    assert pr.of(77) == [101], "the replied thread stays; the old block's other comments are deleted"
    old_body = pr.reviews[77]["body"]
    assert old_body.endswith(summary.pointer_body("tr")), old_body
    assert summary.SUPERSEDED_MARKER in old_body and summary.MARKER in old_body, (
        "markers kept, folded: `living_block` skips it as it skips a superseded body")
    assert C.living_block(_TARGET, token="t", bot_id=BOT, request=pr).id == got.review_id
    assert "PRR_77" not in pr.minimized, "not minimized: whether that hides its threads is not known"
    assert "discussion_r101" in pr.reviews[got.review_id]["body"], "the new table links up to the thread that stayed"


def test_a_refused_new_block_rewrites_the_old_one_with_the_full_table_and_deletes_nothing():
    """Ruling 1 (it replaces "post it again without inline comments"): a review with no inline comment can never be
    removed (trial2), so a refused or unknown `POST /reviews` in a move degrades to B4 — the old block's body becomes
    the whole table, the new findings listed without a thread link, no review is posted and nothing is deleted."""
    pr = _PR()
    living = _old_block(pr)
    pr.refuse[("POST", _REVIEWS)] = GitHubError("POST failed (422)", status=422)
    unplaced = _md() + "\n| app/pay.py:20 | finding 9, on no thread |"

    got = block.publish(_TARGET, token="t", living=living, summary_md=_md(), new_comments=[_finding(9, 20)],
                        open_comments=[block.Repost(101, _finding(1, 12))], earlier_judged=True, changed=[],
                        replied=set(), lang="tr", keep=_Keep(pr).keep(), unplaced_md=unplaced, request=pr)

    assert got.review_id == 77 and got.moved is False and got.kept_old is True and got.fell_back is None
    assert pr.reviews[77]["body"] == unplaced, (
        "fix round 3: the old block carries the table the summary draws when this round's new findings are on no line")
    assert pr.of(77) == [101, 102, 103] and len(pr.reviews) == 1, "nothing deleted and no other review posted"


def test_a_new_block_whose_answer_never_came_is_treated_as_refused():
    pr = _PR()
    living = _old_block(pr)
    pr.refuse[("POST", _REVIEWS)] = TimeoutError("read timed out")

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))])

    assert got.review_id == 77 and pr.of(77) == [101, 102, 103]


def test_earlier_findings_not_judged_in_full_move_nothing_out_of_the_old_block():
    pr = _PR()
    living = _old_block(pr)
    keep = _Keep(pr)

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))],
                   judged=False, keep=keep)

    assert got.moved is True and got.kept_old is True
    assert [pr.comments[c]["body"] for c in pr.of(got.review_id)] == [_finding(9, 20)["body"]], (
        "the new block carries this round's new findings only")
    assert pr.of(77) == [101, 102, 103] and pr.reviews[77]["body"].endswith(summary.pointer_body("tr"))
    assert keep.retired() == [] and got.deleted == ()


def _old_writes(pr, review_id=77) -> list:
    """Every body sent over review `review_id`, in order — refused ones too: what was ASKED of GitHub."""
    return [b["body"] for m, p, b in pr.events if m == "PUT" and p == f"{_REVIEWS}/{review_id}"]


def _markers_on_the_page(pr) -> list:
    """The fingerprint marker of every comment on the page, one entry per comment: a finding twice is a marker twice."""
    return sorted(m for row in pr.comments.values() for m in re.findall(r"diffox:f=([0-9a-f]+)", row.get("body") or ""))


def test_a_comment_whose_reading_could_not_be_kept_is_not_deleted():
    """R1: a reading that did not reach the record is a reaction lost for good once its comment goes.

    THE RECORD ANSWERS AFTER THE OLD BODY WAS WRITTEN, and nothing else stayed, so that write emptied it. This test
    said the comment then stood under the pointer; GitHub refuses any edit of a body already emptied (the empty-body
    trial of 2026-10-22), so it stands under the empty body, and no pointer is asked."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14)})

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))],
                   changed=[102], keep=_Keep(pr, refuse=[102]))

    assert pr.of(77) == [102] and got.kept_old is True
    assert _old_writes(pr) == [""], "one write of the old body, and nothing asked of a body GitHub will not edit"
    assert got.deleted == (101,)


def test_a_re_post_github_did_not_confirm_leaves_its_old_comment():
    """A file comment can be declined inside a review that still goes up (`_with_file_threads`): a finding whose re-post
    is not on the new block keeps its old comment, never none."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14)})
    real = pr.__call__

    def dropping(method, path, **k):
        if method == "POST" and path == _REVIEWS:
            k = {**k, "body": {**k["body"], "comments": [c for c in k["body"]["comments"] if _marker(2) not in c["body"]]}}
        return real(method, path, **k)

    got = block.publish(_TARGET, token="t", living=living, summary_md=_md(), new_comments=[_finding(9, 20)],
                        open_comments=[block.Repost(101, _finding(1, 12)), block.Repost(102, _finding(2, 14))],
                        earlier_judged=True, changed=[], replied=set(), unsure=set(), lang="tr",
                        keep=_Keep(pr).keep(), request=dropping)

    assert pr.of(77) == [102] and got.deleted == (101,) and got.kept_old is True


def test_a_new_block_that_cannot_be_read_back_confirms_no_re_post():
    """Never none: a re-post nobody saw on the page is not one, so the comment it would replace stays. The comment
    whose finding is closed goes as it would."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14)})
    pr.refuse[("GET", f"{_REVIEWS}/5000/comments")] = GitHubError("GET failed (502)", status=502)

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))],
                   changed=[102])

    assert got.review_id == 5000, "the fake's first id: the new block is the one whose listing failed"
    assert pr.of(77) == [101] and got.deleted == (102,) and got.kept_old is True


@pytest.mark.parametrize("failure", [TimeoutError("read timed out"), GitHubError("GET failed (429)", status=429),
                                     GitHubError("GET failed (502)", status=502)])
def test_a_read_that_fails_twice_leaves_one_copy_the_old_and_the_table_links_it(failure):
    """R1 (fix rounds 1 and 2): a read that failed is not "nobody reacted since the timer's last read", so the comment
    is not retired and not deleted. And nothing asks again later — it is under the pointer, which no move reads — so its
    re-post is taken back off the new block: the finding is on the page once, as the old comment with its reactions,
    and the new table links up to it, as it does a thread somebody replied to."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14)})
    pr.refuse[("GET", f"{_R}/pulls/comments/101/reactions")] = failure
    keep = _Keep(pr)

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))],
                   changed=[102], keep=keep, md=_md(links=[101]))

    reads = [e for e in pr.events if e[:2] == ("GET", f"{_R}/pulls/comments/101/reactions")]
    assert len(reads) == 2, "asked once more straight away"
    assert [r[0] for r in keep.retired()] == [102], "only the comment whose reading was taken is retired"
    assert pr.of(77) == [101] and got.deleted == (102,) and got.kept_old is True
    assert pr.reviews[77]["body"].endswith(summary.pointer_body("tr"))
    assert [pr.comments[c]["body"] for c in pr.of(got.review_id)] == [_finding(9, 20)["body"]], (
        "its re-post is taken back: the finding is on the page once")
    assert pr.reviews[got.review_id]["body"] == _md(links=[101]), "and the new table links the copy that stays"


def test_a_table_that_cannot_be_pointed_back_keeps_both_copies_rather_than_a_dead_link():
    """R4 over "once": the re-post is taken back only after the new table links the old comment. A body GitHub refuses
    leaves both copies standing, each link pointing at one that exists."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})
    pr.refuse[("GET", f"{_R}/pulls/comments/101/reactions")] = GitHubError("GET failed (502)", status=502)
    puts = []

    def second_put_refused(method, path, **k):
        if method == "PUT" and path == f"{_REVIEWS}/5000":
            puts.append(k["body"]["body"])
            if len(puts) == 2:
                raise GitHubError("PUT failed (403)", status=403)
        return pr(method, path, **k)

    got = block.publish(_TARGET, token="t", living=living, summary_md=_md(links=[101]), new_comments=[_finding(9, 20)],
                        open_comments=[block.Repost(101, _finding(1, 12))], earlier_judged=True, changed=[],
                        replied=set(), lang="tr", keep=_Keep(pr).keep(), request=second_put_refused)

    reposted = next(c for c in pr.of(got.review_id) if _marker(1) in pr.comments[c]["body"])
    assert pr.of(77) == [101] and pr.reviews[got.review_id]["body"] == _md(links=[reposted])
    assert len(puts) == 2, "the relink, then the refused pointing back"


def test_a_read_that_fails_once_is_asked_again_and_the_move_goes_on():
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})
    pr.flaky[("GET", f"{_R}/pulls/comments/101/reactions")] = [GitHubError("GET failed (502)", status=502)]
    pr.reactions[101] = ["+1"]
    keep = _Keep(pr)

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))], keep=keep,
                   md=_md(links=[101]))

    (old, up, down, new), = keep.retired()
    assert (old, up, down) == (101, 1, 0) and new in pr.of(got.review_id)
    assert pr.gone(77) and got.deleted == (101,)
    assert pr.reviews[got.review_id]["body"] == _md(links=[new]), "the table links the re-post, which stands"


def test_a_comment_that_is_already_gone_is_retired_on_the_reading_the_record_holds():
    """A 404 on its reactions is a comment somebody deleted first: nothing can be read from it ever again, so it is
    retired on what the timer last wrote (`None` twice) and its delete answers 404, which is done."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14)})
    del pr.comments[101]
    pr.refuse[("GET", f"{_R}/pulls/comments/101/reactions")] = GitHubError("GET failed (404)", status=404)
    keep = _Keep(pr)

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))],
                   changed=[102], keep=keep)

    assert (101, None, None) == keep.retired()[0][:3] and got.deleted == (101, 102) and pr.gone(77)


def test_a_comment_the_new_table_still_links_is_not_deleted():
    """R4 (fix round 1): the held line links a 👎'd comment as the way back (`summary._declined_line`), and `plan`
    sends a 👎'd comment with the old block. A comment the final body links stays where it is."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14)})
    declined = (f'\nmarked 👎 — take it off to see it again: '
                f'<a href="{summary._discussion_url("acme/widgets", 12, 102)}">see</a>')

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))],
                   md=_md() + declined)

    assert pr.of(77) == [102] and got.deleted == (101,) and got.kept_old is True
    assert "discussion_r102" in pr.reviews[got.review_id]["body"], "and the link it keeps points at a comment that exists"


def test_a_finding_the_record_cannot_name_stays_where_it_is():
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12), 104: _finding(4, 18)})

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))],
                   unsure=[104])

    assert pr.of(77) == [104] and got.deleted == (101,)


def test_an_old_block_the_app_cannot_empty_stays_whole_and_nothing_is_retired():
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})
    pr.refuse[("PUT", f"{_REVIEWS}/77")] = GitHubError("PUT failed (403)", status=403)
    keep = _Keep(pr)

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))], keep=keep,
                   md=_md(links=[101]))

    assert got.moved is True and got.kept_old is True and got.deleted == ()
    assert pr.of(77) == [101] and keep.retired() == [], "a comment that stands keeps its own record"
    # FIX ROUND 2: and its finding is on the page once — the re-post is taken back and the table links the old one.
    assert [pr.comments[c]["body"] for c in pr.of(got.review_id)] == [_finding(9, 20)["body"]]
    assert pr.reviews[got.review_id]["body"] == _md(links=[101])


# --- the old block's body is written ONCE -----------------------------------------------------------------------------
#
# The move emptied the old body and then asked `remove_review` to empty it again; GitHub refuses any edit of a body
# already emptied (the empty-body trial of 2026-10-22), so the removal stopped before its
# first DELETE, `_point` was refused the same way, and every finding stood twice — old comment and re-post. Each test
# below reads the page the fake is left with, and the fake refuses what GitHub refused
# (`test_the_fake_answers_a_body_edit_as_github_did`).

def test_the_fake_answers_a_body_edit_as_github_did():
    """THE FIXTURE AGAINST ITS ARTIFACTS, step for step. 2026-10-22, on a merged pull request (the empty-body trial's
    log): PUT "" 200, PUT "" 422, PUT pointer 422, GET 200, DELETE the comment 204, GET 404. 2026-10-20 (the
    review-removal trial's `trial2-log.json`, run A): DELETE the comment 204, GET 200, PUT "" 422, GET 200."""
    def asked(pr, method, path, body=None):
        try:
            return pr(method, path, body=body)[0]
        except GitHubError as exc:
            return exc.status

    pr = _PR()
    pr.block(77, {101: _finding(1, 12)})
    assert [asked(pr, "PUT", f"{_REVIEWS}/77", {"body": ""}), asked(pr, "PUT", f"{_REVIEWS}/77", {"body": ""}),
            asked(pr, "PUT", f"{_REVIEWS}/77", {"body": "⏪ trial pointer"}), asked(pr, "GET", f"{_REVIEWS}/77"),
            asked(pr, "DELETE", f"{_R}/pulls/comments/101"), asked(pr, "GET", f"{_REVIEWS}/77")] == [
        200, 422, 422, 200, 204, 404]

    pr = _PR()
    pr.block(78, {102: _finding(2, 14)})
    assert [asked(pr, "DELETE", f"{_R}/pulls/comments/102"), asked(pr, "GET", f"{_REVIEWS}/78"),
            asked(pr, "PUT", f"{_REVIEWS}/78", {"body": ""}), asked(pr, "GET", f"{_REVIEWS}/78")] == [204, 200, 422, 200]


def test_a_move_nobody_replied_to_leaves_one_block_and_every_finding_once():
    pr = _PR()
    living = _old_block(pr)

    got = _publish(pr, living=living, new=[_finding(9, 20)], changed=[102],
                   reposts=[block.Repost(101, _finding(1, 12)), block.Repost(103, _finding(3, 16))])

    with pytest.raises(GitHubError) as read:
        pr("GET", f"{_REVIEWS}/77")
    assert read.value.status == 404, "the old block is gone as GitHub says it: read back, 404"
    assert [rid for rid in pr.reviews if not pr.gone(rid)] == [got.review_id], "exactly one block on the page"
    assert _markers_on_the_page(pr) == sorted(f"{n:012x}" for n in (1, 3, 9)), (
        "every open finding once, and the new one: no marker twice, and the closed one (2) gone with the block")
    assert _old_writes(pr) == [""], "the old body written once, emptied while its comments stood"
    assert got.kept_old is False and sorted(got.deleted) == [101, 102, 103]


def test_a_move_with_a_replied_thread_points_the_old_block_once_and_keeps_the_thread():
    """Ruling 5 under the one-write rule: the replied thread stays, so the one write is the pointer — never an empty
    body first (after which the pointer could not be written at all)."""
    pr = _PR()
    living = _old_block(pr)
    pr.reply(101)

    got = _publish(pr, living=living, new=[_finding(9, 20)], changed=[102], replied=[101],
                   reposts=[block.Repost(103, _finding(3, 16))], md=_md(links=[101]))

    assert _old_writes(pr) == [block._pointer(living, "tr")], "ONE write of the old body, and it is the pointer"
    assert pr.reviews[77]["body"].endswith(summary.pointer_body("tr")) and pr.of(77) == [101]
    assert not pr.gone(77) and got.kept_old is True and sorted(got.deleted) == [102, 103]
    assert _markers_on_the_page(pr) == sorted(f"{n:012x}" for n in (1, 3, 9)), "every finding once"


def test_a_move_whose_reading_fails_writes_the_old_body_once_as_the_pointer():
    """R1 before the write: the reading is taken first, so a comment that stays for a failed read is known when the old
    body is written — and the write is the pointer over it, not "" (after which GitHub takes no pointer)."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14)})
    pr.refuse[("GET", f"{_R}/pulls/comments/101/reactions")] = GitHubError("GET failed (502)", status=502)

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))],
                   changed=[102], md=_md(links=[101]))

    assert _old_writes(pr) == [block._pointer(living, "tr")], "ONE write, the pointer"
    written = _index(pr.events, lambda e: e[:2] == ("PUT", f"{_REVIEWS}/77"))
    read = [i for i, e in enumerate(pr.events) if e[1].endswith("/reactions")]
    assert read and max(read) < written, "every reading asked before the old body is touched"
    assert pr.of(77) == [101] and got.deleted == (102,) and got.kept_old is True
    assert _markers_on_the_page(pr) == sorted(f"{n:012x}" for n in (1, 9)), "the finding once, as the old comment"
    assert pr.reviews[got.review_id]["body"] == _md(links=[101])


def test_a_refused_pointer_leaves_the_old_block_whole_because_nothing_was_written_before_it():
    """The one write is the first: refused, the old block is as it was — body, comments, record. GitHub here refuses
    the POINTER only, so that "" first and the pointer after (the order before the fix) gets past the empty write
    and leaves the old block emptied with its comments half deleted."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14)})
    before = pr.reviews[77]["body"]
    pr.refuse[("GET", f"{_R}/pulls/comments/101/reactions")] = GitHubError("GET failed (502)", status=502)
    keep = _Keep(pr)

    def pointer_refused(method, path, **k):
        if method == "PUT" and path == f"{_REVIEWS}/77" and k["body"]["body"]:
            pr.events.append((method, path, k["body"]))
            raise GitHubError("PUT failed (403)", status=403)
        return pr(method, path, **k)

    got = block.publish(_TARGET, token="t", living=living, summary_md=_md(links=[101]), new_comments=[_finding(9, 20)],
                        open_comments=[block.Repost(101, _finding(1, 12))], earlier_judged=True, changed=[102],
                        replied=set(), lang="tr", keep=keep.keep(), request=pointer_refused)

    assert _old_writes(pr) == [block._pointer(living, "tr")], "POSITIVE CONTROL: the one write was asked, and refused"
    assert pr.reviews[77]["body"] == before and pr.of(77) == [101, 102], "the old block whole"
    assert keep.retired() == [] and got.deleted == () and got.kept_old is True
    assert _markers_on_the_page(pr) == sorted(f"{n:012x}" for n in (1, 2, 9)), "every finding once"


def test_a_re_posted_comment_whose_reading_the_record_refused_stands_once_under_the_emptied_body():
    """A retire refused after the body was emptied: the comment stays where it is, under no pointer (none can be
    written), and `_once` takes its re-post back and links it from the new table — on the page once."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14)})

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))],
                   changed=[102], keep=_Keep(pr, refuse=[101]), md=_md(links=[101]))

    assert _old_writes(pr) == [""] and pr.of(77) == [101] and got.deleted == (102,)
    assert _markers_on_the_page(pr) == sorted(f"{n:012x}" for n in (1, 9)), "its finding once, as the old comment"
    assert pr.reviews[got.review_id]["body"] == _md(links=[101]), "and the new table links it where it stands"


def test_a_refused_delete_after_the_emptied_write_asks_nothing_more_of_the_old_body(capsys):
    """The emptied path with a DELETE GitHub refuses: the removal does not finish, and the old body — empty now — is not
    written again. Before the fix a removal that did not finish pointed it (`_point`), which GitHub refuses (422)."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14)})
    pr.refuse[("DELETE", f"{_R}/pulls/comments/102")] = GitHubError("DELETE failed (502)", status=502)

    got = _publish(pr, living=living, new=[_finding(9, 20)], reposts=[block.Repost(101, _finding(1, 12))],
                   changed=[102])

    assert ("DELETE", f"{_R}/pulls/comments/102") in pr.writes(), "POSITIVE CONTROL: the refused delete was asked"
    assert _old_writes(pr) == [""], "ONE write of the old body, and nothing asked of it once it is empty"
    assert pr.of(77) == [102] and got.kept_old is True
    assert "the old block did not go" in capsys.readouterr().err, "and the journal says the removal did not finish"


# --- the plan: which comment is which -----------------------------------------------------------------------------

def _earlier(comment_id, *, verdict="unchanged", refound=False, resolved=False, told=False, thread="T"):
    return Earlier(comment_id, "app/pay.py", 12, "WARNING", None, True, 0, 0, None if refound else verdict,
                   f"{thread}{comment_id}" if thread else None, resolved, told, refound)


def test_a_link_to_one_comment_is_never_read_inside_another_s():
    body = _md(links=[123]) + ' <a href="https://github.com/acme/widgets/pull/12#discussion_r12">see</a>'

    assert block._links(body, 12) and block._links(body, 123) and not block._links(body, 1)
    assert block._relink(body, {12: 9}) == _md(links=[123]) + (
        ' <a href="https://github.com/acme/widgets/pull/12#discussion_r9">see</a>'), "123 is left alone"


def test_a_comment_a_maintainer_deleted_is_not_posted_again_and_moves_nothing():
    """Ruling 4 (fix round 1): `_inline_comments` dedupes against the page, so a finding whose comment a person
    deleted is placed fresh. The record says it was shown and a move did not take it (`shown`): it is not new."""
    living = C.LivingBlock(77, "PRR_77", H1, [101])
    again, news = _finding(4, 18), _finding(9, 20)

    plan = block.plan(living, None, judged=Judged((), True), carried=[], inline=[again, news], restored=[],
                      shown={f"{4:012x}"})

    assert plan.new_comments == [news]
    assert block.fresh([again], [], shown={f"{4:012x}"}) == [] and block.fresh([again], [], shown=set()) == [again]


def test_a_new_finding_only_in_the_table_moves_the_block():
    """B5 (fix round 1): a new finding with no line to stand on is new all the same, and the move is what notifies.
    The new block carries every open finding re-posted; the new one is in its table."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})

    got = block.publish(_TARGET, token="t", living=living, summary_md=_md(), new_comments=[],
                        open_comments=[block.Repost(101, _finding(1, 12))], earlier_judged=True, changed=[],
                        replied=set(), lang="tr", keep=_Keep(pr).keep(), table_news=1, request=pr)

    assert got.moved is True and pr.gone(77)
    assert [pr.comments[c]["body"] for c in pr.of(got.review_id)] == [_finding(1, 12)["body"]]


def test_a_new_finding_only_in_the_table_with_nothing_to_re_post_edits_the_block():
    """No block without an inline comment (B1): with nothing to carry, the block is edited where it stands."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})

    got = block.publish(_TARGET, token="t", living=living, summary_md=_md(), new_comments=[], open_comments=[],
                        earlier_judged=True, changed=[101], replied=set(), lang="tr", keep=_Keep(pr).keep(),
                        table_news=1, request=pr)

    assert got == block.BlockResult(77, False, False, None) and pr.writes() == [("PUT", f"{_REVIEWS}/77")]


def test_table_news_counts_this_rounds_new_findings_that_stand_on_no_line():
    seen = {"aaaaaaaaaaaa": 2}
    on_line = {"message": "x <!-- diffox:f=bbbbbbbbbbbb -->", "severity": "ERROR"}
    in_table = {"message": "y <!-- diffox:f=cccccccccccc -->", "severity": "ERROR"}
    earlier = {"message": "z <!-- diffox:f=aaaaaaaaaaaa -->", "severity": "ERROR"}

    # NO REFUTED DIAGNOSTIC AMONG THEM: since 2026-10-26 what the repository check refuted never reaches this list
    # (`review._assemble`), so the count has no rule for one.
    assert block.table_news([on_line, in_table, earlier], {0}, seen) == 1
    assert block.table_news([on_line, in_table], {0, 1}, seen) == 0, "placed on a line: it is a comment, not a row"
    assert block.table_news([in_table], set(), None) == 1, "nobody could say what was published: the table calls it new"


def test_the_plan_moves_open_findings_and_lets_closed_ones_go():
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14), 103: _finding(3, 16), 104: _finding(4, 18),
                           105: _finding(5, 20), 106: _finding(6, 22)})
    judged = Judged((_earlier(101), _earlier(102, verdict="changed"), _earlier(103, resolved=True),
                     _earlier(104), _earlier(105, thread=None)), True)
    threads = block.read_threads(_TARGET, token="t", bot_id=BOT, request=pr)

    plan = block.plan(living, threads, judged=judged, carried=[{"comment_id": 101}], inline=[], restored=[])

    assert [r.old_id for r in plan.open_comments] == [101]
    assert plan.changed == [102]
    assert plan.unsure == {105, 106}, "no thread GitHub could name, and no row at all: neither is known to be closed"
    assert plan.earlier_judged is True
    # 103 (resolved by a person) and 104 (standing, unchanged, not carried: turned down with a 👎) go without a re-post.


def test_a_comment_github_no_longer_anchors_is_not_re_posted_and_stays():
    pr = _PR()
    living = pr.block(77, {101: {**_finding(1, 12), "line": None, "original_line": 12}})
    threads = block.read_threads(_TARGET, token="t", bot_id=BOT, request=pr)

    plan = block.plan(living, threads, judged=Judged((_earlier(101),), True), carried=[{"comment_id": 101}],
                      inline=[_finding(9, 20)], restored=[])

    assert plan.open_comments == [] and plan.unsure == {101}


def test_a_found_again_finding_on_a_dead_anchor_is_re_posted_on_the_fresh_one():
    pr = _PR()
    living = pr.block(77, {103: {**_finding(3, 16), "line": None, "original_line": 16}})
    restore = _finding(3, 17)

    plan = block.plan(living, block.read_threads(_TARGET, token="t", bot_id=BOT, request=pr),
                      judged=Judged((_earlier(103, refound=True),), True), carried=[],
                      inline=[_finding(9, 20), restore], restored=[restore])

    assert plan.open_comments == [block.Repost(103, restore)] and plan.new_comments == [_finding(9, 20)]


def test_a_thread_listing_that_could_not_be_read_moves_nothing_out():
    living = C.LivingBlock(77, "PRR_77", H1, [101])

    plan = block.plan(living, None, judged=Judged((_earlier(101),), True), carried=[{"comment_id": 101}],
                      inline=[_finding(9, 20)], restored=[])

    assert plan.earlier_judged is False


def test_a_file_comment_is_re_posted_on_its_file():
    row = {"id": 1, "path": "app/pay.py", "subject_type": "file", "line": None, "body": "x " + _marker(1)}

    assert block.repost_of(row) == {"path": "app/pay.py", "subject_type": "file", "body": row["body"]}
    assert block.repost_of({**row, "subject_type": "line", "line": 4, "start_line": 2, "side": "RIGHT"}) == {
        "path": "app/pay.py", "line": 4, "side": "RIGHT", "start_line": 2, "start_side": "RIGHT",
        "body": row["body"]}


# --- the handler ------------------------------------------------------------------------------------------------

def _on():
    """Inside the switch. Built per test: `_Settings` reads the scratch database's URL, set once the fixtures run."""
    return _Settings(one_block_repos=("acme/widgets",))


class _Handler:
    """One handout of the real `review`, inside or outside the switch, with GitHub's surfaces recorded."""

    def __init__(self, conn, work, monkeypatch):
        self.conn, self.work = conn, work
        self.deleted: list = []
        self.edited: list = []
        self.posts: list = []
        self.labels: list = []
        self.published: list = []
        self.folds: list = []
        monkeypatch.setattr("diffox.service.handler.resolved",
                            lambda t, **_: dataclasses.replace(t, head_sha=t.head_sha or H2, base_ref="main"))
        monkeypatch.setattr("diffox.service.handler.moved", lambda t, **_: None)
        monkeypatch.setattr("diffox.service.handler.post_pending", lambda *a, **k: 7788)
        monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})
        monkeypatch.setattr("diffox.service.handler.delete_comment",
                            lambda target, cid, *, token: self.deleted.append(cid))
        monkeypatch.setattr("diffox.service.handler.edit_comment",
                            lambda target, cid, body, *, token: self.edited.append((cid, body)))
        monkeypatch.setattr("diffox.service.handler.post_inline_review",
                            lambda *a, **k: pytest.fail("today's inline batch posted under the switch"))
        # THE BANNER (one-review-block Task 6) IS NOT THIS FILE'S SUBJECT, and its real calls reach GitHub: answered
        # "not put up", the round posts its placeholder as every test here was written for. Its own file is
        # `test_the_block_says_what_is_happening.py`.
        monkeypatch.setattr(block, "put_banner", lambda *a, **k: False)
        monkeypatch.setattr(block, "end_banner", lambda *a, **k: False)

    def round(self, *, settings=None, diagnostics=(), found_block=lambda *a, **k: None, publish=None,
              judge=_quiet_judge, addressed=_quiet_addressed, bot=BOT):
        def _post(*_a, **k):
            self.posts.append(k)
            return k.get("edit_id") or 4242

        def _publish(*a, **k):
            self.published.append(k)
            return publish(*a, **k)

        return review(self.conn, _Delivery(), settings=settings or _on(), google_api_key="k", token_for=lambda i: "t",
                      own_key_for=keyed(self.conn),
                      workspace=str(self.work),
                      run=_runner(self.work, usage=_USAGE, diagnostics=list(diagnostics), payload=_PAYLOAD),
                      post=_post, status=lambda *a, **k: self.labels.append(k.get("target_url")),
                      existing=lambda *a, **k: None, bot_id_for=lambda i: bot, react=_quiet_react,
                      unreact=_quiet_unreact, react_comment=_quiet_react_comment, notice=_quiet_notice,
                      addressed=addressed, supersede=lambda *a, **k: self.folds.append(k) or 0,
                      living=lambda *a, **k: None, judge=judge,
                      found_block=found_block,
                      publish_block=_publish if publish is not None else (
                          lambda *a, **k: pytest.fail("a repository outside the switch reached the block")))

    def funnel(self):
        return self.conn.execute("SELECT comment_id, funnel FROM reviews WHERE head_sha = %s AND repo = %s",
                                 (H2, "acme/widgets")).fetchone()


@pytest.mark.usefixtures("_database_gate")
def test_a_first_round_with_findings_posts_one_block_and_deletes_the_placeholder(seeded, tmp_path, monkeypatch):  # noqa: F811
    """THE FOLD'S HALF WAS REWRITTEN BY TASK 7 (B8, the ledger's note b). It asserted that a block round asks for no
    fold, because `supersede_summaries` kept one ISSUE comment standing and linked it as `#issuecomment-{keep_id}` — a
    review's number there would have folded the page under a link to nothing. The fold now takes the block itself
    (`block_id`) and keeps no issue comment, so a block round asks for it, by the block's number."""
    pr = _PR()
    world = _Handler(seeded, tmp_path, monkeypatch)

    got = world.round(diagnostics=[_PLACEABLE], publish=functools.partial(block.publish, request=pr))

    assert got in pr.reviews and pr.writes() == [("POST", _REVIEWS)], "one block"
    assert [pr.comments[c]["line"] for c in pr.of(got)] == [12], "the finding is its inline comment"
    assert summary.MARKER in pr.reviews[got]["body"] and summary.sha_marker(H2) in pr.reviews[got]["body"]
    assert world.posts == [], "no summary comment"
    assert world.deleted == [7788], "and the placeholder is taken off the page (B2)"
    assert [(k["keep_id"], k["block_id"]) for k in world.folds] == [(None, got)], (
        "the fold is asked for the block, and keeps no issue comment it would link a review's number as")
    assert world.labels[-1] == f"https://github.com/acme/widgets/pull/12#pullrequestreview-{got}"
    comment_id, funnel = world.funnel()
    assert comment_id is None and funnel["block"] == got and funnel["posted"] is True, (
        "published into the block: no issue comment named, the block's id kept (`record_published_in_block`)")


@pytest.mark.usefixtures("_database_gate")
def test_a_first_round_without_findings_writes_the_placeholder_as_today_and_posts_no_block(seeded, tmp_path,  # noqa: F811
                                                                                          monkeypatch):
    pr = _PR()
    world = _Handler(seeded, tmp_path, monkeypatch)

    got = world.round(diagnostics=[], publish=functools.partial(block.publish, request=pr))

    assert pr.events == [], "no block"
    assert got == 7788 and world.posts[0]["edit_id"] == 7788, "the placeholder becomes the result, as today (B1)"
    assert world.deleted == [] and len(world.folds) == 1, "and the fold runs as today"
    assert world.labels[-1] == "https://github.com/acme/widgets/pull/12#issuecomment-7788"


@pytest.mark.usefixtures("_database_gate")
def test_a_refused_body_edit_falls_back_to_todays_issue_comment_summary(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})
    pr.refuse[("PUT", f"{_REVIEWS}/77")] = GitHubError("PUT failed (403)", status=403)
    world = _Handler(seeded, tmp_path, monkeypatch)

    got = world.round(diagnostics=[], found_block=lambda *a, **k: living,
                      publish=functools.partial(block.publish, request=pr))

    assert got == 7788 and len(world.posts) == 1, "today's summary comment"
    assert world.deleted == [] and world.labels[-1].endswith("#issuecomment-7788")
    assert "77" in capsys.readouterr().err


@pytest.mark.usefixtures("_database_gate")
def test_a_later_round_into_the_block_hands_the_changed_finding_to_the_line_and_takes_the_placeholder_off(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})
    world = _Handler(seeded, tmp_path, monkeypatch)
    judged = Judged((_earlier(101, verdict="changed"),), True)
    settled = []

    got = world.round(diagnostics=[], found_block=lambda *a, **k: living, judge=lambda conn, **k: judged,
                      publish=functools.partial(block.publish, request=pr),
                      addressed=lambda conn, **k: settled.append(k["judged"]) or {})

    assert got == 77 and world.posts == [] and world.deleted == [7788]
    assert pr.minimized == ["PRRC_101"]
    assert settled == [judged], "the ✅ line is appended from the answer the block was edited by"
    assert world.labels[-1].endswith("#pullrequestreview-77")


@pytest.mark.usefixtures("_database_gate")
def test_a_block_that_could_not_be_read_publishes_as_before_the_switch(seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    """Never "could not read" as "no block": that would post a second block beside the first."""
    world = _Handler(seeded, tmp_path, monkeypatch)
    batches = []
    monkeypatch.setattr("diffox.service.handler.post_inline_review",
                        lambda *a, **k: batches.append(k["comments"]) or (555, "PRR_555"))

    def _unreadable(*_a, **_k):
        raise GitHubError("GET failed (502)", status=502)

    got = world.round(diagnostics=[_PLACEABLE], found_block=_unreadable,
                      publish=lambda *a, **k: pytest.fail("published into a block nobody could read"))

    assert got == 7788 and len(world.posts) == 1
    assert [[c["line"] for c in b] for b in batches] == [[12]], (
        "and today's inline review: the summary left the placed finding to its line (fix round 2)")
    assert "502" in capsys.readouterr().err


@pytest.mark.usefixtures("_database_gate")
def test_a_refused_first_block_publishes_as_before_the_switch(seeded, tmp_path, monkeypatch):  # noqa: F811
    """Fix round 2: no finding leaves the page. A first block GitHub refused (all or nothing) is today's summary comment
    AND today's inline review, because the summary was rendered with the placed findings left to their lines."""
    pr = _PR()
    pr.refuse[("POST", _REVIEWS)] = GitHubError("POST failed (422)", status=422)
    world = _Handler(seeded, tmp_path, monkeypatch)
    batches = []
    monkeypatch.setattr("diffox.service.handler.post_inline_review",
                        lambda *a, **k: batches.append(k["comments"]) or (555, "PRR_555"))

    got = world.round(diagnostics=[_PLACEABLE], publish=functools.partial(block.publish, request=pr))

    assert got == 7788 and world.posts[0]["edit_id"] == 7788 and world.deleted == []
    assert [[c["line"] for c in b] for b in batches] == [[12]]
    assert world.labels[-1].endswith("#issuecomment-7788")


@pytest.mark.usefixtures("_database_gate")
def test_a_refused_later_move_leaves_every_new_finding_as_a_row_in_the_old_blocks_table(seeded, tmp_path,  # noqa: F811
                                                                                     monkeypatch):
    """Fix round 3: a refused move degrades to B4 on the old block — and the round's new findings were placed for a
    comment that never went up. The old block is rewritten with the summary as it reads when they are on no line: a
    row each in the table, linked to the file and not to a thread, and their text under it. No review, no delete."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})
    pr.refuse[("POST", _REVIEWS)] = GitHubError("POST failed (422)", status=422)
    monkeypatch.setattr(block, "read_threads", functools.partial(block.read_threads, request=pr))
    world = _Handler(seeded, tmp_path, monkeypatch)

    got = world.round(diagnostics=[_PLACEABLE], found_block=lambda *a, **k: living,
                      judge=lambda conn, **k: Judged((_earlier(101),), True),
                      publish=functools.partial(block.publish, request=pr))

    body = pr.reviews[77]["body"]
    table = body.split("|:--|:--|", 1)[1].split("\n\n", 1)[0]
    rows = [line for line in table.splitlines() if line.startswith("|")]
    assert len(rows) == 2, "the new finding and the carried one, each a row"
    (new,) = [line for line in rows if "Negative amount is clamped" in line]
    assert "/blob/" in new and "files#diff-" not in new and "discussion_r" not in new, (
        "linked to its file at the reviewed commit, not to a line no comment stands on, nor a thread")
    assert "charge(-5) writes 0" in body, "and its text is on the page, under the table"
    assert got == 77 and len(pr.reviews) == 1 and pr.of(77) == [101], "no review posted, nothing deleted"
    assert world.posts == [] and world.deleted == [7788]


@pytest.mark.usefixtures("_database_gate")
def test_a_refused_later_move_with_nothing_carried_lists_the_new_finding_with_its_text(seeded, tmp_path,  # noqa: F811
                                                                                     monkeypatch):
    """The same refusal with no earlier finding open: the summary draws a table only once something stands on a line
    or in an earlier thread (`summary._inline_note`), so the new finding is listed in the findings section, with its
    text — on the page, and not as a link to a line no comment stands on."""
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})
    pr.refuse[("POST", _REVIEWS)] = GitHubError("POST failed (422)", status=422)
    world = _Handler(seeded, tmp_path, monkeypatch)

    got = world.round(diagnostics=[_PLACEABLE], found_block=lambda *a, **k: living,
                      publish=functools.partial(block.publish, request=pr))

    body = pr.reviews[77]["body"]
    assert "Negative amount is clamped" in body and "charge(-5) writes 0" in body and "files#diff-" not in body
    assert got == 77 and len(pr.reviews) == 1 and pr.of(77) == [101]


@pytest.mark.usefixtures("_database_gate")
def test_a_comment_a_person_deleted_is_not_posted_again_on_the_way_before_the_switch_either(seeded, tmp_path,  # noqa: F811
                                                                                           monkeypatch):
    """The one thing today's batch leaves out inside the switch (ruling 4): with no block, the finding whose comment a
    maintainer deleted is not new, the round writes the placeholder (B1), and the batch does not post it again."""
    earlier = _round_row(seeded, "d" * 40)
    seeded.execute("INSERT INTO findings (fingerprint, review_id, file, line, published, comment_id) "
                   "VALUES ('9fbe35916507', %s, 'app/pay.py', 12, true, 999)", (earlier,))
    pr = _PR()
    world = _Handler(seeded, tmp_path, monkeypatch)

    got = world.round(diagnostics=[_PLACEABLE], publish=functools.partial(block.publish, request=pr))

    assert got == 7788 and pr.events == [], "no block, and the inline batch (patched to fail the test) not called"


@pytest.mark.usefixtures("_database_gate")
def test_a_round_with_no_identity_publishes_as_before_the_switch(seeded, tmp_path, monkeypatch):  # noqa: F811
    """A block is found again by its author; one posted under no identity would be found by nobody, and the next
    round would post another."""
    world = _Handler(seeded, tmp_path, monkeypatch)
    monkeypatch.setattr("diffox.service.handler.post_inline_review", lambda *a, **k: (555, "PRR_555"))

    # WHAT `living_block` ANSWERS WITH NO IDENTITY, which the duplicate guard asks first (`_block_for_the_guard`).
    got = world.round(diagnostics=[_PLACEABLE], bot=None, found_block=lambda *a, bot_id, **k: None,
                      publish=lambda *a, **k: pytest.fail("published into a block under no identity"))

    assert got == 7788 and len(world.posts) == 1


@pytest.mark.usefixtures("_database_gate")
def test_a_move_through_the_handler_keeps_the_record_and_tells_no_deleted_comment(seeded, tmp_path,  # noqa: F811
                                                                                monkeypatch):
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12), 102: _finding(2, 14)})
    world = _Handler(seeded, tmp_path, monkeypatch)
    judged = Judged((_earlier(101), _earlier(102, verdict="changed")), True)
    settled = []
    monkeypatch.setattr(block, "read_threads", functools.partial(block.read_threads, request=pr))

    got = world.round(diagnostics=[_PLACEABLE], found_block=lambda *a, **k: living, judge=lambda conn, **k: judged,
                      publish=functools.partial(block.publish, request=pr),
                      addressed=lambda conn, **k: settled.append(k["judged"]) or {})

    assert got != 77 and got in pr.reviews and pr.gone(77), "the block moved, and the old one went"
    comment_id, funnel = world.funnel()
    retired = funnel[records.RETIRED_COMMENTS]
    assert retired["102"]["reposted_as"] is None and retired["101"]["reposted_as"] in pr.of(got), (
        "the claim holds each deleted comment's reading, and the re-post the open one became")
    assert comment_id is None and funnel["block"] == got
    assert settled[0].findings == (), "a comment the move deleted is told nothing: it is not there to take the line"
    assert world.deleted == [7788] and world.labels[-1].endswith(f"#pullrequestreview-{got}")


@pytest.mark.usefixtures("_database_gate")
def test_outside_the_switch_the_block_is_never_reached(seeded, tmp_path, monkeypatch):  # noqa: F811
    world = _Handler(seeded, tmp_path, monkeypatch)
    batches = []
    monkeypatch.setattr("diffox.service.handler.post_inline_review", lambda *a, **k: batches.append(k) or (555, None))

    got = world.round(settings=_Settings(), diagnostics=[_PLACEABLE],
                      found_block=lambda *a, **k: pytest.fail("asked about a block outside the switch"))

    assert got == 7788 and len(world.posts) == 1 and len(batches) == 1, "today's summary and today's inline batch"


# --- the record of a move, through the handler's own writer ------------------------------------------------------

@pytest.mark.usefixtures("_database_gate")
def test_the_handlers_keep_writes_the_reading_and_the_re_post_in_the_claim(seeded):  # noqa: F811
    rid = seeded.execute("SELECT review_id FROM reviews WHERE head_sha = %s AND repo = 'acme/widgets'",
                         (H2,)).fetchone()[0]
    seeded.execute("INSERT INTO findings (fingerprint, review_id, file, line, published, comment_id) "
                   "VALUES ('aaaaaaaaaaaa', %s, 'app/pay.py', 12, true, 101)", (rid,))
    keep = handler._block_keep(seeded, _TARGET, review_id=rid, token="t", bot_id=BOT)

    assert keep.retire(101, 2, 1, 5001) is True
    assert keep.retire(101, 7, 7, 5003) is False, (
        "a re-post the record refuses (one finding, one comment) is a reading not kept: its comment stays")

    funnel = seeded.execute("SELECT funnel FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0]
    assert funnel[records.RETIRED_COMMENTS] == {"101": {"up": 2, "down": 1, "reposted_as": 5001}}, (
        "the refused write left nothing behind: the reading and the re-post are one savepoint")
    assert seeded.execute("SELECT comment_id FROM findings WHERE review_id = %s", (rid,)).fetchall() == [(5001,)]


# --- thumbs: a comment that is gone is asked nothing more ----------------------------------------------------------

def test_a_deleted_findings_comment_is_asked_nothing_more(monkeypatch):
    """Ruling 3: a 404 on a finding's comment is final. A crash between a move's DELETE and the worker's commit rolls
    the retired reading back, and without this the comment would be asked about every hour for ever."""
    gone, read = [], []
    monkeypatch.setattr(records, "findings_awaiting_reaction", lambda conn, limit=300: [(11, "o/a", 1), (12, "o/b", 2)])
    monkeypatch.setattr(records, "record_finding_gone",
                        lambda conn, seq, *, comment_id: gone.append((seq, comment_id)) or True)
    monkeypatch.setattr(records, "record_finding_reaction",
                        lambda conn, seq, *, comment_id, up, down: read.append((seq, up, down)) or True)

    def request(method, path, **kw):
        if "/comments/1/" in path:
            raise GitHubError("gone (404)", status=404)
        return 200, {"items": [{"content": "+1"}]}

    counts = thumbs.scan_findings(None, token_for=lambda repo: "t", request=request)

    assert gone == [(11, 1)] and read == [(12, 1, 0)], "the writer is handed the comment the 404 was for"
    assert counts["gone"] == 1 and counts["unreadable"] == 0


def test_a_refused_read_is_still_only_unreadable(monkeypatch):
    """POSITIVE CONTROL: only GitHub's 404 is final; a rate limit leaves the row awaiting its reading."""
    monkeypatch.setattr(records, "findings_awaiting_reaction", lambda conn, limit=300: [(11, "o/a", 1)])
    monkeypatch.setattr(records, "record_finding_gone", lambda *a, **k: pytest.fail("a 429 is not gone"))

    def request(method, path, **kw):
        raise GitHubError("too many", status=429)

    counts = thumbs.scan_findings(None, token_for=lambda repo: "t", request=request)

    assert counts["unreadable"] == 1 and counts["gone"] == 0


@pytest.mark.parametrize("scan, queue", [(thumbs.scan, "reviews_awaiting_reaction"),
                                         (thumbs.scan_second_reading, "reviews_awaiting_second_reading")])
def test_a_summary_comment_that_is_gone_is_asked_nothing_more(monkeypatch, scan, queue):
    """Fix round 1: a block round deletes the summary issue comment earlier rounds named (B1), and the summary's two
    passes read that id from every one of those rows — a 404 there is final too (`records.record_review_gone`)."""
    gone = []
    monkeypatch.setattr(records, queue, lambda conn, limit=300: [("r-gone", "o/a", 1), ("r-slow", "o/a", 2)])
    monkeypatch.setattr(records, "record_review_gone",
                        lambda conn, review_id, *, comment_id: gone.append(review_id) or True)

    def request(method, path, **kw):
        assert "/issues/comments/" in path, path
        raise _GONE if "/comments/1/" in path else GitHubError("too many", status=429)

    counts = scan(None, token_for=lambda repo: "t", request=request)

    assert gone == ["r-gone"] and counts["gone"] == 1 and counts["unreadable"] == 1


def _rid(conn):
    return conn.execute("SELECT review_id FROM reviews WHERE head_sha = %s AND repo = 'acme/widgets'",
                        (H2,)).fetchone()[0]


def _round_row(conn, head, *, pr=12, comment_id=None, reading=(None, None)):
    """Another round's row of the pull request (or of another one), as the front door files it."""
    rid = f"test-one-block-{pr}-{head}"
    conn.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, comment_id, reaction_up, "
                 "reaction_down) VALUES (%s, 7, 'acme/widgets', %s, %s, '{}'::jsonb, %s, %s, %s)",
                 (rid, pr, head, comment_id, *reading))
    return rid


@pytest.mark.usefixtures("_database_gate")
def test_a_summary_comment_a_block_round_deleted_is_asked_nothing_more_by_any_row(seeded):  # noqa: F811
    """Fix round 1: rounds with no findings inside the switch all wrote into one summary issue comment and each row
    names it. Once a block round deletes it, every one of those rows is asked for the last time — keeping what it
    read — and another pull request's row naming the same number is not touched."""
    first = _rid(seeded)
    seeded.execute("UPDATE reviews SET comment_id = 5151 WHERE review_id = %s", (first,))
    second = _round_row(seeded, "d" * 40, comment_id=5151, reading=(1, 0))
    other = _round_row(seeded, "e" * 40, pr=13, comment_id=5151)
    waiting = {r[0] for r in records.reviews_awaiting_reaction(seeded, limit=10_000)}
    assert {first, other} <= waiting, "POSITIVE CONTROL: both unread rows are in the queue"

    assert records.record_summary_comment_gone(seeded, installation_id=7, repo="acme/widgets", pr=12,
                                               comment_id=5151) == 2

    waiting = {r[0] for r in records.reviews_awaiting_reaction(seeded, limit=10_000)}
    assert first not in waiting and other in waiting
    assert records.record_reaction(seeded, first, comment_id=5151, up=3, down=0) is False, "the writer refuses what the queue left out"
    rows = {r[0]: r[1:] for r in seeded.execute(
        "SELECT review_id, reaction_up, reaction_down, reaction_reread_at IS NOT NULL FROM reviews "
        "WHERE review_id IN (%s, %s, %s)", (first, second, other)).fetchall()}
    assert rows == {first: (None, None, True), second: (1, 0, True), other: (None, None, False)}
    assert records.record_review_gone(seeded, other, comment_id=5151) is True, "thumbs' writer: the row's own comment answered 404"
    assert records.record_review_gone(seeded, other, comment_id=5151) is False, "asked for the last time once"


@pytest.mark.usefixtures("_database_gate")
def test_a_block_round_settles_the_summary_comment_it_deleted_and_not_one_it_folded(seeded, monkeypatch):  # noqa: F811
    """The handler's half: `_off_the_page` deletes the placeholder and the standing summary, and settles the rows
    naming the summary. A delete GitHub refuses is folded under the block (B2) — the comment stands, and is read on.
    The fold is also the seam the pull requests from before the switch take (B8, `_fold_under_block`)."""
    first = _rid(seeded)
    seeded.execute("UPDATE reviews SET comment_id = 5151 WHERE review_id = %s", (first,))
    deleted, folded = [], []
    monkeypatch.setattr("diffox.service.handler.delete_comment",
                        lambda target, cid, *, token: deleted.append(cid))
    handler._off_the_page(seeded, _TARGET, placeholder=7788, summary=5151, block_id=9001, token="t", lang="tr")

    assert deleted == [7788, 5151]
    assert first not in {r[0] for r in records.reviews_awaiting_reaction(seeded, limit=10_000)}

    seeded.execute("UPDATE reviews SET reaction_reread_at = NULL WHERE review_id = %s", (first,))

    def refused(target, cid, *, token):
        raise GitHubError("DELETE failed (403)", status=403)

    monkeypatch.setattr("diffox.service.handler.delete_comment", refused)
    monkeypatch.setattr("diffox.service.handler.edit_comment",
                        lambda target, cid, body, *, token: folded.append((cid, body)))
    handler._off_the_page(seeded, _TARGET, placeholder=None, summary=5151, block_id=9001, token="t", lang="tr")

    assert [cid for cid, _body in folded] == [5151] and "#pullrequestreview-9001" in folded[0][1]
    assert summary.SUPERSEDED_MARKER in folded[0][1] and summary.head_sha_of(folded[0][1]) is None
    assert first in {r[0] for r in records.reviews_awaiting_reaction(seeded, limit=10_000)}, (
        "a folded comment stands, and its reactions are still asked about")


@pytest.mark.usefixtures("_database_gate")
def test_shown_is_what_a_comment_showed_and_no_move_took(seeded):  # noqa: F811
    rid = _rid(seeded)
    earlier = _round_row(seeded, "d" * 40)
    for fingerprint, comment_id in (("aaaaaaaaaaaa", 901), ("bbbbbbbbbbbb", 902), ("cccccccccccc", None)):
        seeded.execute("INSERT INTO findings (fingerprint, review_id, file, line, published, comment_id) "
                       "VALUES (%s, %s, 'app/pay.py', 12, true, %s)", (fingerprint, earlier, comment_id))
    seeded.execute("INSERT INTO findings (fingerprint, review_id, file, line, published, comment_id) "
                   "VALUES ('dddddddddddd', %s, 'app/pay.py', 12, true, 903)", (rid,))
    records.retire_comment(seeded, comment_id=902, up=None, down=None, review_id=rid)

    assert records.comments_shown_on(seeded, installation_id=7, repo="acme/widgets", pr=12, review_id=rid) == {
        "aaaaaaaaaaaa"}, "902 a move retired, ccc never had a comment, ddd is this round's own"


@pytest.mark.usefixtures("_database_gate")
def test_a_finding_whose_comment_a_maintainer_deleted_does_not_move_the_block(seeded, tmp_path,  # noqa: F811
                                                                             monkeypatch):
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})
    earlier = _round_row(seeded, "d" * 40)
    seeded.execute("INSERT INTO findings (fingerprint, review_id, file, line, published, comment_id) "
                   "VALUES ('9fbe35916507', %s, 'app/pay.py', 12, true, 999)", (earlier,))
    world = _Handler(seeded, tmp_path, monkeypatch)

    got = world.round(diagnostics=[_PLACEABLE], found_block=lambda *a, **k: living,
                      publish=functools.partial(block.publish, request=pr))

    assert got == 77 and pr.writes() == [("PUT", f"{_REVIEWS}/77")], "edited in place: nothing posted again"


@pytest.mark.usefixtures("_database_gate")
def test_a_new_finding_only_in_the_table_moves_the_block_through_the_handler(seeded, tmp_path,  # noqa: F811
                                                                           monkeypatch):
    pr = _PR()
    living = pr.block(77, {101: _finding(1, 12)})
    monkeypatch.setattr(block, "read_threads", functools.partial(block.read_threads, request=pr))
    world = _Handler(seeded, tmp_path, monkeypatch)
    unplaceable = {"message": "a finding on no line of this diff", "severity": "WARNING", "code": {"value": "diffox"},
                   "location": {"path": "src/app.py", "range": {"start": {"line": 42}}}}

    got = world.round(diagnostics=[unplaceable], found_block=lambda *a, **k: living,
                      judge=lambda conn, **k: Judged((_earlier(101),), True),
                      publish=functools.partial(block.publish, request=pr))

    assert got != 77 and pr.gone(77), "the block moved to the bottom, which is what notifies"
    assert [pr.comments[c]["body"] for c in pr.of(got)] == [_finding(1, 12)["body"]]


@pytest.mark.usefixtures("_database_gate")
def test_a_gone_comment_keeps_its_last_reading_and_leaves_both_queues(seeded):  # noqa: F811
    rid = seeded.execute("SELECT review_id FROM reviews WHERE head_sha = %s AND repo = 'acme/widgets'",
                         (H2,)).fetchone()[0]
    fresh, read = (seeded.execute(
        "INSERT INTO findings (fingerprint, review_id, file, line, published, comment_id, reaction_up, reaction_down) "
        "VALUES (%s, %s, 'app/pay.py', 12, true, %s, %s, %s) RETURNING seq", (f, rid, c, u, d)).fetchone()[0]
        for f, c, u, d in (("aaaaaaaaaaaa", 901, None, None), ("bbbbbbbbbbbb", 902, 1, 3)))
    seeded.execute("UPDATE reviews SET closed_at = now() WHERE review_id = %s", (rid,))
    assert {r[0] for r in records.findings_awaiting_reaction(seeded)} >= {fresh}, "POSITIVE CONTROL"
    assert {r[0] for r in records.findings_awaiting_second_reading(seeded)} >= {read}, "POSITIVE CONTROL"

    assert records.record_finding_gone(seeded, fresh, comment_id=901) is True
    assert records.record_finding_gone(seeded, read, comment_id=902) is True
    assert records.record_finding_gone(seeded, read, comment_id=902) is False, "asked for the last time once"

    assert fresh not in {r[0] for r in records.findings_awaiting_reaction(seeded)}
    assert read not in {r[0] for r in records.findings_awaiting_second_reading(seeded)}
    rows = seeded.execute("SELECT seq, reaction_up, reaction_down FROM findings WHERE seq IN (%s, %s) ORDER BY seq",
                          (fresh, read)).fetchall()
    assert rows == [(fresh, None, None), (read, 1, 3)], "nothing written as a count nobody took; the last kept"
