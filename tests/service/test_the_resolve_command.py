"""`@diffoxai resolve` resolves diffox's own open review threads on a pull request, and spends nothing (2026-12-04).

Until it was a command the same comment was an ordinary mention, and a mention buys a FULL REVIEW: a customer typed it in
the first week of December 2026 and got one. So:

* THE FRONT DOOR ROUTES IT TO ITS OWN KIND (`webhook._comment_route`), after the retired publish command and before the
  ultra command and the plain mention, on both comment doors, in the commenter's own words only, behind the same trust
  gate; and neither the key hold nor the daily cap refuses it (`webhook._NOT_REVIEW_WORK`).
* A WORKER ANSWERS IT BEFORE `_deps()` (no provider key is read): it lists the pull request's review threads page by page,
  resolves the unresolved ones whose FIRST comment is the App's bot (`<handle>[bot]`), and posts one line in the
  installation's language — all closed, none open, the permission not yet accepted, some failed, or all failed.
* THE TABLES carry the five lines in every language, the four Turkish ones as they were approved, and the help page
  asks the question.
"""
from __future__ import annotations

import hashlib
import hmac
import json

import pytest

pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.comment import i18n  # noqa: E402 - after the importorskip, on purpose
from diffox.service import github, handler, publish, resolving, webhook  # noqa: E402
from diffox.service.github import GitHubError  # noqa: E402
from diffox.service.settings import Settings  # noqa: E402
from diffox.service.states import (KIND_MENTION, KIND_MENTION_ULTRA, KIND_PUBLISH, KIND_RESOLVE,  # noqa: E402
                                   STATE_CAPPED, STATE_NO_KEY, STATE_NO_TRIGGER, STATE_PENDING)
from diffox.service.worker import WorkerError  # noqa: E402
from tests.service.proto_seed import Uncommitted  # noqa: E402
from tests.service.test_work_on_an_own_key_is_free import _hold_a_key  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

HANDLE = "@diffoxai"
#: This file's own installations: a block no other test file names.
IID, DOOR, CAPPED = 97_101, 97_102, 97_103


# --- the route ------------------------------------------------------------------------------------------------------

def _comment(text: str, *, association: str = "OWNER", event: str = "issue_comment") -> dict:
    payload = {"action": "created", "installation": {"id": IID}, "repository": {"full_name": "acme/api"},
               "comment": {"body": text, "author_association": association, "user": {"type": "User"}}}
    if event == "issue_comment":
        payload["issue"] = {"number": 7, "pull_request": {}}
    else:
        payload["pull_request"] = {"number": 7, "head": {"sha": "abc123"}, "base": {"ref": "main"}}
    return payload


def _kind(text: str, **kw) -> "str | None":
    event = kw.get("event", "issue_comment")
    route = webhook.route_of(_comment(text, **kw), event, our_mention=HANDLE)
    return route.kind if route.queue else None


@pytest.mark.parametrize("event", ["issue_comment", "pull_request_review_comment"])
@pytest.mark.parametrize("text", [
    "@diffoxai resolve",
    "@diffoxai /resolve",
    "@DiffoxAI RESOLVE",
    "@diffoxai resolve please, these are all fixed",
    "@diffoxai resolve ultra review",                 # the first word decides: this is the resolve command
    "@diffoxai resolve.",
    "@diffoxai\r\nresolve",                           # GitHub's textarea sends CRLF
    "@diffoxai **resolve**",
    "@diffoxai: resolve",
    "Thanks, all fixed. @diffoxai resolve",
    "> an earlier comment\n\n@diffoxai resolve",      # a quote above the command does not hide it
])
def test_resolve_after_the_handle_is_its_own_kind_on_both_doors(text, event):
    assert _kind(text, event=event) == KIND_RESOLVE, (text, event)


