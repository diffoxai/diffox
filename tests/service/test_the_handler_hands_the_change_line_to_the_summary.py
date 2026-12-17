"""The handler decides whether a review shows the change line, asks the reader when the installation's language
is not English, records what it did, and hands the publisher a settled payload.

The decision's half is `tests/comment/test_which_reviews_show_the_change_line.py`, the reader's is
`tests/comment/test_the_change_sentence_is_in_the_readers_language.py`, the renderer's is
`tests/comment/test_the_summary_says_what_the_change_is.py`. This is the wire between them.
"""
from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import pytest

from diffox.comment import change_line
from diffox.service import handler, records
from diffox.service.bill import Bill, CallLog
from diffox.service.records import _ReviewKey, review_id_for_delivery
from tests.comment.test_the_change_sentence_is_in_the_readers_language import _SOURCE, _TURKISH as _TURKISH_REAL
from tests.service.test_handler import (_PAYLOAD, _PLACEABLE, _USAGE, _completed, _installed,  # noqa: F401
                                        _review, _Settings, seeded)
from tests.service.test_the_titles_are_wired import _DIAG

pytestmark = pytest.mark.usefixtures("_database_gate")

_INTENT = {"summary": "Adds a configurable limit on the number of anonymous devices.", "change_type": "feature"}
_TURKISH = "Anonim cihaz sayısı için yapılandırılabilir bir sınır ekler."
_WITH_INTENT = {**_USAGE, "intent": _INTENT}
#: What the reader seat's fake client reports for its one call. ONE constant for the fake and the assertions.
_PRICE = 0.0021


def _posting(seen: list):
    def post(*a, **k):
        seen.append(k)
        return 4242
    return post


def _reader(calls: list, sentence=None):
    def ask(text, lang, **kw):
        calls.append((text, lang))
        return sentence or change_line.Sentence(attempted=True, text=_TURKISH, dollars=_PRICE, seconds=2.6)
    return ask


def _big_change(monkeypatch):
    monkeypatch.setattr(handler, "_changed_lines", lambda payload: 200)


def _rid() -> str:
    return review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))


def _stored(conn) -> dict:
    """The `usage` the review's row holds after the review: what a console reader sees."""
    return conn.execute("SELECT usage FROM reviews WHERE review_id = %s", (_rid(),)).fetchone()[0]


@pytest.fixture()
def language(admin):
    """Gives installation 7 a row that has chosen a language — `seeded` files reviews and no installation, and
    an installation that has not chosen resolves to the service default (`records.installation_lang`)."""
    def choose(code):
        _installed(admin, lang=code)
    try:
        yield choose
    finally:
        admin.execute("DELETE FROM installations WHERE installation_id = 7")


