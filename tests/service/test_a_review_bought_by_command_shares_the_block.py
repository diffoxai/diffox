# tests/service/test_a_review_bought_by_command_shares_the_block.py
"""A review bought by command is a round like any other on the pull request's one block (one-review-block, spec B9).

`@diffoxai ultra review` puts up the banner (B3), edits the block (B4) or moves it (B5), as an automatic round does. TWO
THINGS ARE ITS OWN, and both come from a commit carrying two reviews of ours (`reviews.upgrade`, `_upgrade_for`):

- ITS ROUND OVER A BLOCK OF THE SAME COMMIT — the commit's own review is up and the command buys the other — gets the
  banner too, and the banner says only what is true: "`sha` is being reviewed". "The findings below are for the previous
  commit" would name this one (the ledger's note for Task 7, c).
- THE COMMIT'S OWN ROUND OVER THE BLOCK THE COMMAND BOUGHT OF THE SAME COMMIT STANDS DOWN (`Living.stand_down`'s rule,
  asked of a block): it writes nothing over the review a person asked and paid more for, and leaves the block alone
  (note a). A later push is a new review of a new commit and writes into it as into any block.

And the command a box refuses after an attempt of it paid (`_refuse_the_command`) gives up over the banner that attempt
left, as every other ending that gives up does (note d).

THE PAGE IS `test_the_block_says_what_is_happening._Page` and the handler is the real one, over it. THE COMMIT REVIEWED
IS `HEAD`, forty characters: a summary is stamped with its commit only when the stamp is one (`summary.SHA_MARKER_RE`),
and every question here is about which commit a block is stamped with.
"""
from __future__ import annotations

import dataclasses
import functools

import pytest

from diffox import arms
from diffox.comment import i18n, summary
from diffox.comment.fingerprint import last_match
from diffox.comment.i18n import for_tenant
from diffox.service import addressed, block, records
from diffox.service import comment as C
from diffox.service.addressed import Judged
from diffox.service.handler import review
from diffox.service.settings import Settings
from diffox.service.states import KIND_MENTION_ULTRA
from tests.service.test_a_paid_review_refused_by_a_gate_is_refunded import _credit
from tests.service.test_handler import (  # noqa: F401 - fixtures by name
    keyed, _PAYLOAD, _PLACEABLE, _USAGE, _Delivery, _Settings, _body, _completed, _mention_body, _quiet_addressed, _quiet_judge,
    _quiet_react_comment, _quiet_supersede, _quiet_unreact, _runner, seeded,
)
from tests.service.test_one_block_on_the_page import BOT, H1, _earlier, _finding, _md
from tests.service.test_the_block_says_what_is_happening import EARLIER, H3, _Page, _Round

LANG = for_tenant(Settings.__dataclass_fields__["default_lang"].default)
#: The commit this file's rounds review — a mention names none, and is resolved to it.
HEAD = H3
#: A box inside the switch that serves ultra (`test_a_paid_review_refused_by_a_gate_is_refunded._SERVING`).
_SERVES_ULTRA = {"one_block_repos": ("acme/widgets",), "default_arm": arms.DEFAULT, "ultra_selectable": True}


def _bought(sha=HEAD) -> str:
    """A block's body as the review a command bought of `sha` writes it: the summary, stamped as that review."""
    return summary.MARKER + summary.sha_marker(sha) + summary.upgrade_marker("ultra") + "\n### 1 finding"


