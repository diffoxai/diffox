"""A lite finding carries no fix (the measured schema asks for none, `lite/findings.to_finding`), so the suggestion stage
reads its claim as the fix — what product check 1 measured (`fix = claim`). Nothing else about the patch gate changes."""
from __future__ import annotations

from diffox.fix import publish
from diffox.look.findings import LENS_PREFIX

from tests.fix.test_suggestions_for import _GOOD, _cap, _Client

CLAIM = "The loop retries without waiting, so a failing call is hammered three times"


def test_a_lite_finding_without_a_fix_is_offered_a_patch_from_its_claim():
    client = _Client(_GOOD)
    out = publish.suggestions_for([_cap(lens=LENS_PREFIX + "reliability", claim=CLAIM, fix=None)], client=client)
    assert out.eligible == 1 and out.by_id == {"abc123": _GOOD["replacement"]}
    assert f"<recommended_fix>\n{CLAIM}\n</recommended_fix>" in client.calls[0]


def test_a_lens_finding_without_a_fix_is_still_refused():
    """POSITIVE CONTROL: the patch gate is unchanged for every other finding."""
    client = _Client(_GOOD)
    out = publish.suggestions_for([_cap(lens="Concurrency", claim=CLAIM, fix=None)], client=client)
    assert client.calls == [] and out.eligible == 0
    assert "carries no fix" in out.reasons["abc123"]


def test_the_capture_row_is_read_and_never_rewritten():
    row = _cap(lens=LENS_PREFIX + "reliability", claim=CLAIM, fix=None)
    publish.suggestions_for([row], client=_Client(_GOOD))
    assert row["finding"]["fix"] is None
