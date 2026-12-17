"""Two reviews of one commit, ON THE PAGE: what a reader of the pull request and of its checks list is left with.

Every other handler-level test hands `handler.review` FAKES for `post`, `existing`, `status` and `supersede`
(`tests/service/test_handler._review`, `_World`). These hand it the REAL ones (`comment.post_review`,
`existing_comment`, `post_status`, `supersede_summaries`, `post_pending`, `react`, …) over one in-memory GitHub,
so a sequence of deliveries leaves a page and a checks list that can be read — the duplicate check reading the
stamps the summary wrote, the living summary read before each write, each review's label landing on its own row.

Written by the whole-branch review of the pull request that built the second review, as probes; the two that
measured a defect (a refused retry) assert what was built to close it.
"""
from __future__ import annotations

import dataclasses
import json
import re
import subprocess

import pytest

from diffox.comment import i18n, summary
from diffox.harness.prepare import EXIT_NOTHING_TO_REVIEW
from diffox.service import comment as comment_module
from diffox.service import handler, records
from diffox.service.github import GitHubError
from diffox.service.records import _ReviewKey, review_id_for_delivery
from diffox.service.states import KIND_MENTION_ULTRA
from tests.service import test_handler as th
from tests.service.test_a_mention_can_name_the_product import BOX, KEY

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
pytestmark = pytest.mark.usefixtures("_database_gate", "operator_key")

seeded = th.seeded
BOT = 99
#: REAL shas: `sha_marker` refuses anything that is not hex, and `th`'s `resolved-sha` would leave every
#: summary UNSTAMPED — the legacy path, not the one under test.
H1 = "1111111111111111111111111111111111111111"
H2 = "2222222222222222222222222222222222222222"


class Page:
    """One pull request on GitHub, as far as this service touches it: the conversation's comments, the
    commit statuses, reactions. `fail` is asked before every call and may raise."""

    def __init__(self):
        self.comments, self.statuses, self.calls, self.next_id = [], [], [], 1000
        self.reactions = {}          # reaction id -> (the path it was left on, its content)
        self.fail = None

    def __call__(self, method, path, *, token, body=None, **_kw):
        self.calls.append((method, path))
        if self.fail is not None:
            self.fail(method, path, body)
        bare = path.split("?")[0]
        page_no = int((re.search(r"[?&]page=(\d+)", path) or [0, "1"])[1])
        if re.fullmatch(r"/repos/[^/]+/[^/]+/issues/\d+/comments", bare):
            if method == "GET":
                return 200, {"items": [dict(c) for c in self.comments] if page_no == 1 else []}
            self.next_id += 1
            self.comments.append({"id": self.next_id, "user": {"id": BOT}, "body": body["body"]})
            return 201, {"id": self.next_id}
        found = re.fullmatch(r"/repos/[^/]+/[^/]+/issues/comments/(\d+)", bare)
        if found and method == "GET":
            for c in self.comments:
                if c["id"] == int(found[1]):
                    return 200, dict(c)
            raise GitHubError(f"GET {bare} failed (404)", status=404)
        if found and method == "DELETE":
            kept = [c for c in self.comments if c["id"] != int(found[1])]
            if len(kept) == len(self.comments):
                raise GitHubError(f"DELETE {bare} failed (404)", status=404)
            self.comments = kept
            return 204, {}
        if found and method == "PATCH":
            for c in self.comments:
                if c["id"] == int(found[1]):
                    c["body"] = body["body"]
                    return 200, {"id": c["id"]}
            raise GitHubError(f"PATCH {bare} failed (404)")
        found = re.fullmatch(r"/repos/[^/]+/[^/]+/statuses/([0-9a-f]+)", bare)
        if found and method == "POST":
            self.statuses.append({"sha": found[1], **body})
            return 201, {}
        if bare.endswith("/reactions") and method == "POST":
            # ONE REACTION PER USER AND CONTENT, as GitHub keeps them: asked again, the same one comes back.
            for rid, left in self.reactions.items():
                if left == (bare, body["content"]):
                    return 200, {"id": rid}
            self.next_id += 1
            self.reactions[self.next_id] = (bare, body["content"])
            return 201, {"id": self.next_id}
        found = re.fullmatch(r"(/repos/[^/]+/[^/]+/issues/\d+/reactions)/(\d+)", bare)
        if found and method == "DELETE":
            if self.reactions.pop(int(found[2]), None) is None:
                raise GitHubError(f"DELETE {bare} failed (404)")
            return 204, {}
        if method == "GET":
            return 200, {"items": []}
        return 200, {}

    # --- what a reader sees ---
    def kind(self, c):
        body = c["body"]
        if comment_module.is_pending(body):
            return "placeholder"
        if comment_module.is_ours(body):
            which = summary.upgrade_of(body) or "own"
            sha = (summary.head_sha_of(body) or "?")[:4]
            folded = summary.SUPERSEDED_MARKER in body
            link = re.search(r"#issuecomment-(\d+)", body) if folded else None
            return f"{'folded' if folded else 'LIVE'}:{which}@{sha}" + (f"->{link[1]}" if link else "")
        return "other:" + body.splitlines()[0][:40]

    def read(self):
        return [(c["id"], self.kind(c)) for c in self.comments]

    def checks(self, sha):
        """The checks list of one commit: the LAST status per context (statuses sharing a context replace)."""
        last = {}
        for s in self.statuses:
            if s["sha"] == sha:
                last[s["context"]] = (s["state"], s["description"])
        return last

    def on_the_pull_request(self):
        """The reactions the bot has left on the pull request itself."""
        return sorted(content for where, content in self.reactions.values()
                      if re.fullmatch(r"/repos/[^/]+/[^/]+/issues/\d+/reactions", where))

    def text(self, comment_id):
        return next(c["body"] for c in self.comments if c["id"] == comment_id)


