"""A lite finding is known across runs by a fingerprint, and the fingerprint is what everything after the engine
joins on: the marker in the comment, the translation, the 👍/👎, the hold and the suggestion.

The final review of the lite branch found two ways a lite finding lost it: a finding on a file with no new version
had no fingerprint at all (Important 1), and two findings on the same lines shared one (Important 2).
"""
from __future__ import annotations

import json

from diffox.harness import report
from diffox.learn.capture import _fingerprint, capture_review
from diffox.look import findings
from diffox.models import Anchor, Category, Finding, ReviewOutput, Severity
from diffox.translate.publish import translations_for
from tests.look.review_fixtures import comment

GONE = "app/refund.py"
OLD = "def refund(amount):\n    return charge(-amount)\n"
#: A deleted file as `prepare` hands it over: no new version, the old one in `base_file_context`, a deletion diff.
DELETED = {"file_context": {}, "base_file_context": {GONE: OLD},
           "diff": (f"diff --git a/{GONE} b/{GONE}\ndeleted file mode 100644\n--- a/{GONE}\n+++ /dev/null\n"
                    "@@ -1,2 +0,0 @@\n-def refund(amount):\n-    return charge(-amount)\n")}


def _captured(tmp_path, finding: Finding) -> list[dict]:
    """The capture rows the real writer makes of one published finding."""
    path = tmp_path / "capture.jsonl"
    capture_review("r1", ReviewOutput(findings=[finding], all_findings=[finding], summary="", risk_score=0.0),
                   str(path))
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_a_lite_finding_on_a_deleted_file_has_a_fingerprint_and_is_asked_to_be_translated(tmp_path):
    finding = findings.to_finding(comment(GONE, 2, "A refund charges a negative amount."), DELETED)
    assert finding.anchor.start_line == 0, "a deleted file has no line to post on"
    fingerprint = _fingerprint(finding)
    assert fingerprint is not None
    assert report._fingerprint12(finding) == fingerprint[:12], "the marker the comment carries"
    rows = _captured(tmp_path, finding)
    assert [row["fingerprint"] for row in rows] == [fingerprint]
    asked = translations_for(rows, "tr", client=None)
    assert asked is not None and asked["translation_attempted"] == [fingerprint[:6]], "in the translation's wanted list"


def test_a_finding_with_nothing_quoted_is_still_left_out_of_the_translation(tmp_path):
    """POSITIVE CONTROL for the test above: the wanted list does leave out a row with no fingerprint, so that test's
    passing is the identity's doing and not the list's."""
    finding = findings.to_finding(comment(GONE, 2, "A refund charges a negative amount."), DELETED)
    finding.anchor = Anchor(existing_code="", start_line=0, end_line=0, method="unanchored")
    assert _fingerprint(finding) is None
    assert translations_for(_captured(tmp_path, finding), "tr", client=None) is None


def _today(lens: str, category: Category) -> Finding:
    return Finding(file="app/pay.py", line=2, claim="c", failure_scenario="", severity=Severity.HIGH,
                   category=category, lens=lens,
                   anchor=Anchor(existing_code="    if amount < 0:\n        raise ValueError(amount)"))


def test_a_finding_of_todays_arms_keeps_its_fingerprint_byte_for_byte():
    """CONTROL: the fingerprints below were computed at `ee1fb885`, before this wave, for a finding of today's arms
    under a lens key, a lens title and no lens at all. They are literals so that a change to the hash, its payload or
    the category part of it fails here rather than unjoining every 👍/👎 recorded against today's findings."""
    for lens in ("correctness", "Prose vs Code", "security", ""):
        assert _fingerprint(_today(lens, Category.CORRECTNESS)) == "1b4e7155c695", lens
        assert _fingerprint(_today(lens, Category.SECURITY)) == "335e78fc3610", lens


FILE = "app/pay.py"
TEXT = "def pay(amount):\n    if amount < 0:\n        raise ValueError(amount)\n    return charge(amount)\n"
UNIT = {"file_context": {FILE: TEXT}, "base_file_context": {}, "diff": ""}


def test_a_lite_finding_relabelled_between_rounds_keeps_one_fingerprint():
    """The model relabels a finding's category from one round to the next — correctness in one draw, documentation in
    the next — and the identity is what joins the two rounds: the repeat is not posted again, a 👎 holds it
    (`_hold_declined_before`) and its reactions are one finding's. So a lite finding hashes the `Category` it is filed
    under (`findings.CATEGORY_OF`), never lite's own word: hashed by the word, about 10 of the 14 matches lost at Orta
    across stored rounds were one defect relabelled.
    Two findings on one line that share an id this way are rendered by `fingerprint.shared`'s rule, not split here."""
    first = findings.to_finding(comment(FILE, 2, "A negative amount is refused only here.", category="correctness"), UNIT)
    later = findings.to_finding(comment(FILE, 2, "Nothing says why negatives are refused.", category="documentation"),
                                UNIT)
    assert first.category == later.category == Category.CORRECTNESS, "filed under one Category"
    assert _fingerprint(later) == _fingerprint(first) is not None
    other = findings.to_finding(comment(FILE, 2, "A negative amount is refused only here.", category="security"), UNIT)
    assert _fingerprint(other) != _fingerprint(first), "POSITIVE CONTROL: another Category is another identity"
