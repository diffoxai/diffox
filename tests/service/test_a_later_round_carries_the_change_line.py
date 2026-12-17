"""A later round draws the change line an earlier round drew: the line is the pull request's sentence, carried.

🔴 A LATER ROUND IS AN INCREMENTAL REVIEW. `prepare` runs against the last reviewed head, so the engine writes that
round's intent from the last push's commits and diff — and "what this change is" would become "addresses review
comments" the moment somebody pushed a fix-up, in a summary that lives for the whole pull request. The size rule
would do worse: it counts the push, a fix-up is nearly always under twenty lines, and the line would leave the
page after every one.

So the sentence is the pull request's. A later round reads the record of an
earlier published round that drew a line and draws THAT sentence — as it stands when the language is the same,
with no reader call and nothing on the bill; put into the new language once when the installation changed it.
A later round with NO SENTENCE to follow draws no line and says `no_earlier_line`: its own sentence would be the
fix-up's, carried from then on.

AND THE SIZE RULE IS THE PULL REQUEST'S, COUNTED ACROSS ROUNDS. A first round under twenty lines keeps its
sentence unshown, with its count; each later round adds its push; the round where the total reaches the
threshold shows the FIRST round's sentence, and the rounds after carry it. "Open small, then push the real work"
does not mean a picture with no sentence for the rest of the pull request.

The rule is `comment/change_line.follow`
(`test_a_later_round_follows_the_sentence_the_earlier_rounds_recorded.py`); the read is
`records.earlier_change_lines`; this file is the wire, and the read.
"""
from __future__ import annotations

import pytest

from diffox.comment import change_line
from diffox.service import handler, records
from diffox.service.comment import Living
from diffox.service.records import _ReviewKey, review_id_for_delivery
from tests.service.test_handler import _USAGE, _body, _installed, _review, seeded  # noqa: F401

pytestmark = pytest.mark.usefixtures("_database_gate")

_FIRST = {"summary": "Adds a configurable limit on the number of anonymous devices.", "change_type": "feature"}
#: What an engine writes about a fix-up push: true of the push, and not what the pull request is.
_FIX_UP = {"summary": "Addresses review comments by renaming a variable.", "change_type": "chore"}
_ANOTHER = {"summary": "Fixes a typo in a comment.", "change_type": "docs"}
_PRICE = 0.0021
_HEADS = ("abc123", "def456", "0a1b2c", "7e8f90")
#: A whole pull request's worth of lines, and a fix-up push's.
_LARGE, _SMALL = 200, 3


def _translated(text: str, lang: str = "tr") -> str:
    return f"[{lang}] {text}"


def _reader(calls: list, sentence=None):
    """The reader seat: one call per sentence it is asked, answered with a text that names its source and its
    language, so a test can tell WHICH sentence a round drew and which translation of it."""
    def ask(text, lang, **kw):
        calls.append((text, lang))
        return sentence or change_line.Sentence(attempted=True, text=_translated(text, lang), dollars=_PRICE,
                                                seconds=2.6)
    return ask


def _rid(head: str) -> str:
    return review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha=head))


def _line(conn, head: str) -> dict:
    return conn.execute("SELECT usage->'change_line' FROM reviews WHERE review_id = %s", (_rid(head),)).fetchone()[0]


@pytest.fixture()
def language(admin):
    def choose(code):
        _installed(admin, lang=code)
    try:
        yield choose
    finally:
        admin.execute("DELETE FROM installations WHERE installation_id = 7")


class _Rounds:
    """One pull request, reviewed round by round: each `round` is the next head, a later one written into the
    first round's comment, as the handler does it."""

    def __init__(self, conn, tmp_path, monkeypatch, *, reader=None):
        self.conn, self.tmp_path, self.monkeypatch = conn, tmp_path, monkeypatch
        self.calls: list = []
        self.posted: list = []
        self.size = {"lines": _LARGE}
        monkeypatch.setattr(handler, "_changed_lines", lambda payload: self.size["lines"])
        monkeypatch.setattr(handler, "_change_sentence", reader or _reader(self.calls))

    def round(self, intent, *, lines=_LARGE, **kw) -> dict:
        number = len(self.posted)
        self.size["lines"] = lines
        work = self.tmp_path / f"round-{number}"
        work.mkdir()

        def post(*a, **k):
            self.posted.append(k)
            return 4242

        usage = dict(_USAGE) if intent is None else {**_USAGE, "intent": intent}
        _review(self.conn, work, monkeypatch=self.monkeypatch, usage=usage, posted=post,
                body=_body("pull_request", sha=_HEADS[number]),
                living=(lambda *a, **k: Living(4242, stand_down=False)) if number else (lambda *a, **k: None),
                **kw)
        return self.posted[number]


