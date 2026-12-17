# tests/service/test_the_block_says_what_is_happening.py
"""The pull request's summary says what is happening to it (one-review-block, spec B3, B6, B7).

A later round puts "being reviewed" over the summary instead of posting a placeholder (B3); a push past the ceiling puts
"paused" there instead of posting the notice (B6); and every ending of the round takes "being reviewed" down —
published, failed, given up, overtaken, stopped by the balance (B7). "The summary" is the review block, or, until the
pull request has one, the summary issue comment earlier rounds with no findings wrote into (B1, ruling 1). With
neither, the round says it as before the switch.

THE PAGE IS `test_one_block_on_the_page._PR` — GitHub's rules as measured on 2026-10-20 — with the summary issue
comments added. The handler is the real one: it finds the block through the real `comment.living_block` and writes
through the real `block.put_banner` and `block.end_banner`, all over that page, so every assertion reads the page a
round leaves and not a record of what the code meant to do.
"""
from __future__ import annotations

import dataclasses
import functools
import http.client
import json
import re
import subprocess

import pytest

from diffox.comment import i18n, summary
from diffox.comment.i18n import for_tenant
from diffox.service import block, records
from diffox.service.addressed import Judged
from diffox.service import comment as C
from diffox.service.github import GitHubError
from diffox.service.handler import HeadMovedDuringReview, review
from diffox.service.identity import ReviewTarget
from diffox.service.settings import Settings
from diffox.service.worker import WorkerError
from tests.service.test_handler import (  # noqa: F401 - fixtures by name
    _PAYLOAD, _PLACEABLE, _USAGE, _Delivery, _Settings, _body, _completed, _quiet_addressed, _quiet_judge, _quiet_react,
    _quiet_react_comment, _quiet_supersede, _quiet_unreact, _runner, hold_a_key, own_key, seeded,
)
from tests.service.test_one_block_on_the_page import BOT, H1, H2, _PR, _R, _REVIEWS, _earlier, _finding, _md

#: A head of the second push, and one a summary can be stamped with (`summary.SHA_MARKER_RE` wants 7 to 40 hex).
H3 = "3" * 40
#: The language the handler speaks to an installation that chose none (`Settings.default_lang`) — this one has no row.
LANG = for_tenant(Settings.__dataclass_fields__["default_lang"].default)
#: The summary issue comment earlier rounds wrote into, and the commit its published row is of.
SUMMARY_ID = 4242
EARLIER = "e" * 40


def _on():
    """Inside the switch. Built per test: `_Settings` reads the scratch database's URL, set once the fixtures run."""
    return _Settings(one_block_repos=("acme/widgets",))


class _Page(_PR):
    """`_PR`, and the pull request's summary ISSUE comments beside its reviews."""

    def __init__(self):
        super().__init__()
        self.issue_comments: dict = {}

    def summary_comment(self, comment_id: int, body: str) -> None:
        self.issue_comments[comment_id] = {"id": comment_id, "user": {"id": BOT}, "body": body}

    def __call__(self, method, path, *, token=None, body=None):
        base = path.partition("?")[0]
        found = re.fullmatch(rf"{_R}/issues/comments/(\d+)", base)
        if not found:
            return super().__call__(method, path, token=token, body=body)
        self.events.append((method, base, body))
        if (method, base) in self.refuse:
            raise self.refuse[(method, base)]
        comment_id = int(found[1])
        if comment_id not in self.issue_comments:
            raise GitHubError(f"{method} {base} failed (404)", status=404)
        if method == "PATCH":
            self.issue_comments[comment_id]["body"] = body["body"]
        return 200, dict(self.issue_comments[comment_id])

    def written(self, review_id: int) -> list:
        """Every body written over review `review_id`, in order."""
        return [b["body"] for m, p, b in self.events if m == "PUT" and p == f"{_REVIEWS}/{review_id}"]

    def written_comment(self, comment_id: int) -> list:
        return [b["body"] for m, p, b in self.events if m == "PATCH" and p == f"{_R}/issues/comments/{comment_id}"]


