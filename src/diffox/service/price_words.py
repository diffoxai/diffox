"""A bill's stages in words (premium panels S4, Task 3): what a review's cost is made of (`bill.Bill.STAGES`), and the stage
a model call's ledger row belongs to. A stage this table does not know is said by its key.

IT WAS A PRICE IN WORDS TOO — a book's rule ("model maliyetinin 8 katı, en az $0,30, …"), read from the book, and a price
tag's month ("Ekim 2026 fiyatı") — until nothing was charged (cleanup 8d of the own-key program, 2026-12-02); the name is
kept so no reader of the stage words moved.

A LEAF: it imports `language` and `bill`, and nothing of `ui`, `console` or `panel`.
"""
from __future__ import annotations

from diffox.service.bill import Bill
from diffox.service.language import tx


def _stage_words() -> dict[str, str]:
    """`bill.Bill.STAGES` in the active language, one literal `tx` per stage so the extractor sees each."""
    return {"engine": tx("Reviewing"), "translation": tx("Translation"), "titles": tx("Pull request summary titles"),
            "suggestions": tx("Fix suggestions"), "summary": tx("Change overview"),
            "fixed": tx("Fixed-finding check")}


def stage_word(key: str) -> str:
    """A bill stage in words ("İnceleme", "Çeviri", "PR özeti başlıkları", "Düzeltme önerileri", "Değişiklik özeti",
    "Düzeltildi kontrolü"), or
    `key` itself for a stage this table does not know."""
    words = _stage_words()
    return words[key] if key in words else key


def call_stage_group(key: str) -> str:
    """The bill stage a LEDGER call's stage belongs to (premium panels S5, Task 5; Model maliyetleri and Çağrılar).

    `llm_calls.stage` names the seat that made the call — `lens`, `judge`, `k1`…`k3`, `look`, `lite`, `intent` and the rest of
    `llm/call_stage.py` — plus the service's own `translation`, `titles`, `suggestions` and `summary`. A reader meets the
    bill's five words, so a bill stage is itself and every other seat folds into `engine` ("İnceleme"). `unknown` — a call
    made outside any stage — stays its own group, named rather than hidden. DERIVED FROM `Bill.STAGES`, with no list of the
    engine's seats to rot: a seat added to the engine is the engine's, a stage added to the bill is a group of its own, and
    `test_a_call_stage_has_a_word.py` scans the source for every key written."""
    if key == "unknown":
        return "unknown"
    return key if key in Bill.STAGES else "engine"


def call_stage_word(key: str) -> str:
    """`call_stage_group(key)` in words ("İnceleme", "Çeviri"…, "Bilinmeyen" for `unknown`); the key is never printed."""
    group = call_stage_group(key)
    return tx("Unknown") if group == "unknown" else stage_word(group)