def test_a_first_review_in_turkish_asks_the_reader_and_hands_over_its_text(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("tr")
    _big_change(monkeypatch)
    calls: list = []
    seen: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    assert calls == [(_INTENT["summary"], "tr")]
    assert seen[0]["change"] == {"type": "feature", "text": _TURKISH}
    # A CALL WAS MADE, so the record says why (nothing to say) and how long (the fake's 2.6 s) beside the three keys;
    # what a later round carries — the source, what was drawn, the type word; and which round drew it.
    shown = {"shown": True, "why_not": None, "lang": "tr", "reasons": [], "seconds": 2.6,
             "source": _INTENT["summary"], "sentence": _TURKISH, "kind": "feature", "carried": False,
             "first_round": True}
    assert seen[0]["report"]["change_line"] == shown
    assert _stored(seeded)["change_line"] == shown, "the row, not only the report the comment was drawn from"


@pytest.mark.usefixtures("operator_key")
def test_the_review_hands_the_change_line_both_anthropic_keys(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """The backup Anthropic key (`llm/envfile.ANTHROPIC_KEYS`) takes the change line's road beside the first: `_review_in`
    hands the stage both, and the stage's own test walks them on to the client
    (`test_the_reader_seat_is_its_own.test_the_change_line_hands_the_anthropic_key_to_its_client`). No reader client is
    built here, so the keys handed to the other stages reach no vendor."""
    language("tr")
    _big_change(monkeypatch)
    keys = {"anthropic_api_key": "sk-ant-not-a-real-key", "anthropic_backup_key": "sk-ant-not-a-real-backup"}
    handed: list = []
    calls: list = []
    answer = _reader(calls)

    def _stage(text, lang, **kw):
        handed.append({name: kw.get(name) for name in keys})
        return answer(text, lang)

    def _no_client(*_a, **_k):
        raise RuntimeError("no reader client is built in this test")

    monkeypatch.setattr(handler, "_mechanical_client", _no_client)
    monkeypatch.setattr(handler, "_change_sentence", _stage)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting([]), **keys)

    assert calls, "POSITIVE CONTROL: the change line was asked"
    assert handed == [keys]


def test_an_english_installation_asks_nobody(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("en")
    _big_change(monkeypatch)
    calls: list = []
    seen: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    assert calls == []
    assert seen[0]["change"] == {"type": "feature", "text": _INTENT["summary"]}
    assert seen[0]["report"]["change_line"] == {
        "shown": True, "why_not": None, "lang": "en", "source": _INTENT["summary"], "sentence": _INTENT["summary"],
        "kind": "feature", "carried": False, "first_round": True}


def test_a_stored_language_in_capitals_is_the_english_the_summary_speaks(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """`summary.render` binds `i18n.resolve(lang)`, which lower-cases: a stored `"EN"` prints an English heading.
    The start condition and `settle` compared the raw value, asked the reader for an "EN" translation and recorded
    `lang: "EN"` — an English sentence's worth of money spent under an English heading."""
    language("EN")
    _big_change(monkeypatch)
    calls: list = []
    seen: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    assert calls == [], "a reader call for a language the summary does not print"
    assert seen[0]["change"] == {"type": "feature", "text": _INTENT["summary"]}
    assert seen[0]["report"]["change_line"] == {
        "shown": True, "why_not": None, "lang": "en", "source": _INTENT["summary"], "sentence": _INTENT["summary"],
        "kind": "feature", "carried": False, "first_round": True}


def test_a_later_round_with_no_earlier_line_draws_none_and_says_why(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """The line stays on every round by being CARRIED (`test_a_later_round_carries_the_change_line.py`). The earlier
    round here drew no line, so there is none to carry — and a later round does not write its own, which would be
    a sentence about the last push: nobody is asked, the publisher is handed nothing and told the round, and
    the record says `no_earlier_line` with `first_round: False`. The engine DID record an intent for this round."""
    language("tr")
    _big_change(monkeypatch)
    _completed(seeded, head="an-earlier-head")
    calls: list = []
    seen: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    assert calls == [], "a reader call for a sentence nobody draws"
    assert seen[0]["change"] is None
    assert seen[0]["first_round"] is False, "the publisher is told the round all the same"
    assert seen[0]["report"]["intent"] == _INTENT, "positive control: this round had a sentence it could have drawn"
    later = {"shown": False, "why_not": "no_earlier_line", "lang": "tr", "first_round": False}
    assert seen[0]["report"]["change_line"] == later
    assert _stored(seeded)["change_line"] == later


@pytest.mark.parametrize("ending", ["abandoned", "already_paid"])
def test_a_pull_request_whose_only_earlier_review_published_nothing_shows_the_line(
        seeded, language, tmp_path, monkeypatch, ending):  # noqa: F811
    """An author who pushes a fix-up while the first review runs gets that review abandoned (`record_abandoned`), and
    the review of the new head is the first comment the pull request ever receives. `completed` is true on the
    abandoned row, so a rule that counted rounds that RAN recorded this one `later_round` and drew nothing. The rows
    are written by the endings' real writers, as `test_an_earlier_round_is_one_that_ran._ended` writes them."""
    language("tr")
    _big_change(monkeypatch)
    _completed(seeded, head="an-earlier-head")
    earlier = review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12,
                                                head_sha="an-earlier-head"))
    if ending == "abandoned":
        records.record_abandoned(seeded, earlier, overtaken_by="abc123")
    else:
        records.settle(seeded, earlier, ending)
    calls: list = []
    seen: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    assert calls == [(_INTENT["summary"], "tr")]
    assert seen[0]["change"] == {"type": "feature", "text": _TURKISH}
    assert _stored(seeded)["change_line"]["shown"] is True
    assert _stored(seeded)["change_line"]["why_not"] is None


def test_a_usage_with_no_intent_asks_nobody_and_says_not_recorded(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("tr")
    _big_change(monkeypatch)
    calls: list = []
    seen: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_posting(seen))

    assert calls == [] and seen[0]["change"] is None
    assert seen[0]["report"]["change_line"]["why_not"] == "not_recorded"


def test_a_refused_sentence_costs_the_line_and_not_the_review(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("tr")
    _big_change(monkeypatch)
    seen: list = []
    refused = change_line.Sentence(attempted=True, why_not="refused", reasons=["the sentence is one line"])
    monkeypatch.setattr(handler, "_change_sentence", _reader([], refused))

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    assert got == 4242
    assert seen[0]["change"] is None
    refusal = {"shown": False, "why_not": "refused", "lang": "tr", "reasons": ["the sentence is one line"],
               "seconds": None, "source": _INTENT["summary"], "kind": "feature", "first_round": True}
    assert seen[0]["report"]["change_line"] == refusal
    assert _stored(seeded)["change_line"] == refusal, "the row says which rule refused, not only that one did"


def test_a_round_lookup_that_raises_folds_the_line_and_costs_nothing_else(
        seeded, language, tmp_path, monkeypatch, capsys):  # noqa: F811
    language("tr")
    _big_change(monkeypatch)

    def boom(*a, **k):
        seeded.execute("SELECT * FROM a_table_that_does_not_exist")

    monkeypatch.setattr(records, "earlier_round_ran", boom)
    calls: list = []
    seen: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    # AN UNKNOWN ROUND IS NOT A FIRST ONE, and since 2026-10-13 that decides only the form: the line is drawn,
    # folded, and the record says the round could not be counted.
    assert got == 4242 and calls == [(_INTENT["summary"], "tr")]
    assert seen[0]["change"] == {"type": "feature", "text": _TURKISH} and seen[0]["first_round"] is None
    assert seen[0]["report"]["change_line"]["first_round"] is None
    assert seen[0]["report"]["change_line"]["shown"] is True
    assert "the change line is folded and the picture stands after the findings" in capsys.readouterr().err
    assert seeded.execute("SELECT 1").fetchone() == (1,), "the savepoint held"


def test_a_command_on_a_later_round_is_a_later_round_like_any_other(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """A review a mention asked for was the one later round that showed the line. A command changes nothing
    now: the round is a later one, the earlier round here drew no line, so there is none to carry and none is
    drawn — where a command once bought a sentence, it buys none."""
    language("tr")
    _big_change(monkeypatch)
    _completed(seeded, head="an-earlier-head")
    calls: list = []
    seen: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen),
            event="issue_comment")

    assert calls == [] and seen[0]["change"] is None and seen[0]["first_round"] is False
    assert seen[0]["report"]["change_line"]["why_not"] == "no_earlier_line"


# --- the size of the change is read from the prepared payload, not patched ---------------------------------------

def _diff_of(added: int) -> str:
    body = "".join(f"+    line_{n} = {n}\n" for n in range(added))
    return json.dumps({"diff": (
        "diff --git a/app/pay.py b/app/pay.py\n--- a/app/pay.py\n+++ b/app/pay.py\n"
        f"@@ -10,1 +10,{added + 1} @@ def charge(amount):\n def charge(amount):\n" + body)})


def test_the_size_of_the_change_is_read_from_the_prepared_payload(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """`_changed_lines` is patched in every test above. This one leaves it alone: the harness's own prepared payload
    (`_PAYLOAD`, four changed lines) is a small change, so nobody is asked and the record says so — and the same
    review over a payload of twenty-five added lines is asked, which is what makes the first half discriminating."""
    language("tr")
    calls: list = []
    seen: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, payload=_PAYLOAD,
            posted=_posting(seen))

    assert calls == [] and seen[0]["change"] is None
    # THE SENTENCE IS KEPT, UNSHOWN, WITH THE COUNT: the pull request may grow, and the round that takes it past
    # the threshold shows this sentence (`test_a_later_round_carries_the_change_line.py`).
    assert seen[0]["report"]["change_line"] == {
        "shown": False, "why_not": "small_change", "lang": "tr", "source": _INTENT["summary"], "kind": "feature",
        "lines": 4, "first_round": True}


def test_a_change_of_twenty_five_lines_is_asked_about_when_nothing_is_patched(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("tr")
    calls: list = []
    seen: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, payload=_diff_of(25),
            posted=_posting(seen))

    assert calls == [(_INTENT["summary"], "tr")]
    assert seen[0]["change"] == {"type": "feature", "text": _TURKISH}


@pytest.mark.parametrize("payload", [None, "", "not json", "[]", "[1]", '{"diff": 7}', '{"diff": ""}', '{"diff": null}',
                                     7, 1.5])  # the last two are what `json.loads` raises `TypeError` for
def test_an_unreadable_payload_has_no_count_and_never_a_zero(payload):
    """`None`, not `0`: `change_line.decide` shows the line for an unmeasured change and holds it for a small one,
    and an absent count read as zero would hold every review the payload could not describe."""
    assert handler._changed_lines(payload) is None


def test_a_readable_payload_is_counted_as_the_diff_says():
    assert handler._changed_lines(_PAYLOAD) == 4


# --- the record is stored with the rest of the usage ------------------------------------------------------------

def test_a_record_that_cannot_be_stored_costs_the_record_and_not_the_review(
        seeded, language, tmp_path, monkeypatch, capsys):  # noqa: F811
    language("tr")
    _big_change(monkeypatch)

    def boom(*a, **k):
        seeded.execute("SELECT * FROM a_table_that_does_not_exist")

    monkeypatch.setattr(records, "record_change_line", boom)
    seen: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader([]))

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    assert got == 4242
    assert seen[0]["change"] == {"type": "feature", "text": _TURKISH}, "the line is drawn; only its record is lost"
    assert "record could not be stored" in capsys.readouterr().err
    assert seeded.execute("SELECT 1").fetchone() == (1,), "the savepoint held"
    stored = _stored(seeded)
    assert "stages" in stored, "the settlement that follows the failed statement still ran"
    assert "change_line" not in stored


def test_a_comment_an_earlier_attempt_posted_leaves_a_record_that_says_so(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """THE `already` ENDING, reached the way `test_handler`'s own tests reach it: the duplicate check answers with a
    comment id. `complete` has rewritten the row's `usage` from this attempt's artifact by then, so whatever the
    earlier attempt stored is gone; without a record of its own this posted review reads exactly like one whose
    store failed. `shown` is `None` — this attempt cannot know what the earlier one drew — and that is neither of
    the two answers a review that reached its own post gives."""
    language("tr")
    _big_change(monkeypatch)
    calls: list = []
    posted: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, existing=lambda *a, **k: 5150,
                  posted=_posting(posted))

    assert got == 5150 and posted == [], "positive control: this is the ending that posts nothing of its own"
    assert calls == [], "the ending is before the reader stages"
    stored = _stored(seeded)
    assert "stages" in stored, "positive control: the row holds this attempt's settled usage"
    # AND WHAT A LATER ROUND CARRIES FROM: this is a first round, the page has a line, and this attempt's
    # `complete` has replaced the record of it — so the sentence this attempt's engine wrote is kept.
    assert stored["change_line"] == {"shown": None, "why_not": "posted_by_an_earlier_attempt", "lang": "tr",
                                     "first_round": True, "source": _INTENT["summary"], "kind": "feature"}


# --- a stage that was started and did not deliver is not a stage that was never started -------------------------

@pytest.fixture()
def _released():
    gate = threading.Event()
    yield gate
    gate.set()


def test_a_stage_that_never_answers_is_recorded_late_and_the_review_posts(
        seeded, language, tmp_path, monkeypatch, _released):  # noqa: F811
    language("tr")
    _big_change(monkeypatch)
    monkeypatch.setattr(handler, "READER_STAGE_DEADLINE_S", 0.5)

    def blocks(*a, **k):
        _released.wait(30.0)
        return change_line.Sentence(attempted=True, text=_TURKISH)

    monkeypatch.setattr(handler, "_change_sentence", blocks)
    seen: list = []

    began = time.monotonic()
    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    assert got == 4242 and time.monotonic() - began < 20.0
    assert seen[0]["change"] is None
    late = {"shown": False, "why_not": "late", "lang": "tr", "reasons": ["deadline: 0.5s"], "seconds": None,
            "source": _INTENT["summary"], "kind": "feature", "first_round": True}
    assert seen[0]["report"]["change_line"] == late
    assert _stored(seeded)["change_line"] == late


def test_a_stage_that_dies_is_recorded_died_and_the_review_posts(
        seeded, language, tmp_path, monkeypatch, capsys):  # noqa: F811
    language("tr")
    _big_change(monkeypatch)

    def dies(*a, **k):
        raise RuntimeError("the reader seat fell over")

    monkeypatch.setattr(handler, "_change_sentence", dies)
    seen: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    assert got == 4242 and seen[0]["change"] is None
    # THE CLASS IS THE ONE REASON, and nothing the exception said: `the reader seat fell over` is the vendor's text.
    died = {"shown": False, "why_not": "died", "lang": "tr", "reasons": ["RuntimeError"], "seconds": None,
            "source": _INTENT["summary"], "kind": "feature", "first_round": True}
    assert seen[0]["report"]["change_line"] == died
    assert _stored(seeded)["change_line"] == died
    assert "change-line" in capsys.readouterr().err, "the death reached the journal on the stage's own thread"


def test_a_stage_that_returns_something_else_is_recorded_died(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """`settle` reads `.text` and `.why_not`; anything but a `Sentence` must be turned into one before it gets there."""
    language("tr")
    _big_change(monkeypatch)
    monkeypatch.setattr(handler, "_change_sentence", lambda *a, **k: {"text": _TURKISH})
    seen: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    assert got == 4242 and seen[0]["change"] is None
    assert seen[0]["report"]["change_line"] == {"shown": False, "why_not": "died", "lang": "tr", "reasons": ["dict"],
                                                "seconds": None, "source": _INTENT["summary"], "kind": "feature", "first_round": True}


def test_a_stage_that_was_never_started_is_still_not_asked():
    """The only `None` `settle` is handed: an installation that reads another language whose stage did not start."""
    assert handler._settled_sentence(None) is None
    change, record = change_line.settle(
        change_line.Decision(True, None, _SOURCE, "bugfix"), lang="tr", sentence=handler._settled_sentence(None))
    assert change is None and record["why_not"] == "not_asked"


# --- constraints that hold the wire together --------------------------------------------------------------------

@pytest.mark.parametrize("chosen", ["tr", "en"])
def test_the_deployment_switch_turns_the_line_off_without_a_call_or_a_query(
        seeded, language, tmp_path, monkeypatch, chosen):  # noqa: F811
    """`Settings.change_line` off (`DIFFOX_CHANGE_LINE=0`): the deployment's switch, for every installation at once
    (an installation's own, from its console, says `turned_off` — `test_the_change_overview_is_the_installations.py`).
    Nobody is asked, no earlier round is counted, the publisher is handed
    nothing, and the row says `off` — so a summary with no line is told apart from every other reason for one.

    BOTH LANGUAGES, because they are two paths: Turkish would have started a reader call, and English would have
    shown the engine's sentence with no call at all — the one a test of "no call was made" cannot see."""
    language(chosen)
    _big_change(monkeypatch)
    asked: list = []
    counted: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader(asked))
    monkeypatch.setattr(handler, "_first_round", lambda *a, **k: counted.append(a) or True)
    seen: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen),
                  settings=_Settings(change_line=False))

    assert got == 4242, "the review is posted; only the line is off"
    assert asked == [] and counted == [], "a switched-off line starts no reader call and counts no earlier round"
    assert seen[0]["change"] is None
    off = {"shown": False, "why_not": "off", "lang": chosen, "first_round": None}
    assert seen[0]["report"]["change_line"] == off
    assert _stored(seeded)["change_line"] == off
    assert "summary" not in _stored(seeded)["stages"], "and nothing was bought for it"