class _Round:
    """One handout of the real `review` over `_Page`, inside the switch unless told otherwise."""

    def __init__(self, conn, work, monkeypatch, page: _Page):
        self.conn, self.work, self.page = conn, work, page
        self.placeholders: list = []
        self.notices: list = []
        self.statuses: list = []
        self.posts: list = []
        #: The reactions left on the pull request itself — the 👀 goes up beside a banner as beside a placeholder.
        self.reacted: list = []
        #: What `pulls.moved` answers after the engine: `None`, or the head that overtook the round.
        self.moved_to = None
        monkeypatch.setattr("diffox.service.handler.resolved",
                            lambda t, **_: dataclasses.replace(t, head_sha=t.head_sha or H2, base_ref="main"))
        monkeypatch.setattr("diffox.service.handler.moved", lambda t, **_: self.moved_to)
        monkeypatch.setattr("diffox.service.handler.post_pending",
                            lambda *a, **k: self.placeholders.append(k) or 7788)
        monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})
        monkeypatch.setattr("diffox.service.handler.delete_comment", lambda target, cid, *, token: None)
        monkeypatch.setattr("diffox.service.handler.edit_comment", lambda target, cid, body, *, token: None)
        monkeypatch.setattr("diffox.service.handler.post_inline_review", lambda *a, **k: (555, "PRR_555"))
        for name in ("put_banner", "end_banner", "read_threads"):
            monkeypatch.setattr(block, name, functools.partial(getattr(block, name), request=page))

    def __call__(self, *, delivery=None, settings=None, run=None, living=None, post=None, mention=None,
                 publish=None, existing=None, judge=None, diagnostics=(), react=None, keyed=True):
        # THE ACCOUNT STORES ITS OWN KEY AND THE ROUND RUNS ON IT (step 6 of the own-key program), unless a test is about
        # one that stores none (`keyed=False`).
        if keyed:
            hold_a_key(self.conn, 7)
        def _notice(target, *, token, kind, body):
            self.notices.append(kind)
            return 1

        def _post(*_a, **k):
            self.posts.append(k)
            return k.get("edit_id") or 9999

        return review(self.conn, delivery or _Delivery(), settings=settings or _on(), google_api_key="k",
                      own_key_for=own_key, token_for=lambda i: "t", workspace=str(self.work),
                      run=run or _runner(self.work, usage=_USAGE, diagnostics=list(diagnostics), payload=_PAYLOAD),
                      post=post or _post, status=lambda *a, **k: self.statuses.append(k.get("description")),
                      existing=existing or (lambda *a, **k: None), bot_id_for=lambda i: BOT,
                      mention_for=lambda: mention,
                      react=react or (lambda target, content, *, token: self.reacted.append(content)),
                      unreact=_quiet_unreact, react_comment=_quiet_react_comment,
                      notice=_notice, addressed=_quiet_addressed, supersede=_quiet_supersede,
                      living=living or (lambda *a, **k: None), judge=judge or _quiet_judge,
                      found_block=functools.partial(C.living_block, request=self.page),
                      publish_block=publish or functools.partial(block.publish, request=self.page))


def _summary_comment_on_the_page(page: _Page, conn) -> None:
    """A pull request with no block yet: an earlier round with no findings wrote its summary into an issue comment, and
    its published row names it (`records.living_comment`)."""
    page.summary_comment(SUMMARY_ID, _md(H1))
    _completed(conn, head=EARLIER, published=True)


def _living(page: _Page):
    return functools.partial(C.living_summary, request=page)


def _ceiling_reached(conn, *, published_one=False) -> None:
    """`records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS` heads reviewed — the pull request's ceiling, so the next push pauses."""
    count = records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS - (1 if published_one else 0)
    for n in range(count):
        _completed(conn, head=f"{n:040x}")


# --- the banner's shape: on, off, and never two -----------------------------------------------------------------

def _every_banner(lang: str) -> dict:
    return {"reviewing": summary.banner_reviewing(H2, H1, lang),
            "paused": summary.banner_paused(5, H1, "@diffoxai", lang),
            "failed": summary.banner_failed(H1, "failed", lang),
            "gave_up": summary.banner_failed(H1, "gave_up", lang)}


