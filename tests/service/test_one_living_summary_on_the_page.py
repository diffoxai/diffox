"""One summary per pull request, ON THE PAGE: what a reader is left with after a second round, and after every way
a second round can go wrong. The real GitHub-facing functions over one in-memory pull request
(`test_two_reviews_of_one_commit_on_the_page.Page`).

D1 OF 2026-10-12 — ONE SUMMARY ISSUE COMMENT, EDITED IN PLACE — IS WHAT THIS FILE PINS, AND THE ONE-REVIEW-BLOCK DESIGN
REVERSES IT INSIDE `DIFFOX_ONE_BLOCK_REPOS` ONLY (spec 2026-10-20, "What this reverses": B1 moves the summary into
the review block's body). Every round here runs OUTSIDE the switch — `Settings.one_block_repos` defaults to `()`, and
`test_the_living_block_is_found_from_github.py` holds that default — so this is the page of every repository the
switch does not name, and of a pull request inside it until its first round with findings (B1, B8). What the page is
INSIDE the switch is not repeated here: `tests/service/test_one_block_on_the_page.py` (first block, edit, move, and the
refused-edit fallback to this file's issue comment), `tests/service/test_a_pull_request_from_before_the_switch.py`
(B8, the old summary folded under the block) and `tests/service/test_the_block_says_what_is_happening.py` (B3, B6, B7).
"""
from __future__ import annotations

import pytest

from diffox.comment import summary
from diffox.service import records
from diffox.service.github import GitHubError
from diffox.service.handler import HeadMovedDuringReview
from tests.service import test_handler as th
from tests.service import test_two_reviews_of_one_commit_on_the_page as two

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
pytestmark = pytest.mark.usefixtures("_database_gate")

seeded = th.seeded
Page, deliver, H1, H2 = two.Page, two.deliver, two.H1, two.H2
H3 = "3333333333333333333333333333333333333333"


def _first_round(conn, tmp_path, monkeypatch, page):
    two._file_own(conn)
    return deliver(conn, tmp_path / "r1", monkeypatch, page, kind="review", event="pull_request",
                   delivery_id="d1")


def _second_round(conn, tmp_path, monkeypatch, page, *, name="r2", delivery_id="d2", head=H2, **kw):
    two._file_own(conn, head)                            # an upsert: a retry files nothing twice
    return deliver(conn, tmp_path / name, monkeypatch, page, kind="review", event="pull_request",
                   delivery_id=delivery_id, head=head, **kw)


def test_a_second_round_writes_into_the_first_rounds_comment(seeded, tmp_path, monkeypatch, capsys):
    page = Page()
    first = _first_round(seeded, tmp_path, monkeypatch, page)
    assert page.read() == [(first, "LIVE:own@1111")], "POSITIVE CONTROL: one summary after one round"
    assert "summary comment" not in capsys.readouterr().err, "FLOOR: a first round says nothing about a summary comment"
    second = _second_round(seeded, tmp_path, monkeypatch, page)
    assert second == first, "the round names the comment its summary is in"
    assert page.read() == [(first, "LIVE:own@2222")], "one comment, the newest commit's, and no placeholder left"
    assert page.checks(H2)["diffox"][0] == "success"
    assert seeded.execute("SELECT comment_id, funnel->>'posted' FROM reviews WHERE head_sha = %s",
                          (H2,)).fetchone() == (first, "true")
    err = capsys.readouterr().err
    assert f"was written into the pull request's summary comment {first}" in err and "moved into" not in err


def test_a_third_round_writes_into_it_again(seeded, tmp_path, monkeypatch):
    page = Page()
    first = _first_round(seeded, tmp_path, monkeypatch, page)
    _second_round(seeded, tmp_path, monkeypatch, page)
    third = _second_round(seeded, tmp_path, monkeypatch, page, name="r3", delivery_id="d3", head=H3)
    assert third == first and page.read() == [(first, "LIVE:own@3333")]


# --- R1: no ending of a round that did not finish may touch the living summary ------------------------------------

class Boom(RuntimeError):
    pass