def _settings(**over):
    return th._Settings(**{"default_arm": BOX, "ultra_selectable": True, **over})


def deliver(conn, work, monkeypatch, page, *, kind, event, delivery_id, head=H1, attempts=1, run=None,
            settings=None, moved_to=None):
    """One delivery through `handler.review` with the REAL GitHub-facing functions over `page`."""
    work.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("diffox.service.github.request", page)
    monkeypatch.setattr("diffox.service.handler.resolved",
                        lambda t, **_: dataclasses.replace(t, head_sha=t.head_sha or head,
                                                           base_ref=t.base_ref or "main"))
    monkeypatch.setattr("diffox.service.handler.moved", lambda t, **_: moved_to)
    body = th._mention_body() if event == "issue_comment" else th._body(event, sha=head)
    return handler.review(
        conn, th._Delivery(event, body=body, attempts=attempts, kind=kind, delivery_id=delivery_id),
        settings=settings or _settings(), google_api_key="AIza-ours", anthropic_api_key=KEY, own_key_for=th.keyed(conn),
        token_for=lambda inst: "ghs_x", mention_for=lambda: "@diffox-ai", workspace=str(work),
        run=run or th._runner(work, usage=th._USAGE), bot_id_for=lambda inst: BOT,
        addressed=th._quiet_addressed, judge=th._quiet_judge)


def _file_own(conn, head=H1):
    """What the front door does for a `pull_request` delivery: the head's own row, queued.

    STAMPED WITH THE CLOCK, because the front door files each head in a transaction of its own and here every row is
    filed on one connection inside one transaction, where `created_at`'s default `now()` is that transaction's start
    for all of them. `reviewed_heads` orders by it, so two heads filed here TIED, and the order the shuffled suite saw
    was the rows' physical order: `[H2, H1]` once a test file was added and the permutation moved (2026-10-06)."""
    key = _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head)
    records.file_review(conn, key)
    conn.execute("UPDATE reviews SET created_at = clock_timestamp() WHERE review_id = %s",
                 (review_id_for_delivery(key),))


def _rows(conn, head=H1):
    return conn.execute(
        "SELECT upgrade, split_part(coalesce(price_version,''),'/',2), comment_id, completed,"
        "       funnel->>'posted', funnel->>'settled' FROM reviews WHERE installation_id = 7 AND head_sha = %s"
        " ORDER BY upgrade NULLS FIRST", (head,)).fetchall()


@pytest.fixture()
def metered(admin):
    """Installation 7 with $20 on it and its own key, COMMITTED — two connections must both see the ledger and the key."""
    th.hold_a_key(admin, 7)
    admin.execute("INSERT INTO balance_events (installation_id, amount_usd, kind) VALUES (7, 20, 'credit')")
    try:
        yield admin
    finally:
        admin.execute("DELETE FROM balance_events WHERE installation_id = 7")
        admin.execute("DELETE FROM engine_runs WHERE installation_id = 7")
        admin.execute("DELETE FROM reviews WHERE installation_id = 7")
        admin.execute("DELETE FROM installations WHERE installation_id = 7")


