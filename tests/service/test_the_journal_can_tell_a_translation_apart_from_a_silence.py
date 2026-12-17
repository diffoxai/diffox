# tests/service/test_the_journal_can_tell_a_translation_apart_from_a_silence.py
"""🔴 THE STAGE THAT PRINTED ONLY WHEN IT BROKE.

`_translations` had two journal lines, both on failure — a client it could not build and
a call that raised. On every other path it said nothing, so a Turkish installation whose
findings all came back in English left a record byte-identical to one where the reader
got perfect Turkish: `translations` is not in the journal, and the comment surface is the
only place the difference showed.

That is the defect class `CLAUDE.md` calls the most expensive one here — a record that
cannot separate "nothing was wrong" from "the stage never ran" — and the sibling stage in
the same file already answers it: `_suggester` prints `eligible= attempted= offered=
refused= errored= seconds= dollars=`. This is the same line for the other stage.

WHY NOT THE MANIFEST'S `funnel` BLOCK. That one describes the REVIEW — lenses, corridor,
coverage — and is written by the engine in a subprocess that finished before this stage
starts, so this stage's endings cannot reach it. They ride the translation payload's own
`funnel` key instead, and the operator reads them from `journalctl -u vipuna-worker`.
`_suggester` is journal-only for the same reason.
"""
from __future__ import annotations

from diffox.service import handler
from diffox.service.bill import Bill


def _payload(**over):
    out = {"lang": "tr", "translations": {"abcdef": "iddia"},
           "translation_attempted": ["abcdef", "999999"],
           "dollars": 0.004, "calls": 2,
           # THE LINE'S FOUR COUNTS LIVE IN THE FUNNEL. `len(translations)` and
           # `len(translation_attempted)` count different things — the first is keyed on
           # the SHORT fingerprint and collapses a six-character collision — so a line
           # built from those two could print numbers that do not sum to its own asked.
           # `translations` is still read, and its length still compared against the
           # funnel's `translated`: that comparison is the collision detector.
           # AND IT SUMS: 1 + 1 + 0 = 2. A default fixture whose counts did not add up
           # to its own `asked` made every test in this file assert against the very
           # unreconcilable line the change ends — a fixture agreeing with nothing.
           # It also matches the payload beside it: two ids attempted, one message
           # delivered.
           "funnel": {"asked": 2, "translated": 1, "refused": 1, "errored": 0,
                      "errors": {}, "examples": {}, "reasons": {}, "stripped": {},
                      # `None`: no first answer was restored in this fixture. `translations_for` writes the key on
                      # every branch (`_endings`) and the journal reads it by name.
                      "repair": None},
           # THE FUNNEL, WHICH THE LINE DID NOT CARRY. `attempted=2 translated=1` was the
           # whole record of a finding that reached the reader in English, and it says the
           # same thing about five different endings: the gate refused a literal, the model
           # returned no text, the call raised, or the batch's deadline was spent before or
           # during it. Zero and empty are MEASUREMENTS here — calls were made and none of
           # them failed — which `attempted=` tells apart from a stage nobody ran.
           }
    out.update(over)
    return out


def _funnel(**over):
    out = {"asked": 2, "translated": 1, "refused": 1, "errored": 0,
           "errors": {}, "examples": {}, "reasons": {}, "stripped": {}, "repair": None}
    out.update(over)
    return out


def _journal(monkeypatch, capsys, payload, lang="tr", bill=None):
    monkeypatch.setattr(handler, "translations_for", lambda *a, **k: payload)
    # A PUBLISHED ROW, because a real capture row always says whether it was, and one that
    # says nothing is in no population (`reader_language._was_published`). A review with
    # nothing published no longer reaches the model at all, so a flagless `{"x": 1}`
    # would never ask the stubbed `translations_for` this file is about.
    monkeypatch.setattr(handler, "_capture_rows",
                        lambda p: ([{"x": 1, "published": True}], None))
    monkeypatch.setattr(handler, "_mechanical_client",
                        lambda *, anthropic_api_key=None, anthropic_backup_key=None, model: (object(), model))
    handler._translations("capture.jsonl", lang, bill=bill if bill is not None else Bill(),
                          model="m")
    return capsys.readouterr().err


