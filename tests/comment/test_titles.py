"""A three-to-six-word title per finding, one call for the review, and a gate.

Every competitor read on 2026-09-04 opens a finding with a bold title; ours opened with
the claim sentence and the index cut it at 95 characters. The title is written AFTER the
review by the reader seat, so the measured review does not move — and because it is a
model's answer, `check` is what decides whether it may stand above the claim.
"""
from __future__ import annotations

import pytest

from diffox.comment import titles


class _Client:
    def __init__(self, answer=None, raise_=None, dollars=0.0021):
        self.answer, self.raise_, self._dollars = answer, raise_, dollars
        self.calls: list = []

    def complete_structured(self, *, system, user, schema, model=None, effort=None,
                            cache_prefix=None, cache_user=False):
        self.calls.append({"system": system, "user": user, "schema": schema, "model": model})
        if self.raise_:
            raise self.raise_
        return self.answer

    def dollars(self):
        return self._dollars


_ROWS = [{"id": "aaaaaa", "claim": "installation_privacy returns the raw column value"},
         {"id": "bbbbbb", "claim": "The test asserts key presence, not the roster"}]


def test_one_call_carries_every_finding_and_answers_by_id():
    client = _Client({"titles": [{"id": "aaaaaa", "title": "Raw privacy value leaks through"},
                                 {"id": "bbbbbb", "title": "Roster test checks keys only."}]})
    out = titles.titles_for(_ROWS, "en", client=client, model="m")

    assert len(client.calls) == 1, "one call for the whole review"
    assert 'id="aaaaaa"' in client.calls[0]["user"] and 'id="bbbbbb"' in client.calls[0]["user"]
    assert out.attempted and not out.refused
    assert out.by_id == {"aaaaaa": "Raw privacy value leaks through",
                         "bbbbbb": "Roster test checks keys only"}, "trailing period dropped"
    assert out.dollars == 0.0021 and out.seconds is not None


def test_the_installation_language_is_asked_for():
    client = _Client({"titles": []})
    titles.titles_for(_ROWS, "tr", client=client)
    assert "Turkish" in client.calls[0]["system"]


@pytest.mark.parametrize("bad, reason", [
    ("", "no title"),
    ("one\ntwo", "one line"),
    ("```code```", "code fence"),
    ("x" * 61, "characters"),
    ("one two three four five six seven eight nine ten", "more than"),
    ("Bug", "fewer than"),
    ("installation_privacy returns the raw column value.", "claim again"),
    ("has a <!-- marker -->", "marker"),
])
def test_the_gate_refuses_each_shape_a_model_has_produced(bad, reason):
    reasons = titles.check(_ROWS[0]["claim"], bad)
    assert reasons and any(reason in r for r in reasons), reasons


def test_the_gate_lets_a_good_title_through():
    assert titles.check(_ROWS[0]["claim"], "Raw privacy value leaks through") == []


def test_a_refused_title_leaves_the_claim_and_is_counted():
    client = _Client({"titles": [{"id": "aaaaaa", "title": _ROWS[0]["claim"]},
                                 {"id": "bbbbbb", "title": "Roster test checks keys only"}]})
    out = titles.titles_for(_ROWS, "en", client=client)
    assert out.by_id == {"bbbbbb": "Roster test checks keys only"}
    assert "aaaaaa" in out.refused


def test_an_id_the_model_invented_is_COUNTED_and_a_missing_one_is_refused():
    """A model that invents ids is misbehaving, and a funnel that cannot see that cannot
    say so — the count is what the journal line prints. The invented title is never
    published."""
    client = _Client({"titles": [{"id": "zzzzzz", "title": "Not asked"},
                                 {"id": "aaaaaa", "title": "Raw privacy value leaks through"}]})
    out = titles.titles_for(_ROWS, "en", client=client)
    assert set(out.by_id) == {"aaaaaa"} and "zzzzzz" not in out.refused
    assert out.invented == 1
    assert out.refused == {"bbbbbb": ["no title returned"]}
    # POSITIVE CONTROL: a well-behaved answer invents nothing.
    assert titles.titles_for(_ROWS, "en", client=_Client({"titles": []})).invented == 0


def test_a_client_that_raises_is_an_attempt_with_an_error_and_never_an_exception():
    client = _Client(raise_=TimeoutError("slow"))
    out = titles.titles_for(_ROWS, "en", client=client)
    assert out.attempted and out.error_type == "TimeoutError" and not out.by_id


def test_an_answer_without_a_titles_list_refuses_everything():
    out = titles.titles_for(_ROWS, "en", client=_Client({"nope": 1}))
    assert out.attempted and set(out.refused) == {"aaaaaa", "bbbbbb"} and not out.by_id


def test_no_client_and_no_rows_are_not_attempts():
    assert titles.titles_for(_ROWS, "en", client=None).attempted is False
    assert titles.titles_for([], "en", client=_Client({"titles": []})).attempted is False


