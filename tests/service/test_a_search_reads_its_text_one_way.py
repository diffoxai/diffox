"""Every search box reads what a reader typed one way (`records.search_text`; the review of premium panels S2, Tasks 4–6).

A NUL IN A SEARCH IS THE SEARCH WITHOUT IT, NEVER A 500. Postgres refuses a NUL in text (`psycopg.DataError`), and a
search that carries one — pasted, or typed into the address — reached the top bar's search, the operator's and their
readers in `metrics` as it came. Each now reads `records.search_text`: the NUL taken out, the ends trimmed, the length
cut at `records.SEARCH_MAX` — the reading the findings and reviews lists already gave theirs.
"""
from __future__ import annotations


import pytest

from diffox.service import records

pytestmark = pytest.mark.usefixtures("_database_gate")


def test_the_text_is_read_one_way():
    assert records.search_text(" ac\x00me ") == "acme" and records.search_text(None) == ""
    assert len(records.search_text("x" * (records.SEARCH_MAX + 50))) == records.SEARCH_MAX
