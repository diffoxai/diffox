# tests/service/test_thumbs.py
"""The hosted half of the promise the review comment makes.

`comment/summary` ends every review with "React with 👍 or 👎 — we read it". It was used
by BOTH transports, and on the Actions path a CI outcome collector was the reader until
that path retired on 2026-09-13; this module is the reader that remains.
The hosted worker runs from a wheel that collector is not in, so until this module the service
printed that sentence and had no way to keep it — `post_review` returned the comment id
and `handler` discarded it, so nothing could even name the comment to ask about.

THE THREE STATES ARE THE POINT. `comment_id NULL` is "nothing was posted"; counts NULL
with an id is "posted, nobody has looked"; counts as integers is "looked, and this is
what was there, zero included". A scan that wrote 0 on a failed read would put "nobody
reacted" in the record for a comment it never managed to ask about.

No network: `request` is injected, and `tests/service/conftest.py` refuses `urlopen` for
the package anyway.

THE SUMMARY ENDPOINT (`scan`, `scan_second_reading`: `/issues/comments/{id}/reactions`) IS WHAT THE ONE-REVIEW-BLOCK
DESIGN CHANGES (spec 2026-10-20, R1 and the note under "What the record must keep true"), INSIDE `DIFFOX_ONE_BLOCK_REPOS`
ONLY. A round published into a block has no issue comment — the summary is the review's body, which has no reactions
to read, and the 👍/👎 question was removed on 2026-10-08 — and a block round deletes the summary comments earlier
rounds wrote, so a 404 on one is final. Every row these tests file is a round published as before the switch, and
its assertions stand. The fourth ending a pass now has, `gone`, appears in each count below; what it means is pinned
where the block is: `tests/service/test_one_block_on_the_page.py` (a 404 on a summary or a finding's comment is asked
nothing more) and `tests/service/test_a_moved_finding_keeps_its_reactions.py` (the summary scan skips a block round's row).
"""
from __future__ import annotations

import pytest

from diffox.service import records, thumbs
from diffox.service.github import GitHubError, RateLimited


def _listing(*contents):
    """GitHub's reactions listing, in the shape `github.request` hands back.

    A JSON LIST IS WRAPPED AS `{"items": [...]}` by `service/github.request` — verified
    against that function rather than imagined, because a fixture that agrees with this
    file's idea of the transport proves nothing about the transport.
    """
    return 200, {"items": [{"content": c} for c in contents]}


def test_a_thumbs_up_and_down_are_counted():
    got = thumbs.read_one("o/r", 7, token="t",
                          request=lambda *a, **k: _listing("+1", "+1", "-1"))
    assert got == {"up": 2, "down": 1}


def test_the_other_six_reaction_contents_are_not_thumbs():
    """GitHub serves eight; `f.thumbs` asks for two.

    A `rocket` is enthusiasm and not a verdict. Admitting it would make this column and
    the Actions path's per-finding buckets answer different questions under one name.
    """
    got = thumbs.read_one("o/r", 7, token="t",
                          request=lambda *a, **k: _listing("rocket", "eyes", "heart"))
    assert got == {"up": 0, "down": 0}


def test_nobody_reacted_is_a_measurement_and_not_a_failure():
    got = thumbs.read_one("o/r", 7, token="t", request=lambda *a, **k: (200, {"items": []}))
    assert got == {"up": 0, "down": 0}


def test_an_unread_listing_is_none_counts_and_never_zero():
    """`learn.reaction.thumbs(None)` — the branch `read_one` guards before it ever calls in,
    so no path above reaches it. It was reached only through `summary_reaction`, which left
    with the Actions path on 2026-09-13; a later caller that forgets the guard gets `None`
    here, which is "nobody could look", and not `0`, which is "nobody reacted"."""
    from diffox.learn.reaction import thumbs as counts

    assert counts(None) == {"up": None, "down": None}


@pytest.mark.parametrize("boom", [
    GitHubError("not found", status=404),
    RateLimited("slow down", status=403, retry_after_s=60),
])
def test_an_unreadable_comment_is_none_and_never_zero(boom):
    def request(*a, **k):
        raise boom

    assert thumbs.read_one("o/r", 7, token="t", request=request) is None


