"""A thread of ours a person resolves or opens again redraws the pull request's summary (2026-12-16).

A summary was rewritten only by a round, so a reader who closed a finding they judged out of scope read "1 open finding"
until the next push. So:

* THE FRONT DOOR ROUTES `pull_request_review_thread` (`webhook._thread_route`): resolved or unresolved, on a thread whose
  first comment is the App's bot, by a person — to its own kind, `KIND_REDRAW`, which neither the key hold nor the daily
  cap refuses (`webhook._NOT_REVIEW_WORK`).
* A WORKER ANSWERS IT BEFORE `_deps()` (`handler._redraw_page`): GitHub's own answer about every thread, the summary the
  record names, and `page.regroup` over it — the round's own rows joined to their threads by `records.posted_ids`.
* THE RESOLVE COMMAND QUEUES A REDRAW OF ITS OWN (`records.queue_redraw`), before its line and whatever it resolved:
  GitHub tells nobody about a resolve the App made itself, and a retried command closes nothing.

What `regroup` draws is `tests/comment/test_a_resolved_thread_moves_its_finding.py`'s subject; here it is the oracle.
"""
from __future__ import annotations

import hashlib
import hmac
import json

import pytest

pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.comment import page  # noqa: E402 - after the importorskip, on purpose
from diffox.service import handler, identity, records, webhook  # noqa: E402
from diffox.service.comment import head_sha_of  # noqa: E402
from diffox.service.github import GitHubError  # noqa: E402
from diffox.service.settings import Settings  # noqa: E402
from diffox.service.states import (KIND_REDRAW, KIND_RESOLVE, STATE_CAPPED, STATE_NO_KEY,  # noqa: E402
                                   STATE_NO_TRIGGER, STATE_PENDING)
from diffox.service.worker import WorkerError  # noqa: E402
from tests.comment.test_a_resolved_thread_moves_its_finding import _diag  # noqa: E402
from tests.service.proto_seed import Uncommitted  # noqa: E402
from tests.service.test_work_on_an_own_key_is_free import _hold_a_key  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

HANDLE = "@diffoxai"
#: This file's own installations: a block no other test file names.
IID, DOOR, CAPPED = 97_201, 97_202, 97_203
REPO, PR, SHA = "acme/api", 7, "6" * 40
BOT, SUMMARY = 4_100_100, 9_001
ROOT = "https://diffox.example"


# --- the route ------------------------------------------------------------------------------------------------------

def _user(login: str, kind: str) -> dict:
    return {"login": login, "type": kind}


def _event(*, action: str = "resolved", comments=None, sender: str = "User", iid: int = IID) -> dict:
    """A `pull_request_review_thread` payload as GitHub sends it: the thread with its review comments, REST-shaped, so a
    bot's login carries `[bot]`."""
    if comments is None:
        comments = [{"id": 101, "user": _user("diffoxai[bot]", "Bot")}]
    return {"action": action, "installation": {"id": iid},
            "repository": {"full_name": REPO, "owner": {"login": "acme", "type": "Organization"}},
            "pull_request": {"number": PR, "head": {"sha": SHA}, "base": {"ref": "main"}},
            "thread": {"node_id": "PRRT_1", "comments": comments},
            "sender": _user("a-human" if sender == "User" else "some-app[bot]", sender)}


def _kind(payload: dict, *, mention: "str | None" = HANDLE) -> "str | None":
    route = webhook.route_of(payload, "pull_request_review_thread", our_mention=mention)
    return route.kind if route.queue else None


@pytest.mark.parametrize("action", ["resolved", "unresolved"])
def test_a_person_resolving_or_reopening_our_thread_queues_a_redraw(action):
    assert _kind(_event(action=action)) == KIND_REDRAW


