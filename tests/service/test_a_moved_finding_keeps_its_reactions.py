"""A finding keeps what its readers said when its comment is deleted in a move (spec R1–R4), and a round published
into a review block leaves the summary's scan nothing to read.

THE MOVE (spec B5): a later round with something new posts a new review block that re-posts every open finding, then
deletes the old block's inline comments. A reaction lives on a comment, and the record assumed comments live for
ever: a deleted comment's id was asked about until the end of time (404, "unreadable"), handed to `addressed.judge`
on every round, linked from the table — and a re-post started its finding's reading from nothing, because a row
holds ONE reading and the finding now has two comments' worth.

WHAT THE RECORD DOES (`records.retire_comment`, `records.repost`): the round that removed the comment writes its
final reading onto the finding's rows and keeps it in its own funnel (`retired_comments`, no schema change); a
re-post moves the rows onto the new comment, so every comment-keyed reader still sees one finding; and every reading
of the new comment is written as its own count PLUS what the deleted one carried.

Each test names the requirement it holds and the reader it reads through; the commit message lists them.
"""
from __future__ import annotations

import pytest

from diffox.service import addressed, handler, metrics, records, thumbs
from diffox.comment import summary
from diffox.service.github import GitHubError
from diffox.service.identity import ReviewTarget

pytestmark = pytest.mark.usefixtures("_database_gate")

_IID, _REPO, _PR = 7, "acme/widgets", 12
_FP, _OTHER = "0123456789ab", "bbbbbbbbbbbb"
#: The finding's comment in the old block, and its re-post in the new one.
OLD, NEW = 3001, 3002
_LENS = "Logic & Correctness"


def _review(db, rid, *, head, pr=_PR):
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed) "
               "VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, true)", (rid, _IID, _REPO, pr, head))


def _finding(db, rid, *, comment_id=None, fp=_FP, path="a.py", line=3) -> int:
    return db.execute(
        "INSERT INTO findings (review_id, fingerprint, file, line, anchor_end_line, lens, severity, published, "
        "comment_id) VALUES (%s, %s, %s, %s, %s, %s, 'error', true, %s) RETURNING seq",
        (rid, fp, path, line, line, _LENS, comment_id)).fetchone()[0]


def _reading(db, seq):
    return tuple(db.execute("SELECT reaction_up, reaction_down FROM findings WHERE seq = %s", (seq,)).fetchone())


def _close(db, pr=_PR):
    db.execute("UPDATE reviews SET closed_at = now() WHERE repo = %s AND pr = %s", (_REPO, pr))


class _Reactions:
    """GitHub's reactions per pull request review comment, as `thumbs._read` asks for them. A comment not listed is
    one GitHub no longer has: 404, which is what a deleted comment answers."""

    def __init__(self, live):
        self.live, self.asked = dict(live), []

    def __call__(self, method, path, *, token=None, body=None):
        assert method == "GET" and "/pulls/comments/" in path, path
        comment_id = int(path.split("/pulls/comments/")[1].split("/")[0])
        self.asked.append(comment_id)
        if comment_id not in self.live:
            raise GitHubError("GET failed (404)", status=404)
        up, down = self.live[comment_id]
        return 200, {"items": [{"content": "+1"}] * up + [{"content": "-1"}] * down}


def _token(_repo):
    return "t"


def _moved(db, *, up, down, hung_on_the_repost=False):
    """Round one posts the finding on OLD; round two moves the block: OLD is read, retired and re-posted as NEW.
    `hung_on_the_repost` is round two finding it again, which `_record_inline_ids` hangs on the new comment.
    Answers the two rows' seqs (the second `None` when round two did not find it)."""
    _review(db, "r1", head="h1")
    first = _finding(db, "r1", comment_id=OLD)
    _review(db, "r2", head="h2")
    again = _finding(db, "r2", comment_id=NEW) if hung_on_the_repost else None
    records.retire_comment(db, comment_id=OLD, up=up, down=down, review_id="r2")
    records.repost(db, old_comment_id=OLD, new_comment_id=NEW, review_id="r2")
    return first, again


# --- R1: no reaction a person gave is lost ---------------------------------------------------------------------

