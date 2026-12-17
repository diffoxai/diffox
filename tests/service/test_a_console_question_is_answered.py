"""The console's question job (`ask_job`) and its store (`ask_store`), which settles a question at no charge.

No network and no model: the repository is a real git repository built once per module and "cloned" by copying it,
and the model is `LLMClient` over a stand-in SDK that answers each request from a script, in the SDK's own block shapes, with
usage the real price table prices (the look's own tests of its question engine do the same). Every row a test reads is read
by its own ids, because the database is shared.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox import pricing  # noqa: E402 - after the importorskip, on purpose
from diffox.config import Config  # noqa: E402
from diffox.llm.client import LLMClient  # noqa: E402
from diffox.service import ask_job, ask_store, handler, queue, states  # noqa: E402
from diffox.service.diary_store import Change, write_change  # noqa: E402
from diffox.service.identity import console_ask_id  # noqa: E402
from diffox.service.worker import WorkerError  # noqa: E402
from tests.service.test_the_diary_summary_job import _handler_world  # noqa: E402
from tests.service import ledger_before  # noqa: E402

pytestmark = pytest.mark.usefixtures("_database_gate")

HAIKU = "claude-haiku-5-5"
I, R = 8_201, 9_301
ASKER = 4_401
_KEY = "AKIA" + "Q3EGRAMDJ4XG7Q2F"   # a shape `security.credentials` masks; split so no scanner reads this file as a leak


class _Stream:
    def __init__(self, response):
        self._response = response

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self._response


class _ScriptedSDK:
    def __init__(self, script):
        self.script, self.requests, self.messages = list(script), [], self

    def stream(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return _Stream(self.script.pop(0))


def _reply(*blocks, stop="tool_use"):
    return SimpleNamespace(content=list(blocks), stop_reason=stop, model=HAIKU,
                           usage=SimpleNamespace(input_tokens=900, output_tokens=120,
                                                 cache_creation_input_tokens=0, cache_read_input_tokens=0))


def _text(s):
    return SimpleNamespace(type="text", text=s)


def _use(name, args, ident):
    return SimpleNamespace(type="tool_use", name=name, input=args, id=ident)


def _git(*argv, cwd):
    subprocess.run(["git", *argv], cwd=cwd, check=True, capture_output=True,
                   env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(cwd),
                        "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@x", "GIT_COMMITTER_NAME": "a",
                        "GIT_COMMITTER_EMAIL": "a@x", "GIT_COMMITTER_DATE": "2026-11-03T10:00:00+00:00",
                        "GIT_AUTHOR_DATE": "2026-11-03T10:00:00+00:00"})


@pytest.fixture(scope="module")
def origin(tmp_path_factory):
    """A repository on `main` with three files, one holding a credential on its line 2. Built once per module: nothing
    writes to it, because `checkout` hands every job a copy."""
    repo = tmp_path_factory.mktemp("question") / "origin"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "env.ts").write_text("export const A = 1;\nexport const INVITE_ONLY = false;\nexport const B = 2;\n",
                                         encoding="utf-8")
    (repo / "deploy.py").write_text(f"REGION = 'eu'\nAWS_ACCESS_KEY_ID = '{_KEY}'\n", encoding="utf-8")
    (repo / "README.md").write_text("# demo\n", encoding="utf-8")
    _git("init", "-q", "-b", "main", cwd=repo)
    _git("add", "-A", cwd=repo)
    _git("commit", "-q", "-m", "first", cwd=repo)
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True,
                         check=True).stdout.strip()
    return repo, sha


@pytest.fixture
def checkout(origin, tmp_path):
    """`ask_job.clone`'s stand-in: a copy of `origin` as the clone, the head it holds, and the calls it was asked for."""
    repo, sha = origin
    asked = []

    def take(name, token):
        asked.append((name, token))
        root = tmp_path / f"clone-{len(asked)}"
        shutil.copytree(repo, root / "repo")
        return ask_job.Checkout(root, ask_job.Head(sha, "2026-11-03", "main"))

    take.asked = asked
    take.sha = sha
    return take


def _install(db, *, metered=True, balance="5.00"):
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, 'acme', 'allowed') "
               "ON CONFLICT (installation_id) DO NOTHING", (I,))
    if metered:
        ledger_before.credit(db, I, balance)


def _ask(db, question="INVITE_ONLY ne yapar?", *, lang="tr", conversation=None, asker=ASKER, repository=R):
    return ask_store.ask(db, installation_id=I, repository_id=repository, repo="acme/app", asked_by_id=asker,
                         asked_by_login="ana", question=question, lang=lang, conversation_id=conversation)


