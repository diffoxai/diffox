"""The API's conversations (`api_ask`): a person's own list and one conversation whole, the answer as data, end to end against
the real schema and a fake GitHub (`tests/service/api_console.py`).

The person (GitHub id 7) owns `acme` (21) and is a member of `beta` (22). GitHub shows them `acme/api` and `acme/web`, and
`acme/infra` to the App alone; the ask switch names every repository. Questions are written by the product's own writer
(`ask_store.ask`) and answered as the job settles them, by hand.
"""
from __future__ import annotations

import json

import pytest

from diffox.service import ask_store, ask_writes, console_ask, diary_access, github
from diffox.service.diary_access import Repo
from tests.service import proto_seed
from tests.service.api_console import Console, refused, settings_for

pytestmark = pytest.mark.usefixtures("_database_gate")

API = "acme/api"
CITED = {"sources": [{"path": "src/env.ts", "start": 2, "end": 2, "written": ["src/env.ts:2"]},
                     {"path": "src/app.ts", "start": 10, "end": 12, "written": ["app.ts:10-12"]}],
         "commits": ["1412945" + "a" * 33],
         "code": {"path": "src/env.ts", "start": 1, "end": 3,
                  "lines": [[1, "a"], [2, "export const INVITE_ONLY = false;"], [3, "b"]]}}
ANSWER = "**No.** It is off (`src/env.ts:2`); see `app.ts:10-12` and `1412945`.\n\n- one\n- `two`"
SHA = "a" * 40


def _world(db, *, asks=("*",), name=API, installed=False, key=True, **settings):
    the = Console(db, settings=settings_for(ask_repos=asks, **settings))
    the.github.install(21, "acme", role="admin")
    if not installed:
        db.execute("INSERT INTO installations (installation_id, account_login, status, installed_at) "
                   "VALUES (21, 'acme', 'allowed', now() - interval '2 days')")
        if key:
            db.execute("INSERT INTO provider_keys (installation_id, provider, sealed, tail) VALUES (21, 'anthropic', "
                       "'v1.sealed.ask-test', 'Q7xa')")
    the.github.repository(21, proto_seed.repo_id(API), name)
    the.github.repository(21, proto_seed.repo_id("acme/web"), "acme/web")
    the.github.repository(21, proto_seed.repo_id("acme/infra"), "acme/infra", person=False)
    the.token = the.tokens()["access_token"]
    return the


@pytest.fixture
def world(db):
    return _world(db)


def _get(the, where: str, /, **query):
    return the.get(f"/api/v1/installations/21/{where}", headers={"Authorization": f"Bearer {the.token}"}, params=query)


def _asked(db, question="INVITE_ONLY ne yapar?", *, asker=7, repo=API, repository_id=None, conversation=None, iid=21,
           minutes_ago=0):
    """A question through the product's own writer, moved back to when it was asked (a test's writes share one `now()`)."""
    qid, conversation_id = ask_store.ask(db, installation_id=iid, repository_id=repository_id or proto_seed.repo_id(repo),
                                         repo=repo, asked_by_id=asker, asked_by_login="mert", question=question, lang="en",
                                         conversation_id=conversation)
    db.execute("UPDATE console_questions SET asked_at = now() - make_interval(mins => %s) WHERE question_id = %s",
               (minutes_ago, qid))
    return qid, conversation_id


def _answer(db, question_id, text, *, cited=None, sha=SHA):
    db.execute("UPDATE console_questions SET state = 'answered', answer = %s, cited = %s::jsonb, branch = 'main', "
               "head_sha = %s, searches = 2, files_read = 3, changes_read = 0, answered_at = now() WHERE question_id = %s",
               (text, json.dumps(cited or {"sources": [], "commits": [], "code": None}), sha, question_id))


# ---- one conversation ----------------------------------------------------------------------------------------------