def test_a_call_that_never_answers_is_ABANDONED_at_the_batch_deadline():
    """🔴 THE STAGE HAD NO CLOCK AT ALL, and its two siblings both have one
    (`translate/publish.DEADLINE_S` 90 s, `fix/publish.DEADLINE_S` 45 s). The client's own
    `timeout` is httpx's per-read GAP and not a wall clock — `ok` calls of 2994, 2774 and
    2201 s were measured under a 600 s client — so a title call that kept streaming held
    the customer's comment for as long as the endpoint felt like talking, with the post
    waiting on it.

    THE MONEY IS SPENT EITHER WAY. Nothing here can cut a synchronous call off; what the
    deadline buys is the right to stop waiting, which is the same price `fanout` records
    its two other callers accepting."""
    import threading

    blocked = threading.Event()

    class _Hangs(_Client):
        def complete_structured(self, **kw):
            blocked.wait(30.0)
            return {"titles": []}

    out = titles.titles_for(_ROWS, "en", client=_Hangs(), deadline_s=0.3)

    assert out.attempted is True, "the money was spent; this is not a stage nobody asked"
    assert out.error_type == "Deadline", out
    assert "0.3" in (out.error or ""), out
    assert out.by_id == {}
    # THE CALL IS STILL RUNNING, so the client's usage list is empty and its `dollars()`
    # answers 0.0 for a call the gateway will bill. A measured zero is the wrong one of
    # the three states — "ran, cost nothing" — and the bill turns it into a priced stage
    # instead of an `/unmeasured` one. `fix/publish` and `translate/publish` both answer
    # `None` on this branch; this stage did not, and wrote `{"dollars": 0.0, "calls": 1}`.
    assert out.dollars is None, out
    blocked.set()


def test_the_deadline_does_NOT_cut_a_call_that_answers_in_time():
    """The positive control, without which the test above is satisfied by a stage that
    never returns a title at all."""
    client = _Client({"titles": [{"id": "aaaaaa", "title": "Roster claim is unbacked"}]})

    out = titles.titles_for(_ROWS, "en", client=client, deadline_s=5.0)

    assert out.by_id == {"aaaaaa": "Roster claim is unbacked"} and out.attempted


def test_a_deadline_ALREADY_SPENT_asks_NOTHING_and_bills_NOTHING():
    """🔴 NEVER-ASKED IS NOT ASKED-AND-ABANDONED, AND THE BILL IS WHY. `fan_out` keeps
    SKIPPED apart from UNFINISHED because one cost money and the other did not; the first
    version of this branch collapsed them under `attempted=True`, and `handler._titles`
    bills on exactly that flag — so a call nobody made would have been written to the row
    as `{"dollars": 0.0, "calls": 1}`."""
    asked: list = []

    class _Counts(_Client):
        def complete_structured(self, **kw):
            asked.append(kw)
            return {"titles": []}

    out = titles.titles_for(_ROWS, "en", client=_Counts(), deadline_s=0.0)

    assert asked == [], "the clock was already spent; no model may be asked"
    assert out.attempted is False, (
        "nothing was spent, so this is not an attempt and the bill gets no titles stage")
    assert out.error_type == "DeadlineBeforeStart", out
    assert out.dollars is None, out


def test_a_caller_THAT_NAMES_NO_DEADLINE_still_gets_the_constant():
    """Not a number typed into a call site. `handler._titles` names none, and a default of
    `None` there would leave the shipped path exactly as unbounded as it was while every
    test above went green. Read from the signature, because that is where the default a
    caller inherits actually lives."""
    import inspect

    assert (inspect.signature(titles.titles_for).parameters["deadline_s"].default
            == titles.DEADLINE_S)
    assert titles.DEADLINE_S > 0


# ---- a label naming a translation is not part of the title ----------------------------
#
# A review once published "Türkçe çeviri: " as the first words of two translated claims,
# and the seat that writes those translations writes these titles. Every check above passed
# "Türkçe çeviri: Boş değer hatası": a label ADDS, and the checks look for what is wrong.


def test_a_title_that_opens_with_a_translation_label_is_published_without_it():
    client = _Client({"titles": [{"id": "aaaaaa", "title": "Türkçe çeviri: Boş değer hatası"}]})

    out = titles.titles_for(_ROWS[:1], "tr", client=client)

    assert out.by_id == {"aaaaaa": "Boş değer hatası"}, out
    assert out.stripped == {"aaaaaa": "Türkçe çeviri:"}, "what was taken off is recorded"


def test_CONTROL_a_title_that_merely_carries_a_colon_is_kept_whole():
    client = _Client({"titles": [{"id": "aaaaaa", "title": "Gizlilik değeri: ham sütun sızıyor"}]})

    out = titles.titles_for(_ROWS[:1], "tr", client=client)

    assert out.by_id == {"aaaaaa": "Gizlilik değeri: ham sütun sızıyor"}, out
    assert out.stripped == {}


def test_a_label_and_nothing_after_it_is_no_title():
    client = _Client({"titles": [{"id": "aaaaaa", "title": "Türkçe çeviri:"}]})

    out = titles.titles_for(_ROWS[:1], "tr", client=client)

    assert out.by_id == {} and out.refused == {"aaaaaa": ["the model returned no title"]}, out