@pytest.mark.parametrize("text, kind", [
    # ANY OTHER WORD AFTER THE HANDLE IS WHAT IT WAS: a mention, which buys a review.
    ("@diffoxai review", KIND_MENTION),
    ("@diffoxai please resolve these", KIND_MENTION),        # prose before the word: a review request
    ("@diffoxai resolved, thanks", KIND_MENTION),            # another word
    ("@diffoxai resolve-all", KIND_MENTION),                 # another word
    ("@diffoxai what does resolve do?", KIND_MENTION),
    # THE ULTRA COMMAND KEEPS ITS WORD, and names the product before resolve can be read.
    ("@diffoxai ultra review", KIND_MENTION_ULTRA),
    ("@diffoxai ultra resolve", KIND_MENTION_ULTRA),
    # THE RETIRED PUBLISH COMMAND STAYS FIRST: it reads the whole comment, a quote included.
    ("@diffoxai publish all", KIND_PUBLISH),
    ("> @diffoxai publish 2\n\n@diffoxai resolve", KIND_PUBLISH),
    # NOT THE COMMENTER'S OWN WORDS: a quote or a code span shows the command and asks for nothing.
    ("> @diffoxai resolve\n\nthanks", None),
    ("Type `@diffoxai resolve` to close them.", None),
    ("```\n@diffoxai resolve\n```", None),
    # NOT ADDRESSED TO US.
    ("resolve", None),
    ("@diffoxai-staging resolve", None),
])
def test_what_is_not_the_resolve_command_keeps_its_old_route(text, kind):
    assert _kind(text) == kind, text


def test_the_trust_gate_is_the_mentions():
    """The command makes the App write under its own name, so somebody outside the repository may not type it.
    POSITIVE CONTROL: the same comment from a member is the command."""
    assert _kind("@diffoxai resolve", association="MEMBER") == KIND_RESOLVE
    for association in ("NONE", "FIRST_TIMER", "CONTRIBUTOR"):
        assert _kind("@diffoxai resolve", association=association) is None, association


def test_with_no_handle_nothing_is_the_command():
    """`webhook._mentions_us`' reason: with no handle a command addressed to us cannot be told from another bot's."""
    assert publish.asks_to_resolve("@diffoxai resolve", mention="@diffoxai") is True, "the control"
    assert publish.asks_to_resolve("@diffoxai resolve", mention=None) is False
    assert publish.asks_to_resolve("@diffoxai resolve", mention="@") is False
    assert publish.asks_to_resolve(None, mention="@diffoxai") is False


def test_the_command_is_not_review_work_at_the_front_door():
    assert KIND_RESOLVE in webhook._NOT_REVIEW_WORK
    assert KIND_MENTION not in webhook._NOT_REVIEW_WORK, "the control: a mention is still review work"


# --- the front door: no key hold, no daily cap --------------------------------------------------------------------------

SECRET = "resolve-door"


def _deliver(db, payload: dict, *, guid: str, settings: Settings):
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return webhook.handle(Uncommitted(db), settings, delivery_id=guid, event="issue_comment", signature=signature,
                          body=body, our_bot_id=1, our_mention=HANDLE)


def _door(**over) -> Settings:
    return Settings(database_url="postgresql://unused/unused", webhook_secret=SECRET, app_id="1", **over)


def _row(db, guid: str) -> tuple:
    return db.execute("SELECT state, kind FROM webhook_deliveries WHERE delivery_id = %s", (guid,)).fetchone()


def _at(iid: int, text: str) -> dict:
    payload = _comment(text)
    payload["installation"] = {"id": iid}
    payload["sender"] = {"id": 4242, "login": "a-human"}
    return payload


def test_an_account_with_no_key_has_its_resolve_command_queued_and_not_held(db):
    """A resolve spends no key, so the key hold does not hold it. THE CONTROL: the same account's mention is held."""
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed')",
               (DOOR,))
    assert _deliver(db, _at(DOOR, "@diffoxai resolve"), guid="resolve-nokey", settings=_door()).state == STATE_PENDING
    assert _row(db, "resolve-nokey") == (STATE_PENDING, KIND_RESOLVE)
    assert _deliver(db, _at(DOOR, "@diffoxai review"), guid="mention-nokey", settings=_door()).state == STATE_NO_KEY


