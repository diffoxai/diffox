# tests/service/test_the_bill_closes_before_the_first_comment.py
"""Every model call the review triggers reaches the row, and the cost is settled once.

🔴 WHAT THIS REPLACES. `records.complete` used to price the review the moment the engine
finished, and the handler then spent more money: the translation, the finding titles and
the suggestion patches, each printing its cost to the journal and reaching no record at
all. Measured on the box over 30 days to 2026-09-05 that is about $0.011 against a $0.043
engine — a quarter of the bill the customer was never charged for and the margin table
never saw.

SO THE PROPERTY IS AN ORDER, AND IT IS ASSERTED AS ONE. Everything that spends runs
before `records.settle_price`, and `settle_price` runs before the first thing a reader
sees. A test that only checked the total would stay green if the settlement moved after
the post — and a comment naming a cost the row does not hold is the one failure this
ordering exists to prevent. (It named the price the row was charged until nothing was
charged: cleanup 8d of the own-key program. Every review here runs on its account's own
key, as every review does, and settles at no charge with no ledger line.)
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from diffox import arms, pricing
from diffox.service import handler as handler_mod
from diffox.service import records
from diffox.service.handler import HeadMovedDuringReview
from diffox.service.records import _ReviewKey, review_id_for_delivery
from tests.service import test_handler as _handler_tests
from tests.service.test_handler import _PAYLOAD, _PLACEABLE, _review
from tests.service import ledger_before  # noqa: E402

# The fixture lives in `test_handler.py`, and pytest finds fixtures by module namespace,
# so it is bound here under its own name.
seeded = _handler_tests.seeded

#: A CHEAP ENGINE, the figure the three stages below are added to, so the row's total is
#: told apart from the engine's alone. (Its value was chosen so the PRICE moved with the
#: whole bill — inside the book's band — until nothing was priced: cleanup 8d.)
_CHEAP_USAGE = {
    "review_id": "9f2c41ab07d3e5b6",
    "funnel": {"published": 1, "after_corridor": 1},
    "dollars": 0.20,
    "seconds": 47.7,
    "lens_failures": [],
    "calls": 16,
}

#: THE BOOK A REVIEW ON NO ARM IS TAGGED BY — every review here runs on `_handler_tests._Settings()`, which names none: the
#: default arm's (`pricing.book_for_arm(None)`) since 2026-11-25, when no arm became the look's book; `NORMAL`, the lens
#: engine's, until then. Read off the code, so the tags below follow the book and not a book typed here.
_BOOK = pricing.book_for_arm(None)

_TRANSLATION = 0.0143
_TITLES = 0.0074
_SUGGESTIONS = 0.0174


def _rid() -> str:
    return review_id_for_delivery(
        _ReviewKey(installation_id=7, repo="acme/widgets", pr=12, head_sha="abc123"))


def _row(conn, rid):
    return conn.execute(
        "SELECT dollars, charged_usd, price_version, usage FROM reviews "
        "WHERE review_id = %s", (rid,)).fetchone()


def _stages(monkeypatch, *, translation=_TRANSLATION, titles=_TITLES,
            suggestions=_SUGGESTIONS):
    """Replace the three paid stages with stubs that bill what the real ones bill.

    THEY TAKE `bill` BY NAME. A stub swallowing it into `**kwargs` would keep passing if
    the handler stopped passing it at all, which is the wiring under test.
    """
    def _translations(_capture, _lang, *, bill, **_k):
        bill.add("translation", translation, 1)
        return {"lang": "tr", "translations": {},
                "translation_attempted": [], "dollars": translation, "calls": 1}

    def _titles(_diagnostics, _lang, *, bill, **_k):
        bill.add("titles", titles, 1)
        return {}

    def _suggester(_capture, *, bill, **_k):
        def _suggest(placed):
            bill.add("suggestions", suggestions, 2)
            return {}
        return _suggest

    monkeypatch.setattr(handler_mod, "_translations", _translations)
    monkeypatch.setattr(handler_mod, "_titles", _titles)
    monkeypatch.setattr(handler_mod, "_suggester", _suggester)
    monkeypatch.setattr("diffox.service.handler.post_inline_review", lambda *a, **k: 555)
    monkeypatch.setattr("diffox.service.handler.existing_inline", lambda *a, **k: {})


def _order_spy(monkeypatch, seen: list):
    real = records.settle_price

    def _spy(conn, review_id, bill, **kw):
        seen.append("settle")
        return real(conn, review_id, bill, **kw)

    monkeypatch.setattr(records, "settle_price", _spy)


def test_the_bill_is_SETTLED_BEFORE_the_comment_and_carries_every_stage(
        seeded, tmp_path, monkeypatch):
    ledger_before.credit(seeded, 7, "5")
    seen: list = []
    _stages(monkeypatch)
    _order_spy(monkeypatch, seen)

    def _post(*_a, **kw):
        seen.append("post")
        seen.append(("cost", kw["report"]["cost_usd"]))
        return 4242

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_CHEAP_USAGE,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD, capture=[], posted=_post)

    assert [x for x in seen if isinstance(x, str)] == ["settle", "post"], (
        "the cost must be settled before the first thing a reader sees; a comment "
        f"naming a cost the row does not hold is the failure this prevents: {seen}")

    dollars, charged, version, usage = _row(seeded, _rid())
    total = Decimal("0.20") + Decimal(str(_TRANSLATION)) + Decimal(str(_TITLES)) \
        + Decimal(str(_SUGGESTIONS))
    assert Decimal(str(dollars)) == total, (
        "the row must hold the WHOLE review; the engine alone was 0.20")
    assert set(usage["stages"]) == {"engine", "translation", "titles", "suggestions"}
    assert usage["stages"]["engine"] == {"dollars": 0.20, "calls": 16}
    assert "stages_partial" not in usage, "nothing crashed"
    assert version == _BOOK.tag

    # NOTHING IS CHARGED (cleanup 8d), and the comment carries the WHOLE bill the row holds:
    # the engine alone is another figure, so this fails if a single stage stops reaching it.
    assert Decimal(charged) == 0
    assert total != Decimal("0.20"), "positive control: the stages move the total"
    assert ("cost", float(Decimal(str(dollars)))) in seen, (
        "the comment prints the cost the row holds, and it is put on the report after the "
        "settlement rather than from a second derivation")


def test_a_CRASH_between_the_engine_and_the_post_still_settles_what_was_spent(
        seeded, tmp_path, monkeypatch):
    """🔴 THE MONEY LEFT WHATEVER HAPPENED NEXT. A review that dies during placement has
    already paid the engine and whatever stages answered before it, and a row left unpriced
    is a review whose cost no record holds. The `finally` settles the partial bill and marks
    it partial — a total that is a FLOOR must say so, or an operator reads a truncated
    review as a cheap one."""
    ledger_before.credit(seeded, 7, "5")
    _stages(monkeypatch)

    def _boom(*_a, **_k):
        raise RuntimeError("placement fell over")

    monkeypatch.setattr(handler_mod, "_inline_comments", _boom)

    with pytest.raises(RuntimeError, match="placement fell over"):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_CHEAP_USAGE,
                diagnostics=[_PLACEABLE], payload=_PAYLOAD, capture=[])

    dollars, charged, version, usage = _row(seeded, _rid())
    assert charged is not None and Decimal(charged) == 0 and version == _BOOK.tag, (
        "the engine was paid for; the row must be settled")
    assert usage["stages_partial"] is True
    assert "engine" in usage["stages"], "the engine ran and is on the bill"
    assert "suggestions" not in usage["stages"], (
        "placement died before the synthesiser was called; a stage that never ran has no "
        "key, which is not the same as a stage that cost nothing")
    assert Decimal(str(dollars)) >= Decimal("0.20")
    assert seeded.execute(
        "SELECT count(*) FROM balance_events WHERE review_id = %s", (_rid(),)
    ).fetchone()[0] == 0, "no review writes a ledger line"


def test_an_ABANDONED_review_is_settled_at_the_engines_cost_and_posts_nothing(
        seeded, tmp_path, monkeypatch):
    """The head moved under the review: no comment is owed, and it still ran and was paid
    for — settled at the engine's cost, at no charge."""
    ledger_before.credit(seeded, 7, "5")
    posted: list = []
    _stages(monkeypatch)

    with pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_CHEAP_USAGE,
                moved_to="deadbeef", posted=lambda *a, **k: posted.append(1) or 1)

    assert posted == [], "nothing is posted about an abandoned review"
    dollars, charged, _version, usage = _row(seeded, _rid())
    assert list(usage["stages"]) == ["engine"], (
        "nothing after the engine ran, so nothing after the engine is on the bill")
    assert Decimal(str(dollars)) == Decimal("0.20")
    assert Decimal(charged) == 0