@pytest.mark.parametrize("why, payload", [
    ("an action that moves nothing", _event(action="edited")),
    ("a person's thread", _event(comments=[{"id": 101, "user": _user("alice", "User")}])),
    ("another App's thread", _event(comments=[{"id": 101, "user": _user("another-review-app[bot]", "Bot")}])),
    ("a person whose login is our handle", _event(comments=[{"id": 101, "user": _user("diffoxai", "User")}])),
    ("a bot resolved it — ours, by the command, which redraws where it resolves", _event(sender="Bot")),
    ("a thread with no comments", _event(comments=[])),
    ("a payload with no thread", {**_event(), "thread": None}),
])
def test_what_is_not_a_person_on_our_thread_queues_nothing(why, payload):
    assert _kind(payload) is None, why
    assert _kind(_event()) == KIND_REDRAW, "POSITIVE CONTROL: the same door queues our thread resolved by a person"


def test_the_thread_is_the_first_comment_s_whatever_order_the_list_is_in():
    ours_first = [{"id": 300, "user": _user("alice", "User")}, {"id": 200, "user": _user("diffoxai[bot]", "Bot")}]
    a_reply_of_ours = [{"id": 300, "user": _user("diffoxai[bot]", "Bot")}, {"id": 200, "user": _user("alice", "User")}]
    assert _kind(_event(comments=ours_first)) == KIND_REDRAW
    assert _kind(_event(comments=a_reply_of_ours)) is None, "a person's thread we answered in is theirs"


def test_with_no_handle_nothing_is_ours():
    assert _kind(_event(), mention=None) is None
    assert _kind(_event(), mention="") is None
    assert _kind(_event(), mention="@DiffoxAI") == KIND_REDRAW, "POSITIVE CONTROL: the handle, in any case"


def test_the_redraw_is_not_review_work_at_the_front_door():
    assert KIND_REDRAW in webhook._NOT_REVIEW_WORK


def test_the_target_is_the_pull_request_the_thread_is_on():
    target = identity.target_from_body("pull_request_review_thread", json.dumps(_event()).encode())
    assert target is not None
    assert (target.installation_id, target.repo, target.pr, target.head_sha) == (IID, REPO, PR, SHA)


# --- the front door: no key hold, no daily cap --------------------------------------------------------------------------

SECRET = "redraw-door"


def _deliver(db, payload: dict, *, guid: str, settings: Settings, event: str = "pull_request_review_thread"):
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return webhook.handle(Uncommitted(db), settings, delivery_id=guid, event=event, signature=signature,
                          body=body, our_bot_id=1, our_mention=HANDLE)


def _door(**over) -> Settings:
    return Settings(database_url="postgresql://unused/unused", webhook_secret=SECRET, app_id="1", **over)


def _row(db, guid: str) -> tuple:
    return db.execute("SELECT state, kind FROM webhook_deliveries WHERE delivery_id = %s", (guid,)).fetchone()


def _mention(iid: int) -> dict:
    return {"action": "created", "installation": {"id": iid}, "repository": {"full_name": REPO},
            "issue": {"number": PR, "pull_request": {}}, "sender": {"id": 4242, "login": "a-human"},
            "comment": {"body": "@diffoxai review", "author_association": "OWNER", "user": {"type": "User"}}}


def test_an_account_with_no_key_has_its_redraw_queued_and_not_held(db):
    """A redraw spends no key, so the key hold does not hold it. THE CONTROL: the same account's mention is held."""
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed')",
               (DOOR,))
    assert _deliver(db, _event(iid=DOOR), guid="redraw-nokey", settings=_door()).state == STATE_PENDING
    assert _row(db, "redraw-nokey") == (STATE_PENDING, KIND_REDRAW)
    assert _deliver(db, _mention(DOOR), guid="redraw-mention-nokey", settings=_door(),
                    event="issue_comment").state == STATE_NO_KEY


def test_a_capped_day_does_not_refuse_the_redraw(db):
    """A redraw files no `reviews` row and pays no model. THE CONTROL: the same capped day refuses a mention, and a
    person's own thread resolved queues nothing at all."""
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed')",
               (CAPPED,))
    _hold_a_key(db, CAPPED)
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
               "VALUES ('redraw-capped-today', %s, %s, 1, 'c0ffee', '{}'::jsonb)", (CAPPED, REPO))
    settings = _door(daily_review_cap=1)
    assert _deliver(db, _event(iid=CAPPED), guid="redraw-capped", settings=settings).state == STATE_PENDING
    assert _row(db, "redraw-capped") == (STATE_PENDING, KIND_REDRAW)
    assert _deliver(db, _mention(CAPPED), guid="redraw-mention-capped", settings=settings,
                    event="issue_comment").state == STATE_CAPPED
    theirs = _event(iid=CAPPED, comments=[{"id": 101, "user": _user("alice", "User")}])
    assert _deliver(db, theirs, guid="redraw-theirs", settings=_door()).state == STATE_NO_TRIGGER