def test_the_BILL_gets_what_the_journal_line_gets(monkeypatch, capsys):
    """🔴 THIS STAGE'S COST WAS PRINTED AND NEVER RECORDED. `dollars=` has been on the line
    below since the payload carried it, and `reviews.dollars` held the engine alone — so a
    Turkish installation's translations were bought on the house, every review. The bill
    reads the same two keys in the same guard, which is what stops the two drifting."""
    bill = Bill()
    err = _journal(monkeypatch, capsys, _payload(), bill=bill)
    assert "calls=2 dollars=0.004" in err, err
    assert bill.as_usage()["stages"]["translation"] == {"dollars": 0.004, "calls": 2}


def test_an_UNPRICEABLE_translation_is_ON_the_bill_as_None_and_not_as_free(
        monkeypatch, capsys):
    """It ran and nobody could price it, which is not "it cost nothing". `total()` skips
    it and `unpriced` names it, so the price is computed from a total that says what it is
    missing."""
    bill = Bill()
    _journal(monkeypatch, capsys, _payload(dollars=None), bill=bill)
    assert bill.as_usage()["stages"]["translation"] == {"dollars": None, "calls": 2}
    assert bill.unpriced == ("translation",)
    assert bill.total() is None


def test_an_ENGLISH_installation_puts_NOTHING_on_the_bill(monkeypatch, capsys):
    """Nobody asked, so no stage ran — and an absent key is how the row says that."""
    monkeypatch.setattr(handler, "_capture_rows", lambda p: ([{"x": 1}], None))
    bill = Bill()
    handler._translations("capture.jsonl", "en", bill=bill, model="m")
    assert bill.as_usage() == {"stages": {}}


def test_a_TRANSLATED_review_says_how_many_of_how_many(monkeypatch, capsys):
    """One asked-for finding came back and one did not. Both numbers, or the line cannot
    be read: `translated=1` alone is compatible with a review that had one finding."""
    err = _journal(monkeypatch, capsys, _payload())

    assert "translated=1" in err, err
    assert "attempted=2" in err, err


def test_a_review_where_EVERY_translation_was_REFUSED_is_not_a_silence(monkeypatch,
                                                                       capsys):
    """🔴 THE STATE THIS EXISTS FOR. The gate refused all of them — `translate/fields`
    rejects a translation that mangled an identifier — so the reader got English findings
    under a Turkish note, and the old journal was empty for it."""
    err = _journal(monkeypatch, capsys,
                   _payload(translations={},
                            funnel=_funnel(translated=0, refused=2)))

    assert "translated=0" in err, err
    assert "attempted=2" in err, err
    # AND THE REFUSALS, which is what "EVERY translation was refused" actually names.
    assert "refused=2 errored=0" in err, err


def test_an_ENGLISH_installation_prints_NOTHING(monkeypatch, capsys):
    """No question was put, so there is nothing to report. A line here would put a stage
    in the journal of every English review that never ran."""
    monkeypatch.setattr(handler, "_capture_rows", lambda p: ([{"x": 1}], None))
    handler._translations("capture.jsonl", "en", bill=Bill(), model="m")

    assert capsys.readouterr().err == ""


def test_an_UNPRICEABLE_run_prints_None_and_not_a_zero(monkeypatch, capsys):
    """`dollars=0.0` for a stage that was paid for is the absent-key-as-value defect, in
    the one field an operator would use to price the feature."""
    err = _journal(monkeypatch, capsys, _payload(dollars=None))

    assert "dollars=None" in err, err
    assert "dollars=0" not in err, err


