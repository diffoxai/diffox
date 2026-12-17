# tests/translate/test_publish.py
"""The payload a comment surface can consume, built from capture rows.

WHY IT IS IN THE WHEEL. A CI script outside the package translated hosted-shaped
comments from the day translation shipped, and the hosted worker could not call it —
it was not in the wheel, the same boundary that sent the thumb reader into `diffox.learn`.
So the hosted half had no translation at all, and the carrier for one existed the whole
time: the hosted service takes a `diagram` and hands it to `render`.

AND IT BUILDS THE MESSAGE FROM FIELDS. The CI producer translates the whole rendered
message, which the plan rejected structurally: `fix` is fenced unconditionally and the
translation prompt forbids translating fence contents, so that route publishes findings
half in each language by construction. Here the three fields travel, `contradicted_by`
never does, and `comment/assemble` puts the message back together.
"""
from __future__ import annotations

import threading

from diffox.comment import i18n
from diffox.translate import publish


def _row(fp="abcdef123456", claim="The `retryCount` is never reset", published=True):
    return {"fingerprint": fp, "published": published,
            "finding": {"claim": claim,
                        "failure_scenario": "a 403 leaves it at 3",
                        "fix": "reset `retryCount` in the error branch",
                        "contradicted_by": "def spool(): return 0o755"}}


class _Fixed:
    """🔑 IT CARRIES `dollars()` BECAUSE THE REAL CLIENT DOES. A fake that answers only
    the methods a test happens to call is how a contract goes unchecked — this repository
    lost production for an hour on 2026-08-29 to a `lambda *a, **k`."""

    def __init__(self, answer, dollars=0.004):
        self.calls: list[dict] = []
        self.usage: list[dict] = []
        self._answer = answer
        self._dollars = dollars

    def complete_structured(self, **kwargs):
        self.calls.append(kwargs)
        self.usage.append({"thoughts": 12})
        # THE FIELD TRANSLATOR ASKS ABOUT A WHOLE REVIEW IN ONE CALL and answers
        # `{"findings": [{"i": …, …}]}`; the title seat asks with its own schema. The
        # fake answers whichever was asked, counting the findings in the prompt so a
        # test handing two rows cannot pass against a client answering about one.
        if "findings" in str(kwargs.get("schema", "")):
            asked = kwargs.get("user", "").count('<finding i="')
            return {"findings": [dict(self._answer, i=i) for i in range(max(asked, 1))]}
        return dict(self._answer)

    def dollars(self):
        return self._dollars


_GOOD = {"claim": "`retryCount` hiç sıfırlanmıyor",
         "failure_scenario": "bir 403 onu 3'te bırakıyor",
         "fix": "hata dalında `retryCount` sıfırlansın"}


def test_the_payload_is_keyed_by_the_id_the_comment_reads():
    """`summary._finding_rows` looks a translation up by `fingerprint.short_id` of the
    rendered message — the first six of the capture row's fingerprint. A payload keyed by
    anything else translates nothing and says nothing about why."""
    out = publish.translations_for([_row()], "tr", client=_Fixed(_GOOD))

    assert set(out["translations"]) == {"abcdef"}
    assert out["translation_attempted"] == ["abcdef"]
    assert out["lang"] == "tr"


def test_the_message_is_ASSEMBLED_and_the_quote_is_the_source_one():
    """The quote is a verbatim span of the reader's own file. It never goes to a
    translator and it must still be in the comment."""
    out = publish.translations_for([_row()], "tr", client=_Fixed(_GOOD))
    body = out["translations"]["abcdef"]

    assert "`retryCount` hiç sıfırlanmıyor" in body
    assert "def spool(): return 0o755" in body, "the evidence went missing"
    # THE LABEL IS IN THE READER'S LANGUAGE, and asserted through the table rather than
    # as a literal: restating the sentence here would make this test pass for a comment
    # rendered in the wrong language, which is the defect `default_lang` shipped once.
    assert i18n.t("x.quote_label", "tr") in body


def test_a_REFUSED_translation_is_attempted_and_absent():
    """The gate refused it, so the reader gets the English and the note — which is only
    possible because `attempted` carries the id even though `translations` does not."""
    out = publish.translations_for(
        [_row()], "tr", client=_Fixed({**_GOOD, "fix": "yenidenDenemeSayisi sıfırlansın"}))

    assert out["translations"] == {}
    assert out["translation_attempted"] == ["abcdef"]