def test_the_first_round_translates_once_and_three_later_rounds_draw_its_sentence_for_nothing(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """THE WHOLE RULE IN ONE PULL REQUEST. Round one writes the sentence and buys its translation. The three
    rounds after it are fix-up pushes whose own intent says something else, each time: none of them asks the
    reader, and each draws round one's sentence under round one's type word."""
    language("tr")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)

    rounds.round(_FIRST)
    for intent in (_FIX_UP, _ANOTHER, _FIX_UP):
        rounds.round(intent, lines=_SMALL)

    assert rounds.calls == [(_FIRST["summary"], "tr")], "one call, on the first round"
    drawn = {"type": "feature", "text": _translated(_FIRST["summary"])}
    assert [posted["change"] for posted in rounds.posted] == [drawn] * 4
    assert [posted["first_round"] for posted in rounds.posted] == [True, False, False, False]
    kept = {"shown": True, "why_not": None, "lang": "tr", "source": _FIRST["summary"],
            "sentence": _translated(_FIRST["summary"]), "kind": "feature"}
    assert _line(seeded, _HEADS[0]) == {**kept, "reasons": [], "seconds": 2.6, "carried": False, "first_round": True}
    for head in _HEADS[1:]:
        # NO `reasons` AND NO `seconds`: their presence is the record that a call was made, and none was.
        assert _line(seeded, head) == {**kept, "carried": True, "first_round": False}, head
    assert all("Addresses review comments" not in str(posted["change"]) for posted in rounds.posted), (
        "a fix-up push's own sentence reached the page")
    assert rounds.posted[1]["report"]["intent"] == _FIX_UP, "positive control: that IS what the engine wrote"


def test_a_carried_line_puts_nothing_on_the_bill(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """THE REAL STAGE, so the bill is the one a reader call really writes to: the first round's row carries the
    `summary` stage and the later round's does not."""
    from tests.service.test_the_handler_hands_the_change_line_to_the_summary import _FakeReader  # noqa: PLC0415

    language("tr")
    fake = _FakeReader({"text": "Anonim cihaz sayısı için yapılandırılabilir bir sınır ekler."})
    rounds = _Rounds(seeded, tmp_path, monkeypatch)
    monkeypatch.undo()                      # the real `_change_sentence` again, over the fake client below
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (fake, "claude-sonnet-5-5"))
    monkeypatch.setattr(handler, "_changed_lines", lambda payload: _LARGE)

    rounds.round(_FIRST)
    rounds.round(_FIX_UP)

    assert len(fake.asked) == 1, "positive control: the first round asked the reader, and only it did"
    stages = [seeded.execute("SELECT usage->'stages' FROM reviews WHERE review_id = %s", (_rid(head),)).fetchone()[0]
              for head in _HEADS[:2]]
    assert "summary" in stages[0] and "summary" not in stages[1], stages
    assert rounds.posted[1]["change"] == rounds.posted[0]["change"] and _line(seeded, _HEADS[1])["carried"] is True


def test_a_small_fix_up_push_keeps_the_carried_line(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """`small_change` COUNTS THE LINES OF THE PAYLOAD, WHICH ON A LATER ROUND IS THE LAST PUSH. Asked there, it
    took the line off the page after every fix-up. THE CONTROL is the same three lines on a first round, where
    they are the pull request and the rule still holds."""
    language("en")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)

    rounds.round(_FIRST)
    later = rounds.round(_FIX_UP, lines=_SMALL)

    assert later["change"] == {"type": "feature", "text": _FIRST["summary"]}
    assert (_line(seeded, _HEADS[1])["shown"], _line(seeded, _HEADS[1])["why_not"]) == (True, None)

    for head in _HEADS[:2]:
        seeded.execute("DELETE FROM reviews WHERE review_id = %s", (_rid(head),))
    (tmp_path / "control").mkdir()
    alone = _Rounds(seeded, tmp_path / "control", monkeypatch)
    first = alone.round(_FIRST, lines=_SMALL)
    assert first["change"] is None and _line(seeded, _HEADS[0])["why_not"] == "small_change", "the control"


def test_an_english_installation_carries_too_and_never_asks_the_reader(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """No call is at stake for English — what is at stake is the SENTENCE: a later round's own would be the
    fix-up's. It draws round one's, under round one's type word, and records where it came from."""
    language("en")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)

    rounds.round(_FIRST)
    later = rounds.round(_FIX_UP)

    assert rounds.calls == []
    assert later["change"] == {"type": "feature", "text": _FIRST["summary"]}
    assert _line(seeded, _HEADS[1]) == {
        "shown": True, "why_not": None, "lang": "en", "source": _FIRST["summary"], "sentence": _FIRST["summary"],
        "kind": "feature", "carried": True, "first_round": False}