def test_a_reaction_read_before_the_delete_is_kept(db):
    """READS: `thumbs.scan_findings` (`findings_awaiting_reaction` → `record_finding_reaction`) and the close-time
    reread (`findings_awaiting_second_reading` → `record_finding_second_reading`). The deleted comment's 2 👍 and
    1 👎 are on the finding's row before the delete, and every later reading of the re-post ADDS to them."""
    _review(db, "r1", head="h1")
    first = _finding(db, "r1", comment_id=OLD)
    _review(db, "r2", head="h2")
    again = _finding(db, "r2", comment_id=NEW)
    records.retire_comment(db, comment_id=OLD, up=2, down=1, review_id="r2")
    assert _reading(db, first) == (2, 1), "the reading taken before the delete is not on the finding's row"

    records.repost(db, old_comment_id=OLD, new_comment_id=NEW, review_id="r2")
    gh = _Reactions({NEW: (1, 0)})
    counts = thumbs.scan_findings(db, token_for=_token, request=gh)
    assert gh.asked == [NEW] and counts["read"] == 1, (gh.asked, counts)
    assert _reading(db, again) == (3, 1), "the re-post's 👍 replaced what the deleted comment carried"
    assert _reading(db, first) == (2, 1), "the moved row lost the deleted comment's reading"

    _close(db)
    gh = _Reactions({NEW: (1, 1)})
    closed = thumbs.scan_findings_second_reading(db, token_for=_token, request=gh)
    assert sorted(gh.asked) == [NEW, NEW] and closed["read"] == 2, (gh.asked, closed)
    assert _reading(db, first) == _reading(db, again) == (3, 2), "the close-time reading lost the deleted comment's"


def test_a_comment_the_final_reading_could_not_read_keeps_what_the_timer_last_wrote(db):
    """A read that failed just before the delete is not a reading of nothing (`None` is never `0`): the row keeps
    what the thumbs timer wrote, and that is what the re-post carries."""
    _review(db, "r1", head="h1")
    first = _finding(db, "r1", comment_id=OLD)
    records.record_finding_reaction(db, first, comment_id=OLD, up=0, down=1)
    _review(db, "r2", head="h2")
    again = _finding(db, "r2", comment_id=NEW)
    records.retire_comment(db, comment_id=OLD, up=None, down=None, review_id="r2")
    assert _reading(db, first) == (0, 1)
    records.repost(db, old_comment_id=OLD, new_comment_id=NEW, review_id="r2")

    thumbs.scan_findings(db, token_for=_token, request=_Reactions({NEW: (0, 0)}))
    assert _reading(db, again) == (0, 1), "the 👎 the timer had read went with the comment"


def test_a_finding_moved_twice_carries_both_deleted_comments(db):
    """Every round with something new moves the block, so a finding open for three rounds has had three comments.
    Each deleted comment's entry is its WHOLE reading as it went — its own count plus what it carried — so the
    third comment's reading adds both earlier ones, once each."""
    third = NEW + 1
    _review(db, "r1", head="h1")
    first = _finding(db, "r1", comment_id=OLD)
    _review(db, "r2", head="h2")
    records.retire_comment(db, comment_id=OLD, up=1, down=0, review_id="r2")
    records.repost(db, old_comment_id=OLD, new_comment_id=NEW, review_id="r2")
    _review(db, "r3", head="h3")
    records.retire_comment(db, comment_id=NEW, up=0, down=1, review_id="r3")
    assert _reading(db, first) == (1, 1), "the second comment's reading dropped the first's"
    records.repost(db, old_comment_id=NEW, new_comment_id=third, review_id="r3")

    _close(db)
    thumbs.scan_findings_second_reading(db, token_for=_token, request=_Reactions({third: (1, 0)}))
    assert _reading(db, first) == (2, 1), "a comment's reading counted an earlier one twice, or not at all"


@pytest.mark.parametrize("up,down", [(None, 0), (0, None)])
def test_half_a_reading_is_refused(db, up, down):
    _review(db, "r1", head="h1")
    _finding(db, "r1", comment_id=OLD)
    with pytest.raises(TypeError) as caught:
        records.retire_comment(db, comment_id=OLD, up=up, down=down, review_id="r1")
    assert "both" in str(caught.value), str(caught.value)