def test_it_asks_the_ISSUE_comment_endpoint_not_the_review_comment_one():
    """`post_review` posts to `/issues/{pr}/comments`, so the reactions live there.

    `/pulls/comments/{id}` is a different resource with its own id space. Passing one id
    to the other's path answers 404, which this module turns into "unreadable" — so the
    ask would have read as unanswerable forever, on every review, with nothing in the
    record able to say why. Asserted on the PATH because that is the defect; a test that
    only checked the return value would pass with either endpoint.
    """
    seen = []

    def request(method, path, **kw):
        seen.append((method, path))
        return _listing("+1")

    thumbs.read_one("acme/widgets", 42, token="t", request=request)
    assert seen == [("GET", "/repos/acme/widgets/issues/comments/42/reactions?per_page=100")]
    assert "/pulls/comments/" not in seen[0][1]


def test_scan_records_what_it_read_and_leaves_the_unreadable_alone(monkeypatch):
    """A failed read must not consume the row's one chance to be measured.

    The columns are nullable so a rate limit leaves the review AWAITING a reaction. If
    the scan wrote zeroes on failure the partial index would stop returning it and the
    thumb that arrived an hour later would never be seen — a silent, permanent loss
    dressed as a measurement.
    """
    pending = [("r-read", "o/a", 1), ("r-fail", "o/b", 2)]
    written: list = []

    monkeypatch.setattr(records, "reviews_awaiting_reaction",
                        lambda conn, limit=50: pending)
    monkeypatch.setattr(records, "record_reaction",
                        lambda conn, rid, *, comment_id, up, down: written.append((rid, up, down)) or True)

    def request(method, path, **kw):
        if "/comments/1/" in path:
            return _listing("+1", "-1", "-1")
        raise GitHubError("too many", status=429)

    counts = thumbs.scan(None, token_for=lambda repo: "t", request=request)

    assert written == [("r-read", 1, 2)]
    # `gone` IS EVERY PASS'S FOURTH ENDING SINCE one-review-block Task 5: a 404 on a comment is final.
    assert counts == {"considered": 2, "read": 1, "unreadable": 1, "no_token": 0,
                      "not_written": 0, "gone": 0}


def test_no_token_is_counted(monkeypatch):
    monkeypatch.setattr(records, "reviews_awaiting_reaction",
                        lambda conn, limit=50: [("r-1", "o/gone", 9)])
    asked: list = []
    counts = thumbs.scan(
        None,
        token_for=lambda repo: None,
        request=lambda *a, **k: asked.append(1),
    )
    # `gone` IS EVERY PASS'S FOURTH ENDING SINCE one-review-block Task 5: a 404 on a comment is final.
    assert counts == {"considered": 1, "read": 0, "unreadable": 0, "no_token": 1,
                      "not_written": 0, "gone": 0}
    assert asked == [], "a request was made for a repo we hold no token for"


# ---- the entry point, which nobody had ever run ------------------------------------
#
# 🔴 `main` SHIPPED TO PRODUCTION BROKEN THREE WAYS AND EVERY TEST ABOVE WAS GREEN. It
# carried `# pragma: no cover - the entry point, exercised by hand`, and the first hand
# to run it was the box: `TokenCache.__init__() missing 1 required positional argument:
# 'settings'`, with `connect()` (same missing argument) and `cache.token(...)` (the
# method is `get`, and it answers an `InstallationToken`, not a string) waiting behind
# it. A pragma is a claim about who runs a line. This is the test that makes it true.
#
# WHAT IS FAKED IS THE NETWORK AND NOTHING ELSE. `load`, `TokenCache`, `connect` and the
# real schema are all the production ones, because the defect was in how they are CALLED
# — a test that stubbed the wiring would have been green alongside the outage.


def _settings_for(url):
    """The REAL `Settings`, pointed at the scratch database.

    A hand-written stub is what `tests/service/test_handler.py` records as having drifted
    twice in one day; the frozen dataclass cannot.
    """
    from diffox.service.settings import Settings

    return Settings(database_url=url, webhook_secret="s3cret", app_id="000000",
                    service_tier="standard")


