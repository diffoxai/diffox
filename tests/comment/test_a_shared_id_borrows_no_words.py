"""Two findings that share an id never borrow each other's words, and each wears its own.

`learn/outcome.finding_fingerprint` hashes file + the first content line of the anchor + category, so two findings on
one line in one category carry one id. Joined by that id, both findings rendered the one text, and one of them read
its neighbour's words; then neither was joined, and a Turkish reader got both in English. Each is now joined by its
own key (`fingerprint.join_keys`): the id where it is alone, the id and the finding's own text where it is shared. The
translator and the titler write under the same key (`fingerprint.capture_keys`). A payload carrying only the bare id
still lends a twin nothing. The placement still refuses a shared id a suggestion, and every join reads one
set (`fingerprint.shared`).
"""
from __future__ import annotations

import dataclasses
import json

from diffox.comment import fingerprint, summary
from diffox.comment.i18n import t
from diffox.service import handler

_DIFF = ("diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n"
         "@@ -8,2 +8,4 @@\n context\n context\n+    for i in range(3):\n+        call()\n")


def _diag(claim: str, marker: str, line: int, lens: str = "Logic & Correctness") -> dict:
    return {"message": f"{claim}\n\n<!-- diffox:f={marker} -->", "severity": "WARNING",
            "location": {"path": "src/a.py", "range": {"start": {"line": line}, "end": {"line": line}}},
            "code": {"value": lens}}


#: Two findings on one line sharing an id, and a third with an id of its own.
FIRST = _diag("The loop never stops.", "abc123def456", 10, "lite:documentation")
SECOND = _diag("The loop is undocumented.", "abc123def456", 10, "lite:maintainability")
OWN = _diag("The call is not retried.", "fff000aaa111", 11)

TRANSLATIONS = {"abc123": "Döngünün belgesi yok.", "fff000": "Çağrı yeniden denenmiyor."}
TITLES = {"abc123": "Belgesiz döngü", "fff000": "Yeniden deneme yok"}
ATTEMPTED = {"abc123", "fff000"}


def test_a_shared_id_renders_neither_its_translation_nor_its_title():
    rows = summary._finding_rows([FIRST, SECOND, OWN], TRANSLATIONS, attempted=ATTEMPTED, titles=TITLES)
    for row, claim in zip(rows[:2], ("The loop never stops.", "The loop is undocumented.")):
        assert row["claim"] == claim, "the engine's own words, never the neighbour's"
        assert row["title"] is None
        assert row["untranslated"] and t("x.untranslated") in row["detail"], "and the reader is told it was not given"
    assert rows[2]["claim"] == "Çağrı yeniden denenmiyor." and rows[2]["title"] == "Yeniden deneme yok", (
        "POSITIVE CONTROL: an id of its own is joined as it always was")


def test_a_finding_of_todays_arms_with_an_id_of_its_own_renders_byte_for_byte_as_before():
    """CONTROL on a today-arm row: beside a collision or alone, and as the literal the row builder made before this
    wave (`ee1fb885`) — the rule changes nothing for an id one finding carries. (The row's `repo_check` field left on
    2026-10-26, when a refuted finding stopped reaching the page.)"""
    beside = summary._finding_rows([FIRST, SECOND, OWN], TRANSLATIONS, attempted=ATTEMPTED, titles=TITLES)[2]
    alone = summary._finding_rows([OWN], TRANSLATIONS, attempted=ATTEMPTED, titles=TITLES)[0]
    assert beside == alone == {
        "path": "src/a.py", "line": 11, "severity": "WARNING", "lens": "Logic & Correctness",
        "claim": "Çağrı yeniden denenmiyor.", "detail": [], "id": "fff000", "key": "fff000", "untranslated": False,
        "title": "Yeniden deneme yok"}


def test_the_same_two_ids_on_an_english_installation_lose_only_the_title():
    rows = summary._finding_rows([FIRST, SECOND], None, attempted=None, titles=TITLES)
    assert [r["title"] for r in rows] == [None, None]
    assert [r["untranslated"] for r in rows] == [False, False], "nobody asked for a translation, so none is missing"
    assert summary._finding_rows([FIRST], None, attempted=None, titles=TITLES)[0]["title"] == "Belgesiz döngü", (
        "POSITIVE CONTROL: the same finding alone keeps its title")


def test_the_inline_comments_carry_neither_neighbours_words(monkeypatch):
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    comments, _ = handler._inline_comments(
        [FIRST, SECOND, OWN], json.dumps({"diff": _DIFF}), object(), token="t", lang="tr",
        translated={"translations": TRANSLATIONS, "translation_attempted": sorted(ATTEMPTED)}, titles=TITLES)
    bodies = {c["line"]: c["body"] for c in comments}
    shared = [c["body"] for c in comments if c["line"] == 10]
    assert len(shared) == 2
    for body in shared:
        assert "Döngünün belgesi yok." not in body and "Belgesiz döngü" not in body
    assert "Çağrı yeniden denenmiyor." in bodies[11] and "Yeniden deneme yok" in bodies[11], (
        "POSITIVE CONTROL: the finding with an id of its own wears its translation and its title")


