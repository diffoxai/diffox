"""The title stage, from the switch to the comment.

`{}` is three things — the switch is off, no client could be built, every title was
refused — and the journal line tells them apart. What this file pins is that the switch
builds NO client (money), that a title reaches BOTH surfaces, and that the future the
handler starts is settled where the translator's is.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from diffox.service import handler
from diffox.service.bill import Bill
from tests.service.test_handler import seeded  # noqa: F401 - a fixture by name

_DIAG = {"message": "a claim about the roster\n\n<!-- diffox:f=abc123def456 -->",
         "severity": "ERROR",
         "location": {"path": "src/a.py", "range": {"start": {"line": 10}, "end": {"line": 11}}},
         "code": {"value": "Logic & Correctness"}}
_DIFF = ("diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n"
         "@@ -8,2 +8,4 @@\n context\n context\n+    for i in range(3):\n+        call()\n")


class _Client:
    def __init__(self, answer):
        self.answer = answer

    def complete_structured(self, **_kw):
        return self.answer

    def dollars(self):
        return 0.002


def test_the_switch_off_builds_no_client(monkeypatch, capsys):
    built = []
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: built.append(1))
    settings = SimpleNamespace(finding_titles=False, reader_model="m")
    bill = Bill()
    assert handler._titles([_DIAG], "en", bill=bill, settings=settings) == {}
    assert not built, "the switch is a kill switch: nothing is minted when it is off"
    assert "titles" not in bill.as_usage()["stages"], (
        "a stage that never ran has NO key on the bill; a key with `dollars: 0` would say "
        "it ran and was free, and the row could not tell the two apart")


def test_the_stage_asks_once_and_journals_its_funnel(monkeypatch, capsys):
    client = _Client({"titles": [{"id": "abc123", "title": "Roster claim is unbacked"}]})
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (client, "m"))
    settings = SimpleNamespace(finding_titles=True, reader_model="m")
    bill = Bill()
    out = handler._titles([_DIAG], "en", bill=bill, settings=settings)
    assert out == {"abc123": "Roster claim is unbacked"}
    err = capsys.readouterr().err
    assert "titles asked=1 titled=1 refused=0" in err and "dollars=0.002" in err
    # 🔴 THE BILL AND THE JOURNAL, FROM THE SAME OBJECT. This stage's cost lived in the
    # journal line above and nowhere else, so a quarter of every review's bill reached no
    # record; the assertion pairs with the string above rather than replacing it.
    assert bill.as_usage()["stages"]["titles"] == {"dollars": 0.002, "calls": 1}


def test_a_client_that_cannot_be_built_costs_the_titles_and_not_the_review(monkeypatch, capsys):
    def _boom(*a, **k):
        raise RuntimeError("no key")
    monkeypatch.setattr(handler, "_mechanical_client", _boom)
    settings = SimpleNamespace(finding_titles=True, reader_model="m")
    bill = Bill()
    assert handler._titles([_DIAG], "en", bill=bill, settings=settings) == {}
    assert "no title client" in capsys.readouterr().err
    assert "titles" not in bill.as_usage()["stages"], (
        "no client was built, so no call was made and there is no stage to bill")


def test_the_inline_comment_settles_the_future_and_wears_the_title(monkeypatch):
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    with ThreadPoolExecutor(max_workers=1) as pool:
        titling = pool.submit(lambda: {"abc123": "Roster claim is unbacked"})
        comments, _ = handler._inline_comments(
            [_DIAG], json.dumps({"diff": _DIFF}), object(), token="t", titles=titling)
    assert len(comments) == 1
    assert "**Roster claim is unbacked**" in comments[0]["body"]
    assert comments[0]["body"].index("**Roster claim") < comments[0]["body"].index("a claim about")


def test_no_titles_renders_the_inline_comment_EXACTLY_as_an_empty_title_map_does(monkeypatch):
    """Byte-for-byte against the explicit empty map, so any regression on the no-title
    path — a moved claim, a lost badge — fails here rather than passing a substring."""
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    absent, _ = handler._inline_comments(
        [_DIAG], json.dumps({"diff": _DIFF}), object(), token="t")
    empty, _ = handler._inline_comments(
        [_DIAG], json.dumps({"diff": _DIFF}), object(), token="t", titles={})
    assert absent == empty
    assert "**" not in absent[0]["body"].split("a claim about")[0].split("\n")[-1]


def test_the_call_is_made_inside_the_titles_stage_context(monkeypatch):
    """🔴 BU GÖREVİN TEK TAŞIYICI İDDİASI: handler'ın kendi aşamaları da deftere
    ADLARIYLA giriyor. `_record_attempt` `call_stage.current_stage()` okuyor, ve bunu
    doğru yazdıran şey `_titles`'ın istemci çağrısını `with _stage("titles"):` içinde
    açması — düşük seviyeli `call_stage` testleri bu MEKANİZMANIN çalıştığını
    kanıtlıyor, `_titles`'ın onu KULLANDIĞINI değil. `with _stage("titles"):` satırı
    kaldırıldığında bu test kırmızıya döner (elle doğrulandı); o zamana kadar hiçbir
    test bunu tutmuyordu.
    """
    from diffox.llm import call_stage

    seen = {}

    class _StageCapturingClient:
        def complete_structured(self, **_kw):
            seen["stage"] = call_stage.current_stage()
            return {"titles": [{"id": "abc123", "title": "Roster claim is unbacked"}]}

        def dollars(self):
            return 0.002

    monkeypatch.setattr(handler, "_mechanical_client",
                        lambda *a, **k: (_StageCapturingClient(), "m"))
    settings = SimpleNamespace(finding_titles=True, reader_model="m")
    bill = Bill()
    handler._titles([_DIAG], "en", bill=bill, settings=settings)

    assert seen["stage"] == "titles"


def test_a_review_the_MODEL_WAS_NEVER_ASKED_ABOUT_puts_no_titles_stage_on_the_bill(
        monkeypatch, capsys):
    """🔴 `{"dollars": null, "calls": 0}` FOR A STAGE NOBODY ASKED. `titles_for` answers
    `attempted=False` when it reached no model, and the bill was written unconditionally —
    so the record said "the titles ran and nobody could price them" about a review with no
    title call in it. Three states, and this is the one that has to be an ABSENT key."""
    from diffox.comment import titles as titles_mod

    client = _Client({"titles": []})
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (client, "m"))
    monkeypatch.setattr(titles_mod, "titles_for",
                        lambda *a, **k: titles_mod.Titled(attempted=False))
    settings = SimpleNamespace(finding_titles=True, reader_model="m")
    bill = Bill()

    assert handler._titles([_DIAG], "en", bill=bill, settings=settings) == {}

    assert "titles" not in bill.as_usage()["stages"], (
        "no model was asked, so there is no stage; an absent key is how the row says so")
    assert bill.total() is None and bill.unpriced == (), (
        "and it must not drag the whole review into `unpriced` either")


def test_a_title_whose_label_came_off_says_so_in_the_journal(monkeypatch, capsys):
    """The title stage has no row of its own on the review, so the journal is its record: which title lost a label
    naming a translation, and what the label was (`titles.Titled.stripped`)."""
    from diffox.comment import titles as titles_mod

    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (_Client({"titles": []}), "m"))
    monkeypatch.setattr(titles_mod, "titles_for", lambda *a, **k: titles_mod.Titled(
        attempted=True, by_id={"abc123": "Boş değer hatası"}, stripped={"abc123": "Türkçe çeviri:"}))
    settings = SimpleNamespace(finding_titles=True, reader_model="m")

    got = handler._titles([_DIAG], "tr", bill=Bill(), settings=settings)

    assert got == {"abc123": "Boş değer hatası"}
    assert "diffox: titles abc123: label stripped — Türkçe çeviri:" in capsys.readouterr().err


def _titled(attempted=True):
    """`titles_for` answering for whatever rows it was asked about: every title came off a label."""
    from diffox.comment import titles as titles_mod

    return lambda rows, lang, **k: titles_mod.Titled(
        attempted=attempted, by_id={r["id"]: "Null value error" for r in rows} if attempted else {},
        stripped={r["id"]: "Translation:" for r in rows} if attempted else {})


def test_the_titlers_funnel_fills_the_record_it_is_handed_and_returns_the_titles_alone(monkeypatch):
    """The record the row stores (`records.record_titles`) is filled from the object the journal line prints,
    beside it; the return value stays `{id: title}`, which is what both surfaces read."""
    from diffox.comment import titles as titles_mod

    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (_Client({"titles": []}), "m"))
    monkeypatch.setattr(titles_mod, "titles_for", _titled())
    record: dict = {}

    got = handler._titles([_DIAG], "tr", bill=Bill(),
                          settings=SimpleNamespace(finding_titles=True, reader_model="m"), record=record)

    assert got == {"abc123": "Null value error"}
    assert record == {"asked": 1, "titled": 1, "refused": 0, "invented": 0, "stripped": {"abc123": "Translation:"}}


def test_CONTROL_a_titler_that_asked_no_model_leaves_the_record_empty(monkeypatch):
    """An absent record is how a stage that asked nothing says so — the rule the bill keeps for its money."""
    from diffox.comment import titles as titles_mod

    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (_Client({"titles": []}), "m"))
    monkeypatch.setattr(titles_mod, "titles_for", _titled(attempted=False))
    record: dict = {}

    handler._titles([_DIAG], "tr", bill=Bill(),
                    settings=SimpleNamespace(finding_titles=True, reader_model="m"), record=record)

    assert record == {}


def _usage_of_the_review(conn):
    from diffox.service.records import _ReviewKey, review_id_for_delivery  # noqa: PLC0415

    rid = review_id_for_delivery(_ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))
    return conn.execute("SELECT usage FROM reviews WHERE review_id = %s", (rid,)).fetchone()[0]


def _reviewed(conn, tmp_path, monkeypatch, *, attempted: bool) -> dict:
    """A whole hosted review whose titler answered `_titled(attempted)`; the usage its row holds afterwards."""
    from diffox.comment import titles as titles_mod
    from tests.service.test_handler import _PAYLOAD, _PLACEABLE, _USAGE, _review  # noqa: PLC0415

    def _inline(target, *, token, commit_id, comments, body=None, request=None):
        return 555

    monkeypatch.setattr(handler, "post_inline_review", _inline)
    monkeypatch.setattr(handler, "existing_inline", lambda *a, **k: {})
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (_Client({"titles": []}), "m"))
    monkeypatch.setattr(titles_mod, "titles_for", _titled(attempted=attempted))
    # ONE PUBLISHED FINDING, so the titler has a row to ask about: a review with none returns before any model.
    _review(conn, tmp_path, monkeypatch=monkeypatch, usage=_USAGE, diagnostics=[_PLACEABLE], payload=_PAYLOAD)
    return _usage_of_the_review(conn)


def test_a_reviews_row_carries_the_title_stage_record_BESIDE_everything_it_already_held(seeded, tmp_path,  # noqa: F811
                                                                                         monkeypatch):
    """🔴 THE LABELS DIED WITH THE PROCESS. `_titles` returned the titles and dropped `stripped`, so the row could
    not say a title had lost a label while the translation stage's record could. `usage->'titles'`
    is a NEW key: the engine's artifact and the bill stay as they were."""
    from tests.service.test_handler import _USAGE  # noqa: PLC0415

    usage = _reviewed(seeded, tmp_path, monkeypatch, attempted=True)

    record = usage["titles"]
    assert record["stripped"] and set(record["stripped"].values()) == {"Translation:"}, record
    assert record["titled"] == record["asked"] == len(record["stripped"]), record
    assert {key: usage[key] for key in _USAGE} == _USAGE, "the engine's artifact is untouched"
    assert "titles" in usage["stages"], "and the bill still carries the stage's money beside it"


