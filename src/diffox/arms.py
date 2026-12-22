"""A named arm: the small set of `Config` overrides an experiment actually changes.

🔴 WHAT THIS REPLACES IS A SENTENCE PEOPLE HAD TO REMEMBER. Running the shipped policy on
another model meant `--shipped --finder-model X --mechanical-model X --verify-model X`,
three flags that have to agree, beside a `--shipped` branch that SILENTLY DROPS a dozen
other flags and records the configuration it dropped them from as the one that ran.
This module is the other half of the fix — a name for the thing, so the thing can be
recorded, diffed and re-run.

DERIVED FROM WHAT WAS ACTUALLY RUN, not from what seemed useful. Across the 123 arms with
a stored `_arm.json` on 2026-08-27:

    finder_model        13 distinct values      ← the axis under experiment
    verify_model        11
    mechanical_model    10
    judge_model          1  (claude-opus-4-8, every single arm)
    verify_effort        1  (high)
    service_tier         1  (None)
    second_opinion_model 1  (None)

So an arm was, in practice, the three reviewing models — usually moved together — and the
named arms were the values that carried real measurements; a preset for a model nobody has
run would be a claim about a result that does not exist.

THE LOOK'S TWO ARMS ARE THE ONES LEFT SINCE 2026-11-24 (step 6b-2 of the one-engine removal: the
engine that runs live is the only engine). The lens engine's arms went that day — `shipped`, which
was `Config()` untouched, the three cross-vendor arms `v4flash`, `v4pro` and `luna`, `strongfinder`,
and the two Sonnet arms `sonnet-5.5` and `sonnet-5.5-board` — after lite, ultra-lean, the union and
the board's (2026-11-23). A name among them is refused now as a misspelt one is: by `apply_arm`, by
`--arm` and `DIFFOX_ARM`, and by the service's settings at startup. Which arms the registry holds is
asserted in `tests/arms/test_an_arm_is_a_named_thing.py`, not restated here; each removed recipe,
with the measurement it carried, is in the history at `b42d9755`.

NO QUESTION IS ASKED OF AN ARM'S ENGINE SINCE 2026-11-25 (step 6b-4). Whether a review on it ran units (`runs_units`),
had agents (`has_agents`) and sat on Anthropic at every seat (`runs_on_anthropic`) had one answer each once only the
look's arms were left — units, none, yes — so the three predicates went with every branch that asked them. The last is
a status of the registry, and the privacy page depends on it.
"""
from __future__ import annotations

from dataclasses import fields
from typing import Any, Optional


def model_fields(config_class: type) -> tuple[str, ...]:
    """Every `Config` field that names a model, BY DERIVATION.

    🔴 THE HAND-WRITTEN LIST IS THE DEFECT. `govern/manifest.py` stamped three of them —
    `finder`, `verify`, `mechanical` — while `Config` carried six, so a run on a different
    judge or a second-opinion model recorded a `models` block that did not mention it. The
    `policy` block beside it was derived from `vars(config)` and therefore correct, which
    is how the same artifact could disagree with itself.

    The suffix is the rule: a field added next month is covered the day it exists rather
    than the day somebody remembers.
    """
    return tuple(sorted(f.name for f in fields(config_class) if f.name.endswith("_model")))


#: Excluded from `models_of` for the reason `govern/manifest.py` excludes them from
#: `policy`: the judge SCORES an arm afterwards and no path from `review()` reaches it.
#: A manifest that named a judge would be claiming a participant the run never had.
#: One rule, applied in both places, rather than two lists that drift.
_SCORES_AFTERWARDS = frozenset({"judge_model", "judge_models"})


def models_of(config: Any) -> dict[str, Any]:
    """The models this run used, keyed by the stage rather than by the field name.

    `finder_model` reads as `finder`, because the artifact is read by people asking who
    reviewed and not by people holding the dataclass. A field whose value is `None` is
    KEPT: "this stage ran with no model of its own" and "nobody recorded this stage" are
    different facts, and dropping the key would collapse them.
    """
    return {name[: -len("_model")]: getattr(config, name)
            for name in model_fields(type(config))
            if name not in _SCORES_AFTERWARDS}


#: The arms with a measurement behind them, and nothing else: each value is a set of `Config` overrides.
#:
#: `Config()` IS THE LOOK SINCE 2026-11-24 (step 6b-3 of the one-engine removal): its defaults are what the look's arm
#: set until that day, so the look's arm is empty and the ultra arm holds only what it changes. (`shipped`, `Config()`
#: untouched while that was the lens engine, went with the lens arms the same day.) A review that names no arm runs
#: `DEFAULT` below (`harness/cli.config_for`).
ARMS: dict[str, dict[str, Any]] = {}

