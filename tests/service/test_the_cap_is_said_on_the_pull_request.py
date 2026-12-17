"""A daily-cap refusal at the front door is said on the pull request, by a worker.

The refusal is decided in the front door's ten seconds, without a token; the status row
and the notice comment need both. So the door queues one `capped_notice` job per pull
request per day, and this is what the worker does with it.
"""
from __future__ import annotations

import json

import pytest

from diffox.comment import i18n
from diffox.service import handler, records
from diffox.service.states import KIND_CAPPED_NOTICE
from tests.service.test_handler import (  # noqa: F401 - `seeded` is a fixture, found by name
    _Delivery, _Settings, _body, seeded,
)

pytestmark = pytest.mark.usefixtures("_database_gate")


class _Tokens:
    def get(self, installation_id):
        return type("T", (), {"token": f"ghs_for_{installation_id}"})()


def _wire(monkeypatch, *, cap=100):
    said: list = []
    monkeypatch.setattr(handler, "_deps", lambda: {"settings": _Settings(daily_review_cap=cap),
                                                   "key": "k", "tokens": _Tokens()})
    monkeypatch.setattr(handler, "_our_mention", lambda deps: "@diffox-ai")
    monkeypatch.setattr(handler, "post_status",
                        lambda target, *, token, description, state="success", target_url=None:
                        said.append(("status", state, description)))
    monkeypatch.setattr(handler, "post_refusal_notice",
                        lambda target, *, token, kind, body: said.append(("notice", kind, body)) or 1)
    return said


def test_the_worker_writes_the_status_and_the_notice_with_the_cap_that_refused(seeded, monkeypatch):  # noqa: F811
    said = _wire(monkeypatch, cap=100)
    # `seeded` files reviews and no installation row: the row is written here, with the
    # installation's OWN cap, so the notice must name 3 and not the deployment's 100.
    # UPSERT: another test in the same database may already have filed installation 7.
    seeded.execute("INSERT INTO installations (installation_id, account_login, status, "
                   "daily_review_cap, lang) VALUES (7, 'acme', 'allowed', 3, 'en') "
                   "ON CONFLICT (installation_id) DO UPDATE SET daily_review_cap = 3, "
                   "lang = 'en', status = 'allowed'")

    got = handler.review_delivery(seeded, _Delivery(kind=KIND_CAPPED_NOTICE))

    assert got is None
    kinds = [e[0] for e in said]
    assert kinds == ["status", "notice"], said
    assert said[0][1] == "success", "a cap is never a failure"
    assert said[0][2] == i18n.t("d.capped", "en", n=3), said[0]
    assert said[1][1] == "capped_day"
    assert "daily cap of 3 reviews" in said[1][2], "the installation's OWN cap, not the deployment's"
    assert "`@diffox-ai review`" not in said[1][2], "a capped notice names no mention: the cap refuses mentions too"
    assert "/console/i/7" in said[1][2]