# --- the record's join ----------------------------------------------------------------------------------------------

def _account(db) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status, lang) "
               "VALUES (%s, 'acme', 'allowed', 'tr')", (IID,))


def _review(db, review_id: str, *, head: str = SHA, comment_id: "int | None" = SUMMARY, pr: int = PR,
            minutes_ago: int = 0, upgrade: "str | None" = None) -> None:
    """A round that published its summary as `comment_id` (`records._PUBLISHED`)."""
    db.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, upgrade, comment_id, completed, funnel, "
        "created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, true, '{\"posted\": true}'::jsonb, "
        "clock_timestamp() - make_interval(mins => %s))",
        (review_id, IID, REPO, pr, head, upgrade, comment_id, minutes_ago))


def _finding(db, review_id: str, fingerprint: "str | None", comment_id: "int | None", *, published: bool = True):
    db.execute("INSERT INTO findings (review_id, fingerprint, comment_id, published) VALUES (%s, %s, %s, %s)",
               (review_id, fingerprint, comment_id, published))


def test_the_record_names_each_short_id_s_comment_on_the_head_and_no_other(db):
    _account(db)
    _review(db, "r-head", minutes_ago=5)
    _review(db, "r-again", minutes_ago=1, upgrade="ultra")      # a second review of the same head, a command's
    _review(db, "r-older", head="5" * 40, minutes_ago=30)
    _review(db, "r-other-pr", pr=PR + 1)
    _finding(db, "r-head", "a" * 12, 501)
    _finding(db, "r-again", "a" * 12, 501)                      # the same comment, met twice: still one
    _finding(db, "r-head", "b" * 6 + "1" * 6, 502)
    _finding(db, "r-head", "b" * 6 + "2" * 6, 503)              # a twin: one short id, two comments
    _finding(db, "r-again", "c" * 12, 504)
    _finding(db, "r-again", "c" * 6 + "9" * 6, 505)             # a twin across the head's two reviews
    _finding(db, "r-head", "d" * 12, None)                      # never posted
    _finding(db, "r-head", "e" * 12, 506, published=False)      # held back
    _finding(db, "r-head", None, 507)                           # never anchored
    _finding(db, "r-older", "f" * 12, 508)                      # another head
    _finding(db, "r-other-pr", "f" * 12, 509)                   # another pull request

    found = records.posted_ids(db, installation_id=IID, repo=REPO, pr=PR, head_sha=SHA)

    assert found == {"aaaaaa": 501}
    assert records.posted_ids(db, installation_id=IID, repo=REPO, pr=PR, head_sha="5" * 40) == {"ffffff": 508}, (
        "POSITIVE CONTROL: the other head's row is found under its own head")


# --- the worker -------------------------------------------------------------------------------------------------------

_A = {"path": "src/a.py", "line": 3, "severity": "ERROR", "comment_id": 101, "title": "Symlinks escape the root"}
_B = {"path": "src/b.py", "line": 9, "severity": "WARNING", "comment_id": 102, "title": "Retries never stop"}


def _page(**kw) -> str:
    args = dict(report={"cost_usd": 0.30, "seconds": 95}, n_comments=0, diagnostics=[], repo=REPO, sha=SHA, pr=PR,
                details_url=f"{ROOT}/console/r/1", mention=HANDLE, inline_placed=set(), first_round=False,
                root=ROOT, lang="tr", carried=[_A, _B], closed=[])
    args.update(kw)
    report, n = args.pop("report"), args.pop("n_comments")
    return page.render(report, n, **args)