#: The account's own key, as `handler._own_key` hands it: every question here runs on one, since none ever runs on the
#: worker's (`ask_job.run`, `records.held_back`). The client the tests hand is built whatever key it is given.
def _OWN(conn, installation_id):
    return "sk-ant-own-test"


def _job(db, question_id, attempts=1):
    row = db.execute("SELECT delivery_id, event, kind, body FROM webhook_deliveries WHERE delivery_id = %s",
                     (console_ask_id(question_id),)).fetchone()
    return queue.Delivery(delivery_id=row[0], event=row[1], action=None, kind=row[2], body=bytes(row[3]),
                          signature_ok=True, received_at=datetime.now(timezone.utc), attempts=attempts)


def _run(db, question_id, script, checkout, *, tokens=None, attempts=1):
    sdk = _ScriptedSDK(script)
    llm = LLMClient(Config(), client=sdk)
    minted = [] if tokens is None else tokens
    ask_job.run(db, _job(db, question_id, attempts), token_for=lambda i: minted.append(i) or "tok",
                client_for=lambda *key: llm, own_key_for=_OWN, checkout=checkout)
    return sdk, llm


def _charges(db, question_id):
    """The ledger rows of one question's charge, by the reference its writer spelled (`question:<id>`, unique per question
    until cleanup 8d of the own-key program deleted the writer; the rows written before stay)."""
    return db.execute("SELECT installation_id, amount_usd, kind FROM balance_events WHERE reference = %s",
                      (f"question:{int(question_id)}",)).fetchall()


TURKISH = "Hayır: yeni kullanıcı oluşturmayı engellemiyor, varsayılanı kapalı (`src/env.ts:2`). Bu değer bir bayrak."


def _said(text):
    """An answer in a plain-text turn, then the second look at its citations handing it back unchanged."""
    return [_reply(_text(text), stop="end_turn"), _reply(_text(text), stop="end_turn")]


