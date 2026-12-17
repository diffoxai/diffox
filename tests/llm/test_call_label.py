# tests/llm/test_call_label.py
"""The `label` column: which lens spent the thinking tokens.

WHY IT HAD TO EXIST. 91.7% of a review's bill is lens thinking tokens (136,985 per
PR), and a review writes 12-14 usage rows all reading `stage: "lens"` and nothing
narrower. `lens_yields` names the lens but carries no cost; `gemini_usage` carries
the cost but names no lens. Neither artifact alone can say which lens is worth
gating, and no arm on disk can be re-read for it.

WHY A SECOND COLUMN AND NOT A RICHER `stage`. `stage == "lens"` is the filter in
the latency profile, the lens-waste report and the scorers, and all 192 arms on disk
carry that exact word. Folding the instance into the place would turn the column
that exists to distinguish things into a string to be parsed.
"""
from __future__ import annotations

from diffox.llm import call_stage

#: THE FAN-OUT'S OWN TESTS WENT WITH THE LENS ENGINE on 2026-11-24 (step 6b-3 of the one-engine removal): each lens call
#: labelled with its lens, the warm-up call too, and a label that does not leak out of the ensemble. The look labels its
#: one call `look` (`look/pipeline.LABEL`), and the column's own behaviour is what is left here.


def test_the_label_defaults_to_none_not_empty_string():
    """`CLAUDE.md`: a missing measurement is `None`, never a falsy stand-in.

    Every row on disk predates this column, so `None` has to mean "unlabelled" and
    stay distinguishable from a row whose label is genuinely blank.
    """
    assert call_stage.current_label() is None


def test_the_label_context_manager_restores_the_previous_value():
    with call_stage.label("outer"):
        assert call_stage.current_label() == "outer"
        with call_stage.label("inner"):
            assert call_stage.current_label() == "inner"
        assert call_stage.current_label() == "outer"
    assert call_stage.current_label() is None


def test_the_label_is_independent_of_the_stage():
    with call_stage.stage("lens"), call_stage.label("Convention"):
        assert call_stage.current_stage() == "lens"
        assert call_stage.current_label() == "Convention"