#: THE LOOK (`diffox.look`, 2026-10-31): one agentic pass over the whole pull request, the repository read at the head
#: through four read-only tools, at most 8 comments — measured on the real API against the live editions on the same
#: pull requests. DIFFOX ON THE LOOK: Claude Haiku 5.5 at effort high — the lowest effort within the band of xhigh (the
#: effort rule: a higher effort only for a gain beyond the band). Every seat is Haiku: the change line and the reader
#: seat are the cheap calls of a review. The look verifies by reading the repository itself, and what was measured
#: published its comments as they came. WHETHER DIFFOX RUNS ON IT is the box's setting (`DIFFOX_DEFAULT_ARM`), not this
#: file's. EMPTY SINCE 2026-11-24, because those are `Config()`'s defaults now (the note on `ARMS` above).
ARMS["look"] = {}

#: DIFFOX ULTRA ON THE LOOK: Claude Sonnet 5.6 at effort xhigh — the effort chosen over high (+7 points of serious catch on 35
#: pull requests, +11 on 15, at about twice high's cost), an exception to the effort rule because catching most
#: serious problems is what ultra is for. THOSE FIGURES ARE SONNET 5.5'S. The arm moved to Claude Sonnet 5.6 on
#: 2026-12-22, its successor at the same prices, with the effort kept; the vendor says a level is not the same amount of
#: thinking on both, and no measurement of the look on 5.6 stands behind the move. The cheap seats stay Haiku (`Config()`'s, since 2026-11-24, so the arm
#: names only the two settings it changes). WHETHER DIFFOX ULTRA RUNS ON IT is the box's setting
#: (`DIFFOX_ULTRA_ARM`, `Settings.ultra_arm`), not this file's.
ARMS["look-ultra"] = {
    "finder_model": "claude-sonnet-5-6",
    "effort": "xhigh",
}

#: THE ARM A REVIEW RUNS WHEN NOTHING NAMES ONE — no `--arm`, no `DIFFOX_ARM` — and diffox ultra's beside it: the
#: engines that run live, which are the engines of diffox, of the code that triggers a review and of the open-source
#: tree as well. Until 2026-11-20 an unflagged `diffox review` ran `Config()` untouched — the lenses pipeline, which no
#: box had served since 2026-10-23 — while the site, the README and the docs described this one, and a stranger copying
#: the docs' command ran the other engine. (`shipped` named `Config()` for whoever meant it until 2026-11-24, when the
#: lens arms were deleted.) The hosted service reads the same two names, so the box's own setting and the code's
#: default cannot come to disagree about which engine is diffox.
DEFAULT = "look"
ULTRA_DEFAULT = "look-ultra"

#: THE READER SEAT AN ARM BRINGS (E11): titles, suggestions, the change line and the translation of a review on the arm
#: run on this model, at the reader's own effort. An arm not named here keeps the box's seat (`Settings.reader_model`).
#: Haiku 5.5 beside Sonnet 5.5 on the same findings: product check 1. Both editions of the look write for the reader
#: on Haiku, as lite and ultra-lean did before them (E11).
READER_SEATS: dict[str, str] = {"look": "claude-haiku-5-5", "look-ultra": "claude-haiku-5-5"}


class UnknownArm(KeyError):
    """Named an arm that does not exist. Carries the ones that do."""


def apply_arm(config: Any, name: str) -> Any:
    """A copy of `config` with the arm's overrides on it.

    🔴 REFUSES A FIELD `Config` DOES NOT HAVE. A preset naming a renamed field would
    otherwise be applied silently and recorded as the configuration that ran — the exact
    shape of the `--shipped` defect this module exists beside. The refusal names the
    field, because a `KeyError` on a dataclass says nothing about which preset was wrong.
    """
    import dataclasses

    if name not in ARMS:
        raise UnknownArm(
            f"{name!r} is not an arm; it is one of {', '.join(sorted(ARMS))}"
        )
    known = {f.name for f in fields(type(config))}
    overrides = ARMS[name]
    unknown = sorted(set(overrides) - known)
    if unknown:
        raise UnknownArm(
            f"arm {name!r} sets {', '.join(unknown)}, which `Config` does not have"
        )
    return dataclasses.replace(config, **overrides)


def reader_seat_of(arm: Optional[str]) -> Optional[str]:
    """The reader seat a review on `arm` runs its reader stages on (`READER_SEATS`), or `None`: the box's own
    (`Settings.reader_model`) — for every arm that names none, and for `None`, `Config()` untouched. An arm that is not one
    is refused, as `apply_arm` refuses it: a misspelt arm reading the box's seat would be a seat nobody chose."""
    if arm is None:
        return None
    if arm not in ARMS:
        raise UnknownArm(f"{arm!r} is not an arm; it is one of {', '.join(sorted(ARMS))}")
    return READER_SEATS.get(arm)