def test_CONTROL_a_review_whose_titler_asked_no_model_has_no_title_record(seeded, tmp_path, monkeypatch):  # noqa: F811
    usage = _reviewed(seeded, tmp_path, monkeypatch, attempted=False)

    assert "titles" not in usage, usage.keys()
    assert "stages" in usage, "positive control: the review did settle"


def test_the_title_clients_OWN_LEDGER_reaches_the_reviews_CallLog(monkeypatch):
    """🔴 YAZMA YOLUNUN ÜÇTE BİRİ KAPSAMSIZDI — final incelemede mutasyonla bulundu.

    `_take_stage_calls(calls, client, stage="titles", bill=Bill())` satırı `pass` ile değiştirildiğinde
    TÜM SÜİT birebir aynı kalıyordu: round 2 `_keep_stage_calls` fonksiyonunu test etti,
    ama o toplayıcıya bu istemcinin satırlarının GİRDİĞİNİ hiçbir şey test etmiyordu.
    Yani özelliğin bu üçte biri üretimden sökülebilir ve hiçbir test kırmızıya dönmezdi.

    İDDİA SAYIM DEĞİL İÇERİK: `len(rows) == 1` boş bir listeye karşı da ayırt edici
    olurdu ama yanlış satırı taşıyan bir uygulamaya karşı olmazdı. Satırın kendisi
    okunuyor.

    POZİTİF KONTROLÜ SAHTE İSTEMCİNİN KENDİSİ: defteri gerçekten DOLU (aşağıda ayrıca
    çakılı), yoksa boş bir `usage` taşıyan bir fixture üzerinde bu test hiçbir şey
    ölçmeden yeşil kalırdı — bu planın dört kusurunun da kökü olan şekil.
    """
    from diffox.service.bill import CallLog

    row = {"stage": "titles", "model": "m", "attempt": 0, "outcome": "ok",
           "input": 40, "output": 12, "cost": 0.002, "cost_source": "invoice"}

    class _LedgerClient:
        def __init__(self):
            self.usage = [dict(row)]

        def complete_structured(self, **_kw):
            return {"titles": [{"id": "abc123", "title": "Roster claim is unbacked"}]}

        def dollars(self):
            return 0.002

    client = _LedgerClient()
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (client, "m"))
    settings = SimpleNamespace(finding_titles=True, reader_model="m")
    log = CallLog()

    handler._titles([_DIAG], "en", bill=Bill(), calls=log, settings=settings)

    assert client.usage, "positive control: the fake really did keep a ledger"
    assert log.rows() == [row]


