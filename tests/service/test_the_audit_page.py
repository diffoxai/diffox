"""`admin_audit.sentence`, the one home of an audit row's words on İşlem geçmişi (`/admin/actions`, premium panels S5, Task 15).

Claims held here, on rows built in the shapes their writers write: every kind the product writes has its sentence and its
words, a note a person typed reaches the page as text and never as markup, a checkout that only started is not said as money
that landed, and a key's row is said by its last four characters.
"""
from __future__ import annotations

import datetime as dt

from diffox.service import admin_audit, language, records
from tests.service.operator_html import words

#: The shapes the writers wrote (map-back §A2: `after`/`before` per writer). `credit` and `top_up` are history: their writers left
#: with the signup credit and the checkout (cleanups 8b and 8c of the own-key program), and the rows they wrote are still read.
SHAPES = {
    "credit": [{"after": {"amount_usd": "20.00", "note": "<b>x</b>"}}, {"after": {"amount_usd": "20.00"}}],
    "top_up": [{"after": {"amount_usd": "25.00", "payment": "created"}, "target": "txn_a"}],
}
_AT = dt.datetime(2026, 11, 2, 9, 0, tzinfo=dt.timezone.utc)


def _row(kind, shape, *, who=("operator", "mina")):
    return {"action": kind, "actor_kind": who[0], "actor_login": who[1], "actor_github_id": None, "target": shape.get("target"),
            "before": shape.get("before"), "after": shape.get("after"), "at": _AT, "installation_id": 7}


def _ctx(**kw):
    return admin_audit.Ctx(**{"reviews": {}, "payments": {}, "now": _AT + dt.timedelta(hours=3), **kw})


def test_the_credit_note_is_kept_and_escaped():
    with language.speaking("tr"):
        markup = admin_audit.sentence(_row("credit", SHAPES["credit"][0]), _ctx())
        assert "Not: &lt;b&gt;x&lt;/b&gt;." in markup and "<b>" not in markup, markup
        assert words(markup) == "$20,00 kredi eklendi. Not: <b>x</b>."
        assert "Not:" not in words(admin_audit.sentence(_row("credit", SHAPES["credit"][1]), _ctx())), "control: no note, no 'Not'"


def test_a_started_checkout_is_not_said_as_money_that_landed():
    """D7: a `top_up` row is written when a checkout STARTED. It says so until its payment is credited, then it says it landed."""
    with language.speaking("tr"):
        landed = words(admin_audit.sentence(_row("top_up", SHAPES["top_up"][0]), _ctx(payments={"txn_a": "credited"})))
        started = words(admin_audit.sentence(_row("top_up", SHAPES["top_up"][0]), _ctx(payments={"txn_a": "created"})))
        nowhere = words(admin_audit.sentence(_row("top_up", SHAPES["top_up"][0]), _ctx()))
    assert landed.endswith("yüklendi.") and started == nowhere == "$25,00 bakiye yüklemesi başlatıldı."


def test_every_kind_the_product_writes_has_its_sentence_and_its_words():
    """`SENTENCES`, the chip's words and the pill's cover `records.ACTIONS`, so a kind added there without them fails here and
    not on a page. THE CONTROL: a kind no build writes reads "Other"."""
    assert set(admin_audit.SENTENCES) == set(records.ACTIONS)
    with language.speaking("en"):
        assert admin_audit.kind_word("not-a-kind") == admin_audit.kind_pill("not-a-kind") == "Other"
        for kind in records.ACTIONS:
            assert "Other" not in (admin_audit.kind_word(kind), admin_audit.kind_pill(kind)), kind


def test_a_key_row_is_said_by_its_tail_and_no_more():
    """`key_saved` and `key_removed` (`key_writes`) as their writer files them: the tail, and the tail replaced."""
    def say(kind, **shape):
        return admin_audit.sentence(_row(kind, shape, who=("customer", "mert")), _ctx())
    with language.speaking("en"):
        assert words(say("key_saved", after={"provider": "anthropic", "tail": "wxyz"})) == \
            "Anthropic key saved, ending in “wxyz”."
        assert words(say("key_saved", before={"tail": "abcd"}, after={"provider": "anthropic", "tail": "wxyz"})) == \
            "Anthropic key replaced: ending in “wxyz” in place of “abcd”."
        assert words(say("key_removed", before={"provider": "anthropic", "tail": "wxyz"})) == \
            "Anthropic key removed, ending in “wxyz”."
        assert words(say("key_saved")) == "Anthropic key saved." and words(say("key_removed")) == "Anthropic key removed."
        assert "&lt;b&gt;" in say("key_saved", after={"tail": "<b>x"}), "a tail reaches the page as text"
    with language.speaking("tr"):
        assert words(say("key_saved", before={"tail": "abcd"}, after={"provider": "anthropic", "tail": "wxyz"})) == \
            "Anthropic anahtarı değişti: sonu “abcd” olan yerine sonu “wxyz” olan."