def test_a_language_change_translates_the_carried_source_once(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """THE INSTALLATION CHANGED ITS LANGUAGE BETWEEN TWO ROUNDS. The sentence is still the pull request's: round
    two puts round one's SOURCE into German — one call, and not for its own fix-up sentence — and round three,
    still German, carries what round two drew and asks nobody."""
    rounds = _Rounds(seeded, tmp_path, monkeypatch)
    language("tr")
    rounds.round(_FIRST)
    language("de")
    second = rounds.round(_FIX_UP)
    third = rounds.round(_ANOTHER)

    assert rounds.calls == [(_FIRST["summary"], "tr"), (_FIRST["summary"], "de")]
    german = {"type": "feature", "text": _translated(_FIRST["summary"], "de")}
    assert second["change"] == german == third["change"]
    assert _line(seeded, _HEADS[1]) == {
        "shown": True, "why_not": None, "lang": "de", "reasons": [], "seconds": 2.6, "source": _FIRST["summary"],
        "sentence": german["text"], "kind": "feature", "carried": True, "first_round": False}
    assert (_line(seeded, _HEADS[2])["carried"], "seconds" in _line(seeded, _HEADS[2])) == (True, False)


@pytest.mark.parametrize("first_intent, first_lines, reader, why", [
    (None, _LARGE, None, "not_recorded"),
    ({"summary": "a" * 500, "change_type": "feature"}, _LARGE, None, "too_long"),
], ids=["the engine recorded no intent", "the sentence was too long"])
def test_a_later_round_after_a_first_round_that_recorded_no_sentence_draws_no_line_and_says_why(
        seeded, language, tmp_path, monkeypatch, first_intent, first_lines, reader, why):  # noqa: F811
    """🔴 NO SENTENCE TO FOLLOW IS NO LINE, NOT THIS ROUND'S OWN. The first round recorded none, for one of two
    reasons (a small first round and a refused translation are NOT among them any more: each keeps its
    sentence, below). The later round's
    intent is a fix-up's; drawn, it would be "what this change is" for the rest of the pull request, carried by
    every round after it. So no reader is asked, no line is handed over, and the record says `no_earlier_line`
    — and the round after it has nothing to follow either.

    THE CONTROL is `test_the_first_round_translates_once_and_three_later_rounds_draw_its_sentence_for_nothing`
    above: the same later rounds after a first round that DID draw a line carry it."""
    language("tr")
    calls: list = []
    rounds = _Rounds(seeded, tmp_path, monkeypatch, reader=_reader(calls, reader))
    rounds.round(first_intent, lines=first_lines)
    assert (rounds.posted[0]["change"], _line(seeded, _HEADS[0])["why_not"]) == (None, why), "positive control"
    asked_on_the_first = len(calls)

    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))
    later = rounds.round(_FIX_UP, lines=_LARGE)
    after = rounds.round(_ANOTHER, lines=_SMALL)

    assert len(calls) == asked_on_the_first, "a reader call for a sentence nobody draws"
    assert later["change"] is None and after["change"] is None
    assert later["report"]["intent"] == _FIX_UP, "positive control: the round had a sentence it could have drawn"
    for head in _HEADS[1:3]:
        assert _line(seeded, head) == {"shown": False, "why_not": "no_earlier_line", "lang": "tr",
                                       "first_round": False}, head


def test_a_round_nobody_could_count_with_nothing_to_carry_writes_its_own_as_a_first_round_would(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """UNKNOWN MAY BE A FIRST ROUND NOBODY COULD COUNT, so with nothing to carry it is treated as one: it writes
    its own sentence, and it is asked the size rule as a first round is."""
    language("tr")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)
    monkeypatch.setattr(handler, "_first_round", lambda *a, **k: None)

    large = rounds.round(_FIRST, lines=_LARGE)
    assert large["first_round"] is None and large["change"] == {"type": "feature",
                                                                "text": _translated(_FIRST["summary"])}
    assert _line(seeded, _HEADS[0])["carried"] is False

    seeded.execute("DELETE FROM reviews WHERE review_id = %s", (_rid(_HEADS[0]),))
    (tmp_path / "small").mkdir()
    small = _Rounds(seeded, tmp_path / "small", monkeypatch).round(_FIRST, lines=_SMALL)
    assert small["change"] is None and _line(seeded, _HEADS[0])["why_not"] == "small_change"


def test_the_third_round_carries_from_the_second_rounds_record(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """THE CHAIN. A carried record repeats what it carried, so the round after it does not need the first
    round's record: here that record is taken off the first round's row before the third round runs."""
    language("tr")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)
    rounds.round(_FIRST)
    rounds.round(_FIX_UP)
    seeded.execute("UPDATE reviews SET usage = usage - 'change_line' WHERE review_id = %s", (_rid(_HEADS[0]),))
    assert _line(seeded, _HEADS[0]) is None, "positive control: the first round's record is gone"

    third = rounds.round(_ANOTHER)

    assert len(rounds.calls) == 1
    assert third["change"] == {"type": "feature", "text": _translated(_FIRST["summary"])}
    assert _line(seeded, _HEADS[2])["carried"] is True