class TestAnswered:
    def test_a_question_is_answered_cited_and_settled_once_at_no_charge(self, db, checkout):
        _install(db)
        qid, conv = _ask(db)
        assert conv == qid, "a first question opens its own conversation"
        tokens = []
        sdk, llm = _run(db, qid, [_reply(_use("read_file", {"path": "src/env.ts"}, "t1"), _use("grep", {"pattern": "X"}, "t2")),
                                  *_said(TURKISH)], checkout, tokens=tokens)
        q = ask_store.one(db, qid)
        assert (q.state, q.shown, q.answer, q.source, q.translated, q.revised) == (
            "answered", "answered", TURKISH, "text", False, False)
        assert (q.branch, q.head_sha, q.tool_calls, q.searches, q.files_read, q.changes_read) == (
            "main", checkout.sha, 2, 1, 1, 0)
        assert [(s["path"], s["start"], s["end"]) for s in q.cited["sources"]] == [("src/env.ts", 2, 2)]
        assert q.cited["code"]["lines"][1] == [2, "export const INVITE_ONLY = false;"]
        cost = llm.dollars()
        assert cost and q.cost_usd == Decimal(str(cost))
        # NOTHING IS CHARGED (cleanup 8d): a measured zero, and the ledger holds the setup's credit and nothing more.
        assert q.charged_usd == Decimal("0") and _charges(db, qid) == []
        assert ledger_before.lines(db, I) == 1, "control: the read sees this installation's own credit"
        assert db.execute("SELECT price_version FROM console_questions WHERE question_id = %s",
                          (qid,)).fetchone()[0] == pricing.ASK.tag
        assert tokens == [I] and checkout.asked == [("acme/app", "tok")]
        assert sdk.requests[0]["model"] == HAIKU and "Write the whole answer in Turkish" in json.dumps(sdk.requests[0]["system"])

    def test_a_job_claimed_again_settles_nothing_and_asks_nothing(self, db, checkout):
        _install(db)
        qid, _ = _ask(db)
        _run(db, qid, _said(TURKISH), checkout)
        sdk, _ = _run(db, qid, [], checkout, attempts=2)
        assert sdk.requests == [] and _charges(db, qid) == [] and len(checkout.asked) == 1
        assert ask_store.one(db, qid).state == "answered", "control: the first claim settled it"

    def test_an_answer_in_english_for_a_turkish_reader_is_translated_on_the_questions_bill(self, db, checkout):
        _install(db)
        qid, _ = _ask(db)
        english = "No: it does not block new users; it is off by default (`src/env.ts:2`). The value is a flag."
        sdk, llm = _run(db, qid, [*_said(english), _reply(_text(TURKISH), stop="end_turn")], checkout)
        q = ask_store.one(db, qid)
        assert (q.answer, q.translated) == (TURKISH, True)
        assert len(sdk.requests) == 3 and "into Turkish" in str(sdk.requests[2]["system"])
        assert english in str(sdk.requests[2]["messages"][0]["content"])
        assert q.cost_usd == Decimal(str(llm.dollars())) and len(llm.usage) == 3, "the translation is the question's cost"

    def test_an_answer_already_in_the_readers_language_is_not_sent_again(self, db, checkout):
        _install(db)
        qid, _ = _ask(db)
        sdk, _ = _run(db, qid, _said(TURKISH), checkout)
        assert len(sdk.requests) == 2 and ask_store.one(db, qid).translated is False, "the answer and its check, no more"

    def test_the_second_look_corrects_a_citation_and_its_call_is_the_questions_cost(self, db, checkout):
        """The answer says line 1 holds the flag; the second look is shown that line and the flag's own (line 2), and its
        correction is what is stored — `revised` true, its cost on the question's bill, its sources the corrected ones."""
        _install(db)
        qid, _ = _ask(db)
        wrong = "INVITE_ONLY varsayılan olarak kapalı (`src/env.ts:1`); ayar `src/env.ts:2` satırında tanımlı."
        right = "INVITE_ONLY varsayılan olarak kapalı (`src/env.ts:2`); ayar `src/env.ts:2` satırında tanımlı."
        sdk, llm = _run(db, qid, [_reply(_text(wrong), stop="end_turn"), _reply(_text(right), stop="end_turn")], checkout)
        q = ask_store.one(db, qid)
        assert (q.answer, q.revised) == (right, True)
        shown = str(sdk.requests[1]["messages"][0]["content"])
        assert "[1] src/env.ts:1\n1\texport const A = 1;" in shown and "export const INVITE_ONLY = false;" in shown
        assert wrong in shown and len(llm.usage) == 2 and q.cost_usd == Decimal(str(llm.dollars()))
        assert [(s["path"], s["start"]) for s in q.cited["sources"]] == [("src/env.ts", 2)]

    def test_a_second_look_that_fails_keeps_the_answer_and_says_it_did_not_run(self, db, checkout):
        _install(db)
        qid, _ = _ask(db)
        _run(db, qid, [_reply(_text(TURKISH), stop="end_turn")], checkout)   # the script runs out at the second look
        q = ask_store.one(db, qid)
        assert (q.state, q.answer, q.revised) == ("answered", TURKISH, None)

    def test_an_answer_that_cites_nothing_is_not_looked_at_again(self, db, checkout):
        _install(db)
        qid, _ = _ask(db, "Bu depoda PDF var mı?")
        sdk, _ = _run(db, qid, [_reply(_text("Hayır, bulamadım: \"pdf\" diye aradım."), stop="end_turn")], checkout)
        assert len(sdk.requests) == 1 and ask_store.one(db, qid).revised is False

    def test_citations_that_cannot_be_read_keep_the_answer_without_sources(self, db, checkout, monkeypatch):
        """Reading the citations is decoration on an answer already written and paid for: when it raises, the answer is
        stored and settled with `cited` NULL ("could not be read"), never turned into a failed question."""
        _install(db)
        qid, _ = _ask(db)
        calls = []
        real = ask_job.engine.cited

        def cited(text, tree, records, **kw):
            calls.append(kw)
            if not kw:   # the job's own call; the second look calls with `most=`
                raise RuntimeError("unreadable tree")
            return real(text, tree, records, **kw)

        monkeypatch.setattr(ask_job.engine, "cited", cited)
        _run(db, qid, _said(TURKISH), checkout)
        q = ask_store.one(db, qid)
        assert (q.state, q.answer, q.cited) == ("answered", TURKISH, None)
        assert {} in calls, "positive control: the job's own call was the one that raised"
        assert q.charged_usd == Decimal("0"), "an answered question is settled (a failed one keeps NULL)"

    def test_the_excerpt_shows_a_cited_credential_masked(self, db, checkout):
        _install(db)
        qid, _ = _ask(db, "Anahtar nerede?")
        _run(db, qid, _said("Anahtar `deploy.py:2` satırında duruyor; değeri burada yazılmaz."), checkout)
        lines = dict((n, t) for n, t in ask_store.one(db, qid).cited["code"]["lines"])
        assert lines[1] == "REGION = 'eu'", "positive control: an ordinary line is kept as it is"
        assert _KEY not in json.dumps(ask_store.one(db, qid).cited) and "AKIA…#" in lines[2]

    def test_a_follow_up_is_asked_with_the_turn_before_it(self, db, checkout):
        _install(db)
        first, conv = _ask(db, "INVITE_ONLY ne yapar?")
        _run(db, first, _said(TURKISH), checkout)
        second, conv2 = _ask(db, "Peki kim ekledi?", conversation=conv)
        assert conv2 == conv and second != first
        sdk, _ = _run(db, second, [_reply(_text("Bilmiyorum; değişiklik günlüğü boş."), stop="end_turn")], checkout)
        sent = sdk.requests[0]["messages"][0]["content"]
        sent = sent if isinstance(sent, str) else json.dumps(sent, ensure_ascii=False)
        assert "Earlier in this conversation" in sent and "Q: INVITE_ONLY ne yapar?" in sent and TURKISH in sent
        assert sent.rstrip().endswith("Peki kim ekledi?")