def _node(first: int, *, resolved: bool, login: str = "diffoxai") -> dict:
    """One thread as GraphQL answers it, carrying what both listings ask for: the first comment's database id
    (`addressed.review_threads`) and its author (`resolving.resolve_ours`, which spells a bot WITHOUT `[bot]`)."""
    return {"id": f"T{first}", "isResolved": resolved,
            "comments": {"nodes": [{"databaseId": first, "author": {"__typename": "Bot", "login": login}}]}}


class _GitHub:
    """A fake `github.request`: the threads (one page), their resolve, the summary comment, and the conversation."""

    def __init__(self, nodes, body: str, *, author: int = BOT, list_error=None, read_error=None, write_error=None,
                 reply_error=None):
        self.nodes, self.body, self.author = list(nodes), body, author
        self.list_error, self.read_error, self.write_error = list_error, read_error, write_error
        self.reply_error = reply_error
        self.listed = 0
        self.written: list = []
        self.resolved: list = []
        self.replies: list = []

    def __call__(self, method, path, *, token, body=None, accept=None, timeout=None):
        assert token == f"ghs_{IID}", "the installation's own token"
        if path == "/graphql":
            query, variables = body["query"], body["variables"]
            if "resolveReviewThread" in query:
                self.resolved.append(variables["id"])
                self.nodes = [{**n, "isResolved": True} if n["id"] == variables["id"] else n for n in self.nodes]
                return 200, {"data": {"resolveReviewThread": {"thread": {"isResolved": True}}}}
            assert (variables["owner"], variables["name"], variables["pr"]) == ("acme", "api", PR)
            self.listed += 1
            if self.list_error is not None:
                raise self.list_error
            return 200, {"data": {"repository": {"pullRequest": {"reviewThreads": {
                "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": self.nodes}}}}}
        if path == f"/repos/acme/api/issues/comments/{SUMMARY}":
            if method == "GET":
                if self.read_error is not None:
                    raise self.read_error
                return 200, {"id": SUMMARY, "body": self.body, "user": {"id": self.author, "type": "Bot"}}
            if method == "PATCH":
                if self.write_error is not None:
                    raise self.write_error
                self.written.append(body["body"])
                self.body = body["body"]
                return 200, {"id": SUMMARY}
        if method == "POST" and path == f"/repos/acme/api/issues/{PR}/comments":
            self.replies.append(body["body"])
            if self.reply_error is not None:
                raise self.reply_error
            return 201, {"id": 1}
        raise AssertionError(f"a GitHub call the redraw does not make: {method} {path}")


class _Tokens:
    def get(self, installation_id):
        return type("T", (), {"token": f"ghs_{installation_id}"})()


def _wire(monkeypatch, gh, *, v2: "tuple[str, ...]" = (REPO,)) -> None:
    """The worker with GitHub replaced, the App's handle and id known, and NO PROVIDER KEY READABLE: `_deps()` raises,
    so a redraw that reached it would fail here."""
    monkeypatch.setitem(handler._STATE, "tokens", _Tokens())
    monkeypatch.setitem(handler._STATE, "settings",
                        type("S", (), {"default_lang": "en", "comment_v2_repos": v2})())
    monkeypatch.setitem(handler._IDENTITY, "bot", BOT)
    monkeypatch.setattr(handler, "_our_mention", lambda deps: HANDLE)
    monkeypatch.setattr("diffox.service.github.request", gh)

    def _no_keys():
        raise AssertionError("the redraw read the provider keys")

    monkeypatch.setattr(handler, "_deps", _no_keys)
    monkeypatch.setattr(handler, "review", lambda *a, **k: pytest.fail("the redraw reached `review`"))
    monkeypatch.setattr(handler, "post_comment_reaction", lambda *a, **k: None)


def _delivery(kind: str = KIND_REDRAW):
    if kind == KIND_REDRAW:
        event, payload = "pull_request_review_thread", _event()
    else:
        event = "issue_comment"
        payload = {"installation": {"id": IID}, "issue": {"number": PR, "pull_request": {}},
                   "repository": {"full_name": REPO, "owner": {"login": "acme", "type": "Organization"}},
                   "comment": {"id": 77, "body": "@diffoxai resolve"}}
    return type("D", (), {"kind": kind, "delivery_id": f"d-{kind}", "event": event, "attempts": 1,
                          "body": json.dumps(payload).encode()})()


