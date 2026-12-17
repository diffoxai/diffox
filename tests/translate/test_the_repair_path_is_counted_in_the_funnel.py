"""The repair path's calls and endings are in the review's bill, its funnel and its journal line — as counts and
literals, never as model prose.

WHY. Every extra call goes through the review's own client, so it is priced and counted like the first pass (translation
is already in the price). But a review whose bill grew on account of the repair path would read the same as one whose
first answers were fine, unless the record says which — and the funnel is stored on the review's row
(`records.record_reader_language`), which keeps no model text. `funnel["repair"]` is `None`, never zeros, for a batch
that never got a first answer to restore.
"""
from __future__ import annotations

import json
import re

from diffox.service import handler
from diffox.service.bill import Bill
from diffox.translate import fields, publish

_A = {"claim": "The `retryCount` is never reset after a 403 response. It stays at 3 forever. See `client.py` lines 12-14.",
      "failure_scenario": "", "fix": ""}
_A_FIRST = {"claim": "`retryCount` bir 403 yanıtından sonra hiç sıfırlanmıyor. Sonsuza dek 3'te kalıyor.",
            "failure_scenario": "", "fix": "Bkz. `client.py` satır 12-14."}
_B = {"claim": "The `flag` is never read in `app.py` line 7.", "failure_scenario": "", "fix": ""}
_B_LOST, _B_FULL = "`flag` hiç okunmuyor.", "`flag` `app.py` 7. satırda hiç okunmuyor."
_C = {"claim": "The `x` is wrong.", "failure_scenario": "", "fix": ""}
_C_TR = "`x` yanlış."
_D = {"claim": "The `y` fails on 500 in `d.py`.", "failure_scenario": "", "fix": ""}
_D_LOST = "`y` hata veriyor."
_ROWS = [_A, _B, _C, _D]      # chunks of CHUNK_ROWS: [A, B] and [C, D]


def _rows(rows):
    return [{"published": True, "fingerprint": f"{i:06x}abcdef", "finding": dict(row)} for i, row in enumerate(rows)]


def _first_answer(user: str) -> dict:
    out = []
    for i, body in re.findall(r'<finding i="(\d+)">\n(.*?)\n</finding>', user, re.S):
        claim = re.search(r"<claim>\n(.*?)\n</claim>", body, re.S).group(1)
        answer = {_A["claim"]: _A_FIRST, _B["claim"]: {"claim": _B_LOST, "failure_scenario": "", "fix": ""},
                  _C["claim"]: {"claim": _C_TR, "failure_scenario": "", "fix": ""},
                  _D["claim"]: {"claim": _D_LOST, "failure_scenario": "", "fix": ""}}[claim]
        out.append(dict(answer, i=int(i)))
    return {"findings": out}


class _Client:
    def __init__(self, repair=None, first=_first_answer):
        # `repair` is an exception to raise, or None for the answers above.
        self.usage, self.kinds, self._repair, self._first = [], [], repair, first

    def complete_structured(self, *, system, user, **_kw):
        self.usage.append({"cost": 0.001})
        if "each one sentence of a field" in system:
            self.kinds.append("last_resort")
            return {"items": []}
        if "each one field of a finding" in system:
            self.kinds.append("repair")
            if isinstance(self._repair, BaseException):
                raise self._repair
            # ONLY B's source can be repaired: D's translation is refused whatever it is asked.
            return {"items": [{"k": k, "text": _B_FULL} for k, source in re.findall(r'<s k="([^"]+)">\n(.*?)\n</s>', user, re.S)
                              if "app.py" in source]}
        self.kinds.append("first")
        answer = self._first(user)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def dollars(self):
        return round(0.001 * len(self.usage), 6)


def test_the_repair_path_is_counted_over_the_chunks_and_never_twice() -> None:
    client = _Client()

    out = publish.translations_for(_rows(_ROWS), "tr", client=client)

    funnel = out["funnel"]
    assert sorted(client.kinds) == ["first", "first", "last_resort", "repair", "repair"], client.kinds
    assert funnel["repair"] == {"relocated": 1, "repaired": 2, "repair_calls": 2, "last_resort": 1,
                                "last_resort_calls": 1, "still_refused": 1, "errors": {}}, funnel["repair"]
    assert funnel["asked"] == 4 and funnel["translated"] + funnel["refused"] + funnel["errored"] == 4
    assert (funnel["translated"], funnel["refused"]) == (3, 1), "A relocated, B repaired, C clean; D refused"
    assert set(out["translations"]) == {"000000", "000001", "000002"}, "D stays English"


def test_every_extra_call_is_in_the_bill_like_the_first_pass() -> None:
    client = _Client()

    out = publish.translations_for(_rows(_ROWS), "tr", client=client)

    assert out["calls"] == len(client.usage) == 5, "two first passes, two repairs, one last resort"
    assert out["dollars"] == client.dollars() == 0.005


def test_CONTROL_a_clean_batch_has_zeros_that_are_measured_not_none() -> None:
    client = _Client()

    out = publish.translations_for(_rows([_C]), "tr", client=client)

    assert out["funnel"]["repair"] == {"relocated": 0, "repaired": 0, "repair_calls": 0, "last_resort": 0,
                                       "last_resort_calls": 0, "still_refused": 0, "errors": {}}
    assert out["calls"] == 1


def test_a_batch_that_never_got_a_first_answer_has_no_repair_record_not_zeros() -> None:
    client = _Client(first=lambda user: RuntimeError("the vendor refused"))

    out = publish.translations_for(_rows(_ROWS), "tr", client=client)

    assert out["funnel"]["errored"] == 4 and out["funnel"]["repair"] is None
    assert client.kinds == ["first", "first"], "nothing to restore, so nothing was asked"