def test_a_payload_this_line_CANNOT_READ_does_not_cost_the_review(monkeypatch, capsys):
    """🔴 WHAT A JOURNAL LINE MAY NOT BUY. `_translations` sits directly in front of
    `post`: an exception here returns the delivery to `pending`, and the second attempt
    does not hit the already-reviewed guard — so the repository is cloned, prepared and
    REVIEWED AGAIN, paid for a second time, and the third attempt posts nothing.

    The keys are still read by NAME (a default would turn a rename into a silently-halved
    bill, which is the defect this whole line exists to surface). The guard is on the
    consequence, not on the read, and the failure is LOUD: it prints a cause.

    Found for free — a stubbed `translations_for` in `test_handler.py` returned the
    payload shape from before `dollars`/`calls`, which is exactly the drift a log line
    can survive and a review cannot.
    """
    stale = {"lang": "tr", "translations": {}, "translation_attempted": ["abcdef"]}
    err = _journal(monkeypatch, capsys, stale)

    assert "unreadable" in err, err
    assert "KeyError" in err, "the cause went missing"


def test_a_translation_with_NO_CLIENT_leaves_the_stage_OFF_the_bill(monkeypatch, capsys):
    """🔴 A MEASURED ZERO FOR A STAGE THAT MADE NO CALL.

    `translations_for(client=None)` answers `{"dollars": 0.0, "calls": 0}` and it is
    honest about the BATCH — no client, no call, nothing spent. It is not honest as a
    record of a STAGE: the three states a bill can say are absent (did not run),
    `dollars: null` (ran, unpriceable) and a figure, and this path is the first one. The
    zero also made `Bill.total()` non-`None`, so a review whose `usage.json` was
    unreadable AND whose translation client failed priced as a measured $0.00 under
    `2026-09b/normal` instead of NULL under `/unmeasured`.

    THE REAL `translations_for` RUNS HERE, not a stubbed payload: the whole point is what
    that function returns for a `None` client, and a fixture would only prove this test's
    idea of it.
    """
    rows = [{"published": True, "fingerprint": "abcdef1234567890",
             "finding": {"claim": "the guard is missing", "id": "f1"}}]
    monkeypatch.setattr(handler, "_capture_rows", lambda p: (rows, None))

    def _no_client(*, anthropic_api_key=None, model):
        raise RuntimeError("no key")

    monkeypatch.setattr(handler, "_mechanical_client", _no_client)
    bill = Bill()

    out = handler._translations("capture.jsonl", "tr", bill=bill, model="m")

    assert out is not None and out["calls"] == 0 and out["dollars"] == 0.0, (
        "the payload still carries the ids, so the comment can say `x.untranslated`")
    assert "translation" not in bill.as_usage()["stages"], (
        "no call was attempted; an absent key is how a stage says it did not run")
    assert bill.total() is None, (
        "an empty bill totals None, and a zero here would price an unmeasured review as "
        "a measured free one")
    err = capsys.readouterr().err
    assert "calls=0 dollars=0.0" in err, (
        f"the journal still reports the funnel — the stage was asked for: {err}")


def test_the_line_says_how_many_were_REFUSED_and_how_many_DIED(monkeypatch, capsys):
    """🔴 `translated=1` SAID THE SAME THING ABOUT TWO DIFFERENT REPAIRS. A gate refusing
    a literal is a rule to look at; a call that died is an endpoint or a deadline. Both
    arrived as one missing translation, so the record could not send anyone anywhere.
    Measured on the box over Sep 06 09:33 – Sep 08 06:41: 22.3% of published findings
    reached the reader in English, in 34.6% of reviews, and not one says why."""
    err = _journal(monkeypatch, capsys,
                   _payload(funnel=_funnel(asked=4, translated=1, refused=1, errored=2,
                                           errors={"Deadline": 2})))

    line = next(ln for ln in err.splitlines() if "translation lang=" in ln)
    assert "refused=1" in line, line
    assert "errored=2" in line, line
    assert "'Deadline': 2" in line, line
    # THE POSITIVE CONTROL: what was already on the line has to still be on it, or this
    # passes against a record that replaced itself instead of widening. And the four
    # numbers SUM — 1 + 1 + 2 = 4 — which is the invariant the whole line is for.
    assert "attempted=4" in line and "translated=1" in line, line