def test_a_resolved_thread_moves_its_finding_on_the_summary(db, monkeypatch, capsys):
    _account(db)
    _review(db, "r-published")
    before = _page()
    assert head_sha_of(before) == SHA and "### 2 açık bulgu" in before, "positive control: a v2 page of this head"
    gh = _GitHub([_node(101, resolved=True), _node(102, resolved=False)], before)
    _wire(monkeypatch, gh)

    assert handler.review_delivery(db, _delivery()) is None

    assert gh.written == [page.regroup(before, resolved={101: True, 102: False}, ids={})]
    assert "### 1 açık bulgu" in gh.written[0]
    err = capsys.readouterr().err
    assert f"diffox: {REPO}#{PR} redraw: comment {SUMMARY} redrawn (threads=2 complete=True)" in err, err


def test_a_round_s_own_row_is_joined_through_the_record(db, monkeypatch, capsys):
    _account(db)
    _review(db, "r-published")
    _finding(db, "r-published", "b" * 12, 555)
    before = _page(carried=[], diagnostics=[_diag(path="src/pipeline.py", line=159, severity="ERROR",
                                                  claim="The loop is unchecked", fingerprint="b" * 12)],
                   n_comments=1, inline_placed={0}, first_round=True)
    gh = _GitHub([_node(555, resolved=True)], before)
    _wire(monkeypatch, gh)

    handler.review_delivery(db, _delivery())

    assert gh.written == [page.regroup(before, resolved={555: True}, ids={"bbbbbb": 555})]
    assert "### Açık bulgu yok" in gh.written[0] and "#discussion_r555" in gh.written[0]


def test_nothing_moved_writes_nothing(db, monkeypatch, capsys):
    _account(db)
    _review(db, "r-published")
    gh = _GitHub([_node(101, resolved=False), _node(102, resolved=False)], _page())
    _wire(monkeypatch, gh)

    handler.review_delivery(db, _delivery())

    assert gh.listed == 1, "positive control: GitHub was asked"
    assert gh.written == []
    assert f"redraw: comment {SUMMARY} unchanged" in capsys.readouterr().err


@pytest.mark.parametrize("why, setup, said", [
    ("not the redrawn comment here", dict(v2=()), "not the redrawn comment here"),
    ("no round has published a summary", dict(published=False), "no summary comment of ours (None)"),
    ("the comment is somebody else's", dict(author=BOT + 1), f"no summary comment of ours ({SUMMARY})"),
])
def test_where_there_is_no_page_of_ours_nothing_is_written(db, monkeypatch, capsys, why, setup, said):
    _account(db)
    if setup.get("published", True):
        _review(db, "r-published")
    gh = _GitHub([_node(101, resolved=True)], _page(), author=setup.get("author", BOT))
    _wire(monkeypatch, gh, v2=setup.get("v2", (REPO,)))

    handler.review_delivery(db, _delivery())

    assert gh.written == [], why
    assert gh.listed == 0, "and the threads are not asked for"
    assert said in capsys.readouterr().err


@pytest.mark.parametrize("where", ["read", "list", "write"])
def test_what_github_refuses_fails_the_delivery_so_it_is_tried_again(db, monkeypatch, capsys, where):
    """THE READ TOO: `living_summary` absorbs a failed read into "no summary", and a redraw that read it so would end
    `done` with the page stale."""
    _account(db)
    _review(db, "r-published")
    refused = GitHubError("refused", status=502)
    gh = _GitHub([_node(101, resolved=True)], _page(), **{f"{where}_error": refused})
    _wire(monkeypatch, gh)

    with pytest.raises(WorkerError, match="the summary could not be redrawn"):
        handler.review_delivery(db, _delivery())

    assert gh.written == []
    assert f"redraw: comment {SUMMARY} NOT redrawn" in capsys.readouterr().err