def test_a_deleted_comment_is_never_read_again(db):
    """READS: `findings_awaiting_reaction`, `findings_awaiting_second_reading` (through both thumbs passes) and
    `inline_findings_before`. Three comments go with an old block and are not re-posted — one the timer had read,
    one it had not and whose final reading failed — and NOTHING asks about either again, while a comment that
    stayed on the page is asked as always (the positive control)."""
    _review(db, "r1", head="h1")
    read_once = _finding(db, "r1", comment_id=OLD)
    records.record_finding_reaction(db, read_once, comment_id=OLD, up=0, down=1)
    _finding(db, "r1", comment_id=OLD + 10, fp=_OTHER, line=9)
    _finding(db, "r1", comment_id=OLD + 20, fp="cccccccccccc", line=20)
    _review(db, "r2", head="h2")
    records.retire_comment(db, comment_id=OLD, up=0, down=1, review_id="r2")
    records.retire_comment(db, comment_id=OLD + 10, up=None, down=None, review_id="r2")

    earlier = records.inline_findings_before(db, _IID, _REPO, _PR, "h3")
    assert [row[1] for row in earlier] == [OLD + 20], "a deleted comment is handed to `addressed.judge`"

    gh = _Reactions({OLD + 20: (1, 0)})
    thumbs.scan_findings(db, token_for=_token, request=gh)
    _close(db)
    thumbs.scan_findings_second_reading(db, token_for=_token, request=gh)
    assert gh.asked == [OLD + 20, OLD + 20], f"a deleted comment was asked about again: {gh.asked}"
    assert _reading(db, read_once) == (0, 1)
    assert not records.record_finding_reaction(db, read_once, comment_id=OLD, up=5, down=0), (
        "the first pass's writer took a reading on a row asked for the last time")
    assert _reading(db, read_once) == (0, 1)


@pytest.mark.parametrize("old_answers", ["404", "counts"])
def test_a_move_that_commits_after_the_timer_listed_the_row_is_not_undone_by_the_old_comment(db, monkeypatch,
                                                                                            old_answers):
    """The final review's I1. THE TIMER LISTS ITS QUEUE ONCE, at the start of one long transaction, and reaches each
    row later; a move that commits in between deletes the listed comment and puts the row on the re-post. The old
    comment's answer is then about a comment the row no longer names: its 404 stamped the RE-POST read for the last
    time (every reaction on it lost, R1), and its counts landed on the re-post's row on top of what it carries.

    READS: `thumbs.scan_findings` over the queue as it stood before the move (`findings_awaiting_reaction`, taken first
    and handed back as the timer holds it), then `findings_awaiting_second_reading` and the close-time pass."""
    _review(db, "r1", head="h1")
    first = _finding(db, "r1", comment_id=OLD)
    listed = [row for row in records.findings_awaiting_reaction(db, limit=10_000) if row[0] == first]
    assert listed == [(first, _REPO, OLD)], "POSITIVE CONTROL: the timer lists the row by the comment it names now"
    _review(db, "r2", head="h2")
    records.retire_comment(db, comment_id=OLD, up=2, down=1, review_id="r2")
    records.repost(db, old_comment_id=OLD, new_comment_id=NEW, review_id="r2")
    monkeypatch.setattr(records, "findings_awaiting_reaction", lambda conn, limit: listed)

    gh = _Reactions({} if old_answers == "404" else {OLD: (4, 4)})
    counts = thumbs.scan_findings(db, token_for=_token, request=gh)

    assert gh.asked == [OLD] and counts["not_written"] == 1, counts
    assert counts["gone"] == 0 and counts["read"] == 0, f"the old comment's answer was written on the re-post: {counts}"
    assert _reading(db, first) == (2, 1), "the reading the move kept is the row's, not the old comment's late answer"
    assert db.execute("SELECT comment_id, reaction_reread_at FROM findings WHERE seq = %s", (first,)).fetchone() == (
        NEW, None), "the re-post's row is stamped read for the last time"
    _close(db)
    assert [row for row in records.findings_awaiting_second_reading(db, limit=10_000) if row[0] == first] == [
        (first, _REPO, NEW)], "the re-post is asked"
    thumbs.scan_findings_second_reading(db, token_for=_token, request=_Reactions({NEW: (1, 0)}))
    assert _reading(db, first) == (3, 1), "the re-post's 👍 added to what the deleted comment carried, once"


def test_the_writers_take_a_reading_only_for_the_comment_the_row_names(db):
    """The writers' half of the test above, every one the timer uses: a reading or a 404 of a comment the row no
    longer names touches nothing, and the same call naming the row's comment is taken (the positive control)."""
    first, _again = _moved(db, up=0, down=0)
    _close(db)

    assert records.record_finding_gone(db, first, comment_id=OLD) is False
    assert records.record_finding_reaction(db, first, comment_id=OLD, up=5, down=5) is False
    assert records.record_finding_second_reading(db, first, comment_id=OLD, up=5, down=5) is False
    assert _reading(db, first) == (0, 0)
    assert records.record_finding_second_reading(db, first, comment_id=NEW, up=1, down=0) is True
    assert _reading(db, first) == (1, 0)


