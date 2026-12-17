"""E3's replies as the summary job's fake model answers them: `e3` and the cost `e3_cost` it was billed.

The replies (`diary_summary_e3_replies.jsonl`) are E3's 50 rows with every summary made up: each keeps its row's reply shape,
language, word count, kind, tokens, stop reason and cost, and the verdict E3 found for it (`test_the_diary_summary_output`).
`diary_fakes` is the rest of the diary's fakes.
"""
from __future__ import annotations

import json
import pathlib

from tests.service.diary_fakes import Said

_E3 = pathlib.Path(__file__).parent / "diary_summary_e3_replies.jsonl"


def e3(case: str, lang: str, **over) -> Said:
    """One of E3's 50 replies (`diary_summary_e3_replies.jsonl`), with the tokens and stop reason it was recorded with."""
    for line in _E3.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["id"] == case and row["lang"] == lang:
            return Said(row["output"], row["input_tokens"], row["output_tokens"], row["stop_reason"], **over)
    raise KeyError((case, lang))


def e3_cost(case: str, lang: str) -> float:
    """What E3 recorded the call cost: the price arithmetic is checked against it, not against this module's own."""
    for line in _E3.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["id"] == case and row["lang"] == lang:
            return row["cost"]
    raise KeyError((case, lang))