def test_main_calls_its_own_dependencies_correctly(_scratch_database, admin, monkeypatch,
                                                   capsys):
    """One review awaiting a reaction, scanned end to end through `main`.

    The row is written with a repo of this test's own so the slice cannot pick up
    anything another test left; `--limit` stays at the default because the ORDER BY is
    part of what is being run.
    """
    from diffox.service import settings as settings_module
    from diffox.service.appjwt import InstallationToken, TokenCache

    rid = "entrypoint-" + "0" * 29
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, comment_id,"
        " funnel) VALUES (%s, 4242, 'acme/thumbs-entrypoint', 1, 'sha-entrypoint', 900001,"
        " '{}')",
        (rid,))
    try:
        monkeypatch.setattr(settings_module, "load",
                            lambda: _settings_for(_scratch_database))
        # The one thing a test may not do for real: mint a credential.
        monkeypatch.setattr(TokenCache, "get", lambda self, iid, **kw: InstallationToken(
            installation_id=iid, token="ghs_fake", expires_at=9e9))
        monkeypatch.setattr("diffox.service.github.request",
                            lambda *a, **k: (200, {"items": [{"content": "+1"},
                                                             {"content": "+1"},
                                                             {"content": "-1"}]}))

        assert thumbs.main([]) == 0
        assert "read=1" in capsys.readouterr().err

        row = admin.execute(
            "SELECT reaction_up, reaction_down FROM reviews WHERE review_id = %s",
            (rid,)).fetchone()
        assert row == (2, 1), "main ran and the row it scanned was never written"
    finally:
        admin.execute("DELETE FROM reviews WHERE review_id = %s", (rid,))


def test_an_installation_we_can_no_longer_ask_about_is_counted_not_fatal(
        _scratch_database, admin, monkeypatch, capsys):
    """`scan` counts `no_token`, and until `main` was fixed nothing could produce it.

    `token_for` raised instead of answering `None`, so an installation removed since the
    review ran killed the whole scan — in a unit whose own file says it exits 0 when
    GitHub refuses. A gate and the value it selects must search the same set.
    """
    from diffox.service import settings as settings_module
    from diffox.service.appjwt import TokenCache
    from diffox.service.github import GitHubError

    rid = "entrypoint-gone-" + "0" * 24
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, comment_id,"
        " funnel) VALUES (%s, 4243, 'acme/thumbs-gone', 1, 'sha-gone', 900002, '{}')",
        (rid,))
    try:
        monkeypatch.setattr(settings_module, "load",
                            lambda: _settings_for(_scratch_database))

        def _gone(self, iid, **kw):
            raise GitHubError("installation not found", status=404)

        monkeypatch.setattr(TokenCache, "get", _gone)

        assert thumbs.main([]) == 0
        assert "no_token=1" in capsys.readouterr().err
        assert admin.execute(
            "SELECT reaction_up FROM reviews WHERE review_id = %s",
            (rid,)).fetchone()[0] is None, "a row we could not ask about was written"
    finally:
        admin.execute("DELETE FROM reviews WHERE review_id = %s", (rid,))


# --- the per-FINDING half ---------------------------------------------------------
#
# 🔴 THE TWO HALVES ASK DIFFERENT ENDPOINTS AND THE COLUMN NAMES CANNOT SAY SO.
# `reviews.comment_id` is an ISSUE comment; `findings.comment_id` is a PULL REVIEW
# comment. Separate resources, separate id spaces, and an id handed to the other's path
# answers 404 — recorded as "unreadable" forever, on every row, with nothing able to say
# why. So the path is not a flag: each reader names its own resource, and these tests
# assert the PATH rather than the return value, which would pass with either endpoint.

def test_a_finding_is_asked_at_the_PULL_comment_endpoint():
    seen = []

    def request(method, path, **kw):
        seen.append((method, path))
        return _listing("+1")

    thumbs.read_one_finding("acme/widgets", 42, token="t", request=request)
    assert seen == [("GET", "/repos/acme/widgets/pulls/comments/42/reactions?per_page=100")]
    assert "/issues/comments/" not in seen[0][1]


def test_the_two_readers_do_not_share_a_path():
    # Positive control for the pair. A single reader with a boolean would pass both tests
    # above and still let a caller hand an issue id to the pull path; two readers that
    # name their own resource make that call unwriteable.
    issue, pull = [], []
    thumbs.read_one("o/r", 7, token="t",
                    request=lambda m, p, **k: (issue.append(p), _listing("+1"))[1])
    thumbs.read_one_finding("o/r", 7, token="t",
                            request=lambda m, p, **k: (pull.append(p), _listing("+1"))[1])
    assert issue != pull
    assert "issues" in issue[0] and "pulls" in pull[0]