def test_a_capped_day_does_not_refuse_the_resolve_command(db):
    """A resolve files no `reviews` row and pays no model, so the daily cap has nothing to bound. THE CONTROL: the same
    capped day refuses a mention."""
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed')",
               (CAPPED,))
    _hold_a_key(db, CAPPED)
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
               "VALUES ('resolve-capped-today', %s, 'acme/api', 1, 'c0ffee', '{}'::jsonb)", (CAPPED,))
    settings = _door(daily_review_cap=1)
    assert _deliver(db, _at(CAPPED, "@diffoxai resolve"), guid="resolve-capped", settings=settings).state \
        == STATE_PENDING
    assert _row(db, "resolve-capped") == (STATE_PENDING, KIND_RESOLVE)
    assert _deliver(db, _at(CAPPED, "@diffoxai review"), guid="mention-capped", settings=settings).state \
        == STATE_CAPPED
    # AND A COMMENT THAT ASKS FOR NOTHING STILL QUEUES NOTHING.
    assert _deliver(db, _at(CAPPED, "lgtm"), guid="nothing-capped", settings=_door()).state == STATE_NO_TRIGGER


# --- the worker -------------------------------------------------------------------------------------------------------

def _thread(tid: str, *, login: "str | None" = "diffoxai", typename: str = "Bot", resolved: bool = False,
            first: bool = True) -> dict:
    """One review thread as GitHub's GraphQL answers it: GraphQL spells a bot's login WITHOUT `[bot]`."""
    comments = [] if not first else [{"author": None if login is None else {"__typename": typename, "login": login}}]
    return {"id": tid, "isResolved": resolved, "comments": {"nodes": comments}}


class _GitHub:
    """A fake `github.request`: the review threads in pages, the resolve mutation, and the conversation's comments."""

    def __init__(self, pages, *, refuse=None, still_open=(), list_error=None, reply_error=None):
        self.pages, self.refuse, self.still_open = pages, dict(refuse or {}), set(still_open)
        self.list_error, self.reply_error = list_error, reply_error
        self.listed, self.resolved, self.replies = [], [], []

    def __call__(self, method, path, *, token, body=None, accept=None, timeout=None):
        assert token == f"ghs_{IID}", "the installation's own token"
        if path == "/graphql":
            query, variables = body["query"], body["variables"]
            if "resolveReviewThread" in query:
                self.resolved.append(variables["id"])
                if variables["id"] in self.refuse:
                    said = self.refuse[variables["id"]]
                    if isinstance(said, BaseException):
                        raise said
                    kind, message = said if isinstance(said, tuple) else ("FORBIDDEN", said)
                    return 200, {"errors": [{"type": kind, "message": message}],
                                 "data": {"resolveReviewThread": None}}
                return 200, {"data": {"resolveReviewThread": {"thread": {
                    "isResolved": variables["id"] not in self.still_open}}}}
            assert "reviewThreads(first: 100" in query, "100 a page"
            assert variables["pr"] == 7 and (variables["owner"], variables["name"]) == ("acme", "api")
            self.listed.append(variables["after"])
            if self.list_error is not None:
                raise self.list_error
            page = 0 if variables["after"] is None else int(variables["after"].removeprefix("after-"))
            more = page + 1 < len(self.pages)
            return 200, {"data": {"repository": {"pullRequest": {"reviewThreads": {
                "pageInfo": {"hasNextPage": more, "endCursor": f"after-{page + 1}" if more else None},
                "nodes": self.pages[page]}}}}}
        if method == "POST" and path == "/repos/acme/api/issues/7/comments":
            self.replies.append(body["body"])
            if self.reply_error is not None:
                raise self.reply_error
            return 201, {"id": 1}
        raise AssertionError(f"a GitHub call the command does not make: {method} {path}")


class _Tokens:
    def get(self, installation_id):
        return type("T", (), {"token": f"ghs_{installation_id}"})()


