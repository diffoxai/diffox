# tests/translate/test_translate_fields.py
"""Translating a finding's three fields, and never letting that cost a review.

🔴 THE RISK THIS SHAPE EXISTS FOR. On the hosted path `post` is unprotected: an exception
there returns the delivery to `pending`, the second attempt does not yet hit the
already-reviewed guard, and the review is CLONED, PREPARED AND PAID FOR A SECOND TIME. The
third attempt hits the guard and no comment is ever posted. A deterministic translation
error therefore costs two reviews and publishes nothing — and the Actions path's shields
(`continue-on-error`, `change_diagram`'s own try/except, both retired on 2026-09-13) never
existed over there.

So this function returns an ENVELOPE and never raises. Every test below that describes a
failure asserts that.
"""
from __future__ import annotations

import threading

import pytest

from diffox.translate import fields as tf


class _Raising:
    """A client that fails the way a rate limit or a shape change does."""

    def __init__(self, exc=None):
        self.calls = 0
        self._exc = exc or RuntimeError("429 from the vendor")

    def complete_structured(self, **kwargs):
        self.calls += 1
        raise self._exc


class _Fixed:
    """A client that answers with whatever it was handed, for EVERY finding in the call.

    🔴 THE SHAPE IS THE BATCH'S, because the call is the review's: one call carries every
    finding with its index and answers `{"findings": [{"i": …, …fields}, …]}`. The fake
    counts the findings in the prompt it was given rather than being told how many, so a
    test that hands two rows cannot pass against a client answering about one.
    """

    def __init__(self, answer):
        self.calls: list[dict] = []
        self._answer = answer

    def complete_structured(self, **kwargs):
        self.calls.append(kwargs)
        asked = kwargs.get("user", "").count('<finding i="')
        return {"findings": [dict(self._answer, i=i) for i in range(max(asked, 1))]}


_ROW = {"claim": "The `retryCount` is never reset",
        "failure_scenario": "a 403 leaves it at 3 forever",
        "fix": "reset `retryCount` in the error branch"}


def test_a_translation_that_keeps_every_literal_is_accepted():
    client = _Fixed({"claim": "`retryCount` hiç sıfırlanmıyor",
                     "failure_scenario": "bir 403 onu sonsuza dek 3'te bırakıyor",
                     "fix": "hata dalında `retryCount` sıfırlansın"})

    out = tf.translate_fields([_ROW], "tr", client=client, language_last=False)

    assert len(out) == 1
    assert out[0].attempted is True
    assert out[0].error is None
    assert out[0].refused == {}
    assert out[0].fields["claim"] == "`retryCount` hiç sıfırlanmıyor"


def test_a_RENAMED_SYMBOL_refuses_the_WHOLE_finding_and_not_just_the_field():
    """The plan's rule, and the only one that keeps a comment coherent: a finding whose
    claim survived translation and whose fix did not would be published half in each
    language, arguing with itself. One missing literal, and the reader gets the English.
    """
    client = _Fixed({"claim": "`retryCount` hiç sıfırlanmıyor",
                     "failure_scenario": "bir 403 onu sonsuza dek 3'te bırakıyor",
                     "fix": "hata dalında yenidenDenemeSayisi sıfırlansın"})

    out = tf.translate_fields([_ROW], "tr", client=client, language_last=False)[0]

    assert out.fields == {}, "a half-translated finding reached the caller"
    assert "fix" in out.refused
    assert any("retryCount" in r for r in out.refused["fix"]), out.refused
    assert out.attempted is True, "the reader is owed `x.untranslated`, not silence"


@pytest.mark.parametrize("exc", [RuntimeError("429"), ValueError("bad json"),
                                 KeyError("shape"), TimeoutError("deadline")])
def test_a_client_that_raises_becomes_an_ENVELOPE_and_never_an_EXCEPTION(exc):
    """🔴 THE EXPENSIVE ONE. A raise here returns the delivery to `pending` and the
    review is paid for a second time — see this module's docstring."""
    client = _Raising(exc)

    out = tf.translate_fields([_ROW], "tr", client=client, language_last=False)[0]

    assert out.fields == {}
    assert out.error and str(exc.args[0]) in out.error
    assert out.attempted is True


def test_a_failure_is_NOT_retried():
    """`retries=0` is the decision, and the reason is the deadline: this runs between a
    review finishing and its comment being posted, so a retry is a reader waiting."""
    client = _Raising()

    tf.translate_fields([_ROW, _ROW], "tr", client=client, language_last=False)

    assert client.calls == 1, "one call per REVIEW, and not one more"