def test_scan_findings_records_what_it_read_and_leaves_the_unreadable_alone(monkeypatch):
    pending = [(11, "o/a", 1), (12, "o/b", 2)]
    written: list = []

    monkeypatch.setattr(records, "findings_awaiting_reaction",
                        lambda conn, limit=300: pending)
    monkeypatch.setattr(records, "record_finding_reaction",
                        lambda conn, seq, *, comment_id, up, down: written.append((seq, up, down)) or True)

    def request(method, path, **kw):
        if "/comments/1/" in path:
            return _listing("+1", "-1", "-1")
        raise GitHubError("too many", status=429)

    counts = thumbs.scan_findings(None, token_for=lambda repo: "t", request=request)

    assert written == [(11, 1, 2)]
    # `gone` IS THE FINDING PASSES' FOURTH ENDING (one-review-block, Task 5): a 404 on a finding's comment is final.
    assert counts == {"considered": 2, "read": 1, "unreadable": 1, "no_token": 0,
                      "not_written": 0, "gone": 0}


def test_scan_findings_asks_the_findings_query_and_not_the_reviews_one(monkeypatch):
    # 🔴 A GATE AND THE VALUE IT SELECTS MUST SEARCH THE SAME SET. A findings scan reading
    # `reviews_awaiting_reaction` would hand ISSUE comment ids to the PULL endpoint — 404
    # on every row, recorded as unreadable, forever.
    monkeypatch.setattr(records, "reviews_awaiting_reaction",
                        lambda conn, limit=50: [("r-1", "o/a", 999)])
    monkeypatch.setattr(records, "findings_awaiting_reaction",
                        lambda conn, limit=300: [(11, "o/a", 1)])
    monkeypatch.setattr(records, "record_finding_reaction",
                        lambda conn, seq, *, comment_id, up, down: True)
    seen = []
    thumbs.scan_findings(None, token_for=lambda repo: "t",
                         request=lambda m, p, **k: (seen.append(p), _listing("+1"))[1])
    assert "/comments/1/" in seen[0] and "999" not in seen[0]


def test_main_scans_the_findings_too_and_the_row_is_written(_scratch_database, admin,
                                                            monkeypatch, capsys):
    """One FINDING awaiting a reaction, scanned end to end through `main`.

    🔴 END TO END AND NOT STUBBED, for this function's own recorded reason: `main` shipped
    to production with three argument errors behind a `# pragma: no cover - exercised by
    hand` that nobody had exercised. A second scan wired into the same entry point is a
    second chance to make that mistake, and the only defence that has ever worked here is
    running it against a real database.
    """
    from diffox.service import settings as settings_module
    from diffox.service.appjwt import InstallationToken, TokenCache

    rid = "findingscan-" + "0" * 28
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES (%s, 4243, 'acme/finding-entrypoint', 1, 'sha-findingscan', '{}')", (rid,))
    admin.execute(
        "INSERT INTO findings (fingerprint, review_id, file, published, comment_id) "
        "VALUES ('eeeeeeeeeeee', %s, 'src/a.py', true, 900002)", (rid,))
    try:
        monkeypatch.setattr(settings_module, "load",
                            lambda: _settings_for(_scratch_database))
        monkeypatch.setattr(TokenCache, "get", lambda self, iid, **kw: InstallationToken(
            installation_id=iid, token="ghs_fake", expires_at=9e9))
        seen: list = []

        def _request(method, path, **kw):
            seen.append(path)
            return (200, {"items": [{"content": "+1"}, {"content": "-1"},
                                    {"content": "-1"}]})

        monkeypatch.setattr("diffox.service.github.request", _request)

        assert thumbs.main([]) == 0
        err = capsys.readouterr().err
        assert "findings" in err, err

        row = admin.execute(
            "SELECT reaction_up, reaction_down FROM findings WHERE review_id = %s",
            (rid,)).fetchone()
        assert row == (1, 2), "main ran and the finding it scanned was never written"
        # The PULL endpoint, because the id came from `findings`.
        assert any("/pulls/comments/900002/" in p for p in seen), seen
    finally:
        admin.execute("DELETE FROM reviews WHERE review_id = %s", (rid,))


# --- the second reading, when the pull request closes ------------------------------
#
# Measured 2026-09-21 (a research note on late thumbs): a third of the human
# thumbs on this repository's own comments arrived after the first tick, and nothing ever
# read them. A comment read once is asked ONE more time after its pull request closes.