@pytest.mark.parametrize("chosen", ["tr", "en"])
def test_the_switch_left_on_is_the_review_the_other_tests_describe(
        seeded, language, tmp_path, monkeypatch, chosen):  # noqa: F811
    """The control of the test above, through the same `_Settings(...)` door: with the switch spelled out as ON the
    same review counts its rounds and shows its line."""
    language(chosen)
    _big_change(monkeypatch)
    counted: list = []
    monkeypatch.setattr(handler, "_change_sentence", _reader([]))
    monkeypatch.setattr(handler, "_first_round", lambda *a, **k: counted.append(a) or True)
    seen: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen),
            settings=_Settings(change_line=True))

    assert len(counted) == 1
    assert seen[0]["change"] == {"type": "feature", "text": _TURKISH if chosen == "tr" else _INTENT["summary"]}
    assert seen[0]["report"]["change_line"]["shown"] is True


def test_a_reader_client_that_cannot_be_built_costs_the_line_and_not_the_review(
        seeded, language, tmp_path, monkeypatch, capsys):  # noqa: F811
    language("tr")
    _big_change(monkeypatch)

    def no_key(*a, **k):
        raise RuntimeError("no key for the reader seat")

    monkeypatch.setattr(handler, "_mechanical_client", no_key)
    seen: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    assert got == 4242 and seen[0]["change"] is None
    assert seen[0]["report"]["change_line"] == {"shown": False, "why_not": "no_client", "lang": "tr",
                                                "source": _INTENT["summary"], "kind": "feature", "first_round": True}
    assert "no change-line client" in capsys.readouterr().err
    assert "summary" not in _stored(seeded)["stages"], "no client was built, so no call was made and nothing is billed"


