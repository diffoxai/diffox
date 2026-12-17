"""The handler writes the change line's sentence from the code, beside the engine, and falls back to the engine's when it cannot.

The call is `tests/service/test_the_change_sentence_from_the_code.py`'s, the decision and the label are
`tests/comment/test_the_sentence_from_the_code.py`'s; this is the wire between them and the review: when the call starts, what it
is handed, what the line draws, what the row, the bill and the journal keep.

No model API and no network: the model is `diary_fakes._Model` answering E3's replies, GitHub is the file list of E3's c16
(`handler._CHANGE_SENTENCE_GITHUB`), and the reader seat's translation is the stage the other change-line tests already fake.
"""
from __future__ import annotations

import json
import threading

import pytest

from diffox.comment import change_line
from diffox.service import change_sentence, diary, handler, records
from diffox.service import diary_summary as ds
from diffox.service.records import _ReviewKey, review_id_for_delivery
from tests.service.diary_e3 import e3, e3_cost
from tests.service.diary_fakes import Died, Said, _Model, usage_row
from tests.service.test_handler import HELD_KEY, _RESOLVED_HEAD, _USAGE, _installed, _review, _runner, seeded  # noqa: F401
from tests.service.test_the_change_sentence_from_the_code import _C16, _FILES, _Gh, _too_many_words
from tests.service.test_the_diary_summary_job import _refusals

pytestmark = pytest.mark.usefixtures("_database_gate")

_INTENT = {"summary": "Adds a configurable limit on the number of anonymous devices.", "change_type": "feature"}
_WITH_INTENT = {**_USAGE, "intent": _INTENT}
_ENGLISH = json.loads(e3("c16", "en").text)["summary"]
_TURKISH = json.loads(e3("c16", "tr").text)["summary"]
_TRANSLATED = "Anonim cihaz sayısı için yapılandırılabilir bir sınır ekler."
#: THE READER'S OWN STAGE (`handler._change_sentence`), taken before `_World` replaces it with a fake that asks nothing: a test that
#: wants the translation's calls on the same review as the code sentence's puts this back.
_REAL_CHANGE_SENTENCE = handler._change_sentence


def _rid(head="abc123") -> str:
    return review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head))


def _stored(conn, head="abc123") -> dict:
    return conn.execute("SELECT usage FROM reviews WHERE review_id = %s", (_rid(head),)).fetchone()[0]


def _pull_request(*, title=_C16["title"], body=_C16["body"], event="pull_request", **sizes) -> bytes:
    """A delivery's body carrying the pull request's own words, as GitHub sends them: title, description and the three counts."""
    words = {"number": 12, "title": title, "body": body}
    if event == "pull_request":
        pull = {**words, "head": {"sha": "abc123"}, "base": {"ref": "main"}, "changed_files": sizes.get("files", _C16["n_files"]),
                "additions": _C16["additions"], "deletions": _C16["deletions"]}
        return json.dumps({"installation": {"id": 7}, "repository": {"full_name": "acme/widgets"},
                           "pull_request": pull}).encode()
    return json.dumps({"installation": {"id": 7}, "repository": {"full_name": "acme/widgets"},
                       "issue": {**words, "pull_request": {}}, "comment": {"id": 77, "body": "@diffox-ai review"}}).encode()


class _World:
    """One review of one pull request with the model and GitHub faked: what the model was asked, what the line drew."""

    def __init__(self, monkeypatch, tmp_path, conn, *model_script, gh=None, lines=200, language=None):
        self.conn, self.tmp_path, self.monkeypatch = conn, tmp_path, monkeypatch
        # THE FAKE'S ROWS CARRY THE STAGE AND LABEL THE CALLER OPENED, as the real client's do (`diary_fakes.usage_row`), so a
        # call made outside `_stage("summary")` is a row of stage `unknown` and not of the bill's `summary`.
        self.model = _Model(*model_script)
        self.gh = gh or _Gh()
        self.built: list = []
        self.translated: list = []
        self.posted: list = []
        monkeypatch.setattr(handler, "_changed_lines", lambda payload: lines)
        monkeypatch.setattr(handler, "_CHANGE_SENTENCE_GITHUB", self.gh)

        def mechanical(**kw):
            self.built.append(kw)
            return self.model, kw["model"]

        monkeypatch.setattr(handler, "_mechanical_client", mechanical)

        def reader(text, lang, **kw):
            self.translated.append((text, lang))
            return change_line.Sentence(attempted=True, text=_TRANSLATED, dollars=0.0021, seconds=2.6)

        monkeypatch.setattr(handler, "_change_sentence", reader)

    def review(self, *, body=None, event="pull_request", usage=_WITH_INTENT, **kw):
        def post(*a, **k):
            self.posted.append(k)
            return 4242

        _review(self.conn, self.tmp_path, monkeypatch=self.monkeypatch, usage=usage, posted=post,
                body=_pull_request() if body is None else body, event=event, anthropic_api_key="sk-ant-not-a-real-key", **kw)
        return self.posted[-1]