@pytest.mark.parametrize("lang", sorted(i18n.TABLES))
def test_every_banner_in_every_language_comes_off_to_the_summary_it_was_put_over(lang):
    md = _md(H1)
    for kind, banner in _every_banner(lang).items():
        body = block.block_body(md, banner=banner)
        assert summary.banner_of(body) == banner, (lang, kind)
        assert summary.strip_banner(body) == md, (lang, kind)
        assert summary.is_reviewing(summary.banner_of(body)) is (kind == "reviewing"), (lang, kind)


def test_a_summary_with_a_rule_of_its_own_is_not_read_as_a_banner():
    md = _md(H1) + "\n\nsome prose\n\n---\n\nmore under a rule of the summary's own"
    assert summary.banner_of(md) is None and summary.strip_banner(md) == md
    assert summary.strip_banner(block.block_body(md, banner="⚠️ x")) == md
    # A SUMMARY'S FIRST LINE IS ITS MARKER, and a rule straight under it does not make that line a banner.
    odd = summary.MARKER + "\n\n---\n\n" + summary.sha_marker(H1)
    assert summary.banner_of(odd) is None and summary.strip_banner(odd) == odd


def test_two_banners_come_off_together_and_the_outer_one_is_the_one_read():
    md = _md(H1)
    stacked = block.block_body(block.block_body(md, banner="⏸️ older"), banner="🔍 newer")
    assert summary.strip_banner(stacked) == md and summary.banner_of(stacked) == "🔍 newer"


def test_a_body_that_is_not_a_summary_under_a_rule_is_left_whole():
    for body in ("hello\n\n---\n\nworld", "", "🔍 x\n\n---\n\n", "line one\nline two\n\n---\n\n" + _md(H1)):
        assert summary.strip_banner(body) == body and summary.banner_of(body) is None, body


def test_a_body_github_hands_back_with_crlf_still_gives_up_its_banner():
    md = _md(H1)
    assert summary.strip_banner("🔍 x\r\n\r\n---\r\n\r\n" + md) == md


def test_a_second_banner_replaces_the_first_and_never_stands_under_it():
    page = _Page()
    page.block(77, {101: _finding(1, 12)})
    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha=H3, base_ref="main")
    where = block.Where(77, review=True)

    assert block.put_banner(target, where, lambda sha: summary.banner_reviewing(H2, sha, LANG), token="t",
                            request=page)
    assert block.put_banner(target, where, lambda sha: summary.banner_reviewing(H3, sha, LANG), token="t",
                            request=page)

    body = page.reviews[77]["body"]
    assert summary.banner_of(body) == summary.banner_reviewing(H3, H1, LANG)
    assert summary.strip_banner(body) == _md(H1) and body.count(summary.REVIEWING_MARK) == 1


def test_ending_a_banner_leaves_a_pause_banner_and_a_bare_summary_unwritten():
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=block.block_body(_md(H1), banner=_every_banner(LANG)["paused"]))
    page.block(78, {102: _finding(2, 14)})
    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha=H2, base_ref="main")

    for review_id in (77, 78):
        assert block.end_banner(target, block.Where(review_id, review=True), ending="failed", lang=LANG, token="t",
                                request=page) is False

    assert page.written(77) == [] and page.written(78) == [], "a body with no reviewing banner is not written"


def test_a_reviewing_banner_over_a_summary_with_no_stamp_comes_down_with_no_ending_of_its_own():
    """`banner_failed` names the commit the findings are still for; a summary that names none still loses the banner
    that says a round is running."""
    page = _Page()
    bare = summary.MARKER + "\n### 2 findings"
    page.block(77, {101: _finding(1, 12)}, body=block.block_body(bare, banner=_every_banner(LANG)["reviewing"]))
    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha=H2, base_ref="main")

    assert block.end_banner(target, block.Where(77, review=True), ending="failed", lang=LANG, token="t", request=page)
    assert page.reviews[77]["body"] == bare


def test_a_banner_github_refuses_is_false_and_said(capsys):
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=block.block_body(_md(H1), banner=_every_banner(LANG)["reviewing"]))
    page.refuse[("PUT", f"{_REVIEWS}/77")] = GitHubError("PUT failed (403)", status=403)
    target = ReviewTarget(installation_id=7, repo="acme/widgets", pr=12, head_sha=H2, base_ref="main")
    where = block.Where(77, review=True)

    assert block.put_banner(target, where, lambda sha: "⏸️ x", token="t", request=page) is False
    assert block.end_banner(target, where, ending=None, lang=LANG, token="t", request=page) is False
    err = capsys.readouterr().err
    assert "did not take its banner" in err and "still says a review is running" in err


