"""The reader's language comes off the capture for nothing, and the switch reads the file.

WHAT THIS CLOSES. `translate/publish.translations_for` asked a model to rewrite every
published and held finding: 18 calls for a 35-finding population on one pull request,
three waves against a 90-second deadline a reader waits behind, and 22.3% of published
findings reaching the reader in English because the third wave never started (measured
in the study that led to the single pass). The finder now writes those fields in the
call it was already paying for, so the same payload costs zero calls.

THE PAYLOAD SHAPE IS THE RENDERER'S. `summary.render` reads `translations` and
`translation_attempted`; `summary._money` reads `dollars`. This file drives the RENDERER
with the payload rather than only reading the dict, because "the keys are right" is not
the claim — the claim is that a reader sees Turkish.
"""
from __future__ import annotations

import pytest

from diffox.comment import fingerprint, reader_language
from diffox.comment.fingerprint import SHORT


def _row(fid: str, *, published: bool, reader: bool = True, **extra) -> dict:
    finding = {"id": f"id-{fid}", "claim": "The `deleteMany` call drops 3 rows",
               "failure_scenario": "call it with two ids", "fix": "use `deleteOne`"}
    if reader:
        finding.update({"claim_reader": "`deleteMany` çağrısı 3 satırı düşürüyor",
                        "failure_scenario_reader": "iki id ile çağır",
                        "fix_reader": "`deleteOne` kullan"})
    finding.update(extra)
    # 🔴 A REALISTIC FINGERPRINT, NOT TWELVE OF ONE LETTER. This read `(fid * 20)[:12]`,
    # and `SHORT` is 6 — so a 12-character marker and a `[:SHORT]` key were the same
    # letter repeated and agreed by ACCIDENT. Every assertion that mixed the two passed
    # for that reason, the renderer test included.
    return {"fingerprint": f"{fid}0123456789abcdef"[:12], "published": published,
            "finding_id": f"id-{fid}", "finding": finding}


def test_an_english_installation_and_a_capture_with_no_reader_text_are_different_answers():
    """The switch reads the ARTIFACT, not a setting: a review older than the flag, or one
    whose finder was never asked, carries no reader field — and that has to be
    distinguishable from a review that asked and got nothing, which is a bug."""
    with_text = [_row("a", published=True)]
    without = [_row("b", published=True, reader=False)]
    assert reader_language.carries_reader_language(with_text) is True
    assert reader_language.carries_reader_language(without) is False
    assert reader_language.carries_reader_language([]) is False
    # An English installation is answered by `None` before the file is read at all.
    for lang in ("en", "EN", " en ", "", None):
        assert reader_language.from_capture(with_text, lang) is None, repr(lang)


def test_the_payload_costs_nothing_and_says_so():
    """`dollars: 0.0` is a MEASUREMENT here — no call was made, so nothing was spent —
    and it is a different fact from a client that could not price itself, which the stage
    this replaces records as `None`. `summary._money` adds this figure to the published
    cost, so a `None` would print as unknown and a wrong number would under-bill."""
    payload = reader_language.from_capture([_row("a", published=True)], "tr")
    assert payload["dollars"] == 0.0 and payload["calls"] == 0


def test_the_funnel_sums_and_names_the_ending_the_replaced_stage_could_not_have():
    """Every ending sums to its own `asked`, and `errored` is not among them.

    🔴 THIS DOCSTRING PROMISED `written + missing == asked` AFTER THE BODY STOPPED
    CHECKING IT. The funnel gained `unanchored`, `no_id` and `collided`; a reader taking
    the old sentence as the spec and copying it into new code would be wrong the moment
    any of them is non-zero. It went stale one round after the body was generalised —
    the prose is what rots, and it rotted in the change that fixed the assertion.

    🔴 AND THIS FILE ONCE ASSERTED `refused` COULD NOT HAPPEN HERE, on the argument that
    no gate runs over text nobody re-wrote. A round published `kontrol\x000fcnden` to a
    reader and settled it: the gate is about what ARRIVED, not about who wrote it, and
    `refused` is now an ending on the free path too. `errored` still cannot happen, because
    no call is made — printing an ending that cannot occur is a line whose numbers do not
    sum, which is the unreconcilable record this project refuses by name, and that is
    what this test still holds.
    """
    rows = [_row("a", published=True), _row("b", published=True, reader=False),
            _row("c", published=False), _row("d", published=False, reader=False)]
    payload = reader_language.from_capture(rows, "tr")
    # 🔴 EVERY ENDING, NOT THE TWO THIS TEST WAS WRITTEN WITH. It kept asserting
    # `written + missing == asked` after the funnel gained `unanchored` and `no_id`,
    # and passed because this fixture happens to leave both at zero — a test named
    # "the funnel sums" checking the wrong sum. The endings are read from the funnel
    # itself so a fifth one cannot be added and forgotten here.
    for name, extra in (("funnel", ("collided", "refused", "unanchored")),):
        f = payload[name]
        assert set(f) == {"asked", "written", "missing", *extra}, (name, sorted(f))
        assert sum(v for k, v in f.items() if k != "asked") == f["asked"], (name, f)
        assert "errored" not in f, f"{name} borrowed an ending no call can reach"
    assert payload["funnel"] == {"asked": 2, "written": 1, "missing": 1,
                                 "collided": 0, "refused": 0, "unanchored": 0}
    assert "held" not in payload, sorted(payload)