def test_a_review_that_was_ALREADY_COMMENTED_ON_is_still_settled(
        seeded, tmp_path, monkeypatch):
    """The duplicate-comment guard returns without posting, and the engine has already
    been paid. Before the bill moved, `complete` had charged on the way past; an explicit
    `settle_price` at the guard is what keeps that true now — and keeps the bill COMPLETE,
    because this is an ordinary ending and nothing below the engine was ever going to
    run. Left to the `finally` it settled as `partial`, and the panel then said the
    review "did not settle normally" about a review that ended exactly as it should."""
    ledger_before.credit(seeded, 7, "5")
    _stages(monkeypatch)

    got = _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_CHEAP_USAGE,
                  diagnostics=[_PLACEABLE], payload=_PAYLOAD, capture=[],
                  existing=lambda *a, **k: 99)

    assert got == 99
    _dollars, charged, _version, usage = _row(seeded, _rid())
    assert charged is not None and Decimal(charged) == 0, "the engine was paid for and the row must be settled"
    assert "stages_partial" not in usage, (
        "the commit already carries this review's comment — an ordinary ending, and the "
        "bill holds every stage that was ever going to run")
    assert set(usage["stages"]) == {"engine"}, (
        "nothing below the guard spends anything, so the engine is the whole bill")


def test_the_ENGINE_stage_records_None_calls_when_the_artifact_names_none(
        seeded, tmp_path, monkeypatch):
    """A `usage.json` with no `calls` key is a count nobody took, and `0` there would read
    as an engine that made no calls at all — which is what a dead pipeline looks like."""
    ledger_before.credit(seeded, 7, "5")
    _stages(monkeypatch)
    usage_without_calls = {k: v for k, v in _CHEAP_USAGE.items() if k != "calls"}

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=usage_without_calls,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD, capture=[])

    _d, _c, _v, usage = _row(seeded, _rid())
    assert usage["stages"]["engine"]["calls"] is None
    assert usage["stages"]["engine"]["dollars"] == 0.20