# --- B3: a later round starts -----------------------------------------------------------------------------------

@pytest.mark.usefixtures("_database_gate")
def test_a_later_round_puts_the_reviewing_banner_on_the_block_and_posts_no_placeholder(seeded, tmp_path,  # noqa: F811
                                                                                      monkeypatch):
    page = _Page()
    page.block(77, {101: _finding(1, 12)})
    world = _Round(seeded, tmp_path, monkeypatch, page)

    got = world()

    assert world.placeholders == [], "no placeholder: the block says it (B3)"
    assert world.reacted[:1] == ["eyes"], "the 👀 goes up beside the banner as it did beside the placeholder"
    first = page.written(77)[0]
    assert summary.banner_of(first) == summary.banner_reviewing(H2, H1, LANG)
    assert summary.strip_banner(first) == _md(H1), "over the summary as it stood, byte for byte"
    assert got == 77 and summary.banner_of(page.reviews[77]["body"]) is None, (
        "and the round's own edit of the block (B4) is what took it down")
    on_77 = [e[0] for e in page.events if e[1] == f"{_REVIEWS}/77"]
    assert on_77 == ["GET", "PUT", "PUT"], f"read once for the banner, and nothing asked after the round's edit: {on_77}"


@pytest.mark.usefixtures("_database_gate")
@pytest.mark.parametrize("malformed", [json.JSONDecodeError("Expecting value", "", 0), http.client.IncompleteRead(b"")],
                         ids=["json", "incomplete-read"])
