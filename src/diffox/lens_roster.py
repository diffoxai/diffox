"""The lens engine's finder roster as stored rows and the front door name it: each lens's key and title, in the roster's order.

COPIED, NOT IMPORTED, from `hunt/lenses.FINDER_LENSES` on 2026-11-23, when the look became the one engine. The look runs
no lenses, but three readers still speak of them: a finding stored before the look carries a lens key, title or failure
label that `comment/badges.agent_of` names an agent from; a lens that raised is recorded under `failure_label`; and the
front door says "17 specialist agents" (`service/landing.with_team`), a text left for later. Read from here they import
nothing of the lens engine, which can then be deleted without touching them. The copy and `FINDER_LENSES` were equal at
`1b6a52d5`; the lens engine was deleted on 2026-11-24 (step 6b-3).
"""
from __future__ import annotations

#: `(key, title)` of every finder lens. Several share a key (`models.Finding.lens_title` says why).
ROSTER: tuple[tuple[str, str], ...] = (
    ('correctness', 'Logic & Correctness'),
    ('correctness', 'Nullability'),
    ('concurrency', 'Concurrency'),
    ('silent_failure', 'Silent Failure Hunter'),
    ('data_integrity', 'Data Integrity & Migration'),
    ('security', 'Security'),
    ('cross_file', 'Cross-File Contracts'),
    ('regression', 'Historical Regression'),
    ('test_coverage', 'Test Adequacy'),
    ('performance', 'Performance'),
    ('correctness', 'Convention'),
    ('correctness', 'Spec Compliance'),
    ('correctness', 'Prose vs Code'),
    ('correctness', 'Dead & Redundant'),
    ('cross_file', 'Stale Contract'),
    ('regression', 'Removed Behaviour'),
    ('test_coverage', 'Vacuous Test'),
)


def failure_label(key: str, title: str) -> str:
    """The label a lens that RAISED is recorded under in `lens_failures`: `Title (key)`, or the one of the two a lens has
    when they are the same. ONE DEFINITION FOR THE WRITER AND THE READER: `hunt/lenses.failure_label` wrote through this
    until the lens engine went on 2026-11-24, and `comment/badges.agent_of` reads stored labels back with it."""
    if title and title != key:
        return f"{title} ({key})"
    return title or key