def test_a_REFUSED_finding_is_named_with_the_gates_own_sentence(monkeypatch, capsys):
    """`refused=1` is a number nobody can act on. The sentence names the field and the
    literal, which is the difference between loosening a gate and finding out the seat
    renamed a symbol. `_suggester` learned this the night four patches failed and the
    text of those failures was dropped one frame from the journal."""
    # 🔴 THE PAYLOAD IS THE PRODUCER'S OWN. The first version hand-wrote the sentence
    # WITH its kind already in it and then asserted that kind appeared — the test's own
    # input echoed back, green even if `_endings` stopped naming the kind entirely.
    from diffox.translate import publish as translate_publish  # noqa: PLC0415
    from tests.translate.test_publish import _GOOD, _Fixed, _row  # noqa: PLC0415

    payload = translate_publish.translations_for(
        [_row()], "tr",
        client=_Fixed({**_GOOD, "fix": "hata dalında `yenidenDeneme` sıfırlansın"}))
    err = _journal(monkeypatch, capsys, payload)

    assert "abcdef" in err, err
    # RETARGETED when the journal began naming EVERY lost literal (`fields.Translated.lost`) instead of the gate's
    # first sentence: the literal is what the line names now, and the gate's sentence is no longer repeated.
    assert "lost `retryCount`" in err, err
    # AND THE KIND, BECAUSE THE LINE USED TO CALL EVERY ENDING A REFUSAL. A finding whose
    # call hit the deadline was reported as a gate saying no — the two repairs this
    # funnel exists to keep apart, put back together by the line printing it. Scoped to
    # the finding's OWN line, so a kind printed under the wrong population cannot pass.
    said = next(ln for ln in err.splitlines() if "translation abcdef" in ln)
    assert "refused —" in said, said
    assert "fix:" in said, "the refused FIELD is not named"


def test_an_ECHOED_finding_is_on_the_line_as_refused_and_says_unchanged(monkeypatch, capsys):
    """🔴 ONE REVIEW JOURNALLED `attempted=3 translated=3 refused=0` over two English bodies: the seat handed the
    source back and nothing counted it. The payload is the producer's own, from a seat that echoes every field."""
    from diffox.translate import publish as translate_publish  # noqa: PLC0415
    from tests.translate.test_publish import _row  # noqa: PLC0415

    class _Echo:
        usage: list = []

        def complete_structured(self, *, user, **_):
            asked = user.count('<finding i="')
            row = _row()["finding"]
            return {"findings": [dict(row, i=i) for i in range(asked)]}

        def dollars(self):
            return 0.0

    payload = translate_publish.translations_for([_row()], "tr", client=_Echo())
    err = _journal(monkeypatch, capsys, payload)

    line = next(ln for ln in err.splitlines() if "translation lang=" in ln)
    assert "translated=0 refused=1 errored=0" in line, line
    said = next(ln for ln in err.splitlines() if "translation abcdef" in ln)
    assert "refused —" in said and "the source unchanged" in said, said


def test_a_STRIPPED_label_is_said_on_its_own_line(monkeypatch, capsys):
    """One review published "Türkçe çeviri: " as the first words of two findings. The label now comes off before the
    gate judges the answer, and the journal says which finding it came off and what it was."""
    err = _journal(monkeypatch, capsys,
                   _payload(funnel=_funnel(stripped={"bbf965": "claim: Türkçe çeviri:"})))

    assert "translation bbf965: label stripped — claim: Türkçe çeviri:" in err, err
    assert "unreadable" not in err, err