def test_the_suggestion_gate_and_the_rows_read_one_set(monkeypatch):
    """Replace `fingerprint.shared` and both readers follow: the placement's suggestion gate and the rows' joins
    cannot drift apart into two definitions of "an id this review cannot tell apart"."""
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})

    def asked_for() -> "set | None":
        asked: dict = {}
        handler._inline_comments([OWN], json.dumps({"diff": _DIFF}), object(), token="t",
                                 suggest=lambda ids: asked.update(ids=set(ids)) or {})
        return asked.get("ids")

    assert asked_for() == {"fff000"}, "POSITIVE CONTROL: unpatched, the id is asked for a patch"
    monkeypatch.setattr(fingerprint, "shared", lambda texts: {"fff000"})
    rows = summary._finding_rows([OWN], TRANSLATIONS, attempted=ATTEMPTED, titles=TITLES)
    assert rows[0]["claim"] == "The call is not retried." and rows[0]["title"] is None
    assert asked_for() is None, "the gate refused the id the stub named, so the synthesiser was never asked"


def test_shared_counts_an_id_only_when_two_texts_carry_it():
    assert fingerprint.shared([FIRST["message"], SECOND["message"], OWN["message"], "no marker", ""]) == {"abc123"}
    assert fingerprint.shared([FIRST["message"], OWN["message"]]) == set(), "POSITIVE CONTROL: one each is no collision"


# --- each twin wears its own words ------------------------------------------------------------------------------------

#: Written under the key the translator writes a twin under: its id and its own text, derived here from the claim
#: each message carries (`fingerprint.twin_key`), not from the function under test.
FIRST_KEY = fingerprint.twin_key("abc123", "The loop never stops.")
SECOND_KEY = fingerprint.twin_key("abc123", "The loop is undocumented.")
TWINS = {FIRST_KEY: "Döngü hiç durmuyor.", SECOND_KEY: "Döngünün belgesi yok.", "fff000": "Çağrı yeniden denenmiyor."}
TWIN_TITLES = {FIRST_KEY: "Bitmeyen döngü", SECOND_KEY: "Belgesiz döngü", "fff000": "Yeniden deneme yok"}


def test_each_twin_renders_its_own_translation_and_its_own_title():
    rows = summary._finding_rows([FIRST, SECOND, OWN], TWINS, attempted=ATTEMPTED, titles=TWIN_TITLES)
    assert [(r["claim"], r["title"], r["untranslated"]) for r in rows] == [
        ("Döngü hiç durmuyor.", "Bitmeyen döngü", False),
        ("Döngünün belgesi yok.", "Belgesiz döngü", False),
        ("Çağrı yeniden denenmiyor.", "Yeniden deneme yok", False)]
    assert rows[0]["id"] == rows[1]["id"] == "abc123" and rows[0]["key"] != rows[1]["key"], (
        "the id stays shared, because identity across rounds is the id's, and only the key tells them apart")


def test_a_twin_is_asked_by_its_own_key_and_not_by_its_sibling_s():
    """The producers name keys in `translation_attempted`, so a twin whose sibling alone was asked is not told it went
    untranslated, and the one that was asked and came back with nothing is."""
    rows = summary._finding_rows([FIRST, SECOND, OWN], {}, attempted={FIRST_KEY, "fff000"}, titles={})
    assert [r["untranslated"] for r in rows] == [True, False, True]


def test_the_inline_comments_wear_each_twin_s_own_words(monkeypatch):
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    comments, _ = handler._inline_comments(
        [FIRST, SECOND, OWN], json.dumps({"diff": _DIFF}), object(), token="t", lang="tr",
        translated={"translations": TWINS, "translation_attempted": sorted(ATTEMPTED)}, titles=TWIN_TITLES)
    twins = [c["body"] for c in comments if c["line"] == 10]
    assert len(twins) == 2
    assert sum("Döngü hiç durmuyor." in b and "Bitmeyen döngü" in b for b in twins) == 1
    assert sum("Döngünün belgesi yok." in b and "Belgesiz döngü" in b for b in twins) == 1
    assert not any("Döngü hiç durmuyor." in b and "Döngünün belgesi yok." in b for b in twins), "never both texts"


