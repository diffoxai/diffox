# tests/test_review_id_covers_the_policy.py
"""Two reviews that ran different rules must not share one id — for EVERY field.

`review_id_for` is what the audit manifest is keyed on, and its docstring calls that
id the thing that "makes the audit manifest replayable". Replay needs the policy: a
run that hunted 13 lenses behind an agreement floor of 2 and one that hunted 8 behind
a floor of 1 are not the same review.

MEASURED 2026-08-15, before this: the id was blind to 25 of `Config`'s 33 fields —
`discrepancy_track`, `agreement_floor`, `k2_adversarial`, `semantic_dedup`, `effort`,
`comment_grouping`, `type_refute` among them. Only the three models and
`attention_budget` were covered, the budget having been added with the argument that
covers all of them: "two runs that differ only in it are not the same review and must
not share an id."

WHY THIS TEST IS WRITTEN BY DERIVATION. An enumerated list of fields to check is the
same defect as the enumerated list that caused it: the next field added is missing
from both. This walks `vars(Config())`, so a new field is covered the day it exists
and a reader who adds one either sees it hashed or sees this fail.
"""
from __future__ import annotations

import pytest

from diffox.config import Config
from diffox.govern.manifest import _JUDGE_FIELDS, build_manifest
from diffox.govern.provenance import attest_independence, detect_provenance
from diffox.models import ReviewInput
from diffox.review import review_id_for

_INPUT = ReviewInput(diff="--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n")


def _perturb(value):
    """A different, type-valid value for a Config field — or None if we cannot make one."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, int):
        return value + 1
    if isinstance(value, float):
        return value + 0.25
    if isinstance(value, str):
        return "different-" + value
    if isinstance(value, list):
        return [*value, "extra"]
    if value is None:
        return "now-set"
    return None


def _fields():
    return sorted(vars(Config()).items())


@pytest.mark.parametrize("name", [n for n, _ in _fields() if n not in _JUDGE_FIELDS])
def test_every_policy_field_changes_the_review_id(name):
    """One case per field, so a failure names the field that is not covered."""
    base = Config()
    other = _perturb(getattr(base, name))
    if other is None:
        pytest.skip(f"no type-valid perturbation for {name}")

    assert review_id_for(_INPUT, base) != review_id_for(_INPUT, Config(**{name: other})), (
        f"Config.{name} does not reach review_id: two reviews that differ in it share "
        "an id, so the audit record cannot tell them apart"
    )


@pytest.mark.parametrize("name", sorted(_JUDGE_FIELDS))
def test_the_judge_does_not_change_the_review_id(name):
    """The other half of the contract, and it is not an oversight.

    The judge scores an arm afterwards, through a client the eval tools build for
    themselves; no path from `review()` reaches it. Hashing it would give two
    byte-identical reviews different ids — breaking "identical inputs always yield the
    same id" for a field that changes nothing about the review.
    """
    base = Config()
    other = _perturb(getattr(base, name))

    assert review_id_for(_INPUT, base) == review_id_for(_INPUT, Config(**{name: other}))


def test_the_manifest_records_the_policy_it_was_produced_under():
    """Hashing is not enough: a reader must be able to SEE which rules ran.

    A hash separates two records; it does not tell an auditor that this review hunted
    8 lenses rather than 13. `parallel_eval._arm_fingerprint` has stamped exactly this
    for months, so until now the research harness kept a better record of what ran
    than the product's own governance artifact.
    """
    config = Config()
    prov = detect_provenance(_INPUT)
    manifest = build_manifest("r-1", _INPUT, [], config, prov,
                              attest_independence(prov, config))

    expected = {n for n, _ in _fields()} - _JUDGE_FIELDS
    assert set(manifest.policy) == expected
    # EVERY VALUE AS IT RAN, read off the same config: the two fields this named by hand (`agreement_floor`,
    # `discrepancy_track`) left `Config` with the lens engine's settings on 2026-11-25.
    assert manifest.policy == {n: v for n, v in _fields() if n not in _JUDGE_FIELDS}
    # And the exclusion is visible in the record rather than only in a comment.
    for judge_field in _JUDGE_FIELDS:
        assert judge_field not in manifest.policy


def test_the_policy_block_is_canonical_json_safe():
    """`content_hash` is sha256 over the manifest's canonical JSON, so anything in
    `policy` has to survive that encoding — a non-serialisable value here would break
    the hash for every review rather than for one field."""
    from diffox.govern.manifest import canonical_json

    config = Config()
    prov = detect_provenance(_INPUT)
    manifest = build_manifest("r-1", _INPUT, [], config, prov,
                              attest_independence(prov, config))

    assert canonical_json(manifest.policy)
    assert manifest.content_hash