class _FakeReader:
    """The reader seat's client as `change_line.reader_sentence` drives it: one structured call, a price, a ledger."""

    def __init__(self, answer, *, wait=0.0, usage=None, raises=None):
        self.answer = answer
        self.wait = wait
        self.raises = raises
        self.asked: list = []
        self.usage: list = usage if usage is not None else []

    def complete_structured(self, **kw):
        self.asked.append(kw)
        if self.wait:
            time.sleep(self.wait)
        if self.raises is not None:
            raise self.raises
        return self.answer

    def dollars(self):
        return _PRICE


def test_the_real_stage_that_dies_leaves_the_bill_the_titler_leaves_in_the_same_situation(monkeypatch):
    """`_titles` over a client whose call raises: the stage was asked and is billed with the client's price and one
    call. The change line is the titler's twin in this, and the shapes are asserted EQUAL rather than restated."""
    settings = SimpleNamespace(finding_titles=True, reader_model="m")

    def run(stage, **kw):
        client = _FakeReader(None, raises=RuntimeError("seat down"))
        monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (client, "m"))
        bill = Bill()
        out = stage(bill=bill, settings=settings, **kw)
        return bill.as_usage()["stages"], out

    titled, _ = run(lambda **kw: handler._titles([_DIAG], "tr", **kw))
    changed, out = run(lambda **kw: handler._change_sentence(_INTENT["summary"], "tr", **kw))

    assert (out.attempted, out.why_not, out.text) == (True, "died", None)
    assert out.reasons == ["RuntimeError"], "the class and nothing the vendor wrote"
    assert titled["titles"] == {"dollars": _PRICE, "calls": 1}, "positive control: the titler does bill a dead call"
    assert changed["summary"] == titled["titles"]