def test_the_second_reading_asks_the_ISSUE_endpoint_through_its_OWN_writer(monkeypatch):
    """The same comment as `scan`, the same endpoint, and a different writer — the first
    reading's writer never stamps the row, so a second reading through it would repeat
    forever. The writer is stubbed here to see which one is called; that the real one
    stamps the column is proven against the schema by `..._MOVE_THE_DIAL` below."""
    monkeypatch.setattr(records, "reviews_awaiting_second_reading",
                        lambda conn, limit=50: [("r-closed", "o/a", 1), ("r-fail", "o/b", 2)])
    written: list = []
    monkeypatch.setattr(records, "record_second_reading",
                        lambda conn, rid, *, comment_id, up, down: written.append((rid, up, down)) or True)
    monkeypatch.setattr(records, "record_reaction",
                        lambda *a, **k: pytest.fail("the FIRST reading's writer was used"))
    seen: list = []

    def request(method, path, **kw):
        seen.append(path)
        if "/comments/1/" in path:
            return _listing("+1", "-1", "-1")
        raise GitHubError("too many", status=429)

    counts = thumbs.scan_second_reading(None, token_for=lambda repo: "t", request=request)

    assert written == [("r-closed", 1, 2)]
    # `gone` IS EVERY PASS'S FOURTH ENDING SINCE one-review-block Task 5: a 404 on a comment is final.
    assert counts == {"considered": 2, "read": 1, "unreadable": 1, "no_token": 0,
                      "not_written": 0, "gone": 0}
    assert seen and all("/issues/comments/" in p for p in seen), seen


def test_the_findings_second_reading_asks_the_PULL_endpoint(monkeypatch):
    monkeypatch.setattr(records, "findings_awaiting_second_reading",
                        lambda conn, limit=300: [(11, "o/a", 1)])
    written: list = []
    monkeypatch.setattr(records, "record_finding_second_reading",
                        lambda conn, seq, *, comment_id, up, down: written.append((seq, up, down)) or True)
    monkeypatch.setattr(records, "record_finding_reaction",
                        lambda *a, **k: pytest.fail("the FIRST reading's writer was used"))
    seen: list = []
    thumbs.scan_findings_second_reading(
        None, token_for=lambda repo: "t",
        request=lambda m, p, **k: (seen.append(p), _listing("-1"))[1])
    assert written == [(11, 0, 1)]
    assert "/pulls/comments/1/" in seen[0], seen


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)


def test_only_a_CLOSED_pull_request_read_ONCE_is_asked_again(_scratch_database, admin):
    """The query against the real schema. An open pull request waits for its close; a
    comment never read belongs to the first pass; a comment read twice is finished. The
    call is scoped to this test's own rows — the table is shared — with a limit no other
    test's rows can crowd out."""
    now = _now()
    cases = {  # review_id: (comment_id, reaction_up, closed_at, reaction_reread_at)
        "second-closed-" + "0" * 26: (910001, 0, now, None),
        "second-open-" + "0" * 28: (910002, 0, None, None),
        "second-unread-" + "0" * 26: (910003, None, now, None),
        "second-done-" + "0" * 28: (910004, 1, now, now),
    }
    for rid, (cid, up, closed, reread) in cases.items():
        admin.execute(
            "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, comment_id,"
            " funnel, reaction_up, reaction_down, closed_at, reaction_reread_at)"
            " VALUES (%s, 4250, 'acme/second-reading', %s, %s, %s, '{}', %s, %s, %s, %s)",
            (rid, cid - 910000, f"sha-{cid}", cid, up, up, closed, reread))
    try:
        mine = {r[0] for r in records.reviews_awaiting_second_reading(admin, limit=10_000)
                if r[1] == "acme/second-reading"}
        assert mine == {"second-closed-" + "0" * 26}
    finally:
        admin.execute("DELETE FROM reviews WHERE repo = 'acme/second-reading'")