class _World(_Round):
    """`_Round`, with a command's delivery, its placeholder's delete and the status's link kept."""

    def __init__(self, conn, work, monkeypatch, page: _Page):
        super().__init__(conn, work, monkeypatch, page)
        self.deleted: list = []
        self.links: list = []
        monkeypatch.setattr("diffox.service.handler.delete_comment",
                            lambda target, cid, *, token: self.deleted.append(cid))
        monkeypatch.setattr("diffox.service.handler._say",
                            lambda target, comment_id, body, *, token, review_comment: True)
        monkeypatch.setattr("diffox.service.handler.resolved",
                            lambda t, **_: dataclasses.replace(t, head_sha=t.head_sha or HEAD, base_ref="main"))
        #: Today's inline review, and the placeholder retired under a summary comment: both reach GitHub for real.
        self.batches: list = []
        self.retired: list = []
        monkeypatch.setattr("diffox.service.handler.post_inline_review",
                            lambda *a, **k: self.batches.append(k) or (555, "PRR_555"))
        monkeypatch.setattr("diffox.service.handler.retire_placeholder",
                            lambda target, pending, living, *, token: self.retired.append(pending) or living)

    def round(self, *, command=False, settings=None, diagnostics=(), judge=None, attempts=1, living=None,
              capture=None, head=HEAD):
        delivery = (_Delivery("issue_comment", body=_mention_body(), attempts=attempts, kind=KIND_MENTION_ULTRA)
                    if command else _Delivery(body=_body(sha=head), attempts=attempts, delivery_id=f"d-{head[:7]}"))
        return review(self.conn, delivery, settings=settings or _Settings(**_SERVES_ULTRA), google_api_key="k",
                      own_key_for=keyed(self.conn),
                      anthropic_api_key="sk-ant-not-a-real-key", token_for=lambda i: "t", workspace=str(self.work),
                      run=_runner(self.work, usage=_USAGE, diagnostics=list(diagnostics), payload=_PAYLOAD,
                                  capture=capture),
                      post=lambda *a, **k: pytest.fail("a summary comment was posted beside the block"),
                      status=lambda *a, **k: self.links.append(k.get("target_url")),
                      existing=lambda *a, **k: None, bot_id_for=lambda i: BOT,
                      mention_for=lambda: "@diffox-ai",
                      react=lambda target, content, *, token: self.reacted.append(content),
                      unreact=_quiet_unreact, react_comment=_quiet_react_comment,
                      notice=lambda *a, **k: 1, addressed=_quiet_addressed, supersede=_quiet_supersede,
                      living=living or (lambda *a, **k: None), judge=judge or _quiet_judge,
                      found_block=functools.partial(C.living_block, request=self.page),
                      publish_block=functools.partial(block.publish, request=self.page))


def _mark(conn, head=HEAD, upgrade=None):
    return conn.execute("SELECT funnel->'block', funnel->'posted' FROM reviews WHERE head_sha = %s AND repo = "
                        "'acme/widgets' AND upgrade IS NOT DISTINCT FROM %s", (head, upgrade)).fetchone()


# --- a round like any other ----------------------------------------------------------------------------------------

@pytest.mark.usefixtures("_database_gate")
def test_an_ultra_command_on_a_later_commit_edits_the_same_block(seeded, tmp_path, monkeypatch):  # noqa: F811
    _credit(seeded, 5)
    page = _Page()
    page.block(77, {101: _finding(1, 12)})
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(command=True)

    assert world.placeholders == [], "the banner, not a placeholder (B3)"
    assert summary.banner_of(page.written(77)[0]) == summary.banner_reviewing(HEAD, H1, LANG)
    assert got == 77 and list(page.reviews) == [77], "edited where it stands (B4): no review posted"
    body = page.reviews[77]["body"]
    assert summary.upgrade_of(body) == "ultra" and summary.head_sha_of(body) == HEAD, (
        "the block now carries the review the command bought")
    assert summary.banner_of(body) is None
    assert _mark(seeded, upgrade="ultra") == (77, True)


@pytest.mark.usefixtures("_database_gate")
def test_an_ultra_command_with_a_new_finding_moves_the_same_block(seeded, tmp_path, monkeypatch):  # noqa: F811
    _credit(seeded, 5)
    page = _Page()
    page.block(77, {101: _finding(1, 12)})
    world = _World(seeded, tmp_path, monkeypatch, page)
    unplaceable = {"message": "a finding on no line of this diff", "severity": "WARNING", "code": {"value": "diffox"},
                   "location": {"path": "src/app.py", "range": {"start": {"line": 42}}}}

    got = world.round(command=True, diagnostics=[unplaceable],
                      judge=lambda conn, **k: Judged((_earlier(101),), True))

    assert got != 77 and page.gone(77), "the block moved to the bottom (B5)"
    assert summary.upgrade_of(page.reviews[got]["body"]) == "ultra"
    assert [page.comments[c]["body"] for c in page.of(got)] == [_finding(1, 12)["body"]]