def test_a_finding_with_no_reader_claim_is_left_out_rather_than_half_assembled():
    """A comment whose claim is English and whose scenario is Turkish argues with itself
    — the reason the replaced stage gated all-or-nothing per comment. No entry means the
    renderer falls back to the English message and marks it `x.untranslated`."""
    rows = [_row("a", published=True, claim_reader=None),
            _row("b", published=True)]
    payload = reader_language.from_capture(rows, "tr")
    assert rows[0]["fingerprint"][:SHORT] not in payload["translations"]
    assert rows[1]["fingerprint"][:SHORT] in payload["translations"]
    # AND IT IS STILL IN `translation_attempted`, which is what earns it the `†`: the
    # reader is owed the difference between "we did not translate this" and silence.
    assert rows[0]["fingerprint"][:SHORT] in payload["translation_attempted"]


def test_the_renderer_actually_shows_the_readers_language():
    """THE CLAIM IS NOT "THE KEYS ARE RIGHT". `summary.render` is driven with this payload
    and the Turkish has to appear in the body a reader is posted."""
    from diffox.comment import summary as comment_summary

    row = _row("a", published=True)
    payload = reader_language.from_capture([row], "tr")
    # THE MARKER CARRIES THE FULL FINGERPRINT and the payload is keyed by its `[:SHORT]`
    # prefix — two different lengths of one value, which is why the fixture may not be a
    # repeated letter: with one, any prefix matches and the test proves nothing.
    diagnostics = [{
        "message": "The `deleteMany` call drops 3 rows\n\n<!-- diffox:f="
                   + row["fingerprint"] + " -->",
        "location": {"path": "a.py", "range": {"start": {"line": 3}}},
        "severity": "WARNING",
    }]
    body = comment_summary.render({"findings": 1}, n_comments=1, repo="o/r", sha="abc1234",
                                  diagnostics=diagnostics, diagram=payload, lang="tr")
    assert "çağrısı 3 satırı düşürüyor" in body, body[:400]


# --- the switch, driven through the handler's own entry point --------------------------


def test_the_handler_prefers_the_finders_text_and_asks_no_model_for_it(tmp_path):
    """🔴 ASSERTED BY WHETHER A CLIENT WAS EVEN BUILT, not by the payload's shape.

    `_translations` is the function that used to make the calls, and the point of this
    change is that it does not. So the test hands it no key to build a client with and a
    model that does not exist: if the free path is taken, neither is touched and the
    payload comes back; if the model path is taken, the stage reports a failure instead.
    """
    import json

    from diffox.service import handler

    def _write(rows: list) -> str:
        path = tmp_path / f"capture-{len(rows)}-{rows[0]['published']}.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        return str(path)

    class _Bill:
        def __init__(self): self.added = []
        def add(self, *a, **k): self.added.append((a, k))

    bill = _Bill()
    out = handler._translations(_write([_row("a", published=True)]), "tr", bill=bill,
                                model="a-model-that-does-not-exist")
    assert out is not None, "the free path did not answer"
    assert out["calls"] == 0 and out["dollars"] == 0.0
    assert _row("a", published=True)["fingerprint"][:SHORT] in out["translations"]
    # AND NOTHING WAS BILLED, which is the half a payload shape cannot show.
    assert bill.added == [], f"a free path billed {bill.added}"