# ---- what leaves this process, and what never does ---------------------------------
#
# ⚠️ THESE FOUR WERE WRITTEN AFTER the behaviour they describe, which is not the order
# this repository trusts: a test written against existing code verifies the cases its
# author remembered. Each is therefore MUTATION-VERIFIED — the production line it
# describes was reverted and the test watched to fail — because that is the guarantee
# "watch it fail first" exists to give, recovered afterwards rather than skipped.


def test_the_verbatim_QUOTE_never_leaves_this_process():
    """`contradicted_by` is a span of the reader's own file, checked character for
    character by `quote_gate`. Translating it would destroy the one piece of evidence in
    the comment that is not model output — so it is not in the payload at all, which is
    stronger than asking a model not to touch it."""
    client = _Fixed({"claim": "x", "failure_scenario": "y", "fix": "z"})
    row = dict(_ROW, contradicted_by="def spool(): return 0o755")

    tf.translate_fields([row], "tr", client=client, language_last=False)

    sent = client.calls[0]
    assert "0o755" not in sent["user"], sent["user"]
    assert "contradicted_by" not in sent["schema"]["properties"]


def test_a_field_the_finding_does_not_have_is_not_asked_for():
    """A schema that requires `fix` from a finding with no `fix` invites the model to
    invent one — and an invented remedy reads exactly like a real one."""
    client = _Fixed({"claim": "iddia", "failure_scenario": "senaryo"})

    out = tf.translate_fields([{"claim": "claim", "failure_scenario": "scenario"}],
                              "tr", client=client, language_last=False)[0]

    # THE FINDING'S OWN BLOCK IS WHERE THE FIELDS ARE NOW — the schema describes the batch
    # and lists every translatable field because SOME finding in a review may have one.
    # What must not happen is this finding being handed a `fix` tag to fill in.
    asked = client.calls[0]["user"]
    assert "<claim>" in asked and "<failure_scenario>" in asked
    assert "<fix>" not in asked, asked
    assert out.refused == {}, out.refused


def test_the_LENGTH_CAP_applies_to_the_claim_and_not_to_the_others():
    """p90 of published claims is 394 characters, so 400 is the lid — and it is a claim
    ceiling, not a prose ceiling: a `fix` is allowed to be long."""
    long_text = "uzun " * 200
    # THE CLAIM AND THE SCENARIO COME BACK IN OTHER WORDS, because one handed back as it
    # went is refused as untranslated (`gate.unchanged`) — a reason this test is not about.
    client = _Fixed({"claim": long_text, "failure_scenario": "senaryo", "fix": "f"})
    assert "claim" in tf.translate_fields(
        [{"claim": "c", "failure_scenario": "s", "fix": "f"}], "tr",
        client=client, language_last=False)[0].refused

    client = _Fixed({"claim": "iddia", "failure_scenario": "senaryo", "fix": long_text})
    assert tf.translate_fields(
        [{"claim": "c", "failure_scenario": "s", "fix": "f"}], "tr",
        client=client, language_last=False)[0].refused == {}


def test_a_translator_that_answers_with_a_MESSAGE_instead_of_fields_is_refused():
    """The one thing this contract cannot survive silently. A model that returns prose
    where a field was asked for would otherwise put `None` into the comment body."""
    # ONE VARIABLE. The first version answered `{"claim": "iddia"}` — a translation that
    # also DROPS `retryCount`, so `claim` was refused for a reason the test is not about
    # and the assertion failed while naming the wrong cause. The claim below is faithful;
    # the only thing wrong with this answer is the two fields that are not in it.
    client = _Fixed({"claim": "`retryCount` hiç sıfırlanmıyor"})

    out = tf.translate_fields([_ROW], "tr", client=client, language_last=False)[0]

    assert out.fields == {}
    assert set(out.refused) == {"failure_scenario", "fix"}


def test_a_REFUSED_finding_still_carries_what_the_translator_said():
    """🔴 WITHOUT THIS A PAID RUN CANNOT BE REPLAYED, which is the rule this repository
    states most often: a deterministic gate is evaluated by enumerating its disagreement
    set over findings already on disk, at $0, never by buying a second sample.

    The first paid run of the translation probe stored refusal REASONS and threw the
    text away. The gate was then found to have two false-positive shapes, and answering
    "what would the fixed gate have refused?" meant paying for the same 300 translations
    again. The refusal is a JUDGEMENT about the raw answer, so the raw answer is what has
    to survive it.
    """
    client = _Fixed({"claim": "`retryCount` hiç sıfırlanmıyor",
                     "failure_scenario": "bir 403 onu sonsuza dek 3'te bırakıyor",
                     "fix": "hata dalında yenidenDenemeSayisi sıfırlansın"})

    out = tf.translate_fields([_ROW], "tr", client=client, language_last=False)[0]

    assert out.fields == {}, "the finding is still refused"
    assert out.raw["fix"] == "hata dalında yenidenDenemeSayisi sıfırlansın", (
        "the judgement survived and the text it judged did not")
    assert out.raw["claim"] == "`retryCount` hiç sıfırlanmıyor"


