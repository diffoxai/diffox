from __future__ import annotations

from diffox.models import ContextPack, Intent, RiskProfile

CHANGE_TYPE_WEIGHTS: dict[str, float] = {
    "security": 1.0,
    "migration": 0.9,
    "bugfix": 0.7,
    "feature": 0.6,
    "performance": 0.6,
    "refactor": 0.5,
    "chore": 0.2,
    "test": 0.2,
    "docs": 0.1,
}

# component weights (blast/files/type) sum to 0.85; the no-tests penalty adds up to 0.15
_W_TYPE = 0.35
_W_BLAST = 0.30
_W_FILES = 0.20
_NO_TEST_PENALTY = 0.15


def _is_test_file(path: str) -> bool:
    p = path.lower()
    base = p.rsplit("/", 1)[-1]
    if any(seg in p for seg in ("/tests/", "/test/", "/__tests__/", "/spec/")):
        return True
    if base.startswith("test_") or base.startswith("spec_"):
        return True
    if any(m in base for m in ("_test.", ".test.", ".spec.")):
        return True
    return False


def score_risk(pack: ContextPack, intent: Intent) -> RiskProfile:
    files = {cr.file for cr in pack.changed_ranges}
    if not files:
        files = {h.file for h in pack.hunks}

    blast_size = sum(len(b.callers) + len(b.callees) for b in pack.blast)
    changed_files = len(files)
    has_tests = any(_is_test_file(f) for f in files)
    type_weight = CHANGE_TYPE_WEIGHTS.get(intent.change_type, 0.5)

    blast_component = min(blast_size / 10.0, 1.0)
    files_component = min(changed_files / 10.0, 1.0)

    score = (
        _W_TYPE * type_weight
        + _W_BLAST * blast_component
        + _W_FILES * files_component
        + (0.0 if has_tests else _NO_TEST_PENALTY)
    )
    score = max(0.0, min(1.0, score))
    # THE SCORE IS THE WHOLE PROFILE SINCE 2026-11-25 (step 8 of the one-engine removal). The `depth` this set from
    # `DEEP_THRESHOLD`, and the `signals` it returned — the seven components above plus three it computed for the lens
    # predicates alone (`has_git_context`, `spec_requires_tests`, `performance_sensitive`) — were read by the lens engine
    # (`hunt/lenses` and the corridor), deleted on 2026-11-24, and by nothing else.
    return RiskProfile(score=score)