def _wire(monkeypatch, gh, *, mention: "str | None" = HANDLE, default_lang: str = "en") -> list:
    """The worker with GitHub replaced, the App's handle known, and NO PROVIDER KEY READABLE: `_deps()` raises, so a
    command that reached it would fail here. Returns the reactions left on the comment."""
    monkeypatch.setitem(handler._STATE, "tokens", _Tokens())
    # NO REPOSITORY GETS THE REDRAWN COMMENT, so a command that resolved something redraws nothing here; the redraw after
    # it is `tests/service/test_a_resolved_thread_redraws_the_summary.py`'s.
    monkeypatch.setitem(handler._STATE, "settings",
                        type("S", (), {"default_lang": default_lang, "comment_v2_repos": ()})())
    monkeypatch.setattr(handler, "_our_mention", lambda deps: mention)
    monkeypatch.setattr("diffox.service.github.request", gh)

    def _no_keys():
        raise AssertionError("the resolve command read the provider keys")

    monkeypatch.setattr(handler, "_deps", _no_keys)
    monkeypatch.setattr(handler, "review", lambda *a, **k: pytest.fail("the resolve command reached `review`"))
    reactions: list = []
    monkeypatch.setattr(handler, "post_comment_reaction",
                        lambda target, cid, content, *, review_comment, token:
                        reactions.append((cid, content, review_comment)))
    return reactions


def _account(db, *, lang: "str | None" = "en") -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status, lang) "
               "VALUES (%s, 'acme', 'allowed', %s)", (IID, lang))


def _delivery(*, event: str = "issue_comment", owner_type: str = "Organization", comment_id: int = 77):
    payload = {"installation": {"id": IID},
               "repository": {"full_name": "acme/api", "owner": {"login": "acme", "type": owner_type}},
               "comment": {"id": comment_id, "body": "@diffoxai resolve"}}
    if event == "issue_comment":
        payload["issue"] = {"number": 7, "pull_request": {}}
    else:
        payload["pull_request"] = {"number": 7, "head": {"sha": "abc123"}, "base": {"ref": "main"}}
    return type("D", (), {"kind": KIND_RESOLVE, "delivery_id": "d-resolve", "event": event, "attempts": 1,
                          "body": json.dumps(payload).encode()})()


_COMMAND = "`@diffoxai resolve`"
_ORG_PAGE = f"https://github.com/organizations/acme/settings/installations/{IID}"


def test_only_our_open_threads_are_resolved_across_every_page(db, monkeypatch, capsys):
    """Two pages: ours open on both, ours already resolved, a person's, a thread we replied in that a person started,
    a deleted author's, a thread with no first comment, and a PERSON whose login is our handle without `[bot]`."""
    _account(db, lang="en")
    gh = _GitHub([
        [_thread("ours-1"), _thread("ours-done", resolved=True), _thread("human", login="alice", typename="User"),
         _thread("ghost", login=None), _thread("empty", first=False)],
        [_thread("person-named-like-us", login="diffoxai", typename="User"), _thread("ours-2"),
         _thread("other-bot", login="another-review-app")],
    ])
    reactions = _wire(monkeypatch, gh)

    assert handler.review_delivery(db, _delivery()) is None

    assert gh.listed == [None, "after-1"], "every page, the second asked for with the first's cursor"
    assert gh.resolved == ["ours-1", "ours-2"]
    assert gh.replies == [i18n.t("x.resolve_done", "en", n=2)]
    assert gh.replies[0] == "✅ Marked diffox's 2 open conversations on this pull request as resolved."
    assert reactions == [(77, "eyes", False)]
    err = capsys.readouterr().err
    assert "diffox: acme/api#7 resolve: open=2 resolved=2 failed=0 refused=False — answered with x.resolve_done" \
        in err, err


def test_nothing_open_is_said_and_nothing_is_resolved(db, monkeypatch, capsys):
    _account(db, lang="tr")
    gh = _GitHub([[_thread("ours-done", resolved=True), _thread("human", login="alice", typename="User")]])
    _wire(monkeypatch, gh)

    handler.review_delivery(db, _delivery())

    assert gh.resolved == []
    assert gh.replies == ["Bu pull request'te diffox'un açık konuşması yok; kapatılacak bir şey bulunmadı."]
    assert "open=0 resolved=0 failed=0 refused=False — answered with x.resolve_none" in capsys.readouterr().err