def test_TWO_findings_sharing_a_short_id_each_keep_their_sentence(monkeypatch, capsys):
    """🔴 COUNTED TWICE, READABLE ONCE. `reasons` was keyed on the SHORT fingerprint, so
    two findings whose hashes share six characters wrote to the same entry: `refused=2`
    with one sentence beside it, which is the counted-but-thrown-away silence one
    collision narrower."""
    from diffox.translate import publish as translate_publish  # noqa: PLC0415
    from tests.translate.test_publish import _Fixed, _row  # noqa: PLC0415

    payload = translate_publish.translations_for(
        [_row(fp="abcdef111111"), _row(fp="abcdef222222")], "tr",
        client=_Fixed({"claim": "`yenidenDeneme` hiç sıfırlanmıyor",
                       "failure_scenario": "bir 403 onu 3'te bırakıyor",
                       "fix": "hata dalında `yenidenDeneme` sıfırlansın"}))
    assert payload["funnel"]["refused"] == 2, payload["funnel"]

    err = _journal(monkeypatch, capsys, payload)

    said = [ln for ln in err.splitlines() if "translation abcdef" in ln]
    assert len(said) == 2, f"one of the two refusals lost its sentence: {err}"


def test_a_CLEAN_review_prints_ONE_line_and_no_reasons(monkeypatch, capsys):
    """The floor, and the thing a per-finding line costs: a review that refused nothing
    must not print a line per finding, or the ones that did are buried and the record
    stops being read."""
    # A CLEAN FUNNEL AND A PAYLOAD THAT MATCHES IT: both ids translated, both messages
    # delivered. The default fixture carries a refusal, which is what most of this file
    # is about — a clean review has to be built on purpose.
    err = _journal(monkeypatch, capsys,
                   _payload(translations={"abcdef": "iddia", "999999": "iddia"},
                            funnel=_funnel(translated=2, refused=0)))

    assert "refused=0 errored=0" in err, err
    assert len([ln for ln in err.splitlines() if ln.strip()]) == 1, err


def test_a_COLLIDING_SHORT_ID_cannot_break_the_lines_arithmetic(monkeypatch, capsys):
    """🔴 TWO FINDINGS, SIX CHARACTERS OF HASH, ONE DICT ENTRY. `translations` is keyed on
    the SHORT fingerprint and `translation_attempted` is a list, so two capture rows whose
    fingerprints share a prefix collapsed on one side and not the other: `attempted=2
    translated=1 refused=0 errored=0`, the unreconcilable line this whole change is about,
    arriving through the two `len()` calls that used to build it. Every number now comes
    from the funnel, which counts findings.

    THE PAYLOAD IS THE PRODUCER'S OWN, so the collision is one the code can actually make.
    """
    from diffox.translate import publish as translate_publish  # noqa: PLC0415
    from tests.translate.test_publish import _GOOD, _Fixed, _row  # noqa: PLC0415

    payload = translate_publish.translations_for(
        [_row(fp="abcdef111111"), _row(fp="abcdef222222")], "tr", client=_Fixed(_GOOD))
    assert len(payload["translations"]) == 1, (
        "the fixture no longer collides, so this test is about nothing")

    err = _journal(monkeypatch, capsys, payload)

    line = next(ln for ln in err.splitlines() if "translation lang=" in ln)
    assert "attempted=2 translated=2 refused=0 errored=0" in line, line


def test_a_payload_that_LOST_translations_is_still_unreadable_and_loud(monkeypatch,
                                                                       capsys):
    """🔴 THE LAST STRICT READ ON THAT KEY WAS BUILDING THE LINE. Once the counts came
    from the funnel, nothing in this function touched `translations` any more, so a
    payload that renamed or lost it journalled CLEAN and failed later on the comment
    surface — where `_finding_rows` reads it with `.get` and a missing key is simply no
    translations at all. The loud line in front of the post is what had been removed."""
    payload = _payload()
    del payload["translations"]

    err = _journal(monkeypatch, capsys, payload)

    assert "unreadable" in err, err
    assert "KeyError" in err, "the cause went missing"