def test_no_client_has_no_repair_record_either() -> None:
    out = publish.translations_for(_rows([_C]), "tr", client=None)

    assert out["funnel"]["repair"] is None and out["calls"] == 0


def test_an_absorbed_repair_failure_is_counted_by_type_in_the_funnel() -> None:
    client = _Client(repair=RuntimeError("the vendor said no"))

    out = publish.translations_for(_rows([_B]), "tr", client=client)

    assert out["funnel"]["repair"]["errors"] == {"RuntimeError": 1}, out["funnel"]["repair"]
    assert out["funnel"]["refused"] == 1 and out["funnel"]["errored"] == 0, "the first answer was judged, not errored"
    assert out["funnel"]["repair"]["repair_calls"] == 1 and out["funnel"]["repair"]["still_refused"] == 1


def test_an_absorbed_failure_of_each_chunk_is_counted_once_per_chunk() -> None:
    client = _Client(repair=RuntimeError("the vendor said no"))

    out = publish.translations_for(_rows([_B, _C, _B, _C]), "tr", client=client)

    assert out["funnel"]["repair"]["errors"] == {"RuntimeError": 2}, out["funnel"]["repair"]
    assert out["funnel"]["repair"]["repair_calls"] == 2


def test_a_call_is_one_call_however_many_fields_it_asks_about() -> None:
    two = {"claim": "The `buffer` leaks.", "failure_scenario": "", "fix": "Close `lock` first."}
    answers = {"first": {"findings": [{"i": 0, "claim": "sızıntı var.", "failure_scenario": "", "fix": "önce kapatın."}]},
               "repair": {"items": [{"k": "0.claim", "text": "`buffer` sızdırıyor."}, {"k": "0.fix", "text": "önce `lock` kapatın."}]}}

    class _Two:
        usage: list = []

        def complete_structured(self, *, system, **_kw):
            self.usage.append({"cost": 0.001})
            return answers["repair"] if "each one field of a finding" in system else answers["first"]

        def dollars(self):
            return 0.001 * len(self.usage)

    out = publish.translations_for(_rows([two]), "tr", client=_Two())

    assert out["funnel"]["repair"]["repaired"] == 2 and out["funnel"]["repair"]["repair_calls"] == 1, out["funnel"]["repair"]
    assert out["funnel"]["translated"] == 1


def test_a_finding_refused_for_a_reason_the_repair_does_not_ask_about_is_not_counted_as_one_it_failed_to_save() -> None:
    """An answer that is the English source unchanged holds every literal and every sentence: nothing is repaired, the
    gate refuses it (`gate.echoed`), and `still_refused` is about findings the repair path TRIED."""
    prose = {"claim": "The retry counter is never reset after the failure.", "failure_scenario": "", "fix": ""}
    client = _Client(first=lambda user: {"findings": [{"i": 0, "claim": prose["claim"], "failure_scenario": "", "fix": ""}]})

    out = publish.translations_for(_rows([prose]), "tr", client=client)

    assert out["funnel"]["refused"] == 1 and client.kinds == ["first"]
    assert out["funnel"]["repair"]["still_refused"] == 0 and out["funnel"]["repair"]["repaired"] == 0


def test_the_funnel_and_the_journal_carry_counts_and_literals_and_never_the_model_s_text(monkeypatch, capsys) -> None:
    client = _Client()
    out = publish.translations_for(_rows(_ROWS), "tr", client=client)

    handler._journal_translation(out, Bill(), attempted=True)
    journal = capsys.readouterr().err
    stored = json.dumps(out["funnel"], ensure_ascii=False)

    assert ("repair=(relocated=1 repaired=2/2calls last_resort=1/1calls still_refused=1 errors={})") in journal, journal
    assert len([ln for ln in journal.splitlines() if ln.startswith("diffox: translation lang=")]) == 1, "one line, not two"
    assert "calls=5" in journal, "the line's calls include the repair path's"
    for prose in ("sıfırlanmıyor", "hiç okunmuyor", "hata veriyor", "yanıtından", "satır 12-14"):
        assert prose not in journal and prose not in stored, prose
    assert "`app.py`" in stored or "`d.py`" in stored, "POSITIVE CONTROL: literals of the SOURCE are named"


def test_a_clean_batch_still_prints_one_line_and_it_says_nothing_was_repaired(capsys) -> None:
    out = publish.translations_for(_rows([_C]), "tr", client=_Client())

    handler._journal_translation(out, Bill(), attempted=True)

    lines = [ln for ln in capsys.readouterr().err.splitlines() if ln.strip()]
    assert len(lines) == 1 and "repair=(relocated=0 repaired=0/0calls last_resort=0/0calls still_refused=0 errors={})" in lines[0]


def test_the_journal_says_none_when_no_first_answer_arrived(capsys) -> None:
    out = publish.translations_for(_rows(_ROWS), "tr", client=_Client(first=lambda user: RuntimeError("x")))

    handler._journal_translation(out, Bill(), attempted=True)

    assert " repair=None" in capsys.readouterr().err


def test_a_relocated_finding_carries_its_stray_text_in_memory_and_nowhere_in_the_funnel() -> None:
    envelopes = fields.translate_fields([_A], "tr", client=_Client(), language_last=True)

    assert envelopes[0].stray == {"fix": _A_FIRST["fix"]}
    assert "stray" not in repr(envelopes[0]), "out of `repr`, so a traceback or a log line never prints it"
    assert _A_FIRST["fix"] not in json.dumps(publish._endings(["a"], envelopes), ensure_ascii=False)
