"""The intent a review inferred is in what the review hands back, and in its manifest.

`understand/intent.infer_intent` is the review's first call. Until this change the sentence was read by the lens
engine's corridor and recorded nowhere. THROUGH THE LOOK since that engine was deleted on 2026-11-24 (step 6b-3 of the
one-engine removal): its own fake answers the intent call (`tests/look/review_fixtures.Looker`) and its tool loop,
on a repository at a real head.
"""
from __future__ import annotations

import pytest

from diffox.config import Config
from diffox.llm.schemas import INTENT_SCHEMA
from diffox.models import AuditManifest
from diffox.review import review
from tests.look.review_fixtures import INTENT, Looker, comment, pr_on_a_head


def _run(pr, intent=INTENT):
    """One look review of `pr`, its intent call answered with `intent` and its tool loop with one comment."""
    class _Says(Looker):
        @staticmethod
        def _intent(method, kwargs):
            assert method == "complete_structured" and kwargs["schema"] is INTENT_SCHEMA
            return dict(intent)

    llm = _Says({"comments": [comment("src/a.py", 1, "renamed total, caller.py:1 still imports it", severity="high")]})
    return review(pr, llm, Config())


@pytest.fixture(scope="module")
def pr(tmp_path_factory):
    return pr_on_a_head(tmp_path_factory.mktemp("intent"))


@pytest.fixture(scope="module")
def reviewed(pr):
    """One look review of `pr`, read by every test below; none of them writes to it."""
    return _run(pr)


def test_the_review_hands_back_the_intent_it_inferred(reviewed):
    out = reviewed

    assert out.intent is not None
    assert (out.intent.summary, out.intent.change_type) == (INTENT["summary"], INTENT["change_type"])


def test_the_manifest_records_the_sentence_and_the_type(reviewed):
    assert reviewed.manifest.intent == INTENT


def test_the_content_hash_covers_the_intent(pr, reviewed):
    """ONLY THE SENTENCE DIFFERS BETWEEN THE TWO RUNS, on one repository at one head: the change type stays `bugfix`, so
    the last assertion is about the recorded intent and nothing else."""
    # The control: two identical runs hash alike, so a differing hash below is the intent and not run-to-run noise.
    again = _run(pr)
    first = reviewed
    assert first.manifest.content_hash == again.manifest.content_hash

    second = _run(pr, intent=dict(INTENT, summary="rename a helper"))

    # THE CONTROL READS WHAT THE REVIEW HANDED BACK, NOT THE MANIFEST: the two runs inferred different sentences
    # whether or not the manifest recorded them, so a manifest that drops the intent fails on the hash below and
    # not up here.
    assert first.intent.summary != second.intent.summary, "the control: the two runs inferred differently"
    assert first.intent.change_type == second.intent.change_type, "and only in the sentence"
    assert first.manifest.content_hash != second.manifest.content_hash


def test_a_manifest_nobody_gave_an_intent_records_none():
    assert AuditManifest(manifest_version="14", review_id="r").intent is None