def test_an_ENGLISH_installation_asks_for_nothing_and_says_nothing():
    """No call, no payload. `None` is the third state `summary` reads as "nobody put the
    question", and an English installation must render as it always did."""
    client = _Fixed(_GOOD)

    assert publish.translations_for([_row()], "en", client=client) is None
    assert publish.translations_for([_row()], None, client=client) is None
    assert client.calls == [], "money was spent to translate English into English"


def test_a_client_that_RAISES_still_reports_what_was_attempted():
    """🔴 THE STATE THE WHOLE `attempted` FIELD EXISTS FOR. A translator that fails
    completely must not hand back an empty payload that reads like an English
    installation — and it must never raise into `post`, where an exception costs the
    review twice (`translate/fields` says why)."""
    class _Boom:
        usage: list[dict] = []

        def complete_structured(self, **_):
            raise RuntimeError("429")

        def dollars(self):
            return 0.0

    out = publish.translations_for([_row()], "tr", client=_Boom())

    assert out["translations"] == {}
    assert out["translation_attempted"] == ["abcdef"]
    # AND IT DID NOT BILL FOR A CALL THAT NEVER LANDED. `len(wanted)` would say `1` here
    # for a client that raised before reaching the vendor.
    assert out["calls"] == 0


def test_NO_CLIENT_is_still_an_attempt_and_not_a_silence():
    """🔴 THE SILENCE CAME BACK ONE LAYER UP. `handler._translations` builds the client,
    and when that failed — a missing key, a config naming no Gemini model — it returned
    `None`, which `summary` reads as "nobody put the question". A Turkish installation
    then got English findings with no note, which is exactly the defect already fixed on
    the surface, reintroduced above it.

    The payload shape is built HERE and not by the caller: deriving the ids in two places
    is the duplication this repository calls the defect. `client=None` says "we could not
    ask", which is a different fact from "we did not need to".
    """
    out = publish.translations_for([_row()], "tr", client=None)

    assert out == {"lang": "tr", "translations": {},
                   "translation_attempted": ["abcdef"],
                   # `0.0` and `0` are MEASUREMENTS: no client was built, so no call was
                   # made, so nothing was spent. Asserted inside the whole-dict pin so a
                   # future key cannot be added to this payload without a test seeing it.
                   "dollars": 0.0, "calls": 0,
                   # AND THE FUNNEL, ON THIS BRANCH TOO. `_journal_translation` reads
                   # every key by name; a branch one key short is what breaks in front of
                   # `post`. Zero and empty are measurements of a batch nobody ran, and
                   # `attempted=False` at the call site is what keeps them out of the bill.
                   # 🔴 AND EVERY FINDING IS AN ENDING, or the line reads
                   # `attempted=1 translated=0 refused=0 errored=0` and its counts do not
                   # sum to its own denominator. `NoClient` is what happened to each of
                   # them; `calls=0 dollars=0.0` is what still says the batch never ran.
                   "funnel": {
                       "asked": 1, "translated": 0, "refused": 0, "errored": 1,
                       "errors": {"NoClient": 1},
                       "examples": {"NoClient": "no translation client could be built, "
                                                "so this finding was never asked about"},
                       "reasons": {"abcdef": "errored — no translation client could be "
                                             "built, so this finding was never asked "
                                             "about"},
                       # NOTHING WAS ANSWERED, so no label was taken off an answer.
                       "stripped": {},
                       # AND NOTHING WAS RESTORED, which is `None` and not zeros: no first answer arrived to repair,
                       # so "0 fields repaired" would be the measured zero of a stage that never ran.
                       "repair": None}}


def test_no_client_and_nothing_published_is_still_nothing_to_say():
    """The floor: with no published finding there is no question to put, whatever the
    client is — otherwise every clean review would carry an empty attempt."""
    assert publish.translations_for([_row(published=False)], "tr", client=None) is None