def test_a_finding_is_asked_again_when_ITS_REVIEWS_pull_request_closes(_scratch_database, admin):
    """`findings` carries no close; the review does, and `record_merge` stamps every review
    row of the pull request, so the finding becomes eligible through the join."""
    rid_closed, rid_open = "second-f-closed-" + "0" * 24, "second-f-open-" + "0" * 26
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, closed_at)"
        " VALUES (%s, 4251, 'acme/second-findings', 1, 'sha-f1', '{}', %s),"
        " (%s, 4251, 'acme/second-findings', 2, 'sha-f2', '{}', NULL)",
        (rid_closed, _now(), rid_open))
    admin.execute(
        "INSERT INTO findings (fingerprint, review_id, file, published, comment_id,"
        " reaction_up, reaction_down, reaction_reread_at) VALUES"
        " ('aaaaaaaaaaa1', %s, 'a.py', true, 920001, 0, 0, NULL),"
        " ('aaaaaaaaaaa2', %s, 'a.py', true, 920002, 0, 0, NULL),"
        " ('aaaaaaaaaaa3', %s, 'a.py', true, 920003, NULL, NULL, NULL),"
        " ('aaaaaaaaaaa4', %s, 'a.py', true, 920004, 1, 1, %s),"
        " ('aaaaaaaaaaa5', %s, 'a.py', true, NULL, 0, 0, NULL)",
        (rid_closed, rid_open, rid_closed, rid_closed, _now(), rid_closed))
    try:
        mine = {r[2] for r in records.findings_awaiting_second_reading(admin, limit=10_000)
                if r[1] == "acme/second-findings"}
        # Only the closed pull request's finding that was read once: not the open one's, not
        # the one never read (the first pass's), not the one read twice, not one with no
        # comment to ask about.
        assert mine == {920001}, mine
    finally:
        admin.execute("DELETE FROM reviews WHERE repo = 'acme/second-findings'")


def test_a_second_reading_that_failed_is_never_written_as_zero(_scratch_database, admin):
    """Refused AND untouched: the rows are eligible, so a writer that wrote 0/0 and the
    stamp before raising would pass a test that only waited for the `TypeError`."""
    rid = "second-none-" + "0" * 28
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, comment_id,"
        " funnel, reaction_up, reaction_down, closed_at)"
        " VALUES (%s, 4253, 'acme/second-none', 1, 'sha-none', 940001, '{}', 2, 1, %s)",
        (rid, _now()))
    seq = admin.execute(
        "INSERT INTO findings (fingerprint, review_id, file, published, comment_id,"
        " reaction_up, reaction_down) VALUES ('ccccccccccc1', %s, 'a.py', true, 940002, 2, 1)"
        " RETURNING seq", (rid,)).fetchone()[0]
    try:
        with pytest.raises(TypeError):
            records.record_second_reading(admin, rid, comment_id=940001, up=None, down=None)
        with pytest.raises(TypeError):
            records.record_finding_second_reading(admin, seq, comment_id=940002, up=None, down=None)
        for table, key, value in (("reviews", "review_id", rid), ("findings", "seq", seq)):
            row = admin.execute(
                f"SELECT reaction_up, reaction_down, reaction_reread_at FROM {table} "
                f"WHERE {key} = %s", (value,)).fetchone()
            assert row == (2, 1, None), f"{table} was written by a reading that failed"
    finally:
        admin.execute("DELETE FROM reviews WHERE review_id = %s", (rid,))


def test_a_reading_the_record_did_not_take_is_NOT_counted_as_read(monkeypatch):
    """A writer answers whether a row took the reading — a row deleted since it was listed,
    or one a concurrent run stamped first, answers False. Counted apart, so `read` never
    reports a reading the record does not hold."""
    monkeypatch.setattr(records, "reviews_awaiting_second_reading",
                        lambda conn, limit=50: [("r-gone", "o/a", 1)])
    monkeypatch.setattr(records, "record_second_reading",
                        lambda conn, rid, *, comment_id, up, down: False)
    counts = thumbs.scan_second_reading(None, token_for=lambda repo: "t",
                                        request=lambda *a, **k: _listing("+1"))
    # `gone` IS EVERY PASS'S FOURTH ENDING SINCE one-review-block Task 5: a 404 on a comment is final.
    assert counts == {"considered": 1, "read": 0, "unreadable": 0, "no_token": 0,
                      "not_written": 1, "gone": 0}