class TestNotAnswered:
    def test_no_answer_fails_the_question_records_its_cost_and_charges_nothing(self, db, checkout):
        _install(db)
        qid, _ = _ask(db)
        _, llm = _run(db, qid, [_reply(_text(" "), stop="end_turn"), _reply(_text(""), stop="end_turn")], checkout)
        q = ask_store.one(db, qid)
        assert (q.state, q.error, q.answer) == ("failed", "no_answer", None)
        assert q.cost_usd == Decimal(str(llm.dollars())) and q.cost_usd > 0 and q.charged_usd is None
        assert _charges(db, qid) == []

    def test_a_repository_that_cannot_be_read_fails_before_the_model_is_paid(self, db, checkout):
        _install(db)
        qid, _ = _ask(db)

        def refused(name, token):
            raise ask_job.Refused("clone")

        sdk, _ = _run(db, qid, [], refused)
        q = ask_store.one(db, qid)
        assert (q.state, q.error, q.head_sha) == ("failed", "clone", None) and sdk.requests == []
        assert q.cost_usd == 0, "nothing was asked, so what it cost is measured and is nothing"

    def test_a_model_error_is_this_questions_and_named_by_its_class(self, db, checkout):
        _install(db)
        qid, _ = _ask(db)

        class Boom(Exception):
            pass

        class _Raising(_ScriptedSDK):
            def stream(self, **kwargs):
                raise Boom("vendor said no")

        llm = LLMClient(Config(), client=_Raising([]))
        ask_job.run(db, _job(db, qid), token_for=lambda i: "tok", client_for=lambda *key: llm, own_key_for=_OWN, checkout=checkout)
        q = ask_store.one(db, qid)
        assert (q.state, q.error) == ("failed", "model:Boom") and q.branch == "main"
        assert "vendor said no" not in (q.error or ""), "the message is not stored, the class is"

    def test_a_database_failure_is_raised_to_the_worker_and_writes_nothing(self, db, checkout):
        _install(db)
        qid, _ = _ask(db)

        def broken(installation_id):
            raise psycopg.OperationalError("the database went away")

        with pytest.raises(psycopg.OperationalError):
            ask_job.run(db, _job(db, qid), token_for=broken, client_for=lambda *key: None, own_key_for=_OWN, checkout=checkout)
        assert ask_store.one(db, qid).state == "pending"

    def test_a_body_that_is_not_a_questions_is_a_worker_error(self, db, checkout):
        bad = queue.Delivery(delivery_id="console-ask:x", event="console_ask", action=None, kind=states.KIND_CONSOLE_ASK,
                             body=b'{"installation":{"id":1}}', signature_ok=True, received_at=datetime.now(timezone.utc),
                             attempts=1)
        with pytest.raises(WorkerError):
            ask_job.run(db, bad, token_for=lambda i: "tok", client_for=lambda *key: None, own_key_for=_OWN, checkout=checkout)

    def test_a_forgotten_question_is_nothing_to_do(self, db, checkout):
        _install(db)
        qid, _ = _ask(db)
        job = _job(db, qid)
        db.execute("DELETE FROM console_questions WHERE question_id = %s", (qid,))
        ask_job.run(db, job, token_for=lambda i: pytest.fail("no token for a forgotten question"),
                    client_for=lambda *key: None, own_key_for=_OWN, checkout=checkout)
        assert checkout.asked == []