def test_ONLY_bounds_what_is_paid_for():
    """🔴 THE ACTIONS PATH'S CAPTURE ACCUMULATES, and paying per finding makes that a
    bill rather than a curiosity.

    The retired CI workflow restored the previous `capture.jsonl` and let the run append,
    so a pull request pushed to three times carried every finding it had ever produced, and
    an outcome collector depended on it (both retired on 2026-09-13). Translating the whole
    file would have paid three times over and produced translations for findings that were
    not in the comment being written — the bound stays for any accumulating capture.

    So the caller names the ids THIS comment renders, and `only` is what bounds the spend.
    A row outside it is not attempted either: the reader is told nothing about a finding
    they are not being shown.
    """
    client = _Fixed(_GOOD)
    out = publish.translations_for(
        [_row(), _row(fp="999999aaaaaa")], "tr", client=client, only={"abcdef"})

    assert len(client.calls) == 1, "a finding outside this comment was paid for"
    assert out["translation_attempted"] == ["abcdef"]


def test_only_NONE_still_means_everything_published():
    """The hosted path hands a capture written by THIS review and nothing else, so it
    passes no filter — and must not silently get an empty one."""
    client = _Fixed(_GOOD)
    out = publish.translations_for([_row(), _row(fp="999999aaaaaa")], "tr", client=client)

    assert sorted(out["translation_attempted"]) == ["999999", "abcdef"]


def test_the_LABELS_WE_OWN_speak_the_readers_language():
    """🔴 SEEN IN A LIVE COMMENT, NOT IN A TEST. The hosted path's first translated
    review came back with Turkish findings and an ENGLISH label above the evidence:
    `Quoted from the file, verbatim:`.

    On the route this replaced, the label travelled inside the message and was translated
    with it. Now the label is OURS — which is the whole point of assembling, and the plan
    says so ("fence'leri, etiketleri ve mesaj birleştirmesini BİZ kurarız") — and being
    ours means being our job to localise. A label the reader cannot read is not a smaller
    defect than a claim they cannot read; it is the line that tells them what the block
    below it IS.

    THE QUOTE ITSELF STAYS UNTOUCHED. It is a verbatim span of their own file, and the
    label is the only part of that block that may change language.
    """
    out = publish.translations_for([_row()], "tr", client=_Fixed(_GOOD))
    body = out["translations"]["abcdef"]

    assert "Quoted from the file, verbatim:" not in body, body
    assert "def spool(): return 0o755" in body, "the evidence must not move"
    assert "Suggested fix:" not in body, body


def test_the_hosted_payload_carries_WHAT_IT_COST(monkeypatch):
    """🔴 THE PUBLISHED FIGURE WAS ALWAYS MISSING THIS STAGE'S SHARE.

    `summary._money` reads `dollars` off this payload under a comment that says *"`None`
    where it is unknown, never `0`"* — and then adds `extra or 0.0`, so an absent key
    becomes a zero. The Actions producer supplied the key; this one never did, so every
    hosted review published a cost with the translation stage silently omitted.

    Measured: `_money({'dollars': 0.48}, None)` renders `$0.480`, and with the
    translation share `$0.516`.
    """
    out = publish.translations_for([_row()], "tr", client=_Fixed(_GOOD))
    assert out["dollars"] == 0.004
    assert out["calls"] == 1


def test_a_run_with_no_client_cost_NOTHING_and_says_so():
    """`0.0` here is a MEASUREMENT and not a guess: no client was built, so no call was
    made, so nothing was spent. That is different from a client that could not price its
    own calls — which answers `None` and must stay `None`."""
    out = publish.translations_for([_row()], "tr", client=None)
    assert out["dollars"] == 0.0
    assert out["calls"] == 0


def test_an_unpriceable_run_keeps_its_None():
    out = publish.translations_for([_row()], "tr", client=_Fixed({"claim": "x"},
                                                                 dollars=None))
    assert out["dollars"] is None