@pytest.mark.parametrize("owner_type, page", [
    ("Organization", _ORG_PAGE),
    ("User", f"https://github.com/settings/installations/{IID}"),
])
def test_the_permission_refusal_links_the_installation_page_and_stops_asking(db, monkeypatch, capsys, owner_type, page):
    """GitHub's own sentence for a permission the installation has not accepted. The first refusal stops the rest —
    each would be refused alike — and every thread left open is counted as failed."""
    _account(db, lang="en")
    refusal = "Resource not accessible by integration"
    gh = _GitHub([[_thread("ours-1"), _thread("ours-2"), _thread("ours-3")]],
                 refuse={"ours-1": refusal, "ours-2": refusal, "ours-3": refusal})
    _wire(monkeypatch, gh)

    handler.review_delivery(db, _delivery(owner_type=owner_type))

    assert gh.resolved == ["ours-1"], "one refusal is enough"
    assert gh.replies == [i18n.t("x.resolve_permission", "en", link=page, command=_COMMAND)]
    assert f"[in the installation settings]({page})" in gh.replies[0]
    assert "`@diffoxai resolve` again" in gh.replies[0]
    assert "open=3 resolved=0 failed=3 refused=True — answered with x.resolve_permission" in capsys.readouterr().err


@pytest.mark.parametrize("door, limit", [
    # GraphQL's primary limit: a 200 whose `errors` carry the type. The TYPE is what is read; the message is any.
    ("graphql", ("RATE_LIMITED", "API rate limit exceeded for installation ID 9.")),
    # The secondary limit: a 403 that `github.request` has already raised as `RateLimited`.
    ("rest", github.RateLimited("POST /graphql 403 (secondary rate limit)", status=403, retry_after_s=60)),
])
def test_a_rate_limit_stops_the_rest_from_being_asked(db, monkeypatch, capsys, door, limit):
    """Either door's rate limit stops the loop: every call after it would be refused alike. The threads left are
    counted as failed, and the line is the failed one, not the permission one — a rate limit is not a missing grant."""
    _account(db, lang="en")
    gh = _GitHub([[_thread("ours-1"), _thread("ours-2"), _thread("ours-3")]],
                 refuse={"ours-1": limit, "ours-2": limit, "ours-3": limit})
    _wire(monkeypatch, gh)

    handler.review_delivery(db, _delivery())

    assert gh.resolved == ["ours-1"], f"the {door} rate limit is enough: {gh.resolved}"
    assert gh.replies == [i18n.t("x.resolve_failed", "en", n=3, command=_COMMAND)]
    assert "open=3 resolved=0 failed=3 refused=False — answered with x.resolve_failed" in capsys.readouterr().err


def test_some_resolved_and_some_refused_is_the_partial_line(db, monkeypatch, capsys):
    _account(db, lang="en")
    gh = _GitHub([[_thread("ours-1"), _thread("ours-2"), _thread("ours-3")]],
                 refuse={"ours-2": "Could not resolve to a node with the global id"}, still_open={"ours-3"})
    _wire(monkeypatch, gh)

    handler.review_delivery(db, _delivery())

    assert gh.resolved == ["ours-1", "ours-2", "ours-3"], "a refusal that is not the permission stops nothing"
    assert gh.replies == ["✅ Marked 1 conversation as resolved; 2 could not be marked. To try again, comment "
                          "`@diffoxai resolve`."]
    err = capsys.readouterr().err
    assert "thread ours-2 not resolved (POST /graphql refused (Could not resolve" in err, err
    assert "thread ours-3 still reads open after the mutation" in err, err
    assert "open=3 resolved=1 failed=2 refused=False — answered with x.resolve_partial" in err, err


