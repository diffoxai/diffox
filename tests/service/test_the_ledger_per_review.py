"""The call ledger per review and for the last day (premium panels S5, Task 5; map-models D5).

`llm_calls` is the ledger of every model call; `reviews.dollars` is each review's bill. Model maliyetleri's "İnceleme
başına" reads the first, so it must be a ratio over ONE set of rows: the dollars of the priced calls over the reviews those
calls belong to — never over the bill's review count, and never a call that carries no price in one half and not the other.
The cast writes ledger rows of its own (`proto_seed._LEDGER`) so every claim here is made over data that exists.
"""
from __future__ import annotations

import pytest

from diffox.service import metrics, records
from tests.service import proto_seed
from tests.service.preview_seed import anthropic_call
from tests.service.shell_rows import page, said
from tests.service import proto_fixtures  # noqa: E402

proto, _proto_cast = proto_fixtures.proto, proto_fixtures._proto_cast  # the cast's fixtures, kept out of conftest

pytestmark = pytest.mark.usefixtures("_database_gate")

_DAYS = proto_seed.LEDGER_WINDOW_DAYS


def _record_a_review_with_one_call(proto, *, cost, hours_old: float, name: str) -> str:
    """A review of the cast's first account with one call of `cost` (`None`: no price), `hours_old` hours old, in the shape
    the direct Anthropic client writes one."""
    rid = f"t5-{name}"
    proto.db.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
        "VALUES (%s, %s, %s, %s, %s, %s::jsonb)",
        (rid, proto.cast.ids["acme"], "acme/api", 9_000 + len(name), "sha-" + rid, '{"queued": true}'))
    started = proto.cast.now.timestamp() - hours_old * 3600
    assert records.record_calls(proto.db, rid, [anthropic_call(cost=cost, started_at=started)]) == 1
    return rid


def _record_a_review_whose_only_call_is_unpriced(proto, *, days_old: int = 0) -> str:
    return _record_a_review_with_one_call(proto, cost=None, hours_old=days_old * 24, name=f"unpriced-{days_old}")


def _total(split) -> float:
    return sum(spend for _model, spend, _calls in split if spend is not None)


def test_per_review_is_the_ledger_over_the_reviews_it_has_priced_calls_for(proto):
    now = metrics.models_usage(proto.db, days=_DAYS)["now"]
    assert now["reviews"] == proto_seed.LEDGER_REVIEWS > 0, "floor: the cast's calls exist"
    assert now["spend"] == pytest.approx(proto_seed.LEDGER_SPEND)
    assert now["per_review"] == pytest.approx(now["spend"] / now["reviews"])
    bill = metrics.totals(proto.db, days=_DAYS)["avg_dollars"]
    assert bill is not None and abs(now["per_review"] - bill) > 0.10, "discriminating: the ledger and the bill differ"


def test_an_unpriced_call_adds_to_the_unpriced_count_and_to_neither_half_of_per_review(proto):
    before = metrics.models_usage(proto.db, days=_DAYS)["now"]
    _record_a_review_whose_only_call_is_unpriced(proto)
    after = metrics.models_usage(proto.db, days=_DAYS)["now"]
    assert after["unpriced"] == before["unpriced"] + 1
    assert after["calls"] == before["calls"] + 1, "the call is counted"
    assert (after["reviews"], after["spend"]) == (before["reviews"], before["spend"])
    assert after["per_review"] == before["per_review"]


def test_a_window_with_no_priced_call_has_no_per_review(proto):
    """`None`, never 0 and never a division: a window the ledger priced nothing in has no figure."""
    assert metrics.models_usage(proto.db, days=_DAYS)["now"]["per_review"] is not None, "control: this window is priced"
    proto.db.execute("UPDATE llm_calls SET cost = NULL")
    nothing = metrics.models_usage(proto.db, days=_DAYS)["now"]
    assert nothing["calls"] > 0 and nothing["reviews"] == 0
    assert nothing["spend"] is None and nothing["per_review"] is None


def test_the_last_day_by_model_adds_up_to_the_spend_row_and_leaves_the_30_hour_call_out(proto):
    split = metrics.models_last_day(proto.db)
    assert len(split) >= 2 and sum(s for _m, s, _c in split if s is not None) == pytest.approx(
        metrics.model_spend(proto.db)["last_day"])
    assert proto_seed.LEDGER_LAST_DAY == pytest.approx(sum(s for _m, s, _c in split if s is not None)), (
        "the 30-hour-old call is in neither")
    priced = [s for _m, s, _c in split if s is not None]
    assert priced == sorted(priced, reverse=True), "costliest first"


def test_the_last_day_ends_at_the_hour_the_spend_row_ends_at(proto):
    """A call 23.5 hours old is in the split and one 24.5 hours old is in neither it nor `model_spend`'s figure."""
    before = metrics.models_last_day(proto.db)
    _record_a_review_with_one_call(proto, cost=0.07, hours_old=metrics.LAST_DAY_HOURS - 0.5, name="inside")
    _record_a_review_with_one_call(proto, cost=0.09, hours_old=metrics.LAST_DAY_HOURS + 0.5, name="outside")
    after = metrics.models_last_day(proto.db)
    assert _total(after) == pytest.approx(_total(before) + 0.07)
    assert _total(after) == pytest.approx(metrics.model_spend(proto.db)["last_day"])


def test_the_last_day_hours_are_one_number(proto):
    assert metrics.LAST_DAY_HOURS == 24
    assert str(metrics.LAST_DAY_HOURS) in metrics.LAST_DAY_SQL
    assert proto_seed.LEDGER_LAST_DAY > 0, "floor: the cast has a call inside the last day"


def test_a_call_before_the_window_is_prev_s_and_not_now_s(proto):
    now = metrics.models_usage(proto.db, days=_DAYS)
    assert now["prev"]["calls"] > 0
    assert metrics.models_usage(proto.db, days=90)["now"]["calls"] > now["now"]["calls"]


def test_the_cast_s_ledger_does_not_light_the_overview_s_unpriced_row(proto):
    assert "fiyatlanmamış" not in said(proto.seen("admin", "/admin")), "the 20-day-old unpriced call is outside the 14 days"
    _record_a_review_whose_only_call_is_unpriced(proto, days_old=5)       # CONTROL: the same words ARE the row's
    assert "fiyatlanmamış" in said(page(proto.pages(), "admin", "/admin"))