def test_a_first_round_reads_no_earlier_line_and_a_switched_off_round_reads_none(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("tr")
    asked: list = []
    real = handler._earlier_change_lines
    monkeypatch.setattr(handler, "_earlier_change_lines", lambda *a, **k: asked.append(k) or real(*a, **k))
    rounds = _Rounds(seeded, tmp_path, monkeypatch)

    rounds.round(_FIRST)
    assert asked == [], "a first round has no earlier round to carry from"
    rounds.round(_FIX_UP)
    assert len(asked) == 1, "positive control: a later round asks, once"

    from tests.service.test_handler import _Settings  # noqa: PLC0415

    off = rounds.round(_FIX_UP, settings=_Settings(change_line=False))
    assert len(asked) == 1 and off["change"] is None and _line(seeded, _HEADS[2])["why_not"] == "off"


def test_a_round_nobody_could_count_still_carries_when_the_line_can_be_read(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """An unknown round is not a first one: it is asked to carry, and when the earlier line can be read it is
    drawn — the two reads are two statements, and one failing does not decide the other."""
    language("tr")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)
    rounds.round(_FIRST)
    monkeypatch.setattr(handler, "_first_round", lambda *a, **k: None)

    later = rounds.round(_FIX_UP, lines=_SMALL)

    assert later["first_round"] is None and len(rounds.calls) == 1
    assert later["change"] == {"type": "feature", "text": _translated(_FIRST["summary"])}


def test_a_read_that_fails_on_a_later_round_draws_no_line_and_is_not_recorded_as_no_earlier_line(
        seeded, language, tmp_path, monkeypatch, capsys):  # noqa: F811
    """TWO NOTHINGS, KEPT APART. "No earlier round drew a line" and "the earlier rounds could not be read" both
    leave a later round with nothing to carry and no line — a fix-up's sentence is not planted by a database
    hiccup — but they are different facts, and the row and the journal say which. The first round here DID draw
    a line, so `no_earlier_line` would be false."""
    language("tr")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)
    rounds.round(_FIRST)

    def boom(*a, **k):
        seeded.execute("SELECT * FROM a_table_that_does_not_exist")

    monkeypatch.setattr(records, "earlier_change_lines", boom)
    later = rounds.round(_ANOTHER, lines=_SMALL)

    assert rounds.calls == [(_FIRST["summary"], "tr")], "no reader call on the later round"
    assert later["change"] is None
    assert _line(seeded, _HEADS[1]) == {"shown": False, "why_not": "earlier_line_unread", "lang": "tr",
                                        "first_round": False}
    assert "there is none to carry" in capsys.readouterr().err
    assert seeded.execute("SELECT 1").fetchone() == (1,), "the savepoint held"


def test_a_read_that_fails_on_a_round_nobody_could_count_leaves_it_its_own_sentence(
        seeded, language, tmp_path, monkeypatch, capsys):  # noqa: F811
    language("tr")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)
    monkeypatch.setattr(handler, "_first_round", lambda *a, **k: None)

    def boom(*a, **k):
        seeded.execute("SELECT * FROM a_table_that_does_not_exist")

    monkeypatch.setattr(records, "earlier_change_lines", boom)
    unknown = rounds.round(_ANOTHER)

    assert unknown["change"] == {"type": "docs", "text": _translated(_ANOTHER["summary"])}
    assert _line(seeded, _HEADS[0])["carried"] is False and "there is none to carry" in capsys.readouterr().err
    assert seeded.execute("SELECT 1").fetchone() == (1,), "the savepoint held"


# --- a first review whose worker died after its post ------------------------------------------------------------

class _TheWorkerDied(Exception):
    """Raised by a test to end the transaction a round ran in the way a dead worker ends it: rolled back."""


def _a_round_whose_worker_died_after_the_post(rounds, conn, intent, **kw) -> dict:
    """One round that POSTS and whose database writes are then lost, which is what happens when the process dies
    between the post and the commit (`worker.run_once` commits after the handler returns): the comment is on
    the page and the row knows nothing of the review — no ending, no published mark, no record of its line."""
    with pytest.raises(_TheWorkerDied):
        with conn.transaction():
            rounds.round(intent, **kw)
            raise _TheWorkerDied
    return rounds.posted[-1]


@pytest.mark.parametrize("lang, later_calls", [("tr", 1), ("en", 0)],
                         ids=["a Turkish installation translates once", "an English one asks nobody"])
def test_a_first_review_whose_worker_died_after_the_post_still_gives_the_later_rounds_their_line(
        seeded, language, tmp_path, monkeypatch, lang, later_calls):  # noqa: F811
    """🔴 THE RETRY TAKES THE EARLIER-ATTEMPT ENDING, AND ITS `complete` HAS REPLACED THE RECORD OF THE LINE THE PAGE
    SHOWS. That ending wrote `shown: null` and nothing of the sentence, so round two said `no_earlier_line` — and
    so did every round after it — about a pull request whose first review HAD a line.

    THROUGH THE HANDLER: the first round posts (attempt one); the same delivery runs again and finds its comment
    (`existing` answers its id), which is the ending; round two then carries. What it carries is the sentence
    the retry's own engine wrote, because what attempt one drew is no longer on record: a Turkish installation
    puts it into Turkish once, an English one reads it as written, and round three carries round two's line
    for nothing."""
    language(lang)
    rounds = _Rounds(seeded, tmp_path, monkeypatch)
    first = _a_round_whose_worker_died_after_the_post(rounds, seeded, _FIRST)
    drawn_first = first["change"]
    assert drawn_first is not None, "positive control: the first attempt posted a line"
    assert _line(seeded, _HEADS[0]) is None, "positive control: and nothing of it is on the row"
    asked_before = len(rounds.calls)

    retry = tmp_path / "the-retry"
    retry.mkdir()
    got = _review(seeded, retry, monkeypatch=monkeypatch, usage={**_USAGE, "intent": _FIRST},
                  posted=lambda *a, **k: pytest.fail("the retry posted a second summary"),
                  body=_body("pull_request", sha=_HEADS[0]), existing=lambda *a, **k: 5150)
    assert got == 5150 and len(rounds.calls) == asked_before, "positive control: the ending, before any reader"
    assert _line(seeded, _HEADS[0]) == {
        "shown": None, "why_not": "posted_by_an_earlier_attempt", "lang": lang, "first_round": True,
        "source": _FIRST["summary"], "kind": "feature"}

    second = rounds.round(_FIX_UP, lines=_SMALL)
    third = rounds.round(_ANOTHER, lines=_SMALL)

    assert second["change"] == drawn_first == third["change"], "the line the page had is the line it keeps"
    assert rounds.calls[asked_before:] == [(_FIRST["summary"], lang)] * later_calls
    for head in _HEADS[1:3]:
        record = _line(seeded, head)
        assert (record["shown"], record["carried"], record["source"]) == (True, True, _FIRST["summary"]), head