def _no_identity(monkeypatch) -> None:
    def refused(*args, **kwargs):
        raise GitHubError("GET /users/diffoxai[bot] refused", status=502)

    monkeypatch.setattr(handler, "_bot_id", refused)


def test_the_app_s_id_github_refused_fails_the_redraw_so_it_is_tried_again(db, monkeypatch, capsys):
    _account(db)
    _review(db, "r-published")
    gh = _GitHub([_node(101, resolved=True)], _page())
    _wire(monkeypatch, gh)
    _no_identity(monkeypatch)

    with pytest.raises(WorkerError, match="the summary could not be redrawn"):
        handler.review_delivery(db, _delivery())

    assert gh.listed == 0 and gh.written == []


def _queued(db) -> "tuple | None":
    return db.execute("SELECT kind, event, state, body FROM webhook_deliveries WHERE delivery_id = 'redraw:d-resolve'"
                      ).fetchone()


def _run_queued(db):
    kind, event, _state, body = _queued(db)
    job = type("D", (), {"kind": kind, "delivery_id": "redraw:d-resolve", "event": event, "attempts": 1,
                         "body": bytes(body)})()
    return handler.review_delivery(db, job)


def test_the_resolve_command_queues_a_redraw_that_moves_what_it_resolved(db, monkeypatch, capsys):
    _account(db)
    _review(db, "r-published")
    before = _page()
    gh = _GitHub([_node(101, resolved=False), _node(102, resolved=True)], before)
    _wire(monkeypatch, gh)

    assert handler.review_delivery(db, _delivery(KIND_RESOLVE)) is None

    assert gh.resolved == ["T101"] and len(gh.replies) == 1, "the command's own work and its line"
    assert gh.written == [], "and no redraw inside it"
    kind, event, state, body = _queued(db)
    assert (kind, event, state) == (KIND_REDRAW, "issue_comment", STATE_PENDING)
    assert bytes(body) == _delivery(KIND_RESOLVE).body, "the command's own body, which names the pull request"

    assert _run_queued(db) is None
    assert gh.written == [page.regroup(before, resolved={101: True, 102: True}, ids={})]
    assert "### Açık bulgu yok" in gh.written[0]


def test_a_command_whose_line_github_refused_still_has_its_redraw(db, monkeypatch, capsys):
    """The line fails after the threads were closed, and the attempt after it closes nothing: the redraw is queued
    before the line and whatever was resolved, ONCE. The second attempt is also asked with the first one's row gone, as
    a rollback to the handler's savepoint would leave it."""
    _account(db)
    _review(db, "r-published")
    gh = _GitHub([_node(101, resolved=False)], _page(carried=[_A]), reply_error=GitHubError("refused", status=502))
    _wire(monkeypatch, gh)

    with pytest.raises(WorkerError, match="GitHub refused the reply"):
        handler.review_delivery(db, _delivery(KIND_RESOLVE))
    assert gh.resolved == ["T101"] and _queued(db) is not None, "queued before the line was refused"

    gh.reply_error = None
    db.execute("DELETE FROM webhook_deliveries WHERE delivery_id = 'redraw:d-resolve'")
    assert handler.review_delivery(db, _delivery(KIND_RESOLVE)) is None
    assert gh.resolved == ["T101"], "the second attempt closed nothing"
    assert _queued(db) is not None, "and still asked for the redraw"
    assert handler.review_delivery(db, _delivery(KIND_RESOLVE)) is None
    assert db.execute("SELECT count(*) FROM webhook_deliveries WHERE delivery_id LIKE 'redraw:%'").fetchone() == (1,)

    _run_queued(db)
    assert len(gh.written) == 1 and "### Açık bulgu yok" in gh.written[0]


def test_a_repository_without_the_redrawn_comment_queues_no_redraw(db, monkeypatch, capsys):
    _account(db)
    _review(db, "r-published")
    gh = _GitHub([_node(101, resolved=False)], _page(carried=[_A]))
    _wire(monkeypatch, gh, v2=())

    handler.review_delivery(db, _delivery(KIND_RESOLVE))

    assert gh.resolved == ["T101"], "positive control: the command ran"
    assert _queued(db) is None