@pytest.fixture()
def language(admin):
    def choose(code):
        _installed(admin, lang=code)
    try:
        yield choose
    finally:
        admin.execute("DELETE FROM installations WHERE installation_id = 7")


# --- the good path ------------------------------------------------------------------------------------------------------

def test_a_first_review_writes_its_line_from_the_code_in_the_installations_language_and_asks_no_reader(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("tr")
    world = _World(monkeypatch, tmp_path, seeded, e3("c16", "tr"))
    posted = world.review()

    assert posted["change"] == {"type": "bugfix", "text": _TURKISH, "basis": "code"}, "kind `fix` is the line's `bugfix`"
    assert world.translated == [], "a sentence written in the language needs no reader"
    line = posted["report"]["change_line"]
    assert line == {"shown": True, "why_not": None, "lang": "tr", "source": _TURKISH, "sentence": _TURKISH, "kind": "bugfix",
                    "carried": False, "basis": "code", "first_round": True}
    assert _stored(seeded)["change_line"] == line, "the row holds what the page was drawn from"
    # THE REQUEST: the diary's seat, no thinking, its ceiling, the title, the files and the excerpt (not the description), in Turkish.
    (asked,) = world.model.calls
    assert (asked["model"], asked["think"], asked["max_tokens"]) == (diary.SUMMARY_MODEL, False, ds.MAX_TOKENS)
    assert _C16["title"] in asked["user"] and _FILES[0].filename in asked["user"]
    assert _C16["body"][:100] not in asked["user"], "the description is the author's framing and is not sent"
    assert asked["user"].startswith("Language: Turkish\n\n")
    assert world.built == [{"anthropic_api_key": HELD_KEY, "anthropic_backup_key": None,
                            "model": diary.SUMMARY_MODEL}], "on the account's own key, with no backup behind it"


def test_the_call_is_on_the_bill_in_llm_calls_and_in_its_own_record(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("tr")
    world = _World(monkeypatch, tmp_path, seeded, e3("c16", "tr"))
    world.review()
    stored = _stored(seeded)
    price = e3_cost("c16", "tr")
    assert stored["change_sentence"] == {"asked": True, "wrote": True, "why_not": None, "calls": 1,
                                         "dollars": pytest.approx(price, rel=0.05), "seconds": stored["change_sentence"]["seconds"],
                                         "reasons": [], "lang": "tr"}
    assert isinstance(stored["change_sentence"]["seconds"], float)
    assert stored["stages"]["summary"] == {"dollars": pytest.approx(price, rel=0.05), "calls": 1}
    rows = seeded.execute("SELECT stage, count(*) FROM llm_calls WHERE review_id = %s GROUP BY stage", (_rid(),)).fetchall()
    assert ("summary", 1) in rows, "the call's own usage row, labelled with the stage the bill names it by"
    assert "stages_partial" not in stored


def test_the_reviews_installation_token_reaches_the_stages_github_read(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """The one GitHub read the stage makes is made with the token the review minted for ITS installation (`token_for`), as the
    review's own reads are. A stage started with a token of another installation, or a stale or empty one, reads nothing GitHub
    accepts, and the line is then the engine's with a reason (`github_401`) that says nothing is wrong with the pull request."""
    language("en")
    minted: list = []

    def token_for(installation_id):
        minted.append(installation_id)
        return f"ghs-minted-for-{installation_id}"

    world = _World(monkeypatch, tmp_path, seeded, e3("c16", "en"))
    world.review(token_for=token_for)
    assert minted and set(minted) == {7}, "positive control: the review minted for its own installation and for no other"
    assert world.gh.asked == [dict(token=token_for(7), repo="acme/widgets", number=12, limit=ds.FILES_READ)]


def test_the_call_is_made_while_the_engine_runs_and_not_after_it(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """The engine's command is not let to return until the model has been asked: a call made after the engine would deadlock
    this test, and one made beside it does not. The time the call adds to the review is then none, whatever it takes."""
    language("tr")
    world = _World(monkeypatch, tmp_path, seeded, e3("c16", "tr"))
    asked = threading.Event()
    complete = world.model.complete_text

    def signalling(**kw):
        asked.set()
        return complete(**kw)

    world.model.complete_text = signalling
    inner = _runner(tmp_path, usage=_WITH_INTENT)
    seen_when_the_engine_ran: list = []

    def run(argv, **kw):
        if argv[0] == "diffox" and argv[1] == "review":
            seen_when_the_engine_ran.append(asked.wait(10))
        return inner(argv, **kw)

    world.review(run_override=run)
    assert seen_when_the_engine_ran == [True], "the model had been asked by the time the engine was run"


# --- the fallback ---------------------------------------------------------------------------------------------------------

def test_two_unusable_replies_fall_back_to_the_engines_sentence_with_the_old_label_and_say_why(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("en")
    world = _World(monkeypatch, tmp_path, seeded, _too_many_words(), *[Said("{", 100, 3)] * (diary.SUMMARY_CALLS - 1))
    posted = world.review()
    assert posted["change"] == {"type": "feature", "text": _INTENT["summary"]}, "no basis: the author's label"
    assert "basis" not in posted["report"]["change_line"]
    assert len(world.model.calls) == diary.SUMMARY_CALLS
    record = _stored(seeded)["change_sentence"]
    assert (record["asked"], record["wrote"], record["why_not"], record["calls"], record["reasons"]) == (
        True, False, "invalid", diary.SUMMARY_CALLS, ["words", "not_json"]), "the record keeps the first two reasons"
    assert record["dollars"] == pytest.approx(sum(row["cost"] for row in world.model.rows))
    assert _stored(seeded)["stages"]["summary"]["calls"] == diary.SUMMARY_CALLS, "every call was paid for"


def test_a_non_english_fallback_puts_the_engines_sentence_into_the_language_as_it_always_did(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("tr")
    world = _World(monkeypatch, tmp_path, seeded, *[_too_many_words() for _ in range(diary.SUMMARY_CALLS)])
    posted = world.review()
    assert world.translated == [(_INTENT["summary"], "tr")]
    assert posted["change"] == {"type": "feature", "text": _TRANSLATED}
    assert "basis" not in posted["report"]["change_line"]
    assert posted["report"]["change_line"]["source"] == _INTENT["summary"]


@pytest.mark.parametrize("name", ["credit balance 400", "429", "401"])
def test_an_api_refusal_is_a_fallback_and_nothing_is_raised_and_nothing_is_billed(
        seeded, language, tmp_path, monkeypatch, name):  # noqa: F811
    language("en")
    world = _World(monkeypatch, tmp_path, seeded, _refusals()[name])
    posted = world.review()
    assert posted["change"] == {"type": "feature", "text": _INTENT["summary"]}
    record = _stored(seeded)["change_sentence"]
    assert (record["asked"], record["wrote"], record["why_not"], record["calls"], record["dollars"]) == (
        False, False, "organisation", None, None)
    assert "summary" not in _stored(seeded)["stages"], "no call was made: the stage is absent and not a zero"


def test_a_stream_that_died_after_it_opened_is_a_call_with_no_price_and_the_bill_says_so(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    import anthropic

    from tests.service.test_the_diary_summary_job import _REQUEST

    language("en")
    world = _World(monkeypatch, tmp_path, seeded, *[Died(anthropic.APIConnectionError(request=_REQUEST), opened=True)
                                                   for _ in range(diary.SUMMARY_CALLS)])
    world.review()
    stored = _stored(seeded)
    assert stored["change_sentence"]["calls"] == diary.SUMMARY_CALLS and stored["change_sentence"]["dollars"] is None
    assert stored["stages"]["summary"] == {"dollars": None, "calls": diary.SUMMARY_CALLS}, "unpriced, which is not free"


def test_no_client_is_a_fallback_that_says_so_and_asks_nothing(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("en")
    world = _World(monkeypatch, tmp_path, seeded)

    def no_key(**kw):
        raise RuntimeError("the vendor's words are not kept")

    monkeypatch.setattr(handler, "_mechanical_client", no_key)
    posted = world.review()
    assert posted["change"] == {"type": "feature", "text": _INTENT["summary"]}
    record = _stored(seeded)["change_sentence"]
    assert (record["asked"], record["why_not"], record["calls"], record["dollars"]) == (False, "no_client", None, None)
    assert record["why_not"] in change_sentence.WHY_NOT, "the handler's own word is in the closed vocabulary"
    assert world.model.calls == [] and world.gh.asked == []


def test_a_stage_that_died_or_never_came_back_is_recorded_and_marks_the_bill_a_floor(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("en")
    world = _World(monkeypatch, tmp_path, seeded, e3("c16", "en"))
    release = threading.Event()

    def never(**kw):
        release.wait(30)
        return e3("c16", "en").text

    world.model.complete_text = never
    monkeypatch.setattr(handler, "READER_STAGE_DEADLINE_S", 0.2)
    try:
        posted = world.review()
    finally:
        release.set()
    assert posted["change"] == {"type": "feature", "text": _INTENT["summary"]}
    record = _stored(seeded)["change_sentence"]
    assert (record["asked"], record["wrote"], record["why_not"], record["calls"], record["dollars"]) == (
        None, False, "late", None, None), "nobody can say whether a call was made: not False, not a zero"
    assert record["why_not"] in change_sentence.WHY_NOT, "the handler's own word is in the closed vocabulary"
    assert _stored(seeded)["stages_partial"] is True, "a call may have been paid for and is on no bill"


@pytest.mark.parametrize("raised", ["before_a_call", "after_a_paid_call"])
def test_a_stage_that_raised_after_it_started_is_recorded_died_and_marks_the_bill_a_floor(
        seeded, language, tmp_path, monkeypatch, capsys, raised):  # noqa: F811
    """`died` IS ALSO WHAT THE STAGE ITSELF ENDS WITH when `change_sentence.write` raises what it promises not to
    (`_change_from_code` catches it and hands back a `Stage` whose `attempted` is `None`), and not only what a thread that never
    came back is read as. Nobody can say whether a call was made or paid for, so the bill is a floor here as it is for `late` —
    and no price is invented for it. The healthy ending's control is
    `test_the_call_is_on_the_bill_in_llm_calls_and_in_its_own_record`, which reads no `stages_partial` at all."""
    language("en")
    if raised == "before_a_call":
        # GITHUB RAISING WHAT IS NOT ITS OWN ERROR: `write` catches `GitHubError` and nothing else, so this reaches the handler.
        world = _World(monkeypatch, tmp_path, seeded, e3("c16", "en"), gh=_Gh(raises=RuntimeError("the vendor's words")))
    else:
        world = _World(monkeypatch, tmp_path, seeded, e3("c16", "en"))

        def spends_then_raises(client, **kw):
            client.complete_text(system="s", user="u", model=diary.SUMMARY_MODEL, think=False, max_tokens=ds.MAX_TOKENS)
            raise RuntimeError("the vendor's words")

        monkeypatch.setattr(change_sentence, "write", spends_then_raises)
    posted = world.review()
    # POSITIVE CONTROL: the two cases differ in what they were set up to differ in, a call that was paid for and one never made.
    assert len(world.model.calls) == (1 if raised == "after_a_paid_call" else 0)
    stored = _stored(seeded)
    record = stored["change_sentence"]
    assert (record["asked"], record["wrote"], record["why_not"], record["calls"], record["dollars"], record["reasons"]) == (
        None, False, "died", None, None, ["RuntimeError"]), "nobody can say whether a call was made: not False, not a zero"
    assert record["why_not"] in change_sentence.WHY_NOT, "the word is in the closed vocabulary"
    assert stored["stages_partial"] is True, "a call may have been paid for and is on no bill"
    assert "summary" not in stored["stages"], "no price is invented for a stage nobody can price"
    assert posted["change"] == {"type": "feature", "text": _INTENT["summary"]}, "and the line is the engine's"
    journal = capsys.readouterr().err
    assert "diffox: the change sentence died (RuntimeError)" in journal and "the vendor's words" not in journal


def test_the_code_sentences_rows_carry_their_own_label_and_the_translations_carry_none(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """BOTH KINDS OF CALL ARE THE BILL'S `summary`, and `llm_calls` has to tell them apart. This review makes both: the call from
    the code fails (every reply unusable), so the engine's sentence goes through the reader, which is the real stage over a reader
    that leaves the row its call would have left."""
    language("tr")
    world = _World(monkeypatch, tmp_path, seeded, *[_too_many_words() for _ in range(diary.SUMMARY_CALLS)])
    monkeypatch.setattr(handler, "_change_sentence", _REAL_CHANGE_SENTENCE)

    def reader_sentence(sentence, lang, *, client, model=None, **kw):
        client._append(usage_row(model, 300, input_tokens=420, output_tokens=60, stop_reason="end_turn"))
        return change_line.Sentence(attempted=True, text=_TRANSLATED, dollars=0.0021, seconds=2.6)

    monkeypatch.setattr(change_line, "reader_sentence", reader_sentence)
    posted = world.review()
    assert posted["change"] == {"type": "feature", "text": _TRANSLATED}, "positive control: the translation ran, after the code's"
    assert len(world.model.calls) == diary.SUMMARY_CALLS
    rows = seeded.execute("SELECT stage, label, count(*) FROM llm_calls WHERE review_id = %s GROUP BY stage, label "
                          "ORDER BY label NULLS LAST", (_rid(),)).fetchall()
    assert rows == [("summary", change_sentence.LABEL, diary.SUMMARY_CALLS), ("summary", None, 1)], rows
    assert change_sentence.LABEL, "a label that is empty is no label"


# --- when it does not run -------------------------------------------------------------------------------------------------

def test_a_small_change_makes_no_call_and_leaves_no_record_but_the_lines_own_reason(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("en")
    world = _World(monkeypatch, tmp_path, seeded, e3("c16", "en"), lines=change_line.SMALL_CHANGE_LINES - 1)
    posted = world.review()
    assert posted["change"] is None and posted["report"]["change_line"]["why_not"] == "small_change"
    assert world.model.calls == [] and world.gh.asked == [] and world.built == []
    assert "change_sentence" not in _stored(seeded)
    # POSITIVE CONTROL: the same review over the size rule calls.
    again = _World(monkeypatch, tmp_path / "again", seeded, e3("c16", "en"), lines=change_line.SMALL_CHANGE_LINES)
    (tmp_path / "again").mkdir()
    seeded.execute("DELETE FROM reviews WHERE review_id = %s", (_rid(),))
    again.review()
    assert len(again.model.calls) == 1


def test_a_later_round_carries_a_code_sentence_with_its_label_and_makes_no_call(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    from tests.service.test_handler import _completed

    language("tr")
    seeded.execute("DELETE FROM reviews WHERE review_id IN (%s, %s)", (_rid(), _rid("an-earlier-head")))
    _completed(seeded, head="an-earlier-head", published=True)
    earlier = {"shown": True, "why_not": None, "lang": "tr", "source": _TURKISH, "sentence": _TURKISH, "kind": "bugfix",
               "carried": False, "basis": "code", "first_round": True}
    records.record_change_line(seeded, _rid("an-earlier-head"), earlier)
    world = _World(monkeypatch, tmp_path, seeded, e3("c16", "tr"))
    posted = world.review()
    assert posted["change"] == {"type": "bugfix", "text": _TURKISH, "basis": "code"}
    assert posted["report"]["change_line"]["carried"] is True and posted["report"]["change_line"]["basis"] == "code"
    assert world.model.calls == [] and world.built == [] and world.translated == [], "carried: nothing is bought"
    assert "change_sentence" not in _stored(seeded)


def test_the_description_is_not_sent_on_a_mention_or_on_a_pull_requests_own_event_and_neither_is_left_without_a_sentence(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("en")
    sentinel = "DESC-SENTINEL-7f3"
    # A MENTION CARRYING NO DESCRIPTION used to keep the engine's sentence (`no_body`); the description is not read, so it writes.
    mention = _pull_request(body=None, event="issue_comment")
    world = _World(monkeypatch, tmp_path, seeded, e3("c16", "en"))
    posted = world.review(event="issue_comment", body=mention)
    assert posted["change"]["basis"] == "code"
    record = _stored(seeded, _RESOLVED_HEAD)["change_sentence"]       # a mention names no commit: the stub resolves one
    assert (record["asked"], record["why_not"]) == (True, None)
    # THE CONTROLS: a description with the sentinel is not sent, on a mention and on a pull request's own event, and the title is.
    seeded.execute("DELETE FROM reviews WHERE review_id = %s", (_rid(_RESOLVED_HEAD),))
    with_body = _World(monkeypatch, tmp_path / "b", seeded, e3("c16", "en"))
    (tmp_path / "b").mkdir()
    assert with_body.review(event="issue_comment", body=_pull_request(event="issue_comment", body=sentinel))["change"]["basis"] == "code"
    assert _C16["title"] in with_body.model.calls[0]["user"] and sentinel not in with_body.model.calls[0]["user"]
    seeded.execute("DELETE FROM reviews WHERE review_id = %s", (_rid(_RESOLVED_HEAD),))
    own = _World(monkeypatch, tmp_path / "c", seeded, e3("c16", "en"))
    (tmp_path / "c").mkdir()
    posted = own.review(body=_pull_request(body=sentinel))
    assert posted["change"]["basis"] == "code"
    assert _C16["title"] in own.model.calls[0]["user"] and sentinel not in own.model.calls[0]["user"]
    assert f"Description (may be empty, may be cut at {ds.BODY_CHARS:,} characters):\n\n\nFiles" in own.model.calls[0]["user"]


def test_a_payload_with_no_title_keeps_the_engines_sentence_and_says_so(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("en")
    world = _World(monkeypatch, tmp_path, seeded, e3("c16", "en"))
    posted = world.review(body=_pull_request(title=""))
    assert posted["change"] == {"type": "feature", "text": _INTENT["summary"]}
    assert _stored(seeded)["change_sentence"]["why_not"] == "no_title" and world.model.calls == []


def test_the_engines_missing_intent_no_longer_costs_the_line(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("en")
    world = _World(monkeypatch, tmp_path, seeded, e3("c16", "en"))
    posted = world.review(usage=_USAGE)
    assert posted["change"] == {"type": "bugfix", "text": _ENGLISH, "basis": "code"}


# --- the endings that post nothing of their own ----------------------------------------------------------------------------

def test_the_ending_that_finds_its_comment_posted_keeps_the_code_sentence_and_its_call_is_still_on_the_bill(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """A retry of a review whose worker died after its post: this attempt started the call before its engine, so the call
    was paid for, and the sentence it wrote is what a later round carries — from the same plan the posting path makes, with the
    basis. The bill closes on this ending too, with the call on it, and its row is in `llm_calls`."""
    language("tr")
    world = _World(monkeypatch, tmp_path, seeded, e3("c16", "tr"))
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, existing=lambda *a, **k: 5150,
                  posted=lambda *a, **k: world.posted.append(k) or 4242, body=_pull_request(),
                  anthropic_api_key="sk-ant-not-a-real-key")
    assert got == 5150 and world.posted == [], "positive control: this is the ending that posts nothing of its own"
    stored = _stored(seeded)
    assert stored["change_line"] == {"shown": None, "why_not": "posted_by_an_earlier_attempt", "lang": "tr", "first_round": True,
                                     "source": _TURKISH, "kind": "bugfix", "basis": "code"}
    assert stored["stages"]["summary"]["calls"] == 1, "the engine and the call: a complete bill on an ordinary ending"
    assert "stages_partial" not in stored
    assert stored["change_sentence"]["wrote"] is True
    assert ("summary", 1) in seeded.execute("SELECT stage, count(*) FROM llm_calls WHERE review_id = %s GROUP BY stage",
                                            (_rid(),)).fetchall()


@pytest.mark.parametrize("stored,spoken", [("EN", "en"), ("Tr", "tr")])
def test_the_language_is_the_one_the_summary_speaks_in_the_call_the_line_and_the_record(
        seeded, language, tmp_path, monkeypatch, stored, spoken):  # noqa: F811
    """`summary.render` binds `i18n.resolve(lang)`, which lower-cases; the call, `settle` and the record take that one value."""
    language(stored)
    world = _World(monkeypatch, tmp_path, seeded, e3("c16", spoken))
    posted = world.review()
    assert posted["report"]["change_line"]["lang"] == spoken == _stored(seeded)["change_sentence"]["lang"]
    assert world.model.calls[0]["user"].startswith(f"Language: {'English' if spoken == 'en' else 'Turkish'}\n")
    assert posted["change"]["basis"] == "code"


# --- no prose is kept ------------------------------------------------------------------------------------------------------

def test_nothing_of_the_title_the_description_or_the_diff_is_stored_or_journaled(
        seeded, language, tmp_path, monkeypatch, capsys):  # noqa: F811
    """A LEAK IS A SLICE, AND A SLICE FROM THE FRONT (`body[:40]`) NEVER MEETS A SENTINEL AT THE BACK. So each of the three inputs
    carries one at its head, at offset 0 so that any prefix of any length holds it, and one at its tail; and the surfaces are held
    to have content before their silence is read, because an empty surface is silent about everything."""
    language("en")
    from dataclasses import replace

    title_head, title_tail = "TITLE-HEAD-5d1e", "TITLE-TAIL-c07b"
    body_head, body_tail = "BODY-HEAD-2a9f", "BODY-TAIL-7f3a"
    diff_head, diff_tail = "DIFF-HEAD-4e68", "DIFF-TAIL-91c2"
    sentinels = (title_head, title_tail, body_head, body_tail, diff_head, diff_tail)
    patched = (replace(_FILES[0], patch=f"+# {diff_head}\n{_FILES[0].patch}\n+# {diff_tail}"), *_FILES[1:])
    world = _World(monkeypatch, tmp_path, seeded, e3("c16", "en"), gh=_Gh(patched))
    world.review(body=_pull_request(title=f"{title_head} {_C16['title']} {title_tail}",
                                    body=f"{body_head} {_C16['body']}\n{body_tail}"))
    # POSITIVE CONTROL: the title's and the diff's four were in the prompt, so the call really was made over them. THE DESCRIPTION'S
    # TWO WERE NOT (it is not sent), and they stay in the list because a surface that held one would still be a leak of the payload.
    (asked,) = world.model.calls
    assert [s for s in sentinels if s not in asked["user"]] == [body_head, body_tail]

    stored = _stored(seeded)
    calls = seeded.execute("SELECT to_jsonb(l) FROM llm_calls l WHERE review_id = %s ORDER BY seq", (_rid(),)).fetchall()
    journal = capsys.readouterr()
    stage_line = [line for line in journal.err.splitlines() if line.startswith("diffox: change sentence")]
    # THE FLOORS, one per surface, each of a thing only a real run leaves: a record that says the sentence was written, a row of the
    # call itself, and the stage's own journal line.
    assert stored["change_sentence"]["wrote"] is True and stored["change_line"]["sentence"] == _ENGLISH
    assert len(calls) == 1 and calls[0][0]["stage"] == "summary" and calls[0][0]["model"] == diary.SUMMARY_MODEL
    assert len(stage_line) == 1 and "wrote=True" in stage_line[0] and "calls=1" in stage_line[0]
    assert "acme/widgets#12" in stage_line[0], "a failed sentence is traced to its pull request"
    surfaces = {
        "the review's usage": json.dumps(stored, sort_keys=True),
        "the stage's record": json.dumps(stored["change_sentence"], sort_keys=True),
        "llm_calls": json.dumps(calls, default=str, sort_keys=True),
        "the stage's journal line": stage_line[0],
        "the whole journal": journal.err + journal.out,
    }
    assert all(len(text) > len("{}") for text in surfaces.values()), {k: len(v) for k, v in surfaces.items()}
    for where, text in surfaces.items():
        assert [s for s in sentinels if s in text] == [], where
    # AND THE WORDS THEMSELVES, in the journal, which prints counts, dollars and words from a fixed vocabulary: not the title, not the
    # description and not even the sentence the call wrote (the stored line has that, on purpose).
    assert _ENGLISH not in journal.err
    assert _C16["title"] not in journal.err and _C16["body"][:80] not in journal.err