def test_an_UNREADABLE_artifact_leaves_the_engine_stage_unpriced_and_the_tag_says_so(
        seeded, tmp_path, monkeypatch):
    """`usage=None` — the engine ran, published, and its artifact could not be read. The
    stage is on the bill with `dollars: null` (it ran), the row's cost is NULL and its tag
    says nobody measured it (it paid its product's typical price until cleanup 8d)."""
    ledger_before.credit(seeded, 7, "5")
    _stages(monkeypatch, translation=None, titles=None, suggestions=None)

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=None,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD, capture=[])

    dollars, charged, version, usage = _row(seeded, _rid())
    assert dollars is None, "no stage could be priced, and 0 is a different claim"
    assert Decimal(charged) == 0
    assert version == f"{_BOOK.tag}/unmeasured"
    assert usage["stages"]["engine"] == {"dollars": None, "calls": None}


def test_COMPLETE_still_runs_EARLY_so_a_crash_leaves_the_engine_on_the_row(
        seeded, tmp_path, monkeypatch):
    """The split is early record / late price, and both halves are load-bearing. `complete`
    stamps `completed` and the engine's own artifact the moment the engine finishes, so a
    review that dies before the post is still "ran and was paid for" rather than "never
    happened"."""
    ledger_before.credit(seeded, 7, "5")
    _stages(monkeypatch)
    order: list = []
    real_complete = records.complete
    real_settle = records.settle_price
    monkeypatch.setattr(records, "complete",
                        lambda *a, **k: order.append("complete") or real_complete(*a, **k))
    monkeypatch.setattr(
        records, "settle_price",
        lambda *a, **k: (order.append("settle"), real_settle(*a, **k))[1])

    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_CHEAP_USAGE,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD, capture=[])

    assert order == ["complete", "settle"]
    completed, usage = seeded.execute(
        "SELECT completed, usage FROM reviews WHERE review_id = %s", (_rid(),)).fetchone()
    assert completed is True
    assert usage["review_id"] == _CHEAP_USAGE["review_id"], (
        "the engine's whole artifact is still kept, merged with the stage breakdown")
    # 🔴 THE STAGE NAMES, NOT `json.dumps(...)`. That was truthy for `{}` too, so the
    # assertion held over a row with no stages at all — a search standing in for a claim.
    assert set(usage["stages"]) == {"engine", "translation", "titles", "suggestions"}, (
        "and every stage sits beside the engine's artifact")