def _charges(conn):
    """The reviews of installation 7 whose engine ran, each once, in the order each first ran (`engine_runs`). It read the
    ledger's charges until nothing was charged (cleanup 8d of the own-key program); a review that ran is what a charge
    followed."""
    return conn.execute("SELECT review_id, count(*) FROM engine_runs WHERE installation_id = 7"
                        "   GROUP BY review_id ORDER BY min(at)").fetchall()


def _money(conn):
    """Everything the ledger holds for installation 7 beyond its credit: `(kind, amount)`, oldest first."""
    return conn.execute("SELECT kind, amount_usd FROM balance_events WHERE installation_id = 7"
                        "   AND kind <> 'credit' ORDER BY seq").fetchall()


# --- the motivating case, in order --------------------------------------------------------------------------

def test_the_automatic_review_then_the_command(seeded, tmp_path, monkeypatch):
    page = Page()
    _file_own(seeded)
    a = deliver(seeded, tmp_path / "a", monkeypatch, page, kind="review", event="pull_request",
                delivery_id="dA")
    b = deliver(seeded, tmp_path / "b", monkeypatch, page, kind=KIND_MENTION_ULTRA, event="issue_comment",
                delivery_id="dB")
    assert b == a and page.read() == [(a, "LIVE:ultra@1111")]
    checks = page.checks(H1)
    assert set(checks) == {"diffox", "diffox ultra"}
    assert all(state == "success" for state, _ in checks.values()), checks
    assert [(r[0], r[1], r[4]) for r in _rows(seeded)] == [(None, "normal", "true"), ("ultra", "ultra", "true")]


# --- REVIEW FOCUS 1 with two real connections — one review finishes INSIDE the other's engine -----------

def _engine_that_first_runs(work, inner):
    """A `run` for the OUTER delivery: when its engine is asked to review, the INNER delivery runs to its end
    first — on its own connection, so the outer one's writes are uncommitted and invisible to it."""
    real = th._runner(work, usage=th._USAGE)
    state = {"ran": False}

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        if cmd[:2] == ["diffox", "review"] and not state["ran"]:
            state["ran"] = True
            inner()
        return real(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
    return _run


def test_the_command_lands_while_the_automatic_review_runs_and_the_automatic_one_lands_last(
        metered, another_connection, tmp_path, monkeypatch):
    page = Page()
    conn_a, conn_b = another_connection(), another_connection()
    metered.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel)"
                    " VALUES (%s, 7, 'acme/widgets', 12, %s, %s)",
                    (review_id_for_delivery(_ReviewKey(7, "acme/widgets", 12, H1)), H1,
                     json.dumps({"queued": True})))                       # the front door's row, COMMITTED
    ids = {}

    def the_command():
        ids["b"] = deliver(conn_b, tmp_path / "b", monkeypatch, page, kind=KIND_MENTION_ULTRA,
                           event="issue_comment", delivery_id="dB")
        conn_b.commit()                                                    # `queue.release` commits

    ids["a"] = deliver(conn_a, tmp_path / "a", monkeypatch, page, kind="review", event="pull_request",
                       delivery_id="dA", run=_engine_that_first_runs(tmp_path / "a", the_command))
    conn_a.commit()
    assert ids["a"] == ids["b"] and page.read() == [(ids["b"], "LIVE:ultra@1111")], \
        f"the command's summary stands and the commit's own review wrote none: {page.read()}"
    assert "placeholder" not in [k for _, k in page.read()], "and nothing is left saying `Reviewing…`"
    checks = page.checks(H1)
    assert set(checks) == {"diffox", "diffox ultra"} and all(s == "success" for s, _ in checks.values()), checks
    assert len(_charges(metered)) == 2 and len(_rows(metered)) == 2
    own, bought = [metered.execute(
        "SELECT usage->'change_line' FROM reviews WHERE installation_id = 7 AND head_sha = %s"
        " AND upgrade IS NOT DISTINCT FROM %s", (H1, upgrade)).fetchone()[0] for upgrade in (None, "ultra")]
    assert (own["shown"], own["why_not"]) == (False, "stood_down"), \
        f"the commit's own review printed no summary, and its row says so: {own}"
    assert bought["why_not"] != "stood_down", f"POSITIVE CONTROL: the review that did post is not marked: {bought}"


