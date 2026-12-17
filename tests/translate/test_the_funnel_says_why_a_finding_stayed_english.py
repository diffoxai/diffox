# tests/translate/test_the_funnel_says_why_a_finding_stayed_english.py
"""Why ONE finding came back in the reviewer's language, from the payload alone.

🔴 THE ANSWER WAS PRODUCED AND THEN DROPPED. `translate_fields` builds
`Translated.refused` (the gate's sentences, per field), `.raw`, `.error` and
`.error_type` for every row; `translations_for` read `.fields` and let the rest fall on
the floor, and the journal printed `attempted=/translated=` and nothing else. So a
Turkish installation whose finding arrived in English left a record that could not say
whether the gate refused a literal, the model returned no text, or the call never
landed — five endings, one number.

Measured on the box over Sep 06 09:33 – Sep 08 06:41: **22.3%** of published findings
reached the reader in English, in 34.6% of reviews, and not one of them says
why. The sibling stage already answers this — `fix/publish.Suggestions` carries
`refused`, `errored`, `errors`, `examples` and `reasons` — so the names here are ITS
names, because two funnels with two vocabularies are two things to learn.
"""
from __future__ import annotations

from diffox.translate import publish


def _row(fp="abcdef123456", published=True, claim="The `retryCount` is never reset"):
    return {"fingerprint": fp, "published": published,
            "finding": {"claim": claim,
                        "failure_scenario": "a 403 leaves it at 3",
                        "fix": "reset `retryCount` in the error branch"}}


class _Fixed:
    """Answers whatever it was built with, per finding index. Carries `dollars()`
    because the real client does — a fake that answers only what a test calls is how a
    contract goes unchecked."""

    def __init__(self, answer, dollars=0.004):
        self.calls: list[dict] = []
        # A ROW PER CALL, BECAUSE THE REAL CLIENT HAS ONE and `translations_for` reads
        # `len(client.usage)` BY NAME for `calls=`. A fake without it makes the price
        # unreadable and prints a journal line saying so, under a test that is green.
        self.usage: list[dict] = []
        self._answer = answer

    def complete_structured(self, **kwargs):
        self.calls.append(kwargs)
        self.usage.append({"thoughts": 12})
        asked = kwargs.get("user", "").count('<finding i="')
        return {"findings": [dict(self._answer, i=i) for i in range(max(asked, 1))]}

    def dollars(self):
        return 0.004


class _Raises:
    def __init__(self, exc):
        self._exc = exc
        self.usage: list[dict] = []

    def complete_structured(self, **kwargs):
        raise self._exc

    def dollars(self):
        return None


_MANGLED = {"claim": "`retryCount` hiç sıfırlanmıyor",
            "failure_scenario": "bir 403 onu 3'te bırakıyor",
            # THE LITERAL THE GATE PROTECTS, RENAMED. This is the refusal the gate exists
            # for, and the sentence it writes is the thing this test is about.
            "fix": "hata dalında `yenidenDeneSayaci` sıfırlansın"}


def test_a_gate_refusal_names_the_field_and_the_literal():
    """`refused=1` says how many; the sentence says WHICH literal went missing, which is
    the half a count cannot carry and the half an operator would act on."""
    out = publish.translations_for([_row()], "tr", client=_Fixed(_MANGLED))

    assert out["translations"] == {}, "a mangled literal must not reach the reader"
    assert out["funnel"]["refused"] == 1
    assert out["funnel"]["errored"] == 0
    why = out["funnel"]["reasons"]["abcdef"]
    assert "fix" in why, f"the field is not named: {why}"
    assert "retryCount" in why, f"the missing literal is not named: {why}"


def test_a_clean_translation_leaves_an_empty_funnel_and_not_a_missing_one():
    """Empty is a MEASUREMENT — calls were made, none was refused. A key that vanishes
    on the happy path makes the strict read in `_journal_translation` the thing that
    breaks, and turns "nothing was wrong" back into "the stage never ran"."""
    good = {"claim": "`retryCount` hiç sıfırlanmıyor",
            "failure_scenario": "bir 403 onu 3'te bırakıyor",
            "fix": "hata dalında `retryCount` sıfırlansın"}
    out = publish.translations_for([_row()], "tr", client=_Fixed(good))

    assert out["translations"] != {}
    assert out["funnel"]["refused"] == 0 and out["funnel"]["errored"] == 0
    assert out["funnel"]["errors"] == {} and out["funnel"]["examples"] == {} and out["funnel"]["reasons"] == {}


def test_a_call_that_raised_is_counted_apart_from_a_gate_refusal():
    """A dead call and a refused translation are two different repairs — one is the
    endpoint, one is the gate — and `translated=0` says the same thing about both."""
    out = publish.translations_for([_row()], "tr", client=_Raises(TimeoutError("gone")))

    assert out["funnel"]["refused"] == 0, "nothing reached the gate"
    assert out["funnel"]["errored"] == 1
    assert out["funnel"]["errors"] == {"TimeoutError": 1}
    assert "gone" in out["funnel"]["examples"]["TimeoutError"]