def test_a_SHORT_ID_COLLISION_is_said_out_loud(monkeypatch, capsys):
    """The one way the funnel's count and the payload's messages can disagree, and it is
    not a bookkeeping curiosity: `translations` is keyed on the SHORT fingerprint, so two
    findings sharing six characters of hash are two translations and ONE rendered
    message — the second finding is about to be shown the first one's text. Silent before
    this line, because both halves look internally consistent."""
    # 🔴 THE COLLISION IS BUILT BY THE PRODUCER, not asserted about a hand-made pair of
    # numbers. The first version named a short-id collision and handed over a fixture
    # whose ids did not collide — the diagnosis was the test's own text.
    from diffox.translate import publish as translate_publish  # noqa: PLC0415
    from tests.translate.test_publish import _GOOD, _Fixed, _row  # noqa: PLC0415

    payload = translate_publish.translations_for(
        [_row(fp="abcdef111111"), _row(fp="abcdef222222")], "tr", client=_Fixed(_GOOD))
    assert payload["funnel"]["translated"] == 2 and len(payload["translations"]) == 1, (
        "the fixture no longer collides, so this test is about nothing")

    err = _journal(monkeypatch, capsys, payload)

    assert "share a short id" in err, err
    assert "2 finding(s) translated but the payload carries 1 message(s)" in err, err


def test_MORE_messages_than_translations_is_not_called_a_collision(monkeypatch, capsys):
    """🔴 ONE `!=` FOR TWO FACTS. The guard fired in both directions and printed the
    collision diagnosis for both, so a payload carrying MORE messages than findings
    translated was reported as a shared short id — the mislabelling this funnel had just
    finished removing from the word `refused`."""
    err = _journal(monkeypatch, capsys,
                   _payload(translations={"a": "x", "b": "y", "c": "z"},
                            funnel=_funnel(translated=2, refused=0)))

    assert "share a short id" not in err, err
    assert "the assembled messages and the funnel disagree" in err, err


def test_the_call_is_made_inside_the_translation_stage_context(monkeypatch):
    """🔴 THE SAME LOAD-BEARING CLAIM AS `_titles`'s, FOR THIS HELPER. `_titles`'s own
    stage-context test cannot see a regression here: `_translations` reaches the model
    through `translate_fields` → `fanout.fan_out`, a different worker thread than
    `titles_for`'s, and `fanout.fan_out`'s context-propagation fix (round 1) is what
    carries `with _stage("translation"):` (`handler.py`) across that thread boundary.
    Without a test at THIS call site, removing the wrap here — or a future change to
    `fanout.fan_out` that narrows the propagation — reads green everywhere else.

    THE REAL `translate_fields` RUNS, not a stubbed `translations_for`: the defect this
    guards against is in the seam between `_translations` and the client call
    `translate_fields` makes on a fan-out thread, and a fixture that skips that seam
    would prove nothing about it — the same argument `test_the_journal_names_the_
    collision`'s neighbours make for using the real payload builder.
    """
    from diffox.llm import call_stage

    seen = {}

    class _StageCapturingClient:
        # `usage` PRESENT, EVEN EMPTY: `translations_for` reads `len(client.usage)` by
        # name for its own journal line, and a fake missing it prints a caught-but-loud
        # "cost unreadable" line that has nothing to do with what this test asserts.
        def __init__(self):
            self.usage: list = []

        def complete_structured(self, **kwargs):
            seen["stage"] = call_stage.current_stage()
            asked = kwargs.get("user", "").count('<finding i="')
            return {"findings": [{"i": i, "claim": "iddia", "failure_scenario": "s",
                                  "fix": "f"} for i in range(max(asked, 1))]}

        def dollars(self):
            return 0.001

    monkeypatch.setattr(
        handler, "_capture_rows",
        lambda p: ([{"published": True, "fingerprint": "abcdef123456",
                    "finding": {"claim": "c", "failure_scenario": "s", "fix": "f"}}],
                  None))
    monkeypatch.setattr(
        handler, "_mechanical_client",
        lambda *, anthropic_api_key=None, anthropic_backup_key=None, model:
            (_StageCapturingClient(), model))

    handler._translations("capture.jsonl", "tr", bill=Bill(), model="m")

    assert seen["stage"] == "translation"


