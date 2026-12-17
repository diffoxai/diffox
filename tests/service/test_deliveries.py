"""The concrete delivery client: which credential, which id, and what a partial listing does.

No network: `request` and `jwt_for` are injected. What is under test is the three things
that are easy to get wrong and silent when you do — the credential, the identifier, and a
listing that did not finish.
"""
from __future__ import annotations

import dataclasses

import pytest

from diffox.service.deliveries import (
    MAX_PAGES,
    PER_PAGE,
    AppDeliveries,
    TruncatedListing,
    _report_lines,
)


def _pages(*batches, record=None):
    """Answer successive pages from `batches`, walked by CURSOR.

    🔴 `/app/hook/deliveries` REFUSES `page`. Measured against GitHub on 2026-08-26:
    `?per_page=100` answers 200 and `?per_page=100&page=1` answers **422**. This helper
    used to answer page numbers, so it agreed with a `list_deliveries` that GitHub had
    never once accepted — the scan reported `COULD NOT ASK GitHub` on every run it ever
    made. Same shape as the day's other fixture-versus-reality misses.

    A real cursor is opaque; these are numbers only so the stub can index `batches`, and
    `next_cursor` is absent on the last page exactly as `github.next_link` returns `None`
    when the `Link` header stops offering one.
    """
    def _request(method, path, *, token, body=None, accept=None):
        if record is not None:
            record.append({"method": method, "path": path, "token": token})
        assert "&page=" not in path, f"GitHub answers 422 to `page` here: {path}"
        index = int(path.split("&cursor=")[1]) if "&cursor=" in path else 0
        batch = batches[index] if index < len(batches) else []
        answer = {"items": list(batch)}
        if index + 1 < len(batches):
            answer["next_cursor"] = str(index + 1)
        return 200, answer
    return _request


def _row(guid="g1", ident=101):
    return {"guid": guid, "id": ident, "delivered_at": "2026-08-26T10:00:00Z"}


# --- the credential -----------------------------------------------------------


def test_the_listing_is_asked_with_the_APP_JWT_and_never_an_installation_token():
    """🔴 `/app/hook/deliveries` is a property of the APP, not of any installation: it
    lists what GitHub sent US, across every customer. An installation token is scoped to
    one account and answers 404 here — silent, once per lost review."""
    calls = []
    client = AppDeliveries(jwt_for=lambda: "the.app.jwt", request=_pages([_row()], record=calls))
    client.list_deliveries()
    assert calls[0]["token"] == "the.app.jwt"
    assert calls[0]["path"].startswith("/app/hook/deliveries")


def test_the_jwt_is_minted_PER_PAGE_and_not_once_per_scan():
    """A five-page walk can outlive a JWT whose lifetime is minutes, and a 401 on page
    four would read as an empty tail."""
    minted = []

    def _jwt():
        minted.append(len(minted))
        return f"jwt-{len(minted)}"

    full = [_row(f"g{i}", i) for i in range(PER_PAGE)]
    client = AppDeliveries(jwt_for=_jwt, request=_pages(full, [_row("last", 999)]))
    client.list_deliveries()
    assert len(minted) == 2, "the same JWT was reused across pages"


# --- pagination and its stated bound -----------------------------------------


def test_a_short_page_ends_the_walk():
    client = AppDeliveries(jwt_for=lambda: "j", request=_pages([_row("a", 1), _row("b", 2)]))
    assert len(client.list_deliveries()) == 2


def test_pages_are_concatenated_in_order():
    full = [_row(f"p1-{i}", i) for i in range(PER_PAGE)]
    client = AppDeliveries(jwt_for=lambda: "j", request=_pages(full, [_row("p2", 999)]))
    rows = client.list_deliveries()
    assert len(rows) == PER_PAGE + 1
    assert rows[-1]["guid"] == "p2"


def test_a_listing_that_does_not_END_says_so_and_HANDS_OVER_what_it_fetched():
    """🔴 IT RAISED AND CARRIED NOTHING, AND THE SCAN THEN ASKED ABOUT NOTHING. Read on the
    box on 2026-10-12: every hourly scan of 2026-10-08, -09 and -10 (24 of 24 each day)
    printed `COULD NOT ASK GitHub (TruncatedListing)`, so the recovery path for a lost
    delivery was off for exactly as long as the service was busy enough to need it.

    The reason given for carrying nothing was that a partial listing "reports every
    delivery it never fetched as MISSING". `reconcile` walks the LISTING and looks each
    guid up in the table, never the other way round, so a delivery it did not fetch is one
    it does not ask about — `tests/service/test_reconcile.py::
    test_a_CUT_listing_asks_only_about_what_it_FETCHED` holds that direction.

    STILL RAISED, because "the whole window" is what `list_deliveries` promises and a
    caller that is not `reconcile` must not mistake the newest pages for all of it."""
    full = [_row(f"x{i}", i) for i in range(PER_PAGE)]
    newest = [_row(f"n{i}", 10_000 + i) for i in range(PER_PAGE)]
    client = AppDeliveries(jwt_for=lambda: "j",
                           request=_pages(newest, *([full] * MAX_PAGES)), max_pages=2)
    with pytest.raises(TruncatedListing) as cut:
        client.list_deliveries()
    # BOTH PAGES IT WALKED, IN THE ORDER GITHUB GAVE THEM (newest first), and not one row
    # of the page it never asked for.
    assert len(cut.value.rows) == 2 * PER_PAGE
    assert cut.value.rows[0]["guid"] == "n0"
    assert cut.value.rows[PER_PAGE]["guid"] == "x0"