def test_the_real_stage_that_dies_is_recorded_died_and_posts_no_line(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("tr")
    _big_change(monkeypatch)
    client = _FakeReader(None, raises=RuntimeError("seat down"))
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (client, "claude-sonnet-5-5"))
    seen: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    assert got == 4242 and seen[0]["change"] is None
    record = _stored(seeded)["change_line"]
    assert record == seen[0]["report"]["change_line"]
    # `seconds` is the stage's own clock over a call that raised at once, so the number is not pinned; that it is a
    # number and not `None` is — `reader_sentence` timed the call that died.
    assert isinstance(record.pop("seconds"), float)
    assert record == {"shown": False, "why_not": "died", "lang": "tr", "reasons": ["RuntimeError"],
                      "source": _INTENT["summary"], "kind": "feature", "first_round": True}
    assert _stored(seeded)["stages"]["summary"] == {"dollars": _PRICE, "calls": 1}


def test_the_stage_is_started_beside_the_suggestions_and_not_before_them(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """THE ORDER IS ASSERTED, NOT THE CLOCK (`test_the_translation_overlaps_the_suggestions`): the change-line stage
    waits for the synthesiser and asks whether it was ever released. Called directly, in the handler's own thread,
    it returns before the synthesiser exists and the wait times out."""
    language("tr")
    _big_change(monkeypatch)
    synthesiser_called = threading.Event()
    seen: dict = {}

    def stage(*a, **k):
        seen["overlapped"] = synthesiser_called.wait(timeout=5.0)
        return change_line.Sentence(attempted=True, text=_TURKISH, dollars=_PRICE)

    def suggester(*a, **k):
        def suggest(wanted):
            synthesiser_called.set()
            return {}
        return suggest

    monkeypatch.setattr(handler, "_change_sentence", stage)
    monkeypatch.setattr(handler, "_suggester", suggester)
    # The translator and the titler are not what this test is about and would reach for a real client.
    monkeypatch.setattr(handler, "_translations", lambda *a, **k: None)
    monkeypatch.setattr(handler, "_titles", lambda *a, **k: {})
    monkeypatch.setattr(handler, "post_inline_review", lambda *a, **k: 555)
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    posted: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, diagnostics=[_PLACEABLE],
            payload=_PAYLOAD, posted=_posting(posted))

    assert seen["overlapped"] is True, "the change line ran to its end before the suggestions were asked for"
    assert posted[0]["change"] == {"type": "feature", "text": _TURKISH}