def test_an_answer_that_is_not_a_DICT_is_an_envelope_too():
    """🔴 THE FUNCTION BROKE ITS OWN ZERO-RAISE PROMISE, one line outside the `try`.

    `(answer or {}).get(name)` assumes a mapping. A client that hands back a string —
    an error body, unparsed text, a shape change — made that `AttributeError: 'str'
    object has no attribute 'get'`, which is exactly the uncaught exception this whole
    module exists to prevent, in the module that documents why. Measured, then fixed.

    The same anomaly `collect_outcomes` guarded twice for the same reason: what a caller
    hands back is whatever an endpoint decoded, not what the type hint says.
    """
    class _NotADict:
        def complete_structured(self, **_):
            return "the vendor said something that is not JSON"

    out = tf.translate_fields([_ROW], "tr", client=_NotADict(), language_last=False)[0]

    assert out.fields == {}
    assert out.attempted is True
    assert out.error and "dict" in out.error.lower(), out.error


class _OneIsSlow:
    """Answers everybody except the FIRST caller, who waits to be released.

    With one call per review the first caller is the ONLY caller, so this now models a
    slow review rather than a slow finding — which is the whole of what the deadline can
    still be about.

    A REAL WAIT AND NOT A SCRIPTED CLOCK. The test this replaced drove the deadline with
    a sticking `readings` list, which encoded the ORDER the sequential implementation
    happened to read the clock in — so it asserted the implementation rather than the
    behaviour, and it could not survive the calls being started together. Its own comment
    already warned that "counting its reads would make this test fail on a refactor that
    changes nothing about deadlines"; the refactor came, and it did.
    """

    ANSWER = {"claim": "`retryCount` hiç sıfırlanmıyor",
              "failure_scenario": "bir 403 onu 3'te bırakıyor",
              "fix": "hata dalında `retryCount` sıfırlansın"}

    def __init__(self, release):
        self.release, self.calls = release, []
        self._lock = threading.Lock()

    def complete_structured(self, **kwargs):
        with self._lock:
            mine = len(self.calls)
            self.calls.append(mine)
        if mine == 0:
            self.release.wait(timeout=30)
        asked = kwargs.get("user", "").count('<finding i="')
        return {"findings": [dict(self.ANSWER, i=i) for i in range(max(asked, 1))]}


def test_A_SLOW_CALL_COSTS_EVERY_FINDING_IN_IT_AND_LEAVES_NO_HALF_CHUNK(monkeypatch):
    """🔴 THE TRADE THIS STAGE MAKES, WRITTEN DOWN — per CALL, since the review is asked
    about in chunks of `CHUNK_ROWS` (the three findings below are pinned to one call).

    Per finding, a slow answer cost that finding and the review arrived half in each
    language — measured on the box over four days, 30% of Turkish reviews had at least
    one untranslated finding. Per REVIEW, a slow answer costs all of it and the reader
    gets one language with `x.untranslated` saying why. That is the better half of the
    trade; the reason it was taken is price, measured in production on 2026-09-06:
    twelve calls per review against the title stage's one, at the same price per call, for
    49% of what a review cost.

    What it must NOT do is pretend: a finding the deadline gave up on is `attempted` with
    an error, not an untried one — the reader is owed `x.untranslated` either way, and the
    record has to say which of the two happened.
    """
    monkeypatch.setattr(tf, "CHUNK_ROWS", 3)
    release = threading.Event()
    client = _OneIsSlow(release)
    try:
        out = tf.translate_fields([_ROW, _ROW, _ROW], "tr", client=client,
                                  deadline_s=0.4, language_last=False)
    finally:
        release.set()

    assert len(out) == 3, "one outcome per finding, whatever happened to the call"
    assert len(client.calls) == 1, "one call carried the three"
    # NOBODY IN THE CALL IS HALF-TRANSLATED. Either they all made it or none of them did.
    assert sum(1 for row in out if row.fields) == 0, [row.error for row in out]
    for row in out:
        assert row.attempted is True, "a finding given up on is not an untried one"
        assert "still being asked about" in (row.error or ""), row.error