def test_a_title_client_WITHOUT_a_ledger_is_said_and_does_not_cost_the_review(
        monkeypatch, capsys):
    """`getattr(client, "usage", [])` SESSİZCE BOŞ LİSTE YAZIYORDU — `CLAUDE.md`'nin
    yasakladığı `.get(x) or default` şekli, ve tabloda "bu aşama hiç çağrı yapmadı" diye
    okunurdu: bir yokluğun ölçüm yerine geçmesi, yani tablonun var olma sebebi.

    Bugün iki istemci de defteri taşıyor, yani bu dal erişilemez — erişilebilir hâle
    geldiği gün kimsenin bakmadığı yerde olacak. RAISE EDİLMİYOR, çünkü bu satır
    `post`'un önünde: bir istisna teslimatı `pending`'e döndürür ve review ikinci kez
    satın alınır (`_titles`'ın "RAISES NOTHING" sözü). Yani journal'a yazılıyor.
    """
    class _NoLedgerClient:
        def complete_structured(self, **_kw):
            return {"titles": [{"id": "abc123", "title": "A measured defect"}]}

        def dollars(self):
            return 0.002

    monkeypatch.setattr(handler, "_mechanical_client",
                        lambda *a, **k: (_NoLedgerClient(), "m"))
    settings = SimpleNamespace(finding_titles=True, reader_model="m")
    from diffox.service.bill import CallLog
    log = CallLog()

    out = handler._titles([_DIAG], "en", bill=Bill(), calls=log, settings=settings)

    assert out == {"abc123": "A measured defect"}, "the review survives it"
    assert log.rows() == []
    err = capsys.readouterr().err
    assert "keeps no `usage` ledger" in err, err
    assert "titles" in err, err