def test_a_CALL_BETWEEN_THE_ENGINE_AND_THE_POST_that_raises_still_settles(
        seeded, tmp_path, monkeypatch):
    """🔴 THE MONEY WAS SPENT ABOVE THE `try`. `_keep_findings`, the token refresh and
    `moved` all ran between the engine's payment and the block that guarantees a
    settlement, and `moved` is a GitHub call the handler's own comment records as having
    raised a 401 twenty minutes into a review. An exception there left the row unsettled,
    the delivery back on `pending`, and the retry paying for a second full review — after
    which `already_paid_for` short-circuits the third, so two reviews ran and the record
    held neither.

    `moved` is the one chosen because it is the call with the measured incident behind it;
    the fix is the position of the `try`, which covers all three."""
    ledger_before.credit(seeded, 7, "5")
    _stages(monkeypatch)

    def _boom(*_a, **_k):
        raise RuntimeError("GET /repos/.../pulls/12 failed (401)")

    # 🔴 INSTALLED DURING THE ENGINE, AND THAT IS THE POINT. `_review` patches `moved` to
    # answer a VALUE before it calls the handler, so patching it here would be undone; and
    # the incident is a token that was fine when the review started and dead when it
    # finished. The engine run is the last moment before the region under test, so the
    # seam is swapped there — which is also what actually happens to a 55-minute review.
    inner = _handler_tests._runner(tmp_path, usage=_CHEAP_USAGE,
                                   diagnostics=[_PLACEABLE], payload=_PAYLOAD, capture=[])

    def run(argv, *, cwd, env, stdin=None, timeout=None):
        out = inner(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout)
        monkeypatch.setattr("diffox.service.handler.moved", _boom)
        return out

    with pytest.raises(RuntimeError, match="401"):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, run_override=run)

    dollars, charged, version, usage = _row(seeded, _rid())
    assert charged is not None and Decimal(charged) == 0 and version == _BOOK.tag, (
        "the engine was paid for before this call; the row must be settled")
    assert Decimal(str(dollars)) == Decimal("0.20")
    assert list(usage["stages"]) == ["engine"], (
        "nothing after the engine ran, and a stage that did not run has no key")
    assert usage["stages_partial"] is True
    assert seeded.execute(
        "SELECT count(*) FROM balance_events WHERE review_id = %s", (_rid(),)
    ).fetchone()[0] == 0, "no review writes a ledger line"


def test_the_ABANDONED_settlement_is_COMPLETE_and_not_partial(seeded, tmp_path,
                                                              monkeypatch):
    """The head moved: the review really did stop there and nothing is missing from the
    total, so the row must NOT say `partial`. The `finally` would settle it too and mark
    it partial, which is the opposite claim — `settled = True` on that branch is what
    tells the two endings apart."""
    ledger_before.credit(seeded, 7, "5")
    _stages(monkeypatch)

    with pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_CHEAP_USAGE,
                moved_to="deadbeef")

    _d, _c, _v, usage = _row(seeded, _rid())
    assert "stages_partial" not in usage, (
        "an abandoned review is a complete bill, not a truncated one")
    assert seeded.execute(
        "SELECT count(*) FROM balance_events WHERE review_id = %s", (_rid(),)
    ).fetchone()[0] == 0, "no review writes a ledger line"


