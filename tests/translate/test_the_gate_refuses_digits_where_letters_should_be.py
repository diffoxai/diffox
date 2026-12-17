"""The seat mangles non-ASCII letters, sometimes, for a whole answer — and every gate
before this one read literals, so a plain Turkish word with a digit inside it reached
the reader. Fixtures are the real answers (2026-09-06, `meta/muse-spark-1.3-contributor`,
eight held findings of our own reviews, two rows of one call mangled)."""
from __future__ import annotations

from diffox.comment import titles
from diffox.translate import gate

_SOURCE = ("Gave-up ledger assertion scopes by installation_id LIMIT 2 not review_id, so it "
           "passes even when the refund was filed under another review.")
_MANGLED = ("Gave-up ledger assertion installation_id LIMIT 2 ile kapsaml0n1yor, review_id ile "
            "de1fil, bu y1zden refund başka bir review'a yazılsa bile geçiyor.")
_CLEAN = ("Gave-up ledger assertion, review_id ile değil installation_id LIMIT 2 ile kapsanıyor, "
          "bu yüzden refund yanlış review'a bağlandığında bile geçiyor.")


def test_the_real_mangled_answer_is_refused_and_the_reason_names_the_word():
    reasons = gate.check(_SOURCE, _MANGLED)

    assert any("kapsaml0n1yor" in r for r in reasons), reasons
    assert any("de1fil" in r for r in reasons), reasons
    assert any("y1zden" in r for r in reasons), reasons


def test_the_same_finding_answered_cleanly_is_accepted():
    assert gate.check(_SOURCE, _CLEAN) == []


def test_a_word_the_source_carries_is_not_a_mangled_letter():
    """`utf8mb4` travels from the finding into its translation."""
    source = "the column is utf8mb4 and the index is not"
    assert gate.check(source, "sütun utf8mb4, indeks değil") == []


def test_digits_at_the_end_of_a_word_are_a_name_and_not_a_mangled_letter():
    assert gate.digits_where_letters_should_be("", "python3 ve arm64 üzerinde v2 çalışır") == []


def test_a_title_with_a_mangled_letter_is_refused_too():
    claim = "the retry guard leaves the status turning"
    assert any("d0ner" in r for r in titles.check(claim, "Guard status'u d0ner bırakıyor"))
    assert titles.check(claim, "Guard status'u döner bırakıyor") == []