def test_the_writers_take_only_what_their_queues_would_select(_scratch_database, admin):
    """A gate and the value it selects must search the same set. An OPEN pull request's
    row, and a row already read twice, answer False and keep what they had — otherwise a
    direct call could spend an open pull request's one second chance before it closed."""
    now = _now()
    open_rid, done_rid = "second-g-open-" + "0" * 26, "second-g-done-" + "0" * 26
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, comment_id,"
        " funnel, reaction_up, reaction_down, closed_at, reaction_reread_at) VALUES"
        " (%s, 4254, 'acme/second-guard', 1, 'sha-g1', 950001, '{}', 0, 0, NULL, NULL),"
        " (%s, 4254, 'acme/second-guard', 2, 'sha-g2', 950002, '{}', 1, 1, %s, %s)",
        (open_rid, done_rid, now, now))
    open_seq = admin.execute(
        "INSERT INTO findings (fingerprint, review_id, file, published, comment_id,"
        " reaction_up, reaction_down) VALUES ('ddddddddddd1', %s, 'a.py', true, 950003, 0, 0)"
        " RETURNING seq", (open_rid,)).fetchone()[0]
    # Closed, but outside the queue for its OWN reason: no comment to ask about, or never
    # read once. Each condition the queue carries has a row here that only it refuses.
    nocomment_rid, unread_rid = "second-g-nocom-" + "0" * 25, "second-g-unrd-" + "0" * 26
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, comment_id,"
        " funnel, reaction_up, reaction_down, closed_at) VALUES"
        " (%s, 4254, 'acme/second-guard', 3, 'sha-g3', NULL, '{}', 0, 0, %s),"
        " (%s, 4254, 'acme/second-guard', 4, 'sha-g4', 950004, '{}', NULL, NULL, %s)",
        (nocomment_rid, now, unread_rid, now))
    nocomment_seq, unread_seq = [r[0] for r in admin.execute(
        "INSERT INTO findings (fingerprint, review_id, file, published, comment_id,"
        " reaction_up, reaction_down) VALUES"
        " ('ddddddddddd2', %s, 'a.py', true, NULL, 0, 0),"
        " ('ddddddddddd3', %s, 'a.py', true, 950005, NULL, NULL) RETURNING seq",
        (done_rid, done_rid)).fetchall()]
    try:
        assert records.record_second_reading(admin, open_rid, comment_id=950001, up=5, down=5) is False
        assert records.record_second_reading(admin, done_rid, comment_id=950002, up=5, down=5) is False
        assert records.record_second_reading(admin, nocomment_rid, comment_id=950002, up=5, down=5) is False
        assert records.record_second_reading(admin, unread_rid, comment_id=950004, up=5, down=5) is False
        assert records.record_finding_second_reading(admin, open_seq, comment_id=950003, up=5, down=5) is False
        assert records.record_finding_second_reading(admin, nocomment_seq, comment_id=950003, up=5, down=5) is False
        assert records.record_finding_second_reading(admin, unread_seq, comment_id=950005, up=5, down=5) is False
        rows = admin.execute(
            "SELECT review_id, reaction_up, reaction_reread_at IS NOT NULL FROM reviews"
            " WHERE repo = 'acme/second-guard' ORDER BY pr").fetchall()
        assert rows == [(open_rid, 0, False), (done_rid, 1, True),
                        (nocomment_rid, 0, False), (unread_rid, None, False)]
        assert admin.execute("SELECT reaction_up, reaction_reread_at FROM findings WHERE seq = %s",
                             (open_seq,)).fetchone() == (0, None)
        # Positive control: once the pull request closes, the same call is taken.
        admin.execute("UPDATE reviews SET closed_at = %s WHERE review_id = %s", (now, open_rid))
        assert records.record_second_reading(admin, open_rid, comment_id=950001, up=5, down=5) is True
        assert records.record_finding_second_reading(admin, open_seq, comment_id=950003, up=5, down=5) is True
    finally:
        admin.execute("DELETE FROM reviews WHERE repo = 'acme/second-guard'")