def test_nothing_resolved_for_another_reason_is_its_own_line(db, monkeypatch, capsys):
    _account(db, lang="en")
    gh = _GitHub([[_thread("ours-1"), _thread("ours-2")]], refuse={"ours-1": "Something went wrong",
                                                                    "ours-2": "Something went wrong"})
    _wire(monkeypatch, gh)

    handler.review_delivery(db, _delivery())

    assert gh.replies == [i18n.t("x.resolve_failed", "en", n=2, command=_COMMAND)]
    assert not gh.replies[0].startswith("✅"), "a command that closed nothing opens with no tick"
    assert "open=2 resolved=0 failed=2 refused=False — answered with x.resolve_failed" in capsys.readouterr().err


@pytest.mark.parametrize("lang, default, expected", [
    ("de", "en", "de"),
    (None, "tr", "tr"),      # an installation that chose nothing speaks the box's language
    (None, "en", "en"),
])
def test_the_line_speaks_the_installation_s_language(db, monkeypatch, lang, default, expected):
    _account(db, lang=lang)
    gh = _GitHub([[_thread("ours-1")]])
    _wire(monkeypatch, gh, default_lang=default)

    handler.review_delivery(db, _delivery())

    assert gh.replies == [i18n.t("x.resolve_done", expected, n=1)]


def test_a_command_typed_under_a_finding_marks_that_comment_and_answers_in_the_conversation(db, monkeypatch):
    _account(db, lang="en")
    gh = _GitHub([[_thread("ours-1")]])
    reactions = _wire(monkeypatch, gh)

    handler.review_delivery(db, _delivery(event="pull_request_review_comment", comment_id=501))

    assert gh.resolved == ["ours-1"] and len(gh.replies) == 1
    assert reactions == [(501, "eyes", True)], "the 👀 goes to the table the comment came from"


def test_a_listing_github_refused_fails_the_delivery_and_says_nothing(db, monkeypatch, capsys):
    """Nothing was resolved, so the delivery is tried again; the row gets the reason and the journal the unknown counts."""
    _account(db, lang="en")
    gh = _GitHub([[]], list_error=GitHubError("POST /graphql 502", status=502))
    _wire(monkeypatch, gh)

    with pytest.raises(WorkerError, match=r"acme/api#7: the review threads could not be listed, so nothing was "
                                          r"resolved \(POST /graphql 502\)"):
        handler.review_delivery(db, _delivery())

    assert gh.resolved == [] and gh.replies == []
    err = capsys.readouterr().err
    assert "resolve: open=None resolved=None failed=None refused=None — the review threads could not be listed" in err


def test_a_refused_reply_fails_the_delivery(db, monkeypatch, capsys):
    _account(db, lang="en")
    gh = _GitHub([[_thread("ours-1")]], reply_error=GitHubError("comments are locked", status=403))
    _wire(monkeypatch, gh)

    with pytest.raises(WorkerError, match="open=1 resolved=1 failed=0 refused=False, and GitHub refused the reply"):
        handler.review_delivery(db, _delivery())

    assert gh.resolved == ["ours-1"] and len(gh.replies) == 1, "POSITIVE CONTROL: the reply was attempted"
    err = capsys.readouterr().err
    assert "NOT answered (x.resolve_done)" in err and "answered with" not in err, err


def test_with_no_handle_nothing_is_ours_and_github_is_not_asked(db, monkeypatch, capsys):
    _account(db, lang="en")
    gh = _GitHub([[_thread("ours-1")]])
    _wire(monkeypatch, gh, mention=None)

    with pytest.raises(WorkerError, match="own handle could not be read"):
        handler.review_delivery(db, _delivery())

    assert gh.listed == [] and gh.resolved == [] and gh.replies == []
    assert "open=None resolved=None failed=None refused=None" in capsys.readouterr().err


def test_a_cursor_github_names_twice_is_refused_not_followed_forever():
    class _Loop(_GitHub):
        def __call__(self, method, path, *, token, body=None, accept=None, timeout=None):
            self.listed.append(body["variables"]["after"])
            return 200, {"data": {"repository": {"pullRequest": {"reviewThreads": {
                "pageInfo": {"hasNextPage": True, "endCursor": "same"}, "nodes": [_thread("ours-1")]}}}}}

    gh = _Loop([])
    with pytest.raises(GitHubError, match="named no new cursor"):
        resolving.open_threads("acme/api", 7, login="diffoxai[bot]", token=f"ghs_{IID}", request=gh)
    assert gh.listed == [None, "same"], "the second page was asked for once"