def test_a_retry_of_a_later_round_keeps_the_pull_requests_sentence_and_never_the_pushs(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """A LATER ROUND'S INTENT IS THE PUSH'S, and its retry keeps nothing of THAT: what it keeps is what the round
    followed — the pull request's sentence, from the same plan the posting path makes (`_change_plan`)."""
    language("en")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)
    rounds.round(_FIRST)
    _a_round_whose_worker_died_after_the_post(rounds, seeded, _FIX_UP)
    retry = tmp_path / "the-retry"
    retry.mkdir()

    got = _review(seeded, retry, monkeypatch=monkeypatch, usage={**_USAGE, "intent": _FIX_UP},
                  body=_body("pull_request", sha=_HEADS[1]), existing=lambda *a, **k: 5150)
    assert got == 5150, "positive control: the ending"

    assert _line(seeded, _HEADS[1]) == {"shown": None, "why_not": "posted_by_an_earlier_attempt", "lang": "en",
                                        "first_round": False, "source": _FIRST["summary"], "kind": "feature"}
    assert _FIX_UP["summary"] not in str(_line(seeded, _HEADS[1])), "the push's own sentence was kept"
    third = rounds.round(_ANOTHER)
    assert third["change"] == {"type": "feature", "text": _FIRST["summary"]}


def test_a_sentence_that_cannot_be_kept_costs_that_ending_nothing_but_the_sentence(
        seeded, language, tmp_path, monkeypatch, capsys):  # noqa: F811
    """THE ENDING OWES THE ROW A RECORD AND MAY NOT RAISE FOR A SENTENCE: it sits after the settlement of a review
    that is already on the page. Whatever goes wrong building what it keeps is a journal line, and the record is
    the one it always wrote."""
    language("tr")

    def boom(*a, **k):
        raise RuntimeError("the decision could not be made")

    monkeypatch.setattr(change_line, "decide", boom)

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage={**_USAGE, "intent": _FIRST},
                  body=_body("pull_request", sha=_HEADS[0]), existing=lambda *a, **k: 5150)

    assert got == 5150, "the ending still ends"
    assert _line(seeded, _HEADS[0]) == {"shown": None, "why_not": "posted_by_an_earlier_attempt", "lang": "tr",
                                        "first_round": True}
    assert "could not be kept (RuntimeError: the decision could not be made)" in capsys.readouterr().err


def test_that_ending_on_a_small_first_round_keeps_the_count_too(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("en")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)
    _a_round_whose_worker_died_after_the_post(rounds, seeded, _FIRST, lines=5)
    retry = tmp_path / "the-retry"
    retry.mkdir()
    rounds.size["lines"] = 5        # the retry prepares the same five lines

    got = _review(seeded, retry, monkeypatch=monkeypatch, usage={**_USAGE, "intent": _FIRST},
                  body=_body("pull_request", sha=_HEADS[0]), existing=lambda *a, **k: 5150)
    assert got == 5150, "positive control: the ending"

    assert _line(seeded, _HEADS[0]) == {
        "shown": None, "why_not": "posted_by_an_earlier_attempt", "lang": "en", "first_round": True,
        "source": _FIRST["summary"], "kind": "feature", "lines": 5}
    assert rounds.round(_FIX_UP, lines=5)["change"] is None and _line(seeded, _HEADS[1])["lines"] == 10
    assert rounds.round(_FIX_UP, lines=10)["change"] == {"type": "feature", "text": _FIRST["summary"]}