def test_main_reads_a_CLOSED_pull_request_again_and_records_the_late_votes(
        _scratch_database, admin, monkeypatch, capsys):
    """🔴 THE WHOLE POINT, END TO END. A finding read once at 0/0, its pull request closed
    since, and three 👎 on it now. The second reading overwrites the counts and stamps the
    row; before this pass those three votes were never read. The dial's step that ran after
    it and quieted the agent left with the dial on 2026-11-06: the timer records the votes,
    writes no standing and says nothing of one."""
    from diffox.service import settings as settings_module
    from diffox.service.appjwt import InstallationToken, TokenCache

    rid = "second-main-" + "0" * 28
    admin.execute("INSERT INTO installations (installation_id, account_login) "
                  "VALUES (4252, 'acme-second-main') ON CONFLICT DO NOTHING")
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, comment_id,"
        " funnel, reaction_up, reaction_down, closed_at)"
        " VALUES (%s, 4252, 'acme/second-main', 1, 'sha-second-main', 930001, '{}', 0, 0, %s)",
        (rid, _now()))
    admin.execute(
        "INSERT INTO findings (fingerprint, review_id, file, published, comment_id, lens,"
        " reaction_up, reaction_down) VALUES ('bbbbbbbbbbb1', %s, 'a.py', true, 930002,"
        " 'Late Vote Agent', 0, 0)", (rid,))
    try:
        monkeypatch.setattr(settings_module, "load",
                            lambda: _settings_for(_scratch_database))
        monkeypatch.setattr(TokenCache, "get", lambda self, iid, **kw: InstallationToken(
            installation_id=iid, token="ghs_fake", expires_at=9e9))
        monkeypatch.setattr("diffox.service.github.request",
                            lambda *a, **k: (200, {"items": [{"content": "-1"}] * 3}))

        assert thumbs.main([]) == 0
        err = capsys.readouterr().err
        assert "reviews-at-close" in err and "findings-at-close" in err, err

        review = admin.execute(
            "SELECT reaction_up, reaction_down, reaction_reread_at IS NOT NULL FROM reviews"
            " WHERE review_id = %s", (rid,)).fetchone()
        finding = admin.execute(
            "SELECT reaction_up, reaction_down, reaction_reread_at IS NOT NULL FROM findings"
            " WHERE review_id = %s", (rid,)).fetchone()
        assert review == (0, 3, True)
        assert finding == (0, 3, True)
        assert admin.execute("SELECT quiet_agents IS NULL, agent_tally IS NULL FROM installations "
                             "WHERE installation_id = 4252").fetchone() == (True, True), "the timer wrote a standing"
        assert "standing" not in err, err
    finally:
        admin.execute("DELETE FROM reviews WHERE review_id = %s", (rid,))
        admin.execute("DELETE FROM installations WHERE installation_id = 4252")


def test_a_comment_first_read_AFTER_its_close_is_read_again_at_the_NEXT_tick_not_seconds_later(
        _scratch_database, admin, monkeypatch, capsys):
    """🔴 THE SAME-RUN TRAP. A pull request
    merged within the hour its comment was posted reaches the timer closed and unread: the
    first pass reads it, and a queue asked AFTER that pass would hand it straight to the
    second — two requests seconds apart, the one second chance spent before a late vote
    could arrive. `main` takes the second queue first, so this tick reads once and the NEXT
    tick reads again, and sees the vote that arrived in between."""
    from diffox.service import settings as settings_module
    from diffox.service.appjwt import InstallationToken, TokenCache

    rid = "second-trap-" + "0" * 28
    admin.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, comment_id,"
        " funnel, closed_at) VALUES (%s, 4255, 'acme/second-trap', 1, 'sha-trap', 960001,"
        " '{}', %s)", (rid, _now()))
    admin.execute(
        "INSERT INTO findings (fingerprint, review_id, file, published, comment_id)"
        " VALUES ('eeeeeeeeeee7', %s, 'a.py', true, 960002)", (rid,))
    votes = [["-1"]]  # what GitHub holds now; the test adds a vote between the ticks

    def _request(method, path, **kw):
        return 200, {"items": [{"content": c} for c in votes[0]]}

    try:
        monkeypatch.setattr(settings_module, "load",
                            lambda: _settings_for(_scratch_database))
        monkeypatch.setattr(TokenCache, "get", lambda self, iid, **kw: InstallationToken(
            installation_id=iid, token="ghs_fake", expires_at=9e9))
        monkeypatch.setattr("diffox.service.github.request", _request)

        def _rows():
            return [admin.execute(
                f"SELECT reaction_down, reaction_reread_at IS NOT NULL FROM {table}"
                " WHERE review_id = %s", (rid,)).fetchone() for table in ("reviews", "findings")]

        assert thumbs.main([]) == 0
        assert _rows() == [(1, False), (1, False)], \
            "the first tick spent the second reading on the comment it had just read"

        votes[0] = ["-1", "-1"]  # a late vote, after the first tick
        assert thumbs.main([]) == 0
        assert _rows() == [(2, True), (2, True)], "the next tick did not read it again"
        capsys.readouterr()
    finally:
        admin.execute("DELETE FROM reviews WHERE review_id = %s", (rid,))