def test_a_notice_queued_from_a_COMMENT_posts_its_status_to_a_REAL_head(seeded, monkeypatch):  # noqa: F811
    """🔴 THE STATUS WENT TO `/statuses/None` AND THE JOB FAILED FIVE TIMES. An
    `issue_comment` payload carries no head SHA (`identity._EVENT_PATHS`), and on a capped
    day the stored body of the day's first refusal IS such a comment — so `post_status`
    built `/repos/o/r/statuses/None`, GitHub refused, `lost=["status"]` raised
    `WorkerError`, and every attempt rebuilt the same URL: a `failed` row for a job whose
    notice had in fact been posted, and no status for the refusal the customer was owed.
    `review()` has resolved the head since it was written; this branch did not.

    THE REAL `post_status` AND THE REAL `resolved`, over a recording `request`: every
    `_say_capped` test before this one monkeypatched the poster with a lambda that ignores
    the target, so the URL was the one thing none of them could see.
    """
    from diffox.service.comment import post_status as real_post_status

    said = _wire(monkeypatch)
    monkeypatch.setattr(handler, "post_status", real_post_status)
    head = "a1b2c3d4" * 5
    calls: list = []

    def _github(method, path, *, token=None, body=None, accept=None):
        calls.append((method, path))
        if method == "GET" and path == "/repos/acme/widgets/pulls/12":
            return 200, {"head": {"sha": head}, "base": {"ref": "main"}}
        if method == "POST" and "/statuses/" in path:
            return 201, {"id": 1}
        if (method, path) == ("POST", "/graphql"):
            return 200, {"data": {}}   # a list's titles (S2, D1): none, so each row stands on its number
        raise AssertionError((method, path))

    monkeypatch.setattr("diffox.service.github.request", _github)

    got = handler.review_delivery(
        seeded, _Delivery(kind=KIND_CAPPED_NOTICE, event="issue_comment",
                          body=_body("issue_comment")))

    assert got is None, "the job is done: nothing is owed and nothing is retried"
    posted = [path for method, path in calls if method == "POST"]
    assert posted == [f"/repos/acme/widgets/statuses/{head}"], calls
    assert len(head) == 40 and "None" not in posted[0]
    assert [e[0] for e in said] == ["notice"], "the status half went through the real poster"


def test_a_target_with_no_head_costs_the_status_and_not_the_job(seeded, monkeypatch):  # noqa: F811
    """The belt behind the resolve above: a head that is still unknown when `_say_capped`
    runs is a status that CANNOT be posted, and a URL with `None` in it is not an attempt —
    it is a request GitHub was always going to refuse. Not owed, so not `lost`: the notice
    is what the customer is told, and the job finishes."""
    said = _wire(monkeypatch)
    monkeypatch.setattr(handler, "post_status",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("a status with no head must not be attempted")))
    from diffox.service.identity import ReviewTarget

    handler._say_capped(seeded,
                        ReviewTarget(installation_id=7, repo="acme/widgets", pr=12,
                                     head_sha=None),
                        token="t", settings=_Settings(), mention="@diffox-ai",
                        status=handler.post_status, notice=handler.post_refusal_notice)

    assert [e[0] for e in said] == ["notice"]


def test_the_deployment_cap_is_named_when_the_installation_chose_none(seeded, monkeypatch):  # noqa: F811
    said = _wire(monkeypatch, cap=100)
    # The row EXISTS and chose nothing — an UPDATE alone would touch no row on a fresh
    # database and test the missing-row fallback under this test's name instead.
    seeded.execute("INSERT INTO installations (installation_id, account_login, status, "
                   "daily_review_cap, lang) VALUES (7, 'acme', 'allowed', NULL, 'en') "
                   "ON CONFLICT (installation_id) DO UPDATE SET daily_review_cap = NULL, "
                   "lang = 'en', status = 'allowed'")
    assert seeded.execute("SELECT daily_review_cap FROM installations "
                          "WHERE installation_id = 7").fetchone() == (None,)
    handler.review_delivery(seeded, _Delivery(kind=KIND_CAPPED_NOTICE))
    assert said[0][2] == i18n.t("d.capped", "en", n=100)
    assert "daily cap of 100" in said[1][2]


def test_the_notice_speaks_the_installations_language(seeded, monkeypatch):  # noqa: F811
    said = _wire(monkeypatch)
    seeded.execute("INSERT INTO installations (installation_id, account_login, status, lang) "
                   "VALUES (7, 'acme', 'allowed', 'tr') "
                   "ON CONFLICT (installation_id) DO UPDATE SET lang = 'tr', daily_review_cap = NULL")
    handler.review_delivery(seeded, _Delivery(kind=KIND_CAPPED_NOTICE))
    assert said[0][2] == i18n.t("d.capped", "tr", n=100)
    assert i18n.TABLES["tr"]["n.capped_day_title"].split("{n}")[0] in said[1][2]


def test_a_job_that_names_no_pull_request_is_a_worker_error(seeded, monkeypatch):  # noqa: F811
    _wire(monkeypatch)
    from diffox.service.worker import WorkerError
    with pytest.raises(WorkerError):
        handler.review_delivery(seeded, _Delivery(kind=KIND_CAPPED_NOTICE, body=b"{}"))


