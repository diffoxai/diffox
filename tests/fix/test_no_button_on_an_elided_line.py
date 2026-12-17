"""No one-click suggestion on a line whose payload we never saw.

🔴 THE FAILURE THIS PREVENTS IS DESTRUCTION OF THE READER'S FILE, not a bad review.
`comment/placement` records that a ```suggestion``` block replaces THE LINES ITS COMMENT
IS ANCHORED TO. An elided line passes every gate `fix/synth` and `fix/gate` already have —
it anchors `exact` (the elided text IS in `file_context`, verbatim), its span is 1 and its
snippet is 1 line, `gate.MAX_CHARS` measures the PATCH rather than what it replaces, and
the patch differs from the original. So a reader clicking "Commit suggestion" would
replace 386 KB of image data with a marker, on their branch, as themselves. Measured: the
button reaches 53.7% of published findings.
"""
from __future__ import annotations

import hashlib

from diffox.context.elide import carries_marker, elide
from diffox.fix.synth import eligible
from diffox.learn.outcome import finding_fingerprint
from diffox.models import Category

_LINE = elide('<img src="data:image/webp;base64,' + "A" * 500 + '">')


def _row(code: str) -> dict:
    return {
        "file": "landing.html",
        "fix": "add an alt attribute",
        "anchor": {"method": "exact", "existing_code": code,
                   "start_line": 12, "end_line": 12},
    }


def test_an_ELIDED_line_gets_NO_button():
    """`eligible`, not `_reasons`: the public entry is what ships, and it wraps
    the private one in a total try/except that would turn a raising refusal into
    a differently-worded one."""
    reasons = eligible(_row(_LINE))
    assert reasons, "an elided line must be refused, not offered"
    assert any("elided" in r for r in reasons), reasons


def test_an_ORDINARY_line_still_gets_ITS_button():
    """The positive control. A refusal that fired on everything would pass the
    test above and silently switch the product's most-used surface off."""
    assert eligible(_row('<img src="fox.webp">')) == []


def test_a_PAYLOAD_SWAP_MOVES_THE_FINGERPRINT_and_that_is_ACCEPTED():
    """Spec §11.2, written down rather than engineered around.

    The hash is what makes a payload swap visible to the model; it is also what
    moves `learn.outcome.finding_fingerprint`, so a finding anchored on that line
    re-opens as new and the human's 👍/👎 no longer joins to it. The alternative —
    carrying a second, pre-elision copy of the file to the four downstream
    consumers that compute identity — is the "one operation derived from two
    values" defect this whole design exists to avoid.

    The churn reaches ONLY findings anchored on a payload line in a file over the
    cap: the same population the two tests above refuse a button for. This test
    exists so the next reader meets the consequence as a decision rather than as
    a surprise in production.
    """
    other = elide('<img src="data:image/webp;base64,' + "B" * 500 + '">')

    # DISCRIMINATING, NOT MERELY UNEQUAL. The two RAW payloads already differ, so a
    # fingerprint inequality alone holds under an `elide` that does nothing at all.
    # What this test is about is the MARKER moving the fingerprint: both lines must
    # carry one, and the two must differ in nothing but the hash.
    assert carries_marker(_LINE) and carries_marker(other), (
        "elide made no substitution: the inequality below would be the raw payloads'"
    )
    digests = [hashlib.sha1(c.encode()).hexdigest()[:8] for c in ("A" * 500, "B" * 500)]
    assert digests[0] in _LINE and digests[1] in other
    assert _LINE.replace(digests[0], "") == other.replace(digests[1], ""), (
        "the two marker lines differ in more than the hash"
    )

    assert finding_fingerprint("landing.html", _LINE, Category.CORRECTNESS) != \
        finding_fingerprint("landing.html", other, Category.CORRECTNESS)