def test_the_no_client_payload_carries_the_same_keys():
    """`client=None` is "we could not ask". It is a different ending and it still has to
    answer every key the journal reads BY NAME — a payload one branch short is how a
    record turns a rename into a silently halved bill."""
    out = publish.translations_for([_row()], "tr", client=None)

    assert "funnel" in out, "the no-client payload is missing `funnel`"
    # AND NO HELD POPULATION (2026-09-23): the fold that read it left the pull request.
    assert "held" not in out and "claims" not in out, sorted(out)
    for key in ("asked", "translated", "refused", "errored", "errors", "examples",
                "reasons"):
        assert key in out["funnel"], f"the no-client funnel is missing `{key}`"
    # AND THE COUNTS SUM TO THE DENOMINATOR ON THIS BRANCH TOO. `attempted=1
    # translated=0 refused=0 errored=0` was a line that could not be reconciled — the
    # same defect the two funnels close, left open on the branch that skips them.
    assert out["funnel"]["errored"] == out["funnel"]["asked"]
    assert "never asked about" in out["funnel"]["reasons"]["abcdef"]


def test_a_row_with_no_text_is_not_reported_as_a_gate_refusal():
    """🔴 THE ONE ENDING THAT LOOKS LIKE A REFUSAL AND IS NOT. `_judge` answers empty
    `fields` and an empty `refused` for a row with nothing to translate, and an empty
    sentence beside `refused=1` sends an operator to look at a gate that never ran."""
    empty = {"fingerprint": "abcdef123456", "published": True,
             "finding": {"claim": "", "failure_scenario": "", "fix": ""}}
    out = publish.translations_for([empty], "tr", client=_Fixed({}))

    assert out["funnel"]["refused"] == 1, "it is still a finding the reader gets in English"
    assert out["funnel"]["reasons"]["abcdef"] == ("refused — the finding carried no text to "
                                        "translate")


def test_a_MISSING_envelope_is_counted_and_not_zipped_away():
    """🔴 `zip` WALKED THE SHORTER LIST. `translate_fields` promises one envelope per row
    and the guard around it can leave `done` short, so a finding with no envelope sat in
    `asked` and in no count — the funnel under-reporting by exactly the findings it
    exists to explain, and `refused + errored + translated` no longer summing to `asked`."""
    from diffox.translate.fields import Translated  # noqa: PLC0415

    good = Translated(attempted=True, fields={"claim": "x"})
    funnel = publish._endings(["abcdef", "999999"], [good])

    assert funnel["asked"] == 2
    assert funnel["translated"] + funnel["refused"] + funnel["errored"] == 2, funnel
    assert funnel["errored"] == 1
    assert "999999" in funnel["reasons"], funnel["reasons"]


def test_a_BATCH_THAT_DIED_is_not_a_batch_that_refused_nothing():
    """🔴 MEASURED ZEROS OVER A STAGE THAT NEVER RAN. `translate_fields` or the assembly
    after it can raise; the guard prints one line and leaves `done` empty, and a funnel
    of clean zeros over that reads as "calls were made, none failed" — byte-identical to
    a review where everything worked. That is the defect class this whole change exists
    to end, and the change reintroduced it one layer in."""
    funnel = publish._endings(["abcdef"], [], missing=("TypeError", "the batch died"))

    assert funnel["errored"] == 1 and funnel["refused"] == 0
    assert funnel["errors"] == {"TypeError": 1}
    assert "the batch died" in funnel["examples"]["TypeError"]
    assert "the batch died" in funnel["reasons"]["abcdef"]


def test_an_empty_error_message_does_not_lock_out_the_real_one():
    """One example per TYPE, and it has to be a MESSAGE. `setdefault` let an envelope
    with a blank `error` claim the slot, so every later message of that type — the only
    thing that says what a type cannot — was dropped."""
    from diffox.translate.fields import Translated  # noqa: PLC0415

    blank = Translated(attempted=True, error_type="RuntimeError", error="")
    spoken = Translated(attempted=True, error_type="RuntimeError", error="the gateway refused the seat")
    funnel = publish._endings(["a", "b"], [blank, spoken])

    assert funnel["examples"]["RuntimeError"] == "the gateway refused the seat"


def test_one_finding_s_reason_and_label_share_its_key_when_its_id_repeats():
    """ONE KEY PER ROW FOR BOTH RECORDS. The first row of a repeated id has a reason and no label; the second has both.
    Keyed separately, the second row's label went under the bare id, beside the FIRST row's reason, and its own
    reason under `id#1`: one finding's two journal lines named two findings."""
    from diffox.translate.fields import Translated  # noqa: PLC0415

    first = Translated(attempted=True, refused={"claim": ["the translator returned the source unchanged"]})
    second = Translated(attempted=True, refused={"claim": ["the translator returned the source unchanged"]},
                        stripped={"claim": "Türkçe çeviri:"})
    funnel = publish._endings(["abcdef", "abcdef"], [first, second])

    assert set(funnel["reasons"]) == {"abcdef", "abcdef#1"}, "POSITIVE CONTROL: the second row's reason is its own"
    assert funnel["stripped"] == {"abcdef#1": "claim: Türkçe çeviri:"}, "the label sits under its own reason's key"