def test_a_client_that_cannot_PRICE_itself_does_not_cost_the_review():
    """🔴 THE DOOR THE PRICING ITSELF OPENED. This function's own comment says it NEVER
    RAISES, and the handler does not wrap it: an exception here reaches `post`, returns
    the delivery to `pending`, and the second attempt does not hit the already-reviewed
    guard — clone, prepare and review again, **paid for twice**, and the third attempt
    posts nothing. This was named as the most serious risk on the translation path, and
    adding the cost fields is what put a new door in it.

    `dollars()` CAN RAISE, and not hypothetically: `gemini._row_cost` reads
    `row["input"]` by name, so a usage row that never got one is a `KeyError` inside the
    pricing loop.

    The answer is `None` — the honest one, and the same one `dollars()` returns for an
    unpriceable cache entry — printed with its cause rather than swallowed.
    """
    class _Unpriceable(_Fixed):
        def dollars(self):
            raise KeyError("input")

    out = publish.translations_for([_row()], "tr", client=_Unpriceable(_GOOD))

    assert out["translations"], "the translation itself must survive a pricing failure"
    assert out["dollars"] is None
    assert out["calls"] is None, "an unpriceable run knows nothing about its calls either"


def test_a_client_missing_USAGE_does_not_cost_the_review_either():
    """The same door, one attribute over. `usage` is read by name on purpose — a default
    would turn a rename into a silently-halved bill — and being loud may not mean being
    expensive."""
    class _NoUsage:
        """No `usage` at all — the shape a rename actually leaves behind."""

        def complete_structured(self, **_):
            return dict(_GOOD)

        def dollars(self):
            return 0.004

    out = publish.translations_for([_row()], "tr", client=_NoUsage())

    assert out["dollars"] is None and out["calls"] is None


def test_a_price_we_CANNOT_KNOW_is_None_on_the_side_the_customer_reads():
    """🔴 THE ONE COST FIGURE THAT LANDS ON THE PULL REQUEST, SILENTLY SHORT.

    `translate_fields` no longer waits for the calls it starts. A call still running at
    the deadline comes back `Deadline`, and its usage row is appended to this same client
    seconds-to-minutes AFTER `translations_for` has read `dollars()`. Summing the rows
    that happened to arrive prints a figure short by exactly the abandoned — typically the
    largest — call, and `summary.render` puts that number in front of the customer.

    The sibling stage guards the identical hazard (`fix/publish.py`) and this side had
    nothing, because `Translated` carried no machine-readable ending to test.
    """
    release = threading.Event()

    class _OneHangs(_Fixed):
        def __init__(self, answer):
            super().__init__(answer)
            self._lock = threading.Lock()

        def complete_structured(self, **kw):
            with self._lock:
                mine = len(self.calls)
            if mine == 0:
                release.wait(timeout=30)
            return super().complete_structured(**kw)

    try:
        out = publish.translations_for(
            [_row("aaaaaa111111"), _row("bbbbbb222222"), _row("cccccc333333")],
            "tr", client=_OneHangs(_GOOD), deadline_s=0.4)
    finally:
        release.set()

    assert out is not None
    assert out["dollars"] is None, (
        f"an abandoned call was priced anyway: {out['dollars']}")
    assert out["calls"] is None, "a call count was published over an unfinished batch"


def test_and_a_price_we_CAN_know_is_still_a_number():
    """THE CONTROL. `None` on every run would take the translation cost out of the
    comment entirely — the field exists because the estimate was being quoted."""
    out = publish.translations_for([_row()], "tr", client=_Fixed(_GOOD))

    assert out is not None and out["dollars"] == 0.004, out


def test_a_held_row_is_never_sent_to_the_translator_and_no_payload_carries_one():
    """🔴 THE FOLD LEFT THE PULL REQUEST (2026-09-23), SO A HELD ROW'S CLAIM HAS NO READER,
    and translating it was paying for text nobody is shown. POSITIVE CONTROL: the
    published row beside it IS asked about."""
    client = _Fixed(_GOOD)
    held = dict(_row(fp="ffffff000000", claim="a held `spoolDir`", published=False),
                finding_id="held-1")
    out = publish.translations_for([_row(), held], "tr", client=client)
    asked = " ".join(str(call.get("user", "")) for call in client.calls)
    assert out["translation_attempted"], "the published row was not asked about"
    # THE CONTROL READS THE FIELD THE ABSENCE SEARCHES: `asked` is the prompt text, and
    # `translation_attempted` above is derived from ids, not from what was sent.
    assert "retryCount" in asked, "the published row's claim never reached the prompt"
    assert "spoolDir" not in asked, "a held row's claim was sent to the translator"
    assert "held" not in out and "claims" not in out, sorted(out)
    assert publish.translations_for([held], "tr", client=_Fixed(_GOOD)) is None