def test_an_answer_is_data_that_marks_what_today_s_page_marks(world, db):
    qid, conversation = _asked(db)
    _answer(db, qid, ANSWER, cited=CITED)
    answer = _get(world, f"conversations/{conversation}")
    assert answer.status_code == 200, answer.text
    (q,) = answer.json()["questions"]
    assert (q["state"], q["failure"], q["commit"]) == ("answered", None, {"branch": "main", "head_sha": SHA})
    first, listed = q["answer"]["blocks"]
    blob = f"https://github.com/{API}/blob/{SHA}/src/env.ts#L2"
    assert first["type"] == "paragraph" and first["lines"][0] == [
        {"t": "bold", "spans": [{"t": "text", "text": "No."}]},
        {"t": "text", "text": " It is off "},
        {"t": "cite", "n": 1, "path": "src/env.ts", "start": 2, "end": 2, "url": blob},
        {"t": "text", "text": "; see "},
        {"t": "cite", "n": 2, "path": "src/app.ts", "start": 10, "end": 12,
         "url": f"https://github.com/{API}/blob/{SHA}/src/app.ts#L10-L12"},
        {"t": "text", "text": " and "},
        {"t": "commit", "text": "1412945", "sha": "1412945" + "a" * 33,
         "url": f"https://github.com/{API}/commit/{'1412945' + 'a' * 33}"},
        {"t": "text", "text": "."}], "a parenthesis of marks alone loses its brackets, as on today's page"
    assert listed == {"type": "list", "ordered": False,
                      "items": [[{"t": "text", "text": "one"}], [{"t": "code", "text": "two"}]]}
    assert [s["n"] for s in q["answer"]["sources"]] == [1, 2] and q["answer"]["sources"][0]["url"] == blob
    assert [line["cited"] for line in q["answer"]["excerpt"]["lines"]] == [False, True, False]
    assert q["read"] == {"searches": 2, "files": 3, "changes": 0} and q["feedback"] is None


def test_an_answer_carries_text_and_never_markup(world, db):
    qid, conversation = _asked(db, "<script>alert(1)</script>")
    _answer(db, qid, "<img src=x onerror=alert(1)> and `<b>code</b>`")
    (q,) = _get(world, f"conversations/{conversation}").json()["questions"]
    assert q["text"] == "<script>alert(1)</script>"
    assert q["answer"]["blocks"] == [{"type": "paragraph", "lines": [[
        {"t": "text", "text": "<img src=x onerror=alert(1)> and "}, {"t": "code", "text": "<b>code</b>"}]]}], \
        "every character is a span's text, for a console to draw as text"


def test_a_question_not_answered_says_why(world, db):
    for word, code in (("key:refused", "key_refused"), ("key:no_credit", "key_no_credit"),
                       ("key:missing", "key_missing"), ("clone", "repository_unreadable"), ("model:Boom", "other")):
        qid, conversation = _asked(db)
        ask_store.fail(db, qid, error=word)
        (q,) = _get(world, f"conversations/{conversation}").json()["questions"]
        assert (q["state"], q["failure"], q["answer"]) == ("failed", code, None), word
    qid, conversation = _asked(db)
    db.execute("DELETE FROM webhook_deliveries WHERE delivery_id = %s", (f"console-ask:{qid}",))
    (q,) = _get(world, f"conversations/{conversation}").json()["questions"]
    assert (q["state"], q["failure"]) == ("failed", "other"), "a question whose job is gone shows not answered"


def test_a_follow_up_waits_for_the_answer_and_for_an_account_that_is_on(world, db):
    qid, conversation = _asked(db)
    assert _get(world, f"conversations/{conversation}").json()["can_follow_up"] is False, "an answer is coming"
    _answer(db, qid, "Yes.")
    assert _get(world, f"conversations/{conversation}").json()["can_follow_up"] is True
    db.execute("UPDATE installations SET status = 'pending' WHERE installation_id = 21")
    assert _get(world, f"conversations/{conversation}").json()["can_follow_up"] is False


def test_a_conversation_is_its_askers_alone(world, db):
    _, theirs = _asked(db, asker=99)
    _, hidden = _asked(db, repo="acme/infra")
    _, mine = _asked(db)
    for conversation in (theirs, hidden, 999_999_999):
        refused(_get(world, f"conversations/{conversation}"), 404, "not_found")
    assert _get(world, f"conversations/{mine}").status_code == 200, "control"
    # THE SWITCH NO LONGER NAMES ITS REPOSITORY: the same conversation, read by a console whose switch names another.
    refused(_get(_world(db, asks=("acme/web",), installed=True), f"conversations/{mine}"), 404, "not_found")
    world.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    refused(_get(world, f"conversations/{mine}"), 503, "github_unavailable")


# ---- the list ------------------------------------------------------------------------------------------------------