def test_a_held_later_round_whose_worker_died_still_counts_its_push(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """THE RUNNING TOTAL DOES NOT LOSE A PUSH TO A DEAD WORKER. Five lines, then five more on a round whose worker
    died after the post: its retry keeps the total (ten) beside `shown: null`. A third push of twelve then
    makes twenty-two and shows the line; counted from the first round's five alone it would be seventeen, and
    still small — which is what the control shows."""
    language("en")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)
    rounds.round(_FIRST, lines=5)
    _a_round_whose_worker_died_after_the_post(rounds, seeded, _FIX_UP, lines=5)
    retry = tmp_path / "the-retry"
    retry.mkdir()

    got = _review(seeded, retry, monkeypatch=monkeypatch, usage={**_USAGE, "intent": _FIX_UP},
                  body=_body("pull_request", sha=_HEADS[1]), existing=lambda *a, **k: 5150)

    assert got == 5150, "positive control: the ending"
    assert _line(seeded, _HEADS[1]) == {
        "shown": None, "why_not": "posted_by_an_earlier_attempt", "lang": "en", "first_round": False,
        "source": _FIRST["summary"], "kind": "feature", "lines": 10}
    assert rounds.round(_ANOTHER, lines=12)["change"] == {"type": "feature", "text": _FIRST["summary"]}

    for head in _HEADS[1:3]:
        seeded.execute("DELETE FROM reviews WHERE review_id = %s", (_rid(head),))
    (tmp_path / "control").mkdir()
    control = _Rounds(seeded, tmp_path / "control", monkeypatch)
    control.posted.append({})          # the first round is on the row already; the next head is the second
    assert control.round(_ANOTHER, lines=12)["change"] is None, "the control: five and twelve is still small"
    assert _line(seeded, _HEADS[1])["lines"] == 17


# --- a round whose translation failed ------------------------------------------------------------------------------

def _refusing(calls: list):
    return _reader(calls, change_line.Sentence(attempted=True, why_not="refused", reasons=["the sentence is one line"]))


def test_a_refused_translation_on_the_first_round_is_tried_again_by_the_second_and_carried_by_the_third(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """🔴 ONE FAILED READER CALL COST A NON-ENGLISH PULL REQUEST ITS LINE FOR GOOD. Round one's translation is
    refused: no line, and the row used to keep nothing of the sentence, so round two said `no_earlier_line` and
    so did every round after. The row keeps the source now. Round two — a fix-up push with a sentence of its
    own — asks the reader again FOR THE FIRST ROUND'S SENTENCE and draws it; round three carries it for
    nothing."""
    language("tr")
    calls: list = []
    rounds = _Rounds(seeded, tmp_path, monkeypatch, reader=_refusing(calls))

    first = rounds.round(_FIRST)
    assert first["change"] is None and calls == [(_FIRST["summary"], "tr")]
    assert _line(seeded, _HEADS[0]) == {
        "shown": False, "why_not": "refused", "lang": "tr", "reasons": ["the sentence is one line"], "seconds": None,
        "source": _FIRST["summary"], "kind": "feature", "first_round": True}

    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))
    second = rounds.round(_FIX_UP, lines=_SMALL)
    third = rounds.round(_ANOTHER, lines=_SMALL)

    drawn = {"type": "feature", "text": _translated(_FIRST["summary"])}
    assert second["change"] == drawn == third["change"]
    assert calls == [(_FIRST["summary"], "tr")] * 2, "asked again on the second round, and not on the third"
    assert (_line(seeded, _HEADS[1])["carried"], "seconds" in _line(seeded, _HEADS[1])) == (True, True)
    assert (_line(seeded, _HEADS[2])["carried"], "seconds" in _line(seeded, _HEADS[2])) == (True, False)