class TestTheStore:
    def test_asking_writes_the_question_and_its_job_in_one_go(self, db):
        _install(db)
        qid, _ = _ask(db)
        state, kind, event, installation, body = db.execute(
            "SELECT state, kind, event, installation_id, body FROM webhook_deliveries WHERE delivery_id = %s",
            (console_ask_id(qid),)).fetchone()
        assert (state, kind, event, installation) == ("pending", "console_ask", "console_ask", I)
        assert ask_store.job_ids(bytes(body)) == (I, qid)
        assert ask_store.one(db, qid).shown == "pending"

    def test_a_blank_or_long_question_and_someone_elses_conversation_are_refused(self, db):
        _install(db)
        with pytest.raises(ValueError):
            _ask(db, "   ")
        with pytest.raises(ValueError):
            _ask(db, "x" * (ask_store.QUESTION_MOST + 1))
        assert _ask(db, "x" * ask_store.QUESTION_MOST)[0], "positive control: the longest question is taken"
        qid, conv = _ask(db)
        with pytest.raises(LookupError):
            _ask(db, "devam", conversation=conv, asker=ASKER + 1)
        with pytest.raises(LookupError):
            _ask(db, "devam", conversation=conv, repository=R + 1)

    def test_a_pending_question_whose_job_the_queue_settled_without_it_shows_as_not_answered(self, db):
        _install(db)
        qid, _ = _ask(db)
        for state, shown in (("claimed", "pending"), ("not_allowed", "failed"), ("failed", "failed"), ("done", "failed")):
            db.execute("UPDATE webhook_deliveries SET state = %s WHERE delivery_id = %s", (state, console_ask_id(qid)))
            assert ask_store.one(db, qid).shown == shown, state
        db.execute("DELETE FROM webhook_deliveries WHERE delivery_id = %s", (console_ask_id(qid),))
        assert ask_store.one(db, qid).shown == "failed", "a job row that is gone leads to no answer"

    def test_a_thumb_is_the_askers_on_an_answered_question_only(self, db, checkout):
        _install(db)
        qid, _ = _ask(db)
        assert not ask_store.set_feedback(db, installation_id=I, question_id=qid, asked_by_id=ASKER, value=1), "pending"
        _run(db, qid, _said(TURKISH), checkout)
        assert not ask_store.set_feedback(db, installation_id=I, question_id=qid, asked_by_id=ASKER + 1, value=1)
        assert ask_store.set_feedback(db, installation_id=I, question_id=qid, asked_by_id=ASKER, value=-1)
        assert ask_store.one(db, qid).feedback == -1
        with pytest.raises(ValueError):
            ask_store.set_feedback(db, installation_id=I, question_id=qid, asked_by_id=ASKER, value=2)

    def test_questions_past_thirty_days_are_forgotten_and_their_charges_stay(self, db, checkout):
        _install(db)
        old, _ = _ask(db, "eski")
        _run(db, old, _said(TURKISH), checkout)
        new, _ = _ask(db, "yeni")
        # `now()` is the transaction's own, so a row at exactly the edge is kept: the old one an hour past it.
        db.execute("UPDATE console_questions SET asked_at = now() - make_interval(days => %s) - interval '1 hour' "
                   "WHERE question_id = %s", (ask_store.KEPT_DAYS, old))
        db.execute("UPDATE console_questions SET asked_at = now() - make_interval(days => %s) + interval '1 hour' "
                   "WHERE question_id = %s", (ask_store.KEPT_DAYS, new))
        # A CHARGE WRITTEN BEFORE CLEANUP 8d, as its writer spelled it: forgetting the question leaves it in the ledger.
        ledger_before.line(db, I, "-0.02", kind="question", reference=f"question:{old}")
        assert ask_store.forget_old(db) >= 1
        assert ask_store.one(db, old) is None and ask_store.one(db, new) is not None
        assert len(_charges(db, old)) == 1

    def test_a_persons_conversations_newest_first_with_what_their_last_question_shows(self, db, checkout):
        _install(db)
        a, conv_a = _ask(db, "birinci")
        _run(db, a, _said(TURKISH), checkout)
        b, conv_b = _ask(db, "ikinci")
        _ask(db, "birincinin devamı", conversation=conv_a)
        _ask(db, "başkasının", asker=ASKER + 1)
        rows = ask_store.conversations(db, installation_id=I, asked_by_id=ASKER)
        assert [(c.conversation_id, c.first, c.questions, c.shown) for c in rows] == [
            (conv_a, "birinci", 2, "pending"), (conv_b, "ikinci", 1, "pending")]
        assert [q.question for q in ask_store.conversation(db, installation_id=I, conversation_id=conv_a,
                                                           asked_by_id=ASKER)] == ["birinci", "birincinin devamı"]
        assert ask_store.conversation(db, installation_id=I, conversation_id=conv_a, asked_by_id=ASKER + 1) == []