def test_a_capture_with_no_reader_text_still_reaches_the_model_path(tmp_path):
    """THE POSITIVE CONTROL FOR THE SWITCH. Without it the test above would pass against
    a `_translations` that had simply stopped working: a capture carrying no reader field
    must still go to the stage that can produce one, and here that stage fails to build a
    client and says so rather than answering as though a language had been delivered."""
    import json

    from diffox.service import handler

    path = tmp_path / "plain.jsonl"
    path.write_text(json.dumps(_row("b", published=True, reader=False)) + "\n",
                    encoding="utf-8")

    class _Bill:
        def add(self, *a, **k): pass

    out = handler._translations(str(path), "tr", bill=_Bill(),
                               model="a-model-that-does-not-exist")
    # The model path answers with the ids and no translations — `x.untranslated` for the
    # reader — rather than with the free path's `calls=0` payload.
    assert out is not None and out["translations"] == {}
    assert out["calls"] == 0
    assert _row("b", published=True)["fingerprint"][:SHORT] in out["translation_attempted"]
    # `written` IS THE DISCRIMINATOR AND `refused` NO LONGER IS. This pair read
    # `"refused" in out["funnel"]` as the second half, on the argument that the free path
    # could never refuse anything; a later fix made `refused` an ending on both, so that
    # assertion stopped separating the two paths while still passing. `errored` is what
    # only a path that makes a call can reach, and it is the honest second half.
    assert "written" not in out["funnel"], "the model path borrowed the free vocabulary"
    assert "errored" in out["funnel"], "the model path lost its own funnel"


# --- what the first version of this module lost, and what the funnel could not say ----


def _real(fid: str, *, published: bool, **finding) -> dict:
    """A capture row with a REALISTIC fingerprint: twelve hex characters that are not all
    the same, so a `[:SHORT]` key and a twelve-character marker cannot agree by accident.

    🔴 THE FIXTURES ABOVE USED `(fid * 20)[:12]`, i.e. twelve identical characters, and
    `SHORT` is 6 — so every assertion that mixed a 12-character marker with a `[:SHORT]`
    key passed because both were the same letter repeated: wrong once in the literal and
    once in the renderer test it made vacuous.
    """
    base = {"id": f"id-{fid}", "claim": "The `deleteMany` call drops 3 rows",
            "failure_scenario": "call it with two ids", "fix": "use `deleteOne`"}
    base.update(finding)
    return {"fingerprint": f"{fid}0123456789abcdef"[:12], "published": published,
            "finding_id": f"id-{fid}", "finding": base}


def test_a_reader_claim_without_a_reader_scenario_is_not_published_at_all():
    """🔴 IT PUBLISHED THE CLAIM ALONE AND LOST THE REST. `claim_reader` present with
    `failure_scenario_reader` absent rendered as the bare Turkish claim — the English
    scenario and fix gone from the comment entirely, which is content loss and not a
    half-translated comment. The schema declares BOTH required and non-nullable, so a row
    missing one is a broken provider answer; the gate now reads both and the row falls to
    English with its `†`.
    """
    partial = _real("a", published=True, claim_reader="`deleteMany` 3 satırı düşürüyor")
    payload = reader_language.from_capture([partial], "tr")
    key = partial["fingerprint"][:SHORT]
    assert key not in payload["translations"], (
        f"a claim-only row was published as {payload['translations'].get(key)!r}")
    assert payload["funnel"] == {"asked": 1, "written": 0, "missing": 1,
                                 "collided": 0, "refused": 0, "unanchored": 0}
    # The positive control: with both fields it publishes, and the message carries both.
    whole = _real("b", published=True, claim_reader="`deleteMany` 3 satırı düşürüyor",
                  failure_scenario_reader="iki id ile çağır")
    body = reader_language.from_capture([whole], "tr")["translations"][
        whole["fingerprint"][:SHORT]]
    assert "3 satırı düşürüyor" in body and "iki id ile çağır" in body