def test_the_bot_login_is_the_handle_with_its_suffix():
    assert resolving.bot_login("@diffoxai") == "diffoxai[bot]"
    assert resolving.bot_login("diffoxai") == "diffoxai[bot]"
    assert resolving.bot_login(None) is None and resolving.bot_login("@") is None


def test_the_installation_page_is_the_account_s_own():
    assert github.installation_settings_url("User", "alice", 5) == "https://github.com/settings/installations/5"
    assert github.installation_settings_url("Organization", "acme", 5) \
        == "https://github.com/organizations/acme/settings/installations/5"


# --- the words --------------------------------------------------------------------------------------------------------

_KEYS = ("x.resolve_done", "x.resolve_none", "x.resolve_permission", "x.resolve_partial", "x.resolve_failed")


def test_every_language_has_every_resolve_line():
    assert set(i18n.TABLES) == {"en", "tr", "de", "fr", "es", "it"}
    for code, table in i18n.TABLES.items():
        for key in _KEYS:
            assert key in table and table[key].strip(), (code, key)


def test_the_turkish_lines_are_the_approved_drafts():
    tr = i18n.TABLES["tr"]
    assert tr["x.resolve_done"] == "✅ diffox'un bu pull request'teki {n} açık konuşması çözüldü olarak işaretlendi."
    assert tr["x.resolve_none"] == "Bu pull request'te diffox'un açık konuşması yok; kapatılacak bir şey bulunmadı."
    assert tr["x.resolve_permission"] == (
        "Konuşmaları kapatamadım: diffox'un bu kurulumda konuşma kapatma izni henüz onaylanmamış. "
        "[Kurulum ayarlarından]({link}) onaylayabilirsiniz; ardından yeniden {command} yazmanız yeter.")
    assert tr["x.resolve_partial"] == (
        "✅ {n} konuşma çözüldü olarak işaretlendi; {m} tanesi işaretlenemedi. Yeniden denemek için {command} yazın.")


@pytest.mark.parametrize("code", sorted(i18n.TABLES))
def test_every_line_renders_with_what_the_worker_passes(code):
    """The slots the worker fills, in every language: a slot a translation invented would raise here."""
    done = resolving.Resolved(open=3, resolved=3, failed=0, refused=False)
    none = resolving.Resolved(open=0, resolved=0, failed=0, refused=False)
    refused = resolving.Resolved(open=3, resolved=0, failed=3, refused=True)
    failed = resolving.Resolved(open=3, resolved=0, failed=3, refused=False)
    partial = resolving.Resolved(open=3, resolved=1, failed=2, refused=False)
    said = {key: text for key, text in (resolving.reply(r, lang=code, mention=HANDLE, settings_url=_ORG_PAGE)
                                         for r in (done, none, refused, failed, partial))}
    assert set(said) == set(_KEYS), "each outcome has its own line"
    assert all("{" not in text for text in said.values()), said
    assert _ORG_PAGE in said["x.resolve_permission"]
    for key in ("x.resolve_permission", "x.resolve_failed", "x.resolve_partial"):
        assert _COMMAND in said[key], (code, key)
    assert "3" in said["x.resolve_done"] and "3" in said["x.resolve_failed"]
    assert "1" in said["x.resolve_partial"] and "2" in said["x.resolve_partial"]


def test_the_operator_s_queue_names_the_kind():
    """İş kuyruğu words a job by its kind; a kind with no word would print as its raw key."""
    from diffox.service import delivery_words  # noqa: PLC0415

    assert delivery_words.event_text("issue_comment", "created", KIND_RESOLVE) == "Resolve requested with @"
    assert delivery_words.event_text("issue_comment", "created", KIND_MENTION) == "Requested with @", "the control"