def test_the_job_writes_no_review_row(seeded, monkeypatch):  # noqa: F811
    _wire(monkeypatch)
    mine = "SELECT count(*) FROM reviews WHERE installation_id = 7 AND repo = 'acme/widgets'"
    before = seeded.execute(mine).fetchone()[0]
    assert before >= 1, "the fixture's own rows: a count over nothing proves nothing"
    handler.review_delivery(seeded, _Delivery(kind=KIND_CAPPED_NOTICE))
    assert seeded.execute(mine).fetchone()[0] == before


def test_the_synthetic_row_is_one_per_pull_request_per_day(seeded):  # noqa: F811
    body = json.dumps({"x": 1}).encode()
    first = records.queue_capped_notice(seeded, 7, event="pull_request", body=body, action="opened",
                                        repo="acme/widgets", pr=12, kind=KIND_CAPPED_NOTICE,
                                        state="pending")
    again = records.queue_capped_notice(seeded, 7, event="pull_request", body=body, action="synchronize",
                                        repo="acme/widgets", pr=12, kind=KIND_CAPPED_NOTICE,
                                        state="pending")
    other = records.queue_capped_notice(seeded, 7, event="pull_request", body=body, action="opened",
                                        repo="acme/widgets", pr=13, kind=KIND_CAPPED_NOTICE,
                                        state="pending")
    assert (first, again, other) == (True, False, True)


def test_the_synthetic_row_rolls_over_with_postgres_day(seeded):  # noqa: F811
    """The id ends in the DATABASE's day, so yesterday's row for the same pull request
    does not block today's — the branch the same-day test above never enters."""
    body = json.dumps({"x": 1}).encode()
    today, yesterday = seeded.execute(
        "SELECT to_char(now(), 'YYYY-MM-DD'), to_char(now() - interval '1 day', 'YYYY-MM-DD')"
    ).fetchone()
    assert today != yesterday
    prefix = "capped:7:acme/widgets:14:"
    seeded.execute(
        "INSERT INTO webhook_deliveries (delivery_id, event, action, kind, body, "
        "  signature_ok, state, installation_id) "
        "VALUES (%s, 'pull_request', 'opened', %s, %s, true, 'done', 7)",
        (prefix + yesterday, KIND_CAPPED_NOTICE, body))

    wrote = records.queue_capped_notice(seeded, 7, event="pull_request", body=body,
                                        action="synchronize", repo="acme/widgets", pr=14,
                                        kind=KIND_CAPPED_NOTICE, state="pending")

    assert wrote is True, "yesterday's row is not today's"
    ids = [r[0] for r in seeded.execute(
        "SELECT delivery_id FROM webhook_deliveries WHERE delivery_id LIKE %s "
        "ORDER BY delivery_id", (prefix + "%",)).fetchall()]
    assert ids == [prefix + yesterday, prefix + today], ids


def test_a_cap_notice_never_reaches_the_review_path(seeded):  # noqa: F811
    """`review()` clones and pays; a label-only job handed to it by mistake is refused
    at the door the verdicts are refused at, not reviewed."""
    from diffox.service.worker import WorkerError
    with pytest.raises(WorkerError, match="capped_notice"):
        handler.review(seeded, _Delivery(kind=KIND_CAPPED_NOTICE), settings=_Settings(),
                       google_api_key="k", token_for=lambda inst: "t")


def test_no_thread_at_all_is_a_lost_notice_that_still_names_the_landed_status(seeded, monkeypatch, capsys):  # noqa: F811
    """Strict `_say_why` raises `WorkerError` for a caller with no thread; the cap job
    must route that through the same accounting as a refusal, not let it escape before
    the status half is named."""
    from diffox.service.worker import WorkerError
    said = _wire(monkeypatch)
    monkeypatch.setattr(handler, "post_refusal_notice", None)
    with pytest.raises(WorkerError) as caught:
        handler.review_delivery(seeded, _Delivery(kind=KIND_CAPPED_NOTICE))
    assert [e[0] for e in said] == ["status"]
    assert "lost: notice (no thread); reached GitHub: status" in str(caught.value), \
        "a wiring fault is not GitHub's weather: the row keeps the difference"
    err = capsys.readouterr().err
    # THE JOURNAL LINE, WITH ITS TARGET — and not only the exception's words inside it:
    # a line that lost its `repo#pr` would still carry "no thread to say".
    assert "diffox: no capped_day notice on acme/widgets#12 — " in err, err
    assert "no thread to say capped_day in" in err