def test_a_published_row_with_no_fingerprint_is_counted_and_not_dropped_in_silence():
    """🔴 IT VANISHED, AND TOOK THE WHOLE PAYLOAD WITH IT. `wanted` filters on a
    non-empty fingerprint, so a published row without one left the population — and when
    it was the only one, `from_capture` answered `None`, i.e. "this is an English
    installation". A review then got no reader language at all and nothing said why.

    `unanchored` is its own ending, so the funnel still sums — over EVERY ending, which
    is how the sentence is written after listing them here rotted twice (`collided` and
    then `refused` were each added under a docstring naming three)."""
    lost = _real("c", published=True, claim_reader="iddia",
                 failure_scenario_reader="senaryo")
    lost["fingerprint"] = ""
    payload = reader_language.from_capture([lost], "tr")
    assert payload is not None, "a row with no fingerprint answered as English"
    f = payload["funnel"]
    assert f == {"asked": 1, "written": 0, "missing": 0, "collided": 0,
                 "refused": 0, "unanchored": 1}
    # 🔴 EVERY ENDING, READ FROM THE FUNNEL. This spelled `written + missing +
    # unanchored` and passed only because the fixture leaves `collided` at zero — the
    # third time in this file that a sum assertion outlived an ending being added.
    assert sum(v for k, v in f.items() if k != "asked") == f["asked"], f


def test_a_filter_narrows_the_population_and_an_empty_one_answers_None():
    """🔴 `only` USED TO NARROW WHAT TRAVELLED AND NOT WHAT WAS COUNTED, so a row from an
    earlier push — excluded from the filter — still left the population, and `asked`
    disagreed with the comment above it ("every published row"). An unanchored row can
    never BE in `only`, since membership is tested on the fingerprint, so under a filter
    the population is anchored by construction.

    AND AN EMPTY FILTER STILL ANSWERS `None`. The rewrite tested `published` instead of
    the filtered population, so `only={}` returned a payload of zeros where the stage it
    replaces returned `None` — a third state the comment layer does not read.
    """
    mine = _real("a", published=True, claim_reader="iddia",
                 failure_scenario_reader="senaryo")
    earlier = _real("b", published=True, claim_reader="eski",
                    failure_scenario_reader="eski senaryo")
    rows = [mine, earlier]
    only = {mine["fingerprint"][:SHORT]}

    payload = reader_language.from_capture(rows, "tr", only=only)
    assert payload["funnel"] == {"asked": 1, "written": 1, "missing": 0,
                                 "collided": 0, "refused": 0, "unanchored": 0}
    assert list(payload["translations"]) == [mine["fingerprint"][:SHORT]]

    # Nothing in front of this reader is the same answer as an English installation.
    assert reader_language.from_capture(rows, "tr", only=set()) is None
    # And an unanchored row cannot be filtered IN, so it does not inflate `asked` either.
    lost = _real("c", published=True, claim_reader="x", failure_scenario_reader="y")
    lost["fingerprint"] = ""
    assert reader_language.from_capture([lost], "tr", only=only) is None


def test_two_findings_sharing_a_short_key_do_not_lose_one_translation_in_silence():
    """🔴 `written` COUNTED ROWS AND THE PAYLOAD IS A DICT. `fid` is
    `fingerprint[:SHORT]` — six hex characters — so two findings sharing that prefix
    collapse into one entry while a per-row counter kept both. Reproduced before the fix:
    `abcdef111111` and `abcdef222222` gave `written=2` beside one message, and the second
    translation was gone with nothing saying so. The stage this replaces prints a
    collision line for exactly this.
    """
    def _clash(tail: str) -> dict:
        row = _real("z", published=True, claim_reader=f"iddia-{tail}",
                    failure_scenario_reader="senaryo")
        row["fingerprint"] = f"abcdef{tail}"
        row["finding_id"] = f"id-{tail}"
        return row

    rows = [_clash("111111"), _clash("222222")]
    assert rows[0]["fingerprint"][:SHORT] == rows[1]["fingerprint"][:SHORT], "fixture"
    payload = reader_language.from_capture(rows, "tr")
    f = payload["funnel"]
    assert f == {"asked": 2, "written": 1, "missing": 0, "collided": 1,
                 "refused": 0, "unanchored": 0}
    assert f["written"] == len(payload["translations"]), (
        "the funnel claims more messages than the payload carries")


def test_one_predicate_decides_which_population_a_row_belongs_to():
    """🔴 `published=0` LEFT BOTH LISTS. The published population read truthiness and the
    held population read `is False`, so a row carrying `0` was falsy for the first and
    `0 is False` is False for the second — gone from a capture the two are supposed to
    partition, which breaks the same-set rule."""
    zero = _real("y", published=0, claim_reader="iddia",
                 failure_scenario_reader="senaryo")
    payload = reader_language.from_capture([zero], "tr")
    assert reader_language._was_published(zero) is False, "`0` is an answer: held"
    assert payload is None, "a held row is no population"
    assert reader_language.carries_reader_language([zero]) is False
    # A row that does not SAY belongs to neither, and says so by being in neither count.
    silent = _real("x", published=True, claim_reader="i", failure_scenario_reader="s")
    del silent["published"]
    assert reader_language.from_capture([silent], "tr") is None