def test_a_moved_comment_s_id_is_nowhere_in_the_record(db):
    """After the move the old id names no row: every reader keyed on `findings.comment_id` reaches the re-post."""
    _moved(db, up=0, down=0)
    named = {row[0] for row in db.execute("SELECT DISTINCT comment_id FROM findings").fetchall()}
    assert named == {NEW}, named
    assert records.findings_awaiting_reaction(db, limit=10) == [], "the moved row was read already: not asked again"


# --- R2: a finding counts once, however often it is re-posted ---------------------------------------------------

def test_a_reposted_finding_counts_once_in_the_metrics(db):
    """READS: `metrics.totals` (`found`, `published`, and the finding thumbs through `one_vote_per_comment_sql`) and
    `one_row_per_comment_sql`, the unit a thumb lands on. A finding shown in round one, found again in round two on
    its standing comment, moved in round three and found again in round four on the re-post: one comment, one vote."""
    _review(db, "r1", head="h1")
    first = _finding(db, "r1", comment_id=OLD)
    records.record_finding_reaction(db, first, comment_id=OLD, up=0, down=1)
    _review(db, "r2", head="h2")
    _finding(db, "r2", comment_id=OLD)
    before = metrics.totals(db, installation_id=_IID)

    _review(db, "r3", head="h3")
    records.retire_comment(db, comment_id=OLD, up=0, down=1, review_id="r3")
    records.repost(db, old_comment_id=OLD, new_comment_id=NEW, review_id="r3")
    _review(db, "r4", head="h4")
    _finding(db, "r4", comment_id=NEW)
    thumbs.scan_findings(db, token_for=_token, request=_Reactions({NEW: (0, 0)}))

    after = metrics.totals(db, installation_id=_IID)
    assert (before["finding_up"], before["finding_down"]) == (0, 1)
    assert (after["finding_up"], after["finding_down"]) == (0, 1), "one 👎 is counted twice after the move"
    assert after["found"] - before["found"] == 1 and after["published"] - before["published"] == 1, (
        "round four's own row is the only one added: the move itself adds no finding")
    units = db.execute("SELECT count(*) FROM (" + records.one_row_per_comment_sql(" AND r.installation_id = %s")
                       + ") d", (_IID,)).fetchone()[0]
    assert units == 1, f"one finding is {units} comments in the record"
    votes = db.execute(records.one_vote_per_comment_sql(" AND r.installation_id = %s"), (_IID,)).fetchall()
    assert [(lens, int(up), int(down)) for lens, up, down in votes] == [(_LENS, 0, 1)]


# --- R3: a 👎 keeps holding --------------------------------------------------------------------------------------

def _diag(fp=_FP):
    return {"message": f"a claim\n\n<!-- diffox:f={fp} -->", "severity": "ERROR", "code": {"value": _LENS},
            "location": {"path": "a.py", "range": {"start": {"line": 3}}}}


def _target(pr):
    return ReviewTarget(installation_id=_IID, repo=_REPO, pr=pr, head_sha="new")


def _reader(monkeypatch, live):
    """`handler.read_one_finding`, answering from `live` and recording what was asked; an id not in `live` is one
    GitHub would not read (`thumbs._read`'s `None`)."""
    asked: list = []

    def read(repo, comment_id, *, token, request=None):
        asked.append(comment_id)
        return {"up": live[comment_id][0], "down": live[comment_id][1]} if comment_id in live else None

    monkeypatch.setattr(handler, "read_one_finding", read)
    return asked


def test_a_thumbs_down_on_the_first_post_still_holds_after_a_move(db, monkeypatch):
    """READS: `inline_findings_before` → `_turned_down(ask=False)` (`handler._still_open`, this pull request's
    table) and `earlier_comments_by_fingerprint` → `_turned_down(ask=True)` (`handler._hold_declined_before`, the
    next pull request). The 👎 was given on the first post and read only as the comment was deleted; the re-post
    has none of its own, and GitHub asked about the re-post says 0/0."""
    _moved(db, up=0, down=1)

    (row,) = records.inline_findings_before(db, _IID, _REPO, _PR, "h3")
    comment_id, up, down = row[1], row[10], row[11]
    assert comment_id == NEW and (up, down) == (0, 1)
    assert handler._turned_down(_REPO, (comment_id, up, down, 0), token="", ask=False), (
        "this pull request's next round lists the finding the reader turned down")

    _review(db, "next", head="n1", pr=13)
    _finding(db, "next")
    asked = _reader(monkeypatch, {NEW: (0, 0)})
    shown, report = handler._hold_declined_before(db, _target(13), "next", [_diag()], None, token="t")
    assert shown == [], "the next pull request posts a finding its first post's reader turned down"
    assert asked == [NEW], f"GitHub must be asked about the comment on the page, and only that one: {asked}"
    assert report["held_by_reactions"] == {
        "count": 1, "earlier": [f"https://github.com/{_REPO}/pull/{_PR}#discussion_r{NEW}"]}


