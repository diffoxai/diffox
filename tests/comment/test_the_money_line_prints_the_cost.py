"""The money line on a review is what the review COST, and never a price.

It printed the price the customer paid while diffox charged (`report["charged"]`, which the handler carried from
`records.settle_price`). Nothing is charged since cleanup 8d of the own-key program: the hosted handler carries the
settlement's whole cost (`cost_usd`, always written, `None` when the settlement did not know it), and the line prints
it; without that key (the CLI, dogfood) the old cost line stands, the summary's own calls added.
"""
from diffox.comment.summary import _money


def test_a_hosted_review_prints_its_COST_in_cents():
    assert _money({"dollars": 0.0447, "cost_usd": 0.0463}) == "$0.05"


def test_the_summarys_own_cost_is_NOT_added_to_the_settlements_figure():
    """The settlement's figure is the row's `dollars`; adding the summary's own calls would print a number no row holds."""
    assert _money({"dollars": 0.0447, "cost_usd": 0.0463}, extra=0.003) == "$0.05"


def test_a_hosted_review_whose_cost_is_not_whole_prints_NO_figure():
    """`None` is the settlement saying it did not know the whole cost: no figure, never a zero or the engine's floor —
    and not the CLI's line either, which would print the engine's `dollars` as if it were the whole of it."""
    assert _money({"dollars": 0.0447, "cost_usd": None}) == ""


def test_a_stray_CHARGE_on_a_report_prints_no_price():
    """A report that still carries `charged` (one written before cleanup 8d) is not read for it: the cost line prints the
    cost. CONTROL: the same report's `cost_usd` is what is printed."""
    assert _money({"dollars": 0.0447, "charged": 0.46, "cost_usd": 0.0463}) == "$0.05"
    assert "$0.46" not in _money({"dollars": 0.0447, "charged": 0.46})


def test_without_a_hosted_cost_the_COST_line_stands_as_before():
    assert _money({"dollars": 0.0447}) == "$0.045"
    assert _money({"dollars": 0.0447}, extra=0.003) == "$0.048"