def test_a_capture_carrying_only_a_fix_translation_still_reaches_the_model_path():
    """🔴 THE SWITCH SEARCHED A WIDER SET THAN THE GATE. `carries_reader_language` read
    all three fields, so a capture with only `fix_reader` took the free path — where the
    payload gate requires claim AND scenario, so nothing could be written and the model
    fallback was blocked for no gain."""
    fix_only = _real("w", published=True, fix_reader="düzeltme")
    assert reader_language.carries_reader_language([fix_only]) is False
    both = _real("v", published=True, claim_reader="i", failure_scenario_reader="s")
    assert reader_language.carries_reader_language([both]) is True


def test_a_row_that_says_nothing_about_publication_belongs_to_neither_population():
    """🔴 `bool(None)` IS `False`, so a row whose `published` key held `None` joined the
    HELD population — contradicting the sentence in `_was_published` that says such a row
    belongs to neither. It was wrong from both sides: the strict `is False` it replaced
    was too narrow, and `bool()` too wide.

    A missing key and a key holding nothing are the same absence. `0` and `False` ARE an
    answer, and mean held.
    """
    for value in (None, ""):
        row = _real("n", published=True, claim_reader="i", failure_scenario_reader="s")
        row["published"] = value
        assert reader_language.from_capture([row], "tr") is None, repr(value)
        # AND THE SWITCH AGREES, which is the half that was still searching wider: a row
        # in neither population may not send a review down the free path.
        assert reader_language.carries_reader_language([row]) is False, repr(value)
    for value in (0, False):
        row = _real("h", published=True, claim_reader="i", failure_scenario_reader="s")
        row["published"] = value
        assert reader_language._was_published(row) is False, repr(value)
        assert reader_language.from_capture([row], "tr") is None, repr(value)


def test_the_switch_ignores_a_row_no_population_would_count():
    """The other half of the same rule: both reader fields present but no `published`
    flag at all made the switch answer True, so the review took the free path — where
    `from_capture` counts the row nowhere, writes nothing, and the model fallback is
    blocked for no gain."""
    flagless = _real("g", published=True, claim_reader="i", failure_scenario_reader="s")
    del flagless["published"]
    assert reader_language.carries_reader_language([flagless]) is False
    assert reader_language.from_capture([flagless], "tr") is None


def test_the_payload_NAMES_THE_STAGE_THAT_WROTE_IT():
    """TWO STAGES CAN FILL THIS PAYLOAD AND THEIR ENDINGS ARE NOT THE SAME WORDS.
    `translate/publish.translations_for` counts `translated`, `refused` and `errored`;
    this one counts `written`, `missing`, `refused`, `collided` and `unanchored`, and
    `errored` cannot happen here because no call is made. A durable record of one funnel
    that does not say which vocabulary it is in is a set of numbers a later reader has to
    guess the meaning of — and `handler._translations` already prints `from=finder` on the
    journal line for exactly that reason, so the payload is where the fact belongs rather
    than the format string.

    A POSITIVE CONTROL: the funnel is asserted present, so this cannot pass on a payload
    that lost its counts and kept its label.
    """
    payload = reader_language.from_capture([_row("a", published=True)], "tr")

    assert payload is not None
    assert payload["funnel"]["asked"] == 1
    assert payload["from"] == "finder"


def test_a_capture_of_held_rows_alone_takes_no_path_and_carries_no_held_population():
    """The switch and the payload search ONE set — the published rows — since the held
    population left with the fold (2026-09-23). CLAUDE.md: a gate and the value it selects
    must search the same set."""
    held_only = [_row("c", published=False), _row("d", published=False)]
    assert reader_language.carries_reader_language(held_only) is False
    assert reader_language.from_capture(held_only, "tr") is None
    mixed = reader_language.from_capture([_row("a", published=True),
                                          _row("c", published=False)], "tr")
    assert mixed["funnel"]["asked"] == 1, "POSITIVE CONTROL: the published row is counted"
    assert "held" not in mixed and "claims" not in mixed, sorted(mixed)