def test_a_thumbs_down_on_the_repost_holds_too(db, monkeypatch):
    """POSITIVE CONTROL for the carried half: the 👎 given on the re-post, read live, holds on its own."""
    _moved(db, up=0, down=0)
    _review(db, "next", head="n1", pr=13)
    _finding(db, "next")
    _reader(monkeypatch, {NEW: (0, 1)})
    shown, _report = handler._hold_declined_before(db, _target(13), "next", [_diag()], None, token="t")
    assert shown == []


def test_a_thumbs_down_whose_comment_went_with_the_old_block_still_holds(db, monkeypatch):
    """A finding turned down goes with the old block and is not re-posted (spec B5.2). Inside one pull request its
    standing comment was what kept a re-found fingerprint off, and that comment is gone — so the record holds it,
    on this pull request and the next, without asking GitHub about a comment it deleted or linking one."""
    _review(db, "r1", head="h1")
    _finding(db, "r1", comment_id=OLD)
    _review(db, "r2", head="h2")
    records.retire_comment(db, comment_id=OLD, up=0, down=1, review_id="r2")

    for rid, pr in (("r3", _PR), ("next", 13)):
        _review(db, rid, head=f"{rid}-head", pr=pr)
        _finding(db, rid)
        asked = _reader(monkeypatch, {})
        shown, report = handler._hold_declined_before(db, _target(pr), rid, [_diag(), _diag(_OTHER)], None,
                                                      token="t")
        assert [d["message"] for d in shown] == [_diag(_OTHER)["message"]], f"posted again on #{pr}"
        assert asked == [], f"a deleted comment was read on #{pr}: {asked}"
        # `here` ON THIS PULL REQUEST ONLY: its own 👎 is said as such (`w.declined_here`).
        here = {"here": 1} if pr == _PR else {}
        assert report["held_by_reactions"] == {"count": 1, "earlier": [], **here}, "a deleted comment is linked"


def test_deleted_comments_spend_none_of_the_live_reads(db, monkeypatch):
    """The hold reads GitHub for at most `_LIVE_READS` comments, newest first. Deleted ones are never read, so
    a pull request whose moves deleted that many newer comments still has its live comment read — here the only
    one whose 👎 the timer has not seen yet."""
    _review(db, "old", head="o1", pr=5)
    for i in range(handler._LIVE_READS):
        _finding(db, "old", comment_id=4000 + i)
    _review(db, "mover", head="o2", pr=5)
    for i in range(handler._LIVE_READS):
        records.retire_comment(db, comment_id=4000 + i, up=0, down=0, review_id="mover")
    _review(db, "live", head="l1", pr=6)
    records.record_finding_reaction(db, _finding(db, "live", comment_id=OLD), comment_id=OLD, up=0, down=0)
    _review(db, "next", head="n1", pr=13)
    _finding(db, "next")
    asked = _reader(monkeypatch, {OLD: (0, 1)})
    shown, _report = handler._hold_declined_before(db, _target(13), "next", [_diag()], None, token="t")
    assert asked == [OLD] and shown == [], f"the live comment was judged by its stale row: asked {asked}"


def test_a_comment_still_on_this_pull_request_is_not_this_rule_s(db, monkeypatch):
    """POSITIVE CONTROL for the test above: inside one pull request a standing comment keeps a re-found
    fingerprint off by itself (`_record_inline_ids`), so the record is asked about deleted comments only."""
    _review(db, "r1", head="h1")
    first = _finding(db, "r1", comment_id=OLD)
    records.record_finding_reaction(db, first, comment_id=OLD, up=0, down=3)
    _review(db, "r3", head="h3")
    _finding(db, "r3")
    asked = _reader(monkeypatch, {OLD: (0, 3)})
    shown, report = handler._hold_declined_before(db, _target(_PR), "r3", [_diag()], None, token="t")
    assert len(shown) == 1 and "held_by_reactions" not in report and asked == []


# --- R4: every link in the table points at a comment that exists ------------------------------------------------