def test_the_translation_clients_OWN_LEDGER_reaches_the_reviews_CallLog(monkeypatch):
    """🔴 YAZMA YOLUNUN ÜÇÜNCÜ ÜÇTE BİRİ KAPSAMSIZDI — `test_the_titles_are_wired.py`'nin
    ikizi, bu aşama için. `_take_stage_calls(calls, client, stage="translation", bill=Bill())` satırı
    `pass` ile değiştirildiğinde tüm süit birebir aynı kalıyordu: bu dosyanın kendi
    testleri journal satırını ve bilanço fiyatını doğruluyor, ama istemcinin `.usage`
    satırlarının `CallLog`'a GİRDİĞİNİ hiçbiri test etmiyordu.

    HARNESS `test_the_call_is_made_inside_the_translation_stage_context`'TEN — o testin
    `_StageCapturingClient`'ı `usage: list = []` taşıyordu (kendi iddiası için yeterliydi);
    burada DOLU, çünkü pozitif kontrol sahte istemcinin kendisi.
    """
    from diffox.service.bill import CallLog

    row = {"stage": "translation", "model": "m", "attempt": 0, "outcome": "ok",
           "input": 50, "output": 15, "cost": 0.003, "cost_source": "invoice"}

    class _LedgerClient:
        def __init__(self):
            self.usage = [dict(row)]

        def complete_structured(self, **kwargs):
            asked = kwargs.get("user", "").count('<finding i="')
            return {"findings": [{"i": i, "claim": "iddia", "failure_scenario": "s",
                                  "fix": "f"} for i in range(max(asked, 1))]}

        def dollars(self):
            return 0.003

    client = _LedgerClient()
    monkeypatch.setattr(
        handler, "_capture_rows",
        lambda p: ([{"published": True, "fingerprint": "abcdef123456",
                    "finding": {"claim": "c", "failure_scenario": "s", "fix": "f"}}],
                  None))
    monkeypatch.setattr(handler, "_mechanical_client",
                        lambda *, anthropic_api_key=None, anthropic_backup_key=None, model: (client, model))
    log = CallLog()

    handler._translations("capture.jsonl", "tr", bill=Bill(), calls=log, model="m")

    assert client.usage, "positive control: the fake really did keep a ledger"
    assert log.rows() == [row]


def test_a_translation_client_WITHOUT_a_ledger_is_said_and_does_not_cost_the_review(
        monkeypatch, capsys):
    """`getattr(client, "usage", [])` SESSİZCE BOŞ LİSTE YAZIYORDU. `_titles`'ın ikizi:
    bugün her iki istemci de defteri taşıyor, yani bu dal erişilemez. RAISE EDİLMİYOR,
    `_translations`'ın kendi "NOTHING HERE MAY RAISE" sözü için.

    `translations_for`'un KENDİ `client.dollars(), len(client.usage)` okuması da bu
    istemcide patlar (`translate/publish.py`) ve o satır zaten kendi `try/except`'i ile
    "translation cost unreadable" diye ayrı bir satır basar — bu test SADECE
    `_take_stage_calls`'ın kendi satırını arıyor, o diğer satırın da basılmış olmasına
    karışmıyor."""
    from diffox.service.bill import CallLog

    class _NoLedgerClient:
        def complete_structured(self, **kwargs):
            asked = kwargs.get("user", "").count('<finding i="')
            return {"findings": [{"i": i, "claim": "iddia", "failure_scenario": "s",
                                  "fix": "f"} for i in range(max(asked, 1))]}

    monkeypatch.setattr(
        handler, "_capture_rows",
        lambda p: ([{"published": True, "fingerprint": "abcdef123456",
                    "finding": {"claim": "c", "failure_scenario": "s", "fix": "f"}}],
                  None))
    monkeypatch.setattr(handler, "_mechanical_client",
                        lambda *, anthropic_api_key=None, anthropic_backup_key=None, model: (_NoLedgerClient(), model))
    log = CallLog()

    handler._translations("capture.jsonl", "tr", bill=Bill(), calls=log, model="m")

    assert log.rows() == []
    err = capsys.readouterr().err
    assert "keeps no `usage` ledger" in err, err
    assert "translation" in err, err