def test_the_stages_call_rows_reach_llm_calls_under_summary(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """`_take_stage_calls` is what moves the client's own ledger into the review's `CallLog`, which
    `_keep_stage_calls` writes: delete that line and the stage is billed and has no row."""
    language("tr")
    _big_change(monkeypatch)
    row = {"stage": "summary", "model": "claude-sonnet-5-5", "attempt": 0, "outcome": "ok",
           "input": 40, "output": 12, "cost": _PRICE, "cost_source": "invoice"}
    client = _FakeReader({"text": _TURKISH_REAL}, usage=[dict(row)])
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (client, "claude-sonnet-5-5"))

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage={**_USAGE, "intent": {"summary": _SOURCE,
            "change_type": "bugfix"}}, posted=_posting([]))

    assert client.usage, "positive control: the fake really did keep a ledger"
    assert seeded.execute("SELECT stage, outcome FROM llm_calls WHERE review_id = %s",
                          (_rid(),)).fetchall() == [("summary", "ok")]


def test_the_ledger_of_the_stage_client_reaches_the_call_log(monkeypatch):
    """The unit half, like the titler's: the row itself, not a count."""
    row = {"stage": "summary", "model": "m", "attempt": 0, "outcome": "ok", "input": 40, "output": 12,
           "cost": _PRICE, "cost_source": "invoice"}
    client = _FakeReader({"text": _TURKISH_REAL}, usage=[dict(row)])
    log = CallLog()
    settings = SimpleNamespace(reader_model="m")

    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (client, "m"))
    handler._change_sentence(_SOURCE, "tr", bill=Bill(), calls=log, settings=settings)

    assert log.rows() == [row]


