# tests/comment/test_a_vendor_error_stays_ours.py
"""A model vendor's error body does not get published on a stranger's pull request.

🔴 THE ONLY UNGUARDED FIELD ON THIS SURFACE. Every other value in the summary goes through
`md_text` or `md_code` — escaped, capped, fenced. The lens-failure reason went in raw:

    warn.append(f"> - `{lens}`: {why}")

`why` is `f"{type(exc).__name__}: {exc}"`, built in `hunt/ensemble` from whatever the
Gemini or OpenRouter client raised. Read out of production on 2026-08-31, the real string
is 179 characters of vendor JSON:

    ServerError: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is
    currently experiencing high demand…', 'status': 'UNAVAILABLE'}}

Three things at once, and the third is why this is not just an escaping fix:

  - it breaks the markdown it lands in — braces, quotes and newlines inside a `>` block
  - it has no length cap, alone on a surface where everything else does
  - a 429 or quota body from a vendor carries OUR project identifier, endpoint and request
    id, and it would be published, permanently, on a repository we do not own

WHAT THE CUSTOMER NEEDS IS ALREADY THERE. The line above the list says how many lenses did
not run, and the names say which. `ServerError: 503 …` is not something a reader of their
own pull request can act on; it is operator information, and it already lives in
`reviews.usage` — which is where this test's real string was read from.

Measured at 7.6% of 488 recorded runs, so this was an ordinary path, not an edge.

SINCE 2026-11-25 THE SUMMARY READS NO FAILURE RECORD AT ALL. It counted the dead lenses and named their agents, without the
vendor's text, until the lens engine — the one engine that could record one — was deleted; the look records `lens_failures:
[]` on every review it publishes. What a stored record's failures say is the console's to show (`panel.review_missed`). So
the guard is the strongest it can be: a record carrying any failure draws the page a record carrying none draws.
"""
from __future__ import annotations

import pytest

from diffox.comment import summary
from tests.stored_roster import LENSES, failure_label


def _dead(title: str) -> str:
    """The label the ENGINE records a lens that raised under (`lenses.failure_label`), built from
    the roster rather than typed — the value `usage.lens_failures` really holds."""
    return failure_label(next(lens for lens in LENSES if lens.title == title))

#: Verbatim from `reviews.usage` in production, 2026-08-31. Not invented: a fixture the
#: author imagined proves the author's idea of the schema, not the data.
_REAL = ("ServerError: 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model "
         "is currently experiencing high demand. Spikes in demand are usually temporary. "
         "Please try again later.', 'status': 'UNAVAILABLE'}}")

_LEAKY = ("ResourceExhausted: 429 quota exceeded for "
          "projects/diffox-prod-8891/locations/global, request id 7f2a…")


def _body(failures):
    # IN ENGLISH, NAMED: an unbound render speaks the process's default (`tr` for the CLI).
    return summary.render({"findings": [], "lens_failures": failures,
                           "dollars": 0.1, "seconds": 3, "calls": 1}, 0, lang="en")


def test_the_VENDORS_TEXT_is_not_in_the_comment():
    """The leak half, and it is not fixed by escaping: an escaped project id is still a
    published project id."""
    body = _body([(_dead("Security"), _LEAKY)])

    assert "diffox-prod-8891" not in body, body
    assert "request id" not in body
    assert "429" not in body


@pytest.mark.parametrize("failures", [
    [(_dead("Security"), _LEAKY)],
    [(_dead("Security"), _REAL), (_dead("Test Adequacy"), _REAL)],
    [("Security\n> not a quote\n# heading", _REAL)],
    "a record that is no list",
], ids=["leaky", "two dead lenses", "markdown label", "malformed"])
def test_a_failure_record_draws_the_page_a_record_without_one_draws(failures):
    """Nothing of a recorded failure — its reason, its label, its count — reaches the pull request. The FLOOR: the page
    compared against is a real summary, headed, so two empty strings cannot agree."""
    clean = _body([])
    assert clean.startswith(summary.MARKER) and "### " in clean, clean
    assert _body(failures) == clean