def test_a_translation_that_keeps_failing_is_tried_on_every_round_and_never_replaced_by_the_pushs_sentence(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("tr")
    calls: list = []
    rounds = _Rounds(seeded, tmp_path, monkeypatch, reader=_refusing(calls))

    rounds.round(_FIRST)
    rounds.round(_FIX_UP, lines=_SMALL)
    rounds.round(_ANOTHER, lines=_SMALL)

    assert calls == [(_FIRST["summary"], "tr")] * 3, "the first round's sentence, each time"
    assert [posted["change"] for posted in rounds.posted] == [None, None, None]
    for head in _HEADS[:3]:
        record = _line(seeded, head)
        assert (record["why_not"], record["source"]) == ("refused", _FIRST["summary"]), head


def test_the_round_that_reaches_the_threshold_with_a_refused_translation_does_not_lose_the_line(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """THE SHORTFALL THE KEPT SOURCE CLOSES. Five lines held; a thirty-line push takes the pull request past the
    threshold and its translation is refused. That round's record has no count, and the round after it — one
    line — would have had nothing to add to: it translates the first round's sentence and shows it."""
    language("tr")
    calls: list = []
    rounds = _Rounds(seeded, tmp_path, monkeypatch, reader=_refusing(calls))
    rounds.round(_FIRST, lines=5)
    assert calls == [], "positive control: a small first round asks nobody"
    reached = rounds.round(_FIX_UP, lines=30)
    assert reached["change"] is None and _line(seeded, _HEADS[1])["why_not"] == "refused"
    assert "lines" not in _line(seeded, _HEADS[1])

    monkeypatch.setattr(handler, "_change_sentence", _reader(calls))
    after = rounds.round(_ANOTHER, lines=1)

    assert after["change"] == {"type": "feature", "text": _translated(_FIRST["summary"])}
    assert calls == [(_FIRST["summary"], "tr")] * 2


# --- the size rule is the pull request's, counted across rounds ---------------------------------------------------

def _held(lines: int, *, first_round: bool) -> dict:
    return {"shown": False, "why_not": "small_change", "lang": "tr", "source": _FIRST["summary"], "kind": "feature",
            "lines": lines, "first_round": first_round}


def test_five_lines_then_thirty_shows_the_first_rounds_sentence_on_the_second_round(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """🔴 OPEN SMALL, THEN PUSH THE REAL WORK. The first round is five lines: no line, and the sentence is kept
    with its count. The second push is thirty: thirty-five lines is a pull request with a line, and the line is
    the FIRST round's sentence — the second round's own intent is the push's and is not drawn. This is the
    round that buys the translation, once."""
    language("tr")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)

    first = rounds.round(_FIRST, lines=5)
    assert first["change"] is None and rounds.calls == [] and _line(seeded, _HEADS[0]) == _held(5, first_round=True)

    second = rounds.round(_FIX_UP, lines=30)

    assert rounds.calls == [(_FIRST["summary"], "tr")], "translated once, on the round that shows it"
    assert second["change"] == {"type": "feature", "text": _translated(_FIRST["summary"])}
    assert _line(seeded, _HEADS[1]) == {
        "shown": True, "why_not": None, "lang": "tr", "reasons": [], "seconds": 2.6, "source": _FIRST["summary"],
        "sentence": _translated(_FIRST["summary"]), "kind": "feature", "carried": True, "first_round": False}


def test_five_lines_then_five_is_small_twice_and_the_count_says_ten(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("tr")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)

    rounds.round(_FIRST, lines=5)
    second = rounds.round(_FIX_UP, lines=5)

    assert second["change"] is None and rounds.calls == []
    assert _line(seeded, _HEADS[0]) == _held(5, first_round=True)
    assert _line(seeded, _HEADS[1]) == _held(10, first_round=False)


def test_five_five_twelve_shows_on_the_third_round_and_the_fourth_carries_it(
        seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """THE COUNT CHAINS — twelve on top of the first round's five alone would still be small; on top of the ten
    the second round recorded it is not — and once the line is shown it is carried like any other: one
    translation in four rounds, on the third."""
    language("tr")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)

    rounds.round(_FIRST, lines=5)
    rounds.round(_FIX_UP, lines=5)
    assert rounds.calls == [] and [posted["change"] for posted in rounds.posted] == [None, None]
    third = rounds.round(_ANOTHER, lines=12)
    fourth = rounds.round(_FIX_UP, lines=1)

    drawn = {"type": "feature", "text": _translated(_FIRST["summary"])}
    assert third["change"] == drawn == fourth["change"]
    assert rounds.calls == [(_FIRST["summary"], "tr")], "one translation, on the round that shows the line"
    assert [_line(seeded, head)["why_not"] for head in _HEADS] == ["small_change", "small_change", None, None]
    fourth_record = _line(seeded, _HEADS[3])
    assert (fourth_record["carried"], "seconds" in fourth_record, "lines" in fourth_record) == (True, False, False)


def test_a_push_nobody_could_count_shows_the_held_sentence(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    """ONE RULE FOR A COUNT NOBODY HAS, `decide`'s own for an unmeasured first round: it is not a small one."""
    language("en")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)
    rounds.round(_FIRST, lines=5)

    second = rounds.round(_FIX_UP, lines=None)

    assert second["change"] == {"type": "feature", "text": _FIRST["summary"]}
    assert _line(seeded, _HEADS[1])["carried"] is True


def test_a_first_round_over_the_threshold_is_what_it_was(seeded, language, tmp_path, monkeypatch):  # noqa: F811
    language("en")
    rounds = _Rounds(seeded, tmp_path, monkeypatch)

    first = rounds.round(_FIRST, lines=change_line.SMALL_CHANGE_LINES)

    assert first["change"] == {"type": "feature", "text": _FIRST["summary"]}
    assert _line(seeded, _HEADS[0]) == {
        "shown": True, "why_not": None, "lang": "en", "source": _FIRST["summary"], "sentence": _FIRST["summary"],
        "kind": "feature", "carried": False, "first_round": True}


# --- the read ---------------------------------------------------------------------------------------------------

def _row(conn, head: str, record, *, pr: int = 12, repo: str = "acme/widgets", installation: int = 7,
         completed: bool = True, ending=None, age: int = 0) -> str:
    """A review's row with `record` put on it by the product's own writer. `age` is how many minutes ago the row
    was first touched; `ending` is the word `funnel.settled` holds."""
    rid = review_id_for_delivery(_ReviewKey(installation_id=installation, repo=repo, pr=pr, head_sha=head))
    conn.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, usage, created_at) "
        "VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, %s, '{}'::jsonb, now() - make_interval(mins => %s))",
        (rid, installation, repo, pr, head, completed, age))
    if record is not None:
        records.record_change_line(conn, rid, record)
    if ending == "abandoned":
        records.record_abandoned(conn, rid, overtaken_by="another-head")
    elif ending is not None:
        records.settle(conn, rid, ending)
    return rid


def _ask(conn, *, review_id="this-review"):
    return records.earlier_change_lines(conn, 7, "acme/widgets", 12, review_id=review_id)