def test_the_automatic_review_lands_while_the_command_runs(metered, another_connection, tmp_path,
                                                              monkeypatch):
    page = Page()
    conn_a, conn_b = another_connection(), another_connection()
    metered.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel)"
                    " VALUES (%s, 7, 'acme/widgets', 12, %s, %s)",
                    (review_id_for_delivery(_ReviewKey(7, "acme/widgets", 12, H1)), H1,
                     json.dumps({"queued": True})))
    ids = {}

    def the_automatic_one():
        ids["a"] = deliver(conn_a, tmp_path / "a", monkeypatch, page, kind="review", event="pull_request",
                           delivery_id="dA")
        conn_a.commit()

    ids["b"] = deliver(conn_b, tmp_path / "b", monkeypatch, page, kind=KIND_MENTION_ULTRA,
                       event="issue_comment", delivery_id="dB",
                       run=_engine_that_first_runs(tmp_path / "b", the_automatic_one))
    conn_b.commit()
    live = [k for _, k in page.read() if k.startswith("LIVE")]
    assert live == ["LIVE:ultra@1111"], page.read()
    assert ids["b"] == ids["a"] and len(page.comments) == 1
    assert "placeholder" not in [k for _, k in page.read()]
    assert len(_charges(metered)) == 2 and len(_rows(metered)) == 2


# --- the command first: a draft, and then "Ready for review" ----------------------------------------------

