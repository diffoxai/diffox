"""Numbers follow the reader's language (premium panels S1, spec §4.2 and §3.3): one formatter, English unchanged.

English is today's output byte for byte, so every English assertion this suite already makes stays true. Every
other language builds that English string and maps its group separator, decimal separator and minus to its own row
of `fmt.CONVENTIONS`; the CSV exports never go through the formatter, because a spreadsheet reads `1.486,20` as text.
"""
from __future__ import annotations


import pytest

from diffox.service import fmt, language, panel, ui

CASES = [  # (call, en, tr)
    (lambda: fmt.number(12345), "12,345", "12.345"), (lambda: fmt.number(12.5), "12.5", "12,5"),
    (lambda: fmt.number(1.25), "1.25", "1,25"), (lambda: fmt.number(-1234), "-1,234", "−1.234"),
    (lambda: fmt.number(0), "0", "0"),
    (lambda: fmt.usd(1486.2), "$1,486.20", "$1.486,20"), (lambda: fmt.usd(-3.5), "$-3.50", "−$3,50"),
    (lambda: fmt.usd(5, 0), "$5", "$5"), (lambda: fmt.usd(None), "—", "—"),
    (lambda: fmt.usd(1234.56789, 4, grouped=False), "$1234.5679", "$1234,5679"),
    (lambda: fmt.percent(56), "56%", "%56"), (lambda: fmt.percent(-12), "-12%", "−%12"),
    (lambda: fmt.percent(0.4, 1), "0.4%", "%0,4"), (lambda: fmt.ratio(8), "8.0×", "8,0×"),
    (lambda: fmt.ratio(2.46), "2.5×", "2,5×"),
    # Fixed places, for the figures a page has always printed fixed (Task 5): English stays the format spec's.
    (lambda: fmt.number(-1.22, 2, sign=True), "-1.22", "−1,22"), (lambda: fmt.number(106.22, 2, sign=True), "+106.22", "+106,22"),
    (lambda: fmt.number(0.125, 4, grouped=False), "0.1250", "0,1250"), (lambda: fmt.respell("2.67"), "2.67", "2,67")]


@pytest.mark.parametrize("call,en,tr", CASES)
def test_english_is_todays_and_turkish_is_the_prototypes(call, en, tr):
    with language.speaking("en"):
        assert call() == en
    with language.speaking("tr"):
        assert call() == tr


@pytest.mark.parametrize("code,money", [("de", "1.486,20 $"), ("fr", "1 486,20 $"),
                                        ("es", "1.486,20 $"), ("it", "1.486,20 $")])
def test_every_other_language_follows_its_row(code, money):
    with language.speaking(code):
        assert fmt.usd(1486.2) == money


def test_every_language_the_site_speaks_has_a_row():
    assert set(fmt.CONVENTIONS) == set(language.AVAILABLE)


def test_the_old_helpers_are_the_formatter():
    with language.speaking("tr"):
        assert ui.number(12345) == fmt.number(12345) and ui.usd(3.5) == fmt.usd(3.5)
        assert panel._money(3.5) == fmt.usd(3.5)