@pytest.mark.parametrize("chosen,head", [("en", None), ("tr", "an-earlier-head")])
def test_nobody_asked_means_no_summary_stage_in_the_stored_bill(
        seeded, language, tmp_path, monkeypatch, chosen, head):  # noqa: F811
    """An ABSENT key is how the row says the stage did not run: an English first review and a later round. The
    positive control is the engine's own stage in the same dict."""
    language(chosen)
    _big_change(monkeypatch)
    if head:
        _completed(seeded, head=head)
    monkeypatch.setattr(handler, "_change_sentence", _reader([]))

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting([]))

    stages = _stored(seeded)["stages"]
    assert "engine" in stages, "positive control: the bill was stored"
    assert "summary" not in stages


def test_the_reader_call_is_billed_as_the_summary_stage_and_its_text_is_posted(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """THE REAL `_change_sentence`, which the tests above mostly replace. What it buys has to reach the review's
    stored bill under the `summary` stage name, in the SAME settlement that prices the review.

    THE FAKE TAKES ITS TIME, and that is what makes this an ordering test: a reader that answers at once adds to the
    bill before `settle_price` wherever the stage is settled. This one answers after a pause no placement or
    bookkeeping step outlasts, so the stored `stages.summary` exists only if the handler waited for the stage first."""
    language("tr")
    _big_change(monkeypatch)
    fake = _FakeReader({"text": _TURKISH_REAL}, wait=0.4)
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (fake, "claude-sonnet-5-5"))
    intent = {"summary": _SOURCE, "change_type": "bugfix"}
    seen: list = []

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage={**_USAGE, "intent": intent}, posted=_posting(seen))

    assert len(fake.asked) == 1, "the change line is the only reader stage that asked this fake"
    assert seen[0]["change"] == {"type": "bugfix", "text": _TURKISH_REAL}
    record = _stored(seeded)["change_line"]
    assert record == seen[0]["report"]["change_line"]
    # THE FAKE WAITED 0.4 s INSIDE THE CALL, so the recorded duration is at least most of that: a `None`, a zero or
    # a clock read outside the call fails here. The upper bound is the stage's deadline, not a guess at the machine.
    assert 0.3 < record.pop("seconds") < handler.READER_STAGE_DEADLINE_S
    assert record == {"shown": True, "why_not": None, "lang": "tr", "reasons": [], "source": _SOURCE,
                      "sentence": _TURKISH_REAL, "kind": "bugfix", "carried": False, "first_round": True}
    assert _stored(seeded)["stages"]["summary"] == {"dollars": _PRICE, "calls": 1}