def _titled_rows(monkeypatch):
    from diffox.comment import titles

    seen: list = []
    monkeypatch.setattr(handler, "_mechanical_client", lambda *a, **k: (object(), "m"))
    monkeypatch.setattr(titles, "titles_for",
                        lambda rows, lang, **k: seen.extend(rows) or titles.Titled(attempted=False))
    return seen


def test_the_titler_is_given_the_claim_the_reader_will_see(tmp_path, monkeypatch):
    capture = tmp_path / "capture.jsonl"
    capture.write_text(json.dumps({"fingerprint": "abc123def456", "published": True, "finding": {
        "claim": "a claim about the roster", "failure_scenario": "x",
        "claim_reader": "kadro hakkında bir iddia", "failure_scenario_reader": "y"}}) + "\n")
    seen = _titled_rows(monkeypatch)
    handler._titles([_DIAG], "tr", bill=Bill(), capture_path=capture,
                    settings=SimpleNamespace(finding_titles=True, reader_model="m"))
    assert seen == [{"id": "abc123", "claim": "kadro hakkında bir iddia"}]


def test_with_no_readable_capture_the_titler_is_given_the_english_claim(tmp_path, monkeypatch, capsys):
    """Review Focus 4: a capture that is gone costs the reader's wording, not the titles."""
    seen = _titled_rows(monkeypatch)
    handler._titles([_DIAG], "tr", bill=Bill(),
                    capture_path=tmp_path / "missing.jsonl",
                    settings=SimpleNamespace(finding_titles=True, reader_model="m"))
    assert seen == [{"id": "abc123", "claim": "a claim about the roster"}]
    assert "titles from the English claims" in capsys.readouterr().err