class _Threaded(_Page):
    """`_Page`, answering the review-thread listing `addressed.judge` asks for (GraphQL `reviewThreads`): one thread
    per comment of ours on the page, nobody's resolved. Every other GraphQL call is the minimize `_PR` answers."""

    def __call__(self, method, path, *, token=None, body=None):
        if method == "POST" and path == "/graphql" and "reviewThreads" in (body or {}).get("query", ""):
            self.events.append((method, path, body))
            nodes = [{"id": f"T_{cid}", "isResolved": False, "comments": {"nodes": [{"databaseId": cid}]}}
                     for cid, row in sorted(self.comments.items()) if row["user"]["id"] == BOT]
            return 200, {"data": {"repository": {"pullRequest": {"reviewThreads": {
                "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}}}}
        return super().__call__(method, path, token=token, body=body)


#: The block the commit's own review wrote of HEAD: two findings, each on its own comment and its own row.
_OWN = {101: ("000000000001", _finding(1, 12)), 102: ("000000000002", _finding(2, 14))}


def _the_commits_own_block(page: _Threaded, conn) -> None:
    """HEAD's own review, published as block 77 — on the page, and in the record the way that round left it: its row
    marked published in the block, and a finding row per comment naming it (`_record_inline_ids`)."""
    page.block(77, {cid: comment for cid, (_fp, comment) in _OWN.items()}, body=_md(HEAD))
    _completed(conn, head=HEAD)
    rid = conn.execute("SELECT review_id FROM reviews WHERE head_sha = %s AND upgrade IS NULL", (HEAD,)).fetchone()[0]
    records.record_published_in_block(conn, rid, block_id=77)
    for cid, (fingerprint, comment) in _OWN.items():
        conn.execute("INSERT INTO findings (fingerprint, review_id, file, line, severity, published, comment_id) "
                     "VALUES (%s, %s, %s, %s, 'WARNING', true, %s)",
                     (fingerprint, rid, comment["path"], comment["line"], cid))


@pytest.mark.usefixtures("_database_gate")
def test_a_comment_recorded_at_this_head_is_answered_from_this_head_and_only_when_asked(seeded):  # noqa: F811
    """`records.inline_findings_before`'s `at_head`, read directly. 101 is recorded at HEAD and at H1 (a finding found
    again), 102 at H1 only, 103 at HEAD only. Inserted HEAD first, so the newest row by `seq` is H1's: the head is
    preferred by the query and not by the order a test happened to write in."""
    _completed(seeded, head=HEAD)
    _completed(seeded, head=H1)
    rid = {head: seeded.execute("SELECT review_id FROM reviews WHERE head_sha = %s AND upgrade IS NULL", (head,)
                                ).fetchone()[0] for head in (HEAD, H1)}
    for fingerprint, head, comment_id in (("000000000001", HEAD, 101), ("000000000003", HEAD, 103),
                                          ("000000000001", H1, 101), ("000000000002", H1, 102)):
        seeded.execute("INSERT INTO findings (fingerprint, review_id, file, line, published, comment_id) "
                       "VALUES (%s, %s, 'app/pay.py', 12, true, %s)", (fingerprint, rid[head], comment_id))

    def heads(**k):
        return {row[1]: row[5] for row in records.inline_findings_before(seeded, 7, "acme/widgets", 12, HEAD, **k)}

    assert heads() == {102: H1}, "POSITIVE CONTROL: outside the switch a comment recorded at this head is left out"
    assert heads(at_head=True) == {101: HEAD, 102: H1, 103: HEAD}, "each answered from this head where it is recorded"


@pytest.mark.usefixtures("_database_gate")
def test_an_ultra_command_on_the_blocks_own_commit_with_a_new_finding_moves_every_finding_with_it(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """The final review's I2, spec B9 ("a round like any other"). The earlier findings are judged by the REAL
    `addressed.judge` over the REAL `inline_findings_before`: the block's comments are recorded at HEAD, the very commit
    the command reviews, and that head's rows were left out of every earlier finding — so none of them was open or
    closed, the move re-posted none, and the old block stood as "an earlier review" over the commit's current findings.
    Now each is open (nothing changes within one commit): re-posted under the new block, and the old block goes."""
    _credit(seeded, 5)
    page = _Threaded()
    _the_commits_own_block(page, seeded)
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(command=True, diagnostics=[_PLACEABLE], judge=functools.partial(addressed.judge, request=page))

    assert got not in (77, None) and page.gone(77), "the block moved to the bottom, and the old one went (B5)"
    assert sorted(last_match(page.comments[c]["body"]) for c in page.of(got)) == [
        "000000000001", "000000000002", "9fbe35916507"], "every open finding re-posted beside the new one"
    reposts = [c for c in page.of(got) if last_match(page.comments[c]["body"]) in ("000000000001", "000000000002")]
    body = page.reviews[got]["body"]
    assert len(reposts) == 2 and all(block._links(body, c) for c in reposts), f"the table links each re-post: {body}"


@pytest.mark.usefixtures("_database_gate")
def test_an_ultra_command_on_the_blocks_own_commit_with_nothing_new_keeps_every_finding_in_the_table(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """The same command with nothing new edits the block where it stands (B4) — and its table is every open finding,
    the commit's own review's included: rewritten without them, the block lost the findings the command did not find
    again, each still on the page under a table that no longer listed it."""
    _credit(seeded, 5)
    page = _Threaded()
    _the_commits_own_block(page, seeded)
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(command=True, judge=functools.partial(addressed.judge, request=page))

    assert got == 77 and list(page.reviews) == [77] and page.of(77) == [101, 102], "edited where it stands"
    body = page.reviews[77]["body"]
    assert summary.upgrade_of(body) == "ultra", "POSITIVE CONTROL: the command's summary is the block's body now"
    assert block._links(body, 101) and block._links(body, 102), f"a finding of the commit left the table: {body}"


# --- the same commit: the command's banner, and the commit's own round standing down -----------------------------

@pytest.mark.usefixtures("_database_gate")
def test_a_command_over_the_block_of_its_own_commit_says_it_is_being_reviewed_and_posts_no_placeholder(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """The ledger's note c: the block is the commit's own review of HEAD, and the command buys the other review of it.
    The banner names the product the command bought (it once said "`sha` is being reviewed" alone, which reads like
    the commit's own review running again)."""
    _credit(seeded, 5)
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=_md(HEAD))
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(command=True)

    assert world.placeholders == [], "no placeholder"
    banner = summary.banner_of(page.written(77)[0])
    assert banner == f"🔍 **diffox ultra is reviewing · `{HEAD[:7]}`**" and summary.is_reviewing(banner), banner
    assert banner == summary.banner_reviewing(HEAD, HEAD, LANG, ultra=True)
    assert f"`{HEAD[:7]}`" in banner and banner.count("`") == 2, (
        f"one commit named, once — not 'the findings below are for the previous commit': {banner}")
    assert got == 77 and summary.upgrade_of(page.reviews[77]["body"]) == "ultra"


@pytest.mark.usefixtures("_database_gate")
def test_the_commits_own_round_stands_down_over_the_block_a_command_bought_of_it(seeded, tmp_path,  # noqa: F811
                                                                                monkeypatch, capsys):
    """The ledger's note a: no summary written over the review a person asked and paid more for, and the block left as
    it is. The round's placeholder comes off, its row is marked published in that block, and its status links it."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=_bought(HEAD))
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(diagnostics=[_PLACEABLE])

    assert got == 77
    assert [e for e in page.events if e[0] in ("PUT", "POST", "DELETE")] == [], "nothing written to the block"
    assert page.reviews[77]["body"] == _bought(HEAD) and page.of(77) == [101]
    assert world.deleted == [7788], "its own placeholder is taken off the page"
    assert _mark(seeded) == (77, True) and world.links[-1].endswith("#pullrequestreview-77")
    assert "writes no summary over the one a command bought" in capsys.readouterr().err
    line = seeded.execute("SELECT usage->'change_line'->>'why_not' FROM reviews WHERE head_sha = %s AND upgrade IS NULL",
                          (HEAD,)).fetchone()[0]
    assert line == "stood_down", "its records say it printed nothing, as the stand-down over a summary comment's do"


@pytest.mark.usefixtures("_database_gate")
def test_a_round_that_stands_down_leaves_a_summary_comment_the_record_names_as_it_is(seeded, tmp_path,  # noqa: F811
                                                                                   monkeypatch):
    """The command's round took the page over; the one that stood down takes its own placeholder off and nothing
    else, and does not ask whether the pull request is from before the switch."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=_bought(HEAD))
    _completed(seeded, head=EARLIER, published=True)                       # the record names comment 4242
    monkeypatch.setattr("diffox.service.handler.old_blocks", lambda *a, **k: pytest.fail("asked about old blocks"))
    world = _World(seeded, tmp_path, monkeypatch, page)
    asked = []

    assert world.round(living=lambda target, named, **k: asked.append(named) or C.Living(named, stand_down=False)) == 77

    assert asked == [4242], "POSITIVE CONTROL: the round read the summary comment the record names"
    assert world.deleted == [7788]


@pytest.mark.usefixtures("_database_gate")
def test_a_command_over_its_own_block_gets_the_placeholder_and_the_guard_ends_it(seeded, tmp_path,  # noqa: F811
                                                                               monkeypatch):
    """The command's own review of this commit is the block — a redelivery after a post its worker never committed. No
    banner goes up on the review that is already there: the placeholder, which the duplicate guard takes off."""
    _credit(seeded, 5)
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=_bought(HEAD))
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(command=True)

    assert got == 77 and len(world.placeholders) == 1 and world.deleted == [7788]
    assert page.written(77) == [], "no banner over the command's own review, and nothing written over it"


@pytest.mark.usefixtures("_database_gate")
def test_a_later_push_writes_into_the_block_a_command_bought(seeded, tmp_path, monkeypatch):  # noqa: F811
    """POSITIVE CONTROL for the stand-down: a new commit is a new review, and the command's block is the block."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=_bought(H1))
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round()

    assert got == 77 and summary.head_sha_of(page.reviews[77]["body"]) == HEAD
    assert summary.upgrade_of(page.reviews[77]["body"]) is None


def test_the_stand_down_is_the_commits_own_review_over_the_commands_of_the_same_commit():
    commanded = C.LivingBlock(77, "PRR_77", HEAD, [101], "ultra")
    own = C.LivingBlock(77, "PRR_77", HEAD, [101], None)

    assert C.block_stands_down(commanded, HEAD, None) is True
    assert C.block_stands_down(commanded, HEAD, "ultra") is False, "the command's own redelivery: the guard's case"
    assert C.block_stands_down(commanded, H1, None) is False, "a later push"
    assert C.block_stands_down(own, HEAD, None) is False and C.block_stands_down(own, HEAD, "ultra") is False
    assert C.block_stands_down(commanded, None, None) is False, "no commit, no claim about one"


# --- the banner over a summary of the same commit ------------------------------------------------------------------

@pytest.mark.parametrize("code", sorted(i18n.TABLES))
def test_the_reviewing_banner_over_the_same_commit_names_it_once_in_every_language(code):
    same = summary.banner_reviewing("d4e5f6a", "d4e5f6a1b2c3", code)
    later = summary.banner_reviewing("d4e5f6a", "a1b2c3d", code)

    assert same.startswith(f"{summary.REVIEWING_MARK} ") and "`d4e5f6a`" in same and same.count("`") == 2, same
    assert later.startswith(same), "the same first sentence, the one the artifact approved"
    assert i18n.t("b.reviewing_old", code, old="d4e5f6a") not in same
    if code != "en":
        assert i18n.TABLES[code]["b.reviewing_old"] != i18n.TABLES["en"]["b.reviewing_old"], (
            "the split's second half is a translation, not the English pasted in")


def test_the_split_banner_still_reads_as_the_artifact_wrote_it():
    assert summary.banner_reviewing("d4e5f6a", "a1b2c3d", "tr") == (
        "🔍 **`d4e5f6a` inceleniyor…** Aşağıdaki bulgular bir önceki commit (`a1b2c3d`) için.")
    assert summary.banner_reviewing("d4e5f6a", "d4e5f6a", "tr") == "🔍 **`d4e5f6a` inceleniyor…**"


# --- the ultra command over its own commit's block names the product --------------------------------------------------

def test_the_ultra_banner_over_its_own_commit_is_the_owners_words():
    assert summary.banner_reviewing("d4e5f6a", "d4e5f6a1b2c3", "tr", ultra=True) == (
        "🔍 **diffox ultra inceliyor · `d4e5f6a`**")
    assert summary.banner_reviewing("d4e5f6a", "d4e5f6a1b2c3", "en", ultra=True) == (
        "🔍 **diffox ultra is reviewing · `d4e5f6a`**")


@pytest.mark.parametrize("code", sorted(i18n.TABLES))
def test_the_ultra_banner_names_the_product_and_the_commit_once_in_every_language(code):
    banner = summary.banner_reviewing("d4e5f6a", "d4e5f6a1b2c3", code, ultra=True)

    assert summary.is_reviewing(banner), "an ending must find it to take it down (B7)"
    assert "diffox ultra" in banner, f"the product's name is not translated: {banner}"
    assert "`d4e5f6a`" in banner and banner.count("`") == 2 and "\n" not in banner, banner
    assert banner != summary.banner_reviewing("d4e5f6a", "d4e5f6a1b2c3", code), (
        "POSITIVE CONTROL: the plain same-commit banner is another sentence")
    if code != "en":
        assert i18n.TABLES[code]["b.reviewing_ultra"] != i18n.TABLES["en"]["b.reviewing_ultra"], (
            "a translation, not the English pasted in")


@pytest.mark.parametrize("code", sorted(i18n.TABLES))
def test_an_ultra_command_on_a_later_commit_keeps_the_banner_it_had(code):
    """Only the command over its own commit's block changes: over an older commit's block the banner names both
    commits, as every other round's does."""
    assert (summary.banner_reviewing("d4e5f6a", "a1b2c3d", code, ultra=True)
            == summary.banner_reviewing("d4e5f6a", "a1b2c3d", code))


# --- a command refused after an attempt of it paid -----------------------------------------------------------------

@pytest.mark.usefixtures("_database_gate")
def test_a_refused_command_whose_attempt_paid_gives_up_over_the_banner_that_attempt_left(seeded, tmp_path,  # noqa: F811
                                                                                       monkeypatch):
    """The ledger's note d: the box stopped serving ultra between two handouts of one delivery, and the first one paid
    and died with "being reviewed" on the block. The refusal gives the money back and ends the round, and the banner
    comes down with the give-up's words, as `_give_up_paid` says it for every other gate."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)},
               body=block.block_body(_md(H1), banner=summary.banner_reviewing(HEAD, H1, LANG)))
    monkeypatch.setattr(records, "delivery_already_paid", lambda conn, review_id, delivery_id: True)
    world = _World(seeded, tmp_path, monkeypatch, page)

    assert world.round(command=True, attempts=2,
                       settings=_Settings(**{**_SERVES_ULTRA, "ultra_selectable": False})) is None

    assert page.reviews[77]["body"] == block.block_body(_md(H1), banner=summary.banner_failed(H1, "gave_up", LANG))


@pytest.mark.usefixtures("_database_gate")
def test_a_refused_command_outside_the_switch_asks_nothing_of_the_page(seeded, tmp_path, monkeypatch):  # noqa: F811
    page = _Page()
    page.block(77, {101: _finding(1, 12)},
               body=block.block_body(_md(H1), banner=summary.banner_reviewing(HEAD, H1, LANG)))
    monkeypatch.setattr(records, "delivery_already_paid", lambda conn, review_id, delivery_id: True)
    world = _World(seeded, tmp_path, monkeypatch, page)

    world.round(command=True, attempts=2,
                settings=_Settings(default_arm=arms.DEFAULT, ultra_selectable=False))

    assert page.events == []


# --- a round that stands down shows nothing, and what it found was shown nowhere (task 7 fix rounds 1 and 2) -------
#
# THE CONTROLLER'S RULINGS (B9, inside the switch): a round that stands down — over a command's block or over a
# command's summary comment — posts nothing, no inline batch and no `_review_body` review, and its findings are marked
# as shown nowhere (`held_by = 'stood_down'`), so they stay out of `previous`; a later round that finds one again calls
# it new for the move and for the tag alike. `published` STAYS THE ENGINE'S WORD (round 2): the readers that mean
# "shown" skip the mark instead. Outside the switch the stand-down is what it always was.

#: The engine's capture row for `_PLACEABLE`: the finding the stood-down round found, published by the engine.
_CAPTURED = [{"review_id": "engine-side-hash", "finding_id": "aaaa1111", "fingerprint": "9fbe35916507",
              "published": True,
              "finding": {"file": "app/pay.py", "line": 12, "category": "correctness", "lens": "correctness",
                          "severity": "high", "evidence_class": "defect", "confidence": 0.8, "self_confidence": 0.9,
                          "contributing_lenses": ["correctness"], "anchor": {"end_line": 12}},
              "trace": [{"stage": "DEDUP", "passed": True}]}]


def _findings_of(conn, head=HEAD):
    return conn.execute("SELECT f.published, f.held_by, f.comment_id FROM findings f JOIN reviews r "
                        "ON r.review_id = f.review_id WHERE r.head_sha = %s AND r.upgrade IS NULL ORDER BY f.seq",
                        (head,)).fetchall()


def _commanded_summary_comment(page, conn) -> None:
    """The review a command bought of HEAD wrote its summary into an issue comment (no findings, no block yet), and the
    record names that comment as the pull request's summary."""
    page.summary_comment(4242, _bought(HEAD))
    _completed(conn, head=EARLIER, published=True)


def _command_s_summary(target, named, **_k):
    return C.Living(named, stand_down=True)


@pytest.mark.usefixtures("_database_gate")
def test_standing_down_over_the_commands_block_posts_nothing_and_publishes_nothing(seeded, tmp_path,  # noqa: F811
                                                                                 monkeypatch):
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=_bought(HEAD))
    world = _World(seeded, tmp_path, monkeypatch, page)

    assert world.round(diagnostics=[_PLACEABLE], capture=_CAPTURED) == 77

    assert world.batches == [] and [e for e in page.events if e[0] in ("PUT", "POST", "DELETE")] == []
    assert _findings_of(seeded) == [(True, records.STOOD_DOWN, None)], (
        "shown nowhere: marked by the stand-down and named after no comment of the command's — and published as the "
        "engine wrote it")


@pytest.mark.usefixtures("_database_gate")
def test_standing_down_over_the_commands_summary_comment_posts_nothing_and_publishes_nothing(
        seeded, tmp_path, monkeypatch):  # noqa: F811
    """The other arm, inside the switch: its batch would have been a review headed by `_review_body` — a block a later
    round reads as one from before the switch (`old_blocks`)."""
    page = _Page()
    _commanded_summary_comment(page, seeded)
    world = _World(seeded, tmp_path, monkeypatch, page)

    assert world.round(diagnostics=[_PLACEABLE], capture=_CAPTURED, living=_command_s_summary) == 4242

    assert world.batches == [], "no inline review beside the command's summary"
    assert world.retired == [7788] and not page.reviews
    assert _findings_of(seeded) == [(True, records.STOOD_DOWN, None)]


@pytest.mark.usefixtures("_database_gate")
def test_outside_the_switch_the_commits_own_review_stands_down_as_it_always_did(seeded, tmp_path,  # noqa: F811
                                                                              monkeypatch):
    """POSITIVE CONTROL, and the half that must not move: no summary of its own, its inline batch posted, its findings
    published."""
    page = _Page()
    _commanded_summary_comment(page, seeded)
    world = _World(seeded, tmp_path, monkeypatch, page)

    got = world.round(diagnostics=[_PLACEABLE], capture=_CAPTURED, living=_command_s_summary,
                      settings=_Settings(default_arm=arms.DEFAULT, ultra_selectable=True))

    assert got == 4242 and len(world.batches) == 1 and [c["line"] for c in world.batches[0]["comments"]] == [12]
    assert _findings_of(seeded) == [(True, None, None)]


@pytest.mark.usefixtures("_database_gate")
def test_a_later_round_that_finds_it_again_moves_the_block_and_calls_it_new_together(seeded, tmp_path,  # noqa: F811
                                                                                    monkeypatch):
    """What the ruling buys: the stood-down round's finding was shown nowhere, so the next push that finds it again
    posts it — the block moves (`block.fresh`) — and the table tags it new (`summary._seen_before` over `previous`).
    Left published, the block moved for it while its row said nothing new."""
    page = _Page()
    page.block(77, {101: _finding(1, 12)}, body=_bought(HEAD))
    world = _World(seeded, tmp_path, monkeypatch, page)
    assert world.round(diagnostics=[_PLACEABLE], capture=_CAPTURED) == 77, "POSITIVE CONTROL: it stood down"

    later = "4" * 40
    got = world.round(diagnostics=[_PLACEABLE], capture=_CAPTURED, head=later)

    assert got not in (77, None) and got in page.reviews, "the block moved: the finding is on no comment"
    assert [page.comments[c]["line"] for c in page.of(got)] == [12]
    (row,) = [line for line in page.reviews[got]["body"].splitlines() if "Negative amount is clamped" in line
              and line.startswith("| ")]
    assert row.endswith(f" · *{i18n.t('x.round_new', LANG)}* |"), f"and its row says so: {row}"


@pytest.mark.usefixtures("_database_gate")
def test_the_record_of_a_stand_down_keeps_what_held_a_finding_already(seeded):  # noqa: F811
    """`records.record_stood_down`: a published finding is marked by the stand-down, and stays published — the engine's
    word (round 2); one a quiet agent's switch held keeps that mark; one the engine held is not touched."""
    rid = seeded.execute("SELECT review_id FROM reviews WHERE head_sha = 'abc123' AND repo = 'acme/widgets'"
                         ).fetchone()[0]
    for fingerprint, published, held_by in (("aaaaaaaaaaaa", True, None), ("bbbbbbbbbbbb", True, "quiet:Logic"),
                                            ("cccccccccccc", False, "budget")):
        seeded.execute("INSERT INTO findings (fingerprint, review_id, file, line, published, held_by) "
                       "VALUES (%s, %s, 'app/pay.py', 12, %s, %s)", (fingerprint, rid, published, held_by))

    assert records.record_stood_down(seeded, rid) == 2

    rows = seeded.execute("SELECT fingerprint, published, held_by FROM findings WHERE review_id = %s ORDER BY "
                          "fingerprint", (rid,)).fetchall()
    assert [tuple(r) for r in rows] == [("aaaaaaaaaaaa", True, records.STOOD_DOWN),
                                        ("bbbbbbbbbbbb", True, "quiet:Logic"), ("cccccccccccc", False, "budget")]


def _shown_round(conn, head, fingerprint, *, comment_id, held_by=None):
    """Another round of the pull request that ran and published one finding, on comment `comment_id`."""
    _completed(conn, head=head)
    rid = conn.execute("SELECT review_id FROM reviews WHERE head_sha = %s AND repo = 'acme/widgets'", (head,)
                       ).fetchone()[0]
    conn.execute("INSERT INTO findings (fingerprint, review_id, file, line, published, comment_id, held_by) "
                 "VALUES (%s, %s, 'app/pay.py', 12, true, %s, %s)", (fingerprint, rid, comment_id, held_by))


@pytest.mark.usefixtures("_database_gate")
def test_the_readers_that_mean_shown_skip_a_finding_a_round_that_stood_down_found(seeded):  # noqa: F811
    """`findings_published_before` (the summary's `previous`, and so its "new") and `comments_shown_on` (what a person
    took off the page) ask "was it shown"; a stood-down round's finding was not, though the engine published it. The
    positive control is a round that did show its finding, in the same query."""
    _shown_round(seeded, "5" * 40, "aaaaaaaaaaaa", comment_id=901)
    _shown_round(seeded, "6" * 40, "bbbbbbbbbbbb", comment_id=902, held_by=records.STOOD_DOWN)
    rid = seeded.execute("SELECT review_id FROM reviews WHERE head_sha = 'abc123' AND repo = 'acme/widgets'"
                         ).fetchone()[0]

    before = records.findings_published_before(seeded, 7, "acme/widgets", 12, "abc123")
    shown = records.comments_shown_on(seeded, installation_id=7, repo="acme/widgets", pr=12, review_id=rid)

    assert before == {"aaaaaaaaaaaa": 1} and shown == {"aaaaaaaaaaaa"}, (before, shown)