def _lite_twins() -> "tuple[list, list]":
    """Three lite findings on one line, through the REAL writers: the capture row (`learn/capture`) and the
    diagnostic's message (`harness/report._message`). Correctness and documentation map to one engine category
    (`lite/findings`), so they share an id; security has its own."""
    from diffox.harness import report  # noqa: PLC0415
    from diffox.learn import capture  # noqa: PLC0415
    from diffox.look.findings import to_finding  # noqa: PLC0415

    context = {"file_context": {"a.py": "call()\n"}, "base_file_context": {}, "diff": ""}
    findings = [to_finding({"file": "a.py", "start_line": 1, "end_line": 1, "category": category,
                            "severity": "high", "message": message}, context)
                for category, message in (("correctness", "The call is never retried."),
                                          ("documentation", "The call is not documented."),
                                          ("security", "The call trusts its input."))]
    rows = [dataclasses.asdict(capture._record("r", f, True)) for f in findings]
    diagnostics = [{"message": report._message(f), "severity": "WARNING", "code": {"value": f.lens},
                    "location": {"path": "a.py", "range": {"start": {"line": 1}, "end": {"line": 1}}}}
                   for f in findings]
    return rows, diagnostics


TURKISH = {"The call is never retried.": "Çağrı hiç yeniden denenmiyor.",
           "The call is not documented.": "Çağrının belgesi hiç yok.",
           "The call trusts its input.": "Çağrı girdisine körü körüne güveniyor."}


def test_the_translator_and_the_comment_build_one_key_for_each_finding():
    """THE TWO HALVES OF ONE JOIN, from one resolved value: the key the translator writes under and the key the
    comment reads by, built from the same finding through the real writers."""
    rows, diagnostics = _lite_twins()
    ids = [row["fingerprint"][:6] for row in rows]
    assert ids[0] == ids[1] != ids[2], "POSITIVE CONTROL: lite's correctness and documentation share an id on one line"
    keys = fingerprint.capture_keys(rows)
    assert keys == fingerprint.join_keys(d["message"] for d in diagnostics)
    assert keys[0] != keys[1] and keys[2] == ids[2], "twins apart, and an id of its own is its own key"


class _Seat:
    """A translator answering each finding in Turkish, by its claim."""

    usage: list = []

    def complete_structured(self, *, user, **_kw):
        import re  # noqa: PLC0415

        found = re.findall(r'<finding i="(\d+)">\n<claim>\n(.*?)\n</claim>', user, re.S)
        return {"findings": [{"i": int(i), "claim": TURKISH[claim], "failure_scenario": "", "fix": ""}
                             for i, claim in found]}

    def dollars(self):
        return 0.0


def test_a_translated_review_s_twins_each_read_their_own_turkish():
    """End to end, producer to reader: the translator's payload over the capture, rendered over the diagnostics."""
    from diffox.translate.publish import translations_for  # noqa: PLC0415

    rows, diagnostics = _lite_twins()
    payload = translations_for(rows, "tr", client=_Seat())
    assert payload["funnel"]["translated"] == 3 and len(payload["translations"]) == 3, (
        "one message per finding, so the journal's delivered count still matches what was translated")
    assert payload["translation_attempted"] == fingerprint.capture_keys(rows), "each finding is asked by its own key"
    rendered = summary._finding_rows(diagnostics, payload["translations"],
                                     attempted=set(payload["translation_attempted"]))
    assert [r["claim"] for r in rendered] == [TURKISH[m] for m in TURKISH]
    assert not any(r["untranslated"] for r in rendered)


def test_the_finder_s_own_words_for_twins_are_both_written():
    from diffox.comment import reader_language  # noqa: PLC0415

    rows, diagnostics = _lite_twins()
    for row, claim in zip(rows, TURKISH.values()):
        row["finding"].update(claim_reader=claim, failure_scenario_reader="Senaryo burada.")
    payload = reader_language.from_capture(rows, "tr")
    assert (payload["funnel"]["written"], payload["funnel"]["collided"]) == (3, 0)
    assert payload["translation_attempted"] == fingerprint.capture_keys(rows)
    rendered = summary._finding_rows(diagnostics, payload["translations"],
                                     attempted=set(payload["translation_attempted"]))
    assert [r["claim"] for r in rendered] == list(TURKISH.values())


def test_the_titler_is_asked_about_each_twin_under_its_own_key(monkeypatch):
    import types  # noqa: PLC0415

    from diffox.service.bill import Bill  # noqa: PLC0415

    asked: dict = {}

    def _titles_for(rows, lang, **_kw):
        asked["ids"] = [row["id"] for row in rows]
        return types.SimpleNamespace(by_id={}, refused={}, invented=0, attempted=False, error_type=None,
                                     seconds=0.0, dollars=None, stripped={})

    monkeypatch.setattr("diffox.comment.titles.titles_for", _titles_for)
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (object(), "m"))
    handler._titles([FIRST, SECOND, OWN], "tr", bill=Bill(), anthropic_api_key="k",
                    settings=types.SimpleNamespace(finding_titles=True, reader_model="m"))
    assert asked["ids"] == [FIRST_KEY, SECOND_KEY, "fff000"]