class _Page:
    """The pull request as `addressed.judge` reads it: one thread per comment still on the page, the file
    unchanged at both heads, and each comment's text."""

    def __init__(self, comments):
        self.comments, self.asked = dict(comments), []

    def __call__(self, method, path, *, token=None, body=None):
        self.asked.append(path)
        if path == "/graphql":
            return 200, {"data": {"repository": {"pullRequest": {"reviewThreads": {
                "pageInfo": {"hasNextPage": False, "endCursor": None},
                "nodes": [{"id": f"T_{cid}", "isResolved": False, "comments": {"nodes": [{"databaseId": cid}]}}
                          for cid in self.comments]}}}}}
        if "/contents/" in path:
            import base64  # noqa: PLC0415
            return 200, {"encoding": "base64", "content": base64.b64encode(b"x\ny\nz\nw").decode()}
        if "/pulls/comments/" in path:
            comment_id = int(path.rsplit("/", 1)[1])
            if comment_id not in self.comments:
                raise GitHubError("GET failed (404)", status=404)
            return 200, {"id": comment_id, "body": self.comments[comment_id]}
        raise AssertionError(path)


def test_the_tables_links_point_at_the_new_comment(db):
    """READS: `inline_findings_before` → `addressed.judge` → `handler._still_open` → `summary._earlier_rows`, whose
    row the table links with `_discussion_url` (`#discussion_r…`). One finding moved, one turned down and gone with
    the old block: the table links the re-post and nothing that was deleted."""
    _review(db, "r1", head="h1")
    _finding(db, "r1", comment_id=OLD)
    _finding(db, "r1", comment_id=OLD + 10, fp=_OTHER, line=1)
    _review(db, "r2", head="h2")
    records.retire_comment(db, comment_id=OLD, up=0, down=0, review_id="r2")
    records.repost(db, old_comment_id=OLD, new_comment_id=NEW, review_id="r2")
    records.retire_comment(db, comment_id=OLD + 10, up=0, down=2, review_id="r2")

    page = _Page({NEW: "**A title** the re-post opens with <!-- diffox:f=0123456789ab -->"})
    judged = addressed.judge(db, installation_id=_IID, repo=_REPO, pr=_PR, head_sha="h3", token="t",
                             texts=True, request=page)
    assert [f.comment_id for f in judged.findings] == [NEW], "the judge was handed a comment that was deleted"
    rows = summary._earlier_rows(handler._still_open(judged, _REPO), _REPO, _PR)
    assert [summary._discussion_url(_REPO, _PR, row["comment_id"]) for row in rows] == [
        f"https://github.com/{_REPO}/pull/{_PR}#discussion_r{NEW}"]


# --- the summary's own scan, and the mark of a round published into a block -------------------------------------

def test_the_summary_scan_skips_a_round_published_as_a_block(db):
    """READS: `thumbs.scan` through `reviews_awaiting_reaction`. A block's body is the summary and has no issue
    comment to ask about; the round's placeholder WAS one, and it is deleted when the block is up — so the row
    names neither, and the scan asks only about the summary comment an earlier round published (the control)."""
    _review(db, "issue", head="h0")
    records.record_published(db, "issue", 5151)
    _review(db, "block", head="h1")
    records.record_comment_id(db, "block", 7788)   # the round's own placeholder, deleted with the block up
    records.record_published_in_block(db, "block", block_id=88)

    asked: list = []

    def request(method, path, *, token=None, body=None):
        asked.append(path.partition("?")[0])
        return 200, {"items": []}

    thumbs.scan(db, token_for=_token, request=request)
    assert asked == [f"/repos/{_REPO}/issues/comments/5151/reactions"], asked
    assert records.recorded_comment_id(db, "block") is None, "the deleted placeholder's id is still on the row"


def test_a_summary_comment_the_row_no_longer_names_does_not_stamp_the_one_it_names_now(db, monkeypatch):
    """I1's summary half, one table up: the summary passes list `(review_id, comment_id)` the same way, and a round
    can point its row from its own placeholder to the pull request's living summary (`record_published`) and delete
    the placeholder after the listing. The placeholder's 404 then settled every row naming the LIVING summary
    (`record_review_gone` read the comment off the row), and a comment that stands was never read again."""
    queue = records.reviews_awaiting_reaction
    _review(db, "earlier", head="h0")
    records.record_published(db, "earlier", 5151)            # the pull request's living summary
    _review(db, "later", head="h1")
    records.record_comment_id(db, "later", 7788)             # the later round's placeholder, as the timer lists it
    listed = [row for row in queue(db, limit=10_000) if row[0] == "later"]
    assert listed == [("later", _REPO, 7788)], "POSITIVE CONTROL: listed by its placeholder"
    records.record_published(db, "later", 5151)              # written into the living summary, placeholder deleted
    monkeypatch.setattr(records, "reviews_awaiting_reaction", lambda conn, limit: listed)

    def request(method, path, *, token=None, body=None):
        assert path.startswith(f"/repos/{_REPO}/issues/comments/7788/"), path
        raise GitHubError("gone (404)", status=404)

    counts = thumbs.scan(db, token_for=_token, request=request)

    assert counts["gone"] == 0 and counts["not_written"] == 1, counts
    assert {row[0] for row in queue(db, limit=10_000) if row[0] in ("earlier", "later")} == {"earlier", "later"}, (
        "the living summary is still asked about, by every row that names it")