def test_a_malformed_answer_to_the_eyes_beside_the_banner_does_not_fail_the_round(seeded, tmp_path, monkeypatch,  # noqa: F811
                                                                                 capsys, malformed):
    """The final review's M1. `comment.react` absorbs GitHub's refusals and the socket's, and not a malformed answer
    (`github.ABSORBED_EXCEPTIONS`); the 👀 beside a placeholder sits under that branch's catch-all, and the one beside
    the banner did not — so a garbled reply to a reaction failed the round before the engine ran."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)})
    world = _Round(seeded, tmp_path, monkeypatch, page)

    def react(target, content, *, token):
        if content == "eyes":
            raise malformed
        world.reacted.append(content)

    got = world(react=react)

    assert summary.banner_of(page.written(77)[0]) == summary.banner_reviewing(H2, H1, LANG), (
        "POSITIVE CONTROL: the banner went up, and the 👀 beside it was asked for")
    assert got == 77 and summary.banner_of(page.reviews[77]["body"]) is None, "the round ran and edited the block (B4)"
    assert "no 👀 beside the banner" in capsys.readouterr().err


@pytest.mark.usefixtures("_database_gate")
def test_a_later_round_with_no_block_puts_the_banner_on_the_summary_comment_and_posts_no_placeholder(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """Ruling 1, spec B1: until a block exists, B3 applies to the summary issue comment as it does to a block."""
    page = _Page()
    _summary_comment_on_the_page(page, seeded)
    world = _Round(seeded, tmp_path, monkeypatch, page)

    got = world(living=_living(page), post=functools.partial(C.post_review, request=page))

    assert world.placeholders == []
    first = page.written_comment(SUMMARY_ID)[0]
    assert summary.banner_of(first) == summary.banner_reviewing(H2, H1, LANG)
    assert summary.strip_banner(first) == _md(H1)
    final = page.issue_comments[SUMMARY_ID]["body"]
    assert got == SUMMARY_ID and summary.banner_of(final) is None and summary.MARKER in final, (
        "the round wrote its summary into that comment (B1), banner and all")
    on_it = [e[0] for e in page.events if e[1] == f"{_R}/issues/comments/{SUMMARY_ID}"]
    assert on_it[-1] == "PATCH", f"nothing is asked of the comment after the round's own write: {on_it}"
    assert page.written(77) == [] and not page.reviews, "and no block was touched or posted"


@pytest.mark.usefixtures("_database_gate")
def test_a_pull_request_with_neither_a_block_nor_a_summary_posts_the_placeholder_as_today(seeded, tmp_path,  # noqa: F811
                                                                                         monkeypatch):
    page = _Page()
    world = _Round(seeded, tmp_path, monkeypatch, page)

    got = world()

    assert len(world.placeholders) == 1 and got == 7788, "a first round: the placeholder becomes the result (B2)"
    assert [e for e in page.events if e[0] in ("PUT", "PATCH")] == [], "no banner anywhere"


@pytest.mark.usefixtures("_database_gate")
def test_a_banner_github_refuses_posts_the_placeholder_as_today(seeded, tmp_path, monkeypatch):  # noqa: F811
    page = _Page()
    page.block(77, {101: _finding(1, 12)})
    page.refuse[("PUT", f"{_REVIEWS}/77")] = GitHubError("PUT failed (403)", status=403)
    world = _Round(seeded, tmp_path, monkeypatch, page)

    got = world()

    assert len(world.placeholders) == 1 and got == 7788
    assert page.reviews[77]["body"] == _md(H1)


@pytest.mark.usefixtures("_database_gate")
def test_a_block_nobody_could_read_posts_the_placeholder_and_no_banner_goes_on_the_summary_comment(
        seeded, tmp_path, monkeypatch, capsys):  # noqa: F811
    """"Could not read" is not "no block": read as one, the banner would go on a summary comment beside a block the
    round cannot see."""
    page = _Page()
    _summary_comment_on_the_page(page, seeded)
    page.refuse[("GET", _REVIEWS)] = GitHubError("GET failed (502)", status=502)
    world = _Round(seeded, tmp_path, monkeypatch, page)

    world(living=_living(page))

    assert len(world.placeholders) == 1
    assert page.written_comment(SUMMARY_ID) == []
    assert "could not be read for its banner" in capsys.readouterr().err


@pytest.mark.usefixtures("_database_gate")
def test_a_block_with_no_commit_stamp_posts_the_placeholder(seeded, tmp_path, monkeypatch):  # noqa: F811
    """Every banner names the commit the findings under it are for; a block whose body lost its stamp names none."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=summary.MARKER + "\n### 2 findings")
    world = _Round(seeded, tmp_path, monkeypatch, page)

    world()

    assert len(world.placeholders) == 1
    assert all(summary.banner_of(body) is None for body in page.written(77))