def test_the_list_is_the_askers_own_newest_first_and_the_box_beside_it(world, db):
    _asked(db, asker=99, minutes_ago=1)
    _, old = _asked(db, "first", minutes_ago=30)
    _, new = _asked(db, "second", repo="acme/web", minutes_ago=10)
    _asked(db, "hidden", repo="acme/infra", minutes_ago=5)
    body = _get(world, "conversations").json()
    assert body["state"] == "ok" and [i["conversation_id"] for i in body["items"]] == [new, old]
    assert body["items"][1] == {**body["items"][1], "first_question": "first", "questions": 1, "state": "pending",
                                "repository": {"repository_id": proto_seed.repo_id(API), "full_name": API}}
    assert [r["full_name"] for r in body["ask"]["repositories"]] == ["acme/web", API], "the last asked about first"
    assert [i["conversation_id"] for i in _get(world, "conversations", limit="1").json()["items"]] == [new]
    refused(_get(world, "conversations", limit=str(ask_store.CONVERSATIONS_MOST + 1)), 400, "validation_failed")


def test_the_list_says_when_it_was_cut_and_never_answers_more_than_was_asked(world, db, monkeypatch):
    """Two of the person's own in sight, one hidden and one another person's: the count is of what the list may hold."""
    _asked(db, asker=99, minutes_ago=1)
    _, old = _asked(db, "first", minutes_ago=30)
    _, new = _asked(db, "second", repo="acme/web", minutes_ago=10)
    _asked(db, "hidden", repo="acme/infra", minutes_ago=5)
    whole = _get(world, "conversations").json()
    assert ([i["conversation_id"] for i in whole["items"]], whole["limited"]) == ([new, old], False)
    exact = _get(world, "conversations", limit="2").json()
    assert ([i["conversation_id"] for i in exact["items"]], exact["limited"]) == ([new, old], False), \
        "as many as were asked for and no more behind them: nothing was cut"
    cut = _get(world, "conversations", limit="1").json()
    assert ([i["conversation_id"] for i in cut["items"]], cut["limited"]) == ([new], True)
    # the most a request may ask for is the most the list ever answers, and it says so when there is one more
    monkeypatch.setattr(ask_store, "CONVERSATIONS_MOST", 1)
    capped = _get(world, "conversations").json()
    assert ([i["conversation_id"] for i in capped["items"]], capped["limited"]) == ([new], True)


def test_a_renamed_repository_keeps_its_conversations(db):
    """Matched by the repository's id, which a rename keeps: by its name, the conversation asked under the old one fell out of
    the list and would not open, while the box still offered the repository."""
    _, conversation = _asked(db, repo="acme/old-name", repository_id=proto_seed.repo_id(API))
    the = _world(db, name=API)
    items = _get(the, "conversations").json()["items"]
    assert [(i["conversation_id"], i["repository"]["full_name"]) for i in items] == [(conversation, API)]
    assert _get(the, f"conversations/{conversation}").json()["repository"]["full_name"] == API


def test_a_list_github_did_not_give_is_said(world):
    world.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    body = _get(world, "conversations").json()
    assert (body["state"], body["items"], body["ask"]) == ("unreadable", None, None)
    assert "limited" in body and body["limited"] is None, "a list that was not read was not cut either: not `false`"


def test_a_hex_word_two_commits_begin_is_code_and_never_a_guess():
    """A commit is linked only where exactly one the change list read begins with the word (`console_ask.answer_blocks`):
    two such commits leave it code, on both consoles."""
    cited = {"sources": [], "commits": ["deadbee" + "1" * 33, "deadbee" + "2" * 33, "cafe123" + "0" * 33]}
    (line,) = console_ask.answer_blocks("`deadbee` and `cafe123`", cited, repo=API, head_sha=SHA)[0]["lines"]
    assert line[0] == {"t": "code", "text": "deadbee"}
    assert line[2]["t"] == "commit" and line[2]["sha"] == "cafe123" + "0" * 33, "control: one commit, one link"



# ---- asking --------------------------------------------------------------------------------------------------------


def _ask(the, body):
    return the.post("/api/v1/installations/21/questions", headers={"Authorization": f"Bearer {the.token}"}, json=body)


def _rows(db) -> tuple:
    """`(questions, actions)` written for account 21."""
    return (db.execute("SELECT count(*) FROM console_questions WHERE installation_id = 21").fetchone()[0],
            db.execute("SELECT action, target, after FROM actions WHERE installation_id = 21 ORDER BY seq").fetchall())