class TestTheChangeList:
    def _change(self, sha, *, branch="main", kind="commit", pr=None, title="t", at=None, paths=("a.py",)):
        return Change(installation_id=I, repository_id=R, repo="acme/app", sha=sha, branch=branch, kind=kind,
                      state="final", source="live", pr_number=pr, pending_pr=None, title=title, author_login="ana",
                      author_name="Ana", author_is_bot=False, merged_by_login=None,
                      occurred_at=at or datetime(2026, 11, 1, tzinfo=timezone.utc), utc_offset=0, files_changed=1,
                      additions=1, deletions=0, paths=paths, change_kind=None, review_id=None)

    def test_it_is_the_diarys_settled_rows_of_the_head_branch_newest_first(self, db):
        _install(db)
        t = datetime(2026, 11, 1, tzinfo=timezone.utc)
        write_change(db, self._change("a" * 40, at=t, title="old"))
        write_change(db, self._change("b" * 40, at=t + timedelta(days=1), kind="pr", pr=12, title="feat: x"))
        write_change(db, self._change("c" * 40, at=t + timedelta(days=2), title="fix: y (#13)", kind="pr", pr=13))
        write_change(db, self._change("d" * 40, at=t + timedelta(days=3), branch="dev", title="elsewhere"))
        records_, since = ask_job.change_records(db, installation_id=I, repository_id=R, branch="main")
        assert [(r["sha"], r["subject"], r["date"]) for r in records_] == [
            ("c" * 7, "fix: y (#13)", "2026-11-03"), ("b" * 7, "feat: x (#12)", "2026-11-02"), ("a" * 7, "old", "2026-11-01")]
        assert since == "2026-11-01" and records_[0]["full"] == "c" * 40 and records_[0]["files"] == ["a.py"]

    def test_two_shas_alike_in_seven_characters_are_shown_by_more(self, db):
        _install(db)
        write_change(db, self._change("1234567a" + "0" * 32))
        write_change(db, self._change("1234567b" + "0" * 32, at=datetime(2026, 11, 2, tzinfo=timezone.utc)))
        records_, _ = ask_job.change_records(db, installation_id=I, repository_id=R, branch="main")
        assert [r["sha"] for r in records_] == ["1234567b", "1234567a"]

    def test_an_empty_diary_is_an_empty_list_and_no_date(self, db):
        assert ask_job.change_records(db, installation_id=I, repository_id=R + 7, branch="main") == ([], None)


class TestTheLanguageCheck:
    def test_a_reader_language_text_is_sent_when_it_does_not_read_as_written_in_it(self):
        assert ask_job.needs_translation("This is not Turkish and it is not short either.", "tr")
        assert not ask_job.needs_translation(TURKISH, "tr")

    def test_an_english_reader_gets_a_translation_only_of_another_readers_language(self):
        assert ask_job.needs_translation(TURKISH, "en")
        assert not ask_job.needs_translation("This is English and it reads as English.", "en")


def test_the_worker_routes_a_question_before_the_reviews_keys_and_hands_it_the_question_client(db, monkeypatch):
    _handler_world(monkeypatch)
    seen = {}
    monkeypatch.setattr(ask_job, "run", lambda conn, d, *, token_for, client_for, own_key_for: seen.update(
        kind=d.kind, token=token_for(5), client_for=client_for, own_key_for=own_key_for))
    delivery = queue.Delivery(delivery_id="console-ask:1", event="console_ask", action=None, kind=states.KIND_CONSOLE_ASK,
                              body=b"{}", signature_ok=True, received_at=datetime.now(timezone.utc), attempts=1)
    handler.review_delivery(db, delivery)
    assert seen["kind"] == states.KIND_CONSOLE_ASK and seen["token"] == "minted"
    assert seen["client_for"] is ask_job.client_for_questions
    assert seen["own_key_for"] is handler._own_key_of, "the question is not handed the reader of its installation's key"
    from diffox.llm.envfile import MissingKeyError
    with pytest.raises(MissingKeyError):
        ask_job.client_for_questions()   # `_handler_world` cleared every key: the question fails, and says why