def _refusing(*a, **k):
    from diffox.service.github import GitHubError
    raise GitHubError("POST failed (500)", status=500)


def test_a_github_refusal_is_the_job_failing_not_a_quiet_done(seeded, monkeypatch, capsys):  # noqa: F811
    """Both halves refused: the row must not settle `done`. The day's dedupe would then
    keep the thread silent until tomorrow with nothing on disk saying why."""
    from diffox.service.worker import WorkerError
    _wire(monkeypatch)
    monkeypatch.setattr(handler, "post_status", _refusing)
    monkeypatch.setattr(handler, "post_refusal_notice", _refusing)
    with pytest.raises(WorkerError) as caught:
        handler.review_delivery(seeded, _Delivery(kind=KIND_CAPPED_NOTICE))
    text = str(caught.value)
    assert "lost: status, notice" in text and "reached GitHub" not in text
    # `last_error` IS VETTED TEXT: the exception's own words stay in the journal.
    assert "POST failed" not in text
    assert capsys.readouterr().err.count("POST failed (500)") == 2


def test_a_thread_too_long_to_scan_is_a_notice_not_said(seeded, monkeypatch):  # noqa: F811
    """`post_notice` returns `None` only when it could neither post nor find the marker;
    a strict caller must not count that as told."""
    from diffox.service.comment import _NOTICE_PAGES, post_notice
    from diffox.service.worker import WorkerError
    said = _wire(monkeypatch)
    calls: list = []

    def three_full_pages(method, path, *, token=None, body=None):
        # THE REAL `post_notice`, over a thread of `_NOTICE_PAGES` full pages and no marker:
        # the scan runs out with the last page full and posts nothing. The stub RECORDS a
        # POST rather than asserting on it, so a `post_notice` that posted after an
        # unfinished scan fails the assertions below and not inside the fixture; and each
        # page carries its own ids, so re-fetching page 1 three times cannot pass for three.
        calls.append((method, path))
        if method == "POST":
            return 201, {"id": 999}
        page = int(path.rsplit("page=", 1)[1])
        return 200, {"items": [{"id": page * 1000 + i, "body": "chatter"} for i in range(100)]}

    monkeypatch.setattr(handler, "post_refusal_notice",
                        lambda target, *, token, kind, body:
                        post_notice(target, token=token, kind=kind, body=body,
                                    request=three_full_pages))
    with pytest.raises(WorkerError) as caught:
        handler.review_delivery(seeded, _Delivery(kind=KIND_CAPPED_NOTICE))
    assert [m for m, _ in calls] == ["GET"] * _NOTICE_PAGES, calls
    assert [p.rsplit("page=", 1)[1] for _, p in calls] == \
        [str(n) for n in range(1, _NOTICE_PAGES + 1)], "the scan advances a page per GET"
    assert [e[0] for e in said] == ["status"]
    assert "lost: notice; reached GitHub: status" in str(caught.value)


def test_a_half_that_landed_is_named_in_the_failure(seeded, monkeypatch):  # noqa: F811
    from diffox.service.worker import WorkerError
    said = _wire(monkeypatch)
    monkeypatch.setattr(handler, "post_refusal_notice", _refusing)
    with pytest.raises(WorkerError) as caught:
        handler.review_delivery(seeded, _Delivery(kind=KIND_CAPPED_NOTICE))
    assert [e[0] for e in said] == ["status"], "the status went out before the notice failed"
    assert "lost: notice; reached GitHub: status" in str(caught.value)