def test_a_round_that_dies_leaves_the_living_summary_as_it_was(seeded, tmp_path, monkeypatch):
    page = Page()
    first = _first_round(seeded, tmp_path, monkeypatch, page)
    before = page.text(first)
    work = tmp_path / "r2"
    work.mkdir()
    real = th._runner(work, usage=th._USAGE)

    def _dies(cmd, *, cwd, env, stdin=None, timeout=None):
        if cmd[:2] == ["diffox", "review"]:
            raise Boom()
        return real(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    with pytest.raises(Boom):
        _second_round(seeded, tmp_path, monkeypatch, page, run=_dies)
    assert page.text(first) == before, "the pull request's summary is not this round's failure note"
    kinds = [kind for _id, kind in page.read()]
    assert kinds[0] == "LIVE:own@1111" and len(kinds) == 2 and kinds[1].startswith("other:"), \
        f"the failure is said in the round's own placeholder: {kinds}"


def test_a_round_overtaken_by_a_push_leaves_the_living_summary_as_it_was(seeded, tmp_path, monkeypatch):
    page = Page()
    first = _first_round(seeded, tmp_path, monkeypatch, page)
    before = page.text(first)
    with pytest.raises(HeadMovedDuringReview):                       # `review_delivery` is what turns it into a finish
        _second_round(seeded, tmp_path, monkeypatch, page, moved_to=H3)
    assert page.text(first) == before
    kinds = [kind for _id, kind in page.read()]
    assert kinds[0] == "LIVE:own@1111" and len(kinds) == 2 and kinds[1].startswith("other:"), kinds


def test_a_round_whose_summary_github_refused_writes_it_once_on_the_retry(seeded, tmp_path, monkeypatch):
    page = Page()
    first = _first_round(seeded, tmp_path, monkeypatch, page)
    before = page.text(first)
    page.fail = two._summary_refused
    with pytest.raises(GitHubError):
        _second_round(seeded, tmp_path, monkeypatch, page)
    assert page.text(first) == before, "a refused write changed nothing"
    assert len(page.comments) == 2, "POSITIVE CONTROL: the round's placeholder is there, ended as a failure"
    page.fail = None
    again = _second_round(seeded, tmp_path, monkeypatch, page, name="r2b", attempts=2)
    assert again == first and page.read() == [(first, "LIVE:own@2222")], \
        "the retry reuses the row's comment as its placeholder, writes the living summary, and removes it"


def test_a_refused_summary_and_then_a_dead_engine_leave_the_living_summary_as_it_was(seeded, tmp_path, monkeypatch):
    """The first attempt gets as far as the write and is refused; the second dies in the engine. The second one's
    failure note goes wherever the ROW says this round's comment is — which must still be its own placeholder."""
    page = Page()
    first = _first_round(seeded, tmp_path, monkeypatch, page)
    before = page.text(first)
    page.fail = two._summary_refused
    with pytest.raises(GitHubError):
        _second_round(seeded, tmp_path, monkeypatch, page)
    page.fail = None
    work = tmp_path / "r2b"
    work.mkdir()
    real = th._runner(work, usage=th._USAGE)

    def _dies(cmd, *, cwd, env, stdin=None, timeout=None):
        if cmd[:2] == ["diffox", "review"]:
            raise Boom()
        return real(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    with pytest.raises(Boom):
        _second_round(seeded, tmp_path, monkeypatch, page, name="r2b", attempts=2, run=_dies)
    assert page.text(first) == before, "two failed attempts later, the pull request's summary is still its summary"
    assert page.kind(page.comments[0]) == "LIVE:own@1111"


# --- R2: every refusal is today's page ---------------------------------------------------------------------------

def test_a_living_comment_that_is_gone_leaves_the_round_its_own_placeholder(seeded, tmp_path, monkeypatch,
                                                                            capsys):
    page = Page()
    first = _first_round(seeded, tmp_path, monkeypatch, page)
    page.comments = [c for c in page.comments if c["id"] != first]          # a maintainer deleted it
    assert first not in [c["id"] for c in page.comments], "POSITIVE CONTROL: the comment is gone"
    second = _second_round(seeded, tmp_path, monkeypatch, page)
    assert second != first and page.read() == [(second, "LIVE:own@2222")]
    assert "did not confirm it" in capsys.readouterr().err


def test_a_refused_write_into_it_is_todays_page(seeded, tmp_path, monkeypatch, capsys):
    page = Page()
    first = _first_round(seeded, tmp_path, monkeypatch, page)

    refused = []

    def living_refused(method, path, body):
        if method == "PATCH" and path.endswith(f"/issues/comments/{first}") \
                and summary.SUPERSEDED_MARKER not in body["body"]:
            refused.append(path)
            raise GitHubError("failed (502)", status=502)

    page.fail = living_refused
    second = _second_round(seeded, tmp_path, monkeypatch, page)
    assert refused, "POSITIVE CONTROL: the write into the living comment was attempted and refused"
    assert second != first
    assert page.read() == [(first, f"folded:own@1111->{second}"), (second, "LIVE:own@2222")]
    assert f"summary comment {first} did not take the write" in capsys.readouterr().err


def test_a_refused_delete_leaves_todays_page(seeded, tmp_path, monkeypatch, capsys):
    page = Page()
    first = _first_round(seeded, tmp_path, monkeypatch, page)

    refused = []

    def delete_refused(method, path, body):
        if method == "DELETE" and "/issues/comments/" in path:
            refused.append(path)
            raise GitHubError("failed (403)", status=403)

    page.fail = delete_refused
    second = _second_round(seeded, tmp_path, monkeypatch, page)
    assert refused, "POSITIVE CONTROL: the delete of the placeholder was attempted and refused"
    assert second != first
    kinds = dict(page.read())
    assert kinds[second] == "LIVE:own@2222" and kinds[first] == f"folded:own@2222->{second}", page.read()
    assert "placeholder" not in kinds.values(), "nothing is left saying `Reviewing…`"
    assert f"then moved into this round's own comment {second}" in capsys.readouterr().err


def test_a_page_the_previous_version_wrote_is_continued_from_its_live_summary(seeded, tmp_path, monkeypatch):
    """Two rounds as the previous version left them: a stub above one live summary."""
    page = Page()
    first = _first_round(seeded, tmp_path, monkeypatch, page)
    stub = {"id": 900, "user": {"id": two.BOT},
            "body": summary.superseded_body(page.text(first), lang="en", url=None)}
    page.comments.insert(0, stub)
    _second_round(seeded, tmp_path, monkeypatch, page)
    assert page.read() == [(900, "folded:own@1111"), (first, "LIVE:own@2222")], "the stub is as it was"


# --- R5: a retry that finds its summary already written ------------------------------------------------------------

def test_a_retry_after_the_summary_was_written_removes_its_placeholder(seeded, admin, tmp_path, monkeypatch):
    """The process died after the living summary was written and before its commit: the row is gone with the
    transaction, the page is not. The retry posts a placeholder, runs, and its duplicate check finds the summary."""
    page = Page()
    first = _first_round(seeded, tmp_path, monkeypatch, page)
    seeded.commit()
    _second_round(seeded, tmp_path, monkeypatch, page)
    seeded.rollback()                                                        # the second round never committed
    assert page.read() == [(first, "LIVE:own@2222")], "POSITIVE CONTROL: what it wrote is still on the page"
    try:
        again = _second_round(seeded, tmp_path, monkeypatch, page, name="r2b", attempts=2)
        assert again == first
        assert page.read() == [(first, "LIVE:own@2222")], "written once, and no `Reviewing…` left under it"
    finally:
        seeded.rollback()
        seeded.execute("DELETE FROM reviews WHERE installation_id = 7")
        seeded.commit()
        admin.execute("DELETE FROM engine_runs WHERE installation_id = 7")


# --- R4: the hold is taken before the comment is read ---------------------------------------------------------------

#: THIS PULL REQUEST'S OWN KEY, and not every advisory lock in the database: by the time a round reads the living
#: comment its settlement already holds one of its own (the ledger's, two-int form), so a count of all of them is 2
#: with the hold and 1 without it. `hold_pull_request` takes the single-bigint key `hashtextextended(<pr>, 0)`, which
#: `pg_locks` shows as the high and low 32 bits of it (`objsubid = 1`).
_HOLDS = ("SELECT count(*) FROM pg_locks, (SELECT hashtextextended('7/acme/widgets#12', 0) AS k) AS key"
          " WHERE locktype = 'advisory' AND granted AND objsubid = 1"
          " AND classid::bigint = (key.k >> 32) & 4294967295 AND objid::bigint = key.k & 4294967295"
          " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())")


def test_the_pull_request_is_held_when_the_living_comment_is_read(seeded, admin, tmp_path, monkeypatch):
    page = Page()
    first = _first_round(seeded, tmp_path, monkeypatch, page)
    seeded.commit()                                    # the first round's claim ends, and its hold with it
    seen = []

    def at_the_read(method, path, body):
        if method == "GET" and path.endswith(f"/issues/comments/{first}"):
            seen.append(admin.execute(_HOLDS).fetchone()[0])

    try:
        assert admin.execute(_HOLDS).fetchone()[0] == 0, "FLOOR: nothing is held between two rounds"
        page.fail = at_the_read
        _second_round(seeded, tmp_path, monkeypatch, page)
        assert seen == [1], "the read, and the write that follows it, are inside this round's hold"
    finally:
        seeded.rollback()
        seeded.execute("DELETE FROM reviews WHERE installation_id = 7")
        seeded.commit()
        admin.execute("DELETE FROM engine_runs WHERE installation_id = 7")


def test_a_round_that_waits_too_long_for_the_hold_keeps_its_own_comment(seeded, admin, another_connection,
                                                                        tmp_path, monkeypatch, capsys):
    """Another review of the pull request is in its tail, holding the summary. This round waits the bound and
    then publishes the way every round did before there was one summary — and the journal says why."""
    page = Page()
    first = _first_round(seeded, tmp_path, monkeypatch, page)
    seeded.commit()
    monkeypatch.setattr(records, "RESERVE_LOCK_TIMEOUT_MS", 300)
    holder = another_connection()
    try:
        records.hold_pull_request(holder, installation_id=7, repo="acme/widgets", pr=12)
        second = _second_round(seeded, tmp_path, monkeypatch, page)
        assert second != first, "it did not write into the comment somebody else was deciding about"
        assert page.read() == [(first, f"folded:own@1111->{second}"), (second, "LIVE:own@2222")]
        assert "held its summary past the wait" in capsys.readouterr().err
    finally:
        holder.rollback()
        seeded.rollback()
        seeded.execute("DELETE FROM reviews WHERE installation_id = 7")
        seeded.commit()
        admin.execute("DELETE FROM engine_runs WHERE installation_id = 7")