def test_an_ABANDONED_call_is_marked_so_the_caller_can_price_the_run():
    """🔴 THE ONE NUMBER THAT REACHES THE CUSTOMER, SILENTLY SHORT.

    `Translated` had no machine-readable ending — only free text in `error` — so
    `translations_for` could not tell an ABANDONED call (still running, its usage row
    landing after the price is read) from any other failure. The sibling stage guards
    exactly that; this side could not express the question. And this side's number does
    not stop at the journal: `summary.render` prints it on the pull request.
    """
    release = threading.Event()
    client = _OneIsSlow(release)
    try:
        out = tf.translate_fields([_ROW, _ROW], "tr", client=client, deadline_s=0.4, language_last=False)
    finally:
        release.set()

    # THE CALL IS THE REVIEW'S, so an abandoned call is every finding's ending.
    abandoned = [row for row in out if row.error_type == "Deadline"]
    assert len(abandoned) == 2, [row.error_type for row in out]
    # AND THE ONE THAT COST NOTHING IS A DIFFERENT WORD, or the caller would refuse to
    # price a run in which nothing was actually left running.
    assert all(row.error_type != "DeadlineBeforeStart" for row in abandoned)


def test_a_finding_that_TRANSLATED_carries_no_ending_at_all():
    """The control. An `error_type` set on every envelope would make the caller treat
    every run as unpriceable and take the translation cost out of the record."""
    out = tf.translate_fields([_ROW], "tr", client=_OneIsSlow(_released_gate()), language_last=False)

    assert out[0].error_type is None, out[0]
    assert out[0].fields, out[0]


def _released_gate():
    gate = threading.Event()
    gate.set()
    return gate


def test_AN_ANSWER_IS_JOINED_BY_THE_INDEX_IT_WAS_GIVEN_AND_NEVER_BY_POSITION(monkeypatch):
    """🔴 THE WORST THING A BATCHED STAGE CAN DO, and every gate would pass it.

    One call carries the whole review, so the answer has to be handed back to the finding
    it belongs to. A model that answers out of order, or omits one finding, would — joined
    by POSITION — attach the second finding's text to the first: a translation that keeps
    every identifier, sits under the length cap and describes somebody else's code. The
    reader has no way to see it and neither has the gate.

    So each finding travels with its `i` and comes back by it. One that never comes back
    is refused and published in English with `x.untranslated`, which is the honest ending.
    """
    # Three findings in ONE call, so the answer's `i` values are about one prompt.
    monkeypatch.setattr(tf, "CHUNK_ROWS", 3)

    class _OutOfOrder:
        """Answers the SECOND finding first and never answers the first."""

        def complete_structured(self, **kwargs):
            assert '<finding i="0">' in kwargs["user"], kwargs["user"]
            return {"findings": [
                {"i": 2, "claim": "üçüncü", "failure_scenario": "s3", "fix": "f3"},
                {"i": 1, "claim": "ikinci", "failure_scenario": "s2", "fix": "f2"},
            ]}

    # PLAIN PROSE, NO IDENTIFIERS AND NO DIGITS: the gate refuses a translation that drops
    # a protected literal — a number included — and this test is about WHICH finding an
    # answer lands on, not about the gate. Numbering the claims made every row refuse.
    rows = [{"claim": f"the {word} claim", "failure_scenario": "it breaks", "fix": "fix it"}
            for word in ("first", "second", "third")]
    out = tf.translate_fields(rows, "tr", client=_OutOfOrder(), language_last=False)

    assert len(out) == 3
    assert out[1].fields["claim"] == "ikinci", out[1]
    assert out[2].fields["claim"] == "üçüncü", out[2]
    # THE ONE NOBODY ANSWERED IS REFUSED, not given its neighbour's words.
    assert out[0].fields == {}, out[0]
    assert out[0].attempted is True and out[0].refused, out[0]


def test_A_FINDING_INVENTED_BY_THE_MODEL_IS_DROPPED_AND_CHANGES_NOBODY():
    """An index the model was not given belongs to no finding of this review. Kept, it
    would either raise or overwrite a real one; dropped, the review is unchanged."""
    class _Invents:
        def complete_structured(self, **_):
            return {"findings": [
                {"i": 0, "claim": "birinci", "failure_scenario": "s", "fix": "f"},
                {"i": 9, "claim": "hayalet", "failure_scenario": "s", "fix": "f"},
            ]}

    out = tf.translate_fields(
        [{"claim": "a claim", "failure_scenario": "it breaks", "fix": "fix it"}],
        "tr", client=_Invents(), language_last=False)

    assert len(out) == 1
    assert out[0].fields["claim"] == "birinci", out[0]