def test_a_capture_cut_inside_a_letter_costs_one_line_and_not_the_titles(tmp_path, monkeypatch):
    """`_titles` RAISES NOTHING, and a stump a crash left between the two bytes of `ı` made it raise
    `UnicodeDecodeError` — out of a stage that catches `OSError` alone. The rows before the stump still give
    the reader's claim."""
    row = json.dumps({"fingerprint": "abc123def456", "published": True, "finding": {
        "claim": "a claim about the roster", "failure_scenario": "x",
        "claim_reader": "kadro hakkında bir iddia", "failure_scenario_reader": "y"}}, ensure_ascii=False).encode()
    capture = tmp_path / "capture.jsonl"
    capture.write_bytes(row + b"\n" + row[:row.index("ı".encode()) + 1])
    seen = _titled_rows(monkeypatch)
    handler._titles([_DIAG], "tr", bill=Bill(), capture_path=capture,
                    settings=SimpleNamespace(finding_titles=True, reader_model="m"))
    assert seen == [{"id": "abc123", "claim": "kadro hakkında bir iddia"}]


def test_an_english_installation_reads_no_capture(tmp_path, monkeypatch):
    """What the name says, and nothing it can be satisfied without: the capture is never OPENED. This passed a
    missing path and checked the claim, which a removed language guard produces too — the read fails, and the
    stage falls back to the same English claim — so the guard's removal survived it. The Turkish run is the
    positive control: the same patched reader is reached when the guard lets it through."""
    seen = _titled_rows(monkeypatch)
    read: list = []
    monkeypatch.setattr(handler, "_capture_rows", lambda path: read.append(path) or ([], 0))
    for lang, reads in (("en", 0), ("tr", 1)):
        read.clear()
        handler._titles([_DIAG], lang, bill=Bill(),
                        capture_path=tmp_path / "capture.jsonl",
                        settings=SimpleNamespace(finding_titles=True, reader_model="m"))
        assert len(read) == reads, lang
    assert seen[0] == {"id": "abc123", "claim": "a claim about the roster"}


def test_a_title_that_repeats_the_readers_claim_is_refused():
    """Passes on arrival, and pins spec §3.2's second half: `check`'s "the claim again" test reads the claim
    the titler was handed — the reader's, after this task — so in Turkish it can fire at all."""
    from diffox.comment import titles

    claim = "kadro hakkında bir iddia"
    out = titles.titles_for([{"id": "abc123", "claim": claim}], "tr",
                            client=_Client({"titles": [{"id": "abc123", "title": claim}]}))
    assert out.by_id == {}
    assert any("the claim again" in reason for reason in out.refused["abc123"])