@pytest.mark.usefixtures("_database_gate")
def test_a_round_of_the_commit_the_block_is_for_reads_nothing_and_posts_the_placeholder(seeded, tmp_path,  # noqa: F811
                                                                                       monkeypatch):
    """"The findings below are for the previous commit" would name this one. Declined on the listing's word, before
    the block's body is read; the duplicate guard then ends the round as it always did."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=_md(H3))
    world = _Round(seeded, tmp_path, monkeypatch, page)

    got = world(delivery=_Delivery(body=_body(sha=H3), delivery_id="d3"))

    assert len(world.placeholders) == 1 and got == 77, "the guard's block hit"
    assert ("GET", f"{_REVIEWS}/77", None) not in page.events and page.written(77) == []


@pytest.mark.usefixtures("_database_gate")
def test_outside_the_switch_the_summary_is_never_read_or_written(seeded, tmp_path, monkeypatch):  # noqa: F811
    page = _Page()
    page.block(77, {101: _finding(1, 12)})
    world = _Round(seeded, tmp_path, monkeypatch, page)

    got = world(settings=_Settings())

    assert page.events == [], "nothing asked of the page outside the switch"
    assert len(world.placeholders) == 1 and got == 7788


# --- B6: paused ---------------------------------------------------------------------------------------------------

@pytest.mark.usefixtures("_database_gate")
def test_a_paused_push_puts_the_pause_banner_and_posts_no_notice(seeded, tmp_path, monkeypatch):  # noqa: F811
    _ceiling_reached(seeded)
    page = _Page()
    page.block(77, {101: _finding(1, 12)})
    world = _Round(seeded, tmp_path, monkeypatch, page)

    assert world(mention="@diffoxai") is None

    body = page.reviews[77]["body"]
    assert summary.banner_of(body) == summary.banner_paused(records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS, H1,
                                                            "@diffoxai", LANG)
    assert summary.strip_banner(body) == _md(H1)
    assert world.notices == [], "the separate paused notice is not posted (B6)"
    assert world.statuses[-1] == i18n.t("d.paused", LANG, n=records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS,
                                        mention="@diffoxai"), "the status row is as today"
    assert world.placeholders == []


@pytest.mark.usefixtures("_database_gate")
def test_a_pause_with_no_block_posts_the_notice_as_today(seeded, tmp_path, monkeypatch):  # noqa: F811
    _ceiling_reached(seeded)
    page = _Page()
    world = _Round(seeded, tmp_path, monkeypatch, page)

    world()

    assert world.notices == ["paused"]
    assert [e for e in page.events if e[0] in ("PUT", "PATCH")] == []


@pytest.mark.usefixtures("_database_gate")
def test_a_pause_with_only_a_summary_comment_puts_the_pause_banner_there(seeded, tmp_path, monkeypatch):  # noqa: F811
    """Ruling 1: B6 applies to the summary issue comment until a block exists."""
    _ceiling_reached(seeded, published_one=True)
    page = _Page()
    _summary_comment_on_the_page(page, seeded)
    world = _Round(seeded, tmp_path, monkeypatch, page)

    world(living=_living(page))

    body = page.issue_comments[SUMMARY_ID]["body"]
    assert summary.banner_of(body) == summary.banner_paused(records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS, H1, None,
                                                            LANG)
    assert world.notices == []


@pytest.mark.usefixtures("_database_gate")
def test_a_ceiling_of_zero_keeps_its_notice_and_takes_a_stale_reviewing_banner_down(seeded, tmp_path,  # noqa: F811
                                                                                   monkeypatch):
    """Automatic review switched off is not a pause: the pause banner would name a count nobody took
    (`notice_body`'s `auto_off`). It says so in the thread as today — and a "being reviewed" left standing comes down,
    as it does beside every ending that says something there."""
    seeded.execute("INSERT INTO installations (installation_id, account_login, status, pr_review_cap) "
                   "VALUES (7, 'acme', 'allowed', 0)")
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=block.block_body(_md(H1), banner=_every_banner(LANG)["reviewing"]))
    world = _Round(seeded, tmp_path, monkeypatch, page)

    world()

    assert world.notices == ["auto_off"]
    assert page.reviews[77]["body"] == _md(H1)


@pytest.mark.usefixtures("_database_gate")
def test_a_mention_while_paused_replaces_the_pause_banner_with_the_reviewing_one(seeded, tmp_path,  # noqa: F811
                                                                                monkeypatch):
    _ceiling_reached(seeded)
    page = _Page()
    paused = summary.banner_paused(records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS, H1, None, LANG)
    page.block(77, {101: _finding(1, 12)}, body=block.block_body(_md(H1), banner=paused))
    world = _Round(seeded, tmp_path, monkeypatch, page)

    got = world(delivery=_Delivery("issue_comment"))

    first = page.written(77)[0]
    assert summary.banner_of(first) == summary.banner_reviewing(H2, H1, LANG)
    assert paused not in first and summary.strip_banner(first) == _md(H1), "replaced, not stacked (ruling 2)"
    assert got == 77 and summary.banner_of(page.reviews[77]["body"]) is None, "and the round ends as B4"
    assert world.notices == [] and world.placeholders == []


# --- B7: every ending ---------------------------------------------------------------------------------------------

def _times_out(base):
    def run(argv, *, cwd, env, stdin=None, timeout=None):
        if argv[0] != "git" and argv[1] == "review":
            raise subprocess.TimeoutExpired(argv, timeout or 900)
        return base(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
    return run


@pytest.mark.parametrize("ending", ["published", "failed", "gave_up", "moved", "key"])
@pytest.mark.usefixtures("_database_gate")
def test_every_ending_takes_the_reviewing_banner_down(seeded, tmp_path, monkeypatch, ending):  # noqa: F811
    """Published: the round's own edit of the block. Failed and gave up: replaced by today's ending sentence, saying the
    findings below are still for the commit they were written for. Overtaken: down, with no ending of its own — the
    newer commit's round puts up its own. Stopped for the account's key: down, and the key's notice.

    THE KEY STOPS A ROUND BEFORE ITS BANNER GOES UP — the gate stands in front of the placeholder's place — so the
    reviewing banner it meets is one an attempt left on the page when its worker died: the claim's transaction rolled
    back with it, and only the page still says where the banner is."""
    reviewing = summary.banner_reviewing(H2, H1, LANG)
    page = _Page()
    page.block(77, {101: _finding(1, 12)},
               body=block.block_body(_md(H1), banner=reviewing) if ending == "key" else None)
    world = _Round(seeded, tmp_path, monkeypatch, page)
    base = _runner(tmp_path, usage=_USAGE, diagnostics=[], payload=_PAYLOAD,
                   review_exit=1 if ending == "failed" else 0)
    raises = {"failed": WorkerError, "moved": HeadMovedDuringReview}.get(ending)
    if ending == "moved":
        world.moved_to = "f" * 40
    if raises is None:
        world(run=_times_out(base) if ending == "gave_up" else base, keyed=ending != "key")
    else:
        with pytest.raises(raises):
            world(run=base)

    final = page.reviews[77]["body"]
    assert not summary.is_reviewing(summary.banner_of(final)), final
    if ending != "key":
        assert summary.banner_of(page.written(77)[0]) == reviewing, "POSITIVE CONTROL: the round's banner was up"
    if ending == "published":
        assert summary.banner_of(final) is None and summary.MARKER in final and final != _md(H1)
    else:
        expected = {"failed": summary.banner_failed(H1, "failed", LANG),
                    "gave_up": summary.banner_failed(H1, "gave_up", LANG)}.get(ending)
        assert summary.banner_of(final) == expected and summary.strip_banner(final) == _md(H1)
    assert world.notices == (["no_key"] if ending == "key" else [])
    assert world.placeholders == []


@pytest.mark.usefixtures("_database_gate")
def test_a_round_whose_summary_went_somewhere_else_takes_the_banner_down(seeded, tmp_path, monkeypatch):  # noqa: F811
    """GitHub refused the block (`fell_back`): the round's summary is today's issue comment, and the block it said
    "being reviewed" over is not left saying it."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)})
    world = _Round(seeded, tmp_path, monkeypatch, page)

    got = world(publish=lambda *a, **k: block.BlockResult(None, False, False, "refused"))

    assert got == 9999 and len(world.posts) == 1, "today's summary comment"
    assert summary.banner_of(page.written(77)[0]) is not None, "POSITIVE CONTROL: the banner went up"
    assert page.reviews[77]["body"] == _md(H1)


@pytest.mark.usefixtures("_database_gate")
def test_a_reviewing_banner_left_by_an_attempt_that_died_is_replaced_by_the_retrys_give_up(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """The retry guard ends a delivery whose earlier attempt paid (`_give_up_paid`) before any banner of its own goes
    up; the banner that attempt left says "being reviewed" for a round that is over."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=block.block_body(_md(H1), banner=_every_banner(LANG)["reviewing"]))
    world = _Round(seeded, tmp_path, monkeypatch, page)
    monkeypatch.setattr(records, "already_paid_for", lambda conn, review_id: True)
    monkeypatch.setattr(records, "delivery_already_paid", lambda conn, review_id, delivery_id: True)

    assert world(delivery=_Delivery(attempts=3)) is None

    assert page.reviews[77]["body"] == block.block_body(_md(H1), banner=summary.banner_failed(H1, "gave_up", LANG))


@pytest.mark.usefixtures("_database_gate")
def test_a_second_push_during_a_round_leaves_one_banner(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The first round is overtaken by the second push (`moved`) and takes its banner down; the second round puts up
    its own. At no moment does the block carry two."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)})
    world = _Round(seeded, tmp_path, monkeypatch, page)
    world.moved_to = H3

    with pytest.raises(HeadMovedDuringReview):
        world()
    world.moved_to = None
    world(delivery=_Delivery(body=_body(sha=H3), delivery_id="d2"))

    written = page.written(77)
    assert [summary.banner_of(body) for body in written[:3]] == [
        summary.banner_reviewing(H2, H1, LANG), None, summary.banner_reviewing(H3, H1, LANG)]
    assert all(body.count(summary.REVIEWING_MARK) <= 1 for body in written)
    assert summary.banner_of(page.reviews[77]["body"]) is None


@pytest.mark.usefixtures("_database_gate")
def test_the_banner_of_a_round_whose_worker_died_is_replaced_and_not_stacked(seeded, tmp_path, monkeypatch):  # noqa: F811
    """Ruling 2: the first round's banner is still up — its worker died with it on the page — when the second push's
    round starts. One banner, the second's."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)},
               body=block.block_body(_md(H1), banner=summary.banner_reviewing(H2, H1, LANG)))
    world = _Round(seeded, tmp_path, monkeypatch, page)

    world(delivery=_Delivery(body=_body(sha=H3), delivery_id="d2"))

    first = page.written(77)[0]
    assert summary.banner_of(first) == summary.banner_reviewing(H3, H1, LANG)
    assert summary.strip_banner(first) == _md(H1) and first.count(summary.REVIEWING_MARK) == 1


@pytest.mark.usefixtures("_database_gate")
def test_a_round_the_duplicate_guard_ends_takes_its_banner_down(seeded, tmp_path, monkeypatch):  # noqa: F811
    """The commit's summary is on the page already — a retry's earlier attempt wrote it — and nothing under the banner
    is being reviewed any more."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)})
    world = _Round(seeded, tmp_path, monkeypatch, page)

    got = world(existing=lambda *a, **k: 5151)

    assert got == 5151 and world.posts == []
    assert summary.banner_of(page.written(77)[0]) is not None, "POSITIVE CONTROL: the banner went up"
    assert page.reviews[77]["body"] == _md(H1)


@pytest.mark.usefixtures("_database_gate")
def test_a_round_stopped_by_a_cap_takes_a_stale_reviewing_banner_down_beside_its_notice(seeded, tmp_path,  # noqa: F811
                                                                                       monkeypatch):
    """The key arm's sibling in `_refuse_if_capped`: a refusal that says something in the thread does not leave "being
    reviewed" standing over the summary."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=block.block_body(_md(H1), banner=_every_banner(LANG)["reviewing"]))
    world = _Round(seeded, tmp_path, monkeypatch, page)

    world(settings=_Settings(one_block_repos=("acme/widgets",), daily_review_cap=0))

    assert world.notices == ["capped_day"]
    assert page.reviews[77]["body"] == _md(H1)