def _charge(conn):
    """`(dollars, charged_usd)` as the row holds them: what the models cost, and what the customer is charged.
    The columns `test_a_review_is_priced_not_costed._cols` reads."""
    return conn.execute("SELECT dollars, charged_usd FROM reviews WHERE review_id = %s", (_rid(),)).fetchone()


def test_a_reader_call_that_escapes_the_stage_is_recorded_died_and_the_price_does_not_move(
        seeded, language, tmp_path, monkeypatch, capsys):  # noqa: F811
    """`_change_sentence`'s OWN `except`, around `reader_sentence`, which the tests above never reach: their client
    raises inside `complete_structured`, `fan_out` catches it, and `reader_sentence` answers with a `died` Sentence of
    its own. Here `reader_sentence` itself raises.

    KEPT AS BUILT AND PINNED: the branch takes the client's ledger and records an unpriced stage
    (`{"dollars": None, "calls": 1}`), where `_titles` returns before both. A dead call is a call that was made, and
    a stage on the bill with no price is a measurement nobody took — the record of the wrong thing is the absent key.
    What it must not do is move the customer's price, so the charge is compared with the same review whose stage was
    never started (no intent recorded), read from the row after the first has been rolled back."""
    language("tr")
    _big_change(monkeypatch)
    # CONTROL: the stage is never started (the engine recorded no intent) — the review with no change-line stage at all.
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, posted=_posting([]))
    control_dollars, control_charged = _charge(seeded)
    assert control_charged is not None, "positive control: the row carries a charge to compare"
    assert "summary" not in _stored(seeded)["stages"]
    seeded.rollback()
    assert _charge(seeded) == (None, None), "the control's settlement is undone, so the next review settles afresh"
    capsys.readouterr()

    def escapes(*a, **k):
        raise RuntimeError("VENDOR-MESSAGE-THE-JOURNAL-MUST-NOT-REPEAT")

    monkeypatch.setattr("diffox.comment.change_line.reader_sentence", escapes)
    fake = _FakeReader({"text": _TURKISH_REAL})
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (fake, "claude-sonnet-5-5"))
    seen: list = []

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_WITH_INTENT, posted=_posting(seen))

    assert got == 4242 and seen[0]["change"] is None
    died = {"shown": False, "why_not": "died", "lang": "tr", "reasons": ["RuntimeError"], "seconds": None,
            "source": _INTENT["summary"], "kind": "feature", "first_round": True}
    assert seen[0]["report"]["change_line"] == died
    stored = _stored(seeded)
    assert stored["change_line"] == died
    assert stored["stages"]["summary"] == {"dollars": None, "calls": 1}
    assert _charge(seeded) == (control_dollars, control_charged), "an unpriced stage moved what the customer pays"
    lines = [line for line in capsys.readouterr().err.splitlines() if "change line" in line]
    assert any("the change line died (RuntimeError)" in line for line in lines), lines
    assert not any("VENDOR-MESSAGE" in line for line in lines), "the class is journalled, the vendor's words are not"


def test_the_call_is_made_inside_the_summary_stage_context(monkeypatch):
    """The twin of `test_the_titles_are_wired::test_the_call_is_made_inside_the_titles_stage_context`: the fixture
    rows above carry `stage: "summary"` typed by hand, so only the context the call runs in can show that
    `_change_sentence` opens it. Remove or rename the `with _stage("summary")` line and this fails."""
    from diffox.llm import call_stage

    seen: dict = {}

    class _StageCapturingClient(_FakeReader):
        def complete_structured(self, **kw):
            seen["stage"] = call_stage.current_stage()
            return super().complete_structured(**kw)

    client = _StageCapturingClient({"text": _TURKISH_REAL})
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (client, "m"))

    handler._change_sentence(_SOURCE, "tr", bill=Bill(), settings=SimpleNamespace(reader_model="m"))

    assert client.asked, "positive control: the fake was reached"
    assert seen["stage"] == "summary"