def test_a_HALF_WRITTEN_artifact_cannot_raise_inside_the_settled_region():
    """🔴 `usage.json` IS WRITTEN BY A SUBPROCESS AND READ BACK FROM A FILE, so a truncated
    or half-flushed one can put a string or a null where a count belongs. `int(...)` on
    that raises three frames inside the region the `finally` protects — turning an
    unreadable count into a review that cannot be settled at all, which is the failure the
    `finally` exists to prevent. A value that is not a whole number is a count nobody
    took."""
    from diffox.service.handler import _engine_calls  # noqa: PLC0415

    assert _engine_calls({"calls": 16}) == 16, "positive control"
    for bad in ("16", None, 16.5, [], {"n": 1}):
        assert _engine_calls({"calls": bad}) is None, bad
    # `True` is an `int` in Python and would bill one call for a flag.
    assert _engine_calls({"calls": True}) is None
    assert _engine_calls({"by_stage": {"lens": {"calls": 3}, "verify": {"calls": "x"}}}) == 3
    assert _engine_calls({"by_stage": {"lens": {"calls": None}}}) is None
    assert _engine_calls(None) is None and _engine_calls({}) is None


# --- every ending settles by the arm's book (`pricing.book_for_arm`) ---------------------
#
# `_review_in` settles in four places — the ordinary ending and the three below — and all
# four take ONE book, resolved once from the review's arm. Run on a repository on an arm of
# this test's own, each ending must tag the row with that arm's book. (Its floor and slope
# differed from the shipped book's so the charge said which book ran, until nothing was
# charged: cleanup 8d of the own-key program. The tag says it now.)
_OWN = pricing.PriceBook(mode="armtest", version="t1")

def _crash(seeded, tmp_path, monkeypatch, **kw):
    def _boom(*_a, **_k):
        raise RuntimeError("placement fell over")

    monkeypatch.setattr(handler_mod, "_inline_comments", _boom)
    with pytest.raises(RuntimeError, match="placement fell over"):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_CHEAP_USAGE,
                diagnostics=[_PLACEABLE], payload=_PAYLOAD, capture=[], **kw)


def _abandoned(seeded, tmp_path, monkeypatch, **kw):
    with pytest.raises(HeadMovedDuringReview):
        _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_CHEAP_USAGE,
                moved_to="deadbeef", posted=lambda *a, **k: 1, **kw)


def _already_commented(seeded, tmp_path, monkeypatch, **kw):
    _review(seeded, tmp_path, monkeypatch=monkeypatch, usage=_CHEAP_USAGE,
            diagnostics=[_PLACEABLE], payload=_PAYLOAD, capture=[],
            existing=lambda *a, **k: 99, **kw)


@pytest.mark.parametrize("ending", [_crash, _abandoned, _already_commented],
                         ids=["crash", "abandoned", "already-commented"])
def test_every_ending_settles_by_the_book_of_the_arm_the_review_ran_on(
        seeded, tmp_path, monkeypatch, ending):
    ledger_before.credit(seeded, 7, "5")
    _stages(monkeypatch)
    monkeypatch.setitem(pricing.BOOKS, "armtest", _OWN)
    # AN ARM OF THIS TEST'S OWN with the book: the look's recipe under a name the registry does not have (`sonnet-5.5` stood
    # here until the lens arms were deleted on 2026-11-24), so the book it is priced by is the one this test gave it.
    monkeypatch.setitem(arms.ARMS, "probe-with-a-book-of-its-own", dict(arms.ARMS[arms.DEFAULT]))
    monkeypatch.setitem(pricing.ARM_BOOKS, "probe-with-a-book-of-its-own", "armtest")
    ending(seeded, tmp_path, monkeypatch, anthropic_api_key="sk-ant-not-a-real-key",
           settings=_handler_tests._Settings(arm_repos=(("acme/widgets", "probe-with-a-book-of-its-own"),)))

    dollars, charged, version, _usage = _row(seeded, _rid())
    assert version == _OWN.tag and Decimal(charged) == 0 and dollars is not None, (version, charged, dollars)
    assert version != pricing.book_for_arm(None).tag, "POSITIVE CONTROL: the arm's tag is not the default's"