_GOOD = {"shown": True, "why_not": None, "lang": "tr", "source": "S", "sentence": "T", "kind": "feature",
         "carried": False, "first_round": True}


def test_the_read_returns_the_records_that_hold_a_sentence_as_they_were_stored(seeded):  # noqa: F811
    """THE RECORDS ARE WRITTEN BY THE PRODUCT'S OWN WRITER (`records.record_change_line`) and come back whole:
    a shown line, a sentence held back for size, and the ending that could not know what it drew — the three
    kinds `change_line.follow` decides from."""
    held = {"shown": False, "why_not": "small_change", "lang": "tr", "source": "S", "kind": "feature", "lines": 5,
            "first_round": True}
    unknown = {"shown": None, "why_not": "posted_by_an_earlier_attempt", "lang": "tr", "first_round": True,
               "source": "S", "kind": "feature"}
    _row(seeded, "h1", _GOOD, age=3)
    _row(seeded, "h2", held, age=2)
    _row(seeded, "h3", unknown, age=1)

    assert _ask(seeded) == [unknown, held, _GOOD], "all three, newest first"


@pytest.mark.parametrize("record", [
    None,
    {"shown": False, "why_not": "not_recorded", "lang": "tr", "first_round": True},
    {"shown": False, "why_not": "stood_down", "lang": "tr", "first_round": True},
    {"shown": None, "why_not": "posted_by_an_earlier_attempt", "lang": "tr", "first_round": False},
    {**_GOOD, "source": None},
    {**_GOOD, "source": 7},
    {**_GOOD, "source": ["S"]},
    {key: value for key, value in _GOOD.items() if key != "source"},
], ids=["no record", "no sentence recorded", "stood down", "an ending that kept none", "a null source",
        "a source that is a number", "a source that is a list", "a record from before the key"])
def test_the_read_passes_over_every_record_with_no_sentence(seeded, record):  # noqa: F811
    _row(seeded, "h1", record)
    assert _ask(seeded) == []

    _row(seeded, "h2", _GOOD)
    assert _ask(seeded) == [_GOOD], "the control: a record that holds one, beside it"


@pytest.mark.parametrize("how", [dict(completed=False), dict(ending="abandoned"), dict(ending="already_paid")],
                         ids=["never completed", "abandoned", "given up after a paid run"])
def test_a_round_that_showed_nobody_anything_is_not_read(seeded, how):  # noqa: F811
    """PUBLISHED ROUNDS ONLY — the question `earlier_round_ran(published_only=True)` asks, by its own predicate.
    A review abandoned because the head moved settled a line and showed it to nobody."""
    _row(seeded, "h1", _GOOD, **how)

    assert _ask(seeded) == []
    _row(seeded, "h2", _GOOD)
    assert _ask(seeded) == [_GOOD], "the control: the same record on a published round"


def test_the_read_stays_inside_this_pull_request_and_leaves_out_this_review(seeded):  # noqa: F811
    own = _row(seeded, "h1", _GOOD)
    _row(seeded, "h2", _GOOD, pr=13)
    _row(seeded, "h3", _GOOD, repo="acme/other")
    _row(seeded, "h4", _GOOD, installation=8)

    assert _ask(seeded, review_id=own) == [], "this review's own row, and three rows of other pull requests"
    assert _ask(seeded) == [_GOOD], "the control: asked as another review, the first row answers"


def test_the_read_is_newest_first(seeded):  # noqa: F811
    _row(seeded, "older", {**_GOOD, "sentence": "older"}, age=60)
    _row(seeded, "newer", {**_GOOD, "sentence": "newer"}, age=1)
    _row(seeded, "oldest", {**_GOOD, "sentence": "oldest"}, age=120)

    assert [record["sentence"] for record in _ask(seeded)] == ["newer", "older", "oldest"]


def test_the_first_rounds_sentence_outranks_a_newer_rounds_through_the_read(seeded):  # noqa: F811
    """THE READ AND THE RULE TOGETHER: a newer record whose round nobody could count holds another sentence, and
    the first round's is the one a later round follows."""
    _row(seeded, "first", _GOOD, age=60)
    _row(seeded, "unknown", {**_GOOD, "source": "from a push", "sentence": "[tr] from a push", "first_round": None},
         age=1)

    decision, ready = change_line.follow(_ask(seeded), lang="tr", changed=200)

    assert (decision.sentence, ready.text) == ("S", "T")


def test_of_two_first_rounds_the_older_ones_sentence_is_followed_through_the_read(seeded):  # noqa: F811
    """THE READ IS NEWEST FIRST AND THE RULE WANTS THE OLDEST FIRST ROUND. Two heads reviewed at once can both be
    counted first; the row touched earlier is the pull request as it was opened."""
    _row(seeded, "opened", _GOOD, age=60)
    _row(seeded, "pushed", {**_GOOD, "source": "from a push", "sentence": "[tr] from a push"}, age=1)
    assert [record["source"] for record in _ask(seeded)] == ["from a push", "S"], "positive control: newest first"

    decision, ready = change_line.follow(_ask(seeded), lang="tr", changed=200)

    assert (decision.sentence, ready.text) == ("S", "T")
