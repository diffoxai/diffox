"""An arm has a name, and the name is what makes a result comparable to another one.

🔴 WHAT THIS REPLACES IS A SENTENCE PEOPLE HAD TO REMEMBER. Running the shipped policy on
another model meant `--finder-model X --mechanical-model X --verify-model X` — three flags
that have to agree — beside an eval `--shipped` branch that SILENTLY DROPS a dozen other
flags while stamping the configuration it dropped them from as the one that ran.

DERIVED FROM WHAT WAS RUN. Across the 123 arms carrying an `_arm.json` on 2026-08-27:
`finder_model` took 13 distinct values, `verify_model` 11, `mechanical_model` 10 — while
`judge_model`, `verify_effort`, `service_tier` and `second_opinion_model` each took
exactly ONE across all 123. The experiment axis was the three reviewing models, so that is
what an arm was.

AND WHICH ARMS THE REGISTRY HOLDS IS ASSERTED HERE (`arms.py`'s header points at this file):
the look's two since 2026-11-24, when the lens arms were deleted, and every deleted name is
refused as a misspelt one is.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

import pytest

from diffox import arms
from diffox.arms import ARMS, UnknownArm, apply_arm, model_fields, models_of
from diffox.config import Config

#: Every arm deleted with the lens engine's arms on 2026-11-24 (`shipped` was `Config()` untouched), and the three deleted
#: with the union and the board the day before. Written out, never derived: a name that came back would be found here.
DELETED = ("shipped", "v4flash", "v4pro", "luna", "strongfinder", "sonnet-5.5", "sonnet-5.5-board",
           "ultra", "ultra-bench", "sonnet-5.5-board-bench")


def test_every_arm_names_fields_CONFIG_ACTUALLY_HAS():
    """A preset naming a renamed field would be applied silently and recorded as the
    configuration that ran — the `--shipped` defect, one layer over."""
    known = {f.name for f in dataclasses.fields(Config)}
    for name, overrides in ARMS.items():
        unknown = sorted(set(overrides) - known)
        assert not unknown, f"arm {name!r} sets {unknown}, which Config does not have"


def test_the_registry_holds_the_look_s_two_arms_and_nothing_else():
    """The two the service and the command line run (`arms.DEFAULT` for diffox, `arms.ULTRA_DEFAULT` for diffox ultra).
    `shipped` was `Config()` untouched, kept EMPTY so it drifted with the product, until it went with the lens arms."""
    assert set(ARMS) == {arms.DEFAULT, arms.ULTRA_DEFAULT}
    assert not set(DELETED) & set(ARMS), sorted(set(DELETED) & set(ARMS))


@pytest.mark.parametrize("name", [*DELETED, "no-such-arm"])
def test_a_deleted_arm_is_refused_as_a_misspelt_one_is_and_names_the_ones_that_exist(name):
    """ONE REFUSAL FOR BOTH: a deleted name is not read as a remembered recipe, nor as `Config()`, which `shipped` was.
    `no-such-arm` is the misspelt one beside them, and the sentence names the arms there are."""
    apply_arm(Config(), arms.DEFAULT)  # POSITIVE CONTROL: an arm that exists applies
    with pytest.raises(UnknownArm) as refused:
        apply_arm(Config(), name)
    assert refused.value.args == (f"{name!r} is not an arm; it is one of {', '.join(sorted(ARMS))}",)


def test_an_arm_changes_ONLY_what_it_names():
    """An arm that quietly moved a field it does not name would make its own measurement unattributable. `look-ultra` is the
    look with its finder and effort moved, so it moves several fields and leaves the rest where `Config()` has them.
    (`strongfinder`, the shape of every "is a better finder worth it" experiment, was the example here until the lens arms
    were deleted on 2026-11-24.)"""
    base, armed = Config(), apply_arm(Config(), "look-ultra")
    changed = {f.name for f in dataclasses.fields(Config)
               if getattr(base, f.name) != getattr(armed, f.name)}
    assert changed, "floor: the arm moved something, so the subset below is not about an empty set"
    assert changed <= set(ARMS["look-ultra"]), sorted(changed - set(ARMS["look-ultra"]))
    assert all(getattr(armed, field) == value for field, value in ARMS["look-ultra"].items())


def test_the_MODEL_FIELDS_are_derived_from_the_dataclass():
    """🔴 THE HAND-WRITTEN LIST IS THE DEFECT THIS CLOSES. `govern/manifest.py` stamped
    three of them while `Config` carried six, so a run on a different second-opinion model
    recorded a `models` block that did not mention it — beside a `policy` block, derived
    from `vars(config)`, that did. One artifact disagreeing with itself.
    """
    found = model_fields(Config)
    assert found == tuple(sorted(f.name for f in dataclasses.fields(Config)
                                 if f.name.endswith("_model")))
    # NAMED, NOT COUNTED: the floor was "at least six" until the lens engine's seats left `Config` on 2026-11-25.
    assert {"finder_model", "judge_model"} <= set(found), "the suffix rule stopped matching; it is finding nothing"


@dataclasses.dataclass
class _WithASeatUnset:
    """A configuration with a seat that names no model. `Config` has none since 2026-11-25, when the dedup model and the
    second-opinion model — the seats that defaulted to `None` — left it with the lens engine's settings."""

    finder_model: str = "claude-haiku-5-5"
    second_model: Optional[str] = None


def test_a_stage_with_NO_model_keeps_its_key():
    """`None` means "this stage ran with no model of its own"; a missing key would mean
    "nobody recorded this stage". Collapsing the two is the absent-key-as-value defect
    this repository has shipped twice."""
    stamped = models_of(_WithASeatUnset())
    assert stamped == {"finder": "claude-haiku-5-5", "second": None}
    assert "second" in stamped


def test_the_JUDGE_is_absent_because_no_path_from_review_reaches_it():
    """`govern/manifest.py` excludes the judge from `policy` for this reason and says so;
    `models` follows the same rule rather than growing a second one. A manifest that
    named a judge would claim a participant the run never had."""
    assert "judge" not in models_of(Config())
    assert "judge_model" in model_fields(Config), (
        "the field is gone, so this test now passes for the wrong reason")