#: Three reviews with nothing in front of their reader: (capture rows, unreadable lines).
_NOTHING_PUBLISHED = {
    "the floor held every finding": ([_row("c", published=False),
                                      _row("d", published=False)], 0),
    "a clean diff": ([], 0),
    "a held row beside a line nobody can read": ([_row("c", published=False)], 1),
}


@pytest.mark.parametrize("case", sorted(_NOTHING_PUBLISHED))
def test_a_review_that_published_nothing_builds_no_client_and_still_says_so(
        tmp_path, monkeypatch, capsys, case):
    """🔴 A `False` FROM THE SWITCH IS A PATH, and the test above only asks the switch.

    The held rows kept a review whose floor held every finding on the free path, which
    answers it with `population=empty`. When they left the payload (2026-09-23) the switch
    answered False and `_translations` took the MODEL path: a translator client built to
    translate an empty population, `_journal_translation(None)` silent, and the record's
    `funnel: None` — the same bytes as a reader stage that died. Found by the final review
    of that change, with the held-only capture run through both trees.

    `unreadable=` BECAUSE "EMPTY" IS A CLAIM ABOUT THE ROWS THAT COULD BE READ. A capture
    whose lines did not parse must not be journalled as a review with nothing to show.
    """
    import json

    from diffox.service import handler
    from diffox.service.bill import Bill

    rows, garbage = _NOTHING_PUBLISHED[case]
    path = tmp_path / "capture.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows) + "{not json\n" * garbage,
                    encoding="utf-8")
    built: list = []

    def _client(*, anthropic_api_key=None, anthropic_backup_key=None, model):
        built.append(model)
        return object(), model

    monkeypatch.setattr(handler, "_mechanical_client", _client)
    monkeypatch.setattr(handler, "translations_for", lambda *a, **k: None)

    out = handler._translations(str(path), "tr", bill=Bill(), model="m")

    assert out is None
    assert built == [], "a translator client was built for a review that published nothing"
    err = capsys.readouterr().err
    line = next((ln for ln in err.splitlines() if "population=empty" in ln), None)
    assert line is not None, f"a Turkish review with nothing to show journalled: {err!r}"
    assert f"lang=tr from=finder population=empty rows={len(rows)} unreadable={garbage} " \
           in line, line

    # POSITIVE CONTROL: the stub DOES see a build when a published row needs the model, so
    # the empty list above is an absence and not a stub that cannot record one.
    path.write_text(json.dumps(_row("b", published=True, reader=False)) + "\n",
                    encoding="utf-8")
    handler._translations(str(path), "tr", bill=Bill(), model="m")
    assert built == ["m"], built


def test_the_payload_names_the_reader_claim_of_each_finding_it_wrote_and_no_other():
    written = _real("a", published=True, claim_reader="Türkçe iddia", failure_scenario_reader="senaryo")
    half = _real("b", published=True, claim_reader="senaryosu eksik")
    payload = reader_language.from_capture([written, half], "tr")
    assert payload["reader_claims"] == {written["fingerprint"][:SHORT]: "Türkçe iddia"}
    assert set(payload["reader_claims"]) == set(payload["translations"]), (
        "a claim for a finding whose body is not the reader's text")


def test_two_findings_sharing_a_short_key_give_the_title_the_claim_the_body_shows():
    def _clash(tail, claim):
        row = _real("z", published=True, claim_reader=claim, failure_scenario_reader="senaryo")
        row["fingerprint"] = f"abcdef{tail}"
        row["finding_id"] = f"id-{tail}"
        return row

    rows = [_clash("111111", "birinci"), _clash("222222", "ikinci")]
    payload = reader_language.from_capture(rows, "tr")
    # ONE ENGLISH TEXT FOR BOTH, SO ONE KEY (`fingerprint.capture_keys`): the six characters are shared and the text
    # is the same, and the one message is right for both. Twins whose text differs each get their own
    # (`tests/comment/test_a_shared_id_borrows_no_words.py`).
    key = fingerprint.capture_keys(rows)[0]
    assert key.startswith("abcdef~") and fingerprint.capture_keys(rows) == [key, key]
    assert payload["reader_claims"] == {key: "birinci"}
    assert "birinci" in payload["translations"][key]
    assert "ikinci" not in payload["translations"][key]