def test_the_batched_schema_is_strict_because_the_gateway_refuses_anything_else():
    """🔴 THREE HOURS OF $0.0000 TRANSLATIONS. The gateway's structured output wants every
    object closed and every property required; the first batched shape left the three
    fields optional and every call in production was a 400 the caller absorbed into
    `x.untranslated`. Asserted over the schema itself, walking every object in it, so the
    next field added to this shape cannot reopen it."""
    _system, _user, schema = tf._prompt([{"claim": "a", "failure_scenario": "b", "fix": "c"}], "tr",
                                        language_last=False)

    from diffox.llm import schemas  # noqa: PLC0415

    assert schemas.open_objects(schema) == []
    # A finding without a `fix` is still asked about with the full shape: the empty
    # string it answers for `fix` is never read, because `_judge` reads the row's fields.
    assert "fix" in schema["properties"]["findings"]["items"]["required"]


# ---- chunks -----------------------------------------------------------------------
#
# ONE CALL FOR THE REVIEW missed its own deadline on the seat that shipped: 27 s for one
# finding, 61 s for three, 74 s for six, against a 60 s batch — and production abandoned
# the whole translation of a 6- and an 8-finding review the same afternoon, paid for and
# thrown away. The review is now asked about `CHUNK_ROWS` findings per call, the calls in
# parallel, and every ending attaches to the chunk it belongs to.

_WORDS = ("zero", "one", "two", "three", "four", "five", "six")


class _Echo:
    """Answers every finding in the prompt with its own claim's word, whatever thread
    asked. Reading the word back from the prompt is what makes the answer deterministic
    under `fan_out`'s threads — a call counter would not be."""

    def __init__(self, raise_on: str | None = None):
        self.calls: list[str] = []
        self._raise_on = raise_on

    def complete_structured(self, **kwargs):
        user = kwargs["user"]
        self.calls.append(user)
        if self._raise_on and self._raise_on in user:
            raise RuntimeError("429 from the vendor")
        import re  # noqa: PLC0415
        words = re.findall(r"<claim>\nthe (\w+) claim\n</claim>", user)
        return {"findings": [{"i": i, "claim": f"{w} translated", "failure_scenario": "s",
                              "fix": "f"} for i, w in enumerate(words)]}


def _seven():
    return [{"claim": f"the {w} claim", "failure_scenario": "it breaks", "fix": "fix it"}
            for w in _WORDS]


def test_a_review_is_asked_about_CHUNK_ROWS_findings_per_call_and_every_answer_lands_on_its_own_row(monkeypatch):
    monkeypatch.setattr(tf, "CHUNK_ROWS", 3)
    client = _Echo()

    out = tf.translate_fields(_seven(), "tr", client=client, language_last=False)

    assert len(client.calls) == 3, "seven findings in threes: 3 + 3 + 1"
    assert sorted(c.count('<finding i="') for c in client.calls) == [1, 3, 3]
    assert all('<finding i="0">' in c for c in client.calls), "indices are the chunk's own"
    assert [t.fields["claim"] for t in out] == [f"{w} translated" for w in _WORDS]


def test_a_chunk_that_raises_marks_ITS_findings_and_nobody_elses(monkeypatch):
    """The version with one batch wrote `for _ in rows` on the failure branches, which
    was right only while the batch was the review: under chunks it would have handed
    the whole review seven envelopes for one failed call."""
    monkeypatch.setattr(tf, "CHUNK_ROWS", 3)
    client = _Echo(raise_on="the three claim")

    out = tf.translate_fields(_seven(), "tr", client=client, language_last=False)

    assert len(out) == 7
    assert [bool(t.fields) for t in out] == [True, True, True, False, False, False, True]
    assert {t.error_type for t in out[3:6]} == {"RuntimeError"}
    assert out[6].fields["claim"] == "six translated"


def test_CHUNK_ROWS_is_the_shipped_size_and_a_review_of_that_many_is_one_call():
    client = _Echo()
    rows = _seven()[:tf.CHUNK_ROWS]

    tf.translate_fields(rows, "tr", client=client, language_last=False)

    assert len(client.calls) == 1
    assert tf.CHUNK_ROWS == 2, "sized to the measured call; change the number WITH the measurement"