def test_a_round_published_into_a_block_is_published_to_every_reader_of_the_mark(db):
    """READS: `published_comment` (a redelivery ends there), `head_review` (a command asks whether the commit's
    own review is up), `reviewed_heads(published_only=True)` (the next round's base), `unpublished_reviews_paid_by`
    (the refund) and `living_comment` (which issue comment holds the summary — none: it is in the block)."""
    key = records._ReviewKey(installation_id=_IID, repo=_REPO, pr=_PR, head_sha="h1")
    rid = records.review_id_for_delivery(key)
    _review(db, rid, head="h1")
    records.record_comment_id(db, rid, 7788)
    db.execute("INSERT INTO engine_runs (review_id, installation_id, delivery_id) VALUES (%s, %s, 'd-1')",
               (rid, _IID))
    assert records.unpublished_reviews_paid_by(db, "d-1") == [rid], "POSITIVE CONTROL: not published yet"

    records.record_published_in_block(db, rid, block_id=88)

    assert records.published_comment(db, rid) == 88
    assert records.head_review(db, key).published == 88
    assert records.reviewed_heads(db, installation_id=_IID, repo=_REPO, pr=_PR, published_only=True) == ["h1"]
    assert records.unpublished_reviews_paid_by(db, "d-1") == []
    assert records.living_comment(db, installation_id=_IID, repo=_REPO, pr=_PR, review_id="later") is None, (
        "a review's number is read back as the pull request's summary comment")
    funnel = db.execute("SELECT funnel FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0]
    assert funnel["block"] == 88 and funnel["posted"] is True


def test_a_round_published_into_a_block_needs_its_row(db):
    with pytest.raises(records.ReviewRowMissing):
        records.record_published_in_block(db, "nobody", block_id=88)


def test_a_repost_before_its_comment_was_retired_is_refused(db):
    """The order is the contract: the reading is taken and kept first, then the rows move. Moved first, the old
    comment would name no row when its reading arrived, and the reading would have nowhere to go."""
    _review(db, "r1", head="h1")
    _finding(db, "r1", comment_id=OLD)
    _review(db, "r2", head="h2")
    with pytest.raises(ValueError) as caught:
        records.repost(db, old_comment_id=OLD, new_comment_id=NEW, review_id="r2")
    assert "retire" in str(caught.value), str(caught.value)
    assert {row[0] for row in db.execute("SELECT comment_id FROM findings").fetchall()} == {OLD}


def test_an_engine_rerun_of_the_moving_round_keeps_what_it_deleted(db):
    """READS: `records.complete`, which writes the funnel whole on every engine run of a review id — and a round
    that moved its block without being marked published runs again under the same id (the duplicate guard's own
    path), while GitHub's deletes stand. The reading, what the re-post carries and the deleted mark all survive."""
    _review(db, "r1", head="h1")
    first = _finding(db, "r1", comment_id=OLD)
    _finding(db, "r1", comment_id=OLD + 10, fp=_OTHER, line=9)
    _review(db, "r2", head="h2")
    again = _finding(db, "r2", comment_id=NEW)
    records.retire_comment(db, comment_id=OLD, up=0, down=1, review_id="r2")
    records.repost(db, old_comment_id=OLD, new_comment_id=NEW, review_id="r2")
    records.retire_comment(db, comment_id=OLD + 10, up=0, down=0, review_id="r2")

    records.complete(db, "r2", {"funnel": {"after_corridor": 2, "published": 2}, "dollars": 0.1})

    funnel = db.execute("SELECT funnel FROM reviews WHERE review_id = 'r2'").fetchone()[0]
    assert funnel["published"] == 2, "POSITIVE CONTROL: the engine's new funnel is what was written"
    assert set(funnel[records.RETIRED_COMMENTS]) == {str(OLD), str(OLD + 10)}, funnel
    assert _reading(db, first) == (0, 1)
    thumbs.scan_findings(db, token_for=_token, request=_Reactions({NEW: (0, 0)}))
    assert _reading(db, again) == (0, 1), "the re-post's reading overwrote the 👎 its first post carried"
    assert [row[1] for row in records.inline_findings_before(db, _IID, _REPO, _PR, "h3")] == [NEW], (
        "a deleted comment is handed to `addressed.judge` again")


def test_a_completion_with_nothing_deleted_writes_the_funnel_it_was_handed(db):
    """POSITIVE CONTROL for the test above: no key is added to a funnel that had none to keep."""
    _review(db, "r1", head="h1")
    records.complete(db, "r1", {"funnel": {"after_corridor": 1}, "dollars": 0.1})
    assert db.execute("SELECT funnel FROM reviews WHERE review_id = 'r1'").fetchone()[0] == {"after_corridor": 1}


def test_an_engine_rerun_of_a_round_published_into_a_block_keeps_its_mark(db):
    """READS: `records.complete` over the funnel `record_published_in_block` wrote. The row names no issue comment
    (`comment_id` is NULL for such a round), so `block` and `posted` in its funnel are the whole record that it is
    published — a rerun under the same id (the duplicate guard's path) that replaced the funnel whole read it as
    unpublished again, and a redelivery of the head reviewed it a second time."""
    key = records._ReviewKey(installation_id=_IID, repo=_REPO, pr=_PR, head_sha="h1")
    rid = records.review_id_for_delivery(key)
    _review(db, rid, head="h1")
    records.record_published_in_block(db, rid, block_id=88)
    assert records.published_comment(db, rid) == 88, "POSITIVE CONTROL: the round reads published before the rerun"

    records.complete(db, rid, {"funnel": {"after_corridor": 3, "published": 3}, "dollars": 0.1})

    funnel = db.execute("SELECT funnel FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0]
    assert funnel["published"] == 3, "POSITIVE CONTROL: the engine's new funnel is what was written"
    assert funnel["block"] == 88 and funnel["posted"] is True, funnel
    assert records.published_comment(db, rid) == 88, "the rerun's funnel dropped the mark of a block that is up"
    assert db.execute("SELECT comment_id FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0] is None


def test_the_carried_mark_wins_over_one_the_engine_wrote(db):
    """THE ENGINE WRITES NEITHER KEY TODAY, and this holds what `complete`'s comment says would happen if it did: while
    the row's funnel has a `block`, the carried `block` and `posted` replace what the new funnel brought under either key.
    `posted` is carried only when the old funnel had one, so the engine's own is left alone when it had not."""
    _review(db, "r1", head="h1")
    records.record_published_in_block(db, "r1", block_id=88)

    records.complete(db, "r1", {"funnel": {"block": 5, "posted": False, "after_corridor": 3}, "dollars": 0.1})

    funnel = db.execute("SELECT funnel FROM reviews WHERE review_id = 'r1'").fetchone()[0]
    assert funnel["after_corridor"] == 3, "POSITIVE CONTROL: the engine's new funnel is what was written"
    assert funnel["block"] == 88 and funnel["posted"] is True, funnel

    _review(db, "r2", head="h2")
    db.execute("UPDATE reviews SET funnel = %s::jsonb WHERE review_id = 'r2'", ('{"block": 91}',))
    records.complete(db, "r2", {"funnel": {"block": 5, "posted": False}, "dollars": 0.1})
    kept = db.execute("SELECT funnel FROM reviews WHERE review_id = 'r2'").fetchone()[0]
    assert kept == {"block": 91, "posted": False}, "a `block` with no `posted` carries the block and leaves the rest"


def test_a_completion_over_a_funnel_with_no_block_adds_neither_key(db):
    """CONTROL for the test above: an issue-comment round (`record_published`) names its comment in the column and
    its funnel has no `block`, so the new funnel is written as handed — `posted` is not carried, as before."""
    _review(db, "r1", head="h1")
    records.record_published(db, "r1", 5151)
    records.complete(db, "r1", {"funnel": {"after_corridor": 1}, "dollars": 0.1})
    assert db.execute("SELECT funnel FROM reviews WHERE review_id = 'r1'").fetchone()[0] == {"after_corridor": 1}


def test_the_round_that_moved_the_block_keeps_what_it_deleted(db):
    """The record outlives the process (`CLAUDE.md`): the moving round's funnel names every comment it deleted,
    the reading it carried, and the comment its finding is on now."""
    _moved(db, up=2, down=1)
    funnel = db.execute("SELECT funnel FROM reviews WHERE review_id = 'r2'").fetchone()[0]
    assert funnel["retired_comments"] == {str(OLD): {"up": 2, "down": 1, "reposted_as": NEW}}