def _prepare_as_the_real_one_does(work):
    """`th._runner` answers every `prepare` alike; the real one, handed a commit as its own base, finds no
    changes and says so by its exit code (as a recorded run of it showed on 2026-10-06)."""
    real = th._runner(work, usage=th._USAGE)

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        if cmd[:2] == ["diffox", "prepare"] and cmd[cmd.index("--base") + 1] == cmd[cmd.index("--head") + 1]:
            return subprocess.CompletedProcess(cmd, EXIT_NOTHING_TO_REVIEW, "",
                                               "diffox prepare: no changes between the base and the head\n")
        return real(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
    return _run


def test_a_draft_the_command_reviewed_is_not_reviewed_again_when_it_is_made_ready(seeded, tmp_path, monkeypatch):
    """Nothing has reviewed the commit — a draft — and somebody asks for ultra. Then "Ready for review", with
    no new commit: the front door files the commit's own row and queues its review. That review used to read
    the whole pull request again, charge for it, and fold its own summary under ultra's on arrival."""
    seeded.execute("INSERT INTO installations (installation_id, account_login, status)"
                   " VALUES (7, 'acme', 'allowed') ON CONFLICT (installation_id) DO NOTHING")
    seeded.execute("INSERT INTO balance_events (installation_id, amount_usd, kind) VALUES (7, 20, 'credit')")
    page = Page()
    asked = deliver(seeded, tmp_path / "b", monkeypatch, page, kind=KIND_MENTION_ULTRA, event="issue_comment",
                    delivery_id="dB")
    assert page.read() == [(asked, "LIVE:ultra@1111")] and len(_charges(seeded)) == 1, \
        "POSITIVE CONTROL: ultra's review of the commit is on the page, run once"
    _file_own(seeded)
    work = tmp_path / "a"
    work.mkdir()
    assert deliver(seeded, work, monkeypatch, page, kind="review", event="pull_request", delivery_id="dA",
                   run=_prepare_as_the_real_one_does(work)) is None
    assert page.read() == [(asked, "LIVE:ultra@1111")], "one summary, ultra's, standing — nothing folded, nothing added"
    assert len(_charges(seeded)) == 1, "and not run a second time"
    checks = page.checks(H1)
    assert set(checks) == {"diffox", "diffox ultra"}, checks
    assert checks["diffox"] == ("success", i18n.t("d.nothing", "en")), \
        "the commit's own row of the checks list says there was nothing left to read"
    assert [(row[0], row[5]) for row in _rows(seeded)] == [(None, "empty"), ("ultra", None)]


# --- REVIEW FOCUS 5 — the next push ------------------------------------------------------------------------

def test_a_later_push_is_based_at_that_commit_once_and_rewrites_the_one_summary(seeded, tmp_path, monkeypatch):
    page = Page()
    _file_own(seeded)
    a = deliver(seeded, tmp_path / "a", monkeypatch, page, kind="review", event="pull_request",
                delivery_id="dA")
    deliver(seeded, tmp_path / "b", monkeypatch, page, kind=KIND_MENTION_ULTRA, event="issue_comment",
            delivery_id="dB")
    _file_own(seeded, H2)
    cmds = []
    real = th._runner(tmp_path / "c", usage=th._USAGE)

    def _run(cmd, *, cwd, env, stdin=None, timeout=None):
        cmds.append(cmd)
        return real(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    c = deliver(seeded, tmp_path / "c", monkeypatch, page, kind="review", event="pull_request",
                delivery_id="dC", head=H2, run=_run)
    prepare = next(x for x in cmds if x[:2] == ["diffox", "prepare"])
    assert prepare[prepare.index("--base") + 1] == H1
    assert records.reviewed_heads(seeded, installation_id=7, repo="acme/widgets", pr=12) == [H1, H2]
    assert c == a and page.read() == [(a, "LIVE:own@2222")]


# --- the command's review's own retry, with the real duplicate check and the real post --------------------

def test_a_commands_review_whose_post_falls_over_is_published_by_its_retry_into_the_pull_requests_summary(
        seeded, tmp_path, monkeypatch):
    page = Page()
    _file_own(seeded)
    a = deliver(seeded, tmp_path / "a", monkeypatch, page, kind="review", event="pull_request",
                delivery_id="dA")
    before = page.text(a)

    def summary_refused(method, path, body):
        if method in ("PATCH", "POST") and body and comment_module.is_ours(body.get("body", "")) \
                and summary.SUPERSEDED_MARKER not in body["body"]:
            raise GitHubError("failed (502)")

    page.fail = summary_refused
    with pytest.raises(GitHubError):
        deliver(seeded, tmp_path / "b1", monkeypatch, page, kind=KIND_MENTION_ULTRA, event="issue_comment",
                delivery_id="dB")
    assert page.text(a) == before, "the refused attempt left the pull request's summary alone"
    assert page.checks(H1)["diffox"][1] != page.checks(H1)["diffox ultra"][1], \
        "REVIEW FOCUS 4: the failure is said on the second review's own row"
    first_checks = page.checks(H1)["diffox"]
    page.fail = None
    b = deliver(seeded, tmp_path / "b2", monkeypatch, page, kind=KIND_MENTION_ULTRA, event="issue_comment",
                delivery_id="dB", attempts=2)
    assert b == a and page.read() == [(a, "LIVE:ultra@1111")], "one comment for the pull request, and the failure note is gone"
    assert page.checks(H1)["diffox"] == first_checks, "and the first review's row was never touched"


# --- the command refused on a retry: the switch went off between two attempts ------------------------------

def _summary_refused(method, path, body):
    """GitHub answers 502 to a summary — a POST or the PATCH of a placeholder into one — and takes the rest."""
    if method in ("PATCH", "POST") and body and comment_module.is_ours(body.get("body", "")) \
            and summary.SUPERSEDED_MARKER not in body["body"]:
        raise GitHubError("failed (502)")


def test_a_charged_attempt_refused_after_the_switch_went_off_is_given_up_where_a_reader_sees_it(
        seeded, tmp_path, monkeypatch):
    """Attempt 1 of a commanded review runs, is charged by ultra's book and loses its summary to a 502; the box
    stops serving ultra; attempt 2 is refused. The page used to say "A review that does not finish is not
    charged. It is tried again automatically" over a charge nobody gave back, beside a reply that said ultra
    was unavailable."""
    seeded.execute("INSERT INTO installations (installation_id, account_login, status)"
                   " VALUES (7, 'acme', 'allowed') ON CONFLICT (installation_id) DO NOTHING")
    seeded.execute("INSERT INTO balance_events (installation_id, amount_usd, kind) VALUES (7, 20, 'credit')")
    page = Page()
    page.fail = _summary_refused
    with pytest.raises(GitHubError):
        deliver(seeded, tmp_path / "b1", monkeypatch, page, kind=KIND_MENTION_ULTRA, event="issue_comment",
                delivery_id="dB")
    assert _money(seeded) == [] and len(_charges(seeded)) == 1, "POSITIVE CONTROL: attempt 1 ran, and moved no money"
    page.fail = None

    assert deliver(seeded, tmp_path / "b2", monkeypatch, page, kind=KIND_MENTION_ULTRA,
                   event="issue_comment", delivery_id="dB", attempts=2,
                   settings=_settings(ultra_selectable=False)) is None
    assert _money(seeded) == [], f"no review writes a ledger line, nor gives one back: {_money(seeded)}"
    bodies = [c["body"] for c in page.comments]
    assert len(bodies) == 2 and "placeholder" not in [page.kind(c) for c in page.comments], page.read()
    assert i18n.t("d.gave_up_title", "en") in bodies[0] and "charg" not in bodies[0].lower(), \
        "the placeholder says it was given up, and nothing of money (its 'not charged' left with the charge in 8d)"
    assert bodies[1] == i18n.t("x.ultra_unavailable", "en", mention="@diffox-ai"), "and the asker is told why"
    assert page.checks(H1) == {"diffox ultra": ("success", i18n.t("d.failed", "en"))}, \
        "ended on the command's own row of the checks list; the commit's own row was never written"
    assert [(row[0], row[5]) for row in _rows(seeded)] == [("ultra", "already_paid")]


def test_an_attempt_killed_in_the_engine_and_then_refused_ends_its_check_and_says_why(
        seeded, admin, tmp_path, monkeypatch):
    """Attempt 1 dies WITH ITS PROCESS mid-engine: the claim's transaction is gone and with it the row, the
    placeholder's id and the reactions' ids — what it put on GitHub is not, and neither is the engine run it
    reserved on a connection of its own. The box comes back not serving ultra and the re-claimed delivery is
    refused. Its paid ending used to raise on the missing row, on every remaining attempt.

    WHAT IS STILL THERE AFTERWARDS, pinned so that whoever ends it does so on purpose: the killed attempt's
    "Reviewing…" comment. Its id went with the row, as it does for ANY retry after a kill —
    `comment.post_pending` posts a new one and nothing looks for the old."""
    page = Page()
    _file_own(seeded)
    deliver(seeded, tmp_path / "a", monkeypatch, page, kind="review", event="pull_request", delivery_id="dA")
    seeded.commit()                                    # the commit's own review is history
    own_check = page.checks(H1)["diffox"]

    class Killed(BaseException):
        pass

    work = tmp_path / "b"
    work.mkdir()
    real = th._runner(work, usage=th._USAGE)

    def _dies_in_the_engine(cmd, *, cwd, env, stdin=None, timeout=None):
        if cmd[:2] == ["diffox", "review"]:
            raise Killed()
        return real(cmd, cwd=cwd, env=env, stdin=stdin, timeout=timeout)

    try:
        with pytest.raises(Killed):
            deliver(seeded, work, monkeypatch, page, kind=KIND_MENTION_ULTRA, event="issue_comment",
                    delivery_id="dB", run=_dies_in_the_engine)
        seeded.rollback()                              # the process is gone, and its transaction with it
        assert page.checks(H1)["diffox ultra"][0] == "pending", "POSITIVE CONTROL: it left `reviewing…` behind"
        assert [row[0] for row in _rows(seeded)] == [None], "POSITIVE CONTROL: and no row of its own"

        assert deliver(seeded, tmp_path / "b2", monkeypatch, page, kind=KIND_MENTION_ULTRA,
                       event="issue_comment", delivery_id="dB", attempts=2,
                       settings=_settings(ultra_selectable=False)) is None
        assert page.checks(H1) == {"diffox": own_check,
                                   "diffox ultra": ("success", i18n.t("d.failed", "en"))}, \
            "its own row of the checks list is ended, and the commit's own review's is as it was"
        assert [(row[0], row[5]) for row in _rows(seeded)] == [(None, None), ("ultra", "already_paid")], \
            "the run it reserved has a row again, and the row says how it ended"
        kinds = [page.kind(c) for c in page.comments]
        assert kinds[-1].startswith("other:diffox ultra is unavailable"), kinds
        assert kinds.count("placeholder") == 1, "see the docstring: the killed attempt's own placeholder"
    finally:
        seeded.rollback()
        seeded.execute("DELETE FROM reviews WHERE installation_id = 7")
        seeded.commit()
        admin.execute("DELETE FROM engine_runs WHERE installation_id = 7")