# --- the identifier ----------------------------------------------------------


def test_redeliver_takes_the_NUMERIC_id():
    calls = []
    client = AppDeliveries(jwt_for=lambda: "j", request=_pages([], record=calls))
    client.redeliver(101)
    assert calls[0]["method"] == "POST"
    assert calls[0]["path"] == "/app/hook/deliveries/101/attempts"


@pytest.mark.parametrize("wrong", ["101", "a-guid-string", None, 1.0, True, False])
def test_redeliver_REFUSES_anything_that_is_not_an_int(wrong):
    """🔴 The same listed object carries `guid`, which is our primary key and a STRING.
    This endpoint answers 404 to it — silently, once per lost review. `True` is excluded
    too: `bool` is an `int` in Python and would become delivery 1."""
    calls = []
    client = AppDeliveries(jwt_for=lambda: "j", request=_pages([], record=calls))
    with pytest.raises(TypeError):
        client.redeliver(wrong)
    assert calls == [], "it spent a request on an identifier it should have refused"


# --- the printed record ------------------------------------------------------


def test_the_printer_names_every_field_the_REPORTS_actually_have():
    """🔴 THE STUBS BELOW AGREED WITH THE PRINTER AND NEITHER AGREED WITH THE CODE.

    The first version reached for `report.could_not_ask` and `stranded.total`; the real
    fields are `listing_error` and `stranded`. Every count printed `?` with no reason
    beside it — the exact half-record the printer exists to prevent — and no test could
    see it, because the doubles carried the names the printer used.

    So the names are DERIVED here from the dataclasses themselves. A rename fails in CI
    rather than on the box.
    """
    import dataclasses
    import inspect

    from diffox.service.reconcile import ReconcileReport, StrandedReport
    from diffox.service.deliveries import _report_lines as printer

    source = inspect.getsource(printer)
    for cls, prefix in ((ReconcileReport, "report."), (StrandedReport, "stranded.")):
        for field in dataclasses.fields(cls):
            assert f"{prefix}{field.name}" in source, (
                f"{cls.__name__}.{field.name} is never printed; a scan that measured it "
                "would report it to nobody"
            )


@dataclasses.dataclass
class _Report:
    listed: object = None
    missing: object = None
    expired: object = None
    requested: object = None
    refused: object = None
    unusable: object = None
    truncated: object = None
    listing_error: object = "HTTPError"


@dataclasses.dataclass
class _Stranded:
    stranded: object = None
    by_state: object = None
    oldest: object = None
    grace: object = None
    scan_error: object = None
    since: object = None


def test_an_UNMEASURED_count_prints_as_a_question_mark_and_never_as_zero():
    """🔴 The whole point of `ReconcileReport`'s `Optional[int]` counts is that "we could
    not ask" and "we asked and nothing was wrong" stay distinguishable. A printer that
    renders `None` as `0` throws that away at the last step, and an operator reading
    "0 missing" sees the same line either way."""
    lines = "\n".join(_report_lines(_Report(), _Stranded()))
    assert "missing=?" in lines
    assert "missing=0" not in lines
    assert "COULD NOT ASK" in lines


def test_a_real_zero_still_prints_as_zero():
    """The other direction: a scan that asked and found nothing must say so."""
    measured = _Report(listed=12, missing=0, expired=0, requested=0, refused=0,
                       unusable=0, listing_error=None)

    lines = "\n".join(_report_lines(measured, _Stranded()))
    assert "missing=0" in lines and "listed=12" in lines
    assert "COULD NOT ASK" not in lines


def test_a_CUT_listing_is_printed_as_cut_and_a_whole_one_is_not():
    """🔴 "listed=500 missing=0" READS AS A WHOLE WINDOW WITH NOTHING GONE. A scan that
    compared the newest pages and stopped has to say it stopped, on a line of its own, or
    the count beside it is a number over a denominator nobody was shown."""
    cut = _Report(listed=500, missing=0, expired=0, requested=0, refused=0, unusable=0,
                  truncated=True, listing_error=None)
    whole = dataclasses.replace(cut, listed=12, truncated=False)

    said = "\n".join(_report_lines(cut, _Stranded()))
    assert "LISTING WAS CUT" in said and "500" in said
    assert "COULD NOT ASK" not in said, "a cut listing was asked; it is not a failed one"
    # THE POSITIVE CONTROL FOR THE `not in` BELOW: the same printer does print the line.
    assert "LISTING WAS CUT" not in "\n".join(_report_lines(whole, _Stranded()))
    # AND A FAILED LISTING IS NOT A CUT ONE: `truncated` is None there, which is not True.
    assert "LISTING WAS CUT" not in "\n".join(_report_lines(_Report(), _Stranded()))