def test_a_question_is_asked_and_its_row_names_it_never_its_text(world, db):
    asked = _ask(world, {"repository_id": proto_seed.repo_id(API), "text": "  what does INVITE_ONLY do?  ", "lang": "tr"})
    assert asked.status_code == 202, asked.text
    got = asked.json()
    assert got["kind"] == "question" and got["conversation_id"] == got["question_id"]
    q = ask_store.one(db, got["question_id"])
    assert (q.question, q.lang, q.repository_id, q.asked_by_id) == ("what does INVITE_ONLY do?", "tr",
                                                                      proto_seed.repo_id(API), 7)
    _count, actions = _rows(db)
    assert actions == [("question_asked", API, {"repository_id": proto_seed.repo_id(API), "question_id": got["question_id"],
                                                "conversation_id": got["conversation_id"]})]
    assert "INVITE_ONLY" not in json.dumps(actions), "the row never holds the question's text"
    follow = {"repository_id": proto_seed.repo_id(API), "text": "and then?", "conversation_id": got["conversation_id"]}
    refused(_ask(world, follow), 409, "answer_pending")
    assert _rows(db)[0] == 1 and len(_rows(db)[1]) == 1, "a follow-up while the answer is coming writes nothing"
    _answer(db, got["question_id"], "It is off.")
    again = _ask(world, follow)
    assert again.status_code == 202 and again.json()["conversation_id"] == got["conversation_id"], again.text


def test_each_refusal_is_named_and_writes_nothing(world, db, monkeypatch):
    rid = proto_seed.repo_id(API)
    _, theirs = _asked(db, asker=99, minutes_ago=5)
    before = _rows(db)
    for body, status, code in (
            ({"repository_id": rid, "text": "   "}, 400, "question_empty"),
            ({"repository_id": rid, "text": "x" * (ask_store.QUESTION_MOST + 1)}, 400, "question_too_long"),
            ({"repository_id": rid, "text": "and?", "conversation_id": theirs}, 404, "not_found"),
            ({"repository_id": proto_seed.repo_id("acme/infra"), "text": "hidden?"}, 404, "not_found"),
            ({"repository_id": rid, "text": "x", "model": "big"}, 400, "validation_failed"),
            ({"repository_id": rid, "text": "x", "lang": "xx"}, 400, "validation_failed"),
            ({"repository_id": str(rid), "text": "x"}, 400, "validation_failed")):
        refused(_ask(world, body), status, code)
    monkeypatch.setattr(ask_store, "ASKED_PER_HOUR_MOST", 1)
    _asked(db, minutes_ago=5)
    refused(_ask(world, {"repository_id": rid, "text": "one more?"}), 429, "ask_rate_limited")
    monkeypatch.setattr(ask_store, "ASKED_PER_HOUR_MOST", 60)
    db.execute("DELETE FROM provider_keys WHERE installation_id = 21")
    refused(_ask(world, {"repository_id": rid, "text": "no key?"}), 409, "key_missing")
    db.execute("UPDATE installations SET status = 'pending' WHERE installation_id = 21")
    asked_github = len(world.github.requested)
    refused(_ask(world, {"repository_id": rid, "text": "not on?"}), 409, "account_not_allowed")
    assert len(world.github.requested) == asked_github, "an account that is not on is said before GitHub is asked"
    assert _rows(db)[1] == before[1], "no refusal writes a row"


def test_a_question_asks_github_now(world, db):
    rid = proto_seed.repo_id(API)
    del world.github.memberships["acme"]
    refused(_ask(world, {"repository_id": rid, "text": "still mine?"}), 404, "not_found")
    world.github.memberships["acme"] = ("active", "admin")
    world.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    refused(_ask(world, {"repository_id": rid, "text": "still mine?"}), 503, "github_unavailable")
    world.github.listing_refusal = None
    assert _rows(db) == (0, []), "no refusal writes a question or a row"
    assert _ask(world, {"repository_id": rid, "text": "still mine?"}).status_code == 202, "control"