@pytest.mark.usefixtures("_database_gate")
def test_a_paid_round_stopped_by_the_missing_key_gives_up_over_the_banner_its_dead_attempt_left(seeded, tmp_path,  # noqa: F811
                                                                                              monkeypatch):
    """The key's paid arm is `_give_up_paid` (no key notice: the money went back), and its banner says so."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=block.block_body(_md(H1), banner=_every_banner(LANG)["reviewing"]))
    monkeypatch.setattr(records, "delivery_already_paid", lambda conn, review_id, delivery_id: True)
    world = _Round(seeded, tmp_path, monkeypatch, page)

    world(keyed=False)

    assert world.notices == []
    assert page.reviews[77]["body"] == block.block_body(_md(H1), banner=summary.banner_failed(H1, "gave_up", LANG))


@pytest.mark.usefixtures("_database_gate")
def test_a_round_that_moves_the_block_leaves_no_banner_and_asks_nothing_of_the_old_one(seeded, tmp_path,  # noqa: F811
                                                                                      monkeypatch, capsys):
    """B5: the new block is posted with the round's own body, and the old one — banner and all — goes. Nothing asks the
    old block about a banner once it is gone."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)})
    world = _Round(seeded, tmp_path, monkeypatch, page)

    got = world(diagnostics=[_PLACEABLE], judge=lambda conn, **k: Judged((_earlier(101, verdict="changed"),), True))

    assert got != 77 and got in page.reviews and page.gone(77), "the block moved, and the old one went"
    assert summary.banner_of(page.written(77)[0]) is not None, "POSITIVE CONTROL: the banner went up on the old one"
    assert summary.banner_of(page.reviews[got]["body"]) is None
    assert "to take its banner down" not in capsys.readouterr().err