def test_the_command_to_scan_starts_the_code_scan_and_asks_nothing(db):
    the = _world(db, scan_repos=("*",), code_scan_repos=(API,))
    started = _ask(the, {"repository_id": proto_seed.repo_id(API), "text": "Scan the code", "lang": "en"})
    assert started.status_code == 202 and started.json()["kind"] == "code_scan" and started.json()["created"], started.text
    trigger, = db.execute("SELECT trigger FROM code_scans WHERE scan_id = %s", (started.json()["scan_id"],)).fetchone()
    assert trigger == "ask" and _rows(db)[0] == 0, "no question was put to the model"
    assert [a[0] for a in _rows(db)[1]] == ["code_scan_requested"]
    asked = _ask(the, {"repository_id": proto_seed.repo_id("acme/web"), "text": "Scan the code"})
    assert asked.json()["kind"] == "question", "control: for a repository the code switch leaves out it is a question"


def test_a_follow_up_takes_its_conversations_turn(world, db):
    """Two follow-ups pressed together each read no answer coming before either was written: a follow-up
    holds its conversation's lock (`ask_writes.ASK_LOCK`) to its transaction's end, so the second waits and reads the first's
    question. A new conversation, the control, takes none."""
    def held() -> int:
        return db.execute("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = %s "
                          "AND pid = pg_backend_pid()", (ask_writes.ASK_LOCK,)).fetchone()[0]

    actor = {"actor_kind": "customer", "actor_login": "mert", "actor_github_id": 7}
    repo = Repo(proto_seed.repo_id(API), API, "main")
    first = ask_writes.ask(db, installation_id=21, repo=repo, text="first?", lang="en", conversation_id=None, actor=actor)
    assert first.outcome == ask_writes.ASKED and held() == 0, "control: a new conversation waits behind nothing"
    second = ask_writes.ask(db, installation_id=21, repo=repo, text="second?", lang="en",
                            conversation_id=first.conversation_id, actor=actor)
    assert second.outcome == ask_writes.PENDING and held() == 1


# ---- the thumb -----------------------------------------------------------------------------------------------------


def _thumb(the, question_id: int, value=None):
    where = f"/api/v1/installations/21/questions/{question_id}/feedback"
    headers = {"Authorization": f"Bearer {the.token}"}
    return the.delete(where, headers=headers) if value is None else the.put(where, headers=headers, json={"value": value})


def test_a_thumb_is_put_replaced_and_taken_back(world, db):
    qid, conversation = _asked(db)
    _answer(db, qid, "Yes.")
    up = _thumb(world, qid, "up")
    assert up.status_code == 200 and up.json() == {"question_id": qid, "feedback": "up"}, up.text
    assert _thumb(world, qid, "down").json()["feedback"] == "down" and ask_store.one(db, qid).feedback == -1
    gone = _thumb(world, qid)
    assert gone.json() == {"question_id": qid, "feedback": None} and ask_store.one(db, qid).feedback is None
    assert _get(world, f"conversations/{conversation}").json()["questions"][0]["feedback"] is None


def test_a_thumb_reaches_only_the_askers_answer_about_a_repository_they_may_ask_about(world, db):
    theirs, _ = _asked(db, asker=99)
    _answer(db, theirs, "Theirs.")
    pending, _ = _asked(db, "still coming?")
    hidden, _ = _asked(db, repo="acme/infra")
    _answer(db, hidden, "Hidden.")
    mine, _ = _asked(db, "mine?")
    _answer(db, mine, "Mine.")
    for question_id in (theirs, pending, hidden, 999_999_999):
        refused(_thumb(world, question_id, "up"), 404, "not_found")
    for bad in ({"value": "sideways"}, {"value": "up", "note": "x"}):
        refused(world.put(f"/api/v1/installations/21/questions/{mine}/feedback",
                          headers={"Authorization": f"Bearer {world.token}"}, json=bad), 400, "validation_failed")
    refused(_thumb(_world(db, asks=("acme/web",), installed=True), mine, "up"), 404, "not_found")
    del world.github.memberships["acme"]
    refused(_thumb(world, mine, "up"), 404, "not_found")
    world.github.memberships["acme"] = ("active", "admin")
    world.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    refused(_thumb(world, mine, "up"), 503, "github_unavailable")
    world.github.listing_refusal = None
    diary_access._CACHE.clear()
    assert [ask_store.one(db, q).feedback for q in (theirs, hidden, mine)] == [None, None, None], "no refusal writes one"
    assert _thumb(world, mine, "up").status_code == 200, "control: the asker's answer, about a repository they may ask about"
